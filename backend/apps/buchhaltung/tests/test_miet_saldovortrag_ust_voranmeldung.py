"""Stufe 4f-5a (U5): USt-Voranmeldung mit Saldovortrag steuerpflichtiger Vertraege.

Rechenbeispiel (Design 4f-5): 19 %, Brutto Miete 2.380 / NK 476; Ist-Zahlung 1.000 am 15.03.2027 (NK zuerst 400 + 76,
Miete-Rest 524 -> USt 83,66, netto 440,34): Kz 81 BMG 840,34, USt 159,66; Zeile "davon Saldovortrag" mit denselben Werten.
Soll-Objekt ('bereits_versteuert'): nirgends in den Kennzahlen, Abstimmung 4a ohne Fehler (Positions-USt ohne 1776-Buchung).
"""
import csv
import io
from datetime import date
from unittest import mock

from apps.buchhaltung.models import Buchung
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.services.miet_saldovortrag_service import abstimmung_miet_saldovortraege
from apps.buchhaltung.services.miet_zahlung_service import ruecklastschrift_miet_zahlung, storniere_miet_zahlung
from apps.buchhaltung.services.ust_voranmeldung_service import (
    OFFENE_FRAGEN_STEUERBERATER, UStAuswertung, ust_voranmeldung_csv, werte_aus,
)
from apps.buchhaltung.services.ust_voranmeldung_sperre_service import UStZeitraumGesperrt
from apps.buchhaltung.tests.miet_basis import SERVICE
from apps.buchhaltung.tests.miet_saldovortrag_hilfen import D, FEB, MAERZ, SvUstIstBasis, SvUstSollBasis
from apps.buchhaltung.tests.ust_va_hilfen import (
    FEB_BIS, FEB_VON, MAR_BIS, MAR_VON, Q1_BIS, Q1_VON, VaMixin,
)

ZAHLTAG = date(2027, 3, 15)
DAVON = 'davon Saldovortrag (Altbestand, im Zahlungsmonat; offene Frage S7)'


class _Aus:
    def aus(self, von=MAR_VON, bis=MAR_BIS) -> UStAuswertung:
        return werte_aus([self.objekt], von, bis)

    @staticmethod
    def zeile(a, kz, art='kennzahl', satz=None):
        treffer = [z for z in a.zeilen if z.kz == kz and z.art == art and (satz is None or z.ust_satz == satz)]
        assert len(treffer) == 1, (kz, art, satz, [(z.kz, z.art, z.ust_satz) for z in a.zeilen])
        return treffer[0]

    @staticmethod
    def davon_zeilen(a, kz=None):
        return [z for z in a.zeilen if z.art == 'davon' and z.bezeichnung == DAVON and (kz is None or z.kz == kz)]

    def assert_kein_fehler(self, a):
        self.assertEqual([(x.kennung, x.text) for x in a.abstimmungen if x.status == 'fehler'], [])

    def assert_kz81(self, a, bmg, steuer):
        z = self.zeile(a, '81')
        self.assertEqual((z.bemessungsgrundlage_exakt, z.steuer), (D(bmg), D(steuer)))
        return z


