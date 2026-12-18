"""Stufe 4f-8b: Zins (einzeln), Rueckzahlung, Phasenwechsel, Bestandsinvariante, Designbeispiel, Schalter, Isolation, K1/K2, F8 (WEG)."""
from datetime import date

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import Buchung, MietKaution, MietSollstellung
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_kaution_8b_hilfen import (
    JUNI, SEPT, Kaution8bBasis, Kaution8bSteuerfrei,
)
from apps.buchhaltung.tests.miet_kaution_hilfen import (
    FEB, JAN, MAERZ, KautionSchalterAusBasis, weg_objekt_mit_konten,
)


class ZinsTest(Kaution8bBasis):

    def setUp(self):
        super().setUp()
        self.k = self.kaution_mit_anlage()
        self.eingang(self.k, '1000.00', FEB, bank=self.bank18100)

    def test_buchungssatz_netto_ba049_kein_personenkonto_kein_steuerschluessel(self):
        b = self.zins(self.k, '12.34')
        buchung = Buchung.objects.get(miet_kaution_bewegung=b)
        self.assertEqual((b.typ, b.betrag, b.datum), ('zins', D('12.34'), JUNI))
        self.assertEqual((buchung.soll_konto.kontonummer, buchung.haben_konto.kontonummer, buchung.buchungsart.nr), ('18100', '1650', '049'))
        self.assertEqual((buchung.betrag, buchung.personenkonto_id, buchung.steuer_kz, buchung.status), (D('12.34'), None, '', 'festgeschrieben'))
        self.assertEqual(self.bestand_db(self.k), D('1012.34'))

    def test_mit_kontoumsatz_betrag_datum_vom_umsatz_und_kapest_info(self):
        ku = self.neuer_kontoumsatz('5.55', JUNI)
        b = ks.erfasse_zins(self.k, None, None, self.user, kontoumsatz=ku, kapest_info='KapESt einbehalten 1,46')
        ku.refresh_from_db()
        self.assertEqual((b.betrag, b.datum, b.kontoumsatz_id, b.kapest_info), (D('5.55'), JUNI, ku.pk, 'KapESt einbehalten 1,46'))
        self.assertEqual((ku.status, ku.buchung_id), ('verbucht', Buchung.objects.get(miet_kaution_bewegung=b).pk))

    def test_vorschau_schreibt_nichts_und_hash_pflicht_wenn_angegeben(self):
        n = self.zustand()
        vor = ks.vorschau_zins(self.k, D('3.00'), JUNI, bank_sachkonto=self.bank18100, ohne_kontoumsatz_grund='x')
        self.assertEqual(self.zustand(), n)
        self.assertTrue(vor['vorschau_hash'])
        with self.assertRaises(ks.MietKautionKonflikt):
            ks.erfasse_zins(self.k, D('3.00'), JUNI, self.user, bank_sachkonto=self.bank18100, ohne_kontoumsatz_grund='x',
                            vorschau_hash='veraltet')

    def test_nur_barkaution_mit_anlagekonto(self):
        k2 = self.neue_kaution('1200.00', mv=self.neuer_vertrag(option=False), raten=None)            # ohne Anlagekonto
        with self.assertRaisesMessage(ValidationError, 'Barkaution mit Anlagekonto'):
            self.zins(k2, '1.00')
        k3 = self.neue_kaution('1200.00', mv=self.neuer_vertrag(option=False), raten=None, anlageart='buergschaft')
        with self.assertRaisesMessage(ValidationError, 'Barkaution mit Anlagekonto'):
            self.zins(k3, '1.00')

    def test_nur_in_phase_laufend_oder_abrechnung(self):
        self.abrechnung(self.k)
        self.zins(self.k, '1.00')                                                                      # abrechnung erlaubt
        self.rueckzahlung(self.k, '1001.00')                                                           # Vollrueckzahlung -> abgeschlossen
        self.k.refresh_from_db()
        self.assertEqual(self.k.phase, 'abgeschlossen')
        with self.assertRaisesMessage(ValidationError, 'laufenden Mietverhältnis oder in der Abrechnungsphase'):
            self.zins(self.k, '1.00')

    def test_betrag_muss_positiv_sein_und_nicht_in_der_zukunft(self):
        with self.assertRaises(ValidationError):
            self.zins(self.k, '0.00')
        with self.assertRaises(ValidationError):
            self.zins(self.k, '-1.00')
        with self.assertRaisesMessage(ValidationError, 'Zukunft'):
            self.zins(self.k, '1.00', datum=date(2027, 12, 16))

    def test_ohne_kontoumsatz_braucht_grund(self):
        with self.assertRaises(ValidationError):
            ks.erfasse_zins(self.k, D('1.00'), JUNI, self.user, bank_sachkonto=self.bank18100)

    def test_storno_zins_gegenbuchung_und_bestand(self):
        b = self.zins(self.k, '12.34')
        s = self.storno(b)
        self.assertEqual((s.typ, s.betrag, s.storno_von_id), ('storno', D('-12.34'), b.pk))
        self.assertEqual(self.bestand_db(self.k), D('1000.00'))
        self.assertEqual(self.hauptbuch_1650(), D('1000.00'))
        b.refresh_from_db()
        self.assertIsNotNone(b.storniert_am)

    def test_storno_zins_mit_kontoumsatz_gibt_umsatz_frei(self):
        ku = self.neuer_kontoumsatz('5.55', JUNI)
        b = ks.erfasse_zins(self.k, None, None, self.user, kontoumsatz=ku)
        self.storno(b)
        ku.refresh_from_db()
        self.assertNotEqual(ku.status, 'verbucht')
        self.assertIsNone(ku.buchung_id)

    def test_zinsen_kumuliert_nach_storno_und_liste(self):
        self.zins(self.k, '10.00', JAN.replace(month=5))
        b = self.zins(self.k, '2.50', JUNI)
        self.assertEqual(ks.zinsen_kumuliert(self.k), D('12.50'))
        self.storno(b)
        self.assertEqual(ks.zinsen_kumuliert(self.k), D('10.00'))
        liste = ks.kautionsliste(self.objekt, date(2027, 12, 31))
        zeile = next(z for z in liste['kautionen'] if z['kaution_id'] == self.k.pk)
        self.assertEqual((zeile['zinsen_kumuliert'], liste['summen']['zinsen']), (D('10.00'), D('10.00')))
        self.assertIn('Zinsen kumuliert', ks.kautionsliste_csv(liste))
        # Stichtag vor der Gutschrift: noch keine Zinsen
        frueh = ks.kautionsliste(self.objekt, date(2027, 4, 1))
        self.assertEqual(frueh['summen']['zinsen'], D('0.00'))


