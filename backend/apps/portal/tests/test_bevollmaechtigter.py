"""
Tests des Bevollmächtigten-Zugangs (P2c, Architektur 10.1-10.11).

Kernaussagen: Ein Zustellungsbevollmächtigter (Typ 500) handelt für alle von
ihm vertretenen Eigentümer (Daten nur innerhalb dieser Liste, fremde ID = 404);
ein Eigentümer mit Bevollmächtigtem hat keinen nutzbaren eigenen Zugang; nach
dem Austragen wacht dieser nicht von selbst auf (10.11).
"""
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from apps.buchhaltung.models import FrontofficeAufgabe, HausgeldSollstellung
from apps.konten.models import Personenkonto
from apps.mitarbeiter.models import Mitarbeiter  # noqa: F401
from apps.personen.models import Person, SEPAMandat
from apps.portal.models import (
    PersonStammdatenAenderung, PortalEinwilligung, PortalSepaMandatAenderung as Antrag,
    PortalSession, PortalToken, PortalZugang,
)
from apps.portal.services import einwilligung_service, einwilligung_text, zugang_service
from apps.vorgaenge.models import Vorgang, VorgangTyp
from .basis import (
    erstelle_eigentuemer, erstelle_einheit, erstelle_mandat, erstelle_objekt, verknuepfe,
)

IBAN_A = 'DE89370400440532013000'
IBAN_NEU = 'DE02120300000000202051'
GLAEUBIGER_ID = 'DE98ZZZ09999999999'
User = get_user_model()


def erstelle_bevollmaechtigten(nachname='Vollmacht', email='bevollmaechtigter@example.org',
                               nummer='P-BEV-1') -> Person:
    return Person.objects.create(
        personennummer=nummer, person_typ='500', anrede='Herr', vorname='Bernd',
        nachname=nachname, email=email, emails=[email],
        strasse='Vollmachtweg', hausnummer='5', plz='54321', ort='Vertretungshausen',
    )


def trage_ein(eigentuemer, bevollmaechtigter):
    eigentuemer.zustellungsbevollmaechtigter = bevollmaechtigter
    eigentuemer.save()


class BevollmaechtigterBasis(APITestCase):
    """Bevollmächtigter ``bev`` vertritt A (Einheit 1) und B (Einheit 2);
    C ist ein fremder Eigentümer mit eigenem Zugang (Einheit 3)."""

    def setUp(self):
        cache.clear()
        mail.outbox.clear()
        self.user = User.objects.create_user(username='bev-test', password='x')
        self.objekt = erstelle_objekt('BEV001', 'WEG Vollmachtweg 1')
        self.objekt.glaeubiger_id = GLAEUBIGER_ID
        self.objekt.save(update_fields=['glaeubiger_id'])
        self.e1 = erstelle_einheit(self.objekt, '0001', 'EG links')
        self.e2 = erstelle_einheit(self.objekt, '0002', 'EG rechts')
        self.e3 = erstelle_einheit(self.objekt, '0003', 'OG links')

        self.a = erstelle_eigentuemer('Alpha', 'alpha@example.org', 'P-BEV-A')
        self.b = erstelle_eigentuemer('Beta', 'beta@example.org', 'P-BEV-B')
        self.c = erstelle_eigentuemer('Gamma', 'gamma@example.org', 'P-BEV-C')
        self.ev_a = verknuepfe(self.a, self.e1)
        self.ev_b = verknuepfe(self.b, self.e2)
        self.ev_c = verknuepfe(self.c, self.e3)

        self.bev = erstelle_bevollmaechtigten()
        trage_ein(self.a, self.bev)
        trage_ein(self.b, self.bev)

        self.zugang_bev, self.session_bev = self.login(self.bev)
        self.zugang_c, self.session_c = self.login(self.c)
        self.client.credentials(HTTP_AUTHORIZATION=f'Portal {self.session_bev.token}',
                                HTTP_USER_AGENT='TestAgent/1.0', REMOTE_ADDR='203.0.113.9')

    def login(self, person):
        zugang, token = zugang_service.lade_ein(person)
        session, _, _ = zugang_service.melde_an(token.token)
        return zugang, session

    def als(self, session):
        self.client.credentials(HTTP_AUTHORIZATION=f'Portal {session.token}',
                                HTTP_USER_AGENT='TestAgent/1.0', REMOTE_ADDR='203.0.113.9')

    def einheiten_nr(self, antwort):
        return sorted(e['einheit_nr'] for k in antwort.data for e in k['einheiten'])


# ---------------------------------------------------------------------------
# Service: vertretene, Ruhen
# ---------------------------------------------------------------------------

