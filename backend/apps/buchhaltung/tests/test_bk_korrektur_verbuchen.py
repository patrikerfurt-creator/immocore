"""Phase 6c-3: Verbuchen einer Korrekturversion (Differenzverfahren) - Golden-Tests mit exakten Betraegen (Design G6, G7), Soll/Ist, Vorzeichenwechsel, Hindernisse, Frist, Schalter.

Zeilen: (Soll, Haben, Betrag, Steuerschluessel, Satz, BA, Buchungsdatum, Beleg); 'PK' = Personenkonto-Bein. Version 1 wird zum 15.01.2028 verbucht, die Korrektur zum 01.02.2028.
"""
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import override_settings

from apps.buchhaltung.models import Buchung, MietBKAbrechnung, MietSollstellung, MietZahlung
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D1, D2, KorrekturBasis
from apps.buchhaltung.tests.bk_verbuchen_basis import V2_ALT_GS
from apps.konten.services import kontenrahmen_miete_nachziehen
from apps.objekte.models import Wirtschaftsjahr
from apps.personen.models import Mietvertrag


class KorrekturSollBasis(KorrekturBasis):
    """Version 1 verbucht (D1); das 'heute' steht danach auf D2."""

    def setUp(self):
        super().setUp()
        self.v1abr = self.verbuchte_v1()
        self.heute.return_value = D2

    def korrektur_verbuchen(self, kosten_netto, kosten_ust, datum=D2, **kw):
        v2 = self.geprueft_v2(self.v1abr, kosten_netto, kosten_ust)
        self.verbuche(v2, datum, **kw)
        v2.refresh_from_db()
        return v2


