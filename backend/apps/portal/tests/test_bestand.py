"""Frühere Dokumente stehen nach der Registrierung im Postfach, aber nie als „neu“."""
from datetime import timedelta
from unittest import mock

from django.core import mail
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.korrespondenz.models import Schreiben
from apps.korrespondenz.services import zustell_service
from apps.korrespondenz.tests.basis_versand import VersandTestBasis, neue_person
from apps.korrespondenz.tests.test_versand import VersandTestMixin
from apps.portal import tasks
from apps.portal.models import PortalZustellung as PZ
from apps.portal.services import bestand_service, postfach_service, zugang_service
from apps.portal.services.postfach_service import PostfachFehler


@override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
class BestandTest(VersandTestMixin, VersandTestBasis):

    def setUp(self):
        self.mail_aktiv()
        self.person = neue_person('Spaet', email='spaet@example.org')

    def versendet(self, person=None, status='versendet', **kw):
        s = self.freigegeben(person=person, **kw)
        Schreiben.objects.filter(pk=s.pk).update(
            status=status, versendet_am=timezone.now() - timedelta(days=40))
        s.refresh_from_db()
        return s

    def anmelden(self, person=None):
        _, token = zugang_service.lade_ein(person or self.person)
        c = APIClient()
        antwort = c.post('/api/v1/portal/auth/magic-link/verify/', {'token': token.token}, format='json')
        self.assertEqual(antwort.status_code, 200, antwort.content)
        c.credentials(HTTP_AUTHORIZATION=f"Portal {antwort.json()['token']}")
        return c

    def zustimmen(self, c):
        antwort = c.post('/api/v1/portal/einwilligung/',
                         {'zustellung': True, 'zusatzkopie': 'post'}, format='json')
        self.assertEqual(antwort.status_code, 201, antwort.content)

    def liste(self, c, **params):
        antwort = c.get('/api/v1/portal/dokumente/', params)
        self.assertEqual(antwort.status_code, 200, antwort.content)
        return antwort.json()

    def test_erstregistrierung_zeigt_fruehere_briefe_nicht_als_neu(self):
        s = self.versendet()
        self.versendet(person=neue_person('Fremd', email='fremd@example.org'), kanal_standard='brief')
        c = self.anmelden()
        self.assertFalse(PZ.objects.exists())       # ohne Zustimmung nichts
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.zustimmen(c)
        liste = self.liste(c)
        self.assertEqual(len(liste), 1)
        self.assertFalse(liste[0]['neu'])
        self.assertEqual(self.liste(c, ungelesen='true'), [])
        z = PZ.objects.get()
        self.assertEqual((z.schreiben_id, z.bereitgestellt_am, z.kopie_status),
                         (s.pk, s.versendet_am, 'nicht_noetig'))
        self.assertEqual(mail.outbox, [])
        datei = c.get(f'/api/v1/portal/dokumente/{z.pk}/datei/')
        self.assertEqual(datei.status_code, 200)
        self.assertTrue(b''.join(datei.streaming_content).startswith(b'%PDF'))

    def test_keine_erinnerung_und_keine_benachrichtigung(self):
        self.versendet()
        self.zustimmen(self.anmelden())
        z = PZ.objects.get()
        mail.outbox.clear()
        tasks.benachrichtige_zustellung(str(z.pk))
        postfach_service.erinnere_ungeoeffnete()
        with self.assertRaises(PostfachFehler):
            postfach_service.wiederhole_benachrichtigung(z)
        self.assertEqual(mail.outbox, [])

    def test_naechste_anmeldung_traegt_nach_aber_nie_doppelt(self):
        c = self.anmelden()
        self.zustimmen(c)
        self.versendet()
        self.assertEqual(self.liste(c), [])
        c = self.anmelden()
        self.assertEqual(len(self.liste(c)), 1)
        self.anmelden()
        self.assertEqual(PZ.objects.count(), 1)

    def test_neue_zustellung_nach_registrierung_ist_neu(self):
        self.versendet()
        c = self.anmelden()
        self.zustimmen(c)
        s = self.freigegeben(kanal_standard='brief')
        self.anmelden()     # Versand läuft noch: darf nicht als früheres Dokument gelten
        with mock.patch('apps.portal.tasks.benachrichtige_zustellung.delay'):
            zustell_service.zustelle(s, self.user)
        self.assertEqual([d['neu'] for d in self.liste(c)], [True, False])

    def test_gescheitertes_schreiben_spaeter_echt_zugestellt(self):
        s = self.versendet(status='versand_fehlgeschlagen')
        c = self.anmelden()
        self.zustimmen(c)
        self.assertFalse(self.liste(c)[0]['neu'])
        with mock.patch('apps.portal.tasks.benachrichtige_zustellung.delay'):
            zustell_service.zustelle(s, self.user)
        liste = self.liste(c)
        self.assertEqual((len(liste), liste[0]['neu']), (1, True))

    def test_zurueckgezogenes_kommt_nicht_wieder(self):
        self.versendet()
        c = self.anmelden()
        self.zustimmen(c)
        postfach_service.zurueckziehen(PZ.objects.get(), 'falscher Empfänger', self.user)
        c = self.anmelden()
        self.assertEqual(self.liste(c), [])

    def test_schalter_aus_traegt_nichts_nach_spaeter_schon(self):
        self.versendet()
        with override_settings(PORTAL_ZUSTELLUNG_AKTIV=False):
            self.zustimmen(self.anmelden())
            self.assertFalse(PZ.objects.exists())
        self.assertEqual(len(self.liste(self.anmelden())), 1)

    def test_fehler_verhindert_die_anmeldung_nicht(self):
        with mock.patch.object(bestand_service, 'trage_nach', side_effect=RuntimeError('kaputt')):
            self.zustimmen(self.anmelden())