class VoranmeldungIstTest(_Aus, SvUstIstBasis):

    def test_zahlung_in_kz81_und_davon_zeile(self):
        self.ust_vortrag()
        self.zahle('1000.00', ZAHLTAG)
        a = self.aus()
        z = self.assert_kz81(a, '840.34', '159.66')
        self.assertEqual(z.bemessungsgrundlage, D('840'))               # volle Euro
        davon = self.zeile(a, '81', art='davon')
        self.assertEqual((davon.bezeichnung, davon.bemessungsgrundlage, davon.bemessungsgrundlage_exakt, davon.steuer, davon.ust_satz),
                         (DAVON, D('840'), D('840.34'), D('159.66'), D('19.00')))
        # Reihenfolge: "davon" folgt unmittelbar der Kennzahl-Zeile
        idx = [z.art + z.kz for z in a.zeilen]
        self.assertEqual(idx[idx.index('kennzahl81') + 1], 'davon81')
        self.assertEqual(self.zeile(a, '86').steuer, D('0'))
        self.assertEqual(self.davon_zeilen(a, '86'), [])
        self.assertEqual(self.zeile(a, '48').bemessungsgrundlage_exakt, D('0'))
        self.assertEqual(self.zeile(a, '48', art='davon').bemessungsgrundlage_exakt, D('0'))
        self.assert_kein_fehler(a)
        abst1 = [x for x in a.abstimmungen if x.nummer == 1]
        self.assertTrue(abst1)
        self.assertEqual({x.status for x in abst1}, {'ok'})

    def test_vormonat_und_nachmonat_ohne_davon_zeile(self):
        self.ust_vortrag()
        self.zahle('1000.00', ZAHLTAG)
        for von, bis in ((FEB_VON, FEB_BIS),):
            a = self.aus(von, bis)
            self.assert_kz81(a, '0.00', '0.00')
            self.assertEqual(self.davon_zeilen(a), [])
        apr = self.aus(date(2027, 4, 1), date(2027, 4, 30))
        self.assertEqual(self.davon_zeilen(apr), [])

    def test_quartal_summiert_beide_zahlungen(self):
        self.ust_vortrag()
        self.zahle('1000.00', ZAHLTAG)
        self.zahle('1856.00', date(2027, 3, 28))
        a = self.aus(Q1_VON, Q1_BIS)
        self.assert_kz81(a, '2400.00', '456.00')
        davon = self.zeile(a, '81', art='davon')
        self.assertEqual((davon.bemessungsgrundlage_exakt, davon.steuer), (D('2400.00'), D('456.00')))
        self.assert_kein_fehler(a)

    def test_gemischt_laufende_miete_und_vortrag_davon_nur_vortrag(self):
        self.ust_vortrag()
        self.sollstellung(MAERZ)                                         # 1428 brutto, USt 228
        self.zahle('4284.00', date(2027, 3, 20))                         # Vortrag 2856 zuerst, dann Miete Maerz 1428
        a = self.aus()
        self.assert_kz81(a, '3600.00', '684.00')                         # 2400 + 1200, 456 + 228
        davon = self.zeile(a, '81', art='davon')
        self.assertEqual((davon.bemessungsgrundlage_exakt, davon.steuer), (D('2400.00'), D('456.00')))
        self.assert_kein_fehler(a)

    def test_storno_der_zahlung_negative_davon_zeile(self):
        self.ust_vortrag()
        z = self.zahle('1000.00', ZAHLTAG)
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 4, 9)):
            storniere_miet_zahlung(z, 'Test', self.user)
        mar = self.aus()
        self.assert_kz81(mar, '840.34', '159.66')
        apr = self.aus(date(2027, 4, 1), date(2027, 4, 30))
        self.assert_kz81(apr, '-840.34', '-159.66')
        davon = self.zeile(apr, '81', art='davon')
        self.assertEqual((davon.bemessungsgrundlage_exakt, davon.steuer), (D('-840.34'), D('-159.66')))
        self.assert_kein_fehler(apr)

    def test_anderer_satz_7_prozent_kz86(self):
        mv7 = self.neuer_vertrag(option=True, satz='7.00')
        self.ust_vortrag('107.00', '0', mv=mv7)
        self.zahle('107.00', ZAHLTAG, mv=mv7)
        a = self.aus()
        z86 = self.zeile(a, '86')
        self.assertEqual((z86.bemessungsgrundlage_exakt, z86.steuer), (D('100.00'), D('7.00')))
        davon = self.davon_zeilen(a, '86')
        self.assertEqual(len(davon), 1)
        self.assertEqual((davon[0].bemessungsgrundlage_exakt, davon[0].steuer, davon[0].ust_satz), (D('100.00'), D('7.00'), D('7.00')))
        self.assertEqual(self.davon_zeilen(a, '81'), [])

    def test_anderer_satz_16_prozent_eigene_kennzahl_und_davon(self):
        self.ust_vortrag('116.00', '0', ust_satz=D('16'))
        self.zahle('116.00', ZAHLTAG)
        a = self.aus()
        kz35 = [z for z in a.zeilen if z.art == 'kennzahl' and z.ust_satz == D('16.00')]
        self.assertEqual(len(kz35), 1)
        davon = [z for z in a.zeilen if z.art == 'davon' and z.ust_satz == D('16.00')]
        self.assertEqual(len(davon), 1)
        self.assertEqual((davon[0].kz, davon[0].bemessungsgrundlage_exakt, davon[0].steuer), (kz35[0].kz, D('100.00'), D('16.00')))

    def test_steuerfreier_vortrag_kz48_davon_unveraendert(self):
        from apps.buchhaltung.services.miet_saldovortrag_service import lege_miet_saldovortrag_an
        lege_miet_saldovortrag_an(self.frei, FEB, D('300.00'), D('100.00'), self.user)
        self.zahle('400.00', ZAHLTAG, mv=self.frei)
        a = self.aus()
        self.assertEqual(self.zeile(a, '48').bemessungsgrundlage_exakt, D('400.00'))
        self.assertEqual(self.zeile(a, '48', art='davon').bemessungsgrundlage_exakt, D('400.00'))
        self.assertEqual(self.davon_zeilen(a), [])                      # nur steuerfreier Vortrag: keine Satz-Zeile
        self.assert_kz81(a, '0.00', '0.00')

    def test_ohne_vortrag_keine_neue_zeile_zeilenzahl_unveraendert(self):
        self.sollstellung(MAERZ)
        self.zahle('1428.00', date(2027, 3, 20))
        a = self.aus()
        self.assertEqual(self.davon_zeilen(a), [])
        self.assertEqual([z.kz for z in a.zeilen if z.art == 'davon'], ['48'])

    def test_csv_enthaelt_davon_zeile_und_frage_s7(self):
        self.ust_vortrag()
        self.zahle('1000.00', ZAHLTAG)
        zeilen = list(csv.reader(io.StringIO(ust_voranmeldung_csv(self.aus())), delimiter=';'))
        davon = [z for z in zeilen if z[1] == DAVON]
        self.assertEqual([(z[0], z[2], z[3]) for z in davon], [('81', '840,00', '159,66')])
        self.assertTrue(any(z[0] == 'Frage Steuerberater' and z[1].startswith('S7:') for z in zeilen))

    def test_offene_frage_s7(self):
        s7 = [f for f in OFFENE_FRAGEN_STEUERBERATER if f.startswith('S7:')]
        self.assertEqual(len(s7), 1)
        self.assertIn('Saldovortrag', s7[0])
        self.assertIn(s7[0], self.aus().offene_fragen)


    def _pruefe_gegenbuchung_april(self, z):
        gegen = Buchung.objects.filter(miet_zahlung=z, storno_von__isnull=False, soll_konto__kontonummer='1776')
        self.assertEqual(sorted(b.betrag for b in gegen), [D('76.00'), D('83.66')])
        self.assertEqual({b.buchungsdatum for b in gegen}, {date(2027, 4, 9) if self._apr9 else date(2027, 4, 2)})
        apr = self.aus(date(2027, 4, 1), date(2027, 4, 30))
        self.assert_kz81(apr, '-840.34', '-159.66')
        self.assert_kein_fehler(apr)
        self.assert_kein_fehler(self.aus())
        self.assertEqual(self.konto_saldo('1776'), D('0'))
        self.assertEqual(abstimmung_miet_saldovortraege(self.objekt)['ust_offen_ist'], D('456.00'))
        self.assertEqual(self.saldo_von(), D('-2856.00'))

    def test_zahlung_storno_1776_gegenbuchung_im_stornomonat(self):
        self.ust_vortrag()
        z = self.zahle('1000.00', ZAHLTAG)
        self._apr9 = True
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 4, 9)):
            storniere_miet_zahlung(z, 'Test', self.user)
        self._pruefe_gegenbuchung_april(z)

    def test_ruecklastschrift_1776_gegenbuchung_im_ruecklastschriftmonat(self):
        self.ust_vortrag()
        z = self.zahle('1000.00', ZAHLTAG, quelle='lastschrift')        # Lastschrift-Zahlung, die den Vortrag tilgt
        self._apr9 = False
        ruecklastschrift_miet_zahlung(z, self.user, 'Konto nicht gedeckt', date(2027, 4, 2), self.bank_konto)
        self._pruefe_gegenbuchung_april(z)

    def test_abstimmung_1_mit_override_ist_warnung_keine_fehler(self):
        """Hoechste erlaubte Abweichung (0,10 je Position): Differenz > Rundungstoleranz -> WARNUNG (Override), nie FEHLER."""
        self.ust_vortrag(ust_miete='380.10', ust_nk='76.10')
        self.zahle('2856.00', ZAHLTAG)
        a = self.aus()
        abst1 = [x for x in a.abstimmungen if x.kennung == '1 (19 %)']
        self.assertEqual(len(abst1), 1)
        self.assertEqual((abst1[0].status, abst1[0].betrag), ('warnung', D('0.24')))
        self.assertIn('Abweichende Vortrags-USt (Override)', abst1[0].text)
        self.assert_kein_fehler(a)
        self.assert_kz81(a, '2399.80', '456.20')

    def test_abstimmung_1_ohne_override_bleibt_ok_und_fremdabweichung_fehler(self):
        self.ust_vortrag()
        self.zahle('2856.00', ZAHLTAG)
        abst1 = [x for x in self.aus().abstimmungen if x.kennung == '1 (19 %)'][0]
        self.assertEqual((abst1.status, abst1.betrag), ('ok', D('0.00')))
        # fremde Abweichung (kein Override-Vortrag beteiligt) bleibt ein FEHLER: Buchung mit Schluessel, aber falscher USt
        b = Buchung.objects.filter(haben_konto__kontonummer='1776').first()
        Buchung.objects.filter(pk=b.pk).update(betrag=b.betrag + D('5.00'))
        abst1 = [x for x in self.aus().abstimmungen if x.kennung == '1 (19 %)'][0]
        self.assertEqual(abst1.status, 'fehler')


