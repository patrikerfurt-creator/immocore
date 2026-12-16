"""Stufe 5c-1: REST des Vorsteuer-Schluessels (``/api/v1/vorsteuer-schluessel/``)."""
import uuid
from datetime import date

from django.test import override_settings
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, VorsteuerSchluessel
from apps.buchhaltung.services import vorsteuer_schluessel_service as svc
from apps.buchhaltung.tests.miet_basis import D, lege_objekt
from apps.buchhaltung.tests.vorsteuer_schluessel_hilfen import ALT, SchluesselBasis
from apps.rechnungen.models import Rechnung

URL = '/api/v1/vorsteuer-schluessel/'
BEGRUENDUNG = 'Umsatzschlüssel laut Steuerberater'


class _Api(SchluesselBasis):

    def setUp(self):
        super().setUp()
        self.e1 = self.einheit_mit_vertrag(True)
        self.e2 = self.einheit_mit_vertrag(False)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def body(self, **kw):
        daten = {'objekt': str(self.objekt.pk), 'jahr': 2027, 'art': 'vorlaeufig', 'methode': 'flaeche'}
        daten.update(kw)
        return daten

    def post(self, **kw):
        return self.client.post(URL + 'feststellen/', self.body(**kw), format='json')

    def vorschau(self, **kw):
        q = {'objekt': str(self.objekt.pk), 'jahr': 2027, 'art': 'vorlaeufig'}
        q.update(kw)
        return self.client.get(URL + 'vorschau/', {k: v for k, v in q.items() if v is not None})


@override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
class FeststellenApiTest(_Api):

    def test_feststellen_auto_201(self):
        resp = self.post()
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['quote'], d['herkunft'], d['methode'], d['art'], d['status']),
                         ('50.00', 'auto', 'flaeche', 'vorlaeufig', 'aktiv'))
        self.assertEqual((d['jahr'], d['objekt_id'], d['ersetzt_id']), (2027, str(self.objekt.pk), None))
        self.assertEqual(d['flaeche_steuerpflichtig_tage'], '36500.0000')
        self.assertEqual(len(d['grundlage']['einheiten']), 2)
        self.assertEqual((d['festgestellt_am'], d['erstellt_von_name']), ('2027-12-15', 'miet-test'))
        self.assertEqual(VorsteuerSchluessel.objects.count(), 1)

    def test_feststellen_manuell_und_ersetzen(self):
        erst = self.post().json()
        resp = self.post(methode='umsatz', quote='33,5', begruendung=BEGRUENDUNG)
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['quote'], d['herkunft'], d['ersetzt_id']), ('33.50', 'manuell', erst['id']))
        self.assertEqual(self.client.get(URL + f"{erst['id']}/").json()['status'], 'ersetzt')

    def test_client_quote_bei_auto_wird_abgelehnt_400(self):
        resp = self.post(quote='99')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('serverseitig berechnet', resp.json()['error'])
        self.assertEqual(VorsteuerSchluessel.objects.count(), 0)

    def test_fehlertexte_400(self):
        faelle = {
            'begruendung_kurz': (dict(methode='umsatz', quote='10', begruendung='kurz'), 'mindestens 20 Zeichen'),
            'quote_fehlt': (dict(methode='umsatz', begruendung=BEGRUENDUNG), 'Quote erforderlich'),
            'quote_bereich': (dict(methode='umsatz', quote='101', begruendung=BEGRUENDUNG), 'zwischen 0,00 und 100,00'),
            'methode_ungueltig': (dict(methode='raten', quote='1', begruendung=BEGRUENDUNG), 'Ungültige Methode'),
            'endgueltig_zu_frueh': (dict(art='endgueltig'), 'erst nach Ablauf des Jahres 2027'),
            'jahr_unplausibel': (dict(jahr=1999), 'zwischen 2000 und 2100'),
            'jahr_kein_int': (dict(jahr='abc'), 'ungültiges Jahr'),
            'jahr_fehlt': (dict(jahr=None), 'jahr erforderlich'),
            'art_ungueltig': (dict(art='egal'), 'art muss'),
            'methode_fehlt': (dict(methode=''), 'methode erforderlich'),
            'objekt_ungueltig': (dict(objekt='abc'), 'ungültige ID'),
            'objekt_unbekannt': (dict(objekt=str(uuid.uuid4())), 'Objekt nicht gefunden'),
            'objekt_fehlt': (dict(objekt=None), 'objekt erforderlich'),
            'stichtag_ungueltig': (dict(stichtag='morgen'), 'ungültiges Datum'),
            'begruendung_kein_text': (dict(begruendung=5), 'Text'),
        }
        for name, (kw, text) in faelle.items():
            with self.subTest(name):
                resp = self.post(**kw)
                self.assertEqual(resp.status_code, 400, (name, resp.content))
                self.assertIn(text, resp.json()['error'])
        self.assertEqual(VorsteuerSchluessel.objects.count(), 0)

    def test_objekt_ohne_steuer_400(self):
        ohne = lege_objekt('990491', pflichtig=False)
        resp = self.post(objekt=str(ohne.pk), methode='umsatz', quote='0', begruendung=BEGRUENDUNG)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Vorsteuerlogik nur bei ZH/SEV mit Umsatzsteuer', resp.json()['error'])

    def test_hindernis_der_auto_quote_400(self):
        self.einheit(None)
        resp = self.post()
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Flächenwert', resp.json()['error'])

    def test_unauthentifiziert(self):
        client = APIClient()
        self.assertIn(client.post(URL + 'feststellen/', self.body(), format='json').status_code, (401, 403))
        self.assertIn(client.get(URL).status_code, (401, 403))
        self.assertIn(client.get(URL + 'vorschau/').status_code, (401, 403))

    def test_serializer_ist_read_only_kein_put_patch_delete(self):
        d = self.post().json()
        for methode in (self.client.put, self.client.patch):
            self.assertEqual(methode(URL + f"{d['id']}/", {'quote': '1'}, format='json').status_code, 405)
        self.assertEqual(self.client.delete(URL + f"{d['id']}/").status_code, 405)
        self.assertEqual(self.client.post(URL, self.body(), format='json').status_code, 405)

    def test_feststellen_aendert_keine_buchungen_oder_rechnungen(self):
        vorher = (Buchung.objects.count(), Rechnung.objects.count())
        self.post()
        self.vorschau()
        self.assertEqual((Buchung.objects.count(), Rechnung.objects.count()), vorher)


