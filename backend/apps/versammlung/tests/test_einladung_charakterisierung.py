"""
Charakterisierungstests des Einladungsversands VOR der Portal-Anbindung (P4b).

Halten fest, was ``einladung_service`` heute tut — insbesondere, dass bei
ausgeschaltetem Schalter ``PORTAL_ZUSTELLUNG_AKTIV`` auch ein Eigentümer mit
Portal-Zugang und Zustimmung weiter per E-Mail/E-Post geladen wird und der
Kanal ``portal`` nur übersprungen wird. Nach der Anbindung müssen diese Tests
bei ausgeschaltetem Schalter unverändert grün bleiben.
"""
import shutil
import tempfile
from datetime import timedelta

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.portal.models import PortalZustellung
from apps.versammlung.models import EVVersandprotokoll
from apps.versammlung.services import (
    einladung_service, ev_service, stimmkraft_service, tagesordnung_service,
)
from apps.versammlung.tests import factories as f
from apps.versammlung.tests.portal_basis import portal_zugang_mit_zustimmung

_MEDIA_TMP = tempfile.mkdtemp(prefix='immocore_test_media_ev_char_')

PORTAL_HINWEIS_ALT = (
    'Der Kanal "Portal" ist erst nutzbar, wenn das Modul '
    'Eigentümer-Portal umgesetzt ist (Spec Kap. 11). Bis dahin werden '
    'alle Eigentümer per E-Mail oder EPost geladen.'
)
PORTAL_UEBERSPRUNGEN_ALT = (
    'Kanal "Portal" ist noch nicht verfügbar (Modul Eigentümer-Portal, Spec Kap. 11).'
)


def tearDownModule():
    shutil.rmtree(_MEDIA_TMP, ignore_errors=True)


