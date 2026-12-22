"""P4a: Anbindung der Korrespondenz an das Portal-Postfach (Spec Tests 12, 13, 15;
Architektur 4.1, 4.2, 10.5). Alle Tests mit ``PORTAL_ZUSTELLUNG_AKTIV=True``; das Verhalten
bei ausgeschaltetem Schalter hält ``test_zustellwege_charakterisierung`` fest."""
import zipfile
from datetime import timedelta
from uuid import uuid4
from io import BytesIO
from pathlib import Path
from unittest import mock

from django.core import mail
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.utils import timezone

from apps.buchhaltung.models import FrontofficeAufgabe
from apps.epostbox.models import EpostboxUebertragung
from apps.epostbox.services import uebertragung_service
from apps.korrespondenz.models import SchreibenVersandprotokoll
from apps.korrespondenz.services import (
    druckstapel_service, kanal_service, portal_anbindung_service, schreiben_service,
    serienlauf_service, zustell_service,
)
from apps.portal.models import PortalEinwilligung, PortalZugang, PortalZustellung, PortoStaffel
from apps.portal.services import einwilligung_service, einwilligung_text, postfach_service
from apps.portal.services.postfach_service import PostfachFehler

from .basis_versand import VersandTestBasis, neue_einheit, neue_person, neues_ev
from .test_versand import VersandTestMixin

PE = PortalEinwilligung
PZ = PortalZustellung
DELAY = 'apps.portal.tasks.benachrichtige_zustellung.delay'


def _zeile(zugang, art, wert):
    """Einwilligungszeile wie nach einer Erstanmeldung im Portal (Session-Id Pflicht)."""
    version, text, sha = einwilligung_text.text_mit_hash(art, wert, None)
    return PE.objects.create(
        zugang=zugang, person=zugang.person, art=art, wert=wert, text_version=version, text=text,
        text_sha256=sha, quelle=PE.QUELLE_ERSTANMELDUNG, portal_session_id=uuid4())


def portal_zugang(person, *, kopie='keine', zustimmung=True, aktiv=True):
    """Portal-Zugang mit Einwilligungszeilen (jüngste Zeile je Art zählt)."""
    zugang = PortalZugang.objects.create(
        person=person, aktiv=aktiv, erstaktivierung_am=timezone.now())
    if zustimmung:
        _zeile(zugang, PE.ART_PORTAL_ZUSTELLUNG, PE.WERT_ERTEILT)
        _zeile(zugang, PE.ART_ZUSATZKOPIE, kopie)
    return zugang


def portal_person(nachname, *, kopie='keine', zustimmung=True, email=None, **felder):
    person = neue_person(nachname, email=email or f'{nachname.lower()}@example.org', **felder)
    portal_zugang(person, kopie=kopie, zustimmung=zustimmung)
    return person


def bevollmaechtigter(eigentuemer, nachname='Vollmacht', **zugang):
    bev = neue_person(nachname, email=f'{nachname.lower()}@example.org', ort='Vertretungshausen')
    bev.person_typ = '500'
    bev.save(update_fields=['person_typ'])
    eigentuemer.zustellungsbevollmaechtigter = bev
    eigentuemer.save()
    if zugang is not None:
        portal_zugang(bev, **zugang)
    return bev


