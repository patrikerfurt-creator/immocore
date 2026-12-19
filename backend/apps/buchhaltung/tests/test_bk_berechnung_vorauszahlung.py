"""Phase 6b-2: Vorauszahlungen (Soll-Ansatz aus BA-016-Positionen) und Altsystem-Vorauszahlungen mit Pflichtbegruendung."""
from datetime import date

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import MietBKMieterabrechnung
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_vorauszahlung_service as vz
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_berechnung_basis import BerechnungsBasis
from apps.konten.models import Konto

BEGR = 'Vorauszahlungen aus dem Altsystem laut Mieterkonto'


class VzBasis(BerechnungsBasis):

    def vz_von(self, abr, vertrag):
        return self.mieter_von(self.rechne(abr), vertrag)


class SollAnsatzTest(VzBasis):

    def test_staffel_aenderung_der_vorauszahlung_unterjaehrig(self):
        """6 x 100,00 (Jan-Jun) und 6 x 150,00 (Jul-Dez): jede Sollstellung traegt ihren eigenen Monatswert."""
        v = self.vertrag_abr(self.e1, nk='100.00')
        self.vorauszahlungen_stellen(v, 1, 6)
        v.nebenkosten_vorauszahlung = D('150.00')
        v.save(update_fields=['nebenkosten_vorauszahlung'])
        self.vorauszahlungen_stellen(v, 7, 12)
        abr = self.abrechnung()
        self.position(abr, '1000.00')
        m = self.vz_von(abr, v)
        self.assertEqual((m.vz_soll_netto, m.vz_soll_ust, m.vz_bezahlt, m.vz_offen), (D('1500.00'), D('0.00'), D('0.00'), D('1500.00')))

    def test_steuerpflichtiger_vertrag_netto_und_ust_aus_dem_snapshot(self):
        v = self.vertrag_abr(self.e1, art='gewerbe', option=True, nk='100.00')
        self.vorauszahlungen_stellen(v, 1, 12)
        abr = self.abrechnung()
        self.position(abr, '1000.00')
        m = self.vz_von(abr, v)
        self.assertEqual((m.vz_soll_netto, m.vz_soll_ust, m.vz_offen), (D('1200.00'), D('228.00'), D('1428.00')))

    def test_nur_ba_016_nicht_die_miete(self):
        """Der Vertrag hat 500,00 Kaltmiete (BA 015) und 80,00 Vorauszahlung (BA 016): abgezogen werden nur 80,00."""
        v = self.vertrag_abr(self.e1, nk='80.00')
        self.vorauszahlungen_stellen(v, 1, 3)
        abr = self.abrechnung()
        self.position(abr, '1000.00')
        self.assertEqual(self.vz_von(abr, v).vz_soll_netto, D('240.00'))

    def test_teilmonat_bei_mieterwechsel_steht_anteilig_in_der_position(self):
        """Einzug 15.6.: Juni = 16/30 x 90,00 = 48,00; danach 6 volle Monate."""
        v = self.vertrag_abr(self.e1, beginn=date(2027, 6, 15), nk='90.00')
        self.vorauszahlungen_stellen(v, 6, 12)
        abr = self.abrechnung()
        self.position(abr, '1000.00')
        self.assertEqual(self.vz_von(abr, v).vz_soll_netto, D('48.00') + 6 * D('90.00'))

    def test_stornierte_sollstellung_zaehlt_nicht(self):
        v = self.vertrag_abr(self.e1, nk='100.00')
        sollstellungen = self.vorauszahlungen_stellen(v, 1, 4)
        storniere_miet_sollstellung(sollstellungen[1], self.user, 'Fehlbuchung im Test')
        abr = self.abrechnung()
        self.position(abr, '1000.00')
        self.assertEqual(self.vz_von(abr, v).vz_soll_netto, D('300.00'))

    def test_nach_storno_zaehlt_die_neue_sollstellung(self):
        v = self.vertrag_abr(self.e1, nk='100.00')
        ss = self.vorauszahlungen_stellen(v, 1, 2)
        storniere_miet_sollstellung(ss[0], self.user, 'Neu stellen im Test')
        self.vorauszahlungen_stellen(v, 1, 1)
        abr = self.abrechnung()
        self.position(abr, '1000.00')
        self.assertEqual(self.vz_von(abr, v).vz_soll_netto, D('200.00'))

    def test_nur_perioden_im_abrechnungszeitraum(self):
        v = self.vertrag_abr(self.e1, nk='100.00')
        self.vorauszahlungen_stellen(v, 1, 12)
        abr = self.abrechnung(von=date(2027, 1, 1), bis=date(2027, 6, 30))
        self.position(abr, '500.00')
        self.assertEqual(self.vz_von(abr, v).vz_soll_netto, D('600.00'))

    def test_zeitraum_ab_maerz_zaehlt_maerz_bis_dezember(self):
        """Der Zeitraum beginnt immer am Monatsersten (``_pruefe_zeitraum``); der Beginnmonat zaehlt ganz."""
        v = self.vertrag_abr(self.e1, nk='100.00')
        self.vorauszahlungen_stellen(v, 1, 12)
        abr = self.abrechnung(von=date(2027, 3, 1), bis=date(2027, 12, 31))
        self.position(abr, '500.00')
        self.assertEqual(self.vz_von(abr, v).vz_soll_netto, D('1000.00'))      # Maerz bis Dezember

    def test_vertrag_ohne_sollstellung_hat_null(self):
        v = self.vertrag_abr(self.e1)
        abr = self.abrechnung()
        self.position(abr, '1000.00')
        self.assertEqual(self.vz_von(abr, v).vz_soll_netto, D('0.00'))

    def test_vorauszahlungen_je_vertrag_getrennt(self):
        v1, v2 = self.vertrag_abr(self.e1, nk='100.00'), self.vertrag_abr(self.e2, nk='60.00')
        self.vorauszahlungen_stellen(v1, 1, 2)
        self.vorauszahlungen_stellen(v2, 1, 3)
        abr = self.abrechnung()
        self.position(abr, '1000.00')
        e = self.rechne(abr)
        self.assertEqual((self.mieter_von(e, v1).vz_soll_netto, self.mieter_von(e, v2).vz_soll_netto), (D('200.00'), D('180.00')))


