"""Stufe 4f-9a: REST der Auto-Buchung - Moduswechsel (aus <-> probelauf; scharf nur Superuser mit Voraussetzungen: siehe 9b), Protokoll, Status, „Lauf jetzt“,
read-only Entscheide/Laeufe, Objekt-PATCH kann den Modus nicht aendern.
"""
from datetime import date

from django.test import override_settings
from rest_framework.test import APIClient

from apps.buchhaltung.models import MietAutobuchungEinstellungsprotokoll, MietAutobuchungEntscheid, MietAutobuchungLauf
from apps.buchhaltung.tests.miet_autobuchung_hilfen import AutobuchungBasis, D, svc
from apps.objekte.models import Objekt

BASIS = '/api/v1/'


class ApiBasis(AutobuchungBasis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def url(self, objekt=None, suffix=''):
        return f'{BASIS}objekte/{(objekt or self.objekt).pk}/miet-autobuchung/{suffix}'

    def ausschalten_ohne_protokoll(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_modus='aus', miet_autobuchung_seit=None)
        self.objekt.refresh_from_db()


class ModuswechselTest(ApiBasis):

    def test_aus_nach_probelauf_mit_bestaetigung_setzt_seit_und_protokolliert(self):
        self.ausschalten_ohne_protokoll()
        resp = self.client.post(self.url(), {'modus': 'probelauf', 'bestaetigung': True, 'begruendung': 'Test auf Dev'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'probelauf')
        self.assertIsNotNone(self.objekt.miet_autobuchung_seit)
        p = MietAutobuchungEinstellungsprotokoll.objects.get()
        self.assertEqual((p.objekt_id, p.modus_alt, p.modus_neu, p.geaendert_von_id, p.begruendung),
                         (self.objekt.pk, 'aus', 'probelauf', self.user.pk, 'Test auf Dev'))
        self.assertEqual(resp.json()['modus'], 'probelauf')
        self.assertEqual(resp.json()['protokoll'][0]['modus_neu'], 'probelauf')

    def test_einschalten_braucht_bestaetigung_und_begruendung(self):
        self.ausschalten_ohne_protokoll()
        for body in ({'modus': 'probelauf'}, {'modus': 'probelauf', 'bestaetigung': True},
                     {'modus': 'probelauf', 'bestaetigung': False, 'begruendung': 'x'},
                     {'modus': 'probelauf', 'bestaetigung': 'true', 'begruendung': 'x'},
                     {'modus': 'probelauf', 'bestaetigung': True, 'begruendung': '  '}):
            resp = self.client.post(self.url(), body, format='json')
            self.assertEqual(resp.status_code, 400, (body, resp.content))
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'aus')
        self.assertFalse(MietAutobuchungEinstellungsprotokoll.objects.exists())

    def test_abschalten_ohne_bestaetigung_und_protokoll(self):
        resp = self.client.post(self.url(), {'modus': 'aus'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'aus')
        p = MietAutobuchungEinstellungsprotokoll.objects.get()
        self.assertEqual((p.modus_alt, p.modus_neu), ('probelauf', 'aus'))

    def test_abschalten_ist_auch_bei_ausgeschaltetem_globalem_schalter_moeglich(self):
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=False):
            resp = self.client.post(self.url(), {'modus': 'aus'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_scharf_ist_nur_fuer_superuser_erlaubt(self):
        for start in ('aus', 'probelauf'):
            Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_modus=start)
            resp = self.client.post(self.url(), {'modus': 'scharf', 'bestaetigung': True, 'begruendung': 'bitte'}, format='json')
            self.assertEqual(resp.status_code, 403, resp.content)
            self.objekt.refresh_from_db()
            self.assertEqual(self.objekt.miet_autobuchung_modus, start)
        self.assertFalse(MietAutobuchungEinstellungsprotokoll.objects.exists())

    def test_scharf_auch_fuer_superuser_nur_mit_erfuellten_voraussetzungen(self):
        from django.contrib.auth import get_user_model
        chef = get_user_model().objects.create_superuser('chef', 'c@example.org', 'x')
        self.client.force_authenticate(chef)
        resp = self.client.post(self.url(), {'modus': 'scharf', 'bestaetigung': True, 'begruendung': 'bitte'}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Scharfschaltung nicht möglich', resp.json()['error'])

    def test_globaler_schalter_aus_wechsel_nach_probelauf_409(self):
        self.ausschalten_ohne_protokoll()
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=False):
            resp = self.client.post(self.url(), {'modus': 'probelauf', 'bestaetigung': True, 'begruendung': 'x'}, format='json')
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertIn('MIET_AUTOBUCHUNG_AKTIV', resp.json()['error'])
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'aus')

    def test_unveraenderter_modus_und_ungueltiger_modus(self):
        self.assertEqual(self.client.post(self.url(), {'modus': 'probelauf'}, format='json').status_code, 400)
        for modus in ('', 'xyz', None, 5):
            self.assertEqual(self.client.post(self.url(), {'modus': modus}, format='json').status_code, 400, modus)
        self.assertFalse(MietAutobuchungEinstellungsprotokoll.objects.exists())

    def test_weg_objekt_wird_abgelehnt(self):
        weg = Objekt.objects.create(objektnummer='990777', objekt_typ='WEG', bezeichnung='WEG', strasse='X 1', plz='60000', ort='T',
                                    verwaltung_seit=date(2020, 1, 1))
        resp = self.client.post(self.url(weg), {'modus': 'probelauf', 'bestaetigung': True, 'begruendung': 'x'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        weg.refresh_from_db()
        self.assertEqual(weg.miet_autobuchung_modus, 'aus')

    def test_unbekanntes_objekt_404_und_login_pflicht(self):
        self.assertEqual(self.client.get(f'{BASIS}objekte/00000000-0000-0000-0000-000000000000/miet-autobuchung/').status_code, 404)
        self.assertEqual(self.client.post(f'{BASIS}objekte/00000000-0000-0000-0000-000000000000/miet-autobuchung/',
                                          {'modus': 'aus'}, format='json').status_code, 404)
        anonym = APIClient()
        self.assertEqual(anonym.get(self.url()).status_code, 401)
        self.assertEqual(anonym.post(self.url(), {'modus': 'aus'}, format='json').status_code, 401)

    def test_wechsel_wirkt_im_naechsten_lauf_sofort(self):
        self.sollstellung()
        self.ku()
        self.client.post(self.url(), {'modus': 'aus'}, format='json')
        self.assertEqual(svc.fuehre_lauf_aus(None, 'zeitplan')['objekte'], [])


class ObjektPatchTest(ApiBasis):

    def test_objekt_patch_kann_den_modus_nicht_aendern(self):
        self.ausschalten_ohne_protokoll()
        resp = self.client.patch(
            f'{BASIS}objekte/{self.objekt.pk}/',
            {'bezeichnung': 'Neu', 'miet_autobuchung_modus': 'probelauf', 'miet_autobuchung_seit': '2020-01-01T00:00:00Z'}, format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.objekt.refresh_from_db()
        self.assertEqual((self.objekt.bezeichnung, self.objekt.miet_autobuchung_modus, self.objekt.miet_autobuchung_seit), ('Neu', 'aus', None))
        self.assertEqual(resp.json()['miet_autobuchung_modus'], 'aus')
        self.assertFalse(MietAutobuchungEinstellungsprotokoll.objects.exists())

    def test_objekt_put_kann_den_modus_nicht_aendern(self):
        self.ausschalten_ohne_protokoll()
        daten = self.client.get(f'{BASIS}objekte/{self.objekt.pk}/').json()
        daten['miet_autobuchung_modus'] = 'scharf'
        daten['miet_autobuchung_seit'] = '2020-01-01T00:00:00Z'
        resp = self.client.put(f'{BASIS}objekte/{self.objekt.pk}/', daten, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.objekt.refresh_from_db()
        self.assertEqual((self.objekt.miet_autobuchung_modus, self.objekt.miet_autobuchung_seit), ('aus', None))

    def test_serializer_markiert_beide_felder_read_only(self):
        from apps.objekte.serializers import ObjektSerializer
        felder = ObjektSerializer().fields
        self.assertTrue(felder['miet_autobuchung_modus'].read_only)
        self.assertTrue(felder['miet_autobuchung_seit'].read_only)

    def test_objekt_patch_auf_weg_mit_aktivem_modus_nicht_moeglich(self):
        resp = self.client.patch(f'{BASIS}objekte/{self.objekt.pk}/', {'objekt_typ': 'WEG', 'umsatzsteuer_pflichtig': False}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.objekt_typ, 'ZH')


class StatusTest(ApiBasis):

    def test_status_enthaelt_flags_limits_quote(self):
        data = self.client.get(self.url()).json()
        self.assertEqual((data['modus'], data['global_aktiv'], data['ust_aktiv'], data['scharf_verfuegbar'], data['moeglich']),
                         ('probelauf', True, False, False, True))
        self.assertEqual(data['limits'], {'max_betrag': '5000', 'max_anzahl_tag': '100', 'max_summe_tag': '50000',
                                          'max_alter_tage': '45', 'vorlauf_tage': '7'})
        self.assertEqual(data['regel_version'], '1')
        self.assertEqual(data['probelauf_quote']['quote_prozent'], None)
        self.assertIsNone(data['letzter_lauf'])

    def test_status_mit_lauf_und_quote(self):
        self.sollstellung()
        self.ku()
        svc.fuehre_lauf_aus([self.objekt.pk], 'manuell', self.user)
        data = self.client.get(self.url()).json()
        self.assertEqual((data['letzter_lauf']['anzahl_geprueft'], data['letzter_lauf']['anzahl_wuerde_buchen']), (1, 1))
        self.assertEqual(data['probelauf_quote']['gesamt_wuerde_buchen'], 1)

    def test_status_bei_globalem_schalter_aus(self):
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=False):
            self.assertFalse(self.client.get(self.url()).json()['global_aktiv'])


class LaufJetztTest(ApiBasis):

    def test_lauf_jetzt_fuehrt_probelauf_aus(self):
        self.sollstellung()
        ku = self.ku()
        resp = self.client.post(self.url(suffix='lauf/'), {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['objekte'][0]['wuerde_buchen'], 1)
        lauf = MietAutobuchungLauf.objects.get()
        self.assertEqual((lauf.ausloeser, lauf.ausgeloest_von_id), ('manuell', self.user.pk))
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku).ergebnis, 'wuerde_buchen')

    def test_lauf_jetzt_409_bei_schalter_aus_oder_modus_aus(self):
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=False):
            self.assertEqual(self.client.post(self.url(suffix='lauf/'), {}, format='json').status_code, 409)
        self.ausschalten_ohne_protokoll()
        self.assertEqual(self.client.post(self.url(suffix='lauf/'), {}, format='json').status_code, 409)
        self.assertFalse(MietAutobuchungLauf.objects.exists())

    def test_lauf_jetzt_404(self):
        self.assertEqual(self.client.post(f'{BASIS}objekte/00000000-0000-0000-0000-000000000000/miet-autobuchung/lauf/', {},
                                          format='json').status_code, 404)

    def test_erkennung_neu_loest_keinen_lauf_aus(self):
        self.sollstellung()
        ku = self.ku()
        from unittest import mock
        with mock.patch('apps.buchhaltung.tasks.task_miet_autobuchung.delay') as delay, \
                mock.patch.object(svc, 'fuehre_lauf_aus') as lauf:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                resp = self.client.post(f'{BASIS}e-banking/bank-buchungen/{ku.pk}/erkennung-neu/', {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(callbacks, [])
        delay.assert_not_called()
        lauf.assert_not_called()


class LesendeEndpunkteTest(ApiBasis):

    def vorbereiten(self):
        self.sollstellung()
        ku_gut = self.ku()
        ku_schlecht = self.ku(betrag='500.00', vz='zwei')
        svc.fuehre_lauf_aus([self.objekt.pk], 'import')
        return ku_gut, ku_schlecht

    def test_entscheide_liste_mit_gruenden_plan_signalen(self):
        gut, schlecht = self.vorbereiten()
        liste = self.client.get(f'{BASIS}miet-autobuchung/entscheide/').json()
        self.assertEqual(len(liste), 2)
        je_ku = {e['kontoumsatz_id']: e for e in liste}
        e_gut, e_schlecht = je_ku[str(gut.pk)], je_ku[str(schlecht.pk)]
        self.assertEqual((e_gut['ergebnis'], e_gut['gruende'], e_gut['modus'], e_gut['betrag']), ('wuerde_buchen', [], 'probelauf', '1200.00'))
        self.assertEqual(e_gut['plan']['sollstellungen'][0]['vorgesehen'], '1200.00')
        self.assertIn('iban', e_gut['signale'])
        self.assertEqual(e_gut['vertragsnummer'], self.mv.vertragsnummer)
        self.assertEqual(e_schlecht['ergebnis'], 'abgelehnt')
        self.assertIn('teilzahlung', e_schlecht['gruende'])
        self.assertEqual(len(e_schlecht['gruende_texte']), len(e_schlecht['gruende']))
        self.assertNotIn('auftraggeber_iban', e_gut)

    def test_entscheide_filter(self):
        self.vorbereiten()
        url = f'{BASIS}miet-autobuchung/entscheide/'
        self.assertEqual(len(self.client.get(url, {'ergebnis': 'wuerde_buchen'}).json()), 1)
        self.assertEqual(len(self.client.get(url, {'ergebnis': 'abgelehnt'}).json()), 1)
        self.assertEqual(len(self.client.get(url, {'objekt': str(self.objekt.pk)}).json()), 2)
        self.assertEqual(len(self.client.get(url, {'objekt': '00000000-0000-0000-0000-000000000000'}).json()), 0)
        self.assertEqual(len(self.client.get(url, {'modus': 'probelauf'}).json()), 2)
        self.assertEqual(len(self.client.get(url, {'modus': 'scharf'}).json()), 0)
        self.assertEqual(self.client.get(url, {'objekt': 'kaputt'}).status_code, 400)

    def test_entscheid_detail_und_laeufe(self):
        gut, _ = self.vorbereiten()
        e = MietAutobuchungEntscheid.objects.get(kontoumsatz=gut)
        self.assertEqual(self.client.get(f'{BASIS}miet-autobuchung/entscheide/{e.pk}/').status_code, 200)
        laeufe = self.client.get(f'{BASIS}miet-autobuchung/laeufe/', {'objekt': str(self.objekt.pk)}).json()
        self.assertEqual(len(laeufe), 1)
        self.assertEqual((laeufe[0]['ausloeser'], laeufe[0]['anzahl_geprueft'], laeufe[0]['anzahl_wuerde_buchen'],
                          laeufe[0]['anzahl_abgelehnt']), ('import', 2, 1, 1))
        self.assertEqual(len(self.client.get(f'{BASIS}miet-autobuchung/laeufe/', {'ausloeser': 'manuell'}).json()), 0)

    def test_nur_lesend(self):
        gut, _ = self.vorbereiten()
        e = MietAutobuchungEntscheid.objects.get(kontoumsatz=gut)
        for pfad in (f'{BASIS}miet-autobuchung/entscheide/', f'{BASIS}miet-autobuchung/entscheide/{e.pk}/', f'{BASIS}miet-autobuchung/laeufe/'):
            self.assertEqual(self.client.post(pfad, {}, format='json').status_code, 405, pfad)
        self.assertEqual(self.client.patch(f'{BASIS}miet-autobuchung/entscheide/{e.pk}/', {'ergebnis': 'gebucht'}, format='json').status_code, 405)
        self.assertEqual(self.client.delete(f'{BASIS}miet-autobuchung/entscheide/{e.pk}/').status_code, 405)

    def test_login_pflicht(self):
        anonym = APIClient()
        for pfad in (f'{BASIS}miet-autobuchung/entscheide/', f'{BASIS}miet-autobuchung/laeufe/'):
            self.assertEqual(anonym.get(pfad).status_code, 401)

    def test_reset_testdaten_loescht_entscheide_vor_den_zahlungen(self):
        """Die Test-Reset-Funktion darf an den PROTECT-Verweisen der neuen Tabellen nicht scheitern."""
        from django.contrib.auth import get_user_model
        self.vorbereiten()
        chef = get_user_model().objects.create_superuser('chef', 'p.maurer@demme-immobilien.de', 'x')
        self.client.force_authenticate(chef)
        resp = self.client.post(f'{BASIS}reset-testdaten/', {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(MietAutobuchungEntscheid.objects.count(), 0)
        self.assertEqual(MietAutobuchungLauf.objects.count(), 0)
