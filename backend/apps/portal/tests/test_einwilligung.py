"""
Tests der Portal-Einwilligung (P2a): Spec Kap. 9 Nr. 1-8, Schalter, Verwaltung.
"""
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core import mail
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from apps.buchhaltung.models import FrontofficeAufgabe
from apps.mitarbeiter.models import Mitarbeiter
from apps.portal.models import (
    EinwilligungUnveraenderlich, PortalEinwilligung, PortalSession,
)
from apps.portal.services import einwilligung_service, einwilligung_text, zugang_service
from .basis import erstelle_eigentuemer, erstelle_einheit, erstelle_objekt, verknuepfe

EINWILLIGUNG_URL = '/api/v1/portal/einwilligung/'
ZUSTELLUNG_URL = '/api/v1/portal/meine-daten/zustellung/'
WIDERRUF_URL = '/api/v1/portal/meine-daten/zustellung/widerrufen/'
EINHEITEN_URL = '/api/v1/portal/meine-einheiten/'
LOGOUT_URL = '/api/v1/portal/auth/logout/'
VERIFY_URL = '/api/v1/portal/auth/magic-link/verify/'
PE = PortalEinwilligung
User = get_user_model()


class Basis(APITestCase):
    def setUp(self):
        cache.clear()
        self.person = erstelle_eigentuemer()
        self.objekt = erstelle_objekt()
        verknuepfe(self.person, erstelle_einheit(self.objekt))
        self.zugang, token = zugang_service.lade_ein(self.person)
        self.session, _, _ = zugang_service.melde_an(token.token)
        self.anmelden(self.session)

    def anmelden(self, session):
        self.client.credentials(
            HTTP_AUTHORIZATION=f'Portal {session.token}',
            HTTP_USER_AGENT='TestAgent/1.0', REMOTE_ADDR='203.0.113.7',
        )

    def stimme_zu(self, **extra):
        daten = {'zustellung': True, **extra}
        return self.client.post(EINWILLIGUNG_URL, daten, format='json')

    def zeilen(self, art=None):
        qs = PE.objects.filter(zugang=self.zugang)
        return qs.filter(art=art) if art else qs


