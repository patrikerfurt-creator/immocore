"""Stufe 5b-2: Anbindung der Vorsteuer (Eingangsrechnungen ZH/SEV) an die USt-Voranmeldung (5a).

Zahlenbasis: Soll-Objekt, Gewerbemiete 1428 brutto (USt 228, Bemessungsgrundlage 1200); Eingangsrechnung 1000 netto + 19 %
= 1190 brutto (Vorsteuer 190). Zahllast = 228 - 190 = 38. Echte Laeufe ueber ``rechnung_freigeben``/``rechnung_bezahlen``/
``storniere_rechnung_freigabe`` (Basis ``VorsteuerBasis``), keine nachgebauten Buchungen — ausser dort, wo ein regulaerer
Weg die Lage verhindert (7b, Nachmeldung): dort wird der Altweg bzw. die Direkt-Anlage ausdruecklich benannt.
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import connection
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, UStVoranmeldung
from apps.buchhaltung.services.ebanking_buchungs_service import MSG_UST_KONTO_NUR_UEBER_VORANMELDUNG, verbuche
from apps.buchhaltung.services.ust_voranmeldung_service import UStAuswertung, ust_voranmeldung_csv, werte_aus
from apps.buchhaltung.services.ust_voranmeldung_sperre_service import MSG_MANUELL_1576_GESPERRT, UStZeitraumGesperrt
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import SPERRENDE_ABSTIMMUNGEN, offener_betrag
from apps.buchhaltung.tests.miet_basis import D, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import FEB, MAERZ
from apps.buchhaltung.tests.ust_va_hilfen import FEB_BIS, FEB_VON, MAR_BIS, MAR_VON
from apps.konten.models import Konto
from apps.rechnungen.services.rechnung_op_service import rechnung_freigeben
from apps.rechnungen.services.rechnung_storno_service import storniere_rechnung_freigabe
from apps.rechnungen.services.rechnung_zahlung_service import rechnung_bezahlen
from apps.rechnungen.tests.test_vorsteuer_kreditor import VorsteuerBasis

FEB_10 = date(2027, 2, 10)
MAR_05 = date(2027, 3, 5)
KZ_BMG = ('81', '86', '35/36', '48')          # Bemessungsgrundlage-Kennzahlen (muessen von Vorsteuer unberuehrt bleiben)


class _Basis(VorsteuerBasis):
    """Auswertungs-Helfer; ``feb_ust()`` legt die Sollstellung Februar an (USt 228)."""

    def aus(self, von=FEB_VON, bis=FEB_BIS) -> UStAuswertung:
        return werte_aus([self.objekt], von, bis)

    @staticmethod
    def kz(a, nr, art='kennzahl'):
        treffer = [z for z in a.zeilen if z.kz == nr and z.art == art]
        assert len(treffer) >= 1, (nr, art)
        return treffer[0]

    @staticmethod
    def abst(a, kennung):
        treffer = [x for x in a.abstimmungen if x.kennung == kennung]
        assert len(treffer) == 1, (kennung, [x.kennung for x in a.abstimmungen])
        return treffer[0]

    @staticmethod
    def bmg_zeilen(a):
        return [(z.kz, z.art, z.ust_satz, z.bemessungsgrundlage, z.bemessungsgrundlage_exakt, z.steuer)
                for z in a.zeilen if z.kz in KZ_BMG]

    def feb_ust(self):
        return self.sollstellung(FEB)

    def assert_7_ok(self, a):
        for kennung in ('7a', '7b', '7c'):
            self.assertEqual(self.abst(a, kennung).status, 'ok', (kennung, self.abst(a, kennung).text))

    def assert_kein_fehler(self, a):
        self.assertEqual([(x.kennung, x.text) for x in a.abstimmungen if x.status == 'fehler'], [])


# ===========================================================================================================
# Kz 66 / Kz 83 mit echten Rechnungslaeufen
# ===========================================================================================================
class Kz66Test(_Basis):

    def test_freigabe_kz66_190_kz83_38_bmg_leer(self):
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        a = self.aus()
        z = self.kz(a, '66')
        self.assertEqual((z.steuer, z.bemessungsgrundlage, z.bemessungsgrundlage_exakt), (D('190.00'), None, None))
        self.assertEqual(self.kz(a, '83', 'beitrag').steuer, D('38.00'))
        self.assertEqual(self.kz(a, '81').steuer, D('228.00'))
        self.assert_7_ok(a)
        self.assert_kein_fehler(a)

    def test_kz81_86_35_48_und_abstimmung_1_unveraendert_bei_vorsteuer_und_mieteinnahmen(self):
        """Rechnung mit Vorsteuer UND Mieteinnahmen im selben Zeitraum: die 1576-Beine verfaelschen die Klassifikation nicht."""
        self.feb_ust()
        vorher = self.aus()
        self.freigeben(datum=FEB_10)
        self.freigeben(datum=FEB_10, netto='500.00', ust='95.00')
        nachher = self.aus()
        self.assertEqual(self.bmg_zeilen(vorher), self.bmg_zeilen(nachher))
        self.assertEqual(self.kz(nachher, '81').bemessungsgrundlage_exakt, D('1200.00'))
        self.assertEqual(self.kz(nachher, '86').bemessungsgrundlage_exakt, D('0.00'))
        self.assertEqual([(x.kennung, x.status, x.betrag) for x in vorher.abstimmungen if x.nummer in (1, 2, 3, 4, 5)],
                         [(x.kennung, x.status, x.betrag) for x in nachher.abstimmungen if x.nummer in (1, 2, 3, 4, 5)])
        # die Info-Zeile „Erloesbuchungen ohne Schluessel“ zaehlt die Vorsteuer-Beine nicht
        info = [z for z in nachher.zeilen if z.art == 'info' and z.bezeichnung.startswith('Erlösbuchungen ohne')][0]
        self.assertEqual(info.bemessungsgrundlage_exakt, D('0.00'))
        self.assertEqual(self.kz(nachher, '66').steuer, D('285.00'))

    def test_nur_rechnung_ohne_mieteinnahmen_keine_bemessungsgrundlage_und_negative_zahllast(self):
        self.freigeben(datum=FEB_10)
        a = self.aus()
        self.assertEqual(self.kz(a, '66').steuer, D('190.00'))
        self.assertEqual(self.kz(a, '81').bemessungsgrundlage_exakt, D('0.00'))
        self.assertEqual(self.kz(a, '83', 'beitrag').steuer, D('-190.00'))          # Erstattung
        self.assertEqual([x.status for x in a.abstimmungen if x.nummer == 1], ['ok'])

    def test_herkunft_3_meldet_vorsteuer_mit_rechnung_nicht_als_fremdbuchung(self):
        self.freigeben(datum=FEB_10)
        a = self.aus()
        self.assertEqual([(x.kennung, x.status) for x in a.abstimmungen if x.nummer == 3], [('3', 'ok')])

    def test_bezahlen_im_selben_monat_aendert_kz66_nicht(self):
        r = self.freigeben(datum=FEB_10)
        rechnung_bezahlen(r, date(2027, 2, 20), self.user)
        a = self.aus()
        self.assertEqual(self.kz(a, '66').steuer, D('190.00'))
        self.assert_7_ok(a)

    def test_skonto_im_zahlungsmonat_mindert_kz66(self):
        self.sollstellung(MAERZ)
        r = self.freigeben(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        rechnung_bezahlen(r, MAR_05, self.user)
        feb, mar = self.aus(), self.aus(MAR_VON, MAR_BIS)
        self.assertEqual(self.kz(feb, '66').steuer, D('190.00'))
        self.assertEqual(self.kz(mar, '66').steuer, D('-3.80'))
        self.assertEqual(self.kz(mar, '83', 'beitrag').steuer, D('231.80'))        # 228 - (-3,80)
        self.assert_7_ok(feb)
        self.assert_7_ok(mar)
        self.assertEqual(self.abst(mar, '7c').status, 'ok')

    def test_gutschrift_negative_vorsteuer(self):
        self.feb_ust()
        self.freigeben(datum=FEB_10, gutschrift=True)
        a = self.aus()
        self.assertEqual(self.kz(a, '66').steuer, D('-190.00'))
        self.assertEqual(self.kz(a, '83', 'beitrag').steuer, D('418.00'))
        self.assert_7_ok(a)

    def test_splits_je_satz(self):
        splits = [(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')]
        self.freigeben(splits=splits, kz='voll', datum=FEB_10)
        a = self.aus()
        self.assertEqual(self.kz(a, '66').steuer, D('102.00'))
        self.assert_7_ok(a)

    def test_storno_der_freigabe_saldiert_kz66(self):
        self.feb_ust()
        r = self.freigeben(datum=FEB_10)
        self.assertEqual(self.kz(self.aus(), '66').steuer, D('190.00'))
        storniere_rechnung_freigabe(r, 'Erfassungsfehler', self.user)
        a = self.aus()
        self.assertEqual(self.kz(a, '66').steuer, D('0.00'))
        self.assertEqual(self.kz(a, '83', 'beitrag').steuer, D('228.00'))
        self.assert_7_ok(a)
        self.assertEqual([x.status for x in a.abstimmungen if x.nummer == 3], ['ok'])

    def test_rechnung_ohne_vorsteuerabzug_nicht_in_kz66(self):
        self.freigeben(datum=FEB_10, kz='nicht')
        a = self.aus()
        self.assertEqual(self.kz(a, '66').steuer, D('0.00'))
        self.assert_7_ok(a)

    def test_rechnung_ausserhalb_des_zeitraums_zaehlt_nicht(self):
        self.freigeben(datum=date(2027, 3, 10))
        self.assertEqual(self.kz(self.aus(), '66').steuer, D('0.00'))
        self.assertEqual(self.kz(self.aus(MAR_VON, MAR_BIS), '66').steuer, D('190.00'))

    def test_csv_und_dict_enthalten_kz66(self):
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        a = self.aus()
        zeile = [z for z in a.als_dict()['zeilen'] if z['kz'] == '66'][0]
        self.assertEqual((zeile['steuer'], zeile['bemessungsgrundlage']), (D('190.00'), None))
        self.assertEqual({x['kennung'] for x in a.als_dict()['abstimmungen'] if x['nummer'] == 7}, {'7a', '7b', '7c', '7d', '7e', '7f', '7g'})
        csv_text = ust_voranmeldung_csv(a)
        kz66 = [z for z in csv_text.splitlines() if z.startswith('66;')]
        self.assertEqual(len(kz66), 1)
        self.assertIn(';190,00;', kz66[0] + ';')
        for kennung in ('7a', '7b', '7c', '7d'):
            self.assertIn(f'Abstimmung {kennung};', csv_text)
        self.assertTrue(any(z.startswith('83;') and ';38,00;' in z + ';' for z in csv_text.splitlines()))


# ===========================================================================================================
# Hinweise
# ===========================================================================================================
class HinweiseTest(_Basis):

    def test_hinweis_was_kz66_nicht_enthaelt_und_einfuehrungstext_statt_alter_warnung(self):
        self.freigeben(datum=FEB_10)
        a = self.aus()
        self.assertTrue(any(
            'NICHT enthalten' in h and 'Direktaufwand ohne Rechnung' in h and 'WKZ' in h and '§ 13b' in h
            and 'Einfuhr' in h and 'gemischt' in h for h in a.hinweise
        ))
        self.assertIn(
            'Vorsteuer wird ab Einführung der Stufe 5b aus Eingangsrechnungen mit Vorsteuerabzug erfasst; '
            'für Zeiträume davor ist Kz 66 unvollständig.', a.hinweise,
        )
        self.assertFalse(any('„nicht ermittelt“' in h for h in a.hinweise))      # alter Hinweis „0,00 = nicht ermittelt“
        self.assertFalse(any('1576' in w for w in a.warnungen))              # alte Warnung „Bewegung auf 1576“ entfaellt

    def test_rechnungen_ohne_vorsteuerabzug_werden_gezaehlt(self):
        self.freigeben(datum=FEB_10, kz='nicht')
        self.freigeben(datum=FEB_10, kz='nicht', netto='500.00', ust='95.00')
        self.freigeben(datum=FEB_10)                                          # voll: nicht mitgezaehlt
        a = self.aus()
        treffer = [h for h in a.hinweise if 'ohne Vorsteuerabzug' in h]
        self.assertEqual(len(treffer), 1)
        self.assertIn('2 Rechnungen', treffer[0])
        self.assertIn('285.00', treffer[0])
        self.assertFalse(any(h.startswith('Gemeinkosten ohne Vorsteuerabzug') for h in a.hinweise))     # rein steuerpflichtiges Objekt

    def test_gemeinkosten_im_gemischten_objekt(self):
        self.stichtag_vertrag(option=False)                                   # zweiter Vertrag OHNE Option -> gemischt
        self.freigeben(datum=FEB_10, kz='nicht')
        a = self.aus()
        offen = [h for h in a.hinweise if h.startswith('Gemeinkosten ohne Vorsteuerabzug in gemischt genutzten Objekten')]
        self.assertEqual(len(offen), 1)
        self.assertIn('1 Rechnungen, Σ USt 190.00', offen[0])

    def test_keine_hinweise_zu_rechnungen_ausserhalb_des_zeitraums(self):
        self.freigeben(datum=date(2027, 3, 10), kz='nicht')                  # Freigabe im Maerz, Auswertung Februar
        self.assertFalse(any('ohne Vorsteuerabzug' in h for h in self.aus().hinweise))
        self.assertTrue(any('ohne Vorsteuerabzug' in h for h in self.aus(MAR_VON, MAR_BIS).hinweise))


# ===========================================================================================================
# Verbuchen
# ===========================================================================================================
class VerbuchenMitVorsteuerTest(_Basis):

    def verrechnung(self, va):
        return [(b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag) for b in self.verrechnungsbuchungen(va)]

    def test_zahllast_38_und_1576_nach_verbuchen_null(self):
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        self.assertEqual(self.saldo('1576'), D('-190.00'))
        v = self.vorschau()
        self.assertEqual((v.ust_betrag, v.vorsteuer_betrag, v.zahllast), (D('228.00'), D('190.00'), D('38.00')))
        va = self.verbuche(hash_=v.vorschau_hash)
        self.assertEqual((va.ust_betrag, va.vorsteuer_betrag, va.zahllast), (D('228.00'), D('190.00'), D('38.00')))
        self.assertEqual(self.verrechnung(va), [('1776', '1780', D('228.00')), ('1780', '1576', D('190.00'))])
        self.assertEqual((self.saldo('1576'), self.saldo('1780'), self.saldo('1776')), (D('0.00'), D('38.00'), D('0.00')))
        self.assertEqual(offener_betrag(va), D('38.00'))

    def test_verrechnungsbuchungen_sind_nicht_vorsteuer_gekennzeichnet_und_aendern_die_auswertung_nicht(self):
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        vorher = self.aus()
        va = self.verbuche()
        for b in self.verrechnungsbuchungen(va):
            self.assertEqual((b.steuer_kz, b.ust_satz, b.eingangsrechnung_id, b.ust_voranmeldung_id), ('', None, None, va.id))
        nachher = self.aus()
        self.assertEqual(
            [(z.kz, z.art, z.ust_satz, z.bemessungsgrundlage_exakt, z.steuer) for z in vorher.zeilen],
            [(z.kz, z.art, z.ust_satz, z.bemessungsgrundlage_exakt, z.steuer) for z in nachher.zeilen],
        )
        self.assertEqual(self.kz(nachher, '66').steuer, D('190.00'))
        self.assert_7_ok(nachher)
        self.assert_kein_fehler(nachher)

    def test_vorsteuer_groesser_ust_ist_erstattung(self):
        self.feb_ust()
        self.freigeben(datum=FEB_10, netto='2000.00', ust='380.00')
        v = self.vorschau()
        self.assertEqual((v.ust_betrag, v.vorsteuer_betrag, v.zahllast), (D('228.00'), D('380.00'), D('-152.00')))
        va = self.verbuche(hash_=v.vorschau_hash)
        self.assertEqual(va.zahllast, D('-152.00'))
        self.assertEqual(self.verrechnung(va), [('1776', '1780', D('228.00')), ('1780', '1576', D('380.00'))])
        self.assertEqual((self.saldo('1780'), self.saldo('1576')), (D('-152.00'), D('0.00')))     # Erstattung: Soll auf 1780
        self.assertEqual(offener_betrag(va), D('-152.00'))

    def test_gutschrift_negative_vorsteuer_tauscht_die_beine(self):
        self.feb_ust()
        self.freigeben(datum=FEB_10, gutschrift=True)
        v = self.vorschau()
        self.assertEqual((v.ust_betrag, v.vorsteuer_betrag, v.zahllast), (D('228.00'), D('-190.00'), D('418.00')))
        va = self.verbuche(hash_=v.vorschau_hash)
        self.assertEqual(self.verrechnung(va), [('1776', '1780', D('228.00')), ('1576', '1780', D('190.00'))])
        self.assertEqual((self.saldo('1576'), self.saldo('1780')), (D('0.00'), D('418.00')))

    def test_skonto_korrektur_im_zahlungsmonat(self):
        self.sollstellung(MAERZ)
        r = self.freigeben(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        rechnung_bezahlen(r, MAR_05, self.user)
        va = self.verbuche(MAR_VON, MAR_BIS)
        self.assertEqual((va.ust_betrag, va.vorsteuer_betrag, va.zahllast), (D('228.00'), D('-3.80'), D('231.80')))
        self.assertEqual(self.verrechnung(va), [('1776', '1780', D('228.00')), ('1576', '1780', D('3.80'))])

    def test_hash_aendert_sich_bei_neuer_und_stornierter_vorsteuerbuchung(self):
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        h1 = self.vorschau().vorschau_hash
        self.assertEqual(self.vorschau().vorschau_hash, h1)                    # stabil
        r2 = self.freigeben(datum=FEB_10, netto='100.00', ust='19.00')
        h2 = self.vorschau().vorschau_hash
        self.assertNotEqual(h2, h1)
        storniere_rechnung_freigabe(r2, 'Fehler', self.user)
        h3 = self.vorschau().vorschau_hash
        self.assertNotEqual(h3, h2)
        self.assertNotEqual(h3, h1)                                            # Original + Storno stehen im Hauptbuch

    def test_veralteter_hash_nach_neuer_vorsteuerbuchung_409(self):
        from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import UStVoranmeldungKonflikt
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        alt = self.vorschau().vorschau_hash
        self.freigeben(datum=FEB_10, netto='100.00', ust='19.00')
        with self.assertRaises(UStVoranmeldungKonflikt):
            self.verbuche(hash_=alt)
        self.assertEqual(self.anzahl_va(), 0)

    def test_storno_der_voranmeldung_stellt_1576_wieder_her(self):
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        va = self.verbuche()
        self.assertEqual(self.saldo('1576'), D('0.00'))
        self.storniere(va)
        self.assertEqual((self.saldo('1576'), self.saldo('1780'), self.saldo('1776')),
                         (D('-190.00'), D('0.00'), D('228.00')))             # Rohstand wie vor dem Verbuchen (1776: Sollstellung)
        a = self.aus()
        self.assertEqual((self.kz(a, '66').steuer, self.kz(a, '83', 'beitrag').steuer), (D('190.00'), D('38.00')))
        self.assertEqual(self.verbuche().zahllast, D('38.00'))                  # Zeitraum wieder offen: neu verbuchbar

    def test_voranmeldung_stornieren_rechnung_freigeben_neu_verbuchen_enthaelt_sie(self):
        """E5-Gegenprobe im Zusammenspiel: gesperrt solange verbucht; nach Storno der VA moeglich; Neuverbuchung enthaelt sie."""
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        va = self.verbuche()
        vorher = Buchung.objects.count()
        r2 = self.rechnung(netto='100.00', ust='19.00')
        with self.assertRaises(UStZeitraumGesperrt):                              # Freigabe im verbuchten Zeitraum
            rechnung_freigeben(r2, self.k50100, self.user, buchungsdatum=FEB_10)
        self.assertEqual(Buchung.objects.count(), vorher)
        r2.refresh_from_db()
        self.assertEqual(r2.status, 'in_buchhaltung')

        self.storniere(va)
        rechnung_freigeben(r2, self.k50100, self.user, buchungsdatum=FEB_10)     # jetzt moeglich
        v = self.vorschau()
        self.assertEqual((v.vorsteuer_betrag, v.zahllast), (D('209.00'), D('19.00')))
        va2 = self.verbuche(hash_=v.vorschau_hash, berichtigung=True)
        self.assertEqual((va2.vorsteuer_betrag, va2.berichtigung), (D('209.00'), True))
        self.assertEqual(self.kz(self.aus(), '66').steuer, D('209.00'))
        self.assertEqual(self.saldo('1576'), D('0.00'))

    def test_skonto_und_storno_im_verbuchten_zeitraum_scheitern(self):
        self.feb_ust()
        self.sollstellung(MAERZ)
        r = self.freigeben(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        r_storno = self.freigeben(datum=FEB_10, netto='100.00', ust='19.00')
        self.verbuche()                                                          # Februar
        self.verbuche(MAR_VON, MAR_BIS)                                          # Maerz
        with self.assertRaises(ValidationError):                                 # Skonto-Korrektur im verbuchten Maerz
            rechnung_bezahlen(r, MAR_05, self.user)
        with self.assertRaises(ValidationError):                                 # Storno zum Originaldatum im verbuchten Februar
            storniere_rechnung_freigabe(r_storno, 'Fehler', self.user)
        r.refresh_from_db()
        self.assertEqual(r.status, 'freigegeben')


# ===========================================================================================================
# Abstimmungen 7a-7d
# ===========================================================================================================
class Abstimmung7Test(_Basis):

    def keyless_1576(self, betrag='19.00', soll='1576', haben='18000', datum=FEB_10, status='festgeschrieben', **kw):
        return Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D(betrag), soll_konto=self.konto(soll),
            haben_konto=self.konto(haben), buchungsdatum=datum, wirtschaftsjahr=self.wj, status=status,
            erstellt_von=self.user, **kw,
        )

    # --- 7a ----------------------------------------------------------------------------------------------------
    def test_7a_ok_ohne_bewegung_und_mit_vorsteuer(self):
        self.assertEqual(self.abst(self.aus(), '7a').status, 'ok')
        self.freigeben(datum=FEB_10)
        self.assertEqual(self.abst(self.aus(), '7a').status, 'ok')

    def test_7a_fehler_bei_1576_buchung_ohne_schluessel_und_sperrt_verbuchen(self):
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        self.keyless_1576()
        a = self.aus()
        self.assertEqual(self.abst(a, '7a').status, 'fehler')
        self.assertEqual(self.abst(a, '7a').betrag, D('-19.00'))
        self.assertEqual(self.kz(a, '66').steuer, D('190.00'))                  # die Buchung ohne Schluessel fehlt in Kz 66
        self.assertIn(7, SPERRENDE_ABSTIMMUNGEN)
        v = self.vorschau()
        self.assertFalse(v.verbuchbar)
        self.assertTrue(any('Abstimmung 7a' in h for h in v.hindernisse), v.hindernisse)
        with self.assertRaises(ValidationError):
            self.verbuche(hash_=v.vorschau_hash)
        self.assertEqual(self.anzahl_va(), 0)

    def test_7a_warnung_wenn_buchungen_ohne_schluessel_sich_aufheben(self):
        orig = self.keyless_1576()
        self.keyless_1576(soll='18000', haben='1576', storno_von=orig)
        a = self.aus()
        self.assertEqual((self.abst(a, '7a').status, self.abst(a, '7a').betrag), ('warnung', D('0.00')))
        self.assertTrue(self.vorschau().verbuchbar)                              # nur Fehler sperrt

    def test_7a_entwurf_zaehlt_nicht_und_ist_abstimmung_5(self):
        self.keyless_1576(status='entwurf')
        a = self.aus()
        self.assertEqual(self.abst(a, '7a').status, 'ok')
        self.assertEqual([x.status for x in a.abstimmungen if x.nummer == 5], ['fehler'])

    def test_4a_4b_1_6_sperren_weiterhin_nicht_und_7b_7c_7d_auch_nicht(self):
        self.assertEqual(set(SPERRENDE_ABSTIMMUNGEN), {2, 5, 7})
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        # 7c-Warnung provozieren: Vorsteuer-Bein im Hauptbuch weicht vom Nebenbuch ab
        Buchung.objects.filter(steuer_kz='vorsteuer').update(betrag=D('180.00'))
        self.direktaufwand('50.00')                                           # 7d-Hinweis provozieren
        a = self.aus()
        self.assertEqual(self.abst(a, '7c').status, 'warnung')
        self.assertIn('Vorsteuer evtl. nicht erfasst', self.abst(a, '7d').text)
        v = self.vorschau()
        self.assertTrue(v.verbuchbar, v.hindernisse)
        self.assertEqual(self.verbuche(hash_=v.vorschau_hash).vorsteuer_betrag, D('180.00'))

    # --- 7b ----------------------------------------------------------------------------------------------------
    def _constraint_entfernen(self):
        """Der DB-Constraint ``ck_buchung_vorsteuer_herkunft`` verhindert 'vorsteuer' ohne Rechnung schon regulaer;
        fuer den Defensiv-Test wird er innerhalb der Test-Transaktion entfernt (Rollback stellt ihn wieder her)."""
        with connection.cursor() as c:
            c.execute('SET CONSTRAINTS ALL IMMEDIATE')
            c.execute('ALTER TABLE buchhaltung_buchung DROP CONSTRAINT ck_buchung_vorsteuer_herkunft')

    def test_7b_ok_mit_rechnung(self):
        self.freigeben(datum=FEB_10)
        self.assertEqual(self.abst(self.aus(), '7b').status, 'ok')

    def test_7b_warnung_vorsteuer_ohne_rechnung(self):
        self._constraint_entfernen()
        self.keyless_1576(steuer_kz='vorsteuer', ust_satz=D('19.00'))
        a = self.aus()
        b = self.abst(a, '7b')
        self.assertEqual((b.status, b.betrag), ('warnung', D('19.00')))
        self.assertEqual(self.abst(a, '7a').status, 'ok')                        # Schluessel gesetzt -> 7a ok
        self.assertEqual(self.kz(a, '66').steuer, D('19.00'))                    # Soll 1576 = abziehbare Vorsteuer
        self.assertEqual([x.status for x in a.abstimmungen if x.nummer == 3], ['warnung'])   # ohne Rechnung = Fremdbuchung
        self.assertTrue(self.vorschau().verbuchbar)                              # 7b sperrt nicht

    # --- 7c ----------------------------------------------------------------------------------------------------
    def test_7c_ok_ueber_freigabe_skonto_storno(self):
        self.sollstellung(MAERZ)
        r = self.freigeben(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        r2 = self.freigeben(datum=FEB_10, netto='100.00', ust='19.00')
        storniere_rechnung_freigabe(r2, 'Fehler', self.user)
        self.freigeben(datum=FEB_10, gutschrift=True, netto='200.00', ust='38.00')
        rechnung_bezahlen(r, MAR_05, self.user)
        feb, mar = self.aus(), self.aus(MAR_VON, MAR_BIS)
        self.assertEqual((self.abst(feb, '7c').status, self.abst(mar, '7c').status), ('ok', 'ok'), (self.abst(feb, '7c').text,))
        self.assertIn('3 Rechnung', self.abst(feb, '7c').text)
        self.assertIn('1 Rechnung', self.abst(mar, '7c').text)

    def test_7c_warnung_mit_rechnungsnummer_bei_abweichung(self):
        r = self.freigeben(datum=FEB_10)
        Buchung.objects.filter(eingangsrechnung=r, steuer_kz='vorsteuer').update(betrag=D('180.00'))
        c = self.abst(self.aus(), '7c')
        self.assertEqual((c.status, c.betrag), ('warnung', D('-10.00')))
        self.assertIn('RE-001', c.text)
        self.assertIn('180', c.text)
        self.assertIn('190', c.text)

    def test_7c_warnung_wenn_skonto_bein_fehlt(self):
        r = self.freigeben(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        rechnung_bezahlen(r, MAR_05, self.user)
        Buchung.objects.filter(eingangsrechnung=r, buchungsdatum=MAR_05, steuer_kz='vorsteuer').delete()
        c = self.abst(self.aus(MAR_VON, MAR_BIS), '7c')
        self.assertEqual(c.status, 'warnung')
        self.assertIn('erwartet -3.80', c.text)

    def test_7c_warnung_wenn_vorsteuer_buchung_der_freigabe_fehlt(self):
        r = self.freigeben(datum=FEB_10)
        Buchung.objects.filter(eingangsrechnung=r, steuer_kz='vorsteuer').delete()
        c = self.abst(self.aus(), '7c')
        self.assertEqual(c.status, 'warnung')
        self.assertIn('erwartet 190.00', c.text)

    def test_7c_ok_ohne_rechnungen(self):
        c = self.abst(self.aus(), '7c')
        self.assertEqual(c.status, 'ok')

    # --- 7d ----------------------------------------------------------------------------------------------------
    def direktaufwand(self, betrag, haben='18000', datum=FEB_10, **kw):
        return Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D(betrag), soll_konto=self.k50100,
            haben_konto=self.konto(haben), buchungsdatum=datum, wirtschaftsjahr=self.wj, status='festgeschrieben',
            erstellt_von=self.user, **kw,
        )

    def test_7d_ok_ohne_ausgaben(self):
        d = self.abst(self.aus(), '7d')
        self.assertEqual((d.status, d.betrag), ('ok', D('0.00')))
        self.assertNotIn('Vorsteuer evtl. nicht erfasst', d.text)

    def test_7d_hinweis_zaehlt_direktaufwand_und_wkz_nicht_aber_rechnungen_stornos_und_andere_monate(self):
        from apps.rechnungen.services.rechnung_op_service import get_or_create_kreditor_konto
        kreditorkonto = get_or_create_kreditor_konto(self.kreditor, self.objekt, jahr=2027).kontonummer
        self.direktaufwand('119.00')                                            # E-Banking-Direktaufwand: Soll Aufwand / Haben Bank
        self.direktaufwand('238.00', haben=kreditorkonto)                             # WKZ/Journal: Soll Aufwand / Haben Kreditor
        storniert = self.direktaufwand('500.00')                                # storniert -> weder Original noch Gegenbuchung
        Buchung.objects.filter(pk=storniert.pk).update(status='storniert')
        Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D('500.00'), soll_konto=self.konto('18000'),
            haben_konto=self.k50100, buchungsdatum=FEB_10, wirtschaftsjahr=self.wj, status='festgeschrieben',
            storno_von=storniert,
        )
        self.direktaufwand('77.00', datum=date(2027, 3, 3))                     # anderer Monat
        self.freigeben(datum=FEB_10, kz='nicht')                                # Rechnung 'nicht'
        r = self.freigeben(datum=FEB_10)                                        # Rechnung 'voll' ...
        rechnung_bezahlen(r, date(2027, 2, 20), self.user)                      # ... bezahlt: Aufwand/15900, Kreditor/13600
        a = self.aus()
        d = self.abst(a, '7d')
        self.assertEqual((d.status, d.betrag), ('ok', D('357.00')))               # Hinweis: kein Fehler/keine Warnung
        self.assertIn('Vorsteuer evtl. nicht erfasst: 2 Buchungen, Σ brutto 357.00', d.text)
        self.assertTrue(self.vorschau().verbuchbar)

    def test_7d_zaehlt_rechnung_mit_eingangsrechnung_nicht(self):
        r = self.freigeben(datum=FEB_10)
        self.direktaufwand('19.00', eingangsrechnung=r)
        self.assertEqual(self.abst(self.aus(), '7d').betrag, D('0.00'))

    # --- Reihenfolge / Nummer -----------------------------------------------------------------------------------
    def test_abstimmung_nummer_7_mit_sechs_kennungen_nach_6(self):
        a = self.aus()
        self.assertEqual([(x.nummer, x.kennung) for x in a.abstimmungen if x.nummer == 7],
                         [(7, '7a'), (7, '7b'), (7, '7c'), (7, '7d'), (7, '7e'), (7, '7f'), (7, '7g')])


# ===========================================================================================================
# Nachmeldung (Abstimmung 6)
# ===========================================================================================================
class NachmeldungVorsteuerTest(_Basis):

    def test_nachtraegliche_vorsteuer_buchung_ist_warnung(self):
        """Die Zeitraumsperre verhindert sie regulaer; Altweg wird hier durch Aussetzen der Sperre simuliert."""
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        va = self.verbuche()
        self.assertEqual(self.aus().nachmeldungen, ())
        r2 = self.rechnung(netto='100.00', ust='19.00')
        with mock.patch('apps.buchhaltung.services.ust_voranmeldung_sperre_service.pruefe_ust_zeitraum_offen'):
            rechnung_freigeben(r2, self.k50100, self.user, buchungsdatum=FEB_10)
        a = self.aus()
        arten = {n.art for n in a.nachmeldungen}
        self.assertEqual(arten, {'buchung', 'abweichung'})
        abw = [n for n in a.nachmeldungen if n.art == 'abweichung'][0]
        self.assertIn('Vorsteuer 190.00 (verbucht) gegen 209.00 (Neuberechnung)', abw.text)
        self.assertEqual(abw.betrag, D('-19.00'))                                  # Zahllast 19 niedriger als verbucht
        self.assertEqual(abw.va_id, va.id)
        abst6 = [x for x in a.abstimmungen if x.nummer == 6]
        self.assertEqual([x.status for x in abst6], ['warnung'])

    def test_nachtraegliche_vorsteuer_stornierung_ist_abweichung(self):
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        self.verbuche()
        Buchung.objects.filter(steuer_kz='vorsteuer').update(betrag=D('150.00'))          # Direkt-DB-Aenderung (Altweg)
        a = self.aus()
        abw = [n for n in a.nachmeldungen if n.art == 'abweichung']
        self.assertEqual(len(abw), 1)
        self.assertIn('Vorsteuer 190.00 (verbucht) gegen 150.00 (Neuberechnung)', abw[0].text)

    def test_ohne_aenderung_keine_nachmeldung(self):
        self.feb_ust()
        self.freigeben(datum=FEB_10)
        self.verbuche()
        a = self.aus()
        self.assertEqual(a.nachmeldungen, ())
        self.assertEqual([x.status for x in a.abstimmungen if x.nummer == 6], ['ok'])


# ===========================================================================================================
# F9: manuelle Journalbuchung auf 1576 in ZH/SEV gesperrt
# ===========================================================================================================
class F9ManuellVorsteuerkontoTest(_Basis):

    URL = '/api/v1/buchungen/'

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def payload(self, soll='18000', haben='41500', objekt=None, wj=None, **extra):
        objekt, wj = objekt or self.objekt, wj or self.wj
        konto = lambda nr: str(Konto.objects.get(wirtschaftsjahr=wj, kontonummer=nr).pk)
        body = {
            'objekt': str(objekt.id), 'betrag': '19.00', 'soll_konto': konto(soll), 'haben_konto': konto(haben),
            'buchungsdatum': '2027-04-12', 'status': 'entwurf', 'buchungstext': 'Test', 'wirtschaftsjahr': str(wj.id),
        }
        body.update(extra)
        return body

    def test_post_1576_im_soll_und_im_haben_400(self):
        n = Buchung.objects.count()
        for soll, haben in (('1576', '18000'), ('18000', '1576')):
            resp = self.client.post(self.URL, self.payload(soll, haben), format='json')
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn('1576 wird nur über Eingangsrechnungen mit Vorsteuer bebucht', str(resp.json()))
            self.assertIn(MSG_MANUELL_1576_GESPERRT, str(resp.json()))
        self.assertEqual(Buchung.objects.count(), n)

    def test_post_festgeschrieben_ebenfalls_400(self):
        resp = self.client.post(self.URL, self.payload('1576', '18000', status='festgeschrieben'), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_zh_ohne_steuer_ebenfalls_gesperrt(self):
        self.objekt.umsatzsteuer_pflichtig = False
        self.objekt.save(update_fields=['umsatzsteuer_pflichtig'])
        resp = self.client.post(self.URL, self.payload('1576', '18000'), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_sev_gesperrt(self):
        sev = lege_objekt('990419', typ='SEV')
        wj = lege_wj(sev)
        for nr in ('1576', '18000'):
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=nr)
        resp = self.client.post(self.URL, self.payload('1576', '18000', objekt=sev, wj=wj), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_andere_konten_unberuehrt_1780_hat_eigene_sperre(self):
        """F9 betrifft 1576; 1780 ist seit der 1780-Sperre ebenfalls zu (test_manuelle_buchung_1780_sperre)."""
        resp = self.client.post(self.URL, self.payload('18000', '41500'), format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(self.URL, self.payload('18000', '1780'), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_weg_objekt_unveraendert(self):
        weg = lege_objekt('990418', typ='WEG', pflichtig=False)
        wj = lege_wj(weg, mit_konten=False)
        for nr in ('1576', '18000'):
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=nr, direktes_buchen=True)
        for soll, haben in (('1576', '18000'), ('18000', '1576')):
            resp = self.client.post(self.URL, self.payload(soll, haben, objekt=weg, wj=wj), format='json')
            self.assertEqual(resp.status_code, 201, resp.content)

    def test_patch_auf_1576_gesperrt_aber_text_aenderung_an_altbuchung_nicht(self):
        normal = self.client.post(self.URL, self.payload(), format='json').json()
        k1576 = str(self.k1576.pk)
        resp = self.client.patch(f"{self.URL}{normal['id']}/", {'haben_konto': k1576}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.put(f"{self.URL}{normal['id']}/", self.payload('1576', '18000'), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        # Altbuchung (vor F9 manuell auf 1576 gebucht, hier direkt angelegt): Textaenderung bebucht 1576 nicht neu
        alt = Buchung.objects.create(
            objekt=self.objekt, betrag=D('5.00'), soll_konto=self.k1576, haben_konto=self.konto('18000'),
            buchungsdatum=date(2027, 4, 1), wirtschaftsjahr=self.wj, status='entwurf', erstellt_von=self.user,
        )
        resp = self.client.patch(f'{self.URL}{alt.id}/', {'buchungstext': 'neu'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_neu_buchen_kopie_auf_1576_gesperrt(self):
        alt = Buchung.objects.create(
            objekt=self.objekt, betrag=D('5.00'), soll_konto=self.k1576, haben_konto=self.konto('18000'),
            buchungsdatum=date(2027, 4, 1), wirtschaftsjahr=self.wj, status='storniert', erstellt_von=self.user,
        )
        n = Buchung.objects.count()
        resp = self.client.post(f'{self.URL}{alt.id}/neu-buchen/', {}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('1576 wird nur über Eingangsrechnungen', resp.json()['error'])
        self.assertEqual(Buchung.objects.count(), n)

    def test_interne_services_buchen_weiter_auf_1576(self):
        """Freigabe, Bezahlen mit Skonto, Storno und Voranmeldung buchen ueber Buchung.objects.create -> nicht betroffen."""
        self.feb_ust()
        r = self.freigeben(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        self.assertEqual(Buchung.objects.filter(eingangsrechnung=r, soll_konto__kontonummer='1576').count(), 1)
        rechnung_bezahlen(r, MAR_05, self.user)
        self.assertEqual(Buchung.objects.filter(eingangsrechnung=r, haben_konto__kontonummer='1576').count(), 1)
        r2 = self.freigeben(datum=FEB_10, netto='100.00', ust='19.00')
        storniere_rechnung_freigabe(r2, 'Fehler', self.user)
        va = self.verbuche()
        self.assertEqual(va.vorsteuer_betrag, D('190.00'))
        self.assertTrue(UStVoranmeldung.objects.filter(pk=va.pk).exists())
        # und der manuelle Pfad bleibt trotzdem zu
        resp = self.client.post(self.URL, self.payload('1576', '18000', buchungsdatum='2027-04-12'), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_ebanking_sachkonto_weg_bleibt_gesperrt(self):
        ku = self.umsatz('-40.00')
        n = Buchung.objects.count()
        with self.assertRaises(ValidationError) as ctx:
            verbuche(ku, self.user, gegenkonto=self.k1576)
        self.assertEqual(ctx.exception.messages, [MSG_UST_KONTO_NUR_UEBER_VORANMELDUNG])
        ku2 = self.umsatz('40.00', datum=date(2027, 4, 16))
        with self.assertRaises(ValidationError):
            verbuche(ku2, self.user, gegenkonto=self.k1576)
        self.assertEqual(Buchung.objects.count(), n)
