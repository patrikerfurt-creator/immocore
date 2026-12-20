"""Stufe GA-2: Quellen der Auszahlung - USt-Schalter (Design T9), Kaution/Split-Mietanteil nie auszahlbar (T10), Lastschrift-Erstattungsfrist und
Ruecklastschrift nach der Auszahlung (T11), abgeschlossener Voranmeldungszeitraum.
"""
from datetime import date

from django.db import IntegrityError, transaction
from django.test import override_settings

from apps.buchhaltung.models import Buchung, MietKautionBewegung, MietZahlung, UStVoranmeldung
from apps.buchhaltung.services import miet_guthaben_auszahlung_service as gas
from apps.buchhaltung.services.miet_zahlung_service import ruecklastschrift_miet_zahlung
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_guthaben_auszahlung_hilfen import FEB, MAERZ, AuszahlungsBasis, AuszahlungsMixin
from apps.buchhaltung.tests.miet_kaution_8b_hilfen import Kaution8bBasis
from apps.buchhaltung.tests.miet_kaution_hilfen import MAERZ as KAUTION_MAERZ

T_10_03 = date(2027, 3, 10)


class UstSchalterTest(AuszahlungsBasis):
    """T9: Guthaben eines steuerpflichtigen Vertrags (USt-Option) nur mit ``MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV``."""

    def setUp(self):
        super().setUp()
        self.setze_iban(self.mv)
        self.z = self.zahle('59.50', FEB)                                       # Ueberzahlung ohne offene SS auf dem steuerpflichtigen Vertrag
        self.args = dict(bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')

    def test_schalter_aus_409_ust_schalter_aus_nichts_geschrieben(self):
        vor = self.vorschau(self.mv, '59.50', T_10_03, **self.args)
        self.assertEqual((self.codes(vor), vor['ust_noetig'], vor['ausfuehrbar'], vor['schalter']['ust_aktiv']), (['ust_schalter_aus'], True, False, False))
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungKonflikt) as ctx:
            self.auszahlen(self.mv, '59.50', T_10_03, **self.args)
        self.assertEqual(ctx.exception.fehlercode, 'ust_schalter_aus')
        self.assertEqual(self.zustand(), n)

    def test_schalter_an_ok_ohne_ust_buchung(self):
        with override_settings(MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV=True):
            a = self.auszahlen(self.mv, '59.50', T_10_03, **self.args)
        self.assertEqual(self.zeilen_der_auszahlung(a), [('PK', '18000', D('59.50'), '', '019', T_10_03)])
        self.z.refresh_from_db()
        self.assertEqual((self.z.betrag_ausgezahlt, self.z.guthaben), (D('59.50'), D('0.00')))
        self.assertFalse(Buchung.objects.filter(buchungsdatum=T_10_03, steuer_kz__gt='').exists())

    def test_steuerfreier_vertrag_braucht_den_schalter_nicht(self):
        self.zahle('10.00', FEB, mv=self.frei)
        vor = self.vorschau(self.frei, '10.00', T_10_03, **self.args)
        self.assertEqual((self.codes(vor), vor['ust_noetig']), ([], False))

    def test_verbuchte_voranmeldung_im_auszahlungszeitraum_sperrt_steuerpflichtiges_guthaben(self):
        UStVoranmeldung.objects.create(
            objekt=self.objekt, zeitraum_von=MAERZ, zeitraum_bis=date(2027, 3, 31), zeitraum_art='monat', versteuerung='soll',
            ust_betrag=D('0.00'), zahllast=D('0.00'), vorschau_hash='x', erstellt_von=self.user,
        )
        with override_settings(MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV=True):
            vor = self.vorschau(self.mv, '59.50', T_10_03, **self.args)
            self.assertEqual(self.codes(vor), ['va_zeitraum_verbucht'])
            with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
                self.auszahlen(self.mv, '59.50', T_10_03, **self.args)
            self.assertEqual(ctx.exception.fehlercode, 'va_zeitraum_verbucht')
            vor_april = self.vorschau(self.mv, '59.50', date(2027, 4, 10), **self.args)         # anderer Zeitraum: frei
            self.assertEqual(self.codes(vor_april), [])

    def test_voranmeldung_sperrt_steuerfreien_vertrag_nicht(self):
        UStVoranmeldung.objects.create(
            objekt=self.objekt, zeitraum_von=MAERZ, zeitraum_bis=date(2027, 3, 31), zeitraum_art='monat', versteuerung='soll',
            ust_betrag=D('0.00'), zahllast=D('0.00'), vorschau_hash='x', erstellt_von=self.user,
        )
        self.zahle('10.00', FEB, mv=self.frei)
        a = self.auszahlen(self.frei, '10.00', T_10_03, **self.args)
        self.assertEqual(a.betrag, D('10.00'))


