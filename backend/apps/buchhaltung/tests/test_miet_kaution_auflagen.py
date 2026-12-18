"""Stufe 4f-8a, Architekt-Review: B1 Positivliste der Geldkonten, W1 IBAN fremder Kaution, W2/W3 Netz und Constraints, W4 save() auf
bestehende Buchungen, W5 Sperre in verbuche(), W6 Quelle 'kaution', H1 409 im E-Banking-Storno, H3 K2."""
from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.buchhaltung.models import Buchung, Kontoumsatz, MietKaution, MietKautionBewegung
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services.ebanking_buchungs_service import verbuche
from apps.buchhaltung.services.miet_kaution_sperre_service import (
    MSG_KAUTION_BUCHUNG_FORMAL, MSG_KAUTION_NUR_SERVICE, KautionskontoGesperrt,
)
from apps.buchhaltung.services.miet_zahlung_service import MSG_QUELLE_KAUTION_8B, erfasse_miet_zahlung
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_kaution_hilfen import (
    FEB, JAN, MAERZ, KautionBasis, KautionSchalterAusBasis, weg_objekt_mit_konten,
)
from apps.konten.models import Konto
from apps.objekte.models import Bankkonto

EB = '/api/v1/e-banking/bank-buchungen/'
IBAN_KAUTION = 'DE89370400440532013000'


def konto_anlegen(wj, nr, name='Test'):
    return Konto.objects.get_or_create(wirtschaftsjahr=wj, kontonummer=nr, defaults={'kontoname': name, 'kontoart': 'standard'})[0]


class GeldkontoPositivlisteTest(KautionBasis):

    def setUp(self):
        super().setUp()
        self.k = self.neue_kaution('3000.00')
        for nr in ('1576', '1780', '16000'):
            konto_anlegen(self.wj, nr)

    def test_ist_geldkonto(self):
        class K:
            def __init__(self, nr):
                self.kontonummer = nr
        for nr in ('18000', '18100', '18911', '16000'):
            self.assertTrue(ks.ist_geldkonto(K(nr)), nr)
        for nr in ('90000', '1650', '1776', '1576', '1780', '41500', '16001', '180000', '1800', '13650', '14600'):
            self.assertFalse(ks.ist_geldkonto(K(nr)), nr)

    def test_eingang_ohne_kontoumsatz_nur_geldkonten(self):
        n = self.zustand()
        for nr in ('90000', '41500', '1650', '1776', '1576', '1780'):
            with self.assertRaisesMessage(ValidationError, 'kann nicht als Bankkonto eines Kautionseingangs dienen'):
                self.eingang(self.k, '100.00', FEB, bank=self.konto(nr))
        self.assertEqual(self.zustand(), n)
        for nr in ('18000', '18100', '16000'):
            self.eingang(self.k, '100.00', FEB, bank=self.konto(nr))
        self.assertEqual(self.bestand(self.k), D('300.00'))

    def test_umgehung_der_eroeffnung_ueber_90000_ist_zu(self):
        with self.assertRaises(ValidationError):
            ks.vorschau_eingang(self.k, D('100.00'), FEB, bank_sachkonto=self.konto('90000'), ohne_kontoumsatz_grund='x')
        self.assertFalse(Buchung.objects.exists())

    def test_anlagekonto_positivliste(self):
        for nr in ('90000', '41500', '1650', '1776'):
            with self.assertRaisesMessage(ValidationError, 'kann nicht als Anlagekonto der Kaution dienen'):
                self.neue_kaution('100.00', mv=self.neuer_vertrag(), anlage_bank_sachkonto=self.konto(nr))
            with self.assertRaises(ValidationError):
                ks.aendere_kaution(self.k, self.user, anlage_bank_sachkonto=self.konto(nr))
        self.neue_kaution('100.00', mv=self.neuer_vertrag(), anlage_bank_sachkonto=self.konto('18100'))
        self.neue_kaution('100.00', mv=self.neuer_vertrag(), anlage_bank_sachkonto=self.konto('16000'))

    def test_kontoumsatz_bank_sachkonto_none_oder_exakt_das_ermittelte(self):
        ku = self.neuer_kontoumsatz('100.00', FEB)               # Bewirtschaftungskonto -> 18000
        n = self.zustand()
        for nr in ('18100', '90000', '41500', '1650'):
            with self.assertRaises(ValidationError) as ctx:
                ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku, bank_sachkonto=self.konto(nr))
            self.assertTrue(
                'weicht ab' in str(ctx.exception) or 'kann nicht als Bankkonto' in str(ctx.exception), (nr, str(ctx.exception)),
            )
            with self.assertRaises(ValidationError):
                ks.vorschau_eingang(self.k, kontoumsatz=ku, bank_sachkonto=self.konto(nr))
        self.assertEqual(self.zustand(), n)
        # Uebersteuerung 18000 -> 18100 ausdruecklich benannt
        with self.assertRaisesMessage(ValidationError, 'weicht ab'):
            ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku, bank_sachkonto=self.konto('18100'))
        b = ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku, bank_sachkonto=self.konto('18000'))
        self.assertEqual(Buchung.objects.get(miet_kaution_bewegung=b).soll_konto.kontonummer, '18000')
        ku2 = self.neuer_kontoumsatz('100.00', MAERZ)
        b2 = ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku2)
        self.assertEqual(Buchung.objects.get(miet_kaution_bewegung=b2).soll_konto.kontonummer, '18000')