@override_settings(MEDIA_ROOT=_MEDIA_TMP, PORTAL_ZUSTELLUNG_AKTIV=False)
class EinladungsversandCharakterisierungTest(TestCase):
    def setUp(self):
        self.user = f.user()
        self.objekt = f.objekt()
        self.ev = ev_service.erstelle_ev(objekt=self.objekt, erstellt_von=self.user)
        ev_service.aktualisiere_terminierung(
            self.ev, self.user,
            termin=timezone.now() + timedelta(days=30), ort='Gemeinschaftsraum',
        )
        tagesordnung_service.top_anlegen(
            ev=self.ev, titel='Jahresabrechnung', erstellt_von=self.user,
            beschlussvorlage='Die Jahresabrechnung wird beschlossen.',
        )
        # Eigentümer mit Portal-Zugang UND Zustimmung, dazu E-Mail und Anschrift.
        self.portalnutzer = f.person(nachname='Portalnutzer')
        self.portalnutzer.emails = ['portal@example.org']
        self.portalnutzer.adresse = 'Portalweg 3\n12345 Teststadt'
        self.portalnutzer.strasse, self.portalnutzer.plz, self.portalnutzer.ort = (
            'Portalweg 3', '12345', 'Teststadt')
        self.portalnutzer.save()
        self.poster = f.person(nachname='Postempfaenger')
        self.poster.adresse = 'Musterweg 1\n12345 Teststadt'
        self.poster.save(update_fields=['adresse'])
        f.eigentuemer(self.objekt, self.portalnutzer, nr='001')
        f.eigentuemer(self.objekt, self.poster, nr='002')
        with override_settings(PORTAL_ZUSTELLUNG_AKTIV=True):
            portal_zugang_mit_zustimmung(self.portalnutzer)
        stimmkraft_service.ermittle_teilnehmer(self.ev, self.user)
        mail.outbox = []

    def _eintrag(self, plan, person):
        return next(e for e in plan['eintraege'] if e['person_id'] == str(person.id))

    def test_versandplan_bleibt_bei_ausgeschaltetem_schalter_unveraendert(self):
        plan = einladung_service.versandplan(self.ev)
        self.assertFalse(plan['portal_verfuegbar'])
        self.assertEqual(plan['portal_hinweis'], PORTAL_HINWEIS_ALT)
        self.assertEqual(plan['zusammenfassung'], {'portal': 0, 'email': 1, 'epost': 1})
        self.assertEqual(set(plan), {
            'ev_id', 'eintraege', 'zusammenfassung', 'anzahl', 'ladungsfrist',
            'portal_verfuegbar', 'portal_hinweis',
        })
        eintrag = self._eintrag(plan, self.portalnutzer)
        self.assertEqual(eintrag, {
            'teilnehmer_id': eintrag['teilnehmer_id'],
            'person_id': str(self.portalnutzer.id),
            'name': self.portalnutzer.name,
            'kanal': 'email',
            'empfaenger': 'portal@example.org',
            'hat_email': True,
            'hat_portalzugang': False,
            'stimmkraft': eintrag['stimmkraft'],
            'nicht_stimmberechtigt': False,
            'hinweis': '',
        })
        post = self._eintrag(plan, self.poster)
        self.assertEqual(post['kanal'], 'epost')
        self.assertEqual(post['hinweis'], 'Keine E-Mail-Adresse hinterlegt — Postversand.')

    def test_hat_portalzugang_ist_ohne_schalter_immer_false(self):
        self.assertFalse(einladung_service._hat_portalzugang(self.portalnutzer))
        self.assertFalse(einladung_service._hat_portalzugang(self.poster))

    def test_versand_geht_per_email_und_epost_ohne_portalzustellung(self):
        einladung_service.erzeuge_einladungs_pdf(self.ev, self.user)
        ergebnis = einladung_service.versende_einladungen(self.ev, self.user)

        self.assertEqual(ergebnis['gesamt'], 2)
        self.assertEqual(ergebnis['erfolgreich'], 2)
        self.assertEqual(ergebnis['kanaele'], {'portal': 0, 'email': 1, 'epost': 1})
        self.assertEqual(set(ergebnis), {
            'gesamt', 'erfolgreich', 'fehlgeschlagen', 'uebersprungen',
            'kanaele', 'epost_ordner', 'fehler',
        })
        self.assertEqual([m.to for m in mail.outbox], [['portal@example.org']])
        self.assertFalse(PortalZustellung.objects.exists())
        kanaele = {p.person_id: p.kanal for p in EVVersandprotokoll.objects.filter(ev=self.ev)}
        self.assertEqual(kanaele, {self.portalnutzer.id: 'email', self.poster.id: 'epost'})

    def test_portal_kanal_wird_weiter_uebersprungen(self):
        einladung_service.erzeuge_einladungs_pdf(self.ev, self.user)
        plan = einladung_service.versandplan(self.ev)
        eintrag = self._eintrag(plan, self.portalnutzer)
        ergebnis = einladung_service.versende_einladungen(
            self.ev, self.user, plan={eintrag['teilnehmer_id']: 'portal'},
        )
        self.assertEqual(ergebnis['uebersprungen'], 1)
        self.assertEqual(ergebnis['kanaele']['portal'], 0)
        protokoll = EVVersandprotokoll.objects.get(ev=self.ev, person=self.portalnutzer)
        self.assertEqual(protokoll.kanal, 'portal')
        self.assertEqual(protokoll.status, 'uebersprungen')
        self.assertEqual(protokoll.fehlertext, PORTAL_UEBERSPRUNGEN_ALT)
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(PortalZustellung.objects.exists())

    def test_versand_csv_inhalt_und_pdf_dateiname(self):
        einladung_service.erzeuge_einladungs_pdf(self.ev, self.user)
        einladung_service.versende_einladungen(self.ev, self.user)

        ordner = einladung_service.epost_verzeichnis(self.ev)
        rohdaten = (ordner / 'versand.csv').read_bytes()
        self.assertTrue(rohdaten.startswith(b'\xef\xbb\xbf'))
        zeilen = rohdaten.decode('utf-8-sig').split('\r\n')
        self.assertEqual(zeilen[0], 'Name;Anschrift;Einheiten;PDF-Datei')
        self.assertEqual(
            zeilen[1],
            f'{self.poster.name};Musterweg 1, 12345 Teststadt;002;'
            f'{ordner.glob("*.pdf").__next__().name}',
        )
        self.assertEqual(zeilen[2:], [''])
        self.assertEqual(len(list(ordner.glob('*.pdf'))), 1)

    def test_ereignistext_des_versands(self):
        einladung_service.erzeuge_einladungs_pdf(self.ev, self.user)
        einladung_service.versende_einladungen(self.ev, self.user)
        ereignis = self.ev.ereignisse.get(typ='einladung_versendet')
        self.assertEqual(
            ereignis.text,
            'Versand abgeschlossen: 2 von 2 erfolgreich (E-Mail 1, EPost 1), '
            '0 fehlgeschlagen, 0 übersprungen.',
        )
