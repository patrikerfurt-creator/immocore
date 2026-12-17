"""
Stufe 5c-2: Buchungslogik fuer ``vorsteuer_kz='anteilig'`` (§ 15 Abs. 4 UStG) — Freigabe, Bezahlen, Skonto, Gutschrift, Splits.

Zahlenbasis wie 5b: 1000,00 netto + 19 % = 1190,00 brutto (USt 190,00); Quote 40 % -> abziehbar 76,00, Aufwand 1114,00.
Skonto 2 % = 23,80 (20,00 netto + 3,80 USt): Korrektur ROUND_UP(3,80 x 40 %) = 1,52; Aufwandsminderung 22,28; Zahlung 1166,20;
Aufwand gesamt 1091,72; 1576 netto 76,00 - 1,52 = 74,48 (Probe 1091,72 + 74,48 = 1166,20).

Objekt: ZH mit Umsatzsteuer, ZWEI Einheiten (eine mit steuerpflichtigem, eine mit steuerfreiem Vertrag) = gemischt genutzt;
Feature-Flag ``VORSTEUER_ANTEILIG_AKTIV`` an, aktiver vorlaeufiger Schluessel 2027 mit 40 %. Gebaut auf ``VorsteuerBasis``.
"""
from datetime import date
from django.test import override_settings

from apps.buchhaltung.models import Buchung
from apps.buchhaltung.services.vorsteuer_schluessel_service import stelle_schluessel_fest
from apps.buchhaltung.tests.miet_basis import D
from apps.konten.models import Konto
from apps.rechnungen.models import Rechnung
from apps.rechnungen.services import vorsteuer_service
from apps.rechnungen.services.rechnung_op_service import rechnung_freigeben
from apps.rechnungen.services.rechnung_zahlung_service import (
    bank_abgang_buchen, buche_aufwand_aus_schwebe, rechnung_bezahlen,
)
from apps.rechnungen.tests.test_f8_charakterisierung import R, snapshot
from apps.rechnungen.tests.test_vorsteuer_kreditor import VST, ZDATUM, VorsteuerBasis

ER = 'ER RE-001 / Test GmbH'
GS = 'GS RE-001 / Test GmbH'
ZAHL = 'Zahlung RE-001 / Test GmbH'
GUTSCHRIFT = 'Gutschrift RE-001 / Test GmbH'
FEST = 'festgeschrieben'
P1 = '2027-03-10'
P2 = '2027-04-15'
ER_BELEG = 'ER-2027-00001'
KR_BELEG = 'KR-2027-00001'

SPLITS_19_7 = lambda b: [(b.k50100, '595.00', '19.00', '95.00'), (b.k50200, '107.00', '7.00', '7.00')]
SPLITS_RESTCENT = lambda b: [(b.k50100, '50.00', '19.00', '7.98'), (b.k50200, '50.00', '7.00', '3.27')]


def vst_bein(soll, haben, betrag, satz, text, datum=P1, beleg=ER_BELEG):
    return R(soll, haben, betrag, FEST, datum, beleg, text, steuer_kz=VST, ust_satz=D(satz))


@override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
class AnteiligBasis(VorsteuerBasis):
    """Gemischtes Objekt (Einheit 1 steuerpflichtig, Einheit 2 steuerfrei), Flag an, vorlaeufiger Schluessel 2027 mit 40 %."""

    QUOTE = '40.00'

    def setUp(self):
        super().setUp()
        self.stichtag_vertrag(option=False)               # zweite Einheit steuerfrei -> Objekt gemischt genutzt
        self.schluessel = self.schluessel_feststellen(self.QUOTE)

    def schluessel_feststellen(self, quote, jahr=2027, art='vorlaeufig'):
        return stelle_schluessel_fest(
            self.objekt, jahr, art, 'flaeche_manuell', self.user, quote=quote,
            begruendung='Test: Quote aus der Flaechenaufteilung (Bestand)',
        )

    def anteilig(self, r=None, datum=None, **kw):
        """Rechnung (Gemeinkosten, zunaechst 'nicht') mit 'anteilig' freigeben; liefert die frisch geladene Rechnung."""
        kw.pop('kz', None)
        r = r or self.rechnung(kz='nicht', **kw)
        konto = None if r.splits.exists() else self.k50100
        rechnung_freigeben(r, konto, self.user, buchungsdatum=datum, vorsteuer_kz='anteilig')
        r.refresh_from_db()
        return r

    def bezahlen(self, r, datum=ZDATUM):
        rechnung_bezahlen(r, datum, self.user)
        r.refresh_from_db()

    def zustand(self, r):
        r.refresh_from_db()
        op = self.op(r)
        return ((r.status, r.vorsteuer_kz, r.vorsteuer_betrag, r.vorsteuer_quote, r.skonto_genutzt),
                (op.betrag_ursprung, op.betrag_offen, op.status))

    def konten_null(self):
        """15900 und Kreditor sind nach der Zahlung exakt 0."""
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))

    def invariante(self, r, gezahlt):
        """Konsistenz je Rechnung ueber die ganze Lebensdauer: Σ Aufwand + Σ 1576-Saldo = gezahlter Betrag; 15900/70001 = 0."""
        def netto_soll(*nummern):
            soll = D('0')
            for b in Buchung.objects.filter(eingangsrechnung=r).select_related('soll_konto', 'haben_konto'):
                if b.soll_konto.kontonummer in nummern:
                    soll += b.betrag
                if b.haben_konto.kontonummer in nummern:
                    soll -= b.betrag
            return soll
        aufwand, vst = netto_soll('50100', '50200'), netto_soll('1576')
        self.assertEqual(netto_soll('15900'), D('0'), '15900 nicht ausgeglichen')
        self.assertEqual(netto_soll('70001'), D('0'), 'Kreditor nicht ausgeglichen')
        self.assertEqual(-netto_soll('13600'), D(gezahlt), 'Zahlbetrag')
        self.assertEqual(aufwand + vst, D(gezahlt), f'Aufwand {aufwand} + 1576 {vst} != gezahlt {gezahlt}')
        return aufwand, vst


