"""Stufe 4a-1: Modelle MietZahlung / MietZahlungZuordnung, neue Checks an den Stufe-3-Tabellen, Belegnummer."""
import uuid
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import ProtectedError

from apps.buchhaltung.models import (
    Buchung, LastschriftLauf, MietSollstellung, MietSollstellungPosition, MietZahlung, MietZahlungZuordnung,
)
from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an
from apps.buchhaltung.services.zahlungsbeleg_service import naechste_zahlungsbelegnr, zahlungsbeleg_praefix
from apps.buchhaltung.tests.miet_basis import D, MietZahlungBasis, lege_objekt, lege_wj

FEB = date(2027, 2, 1)


def verletzt(testcase, aktion):
    """Fuehrt ``aktion`` aus und erwartet eine Constraint-Verletzung (Savepoint, damit der Test weiterlaeuft)."""
    with testcase.assertRaises(IntegrityError):
        with transaction.atomic():
            aktion()


class BuchungMietZahlungFeldTest(MietZahlungBasis):
    def test_miet_zahlung_default_null(self):
        b = self.neue_kopfbuchung()
        self.assertIsNone(b.miet_zahlung_id)

    def test_related_names(self):
        z = self.neue_zahlung()
        self.assertEqual(list(self.mv.miet_zahlungen.all()), [z])
        self.assertEqual(list(self.mv.personenkonto.miet_zahlungen.all()), [z])
        self.assertEqual(list(self.objekt.miet_zahlungen.all()), [z])
        self.assertEqual(list(z.buchungen.all()), [z.buchung])
        self.assertEqual(z.buchung.miet_zahlung_kopf, z)

    def test_zahlung_mit_buchungen_nicht_loeschbar(self):
        z = self.neue_zahlung()
        with self.assertRaises(ProtectedError):
            z.delete()
        # Kopfbuchung ist durch die Zahlung (OneToOne) geschuetzt
        with self.assertRaises(ProtectedError):
            z.buchung.delete()


class MietZahlungConstraintTest(MietZahlungBasis):
    def test_betrag_muss_positiv_sein(self):
        for betrag in ('0.00', '-5.00'):
            verletzt(self, lambda b=betrag: self.neue_zahlung(betrag=b))

    def test_betrag_zugeordnet_grenzen(self):
        z = self.neue_zahlung('100.00')
        verletzt(self, lambda: MietZahlung.objects.filter(pk=z.pk).update(betrag_zugeordnet=D('100.01')))
        verletzt(self, lambda: MietZahlung.objects.filter(pk=z.pk).update(betrag_zugeordnet=D('-0.01')))
        # Randwerte sind erlaubt
        MietZahlung.objects.filter(pk=z.pk).update(betrag_zugeordnet=D('100.00'))
        MietZahlung.objects.filter(pk=z.pk).update(betrag_zugeordnet=D('0.00'))

    def test_idempotenz_schluessel_unique_und_mehrfach_null(self):
        schluessel = uuid.uuid4()
        self.neue_zahlung('10.00', idempotenz_schluessel=schluessel)
        verletzt(self, lambda: self.neue_zahlung('10.00', idempotenz_schluessel=schluessel))
        # NULL darf beliebig oft vorkommen
        self.neue_zahlung('10.00')
        self.neue_zahlung('10.00')
        self.assertEqual(MietZahlung.objects.filter(idempotenz_schluessel__isnull=True).count(), 2)

    def test_kontoumsatz_nur_einmal(self):
        ku = self.neuer_kontoumsatz()
        z = self.neue_zahlung(kontoumsatz=ku)
        self.assertEqual(ku.miet_zahlung, z)
        verletzt(self, lambda: self.neue_zahlung(kontoumsatz=ku))

    def test_kopfbuchung_nur_einer_zahlung(self):
        z = self.neue_zahlung()
        verletzt(self, lambda: MietZahlung.objects.create(
            objekt=self.objekt, personenkonto=self.mv.personenkonto, mietvertrag=self.mv, buchung=z.buchung,
            betrag=D('5.00'), zahlungsdatum=FEB, erstellt_von=self.user,
        ))

    def _lauf(self):
        return LastschriftLauf.objects.create(
            objekt=self.objekt, faelligkeitsdatum=FEB, erstellt_von=self.user,
        )

    def test_lastschrift_lauf_vertrag_unique(self):
        lauf = self._lauf()
        self.neue_zahlung('10.00', quelle='lastschrift', lastschrift_lauf=lauf)
        verletzt(self, lambda: self.neue_zahlung('10.00', quelle='lastschrift', lastschrift_lauf=lauf))

    def test_lastschrift_unique_erlaubt_anderen_vertrag_anderen_lauf_und_null(self):
        lauf = self._lauf()
        lauf2 = self._lauf()
        mv2 = self.neuer_vertrag()
        self.neue_zahlung('10.00', quelle='lastschrift', lastschrift_lauf=lauf)
        self.neue_zahlung('10.00', mv=mv2, quelle='lastschrift', lastschrift_lauf=lauf)
        self.neue_zahlung('10.00', quelle='lastschrift', lastschrift_lauf=lauf2)
        # ohne Lauf (manuell) beliebig viele je Vertrag
        self.neue_zahlung('10.00')
        self.neue_zahlung('10.00')
        self.assertEqual(MietZahlung.objects.filter(mietvertrag=self.mv).count(), 4)