class DifferenzNachzahlungTest(KorrekturSollBasis):
    """G6: V1 200/38/238 verbucht -> V2 (Kosten 1500/285) 300/57/357 => Differenz-Sollstellung 100/19/119."""

    def setUp(self):
        super().setUp()
        self.ss1 = self.sollstellungen(self.v1)[0]
        self.v2abr = self.korrektur_verbuchen('1500.00', '285.00')
        self.m1 = self.mieter(self.v2abr, self.v1)
        self.diff = self.m1.sollstellung

    def test_status_der_kette(self):
        self.v1abr.refresh_from_db()
        self.assertEqual((self.v1abr.status, self.v2abr.status), ('ersetzt', 'verbucht'))
        self.assertEqual((self.v2abr.abrechnungsdatum, self.v2abr.verbucht_von, self.v2abr.version, self.v2abr.ersetzt_id), (D2, self.user, 2, self.v1abr.pk))
        self.assertIsNotNone(self.v2abr.verbucht_am)
        stand = verbuchung.aktueller_stand(self.v1abr)
        self.assertEqual((stand.aktiv.pk, [a.version for a in stand.kette], stand.offener_nachfolger), (self.v2abr.pk, [1, 2], None))

    def test_mieterabrechnung_der_korrektur(self):
        m = self.m1
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto), (D('300.00'), D('57.00'), D('357.00')))
        self.assertEqual((m.vorher_verbucht_netto, m.vorher_verbucht_ust, m.vorher_verbucht_brutto), (D('200.00'), D('38.00'), D('238.00')))
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('100.00'), D('19.00'), D('119.00')))
        self.assertEqual((m.buchungsstatus, m.gutschrift), ('nachzahlung', None))

    def test_differenz_sollstellung_kopf(self):
        ss = self.diff
        self.assertEqual((ss.typ, ss.lauf, ss.periode, ss.leistung_von, ss.leistung_bis, ss.tage_anteil), ('bk_abrechnung', None, date(2028, 2, 1), D2, D2, 0))
        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto, ss.ist_betrag, ss.status), (D('100.00'), D('19.00'), D('119.00'), D('0.00'), 'offen'))
        self.assertEqual((ss.umsatzsteuer_option, ss.ust_satz, ss.buchungsmethode), (True, D('19.00'), 'soll'))
        self.assertEqual(ss.faellig_am, D2 + timedelta(days=30))
        self.assertNotEqual(ss.pk, self.ss1.pk)
        self.assertNotEqual(ss.opos_nr, self.ss1.opos_nr)
        pos = ss.positionen.get()
        self.assertEqual((pos.ba.nr, pos.erloeskonto.kontonummer, pos.ust_konto.kontonummer, pos.netto, pos.ust_betrag, pos.brutto),
                         ('017', '41610', '1776', D('100.00'), D('19.00'), D('119.00')))

    def test_buchungen_der_differenz(self):
        opos = self.diff.opos_nr
        self.assertEqual(self.zeilen_der_ss(self.diff), [
            ('PK', '41610', D('100.00'), 'ust_pflichtig', D('19.00'), '017', D2, opos),
            ('PK', '1776', D('19.00'), 'ust_pflichtig', D('19.00'), '017', D2, opos),
        ])
        erloes = Buchung.objects.filter(miet_sollstellung=self.diff).order_by('erstellt_am', 'id').first()
        self.assertEqual(erloes.buchungstext, f'Korrektur v2: Nachzahlung BK-Abrechnung 01.01.2027–31.12.2027 {self.v1.vertragsnummer}')

    def test_buchungen_der_vorversion_bleiben(self):
        ss1 = MietSollstellung.objects.get(pk=self.ss1.pk)
        self.assertEqual((ss1.summe_brutto, ss1.status, ss1.storniert_am), (D('238.00'), 'offen', None))
        self.assertEqual(self.zeilen_der_ss(ss1), [
            ('PK', '41610', D('200.00'), 'ust_pflichtig', D('19.00'), '017', D1, ss1.opos_nr),
            ('PK', '1776', D('38.00'), 'ust_pflichtig', D('19.00'), '017', D1, ss1.opos_nr),
        ])
        self.assertEqual(Buchung.objects.filter(miet_sollstellung=ss1).count(), 2)

    def test_saldo_ist_das_ergebnis_der_korrektur(self):
        self.assertEqual(self.pk_saldo(self.v1), D('-357.00'))
        self.assertEqual(self.konten_summen(self.v1), {'PK': D('-357.00'), '41610': D('300.00'), '1776': D('57.00')})

    def test_steuerfreier_vertrag_differenz_brutto(self):
        m2 = self.mieter(self.v2abr, self.v2)
        self.assertEqual((m2.ergebnis_brutto, m2.vorher_verbucht_brutto, m2.buchung_netto, m2.buchung_ust, m2.buchung_brutto),
                         (D('299.00'), D('180.00'), D('119.00'), D('0.00'), D('119.00')))
        self.assertEqual(self.zeilen_der_ss(m2.sollstellung), [('PK', '41610', D('119.00'), 'ust_frei_4_12', None, '017', D2, m2.sollstellung.opos_nr)])
        self.assertEqual(self.pk_saldo(self.v2), D('-299.00'))

    def test_zahlung_der_differenz_tilgt_nur_diese(self):
        z = self.zahl_ss(self.diff)
        self.diff.refresh_from_db()
        self.assertEqual((self.diff.ist_betrag, self.diff.status), (D('119.00'), 'ausgeglichen'))
        self.assertEqual(MietSollstellung.objects.get(pk=self.ss1.pk).ist_betrag, D('0.00'))
        self.assertEqual(z.betrag_zugeordnet, D('119.00'))

    def test_keine_zweite_opos_nummer_fuer_mieter_ohne_differenz_und_eine_je_beleg(self):
        self.assertEqual(MietSollstellung.objects.filter(typ='bk_abrechnung').count(), 4)
        self.assertEqual(MietSollstellung.objects.filter(typ='bk_abrechnung').values_list('opos_nr', flat=True).distinct().count(), 4)