class VertreteneTest(BevollmaechtigterBasis):
    def test_typ100_vertritt_nur_sich_selbst(self):
        self.assertEqual(zugang_service.vertretene_eigentuemer(self.zugang_c), [self.c])

    def test_typ500_vertritt_seine_eigentuemer_sortiert(self):
        namen = [p.nachname for p in zugang_service.vertretene_eigentuemer(self.zugang_bev)]
        self.assertEqual(namen, ['Alpha', 'Beta'])
        self.assertTrue(zugang_service.ist_bevollmaechtigter(self.zugang_bev))
        self.assertIsNone(zugang_service.ruht_grund(self.zugang_bev))

    def test_typ500_ohne_vertretene_ruht(self):
        leer = erstelle_bevollmaechtigten('Leer', 'leer@example.org', 'P-BEV-LEER')
        zugang = PortalZugang.objects.create(person=leer)
        self.assertEqual(zugang_service.ruht_grund(zugang), 'keine_vertretenen')
        self.assertEqual(zugang.status, 'ruht')
        self.assertEqual(zugang_service.vertretene_eigentuemer(zugang), [])

    def test_auswahl_und_einzeln(self):
        z = self.zugang_bev
        self.assertEqual(len(zugang_service.eigentuemer_auswahl(z)), 2)
        self.assertEqual(len(zugang_service.eigentuemer_auswahl(z, '')), 2)
        self.assertEqual(zugang_service.eigentuemer_auswahl(z, str(self.a.pk)), [self.a])
        with self.assertRaises(zugang_service.EigentuemerWahlFehler):
            zugang_service.eigentuemer_einzeln(z)
        self.assertEqual(zugang_service.eigentuemer_einzeln(z, self.b.pk), self.b)
        from django.http import Http404
        for fremd in (str(self.c.pk), 'kein-uuid'):
            with self.assertRaises(Http404):
                zugang_service.eigentuemer_auswahl(z, fremd)
            with self.assertRaises(Http404):
                zugang_service.eigentuemer_einzeln(z, fremd)

    def test_einzeln_bei_genau_einem_implizit(self):
        self.assertEqual(zugang_service.eigentuemer_einzeln(self.zugang_c), self.c)


# ---------------------------------------------------------------------------
# Kontext und Isolation
# ---------------------------------------------------------------------------

class IsolationTest(BevollmaechtigterBasis):
    def test_kontext_bevollmaechtigter(self):
        antwort = self.client.get('/api/v1/portal/kontext/')
        self.assertEqual(antwort.status_code, 200)
        self.assertEqual(antwort.data['rolle'], 'bevollmaechtigter')
        self.assertEqual(antwort.data['name'], self.bev.name)
        self.assertEqual([v['name'] for v in antwort.data['vertretene']],
                         [self.a.name, self.b.name])
        self.assertEqual(antwort.data['vertretene'][0]['personennummer'], 'P-BEV-A')

    def test_kontext_eigentuemer(self):
        self.als(self.session_c)
        antwort = self.client.get('/api/v1/portal/kontext/')
        self.assertEqual(antwort.data['rolle'], 'eigentuemer')
        self.assertEqual([str(v['id']) for v in antwort.data['vertretene']], [str(self.c.pk)])

    def test_einheiten_beide_eigentuemer_nicht_fremde(self):
        antwort = self.client.get('/api/v1/portal/meine-einheiten/')
        self.assertEqual(self.einheiten_nr(antwort), ['0001', '0002'])
        eintrag = antwort.data[0]['einheiten'][0]
        self.assertEqual(len(eintrag['eigentuemer']), 1)

    def test_einheiten_filter_und_fremder_eigentuemer_404(self):
        antwort = self.client.get(f'/api/v1/portal/meine-einheiten/?eigentuemer={self.a.pk}')
        self.assertEqual(self.einheiten_nr(antwort), ['0001'])
        for fremd in (self.c.pk, 'quatsch'):
            self.assertEqual(
                self.client.get(f'/api/v1/portal/meine-einheiten/?eigentuemer={fremd}').status_code,
                404)

    def test_typ100_mit_fremder_id_404_mit_eigener_ok(self):
        self.als(self.session_c)
        self.assertEqual(
            self.client.get(f'/api/v1/portal/meine-einheiten/?eigentuemer={self.a.pk}').status_code, 404)
        self.assertEqual(
            self.client.get(f'/api/v1/portal/meine-einheiten/?eigentuemer={self.c.pk}').status_code, 200)

    def test_miteigentuemer_einheit_nur_einmal(self):
        # B ist Miteigentümer von Einheit 1 (zweites EV mit Ende in der Zukunft, zählt noch als aktiv)
        verknuepfe(self.b, self.e1, ende=date(2099, 1, 1))
        antwort = self.client.get('/api/v1/portal/meine-einheiten/')
        self.assertEqual(self.einheiten_nr(antwort), ['0001', '0002'])
        einheit1 = [e for k in antwort.data for e in k['einheiten'] if e['einheit_nr'] == '0001'][0]
        self.assertEqual(sorted(x['name'] for x in einheit1['eigentuemer']),
                         sorted([self.a.name, self.b.name]))

    def _sollstellung(self, ev, opos):
        return HausgeldSollstellung.objects.create(
            objekt=self.objekt, eigentumsverhaeltnis=ev, erstellt_von=self.user,
            sollstellungs_typ='hausgeld', periode=date(2026, 1, 1), faellig_am=date(2026, 1, 5),
            opos_nr=opos, soll_betrag='100.00', status_cached='offen',
        )

    def test_saldo_und_faelligkeiten(self):
        for ev, opos in ((self.ev_a, 'BEV-A'), (self.ev_b, 'BEV-B'), (self.ev_c, 'BEV-C')):
            self._sollstellung(ev, opos)

        saldo = self.client.get('/api/v1/portal/personenkonto/saldo/')
        self.assertEqual(sorted(s['einheit_nr'] for s in saldo.data), ['0001', '0002'])
        self.assertEqual({s['eigentuemer_name'] for s in saldo.data}, {self.a.name, self.b.name})

        faellig = self.client.get('/api/v1/portal/faelligkeiten/')
        self.assertEqual(sorted(f['einheit_nr'] for f in faellig.data['results']), ['0001', '0002'])
        self.assertTrue(all(f['eigentuemer_name'] for f in faellig.data['results']))

        nur_a = self.client.get(f'/api/v1/portal/personenkonto/saldo/?eigentuemer={self.a.pk}')
        self.assertEqual([s['einheit_nr'] for s in nur_a.data], ['0001'])
        nur_a = self.client.get(f'/api/v1/portal/faelligkeiten/?eigentuemer={self.a.pk}')
        self.assertEqual([f['einheit_nr'] for f in nur_a.data['results']], ['0001'])
        for url in ('/api/v1/portal/personenkonto/saldo/', '/api/v1/portal/faelligkeiten/'):
            self.assertEqual(self.client.get(f'{url}?eigentuemer={self.c.pk}').status_code, 404)

    def test_eigentuemer_endpunkt(self):
        antwort = self.client.get(f'/api/v1/portal/eigentuemer/{self.a.pk}/')
        self.assertEqual(antwort.status_code, 200)
        self.assertEqual(antwort.data['personennummer'], 'P-BEV-A')
        self.assertNotIn('email', antwort.data)
        self.assertEqual(self.client.get(f'/api/v1/portal/eigentuemer/{self.c.pk}/').status_code, 404)
        self.assertEqual(
            self.client.patch(f'/api/v1/portal/eigentuemer/{self.c.pk}/', {'ort': 'X'},
                              format='json').status_code, 404)

    def test_eigentuemer_patch_audit_mit_zugang(self):
        antwort = self.client.patch(
            f'/api/v1/portal/eigentuemer/{self.a.pk}/',
            {'ort': 'Neustadt', 'telefon': '0999 1'}, format='json')
        self.assertEqual(antwort.status_code, 200, antwort.data)
        self.assertEqual(antwort.data['ort'], 'Neustadt')
        self.a.refresh_from_db()
        self.assertEqual(self.a.ort, 'Neustadt')
        eintraege = PersonStammdatenAenderung.objects.filter(person=self.a)
        self.assertEqual({e.feld for e in eintraege}, {'ort', 'telefon'})
        for e in eintraege:
            self.assertEqual(e.zugang, self.zugang_bev)
            self.assertEqual(e.quelle, 'Portal-Bevollmächtigter')
        self.b.refresh_from_db()
        self.assertEqual(self.b.ort, 'Altstadt')

    def test_meine_daten_bevollmaechtigter_ohne_bankfelder(self):
        antwort = self.client.get('/api/v1/portal/meine-daten/')
        self.assertEqual(antwort.data['rolle'], 'bevollmaechtigter')
        self.assertEqual(antwort.data['name'], self.bev.name)
        self.assertEqual(antwort.data['iban'], '')
        self.assertFalse(antwort.data['hat_aktives_mandat'])
        self.assertEqual(len(antwort.data['vertretene']), 2)
        antwort = self.client.patch('/api/v1/portal/meine-daten/', {'ort': 'Eigenort'}, format='json')
        self.assertEqual(antwort.status_code, 200)
        self.bev.refresh_from_db()
        self.assertEqual(self.bev.ort, 'Eigenort')
        self.a.refresh_from_db()
        self.assertEqual(self.a.ort, 'Altstadt')