class GuthabenPropertyTest(MietZahlungBasis):
    def test_guthaben_aktiv(self):
        z = self.neue_zahlung('1500.00')
        self.assertEqual(z.guthaben, D('1500.00'))
        z.betrag_zugeordnet = D('1428.00')
        self.assertEqual(z.guthaben, D('72.00'))
        z.betrag_zugeordnet = D('1500.00')
        self.assertEqual(z.guthaben, D('0.00'))

    def test_guthaben_null_bei_storniert_und_zurueckgegeben(self):
        z = self.neue_zahlung('1500.00')
        for st in ('storniert', 'zurueckgegeben'):
            z.status = st
            self.assertEqual(z.guthaben, D('0.00'), st)


class ZuordnungConstraintTest(MietZahlungBasis):
    def setUp(self):
        super().setUp()
        self.ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        self.pos = self.ss.positionen.get(ba__nr='015')   # 1000 / 190 / 1190
        self.z = self.neue_zahlung('1428.00')

    def zuordnung(self, betrag='100.00', netto='84.03', ust='15.97', **extra):
        return MietZahlungZuordnung.objects.create(
            zahlung=self.z, sollstellung=self.ss, position=self.pos,
            betrag=D(betrag), netto_teil=D(netto), ust_teil=D(ust), **extra,
        )

    def test_gueltige_zuordnung_und_related_names(self):
        zu = self.zuordnung()
        self.assertEqual(zu.tilgungsstufe, 'hauptforderung')
        self.assertIsNone(zu.storniert_am)
        self.assertEqual(list(self.z.zuordnungen.all()), [zu])
        self.assertEqual(list(self.ss.zuordnungen.all()), [zu])
        self.assertEqual(list(self.pos.zuordnungen.all()), [zu])

    def test_betrag_positiv(self):
        verletzt(self, lambda: self.zuordnung(betrag='0.00', netto='0.00', ust='0.00'))

    def test_teile_nicht_negativ(self):
        verletzt(self, lambda: self.zuordnung(betrag='100.00', netto='-10.00', ust='110.00'))
        verletzt(self, lambda: self.zuordnung(betrag='100.00', netto='110.00', ust='-10.00'))

    def test_betrag_ist_netto_plus_ust(self):
        verletzt(self, lambda: self.zuordnung(betrag='100.00', netto='84.03', ust='15.98'))

    def test_netto_ust_null_teil_erlaubt(self):
        self.zuordnung(betrag='50.00', netto='50.00', ust='0.00')

    def test_zuordnung_schuetzt_sollstellung_und_position(self):
        self.zuordnung()
        with self.assertRaises(ProtectedError):
            self.pos.delete()
        with self.assertRaises(ProtectedError):
            self.ss.delete()


class Stufe3IstBetragConstraintTest(MietZahlungBasis):
    def setUp(self):
        super().setUp()
        self.ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)   # brutto 1428
        self.pos = self.ss.positionen.get(ba__nr='015')                    # brutto 1190

    def test_ist_betrag_grenzen_sollstellung(self):
        qs = MietSollstellung.objects.filter(pk=self.ss.pk)
        verletzt(self, lambda: qs.update(ist_betrag=D('1428.01')))
        verletzt(self, lambda: qs.update(ist_betrag=D('-0.01')))
        qs.update(ist_betrag=D('1428.00'))
        qs.update(ist_betrag=D('0.00'))

    def test_ist_split_grenzen_position(self):
        qs = MietSollstellungPosition.objects.filter(pk=self.pos.pk)
        verletzt(self, lambda: qs.update(ist_betrag_split=D('1190.01')))
        verletzt(self, lambda: qs.update(ist_betrag_split=D('-0.01')))
        qs.update(ist_betrag_split=D('1190.00'))
        qs.update(ist_betrag_split=D('0.00'))


class ZahlungsbelegnrTest(MietZahlungBasis):
    def test_praefix(self):
        self.assertEqual(zahlungsbeleg_praefix(2027), 'MZ-2027-')

    def test_erste_nummer_und_fortlaufend(self):
        self.assertEqual(naechste_zahlungsbelegnr(self.objekt, 2027), 'MZ-2027-000001')
        Buchung.objects.create(
            objekt=self.objekt, betrag=D('1.00'), buchungsdatum=FEB, belegnr='MZ-2027-000001',
            status='festgeschrieben', erstellt_von=self.user,
        )
        self.assertEqual(naechste_zahlungsbelegnr(self.objekt, 2027), 'MZ-2027-000002')

    def test_je_jahr_und_objekt_getrennt(self):
        Buchung.objects.create(
            objekt=self.objekt, betrag=D('1.00'), buchungsdatum=FEB, belegnr='MZ-2027-000007',
            status='festgeschrieben', erstellt_von=self.user,
        )
        self.assertEqual(naechste_zahlungsbelegnr(self.objekt, 2027), 'MZ-2027-000008')
        self.assertEqual(naechste_zahlungsbelegnr(self.objekt, 2028), 'MZ-2028-000001')
        anderes = lege_objekt('990499')
        self.assertEqual(naechste_zahlungsbelegnr(anderes, 2027), 'MZ-2027-000001')

    def test_andere_belegnummern_stoeren_nicht(self):
        Buchung.objects.create(
            objekt=self.objekt, betrag=D('1.00'), buchungsdatum=FEB, belegnr='RE-2027-000009',
            status='festgeschrieben', erstellt_von=self.user,
        )
        self.assertEqual(naechste_zahlungsbelegnr(self.objekt, 2027), 'MZ-2027-000001')
