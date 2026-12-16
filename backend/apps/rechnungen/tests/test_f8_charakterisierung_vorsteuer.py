"""
Charakterisierung der 5b-Buchungsbilder (Stufe 5c-0, VOR der Verhaltensaenderung geschrieben).

Zweck: Phase 5c fuehrt ``vorsteuer_kz='anteilig'`` ein und baut die Buchungspfade um. Fuer 'voll' (und fuer 'nicht'/'' im
ZH/SEV-Objekt mit Steuer) muss die Buchung dabei BYTE-GLEICH bleiben. Diese Datei haelt die EXAKTEN Buchungsbilder des
Ist-Stands fest: Konto, Soll/Haben-Richtung, Betrag, Status, Buchungsdatum, Belegnummer, Steuerschluessel, USt-Satz,
Buchungstext sowie Rechnungs- und OP-Zustand (OP-Betrag) — fuer Freigabe (Phase 1), Bezahlen ohne/mit Skonto 2 %
(Phase 2), Gutschrift, Splits 19 %/7 % (auch mit Restcent im Skonto) und den Freigabe-Storno (nur 'voll', unbezahlt).

Objekt: ZH mit Umsatzsteuer, rein steuerpflichtiger Vertragsbestand (ein Vertrag MIT Option, keine weitere Einheit), Zahlenbasis
1000,00 netto + 19 % = 1190,00 brutto. Gebaut auf ``VorsteuerBasis`` (``test_vorsteuer_kreditor``); die Erwartungswerte sind aus
dem unveraenderten Stand abgelesen, nicht entworfen. Diese Datei ist die Referenz fuer Stufe 5c-2 und darf dort nicht
angepasst werden.
"""
from datetime import date

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import Buchung, KreditorOP
from apps.buchhaltung.tests.miet_basis import D
from apps.rechnungen.models import Rechnung
from apps.rechnungen.services.rechnung_op_service import rechnung_freigeben
from apps.rechnungen.services.rechnung_storno_service import storniere_rechnung_freigabe
from apps.rechnungen.services.rechnung_zahlung_service import rechnung_bezahlen
from apps.rechnungen.tests.test_f8_charakterisierung import R, snapshot
from apps.rechnungen.tests.test_vorsteuer_kreditor import VST, ZDATUM, VorsteuerBasis

ER = 'ER RE-001 / Test GmbH'
GS = 'GS RE-001 / Test GmbH'
ZAHL = 'Zahlung RE-001 / Test GmbH'
GUTSCHRIFT = 'Gutschrift RE-001 / Test GmbH'
FEST = 'festgeschrieben'
P1 = '2027-03-10'          # Freigabe (Phase 1)
P2 = '2027-04-15'          # Zahlung (Phase 2)
ER_BELEG = 'ER-2027-00001'
KR_BELEG = 'KR-2027-00001'
STORNO_GRUND = 'Erfassungsfehler: falscher Kreditor'

SPLITS_19_7 = lambda b: [(b.k50100, '595.00', '19.00', '95.00'), (b.k50200, '107.00', '7.00', '7.00')]
SPLITS_RESTCENT = lambda b: [(b.k50100, '50.00', '19.00', '7.98'), (b.k50200, '50.00', '7.00', '3.27')]


def vst_bein(soll, haben, betrag, satz, text, datum=P1, beleg=ER_BELEG):
    return R(soll, haben, betrag, FEST, datum, beleg, text, steuer_kz=VST, ust_satz=D(satz))


class CharakterBasis(VorsteuerBasis):

    def zustand(self, r):
        """(Status, Kennzeichen, abziehbarer Betrag, Skonto genutzt) und (OP ursprung, offen, Status)."""
        r.refresh_from_db()
        op = self.op(r)
        return ((r.status, r.vorsteuer_kz, r.vorsteuer_betrag, r.skonto_genutzt),
                (op.betrag_ursprung, op.betrag_offen, op.status))

    def bezahlen(self, r):
        rechnung_bezahlen(r, ZDATUM, self.user)

    def stellt_altrechnung_her(self, r):
        """Altzustand vor 5b: Kennzeichen leer (nur 'nicht'-Buchung vorhanden)."""
        Rechnung.objects.filter(pk=r.pk).update(vorsteuer_kz='')
        r.refresh_from_db()


