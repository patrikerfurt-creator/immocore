"""Stufe 4f-8b: Aufteilung (Split) eines Eingangs-Kontoumsatzes in Kautionsanteil und Mietanteil.

Summe exakt, ein gemeinsamer Hash, atomar, Kontoumsatz nur einmal verbucht (``Kontoumsatz.buchung`` = Kautionsbuchung), Storno nur gemeinsam.
"""
from unittest import mock

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import Buchung, MietKautionBewegung, MietZahlung
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services import miet_kaution_split_service as split
from apps.buchhaltung.services.miet_zahlung_service import hebe_zuordnung_auf, storniere_miet_zahlung
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_kaution_8b_hilfen import Kaution8bBasis
from apps.buchhaltung.tests.miet_kaution_hilfen import FEB, MAERZ


class SplitTest(Kaution8bBasis):

    def setUp(self):
        super().setUp()
        self.k = self.kaution_mit_anlage('1000.00')
        self.ss = self.sollstellung(FEB)                                  # 1428 brutto offen
        self.ku = self.neuer_kontoumsatz('2428.00', MAERZ)

    def test_vorschau_summe_exakt_zwei_buchungssaetze_und_schreibt_nichts(self):
        n = self.zustand()
        vor = split.vorschau_split(self.k, self.ku, D('1000.00'))
        self.assertEqual(self.zustand(), n)
        self.assertEqual((vor['kaution_betrag'], vor['miet_betrag'], vor['summe']), (D('1000.00'), D('1428.00'), D('2428.00')))
        self.assertEqual(len(vor['buchungszeilen']), 2)
        self.assertEqual((vor['bestand_nachher'], vor['offen_nachher']), (D('1000.00'), D('0.00')))
        self.assertEqual(vor['tilgung'][0]['vorgesehen'], D('1428.00'))
        self.assertTrue(vor['vorschau_hash'])

    def test_buchung_kautionsanteil_und_mietanteil_atomar_kontoumsatz_einmal(self):
        b = self.teile(self.k, self.ku, '1000.00')
        self.ku.refresh_from_db()
        z = b.split_miet_zahlung
        kaution_buchung = Buchung.objects.get(miet_kaution_bewegung=b)
        self.assertEqual((b.typ, b.betrag, b.kontoumsatz_id, b.datum), ('eingang', D('1000.00'), self.ku.pk, MAERZ))
        self.assertEqual((kaution_buchung.soll_konto.kontonummer, kaution_buchung.haben_konto.kontonummer, kaution_buchung.buchungsart.nr),
                         ('18000', '1650', '048'))
        self.assertEqual((z.betrag, z.quelle, z.kontoumsatz_id), (D('1428.00'), 'ebanking', None))
        self.assertEqual((self.ku.status, self.ku.buchung_id), ('verbucht', kaution_buchung.pk))      # einmal verbucht
        self.assertEqual(z.betrag + b.betrag, self.ku.betrag)
        self.ss.refresh_from_db()
        self.assertEqual(self.ss.ist_betrag, D('1428.00'))
        self.assertEqual(self.bestand_db(self.k), D('1000.00'))
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual(a['k1']['status'], 'ok')
        # Mietanteil ist normale Mietzahlung (Kopf Soll Bank / Haben Personenkonto), KEIN Kautionskonto-Bein
        kopf = z.buchung
        self.assertEqual((kopf.soll_konto.kontonummer, kopf.personenkonto_id), ('18000', self.mv.personenkonto.pk))

    def test_hash_pflicht_und_veraltet_409_nichts_geschrieben(self):
        vor = split.vorschau_split(self.k, self.ku, D('1000.00'))
        n = self.zustand()
        with self.assertRaises(ValidationError):
            split.erfasse_split(self.k, self.ku, D('1000.00'), self.user, vorschau_hash=None)
        self.assertEqual(self.zustand(), n)
        self.sollstellung(MAERZ)                                                      # neue offene Forderung: Tilgung aendert sich
        with self.assertRaises(ks.MietKautionKonflikt):
            split.erfasse_split(self.k, self.ku, D('1000.00'), self.user, vorschau_hash=vor['vorschau_hash'])
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_hash_haengt_von_der_aufteilung_ab(self):
        h1 = split.vorschau_split(self.k, self.ku, D('1000.00'))['vorschau_hash']
        h2 = split.vorschau_split(self.k, self.ku, D('900.00'))['vorschau_hash']
        self.assertNotEqual(h1, h2)

    def test_atomar_fehler_nach_mietanteil_rollt_alles_zurueck(self):
        vor = split.vorschau_split(self.k, self.ku, D('1000.00'))
        n = self.zustand()
        with mock.patch.object(ks, '_setze_kontoumsatz_verbucht', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                split.erfasse_split(self.k, self.ku, D('1000.00'), self.user, vorschau_hash=vor['vorschau_hash'])
        self.assertEqual(self.zustand(), n)
        self.assertEqual((MietZahlung.objects.count(), MietKautionBewegung.objects.count()), (0, 0))
        self.ss.refresh_from_db()
        self.assertEqual(self.ss.ist_betrag, D('0.00'))

    def test_kontoumsatz_nur_einmal_verbuchbar(self):
        self.teile(self.k, self.ku, '1000.00')
        with self.assertRaises((ValidationError, ks.MietKautionKonflikt)):
            split.vorschau_split(self.k, self.ku, D('1000.00'))
        with self.assertRaises((ValidationError, ks.MietKautionKonflikt)):
            ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=self.ku)
        self.assertEqual(MietKautionBewegung.objects.count(), 1)

    def test_anteil_grenzen(self):
        for betrag, meldung in (('0.00', None), ('-5.00', None), ('2428.00', 'kleiner sein als der Umsatz'), ('2500.00', None),
                                ('1000.01', 'übersteigt die offene Kaution')):
            with self.subTest(betrag=betrag), self.assertRaises(ValidationError) as ctx:
                split.vorschau_split(self.k, self.ku, D(betrag))
            if meldung:
                self.assertIn(meldung, ctx.exception.messages[0])

    def test_nur_in_phase_laufend(self):
        self.abrechnung(self.k)
        with self.assertRaisesMessage(ValidationError, 'laufenden Mietverhältnis'):
            split.vorschau_split(self.k, self.ku, D('1000.00'))

    def test_ausgang_wird_abgelehnt(self):
        ku = self.neuer_kontoumsatz('-500.00', MAERZ)
        with self.assertRaises(ValidationError):
            split.vorschau_split(self.k, ku, D('100.00'))

    def test_mietanteil_ueber_offene_posten_wird_guthaben_mit_hinweis(self):
        ku = self.neuer_kontoumsatz('3000.00', MAERZ)
        vor = split.vorschau_split(self.k, ku, D('1000.00'))
        self.assertEqual((vor['miet_betrag'], vor['guthaben']), (D('2000.00'), D('572.00')))

    def test_storno_nur_gemeinsam_beide_teile_und_kontoumsatz_frei(self):
        b = self.teile(self.k, self.ku, '1000.00')
        z = b.split_miet_zahlung
        s = self.storno(b)
        b.refresh_from_db()
        z.refresh_from_db()
        self.ku.refresh_from_db()
        self.ss.refresh_from_db()
        self.assertEqual((s.typ, s.betrag), ('storno', D('-1000.00')))
        self.assertIsNotNone(b.storniert_am)
        self.assertIsNotNone(z.storniert_am)
        self.assertEqual((self.ss.ist_betrag, self.bestand_db(self.k)), (D('0.00'), D('0.00')))
        self.assertNotEqual(self.ku.status, 'verbucht')
        self.assertIsNone(self.ku.buchung_id)
        self.assertEqual(ks.abstimmung_miet_kautionen(self.objekt)['k1']['status'], 'ok')
        self.assertEqual(self.hauptbuch_1650(), D('0.00'))

    def test_mietanteil_einzeln_nicht_stornierbar(self):
        b = self.teile(self.k, self.ku, '1000.00')
        z = b.split_miet_zahlung
        with self.assertRaises(ValidationError):
            storniere_miet_zahlung(z, 'Fehler', self.user)
        z.refresh_from_db()
        self.assertIsNone(z.storniert_am)

    def test_tilgung_des_mietanteils_umbuchbar_beruehrt_kaution_nicht_und_gesamtstorno_bleibt_moeglich(self):
        b = self.teile(self.k, self.ku, '1000.00')
        z = b.split_miet_zahlung
        hebe_zuordnung_auf(z, 'andere Forderung', self.user)
        self.ss.refresh_from_db()
        self.assertEqual(self.ss.ist_betrag, D('0.00'))
        self.assertEqual(self.bestand_db(self.k), D('1000.00'))
        self.ku.refresh_from_db()
        self.assertEqual(self.ku.status, 'verbucht')
        self.storno(b)
        z.refresh_from_db()
        self.assertIsNotNone(z.storniert_am)
        self.assertEqual(self.bestand_db(self.k), D('0.00'))
        self.assertEqual(ks.abstimmung_miet_kautionen(self.objekt)['k1']['status'], 'ok')

    def test_nach_storno_erneut_aufteilbar(self):
        b = self.teile(self.k, self.ku, '1000.00')
        self.storno(b)
        b2 = self.teile(self.k, self.ku, '800.00')
        self.assertEqual((b2.betrag, b2.split_miet_zahlung.betrag), (D('800.00'), D('1628.00')))
        self.assertEqual(self.bestand_db(self.k), D('800.00'))

    def test_mietsaldo_und_bestand_unabhaengig(self):
        saldo_vorher = self.pk_saldo()
        self.teile(self.k, self.ku, '1000.00')
        self.assertEqual(self.pk_saldo() - saldo_vorher, D('1428.00'))                  # nur der Mietanteil wirkt auf das Mieterkonto
