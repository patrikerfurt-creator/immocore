"""
Stufe 5c-4c: REST des Vorsteuer-Jahresausgleichs (``/api/v1/vorsteuer-ausgleiche/``) — duenner Layer ueber den Service.

Zahlenbasis wie ``test_vorsteuer_ausgleich_verbuchen`` (Jahr 2027, vorlaeufig 40 %, endgueltig 45 %, Rechnung A: +9,50 auf 1576/50100).
"""
import uuid
from datetime import date

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, VorsteuerAusgleich, VorsteuerAusgleichPosition
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import (
    storniere_voranmeldung, verbuche_voranmeldung, vorschau as va_vorschau,
)
from apps.buchhaltung.tests.miet_basis import D, lege_objekt
from apps.buchhaltung.tests.vorsteuer_ausgleich_buchen_hilfen import BuchenBasis
from apps.buchhaltung.tests.vorsteuer_ausgleich_hilfen import FRIST_2028, HEUTE_2029, SKONTO_2PCT, Z_2028

URL = '/api/v1/vorsteuer-ausgleiche/'
Q4 = (date(2027, 10, 1), date(2027, 12, 31))
GRUND = 'Endquote war falsch'


class _Api(BuchenBasis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def q(self, **kw):
        daten = {'objekt': str(self.objekt.pk), 'jahr': 2027}
        daten.update(kw)
        return {k: v for k, v in daten.items() if v is not None}

    def vorschau(self, **kw):
        return self.client.get(URL + 'vorschau/', self.q(**kw))

    def verbuchen(self, hash_=None, **kw):
        body = self.q(**kw)
        if hash_ is None and 'vorschau_hash' not in body:
            hash_ = self.vorschau(**{k: v for k, v in kw.items() if k != 'vorschau_hash'}).json().get('vorschau_hash')
        if hash_ is not None:
            body['vorschau_hash'] = hash_
        return self.client.post(URL + 'verbuchen/', body, format='json')

    def stornieren(self, pk, **kw):
        return self.client.post(URL + f'{pk}/stornieren/', kw if kw else {'grund': GRUND}, format='json')

    def normalfall(self, quote='45.00', **kw):
        r = self.anteilig(**kw)
        self.endgueltig(quote)
        return r


class VorschauApiTest(_Api):

    def test_vorschau_200_mit_hash_buendel_positionen(self):
        self.normalfall()
        resp = self.vorschau()
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['verbuchbar'], d['hindernisse'], d['jahr'], d['objekt_id']), (True, [], 2027, str(self.objekt.pk)))
        self.assertEqual(d['vorschau_hash'], self.ausgleich_vorschau().vorschau_hash)
        self.assertEqual((d['endquote'], d['summe_vst_gebucht'], d['summe_vst_soll'], d['summe_differenz']),
                         ('45.00', '76.00', '85.50', '9.50'))
        self.assertEqual([(b['kontonummer'], b['ust_satz'], b['richtung'], b['betrag']) for b in d['buendel']],
                         [('50100', '19.00', 'soll_1576', '9.50')])
        self.assertEqual(len(d['positionen']), 1)
        self.assertEqual(d['positionen'][0]['differenz'], '9.50')
        self.assertIn('hinweise', d)
        self.assertEqual(self.zaehler()[0:2], (0, 0))

    def test_hindernisse_als_liste_mit_status_200(self):
        self.anteilig()                                       # kein endgueltiger Schluessel
        resp = self.vorschau()
        self.assertEqual(resp.status_code, 200)
        d = resp.json()
        self.assertFalse(d['verbuchbar'])
        self.assertIsInstance(d['hindernisse'], list)
        self.assertTrue(any('endgültig' in t for t in d['hindernisse']), d['hindernisse'])

    def test_vorschau_zeigt_bereits_verbuchten_ausgleich_als_hindernis(self):
        self.normalfall()
        self.ausgleich_verbuchen()
        d = self.vorschau().json()
        self.assertFalse(d['verbuchbar'])
        self.assertTrue(any('bereits ein Jahresausgleich' in t for t in d['hindernisse']), d['hindernisse'])

    def test_weg_und_ohne_ust_400(self):
        weg = lege_objekt('990402', typ='WEG', pflichtig=False)
        ohne = lege_objekt('990403', pflichtig=False)
        for objekt in (weg, ohne):
            resp = self.vorschau(objekt=str(objekt.pk))
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn('nur bei Mietobjekten (Zinshaus/SEV) mit Umsatzsteuerpflicht', resp.json()['error'])

    def test_ungueltige_parameter_400(self):
        faelle = {
            'objekt_fehlt': (dict(objekt=None), 'objekt erforderlich'),
            'objekt_ungueltig': (dict(objekt='abc'), 'ungültige ID'),
            'objekt_unbekannt': (dict(objekt=str(uuid.uuid4())), 'Objekt nicht gefunden'),
            'jahr_fehlt': (dict(jahr=None), 'jahr erforderlich'),
            'jahr_kein_int': (dict(jahr='abc'), 'ungültiges Jahr'),
            'jahr_unplausibel': (dict(jahr=1999), 'zwischen 2000 und 2100'),
        }
        for name, (kw, text) in faelle.items():
            with self.subTest(name):
                resp = self.vorschau(**kw)
                self.assertEqual(resp.status_code, 400, (name, resp.content))
                self.assertIn(text, resp.json()['error'])

    def test_flag_aus_aendert_nichts(self):
        self.normalfall()
        with override_settings(VORSTEUER_ANTEILIG_AKTIV=False):
            self.assertTrue(self.vorschau().json()['verbuchbar'])
            resp = self.verbuchen()
            self.assertEqual(resp.status_code, 201, resp.content)
            self.assertEqual(self.client.get(URL).status_code, 200)


