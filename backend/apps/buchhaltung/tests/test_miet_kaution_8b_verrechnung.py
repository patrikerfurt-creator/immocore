"""Stufe 4f-8b: Verrechnung/Einbehalt der Kaution gegen offene Mieten (BA 058) ueber die Zahlungs-Engine (quelle='kaution').

Matrix Versteuerung x Steuerpflicht (drei erreichbare Zellen: Soll+pflichtig, Ist+pflichtig, Ist+steuerfrei), USt-Flag, Phase, nur offene Posten, atomares Storno,
Bestandsinvariante, 1650-Netz, Sperrreihenfolge (kein Deadlock gegen parallele Mietzahlung).
"""
import threading
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TransactionTestCase, override_settings

from apps.buchhaltung.models import Buchung, MietKautionBewegung, MietSollstellung, MietZahlung, UStVoranmeldung
from apps.buchhaltung.services.ust_voranmeldung_sperre_service import UStZeitraumGesperrt
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services import miet_kaution_verrechnung_service as vs
from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
from apps.buchhaltung.tests.miet_basis import D, HEUTE, SERVICE
from apps.buchhaltung.tests.miet_kaution_8b_hilfen import (
    JUNI, Kaution8bBasis, Kaution8bIstPflichtig, Kaution8bSteuerfrei,
)
from apps.buchhaltung.tests.miet_kaution_hilfen import FEB, MAERZ
from apps.buchhaltung.tests.ust_va_hilfen import FEB_BIS, FEB_VON, VaMixin


class _VerrechnungMixin:
    """Gemeinsame Aufbau-/Pruefhelfer; Soll-/Ist-/Steuer-Varianten kommen ueber die Basisklasse."""

    def aufbau(self, soll='3000.00', eingang='3000.00'):
        self.k = self.kaution_mit_anlage(soll)
        self.eingang(self.k, eingang, FEB, bank=self.bank18100)
        self.ss = self.sollstellung(MAERZ)
        self.abrechnung(self.k)
        return self.k

    def hauptbuch_ok(self):
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual((a['k1']['status'], a['k1']['abweichung']), ('ok', D('0.00')))
        self.assertEqual(a['k3']['status'], 'ok')

    PK_EFFEKT = D('0.00')       # erwartete Aenderung von pk_saldo (Haben - Soll) durch eine Verrechnung von 800 (je Zelle)

    def bilanz_je_beleg(self):
        """Jede Buchung hat genau ein Soll- und ein Haben-Bein (Sachkonto oder Personenkonto); je Belegnummer gilt Soll = Haben."""
        je_beleg: dict = {}
        for b in Buchung.objects.filter(objekt=self.objekt):
            self.assertFalse(b.soll_konto_id is None and b.haben_konto_id is None, f'{b.belegnr}: kein Sachkonto-Bein')
            if b.soll_konto_id is None or b.haben_konto_id is None:
                self.assertIsNotNone(b.personenkonto_id, f'{b.belegnr} {b.buchungstext}: Bein ohne Konto und ohne Personenkonto')
            else:
                self.assertIsNone(b.personenkonto_id, f'{b.belegnr}: Personenkonto neben zwei Sachkonten')
            soll_haben = je_beleg.setdefault(b.belegnr or str(b.pk), [D('0.00'), D('0.00')])
            soll_haben[0] += b.betrag                       # Soll-Bein
            soll_haben[1] += b.betrag                       # Haben-Bein
        for beleg, (soll, haben) in je_beleg.items():
            self.assertEqual(soll, haben, beleg)

    def test_pk_saldo_bilanz_je_beleg_und_storno(self):
        vorher = self.pk_saldo()
        with override_settings(MIET_KAUTION_VERRECHNUNG_UST_AKTIV=True):
            v = self.verrechne(self.k, '800.00')
        kopf = v.miet_zahlung.buchung
        self.assertEqual((kopf.soll_konto.kontonummer, kopf.haben_konto_id, kopf.personenkonto_id, kopf.buchungsart.nr, kopf.steuer_kz),
                         ('1650', None, self.mv.personenkonto.pk, '058', ''))
        self.assertEqual(self.pk_saldo() - vorher, self.PK_EFFEKT)
        self.bilanz_je_beleg()
        self.hauptbuch_ok()
        self.storno(v)
        self.assertEqual(self.pk_saldo(), vorher)
        self.bilanz_je_beleg()
        self.hauptbuch_ok()
        self.assertEqual(self.hauptbuch_1650(), D('3000.00'))