# ---------------------------------------------------------------------------
# Ruhen (10.3 / 10.11)
# ---------------------------------------------------------------------------

class RuhenTest(BevollmaechtigterBasis):
    def setUp(self):
        super().setUp()
        # Eigentümer D hatte einen eigenen Zugang, bevor ein Bevollmächtigter eingetragen wird.
        self.d = erstelle_eigentuemer('Delta', 'delta@example.org', 'P-BEV-D')
        verknuepfe(self.d, erstelle_einheit(self.objekt, '0004'))
        self.zugang_d, self.session_d = self.login(self.d)
        self.als(self.session_d)

    def test_eintragen_laesst_zugang_ruhen_sitzung_401(self):
        self.assertEqual(self.client.get('/api/v1/portal/meine-einheiten/').status_code, 200)
        trage_ein(self.d, self.bev)

        self.assertEqual(self.client.get('/api/v1/portal/meine-einheiten/').status_code, 401)
        self.zugang_d.refresh_from_db()
        self.assertIsNotNone(self.zugang_d.ruht_seit)
        self.assertEqual(self.zugang_d.status, 'ruht')
        self.assertEqual(zugang_service.ruht_grund(self.zugang_d), 'bevollmaechtigter')

    def test_eintragen_setzt_ruht_seit_nur_wenn_leer(self):
        trage_ein(self.d, self.bev)
        self.zugang_d.refresh_from_db()
        erster = self.zugang_d.ruht_seit
        self.d.save()
        self.zugang_d.refresh_from_db()
        self.assertEqual(self.zugang_d.ruht_seit, erster)

    def test_kein_magic_link_waehrend_bevollmaechtigter(self):
        trage_ein(self.d, self.bev)
        mail.outbox.clear()
        antwort = self.client.post('/api/v1/portal/auth/magic-link/request/',
                                   {'email': 'delta@example.org'}, format='json')
        self.assertEqual(antwort.status_code, 200)  # neutrale Antwort
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_austragen_ruht_weiter_neu_einladen_kein_magic_link(self):
        trage_ein(self.d, self.bev)
        self.d.zustellungsbevollmaechtigter = None
        self.d.save()
        self.zugang_d.refresh_from_db()
        self.assertEqual(zugang_service.ruht_grund(self.zugang_d), 'neu_einladen')
        self.assertEqual(self.zugang_d.status, 'ruht')
        self.assertEqual(self.client.get('/api/v1/portal/meine-einheiten/').status_code, 401)

        mail.outbox.clear()
        self.client.post('/api/v1/portal/auth/magic-link/request/',
                         {'email': 'delta@example.org'}, format='json')
        self.assertEqual(len(mail.outbox), 0)
        self.assertIsNone(zugang_service.finde_zugang_per_email('delta@example.org'))

        # Auch ein bereits vorhandener Magic-Link-Token ist wertlos.
        token = PortalToken.objects.create(
            zugang=self.zugang_d, typ=PortalToken.TYP_MAGIC,
            gueltig_bis=self.zugang_d.eingeladen_am.replace(year=2099))
        antwort = APIClient().post('/api/v1/portal/auth/magic-link/verify/',
                                   {'token': token.token}, format='json')
        self.assertEqual(antwort.status_code, 401)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_neu_einladung_macht_nutzbar(self):
        trage_ein(self.d, self.bev)
        self.d.zustellungsbevollmaechtigter = None
        self.d.save()

        # Einladung (Verwaltung) ist jetzt zulässig und hebt das Ruhen auf.
        mitarbeiter_user = User.objects.create_user(username='verwalter', password='x')
        self.client.force_authenticate(mitarbeiter_user)  # interner Bereich, anderes Schema
        self.client.credentials()
        antwort = self.client.post('/api/v1/portal-verwaltung/zugaenge/einladen/',
                                   {'person_id': str(self.d.pk)}, format='json')
        self.assertEqual(antwort.status_code, 201, antwort.data)
        self.assertIsNone(antwort.data['ruht_grund'])
        self.zugang_d.refresh_from_db()
        self.assertIsNone(self.zugang_d.ruht_seit)
        self.assertEqual(len(mail.outbox), 1)

        self.client.force_authenticate(None)
        token = PortalToken.objects.filter(zugang=self.zugang_d, typ='einladung',
                                           verbraucht_am__isnull=True).first()
        antwort = APIClient().post('/api/v1/portal/auth/magic-link/verify/',
                                   {'token': token.token}, format='json')
        self.assertEqual(antwort.status_code, 200, antwort.data)
        self.assertEqual(antwort.data['rolle'], 'eigentuemer')
        self.als(PortalSession.objects.get(token=antwort.data['token']))
        self.assertEqual(self.client.get('/api/v1/portal/meine-einheiten/').status_code, 200)

    def test_defensiv_ohne_signal_wird_ruht_seit_in_auth_gesetzt(self):
        Person.objects.filter(pk=self.d.pk).update(zustellungsbevollmaechtigter=self.bev)
        self.zugang_d.refresh_from_db()
        self.assertIsNone(self.zugang_d.ruht_seit)
        self.assertEqual(self.client.get('/api/v1/portal/meine-einheiten/').status_code, 401)
        self.zugang_d.refresh_from_db()
        self.assertIsNotNone(self.zugang_d.ruht_seit)

    def test_bevollmaechtigter_verliert_sicht_nach_austragen_und_ruht_ohne_vertretene(self):
        self.als(self.session_bev)
        self.assertEqual(self.client.get('/api/v1/portal/meine-einheiten/').status_code, 200)
        for eigentuemer in (self.a, self.b):
            eigentuemer.zustellungsbevollmaechtigter = None
            eigentuemer.save()
        self.assertEqual(self.client.get('/api/v1/portal/meine-einheiten/').status_code, 401)
        self.zugang_bev.refresh_from_db()
        self.assertEqual(zugang_service.ruht_grund(self.zugang_bev), 'keine_vertretenen')

    def test_verwaltung_sieht_ruht_mit_grund_und_vertretene(self):
        trage_ein(self.d, self.bev)
        user = User.objects.create_user(username='verwalter2', password='x')
        client = APIClient()
        client.force_authenticate(user)
        liste = client.get('/api/v1/portal-verwaltung/zugaenge/').data
        liste = liste['results'] if isinstance(liste, dict) else liste
        je_person = {z['person_id']: z for z in liste}
        d = je_person[str(self.d.pk)]
        self.assertEqual(d['status'], 'ruht')
        self.assertEqual(d['ruht_grund'], 'bevollmaechtigter')
        self.assertEqual(d['bevollmaechtigter']['name'], self.bev.name)
        bev = je_person[str(self.bev.pk)]
        self.assertEqual(bev['rolle'], 'bevollmaechtigter')
        self.assertEqual(len(bev['vertretene']), 3)  # a, b und d
        self.assertIsNone(bev['ruht_grund'])


