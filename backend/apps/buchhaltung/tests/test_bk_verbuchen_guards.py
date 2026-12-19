"""Phase 6c-2: Guards und Tilgung - Vorauszahlungen (BA 016) im Zeitraum einer verbuchten Abrechnung sind festgeschrieben; Tilgungsrang BK nach Miete.

Die Guards greifen NUR bei verbuchten/versendeten Abrechnungen (Status ``geprueft`` laesst Storno/Anlage zu: die Vorschau wird dann veraltet).
"""
from datetime import date

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import MietSollstellung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services import miet_zahlung_service as zahlung_service
from apps.buchhaltung.services.miet_saldovortrag_service import plane_miet_saldovortrag
from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an, plane_miet_sollstellung, storniere_miet_sollstellung
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_verbuchen_basis import D1, VerbuchenBasis
from apps.objekte.models import Objekt
from apps.personen.models import Mietvertrag


class VzGuardBasis(VerbuchenBasis):

    def setUp(self):
        super().setUp()
        Mietvertrag.objects.filter(pk=self.v1.pk).update(nebenkosten_vorauszahlung=D('100.00'))
        self.v1.refresh_from_db()
        self.vz = self.vorauszahlungen_stellen(self.v1, 1, 11)          # Jan-Nov 2027; Dezember bleibt frei fuer die Anlage-Tests

    def vz_ss(self, monat):
        return next(s for s in self.vz if s.periode == date(2027, monat, 1))


class VzStornoGuardTest(VzGuardBasis):

    def test_in_geprueft_ist_storno_noch_erlaubt(self):
        self.szenario(v1_alt=None)
        storniere_miet_sollstellung(self.vz_ss(3), self.user, 'Fehlbuchung')
        self.vz_ss(3).refresh_from_db()
        self.assertEqual(MietSollstellung.objects.get(pk=self.vz_ss(3).pk).status, 'storniert')

    def test_in_verbucht_verboten_mit_zeitraum_und_hinweis_auf_neue_version(self):
        abr = self.szenario(v1_alt=None)
        self.verbuche(abr)
        with self.assertRaises(ValidationError) as ctx:
            storniere_miet_sollstellung(self.vz_ss(3), self.user, 'Fehlbuchung')
        text = ctx.exception.messages[0]
        self.assertIn('01.01.2027–31.12.2027 (Version 1)', text)
        self.assertIn('neue Version', text)
        self.assertEqual(MietSollstellung.objects.get(pk=self.vz_ss(3).pk).status, 'offen')

    def test_in_versendet_verboten(self):
        abr = self.szenario(v1_alt=None)
        self.setze_fest(abr, 'versendet')
        with self.assertRaises(ValidationError):
            storniere_miet_sollstellung(self.vz_ss(4), self.user, 'Fehlbuchung')

    def test_nach_storno_der_abrechnung_wieder_frei(self):
        abr = self.szenario(v1_alt=None)
        self.verbuche(abr)
        self.setze_fest(abr, 'storniert')
        storniere_miet_sollstellung(self.vz_ss(3), self.user, 'Fehlbuchung')
        self.assertEqual(MietSollstellung.objects.get(pk=self.vz_ss(3).pk).status, 'storniert')

    def test_sollstellung_ausserhalb_des_zeitraums_bleibt_stornierbar(self):
        abr = self.szenario(v1_alt=None)
        self.verbuche(abr)
        ss = legt_miet_sollstellung_an(self.v1, date(2028, 2, 1), self.user)
        storniere_miet_sollstellung(ss, self.user, 'Fehlbuchung')
        self.assertEqual(MietSollstellung.objects.get(pk=ss.pk).status, 'storniert')

    def test_die_bk_sollstellung_selbst_ist_nicht_stornierbar(self):
        abr = self.szenario(v1_alt=None)
        self.verbuche(abr)
        bk = MietSollstellung.objects.get(mietvertrag=self.v1, typ='bk_abrechnung')
        with self.assertRaises(ValidationError):
            storniere_miet_sollstellung(bk, self.user, 'Fehlbuchung')
        self.assertEqual(MietSollstellung.objects.get(pk=bk.pk).status, 'offen')

    def test_guard_direkt_nach_den_sperren_aufrufbar(self):
        abr = self.szenario(v1_alt=None)
        verbuchung.pruefe_vz_storno_erlaubt(self.vz_ss(1))              # geprueft: kein Fehler
        self.verbuche(abr)
        with self.assertRaises(ValidationError):
            verbuchung.pruefe_vz_storno_erlaubt(self.vz_ss(1))


