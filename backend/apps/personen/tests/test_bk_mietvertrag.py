"""Phase 6a: Mietvertrag-Felder der Betriebskostenabrechnung - Defaults, Vorschlag, Bestaetigung, Kostenarten, Sperr-Hook."""
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from apps.buchhaltung.models import BKKostenart
from apps.objekte.models import Einheit, Objekt
from apps.personen.models import Mietvertrag, Person
from apps.personen.services import bk_vertrag

URL = '/api/v1/mietvertraege/'
HOOK = 'apps.personen.services.bk_vertrag.ist_in_bk_abrechnung'


def _objekt(nr='BK001', typ='ZH'):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ, strasse='Teststr. 1', plz='60000', ort='Teststadt',
        verwaltung_seit=date(2020, 1, 1),
    )


def _einheit(objekt, nr='1', typ='Wohnung'):
    return Einheit.objects.create(objekt=objekt, einheit_nr=nr, einheit_typ=typ, lage='EG')


class BKVertragBasis(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user('bk-mv', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.objekt = _objekt()
        self.einheit = _einheit(self.objekt)
        self.mieter = Person.objects.create(person_typ='200', nachname='Mieter')

    def vertrag(self, einheit=None, **kw):
        return Mietvertrag.objects.create(
            einheit=einheit or self.einheit, mieter=self.mieter, beginn=date(2027, 1, 1), kaltmiete='500.00', **kw,
        )

    def daten(self, einheit=None, **kw):
        d = {'einheit': str((einheit or self.einheit).id), 'mieter': str(self.mieter.id), 'beginn': '2027-01-01', 'kaltmiete': '500.00'}
        d.update(kw)
        return d


class DefaultsUndVorschlagTest(BKVertragBasis):

    def test_defaults_konservativ(self):
        v = self.vertrag()
        self.assertEqual((v.mietverhaeltnis_art, v.bk_umlage_modell, v.bk_alle_betrkv), ('', 'keine', False))
        self.assertIsNone(v.mietverhaeltnis_art_bestaetigt_am)
        self.assertIsNone(v.mietverhaeltnis_art_bestaetigt_von)
        self.assertEqual(v.bk_kostenarten.count(), 0)

    def test_anlage_ueber_api_ohne_bk_felder_bleibt_unveraendert(self):
        r = self.client.post(URL, self.daten(), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual((r.data['mietverhaeltnis_art'], r.data['bk_umlage_modell'], r.data['bk_kostenarten']), ('', 'keine', []))
        self.assertIsNone(r.data['mietverhaeltnis_art_bestaetigt_am'])

    def test_vorschlag_aus_einheitentyp(self):
        erwartet = {'Wohnung': 'wohnraum', 'Gewerbe': 'gewerbe', 'Stellplatz': '', 'Sonstiges': ''}
        for i, (typ, art) in enumerate(erwartet.items()):
            v = self.vertrag(_einheit(self.objekt, f'T{i}', typ))
            self.assertEqual(bk_vertrag.mietverhaeltnis_art_vorschlag(v), art, typ)

    def test_vorschlag_in_der_api_nur_lesend(self):
        v = self.vertrag()
        self.assertEqual(self.client.get(f'{URL}{v.pk}/').data['mietverhaeltnis_art_vorschlag'], 'wohnraum')
        self.client.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art_vorschlag': 'gewerbe'}, format='json')
        v.refresh_from_db()
        self.assertEqual(v.mietverhaeltnis_art, '')

    def test_vorschlag_wird_nicht_automatisch_uebernommen(self):
        self.assertEqual(self.client.post(URL, self.daten(), format='json').data['mietverhaeltnis_art'], '')


class BestaetigungTest(BKVertragBasis):

    def test_bestaetigung_setzt_zeitstempel_und_benutzer(self):
        v = self.vertrag()
        r = self.client.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': 'wohnraum'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        v.refresh_from_db()
        self.assertEqual(v.mietverhaeltnis_art, 'wohnraum')
        self.assertIsNotNone(v.mietverhaeltnis_art_bestaetigt_am)
        self.assertEqual(v.mietverhaeltnis_art_bestaetigt_von, self.user)

    def test_nachweis_nicht_vom_client_setzbar(self):
        v = self.vertrag()
        andere = get_user_model().objects.create_user('anderer', password='x')
        self.client.patch(f'{URL}{v.pk}/', {
            'mietverhaeltnis_art_bestaetigt_am': '2020-01-01T00:00:00Z', 'mietverhaeltnis_art_bestaetigt_von': andere.pk,
        }, format='json')
        v.refresh_from_db()
        self.assertIsNone(v.mietverhaeltnis_art_bestaetigt_am)
        self.assertIsNone(v.mietverhaeltnis_art_bestaetigt_von)

    def test_anlage_mit_art_setzt_nachweis(self):
        r = self.client.post(URL, self.daten(mietverhaeltnis_art='gewerbe'), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        v = Mietvertrag.objects.get(pk=r.data['id'])
        self.assertEqual(v.mietverhaeltnis_art_bestaetigt_von, self.user)
        self.assertIsNotNone(v.mietverhaeltnis_art_bestaetigt_am)

    def test_unveraenderte_art_behaelt_den_ersten_nachweis(self):
        v = self.vertrag()
        self.client.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': 'wohnraum'}, format='json')
        v.refresh_from_db()
        erstmals = v.mietverhaeltnis_art_bestaetigt_am
        andere = get_user_model().objects.create_user('zweiter', password='x')
        c = APIClient()
        c.force_authenticate(andere)
        c.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': 'wohnraum', 'kaltmiete': '510.00'}, format='json')
        v.refresh_from_db()
        self.assertEqual(v.mietverhaeltnis_art_bestaetigt_am, erstmals)
        self.assertEqual(v.mietverhaeltnis_art_bestaetigt_von, self.user)

    def test_aenderung_der_art_setzt_neuen_nachweis(self):
        v = self.vertrag()
        self.client.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': 'wohnraum'}, format='json')
        andere = get_user_model().objects.create_user('zweiter', password='x')
        c = APIClient()
        c.force_authenticate(andere)
        c.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': 'gewerbe'}, format='json')
        v.refresh_from_db()
        self.assertEqual((v.mietverhaeltnis_art, v.mietverhaeltnis_art_bestaetigt_von), ('gewerbe', andere))

    def test_zuruecksetzen_loescht_nachweis(self):
        v = self.vertrag()
        self.client.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': 'wohnraum'}, format='json')
        self.client.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': ''}, format='json')
        v.refresh_from_db()
        self.assertEqual(v.mietverhaeltnis_art, '')
        self.assertIsNone(v.mietverhaeltnis_art_bestaetigt_am)
        self.assertIsNone(v.mietverhaeltnis_art_bestaetigt_von)

    def test_ungueltige_art_400(self):
        v = self.vertrag()
        self.assertEqual(self.client.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': 'privat'}, format='json').status_code, 400)

    def test_bestaetigungsfelder_rein(self):
        jetzt = mock.sentinel.jetzt
        self.assertEqual(bk_vertrag.bestaetigungsfelder('', None, 'wohnraum', 'u', jetzt),
                         {'mietverhaeltnis_art_bestaetigt_am': jetzt, 'mietverhaeltnis_art_bestaetigt_von': 'u'})
        self.assertEqual(bk_vertrag.bestaetigungsfelder('wohnraum', jetzt, 'wohnraum', 'u', jetzt), {})
        self.assertEqual(bk_vertrag.bestaetigungsfelder('wohnraum', jetzt, '', 'u', jetzt),
                         {'mietverhaeltnis_art_bestaetigt_am': None, 'mietverhaeltnis_art_bestaetigt_von': None})


class UmlageUndKostenartenTest(BKVertragBasis):

    def art(self, code):
        return BKKostenart.objects.get(code=code)

    def test_modell_und_betrkv_flag_schreiben(self):
        v = self.vertrag()
        r = self.client.patch(f'{URL}{v.pk}/', {'bk_umlage_modell': 'abrechnung', 'bk_alle_betrkv': True}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        v.refresh_from_db()
        self.assertEqual((v.bk_umlage_modell, v.bk_alle_betrkv), ('abrechnung', True))
        self.assertEqual(self.client.patch(f'{URL}{v.pk}/', {'bk_umlage_modell': 'irgendwas'}, format='json').status_code, 400)

    def test_kostenarten_schreiben_und_lesen(self):
        v = self.vertrag()
        ids = [str(self.art('hauswart').pk), str(self.art('aufzug').pk)]
        r = self.client.patch(f'{URL}{v.pk}/', {'bk_kostenarten': ids}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual({str(i) for i in self.client.get(f'{URL}{v.pk}/').data['bk_kostenarten']}, set(ids))

    def test_anlage_mit_kostenarten(self):
        r = self.client.post(URL, self.daten(bk_kostenarten=[str(self.art('hauswart').pk)], mietverhaeltnis_art='wohnraum'), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(Mietvertrag.objects.get(pk=r.data['id']).bk_kostenarten.count(), 1)

    def test_wohnraum_ohne_gewerbe_zusatzarten(self):
        v = self.vertrag()
        self.client.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': 'wohnraum'}, format='json')
        r = self.client.patch(f'{URL}{v.pk}/', {'bk_kostenarten': [str(self.art('verwaltung').pk)]}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('nur bei Gewerbe', r.data['bk_kostenarten'][0])

    def test_gewerbe_darf_zusatzarten(self):
        v = self.vertrag()
        r = self.client.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': 'gewerbe', 'bk_kostenarten': [str(self.art('verwaltung').pk)]}, format='json')
        self.assertEqual(r.status_code, 200, r.content)

    def test_wechsel_auf_wohnraum_mit_zusatzarten_400(self):
        v = self.vertrag()
        self.client.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': 'gewerbe', 'bk_kostenarten': [str(self.art('verwaltung').pk)]}, format='json')
        r = self.client.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': 'wohnraum'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('bk_kostenarten', r.data)

    def test_inaktive_kostenart_nicht_neu_waehlbar(self):
        BKKostenart.objects.filter(code='aufzug').update(aktiv=False)
        v = self.vertrag()
        r = self.client.patch(f'{URL}{v.pk}/', {'bk_kostenarten': [str(self.art('aufzug').pk)]}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_inaktive_bereits_gewaehlte_bleibt_erhalten(self):
        v = self.vertrag()
        v.bk_kostenarten.add(self.art('aufzug'))
        BKKostenart.objects.filter(code='aufzug').update(aktiv=False)
        r = self.client.patch(f'{URL}{v.pk}/', {'bk_kostenarten': [str(self.art('aufzug').pk)], 'bk_umlage_modell': 'abrechnung'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)


class SperrHookTest(BKVertragBasis):

    def test_hook_ist_in_6a_konstant_false(self):
        self.assertIs(bk_vertrag.ist_in_bk_abrechnung(self.vertrag()), False)

    def test_ohne_abrechnung_frei_aenderbar(self):
        v = self.vertrag()
        r = self.client.patch(f'{URL}{v.pk}/', {'bk_umlage_modell': 'abrechnung', 'mietverhaeltnis_art': 'wohnraum'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)

    def test_in_abrechnung_modell_und_art_gesperrt_400(self):
        v = self.vertrag(bk_umlage_modell='abrechnung', mietverhaeltnis_art='wohnraum')
        with mock.patch(HOOK, return_value=True):
            r = self.client.patch(f'{URL}{v.pk}/', {'bk_umlage_modell': 'pauschale'}, format='json')
            self.assertEqual(r.status_code, 400)
            self.assertIn('bk_umlage_modell', r.data)
            self.assertIn('Betriebskostenabrechnung', r.data['bk_umlage_modell'][0])
            r = self.client.patch(f'{URL}{v.pk}/', {'mietverhaeltnis_art': 'gewerbe'}, format='json')
            self.assertEqual(r.status_code, 400)
            self.assertIn('mietverhaeltnis_art', r.data)
        v.refresh_from_db()
        self.assertEqual((v.bk_umlage_modell, v.mietverhaeltnis_art), ('abrechnung', 'wohnraum'))

    def test_in_abrechnung_unveraenderte_werte_und_andere_felder_erlaubt(self):
        v = self.vertrag(bk_umlage_modell='abrechnung', mietverhaeltnis_art='wohnraum')
        with mock.patch(HOOK, return_value=True):
            r = self.client.patch(f'{URL}{v.pk}/', {'bk_umlage_modell': 'abrechnung', 'mietverhaeltnis_art': 'wohnraum', 'nebenkosten_vorauszahlung': '250.00'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)

    def test_in_abrechnung_alle_betrkv_gesperrt(self):
        v = self.vertrag(bk_umlage_modell='abrechnung')
        with mock.patch(HOOK, return_value=True):
            r = self.client.patch(f'{URL}{v.pk}/', {'bk_alle_betrkv': True}, format='json')
            self.assertEqual(r.status_code, 400)
            self.assertIn('bk_alle_betrkv', r.data)
            self.assertEqual(self.client.patch(f'{URL}{v.pk}/', {'bk_alle_betrkv': False}, format='json').status_code, 200)   # unveraendert
        v.refresh_from_db()
        self.assertFalse(v.bk_alle_betrkv)

    def test_in_abrechnung_kostenarten_gesperrt_gleiche_menge_erlaubt(self):
        v = self.vertrag(bk_umlage_modell='abrechnung')
        aufzug, hauswart = BKKostenart.objects.get(code='aufzug'), BKKostenart.objects.get(code='hauswart')
        v.bk_kostenarten.add(aufzug)
        with mock.patch(HOOK, return_value=True):
            for neu in ([str(aufzug.pk), str(hauswart.pk)], [str(hauswart.pk)], []):
                r = self.client.patch(f'{URL}{v.pk}/', {'bk_kostenarten': neu}, format='json')
                self.assertEqual(r.status_code, 400, neu)
                self.assertIn('Betriebskostenabrechnung', r.data['bk_kostenarten'][0])
            r = self.client.patch(f'{URL}{v.pk}/', {'bk_kostenarten': [str(aufzug.pk)], 'nebenkosten_vorauszahlung': '250.00'}, format='json')
            self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(list(v.bk_kostenarten.all()), [aufzug])

    def test_ohne_abrechnung_kostenarten_und_alle_betrkv_frei(self):
        v = self.vertrag(bk_umlage_modell='abrechnung')
        r = self.client.patch(f'{URL}{v.pk}/', {'bk_alle_betrkv': True, 'bk_kostenarten': [str(BKKostenart.objects.get(code='aufzug').pk)]}, format='json')
        self.assertEqual(r.status_code, 200, r.content)

    def test_admin_felder_in_abrechnung_schreibgeschuetzt(self):
        from django.contrib import admin as dj_admin
        from django.test import RequestFactory

        from apps.personen.admin import MietvertragAdmin

        v = self.vertrag(bk_umlage_modell='abrechnung')
        request = RequestFactory().get('/')
        request.user = self.user
        modell_admin = MietvertragAdmin(Mietvertrag, dj_admin.site)
        frei = modell_admin.get_readonly_fields(request, v)
        with mock.patch(HOOK, return_value=True):
            gesperrt = modell_admin.get_readonly_fields(request, v)
        for feld in ('bk_umlage_modell', 'mietverhaeltnis_art', 'bk_alle_betrkv', 'bk_kostenarten'):
            self.assertNotIn(feld, frei)
            self.assertIn(feld, gesperrt)

    def test_clean_wirft_bei_gesperrtem_vertrag(self):
        v = self.vertrag(bk_umlage_modell='abrechnung')
        v.bk_umlage_modell = 'keine'
        with mock.patch(HOOK, return_value=True), self.assertRaises(ValidationError) as ctx:
            v.clean()
        self.assertIn('bk_umlage_modell', ctx.exception.message_dict)

    def test_neuer_vertrag_nie_gesperrt(self):
        self.assertEqual(bk_vertrag.bk_sperrfehler(Mietvertrag(einheit=self.einheit, mieter=self.mieter, beginn=date(2027, 1, 1), kaltmiete=1)), {})


class AdminBestaetigungTest(BKVertragBasis):

    def test_admin_setzt_nachweis_bei_aenderung_der_art(self):
        from django.contrib import admin as dj_admin
        from django.test import RequestFactory

        from apps.personen.admin import MietvertragAdmin

        v = self.vertrag()
        v.mietverhaeltnis_art = 'gewerbe'
        request = RequestFactory().post('/')
        request.user = self.user
        request.session = {}
        request._messages = FallbackStorage(request)
        form = mock.Mock(changed_data=['mietverhaeltnis_art'], initial={'mietverhaeltnis_art': ''})
        MietvertragAdmin(Mietvertrag, dj_admin.site).save_model(request, v, form, True)
        v.refresh_from_db()
        self.assertEqual((v.mietverhaeltnis_art, v.mietverhaeltnis_art_bestaetigt_von), ('gewerbe', self.user))
        self.assertIsNotNone(v.mietverhaeltnis_art_bestaetigt_am)
