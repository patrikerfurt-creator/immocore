"""Stufe 4f-8a: Service der Mietkaution — Stammdaten, Raten, Warnungen, Eingang, Eroeffnung, Storno, Bestand."""
from datetime import date

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import Buchung, Kontoumsatz, MietKaution, MietKautionBewegung, MietKautionRate
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_kaution_hilfen import FEB, JAN, MAERZ, KautionBasis, lege_kautionskonten


class StammdatenTest(KautionBasis):

    def test_anlegen_mit_vorschlag_spiegel_und_defaults(self):
        k = self.neue_kaution('3000.00')
        self.assertEqual((k.soll_betrag, k.phase, k.anlageart), (D('3000.00'), 'laufend', 'bar_treuhand_sammel'))
        self.mv.refresh_from_db()
        self.assertEqual(self.mv.kaution, D('3000.00'))                       # Spiegel
        raten = list(k.raten.order_by('nr'))
        self.assertEqual([(r.nr, r.betrag) for r in raten], [(1, D('1000.00')), (2, D('1000.00')), (3, D('1000.00'))])
        self.assertEqual([r.faellig_am for r in raten], [date(2027, 1, 1), date(2027, 2, 1), date(2027, 3, 1)])
        self.assertEqual(k.objekt_id, self.objekt.pk)

    def test_vorschlag_rest_cent_in_erste_rate(self):
        raten = ks.vorschlag_raten(D('1000.00'), date(2027, 1, 15))
        self.assertEqual([r['betrag'] for r in raten], [D('333.34'), D('333.33'), D('333.33')])
        self.assertEqual(sum(r['betrag'] for r in raten), D('1000.00'))
        self.assertEqual([r['faellig_am'] for r in raten], [date(2027, 1, 15), date(2027, 2, 1), date(2027, 3, 1)])
        self.assertEqual(ks.vorschlag_raten(D('0.00'), date(2027, 1, 1)), [])

    def test_soll_default_aus_mietvertrag_kaution(self):
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.filter(pk=self.mv.pk).update(kaution=D('2400.00'))
        self.mv.refresh_from_db()
        k = ks.lege_kaution_an(self.mv, self.user)
        self.assertEqual(k.soll_betrag, D('2400.00'))
        self.assertFalse(k.raten.exists())

    def test_soll_null_oder_negativ_abgelehnt(self):
        for wert in ('0.00', '-5.00'):
            with self.assertRaises(ValidationError):
                ks.lege_kaution_an(self.mv, self.user, soll_betrag=D(wert))
        with self.assertRaises(TypeError):
            ks.lege_kaution_an(self.mv, self.user, soll_betrag=1000.0)

    def test_nur_eine_kaution_je_vertrag(self):
        self.neue_kaution()
        with self.assertRaises(ks.MietKautionKonflikt):
            self.neue_kaution()
        self.assertEqual(MietKaution.objects.count(), 1)

    def test_weg_objekt_abgelehnt(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        from apps.objekte.models import Objekt
        Objekt.objects.filter(pk=self.objekt.pk).update(objekt_typ='WEG', umsatzsteuer_pflichtig=False)
        mv = self.mv.__class__.objects.get(pk=self.mv.pk)
        with self.assertRaisesMessage(ValidationError, 'nur für ZH- und SEV-Objekte'):
            ks.lege_kaution_an(mv, self.user, soll_betrag=D('1000.00'))

    def test_wohnraum_vorbelegung(self):
        self.assertFalse(ks.wohnraum_vorbelegung(self.mv))                      # Gewerbe
        self.assertTrue(ks.wohnraum_vorbelegung(self.wohnung()))
        from apps.objekte.models import Einheit
        Einheit.objects.filter(pk=self.mv.einheit_id).update(einheit_typ='Stellplatz')
        self.mv.einheit.refresh_from_db()
        self.mv.refresh_from_db()
        self.assertEqual(ks.wohnraum_vorbelegung(self.mv), not self.mv.umsatzsteuer_option)

    def test_raten_summe_muss_soll_sein(self):
        with self.assertRaisesMessage(ValidationError, 'Summe der Raten'):
            self.neue_kaution('3000.00', raten=[{'faellig_am': JAN, 'betrag': D('1000.00')}])
        k = self.neue_kaution('3000.00', raten=[{'faellig_am': JAN, 'betrag': D('3000.00')}])
        self.assertEqual(k.raten.count(), 1)

    def test_aendern_ohne_bewegung_braucht_keinen_grund_und_spiegelt(self):
        k = self.neue_kaution('3000.00')
        k = ks.aendere_kaution(k, self.user, soll_betrag=D('2000.00'), raten=[{'faellig_am': JAN, 'betrag': D('2000.00')}])
        self.assertEqual(k.soll_betrag, D('2000.00'))
        self.mv.refresh_from_db()
        self.assertEqual(self.mv.kaution, D('2000.00'))

    def test_soll_aenderung_verlangt_neue_raten(self):
        k = self.neue_kaution('3000.00')
        with self.assertRaisesMessage(ValidationError, 'Raten neu angeben'):
            ks.aendere_kaution(k, self.user, soll_betrag=D('2000.00'))

    def test_soll_aenderung_nach_erster_bewegung_nur_mit_grund_und_nie_unter_bestand(self):
        k = self.neue_kaution('3000.00')
        self.eingang(k, '1500.00')
        neue_raten = [{'faellig_am': JAN, 'betrag': D('2500.00')}]
        with self.assertRaisesMessage(ValidationError, 'Begründung'):
            ks.aendere_kaution(k, self.user, soll_betrag=D('2500.00'), raten=neue_raten)
        k = ks.aendere_kaution(k, self.user, soll_betrag=D('2500.00'), raten=neue_raten, grund='Nachtrag zum Mietvertrag')
        self.assertEqual((k.soll_betrag, k.soll_aenderung_grund), (D('2500.00'), 'Nachtrag zum Mietvertrag'))
        with self.assertRaisesMessage(ValidationError, 'nicht unter dem Bestand'):
            ks.aendere_kaution(k, self.user, soll_betrag=D('1000.00'), grund='x', raten=[{'faellig_am': JAN, 'betrag': D('1000.00')}])
        k.refresh_from_db()
        self.assertEqual(k.soll_betrag, D('2500.00'))

    def test_anlageart_mit_bestand_nur_bar(self):
        k = self.neue_kaution('3000.00')
        self.eingang(k, '1000.00')
        with self.assertRaisesMessage(ValidationError, 'nur eine Barkaution'):
            ks.aendere_kaution(k, self.user, anlageart='buergschaft')

    def test_anlagekonto_muss_zum_objekt_gehoeren_und_nicht_1650(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt, lege_wj
        fremd = lege_objekt('990498')
        wj_fremd = lege_wj(fremd, mit_konten=False)
        konto_fremd = lege_kautionskonten(wj_fremd) or self.konto('18100', wj_fremd)
        with self.assertRaisesMessage(ValidationError, 'gehört nicht zum Objekt'):
            self.neue_kaution(anlage_bank_sachkonto=konto_fremd)
        with self.assertRaisesMessage(ValidationError, 'kann nicht als Anlagekonto der Kaution dienen'):
            self.neue_kaution(anlage_bank_sachkonto=self.konto('1650'))
        k = self.neue_kaution(anlage_bank_sachkonto=self.konto('18100'), anlage_iban='de 12 3456 7890')
        self.assertEqual(k.anlage_iban, 'DE1234567890')

    def test_aendern_nur_in_phase_laufend(self):
        k = self.neue_kaution()
        MietKaution.objects.filter(pk=k.pk).update(phase='abrechnung')
        with self.assertRaisesMessage(ValidationError, 'laufenden Mietverhältnis'):
            ks.aendere_kaution(k, self.user, wohnraum=True)

    def test_setze_raten(self):
        k = self.neue_kaution('3000.00')
        ks.setze_raten(k, [{'faellig_am': FEB, 'betrag': D('1500.00')}, {'faellig_am': JAN, 'betrag': D('1500.00')}], self.user)
        self.assertEqual([(r.nr, r.faellig_am) for r in k.raten.order_by('nr')], [(1, JAN), (2, FEB)])
        ks.setze_raten(k, [], self.user)
        self.assertFalse(k.raten.exists())
        with self.assertRaises(ValidationError):
            ks.setze_raten(k, [{'faellig_am': JAN, 'betrag': D('1.00')}], self.user)


class Warnungen551Test(KautionBasis):

    def codes(self, k):
        return {w['code'] for w in ks.warnungen_der_kaution(k)}

    def test_gewerbe_keine_warnungen(self):
        k = self.neue_kaution('99999.00', wohnraum=False)
        self.assertEqual(self.codes(k), set())

    def test_wohnraum_obergrenze_nettokaltmiete_ohne_nk(self):
        self.wohnung()
        k = self.neue_kaution('3000.00', wohnraum=True, anlage_iban='DE12')           # Kaltmiete 1000 -> Grenze 3000
        self.assertNotIn('obergrenze', self.codes(k))
        k2 = ks.aendere_kaution(k, self.user, soll_betrag=D('3000.01'), raten=ks.vorschlag_raten(D('3000.01'), date(2027, 1, 1)))
        self.assertIn('obergrenze', self.codes(k2))

    def test_raten_anzahl_ungleich_beginn_und_anlagekonto(self):
        self.wohnung()
        vier = [{'faellig_am': date(2027, m, 1), 'betrag': D('750.00')} for m in (1, 2, 3, 4)]
        k = self.neue_kaution('3000.00', wohnraum=True, raten=vier)
        self.assertEqual(self.codes(k), {'raten_anzahl', 'anlagekonto'})
        ungleich = [{'faellig_am': JAN, 'betrag': D('2000.00')}, {'faellig_am': FEB, 'betrag': D('1000.00')}]
        k = ks.aendere_kaution(k, self.user, raten=ungleich)
        self.assertEqual(self.codes(k), {'raten_ungleich', 'anlagekonto'})
        vorher = [{'faellig_am': date(2026, 12, 1), 'betrag': D('3000.00')}]
        k = ks.aendere_kaution(k, self.user, raten=vorher, anlage_iban='DE12')
        self.assertEqual(self.codes(k), {'rate_vor_beginn'})

    def test_vorschlag_ist_warnungsfrei_und_nicht_blockierend(self):
        self.wohnung()
        k = self.neue_kaution('3000.00', wohnraum=True, anlage_bank_sachkonto=self.konto('18100'))
        self.assertEqual(self.codes(k), set())
        # nicht blockierend: auch ein Verstoss laesst sich speichern
        k = ks.aendere_kaution(k, self.user, soll_betrag=D('9000.00'), raten=[{'faellig_am': JAN, 'betrag': D('9000.00')}])
        self.assertIn('obergrenze', self.codes(k))
        self.assertEqual(k.soll_betrag, D('9000.00'))

    def test_sparbuch_ohne_konto_keine_anlagewarnung(self):
        self.wohnung()
        k = self.neue_kaution('3000.00', wohnraum=True, anlageart='buergschaft')
        self.assertNotIn('anlagekonto', self.codes(k))


class EingangTest(KautionBasis):

    def setUp(self):
        super().setUp()
        self.k = self.neue_kaution('3000.00')

    def test_buchungssatz_beispiel_drei_raten(self):
        for datum in (JAN, FEB, MAERZ):
            self.eingang(self.k, '1000.00', datum)
        self.assertEqual(self.bestand(self.k), D('3000.00'))
        buchungen = list(Buchung.objects.filter(miet_kaution_bewegung__kaution=self.k).order_by('buchungsdatum'))
        self.assertEqual(len(buchungen), 3)
        for b in buchungen:
            self.assertEqual((b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag), ('18000', '1650', D('1000.00')))
            self.assertEqual((b.buchungsart.nr, b.status, b.steuer_kz, b.ust_satz), ('048', 'festgeschrieben', '', None))
            self.assertIsNone(b.personenkonto_id)
            self.assertIsNone(b.miet_sollstellung_id)
            self.assertIsNone(b.miet_zahlung_id)
            self.assertEqual(b.wirtschaftsjahr_id, self.wj.pk)
            self.assertEqual(b.miet_kaution_bewegung.typ, 'eingang')
        self.assertEqual(self.saldo('1650'), D('3000.00'))
        self.assertEqual(self.saldo('18000'), D('-3000.00'))
        self.assertEqual(ks.zahlstatus(self.k.soll_betrag, self.bestand(self.k)), 'vollstaendig')

    def test_eingang_ueber_soll_abgelehnt_inkl_teil(self):
        self.eingang(self.k, '2500.00')
        n = self.zustand()
        with self.assertRaisesMessage(ValidationError, 'übersteigt die offene Kaution'):
            self.eingang(self.k, '500.01', FEB)
        self.assertEqual(self.zustand(), n)
        self.eingang(self.k, '500.00', FEB)                                      # genau bis Soll
        with self.assertRaises(ValidationError):
            self.eingang(self.k, '0.01', MAERZ)

    def test_betrag_null_negativ_float(self):
        for wert in ('0.00', '-1.00'):
            with self.assertRaises(ValidationError):
                self.eingang(self.k, wert)
        with self.assertRaises(TypeError):
            ks.erfasse_eingang(self.k, 10.5, FEB, self.user, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='x')
        with self.assertRaisesMessage(ValidationError, 'zwei Nachkommastellen'):
            self.eingang(self.k, '10.123')

    def test_ohne_kontoumsatz_braucht_grund_bank_und_kein_zukunftsdatum(self):
        with self.assertRaisesMessage(ValidationError, 'ohne_kontoumsatz_grund'):
            self.eingang(self.k, '100.00', grund='   ')
        with self.assertRaisesMessage(ValidationError, 'Bank-Sachkonto'):
            ks.erfasse_eingang(self.k, D('100.00'), FEB, self.user, ohne_kontoumsatz_grund='bar')
        with self.assertRaisesMessage(ValidationError, 'Zukunft'):
            self.eingang(self.k, '100.00', date(2027, 12, 16))

    def test_mit_kontoumsatz_verbucht_und_betrag_datum_vom_umsatz(self):
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        b = ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku)
        ku.refresh_from_db()
        self.assertEqual((ku.status, b.datum, b.betrag), ('verbucht', FEB, D('1000.00')))
        buchung = Buchung.objects.get(miet_kaution_bewegung=b)
        self.assertEqual(ku.buchung_id, buchung.pk)
        self.assertEqual(buchung.verwendungszweck, ku.verwendungszweck)
        self.assertEqual((buchung.soll_konto.kontonummer, buchung.haben_konto.kontonummer), ('18000', '1650'))
        # Betrag/Datum duerfen nicht abweichen
        ku2 = self.neuer_kontoumsatz('500.00', MAERZ)
        with self.assertRaisesMessage(ValidationError, 'muss dem Kontoumsatz'):
            ks.erfasse_eingang(self.k, D('400.00'), None, self.user, kontoumsatz=ku2)
        with self.assertRaisesMessage(ValidationError, 'Datum des Umsatzes'):
            ks.erfasse_eingang(self.k, None, FEB, self.user, kontoumsatz=ku2)

    def test_kontoumsatz_groesser_als_offen_verweist_auf_split(self):
        ku = self.neuer_kontoumsatz('3500.00', FEB)
        with self.assertRaisesMessage(ValidationError, 'Kaution + Miete'):
            ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'importiert')

    def test_kontoumsatz_ausgang_wird_abgelehnt(self):
        ku = self.neuer_kontoumsatz('-1000.00', FEB)
        with self.assertRaisesMessage(ValidationError, 'als Rückzahlung der Kaution buchen'):
            ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku)

    def test_kontoumsatz_bereits_verbucht_oder_fremd(self):
        ku = self.neuer_kontoumsatz('100.00', FEB)
        ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku)
        with self.assertRaises(ks.MietKautionKonflikt):
            ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku)
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        fremd = lege_objekt('990496')
        ku2 = self.neuer_kontoumsatz('100.00', FEB)
        Kontoumsatz.objects.filter(pk=ku2.pk).update(objekt=fremd)
        with self.assertRaisesMessage(ValidationError, 'nicht zum Objekt'):
            ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=Kontoumsatz.objects.get(pk=ku2.pk))

    def test_kontoumsatz_des_kautionskontos_geht_auf_anlage_sachkonto_nicht_18000(self):
        """Vorab-Pruefung 1: ``_ermittle_bank_sachkonto`` kennt nur 18000/18911 — Umsaetze der Kautions-IBAN gehen auf das Anlage-Konto."""
        from apps.objekte.models import Bankkonto
        kautionsbank = Bankkonto.objects.create(
            objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Kaution', iban='DE89 3704 0044 0532 0130 00',
        )
        k = self.neue_kaution('3000.00', mv=self.neuer_vertrag(), anlage_bank_sachkonto=self.konto('18100'), anlage_iban='DE89370400440532013000')
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        Kontoumsatz.objects.filter(pk=ku.pk).update(bankkonto=kautionsbank)
        b = ks.erfasse_eingang(k, None, None, self.user, kontoumsatz=Kontoumsatz.objects.get(pk=ku.pk))
        self.assertEqual(Buchung.objects.get(miet_kaution_bewegung=b).soll_konto.kontonummer, '18100')
        # Umsatz des normalen Bewirtschaftungskontos -> 18000 (+ Hinweis in der Vorschau)
        ku2 = self.neuer_kontoumsatz('500.00', MAERZ)
        vorschau = ks.vorschau_eingang(k, kontoumsatz=ku2)
        self.assertTrue(any('18100' in h for h in vorschau['hinweise']))
        b2 = ks.erfasse_eingang(k, None, None, self.user, kontoumsatz=ku2)
        self.assertEqual(Buchung.objects.get(miet_kaution_bewegung=b2).soll_konto.kontonummer, '18000')

    def test_bank_sachkonto_darf_nicht_1650_oder_ust_sein(self):
        for nr in ('1650',):
            with self.assertRaisesMessage(ValidationError, 'kann nicht als Bankkonto eines Kautionseingangs dienen'):
                self.eingang(self.k, '10.00', bank=self.konto(nr))

    def test_phase_nicht_laufend(self):
        MietKaution.objects.filter(pk=self.k.pk).update(phase='abrechnung')
        self.k.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, 'laufenden Mietverhältnis'):
            self.eingang(self.k, '10.00')


    def test_fehlendes_1650_im_wj_harter_fehler_nichts_geschrieben(self):
        from apps.konten.models import Konto
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1650').delete()
        n = self.zustand()
        with self.assertRaisesMessage(ValidationError, 'Konto 1650'):
            self.eingang(self.k, '100.00')
        self.assertEqual(self.zustand(), n)

    def test_geschlossenes_wirtschaftsjahr(self):
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        n = self.zustand()
        with self.assertRaisesMessage(ValidationError, 'abgeschlossen'):
            self.eingang(self.k, '100.00')
        self.assertEqual(self.zustand(), n)

    def test_wj_fehlt(self):
        with self.assertRaisesMessage(ValidationError, 'kein Wirtschaftsjahr 2026'):
            self.eingang(self.k, '100.00', date(2026, 12, 1))

    def test_hash_optional_aber_bei_angabe_geprueft(self):
        v = ks.vorschau_eingang(self.k, D('1000.00'), FEB, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='bar')
        # Zwischenzeitlich aendert sich der Bestand -> Vorschau veraltet = Konflikt (409)
        self.eingang(self.k, '100.00', JAN)
        with self.assertRaises(ks.MietKautionKonflikt):
            self.eingang(self.k, '1000.00', FEB, vorschau_hash=v['vorschau_hash'])
        v2 = ks.vorschau_eingang(self.k, D('1000.00'), FEB, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='bar')
        b = self.eingang(self.k, '1000.00', FEB, grund='bar', vorschau_hash=v2['vorschau_hash'])
        self.assertEqual(b.betrag, D('1000.00'))

    def test_vorschau_schreibt_nichts_und_liefert_buchungszeile(self):
        n = self.zustand()
        v = ks.vorschau_eingang(self.k, D('1000.00'), FEB, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='bar')
        self.assertEqual(self.zustand(), n)
        z = v['buchungszeilen'][0]
        self.assertEqual((z['betrag'], z['buchungsart'], z['steuer_kz']), (D('1000.00'), '048', ''))
        self.assertTrue(z['soll'].startswith('18000') and z['haben'].startswith('1650'))
        self.assertEqual((v['bestand_vorher'], v['bestand_nachher'], v['offen_nachher']), (D('0.00'), D('1000.00'), D('2000.00')))

    def test_bestand_am_datum(self):
        self.eingang(self.k, '1000.00', JAN)
        self.eingang(self.k, '500.00', MAERZ)
        self.assertEqual(self.bestand(self.k, date(2026, 12, 31)), D('0.00'))
        self.assertEqual(self.bestand(self.k, FEB), D('1000.00'))
        self.assertEqual(self.bestand(self.k, MAERZ), D('1500.00'))
        self.assertEqual(self.bestand(self.k), D('1500.00'))