# ===========================================================================================================
# 'voll'
# ===========================================================================================================
class VollBuchungsbildTest(CharakterBasis):

    def test_freigabe(self):
        r = self.freigeben()
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1000.00', FEST, P1, ER_BELEG, ER),
            vst_bein('1576', '70001', '190.00', '19.00', f'{ER} (Vorsteuer 19 %)'),
        ])
        self.assertEqual(self.zustand(r), (('freigegeben', 'voll', D('190.00'), False),
                                           (D('1190.00'), D('1190.00'), 'offen')))
        self.assertEqual(r.op_buchung_id, Buchung.objects.get(soll_konto__kontonummer='15900').id)
        self.assertEqual(len(set(Buchung.objects.values_list('belegnr', flat=True))), 1)

    def test_bezahlen_ohne_skonto(self):
        r = self.freigeben()
        self.bezahlen(r)
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1000.00', FEST, P1, ER_BELEG, ER),
            vst_bein('1576', '70001', '190.00', '19.00', f'{ER} (Vorsteuer 19 %)'),
            R('50100', '15900', '1000.00', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '13600', '1190.00', FEST, P2, KR_BELEG, ZAHL),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', 'voll', D('190.00'), False),
                                           (D('1190.00'), D('0.00'), 'bezahlt')))
        self.assertTrue(r.aufwand_buchung_id)

    def test_bezahlen_mit_skonto_2_prozent(self):
        r = self.freigeben(skonto=('2.00', '23.80'))
        self.bezahlen(r)
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1000.00', FEST, P1, ER_BELEG, ER),
            vst_bein('1576', '70001', '190.00', '19.00', f'{ER} (Vorsteuer 19 %)'),
            R('50100', '15900', '980.00', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '13600', '1166.20', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '15900', '20.00', FEST, P2, KR_BELEG, f'{ZAHL} (Skonto netto 20.00)'),
            vst_bein('70001', '1576', '3.80', '19.00', f'{ZAHL} (Skonto Vorsteuer 3.80)', datum=P2, beleg=KR_BELEG),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', 'voll', D('190.00'), True),
                                           (D('1190.00'), D('0.00'), 'bezahlt')))

    def test_gutschrift_freigabe_und_bezahlen(self):
        r = self.freigeben(gutschrift=True)
        erste = [
            R('70001', '15900', '1000.00', FEST, P1, ER_BELEG, GS),
            vst_bein('70001', '1576', '190.00', '19.00', f'{GS} (Vorsteuer 19 %)'),
        ]
        self.assertEqual(snapshot(), erste)
        self.assertEqual(self.zustand(r), (('freigegeben', 'voll', D('190.00'), False),
                                           (D('-1190.00'), D('-1190.00'), 'offen')))
        self.bezahlen(r)
        self.assertEqual(snapshot(), erste + [
            R('15900', '50100', '1000.00', FEST, P2, KR_BELEG, GUTSCHRIFT),
            R('13600', '70001', '1190.00', FEST, P2, KR_BELEG, GUTSCHRIFT),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', 'voll', D('190.00'), False),
                                           (D('-1190.00'), D('0.00'), 'bezahlt')))

    def test_splits_19_7_freigabe_und_bezahlen(self):
        r = self.freigeben(splits=SPLITS_19_7(self), kz='voll')
        erste = [
            R('15900', '70001', '600.00', FEST, P1, ER_BELEG, ER),
            vst_bein('1576', '70001', '95.00', '19.00', f'{ER} (Vorsteuer 19 %)'),
            vst_bein('1576', '70001', '7.00', '7.00', f'{ER} (Vorsteuer 7 %)'),
        ]
        self.assertEqual(snapshot(), erste)
        self.assertEqual(self.zustand(r), (('freigegeben', 'voll', D('102.00'), False),
                                           (D('702.00'), D('702.00'), 'offen')))
        self.bezahlen(r)
        self.assertEqual(snapshot(), erste + [
            R('50100', '15900', '500.00', FEST, P2, KR_BELEG, f'{ZAHL} (Split 1/2)'),
            R('50200', '15900', '100.00', FEST, P2, KR_BELEG, f'{ZAHL} (Split 2/2)'),
            R('70001', '13600', '702.00', FEST, P2, KR_BELEG, ZAHL),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', 'voll', D('102.00'), False),
                                           (D('702.00'), D('0.00'), 'bezahlt')))

    def test_splits_skonto_restcent(self):
        # 2 x 50,00 brutto (19 % / 7 %), Skonto 1,01: je Position HALF_UP 0,51 + 0,51 = 1,02 -> Restcent -0,01 auf Position 1
        r = self.freigeben(splits=SPLITS_RESTCENT(self), kz='voll', skonto=('1.01', '1.01'))
        erste = [
            R('15900', '70001', '88.75', FEST, P1, ER_BELEG, ER),
            vst_bein('1576', '70001', '7.98', '19.00', f'{ER} (Vorsteuer 19 %)'),
            vst_bein('1576', '70001', '3.27', '7.00', f'{ER} (Vorsteuer 7 %)'),
        ]
        self.assertEqual(snapshot(), erste)
        self.assertEqual(self.zustand(r), (('freigegeben', 'voll', D('11.25'), False),
                                           (D('100.00'), D('100.00'), 'offen')))
        self.bezahlen(r)
        self.assertEqual(snapshot(), erste + [
            R('50100', '15900', '41.60', FEST, P2, KR_BELEG, f'{ZAHL} (Split 1/2)'),
            R('50200', '15900', '46.25', FEST, P2, KR_BELEG, f'{ZAHL} (Split 2/2)'),
            R('70001', '13600', '98.99', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '15900', '0.90', FEST, P2, KR_BELEG, f'{ZAHL} (Skonto netto 0.90)'),
            vst_bein('70001', '1576', '0.08', '19.00', f'{ZAHL} (Skonto Vorsteuer 0.08)', datum=P2, beleg=KR_BELEG),
            vst_bein('70001', '1576', '0.03', '7.00', f'{ZAHL} (Skonto Vorsteuer 0.03)', datum=P2, beleg=KR_BELEG),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', 'voll', D('11.25'), True),
                                           (D('100.00'), D('0.00'), 'bezahlt')))

    def test_freigabe_storno_unbezahlt(self):
        r = self.freigeben()
        storniere_rechnung_freigabe(r, STORNO_GRUND, self.user)
        storno_ba = Buchung.objects.exclude(buchungsart__isnull=True).first().buchungsart_id
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1000.00', 'storniert', P1, ER_BELEG, ER),
            R('1576', '70001', '190.00', 'storniert', P1, ER_BELEG, f'{ER} (Vorsteuer 19 %)',
              steuer_kz=VST, ust_satz=D('19.00')),
            R('70001', '15900', '1000.00', FEST, P1, ER_BELEG, f'Storno: {ER} — {STORNO_GRUND}', ba=storno_ba),
            R('70001', '1576', '190.00', FEST, P1, ER_BELEG, f'Storno: {ER} (Vorsteuer 19 %) — {STORNO_GRUND}',
              steuer_kz=VST, ust_satz=D('19.00'), ba=storno_ba),
        ])
        self.assertEqual(self.zustand(r), (('storniert', 'voll', D('190.00'), False),
                                           (D('1190.00'), D('0.00'), 'storniert')))

    def test_freigabe_storno_splits(self):
        r = self.freigeben(splits=SPLITS_19_7(self), kz='voll')
        storniere_rechnung_freigabe(r, STORNO_GRUND, self.user)
        ba = Buchung.objects.exclude(buchungsart__isnull=True).first().buchungsart_id
        self.assertEqual(snapshot(), [
            R('15900', '70001', '600.00', 'storniert', P1, ER_BELEG, ER),
            R('1576', '70001', '95.00', 'storniert', P1, ER_BELEG, f'{ER} (Vorsteuer 19 %)',
              steuer_kz=VST, ust_satz=D('19.00')),
            R('1576', '70001', '7.00', 'storniert', P1, ER_BELEG, f'{ER} (Vorsteuer 7 %)',
              steuer_kz=VST, ust_satz=D('7.00')),
            R('70001', '15900', '600.00', FEST, P1, ER_BELEG, f'Storno: {ER} — {STORNO_GRUND}', ba=ba),
            R('70001', '1576', '95.00', FEST, P1, ER_BELEG, f'Storno: {ER} (Vorsteuer 19 %) — {STORNO_GRUND}',
              steuer_kz=VST, ust_satz=D('19.00'), ba=ba),
            R('70001', '1576', '7.00', FEST, P1, ER_BELEG, f'Storno: {ER} (Vorsteuer 7 %) — {STORNO_GRUND}',
              steuer_kz=VST, ust_satz=D('7.00'), ba=ba),
        ])
        self.assertEqual(self.zustand(r), (('storniert', 'voll', D('102.00'), False),
                                           (D('702.00'), D('0.00'), 'storniert')))


