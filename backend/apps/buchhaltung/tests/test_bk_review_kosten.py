"""Architekten-Review 6b: Kosten nie ermittelt/veraltet (B1, B2), Kostenbasis-Hash (W1), Heizkosten-Hinweis und Doppelumlage (W6), Aufwand vs. Beleg
(W8), Vorsteuer-Ausgleich mit Storno (W9)."""
from datetime import date
from types import SimpleNamespace

from apps.buchhaltung.models import BKKostenart, BKKostenzuordnung, Buchung, MietBKAbrechnung, MietBKKostenposition, VorsteuerAusgleich
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_stammdaten_service as stammdaten
from apps.buchhaltung.services.bk_kostenermittlung_service import _Teil, ermittle_kostenpositionen, kostenbasis_hash
from apps.buchhaltung.tests.bk_abrechnung_basis import BIS, D, VON
from apps.buchhaltung.tests.bk_berechnung_basis import BerechnungsBasis
from apps.buchhaltung.tests.test_bk_abrechnung_kosten_rechnung import ZuordnungenMixin
from apps.objekte.models import Objekt
from apps.rechnungen.tests.test_vorsteuer_anteilig_buchung import AnteiligBasis
from apps.rechnungen.tests.test_vorsteuer_kreditor import VorsteuerBasis

BASIS = '/api/v1'


class KostenQuelleBasis(BerechnungsBasis):

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1)
        self.v2 = self.vertrag_abr(self.e2)
        self.abr = self.abrechnung(kosten_ermittelt=False)
        self.buche('50100', '100.00', date(2027, 3, 1))

    def codes(self, daten):
        return [h['code'] for h in daten['hindernisse']]


