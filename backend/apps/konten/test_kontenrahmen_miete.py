"""Stufe 2 Mietbuchhaltung (Teil A): Musterkontenrahmen Miete fuer ZH/SEV.

Deckt ab: CSV-Integritaet (Uebernahme byte-gleich aus dem WEG-Rahmen), Anlage-Service je
Objekttyp, Nachziehen fuer Bestandsobjekte (Service + Command), Objektanlage-Wizard,
lesender Endpunkt und den Fix am Command load_musterkontenrahmen. WEG bleibt unveraendert (F8).
"""
import csv
from datetime import date
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from apps.konten.models import Konto
from apps.konten.services import (
    FIXTURE_PATH, FIXTURE_PATH_MIETE, FIXTURE_PATH_WEG, kontenrahmen_anlegen,
    kontenrahmen_miete_nachziehen, musterkontenrahmen_lesen,
)
from apps.massenimport.services import commit_import, preview_erstellen
from apps.massenimport.tests.test_objekt_steuer import _xlsx
from apps.objekte.models import Objekt, Wirtschaftsjahr
from apps.prozesse.tests.test_objekt_anlage_mietvertraege import _WizardBasis

NEUE_KONTEN = {
    '41500': 'Erlöse Miete',
    '41600': 'Erlöse NK-Vorauszahlung',
    '41610': 'Erlöse BK-Abrechnung',                 # Phase 6a: Spitze der BK-Abrechnung Mieter
    '1776': 'Umsatzsteuer (Verbindlichkeit)',
    '1576': 'Abziehbare Vorsteuer',
    '1780': 'USt-Zahllast / -Vorauszahlung',
    '1650': 'Erhaltene Mietkautionen (Treuhand)',
    '18100': 'Kautionskonto (Treuhand)',            # Stufe 4f-8a: Bank-Sachkonto der Mietkaution (Sammel-Treuhandkonto)
    '49800': 'Zinserträge aus Verzug (Mieter)',      # Stufe 4d-2: Verzugszinsen Mieter
}
WEG_SPEZIFISCH = ['09911', '18911', '41900', '41911', '41930', '49500', '49911', '57911']
NEUTRAL = ['13600', '13650', '13700', '14600', '15900', '16000', '18000', '19000', '39000',
           '41940', '41941', '41950', '49600', '49700', '90000', '90080', '90090', '91000']


def _zeilen_roh(pfad):
    """(Header, {kontonummer: Rohzeile als bytes}, Rohbytes) — ohne jede Dekodierung der Zeilen."""
    roh = pfad.read_bytes()
    zeilen = roh.split(b'\n')
    assert zeilen[-1] == b'', 'CSV muss mit Zeilenumbruch enden'
    zeilen = zeilen[:-1]
    return zeilen[0], {z.split(b';')[0].decode(): z for z in zeilen[1:]}, roh


def _objekt(nr, typ):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ,
        strasse='Teststr. 1', plz='60000', ort='Teststadt',
        verwaltung_seit=date(2020, 1, 1),
    )


def _wj(objekt, jahr=2026, status='offen'):
    return Wirtschaftsjahr.objects.create(objekt=objekt, jahr=jahr, beginn_monat=1, status=status)


def _anzahl_datenzeilen(pfad):
    return len(_zeilen_roh(pfad)[1])


