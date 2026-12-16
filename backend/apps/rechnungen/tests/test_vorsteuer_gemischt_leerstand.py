"""
Stufe 5c-0 (Korrektur B1): Leerstand zaehlt wie steuerfrei — 'voll' nur fuer steuerpflichtig vermietete Flaechen.

Basis: ``VorsteuerBasis`` (ZH mit Steuer; Einheit 1 mit Vertrag MIT Option ab 01.01.2027). Weitere Einheiten werden ueber
``neue_einheit`` (leer, ohne Vertrag) bzw. ``stichtag_vertrag`` (mit Vertrag) angelegt. Stichtag der Pruefung ist das
Buchungsdatum der Freigabe (10.03.2027). ``nicht`` und '' bleiben unberuehrt.
"""
from datetime import date

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import Buchung, KreditorOP
from apps.konten.models import Konto
from apps.objekte.models import Einheit, Objekt, Wirtschaftsjahr
from apps.personen.models import Mietvertrag
from apps.rechnungen.services import vorsteuer_service
from apps.rechnungen.services.rechnung_op_service import rechnung_freigeben
from apps.rechnungen.tests.test_vorsteuer_kreditor import RDATUM, VST, VorsteuerBasis

STICHTAG = RDATUM


class LeerstandBasis(VorsteuerBasis):

    def neue_einheit(self, objekt=None, typ='Gewerbe'):
        objekt = objekt or self.objekt
        self._einheit_zaehler += 1
        return Einheit.objects.create(objekt=objekt, einheit_nr=f'L{self._einheit_zaehler}', einheit_typ=typ, lage='OG')

    def objekt_ohne_einheiten(self):
        """ZH mit Umsatzsteuer, aber ganz ohne Einheiten (und Vertraege); liefert (Objekt, Aufwandskonto 50100)."""
        objekt = Objekt.objects.create(
            bezeichnung='Ohne Einheiten', objektnummer='OHNEE1', objekt_typ='ZH', strasse='S 3', plz='60000', ort='O',
            verwaltung_seit=date(2020, 1, 1), umsatzsteuer_pflichtig=True, versteuerung='soll',
        )
        wj = Wirtschaftsjahr.objects.create(objekt=objekt, jahr=2027, beginn_monat=1)
        for nr, name in (('15900', 'Schwebende ER'), ('13600', 'Zahlungsausgang'), ('50100', 'Hauswart'), ('1576', 'Vorsteuer')):
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=name, kontoart='standard')
        return objekt, Konto.objects.get(wirtschaftsjahr=wj, kontonummer='50100')

    def freigabe_scheitert(self, r):
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, self.k50100, self.user)
        self.assertIn('Einheiten mit steuerpflichtigem Mietvertrag', ctx.exception.message)
        self.assertIn('leer stehende', ctx.exception.message)
        self.assertEqual((Buchung.objects.count(), KreditorOP.objects.count()), (0, 0))
        return ctx.exception.message

    def anzahl_vorsteuer_buchungen(self):
        return Buchung.objects.filter(steuer_kz=VST).count()