class RueckzahlungTest(Kaution8bBasis):

    def setUp(self):
        super().setUp()
        self.k = self.kaution_mit_anlage()
        self.eingang(self.k, '3000.00', FEB, bank=self.bank18100)

    def test_teilrueckzahlung_buchungssatz_ba057(self):
        b = self.rueckzahlung(self.k, '500.00')
        buchung = Buchung.objects.get(miet_kaution_bewegung=b)
        self.assertEqual((b.typ, b.betrag), ('rueckzahlung', D('-500.00')))
        self.assertEqual((buchung.soll_konto.kontonummer, buchung.haben_konto.kontonummer, buchung.buchungsart.nr), ('1650', '18100', '057'))
        self.assertEqual((buchung.betrag, buchung.personenkonto_id, buchung.steuer_kz), (D('500.00'), None, ''))
        self.assertEqual(self.bestand_db(self.k), D('2500.00'))
        self.k.refresh_from_db()
        self.assertEqual(self.k.phase, 'laufend')

    def test_mehr_als_bestand_abgelehnt_nichts_gebucht(self):
        n = self.zustand()
        with self.assertRaisesMessage(ValidationError, 'übersteigt den Kautionsbestand'):
            self.rueckzahlung(self.k, '3000.01')
        self.assertEqual(self.zustand(), n)

    def test_bestand_nie_negativ_auch_rueckwirkend(self):
        """Eine Rueckzahlung mit frueherem Datum darf den Bestandsverlauf nirgends unter 0 druecken."""
        k2 = self.kaution_mit_anlage('1000.00', mv=self.neuer_vertrag(option=False))
        self.eingang(k2, '1000.00', MAERZ, bank=self.bank18100)
        with self.assertRaises(ValidationError):
            self.rueckzahlung(k2, '500.00', datum=FEB)                                                # vor dem Eingang
        self.assertEqual(self.bestand_db(k2), D('1000.00'))

    def test_vollrueckzahlung_in_abrechnung_schliesst_ab(self):
        self.abrechnung(self.k)
        self.rueckzahlung(self.k, '3000.00')
        self.k.refresh_from_db()
        self.assertEqual((self.k.phase, self.bestand_db(self.k)), ('abgeschlossen', D('0.00')))

    def test_vollrueckzahlung_in_laufend_schliesst_nicht_ab(self):
        self.rueckzahlung(self.k, '3000.00')
        self.k.refresh_from_db()
        self.assertEqual(self.k.phase, 'laufend')

    def test_teilrueckzahlung_in_abrechnung_schliesst_nicht_ab(self):
        self.abrechnung(self.k)
        self.rueckzahlung(self.k, '1000.00')
        self.k.refresh_from_db()
        self.assertEqual(self.k.phase, 'abrechnung')

    def test_abgeschlossen_keine_rueckzahlung(self):
        self.abrechnung(self.k)
        self.rueckzahlung(self.k, '3000.00')
        with self.assertRaisesMessage(ValidationError, 'abgeschlossen'):
            self.rueckzahlung(self.k, '1.00')

    def test_mit_kontoumsatz_ausgang_betrag_vom_umsatz(self):
        ku = self.neuer_kontoumsatz('-700.00', JUNI)
        b = ks.erfasse_rueckzahlung(self.k, None, None, self.user, kontoumsatz=ku)
        ku.refresh_from_db()
        self.assertEqual((b.betrag, b.kontoumsatz_id, ku.status), (D('-700.00'), ku.pk, 'verbucht'))

    def test_eingang_als_rueckzahlung_abgelehnt(self):
        ku = self.neuer_kontoumsatz('700.00', JUNI)
        with self.assertRaises(ValidationError):
            ks.erfasse_rueckzahlung(self.k, None, None, self.user, kontoumsatz=ku)
        ku.refresh_from_db()
        self.assertNotEqual(ku.status, 'verbucht')

    def test_ohne_kontoumsatz_ohne_grund_abgelehnt(self):
        with self.assertRaises(ValidationError):
            ks.erfasse_rueckzahlung(self.k, D('10.00'), SEPT, self.user, bank_sachkonto=self.bank18100)

    def test_storno_rueckzahlung_stellt_bestand_wieder_her_und_oeffnet_phase_wieder(self):
        self.abrechnung(self.k)
        b = self.rueckzahlung(self.k, '3000.00')
        self.storno(b)
        self.k.refresh_from_db()
        self.assertEqual((self.bestand_db(self.k), self.k.phase), (D('3000.00'), 'abrechnung'))
        self.assertEqual(self.hauptbuch_1650(), D('3000.00'))

    def test_vorschau_hinweis_vollrueckzahlung_und_schreibt_nichts(self):
        n = self.zustand()
        vor = ks.vorschau_rueckzahlung(self.k, D('3000.00'), SEPT, bank_sachkonto=self.bank18100, ohne_kontoumsatz_grund='x')
        self.assertEqual(self.zustand(), n)
        self.assertTrue(any('Vollrückzahlung' in h for h in vor['hinweise']), vor['hinweise'])