class KautionQuelleTest(AuszahlungsMixin, Kaution8bBasis):
    """T10: Kautions-Verrechnung (quelle 'kaution') und der Mietanteil einer aufgeteilten Ueberweisung sind nie auszahlbar."""

    def setUp(self):
        super().setUp()
        self.aktiviere_auszahlung(ust=True)
        self.setze_iban(self.mv)
        self.args = dict(bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')

    def test_zahlung_mit_quelle_kaution_ist_nicht_auszahlbar(self):
        z = self.neue_zahlung('100.00', quelle='kaution')
        vor = self.vorschau(self.mv, '10.00', date(2027, 4, 1), zahlung_ids=[z.pk], **self.args)
        self.assertIn('quelle_kaution', self.codes(vor))
        self.assertEqual(vor['teile'], [])
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen(self.mv, '10.00', date(2027, 4, 1), zahlung_ids=[z.pk], **self.args)
        self.assertEqual(ctx.exception.fehlercode, 'quelle_kaution')

    def test_ohne_auswahl_wird_die_kautionszahlung_still_uebergangen_und_es_fehlt_guthaben(self):
        self.neue_zahlung('100.00', quelle='kaution')
        vor = self.vorschau(self.mv, '10.00', date(2027, 4, 1), **self.args)
        self.assertEqual(sorted(self.codes(vor)), ['betrag_ueber_guthaben', 'quelle_kaution'])
        self.assertEqual(vor['auszahlbar_gesamt'], D('0.00'))

    def test_db_netz_kaution_nie_ausgezahlt(self):
        z = self.neue_zahlung('100.00', quelle='kaution')
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietZahlung.objects.filter(pk=z.pk).update(betrag_ausgezahlt=D('1.00'))

    def test_mietanteil_einer_aufgeteilten_ueberweisung_ist_nicht_auszahlbar(self):
        k = self.kaution_mit_anlage('1000.00')
        ku = self.neuer_kontoumsatz('1500.00', KAUTION_MAERZ)                    # 1000 Kaution + 500 Mietanteil (keine offene SS: der Mietanteil bleibt Guthaben)
        b = self.teile(k, ku, '1000.00')
        mietanteil = b.split_miet_zahlung
        mietanteil.refresh_from_db()
        self.assertEqual((mietanteil.quelle, mietanteil.guthaben), ('ebanking', D('500.00')))
        self.assertTrue(MietKautionBewegung.objects.filter(split_miet_zahlung=mietanteil, storniert_am__isnull=True).exists())
        vor = self.vorschau(self.mv, '100.00', date(2027, 4, 1), zahlung_ids=[mietanteil.pk], **self.args)
        self.assertIn('quelle_kaution', self.codes(vor))
        vor2 = self.vorschau(self.mv, '100.00', date(2027, 4, 1), **self.args)
        self.assertEqual(sorted(self.codes(vor2)), ['betrag_ueber_guthaben', 'quelle_kaution'])
        n = self.zustand_ga()
        with self.assertRaises(gas.GuthabenAuszahlungFehler):
            self.auszahlen(self.mv, '100.00', date(2027, 4, 1), **self.args)
        self.assertEqual(self.zustand_ga(), n)

    def test_normale_ueberzahlung_neben_dem_split_bleibt_auszahlbar(self):
        k = self.kaution_mit_anlage('1000.00')
        ku = self.neuer_kontoumsatz('1500.00', KAUTION_MAERZ)
        self.teile(k, ku, '1000.00')
        normal = self.zahle('40.00', date(2027, 3, 5))
        a = self.auszahlen(self.mv, '40.00', date(2027, 4, 1), **self.args)
        self.assertEqual([(t.zahlung_id, t.betrag) for t in a.teile.all()], [(normal.pk, D('40.00'))])

    def zustand_ga(self):
        from apps.buchhaltung.models import MietGuthabenAuszahlung
        return (Buchung.objects.count(), MietGuthabenAuszahlung.objects.count(), sorted(MietZahlung.objects.values_list('pk', 'betrag_ausgezahlt')))


class LastschriftTest(AuszahlungsBasis):
    """T11: Guthaben aus einer Lastschrift erst 56 Tage nach dem Einzug; Ruecklastschrift nach der Auszahlung bleibt moeglich, danach kein Storno der Auszahlung."""

    def setUp(self):
        super().setUp()
        self.z = self.zahle('800.00', MAERZ, mv=self.frei, bank=self.konto_13650(), quelle='lastschrift')         # Einzug 01.03.2027, Guthaben 800 (SS storniert/keine)
        self.args = dict(bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Rueckueberweisung quittiert')

    def test_tag_55_hindernis_tag_56_ok(self):
        vor = self.vorschau(self.frei, '800.00', date(2027, 4, 25), **self.args)
        self.assertEqual(sorted(self.codes(vor)), ['betrag_ueber_guthaben', 'lastschrift_erstattungsfrist'])
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen(self.frei, '800.00', date(2027, 4, 25), **self.args)
        self.assertIn(ctx.exception.fehlercode, ('betrag_ueber_guthaben', 'lastschrift_erstattungsfrist'))
        self.assertEqual(self.zustand(), n)
        a = self.auszahlen(self.frei, '800.00', date(2027, 4, 26), **self.args)
        self.assertEqual((a.betrag, a.datum), (D('800.00'), date(2027, 4, 26)))

    def test_ausdruecklich_gewaehlte_lastschrift_vor_der_frist_ist_hindernis(self):
        vor = self.vorschau(self.frei, '100.00', date(2027, 4, 25), zahlung_ids=[self.z.pk], **self.args)
        self.assertIn('lastschrift_erstattungsfrist', self.codes(vor))

    def test_andere_quelle_wird_vor_der_gesperrten_lastschrift_genutzt(self):
        manuell = self.zahle('50.00', date(2027, 3, 20), mv=self.frei)
        a = self.auszahlen(self.frei, '50.00', date(2027, 4, 1), **self.args)
        self.assertEqual([(t.zahlung_id, t.betrag) for t in a.teile.all()], [(manuell.pk, D('50.00'))])

    def test_ruecklastschrift_nach_der_auszahlung_saldo_minus_800_storno_der_auszahlung_409(self):
        a = self.auszahlen(self.frei, '800.00', date(2027, 4, 26), **self.args)
        ruecklastschrift_miet_zahlung(self.z, self.user, 'Widerspruch des Kontoinhabers', date(2027, 5, 10), self.bank_konto)
        self.z.refresh_from_db()
        self.assertEqual((self.z.status, self.z.betrag_zugeordnet, self.z.betrag_ausgezahlt, self.z.guthaben), ('zurueckgegeben', D('0.00'), D('800.00'), D('0.00')))
        self.assertEqual(self.pk_saldo(self.frei), D('-800.00'))               # 800 Eingang - 800 Auszahlung - 800 Ruecklastschrift
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungKonflikt) as ctx:
            gas.storniere_auszahlung(a, self.user, 'Fehlbuchung, falscher Mieter')
        self.assertEqual(ctx.exception.fehlercode, 'quelle_nicht_aktiv')
        self.assertEqual(self.zustand(), n)
        a.refresh_from_db()
        self.assertEqual(a.status, 'aktiv')