class KostenNichtErmitteltTest(KostenQuelleBasis):
    """B1: Kostenquelle 'buchungen' ohne Kostenermittlung ist veraltet und blockiert Berechnen/Pruefen."""

    def test_ohne_ermittlung_gilt_als_veraltet(self):
        self.assertEqual(self.abr.kostenbasis_hash, '')
        self.assertTrue(berechnung._kosten_veraltet(self.abr))

    def test_vorschau_meldet_hindernis_und_ist_nicht_berechenbar(self):
        self.position(self.abr, '50.00', '0.00', 'flaeche')
        d = berechnung.vorschau(self.abr)
        self.assertFalse(d['berechenbar'])
        self.assertIn('kosten_nicht_ermittelt', self.codes(d))
        self.assertNotIn('kosten_veraltet', self.codes(d))                 # nicht doppelt gemeldet

    def test_berechnen_scheitert_mit_hindernis(self):
        self.position(self.abr, '50.00', '0.00', 'flaeche')
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            berechnung.berechne(self.abr, self.user)
        self.assertEqual([h['code'] for h in ctx.exception.hindernisse], ['kosten_nicht_ermittelt'])
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.mieterabrechnungen.count()), ('entwurf', 0))

    def test_nach_der_ermittlung_berechenbar(self):
        service.ermittle_kosten(self.abr, self.user)
        self.abr.refresh_from_db()
        self.assertNotEqual(self.abr.kostenbasis_hash, '')
        self.assertFalse(berechnung._kosten_veraltet(self.abr))
        self.assertTrue(berechnung.vorschau(self.abr)['berechenbar'])
        self.assertEqual(self.berechne(self.abr).status, 'berechnet')

    def test_ermittlung_ohne_buchungen_setzt_trotzdem_einen_hash(self):
        """Auch ``keine Buchungen`` ist ein ermittelter Stand (Hash ueber die leere Liste)."""
        Buchung.objects.all().delete()
        service.ermittle_kosten(self.abr, self.user)
        self.abr.refresh_from_db()
        self.assertEqual(len(self.abr.kostenbasis_hash), 64)

    def test_kostenquelle_manuell_braucht_keine_ermittlung(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(bk_kostenquelle='manuell')
        self.objekt.refresh_from_db()
        abr = MietBKAbrechnung.objects.select_related('objekt').get(pk=self.abr.pk)
        self.assertFalse(berechnung._kosten_veraltet(abr))
        self.position(abr, '50.00', '0.00', 'flaeche')
        self.assertEqual(self.berechne(abr).status, 'berechnet')

    def test_pruefen_ohne_ermittelte_kosten_hat_eigenen_code(self):
        service.ermittle_kosten(self.abr, self.user)
        self.berechne(self.abr)
        MietBKAbrechnung.objects.filter(pk=self.abr.pk).update(kostenbasis_hash='')
        with self.assertRaises(berechnung.BKAbrechnungKostenVeraltet) as ctx:
            berechnung.pruefe_abrechnung(self.abr, self.user)
        self.assertEqual(ctx.exception.fehlercode, 'kosten_nicht_ermittelt')
        self.assertIsInstance(ctx.exception, service.BKAbrechnungKonflikt)          # 409


class KostenVeraltetTest(KostenQuelleBasis):
    """B2: neue Buchung seit der Ermittlung -> Hindernis ``kosten_veraltet`` beim Berechnen/Vorschau; eigener Code beim Pruefen."""

    def setUp(self):
        super().setUp()
        service.ermittle_kosten(self.abr, self.user)
        self.abr.refresh_from_db()

    def test_stand_aktuell_keine_hindernisse(self):
        d = berechnung.vorschau(self.abr)
        self.assertTrue(d['berechenbar'], d['hindernisse'])

    def test_neue_buchung_macht_die_kosten_veraltet(self):
        self.buche('50100', '25.00', date(2027, 5, 1))
        self.assertTrue(berechnung._kosten_veraltet(self.abr))
        d = berechnung.vorschau(self.abr)
        self.assertFalse(d['berechenbar'])
        self.assertEqual(self.codes(d), ['kosten_veraltet'])
        self.assertIn('neu ermitteln', d['hindernisse'][0]['meldung'])

    def test_berechnen_scheitert_und_aendert_nichts(self):
        self.berechne(self.abr)
        self.buche('50100', '25.00', date(2027, 5, 1))
        hash_vorher = self.abr.vorschau_hash
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            berechnung.berechne(self.abr, self.user)
        self.assertEqual([h['code'] for h in ctx.exception.hindernisse], ['kosten_veraltet'])
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.vorschau_hash), ('berechnet', hash_vorher))

    def test_pruefen_hat_eigenen_code_statt_endlosem_neu_berechnen(self):
        self.berechne(self.abr)
        self.buche('50100', '25.00', date(2027, 5, 1))
        with self.assertRaises(berechnung.BKAbrechnungKostenVeraltet) as ctx:
            berechnung.pruefe_abrechnung(self.abr, self.user)
        self.assertEqual(ctx.exception.fehlercode, 'kosten_veraltet')
        self.assertIn('Kosten neu ermitteln', ctx.exception.messages[0])
        self.assertIsInstance(ctx.exception, berechnung.BKAbrechnungVeraltet)
        # erneutes Berechnen allein hilft nicht (Hindernis), die Kostenermittlung schon
        with self.assertRaises(berechnung.BKAbrechnungHindernisse):
            berechnung.berechne(self.abr, self.user)
        service.ermittle_kosten(self.abr, self.user)
        self.berechne(self.abr)
        self.assertEqual(berechnung.pruefe_abrechnung(self.abr, self.user).status, 'geprueft')

    def test_gleiche_zahlen_aber_andere_buchungen_werden_erkannt(self):
        """Buchung gleichen Betrags auf demselben Konto ersetzt eine andere: der Hash hat die Buchungs-ID."""
        self.berechne(self.abr)
        b = Buchung.objects.filter(objekt=self.objekt).first()
        Buchung.objects.filter(pk=b.pk).delete()
        self.buche('50100', '100.00', date(2027, 3, 1))
        with self.assertRaises(berechnung.BKAbrechnungKostenVeraltet):
            berechnung.pruefe_abrechnung(self.abr, self.user)

    def test_rest_pruefen_409_mit_code(self):
        self.berechne(self.abr)
        self.buche('50100', '25.00', date(2027, 5, 1))
        r = self.client.post(f'{BASIS}/bk/abrechnungen/{self.abr.pk}/pruefen/', {}, format='json')
        self.assertEqual(r.status_code, 409, r.data)
        self.assertEqual(r.data['code'], 'kosten_veraltet')
        self.assertIn('Kosten neu ermitteln', r.data['error'])

    def test_rest_berechne_400_mit_hindernisliste(self):
        self.buche('50100', '25.00', date(2027, 5, 1))
        r = self.client.post(f'{BASIS}/bk/abrechnungen/{self.abr.pk}/berechne/', {}, format='json')
        self.assertEqual(r.status_code, 400, r.data)
        self.assertEqual([h['code'] for h in r.data['hindernisse']], ['kosten_veraltet'])

    def test_rest_vorschau_zeigt_hindernis(self):
        self.buche('50100', '25.00', date(2027, 5, 1))
        d = self.client.get(f'{BASIS}/bk/abrechnungen/{self.abr.pk}/vorschau/').data
        self.assertEqual((d['berechenbar'], [h['code'] for h in d['hindernisse']]), (False, ['kosten_veraltet']))

    def test_rest_pruefen_ohne_ermittlung_code(self):
        self.berechne(self.abr)
        MietBKAbrechnung.objects.filter(pk=self.abr.pk).update(kostenbasis_hash='')
        r = self.client.post(f'{BASIS}/bk/abrechnungen/{self.abr.pk}/pruefen/', {}, format='json')
        self.assertEqual((r.status_code, r.data['code']), (409, 'kosten_nicht_ermittelt'))


