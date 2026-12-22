"""
Tests der Portal-Anbindung des Einladungsversands (P4b, Architektur 4.3, 10.5).

Schalter an: Kanal ``portal`` stellt das persönliche PDF im Postfach des Zustellers
bereit (``person`` der Zustellung = Eigentümer), keine alte Einladungsmail, Postkopie
über den E-Post-Weg, Rückfall auf E-Mail/E-Post bei ``PostfachFehler``.
"""
import shutil
import tempfile
from datetime import timedelta
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.buchhaltung.models import FrontofficeAufgabe
from apps.portal.models import PortalZustellung, PortoStaffel
from apps.portal.services import postfach_service, zugang_service
from apps.portal.services.postfach_service import PostfachFehler
from apps.versammlung.models import EVVersandprotokoll
from apps.versammlung.services import (
    einladung_service, ev_service, stimmkraft_service, tagesordnung_service,
)
from apps.versammlung.tests import factories as f
from apps.versammlung.tests.portal_basis import (
    portal_zugang_mit_zustimmung, portal_zugang_ohne_zustimmung,
)

_MEDIA_TMP = tempfile.mkdtemp(prefix='immocore_test_media_ev_portal_')
PZ = PortalZustellung


def tearDownModule():
    shutil.rmtree(_MEDIA_TMP, ignore_errors=True)


def _eigentuemer(nachname, email=None, anschrift=True):
    person = f.person(nachname=nachname)
    if email:
        person.emails = [email]
    if anschrift:
        person.strasse, person.hausnummer, person.plz, person.ort = (
            f'{nachname}weg', '3', '12345', 'Teststadt')
    person.save()
    return person


@override_settings(MEDIA_ROOT=_MEDIA_TMP, PORTAL_ZUSTELLUNG_AKTIV=True)
class PortalEinladungBasis(TestCase):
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
        self.alpha = _eigentuemer('Alpha', 'alpha@example.org')
        f.eigentuemer(self.objekt, self.alpha, nr='001')
        mail.outbox = []

    def planen(self):
        stimmkraft_service.ermittle_teilnehmer(self.ev, self.user)
        einladung_service.erzeuge_einladungs_pdf(self.ev, self.user)

    def versenden(self, plan=None):
        with mock.patch('apps.portal.tasks.benachrichtige_zustellung.delay'):
            with self.captureOnCommitCallbacks(execute=True):
                return einladung_service.versende_einladungen(self.ev, self.user, plan=plan)

    def eintrag(self, person):
        plan = einladung_service.versandplan(self.ev)
        return next(e for e in plan['eintraege'] if e['person_id'] == str(person.id))


class PortalVersandplanTest(PortalEinladungBasis):
    def test_portal_wird_mit_zustimmung_vorgeschlagen(self):
        portal_zugang_mit_zustimmung(self.alpha)
        self.planen()
        plan = einladung_service.versandplan(self.ev)
        eintrag = self.eintrag(self.alpha)
        self.assertEqual(eintrag['kanal'], 'portal')
        self.assertTrue(eintrag['hat_portalzugang'])
        self.assertEqual(plan['zusammenfassung'], {'portal': 1, 'email': 0, 'epost': 0})
        self.assertTrue(plan['portal_verfuegbar'])
        self.assertIn('Zugangsfiktion', plan['portal_hinweis'])

    def test_ohne_zustimmung_kein_portal(self):
        portal_zugang_ohne_zustimmung(self.alpha)
        self.planen()
        eintrag = self.eintrag(self.alpha)
        self.assertEqual(eintrag['kanal'], 'email')
        self.assertFalse(eintrag['hat_portalzugang'])

    @override_settings(PORTAL_ZUSTELLUNG_AKTIV=False)
    def test_schalter_aus_ignoriert_zugang_und_zustimmung(self):
        with override_settings(PORTAL_ZUSTELLUNG_AKTIV=True):
            portal_zugang_mit_zustimmung(self.alpha)
        self.planen()
        plan = einladung_service.versandplan(self.ev)
        self.assertEqual(self.eintrag(self.alpha)['kanal'], 'email')
        self.assertFalse(plan['portal_verfuegbar'])
        self.assertEqual(plan['portal_hinweis'], einladung_service.PORTAL_HINWEIS_AUS)


