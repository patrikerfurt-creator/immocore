"""
Objektanlage-Wizard: Umsatzsteuer-Angaben (Mietbuchhaltung Stufe 1, Teilschritt C1).

ZH/SEV muessen die Steuerauswahl EXPLIZIT treffen (keine stille Default-Annahme),
WEG bleibt unveraendert (ohne Angabe gueltig, mit True ungueltig).
"""
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.objekte.models import Objekt
from apps.prozesse.models import Prozess
from apps.prozesse.validators import ObjektAnlageValidator, ermittle_steuerfelder
from apps.prozesse.views import ProzessViewSet

FEHLER_WAHL = 'Bitte wählen: Objekt mit Steuer oder ohne Steuer.'


class Step1SteuerValidatorTest(SimpleTestCase):

    def _validate(self, **data):
        return ObjektAnlageValidator().validate_step(1, data)

    def test_zh_ohne_angabe_fehler(self):
        self.assertIn(FEHLER_WAHL, self._validate(objekt_typ='ZH'))

    def test_sev_ohne_angabe_fehler(self):
        self.assertIn(FEHLER_WAHL, self._validate(objekt_typ='SEV'))

    def test_zh_mit_none_oder_nicht_bool_fehler(self):
        self.assertIn(FEHLER_WAHL, self._validate(objekt_typ='ZH', umsatzsteuer_pflichtig=None))
        self.assertIn(FEHLER_WAHL, self._validate(objekt_typ='ZH', umsatzsteuer_pflichtig='ja'))
        self.assertIn(FEHLER_WAHL, self._validate(objekt_typ='SEV', umsatzsteuer_pflichtig=0))

    def test_zh_mit_false_und_true_ok(self):
        self.assertEqual(self._validate(objekt_typ='ZH', umsatzsteuer_pflichtig=False), [])
        self.assertEqual(
            self._validate(objekt_typ='ZH', umsatzsteuer_pflichtig=True, versteuerung='soll'), [])
        self.assertEqual(self._validate(objekt_typ='SEV', umsatzsteuer_pflichtig=False), [])

    def test_weg_ohne_angabe_ok(self):
        self.assertEqual(self._validate(objekt_typ='WEG'), [])

    def test_weg_mit_false_ok(self):
        self.assertEqual(self._validate(objekt_typ='WEG', umsatzsteuer_pflichtig=False), [])

    def test_weg_mit_true_fehler(self):
        self.assertIn(
            'WEG-Objekte können nicht umsatzsteuerpflichtig sein.',
            self._validate(objekt_typ='WEG', umsatzsteuer_pflichtig=True),
        )

    def test_versteuerung_ungueltig_fehler(self):
        fehler = self._validate(objekt_typ='ZH', umsatzsteuer_pflichtig=True, versteuerung='xx')
        self.assertEqual(len(fehler), 1)
        self.assertIn('Versteuerungsart', fehler[0])

    def test_ermittle_steuerfelder(self):
        self.assertEqual(ermittle_steuerfelder({'objekt_typ': 'WEG'}), (False, 'ist'))
        self.assertEqual(
            ermittle_steuerfelder({'objekt_typ': 'WEG', 'umsatzsteuer_pflichtig': True,
                                   'versteuerung': 'soll'}), (False, 'ist'))
        self.assertEqual(
            ermittle_steuerfelder({'objekt_typ': 'ZH', 'umsatzsteuer_pflichtig': True,
                                   'versteuerung': 'soll'}), (True, 'soll'))
        self.assertEqual(
            ermittle_steuerfelder({'objekt_typ': 'ZH', 'umsatzsteuer_pflichtig': True}),
            (True, 'ist'))
        # Versteuerungsart ohne Steuer wird ignoriert
        self.assertEqual(
            ermittle_steuerfelder({'objekt_typ': 'SEV', 'umsatzsteuer_pflichtig': False,
                                   'versteuerung': 'soll'}), (False, 'ist'))