class KostenbasisHashTest(BerechnungsBasis):
    """W1: der Hash deckt Belegwerte, Rechnung und Kontozuordnung ab."""

    @staticmethod
    def teil(**kw):
        felder = dict(buchung_id='b1', kontonummer='50100', kontoname='Hauswart', gebucht=D('1000.00'), netto=D('1000.00'), ust=D('190.00'),
                      brutto=D('1190.00'), rechnung_id='r1', kz_info='voll', grund=None)
        felder.update(kw)
        return _Teil(**felder)

    @staticmethod
    def zuordnung(**kw):
        felder = dict(pk='z1', kostenart_id=1, schluessel_art='flaeche', verteilerschluessel_id='vs1', umlegen=True)
        felder.update(kw)
        return SimpleNamespace(**felder)

    def hash(self, teile=None, z=None):
        return kostenbasis_hash(teile or [self.teil()], {'50100': z or self.zuordnung()})

    def test_stabil(self):
        self.assertEqual(self.hash(), self.hash())

    def test_jede_teil_angabe_zaehlt(self):
        basis = self.hash()
        for aenderung in ({'rechnung_id': 'r2'}, {'netto': D('999.00')}, {'ust': D('191.00')}, {'brutto': D('1191.00')}, {'gebucht': D('999.00')},
                          {'buchung_id': 'b2'}, {'rechnung_id': None}):
            self.assertNotEqual(self.hash([self.teil(**aenderung)]), basis, aenderung)

    def test_jede_zuordnungs_angabe_zaehlt(self):
        basis = self.hash()
        for aenderung in ({'pk': 'z2'}, {'kostenart_id': 2}, {'schluessel_art': 'einheiten'}, {'verteilerschluessel_id': 'vs2'},
                          {'verteilerschluessel_id': None}, {'umlegen': False}):
            self.assertNotEqual(self.hash(z=self.zuordnung(**aenderung)), basis, aenderung)

    def test_reihenfolge_egal(self):
        a, b = self.teil(buchung_id='b1'), self.teil(buchung_id='b2', gebucht=D('5.00'), netto=D('5.00'), ust=D('0.00'), brutto=D('5.00'))
        self.assertEqual(self.hash([a, b]), self.hash([b, a]))

    def test_schluesselwechsel_am_konto_macht_die_kosten_veraltet(self):
        self.vertrag_abr(self.e1)
        abr = self.abrechnung(kosten_ermittelt=False)
        z = BKKostenzuordnung.objects.get(objekt=self.objekt, kontonummer='50100')
        self.buche('50100', '100.00', date(2027, 3, 1))
        service.ermittle_kosten(abr, self.user)
        abr.refresh_from_db()
        self.assertFalse(berechnung._kosten_veraltet(abr))
        BKKostenzuordnung.objects.filter(pk=z.pk).update(schluessel_art='einheiten')
        self.assertTrue(berechnung._kosten_veraltet(abr))

    def test_umlegen_ausschalten_macht_die_kosten_veraltet(self):
        self.vertrag_abr(self.e1)
        abr = self.abrechnung(kosten_ermittelt=False)
        self.buche('50100', '100.00', date(2027, 3, 1))
        service.ermittle_kosten(abr, self.user)
        abr.refresh_from_db()
        BKKostenzuordnung.objects.filter(objekt=self.objekt, kontonummer='50100').update(umlegen=False)
        self.assertTrue(berechnung._kosten_veraltet(abr))

    def test_personenkonto_steckt_im_vorschau_hash(self):
        from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
        v = self.vertrag_abr(self.e1, konto=False)
        abr = self.abrechnung()
        self.position(abr, '100.00', '0.00', 'flaeche')
        ohne = self.rechne(abr).vorschau_hash
        personenkonto_fuer_mietvertrag_anlegen(v)
        self.assertNotEqual(self.rechne(abr).vorschau_hash, ohne)


