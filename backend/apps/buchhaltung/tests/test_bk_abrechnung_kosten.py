"""Phase 6b-1: Kostenermittlung aus den Buchungen - Zeitraum (Abflussprinzip), Storno, Zuordnung am Stichtag, Hash, Speichern."""
from datetime import date

from apps.buchhaltung.models import Buchung, MietBKKostenposition
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services.bk_kostenermittlung_service import ermittle_kostenpositionen
from apps.buchhaltung.tests.bk_abrechnung_basis import AbrBasis, BIS, D, VON, roh_abrechnungen
from apps.konten.models import Konto


class KostenBasis(AbrBasis):

    def setUp(self):
        super().setUp()
        self.z50100 = self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='einheiten')

    def kosten(self, von=VON, bis=BIS):
        return ermittle_kostenpositionen(self.objekt, von, bis)

    def position(self, ergebnis, konto):
        treffer = [p for p in ergebnis.positionen if p['kontonummer'] == konto]
        self.assertEqual(len(treffer), 1, f'Position {konto}: {len(treffer)} Treffer')
        return treffer[0]

    def werte(self, p):
        return p['betrag_netto'], p['ust_beleg'], p['betrag_brutto']


class ZeitraumTest(KostenBasis):
    """Abflussprinzip (N2): es zaehlt das Buchungsdatum im Zeitraum, beide Tage inklusive."""

    def test_grenzen_sind_inklusive(self):
        self.buche('50100', '10.00', date(2026, 12, 31))
        self.buche('50100', '20.00', date(2027, 1, 1))
        self.buche('50100', '30.00', date(2027, 12, 31))
        self.buche('50100', '40.00', date(2028, 1, 1))
        p = self.position(self.kosten(), '50100')
        self.assertEqual(p['betrag_brutto'], D('50.00'))

    def test_teilzeitraum(self):
        self.buche('50100', '10.00', date(2027, 3, 31))
        self.buche('50100', '20.00', date(2027, 4, 1))
        self.buche('50100', '30.00', date(2027, 6, 30))
        self.buche('50100', '40.00', date(2027, 7, 1))
        self.assertEqual(self.position(self.kosten(date(2027, 4, 1), date(2027, 6, 30)), '50100')['betrag_brutto'], D('50.00'))

    def test_belegdatum_zaehlt_nicht(self):
        self.buche('50100', '10.00', date(2027, 3, 1), belegdatum=date(2026, 11, 1))
        self.buche('50100', '20.00', date(2028, 1, 5), belegdatum=date(2027, 11, 1))
        self.assertEqual(self.position(self.kosten(), '50100')['betrag_brutto'], D('10.00'))

    def test_ohne_buchungen_keine_positionen(self):
        e = self.kosten()
        self.assertEqual((e.positionen, e.nicht_umgelegt, e.ohne_beleg_ust), ([], [], []))

    def test_ende_vor_beginn(self):
        with self.assertRaises(ValueError):
            self.kosten(BIS, VON)


