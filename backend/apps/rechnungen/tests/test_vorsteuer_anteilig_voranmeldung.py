"""
Stufe 5c-2: Anbindung von ``vorsteuer_kz='anteilig'`` an die USt-Voranmeldung (5a/5b-2): Kz 66 aus den 1576-Beinen, keine
sperrende Abstimmung, Verhalten der Abstimmung 7c.

7c (Nebenbuch je Rechnung): wird fuer 'anteilig' mit einbezogen — erwartet wird im Freigabe-Zeitraum der festgehaltene
``vorsteuer_betrag`` (Summe der abziehbaren Anteile, Gutschrift negativ), im Zahlungs-Zeitraum minus die Skonto-Korrektur
(``skonto_vorsteuer_anteilig`` aus dem Quote-Snapshot). Eine korrekt gebuchte Rechnung erzeugt daher keine Warnung.
Zahlenbasis wie ``test_vorsteuer_anteilig_buchung`` (Quote 40 %, 76,00 abziehbar, Skonto-Korrektur 1,52).
"""
from datetime import date

from apps.buchhaltung.models import Buchung
from apps.buchhaltung.services.ust_voranmeldung_service import UStAuswertung, werte_aus
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import SPERRENDE_ABSTIMMUNGEN
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.ust_va_hilfen import FEB_BIS, FEB_VON, MAR_BIS, MAR_VON
from apps.objekte.models import Einheit
from apps.personen.models import Mietvertrag
from apps.rechnungen.models import Rechnung
from apps.rechnungen.services.rechnung_op_service import rechnung_freigeben
from apps.rechnungen.services.rechnung_storno_service import storniere_rechnung_freigabe
from apps.rechnungen.services.rechnung_zahlung_service import rechnung_bezahlen
from apps.rechnungen.tests.test_vorsteuer_anteilig_buchung import AnteiligBasis

FEB_10 = date(2027, 2, 10)
MAR_05 = date(2027, 3, 5)


class VoranmeldungAnteiligBasis(AnteiligBasis):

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

    def assert_7_ok(self, a):
        for kennung in ('7a', '7b', '7c'):
            self.assertEqual(self.abst(a, kennung).status, 'ok', (kennung, self.abst(a, kennung).text))

    def assert_kein_fehler(self, a):
        self.assertEqual([(x.kennung, x.text) for x in a.abstimmungen if x.status == 'fehler'], [])


