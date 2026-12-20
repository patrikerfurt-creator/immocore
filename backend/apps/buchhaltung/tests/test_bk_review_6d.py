"""Review-Befunde zu 6d-1/2/3 (BK-Abrechnung Mieter: Ausgabe, Versand, Zugang): B1 Druckstapel, W1 Race Storno/Mailversand, W2 Fehler im ``nach_versand``-Hook,
W4 Rechnungsnummer, W5 Mieter im PDF bei Zustellungsbevollmaechtigtem, W6 Korrektur mit Differenz 0, N1 Rueckwaerts-Guard korrespondenz 0010,
N2 Nachweis-Journal nur anhaengen, N6 einheitlicher Verwendungszweck.

Golden wie 6d-2: V1 = steuerpflichtiger Gewerbevertrag (Nachzahlung 238), V2 = steuerfreier Wohnvertrag (Nachzahlung 180), 'heute' = 15.01.2028. Die Basis patcht die
harte Code-Sperre ``_FOLGESTELLEN_6C4_FERTIG`` zentral.
"""
import importlib
import threading
import time
from datetime import date
from unittest import mock

from django.apps import apps as django_apps
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import F, Value
from django.db.models.functions import Concat

from apps.buchhaltung.models import FrontofficeAufgabe, MietBKAbrechnung, MietBKMieterabrechnung
from apps.buchhaltung.services import bk_abrechnung_service as abr_service
from apps.buchhaltung.services import bk_ausgabe_service as ausgabe
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services import bk_versand_service as versand
from apps.buchhaltung.tests.bk_korrektur_basis import D1, D2
from apps.buchhaltung.tests.test_bk_ausgabe import STEUERWORT, text_von
from apps.buchhaltung.tests.test_bk_verbuchung_migration import _migriere, _spalten, _MigrationsBasis
from apps.buchhaltung.tests.test_bk_versand import VersandBasis, VersandRaceBasis, pdf_von
from apps.korrespondenz.models import Druckstapel, Schreiben
from apps.korrespondenz.services import bk_anbindung_service, druckstapel_service, schreiben_service
from apps.personen.models import Person

MIG_KORR_10 = importlib.import_module('apps.korrespondenz.migrations.0010_bk_mieterabrechnung')
VOR_KORR_10 = [('korrespondenz', '0009_serienlauf_kanal_overrides')]
ANBINDUNG_LOGGER = 'apps.korrespondenz.services.bk_anbindung_service'


class ReviewBasis(VersandBasis):

    def storniere(self, abr, grund='Storno wegen Testfall'):
        with self.captureOnCommitCallbacks(execute=True):
            return verbuchung.storniere_abrechnung(abr.pk, self.user, grund)

    def brief_freigegeben(self, abr, vertrag=None):
        """Anschreiben vorbereitet und mit ``kanal='brief'`` versendet: bleibt ``freigegeben`` und wartet auf den Druckstapel."""
        vertrag = vertrag or self.v2
        self.assertEqual(self.vorbereiten(abr, vertrag).status_code, 200)
        self.assertEqual(self.versenden(abr, vertrag, kanal='brief').status_code, 202)
        s = self.schreiben_von(abr, vertrag).get()
        self.assertEqual((s.status, s.kanal), ('freigegeben', 'brief'))
        self.assertIn(s.pk, list(druckstapel_service.druckbereite_schreiben().values_list('pk', flat=True)))
        return s

    def pruefe_nicht_druckbar(self, s):
        self.assertNotIn(s.pk, list(druckstapel_service.druckbereite_schreiben().values_list('pk', flat=True)))
        with self.assertRaisesMessage(ValidationError, 'Keine druckbereiten Briefe'):
            druckstapel_service.erzeuge(self.user)
        with self.assertRaises(ValidationError) as ctx:
            druckstapel_service.erzeuge(self.user, schreiben_ids=[s.pk])
        self.assertIn('wird nicht versendet', ctx.exception.messages[0])
        self.assertEqual(Druckstapel.objects.count(), 0)
        s.refresh_from_db()
        self.assertIsNone(s.druckstapel_id)