# ---------------------------------------------------------------------------
# Einladen
# ---------------------------------------------------------------------------

@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class EinladenTest(TestCase):
    URL = '/api/v1/portal-verwaltung/zugaenge/einladen/'

    def setUp(self):
        cache.clear()
        mail.outbox.clear()
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user(username='einlader', password='x'))
        objekt = erstelle_objekt('EINL001', 'WEG Einladungsweg')
        self.eig = erstelle_eigentuemer('Eins', 'eins@example.org', 'P-EINL-1')
        verknuepfe(self.eig, erstelle_einheit(objekt))
        self.bev = erstelle_bevollmaechtigten('Einlade', 'einlade-bev@example.org', 'P-EINL-B')

    def einladen(self, person):
        return self.client.post(self.URL, {'person_id': str(person.pk)}, format='json')

    def test_bevollmaechtigter_mit_vertretenen_ok_an_eigene_adresse(self):
        trage_ein(self.eig, self.bev)
        antwort = self.einladen(self.bev)
        self.assertEqual(antwort.status_code, 201, antwort.data)
        self.assertEqual(mail.outbox[0].to, ['einlade-bev@example.org'])
        self.assertEqual(antwort.data['rolle'], 'bevollmaechtigter')
        self.assertEqual(len(antwort.data['vertretene']), 1)

    def test_bevollmaechtigter_ohne_vertretene_400(self):
        antwort = self.einladen(self.bev)
        self.assertEqual(antwort.status_code, 400)
        self.assertEqual(len(mail.outbox), 0)

    def test_eigentuemer_mit_bevollmaechtigtem_400_mit_name(self):
        trage_ein(self.eig, self.bev)
        antwort = self.einladen(self.eig)
        self.assertEqual(antwort.status_code, 400)
        self.assertIn(self.bev.name, antwort.data['detail'])
        self.assertIn('Zustellungsbevollmächtigter', antwort.data['detail'])
        self.assertFalse(PortalZugang.objects.filter(person=self.eig).exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_service_lade_ein_lehnt_ebenfalls_ab(self):
        trage_ein(self.eig, self.bev)
        with self.assertRaises(zugang_service.EinladungNichtMoeglich):
            zugang_service.lade_ein(self.eig)

    def test_doppelte_login_adresse_400(self):
        trage_ein(self.eig, self.bev)
        self.assertEqual(self.einladen(self.bev).status_code, 201)
        zweiter = erstelle_eigentuemer('Zwei', 'EINLADE-bev@example.org', 'P-EINL-2')
        verknuepfe(zweiter, erstelle_einheit(erstelle_objekt('EINL002', 'WEG Zwei')))
        antwort = self.einladen(zweiter)
        self.assertEqual(antwort.status_code, 400)
        self.assertIn('Login-Adresse', antwort.data['detail'])

    def test_gleiche_adresse_wie_ruhender_zugang_ist_zulaessig(self):
        # Eigentümer-Zugang ruht (Bevollmächtigter hat dieselbe Adresse): kein Konflikt.
        gleich = erstelle_eigentuemer('Gleich', 'einlade-bev@example.org', 'P-EINL-G')
        verknuepfe(gleich, erstelle_einheit(erstelle_objekt('EINL003', 'WEG Gleich')))
        zugang_service.lade_ein(gleich)
        trage_ein(gleich, self.bev)
        self.assertEqual(self.einladen(self.bev).status_code, 201)

    def test_sonstiger_typ_400(self):
        mieter = Person.objects.create(personennummer='P-M', person_typ='200', nachname='Mieter',
                                       email='m@example.org', emails=['m@example.org'])
        self.assertEqual(self.einladen(mieter).status_code, 400)


# ---------------------------------------------------------------------------
# E-Mail-Suche / Magic Link
# ---------------------------------------------------------------------------

@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class EmailSucheTest(BevollmaechtigterBasis):
    def test_adresse_des_bevollmaechtigten_fuehrt_auf_seinen_zugang(self):
        self.assertEqual(zugang_service.finde_zugang_per_email('Bevollmaechtigter@example.org'),
                         self.zugang_bev)

    def test_eigentuemer_adresse_wird_nicht_mehr_ueber_zustell_email_gefunden(self):
        # a hat einen Bevollmächtigten, die Adresse des Bevollmächtigten darf nie
        # auf den (ruhenden) Zugang von a führen.
        self.assertEqual(zugang_service.finde_zugang_per_email('bevollmaechtigter@example.org'),
                         self.zugang_bev)

    def test_mehrdeutig_ergibt_none_und_log(self):
        zweiter = erstelle_eigentuemer('Doppelt', 'gamma@example.org', 'P-BEV-DOPPELT')
        verknuepfe(zweiter, erstelle_einheit(self.objekt, '0009'))
        zugang_service.lade_ein(zweiter)
        with self.assertLogs('apps.portal.services.zugang_service', level='ERROR'):
            self.assertIsNone(zugang_service.finde_zugang_per_email('gamma@example.org'))

    def test_magic_link_geht_an_login_adresse_des_bevollmaechtigten(self):
        mail.outbox.clear()
        self.client.post('/api/v1/portal/auth/magic-link/request/',
                         {'email': 'bevollmaechtigter@example.org'}, format='json')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['bevollmaechtigter@example.org'])

    def test_pruefe_command_liest_nur(self):
        from io import StringIO
        trage_ein(self.c, self.bev)
        zweiter = erstelle_eigentuemer('Doppelt', 'bevollmaechtigter@example.org', 'P-BEV-DP')
        verknuepfe(zweiter, erstelle_einheit(self.objekt, '0010'))
        PortalZugang.objects.create(person=zweiter)
        vorher = PortalZugang.objects.count(), PortalZugang.objects.filter(ruht_seit__isnull=False).count()
        ausgabe = StringIO()
        call_command('portal_pruefe_zugaenge', stdout=ausgabe)
        text = ausgabe.getvalue()
        self.assertIn('bevollmaechtigter', text)
        self.assertIn('bevollmaechtigter@example.org', text)
        self.assertEqual(
            (PortalZugang.objects.count(), PortalZugang.objects.filter(ruht_seit__isnull=False).count()),
            vorher)


