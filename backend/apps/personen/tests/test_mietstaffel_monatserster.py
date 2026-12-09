"""Stufe 3b: Mietstaffel.gueltig_ab muss ein Monatserster sein (Model, API, Wizard-Validator)."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from apps.objekte.models import Einheit, Objekt
from apps.personen.models import Mietstaffel, Mietvertrag, Person, staffel_monatserster_fehler
from apps.prozesse.validators import pruefe_schritt8_mietvertraege

URL = '/api/v1/mietvertraege/'
FEHLERTEXT = 'Monatserster'


class StaffelHilfsfunktionTest(SimpleTestCase):

    def test_monatserster_ok(self):
        self.assertEqual(staffel_monatserster_fehler(date(2027, 3, 1)), '')
        self.assertEqual(staffel_monatserster_fehler(None), '')

    def test_nicht_monatserster_meldung(self):
        meldung = staffel_monatserster_fehler(date(2027, 3, 15))
        self.assertIn('2027-03-15', meldung)
        self.assertIn('Monatserster', meldung)


class _Basis(TestCase):

    def setUp(self):
        self.objekt = Objekt.objects.create(
            bezeichnung='SM-Obj', objektnummer='SM001', objekt_typ='ZH',
            strasse='Teststr. 1', plz='60000', ort='Teststadt', verwaltung_seit=date(2020, 1, 1),
        )
        self.einheit = Einheit.objects.create(
            objekt=self.objekt, einheit_nr='1', einheit_typ='Gewerbe', lage='EG',
        )
        self.mieter = Person.objects.create(person_typ='200', nachname='Mieter')


class StaffelModellCleanTest(_Basis):

    def setUp(self):
        super().setUp()
        self.mv = Mietvertrag.objects.create(
            einheit=self.einheit, mieter=self.mieter, beginn=date(2026, 1, 1), kaltmiete=Decimal('500'),
        )

    def test_clean_nicht_monatserster(self):
        stufe = Mietstaffel(mietvertrag=self.mv, gueltig_ab=date(2027, 3, 15), kaltmiete=Decimal('600'))
        with self.assertRaises(ValidationError) as ctx:
            stufe.clean()
        self.assertIn('gueltig_ab', ctx.exception.message_dict)
        self.assertIn(FEHLERTEXT, ctx.exception.message_dict['gueltig_ab'][0])

    def test_full_clean_monatserster_ok(self):
        Mietstaffel(mietvertrag=self.mv, gueltig_ab=date(2027, 3, 1), kaltmiete=Decimal('600')).full_clean()

    def test_full_clean_nicht_monatserster_abgewiesen(self):
        with self.assertRaises(ValidationError):
            Mietstaffel(mietvertrag=self.mv, gueltig_ab=date(2027, 3, 2), kaltmiete=Decimal('600')).full_clean()


class StaffelApiTest(_Basis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user('sm-api', password='x'))

    def _post(self, staffeln):
        return self.client.post(URL, {
            'einheit': str(self.einheit.id), 'mieter': str(self.mieter.id),
            'beginn': '2026-01-01', 'kaltmiete': '500.00', 'staffeln': staffeln,
        }, format='json')

    def test_anlegen_nicht_monatserster_400(self):
        resp = self._post([{'gueltig_ab': '2027-03-15', 'kaltmiete': '600.00'}])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('staffeln', resp.data)
        self.assertIn(FEHLERTEXT, str(resp.data['staffeln']))
        self.assertEqual(Mietvertrag.objects.count(), 0)

    def test_anlegen_monatserster_201(self):
        resp = self._post([{'gueltig_ab': '2027-03-01', 'kaltmiete': '600.00'}])
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_aendern_nicht_monatserster_400(self):
        resp = self._post([{'gueltig_ab': '2027-03-01', 'kaltmiete': '600.00'}])
        mv_id = resp.data['id']
        resp = self.client.patch(
            f'{URL}{mv_id}/', {'staffeln': [{'gueltig_ab': '2027-04-10', 'kaltmiete': '700.00'}]}, format='json',
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(FEHLERTEXT, str(resp.data['staffeln']))
        self.assertEqual(
            list(Mietstaffel.objects.filter(mietvertrag_id=mv_id).values_list('gueltig_ab', flat=True)),
            [date(2027, 3, 1)],
        )


class StaffelWizardValidatorTest(SimpleTestCase):

    STEP1_ZH = {'objekt_typ': 'ZH', 'umsatzsteuer_pflichtig': True, 'versteuerung': 'ist'}
    STEP5 = {'einheiten': [{'wohnungsbezeichnung': 'WE01'}]}

    def _fehler(self, staffeln):
        eintrag = {'einheit_nr': 'WE01', 'person_id': 'kein-uuid', 'beginn': '2026-01-01',
                   'kaltmiete': '500', 'staffeln': staffeln}
        fehler = pruefe_schritt8_mietvertraege(self.STEP1_ZH, self.STEP5, {'vertraege': [eintrag]})
        return [f for f in fehler if 'Mieter existiert nicht' not in f]

    def test_nicht_monatserster_abgewiesen(self):
        fehler = self._fehler([{'gueltig_ab': '2027-03-15', 'kaltmiete': '600'}])
        self.assertTrue(any(FEHLERTEXT in f and '2027-03-15' in f for f in fehler), fehler)

    def test_monatserster_ok(self):
        self.assertEqual(self._fehler([{'gueltig_ab': '2027-03-01', 'kaltmiete': '600'}]), [])
