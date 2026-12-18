"""Stufe 4f-8a: Datenbank-Constraints der Mietkaution — jeder einzeln (IntegrityError), plus je ein gueltiger Gegenfall."""
from datetime import date

from django.db import IntegrityError, transaction

from apps.buchhaltung.models import MietKaution, MietKautionBewegung, MietKautionRate
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_kaution_hilfen import FEB, JAN, KautionBasis


class ConstraintTest(KautionBasis):

    def setUp(self):
        super().setUp()
        self.k = self.neue_kaution('3000.00', raten=None)

    def bew(self, **kw):
        daten = dict(kaution=self.k, typ='eingang', betrag=D('10.00'), datum=FEB, erstellt_von=self.user,
                     ohne_kontoumsatz_grund='bar')
        daten.update(kw)
        with transaction.atomic():
            return MietKautionBewegung.objects.create(**daten)

    def verletzt(self, constraint, **kw):
        with self.assertRaises(IntegrityError) as ctx:
            self.bew(**kw)
        self.assertIn(constraint, str(ctx.exception))

    # --- ck_kautbew_vorzeichen ---------------------------------------------------------------
    def test_vorzeichen_positive_typen(self):
        for typ in ('eingang', 'eroeffnung', 'zins'):
            for betrag in ('0.00', '-1.00'):
                with self.subTest(typ=typ, betrag=betrag):
                    self.verletzt('ck_kautbew_vorzeichen', typ=typ, betrag=D(betrag))

    def test_vorzeichen_negative_typen(self):
        z = self.neue_zahlung()
        for betrag in ('0.00', '1.00'):
            with self.subTest(typ='rueckzahlung', betrag=betrag):
                self.verletzt('ck_kautbew_vorzeichen', typ='rueckzahlung', betrag=D(betrag))
            with self.subTest(typ='verrechnung', betrag=betrag):
                self.verletzt('ck_kautbew_vorzeichen', typ='verrechnung', betrag=D(betrag), miet_zahlung=z)

    def test_vorzeichen_storno_nur_ungleich_null(self):
        orig = self.bew()
        self.verletzt('ck_kautbew_vorzeichen', typ='storno', betrag=D('0.00'), storno_von=orig)

    def test_vorzeichen_gueltige_faelle(self):
        z = self.neue_zahlung()
        orig = self.bew()
        self.bew(typ='zins', betrag=D('1.00'))
        self.bew(typ='rueckzahlung', betrag=D('-1.00'))
        self.bew(typ='verrechnung', betrag=D('-1.00'), miet_zahlung=z, ohne_kontoumsatz_grund='')
        self.bew(typ='storno', betrag=D('-10.00'), storno_von=orig, ohne_kontoumsatz_grund='')
        self.assertEqual(MietKautionBewegung.objects.count(), 5)

    # --- ck_kautbew_verrechnung_mz -----------------------------------------------------------
    def test_nur_verrechnung_darf_miet_zahlung_tragen(self):
        """4f-8b (Migration 0086): die Verrechnung wird zuerst OHNE MietZahlung angelegt (Kopfbuchung und Bewegung verweisen aufeinander); der
        Service setzt sie im selben Vorgang nach — siehe test_miet_kaution_8b_verrechnung. Andere Typen duerfen nie eine miet_zahlung tragen."""
        z = self.neue_zahlung()
        self.bew(typ='verrechnung', betrag=D('-1.00'))
        self.verletzt('ck_kautbew_verrechnung_mz', typ='eingang', betrag=D('1.00'), miet_zahlung=z)
        self.verletzt('ck_kautbew_verrechnung_mz', typ='zins', betrag=D('1.00'), miet_zahlung=z)

    # --- ck_kautbew_eingang_beleg ------------------------------------------------------------
    def test_eingang_braucht_kontoumsatz_oder_grund(self):
        self.verletzt('ck_kautbew_eingang_beleg', ohne_kontoumsatz_grund='')
        self.bew(ohne_kontoumsatz_grund='bar quittiert')
        ku = self.neuer_kontoumsatz('10.00', FEB)
        self.bew(kontoumsatz=ku, ohne_kontoumsatz_grund='')
        # andere Typen brauchen keinen Beleg (4f-8b: Zins und Rueckzahlung sind Bankbewegungen und brauchen ihn wie der Eingang)
        self.bew(typ='eroeffnung', ohne_kontoumsatz_grund='')

    def test_zins_und_rueckzahlung_brauchen_kontoumsatz_oder_grund_8b(self):
        self.verletzt('ck_kautbew_eingang_beleg', typ='zins', betrag=D('1.00'), ohne_kontoumsatz_grund='')
        self.verletzt('ck_kautbew_eingang_beleg', typ='rueckzahlung', betrag=D('-1.00'), ohne_kontoumsatz_grund='')
        self.bew(typ='zins', betrag=D('1.00'), ohne_kontoumsatz_grund='Kontoauszug')
        self.bew(typ='rueckzahlung', betrag=D('-1.00'), ohne_kontoumsatz_grund='Kontoauszug')

    def test_split_miet_zahlung_nur_beim_eingang_8b(self):
        z = self.neue_zahlung()
        self.verletzt('ck_kautbew_split_nur_eingang', typ='zins', betrag=D('1.00'), split_miet_zahlung=z)
        self.bew(typ='eingang', split_miet_zahlung=z)

    # --- ck_kautbew_storno_von ---------------------------------------------------------------
    def test_storno_von_nur_beim_typ_storno(self):
        orig = self.bew()
        self.verletzt('ck_kautbew_storno_von', typ='storno', betrag=D('-10.00'))
        self.verletzt('ck_kautbew_storno_von', typ='eingang', storno_von=orig)

    # --- uniq_kautbew_eroeffnung_aktiv (partiell) --------------------------------------------
    def test_hoechstens_eine_aktive_eroeffnung(self):
        erste = self.bew(typ='eroeffnung', ohne_kontoumsatz_grund='')
        self.verletzt('uniq_kautbew_eroeffnung_aktiv', typ='eroeffnung', ohne_kontoumsatz_grund='')
        MietKautionBewegung.objects.filter(pk=erste.pk).update(storniert_am=erste.erstellt_am)
        self.bew(typ='eroeffnung', ohne_kontoumsatz_grund='')                                   # nach Storno wieder moeglich
        mv2 = self.neuer_vertrag()
        k2 = self.neue_kaution('1000.00', mv=mv2, raten=None)
        self.bew(kaution=k2, typ='eroeffnung', ohne_kontoumsatz_grund='')                       # andere Kaution unberuehrt

    # --- uniq_kautbew_storno -----------------------------------------------------------------
    def test_ein_original_hoechstens_ein_storno(self):
        orig = self.bew()
        self.bew(typ='storno', betrag=D('-10.00'), storno_von=orig, ohne_kontoumsatz_grund='')
        self.verletzt('uniq_kautbew_storno', typ='storno', betrag=D('-10.00'), storno_von=orig, ohne_kontoumsatz_grund='')

    # --- Raten und Stammdaten ----------------------------------------------------------------
    def test_raten_eindeutig_und_positiv(self):
        MietKautionRate.objects.create(kaution=self.k, nr=1, faellig_am=JAN, betrag=D('10.00'))
        for kw, name in (({'nr': 1, 'betrag': D('5.00')}, 'uniq_kautrate_kaution_nr'),
                         ({'nr': 2, 'betrag': D('0.00')}, 'ck_kautrate_betrag_positiv'),
                         ({'nr': 3, 'betrag': D('-1.00')}, 'ck_kautrate_betrag_positiv')):
            with self.subTest(name=name, **{k: str(v) for k, v in kw.items()}):
                with self.assertRaises(IntegrityError) as ctx, transaction.atomic():
                    MietKautionRate.objects.create(kaution=self.k, faellig_am=FEB, **kw)
                self.assertIn(name, str(ctx.exception))

    def test_soll_nicht_negativ_und_ein_vertrag_eine_kaution(self):
        with self.assertRaises(IntegrityError) as ctx, transaction.atomic():
            MietKaution.objects.filter(pk=self.k.pk).update(soll_betrag=D('-0.01'))
        self.assertIn('ck_miet_kaution_soll_nicht_negativ', str(ctx.exception))
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietKaution.objects.create(mietvertrag=self.mv, objekt=self.objekt, soll_betrag=D('1.00'), erstellt_von=self.user)

    def test_protect_fks_verhindern_loeschen(self):
        from django.db.models import ProtectedError
        self.eingang(self.k, '10.00')
        with self.assertRaises(ProtectedError):
            self.k.delete()
        with self.assertRaises(ProtectedError):
            MietKautionBewegung.objects.filter(kaution=self.k).delete()