class FlagApiTest(_Api):

    @override_settings(VORSTEUER_ANTEILIG_AKTIV=False)
    def test_flag_aus_quote_groesser_null_400_quote_null_201(self):
        resp = self.post()                                                            # Auto-Quote 50,00
        self.assertEqual(resp.status_code, 400)
        self.assertIn('VORSTEUER_ANTEILIG_AKTIV', resp.json()['error'])
        resp = self.post(methode='umsatz', quote='5', begruendung=BEGRUENDUNG)
        self.assertEqual(resp.status_code, 400)
        resp = self.post(methode='umsatz', quote=0, begruendung=BEGRUENDUNG)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()['quote'], '0.00')

    @override_settings(VORSTEUER_ANTEILIG_AKTIV=False)
    def test_flag_aus_vorschau_bleibt_erlaubt(self):
        resp = self.vorschau()
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['anteilig_freigeschaltet'], d['berechnung']['quote']), (False, '50.00'))

    @override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
    def test_flag_an_wird_gemeldet(self):
        self.assertTrue(self.vorschau().json()['anteilig_freigeschaltet'])


@override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
class ListeApiTest(_Api):

    def setUp(self):
        super().setUp()
        self.v1 = svc.stelle_schluessel_fest(self.objekt, 2027, 'vorlaeufig', 'flaeche', self.user)
        self.v2 = svc.stelle_schluessel_fest(self.objekt, 2027, 'vorlaeufig', 'umsatz', self.user, quote='20',
                                             begruendung=BEGRUENDUNG)
        self.end = svc.stelle_schluessel_fest(self.objekt, 2026, 'endgueltig', 'flaeche', self.user)
        svc.storniere_schluessel(self.end, 'Grund', self.user)
        self.fremd = lege_objekt('990490')
        self.f = svc.stelle_schluessel_fest(self.fremd, 2027, 'vorlaeufig', 'umsatz', self.user, quote='1',
                                            begruendung=BEGRUENDUNG)

    def ids(self, **q):
        resp = self.client.get(URL, q)
        self.assertEqual(resp.status_code, 200, resp.content)
        return {d['id'] for d in resp.json()}

    def test_liste_enthaelt_ersetzte_und_stornierte(self):
        alle = self.ids()
        self.assertEqual(alle, {str(x.pk) for x in (self.v1, self.v2, self.end, self.f)})

    def test_filter(self):
        o = str(self.objekt.pk)
        self.assertEqual(self.ids(objekt=o), {str(x.pk) for x in (self.v1, self.v2, self.end)})
        self.assertEqual(self.ids(objekt=o, jahr=2027), {str(self.v1.pk), str(self.v2.pk)})
        self.assertEqual(self.ids(objekt=o, jahr=2027, art='vorlaeufig', status='aktiv'), {str(self.v2.pk)})
        self.assertEqual(self.ids(objekt=o, status='ersetzt'), {str(self.v1.pk)})
        self.assertEqual(self.ids(status='storniert'), {str(self.end.pk)})
        self.assertEqual(self.ids(art='endgueltig'), {str(self.end.pk)})
        self.assertEqual(self.ids(jahr=2026), {str(self.end.pk)})

    def test_filter_ungueltig_400(self):
        for q in ({'objekt': 'abc'}, {'jahr': 'x'}, {'art': 'egal'}, {'status': 'egal'}):
            with self.subTest(q=q):
                resp = self.client.get(URL, q)
                self.assertEqual(resp.status_code, 400, resp.content)
                self.assertIn('error', resp.json())

    def test_retrieve_und_404(self):
        d = self.client.get(URL + f'{self.v1.pk}/').json()
        self.assertEqual((d['status'], d['quote'], d['objekt_bezeichnung']), ('ersetzt', '50.00', self.objekt.bezeichnung))
        self.assertEqual(self.client.get(URL + f'{uuid.uuid4()}/').status_code, 404)
        self.assertEqual(self.client.get(URL + 'abc/').status_code, 400)

    def test_listenfelder_betraege_als_text_und_stornodaten(self):
        d = {x['id']: x for x in self.client.get(URL, {'objekt': str(self.objekt.pk)}).json()}
        storno = d[str(self.end.pk)]
        self.assertEqual((storno['status'], storno['storno_grund']), ('storniert', 'Grund'))
        self.assertIsNotNone(storno['storniert_am'])
        self.assertEqual(storno['storniert_von_name'], 'miet-test')
        self.assertIsInstance(d[str(self.v2.pk)]['quote'], str)
        self.assertEqual(d[str(self.v2.pk)]['ersetzt_id'], str(self.v1.pk))