class FremdeKautionsIbanTest(KautionBasis):
    """W1: gehoert die IBAN des Umsatz-Bankkontos zum Anlagekonto einer ANDEREN Kaution desselben Objekts -> 400, kein Fallback."""

    def setUp(self):
        super().setUp()
        self.k_a = self.neue_kaution('3000.00', anlage_bank_sachkonto=self.konto('18100'), anlage_iban=IBAN_KAUTION)
        self.mv_b = self.neuer_vertrag()
        self.k_b = self.neue_kaution('2000.00', mv=self.mv_b)
        self.kautionsbank = Bankkonto.objects.create(
            objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Kaution', iban='DE89 3704 0044 0532 0130 00',
        )

    def ku_der_kautionsbank(self, betrag='500.00', datum=FEB):
        ku = self.neuer_kontoumsatz(betrag, datum)
        Kontoumsatz.objects.filter(pk=ku.pk).update(bankkonto=self.kautionsbank)
        return Kontoumsatz.objects.get(pk=ku.pk)

    def test_andere_kaution_harter_fehler_nichts_geschrieben(self):
        ku = self.ku_der_kautionsbank()
        n = self.zustand()
        with self.assertRaisesMessage(ValidationError, 'anderen Mietkaution'):
            ks.erfasse_eingang(self.k_b, None, None, self.user, kontoumsatz=ku)
        with self.assertRaises(ValidationError):
            ks.vorschau_eingang(self.k_b, kontoumsatz=ku)
        self.assertEqual(self.zustand(), n)

    def test_eigene_kaution_bucht_auf_anlagekonto(self):
        b = ks.erfasse_eingang(self.k_a, None, None, self.user, kontoumsatz=self.ku_der_kautionsbank())
        self.assertEqual(Buchung.objects.get(miet_kaution_bewegung=b).soll_konto.kontonummer, '18100')

    def test_eigene_iban_ohne_anlagesachkonto_harter_fehler(self):
        MietKaution.objects.filter(pk=self.k_a.pk).update(anlage_bank_sachkonto=None)
        self.k_a.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, 'ohne Bank-Sachkonto'):
            ks.erfasse_eingang(self.k_a, None, None, self.user, kontoumsatz=self.ku_der_kautionsbank())

    def test_normales_bankkonto_bleibt_unberuehrt(self):
        b = ks.erfasse_eingang(self.k_b, None, None, self.user, kontoumsatz=self.neuer_kontoumsatz('500.00', FEB))
        self.assertEqual(Buchung.objects.get(miet_kaution_bewegung=b).soll_konto.kontonummer, '18000')

    def test_kautionsbank_eines_anderen_objekts_zaehlt_nicht(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        fremd = lege_objekt('990493')
        self.assertEqual(MietKaution.objects.filter(objekt=fremd).count(), 0)
        MietKaution.objects.filter(pk=self.k_a.pk).update(anlage_iban='DE00000000000000000000')
        b = ks.erfasse_eingang(self.k_b, None, None, self.user, kontoumsatz=self.ku_der_kautionsbank())
        self.assertEqual(Buchung.objects.get(miet_kaution_bewegung=b).soll_konto.kontonummer, '18000')


class NetzUndConstraintsTest(KautionBasis):

    def setUp(self):
        super().setUp()
        self.k = self.neue_kaution('3000.00', raten=None)
        self.b = self.eingang(self.k, '100.00', FEB)

    def test_storno_gehoert_zur_selben_kaution_und_betrag_minus_original(self):
        k2 = self.neue_kaution('100.00', mv=self.neuer_vertrag(), raten=None)
        with self.assertRaisesMessage(ValidationError, 'selben Kaution'):
            ks._pruefe_storno_zu_original(k2, self.b, -self.b.betrag)
        with self.assertRaisesMessage(ValidationError, 'negativen Betrag'):
            ks._pruefe_storno_zu_original(self.k, self.b, D('-99.00'))
        ks._pruefe_storno_zu_original(self.k, self.b, -self.b.betrag)

    def test_kontoumsatz_hoechstens_eine_aktive_bewegung(self):
        ku = self.neuer_kontoumsatz('10.00', FEB)
        erste = MietKautionBewegung.objects.create(kaution=self.k, typ='eingang', betrag=D('10.00'), datum=FEB, kontoumsatz=ku, erstellt_von=self.user)
        with self.assertRaises(IntegrityError) as ctx, transaction.atomic():
            MietKautionBewegung.objects.create(kaution=self.k, typ='eingang', betrag=D('10.00'), datum=FEB, kontoumsatz=ku, erstellt_von=self.user)
        self.assertIn('uniq_kautbew_kontoumsatz_aktiv', str(ctx.exception))
        MietKautionBewegung.objects.filter(pk=erste.pk).update(storniert_am=erste.erstellt_am)       # storniert -> Umsatz wieder frei
        MietKautionBewegung.objects.create(kaution=self.k, typ='eingang', betrag=D('10.00'), datum=FEB, kontoumsatz=ku, erstellt_von=self.user)

    def test_storno_bewegung_traegt_nie_einen_kontoumsatz(self):
        ku = self.neuer_kontoumsatz('10.00', FEB)
        with self.assertRaises(IntegrityError) as ctx, transaction.atomic():
            MietKautionBewegung.objects.create(
                kaution=self.k, typ='storno', betrag=-self.b.betrag, datum=FEB, storno_von=self.b, kontoumsatz=ku, erstellt_von=self.user,
            )
        self.assertIn('ck_kautbew_storno_ohne_kontoumsatz', str(ctx.exception))

    def test_service_storno_laesst_kontoumsatz_beim_original_und_gibt_ihn_frei(self):
        ku = self.neuer_kontoumsatz('200.00', MAERZ)
        b = ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku)
        storno = self.storno(b)
        self.assertIsNone(storno.kontoumsatz_id)
        b.refresh_from_db()
        self.assertEqual((b.kontoumsatz_id, b.storniert_am is not None), (ku.pk, True))
        ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=Kontoumsatz.objects.get(pk=ku.pk))

    def kopf(self, **kw):
        daten = dict(
            objekt=self.objekt, betrag=D('5.00'), soll_konto=self.konto('18000'), haben_konto=self.konto('1650'),
            buchungsdatum=FEB, wirtschaftsjahr=self.wj, status='festgeschrieben', miet_kaution_bewegung=self.b,
        )
        daten.update(kw)
        return daten

    def test_buchung_mit_kautionsbewegung_ohne_personenkonto_und_steuerschluessel(self):
        for extra in ({'personenkonto': self.mv.personenkonto}, {'steuer_kz': 'ust_pflichtig'}, {'steuer_kz': 'nicht_steuerbar'}):
            n = Buchung.objects.count()
            with self.assertRaises(KautionskontoGesperrt) as ctx:
                Buchung.objects.create(**self.kopf(**extra))
            self.assertEqual(ctx.exception.messages, [MSG_KAUTION_BUCHUNG_FORMAL], extra)
            with self.assertRaises(KautionskontoGesperrt):
                Buchung.objects.bulk_create([Buchung(**self.kopf(**extra))])
            self.assertEqual(Buchung.objects.count(), n)
        Buchung.objects.create(**self.kopf())                                      # sauber: erlaubt