class DifferenzErstattungTest(KorrekturSollBasis):
    """G6 (Variante): V2' mit Kosten 1350/256,50 -> Vertrag 1: 150 / 28,50 / 178,50 => Differenz -50 / -9,50 / -59,50 = Gutschrift 59,50."""

    def setUp(self):
        super().setUp()
        self.v2abr = self.korrektur_verbuchen('1350.00', '256.50')
        self.m1 = self.mieter(self.v2abr, self.v1)
        self.gs = self.m1.gutschrift

    def test_berechnung(self):
        m = self.m1
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto), (D('150.00'), D('28.50'), D('178.50')))
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('-50.00'), D('-9.50'), D('-59.50')))
        self.assertEqual((m.buchungsstatus, m.sollstellung), ('erstattung', None))

    def test_gutschrift_59_50_mit_kopf_und_ust_teil(self):
        z = self.gs
        self.assertEqual((z.quelle, z.betrag, z.betrag_zugeordnet, z.status, z.zahlungsdatum, z.kontoumsatz), ('bk_erstattung', D('59.50'), D('0.00'), 'aktiv', D2, None))
        beleg = z.buchung.belegnr
        self.assertEqual(self.zeilen_der_zahlung(z), [
            ('41610', 'PK', D('50.00'), 'ust_pflichtig', D('19.00'), '018', D2, beleg),
            ('1776', 'PK', D('9.50'), 'ust_pflichtig', D('19.00'), '018', D2, beleg),
        ])
        kopf = z.buchung
        self.assertEqual(kopf.buchungstext, f'Korrektur v2: Erstattung BK-Abrechnung 01.01.2027–31.12.2027 {self.v1.vertragsnummer}')
        teil = Buchung.objects.get(miet_zahlung=z, parent_buchung=kopf)
        self.assertEqual(teil.buchungstext, f'{kopf.buchungstext} — USt 19 %')

    def test_vorversion_bleibt_und_saldo(self):
        self.assertEqual(MietSollstellung.objects.get(pk=self.sollstellungen(self.v1)[0].pk).summe_brutto, D('238.00'))
        self.assertEqual(self.pk_saldo(self.v1), D('-178.50'))                   # -238 (V1) + 59,50 (Gutschrift) = Ergebnis der Korrektur
        from apps.konten.services.personenkonto_service import saldi_je_personenkonto
        saldo = saldi_je_personenkonto([self.v1.personenkonto])[self.v1.personenkonto.pk]
        self.assertEqual((saldo['soll'], saldo['haben'], saldo['saldo']), (D('238.00'), D('59.50'), D('-178.50')))

    def test_steuerfreier_vertrag_gutschrift_brutto_ohne_ust(self):
        m2 = self.mieter(self.v2abr, self.v2)
        self.assertEqual((m2.ergebnis_brutto, m2.buchung_brutto), (D('120.50'), D('-59.50')))
        z = m2.gutschrift
        self.assertEqual((z.betrag, Buchung.objects.filter(miet_zahlung=z).count()), (D('59.50'), 1))
        self.assertEqual(self.zeilen_der_zahlung(z), [('41610', 'PK', D('59.50'), 'ust_frei_4_12', None, '018', D2, z.buchung.belegnr)])

    def test_status_kette(self):
        self.assertEqual((self.status(self.v1abr), self.status(self.v2abr)), ('ersetzt', 'verbucht'))


class DifferenzIstMethodeTest(KorrekturBasis):
    """Ist-Versteuerung: die Differenz-Sollstellung bucht nichts (Nebenbuch), Erloes/USt entstehen erst bei der Zahlung; die Gutschrift wird zu D gebucht."""

    def test_nachzahlung_differenz_nur_nebenbuch_dann_bei_zahlung(self):
        v1abr = self.verbuchte_v1(methode='ist')
        self.heute.return_value = D2
        v2abr = self.verbuchte_v2(v1abr, datum=D2)
        diff = self.mieter(v2abr, self.v1).sollstellung
        self.assertEqual((diff.buchungsmethode, diff.summe_netto, diff.summe_ust, diff.summe_brutto), ('ist', D('100.00'), D('19.00'), D('119.00')))
        self.assertEqual(self.zeilen_der_ss(diff), [])
        self.assertEqual(self.pk_saldo(self.v1), D('0.00'))                       # weder V1 noch Differenz im Hauptbuch
        z = self.zahl_ss(diff)
        beleg = z.buchung.belegnr
        self.assertEqual(self.zeilen_der_zahlung(z), [
            ('18000', 'PK', D('119.00'), '', None, '020', D2, beleg),
            ('PK', '41610', D('100.00'), 'ust_pflichtig', D('19.00'), '017', D2, beleg),
            ('PK', '1776', D('19.00'), 'ust_pflichtig', D('19.00'), '017', D2, beleg),
        ])
        diff.refresh_from_db()
        self.assertEqual((diff.ist_betrag, diff.status), (D('119.00'), 'ausgeglichen'))

    def test_erstattung_differenz_wird_auch_bei_ist_zu_d_gebucht(self):
        v1abr = self.verbuchte_v1(methode='ist')
        self.heute.return_value = D2
        self.zahl_ss(self.sollstellungen(self.v1)[0], D2)                           # W1: die Vorversions-Nachzahlung muss geklaert (bezahlt) sein, sonst Hindernis
        v2abr = self.verbuchte_v2(v1abr, '1350.00', '256.50', datum=D2)
        z = self.mieter(v2abr, self.v1).gutschrift
        self.assertEqual((z.betrag, z.quelle), (D('59.50'), 'bk_erstattung'))
        self.assertEqual(self.zeilen_der_zahlung(z), [
            ('41610', 'PK', D('50.00'), 'ust_pflichtig', D('19.00'), '018', D2, z.buchung.belegnr),
            ('1776', 'PK', D('9.50'), 'ust_pflichtig', D('19.00'), '018', D2, z.buchung.belegnr),
        ])