# ===========================================================================================================
# Phase 1: Freigabe
# ===========================================================================================================
class FreigabeAnteiligTest(AnteiligBasis):

    def test_freigabe_buchungsbild_snapshot_und_op(self):
        r = self.anteilig()
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1114.00', FEST, P1, ER_BELEG, ER),
            vst_bein('1576', '70001', '76.00', '19.00', f'{ER} (Vorsteuer 19 %)'),
        ])
        # Kreditor-OP ueber Brutto, Snapshot-Felder, Belegnummer, steuer_kz nur am 1576-Bein
        self.assertEqual(self.zustand(r), (('freigegeben', 'anteilig', D('76.00'), D('40.00'), False),
                                           (D('1190.00'), D('1190.00'), 'offen')))
        self.assertEqual(r.vorsteuer_schluessel_id, self.schluessel.id)
        self.assertEqual(r.op_buchung_id, Buchung.objects.get(soll_konto__kontonummer='15900').id)
        self.assertEqual(len(set(Buchung.objects.values_list('belegnr', flat=True))), 1)
        self.assertEqual(Buchung.objects.filter(eingangsrechnung=r).count(), 2)
        self.assertEqual(list(Buchung.objects.exclude(steuer_kz='').values_list('soll_konto__kontonummer', flat=True)), ['1576'])
        self.assertEqual((self.saldo('70001'), self.saldo('15900'), self.saldo('1576')),
                         (D('1190.00'), D('-1114.00'), D('-76.00')))

    def test_gutschrift_beine_vertauscht_und_rounddown(self):
        """Gutschrift rundet SYMMETRISCH wie die Rechnung (Stufe 5c-6a, ROUND_DOWN auf den Absolutbetrag):
        USt 19,02 x 40 % = 7,608 -> Rechnung 7,60 und Gutschrift 7,60 (vorher Gutschrift 7,61)."""
        r = self.anteilig(netto='100.10', ust='19.02', gutschrift=True)
        text = 'GS RE-001 / Test GmbH'
        self.assertEqual(snapshot(), [
            R('70001', '15900', '111.52', FEST, P1, ER_BELEG, text),
            vst_bein('70001', '1576', '7.60', '19.00', f'{text} (Vorsteuer 19 %)'),
        ])
        self.assertEqual((r.vorsteuer_betrag, r.vorsteuer_quote), (D('7.60'), D('40.00')))
        op = self.op(r)
        self.assertEqual((op.betrag_ursprung, op.betrag_offen), (D('-119.12'), D('-119.12')))
        self.assertEqual(self.saldo('1576'), D('7.60'))         # Haben 1576 mindert die abziehbare Vorsteuer

    def test_normale_rechnung_gleiche_zahlen_roundown(self):
        r = self.anteilig(netto='100.10', ust='19.02')
        self.assertEqual(r.vorsteuer_betrag, D('7.60'))
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()], [('15900', '70001', '111.52'), ('1576', '70001', '7.60')])

    def test_splits_19_7_mit_restcents_summe_je_position_abgerundet(self):
        """Je Split ROUND_DOWN: 7,98 x 40 % = 3,192 -> 3,19; 3,27 x 40 % = 1,308 -> 1,30; Summe 4,49 (nicht 4,50 vom Gesamtbetrag)."""
        r = self.anteilig(splits=SPLITS_RESTCENT(self), kz='nicht')
        self.assertEqual([(z[0], z[1], z[2], z[6], z[7]) for z in snapshot()], [
            ('15900', '70001', '95.51', '', None),
            ('1576', '70001', '3.19', VST, D('19.00')),
            ('1576', '70001', '1.30', VST, D('7.00')),
        ])
        self.assertEqual((r.vorsteuer_betrag, r.vorsteuer_quote), (D('4.49'), D('40.00')))
        self.assertEqual([s.vorsteuer_abziehbar for s in r.splits.order_by('position')], [D('3.19'), D('1.30')])
        self.assertEqual(sum(s.vorsteuer_abziehbar for s in r.splits.all()), r.vorsteuer_betrag)
        self.assertEqual(self.op(r).betrag_ursprung, D('100.00'))
        # Zahlung: Aufwand je Split = brutto_i - vst_i
        self.bezahlen(r)
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[3:]], [
            ('50100', '15900', '46.81'), ('50200', '15900', '48.70'), ('70001', '13600', '100.00'),
        ])
        self.konten_null()
        self.invariante(r, '100.00')

    def test_splits_gleicher_satz_wird_je_satz_zusammengefasst(self):
        """38,00 + 7,60 = 45,60 auf ein 19-%-Bein; 15900 = 714,00 - 45,60 = 668,40."""
        splits = [(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '119.00', '19.00', '19.00')]
        self.anteilig(splits=splits, kz='nicht')
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()], [('15900', '70001', '668.40'), ('1576', '70001', '45.60')])

    def test_quote_null_kein_1576_bein_aufwand_gleich_brutto(self):
        self.schluessel_feststellen('0.00')
        # ohne Konto 1576 im Wirtschaftsjahr: Quote 0 braucht kein 1576
        Konto.objects.filter(pk=self.k1576.pk).delete()
        r = self.anteilig()
        self.assertEqual([(z[0], z[1], z[2], z[6]) for z in snapshot()], [('15900', '70001', '1190.00', '')])
        self.assertEqual(self.zustand(r), (('freigegeben', 'anteilig', D('0.00'), D('0.00'), False),
                                           (D('1190.00'), D('1190.00'), 'offen')))
        self.assertEqual(Buchung.objects.filter(eingangsrechnung=r, status=FEST).count(), 1)
        self.bezahlen(r)
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[1:]], [('50100', '15900', '1190.00'), ('70001', '13600', '1190.00')])
        self.konten_null()
        self.invariante(r, '1190.00')

    def test_quote_100_wie_voll(self):
        self.schluessel_feststellen('100.00')
        r = self.anteilig()
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()], [('15900', '70001', '1000.00'), ('1576', '70001', '190.00')])
        self.assertEqual(r.vorsteuer_betrag, D('190.00'))

    def test_buchungsjahr_der_freigabe_waehlt_den_schluessel(self):
        """Massgeblich ist das Jahr des Freigabe-Buchungsdatums (2027), nicht das Rechnungsdatum (2026)."""
        self.schluessel_feststellen('10.00', jahr=2026)
        r = self.rechnung(kz='nicht', datum=date(2026, 12, 20))
        r = self.anteilig(r, datum=date(2027, 1, 5))
        self.assertEqual((r.vorsteuer_quote, r.vorsteuer_schluessel_id), (D('40.00'), self.schluessel.id))
        self.assertEqual(Buchung.objects.get(soll_konto__kontonummer='1576').betrag, D('76.00'))