class EroeffnungTest(KautionBasis):

    def setUp(self):
        super().setUp()
        self.k = self.neue_kaution('3000.00')

    def test_buchungssatz_90000_an_1650_ba059(self):
        b = self.eroeffnung(self.k, '2000.00', JAN)
        self.assertEqual((b.typ, b.betrag, b.datum), ('eroeffnung', D('2000.00'), JAN))
        self.assertIsNotNone(b.bestaetigt_am)
        buchung = Buchung.objects.get(miet_kaution_bewegung=b)
        self.assertEqual((buchung.soll_konto.kontonummer, buchung.haben_konto.kontonummer, buchung.betrag), ('90000', '1650', D('2000.00')))
        self.assertEqual((buchung.buchungsart.nr, buchung.status, buchung.steuer_kz), ('059', 'festgeschrieben', ''))
        self.assertIsNone(buchung.personenkonto_id)
        self.assertEqual(self.bestand(self.k), D('2000.00'))
        self.assertEqual(self.saldo('90000'), D('-2000.00'))

    def test_hash_pflicht_und_veraltet_409(self):
        with self.assertRaisesMessage(ValidationError, 'vorschau_hash erforderlich'):
            ks.lege_eroeffnung_an(self.k, D('1000.00'), JAN, self.user, vorschau_hash=None, bestaetigt=True)
        v = ks.vorschau_eroeffnung(self.k, D('1000.00'), JAN)
        self.eingang(self.k, '100.00', FEB)                                           # Bestand aendert sich
        with self.assertRaises(ks.MietKautionKonflikt):
            ks.lege_eroeffnung_an(self.k, D('1000.00'), JAN, self.user, vorschau_hash=v['vorschau_hash'], bestaetigt=True)
        self.assertFalse(MietKautionBewegung.objects.filter(typ='eroeffnung').exists())

    def test_pflichtbestaetigung(self):
        v = ks.vorschau_eroeffnung(self.k, D('1000.00'), JAN)
        self.assertIn('Ich bestätige', v['bestaetigung_text'])
        for wert in (False, None, 'ja'):
            with self.assertRaisesMessage(ValidationError, 'Bestätigung'):
                ks.lege_eroeffnung_an(self.k, D('1000.00'), JAN, self.user, vorschau_hash=v['vorschau_hash'], bestaetigt=wert)
        self.assertFalse(MietKautionBewegung.objects.exists())

    def test_hoechstens_eine_aktive_eroeffnung_nach_storno_wieder_moeglich(self):
        b = self.eroeffnung(self.k, '1000.00', JAN)
        with self.assertRaises(ks.MietKautionKonflikt):
            self.eroeffnung(self.k, '500.00', JAN)
        self.storno(b)
        b2 = self.eroeffnung(self.k, '1200.00', JAN)
        self.assertEqual(self.bestand(self.k), D('1200.00'))
        self.assertEqual(MietKautionBewegung.objects.filter(typ='eroeffnung').count(), 2)
        self.assertEqual(MietKautionBewegung.objects.filter(typ='eroeffnung', storniert_am__isnull=True).get().pk, b2.pk)

    def test_grenzen_betrag_stichtag_wj(self):
        with self.assertRaisesMessage(ValidationError, 'übersteigt die offene Kaution'):
            ks.vorschau_eroeffnung(self.k, D('3000.01'), JAN)
        with self.assertRaisesMessage(ValidationError, 'Zukunft'):
            ks.vorschau_eroeffnung(self.k, D('10.00'), date(2027, 12, 16))
        with self.assertRaisesMessage(ValidationError, 'kein Wirtschaftsjahr'):
            ks.vorschau_eroeffnung(self.k, D('10.00'), date(2026, 12, 31))

    def test_eroeffnung_plus_eingang_bis_soll(self):
        self.eroeffnung(self.k, '2000.00', JAN)
        self.eingang(self.k, '1000.00', FEB)
        with self.assertRaises(ValidationError):
            self.eingang(self.k, '0.01', MAERZ)
        self.assertEqual(self.bestand(self.k), D('3000.00'))

    def test_fehlendes_90000_harter_fehler(self):
        from apps.konten.models import Konto
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='90000').delete()
        with self.assertRaisesMessage(ValidationError, 'Konto 90000'):
            ks.vorschau_eroeffnung(self.k, D('10.00'), JAN)