class SaveBestehenderBuchungTest(KautionBasis):
    """W4: save() mit neu auf 1650 gesetztem Konto-Bein wird im ZH/SEV-Objekt abgefangen; QuerySet.update bleibt dokumentierte Luecke."""

    def normal(self, **kw):
        daten = dict(objekt=self.objekt, betrag=D('5.00'), soll_konto=self.konto('18000'), haben_konto=self.konto('41500'),
                     buchungsdatum=FEB, wirtschaftsjahr=self.wj, status='festgeschrieben', erstellt_von=self.user)
        daten.update(kw)
        return Buchung.objects.create(**daten)

    def test_save_mit_geaendertem_konto_auf_1650_gesperrt(self):
        for feld, partner in (('haben_konto', 'soll_konto'), ('soll_konto', 'haben_konto')):
            b = self.normal()
            vorher = (b.soll_konto_id, b.haben_konto_id)
            setattr(b, feld, self.konto('1650'))
            with self.assertRaises(KautionskontoGesperrt) as ctx:
                b.save()
            self.assertEqual(ctx.exception.messages, [MSG_KAUTION_NUR_SERVICE])
            with self.assertRaises(KautionskontoGesperrt):
                b.save(update_fields=[feld])
            b.refresh_from_db()
            self.assertEqual((b.soll_konto_id, b.haben_konto_id), vorher, feld)

    def test_save_ohne_kontoaenderung_und_update_fields_ohne_konto_unberuehrt(self):
        b = self.normal()
        b.buchungstext = 'neu'
        b.save()
        b.save(update_fields=['buchungstext'])
        b.haben_konto = self.konto('1650')                 # nur im Speicher; nicht in update_fields -> wird nicht gespeichert, keine Pruefung
        b.save(update_fields=['buchungstext'])
        self.assertEqual(Buchung.objects.get(pk=b.pk).haben_konto.kontonummer, '41500')

    def test_queryset_update_bleibt_dokumentierte_luecke(self):
        b = self.normal()
        Buchung.objects.filter(pk=b.pk).update(haben_konto=self.konto('1650'))      # umgeht save() -> NICHT abgefangen (bekannte Luecke)
        b.refresh_from_db()
        self.assertEqual(b.haben_konto.kontonummer, '1650')
        # Altbestand auf 1650 ohne Kontoaenderung: weiteres save() (Text) bleibt moeglich, bricht keine Bestandsflows
        b.buchungstext = 'Altbestand'
        b.save()
        b.status = 'storniert'
        b.save(update_fields=['status'])

    def test_kautionsbuchung_mit_fk_bleibt_speicherbar(self):
        k = self.neue_kaution('3000.00', raten=None)
        bew = self.eingang(k, '100.00', FEB)
        buchung = Buchung.objects.get(miet_kaution_bewegung=bew)
        buchung.buchungstext = 'x'
        buchung.save()

    def test_weg_unveraendert_umhaengen_auf_1650_erlaubt(self):
        objekt, wj = weg_objekt_mit_konten()
        b = Buchung.objects.create(
            objekt=objekt, betrag=D('5.00'), soll_konto=self.konto('18000', wj), haben_konto=self.konto('55900', wj),
            buchungsdatum=FEB, wirtschaftsjahr=wj, status='festgeschrieben', erstellt_von=self.user,
        )
        b.haben_konto = self.konto('1650', wj)
        b.save()
        self.assertEqual(Buchung.objects.get(pk=b.pk).haben_konto.kontonummer, '1650')