# ===========================================================================================================
# Phase 2: Bezahlen, Skonto, Gutschrift, E-Banking
# ===========================================================================================================
class BezahlenAnteiligTest(AnteiligBasis):

    def test_bezahlen_ohne_skonto_aufwand_1114_konten_null(self):
        r = self.anteilig()
        self.bezahlen(r)
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1114.00', FEST, P1, ER_BELEG, ER),
            vst_bein('1576', '70001', '76.00', '19.00', f'{ER} (Vorsteuer 19 %)'),
            R('50100', '15900', '1114.00', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '13600', '1190.00', FEST, P2, KR_BELEG, ZAHL),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', 'anteilig', D('76.00'), D('40.00'), False),
                                           (D('1190.00'), D('0.00'), 'bezahlt')))
        self.konten_null()
        self.assertEqual((self.saldo('50100'), self.saldo('1576')), (D('-1114.00'), D('-76.00')))
        self.assertEqual(self.invariante(r, '1190.00'), (D('1114.00'), D('76.00')))     # Rechenprobe
        self.assertEqual(Buchung.objects.filter(eingangsrechnung=r).count(), 4)
        self.assertTrue(r.aufwand_buchung_id)

    def test_phase3_bankabgang(self):
        r = self.anteilig()
        self.bezahlen(r)
        bank = bank_abgang_buchen(r, Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='18000'), ZDATUM, self.user)
        self.assertEqual((bank.soll_konto.kontonummer, bank.haben_konto.kontonummer, bank.betrag),
                         ('13600', '18000', D('1190.00')))
        self.assertEqual(self.saldo('13600'), D('0'))

    def test_e_banking_op_ausgleich_bucht_aufwand_brutto_minus_vorsteuer(self):
        from apps.buchhaltung.services.ebanking_buchungs_service import verbuche
        r = self.anteilig()
        k70001 = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='70001')
        verbuche(self.umsatz('-1190.00'), self.user, gegenkonto=k70001)
        r.refresh_from_db()
        self.assertEqual(r.status, 'bezahlt')
        aufw = r.aufwand_buchung
        self.assertEqual((aufw.soll_konto.kontonummer, aufw.haben_konto.kontonummer, aufw.betrag, aufw.status,
                          aufw.eingangsrechnung_id), ('50100', '15900', D('1114.00'), FEST, r.id))
        self.konten_null()
        self.assertEqual(self.saldo('1576'), D('-76.00'))
        self.assertIsNone(buche_aufwand_aus_schwebe(r, ZDATUM, self.user))      # idempotent

    def test_e_banking_op_ausgleich_splits_je_split(self):
        from apps.buchhaltung.services.ebanking_buchungs_service import verbuche
        r = self.anteilig(splits=SPLITS_RESTCENT(self), kz='nicht')
        verbuche(self.umsatz('-100.00'), self.user,
                 gegenkonto=Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='70001'))
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[3:]],
                         [('70001', '18000', '100.00'), ('50100', '15900', '46.81'), ('50200', '15900', '48.70')])
        self.konten_null()
        self.assertEqual(self.saldo('1576'), D('-4.49'))

    def test_skonto_2_prozent_korrektur_152_aufwand_109172(self):
        r = self.anteilig(skonto=('2.00', '23.80'))
        self.bezahlen(r)
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1114.00', FEST, P1, ER_BELEG, ER),
            vst_bein('1576', '70001', '76.00', '19.00', f'{ER} (Vorsteuer 19 %)'),
            R('50100', '15900', '1091.72', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '13600', '1166.20', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '15900', '22.28', FEST, P2, KR_BELEG, f'{ZAHL} (Skonto Aufwand 22.28)'),
            vst_bein('70001', '1576', '1.52', '19.00', f'{ZAHL} (Skonto Vorsteuer 1.52)', datum=P2, beleg=KR_BELEG),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', 'anteilig', D('76.00'), D('40.00'), True),
                                           (D('1190.00'), D('0.00'), 'bezahlt')))
        self.konten_null()
        self.assertEqual((self.saldo('50100'), self.saldo('1576')), (D('-1091.72'), D('-74.48')))
        self.assertEqual(self.invariante(r, '1166.20'), (D('1091.72'), D('74.48')))       # 1091,72 + 74,48 = 1166,20
        bank = bank_abgang_buchen(r, Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='18000'), ZDATUM, self.user)
        self.assertEqual(bank.betrag, D('1166.20'))

    def test_skonto_quote_100_entspricht_voll(self):
        self.schluessel_feststellen('100.00')
        r = self.anteilig(skonto=('2.00', '23.80'))
        self.bezahlen(r)
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[2:]], [
            ('50100', '15900', '980.00'), ('70001', '13600', '1166.20'), ('70001', '15900', '20.00'), ('70001', '1576', '3.80'),
        ])
        self.konten_null()
        self.invariante(r, '1166.20')

    def test_skonto_quote_null_nur_aufwandsminderung(self):
        self.schluessel_feststellen('0.00')
        r = self.anteilig(skonto=('2.00', '23.80'))
        self.bezahlen(r)
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()], [
            ('15900', '70001', '1190.00'), ('50100', '15900', '1166.20'), ('70001', '13600', '1166.20'),
            ('70001', '15900', '23.80'),
        ])
        self.assertEqual(self.invariante(r, '1166.20'), (D('1166.20'), D('0.00')))

    def test_skonto_randfall_ein_cent_keine_korrektur(self):
        """Skonto 0,01: USt-Anteil HALF_UP 0,00 -> keine 1576-Korrektur, nur Aufwandsminderung 0,01."""
        r = self.anteilig(skonto=('0.00', '0.01'))
        self.bezahlen(r)
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[2:]], [
            ('50100', '15900', '1113.99'), ('70001', '13600', '1189.99'), ('70001', '15900', '0.01'),
        ])
        self.invariante(r, '1189.99')

    def test_skonto_randfall_roundup_der_korrektur(self):
        """Skonto 0,12: USt-Anteil 0,02; Korrektur ROUND_UP(0,02 x 40 %) = 0,01 (nicht 0,00); Aufwandsminderung 0,11."""
        r = self.anteilig(skonto=('0.01', '0.12'))
        self.bezahlen(r)
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[2:]], [
            ('50100', '15900', '1113.89'), ('70001', '13600', '1189.88'), ('70001', '15900', '0.11'), ('70001', '1576', '0.01'),
        ])
        self.assertEqual(self.invariante(r, '1189.88'), (D('1113.89'), D('75.99')))

    def test_skonto_splits_19_7_restcent_je_position(self):
        """Skonto 1,01 auf 2 x 50,00: Anteile 0,50/0,51 (Restcent -0,01 auf Position 1), USt-Anteil 0,08/0,03,
        Korrektur ROUND_UP(0,08 x 40 %) = 0,04 und ROUND_UP(0,03 x 40 %) = 0,02; Aufwandsminderung 0,46 + 0,49 = 0,95."""
        r = self.anteilig(splits=SPLITS_RESTCENT(self), kz='nicht', skonto=('1.01', '1.01'))
        self.bezahlen(r)
        self.assertEqual([(z[0], z[1], z[2], z[7]) for z in snapshot()[3:]], [
            ('50100', '15900', '46.35', None), ('50200', '15900', '48.21', None), ('70001', '13600', '98.99', None),
            ('70001', '15900', '0.95', None), ('70001', '1576', '0.04', D('19.00')), ('70001', '1576', '0.02', D('7.00')),
        ])
        self.assertEqual(self.invariante(r, '98.99'), (D('94.56'), D('4.43')))             # 4,49 - 0,06
        self.konten_null()

    def test_gutschrift_bezahlen_beine_vertauscht(self):
        r = self.anteilig(netto='100.10', ust='19.02', gutschrift=True)
        self.bezahlen(r)
        self.assertEqual([(z[0], z[1], z[2], z[5]) for z in snapshot()[2:]], [
            ('15900', '50100', '111.52', KR_BELEG), ('13600', '70001', '119.12', KR_BELEG),
        ])
        self.konten_null()
        self.assertEqual(self.zustand(r)[0][:3], ('bezahlt', 'anteilig', D('7.60')))
        # Aufwand sinkt um 111,52, Vorsteuer um 7,60 -> Erstattung 119,12 (negativ in der Invariante)
        self.invariante(r, '-119.12')

    def test_skonto_cap_und_grenzen_im_service(self):
        """Die Korrektur ist hoechstens die abziehbare Vorsteuer der Position; negative Aufwaende werden abgewiesen."""
        from django.core.exceptions import ValidationError
        pos = [vorsteuer_service.Position(0, None, D('119.00'), D('19.00'), D('19.00'), False, D('0.00'))]
        anteil = vorsteuer_service.SkontoAnteil(0, D('19.00'), D('10.00'), D('1.61'))
        k, = vorsteuer_service.skonto_vorsteuer_anteilig(pos, [anteil], D('50.00'))
        self.assertEqual((k.vst, k.aufwand), (D('0.00'), D('10.00')))                # gedeckelt auf vst = 0
        pos = [vorsteuer_service.Position(0, None, D('119.00'), D('19.00'), D('19.00'), False, D('7.60'))]
        k, = vorsteuer_service.skonto_vorsteuer_anteilig(pos, [anteil], D('40.00'))
        self.assertEqual((k.vst, k.aufwand), (D('0.65'), D('9.35')))                 # ROUND_UP(0,644)
        kaputt = vorsteuer_service.Position(0, None, D('10.00'), D('10.00'), D('19.00'), False, D('10.00'))
        with self.assertRaises(ValidationError):
            # Aufwand der Position waere brutto 10 - vst 10 - (skonto 10 - korrektur 0) = -10
            vorsteuer_service.skonto_vorsteuer_anteilig(
                [kaputt], [vorsteuer_service.SkontoAnteil(0, D('19.00'), D('10.00'), D('0.00'))], D('100.00'))

    def test_berechnung_der_vorsteuer_rundung(self):
        f = vorsteuer_service.berechne_abziehbare_vorsteuer
        self.assertEqual(f(D('190.00'), D('40.00')), D('76.00'))
        self.assertEqual(f(D('19.02'), D('40.00')), D('7.60'))
        self.assertEqual(f(D('19.02'), D('40.00'), aufrunden=True), D('7.61'))         # nur Skonto-Korrektur rundet auf
        self.assertEqual(f(D('0.01'), D('99.99')), D('0.00'))
        self.assertEqual(f(D('0.01'), D('99.99'), aufrunden=True), D('0.01'))
        self.assertEqual(f(D('190.00'), D('100.00'), aufrunden=True), D('190.00'))     # nie mehr als die USt
        self.assertEqual(f(D('190.00'), D('0.00'), aufrunden=True), D('0.00'))

    def test_bezahlen_api_mit_skonto(self):
        r = self.anteilig(skonto=('2.00', '23.80'))
        resp = self.api.post(f'/api/v1/rechnungen/{r.id}/bezahlen/', {'buchungsdatum': '2027-04-15'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Buchung.objects.filter(steuer_kz=VST, buchungsdatum=ZDATUM).get().betrag, D('1.52'))
        self.konten_null()


# ===========================================================================================================
# Konsistenz-Invariante ueber die gesamte Lebensdauer in mehreren Szenarien
# ===========================================================================================================
class InvarianteAnteiligTest(AnteiligBasis):
    """Je Rechnung: Σ Aufwand + Σ 1576-Saldo = gezahlter Betrag; 15900 und Kreditor = 0 (auch mit Skonto/Splits/Gutschrift)."""

    def test_szenarien(self):
        faelle = [
            ('40.00', {}),
            ('40.00', {'skonto': ('2.00', '23.80')}),
            ('33.33', {'skonto': ('3.00', '35.70')}),
            ('66.67', {}),
            ('0.01', {'skonto': ('2.00', '23.80')}),
            ('99.99', {'skonto': ('2.00', '23.80')}),
            ('100.00', {'skonto': ('2.00', '23.80')}),
            ('0.00', {'skonto': ('2.00', '23.80')}),
            ('25.50', {'netto': '333.33', 'ust': '63.33', 'skonto': ('1.50', '5.95')}),
            ('40.00', {'gutschrift': True}),
            ('33.33', {'netto': '100.10', 'ust': '19.02', 'gutschrift': True}),
        ]
        for quote, kw in faelle:
            with self.subTest(quote=quote, **{k: str(v) for k, v in kw.items()}):
                self.schluessel_feststellen(quote)
                r = self.anteilig(**kw)
                self.bezahlen(r)
                gezahlt = -r.betrag_brutto if kw.get('gutschrift') else r.betrag_brutto - D(kw['skonto'][1] if 'skonto' in kw else '0')
                aufwand, vst = self.invariante(r, gezahlt)
                self.assertEqual(r.vorsteuer_quote, D(quote))
                if kw.get('gutschrift'):
                    self.assertEqual(vst, -r.vorsteuer_betrag)
                else:
                    self.assertTrue(D('0') <= vst <= r.vorsteuer_betrag, (vst, r.vorsteuer_betrag))
                    self.assertGreaterEqual(aufwand, D('0'))
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))

    def test_splits_mit_skonto_alle_quoten(self):
        for quote in ('0.00', '12.34', '40.00', '77.77', '100.00'):
            with self.subTest(quote=quote):
                self.schluessel_feststellen(quote)
                r = self.anteilig(splits=SPLITS_19_7(self), kz='nicht', skonto=('2.00', '14.04'))
                self.bezahlen(r)
                aufwand, vst = self.invariante(r, D('702.00') - D('14.04'))
                self.assertTrue(D('0') <= vst <= r.vorsteuer_betrag)
                self.assertEqual(sum(s.vorsteuer_abziehbar for s in r.splits.all()), r.vorsteuer_betrag)


