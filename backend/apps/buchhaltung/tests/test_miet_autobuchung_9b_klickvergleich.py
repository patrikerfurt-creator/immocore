"""Stufe 4f-9b: Das Ergebnis der Auto-Buchung ist Zeile fuer Zeile IDENTISCH zum Klick-Weg (E-Banking verbuchen, Debitor, Standard-Tilgung).

Gleiche Fixture: der Klick laeuft in einem Savepoint (echter REST-Endpunkt), wird zurueckgerollt, danach bucht der Lauf. Verglichen werden
Buchungen (BA, Konten, Betraege, Steuerschluessel, USt-Satz, Beleg, Daten, Parent), Zuordnungen (Position, Netto/USt, Tilgungsstufe),
Zahlungsfelder, Kontoumsatz-Stand und Sollstellungs-Tilgung. Die EINZIGEN gewollten Abweichungen: Benutzer (System-User) und der Verweis
„Auto-Buchung, Regel vX“ im Text der Kopfbuchung.
"""
from datetime import date

from apps.buchhaltung.tests.miet_autobuchung_9b_hilfen import (
    ScharfBasis, ScharfSollFreiBasis, ScharfSollUstBasis, ScharfUstBasis, svc,
)


class KlickVergleichMixin:

    def vergleiche(self, ku, ist_methode=True, erwartete_buchungen=None):
        klick = self.klick_snapshot(ku)
        self.assertIsNone(self.zahlung_zu(ku))                       # Savepoint wirklich zurueckgerollt
        self.assertEqual(self.frisch(ku).status, 'vorschlag')
        self.lauf()
        auto = self.snapshot(ku.pk)
        for schluessel in ('zahlung', 'buchungen', 'zuordnungen', 'kontoumsatz', 'sollstellungen'):
            self.assertEqual(auto[schluessel], klick[schluessel], schluessel)
        self.assertEqual(auto['kopf_text'], f"{klick['kopf_text']} — Auto-Buchung, Regel v{svc.regel_version()}")
        if erwartete_buchungen is not None:
            self.assertEqual(len(auto['buchungen']), erwartete_buchungen)
        self.assert_bilanz(self.zahlung_zu(ku), ist_methode=ist_methode)
        return auto


class IstSteuerfreiTest(KlickVergleichMixin, ScharfBasis):

    def test_identisch_zum_klick(self):
        self.sollstellung()
        auto = self.vergleiche(self.ku(vz='Miete Februar'), erwartete_buchungen=1 + 2)     # Kopf + 2 Positionen (netto), keine USt
        self.assertEqual({b[10] for b in auto['buchungen']}, {'ust_frei_4_12', ''})

    def test_zwei_sollstellungen_aelteste_zuerst_identisch(self):
        self.sollstellung(periode=date(2027, 1, 1))
        self.sollstellung()
        self.vergleiche(self.ku(betrag='1200.00'), erwartete_buchungen=3)

    def test_zwei_perioden_in_einer_zahlung_identisch(self):
        self.sollstellung(periode=date(2027, 1, 1))
        self.sollstellung()
        ku = self.ku(betrag='2400.00')
        self.vergleiche(ku, erwartete_buchungen=1 + 4)


class IstSteuerpflichtigTest(KlickVergleichMixin, ScharfUstBasis):

    def test_identisch_zum_klick_mit_ust(self):
        from django.test import override_settings
        self.sollstellung()
        ku = self.ku(betrag='1428.00', vz='Miete Februar')
        with override_settings(MIET_AUTOBUCHUNG_UST_AKTIV=True):
            auto = self.vergleiche(ku, erwartete_buchungen=1 + 4)                  # Kopf + (netto + USt) je Position
        self.assertIn('ust_pflichtig', {b[10] for b in auto['buchungen']})


class SollMethodeTest(KlickVergleichMixin, ScharfSollUstBasis):

    def test_soll_steuerpflichtig_identisch_zum_klick(self):
        self.sollstellung()
        auto = self.vergleiche(self.ku(betrag='1428.00'), ist_methode=False, erwartete_buchungen=1)      # nur die Kopfbuchung
        self.assertEqual(len(auto['zuordnungen']), 2)


class SollMethodeSteuerfreiTest(KlickVergleichMixin, ScharfSollFreiBasis):

    def test_soll_steuerfrei_identisch_zum_klick(self):
        self.sollstellung()
        auto = self.vergleiche(self.ku(betrag='1200.00'), ist_methode=False, erwartete_buchungen=1)
        self.assertEqual(len(auto['zuordnungen']), 2)
