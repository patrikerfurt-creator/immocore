"""Stufe 5a-2a: REST der USt-Voranmeldung — Vorschau, Verbuchen, Liste, Storno, Berichtigung.

Routen (Praefix /api/v1/):
  GET  ust-voranmeldungen/                    Liste (Query objekt, status)
  GET  ust-voranmeldungen/<id>/
  GET  ust-voranmeldungen/vorschau/?objekt=&von=&bis=
  POST ust-voranmeldungen/                    {objekt, von, bis, vorschau_hash, berichtigung?}  -> 201 | 400 | 409
  POST ust-voranmeldungen/<id>/stornieren/    {grund}                                           -> 200 | 400 | 409
  POST ust-voranmeldungen/<id>/berichtigen/   {grund, vorschau_hash}                            -> 201 | 400 | 409
"""
import uuid
from datetime import date

from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, UStVoranmeldung
from apps.buchhaltung.tests.miet_basis import D, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import FEB
from apps.buchhaltung.tests.ust_va_hilfen import VaBasis

URL = '/api/v1/ust-voranmeldungen/'


class _Api(VaBasis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def vorschau_api(self, von='2027-02-01', bis='2027-02-28', objekt=None):
        return self.client.get(f'{URL}vorschau/', {'objekt': str((objekt or self.objekt).id), 'von': von, 'bis': bis})

    def hash_api(self, von='2027-02-01', bis='2027-02-28'):
        return self.vorschau_api(von, bis).json()['vorschau_hash']

    def post(self, hash_=None, von='2027-02-01', bis='2027-02-28', objekt=None, **extra):
        body = {'objekt': str((objekt or self.objekt).id), 'von': von, 'bis': bis,
                'vorschau_hash': hash_ if hash_ is not None else self.hash_api(von, bis)}
        body.update(extra)
        return self.client.post(URL, body, format='json')


class VorschauApiTest(_Api):

    def test_vorschau_json(self):
        self.sollstellung(FEB)
        resp = self.vorschau_api()
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['ust_betrag'], d['vorsteuer_betrag'], d['zahllast'], d['verbuchbar']), ('228.00', '0.00', '228.00', True))
        self.assertEqual(d['hindernisse'], [])
        self.assertEqual(len(d['vorschau_hash']), 64)
        self.assertEqual(d['auswertung']['zeitraum_art'], 'monat')
        kz81 = [z for z in d['auswertung']['zeilen'] if z['kz'] == '81'][0]
        self.assertEqual(kz81['steuer'], '228.00')

    def test_vorschau_schreibt_nichts(self):
        self.sollstellung(FEB)
        n = (Buchung.objects.count(), UStVoranmeldung.objects.count())
        self.vorschau_api()
        self.assertEqual((Buchung.objects.count(), UStVoranmeldung.objects.count()), n)

    def test_vorschau_hindernis_zeitraum_nicht_abgelaufen(self):
        d = self.vorschau_api('2027-12-01', '2027-12-31').json()
        self.assertFalse(d['verbuchbar'])
        self.assertTrue(any('noch nicht abgelaufen' in h for h in d['hindernisse']))

    def test_vorschau_fehler_400(self):
        weg = lege_objekt('990402', typ='WEG', pflichtig=False)
        self.assertEqual(self.vorschau_api(objekt=weg).status_code, 400)
        self.assertEqual(self.vorschau_api('2027-02-02', '2027-02-28').status_code, 400)
        self.assertEqual(self.vorschau_api('kein-datum', '2027-02-28').status_code, 400)
        self.assertEqual(self.client.get(f'{URL}vorschau/', {'von': '2027-02-01', 'bis': '2027-02-28'}).status_code, 400)
        zwei = self.client.get(f'{URL}vorschau/', [('objekt', str(self.objekt.id)), ('objekt', str(lege_objekt('990403').id)),
                                                   ('von', '2027-02-01'), ('bis', '2027-02-28')])
        self.assertEqual(zwei.status_code, 400)

    def test_auswertung_endpunkte_unveraendert_erreichbar(self):
        resp = self.client.get(f'{URL}auswertung/', {'objekt': str(self.objekt.id), 'von': '2027-02-01', 'bis': '2027-02-28'})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_authentifizierung_erforderlich(self):
        anonym = APIClient()
        self.assertEqual(anonym.get(f'{URL}vorschau/').status_code, 401)
        self.assertEqual(anonym.post(URL, {}, format='json').status_code, 401)
        self.assertEqual(anonym.get(URL).status_code, 401)


