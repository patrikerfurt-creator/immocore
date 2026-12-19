"""Phase 6c-2: Verbuchen der BK-Abrechnung - Golden-Tests mit exakten Betraegen und Buchungszeilen (Design Abschnitt 11: G1-G5, G7, G8).

Jede Zeile ist (Soll, Haben, Betrag, Steuerschluessel, Satz, BA, Buchungsdatum, Beleg); 'PK' = das Personenkonto-Bein der Hauptbuchung.
"""
from datetime import date, timedelta

from apps.buchhaltung.models import Buchung, MietSollstellung, MietZahlung
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_verbuchen_basis import D1, V2_ALT_GS, VerbuchenBasis

ZAHL = date(2028, 2, 1)


class NachzahlungSollTest(VerbuchenBasis):
    """G1: steuerpflichtige Nachzahlung 200 / 38 / 238, Soll-Methode (Objekt pflichtig, 'soll')."""

    def setUp(self):
        super().setUp()
        self.abr = self.szenario()
        self.verbucht = self.verbuche(self.abr)
        self.m1 = self.mieter(self.abr, self.v1)
        self.ss = self.m1.sollstellung

    def test_abrechnung_ist_verbucht(self):
        self.verbucht.refresh_from_db()
        self.assertEqual((self.verbucht.status, self.verbucht.abrechnungsdatum, self.verbucht.verbucht_von), ('verbucht', D1, self.user))
        self.assertIsNotNone(self.verbucht.verbucht_am)
        self.assertEqual(self.m1.buchungsstatus, 'nachzahlung')

    def test_kopf_der_sollstellung(self):
        ss = self.ss
        self.assertEqual((ss.typ, ss.lauf, ss.periode, ss.leistung_von, ss.leistung_bis, ss.tage_anteil), ('bk_abrechnung', None, date(2028, 1, 1), D1, D1, 0))
        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto, ss.ist_betrag, ss.status), (D('200.00'), D('38.00'), D('238.00'), D('0.00'), 'offen'))
        self.assertEqual((ss.umsatzsteuer_option, ss.ust_satz, ss.buchungsmethode, ss.objekt_ust_pflichtig), (True, D('19.00'), 'soll', True))
        self.assertEqual((ss.kaltmiete_monat, ss.nk_monat), (D('0.00'), D('0.00')))
        self.assertEqual(ss.faellig_am, D1 + timedelta(days=30))
        self.assertEqual(len(ss.opos_nr), 15)
        self.assertEqual((ss.mietvertrag, ss.personenkonto, ss.erstellt_von), (self.v1, self.v1.personenkonto, self.user))

    def test_eine_position_ba_017_mit_erloes_und_ust_konto(self):
        pos = self.ss.positionen.get()
        self.assertEqual((pos.ba.nr, pos.erloeskonto.kontonummer, pos.ust_konto.kontonummer), ('017', '41610', '1776'))
        self.assertEqual((pos.netto, pos.ust_satz, pos.ust_betrag, pos.brutto), (D('200.00'), D('19.00'), D('38.00'), D('238.00')))
        self.assertEqual(pos.erloeskonto.wirtschaftsjahr, self.wj28)

    def test_buchungen_pk_an_erloes_und_pk_an_ust_zum_abrechnungsdatum(self):
        opos = self.ss.opos_nr
        self.assertEqual(self.zeilen_der_ss(self.ss), [
            ('PK', '41610', D('200.00'), 'ust_pflichtig', D('19.00'), '017', D1, opos),
            ('PK', '1776', D('38.00'), 'ust_pflichtig', D('19.00'), '017', D1, opos),
        ])
        erloes = Buchung.objects.filter(miet_sollstellung=self.ss).order_by('erstellt_am', 'id').first()
        self.assertEqual((erloes.status, erloes.belegdatum, erloes.wirtschaftsjahr, erloes.personenkonto, erloes.erstellt_von),
                         ('festgeschrieben', D1, self.wj28, self.v1.personenkonto, self.user))
        self.assertEqual(erloes.buchungstext, f'Nachzahlung BK-Abrechnung 01.01.2027–31.12.2027 {self.v1.vertragsnummer}')

    def test_saldo_des_mieters_minus_238(self):
        self.assertEqual(self.pk_saldo(self.v1), D('-238.00'))

    def test_zahlung_tilgt_die_nachzahlung_nur_kopfbuchung(self):
        z = erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), D('238.00'), ZAHL, self.user)
        self.ss.refresh_from_db()
        self.assertEqual((self.ss.ist_betrag, self.ss.status), (D('238.00'), 'ausgeglichen'))
        self.assertEqual(z.betrag_zugeordnet, D('238.00'))
        self.assertEqual(self.zeilen_der_zahlung(z), [('18000', 'PK', D('238.00'), '', None, '020', ZAHL, z.buchung.belegnr)])
        self.assertEqual(self.pk_saldo(self.v1), D('0.00'))

    def test_steuerfreier_v2_im_soll_pk_an_erloes_brutto(self):
        ss2 = self.mieter(self.abr, self.v2).sollstellung
        self.assertEqual((ss2.summe_netto, ss2.summe_ust, ss2.summe_brutto, ss2.umsatzsteuer_option, ss2.ust_satz), (D('180.00'), D('0.00'), D('180.00'), False, D('0.00')))
        self.assertEqual(self.zeilen_der_ss(ss2), [('PK', '41610', D('180.00'), 'ust_frei_4_12', None, '017', D1, ss2.opos_nr)])
        pos = ss2.positionen.get()
        self.assertEqual((pos.ba.nr, pos.ust_konto, pos.ust_satz, pos.ust_betrag, pos.netto, pos.brutto), ('017', None, None, D('0.00'), D('180.00'), D('180.00')))
        self.assertEqual(self.pk_saldo(self.v2), D('-180.00'))

    def test_zwei_sollstellungen_zwei_verschiedene_opos_nummern(self):
        opos = set(MietSollstellung.objects.filter(typ='bk_abrechnung').values_list('opos_nr', flat=True))
        self.assertEqual(len(opos), 2)