class AbschliessenSteuerTest(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='oa_steuer', password='x')

    def _prozess(self, objekt_typ, nummer, **step1_extra):
        return Prozess.objects.create(
            prozess_typ='objekt_anlegen',
            gestartet_von=self.user,
            steps_data={
                'objektnummer': nummer,
                '1': {'objekt_typ': objekt_typ, **step1_extra},
                '2': {
                    'bezeichnung': f'Test {objekt_typ}', 'strasse': 'Teststr. 1',
                    'plz': '60000', 'ort': 'Teststadt',
                    'verwaltung_seit': '2024-01-01', 'wirtschaftsjahr_start': 1,
                },
                '3': {'eingaenge': [{'bezeichnung': 'Eingang 1', 'ist_hauptadresse': True}]},
                '4': {'jahr': 2026},
                '5': {'einheiten': []},
                '6': {'bankkonten': [{'konto_typ': 'bewirtschaftung', 'bezeichnung': 'Bewirtschaftung'}]},
                '7': {'konten': []},
                '8': {'vertraege': []},
                '9': {'grenzen': [{'ab': 0, 'bis': 1000, 'freigeber': 1}]},
            },
        )

    def _abschliessen(self, prozess):
        request = APIRequestFactory().post(f'/api/prozesse/{prozess.id}/abschliessen/')
        force_authenticate(request, user=self.user)
        view = ProzessViewSet.as_view({'post': 'abschliessen'})
        return view(request, pk=str(prozess.id))

    def test_zh_mit_steuer_und_soll(self):
        p = self._prozess('ZH', '990101', umsatzsteuer_pflichtig=True, versteuerung='soll')
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        objekt = Objekt.objects.get(pk=response.data['objekt_id'])
        self.assertTrue(objekt.umsatzsteuer_pflichtig)
        self.assertEqual(objekt.versteuerung, 'soll')

    def test_zh_mit_steuer_ohne_versteuerungsart_default_ist(self):
        p = self._prozess('ZH', '990102', umsatzsteuer_pflichtig=True)
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        objekt = Objekt.objects.get(pk=response.data['objekt_id'])
        self.assertTrue(objekt.umsatzsteuer_pflichtig)
        self.assertEqual(objekt.versteuerung, 'ist')

    def test_zh_ohne_steuer_ignoriert_versteuerung(self):
        p = self._prozess('ZH', '990103', umsatzsteuer_pflichtig=False, versteuerung='soll')
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        objekt = Objekt.objects.get(pk=response.data['objekt_id'])
        self.assertFalse(objekt.umsatzsteuer_pflichtig)
        self.assertEqual(objekt.versteuerung, 'ist')

    def test_sev_ohne_steuer(self):
        p = self._prozess('SEV', '990104', umsatzsteuer_pflichtig=False)
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        objekt = Objekt.objects.get(pk=response.data['objekt_id'])
        self.assertFalse(objekt.umsatzsteuer_pflichtig)
        self.assertEqual(objekt.versteuerung, 'ist')

    def test_alter_zh_entwurf_ohne_steuerangabe_wird_abgewiesen(self):
        p = self._prozess('ZH', '990105')
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 400)
        self.assertIn(FEHLER_WAHL, response.data['errors'])
        self.assertFalse(Objekt.objects.filter(objektnummer='990105').exists())
        p.refresh_from_db()
        self.assertEqual(p.status, 'aktiv')

    def test_weg_unveraendert_ohne_steuer(self):
        p = self._prozess('WEG', '990106')
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        objekt = Objekt.objects.get(pk=response.data['objekt_id'])
        self.assertFalse(objekt.umsatzsteuer_pflichtig)
        self.assertEqual(objekt.versteuerung, 'ist')

    def test_weg_mit_true_wird_abgewiesen(self):
        p = self._prozess('WEG', '990107', umsatzsteuer_pflichtig=True)
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Objekt.objects.filter(objektnummer='990107').exists())

    def test_step_patch_lehnt_zh_ohne_angabe_ab(self):
        p = self._prozess('ZH', '990108')
        request = APIRequestFactory().patch(
            f'/api/prozesse/{p.id}/step/1/', {'daten': {'objekt_typ': 'ZH'}}, format='json')
        force_authenticate(request, user=self.user)
        view = ProzessViewSet.as_view({'patch': 'step'})
        response = view(request, pk=str(p.id), nr='1')
        self.assertEqual(response.status_code, 400)
        self.assertIn(FEHLER_WAHL, response.data['errors'])
