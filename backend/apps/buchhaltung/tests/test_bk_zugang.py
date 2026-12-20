"""Phase 6d-3: Zugang und Fristueberwachung der BK-Abrechnung Mieter (Design 6d, Testmatrix Nr. 7, 14, 15, 22).

Golden wie 6d-2: V1 = steuerpflichtiger Gewerbevertrag (Nachzahlung 238), V2 = steuerfreier Wohnvertrag (Nachzahlung 180), Abrechnungsdatum und 'heute' = 15.01.2028,
``frist_bis`` = 31.12.2028, Faelligkeit beim Verbuchen = 14.02.2028. Versand ausserhalb des Systems (``versand-manuell``) macht die Daten deterministisch (der Systemversand
traegt die echte Uhrzeit). Wie in 6c/6d-1/6d-2 patcht die Basis die harte Code-Sperre ``_FOLGESTELLEN_6C4_FERTIG`` zentral; ``OhneFreigabeTest`` laeuft ohne Patch.
"""
import importlib
from datetime import date, datetime, timedelta
from unittest import mock

from django.apps import apps as django_apps
from django.db import IntegrityError, connection, transaction
from django.db.models import QuerySet
from django.db.migrations.executor import MigrationExecutor
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.buchhaltung.models import MietBKMieterabrechnung, MietSollstellung
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services import bk_versand_service as versand
from apps.buchhaltung.tests.bk_verbuchung_basis import VerbuchungsBasis
from apps.buchhaltung.tests.bk_korrektur_basis import D2
from apps.buchhaltung.tests.test_bk_verbuchung_migration import _MigrationsBasis, _migriere, _spalten
from apps.buchhaltung.tests.test_bk_versand import API, VersandBasis
from apps.korrespondenz.models import Schreiben

MIG_94 = importlib.import_module('apps.buchhaltung.migrations.0094_bk_zugang')
VOR_0094 = [('buchhaltung', '0093_ba_guthaben_auszahlung')]
HEUTE = date(2028, 3, 1)
FRIST = date(2028, 12, 31)


class ZugangBasis(VersandBasis):
    """Verbuchte Abrechnung mit finalen PDFs; 'heute' = 01.03.2028 (nach dem Abrechnungsdatum 15.01.2028)."""

    def setUp(self):
        super().setUp()
        self.abr = self.mit_pdf()
        self.heute.return_value = HEUTE
        self.super_client = APIClient()
        self.super_client.force_authenticate(self.freigeber)

    # --- Aufrufe --------------------------------------------------------------------------------------------------------------------

    def ma(self, vertrag=None):
        return MietBKMieterabrechnung.objects.select_related('abrechnung__objekt').get(abrechnung=self.abr, mietvertrag=vertrag or self.v2)

    def manuell(self, vertrag=None, weg='brief', am=date(2028, 2, 10), nachweis='Einlieferungsbeleg 4711', client=None, **kw):
        body = {'versandweg': weg, 'versendet_am': am.isoformat() if am else None, 'nachweis': nachweis}
        body.update(kw)
        return (client or self.client).post(f'{API}/mieterabrechnungen/{self.ma(vertrag).pk}/versand-manuell/', body, format='json')

    def zugang(self, vertrag=None, am=date(2028, 2, 20), art='einschreiben', nachweis='Rückschein liegt vor', client=None, **kw):
        body = {'zugang_am': am.isoformat(), 'zugang_art': art, 'nachweis': nachweis}
        body.update(kw)
        return (client or self.client).post(f'{API}/mieterabrechnungen/{self.ma(vertrag).pk}/zugang/', body, format='json')

    def uebernehmen(self, *vertraege, **body):
        if vertraege:
            body['mieterabrechnung_ids'] = [str(self.ma(v).pk) for v in vertraege]
        return self.client.post(self.url(self.abr, 'zugang-uebernehmen'), body, format='json')

    def faellig(self, vertrag=None):
        return MietSollstellung.objects.get(pk=self.ma(vertrag).sollstellung_id).faellig_am

    def detail(self, r, vertrag=None):
        return next(m for m in r.data['mieterabrechnungen'] if m['mietvertrag'] == (vertrag or self.v2).pk)

    def ok(self, r):
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r.content))
        return r


# ===========================================================================
# Versand ausserhalb des Systems
# ===========================================================================