class NachzahlungIstTest(VerbuchenBasis):
    """G2: wie G1 mit Ist-Versteuerung - zum Abrechnungsdatum keine Hauptbuchung, Erloes/USt entstehen bei der Zahlung."""

    def setUp(self):
        super().setUp()
        self.abr = self.szenario(methode='ist')
        self.verbuche(self.abr)
        self.ss = self.mieter(self.abr, self.v1).sollstellung

    def test_sollstellung_ohne_hauptbuchung(self):
        self.assertEqual((self.ss.buchungsmethode, self.ss.summe_netto, self.ss.summe_ust, self.ss.summe_brutto), ('ist', D('200.00'), D('38.00'), D('238.00')))
        self.assertEqual(self.zeilen_der_ss(self.ss), [])
        self.assertEqual(Buchung.objects.filter(personenkonto=self.v1.personenkonto).count(), 0)
        self.assertEqual(self.pk_saldo(self.v1), D('0.00'))

    def test_position_traegt_erloes_und_ust_konto_fuer_die_zahlung(self):
        pos = self.ss.positionen.get()
        self.assertEqual((pos.ba.nr, pos.erloeskonto.kontonummer, pos.ust_konto.kontonummer, pos.ust_satz), ('017', '41610', '1776', D('19.00')))

    def test_zahlung_bucht_erloes_und_ust_als_teilbuchungen(self):
        z = erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), D('238.00'), ZAHL, self.user)
        beleg = z.buchung.belegnr
        self.assertEqual(self.zeilen_der_zahlung(z), [
            ('18000', 'PK', D('238.00'), '', None, '020', ZAHL, beleg),
            ('PK', '41610', D('200.00'), 'ust_pflichtig', D('19.00'), '017', ZAHL, beleg),
            ('PK', '1776', D('38.00'), 'ust_pflichtig', D('19.00'), '017', ZAHL, beleg),
        ])
        erloes = Buchung.objects.get(miet_zahlung=z, parent_buchung__isnull=False, haben_konto__kontonummer='41610')
        ust = Buchung.objects.get(miet_zahlung=z, parent_buchung__isnull=False, haben_konto__kontonummer='1776')
        self.assertEqual(erloes.buchungstext, f'Zahlung BK-Abrechnung 15.01.2028 {self.v1.vertragsnummer}')
        self.assertEqual(ust.buchungstext, f'Zahlung BK-Abrechnung 15.01.2028 {self.v1.vertragsnummer} — USt 19 %')
        self.ss.refresh_from_db()
        self.assertEqual((self.ss.ist_betrag, self.ss.status), (D('238.00'), 'ausgeglichen'))
        self.assertEqual(self.pk_saldo(self.v1), D('0.00'))

    def test_steuerfreier_v2_erst_bei_zahlung(self):
        ss2 = self.mieter(self.abr, self.v2).sollstellung
        self.assertEqual(self.zeilen_der_ss(ss2), [])
        z = erfasse_miet_zahlung(self.v2.personenkonto, self.bank(), D('180.00'), ZAHL, self.user)
        beleg = z.buchung.belegnr
        self.assertEqual(self.zeilen_der_zahlung(z), [
            ('18000', 'PK', D('180.00'), '', None, '020', ZAHL, beleg),
            ('PK', '41610', D('180.00'), 'ust_frei_4_12', None, '017', ZAHL, beleg),
        ])
        teil = Buchung.objects.filter(miet_zahlung=z, parent_buchung__isnull=False).get()
        self.assertEqual(teil.buchungstext, f'Zahlung BK-Abrechnung 15.01.2028 {self.v2.vertragsnummer}')

    def test_teilzahlung_zerlegt_netto_und_ust_nach_der_rechenregel(self):
        z = erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), D('119.00'), ZAHL, self.user)
        teile = sorted((b.haben_konto.kontonummer, b.betrag) for b in Buchung.objects.filter(miet_zahlung=z, parent_buchung__isnull=False))
        self.assertEqual(teile, [('1776', D('19.00')), ('41610', D('100.00'))])