@override_settings(PORTAL_ZUSTELLUNG_AKTIV=True)
class PortalAnbindungBasis(VersandTestMixin, VersandTestBasis):

    def setUp(self):
        self.mail_aktiv()
        self.person = neue_person('Standard')
        self.user.is_staff = True
        self.user.is_superuser = True
        self.user.save()
        patcher = mock.patch(DELAY)
        self.delay = patcher.start()
        self.addCleanup(patcher.stop)

    def staffel(self):
        PortoStaffel.objects.create(
            bezeichnung='Standard', bis_blatt=10, preis_cent=95,
            gueltig_ab=timezone.localdate() - timedelta(days=1), erstellt_von=self.user)

    def benachrichtigen(self):
        """Führt die Benachrichtigungen aus, die nach dem Commit eingeplant würden."""
        for aufruf in self.delay.call_args_list:
            postfach_service.benachrichtige(aufruf.args[0])

    def serienlauf(self, personen, kanal_standard='brief', **kw):
        for nr, person in enumerate(personen, start=60):
            neues_ev(neue_einheit(self.s.objekt, str(nr)), person)
        version = self.vorlage('portal_lauf', 'eigentuemer_allgemein', kanal_standard=kanal_standard)
        lauf = serienlauf_service.starte(
            version, self.s.objekt, user=self.user,
            empfaenger_filter={'ausschliessen': [str(self.s.ev.pk)]}, **kw)
        # Mustermann (Szenario) bleibt außen vor; sonst wäre er ein weiterer E-Post-Empfänger.
        lauf = serienlauf_service.freigeben(lauf, self.user)
        with self.captureOnCommitCallbacks(execute=True):
            return serienlauf_service.verarbeite(lauf, self.user)

    def einzel(self, person, **kw):
        s = self.freigegeben(person=person, **kw)
        with self.captureOnCommitCallbacks(execute=True):
            erg = schreiben_service.versenden(s, self.user)
        s.refresh_from_db()
        return s, erg

    def protokolle(self, s, kanal):
        return list(SchreibenVersandprotokoll.objects.filter(schreiben=s, kanal=kanal))


class RoutingTest(PortalAnbindungBasis):
    """Spec Test 15: nie 'portal' für den falschen Zusteller."""

    def test_mit_zustimmung_portal(self):
        person = portal_person('Mit')
        self.assertEqual(zustell_service.automatischer_kanal(person), 'portal')
        erg = kanal_service.kanal_aufloesen(self.vorlage('r1', kanal_standard='email').vorlage, person)
        self.assertEqual(erg.kanal, 'portal')

    def test_ohne_zustimmung_nie_portal(self):
        person = portal_person('Ohne', zustimmung=False)
        self.assertEqual(zustell_service.automatischer_kanal(person), 'email')
        vorlage = self.vorlage('r2', kanal_standard='email').vorlage
        self.assertNotEqual(kanal_service.kanal_aufloesen(vorlage, person).kanal, 'portal')

    def test_widerrufene_zustimmung_nie_portal(self):
        person = portal_person('Widerruf')
        einwilligung_service._schreibe_zeile(
            person.portal_zugang, PE.ART_PORTAL_ZUSTELLUNG, PE.WERT_WIDERRUFEN,
            quelle=PE.QUELLE_VERWALTUNG, erfasst_von=self.user)
        self.assertEqual(zustell_service.automatischer_kanal(person), 'email')

    def test_gesperrter_zugang_nie_portal(self):
        person = portal_person('Gesperrt')
        PortalZugang.objects.filter(person=person).update(aktiv=False)
        self.assertEqual(zustell_service.automatischer_kanal(person), 'email')

    def test_wunsch_brief_bleibt_brief(self):
        person = portal_person('Brief')
        vorlage = self.vorlage('r3', kanal_standard='brief').vorlage
        self.assertEqual(kanal_service.kanal_aufloesen(vorlage, person).kanal, 'brief')

    def test_bevollmaechtigter_ohne_zugang_nie_portal_fuer_den_eigentuemer(self):
        eigentuemer = portal_person('Eigen')
        bevollmaechtigter(eigentuemer, zustimmung=False)
        self.assertEqual(zustell_service.automatischer_kanal(eigentuemer), 'email')   # Bevollmächtigter hat Mail
        vorlage = self.vorlage('r4', kanal_standard='email').vorlage
        self.assertNotEqual(
            kanal_service.kanal_aufloesen(vorlage, eigentuemer.zustell_adressat()).kanal, 'portal')

    def test_ruhender_eigentuemer_zugang_zaehlt_nicht(self):
        eigentuemer = portal_person('Ruht')
        bev = bevollmaechtigter(eigentuemer, zustimmung=False)
        PortalZugang.objects.filter(person=bev).delete()
        self.assertEqual(eigentuemer.portal_zugang.status, 'ruht')
        self.assertNotEqual(zustell_service.automatischer_kanal(eigentuemer), 'portal')

    def test_bevollmaechtigter_mit_zustimmung_bekommt_zustellung_fuer_den_eigentuemer(self):
        eigentuemer = portal_person('Vertreten')
        bev = bevollmaechtigter(eigentuemer, kopie='post')
        self.assertEqual(zustell_service.automatischer_kanal(eigentuemer), 'portal')
        s, erg = self.einzel(eigentuemer)
        zustellung = PZ.objects.get(schreiben=s)
        self.assertEqual((s.kanal, s.status, erg.ergebnis), ('portal', 'versendet', 'versendet'))
        self.assertEqual(zustellung.person, eigentuemer)
        self.assertEqual(zustellung.zugang.person, bev)
        # Die Postkopie geht an die Anschrift des Bevollmächtigten.
        kopie = self.protokolle(s, 'epost')[0]
        self.assertIn('Vertretungshausen', kopie.empfaenger)
        self.assertEqual(zustellung.kopie_status, PZ.KOPIE_ERLEDIGT)