class VerbuchenApiTest(_Api):

    def test_verbuchen_201_mit_detail_und_buchungen(self):
        r = self.normalfall()
        resp = self.verbuchen()
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['status'], d['jahr'], d['objekt_id'], d['quote_endgueltig'], d['summe_differenz']),
                         ('verbucht', 2027, str(self.objekt.pk), '45.00', '9.50'))
        self.assertEqual(d['erstellt_von_name'], self.user.get_full_name() or self.user.get_username())
        self.assertEqual(len(d['buchungen']), 1)
        b = d['buchungen'][0]
        self.assertEqual((b['soll_konto'], b['haben_konto'], b['betrag'], b['buchungsdatum'], b['status'], b['ist_storno']),
                         ('1576', '50100', '9.50', '2027-12-31', 'festgeschrieben', False))
        self.assertTrue(b['belegnr'].startswith('VSTA-2027-'))
        self.assertEqual(d['belegnr'] + '-01', b['belegnr'])
        self.assertEqual([(p['rechnung_id'], p['rechnungsnummer'], p['bewegung'], p['differenz']) for p in d['positionen']],
                         [(str(r.pk), r.rechnungsnummer, 'freigabe', '9.50')])
        self.assertEqual(d['ergebnis']['vorschau_hash'], d['vorschau_hash'])
        a = VorsteuerAusgleich.objects.get()
        self.assertEqual(Buchung.objects.filter(vorsteuer_ausgleich=a).count(), 1)
        self.assertEqual(d['id'], str(a.pk))

    def test_hash_veraltet_409(self):
        self.normalfall()
        vorher = self.zaehler()
        resp = self.verbuchen(hash_='0' * 64)
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertIn('veraltet', resp.json()['error'])
        self.assertEqual(self.zaehler(), vorher)

    def test_neue_zahlung_nach_vorschau_409(self):
        r = self.normalfall(skonto=SKONTO_2PCT)
        hash_ = self.vorschau().json()['vorschau_hash']
        self.bezahlen(r)
        resp = self.verbuchen(hash_=hash_)
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(VorsteuerAusgleich.objects.count(), 0)

    def test_zweites_verbuchen_409(self):
        self.normalfall()
        hash_ = self.vorschau().json()['vorschau_hash']
        self.assertEqual(self.verbuchen(hash_=hash_).status_code, 201)
        vorher = self.zaehler()
        resp = self.verbuchen(hash_=hash_)
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertIn('bereits ein Jahresausgleich', resp.json()['error'])
        self.assertEqual(self.zaehler(), vorher)

    def test_hindernis_400_mit_klartext(self):
        self.anteilig()                                       # kein endgueltiger Schluessel
        hash_ = self.vorschau().json()['vorschau_hash']
        resp = self.verbuchen(hash_=hash_)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('endgültig', resp.json()['error'])
        self.assertEqual(VorsteuerAusgleich.objects.count(), 0)

    def test_E5_voranmeldung_400_mit_weg_text(self):
        self.normalfall()
        verbuche_voranmeldung(self.objekt, *Q4, va_vorschau(self.objekt, *Q4).vorschau_hash, self.user)
        hash_ = self.vorschau().json()['vorschau_hash']
        resp = self.verbuchen(hash_=hash_)
        self.assertEqual(resp.status_code, 400, resp.content)
        text = resp.json()['error']
        self.assertIn('Voranmeldung stornieren → Ausgleich verbuchen', text)
        self.assertIn('01.10.2027–31.12.2027', text)
        self.assertEqual(VorsteuerAusgleich.objects.count(), 0)

    def test_pflichtparameter_400(self):
        self.normalfall()
        faelle = {
            'hash_fehlt': (dict(vorschau_hash=None), 'vorschau_hash erforderlich'),
            'hash_leer': (dict(vorschau_hash='  '), 'vorschau_hash erforderlich'),
            'hash_kein_text': (dict(vorschau_hash=5), 'vorschau_hash erforderlich'),
            'jahr_fehlt': (dict(jahr=None, vorschau_hash='x'), 'jahr erforderlich'),
            'jahr_kein_int': (dict(jahr='abc', vorschau_hash='x'), 'ungültiges Jahr'),
            'objekt_fehlt': (dict(objekt=None, vorschau_hash='x'), 'objekt erforderlich'),
            'objekt_ungueltig': (dict(objekt='abc', vorschau_hash='x'), 'ungültige ID'),
            'objekt_unbekannt': (dict(objekt=str(uuid.uuid4()), vorschau_hash='x'), 'Objekt nicht gefunden'),
        }
        for name, (kw, text) in faelle.items():
            with self.subTest(name):
                body = self.q(**{k: v for k, v in kw.items() if k != 'vorschau_hash'})
                if kw.get('vorschau_hash') is not None:
                    body['vorschau_hash'] = kw['vorschau_hash']
                resp = self.client.post(URL + 'verbuchen/', body, format='json')
                self.assertEqual(resp.status_code, 400, (name, resp.content))
                self.assertIn(text, resp.json()['error'])
        self.assertEqual(VorsteuerAusgleich.objects.count(), 0)

    def test_weg_und_ohne_ust_400(self):
        weg = lege_objekt('990402', typ='WEG', pflichtig=False)
        ohne = lege_objekt('990403', pflichtig=False)
        for objekt in (weg, ohne):
            resp = self.client.post(URL + 'verbuchen/', {'objekt': str(objekt.pk), 'jahr': 2027, 'vorschau_hash': 'x'}, format='json')
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn('nur bei Mietobjekten (Zinshaus/SEV) mit Umsatzsteuerpflicht', resp.json()['error'])

    def test_nullausgleich_201_ohne_buchung(self):
        self.normalfall(quote='40.00')
        resp = self.verbuchen()
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['summe_differenz'], d['buchungen'], len(d['positionen'])), ('0.00', [], 1))


