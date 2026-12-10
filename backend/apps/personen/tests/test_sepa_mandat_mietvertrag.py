"""Stufe 4c-1: Mieter-Mandat (``SEPAMandat.mietvertrag``) und N3-Abgrenzung.

Deckt ab: Constraints, ``clean()``, ``mandat_fuer_mietvertrag`` /
``mandate_fuer_mietvertraege`` (J6: kein Sammelmandat-/Legacy-Rueckfall),
N3-Regression (Mieter-Mandat darf nie als Sammelmandat/Legacy fuer WEG-Hausgeld
gelten) und die Mandat-Verwaltung ueber ``/api/v1/sepa-mandate/`` sowie die
Anzeigefelder am Mietvertrag.
"""
from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from apps.objekte.models import Einheit, Objekt
from apps.personen.models import EigentumsVerhaeltnis, Mietvertrag, Person, SEPAMandat
from apps.personen.services.sepa_mandat import (
    mandat_fuer_ev, mandat_fuer_mietvertrag, mandate_fuer_evs,
    mandate_fuer_mietvertraege, sammelmandat_fuer_person,
)
from apps.portal.tests.basis import (
    erstelle_eigentuemer, erstelle_einheit, erstelle_objekt, verknuepfe,
)

IBAN = 'DE02120300000000202051'


def _mietvertrag(mieter, nr='ZH001', einheit_nr='1'):
    objekt, _ = Objekt.objects.get_or_create(
        objektnummer=nr, defaults=dict(
            bezeichnung=f'Obj {nr}', objekt_typ='ZH', strasse='Teststr. 1',
            plz='60000', ort='Teststadt', verwaltung_seit=date(2020, 1, 1),
        ),
    )
    einheit = Einheit.objects.create(
        objekt=objekt, einheit_nr=einheit_nr, einheit_typ='Gewerbe', lage='EG',
    )
    return Mietvertrag.objects.create(
        einheit=einheit, mieter=mieter, beginn=date(2024, 1, 1), kaltmiete=500,
    )


def _mandat(referenz, person=None, ev=None, mietvertrag=None, aktiv=True,
            unterzeichnet=date(2026, 1, 1)):
    return SEPAMandat.objects.create(
        mandatsreferenz=referenz, iban=IBAN, unterzeichnet_am=unterzeichnet,
        aktiv=aktiv, person=person, eigentumsverhaeltnis=ev, mietvertrag=mietvertrag,
    )


def _mieter(name='Mieter', nr=None):
    return Person.objects.create(person_typ='200', nachname=name, personennummer=nr or f'PM-{name}')


def _lade(*evs):
    by_id = {
        e.id: e for e in EigentumsVerhaeltnis.objects.select_related('person').filter(
            id__in=[e.id for e in evs])
    }
    return [by_id[e.id] for e in evs]