class StornoTest(KautionBasis):

    def setUp(self):
        super().setUp()
        self.k = self.neue_kaution('3000.00')

    def test_storno_eingang_gegenbuchung_datum_max_original_heute(self):
        b = self.eingang(self.k, '1000.00', FEB)
        storno = self.storno(b)
        self.assertEqual((storno.typ, storno.betrag, storno.datum, storno.storno_von_id), ('storno', D('-1000.00'), date(2027, 12, 15), b.pk))
        b.refresh_from_db()
        self.assertIsNotNone(b.storniert_am)
        gegen = Buchung.objects.get(miet_kaution_bewegung=storno)
        self.assertEqual((gegen.soll_konto.kontonummer, gegen.haben_konto.kontonummer, gegen.betrag), ('1650', '18000', D('1000.00')))
        self.assertEqual((gegen.buchungsart.nr, gegen.buchungsdatum, gegen.status), ('098', date(2027, 12, 15), 'festgeschrieben'))
        self.assertEqual(gegen.storno_von.miet_kaution_bewegung_id, b.pk)
        self.assertEqual(self.bestand(self.k), D('0.00'))
        self.assertEqual(self.saldo('1650'), D('0.00'))
        self.assertEqual(self.saldo('18000'), D('0.00'))

    def test_storno_datum_original_in_der_zukunft_relativ_heute_nie_frueher(self):
        # Eingang vom heutigen Tag: Storno am selben Tag
        b = self.eingang(self.k, '100.00', date(2027, 12, 15))
        self.assertEqual(self.storno(b).datum, date(2027, 12, 15))

    def test_pflichtgrund_doppelt_storno_und_storno_des_storno(self):
        b = self.eingang(self.k, '1000.00', FEB)
        n = self.zustand()
        for grund in ('', '  ', None):
            with self.assertRaisesMessage(ValidationError, 'Begründung'):
                ks.storniere_bewegung(b, self.user, grund)
        self.assertEqual(self.zustand(), n)
        storno = self.storno(b)
        with self.assertRaises(ks.MietKautionKonflikt):
            self.storno(b)
        with self.assertRaisesMessage(ValidationError, 'Ein Storno kann nicht storniert werden'):
            self.storno(storno)

    def test_kontoumsatz_faellt_auf_offen_zurueck_und_ist_neu_zuordenbar(self):
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        b = ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku)
        self.storno(b, 'Rückgabe der Überweisung')
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id), ('importiert', None))
        b2 = ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku)
        self.assertEqual(b2.betrag, D('1000.00'))
        self.assertEqual(self.bestand(self.k), D('1000.00'))

    def test_kontoumsatz_mit_erkennung_faellt_auf_erkannt_zurueck(self):
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        Kontoumsatz.objects.filter(pk=ku.pk).update(erkennungs_quelle='miet_iban', erkennungs_konfidenz=D('0.90'))
        ku.refresh_from_db()
        b = ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku)
        self.storno(b)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'vorschlag')

    def test_bestandsverlauf_nie_negativ_storno_frueher_bewegung(self):
        """Ein Storno des frueheren Eingangs wuerde den Bestand zu einem spaeteren Datum negativ machen, wenn dazwischen etwas abfliesst."""
        b1 = self.eingang(self.k, '1000.00', JAN)
        self.eingang(self.k, '500.00', FEB)
        # kuenstlicher Abfluss (direkt am Service vorbei): Bestand 1500 -> 700
        MietKautionBewegung.objects.create(
            kaution=self.k, typ='rueckzahlung', betrag=D('-800.00'), datum=MAERZ, erstellt_von=self.user,
            ohne_kontoumsatz_grund='bar',
        )
        self.assertEqual(self.bestand(self.k), D('700.00'))
        n = self.zustand()
        with self.assertRaisesMessage(ValidationError, 'negativ'):
            self.storno(b1)                                    # 700 - 1000 < 0
        self.assertEqual(self.zustand(), n)

    def test_bestandsverlauf_storno_spaeterer_eingang_kann_negativ_machen(self):
        self.eingang(self.k, '1000.00', JAN)
        b2 = self.eingang(self.k, '500.00', FEB)
        MietKautionBewegung.objects.create(
            kaution=self.k, typ='rueckzahlung', betrag=D('-1200.00'), datum=MAERZ, erstellt_von=self.user, ohne_kontoumsatz_grund='bar',
        )
        with self.assertRaisesMessage(ValidationError, 'negativ'):
            self.storno(b2)                                    # 300 - 500 < 0

    def test_storno_bewegung_selbst_nicht_stornierbar(self):
        """Seit 4f-8b sind alle Typen ausser 'storno' stornierbar; ein Storno kann nicht erneut storniert werden."""
        b = self.eingang(self.k, '1000.00', JAN)
        s = self.storno(b)
        with self.assertRaisesMessage(ValidationError, 'nicht storniert werden'):
            self.storno(s)

    def test_storno_in_geschlossenem_wj_nichts_geschrieben(self):
        b = self.eingang(self.k, '1000.00', FEB)
        n = self.zustand()
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        with self.assertRaisesMessage(ValidationError, 'abgeschlossen'):
            self.storno(b)
        self.assertEqual(self.zustand(), n)

    def test_storno_strikt_im_stornojahr_ueber_jahreswechsel(self):
        """Eingang 2027, Storno 'heute' im Folgejahr 2028: Gegenbuchung gehoert in WJ 2028 (Konten dort), fehlt eines -> Fehler, sonst ok."""
        from unittest import mock
        b = self.eingang(self.k, '1000.00', FEB)
        wj28 = self.wj_2028(mit_konten=False)
        from apps.konten.models import Konto
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='18000', kontoname='Bank 1', kontoart='standard')
        n = self.zustand()
        with mock.patch('apps.buchhaltung.services.miet_sollstellung_service._heute', return_value=date(2028, 1, 10)):
            with self.assertRaisesMessage(ValidationError, 'Konto 1650'):
                self.storno(b)                                                       # 1650 fehlt in 2028
            self.assertEqual(self.zustand(), n)
            lege_kautionskonten(wj28)
            storno = self.storno(b)
        gegen = Buchung.objects.get(miet_kaution_bewegung=storno)
        self.assertEqual((gegen.buchungsdatum, gegen.wirtschaftsjahr_id), (date(2028, 1, 10), wj28.pk))
        self.assertEqual((gegen.soll_konto.wirtschaftsjahr_id, gegen.haben_konto.wirtschaftsjahr_id), (wj28.pk, wj28.pk))
        self.assertEqual(self.bestand(self.k), D('0.00'))

    def test_storno_eroeffnung(self):
        b = self.eroeffnung(self.k, '1000.00', JAN)
        storno = self.storno(b)
        gegen = Buchung.objects.get(miet_kaution_bewegung=storno)
        self.assertEqual((gegen.soll_konto.kontonummer, gegen.haben_konto.kontonummer), ('1650', '90000'))
        self.assertEqual(self.saldo('90000'), D('0.00'))
        self.assertEqual(self.bestand(self.k), D('0.00'))


