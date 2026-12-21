"""Tests für den epostbox-Abgleich - mit SFTP-Attrappe, ohne Netz.

Die Briefe entstehen über den echten Zustell-Service (Kanal epost), damit
Protokoll und PDF genau so vorliegen wie im Betrieb.
"""
from datetime import timedelta

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from apps.buchhaltung.models import FrontofficeAufgabe
from apps.epostbox.models import EpostboxUebertragung
from apps.epostbox.services import uebertragung_service as svc
from apps.epostbox.services.sftp_client import UploadFehler, VerbindungsFehler
from apps.korrespondenz.models import SchreibenVersandprotokoll
from apps.korrespondenz.services import zustell_service
from apps.korrespondenz.tests.basis_versand import VersandTestBasis, neue_person
from apps.korrespondenz.tests.test_versand import VersandTestMixin

AKTIV = dict(
    EPOSTBOX_AKTIV=True, EPOSTBOX_SFTP_HOST='sftp.test', EPOSTBOX_SFTP_USER='u',
    EPOSTBOX_SFTP_PASSWORD='p', EPOSTBOX_UPLOAD_AB='2000-01-01',
)


class FakeSftp:
    """Merkt sich Uploads; ``import.csv`` und ``problems/`` frei vorgebbar."""

    def __init__(self, *, verbindung_kaputt=False, upload_kaputt=False):
        self.verbindung_kaputt = verbindung_kaputt
        self.upload_kaputt = upload_kaputt
        self.hochgeladen = []
        self.import_csv = None
        self.problems = []

    def __call__(self):  # als sftp_factory verwendbar
        return self

    def __enter__(self):
        if self.verbindung_kaputt:
            raise VerbindungsFehler('timeout')
        return self

    def __exit__(self, *exc):
        return False

    def hochladen(self, lokal, remote):
        if self.upload_kaputt:
            raise UploadFehler('EOF während put')
        self.hochgeladen.append(remote)

    def lese_text(self, name):
        return self.import_csv

    def liste(self, ordner):
        return list(self.problems)

    def bestaetige(self, remote, status='successfully imported', auftrag='13970'):
        zeile = f'2026-12-21 14:48:56|{remote}|{auftrag}|simplex|color|Sbf|DL|1|{status}'
        self.import_csv = (self.import_csv + '\n' if self.import_csv else '') + zeile


