"""Phase 6a: Personenzahl-Historie je Mietvertrag - tagegenau, Luecken, Eindeutigkeit, REST, Sperr-Hook."""
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from apps.objekte.models import Einheit, Objekt
from apps.personen.models import Mietvertrag, MietvertragPersonen, Person
from apps.personen.services import mietvertrag_personen as service

URL = '/api/v1/mietvertrag-personen/'
HOOK = 'apps.personen.services.bk_vertrag.ist_in_bk_abrechnung'


class PersonenBasis(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user('bk-pers', password='x'))
        objekt = Objekt.objects.create(
            bezeichnung='Obj', objektnummer='BP001', objekt_typ='ZH', strasse='S 1', plz='60000', ort='O', verwaltung_seit=date(2020, 1, 1),
        )
        einheit = Einheit.objects.create(objekt=objekt, einheit_nr='1', einheit_typ='Wohnung', lage='EG')
        self.vertrag = Mietvertrag.objects.create(
            einheit=einheit, mieter=Person.objects.create(person_typ='200', nachname='M'), beginn=date(2027, 1, 1), kaltmiete='500.00',
        )

    def eintrag(self, ab, anzahl, vertrag=None):
        return MietvertragPersonen.objects.create(vertrag=vertrag or self.vertrag, gueltig_ab=ab, anzahl=anzahl)


class PersonenAmTest(PersonenBasis):

    def test_ohne_eintraege_null(self):
        self.assertEqual(service.personen_am(self.vertrag, date(2027, 6, 1)), 0)

    def test_vor_erstem_eintrag_null_ab_dem_tag_gueltig(self):
        self.eintrag(date(2027, 3, 1), 2)
        self.assertEqual(service.personen_am(self.vertrag, date(2027, 2, 28)), 0)
        self.assertEqual(service.personen_am(self.vertrag, date(2027, 3, 1)), 2)
        self.assertEqual(service.personen_am(self.vertrag, date(2030, 1, 1)), 2)

    def test_mehrere_eintraege(self):
        self.eintrag(date(2027, 1, 1), 2)
        self.eintrag(date(2027, 7, 1), 3)
        self.eintrag(date(2027, 10, 1), 0)
        self.assertEqual([service.personen_am(self.vertrag, d) for d in (date(2027, 6, 30), date(2027, 7, 1), date(2027, 9, 30), date(2027, 10, 1))], [2, 3, 3, 0])


class PersonenTageTest(PersonenBasis):

    def test_konstante_personenzahl(self):
        self.eintrag(date(2027, 1, 1), 2)
        self.assertEqual(service.personen_tage(self.vertrag, date(2027, 1, 1), date(2027, 12, 31)), 2 * 365)

    def test_ein_tag_inklusive(self):
        self.eintrag(date(2027, 1, 1), 3)
        self.assertEqual(service.personen_tage(self.vertrag, date(2027, 5, 5), date(2027, 5, 5)), 3)

    def test_wechsel_mitten_im_zeitraum_tagegenau(self):
        self.eintrag(date(2027, 1, 1), 2)
        self.eintrag(date(2027, 7, 1), 4)            # 181 Tage 2 Personen (1.1.-30.6.), 184 Tage 4 Personen
        self.assertEqual(service.personen_tage(self.vertrag, date(2027, 1, 1), date(2027, 12, 31)), 2 * 181 + 4 * 184)

    def test_zeitraum_beginnt_mitten_in_einem_abschnitt(self):
        self.eintrag(date(2027, 1, 1), 2)
        self.eintrag(date(2027, 7, 1), 4)
        self.assertEqual(service.personen_tage(self.vertrag, date(2027, 6, 15), date(2027, 7, 14)), 2 * 16 + 4 * 14)

    def test_zeitraum_vor_allen_eintraegen_null(self):
        self.eintrag(date(2027, 7, 1), 2)
        self.assertEqual(service.personen_tage(self.vertrag, date(2027, 1, 1), date(2027, 6, 30)), 0)

    def test_luecke_vor_erstem_eintrag_zaehlt_null_und_wird_gemeldet(self):
        self.eintrag(date(2027, 4, 1), 2)             # 1.1.-31.3. = 90 Tage ohne Angabe
        self.assertEqual(service.personen_tage(self.vertrag, date(2027, 1, 1), date(2027, 12, 31)), 2 * 275)
        self.assertEqual(service.personen_tage_ohne_angabe(self.vertrag, date(2027, 1, 1), date(2027, 12, 31)), 90)

    def test_ohne_angabe_randfaelle(self):
        self.assertEqual(service.personen_tage_ohne_angabe(self.vertrag, date(2027, 1, 1), date(2027, 1, 10)), 10)     # keine Eintraege
        self.eintrag(date(2027, 1, 1), 2)
        self.assertEqual(service.personen_tage_ohne_angabe(self.vertrag, date(2027, 1, 1), date(2027, 12, 31)), 0)
        self.assertEqual(service.personen_tage_ohne_angabe(self.vertrag, date(2027, 5, 1), date(2027, 5, 2)), 0)

    def test_ohne_angabe_zeitraum_endet_vor_erstem_eintrag(self):
        self.eintrag(date(2027, 7, 1), 2)
        self.assertEqual(service.personen_tage_ohne_angabe(self.vertrag, date(2027, 1, 1), date(2027, 1, 31)), 31)

    def test_schaltjahr(self):
        self.eintrag(date(2028, 1, 1), 1)
        self.assertEqual(service.personen_tage(self.vertrag, date(2028, 1, 1), date(2028, 12, 31)), 366)

    def test_summe_der_teilzeitraeume_gleich_gesamt(self):
        self.eintrag(date(2027, 1, 1), 2)
        self.eintrag(date(2027, 4, 15), 3)
        self.eintrag(date(2027, 9, 1), 1)
        gesamt = service.personen_tage(self.vertrag, date(2027, 1, 1), date(2027, 12, 31))
        teile = (service.personen_tage(self.vertrag, date(2027, 1, 1), date(2027, 6, 14))
                 + service.personen_tage(self.vertrag, date(2027, 6, 15), date(2027, 12, 31)))
        self.assertEqual(gesamt, teile)

    def test_ende_vor_beginn_wird_abgelehnt(self):
        with self.assertRaises(ValueError):
            service.personen_tage(self.vertrag, date(2027, 2, 1), date(2027, 1, 1))

    def test_nutzt_prefetch_ohne_zusatzabfragen(self):
        self.eintrag(date(2027, 1, 1), 2)
        v = Mietvertrag.objects.prefetch_related('personenzahlen').get(pk=self.vertrag.pk)
        with self.assertNumQueries(0):
            service.personen_tage(v, date(2027, 1, 1), date(2027, 3, 31))


