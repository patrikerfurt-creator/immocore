"""Phase 6b-2: GOLDEN-FIXTURE der Verteilung - 5 Einheiten, Gewerbe steuerpflichtig, Leerstand 3 Monate, Mieterwechsel 15.6., Personenwechsel 1.7.

Zeitraum 2027 = 365 Tage. Abschnitte (Tage): E1 V1 1.1.-30.6. (181, 2 Pers.) + 1.7.-31.12. (184, 3 Pers.); E2 Leerstand 1.1.-31.3. (90, 1 Pers.) + V2 ab 1.4.
(275); E3 V3a 1.1.-14.6. (165, 2 Pers.) + V3b ab 15.6. (200, 1 Pers.); E4 V4 ganzjaehrig (365, 1 Pers.); E5 V5 Gewerbe, 19 % USt-Option, ganzjaehrig (365, 4 Pers.).
Flaeche 60/40/50/30/120 (Summe 300), MEA 300/200/250/150/100 (Summe 1000). Alle Vertraege Wohnraum und steuerfrei, ausser V5.

Erwartungen unabhaengig gerechnet (Skript ``oracle6b2.py``, eigene Bruchrechnung + Restcent) und hier festgeschrieben. Von Hand nachpruefbar sind u. a.:
Hauswart (Flaeche, brutto 1190): V1 20 % = 238,00, V4 10 % = 119,00, V5 40 % = 476,00 (ganzjaehrig, keine Tagesbruchteile); Verwaltung (Gewerbe-Zusatzart,
nur V5 vereinbart, brutto 714): V5 40 % = 285,60, der Rest 428,40 ist Vermieteranteil; MEA-Versicherung (1200): V1 30 % = 360,00, V4 15 % = 180,00, V5 10 % = 120,00.
"""
from datetime import date

from apps.buchhaltung.models import MietBKMieterabrechnung, MietBKMieterposition
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_berechnung_basis import BerechnungsBasis
from apps.personen.models import MietvertragPersonen


class GoldenBasis(BerechnungsBasis):

    def setUp(self):
        super().setUp()
        from apps.objekte.models import VerteilerschluesselWert
        for e, mea in ((self.e1, 300), (self.e2, 200)):
            VerteilerschluesselWert.objects.filter(schluessel=self.vs_mea, einheit=e).update(wert=D(mea))
        e3 = self.einheit_mit_werten('3', 50, 250)
        e4 = self.einheit_mit_werten('4', 30, 150)
        e5 = self.einheit_mit_werten('5', 120, 100, typ='Gewerbe')
        self.v1 = self.vertrag_abr(self.e1, nk='80.00', personen=2)
        MietvertragPersonen.objects.create(vertrag=self.v1, gueltig_ab=date(2027, 7, 1), anzahl=3)
        self.v2 = self.vertrag_abr(self.e2, beginn=date(2027, 4, 1))
        self.v3a = self.vertrag_abr(e3, ende=date(2027, 6, 14), personen=2)
        self.v3b = self.vertrag_abr(e3, beginn=date(2027, 6, 15))
        self.v4 = self.vertrag_abr(e4)
        self.v5 = self.vertrag_abr(e5, art='gewerbe', option=True, arten=('verwaltung',), personen=4, nk='150.00')
        self.abr = self.abrechnung()
        self.p_flaeche = self.position(self.abr, '1000.00', '190.00', 'flaeche', 'hauswart')
        self.p_einheiten = self.position(self.abr, '333.33', '63.33', 'einheiten', 'strassenreinigung_muell')
        self.p_mea = self.position(self.abr, '1200.00', '0.00', 'mea', 'versicherung')
        self.p_personen = self.position(self.abr, '900.00', '63.00', 'personen', 'wasserversorgung')
        self.p_verwaltung = self.position(self.abr, '600.00', '114.00', 'flaeche', 'verwaltung')

    def anteil(self, ergebnis, vertrag, position):
        m = self.mieter_von(ergebnis, vertrag)
        return next(p.anteil for p in m.positionen if p.kostenposition_id == position.pk)

    def betraege(self, ergebnis, position):
        """{Vertragsnummer-Kuerzel: (netto, brutto)} je Position plus ('Vermieter')."""
        verteilung = next(v for p, v in ergebnis.verteilungen if p.pk == position.pk)
        ergebnisse = {name: (a.betrag_netto, a.betrag_brutto) for name, a in
                      ((self.name(vid), a) for vid, a in verteilung.je_vertrag.items())}
        ergebnisse['Vermieter'] = (verteilung.vermieter_netto, verteilung.vermieter_brutto)
        return ergebnisse

    def name(self, vertrag_id):
        return {self.v1.pk: 'V1', self.v2.pk: 'V2', self.v3a.pk: 'V3a', self.v3b.pk: 'V3b', self.v4.pk: 'V4', self.v5.pk: 'V5'}[vertrag_id]


