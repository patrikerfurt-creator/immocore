"""Phase 6c-2: Verbuchen - Status, Idempotenz, veraltete Pruefsumme, Schalter, Hindernisse (E5, Wirtschaftsjahr, Konten, Mieterkonto, Datum), Frist, Atomaritaet.

Service-Ebene (REST: ``test_bk_verbuchen_api``). Hindernisse kommen als ``BKAbrechnungHindernisse`` (REST 400) VOR dem ersten Schreiben; Zustandskonflikte als
``BKAbrechnungKonflikt``-Unterklassen mit ``fehlercode`` (REST 409).
"""
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import SimpleTestCase, override_settings

from apps.buchhaltung.models import Buchung, MietBKAbrechnung, MietBKMieterabrechnung, MietSollstellung, MietZahlung, UStVoranmeldung
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services import miet_zahlung_service as zahlung_service
from apps.buchhaltung.services.bk_abrechnung_service import BKAbrechnungKonflikt, BKVerbuchungGesperrt
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_verbuchen_basis import D1, V2_ALT_GS, VerbuchenBasis
from apps.konten.models import Konto, Personenkonto
from apps.konten.services import kontenrahmen_miete_nachziehen
from apps.objekte.models import Wirtschaftsjahr


def nichts_gebucht(test):
    """Hilfsbehauptung: weder Sollstellung noch Gutschrift noch BK-Buchung."""
    test.assertEqual((MietSollstellung.objects.count(), MietZahlung.objects.count()), (0, 0))
    test.assertFalse(Buchung.objects.filter(buchungsart__nr__in=('017', '018')).exists())


class StatusUndIdempotenzTest(VerbuchenBasis):

    def pruefe_status_konflikt(self, abr):
        abr.refresh_from_db()
        with self.assertRaises(BKAbrechnungKonflikt) as ctx:
            self.verbuche(abr)
        self.assertEqual(ctx.exception.fehlercode, 'status')
        nichts_gebucht(self)

    def test_entwurf_409_status(self):
        abr = self.szenario()
        berechnung.nehme_pruefung_zurueck(abr, self.user)
        berechnung.setze_zurueck(abr, self.user)
        self.pruefe_status_konflikt(abr)

    def test_berechnet_409_status(self):
        abr = self.szenario()
        berechnung.nehme_pruefung_zurueck(abr, self.user)
        self.pruefe_status_konflikt(abr)

    def test_versendet_storniert_ersetzt_409_status(self):
        abr = self.szenario()
        for status in ('versendet', 'storniert', 'ersetzt'):
            with self.subTest(status=status):
                self.setze_fest(abr, status)                      # Status am Guard vorbei (Testaufbau)
                self.pruefe_status_konflikt(abr)

    def test_zweiter_aufruf_mit_gleicher_pruefsumme_ist_idempotent(self):
        abr = self.szenario()
        erste = self.verbuche(abr)
        sollstellungen, buchungen = MietSollstellung.objects.count(), Buchung.objects.count()
        zweite = self.verbuche(abr)
        self.assertEqual((erste.pk, zweite.status, zweite.abrechnungsdatum), (zweite.pk, 'verbucht', D1))
        self.assertEqual((MietSollstellung.objects.count(), Buchung.objects.count()), (sollstellungen, buchungen))

    def test_verbucht_mit_anderer_pruefsumme_409(self):
        abr = self.szenario()
        self.verbuche(abr)
        with self.assertRaises(BKAbrechnungKonflikt) as ctx:
            self.verbuche(abr, hash_='f' * 64)
        self.assertEqual(ctx.exception.fehlercode, 'status')

    def test_falscher_eingabe_hash_ist_veraltet(self):
        abr = self.szenario()
        with self.assertRaises(berechnung.BKAbrechnungVeraltet) as ctx:
            self.verbuche(abr, hash_='0' * 64)
        self.assertEqual(ctx.exception.fehlercode, 'veraltet')
        abr.refresh_from_db()
        self.assertEqual(abr.status, 'geprueft')
        nichts_gebucht(self)

    def test_leerer_hash_ist_veraltet(self):
        abr = self.szenario()
        with self.assertRaises(berechnung.BKAbrechnungVeraltet):
            self.verbuche(abr, hash_='')
        nichts_gebucht(self)

    def test_nach_pruefung_storniertes_vorauszahlung_macht_die_vorschau_veraltet(self):
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.filter(pk=self.v1.pk).update(nebenkosten_vorauszahlung=D('100.00'))
        self.v1.refresh_from_db()
        vz = self.vorauszahlungen_stellen(self.v1, 1, 12)
        abr = self.szenario(v1_alt=None)                      # V1: 1400 - 12 x 100 = 200 netto aus echten Vorauszahlungen
        storniere_miet_sollstellung(vz[5], self.user, 'Fehlbuchung')       # noch 'geprueft': der Guard greift erst ab verbuchter Abrechnung
        with self.assertRaises(berechnung.BKAbrechnungVeraltet) as ctx:
            self.verbuche(abr)
        self.assertEqual(ctx.exception.fehlercode, 'veraltet')
        nichts_gebucht_bk = MietSollstellung.objects.filter(typ='bk_abrechnung').count()
        self.assertEqual(nichts_gebucht_bk, 0)

    def test_buchung_auf_kostenkonto_nach_pruefung_ist_kosten_veraltet(self):
        abr = self.szenario()
        self.buche('50100', '100.00', date(2027, 3, 1))
        with self.assertRaises(berechnung.BKAbrechnungKostenVeraltet) as ctx:
            self.verbuche(abr)
        self.assertEqual(ctx.exception.fehlercode, 'kosten_veraltet')
        nichts_gebucht(self)

    def test_kosten_nie_ermittelt(self):
        abr = self.szenario()
        MietBKAbrechnung.objects.filter(pk=abr.pk).update(kostenbasis_hash='')
        with self.assertRaises(berechnung.BKAbrechnungKostenVeraltet) as ctx:
            self.verbuche(abr)
        self.assertEqual(ctx.exception.fehlercode, 'kosten_nicht_ermittelt')

    def test_kein_benutzer(self):
        abr = self.szenario()
        with self.assertRaises(ValidationError):
            verbuchung.verbuche_abrechnung(abr.pk, None, abr.vorschau_hash, D1)

    def test_unbekannte_abrechnung(self):
        from uuid import uuid4
        with self.assertRaises(ValidationError):
            verbuchung.verbuche_abrechnung(uuid4(), self.user, 'a' * 64, D1)

    def test_vorschau_hash_bleibt_nach_dem_verbuchen_unveraendert(self):
        abr = self.szenario()
        vorher = abr.vorschau_hash
        self.verbuche(abr)
        abr.refresh_from_db()
        self.assertEqual(abr.vorschau_hash, vorher)

    def test_kopf_und_mieterabrechnung_sind_danach_festgeschrieben(self):
        from apps.buchhaltung.services.bk_abrechnung_service import BKAbrechnungKonflikt as Konflikt
        abr = self.szenario()
        self.verbuche(abr)
        m = self.mieter(abr, self.v1)
        m.kosten_netto = D('1.00')
        with self.assertRaises(Konflikt):
            m.save(update_fields=['kosten_netto'])
        abr.refresh_from_db()
        abr.summe_kosten = D('1.00')
        with self.assertRaises(Konflikt):
            abr.save(update_fields=['summe_kosten'])


