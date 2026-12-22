"""
Tests des Portal-Postfachs (P3a): Spec Kap. 9 Nr. 9-12 und 14a, Idempotenz,
Abruf-Nachweis, Bevollmächtigter (Architektur 10.5), Verwaltung, Porto-Staffel.
"""
import shutil
import tempfile
from datetime import date, timedelta
from unittest import mock

import pymupdf
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from apps.buchhaltung.models import FrontofficeAufgabe
from apps.dokumente.models import Dokument
from apps.portal.models import (
    EinwilligungUnveraenderlich, PortalDokumentAbruf, PortalZustellung, PortoStaffel,
)
from apps.portal.services import (
    mail_service, postfach_service, zugang_service, zustellweg_service,
)
from apps.portal.services.postfach_service import PostfachFehler
from apps.portal import tasks
from .basis import erstelle_eigentuemer, erstelle_einheit, erstelle_objekt, verknuepfe
from .test_bevollmaechtigter import erstelle_bevollmaechtigten, trage_ein

User = get_user_model()
PZ = PortalZustellung
EINWILLIGUNG_URL = '/api/v1/portal/einwilligung/'
DOKUMENTE_URL = '/api/v1/portal/dokumente/'
ZUSTELLUNGEN_URL = '/api/v1/portal-verwaltung/zustellungen/'
STAFFEL_URL = '/api/v1/portal-verwaltung/porto-staffel/'
TMP_MEDIA = tempfile.mkdtemp(prefix='portal_postfach_test_')


def tearDownModule():
    shutil.rmtree(TMP_MEDIA, ignore_errors=True)


def pdf_bytes(seiten: int) -> bytes:
    with pymupdf.open() as doc:
        for nr in range(seiten):
            doc.new_page().insert_text((72, 72), f'Seite {nr + 1}')
        return doc.tobytes()


def melde_an(person):
    zugang, token = zugang_service.lade_ein(person)
    session, _, _ = zugang_service.melde_an(token.token)
    return zugang, session


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class PostfachBasis(APITestCase):
    def setUp(self):
        cache.clear()
        mail.outbox.clear()
        self.user = User.objects.create_user(username='postfach-test', password='x',
                                             is_staff=True, is_superuser=True)
        self.objekt = erstelle_objekt('PF001', 'WEG Postfachweg 1')
        self.einheit = erstelle_einheit(self.objekt, '0001', 'EG links')
        self.a = erstelle_eigentuemer('Alpha', 'alpha@example.org', 'P-PF-A')
        self.ev_a = verknuepfe(self.a, self.einheit)
        self.zugang_a, self.session_a = melde_an(self.a)
        self.als(self.session_a)
        self.stimme_zu('keine')
        self.doc = self.neues_dokument(3, 'Abrechnung.pdf')
        self.verwaltung = APIClient()
        self.verwaltung.force_authenticate(self.user)

    def als(self, session):
        self.client.credentials(
            HTTP_AUTHORIZATION=f'Portal {session.token}',
            HTTP_USER_AGENT='TestAgent/1.0', REMOTE_ADDR='203.0.113.7',
        )

    def stimme_zu(self, kopie='keine'):
        antwort = self.client.post(
            EINWILLIGUNG_URL, {'zustellung': True, 'zusatzkopie': kopie}, format='json')
        self.assertIn(antwort.status_code, (200, 201), antwort.data)

    def neues_dokument(self, seiten=3, name='Dok.pdf', **extra) -> Dokument:
        return Dokument.objects.create(
            datei=ContentFile(pdf_bytes(seiten), name=name), dateiname=name,
            titel=name.removesuffix('.pdf'), kategorie='Abrechnung', objekt=self.objekt,
            hochgeladen_von=self.user, **extra,
        )

    def bereit(self, person=None, dokument=None, **kw):
        kw.setdefault('quelle', 'manuell')
        kw.setdefault('titel', 'Abrechnung 2025')
        kw.setdefault('objekt', self.objekt)
        with mock.patch('apps.portal.tasks.benachrichtige_zustellung.delay'):
            with self.captureOnCommitCallbacks(execute=True):
                return postfach_service.stelle_bereit(
                    person or self.a, dokument or self.doc, **kw)

    def staffel(self, gueltig_ab, stufen):
        for bis, cent in stufen:
            PortoStaffel.objects.create(
                bezeichnung=f'bis {bis}', bis_blatt=bis, preis_cent=cent,
                gueltig_ab=gueltig_ab, erstellt_von=self.user)


# ---------------------------------------------------------------------------
# portal_moeglich
# ---------------------------------------------------------------------------

