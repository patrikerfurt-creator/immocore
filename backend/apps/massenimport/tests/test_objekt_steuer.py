"""
Massenimport Objekte: Spalten umsatzsteuer_pflichtig / versteuerung
(Mietbuchhaltung Stufe 1, Teilschritt C2).

ZH/SEV ohne gueltige Angabe -> Fehlerzeile (keine stille Default-Annahme);
WEG -> immer False, 'ja' ist Fehler; alte Dateien ohne die Spalten bleiben fuer WEG gueltig.
"""
from io import BytesIO

import openpyxl
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.massenimport.services import (
    commit_import, erzeuge_vorlage, parse_excel, preview_erstellen, validate_zeile,
)
from apps.objekte.models import Objekt

BASIS_HEADER = ['Objektart', 'Bezeichnung', 'Anschrift 1', 'PLZ1', 'ORT1', 'ANZ-RL']


def _xlsx(zeilen, mit_steuerspalten=True, header_ust='umsatzsteuer_pflichtig'):
    """zeilen: Liste von (objektart, bezeichnung, ust, versteuerung)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Tabelle1'
    header = list(BASIS_HEADER)
    if mit_steuerspalten:
        header += [header_ust, 'versteuerung']
    ws.append(header)
    for art, bez, ust, vers in zeilen:
        row = [art, bez, 'Musterstr. 1', '12345', 'Musterstadt', 0]
        if mit_steuerspalten:
            row += [ust, vers]
        ws.append(row)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


class ObjektImportSteuerTest(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='mi_steuer', password='x')

    def _preview(self, zeilen, **kw):
        return preview_erstellen(_xlsx(zeilen, **kw), self.user)

    def _status(self, zeilen, **kw):
        return [(z['status'], z['meldungen']) for z in self._preview(zeilen, **kw)['zeilen']]

    # --- Validierung -------------------------------------------------------
    def test_zh_ohne_spalte_ist_fehlerzeile_und_kein_objekt(self):
        result = self._preview([('ZH', 'Zinshaus A', None, None)], mit_steuerspalten=False)
        zeile = result['zeilen'][0]
        self.assertEqual(zeile['status'], 'fehler')
        self.assertTrue(any('umsatzsteuer_pflichtig' in m for m in zeile['meldungen']))
        ergebnis = commit_import(result['preview_token'], self.user)
        self.assertEqual(ergebnis['importiert'], 0)
        self.assertEqual(ergebnis['ergebnisse'][0]['status'], 'uebersprungen')
        self.assertFalse(Objekt.objects.filter(bezeichnung='Zinshaus A').exists())

    def test_zh_und_sev_mit_leerer_zelle_fehler(self):
        status = self._status([('ZH', 'Z1', None, None), ('SEV', 'S1', '', None)])
        self.assertEqual([s for s, _ in status], ['fehler', 'fehler'])

    def test_ungueltiger_wert_fehler(self):
        status = self._status([('ZH', 'Z1', 'vielleicht', None), ('WEG', 'W1', 'xyz', None)])
        self.assertEqual([s for s, _ in status], ['fehler', 'fehler'])
        self.assertIn('ungültig', ' '.join(status[0][1]))

    def test_weg_ja_ist_fehler(self):
        status = self._status([('WEG', 'W1', 'ja', None)])
        self.assertEqual(status[0][0], 'fehler')
        self.assertIn('WEG', ' '.join(status[0][1]))

    def test_weg_ohne_spalte_ok(self):
        status = self._status([('WEG', 'W2', None, None)], mit_steuerspalten=False)
        self.assertIn(status[0][0], ('ok', 'warnung'))

    def test_ungueltige_versteuerung_fehler(self):
        status = self._status([('ZH', 'Z1', 'ja', 'xx'), ('WEG', 'W1', 'nein', 'xx')])
        self.assertEqual([s for s, _ in status], ['fehler', 'fehler'])
        self.assertIn('versteuerung', ' '.join(status[0][1]))

    def test_schreibweisen_case_insensitiv(self):
        for wert in ('ja', 'JA', 'Ja', 'true', 'TRUE', 1, True, 'nein', 'NEIN', 'false', 0, False):
            status = self._status([('ZH', 'Z1', wert, None)])
            self.assertIn(status[0][0], ('ok', 'warnung'), f'{wert!r}: {status}')

    def test_spaltenueberschrift_case_insensitiv(self):
        status = self._status([('ZH', 'Z1', 'ja', 'soll')], header_ust='Umsatzsteuer_Pflichtig')
        self.assertIn(status[0][0], ('ok', 'warnung'))

    def test_validate_zeile_direkt(self):
        zeile = parse_excel(_xlsx([('ZH', 'Z1', 'ja', 'soll')]))[0]
        self.assertEqual(zeile['umsatzsteuer_pflichtig_roh'], 'ja')
        self.assertIn(validate_zeile(zeile)[0], ('ok', 'warnung'))

    # --- Commit ------------------------------------------------------------
    def _importiere(self, zeilen, **kw):
        result = self._preview(zeilen, **kw)
        ergebnis = commit_import(result['preview_token'], self.user)
        return result, ergebnis

    def test_zh_ja_soll_legt_objekt_mit_flags_an(self):
        _, ergebnis = self._importiere([('ZH', 'Zinshaus Soll', 'ja', 'soll')])
        self.assertEqual(ergebnis['importiert'], 1, ergebnis)
        objekt = Objekt.objects.get(bezeichnung='Zinshaus Soll')
        self.assertTrue(objekt.umsatzsteuer_pflichtig)
        self.assertEqual(objekt.versteuerung, 'soll')

    def test_zh_ja_ohne_versteuerung_default_ist(self):
        _, ergebnis = self._importiere([('ZH', 'Zinshaus Ist', 'ja', None)])
        self.assertEqual(ergebnis['importiert'], 1, ergebnis)
        objekt = Objekt.objects.get(bezeichnung='Zinshaus Ist')
        self.assertTrue(objekt.umsatzsteuer_pflichtig)
        self.assertEqual(objekt.versteuerung, 'ist')

    def test_sev_nein_ist_nicht_pflichtig_und_ignoriert_versteuerung(self):
        _, ergebnis = self._importiere([('SEV', 'SEV Nein', 'nein', 'soll')])
        self.assertEqual(ergebnis['importiert'], 1, ergebnis)
        objekt = Objekt.objects.get(bezeichnung='SEV Nein')
        self.assertFalse(objekt.umsatzsteuer_pflichtig)
        self.assertEqual(objekt.versteuerung, 'ist')

    def test_weg_ohne_spalte_alte_datei_wird_importiert(self):
        _, ergebnis = self._importiere([('WEG', 'WEG Alt', None, None)], mit_steuerspalten=False)
        self.assertEqual(ergebnis['importiert'], 1, ergebnis)
        objekt = Objekt.objects.get(bezeichnung='WEG Alt')
        self.assertFalse(objekt.umsatzsteuer_pflichtig)
        self.assertEqual(objekt.versteuerung, 'ist')

    def test_gemischte_datei_nur_gueltige_zeilen_werden_importiert(self):
        _, ergebnis = self._importiere([
            ('ZH', 'Gemischt ZH ohne', None, None),
            ('ZH', 'Gemischt ZH mit', 'ja', None),
            ('WEG', 'Gemischt WEG ja', 'ja', None),
            ('WEG', 'Gemischt WEG', 'nein', None),
        ])
        self.assertEqual(ergebnis['importiert'], 2, ergebnis)
        self.assertEqual(
            set(Objekt.objects.filter(bezeichnung__startswith='Gemischt').values_list('bezeichnung', flat=True)),
            {'Gemischt ZH mit', 'Gemischt WEG'},
        )

    def test_alte_vorschau_ohne_steuerschluessel_importiert_zh_nicht(self):
        """Vorschau aus der Zeit vor der Aenderung (30-Min-Token): ZH ohne Angabe -> Fehler beim Commit."""
        from apps.massenimport.models import ImportJob
        result = self._preview([('ZH', 'Zinshaus Altvorschau', 'ja', None)])
        job = ImportJob.objects.get(preview_token=result['preview_token'])
        daten = job.ergebnis['zeilen'][0]['_daten']
        daten.pop('umsatzsteuer_pflichtig_roh')
        daten.pop('versteuerung_roh')
        job.save()
        ergebnis = commit_import(result['preview_token'], self.user)
        self.assertEqual(ergebnis['importiert'], 0)
        self.assertEqual(ergebnis['ergebnisse'][0]['status'], 'fehler')
        self.assertFalse(Objekt.objects.filter(bezeichnung='Zinshaus Altvorschau').exists())

    # --- Vorlage -----------------------------------------------------------
    def test_vorlage_enthaelt_neue_spalten_und_ist_parsebar(self):
        zeilen = parse_excel(erzeuge_vorlage())
        self.assertEqual(len(zeilen), 1)
        z = zeilen[0]
        self.assertEqual(z['baujahr'], 1985)
        self.assertEqual(z['anz_rl'], 1)
        self.assertEqual(z['umsatzsteuer_pflichtig_roh'], 'nein')
        self.assertEqual(validate_zeile(z)[0] in ('ok', 'warnung'), True)