class VerbucheSperreTest(KautionBasis):
    """W5: ``verbuche`` prueft den Status des Kontoumsatzes unter der Sperre (nicht den des uebergebenen, veralteten Objekts)."""

    def setUp(self):
        super().setUp()
        self.k = self.neue_kaution('3000.00')
        self.aufwand = konto_anlegen(self.wj, '55400', 'Aufwand')

    def test_eingang_zuerst_dann_sachkonto_mit_veraltetem_objekt(self):
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        veraltet = Kontoumsatz.objects.get(pk=ku.pk)                  # status 'importiert' im Speicher
        ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku)
        n = Buchung.objects.count()
        with self.assertRaisesMessage(ValidationError, 'bereits verbucht'):
            verbuche(veraltet, self.user, gegenkonto=self.aufwand)
        self.assertEqual(Buchung.objects.count(), n)

    def test_sachkonto_zuerst_dann_kautionseingang(self):
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        veraltet = Kontoumsatz.objects.get(pk=ku.pk)
        verbuche(ku, self.user, gegenkonto=self.aufwand)
        with self.assertRaises(ValidationError):
            ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=veraltet)
        self.assertFalse(MietKautionBewegung.objects.exists())

    def test_storniert_wird_ebenfalls_unter_sperre_erkannt(self):
        ku = self.neuer_kontoumsatz('10.00', FEB)
        veraltet = Kontoumsatz.objects.get(pk=ku.pk)
        Kontoumsatz.objects.filter(pk=ku.pk).update(status='storniert')
        with self.assertRaisesMessage(ValidationError, 'storniert'):
            verbuche(veraltet, self.user, gegenkonto=self.aufwand)

    def test_verhaltensneutral_normaler_ablauf(self):
        ku = self.neuer_kontoumsatz('50.00', FEB)
        b = verbuche(ku, self.user, gegenkonto=self.aufwand)
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id, b.betrag), ('verbucht', b.pk, D('50.00')))