class PortalMoeglichTest(PostfachBasis):
    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=False)
    def test_schalter_aus(self):
        self.assertFalse(zustellweg_service.portal_moeglich(self.a))

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
    def test_schalter_an_mit_zustimmung(self):
        self.assertTrue(zustellweg_service.portal_moeglich(self.a))

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
    def test_ohne_zustimmung(self):
        b = erstelle_eigentuemer('Beta', 'beta@example.org', 'P-PF-B')
        melde_an(b)
        self.assertFalse(zustellweg_service.portal_moeglich(b))
        self.assertEqual(zustellweg_service.ablehnungsgrund(b),
                         'Die Zustimmung zur Zustellung über das Portal fehlt.')

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
    def test_widerrufen_nicht_mehr_moeglich(self):
        self.client.post('/api/v1/portal/meine-daten/zustellung/widerrufen/')
        self.assertFalse(zustellweg_service.portal_moeglich(self.a))

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
    def test_ohne_zugang_und_nicht_angenommen(self):
        c = erstelle_eigentuemer('Gamma', 'gamma@example.org', 'P-PF-C')
        self.assertFalse(zustellweg_service.portal_moeglich(c))
        zugang_service.lade_ein(c)  # eingeladen, nicht angenommen
        self.assertFalse(zustellweg_service.portal_moeglich(c))

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
    def test_gesperrter_zugang(self):
        self.zugang_a.aktiv = False
        self.zugang_a.save()
        self.assertFalse(zustellweg_service.portal_moeglich(self.a))

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
    def test_ruhender_eigentuemer_und_typ_500(self):
        bev = erstelle_bevollmaechtigten()
        trage_ein(self.a, bev)
        _, session_bev = melde_an(bev)
        self.assertFalse(zustellweg_service.portal_moeglich(self.a))   # Eigentümer ruht
        self.assertFalse(zustellweg_service.portal_moeglich(bev))      # noch ohne Zustimmung
        self.als(session_bev)
        self.stimme_zu('keine')
        self.assertTrue(zustellweg_service.portal_moeglich(bev))       # Typ 500 ok
        self.assertEqual(zustellweg_service.zugang_fuer_empfaenger(self.a).person, bev)

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
    def test_ohne_login_mail(self):
        self.a.email = ''
        self.a.emails = []
        self.a.save()
        self.assertFalse(zustellweg_service.portal_moeglich(self.a))

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
    def test_anderer_typ(self):
        self.a.person_typ = '200'
        self.a.save()
        self.assertFalse(zustellweg_service.portal_moeglich(self.a))


# ---------------------------------------------------------------------------
# stelle_bereit, Idempotenz, Seiten
# ---------------------------------------------------------------------------

class StelleBereitTest(PostfachBasis):
    def test_legt_zeile_an(self):
        z = self.bereit(kategorie='Abrechnung', einheit=self.einheit)
        self.assertEqual((z.person, z.zugang), (self.a, self.zugang_a))
        self.assertEqual((z.seiten, z.blatt, z.doppelseitig), (3, 3, False))
        self.assertEqual(z.kopie_kanal, 'keine')
        self.assertEqual(z.kopie_status, 'nicht_noetig')
        self.assertIsNone(z.porto_cent)
        self.assertIsNone(z.kosten_cent)
        self.assertEqual(z.einwilligung.art, 'portal_zustellung')
        self.assertIsNone(z.benachrichtigt_am)

    def test_idempotent_und_nur_ein_task(self):
        with mock.patch('apps.portal.tasks.benachrichtige_zustellung.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                z1 = postfach_service.stelle_bereit(
                    self.a, self.doc, quelle='manuell', titel='T', objekt=self.objekt)
                z2 = postfach_service.stelle_bereit(
                    self.a, self.doc, quelle='manuell', titel='T', objekt=self.objekt)
        self.assertEqual(z1.pk, z2.pk)
        self.assertEqual(PZ.objects.count(), 1)
        delay.assert_called_once_with(str(z1.pk))

    def test_unique_in_der_datenbank(self):
        z = self.bereit()
        with self.assertRaises(IntegrityError), transaction.atomic():
            PZ.objects.create(
                zugang=z.zugang, person=z.person, quelle='manuell', dokument=z.dokument,
                titel='x', einwilligung=z.einwilligung)

    def test_nach_rueckzug_wieder_bereitstellbar(self):
        z = self.bereit()
        postfach_service.zurueckziehen(z, 'falsch', self.user)
        z2 = self.bereit()
        self.assertNotEqual(z.pk, z2.pk)
        self.assertEqual(PZ.objects.count(), 2)

    @override_settings(PORTAL_POST_DRUCK_DOPPELSEITIG=True)
    def test_doppelseitig_blatt(self):
        z = self.bereit()
        self.assertEqual((z.seiten, z.blatt, z.doppelseitig), (3, 2, True))

    def test_ohne_zustimmung_fehler(self):
        b = erstelle_eigentuemer('Beta', 'beta@example.org', 'P-PF-B')
        melde_an(b)
        with self.assertRaises(PostfachFehler):
            postfach_service.stelle_bereit(b, self.doc, quelle='manuell', titel='T')

    def test_ohne_zugang_fehler(self):
        c = erstelle_eigentuemer('Gamma', 'gamma@example.org', 'P-PF-C')
        with self.assertRaises(PostfachFehler):
            postfach_service.stelle_bereit(c, self.doc, quelle='manuell', titel='T')

    def test_kein_pdf_fehler(self):
        kein_pdf = Dokument.objects.create(
            datei=ContentFile(b'kein pdf', name='n.txt'), dateiname='n.txt',
            kategorie='x', objekt=self.objekt, hochgeladen_von=self.user)
        with self.assertRaises(PostfachFehler):
            self.bereit(dokument=kein_pdf)
        self.assertEqual(PZ.objects.count(), 0)


# ---------------------------------------------------------------------------
# Benachrichtigung (Spec 9 Nr. 9 und 12)
# ---------------------------------------------------------------------------