# ===========================================================================================================
# 'nicht' (ZH/SEV mit Steuer): Buchung wie bisher ohne 1576, Brutto-Aufwand
# ===========================================================================================================
class NichtBuchungsbildTest(CharakterBasis):

    def test_freigabe(self):
        r = self.freigeben(kz='nicht')
        self.assertEqual(snapshot(), [R('15900', '70001', '1190.00', 'entwurf', P1, ER_BELEG, ER)])
        self.assertEqual(self.zustand(r), (('freigegeben', 'nicht', D('0.00'), False),
                                           (D('1190.00'), D('1190.00'), 'offen')))

    def test_bezahlen_ohne_skonto(self):
        r = self.freigeben(kz='nicht')
        self.bezahlen(r)
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1190.00', 'entwurf', P1, ER_BELEG, ER),
            R('50100', '15900', '1190.00', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '13600', '1190.00', FEST, P2, KR_BELEG, ZAHL),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', 'nicht', D('0.00'), False),
                                           (D('1190.00'), D('0.00'), 'bezahlt')))

    def test_bezahlen_mit_skonto_2_prozent(self):
        r = self.freigeben(kz='nicht', skonto=('2.00', '23.80'))
        self.bezahlen(r)
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1190.00', 'entwurf', P1, ER_BELEG, ER),
            R('50100', '15900', '1166.20', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '13600', '1166.20', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '15900', '23.80', FEST, P2, KR_BELEG, f'{ZAHL} (Skonto 23.80)'),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', 'nicht', D('0.00'), True),
                                           (D('1190.00'), D('0.00'), 'bezahlt')))

    def test_gutschrift(self):
        r = self.freigeben(kz='nicht', gutschrift=True)
        erste = [R('70001', '15900', '1190.00', 'entwurf', P1, ER_BELEG, GS)]
        self.assertEqual(snapshot(), erste)
        self.assertEqual(self.zustand(r), (('freigegeben', 'nicht', D('0.00'), False),
                                           (D('-1190.00'), D('-1190.00'), 'offen')))
        self.bezahlen(r)
        self.assertEqual(snapshot(), erste + [
            R('15900', '50100', '1190.00', FEST, P2, KR_BELEG, GUTSCHRIFT),
            R('13600', '70001', '1190.00', FEST, P2, KR_BELEG, GUTSCHRIFT),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', 'nicht', D('0.00'), False),
                                           (D('-1190.00'), D('0.00'), 'bezahlt')))

    def test_splits_19_7(self):
        r = self.freigeben(kz='nicht', splits=SPLITS_19_7(self))
        erste = [R('15900', '70001', '702.00', 'entwurf', P1, ER_BELEG, ER)]
        self.assertEqual(snapshot(), erste)
        self.assertEqual(self.zustand(r), (('freigegeben', 'nicht', D('0.00'), False),
                                           (D('702.00'), D('702.00'), 'offen')))
        self.bezahlen(r)
        self.assertEqual(snapshot(), erste + [
            R('50100', '15900', '595.00', FEST, P2, KR_BELEG, f'{ZAHL} (Split 1/2)'),
            R('50200', '15900', '107.00', FEST, P2, KR_BELEG, f'{ZAHL} (Split 2/2)'),
            R('70001', '13600', '702.00', FEST, P2, KR_BELEG, ZAHL),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', 'nicht', D('0.00'), False),
                                           (D('702.00'), D('0.00'), 'bezahlt')))

    def test_splits_mit_skonto_restcent_buchen_brutto(self):
        r = self.freigeben(kz='nicht', splits=SPLITS_RESTCENT(self), skonto=('1.01', '1.01'))
        self.assertEqual(snapshot(), [R('15900', '70001', '100.00', 'entwurf', P1, ER_BELEG, ER)])
        self.bezahlen(r)
        # Ist-Stand: bei 'nicht' mit Splits wird dieser Skonto nicht gezogen (Zahlung zum vollen Betrag, skonto_genutzt=False)
        self.assertEqual(snapshot()[1:], [
            R('50100', '15900', '50.00', FEST, P2, KR_BELEG, f'{ZAHL} (Split 1/2)'),
            R('50200', '15900', '50.00', FEST, P2, KR_BELEG, f'{ZAHL} (Split 2/2)'),
            R('70001', '13600', '100.00', FEST, P2, KR_BELEG, ZAHL),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', 'nicht', D('0.00'), False),
                                           (D('100.00'), D('0.00'), 'bezahlt')))

    def test_kein_freigabe_storno(self):
        r = self.freigeben(kz='nicht')
        vorher = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            storniere_rechnung_freigabe(r, STORNO_GRUND, self.user)
        self.assertIn('Kein Storno-Service', ctx.exception.message)
        self.assertEqual(snapshot(), vorher)


