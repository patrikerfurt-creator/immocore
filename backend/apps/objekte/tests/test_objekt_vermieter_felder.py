"""Phase 6d-1: Vermieterangaben am Objekt (vermieter_name/_anschrift/_steuernummer/_ust_idnr) - Modell, Objekt.clean (WEG: leer), API und Migration 0029."""
from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from apps.objekte.models import Objekt

FELDER = ('vermieter_name', 'vermieter_anschrift', 'vermieter_steuernummer', 'vermieter_ust_idnr')


def _objekt(nr, typ='ZH', **kw):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ, strasse='S 1', plz='60000', ort='O',
        verwaltung_seit=date(2020, 1, 1), **kw,
    )


class ObjektVermieterFelderTest(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user('vm-obj', password='x'))

    def url(self, objekt):
        return f'/api/v1/objekte/{objekt.pk}/'

    def test_defaults_leer(self):
        for typ in ('WEG', 'ZH', 'SEV'):
            o = _objekt(f'VM-{typ}', typ)
            self.assertEqual([getattr(o, f) for f in FELDER], ['', '', '', ''])

    def test_zh_und_sev_ueber_api_schreibbar_und_lesbar(self):
        for typ in ('ZH', 'SEV'):
            o = _objekt(f'VA-{typ}', typ)
            daten = {'vermieter_name': 'Haus GmbH', 'vermieter_anschrift': 'Weg 1\n60000 Stadt', 'vermieter_steuernummer': '12/345/67890', 'vermieter_ust_idnr': 'DE123456789'}
            r = self.client.patch(self.url(o), daten, format='json')
            self.assertEqual(r.status_code, 200, r.content)
            o.refresh_from_db()
            self.assertEqual([getattr(o, f) for f in FELDER], list(daten.values()))
            self.assertEqual({f: self.client.get(self.url(o)).data[f] for f in FELDER}, daten)

    def test_weg_mit_vermieterfeld_400_deutsch(self):
        weg = _objekt('VW-WEG', 'WEG')
        for feld in FELDER:
            r = self.client.patch(self.url(weg), {feld: 'x'}, format='json')
            self.assertEqual(r.status_code, 400, (feld, r.content))
            self.assertIn(feld, r.data)
            self.assertIn('ZH/SEV', r.data[feld][0])
        weg.refresh_from_db()
        self.assertEqual([getattr(weg, f) for f in FELDER], ['', '', '', ''])

    def test_weg_leere_felder_bleiben_aenderbar(self):
        weg = _objekt('VX-WEG', 'WEG')
        r = self.client.patch(self.url(weg), {'vermieter_name': '', 'bezeichnung': 'Neu'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)

    def test_anlage_weg_mit_vermieterfeld_400_zh_201(self):
        daten = {'bezeichnung': 'Neu', 'objekt_typ': 'WEG', 'strasse': 'S 1', 'plz': '60000', 'ort': 'O', 'verwaltung_seit': '2020-01-01', 'vermieter_name': 'X'}
        self.assertEqual(self.client.post('/api/v1/objekte/', daten, format='json').status_code, 400)
        daten['objekt_typ'] = 'ZH'
        r = self.client.post('/api/v1/objekte/', daten, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data['vermieter_name'], 'X')

    def test_typwechsel_zh_nach_weg_mit_vermieterfeld_400(self):
        zh = _objekt('VY-ZH', vermieter_steuernummer='12/345')
        r = self.client.patch(self.url(zh), {'objekt_typ': 'WEG'}, format='json')
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('vermieter_steuernummer', r.data)

    def test_clean_modell_weg_alle_vier_felder(self):
        for feld in FELDER:
            weg = _objekt(f'VZ-{feld[9:13]}', 'WEG')
            setattr(weg, feld, 'x')
            with self.assertRaises(ValidationError) as ctx:
                weg.clean()
            self.assertIn(feld, ctx.exception.message_dict)

    def test_clean_modell_nur_leerzeichen_gilt_als_leer(self):
        weg = _objekt('VL-WEG', 'WEG')
        weg.vermieter_name = '   '
        weg.clean()

    def test_clean_modell_zh_mit_feldern_ok(self):
        zh = _objekt('VK-ZH', vermieter_name='Haus GmbH', vermieter_anschrift='Weg 1', vermieter_steuernummer='1', vermieter_ust_idnr='DE1')
        zh.clean()


class ObjektVermieterMigrationTest(TransactionTestCase):
    """Migration objekte 0029: Rueckweg entfernt die vier Spalten, erneutes Vorwaerts legt sie mit Default '' an (Bestandszeilen bleiben erhalten)."""

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    @staticmethod
    def spalten():
        return {c.name for c in connection.introspection.get_table_description(connection.cursor(), 'objekte_objekt')}

    def test_rueckweg_und_vorwaerts(self):
        executor = MigrationExecutor(connection)
        executor.migrate([('objekte', '0028_objekt_bk_stammdaten')])
        self.assertTrue(set(FELDER).isdisjoint(self.spalten()))
        alt_apps = MigrationExecutor(connection).loader.project_state([('objekte', '0028_objekt_bk_stammdaten')]).apps
        alt_apps.get_model('objekte', 'Objekt').objects.create(
            bezeichnung='Altbestand', objektnummer='VM-MIG', objekt_typ='ZH', strasse='S 1', plz='60000', ort='O', verwaltung_seit=date(2020, 1, 1),
        )
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        self.assertLessEqual(set(FELDER), self.spalten())
        objekt = Objekt.objects.get(objektnummer='VM-MIG')
        self.assertEqual([getattr(objekt, f) for f in FELDER], ['', '', '', ''])
