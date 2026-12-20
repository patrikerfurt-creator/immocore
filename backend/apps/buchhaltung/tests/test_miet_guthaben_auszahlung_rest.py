"""Stufe GA-2: Schalter und harte Code-Sperre (Design T13) sowie die REST-Schicht der Guthaben-Auszahlung.

* ``SchalterCodeStandTest`` (unittest.TestCase) prueft den ECHTEN Code-Stand OHNE Patch: die harte Konstante steht auf False.
* Die REST-Tests laufen mit freigegebenem Schalter (``AuszahlungsBasis``); der Schalter-Aus-Pfad wird per override_settings bzw. Patch geprueft.
"""
import uuid
from datetime import date
from unittest import mock

import unittest

from django.test import override_settings

from apps.buchhaltung.models import Buchung, MietGuthabenAuszahlung
from apps.buchhaltung.services import miet_guthaben_auszahlung_service as gas
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_guthaben_auszahlung_hilfen import FREMD, MAERZ, AuszahlungsBasis

URL = '/api/v1/miet-guthaben-auszahlungen/'
T_10_03 = date(2027, 3, 10)


class SchalterCodeStandTest(unittest.TestCase):
    """Der ausgelieferte Code-Stand: harte Konstante False, Umgebungsschalter Default aus - ohne jeden Test-Patch. Bewusst ``unittest.TestCase`` (kein DB-Zugriff):
    ein Django-``SimpleTestCase`` sperrt die DB-Verbindungen und stoerte im Parallellauf die Thread-Tests anderer Klassen im selben Prozess."""

    def test_harte_konstante_ist_im_code_false(self):
        self.assertIs(gas._GUTHABEN_AUSZAHLUNG_FREIGEGEBEN, False)

    @override_settings(MIET_GUTHABEN_AUSZAHLUNG_AKTIV=True)
    def test_auch_mit_eingeschaltetem_schalter_bleibt_der_code_gesperrt(self):
        self.assertEqual(gas.freigabegrund(), gas.MSG_TECHNISCH_GESPERRT)
        with self.assertRaises(gas.GuthabenAuszahlungGesperrt) as ctx:
            gas.pruefe_freigabe()
        self.assertEqual(ctx.exception.fehlercode, 'schalter_aus')

    @override_settings(MIET_GUTHABEN_AUSZAHLUNG_AKTIV=False)
    def test_schalter_aus_hat_vorrang(self):
        self.assertEqual(gas.freigabegrund(), gas.MSG_SCHALTER_AUS)

    def test_settings_defaults_sind_aus(self):
        from django.conf import settings
        self.assertFalse(settings.MIET_GUTHABEN_AUSZAHLUNG_AKTIV)
        self.assertFalse(settings.MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV)