class CsvIntegritaetTest(SimpleTestCase):

    def setUp(self):
        self.weg_header, self.weg, self.weg_roh = _zeilen_roh(FIXTURE_PATH_WEG)
        self.miete_header, self.miete, self.miete_roh = _zeilen_roh(FIXTURE_PATH_MIETE)

    def test_alias_fixture_path_zeigt_auf_weg(self):
        self.assertEqual(FIXTURE_PATH, FIXTURE_PATH_WEG)

    def test_header_gleich(self):
        self.assertEqual(self.miete_header, self.weg_header)

    def test_kodierung_und_zeilenende_wie_weg(self):
        for roh in (self.weg_roh, self.miete_roh):
            self.assertFalse(roh.startswith(b'\xef\xbb\xbf'))
            self.assertNotIn(b'\r', roh)
            roh.decode('utf-8')

    def test_keine_doppelten_nummern(self):
        with open(FIXTURE_PATH_MIETE, encoding='utf-8-sig', newline='') as f:
            nummern = [r['kontonummer'] for r in csv.DictReader(f, delimiter=';')]
        self.assertEqual(len(nummern), len(set(nummern)))
        self.assertEqual(len(nummern), len(self.miete))

    def test_neue_konten_vorhanden_und_nicht_direkt_buchbar(self):
        rahmen = {r['kontonummer']: r for r in musterkontenrahmen_lesen('ZH')}
        for nummer, name in NEUE_KONTEN.items():
            self.assertIn(nummer, rahmen)
            r = rahmen[nummer]
            self.assertEqual(r['kontoname'], name)
            self.assertEqual(r['direktes_buchen'], 'nein')
            self.assertEqual(r['kontoart'], 'standard')
            self.assertEqual(r['abrechnungsart'], '')
            self.assertEqual(r['verteilerschluessel'], '')
            self.assertEqual(r['arge_konto'], 'nein')

    def test_weg_spezifische_konten_fehlen(self):
        for nummer in WEG_SPEZIFISCH:
            self.assertNotIn(nummer, self.miete)
            self.assertIn(nummer, self.weg)

    def test_jede_uebernommene_zeile_ist_byte_gleich_zur_weg_zeile(self):
        uebernommen = [n for n in self.miete if n not in NEUE_KONTEN]
        self.assertTrue(uebernommen)
        for nummer in uebernommen:
            self.assertIn(nummer, self.weg, nummer)
            self.assertEqual(self.miete[nummer], self.weg[nummer], nummer)

    def test_neutrale_konten_enthalten(self):
        for nummer in NEUTRAL:
            self.assertIn(nummer, self.miete)

    def test_kostenkonten_50_und_55_vollstaendig_und_unveraendert(self):
        for lo, hi in ((50100, 50800), (55100, 55905)):
            erwartet = {n for n in self.weg if lo <= int(n) <= hi}
            vorhanden = {n for n in self.miete if lo <= int(n) <= hi}
            self.assertEqual(vorhanden, erwartet)
            self.assertTrue(erwartet)
            for n in erwartet:
                self.assertEqual(self.miete[n], self.weg[n])
        for n in ('50299', '50300', '50360'):
            self.assertIn(n, self.miete)

    def test_gesamtmenge_ist_neutral_plus_kosten_plus_neu(self):
        kosten = {n for n in self.weg if 50100 <= int(n) <= 50800 or 55100 <= int(n) <= 55905}
        self.assertEqual(set(self.miete), set(NEUTRAL) | kosten | set(NEUE_KONTEN))


