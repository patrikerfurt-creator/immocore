"""Phase 6d-2: Korrespondenz-Anbindung und Versand der BK-Abrechnung Mieter (Anschreiben + BK-Abrechnung als PDF-Anlage).

Golden aus 6c/6d-1: V1 = steuerpflichtiger Gewerbevertrag 19 % (Nachzahlung 238), V2 = steuerfreier Wohnvertrag (Nachzahlung 180). 'heute' = 15.01.2028 (Abrechnungsdatum), Faelligkeit
beim Verbuchen = 14.02.2028. Mails nur gemockt (``mail_versand_service``), der Celery-Task laeuft synchron; ``transaction.on_commit`` wird im TestCase mit
``captureOnCommitCallbacks`` ausgefuehrt. Wie in 6c/6d-1 patcht die Basis die harte Code-Sperre ``_FOLGESTELLEN_6C4_FERTIG`` zentral; ``OhneFreigabeTest`` laeuft ohne Patch.
"""
import re
import shutil
import tempfile
from datetime import date, timedelta
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.test import override_settings

from apps.buchhaltung.models import FrontofficeAufgabe, MietBKMieterabrechnung, MietSollstellung
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_ausgabe_service as ausgabe
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services import bk_versand_service as versand
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D2, KorrekturBasis
from apps.buchhaltung.tests.bk_verbuchen_basis import D1, VerbuchenBasis
from apps.buchhaltung.tests.bk_verbuchung_basis import VerbuchungsBasis
from apps.buchhaltung.tests.test_bk_ausgabe import AusgabeBasis, IBAN, VERMIETER, seiten_von, text_von
from apps.buchhaltung.tests.test_bk_verbuchen_race import VerbuchenRaceBasis
from apps.dokumente.models import Dokument
from apps.korrespondenz.models import Schreiben, Vorlage, VorlagenVersion
from apps.korrespondenz.services import (
    bk_anbindung_service, druckstapel_service, kontext_service, mail_versand_service, registry, schreiben_service, seed_service, vorlage_service,
)
from apps.korrespondenz.tests import fixtures_brief
from apps.objekte.models import Bankkonto, Objekt
from apps.personen.models import Mietvertrag, Person

API = '/api/v1/bk'
TASK_DELAY = 'apps.korrespondenz.tasks.versende_schreiben.delay'
STEUER_MIT_BETRAG = re.compile(r'(?i)(umsatzsteuer|\bust\b|mwst)[^\n]{0,40}\d+,\d{2}')


def roher_text(pdf: bytes) -> str:
    """Text aller Seiten MIT Zeilenumbruechen (fuer zeilenweise Regex-Pruefungen)."""
    import pymupdf
    with pymupdf.open(stream=pdf, filetype='pdf') as doc:
        return '\n'.join(seite.get_text() for seite in doc)


def pdf_von(dokument) -> bytes:
    with dokument.datei.open('rb') as f:
        return f.read()


class VersandBasis(AusgabeBasis, KorrekturBasis):
    """Wie ``AusgabeBasis`` (beide Schalter EIN, Code-Sperre gepatcht, Vermieterangaben, Bankkonto, temporaerer MEDIA_ROOT) plus Briefbogen, Betreuer, gepflegte Mieter-Anschriften,
    das FREIGEGEBENE Anschreiben-Vorlage ``bk_abrechnung_mieter`` und gemockter Mailversand (Celery-Task laeuft synchron)."""

    def setUp(self):
        super().setUp()
        from django.contrib.auth import get_user_model
        self.freigeber = get_user_model().objects.create_user('bk-freigeber', password='x', is_superuser=True)
        betreuer = get_user_model().objects.create_user('bk-betreuer', password='x', first_name='Anna', last_name='Beispiel')
        Objekt.objects.filter(pk=self.objekt.pk).update(betreuer=betreuer, mailversand_aktiv=True, bundesland='HE')
        self.objekt.refresh_from_db()
        fixtures_brief.demme_briefbogen(self.freigeber)
        for vertrag in (self.v1, self.v2):
            self.pflege_mieter(vertrag.mieter)
        seed_service.seede_bk_vorlagen()
        self.freigeben_vorlage()
        konfig = mock.patch.object(mail_versand_service, 'versand_konfiguriert', return_value=True)
        konfig.start()
        self.addCleanup(konfig.stop)
        sender = mock.patch.object(mail_versand_service, 'sende_schreiben')
        self.mail = sender.start()
        self.addCleanup(sender.stop)
        from apps.korrespondenz import tasks
        direkt = mock.patch.object(tasks.versende_schreiben, 'delay', side_effect=lambda sid, uid=None, kanal=None: tasks.versende_schreiben(sid, uid, kanal))
        self.task = direkt.start()
        self.addCleanup(direkt.stop)

    # --- Aufbau -----------------------------------------------------------------------------------------------------------------------

    @staticmethod
    def pflege_mieter(person, **felder):
        werte = dict(anrede='Herr', vorname='Max', strasse='Mieterweg', hausnummer='7', plz='60311', ort='Frankfurt am Main')
        werte.update(felder)
        for name, wert in werte.items():
            setattr(person, name, wert)
        person.briefanrede = ''
        person.save()
        person.refresh_from_db()
        return person

    @staticmethod
    def mail_mieter(person, adresse='mieter@example.org'):
        from django.utils import timezone
        person.emails = [{'adresse': adresse}]
        person.zustellweg = 'email'
        person.zustellweg_zustimmung_am = timezone.now()
        person.save()

    def freigeben_vorlage(self):
        version = VorlagenVersion.objects.get(vorlage__code=bk_anbindung_service.VORLAGE_CODE)
        vorlage_service.freigeben(version, self.freigeber)

    def mit_pdf(self, **kw):
        """Verbuchte Abrechnung (Golden 238 / 180) mit finalen PDFs."""
        abr = self.verbuchte(**kw)
        self.assertEqual(self.erzeuge(abr).status_code, 200)
        return abr

    def url(self, abr, aktion):
        return f'{API}/abrechnungen/{abr.pk}/{aktion}/'

    def vorbereiten(self, abr, *vertraege, **body):
        if vertraege:
            body['mieterabrechnung_ids'] = [str(self.mieter(abr, v).pk) for v in vertraege]
        return self.client.post(self.url(abr, 'versand-vorbereiten'), body, format='json')

    def versenden(self, abr, *vertraege, **body):
        if vertraege:
            body['mieterabrechnung_ids'] = [str(self.mieter(abr, v).pk) for v in vertraege]
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(self.url(abr, 'versenden'), body, format='json')

    def schreiben_von(self, abr, vertrag, **filter):
        return Schreiben.objects.filter(bk_mieterabrechnung=self.mieter(abr, vertrag), **filter).order_by('erstellt_am', 'pk')

    def ss(self, abr, vertrag):
        return MietSollstellung.objects.get(pk=self.mieter(abr, vertrag).sollstellung_id)

    def vorschau(self, abr, **query):
        r = self.client.get(self.url(abr, 'versandvorschau'), query)
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r.content))
        return r.data

    def zeile(self, vorschau, vertrag):
        return next(m for m in vorschau['mieter'] if m['mietvertrag'] == str(vertrag.pk))

    def codes(self, eintraege):
        return {e['code'] for e in eintraege}