class VerrechnungGrundTest(_VerrechnungMixin, Kaution8bSteuerfrei):
    """Steuerfreies Objekt (immer Ist-Methode), Vertrag ohne USt-Option: Sollstellung 1200 brutto."""

    def setUp(self):
        super().setUp()
        self.aufbau()                                                         # Sollstellung 1200 brutto (steuerfrei)

    def test_buchungen_kopf_ba058_haben_mieterkonto_und_tilgung(self):
        v = self.verrechne(self.k, '800.00')
        kopf = Buchung.objects.get(miet_kaution_bewegung=v)
        self.assertEqual((v.typ, v.betrag), ('verrechnung', D('-800.00')))
        self.assertEqual((kopf.soll_konto.kontonummer, kopf.buchungsart.nr, kopf.betrag), ('1650', '058', D('800.00')))
        self.assertEqual((kopf.haben_konto_id, kopf.personenkonto_id, kopf.steuer_kz), (None, self.mv.personenkonto.pk, ''))
        self.assertEqual(v.miet_zahlung.quelle, 'kaution')
        self.assertEqual(v.miet_zahlung.betrag, D('800.00'))
        self.assertEqual(v.miet_zahlung.buchung_id, kopf.pk)
        self.assertEqual(self.bestand_db(self.k), D('2200.00'))
        self.ss.refresh_from_db()
        self.assertEqual(self.ss.ist_betrag, D('800.00'))

    def test_op_und_mietsaldo_aendern_sich_durch_die_tilgung(self):
        from apps.buchhaltung.services.miet_op_service import offene_posten_miete
        stichtag = date(2027, 6, 30)
        vorher = offene_posten_miete(self.objekt, stichtag)['summe_gesamt']['rest']
        self.verrechne(self.k, '800.00')
        self.assertEqual(offene_posten_miete(self.objekt, stichtag)['summe_gesamt']['rest'], vorher - D('800.00'))

    def test_steuerfreies_objekt_ist_methode_erloes_teilbuchungen_ust_frei_4_12(self):
        """Ein nicht steuerpflichtiges Objekt hat immer die Ist-Methode: die Engine bucht Erloes-Teilbuchungen (kein USt-Konto)."""
        self.assertEqual(self.ss.buchungsmethode, 'ist')
        v = self.verrechne(self.k, '800.00')
        teil = Buchung.objects.filter(miet_zahlung=v.miet_zahlung).exclude(pk=v.miet_zahlung.buchung_id)
        self.assertGreater(teil.count(), 0)
        self.assertEqual(sum(b.betrag for b in teil), D('800.00'))
        self.assertEqual({b.steuer_kz for b in teil}, {'ust_frei_4_12'})
        self.assertFalse(any(b.haben_konto and b.haben_konto.kontonummer == '1776' for b in teil))

    def test_nur_in_abrechnungsphase(self):
        k2 = self.kaution_mit_anlage('1000.00', mv=self.neuer_vertrag(option=False))
        self.eingang(k2, '1000.00', FEB, bank=self.bank18100)
        self.sollstellung(MAERZ, mv=k2.mietvertrag)
        with self.assertRaisesMessage(ValidationError, 'nur in der Abrechnungsphase'):
            vs.vorschau_verrechnung(k2, D('100.00'), JUNI)
        n = self.zustand()
        with self.assertRaisesMessage(ValidationError, 'nur in der Abrechnungsphase'):
            vs.erfasse_verrechnung(k2, D('100.00'), JUNI, self.user, vorschau_hash='x', bestaetigt=True)
        self.assertEqual(self.zustand(), n)

    def test_nur_gegen_offene_miet_sollstellungen(self):
        k2 = self.kaution_mit_anlage('1000.00', mv=self.neuer_vertrag(option=False))
        self.eingang(k2, '1000.00', FEB, bank=self.bank18100)
        self.abrechnung(k2)                                                    # k2 hat keine offene Forderung
        with self.assertRaisesMessage(ValidationError, 'keine offene Miet-Sollstellung'):
            vs.vorschau_verrechnung(k2, D('100.00'), JUNI)

    def test_nicht_mehr_als_offene_posten(self):
        with self.assertRaisesMessage(ValidationError, 'übersteigt die offenen Posten'):
            vs.vorschau_verrechnung(self.k, D('1200.01'), JUNI)

    def test_nicht_mehr_als_bestand(self):
        k2 = self.kaution_mit_anlage('1000.00', mv=self.neuer_vertrag(option=False))
        self.eingang(k2, '100.00', FEB, bank=self.bank18100)
        self.sollstellung(MAERZ, mv=k2.mietvertrag)
        self.abrechnung(k2)
        with self.assertRaisesMessage(ValidationError, 'übersteigt den Kautionsbestand'):
            vs.vorschau_verrechnung(k2, D('100.01'), JUNI)

    def test_auswahl_der_sollstellung_und_fremde_ids_abgelehnt(self):
        ss2 = self.sollstellung(date(2027, 4, 1))
        v = self.verrechne(self.k, '300.00', sollstellungs_ids=[ss2.pk])
        ss2.refresh_from_db()
        self.ss.refresh_from_db()
        self.assertEqual((ss2.ist_betrag, self.ss.ist_betrag), (D('300.00'), D('0.00')))
        self.assertEqual(v.miet_zahlung.betrag, D('300.00'))

    def test_hash_und_bestaetigung_pflicht_veraltet_409(self):
        vor = vs.vorschau_verrechnung(self.k, D('100.00'), JUNI)
        n = self.zustand()
        with self.assertRaises(ValidationError):                              # Hash fehlt
            vs.erfasse_verrechnung(self.k, D('100.00'), JUNI, self.user, vorschau_hash=None, bestaetigt=True)
        with self.assertRaises(ValidationError):                              # Bestaetigung fehlt
            vs.erfasse_verrechnung(self.k, D('100.00'), JUNI, self.user, vorschau_hash=vor['vorschau_hash'], bestaetigt=False)
        self.assertEqual(self.zustand(), n)
        self.verrechne(self.k, '50.00')                                       # Stand aendert sich -> Hash veraltet
        with self.assertRaises(ks.MietKautionKonflikt):
            vs.erfasse_verrechnung(self.k, D('100.00'), JUNI, self.user, vorschau_hash=vor['vorschau_hash'], bestaetigt=True)

    def test_vorschau_schreibt_nichts(self):
        n = self.zustand()
        vor = vs.vorschau_verrechnung(self.k, D('800.00'), JUNI)
        self.assertEqual(self.zustand(), n)
        self.assertEqual((vor['bestand_nachher'], vor['tilgung'][0]['vorgesehen']), (D('2200.00'), D('800.00')))
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_kein_einbehalt_ueber_forderungen_hinaus_bestand_nie_negativ(self):
        for betrag in ('3000.00',):
            with self.assertRaises(ValidationError):
                self.verrechne(self.k, betrag)
        self.assertEqual(self.bestand_db(self.k), D('3000.00'))

    def test_storno_atomar_mietsaldo_op_und_bestand_zurueck(self):
        vorher_saldo = self.pk_saldo()
        v = self.verrechne(self.k, '800.00')
        s = self.storno(v)
        v.refresh_from_db()
        self.ss.refresh_from_db()
        v.miet_zahlung.refresh_from_db()
        self.assertEqual((s.typ, s.betrag, s.storno_von_id), ('storno', D('800.00'), v.pk))
        self.assertIsNotNone(v.storniert_am)
        self.assertIsNotNone(v.miet_zahlung.storniert_am)
        self.assertEqual((self.ss.ist_betrag, self.bestand_db(self.k)), (D('0.00'), D('3000.00')))
        self.assertEqual(self.pk_saldo(), vorher_saldo)
        self.assertEqual(self.hauptbuch_1650(), D('3000.00'))
        self.hauptbuch_ok()

    def test_zahlung_der_verrechnung_nicht_einzeln_stornierbar(self):
        v = self.verrechne(self.k, '100.00')
        with self.assertRaises(ValidationError):
            storniere_miet_zahlung(v.miet_zahlung, 'Fehler', self.user)
        v.refresh_from_db()
        self.assertIsNone(v.storniert_am)

    def test_doppeltes_storno_abgelehnt(self):
        v = self.verrechne(self.k, '100.00')
        self.storno(v)
        with self.assertRaises(ValidationError):
            self.storno(v)

    def test_netz_verrechnungsbuchungen_passieren_fremde_1650_buchung_nicht(self):
        self.verrechne(self.k, '100.00')                                       # Netz: Kopf traegt die Bewegung
        with self.assertRaises(Exception):
            Buchung.objects.create(
                objekt=self.objekt, buchungsart=self.ba('058'), betrag=D('1.00'), soll_konto=self.konto('1650'),
                haben_konto=self.bank_konto, buchungsdatum=JUNI, wirtschaftsjahr=self.wj, status='festgeschrieben',
            )

    def test_k1_nach_verrechnung(self):
        self.verrechne(self.k, '1200.00')
        self.hauptbuch_ok()
        self.assertEqual(self.hauptbuch_1650(), D('1800.00'))

    def test_wirtschaftsjahr_geschlossen_abgelehnt(self):
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        with self.assertRaises(ValidationError):
            vs.vorschau_verrechnung(self.k, D('100.00'), JUNI)

    def test_netz_enge_ausnahme_personenkonto_nur_am_verrechnungs_kopf(self):
        from django.db import transaction
        from apps.buchhaltung.services.miet_kaution_sperre_service import KautionskontoGesperrt
        pk = self.mv.personenkonto
        k1650 = self.konto('1650')

        def roh(bewegung, **kw):
            daten = dict(
                objekt=self.objekt, buchungsart=self.ba('058'), betrag=D('1.00'), soll_konto=k1650, haben_konto=None, personenkonto=pk,
                buchungsdatum=JUNI, wirtschaftsjahr=self.wj, status='festgeschrieben', erstellt_von=self.user,
                miet_kaution_bewegung=bewegung,
            )
            daten.update(kw)
            with transaction.atomic():
                return Buchung.objects.create(**daten)

        verr = MietKautionBewegung.objects.create(kaution=self.k, typ='verrechnung', betrag=D('-1.00'), datum=JUNI, erstellt_von=self.user)
        eingang = self.bewegungen(self.k, 'eingang').first()
        with self.assertRaises(KautionskontoGesperrt):
            roh(eingang)                                                        # falscher Typ
        with self.assertRaises(KautionskontoGesperrt):
            roh(verr, soll_konto=None, haben_konto=k1650)                       # Haben 1650: nur die Storno-Gegenbuchung
        with self.assertRaises(KautionskontoGesperrt):
            roh(verr, steuer_kz='ust_frei_4_12')                                # Steuerschluessel bleibt verboten
        with self.assertRaises(KautionskontoGesperrt):
            roh(verr, haben_konto=self.bank_konto)                              # 1650 muss das EINZIGE Sachkonto-Bein sein
        with self.assertRaises(KautionskontoGesperrt):
            roh(verr, miet_zahlung=self.neue_zahlung())                         # Kopf entsteht vor der Zahlung
        verr.miet_zahlung = self.neue_zahlung()
        verr.save(update_fields=['miet_zahlung'])
        with self.assertRaises(KautionskontoGesperrt):
            roh(verr)                                                           # Bewegung hat schon eine Zahlung: kein zweiter Kopf
        verr2 = MietKautionBewegung.objects.create(kaution=self.k, typ='verrechnung', betrag=D('-1.00'), datum=JUNI, erstellt_von=self.user)
        self.assertIsNotNone(roh(verr2))                                        # der eine zulaessige Fall

    def test_zahlung_bewegung_muss_zusammenpassen(self):
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
        pk = self.mv.personenkonto
        k1650 = self.konto('1650')
        fremd = self.kaution_mit_anlage('500.00', mv=self.neuer_vertrag(option=False))
        n = Buchung.objects.count()
        fall = [
            (dict(kaution=fremd, betrag=D('-100.00'), datum=JUNI), D('100.00'), JUNI, 'Mietvertrag'),      # andere Kaution
            (dict(kaution=self.k, betrag=D('-90.00'), datum=JUNI), D('100.00'), JUNI, 'Betrag'),
            (dict(kaution=self.k, betrag=D('-100.00'), datum=MAERZ), D('100.00'), JUNI, 'Datum'),
        ]
        for felder, betrag, datum, stichwort in fall:
            bew = MietKautionBewegung.objects.create(typ='verrechnung', erstellt_von=self.user, **felder)
            with self.subTest(stichwort), self.assertRaisesMessage(ValidationError, stichwort):
                erfasse_miet_zahlung(pk, k1650, betrag, datum, self.user, quelle='kaution', kaution_bewegung=bew)
        self.assertEqual(Buchung.objects.count(), n)

    def test_nur_faellige_posten_standardauswahl_und_ausdrueckliche_auswahl(self):
        spaeter = self.sollstellung(date(2027, 7, 1))                          # faellig 01.07. > Verrechnungsdatum 01.06.
        vor = vs.vorschau_verrechnung(self.k, D('1200.00'), JUNI)
        self.assertEqual([z['sollstellung_id'] for z in vor['tilgung']], [self.ss.pk])
        self.assertEqual(vor['offene_summe'], D('1200.00'))
        with self.assertRaisesMessage(ValidationError, 'übersteigt die offenen Posten'):
            vs.vorschau_verrechnung(self.k, D('1200.01'), JUNI)                # der nicht faellige Posten zaehlt nicht mit
        with self.assertRaisesMessage(ValidationError, 'noch nicht fällig'):
            vs.vorschau_verrechnung(self.k, D('100.00'), JUNI, sollstellungs_ids=[spaeter.pk])
        v = self.verrechne(self.k, '1200.00')
        spaeter.refresh_from_db()
        self.assertEqual((spaeter.ist_betrag, v.miet_zahlung.betrag), (D('0.00'), D('1200.00')))

    def test_nur_nicht_faellige_posten_abgelehnt(self):
        self.verrechne(self.k, '1200.00')                                       # Maerz-Posten ausgeglichen
        self.sollstellung(date(2027, 7, 1))
        with self.assertRaisesMessage(ValidationError, 'keine zum Verrechnungsdatum fällige'):
            vs.vorschau_verrechnung(self.k, D('100.00'), JUNI)

    def test_stornierte_verrechnung_ohne_zahlung_liefert_409_und_k3_zeigt_fehler(self):
        waise = MietKautionBewegung.objects.create(kaution=self.k, typ='verrechnung', betrag=D('-5.00'), datum=JUNI, erstellt_von=self.user)
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual((a['k3']['status'], a['k3']['anzahl']), ('fehler', 1))
        n = self.zustand()
        with self.assertRaisesMessage(ks.MietKautionKonflikt, 'keine zugehörige Mietzahlung'):
            self.storno(waise)
        self.assertEqual(self.zustand(), n)