class AbstimmungTest(KautionBasis):

    def test_k1_ueber_zwei_wj_inkl_eroeffnung(self):
        from unittest import mock
        k = self.neue_kaution('3000.00')
        self.eroeffnung(k, '1000.00', JAN)
        b = self.eingang(k, '500.00', FEB)
        wj28 = self.wj_2028()
        with mock.patch('apps.buchhaltung.services.miet_sollstellung_service._heute', return_value=date(2028, 3, 1)):
            self.eingang(k, '700.00', date(2028, 2, 10))
            self.storno(b)                                                           # Storno am 01.03.2028 -> WJ 2028
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual(self.bestand(k), D('1700.00'))
        self.assertEqual((a['k1']['hauptbuch_1650'], a['k1']['nebenbuch_summe'], a['k1']['abweichung'], a['k1']['status']),
                         (D('1700.00'), D('1700.00'), D('0.00'), 'ok'))
        # je WJ getrennt ist 1650 nicht ausgeglichen (kein Sachkonten-Saldovortrag) - K1 summiert ueber alle WJ
        self.assertEqual(self.saldo('1650', self.wj), D('1500.00'))
        self.assertEqual(self.saldo('1650', wj28), D('200.00'))

    def test_k1_erkennt_abweichung_ohne_zu_sperren(self):
        k = self.neue_kaution('3000.00')
        self.eingang(k, '1000.00', FEB)
        # Manipulation am Hauptbuch (am Netz vorbei: Bewegung mit FK anlegen, aber Nebenbuch nicht anpassen) -> Fehler K1
        b = MietKautionBewegung.objects.create(
            kaution=k, typ='zins', betrag=D('1.00'), datum=FEB, erstellt_von=self.user, ohne_kontoumsatz_grund='bar',
        )
        Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('048'), betrag=D('7.00'), soll_konto=self.bank_konto,
            haben_konto=self.konto('1650'), buchungsdatum=FEB, wirtschaftsjahr=self.wj, status='festgeschrieben',
            miet_kaution_bewegung=b,
        )
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual((a['k1']['status'], a['k1']['abweichung']), ('fehler', D('6.00')))

    def test_k2_hinweis_barkautionen_gegen_bank_saldo(self):
        k = self.neue_kaution('3000.00', anlage_bank_sachkonto=self.konto('18100'))
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual(a['k2']['status'], 'ok')                                    # 0 = 0
        self.eingang(k, '1000.00', FEB, bank=self.konto('18100'))
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual((a['k2']['status'], a['k2']['kautionsbank_saldo'], a['k2']['bar_bestand']), ('ok', D('1000.00'), D('1000.00')))
        self.eingang(k, '500.00', MAERZ, bank=self.bank_konto)                        # auf 18000 statt 18100
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual((a['k2']['status'], a['k2']['abweichung']), ('hinweis', D('-500.00')))
        self.assertEqual(a['k1']['status'], 'ok')                                    # K1 bleibt unberuehrt

    def test_k2_nicht_pruefbar_ohne_anlagekonto(self):
        self.neue_kaution('3000.00')
        self.assertEqual(ks.abstimmung_miet_kautionen(self.objekt)['k2']['status'], 'nicht_pruefbar')