# ===========================================================================
# Test 11: E-Mail-Versand
# ===========================================================================

class Test11EmailVersandTest(VersandBasis):

    def test_vorbereiten_legt_anschreiben_mit_anlage_an(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v2.mieter)
        r = self.vorbereiten(abr, self.v2)
        self.assertEqual(r.status_code, 200, r.data)
        s = self.schreiben_von(abr, self.v2).get()
        self.assertEqual((s.status, s.kanal, s.bk_mieterabrechnung_id), ('zur_pruefung', 'email', self.mieter(abr, self.v2).pk))
        self.assertEqual((s.vorlage_version.vorlage.anlass, s.empfaenger_id, s.objekt_id), ('bk_abrechnung_mieter', self.v2.mieter_id, self.objekt.pk))
        self.assertEqual(self.schreiben_von(abr, self.v1).count(), 0)                  # nur der gewaehlte Mieter
        detail = next(m for m in r.data['mieterabrechnungen'] if m['mietvertrag'] == self.v2.pk)
        self.assertEqual(detail['schreiben'], {'id': s.pk, 'nummer': s.nummer, 'status': 'zur_pruefung', 'kanal': 'email'})
        self.assertEqual((detail['versandweg'], detail['versendet_am']), ('', None))
        self.assertEqual(self.mail.call_count, 0)                                       # Vorbereiten versendet nichts

    def test_anschreiben_text_ohne_steuer_und_pdf_mit_anlage(self):
        abr = self.mit_pdf()
        for vertrag in (self.v1, self.v2):
            self.assertEqual(self.vorbereiten(abr, vertrag).status_code, 200)
        for vertrag in (self.v1, self.v2):
            s = self.schreiben_von(abr, vertrag).get()
            html = text_von_html(s.html_gerendert)
            self.assertIn('Abrechnung der Betriebskosten für den Zeitraum 01.01.2027 bis 31.12.2027', html)
            self.assertIn(vertrag.vertragsnummer, html)
            self.assertIn('Nachzahlung von', html)
            self.assertIn('innerhalb von 30 Tagen nach Zugang dieser Abrechnung', html)
            self.assertIsNone(re.search(r'(?i)(umsatzsteuer|\bust\b|mwst|mehrwertsteuer|vorsteuer|netto|brutto|steuernummer|%)', html), html)
        self.assertIn('238,00 €', text_von_html(self.schreiben_von(abr, self.v1).get().html_gerendert))
        self.assertIn('180,00 €', text_von_html(self.schreiben_von(abr, self.v2).get().html_gerendert))

    def test_versenden_mail_pdf_hat_mehr_seiten_und_vermerkt_am_ende(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v2.mieter, 'zwei@example.org')
        self.assertEqual(self.vorbereiten(abr, self.v2).status_code, 200)
        r = self.versenden(abr, self.v2)
        self.assertEqual(r.status_code, 202, r.data)
        s = self.schreiben_von(abr, self.v2).get()
        self.assertEqual((s.status, s.kanal), ('versendet', 'email'))
        self.assertEqual(self.mail.call_count, 1)
        self.assertEqual(self.mail.call_args.kwargs['adresse'], 'zwei@example.org')
        ma = self.mieter(abr, self.v2)
        self.assertEqual(ma.versandweg, 'email')
        self.assertIsNotNone(ma.versendet_am)
        abr.refresh_from_db()
        self.assertEqual(abr.status, 'verbucht')                                       # V1 ist noch nicht versendet
        schreiben_pdf, abrechnung_pdf = pdf_von(s.dokument), pdf_von(ma.dokument)
        self.assertGreater(seiten_von(schreiben_pdf), seiten_von(abrechnung_pdf))
        self.assertEqual(seiten_von(schreiben_pdf), seiten_von(abrechnung_pdf) + 1)    # Anschreiben (1 Seite) + die BK-Abrechnung
        self.assertIn('Nachzahlung 180,00 €', text_von(schreiben_pdf))
        self.assertEqual(text_von(pdf_von(ma.dokument)), text_von(abrechnung_pdf))      # das Abrechnungsdokument selbst bleibt unveraendert
        # die 202-Antwort entsteht VOR dem Commit-Hook (Versand laeuft danach): sie zeigt noch 'freigegeben'; der Endstand steht in der Vorschau
        detail = next(m for m in r.data['mieterabrechnungen'] if m['mietvertrag'] == self.v2.pk)
        self.assertEqual((detail['versandweg'], detail['schreiben']['status']), ('', 'freigegeben'))
        v = self.vorschau(abr)
        z = self.zeile(v, self.v2)
        self.assertEqual((z['versandweg'], z['schreiben']['status'], z['zustand']), ('email', 'versendet', 'versendet'))
        self.assertEqual(v['versandstand'], {'gesamt': 2, 'mit_pdf': 2, 'versendet': 1, 'zugegangen': 0})

    def test_faelligkeit_wird_nur_nach_hinten_verschoben(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v2.mieter)
        self.assertEqual(self.ss(abr, self.v2).faellig_am, date(2028, 2, 14))           # D + 30
        self.vorbereiten(abr, self.v2)
        self.heute.return_value = D2                                                    # Versand am 01.02.2028: Versand + 30 = 02.03.2028 > 14.02.2028
        self.versenden(abr, self.v2)
        self.assertEqual(self.ss(abr, self.v2).faellig_am, date(2028, 3, 2))
        self.assertEqual(self.ss(abr, self.v1).faellig_am, date(2028, 2, 14))           # anderer Mieter unberuehrt

    def test_faelligkeit_bei_versand_am_abrechnungstag_unveraendert(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v2.mieter)
        self.vorbereiten(abr, self.v2)
        self.versenden(abr, self.v2)                                                    # Versandtag = D: D + 30 = max(D + 30, Versand + 30)
        self.assertEqual(self.ss(abr, self.v2).faellig_am, date(2028, 2, 14))

    def test_kopf_versendet_erst_wenn_alle_auch_ergebnis_null(self):
        abr = self.mit_pdf(v2_alt='1666.00')                                            # V2: Ergebnis 0 (ausgeglichen)
        self.assertEqual(self.mieter(abr, self.v2).ergebnis_brutto, D('0.00'))
        self.mail_mieter(self.v1.mieter, 'eins@example.org')
        self.mail_mieter(self.v2.mieter, 'zwei@example.org')
        self.assertEqual(self.vorbereiten(abr).status_code, 200)                        # ohne ids: alle
        self.assertEqual(self.schreiben_von(abr, self.v2).get().status, 'zur_pruefung')
        self.versenden(abr, self.v1)
        abr.refresh_from_db()
        self.assertEqual((abr.status, abr.versendet_am), ('verbucht', None))
        self.assertIsNone(self.mieter(abr, self.v2).sollstellung_id)                   # Ergebnis 0: keine Sollstellung, das Schreiben geht trotzdem raus
        self.versenden(abr, self.v2)
        abr.refresh_from_db()
        self.assertEqual((abr.status, abr.versendet_von_id), ('versendet', self.user.pk))
        self.assertIsNotNone(abr.versendet_am)
        s2 = self.schreiben_von(abr, self.v2).get()
        self.assertIn('Die Abrechnung ist ausgeglichen', text_von(pdf_von(s2.dokument)))
        self.assertEqual(self.mail.call_count, 2)

    def test_ohne_ids_versenden_alle_vorbereiteten(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v1.mieter, 'eins@example.org')
        self.mail_mieter(self.v2.mieter, 'zwei@example.org')
        self.assertEqual(self.vorbereiten(abr).status_code, 200)
        self.assertEqual(self.versenden(abr).status_code, 202)
        abr.refresh_from_db()
        self.assertEqual(abr.status, 'versendet')
        self.assertEqual(sorted(c.kwargs['adresse'] for c in self.mail.call_args_list), ['eins@example.org', 'zwei@example.org'])

    def test_mailversand_am_objekt_aus_versand_fehlgeschlagen_dann_als_brief(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v2.mieter)
        Objekt.objects.filter(pk=self.objekt.pk).update(mailversand_aktiv=False)
        self.vorbereiten(abr, self.v2)
        self.versenden(abr, self.v2)
        s = self.schreiben_von(abr, self.v2).get()
        self.assertEqual(s.status, 'versand_fehlgeschlagen')
        self.assertIn('mailversand_aktiv=False', s.fehler)
        self.assertEqual((self.mieter(abr, self.v2).versendet_am, self.mail.call_count), (None, 0))
        self.assertEqual(self.versenden(abr, self.v2, kanal='brief').status_code, 202)     # Brief direkt: freigegeben, wartet auf den Druckstapel
        s.refresh_from_db()
        self.assertEqual((s.status, s.kanal), ('freigegeben', 'brief'))
        self.assertIsNone(self.mieter(abr, self.v2).versendet_am)

    def test_vorlage_fehlt_ohne_freigegebene_version(self):
        abr = self.mit_pdf()
        VorlagenVersion.objects.filter(vorlage__code=bk_anbindung_service.VORLAGE_CODE).update(status='abgeloest')
        Vorlage.objects.filter(code=bk_anbindung_service.VORLAGE_CODE).update(aktive_version=None)
        r = self.vorbereiten(abr, self.v2)
        self.assertEqual(r.status_code, 400)
        self.assertIn('Vorlage fehlt', r.data['error'])
        self.assertEqual(Schreiben.objects.count(), 0)
        v = self.vorschau(abr)
        self.assertIn('vorlage_fehlt', self.codes(v['hindernisse']))
        self.assertFalse(v['versandbereit'])

    def test_pdf_fehlt_ist_hindernis(self):
        abr = self.verbuchte()                                                           # verbucht, aber noch ohne finales PDF
        r = self.vorbereiten(abr)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.codes(r.data['hindernisse']), {'pdf_fehlt'})
        self.assertEqual(Schreiben.objects.count(), 0)
        self.assertIn('pdf_fehlt', self.codes(self.vorschau(abr)['hindernisse']))

    def test_nicht_erzeugbar_rollt_alles_zurueck(self):
        abr = self.mit_pdf()
        Bankkonto.objects.filter(objekt=self.objekt).update(zahlungsverkehr=False)       # Fusszeile/Bankdaten fehlen -> Anschreiben nicht erzeugbar
        r = self.vorbereiten(abr)
        self.assertEqual(r.status_code, 400, r.data)
        self.assertEqual(Schreiben.objects.filter(status='zur_pruefung').count(), 0)
        self.assertEqual(Schreiben.objects.filter(bk_mieterabrechnung__isnull=False, status='zur_pruefung').count(), 0)

    def test_kanal_nur_brief_erlaubt(self):
        abr = self.mit_pdf()
        r = self.vorbereiten(abr, self.v2, kanal='email')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.vorbereiten(abr, self.v2, kanal='brief').status_code, 200)
        self.assertEqual(self.schreiben_von(abr, self.v2).get().kanal, 'brief')

    def test_versenden_ohne_vorbereitung_409(self):
        abr = self.mit_pdf()
        r = self.versenden(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'schreiben_fehlt'))

    def test_versand_nur_bei_kopfstatus_verbucht(self):
        abr = self.szenario()                                                            # geprueft
        for aktion in ('versand-vorbereiten', 'versenden'):
            r = self.client.post(self.url(abr, aktion), {}, format='json')
            self.assertEqual((r.status_code, r.data.get('code')), (409, 'status'), aktion)