class SchalterTest(VerbuchenBasis):

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=False, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_beide_aus_verbuchen_409_vorschau_berechnen_pruefen_gehen(self):
        abr = self.szenario()                                           # Berechnen und Pruefen laufen ohne Schalter
        vorschau = verbuchung.verbuchungsvorschau(abr)
        self.assertEqual((vorschau['schalter']['aktiv'], vorschau['schalter']['frei'], vorschau['verbuchbar']), (False, False, False))
        with self.assertRaises(BKVerbuchungGesperrt) as ctx:
            self.verbuche(abr)
        self.assertEqual((ctx.exception.fehlercode, isinstance(ctx.exception, BKAbrechnungKonflikt)), ('schalter_aus', True))
        abr.refresh_from_db()
        self.assertEqual(abr.status, 'geprueft')
        nichts_gebucht(self)

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_nur_aktiv_steuerpflichtige_mieterabrechnung_409_ust_schalter_aus(self):
        abr = self.szenario()                                           # V1 steuerpflichtig mit 238
        with self.assertRaises(BKVerbuchungGesperrt) as ctx:
            self.verbuche(abr)
        self.assertEqual(ctx.exception.fehlercode, 'ust_schalter_aus')
        nichts_gebucht(self)
        self.assertFalse(verbuchung.verbuchungsvorschau(abr)['verbuchbar'])

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_nur_aktiv_steuerfreie_abrechnung_geht(self):
        abr = self.szenario('1200.00', '228.00', v2_alt='1248.00')      # V1 genau 0 (steuerpflichtig, aber kein Betrag), V2 steuerfrei 180
        self.assertEqual(self.mieter(abr, self.v1).buchung_brutto, D('0.00'))
        self.verbuche(abr)
        self.assertEqual(MietSollstellung.objects.get().summe_brutto, D('180.00'))

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=False, MIET_BK_ABRECHNUNG_UST_AKTIV=True)
    def test_ust_schalter_allein_reicht_nicht(self):
        abr = self.szenario()
        with self.assertRaises(BKVerbuchungGesperrt) as ctx:
            self.verbuche(abr)
        self.assertEqual(ctx.exception.fehlercode, 'schalter_aus')

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=False, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_status_wird_vor_dem_schalter_geprueft(self):
        abr = self.szenario()
        self.setze_fest(abr, 'storniert')
        with self.assertRaises(BKAbrechnungKonflikt) as ctx:
            self.verbuche(abr)
        self.assertEqual(ctx.exception.fehlercode, 'status')


