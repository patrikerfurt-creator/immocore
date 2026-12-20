"""Phase 6c-4: J2/Guthaben-Uebersicht - die BK-Gutschrift (quelle 'bk_erstattung') ist KEIN Guthaben im Sinn von J2 (ihre USt ist zu D gemindert, Annahme Q52/S9);
das gilt auch fuer stornierte und fuer Korrektur-Gutschriften. Echte Ueberzahlungen bleiben sichtbar."""
from datetime import date, datetime

from django.db.models import QuerySet
from django.utils import timezone

from apps.buchhaltung.models import MietZahlung

from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services import ust_voranmeldung_service as uv
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung, miet_guthaben_uebersicht
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D1, D2, KorrekturBasis
from apps.buchhaltung.tests.bk_verbuchen_basis import V2_ALT_GS

STICHTAG = date(2028, 1, 31)


class GuthabenUebersichtTest(KorrekturBasis):

    def guthaben(self, stichtag=STICHTAG, vertrag=None):
        return [g for g in miet_guthaben_uebersicht(self.objekt, stichtag) if vertrag is None or g.mietvertrag_id == vertrag.pk]

    def test_bk_gutschrift_ist_kein_guthaben(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuche(abr, D1)
        (gs,) = self.gutschriften(self.v1)
        self.assertEqual(gs.guthaben, D('178.50'))                           # fuer den Mieter ist es ein Guthaben ...
        self.assertEqual(self.guthaben(), [])                                  # ... aber nicht fuer J2

    def test_echte_ueberzahlung_bleibt_sichtbar(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuche(abr, D1)
        z = erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), D('100.00'), date(2028, 1, 20), self.user)
        liste = self.guthaben(vertrag=self.v1)
        self.assertEqual([g.zahlung_id for g in liste], [z.pk])

    def test_stornierte_gutschrift_taucht_vor_dem_storno_nicht_auf(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuche(abr, D1)
        self.heute.return_value = D2
        verbuchung.storniere_abrechnung(abr.pk, self.user, 'Falsche Kosten erfasst')
        # Der Teststorno traegt die echte Uhrzeit (2026); auf den Testzeitpunkt 01.02.2028 setzen, damit ein Stichtag DAVOR die Gutschrift ohne Ausschluss noch zeigen wuerde.
        QuerySet(MietZahlung).filter(quelle='bk_erstattung').update(storniert_am=timezone.make_aware(datetime(2028, 2, 1, 12, 0)))
        self.assertEqual(self.guthaben(date(2028, 1, 20)), [])                 # Stichtag vor dem Storno: ohne Ausschluss waere sie noch ein Guthaben
        self.assertEqual(self.guthaben(date(2028, 2, 28)), [])

    def test_korrektur_gutschrift_ist_kein_guthaben(self):
        v1 = self.verbuchte_v1()                                                # NZ
        self.heute.return_value = D2
        self.verbuchte_v2(v1, '1350.00', '256.50', datum=D2)                    # Korrektur: Differenz-Gutschrift 59,50 / 28,50?
        self.assertTrue(self.gutschriften(self.v1))
        self.assertEqual(self.guthaben(date(2028, 2, 28)), [])

    def test_ist_methode_gleich(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS, methode='ist')
        self.verbuche(abr, D1)
        self.assertEqual(self.guthaben(), [])


class J2BlockTest(KorrekturBasis):
    """Der J2-Hinweisblock der Voranmeldung nutzt dieselbe Uebersicht: keine BK-Gutschrift, auch nach Storno/Korrektur."""

    def test_j2_zeilen_ohne_bk_gutschrift(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuche(abr, D1)
        a = uv.werte_aus([self.objekt], date(2028, 1, 1), date(2028, 1, 31))
        self.assertEqual([z for z in a.j2.ist + a.j2.soll if z.art == 'guthaben'], [])
        self.assertEqual((a.j2.summe_ust_ist, a.j2.summe_ust_soll), (D('0.00'), D('0.00')))

    def test_j2_zeilen_nach_storno_im_selben_zeitraum(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuche(abr, D1)
        self.heute.return_value = date(2028, 1, 20)
        verbuchung.storniere_abrechnung(abr.pk, self.user, 'Falsche Kosten erfasst')
        a = uv.werte_aus([self.objekt], date(2028, 1, 1), date(2028, 1, 31))
        self.assertEqual([z for z in a.j2.ist + a.j2.soll if z.art == 'guthaben'], [])