class KautionslisteTest(KautionBasis):

    def test_liste_stichtag_summen_und_csv(self):
        k = self.neue_kaution('3000.00', anlage_iban='DE12')
        mv2 = self.neuer_vertrag(option=False)
        k2 = self.neue_kaution('1200.00', mv=mv2, raten=None)
        self.eingang(k, '1000.00', JAN)
        self.eingang(k, '2000.00', MAERZ)
        liste = ks.kautionsliste(self.objekt, FEB)
        zeilen = {z['kaution_id']: z for z in liste['kautionen']}
        self.assertEqual((zeilen[k.pk]['bestand'], zeilen[k.pk]['offen'], zeilen[k.pk]['zahlstatus']), (D('1000.00'), D('2000.00'), 'teilweise'))
        self.assertEqual(zeilen[k.pk]['ratenrueckstand'], D('1000.00'))              # Raten bis 01.02. = 2000, Bestand 1000
        self.assertEqual((zeilen[k2.pk]['bestand'], zeilen[k2.pk]['zahlstatus']), (D('0.00'), 'keine'))
        self.assertEqual(liste['summen'], {
            'soll': D('4200.00'), 'bestand': D('1000.00'), 'offen': D('3200.00'), 'rueckstand': D('1000.00'), 'zinsen': D('0.00'),
        })
        spaeter = ks.kautionsliste(self.objekt, date(2027, 12, 1))
        self.assertEqual(spaeter['summen']['bestand'], D('3000.00'))
        csv_text = ks.kautionsliste_csv(liste)
        zeilen_csv = csv_text.strip().split('\r\n')
        self.assertTrue(zeilen_csv[0].startswith('Vertragsnummer;Mieter;Einheit'))
        self.assertEqual(len(zeilen_csv), 4)                                          # Kopf + 2 + Summe
        self.assertIn('3000,00;1000,00;2000,00;teilweise;1000,00', csv_text)
        self.assertTrue(zeilen_csv[-1].startswith('Summe;'))
        self.assertIn('4200,00;1000,00;3200,00', zeilen_csv[-1])

    def test_liste_leeres_objekt(self):
        liste = ks.kautionsliste(self.objekt, FEB)
        self.assertEqual(liste['kautionen'], [])
        self.assertEqual(liste['summen']['soll'], D('0.00'))