# ---------------------------------------------------------------------------
# Bankverbindung
# ---------------------------------------------------------------------------

class BankTest(BevollmaechtigterBasis):
    URL = '/api/v1/portal/meine-daten/bankverbindung/'

    def test_iban_von_a_audit_und_aufgabe_b_unveraendert(self):
        self.a.ibans = [IBAN_A]
        self.a.save()
        antwort = self.client.patch(self.URL, {'iban': IBAN_NEU, 'eigentuemer_id': str(self.a.pk)},
                                    format='json')
        self.assertEqual(antwort.status_code, 200, antwort.data)
        self.a.refresh_from_db()
        self.b.refresh_from_db()
        self.assertEqual(self.a.ibans[0], IBAN_NEU)
        self.assertEqual(self.b.ibans, [])
        audit = PersonStammdatenAenderung.objects.get(feld='iban')
        self.assertEqual(audit.person, self.a)
        self.assertEqual(audit.zugang, self.zugang_bev)
        self.assertEqual(audit.quelle, 'Portal-Bevollmächtigter')
        self.assertEqual(audit.alter_wert, IBAN_A)

        aufgabe = FrontofficeAufgabe.objects.get()
        self.assertEqual(aufgabe.aufgabe_typ, 'portal_zustellung')
        self.assertEqual(aufgabe.objekt, self.objekt)
        self.assertIn('Bankdaten durch Bevollmächtigten geändert', aufgabe.beschreibung)
        self.assertIn(self.a.name, aufgabe.beschreibung)
        self.assertIn(self.bev.name, aufgabe.beschreibung)
        self.assertEqual(len(mail.outbox), 0)  # keine Info-Mail an den Eigentümer (F6)

    def test_ohne_eigentuemer_id_bei_zwei_vertretenen_400(self):
        antwort = self.client.patch(self.URL, {'iban': IBAN_NEU}, format='json')
        self.assertEqual(antwort.status_code, 400)
        self.assertEqual(antwort.data['detail'], 'Bitte wählen Sie einen Eigentümer.')
        self.assertFalse(PersonStammdatenAenderung.objects.filter(feld='iban').exists())

    def test_fremder_eigentuemer_404(self):
        antwort = self.client.patch(self.URL, {'iban': IBAN_NEU, 'eigentuemer_id': str(self.c.pk)},
                                    format='json')
        self.assertEqual(antwort.status_code, 404)
        self.c.refresh_from_db()
        self.assertEqual(self.c.ibans, [])

    def test_eigentuemer_aendert_eigene_iban_ohne_aufgabe(self):
        self.als(self.session_c)
        antwort = self.client.patch(self.URL, {'iban': IBAN_NEU}, format='json')
        self.assertEqual(antwort.status_code, 200)
        audit = PersonStammdatenAenderung.objects.get(feld='iban')
        self.assertEqual(audit.person, self.c)
        self.assertEqual(audit.zugang, self.zugang_c)
        self.assertEqual(audit.quelle, 'Portal-Selbständerung')
        self.assertFalse(FrontofficeAufgabe.objects.exists())
        self.als(self.session_c)
        self.assertEqual(self.client.patch(
            self.URL, {'iban': IBAN_NEU, 'eigentuemer_id': str(self.a.pk)},
            format='json').status_code, 404)