# ===========================================================================
# B1: kein Druck/Versand eines Briefs zu einer stornierten/ersetzten Abrechnung
# ===========================================================================

class B1DruckstapelTest(ReviewBasis):

    def test_storno_nach_brief_versand_kein_druckstapel(self):
        abr = self.mit_pdf()
        s = self.brief_freigegeben(abr)
        self.storniere(abr)
        s.refresh_from_db()
        self.assertEqual(s.status, 'freigegeben')                                          # revisionssicher, kann nicht verworfen werden
        self.pruefe_nicht_druckbar(s)

    def test_ersetzen_nach_brief_versand_kein_druckstapel(self):
        v1 = self.mit_pdf()
        s = self.brief_freigegeben(v1)
        self.heute.return_value = D2
        with self.captureOnCommitCallbacks(execute=True):
            self.verbuchte_v2(v1, '1500.00', '285.00', datum=D2)
        v1.refresh_from_db()
        self.assertEqual(v1.status, 'ersetzt')
        self.pruefe_nicht_druckbar(s)

    def test_sammelauswahl_laesst_nur_den_bk_brief_aus_andere_briefe_bleiben(self):
        abr = self.mit_pdf()
        self.assertEqual(self.vorbereiten(abr).status_code, 200)
        self.assertEqual(self.versenden(abr, kanal='brief').status_code, 202)
        s1, s2 = self.schreiben_von(abr, self.v1).get(), self.schreiben_von(abr, self.v2).get()
        self.assertEqual({s1.status, s2.status}, {'freigegeben'})
        self.storniere(abr)                                                                 # der Storno gilt der ganzen Abrechnung: beide BK-Briefe sind nicht mehr druckbar
        Schreiben.objects.filter(pk=s2.pk).update(bk_mieterabrechnung=None)                 # kuenstlich: s2 wird zu einem Brief ohne BK-Bezug und bleibt druckbar
        stapel = druckstapel_service.erzeuge(self.user)
        self.assertEqual(list(stapel.schreiben.values_list('pk', flat=True)), [s2.pk])
        s1.refresh_from_db()
        self.assertIsNone(s1.druckstapel_id)

    def test_schalter_aus_oder_code_sperre_kein_druck(self):
        abr = self.mit_pdf()
        s = self.brief_freigegeben(abr)
        with mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            with self.assertRaisesMessage(ValidationError, 'Keine druckbereiten Briefe'):
                druckstapel_service.erzeuge(self.user)
            with self.assertRaises(ValidationError):
                druckstapel_service.erzeuge(self.user, schreiben_ids=[s.pk])
        self.assertEqual(Druckstapel.objects.count(), 0)
        stapel = druckstapel_service.erzeuge(self.user)                                    # wieder frei: der gesunde Fall geht weiter
        self.assertEqual(list(stapel.schreiben.all()), [s])

    def test_bestaetigung_nach_storno_bucht_den_bk_brief_nicht_als_versendet(self):
        abr = self.mit_pdf()
        s = self.brief_freigegeben(abr)
        stapel = druckstapel_service.erzeuge(self.user)
        self.assertEqual(list(stapel.schreiben.all()), [s])
        self.storniere(abr)
        schreiben_service.bestaetige_druckstapel(stapel, self.user)
        stapel.refresh_from_db()
        self.assertEqual(stapel.status, 'bestaetigt')
        s.refresh_from_db()
        self.assertEqual(s.status, 'freigegeben')                                          # NICHT versendet
        self.assertIsNone(s.versendet_am)
        ma = self.mieter(abr, self.v2)
        self.assertEqual((ma.versandweg, ma.versendet_am), ('', None))
        aufgaben = FrontofficeAufgabe.objects.filter(aufgabe_typ='schreiben_zur_pruefung')
        self.assertEqual(aufgaben.count(), 1)                                              # je Schreiben nur eine Aufgabe
        self.assertEqual(self.mail.call_count, 0)

    def test_bestaetigung_gesunder_fall_bleibt_versendet(self):
        abr = self.mit_pdf()
        s = self.brief_freigegeben(abr)
        stapel = druckstapel_service.erzeuge(self.user)
        schreiben_service.bestaetige_druckstapel(stapel, self.user)
        s.refresh_from_db()
        self.assertEqual(s.status, 'versendet')
        self.assertEqual(self.mieter(abr, self.v2).versandweg, 'brief')

    def test_liegengebliebenes_zur_pruefung_schreiben_laesst_sich_nicht_freigeben(self):
        abr = self.mit_pdf()
        self.assertEqual(self.vorbereiten(abr, self.v2).status_code, 200)
        s = self.schreiben_von(abr, self.v2).get()
        with self.captureOnCommitCallbacks(execute=False):                                 # on_commit (Verwerfen) laeuft NICHT: das Schreiben bleibt liegen
            verbuchung.storniere_abrechnung(abr.pk, self.user, 'Storno wegen Testfall')
        s.refresh_from_db()
        self.assertEqual(s.status, 'zur_pruefung')
        with self.assertRaises(ValidationError) as ctx:
            schreiben_service.freigeben(s, self.user)
        self.assertIn('wird nicht versendet', ctx.exception.messages[0])
        s.refresh_from_db()
        self.assertEqual((s.status, s.dokument_id), ('zur_pruefung', None))

    def test_aufgabentext_stimmt_fuer_briefe(self):
        abr = self.mit_pdf()
        self.brief_freigegeben(abr)
        self.storniere(abr)
        text = FrontofficeAufgabe.objects.get(aufgabe_typ='schreiben_zur_pruefung').beschreibung
        self.assertIn('Druckstapel', text)
        self.assertIn('E-Mail', text)
        self.assertNotIn('unterbunden', text)


