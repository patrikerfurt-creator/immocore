"""Tests für den zentralen Zustell-Service (Portal / E-Mail / E-Post) und den E-Post-Ordner."""
from pathlib import Path

from django.core import mail
from django.utils import timezone

from apps.korrespondenz.models import SchreibenVersandprotokoll
from apps.korrespondenz.services import epost_service, schreiben_service, zustell_service
from apps.portal.models import PortalZugang

from .basis_versand import VersandTestBasis, neue_person
from .test_versand import VersandTestMixin


def _portal_person(nachname='Portalo', *, email='', aktiv=True):
    person = neue_person(nachname, email=email, zustimmung=bool(email))
    PortalZugang.objects.create(
        person=person, aktiv=aktiv,
        erstaktivierung_am=timezone.now() if aktiv else None,
    )
    return person


class AutomatischerKanalTest(VersandTestBasis):

    def test_portal_zugang_allein_genuegt_nicht(self):
        person = _portal_person(email='p@example.org')
        self.assertEqual(zustell_service.automatischer_kanal(person), 'email')

    def test_email_bei_zustimmung(self):
        person = neue_person('Mailer', email='m@example.org', zustimmung=True)
        self.assertEqual(zustell_service.automatischer_kanal(person), 'email')

    def test_mailadresse_genuegt_fuer_email(self):
        # Adresse hinterlegt, auch ohne gesetzten Zustellweg -> Mail (Zustimmung vorausgesetzt)
        person = neue_person('MitMailOhneZustellweg', email='x@example.org')
        self.assertEqual(person.zustellweg, 'post')
        self.assertEqual(zustell_service.automatischer_kanal(person), 'email')

    def test_weder_portal_noch_email(self):
        person = neue_person('Papier')
        self.assertEqual(zustell_service.automatischer_kanal(person), 'epost')

    def test_gesperrter_portalzugang_faellt_zurueck(self):
        person = _portal_person('Gesperrt', email='g@example.org', aktiv=False)
        # kein aktiver Portal-Zugang -> E-Mail (hat Adresse)
        self.assertEqual(zustell_service.automatischer_kanal(person), 'email')


class EpostServiceTest(VersandTestBasis):

    def test_dateiname_und_ablage(self):
        person = neue_person('Schulz')
        schreiben = schreiben_service.erstellen(
            self._vorlage_code(), person, objekt=self.s.objekt, user=self.user,
        )
        ordner = epost_service.verzeichnis_fuer_schreiben(schreiben)
        pfad = epost_service.schreibe_pdf(ordner, schreiben, b'%PDF-TEST')
        self.assertTrue(pfad.exists())
        self.assertIn(schreiben.nummer, pfad.name)
        self.assertEqual(pfad.read_bytes(), b'%PDF-TEST')

    def test_csv_mit_bom(self):
        person = neue_person('Schulz')
        schreiben = schreiben_service.erstellen(
            self._vorlage_code(), person, objekt=self.s.objekt, user=self.user,
        )
        ordner = epost_service.verzeichnis_fuer_schreiben(schreiben)
        pfad = epost_service.schreibe_csv(ordner, [epost_service.csv_zeile(schreiben, Path('a.pdf'))])
        roh = pfad.read_bytes()
        self.assertTrue(roh.startswith(b'\xef\xbb\xbf'))   # UTF-8-BOM
        self.assertIn('Anschrift', roh.decode('utf-8-sig'))

    def _vorlage_code(self):
        self.vorlage('epost_vorlage', 'eigentuemer_allgemein', kanal_standard='brief')
        return 'epost_vorlage'