class KontenrahmenAnlegenTest(TestCase):

    def _anlegen(self, typ, nr):
        objekt = _objekt(nr, typ)
        wj = _wj(objekt)
        return objekt, wj, kontenrahmen_anlegen(wirtschaftsjahr_id=str(wj.id))

    def test_zh_und_sev_bekommen_miete_rahmen(self):
        erwartet = _anzahl_datenzeilen(FIXTURE_PATH_MIETE)
        for typ, nr in (('ZH', 'KM001'), ('SEV', 'KM002')):
            objekt, wj, ergebnis = self._anlegen(typ, nr)
            self.assertEqual(ergebnis, {'angelegt': erwartet}, typ)
            konten = Konto.objects.filter(wirtschaftsjahr=wj)
            self.assertEqual(konten.count(), erwartet)
            self.assertTrue(konten.filter(kontonummer='41500').exists())
            for nummer in WEG_SPEZIFISCH:
                self.assertFalse(konten.filter(kontonummer=nummer).exists(), nummer)

    def test_konto_felder_aus_csv(self):
        _, wj, _ = self._anlegen('ZH', 'KM003')
        k = Konto.objects.get(wirtschaftsjahr=wj, kontonummer='41500')
        self.assertEqual(k.kontoname, 'Erlöse Miete')
        self.assertFalse(k.direktes_buchen)
        self.assertIsNone(k.abrechnungsart)
        self.assertIsNone(k.verteilerschluessel)
        self.assertTrue(k.aktiv)
        k = Konto.objects.get(wirtschaftsjahr=wj, kontonummer='50100')
        self.assertEqual((k.abrechnungsart, k.verteilerschluessel), ('900', '010'))
        k = Konto.objects.get(wirtschaftsjahr=wj, kontonummer='50300')
        self.assertTrue(k.arge_konto)
        self.assertEqual(k.kontoart, 'unterkonto')

    def test_idempotent(self):
        _, wj, ersterlauf = self._anlegen('ZH', 'KM004')
        anzahl = Konto.objects.filter(wirtschaftsjahr=wj).count()
        zweiterlauf = kontenrahmen_anlegen(wirtschaftsjahr_id=str(wj.id))
        self.assertEqual(zweiterlauf, {'angelegt': 0})
        self.assertEqual(Konto.objects.filter(wirtschaftsjahr=wj).count(), anzahl)

    def test_per_objekt_id_nimmt_neuestes_offenes_wj(self):
        objekt = _objekt('KM005', 'SEV')
        _wj(objekt, 2025, 'abgeschlossen')
        wj = _wj(objekt, 2026)
        kontenrahmen_anlegen(objekt_id=str(objekt.id))
        self.assertTrue(Konto.objects.filter(wirtschaftsjahr=wj).exists())

    def test_guard_konten_in_anderem_wj(self):
        objekt = _objekt('KM006', 'ZH')
        wj_alt = _wj(objekt, 2025, 'abgeschlossen')
        Konto.objects.create(wirtschaftsjahr=wj_alt, kontonummer='18000', kontoname='Bank 1')
        wj_neu = _wj(objekt, 2026)
        self.assertEqual(kontenrahmen_anlegen(wirtschaftsjahr_id=str(wj_neu.id)), {'angelegt': 0})
        self.assertFalse(Konto.objects.filter(wirtschaftsjahr=wj_neu).exists())

    def test_unbekannter_typ_fehlermeldung(self):
        objekt = _objekt('KM007', 'ZH')
        wj = _wj(objekt)
        Objekt.objects.filter(pk=objekt.pk).update(objekt_typ='XX')
        with self.assertRaisesMessage(ValueError, "Kein Musterkontenrahmen für Objekttyp 'XX'"):
            kontenrahmen_anlegen(wirtschaftsjahr_id=str(wj.id))
        self.assertFalse(Konto.objects.filter(wirtschaftsjahr=wj).exists())

    def test_weg_unveraendert_gegenprobe(self):
        objekt, wj, ergebnis = self._anlegen('WEG', 'KM008')
        erwartet = _anzahl_datenzeilen(FIXTURE_PATH_WEG)
        self.assertEqual(ergebnis, {'angelegt': erwartet})
        konten = Konto.objects.filter(wirtschaftsjahr=wj)
        self.assertEqual(konten.count(), erwartet)
        self.assertTrue(konten.filter(kontonummer='41900').exists())
        self.assertTrue(konten.filter(kontonummer='57911').exists())
        self.assertFalse(konten.filter(kontonummer='41500').exists())
        self.assertEqual(kontenrahmen_anlegen(wirtschaftsjahr_id=str(wj.id)), {'angelegt': 0})