class BuchungsauswahlTest(KostenBasis):

    def test_summe_je_konto_und_mehrere_konten(self):
        self.zuordnung('50200', 'strassenreinigung_muell', vs=None, schluessel_art='einheiten')
        self.buche('50100', '10.00', date(2027, 2, 1))
        self.buche('50100', '5.50', date(2027, 3, 1))
        self.buche('50200', '7.00', date(2027, 3, 1))
        e = self.kosten()
        self.assertEqual([p['kontonummer'] for p in e.positionen], ['50100', '50200'])
        self.assertEqual(self.position(e, '50100')['betrag_brutto'], D('15.50'))
        self.assertEqual(self.position(e, '50200')['betrag_brutto'], D('7.00'))

    def test_position_traegt_kostenart_schluessel_und_bezeichnung(self):
        self.buche('50100', '10.00', date(2027, 2, 1))
        p = self.position(self.kosten(), '50100')
        self.assertEqual((p['kostenart'], p['schluessel'], p['quelle'], p['umlegen']), (self.art('hauswart'), 'einheiten', 'buchungen', True))
        self.assertIn('Hausmeister', p['bezeichnung'])
        self.assertTrue(p['bezeichnung'].startswith('50100'))

    def test_konten_ausserhalb_50000_bis_55999_zaehlen_nicht(self):
        self.buche('13600', '99.00', date(2027, 2, 1), gegenkonto='15900')
        self.buche('15900', '99.00', date(2027, 2, 1), gegenkonto='13600')
        e = self.kosten()
        self.assertEqual((e.positionen, e.nicht_umgelegt), ([], []))

    def test_haben_seite_ist_gutschrift(self):
        self.buche('50100', '100.00', date(2027, 2, 1))
        self.buche('50100', '30.00', date(2027, 3, 1), gutschrift=True)
        self.assertEqual(self.position(self.kosten(), '50100')['betrag_brutto'], D('70.00'))

    def test_buchung_zwischen_zwei_kostenkonten_zaehlt_je_bein(self):
        self.zuordnung('50200', 'strassenreinigung_muell', vs=None, schluessel_art='einheiten')
        self.buche('50100', '40.00', date(2027, 2, 1), gegenkonto='50200')
        e = self.kosten()
        self.assertEqual(self.position(e, '50100')['betrag_brutto'], D('40.00'))
        self.assertEqual(self.position(e, '50200')['betrag_brutto'], D('-40.00'))

    def test_andere_objekte_zaehlen_nicht(self):
        from apps.buchhaltung.tests.bk_basis import lege_objekt, lege_wj_mit_kontenrahmen
        anderes = lege_objekt('990689')
        wj = lege_wj_mit_kontenrahmen(anderes)
        Buchung.objects.create(
            objekt=anderes, soll_konto=Konto.objects.get(wirtschaftsjahr=wj, kontonummer='50100'),
            haben_konto=Konto.objects.get(wirtschaftsjahr=wj, kontonummer='15900'), betrag=D('77'), buchungsdatum=date(2027, 2, 1),
            status='festgeschrieben', wirtschaftsjahr=wj,
        )
        self.assertEqual(self.kosten().positionen, [])

    def test_entwuerfe_zaehlen_nicht_und_werden_gemeldet(self):
        self.buche('50100', '10.00', date(2027, 2, 1))
        self.buche('50100', '99.00', date(2027, 2, 2), status='entwurf')
        e = self.kosten()
        self.assertEqual(self.position(e, '50100')['betrag_brutto'], D('10.00'))
        self.assertEqual([(h['code'], h['anzahl']) for h in e.hinweise], [('entwurf_buchungen_ignoriert', 1)])
        self.assertEqual(e.hinweise[0]['schwere'], 'warnung')

    def test_nur_entwurf_ergibt_keine_position(self):
        self.buche('50100', '99.00', date(2027, 2, 2), status='entwurf')
        self.assertEqual(self.kosten().positionen, [])

    def test_sammelbuchung_ohne_konto_beine_wird_nicht_gezaehlt(self):
        Buchung.objects.create(objekt=self.objekt, betrag=D('500'), buchungsdatum=date(2027, 2, 1), status='festgeschrieben', wirtschaftsjahr=self.wj)
        self.assertEqual(self.kosten().positionen, [])


class StornoTest(KostenBasis):
    """Storno saldiert sich ueber die Gegenbuchung: Original (status storniert) und Gegenbuchung zaehlen je mit ihrem Datum."""

    def storniere(self, original, datum, **kw):
        Buchung.objects.filter(pk=original.pk).update(status='storniert')
        return Buchung.objects.create(
            objekt=self.objekt, soll_konto=original.haben_konto, haben_konto=original.soll_konto, betrag=original.betrag, buchungsdatum=datum,
            status='festgeschrieben', storno_von=original, wirtschaftsjahr=self.wj, **kw,
        )

    def test_storno_im_selben_zeitraum_hebt_sich_auf(self):
        b = self.buche('50100', '100.00', date(2027, 2, 1))
        self.storniere(b, date(2027, 2, 10))
        self.buche('50100', '25.00', date(2027, 3, 1))
        self.assertEqual(self.position(self.kosten(), '50100')['betrag_brutto'], D('25.00'))

    def test_nur_storno_gegenbuchung_ergibt_keine_position_wenn_saldo_null(self):
        b = self.buche('50100', '100.00', date(2027, 2, 1))
        self.storniere(b, date(2027, 2, 2))
        self.assertEqual(self.kosten().positionen, [])

    def test_storno_im_folgezeitraum_ist_eine_gutschrift_dort(self):
        b = self.buche('50100', '100.00', date(2027, 2, 1))
        self.storniere(b, date(2027, 5, 1))
        self.assertEqual(self.position(self.kosten(date(2027, 1, 1), date(2027, 3, 31)), '50100')['betrag_brutto'], D('100.00'))
        self.assertEqual(self.position(self.kosten(date(2027, 4, 1), date(2027, 6, 30)), '50100')['betrag_brutto'], D('-100.00'))

    def test_storno_zusammen_ueber_das_ganze_jahr_null(self):
        b = self.buche('50100', '100.00', date(2027, 2, 1))
        self.storniere(b, date(2027, 5, 1))
        self.assertEqual(self.kosten().positionen, [])