# ===========================================================================
# W1: Storno wartet auf den laufenden Mailversand
# ===========================================================================

class W1StornoGegenMailversandTest(VersandRaceBasis):

    def test_storno_wartet_bis_der_mailversand_committet_ist(self):
        mail_laeuft, weiter = threading.Event(), threading.Event()
        status = {}

        def sende(**kwargs):
            mail_laeuft.set()
            weiter.wait(20)                                                                # die Mail ist "unterwegs", die Transaktion des Versands noch offen

        self.mail.side_effect = sende

        def versenden():
            try:
                schreiben_service.versenden(Schreiben.objects.get(pk=self.schreiben.pk), self.user)
                status['versand'] = 'ok'
            except Exception as exc:  # noqa: BLE001
                status['versand'] = f'{type(exc).__name__}: {exc}'
            finally:
                connection.close()

        def storno():
            try:
                mail_laeuft.wait(20)
                verbuchung.storniere_abrechnung(self.abr.pk, self.user, 'Storno wegen Paralleltest')
                status['storno'] = 'ok'
            except Exception as exc:  # noqa: BLE001
                status['storno'] = f'{type(exc).__name__}: {exc}'
            finally:
                status['storno_ende'] = time.monotonic()
                connection.close()

        t_versand, t_storno = threading.Thread(target=versenden), threading.Thread(target=storno)
        t_versand.start()
        t_storno.start()
        self.assertTrue(mail_laeuft.wait(20))
        time.sleep(1.5)
        self.assertNotIn('storno', status, 'Der Storno darf nicht durchlaufen, solange der Mailversand die Abrechnung gesperrt haelt.')
        freigabe = time.monotonic()
        weiter.set()
        t_versand.join(60)
        t_storno.join(60)
        self.assertFalse(t_versand.is_alive() or t_storno.is_alive(), 'Deadlock/Haenger')
        self.assertEqual((status['versand'], status['storno']), ('ok', 'ok'))
        self.assertGreaterEqual(status['storno_ende'], freigabe)
        s = Schreiben.objects.get(pk=self.schreiben.pk)
        ma = MietBKMieterabrechnung.objects.get(abrechnung=self.abr, mietvertrag=self.v1)
        self.assertEqual(s.status, 'versendet')
        self.assertIsNotNone(ma.versendet_am)                                              # der Versand ist VOR dem Storno vermerkt
        self.assertEqual(MietBKAbrechnung.objects.get(pk=self.abr.pk).status, 'storniert')
        self.assertEqual(self.mail.call_count, 1)
        self.assertEqual(FrontofficeAufgabe.objects.filter(aufgabe_typ='schreiben_zur_pruefung').count(), 1)    # Korrekturschreiben (bereits versendet)