# ===========================================================================================================
# Nachbesserung 5c-2 (Review): Skonto-Deckelung, Gutschrift mit Splits, Flag nach der Freigabe aus
# ===========================================================================================================
class SkontoDeckelungTest(AnteiligBasis):
    """USt 0,01, Quote 50 %: abziehbar ROUND_DOWN(0,005) = 0,00; der Skonto-Anteil hat aber USt 0,01 -> Korrektur gedeckelt auf 0."""

    def _rechnung(self):
        self.schluessel_feststellen('50.00')
        return self.anteilig(netto='1.00', ust='0.01', satz='1.00', skonto=('50.00', '0.51'))

    def test_freigabe_ohne_1576_bein_zahlung_ohne_korrektur(self):
        r = self._rechnung()
        self.assertEqual((r.vorsteuer_betrag, r.vorsteuer_quote), (D('0.00'), D('50.00')))
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()], [('15900', '70001', '1.01')])
        self.bezahlen(r)
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[1:]], [
            ('50100', '15900', '0.50'), ('70001', '13600', '0.50'), ('70001', '15900', '0.51'),
        ])
        self.assertEqual(self.zustand(r)[0][:3], ('bezahlt', 'anteilig', D('0.00')))
        self.assertEqual(self.invariante(r, '0.50'), (D('0.50'), D('0.00')))
        self.konten_null()
        self.assertFalse(Buchung.objects.filter(soll_konto__kontonummer='70001', haben_konto__kontonummer='1576').exists())

    def test_service_korrektur_null_obwohl_skonto_ust_positiv(self):
        pos = [vorsteuer_service.Position(0, None, D('1.01'), D('0.01'), D('1.00'), False, D('0.00'))]
        anteil = vorsteuer_service.SkontoAnteil(0, D('1.00'), D('0.51'), D('0.01'))
        k, = vorsteuer_service.skonto_vorsteuer_anteilig(pos, [anteil], D('50.00'))
        self.assertEqual((k.vst, k.aufwand), (D('0.00'), D('0.51')))