class VerteilungJePositionTest(GoldenBasis):

    def test_abschnitte_wie_beschrieben(self):
        e = self.rechne(self.abr)
        tage = sorted((a.einheit.einheit_nr, a.von, a.tage, a.personen, a.leerstand) for a in e.abschnitte)
        self.assertEqual(tage, [
            ('1', date(2027, 1, 1), 181, 2, False), ('1', date(2027, 7, 1), 184, 3, False),
            ('2', date(2027, 1, 1), 90, 1, True), ('2', date(2027, 4, 1), 275, 1, False),
            ('3', date(2027, 1, 1), 165, 2, False), ('3', date(2027, 6, 15), 200, 1, False),
            ('4', date(2027, 1, 1), 365, 1, False), ('5', date(2027, 1, 1), 365, 4, False),
        ])

    def test_flaeche(self):
        self.assertEqual(self.betraege(self.rechne(self.abr), self.p_flaeche), {
            'V1': (D('200.00'), D('238.00')), 'V2': (D('100.46'), D('119.54')), 'V3a': (D('75.34'), D('89.66')),
            'V3b': (D('91.32'), D('108.68')), 'V4': (D('100.00'), D('119.00')), 'V5': (D('400.00'), D('476.00')),
            'Vermieter': (D('32.88'), D('39.12')),
        })

    def test_einheiten(self):
        self.assertEqual(self.betraege(self.rechne(self.abr), self.p_einheiten), {
            'V1': (D('66.67'), D('79.33')), 'V2': (D('50.23'), D('59.77')), 'V3a': (D('30.14'), D('35.87')),
            'V3b': (D('36.53'), D('43.47')), 'V4': (D('66.66'), D('79.33')), 'V5': (D('66.66'), D('79.33')),
            'Vermieter': (D('16.44'), D('19.56')),
        })

    def test_mea(self):
        self.assertEqual(self.betraege(self.rechne(self.abr), self.p_mea), {
            'V1': (D('360.00'), D('360.00')), 'V2': (D('180.82'), D('180.82')), 'V3a': (D('135.62'), D('135.62')),
            'V3b': (D('164.38'), D('164.38')), 'V4': (D('180.00'), D('180.00')), 'V5': (D('120.00'), D('120.00')),
            'Vermieter': (D('59.18'), D('59.18')),
        })

    def test_personen_in_personentagen_leerstand_zaehlt_mit(self):
        """Personentage: V1 2x181 + 3x184 = 914, Leerstand 1x90, V2 275, V3a 2x165 = 330, V3b 200, V4 365, V5 4x365 = 1460; Summe 3634."""
        e = self.rechne(self.abr)
        self.assertEqual(self.betraege(e, self.p_personen), {
            'V1': (D('226.36'), D('242.21')), 'V2': (D('68.11'), D('72.87')), 'V3a': (D('81.73'), D('87.45')),
            'V3b': (D('49.53'), D('53.00')), 'V4': (D('90.40'), D('96.72')), 'V5': (D('361.58'), D('386.90')),
            'Vermieter': (D('22.29'), D('23.85')),
        })
        a = self.anteil(e, self.v1, self.p_personen)
        self.assertEqual((a.wert_nutzer, a.wert_gesamt, a.tage), (D('914.000000'), D('3634.000000'), 365))
        self.assertEqual(a.anteil, (D(914) / D(3634)).quantize(D('0.0000000001')))

    def test_gewerbe_zusatzart_nur_fuer_den_angehakten_vertrag(self):
        e = self.rechne(self.abr)
        self.assertEqual(self.betraege(e, self.p_verwaltung), {
            'V5': (D('240.00'), D('285.60')), 'Vermieter': (D('360.00'), D('428.40')),
        })
        for v in (self.v1, self.v2, self.v4):
            self.assertNotIn(self.p_verwaltung.pk, [p.kostenposition_id for p in self.mieter_von(e, v).positionen])

    def test_wert_nutzer_und_anteil_der_flaechenverteilung(self):
        e = self.rechne(self.abr)
        a = self.anteil(e, self.v3a, self.p_flaeche)           # 50 x 165/365 von 300
        self.assertEqual((a.wert_nutzer, a.wert_gesamt, a.tage), (D('22.602740'), D('300.000000'), 165))
        self.assertEqual(a.anteil, D('0.0753424658'))
        v1 = self.anteil(e, self.v1, self.p_flaeche)
        self.assertEqual((v1.wert_nutzer, v1.anteil, v1.tage), (D('60.000000'), D('0.2000000000'), 365))

    def test_summen_je_position_sind_exakt(self):
        e = self.rechne(self.abr)
        for p, v in e.verteilungen:
            n = sum((a.betrag_netto for a in v.je_vertrag.values()), D('0')) + v.vermieter_netto
            b = sum((a.betrag_brutto for a in v.je_vertrag.values()), D('0')) + v.vermieter_brutto
            self.assertEqual((n, b), (p.betrag_netto, p.betrag_brutto), p.bezeichnung)