class KontenrahmenMieteNachziehenTest(TestCase):

    def setUp(self):
        self.gesamt = _anzahl_datenzeilen(FIXTURE_PATH_MIETE)

    def _bestandsobjekt(self, nr='NZ001', typ='ZH'):
        """Bestandsobjekt wie vom alten Wizard: WEG-Rahmen im WJ."""
        objekt = _objekt(nr, typ)
        wj = _wj(objekt)
        Objekt.objects.filter(pk=objekt.pk).update(objekt_typ='WEG')
        kontenrahmen_anlegen(wirtschaftsjahr_id=str(wj.id))
        Objekt.objects.filter(pk=objekt.pk).update(objekt_typ=typ)
        return Objekt.objects.get(pk=objekt.pk), wj

    def _stand(self, wj):
        return sorted(Konto.objects.filter(wirtschaftsjahr=wj).values_list(
            'id', 'kontonummer', 'kontoname', 'aktiv', 'direktes_buchen', 'abrechnungsart'))

    def test_dry_run_schreibt_nichts(self):
        objekt, wj = self._bestandsobjekt()
        vorher = self._stand(wj)
        ergebnis = kontenrahmen_miete_nachziehen(objekt, dry_run=True)
        self.assertEqual(self._stand(wj), vorher)
        self.assertEqual(ergebnis['angelegt'], 0)
        self.assertIsNone(ergebnis['uebersprungen'])
        self.assertEqual(ergebnis['objekt'], 'NZ001')
        self.assertEqual(ergebnis['wirtschaftsjahr'], 2026)
        self.assertEqual(sorted(ergebnis['fehlend']), sorted(NEUE_KONTEN))

    def test_legt_nur_fehlende_an_und_laesst_bestand_unveraendert(self):
        objekt, wj = self._bestandsobjekt()
        Konto.objects.filter(wirtschaftsjahr=wj, kontonummer='50100').update(
            kontoname='Hausmeister (angepasst)', aktiv=False)
        vorher = {t[1]: t for t in self._stand(wj)}
        ergebnis = kontenrahmen_miete_nachziehen(objekt)
        self.assertEqual(ergebnis['angelegt'], len(NEUE_KONTEN))
        self.assertEqual(sorted(ergebnis['fehlend']), sorted(NEUE_KONTEN))
        nachher = {t[1]: t for t in self._stand(wj)}
        for nummer, zeile in vorher.items():
            self.assertEqual(nachher[nummer], zeile, nummer)
        self.assertEqual(set(nachher) - set(vorher), set(NEUE_KONTEN))
        # WEG-Konten bleiben (werden nicht geloescht)
        for nummer in WEG_SPEZIFISCH:
            self.assertIn(nummer, nachher)
        self.assertEqual(nachher['50100'][2], 'Hausmeister (angepasst)')
        self.assertFalse(nachher['50100'][3])

    def test_idempotent(self):
        objekt, wj = self._bestandsobjekt()
        kontenrahmen_miete_nachziehen(objekt)
        stand = self._stand(wj)
        ergebnis = kontenrahmen_miete_nachziehen(objekt)
        self.assertEqual((ergebnis['fehlend'], ergebnis['angelegt']), ([], 0))
        self.assertEqual(self._stand(wj), stand)

    def test_objekt_ohne_konten_bekommt_kompletten_rahmen(self):
        objekt = _objekt('NZ002', 'SEV')
        wj = _wj(objekt)
        ergebnis = kontenrahmen_miete_nachziehen(objekt)
        self.assertEqual(ergebnis['angelegt'], self.gesamt)
        self.assertEqual(Konto.objects.filter(wirtschaftsjahr=wj).count(), self.gesamt)

    def test_ignoriert_guard_anderes_wj_und_nimmt_neuestes_offenes(self):
        objekt = _objekt('NZ003', 'ZH')
        wj_alt = _wj(objekt, 2025, 'abgeschlossen')
        Konto.objects.create(wirtschaftsjahr=wj_alt, kontonummer='18000', kontoname='Bank 1')
        wj_neu = _wj(objekt, 2026)
        ergebnis = kontenrahmen_miete_nachziehen(objekt)
        self.assertEqual(ergebnis['wirtschaftsjahr'], 2026)
        self.assertEqual(ergebnis['angelegt'], self.gesamt)
        self.assertEqual(Konto.objects.filter(wirtschaftsjahr=wj_alt).count(), 1)
        self.assertEqual(Konto.objects.filter(wirtschaftsjahr=wj_neu).count(), self.gesamt)

    def test_kein_offenes_wj_wird_uebersprungen(self):
        objekt = _objekt('NZ004', 'ZH')
        wj = _wj(objekt, 2025, 'abgeschlossen')
        ergebnis = kontenrahmen_miete_nachziehen(objekt)
        self.assertEqual(ergebnis['uebersprungen'], 'Kein offenes Wirtschaftsjahr')
        self.assertIsNone(ergebnis['wirtschaftsjahr'])
        self.assertEqual((ergebnis['fehlend'], ergebnis['angelegt']), ([], 0))
        self.assertFalse(Konto.objects.filter(wirtschaftsjahr=wj).exists())

    def test_objekt_ohne_wj_wird_uebersprungen(self):
        ergebnis = kontenrahmen_miete_nachziehen(_objekt('NZ005', 'ZH'))
        self.assertEqual(ergebnis['uebersprungen'], 'Kein offenes Wirtschaftsjahr')

    def test_weg_objekt_wird_abgelehnt(self):
        objekt = _objekt('NZ006', 'WEG')
        wj = _wj(objekt)
        with self.assertRaises(ValueError):
            kontenrahmen_miete_nachziehen(objekt)
        self.assertFalse(Konto.objects.filter(wirtschaftsjahr=wj).exists())