class ZustelleTest(VersandTestMixin, VersandTestBasis):

    def setUp(self):
        self.mail_aktiv()
        self.person = neue_person('Standard')

    def test_epost_schreibt_datei_und_protokoll(self):
        person = neue_person('Papier')   # keine Mail, kein Portal, hat Anschrift
        s = self.freigegeben(person=person)
        erg = zustell_service.zustelle(s, self.user)
        s.refresh_from_db()
        self.assertEqual(erg.kanal, 'epost')
        self.assertEqual(s.status, 'versendet')
        self.assertEqual(s.kanal, 'epost')
        prot = SchreibenVersandprotokoll.objects.get(schreiben=s)
        self.assertEqual((prot.kanal, prot.status), ('epost', 'erfolgreich'))
        self.assertTrue(Path(prot.epost_pfad).exists())

    def test_epost_nachweis_mit_hausnummer(self):
        person = neue_person('Hausnr')
        s = self.freigegeben(person=person)
        zustell_service.zustelle(s, self.user)
        prot = SchreibenVersandprotokoll.objects.get(schreiben=s)
        self.assertEqual(prot.empfaenger, f'Testweg {person.hausnummer}, 60311 Frankfurt am Main')
        zeile = epost_service.csv_zeile(s, Path(prot.epost_pfad))
        self.assertEqual(zeile[1], prot.empfaenger)

    def test_epost_ohne_anschrift_fehlgeschlagen(self):
        person = neue_person('Ohne', ort='')
        person.strasse = ''
        person.plz = ''
        person.save(update_fields=['strasse', 'plz'])
        s = self.freigegeben(person=person)
        erg = zustell_service.zustelle(s, self.user)
        s.refresh_from_db()
        self.assertEqual((erg.kanal, erg.status), ('epost', 'fehlgeschlagen'))
        self.assertEqual(s.status, 'versand_fehlgeschlagen')

    def test_email_versand(self):
        person = neue_person('Mailer', email='mailer@example.org', zustimmung=True)
        s = self.freigegeben(person=person)
        erg = zustell_service.zustelle(s, self.user)
        s.refresh_from_db()
        self.assertEqual((erg.kanal, erg.status), ('email', 'erfolgreich'))
        self.assertEqual(s.status, 'versendet')
        self.assertEqual(len(mail.outbox), 1)
        prot = SchreibenVersandprotokoll.objects.get(schreiben=s)
        self.assertEqual(prot.status, 'erfolgreich')

    def test_portalzugang_ohne_mail_geht_per_epost(self):
        person = _portal_person('PortalOhneMail')
        s = self.freigegeben(person=person)
        erg = zustell_service.zustelle(s, self.user)
        s.refresh_from_db()
        self.assertEqual((erg.kanal, erg.status), ('epost', 'erfolgreich'))
        self.assertEqual(s.status, 'versendet')
        self.assertEqual(len(mail.outbox), 0)
        prot = SchreibenVersandprotokoll.objects.get(schreiben=s)
        self.assertEqual((prot.kanal, prot.status), ('epost', 'erfolgreich'))
        self.assertEqual(prot.dokument_id, s.dokument_id)

    def test_portalzugang_mit_mail_geht_per_email(self):
        person = _portal_person('PortalMitMail', email='pm@example.org')
        s = self.freigegeben(person=person)
        self.assertEqual(zustell_service.zustelle(s, self.user).kanal, 'email')
        self.assertEqual(len(mail.outbox), 1)

    def test_override_erzwingt_kanal(self):
        person = neue_person('Mailer', email='mailer@example.org', zustimmung=True)
        s = self.freigegeben(person=person)
        erg = zustell_service.zustelle(s, self.user, kanal='epost')
        self.assertEqual(erg.kanal, 'epost')   # Override schlägt die automatische Wahl


class VersandplanTest(VersandTestMixin, VersandTestBasis):

    def setUp(self):
        self.mail_aktiv()
        self.person = neue_person('Standard')

    def test_zusammenfassung_mischt_kanaele(self):
        from apps.korrespondenz.services import serienlauf_service
        version = self.vorlage('vp', 'eigentuemer_allgemein', kanal_standard='brief')
        # drei Empfänger je Kanal über je ein Einzelschreiben am selben Objekt -> Serienlauf simulieren
        lauf = serienlauf_service.anlegen(version, self.s.objekt, user=self.user)
        for person in (_portal_person('P1'), neue_person('M1', email='m1@x.de', zustimmung=True),
                       neue_person('E1')):
            schreiben_service.erstelle_aus_version(
                version, person, objekt=self.s.objekt, serienlauf=lauf, user=self.user,
            )
        plan = zustell_service.versandplan(lauf)
        self.assertEqual(plan['zusammenfassung'], {'portal': 0, 'email': 1, 'epost': 2})
        self.assertEqual(plan['anzahl'], 3)


class ZustelleEigeneTransaktionTest(VersandTestMixin, VersandTestBasis):
    """Regression 21.12.2026 (Prod, Objekt 10041): Der Serienlauf-Task ruft ``zustelle``
    ohne umgebende Transaktion auf; ``_sperre`` (select_for_update) brach dann jede
    Zustellung mit ``TransactionManagementError`` ab. ``TestCase`` öffnet selbst eine
    Transaktion und verdeckte das - deshalb wird hier geprüft, dass ``zustelle`` eine
    EIGENE Transaktion (Savepoint) öffnet, bevor gesperrt wird.
    """

    def test_zustelle_sperrt_in_eigener_transaktion(self):
        from unittest import mock

        from django.db import connection

        self.mail_aktiv()
        s = self.freigegeben(person=neue_person('Papier'))
        aussen = len(connection.savepoint_ids)
        gesehen = []
        original = schreiben_service._sperre

        def pruefe(schreiben):
            gesehen.append(len(connection.savepoint_ids))
            return original(schreiben)

        with mock.patch.object(schreiben_service, '_sperre', side_effect=pruefe):
            zustell_service.zustelle(s, self.user)
        self.assertEqual(len(gesehen), 1)
        self.assertGreater(gesehen[0], aussen)