class VerbuchenApiTest(_Api):

    def test_verbuchen_201_und_serializer(self):
        self.sollstellung(FEB)
        resp = self.post()
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['status'], d['zeitraum_art'], d['zeitraum_von'], d['zeitraum_bis']), ('verbucht', 'monat', '2027-02-01', '2027-02-28'))
        self.assertEqual((d['ust_betrag'], d['vorsteuer_betrag'], d['zahllast'], d['offener_betrag']),
                         ('228.00', '0.00', '228.00', '228.00'))
        self.assertEqual((d['berichtigung'], d['ersetzt_id'], d['versteuerung']), (False, None, 'soll'))
        self.assertEqual(d['objekt_id'], str(self.objekt.id))
        self.assertEqual(d['erstellt_von_name'], self.user.username)
        self.assertTrue(any(z['kz'] == '81' for z in d['kennzahlen']['zeilen']))
        self.assertEqual(Buchung.objects.filter(ust_voranmeldung__isnull=False).count(), 1)

    def test_zweites_verbuchen_409(self):
        self.sollstellung(FEB)
        self.assertEqual(self.post().status_code, 201)
        resp = self.post()
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertIn('bereits', resp.json()['error'])

    def test_ueberschneidung_409(self):
        self.sollstellung(FEB)
        self.assertEqual(self.post().status_code, 201)
        resp = self.post(von='2027-01-01', bis='2027-03-31')
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertIn('überschneidet', resp.json()['error'])

    def test_veralteter_hash_409(self):
        self.sollstellung(FEB)
        alt = self.hash_api()
        self.sollstellung(FEB, mv=self.neuer_vertrag())
        resp = self.post(hash_=alt)
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertIn('veraltet', resp.json()['error'])
        self.assertEqual(UStVoranmeldung.objects.count(), 0)

    def test_validierungsfehler_400(self):
        self.sollstellung(FEB)
        weg = lege_objekt('990402', typ='WEG', pflichtig=False)
        self.assertEqual(self.post(hash_='x', objekt=weg).status_code, 400)
        self.assertEqual(self.post(von='2027-12-01', bis='2027-12-31', hash_='x').status_code, 400)       # nicht abgelaufen
        self.assertEqual(self.post(von='2027-02-02', bis='2027-02-28', hash_='x').status_code, 400)
        h = self.hash_api()
        self.objekt.umsatzsteuer_pflichtig = False
        self.objekt.save(update_fields=['umsatzsteuer_pflichtig'])
        resp = self.post(hash_=h)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('nicht umsatzsteuerpflichtig', resp.json()['error'])
        self.assertEqual(UStVoranmeldung.objects.count(), 0)

    def test_wj_geschlossen_400_keine_teilbuchung(self):
        self.sollstellung(FEB)
        h = self.hash_api()
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        resp = self.post(hash_=h)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual((UStVoranmeldung.objects.count(), Buchung.objects.filter(ust_voranmeldung__isnull=False).count()), (0, 0))

    def test_eingabefehler_400(self):
        for body in (
            {}, {'objekt': str(self.objekt.id)}, {'objekt': str(self.objekt.id), 'von': '2027-02-01', 'bis': '2027-02-28'},
            {'objekt': str(self.objekt.id), 'von': '2027-02-01', 'bis': '2027-02-28', 'vorschau_hash': ''},
            {'objekt': 'x', 'von': '2027-02-01', 'bis': '2027-02-28', 'vorschau_hash': 'h'},
            {'objekt': str(uuid.uuid4()), 'von': '2027-02-01', 'bis': '2027-02-28', 'vorschau_hash': 'h'},
            {'objekt': str(self.objekt.id), 'von': '2027-02-01', 'bis': '2027-02-28', 'vorschau_hash': 'h', 'berichtigung': 'ja'},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.client.post(URL, body, format='json').status_code, 400)

    def test_berichtigung_ohne_stornierte_va_400(self):
        self.sollstellung(FEB)
        resp = self.post(berichtigung=True)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_liste_und_detail(self):
        self.sollstellung(FEB)
        va_id = self.post().json()['id']
        liste = self.client.get(URL, {'objekt': str(self.objekt.id)}).json()
        self.assertEqual([v['id'] for v in liste], [va_id])
        self.assertEqual(self.client.get(URL, {'objekt': str(self.objekt.id), 'status': 'storniert'}).json(), [])
        anderes = lege_objekt('990404')
        self.assertEqual(self.client.get(URL, {'objekt': str(anderes.id)}).json(), [])
        detail = self.client.get(f'{URL}{va_id}/')
        self.assertEqual((detail.status_code, detail.json()['id']), (200, va_id))
        self.assertEqual(self.client.get(f'{URL}{uuid.uuid4()}/').status_code, 404)
        self.assertEqual(self.client.get(f'{URL}kaputt/').status_code, 400)