class KontenrahmenMieteNachziehenCommandTest(TestCase):

    def setUp(self):
        self.zh = _objekt('CM001', 'ZH')
        self.wj_zh = _wj(self.zh)
        self.sev = _objekt('CM002', 'SEV')
        self.wj_sev = _wj(self.sev, 2025, 'abgeschlossen')   # kein offenes WJ
        self.weg = _objekt('CM003', 'WEG')
        self.wj_weg = _wj(self.weg)

    def _lauf(self, *args):
        out = StringIO()
        call_command('kontenrahmen_miete_nachziehen', *args, stdout=out, stderr=StringIO())
        return out.getvalue()

    def test_dry_run_schreibt_nichts(self):
        ausgabe = self._lauf('--dry-run')
        self.assertFalse(Konto.objects.exists())
        self.assertIn('[dry-run]', ausgabe)
        self.assertIn('CM001', ausgabe)
        self.assertIn('übersprungen: Objekt CM002', ausgabe)
        self.assertNotIn('CM003', ausgabe)
        self.assertIn('würden angelegt', ausgabe)

    def test_echter_lauf_und_idempotenz(self):
        gesamt = _anzahl_datenzeilen(FIXTURE_PATH_MIETE)
        ausgabe = self._lauf()
        self.assertEqual(Konto.objects.filter(wirtschaftsjahr=self.wj_zh).count(), gesamt)
        self.assertFalse(Konto.objects.filter(wirtschaftsjahr=self.wj_sev).exists())
        self.assertFalse(Konto.objects.filter(wirtschaftsjahr=self.wj_weg).exists())
        self.assertIn(f'Zusammenfassung: {gesamt} Konto/Konten angelegt', ausgabe)
        zweiter = self._lauf()
        self.assertEqual(Konto.objects.count(), gesamt)
        self.assertIn('Zusammenfassung: 0 Konto/Konten angelegt', zweiter)

    def test_objektnummer_filter(self):
        self._lauf('--objektnummer', 'CM001')
        self.assertTrue(Konto.objects.filter(wirtschaftsjahr=self.wj_zh).exists())
        from django.core.management import CommandError
        with self.assertRaises(CommandError):
            self._lauf('--objektnummer', 'CM003')   # WEG ist kein Kandidat


class LoadMusterkontenrahmenCommandTest(TestCase):
    """Fix: objekt_id wurde positional als wirtschaftsjahr_id uebergeben."""

    def test_command_legt_rahmen_je_objekttyp_an(self):
        for typ, nr, datei in (('WEG', 'LM001', FIXTURE_PATH_WEG), ('ZH', 'LM002', FIXTURE_PATH_MIETE)):
            objekt = _objekt(nr, typ)
            wj = _wj(objekt)
            out, err = StringIO(), StringIO()
            call_command('load_musterkontenrahmen', objekt=str(objekt.id), stdout=out, stderr=err)
            self.assertEqual(err.getvalue(), '', typ)
            self.assertEqual(Konto.objects.filter(wirtschaftsjahr=wj).count(), _anzahl_datenzeilen(datei), typ)


