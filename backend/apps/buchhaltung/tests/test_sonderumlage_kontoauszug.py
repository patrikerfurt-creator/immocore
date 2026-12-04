"""
Tests: Kontoauszug der Einzelabrechnung weist die Sonderumlage-Zahlung (BA 930)
als eigene Gruppe aus (Phase 6, R9 Zahlungs-Seite). Die Soll-Seite ist
unveraendert (berechne_hausgeld_soll, siehe test_einzelabrechnung_service).
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from apps.buchhaltung.models import (
    Buchung, Buchungsart, SollstellungSplit, SollstellungZahlung,
)
from apps.buchhaltung.services.jahresabrechnung.einzelabrechnung_service import (
    berechne_hausgeld_soll,
)
from apps.buchhaltung.services.jahresabrechnung.pdf_service import _kontoauszug_gruppen

from .test_einzelabrechnung_service import EinzelAbrechnungServiceTestBase


class SonderumlageKontoauszugTest(EinzelAbrechnungServiceTestBase):
    def setUp(self):
        super().setUp()
        self.ba_900, _ = Buchungsart.objects.get_or_create(
            nr='900', defaults=dict(bezeichnung='Hausgeld'))
        self.ba_930, _ = Buchungsart.objects.get_or_create(
            nr='930', defaults=dict(bezeichnung='Sonderumlage'))
        self.ea = SimpleNamespace(eigentumsverhaeltnis=self.ev1)

    def _buchung(self, betrag, datum):
        return Buchung.objects.create(
            objekt=self.objekt, betrag=Decimal(betrag), buchungsdatum=datum,
            status='festgeschrieben', buchungstext='Zahlung')

    def _hausgeld_zahlung(self):
        ss = self._create_soll(self.ev1, '300.00', date(2025, 1, 1))
        split = SollstellungSplit.objects.create(
            sollstellung=ss, ba=self.ba_900, betrag=Decimal('300.00'))
        return SollstellungZahlung.objects.create(
            sollstellung=ss, split=split,
            buchung=self._buchung('300.00', date(2025, 1, 5)),
            betrag=Decimal('300.00'), erstellt_von=self.user)

    def _su_zahlung(self):
        ss = self._create_soll(self.ev1, '500.00', date(2025, 3, 1), typ='sonderumlage')
        ss.ba = self.ba_930
        ss.save(update_fields=['ba'])
        return SollstellungZahlung.objects.create(
            sollstellung=ss, split=None,
            buchung=self._buchung('500.00', date(2025, 3, 10)),
            betrag=Decimal('500.00'), erstellt_von=self.user)

    def test_sonderumlage_eigene_gruppe_930(self):
        self._hausgeld_zahlung()
        self._su_zahlung()
        gruppen = {g['ba_nr']: g for g in _kontoauszug_gruppen(self.ea, self.wj)}
        self.assertEqual(set(gruppen), {'900', '930'})
        su = gruppen['930']
        self.assertEqual(su['label'], 'Sonderumlage')
        self.assertEqual(len(su['zeilen']), 1)
        self.assertEqual(su['zeilen'][0]['betrag'], '500,00')
        self.assertEqual(su['zeilen'][0]['datum'], '10.03.2025')
        self.assertEqual(su['summe'], '500,00')
        self.assertTrue(su['zeilen'][0]['bemerkung'].startswith('Sonderumlage 03/2025'))

    def test_hausgeld_gruppe_unveraendert(self):
        self._hausgeld_zahlung()
        self._su_zahlung()
        gruppen = {g['ba_nr']: g for g in _kontoauszug_gruppen(self.ea, self.wj)}
        hg = gruppen['900']
        self.assertEqual(hg['label'], 'Hausgeld')
        self.assertEqual(len(hg['zeilen']), 1)
        self.assertEqual(hg['summe'], '300,00')

    def test_nur_hausgeld_keine_930_gruppe(self):
        self._hausgeld_zahlung()
        nrs = [g['ba_nr'] for g in _kontoauszug_gruppen(self.ea, self.wj)]
        self.assertEqual(nrs, ['900'])

    def test_soll_seite_unveraendert_durch_zahlungsausweis(self):
        self._hausgeld_zahlung()
        self._su_zahlung()
        # Soll = Hausgeld 300 + Sonderumlage 500 (bereits in der Spitze enthalten)
        self.assertEqual(
            berechne_hausgeld_soll(self.ev1.einheit, self.wj), Decimal('800.00'))