class PhaseTest(Kaution8bBasis):

    def setUp(self):
        super().setUp()
        self.k = self.kaution_mit_anlage()
        self.eingang(self.k, '1000.00', FEB, bank=self.bank18100)

    def phase(self):
        self.k.refresh_from_db()
        return self.k.phase

    def test_laufend_abrechnung_und_zurueck(self):
        ks.wechsle_phase(self.k, 'abrechnung', self.user)
        self.assertEqual(self.phase(), 'abrechnung')
        ks.wechsle_phase(self.k, 'laufend', self.user)
        self.assertEqual(self.phase(), 'laufend')

    def test_zurueck_nach_laufend_nicht_mit_aktiver_rueckzahlung(self):
        ks.wechsle_phase(self.k, 'abrechnung', self.user)
        b = self.rueckzahlung(self.k, '100.00')
        with self.assertRaises(ValidationError):
            ks.wechsle_phase(self.k, 'laufend', self.user)
        self.storno(b)
        ks.wechsle_phase(self.k, 'laufend', self.user)
        self.assertEqual(self.phase(), 'laufend')

    def test_abgeschlossen_nur_mit_bestand_null(self):
        ks.wechsle_phase(self.k, 'abrechnung', self.user)
        with self.assertRaises(ValidationError):
            ks.wechsle_phase(self.k, 'abgeschlossen', self.user)
        self.rueckzahlung(self.k, '1000.00')
        self.assertEqual(self.phase(), 'abgeschlossen')

    def test_laufend_nicht_direkt_abgeschlossen(self):
        with self.assertRaises(ValidationError):
            ks.wechsle_phase(self.k, 'abgeschlossen', self.user)

    def test_unbekannte_phase_und_gleiche_phase(self):
        with self.assertRaises(ValidationError):
            ks.wechsle_phase(self.k, 'quatsch', self.user)
        with self.assertRaises(ValidationError):
            ks.wechsle_phase(self.k, 'laufend', self.user)

    def test_phasenwechsel_schreibt_keine_buchung(self):
        n = Buchung.objects.count()
        ks.wechsle_phase(self.k, 'abrechnung', self.user)
        self.assertEqual(Buchung.objects.count(), n)

    def test_hinweis_bei_beendetem_vertrag(self):
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.filter(pk=self.mv.pk).update(status='beendet', ende=date(2027, 6, 30))
        k = MietKaution.objects.get(pk=self.k.pk)
        codes = [h['code'] for h in ks.phasen_hinweise(k)]
        self.assertEqual(codes, ['abrechnung_vorschlagen', 'bestand_nach_vertragsende'])
        ks.wechsle_phase(k, 'abrechnung', self.user)
        self.assertEqual(ks.phasen_hinweise(MietKaution.objects.get(pk=self.k.pk)), [])