class RundungsDifferenzTest(KorrekturSollBasis):
    """G7: Differenz kleinster Betraege. USt je Version HALF_UP: 10,52 -> 2,00 und 10,53 -> 2,00."""

    def setUp(self):
        KorrekturBasis.setUp(self)
        self.heute.return_value = D1

    def test_nachzahlung_ein_cent_ohne_ust_bein(self):
        v1abr = self.verbuchte_v1('1210.52', '230.00', v2_alt='1440.52')
        m = self.mieter(v1abr, self.v1)
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust), (D('10.52'), D('2.00')))
        self.heute.return_value = D2
        v2abr = self.verbuchte_v2(v1abr, '1210.53', '230.00', datum=D2)
        m = self.mieter(v2abr, self.v1)
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('10.53'), D('2.00'), D('0.01'), D('0.00'), D('0.01')))
        ss = m.sollstellung
        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto), (D('0.01'), D('0.00'), D('0.01')))
        self.assertEqual([(s, h, b) for s, h, b, *_ in self.zeilen_der_ss(ss)], [('PK', '41610', D('0.01'))])
        pos = ss.positionen.get()
        self.assertEqual((pos.netto, pos.ust_betrag, pos.brutto), (D('0.01'), D('0.00'), D('0.01')))

    def test_erstattung_ein_cent_nur_kopfbuchung(self):
        v1abr = self.verbuchte_v1('1210.53', '230.00', v2_alt='1440.53')
        self.heute.return_value = D2
        v2abr = self.verbuchte_v2(v1abr, '1210.52', '230.00', datum=D2)
        m = self.mieter(v2abr, self.v1)
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('-0.01'), D('0.00'), D('-0.01')))
        z = m.gutschrift
        self.assertEqual((z.betrag, Buchung.objects.filter(miet_zahlung=z).count()), (D('0.01'), 1))
        self.assertEqual([(s, h, b) for s, h, b, *_ in self.zeilen_der_zahlung(z)], [('41610', 'PK', D('0.01'))])


class VorzeichenwechselTest(KorrekturBasis):

    def test_v1_erstattung_wird_in_v2_nachzahlung(self):
        v1abr = self.verbuchte_v1('1050.00', '199.50', v2_alt=V2_ALT_GS)            # V1-Vertrag -150 / -28,50 / -178,50
        gs1 = self.gutschriften(self.v1)[0]
        self.assertEqual(gs1.betrag, D('178.50'))
        self.heute.return_value = D2
        v2abr = self.verbuchte_v2(v1abr, '1500.00', '285.00', datum=D2)             # 300 / 57 / 357
        m = self.mieter(v2abr, self.v1)
        self.assertEqual((m.vorher_verbucht_netto, m.vorher_verbucht_ust), (D('-150.00'), D('-28.50')))
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('450.00'), D('85.50'), D('535.50')))
        ss = m.sollstellung
        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto, m.gutschrift), (D('450.00'), D('85.50'), D('535.50'), None))
        self.assertEqual([(s, h, b) for s, h, b, *_ in self.zeilen_der_ss(ss)], [('PK', '41610', D('450.00')), ('PK', '1776', D('85.50'))])
        gs1.refresh_from_db()
        self.assertEqual((gs1.status, gs1.betrag), ('aktiv', D('178.50')))             # die Gutschrift der Vorversion bleibt bestehen
        self.assertEqual(self.pk_saldo(self.v1), D('-357.00'))                          # +178,50 - 535,50

    def test_v1_nachzahlung_wird_in_v2_erstattung(self):
        v1abr = self.verbuchte_v1()                                                     # 200 / 38 / 238
        self.heute.return_value = D2
        v2abr = self.verbuchte_v2(v1abr, '1050.00', '199.50', datum=D2)             # -150 / -28,50 / -178,50
        m = self.mieter(v2abr, self.v1)
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('-350.00'), D('-66.50'), D('-416.50')))
        z = m.gutschrift
        self.assertEqual((z.betrag, m.sollstellung), (D('416.50'), None))
        self.assertEqual([(s, h, b) for s, h, b, *_ in self.zeilen_der_zahlung(z)], [('41610', 'PK', D('350.00')), ('1776', 'PK', D('66.50'))])
        self.assertEqual(self.pk_saldo(self.v1), D('178.50'))                           # -238 + 416,50