class PortalVersandTest(PortalEinladungBasis):
    def test_portal_zweig_legt_zustellung_an_ohne_mail(self):
        portal_zugang_mit_zustimmung(self.alpha)
        self.planen()
        ergebnis = self.versenden()

        self.assertEqual(ergebnis['gesamt'], 1)
        self.assertEqual(ergebnis['erfolgreich'], 1)
        self.assertEqual(ergebnis['kanaele'], {'portal': 1, 'email': 0, 'epost': 0})
        self.assertEqual(ergebnis['postkopien'], 0)
        self.assertEqual(ergebnis['rueckfaelle'], [])
        self.assertEqual(len(mail.outbox), 0)  # keine alte Einladungsmail

        zustellung = PZ.objects.get()
        self.assertEqual(zustellung.person, self.alpha)
        self.assertEqual(zustellung.quelle, 'versammlung')
        self.assertEqual(zustellung.ev, self.ev)
        self.assertEqual(zustellung.objekt, self.objekt)
        self.assertEqual(zustellung.kategorie, 'Versammlung')
        self.assertIn('Eigentümerversammlung', zustellung.titel)
        self.assertEqual(zustellung.kopie_status, PZ.KOPIE_NICHT_NOETIG)

        protokoll = EVVersandprotokoll.objects.get(ev=self.ev)
        self.assertEqual((protokoll.kanal, protokoll.status), ('portal', 'erfolgreich'))
        self.assertEqual(protokoll.empfaenger, 'alpha@example.org')
        self.assertEqual(protokoll.dokument, zustellung.dokument)
        self.assertEqual(zustellung.ev_versandprotokoll, protokoll)
        # Personenbezogene Ablage in der Eigentümerakte (Owner-Regel B-Hybrid).
        self.assertEqual(zustellung.dokument.person, self.alpha)
        self.assertIsNone(zustellung.dokument.objekt_id)
        self.ev.refresh_from_db()
        self.assertEqual(self.ev.status, 'einladungen_versendet')

    def test_benachrichtigung_wird_geplant_und_gate_gilt_nicht(self):
        self.objekt.mailversand_aktiv = False
        self.objekt.save(update_fields=['mailversand_aktiv'])
        portal_zugang_mit_zustimmung(self.alpha)
        self.planen()
        with mock.patch('apps.portal.tasks.benachrichtige_zustellung.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                ergebnis = einladung_service.versende_einladungen(self.ev, self.user)
        self.assertEqual(ergebnis['kanaele']['portal'], 1)
        delay.assert_called_once_with(str(PZ.objects.get().pk))

    def test_ohne_zustimmung_geht_es_per_email(self):
        portal_zugang_ohne_zustimmung(self.alpha)
        self.planen()
        ergebnis = self.versenden()
        self.assertEqual(ergebnis['kanaele'], {'portal': 0, 'email': 1, 'epost': 0})
        self.assertEqual(len(mail.outbox), 1)
        self.assertFalse(PZ.objects.exists())

    def test_erzwungenes_portal_ohne_zustimmung_faellt_zurueck(self):
        portal_zugang_ohne_zustimmung(self.alpha)
        self.planen()
        teilnehmer_id = self.eintrag(self.alpha)['teilnehmer_id']
        ergebnis = self.versenden(plan={teilnehmer_id: 'portal'})
        self.assertEqual(ergebnis['kanaele']['email'], 1)
        self.assertEqual(len(ergebnis['rueckfaelle']), 1)
        self.assertIn('Zustimmung', ergebnis['rueckfaelle'][0]['text'])
        self.assertFalse(PZ.objects.exists())
        self.assertFalse(
            self.alpha.dokumente.filter(kategorie='EV-Einladung').count() != 1,
            'Es darf nur das per E-Mail versendete Dokument geben.',
        )

    def test_postfachfehler_faellt_auf_email_zurueck(self):
        portal_zugang_mit_zustimmung(self.alpha)
        self.planen()
        with mock.patch.object(
            postfach_service, 'stelle_bereit', side_effect=PostfachFehler('PDF unlesbar'),
        ):
            ergebnis = self.versenden()
        self.assertEqual(ergebnis['erfolgreich'], 1)
        self.assertEqual(ergebnis['kanaele'], {'portal': 0, 'email': 1, 'epost': 0})
        self.assertIn('PDF unlesbar', ergebnis['rueckfaelle'][0]['text'])
        self.assertEqual(len(mail.outbox), 1)
        protokoll = EVVersandprotokoll.objects.get(ev=self.ev)
        self.assertEqual(protokoll.kanal, 'email')
        self.assertIn('Portal-Zustellung nicht möglich', protokoll.fehlertext)
        # Savepoint: kein verwaistes Dokument des gescheiterten Portal-Versuchs.
        self.assertEqual(self.alpha.dokumente.filter(kategorie='EV-Einladung').count(), 1)

    def test_postfachfehler_ohne_email_faellt_auf_epost_zurueck(self):
        beta = _eigentuemer('Beta')
        beta.adresse = 'Betaweg 3\n12345 Teststadt'
        beta.emails = []
        beta.save()
        f.eigentuemer(self.objekt, beta, nr='002')
        portal_zugang_mit_zustimmung(self.alpha)
        self.planen()
        teilnehmer_id = self.eintrag(beta)['teilnehmer_id']
        self.assertEqual(self.eintrag(beta)['kanal'], 'epost')
        ergebnis = self.versenden(plan={teilnehmer_id: 'portal'})
        self.assertEqual(ergebnis['kanaele']['epost'], 1)
        self.assertEqual(ergebnis['kanaele']['portal'], 1)  # Alpha
        self.assertEqual(len(ergebnis['rueckfaelle']), 1)

    def test_erneuter_versand_ist_idempotent(self):
        portal_zugang_mit_zustimmung(self.alpha)
        self.planen()
        self.versenden()
        with mock.patch('apps.portal.tasks.benachrichtige_zustellung.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                ergebnis = einladung_service.versende_einladungen(self.ev, self.user)
        delay.assert_not_called()
        self.assertEqual(ergebnis['kanaele']['portal'], 1)
        self.assertEqual(PZ.objects.count(), 1)
        self.assertEqual(self.alpha.dokumente.filter(kategorie='EV-Einladung').count(), 1)
        # Wie bisher entsteht je Versand eine Protokollzeile, verknüpft ist die erste.
        self.assertEqual(EVVersandprotokoll.objects.filter(ev=self.ev).count(), 2)
        self.assertEqual(PZ.objects.get().ev_versandprotokoll.status, 'erfolgreich')

    def test_neue_fassung_der_einladung_wird_neu_zugestellt(self):
        portal_zugang_mit_zustimmung(self.alpha)
        self.planen()
        self.versenden()
        einladung_service.erzeuge_einladungs_pdf(self.ev, self.user)
        self.versenden()
        self.assertEqual(PZ.objects.filter(ev=self.ev).count(), 2)


class PortalPostkopieTest(PortalEinladungBasis):
    def setUp(self):
        super().setUp()

        PortoStaffel.objects.create(
            bezeichnung='bis 10 Blatt', bis_blatt=10, preis_cent=95,
            gueltig_ab=timezone.localdate() - timedelta(days=1), erstellt_von=self.user,
        )

    def test_postkopie_schreibt_epost_zeile_und_zweites_protokoll(self):
        portal_zugang_mit_zustimmung(self.alpha, kopie='post')
        self.planen()
        ergebnis = self.versenden()

        self.assertEqual(ergebnis['gesamt'], 1)
        self.assertEqual(ergebnis['kanaele']['portal'], 1)
        self.assertEqual(ergebnis['postkopien'], 1)
        self.assertEqual(ergebnis['postkopien_fehlgeschlagen'], 0)
        self.assertEqual(len(mail.outbox), 0)

        zustellung = PZ.objects.get()
        self.assertEqual(zustellung.kopie_kanal, 'post')
        self.assertEqual(zustellung.kopie_status, PZ.KOPIE_ERLEDIGT)
        self.assertGreaterEqual(zustellung.seiten, 1)
        self.assertEqual(zustellung.kosten_cent, 95 + zustellung.seiten * 30)

        protokolle = {p.kanal: p for p in EVVersandprotokoll.objects.filter(ev=self.ev)}
        self.assertEqual(set(protokolle), {'portal', 'epost'})
        self.assertEqual(zustellung.ev_versandprotokoll, protokolle['portal'])
        self.assertEqual(zustellung.kopie_ev_versandprotokoll, protokolle['epost'])
        epost = protokolle['epost']
        self.assertEqual(epost.status, 'erfolgreich')
        self.assertIn('Alphaweg', epost.empfaenger)
        self.assertTrue(epost.epost_pfad.endswith('_Einladung.pdf'))

        ordner = einladung_service.epost_verzeichnis(self.ev)
        self.assertEqual(ergebnis['epost_ordner'], str(ordner))
        self.assertEqual(len(list(ordner.glob('*.pdf'))), 1)
        zeilen = (ordner / 'versand.csv').read_bytes().decode('utf-8-sig').split('\r\n')
        self.assertEqual(zeilen[0], 'Name;Anschrift;Einheiten;PDF-Datei')
        self.assertIn('Alphaweg', zeilen[1])
        self.assertIn('001', zeilen[1])

    def test_ereignistext_nennt_postkopien(self):
        portal_zugang_mit_zustimmung(self.alpha, kopie='post')
        self.planen()
        self.versenden()
        text = self.ev.ereignisse.get(typ='einladung_versendet').text
        self.assertIn('Portal 1', text)
        self.assertIn('Postkopien 1', text)

    def test_fehlende_anschrift_fuehrt_zu_fehlgeschlagener_postkopie_und_aufgabe(self):
        self.alpha.strasse = self.alpha.hausnummer = self.alpha.plz = self.alpha.ort = ''
        self.alpha.adresse = ''
        self.alpha.save()
        portal_zugang_mit_zustimmung(self.alpha, kopie='post')
        self.planen()
        ergebnis = self.versenden()

        self.assertEqual(ergebnis['kanaele']['portal'], 1)
        self.assertEqual(ergebnis['postkopien'], 0)
        self.assertEqual(ergebnis['postkopien_fehlgeschlagen'], 1)
        zustellung = PZ.objects.get()
        self.assertEqual(zustellung.kopie_status, PZ.KOPIE_FEHLGESCHLAGEN)
        self.assertTrue(FrontofficeAufgabe.objects.exists())
        self.assertEqual(
            EVVersandprotokoll.objects.filter(ev=self.ev, kanal='epost').count(), 0)

    def test_erneuter_versand_schreibt_erledigte_postkopie_nicht_nochmal(self):
        portal_zugang_mit_zustimmung(self.alpha, kopie='post')
        self.planen()
        self.versenden()
        ergebnis = self.versenden()
        self.assertEqual(ergebnis['postkopien'], 0)
        self.assertEqual(EVVersandprotokoll.objects.filter(kanal='epost').count(), 1)


class PortalBevollmaechtigterTest(PortalEinladungBasis):
    def setUp(self):
        super().setUp()
        self.bev = f.person(nachname='Vollmacht')
        self.bev.person_typ = '500'
        self.bev.emails = ['bev@example.org']
        self.bev.strasse, self.bev.hausnummer, self.bev.plz, self.bev.ort = (
            'Vollmachtweg', '5', '54321', 'Vertretungshausen')
        self.bev.save()
        self.alpha.zustellungsbevollmaechtigter = self.bev
        self.alpha.save()

    def test_einladung_geht_ins_postfach_des_bevollmaechtigten(self):
        zugang = portal_zugang_mit_zustimmung(self.bev)
        self.planen()
        eintrag = self.eintrag(self.alpha)
        self.assertEqual(eintrag['kanal'], 'portal')
        self.assertIn('Zustellung an Bevollmächtigten', eintrag['hinweis'])
        ergebnis = self.versenden()

        self.assertEqual(ergebnis['kanaele']['portal'], 1)
        zustellung = PZ.objects.get()
        self.assertEqual(zustellung.person, self.alpha)  # Eigentümer, nie der Zusteller
        self.assertEqual(zustellung.zugang, zugang)
        self.assertEqual(zustellung.dokument.person, self.alpha)
        protokoll = EVVersandprotokoll.objects.get(ev=self.ev)
        self.assertEqual(protokoll.person, self.alpha)
        self.assertEqual(protokoll.empfaenger, 'bev@example.org')

    def test_ruhender_eigentuemer_zugang_ist_nie_ziel(self):
        # Alpha hatte seinen eigenen Zugang, bevor der Bevollmächtigte eingetragen wurde.
        self.alpha.zustellungsbevollmaechtigter = None
        self.alpha.save()
        eigener = portal_zugang_mit_zustimmung(self.alpha)
        self.alpha.zustellungsbevollmaechtigter = self.bev
        self.alpha.save()
        zugang_service.markiere_ruhend(eigener)
        eigener.refresh_from_db()
        self.assertEqual(eigener.status, 'ruht')
        portal_zugang_ohne_zustimmung(self.bev)
        self.planen()
        # Bevollmächtigter ohne Zustimmung: kein Portal, und nie der Zugang Alphas.
        self.assertEqual(self.eintrag(self.alpha)['kanal'], 'email')
        ergebnis = self.versenden()
        self.assertFalse(PZ.objects.exists())
        self.assertEqual(ergebnis['kanaele']['portal'], 0)
        self.assertEqual([m.to for m in mail.outbox], [['bev@example.org']])

    def test_postkopie_geht_an_anschrift_des_zustellers(self):
        portal_zugang_mit_zustimmung(self.bev, kopie='post')
        PortoStaffel.objects.create(
            bezeichnung='bis 10', bis_blatt=10, preis_cent=95,
            gueltig_ab=timezone.localdate() - timedelta(days=1), erstellt_von=self.user)
        self.planen()
        ergebnis = self.versenden()
        self.assertEqual(ergebnis['postkopien'], 1)
        epost = EVVersandprotokoll.objects.get(ev=self.ev, kanal='epost')
        self.assertEqual(epost.person, self.alpha)
        self.assertIn('Vollmachtweg', epost.empfaenger)
        csv_zeile = (einladung_service.epost_verzeichnis(self.ev) / 'versand.csv').read_bytes().decode(
            'utf-8-sig').split('\r\n')[1]
        self.assertTrue(csv_zeile.startswith(self.bev.name))