class DesignbeispielTest(Kaution8bSteuerfrei):
    """3000 in 3 Raten, Zins 12,34, Verrechnung 800, Rueckzahlung 2212,34 -> Bestand 0, Phase abgeschlossen."""

    def test_vollstaendiger_lebenslauf(self):
        k = self.kaution_mit_anlage('3000.00', raten=ks.VORSCHLAG)
        self.assertEqual(k.raten.count(), 3)
        for datum in (JAN, FEB, MAERZ):
            self.eingang(k, '1000.00', datum, bank=self.bank18100)
        self.assertEqual(self.bestand_db(k), D('3000.00'))
        self.zins(k, '12.34', date(2027, 5, 15))
        self.assertEqual(self.bestand_db(k), D('3012.34'))
        for periode in (date(2027, 4, 1), date(2027, 5, 1)):
            self.sollstellung(periode)
        self.abrechnung(k)
        v = self.verrechne(k, '800.00', JUNI)
        self.assertEqual((v.typ, v.betrag), ('verrechnung', D('-800.00')))
        self.assertEqual(self.bestand_db(k), D('2212.34'))
        r = self.rueckzahlung(k, '2212.34')
        self.assertEqual(r.betrag, D('-2212.34'))
        k.refresh_from_db()
        self.assertEqual((self.bestand_db(k), k.phase), (D('0.00'), 'abgeschlossen'))
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual((a['k1']['status'], a['k1']['abweichung']), ('ok', D('0.00')))
        self.assertEqual(self.hauptbuch_1650(), D('0.00'))
        self.assertEqual(ks.zinsen_kumuliert(k), D('12.34'))


class SchalterAusTest(KautionSchalterAusBasis):
    """Schalter aus: alle neuen schreibenden Service-Pfade blockiert, nichts geschrieben."""

    def test_alle_schreibenden_8b_pfade_blockiert(self):
        from apps.buchhaltung.services import miet_kaution_split_service as split
        from apps.buchhaltung.services import miet_kaution_verrechnung_service as vs
        from apps.buchhaltung.services import miet_kaution_zins_service as zs
        k = self.neue_kaution('3000.00', anlage_bank_sachkonto=self.konto('18100'))
        self.eingang(k, '1000.00', FEB, bank=self.konto('18100'))
        ku = self.neuer_kontoumsatz('50.00', MAERZ)
        n = self.zustand()
        aufrufe = [
            lambda: ks.erfasse_zins(k, D('1.00'), MAERZ, self.user, bank_sachkonto=self.konto('18100'), ohne_kontoumsatz_grund='x'),
            lambda: ks.erfasse_rueckzahlung(k, D('1.00'), MAERZ, self.user, bank_sachkonto=self.konto('18100'), ohne_kontoumsatz_grund='x'),
            lambda: ks.wechsle_phase(k, 'abrechnung', self.user),
            lambda: vs.erfasse_verrechnung(k, D('1.00'), MAERZ, self.user, vorschau_hash='x', bestaetigt=True),
            lambda: zs.erfasse_zins_verteilung(ku, JAN, MAERZ, self.user, vorschau_hash='x', bestaetigt=True),
            lambda: split.erfasse_split(k, ku, D('10.00'), self.user, vorschau_hash='x'),
        ]
        for aufruf in aufrufe:
            with self.subTest(aufruf=aufruf), self.assertRaises(ValidationError):
                aufruf()
        self.assertEqual(self.zustand(), n)
        k.refresh_from_db()
        self.assertEqual(k.phase, 'laufend')