# ===========================================================================
# W2: Fehler im nach_versand-Hook rollt den Versandstatus nicht zurueck
# ===========================================================================

class W2NachVersandFehlerTest(ReviewBasis):

    def versandbereit(self):
        abr = self.mit_pdf()
        self.mail_mieter(self.v1.mieter)
        self.assertEqual(self.vorbereiten(abr, self.v1).status_code, 200)
        s = self.schreiben_von(abr, self.v1).get()
        schreiben_service.freigeben(s, self.user)
        s.refresh_from_db()
        return abr, s

    def test_fehler_im_hook_laesst_schreiben_versendet_und_sendet_nicht_zweimal(self):
        abr, s = self.versandbereit()
        with mock.patch.object(versand, 'vermerke_versand', side_effect=RuntimeError('boom')), self.assertLogs(ANBINDUNG_LOGGER, level='ERROR'):
            ergebnis = schreiben_service.versenden(s, self.user)
        self.assertEqual(ergebnis.ergebnis, 'versendet')
        s.refresh_from_db()
        self.assertEqual(s.status, 'versendet')
        self.assertEqual(self.mail.call_count, 1)
        self.assertIsNone(self.mieter(abr, self.v1).versendet_am)                          # nichts vermerkt
        aufgabe = FrontofficeAufgabe.objects.get(aufgabe_typ='schreiben_zur_pruefung')
        self.assertIn('Versandvermerk nachtragen', aufgabe.beschreibung)
        self.assertIn(s.nummer, aufgabe.beschreibung)
        with self.assertRaises(ValidationError):                                           # ein zweiter Versand ist nicht moeglich
            schreiben_service.versenden(s, self.user)
        self.assertEqual(self.mail.call_count, 1)

    def test_nachtragen_ueber_versand_manuell_bleibt_moeglich(self):
        abr, s = self.versandbereit()
        with mock.patch.object(versand, 'vermerke_versand', side_effect=RuntimeError('boom')), self.assertLogs(ANBINDUNG_LOGGER, level='ERROR'):
            schreiben_service.versenden(s, self.user)
        ma = versand.erfasse_versand_manuell(self.mieter(abr, self.v1), self.user, versandweg='email', versendet_am=D1, nachweis='Mailversand laut Protokoll')
        self.assertIsNotNone(ma.versendet_am)                                              # das versendete Schreiben blockiert nicht (kein "offenes" Anschreiben)
        self.assertEqual(ma.versandweg, 'email')

    def test_fehler_beim_anlegen_der_aufgabe_wirft_nie(self):
        abr, s = self.versandbereit()
        with mock.patch.object(versand, 'vermerke_versand', side_effect=RuntimeError('boom')), \
                mock.patch.object(bk_anbindung_service, 'melde_versandvermerk_fehlt', side_effect=RuntimeError('auch kaputt')), \
                self.assertLogs(ANBINDUNG_LOGGER, level='ERROR'):
            ergebnis = schreiben_service.versenden(s, self.user)
        self.assertEqual(ergebnis.ergebnis, 'versendet')
        s.refresh_from_db()
        self.assertEqual(s.status, 'versendet')

    def test_gesunder_fall_vermerkt_wie_bisher(self):
        abr, s = self.versandbereit()
        schreiben_service.versenden(s, self.user)
        self.assertIsNotNone(self.mieter(abr, self.v1).versendet_am)
        self.assertEqual(FrontofficeAufgabe.objects.count(), 0)


# ===========================================================================
# W4: Rechnungsnummer eindeutig und stabil
# ===========================================================================

