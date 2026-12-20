"""Review-Fixes zu GA-1/GA-2: W1 Ruecklauf-Bankkonto, W2 Kautionskonto, Nits (IntegrityError nach Constraint-Name, KONFLIKT_CODES).

Basis: steuerfreier Vertrag ``self.frei`` (Brutto 800, IBAN hinterlegt), WJ 2027, 'heute' = 15.12.2027, Bank 18000; Guthaben = eine Zahlung von 50,00 ohne Sollstellung.
"""
import uuid
from datetime import date
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import override_settings

from apps.buchhaltung.models import Buchung, MietGuthabenAuszahlung, MietKaution
from apps.buchhaltung.services import miet_guthaben_auszahlung_service as gas
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_guthaben_auszahlung_hilfen import FREMD, IBAN, MAERZ, AuszahlungsBasis
from apps.konten.models import Konto
from apps.objekte.models import Bankkonto

T_10_03, T_20_03 = date(2027, 3, 10), date(2027, 3, 20)
IBAN_RUECKLAGE = 'DE44500105175407324931'
IBAN_KAUTION = 'DE02500105170137075030'


@override_settings(MIET_KAUTION_AKTIV=True)
class ZweiBankenBasis(AuszahlungsBasis):
    """Guthaben 50 aus einer Zahlung; Konten 16000 (Kasse), 18911 (Ruecklage) und 18100 (Kautionskonto) im WJ 2027."""

    def setUp(self):
        super().setUp()
        self.z = self.zahle('50.00', MAERZ, mv=self.frei)
        self.kasse = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='16000', kontoname='Kasse', kontoart='standard')
        self.konto_18911 = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='18911', kontoname='Bank Ruecklage', kontoart='standard')
        self.konto_18100 = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='18100', kontoname='Kautionskonto (Treuhand)', kontoart='standard')
        self.bank_ruecklage = Bankkonto.objects.create(objekt=self.objekt, konto_typ='ruecklage', bezeichnung='Ruecklage', iban=IBAN_RUECKLAGE)

    def ku_auf(self, bankkonto, betrag, datum, **kw):
        ku = self.kontoumsatz(betrag, datum, **kw)
        type(ku).objects.filter(pk=ku.pk).update(bankkonto=bankkonto)
        ku.refresh_from_db()
        return ku


