"""Stufe GA-2: Auszahlung von Guthaben aus der BK-Abrechnung (Design T2, T3 mit Gutschrift, T7). Basis wie die BK-Verbuchung (Szenario G3: V1 steuerpflichtig, Gutschrift
150 + 28,50 = 178,50; V2 steuerfrei, Gutschrift 70; 'heute' = 15.01.2028, WJ 2028).

Keine USt-Buchung bei der Auszahlung (N42): die USt der BK-Gutschrift ist beim Verbuchen zu D gemindert (Kz 81 bleibt BMG -150 / USt -28,50), J2 bleibt leer.
"""
from datetime import date

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import Buchung, MietBKAbrechnung, MietZahlung
from apps.buchhaltung.services import bk_abstimmung_service as abstimmung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services import miet_guthaben_auszahlung_service as gas
from apps.buchhaltung.services import ust_voranmeldung_service as uv
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung, miet_guthaben_uebersicht, storniere_miet_zahlung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D1, D2, KorrekturBasis
from apps.buchhaltung.tests.bk_verbuchen_basis import V2_ALT_GS
from apps.buchhaltung.tests.miet_guthaben_auszahlung_hilfen import IBAN, AuszahlungsMixin

JAN = (date(2028, 1, 1), date(2028, 1, 31))
FEB_20 = date(2028, 2, 20)


class BKGutschriftBasis(AuszahlungsMixin, KorrekturBasis):
    bankkonto = None

    def setUp(self):
        super().setUp()
        self.aktiviere_auszahlung()
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuche(abr, D1)
        self.abr = MietBKAbrechnung.objects.get(pk=abr.pk)
        (self.gs1,) = self.gutschriften(self.v1)                    # 178,50 steuerpflichtig
        (self.gs2,) = self.gutschriften(self.v2)                    # 70,00 steuerfrei
        for v in (self.v1, self.v2):
            self.setze_iban(v)

    def args(self, **kw):
        return dict(bank_sachkonto=self.bank(), ohne_kontoumsatz_grund='Ueberweisung laut Kontoauszug quittiert', **kw)

    def voranmeldung(self):
        return uv.werte_aus([self.objekt], *JAN)

    def summe_1776(self):
        return self.konten_summen(self.v1).get('1776', D('0.00'))


class BKGutschriftSteuerpflichtigTest(BKGutschriftBasis):
    """T2: Auszahlung der steuerpflichtigen BK-Gutschrift 178,50 - nur Soll Personenkonto / Haben Bank, keine USt-Buchung."""

    def test_gutschrift_ist_guthaben_178_50(self):
        self.assertEqual((self.gs1.betrag, self.gs1.guthaben, self.gs1.quelle, self.gs1.betrag_ausgezahlt), (D('178.50'), D('178.50'), 'bk_erstattung', D('0.00')))

    def test_buchung_nur_soll_pk_haben_bank_keine_1776_buchung(self):
        summe_1776 = self.summe_1776()
        n = Buchung.objects.count()
        ku = self.ausgang('178.50', D1)
        a = self.auszahlen(self.v1, kontoumsatz=ku)
        self.assertEqual(self.zeilen_der_auszahlung(a), [('PK', '18000', D('178.50'), '', '019', D1)])
        self.assertEqual(Buchung.objects.count(), n + 1)
        self.assertEqual(self.summe_1776(), summe_1776)
        self.gs1.refresh_from_db()
        self.assertEqual((self.gs1.betrag_ausgezahlt, self.gs1.guthaben, self.gs1.betrag_zugeordnet), (D('178.50'), D('0.00'), D('0.00')))
        self.assertEqual([(t.zahlung_id, t.betrag) for t in a.teile.all()], [(self.gs1.pk, D('178.50'))])

    def test_ohne_ust_schalter_moeglich_und_ust_noetig_ist_falsch(self):
        vor = self.vorschau(self.v1, '178.50', D1, **self.args())
        self.assertEqual((self.codes(vor), vor['ust_noetig'], vor['ausfuehrbar']), ([], False, True))

    def test_voranmeldung_kennzahlen_und_abstimmungen_unveraendert_j2_leer(self):
        vorher = self.voranmeldung()
        abstimmung_vorher = abstimmung.bk_abstimmung(self.abr)
        self.assertEqual(miet_guthaben_uebersicht(self.objekt, D1), [])
        self.auszahlen(self.v1, '178.50', D1, **self.args())
        self.assertEqual(self.voranmeldung(), vorher)
        self.assertEqual(abstimmung.bk_abstimmung(self.abr), abstimmung_vorher)
        nachher = self.voranmeldung()
        for kennung in ('4b', '4d'):
            (e,) = [x for x in nachher.abstimmungen if x.kennung == kennung]
            self.assertEqual((e.status, e.betrag), ('ok', D('0.00')), kennung)
        (kz81,) = [z for z in nachher.zeilen if z.kz == '81' and z.art == 'kennzahl']
        self.assertEqual((kz81.bemessungsgrundlage_exakt, kz81.steuer), (D('-150.00'), D('-28.50')))
        self.assertEqual((nachher.j2.ist, nachher.j2.soll), ((), ()))

    def test_teilauszahlung_0_01(self):
        a = self.auszahlen(self.v1, '0.01', D1, **self.args())
        self.gs1.refresh_from_db()
        self.assertEqual((a.betrag, self.gs1.betrag_ausgezahlt, self.gs1.guthaben), (D('0.01'), D('0.01'), D('178.49')))