class W4RechnungsnummerTest(ReviewBasis):

    def nummer(self, abr, vertrag=None):
        return ausgabe.rechnungsnummer(self.mieter(abr, vertrag or self.v1))

    def test_format_mit_laufender_kettennummer(self):
        abr = self.verbuchte()
        self.assertEqual(self.nummer(abr), f'BK2027-{self.v1.vertragsnummer}-1-V1')
        self.assertIsNone(self.nummer(abr, self.v2))                                       # steuerfrei: keine Rechnungsnummer

    def test_storno_und_neue_v1_desselben_zeitraums_andere_nummer(self):
        abr1 = self.verbuchte()
        erste = self.nummer(abr1)
        self.storniere(abr1)
        abr2 = self.verbuchte()
        zweite = self.nummer(abr2)
        self.assertEqual((abr2.version, abr2.zeitraum_von, abr2.zeitraum_bis), (1, abr1.zeitraum_von, abr1.zeitraum_bis))
        self.assertNotEqual(erste, zweite)
        self.assertEqual(zweite, f'BK2027-{self.v1.vertragsnummer}-2-V1')
        self.assertEqual(self.nummer(abr1), erste)                                         # die erste Nummer aendert sich nicht

    def test_rumpfjahre_im_selben_jahr_andere_nummer(self):
        def kette(von, bis):
            abr = self.abrechnung(von, bis)
            self.halb(abr, '700.00', '133.00')
            self.altsystem(abr, self.v1, '600.00', '114.00')
            self.altsystem(abr, self.v2, '700.00')
            self.berechne(abr)
            self.pruefe(abr)
            self.verbuche(abr)
            abr.refresh_from_db()
            return abr

        erste = kette(date(2027, 1, 1), date(2027, 6, 30))
        zweite = kette(date(2027, 7, 1), date(2027, 12, 31))
        self.assertEqual(erste.zeitraum_bis.year, zweite.zeitraum_bis.year)
        self.assertEqual(self.nummer(erste), f'BK2027-{self.v1.vertragsnummer}-1-V1')
        self.assertEqual(self.nummer(zweite), f'BK2027-{self.v1.vertragsnummer}-2-V1')

    def test_korrekturversion_gehoert_zur_kette_nur_die_version_wechselt(self):
        v1 = self.mit_pdf()
        self.heute.return_value = D2
        v2 = self.verbuchte_v2(v1, '1500.00', '285.00', datum=D2)
        self.assertEqual(self.nummer(v1), f'BK2027-{self.v1.vertragsnummer}-1-V1')
        self.assertEqual(self.nummer(v2), f'BK2027-{self.v1.vertragsnummer}-1-V2')

    def test_nummer_im_vorhandenen_finalen_dokument_bleibt_stabil(self):
        abr1 = self.mit_pdf()
        ma1 = self.mieter(abr1, self.v1)
        gedruckt = self.nummer(abr1)
        text_vorher = text_von(pdf_von(ma1.dokument))
        self.assertIn(gedruckt, text_vorher)
        sha = ma1.dokument.sha256
        self.storniere(abr1)
        abr2 = self.verbuchte()
        self.assertEqual(self.erzeuge(abr2).status_code, 200)
        self.assertEqual(self.nummer(abr1), gedruckt)                                      # neu berechnet: dieselbe Nummer wie im Dokument
        ma1 = self.mieter(abr1, self.v1)
        self.assertEqual((ma1.dokument.sha256, text_von(pdf_von(ma1.dokument))), (sha, text_vorher))
        self.assertIn(self.nummer(abr2), text_von(pdf_von(self.mieter(abr2, self.v1).dokument)))
        self.assertNotEqual(self.nummer(abr2), gedruckt)


# ===========================================================================
# W5: Mieter steht immer im PDF, der Bevollmaechtigte nur "zu Haenden"
# ===========================================================================