def text_von_html(html: str) -> str:
    import html as html_modul
    return ' '.join(html_modul.unescape(re.sub(r'<[^>]+>', ' ', html)).split())


# ===========================================================================
# Test 12: Brief ueber den Druckstapel
# ===========================================================================

class Test12BriefTest(VersandBasis):

    def test_brief_bleibt_freigegeben_bis_zur_druckbestaetigung(self):
        abr = self.mit_pdf()
        self.vorbereiten(abr, self.v2)                                                   # Mieter ohne E-Mail-Zustimmung -> Brief
        s = self.schreiben_von(abr, self.v2).get()
        self.assertEqual(s.kanal, 'brief')
        r = self.versenden(abr, self.v2)
        self.assertEqual(r.status_code, 202, r.data)
        s.refresh_from_db()
        self.assertEqual(s.status, 'freigegeben')
        self.assertIsNotNone(s.dokument_id)
        ma = self.mieter(abr, self.v2)
        self.assertEqual((ma.versandweg, ma.versendet_am), ('', None))                   # Mieterabrechnung unveraendert
        self.assertEqual(self.mail.call_count, 0)
        self.assertEqual(self.ss(abr, self.v2).faellig_am, date(2028, 2, 14))
        stapel = druckstapel_service.erzeuge(self.user)
        self.assertEqual(list(stapel.schreiben.all()), [s])
        schreiben_service.bestaetige_druckstapel(stapel, self.user)
        s.refresh_from_db()
        self.assertEqual(s.status, 'versendet')
        ma = self.mieter(abr, self.v2)
        self.assertEqual(ma.versandweg, 'brief')
        self.assertIsNotNone(ma.versendet_am)
        self.assertEqual(self.ss(abr, self.v2).faellig_am, date(2028, 2, 18))            # Versandtag + 4 Tage Puffer + 30

    def test_kanal_brief_erzwingt_brief_trotz_email_zustimmung(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v2.mieter)
        self.vorbereiten(abr, self.v2, kanal='brief')
        self.versenden(abr, self.v2, kanal='brief')
        s = self.schreiben_von(abr, self.v2).get()
        self.assertEqual((s.status, s.kanal), ('freigegeben', 'brief'))
        self.assertEqual(self.mail.call_count, 0)

    def test_kopf_versendet_nach_letzter_druckbestaetigung(self):
        abr = self.mit_pdf()
        self.vorbereiten(abr)
        self.versenden(abr)
        stapel = druckstapel_service.erzeuge(self.user)
        self.assertEqual(stapel.schreiben.count(), 2)
        schreiben_service.bestaetige_druckstapel(stapel, self.user)
        abr.refresh_from_db()
        self.assertEqual(abr.status, 'versendet')
        self.assertEqual(MietBKMieterabrechnung.objects.filter(abrechnung=abr, versendet_am__isnull=True).count(), 0)


# ===========================================================================
# Test 13: Faelligkeit (Verschieben nur nach hinten, nur bei offener Sollstellung)
# ===========================================================================