class WizardKontenrahmenTest(_WizardBasis):

    def _wizard(self, typ, nummer, konten=None, bankkonten=None, **step1_extra):
        step1_extra.setdefault('umsatzsteuer_pflichtig', False)
        p = self._prozess(typ, nummer, [], **(step1_extra if typ != 'WEG' else {}))
        p.steps_data['7'] = {'konten': konten or []}
        if bankkonten is not None:
            p.steps_data['6'] = {'bankkonten': bankkonten}
        p.save()
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        objekt = Objekt.objects.get(pk=response.data['objekt_id'])
        return objekt, Wirtschaftsjahr.objects.get(objekt=objekt)

    def test_zh_und_sev_bekommen_miete_rahmen_ohne_weg_konten(self):
        erwartet = {r['kontonummer'] for r in musterkontenrahmen_lesen('ZH')}
        for typ, nr in (('ZH', '990301'), ('SEV', '990302')):
            _, wj = self._wizard(typ, nr)
            nummern = set(Konto.objects.filter(wirtschaftsjahr=wj).values_list('kontonummer', flat=True))
            self.assertEqual(nummern, erwartet, typ)
            self.assertNotIn('41900', nummern)
            self.assertNotIn('57911', nummern)

    def test_zh_step7_override_aktiv_false_wirkt_und_fremde_konten_werden_ignoriert(self):
        konten = [
            {'kontonummer': '50100', 'aktiv': False},
            {'kontonummer': '50110', 'kontoname': 'Reinigung Haus', 'verteilerschluessel': '020'},
            {'kontonummer': '41900', 'kontoname': 'Hausgeld', 'aktiv': True},
            {'kontonummer': '99999', 'kontoname': 'Frei erfunden', 'aktiv': True},
            {'kontonummer': '57911', 'aktiv': False},
        ]
        _, wj = self._wizard('ZH', '990303', konten=konten)
        qs = Konto.objects.filter(wirtschaftsjahr=wj)
        self.assertFalse(qs.get(kontonummer='50100').aktiv)
        k = qs.get(kontonummer='50110')
        self.assertEqual((k.kontoname, k.verteilerschluessel), ('Reinigung Haus', '020'))
        self.assertTrue(k.aktiv)
        for nummer in ('41900', '99999', '57911'):
            self.assertFalse(qs.filter(kontonummer=nummer).exists(), nummer)
        self.assertEqual(qs.count(), _anzahl_datenzeilen(FIXTURE_PATH_MIETE))

    def test_zh_step7_unberuehrte_felder_bleiben(self):
        _, wj = self._wizard('SEV', '990304', konten=[{'kontonummer': '41500', 'kontoname': 'Mieterlöse'}])
        k = Konto.objects.get(wirtschaftsjahr=wj, kontonummer='41500')
        self.assertEqual(k.kontoname, 'Mieterlöse')
        self.assertFalse(k.direktes_buchen)   # nicht im Eintrag -> unveraendert

    def test_zh_summierung_bleibt_nicht_direkt_buchbar(self):
        _, wj = self._wizard('ZH', '990305', konten=[{'kontonummer': '50299', 'direktes_buchen': True}])
        self.assertFalse(Konto.objects.get(wirtschaftsjahr=wj, kontonummer='50299').direktes_buchen)

    def test_zh_keine_ruecklagen_konten(self):
        bank = [
            {'konto_typ': 'bewirtschaftung', 'bezeichnung': 'Bewirtschaftung'},
            {'konto_typ': 'ruecklage', 'bezeichnung': 'Rücklage I', 'reihenfolge': 1},
            {'konto_typ': 'ruecklage', 'bezeichnung': 'Rücklage II', 'reihenfolge': 2},
        ]
        _, wj = self._wizard('ZH', '990306', bankkonten=bank)
        self.assertEqual(Konto.objects.filter(wirtschaftsjahr=wj).count(),
                         _anzahl_datenzeilen(FIXTURE_PATH_MIETE))

    def test_weg_wizard_weiterhin_weg_rahmen_und_alte_step7_logik(self):
        konten = [
            {'kontonummer': '50100', 'aktiv': False},
            {'kontonummer': '99999', 'kontoname': 'Eigenes Konto', 'direktes_buchen': True},
        ]
        _, wj = self._wizard('WEG', '990307', konten=konten)
        qs = Konto.objects.filter(wirtschaftsjahr=wj)
        weg = {r['kontonummer'] for r in musterkontenrahmen_lesen('WEG')}
        self.assertEqual(set(qs.values_list('kontonummer', flat=True)), weg | {'99999'})
        self.assertTrue(qs.filter(kontonummer='41900').exists())
        self.assertTrue(qs.filter(kontonummer='57911').exists())
        self.assertFalse(qs.filter(kontonummer='41500').exists())
        self.assertFalse(qs.get(kontonummer='50100').aktiv)

    def test_weg_wizard_mit_zwei_ruecklagen_legt_ruecklagen_konten_an(self):
        bank = [
            {'konto_typ': 'bewirtschaftung', 'bezeichnung': 'Bewirtschaftung'},
            {'konto_typ': 'ruecklage', 'bezeichnung': 'Rücklage I', 'reihenfolge': 1},
            {'konto_typ': 'ruecklage', 'bezeichnung': 'Rücklage II', 'reihenfolge': 2},
        ]
        _, wj = self._wizard('WEG', '990308', bankkonten=bank)
        self.assertGreater(Konto.objects.filter(wirtschaftsjahr=wj).count(),
                           _anzahl_datenzeilen(FIXTURE_PATH_WEG))