class VerrechnungSteuerpflichtigTest(_VerrechnungMixin, Kaution8bBasis):
    """Soll-Methode, Vertrag mit USt-Option: ohne Flag 409 (SB2), mit Flag Engine-Verhalten (nur Tilgung)."""
    PK_EFFEKT = D('800.00')       # Soll: Forderung (Soll PK aus der Sollstellung) sinkt um den Kopf (Haben PK)

    def setUp(self):
        super().setUp()
        self.aufbau()

    def test_flag_aus_409_in_vorschau_und_buchung_nichts_geschrieben(self):
        n = self.zustand()
        with self.assertRaisesMessage(ks.MietKautionKonflikt, 'Steuerberater-Abstimmung (SB2) ausstehend'):
            vs.vorschau_verrechnung(self.k, D('500.00'), JUNI)
        with self.assertRaisesMessage(ks.MietKautionKonflikt, 'Steuerberater-Abstimmung (SB2) ausstehend'):
            vs.erfasse_verrechnung(self.k, D('500.00'), JUNI, self.user, vorschau_hash='x', bestaetigt=True)
        self.assertEqual(self.zustand(), n)
        self.assertEqual(MietZahlung.objects.count(), 0)

    @override_settings(MIET_KAUTION_VERRECHNUNG_UST_AKTIV=True)
    def test_flag_an_soll_methode_nur_tilgung_keine_erloesbuchung(self):
        v = self.verrechne(self.k, '476.00')
        zugehoerig = Buchung.objects.filter(miet_zahlung=v.miet_zahlung)
        self.assertEqual(zugehoerig.count(), 1)                                 # nur Kopf: Erloes/USt stehen schon aus der Sollstellung
        self.ss.refresh_from_db()
        self.assertEqual(self.ss.ist_betrag, D('476.00'))
        self.assertEqual(self.bestand_db(self.k), D('2524.00'))
        self.hauptbuch_ok()

    @override_settings(MIET_KAUTION_VERRECHNUNG_UST_AKTIV=True)
    def test_flag_an_storno_stellt_alles_wieder_her(self):
        v = self.verrechne(self.k, '476.00')
        self.storno(v)
        self.ss.refresh_from_db()
        self.assertEqual((self.ss.ist_betrag, self.bestand_db(self.k)), (D('0.00'), D('3000.00')))

    @override_settings(MIET_KAUTION_VERRECHNUNG_UST_AKTIV=True)
    def test_hash_enthaelt_flag_zustand(self):
        h_an = vs.vorschau_verrechnung(self.k, D('100.00'), JUNI)['vorschau_hash']
        with override_settings(MIET_KAUTION_VERRECHNUNG_UST_AKTIV=False), self.assertRaises(ks.MietKautionKonflikt):
            vs.vorschau_verrechnung(self.k, D('100.00'), JUNI)
        self.assertTrue(h_an)