class ListeDetailApiTest(_Api):

    def zwei_jahre(self):
        """Ausgleich 2027 (storniert, danach neu verbucht) plus Ausgleich 2028 des Objekts."""
        self.wj2028()
        self.anteilig()
        self.endgueltig('45.00')
        a1 = self.ausgleich_verbuchen(2027)
        self.ausgleich_stornieren(a1)
        a2 = self.ausgleich_verbuchen(2027)
        self.schluessel_feststellen('40.00', jahr=2028)
        self.anteilig(datum=date(2028, 3, 10))
        self.heute(HEUTE_2029)
        self.endgueltig('50.00', 2028)
        a3 = self.ausgleich_verbuchen(2028)
        return a1, a2, a3

    def test_liste_sortierung_und_inhalt(self):
        a1, a2, a3 = self.zwei_jahre()
        resp = self.client.get(URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual([x['id'] for x in d], [str(a3.pk), str(a2.pk), str(a1.pk)])         # Jahr absteigend, dann erstellt absteigend
        self.assertEqual([(x['jahr'], x['status']) for x in d], [(2028, 'verbucht'), (2027, 'verbucht'), (2027, 'storniert')])
        self.assertEqual((d[2]['storno_grund'], d[1]['ersetzt_id'], d[2]['ersetzt_id']), ('Endquote korrigiert', str(a1.pk), None))
        self.assertEqual((d[0]['anzahl_positionen'], d[0]['quote_endgueltig'], d[0]['objekt_bezeichnung']),
                         (1, '50.00', self.objekt.bezeichnung))
        self.assertNotIn('positionen', d[0])
        self.assertNotIn('buchungen', d[0])

    def test_filter_objekt_jahr_status(self):
        a1, a2, a3 = self.zwei_jahre()
        andere = lege_objekt('990404')

        def ids(**kw):
            resp = self.client.get(URL, kw)
            self.assertEqual(resp.status_code, 200, resp.content)
            return [x['id'] for x in resp.json()]

        self.assertEqual(ids(objekt=str(self.objekt.pk)), [str(a3.pk), str(a2.pk), str(a1.pk)])
        self.assertEqual(ids(objekt=str(andere.pk)), [])
        self.assertEqual(ids(jahr=2027), [str(a2.pk), str(a1.pk)])
        self.assertEqual(ids(jahr='2028'), [str(a3.pk)])
        self.assertEqual(ids(status='storniert'), [str(a1.pk)])
        self.assertEqual(ids(status='verbucht', jahr=2027), [str(a2.pk)])
        self.assertEqual(ids(status='verbucht', jahr=2028, objekt=str(self.objekt.pk)), [str(a3.pk)])

    def test_filter_ungueltig_400(self):
        for kw, text in ((dict(objekt='abc'), 'ungültige ID'), (dict(jahr='x'), 'ungültiges Jahr'),
                         (dict(status='aktiv'), 'status muss')):
            with self.subTest(kw):
                resp = self.client.get(URL, kw)
                self.assertEqual(resp.status_code, 400, resp.content)
                self.assertIn(text, resp.json()['error'])

    def test_detail_mit_positionen_und_buchungen(self):
        self.anteilig()
        self.anteilig(splits=[(self.k50200, '321.00', '7.00', '21.00')], kz='nicht')
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        resp = self.client.get(URL + f'{a.pk}/')
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual(len(d['positionen']), 2)
        self.assertEqual({p['kontonummer'] for p in d['positionen']}, {'50100', '50200'})
        p = d['positionen'][0]
        for feld in ('rechnung_id', 'rechnungsnummer', 'split_id', 'position_index', 'bewegung', 'quote_jahr', 'ust_satz', 'basis_ust',
                     'quote_snapshot', 'quote_endgueltig', 'vst_gebucht', 'vst_soll', 'differenz'):
            self.assertIn(feld, p)
        self.assertEqual(len(d['buchungen']), 2)
        self.assertEqual(sorted(b['belegnr'] for b in d['buchungen']), [a.belegnr + '-01'] * 2)             # laufende Nummer = Version je (Objekt, Jahr), nicht je Buendel
        self.assertEqual(sum((D(b['betrag']) for b in d['buchungen']), D('0')), sum((D(p['differenz']) for p in d['positionen']), D('0')))
        self.assertEqual(d['ergebnis']['verbuchbar'], True)
        self.assertEqual(len(d['ergebnis']['positionen']), 2)
        self.assertEqual(d['anzahl_positionen'], 2)

    def test_detail_nach_storno_zeigt_gegenbuchungen_und_storno_felder(self):
        self.normalfall()
        a = self.ausgleich_verbuchen()
        self.ausgleich_stornieren(a, GRUND)
        d = self.client.get(URL + f'{a.pk}/').json()
        self.assertEqual((d['status'], d['storno_grund'], d['storniert_von_name'] is not None, d['storniert_am'] is not None),
                         ('storniert', GRUND, True, True))
        self.assertEqual(len(d['positionen']), 1)
        orig, gegen = d['buchungen']
        self.assertEqual((orig['ist_storno'], orig['status'], gegen['ist_storno'], gegen['status']),
                         (False, 'storniert', True, 'festgeschrieben'))
        self.assertEqual((gegen['soll_konto'], gegen['haben_konto'], gegen['betrag'], gegen['storno_von_id']),
                         (orig['haben_konto'], orig['soll_konto'], orig['betrag'], orig['id']))

    def test_detail_404_und_ungueltige_id(self):
        resp = self.client.get(URL + f'{uuid.uuid4()}/')
        self.assertEqual(resp.status_code, 404)
        self.assertIn('nicht gefunden', resp.json()['error'])
        self.assertEqual(self.client.get(URL + 'abc/').status_code, 400)

    def test_lesen_aendert_nichts(self):
        self.normalfall()
        a = self.ausgleich_verbuchen()
        vorher = self.zaehler()
        self.client.get(URL)
        self.client.get(URL + f'{a.pk}/')
        self.client.get(URL + 'vorschau/', self.q())
        self.assertEqual(self.zaehler(), vorher)

    def test_buchungs_api_serializer_vorsteuer_ausgleich_bleibt_read_only(self):
        from apps.buchhaltung.serializers import BuchungSerializer
        self.assertIn('vorsteuer_ausgleich', BuchungSerializer.Meta.read_only_fields)


class StornierenApiTest(_Api):

    def verbucht(self):
        self.normalfall()
        return self.ausgleich_verbuchen()

    def test_stornieren_200_mit_detail(self):
        a = self.verbucht()
        resp = self.stornieren(a.pk, grund='  ' + GRUND + '  ')
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['id'], d['status'], d['storno_grund']), (str(a.pk), 'storniert', GRUND))
        self.assertEqual(len(d['buchungen']), 2)
        self.assertEqual(len(d['positionen']), 1)
        self.assertEqual(VorsteuerAusgleich.objects.get(pk=a.pk).status, 'storniert')
        self.assertEqual(self.soll_saldo('1576'), D('76.00'))

    def test_ohne_grund_400(self):
        a = self.verbucht()
        vorher = self.zaehler()
        for body in ({}, {'grund': ''}, {'grund': '   '}, {'grund': 5}):
            with self.subTest(body):
                resp = self.client.post(URL + f'{a.pk}/stornieren/', body, format='json')
                self.assertEqual(resp.status_code, 400, resp.content)
                self.assertIn('Begründung', resp.json()['error'])
        self.assertEqual(self.zaehler(), vorher)

    def test_doppelt_409(self):
        a = self.verbucht()
        self.assertEqual(self.stornieren(a.pk).status_code, 200)
        vorher = self.zaehler()
        resp = self.stornieren(a.pk)
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertIn('bereits storniert', resp.json()['error'])
        self.assertEqual(self.zaehler(), vorher)

    def test_unbekannt_404_und_ungueltige_id_400(self):
        self.assertEqual(self.stornieren(uuid.uuid4()).status_code, 404)
        self.assertEqual(self.client.post(URL + 'abc/stornieren/', {'grund': GRUND}, format='json').status_code, 400)

    def test_E5_voranmeldung_400_mit_weg_text(self):
        a = self.verbucht()
        va = verbuche_voranmeldung(self.objekt, *Q4, va_vorschau(self.objekt, *Q4).vorschau_hash, self.user)
        vorher = self.zaehler()
        resp = self.stornieren(a.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Voranmeldung stornieren → Ausgleich stornieren', resp.json()['error'])
        self.assertEqual(self.zaehler(), vorher)
        storniere_voranmeldung(va, self.user, 'Berichtigung')                    # Weg frei
        self.assertEqual(self.stornieren(a.pk).status_code, 200)

    def test_geschlossenes_wirtschaftsjahr_400(self):
        from apps.objekte.models import Wirtschaftsjahr
        a = self.verbucht()
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')
        resp = self.stornieren(a.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Wirtschaftsjahr 2027 ist abgeschlossen', resp.json()['error'])
        self.assertEqual(VorsteuerAusgleich.objects.get(pk=a.pk).status, 'verbucht')

    def test_folgejahr_sperre_400_und_danach_frei(self):
        self.wj2028()
        r = self.anteilig(skonto=SKONTO_2PCT, skonto_frist=FRIST_2028)
        self.endgueltig('45.00')
        a27 = self.ausgleich_verbuchen(2027)
        self.bezahlen(r, Z_2028)
        self.heute(HEUTE_2029)
        self.endgueltig('45.00', 2028)
        a28 = self.ausgleich_verbuchen(2028)
        vorher = self.zaehler()
        resp = self.stornieren(a27.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Zuerst den Jahresausgleich 2028 stornieren', resp.json()['error'])
        self.assertEqual(self.zaehler(), vorher)
        self.assertEqual(self.stornieren(a28.pk).status_code, 200)
        self.assertEqual(self.stornieren(a27.pk).status_code, 200)

    def test_neuverbuchung_nach_storno_mit_ersetzt(self):
        a = self.verbucht()
        self.assertEqual(self.stornieren(a.pk).status_code, 200)
        resp = self.verbuchen()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()['ersetzt_id'], str(a.pk))


class MethodenUndZugriffApiTest(_Api):

    def test_nicht_erlaubte_methoden_405(self):
        self.normalfall()
        a = self.ausgleich_verbuchen()
        vorher = self.zaehler()
        detail = URL + f'{a.pk}/'
        self.assertEqual(self.client.post(URL, self.q(), format='json').status_code, 405)
        self.assertEqual(self.client.put(URL, self.q(), format='json').status_code, 405)
        self.assertEqual(self.client.delete(URL).status_code, 405)
        self.assertEqual(self.client.put(detail, {'status': 'storniert'}, format='json').status_code, 405)
        self.assertEqual(self.client.patch(detail, {'status': 'storniert'}, format='json').status_code, 405)
        self.assertEqual(self.client.delete(detail).status_code, 405)
        self.assertEqual(self.client.post(detail, {}, format='json').status_code, 405)
        self.assertEqual(self.client.get(URL + 'verbuchen/').status_code, 405)
        self.assertEqual(self.client.post(URL + 'vorschau/', {}, format='json').status_code, 405)
        self.assertEqual(self.client.get(detail + 'stornieren/').status_code, 405)
        self.assertEqual(self.zaehler(), vorher)
        self.assertEqual(VorsteuerAusgleich.objects.get(pk=a.pk).status, 'verbucht')

    def test_nicht_angemeldet(self):
        self.normalfall()
        a = self.ausgleich_verbuchen()
        client = APIClient()
        vorher = self.zaehler()
        for antwort in (
            client.get(URL), client.get(URL + f'{a.pk}/'), client.get(URL + 'vorschau/', self.q()),
            client.post(URL + 'verbuchen/', self.q(vorschau_hash='x'), format='json'),
            client.post(URL + f'{a.pk}/stornieren/', {'grund': GRUND}, format='json'),
        ):
            self.assertIn(antwort.status_code, (401, 403))
        self.assertEqual(self.zaehler(), vorher)

    def test_flag_aus_aendert_nichts_am_endpunkt(self):
        self.normalfall()
        a = self.ausgleich_verbuchen()
        with override_settings(VORSTEUER_ANTEILIG_AKTIV=False):
            self.assertEqual(self.client.get(URL).status_code, 200)
            self.assertEqual(self.client.get(URL + f'{a.pk}/').status_code, 200)
            self.assertEqual(self.vorschau().status_code, 200)
            self.assertEqual(self.stornieren(a.pk).status_code, 200)

    def test_kein_objekt_scoping_wie_bei_den_nachbarn(self):
        """Dokumentiert die bekannte Luecke: jeder angemeldete Nutzer sieht Ausgleiche aller Objekte (wie UStVA/Schluessel)."""
        self.normalfall()
        a = self.ausgleich_verbuchen()
        fremd = get_user_model().objects.create_user(username='fremd-api', password='x')
        client = APIClient()
        client.force_authenticate(fremd)
        self.assertEqual([x['id'] for x in client.get(URL).json()], [str(a.pk)])