class ErstattungTest(VerbuchenBasis):
    """G3/G5: steuerpflichtige Erstattung -150 / -28,50 / -178,50 und steuerfreie -70 - in beiden Methoden sofort zum Abrechnungsdatum gebucht (Annahme Q52)."""

    def verbuche_erstattung(self, methode):
        self.abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS, methode=methode)
        self.verbuche(self.abr)
        self.m1, self.m2 = self.mieter(self.abr, self.v1), self.mieter(self.abr, self.v2)

    def pruefe_steuerpflichtige_gutschrift(self):
        self.assertEqual((self.m1.buchung_netto, self.m1.buchung_ust, self.m1.buchung_brutto), (D('-150.00'), D('-28.50'), D('-178.50')))
        self.assertEqual((self.m1.sollstellung, self.m1.buchungsstatus), (None, 'erstattung'))
        z = self.m1.gutschrift
        self.assertEqual((z.quelle, z.betrag, z.zahlungsdatum, z.betrag_zugeordnet, z.status, z.kontoumsatz, z.lastschrift_lauf, z.sepa_mandat, z.idempotenz_schluessel),
                         ('bk_erstattung', D('178.50'), D1, D('0.00'), 'aktiv', None, None, None, None))
        self.assertEqual((z.guthaben, z.personenkonto, z.mietvertrag, z.erstellt_von), (D('178.50'), self.v1.personenkonto, self.v1, self.user))
        beleg = z.buchung.belegnr
        self.assertRegex(beleg, r'^MZ-2028-\d{6}$')
        self.assertEqual(self.zeilen_der_zahlung(z), [
            ('41610', 'PK', D('150.00'), 'ust_pflichtig', D('19.00'), '018', D1, beleg),
            ('1776', 'PK', D('28.50'), 'ust_pflichtig', D('19.00'), '018', D1, beleg),
        ])
        kopf, teil = z.buchung, Buchung.objects.get(miet_zahlung=z, parent_buchung__isnull=False)
        self.assertEqual((kopf.parent_buchung, teil.parent_buchung, kopf.miet_zahlung, kopf.wirtschaftsjahr), (None, kopf, z, self.wj28))
        self.assertEqual(kopf.buchungstext, f'Erstattung BK-Abrechnung 01.01.2027–31.12.2027 {self.v1.vertragsnummer}')
        self.assertEqual(self.pk_saldo(self.v1), D('178.50'))                  # Haben: Guthaben des Mieters

    def pruefe_steuerfreie_gutschrift(self):
        z = self.m2.gutschrift
        self.assertEqual((self.m2.buchung_brutto, z.quelle, z.betrag, z.guthaben), (D('-70.00'), 'bk_erstattung', D('70.00'), D('70.00')))
        self.assertEqual(self.zeilen_der_zahlung(z), [('41610', 'PK', D('70.00'), 'ust_frei_4_12', None, '018', D1, z.buchung.belegnr)])
        self.assertEqual(Buchung.objects.filter(miet_zahlung=z).count(), 1)
        self.assertEqual(self.pk_saldo(self.v2), D('70.00'))

    def test_soll_methode(self):
        self.verbuche_erstattung('soll')
        self.pruefe_steuerpflichtige_gutschrift()
        self.pruefe_steuerfreie_gutschrift()

    def test_ist_methode_gleiche_buchungen(self):
        self.verbuche_erstattung('ist')
        self.assertEqual(self.m1.gutschrift.buchung.steuer_kz, 'ust_pflichtig')
        self.pruefe_steuerpflichtige_gutschrift()
        self.pruefe_steuerfreie_gutschrift()

    def test_keine_automatische_verrechnung(self):
        self.verbuche_erstattung('soll')
        self.assertFalse(MietZahlung.objects.filter(quelle='bk_erstattung').exclude(betrag_zugeordnet=0).exists())

    def test_saldo_laut_personenkonto_service_und_zahlung_nutzt_brutto(self):
        from apps.konten.services.personenkonto_service import saldi_je_personenkonto
        self.verbuche_erstattung('soll')
        saldo = saldi_je_personenkonto([self.v1.personenkonto])[self.v1.personenkonto.pk]
        self.assertEqual(saldo['saldo'], D('178.50'))                         # Kontoauszug-Saldo = MietZahlung.betrag (brutto), nicht die Netto-Kopfbuchung
        self.assertEqual(saldo['haben'], D('178.50'))


