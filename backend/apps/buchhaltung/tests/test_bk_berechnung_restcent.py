"""Phase 6b-2: Eigenschaftstest Restcent - Summe Mieter + Vermieter = Kosten (netto UND brutto) fuer viele zufaellige Aufteilungen.

Zufall ist reproduzierbar (feste Seeds). Geprueft wird die reine Funktion ``restcent_verteilung`` (tausende Faelle, auch negative Betraege und
Nullgewichte) und die ganze Kette ueber ein Objekt mit zufaelligen Flaechen, Vertraegen, Leerstand, Mieterwechseln und Betraegen.
"""
import random
from datetime import date, timedelta
from fractions import Fraction

from apps.buchhaltung.services.bk_verteilung_service import restcent_verteilung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_berechnung_basis import BerechnungsBasis
from apps.objekte.models import VerteilerschluesselWert
from django.test import SimpleTestCase


class RestcentFunktionTest(SimpleTestCase):

    def test_beispiel_grosster_rest(self):
        """100,00 zu je 1/3: 33,33 / 33,33 / 33,33 - der uebrige Cent geht an den ersten (Gleichstand: kleinster Schluessel)."""
        self.assertEqual(restcent_verteilung(D('100.00'), {1: Fraction(1, 3), 2: Fraction(1, 3), 3: Fraction(1, 3)}),
                         {1: D('33.34'), 2: D('33.33'), 3: D('33.33')})

    def test_groesster_rest_gewinnt(self):
        """0,05 zu 0,5/0,3/0,2 -> Quoten 2,5/1,5/1,0 Cent: Boeden 2/1/1, ein Rest-Cent an den groessten Rest (Gleichstand 0,5 -> Schluessel 1)."""
        self.assertEqual(restcent_verteilung(D('0.05'), {1: Fraction(5, 10), 2: Fraction(3, 10), 3: Fraction(2, 10)}),
                         {1: D('0.03'), 2: D('0.01'), 3: D('0.01')})

    def test_gleichstand_ist_stabil_nach_kleinstem_schluessel(self):
        anteile = {k: Fraction(1, 4) for k in ('d', 'b', 'a', 'c')}
        erg = restcent_verteilung(D('0.02'), anteile)
        self.assertEqual({k: v for k, v in erg.items() if v}, {'a': D('0.01'), 'b': D('0.01')})

    def test_negativer_betrag_spiegelt(self):
        anteile = {1: Fraction(1, 3), 2: Fraction(2, 3)}
        pos, neg = restcent_verteilung(D('10.01'), anteile), restcent_verteilung(D('-10.01'), anteile)
        self.assertEqual({k: -v for k, v in pos.items()}, neg)
        self.assertEqual(sum(neg.values()), D('-10.01'))

    def test_nullbetrag_und_nullgewichte(self):
        self.assertEqual(restcent_verteilung(D('0.00'), {1: Fraction(1, 2), 2: Fraction(1, 2)}), {1: D('0.00'), 2: D('0.00')})
        self.assertEqual(restcent_verteilung(D('7.00'), {1: Fraction(0), 2: Fraction(1)}), {1: D('0.00'), 2: D('7.00')})

    def test_anteile_muessen_eins_ergeben(self):
        with self.assertRaises(ValueError):
            restcent_verteilung(D('1.00'), {1: Fraction(1, 2), 2: Fraction(1, 3)})

    def test_eigenschaft_summe_exakt_bei_zufaelligen_aufteilungen(self):
        rnd = random.Random(20261219)
        for _ in range(3000):
            n = rnd.randint(1, 12)
            gewichte = [Fraction(rnd.choice([0, 0, 1, 2, 3, 5, 7, 11, 100, 365]), rnd.choice([1, 3, 7, 365, 1000])) for _ in range(n)]
            if not any(gewichte):
                gewichte[0] = Fraction(1)
            summe = sum(gewichte)
            anteile = {i: g / summe for i, g in enumerate(gewichte)}
            betrag = D(rnd.randint(-10_000_000, 10_000_000)) / 100
            erg = restcent_verteilung(betrag, anteile)
            self.assertEqual(sum(erg.values()), betrag)
            for i, wert in erg.items():
                quote = abs(Fraction(betrag)) * 100 * anteile[i]
                self.assertTrue(abs(Fraction(abs(wert)) * 100 - quote) < 1, (betrag, anteile, erg))     # nie mehr als 1 Cent neben dem exakten Anteil
                self.assertEqual(wert, wert.quantize(D('0.01')))