class ZweiteKorrekturTest(KorrekturSollBasis):
    """V1 -> V2 -> V3: jede Version bucht nur die Differenz zur unmittelbaren Vorversion; die Summe aller Belege ist das Ergebnis der letzten Version."""

    def test_kette_v1_v2_v3(self):
        v2abr = self.korrektur_verbuchen('1500.00', '285.00')
        self.heute.return_value = date(2028, 3, 1)
        v3 = self.geprueft_v2(v2abr, '1600.00', '304.00')                           # 400 / 76 / 476
        self.verbuche(v3, date(2028, 3, 1))
        m = self.mieter(v3, self.v1)
        self.assertEqual((m.vorher_verbucht_brutto, m.ergebnis_brutto, m.buchung_brutto), (D('357.00'), D('476.00'), D('119.00')))
        self.assertEqual([self.status(a) for a in (self.v1abr, v2abr, v3)], ['ersetzt', 'ersetzt', 'verbucht'])
        self.assertEqual(sum(s.summe_brutto for s in self.sollstellungen(self.v1)), D('476.00'))
        self.assertEqual(self.pk_saldo(self.v1), D('-476.00'))
        self.assertEqual(self.sollstellungen(self.v1)[-1].leistung_von, date(2028, 3, 1))
        first = Buchung.objects.filter(miet_sollstellung=m.sollstellung).order_by('erstellt_am', 'id').first()
        self.assertTrue(first.buchungstext.startswith('Korrektur v3: Nachzahlung'))

    def test_differenz_null_bucht_nichts_und_verbraucht_keine_opos_nummer(self):
        v2abr = self.geprueft_v2(self.v1abr, '1400.00', '266.00')                   # gleiche Kosten wie V1: Differenz 0
        vorher = (self.opos_stand(), MietSollstellung.objects.count(), MietZahlung.objects.count(), Buchung.objects.count())
        self.verbuche(v2abr, D2)
        for v in (self.v1, self.v2):
            m = self.mieter(v2abr, v)
            self.assertEqual((m.buchung_brutto, m.sollstellung, m.gutschrift, m.buchungsstatus), (D('0.00'), None, None, 'keine'))
        self.assertEqual((self.opos_stand(), MietSollstellung.objects.count(), MietZahlung.objects.count(), Buchung.objects.count()), vorher)
        self.assertEqual((self.status(self.v1abr), self.status(v2abr)), ('ersetzt', 'verbucht'))          # Kette trotzdem umgehaengt


class NeuerMieterInKorrekturTest(KorrekturBasis):
    """Ein Vertrag, den die Vorversion nicht abgerechnet hat (vorher = 0), wird in der Korrektur regulaer verbucht."""

    def test_neuer_vertrag_in_v2_ist_regulaere_verbuchung(self):
        Mietvertrag.objects.filter(pk=self.v2.pk).update(bk_umlage_modell='pauschale')
        v1abr = self.verbuchte_v1(v2_alt=None)
        self.assertFalse(v1abr.mieterabrechnungen.filter(mietvertrag=self.v2).exists())
        Mietvertrag.objects.filter(pk=self.v2.pk).update(bk_umlage_modell='abrechnung')
        self.heute.return_value = D2
        v2abr = self.korrekturentwurf(v1abr, '1400.00', '266.00')
        self.altsystem(v2abr, self.v2, '1486.00')
        self.berechne(v2abr)
        self.pruefe(v2abr)
        self.verbuche(v2abr, D2)
        m2 = self.mieter(v2abr, self.v2)
        self.assertEqual((m2.vorher_verbucht_brutto, m2.buchung_brutto, m2.sollstellung.summe_brutto), (D('0.00'), D('180.00'), D('180.00')))
        self.assertEqual(self.mieter(v2abr, self.v1).buchung_brutto, D('0.00'))
        self.assertEqual(self.status(v1abr), 'ersetzt')