class RundungTest(VerbuchenBasis):
    """G7: USt je Differenz (HALF_UP), Netto 10,50 -> USt 2,00 (1,995), -10,50 -> -2,00; kleinste Betraege ohne USt-Bein."""

    def test_nachzahlung_10_50_ust_2_00_brutto_12_50(self):
        abr = self.szenario('1210.50', '229.99', v2_alt='1440.49')
        self.verbuche(abr)
        m = self.mieter(abr, self.v1)
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('10.50'), D('2.00'), D('12.50')))
        self.assertEqual(self.zeilen_der_ss(m.sollstellung), [
            ('PK', '41610', D('10.50'), 'ust_pflichtig', D('19.00'), '017', D1, m.sollstellung.opos_nr),
            ('PK', '1776', D('2.00'), 'ust_pflichtig', D('19.00'), '017', D1, m.sollstellung.opos_nr),
        ])
        self.assertEqual(m.sollstellung.summe_brutto, D('12.50'))

    def test_erstattung_minus_10_50_ust_minus_2_00(self):
        abr = self.szenario('1189.50', '225.99', v2_alt='1415.49')
        self.verbuche(abr)
        m = self.mieter(abr, self.v1)
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('-10.50'), D('-2.00'), D('-12.50')))
        z = m.gutschrift
        self.assertEqual(z.betrag, D('12.50'))
        self.assertEqual([(s, h, b) for s, h, b, *_ in self.zeilen_der_zahlung(z)], [('41610', 'PK', D('10.50')), ('1776', 'PK', D('2.00'))])

    def test_nachzahlung_ein_cent_ohne_ust_bein(self):
        abr = self.szenario('1200.01', '228.00', v2_alt='1428.01')
        self.verbuche(abr)
        m = self.mieter(abr, self.v1)
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('0.01'), D('0.00'), D('0.01')))
        self.assertEqual([(s, h, b) for s, h, b, *_ in self.zeilen_der_ss(m.sollstellung)], [('PK', '41610', D('0.01'))])
        pos = m.sollstellung.positionen.get()
        self.assertEqual((pos.netto, pos.ust_betrag, pos.brutto), (D('0.01'), D('0.00'), D('0.01')))

    def test_erstattung_ein_cent_nur_kopfbuchung(self):
        abr = self.szenario('1199.99', '228.00', v2_alt='1427.99')
        self.verbuche(abr)
        m = self.mieter(abr, self.v1)
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('-0.01'), D('0.00'), D('-0.01')))
        z = m.gutschrift
        self.assertEqual((z.betrag, Buchung.objects.filter(miet_zahlung=z).count()), (D('0.01'), 1))
        self.assertEqual([(s, h, b) for s, h, b, *_ in self.zeilen_der_zahlung(z)], [('41610', 'PK', D('0.01'))])


class NullergebnisTest(VerbuchenBasis):
    """G8: Ergebnis 0,00 - verbucht, aber ohne Sollstellung/Gutschrift und ohne verbrauchte OPOS-Nummer."""

    def test_verbucht_ohne_buchung_und_ohne_opos_nummer(self):
        abr = self.szenario('1200.00', '228.00', v2_alt='1428.00')
        vorher = self.opos_stand()
        buchungen = Buchung.objects.count()
        self.verbuche(abr)
        abr.refresh_from_db()
        self.assertEqual((abr.status, abr.abrechnungsdatum), ('verbucht', D1))
        for v in (self.v1, self.v2):
            m = self.mieter(abr, v)
            self.assertEqual((m.buchung_brutto, m.sollstellung, m.gutschrift, m.buchungsstatus), (D('0.00'), None, None, 'keine'))
        self.assertEqual((MietSollstellung.objects.count(), MietZahlung.objects.count(), Buchung.objects.count()), (0, 0, buchungen))
        self.assertEqual(self.opos_stand(), vorher)

    def test_gemischt_nur_der_mieter_mit_betrag_bekommt_einen_beleg(self):
        abr = self.szenario('1400.00', '266.00', v2_alt='1666.00')           # V1 200/38/238, V2 genau 0
        self.verbuche(abr)
        self.assertIsNotNone(self.mieter(abr, self.v1).sollstellung)
        m2 = self.mieter(abr, self.v2)
        self.assertEqual((m2.sollstellung, m2.gutschrift, m2.buchungsstatus), (None, None, 'keine'))
        self.assertEqual(MietSollstellung.objects.count(), 1)