class CodeSperreBis6c4Test(VerbuchenBasis):
    """W1: harte Code-Sperre ``_FOLGESTELLEN_6C4_FERTIG`` - auch mit beiden Umgebungsschaltern EIN wird nichts verbucht (6c-4 entfernt die Konstante)."""

    def test_ohne_freigabe_gesperrt_auch_bei_aktiv_true(self):
        abr = self.szenario()
        with mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            with self.assertRaises(BKVerbuchungGesperrt) as ctx:
                self.verbuche(abr)
        self.assertEqual(ctx.exception.fehlercode, 'schalter_aus')
        self.assertIn('Verbuchung erst nach Stufe 6c-4 (Folgestellen: Voranmeldung, J2, Kontoauszug, Vertragssperre) freigegeben', ctx.exception.messages[0])
        self.assertEqual(MietBKAbrechnung.objects.get(pk=abr.pk).status, 'geprueft')
        nichts_gebucht(self)

    def test_vorschau_meldet_zustand_und_grund(self):
        abr = self.szenario()
        with mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            v = verbuchung.verbuchungsvorschau(abr)
        self.assertEqual((v['schalter']['aktiv'], v['schalter']['folgestellen_fertig'], v['schalter']['frei'], v['verbuchbar']), (True, False, False, False))
        self.assertIn('Stufe 6c-4', v['schalter']['grund'])
        frei = verbuchung.verbuchungsvorschau(abr)
        self.assertEqual((frei['schalter']['folgestellen_fertig'], frei['schalter']['grund'], frei['verbuchbar']), (True, None, True))

    def test_interne_buchungsfunktionen_sind_ebenfalls_gesperrt(self):
        abr = self.szenario()
        ma = self.mieter(abr, self.v1)
        with mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            with self.assertRaises(BKVerbuchungGesperrt):
                ss_service.lege_bk_nachzahlung_an(ma, abr, D1, D1, self.v1.personenkonto, self.wj28, self.user, erloeskonto=self.konto('41610'), ust_konto=self.konto('1776'))
            with self.assertRaises(BKVerbuchungGesperrt):
                zahlung_service.lege_bk_gutschrift_an(ma, abr, D1, self.v1.personenkonto, self.wj28, self.user)
        nichts_gebucht(self)

    def konto(self, nr):
        return Konto.objects.get(wirtschaftsjahr=self.wj28, kontonummer=nr)


class CodeSperreStandardTest(SimpleTestCase):
    """Der echte Code-Stand ohne Test-Patch: gesperrt, egal was die Umgebung sagt (loest sich erst mit der Entfernung der Konstante in 6c-4)."""

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=True)
    def test_standard_ist_gesperrt(self):
        self.assertIs(verbuchung._FOLGESTELLEN_6C4_FERTIG, False)
        with self.assertRaises(BKVerbuchungGesperrt) as ctx:
            verbuchung.pruefe_bk_aktiv()
        self.assertEqual(ctx.exception.fehlercode, 'schalter_aus')
        self.assertIn('6c-4', ctx.exception.messages[0])
        self.assertIsNotNone(verbuchung.freigabegrund(ust_noetig=True))


class InterneBuchungsfunktionenTest(VerbuchenBasis):
    """N2: ``lege_bk_nachzahlung_an``/``lege_bk_gutschrift_an`` lassen sich nicht an ``verbuche_abrechnung`` vorbei benutzen."""

    def aufruf_nachzahlung(self, ma, abr):
        return ss_service.lege_bk_nachzahlung_an(
            ma, abr, D1, D1, self.v1.personenkonto, self.wj28, self.user,
            erloeskonto=Konto.objects.get(wirtschaftsjahr=self.wj28, kontonummer='41610'), ust_konto=Konto.objects.get(wirtschaftsjahr=self.wj28, kontonummer='1776'),
        )

    def test_nach_dem_verbuchen_status_konflikt(self):
        abr = self.szenario()
        self.verbuche(abr)
        ma = self.mieter(abr, self.v1)
        abr.refresh_from_db()
        with self.assertRaises(BKAbrechnungKonflikt) as ctx:
            self.aufruf_nachzahlung(ma, abr)
        self.assertEqual(ctx.exception.fehlercode, 'status')
        self.assertEqual(MietSollstellung.objects.filter(typ='bk_abrechnung').count(), 2)          # nichts Zusaetzliches

    def test_gutschrift_nach_dem_verbuchen_status_konflikt(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuche(abr)
        ma = self.mieter(abr, self.v1)
        with self.assertRaises(BKAbrechnungKonflikt):
            zahlung_service.lege_bk_gutschrift_an(ma, abr, D1, self.v1.personenkonto, self.wj28, self.user)
        self.assertEqual(MietZahlung.objects.filter(quelle='bk_erstattung').count(), 2)

    def test_mieterabrechnung_einer_anderen_abrechnung(self):
        abr = self.szenario()
        fremd = self.abrechnung(von=date(2028, 1, 1), bis=date(2028, 12, 31))           # andere Abrechnung desselben Objekts
        ma = self.mieter(abr, self.v1)
        with self.assertRaises(ValidationError) as ctx:
            self.aufruf_nachzahlung(ma, fremd)
        self.assertIn('gehört nicht zu dieser Abrechnung', ctx.exception.messages[0])
        nichts_gebucht(self)

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_ust_schalter_gilt_auch_fuer_den_direkten_aufruf(self):
        abr = self.szenario()
        ma = self.mieter(abr, self.v1)
        with self.assertRaises(BKVerbuchungGesperrt) as ctx:
            self.aufruf_nachzahlung(ma, abr)
        self.assertEqual(ctx.exception.fehlercode, 'ust_schalter_aus')

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=False)
    def test_schalter_aus_gilt_auch_fuer_den_direkten_aufruf(self):
        abr = self.szenario()
        ma = self.mieter(abr, self.v1)
        with self.assertRaises(BKVerbuchungGesperrt):
            self.aufruf_nachzahlung(ma, abr)
        with self.assertRaises(BKVerbuchungGesperrt):
            zahlung_service.lege_bk_gutschrift_an(ma, abr, D1, self.v1.personenkonto, self.wj28, self.user)