class RuecklaufBankkontoTest(ZweiBankenBasis):
    """W1: Die Gegenbuchung geht auf das Konto der Auszahlung; ein Ruecklauf auf einem anderen Bankkonto wird abgelehnt."""

    def storno(self, a, ruecklauf, grund='Ueberweisung kam zurueck'):
        return gas.storniere_auszahlung(a, self.user, grund, ruecklauf_kontoumsatz=ruecklauf)

    def test_auszahlung_aus_kasse_ruecklauf_auf_18000_abgelehnt(self):
        a = self.auszahlen(self.frei, '50.00', T_10_03, bank_sachkonto=self.kasse, ohne_kontoumsatz_grund='Bar aus der Kasse ausgezahlt')
        self.assertEqual(self.zeilen_der_auszahlung(a), [('PK', '16000', D('50.00'), '', '019', T_10_03)])
        rl = self.kontoumsatz('50.00', T_20_03)
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.storno(a, rl)
        self.assertEqual(ctx.exception.fehlercode, 'ruecklauf_bank_abweichend')
        self.assertIn('16000', ctx.exception.messages[0])
        self.assertEqual(self.zustand(), n)
        a.refresh_from_db()
        rl.refresh_from_db()
        self.assertEqual((a.status, rl.status), ('aktiv', 'importiert'))

    def test_auszahlung_von_18911_ruecklauf_auf_18000_abgelehnt_und_umgekehrt(self):
        ku_aus = self.ku_auf(self.bank_ruecklage, '-50.00', T_10_03)
        a = self.auszahlen(self.frei, kontoumsatz=ku_aus)
        self.assertEqual(self.zeilen_der_auszahlung(a), [('PK', '18911', D('50.00'), '', '019', T_10_03)])
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.storno(a, self.ku_auf(self.bankkonto, '50.00', T_20_03))
        self.assertEqual(ctx.exception.fehlercode, 'ruecklauf_bank_abweichend')
        self.assertEqual(self.zustand()[:3], n[:3])
        # umgekehrt: Auszahlung von 18000, Ruecklauf auf dem Ruecklagenkonto
        self.z2 = self.zahle('50.00', date(2027, 3, 2), mv=self.frei)
        b = self.auszahlen(self.frei, kontoumsatz=self.ausgang('50.00', date(2027, 3, 11)))
        self.assertEqual(self.zeilen_der_auszahlung(b)[0][1], '18000')
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.storno(b, self.ku_auf(self.bank_ruecklage, '50.00', T_20_03))
        self.assertEqual(ctx.exception.fehlercode, 'ruecklauf_bank_abweichend')

    def test_gleiches_bankkonto_ist_zulaessig(self):
        ku_aus = self.ku_auf(self.bank_ruecklage, '-50.00', T_10_03)
        a = self.auszahlen(self.frei, kontoumsatz=ku_aus)
        rl = self.ku_auf(self.bank_ruecklage, '50.00', T_20_03)
        a = self.storno(a, rl)
        self.assertEqual(self.zeilen_der_auszahlung(a)[1], ('18911', 'PK', D('50.00'), '', '098', T_20_03))
        rl.refresh_from_db()
        self.assertEqual((rl.status, rl.buchung_id), ('verbucht', a.storno_buchung_id))

    def test_ruecklauf_auf_kautionskonto_abgelehnt(self):
        a = self.auszahlen(self.frei, kontoumsatz=self.ausgang('50.00', T_10_03))
        kautionsbank = Bankkonto.objects.create(objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Kaution', iban=IBAN_KAUTION)
        ks.lege_kaution_an(self.mv, self.user, soll_betrag=D('3000.00'), raten=ks.VORSCHLAG, anlage_bank_sachkonto=self.konto_18100, anlage_iban=IBAN_KAUTION)
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.storno(a, self.ku_auf(kautionsbank, '50.00', T_20_03))
        self.assertEqual(ctx.exception.fehlercode, 'bank_kautionskonto')

    def test_ruecklauf_mit_fremder_iban_nur_hinweis(self):
        a = self.auszahlen(self.frei, kontoumsatz=self.ausgang('50.00', T_10_03))
        a = self.storno(a, self.kontoumsatz('50.00', T_20_03, iban=FREMD))
        self.assertEqual(a.status, 'storniert')                                           # kein Hindernis
        self.assertEqual([w['code'] for w in a.storno_warnungen], ['ruecklauf_iban_abweichend'])

    def test_ruecklauf_mit_passender_iban_ohne_hinweis(self):
        a = self.auszahlen(self.frei, kontoumsatz=self.ausgang('50.00', T_10_03))
        a = self.storno(a, self.kontoumsatz('50.00', T_20_03, iban=IBAN))
        self.assertEqual(a.storno_warnungen, [])

    def test_rest_antwort_enthaelt_warnungen(self):
        a = self.auszahlen(self.frei, kontoumsatz=self.ausgang('50.00', T_10_03))
        rl = self.kontoumsatz('50.00', T_20_03, iban=FREMD)
        with override_settings(MIET_GUTHABEN_AUSZAHLUNG_AKTIV=True):
            r = self.client.post(f'/api/v1/miet-guthaben-auszahlungen/{a.pk}/stornieren/', {'grund': 'Ueberweisung kam zurueck', 'ruecklauf_kontoumsatz': str(rl.pk)}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual([w['code'] for w in r.data['warnungen']], ['ruecklauf_iban_abweichend'])
        self.assertEqual(r.data['status'], 'storniert')


class KautionskontoTest(ZweiBankenBasis):
    """W2: Mieterguthaben wird nie vom Treuhand-Kautionskonto ausgezahlt (weder mit Kontoumsatz noch ohne)."""

    def setUp(self):
        super().setUp()
        self.kautionsbank = Bankkonto.objects.create(objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Kaution', iban=IBAN_KAUTION)
        self.kaution = ks.lege_kaution_an(self.mv, self.user, soll_betrag=D('3000.00'), raten=ks.VORSCHLAG, anlage_bank_sachkonto=self.konto_18100, anlage_iban=IBAN_KAUTION)

    def test_kontoumsatz_des_kautionskontos_hindernis_nichts_geschrieben(self):
        ku = self.ku_auf(self.kautionsbank, '-50.00', T_10_03)
        vor = self.vorschau(self.frei, kontoumsatz=ku)
        self.assertIn('bank_kautionskonto', self.codes(vor))
        self.assertFalse(vor['ausfuehrbar'])
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen(self.frei, kontoumsatz=ku)
        self.assertEqual(ctx.exception.fehlercode, 'bank_kautionskonto')
        self.assertEqual(self.zustand(), n)

    def test_kautionskonto_einer_anderen_kaution_des_objekts_ebenfalls(self):
        MietKaution.objects.filter(pk=self.kaution.pk).update(anlage_iban='DE12500105170648489890')       # eine andere Kaution besitzt IBAN_KAUTION
        mv_b = self.neuer_vertrag(option=False)
        ks.lege_kaution_an(mv_b, self.user, soll_betrag=D('2000.00'), raten=ks.VORSCHLAG, anlage_bank_sachkonto=self.konto_18100, anlage_iban=IBAN_KAUTION)
        vor = self.vorschau(self.frei, kontoumsatz=self.ku_auf(self.kautionsbank, '-50.00', T_10_03))
        self.assertIn('bank_kautionskonto', self.codes(vor))

    def test_kautionskonto_ohne_anlagesachkonto_ebenfalls(self):
        MietKaution.objects.filter(pk=self.kaution.pk).update(anlage_bank_sachkonto=None)
        vor = self.vorschau(self.frei, kontoumsatz=self.ku_auf(self.kautionsbank, '-50.00', T_10_03))
        self.assertIn('bank_kautionskonto', self.codes(vor))

    def test_normaler_kontoumsatz_bleibt_moeglich(self):
        a = self.auszahlen(self.frei, kontoumsatz=self.ausgang('50.00', T_10_03))
        self.assertEqual(self.zeilen_der_auszahlung(a), [('PK', '18000', D('50.00'), '', '019', T_10_03)])
        self.assertEqual(Buchung.objects.filter(haben_konto__kontonummer='18100').count(), 0)

    def test_ohne_kontoumsatz_18100_ist_hindernis(self):
        vor = self.vorschau(self.frei, '50.00', T_10_03, bank_sachkonto=self.konto_18100, ohne_kontoumsatz_grund='Ueberweisung quittiert')
        self.assertEqual(self.codes(vor), ['bank_kautionskonto'])
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.auszahlen(self.frei, '50.00', T_10_03, bank_sachkonto=self.konto_18100, ohne_kontoumsatz_grund='Ueberweisung quittiert')
        self.assertEqual(ctx.exception.fehlercode, 'bank_kautionskonto')
        self.assertEqual(self.zustand(), n)

    def test_ohne_kontoumsatz_anlagesachkonto_einer_kaution_ist_hindernis(self):
        konto_x = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='18150', kontoname='Kautionsanlage Sparbuch', kontoart='standard')
        MietKaution.objects.filter(pk=self.kaution.pk).update(anlage_bank_sachkonto=konto_x)
        vor = self.vorschau(self.frei, '50.00', T_10_03, bank_sachkonto=konto_x, ohne_kontoumsatz_grund='Ueberweisung quittiert')
        self.assertEqual(self.codes(vor), ['bank_kautionskonto'])

    def test_ohne_kontoumsatz_normale_bank_und_kasse_bleiben_moeglich(self):
        for konto, datum in ((self.bank_konto, T_10_03), (self.kasse, T_20_03)):
            with self.subTest(konto=konto.kontonummer):
                vor = self.vorschau(self.frei, '10.00', datum, bank_sachkonto=konto, ohne_kontoumsatz_grund='Ueberweisung quittiert')
                self.assertEqual(self.codes(vor), [])

    def test_18100_ohne_jedes_anlagekonto_im_objekt_ebenfalls(self):
        MietKaution.objects.all().update(anlage_bank_sachkonto=None, anlage_iban='')
        vor = self.vorschau(self.frei, '50.00', T_10_03, bank_sachkonto=self.konto_18100, ohne_kontoumsatz_grund='Ueberweisung quittiert')
        self.assertEqual(self.codes(vor), ['bank_kautionskonto'])


class IntegrityFehlerTest(ZweiBankenBasis):
    """Nits: IntegrityError beim Anlegen wird nach Constraint-Name uebersetzt; 'ku_race' gibt es nicht mehr."""

    @staticmethod
    def fehler(name):
        ursache = Exception('db')
        ursache.diag = SimpleNamespace(constraint_name=name)
        exc = IntegrityError('x')
        exc.__cause__ = ursache
        return exc

    def test_konfliktcodes_ohne_ku_race(self):
        self.assertNotIn('ku_race', gas.KONFLIKT_CODES)
        for code in ('idempotenz_konflikt', 'integritaetskonflikt', 'ku_verbucht'):
            self.assertIn(code, gas.KONFLIKT_CODES)

    def test_zuordnung_nach_constraint_name(self):
        faelle = (
            ('uniq_miet_gh_ausz_ku_aktiv', 'ku_verbucht'),
            ('buchhaltung_mietguthabenauszahlung_idempotenz_schluessel_key', 'idempotenz_konflikt'),
            ('ck_miet_gh_ausz_betrag_positiv', 'integritaetskonflikt'),
            ('', 'integritaetskonflikt'),
        )
        for name, code in faelle:
            with self.subTest(name=name):
                konflikt = gas._konflikt_aus_integrity(self.fehler(name))
                self.assertIsInstance(konflikt, gas.GuthabenAuszahlungKonflikt)
                self.assertEqual(konflikt.fehlercode, code)

    def test_echter_constraint_name_wird_geliefert(self):
        a = self.auszahlen(self.frei, kontoumsatz=self.ausgang('50.00', T_10_03))
        kopie = Buchung.objects.get(pk=a.buchung_id)
        kopie.pk, kopie.belegnr = uuid.uuid4(), 'MZ-2027-999999'
        kopie._state.adding = True
        kopie.save(force_insert=True)
        with self.assertRaises(IntegrityError) as ctx, transaction.atomic():
            MietGuthabenAuszahlung.objects.create(
                objekt=self.objekt, personenkonto=self.frei.personenkonto, mietvertrag=self.frei, betrag=D('50.00'), datum=T_10_03, kontoumsatz=a.kontoumsatz,
                buchung=kopie, erstellt_von=self.user,
            )
        self.assertEqual(gas._constraint_name(ctx.exception), 'uniq_miet_gh_ausz_ku_aktiv')
        self.assertEqual(gas._konflikt_aus_integrity(ctx.exception).fehlercode, 'ku_verbucht')

    def test_fremder_integrityerror_beim_anlegen_ist_eigener_konflikt_nichts_geschrieben(self):
        from unittest import mock

        n = self.zustand()
        with mock.patch.object(MietGuthabenAuszahlung.objects, 'create', side_effect=self.fehler('ck_irgendwas')):
            with self.assertRaises(gas.GuthabenAuszahlungKonflikt) as ctx:
                self.auszahlen(self.frei, '50.00', T_10_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Ueberweisung quittiert')
        self.assertEqual(ctx.exception.fehlercode, 'integritaetskonflikt')
        self.assertIn('ck_irgendwas', ctx.exception.messages[0])
        self.assertEqual(self.zustand(), n)
