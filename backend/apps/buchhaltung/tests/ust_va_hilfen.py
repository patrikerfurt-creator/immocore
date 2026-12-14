"""Gemeinsame Helfer der USt-Voranmeldungs-Tests Stufe 5a-2 (Verbuchen/Sperre/API). Kein eigener Testlauf.

Zahlenbasis wie 5a-1 (Spec § 7): Gewerbemiete 1000 + 200 netto, 19 % -> brutto 1428, USt 228, Bemessungsgrundlage 1200.
``heute`` ist 15.12.2027 (``miet_basis.HEUTE``); die Februar-/Maerz-Zeitraeume 2027 sind damit abgelaufen.
"""
from datetime import date

from apps.buchhaltung.models import Buchung, UStVoranmeldung
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import (
    berichtige_voranmeldung, storniere_voranmeldung, verbuche_voranmeldung, vorschau,
)
from apps.buchhaltung.tests.miet_zahlung_hilfen import IstBasis, ZahlungsBasis
from apps.konten.models import Konto

FEB_VON, FEB_BIS = date(2027, 2, 1), date(2027, 2, 28)
MAR_VON, MAR_BIS = date(2027, 3, 1), date(2027, 3, 31)
Q1_VON, Q1_BIS = date(2027, 1, 1), date(2027, 3, 31)

MELDUNG_GESPERRT = 'abgeschlossen'


class VaMixin:
    """Konten 1780/1576 im WJ, Verbuchungs-Helfer. Mischt sich vor ``ZahlungsBasis``/``IstBasis``."""

    def setUp(self):
        super().setUp()
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='1780', kontoname='Verrechnung Finanzamt USt')
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='1576', kontoname='Vorsteuer')

    def vorschau(self, von=FEB_VON, bis=FEB_BIS, objekt=None):
        return vorschau(objekt or self.objekt, von, bis)

    def verbuche(self, von=FEB_VON, bis=FEB_BIS, objekt=None, hash_=None, **kw):
        objekt = objekt or self.objekt
        if hash_ is None:
            hash_ = vorschau(objekt, von, bis).vorschau_hash
        return verbuche_voranmeldung(objekt, von, bis, hash_, self.user, **kw)

    def storniere(self, va, grund='Fehler in der Anmeldung'):
        return storniere_voranmeldung(va, self.user, grund)

    def berichtige(self, va, grund='Berichtigung', hash_=None):
        if hash_ is None:
            hash_ = vorschau(va.objekt, va.zeitraum_von, va.zeitraum_bis).vorschau_hash
        return berichtige_voranmeldung(va, self.user, grund, hash_)

    def verrechnungsbuchungen(self, va):
        return list(Buchung.objects.filter(ust_voranmeldung=va).order_by('erstellt_am', 'id'))

    @staticmethod
    def anzahl_va():
        return UStVoranmeldung.objects.count()


class VaBasis(VaMixin, ZahlungsBasis):
    """Soll-Objekt (pflichtig, 'soll'), Vertrag 1428 brutto."""


class VaIstBasis(VaMixin, IstBasis):
    """Ist-Objekt (pflichtig, 'ist')."""
