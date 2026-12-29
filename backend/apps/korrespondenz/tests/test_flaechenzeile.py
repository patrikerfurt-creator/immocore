"""Flächenzeile im Betreffblock: Flächennummer, Flächenbezeichnung, Lage."""
from django.test import SimpleTestCase

from apps.korrespondenz.services.brief_layout_service import baue_objektzeilen


class FlaechenzeileTest(SimpleTestCase):
    def _zeile(self, **einheit):
        return baue_objektzeilen({'einheit': einheit})

    def test_bezeichnung_steht_zwischen_nummer_und_lage(self):
        self.assertEqual(
            self._zeile(flaechennummer='220101', einheit_nr='Wohnung Nr. 299', lage='1. OG links', typ='Wohnung'),
            ['Fläche: 220101-Wohnung Nr. 299, 1. OG links'])

    def test_stellplatz_ohne_lage(self):
        self.assertEqual(
            self._zeile(flaechennummer='800121', einheit_nr='Stellplatz Nr. 121', typ='Stellplatz'),
            ['Fläche: 800121-Stellplatz Nr. 121'])

    def test_reine_zahl_bekommt_den_typ(self):
        self.assertEqual(
            self._zeile(flaechennummer='0012', einheit_nr='12', lage='2. OG', typ='Wohnung'),
            ['Fläche: 0012-Wohnung 12, 2. OG'])

    def test_keine_doppelungen(self):
        self.assertEqual(
            self._zeile(flaechennummer='100001', einheit_nr='Haus 1-0.1', lage='Haus 1', typ='Wohnung'),
            ['Fläche: 100001-Haus 1-0.1'])
        self.assertEqual(
            self._zeile(flaechennummer='0012', einheit_nr='12', lage='Wohnung 2. OG links', typ='Wohnung'),
            ['Fläche: 0012-Wohnung 2. OG links'])

    def test_ohne_einheit_keine_zeile(self):
        self.assertEqual(baue_objektzeilen({}), [])