# ---------------------------------------------------------------------------
# SEPA
# ---------------------------------------------------------------------------

@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class SepaBevollmaechtigterTest(BevollmaechtigterBasis):
    def anfordern(self, eigentuemer=None, schluessel='alle'):
        daten = {'schluessel': schluessel, 'iban': IBAN_A, 'bic': 'COBADEFFXXX'}
        if eigentuemer is not None:
            daten['eigentuemer_id'] = str(eigentuemer.pk)
        return self.client.post('/api/v1/portal/sepa-mandat/anfordern/', daten, format='json')

    def letzter_token(self):
        return PortalToken.objects.filter(typ='sepa_mandat').order_by('-erstellt_am').first().token

    def bestaetigen(self, token):
        with self.captureOnCommitCallbacks(execute=True):
            return APIClient().post(
                '/api/v1/portal/sepa-mandat/bestaetigen/',
                {'token': token, 'kontoinhaber_erklaerung': True}, format='json')

    def test_status_verlangt_eigentuemer_bei_zwei(self):
        self.assertEqual(self.client.get('/api/v1/portal/sepa-mandat/').status_code, 400)
        antwort = self.client.get(f'/api/v1/portal/sepa-mandat/?eigentuemer={self.a.pk}')
        self.assertEqual(antwort.status_code, 200)
        self.assertEqual(antwort.data['eigentuemer_id'], str(self.a.pk))
        self.assertTrue(antwort.data['durch_bevollmaechtigten'])
        self.assertTrue(antwort.data['kann_erteilen'])
        self.assertEqual(self.client.get(
            f'/api/v1/portal/sepa-mandat/?eigentuemer={self.c.pk}').status_code, 404)

    def test_anfordern_referenz_pnr_a_mail_an_bevollmaechtigten(self):
        Person.objects.filter(pk=self.a.pk).update(personennummer='100234')
        self.a.refresh_from_db()
        antwort = self.anfordern(self.a)
        self.assertEqual(antwort.status_code, 200, antwort.data)
        antrag = Antrag.objects.get()
        self.assertEqual(antrag.person, self.a)
        self.assertEqual(antrag.zugang, self.zugang_bev)
        self.assertEqual(antrag.mandatsreferenz, 'PORTAL-100234-001')
        self.assertEqual(antrag.kontoinhaber_name, self.a.name)
        self.assertEqual(antrag.empfaenger_email, 'bevollmaechtigter@example.org')
        self.assertEqual(antrag.mandatstext_version, 'SEPA-CORE-PORTAL-2')
        self.assertIn(f'Erteilt durch {self.bev.name} als Bevollmächtigter des Kontoinhabers',
                      antrag.mandatstext)
        self.assertIn(f'Kontoinhaber: {self.a.name}', antrag.mandatstext)
        self.assertEqual(mail.outbox[0].to, ['bevollmaechtigter@example.org'])
        self.assertIn('bevollmächtigt', mail.outbox[0].body)
        self.assertEqual(SEPAMandat.objects.count(), 0)

    def test_text_ohne_zusatz_beim_eigentuemer(self):
        self.als(self.session_c)
        self.client.post('/api/v1/portal/sepa-mandat/anfordern/',
                         {'schluessel': 'alle', 'iban': IBAN_A, 'bic': 'COBADEFFXXX'}, format='json')
        antrag = Antrag.objects.get()
        self.assertNotIn('Bevollmächtigter', antrag.mandatstext)
        self.assertEqual(antrag.person, self.c)

    def test_ohne_eigentuemer_bei_zwei_400_fremder_404(self):
        self.assertEqual(self.anfordern().status_code, 400)
        self.assertEqual(self.anfordern(self.c).status_code, 404)
        self.assertFalse(Antrag.objects.exists())

    def test_bestaetigen_klappt_audit_und_aufgabe(self):
        self.assertEqual(self.anfordern(self.a).status_code, 200)
        vorschau = APIClient().get(f'/api/v1/portal/sepa-mandat/bestaetigen/{self.letzter_token()}/')
        self.assertTrue(vorschau.data['durch_bevollmaechtigten'])
        self.assertEqual(vorschau.data['bevollmaechtigter_name'], self.bev.name)
        self.assertEqual(vorschau.data['kontoinhaber_name'], self.a.name)

        mail.outbox.clear()
        antwort = self.bestaetigen(self.letzter_token())
        self.assertEqual(antwort.status_code, 200, antwort.data)

        mandat = SEPAMandat.objects.get()
        self.assertEqual(mandat.person, self.a)
        self.assertEqual(mandat.iban, IBAN_A)
        self.a.refresh_from_db()
        self.assertEqual(self.a.ibans[0], IBAN_A)
        for feld in ('iban', 'sepa_mandat'):
            audit = PersonStammdatenAenderung.objects.get(feld=feld)
            self.assertEqual(audit.person, self.a)
            self.assertEqual(audit.zugang, self.zugang_bev)
            self.assertEqual(audit.quelle, 'Portal-Bevollmächtigter')
        aufgabe = FrontofficeAufgabe.objects.get()
        self.assertIn('Bankdaten durch Bevollmächtigten geändert', aufgabe.beschreibung)
        # Bestätigungsmail an den Bevollmächtigten, keine Info-Mail an den Eigentümer (F6).
        self.assertEqual([m.to for m in mail.outbox], [['bevollmaechtigter@example.org']])

    def test_nach_austragen_zwischen_anfordern_und_bestaetigen_verworfen(self):
        self.assertEqual(self.anfordern(self.a).status_code, 200)
        token = self.letzter_token()
        self.a.zustellungsbevollmaechtigter = None
        self.a.save()

        antwort = self.bestaetigen(token)
        self.assertEqual(antwort.status_code, 400)
        self.assertFalse(SEPAMandat.objects.exists())
        self.assertEqual(Antrag.objects.get().status, Antrag.STATUS_VERWORFEN)
        self.assertFalse(PersonStammdatenAenderung.objects.filter(feld='sepa_mandat').exists())

    def test_eine_offene_anfrage_je_zugang_neue_verwirft_alte(self):
        self.anfordern(self.a)
        self.anfordern(self.b)
        stati = sorted(Antrag.objects.values_list('person__nachname', 'status'))
        self.assertEqual(stati, [('Alpha', 'verworfen'), ('Beta', 'offen')])