@override_settings(PORTAL_EINWILLIGUNG_AKTIV=True)
class SperreTest(Basis):
    def test_1_ohne_zustimmung_403_ausser_einwilligung_und_abmelden(self):
        for url in (EINHEITEN_URL, '/api/v1/portal/meine-daten/', ZUSTELLUNG_URL):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403, url)
            self.assertEqual(response.data['code'], 'einwilligung_erforderlich')
        self.assertEqual(self.client.get(EINWILLIGUNG_URL).status_code, 200)

    def test_abmelden_auch_gesperrt_moeglich(self):
        self.assertEqual(self.client.post(LOGOUT_URL).status_code, 204)

    def test_bestandsnutzer_ohne_zeile_gesperrt_und_magic_link_meldet_es(self):
        self.assertFalse(self.zeilen().exists())
        _, token = zugang_service.lade_ein(self.person)
        # Magic-Link-Antwort kennt das Feld
        antwort = self.client.post(VERIFY_URL, {'token': token.token})
        self.assertEqual(antwort.status_code, 200)
        self.assertTrue(antwort.data['einwilligung_erforderlich'])

    def test_get_liefert_texte_stand_name_anrede(self):
        daten = self.client.get(EINWILLIGUNG_URL).data
        self.assertTrue(daten['erforderlich'])
        self.assertEqual(daten['texte']['version'], einwilligung_text.TEXT_VERSION)
        self.assertEqual(daten['name'], self.person.name)
        self.assertEqual(daten['anrede'], 'Frau')
        self.assertIsNone(daten['stand']['portal_zustellung'])

    def test_2_ohne_pflicht_haken_400_nichts_gespeichert(self):
        for body in ({}, {'zustellung': False, 'werbung_maurer': True}):
            response = self.client.post(EINWILLIGUNG_URL, body, format='json')
            self.assertEqual(response.status_code, 400)
        self.assertFalse(self.zeilen().exists())

    def test_3_speichern_mit_kopie_post_gibt_portal_frei(self):
        response = self.stimme_zu(zusatzkopie='post')
        self.assertEqual(response.status_code, 201)
        zeile = self.zeilen(PE.ART_PORTAL_ZUSTELLUNG).get()
        self.assertEqual(zeile.wert, 'erteilt')
        self.assertEqual(zeile.text_version, einwilligung_text.TEXT_VERSION)
        self.assertEqual(zeile.text, einwilligung_text.pflichttext_zustellung())
        self.assertEqual(zeile.text_sha256, einwilligung_text.sha256_hex(zeile.text))
        self.assertEqual(zeile.ip, '203.0.113.7')
        self.assertEqual(zeile.user_agent, 'TestAgent/1.0')
        self.assertEqual(zeile.portal_session_id, self.session.id)
        self.assertEqual(zeile.quelle, 'erstanmeldung')
        kopie = self.zeilen(PE.ART_ZUSATZKOPIE).get()
        self.assertEqual(kopie.wert, 'post')
        self.assertFalse(self.zeilen('werbung_demme').exists())
        self.assertEqual(self.client.get(EINHEITEN_URL).status_code, 200)

    def test_pflichttext_ohne_zugangsfiktion_und_frist(self):
        text = einwilligung_text.pflichttext_zustellung().lower()
        self.assertNotIn('gilt als zugestellt', text)
        self.assertNotIn('frist', text)

    def test_4_zusatzkopie_nachtraeglich_aendern_neue_zeile(self):
        self.stimme_zu()
        response = self.client.patch(ZUSTELLUNG_URL, {'zusatzkopie': 'email'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.zeilen(PE.ART_ZUSATZKOPIE).count(), 2)
        self.assertEqual(einwilligung_service.aktueller_stand(self.zugang)['zusatzkopie'].wert,
                         'email')
        # unveränderter Wert erzeugt keine weitere Zeile
        self.client.patch(ZUSTELLUNG_URL, {'zusatzkopie': 'email'}, format='json')
        self.assertEqual(self.zeilen(PE.ART_ZUSATZKOPIE).count(), 2)

    def test_5_widerruf_loescht_sessions_sperrt_und_neue_zustimmung_oeffnet(self):
        self.stimme_zu()
        response = self.client.post(WIDERRUF_URL)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PortalSession.objects.filter(zugang=self.zugang).exists())
        self.zugang.refresh_from_db()
        self.assertTrue(self.zugang.aktiv)
        self.assertFalse(einwilligung_service.zustellung_gueltig(self.zugang))
        self.assertEqual(self.client.get(EINHEITEN_URL).status_code, 401)  # Session weg
        # neuer Login per Magic Link: Willkommen-Seite, dann wieder frei
        _, token = zugang_service.lade_ein(self.person)
        antwort = self.client.post(VERIFY_URL, {'token': token.token})
        self.assertTrue(antwort.data['einwilligung_erforderlich'])
        self.client.credentials(HTTP_AUTHORIZATION=f'Portal {antwort.data["token"]}')
        self.assertEqual(self.client.get(EINHEITEN_URL).status_code, 403)
        self.assertEqual(self.stimme_zu().status_code, 201)
        self.assertEqual(self.client.get(EINHEITEN_URL).status_code, 200)

    def test_widerruf_legt_aufgabe_je_objekt_an(self):
        self.stimme_zu()
        self.client.post(WIDERRUF_URL)
        aufgabe = FrontofficeAufgabe.objects.get(aufgabe_typ='portal_zustellung')
        self.assertEqual(aufgabe.objekt, self.objekt)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_6_werbung_sofort_wirksam_ohne_mail_widerruf_neue_zeile(self):
        mail.outbox.clear()
        self.stimme_zu()
        self.client.patch(ZUSTELLUNG_URL, {'werbung_maurer': True}, format='json')
        zeile = self.zeilen('werbung_maurer').get()
        self.assertEqual(zeile.wert, 'erteilt')
        self.assertEqual(zeile.portal_session_id, self.session.id)
        self.assertEqual(zeile.ip, '203.0.113.7')
        self.assertIn('Verkaufsangebote von Immobilien per E-Mail', zeile.text)
        self.assertEqual(len(mail.outbox), 0)
        self.client.patch(ZUSTELLUNG_URL, {'werbung_maurer': False}, format='json')
        self.assertEqual(self.zeilen('werbung_maurer').count(), 2)
        self.assertTrue(self.zeilen('werbung_maurer').filter(wert='erteilt').exists())
        self.assertEqual(
            einwilligung_service.aktueller_stand(self.zugang)['werbung_maurer'].wert,
            'widerrufen')

    def test_werbe_texte_wortlaut(self):
        self.assertIn(
            'Ich möchte Informationen rund um das Thema Wohnungseigentum per E-Mail erhalten.',
            einwilligung_text.text_fuer('werbung_demme'))

    def test_freigegebene_texte_2026_12(self):
        text = einwilligung_text.text_fuer('portal_zustellung')
        for teil in ('Demme Immobilien Verwaltung GmbH', 'letzte Mahnung', 'widerrufen'):
            self.assertIn(teil, text)
        self.assertIn('0,30 € je Seite inkl. MwSt.',
                      einwilligung_text.text_fuer('zusatzkopie', 'post'))
        maurer = einwilligung_text.text_fuer('werbung_maurer')
        self.assertIn('meinen Namen, meine Anschrift und meine E-Mail-Adresse', maurer)

    def test_werbung_mit_geaendertem_text_wird_neu_nachgewiesen(self):
        art = 'werbung_maurer'
        alt = {**einwilligung_text._WERBUNG_NACH_ART[art], 'text': 'Alter Text'}
        with mock.patch.dict(einwilligung_text._WERBUNG_NACH_ART, {art: alt}):
            self.stimme_zu(werbung_maurer=True)
        self.stimme_zu(werbung_maurer=True)
        self.assertEqual(self.zeilen(art).filter(wert='erteilt').count(), 2)
        self.assertIn('weitergeben', einwilligung_service.aktueller_stand(self.zugang)[art].text)
        self.stimme_zu(werbung_maurer=True)  # gleicher Text: keine weitere Zeile
        self.assertEqual(self.zeilen(art).count(), 2)

    def test_7_neue_textversion_sperrt_aber_zustellung_bleibt_gueltig(self):
        self.stimme_zu()
        with mock.patch.object(einwilligung_text, 'TEXT_VERSION', 'entwurf-2'):
            self.assertTrue(einwilligung_service.einwilligung_erforderlich(self.zugang))
            self.assertTrue(einwilligung_service.zustellung_gueltig(self.zugang))
            self.assertEqual(self.client.get(EINHEITEN_URL).status_code, 403)
            self.assertEqual(self.stimme_zu().status_code, 201)
            self.assertFalse(einwilligung_service.einwilligung_erforderlich(self.zugang))
            self.assertEqual(self.client.get(EINHEITEN_URL).status_code, 200)

    def test_werbe_version_erzwingt_nichts(self):
        self.stimme_zu(werbung_demme=True)
        self.assertEqual(self.zeilen('werbung_demme').count(), 1)
        self.assertFalse(einwilligung_service.einwilligung_erforderlich(self.zugang))


