"""Debitorenliste (mit-saldo): Das SEPA-Mandat nennt Herkunft und Unterzeichnungsdatum."""
from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.objekte.models import Einheit, Objekt
from apps.personen.models import EigentumsVerhaeltnis, Person, SEPAMandat


class SepaMandatHerkunftTest(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(
            get_user_model().objects.create_user('herkunft', password='x'))
        self.objekt = Objekt.objects.create(
            bezeichnung='WEG Herkunft', objektnummer='H0001', objekt_typ='WEG',
            strasse='Teststr. 1', plz='60000', ort='Teststadt',
            verwaltung_seit=date(2020, 1, 1),
        )
        einheit = Einheit.objects.create(
            objekt=self.objekt, einheit_nr='1', einheit_typ='Wohnung', lage='EG')
        self.person = Person.objects.create(person_typ='200', nachname='Muster')
        EigentumsVerhaeltnis.objects.create(
            einheit=einheit, person=self.person, beginn=date(2024, 1, 1))

    def _mandat(self):
        resp = self.client.get(
            '/api/v1/personenkonten/mit-saldo/', {'objekt': str(self.objekt.id)})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 1)
        return resp.data[0]['sepa_mandat']

    def test_herkunft_und_datum(self):
        self.assertIsNone(self._mandat())
        mandat = SEPAMandat.objects.create(
            mandatsreferenz='REF-HERKUNFT', iban='DE89370400440532013000',
            unterzeichnet_am=date(2026, 12, 9), person=self.person,
        )
        for quelle in (SEPAMandat.QUELLE_VERWALTUNG, SEPAMandat.QUELLE_PORTAL):
            SEPAMandat.objects.filter(pk=mandat.pk).update(quelle=quelle)
            daten = self._mandat()
            self.assertEqual(daten['quelle'], quelle)
            self.assertEqual(daten['unterzeichnet_am'], '2026-12-09')
