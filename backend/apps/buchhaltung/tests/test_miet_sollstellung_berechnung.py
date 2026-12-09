"""Stufe 3c: reine Berechnung der Miet-Sollstellung (kein DB-Zugriff, exakte Betraege)."""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from apps.buchhaltung.services.miet_sollstellung_service import berechne_miet_sollstellung

D = Decimal


def berechne(kalt, nk, satz, option, periode, beginn=date(2020, 1, 1), ende=None):
    return berechne_miet_sollstellung(D(kalt), D(nk), D(satz), option, periode, beginn, ende)


def pos(b, ba_nr):
    return next(p for p in b.positionen if p.ba_nr == ba_nr)


class VollmonatTest(SimpleTestCase):

    def test_pflichtig_1000_200_19_prozent(self):
        b = berechne('1000.00', '200.00', '19.00', True, date(2027, 2, 1))
        self.assertEqual([p.ba_nr for p in b.positionen], ['015', '016'])
        m, nk = pos(b, '015'), pos(b, '016')
        self.assertEqual((m.netto, m.ust_satz, m.ust_betrag, m.brutto),
                         (D('1000.00'), D('19.00'), D('190.00'), D('1190.00')))
        self.assertEqual((nk.netto, nk.ust_betrag, nk.brutto), (D('200.00'), D('38.00'), D('238.00')))
        self.assertEqual((b.summe_netto, b.summe_ust, b.summe_brutto),
                         (D('1200.00'), D('228.00'), D('1428.00')))
        self.assertEqual((b.leistung_von, b.leistung_bis), (date(2027, 2, 1), date(2027, 2, 28)))
        self.assertEqual((b.tage_anteil, b.tage_monat, b.teilmonat), (28, 28, False))

    def test_steuerfrei_netto_gleich_brutto(self):
        b = berechne('1000.00', '200.00', '19.00', False, date(2027, 2, 1))
        self.assertEqual((b.summe_netto, b.summe_ust, b.summe_brutto),
                         (D('1200.00'), D('0.00'), D('1200.00')))
        for p in b.positionen:
            self.assertIsNone(p.ust_satz)
            self.assertEqual(p.ust_betrag, D('0.00'))
            self.assertEqual(p.brutto, p.netto)

    def test_ust_satz_bei_steuerfrei_wird_ignoriert(self):
        b = berechne('1000.00', '0', '0', False, date(2027, 2, 1))
        self.assertEqual(b.summe_brutto, D('1000.00'))

    def test_rundung_je_position_nicht_auf_summe(self):
        b = berechne('100.03', '50.03', '19.00', True, date(2027, 2, 1))
        self.assertEqual(pos(b, '015').ust_betrag, D('19.01'))   # 19,0057
        self.assertEqual(pos(b, '016').ust_betrag, D('9.51'))    # 9,5057
        self.assertEqual(b.summe_ust, D('28.52'))                # Summenrechnung ergaebe 28,51
        self.assertEqual(b.summe_netto, D('150.06'))
        self.assertEqual(b.summe_brutto, D('178.58'))

    def test_half_up_auf_halben_cent(self):
        # 0,50 EUR * 19 % = 0,095 -> 0,10 (HALF_UP, nicht Banker's Rounding)
        b = berechne('0.50', '0', '19.00', True, date(2027, 2, 1))
        self.assertEqual(pos(b, '015').ust_betrag, D('0.10'))

    def test_nk_null_keine_016_position(self):
        b = berechne('1000.00', '0.00', '19.00', True, date(2027, 2, 1))
        self.assertEqual([p.ba_nr for p in b.positionen], ['015'])

    def test_miete_null_keine_015_position(self):
        b = berechne('0.00', '200.00', '19.00', True, date(2027, 2, 1))
        self.assertEqual([p.ba_nr for p in b.positionen], ['016'])

    def test_alles_null_leere_positionen(self):
        b = berechne('0.00', '0.00', '19.00', True, date(2027, 2, 1))
        self.assertEqual(b.positionen, ())
        self.assertEqual(b.summe_brutto, D('0.00'))

    def test_ust_summen_ohne_option_exakt_null(self):
        b = berechne('1234.56', '78.90', '19.00', False, date(2027, 2, 1))
        self.assertEqual(b.summe_ust, D('0.00'))
        self.assertEqual(b.summe_brutto, D('1313.46'))