class PlanKonsistenzTest(VerbuchenBasis):
    """N3 (steuerfrei mit USt als Hindernis), N5 (keine N+1-Abfragen), W2 (alle Personenkonten gesperrt, auch bei Ergebnis 0)."""

    def test_steuerfrei_mit_ust_ist_ein_plan_hindernis(self):
        """Die DB-Constraints lassen eine solche Mieterabrechnung nicht zu; der Plan faengt sie trotzdem als Hindernis (Liste) ab statt erst beim Schreiben."""
        abr = self.szenario()
        ma = self.mieter(abr, self.v2)
        plan = verbuchung.MieterPlan(ma, self.v2.personenkonto, 'nachzahlung', D('180.00'), D('1.00'), D('181.00'), False, D('0.00'), 'soll', None)
        self.assertEqual([h['code'] for h in verbuchung._hindernisse_mieter(plan, 'V2')], ['ust_bei_steuerfrei'])
        steuerpflichtig = verbuchung.MieterPlan(ma, self.v2.personenkonto, 'nachzahlung', D('180.00'), D('34.20'), D('214.20'), True, D('19.00'), 'soll', None)
        self.assertEqual(verbuchung._hindernisse_mieter(steuerpflichtig, 'V2'), [])

    def test_plan_ohne_n_plus_eins_beim_mieter(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        abr = self.szenario()
        with CaptureQueriesContext(connection) as q:
            plan = verbuchung.plane_verbuchung(abr, D1)
            for m in plan.mieter:                                              # was Vorschau/Meldungen je Mieter anfassen
                _ = (m.mieterabrechnung.mietvertrag.vertragsnummer, m.mieterabrechnung.mietvertrag.mieter.name)
        einzelabfragen = [x['sql'] for x in q.captured_queries if 'FROM "personen_person"' in x['sql'] or 'FROM "personen_mietvertrag"' in x['sql']]
        self.assertEqual(einzelabfragen, [], 'Mieter/Vertrag werden je Mieterabrechnung nachgeladen (N+1)')     # alles per select_related in einer Abfrage

    def test_alle_personenkonten_werden_gesperrt_auch_bei_ergebnis_null(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        abr = self.szenario('1400.00', '266.00', v2_alt='1666.00')                # V1 200/38/238, V2 genau 0
        self.assertEqual(self.mieter(abr, self.v2).buchung_brutto, D('0.00'))
        with CaptureQueriesContext(connection) as q:
            self.verbuche(abr)
        sperre = [s['sql'] for s in q.captured_queries if 'FROM "konten_personenkonto"' in s['sql'] and 'FOR UPDATE' in s['sql']]
        self.assertEqual(len(sperre), 1, sperre)
        for v in (self.v1, self.v2):
            self.assertIn(str(v.personenkonto.pk), sperre[0])
        self.assertIn('ORDER BY', sperre[0])

    def test_vorschau_dedupliziert_kosten_veraltet(self):
        abr = self.szenario()
        self.buche('50100', '100.00', date(2027, 3, 1))
        codes = [h['code'] for h in verbuchung.verbuchungsvorschau(abr)['hindernisse']]
        self.assertEqual(codes.count('kosten_veraltet'), 1, codes)


class HindernisseTest(VerbuchenBasis):

    def hindernis_codes_beim_verbuchen(self, abr, **kw):
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            self.verbuche(abr, **kw)
        nichts_gebucht(self)
        abr.refresh_from_db()
        self.assertEqual(abr.status, 'geprueft')
        return [h['code'] for h in ctx.exception.hindernisse]

    def va(self, von=date(2028, 1, 1), bis=date(2028, 1, 31)):
        return UStVoranmeldung.objects.create(
            objekt=self.objekt, zeitraum_von=von, zeitraum_bis=bis, zeitraum_art='monat', versteuerung='soll', status='verbucht',
            ust_betrag=D('0.00'), vorsteuer_betrag=D('0.00'), zahllast=D('0.00'), vorschau_hash='a' * 64, erstellt_von=self.user,
        )

    def wj_neu(self, jahr):
        wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=jahr, beginn_monat=1, status='offen')
        kontenrahmen_miete_nachziehen(self.objekt)
        return wj

    # --- Voranmeldung (E5) ------------------------------------------------------------------------------------------------------------

    def test_voranmeldung_des_zeitraums_von_d_verbucht_soll_nachzahlung(self):
        abr = self.szenario()
        self.va()
        self.assertEqual(self.hindernis_codes_beim_verbuchen(abr), ['va_zeitraum_verbucht'])

    def test_voranmeldung_gutschrift(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.va()
        self.assertEqual(self.hindernis_codes_beim_verbuchen(abr), ['va_zeitraum_verbucht'])

    def test_voranmeldung_ist_nachzahlung_ohne_buchung_zu_d_geht(self):
        abr = self.szenario(methode='ist')
        self.va()
        self.verbuche(abr)
        self.assertEqual(MietSollstellung.objects.filter(typ='bk_abrechnung').count(), 2)

    def test_voranmeldung_eines_anderen_zeitraums_stoert_nicht(self):
        abr = self.szenario()
        self.va(date(2027, 12, 1), date(2027, 12, 31))
        self.verbuche(abr)

    def test_stornierte_voranmeldung_stoert_nicht(self):
        abr = self.szenario()
        va = self.va()
        UStVoranmeldung.objects.filter(pk=va.pk).update(status='storniert', storniert_am=D1, storno_grund='x')
        self.verbuche(abr)

    # --- Wirtschaftsjahr / Konten ------------------------------------------------------------------------------------------------------

    def test_wirtschaftsjahr_von_d_fehlt(self):
        abr = self.szenario()
        Wirtschaftsjahr.objects.filter(pk=self.wj28.pk).delete()
        self.assertEqual(self.hindernis_codes_beim_verbuchen(abr), ['wj_fehlt'])

    def test_wirtschaftsjahr_von_d_geschlossen(self):
        abr = self.szenario()
        Wirtschaftsjahr.objects.filter(pk=self.wj28.pk).update(status='abgeschlossen')
        self.assertEqual(self.hindernis_codes_beim_verbuchen(abr), ['wj_geschlossen'])

    def test_erloeskonto_41610_fehlt_im_wj_von_d(self):
        abr = self.szenario()
        Konto.objects.filter(wirtschaftsjahr=self.wj28, kontonummer='41610').delete()
        self.assertEqual(self.hindernis_codes_beim_verbuchen(abr), ['konto_fehlt'])

    def test_konto_41610_nur_im_alten_jahr_ersetzt_nichts(self):
        abr = self.szenario()
        Konto.objects.filter(wirtschaftsjahr=self.wj28, kontonummer='41610').delete()
        self.assertTrue(Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='41610').exists())      # 2027 hat es, zaehlt aber nicht (streng im WJ von D)
        self.assertEqual(self.hindernis_codes_beim_verbuchen(abr), ['konto_fehlt'])

    def test_ust_konto_1776_fehlt_bei_steuerpflichtigem_mieter(self):
        abr = self.szenario()
        Konto.objects.filter(wirtschaftsjahr=self.wj28, kontonummer='1776').delete()
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            self.verbuche(abr)
        self.assertEqual([(h['code'], h['konto']) for h in ctx.exception.hindernisse], [('konto_fehlt', '1776')])

    def test_ust_konto_wird_ohne_steuerpflichtigen_mieter_nicht_gebraucht(self):
        abr = self.szenario('1200.00', '228.00', v2_alt='1248.00')      # nur V2 steuerfrei hat einen Betrag
        Konto.objects.filter(wirtschaftsjahr=self.wj28, kontonummer='1776').delete()
        self.verbuche(abr)

    def test_nullergebnis_braucht_weder_wj_noch_konten(self):
        abr = self.szenario('1200.00', '228.00', v2_alt='1428.00')
        Konto.objects.filter(wirtschaftsjahr=self.wj28, kontonummer='41610').delete()
        self.verbuche(abr)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=abr.pk).status, 'verbucht')

    # --- Mieterkonto -------------------------------------------------------------------------------------------------------------------

    def test_personenkonto_fehlt(self):
        abr = self.szenario()
        MietBKMieterabrechnung.objects.filter(abrechnung=abr, mietvertrag=self.v2).update(personenkonto=None)
        self.assertEqual(self.hindernis_codes_beim_verbuchen(abr), ['personenkonto_fehlt'])

    def test_personenkonto_gehoert_zu_anderem_vertrag(self):
        abr = self.szenario()
        MietBKMieterabrechnung.objects.filter(abrechnung=abr, mietvertrag=self.v2).update(personenkonto=self.v1.personenkonto)
        self.assertEqual(self.hindernis_codes_beim_verbuchen(abr), ['personenkonto_falsch'])

    def test_archiviertes_personenkonto_nur_warnung(self):
        abr = self.szenario()
        Personenkonto.objects.filter(pk=self.v2.personenkonto.pk).update(status='archiviert')
        self.verbuche(abr)
        abr.refresh_from_db()
        self.assertIn('personenkonto_archiviert', [h['code'] for h in abr.hinweise])
        self.assertIsNotNone(self.mieter(abr, self.v2).sollstellung)

    def test_rundung_nettobetrag_und_ust_passen_nicht_zusammen(self):
        abr = self.szenario()
        ma = self.mieter(abr, self.v1)
        pk = self.v1.personenkonto

        def plan(netto, ust):
            return verbuchung.MieterPlan(ma, pk, 'nachzahlung', D(netto), D(ust), D(netto) + D(ust), True, D('19.00'), 'soll', None)
        self.assertEqual([h['code'] for h in verbuchung._hindernisse_mieter(plan('0.00', '0.02'), 'V')], ['rundung_inkonsistent'])
        self.assertEqual([h['code'] for h in verbuchung._hindernisse_mieter(plan('0.03', '-0.02'), 'V')], ['rundung_inkonsistent'])
        self.assertEqual(verbuchung._hindernisse_mieter(plan('10.50', '2.00'), 'V'), [])
        self.assertEqual(verbuchung._hindernisse_mieter(plan('0.01', '0.00'), 'V'), [])

    # --- Abrechnungsdatum ---------------------------------------------------------------------------------------------------------------

    def test_datum_nicht_nach_dem_zeitraumende(self):
        abr = self.szenario()
        self.assertEqual(self.hindernis_codes_beim_verbuchen(abr, datum=date(2027, 12, 31)), ['abrechnungsdatum_ungueltig'])

    def test_datum_in_der_zukunft(self):
        abr = self.szenario()
        self.assertEqual(self.hindernis_codes_beim_verbuchen(abr, datum=date(2028, 1, 16)), ['abrechnungsdatum_ungueltig'])

    def test_datum_heute_und_zeitraumende_plus_ein_tag_sind_gueltig(self):
        abr = self.szenario()
        self.verbuche(abr, datum=date(2028, 1, 1))
        self.assertEqual(MietBKAbrechnung.objects.get(pk=abr.pk).abrechnungsdatum, date(2028, 1, 1))

    def test_ohne_datum_gilt_heute(self):
        abr = self.szenario()
        verbuchung.verbuche_abrechnung(abr.pk, self.user, abr.vorschau_hash)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=abr.pk).abrechnungsdatum, D1)

    def test_datum_bestimmt_buchungsdatum_und_faelligkeit(self):
        abr = self.szenario()
        self.verbuche(abr, datum=date(2028, 1, 5))
        ss = self.mieter(abr, self.v1).sollstellung
        self.assertEqual((ss.leistung_von, ss.periode, ss.faellig_am), (date(2028, 1, 5), date(2028, 1, 1), date(2028, 2, 4)))
        self.assertEqual({b.buchungsdatum for b in Buchung.objects.filter(miet_sollstellung=ss)}, {date(2028, 1, 5)})

    def test_faelligkeit_nach_objekteinstellung(self):
        from apps.objekte.models import Objekt
        Objekt.objects.filter(pk=self.objekt.pk).update(bk_faelligkeit_tage=14)
        abr = self.szenario()
        self.verbuche(abr)
        self.assertEqual(self.mieter(abr, self.v1).sollstellung.faellig_am, date(2028, 1, 29))

    # --- Korrekturversion ---------------------------------------------------------------------------------------------------------------

    def test_korrektur_mit_inaktiver_vorversion_409(self):
        abr1 = self.szenario()
        self.setze_fest(abr1, 'verbucht')
        abr2 = self.setze_fest(self.korrekturversion(abr1, '1500.00', '285.00'), 'geprueft')
        self.setze_fest(abr1, 'storniert')
        with self.assertRaises(verbuchung.BKVorversionInaktiv) as ctx:
            self.verbuche(abr2)
        self.assertEqual(ctx.exception.fehlercode, 'vorversion_inaktiv')
        nichts_gebucht(self)

    def test_korrekturverbuchung_folgt_in_6c3(self):
        abr1 = self.szenario()
        self.setze_fest(abr1, 'verbucht')
        abr2 = self.setze_fest(self.korrekturversion(abr1, '1500.00', '285.00'), 'geprueft')
        with self.assertRaises(verbuchung.BKKorrekturFolgt) as ctx:
            self.verbuche(abr2)
        self.assertEqual(ctx.exception.fehlercode, 'korrektur_nicht_verfuegbar')
        nichts_gebucht(self)


