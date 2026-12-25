"""Charakterisierungstests der Zustellwege VOR der Portal-Anbindung (P4a).

Sie halten das Verhalten bei ausgeschaltetem Schalter ``PORTAL_ZUSTELLUNG_AKTIV`` fest
(Serienlauf ``automatischer_kanal``/``zustelle``/E-Post,
``kanal_service.kanal_aufloesen``/``auch_brief``, ``schreiben_service.versenden``).
Die frühere Portal-Übergangsablage ist entfernt: sie meldete Schreiben als versendet, die
niemand sehen konnte.
"""
from types import SimpleNamespace
from unittest import mock

from django.core import mail
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from apps.korrespondenz.models import SchreibenVersandprotokoll
from apps.korrespondenz.services import (
    druckstapel_service, kanal_service, schreiben_service, serienlauf_service, zustell_service,
)
from apps.portal.models import PortalZugang, PortalZustellung

from .basis_versand import VersandTestBasis, neue_einheit, neue_person, neues_ev
from .test_kanal_service import person as kanal_person, vorlage as kanal_vorlage
from .test_versand import VersandTestMixin


def portal_zugang(person, email=''):
    if email:
        person.emails = [{'adresse': email}]
        person.save(update_fields=['emails'])
    PortalZugang.objects.create(person=person, aktiv=True, erstaktivierung_am=timezone.now())
    return person


@override_settings(PORTAL_ZUSTELLUNG_AKTIV=False)
class KanalServiceSchalterAusTest(SimpleTestCase):

    def test_kein_portal_kanal(self):
        for wunsch in ('brief', 'email', 'beides'):
            with self.subTest(wunsch=wunsch):
                erg = kanal_service.kanal_aufloesen(
                    kanal_vorlage(wunsch), kanal_person(), kanal=None)
                self.assertNotEqual(erg.kanal, 'portal')

    def test_auch_brief_kennt_den_portal_kanal_nicht(self):
        schreiben = SimpleNamespace(
            kanal='portal', mahnung_id=None, mahnung=None,
            vorlage_version=SimpleNamespace(vorlage=kanal_vorlage('beides')),
        )
        self.assertTrue(kanal_service.auch_brief(schreiben))
        self.assertTrue(kanal_service.braucht_brief(schreiben))