class W5MieterImPdfTest(ReviewBasis):

    def mit_bevollmaechtigtem(self):
        zb = Person.objects.create(person_typ='500', anrede='Herr', vorname='Bernd', nachname='Bevollmaechtigt', strasse='Vollmachtweg', hausnummer='9', plz='65934', ort='Frankfurt')
        mieter = self.v2.mieter
        mieter.zustellungsbevollmaechtigter = zb
        mieter.save()
        return mieter, zb

    def test_mieter_steht_im_pdf_bevollmaechtigter_nur_zu_haenden(self):
        mieter, zb = self.mit_bevollmaechtigtem()
        abr = self.mit_pdf()
        text = self.text_final(abr, self.v2)
        self.assertIn(mieter.nachname, text)                                               # der Mieter ist Leistungsempfaenger
        self.assertIn('Mieterweg 7', text)
        self.assertIn('60311 Frankfurt am Main', text)
        self.assertIn('zu Händen von Bernd Bevollmaechtigt', text)
        self.assertNotIn('Vollmachtweg', text)                                             # die Anschrift des Bevollmaechtigten traegt das Anschreiben, nicht das Dokument
        zeilen = ausgabe.baue_daten(self.mieter(abr, self.v2), entwurf=False)['mieter']
        self.assertEqual(zeilen[-1], 'zu Händen von Bernd Bevollmaechtigt')
        self.assertLess(next(i for i, z in enumerate(zeilen) if mieter.nachname in z), len(zeilen) - 1)

    def test_ohne_bevollmaechtigten_keine_zu_haenden_zeile(self):
        abr = self.mit_pdf()
        text = self.text_final(abr, self.v2)
        self.assertNotIn('zu Händen', text)
        self.assertIn(self.v2.mieter.nachname, text)

    def test_eheleute_beide_namen_unveraendert(self):
        self.pflege_mieter(self.v2.mieter, anrede='Eheleute', vorname='Max', nachname='Mustermann', vorname2='Erika')
        abr = self.mit_pdf()
        text = self.text_final(abr, self.v2)
        for erwartet in ('Eheleute', 'Max Mustermann', 'Erika Mustermann'):
            self.assertIn(erwartet, text)
        self.assertNotIn('zu Händen', text)

    def test_eheleute_mit_bevollmaechtigtem(self):
        self.pflege_mieter(self.v2.mieter, anrede='Eheleute', vorname='Max', nachname='Mustermann', vorname2='Erika')
        self.mit_bevollmaechtigtem()
        abr = self.mit_pdf()
        text = self.text_final(abr, self.v2)
        for erwartet in ('Max Mustermann', 'Erika Mustermann', 'zu Händen von Bernd Bevollmaechtigt'):
            self.assertIn(erwartet, text)

    def test_entwurf_zeigt_ebenfalls_den_mieter(self):
        mieter, _zb = self.mit_bevollmaechtigtem()
        abr = self.verbuchte()
        text = text_von(ausgabe.entwurf_pdf(self.mieter(abr, self.v2)))
        self.assertIn(mieter.nachname, text)
        self.assertIn('zu Händen von', text)


# ===========================================================================
# W6: Korrektur mit Differenz 0
# ===========================================================================