class BenachrichtigungTest(PostfachBasis):
    def test_erfolg_eine_mail_ohne_inhalt_und_ohne_fiktion(self):
        z = self.bereit()
        tasks.benachrichtige_zustellung(str(z.pk))
        tasks.benachrichtige_zustellung(str(z.pk))  # idempotent
        z.refresh_from_db()
        self.assertIsNotNone(z.benachrichtigt_am)
        self.assertEqual(len(mail.outbox), 1)
        nachricht = mail.outbox[0]
        self.assertEqual(nachricht.to, ['alpha@example.org'])
        self.assertIn('Abrechnung 2025', nachricht.body)
        self.assertIn('/portal', nachricht.body)
        self.assertEqual(nachricht.attachments, [])
        for text in ('zugestellt', 'Frist'):
            self.assertNotIn(text, nachricht.body)

    def test_9_mailfehler_vermerkt_eine_aufgabe_keine_erinnerung(self):
        z = self.bereit()
        with mock.patch.object(mail_service, '_sende', side_effect=RuntimeError('SMTP down')):
            tasks.benachrichtige_zustellung(str(z.pk))
            tasks.benachrichtige_zustellung(str(z.pk))
        z.refresh_from_db()
        self.assertIsNone(z.benachrichtigt_am)
        self.assertIn('SMTP down', z.benachrichtigung_fehler)
        aufgaben = FrontofficeAufgabe.objects.filter(aufgabe_typ='portal_zustellung')
        self.assertEqual(aufgaben.count(), 1)
        self.assertEqual(aufgaben.first().objekt, self.objekt)
        # Erinnerung nur nach erfolgreicher Benachrichtigung
        PZ.objects.filter(pk=z.pk).update(bereitgestellt_am=timezone.now() - timedelta(days=10))
        self.assertEqual(postfach_service.erinnere_ungeoeffnete()['erinnert'], 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_nicht_konfigurierter_versand_wird_vermerkt(self):
        z = self.bereit()
        with mock.patch.object(mail_service, '_sende',
                               side_effect=mail_service.VersandNichtKonfiguriert('kein SMTP')):
            tasks.benachrichtige_zustellung(str(z.pk))
        z.refresh_from_db()
        self.assertEqual(z.benachrichtigung_fehler, 'kein SMTP')

    def test_wiederholen_nach_fehler(self):
        z = self.bereit()
        with mock.patch.object(mail_service, '_sende', side_effect=RuntimeError('boom')):
            tasks.benachrichtige_zustellung(str(z.pk))
        antwort = self.verwaltung.post(f'{ZUSTELLUNGEN_URL}{z.pk}/benachrichtigung-wiederholen/')
        self.assertEqual(antwort.status_code, 200, antwort.data)
        self.assertEqual(antwort.data['status'], 'benachrichtigt')
        self.assertEqual(antwort.data['benachrichtigung_fehler'], '')
        self.assertEqual(len(mail.outbox), 1)
        # bereits benachrichtigt → 400
        self.assertEqual(
            self.verwaltung.post(f'{ZUSTELLUNGEN_URL}{z.pk}/benachrichtigung-wiederholen/').status_code,
            400)

    def test_zurueckgezogen_wird_nicht_benachrichtigt(self):
        z = self.bereit()
        postfach_service.zurueckziehen(z, 'Irrtum', self.user)
        tasks.benachrichtige_zustellung(str(z.pk))
        self.assertEqual(len(mail.outbox), 0)

    def test_12_kopie_email_haengt_pdf_an(self):
        self.stimme_zu('email')
        z = self.bereit()
        self.assertEqual(z.kopie_kanal, 'email')
        tasks.benachrichtige_zustellung(str(z.pk))
        anhang = mail.outbox[0].attachments
        self.assertEqual(len(anhang), 1)
        name, inhalt, mime = anhang[0]
        self.assertEqual((name, mime), ('Abrechnung.pdf', 'application/pdf'))
        with pymupdf.open(stream=inhalt, filetype='pdf') as pdf:
            self.assertEqual(pdf.page_count, 3)

    def test_4_aenderung_der_kopie_wirkt_nur_auf_neue(self):
        z1 = self.bereit()
        self.stimme_zu('email')
        z2 = self.bereit(dokument=self.neues_dokument(1, 'Zwei.pdf'))
        self.assertEqual((z1.kopie_kanal, z2.kopie_kanal), ('keine', 'email'))

    def test_12_kopie_post_offen_mit_seiten_und_ohne_anhang(self):
        self.stimme_zu('post')
        z = self.bereit()
        self.assertEqual((z.kopie_kanal, z.kopie_status, z.seiten), ('post', 'offen', 3))
        tasks.benachrichtige_zustellung(str(z.pk))
        self.assertEqual(mail.outbox[0].attachments, [])

    def test_vermerke_postkopie(self):
        self.stimme_zu('post')
        self.staffel(date(2020, 1, 1), [(10, 150)])
        z = self.bereit()
        postfach_service.vermerke_postkopie(z)
        z.refresh_from_db()
        self.assertEqual(z.kopie_status, 'erledigt')
        postfach_service.vermerke_postkopie(z, fehler='keine Anschrift')
        z.refresh_from_db()
        self.assertEqual((z.kopie_status, z.kopie_fehler), ('fehlgeschlagen', 'keine Anschrift'))
        self.assertEqual(FrontofficeAufgabe.objects.filter(
            aufgabe_typ='portal_zustellung').count(), 1)


# ---------------------------------------------------------------------------
# Erinnerung (Spec 9 Nr. 10)
# ---------------------------------------------------------------------------

class ErinnerungTest(PostfachBasis):
    def benachrichtigt(self, tage=4, **kw):
        z = self.bereit(**kw)
        tasks.benachrichtige_zustellung(str(z.pk))
        mail.outbox.clear()
        PZ.objects.filter(pk=z.pk).update(
            benachrichtigt_am=timezone.now() - timedelta(days=tage))
        z.refresh_from_db()
        return z

    def test_10_genau_eine_erinnerung(self):
        z = self.benachrichtigt()
        self.assertEqual(tasks.erinnere_ungeoeffnete()['erinnert'], 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Erinnerung', mail.outbox[0].subject)
        z.refresh_from_db()
        self.assertIsNotNone(z.erinnert_am)
        tasks.erinnere_ungeoeffnete()
        self.assertEqual(len(mail.outbox), 1)

    def test_vor_ablauf_keine_erinnerung(self):
        self.benachrichtigt(tage=2)
        tasks.erinnere_ungeoeffnete()
        self.assertEqual(len(mail.outbox), 0)

    def test_mit_abruf_keine_erinnerung(self):
        z = self.benachrichtigt()
        antwort = self.client.get(f'{DOKUMENTE_URL}{z.pk}/datei/')
        self.assertEqual(antwort.status_code, 200)
        tasks.erinnere_ungeoeffnete()
        self.assertEqual(len(mail.outbox), 0)

    def test_zurueckgezogen_keine_erinnerung(self):
        z = self.benachrichtigt()
        postfach_service.zurueckziehen(z, 'Irrtum', self.user)
        tasks.erinnere_ungeoeffnete()
        self.assertEqual(len(mail.outbox), 0)

    def test_widerrufene_zustimmung_keine_erinnerung(self):
        self.benachrichtigt()
        self.client.post('/api/v1/portal/meine-daten/zustellung/widerrufen/')
        tasks.erinnere_ungeoeffnete()
        self.assertEqual(len(mail.outbox), 0)

    def test_ruhender_zugang_keine_erinnerung(self):
        self.benachrichtigt()
        trage_ein(self.a, erstelle_bevollmaechtigten())
        tasks.erinnere_ungeoeffnete()
        self.assertEqual(len(mail.outbox), 0)

    def test_erinnerungsfehler_einmal_aufgabe_und_wiederholung(self):
        z = self.benachrichtigt()
        with mock.patch.object(mail_service, '_sende', side_effect=RuntimeError('boom')):
            self.assertEqual(tasks.erinnere_ungeoeffnete()['fehler'], 1)
            tasks.erinnere_ungeoeffnete()
        z.refresh_from_db()
        self.assertIsNone(z.erinnert_am)
        self.assertIn('boom', z.erinnerung_fehler)
        self.assertEqual(FrontofficeAufgabe.objects.filter(
            aufgabe_typ='portal_zustellung').count(), 1)
        tasks.erinnere_ungeoeffnete()  # Versand klappt wieder
        self.assertEqual(len(mail.outbox), 1)

    def test_beat_eintrag_und_task_registriert(self):
        eintrag = settings.CELERY_BEAT_SCHEDULE['portal-erinnerung-taeglich-08uhr']
        self.assertEqual(eintrag['task'], 'portal.erinnere_ungeoeffnete')
        from config.celery import app
        self.assertIn('portal.erinnere_ungeoeffnete', app.tasks)
        self.assertIn('portal.benachrichtige_zustellung', app.tasks)


# ---------------------------------------------------------------------------
# Portal-Endpunkte (Spec 9 Nr. 11)
# ---------------------------------------------------------------------------

class PortalEndpunkteTest(PostfachBasis):
    def setUp(self):
        super().setUp()
        self.b = erstelle_eigentuemer('Beta', 'beta@example.org', 'P-PF-B')
        verknuepfe(self.b, erstelle_einheit(self.objekt, '0002', 'EG rechts'))
        self.zugang_b, self.session_b = melde_an(self.b)
        self.als(self.session_b)
        self.stimme_zu('keine')
        self.als(self.session_a)

    def test_liste_felder_und_neu_flag(self):
        z = self.bereit(einheit=self.einheit, kategorie='Abrechnung')
        antwort = self.client.get(DOKUMENTE_URL)
        self.assertEqual(antwort.status_code, 200)
        zeile = antwort.data[0]
        self.assertEqual(zeile['id'], str(z.pk))
        self.assertEqual(zeile['titel'], 'Abrechnung 2025')
        self.assertEqual(zeile['kategorie'], 'Abrechnung')
        self.assertEqual(str(zeile['eigentuemer_id']), str(self.a.pk))
        self.assertEqual(zeile['eigentuemer_name'], self.a.name)
        self.assertEqual(zeile['objekt_bezeichnung'], 'WEG Postfachweg 1')
        self.assertIn('0001', zeile['einheit_bezeichnung'])
        self.assertTrue(zeile['neu'])
        self.assertIsNone(zeile['zuerst_abgerufen_am'])
        self.assertIn('bereitgestellt_am', zeile)

    def test_filter_ungelesen_und_einheit(self):
        z1 = self.bereit(einheit=self.einheit)
        z2 = self.bereit(dokument=self.neues_dokument(1, 'Zwei.pdf'), titel='Zwei')
        self.client.get(f'{DOKUMENTE_URL}{z1.pk}/datei/')
        ungelesen = self.client.get(DOKUMENTE_URL, {'ungelesen': 'true'}).data
        self.assertEqual([d['id'] for d in ungelesen], [str(z2.pk)])
        gelesen = self.client.get(DOKUMENTE_URL).data
        self.assertEqual(len(gelesen), 2)
        self.assertFalse([d for d in gelesen if d['id'] == str(z1.pk)][0]['neu'])
        nach_einheit = self.client.get(DOKUMENTE_URL, {'einheit': str(self.einheit.pk)}).data
        self.assertEqual([d['id'] for d in nach_einheit], [str(z1.pk)])
        self.assertEqual(self.client.get(DOKUMENTE_URL, {'einheit': 'xyz'}).status_code, 400)

    def test_nur_eigene_und_keine_zurueckgezogenen(self):
        z = self.bereit()
        fremd = self.bereit(person=self.b, dokument=self.neues_dokument(1, 'B.pdf'))
        self.assertEqual([d['id'] for d in self.client.get(DOKUMENTE_URL).data], [str(z.pk)])
        postfach_service.zurueckziehen(z, 'Irrtum', self.user)
        self.assertEqual(self.client.get(DOKUMENTE_URL).data, [])
        self.als(self.session_b)
        self.assertEqual([d['id'] for d in self.client.get(DOKUMENTE_URL).data], [str(fremd.pk)])

    def test_eigentuemer_parameter_fremd_404(self):
        self.bereit()
        antwort = self.client.get(DOKUMENTE_URL, {'eigentuemer': str(self.b.pk)})
        self.assertEqual(antwort.status_code, 404)
        self.assertEqual(self.client.get(DOKUMENTE_URL, {'eigentuemer': str(self.a.pk)}
                                         ).status_code, 200)

    def test_11_abruf_schreibt_protokoll_und_zaehler(self):
        z = self.bereit()
        ansicht = self.client.get(f'{DOKUMENTE_URL}{z.pk}/datei/')
        self.assertEqual(ansicht.status_code, 200)
        self.assertEqual(ansicht['Content-Type'], 'application/pdf')
        self.assertTrue(ansicht['Content-Disposition'].startswith('inline'))
        inhalt = b''.join(ansicht.streaming_content)
        with pymupdf.open(stream=inhalt, filetype='pdf') as pdf:
            self.assertEqual(pdf.page_count, 3)
        download = self.client.get(f'{DOKUMENTE_URL}{z.pk}/datei/', {'art': 'download'})
        self.assertTrue(download['Content-Disposition'].startswith('attachment'))
        self.assertIn('Abrechnung.pdf', download['Content-Disposition'])
        z.refresh_from_db()
        self.assertEqual(z.abruf_anzahl, 2)
        self.assertIsNotNone(z.zuerst_abgerufen_am)
        self.assertGreaterEqual(z.zuletzt_abgerufen_am, z.zuerst_abgerufen_am)
        zeilen = list(PortalDokumentAbruf.objects.filter(zustellung=z).order_by('zeitpunkt'))
        self.assertEqual([r.art for r in zeilen], ['ansicht', 'download'])
        self.assertEqual(zeilen[0].zugang, self.zugang_a)
        self.assertEqual(zeilen[0].ip, '203.0.113.7')
        self.assertEqual(zeilen[0].user_agent, 'TestAgent/1.0')
        self.assertEqual(zeilen[0].portal_session_id, self.session_a.id)
        erstes = z.zuerst_abgerufen_am
        self.client.get(f'{DOKUMENTE_URL}{z.pk}/datei/')
        z.refresh_from_db()
        self.assertEqual(z.zuerst_abgerufen_am, erstes)
        self.assertEqual(z.abruf_anzahl, 3)

    def test_11_fremdes_und_zurueckgezogenes_404_ohne_abruf(self):
        z = self.bereit()
        self.als(self.session_b)
        self.assertEqual(self.client.get(f'{DOKUMENTE_URL}{z.pk}/datei/').status_code, 404)
        self.als(self.session_a)
        postfach_service.zurueckziehen(z, 'Irrtum', self.user)
        self.assertEqual(self.client.get(f'{DOKUMENTE_URL}{z.pk}/datei/').status_code, 404)
        self.assertEqual(PortalDokumentAbruf.objects.count(), 0)

    def test_ungueltige_art_400(self):
        z = self.bereit()
        self.assertEqual(
            self.client.get(f'{DOKUMENTE_URL}{z.pk}/datei/', {'art': 'x'}).status_code, 400)

    def test_8_abruf_ist_append_only(self):
        z = self.bereit()
        self.client.get(f'{DOKUMENTE_URL}{z.pk}/datei/')
        abruf = PortalDokumentAbruf.objects.get()
        abruf.art = 'download'
        with self.assertRaises(EinwilligungUnveraenderlich):
            abruf.save()
        with self.assertRaises(EinwilligungUnveraenderlich):
            abruf.delete()
        with self.assertRaises(EinwilligungUnveraenderlich):
            PortalDokumentAbruf.objects.all().update(art='download')
        with self.assertRaises(EinwilligungUnveraenderlich):
            PortalDokumentAbruf.objects.all().delete()

    def test_ohne_anmeldung_401(self):
        self.client.credentials()
        self.assertEqual(self.client.get(DOKUMENTE_URL).status_code, 401)

    def test_mitarbeiter_token_reicht_nicht(self):
        self.assertEqual(self.verwaltung.get(DOKUMENTE_URL).status_code, 403)

    @override_settings(PORTAL_EINWILLIGUNG_AKTIV=True)
    def test_gesperrt_ohne_einwilligung(self):
        z = self.bereit()
        c = erstelle_eigentuemer('Gamma', 'gamma@example.org', 'P-PF-C')
        _, session_c = melde_an(c)
        self.als(session_c)
        for url in (DOKUMENTE_URL, f'{DOKUMENTE_URL}{z.pk}/datei/'):
            antwort = self.client.get(url)
            self.assertEqual(antwort.status_code, 403, url)
            self.assertEqual(antwort.data['code'], 'einwilligung_erforderlich')
        # mit Zustimmung (Eigentümer A) offen
        self.als(self.session_a)
        self.assertEqual(self.client.get(DOKUMENTE_URL).status_code, 200)


# ---------------------------------------------------------------------------
# Bevollmächtigter (Architektur 10.5)
# ---------------------------------------------------------------------------

class BevollmaechtigterPostfachTest(PostfachBasis):
    def setUp(self):
        super().setUp()
        self.b = erstelle_eigentuemer('Beta', 'beta@example.org', 'P-PF-B')
        verknuepfe(self.b, erstelle_einheit(self.objekt, '0002', 'EG rechts'))
        self.bev = erstelle_bevollmaechtigten(email='bev@example.org')
        trage_ein(self.a, self.bev)
        trage_ein(self.b, self.bev)
        self.zugang_bev, self.session_bev = melde_an(self.bev)
        self.als(self.session_bev)
        self.stimme_zu('keine')

    def test_zustellung_geht_an_zugang_des_bevollmaechtigten(self):
        z = self.bereit()
        self.assertEqual(z.person, self.a)
        self.assertEqual(z.zugang, self.zugang_bev)
        self.assertEqual(z.einwilligung.zugang, self.zugang_bev)

    def test_benachrichtigung_an_bevollmaechtigten_mit_fuer_eigentuemer(self):
        z = self.bereit()
        tasks.benachrichtige_zustellung(str(z.pk))
        nachricht = mail.outbox[0]
        self.assertEqual(nachricht.to, ['bev@example.org'])
        self.assertIn(f'für {self.a.name}', nachricht.body)
        self.assertIn(self.a.name, nachricht.subject)

    def test_gemeinsames_dokument_zweier_vertretener(self):
        z1 = self.bereit(person=self.a)
        z2 = self.bereit(person=self.b)
        self.assertNotEqual(z1.pk, z2.pk)
        self.assertEqual(len(self.client.get(DOKUMENTE_URL).data), 2)
        nur_a = self.client.get(DOKUMENTE_URL, {'eigentuemer': str(self.a.pk)}).data
        self.assertEqual([d['id'] for d in nur_a], [str(z1.pk)])

    def test_sicht_richtet_sich_nach_aktueller_vertretung(self):
        z = self.bereit()
        self.assertEqual(len(self.client.get(DOKUMENTE_URL).data), 1)
        # A wird ausgetragen: der Bevollmächtigte sieht das Dokument nicht mehr
        self.a.zustellungsbevollmaechtigter = None
        self.a.save()
        self.assertEqual(self.client.get(DOKUMENTE_URL).data, [])
        self.assertEqual(self.client.get(f'{DOKUMENTE_URL}{z.pk}/datei/').status_code, 404)
        self.assertEqual(
            self.client.get(DOKUMENTE_URL, {'eigentuemer': str(self.a.pk)}).status_code, 404)

    def test_eigentuemer_ohne_eigenen_zugang_sieht_nichts_von_bevollmaechtigten_dokumenten(self):
        self.bereit()
        self.als(self.session_a)  # ruhender Zugang von A
        self.assertEqual(self.client.get(DOKUMENTE_URL).status_code, 401)

    def test_abruf_zugang_ist_der_oeffnende(self):
        z = self.bereit()
        self.client.get(f'{DOKUMENTE_URL}{z.pk}/datei/')
        self.assertEqual(PortalDokumentAbruf.objects.get().zugang, self.zugang_bev)


# ---------------------------------------------------------------------------
# Porto (Spec 9 Nr. 14a)
# ---------------------------------------------------------------------------

class PortoTest(PostfachBasis):
    def setUp(self):
        super().setUp()
        self.stimme_zu('post')

    def test_14a_stufe_nach_blatt(self):
        self.staffel(date(2020, 1, 1), [(2, 100), (5, 150), (10, 250)])
        z = self.bereit()  # 3 Seiten -> 3 Blatt -> Stufe bis 5
        self.assertEqual(z.porto_stufe.bis_blatt, 5)
        self.assertEqual(z.porto_cent, 150)
        self.assertEqual(z.seitenpreis_cent, 30)
        self.assertEqual(z.kosten_cent, 150 + 3 * 30)
        self.assertEqual(z.kopie_status, 'offen')
        z2 = self.bereit(dokument=self.neues_dokument(1, 'Eins.pdf'))
        self.assertEqual((z2.porto_stufe.bis_blatt, z2.porto_cent), (2, 100))

    @override_settings(PORTAL_POST_DRUCK_DOPPELSEITIG=True)
    def test_14a_doppelseitig_rechnet_blatt(self):
        self.staffel(date(2020, 1, 1), [(2, 100), (5, 150)])
        z = self.bereit(dokument=self.neues_dokument(4, 'Vier.pdf'))
        self.assertEqual((z.seiten, z.blatt, z.porto_cent), (4, 2, 100))
        self.assertEqual(z.kosten_cent, 100 + 4 * 30)  # Seitenpreis je SEITE

    def test_14a_stichtag(self):
        self.staffel(date(2020, 1, 1), [(5, 100)])
        self.staffel(date(2026, 6, 1), [(5, 180)])
        self.assertEqual(postfach_service.porto_stufe_fuer(3, date(2026, 5, 31)).preis_cent, 100)
        self.assertEqual(postfach_service.porto_stufe_fuer(3, date(2026, 6, 1)).preis_cent, 180)
        self.assertIsNone(postfach_service.porto_stufe_fuer(3, date(2019, 12, 31)))
        # die neue Liste ersetzt die alte komplett: kein Rückgriff auf alte Stufen
        self.assertIsNone(postfach_service.porto_stufe_fuer(6, date(2026, 7, 1)))

    def test_14a_preisaenderung_nur_fuer_neue(self):
        self.staffel(date(2020, 1, 1), [(10, 150)])
        alt = self.bereit()
        self.staffel(timezone.localdate(), [(10, 190)])
        neu = self.bereit(dokument=self.neues_dokument(3, 'Neu.pdf'))
        alt.refresh_from_db()
        self.assertEqual((alt.porto_cent, alt.kosten_cent), (150, 240))
        self.assertEqual((neu.porto_cent, neu.kosten_cent), (190, 280))

    def test_14a_ohne_stufe_fehlt_und_eine_aufgabe(self):
        z1 = self.bereit()
        z2 = self.bereit(dokument=self.neues_dokument(2, 'Zwei.pdf'))
        for z in (z1, z2):
            self.assertIsNone(z.porto_stufe)
            self.assertIsNone(z.porto_cent)
            self.assertIsNone(z.kosten_cent)
            self.assertTrue(postfach_service.porto_fehlt(z))
        aufgaben = FrontofficeAufgabe.objects.filter(aufgabe_typ='portal_zustellung')
        self.assertEqual(aufgaben.count(), 1)
        self.assertTrue(aufgaben.first().beschreibung.startswith('Porto-Staffel fehlt'))
        antwort = self.verwaltung.get(ZUSTELLUNGEN_URL)
        self.assertTrue(all(d['porto_fehlt'] for d in antwort.data))

    def test_14a_zu_viele_blatt_nie_geschaetzt(self):
        self.staffel(date(2020, 1, 1), [(2, 100)])
        z = self.bereit()  # 3 Blatt > 2
        self.assertIsNone(z.porto_cent)
        self.assertTrue(postfach_service.porto_fehlt(z))

    def test_kein_porto_ohne_postkopie(self):
        self.stimme_zu('email')
        self.staffel(date(2020, 1, 1), [(10, 150)])
        z = self.bereit()
        self.assertEqual((z.porto_stufe, z.porto_cent, z.kosten_cent, z.seitenpreis_cent),
                         (None, None, None, None))
        self.assertFalse(postfach_service.porto_fehlt(z))
        self.assertFalse(FrontofficeAufgabe.objects.exists())

    def test_kostenfrei_ohne_postwunsch(self):
        self.stimme_zu('keine')
        self.staffel(date(2020, 1, 1), [(10, 150)])
        z = self.bereit(post_kostenfrei=True)
        self.assertEqual(z.kopie_status, 'offen')
        self.assertTrue(z.post_kostenfrei)
        self.assertEqual(z.kosten_cent, 0)
        self.assertEqual(z.porto_cent, 150)  # Porto bekannt, aber nicht berechnet
        self.assertFalse(postfach_service.porto_fehlt(z))

    def test_kostenfrei_ohne_staffel_keine_aufgabe(self):
        self.stimme_zu('keine')
        z = self.bereit(post_kostenfrei=True)
        self.assertEqual(z.kosten_cent, 0)
        self.assertFalse(FrontofficeAufgabe.objects.exists())

    def test_staffelzeile_ist_unveraenderlich(self):
        self.staffel(date(2020, 1, 1), [(5, 100)])
        stufe = PortoStaffel.objects.get()
        stufe.preis_cent = 1
        with self.assertRaises(EinwilligungUnveraenderlich):
            stufe.save()


# ---------------------------------------------------------------------------
# Verwaltung
# ---------------------------------------------------------------------------

class VerwaltungTest(PostfachBasis):
    def test_nur_mitarbeiter(self):
        for url in (ZUSTELLUNGEN_URL, STAFFEL_URL):
            self.assertIn(self.client.get(url).status_code, (401, 403))
            self.assertEqual(APIClient().get(url).status_code, 401)

    def test_liste_felder_und_filter(self):
        b = erstelle_eigentuemer('Beta', 'beta@example.org', 'P-PF-B')
        melde_an(b)
        z1 = self.bereit()
        self.client.get(f'{DOKUMENTE_URL}{z1.pk}/datei/')
        z2 = self.bereit(dokument=self.neues_dokument(1, 'Zwei.pdf'), titel='Zwei')
        with mock.patch.object(mail_service, '_sende', side_effect=RuntimeError('x')):
            tasks.benachrichtige_zustellung(str(z2.pk))

        alle = self.verwaltung.get(ZUSTELLUNGEN_URL)
        self.assertEqual(alle.status_code, 200)
        self.assertEqual(len(alle.data), 2)
        zeile = [d for d in alle.data if d['id'] == str(z1.pk)][0]
        self.assertEqual(zeile['status'], 'abgerufen')
        self.assertEqual(zeile['abruf_anzahl'], 1)
        self.assertEqual(len(zeile['abrufe']), 1)
        self.assertEqual(zeile['abrufe'][0]['art'], 'ansicht')
        for feld in ('seiten', 'blatt', 'kopie_kanal', 'kopie_status', 'porto_cent',
                     'kosten_cent', 'porto_fehlt', 'benachrichtigt_am', 'bereitgestellt_am',
                     'zuerst_abgerufen_am', 'zuletzt_abgerufen_am', 'zu_haenden', 'person_name'):
            self.assertIn(feld, zeile)

        def ids(**params):
            return [d['id'] for d in self.verwaltung.get(ZUSTELLUNGEN_URL, params).data]
        self.assertEqual(sorted(ids(person=str(self.a.pk))), sorted([str(z1.pk), str(z2.pk)]))
        self.assertEqual(ids(person=str(b.pk)), [])
        self.assertEqual(ids(nicht_abgerufen='true'), [str(z2.pk)])
        self.assertEqual(ids(benachrichtigung_fehlgeschlagen='true'), [str(z2.pk)])
        self.assertEqual(ids(serienlauf='00000000-0000-0000-0000-000000000000'), [])
        self.assertEqual(ids(ev='00000000-0000-0000-0000-000000000000'), [])
        self.assertEqual(ids(schreiben='00000000-0000-0000-0000-000000000000'), [])

    def test_zurueckziehen_braucht_grund_und_loescht_nichts(self):
        z = self.bereit()
        url = f'{ZUSTELLUNGEN_URL}{z.pk}/zurueckziehen/'
        self.assertEqual(self.verwaltung.post(url, {}, format='json').status_code, 400)
        self.assertEqual(self.verwaltung.post(url, {'grund': '  '}, format='json').status_code, 400)
        antwort = self.verwaltung.post(url, {'grund': 'Falscher Empfänger'}, format='json')
        self.assertEqual(antwort.status_code, 200, antwort.data)
        self.assertEqual(antwort.data['status'], 'zurueckgezogen')
        self.assertEqual(antwort.data['zurueckgezogen_grund'], 'Falscher Empfänger')
        self.assertEqual(self.verwaltung.post(url, {'grund': 'nochmal'}, format='json').status_code,
                         400)
        z.refresh_from_db()
        self.assertEqual(z.zurueckgezogen_von, self.user)
        self.assertEqual(len(self.verwaltung.get(ZUSTELLUNGEN_URL).data), 1)  # bleibt sichtbar

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
    def test_bereitstellen_manuell(self):
        body = {'person_id': str(self.a.pk), 'dokument_id': str(self.doc.pk)}
        with mock.patch('apps.portal.tasks.benachrichtige_zustellung.delay'):
            antwort = self.verwaltung.post(f'{ZUSTELLUNGEN_URL}bereitstellen/', body, format='json')
        self.assertEqual(antwort.status_code, 201, antwort.data)
        self.assertEqual(antwort.data['quelle'], 'manuell')
        self.assertEqual(antwort.data['titel'], 'Abrechnung')
        self.assertEqual(antwort.data['kategorie'], 'Abrechnung')
        self.assertEqual(antwort.data['seiten'], 3)

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=False)
    def test_bereitstellen_schalter_aus_400(self):
        body = {'person_id': str(self.a.pk), 'dokument_id': str(self.doc.pk)}
        antwort = self.verwaltung.post(f'{ZUSTELLUNGEN_URL}bereitstellen/', body, format='json')
        self.assertEqual(antwort.status_code, 400)
        self.assertEqual(PZ.objects.count(), 0)

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
    def test_bereitstellen_ohne_zustimmung_400_mit_grund(self):
        b = erstelle_eigentuemer('Beta', 'beta@example.org', 'P-PF-B')
        melde_an(b)
        body = {'person_id': str(b.pk), 'dokument_id': str(self.doc.pk)}
        antwort = self.verwaltung.post(f'{ZUSTELLUNGEN_URL}bereitstellen/', body, format='json')
        self.assertEqual(antwort.status_code, 400)
        self.assertIn('Zustimmung', antwort.data['detail'])

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
    def test_bereitstellen_unbekannt_404_und_ungueltig_400(self):
        url = f'{ZUSTELLUNGEN_URL}bereitstellen/'
        body = {'person_id': str(self.a.pk), 'dokument_id': '00000000-0000-0000-0000-000000000000'}
        self.assertEqual(self.verwaltung.post(url, body, format='json').status_code, 404)
        self.assertEqual(self.verwaltung.post(url, {'person_id': 'x'}, format='json').status_code,
                         400)

    def test_porto_staffel_anlegen_listen_loeschen(self):
        daten = {'bezeichnung': 'Standard', 'bis_blatt': 3, 'preis_cent': 95,
                 'gueltig_ab': '2026-01-01'}
        antwort = self.verwaltung.post(STAFFEL_URL, daten, format='json')
        self.assertEqual(antwort.status_code, 201, antwort.data)
        self.assertFalse(antwort.data['benutzt'])
        self.assertEqual(PortoStaffel.objects.get().erstellt_von, self.user)
        # gleiche Liste + gleiche Stufe → 400
        self.assertEqual(self.verwaltung.post(STAFFEL_URL, daten, format='json').status_code, 400)
        self.assertEqual(
            self.verwaltung.post(STAFFEL_URL, {**daten, 'bis_blatt': 0}, format='json').status_code,
            400)
        self.assertEqual(len(self.verwaltung.get(STAFFEL_URL).data), 1)
        pk = antwort.data['id']
        self.assertEqual(self.verwaltung.delete(f'{STAFFEL_URL}{pk}/').status_code, 204)
        self.assertEqual(PortoStaffel.objects.count(), 0)

    def test_porto_staffel_benutzt_nicht_loeschbar(self):
        self.stimme_zu('post')
        self.staffel(date(2020, 1, 1), [(10, 150)])
        self.bereit()
        stufe = PortoStaffel.objects.get()
        antwort = self.verwaltung.delete(f'{STAFFEL_URL}{stufe.pk}/')
        self.assertEqual(antwort.status_code, 400)
        self.assertTrue(PortoStaffel.objects.filter(pk=stufe.pk).exists())
        self.assertTrue(self.verwaltung.get(STAFFEL_URL).data[0]['benutzt'])

    def test_porto_staffel_kopieren(self):
        self.staffel(date(2020, 1, 1), [(2, 100), (5, 150)])
        antwort = self.verwaltung.post(
            f'{STAFFEL_URL}kopieren/', {'gueltig_ab': '2027-01-01'}, format='json')
        self.assertEqual(antwort.status_code, 201, antwort.data)
        self.assertEqual(sorted((s['bis_blatt'], s['preis_cent']) for s in antwort.data),
                         [(2, 100), (5, 150)])
        self.assertEqual(PortoStaffel.objects.filter(gueltig_ab=date(2027, 1, 1)).count(), 2)
        self.assertEqual(PortoStaffel.objects.filter(gueltig_ab=date(2020, 1, 1)).count(), 2)
        # Datum schon belegt → 400; ohne Liste → 400
        self.assertEqual(self.verwaltung.post(
            f'{STAFFEL_URL}kopieren/', {'gueltig_ab': '2027-01-01'}, format='json').status_code,
            400)
        PortoStaffel.objects.all().delete()
        self.assertEqual(self.verwaltung.post(
            f'{STAFFEL_URL}kopieren/', {'gueltig_ab': '2028-01-01'}, format='json').status_code,
            400)

    def test_kopieren_von_bestimmter_liste(self):
        self.staffel(date(2020, 1, 1), [(5, 100)])
        self.staffel(date(2026, 1, 1), [(5, 200)])
        antwort = self.verwaltung.post(
            f'{STAFFEL_URL}kopieren/',
            {'gueltig_ab': '2027-01-01', 'von_gueltig_ab': '2020-01-01'}, format='json')
        self.assertEqual([s['preis_cent'] for s in antwort.data], [100])
