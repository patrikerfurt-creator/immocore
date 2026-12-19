"""Phase 6a: Objektfelder der Betriebskostenabrechnung (bk_kostenquelle, bk_faelligkeit_tage, bk_leerstand_personen)."""
from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from apps.objekte.models import Objekt


def _objekt(nr, typ='ZH', **kw):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ, strasse='S 1', plz='60000', ort='O',
        verwaltung_seit=date(2020, 1, 1), **kw,
    )


class ObjektBKFelderTest(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user('bk-obj', password='x'))

    def url(self, objekt):
        return f'/api/v1/objekte/{objekt.pk}/'

    def test_defaults(self):
        for typ in ('WEG', 'ZH', 'SEV'):
            o = _objekt(f'BO-{typ}', typ)
            self.assertEqual((o.bk_kostenquelle, o.bk_faelligkeit_tage, o.bk_leerstand_personen), ('buchungen', 30, 1))

    def test_zh_und_sev_ueber_api_aenderbar(self):
        for typ in ('ZH', 'SEV'):
            o = _objekt(f'BA-{typ}', typ)
            r = self.client.patch(self.url(o), {'bk_kostenquelle': 'manuell', 'bk_faelligkeit_tage': 14, 'bk_leerstand_personen': 0}, format='json')
            self.assertEqual(r.status_code, 200, r.content)
            o.refresh_from_db()
            self.assertEqual((o.bk_kostenquelle, o.bk_faelligkeit_tage, o.bk_leerstand_personen), ('manuell', 14, 0))

    def test_empfehlung_nur_als_hinweis(self):
        sev, zh = _objekt('BE-SEV', 'SEV'), _objekt('BE-ZH', 'ZH')
        self.assertEqual(self.client.get(self.url(sev)).data['bk_kostenquelle_empfehlung'], 'manuell')
        self.assertEqual(self.client.get(self.url(zh)).data['bk_kostenquelle_empfehlung'], 'buchungen')
        self.assertEqual(self.client.get(self.url(sev)).data['bk_kostenquelle'], 'buchungen')      # nicht erzwungen

    def test_faelligkeit_grenzen(self):
        o = _objekt('BF-ZH')
        for tage, status in ((0, 400), (121, 400), (1, 200), (120, 200)):
            r = self.client.patch(self.url(o), {'bk_faelligkeit_tage': tage}, format='json')
            self.assertEqual(r.status_code, status, (tage, r.content))

    def test_ungueltige_kostenquelle_und_negative_personen_400(self):
        o = _objekt('BG-ZH')
        self.assertEqual(self.client.patch(self.url(o), {'bk_kostenquelle': 'rate'}, format='json').status_code, 400)
        self.assertEqual(self.client.patch(self.url(o), {'bk_leerstand_personen': -1}, format='json').status_code, 400)

    def test_weg_abweichung_400_deutsch(self):
        weg = _objekt('BW-WEG', 'WEG')
        for feld, wert in (('bk_kostenquelle', 'manuell'), ('bk_faelligkeit_tage', 14), ('bk_leerstand_personen', 2)):
            r = self.client.patch(self.url(weg), {feld: wert}, format='json')
            self.assertEqual(r.status_code, 400, (feld, r.content))
            self.assertIn(feld, r.data)
            self.assertIn('ZH/SEV', r.data[feld][0])
        weg.refresh_from_db()
        self.assertEqual((weg.bk_kostenquelle, weg.bk_faelligkeit_tage, weg.bk_leerstand_personen), ('buchungen', 30, 1))

    def test_weg_mit_standardwerten_bleibt_aenderbar(self):
        weg = _objekt('BX-WEG', 'WEG')
        r = self.client.patch(self.url(weg), {'bk_faelligkeit_tage': 30, 'bezeichnung': 'Neu'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)

    def test_anlage_weg_mit_abweichung_400(self):
        daten = {
            'bezeichnung': 'Neu', 'objekt_typ': 'WEG', 'strasse': 'S 1', 'plz': '60000', 'ort': 'O', 'verwaltung_seit': '2020-01-01',
            'bk_faelligkeit_tage': 10,
        }
        self.assertEqual(self.client.post('/api/v1/objekte/', daten, format='json').status_code, 400)
        daten['objekt_typ'] = 'ZH'
        r = self.client.post('/api/v1/objekte/', daten, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data['bk_faelligkeit_tage'], 10)

    def test_typwechsel_zh_nach_weg_mit_abweichung_400(self):
        zh = _objekt('BY-ZH')
        Objekt.objects.filter(pk=zh.pk).update(bk_faelligkeit_tage=10)
        r = self.client.patch(self.url(zh), {'objekt_typ': 'WEG'}, format='json')
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('bk_faelligkeit_tage', r.data)

    def test_clean_modell(self):
        weg = _objekt('BZ-WEG', 'WEG')
        weg.bk_leerstand_personen = 3
        with self.assertRaises(ValidationError) as ctx:
            weg.clean()
        self.assertIn('bk_leerstand_personen', ctx.exception.message_dict)

    def test_db_constraints(self):
        weg = _objekt('BD-WEG', 'WEG')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Objekt.objects.filter(pk=weg.pk).update(bk_faelligkeit_tage=31)
        zh = _objekt('BD-ZH')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Objekt.objects.filter(pk=zh.pk).update(bk_faelligkeit_tage=121)