@override_settings(**AKTIV)
class AbgleichTest(VersandTestMixin, VersandTestBasis):

    def setUp(self):
        self.person = neue_person('Papier')   # keine Mail, kein Portal -> epost

    def epost_brief(self):
        s = self.freigegeben(person=self.person)
        erg = zustell_service.zustelle(s, self.user)
        self.assertEqual(erg.kanal, 'epost')
        return SchreibenVersandprotokoll.objects.get(schreiben=s)

    # --- Konfiguration -------------------------------------------------------
    @override_settings(EPOSTBOX_AKTIV=False)
    def test_inaktiv_ist_noop(self):
        self.epost_brief()
        fake = FakeSftp()
        erg = svc.abgleich(fake)
        self.assertFalse(erg['ok'])
        self.assertEqual(fake.hochgeladen, [])
        self.assertFalse(EpostboxUebertragung.objects.exists())

    @override_settings(EPOSTBOX_UPLOAD_AB='')
    def test_ohne_stichtag_kein_upload(self):
        self.epost_brief()
        erg = svc.abgleich(FakeSftp())
        self.assertIn('EPOSTBOX_UPLOAD_AB', erg['uebersprungen'])

    def test_altbestand_vor_stichtag_wird_ignoriert(self):
        self.epost_brief()
        morgen = (timezone.now() + timedelta(days=1)).isoformat()
        fake = FakeSftp()
        with override_settings(EPOSTBOX_UPLOAD_AB=morgen):
            svc.abgleich(fake)
        self.assertEqual(fake.hochgeladen, [])
        self.assertFalse(EpostboxUebertragung.objects.exists())

    # --- Normalfall ----------------------------------------------------------
    def test_upload_und_bestaetigung(self):
        prot = self.epost_brief()
        fake = FakeSftp()
        erg = svc.abgleich(fake)
        self.assertEqual(erg['hochgeladen'], 1)
        u = EpostboxUebertragung.objects.get(schreiben_versandprotokoll=prot)
        self.assertEqual(u.status, 'hochgeladen')
        self.assertEqual(fake.hochgeladen, [u.remote_dateiname])
        self.assertTrue(u.remote_dateiname.startswith('IC-'))
        self.assertEqual(len(u.sha256), 64)

        fake.bestaetige(u.remote_dateiname)
        svc.abgleich(fake)
        u.refresh_from_db()
        self.assertEqual((u.status, u.auftragsnummer, u.seiten), ('bestaetigt', '13970', 1))
        self.assertEqual(fake.hochgeladen, [u.remote_dateiname])   # kein zweiter Upload

    def test_zweiter_lauf_laedt_nicht_erneut(self):
        self.epost_brief()
        fake = FakeSftp()
        svc.abgleich(fake)
        svc.abgleich(fake)
        self.assertEqual(len(fake.hochgeladen), 1)

    def test_fremde_zeilen_in_import_csv_stoeren_nicht(self):
        self.epost_brief()
        fake = FakeSftp()
        svc.abgleich(fake)
        fake.bestaetige('Testdokument_SFTP_2026-12-21.pdf')
        svc.abgleich(fake)
        self.assertEqual(EpostboxUebertragung.objects.get().status, 'hochgeladen')

    # --- Probleme ------------------------------------------------------------
    def test_abgelehnt_laut_import_csv_meldet_aufgabe(self):
        self.epost_brief()
        fake = FakeSftp()
        svc.abgleich(fake)
        u = EpostboxUebertragung.objects.get()
        fake.bestaetige(u.remote_dateiname, status='address not found')
        svc.abgleich(fake)
        u.refresh_from_db()
        self.assertEqual(u.status, 'abgelehnt')
        self.assertIn('address not found', u.fehlertext)
        self.assertTrue(u.aufgabe_gemeldet)
        self.assertEqual(FrontofficeAufgabe.objects.filter(aufgabe_typ='epostbox_problem').count(), 1)

    def test_datei_in_problems_ist_abgelehnt(self):
        self.epost_brief()
        fake = FakeSftp()
        svc.abgleich(fake)
        u = EpostboxUebertragung.objects.get()
        fake.problems = [u.remote_dateiname]
        svc.abgleich(fake)
        u.refresh_from_db()
        self.assertEqual(u.status, 'abgelehnt')
        self.assertTrue(u.aufgabe_gemeldet)

    def test_keine_rueckmeldung_nach_frist(self):
        self.epost_brief()
        fake = FakeSftp()
        svc.abgleich(fake)
        EpostboxUebertragung.objects.update(hochgeladen_am=timezone.now() - timedelta(hours=2))
        svc.abgleich(fake)
        u = EpostboxUebertragung.objects.get()
        self.assertEqual(u.status, 'keine_rueckmeldung')
        self.assertTrue(u.aufgabe_gemeldet)
        self.assertEqual(len(fake.hochgeladen), 1)

    def test_verbindungsfehler_bleibt_offen_und_wird_nachgereicht(self):
        self.epost_brief()
        kaputt = FakeSftp(verbindung_kaputt=True)
        erg = svc.abgleich(kaputt)
        self.assertFalse(erg['ok'])
        u = EpostboxUebertragung.objects.get()
        self.assertEqual(u.status, 'offen')

        heil = FakeSftp()
        svc.abgleich(heil)
        u.refresh_from_db()
        self.assertEqual(u.status, 'hochgeladen')
        self.assertEqual(len(heil.hochgeladen), 1)

    def test_viele_verbindungsfehler_melden_einmal(self):
        self.epost_brief()
        kaputt = FakeSftp(verbindung_kaputt=True)
        for _ in range(svc.MAX_VERBINDUNGSVERSUCHE + 2):
            svc.abgleich(kaputt)
        u = EpostboxUebertragung.objects.get()
        self.assertEqual(u.status, 'offen')
        self.assertTrue(u.aufgabe_gemeldet)
        self.assertEqual(FrontofficeAufgabe.objects.filter(aufgabe_typ='epostbox_problem').count(), 1)

    def test_upload_abbruch_wird_nicht_wiederholt(self):
        self.epost_brief()
        svc.abgleich(FakeSftp(upload_kaputt=True))
        u = EpostboxUebertragung.objects.get()
        self.assertEqual(u.status, 'fehler')
        self.assertTrue(u.aufgabe_gemeldet)
        heil = FakeSftp()
        svc.abgleich(heil)
        self.assertEqual(heil.hochgeladen, [])

    def test_fehlende_pdf_wird_uebersprungen(self):
        prot = self.epost_brief()
        from pathlib import Path
        Path(prot.epost_pfad).unlink()
        fake = FakeSftp()
        svc.abgleich(fake)
        self.assertEqual(EpostboxUebertragung.objects.get().status, 'uebersprungen')
        self.assertEqual(fake.hochgeladen, [])

    def test_inhaltsgleiche_datei_nur_einmal(self):
        prot = self.epost_brief()
        fake = FakeSftp()
        svc.abgleich(fake)
        # Zweites Protokoll auf dieselbe (unveränderte) Datei, z.B. Doppelprotokoll.
        SchreibenVersandprotokoll.objects.create(
            schreiben=prot.schreiben, kanal='epost', status='erfolgreich',
            epost_pfad=prot.epost_pfad, versendet_von=self.user,
        )
        svc.abgleich(fake)
        self.assertEqual(len(fake.hochgeladen), 1)
        self.assertEqual(EpostboxUebertragung.objects.filter(status='uebersprungen').count(), 1)