class W6KorrekturOhneAenderungTest(ReviewBasis):
    SATZ_ANSCHREIBEN = 'Gegenüber unserer bisherigen Abrechnung ergibt sich keine Änderung; die bisherige Forderung bzw. das bisherige Guthaben bleibt bestehen.'
    SATZ = 'Gegenüber der bisherigen Abrechnung ergibt sich keine Änderung; die bisherige Forderung bzw. das bisherige Guthaben bleibt bestehen.'

    def korrektur_ohne_aenderung(self):
        v1 = self.mit_pdf()
        self.heute.return_value = D2
        v2 = self.verbuchte_v2(v1, '1400.00', '266.00', datum=D2)
        for vertrag in (self.v1, self.v2):
            self.assertEqual(self.mieter(v2, vertrag).buchung_brutto, 0)
        self.assertEqual(self.erzeuge(v2).status_code, 200)
        return v2

    def test_pdf_steuerfrei_und_steuerpflichtig_ohne_irrefuehrenden_text(self):
        v2 = self.korrektur_ohne_aenderung()
        for vertrag in (self.v1, self.v2):
            text = self.text_final(v2, vertrag)
            self.assertIn(self.SATZ, text)
            self.assertNotIn('Die Abrechnung ist ausgeglichen', text)
        steuerfrei = self.text_final(v2, self.v2)
        self.assertIsNone(STEUERWORT.search(steuerfrei), STEUERWORT.search(steuerfrei) and steuerfrei[STEUERWORT.search(steuerfrei).start() - 40:STEUERWORT.search(steuerfrei).end() + 40])
        self.assertNotIn('%', steuerfrei)

    def test_version_1_ausgeglichen_behaelt_den_alten_text(self):
        abr = self.mit_pdf(v2_alt='1666.00')                                                # V2: Ergebnis 0
        text = self.text_final(abr, self.v2)
        self.assertIn('Die Abrechnung ist ausgeglichen', text)
        self.assertNotIn('keine Änderung', text)

    def test_seed_vorlage_anschreiben_korrektur_variante(self):
        v2 = self.korrektur_ohne_aenderung()
        self.assertEqual(self.vorbereiten(v2, self.v2).status_code, 200)
        s = self.schreiben_von(v2, self.v2).get()
        self.assertIn(self.SATZ_ANSCHREIBEN, s.html_gerendert)
        self.assertNotIn('ist ausgeglichen', s.html_gerendert)
        self.assertNotIn('weder eine Nachzahlung noch ein Guthaben', s.html_gerendert)

    def test_seed_vorlage_version_1_ausgeglichen_behaelt_den_alten_text(self):
        abr = self.mit_pdf(v2_alt='1666.00')
        self.assertEqual(self.vorbereiten(abr, self.v2).status_code, 200)
        s = self.schreiben_von(abr, self.v2).get()
        self.assertIn('Die Abrechnung ist ausgeglichen', s.html_gerendert)
        self.assertNotIn('keine Änderung', s.html_gerendert)


# ===========================================================================
# N6: Verwendungszweck in Anschreiben und PDF gleich
# ===========================================================================

class N6VerwendungszweckTest(ReviewBasis):

    def test_gleicher_text_in_anschreiben_und_pdf(self):
        abr = self.mit_pdf()
        for vertrag in (self.v1, self.v2):                                                  # steuerpflichtig mit Rechnungsnummer UND steuerfrei
            erwartet = ausgabe.verwendungszweck(vertrag.vertragsnummer)
            self.assertEqual(erwartet, f'Betriebskostenabrechnung Vertrag {vertrag.vertragsnummer}')
            self.assertEqual(self.vorbereiten(abr, vertrag).status_code, 200)
            s = self.schreiben_von(abr, vertrag).get()
            self.assertIn(f'Verwendungszweck: {erwartet}.', ' '.join(s.html_gerendert.split()).replace('<strong>', '').replace('</strong>', ''))
            pdf_text = self.text_final(abr, vertrag)
            self.assertIn(erwartet, pdf_text)
            self.assertNotIn(f'Vertrag {vertrag.vertragsnummer} BK', pdf_text)
            self.assertNotIn(f'Vertrag {vertrag.vertragsnummer} {ausgabe.rechnungsnummer(self.mieter(abr, vertrag))}', pdf_text)


# ===========================================================================
# N2: Nachweis-Journal nur anhaengen
# ===========================================================================

