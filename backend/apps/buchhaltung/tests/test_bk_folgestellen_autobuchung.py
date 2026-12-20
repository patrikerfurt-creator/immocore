"""Phase 6c-4: Auto-Buchung Mieterzahlungen und BK-Abrechnung - eine Zahlung, die eine BK-Nachzahlung beruehren wuerde, wird mit ``nicht_miete_typ`` abgelehnt (Pflichttests):
Probelauf und scharf buchen nichts; eine BK-Gutschrift (``bk_erstattung``) ist nie ein Kandidat (Kandidaten sind eingehende Kontoumsaetze) und blockiert die normale Miete nicht.

Die BK-Nachzahlung wird hier aus einer Miet-Sollstellung des Autobuchungs-Aufbaus durch Typwechsel (QuerySet) nachgebildet: das Pruefregelwerk liest nur ``typ``, Betrag und Status.
"""
from apps.buchhaltung.models import MietSollstellung, MietZahlung
from apps.buchhaltung.services import miet_autobuchung_service as autobuchung
from apps.buchhaltung.tests.miet_autobuchung_9b_hilfen import D, FEB, ScharfBasis, svc
from apps.buchhaltung.tests.miet_zahlung_hilfen import MAERZ
from apps.buchhaltung.tests.miet_autobuchung_hilfen import AutobuchungBasis


def als_bk_nachzahlung(ss):
    """Macht aus der Sollstellung eine BK-Nachzahlung (typ 'bk_abrechnung', keine Monatswerte - Constraint ``ck_miet_ss_bk_form``)."""
    MietSollstellung.objects.filter(pk=ss.pk).update(typ='bk_abrechnung', kaltmiete_monat=D('0.00'), nk_monat=D('0.00'))
    ss.refresh_from_db()
    return ss


class AblehnungTest(AutobuchungBasis):

    def test_zahlung_auf_bk_nachzahlung_wird_abgelehnt(self):
        als_bk_nachzahlung(self.sollstellung())
        self.assert_grund(self.ku(), 'nicht_miete_typ')

    def test_grundtext_nennt_die_bk_abrechnung(self):
        self.assertIn('BK-Abrechnung', svc.GRUND_TEXTE['nicht_miete_typ'])

    def test_miete_plus_bk_nachzahlung_in_einer_zahlung_wird_abgelehnt(self):
        als_bk_nachzahlung(self.sollstellung(FEB))
        self.sollstellung(MAERZ)
        ku = self.ku(betrag='2400.00')
        self.assertIn('nicht_miete_typ', self.pruefe(ku).gruende)

    def test_reine_miete_bleibt_buchbar(self):
        self.sollstellung()
        self.assert_buchen(self.ku())


class ScharfTest(ScharfBasis):

    def test_scharf_bucht_keine_zahlung_auf_bk_nachzahlung(self):
        als_bk_nachzahlung(self.sollstellung())
        ku = self.ku()
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher)                                   # keine Buchung, keine Zahlung, Umsatz unveraendert
        self.assertIsNone(self.zahlung_zu(ku))
        e = self.entscheid(ku)
        self.assertEqual(e.ergebnis, 'abgelehnt')
        self.assertIn('nicht_miete_typ', e.gruende)
        ss = MietSollstellung.objects.get(typ='bk_abrechnung')
        self.assertEqual(ss.ist_betrag, D('0.00'))

    def test_probelauf_schreibt_nur_den_entscheid(self):
        als_bk_nachzahlung(self.sollstellung())
        ku = self.ku()
        self.objekt_probelauf('probelauf')
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(self.entscheid(ku).ergebnis, 'abgelehnt')


class GutschriftKeinKandidatTest(ScharfBasis):
    """Eine BK-Gutschrift ist eine MietZahlung (Auszahlungsanspruch des Mieters), kein eingehender Kontoumsatz: nie ein Kandidat, nie ein Eingang."""

    def gutschrift(self):
        return self.neue_zahlung('59.50', mv=self.mv, datum=FEB, quelle='bk_erstattung')

    def test_keine_kandidaten_nur_mit_gutschrift(self):
        self.gutschrift()
        self.assertEqual(list(autobuchung.kandidaten(self.objekt)), [])

    def test_lauf_mit_gutschrift_ohne_umsatz_bucht_nichts(self):
        self.gutschrift()
        vorher = self.zustand()
        erg = self.lauf()
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual((erg['objekte'][0]['kandidaten'], erg['objekte'][0]['gebucht']), (0, 0))

    def test_gutschrift_blockiert_die_normale_miete_nicht(self):
        self.gutschrift()
        self.sollstellung()
        ku = self.ku()
        self.lauf()
        z = MietZahlung.objects.get(kontoumsatz_id=ku.pk)
        self.assertEqual((z.status, z.quelle, z.betrag), ('aktiv', 'ebanking', D('1200.00')))

    def test_kandidaten_sind_ausschliesslich_kontoumsaetze(self):
        from apps.buchhaltung.models import Kontoumsatz
        self.gutschrift()
        self.sollstellung()
        self.ku()
        self.assertTrue(all(isinstance(k, Kontoumsatz) for k in autobuchung.kandidaten(self.objekt)))