class KorrekturHindernisseTest(KorrekturSollBasis):

    def codes(self, exc):
        return [h['code'] for h in exc.hindernisse]

    def test_steuerstatus_geaendert_blockiert_berechnung_und_vorschau(self):
        self.setze_methode('ist')                                                   # Methode soll -> ist seit der verbuchten Vorversion
        v2 = self.korrekturentwurf(self.v1abr, '1500.00', '285.00')
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            self.berechne(v2)
        self.assertIn('bk_korrektur_steuerstatus_geaendert', self.codes(ctx.exception))
        vorschau = verbuchung.verbuchungsvorschau(v2, D2)
        self.assertFalse(vorschau['verbuchbar'])

    def test_steuerstatus_option_geaendert(self):
        Mietvertrag.objects.filter(pk=self.v1.pk).update(umsatzsteuer_option=False)
        v2 = self.korrekturentwurf(self.v1abr, '1500.00', '285.00')
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            self.berechne(v2)
        self.assertIn('bk_korrektur_steuerstatus_geaendert', self.codes(ctx.exception))

    def test_vertrag_entfallen_ist_ein_hindernis_vor_dem_schreiben(self):
        Mietvertrag.objects.filter(pk=self.v2.pk).update(bk_umlage_modell='pauschale')       # V2-Vertrag hat in der Korrektur keine Zeile mehr
        v2 = self.korrekturentwurf(self.v1abr, '1500.00', '285.00')
        self.berechne(v2)
        self.pruefe(v2)
        self.assertFalse(v2.mieterabrechnungen.filter(mietvertrag=self.v2).exists())
        plan = verbuchung.plane_verbuchung(v2, D2)
        eintrag = next(h for h in plan.hindernisse if h['code'] == 'bk_korrektur_vertrag_entfallen')
        self.assertEqual(eintrag['mietvertrag_id'], self.v2.pk)
        self.assertIn(self.v2.vertragsnummer, eintrag['meldung'])
        sollstellungen = MietSollstellung.objects.count()
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            self.verbuche(v2, D2)
        self.assertIn('bk_korrektur_vertrag_entfallen', self.codes(ctx.exception))
        self.assertEqual((MietSollstellung.objects.count(), self.status(v2), self.status(self.v1abr)), (sollstellungen, 'geprueft', 'verbucht'))   # nichts geschrieben
        vorschau = verbuchung.verbuchungsvorschau(v2, D2)
        self.assertIn('bk_korrektur_vertrag_entfallen', [h['code'] for h in vorschau['hindernisse']])

    def test_vorversion_nicht_mehr_verbucht_409_und_nichts_geschrieben(self):
        v2 = self.geprueft_v2(self.v1abr, '1500.00', '285.00')
        self.setze_fest(self.v1abr, 'storniert')
        sollstellungen = MietSollstellung.objects.count()
        with self.assertRaises(verbuchung.BKVorversionInaktiv) as ctx:
            self.verbuche(v2, D2)
        self.assertEqual(ctx.exception.fehlercode, 'vorversion_inaktiv')
        self.assertEqual((MietSollstellung.objects.count(), self.status(v2)), (sollstellungen, 'geprueft'))
        self.assertIn('vorversion_inaktiv', [h['code'] for h in verbuchung.plane_verbuchung(v2, D2).hindernisse])

    def test_vorversion_ersetzt_409(self):
        v2 = self.geprueft_v2(self.v1abr, '1500.00', '285.00')
        self.setze_fest(self.v1abr, 'ersetzt')
        with self.assertRaises(verbuchung.BKVorversionInaktiv):
            self.verbuche(v2, D2)

    def test_status_der_vorversion_kommt_aus_der_datenbank_nicht_aus_select_related(self):
        v2 = self.geprueft_v2(self.v1abr, '1500.00', '285.00')
        veraltet = MietBKAbrechnung.objects.select_related('ersetzt').get(pk=v2.pk)
        self.assertEqual(veraltet.ersetzt.status, 'verbucht')                       # zwischengespeicherter Stand
        self.setze_fest(self.v1abr, 'storniert')
        self.assertIn('vorversion_inaktiv', [h['code'] for h in verbuchung.plane_verbuchung(veraltet, D2).hindernisse])
        with self.assertRaises(verbuchung.BKVorversionInaktiv):
            verbuchung.verbuche_abrechnung(veraltet.pk, self.user, veraltet.vorschau_hash, D2)

    def test_nach_dem_verbuchen_der_korrektur_ist_die_vorversion_nicht_mehr_verbuchbar(self):
        v2 = self.verbuchte_v2(self.v1abr, datum=D2)
        with self.assertRaises(service.BKAbrechnungKonflikt) as ctx:
            self.verbuche(self.v1abr, D2)
        self.assertEqual(ctx.exception.fehlercode, 'status')
        self.assertEqual(self.status(v2), 'verbucht')

    def test_atomar_teilfehler_rollt_korrektur_und_ersetzt_zurueck(self):
        v2 = self.geprueft_v2(self.v1abr, '1500.00', '285.00')
        original = ss_service.lege_bk_nachzahlung_an
        aufrufe = []

        def zweiter_fehlt(*a, **kw):
            aufrufe.append(1)
            if len(aufrufe) == 2:
                raise ValidationError('Simulierter Fehler beim zweiten Mieter')
            return original(*a, **kw)

        anzahl = (MietSollstellung.objects.count(), Buchung.objects.count(), self.opos_stand())
        with mock.patch.object(ss_service, 'lege_bk_nachzahlung_an', side_effect=zweiter_fehlt):
            with self.assertRaises(ValidationError):
                self.verbuche(v2, D2)
        self.assertEqual(len(aufrufe), 2)
        self.assertEqual((MietSollstellung.objects.count(), Buchung.objects.count(), self.opos_stand()), anzahl)
        self.assertEqual((self.status(self.v1abr), self.status(v2)), ('verbucht', 'geprueft'))
        self.assertIsNone(self.mieter(v2, self.v1).sollstellung)