@override_settings(PORTAL_ZUSTELLUNG_AKTIV=False)
class SerienlaufSchalterAusTest(VersandTestMixin, VersandTestBasis):

    def setUp(self):
        self.mail_aktiv()
        self.person = neue_person('Standard')

    def test_automatischer_kanal_nie_portal(self):
        # Schalter aus: im Portal wäre das Schreiben nicht zu sehen -> E-Mail bzw. E-Post
        self.assertEqual(zustell_service.automatischer_kanal(portal_zugang(neue_person('P1'))), 'epost')
        self.assertEqual(zustell_service.automatischer_kanal(
            portal_zugang(neue_person('P1M'), 'p1m@example.org')), 'email')

    def test_automatischer_kanal_bevollmaechtigter_typ_500_nicht_portal(self):
        bev = portal_zugang(neue_person('Bev', email='bev@example.org'))
        bev.person_typ = '500'
        bev.save(update_fields=['person_typ'])
        self.assertEqual(zustell_service.automatischer_kanal(bev), 'email')

    def test_automatischer_kanal_folgt_dem_zusteller(self):
        eigentuemer = neue_person('Eigen')
        bev = neue_person('Vollmacht', email='v@example.org')
        bev.person_typ = '500'
        bev.save(update_fields=['person_typ'])
        eigentuemer.zustellungsbevollmaechtigter = bev
        eigentuemer.save()
        self.assertEqual(zustell_service.automatischer_kanal(eigentuemer), 'email')

    def test_portalzugang_bekommt_mail_und_keine_portalzustellung(self):
        s = self.freigegeben(person=portal_zugang(neue_person('P2'), 'p2@example.org'))
        erg = zustell_service.zustelle(s, self.user)
        s.refresh_from_db()
        self.assertEqual((erg.kanal, erg.status), ('email', 'erfolgreich'))
        self.assertEqual((s.status, s.kanal), ('versendet', 'email'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertFalse(PortalZustellung.objects.exists())
        prot = SchreibenVersandprotokoll.objects.get(schreiben=s)
        self.assertEqual((prot.kanal, prot.status, prot.empfaenger), ('email', 'erfolgreich', 'p2@example.org'))

    def test_gescheiterte_mail_gilt_nicht_als_versendet(self):
        s = self.freigegeben(person=portal_zugang(neue_person('P3'), 'p3@example.org'))
        with mock.patch.object(schreiben_service, '_sende_mail', return_value=('', 'SMTP weg')):
            erg = zustell_service.zustelle(s, self.user)
        s.refresh_from_db()
        self.assertEqual((erg.kanal, erg.status, s.status),
                         ('email', 'fehlgeschlagen', 'versand_fehlgeschlagen'))

    def test_override_portal_faellt_auf_den_bisherigen_weg_zurueck(self):
        s = self.freigegeben(person=neue_person('OhneZugang'))
        erg = zustell_service.zustelle(s, self.user, kanal='portal')
        self.assertEqual((erg.kanal, erg.status), ('epost', 'erfolgreich'))
        self.assertIn('Portal-Zustellung ist ausgeschaltet', erg.hinweis)
        self.assertFalse(PortalZustellung.objects.exists())

    def test_versandplan_und_lauf_ende_zu_ende(self):
        personen = (
            portal_zugang(neue_person('LP')),
            neue_person('LM', email='lm@example.org', zustimmung=True),
            neue_person('LE'),
        )
        for nr, person in enumerate(personen, start=60):
            neues_ev(neue_einheit(self.s.objekt, str(nr)), person)
        version = self.vorlage('charakt', 'eigentuemer_allgemein', kanal_standard='brief')
        lauf = serienlauf_service.freigeben(
            serienlauf_service.starte(version, self.s.objekt, user=self.user), self.user)
        lauf = serienlauf_service.verarbeite(lauf, self.user)
        self.assertEqual(lauf.status, 'versendet')
        kanaele = {s.empfaenger.nachname: (s.kanal, s.status) for s in lauf.schreiben.all()}
        self.assertEqual(kanaele['LP'], ('epost', 'versendet'))
        self.assertEqual(kanaele['LM'], ('email', 'versendet'))
        self.assertEqual(kanaele['LE'], ('epost', 'versendet'))
        self.assertFalse(PortalZustellung.objects.exists())
        self.assertIsNone(lauf.druck_dokument_id)


@override_settings(PORTAL_ZUSTELLUNG_AKTIV=False)
class EinzelschreibenSchalterAusTest(VersandTestMixin, VersandTestBasis):

    def setUp(self):
        self.mail_aktiv()

    def test_portalzugang_aendert_den_einzelkanal_nicht(self):
        person = portal_zugang(neue_person('PE', email='pe@example.org', zustimmung=True))
        s = self.freigegeben(person=person)
        self.assertEqual(s.kanal, 'email')
        erg = schreiben_service.versenden(s, self.user)
        s.refresh_from_db()
        self.assertEqual((erg.ergebnis, s.kanal, s.status), ('versendet', 'email', 'versendet'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertFalse(PortalZustellung.objects.exists())

    def test_brief_bleibt_im_druckstapel(self):
        person = portal_zugang(neue_person('PB'))
        s = self.freigegeben(person=person, kanal_standard='brief')
        erg = schreiben_service.versenden(s, self.user)
        s.refresh_from_db()
        self.assertEqual((erg.ergebnis, s.kanal, s.status), ('druckstapel', 'brief', 'freigegeben'))
        self.assertIn(s, druckstapel_service.druckbereite_schreiben())

    def test_letzte_mahnstufe_mail_und_brief_ohne_portal(self):
        person = portal_zugang(neue_person('PM', email='pm@example.org', zustimmung=True))
        s = self.freigegeben(person=person, anlass='mahnung_stufe_3')
        erg = schreiben_service.versenden(s, self.user)
        self.assertEqual(erg.ergebnis, 'druckstapel')
        self.assertEqual(len(mail.outbox), 1)
        self.assertFalse(PortalZustellung.objects.exists())
        self.assertEqual(
            list(SchreibenVersandprotokoll.objects.filter(schreiben=s).values_list('kanal', flat=True)), [])