class VzAnlageGuardTest(VzGuardBasis):

    def test_in_geprueft_ist_die_anlage_noch_erlaubt(self):
        self.szenario(v1_alt=None)
        ss = legt_miet_sollstellung_an(self.v1, date(2027, 12, 1), self.user)
        self.assertEqual(ss.typ, 'miete')

    def test_in_verbucht_keine_vorauszahlung_im_zeitraum(self):
        abr = self.szenario(v1_alt=None)
        self.verbuche(abr)
        with self.assertRaises(ValidationError) as ctx:
            legt_miet_sollstellung_an(self.v1, date(2027, 12, 1), self.user)
        self.assertIn('12/2027', ctx.exception.messages[0])
        self.assertIn('Version 1', ctx.exception.messages[0])
        self.assertFalse(MietSollstellung.objects.filter(mietvertrag=self.v1, periode=date(2027, 12, 1)).exists())

    def test_plan_prueft_den_guard_ebenfalls(self):
        abr = self.szenario(v1_alt=None)
        self.verbuche(abr)
        with self.assertRaises(ValidationError):
            plane_miet_sollstellung(self.v1, date(2027, 12, 1))

    def test_monat_nach_dem_zeitraum_geht(self):
        abr = self.szenario(v1_alt=None)
        self.verbuche(abr)
        ss = legt_miet_sollstellung_an(self.v1, date(2028, 2, 1), self.user)
        self.assertEqual(ss.typ, 'miete')

    def test_vertrag_ohne_nebenkosten_ist_nie_betroffen(self):
        abr = self.szenario(v1_alt=None)
        self.verbuche(abr)
        ss = legt_miet_sollstellung_an(self.v2, date(2027, 12, 1), self.user)     # V2 hat nk 0 -> keine 016-Position
        self.assertFalse(ss.positionen.filter(ba__nr='016').exists())

    def test_nach_storno_der_abrechnung_wieder_frei(self):
        abr = self.szenario(v1_alt=None)
        self.verbuche(abr)
        self.setze_fest(abr, 'storniert')
        legt_miet_sollstellung_an(self.v1, date(2027, 12, 1), self.user)

    def test_saldovortrag_mit_nk_anteil_im_zeitraum_verboten(self):
        abr = self.szenario(v1_alt=None)
        self.verbuche(abr)
        with self.assertRaises(ValidationError) as ctx:
            plane_miet_saldovortrag(self.v2, date(2027, 12, 1), D('100.00'), D('50.00'))
        self.assertIn('Vorauszahlung', ctx.exception.messages[0])

    def test_saldovortrag_ohne_nk_anteil_oder_ausserhalb_geht_nicht_am_guard_scheitern(self):
        abr = self.szenario(v1_alt=None)
        self.verbuche(abr)
        try:
            plane_miet_saldovortrag(self.v2, date(2027, 12, 1), D('100.00'), D('0.00'))
        except ValidationError as exc:
            self.assertNotIn('BK-Abrechnung', exc.messages[0])
        try:
            plane_miet_saldovortrag(self.v2, date(2028, 2, 1), D('100.00'), D('50.00'))
        except ValidationError as exc:
            self.assertNotIn('BK-Abrechnung', exc.messages[0])


class TilgungsrangTest(VerbuchenBasis):
    """BK-Nachzahlung (Hauptforderung) wird nach der Miete getilgt - auch wenn sie frueher faellig ist."""

    def test_zahlung_tilgt_erst_die_miete_dann_die_bk_nachzahlung(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(bk_faelligkeit_tage=1)     # BK faellig 16.01.2028, die Februarmiete spaeter
        abr = self.szenario()
        self.verbuche(abr)
        miete = legt_miet_sollstellung_an(self.v1, date(2028, 2, 1), self.user)
        bk = MietSollstellung.objects.get(mietvertrag=self.v1, typ='bk_abrechnung')
        self.assertLess(bk.faellig_am, miete.faellig_am)
        zahldatum = max(miete.faellig_am, bk.faellig_am)
        z = erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), miete.summe_brutto, zahldatum, self.user)
        miete.refresh_from_db()
        bk.refresh_from_db()
        self.assertEqual((miete.status, miete.ist_betrag, bk.status, bk.ist_betrag), ('ausgeglichen', miete.summe_brutto, 'offen', D('0.00')))
        self.assertEqual(z.betrag_zugeordnet, miete.summe_brutto)

    def test_ueberschuss_geht_dann_auf_die_bk_nachzahlung(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(bk_faelligkeit_tage=1)
        abr = self.szenario()
        self.verbuche(abr)
        miete = legt_miet_sollstellung_an(self.v1, date(2028, 2, 1), self.user)
        bk = MietSollstellung.objects.get(mietvertrag=self.v1, typ='bk_abrechnung')
        erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), miete.summe_brutto + D('100.00'), max(miete.faellig_am, bk.faellig_am), self.user)
        miete.refresh_from_db()
        bk.refresh_from_db()
        self.assertEqual((miete.status, bk.status, bk.ist_betrag), ('ausgeglichen', 'teilbezahlt', D('100.00')))

    def test_zahlung_nutzt_die_stufe_hauptforderung(self):
        self.assertEqual(zahlung_service.TILGUNGSSTUFE_JE_TYP['bk_abrechnung'], 'hauptforderung')
        self.assertEqual(zahlung_service.TILGUNGSSTUFE_JE_TYP['bk_abrechnung'], zahlung_service.TILGUNGSSTUFE_JE_TYP['miete'])
        self.assertGreater(zahlung_service.TYP_RANG['bk_abrechnung'], zahlung_service.TYP_RANG['miete'])
        self.assertEqual(zahlung_service.TYP_RANG['saldovortrag'], zahlung_service.TYP_RANG['miete'])

    def test_bk_nachzahlung_wird_im_op_bestand_gefuehrt(self):
        abr = self.szenario()
        self.verbuche(abr)
        bk = MietSollstellung.objects.get(mietvertrag=self.v1, typ='bk_abrechnung')
        z = erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), D('300.00'), date(2028, 3, 1), self.user)
        bk.refresh_from_db()
        self.assertEqual((bk.ist_betrag, bk.status, z.betrag_zugeordnet), (D('238.00'), 'ausgeglichen', D('238.00')))
        self.assertEqual(z.guthaben, D('62.00'))