class PersonenModellTest(PersonenBasis):

    def test_unique_vertrag_datum(self):
        self.eintrag(date(2027, 1, 1), 2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.eintrag(date(2027, 1, 1), 3)

    def test_negative_anzahl_nicht_speicherbar(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietvertragPersonen.objects.create(vertrag=self.vertrag, gueltig_ab=date(2027, 1, 1), anzahl=-1)

    def test_null_personen_erlaubt(self):
        self.assertEqual(self.eintrag(date(2027, 1, 1), 0).anzahl, 0)

    def test_service_doppelt_und_negativ_deutsch(self):
        service.personenzahl_eintrag_anlegen(self.vertrag, date(2027, 1, 1), 2)
        with self.assertRaises(ValidationError) as ctx:
            service.personenzahl_eintrag_anlegen(self.vertrag, date(2027, 1, 1), 3)
        self.assertIn('bereits einen Eintrag', ctx.exception.messages[0])
        with self.assertRaises(ValidationError):
            service.personenzahl_eintrag_anlegen(self.vertrag, date(2027, 2, 1), -1)
        self.assertEqual(MietvertragPersonen.objects.count(), 1)

    def test_vertrag_loeschen_loescht_historie(self):
        self.eintrag(date(2027, 1, 1), 2)
        self.vertrag.delete()
        self.assertFalse(MietvertragPersonen.objects.exists())


class PersonenApiTest(PersonenBasis):

    def test_anlegen_liste_loeschen(self):
        r = self.client.post(URL, {'vertrag': str(self.vertrag.pk), 'gueltig_ab': '2027-01-01', 'anzahl': 2}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.client.post(URL, {'vertrag': str(self.vertrag.pk), 'gueltig_ab': '2027-07-01', 'anzahl': 3}, format='json')
        liste = self.client.get(URL, {'mietvertrag': str(self.vertrag.pk)})
        self.assertEqual([(e['gueltig_ab'], e['anzahl']) for e in liste.data], [('2027-01-01', 2), ('2027-07-01', 3)])
        self.assertEqual(self.client.delete(f'{URL}{r.data["id"]}/').status_code, 204)
        self.assertEqual(MietvertragPersonen.objects.count(), 1)

    def test_doppeltes_datum_400(self):
        self.eintrag(date(2027, 1, 1), 2)
        r = self.client.post(URL, {'vertrag': str(self.vertrag.pk), 'gueltig_ab': '2027-01-01', 'anzahl': 3}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('bereits einen Eintrag', r.data['error'])

    def test_negative_anzahl_400(self):
        r = self.client.post(URL, {'vertrag': str(self.vertrag.pk), 'gueltig_ab': '2027-01-01', 'anzahl': -2}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_gesperrt_in_abrechnung(self):
        e = self.eintrag(date(2027, 1, 1), 2)
        with mock.patch(HOOK, return_value=True):
            r = self.client.post(URL, {'vertrag': str(self.vertrag.pk), 'gueltig_ab': '2027-07-01', 'anzahl': 3}, format='json')
            self.assertEqual(r.status_code, 400)
            self.assertIn('Betriebskostenabrechnung', r.data['error'])
            self.assertEqual(self.client.delete(f'{URL}{e.pk}/').status_code, 400)
        self.assertEqual(MietvertragPersonen.objects.count(), 1)

    def test_hook_ist_6a_false_nichts_gesperrt(self):
        e = self.eintrag(date(2027, 1, 1), 2)
        self.assertEqual(self.client.delete(f'{URL}{e.pk}/').status_code, 204)

    def test_filter_ungueltige_id_leer_statt_500(self):
        self.eintrag(date(2027, 1, 1), 2)
        r = self.client.get(URL, {'mietvertrag': 'kein-uuid'})
        self.assertEqual(r.status_code, 200)

    def test_unauthentifiziert_401(self):
        self.assertEqual(APIClient().get(URL).status_code, 401)

    def test_kein_update_ueber_api(self):
        e = self.eintrag(date(2027, 1, 1), 2)
        self.assertEqual(self.client.patch(f'{URL}{e.pk}/', {'anzahl': 5}, format='json').status_code, 405)