class Test13FaelligkeitTest(VersandBasis):

    def setUp(self):
        super().setUp()
        self.abr = self.mit_pdf()
        self.ma = self.mieter(self.abr, self.v2)
        self.ma = MietBKMieterabrechnung.objects.select_related('abrechnung__objekt').get(pk=self.ma.pk)

    def faellig(self):
        return MietSollstellung.objects.get(pk=self.ma.sollstellung_id).faellig_am

    def test_nie_vorverlegt(self):
        MietSollstellung.objects.filter(pk=self.ma.sollstellung_id).update(faellig_am=date(2028, 5, 1))
        self.assertFalse(versand._verschiebe_faelligkeit(self.ma, date(2028, 2, 1)))
        self.assertEqual(self.faellig(), date(2028, 5, 1))

    def test_gleiches_datum_keine_aenderung(self):
        self.assertFalse(versand._verschiebe_faelligkeit(self.ma, D1))
        self.assertEqual(self.faellig(), date(2028, 2, 14))

    def test_spaeterer_bezug_schiebt_und_erneut(self):
        self.assertTrue(versand._verschiebe_faelligkeit(self.ma, D1 + timedelta(days=10)))     # 25.01. + 30 Tage
        self.assertEqual(self.faellig(), date(2028, 2, 24))
        self.assertTrue(versand._verschiebe_faelligkeit(self.ma, D1 + timedelta(days=40)))     # Zugang spaeter: schiebt erneut (24.02. + 30 Tage, 2028 ist Schaltjahr)
        self.assertEqual(self.faellig(), date(2028, 3, 25))

    def test_bezahlt_unveraendert(self):
        QuerySet(MietSollstellung).filter(pk=self.ma.sollstellung_id).update(ist_betrag=D('180.00'))
        self.assertFalse(versand._verschiebe_faelligkeit(self.ma, D1 + timedelta(days=20)))
        self.assertEqual(self.faellig(), date(2028, 2, 14))

    def test_storniert_unveraendert(self):
        from django.utils import timezone
        QuerySet(MietSollstellung).filter(pk=self.ma.sollstellung_id).update(storniert_am=timezone.now())
        self.assertFalse(versand._verschiebe_faelligkeit(self.ma, D1 + timedelta(days=20)))
        self.assertEqual(self.faellig(), date(2028, 2, 14))

    def test_ohne_sollstellung_nichts(self):
        ma = MietBKMieterabrechnung.objects.select_related('abrechnung__objekt').get(pk=self.ma.pk)
        ma.sollstellung_id = None                                                        # (im Speicher: Ergebnis 0 / Erstattung hat keine Sollstellung)
        self.assertFalse(versand._verschiebe_faelligkeit(ma, D1 + timedelta(days=20)))
        self.assertEqual(self.faellig(), date(2028, 2, 14))

    def test_mahnung_oder_verzug_verhindert_das_verschieben(self):
        with mock.patch.object(verbuchung, '_hat_aktive_mahnung', return_value=True):
            self.assertFalse(versand._verschiebe_faelligkeit(self.ma, D1 + timedelta(days=20)))
        self.assertEqual(self.faellig(), date(2028, 2, 14))

    def test_vorversion_bleibt_unberuehrt(self):
        """Korrektur: die Sollstellung der Vorversion behaelt ihre Faelligkeit, nur die der versendeten Version wird verschoben."""
        self.heute.return_value = D2
        self.mail_mieter(self.v2.mieter)
        v2 = self.verbuchte_v2(self.abr, '1500.00', '285.00', datum=D2)
        self.assertEqual(self.erzeuge(v2).status_code, 200)
        self.vorbereiten(v2, self.v2)
        self.heute.return_value = D2 + timedelta(days=10)
        self.versenden(v2, self.v2)
        alt = MietSollstellung.objects.get(pk=self.ma.sollstellung_id)
        neu = self.ss(v2, self.v2)
        self.assertNotEqual(alt.pk, neu.pk)
        self.assertEqual(alt.faellig_am, date(2028, 2, 14))
        self.assertEqual(neu.faellig_am, D2 + timedelta(days=10 + 30))


# ===========================================================================
# Test 16: Storno / Ersetzen
# ===========================================================================

class Test16StornoTest(VersandBasis):

    def storniere(self, abr, grund='Storno wegen Testfall'):
        with self.captureOnCommitCallbacks(execute=True):
            return verbuchung.storniere_abrechnung(abr.pk, self.user, grund)

    def test_storno_verwirft_offene_schreiben_nach_dem_commit(self):
        abr = self.mit_pdf()
        self.vorbereiten(abr)
        self.assertEqual(Schreiben.objects.filter(status='zur_pruefung').count(), 2)
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            verbuchung.storniere_abrechnung(abr.pk, self.user, 'Storno wegen Testfall')
        self.assertEqual(Schreiben.objects.filter(status='zur_pruefung').count(), 2)      # in der Transaktion wird NICHTS verworfen
        for callback in callbacks:
            callback()
        self.assertEqual(Schreiben.objects.filter(status='verworfen').count(), 2)
        self.assertEqual(FrontofficeAufgabe.objects.count(), 0)

    def test_storno_versendetes_schreiben_wird_aufgabe(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v2.mieter)
        self.vorbereiten(abr, self.v2)
        self.versenden(abr, self.v2)
        self.storniere(abr)
        s = self.schreiben_von(abr, self.v2).get()
        self.assertEqual(s.status, 'versendet')                                           # bleibt (revisionssicher)
        aufgabe = FrontofficeAufgabe.objects.get()
        self.assertEqual(aufgabe.aufgabe_typ, 'schreiben_zur_pruefung')
        self.assertIn('Korrekturschreiben erforderlich', aufgabe.beschreibung)
        self.assertIn(s.nummer, aufgabe.beschreibung)
        self.assertIn('storniert', aufgabe.beschreibung)

    def test_versenden_zu_stornierter_abrechnung_kein_mailversand(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v2.mieter)
        self.vorbereiten(abr, self.v2)
        s = self.schreiben_von(abr, self.v2).get()
        schreiben_service.freigeben(s, self.user)
        self.storniere(abr)
        s.refresh_from_db()
        self.assertEqual(s.status, 'freigegeben')                                         # freigegeben: kann nicht verworfen werden -> Aufgabe
        self.assertEqual(FrontofficeAufgabe.objects.count(), 1)
        with self.assertRaises(ValidationError) as ctx:
            schreiben_service.versenden(s, self.user)
        self.assertIn('wird nicht versendet', ctx.exception.messages[0])
        self.assertEqual(self.mail.call_count, 0)
        s.refresh_from_db()
        self.assertEqual(s.status, 'freigegeben')
        r = self.client.post(self.url(abr, 'versenden'), {}, format='json')
        self.assertEqual((r.status_code, r.data['code']), (409, 'status'))

    def test_vermerke_versand_bei_stornierter_abrechnung_nur_aufgabe(self):
        """Der Brief wird erst nach dem Storno bestaetigt (Druckstapel): nichts an der Abrechnung aendern, nur die Aufgabe."""
        abr = self.mit_pdf()
        self.vorbereiten(abr, self.v2)
        self.versenden(abr, self.v2)
        stapel = druckstapel_service.erzeuge(self.user)
        self.storniere(abr)
        schreiben_service.bestaetige_druckstapel(stapel, self.user)
        ma = self.mieter(abr, self.v2)
        self.assertEqual((ma.versandweg, ma.versendet_am), ('', None))
        self.assertEqual(FrontofficeAufgabe.objects.filter(aufgabe_typ='schreiben_zur_pruefung').count(), 1)
        abr.refresh_from_db()
        self.assertEqual(abr.status, 'storniert')

    def test_v2_verbuchen_verwirft_offene_v1_schreiben(self):
        v1 = self.mit_pdf()
        self.vorbereiten(v1)
        offen = list(Schreiben.objects.filter(status='zur_pruefung'))
        self.assertEqual(len(offen), 2)
        self.heute.return_value = D2
        with self.captureOnCommitCallbacks(execute=True):
            v2 = self.verbuchte_v2(v1, '1500.00', '285.00', datum=D2)
        v1.refresh_from_db()
        self.assertEqual((v1.status, v2.status), ('ersetzt', 'verbucht'))
        self.assertEqual(Schreiben.objects.filter(pk__in=[s.pk for s in offen], status='verworfen').count(), 2)
        self.assertEqual(Schreiben.objects.filter(status='zur_pruefung').count(), 0)

    def test_v2_verbuchen_versendetes_v1_schreiben_wird_aufgabe_nicht_doppelt_beim_storno(self):
        v1 = self.mit_pdf()
        self.mail_mieter(self.v2.mieter)
        self.vorbereiten(v1, self.v2)
        self.versenden(v1, self.v2)
        self.heute.return_value = D2
        with self.captureOnCommitCallbacks(execute=True):
            v2 = self.verbuchte_v2(v1, '1500.00', '285.00', datum=D2)
        aufgabe = FrontofficeAufgabe.objects.get()
        self.assertIn('ersetzt', aufgabe.beschreibung)
        self.storniere(v2)
        self.assertEqual(FrontofficeAufgabe.objects.count(), 1)                           # je Schreiben nur eine Aufgabe (V1-Schreiben), V2 hat keines