class VersandManuellTest(ZugangBasis):

    def test_brief_vermerkt_versand_und_verschiebt_faelligkeit_nach_hinten(self):
        self.assertEqual(self.faellig(), date(2028, 2, 14))
        d = self.detail(self.ok(self.manuell()))
        self.assertEqual((d['versandweg'], d['zugang_am'], d['zugang_art']), ('brief', None, ''))      # der Zugang wird NIE automatisch gesetzt
        ma = self.ma()
        self.assertEqual(timezone.localdate(ma.versendet_am), date(2028, 2, 10))
        self.assertIn('Einlieferungsbeleg 4711', ma.zugang_nachweis)
        self.assertEqual(self.faellig(), date(2028, 2, 10) + timedelta(days=versand.ZUGANG_BRIEF_PUFFER_TAGE + 30))
        self.assertEqual(self.faellig(self.v1), date(2028, 2, 14))                                    # anderer Mieter unberuehrt (und V1 ohne Sollstellung-Verschiebung)

    def test_persoenlich_zugang_am_versandtag_keine_vorverlegung(self):
        self.ok(self.manuell(weg='persoenlich', am=date(2028, 1, 15)))
        self.assertEqual(self.faellig(), date(2028, 2, 14))                                           # 15.01. + 30: nicht vor, nicht nach der bisherigen Faelligkeit
        self.ok(self.manuell(self.v1, weg='bote', am=date(2028, 1, 20)))
        self.assertEqual(self.faellig(self.v1), date(2028, 2, 19))

    def test_zweiter_versand_409_und_nichts_geaendert(self):
        self.ok(self.manuell())
        r = self.manuell(weg='email', am=date(2028, 2, 12))
        self.assertEqual((r.status_code, r.data['code']), (409, 'versand_vorhanden'))
        ma = self.ma()
        self.assertEqual((ma.versandweg, timezone.localdate(ma.versendet_am)), ('brief', date(2028, 2, 10)))

    def test_datum_nach_heute_und_vor_abrechnungsdatum_400(self):
        for am in (HEUTE + timedelta(days=1), date(2028, 1, 14)):
            r = self.manuell(am=am)
            self.assertEqual(r.status_code, 400, am)
        ma = self.ma()
        self.assertEqual((ma.versandweg, ma.versendet_am), ('', None))
        self.assertEqual(self.faellig(), date(2028, 2, 14))

    def test_nachweis_pflicht_und_weg_aus_der_liste(self):
        self.assertEqual(self.manuell(nachweis='').status_code, 400)
        self.assertEqual(self.manuell(nachweis='   ').status_code, 400)
        self.assertEqual(self.manuell(weg='taube').status_code, 400)
        self.assertEqual(self.manuell(am=None).status_code, 400)
        self.assertEqual(self.ma().versendet_am, None)

    def test_ohne_finales_pdf_hindernis_pdf_fehlt(self):
        abr2 = self.verbuchte_v2(self.abr, '1500.00', '285.00', datum=D2)         # Korrektur V2 verbucht, aber noch ohne PDF
        self.abr = abr2
        r = self.manuell(am=date(2028, 2, 5))
        self.assertEqual(r.status_code, 400, r.data)
        self.assertEqual({h['code'] for h in r.data['hindernisse']}, {'pdf_fehlt'})

    def test_offenes_anschreiben_409(self):
        self.vorbereiten(self.abr, self.v2)
        r = self.manuell()
        self.assertEqual((r.status_code, r.data['code']), (409, 'schreiben_offen'))
        self.assertEqual(self.ma().versendet_am, None)
        self.assertEqual(Schreiben.objects.filter(status='zur_pruefung').count(), 1)

    def test_kopf_versendet_erst_wenn_alle(self):
        self.ok(self.manuell(self.v2))
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.versendet_am), ('verbucht', None))
        r = self.ok(self.manuell(self.v1, weg='einschreiben', am=date(2028, 2, 11)))
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.versendet_von_id), ('versendet', self.user.pk))
        self.assertEqual(r.data['versandstand'], {'gesamt': 2, 'mit_pdf': 2, 'versendet': 2, 'zugegangen': 0})

    def test_versand_nach_erfasstem_zugang_400(self):
        # Seit W3 ist ein Zugang ohne Versand ueber die API nicht mehr erfassbar; der Guard bleibt fuer Bestandsdaten (Zugang direkt gesetzt) bestehen.
        MietBKMieterabrechnung.objects.filter(pk=self.ma().pk).update(zugang_am=date(2028, 2, 1), zugang_art='persoenlich')
        r = self.manuell(am=date(2028, 2, 5))
        self.assertEqual(r.status_code, 400)
        self.assertIn('nach dem erfassten Zugang', r.data['error'])
        self.ok(self.manuell(am=date(2028, 2, 1)))                                                      # am Zugangstag: gueltig
        self.assertEqual(self.faellig(), date(2028, 2, 1) + timedelta(days=30))                      # ein erfasster Zugang gilt als Bezug

    def test_kein_vermerk_fuer_stornierte_abrechnung(self):
        with self.captureOnCommitCallbacks(execute=True):
            verbuchung.storniere_abrechnung(self.abr.pk, self.user, 'Storno wegen Testfall')
        r = self.manuell()
        self.assertEqual((r.status_code, r.data['code']), (409, 'status'))


# ===========================================================================
# Test 14: Zugang erfassen
# ===========================================================================