class VoranmeldungSollTest(_Aus, SvUstSollBasis):

    def test_soll_vortrag_nirgends_in_den_kennzahlen_4a_ohne_fehler(self):
        self.ust_vortrag()
        self.zahle('1000.00', ZAHLTAG)
        for von, bis in ((FEB_VON, FEB_BIS), (MAR_VON, MAR_BIS), (Q1_VON, Q1_BIS)):
            a = self.aus(von, bis)
            self.assert_kz81(a, '0.00', '0.00')
            self.assertEqual(self.davon_zeilen(a), [])
            self.assertEqual(self.zeile(a, '48').bemessungsgrundlage_exakt, D('0'))
            self.assertEqual(a.zeilen[-1].bemessungsgrundlage_exakt, D('0'))   # keine Erloese ohne Schluessel
            self.assert_kein_fehler(a)
        abst4a = [x for x in self.aus(FEB_VON, FEB_BIS).abstimmungen if x.kennung == '4a']
        self.assertEqual((abst4a[0].status, abst4a[0].betrag), ('ok', D('0')))

    def test_4a_mit_laufender_soll_miete_im_selben_monat_ohne_vortrag_anteil(self):
        self.ust_vortrag()
        self.sollstellung(FEB)                                           # USt 228, Leistungsbeginn 01.02.
        a = self.aus(FEB_VON, FEB_BIS)
        self.assert_kz81(a, '1200.00', '228.00')                        # nur die laufende Miete
        abst4a = [x for x in a.abstimmungen if x.kennung == '4a'][0]
        self.assertEqual((abst4a.status, abst4a.betrag), ('ok', D('0')))
        self.assertIn('228.00', abst4a.text)
        self.assertNotIn('684.00', abst4a.text)                          # 228 + 456 waere ohne Ausschluss erwartet
        self.assert_kein_fehler(a)

    def test_storno_des_soll_vortrags_4a_ok(self):
        ss = self.ust_vortrag()
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 3, 9)):
            storniere_miet_sollstellung(ss, self.user, 'falsch')
        for von, bis in ((FEB_VON, FEB_BIS), (MAR_VON, MAR_BIS)):
            a = self.aus(von, bis)
            self.assertEqual([x.status for x in a.abstimmungen if x.kennung == '4a'], ['ok'])
            self.assert_kein_fehler(a)
        self.assertFalse(Buchung.objects.filter(haben_konto__kontonummer='1776').exists())


    def test_j2_block_ignoriert_bereits_versteuerten_vortrag(self):
        """H1: auch ein (kuenstlich) vor den Stichtag datierter Zahlungsbezug erscheint nicht als Vorauszahlung."""
        from apps.buchhaltung.models import MietZahlung
        self.ust_vortrag()
        z = self.zahle('1000.00', ZAHLTAG)
        zu = z.zuordnungen.first()
        self.assertGreater(zu.ust_teil, 0)
        MietZahlung.objects.filter(pk=z.pk).update(zahlungsdatum=date(2027, 1, 20))     # Altbestand vor W1 simulieren
        a = self.aus(date(2027, 1, 1), date(2027, 1, 31))
        self.assertEqual((a.j2.soll, a.j2.summe_ust_soll), ((), D('0')))