class FristTest(VerbuchenBasis):
    """§ 556 Abs. 3 BGB: Frist = Zeitraumende + 12 Monate (31.12.2028); V1 ist Gewerbe, V2 Wohnraum."""
    FRIST = date(2028, 12, 31)

    def setUp(self):
        super().setUp()
        self.wj29 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2029, beginn_monat=1, status='offen')
        kontenrahmen_miete_nachziehen(self.objekt)
        self.heute.return_value = date(2029, 1, 10)
        self.admin = get_user_model().objects.create_superuser('bk-admin', password='x')

    def hindernisse(self, abr, datum, **kw):
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            self.verbuche(abr, datum=datum, **kw)
        nichts_gebucht(self)
        return ctx.exception.hindernisse

    def test_am_letzten_fristtag_geht_mit_warnung_frist_knapp(self):
        abr = self.szenario()
        self.verbuche(abr, datum=self.FRIST)
        abr.refresh_from_db()
        self.assertEqual([h['code'] for h in abr.hinweise if h['code'].startswith('frist')], ['frist_knapp', 'frist_knapp'])

    def test_vierzehn_tage_fenster(self):
        abr = self.szenario()
        for datum, erwartet in ((date(2028, 12, 17), 0), (date(2028, 12, 18), 2)):
            with self.subTest(datum=datum):
                plan = verbuchung.plane_verbuchung(abr, datum)
                self.assertEqual(len([w for w in plan.warnungen if w['code'] == 'frist_knapp']), erwartet)

    def test_einen_tag_nach_der_frist_wohnraum_400_gewerbe_nur_warnung(self):
        abr = self.szenario()
        hindernisse = self.hindernisse(abr, date(2029, 1, 1))
        self.assertEqual([(h['code'], str(h['mietvertrag_id'])) for h in hindernisse], [('frist_abgelaufen', str(self.v2.pk))])
        plan = verbuchung.plane_verbuchung(abr, date(2029, 1, 1))
        self.assertIn('frist_abgelaufen_gewerbe', [w['code'] for w in plan.warnungen])

    def test_nur_gewerbe_nach_der_frist_wird_verbucht(self):
        abr = self.szenario('1400.00', '266.00', v2_alt='1666.00')      # V2 genau 0
        self.verbuche(abr, datum=date(2029, 1, 1))
        abr.refresh_from_db()
        self.assertIn('frist_abgelaufen_gewerbe', [h['code'] for h in abr.hinweise])
        self.assertEqual(abr.frist_ausnahme_begruendung, '')

    def test_leere_art_gilt_als_wohnraum(self):
        abr = self.szenario('1400.00', '266.00', v2_alt='1666.00')
        MietBKMieterabrechnung.objects.filter(abrechnung=abr, mietvertrag=self.v1).update(mietverhaeltnis_art='')
        self.assertEqual([h['code'] for h in self.hindernisse(abr, date(2029, 1, 1))], ['frist_abgelaufen'])

    def test_guthaben_nach_der_frist_geht(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuche(abr, datum=date(2029, 1, 1))
        self.assertEqual(MietZahlung.objects.filter(quelle='bk_erstattung').count(), 2)

    def test_superuser_mit_begruendung_hebt_die_frist_auf(self):
        abr = self.szenario()
        verbuchung.verbuche_abrechnung(abr.pk, self.admin, abr.vorschau_hash, date(2029, 1, 1), 'Mieter hat Verzögerung nicht zu vertreten laut Anwalt')
        abr.refresh_from_db()
        self.assertEqual((abr.status, abr.frist_ausnahme_von, abr.frist_ausnahme_begruendung), ('verbucht', self.admin, 'Mieter hat Verzögerung nicht zu vertreten laut Anwalt'))
        self.assertIsNotNone(abr.frist_ausnahme_am)
        info = [h for h in abr.hinweise if h['code'] == 'frist_ausnahme']
        self.assertEqual((len(info), info[0]['schwere']), (1, 'info'))
        self.assertIn('Mieter hat Verzögerung', info[0]['meldung'])
        self.assertEqual(MietSollstellung.objects.filter(typ='bk_abrechnung').count(), 2)

    def test_nicht_superuser_mit_begruendung_wird_abgelehnt(self):
        abr = self.szenario()
        with self.assertRaises(PermissionDenied):
            self.verbuche(abr, datum=date(2029, 1, 1), frist_ausnahme_begruendung='Eine ausreichend lange Begründung')
        nichts_gebucht(self)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=abr.pk).status, 'geprueft')

    def test_begruendung_zu_kurz(self):
        abr = self.szenario()
        with self.assertRaises(ValidationError):
            verbuchung.verbuche_abrechnung(abr.pk, self.admin, abr.vorschau_hash, date(2029, 1, 1), 'kurz')
        nichts_gebucht(self)

    def test_nur_leerzeichen_gelten_als_keine_ausnahme(self):
        abr = self.szenario()
        with self.assertRaises(berechnung.BKAbrechnungHindernisse):
            verbuchung.verbuche_abrechnung(abr.pk, self.admin, abr.vorschau_hash, date(2029, 1, 1), '            ')

    def test_ausnahme_hebt_nur_das_fristhindernis_auf(self):
        abr = self.szenario()
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            verbuchung.verbuche_abrechnung(abr.pk, self.admin, abr.vorschau_hash, date(2027, 12, 31), 'Eine ausreichend lange Begründung')
        self.assertEqual([h['code'] for h in ctx.exception.hindernisse], ['abrechnungsdatum_ungueltig'])
        nichts_gebucht(self)

    def test_ausnahme_ohne_notwendigkeit_wird_abgelehnt_und_nicht_gespeichert(self):
        abr = self.szenario()
        with self.assertRaises(ValidationError) as ctx:
            verbuchung.verbuche_abrechnung(abr.pk, self.admin, abr.vorschau_hash, date(2028, 12, 1), 'Eine ausreichend lange Begründung')
        self.assertIn('Fristausnahme ist nicht nötig', ctx.exception.messages[0])
        nichts_gebucht(self)
        abr.refresh_from_db()
        self.assertEqual((abr.status, abr.frist_ausnahme_begruendung, abr.frist_ausnahme_von_id), ('geprueft', '', None))

    def test_ausnahme_bei_nur_gewerbe_nach_frist_ist_nicht_noetig(self):
        abr = self.szenario('1400.00', '266.00', v2_alt='1666.00')      # nur V1 (Gewerbe) hat eine Nachzahlung
        with self.assertRaises(ValidationError) as ctx:
            verbuchung.verbuche_abrechnung(abr.pk, self.admin, abr.vorschau_hash, date(2029, 1, 1), 'Eine ausreichend lange Begründung')
        self.assertIn('nicht nötig', ctx.exception.messages[0])
        nichts_gebucht(self)

    def test_ausnahme_bei_guthaben_ist_nicht_noetig(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        with self.assertRaises(ValidationError):
            verbuchung.verbuche_abrechnung(abr.pk, self.admin, abr.vorschau_hash, date(2029, 1, 1), 'Eine ausreichend lange Begründung')
        nichts_gebucht(self)

    def test_positive_differenz_nach_frist_gilt_wie_nachzahlung(self):
        """Das Hindernis haengt an ``buchung_brutto > 0`` (V2-Differenz folgt in 6c-3): hier ueber die Planfunktion mit einer Differenz-Zeile geprueft."""
        abr = self.szenario('1400.00', '266.00', v2_alt='1666.00')
        ma = self.mieter(abr, self.v2)
        plan = verbuchung.MieterPlan(ma, self.v2.personenkonto, 'nachzahlung', D('0.01'), D('0.00'), D('0.01'), False, D('0.00'), 'soll', None)
        h, w = verbuchung._frist_eintraege(abr, date(2029, 1, 1), plan, 'V2', False)
        self.assertEqual(([x['code'] for x in h], w), (['frist_abgelaufen'], []))


class AtomaritaetTest(VerbuchenBasis):

    def test_fehler_beim_zweiten_mieter_rollt_alles_zurueck(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)         # zwei Gutschriften
        echt = zahlung_service.lege_bk_gutschrift_an
        aufrufe = []

        def zweiter_scheitert(*args, **kwargs):
            aufrufe.append(1)
            if len(aufrufe) == 2:
                raise ValidationError('Simulierter Fehler nach dem ersten Schreiben')
            return echt(*args, **kwargs)

        with mock.patch.object(zahlung_service, 'lege_bk_gutschrift_an', side_effect=zweiter_scheitert):
            with self.assertRaises(ValidationError):
                self.verbuche(abr)
        self.assertEqual(len(aufrufe), 2)
        nichts_gebucht(self)
        abr.refresh_from_db()
        self.assertEqual((abr.status, abr.abrechnungsdatum, abr.verbucht_von), ('geprueft', None, None))
        self.assertEqual(MietBKMieterabrechnung.objects.filter(abrechnung=abr, gutschrift__isnull=False).count(), 0)
        self.verbuche(abr)                                                  # danach geht es sauber
        self.assertEqual(MietZahlung.objects.filter(quelle='bk_erstattung').count(), 2)

    def test_sperrt_nie_den_mietvertrag(self):
        """Design Abschnitt 5: in BK-Pfaden wird der Mietvertrag nie select_for_update (Verbuchen)."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        abr = self.szenario()
        with CaptureQueriesContext(connection) as q:
            self.verbuche(abr)
        sperren = [s['sql'] for s in q.captured_queries if 'FOR UPDATE' in s['sql'] or 'FOR NO KEY UPDATE' in s['sql']]
        self.assertTrue(sperren)
        self.assertFalse([s for s in sperren if 'FROM "personen_mietvertrag"' in s], sperren)
        # Reihenfolge: Objekt -> Abrechnung -> Personenkonten
        tabellen = []
        for s in sperren:
            for name in ('objekte_objekt', 'buchhaltung_mietbkabrechnung', 'konten_personenkonto'):
                if f'FROM "{name}"' in s:
                    tabellen.append(name)
                    break
        erste = [t for i, t in enumerate(tabellen) if t not in tabellen[:i]]
        self.assertEqual(erste[:3], ['objekte_objekt', 'buchhaltung_mietbkabrechnung', 'konten_personenkonto'])