class Test14ZugangTest(ZugangBasis):

    def setUp(self):
        super().setUp()
        self.ok(self.manuell())                                                                          # Brief am 10.02.2028 (Faelligkeit 15.03.2028)

    def test_erstsetzen_normaler_benutzer_ok_verschiebt_faelligkeit_und_protokolliert(self):
        self.assertEqual(self.faellig(), date(2028, 3, 15))
        r = self.ok(self.zugang(am=date(2028, 2, 20)))
        d = self.detail(r)
        self.assertEqual((d['zugang_am'], d['zugang_art']), ('2028-02-20', 'einschreiben'))
        self.assertEqual(r.data['versandstand']['zugegangen'], 1)
        ma = self.ma()
        self.assertEqual((ma.zugang_erfasst_von_id, ma.zugang_erfasst_am is not None), (self.user.pk, True))
        self.assertIn('Rückschein liegt vor', ma.zugang_nachweis)
        self.assertIn('Zugang am 20.02.2028', ma.zugang_nachweis)
        self.assertEqual(self.faellig(), date(2028, 2, 20) + timedelta(days=30))                       # 21.03.2028: nach hinten verschoben
        self.assertEqual(self.faellig(self.v1), date(2028, 2, 14))

    def test_zugang_nicht_vor_dem_versandtag_und_ohne_versand_409(self):
        r = self.zugang(am=date(2028, 2, 9))                                                            # vor dem Brief vom 10.02.
        self.assertEqual(r.status_code, 400)
        self.assertIn('vor dem Versand', r.data['error'])
        r = self.zugang(self.v1, am=date(2028, 2, 1), art='persoenlich', nachweis='Übergabe an den Mieter')   # V1 ist nicht versendet: W3 -> 409
        self.assertEqual((r.status_code, r.data['code']), (409, 'zugang_ohne_versand'))
        ma = self.ma(self.v1)
        self.assertEqual((ma.zugang_am, ma.zugang_art, ma.zugang_nachweis, ma.zugang_erfasst_von_id), (None, '', '', None))
        self.assertEqual(self.faellig(self.v1), date(2028, 2, 14))                                        # nichts verschoben

    def test_zugang_ohne_finales_pdf_409_vor_dem_versandcheck(self):
        QuerySet.update(MietBKMieterabrechnung.objects.filter(pk=self.ma(self.v1).pk), dokument=None)        # am Set-once-Guard vorbei (Bestandsdaten ohne PDF)
        r = self.zugang(self.v1, am=date(2028, 2, 20), art='persoenlich', nachweis='Übergabe an den Mieter')
        self.assertEqual((r.status_code, r.data['code']), (409, 'zugang_ohne_pdf'))
        self.assertIsNone(self.ma(self.v1).zugang_am)

    def test_service_zugang_ohne_versand_wirft_konflikt_mit_code(self):
        with self.assertRaises(versand.BKVersandKonflikt) as ctx:
            versand.erfasse_zugang(self.ma(self.v1).pk, self.user, zugang_am=date(2028, 2, 20), zugang_art='bote', nachweis='Boten-Quittung')
        self.assertEqual(ctx.exception.fehlercode, 'zugang_ohne_versand')

    def test_versand_manuell_dann_zugang_geht(self):
        self.ok(self.manuell(self.v1, weg='persoenlich', am=date(2028, 2, 1)))
        r = self.zugang(self.v1, am=date(2028, 2, 1), art='persoenlich', nachweis='Übergabe an den Mieter')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((self.ma(self.v1).zugang_art, self.ma(self.v1).zugang_am), ('persoenlich', date(2028, 2, 1)))

    def test_ungueltige_daten_400_nichts_geschrieben(self):
        for am in (HEUTE + timedelta(days=1), date(2028, 1, 14), date(2028, 2, 9)):                   # Zukunft / vor Abrechnungsdatum / vor Versand
            r = self.zugang(am=am)
            self.assertEqual(r.status_code, 400, am)
        ma = self.ma()
        self.assertEqual((ma.zugang_am, ma.zugang_art, ma.zugang_erfasst_von_id), (None, '', None))
        self.assertEqual(self.faellig(), date(2028, 3, 15))

    def test_erstsetzen_braucht_nachweis_und_nur_manuelle_art(self):
        self.assertEqual(self.zugang(nachweis='').status_code, 400)
        for art in ('email_vermutet', 'brief_vermutet', 'unbekannt', ''):
            self.assertEqual(self.zugang(art=art).status_code, 400, art)
        self.assertIsNone(self.ma().zugang_am)

    def test_aendern_normaler_benutzer_403_gleicher_wert_idempotent(self):
        self.ok(self.zugang(am=date(2028, 2, 20)))
        r = self.zugang(am=date(2028, 2, 25), nachweis='Korrektur wegen falschem Datum')
        self.assertEqual(r.status_code, 403, r.data)
        r = self.zugang(am=date(2028, 2, 20), art='bote', nachweis='Boten-Quittung liegt vor')        # andere Art = Aenderung
        self.assertEqual(r.status_code, 403)
        ma = self.ma()
        self.assertEqual((ma.zugang_am, ma.zugang_art), (date(2028, 2, 20), 'einschreiben'))
        nachweis_vorher = ma.zugang_nachweis
        self.ok(self.zugang(am=date(2028, 2, 20)))                                                       # unveraendert erneut gesendet: nichts zu tun
        self.assertEqual(self.ma().zugang_nachweis, nachweis_vorher)

    def test_superuser_aendern_braucht_nachweis_und_haengt_alten_wert_an(self):
        self.ok(self.zugang(am=date(2028, 2, 20)))
        for nachweis in ('', 'zu kurz'):
            r = self.zugang(am=date(2028, 2, 28), nachweis=nachweis, client=self.super_client)
            self.assertEqual(r.status_code, 400, nachweis)
        self.assertEqual(self.ma().zugang_am, date(2028, 2, 20))
        r = self.ok(self.zugang(am=date(2028, 2, 28), art='bote', nachweis='Botenprotokoll belegt späteren Zugang', client=self.super_client))
        ma = self.ma()
        self.assertEqual((ma.zugang_am, ma.zugang_art, ma.zugang_erfasst_von_id), (date(2028, 2, 28), 'bote', self.freigeber.pk))
        self.assertIn('20.02.2028', ma.zugang_nachweis)                                                  # der alte Wert bleibt erhalten
        self.assertIn('Rückschein liegt vor', ma.zugang_nachweis)                                        # ... samt altem Nachweis
        self.assertIn('Zugang geändert von 20.02.2028 (Einschreiben) auf 28.02.2028 (Bote)', ma.zugang_nachweis)
        self.assertIn('Botenprotokoll belegt späteren Zugang', ma.zugang_nachweis)
        self.assertEqual(self.detail(r)['zugang_am'], '2028-02-28')
        self.assertEqual(self.faellig(), date(2028, 2, 28) + timedelta(days=30))                        # spaeterer Zugang schiebt erneut

    def test_frueherer_zugang_verlegt_die_faelligkeit_nie_vor(self):
        self.ok(self.zugang(am=date(2028, 2, 20)))
        self.ok(self.zugang(am=date(2028, 2, 15), nachweis='Zugang war doch früher laut Quittung', client=self.super_client))
        self.assertEqual(self.ma().zugang_am, date(2028, 2, 15))
        self.assertEqual(self.faellig(), date(2028, 2, 20) + timedelta(days=30))

    def test_gewerbe_zugang_erfassbar_und_schiebt_dessen_faelligkeit(self):
        self.ok(self.manuell(self.v1, weg='brief', am=date(2028, 2, 10)))                               # W3: erst der vermerkte Versand
        r = self.zugang(self.v1, am=date(2028, 2, 20), art='sonstig', nachweis='E-Mail-Lesebestätigung des Mieters')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.faellig(self.v1), date(2028, 2, 20) + timedelta(days=30))
        self.assertEqual(self.faellig(self.v2), date(2028, 3, 15))                                       # anderer Mieter unberuehrt

    def test_unbekannte_id_404_und_ungueltige_id_400(self):
        import uuid
        self.assertEqual(self.client.post(f'{API}/mieterabrechnungen/{uuid.uuid4()}/zugang/', {'zugang_am': '2028-02-20', 'zugang_art': 'bote', 'nachweis': 'x'},
                                          format='json').status_code, 404)
        self.assertEqual(self.client.post(f'{API}/mieterabrechnungen/xyz/zugang/', {}, format='json').status_code, 400)

    def test_stornierte_abrechnung_409(self):
        with self.captureOnCommitCallbacks(execute=True):
            verbuchung.storniere_abrechnung(self.abr.pk, self.user, 'Storno wegen Testfall')
        r = self.zugang()
        self.assertEqual((r.status_code, r.data['code']), (409, 'status'))

    def test_service_nutzt_hindernisse_nicht_als_ausnahme(self):
        """Direktaufruf: ohne Benutzer ValidationError, Datum muss ein Datum sein (kein datetime)."""
        from django.core.exceptions import ValidationError
        ma = self.ma()
        with self.assertRaises(ValidationError):
            versand.erfasse_zugang(ma.pk, None, zugang_am=date(2028, 2, 20), zugang_art='bote', nachweis='x')
        with self.assertRaises(ValidationError):
            versand.erfasse_zugang(ma.pk, self.user, zugang_am=datetime(2028, 2, 20, 12, 0), zugang_art='bote', nachweis='Boten-Quittung')