class StornoBerichtigungApiTest(_Api):

    def setUp(self):
        super().setUp()
        self.sollstellung(FEB)
        self.va_id = self.post().json()['id']

    def test_stornieren_200(self):
        resp = self.client.post(f'{URL}{self.va_id}/stornieren/', {'grund': 'Zahlen falsch'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['status'], d['storno_grund'], d['offener_betrag']), ('storniert', 'Zahlen falsch', '0.00'))
        self.assertEqual(d['storniert_von_name'], self.user.username)
        self.assertEqual(Buchung.objects.filter(ust_voranmeldung_id=self.va_id).count(), 2)

    def test_stornieren_grund_pflicht_400(self):
        for body in ({}, {'grund': ''}, {'grund': '  '}):
            self.assertEqual(self.client.post(f'{URL}{self.va_id}/stornieren/', body, format='json').status_code, 400)
        self.assertEqual(UStVoranmeldung.objects.get(pk=self.va_id).status, 'verbucht')

    def test_stornieren_zweimal_409_und_unbekannt_404(self):
        self.assertEqual(self.client.post(f'{URL}{self.va_id}/stornieren/', {'grund': 'x'}, format='json').status_code, 200)
        self.assertEqual(self.client.post(f'{URL}{self.va_id}/stornieren/', {'grund': 'x'}, format='json').status_code, 409)
        self.assertEqual(self.client.post(f'{URL}{uuid.uuid4()}/stornieren/', {'grund': 'x'}, format='json').status_code, 404)

    def test_stornieren_wj_geschlossen_400(self):
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        resp = self.client.post(f'{URL}{self.va_id}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(UStVoranmeldung.objects.get(pk=self.va_id).status, 'verbucht')

    def test_weg_storno_nachbuchen_neu_verbuchen_mit_berichtigung(self):
        self.client.post(f'{URL}{self.va_id}/stornieren/', {'grund': 'x'}, format='json')
        self.sollstellung(FEB, mv=self.neuer_vertrag())                    # Nachbuchung ist nun moeglich
        resp = self.post(berichtigung=True)
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['berichtigung'], d['ersetzt_id'], d['ust_betrag']), (True, self.va_id, '456.00'))

    def test_berichtigen_201_atomar(self):
        h = self.hash_api()
        resp = self.client.post(f'{URL}{self.va_id}/berichtigen/', {'grund': 'Korrektur', 'vorschau_hash': h}, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['status'], d['berichtigung'], d['ersetzt_id']), ('verbucht', True, self.va_id))
        alt = UStVoranmeldung.objects.get(pk=self.va_id)
        self.assertEqual((alt.status, alt.storno_grund), ('storniert', 'Korrektur'))
        self.assertEqual(UStVoranmeldung.objects.filter(status='verbucht').count(), 1)

    def test_berichtigen_veralteter_hash_409_rollback(self):
        resp = self.client.post(f'{URL}{self.va_id}/berichtigen/', {'grund': 'Korrektur', 'vorschau_hash': 'alt'}, format='json')
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(UStVoranmeldung.objects.get(pk=self.va_id).status, 'verbucht')
        self.assertEqual(UStVoranmeldung.objects.count(), 1)
        self.assertEqual(Buchung.objects.filter(ust_voranmeldung_id=self.va_id).count(), 1)

    def test_berichtigen_pflichtfelder_400_und_stornierte_409(self):
        h = self.hash_api()
        self.assertEqual(self.client.post(f'{URL}{self.va_id}/berichtigen/', {'vorschau_hash': h}, format='json').status_code, 400)
        self.assertEqual(self.client.post(f'{URL}{self.va_id}/berichtigen/', {'grund': 'x'}, format='json').status_code, 400)
        self.client.post(f'{URL}{self.va_id}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(
            self.client.post(f'{URL}{self.va_id}/berichtigen/', {'grund': 'x', 'vorschau_hash': h}, format='json').status_code, 409)

    def test_auswertung_zeigt_nachmeldungs_abstimmung_nach_verbuchen(self):
        daten = self.client.get(f'{URL}auswertung/', {'objekt': str(self.objekt.id), 'von': '2027-02-01', 'bis': '2027-02-28'}).json()
        self.assertEqual({a['nummer'] for a in daten['abstimmungen']}, {1, 2, 3, 4, 5, 6, 7})
        self.assertEqual(daten['nachmeldungen'], [])
        kz81 = [z for z in daten['zeilen'] if z['kz'] == '81'][0]
        self.assertEqual(kz81['steuer'], '228.00')                          # Verrechnung zaehlt nicht mit
