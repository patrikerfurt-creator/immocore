"""Phase 6c-4: Korrektur - (f) ``bk_korrektur_steuerstatus_geaendert`` nur bei vorher verbuchtem Betrag, (g) Hindernis ``korrektur_gutschrift_offene_nachzahlung_ist`` (W1, vorher Warnung) und
Warnung ``korrektur_gegenposten_offen`` (kein Blocker, keine automatische Verrechnung), (h) ``ergebnis_*``/``vorher_verbucht_*`` je Zeile der Verbuchungsvorschau."""
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.buchhaltung.models import MietSollstellung
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D1, D2, KorrekturBasis
from apps.buchhaltung.tests.bk_verbuchen_basis import V2_ALT_GS

STEUERSTATUS = 'bk_korrektur_steuerstatus_geaendert'
OFFEN_IST = 'korrektur_offene_vorversion_ist'                              # entfaellt (W1): Warnung wurde zum Hindernis
ABFRAGEN_PLAN_MAX = 16                                                          # gemessen 11 bei zwei Mietern; waechst nicht je Mieter
HINDERNIS = 'korrektur_gutschrift_offene_nachzahlung_ist'
GEGENPOSTEN = 'korrektur_gegenposten_offen'


def codes(eintraege, mietvertrag_id=None):
    return [e['code'] for e in eintraege if mietvertrag_id is None or e.get('mietvertrag_id') == mietvertrag_id]


class SteuerstatusNullVorherTest(KorrekturBasis):
    """(f) Die Steuerstatus-Sperre gilt nur, wenn die Vorversion fuer den Vertrag etwas verbucht hat (netto oder USt <> 0)."""

    def test_vorher_null_aenderung_der_methode_ist_kein_hindernis(self):
        v1 = self.verbuchte_v1('1200.00', '228.00', v2_alt='1428.00')    # beide Vertraege Nullergebnis (V1 1200/228, V2 brutto 1428)
        for v in (self.v1, self.v2):
            m = self.mieter(v1, v)
            self.assertEqual((m.buchung_netto, m.buchung_ust), (D('0.00'), D('0.00')))
        self.setze_methode('ist')
        self.heute.return_value = D2
        v2 = self.korrekturentwurf(v1, '1500.00', '285.00')
        self.berechne(v2)                                                 # kein BKAbrechnungHindernisse
        self.assertNotIn(STEUERSTATUS, codes(verbuchung.plane_verbuchung(v2, D2).hindernisse))
        self.assertNotIn(STEUERSTATUS, [h['code'] for h in berechnung.vorschau(v2)['hindernisse']])

    def test_vorher_ungleich_null_bleibt_hindernis(self):
        v1 = self.verbuchte_v1()
        self.setze_methode('ist')
        self.heute.return_value = D2
        v2 = self.korrekturentwurf(v1, '1500.00', '285.00')
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            self.berechne(v2)
        self.assertIn(STEUERSTATUS, [h['code'] for h in ctx.exception.hindernisse])


class WarnungenSollBasis(KorrekturBasis):

    def vorschau_warnungen(self, v1, kosten_netto, kosten_ust, datum=D2):
        self.heute.return_value = datum
        v2 = self.geprueft_v2(v1, kosten_netto, kosten_ust)
        plan = verbuchung.plane_verbuchung(v2, datum)
        return v2, plan, plan.warnungen