class MieterergebnisTest(GoldenBasis):

    def setUp(self):
        super().setUp()
        self.vorauszahlungen_stellen(self.v1, 1, 12)
        self.vorauszahlungen_stellen(self.v5, 1, 12)
        self.e = self.rechne(self.abr)

    def test_steuerfrei_wohnraum_brutto_anteile_und_erstattung(self):
        m = self.mieter_von(self.e, self.v1)
        self.assertEqual((m.umsatzsteuer_option, m.ust_satz, m.mietverhaeltnis_art, m.buchungsmethode), (False, D('0.00'), 'wohnraum', 'soll'))
        # kosten_netto traegt hier die BRUTTO-Anteile laut Beleg: 238,00 + 79,33 + 360,00 + 242,21
        self.assertEqual((m.kosten_netto, m.kosten_ust, m.kosten_brutto), (D('919.54'), D('0.00'), D('919.54')))
        self.assertEqual((m.vz_soll_netto, m.vz_soll_ust), (D('960.00'), D('0.00')))
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto), (D('-40.46'), D('0.00'), D('-40.46')))
        self.assertEqual((m.richtung, m.buchung_brutto, m.vorher_verbucht_brutto), ('erstattung', D('-40.46'), D('0.00')))
        self.assertEqual((m.von, m.bis, m.tage), (date(2027, 1, 1), date(2027, 12, 31), 365))

    def test_gewerbe_steuerpflichtig_netto_plus_ust_und_ust_auf_die_differenz(self):
        m = self.mieter_von(self.e, self.v5)
        self.assertEqual((m.umsatzsteuer_option, m.ust_satz, m.mietverhaeltnis_art), (True, D('19.00'), 'gewerbe'))
        # Netto-Anteile 400,00 + 66,66 + 120,00 + 361,58 + 240,00 = 1188,24; USt 225,7656 -> 225,77
        self.assertEqual((m.kosten_netto, m.kosten_ust, m.kosten_brutto), (D('1188.24'), D('225.77'), D('1414.01')))
        # 12 x 150,00 netto Vorauszahlung; Differenz -611,76; USt direkt auf die Differenz: -116,2344 -> -116,23
        self.assertEqual((m.vz_soll_netto, m.vz_soll_ust), (D('1800.00'), D('342.00')))
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto), (D('-611.76'), D('-116.23'), D('-727.99')))
        self.assertEqual(m.richtung, 'erstattung')

    def test_nachzahler_ohne_vorauszahlung(self):
        self.assertEqual(
            {self.name(m.mietvertrag.pk): (m.kosten_brutto, m.ergebnis_brutto, m.richtung) for m in self.e.mieter if m.mietvertrag.pk in (
                self.v2.pk, self.v3a.pk, self.v3b.pk, self.v4.pk)},
            {'V2': (D('433.00'), D('433.00'), 'nachzahlung'), 'V3a': (D('348.60'), D('348.60'), 'nachzahlung'),
             'V3b': (D('369.53'), D('369.53'), 'nachzahlung'), 'V4': (D('475.05'), D('475.05'), 'nachzahlung')},
        )

    def test_mieterwechsel_beide_vertraege_mit_eigenen_tagen(self):
        a, b = self.mieter_von(self.e, self.v3a), self.mieter_von(self.e, self.v3b)
        self.assertEqual((a.von, a.bis, a.tage), (date(2027, 1, 1), date(2027, 6, 14), 165))
        self.assertEqual((b.von, b.bis, b.tage), (date(2027, 6, 15), date(2027, 12, 31), 200))

    def test_vermieteranteil_und_summen(self):
        """Leerstand (E2, 1.1.-31.3.) + nicht vereinbarte Verwaltung: brutto 570,11; Summe Kosten = Mieter + Vermieter."""
        self.assertEqual((self.e.summe_kosten, self.e.summe_umgelegt, self.e.summe_vermieteranteil), (D('4463.66'), D('3893.55'), D('570.11')))
        self.assertEqual(self.e.vermieter_netto, D('490.79'))
        self.assertEqual(self.e.summe_umgelegt + self.e.summe_vermieteranteil, self.e.summe_kosten)
        netto_mieter = sum((p.anteil.betrag_netto for m in self.e.mieter for p in m.positionen), D('0'))
        self.assertEqual(netto_mieter + self.e.vermieter_netto, D('4033.33'))

    def test_keine_hindernisse_und_warnungen_stimmig(self):
        self.assertEqual(self.hindernis_codes(self.e.hinweise), [])
        self.assertNotIn('vorsteuer_voll_steuerfreier_mieter', self.codes(self.e.hinweise))

    def test_persistiert_identisch_zur_vorschau(self):
        vorher = self.e.vorschau_hash
        self.berechne(self.abr)
        self.assertEqual(self.abr.status, 'berechnet')
        self.assertEqual(self.abr.vorschau_hash, vorher)
        self.assertEqual((self.abr.summe_kosten, self.abr.summe_umgelegt, self.abr.summe_vermieteranteil),
                         (D('4463.66'), D('3893.55'), D('570.11')))
        self.assertEqual(MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).count(), 6)
        self.assertEqual(MietBKMieterposition.objects.filter(mieterabrechnung__abrechnung=self.abr).count(), 5 * 4 + 5)   # V1-V4: 4, V5: 5
        gespeichert = self.gespeichert(self.abr, self.v5)
        self.assertEqual((gespeichert.kosten_netto, gespeichert.kosten_ust, gespeichert.ergebnis_brutto, gespeichert.richtung),
                         (D('1188.24'), D('225.77'), D('-727.99'), 'erstattung'))
        self.assertEqual(gespeichert.personenkonto.mietvertrag_id, self.v5.pk)
        self.assertEqual(gespeichert.positionen.count(), 5)
        self.assertEqual(self.gespeichert(self.abr, self.v1).positionen.count(), 4)
