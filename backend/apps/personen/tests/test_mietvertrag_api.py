"""Stufe 1 Mietbuchhaltung (B3): MietvertragSerializer/-ViewSet und MietvertragAdmin."""
from datetime import date
from unittest import mock

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase
from rest_framework.test import APIClient

from apps.konten.models import Personenkonto
from apps.objekte.models import Einheit, Objekt
from apps.personen.admin import MietvertragAdmin
from apps.personen.models import Mietvertrag, Person

URL = '/api/v1/mietvertraege/'


def _objekt(nr, typ='ZH', **kw):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ,
        strasse='Teststr. 1', plz='60000', ort='Teststadt',
        verwaltung_seit=date(2020, 1, 1), **kw,
    )


def _einheit(objekt, nr='1', typ='Gewerbe', **kw):
    return Einheit.objects.create(objekt=objekt, einheit_nr=nr, einheit_typ=typ, lage='EG', **kw)


def _mieter(name='Mieter'):
    return Person.objects.create(person_typ='200', nachname=name)


class MietvertragApiTest(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user('mv-api', password='x'))
        self.zh = _objekt('MA001', 'ZH', umsatzsteuer_pflichtig=True)
        self.zh_ohne = _objekt('MA002', 'ZH', umsatzsteuer_pflichtig=False)
        self.weg = _objekt('MA003', 'WEG')
        self.mieter = _mieter()

    def _daten(self, einheit, **kw):
        daten = {
            'einheit': str(einheit.id), 'mieter': str(self.mieter.id),
            'beginn': '2024-01-01', 'kaltmiete': '500.00',
        }
        daten.update(kw)
        return daten

    def _post(self, einheit, **kw):
        return self.client.post(URL, self._daten(einheit, **kw), format='json')

    # -- Anlage ------------------------------------------------------------

    def test_gate_f2_option_ohne_steuerpflichtiges_objekt_400(self):
        resp = self._post(_einheit(self.zh_ohne), umsatzsteuer_option=True)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('umsatzsteuer_option', resp.data)
        self.assertEqual(Mietvertrag.objects.count(), 0)

    def test_gueltiger_vertrag_im_zh_objekt_legt_konto_und_nummer_an(self):
        einheit = _einheit(self.zh)
        resp = self._post(einheit, umsatzsteuer_option=True)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data['vertragsnummer'], 'MV-MA001-0001')
        self.assertEqual(resp.data['personenkonto_nr'], '5000')
        pk = Personenkonto.objects.get(mietvertrag_id=resp.data['id'])
        self.assertEqual(resp.data['personenkonto_id'], str(pk.id))
        self.assertEqual(pk.kontonummer, '5000')
        self.assertEqual(pk.debitor_typ, 'mieter')
        self.assertEqual(pk.eigentuemer_id, self.mieter.id)

    def test_vertrag_im_weg_objekt_201_ohne_konto(self):
        resp = self._post(_einheit(self.weg, typ='Wohnung'))
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(resp.data['personenkonto_id'])
        self.assertIsNone(resp.data['personenkonto_nr'])
        self.assertFalse(Personenkonto.objects.filter(objekt=self.weg).exists())

    def test_zweiter_aktiver_vertrag_je_einheit_400(self):
        einheit = _einheit(self.zh)
        self.assertEqual(self._post(einheit).status_code, 201)
        resp = self._post(einheit)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(
            resp.data['einheit'], ['Für diese Einheit existiert bereits ein aktiver Mietvertrag.'])
        self.assertEqual(Mietvertrag.objects.filter(einheit=einheit).count(), 1)

    def test_neuer_vertrag_nach_beendetem_alten_ok(self):
        einheit = _einheit(self.zh)
        self.assertEqual(
            self._post(einheit, status='beendet', ende='2024-12-31').status_code, 201)
        self.assertEqual(self._post(einheit, beginn='2025-01-01').status_code, 201)

    def test_status_beendet_ohne_ende_400(self):
        resp = self._post(_einheit(self.zh), status='beendet')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('ende', resp.data)

    def test_ende_vor_beginn_400(self):
        resp = self._post(_einheit(self.zh), status='beendet', ende='2023-12-31')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('ende', resp.data)

    def test_vertragsnummer_im_request_wird_ignoriert(self):
        resp = self._post(_einheit(self.zh), vertragsnummer='MV-FREI-9999')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data['vertragsnummer'], 'MV-MA001-0001')

    def test_warnungen_feld_vorhanden(self):
        resp = self._post(_einheit(self.zh, typ='Wohnung'), umsatzsteuer_option=True)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(len(resp.data['warnungen']), 1)  # Wohnung mit Option
        resp = self._post(_einheit(self.zh, nr='2'))
        self.assertEqual(resp.data['warnungen'], [])

    # -- Aenderung ---------------------------------------------------------

    def _vertrag_mit_konto(self):
        resp = self._post(_einheit(self.zh))
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data['id']

    def test_mieter_aendern_mit_konto_400(self):
        mv_id = self._vertrag_mit_konto()
        resp = self.client.patch(f'{URL}{mv_id}/', {'mieter': str(_mieter('Anderer').id)}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('mieter', resp.data)
        self.assertEqual(str(Mietvertrag.objects.get(pk=mv_id).mieter_id), str(self.mieter.id))

    def test_einheit_aendern_mit_konto_400(self):
        mv_id = self._vertrag_mit_konto()
        resp = self.client.patch(
            f'{URL}{mv_id}/', {'einheit': str(_einheit(self.zh, nr='9').id)}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('einheit', resp.data)

    def test_gleicher_mieter_beim_update_ist_kein_aenderungsversuch(self):
        mv_id = self._vertrag_mit_konto()
        resp = self.client.patch(
            f'{URL}{mv_id}/', {'mieter': str(self.mieter.id), 'kaltmiete': '600.00'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_update_gate_f2_auf_zusammengefuehrtem_stand(self):
        resp = self._post(_einheit(self.zh_ohne))
        resp = self.client.patch(f'{URL}{resp.data["id"]}/', {'umsatzsteuer_option': True}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('umsatzsteuer_option', resp.data)

    def test_update_beenden_setzt_ende_ok_und_blockiert_zweiten_aktiven_nicht(self):
        mv_id = self._vertrag_mit_konto()
        resp = self.client.patch(
            f'{URL}{mv_id}/', {'status': 'beendet', 'ende': '2024-06-30'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)

    # -- Loeschen / Filter --------------------------------------------------

    def test_loeschen_mit_konto_liefert_400_statt_500(self):
        mv_id = self._vertrag_mit_konto()
        resp = self.client.delete(f'{URL}{mv_id}/')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Personenkonto', resp.data['error'])
        self.assertTrue(Mietvertrag.objects.filter(pk=mv_id).exists())

    def test_loeschen_ohne_konto_ok(self):
        resp = self._post(_einheit(self.weg, typ='Wohnung'))
        self.assertEqual(self.client.delete(f'{URL}{resp.data["id"]}/').status_code, 204)

    def test_filter_objekt(self):
        self._post(_einheit(self.zh))
        self._post(_einheit(self.weg, typ='Wohnung'))
        resp = self.client.get(URL, {'objekt': str(self.zh.id)})
        daten = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(daten), 1)
        self.assertEqual(daten[0]['vertragsnummer'], 'MV-MA001-0001')

    def test_filter_mieter(self):
        andere = _mieter('Anderer')
        self._post(_einheit(self.zh))
        self._post(_einheit(self.zh, nr='2'), mieter=str(andere.id))
        resp = self.client.get(URL, {'mieter': str(andere.id)})
        daten = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(daten), 1)
        self.assertEqual(str(daten[0]['mieter']), str(andere.id))
        resp = self.client.get(URL, {'mieter': str(self.mieter.id)})
        daten = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual([d['einheit_nr'] for d in daten], ['1'])

    def test_anzeigefelder_read_only(self):
        einheit = _einheit(self.zh)
        resp = self._post(einheit, mieter_name='Hacker', objekt_nummer='X')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data['mieter_name'], 'Mieter')
        self.assertEqual(resp.data['einheit_nr'], '1')
        self.assertEqual(resp.data['objekt_id'], str(self.zh.id))
        self.assertEqual(resp.data['objekt_bezeichnung'], 'Obj MA001')
        self.assertEqual(resp.data['objekt_nummer'], 'MA001')


class MietvertragAdminTest(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('mv-admin', 'a@example.org', 'x')
        self.modell_admin = MietvertragAdmin(Mietvertrag, admin.site)

    def _request(self):
        request = RequestFactory().post('/admin/personen/mietvertrag/add/')
        request.user = self.user
        request.session = {}
        request._messages = FallbackStorage(request)
        return request

    def _meldungen(self, request):
        return [str(m) for m in request._messages]

    def _neu(self, objekt, einheit_typ='Gewerbe', **kw):
        return Mietvertrag(
            einheit=_einheit(objekt, typ=einheit_typ), mieter=_mieter(),
            beginn=date(2024, 1, 1), kaltmiete=500, **kw,
        )

    def test_neuanlage_zh_legt_konto_an(self):
        mv = self._neu(_objekt('AD001', 'ZH'))
        self.modell_admin.save_model(self._request(), mv, form=None, change=False)
        self.assertEqual(mv.personenkonto.kontonummer, '5000')
        self.assertTrue(mv.vertragsnummer.startswith('MV-AD001-'))

    def test_neuanlage_weg_ohne_konto(self):
        mv = self._neu(_objekt('AD002', 'WEG'), einheit_typ='Wohnung')
        self.modell_admin.save_model(self._request(), mv, form=None, change=False)
        self.assertFalse(Personenkonto.objects.filter(mietvertrag=mv).exists())

    def test_aenderung_legt_kein_zweites_konto_an(self):
        mv = self._neu(_objekt('AD003', 'SEV'))
        self.modell_admin.save_model(self._request(), mv, form=None, change=False)
        mv.kaltmiete = 600
        self.modell_admin.save_model(self._request(), mv, form=None, change=True)
        self.assertEqual(Personenkonto.objects.filter(mietvertrag=mv).count(), 1)

    def test_warnung_bei_wohnung_mit_option(self):
        mv = self._neu(
            _objekt('AD004', 'ZH', umsatzsteuer_pflichtig=True),
            einheit_typ='Wohnung', umsatzsteuer_option=True,
        )
        request = self._request()
        self.modell_admin.save_model(request, mv, form=None, change=False)
        self.assertEqual(len(self._meldungen(request)), 1)

    def test_service_fehler_wird_zur_admin_meldung_statt_500(self):
        mv = self._neu(_objekt('AD005', 'ZH'))
        request = self._request()
        with mock.patch(
            'apps.konten.services.personenkonto_fuer_mietvertrag_anlegen',
            side_effect=ValidationError('Nummernbereich erschöpft.'),
        ):
            self.modell_admin.save_model(request, mv, form=None, change=False)
        meldungen = self._meldungen(request)
        self.assertEqual(len(meldungen), 1)
        self.assertIn('Nummernbereich erschöpft.', meldungen[0])

    def test_vertragsnummer_readonly_und_list_display(self):
        self.assertIn('vertragsnummer', self.modell_admin.readonly_fields)
        for feld in ('vertragsnummer', 'status', 'umsatzsteuer_option'):
            self.assertIn(feld, self.modell_admin.list_display)