# ===========================================================================
# Test 17: Eindeutigkeit / Zweitversand
# ===========================================================================

class Test17EindeutigkeitTest(VersandBasis):

    def test_zweites_vorbereiten_solange_erstes_offen_409(self):
        abr = self.mit_pdf()
        self.vorbereiten(abr, self.v2)
        r = self.vorbereiten(abr, self.v2)
        self.assertEqual((r.status_code, r.data['code']), (409, 'schreiben_offen'))
        self.assertEqual(self.schreiben_von(abr, self.v2).count(), 1)
        r = self.vorbereiten(abr, self.v1, self.v2)                                       # auch gemeinsam mit einem freien Mieter: nichts wird angelegt
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.schreiben_von(abr, self.v1).count(), 0)

    def test_ohne_ids_ueberspringt_offene_und_meldet_wenn_nichts_uebrig(self):
        abr = self.mit_pdf()
        self.vorbereiten(abr, self.v2)
        self.assertEqual(self.vorbereiten(abr).status_code, 200)                          # nur der noch freie Mieter V1
        self.assertEqual(self.schreiben_von(abr, self.v1).count(), 1)
        r = self.vorbereiten(abr)
        self.assertEqual(r.status_code, 400)

    def test_datenbank_erlaubt_nur_ein_offenes_schreiben(self):
        abr = self.mit_pdf()
        ma = self.mieter(abr, self.v2)
        version = Vorlage.objects.get(code='bk_abrechnung_mieter').aktive_version
        schreiben_service.erstelle_aus_version(version, self.v2.mieter, objekt=self.objekt, bk_mieterabrechnung=ma, user=self.user)
        with self.assertRaises(IntegrityError), transaction.atomic():
            schreiben_service.erstelle_aus_version(version, self.v2.mieter, objekt=self.objekt, bk_mieterabrechnung=ma, user=self.user)

    def test_check_bk_allein(self):
        """``korr_schreiben_bk_allein``: ein BK-Schreiben ist nie zugleich Teil eines Serienlaufs (oder einer Mahnung/eines Eigentuemerwechsels)."""
        from apps.korrespondenz.models import Serienlauf
        abr = self.mit_pdf()
        ma = self.mieter(abr, self.v2)
        version = Vorlage.objects.get(code='bk_abrechnung_mieter').aktive_version
        lauf = Serienlauf.objects.create(vorlage_version=version, objekt=self.objekt, erstellt_von=self.user)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Schreiben.objects.create(nummer='KS-X-000001', vorlage_version=version, empfaenger=self.v2.mieter, bk_mieterabrechnung=ma, serienlauf=lauf)
        Schreiben.objects.create(nummer='KS-X-000002', vorlage_version=version, empfaenger=self.v2.mieter, serienlauf=lauf)          # ohne BK-Bezug erlaubt

    def test_zweitversand_nach_versendet_erlaubt_versendet_am_bleibt(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v2.mieter)
        self.vorbereiten(abr, self.v2)
        self.versenden(abr, self.v2)
        erst = self.mieter(abr, self.v2).versendet_am
        self.assertIsNotNone(erst)
        self.heute.return_value = D2 + timedelta(days=20)
        r = self.vorbereiten(abr, self.v2)                                                # altes Schreiben ist versendet -> neues erlaubt
        self.assertEqual(r.status_code, 200, r.data)
        self.versenden(abr, self.v2)
        self.assertEqual(self.schreiben_von(abr, self.v2).count(), 2)
        self.assertEqual(list(self.schreiben_von(abr, self.v2).values_list('status', flat=True)), ['versendet', 'versendet'])
        self.assertEqual(self.mail.call_count, 2)
        self.assertEqual(self.mieter(abr, self.v2).versendet_am, erst)                    # Erstversand bleibt
        self.assertEqual(self.ss(abr, self.v2).faellig_am, date(2028, 2, 14))             # Zweitversand verschiebt nichts

    def test_nach_verwerfen_neues_schreiben(self):
        abr = self.mit_pdf()
        self.vorbereiten(abr, self.v2)
        schreiben_service.verwerfen(self.schreiben_von(abr, self.v2).get(), self.user)
        self.assertEqual(self.vorbereiten(abr, self.v2).status_code, 200)


# ===========================================================================
# Test 18: Empfaenger
# ===========================================================================