class MusterkontenrahmenEndpunktTest(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='mk_user', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = '/api/v1/konten/musterkontenrahmen/'

    def test_drei_typen(self):
        for typ, datei in (('WEG', FIXTURE_PATH_WEG), ('ZH', FIXTURE_PATH_MIETE), ('SEV', FIXTURE_PATH_MIETE)):
            r = self.client.get(self.url, {'objekt_typ': typ})
            self.assertEqual(r.status_code, 200, typ)
            self.assertEqual(len(r.data), _anzahl_datenzeilen(datei), typ)
            self.assertEqual(set(r.data[0]), {
                'kontonummer', 'kontoname', 'abrechnungsart', 'direktes_buchen',
                'verteilerschluessel', 'kontoart', 'arge_konto'})

    def test_inhalt_und_typen(self):
        r = self.client.get(self.url, {'objekt_typ': 'ZH'})
        nach_nr = {z['kontonummer']: z for z in r.data}
        self.assertEqual(nach_nr['41500'], {
            'kontonummer': '41500', 'kontoname': 'Erlöse Miete', 'abrechnungsart': '',
            'direktes_buchen': False, 'verteilerschluessel': '', 'kontoart': 'standard',
            'arge_konto': False})
        self.assertIs(nach_nr['13700']['direktes_buchen'], True)
        self.assertIs(nach_nr['50300']['arge_konto'], True)
        self.assertEqual(nach_nr['50100']['verteilerschluessel'], '010')
        self.assertNotIn('41900', nach_nr)
        weg = {z['kontonummer'] for z in self.client.get(self.url, {'objekt_typ': 'WEG'}).data}
        self.assertIn('41900', weg)
        self.assertNotIn('41500', weg)

    def test_fehlend_oder_ungueltig_ist_400(self):
        self.assertEqual(self.client.get(self.url).status_code, 400)
        self.assertEqual(self.client.get(self.url, {'objekt_typ': 'XX'}).status_code, 400)
        self.assertEqual(self.client.get(self.url, {'objekt_typ': 'zh'}).status_code, 400)

    def test_route_kollidiert_nicht_mit_detail_route(self):
        r = self.client.get(self.url, {'objekt_typ': 'ZH'})
        self.assertIsInstance(r.data, list)

    def test_ohne_anmeldung_abgewiesen(self):
        r = APIClient().get(self.url, {'objekt_typ': 'ZH'})
        self.assertIn(r.status_code, (401, 403))


class MassenimportKontenrahmenTest(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='mk_import', password='x')

    def _import(self, art, bezeichnung, ust, versteuerung):
        result = preview_erstellen(_xlsx([(art, bezeichnung, ust, versteuerung)]), self.user)
        ergebnis = commit_import(result['preview_token'], self.user)
        self.assertEqual(ergebnis['importiert'], 1, ergebnis)
        return Konto.objects.filter(wirtschaftsjahr__objekt__bezeichnung=bezeichnung)

    def test_zh_und_sev_import_legen_miete_rahmen_an(self):
        gesamt = _anzahl_datenzeilen(FIXTURE_PATH_MIETE)
        for art in ('ZH', 'SEV'):
            konten = self._import(art, f'Import {art}', 'ja', 'soll')
            self.assertEqual(konten.count(), gesamt, art)
            self.assertTrue(konten.filter(kontonummer='41500').exists())
            self.assertFalse(konten.filter(kontonummer='41900').exists())

    def test_weg_import_unveraendert(self):
        konten = self._import('WEG', 'Import WEG', 'nein', None)
        self.assertEqual(konten.count(), _anzahl_datenzeilen(FIXTURE_PATH_WEG))
        self.assertTrue(konten.filter(kontonummer='57911').exists())
        self.assertFalse(konten.filter(kontonummer='41500').exists())
