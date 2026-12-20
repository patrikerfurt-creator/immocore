"""Stufe GA-3: Folgestellen der Guthaben-Auszahlung - Nebenbuch-Saldo und Kontoauszug (T17), J2 zum Stichtag (T15), E-Banking-/generischer Storno-Riegel (T18),
Kontoumsatz-Pruefung der Kaution, gelernte Regel, Voranmeldung ohne Kennzahlwirkung (T19), Abstimmung A-GA1.

Basis wie T1: steuerfreier Vertrag ``self.frei`` (Brutto 800), SS 800, Zahlung per Kontoumsatz 850 => Guthaben 50, Ausgangs-Kontoumsatz -50 am 10.03.2027; 'heute' = 15.12.2027.
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import override_settings

from apps.buchhaltung.models import BankMatchRegel, Buchung, Kontoumsatz, MietGuthabenAuszahlung, MietKaution, MietZahlung, UStVoranmeldung
from apps.buchhaltung.services import ebanking_buchungs_service as eb
from apps.buchhaltung.services import miet_guthaben_auszahlung_service as gas
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services import ust_voranmeldung_service as uv
from apps.buchhaltung.services.ebanking_erkennungs_service import fuehre_erkennung_aus, verwendungszweck_hash
from apps.buchhaltung.services.miet_zahlung_service import miet_guthaben_uebersicht
from apps.buchhaltung.tests.miet_basis import D, lege_wj
from apps.buchhaltung.tests.miet_guthaben_auszahlung_hilfen import FREMD, IBAN, MAERZ, AuszahlungsBasis
from apps.konten.models import Konto
from apps.konten.services.personenkonto_service import baue_kontoauszug, saldi_je_personenkonto

T_10_03, T_20_03, T_02_04 = date(2027, 3, 10), date(2027, 3, 20), date(2027, 4, 2)
MAERZ_ZEITRAUM = (date(2027, 3, 1), date(2027, 3, 31))


class Mit850Basis(AuszahlungsBasis):

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung(MAERZ, mv=self.frei)
        self.z = self.zahle('850.00', MAERZ, mv=self.frei, kontoumsatz=self.kontoumsatz('850.00', MAERZ), quelle='ebanking')
        self.ku = self.ausgang('50.00', T_10_03)
        self.pk = self.frei.personenkonto

    def saldo(self, **kw):
        return saldi_je_personenkonto([self.pk], **kw)[self.pk.id]

    def auszahlung(self):
        return self.auszahlen(self.frei, kontoumsatz=self.ku)

    def finde(self, auszug, **kw):
        treffer = [p for p in auszug['positionen'] if all(p.get(k) == v for k, v in kw.items())]
        return treffer


class SaldoUndKontoauszugTest(Mit850Basis):
    """T1/T17: Nebenbuch-Saldo und Kontoauszug kennen die Auszahlung (Soll); WJ-Filter ueber das Auszahlungsdatum."""

    def test_vor_der_auszahlung_saldo_plus_50(self):
        s = self.saldo()
        self.assertEqual((s['soll'], s['haben'], s['saldo']), (D('800.00'), D('850.00'), D('50.00')))
        self.assertNotIn('guthaben_auszahlung', s['soll_je_typ'])

    def test_nach_der_auszahlung_saldo_null_und_soll_je_typ(self):
        self.auszahlung()
        s = self.saldo()
        self.assertEqual((s['soll'], s['haben'], s['saldo']), (D('850.00'), D('850.00'), D('0.00')))
        self.assertEqual(s['soll_je_typ']['guthaben_auszahlung'], D('50.00'))
        self.assertEqual(self.pk_saldo(self.frei), D('0.00'))               # Hauptbuch und Nebenbuch stimmen ueberein

    def test_nach_dem_storno_wieder_plus_50(self):
        a = self.auszahlung()
        gas.storniere_auszahlung(a, self.user, 'Fehlbuchung, falscher Betrag')
        s = self.saldo()
        self.assertEqual((s['soll'], s['saldo']), (D('800.00'), D('50.00')))
        self.assertNotIn('guthaben_auszahlung', s['soll_je_typ'])

    def test_wj_filter_auszahlung_2027_zaehlt_nur_in_2027(self):
        self.auszahlung()
        wj28 = lege_wj(self.objekt, jahr=2028, mit_konten=False)
        s27, s28 = self.saldo(wirtschaftsjahr_id=str(self.wj.pk)), self.saldo(wirtschaftsjahr_id=str(wj28.pk))
        self.assertEqual((s27['soll_je_typ']['guthaben_auszahlung'], s27['saldo']), (D('50.00'), D('0.00')))
        self.assertEqual((s28['soll'], s28['haben'], s28['saldo'], s28['soll_je_typ']), (D('0.00'), D('0.00'), D('0.00'), {}))

    def test_mehrere_auszahlungen_summieren_nur_aktive(self):
        self.auszahlung()
        z2 = self.zahle('30.00', date(2027, 3, 12), mv=self.frei)
        b = self.auszahlen(self.frei, '10.00', T_20_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor', zahlung_ids=[z2.pk])
        c = self.auszahlen(self.frei, '5.00', T_20_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor', zahlung_ids=[z2.pk])
        gas.storniere_auszahlung(c, self.user, 'Fehlbuchung, falscher Betrag')
        self.assertEqual(self.saldo()['soll_je_typ']['guthaben_auszahlung'], D('60.00'))
        self.assertEqual(self.saldo()['saldo'], D('20.00'))                  # 880 Haben - (800 + 60) Soll
        self.assertEqual(b.status, 'aktiv')

    def test_steuerpflichtiger_und_anderer_vertrag_unberuehrt(self):
        self.auszahlung()
        s = saldi_je_personenkonto([self.mv.personenkonto])[self.mv.personenkonto.id]
        self.assertEqual((s['soll'], s['haben']), (D('0.00'), D('0.00')))

    def test_kontoauszug_zeile_je_auszahlung_mit_soll_und_iban_endung(self):
        a = self.auszahlung()
        auszug = baue_kontoauszug(self.pk)
        (zeile,) = self.finde(auszug, auszahlung_id=str(a.pk))
        self.assertEqual((zeile['typ'], zeile['id'], zeile['soll'], zeile['haben'], zeile['storniert'], zeile['status']),
                         ('buchung', str(a.buchung_id), 50.0, None, False, 'aktiv'))
        self.assertEqual(zeile['buchungsdatum'], '2027-03-10')
        self.assertEqual(zeile['bu_nr'], a.buchung.belegnr)
        self.assertIn('Guthaben-Auszahlung', zeile['buchungstext'])
        self.assertIn(IBAN[-4:], zeile['buchungstext'])
        self.assertEqual(auszug['saldo_gesamt'], 0.0)
        self.assertEqual(auszug['positionen'][-1]['saldo'], 0.0)

    def test_kontoauszug_saldo_stimmt_mit_dem_nebenbuch_ueberein(self):
        self.auszahlung()
        self.assertEqual(D(str(baue_kontoauszug(self.pk)['saldo_gesamt'])), self.saldo()['saldo'])

    def test_stornierte_auszahlung_sichtbar_ohne_saldowirkung_und_ohne_gegenzeile(self):
        a = self.auszahlung()
        gas.storniere_auszahlung(a, self.user, 'Fehlbuchung, falscher Betrag')
        auszug = baue_kontoauszug(self.pk)
        (zeile,) = self.finde(auszug, auszahlung_id=str(a.pk))
        self.assertEqual((zeile['storniert'], zeile['status'], zeile['storniert_grund']), (True, 'storniert', 'Fehlbuchung, falscher Betrag'))
        self.assertIsNotNone(zeile['storniert_am'])
        self.assertEqual(auszug['saldo_gesamt'], 50.0)                       # 850 - 800: die stornierte Zeile zaehlt nicht
        self.assertEqual([p for p in auszug['positionen'] if p['id'] == str(a.storno_buchung_id)], [])     # Gegenbuchung nicht doppelt

    def test_kontoauszug_wj_filter(self):
        a = self.auszahlung()
        wj28 = lege_wj(self.objekt, jahr=2028, mit_konten=False)
        self.assertEqual(len(self.finde(baue_kontoauszug(self.pk, wirtschaftsjahr_id=str(self.wj.pk)), auszahlung_id=str(a.pk))), 1)
        self.assertEqual(self.finde(baue_kontoauszug(self.pk, wirtschaftsjahr_id=str(wj28.pk)), auszahlung_id=str(a.pk)), [])

    def test_rest_kontoauszug_und_saldenliste(self):
        self.auszahlung()
        r = self.client.get(f'/api/v1/personenkonten/{self.pk.pk}/kontoauszug/')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['saldo_gesamt'], 0.0)
        liste = self.client.get(f'/api/v1/personenkonten/mit-saldo/?objekt={self.objekt.pk}')
        self.assertEqual(liste.status_code, 200, liste.content)
        self.assertEqual([x['saldo_offen'] for x in liste.json() if x['id'] == str(self.pk.pk)], [0.0])


class J2ZumStichtagTest(AuszahlungsBasis):
    """T15: steuerpflichtiger Vertrag, Ueberzahlung 119,00 am 05.03., Auszahlung 20.03. (UST-Schalter an); die Warnliste zum Stichtag beruecksichtigt Datum und Storno."""

    def setUp(self):
        super().setUp()
        self.aktiviere_auszahlung(ust=True)
        self.z = self.zahle('119.00', date(2027, 3, 5), mv=self.mv)
        self.args = dict(bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Ueberweisung quittiert')

    def guthaben(self, stichtag):
        return [(g.zahlung_id, g.guthaben) for g in miet_guthaben_uebersicht(self.objekt, stichtag)]

    def auszahlen_20_03(self):
        return self.auszahlen(self.mv, '119.00', T_20_03, **self.args)

    def test_vor_der_auszahlung_119(self):
        self.assertEqual(self.guthaben(date(2027, 3, 15)), [(self.z.pk, D('119.00'))])

    def test_stichtag_15_03_119_31_03_leer(self):
        self.auszahlen_20_03()
        self.assertEqual(self.guthaben(date(2027, 3, 15)), [(self.z.pk, D('119.00'))])        # Auszahlung erst am 20.03.
        self.assertEqual(self.guthaben(date(2027, 3, 19)), [(self.z.pk, D('119.00'))])
        self.assertEqual(self.guthaben(date(2027, 3, 20)), [])
        self.assertEqual(self.guthaben(date(2027, 3, 31)), [])

    def test_teilauszahlung_mindert_nur_den_ausgezahlten_teil(self):
        self.auszahlen(self.mv, '19.00', T_20_03, **self.args)
        self.assertEqual(self.guthaben(date(2027, 3, 31)), [(self.z.pk, D('100.00'))])

    def test_storno_mit_ruecklauf_am_02_04_stichtag_31_03_leer_02_04_wieder_119(self):
        a = self.auszahlen_20_03()
        rl = self.kontoumsatz('119.00', T_02_04, zweck='Ruecklaeufer')
        gas.storniere_auszahlung(a, self.user, 'Ueberweisung kam zurueck', ruecklauf_kontoumsatz=rl)
        self.assertEqual(self.guthaben(date(2027, 3, 31)), [])
        self.assertEqual(self.guthaben(date(2027, 4, 1)), [])
        self.assertEqual(self.guthaben(T_02_04), [(self.z.pk, D('119.00'))])

    def test_storno_ohne_ruecklauf_wirkt_ab_dem_stornodatum(self):
        a = self.auszahlen_20_03()
        gas.storniere_auszahlung(a, self.user, 'Fehlbuchung, falscher Betrag')               # Stornodatum = 'heute' 15.12.2027
        self.assertEqual(self.guthaben(date(2027, 12, 14)), [])
        self.assertEqual(self.guthaben(date(2027, 12, 15)), [(self.z.pk, D('119.00'))])

    def test_j2_block_der_voranmeldung_leer_nach_der_auszahlung(self):
        vorher = uv.werte_aus([self.objekt], *MAERZ_ZEITRAUM).j2
        self.assertEqual((vorher.summe_ust_ist + vorher.summe_ust_soll, len(vorher.ist) + len(vorher.soll)), (D('19.00'), 1))
        self.auszahlen_20_03()
        nachher = uv.werte_aus([self.objekt], *MAERZ_ZEITRAUM).j2
        self.assertEqual((nachher.ist, nachher.soll, nachher.summe_ust_ist, nachher.summe_ust_soll), ((), (), D('0.00'), D('0.00')))

    def test_auszahlung_im_verbuchten_va_zeitraum_hindernis(self):
        UStVoranmeldung.objects.create(
            objekt=self.objekt, zeitraum_von=date(2027, 3, 1), zeitraum_bis=date(2027, 3, 31), zeitraum_art='monat', versteuerung='soll',
            ust_betrag=D('0.00'), zahllast=D('0.00'), vorschau_hash='x', erstellt_von=self.user,
        )
        vor = self.vorschau(self.mv, '119.00', T_20_03, **self.args)
        self.assertIn('va_zeitraum_verbucht', self.codes(vor))
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen_20_03()
        self.assertEqual(ctx.exception.fehlercode, 'va_zeitraum_verbucht')
        self.assertEqual(self.zustand(), n)
        # ausserhalb des Zeitraums (April) ist die Auszahlung moeglich
        self.assertEqual(self.codes(self.vorschau(self.mv, '119.00', date(2027, 4, 5), **self.args)), [])


class EBankingUndGenerischerRiegelTest(Mit850Basis):
    """T18: Buchung und Storno-Gegenbuchung einer Auszahlung lassen sich weder ueber E-Banking noch generisch stornieren/aendern."""

    def setUp(self):
        super().setUp()
        self.a = self.auszahlung()

    def test_ebanking_storno_des_kontoumsatzes_400(self):
        n = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            eb.storniere(Kontoumsatz.objects.get(pk=self.ku.pk), 'Falsch gebucht', self.user)
        self.assertEqual(ctx.exception.messages, [eb.MSG_GUTHABEN_AUSZAHLUNG_STORNO_AM_MIETERKONTO])
        self.assertIn('Guthaben-Auszahlungen am Mieterkonto stornieren', ctx.exception.messages[0])
        self.assertEqual(self.zustand(), n)

    def test_ebanking_storno_ruecklauf_und_ausgang_nach_ruecklauf_400(self):
        rl = self.kontoumsatz('50.00', T_20_03, zweck='Ruecklaeufer')
        gas.storniere_auszahlung(self.a, self.user, 'Ueberweisung kam zurueck', ruecklauf_kontoumsatz=rl)
        for ku in (rl, self.ku):                                                # Eingang mit Gegenbuchung und Ausgang (bleibt verbucht)
            with self.subTest(ku=str(ku.pk)), self.assertRaises(ValidationError) as ctx:
                eb.storniere(Kontoumsatz.objects.get(pk=ku.pk), 'Falsch gebucht', self.user)
            self.assertEqual(ctx.exception.messages, [eb.MSG_GUTHABEN_AUSZAHLUNG_STORNO_AM_MIETERKONTO])

    def test_rest_ebanking_storno_400(self):
        r = self.client.post(f'/api/v1/e-banking/bank-buchungen/{self.ku.pk}/storno/', {'begruendung': 'Falsch gebucht'}, format='json')
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('Guthaben-Auszahlungen am Mieterkonto stornieren', r.content.decode())

    def test_generischer_storno_der_auszahlungsbuchung_400(self):
        n = self.zustand()
        r = self.client.post(f'/api/v1/buchungen/{self.a.buchung_id}/stornieren/', {}, format='json')
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('Guthaben-Auszahlung', r.content.decode())
        self.assertEqual(self.zustand(), n)

    def test_generischer_storno_der_gegenbuchung_400_auch_beim_ruecklauf(self):
        rl = self.kontoumsatz('50.00', T_20_03, zweck='Ruecklaeufer')
        a = gas.storniere_auszahlung(self.a, self.user, 'Ueberweisung kam zurueck', ruecklauf_kontoumsatz=rl)
        for buchung_id in (a.buchung_id, a.storno_buchung_id):
            r = self.client.post(f'/api/v1/buchungen/{buchung_id}/stornieren/', {}, format='json')
            self.assertEqual(r.status_code, 400, r.content)

    def test_patch_delete_neu_buchen_400(self):
        buchung_id = self.a.buchung_id
        self.assertEqual(self.client.patch(f'/api/v1/buchungen/{buchung_id}/', {'buchungstext': 'x'}, format='json').status_code, 400)
        self.assertEqual(self.client.delete(f'/api/v1/buchungen/{buchung_id}/').status_code, 400)
        self.assertEqual(self.client.post(f'/api/v1/buchungen/{buchung_id}/neu-buchen/', {}, format='json').status_code, 400)
        self.assertTrue(Buchung.objects.filter(pk=buchung_id).exists())

    def test_normale_buchung_mit_personenkonto_bleibt_stornierbar_gepruefte_riegelfunktion(self):
        self.assertTrue(gas.buchung_gehoert_zu_auszahlung(self.a.buchung_id))
        self.assertFalse(gas.buchung_gehoert_zu_auszahlung(self.z.buchung_id))
        self.assertFalse(gas.buchung_gehoert_zu_auszahlung(None))


class KautionKontoumsatzPruefungTest(Mit850Basis):
    """Die Kontoumsatz-Pruefung der Kaution kennt aktive Auszahlungen (auch bei inkonsistentem Status) und Ruecklauf-Eingaenge."""

    @override_settings(MIET_KAUTION_AKTIV=True)
    def test_kontoumsatz_einer_aktiven_auszahlung_ist_verbucht(self):
        a = self.auszahlung()
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='1650', kontoname='Erhaltene Mietkautionen (Treuhand)', kontoart='standard')
        kaution = ks.lege_kaution_an(self.mv, self.user, soll_betrag=D('3000.00'), raten=ks.VORSCHLAG)
        Kontoumsatz.objects.filter(pk=self.ku.pk).update(status='importiert')          # inkonsistenter Stand: nur die Auszahlung verknuepft
        with self.assertRaises(ks.MietKautionKonflikt):
            ks._pruefe_kontoumsatz(kaution, Kontoumsatz.objects.get(pk=self.ku.pk), 'ausgang')
        gas.storniere_auszahlung(a, self.user, 'Fehlbuchung, falscher Betrag')            # storniert: der Umsatz ist wieder frei
        Kontoumsatz.objects.filter(pk=self.ku.pk).update(status='importiert')
        ks._pruefe_kontoumsatz(kaution, Kontoumsatz.objects.get(pk=self.ku.pk), 'ausgang')

    @override_settings(MIET_KAUTION_AKTIV=True)
    def test_ruecklauf_kontoumsatz_ist_verbucht(self):
        a = self.auszahlung()
        rl = self.kontoumsatz('50.00', T_20_03, zweck='Ruecklaeufer')
        gas.storniere_auszahlung(a, self.user, 'Ueberweisung kam zurueck', ruecklauf_kontoumsatz=rl)
        Kontoumsatz.objects.filter(pk=rl.pk).update(status='importiert')
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='1650', kontoname='Erhaltene Mietkautionen (Treuhand)', kontoart='standard')
        kaution = ks.lege_kaution_an(self.mv, self.user, soll_betrag=D('3000.00'), raten=ks.VORSCHLAG)
        with self.assertRaises(ks.MietKautionKonflikt):
            ks._pruefe_kontoumsatz(kaution, Kontoumsatz.objects.get(pk=rl.pk), 'eingang')


class GelernteRegelTest(AuszahlungsBasis):
    """Ein Ausgang an die IBAN eines Mieters mit auszahlbarem Guthaben wird nicht ueber eine gelernte Regel auf ein Aufwandskonto gebucht."""

    def setUp(self):
        super().setUp()
        p = mock.patch('apps.buchhaltung.services.ebanking_erkennungs_service._ki_vorschlag', return_value=None)
        p.start()
        self.addCleanup(p.stop)
        self.konto_55400 = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Strom', kontoart='standard', direktes_buchen=True)
        self.vz = 'Rueckzahlung'
        BankMatchRegel.objects.create(
            bankkonto=self.bankkonto, kontrahent_iban=IBAN, verwendungszweck_hash=verwendungszweck_hash(self.vz),
            gegenkonto=self.konto_55400, status='aktiv', erstellt_aus='manuell', trefferzahl=1, erstellt_von=self.user,
        )

    def erkenne(self, betrag='-50.00', iban=IBAN):
        return fuehre_erkennung_aus(self.kontoumsatz(betrag, T_10_03, iban=iban, zweck=self.vz))

    def test_mit_guthaben_regel_verworfen(self):
        self.zahle('50.00', MAERZ, mv=self.frei)
        ku = self.erkenne()
        self.assertNotEqual(ku.erkennungs_quelle, 'bank_match_regel')
        self.assertIsNone(ku.buchung_id)
        self.assertTrue(gas.ausgang_betrifft_mieterguthaben(ku))

    def test_ohne_guthaben_regel_bleibt_wirksam(self):
        ku = self.erkenne()
        self.assertEqual(ku.erkennungs_quelle, 'bank_match_regel')
        self.assertFalse(gas.ausgang_betrifft_mieterguthaben(ku))

    def test_nach_vollauszahlung_wieder_wirksam(self):
        self.zahle('50.00', MAERZ, mv=self.frei)
        self.auszahlen(self.frei, '50.00', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Ueberweisung quittiert')
        self.assertFalse(gas.ausgang_betrifft_mieterguthaben(self.kontoumsatz('-50.00', T_20_03)))

    def test_eingang_fremde_iban_und_kaution_ohne_wirkung(self):
        self.zahle('50.00', MAERZ, mv=self.frei)
        self.assertFalse(gas.ausgang_betrifft_mieterguthaben(self.kontoumsatz('50.00', T_20_03)))                    # Eingang
        self.assertFalse(gas.ausgang_betrifft_mieterguthaben(self.kontoumsatz('-50.00', T_20_03, iban=FREMD)))        # IBAN gehoert keinem Mieter
        MietZahlung.objects.all().update(quelle='kaution')
        self.assertFalse(gas.ausgang_betrifft_mieterguthaben(self.kontoumsatz('-50.00', T_20_03)))                   # Kaution ist nie auszahlbar


class VoranmeldungOhneKennzahlwirkungTest(AuszahlungsBasis):
    """T19: Kennzahlen, Zeilen und Abstimmungen der Voranmeldung sind mit und ohne Auszahlungen gleich (nur der J2-Hinweisblock darf sich aendern)."""

    def setUp(self):
        super().setUp()
        self.aktiviere_auszahlung(ust=True)
        self.sollstellung(MAERZ, mv=self.mv)
        self.zahle('1428.00', MAERZ, mv=self.mv)
        self.zahle('119.00', date(2027, 3, 5), mv=self.mv)                               # Ueberzahlung des steuerpflichtigen Vertrags
        self.sollstellung(MAERZ, mv=self.frei)
        self.zahle('850.00', MAERZ, mv=self.frei)                                         # Ueberzahlung 50 des steuerfreien Vertrags

    def snapshot(self):
        a = uv.werte_aus([self.objekt], *MAERZ_ZEITRAUM).als_dict()
        return {k: a[k] for k in ('zeilen', 'abstimmungen', 'nachmeldungen', 'warnungen', 'offene_fragen')}

    def test_kennzahlen_und_abstimmungen_byte_gleich(self):
        vorher = self.snapshot()
        self.assertTrue(vorher['zeilen'])
        self.auszahlen(self.mv, '119.00', T_20_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Ueberweisung quittiert')
        self.auszahlen(self.frei, '50.00', T_20_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Ueberweisung quittiert')
        self.assertEqual(self.snapshot(), vorher)

    def test_auch_nach_storno_byte_gleich(self):
        vorher = self.snapshot()
        a = self.auszahlen(self.mv, '119.00', T_20_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Ueberweisung quittiert')
        gas.storniere_auszahlung(a, self.user, 'Fehlbuchung, falscher Betrag')
        self.assertEqual(self.snapshot(), vorher)

    def test_vorschau_zum_verbuchen_ohne_neue_steuerbuchung(self):
        steuerbuchungen = Buchung.objects.exclude(steuer_kz='').count()
        self.auszahlen(self.mv, '119.00', T_20_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Ueberweisung quittiert')
        self.assertEqual(Buchung.objects.exclude(steuer_kz='').count(), steuerbuchungen)
        self.assertEqual(Buchung.objects.filter(buchungsart__nr='019', steuer_kz='').count(), 1)


class AbstimmungGA1Test(Mit850Basis):
    """A-GA1: Cache betrag_ausgezahlt = Teile aktiver Auszahlungen; Hauptbuch BA 019 abzueglich Gegenbuchungen = aktive Auszahlungen (nur Hinweise)."""

    def eintraege(self):
        return {e['kennung']: e for e in gas.abstimmung_guthaben_auszahlungen(self.objekt)}

    def pruefe_ok(self):
        e = self.eintraege()
        self.assertEqual([(k, v['status'], v['betrag']) for k, v in e.items()], [('A-GA1a', 'ok', D('0.00')), ('A-GA1b', 'ok', D('0.00'))])

    def test_ohne_auszahlung_ok(self):
        self.pruefe_ok()

    def test_mit_auszahlung_und_nach_storno_ok(self):
        a = self.auszahlung()
        self.pruefe_ok()
        self.assertIn('50,00', self.eintraege()['A-GA1b']['text'].replace('.', ','))
        gas.storniere_auszahlung(a, self.user, 'Fehlbuchung, falscher Betrag')
        self.pruefe_ok()

    def test_nach_ruecklauf_storno_ok(self):
        a = self.auszahlung()
        gas.storniere_auszahlung(a, self.user, 'Ueberweisung kam zurueck', ruecklauf_kontoumsatz=self.kontoumsatz('50.00', T_20_03))
        self.pruefe_ok()

    def test_cache_abweichung_wird_gemeldet(self):
        self.auszahlung()
        MietZahlung.objects.filter(pk=self.z.pk).update(betrag_ausgezahlt=D('40.00'))
        e = self.eintraege()['A-GA1a']
        self.assertEqual((e['status'], e['betrag']), ('hinweis', D('-10.00')))
        self.assertIn('1 Zahlung', e['text'])
        self.assertEqual(self.eintraege()['A-GA1b']['status'], 'ok')

    def test_hauptbuch_abweichung_wird_gemeldet(self):
        self.auszahlung()
        MietGuthabenAuszahlung.objects.update(betrag=D('45.00'))
        e = self.eintraege()['A-GA1b']
        self.assertEqual((e['status'], e['betrag']), ('hinweis', D('5.00')))

    def test_rest_abstimmung_und_liste(self):
        self.auszahlung()
        r = self.client.get(f'/api/v1/miet-guthaben-auszahlungen/abstimmung/?objekt={self.objekt.pk}')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual([(e['kennung'], e['status']) for e in r.json()['abstimmung']], [('A-GA1a', 'ok'), ('A-GA1b', 'ok')])
        liste = self.client.get(f'/api/v1/miet-guthaben-auszahlungen/?objekt={self.objekt.pk}').json()
        self.assertEqual(len(liste['abstimmung']), 2)
        self.assertNotIn('abstimmung', self.client.get('/api/v1/miet-guthaben-auszahlungen/').json())
