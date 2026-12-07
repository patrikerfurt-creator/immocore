"""Stufe 1 Mietbuchhaltung (B3): ObjektSerializer wendet Objekt.clean() an (API-Pfad)."""
from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.objekte.models import Einheit, Objekt
from apps.personen.models import Mietvertrag, Person


def _objekt(nr, typ='ZH', **kw):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ,
        strasse='Teststr. 1', plz='60000', ort='Teststadt',
        verwaltung_seit=date(2020, 1, 1), **kw,
    )


class ObjektSerializerTest(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user('obj-ser', password='x'))

    def _patch(self, objekt, **daten):
        return self.client.patch(f'/api/v1/objekte/{objekt.id}/', daten, format='json')

    def _mv(self, objekt, option):
        einheit = Einheit.objects.create(
            objekt=objekt, einheit_nr='1', einheit_typ='Gewerbe', lage='EG')
        return Mietvertrag.objects.create(
            einheit=einheit, mieter=Person.objects.create(person_typ='200', nachname='M'),
            beginn=date(2024, 1, 1), kaltmiete=100, umsatzsteuer_option=option,
        )

    def test_anlegen_weg_mit_umsatzsteuer_400(self):
        resp = self.client.post('/api/v1/objekte/', {
            'bezeichnung': 'Neu WEG', 'objekt_typ': 'WEG', 'umsatzsteuer_pflichtig': True,
            'strasse': 'Teststr. 1', 'plz': '60000', 'ort': 'Teststadt',
            'verwaltung_seit': '2020-01-01',
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('umsatzsteuer_pflichtig', resp.data)
        self.assertFalse(Objekt.objects.filter(bezeichnung='Neu WEG').exists())

    def test_anlegen_zh_mit_umsatzsteuer_201(self):
        resp = self.client.post('/api/v1/objekte/', {
            'bezeichnung': 'Neu ZH', 'objekt_typ': 'ZH', 'umsatzsteuer_pflichtig': True,
            'strasse': 'Teststr. 1', 'plz': '60000', 'ort': 'Teststadt',
            'verwaltung_seit': '2020-01-01',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_update_weg_auf_umsatzsteuer_400(self):
        o = _objekt('OS001', 'WEG')
        resp = self._patch(o, umsatzsteuer_pflichtig=True)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('umsatzsteuer_pflichtig', resp.data)
        o.refresh_from_db()
        self.assertFalse(o.umsatzsteuer_pflichtig)

    def test_steuerpflicht_entfernen_bei_steuerpflichtigem_vertrag_400(self):
        o = _objekt('OS002', 'ZH', umsatzsteuer_pflichtig=True)
        self._mv(o, option=True)
        resp = self._patch(o, umsatzsteuer_pflichtig=False)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('umsatzsteuer_pflichtig', resp.data)
        o.refresh_from_db()
        self.assertTrue(o.umsatzsteuer_pflichtig)

    def test_steuerpflicht_entfernen_ohne_steuerpflichtigen_vertrag_200(self):
        o = _objekt('OS003', 'ZH', umsatzsteuer_pflichtig=True)
        self._mv(o, option=False)
        resp = self._patch(o, umsatzsteuer_pflichtig=False)
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_typwechsel_zh_auf_weg_mit_mietvertrag_400(self):
        o = _objekt('OS004', 'ZH')
        self._mv(o, option=False)
        resp = self._patch(o, objekt_typ='WEG')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('objekt_typ', resp.data)
        o.refresh_from_db()
        self.assertEqual(o.objekt_typ, 'ZH')

    def test_typwechsel_zh_auf_weg_ohne_mietvertrag_200(self):
        o = _objekt('OS005', 'ZH')
        resp = self._patch(o, objekt_typ='WEG')
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_patch_weg_objekt_bezeichnung_200(self):
        o = _objekt('OS006', 'WEG')
        resp = self._patch(o, bezeichnung='Umbenannt')
        self.assertEqual(resp.status_code, 200, resp.content)
        o.refresh_from_db()
        self.assertEqual(o.bezeichnung, 'Umbenannt')

    def test_put_weg_objekt_voller_stand_200(self):
        o = _objekt('OS007', 'WEG')
        daten = self.client.get(f'/api/v1/objekte/{o.id}/').data
        daten['bezeichnung'] = 'Per PUT'
        resp = self.client.put(f'/api/v1/objekte/{o.id}/', daten, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