class SchalterTest(AuszahlungsBasis):
    """T13: Schalter aus ODER Code gesperrt -> Erfassen/Stornieren 409 'schalter_aus', nichts geschrieben; Vorschau/Liste/Kandidaten bleiben offen."""

    def setUp(self):
        super().setUp()
        self.zahle('50.00', MAERZ, mv=self.frei)
        self.args = dict(bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        self.a = self.auszahlen(self.frei, '20.00', T_10_03, **self.args)
        self.vor = self.vorschau(self.frei, '10.00', T_10_03, **self.args)

    def test_schalter_aus_erfassen_und_stornieren_409(self):
        n = self.zustand()
        with override_settings(MIET_GUTHABEN_AUSZAHLUNG_AKTIV=False):
            with self.assertRaises(gas.GuthabenAuszahlungGesperrt):
                gas.erfasse_auszahlung(self.frei.personenkonto, D('10.00'), T_10_03, self.user, vorschau_hash=self.vor['vorschau_hash'], **self.args)
            with self.assertRaises(gas.GuthabenAuszahlungGesperrt):
                gas.storniere_auszahlung(self.a, self.user, 'Fehlbuchung, falscher Betrag')
            self.assertEqual(self.vorschau(self.frei, '10.00', T_10_03, **self.args)['schalter']['frei'], False)      # Vorschau bleibt offen
        self.assertEqual(self.zustand(), n)

    def test_code_konstante_gesperrt_erfassen_und_stornieren_409(self):
        n = self.zustand()
        with mock.patch.object(gas, '_GUTHABEN_AUSZAHLUNG_FREIGEGEBEN', False):
            with self.assertRaises(gas.GuthabenAuszahlungGesperrt) as ctx:
                gas.erfasse_auszahlung(self.frei.personenkonto, D('10.00'), T_10_03, self.user, vorschau_hash=self.vor['vorschau_hash'], **self.args)
            self.assertEqual(ctx.exception.fehlercode, 'schalter_aus')
            with self.assertRaises(gas.GuthabenAuszahlungGesperrt):
                gas.storniere_auszahlung(self.a, self.user, 'Fehlbuchung, falscher Betrag')
            schalter = self.vorschau(self.frei, '10.00', T_10_03, **self.args)['schalter']
            self.assertEqual((schalter['aktiv'], schalter['freigegeben'], schalter['frei']), (True, False, False))
        self.assertEqual(self.zustand(), n)

    def test_vorschau_zeigt_den_schalterstand_im_freigegebenen_zustand(self):
        self.assertEqual((self.vor['schalter']['frei'], self.vor['schalter']['grund']), (True, None))


class RestTest(AuszahlungsBasis):

    def setUp(self):
        super().setUp()
        self.zahle('850.00', MAERZ, mv=self.frei, kontoumsatz=self.kontoumsatz('850.00', MAERZ), quelle='ebanking')
        self.pk_id = str(self.frei.personenkonto.pk)
        self.ku = self.ausgang('50.00', T_10_03)

    def body(self, **kw):
        daten = {'personenkonto': self.pk_id, 'kontoumsatz': str(self.ku.pk)}
        daten.update(kw)
        return daten

    def vorschau_rest(self, **kw):
        return self.client.post(f'{URL}vorschau/', self.body(**kw), format='json')

    def anlegen_rest(self, **kw):
        daten = self.body(**kw)
        if 'vorschau_hash' not in daten:
            daten['vorschau_hash'] = self.vorschau_rest(**{k: v for k, v in kw.items() if k not in ('idempotenz_schluessel',)}).json()['vorschau_hash']
        return self.client.post(URL, daten, format='json')

    def test_vorschau_200_ohne_schreiben(self):
        n = self.zustand()
        r = self.vorschau_rest()
        self.assertEqual(r.status_code, 200, r.content)
        j = r.json()
        self.assertEqual((j['ausfuehrbar'], j['hindernisse'], j['auszahlbar_gesamt']), (True, [], '850.00'))                         # Guthaben der Quelle 850 (keine offene SS); der Betrag kommt vom Ausgang 50
        self.assertEqual([(t['betrag']) for t in j['teile']], ['50.00'])
        self.assertTrue(j['vorschau_hash'])
        self.assertEqual(self.zustand(), n)

    def test_anlegen_201_dann_detail_liste_und_buchung(self):
        r = self.anlegen_rest()
        self.assertEqual(r.status_code, 201, r.content)
        j = r.json()
        self.assertEqual((j['betrag'], j['status'], j['kontoumsatz_id'], j['empfaenger_iban']), ('50.00', 'aktiv', str(self.ku.pk), self.frei.mieter.ibans[0]))
        self.assertEqual([t['betrag'] for t in j['teile']], ['50.00'])
        self.assertTrue(Buchung.objects.filter(pk=j['buchung_id'], buchungsart__nr='019').exists())
        self.assertEqual(self.client.get(f'{URL}{j["id"]}/').json()['id'], j['id'])
        liste = self.client.get(f'{URL}?personenkonto={self.pk_id}').json()
        self.assertEqual([x['id'] for x in liste['auszahlungen']], [j['id']])
        self.assertTrue(liste['schalter']['frei'])
        liste_objekt = self.client.get(f'{URL}?objekt={self.objekt.pk}').json()
        self.assertEqual(len(liste_objekt['auszahlungen']), 1)

    def test_anlegen_ohne_hash_400_vorschau_hash_fehlt(self):
        r = self.client.post(URL, self.body(), format='json')
        self.assertEqual((r.status_code, r.json()['fehlercode']), (400, 'vorschau_hash_fehlt'))
        self.assertEqual(MietGuthabenAuszahlung.objects.count(), 0)

    def test_anlegen_mit_falschem_hash_409_veraltet(self):
        r = self.client.post(URL, self.body(vorschau_hash='0' * 64), format='json')
        self.assertEqual((r.status_code, r.json()['fehlercode']), (409, 'veraltet'))
        self.assertEqual(MietGuthabenAuszahlung.objects.count(), 0)

    def test_wiederholung_mit_gleichem_schluessel_200_dieselbe_auszahlung(self):
        schluessel = str(uuid.uuid4())
        r1 = self.anlegen_rest(idempotenz_schluessel=schluessel)
        self.assertEqual(r1.status_code, 201, r1.content)
        r2 = self.client.post(URL, self.body(vorschau_hash='egal', idempotenz_schluessel=schluessel), format='json')
        self.assertEqual((r2.status_code, r2.json()['id']), (200, r1.json()['id']))
        self.assertEqual(MietGuthabenAuszahlung.objects.count(), 1)

    def test_hindernis_400_mit_liste_und_fehlercode(self):
        r = self.client.post(URL, self.body(betrag='900.00', datum='2027-03-10', kontoumsatz=None, bank_sachkonto=str(self.bank_konto.pk),
                                            ohne_kontoumsatz_grund='Quittung liegt vor', vorschau_hash='x'), format='json')
        self.assertEqual(r.status_code, 400, r.content)
        j = r.json()
        self.assertEqual(j['fehlercode'], 'betrag_ueber_guthaben')
        self.assertEqual([h['code'] for h in j['hindernisse']], ['betrag_ueber_guthaben'])

    def test_kontoumsatz_bereits_verbucht_409(self):
        self.anlegen_rest()
        r = self.client.post(URL, self.body(vorschau_hash='x'), format='json')
        self.assertEqual((r.status_code, r.json()['fehlercode']), (409, 'ku_verbucht'))

    def test_stornieren_200_und_zweites_mal_409(self):
        j = self.anlegen_rest().json()
        r = self.client.post(f'{URL}{j["id"]}/stornieren/', {'grund': 'Fehlbuchung, falscher Betrag'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()['status'], bool(r.json()['storno_buchung_id'])), ('storniert', True))
        r2 = self.client.post(f'{URL}{j["id"]}/stornieren/', {'grund': 'Fehlbuchung, falscher Betrag'}, format='json')
        self.assertEqual((r2.status_code, r2.json()['fehlercode']), (409, 'bereits_storniert'))

    def test_stornieren_ohne_grund_400(self):
        j = self.anlegen_rest().json()
        r = self.client.post(f'{URL}{j["id"]}/stornieren/', {}, format='json')
        self.assertEqual((r.status_code, r.json()['fehlercode']), (400, 'grund_fehlt'))

    def test_unbekannte_id_404_und_kaputte_id_400(self):
        self.assertEqual(self.client.get(f'{URL}{uuid.uuid4()}/').status_code, 404)
        self.assertEqual(self.client.post(f'{URL}{uuid.uuid4()}/stornieren/', {'grund': 'Fehlbuchung, falscher Betrag'}, format='json').status_code, 404)
        self.assertEqual(self.client.get(f'{URL}kein-uuid/').status_code, 400)

    def test_schalter_aus_409_schalter_aus_aber_vorschau_und_liste_offen(self):
        with override_settings(MIET_GUTHABEN_AUSZAHLUNG_AKTIV=False):
            r = self.client.post(URL, self.body(vorschau_hash='x'), format='json')
            self.assertEqual((r.status_code, r.json()['fehlercode']), (409, 'schalter_aus'))
            self.assertEqual(self.vorschau_rest().status_code, 200)
            self.assertEqual(self.client.get(URL).status_code, 200)
            self.assertFalse(self.client.get(URL).json()['schalter']['frei'])

    def test_ohne_anmeldung_401_oder_403(self):
        from rest_framework.test import APIClient
        for r in (APIClient().get(URL), APIClient().post(f'{URL}vorschau/', {}, format='json')):
            self.assertIn(r.status_code, (401, 403))

    def test_kandidaten_liefert_mieterkonto_mit_iban_treffer(self):
        r = self.client.get(f'{URL}kandidaten/?kontoumsatz={self.ku.pk}')
        self.assertEqual(r.status_code, 200, r.content)
        j = r.json()
        self.assertEqual([k['personenkonto_id'] for k in j['kandidaten']], [self.pk_id])

    def test_kandidaten_ohne_iban_treffer_leer(self):
        fremd = self.ausgang('50.00', T_10_03, iban=FREMD)
        j = self.client.get(f'{URL}kandidaten/?kontoumsatz={fremd.pk}').json()
        self.assertEqual(j['kandidaten'], [])

    def test_kandidaten_ohne_kontoumsatz_400(self):
        self.assertEqual(self.client.get(f'{URL}kandidaten/').status_code, 400)