class BezahltOffenTest(VzBasis):

    def setUp(self):
        super().setUp()
        Konto.objects.get_or_create(wirtschaftsjahr=self.wj, kontonummer='18000', defaults={'kontoname': 'Bank', 'kontoart': 'standard'})
        self.bank = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='18000')

    def test_bezahlt_und_offen_sind_nur_information(self):
        """Eine Zahlung deckt Miete+NK (je 500,00 + 100,00 brutto) des Januar und teilweise den Februar; bezahlt/offen zaehlen nur die NK-Position."""
        v = self.vertrag_abr(self.e1, nk='100.00')
        self.vorauszahlungen_stellen(v, 1, 2)
        erfasse_miet_zahlung(v.personenkonto, self.bank, D('600.00'), date(2027, 1, 5), self.user)
        abr = self.abrechnung()
        self.position(abr, '1000.00')
        e1 = self.rechne(abr)
        m = self.mieter_von(e1, v)
        self.assertEqual((m.vz_soll_netto, m.vz_bezahlt, m.vz_offen), (D('200.00'), D('100.00'), D('100.00')))
        # Ergebnis und Hash haengen nicht an bezahlt/offen
        erfasse_miet_zahlung(v.personenkonto, self.bank, D('600.00'), date(2027, 2, 5), self.user)
        e2 = self.rechne(abr)
        m = self.mieter_von(e2, v)
        self.assertEqual((m.vz_bezahlt, m.vz_offen), (D('200.00'), D('0.00')))
        self.assertEqual(m.ergebnis_netto, self.mieter_von(e1, v).ergebnis_netto)
        self.assertEqual(e2.vorschau_hash, e1.vorschau_hash)

    def test_ohne_zahlung_ist_alles_offen(self):
        v = self.vertrag_abr(self.e1, nk='100.00')
        self.vorauszahlungen_stellen(v, 1, 3)
        abr = self.abrechnung()
        self.position(abr, '1000.00')
        m = self.vz_von(abr, v)
        self.assertEqual((m.vz_bezahlt, m.vz_offen), (D('0.00'), D('300.00')))