class EntfallenOhneBetragTest(KorrekturBasis):

    def test_entfallener_vertrag_ohne_verbuchten_betrag_ist_kein_hindernis(self):
        v1abr = self.verbuchte_v1('1400.00', '266.00', v2_alt='1666.00')              # V2-Vertrag: Ergebnis genau 0 (nichts verbucht)
        self.assertEqual(self.mieter(v1abr, self.v2).buchung_brutto, D('0.00'))
        Mietvertrag.objects.filter(pk=self.v2.pk).update(bk_umlage_modell='pauschale')
        self.heute.return_value = D2
        v2 = self.korrekturentwurf(v1abr, '1500.00', '285.00')
        self.berechne(v2)
        self.pruefe(v2)
        codes = [h['code'] for h in verbuchung.plane_verbuchung(v2, D2).hindernisse]
        self.assertNotIn('bk_korrektur_vertrag_entfallen', codes)
        self.verbuche(v2, D2)
        self.assertEqual(self.status(v2), 'verbucht')


class KorrekturFristTest(KorrekturSollBasis):
    """§ 556 Abs. 3 BGB gilt auch fuer die positive Differenz einer Korrektur: Frist 31.12.2028; der V2-Vertrag ist Wohnraum, der V1-Vertrag Gewerbe."""
    FRIST = date(2028, 12, 31)

    def setUp(self):
        super().setUp()
        self.wj29 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2029, beginn_monat=1, status='offen')
        kontenrahmen_miete_nachziehen(self.objekt)
        self.heute.return_value = date(2029, 1, 10)
        self.admin = get_user_model().objects.create_superuser('bk-admin-k', password='x')

    def test_positive_differenz_wohnraum_nach_frist_400(self):
        v2 = self.geprueft_v2(self.v1abr, '1500.00', '285.00')
        sollstellungen = MietSollstellung.objects.count()
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            self.verbuche(v2, date(2029, 1, 10))
        eintraege = [h for h in ctx.exception.hindernisse if h['code'] == 'frist_abgelaufen']
        self.assertEqual([h['mietvertrag_id'] for h in eintraege], [self.v2.pk])         # nur der Wohnraumvertrag, der Gewerbevertrag nur eine Warnung
        self.assertEqual((MietSollstellung.objects.count(), self.status(v2), self.status(self.v1abr)), (sollstellungen, 'geprueft', 'verbucht'))
        warn = [w['code'] for w in verbuchung.plane_verbuchung(v2, date(2029, 1, 10)).warnungen]
        self.assertIn('frist_abgelaufen_gewerbe', warn)

    def test_am_letzten_tag_der_frist_geht_es(self):
        self.heute.return_value = self.FRIST
        v2 = self.geprueft_v2(self.v1abr, '1500.00', '285.00')
        self.verbuche(v2, self.FRIST)
        self.assertEqual(self.status(v2), 'verbucht')

    def test_ausnahme_nur_superuser_mit_begruendung(self):
        v2 = self.geprueft_v2(self.v1abr, '1500.00', '285.00')
        with self.assertRaises(PermissionDenied):
            self.verbuche(v2, date(2029, 1, 10), frist_ausnahme_begruendung='Mieter hat Verlängerung zugesagt')
        v2 = MietBKAbrechnung.objects.get(pk=v2.pk)
        verbuchung.verbuche_abrechnung(v2.pk, self.admin, v2.vorschau_hash, date(2029, 1, 10), 'Mieter hat Verlängerung schriftlich zugesagt')
        v2.refresh_from_db()
        self.assertEqual((v2.status, v2.frist_ausnahme_von, v2.frist_ausnahme_begruendung), ('verbucht', self.admin, 'Mieter hat Verlängerung schriftlich zugesagt'))
        self.assertEqual(self.status(self.v1abr), 'ersetzt')
        self.assertEqual(self.mieter(v2, self.v2).sollstellung.summe_brutto, D('119.00'))

    def test_negative_differenz_nach_frist_erlaubt(self):
        v2 = self.geprueft_v2(self.v1abr, '1350.00', '256.50')
        self.verbuche(v2, date(2029, 1, 10))
        self.assertEqual(self.status(v2), 'verbucht')
        self.assertEqual(self.mieter(v2, self.v2).gutschrift.betrag, D('59.50'))
        self.assertEqual(self.mieter(v2, self.v1).gutschrift.betrag, D('59.50'))