class RestcentKetteTest(BerechnungsBasis):
    """Zufaellige Objekte: Summe Mieter + Vermieter = Position (netto und brutto) fuer alle Schluesselarten."""

    def _lauf(self, lauf):
        rnd = random.Random(1000 + lauf)
        einheiten = [self.e1, self.e2] + [self.einheit_mit_werten(f'x{lauf}-{i}', 1, 1) for i in range(rnd.randint(1, 4))]
        for e in einheiten:
            for vs in (self.vs_flaeche, self.vs_mea):
                VerteilerschluesselWert.objects.filter(schluessel=vs, einheit=e).delete()
                VerteilerschluesselWert.objects.create(schluessel=vs, einheit=e, wirtschaftsjahr=0, wert=D(rnd.randint(1, 90000)) / 100, beteiligt=True)
        for e in einheiten:
            beginn = date(2027, 1, 1)
            if rnd.random() < 0.4:                                   # Leerstand am Anfang
                beginn += timedelta(days=rnd.randint(1, 200))
            ende = None
            if rnd.random() < 0.4:                                   # Mieterwechsel innerhalb des Jahres
                ende = beginn + timedelta(days=rnd.randint(10, 150))
                nachfolger = ende + timedelta(days=1)
                self.vertrag_abr(e, beginn=nachfolger, personen=rnd.randint(1, 4))
            self.vertrag_abr(e, beginn=beginn, ende=ende, personen=rnd.randint(1, 4), option=rnd.random() < 0.3,
                             art='gewerbe' if rnd.random() < 0.3 else 'wohnraum', alle=rnd.random() < 0.8)
        abr = self.abrechnung(objekt=self.objekt)
        for art in ('flaeche', 'einheiten', 'personen', 'mea'):
            netto = D(rnd.randint(1, 5_000_000)) / 100
            ust = (netto * rnd.choice([D('0'), D('0.07'), D('0.19')])).quantize(D('0.01'))
            if rnd.random() < 0.15:
                netto, ust = -netto, -ust                              # Gutschrift des Lieferanten
            self.position(abr, netto, ust, art, rnd.choice(['hauswart', 'versicherung', 'verwaltung']), bezeichnung=f'{art}-{lauf}')
        ergebnis = self.rechne(abr)
        self.assertEqual(self.hindernis_codes(ergebnis.hinweise), [])
        for position, verteilung in ergebnis.verteilungen:
            self.assertTrue(verteilung.verteilt)
            mieter_netto = sum((a.betrag_netto for a in verteilung.je_vertrag.values()), D('0'))
            mieter_brutto = sum((a.betrag_brutto for a in verteilung.je_vertrag.values()), D('0'))
            self.assertEqual(mieter_netto + verteilung.vermieter_netto, position.betrag_netto, position.bezeichnung)
            self.assertEqual(mieter_brutto + verteilung.vermieter_brutto, position.betrag_brutto, position.bezeichnung)
            self.assertEqual(sum(a.anteil for a in verteilung.je_vertrag.values()) <= D('1.0000001'), True)
        self.assertEqual(ergebnis.summe_umgelegt + ergebnis.summe_vermieteranteil, ergebnis.summe_kosten)


def _test_fuer(lauf):
    def test(self):
        self._lauf(lauf)
    test.__doc__ = f'Zufallslauf {lauf} (Seed {1000 + lauf})'
    return test


for _lauf_nr in range(12):
    setattr(RestcentKetteTest, f'test_eigenschaft_ueber_die_ganze_kette_{_lauf_nr:02d}', _test_fuer(_lauf_nr))