class HeizkostenHinweisTest(BerechnungsBasis):
    """W6: Hinweistext, Unterdrueckung bei vorhandener Verteilung, Doppelumlage als Hindernis."""

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1)
        self.v2 = self.vertrag_abr(self.e2)
        BKKostenzuordnung.objects.filter(objekt=self.objekt, kontonummer='50320').update(schluessel_art='extern', verteilerschluessel=None)
        self.abr = self.abrechnung()

    def hinweise(self):
        return stammdaten.bk_hindernisse(self.objekt, VON, BIS, MietBKAbrechnung.objects.get(pk=self.abr.pk))

    def heiz(self):
        return [h for h in self.hinweise() if h['code'] == 'heizkosten_extern_ohne_daten']

    def test_text_nennt_position_und_externe_verteilung(self):
        self.buche('50320', '800.00', date(2027, 3, 1))
        service.ermittle_kosten(self.abr, self.user)                      # Position Konto 50320 (Schluessel extern, noch ohne Verteilung)
        h = self.heiz()
        self.assertEqual(len(h), 1)
        self.assertEqual((h[0]['schwere'], h[0]['konto']), ('warnung', '50320'))
        self.assertIn('Messdienst-Beträge an der Position Konto 50320 als externe Verteilung erfassen', h[0]['meldung'])

    def test_ohne_position_nennt_der_text_das_erste_extern_konto(self):
        h = self.heiz()
        self.assertEqual(len(h), 1)
        self.assertIn('Messdienst-Beträge an der Position Konto 50300 als externe Verteilung erfassen', h[0]['meldung'])

    def test_manuelle_extern_position_ohne_verteilung_unterdrueckt_nicht(self):
        self.position(self.abr, '800.00', '0.00', 'extern', 'heizung', konto='50320', quelle='extern_heizkosten')
        self.assertEqual(len(self.heiz()), 1)

    def test_mit_verteilung_an_allen_extern_positionen_entfaellt_der_hinweis(self):
        p = self.position(self.abr, '800.00', '0.00', 'extern', 'heizung', konto='50320', quelle='extern_heizkosten')
        berechnung.setze_externe_verteilung(
            p, {str(self.v1.pk): {'betrag_netto': '300.00', 'betrag_brutto': '300.00'}, str(self.v2.pk): {'betrag_netto': '500.00', 'betrag_brutto': '500.00'}},
            self.user, 'Abrechnung des Messdienstes 2027',
        )
        self.assertEqual(self.heiz(), [])

    def test_eine_position_ohne_verteilung_haelt_den_hinweis_aufrecht(self):
        p1 = self.position(self.abr, '800.00', '0.00', 'extern', 'heizung', konto='50320', quelle='extern_heizkosten')
        self.position(self.abr, '100.00', '0.00', 'extern', 'heizung', bezeichnung='Warmwasser', konto='50321', quelle='extern_heizkosten')
        berechnung.setze_externe_verteilung(
            p1, {str(self.v1.pk): {'betrag_netto': '800.00', 'betrag_brutto': '800.00'}}, self.user, 'Abrechnung des Messdienstes 2027',
        )
        self.assertEqual(len(self.heiz()), 1)

    def test_doppelumlage_buchungen_und_extern_ist_hindernis(self):
        self.buche('50320', '800.00', date(2027, 3, 1))
        service.ermittle_kosten(self.abr, self.user)
        self.position(self.abr, '800.00', '0.00', 'extern', 'heizung', konto='50320', quelle='extern_heizkosten')
        h = [x for x in self.hinweise() if x['code'] == 'heizkosten_doppelt_umgelegt']
        self.assertEqual((len(h), h[0]['schwere'], h[0]['konto']), (1, 'hindernis', '50320'))
        d = berechnung.vorschau(self.abr)
        self.assertFalse(d['berechenbar'])
        self.assertIn('heizkosten_doppelt_umgelegt', [x['code'] for x in d['hindernisse']])
        with self.assertRaises(berechnung.BKAbrechnungHindernisse):
            berechnung.berechne(self.abr, self.user)

    def test_keine_doppelumlage_bei_anderem_konto_oder_ausgeschalteter_umlage(self):
        self.buche('50320', '800.00', date(2027, 3, 1))
        service.ermittle_kosten(self.abr, self.user)
        self.position(self.abr, '10.00', '0.00', 'extern', 'heizung', konto='50321', quelle='extern_heizkosten')
        extra = self.position(self.abr, '10.00', '0.00', 'extern', 'heizung', bezeichnung='Heizung 2', konto='50320', quelle='extern_heizkosten')
        MietBKKostenposition.objects.filter(pk=extra.pk).update(umlegen=False)
        self.assertEqual([x for x in self.hinweise() if x['code'] == 'heizkosten_doppelt_umgelegt'], [])

    def test_loeschen_einer_der_beiden_positionen_behebt_das_hindernis(self):
        self.buche('50320', '800.00', date(2027, 3, 1))
        service.ermittle_kosten(self.abr, self.user)
        p = self.position(self.abr, '800.00', '0.00', 'extern', 'heizung', konto='50320', quelle='extern_heizkosten')
        service.loesche_kostenposition(self.abr, p.pk)
        self.assertEqual([x for x in self.hinweise() if x['code'] == 'heizkosten_doppelt_umgelegt'], [])