# ===========================================================================
# Test 14: Zugangsvorschlag uebernehmen
# ===========================================================================

class ZugangVorschlagTest(ZugangBasis):

    def test_email_vorschlag_ist_der_versandtag_und_wird_erst_durch_uebernahme_gesetzt(self):
        r = self.ok(self.manuell(weg='email', am=date(2028, 2, 10)))
        d = self.detail(r)
        self.assertIsNone(d['zugang_am'])                                                                # nie automatisch
        self.assertEqual(d['zugang_vorschlag'], {'zugang_am': date(2028, 2, 10), 'zugang_art': 'email_vermutet', 'versandtag': date(2028, 2, 10), 'puffer_tage': 0,
                                                 'uebernehmbar': True})
        r = self.ok(self.uebernehmen(self.v2))
        d = self.detail(r)
        self.assertEqual((d['zugang_am'], d['zugang_art'], d['zugang_vorschlag']), ('2028-02-10', 'email_vermutet', None))
        ma = self.ma()
        self.assertEqual(ma.zugang_erfasst_von_id, self.user.pk)
        self.assertIn('Vermuteter Zugang am 10.02.2028', ma.zugang_nachweis)
        self.assertEqual(self.faellig(), date(2028, 2, 10) + timedelta(days=30))                       # ueber 14.02. hinaus; unveraendert zur Versandfaelligkeit
        self.assertEqual(r.data['versandstand']['zugegangen'], 1)

    def test_brief_vorschlag_ist_versandtag_plus_vier_tage(self):
        self.ok(self.manuell(weg='brief', am=date(2028, 2, 10)))
        v = self.detail(self.client.get(f'{API}/abrechnungen/{self.abr.pk}/'))['zugang_vorschlag']
        self.assertEqual((v['zugang_am'], v['zugang_art'], v['puffer_tage']), (date(2028, 2, 14), 'brief_vermutet', 4))
        d = self.detail(self.ok(self.uebernehmen(self.v2)))
        self.assertEqual((d['zugang_am'], d['zugang_art']), ('2028-02-14', 'brief_vermutet'))
        self.assertEqual(self.faellig(), date(2028, 2, 14) + timedelta(days=30))

    def test_vorschlag_in_der_zukunft_400_nichts_gesetzt(self):
        self.ok(self.manuell(weg='brief', am=date(2028, 2, 10)))
        self.heute.return_value = date(2028, 2, 13)                                                      # Versand + 4 = 14.02. > heute
        self.assertFalse(self.detail(self.client.get(f'{API}/abrechnungen/{self.abr.pk}/'))['zugang_vorschlag']['uebernehmbar'])
        r = self.uebernehmen(self.v2)
        self.assertEqual(r.status_code, 400, r.data)
        self.assertEqual({h['code'] for h in r.data['hindernisse']}, {'zugang_vorschlag_in_zukunft'})
        self.assertIsNone(self.ma().zugang_am)
        self.heute.return_value = date(2028, 2, 14)
        self.ok(self.uebernehmen(self.v2))                                                               # am Tag selbst moeglich

    def test_alles_oder_nichts_und_ids_pflicht(self):
        self.ok(self.manuell(self.v2, weg='email', am=date(2028, 2, 10)))                               # V1: kein Versand -> kein Vorschlag
        r = self.uebernehmen(self.v2, self.v1)
        self.assertEqual(r.status_code, 400)
        self.assertEqual([h['code'] for h in r.data['hindernisse']], ['zugang_ohne_versand'])             # W3: ohne vermerkten Versand kein Zugang
        self.assertIsNone(self.ma(self.v2).zugang_am)                                                    # auch der gueltige Mieter bleibt unberuehrt
        self.assertEqual(self.uebernehmen().status_code, 400)                                            # ohne ids: kein Massenlauf
        self.assertEqual(self.client.post(self.url(self.abr, 'zugang-uebernehmen'), {'mieterabrechnung_ids': []}, format='json').status_code, 400)

    def test_uebernahme_ohne_pdf_hindernis_zugang_ohne_pdf(self):
        self.ok(self.manuell(self.v2, weg='email', am=date(2028, 2, 10)))
        QuerySet.update(MietBKMieterabrechnung.objects.filter(pk=self.ma(self.v2).pk), dokument=None)        # am Set-once-Guard vorbei (Bestandsdaten ohne PDF)
        r = self.uebernehmen(self.v2)
        self.assertEqual(r.status_code, 400)
        self.assertEqual([h['code'] for h in r.data['hindernisse']], ['zugang_ohne_pdf'])
        self.assertIsNone(self.ma(self.v2).zugang_am)

    def test_fremde_ids_400(self):
        import uuid
        r = self.client.post(self.url(self.abr, 'zugang-uebernehmen'), {'mieterabrechnung_ids': [str(uuid.uuid4())]}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_kein_vorschlag_bei_anderem_weg_oder_vorhandenem_zugang(self):
        self.ok(self.manuell(weg='persoenlich', am=date(2028, 2, 10)))
        self.assertIsNone(self.detail(self.client.get(f'{API}/abrechnungen/{self.abr.pk}/'))['zugang_vorschlag'])
        self.assertEqual(self.uebernehmen(self.v2).status_code, 400)
        self.ok(self.manuell(self.v1, weg='email', am=date(2028, 2, 10)))
        self.ok(self.zugang(self.v1, am=date(2028, 2, 12), art='sonstig', nachweis='Lesebestätigung des Mieters'))
        self.assertIsNone(self.detail(self.client.get(f'{API}/abrechnungen/{self.abr.pk}/'), self.v1)['zugang_vorschlag'])
        self.assertEqual(self.uebernehmen(self.v1).status_code, 400)

    def test_systemversand_email_setzt_den_zugang_nicht_von_selbst(self):
        self.mail_mieter(self.v2.mieter)
        self.vorbereiten(self.abr, self.v2)
        wann = timezone.make_aware(datetime(2028, 2, 10, 10, 0))
        with mock.patch.object(timezone, 'now', return_value=wann):
            self.assertEqual(self.versenden(self.abr, self.v2).status_code, 202)
        ma = self.ma()
        self.assertEqual((ma.versandweg, ma.zugang_am, ma.zugang_art), ('email', None, ''))
        d = self.detail(self.client.get(f'{API}/abrechnungen/{self.abr.pk}/'))
        self.assertEqual((d['zugang_vorschlag']['zugang_am'], d['zugang_vorschlag']['zugang_art']), (date(2028, 2, 10), 'email_vermutet'))
        self.ok(self.uebernehmen(self.v2))
        self.assertEqual((self.ma().zugang_am, self.ma().zugang_art), (date(2028, 2, 10), 'email_vermutet'))


# ===========================================================================
# Test 15: Fristampel
# ===========================================================================

class Test15FristampelTest(ZugangBasis):

    def ampel(self, vertrag=None, heute=HEUTE):
        return versand.fristampel(self.ma(vertrag), heute)

    def test_wohnraum_zugang_in_der_frist_gruen_danach_rot(self):
        self.heute.return_value = FRIST + timedelta(days=5)
        self.ok(self.manuell(weg='persoenlich', am=date(2028, 2, 10)))                                  # W3: Zugang nur nach vermerktem Versand
        r = self.ok(self.zugang(am=FRIST, art='persoenlich', nachweis='Übergabe gegen Unterschrift'))
        self.assertEqual({k: self.detail(r)['fristampel'][k] for k in ('zustand', 'code')}, {'zustand': 'gruen', 'code': 'zugang_fristgerecht'})
        r = self.ok(self.zugang(am=FRIST + timedelta(days=1), nachweis='Rückschein belegt Zugang erst im Januar', client=self.super_client))
        a = self.detail(r)['fristampel']
        self.assertEqual((a['zustand'], a['code']), ('rot', 'zugang_nach_frist'))
        self.assertEqual(self.ma().zugang_am, FRIST + timedelta(days=1))                                 # nur Warnung: keine automatische Folge (N64)
        self.assertEqual((r.data['fristampel']['zustand'], r.data['fristampel']['code']), ('rot', 'zugang_nach_frist'))      # Kopf = schlechtester Zustand

    def test_ohne_zugang_stufen(self):
        erwartet = [
            (date(2028, 11, 30), 'gruen', 'frist_offen'),            # 31 Tage
            (date(2028, 12, 1), 'gelb', 'frist_naht'),               # 30 Tage
            (date(2028, 12, 16), 'gelb', 'frist_naht'),              # 15 Tage
            (date(2028, 12, 17), 'rot', 'frist_knapp'),              # 14 Tage
            (FRIST - timedelta(days=10), 'rot', 'frist_knapp'),
            (FRIST, 'rot', 'frist_knapp'),                           # letzter Tag
            (FRIST + timedelta(days=1), 'rot', 'frist_abgelaufen'),
        ]
        for heute, zustand, code in erwartet:
            a = self.ampel(heute=heute)
            self.assertEqual((a['zustand'], a['code']), (zustand, code), heute)
            self.assertEqual(a['frist_bis'], FRIST)
            self.assertEqual(a['tage_bis_frist'], (FRIST - heute).days)

    def test_zehn_tage_vor_fristende_ueber_die_api_frist_knapp(self):
        self.heute.return_value = FRIST - timedelta(days=10)
        d = self.detail(self.client.get(f'{API}/abrechnungen/{self.abr.pk}/'))
        self.assertEqual((d['fristampel']['zustand'], d['fristampel']['code']), ('rot', 'frist_knapp'))

    def test_gewerbe_nur_info(self):
        for heute in (HEUTE, FRIST + timedelta(days=30)):
            a = self.ampel(self.v1, heute)
            self.assertEqual((a['zustand'], a['code']), ('info', 'keine_ausschlussfrist'), heute)

    def test_leere_mietverhaeltnisart_gilt_wie_wohnraum(self):
        ma = self.ma()
        ma.mietverhaeltnis_art = ''                                                                      # nur im Speicher (N29: leer = Wohnraum)
        self.assertEqual(versand.fristampel(ma, FRIST)['zustand'], 'rot')

    def test_nachzahlung_hat_eine_aktive_ampel_gegenprobe(self):
        self.assertEqual((self.ampel()['zustand'], self.ampel()['code']), ('gruen', 'frist_offen'))              # 305 Tage vor Fristende

    def test_kopf_zeigt_den_schlechtesten_zustand(self):
        self.heute.return_value = FRIST - timedelta(days=20)
        d = self.client.get(f'{API}/abrechnungen/{self.abr.pk}/').data
        self.assertEqual([m['fristampel']['zustand'] for m in d['mieterabrechnungen'] if m['mietvertrag'] == self.v1.pk], ['info'])
        self.assertEqual((d['fristampel']['zustand'], d['fristampel']['code']), ('gelb', 'frist_naht'))
        ma = self.ma(self.v1)
        self.assertEqual(versand.fristampel_abrechnung(self.abr, [ma, self.ma()], FRIST - timedelta(days=20))['zustand'], 'gelb')
        self.assertEqual(versand.fristampel_abrechnung(self.abr, [], HEUTE)['zustand'], 'keine')

    def test_warnung_zugang_vor_frist_unsicher_entfaellt_mit_erfasstem_zugang(self):
        self.heute.return_value = date(2028, 12, 30)                                                     # + 4 Tage > frist_bis
        v = self.vorschau(self.abr)
        self.assertIn('zugang_vor_frist_unsicher', self.codes(self.zeile(v, self.v2)['warnungen']))
        self.ok(self.manuell(weg='persoenlich', am=date(2028, 2, 10)))                                  # W3: Zugang nur nach vermerktem Versand
        self.ok(self.zugang(am=date(2028, 12, 1), art='persoenlich', nachweis='Übergabe gegen Unterschrift'))
        v = self.vorschau(self.abr)
        self.assertNotIn('zugang_vor_frist_unsicher', self.codes(self.zeile(v, self.v2)['warnungen']))
        z = self.zeile(v, self.v2)
        self.assertEqual((z['zugang_am'], z['zugang_art'], z['fristampel']['zustand']), ('2028-12-01', 'persoenlich', 'gruen'))            # Vorschau ist JSON-Text
        self.assertEqual(v['versandstand']['zugegangen'], 1)

    def test_leere_art_bekommt_die_warnung_wie_wohnraum(self):
        """N29: eine leere ``mietverhaeltnis_art`` (nicht bestaetigt) gilt fuer die Frist wie Wohnraum - auch fuer die Warnung."""
        ma = self.ma()
        ma.mietverhaeltnis_art = ''
        self.heute.return_value = date(2028, 12, 30)
        w = versand._warnungen_mieter(ma, ma.abrechnung.objekt, None, date(2028, 12, 30))
        self.assertIn('zugang_vor_frist_unsicher', {e['code'] for e in w})


class Test15ErstattungTest(ZugangBasis):
    """Erstattung (V1 -178,50 / V2 -70): keine Nachzahlung, also keine rote Ampel - auch nach Fristende."""

    def setUp(self):
        super(ZugangBasis, self).setUp()
        self.abr = self.mit_pdf(kosten_netto='1050.00', kosten_ust='199.50', v2_alt='1319.50')
        self.heute.return_value = HEUTE

    def test_keine_ampel_bei_erstattung(self):
        for vertrag in (self.v1, self.v2):
            a = versand.fristampel(MietBKMieterabrechnung.objects.select_related('abrechnung').get(abrechnung=self.abr, mietvertrag=vertrag), FRIST + timedelta(days=30))
            self.assertEqual((a['zustand'], a['code']), ('keine', 'keine_nachzahlung'))
        self.assertEqual(versand.fristampel_abrechnung(self.abr, None, FRIST + timedelta(days=30))['zustand'], 'keine')

    def test_zugang_bei_erstattung_erfassbar_ohne_wirkung_auf_buchungen(self):
        self.ok(self.manuell(self.v2, weg='persoenlich', am=date(2028, 2, 10)))                         # W3: Zugang nur nach vermerktem Versand
        r = self.zugang(self.v2, am=date(2028, 2, 20), art='persoenlich', nachweis='Übergabe gegen Unterschrift')
        self.assertEqual(r.status_code, 200, r.data)
        ma = self.ma()
        self.assertEqual((ma.zugang_am, ma.sollstellung_id), (date(2028, 2, 20), None))


class FristampelNichtVerbuchtTest(VerbuchungsBasis):
    """Vor dem Verbuchen ist die Ampel nicht anwendbar."""

    def test_berechnete_abrechnung_keine_ampel(self):
        abr = self.version1()
        self.assertEqual(versand.fristampel_abrechnung(abr, None, date(2028, 12, 20))['zustand'], 'keine')
        for z in abr.mieterabrechnungen.select_related('abrechnung'):
            self.assertEqual(versand.fristampel(z, date(2028, 12, 20))['code'], 'nicht_aktiv')


# ===========================================================================
# Schalter / harte Code-Sperre
# ===========================================================================

class SchalterZugangTest(ZugangBasis):

    def post_alle(self):
        ma = self.ma()
        return [
            ('versand-manuell', self.client.post(f'{API}/mieterabrechnungen/{ma.pk}/versand-manuell/',
                                                 {'versandweg': 'brief', 'versendet_am': '2028-02-10', 'nachweis': 'Beleg'}, format='json')),
            ('zugang', self.client.post(f'{API}/mieterabrechnungen/{ma.pk}/zugang/', {'zugang_am': '2028-02-10', 'zugang_art': 'bote', 'nachweis': 'Beleg'}, format='json')),
            ('zugang-uebernehmen', self.client.post(self.url(self.abr, 'zugang-uebernehmen'), {'mieterabrechnung_ids': [str(ma.pk)]}, format='json')),
        ]

    def pruefe_gesperrt(self):
        for name, r in self.post_alle():
            self.assertEqual((r.status_code, r.data['code']), (409, 'schalter_aus'), name)
        ma = self.ma()
        self.assertEqual((ma.versandweg, ma.versendet_am, ma.zugang_am, ma.zugang_nachweis), ('', None, None, ''))
        self.assertEqual(self.faellig(), date(2028, 2, 14))

    def test_schalter_aus_409(self):
        with override_settings(MIET_BK_ABRECHNUNG_AKTIV=False):
            self.pruefe_gesperrt()
            self.assertEqual(self.client.get(self.url(self.abr, 'versandvorschau')).status_code, 200)       # lesend bleibt

    def test_code_sperre_409_auch_mit_schalter_ein(self):
        with mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            self.pruefe_gesperrt()

    def test_lesende_felder_ohne_schalter_vorhanden(self):
        with override_settings(MIET_BK_ABRECHNUNG_AKTIV=False), mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            r = self.client.get(f'{API}/abrechnungen/{self.abr.pk}/')
        self.assertEqual(r.status_code, 200)
        d = self.detail(r)
        for feld in ('zugang_am', 'zugang_art', 'zugang_vorschlag', 'fristampel'):
            self.assertIn(feld, d)
        self.assertEqual(set(r.data['versandstand']), {'gesamt', 'mit_pdf', 'versendet', 'zugegangen'})
        self.assertIn('fristampel', r.data)


class OhneFreigabeZugangTest(VerbuchungsBasis):
    """Ohne den zentralen Patch der Code-Sperre (nur der Schalter ist EIN): alle schreibenden Zugang-/Versand-Endpunkte liefern 409 ``schalter_aus``."""

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=True)
    def test_ohne_patch_409_schalter_aus(self):
        abr = self.version1()
        self.assertFalse(verbuchung._FOLGESTELLEN_6C4_FERTIG)
        ma = abr.mieterabrechnungen.first()
        antworten = [
            self.client.post(f'{API}/mieterabrechnungen/{ma.pk}/versand-manuell/', {'versandweg': 'bote', 'versendet_am': '2028-01-20', 'nachweis': 'Beleg'}, format='json'),
            self.client.post(f'{API}/mieterabrechnungen/{ma.pk}/zugang/', {'zugang_am': '2028-01-20', 'zugang_art': 'bote', 'nachweis': 'Beleg'}, format='json'),
            self.client.post(f'{API}/abrechnungen/{abr.pk}/zugang-uebernehmen/', {'mieterabrechnung_ids': [str(ma.pk)]}, format='json'),
        ]
        for r in antworten:
            self.assertEqual((r.status_code, r.data['code']), (409, 'schalter_aus'))
        ma.refresh_from_db()
        self.assertEqual((ma.versandweg, ma.zugang_am), ('', None))