class SerienlaufPortalTest(PortalAnbindungBasis):

    def lauf_mit(self, person, **kw):
        lauf = self.serienlauf([person], **kw)
        return lauf, lauf.schreiben.get(empfaenger=person)

    def test_portal_zweig_ohne_mail_bruecke(self):
        person = portal_person('Portalo')
        lauf, s = self.lauf_mit(person)
        self.assertEqual(lauf.status, 'versendet')
        self.assertEqual((s.kanal, s.status), ('portal', 'versendet'))
        zustellung = PZ.objects.get(schreiben=s)
        self.assertEqual(
            (zustellung.quelle, zustellung.serienlauf_id, zustellung.person_id, zustellung.dokument_id),
            ('serienlauf', lauf.id, person.id, s.dokument_id))
        self.assertEqual((zustellung.einheit_id, zustellung.objekt_id), (s.einheit_id, s.objekt_id))
        self.assertEqual(zustellung.kopie_status, PZ.KOPIE_NICHT_NOETIG)
        prot = SchreibenVersandprotokoll.objects.get(schreiben=s)
        self.assertEqual((prot.kanal, prot.status, prot.dokument_id), ('portal', 'abgelegt', s.dokument_id))
        self.assertEqual(self.delay.call_count, 1)
        self.assertEqual(len(mail.outbox), 0)         # keine alte Mail-Brücke, Mail macht der Portal-Task
        self.assertIsNone(lauf.druck_dokument_id)

    def test_kopie_email_pdf_im_anhang_der_benachrichtigung(self):
        person = portal_person('Mailkopie', kopie='email')
        _, s = self.lauf_mit(person)
        zustellung = PZ.objects.get(schreiben=s)
        self.assertEqual((zustellung.kopie_kanal, zustellung.kopie_status), ('email', PZ.KOPIE_NICHT_NOETIG))
        self.assertEqual(self.protokolle(s, 'epost'), [])
        self.benachrichtigen()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['mailkopie@example.org'])
        name, inhalt, typ = mail.outbox[0].attachments[0]
        self.assertTrue(inhalt.startswith(b'%PDF'))

    def test_kopie_post_e_post_auftrag_mit_seiten(self):
        self.staffel()
        person = portal_person('Postkopie', kopie='post')
        lauf, s = self.lauf_mit(person)
        zustellung = PZ.objects.get(schreiben=s)
        self.assertEqual((zustellung.kopie_kanal, zustellung.kopie_status), ('post', PZ.KOPIE_ERLEDIGT))
        self.assertGreaterEqual(zustellung.seiten, 1)
        self.assertEqual(zustellung.blatt, zustellung.seiten)
        self.assertEqual(zustellung.kosten_cent, 95 + zustellung.seiten * 30)
        kopie = self.protokolle(s, 'epost')
        self.assertEqual(len(kopie), 1)
        self.assertEqual((kopie[0].status, zustellung.kopie_versandprotokoll_id), ('erfolgreich', kopie[0].id))
        self.assertTrue(Path(kopie[0].epost_pfad).exists())
        self.assertIn(f'SL_{lauf.id}', kopie[0].epost_pfad)
        self.assertEqual(kopie[0].empfaenger, f'Testweg {person.hausnummer}, 60311 Frankfurt am Main')
        self.assertEqual(len(self.protokolle(s, 'portal')), 1)
        self.assertEqual(s.status, 'versendet')
        # Postkopie landet im E-Post-Paket des Laufs
        with zipfile.ZipFile(BytesIO(zustell_service.epost_paket(lauf))) as zf:
            self.assertIn(Path(kopie[0].epost_pfad).name, zf.namelist())

    def test_epostbox_uebernimmt_die_postkopie_zeile(self):
        person = portal_person('Epostbox', kopie='post')
        _, s = self.lauf_mit(person)
        kopie = self.protokolle(s, 'epost')[0]
        with override_settings(EPOSTBOX_AKTIV=True):
            anzahl = uebertragung_service.erfasse_neue(timezone.now() - timedelta(days=1))
        self.assertEqual(anzahl, 1)
        uebertragung = EpostboxUebertragung.objects.get(schreiben_versandprotokoll=kopie)
        self.assertEqual((uebertragung.status, uebertragung.lokaler_pfad), ('offen', kopie.epost_pfad))
        # Die Portal-Zeile erzeugt keinen Auftrag
        self.assertEqual(EpostboxUebertragung.objects.count(), 1)

    def test_postkopie_ohne_anschrift_fehlgeschlagen_mit_aufgabe(self):
        person = portal_person('Anschriftlos', kopie='post', ort='')
        person.strasse = ''
        person.plz = ''
        person.save(update_fields=['strasse', 'plz'])
        lauf, s = self.lauf_mit(person)
        zustellung = PZ.objects.get(schreiben=s)
        self.assertEqual(zustellung.kopie_status, PZ.KOPIE_FEHLGESCHLAGEN)
        self.assertIn('Anschrift', zustellung.kopie_fehler)
        self.assertEqual(s.status, 'versendet')                     # Portal-Zustellung gilt trotzdem
        self.assertEqual(self.protokolle(s, 'epost'), [])
        self.assertEqual(lauf.status, 'versendet')
        self.assertTrue(FrontofficeAufgabe.objects.filter(
            aufgabe_typ='portal_zustellung', beschreibung__contains='Postkopie').exists())

    def test_postfachfehler_faellt_auf_mail_zurueck(self):
        person = portal_person('Fehler')
        with mock.patch.object(postfach_service, 'seiten_zaehlen', side_effect=PostfachFehler('defekt')):
            lauf, s = self.lauf_mit(person)
        self.assertEqual(lauf.status, 'versendet')                  # kein Abbruch
        self.assertEqual((s.kanal, s.status), ('email', 'versendet'))
        self.assertFalse(PZ.objects.exists())
        self.assertEqual(self.protokolle(s, 'portal'), [])
        self.assertEqual([p.status for p in self.protokolle(s, 'email')], ['erfolgreich'])
        self.assertEqual(len(mail.outbox), 1)

    def test_postfachfehler_ergebnis_traegt_hinweis(self):
        person = portal_person('Hinweis')
        s = self.freigegeben(person=person)
        with mock.patch.object(postfach_service, 'seiten_zaehlen', side_effect=PostfachFehler('defekt')):
            erg = zustell_service.zustelle(s, self.user, kanal='portal')
        self.assertEqual((erg.kanal, erg.status), ('email', 'erfolgreich'))
        self.assertIn('Portal nicht möglich (defekt)', erg.hinweis)

    def test_override_portal_ohne_moeglichkeit_faellt_zurueck(self):
        mit_mail = portal_person('OhneZustimmung', zustimmung=False)
        s = self.freigegeben(person=mit_mail)
        erg = zustell_service.zustelle(s, self.user, kanal='portal')
        s.refresh_from_db()
        self.assertEqual((erg.kanal, erg.status, s.kanal), ('email', 'erfolgreich', 'email'))
        self.assertIn('Zustimmung', erg.hinweis)
        self.assertFalse(PZ.objects.exists())
        self.assertEqual(self.protokolle(s, 'portal'), [])

        papier = neue_person('Papier')
        s2 = self.freigegeben(person=papier, kanal_standard='brief')
        erg2 = zustell_service.zustelle(s2, self.user, kanal='portal')
        self.assertEqual((erg2.kanal, erg2.status), ('epost', 'erfolgreich'))
        self.assertIn('keinen Portal-Zugang', erg2.hinweis)

    def test_override_portal_mit_moeglichkeit_geht_ins_postfach(self):
        s = self.freigegeben(person=portal_person('Gut'))
        erg = zustell_service.zustelle(s, self.user, kanal='portal')
        self.assertEqual((erg.kanal, erg.status), ('portal', 'abgelegt'))
        self.assertEqual(PZ.objects.filter(schreiben=s).count(), 1)

    def test_mischlauf_je_kanal(self):
        personen = [
            portal_person('LPortal'),
            neue_person('LMail', email='lmail@example.org', zustimmung=True),
            neue_person('LPost'),
        ]
        lauf = self.serienlauf(personen)
        kanaele = {s.empfaenger.nachname: (s.kanal, s.status) for s in lauf.schreiben.all()}
        self.assertEqual(kanaele['LPortal'], ('portal', 'versendet'))
        self.assertEqual(kanaele['LMail'], ('email', 'versendet'))
        self.assertEqual(kanaele['LPost'], ('epost', 'versendet'))
        self.assertEqual(PZ.objects.count(), 1)

    def test_idempotenz_bereitstellung_und_postkopie(self):
        person = portal_person('Doppelt', kopie='post')
        _, s = self.lauf_mit(person)
        portal_anbindung_service.stelle_bereit_und_protokolliere(s, self.user, quelle='serienlauf')
        self.assertEqual(PZ.objects.filter(schreiben=s).count(), 1)
        self.assertEqual(len(self.protokolle(s, 'portal')), 1)
        self.assertEqual(len(self.protokolle(s, 'epost')), 1)
        self.assertEqual(self.delay.call_count, 1)

    def test_erneuter_lauf_aendert_nichts(self):
        person = portal_person('Erneut', kopie='post')
        lauf, s = self.lauf_mit(person)
        with self.assertRaises(ValidationError):
            serienlauf_service.verarbeite(lauf, self.user)
        self.assertEqual(PZ.objects.count(), 1)
        self.assertEqual(SchreibenVersandprotokoll.objects.filter(schreiben=s).count(), 2)