class WarnungGegenpostenTest(WarnungenSollBasis):

    def test_gutschrift_bei_offener_alter_nachzahlung(self):
        v1 = self.verbuchte_v1()                                           # NZ 238 offen
        v2, plan, w = self.vorschau_warnungen(v1, '1350.00', '256.50')     # Differenz-Gutschrift 59,50
        self.assertEqual(sorted(codes(w)), [GEGENPOSTEN, GEGENPOSTEN])        # je Vertrag (V1 und V2 bekommen eine Gutschrift); Soll: keine Ist-Warnung
        self.assertEqual(codes(w, self.v1.pk), [GEGENPOSTEN])
        eintrag = next(e for e in w if e['mietvertrag_id'] == self.v1.pk)
        self.assertEqual(eintrag['schwere'], 'warnung')
        self.assertIn('verrechnen', eintrag['meldung'])
        self.assertEqual(plan.hindernisse, [])                              # kein Blocker

    def test_verbuchen_bleibt_moeglich_und_verrechnet_nichts(self):
        v1 = self.verbuchte_v1()
        v2, plan, w = self.vorschau_warnungen(v1, '1350.00', '256.50')
        self.verbuche(v2, D2)
        (gs,) = self.gutschriften(self.v1)
        self.assertEqual((gs.betrag_zugeordnet, gs.betrag), (D('0.00'), D('59.50')))
        for ss in MietSollstellung.objects.filter(mietvertrag=self.v1, typ='bk_abrechnung', storniert_am__isnull=True):
            self.assertEqual(ss.ist_betrag, D('0.00'))

    def test_nachzahlung_bei_unverrechneter_alter_gutschrift(self):
        v1 = self.verbuchte_v1('1050.00', '199.50', v2_alt=V2_ALT_GS)          # Gutschrift 178,50 unverrechnet
        v2, plan, w = self.vorschau_warnungen(v1, '1500.00', '285.00')
        self.assertEqual(next(m.art for m in plan.mieter if m.mieterabrechnung.mietvertrag_id == self.v1.pk), 'nachzahlung')
        self.assertIn(GEGENPOSTEN, codes(w))
        eintrag = next(e for e in w if e['code'] == GEGENPOSTEN)
        self.assertEqual(eintrag['mietvertrag_id'], self.v1.pk)
        self.assertEqual(plan.hindernisse, [])

    def test_keine_warnung_wenn_alte_nachzahlung_bezahlt(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        for v in (self.v1, self.v2):
            self.zahl_ss(self.sollstellungen(v)[0], D2)
        v2, plan, w = self.vorschau_warnungen(v1, '1350.00', '256.50')
        self.assertEqual(codes(w), [])

    def test_keine_warnung_bei_nachzahlung_nach_nachzahlung(self):
        v1 = self.verbuchte_v1()
        v2, plan, w = self.vorschau_warnungen(v1, '1500.00', '285.00')
        self.assertEqual(codes(w), [])

    def test_keine_warnung_bei_version_1(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        plan = verbuchung.plane_verbuchung(abr, D1)
        self.assertNotIn(GEGENPOSTEN, codes(plan.warnungen))
        self.assertNotIn(OFFEN_IST, codes(plan.warnungen))

    def test_warnung_in_der_api_vorschau(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        v2 = self.geprueft_v2(v1, '1350.00', '256.50')
        d = verbuchung.verbuchungsvorschau(v2, D2)
        self.assertTrue(d['verbuchbar'])
        self.assertIn(GEGENPOSTEN, codes(d['warnungen']))


class HindernisGutschriftOffeneNachzahlungIstTest(KorrekturBasis):
    """W1 (konservativ bis zur Entscheidung des Steuerberaters S9): Ist-Versteuerung - eine Korrektur-Gutschrift mindert die USt zu D fuer eine nie versteuerte
    (unbezahlte) Forderung; solange die Vorversions-Nachzahlung offen ist, ist das ein HINDERNIS (steuerpflichtiger Vertrag), kein Warnhinweis."""

    def setUp(self):
        super().setUp()
        self.v1abr = self.verbuchte_v1(methode='ist')                       # Ist: zu D keine Buchung, SS 238 offen
        self.heute.return_value = D2

    def plan(self, kosten_netto='1350.00', kosten_ust='256.50'):
        v2 = self.geprueft_v2(self.v1abr, kosten_netto, kosten_ust)
        return v2, verbuchung.plane_verbuchung(v2, D2)

    def test_hindernis_nur_beim_steuerpflichtigen_vertrag(self):
        _v2, plan = self.plan()
        self.assertEqual(codes(plan.hindernisse), [HINDERNIS])
        self.assertEqual(codes(plan.hindernisse, self.v1.pk), [HINDERNIS])
        self.assertEqual(plan.hindernisse[0]['schwere'], 'hindernis')
        self.assertEqual(codes(plan.warnungen, self.v1.pk), [GEGENPOSTEN])                # der offene Gegenposten bleibt zusaetzlich Warnung
        self.assertEqual(codes(plan.warnungen, self.v2.pk), [GEGENPOSTEN])                # V2 steuerfrei: nur Warnung, kein Hindernis
        self.assertNotIn(OFFEN_IST, codes(plan.warnungen))                                 # die alte Warnung gibt es nicht mehr

    def test_text_nennt_steuerberater_s9(self):
        _v2, plan = self.plan()
        meldung = plan.hindernisse[0]['meldung']
        self.assertIn('würde USt für eine noch nicht versteuerte Forderung mindern', meldung)
        self.assertIn('Zahlung/Verrechnung', meldung)
        self.assertIn('Steuerberater S9', meldung)
        self.assertIn(self.v1.vertragsnummer, meldung)

    def test_vorschau_nicht_verbuchbar(self):
        v2, _plan = self.plan()
        d = verbuchung.verbuchungsvorschau(v2, D2)
        self.assertFalse(d['verbuchbar'])
        self.assertEqual([h['code'] for h in d['hindernisse']], [HINDERNIS])

    def test_verbuchen_service_wirft_hindernisse_und_bucht_nichts(self):
        v2, _plan = self.plan()
        gutschriften = len(self.gutschriften(self.v1, aktiv=False))
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            self.verbuche(v2, D2)
        self.assertEqual([h['code'] for h in ctx.exception.hindernisse], [HINDERNIS])
        self.assertEqual(len(self.gutschriften(self.v1, aktiv=False)), gutschriften)
        self.assertEqual(self.status(v2), 'geprueft')

    def test_api_verbuchen_400_mit_hindernisliste(self):
        v2, _plan = self.plan()
        r = self.client.post(f'/api/v1/bk/abrechnungen/{v2.pk}/verbuchen/',
                             {'vorschau_hash': v2.vorschau_hash, 'abrechnungsdatum': D2.isoformat()}, format='json')
        self.assertEqual(r.status_code, 400, r.data)
        self.assertEqual([h['code'] for h in r.data['hindernisse']], [HINDERNIS])

    def test_teilzahlung_der_nachzahlung_bleibt_hindernis(self):
        ss = self.sollstellungen(self.v1)[0]
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
        erfasse_miet_zahlung(ss.personenkonto, self.bank(), D('100.00'), D2, self.user, sollstellungs_ids=[ss.pk])
        _v2, plan = self.plan()
        self.assertEqual(codes(plan.hindernisse, self.v1.pk), [HINDERNIS])

    def test_nach_voller_zahlung_der_vorversion_moeglich(self):
        for v in (self.v1, self.v2):
            self.zahl_ss(self.sollstellungen(v)[0], D2)
        v2, plan = self.plan()
        self.assertEqual((codes(plan.hindernisse), codes(plan.warnungen)), ([], []))
        self.verbuche(v2, D2)
        self.assertEqual(self.status(v2), 'verbucht')

    def test_nach_verrechnung_der_vorversion_moeglich(self):
        """Die offene Nachzahlung der Vorversion wird mit einem Guthaben verrechnet (Zahlung 249,90: 11,90 Miete + 238 Guthaben) -> kein Hindernis mehr."""
        from datetime import date
        from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung, verrechne_guthaben
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.filter(pk=self.v1.pk).update(kaltmiete=D('10.00'), nebenkosten_vorauszahlung=D('0.00'))
        self.v1.refresh_from_db()
        miete = legt_miet_sollstellung_an(self.v1, date(2028, 1, 1), self.user)
        self.assertEqual(miete.summe_brutto, D('11.90'))
        z = erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), D('249.90'), D2, self.user, sollstellungs_ids=[miete.pk])
        self.assertEqual(z.guthaben, D('238.00'))
        ss1 = self.sollstellungen(self.v1)[0]
        verrechne_guthaben(z, self.user, D2, [ss1.pk])
        ss1.refresh_from_db()
        self.assertEqual(ss1.ist_betrag, D('238.00'))
        _v2, plan = self.plan()
        self.assertEqual(codes(plan.hindernisse, self.v1.pk), [])

    def test_nachzahlung_der_korrektur_unberuehrt(self):
        _v2, plan = self.plan('1500.00', '285.00')
        self.assertEqual((codes(plan.hindernisse), codes(plan.warnungen)), ([], []))


class HindernisSollUndSteuerfreiUnberuehrtTest(KorrekturBasis):

    def test_soll_methode_nur_warnung(self):
        v1 = self.verbuchte_v1()                                           # Soll, SS 238 offen
        self.heute.return_value = D2
        v2 = self.geprueft_v2(v1, '1350.00', '256.50')
        plan = verbuchung.plane_verbuchung(v2, D2)
        self.assertEqual(plan.hindernisse, [])
        self.assertIn(GEGENPOSTEN, codes(plan.warnungen, self.v1.pk))
        self.verbuche(v2, D2)                                              # bleibt verbuchbar
        self.assertEqual(self.status(v2), 'verbucht')

    def test_steuerfreier_vertrag_in_ist_methode_unberuehrt(self):
        v1 = self.verbuchte_v1(methode='ist')
        self.heute.return_value = D2
        v2 = self.geprueft_v2(v1, '1350.00', '256.50')
        plan = verbuchung.plane_verbuchung(v2, D2)
        self.assertEqual(codes(plan.hindernisse, self.v2.pk), [])
        self.assertEqual(codes(plan.hindernisse, self.v1.pk), [HINDERNIS])


class KorrekturEintraegeAbfragenTest(KorrekturBasis):
    """N+1 beseitigt: Kette und Zeilen der Vorversionen werden einmal je Plan geladen, nicht je Mieter (hier zwei Mieter mit Gutschrift)."""

    def test_kette_und_zeilen_einmal_je_plan(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        v2 = self.geprueft_v2(v1, '1350.00', '256.50')
        with mock.patch.object(verbuchung, '_kette_absteigend', wraps=verbuchung._kette_absteigend) as kette:
            with CaptureQueriesContext(connection) as ctx:
                plan = verbuchung.plane_verbuchung(v2, D2)
        self.assertEqual(len(plan.mieter), 2)
        self.assertEqual(kette.call_count, 1)
        vorversion_abfragen = [q['sql'] for q in ctx.captured_queries if 'bk_mieterabrechnung' in q['sql'].lower() and ' IN (' in q['sql']]
        self.assertLessEqual(len(vorversion_abfragen), 1)
        self.assertLessEqual(len(ctx.captured_queries), ABFRAGEN_PLAN_MAX)


class VorschauErgebnisFelderTest(KorrekturBasis):
    """(h) Die Verbuchungsvorschau einer Korrektur nennt je Zeile Ergebnis dieser Version und bereits verbuchten Stand der Vorversion."""

    def test_zeilen_der_korrektur(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        v2 = self.geprueft_v2(v1, '1500.00', '285.00')
        d = verbuchung.verbuchungsvorschau(v2, D2)
        z1 = next(m for m in d['mieter'] if str(m['mietvertrag']) == str(self.v1.pk))
        self.assertEqual((z1['ergebnis_netto'], z1['ergebnis_ust'], z1['ergebnis_brutto']), ('300.00', '57.00', '357.00'))
        self.assertEqual((z1['vorher_verbucht_netto'], z1['vorher_verbucht_ust'], z1['vorher_verbucht_brutto']), ('200.00', '38.00', '238.00'))
        self.assertEqual((z1['netto'], z1['ust'], z1['brutto']), ('100.00', '19.00', '119.00'))          # Differenz = was gebucht wird

    def test_zeilen_der_ersten_version(self):
        abr = self.szenario()
        d = verbuchung.verbuchungsvorschau(abr, D1)
        z1 = next(m for m in d['mieter'] if str(m['mietvertrag']) == str(self.v1.pk))
        self.assertEqual((z1['ergebnis_netto'], z1['ergebnis_ust'], z1['ergebnis_brutto']), ('200.00', '38.00', '238.00'))
        self.assertEqual((z1['vorher_verbucht_netto'], z1['vorher_verbucht_ust'], z1['vorher_verbucht_brutto']), ('0.00', '0.00', '0.00'))

    def test_api_gibt_die_felder_aus(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        v2 = self.geprueft_v2(v1, '1500.00', '285.00')
        r = self.client.get(f'/api/v1/bk/abrechnungen/{v2.pk}/verbuchungsvorschau/', {'abrechnungsdatum': D2.isoformat()})
        self.assertEqual(r.status_code, 200, r.data)
        z1 = next(m for m in r.data['mieter'] if str(m['mietvertrag']) == str(self.v1.pk))
        self.assertEqual((z1['ergebnis_brutto'], z1['vorher_verbucht_brutto']), ('357.00', '238.00'))