class _VaIst(VaMixin, SvUstIstBasis):
    pass


class _VaSoll(VaMixin, SvUstSollBasis):
    pass


class SperreE5Test(_Aus, _VaIst):

    def test_ist_zahlung_im_verbuchten_zeitraum_gesperrt(self):
        self.ust_vortrag()
        self.verbuche()                                                  # Februar (Nullmeldung)
        vorher = (Buchung.objects.count(),)
        with self.assertRaises(UStZeitraumGesperrt):
            self.zahle('1000.00', date(2027, 2, 10))
        self.assertEqual((Buchung.objects.count(),), vorher)
        z = self.zahle('1000.00', ZAHLTAG)                               # Maerz offen
        self.assertEqual(z.status, 'aktiv')

    def test_ist_vortrag_anlage_im_verbuchten_zeitraum_nicht_gesperrt_keine_buchung(self):
        self.verbuche()
        self.assertEqual(self.ust_vortrag().typ, 'saldovortrag')


class SperreE5SollTest(_Aus, _VaSoll):

    def test_soll_anlage_und_zahlung_im_verbuchten_zeitraum_nicht_gesperrt(self):
        self.sollstellung(FEB)
        self.verbuche()                                                  # Februar mit USt 228 verbucht
        ss = self.ust_vortrag()                                          # 90080-Buchungen ohne Schluessel/1776: nicht gesperrt
        z = self.zahle('1000.00', date(2027, 2, 10), sollstellungs_ids=[ss.id])
        self.assertEqual(z.status, 'aktiv')
        self.assertFalse(Buchung.objects.filter(miet_zahlung=z, haben_konto__isnull=False).exists())


class VerbuchenHashTest(_Aus, _VaIst):

    def test_verbuchen_mit_vortragszahlung_keine_nachmeldung_hash_stabil(self):
        self.ust_vortrag()
        self.zahle('1000.00', ZAHLTAG)
        vorschau = self.vorschau(MAR_VON, MAR_BIS)
        self.assertEqual(vorschau.hindernisse, ())
        va = self.verbuche(MAR_VON, MAR_BIS)
        self.assertEqual(va.ust_betrag, D('159.66'))
        a = self.aus()
        self.assertEqual(a.nachmeldungen, ())
        self.assert_kz81(a, '840.34', '159.66')
        self.assertEqual(len(self.davon_zeilen(a, '81')), 1)
        self.assertEqual(self.vorschau(MAR_VON, MAR_BIS).vorschau_hash, va.vorschau_hash)
        # Verrechnungsbuchungen der Voranmeldung veraendern weder Kennzahlen noch Abstimmungen
        self.assert_kein_fehler(a)
