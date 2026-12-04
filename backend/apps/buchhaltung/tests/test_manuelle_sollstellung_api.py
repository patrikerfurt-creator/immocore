"""
API-Tests: manuelle Sollstellung (Phase 3) — DRF APIClient.

Endpoints:
  POST /api/v1/hg-sollstellungen/manuell-anlegen/
  GET  /api/v1/hg-sollstellungen/verfuegbare-forderungsarten/
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchungsart, HausgeldSollstellung
from apps.konten.models import Konto
from apps.objekte.models import Bankkonto, Einheit, Objekt, Wirtschaftsjahr
from apps.personen.models import EigentumsVerhaeltnis, Person

D = Decimal
ANLEGEN = reverse('hg-sollstellungen-manuell-anlegen')
VERFUEGBAR = reverse('hg-sollstellungen-verfuegbare-forderungsarten')


class ManuelleSollstellungApiTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('manuell-api', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

        self.objekt = Objekt.objects.create(
            objekt_typ='WEG', bezeichnung='Manuell-API-Objekt', kurzbezeichnung='MAO',
            strasse='Teststr. 1', plz='60311', ort='Frankfurt',
            verwaltung_seit=date(2020, 1, 1), glaeubiger_id='DE98ZZZ09999999999',
        )
        Bankkonto.objects.create(
            objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Bewirtschaftung',
            reihenfolge=1, aktiv=True,
        )
        Bankkonto.objects.create(
            objekt=self.objekt, konto_typ='ruecklage', bezeichnung='Rücklage I',
            reihenfolge=1, aktiv=True,
        )
        wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2026, beginn_monat=1, status='offen')
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='41900', kontoname='Erlöse HG')
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='41911', kontoname='Erlöse RL I')

        self._ba('900', 'Hausgeld', '41900', 'bewirtschaftung')
        self._ba('911', 'Rücklage I', '41911', 'ruecklage_nach_index', ruecklage=True)
        # 912 ist 9xx, hat aber kein Erlöskonto im Objekt → darf nicht erscheinen
        self._ba('912', 'Rücklage II', '41912', 'ruecklage_nach_index', ruecklage=True)

        self.ev = self._ev('WE01')

    def _ba(self, nr, bez, erloes, bk_typ, ruecklage=False):
        return Buchungsart.objects.update_or_create(
            nr=nr,
            defaults=dict(
                kuerzel=f'B{nr}', bezeichnung=bez, erloeskonto_default_nr=erloes,
                bankkonto_typ=bk_typ, ruecklagen_relevant=ruecklage, system_buchungsart=False,
            ),
        )[0]

    def _ev(self, nr):
        einheit = Einheit.objects.create(
            objekt=self.objekt, einheit_nr=nr, einheit_typ='Wohnung', lage=f'Lage {nr}',
        )
        person = Person.objects.create(person_typ='100', anrede='Herr', vorname='Max', nachname='Muster')
        return EigentumsVerhaeltnis.objects.create(person=person, einheit=einheit, beginn=date(2020, 1, 1))

    # ---- verfuegbare-forderungsarten ---------------------------------------

    def test_verfuegbare_forderungsarten(self):
        resp = self.client.get(VERFUEGBAR, {'objekt': str(self.objekt.id), 'periode': '2026-03-01'})
        self.assertEqual(resp.status_code, 200)
        nrs = {row['ba_nr'] for row in resp.data}
        self.assertEqual(nrs, {'900', '911'})            # 912 fehlt (kein Erlöskonto)
        hg = next(r for r in resp.data if r['ba_nr'] == '900')
        self.assertEqual(hg['erloeskonto'], '41900')

    def test_verfuegbare_ohne_objekt_400(self):
        resp = self.client.get(VERFUEGBAR)
        self.assertEqual(resp.status_code, 400)

    # ---- manuell-anlegen ----------------------------------------------------

    def test_anlegen_forderung_201(self):
        payload = {
            'ev_id': str(self.ev.id),
            'periode': '2026-03-01',
            'faellig_am': '2026-03-15',
            'richtung': 'forderung',
            'grund': 'Nachforderung TOP 4',
            'splits': [
                {'ba_nr': '900', 'betrag': '250.00'},
                {'ba_nr': '911', 'betrag': '50.00'},
            ],
        }
        resp = self.client.post(ANLEGEN, payload, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['sollstellungs_typ'], 'manuell')
        self.assertEqual(D(resp.data['soll_betrag']), D('300.00'))
        self.assertEqual(resp.data['manuell_grund'], 'Nachforderung TOP 4')
        self.assertEqual(len(resp.data['splits']), 2)
        self.assertEqual(HausgeldSollstellung.objects.filter(sollstellungs_typ='manuell').count(), 1)

    def test_anlegen_guthaben_negativ_201(self):
        payload = {
            'ev_id': str(self.ev.id),
            'periode': '2026-03-01', 'faellig_am': '2026-03-15',
            'richtung': 'guthaben',
            'splits': [{'ba_nr': '900', 'betrag': '80.00'}],
        }
        resp = self.client.post(ANLEGEN, payload, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(D(resp.data['soll_betrag']), D('-80.00'))
        self.assertEqual(D(resp.data['splits'][0]['betrag']), D('-80.00'))

    def test_anlegen_ohne_splits_400(self):
        payload = {'ev_id': str(self.ev.id), 'periode': '2026-03-01', 'faellig_am': '2026-03-15', 'splits': []}
        resp = self.client.post(ANLEGEN, payload, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_anlegen_doppelte_ba_400(self):
        payload = {
            'ev_id': str(self.ev.id), 'periode': '2026-03-01', 'faellig_am': '2026-03-15',
            'splits': [{'ba_nr': '900', 'betrag': '10'}, {'ba_nr': '900', 'betrag': '20'}],
        }
        resp = self.client.post(ANLEGEN, payload, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_anlegen_ba_ohne_erloeskonto_400(self):
        payload = {
            'ev_id': str(self.ev.id), 'periode': '2026-03-01', 'faellig_am': '2026-03-15',
            'splits': [{'ba_nr': '912', 'betrag': '10'}],
        }
        resp = self.client.post(ANLEGEN, payload, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(HausgeldSollstellung.objects.filter(sollstellungs_typ='manuell').exists())

    def test_anlegen_unbekanntes_ev_400(self):
        payload = {
            'ev_id': '00000000-0000-0000-0000-000000000000',
            'periode': '2026-03-01', 'faellig_am': '2026-03-15',
            'splits': [{'ba_nr': '900', 'betrag': '10'}],
        }
        resp = self.client.post(ANLEGEN, payload, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_anlegen_unauthenticated_401(self):
        self.client.force_authenticate(None)
        resp = self.client.post(ANLEGEN, {}, format='json')
        self.assertIn(resp.status_code, (401, 403))
