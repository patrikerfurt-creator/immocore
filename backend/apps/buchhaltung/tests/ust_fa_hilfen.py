"""Gemeinsame Helfer der Finanzamt-Zahlungs-Tests Stufe 5a-2b (Service/API/Riegel). Kein eigener Testlauf.

Aufbauend auf ``ust_va_hilfen``: Soll-Objekt, Voranmeldung Februar 2027 mit Zahllast 228,00 (1000 + 200 netto, 19 %),
Bank-Sachkonto 18000, Konto 1780 im WJ 2027. ``heute`` ist 15.12.2027.
"""
from datetime import date
from unittest import mock

from apps.buchhaltung.models import Buchung, Kontoumsatz, UStFinanzamtZahlung
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.services.ust_finanzamt_zahlung_service import (
    storniere_finanzamt_zahlung, verbuche_finanzamt_zahlung,
)
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import offener_betrag
from apps.buchhaltung.tests.miet_basis import D, SERVICE, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import FEB
from apps.buchhaltung.tests.ust_va_hilfen import FEB_VON, VaBasis
from apps.konten.models import Konto

ZAHLTAG = date(2027, 3, 10)


class FaMixin:
    """Helfer fuer Basisklassen mit ``self.va`` (verbuchte Februar-Voranmeldung)."""

    # --- Kontoumsaetze ----------------------------------------------------------------------
    def ku(self, betrag='-228.00', datum=ZAHLTAG, **kw):
        ku = self.neuer_kontoumsatz(betrag, datum)
        if kw:
            Kontoumsatz.objects.filter(pk=ku.pk).update(**kw)
            ku.refresh_from_db()
        return ku

    # --- Service-Aufrufe --------------------------------------------------------------------
    def zahle(self, ku, von=FEB_VON, objekt=None):
        return verbuche_finanzamt_zahlung(ku, objekt or self.objekt, von, self.user)

    def storniere_fa(self, zahlung, grund='Falsche Zuordnung'):
        return storniere_finanzamt_zahlung(zahlung, self.user, grund)

    def offen(self, va=None):
        va = va or self.va
        va.refresh_from_db()
        return offener_betrag(va)

    def zustand(self):
        """(Anzahl Buchungen, Anzahl Zahlungen, Kontoumsatz-Stati) fuer 'kein Teilzustand'-Pruefungen."""
        return (
            Buchung.objects.count(), UStFinanzamtZahlung.objects.count(),
            sorted(Kontoumsatz.objects.values_list('pk', 'status', 'buchung_id')),
        )

    # --- zweites Wirtschaftsjahr ------------------------------------------------------------
    def wj_2028(self, bank=True, finanzamt=True, status='offen'):
        wj = lege_wj(self.objekt, jahr=2028, mit_konten=False, status=status)
        if bank:
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        if finanzamt:
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer='1780', kontoname='Verrechnung Finanzamt USt')
        return wj


class FaBasis(FaMixin, VaBasis):
    """Soll-Objekt mit verbuchter Februar-Voranmeldung (Zahllast 228,00) ueber ``self.va``."""

    def setUp(self):
        super().setUp()
        self.sollstellung(FEB)
        self.va = self.verbuche()


class FaErstattungsBasis(FaMixin, VaBasis):
    """Voranmeldung Februar mit negativer Zahllast (-228,00): Sollstellung Januar, Storno am 10.02.2027."""

    def setUp(self):
        super().setUp()
        ss = self.sollstellung(date(2027, 1, 1))
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 2, 10)):
            storniere_miet_sollstellung(ss, self.user, 'Test')
        self.va = self.verbuche()