class Kz66AnteiligTest(VoranmeldungAnteiligBasis):

    def test_freigabe_kz66_ist_der_abziehbare_anteil(self):
        self.anteilig(datum=FEB_10)
        a = self.aus()
        z = self.kz(a, '66')
        self.assertEqual((z.steuer, z.bemessungsgrundlage), (D('76.00'), None))
        self.assertEqual(self.kz(a, '83', 'beitrag').steuer, D('-76.00'))
        self.assert_7_ok(a)
        self.assert_kein_fehler(a)
        self.assertIn('1 Rechnung', self.abst(a, '7c').text)

    def test_skonto_im_selben_monat_kz66_gleich_vorsteuer_minus_korrektur(self):
        r = self.anteilig(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        rechnung_bezahlen(r, date(2027, 2, 20), self.user)
        a = self.aus()
        self.assertEqual(self.kz(a, '66').steuer, D('74.48'))               # Σ vst - Σ vst_korr = 76,00 - 1,52
        self.assert_7_ok(a)
        self.assert_kein_fehler(a)

    def test_skonto_im_zahlungsmonat_mindert_kz66_und_7c_bleibt_ok(self):
        r = self.anteilig(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        rechnung_bezahlen(r, MAR_05, self.user)
        feb, mar = self.aus(), self.aus(MAR_VON, MAR_BIS)
        self.assertEqual(self.kz(feb, '66').steuer, D('76.00'))
        self.assertEqual(self.kz(mar, '66').steuer, D('-1.52'))
        self.assert_7_ok(feb)
        self.assert_7_ok(mar)
        self.assertIn('1 Rechnung', self.abst(mar, '7c').text)

    def test_gutschrift_negative_vorsteuer_rounddown(self):
        self.anteilig(datum=FEB_10, netto='100.10', ust='19.02', gutschrift=True)
        a = self.aus()
        self.assertEqual(self.kz(a, '66').steuer, D('-7.60'))      # symmetrisch zur Rechnung (5c-6a)
        self.assert_7_ok(a)

    def test_splits_mit_restcents(self):
        from apps.rechnungen.tests.test_vorsteuer_anteilig_buchung import SPLITS_RESTCENT
        self.anteilig(splits=SPLITS_RESTCENT(self), kz='nicht', datum=FEB_10)
        a = self.aus()
        self.assertEqual(self.kz(a, '66').steuer, D('4.49'))
        self.assert_7_ok(a)

    def test_quote_null_kein_bein_7c_ok_und_ohne_falsche_meldung(self):
        self.schluessel_feststellen('0.00')
        r = self.anteilig(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        rechnung_bezahlen(r, MAR_05, self.user)
        feb, mar = self.aus(), self.aus(MAR_VON, MAR_BIS)
        self.assertEqual((self.kz(feb, '66').steuer, self.kz(mar, '66').steuer), (D('0.00'), D('0.00')))
        self.assert_7_ok(feb)
        self.assert_7_ok(mar)
        self.assertIn('1 Rechnung', self.abst(feb, '7c').text)             # die Rechnung wird mitgeprueft (erwartet 0)

    def test_storno_der_freigabe_saldiert_kz66(self):
        r = self.anteilig(datum=FEB_10)
        storniere_rechnung_freigabe(r, 'Erfassungsfehler', self.user)
        a = self.aus()
        self.assertEqual(self.kz(a, '66').steuer, D('0.00'))
        self.assert_7_ok(a)
        self.assertEqual([x.status for x in a.abstimmungen if x.nummer == 3], ['ok'])

    def test_mischung_voll_und_anteilig_und_nicht(self):
        einheit = Einheit.objects.get(pk=Mietvertrag.objects.filter(umsatzsteuer_option=True).first().einheit_id)
        r_voll = self.rechnung(kz='nicht', kostenverursacher=einheit)                 # steuerpflichtige Einheit -> 'voll'
        rechnung_freigeben(r_voll, self.k50100, self.user, buchungsdatum=FEB_10, vorsteuer_kz='voll')
        self.anteilig(datum=FEB_10)
        self.freigeben(kz='nicht', datum=FEB_10)
        a = self.aus()
        self.assertEqual(self.kz(a, '66').steuer, D('266.00'))                         # 190,00 + 76,00; 'nicht' zaehlt nicht
        self.assert_7_ok(a)
        self.assert_kein_fehler(a)


class Abstimmung7cAnteiligTest(VoranmeldungAnteiligBasis):

    def test_7c_ok_ueber_freigabe_skonto_storno_gutschrift(self):
        r = self.anteilig(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        r2 = self.anteilig(datum=FEB_10, netto='100.00', ust='19.00')
        storniere_rechnung_freigabe(r2, 'Fehler', self.user)
        self.anteilig(datum=FEB_10, gutschrift=True, netto='200.00', ust='38.00')
        rechnung_bezahlen(r, MAR_05, self.user)
        feb, mar = self.aus(), self.aus(MAR_VON, MAR_BIS)
        self.assertEqual((self.abst(feb, '7c').status, self.abst(mar, '7c').status), ('ok', 'ok'), (self.abst(feb, '7c').text,))
        self.assertIn('3 Rechnung', self.abst(feb, '7c').text)
        self.assertIn('1 Rechnung', self.abst(mar, '7c').text)

    def test_7c_warnung_bei_abweichendem_bein(self):
        r = self.anteilig(datum=FEB_10)
        Buchung.objects.filter(eingangsrechnung=r, steuer_kz='vorsteuer').update(betrag=D('70.00'))
        c = self.abst(self.aus(), '7c')
        self.assertEqual((c.status, c.betrag), ('warnung', D('-6.00')))
        self.assertIn('RE-001', c.text)
        self.assertIn('erwartet 76.00', c.text)
        self.assert_kein_fehler(self.aus())                                    # 7c sperrt nicht

    def test_7c_warnung_wenn_skonto_bein_fehlt_erwartet_korrektur(self):
        r = self.anteilig(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        rechnung_bezahlen(r, MAR_05, self.user)
        Buchung.objects.filter(eingangsrechnung=r, buchungsdatum=MAR_05, steuer_kz='vorsteuer').delete()
        c = self.abst(self.aus(MAR_VON, MAR_BIS), '7c')
        self.assertEqual(c.status, 'warnung')
        self.assertIn('erwartet -1.52', c.text)

    def test_7c_warnung_wenn_freigabe_bein_fehlt(self):
        r = self.anteilig(datum=FEB_10)
        Buchung.objects.filter(eingangsrechnung=r, steuer_kz='vorsteuer').delete()
        c = self.abst(self.aus(), '7c')
        self.assertEqual(c.status, 'warnung')
        self.assertIn('erwartet 76.00', c.text)

    def test_7c_erwartet_den_snapshot_nicht_die_aktuelle_quote(self):
        r = self.anteilig(datum=FEB_10)
        self.schluessel_feststellen('90.00')                                   # ersetzt den Schluessel; r behaelt 40 %
        self.assertEqual(self.abst(self.aus(), '7c').status, 'ok')
        r.refresh_from_db()
        self.assertEqual(r.vorsteuer_quote, D('40.00'))

    def test_7c_snapshot_quote_fehlt_nicht_ermittelbar_ohne_absturz(self):
        """Defensiv: fehlt der Quote-Snapshot (Constraint verbietet das), wird die Rechnung als 'nicht ermittelbar' gemeldet."""
        from apps.buchhaltung.services import ust_voranmeldung_service as svc
        r = self.anteilig(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        rechnung_bezahlen(r, MAR_05, self.user)
        r.refresh_from_db()
        r.vorsteuer_quote = None                                                # nur im Speicher
        self.assertIsNone(svc._erwartete_vorsteuer(r, MAR_VON, MAR_BIS))


class VerbuchenAnteiligTest(VoranmeldungAnteiligBasis):

    def test_voranmeldung_verbuchen_mit_anteiliger_vorsteuer_und_skonto(self):
        r = self.anteilig(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        rechnung_bezahlen(r, date(2027, 2, 20), self.user)
        a = self.aus()
        self.assertFalse([x for x in a.abstimmungen if x.kennung in SPERRENDE_ABSTIMMUNGEN and x.status == 'fehler'])
        v = self.vorschau()
        self.assertEqual(v.hindernisse, ())
        self.assertEqual(v.vorsteuer_betrag, D('74.48'))
        va = self.verbuche(FEB_VON, FEB_BIS)
        self.assertEqual(va.vorsteuer_betrag, D('74.48'))
        self.assertEqual(self.saldo('1576'), D('0.00'))                          # 1576 nach dem Verbuchen ausgeglichen
        # der Zeitraum ist danach gesperrt (E5) — auch fuer weitere Vorsteuer-Beine
        r2 = self.rechnung(kz='nicht', datum=FEB_10)
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            rechnung_freigeben(r2, self.k50100, self.user, vorsteuer_kz='anteilig')
        r2.refresh_from_db()
        self.assertEqual(r2.status, 'in_buchhaltung')


class NachbesserungenAnteiligTest(VoranmeldungAnteiligBasis):

    def test_skonto_deckelung_7c_und_kz66(self):
        self.schluessel_feststellen('50.00')
        r = self.anteilig(datum=FEB_10, netto='1.00', ust='0.01', satz='1.00', skonto=('50.00', '0.51'),
                          skonto_frist=date(2027, 3, 31))
        rechnung_bezahlen(r, MAR_05, self.user)
        feb, mar = self.aus(), self.aus(MAR_VON, MAR_BIS)
        self.assertEqual((self.kz(feb, '66').steuer, self.kz(mar, '66').steuer), (D('0.00'), D('0.00')))
        self.assert_7_ok(feb)
        self.assert_7_ok(mar)
        self.assertIn('1 Rechnung', self.abst(mar, '7c').text)                 # mitgeprueft, erwartet 0,00 - 0,00

    def test_gutschrift_mit_splits_kz66_und_7c(self):
        from apps.rechnungen.tests.test_vorsteuer_anteilig_buchung import SPLITS_RESTCENT
        r = self.anteilig(splits=SPLITS_RESTCENT(self), kz='nicht', gutschrift=True, datum=FEB_10)
        a = self.aus()
        self.assertEqual(self.kz(a, '66').steuer, D('-4.49'))
        self.assert_7_ok(a)
        rechnung_bezahlen(r, MAR_05, self.user)
        self.assert_7_ok(self.aus(MAR_VON, MAR_BIS))
        self.assert_kein_fehler(a)

    def test_flag_nach_der_freigabe_aus_7c_und_kz66_unveraendert(self):
        from django.test import override_settings
        r = self.anteilig(datum=FEB_10, skonto=('2.00', '23.80'), skonto_frist=date(2027, 3, 31))
        with override_settings(VORSTEUER_ANTEILIG_AKTIV=False):
            rechnung_bezahlen(r, MAR_05, self.user)
            feb, mar = self.aus(), self.aus(MAR_VON, MAR_BIS)
            self.assertEqual((self.kz(feb, '66').steuer, self.kz(mar, '66').steuer), (D('76.00'), D('-1.52')))
            self.assert_7_ok(feb)
            self.assert_7_ok(mar)