class ZuordnungTest(KostenBasis):

    def test_konto_ohne_zuordnung_ist_nicht_umgelegt(self):
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='50900', kontoname='Neu')
        self.buche('50900', '300.00', date(2027, 2, 1))
        e = self.kosten()
        self.assertEqual(e.positionen, [])
        self.assertEqual([(k['kontonummer'], k['grund'], k['betrag_brutto']) for k in e.nicht_umgelegt], [('50900', 'keine_zuordnung', D('300.00'))])
        self.assertEqual(e.summe_nicht_umgelegt_brutto, D('300.00'))
        self.assertEqual(e.ohne_beleg_ust, [])                       # W1 betrifft nur die umgelegten Positionen

    def test_umlegen_false_ist_nicht_umgelegt(self):
        self.z50100.umlegen = False
        self.z50100.save()
        self.buche('50100', '80.00', date(2027, 2, 1))
        e = self.kosten()
        self.assertEqual(e.positionen, [])
        self.assertEqual([(k['kontonummer'], k['grund']) for k in e.nicht_umgelegt], [('50100', 'umlegen_aus')])

    def test_zuordnung_am_stichtag_massgeblich(self):
        self.buche('50100', '80.00', date(2027, 8, 1))
        self.zuordnung('50100', 'hauswart', vs=None, umlegen=False, gueltig_ab=date(2027, 7, 1))
        self.assertEqual(self.position(self.kosten(date(2027, 1, 1), date(2027, 12, 31)), '50100')['betrag_brutto'], D('80.00'))   # Stichtag 1.1.
        e = self.kosten(date(2027, 7, 1), date(2027, 12, 31))                                                                       # Stichtag 1.7.
        self.assertEqual(e.positionen, [])
        self.assertEqual(e.nicht_umgelegt[0]['grund'], 'umlegen_aus')

    def test_zuordnung_ab_spaeterem_datum_gilt_nicht(self):
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='50900', kontoname='Neu')
        self.zuordnung('50900', 'hauswart', vs=None, schluessel_art='einheiten', gueltig_ab=date(2027, 7, 1))
        self.buche('50900', '10.00', date(2027, 2, 1))
        self.assertEqual(self.kosten().positionen, [])
        self.assertEqual(self.kosten().nicht_umgelegt[0]['grund'], 'keine_zuordnung')

    def test_verwaltungskonto_mit_gewerbeart(self):
        self.zuordnung('55100', 'verwaltung', vs=None, schluessel_art='flaeche')
        self.buche('55100', '120.00', date(2027, 2, 1))
        p = self.position(self.kosten(), '55100')
        self.assertEqual((p['kostenart'], p['betrag_brutto']), (self.art('verwaltung'), D('120.00')))

    def test_nicht_umgelegte_sind_nie_in_den_positionen_und_nicht_im_hash(self):
        self.buche('50100', '10.00', date(2027, 2, 1))
        h1 = self.kosten().kostenbasis_hash
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='50900', kontoname='Neu')
        self.buche('50900', '300.00', date(2027, 2, 1))
        self.assertEqual(self.kosten().kostenbasis_hash, h1)