class BKMehrereQuellenTest(BKGutschriftBasis):
    """T3: BK-Gutschrift 70,00 (15.01.2028) und danach eine Ueberzahlung 30,00 (01.02.2028) auf dem steuerfreien Vertrag V2."""

    def setUp(self):
        super().setUp()
        self.heute.return_value = FEB_20
        self.ueber = erfasse_miet_zahlung(self.v2.personenkonto, self.bank(), D('30.00'), D2, self.user)

    def test_auszahlung_85_teil_70_gutschrift_teil_15_ueberzahlung_rest_15(self):
        saldo_vorher = self.pk_saldo(self.v2)
        a = self.auszahlen(self.v2, '85.00', FEB_20, **self.args())
        teile = {t.zahlung_id: t.betrag for t in a.teile.all()}
        self.assertEqual(teile, {self.gs2.pk: D('70.00'), self.ueber.pk: D('15.00')})
        self.gs2.refresh_from_db()
        self.ueber.refresh_from_db()
        self.assertEqual((self.gs2.guthaben, self.ueber.guthaben, self.ueber.betrag_ausgezahlt), (D('0.00'), D('15.00'), D('15.00')))
        self.assertEqual(self.pk_saldo(self.v2) - saldo_vorher, D('-85.00'))
        self.assertEqual(self.zeilen_der_auszahlung(a), [('PK', '18000', D('85.00'), '', '019', FEB_20)])

    def test_mit_datum_31_01_nur_die_gutschrift_85_ist_zu_viel(self):
        vor = self.vorschau(self.v2, '85.00', date(2028, 1, 31), **self.args())
        self.assertEqual((self.codes(vor), vor['auszahlbar_gesamt']), (['betrag_ueber_guthaben'], D('70.00')))
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen(self.v2, '85.00', date(2028, 1, 31), **self.args())
        self.assertEqual(ctx.exception.fehlercode, 'betrag_ueber_guthaben')

    def test_gutschrift_zuerst_fifo_nach_zahlungsdatum(self):
        vor = self.vorschau(self.v2, '70.00', FEB_20, **self.args())
        self.assertEqual([(t['zahlung_id'], t['betrag']) for t in vor['teile']], [(self.gs2.pk, D('70.00'))])


class BKStornoNachAuszahlungTest(BKGutschriftBasis):
    """T7: Storno der BK-Abrechnung nach einer Auszahlung (auch nur 0,01 EUR) ist gesperrt, bis die Auszahlung storniert ist."""

    def setUp(self):
        super().setUp()
        self.a = self.auszahlen(self.v1, '0.01', D1, **self.args())
        self.heute.return_value = D2

    def zustand_bk(self):
        return (
            MietBKAbrechnung.objects.get(pk=self.abr.pk).status, Buchung.objects.count(),
            sorted(MietZahlung.objects.values_list('pk', 'status', 'betrag_ausgezahlt')),
        )

    def test_storno_abrechnung_409_storno_ausgezahlt_nichts_geaendert(self):
        vorher = self.zustand_bk()
        with self.assertRaises(verbuchung.BKStornoBlockiert) as ctx:
            verbuchung.storniere_abrechnung(self.abr, self.user, 'Storno wegen Erfassungsfehler')
        self.assertEqual([(h['code'], h['zahlung_id']) for h in ctx.exception.hindernisse], [('storno_ausgezahlt', self.gs1.pk)])
        self.assertIn('0,01 €', ctx.exception.hindernisse[0]['meldung'])
        self.assertEqual(self.zustand_bk(), vorher)

    def test_nach_storno_der_auszahlung_ist_der_storno_der_abrechnung_frei(self):
        gas.storniere_auszahlung(self.a, self.user, 'Fehlbuchung, Betrag falsch')
        verbuchung.storniere_abrechnung(self.abr, self.user, 'Storno wegen Erfassungsfehler')
        self.assertEqual(MietBKAbrechnung.objects.get(pk=self.abr.pk).status, 'storniert')
        self.gs1.refresh_from_db()
        self.assertEqual((self.gs1.status, self.gs1.betrag_ausgezahlt), ('storniert', D('0.00')))

    def test_storniere_miet_zahlung_der_gutschrift_ist_gesperrt_auch_mit_bk_erlaubt(self):
        for kw in ({}, {'bk_erlaubt': True}):
            with self.subTest(kw=kw), self.assertRaises(ValidationError) as ctx:
                storniere_miet_zahlung(self.gs1, 'Storno der Gutschrift', self.user, **kw)
            self.assertIn('Auszahlung', ctx.exception.messages[0])
        self.gs1.refresh_from_db()
        self.assertEqual(self.gs1.status, 'aktiv')

    def test_andere_gutschrift_blockiert_nicht_zusaetzlich(self):
        with self.assertRaises(verbuchung.BKStornoBlockiert) as ctx:
            verbuchung.storniere_abrechnung(self.abr, self.user, 'Storno wegen Erfassungsfehler')
        self.assertEqual(len(ctx.exception.hindernisse), 1)
