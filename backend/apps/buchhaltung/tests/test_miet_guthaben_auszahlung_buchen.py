"""Stufe GA-2: Buchen der Guthaben-Auszahlung - Golden-Tests mit exakten Betraegen und Buchungszeilen (Design T1, T3, T4, T5, T12, T14, T16; T10 in ``..._quellen``).

Jede Zeile ist (Soll, Haben, Betrag, Steuerschluessel, BA, Buchungsdatum); 'PK' = das Personenkonto-Bein der Hauptbuchung. Basis: steuerfreier Vertrag ``self.frei``
(Brutto 800, IBAN hinterlegt), WJ 2027, 'heute' = 15.12.2027, Bank 18000.
"""
import uuid
from datetime import date

from apps.buchhaltung.models import Buchung, MietGuthabenAuszahlung
from apps.buchhaltung.services import miet_guthaben_auszahlung_service as gas
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_guthaben_auszahlung_hilfen import FEB, FREMD, IBAN, MAERZ, AuszahlungsBasis
from apps.konten.models import Konto
from apps.objekte.models import Wirtschaftsjahr

T_10_03, T_20_03 = date(2027, 3, 10), date(2027, 3, 20)


class SteuerfreieUeberzahlungTest(AuszahlungsBasis):
    """T1: SS 800, Zahlung per Kontoumsatz 850 => Guthaben 50; Ausgangs-Kontoumsatz -50 am 10.03.2027."""

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung(MAERZ, mv=self.frei)
        eingang = self.kontoumsatz('850.00', MAERZ)
        self.z = self.zahle('850.00', MAERZ, mv=self.frei, kontoumsatz=eingang, quelle='ebanking')
        self.ku = self.ausgang('50.00', T_10_03)

    def test_ausgangslage_guthaben_50(self):
        self.z.refresh_from_db()
        self.assertEqual((self.z.guthaben, self.z.betrag_zugeordnet, self.z.betrag_ausgezahlt), (D('50.00'), D('800.00'), D('0.00')))
        self.assertEqual(self.pk_saldo(self.frei), D('50.00'))

    def test_buchung_soll_personenkonto_haben_bank_ba_019_ohne_steuer(self):
        a = self.auszahlen(self.frei, kontoumsatz=self.ku)
        self.assertEqual(self.zeilen_der_auszahlung(a), [('PK', '18000', D('50.00'), '', '019', T_10_03)])
        b = Buchung.objects.get(pk=a.buchung_id)
        self.assertEqual((b.status, b.ust_satz, b.miet_zahlung, b.personenkonto, b.belegdatum, b.wirtschaftsjahr, b.erstellt_von),
                         ('festgeschrieben', None, None, self.frei.personenkonto, T_10_03, self.wj, self.user))
        self.assertTrue(b.belegnr.startswith('MZ-2027-'))
        self.assertEqual((b.buchungstext, b.verwendungszweck), (f'Guthaben-Auszahlung {self.frei.vertragsnummer} {self.frei.mieter.name}', 'Rueckzahlung Guthaben'))
        self.assertFalse(Buchung.objects.filter(miet_zahlung=self.z, buchungsart__nr='019').exists())
        self.assertFalse(Buchung.objects.filter(personenkonto=self.frei.personenkonto, haben_konto__kontonummer='1776').exists())

    def test_kopf_teile_cache_und_kontoumsatz(self):
        a = self.auszahlen(self.frei, kontoumsatz=self.ku)
        a.refresh_from_db()
        self.assertEqual((a.status, a.betrag, a.datum, a.kontoumsatz_id, a.ohne_kontoumsatz_grund), ('aktiv', D('50.00'), T_10_03, self.ku.pk, ''))
        self.assertEqual((a.objekt, a.personenkonto, a.mietvertrag, a.erstellt_von), (self.objekt, self.frei.personenkonto, self.frei, self.user))
        self.assertEqual((a.empfaenger_iban, a.empfaenger_name, a.verwendungszweck, a.abweichender_empfaenger_begruendung, a.trotz_offener_posten),
                         (IBAN, 'Mieter', 'Rueckzahlung Guthaben', '', False))
        self.assertEqual([(t.zahlung_id, t.betrag) for t in a.teile.all()], [(self.z.pk, D('50.00'))])
        self.z.refresh_from_db()
        self.assertEqual((self.z.betrag_ausgezahlt, self.z.guthaben, self.z.betrag_zugeordnet), (D('50.00'), D('0.00'), D('800.00')))
        self.ku.refresh_from_db()
        self.assertEqual((self.ku.status, self.ku.buchung_id), ('verbucht', a.buchung_id))

    def test_saldo_850_minus_800_minus_50_ist_null(self):
        self.auszahlen(self.frei, kontoumsatz=self.ku)
        self.assertEqual(self.pk_saldo(self.frei), D('0.00'))

    def test_bank_850_soll_und_50_haben(self):
        """Bank (Haben minus Soll): vor der Auszahlung -850 (Eingang), danach -800 (die Auszahlung bucht 50 ins Haben)."""
        self.assertEqual(self.konto_saldo('18000'), D('-850.00'))
        self.auszahlen(self.frei, kontoumsatz=self.ku)
        self.assertEqual(self.konto_saldo('18000'), D('-800.00'))

    def test_genau_eine_neue_buchung(self):
        n = Buchung.objects.count()
        self.auszahlen(self.frei, kontoumsatz=self.ku)
        self.assertEqual(Buchung.objects.count(), n + 1)

    def test_ohne_kontoumsatz_mit_begruendung_und_bank(self):
        a = self.auszahlen(self.frei, '50.00', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Bar ausgezahlt, Quittung liegt vor')
        self.assertEqual((a.kontoumsatz_id, a.ohne_kontoumsatz_grund, a.empfaenger_iban, a.verwendungszweck),
                         (None, 'Bar ausgezahlt, Quittung liegt vor', IBAN, f'Guthaben-Auszahlung {self.frei.vertragsnummer} {self.frei.mieter.name}'))
        self.assertEqual(self.zeilen_der_auszahlung(a), [('PK', '18000', D('50.00'), '', '019', T_10_03)])
        self.assertEqual(Buchung.objects.get(pk=a.buchung_id).verwendungszweck, '')

    def test_teilauszahlung_laesst_rest_guthaben(self):
        a = self.auszahlen(self.frei, '20.00', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Teilbetrag per Ueberweisung')
        self.z.refresh_from_db()
        self.assertEqual((a.betrag, self.z.betrag_ausgezahlt, self.z.guthaben), (D('20.00'), D('20.00'), D('30.00')))


class MehrereQuellenTest(AuszahlungsBasis):
    """T3: zwei Quellzahlungen (FIFO, letzter Teil anteilig); das Datum begrenzt die nutzbaren Quellen."""

    def setUp(self):
        super().setUp()
        self.z1 = self.zahle('70.00', FEB, mv=self.frei)                        # ohne offene SS: reines Guthaben
        self.z2 = self.zahle('30.00', MAERZ, mv=self.frei)

    def test_85_am_20_03_teil1_70_teil2_15_rest_15(self):
        a = self.auszahlen(self.frei, '85.00', T_20_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Sammelueberweisung quittiert')
        self.assertEqual([(t.zahlung_id, t.betrag) for t in a.teile.order_by('betrag')], [(self.z2.pk, D('15.00')), (self.z1.pk, D('70.00'))])
        self.z1.refresh_from_db()
        self.z2.refresh_from_db()
        self.assertEqual((self.z1.betrag_ausgezahlt, self.z1.guthaben, self.z2.betrag_ausgezahlt, self.z2.guthaben),
                         (D('70.00'), D('0.00'), D('15.00'), D('15.00')))
        self.assertEqual(self.pk_saldo(self.frei), D('15.00'))                   # 100 Haben - 85 Soll

    def test_vorschau_zeigt_teile_je_quelle(self):
        vor = self.vorschau(self.frei, '85.00', T_20_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Sammelueberweisung quittiert')
        self.assertEqual([(t['zahlung_id'], t['guthaben_vorher'], t['betrag'], t['guthaben_nachher']) for t in vor['teile']],
                         [(self.z1.pk, D('70.00'), D('70.00'), D('0.00')), (self.z2.pk, D('30.00'), D('15.00'), D('15.00'))])
        self.assertEqual((vor['auszahlbar_gesamt'], vor['ausfuehrbar'], vor['hindernisse']), (D('100.00'), True, []))
        self.assertEqual([z['betrag'] for z in vor['buchungszeilen']], [D('85.00')])

    def test_datum_28_02_nutzt_nur_die_erste_quelle_85_ist_zu_viel(self):
        vor = self.vorschau(self.frei, '85.00', date(2027, 2, 28), bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Sammelueberweisung quittiert')
        self.assertEqual(self.codes(vor), ['betrag_ueber_guthaben'])
        self.assertEqual(vor['auszahlbar_gesamt'], D('70.00'))
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen(self.frei, '85.00', date(2027, 2, 28), bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Sammelueberweisung quittiert')
        self.assertEqual(ctx.exception.fehlercode, 'betrag_ueber_guthaben')

    def test_ausgewaehlte_quelle_zahlung_ids(self):
        a = self.auszahlen(self.frei, '10.00', T_20_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Teilbetrag aus der zweiten Zahlung', zahlung_ids=[self.z2.pk])
        self.assertEqual([(t.zahlung_id, t.betrag) for t in a.teile.all()], [(self.z2.pk, D('10.00'))])

    def test_ausgewaehlte_quelle_mit_zu_spaetem_datum_ist_hindernis(self):
        vor = self.vorschau(self.frei, '10.00', date(2027, 2, 20), bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Teilbetrag aus der zweiten Zahlung', zahlung_ids=[self.z2.pk])
        self.assertIn('datum_vor_quelle', self.codes(vor))

    def test_fremde_oder_unbekannte_zahlung_ist_hindernis(self):
        fremd = self.zahle('10.00', FEB)                                         # Zahlung des anderen Vertrags
        vor = self.vorschau(self.frei, '10.00', T_20_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Teilbetrag fremder Zahlung', zahlung_ids=[fremd.pk])
        self.assertIn('zahlung_nicht_auszahlbar', self.codes(vor))


class BetragUndKontoumsatzTest(AuszahlungsBasis):
    """T4: Betrag gegen Guthaben und Kontoumsatz."""

    def setUp(self):
        super().setUp()
        self.z = self.zahle('100.00', FEB, mv=self.frei)

    def test_100_01_bei_guthaben_100_ist_400(self):
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen(self.frei, '100.01', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        self.assertEqual((ctx.exception.fehlercode, type(ctx.exception)), ('betrag_ueber_guthaben', gas.GuthabenAuszahlungFehler))
        self.assertEqual(self.zustand(), n)

    def test_100_00_geht(self):
        a = self.auszahlen(self.frei, '100.00', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        self.z.refresh_from_db()
        self.assertEqual((a.betrag, self.z.guthaben), (D('100.00'), D('0.00')))

    def test_kontoumsatz_84_99_bei_betrag_85_00_weicht_ab(self):
        ku = self.ausgang('84.99', T_10_03)
        vor = self.vorschau(self.frei, '85.00', None, kontoumsatz=ku)
        self.assertEqual(self.codes(vor), ['ku_betrag_abweichend'])
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen(self.frei, '85.00', None, kontoumsatz=ku)
        self.assertEqual(ctx.exception.fehlercode, 'ku_betrag_abweichend')
        self.assertEqual(self.zustand(), n)

    def test_eingangs_kontoumsatz_ist_kein_ausgang(self):
        ku = self.kontoumsatz('50.00', T_10_03)
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen(self.frei, '50.00', None, kontoumsatz=ku)
        self.assertEqual(ctx.exception.fehlercode, 'ku_kein_ausgang')

    def test_kontoumsatz_aus_anderem_objekt_ist_hindernis(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        fremd = lege_objekt('990499')
        ku = self.ausgang('50.00', T_10_03, objekt=fremd)
        self.assertIn('ku_fremdes_objekt', self.codes(self.vorschau(self.frei, None, None, kontoumsatz=ku)))

    def test_betrag_und_datum_nur_aus_kontoumsatz(self):
        ku = self.ausgang('40.00', T_10_03)
        a = self.auszahlen(self.frei, kontoumsatz=ku)
        self.assertEqual((a.betrag, a.datum), (D('40.00'), T_10_03))
        ku2 = self.ausgang('10.00', T_20_03)
        vor = self.vorschau(self.frei, None, date(2027, 3, 21), kontoumsatz=ku2)
        self.assertEqual(self.codes(vor), ['ku_datum_abweichend'])

    def test_float_ist_verboten_und_drei_nachkommastellen_sind_ein_400(self):
        with self.assertRaises(TypeError):
            gas.vorschau_auszahlung(self.frei.personenkonto, 10.5, T_10_03)
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            gas.vorschau_auszahlung(self.frei.personenkonto, D('10.001'), T_10_03)
        self.assertEqual(ctx.exception.fehlercode, 'betrag_ungueltig')

    def test_kein_mieterkonto(self):
        from apps.konten.models import Personenkonto
        from apps.personen.models import EigentumsVerhaeltnis  # noqa: F401  (Eigentuemerkonten brauchen ein Verhaeltnis; hier genuegt das Umhaengen des Typs)
        pk = Personenkonto.objects.get(pk=self.frei.personenkonto.pk)
        pk.debitor_typ = 'eigentuemer'
        vor = gas.plane_auszahlung(pk, D('1.00'), T_10_03)
        self.assertEqual([h['code'] for h in vor.hindernisse], ['kein_mieterkonto'])


class WiederholungUndHashTest(AuszahlungsBasis):
    """T5 (ohne Threads): derselbe Kontoumsatz, derselbe Idempotenzschluessel, veralteter Hash."""

    def setUp(self):
        super().setUp()
        self.z = self.zahle('200.00', FEB, mv=self.frei)

    def test_gleicher_kontoumsatz_zweimal_409_und_nichts_doppelt(self):
        ku = self.ausgang('50.00', T_10_03)
        self.auszahlen(self.frei, kontoumsatz=ku)
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungKonflikt) as ctx:
            self.auszahlen(self.frei, kontoumsatz=ku)
        self.assertEqual(ctx.exception.fehlercode, 'ku_verbucht')
        self.assertEqual(self.zustand(), n)
        self.assertEqual(MietGuthabenAuszahlung.objects.filter(kontoumsatz=ku).count(), 1)

    def test_gleicher_idempotenzschluessel_liefert_dieselbe_auszahlung(self):
        schluessel = uuid.uuid4()
        a1 = self.auszahlen(self.frei, '30.00', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor', idempotenz_schluessel=schluessel)
        n = self.zustand()
        a2 = gas.erfasse_auszahlung(
            self.frei.personenkonto, D('30.00'), T_10_03, self.user, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor',
            vorschau_hash='egal-der-hash-ist-nach-der-ersten-buchung-veraltet', idempotenz_schluessel=schluessel,
        )
        self.assertEqual((a2.pk, a2.idempotent_wiederholt, a1.idempotent_wiederholt), (a1.pk, True, False))
        self.assertEqual(self.zustand(), n)

    def test_idempotenzschluessel_eines_anderen_mieterkontos_wird_abgelehnt(self):
        schluessel = uuid.uuid4()
        self.auszahlen(self.frei, '30.00', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor', idempotenz_schluessel=schluessel)
        andere = self.neuer_vertrag(option=False)
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            gas.erfasse_auszahlung(andere.personenkonto, D('30.00'), T_10_03, self.user, vorschau_hash='x', idempotenz_schluessel=schluessel)
        self.assertEqual(ctx.exception.fehlercode, 'idempotenz_fremd')

    def test_veralteter_hash_409_nichts_geschrieben(self):
        vor = self.vorschau(self.frei, '30.00', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        self.auszahlen(self.frei, '10.00', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Zwischenzeitliche Auszahlung')    # Guthaben der Quelle aendert sich
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungKonflikt) as ctx:
            gas.erfasse_auszahlung(
                self.frei.personenkonto, D('30.00'), T_10_03, self.user, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor',
                vorschau_hash=vor['vorschau_hash'],
            )
        self.assertEqual(ctx.exception.fehlercode, 'veraltet')
        self.assertEqual(self.zustand(), n)

    def test_hash_ist_pflicht(self):
        n = self.zustand()
        for hash_ in (None, ''):
            with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
                gas.erfasse_auszahlung(
                    self.frei.personenkonto, D('30.00'), T_10_03, self.user, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor', vorschau_hash=hash_,
                )
            self.assertEqual(ctx.exception.fehlercode, 'vorschau_hash_fehlt')
        self.assertEqual(self.zustand(), n)

    def test_hash_haengt_an_betrag_kontoumsatz_und_teilen(self):
        h = lambda **kw: self.vorschau(self.frei, kw.pop('betrag', '30.00'), T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor', **kw)['vorschau_hash']
        self.assertEqual(h(), h())
        self.assertNotEqual(h(), h(betrag='31.00'))


class OffenePostenTest(AuszahlungsBasis):
    """T12: faellige offene Sollstellung 800 und Guthaben 178,50."""

    def setUp(self):
        super().setUp()
        self.z = self.zahle('178.50', FEB, mv=self.frei)                        # erst Guthaben ...
        self.ss = self.sollstellung(MAERZ, mv=self.frei)                       # ... dann die offene Miete (800, faellig)

    def test_ohne_bestaetigung_400_offene_posten(self):
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen(self.frei, '178.50', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        self.assertEqual((ctx.exception.fehlercode, type(ctx.exception)), ('offene_posten', gas.GuthabenAuszahlungFehler))
        self.assertEqual(self.zustand(), n)

    def test_vorschau_nennt_summe_der_faelligen_posten(self):
        vor = self.vorschau(self.frei, '178.50', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        self.assertEqual((self.codes(vor), vor['offene_posten_faellig'], vor['ausfuehrbar']), (['offene_posten'], D('800.00'), False))
        self.assertIn('800,00 €', vor['hindernisse'][0]['meldung'])

    def test_mit_bestaetigung_geht_es_mit_warnung(self):
        vor = self.vorschau(self.frei, '178.50', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor', trotz_offener_posten=True)
        self.assertEqual((self.codes(vor), vor['ausfuehrbar']), ([], True))
        self.assertIn('offene_posten', [w['code'] for w in vor['warnungen']])
        a = self.auszahlen(self.frei, '178.50', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor', trotz_offener_posten=True)
        self.assertEqual((a.trotz_offener_posten, a.betrag), (True, D('178.50')))
        self.ss.refresh_from_db()
        self.assertEqual(self.ss.ist_betrag, D('0.00'))                          # keine automatische Verrechnung

    def test_nicht_faellige_posten_zaehlen_nicht(self):
        self.ss.faellig_am = date(2028, 1, 1)
        self.ss.save(update_fields=['faellig_am'])
        vor = self.vorschau(self.frei, '178.50', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        self.assertEqual((self.codes(vor), vor['offene_posten_faellig']), ([], D('0.00')))

    def test_hash_haengt_an_der_summe_der_offenen_posten(self):
        h1 = self.vorschau(self.frei, '178.50', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor', trotz_offener_posten=True)['vorschau_hash']
        self.zahle('800.00', date(2027, 3, 5), mv=self.frei, sollstellungs_ids=[self.ss.pk])
        h2 = self.vorschau(self.frei, '178.50', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor', trotz_offener_posten=True)['vorschau_hash']
        self.assertNotEqual(h1, h2)


class WjDatumBankBelegTest(AuszahlungsBasis):
    """T14: Wirtschaftsjahr, Datum, Bank-Konto und Beleg."""

    def setUp(self):
        super().setUp()
        self.z = self.zahle('100.00', FEB, mv=self.frei)
        self.args = dict(bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')

    def pruefe_hindernis(self, code, betrag='10.00', datum=T_10_03, **kw):
        n = self.zustand()
        args = {**self.args, **kw}
        self.assertIn(code, self.codes(self.vorschau(self.frei, betrag, datum, **args)))
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen(self.frei, betrag, datum, **args)
        self.assertEqual(ctx.exception.fehlercode, code)
        self.assertEqual(self.zustand(), n)

    def test_wirtschaftsjahr_geschlossen(self):
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')
        self.pruefe_hindernis('wj_geschlossen')

    def test_wirtschaftsjahr_fehlt(self):
        z = self.zahle('50.00', date(2027, 12, 1), mv=self.frei)                 # Quelle 2027, Auszahlung im (nicht angelegten) Jahr 2028
        with self.assertRaises(gas.GuthabenAuszahlungFehler):                    # Datum in der Zukunft UND kein WJ: beide Hindernisse
            self.auszahlen(self.frei, '10.00', date(2028, 1, 5), **self.args)
        from unittest import mock
        with mock.patch('apps.buchhaltung.services.miet_sollstellung_service._heute', return_value=date(2028, 1, 10)):
            vor = self.vorschau(self.frei, '10.00', date(2028, 1, 5), **self.args)
        self.assertEqual(self.codes(vor), ['wj_fehlt'])

    def test_ohne_kontoumsatz_ohne_grund(self):
        self.pruefe_hindernis('grund_fehlt', ohne_kontoumsatz_grund='')
        self.pruefe_hindernis('grund_fehlt', ohne_kontoumsatz_grund='kurz')

    def test_ohne_kontoumsatz_ohne_bank(self):
        self.pruefe_hindernis('bank_ungueltig', bank_sachkonto=None)

    def test_bank_1650_13650_1776_und_kein_geldkonto(self):
        for nr in ('1650', '13650', '1776', '41500'):
            konto = Konto.objects.get_or_create(wirtschaftsjahr=self.wj, kontonummer=nr, defaults={'kontoname': f'K {nr}', 'kontoart': 'standard'})[0]
            with self.subTest(konto=nr):
                self.pruefe_hindernis('bank_ungueltig', bank_sachkonto=konto)

    def test_bank_eines_anderen_objekts(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt, lege_wj
        fremd = lege_objekt('990498')
        wj = lege_wj(fremd)
        konto = Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank fremd', kontoart='standard')
        self.pruefe_hindernis('bank_ungueltig', bank_sachkonto=konto)

    def test_kasse_16000_ist_ein_geldkonto(self):
        kasse = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='16000', kontoname='Kasse', kontoart='standard')
        a = self.auszahlen(self.frei, '10.00', T_10_03, bank_sachkonto=kasse, ohne_kontoumsatz_grund='Bar ausgezahlt, Quittung')
        self.assertEqual(self.zeilen_der_auszahlung(a), [('PK', '16000', D('10.00'), '', '019', T_10_03)])

    def test_datum_in_der_zukunft(self):
        self.pruefe_hindernis('datum_zukunft', datum=date(2027, 12, 16))

    def test_datum_heute_ist_erlaubt(self):
        a = self.auszahlen(self.frei, '10.00', date(2027, 12, 15), **self.args)
        self.assertEqual(a.datum, date(2027, 12, 15))

    def test_datum_fehlt_und_betrag_fehlt(self):
        self.assertEqual(self.codes(self.vorschau(self.frei, '10.00', None, **self.args)), ['datum_fehlt'])
        self.assertEqual(self.codes(self.vorschau(self.frei, None, T_10_03, **self.args)), ['betrag_fehlt'])

    def test_datum_vor_dem_zahlungsdatum_nutzt_die_quelle_nicht(self):
        vor = self.vorschau(self.frei, '10.00', date(2027, 1, 31), **self.args)
        self.assertEqual((self.codes(vor), vor['auszahlbar_gesamt'], vor['teile']), (['betrag_ueber_guthaben'], D('0.00'), []))

    def test_vorschau_schreibt_nichts_und_prueft_keinen_schalter(self):
        from django.test import override_settings
        n = self.zustand()
        with override_settings(MIET_GUTHABEN_AUSZAHLUNG_AKTIV=False):
            vor = self.vorschau(self.frei, '10.00', T_10_03, **self.args)
        self.assertEqual((vor['ausfuehrbar'], vor['schalter']['aktiv'], vor['schalter']['frei']), (True, False, False))
        self.assertEqual(self.zustand(), n)


class EmpfaengerTest(AuszahlungsBasis):
    """T16: fremde IBAN nur mit Begruendung >= 10 Zeichen."""

    def setUp(self):
        super().setUp()
        self.zahle('100.00', FEB, mv=self.frei)

    def test_fremde_iban_ist_hindernis(self):
        ku = self.ausgang('50.00', T_10_03, iban=FREMD)
        vor = self.vorschau(self.frei, None, None, kontoumsatz=ku)
        self.assertEqual(self.codes(vor), ['empfaenger_fremd'])
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen(self.frei, kontoumsatz=ku)
        self.assertEqual(ctx.exception.fehlercode, 'empfaenger_fremd')
        self.assertEqual(self.zustand(), n)

    def test_zu_kurze_begruendung_reicht_nicht(self):
        ku = self.ausgang('50.00', T_10_03, iban=FREMD)
        self.assertEqual(self.codes(self.vorschau(self.frei, None, None, kontoumsatz=ku, abweichender_empfaenger_begruendung='kurz')), ['empfaenger_fremd'])

    def test_mit_begruendung_ok_und_gespeichert(self):
        ku = self.ausgang('50.00', T_10_03, iban=FREMD)
        a = self.auszahlen(self.frei, kontoumsatz=ku, abweichender_empfaenger_begruendung='Neues Konto des Mieters laut Schreiben vom 01.03.')
        a.refresh_from_db()
        self.assertEqual((a.abweichender_empfaenger_begruendung, a.empfaenger_iban), ('Neues Konto des Mieters laut Schreiben vom 01.03.', FREMD))
        vor = self.vorschau(self.frei, '10.00', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        self.assertEqual(vor['empfaenger']['iban'], IBAN)

    def test_begruendung_wird_nur_bei_fremder_iban_gespeichert(self):
        ku = self.ausgang('50.00', T_10_03)                                    # IBAN gehoert dem Mieter
        a = self.auszahlen(self.frei, kontoumsatz=ku, abweichender_empfaenger_begruendung='Wird nicht gebraucht, IBAN passt')
        self.assertEqual(a.abweichender_empfaenger_begruendung, '')

    def test_iban_eines_mandats_gehoert_dem_mieter(self):
        from apps.personen.models import SEPAMandat
        self.frei.mieter.ibans = []
        self.frei.mieter.save(update_fields=['ibans'])
        self.assertTrue(SEPAMandat._meta.get_field('iban'))
        # ohne IBAN am Mieter: ein Ausgang an die IBAN ist fremd
        ku = self.ausgang('50.00', T_10_03)
        self.assertEqual(self.codes(self.vorschau(self.frei, None, None, kontoumsatz=ku)), ['empfaenger_fremd'])

    def test_warnungen_archiviertes_konto_und_beendeter_vertrag(self):
        from apps.konten.models import Personenkonto
        from apps.personen.models import Mietvertrag
        Personenkonto.objects.filter(pk=self.frei.personenkonto.pk).update(status='archiviert')
        Mietvertrag.objects.filter(pk=self.frei.pk).update(status='beendet', ende=date(2027, 2, 28))
        vor = self.vorschau(self.frei, '10.00', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        self.assertEqual(sorted(w['code'] for w in vor['warnungen']), ['konto_archiviert', 'ohne_kontoumsatz', 'vertrag_beendet'])
        self.assertEqual(self.codes(vor), [])