class GutschriftSymmetrischRundenTest(AnteiligBasis):
    """Stufe 5c-6a: Gutschrift und Rechnung gleicher Hoehe runden identisch (ROUND_DOWN auf den Absolutbetrag)."""

    def test_beispiel_1_19_quote_45_abgerundet(self):
        """Gutschrift 1,19 (USt 0,19) bei 45 %: 0,19 x 0,45 = 0,0855 -> 0,08 (vorher 0,09 aufgerundet)."""
        self.schluessel_feststellen('45.00')
        r = self.anteilig(netto='1.00', ust='0.19', gutschrift=True)
        self.assertEqual(r.vorsteuer_betrag, D('0.08'))
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()], [('70001', '15900', '1.11'), ('70001', '1576', '0.08')])

    def test_1576_von_rechnung_und_gutschrift_gleicher_hoehe_saldiert_exakt_null(self):
        faelle = [('45.00', {'netto': '1.00', 'ust': '0.19'}), ('40.00', {'netto': '100.10', 'ust': '19.02'}),
                  ('33.33', {'netto': '100.00', 'ust': '19.00'}), ('12.34', {'netto': '333.33', 'ust': '63.33'}),
                  ('77.77', {'netto': '0.05', 'ust': '0.01'})]
        for quote, kw in faelle:
            with self.subTest(quote=quote, **kw):
                self.schluessel_feststellen(quote)
                n = Buchung.objects.count()
                re = self.anteilig(**kw)
                gs = self.anteilig(gutschrift=True, **kw)
                self.assertEqual(re.vorsteuer_betrag, gs.vorsteuer_betrag)
                self.assertEqual(Buchung.objects.count(), n + (4 if re.vorsteuer_betrag else 2))
                saldo = D('0')
                for b in Buchung.objects.filter(eingangsrechnung__in=[re, gs]).select_related('soll_konto', 'haben_konto'):
                    saldo += (b.betrag if b.soll_konto.kontonummer == '1576' else D('0'))
                    saldo -= (b.betrag if b.haben_konto.kontonummer == '1576' else D('0'))
                self.assertEqual(saldo, D('0.00'))

    def test_splits_rechnung_und_gutschrift_je_position_gleich(self):
        re = self.anteilig(splits=SPLITS_RESTCENT(self), kz='nicht')
        gs = self.anteilig(splits=SPLITS_RESTCENT(self), kz='nicht', gutschrift=True)
        self.assertEqual([s.vorsteuer_abziehbar for s in re.splits.order_by('position')],
                         [s.vorsteuer_abziehbar for s in gs.splits.order_by('position')])
        self.assertEqual(re.vorsteuer_betrag, gs.vorsteuer_betrag)

    def test_invariante_je_gutschrift_aufwand_plus_1576_gleich_brutto(self):
        """Aufwand + 1576 + Kreditor-Saldo = Brutto: nach der Zahlung -brutto, 15900/Kreditor 0 (inkl. Rundungsfaelle)."""
        for quote, kw in (('45.00', {'netto': '1.00', 'ust': '0.19'}), ('40.00', {'netto': '100.10', 'ust': '19.02'})):
            with self.subTest(quote=quote, **kw):
                self.schluessel_feststellen(quote)
                r = self.anteilig(gutschrift=True, **kw)
                self.bezahlen(r)
                aufwand, vst = self.invariante(r, -r.betrag_brutto)
                self.assertEqual(vst, -r.vorsteuer_betrag)

    def test_skonto_korrektur_bleibt_roundup(self):
        """Die Skonto-Korrektur rundet weiterhin AUF (nur die Gutschrift wurde auf ROUND_DOWN umgestellt)."""
        pos = [vorsteuer_service.Position(0, None, D('119.00'), D('19.00'), D('19.00'), False, D('7.60'))]
        anteil = vorsteuer_service.SkontoAnteil(0, D('19.00'), D('10.00'), D('1.61'))
        k, = vorsteuer_service.skonto_vorsteuer_anteilig(pos, [anteil], D('40.00'))
        self.assertEqual(k.vst, D('0.65'))                                           # 1,61 x 40 % = 0,644 -> 0,65