@override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
class StornierenApiTest(_Api):

    def setUp(self):
        super().setUp()
        self.s = svc.stelle_schluessel_fest(self.objekt, 2027, 'vorlaeufig', 'flaeche', self.user)

    def stornieren(self, pk=None, **body):
        return self.client.post(URL + f'{pk or self.s.pk}/stornieren/', body, format='json')

    def test_stornieren_200(self):
        resp = self.stornieren(grund='Falscher Schlüssel')
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['status'], d['storno_grund']), ('storniert', 'Falscher Schlüssel'))
        self.s.refresh_from_db()
        self.assertEqual(self.s.status, 'storniert')

    def test_grund_pflicht_400(self):
        for body in ({}, {'grund': ''}, {'grund': '   '}):
            with self.subTest(body=body):
                resp = self.stornieren(**body)
                self.assertEqual(resp.status_code, 400)
                self.assertIn('Begründung', resp.json()['error'])
        self.s.refresh_from_db()
        self.assertEqual(self.s.status, 'aktiv')

    def test_bereits_storniert_oder_ersetzt_409(self):
        self.assertEqual(self.stornieren(grund='x').status_code, 200)
        resp = self.stornieren(grund='nochmal')
        self.assertEqual(resp.status_code, 409)
        self.assertIn('nicht aktiv', resp.json()['error'])
        neu = svc.stelle_schluessel_fest(self.objekt, 2027, 'vorlaeufig', 'umsatz', self.user, quote='1', begruendung=BEGRUENDUNG)
        svc.stelle_schluessel_fest(self.objekt, 2027, 'vorlaeufig', 'umsatz', self.user, quote='2', begruendung=BEGRUENDUNG)
        self.assertEqual(self.stornieren(pk=neu.pk, grund='x').status_code, 409)       # neu ist inzwischen 'ersetzt'

    def test_unbekannt_404_und_ungueltige_id_400(self):
        self.assertEqual(self.stornieren(pk=uuid.uuid4(), grund='x').status_code, 404)
        self.assertEqual(self.client.post(URL + 'abc/stornieren/', {'grund': 'x'}, format='json').status_code, 400)