# ===========================================================================================================
# '' (leeres Kennzeichen) im ZH/SEV-Objekt mit Steuer
# ===========================================================================================================
class LeerBuchungsbildTest(CharakterBasis):

    def test_freigabe_ohne_entscheidung_ist_fehler_ohne_buchung(self):
        r = self.rechnung(kz='')
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, self.k50100, self.user)
        self.assertIn('Vorsteuer', ctx.exception.message)
        self.assertEqual((Buchung.objects.count(), KreditorOP.objects.count()), (0, 0))
        r.refresh_from_db()
        self.assertEqual((r.status, r.op_buchung_id, r.vorsteuer_kz), ('in_buchhaltung', None, ''))

    def test_altrechnung_bezahlen_ohne_skonto(self):
        r = self.freigeben(kz='nicht')
        self.stellt_altrechnung_her(r)
        self.bezahlen(r)
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1190.00', 'entwurf', P1, ER_BELEG, ER),
            R('50100', '15900', '1190.00', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '13600', '1190.00', FEST, P2, KR_BELEG, ZAHL),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', '', D('0.00'), False),
                                           (D('1190.00'), D('0.00'), 'bezahlt')))

    def test_altrechnung_bezahlen_mit_skonto(self):
        r = self.freigeben(kz='nicht', skonto=('2.00', '23.80'))
        self.stellt_altrechnung_her(r)
        self.bezahlen(r)
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1190.00', 'entwurf', P1, ER_BELEG, ER),
            R('50100', '15900', '1166.20', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '13600', '1166.20', FEST, P2, KR_BELEG, ZAHL),
            R('70001', '15900', '23.80', FEST, P2, KR_BELEG, f'{ZAHL} (Skonto 23.80)'),
        ])
        self.assertEqual(self.zustand(r), (('bezahlt', '', D('0.00'), True),
                                           (D('1190.00'), D('0.00'), 'bezahlt')))

    def test_altrechnung_kein_freigabe_storno(self):
        r = self.freigeben(kz='nicht')
        self.stellt_altrechnung_her(r)
        vorher = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            storniere_rechnung_freigabe(r, STORNO_GRUND, self.user)
        self.assertIn('Kein Storno-Service', ctx.exception.message)
        self.assertEqual(snapshot(), vorher)