class MietermandatConstraintTest(TestCase):

    def setUp(self):
        self.mieter = _mieter()
        self.mv = _mietvertrag(self.mieter)

    def test_mietermandat_anlegen(self):
        m = _mandat('MM-1', person=self.mieter, mietvertrag=self.mv)
        self.assertEqual(m.mietvertrag_id, self.mv.id)
        self.assertTrue(m.ist_mietermandat)
        self.assertFalse(m.ist_sammelmandat)

    def test_nicht_zugleich_ev_und_mietvertrag(self):
        eig = erstelle_eigentuemer()
        ev = verknuepfe(eig, erstelle_einheit(erstelle_objekt()))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                _mandat('MM-X', person=self.mieter, ev=ev, mietvertrag=self.mv)

    def test_mietvertrag_braucht_person(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                _mandat('MM-OHNE', person=None, mietvertrag=self.mv)

    def test_zweites_aktives_mandat_je_vertrag_verboten(self):
        _mandat('MM-A', person=self.mieter, mietvertrag=self.mv)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                _mandat('MM-B', person=self.mieter, mietvertrag=self.mv)

    def test_inaktive_duplikate_erlaubt(self):
        _mandat('MM-A', person=self.mieter, mietvertrag=self.mv)
        _mandat('MM-B', person=self.mieter, mietvertrag=self.mv, aktiv=False)
        _mandat('MM-C', person=self.mieter, mietvertrag=self.mv, aktiv=False)
        self.assertEqual(SEPAMandat.objects.filter(mietvertrag=self.mv).count(), 3)

    def test_je_vertrag_ein_aktives_mandat_auch_bei_mehreren_vertraegen(self):
        mv2 = _mietvertrag(self.mieter, einheit_nr='2')
        _mandat('MM-A', person=self.mieter, mietvertrag=self.mv)
        _mandat('MM-B', person=self.mieter, mietvertrag=mv2)
        self.assertEqual(SEPAMandat.objects.filter(aktiv=True).count(), 2)

    def test_mietermandat_verletzt_sammelmandat_constraint_nicht(self):
        """Sammelmandat + zwei Mieter-Mandate derselben Person nebeneinander."""
        mv2 = _mietvertrag(self.mieter, einheit_nr='2')
        _mandat('SAMMEL', person=self.mieter)
        _mandat('MM-A', person=self.mieter, mietvertrag=self.mv)
        _mandat('MM-B', person=self.mieter, mietvertrag=mv2)
        self.assertEqual(SEPAMandat.objects.filter(aktiv=True, person=self.mieter).count(), 3)
        # ... und das Sammelmandat-Constraint gilt weiterhin
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                _mandat('SAMMEL-2', person=self.mieter)

    def test_mietvertrag_mit_mandat_nicht_loeschbar(self):
        from django.db.models import ProtectedError
        _mandat('MM-A', person=self.mieter, mietvertrag=self.mv)
        with self.assertRaises(ProtectedError):
            self.mv.delete()


class MietermandatCleanTest(TestCase):

    def setUp(self):
        self.mieter = _mieter()
        self.fremd = _mieter('Fremd')
        self.mv = _mietvertrag(self.mieter)

    def test_mieter_passt(self):
        SEPAMandat(
            mandatsreferenz='C-1', iban=IBAN, unterzeichnet_am=date(2026, 1, 1),
            person=self.mieter, mietvertrag=self.mv,
        ).clean()

    def test_fremde_person_abgelehnt(self):
        with self.assertRaises(ValidationError) as ctx:
            SEPAMandat(
                mandatsreferenz='C-2', iban=IBAN, unterzeichnet_am=date(2026, 1, 1),
                person=self.fremd, mietvertrag=self.mv,
            ).clean()
        self.assertIn('person', ctx.exception.message_dict)

    def test_ohne_person_abgelehnt(self):
        with self.assertRaises(ValidationError):
            SEPAMandat(
                mandatsreferenz='C-3', iban=IBAN, unterzeichnet_am=date(2026, 1, 1),
                mietvertrag=self.mv,
            ).clean()

    def test_ev_und_mietvertrag_abgelehnt(self):
        ev = verknuepfe(erstelle_eigentuemer(), erstelle_einheit(erstelle_objekt()))
        with self.assertRaises(ValidationError):
            SEPAMandat(
                mandatsreferenz='C-4', iban=IBAN, unterzeichnet_am=date(2026, 1, 1),
                person=self.mieter, eigentumsverhaeltnis=ev, mietvertrag=self.mv,
            ).clean()

    def test_mandat_ohne_mietvertrag_unberuehrt(self):
        SEPAMandat(
            mandatsreferenz='C-5', iban=IBAN, unterzeichnet_am=date(2026, 1, 1),
            person=self.fremd,
        ).clean()


class MandatFuerMietvertragTest(TestCase):

    def setUp(self):
        self.mieter = _mieter()
        self.mv = _mietvertrag(self.mieter)
        self.mv2 = _mietvertrag(self.mieter, einheit_nr='2')

    def test_aktives_mandat(self):
        m = _mandat('R-1', person=self.mieter, mietvertrag=self.mv)
        self.assertEqual(mandat_fuer_mietvertrag(self.mv), m)

    def test_inaktives_mandat_none(self):
        _mandat('R-1', person=self.mieter, mietvertrag=self.mv, aktiv=False)
        self.assertIsNone(mandat_fuer_mietvertrag(self.mv))

    def test_kein_mandat_none(self):
        self.assertIsNone(mandat_fuer_mietvertrag(self.mv))

    def test_inaktives_und_aktives_liefert_aktives(self):
        _mandat('R-ALT', person=self.mieter, mietvertrag=self.mv, aktiv=False)
        neu = _mandat('R-NEU', person=self.mieter, mietvertrag=self.mv)
        self.assertEqual(mandat_fuer_mietvertrag(self.mv), neu)

    def test_kein_sammelmandat_rueckfall(self):
        _mandat('SAMMEL', person=self.mieter)
        self.assertIsNone(mandat_fuer_mietvertrag(self.mv))

    def test_kein_legacy_rueckfall(self):
        legacy = _mandat('LEGACY', person=self.mieter)
        self.mieter.sepa_mandat = legacy
        self.mieter.save(update_fields=['sepa_mandat'])
        self.assertIsNone(mandat_fuer_mietvertrag(self.mv))

    def test_mandat_eines_anderen_vertrags_zaehlt_nicht(self):
        _mandat('R-2', person=self.mieter, mietvertrag=self.mv2)
        self.assertIsNone(mandat_fuer_mietvertrag(self.mv))

    def test_stichtag_vor_unterzeichnung(self):
        m = _mandat('R-1', person=self.mieter, mietvertrag=self.mv,
                    unterzeichnet=date(2026, 3, 1))
        self.assertIsNone(mandat_fuer_mietvertrag(self.mv, stichtag=date(2026, 2, 28)))
        self.assertEqual(mandat_fuer_mietvertrag(self.mv, stichtag=date(2026, 3, 1)), m)
        self.assertEqual(mandat_fuer_mietvertrag(self.mv), m)

    def test_batch_ohne_n_plus_1(self):
        m1 = _mandat('B-1', person=self.mieter, mietvertrag=self.mv)
        mv3 = _mietvertrag(self.mieter, einheit_nr='3')
        _mandat('B-3', person=self.mieter, mietvertrag=mv3, aktiv=False)
        with self.assertNumQueries(1):
            ergebnis = mandate_fuer_mietvertraege([self.mv, self.mv2, mv3])
        self.assertEqual(ergebnis, {self.mv.id: m1, self.mv2.id: None, mv3.id: None})

    def test_batch_leer(self):
        self.assertEqual(mandate_fuer_mietvertraege([]), {})


class N3RegressionTest(TestCase):
    """Ein Mieter-Mandat darf nie fuer WEG-Hausgeld aufgeloest werden."""

    def setUp(self):
        self.person = erstelle_eigentuemer()
        self.ev = verknuepfe(self.person, erstelle_einheit(erstelle_objekt()))
        # Dieselbe Person mietet zusaetzlich eine Gewerbeeinheit.
        self.mv = _mietvertrag(self.person)
        self.mieter_mandat = _mandat('N3-MIETER', person=self.person, mietvertrag=self.mv)

    def test_mandate_fuer_evs_ignoriert_mietermandat(self):
        ev, = _lade(self.ev)
        self.assertIsNone(mandate_fuer_evs([ev])[ev.id])

    def test_mandat_fuer_ev_ignoriert_mietermandat(self):
        ev, = _lade(self.ev)
        self.assertIsNone(mandat_fuer_ev(ev))

    def test_sammelmandat_fuer_person_ignoriert_mietermandat(self):
        self.assertIsNone(sammelmandat_fuer_person(self.person))

    def test_ev_nimmt_echtes_sammelmandat_nicht_das_mietermandat(self):
        sammel = _mandat('N3-SAMMEL', person=self.person)
        ev, = _lade(self.ev)
        self.assertEqual(mandat_fuer_ev(ev), sammel)
        self.assertEqual(sammelmandat_fuer_person(self.person), sammel)

    def test_legacy_verweis_auf_mietermandat_wird_ignoriert(self):
        self.person.sepa_mandat = self.mieter_mandat
        self.person.save(update_fields=['sepa_mandat'])
        self.person.refresh_from_db()
        ev, = _lade(self.ev)
        self.assertIsNone(mandat_fuer_ev(ev))
        self.assertIsNone(sammelmandat_fuer_person(self.person))

    def test_mietermandat_loest_sammelmandat_constraint_nicht_aus(self):
        """Echtes Sammelmandat darf neben dem Mieter-Mandat angelegt werden."""
        _mandat('N3-SAMMEL', person=self.person)
        self.assertEqual(SEPAMandat.objects.filter(aktiv=True, person=self.person).count(), 2)

    def test_mietermandat_ist_kein_sammelmandat(self):
        self.assertFalse(self.mieter_mandat.ist_sammelmandat)


class MandatApiTest(TestCase):
    URL = '/api/v1/sepa-mandate/'

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user('mm-api', password='x'))
        self.mieter = _mieter()
        self.mv = _mietvertrag(self.mieter)

    def _daten(self, **kw):
        daten = {
            'mandatsreferenz': 'API-1', 'iban': IBAN, 'unterzeichnet_am': '2026-01-01',
            'person': str(self.mieter.id), 'mietvertrag': str(self.mv.id),
        }
        daten.update(kw)
        return daten

    def test_anlegen(self):
        resp = self.client.post(self.URL, self._daten(), format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data['mietvertrag'], self.mv.id)
        self.assertEqual(mandat_fuer_mietvertrag(self.mv).mandatsreferenz, 'API-1')

    def test_fremde_person_400(self):
        fremd = _mieter('Fremd')
        resp = self.client.post(self.URL, self._daten(person=str(fremd.id)), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('person', resp.data)

    def test_ohne_person_400(self):
        daten = self._daten()
        del daten['person']
        resp = self.client.post(self.URL, daten, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_zugleich_ev_400(self):
        ev = verknuepfe(erstelle_eigentuemer(), erstelle_einheit(erstelle_objekt()))
        resp = self.client.post(
            self.URL, self._daten(eigentumsverhaeltnis=str(ev.id)), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SEPAMandat.objects.count(), 0)

    def test_zweites_aktives_400_nicht_500(self):
        _mandat('API-0', person=self.mieter, mietvertrag=self.mv)
        resp = self.client.post(self.URL, self._daten(), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('mietvertrag', resp.data)

    def test_zweites_inaktives_erlaubt(self):
        _mandat('API-0', person=self.mieter, mietvertrag=self.mv)
        resp = self.client.post(self.URL, self._daten(aktiv=False), format='json')
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_deaktivieren_und_neu_anlegen(self):
        m = _mandat('API-0', person=self.mieter, mietvertrag=self.mv)
        resp = self.client.patch(f'{self.URL}{m.id}/', {'aktiv': False}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNone(mandat_fuer_mietvertrag(self.mv))
        resp = self.client.post(self.URL, self._daten(mandatsreferenz='API-2'), format='json')
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_reaktivieren_bei_vorhandenem_aktiven_400(self):
        alt = _mandat('API-0', person=self.mieter, mietvertrag=self.mv, aktiv=False)
        _mandat('API-1', person=self.mieter, mietvertrag=self.mv)
        resp = self.client.patch(f'{self.URL}{alt.id}/', {'aktiv': True}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_mietvertrag_nur_bei_anlage(self):
        mv2 = _mietvertrag(self.mieter, einheit_nr='2')
        m = _mandat('API-0', person=self.mieter, mietvertrag=self.mv)
        resp = self.client.patch(f'{self.URL}{m.id}/', {'mietvertrag': str(mv2.id)}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        # auch ein bestehendes Sammelmandat wird nicht nachtraeglich zum Mieter-Mandat
        sammel = _mandat('API-S', person=self.mieter)
        resp = self.client.patch(f'{self.URL}{sammel.id}/', {'mietvertrag': str(mv2.id)}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_person_wechsel_am_mietermandat_400(self):
        fremd = _mieter('Fremd')
        m = _mandat('API-0', person=self.mieter, mietvertrag=self.mv)
        resp = self.client.patch(f'{self.URL}{m.id}/', {'person': str(fremd.id)}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_bestehende_ev_und_sammelmandate_unveraendert(self):
        resp = self.client.post(self.URL, {
            'mandatsreferenz': 'S-1', 'iban': IBAN, 'unterzeichnet_am': '2026-01-01',
            'person': str(self.mieter.id),
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(resp.data['mietvertrag'])

    def test_filter_mietvertrag(self):
        mv2 = _mietvertrag(self.mieter, einheit_nr='2')
        _mandat('F-1', person=self.mieter, mietvertrag=self.mv)
        _mandat('F-2', person=self.mieter, mietvertrag=mv2)
        _mandat('F-S', person=self.mieter)
        resp = self.client.get(self.URL, {'mietvertrag': str(self.mv.id)})
        self.assertEqual(resp.status_code, 200)
        daten = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual([m['mandatsreferenz'] for m in daten], ['F-1'])


class MietvertragSerializerMandatTest(TestCase):
    URL = '/api/v1/mietvertraege/'

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user('mv-mm', password='x'))
        self.mieter = _mieter()
        self.mv = _mietvertrag(self.mieter)

    def test_ohne_mandat(self):
        resp = self.client.get(f'{self.URL}{self.mv.id}/')
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data['sepa_mandat_aktiv'])
        self.assertIsNone(resp.data['sepa_mandat'])

    def test_mit_aktivem_mandat_maskiert(self):
        _mandat('MV-1', person=self.mieter, mietvertrag=self.mv)
        resp = self.client.get(f'{self.URL}{self.mv.id}/')
        self.assertTrue(resp.data['sepa_mandat_aktiv'])
        info = resp.data['sepa_mandat']
        self.assertEqual(info['mandatsreferenz'], 'MV-1')
        self.assertNotIn(IBAN[8:12], info['iban_maskiert'])
        self.assertTrue(info['iban_maskiert'].startswith('DE02'))

    def test_inaktives_mandat_zaehlt_nicht(self):
        _mandat('MV-1', person=self.mieter, mietvertrag=self.mv, aktiv=False)
        resp = self.client.get(f'{self.URL}{self.mv.id}/')
        self.assertFalse(resp.data['sepa_mandat_aktiv'])

    def test_liste_ohne_n_plus_1_je_mandat(self):
        def abfragen():
            from django.db import connection
            from django.test.utils import CaptureQueriesContext
            with CaptureQueriesContext(connection) as ctx:
                resp = self.client.get(self.URL)
            self.assertEqual(resp.status_code, 200)
            return len(ctx)

        for i in range(2, 5):
            _mandat(f'L-{i}', person=self.mieter, mietvertrag=_mietvertrag(self.mieter, einheit_nr=str(i)))
        mit_drei = abfragen()
        for i in range(5, 8):
            _mandat(f'L-{i}', person=self.mieter, mietvertrag=_mietvertrag(self.mieter, einheit_nr=str(i)))
        self.assertEqual(abfragen(), mit_drei)