class AufwandGegenBelegTest(ZuordnungenMixin, VorsteuerBasis):
    """W8: Summe gebucht je Position, Abweichung mit Grund, Fallback 'Konto nicht im Beleg'."""

    def abweichung(self, p):
        return p['herkunft']['abweichung']

    def info(self, e, konto='50100'):
        return [h for h in e.hinweise if h['code'] == 'abweichung_aufwand_beleg' and h['konto'] == konto]

    def test_voll_gebucht_netto_beleg_brutto_grund_vorsteuer(self):
        self.gezahlt()
        e = self.kosten()
        p = self.pos(e)
        self.assertEqual(p['herkunft']['summe_gebucht'], '1000.00')
        self.assertEqual(self.abweichung(p), {'betrag': '190.00', 'gruende': ['vorsteuer_voll']})
        h = self.info(e)
        self.assertEqual((len(h), h[0]['schwere'], h[0]['art']), (1, 'info', 'info'))
        self.assertIn('Vorsteuer voll abgezogen', h[0]['meldung'])
        self.assertIn('1.000,00', h[0]['meldung'])
        self.assertIn('1.190,00', h[0]['meldung'])

    def test_nicht_ohne_abweichung_kein_hinweis(self):
        self.gezahlt(kz='nicht')
        e = self.kosten()
        p = self.pos(e)
        self.assertEqual(p['herkunft']['summe_gebucht'], '1190.00')
        self.assertEqual(self.abweichung(p), {'betrag': '0.00', 'gruende': []})
        self.assertEqual(self.info(e), [])

    def test_skonto_nicht_grund_skonto(self):
        self.gezahlt(kz='nicht', skonto=('2.00', '23.80'))
        e = self.kosten()
        p = self.pos(e)
        self.assertEqual(p['herkunft']['summe_gebucht'], '1166.20')
        self.assertEqual(self.abweichung(p), {'betrag': '0.00', 'gruende': ['skonto_oder_teilzahlung']})
        self.assertEqual(len(self.info(e)), 1)

    def test_skonto_voll_beide_gruende(self):
        self.gezahlt(skonto=('2.00', '23.80'))
        p = self.pos(self.kosten())
        self.assertEqual(p['herkunft']['summe_gebucht'], '980.00')
        self.assertEqual(self.abweichung(p), {'betrag': '186.20', 'gruende': ['skonto_oder_teilzahlung', 'vorsteuer_voll']})

    def test_gutschrift_voll_negativ(self):
        self.gezahlt(gutschrift=True)
        p = self.pos(self.kosten())
        self.assertEqual((p['herkunft']['summe_gebucht'], self.abweichung(p)['betrag']), ('-1000.00', '-190.00'))

    def test_summe_je_buchung_im_herkunft_eintrag(self):
        self.gezahlt()
        p = self.pos(self.kosten())
        eintrag = p['herkunft']['buchungen'][0]
        self.assertEqual((eintrag['gebucht'], eintrag['abweichung'], eintrag['grund']), ('1000.00', ['vorsteuer_voll'], None))

    def test_konto_nicht_im_beleg_fallback_mit_warnung(self):
        """Buchung auf 50200 gehoert zu einer Rechnung, deren Positionen nur 50100 nennen: Verhaeltnis der ganzen Rechnung, Grund und Warnung."""
        r = self.gezahlt(kz='nicht')
        gegen = r.aufwand_buchung.haben_konto
        Buchung.objects.create(
            objekt=self.objekt, soll_konto=self.k50200, haben_konto=gegen, betrag=D('119.00'), buchungsdatum=date(2027, 6, 1), status='festgeschrieben',
            wirtschaftsjahr=self.wj, wirtschaftsjahr_nr=self.wj.jahr, eingangsrechnung=r,
        )
        e = self.kosten()
        p = self.pos(e, '50200')
        self.assertEqual((p['betrag_netto'], p['ust_beleg'], p['betrag_brutto']), (D('100.00'), D('19.00'), D('119.00')))       # 1000/1190 der ganzen Rechnung
        self.assertEqual(p['herkunft']['buchungen'][0]['grund'], 'konto_nicht_im_beleg')
        self.assertIn('konto_nicht_im_beleg', p['herkunft']['abweichung']['gruende'])
        warn = [h for h in e.hinweise if h['code'] == 'konto_nicht_im_beleg']
        self.assertEqual((len(warn), warn[0]['schwere'], warn[0]['konto']), (1, 'warnung', '50200'))
        self.assertEqual(e.ohne_beleg_ust, [])                                  # keine falsche Meldung "ohne Beleg-USt"

    def test_konto_im_beleg_hat_diesen_grund_nicht(self):
        self.gezahlt(kz='nicht')
        e = self.kosten()
        self.assertEqual([h for h in e.hinweise if h['code'] == 'konto_nicht_im_beleg'], [])