# ---------------------------------------------------------------------------
# Vorgänge
# ---------------------------------------------------------------------------

class VorgangBevollmaechtigterTest(BevollmaechtigterBasis):
    def setUp(self):
        super().setUp()
        self.typ = VorgangTyp.objects.create(
            code='bev-melde', bezeichnung='Mängelmeldung', portal_erstellbar=True, aktiv=True)

    def anlegen(self, einheit, **extra):
        daten = {'typ_id': str(self.typ.id), 'betreff': 'Heizung', 'beschreibung': 'Kalt',
                 'einheit_id': str(einheit.id), **extra}
        return self.client.post('/api/v1/portal/vorgaenge/', daten, format='json')

    def test_einheit_von_a_person_a_mit_vorspann(self):
        antwort = self.anlegen(self.e1)
        self.assertEqual(antwort.status_code, 201, antwort.data)
        vorgang = Vorgang.objects.get()
        self.assertEqual(vorgang.person, self.a)
        self.assertTrue(vorgang.beschreibung.startswith(
            f'Eingereicht über das Portal von {self.bev.name} (Zustellungsbevollmächtigter)'))
        self.assertTrue(vorgang.beschreibung.endswith('Kalt'))
        self.assertEqual(antwort.data['eigentuemer_id'], str(self.a.pk))
        self.assertEqual(antwort.data['eigentuemer_name'], self.a.name)

    def test_fremde_einheit_400_und_fremder_eigentuemer_404(self):
        self.assertEqual(self.anlegen(self.e3).status_code, 400)
        self.assertEqual(self.anlegen(self.e1, eigentuemer_id=str(self.c.pk)).status_code, 404)
        self.assertFalse(Vorgang.objects.exists())

    def test_miteigentuemer_beide_vertreten_verlangt_wahl(self):
        verknuepfe(self.b, self.e1, ende=date(2099, 1, 1))
        self.assertEqual(self.anlegen(self.e1).status_code, 400)
        antwort = self.anlegen(self.e1, eigentuemer_id=str(self.b.pk))
        self.assertEqual(antwort.status_code, 201, antwort.data)
        self.assertEqual(Vorgang.objects.get().person, self.b)

    def test_liste_detail_antwort_und_isolation(self):
        self.anlegen(self.e1)
        self.anlegen(self.e2)
        # Vorgang des fremden Eigentümers C, sichtbar im Portal
        fremd = Vorgang.objects.create(
            typ=self.typ, betreff='Fremd', objekt=self.objekt, einheit=self.e3,
            person=self.c, portal_sichtbar=True, erstellt_von=self.user, quelle='portal')
        liste = self.client.get('/api/v1/portal/vorgaenge/')
        self.assertEqual(len(liste.data), 2)
        nur_a = self.client.get(f'/api/v1/portal/vorgaenge/?eigentuemer={self.a.pk}')
        self.assertEqual(len(nur_a.data), 1)
        self.assertEqual(self.client.get(
            f'/api/v1/portal/vorgaenge/?eigentuemer={self.c.pk}').status_code, 404)
        self.assertEqual(self.client.get(f'/api/v1/portal/vorgaenge/{fremd.id}/').status_code, 404)

        eigener = Vorgang.objects.filter(person=self.a).get()
        self.assertEqual(self.client.get(f'/api/v1/portal/vorgaenge/{eigener.id}/').status_code, 200)
        antwort = self.client.post(f'/api/v1/portal/vorgaenge/{eigener.id}/antwort/',
                                   {'text': 'Danke'}, format='json')
        self.assertEqual(antwort.status_code, 201, antwort.data)
        ereignis = eigener.ereignisse.get(typ='portal_antwort')
        self.assertTrue(ereignis.text.startswith('Eingereicht über das Portal von'))
        self.assertTrue(ereignis.text.endswith('Danke'))