class AltsystemTest(VzBasis):

    def setUp(self):
        super().setUp()
        self.v = self.vertrag_abr(self.e1, art='gewerbe', option=True, nk='0.00')
        self.vertrag_abr(self.e2)
        self.abr = self.abrechnung()
        self.position(self.abr, '1000.00', '190.00', 'einheiten')

    def setze(self, netto='300.00', ust='57.00', begruendung=BEGR, ziel=None):
        return vz.setze_altsystem_vorauszahlung(ziel or self.v, netto, ust, begruendung, self.user, abrechnung=self.abr)

    def test_abzug_vom_ergebnis_mit_ust_als_info(self):
        self.setze()
        self.abr.refresh_from_db()
        m = self.vz_von(self.abr, self.v)
        # Anteil 500,00 netto, USt 95,00; Altsystem 300,00 netto -> Differenz 200,00 -> USt 38,00
        self.assertEqual((m.vz_altsystem_netto, m.vz_altsystem_ust, m.vz_altsystem_begruendung), (D('300.00'), D('57.00'), BEGR))
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto), (D('200.00'), D('38.00'), D('238.00')))

    def test_kombiniert_mit_gestellten_vorauszahlungen(self):
        self.v.nebenkosten_vorauszahlung = D('50.00')
        self.v.save(update_fields=['nebenkosten_vorauszahlung'])
        self.vorauszahlungen_stellen(self.v, 1, 2)
        self.setze('100.00', '19.00')
        self.abr.refresh_from_db()
        m = self.vz_von(self.abr, self.v)
        self.assertEqual((m.vz_soll_netto, m.vz_altsystem_netto, m.ergebnis_netto), (D('100.00'), D('100.00'), D('300.00')))

    def test_pflichtbegruendung_mindestens_zehn_zeichen(self):
        for b in ('', '   ', 'kurz', '123456789'):
            with self.assertRaises(ValidationError):
                self.setze(begruendung=b)
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.altsystem_vz, {})
        self.setze(begruendung='1234567890')
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.altsystem_vz[str(self.v.pk)]['begruendung'], '1234567890')

    def test_audit_wer_wann(self):
        self.setze()
        self.abr.refresh_from_db()
        eintrag = self.abr.altsystem_vz[str(self.v.pk)]
        self.assertEqual(eintrag['erfasst_von'], self.user.pk)
        self.assertTrue(eintrag['erfasst_am'])

    def test_steuerfreier_vertrag_keine_ust(self):
        v2 = self.e2.mietvertraege.get()
        with self.assertRaisesMessage(ValidationError, 'keine Umsatzsteuer'):
            self.setze('100.00', '19.00', ziel=v2)
        self.setze('100.00', '0.00', ziel=v2)

    def test_negative_und_ungueltige_betraege(self):
        for netto, ust in (('-1.00', '0.00'), ('10.00', '-1.00'), ('abc', '0.00')):
            with self.assertRaises(ValidationError):
                self.setze(netto, ust)

    def test_null_und_null_entfernt_den_eintrag(self):
        self.setze()
        self.setze('0.00', '0.00', begruendung='')
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.altsystem_vz, {})

    def test_nicht_abgerechneter_vertrag_wird_abgelehnt(self):
        pauschale = self.vertrag_abr(self.einheit_mit_werten('9', 10, 10), modell='pauschale')
        with self.assertRaisesMessage(ValidationError, 'nicht abgerechnet'):
            self.setze(ziel=pauschale)

    def test_bleibt_bei_neuberechnung_erhalten(self):
        self.setze()
        self.berechne(self.abr)
        self.assertEqual(self.gespeichert(self.abr, self.v).vz_altsystem_netto, D('300.00'))
        # Kosten aendern (neue manuelle Position) verwirft die Mieterabrechnungen
        self.position(self.abr, '10.00', '0.00', 'einheiten', bezeichnung='noch eine')
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).count()), ('entwurf', 0))
        self.assertEqual(self.abr.altsystem_vz[str(self.v.pk)]['netto'], '300.00')
        self.berechne(self.abr)
        g = self.gespeichert(self.abr, self.v)
        self.assertEqual((g.vz_altsystem_netto, g.vz_altsystem_ust, g.vz_altsystem_begruendung), (D('300.00'), D('57.00'), BEGR))

    def test_ueber_mieterabrechnung_als_ziel_und_status_faellt_auf_entwurf(self):
        self.berechne(self.abr)
        mieterabrechnung = self.gespeichert(self.abr, self.v)
        vz.setze_altsystem_vorauszahlung(mieterabrechnung, D('10.00'), D('1.90'), BEGR, self.user)
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.vorschau_hash), ('entwurf', ''))
        self.assertEqual(self.abr.altsystem_vz[str(self.v.pk)]['netto'], '10.00')

    def test_nur_entwurf_oder_berechnet(self):
        self.berechne(self.abr)
        self.setze_status(self.abr, 'geprueft')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.setze()
        self.setze_status(self.abr, 'verbucht')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.setze()
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.altsystem_vz, {})

    def test_altsystem_aendert_den_hash(self):
        h1 = self.rechne(self.abr).vorschau_hash
        self.setze()
        self.abr.refresh_from_db()
        h2 = self.rechne(self.abr).vorschau_hash
        self.setze('301.00', '57.00')
        self.abr.refresh_from_db()
        self.assertEqual(len({h1, h2, self.rechne(self.abr).vorschau_hash}), 3)
