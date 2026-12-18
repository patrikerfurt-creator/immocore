"""Stufe 4f-9a: Lauf der Auto-Buchung (nur Probelauf): schreibt NUR Entscheid/Lauf, Neupruefung statt neuer Zeile, Fehlerisolation,
Schutzschalter, Schalter aus, Modus scharf (nichts buchen), Abgleich/Quote, Task und Import-Hook, Constraints.
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.utils import timezone

from apps.buchhaltung import tasks
from apps.buchhaltung.models import (
    BankErkennungsLog, MietAutobuchungEinstellungsprotokoll, MietAutobuchungEntscheid, MietAutobuchungLauf,
)
from apps.buchhaltung.tests.miet_autobuchung_hilfen import (
    DATUM, FEB, FREMD_IBAN, AutobuchungBasis, Kontoumsatz, MietZahlung, D, svc,
)
from apps.objekte.models import Objekt

ERKENNUNGSFELDER = (
    'status', 'erkennungs_quelle', 'erkennungs_konfidenz', 'erkennungs_begruendung', 'erkannt_personenkonto_id', 'erkannt_gegenkonto_id',
    'erkannt_eigentumsverhaeltnis_id', 'erkannt_kreditor_id', 'match_regel_id', 'buchung_id', 'verbucht_am', 'verbucht_von_id', 'notiz',
)


def felder(ku):
    ku = Kontoumsatz.objects.get(pk=ku.pk)
    return tuple(getattr(ku, f) for f in ERKENNUNGSFELDER)


class ProbelaufSchreibtNurProtokollTest(AutobuchungBasis):

    def test_wuerde_buchen_aendert_weder_buchung_zahlung_noch_umsatz(self):
        self.sollstellung()
        ku = self.ku()
        vorher, felder_vorher = self.zustand(), felder(ku)
        erg = svc.fuehre_lauf_aus([self.objekt.pk], 'manuell', self.user)
        self.assertEqual(self.zustand(), vorher)                         # Zaehler vorher/nachher: Buchungen, Zahlungen, Stati, Sollstellungen
        self.assertEqual(felder(ku), felder_vorher)
        self.assertEqual(erg['objekte'][0]['status'], 'gelaufen')
        e = MietAutobuchungEntscheid.objects.get(kontoumsatz=ku)
        self.assertEqual((e.ergebnis, e.modus, e.gruende, e.regel_version, e.anzahl_pruefungen, e.gesperrt, e.miet_zahlung_id),
                         ('wuerde_buchen', 'probelauf', [], '1', 1, False, None))
        self.assertEqual(e.personenkonto_id, self.mv.personenkonto.id)
        self.assertIn('iban', e.signale)
        self.assertEqual(e.plan['betrag'], '1200.00')
        self.assertFalse(MietZahlung.objects.exists())

    def test_abgelehnt_schreibt_gruende_und_nichts_sonst(self):
        self.sollstellung()
        ku = self.ku(betrag='500.00')
        vorher, felder_vorher = self.zustand(), felder(ku)
        svc.fuehre_lauf_aus([self.objekt.pk], 'import')
        e = MietAutobuchungEntscheid.objects.get(kontoumsatz=ku)
        self.assertEqual(e.ergebnis, 'abgelehnt')
        self.assertIn('teilzahlung', e.gruende)
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(felder(ku), felder_vorher)

    def test_lauf_protokoll(self):
        self.sollstellung()
        self.ku()
        self.ku(betrag='500.00', vz='zwei')
        svc.fuehre_lauf_aus([self.objekt.pk], 'zeitplan')
        lauf = MietAutobuchungLauf.objects.get()
        self.assertEqual((lauf.ausloeser, lauf.modus, lauf.anzahl_geprueft, lauf.anzahl_wuerde_buchen, lauf.anzahl_abgelehnt,
                          lauf.anzahl_fehler, lauf.anzahl_gebucht, lauf.abgebrochen), ('zeitplan', 'probelauf', 2, 1, 1, 0, 0, False))
        self.assertIsNotNone(lauf.beendet_am)
        self.assertEqual(set(lauf.entscheide.values_list('ergebnis', flat=True)), {'wuerde_buchen', 'abgelehnt'})

    def test_lauf_protokoll_nur_wenn_mindestens_ein_umsatz_geprueft(self):
        svc.fuehre_lauf_aus([self.objekt.pk], 'zeitplan')
        self.assertEqual(MietAutobuchungLauf.objects.count(), 0)

    def test_pipeline_log_und_umsatz_bleiben_unberuehrt(self):
        self.sollstellung()
        ku = self.ku()
        logs = BankErkennungsLog.objects.filter(kontoumsatz=ku).count()
        svc.fuehre_lauf_aus(None, 'zeitplan')
        self.assertEqual(BankErkennungsLog.objects.filter(kontoumsatz=ku).count(), logs)


class NeupruefungTest(AutobuchungBasis):

    def test_neupruefung_aktualisiert_statt_neue_zeile(self):
        self.sollstellung()
        ku = self.ku(betrag='500.00')
        svc.fuehre_lauf_aus([self.objekt.pk], 'zeitplan')
        svc.fuehre_lauf_aus([self.objekt.pk], 'zeitplan')
        self.assertEqual(MietAutobuchungEntscheid.objects.filter(kontoumsatz=ku).count(), 1)
        e = MietAutobuchungEntscheid.objects.get(kontoumsatz=ku)
        self.assertEqual((e.anzahl_pruefungen, e.ergebnis), (2, 'abgelehnt'))
        self.assertEqual(MietAutobuchungLauf.objects.count(), 2)

    def test_abgelehnter_wird_beim_naechsten_lauf_zum_wuerde_buchen(self):
        ku = self.ku()                                                      # noch keine Sollstellung: guthaben
        svc.fuehre_lauf_aus([self.objekt.pk], 'zeitplan')
        e = MietAutobuchungEntscheid.objects.get(kontoumsatz=ku)
        self.assertEqual((e.ergebnis, 'guthaben' in e.gruende), ('abgelehnt', True))
        first_id = e.pk
        self.sollstellung()
        # die Erkennung muss neu laufen, damit die Signale zum neuen Stand passen (erkennung-neu ist ein manueller Schritt)
        from apps.buchhaltung.services.ebanking_erkennungs_service import fuehre_erkennung_aus
        fuehre_erkennung_aus(Kontoumsatz.objects.get(pk=ku.pk))
        svc.fuehre_lauf_aus([self.objekt.pk], 'zeitplan')
        e.refresh_from_db()
        self.assertEqual((e.pk, e.ergebnis, e.gruende, e.anzahl_pruefungen), (first_id, 'wuerde_buchen', [], 2))

    def test_gesperrter_entscheid_wird_nicht_ueberschrieben(self):
        self.sollstellung()
        ku = self.ku()
        MietAutobuchungEntscheid.objects.create(
            kontoumsatz=ku, objekt=self.objekt, modus='scharf', ergebnis='rueckgaengig', rueckgaengig_am=timezone.now(),
            gesperrt=True, zuletzt_geprueft_am=timezone.now(),
        )
        svc.fuehre_lauf_aus([self.objekt.pk], 'zeitplan')
        e = MietAutobuchungEntscheid.objects.get(kontoumsatz=ku)
        self.assertEqual((e.ergebnis, e.anzahl_pruefungen), ('rueckgaengig', 1))
        self.assertEqual(MietAutobuchungLauf.objects.count(), 0)

    def test_gebuchter_umsatz_wird_nicht_neu_geprueft(self):
        self.sollstellung()
        ku = self.ku()
        self.zahle('1200.00', datum=DATUM, kontoumsatz=Kontoumsatz.objects.get(pk=ku.pk), quelle='ebanking')
        svc.fuehre_lauf_aus([self.objekt.pk], 'zeitplan')
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())


class SchalterTest(AutobuchungBasis):

    def test_globaler_schalter_aus_laeuft_nichts_und_schreibt_nichts(self):
        self.sollstellung()
        self.ku()
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=False):
            erg = svc.fuehre_lauf_aus(None, 'zeitplan')
            self.assertEqual(erg, {'aktiv': False, 'objekte': []})
            self.assertEqual(tasks.task_miet_autobuchung(), {'aktiv': False, 'objekte': []})
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())
        self.assertFalse(MietAutobuchungLauf.objects.exists())

    def test_modus_aus_wird_nicht_bearbeitet(self):
        self.sollstellung()
        self.ku()
        self.objekt_probelauf('aus')
        self.assertEqual(svc.fuehre_lauf_aus([self.objekt.pk], 'zeitplan')['objekte'], [])
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())

    def test_nur_angegebene_objekte(self):
        self.sollstellung()
        self.ku()
        andere = Objekt.objects.create(objektnummer='990666', objekt_typ='ZH', bezeichnung='Z', strasse='X 1', plz='60000', ort='T',
                                       verwaltung_seit=date(2020, 1, 1))
        self.assertEqual(svc.fuehre_lauf_aus([andere.pk], 'zeitplan')['objekte'], [])
        self.assertEqual(MietAutobuchungEntscheid.objects.count(), 0)

    def test_abschalten_mitten_im_lauf_stoppt_sofort(self):
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.sollstellung()
        self.sollstellung(mv=mv2)
        ku1 = self.ku()
        ku2 = self.ku(iban=FREMD_IBAN, datum=date(2027, 2, 11))
        original = svc._bearbeite_umsatz_gesperrt

        def schalte_nach_dem_ersten_aus(ku_id, objekt_id, lauf):
            ergebnis = original(ku_id, objekt_id, lauf)
            Objekt.objects.filter(pk=objekt_id).update(miet_autobuchung_modus='aus')
            return ergebnis

        with mock.patch.object(svc, '_bearbeite_umsatz_gesperrt', side_effect=schalte_nach_dem_ersten_aus):
            erg = svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        self.assertEqual(erg['objekte'][0]['status'], 'modus_geaendert')
        self.assertEqual(MietAutobuchungEntscheid.objects.filter(kontoumsatz=ku1).count(), 1)
        self.assertEqual(MietAutobuchungEntscheid.objects.filter(kontoumsatz=ku2).count(), 0)

    def test_modus_scharf_bucht_in_9a_nichts(self):
        self.sollstellung()
        ku = self.ku()
        self.objekt_probelauf('scharf')
        vorher, felder_vorher = self.zustand(), felder(ku)
        svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        e = MietAutobuchungEntscheid.objects.get(kontoumsatz=ku)
        self.assertEqual((e.modus, e.ergebnis, e.gruende), ('scharf', 'abgelehnt', ['scharf_nicht_gebaut']))
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(felder(ku), felder_vorher)

    def test_weg_objekt_wird_nie_bearbeitet(self):
        weg = Objekt.objects.create(objektnummer='990777', objekt_typ='WEG', bezeichnung='WEG', strasse='X 1', plz='60000', ort='T',
                                    verwaltung_seit=date(2020, 1, 1))
        self.assertEqual(svc.fuehre_lauf_aus([weg.pk], 'zeitplan')['objekte'], [])


class FehlerisolationTest(AutobuchungBasis):

    def zwei_umsaetze(self):
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.sollstellung()
        self.sollstellung(mv=mv2)
        return self.ku(), self.ku(iban=FREMD_IBAN, datum=date(2027, 2, 11))

    def test_ein_fehler_isoliert_die_uebrigen_umsaetze(self):
        ku1, ku2 = self.zwei_umsaetze()
        original = svc.pruefe

        def kaputt_beim_ersten(ku, objekt=None):
            if ku.pk == ku1.pk:
                raise RuntimeError('kaputt')
            return original(ku, objekt)

        with mock.patch.object(svc, 'pruefe', side_effect=kaputt_beim_ersten):
            erg = svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        e1, e2 = (MietAutobuchungEntscheid.objects.get(kontoumsatz=k) for k in (ku1, ku2))
        self.assertEqual((e1.ergebnis, e1.gruende), ('fehler', ['fehler:RuntimeError']))
        self.assertEqual(e2.ergebnis, 'wuerde_buchen')
        lauf = MietAutobuchungLauf.objects.get()
        self.assertEqual((lauf.anzahl_geprueft, lauf.anzahl_fehler, lauf.anzahl_wuerde_buchen), (2, 1, 1))
        self.assertEqual(erg['objekte'][0]['fehler'], 1)

    def test_datenbankfehler_wird_per_savepoint_abgefangen(self):
        from django.db import connection
        ku1, ku2 = self.zwei_umsaetze()
        original = svc.pruefe

        def db_fehler(ku, objekt=None):
            if ku.pk == ku1.pk:
                with connection.cursor() as cur:
                    cur.execute('SELECT 1 FROM tabelle_gibt_es_nicht')
            return original(ku, objekt)

        with mock.patch.object(svc, 'pruefe', side_effect=db_fehler):
            svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku1).ergebnis, 'fehler')
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku2).ergebnis, 'wuerde_buchen')

    def test_schutzschalter_bricht_nach_mehr_als_drei_fehlern_ab_und_laesst_den_modus(self):
        self.sollstellung()
        for i in range(6):
            self.ku(vz=f'Miete {i}', datum=date(2027, 2, 1 + i))
        with mock.patch.object(svc, 'pruefe', side_effect=RuntimeError('kaputt')):
            erg = svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        lauf = MietAutobuchungLauf.objects.get()
        self.assertEqual((lauf.anzahl_fehler, lauf.abgebrochen, lauf.abbruch_grund), (4, True, 'schutzschalter_fehler'))
        self.assertEqual(erg['objekte'][0]['status'], 'abgebrochen')
        self.assertEqual(MietAutobuchungEntscheid.objects.count(), 4)
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'probelauf')          # Modus wird NICHT automatisch geaendert

    def test_ueberspringt_umsatz_den_ein_anderer_gerade_sperrt(self):
        self.sollstellung()
        ku = self.ku()
        with mock.patch.object(svc, '_sperre_kontoumsatz_skip', return_value=None):
            svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        self.assertFalse(MietAutobuchungEntscheid.objects.filter(kontoumsatz=ku).exists())
        self.assertEqual(MietAutobuchungLauf.objects.count(), 0)                    # nichts geprueft: kein Protokoll

    def test_gesperrtes_objekt_bricht_den_objektlauf_ab(self):
        self.sollstellung()
        self.ku()
        with mock.patch.object(svc, '_sperre_objekt', return_value=None):
            erg = svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        self.assertEqual(erg['objekte'][0]['status'], 'objekt_gesperrt')
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())


class AbgleichUndQuoteTest(AutobuchungBasis):

    def probelauf_mit_manueller_buchung(self, betrag_manuell='1200.00', mv_manuell=None, **kw):
        self.sollstellung()
        ku = self.ku()
        svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        return ku

    def test_vor_der_manuellen_buchung_nicht_gebucht(self):
        ku = self.probelauf_mit_manueller_buchung()
        svc.abgleich_aktualisieren(self.objekt)
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku).abgleich, 'nicht_gebucht')

    def test_manuell_gleich_gebucht(self):
        ku = self.probelauf_mit_manueller_buchung()
        self.zahle('1200.00', datum=DATUM, kontoumsatz=Kontoumsatz.objects.get(pk=ku.pk), quelle='ebanking')
        self.assertEqual(svc.abgleich_aktualisieren(self.objekt), 1)
        e = MietAutobuchungEntscheid.objects.get(kontoumsatz=ku)
        self.assertEqual((e.abgleich, e.ergebnis, e.abgleich_am is not None), ('gleich', 'wuerde_buchen', True))

    def test_manuell_auf_anderes_konto(self):
        ku = self.probelauf_mit_manueller_buchung()
        mv2 = self.neuer_vertrag(option=False)
        self.sollstellung(mv=mv2)
        self.zahle('1200.00', datum=DATUM, mv=mv2, kontoumsatz=Kontoumsatz.objects.get(pk=ku.pk), quelle='ebanking')
        svc.abgleich_aktualisieren()
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku).abgleich, 'anderes_konto')

    def test_manuell_andere_tilgung(self):
        self.sollstellung(periode=date(2027, 1, 1))
        feb = self.sollstellung()
        ku = self.ku()                                                              # Plan: aelteste (Januar)
        svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku).ergebnis, 'wuerde_buchen')
        self.zahle('1200.00', datum=DATUM, kontoumsatz=Kontoumsatz.objects.get(pk=ku.pk), quelle='ebanking',
                   sollstellungs_ids=[feb.id])
        svc.abgleich_aktualisieren(self.objekt)
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku).abgleich, 'anderer_betrag')

    def test_storno_der_manuellen_zahlung_setzt_zurueck_auf_nicht_gebucht(self):
        from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
        ku = self.probelauf_mit_manueller_buchung()
        zahlung = self.zahle('1200.00', datum=DATUM, kontoumsatz=Kontoumsatz.objects.get(pk=ku.pk), quelle='ebanking')
        svc.abgleich_aktualisieren(self.objekt)
        storniere_miet_zahlung(zahlung, 'Fehler', self.user)
        svc.abgleich_aktualisieren(self.objekt)
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku).abgleich, 'nicht_gebucht')

    def test_quote(self):
        q = svc.probelauf_quote(self.objekt)
        self.assertEqual((q['gesamt_wuerde_buchen'], q['bewertet'], q['quote_prozent']), (0, 0, None))
        ku = self.probelauf_mit_manueller_buchung()
        svc.abgleich_aktualisieren(self.objekt)
        q = svc.probelauf_quote(self.objekt)
        self.assertEqual((q['gesamt_wuerde_buchen'], q['nicht_gebucht'], q['bewertet'], q['quote_prozent']), (1, 1, 0, None))
        self.zahle('1200.00', datum=DATUM, kontoumsatz=Kontoumsatz.objects.get(pk=ku.pk), quelle='ebanking')
        svc.abgleich_aktualisieren(self.objekt)
        q = svc.probelauf_quote(self.objekt)
        self.assertEqual((q['gleich'], q['bewertet'], q['quote_prozent']), (1, 1, '100.0'))

    def test_quote_mit_abweichung(self):
        MietAutobuchungEntscheid.objects.bulk_create([
            MietAutobuchungEntscheid(
                kontoumsatz=self.ku(erkennen=False, vz=f'q{i}'), objekt=self.objekt, modus='probelauf', ergebnis='wuerde_buchen',
                zuletzt_geprueft_am=timezone.now(), abgleich=a,
            ) for i, a in enumerate(['gleich', 'gleich', 'gleich', 'anderer_betrag', 'nicht_gebucht'])
        ])
        q = svc.probelauf_quote(self.objekt)
        self.assertEqual((q['gleich'], q['anderer_betrag'], q['nicht_gebucht'], q['bewertet'], q['quote_prozent']), (3, 1, 1, 4, '75.0'))

    def test_lauf_aktualisiert_den_abgleich(self):
        ku = self.probelauf_mit_manueller_buchung()
        self.zahle('1200.00', datum=DATUM, kontoumsatz=Kontoumsatz.objects.get(pk=ku.pk), quelle='ebanking')
        svc.fuehre_lauf_aus([self.objekt.pk], 'zeitplan')
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku).abgleich, 'gleich')


class TaskUndHookTest(AutobuchungBasis):

    def test_task_fuehrt_lauf_aus(self):
        self.sollstellung()
        ku = self.ku()
        erg = tasks.task_miet_autobuchung([str(self.objekt.pk)], 'import')
        self.assertTrue(erg['aktiv'])
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku).ergebnis, 'wuerde_buchen')
        self.assertEqual(MietAutobuchungLauf.objects.get().ausloeser, 'import')

    def test_nachzuegler_ohne_objekt_ids_bearbeitet_alle_aktiven(self):
        self.sollstellung()
        ku = self.ku()
        tasks.task_miet_autobuchung()
        self.assertEqual(MietAutobuchungLauf.objects.get().ausloeser, 'zeitplan')
        self.assertTrue(MietAutobuchungEntscheid.objects.filter(kontoumsatz=ku).exists())

    def test_beat_schedule_alle_30_minuten(self):
        from django.conf import settings
        eintrag = settings.CELERY_BEAT_SCHEDULE['miet-autobuchung-nachzuegler-alle-30min']
        self.assertEqual((eintrag['task'], eintrag['schedule']), ('buchhaltung.miet_autobuchung', 1800))

    def test_hook_plant_task_per_on_commit_nur_bei_schalter_und_aktivem_objekt(self):
        with mock.patch('apps.buchhaltung.tasks.task_miet_autobuchung.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                self.assertTrue(svc.loese_lauf_nach_import_aus([self.objekt.pk]))
        self.assertEqual(len(callbacks), 1)
        delay.assert_called_once_with([str(self.objekt.pk)], 'import')

    def test_hook_schalter_aus_keine_task_keine_abfrage(self):
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=False), mock.patch('apps.buchhaltung.tasks.task_miet_autobuchung.delay') as delay:
            with self.assertNumQueries(0):
                with self.captureOnCommitCallbacks(execute=True) as callbacks:
                    self.assertFalse(svc.loese_lauf_nach_import_aus([self.objekt.pk]))
        self.assertEqual(callbacks, [])
        delay.assert_not_called()

    def test_hook_kein_objekt_mit_aktivem_modus_keine_task(self):
        self.objekt_probelauf('aus')
        with mock.patch('apps.buchhaltung.tasks.task_miet_autobuchung.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                self.assertFalse(svc.loese_lauf_nach_import_aus([self.objekt.pk]))
        self.assertEqual(callbacks, [])
        delay.assert_not_called()

    def test_hook_broker_ausfall_bricht_nichts(self):
        with mock.patch('apps.buchhaltung.tasks.task_miet_autobuchung.delay', side_effect=ConnectionError('broker')):
            with self.captureOnCommitCallbacks(execute=True):
                svc.loese_lauf_nach_import_aus([self.objekt.pk])      # wirft nicht

    def test_scan_loest_nach_dem_import_aus(self):
        """``scan_camt_einstellung`` ruft den Hook am Ende mit den Objekten der importierten Umsaetze."""
        import tempfile
        from pathlib import Path
        from apps.buchhaltung.models import CamtImportEinstellung
        with tempfile.TemporaryDirectory() as tmp:
            ordner = Path(tmp)
            (ordner / 'a.xml').write_text('<x/>')
            einst = CamtImportEinstellung.objects.create(objekt=self.objekt, import_ordner=str(ordner), aktiv=True)
            txn = {'sha256_hash': 'scan-hash-1', 'betrag': D('1200.00'), 'buchungsdatum': DATUM, 'auftraggeber_name': 'Zahler',
                   'auftraggeber_iban': P_IBAN_STR, 'verwendungszweck': 'Miete', 'end_to_end_id': ''}
            with mock.patch('apps.buchhaltung.services.camt053.parse_camt053', return_value=[txn]), \
                    mock.patch('apps.buchhaltung.tasks.stosse_miet_autobuchung_an') as hook:
                ergebnis = tasks.scan_camt_einstellung(einst)
        self.assertEqual(ergebnis['importiert'], 1)
        hook.assert_called_once_with({self.objekt.pk})

    def test_scan_ohne_import_stoesst_leere_menge_an(self):
        import tempfile
        from apps.buchhaltung.models import CamtImportEinstellung
        with tempfile.TemporaryDirectory() as tmp:
            einst = CamtImportEinstellung.objects.create(objekt=self.objekt, import_ordner=tmp, aktiv=True)
            with mock.patch('apps.buchhaltung.tasks.stosse_miet_autobuchung_an') as hook:
                tasks.scan_camt_einstellung(einst)
        hook.assert_called_once_with(set())


P_IBAN_STR = 'DE89370400440532013000'


class ConstraintTest(AutobuchungBasis):

    def entscheid(self, **kw):
        werte = dict(objekt=self.objekt, modus='probelauf', ergebnis='abgelehnt', zuletzt_geprueft_am=timezone.now())
        werte.update(kw)
        return MietAutobuchungEntscheid(**werte)

    def test_gebucht_verlangt_zahlung(self):
        ku = self.ku(erkennen=False)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.entscheid(kontoumsatz=ku, ergebnis='gebucht').save()

    def test_gebucht_mit_zahlung_ist_erlaubt(self):
        self.sollstellung()
        ku = self.ku()
        zahlung = self.zahle('1200.00', datum=DATUM, kontoumsatz=Kontoumsatz.objects.get(pk=ku.pk), quelle='ebanking')
        e = self.entscheid(kontoumsatz=ku, ergebnis='gebucht', modus='scharf', miet_zahlung=zahlung)
        e.save()
        self.assertEqual(MietAutobuchungEntscheid.objects.get(pk=e.pk).miet_zahlung_id, zahlung.pk)

    def test_rueckgaengig_verlangt_zeitpunkt(self):
        ku = self.ku(erkennen=False)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.entscheid(kontoumsatz=ku, ergebnis='rueckgaengig').save()
        self.entscheid(kontoumsatz=ku, ergebnis='rueckgaengig', rueckgaengig_am=timezone.now()).save()

    def test_ein_entscheid_je_kontoumsatz(self):
        ku = self.ku(erkennen=False)
        self.entscheid(kontoumsatz=ku).save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.entscheid(kontoumsatz=ku).save()

    def test_modus_nur_fuer_zh_und_sev(self):
        weg = Objekt.objects.create(objektnummer='990778', objekt_typ='WEG', bezeichnung='WEG', strasse='X 1', plz='60000', ort='T',
                                    verwaltung_seit=date(2020, 1, 1))
        for modus in ('probelauf', 'scharf'):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Objekt.objects.filter(pk=weg.pk).update(miet_autobuchung_modus=modus)
        Objekt.objects.filter(pk=weg.pk).update(miet_autobuchung_modus='aus')
        sev = Objekt.objects.create(objektnummer='990779', objekt_typ='SEV', bezeichnung='SEV', strasse='X 1', plz='60000', ort='T',
                                    verwaltung_seit=date(2020, 1, 1), miet_autobuchung_modus='probelauf')
        self.assertEqual(sev.miet_autobuchung_modus, 'probelauf')

    def test_objekt_clean_lehnt_weg_mit_aktivem_modus_ab(self):
        self.objekt.objekt_typ = 'WEG'
        self.objekt.umsatzsteuer_pflichtig = False
        with self.assertRaises(ValidationError):
            self.objekt.clean()

    def test_einstellungsprotokoll_ist_unveraenderlich(self):
        p = MietAutobuchungEinstellungsprotokoll.objects.create(
            objekt=self.objekt, modus_alt='aus', modus_neu='probelauf', geaendert_von=self.user, begruendung='x',
        )
        p.begruendung = 'y'
        with self.assertRaises(ValidationError):
            p.save()
        with self.assertRaises(ValidationError):
            p.delete()
        self.assertEqual(MietAutobuchungEinstellungsprotokoll.objects.get(pk=p.pk).begruendung, 'x')

    def test_mietvertrag_felder_defaults(self):
        self.assertEqual((self.mv.autobuchung_ausgeschlossen, self.mv.autobuchung_ausgeschlossen_grund), (False, ''))
        self.objekt.refresh_from_db()