class Test18EmpfaengerTest(VersandBasis):

    def schreiben_text(self, abr, vertrag):
        self.vorbereiten(abr, vertrag)
        s = self.schreiben_von(abr, vertrag).get()
        schreiben_service.freigeben(s, self.user)
        s.refresh_from_db()
        return s, text_von(pdf_von(s.dokument))

    def test_eheleute_beide_namen(self):
        self.pflege_mieter(self.v2.mieter, anrede='Eheleute', vorname='Max', nachname='Mustermann', vorname2='Erika')
        abr = self.mit_pdf()
        s, text = self.schreiben_text(abr, self.v2)
        self.assertIn('Max', text)
        self.assertIn('Erika', text)
        self.assertIn('Mustermann', text)
        self.assertEqual(s.empfaenger_id, self.v2.mieter_id)

    def test_zustellungsbevollmaechtigter_traegt_anschrift_empfaenger_bleibt_mieter(self):
        zb = Person.objects.create(person_typ='500', anrede='Herr', vorname='Bernd', nachname='Bevollmaechtigt', strasse='Vollmachtweg', hausnummer='9', plz='65934', ort='Frankfurt')
        mieter = self.v2.mieter
        mieter.zustellungsbevollmaechtigter = zb
        mieter.save()
        abr = self.mit_pdf()
        s, text = self.schreiben_text(abr, self.v2)
        self.assertIn('Bevollmaechtigt', text)
        self.assertIn('Vollmachtweg', text)
        self.assertEqual(s.empfaenger_id, mieter.pk)

    def test_ehemaliger_mieter_hinweis_in_der_vorschau(self):
        Mietvertrag.objects.filter(pk=self.v2.pk).update(ende=date(2027, 12, 31), status='beendet')
        abr = self.mit_pdf()
        v = self.vorschau(abr)
        self.assertIn('anschrift_pruefen_ehemaliger_mieter', self.codes(self.zeile(v, self.v2)['warnungen']))
        self.assertNotIn('anschrift_pruefen_ehemaliger_mieter', self.codes(self.zeile(v, self.v1)['warnungen']))

    def test_kanal_email_nur_mit_zustimmung(self):
        abr = self.mit_pdf()
        v = self.vorschau(abr)
        self.assertEqual(self.zeile(v, self.v2)['kanal'], 'brief')
        self.assertIn('Versand als Brief', self.zeile(v, self.v2)['kanal_hinweis'])
        self.mail_mieter(self.v2.mieter)
        self.assertEqual(self.zeile(self.vorschau(abr), self.v2)['kanal'], 'email')
        self.assertEqual(self.zeile(self.vorschau(abr, kanal='brief'), self.v2)['kanal'], 'brief')


# ===========================================================================
# Versandvorschau (lesend)
# ===========================================================================

class VersandvorschauTest(VersandBasis):

    def test_vorschau_in_jedem_status_ohne_schalter(self):
        abr = self.szenario()                                                              # geprueft
        v = self.vorschau(abr)
        self.assertIn('status_nicht_versandfaehig', self.codes(v['hindernisse']))
        self.assertEqual({m['zustand'] for m in v['mieter']}, {'blockiert'})
        self.assertFalse(v['versandbereit'])
        self.verbuche(abr)
        self.assertEqual(self.erzeuge(abr).status_code, 200)
        self.assertTrue(self.vorschau(abr)['versandbereit'])
        with override_settings(MIET_BK_ABRECHNUNG_AKTIV=False), mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            v = self.vorschau(abr)
        self.assertFalse(v['schalter']['frei'])
        self.assertFalse(v['versandbereit'])

    def test_zustaende_bereit_vorbereitet_versendet(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v2.mieter)
        v = self.vorschau(abr)
        self.assertEqual([m['zustand'] for m in v['mieter']], ['bereit', 'bereit'])
        self.assertTrue(v['versandbereit'])
        self.assertEqual(v['versandstand'], {'gesamt': 2, 'mit_pdf': 2, 'versendet': 0, 'zugegangen': 0})
        self.vorbereiten(abr, self.v2)
        z = self.zeile(self.vorschau(abr), self.v2)
        self.assertEqual((z['zustand'], z['schreiben']['status']), ('vorbereitet', 'zur_pruefung'))
        self.versenden(abr, self.v2)
        z = self.zeile(self.vorschau(abr), self.v2)
        self.assertEqual((z['zustand'], z['versandweg'], z['schreiben']['status']), ('versendet', 'email', 'versendet'))

    def test_warnung_zugang_vor_frist_unsicher_nur_brief_wohnraum_nachzahlung(self):
        abr = self.mit_pdf()
        self.assertNotIn('zugang_vor_frist_unsicher', self.codes(self.zeile(self.vorschau(abr), self.v2)['warnungen']))      # frist_bis 31.12.2028, heute 15.01.2028
        self.heute.return_value = date(2028, 12, 30)                                       # + 4 Tage > frist_bis
        v = self.vorschau(abr)
        self.assertIn('zugang_vor_frist_unsicher', self.codes(self.zeile(v, self.v2)['warnungen']))          # Wohnraum, Brief, Nachzahlung
        self.assertNotIn('zugang_vor_frist_unsicher', self.codes(self.zeile(v, self.v1)['warnungen']))       # Gewerbe: keine Frist
        self.mail_mieter(self.v2.mieter)
        self.assertNotIn('zugang_vor_frist_unsicher', self.codes(self.zeile(self.vorschau(abr), self.v2)['warnungen']))      # E-Mail: kein Puffer

    def test_warnung_mailversand_inaktiv(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v2.mieter)
        Objekt.objects.filter(pk=self.objekt.pk).update(mailversand_aktiv=False)
        self.assertIn('mailversand_inaktiv', self.codes(self.zeile(self.vorschau(abr), self.v2)['warnungen']))

    def test_kanal_email_in_vorschau_abgelehnt(self):
        abr = self.mit_pdf()
        r = self.client.get(self.url(abr, 'versandvorschau'), {'kanal': 'email'})
        self.assertEqual(r.status_code, 400)


# ===========================================================================
# Schalter und harte Code-Sperre
# ===========================================================================

class SchalterTest(VersandBasis):

    def test_schalter_aus_409_schreibend_nichts_erzeugt(self):
        abr = self.mit_pdf()
        with override_settings(MIET_BK_ABRECHNUNG_AKTIV=False):
            for aktion in ('versand-vorbereiten', 'versenden'):
                r = self.client.post(self.url(abr, aktion), {}, format='json')
                self.assertEqual((r.status_code, r.data['code']), (409, 'schalter_aus'), aktion)
            self.assertEqual(self.client.get(self.url(abr, 'versandvorschau')).status_code, 200)
        self.assertEqual(Schreiben.objects.count(), 0)

    def test_code_sperre_409_auch_mit_schalter_ein(self):
        abr = self.mit_pdf()
        with mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            for aktion in ('versand-vorbereiten', 'versenden'):
                r = self.client.post(self.url(abr, aktion), {}, format='json')
                self.assertEqual((r.status_code, r.data['code']), (409, 'schalter_aus'), aktion)
        self.assertEqual(Schreiben.objects.count(), 0)

    def test_versenden_im_schreiben_pfad_respektiert_die_sperre(self):
        """Auch ein direkter ``schreiben_service.versenden`` (z. B. Celery-Task) sendet nichts, wenn die Sperre inzwischen greift."""
        abr = self.mit_pdf()
        self.mail_mieter(self.v2.mieter)
        self.vorbereiten(abr, self.v2)
        s = self.schreiben_von(abr, self.v2).get()
        schreiben_service.freigeben(s, self.user)
        with mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False), self.assertRaises(ValidationError):
            schreiben_service.versenden(s, self.user)
        self.assertEqual(self.mail.call_count, 0)


class OhneFreigabeTest(VerbuchungsBasis):
    """Ohne den zentralen Patch der Code-Sperre (nur der Schalter ist EIN): die schreibenden Versand-Endpunkte liefern 409 ``schalter_aus``, die Vorschau 200."""

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=True)
    def test_ohne_patch_409_schalter_aus(self):
        abr = self.version1()
        self.assertFalse(verbuchung._FOLGESTELLEN_6C4_FERTIG)
        for aktion in ('versand-vorbereiten', 'versenden'):
            r = self.client.post(f'{API}/abrechnungen/{abr.pk}/{aktion}/', {}, format='json')
            self.assertEqual((r.status_code, r.data['code']), (409, 'schalter_aus'), aktion)
        r = self.client.get(f'{API}/abrechnungen/{abr.pk}/versandvorschau/')
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.data['schalter']['frei'])
        self.assertEqual(Schreiben.objects.count(), 0)