# ===========================================================================
# Test 7: Set-once bleibt, Zugangsfelder erlaubt
# ===========================================================================

class Test7SetOnceZugangTest(ZugangBasis):

    def test_zugang_felder_nach_verbucht_erlaubt_set_once_felder_bleiben_gesperrt(self):
        ma = self.ma()
        self.assertEqual(
            service.MIETERABRECHNUNG_ERLAUBT_NACH_VERBUCHT,
            {'dokument', 'versandweg', 'versendet_am', 'zugang_am', 'zugang_art', 'zugang_nachweis', 'zugang_erfasst_von', 'zugang_erfasst_am'})
        ma.zugang_am, ma.zugang_art, ma.zugang_nachweis = date(2028, 2, 1), 'bote', 'Boten-Quittung'
        ma.zugang_erfasst_von, ma.zugang_erfasst_am = self.user, timezone.now()
        ma.save(update_fields=['zugang_am', 'zugang_art', 'zugang_nachweis', 'zugang_erfasst_von', 'zugang_erfasst_am'])
        MietBKMieterabrechnung.objects.filter(pk=ma.pk).update(zugang_am=date(2028, 2, 2), zugang_nachweis='Boten-Quittung (korrigiert)')
        frisch = self.ma()
        self.assertEqual((frisch.zugang_am, frisch.zugang_art, frisch.zugang_nachweis), (date(2028, 2, 2), 'bote', 'Boten-Quittung (korrigiert)'))
        # set-once bleibt: Dokument/Versandweg/Versandzeitpunkt nur von leer auf einen Wert
        frisch.versandweg, frisch.versendet_am = 'brief', timezone.now()
        frisch.save(update_fields=['versandweg', 'versendet_am'])
        frisch = self.ma()
        frisch.versandweg = 'email'
        with self.assertRaises(service.BKAbrechnungKonflikt):
            frisch.save(update_fields=['versandweg'])
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKMieterabrechnung.objects.filter(pk=frisch.pk).update(versendet_am=None, versandweg='')
        # andere Felder bleiben gesperrt
        frisch = self.ma()
        frisch.kosten_netto += 1
        with self.assertRaises(service.BKAbrechnungKonflikt):
            frisch.save()

    def test_in_versendeter_und_stornierter_abrechnung(self):
        self.ok(self.manuell(self.v2))
        self.ok(self.manuell(self.v1, am=date(2028, 2, 11)))
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.status, 'versendet')
        ma = self.ma()
        MietBKMieterabrechnung.objects.filter(pk=ma.pk).update(zugang_am=date(2028, 2, 20), zugang_art='bote')          # versendet: erlaubt
        with self.captureOnCommitCallbacks(execute=True):
            verbuchung.storniere_abrechnung(self.abr.pk, self.user, 'Storno wegen Testfall')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKMieterabrechnung.objects.filter(pk=ma.pk).update(zugang_nachweis='nachtraeglich')                     # storniert: nichts mehr