class VorschauApiTest(_Api):

    def test_vorschau_vorlaeufig_ohne_speichern(self):
        resp = self.vorschau()
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        b = d['berechnung']
        self.assertEqual((b['modus'], b['quote'], b['berechenbar'], b['stichtag']), ('prognose', '50.00', True, '2027-12-15'))
        self.assertEqual((b['flaeche_steuerpflichtig_tage'], b['flaeche_gesamt_tage']), ('36500.0000', '73000.0000'))
        self.assertEqual(len(b['einheiten']), 2)
        self.assertEqual({'einheit_id', 'flaechennummer', 'flaeche', 'flaeche_quelle', 'steuerpflichtige_tage', 'tage',
                          'vertrag_ids'} <= set(b['einheiten'][0]), True)
        self.assertEqual(b['hindernisse'], [])
        self.assertEqual(d['vorschlag'], {'prognose_quote': '50.00', 'vorjahr_endquote': None, 'vorschlag': '50.00'})
        self.assertEqual((d['feststellbar'], d['feststellung_hindernisse'], d['aktiver_schluessel']), (True, [], None))
        self.assertEqual((d['jahr'], d['art'], d['objekt_id']), (2027, 'vorlaeufig', str(self.objekt.pk)))
        self.assertIn(d['anteilig_freigeschaltet'], (True, False))
        self.assertEqual(VorsteuerSchluessel.objects.count(), 0)

    def test_vorschau_endgueltig_nutzt_ist_und_meldet_hindernis_vor_jahresende(self):
        d = self.vorschau(art='endgueltig').json()
        self.assertEqual(d['berechnung']['modus'], 'ist')
        self.assertFalse(d['feststellbar'])
        self.assertIn('erst nach Ablauf des Jahres 2027', d['feststellung_hindernisse'][0])
        d = self.vorschau(art='endgueltig', jahr=2026).json()
        self.assertTrue(d['feststellbar'])

    def test_vorschau_mit_stichtag_und_vorjahr(self):
        e = self.einheit('200')
        self.vertrag(e, False, ALT, date(2027, 6, 30))
        self.vertrag(e, True, date(2027, 7, 1))
        d = self.vorschau(stichtag='2027-08-01').json()
        self.assertEqual((d['berechnung']['stichtag'], d['berechnung']['quote']), ('2027-08-01', '75.00'))
        with override_settings(VORSTEUER_ANTEILIG_AKTIV=True):
            svc.stelle_schluessel_fest(self.objekt, 2026, 'endgueltig', 'umsatz', self.user, quote='10',
                                       begruendung=BEGRUENDUNG)
            aktiv = svc.stelle_schluessel_fest(self.objekt, 2027, 'vorlaeufig', 'umsatz', self.user, quote='5',
                                               begruendung=BEGRUENDUNG)
        d = self.vorschau().json()
        self.assertEqual((d['vorschlag']['vorjahr_endquote'], d['vorschlag']['vorschlag']), ('10.00', '10.00'))
        self.assertEqual(d['aktiver_schluessel']['id'], str(aktiv.pk))

    def test_vorschau_mit_hindernis_liefert_200_mit_hindernissen(self):
        self.einheit(None)
        resp = self.vorschau()
        self.assertEqual(resp.status_code, 200, resp.content)
        b = resp.json()['berechnung']
        self.assertEqual((b['quote'], b['berechenbar']), (None, False))
        self.assertIn('Flächenwert', b['hindernisse'][0])
        self.assertEqual(len(b['einheiten']), 3)
        self.assertEqual(resp.json()['vorschlag']['vorschlag'], None)

    def test_vorschau_objekt_ohne_steuer_meldet_hindernis(self):
        ohne = lege_objekt('990489', pflichtig=False)
        d = self.vorschau(objekt=str(ohne.pk)).json()
        self.assertFalse(d['feststellbar'])
        self.assertIn('Vorsteuerlogik nur bei ZH/SEV mit Umsatzsteuer', d['feststellung_hindernisse'][0])

    def test_vorschau_fehler_400(self):
        faelle = {
            'objekt_fehlt': dict(objekt=None), 'objekt_ungueltig': dict(objekt='abc'),
            'objekt_unbekannt': dict(objekt=str(uuid.uuid4())), 'jahr_fehlt': dict(jahr=None), 'jahr_text': dict(jahr='x'),
            'jahr_unplausibel': dict(jahr=1900), 'art_fehlt': dict(art=None), 'art_ungueltig': dict(art='egal'),
            'stichtag_ungueltig': dict(stichtag='31.12.2027'),
        }
        for name, kw in faelle.items():
            with self.subTest(name):
                resp = self.vorschau(**kw)
                self.assertEqual(resp.status_code, 400, (name, resp.content))
                self.assertIn('error', resp.json())

    def test_vorschau_nur_lesen(self):
        self.assertEqual(self.client.post(URL + 'vorschau/', {}, format='json').status_code, 405)