class OhneBelegTest(KostenBasis):

    def test_ohne_rechnung_netto_gleich_brutto_ust_null(self):
        b = self.buche('50100', '119.00', date(2027, 2, 1))
        e = self.kosten()
        p = self.position(e, '50100')
        self.assertEqual(self.werte(p), (D('119.00'), D('0.00'), D('119.00')))
        self.assertEqual(p['vorsteuer_kz_info'], 'ohne_beleg')
        self.assertEqual([(t['buchung_id'], t['betrag'], t['grund']) for t in e.ohne_beleg_ust], [(b.pk, D('119.00'), 'ohne_beleg')])

    def test_herkunft_enthaelt_buchungs_ids(self):
        b1 = self.buche('50100', '10.00', date(2027, 2, 1))
        b2 = self.buche('50100', '20.00', date(2027, 3, 1))
        p = self.position(self.kosten(), '50100')
        self.assertEqual({x['buchung_id'] for x in p['herkunft']['buchungen']}, {str(b1.pk), str(b2.pk)})
        self.assertEqual(p['herkunft']['zuordnung_id'], str(self.z50100.pk))
        self.assertEqual(p['herkunft']['stichtag'], '2027-01-01')
        self.assertTrue(all(x['rechnung_id'] is None for x in p['herkunft']['buchungen']))


class HashTest(KostenBasis):

    def test_stabil_bei_gleichem_stand(self):
        self.buche('50100', '10.00', date(2027, 2, 1))
        self.buche('50100', '20.00', date(2027, 3, 1))
        h = self.kosten().kostenbasis_hash
        self.assertEqual(len(h), 64)
        self.assertEqual(self.kosten().kostenbasis_hash, h)

    def test_aendert_sich_bei_neuer_buchung(self):
        self.buche('50100', '10.00', date(2027, 2, 1))
        h = self.kosten().kostenbasis_hash
        self.buche('50100', '0.01', date(2027, 12, 31))
        self.assertNotEqual(self.kosten().kostenbasis_hash, h)

    def test_aendert_sich_bei_anderem_betrag_und_anderem_konto(self):
        b = self.buche('50100', '10.00', date(2027, 2, 1))
        h = self.kosten().kostenbasis_hash
        Buchung.objects.filter(pk=b.pk).update(betrag=D('10.01'))
        h2 = self.kosten().kostenbasis_hash
        self.assertNotEqual(h2, h)
        self.zuordnung('50200', 'strassenreinigung_muell', vs=None, schluessel_art='einheiten')
        Buchung.objects.filter(pk=b.pk).update(soll_konto=self.konto('50200'))
        self.assertNotEqual(self.kosten().kostenbasis_hash, h2)

    def test_unabhaengig_von_der_reihenfolge_der_anlage(self):
        b1 = self.buche('50100', '10.00', date(2027, 2, 1))
        b2 = self.buche('50100', '20.00', date(2027, 3, 1))
        h = self.kosten().kostenbasis_hash
        Buchung.objects.filter(pk=b1.pk).update(buchungsdatum=date(2027, 4, 1))
        Buchung.objects.filter(pk=b2.pk).update(buchungsdatum=date(2027, 1, 5))
        self.assertEqual(self.kosten().kostenbasis_hash, h)

    def test_leerer_hash_ist_stabil_und_gleich(self):
        self.assertEqual(self.kosten().kostenbasis_hash, self.kosten().kostenbasis_hash)

    def test_ausserhalb_des_zeitraums_aendert_nichts(self):
        self.buche('50100', '10.00', date(2027, 2, 1))
        h = self.kosten().kostenbasis_hash
        self.buche('50100', '10.00', date(2028, 2, 1))
        self.assertEqual(self.kosten().kostenbasis_hash, h)

    def test_storno_aendert_den_hash(self):
        b = self.buche('50100', '10.00', date(2027, 2, 1))
        h = self.kosten().kostenbasis_hash
        Buchung.objects.filter(pk=b.pk).update(status='storniert')
        Buchung.objects.create(objekt=self.objekt, soll_konto=b.haben_konto, haben_konto=b.soll_konto, betrag=b.betrag, buchungsdatum=date(2027, 2, 2),
                               status='festgeschrieben', storno_von=b, wirtschaftsjahr=self.wj)
        self.assertNotEqual(self.kosten().kostenbasis_hash, h)