class SchalterAusTest(Basis):
    def test_widerruf_ohne_zustimmung_400(self):
        self.assertEqual(self.client.post(WIDERRUF_URL).status_code, 400)

    def test_schalter_aus_keine_sperre_und_endpunkte_funktionieren(self):
        self.assertEqual(self.client.get(EINHEITEN_URL).status_code, 200)
        daten = self.client.get(EINWILLIGUNG_URL).data
        self.assertFalse(daten['erforderlich'])
        self.assertEqual(self.stimme_zu().status_code, 201)

    def test_magic_link_meldet_false_bei_schalter_aus(self):
        _, token = zugang_service.lade_ein(self.person)
        antwort = self.client.post(VERIFY_URL, {'token': token.token})
        self.assertFalse(antwort.data['einwilligung_erforderlich'])


class AppendOnlyTest(Basis):
    def setUp(self):
        super().setUp()
        self.stimme_zu()
        self.zeile = self.zeilen(PE.ART_PORTAL_ZUSTELLUNG).get()

    def test_save_delete_am_objekt_gesperrt(self):
        self.zeile.wert = 'widerrufen'
        with self.assertRaises(EinwilligungUnveraenderlich):
            self.zeile.save()
        with self.assertRaises(EinwilligungUnveraenderlich):
            self.zeile.delete()

    def test_queryset_update_delete_gesperrt(self):
        with self.assertRaises(EinwilligungUnveraenderlich):
            PE.objects.all().update(wert='widerrufen')
        with self.assertRaises(EinwilligungUnveraenderlich):
            PE.objects.all().delete()
        self.assertEqual(PE.objects.get(pk=self.zeile.pk).wert, 'erteilt')

    def test_admin_nur_lesbar(self):
        from django.contrib import admin
        modell_admin = admin.site._registry[PE]
        self.assertFalse(modell_admin.has_add_permission(None))
        self.assertFalse(modell_admin.has_change_permission(None))
        self.assertFalse(modell_admin.has_delete_permission(None))

    def test_db_check_wert_passt_zur_art(self):
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            PE.objects.create(
                zugang=self.zugang, person=self.person, art='zusatzkopie', wert='erteilt',
                text_version='x', text='x', text_sha256='x', quelle='verwaltung',
                erfasst_von=User.objects.create_user('u'))