class GutschriftMitSplitsAnteiligTest(AnteiligBasis):
    """Gutschrift 50,00 + 50,00 (19 %/7 %), Quote 40 %: je Split ROUND_DOWN wie die Rechnung (Stufe 5c-6a): 3,192 -> 3,19 und
    1,308 -> 1,30, Summe 4,49 (vorher ROUND_UP 3,20/1,31/4,51)."""

    def test_phase_1_und_2(self):
        r = self.anteilig(splits=SPLITS_RESTCENT(self), kz='nicht', gutschrift=True)
        self.assertEqual([(z[0], z[1], z[2], z[6], z[7]) for z in snapshot()], [
            ('70001', '15900', '95.51', '', None),
            ('70001', '1576', '3.19', VST, D('19.00')),
            ('70001', '1576', '1.30', VST, D('7.00')),
        ])
        self.assertEqual((r.vorsteuer_betrag, r.vorsteuer_quote), (D('4.49'), D('40.00')))
        self.assertEqual([s.vorsteuer_abziehbar for s in r.splits.order_by('position')], [D('3.19'), D('1.30')])
        self.assertEqual(sum(s.vorsteuer_abziehbar for s in r.splits.all()), r.vorsteuer_betrag)
        self.assertEqual(self.op(r).betrag_ursprung, D('-100.00'))
        self.bezahlen(r)
        self.assertEqual(sorted((z[0], z[1], z[2]) for z in snapshot()[3:]), sorted([
            ('15900', '50100', '46.81'), ('15900', '50200', '48.70'), ('13600', '70001', '100.00'),
        ]))
        self.konten_null()
        self.invariante(r, '-100.00')
        self.assertEqual(self.saldo('1576'), D('4.49'))

    def test_gutschrift_splits_mit_zahlung_kein_negativer_aufwand(self):
        r = self.anteilig(splits=SPLITS_19_7(self), kz='nicht', gutschrift=True)
        self.bezahlen(r)
        self.assertEqual(r.vorsteuer_betrag, D('40.80'))                           # 38,00 + 2,80
        self.konten_null()
        self.invariante(r, '-702.00')


