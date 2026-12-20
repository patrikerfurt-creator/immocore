"""Phase 6c-4: Abstimmung A-BK1 (Erloese gegen umgelegte Mieteranteile) und A-BK2 (Kostenbasis nach Verbuchung) - nur Hinweise, rein lesend; Feld ``abstimmung`` im Detail-API."""
from datetime import date
from unittest import mock

from apps.buchhaltung.models import Buchung, MietBKAbrechnung, MietSollstellung, MietZahlung
from apps.buchhaltung.services import bk_abstimmung_service as abstimmung
from apps.buchhaltung.services.bk_stammdaten_service import _euro
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D1, D2, KorrekturBasis
from apps.buchhaltung.tests.bk_verbuchen_basis import V2_ALT_GS
from apps.personen.models import Mietvertrag

BASIS = '/api/v1/bk/abrechnungen'


class AbstimmungBasis(KorrekturBasis):

    def a(self, abr, kennung):
        abr.refresh_from_db()
        liste = abstimmung.bk_abstimmung(abr)
        return next(e for e in liste if e['kennung'] == kennung)


class ABK1Test(AbstimmungBasis):

    def test_nachzahlung_soll_ok(self):
        abr = self.verbuchte_v1()
        e = self.a(abr, 'A-BK1')
        self.assertEqual((e['status'], e['betrag']), ('ok', D('0.00')), e['text'])
        self.assertIn('380,00 €', e['text'])
        self.assertIn('2.686,00 €', e['text'])

    def test_erstattung_soll_ok(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuche(abr, D1)
        e = self.a(abr, 'A-BK1')
        self.assertEqual((e['status'], e['betrag']), ('ok', D('0.00')), e['text'])
        self.assertIn('-220,00 €', e['text'])

    def test_ist_methode_unbezahlt_ist_nur_hinweis(self):
        abr = self.szenario(methode='ist')
        self.verbuche(abr, D1)
        e = self.a(abr, 'A-BK1')
        self.assertEqual((e['status'], e['betrag']), ('hinweis', D('-380.00')))
        self.assertTrue(e['text'].startswith('Hinweis:'))

    def test_ist_methode_nach_zahlung_ok(self):
        abr = self.szenario(methode='ist')
        self.verbuche(abr, D1)
        self.heute.return_value = D2
        for v in (self.v1, self.v2):
            self.zahl_ss(self.sollstellungen(v)[0], D2)
        e = self.a(abr, 'A-BK1')
        self.assertEqual((e['status'], e['betrag']), ('ok', D('0.00')), e['text'])

    def test_ist_methode_teilzahlung_hinweis_mit_restdifferenz(self):
        abr = self.szenario(methode='ist')
        self.verbuche(abr, D1)
        self.heute.return_value = D2
        self.zahl_ss(self.sollstellungen(self.v1)[0], D2)          # 200 netto (238 brutto) gezahlt, V2 (180) offen
        e = self.a(abr, 'A-BK1')
        self.assertEqual((e['status'], e['betrag']), ('hinweis', D('-180.00')))

    def test_korrekturkette_aktive_version_ok(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        v2 = self.verbuchte_v2(v1, datum=D2)
        e = self.a(v2, 'A-BK1')
        self.assertEqual((e['status'], e['betrag']), ('ok', D('0.00')), e['text'])

    def test_korrektur_mit_gutschrift_ok(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        v2 = self.verbuchte_v2(v1, '1350.00', '256.50', datum=D2)
        e = self.a(v2, 'A-BK1')
        self.assertEqual((e['status'], e['betrag']), ('ok', D('0.00')), e['text'])


class ABK1Vorauszahlung41600Test(AbstimmungBasis):
    """Erloese auf 41600 einer Miet-Sollstellung mit Periode im Zeitraum (Soll-Methode) gehen als Vorauszahlung in A-BK1 ein (die Rechnung geht auf); Perioden ausserhalb nicht."""

    def _ss(self, periode):
        from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an
        Mietvertrag.objects.filter(pk=self.v1.pk).update(nebenkosten_vorauszahlung=D('200.00'))
        self.v1.refresh_from_db()
        with mock.patch('apps.buchhaltung.services.miet_sollstellung_service._heute', return_value=date(2027, 12, 15)):
            return legt_miet_sollstellung_an(self.v1, periode, user=self.user)

    def _erloes_41600(self, ss):
        return sum((b.betrag for b in Buchung.objects.filter(miet_sollstellung=ss, haben_konto__kontonummer='41600')), D('0.00'))

    def test_periode_im_zeitraum_zaehlt(self):
        ss = self._ss(date(2027, 2, 1))
        erloes = self._erloes_41600(ss)
        self.assertGreater(erloes, 0)
        abr = self.verbuchte_v1()
        e = self.a(abr, 'A-BK1')
        self.assertIn(f'(Vorauszahlungen im Zeitraum) {_euro(erloes)}', e['text'])
        # die Vorauszahlung der Sollstellung mindert die Nachzahlung (Saldo 41610 180 statt 380): mit dem 41600-Erloes geht die Rechnung genau auf
        self.assertEqual((e['status'], e['betrag']), ('ok', D('0.00')), e['text'])

    def test_periode_ausserhalb_zaehlt_nicht(self):
        ss = self._ss(date(2028, 1, 1))
        self.assertGreater(self._erloes_41600(ss), 0)
        abr = self.verbuchte_v1()
        e = self.a(abr, 'A-BK1')
        self.assertEqual((e['status'], e['betrag']), ('ok', D('0.00')), e['text'])


class ABK2Test(AbstimmungBasis):

    def test_ok_wenn_unveraendert(self):
        abr = self.verbuchte_v1()
        self.assertEqual(self.a(abr, 'A-BK2')['status'], 'ok')

    def test_neue_kostenbuchung_nach_verbuchen_ergibt_hinweis(self):
        abr = self.verbuchte_v1()
        self.buche('50100', '25.00', date(2027, 5, 1))
        e = self.a(abr, 'A-BK2')
        self.assertEqual(e['status'], 'hinweis')
        self.assertIn('Korrekturabrechnung prüfen', e['text'])

    def test_manuelle_kostenquelle_kein_abgleich(self):
        abr = self.verbuchte_v1()
        with mock.patch.object(type(abr.objekt), 'bk_kostenquelle', 'manuell', create=True):
            e = abstimmung._a_bk2(abr)
        self.assertEqual(e['status'], 'ok')


class AbstimmungGeltungsbereichTest(AbstimmungBasis):

    def test_entwurf_und_geprueft_leer(self):
        abr = self.szenario()
        self.assertEqual(abstimmung.bk_abstimmung(abr), [])

    def test_ersetzte_version_leer_aktive_hat_eintraege(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        v2 = self.verbuchte_v2(v1, datum=D2)
        v1.refresh_from_db()
        self.assertEqual(v1.status, 'ersetzt')
        self.assertEqual(abstimmung.bk_abstimmung(v1), [])
        self.assertEqual([e['kennung'] for e in abstimmung.bk_abstimmung(v2)], ['A-BK1', 'A-BK2'])

    def test_storniert_leer(self):
        from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
        abr = self.verbuchte_v1()
        self.heute.return_value = D2
        verbuchung.storniere_abrechnung(abr.pk, self.user, 'Falsche Kosten erfasst')
        abr.refresh_from_db()
        self.assertEqual(abstimmung.bk_abstimmung(abr), [])

    def test_rein_lesend(self):
        abr = self.verbuchte_v1()
        zahlen = (Buchung.objects.count(), MietSollstellung.objects.count(), MietZahlung.objects.count(),
                  list(MietBKAbrechnung.objects.values_list('pk', 'status')))
        with self.assertNumQueries(self._queries(abr)):
            abstimmung.bk_abstimmung(abr)
        self.assertEqual(zahlen, (Buchung.objects.count(), MietSollstellung.objects.count(), MietZahlung.objects.count(),
                                  list(MietBKAbrechnung.objects.values_list('pk', 'status'))))

    def _queries(self, abr):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        with CaptureQueriesContext(connection) as ctx:
            abstimmung.bk_abstimmung(abr)
        self.assertFalse([q for q in ctx.captured_queries if q['sql'].lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE'))])
        return len(ctx.captured_queries)


class AbstimmungApiTest(AbstimmungBasis):

    def test_detail_enthaelt_abstimmung(self):
        abr = self.verbuchte_v1()
        r = self.client.get(f'{BASIS}/{abr.pk}/')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual([e['kennung'] for e in r.data['abstimmung']], ['A-BK1', 'A-BK2'])
        self.assertEqual(r.data['abstimmung'][0]['status'], 'ok')

    def test_detail_entwurf_leere_liste(self):
        abr = self.szenario()
        r = self.client.get(f'{BASIS}/{abr.pk}/')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['abstimmung'], [])