# ===========================================================================
# Set-once der Versandfelder (Guard der Mieterabrechnung)
# ===========================================================================

class SetOnceTest(VersandBasis):

    def test_dokument_versandweg_versendet_am_nur_von_leer_auf_wert(self):
        abr = self.mit_pdf()
        ma = self.mieter(abr, self.v2)
        anderes = Dokument.objects.exclude(pk=ma.dokument_id).first() or Dokument.objects.create(
            datei=ma.dokument.datei, dateiname='x.pdf', titel='x', kategorie='x', dokument_typ='sonstiges', hochgeladen_von=self.user)
        ma.dokument = anderes
        with self.assertRaises(service.BKAbrechnungKonflikt):
            ma.save(update_fields=['dokument'])
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKMieterabrechnung.objects.filter(pk=ma.pk).update(dokument=anderes)
        # leer -> Wert ist erlaubt, Wert -> anderer Wert nicht
        from django.utils import timezone
        frisch = MietBKMieterabrechnung.objects.get(pk=ma.pk)
        frisch.versandweg, frisch.versendet_am = 'email', timezone.now()
        frisch.save(update_fields=['versandweg', 'versendet_am'])
        frisch = MietBKMieterabrechnung.objects.get(pk=ma.pk)
        frisch.versandweg = 'brief'
        with self.assertRaises(service.BKAbrechnungKonflikt):
            frisch.save(update_fields=['versandweg'])
        frisch = MietBKMieterabrechnung.objects.get(pk=ma.pk)
        frisch.versendet_am = timezone.now() + timedelta(days=1)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            frisch.save(update_fields=['versendet_am'])
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKMieterabrechnung.objects.filter(pk=ma.pk).update(versendet_am=None)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKMieterabrechnung.objects.filter(pk=ma.pk).update(versandweg='')
        # zugang_* bleibt (6c-1-Whitelist, 6d-3 um Art/Nachweis/Erfasser erweitert) aenderbar; Datum und Art nur zusammen (DB-Check)
        MietBKMieterabrechnung.objects.filter(pk=ma.pk).update(zugang_am=date(2028, 2, 1), zugang_art='bote')
        MietBKMieterabrechnung.objects.filter(pk=ma.pk).update(zugang_am=date(2028, 2, 2))
        self.assertEqual(MietBKMieterabrechnung.objects.get(pk=ma.pk).zugang_am, date(2028, 2, 2))

    def test_erzeuge_final_pdf_bleibt_idempotent(self):
        abr = self.mit_pdf()
        ma = self.mieter(abr, self.v2)
        self.assertEqual(ausgabe.erzeuge_final_pdf(ma, self.user).pk, ma.dokument_id)


# ===========================================================================
# Test 20: Registry / Kontext / Seed
# ===========================================================================

class Test20RegistryKontextTest(VersandBasis):

    def kontext(self, abr, vertrag):
        ma = self.mieter(abr, vertrag)
        return kontext_service.baue_kontext(
            'bk_abrechnung_mieter', person=vertrag.mieter, objekt=self.objekt, einheit=vertrag.einheit, bk_mieterabrechnung=ma, heute=D1)

    def test_anlass_und_gruppen(self):
        self.assertIn('bk_abrechnung_mieter', registry.ANLAESSE)
        self.assertEqual(set(registry.gruppen_fuer('bk_abrechnung_mieter')), {'empfaenger', 'objekt', 'einheit', 'schreiben', 'verwaltung', 'bank', 'bk', 'eingabe'})
        self.assertNotIn('ev', registry.gruppen_fuer('bk_abrechnung_mieter'))
        self.assertIn(('bk_abrechnung_mieter', 'Betriebskostenabrechnung Mieter'), Vorlage.ANLASS_CHOICES)

    def test_platzhalter_bk_ohne_steuerwerte(self):
        namen = {p['name'] for p in registry.PLATZHALTER if p['gruppe'] == 'bk'}
        self.assertEqual(namen, {f'bk.{n}' for n in (
            'zeitraum_von', 'zeitraum_bis', 'abrechnungsdatum', 'vertragsnummer', 'version', 'ist_korrektur', 'ist_nachzahlung', 'ist_guthaben', 'ist_ausgeglichen',
            'betrag', 'faellig_tage', 'vorher_abrechnungsdatum')})
        self.assertIsNone(re.search(r'(?i)ust|steuer|netto|brutto', ' '.join(namen)))

    def test_kontext_nur_dokumentierte_namen_und_werte(self):
        abr = self.mit_pdf()
        k = self.kontext(abr, self.v2)
        dokumentiert = registry.dokumentierte_namen('bk_abrechnung_mieter')
        gebaut = {f'{g}.{n}' for g, werte in k.items() for n in werte if g != 'eingabe'}
        self.assertEqual(gebaut - dokumentiert, set())
        bk = k['bk']
        self.assertEqual(
            (bk['zeitraum_von'], bk['zeitraum_bis'], bk['abrechnungsdatum'], bk['vertragsnummer'], bk['version'], bk['ist_korrektur']),
            (date(2027, 1, 1), date(2027, 12, 31), D1, self.v2.vertragsnummer, 1, False))
        self.assertEqual((bk['ist_nachzahlung'], bk['ist_guthaben'], bk['ist_ausgeglichen'], bk['betrag'], bk['faellig_tage']), (True, False, False, D('180.00'), 30))
        self.assertNotIn('vorher_abrechnungsdatum', bk)                                    # nur bei Korrektur
        self.assertEqual(k['bank']['iban'], IBAN)
        self.assertIn('unser_zeichen', k['schreiben'])                                    # Personenkonto des Mieters
        self.assertTrue(k['schreiben']['unser_zeichen'].endswith(self.mieter(abr, self.v2).personenkonto.kontonummer))

    def test_kontext_korrektur_nimmt_die_differenz(self):
        v1 = self.mit_pdf()
        self.heute.return_value = D2
        v2 = self.verbuchte_v2(v1, '1500.00', '285.00', datum=D2)
        bk = self.kontext(v2, self.v2)['bk']
        self.assertEqual((bk['version'], bk['ist_korrektur'], bk['betrag'], bk['vorher_abrechnungsdatum']), (2, True, D('119.00'), D1))
        self.assertEqual(bk['abrechnungsdatum'], D2)

    def test_erstattung_und_ausgeglichen(self):
        abr = self.szenario('1050.00', '199.50', v2_alt='1319.50')
        self.verbuche(abr)
        bk = self.kontext(abr, self.v2)['bk']
        self.assertEqual((bk['ist_guthaben'], bk['ist_nachzahlung'], bk['betrag']), (True, False, D('70.00')))

    def test_seed_idempotent_und_entwurf(self):
        erg = seed_service.seede_bk_vorlagen()
        self.assertEqual((erg.vorlagen_angelegt, erg.vorlagen_vorhanden), ([], ['bk_abrechnung_mieter']))        # das Setup hat schon angelegt
        self.assertEqual(Vorlage.objects.filter(code='bk_abrechnung_mieter').count(), 1)
        vorlage = Vorlage.objects.get(code='bk_abrechnung_mieter')
        self.assertEqual((vorlage.anlass, vorlage.kanal_standard, vorlage.einzeln_bearbeitbar), ('bk_abrechnung_mieter', 'email', True))

    def test_seed_vorlage_entwurf_ohne_freigabe_und_struktur(self):
        from apps.korrespondenz.services import seed_daten
        daten = seed_daten.BK_ABRECHNUNG_MIETER
        self.assertEqual(seed_service.pruefe_vorlagen_daten(daten), [])
        from apps.korrespondenz.services import render_service
        version = VorlagenVersion(betreff=daten['betreff'], inhalt=daten['inhalt'], eingabefelder=[], pflicht_platzhalter=daten['pflicht_platzhalter'])
        unbekannt = render_service.verwendete_platzhalter(version) - registry.dokumentierte_namen('bk_abrechnung_mieter')
        self.assertEqual(unbekannt, set())

    def test_seed_kommando_option(self):
        from io import StringIO

        from django.core.management import call_command
        aus = StringIO()
        call_command('seed_korrespondenz', '--bk-vorlagen', '--user', self.freigeber.username, stdout=aus)
        self.assertIn('Vorlage bk_abrechnung_mieter: vorhanden, unverändert.', aus.getvalue())

    def test_steuerfreies_schreiben_pdf_ohne_steuerbegriff_mit_betrag(self):
        abr = self.mit_pdf()
        self.vorbereiten(abr, self.v2)
        s = self.schreiben_von(abr, self.v2).get()
        schreiben_service.freigeben(s, self.user)
        s.refresh_from_db()
        text = roher_text(pdf_von(s.dokument))
        self.assertIn('180,00', text)
        self.assertIsNone(STEUER_MIT_BETRAG.search(text), STEUER_MIT_BETRAG.search(text) and text[STEUER_MIT_BETRAG.search(text).start():][:80])
        self.assertNotRegex(text.lower(), r'gutschrift')

    def test_steuerpflichtiges_schreiben_weist_im_anschreiben_keine_steuer_aus(self):
        abr = self.mit_pdf()
        self.vorbereiten(abr, self.v1)
        s = self.schreiben_von(abr, self.v1).get()
        self.assertNotRegex(text_von_html(s.html_gerendert), r'(?i)umsatzsteuer|\bust\b|mwst|mehrwertsteuer|(?<!\d)38,00')
        self.assertIn('238,00 €', text_von_html(s.html_gerendert))

    def test_anlagen_ohne_dokument_render_fehler(self):
        from apps.korrespondenz.services.render_service import RenderFehler
        abr = self.mit_pdf()
        self.vorbereiten(abr, self.v2)
        s = self.schreiben_von(abr, self.v2).get()
        with mock.patch.object(bk_anbindung_service, '_lade', return_value=MietBKMieterabrechnung(dokument=None)):
            with self.assertRaises(RenderFehler):
                bk_anbindung_service.anlagen_fuer(s)