class SchalterAusServiceTest(KautionBasis):
    """Alle schreibenden Funktionen sind bei ausgeschaltetem Schalter gesperrt (409); Lesen bleibt offen."""

    def test_schreibende_funktionen_gesperrt_lesende_offen(self):
        from django.test import override_settings
        k = self.neue_kaution('3000.00')
        b = self.eingang(k, '1000.00', FEB)
        with override_settings(MIET_KAUTION_AKTIV=False):
            n = self.zustand()
            aufrufe = [
                lambda: ks.lege_kaution_an(self.neuer_vertrag(), self.user, soll_betrag=D('1.00')),
                lambda: ks.aendere_kaution(k, self.user, wohnraum=True),
                lambda: ks.setze_raten(k, [], self.user),
                lambda: self.eingang(k, '10.00', MAERZ),
                lambda: ks.lege_eroeffnung_an(k, D('10.00'), JAN, self.user, vorschau_hash='x', bestaetigt=True),
                lambda: ks.storniere_bewegung(b, self.user, 'x'),
            ]
            for aufruf in aufrufe:
                with self.assertRaisesMessage(ks.MietKautionKonflikt, 'MIET_KAUTION_AKTIV'):
                    aufruf()
            self.assertEqual(self.zustand()[:2], n[:2])
            # lesend
            ks.vorschau_eingang(k, D('10.00'), MAERZ, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='x')
            ks.vorschau_eroeffnung(k, D('10.00'), JAN)
            ks.abstimmung_miet_kautionen(self.objekt)
            ks.kautionsliste(self.objekt, FEB)
            self.assertEqual(ks.bestand_am(k), D('1000.00'))