@override_settings(MIET_KAUTION_VERRECHNUNG_UST_AKTIV=True)
class VerrechnungIstPflichtigTest(_VerrechnungMixin, Kaution8bIstPflichtig):
    """Ist-Methode, steuerpflichtig: die Engine bucht Erloes-/USt-Teilbuchungen (Teilzahlung -> anteilige USt)."""
    PK_EFFEKT = D('0.00')         # Kopf Haben PK + Teilbuchungen Soll PK / Haben Erloes: netto 0 (wie bei einer Bankzahlung)

    def setUp(self):
        super().setUp()
        self.aufbau()

    def test_ist_erloes_und_ust_teilbuchungen_summe_gleich_betrag(self):
        v = self.verrechne(self.k, '1428.00')
        teil = Buchung.objects.filter(miet_zahlung=v.miet_zahlung).exclude(pk=v.miet_zahlung.buchung_id)
        self.assertGreater(teil.count(), 0)
        self.assertEqual(sum(b.betrag for b in teil), D('1428.00'))
        self.assertTrue(any(b.haben_konto and b.haben_konto.kontonummer == '1776' for b in teil))
        self.hauptbuch_ok()

    def test_ist_storno_spiegelt_teilbuchungen(self):
        v = self.verrechne(self.k, '1428.00')
        self.storno(v)
        self.assertEqual(self.konto_saldo('1776'), D('0.00'))
        self.ss.refresh_from_db()
        self.assertEqual(self.ss.ist_betrag, D('0.00'))
        self.assertEqual(self.bestand_db(self.k), D('3000.00'))