class KorrekturSchalterTest(KorrekturSollBasis):

    def setUp(self):
        super().setUp()
        self.v2 = self.geprueft_v2(self.v1abr, '1500.00', '285.00')

    def nichts_veraendert(self):
        self.assertEqual((self.status(self.v1abr), self.status(self.v2), MietSollstellung.objects.count()), ('verbucht', 'geprueft', 2))

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=False, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_schalter_aus_409(self):
        with self.assertRaises(service.BKVerbuchungGesperrt) as ctx:
            self.verbuche(self.v2, D2)
        self.assertEqual(ctx.exception.fehlercode, 'schalter_aus')
        self.nichts_veraendert()

    def test_folgestellen_sperre_gilt_auch_fuer_die_korrektur(self):
        with mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            with self.assertRaises(service.BKVerbuchungGesperrt) as ctx:
                self.verbuche(self.v2, D2)
        self.assertEqual(ctx.exception.fehlercode, 'schalter_aus')
        self.nichts_veraendert()

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_ust_schalter_aus_409_bei_steuerpflichtiger_differenz(self):
        with self.assertRaises(service.BKVerbuchungGesperrt) as ctx:
            self.verbuche(self.v2, D2)
        self.assertEqual(ctx.exception.fehlercode, 'ust_schalter_aus')
        self.nichts_veraendert()

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=False, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_berechnen_pruefen_vorschau_und_neue_version_gehen_ohne_schalter(self):
        self.assertEqual(self.v2.status, 'geprueft')                                # (der Entwurf wurde im setUp noch mit Schalter berechnet; jetzt ohne)
        berechnung.nehme_pruefung_zurueck(self.v2, self.user)
        self.berechne(self.v2)
        self.pruefe(self.v2)
        vorschau = verbuchung.verbuchungsvorschau(self.v2, D2)
        self.assertFalse(vorschau['schalter']['frei'])
        self.assertTrue(vorschau['mieter'])


class KorrekturIdempotenzTest(KorrekturSollBasis):

    def test_zweiter_aufruf_mit_gleicher_pruefsumme_ist_idempotent(self):
        v2 = self.geprueft_v2(self.v1abr, '1500.00', '285.00')
        self.verbuche(v2, D2)
        anzahl = (MietSollstellung.objects.count(), Buchung.objects.count(), self.opos_stand())
        wieder = verbuchung.verbuche_abrechnung(v2.pk, self.user, v2.vorschau_hash, D2)
        self.assertEqual((wieder.status, wieder.pk), ('verbucht', v2.pk))
        self.assertEqual((MietSollstellung.objects.count(), Buchung.objects.count(), self.opos_stand()), anzahl)
        self.assertEqual(self.status(self.v1abr), 'ersetzt')

    def test_zweiter_aufruf_mit_anderer_pruefsumme_409(self):
        v2 = self.geprueft_v2(self.v1abr, '1500.00', '285.00')
        self.verbuche(v2, D2)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            verbuchung.verbuche_abrechnung(v2.pk, self.user, '0' * 64, D2)

    def test_hash_der_korrektur_enthaelt_die_vorversion(self):
        v2 = self.geprueft_v2(self.v1abr, '1500.00', '285.00')
        ergebnis = berechnung.berechne_ergebnis(v2)
        self.assertEqual(ergebnis.vorschau_hash, v2.vorschau_hash)
        self.assertEqual({str(k) for k in ergebnis.vorher}, {str(self.v1.pk), str(self.v2.pk)})