# ---------------------------------------------------------------------------
# Einwilligung
# ---------------------------------------------------------------------------

@override_settings(PORTAL_EINWILLIGUNG_AKTIV=True)
class EinwilligungBevollmaechtigterTest(BevollmaechtigterBasis):
    URL = '/api/v1/portal/einwilligung/'

    def test_get_liefert_rolle_vertretene_und_textvariante(self):
        antwort = self.client.get(self.URL)
        self.assertEqual(antwort.status_code, 200)
        self.assertEqual(antwort.data['rolle'], 'bevollmaechtigter')
        self.assertEqual(len(antwort.data['vertretene']), 2)
        texte = antwort.data['texte']
        self.assertEqual(texte['version'], einwilligung_text.TEXT_VERSION_BEVOLLMAECHTIGTER)
        self.assertIn(f'{self.a.name}, {self.b.name}', texte['zustellung']['haken'])
        self.assertIn('gehen an mich als Zustellungsbevollmächtigten',
                      texte['zustellung']['erlaeuterung'])

    def test_eigentuemer_behaelt_standardtext(self):
        self.als(self.session_c)
        texte = self.client.get(self.URL).data['texte']
        self.assertEqual(texte['version'], einwilligung_text.TEXT_VERSION)
        self.assertNotIn('vertretenen', texte['zustellung']['haken'])

    def test_zeile_gehoert_dem_bevollmaechtigten_text_hash_passt(self):
        antwort = self.client.post(self.URL, {'zustellung': True}, format='json')
        self.assertEqual(antwort.status_code, 201, antwort.data)
        zeile = PortalEinwilligung.objects.get(zugang=self.zugang_bev, art='portal_zustellung')
        self.assertEqual(zeile.person, self.bev)
        self.assertEqual(zeile.text_version, einwilligung_text.TEXT_VERSION_BEVOLLMAECHTIGTER)
        self.assertIn(self.a.name, zeile.text)
        self.assertEqual(zeile.text_sha256, einwilligung_text.sha256_hex(zeile.text))
        self.assertFalse(einwilligung_service.einwilligung_erforderlich(self.zugang_bev))
        self.assertTrue(einwilligung_service.zustellung_gueltig(self.zugang_bev))

    def test_sperre_gilt_auch_fuer_bevollmaechtigten_kontext_ist_frei(self):
        self.assertEqual(self.client.get('/api/v1/portal/meine-einheiten/').status_code, 403)
        self.assertEqual(self.client.get('/api/v1/portal/kontext/').status_code, 200)

    def test_widerruf_erzeugt_aufgaben_fuer_objekte_von_a_und_b(self):
        zweites = erstelle_objekt('BEV002', 'WEG Zweitweg')
        verknuepfe(self.b, erstelle_einheit(zweites, '0001'))
        self.client.post(self.URL, {'zustellung': True}, format='json')
        antwort = self.client.post('/api/v1/portal/meine-daten/zustellung/widerrufen/')
        self.assertEqual(antwort.status_code, 200, antwort.data)
        objekte = set(FrontofficeAufgabe.objects.values_list('objekt__objektnummer', flat=True))
        self.assertEqual(objekte, {'BEV001', 'BEV002'})
        beschreibung = FrontofficeAufgabe.objects.first().beschreibung
        self.assertIn('Zustellungsbevollmächtigter', beschreibung)
        self.assertIn(self.a.name, beschreibung)
        self.assertNotIn(self.c.name, beschreibung)


# ---------------------------------------------------------------------------
# Altes Routing
# ---------------------------------------------------------------------------

class AltesRoutingTest(BevollmaechtigterBasis):
    def test_bevollmaechtigter_mit_aktivem_zugang_wird_nicht_portal_geroutet(self):
        from apps.korrespondenz.services import zustell_service

        def frisch(person):  # der Reverse-Cache von person.portal_zugang wäre veraltet
            return Person.objects.get(pk=person.pk)

        self.zugang_bev.refresh_from_db()
        self.assertEqual(self.zugang_bev.status, 'aktiv')
        self.assertNotEqual(zustell_service.automatischer_kanal(frisch(self.bev)), 'portal')
        # Schalter aus: auch der Eigentümer (Typ 100) mit aktivem Zugang nicht.
        self.assertNotEqual(zustell_service.automatischer_kanal(frisch(self.c)), 'portal')