class GemeinkostenTest(LeerstandBasis):

    def test_leerstand_macht_gemeinkosten_voll_unzulaessig(self):
        self.neue_einheit()                                   # keine Vertrag -> Leerstand
        self.freigabe_scheitert(self.rechnung())

    def test_leerstand_api_400_mit_lesbarer_meldung(self):
        self.neue_einheit()
        r = self.rechnung()
        resp = self.api.post(f'/api/v1/rechnungen/{r.id}/freigeben/', {}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('leer stehende', resp.data['error'])
        self.assertEqual(Buchung.objects.count(), 0)

    def test_alle_einheiten_steuerpflichtig_voll_ok(self):
        self.stichtag_vertrag(option=True)                    # zweite Einheit, ebenfalls mit Option
        self.freigeben()
        self.assertEqual(self.anzahl_vorsteuer_buchungen(), 1)

    def test_eine_einheit_steuerfrei_gemeinkosten_voll_unzulaessig(self):
        self.stichtag_vertrag(option=False)
        self.freigabe_scheitert(self.rechnung())

    def test_vertrag_endet_vor_stichtag_einheit_gilt_als_leer(self):
        self.stichtag_vertrag(option=True, beginn=date(2026, 1, 1), ende=date(2027, 3, 9))
        self.freigabe_scheitert(self.rechnung())

    def test_vertrag_endet_am_stichtag_ist_noch_aktiv(self):
        self.stichtag_vertrag(option=True, beginn=date(2026, 1, 1), ende=STICHTAG)
        self.freigeben()
        self.assertEqual(self.anzahl_vorsteuer_buchungen(), 1)

    def test_vertrag_beginnt_nach_stichtag_einheit_gilt_als_leer(self):
        self.stichtag_vertrag(option=True, beginn=date(2027, 3, 11))
        self.freigabe_scheitert(self.rechnung())

    def test_einzige_einheit_leer_gemeinkosten_voll_unzulaessig(self):
        Mietvertrag.objects.update(ende=date(2027, 1, 31))     # einzige Einheit am Stichtag ohne aktiven Vertrag
        self.freigabe_scheitert(self.rechnung())

    def test_stellplatz_ohne_vertrag_zaehlt_mit(self):
        """Kein Aktiv-/Vermietbarkeits-Flag an ``Einheit`` -> auch ein Stellplatz ohne Vertrag macht 'voll' unzulaessig."""
        self.neue_einheit(typ='Stellplatz')
        self.freigabe_scheitert(self.rechnung())

    def test_einheit_eines_anderen_objekts_zaehlt_nicht(self):
        anderes = Objekt.objects.create(
            bezeichnung='Anderes', objektnummer='ANDERS1', objekt_typ='ZH', strasse='S 2', plz='60000', ort='O',
            verwaltung_seit=date(2020, 1, 1), umsatzsteuer_pflichtig=True,
        )
        self.neue_einheit(objekt=anderes)
        self.freigeben()
        self.assertEqual(self.anzahl_vorsteuer_buchungen(), 1)

    def test_objekt_ohne_einheiten_bisheriges_verhalten_erlaubt(self):
        """Keine Einheiten -> nichts Steuerfreies vorhanden: Gemeinkosten 'voll' bleibt wie in 5b erlaubt."""
        objekt, konto = self.objekt_ohne_einheiten()
        r = self.rechnung(objekt=objekt)
        rechnung_freigeben(r, konto, self.user)
        self.assertEqual(Buchung.objects.filter(objekt=objekt, steuer_kz=VST).count(), 1)

    def test_nicht_ist_immer_ok(self):
        self.neue_einheit()
        self.stichtag_vertrag(option=False)
        r = self.freigeben(kz='nicht')
        self.assertEqual((r.status, r.vorsteuer_kz), ('freigegeben', 'nicht'))
        self.assertEqual(self.anzahl_vorsteuer_buchungen(), 0)
        r2 = self.freigeben(kz='nicht', kostenverursacher=self.neue_einheit())
        self.assertEqual(r2.vorsteuer_kz, 'nicht')

    def test_splits_gemeinkosten_im_leerstand_unzulaessig(self):
        self.neue_einheit()
        r = self.rechnung(splits=[(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')])
        with self.assertRaises(ValidationError):
            rechnung_freigeben(r, None, self.user)
        self.assertEqual(Buchung.objects.count(), 0)


class KostenverursacherTest(LeerstandBasis):

    def test_kostenverursacher_steuerpflichtig_im_objekt_mit_leerstand_anderer_einheit_ok(self):
        self.neue_einheit()                                   # Leerstand betrifft nur die andere Einheit
        self.freigeben(kostenverursacher=self.mv.einheit)
        self.assertEqual(self.anzahl_vorsteuer_buchungen(), 1)

    def test_kostenverursacher_ohne_vertrag_unzulaessig_auch_im_sonst_steuerpflichtigen_objekt(self):
        leer = self.neue_einheit()
        self.freigabe_scheitert(self.rechnung(kostenverursacher=leer))

    def test_kostenverursacher_mit_steuerfreiem_vertrag_unzulaessig(self):
        mv2 = self.stichtag_vertrag(option=False)
        self.freigabe_scheitert(self.rechnung(kostenverursacher=mv2.einheit))

    def test_kostenverursacher_vertrag_vor_stichtag_beendet_unzulaessig(self):
        mv2 = self.stichtag_vertrag(option=True, beginn=date(2026, 1, 1), ende=date(2027, 3, 9))
        self.freigabe_scheitert(self.rechnung(kostenverursacher=mv2.einheit))

    def test_kostenverursacher_einheit_nach_wechsel_zu_steuerfrei_unzulaessig(self):
        """Vorher steuerpflichtig (beendet), am Stichtag steuerfreier Folgevertrag -> massgeblich ist der Stichtag."""
        mv_alt = self.stichtag_vertrag(option=True, beginn=date(2026, 1, 1), ende=date(2027, 2, 28))
        Mietvertrag.objects.create(
            einheit=mv_alt.einheit, mieter=mv_alt.mieter, beginn=date(2027, 3, 1), kaltmiete=mv_alt.kaltmiete,
            nebenkosten_vorauszahlung=mv_alt.nebenkosten_vorauszahlung, umsatzsteuer_option=False,
            ust_satz=mv_alt.ust_satz)
        self.freigabe_scheitert(self.rechnung(kostenverursacher=mv_alt.einheit))

    def test_nicht_mit_kostenverursacher_leerstand_ok(self):
        leer = self.neue_einheit()
        r = self.freigeben(kz='nicht', kostenverursacher=leer)
        self.assertEqual(r.vorsteuer_kz, 'nicht')


class IstGemischtesObjektTest(LeerstandBasis):

    def gemischt(self):
        return vorsteuer_service.ist_gemischtes_objekt(self.objekt.pk, STICHTAG)

    def test_rein_steuerpflichtig_nicht_gemischt(self):
        self.assertFalse(self.gemischt())

    def test_leerstand_neben_steuerpflichtiger_einheit_ist_gemischt(self):
        self.neue_einheit()
        self.assertTrue(self.gemischt())

    def test_steuerfreier_vertrag_neben_steuerpflichtigem_ist_gemischt(self):
        self.stichtag_vertrag(option=False)
        self.assertTrue(self.gemischt())

    def test_nur_steuerfrei_ist_nicht_gemischt(self):
        Mietvertrag.objects.update(umsatzsteuer_option=False)
        self.assertFalse(self.gemischt())

    def test_nur_steuerfrei_plus_leerstand_ist_nicht_gemischt(self):
        Mietvertrag.objects.update(umsatzsteuer_option=False)
        self.neue_einheit()
        self.assertFalse(self.gemischt())

    def test_alles_leer_ist_nicht_gemischt(self):
        Mietvertrag.objects.update(ende=date(2027, 1, 31))
        self.neue_einheit()
        self.assertFalse(self.gemischt())

    def test_objekt_ohne_einheiten_ist_nicht_gemischt(self):
        objekt, _konto = self.objekt_ohne_einheiten()
        self.assertFalse(vorsteuer_service.ist_gemischtes_objekt(objekt.pk, STICHTAG))

    def test_beendeter_steuerfreier_vertrag_zaehlt_nicht_wird_aber_leerstand(self):
        """Beendeter steuerfreier Vertrag: Einheit steht am Stichtag leer -> zaehlt wie steuerfrei -> gemischt."""
        self.stichtag_vertrag(option=False, beginn=date(2026, 1, 1), ende=date(2027, 2, 28))
        self.assertTrue(self.gemischt())

    def test_stichtag_massgeblich(self):
        self.stichtag_vertrag(option=False, beginn=date(2027, 6, 1))
        self.assertTrue(vorsteuer_service.ist_gemischtes_objekt(self.objekt.pk, date(2027, 6, 1)))
        # vor Beginn des zweiten Vertrags steht die zweite Einheit leer -> ebenfalls gemischt (Leerstand = steuerfrei)
        self.assertTrue(vorsteuer_service.ist_gemischtes_objekt(self.objekt.pk, date(2027, 5, 31)))
        # vor Beginn des ersten Vertrags (01.01.2027) ist gar nichts steuerpflichtig vermietet
        self.assertFalse(vorsteuer_service.ist_gemischtes_objekt(self.objekt.pk, date(2026, 12, 31)))

    def test_hinweis_gemeinkosten_greift_bei_leerstand(self):
        """Der Hinweis der Voranmeldung (5c-3: Gemeinkosten ohne Vorsteuerabzug) nutzt ``ist_gemischtes_objekt`` und sieht jetzt auch Leerstand."""
        from apps.buchhaltung.tests.ust_va_hilfen import FEB_BIS, FEB_VON
        from apps.buchhaltung.services.ust_voranmeldung_service import werte_aus
        self.neue_einheit()
        self.freigeben(datum=date(2027, 2, 10), kz='nicht')
        a = werte_aus([self.objekt], FEB_VON, FEB_BIS)
        offen = [h for h in a.hinweise if h.startswith('Gemeinkosten ohne Vorsteuerabzug in gemischt genutzten Objekten')]
        self.assertEqual(len(offen), 1)
        self.assertIn('1 Rechnungen, Σ USt 190.00', offen[0])