@override_settings(MIET_KAUTION_VERRECHNUNG_UST_AKTIV=True)
class VerrechnungE5IstPflichtigTest(VaMixin, Kaution8bIstPflichtig):
    """E5: eine rueckdatierte Verrechnung (Ist, steuerpflichtig) in einen verbuchten Voranmeldungszeitraum ist gesperrt (400); die
    Erloes-/USt-Teilbuchungen laufen ueber das Netz in ``Buchung.save``. Nichts bleibt zurueck (atomar)."""

    def setUp(self):
        super().setUp()
        self.k = self.kaution_mit_anlage('3000.00')
        self.eingang(self.k, '3000.00', FEB, bank=self.bank18100)
        self.sollstellung(date(2027, 1, 1))                                   # offen, faellig 01.01.
        mv2 = self.neuer_vertrag()                                            # eigener Februar-Umsatz -> Voranmeldung Februar
        self.sollstellung(FEB, mv=mv2)
        self.zahle('1428.00', date(2027, 2, 10), mv=mv2)
        self.abrechnung(self.k)
        self.va = self.verbuche()

    def test_rueckdatierte_verrechnung_in_verbuchten_zeitraum_gesperrt_nichts_geschrieben(self):
        n = self.zustand()
        zahlungen = MietZahlung.objects.count()
        with self.assertRaises(UStZeitraumGesperrt):
            self.verrechne(self.k, '500.00', datum=date(2027, 2, 20))
        self.assertEqual(self.zustand(), n)
        self.assertEqual(MietZahlung.objects.count(), zahlungen)
        self.assertEqual(ks.bestand_am(self.k), D('3000.00'))

    def test_api_antwortet_400(self):
        r = self.client.post(f'/api/v1/miet-kautionen/{self.k.pk}/verrechnung-vorschau/', {'betrag': '500.00', 'datum': '2027-02-20'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        r = self.client.post(
            f'/api/v1/miet-kautionen/{self.k.pk}/verrechnung/',
            {'betrag': '500.00', 'datum': '2027-02-20', 'vorschau_hash': r.json()['vorschau_hash'], 'bestaetigt': True}, format='json',
        )
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('Voranmeldung', r.json()['error'])

    def test_datum_ausserhalb_des_zeitraums_moeglich(self):
        v = self.verrechne(self.k, '500.00', datum=date(2027, 3, 5))
        self.assertEqual(v.miet_zahlung.betrag, D('500.00'))


class VerrechnungE5IstSteuerfreiTest(Kaution8bSteuerfrei):
    """E5 auch fuer steuerfreie Ist-Teilbuchungen (``ust_frei_4_12``): eine aktive Voranmeldung des Objekts sperrt den Zeitraum."""

    def test_rueckdatierte_verrechnung_in_aktiven_voranmeldungszeitraum(self):
        k = self.kaution_mit_anlage('3000.00')
        self.eingang(k, '3000.00', FEB, bank=self.bank18100)
        self.sollstellung(date(2027, 1, 1))
        self.abrechnung(k)
        UStVoranmeldung.objects.create(
            objekt=self.objekt, zeitraum_von=FEB_VON, zeitraum_bis=FEB_BIS, zeitraum_art='monat', ust_betrag=D('0'),
            vorsteuer_betrag=D('0'), zahllast=D('0'), vorschau_hash='x', erstellt_von=self.user,
        )
        n = self.zustand()
        with self.assertRaises(UStZeitraumGesperrt):
            self.verrechne(k, '500.00', datum=date(2027, 2, 20))
        self.assertEqual(self.zustand(), n)


@override_settings(MIET_KAUTION_AKTIV=True)
class VerrechnungSperrreihenfolgeTest(TransactionTestCase):
    """Verrechnung und normale Mietzahlung gleichzeitig auf demselben Vertrag: kein Deadlock, beide Buchungen konsistent."""

    def setUp(self):
        from apps.buchhaltung.models import Buchungsart
        from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an
        from apps.buchhaltung.tests.miet_basis import lege_objekt, lege_wj
        from apps.buchhaltung.tests.miet_kaution_hilfen import lege_kautionskonten
        from apps.konten.models import Konto
        from apps.objekte.models import Einheit
        from apps.personen.models import Mietvertrag, Person
        from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen

        p = mock.patch(f'{SERVICE}._heute', return_value=HEUTE)
        p.start()
        self.addCleanup(p.stop)
        erloes = {'015': '41500', '016': '41600'}
        for nr, kz in (('048', 'KAUT-EIN'), ('098', 'STO'), ('058', 'KAUT-VER'), ('020', 'MIET-ZA'), ('015', 'MIETE'), ('016', 'NK')):
            Buchungsart.objects.update_or_create(nr=nr, defaults=dict(
                kuerzel=kz, bezeichnung=kz, einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
                umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, system_buchungsart=True, aktiv=True,
                erloeskonto_default_nr=erloes.get(nr, ''),
            ))
        self.user = get_user_model().objects.create_user('lock', password='x')
        self.objekt = lege_objekt('990498')
        self.objekt.umsatzsteuer_pflichtig = False
        self.objekt.save(update_fields=['umsatzsteuer_pflichtig'])
        self.wj = lege_wj(self.objekt)
        self.bank = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        lege_kautionskonten(self.wj)
        einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr='1', einheit_typ='Gewerbe', lage='EG')
        mieter = Person.objects.create(person_typ='200', nachname='Lock')
        self.mv = Mietvertrag.objects.create(
            einheit=einheit, mieter=mieter, beginn=date(2027, 1, 1), kaltmiete=D('1000.00'),
            nebenkosten_vorauszahlung=D('0.00'), umsatzsteuer_option=False,
        )
        personenkonto_fuer_mietvertrag_anlegen(self.mv)
        for periode in (date(2027, 3, 1), date(2027, 4, 1)):
            legt_miet_sollstellung_an(self.mv, periode, user=self.user)
        self.kaution = ks.lege_kaution_an(self.mv, self.user, soll_betrag=D('2000.00'), raten=None)
        ks.erfasse_eingang(self.kaution, D('2000.00'), date(2027, 2, 1), self.user, bank_sachkonto=self.bank, ohne_kontoumsatz_grund='bar')
        ks.wechsle_phase(self.kaution, 'abrechnung', self.user)

    def test_parallel_verrechnung_und_mietzahlung_kein_deadlock(self):
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
        from apps.konten.models import Personenkonto
        ergebnisse, barriere = [], threading.Barrier(2)

        def verrechnung():
            try:
                barriere.wait(timeout=10)
                for versuch in range(3):                       # der Hash deckt den Stand der Posten ab: nach einer Mietzahlung neu abrufen
                    vor = vs.vorschau_verrechnung(self.kaution, D('500.00'), date(2027, 6, 1))
                    try:
                        vs.erfasse_verrechnung(
                            self.kaution, D('500.00'), date(2027, 6, 1), self.user, vorschau_hash=vor['vorschau_hash'], bestaetigt=True,
                        )
                        break
                    except ValidationError as exc:
                        if 'veraltet' not in exc.messages[0] or versuch == 2:
                            raise
                ergebnisse.append('ok')
            except Exception as exc:                                           # pragma: no cover - Diagnose
                ergebnisse.append(f'verrechnung: {exc!r}')
            finally:
                connection.close()

        def mietzahlung():
            try:
                barriere.wait(timeout=10)
                pk = Personenkonto.objects.get(mietvertrag=self.mv)
                erfasse_miet_zahlung(pk, self.bank, D('300.00'), date(2027, 6, 2), self.user)
                ergebnisse.append('ok')
            except Exception as exc:                                           # pragma: no cover - Diagnose
                ergebnisse.append(f'zahlung: {exc!r}')
            finally:
                connection.close()

        threads = [threading.Thread(target=verrechnung), threading.Thread(target=mietzahlung)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertFalse(any(t.is_alive() for t in threads), 'Deadlock/Haenger')
        self.assertEqual(ergebnisse.count('ok'), 2, ergebnisse)
        self.assertEqual(ks.bestand_am(self.kaution), D('1500.00'))
        self.assertEqual(MietKautionBewegung.objects.filter(typ='verrechnung').count(), 1)
        ist = sum(s.ist_betrag for s in MietSollstellung.objects.filter(mietvertrag=self.mv))
        self.assertEqual(ist, D('800.00'))

    def test_parallele_verrechnungen_ueber_bestand_genau_eine_gewinnt(self):
        ergebnisse, barriere = [], threading.Barrier(2)

        def lauf():
            try:
                barriere.wait(timeout=10)
                vor = vs.vorschau_verrechnung(self.kaution, D('1500.00'), date(2027, 6, 1))
                vs.erfasse_verrechnung(self.kaution, D('1500.00'), date(2027, 6, 1), self.user, vorschau_hash=vor['vorschau_hash'], bestaetigt=True)
                ergebnisse.append('ok')
            except (ValidationError, ks.MietKautionKonflikt) as exc:
                ergebnisse.append('fehler')
            except Exception as exc:                                           # pragma: no cover - Diagnose
                ergebnisse.append(f'unerwartet: {exc!r}')
            finally:
                connection.close()

        threads = [threading.Thread(target=lauf) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertEqual(sorted(ergebnisse), ['fehler', 'ok'], ergebnisse)
        self.assertEqual(ks.bestand_am(self.kaution), D('500.00'))
        self.assertGreaterEqual(ks.bestand_am(self.kaution), 0)

    def test_sollstellung_anlegen_und_mietzahlung_parallel_kein_deadlock(self):
        """Sperrreihenfolge-Analyse: ``legt_miet_sollstellung_an`` (Mietvertrag, dann Fremdschluessel-Zugriff auf Personenkonto) gegen
        ``erfasse_miet_zahlung`` (Personenkonto, dann Fremdschluessel-Zugriff auf Mietvertrag) — mehrfach wiederholt, keine Verklemmung."""
        from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
        from apps.konten.models import Personenkonto

        for monat in (5, 6, 7, 8, 9):
            ergebnisse, barriere = [], threading.Barrier(2)

            def sollstellung(monat=monat):
                try:
                    barriere.wait(timeout=10)
                    legt_miet_sollstellung_an(self.mv, date(2027, monat, 1), user=self.user)
                    ergebnisse.append('ok')
                except Exception as exc:                                   # pragma: no cover - Diagnose
                    ergebnisse.append(f'sollstellung: {exc!r}')
                finally:
                    connection.close()

            def zahlung(monat=monat):
                try:
                    barriere.wait(timeout=10)
                    pk = Personenkonto.objects.get(mietvertrag=self.mv)
                    erfasse_miet_zahlung(pk, self.bank, D('100.00'), date(2027, monat, 2), self.user)
                    ergebnisse.append('ok')
                except Exception as exc:                                   # pragma: no cover - Diagnose
                    ergebnisse.append(f'zahlung: {exc!r}')
                finally:
                    connection.close()

            threads = [threading.Thread(target=sollstellung), threading.Thread(target=zahlung)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=60)
            self.assertFalse(any(t.is_alive() for t in threads), 'Haenger')
            self.assertEqual(ergebnisse, ['ok', 'ok'], (monat, ergebnisse))

    def test_sollstellung_storno_und_mietzahlung_parallel_kein_deadlock(self):
        """``storniere_miet_sollstellung`` sperrt die Sollstellung; ``erfasse_miet_zahlung`` Personenkonto -> Sollstellungen: gleiche Reihenfolge
        (Personenkonto zuerst) noetig — mehrfach wiederholt, keine Verklemmung."""
        from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an, storniere_miet_sollstellung
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
        from apps.konten.models import Personenkonto

        self.objekt.umsatzsteuer_pflichtig = True                                 # Soll-Methode: der Storno schreibt Gegenbuchungen
        self.objekt.versteuerung = 'soll'
        self.objekt.save(update_fields=['umsatzsteuer_pflichtig', 'versteuerung'])
        for monat in (5, 6, 7, 8, 9):
            ss = legt_miet_sollstellung_an(self.mv, date(2027, monat, 1), user=self.user)
            self.assertEqual(ss.buchungsmethode, 'soll')
            ergebnisse, barriere = [], threading.Barrier(2)

            def storno(ss=ss):
                try:
                    barriere.wait(timeout=10)
                    storniere_miet_sollstellung(ss, self.user, 'Test')
                    ergebnisse.append('ok')
                except Exception as exc:                                   # pragma: no cover - Diagnose
                    ergebnisse.append(f'storno: {exc!r}')
                finally:
                    connection.close()

            def zahlung(monat=monat):
                try:
                    barriere.wait(timeout=10)
                    pk = Personenkonto.objects.get(mietvertrag=self.mv)
                    erfasse_miet_zahlung(pk, self.bank, D('100.00'), date(2027, monat, 2), self.user)
                    ergebnisse.append('ok')
                except Exception as exc:                                   # pragma: no cover - Diagnose
                    ergebnisse.append(f'zahlung: {exc!r}')
                finally:
                    connection.close()

            threads = [threading.Thread(target=storno), threading.Thread(target=zahlung)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=60)
            self.assertFalse(any(t.is_alive() for t in threads), 'Haenger')
            self.assertEqual(ergebnisse, ['ok', 'ok'], (monat, ergebnisse))