class VerwaltungTest(Basis):
    def setUp(self):
        super().setUp()
        self.stimme_zu()
        self.user = User.objects.create_user(username='sb', first_name='Sabine')
        Mitarbeiter.objects.create(user=self.user, abteilungen=['objektmanagement'])
        self.verwaltung = self.client_class()
        self.verwaltung.force_authenticate(user=self.user)
        self.url = f'/api/v1/portal-verwaltung/zugaenge/{self.zugang.id}/einwilligungen/'

    def test_liste_zeigt_einwilligung_status(self):
        liste = self.verwaltung.get('/api/v1/portal-verwaltung/zugaenge/').data
        eintrag = (liste['results'] if isinstance(liste, dict) else liste)[0]
        self.assertEqual(eintrag['einwilligung_status']['status'], 'erteilt')

    def test_status_fehlt(self):
        neu = erstelle_eigentuemer(personennummer='P-2', email='z@example.org')
        zugang2, _ = zugang_service.lade_ein(neu)
        liste = self.verwaltung.get(
            f'/api/v1/portal-verwaltung/zugaenge/?person={neu.id}').data
        eintrag = (liste['results'] if isinstance(liste, dict) else liste)[0]
        self.assertEqual(eintrag['einwilligung_status']['status'], 'fehlt')
        self.assertEqual(str(zugang2.id), str(eintrag['id']))

    def test_verlauf_get(self):
        antwort = self.verwaltung.get(self.url)
        self.assertEqual(antwort.status_code, 200)
        self.assertEqual(len(antwort.data), 2)

    def test_verwaltung_darf_nicht_erteilen(self):
        for body in ({'aktion': 'erteilen', 'art': 'portal_zustellung'},
                     {'aktion': 'erteilen', 'art': 'werbung_maurer'}):
            antwort = self.verwaltung.post(self.url, body, format='json')
            self.assertEqual(antwort.status_code, 400)
        self.assertEqual(self.zeilen().count(), 2)
        with self.assertRaises(einwilligung_service.EinwilligungFehler):
            einwilligung_service.werbung_erteilen(self.zugang, 'werbung_demme', None)

    def test_verwaltung_zusatzkopie_und_widerruf(self):
        antwort = self.verwaltung.post(
            self.url, {'aktion': 'zusatzkopie', 'wert': 'email'}, format='json')
        self.assertEqual(antwort.status_code, 200)
        kopie = einwilligung_service.aktueller_stand(self.zugang)['zusatzkopie']
        self.assertEqual((kopie.wert, kopie.quelle, kopie.erfasst_von), ('email', 'verwaltung', self.user))
        self.assertIsNone(kopie.portal_session_id)
        antwort = self.verwaltung.post(self.url, {'aktion': 'widerrufen'}, format='json')
        self.assertEqual(antwort.status_code, 200)
        self.assertFalse(einwilligung_service.zustellung_gueltig(self.zugang))
        self.assertFalse(PortalSession.objects.filter(zugang=self.zugang).exists())

    def test_portal_token_erreicht_verwaltung_nicht(self):
        self.assertIn(self.client.get(self.url).status_code, (401, 403))