class IsolationTest(Kaution8bBasis):
    """Zins und Rueckzahlung beruehren Mietsaldo, Mahnwesen und OP-Liste nicht."""

    def test_mietsaldo_op_und_sollstellungen_unveraendert(self):
        from apps.buchhaltung.services.miet_op_service import offene_posten_miete
        k = self.kaution_mit_anlage()
        self.eingang(k, '1000.00', FEB, bank=self.bank18100)
        ss = self.sollstellung(FEB)
        stichtag = date(2027, 6, 30)

        def momentaufnahme():
            erg = offene_posten_miete(self.objekt, stichtag)
            return (
                [(p['opos_nr'], p['rest']) for p in erg['posten']], erg['summe_gesamt'], self.pk_saldo(),
                list(MietSollstellung.objects.filter(mietvertrag=self.mv).values_list('pk', 'ist_betrag', 'status_cached')),
            )

        vorher = momentaufnahme()
        self.zins(k, '12.34')
        b = self.rueckzahlung(k, '100.00')
        self.storno(b)
        self.assertEqual(momentaufnahme(), vorher)
        ss.refresh_from_db()
        self.assertEqual(ss.ist_betrag, D('0.00'))


class AbstimmungNachAllenTypenTest(Kaution8bSteuerfrei):

    def test_k1_k2_nach_zins_verrechnung_rueckzahlung_und_storno(self):
        k = self.kaution_mit_anlage('3000.00')
        self.eingang(k, '3000.00', FEB, bank=self.bank18100)
        self.zins(k, '10.00')
        self.sollstellung(MAERZ)
        self.abrechnung(k)
        v = self.verrechne(k, '500.00')
        r = self.rueckzahlung(k, '1000.00')
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual((a['k1']['status'], a['k1']['hauptbuch_1650'], a['k1']['nebenbuch_summe']), ('ok', D('1510.00'), D('1510.00')))
        self.storno(r)
        self.storno(v)
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual((a['k1']['status'], a['k1']['hauptbuch_1650']), ('ok', D('3010.00')))
        self.assertEqual(self.bestand_db(k), D('3010.00'))

    def test_k2_zeigt_verrechnung_als_hinweis_bis_zum_bankuebertrag(self):
        k = self.kaution_mit_anlage('3000.00')
        self.eingang(k, '1000.00', FEB, bank=self.bank18100)
        self.sollstellung(MAERZ)
        self.abrechnung(k)
        self.verrechne(k, '400.00')
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual(a['k1']['status'], 'ok')
        self.assertEqual((a['k2']['status'], a['k2']['abweichung']), ('hinweis', D('400.00')))        # Bankkonto 1000, Bestand 600


class WegCharakterisierungTest(Kaution8bBasis):
    """F8: 1650 ist im WEG ein normales Sachkonto; die 8b-Typen aendern daran nichts (Netz greift nicht, nichts wird umgeleitet)."""

    def test_weg_objekt_1650_bleibt_frei_buchbar(self):
        objekt, wj = weg_objekt_mit_konten()
        from apps.konten.models import Konto
        bank = Konto.objects.get(wirtschaftsjahr=wj, kontonummer='18000')
        k1650 = Konto.objects.get(wirtschaftsjahr=wj, kontonummer='1650')
        ba = self.ba('048')
        b = Buchung.objects.create(
            objekt=objekt, buchungsart=ba, betrag=D('10.00'), soll_konto=bank, haben_konto=k1650, buchungsdatum=JAN, wirtschaftsjahr=wj,
            status='festgeschrieben',
        )
        self.assertIsNone(b.miet_kaution_bewegung_id)
        b2 = Buchung.objects.create(
            objekt=objekt, buchungsart=self.ba('057'), betrag=D('5.00'), soll_konto=k1650, haben_konto=bank, buchungsdatum=JAN,
            wirtschaftsjahr=wj, status='festgeschrieben',
        )
        self.assertIsNone(b2.miet_kaution_bewegung_id)