class QuelleKautionTest(KautionBasis):

    def test_quelle_kaution_ausserhalb_des_kautionsservice_abgelehnt(self):
        self.sollstellung(FEB)
        n = Buchung.objects.count()
        with self.assertRaises(ValidationError) as ctx:
            erfasse_miet_zahlung(self.mv.personenkonto, self.konto('18000'), D('100.00'), date(2027, 2, 10), self.user, quelle='kaution')
        self.assertEqual(ctx.exception.messages, [MSG_QUELLE_KAUTION_8B])
        self.assertIn('4f-8b', MSG_QUELLE_KAUTION_8B)
        with self.assertRaises(ValidationError):
            erfasse_miet_zahlung(self.mv.personenkonto, self.konto('1650'), D('100.00'), date(2027, 2, 10), self.user, quelle='kaution')
        self.assertEqual(Buchung.objects.count(), n)

    def test_1650_bei_anderen_quellen_weiter_gesperrt(self):
        for quelle in ('manuell', 'ebanking', 'lastschrift'):
            with self.assertRaises(ValidationError):
                erfasse_miet_zahlung(self.mv.personenkonto, self.konto('1650'), D('100.00'), date(2027, 2, 10), self.user, quelle=quelle)

    def test_vorbereitung_1650_bei_quelle_kaution_in_der_pruefung_zugelassen(self):
        from apps.buchhaltung.services.miet_zahlung_service import _pruefe_bank_nicht_ust_verrechnungskonto
        _pruefe_bank_nicht_ust_verrechnungskonto(self.objekt, self.konto('1650'), 'kaution')
        with self.assertRaises(ValidationError):
            _pruefe_bank_nicht_ust_verrechnungskonto(self.objekt, self.konto('1650'), 'manuell')


