"""Stufe GA-2: Storno der Guthaben-Auszahlung (Design T6) und die Wechselwirkung mit den Bestandspfaden der Zahlung (T8).

Basis wie T1: steuerfreier Vertrag, SS 800, Zahlung per Kontoumsatz 850 => Guthaben 50, Ausgangs-Kontoumsatz -50 am 10.03.2027; 'heute' = 15.12.2027.
"""
from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F

from apps.buchhaltung.models import Buchung, MietZahlung
from apps.buchhaltung.services import miet_guthaben_auszahlung_service as gas
from apps.buchhaltung.services.miet_zahlung_service import hebe_zuordnung_auf, storniere_miet_zahlung, verrechne_guthaben
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_guthaben_auszahlung_hilfen import FEB, MAERZ, AuszahlungsBasis
from apps.objekte.models import Wirtschaftsjahr

T_10_03, T_20_03, HEUTE = date(2027, 3, 10), date(2027, 3, 20), date(2027, 12, 15)


class AuszahlungMit850Basis(AuszahlungsBasis):

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung(MAERZ, mv=self.frei)
        eingang = self.kontoumsatz('850.00', MAERZ)
        self.z = self.zahle('850.00', MAERZ, mv=self.frei, kontoumsatz=eingang, quelle='ebanking')
        self.ku = self.ausgang('50.00', T_10_03)
        self.a = self.auszahlen(self.frei, kontoumsatz=self.ku)