class EinzelschreibenPortalTest(PortalAnbindungBasis):

    def test_einzelschreiben_geht_ins_postfach_nicht_in_den_druckstapel(self):
        person = portal_person('Einzel')
        s, erg = self.einzel(person)
        self.assertEqual((erg.ergebnis, s.kanal, s.status), ('versendet', 'portal', 'versendet'))
        zustellung = PZ.objects.get(schreiben=s)
        self.assertEqual((zustellung.quelle, zustellung.person_id), ('einzelschreiben', person.id))
        self.assertFalse(zustellung.post_kostenfrei)
        prot = SchreibenVersandprotokoll.objects.get(schreiben=s)
        self.assertEqual((prot.kanal, prot.status), ('portal', 'abgelegt'))
        self.assertNotIn(s, druckstapel_service.druckbereite_schreiben())
        self.assertFalse(kanal_service.auch_brief(s))
        self.assertFalse(kanal_service.braucht_brief(s))
        self.assertEqual(len(mail.outbox), 0)

    def test_explizit_brief_geht_trotzdem_als_brief(self):
        person = portal_person('Brief')
        s = self.freigegeben(person=person)
        erg = schreiben_service.versenden(s, self.user, kanal='brief')
        s.refresh_from_db()
        self.assertEqual((erg.ergebnis, s.kanal, s.status), ('druckstapel', 'brief', 'freigegeben'))
        self.assertFalse(PZ.objects.exists())

    def test_kopie_post_einzelschreiben(self):
        self.staffel()
        person = portal_person('EinzelPost', kopie='post')
        s, _ = self.einzel(person)
        zustellung = PZ.objects.get(schreiben=s)
        self.assertEqual(zustellung.kopie_status, PZ.KOPIE_ERLEDIGT)
        self.assertEqual(zustellung.kosten_cent, 95 + zustellung.seiten * 30)
        kopie = self.protokolle(s, 'epost')[0]
        self.assertIn(f'EINZEL_{s.id}', kopie.epost_pfad)
        self.assertTrue(Path(kopie.epost_pfad).exists())

    def test_kopie_email_einzelschreiben(self):
        person = portal_person('EinzelMail', kopie='email')
        s, _ = self.einzel(person)
        self.assertEqual(self.protokolle(s, 'epost'), [])
        self.benachrichtigen()
        self.assertEqual(len(mail.outbox[0].attachments), 1)

    def test_letzte_mahnstufe_portal_und_kostenfreie_post(self):
        """Spec Test 13."""
        self.staffel()
        person = portal_person('Mahn', kopie='keine')
        s, erg = self.einzel(person, anlass='mahnung_stufe_3')
        self.assertEqual((erg.ergebnis, s.kanal, s.status), ('versendet', 'portal', 'versendet'))
        zustellung = PZ.objects.get(schreiben=s)
        self.assertTrue(zustellung.post_kostenfrei)
        self.assertEqual(zustellung.kosten_cent, 0)
        self.assertEqual(zustellung.kopie_status, PZ.KOPIE_ERLEDIGT)
        self.assertEqual(len(self.protokolle(s, 'epost')), 1)
        self.assertEqual(len(self.protokolle(s, 'portal')), 1)
        self.assertNotIn(s, druckstapel_service.druckbereite_schreiben())

    def test_vorletzte_mahnstufe_keine_post(self):
        person = portal_person('Mahn2')
        s, _ = self.einzel(person, anlass='mahnung_stufe_2')
        self.assertFalse(PZ.objects.get(schreiben=s).post_kostenfrei)
        self.assertEqual(self.protokolle(s, 'epost'), [])

    def test_nicht_bereitstellbar_gibt_validierungsfehler_ohne_spuren(self):
        person = portal_person('Defekt')
        s = self.freigegeben(person=person)
        with mock.patch.object(postfach_service, 'seiten_zaehlen', side_effect=PostfachFehler('kaputt')):
            with self.assertRaisesMessage(ValidationError, 'Portal-Zustellung nicht möglich'):
                schreiben_service.versenden(s, self.user)
        s.refresh_from_db()
        self.assertEqual(s.status, 'freigegeben')
        self.assertFalse(PZ.objects.exists())
        self.assertFalse(SchreibenVersandprotokoll.objects.filter(schreiben=s).exists())

    def test_idempotenz(self):
        person = portal_person('EinzelDoppelt', kopie='post')
        s, _ = self.einzel(person)
        portal_anbindung_service.stelle_schreiben_bereit(s, self.user)
        self.assertEqual(PZ.objects.filter(schreiben=s).count(), 1)
        self.assertEqual(len(self.protokolle(s, 'portal')), 1)
        self.assertEqual(len(self.protokolle(s, 'epost')), 1)