class ParserTest(SimpleTestCase):
    def test_import_csv_zeile(self):
        zeilen = svc.parse_import_csv(
            '2026-12-21 14:48:56|a.pdf|13970|simplex|color|Sbf|DL|1|successfully imported\n\n'
            'kaputt\n'
        )
        self.assertEqual(list(zeilen), ['a.pdf'])
        self.assertEqual(zeilen['a.pdf'][2], '13970')

    def test_remote_name_eindeutig_und_sauber(self):
        name = svc._remote_name('12345678-aaaa', '/app/media/epost/SL_1/müller hans_K/2026.pdf')
        self.assertTrue(name.startswith('IC-12345678_'))
        self.assertRegex(name, r'^[A-Za-z0-9._-]+$')


@override_settings(**AKTIV)
class EvEinladungTest(VersandTestBasis):
    """EV-Einladungen (versammlung.EVVersandprotokoll) laufen denselben Weg."""

    def test_ev_einladung_wird_hochgeladen_und_problem_gemeldet(self):
        from pathlib import Path

        from django.conf import settings

        from apps.versammlung.models import Eigentuemerversammlung, EVVersandprotokoll
        from apps.versammlung.tests import factories as f

        ev = Eigentuemerversammlung.objects.create(objekt=f.objekt(), erstellt_von=self.user)
        ordner = Path(settings.MEDIA_ROOT) / 'epost' / f'EV_{ev.id}_2026-12-21'
        ordner.mkdir(parents=True, exist_ok=True)
        pdf = ordner / 'koch-christian_Einladung.pdf'
        pdf.write_bytes(b'%PDF-1.4 test')
        prot = EVVersandprotokoll.objects.create(
            ev=ev, person=f.person(), kanal='epost', status='erfolgreich',
            empfaenger='Am alten Bach 5c, 61440 Oberursel', epost_pfad=str(pdf),
            versendet_von=self.user,
        )
        fake = FakeSftp()
        svc.abgleich(fake)
        u = EpostboxUebertragung.objects.get(ev_versandprotokoll=prot)
        self.assertEqual(fake.hochgeladen, [u.remote_dateiname])
        self.assertTrue(u.remote_dateiname.endswith('_koch-christian_Einladung.pdf'))

        fake.problems = [u.remote_dateiname]
        svc.abgleich(fake)
        u.refresh_from_db()
        self.assertEqual(u.status, 'abgelehnt')
        aufgabe = FrontofficeAufgabe.objects.get(aufgabe_typ='epostbox_problem')
        self.assertEqual(aufgabe.objekt_id, ev.objekt_id)
        self.assertIn('EV-Einladung', aufgabe.beschreibung)