# ===========================================================================
# Test 22: DB-Checks und Migration 0094
# ===========================================================================

class Test22ChecksTest(ZugangBasis):

    def verletzt(self, **felder):
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietBKMieterabrechnung.objects.filter(pk=self.ma().pk).update(**felder)

    def test_zugang_datum_und_art_nur_zusammen(self):
        self.verletzt(zugang_am=date(2028, 2, 1))                                                       # Datum ohne Art
        self.verletzt(zugang_art='bote')                                                                # Art ohne Datum
        MietBKMieterabrechnung.objects.filter(pk=self.ma().pk).update(zugang_am=date(2028, 2, 1), zugang_art='bote')
        self.assertEqual(self.ma().zugang_art, 'bote')
        self.verletzt(zugang_art='')                                                                    # Datum ohne Art (Rueckweg)
        self.verletzt(zugang_am=None)                                                                   # Art ohne Datum

    def test_versandweg_und_zeitpunkt_nur_zusammen_und_aus_der_liste(self):
        self.verletzt(versandweg='brief')                                                               # Weg ohne Zeitpunkt
        self.verletzt(versendet_am=timezone.now())                                                      # Zeitpunkt ohne Weg
        self.verletzt(versandweg='post', versendet_am=timezone.now())                                   # Weg nicht in der Liste
        for weg, _ in MietBKMieterabrechnung.VERSANDWEG_CHOICES:
            self.assertIn(weg, versand.VERSANDWEGE)
        MietBKMieterabrechnung.objects.filter(pk=self.ma().pk).update(versandweg='einschreiben', versendet_am=timezone.now())
        self.assertEqual(self.ma().versandweg, 'einschreiben')

    def test_constraints_und_choices_im_modell(self):
        namen = {c.name for c in MietBKMieterabrechnung._meta.constraints}
        self.assertLessEqual({'ck_miet_bk_mabr_zugang_art', 'ck_miet_bk_mabr_versand_vollst', 'ck_miet_bk_mabr_versandweg'}, namen)
        self.assertEqual([w for w, _ in MietBKMieterabrechnung.VERSANDWEG_CHOICES], ['email', 'brief', 'persoenlich', 'bote', 'einschreiben', 'sonstig'])
        self.assertEqual([a for a, _ in MietBKMieterabrechnung.ZUGANG_ART_CHOICES],
                         ['email_vermutet', 'brief_vermutet', 'einschreiben', 'bote', 'persoenlich', 'sonstig'])