class TeilmonatTest(SimpleTestCase):

    def test_beginn_16_april_2027(self):
        b = berechne('1000.00', '200.00', '19.00', True, date(2027, 4, 1), beginn=date(2027, 4, 16))
        self.assertEqual((b.leistung_von, b.leistung_bis), (date(2027, 4, 16), date(2027, 4, 30)))
        self.assertEqual((b.tage_anteil, b.tage_monat, b.teilmonat), (15, 30, True))
        self.assertEqual(pos(b, '015').netto, D('500.00'))
        self.assertEqual(pos(b, '016').netto, D('100.00'))
        self.assertEqual(pos(b, '015').ust_betrag, D('95.00'))
        self.assertEqual(pos(b, '016').ust_betrag, D('19.00'))
        self.assertEqual(b.summe_brutto, D('714.00'))

    def test_schaltjahr_beginn_15_februar_2028(self):
        b = berechne('1000.00', '0', '19.00', True, date(2028, 2, 1), beginn=date(2028, 2, 15))
        self.assertEqual((b.tage_anteil, b.tage_monat), (15, 29))
        self.assertEqual(pos(b, '015').netto, D('517.24'))      # 1000 * 15 / 29 = 517,2413...
        self.assertEqual(pos(b, '015').ust_betrag, D('98.28'))  # 517,24 * 19 % = 98,2756

    def test_kein_schaltjahr_28_tage(self):
        b = berechne('1000.00', '0', '19.00', True, date(2027, 2, 1), beginn=date(2027, 2, 15))
        self.assertEqual((b.tage_anteil, b.tage_monat), (14, 28))
        self.assertEqual(pos(b, '015').netto, D('500.00'))

    def test_ende_im_monat(self):
        b = berechne('1000.00', '200.00', '19.00', True, date(2027, 4, 1), ende=date(2027, 4, 10))
        self.assertEqual((b.leistung_von, b.leistung_bis), (date(2027, 4, 1), date(2027, 4, 10)))
        self.assertEqual((b.tage_anteil, b.tage_monat), (10, 30))
        self.assertEqual(pos(b, '015').netto, D('333.33'))
        self.assertEqual(pos(b, '016').netto, D('66.67'))
        self.assertEqual(pos(b, '015').ust_betrag, D('63.33'))
        self.assertEqual(pos(b, '016').ust_betrag, D('12.67'))
        self.assertEqual(b.summe_brutto, D('476.00'))

    def test_beginn_und_ende_im_selben_monat(self):
        b = berechne('1000.00', '0', '19.00', True, date(2027, 4, 1),
                     beginn=date(2027, 4, 11), ende=date(2027, 4, 20))
        self.assertEqual((b.tage_anteil, b.tage_monat), (10, 30))
        self.assertEqual(pos(b, '015').netto, D('333.33'))

    def test_ende_am_monatsletzten_ist_vollmonat(self):
        b = berechne('1000.00', '0', '19.00', True, date(2027, 4, 1), ende=date(2027, 4, 30))
        self.assertFalse(b.teilmonat)
        self.assertEqual(pos(b, '015').netto, D('1000.00'))

    def test_beginn_am_monatsersten_ist_vollmonat(self):
        b = berechne('1000.00', '0', '19.00', True, date(2027, 4, 1), beginn=date(2027, 4, 1))
        self.assertFalse(b.teilmonat)

    def test_ein_tag_nk_rundet_auf_null_entfaellt(self):
        # 0,01 EUR NK * 1/30 = 0,0003 -> 0,00 -> Position entfaellt
        b = berechne('1000.00', '0.01', '19.00', True, date(2027, 4, 1),
                     beginn=date(2027, 4, 30))
        self.assertEqual([p.ba_nr for p in b.positionen], ['015'])


class FehlerTest(SimpleTestCase):

    def test_option_mit_satz_null_wird_abgewiesen(self):
        with self.assertRaises(ValidationError) as ctx:
            berechne('1000.00', '200.00', '0', True, date(2027, 2, 1))
        self.assertIn('fachlich klären', ' '.join(ctx.exception.messages))

    def test_periode_kein_monatserster(self):
        with self.assertRaises(ValidationError):
            berechne('1000.00', '0', '19.00', True, date(2027, 2, 15))

    def test_negative_betraege(self):
        with self.assertRaises(ValidationError):
            berechne('-1.00', '0', '19.00', True, date(2027, 2, 1))
        with self.assertRaises(ValidationError):
            berechne('1000.00', '-0.01', '19.00', True, date(2027, 2, 1))

    def test_vertrag_beginnt_nach_periode(self):
        with self.assertRaises(ValidationError):
            berechne('1000.00', '0', '19.00', True, date(2027, 2, 1), beginn=date(2027, 3, 1))

    def test_vertrag_endet_vor_periode(self):
        with self.assertRaises(ValidationError):
            berechne('1000.00', '0', '19.00', True, date(2027, 2, 1), ende=date(2027, 1, 31))

    def test_float_wird_abgelehnt(self):
        with self.assertRaises(TypeError):
            berechne_miet_sollstellung(1000.0, D('0'), D('19'), True, date(2027, 2, 1),
                                       date(2020, 1, 1), None)

    def test_ust_satz_ueber_100(self):
        with self.assertRaises(ValidationError):
            berechne('1000.00', '0', '100.01', True, date(2027, 2, 1))