class SpeichernTest(KostenBasis):
    """``ermittle_kosten`` ersetzt die automatisch ermittelten Positionen, laesst manuelle stehen, setzt Hash/Summen/Hinweise."""

    def test_befuellt_positionen_hash_summe_und_hinweise(self):
        self.buche('50100', '10.00', date(2027, 2, 1))
        abr = self.abrechnung()
        ergebnis = service.ermittle_kosten(abr, self.user)
        abr.refresh_from_db()
        self.assertEqual((ergebnis['positionen'], ergebnis['kostenbasis_hash']), (1, abr.kostenbasis_hash))
        p = MietBKKostenposition.objects.get(abrechnung=abr)
        self.assertEqual((p.quelle, p.kontonummer, p.betrag_brutto, p.erstellt_von), ('buchungen', '50100', D('10.00'), self.user))
        self.assertEqual(abr.summe_kosten, D('10.00'))
        self.assertTrue(isinstance(abr.hinweise, list) and abr.hinweise)
        self.assertEqual(abr.status, 'entwurf')

    def test_zweiter_lauf_ersetzt_die_automatischen_positionen(self):
        self.buche('50100', '10.00', date(2027, 2, 1))
        abr = self.abrechnung()
        service.ermittle_kosten(abr, self.user)
        self.buche('50100', '5.00', date(2027, 3, 1))
        service.ermittle_kosten(abr, self.user)
        positionen = MietBKKostenposition.objects.filter(abrechnung=abr)
        self.assertEqual([p.betrag_brutto for p in positionen], [D('15.00')])

    def test_manuelle_positionen_bleiben_stehen(self):
        self.buche('50100', '10.00', date(2027, 2, 1))
        abr = self.abrechnung()
        service.lege_kostenposition_manuell_an(abr, self.art('heizung'), '50320', 'Heizkosten', '1000', '190', 'extern', 'Abrechnung des Messdienstes', 'extern_heizkosten', self.user)
        service.ermittle_kosten(abr, self.user)
        service.ermittle_kosten(abr, self.user)
        self.assertEqual(sorted(MietBKKostenposition.objects.filter(abrechnung=abr).values_list('quelle', flat=True)), ['buchungen', 'extern_heizkosten'])
        abr.refresh_from_db()
        self.assertEqual(abr.summe_kosten, D('1200.00'))                    # 10 + 1190 brutto

    def test_nicht_umlagefaehig_summe(self):
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='50900', kontoname='Neu')
        self.buche('50900', '300.00', date(2027, 2, 1))
        abr = self.abrechnung()
        service.ermittle_kosten(abr, self.user)
        abr.refresh_from_db()
        self.assertEqual((abr.summe_nicht_umlagefaehig, abr.summe_kosten), (D('300.00'), D('0.00')))

    def test_kostenquelle_manuell_wird_abgelehnt(self):
        from django.core.exceptions import ValidationError
        self.objekt.bk_kostenquelle = 'manuell'
        self.objekt.save()
        abr = self.abrechnung()
        with self.assertRaises(ValidationError) as ctx:
            service.ermittle_kosten(abr, self.user)
        self.assertIn('manuell', ctx.exception.messages[0])

    def test_buchungen_bleiben_unveraendert(self):
        self.buche('50100', '10.00', date(2027, 2, 1))
        vorher = list(Buchung.objects.order_by('pk').values_list('pk', 'betrag', 'status'))
        abr = self.abrechnung()
        service.ermittle_kosten(abr, self.user)
        self.assertEqual(list(Buchung.objects.order_by('pk').values_list('pk', 'betrag', 'status')), vorher)

    def test_nur_im_bearbeitbaren_status(self):
        from apps.buchhaltung.models import MietBKAbrechnung
        abr = self.abrechnung()
        for status in ('geprueft', 'verbucht'):
            self.setze_status(abr, status)
            with self.assertRaises(service.BKAbrechnungKonflikt):
                service.ermittle_kosten(abr, self.user)
        roh_abrechnungen().filter(pk=abr.pk).update(status='berechnet')
        service.ermittle_kosten(abr, self.user)                              # berechnet ist erlaubt ...
        abr.refresh_from_db()
        self.assertEqual(abr.status, 'entwurf')                              # ... und setzt die Ableitung zurueck