class VorschauKostenpositionenTest(BerechnungsBasis):

    def test_vorschau_zeigt_summe_gebucht_und_abweichung(self):
        self.vertrag_abr(self.e1)
        abr = self.abrechnung(kosten_ermittelt=False)
        self.buche('50100', '100.00', date(2027, 3, 1))
        service.ermittle_kosten(abr, self.user)
        self.position(abr, '10.00', '1.90', 'flaeche', 'hauswart', bezeichnung='Handeintrag')
        d = berechnung.vorschau(abr)
        positionen = {p['bezeichnung']: p for p in d['kostenpositionen']}
        auto = next(p for p in d['kostenpositionen'] if p['quelle'] == 'buchungen')
        self.assertEqual((auto['summe_gebucht'], auto['abweichung']['betrag'], auto['kontonummer']), ('100.00', '0.00', '50100'))
        hand = positionen['Handeintrag']
        self.assertEqual((hand['summe_gebucht'], hand['abweichung'], hand['betrag_brutto']), (None, None, '11.90'))


class AusgleichStornoTest(ZuordnungenMixin, AnteiligBasis):
    """W9: Beine des Vorsteuer-Ausgleichs zaehlen nicht - auch deren Storno-Gegenbuchungen nicht, selbst wenn sie den Ausgleich nicht tragen."""

    def setUp(self):
        super().setUp()
        r = self.anteilig()
        self.bezahlen(r)
        self.ausgleich = VorsteuerAusgleich.objects.create(
            objekt=self.objekt, jahr=2027, schluessel_endgueltig=self.schluessel, quote_endgueltig=D('45.00'), status='verbucht', vorschau_hash='x' * 64,
            summe_vst_gebucht=D('76.00'), summe_vst_soll=D('85.50'), summe_differenz=D('9.50'), anzahl_rechnungen=1, belegnr='VSTA-2027-T-01',
            erstellt_von=self.user,
        )
        self.bein = Buchung.objects.create(
            objekt=self.objekt, soll_konto=self.k1576, haben_konto=self.k50100, betrag=D('9.50'), buchungsdatum=date(2027, 12, 31), status='storniert',
            steuer_kz='vorsteuer', ust_satz=D('19.00'), vorsteuer_ausgleich=self.ausgleich, wirtschaftsjahr=self.wj,
        )

    def storno(self, **kw):
        return Buchung.objects.create(
            objekt=self.objekt, soll_konto=self.k50100, haben_konto=self.k1576, betrag=D('9.50'), buchungsdatum=date(2027, 12, 31), status='festgeschrieben',
            wirtschaftsjahr=self.wj, storno_von=self.bein, **kw,
        )

    def pruefe(self, anzahl, summe):
        e = self.kosten()
        self.assertEqual(self.werte(self.pos(e)), (D('1000.00'), D('190.00'), D('1190.00')))
        self.assertEqual([(h['code'], h['anzahl'], h['summe']) for h in e.hinweise if h['code'] == 'vorsteuer_ausgleich_ausgeschlossen'],
                         [('vorsteuer_ausgleich_ausgeschlossen', anzahl, summe)])

    def test_gegenbuchung_mit_ausgleich_zaehlt_nicht(self):
        self.storno(vorsteuer_ausgleich=self.ausgleich, steuer_kz='vorsteuer', ust_satz=D('19.00'))
        self.pruefe(2, D('0.00'))

    def test_gegenbuchung_ohne_ausgleichsverweis_zaehlt_ueber_das_original_nicht(self):
        self.storno()
        self.pruefe(2, D('0.00'))

    def test_normale_storno_gegenbuchung_einer_normalen_buchung_zaehlt_weiter(self):
        """Gegenprobe: Storno einer gewoehnlichen Kostenbuchung wird nicht ausgeschlossen (Original + Gegenbuchung saldieren sich)."""
        normal = Buchung.objects.filter(objekt=self.objekt, soll_konto=self.k50100, vorsteuer_ausgleich__isnull=True).first()
        self.assertIsNotNone(normal)
        Buchung.objects.create(
            objekt=self.objekt, soll_konto=normal.haben_konto, haben_konto=normal.soll_konto, betrag=normal.betrag, buchungsdatum=normal.buchungsdatum,
            status='festgeschrieben', wirtschaftsjahr=self.wj, wirtschaftsjahr_nr=self.wj.jahr, storno_von=normal,
        )
        Buchung.objects.filter(pk=normal.pk).update(status='storniert')
        e = self.kosten()
        self.assertEqual(e.positionen, [])                                            # saldiert sich auf null