class FlagNachFreigabeAusTest(AnteiligBasis):
    """Wird 'Vorsteuer anteilig' nach der Freigabe abgeschaltet, laufen bestehende Rechnungen (Snapshot) unveraendert weiter."""

    def test_zahlung_mit_skonto_laeuft_weiter_neue_freigabe_nicht(self):
        r = self.anteilig(skonto=('2.00', '23.80'))
        r2 = self.rechnung(kz='nicht')
        with override_settings(VORSTEUER_ANTEILIG_AKTIV=False):
            self.bezahlen(r)
            self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[2:]], [
                ('50100', '15900', '1091.72'), ('70001', '13600', '1166.20'), ('70001', '15900', '22.28'), ('70001', '1576', '1.52'),
            ])
            self.invariante(r, '1166.20')
            from django.core.exceptions import ValidationError
            with self.assertRaises(ValidationError) as ctx:
                rechnung_freigeben(r2, self.k50100, self.user, vorsteuer_kz='anteilig')
            self.assertIn('noch nicht freigeschaltet', ' '.join(ctx.exception.messages))

    def test_e_banking_und_storno_laufen_weiter(self):
        from apps.buchhaltung.services.ebanking_buchungs_service import verbuche
        from apps.rechnungen.services.rechnung_storno_service import storniere_rechnung_freigabe
        r_storno = self.anteilig()
        with override_settings(VORSTEUER_ANTEILIG_AKTIV=False):
            gegen = storniere_rechnung_freigabe(r_storno, 'Erfassungsfehler: falscher Kreditor', self.user)
            self.assertEqual([g.betrag for g in gegen], [D('1114.00'), D('76.00')])
        r = self.anteilig()
        with override_settings(VORSTEUER_ANTEILIG_AKTIV=False):
            verbuche(self.umsatz('-1190.00'), self.user,
                     gegenkonto=Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='70001'))
        r.refresh_from_db()
        self.assertEqual((r.status, r.aufwand_buchung.betrag), ('bezahlt', D('1114.00')))
        self.konten_null()
        self.assertEqual(self.saldo('1576'), D('-76.00'))