# ===========================================================================
# Test 21: Threads - Versand gegen Storno
# ===========================================================================

class VersandRaceBasis(VerbuchenRaceBasis):
    """Race-Basis fuer Versand-Tests: verbuchte Abrechnung mit finalen PDFs, freigegebenes Anschreiben fuer V1 (E-Mail), Mailversand gemockt (``self.mail``)."""

    def setUp(self):
        super().setUp()
        medien = tempfile.mkdtemp()
        einstellung = override_settings(MEDIA_ROOT=medien)
        einstellung.enable()
        self.addCleanup(shutil.rmtree, medien, True)
        self.addCleanup(einstellung.disable)
        from django.contrib.auth import get_user_model
        Bankkonto.objects.create(objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Giro', iban=IBAN, bic='BELADEBEXXX', kontoinhaber='Race GmbH', zahlungsverkehr=True)
        Objekt.objects.filter(pk=self.objekt.pk).update(
            mailversand_aktiv=True, betreuer=get_user_model().objects.create_user('race-betreuer', password='x', first_name='Rita', last_name='Race'), **VERMIETER)
        fixtures_brief.demme_briefbogen(self.user)
        self.freigeber = get_user_model().objects.create_user('race-freigeber', password='x', is_superuser=True)
        for vertrag in (self.v1, self.v2, self.v3):
            Person.objects.filter(pk=vertrag.mieter_id).update(anrede='Herr', vorname='Max', strasse='Mieterweg', hausnummer='7', plz='60311', ort='Frankfurt am Main')
            p = Person.objects.get(pk=vertrag.mieter_id)
            p.briefanrede = ''
            p.save()
        seed_service.seede_bk_vorlagen()
        vorlage_service.freigeben(VorlagenVersion.objects.get(vorlage__code='bk_abrechnung_mieter'), self.freigeber)
        self.verbuche()
        ausgabe.erzeuge_final_pdfs(self.abr, self.user)
        p1 = Person.objects.get(pk=self.v1.mieter_id)
        from django.utils import timezone
        p1.emails, p1.zustellweg, p1.zustellweg_zustimmung_am = [{'adresse': 'race@example.org'}], 'email', timezone.now()
        p1.save()
        konfig = mock.patch.object(mail_versand_service, 'versand_konfiguriert', return_value=True)
        konfig.start()
        self.addCleanup(konfig.stop)
        sender = mock.patch.object(mail_versand_service, 'sende_schreiben')
        self.mail = sender.start()
        self.addCleanup(sender.stop)
        versand.bereite_versand_vor(self.abr, self.user, ids=[MietBKMieterabrechnung.objects.get(abrechnung=self.abr, mietvertrag=self.v1).pk])
        self.schreiben = Schreiben.objects.get(bk_mieterabrechnung__mietvertrag=self.v1)
        schreiben_service.freigeben(self.schreiben, self.user)


class Test21VersandGegenStornoTest(VersandRaceBasis):
    """Versenden (Schreiben -> Objekt/Abrechnung beim Vermerken) parallel zum Storno (Objekt -> ...): kein Deadlock, beide Wege enden konsistent."""

    def test_versenden_parallel_zum_storno_kein_deadlock(self):
        def versenden():
            schreiben_service.versenden(Schreiben.objects.get(pk=self.schreiben.pk), self.user)

        def storno():
            verbuchung.storniere_abrechnung(self.abr.pk, self.user, 'Storno wegen Paralleltest')

        status = self.parallel(versenden, storno)                                          # Haengt einer, wirft ``parallel`` 'Deadlock/Haenger'
        self.assertEqual(status[1], 'ok', status)                                          # der Storno gelingt in jeder Reihenfolge
        self.assertIn(status[0], ('ok',) + tuple(s for s in status if s.startswith('ValidationError')), status)
        self.assertEqual(verbuchung.MietBKAbrechnung.objects.get(pk=self.abr.pk).status, 'storniert')
        s = Schreiben.objects.get(pk=self.schreiben.pk)
        ma = MietBKMieterabrechnung.objects.get(abrechnung=self.abr, mietvertrag=self.v1)
        if self.mail.call_count:
            self.assertEqual(s.status, 'versendet')
        else:
            self.assertEqual(s.status, 'freigegeben')
            self.assertIsNone(ma.versendet_am)
        self.assertGreaterEqual(FrontofficeAufgabe.objects.filter(aufgabe_typ='schreiben_zur_pruefung').count(), 1)