class EbankingStornoStatusTest(KautionSchalterAusBasis):
    """H1: MietKautionKonflikt im E-Banking-Storno -> 409 (sonst 400)."""

    def test_schalter_aus_409_und_nichts_geschrieben(self):
        k = self.neue_kaution('3000.00')
        ku = self.neuer_kontoumsatz('500.00', FEB)
        with self._ohne_schalter():
            ks.erfasse_eingang(k, None, None, self.user, kontoumsatz=ku)
        n = Buchung.objects.count()
        resp = self.client.post(f'{EB}{ku.pk}/storno/', {'begruendung': 'Fehlzuordnung'}, format='json')
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertIn('MIET_KAUTION_AKTIV', resp.json()['error'])
        self.assertEqual(Buchung.objects.count(), n)

    def test_fachfehler_bleibt_400(self):
        ku = self.neuer_kontoumsatz('500.00', FEB)
        resp = self.client.post(f'{EB}{ku.pk}/storno/', {'begruendung': 'x'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)


class K2NurPruefbareKautionenTest(KautionBasis):
    """H3: K2 zaehlt nur Barkautionen, deren Anlagekonto in den geprueften Kontonummern liegt."""

    def test_kaution_ohne_anlagekonto_verfaelscht_k2_nicht(self):
        k_mit = self.neue_kaution('3000.00', anlage_bank_sachkonto=self.konto('18100'))
        k_ohne = self.neue_kaution('2000.00', mv=self.neuer_vertrag())
        self.eingang(k_mit, '1000.00', FEB, bank=self.konto('18100'))
        self.eingang(k_ohne, '700.00', FEB, bank=self.bank_konto)                      # auf 18000, kein Anlagekonto
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual((a['k2']['bar_bestand'], a['k2']['kautionsbank_saldo'], a['k2']['status']), (D('1000.00'), D('1000.00'), 'ok'))
        self.assertEqual((a['k1']['nebenbuch_summe'], a['k1']['status']), (D('1700.00'), 'ok'))


class ResetTestdatenMitKautionTest(KautionBasis):
    """config/urls.py ``reset_testdaten`` loest die PROTECT-Ketten der Mietkaution (Bewegung -> Kontoumsatz/Bewegung, Buchung -> Bewegung)."""

    def test_reset_laeuft_mit_kautionsdaten_durch_stammdaten_bleiben(self):
        from apps.personen.models import Mietvertrag
        k = self.neue_kaution('3000.00')
        ku = self.neuer_kontoumsatz('500.00', FEB)
        ks.erfasse_eingang(k, None, None, self.user, kontoumsatz=ku)
        b2 = self.eingang(k, '100.00', MAERZ)
        self.storno(b2)
        self.eroeffnung(k, '200.00', JAN)
        self.assertEqual(MietKautionBewegung.objects.count(), 4)
        self.user.email = 'p.maurer@demme-immobilien.de'
        self.user.save(update_fields=['email'])
        resp = self.client.post('/api/v1/reset-testdaten/')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual((MietKautionBewegung.objects.count(), MietKaution.objects.count(), Buchung.objects.count(),
                          Kontoumsatz.objects.count()), (0, 0, 0, 0))
        self.assertTrue(Mietvertrag.objects.filter(pk=self.mv.pk).exists())
