"""Phase 6a: Konto 41610 'Erloese BK-Abrechnung' im Musterkontenrahmen Miete und im Nachzieh-Command (kein Konto 50050)."""
from datetime import date
from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from apps.konten.models import Konto
from apps.konten.services import FIXTURE_PATH_MIETE, FIXTURE_PATH_WEG, kontenrahmen_miete_nachziehen, musterkontenrahmen_lesen
from apps.objekte.models import Objekt, Wirtschaftsjahr

# Bestand vor 6a (Zeilen der CSV bis auf 41610); sichert "nichts Bestehendes geaendert".
ZEILE_41610 = '41610;Erlöse BK-Abrechnung;;nein;;standard;nein;'


def _objekt(nr, typ='ZH'):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ, strasse='S 1', plz='60000', ort='O', verwaltung_seit=date(2020, 1, 1),
    )


class CsvTest(SimpleTestCase):

    def zeilen(self):
        return FIXTURE_PATH_MIETE.read_text(encoding='utf-8').splitlines()

    def test_41610_wie_41600_definiert(self):
        zeilen = self.zeilen()
        self.assertIn(ZEILE_41610, zeilen)
        z41600 = next(z for z in zeilen if z.startswith('41600;')).split(';')
        z41610 = next(z for z in zeilen if z.startswith('41610;')).split(';')
        self.assertEqual(z41610[2:], z41600[2:])            # gleiche Kategorie, Art, direktes_buchen, kontoart ...
        self.assertEqual(zeilen.index(ZEILE_41610), zeilen.index(next(z for z in zeilen if z.startswith('41600;'))) + 1)

    def test_kein_50050_und_keine_neuen_kostenkonten(self):
        nummern = [z.split(';')[0] for z in self.zeilen()[1:]]
        self.assertNotIn('50050', nummern)
        weg = {z.split(';')[0] for z in FIXTURE_PATH_WEG.read_text(encoding='utf-8').splitlines()[1:]}
        self.assertEqual({n for n in nummern if n.startswith('50')}, {n for n in weg if n.startswith('50')})

    def test_rahmen_zh_sev_enthaelt_41610_weg_nicht(self):
        for typ in ('ZH', 'SEV'):
            self.assertIn('41610', [r['kontonummer'] for r in musterkontenrahmen_lesen(typ)])
        self.assertNotIn('41610', [r['kontonummer'] for r in musterkontenrahmen_lesen('WEG')])

    def test_csv_endet_unveraendert_mit_zeilenumbruch_ohne_bom(self):
        roh = FIXTURE_PATH_MIETE.read_bytes()
        self.assertTrue(roh.endswith(b'\n'))
        self.assertFalse(roh.startswith(b'\xef\xbb\xbf'))
        self.assertNotIn(b'\r', roh)


class NachziehenTest(TestCase):

    def setUp(self):
        self.objekt = _objekt('BK-NZ1')
        self.wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2027, beginn_monat=1, status='offen')
        # Bestandsobjekt "vor 6a": Rahmen ohne 41610
        for z in FIXTURE_PATH_MIETE.read_text(encoding='utf-8').splitlines()[1:]:
            nr, name, abr, direkt, vs, art, arge, argek = z.split(';')
            if nr != '41610':
                Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer=nr, kontoname=name, abrechnungsart=abr or None,
                                     direktes_buchen=direkt == 'ja', verteilerschluessel=vs or None, kontoart=art, arge_konto=arge == 'ja')

    def test_dry_run_zeigt_41610_und_schreibt_nichts(self):
        out = StringIO()
        call_command('kontenrahmen_miete_nachziehen', '--dry-run', '--objektnummer', 'BK-NZ1', stdout=out)
        self.assertIn('41610', out.getvalue())
        self.assertIn('würde 1 Konto/Konten anlegen', out.getvalue())
        self.assertFalse(Konto.objects.filter(kontonummer='41610').exists())

    def test_nachziehen_legt_nur_41610_an_und_aendert_nichts(self):
        vorher = {k.kontonummer: (k.pk, k.kontoname, k.abrechnungsart, k.direktes_buchen, k.verteilerschluessel, k.kontoart)
                  for k in Konto.objects.filter(wirtschaftsjahr=self.wj)}
        ergebnis = kenn = kontenrahmen_miete_nachziehen(self.objekt)
        self.assertEqual((ergebnis['fehlend'], ergebnis['angelegt']), (['41610'], 1))
        k = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='41610')
        self.assertEqual((k.kontoname, k.abrechnungsart, k.direktes_buchen, k.kontoart, k.aktiv), ('Erlöse BK-Abrechnung', None, False, 'standard', True))
        nachher = {x.kontonummer: (x.pk, x.kontoname, x.abrechnungsart, x.direktes_buchen, x.verteilerschluessel, x.kontoart)
                   for x in Konto.objects.filter(wirtschaftsjahr=self.wj) if x.kontonummer != '41610'}
        self.assertEqual(nachher, vorher)
        self.assertFalse(Konto.objects.filter(kontonummer='50050').exists())

    def test_zweiter_lauf_idempotent(self):
        kontenrahmen_miete_nachziehen(self.objekt)
        self.assertEqual(kontenrahmen_miete_nachziehen(self.objekt)['fehlend'], [])
        self.assertEqual(Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='41610').count(), 1)

    def test_weg_objekt_wird_nicht_beruehrt(self):
        weg = _objekt('BK-NZ2', 'WEG')
        with self.assertRaises(ValueError):
            kontenrahmen_miete_nachziehen(weg)