def _leaf():
    return MigrationExecutor(connection).loader.graph.leaf_nodes()


def _constraints():
    with connection.cursor() as cursor:
        return set(connection.introspection.get_constraints(cursor, 'buchhaltung_mietbkmieterabrechnung'))


class Migration0094Test(_MigrationsBasis):
    """0094 wirklich zurueck und wieder vor (TransactionTestCase): Bestands-Guard vorwaerts, Rueckbau-Guard rueckwaerts, Checks danach."""

    def setUp(self):
        super().setUp()
        self.baue_abrechnung('990994')
        self.zeile = self.baue_mieterabrechnung('1')
        self.pk = self.zeile.pk

    def roh(self, sql, *params):
        with connection.cursor() as cursor:
            cursor.execute(sql, params)

    def test_rueckwaerts_und_vorwaerts_ohne_zugangsdaten_checks_greifen(self):
        self.assertIn('zugang_art', _spalten('buchhaltung_mietbkmieterabrechnung'))
        _migriere(VOR_0094)
        self.assertFalse({'zugang_art', 'zugang_nachweis', 'zugang_erfasst_von_id', 'zugang_erfasst_am'} & _spalten('buchhaltung_mietbkmieterabrechnung'))
        self.assertFalse({'ck_miet_bk_mabr_zugang_art', 'ck_miet_bk_mabr_versand_vollst', 'ck_miet_bk_mabr_versandweg'} & _constraints())
        _migriere(_leaf())
        self.assertTrue({'ck_miet_bk_mabr_zugang_art', 'ck_miet_bk_mabr_versand_vollst', 'ck_miet_bk_mabr_versandweg'} <= _constraints())
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietBKMieterabrechnung.objects.filter(pk=self.pk).update(versandweg='post', versendet_am=timezone.now())

    def test_vorwaerts_guard_bricht_bei_verletzenden_bestandsdaten_ab_und_aendert_nichts(self):
        _migriere(VOR_0094)
        tabelle = 'buchhaltung_mietbkmieterabrechnung'
        for sql in (f"UPDATE {tabelle} SET versandweg = 'post', versendet_am = now() WHERE id = %s",          # unbekannter Weg
                    f"UPDATE {tabelle} SET versandweg = 'email' WHERE id = %s",                               # Weg ohne Zeitpunkt
                    f"UPDATE {tabelle} SET versendet_am = now() WHERE id = %s",                               # Zeitpunkt ohne Weg
                    f"UPDATE {tabelle} SET zugang_am = '2028-02-01' WHERE id = %s"):                           # Zugang ohne Art
            self.roh(sql, self.pk)
            with self.assertRaisesMessage(RuntimeError, 'Migration 0094 kann nicht angewendet werden'):
                _migriere(_leaf())
            self.assertNotIn('zugang_art', _spalten(tabelle))                                                  # nichts geschrieben, Schema unveraendert
            self.assertTrue(MietBKMieterabrechnung.objects.filter(pk=self.pk).values_list('versandweg', flat=True).exists())
            self.roh(f"UPDATE {tabelle} SET versandweg = '', versendet_am = NULL, zugang_am = NULL WHERE id = %s", self.pk)
        _migriere(_leaf())                                                                                   # bereinigt: laeuft
        self.assertIn('zugang_art', _spalten(tabelle))

    def test_vorwaerts_guard_direkt_ohne_verletzer_kein_fehler(self):
        MIG_94.pruefe_bestand_vor_checks(django_apps, None)

    def test_rueckwaerts_guard_bricht_bei_zugangsangaben_ab(self):
        tabelle = 'buchhaltung_mietbkmieterabrechnung'
        MietBKMieterabrechnung.objects.filter(pk=self.pk).update(zugang_am=date(2028, 2, 1), zugang_art='bote', zugang_nachweis='Boten-Quittung')
        with self.assertRaisesMessage(RuntimeError, 'kann nicht zurückgenommen werden'):
            _migriere(VOR_0094)
        self.assertIn('zugang_art', _spalten(tabelle))
        self.assertEqual(MietBKMieterabrechnung.objects.get(pk=self.pk).zugang_nachweis, 'Boten-Quittung')
        MietBKMieterabrechnung.objects.filter(pk=self.pk).update(zugang_am=None, zugang_art='', zugang_nachweis='')
        _migriere(VOR_0094)
        self.assertNotIn('zugang_art', _spalten(tabelle))
        _migriere(_leaf())

    def test_rueckwaerts_guard_bricht_auch_bei_nachweis_oder_erfasser_ab(self):
        for felder in ({'zugang_nachweis': 'Versand per Einschreiben vermerkt'}, {'zugang_erfasst_von': self.user}):
            MietBKMieterabrechnung.objects.filter(pk=self.pk).update(**felder)
            with self.assertRaisesMessage(RuntimeError, 'kann nicht zurückgenommen werden'):
                MIG_94.pruefe_rueckbau_ohne_zugangsangaben(django_apps, None)
            MietBKMieterabrechnung.objects.filter(pk=self.pk).update(zugang_nachweis='', zugang_erfasst_von=None)
        MIG_94.pruefe_rueckbau_ohne_zugangsangaben(django_apps, None)