class StornoOhneRuecklaufTest(AuszahlungMit850Basis):
    """T6: Fehlbuchung - Gegenbuchung BA 098, Guthaben wieder 50, Kontoumsatz wieder offen."""

    def storniere(self, **kw):
        return gas.storniere_auszahlung(self.a, self.user, kw.pop('grund', 'Fehlbuchung, falscher Betrag'), **kw)

    def test_gegenbuchung_soll_bank_haben_personenkonto_50(self):
        a = self.storniere()
        self.assertEqual(self.zeilen_der_auszahlung(a), [('PK', '18000', D('50.00'), '', '019', T_10_03), ('18000', 'PK', D('50.00'), '', '098', HEUTE)])
        gegen, original = a.storno_buchung, a.buchung
        self.assertEqual((gegen.storno_von_id, gegen.belegnr, gegen.status, gegen.personenkonto, gegen.miet_zahlung, gegen.wirtschaftsjahr),
                         (original.pk, original.belegnr, 'festgeschrieben', self.frei.personenkonto, None, self.wj))
        self.assertEqual(gegen.buchungstext, f'Storno: {original.buchungstext}')

    def test_status_teile_guthaben_und_saldo(self):
        a = self.storniere()
        a.refresh_from_db()
        self.assertEqual((a.status, a.storniert_von, a.storno_grund, a.ruecklauf_kontoumsatz_id), ('storniert', self.user, 'Fehlbuchung, falscher Betrag', None))
        self.assertIsNotNone(a.storniert_am)
        self.z.refresh_from_db()
        self.assertEqual((self.z.betrag_ausgezahlt, self.z.guthaben), (D('0.00'), D('50.00')))
        self.assertEqual(self.pk_saldo(self.frei), D('50.00'))
        self.assertEqual([(t.zahlung_id, t.betrag) for t in a.teile.all()], [(self.z.pk, D('50.00'))])      # die Teile bleiben als Nachweis stehen

    def test_kontoumsatz_faellt_auf_offen_zurueck_und_kann_neu_gebucht_werden(self):
        a = self.storniere()
        self.ku.refresh_from_db()
        self.assertEqual((self.ku.status, self.ku.buchung_id, self.ku.verbucht_am, self.ku.verbucht_von), ('importiert', None, None, None))
        self.assertEqual(a.kontoumsatz_id, self.ku.pk)                                                      # Nachweis bleibt
        a2 = self.auszahlen(self.frei, kontoumsatz=self.ku)
        self.assertNotEqual(a2.pk, a.pk)
        self.z.refresh_from_db()
        self.assertEqual((self.z.betrag_ausgezahlt, self.pk_saldo(self.frei)), (D('50.00'), D('0.00')))

    def test_zweites_storno_409_bereits_storniert(self):
        self.storniere()
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungKonflikt) as ctx:
            self.storniere()
        self.assertEqual(ctx.exception.fehlercode, 'bereits_storniert')
        self.assertEqual(self.zustand(), n)

    def test_zu_kurzer_grund_400(self):
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            self.storniere(grund='kurz')
        self.assertEqual(ctx.exception.fehlercode, 'grund_fehlt')
        self.assertEqual(self.zustand(), n)

    def test_wirtschaftsjahr_des_stornodatums_geschlossen_nichts_geschrieben(self):
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')
        n = self.zustand()
        with self.assertRaises(gas.GuthabenAuszahlungFehler):
            self.storniere()
        self.assertEqual(self.zustand(), n)

    def test_storno_ohne_kontoumsatz_laesst_alles_andere_unberuehrt(self):
        z2 = self.zahle('20.00', date(2027, 3, 12), mv=self.frei)
        a = self.auszahlen(self.frei, '10.00', T_20_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        self.assertEqual([(t.zahlung_id, t.betrag) for t in a.teile.all()], [(z2.pk, D('10.00'))])
        gas.storniere_auszahlung(a, self.user, 'Fehlbuchung, falscher Betrag')
        self.ku.refresh_from_db()
        self.assertEqual(self.ku.status, 'verbucht')                                                        # der Kontoumsatz der ersten Auszahlung bleibt
        self.z.refresh_from_db()
        self.assertEqual(self.z.betrag_ausgezahlt, D('50.00'))

    def test_storno_zweier_quellen_gibt_beide_teile_zurueck(self):
        gas.storniere_auszahlung(self.a, self.user, 'Fehlbuchung, falscher Betrag')              # Quelle z wieder mit Guthaben 50
        z2 = self.zahle('30.00', date(2027, 3, 12), mv=self.frei)
        a = self.auszahlen(self.frei, '70.00', T_20_03, bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Sammelueberweisung quittiert')
        self.assertEqual(sorted(t.betrag for t in a.teile.all()), [D('20.00'), D('50.00')])
        self.z.refresh_from_db()
        z2.refresh_from_db()
        self.assertEqual((self.z.betrag_ausgezahlt, z2.betrag_ausgezahlt), (D('50.00'), D('20.00')))
        gas.storniere_auszahlung(a, self.user, 'Fehlbuchung, falscher Betrag')
        self.z.refresh_from_db()
        z2.refresh_from_db()
        self.assertEqual((self.z.betrag_ausgezahlt, z2.betrag_ausgezahlt, z2.guthaben), (D('0.00'), D('0.00'), D('30.00')))


class StornoMitRuecklaufTest(AuszahlungMit850Basis):
    """T6 Variante: die Ueberweisung kam zurueck - Eingangs-Kontoumsatz +50 wird mit der Gegenbuchung verbucht, der Ausgang bleibt verbucht."""

    def setUp(self):
        super().setUp()
        self.rl = self.kontoumsatz('50.00', T_20_03, zweck='Ruecklaeufer SEPA')

    def test_ruecklauf_wird_mit_der_gegenbuchung_verbucht_ausgang_bleibt(self):
        a = gas.storniere_auszahlung(self.a, self.user, 'Ueberweisung kam zurueck (Konto erloschen)', ruecklauf_kontoumsatz=self.rl)
        self.rl.refresh_from_db()
        self.ku.refresh_from_db()
        self.assertEqual((self.rl.status, self.rl.buchung_id), ('verbucht', a.storno_buchung_id))
        self.assertEqual((self.ku.status, self.ku.buchung_id), ('verbucht', a.buchung_id))
        self.assertEqual(a.ruecklauf_kontoumsatz_id, self.rl.pk)
        self.assertEqual(self.zeilen_der_auszahlung(a), [('PK', '18000', D('50.00'), '', '019', T_10_03), ('18000', 'PK', D('50.00'), '', '098', T_20_03)])
        self.assertEqual(a.storno_buchung.verwendungszweck, 'Ruecklaeufer SEPA')
        self.z.refresh_from_db()
        self.assertEqual((self.z.betrag_ausgezahlt, self.z.guthaben), (D('0.00'), D('50.00')))

    def test_ruecklauf_muss_ein_offener_eingang_ueber_genau_den_betrag_sein(self):
        n = self.zustand()
        falsch_betrag = self.kontoumsatz('49.99', T_20_03)
        ausgang = self.ausgang('50.00', T_20_03)
        for ku, code in ((falsch_betrag, 'ruecklauf_betrag_abweichend'), (ausgang, 'ruecklauf_betrag_abweichend'), (self.ku, 'ruecklauf_ungueltig')):
            with self.subTest(code=code, betrag=ku.betrag), self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
                gas.storniere_auszahlung(self.a, self.user, 'Ueberweisung kam zurueck', ruecklauf_kontoumsatz=ku)
            self.assertEqual(ctx.exception.fehlercode, code)
        self.assertEqual(self.zustand()[:3], n[:3])

    def test_ruecklauf_vor_dem_auszahlungsdatum_400(self):
        frueh = self.kontoumsatz('50.00', date(2027, 3, 5))
        with self.assertRaises(gas.GuthabenAuszahlungFehler) as ctx:
            gas.storniere_auszahlung(self.a, self.user, 'Ueberweisung kam zurueck', ruecklauf_kontoumsatz=frueh)
        self.assertEqual(ctx.exception.fehlercode, 'ruecklauf_datum')

    def test_bereits_verbuchter_ruecklauf_409(self):
        self.rl.status = 'verbucht'
        self.rl.save(update_fields=['status'])
        with self.assertRaises(gas.GuthabenAuszahlungKonflikt) as ctx:
            gas.storniere_auszahlung(self.a, self.user, 'Ueberweisung kam zurueck', ruecklauf_kontoumsatz=self.rl)
        self.assertEqual(ctx.exception.fehlercode, 'ku_verbucht')

    def test_ein_ruecklauf_nur_einmal(self):
        gas.storniere_auszahlung(self.a, self.user, 'Ueberweisung kam zurueck', ruecklauf_kontoumsatz=self.rl)
        a2 = self.auszahlen(self.frei, '10.00', date(2027, 3, 25), bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        with self.assertRaises(gas.GuthabenAuszahlungKonflikt) as ctx:
            gas.storniere_auszahlung(a2, self.user, 'Ueberweisung kam zurueck', ruecklauf_kontoumsatz=self.rl)
        self.assertEqual(ctx.exception.fehlercode, 'ku_verbucht')


class BestandspfadeNachAuszahlungTest(AuszahlungMit850Basis):
    """T8: die Bestandspfade der Zahlung kennen die Auszahlung."""

    def test_storniere_miet_zahlung_ist_gesperrt_bis_die_auszahlung_storniert_ist(self):
        n = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            storniere_miet_zahlung(self.z, 'Fehlbuchung der Zahlung', self.user)
        self.assertIn('Guthaben-Auszahlung', ctx.exception.messages[0])
        self.assertEqual(self.zustand(), n)
        gas.storniere_auszahlung(self.a, self.user, 'Fehlbuchung, falscher Betrag')
        z = storniere_miet_zahlung(self.z, 'Fehlbuchung der Zahlung', self.user)
        self.assertEqual((z.status, z.betrag_ausgezahlt), ('storniert', D('0.00')))

    def test_hebe_zuordnung_auf_laesst_die_auszahlung_stehen_guthaben_800(self):
        z = hebe_zuordnung_auf(self.z, 'Zuordnung korrigieren', self.user)
        self.assertEqual((z.betrag_zugeordnet, z.betrag_ausgezahlt, z.guthaben), (D('0.00'), D('50.00'), D('800.00')))
        self.a.refresh_from_db()
        self.assertEqual(self.a.status, 'aktiv')
        self.assertTrue(Buchung.objects.filter(pk=self.a.buchung_id).exists())
        self.assertFalse(Buchung.objects.filter(storno_von=self.a.buchung).exists())                       # die Auszahlungsbuchung wird nicht mitgedreht

    def test_verrechne_guthaben_nach_vollauszahlung_kein_guthaben(self):
        z2 = self.zahle('100.00', date(2027, 3, 12), mv=self.frei)
        gas.storniere_auszahlung(self.a, self.user, 'Fehlbuchung, falscher Betrag')           # nur um die Quelle z schlicht zu halten
        a = self.auszahlen(self.frei, '100.00', T_20_03, zahlung_ids=[z2.pk], bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        self.sollstellung(date(2027, 4, 1), mv=self.frei)
        n = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            verrechne_guthaben(z2, self.user, date(2027, 4, 5))
        self.assertIn('kein Guthaben', ctx.exception.messages[0])
        self.assertEqual(self.zustand(), n)
        self.assertEqual(a.betrag, D('100.00'))

    def test_verrechne_guthaben_verrechnet_nur_den_nicht_ausgezahlten_rest(self):
        z2 = self.zahle('100.00', date(2027, 3, 12), mv=self.frei)
        self.auszahlen(self.frei, '30.00', T_20_03, zahlung_ids=[z2.pk], bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        ss2 = self.sollstellung(date(2027, 4, 1), mv=self.frei)                                            # 800 offen
        z = verrechne_guthaben(z2, self.user, date(2027, 4, 5), sollstellungs_ids=[ss2.pk])
        self.assertEqual((z.betrag_zugeordnet, z.betrag_ausgezahlt, z.guthaben), (D('70.00'), D('30.00'), D('0.00')))
        self.assertEqual(z.betrag_zugeordnet + z.betrag_ausgezahlt, z.betrag)

    def test_db_netz_zugeordnet_plus_ausgezahlt_darf_betrag_nicht_uebersteigen(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietZahlung.objects.filter(pk=self.z.pk).update(betrag_zugeordnet=D('801.00'))                  # 801 + 50 > 850
        MietZahlung.objects.filter(pk=self.z.pk).update(betrag_zugeordnet=D('800.00'))                      # genau die Grenze ist erlaubt
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietZahlung.objects.filter(pk=self.z.pk).update(betrag_ausgezahlt=F('betrag_ausgezahlt') + D('0.01'))
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietZahlung.objects.filter(pk=self.z.pk).update(betrag_ausgezahlt=D('-0.01'))

    def test_ruecklastschrift_hat_keinen_einfluss_auf_nicht_lastschrift_zahlung(self):
        # Eine Zahlung ohne Lastschrift kann nicht als Ruecklastschrift gebucht werden - der Cache bleibt unberuehrt
        from apps.buchhaltung.services.miet_zahlung_service import ruecklastschrift_miet_zahlung
        with self.assertRaises(ValidationError):
            ruecklastschrift_miet_zahlung(self.z, self.user, 'Widerspruch', date(2027, 4, 1), self.bank_konto)
        self.z.refresh_from_db()
        self.assertEqual(self.z.betrag_ausgezahlt, D('50.00'))