class N2NachweisJournalTest(ReviewBasis):

    def setUp(self):
        super().setUp()
        self.abr = self.mit_pdf()
        versand.erfasse_versand_manuell(self.mieter(self.abr, self.v2), self.user, versandweg='bote', versendet_am=D1, nachweis='Botenquittung 17')
        self.pk = self.mieter(self.abr, self.v2).pk
        self.alt = MietBKMieterabrechnung.objects.get(pk=self.pk).zugang_nachweis
        self.assertIn('Botenquittung 17', self.alt)

    def ma(self):
        return MietBKMieterabrechnung.objects.get(pk=self.pk)

    def test_save_ueberschreiben_und_kuerzen_abgelehnt_anhaengen_erlaubt(self):
        for neu in ('ganz neuer Text', self.alt[:10], ''):
            ma = self.ma()
            ma.zugang_nachweis = neu
            with self.assertRaises(abr_service.BKAbrechnungKonflikt) as ctx:
                ma.save(update_fields=['zugang_nachweis'])
            self.assertIn('nur ergänzt', ctx.exception.messages[0])
        self.assertEqual(self.ma().zugang_nachweis, self.alt)
        ma = self.ma()
        ma.zugang_nachweis = self.alt + '\nNachtrag: Zustellung bestaetigt'
        ma.save(update_fields=['zugang_nachweis'])
        self.assertTrue(self.ma().zugang_nachweis.endswith('Zustellung bestaetigt'))

    def test_veraltetes_objekt_ueberschreibt_kein_neueres_journal(self):
        veraltet = self.ma()
        ma = self.ma()
        ma.zugang_nachweis = self.alt + '\nzweiter Eintrag'
        ma.save(update_fields=['zugang_nachweis'])
        veraltet.zugang_nachweis = self.alt + '\nanderer Eintrag'                            # beginnt mit dem ALTEN Stand, nicht mit dem gespeicherten
        with self.assertRaises(abr_service.BKAbrechnungKonflikt):
            veraltet.save(update_fields=['zugang_nachweis'])
        self.assertTrue(self.ma().zugang_nachweis.endswith('zweiter Eintrag'))

    def test_queryset_update_ueberschreiben_und_ausdruecke_abgelehnt(self):
        qs = MietBKMieterabrechnung.objects.filter(pk=self.pk)
        with self.assertRaises(abr_service.BKAbrechnungKonflikt):
            qs.update(zugang_nachweis='ueberschrieben')
        with self.assertRaises(abr_service.BKAbrechnungKonflikt):
            qs.update(zugang_nachweis=Concat(Value('vorn: '), F('zugang_nachweis')))        # nicht pruefbar -> abgelehnt
        self.assertEqual(self.ma().zugang_nachweis, self.alt)
        qs.update(zugang_nachweis=self.alt + '\nerlaubt')
        self.assertTrue(self.ma().zugang_nachweis.endswith('erlaubt'))

    def test_erste_eintragung_in_leeres_journal_bleibt_erlaubt(self):
        ma = self.mieter(self.abr, self.v1)
        self.assertEqual(ma.zugang_nachweis, '')
        ma.zugang_nachweis = 'erster Eintrag'
        ma.save(update_fields=['zugang_nachweis'])
        self.assertEqual(self.mieter(self.abr, self.v1).zugang_nachweis, 'erster Eintrag')


# ===========================================================================
# N1: Rueckwaerts-Guard korrespondenz 0010
# ===========================================================================

class N1GuardFunktionTest(ReviewBasis):

    def test_guard_bricht_ab_wenn_bk_schreiben_existieren(self):
        MIG_KORR_10.pruefe_rueckbau_ohne_bk_schreiben(django_apps, None)                    # noch keins
        abr = self.mit_pdf()
        self.assertEqual(self.vorbereiten(abr, self.v2).status_code, 200)
        with self.assertRaisesMessage(RuntimeError, 'kann nicht zurückgenommen werden'):
            MIG_KORR_10.pruefe_rueckbau_ohne_bk_schreiben(django_apps, None)
        Schreiben.objects.all().update(bk_mieterabrechnung=None)
        MIG_KORR_10.pruefe_rueckbau_ohne_bk_schreiben(django_apps, None)


class N1RueckwegTest(_MigrationsBasis):

    def test_rueckweg_ohne_bk_schreiben_laeuft_und_vorwaerts_stellt_wieder_her(self):
        self.assertIn('bk_mieterabrechnung_id', _spalten('korrespondenz_schreiben'))
        _migriere(VOR_KORR_10)
        self.assertNotIn('bk_mieterabrechnung_id', _spalten('korrespondenz_schreiben'))
        _migriere(_leaf())
        self.assertIn('bk_mieterabrechnung_id', _spalten('korrespondenz_schreiben'))


def _leaf():
    from django.db.migrations.executor import MigrationExecutor
    return MigrationExecutor(connection).loader.graph.leaf_nodes()
