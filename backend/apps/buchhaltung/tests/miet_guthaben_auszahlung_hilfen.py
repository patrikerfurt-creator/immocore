"""Gemeinsame Helfer der Tests der Guthaben-Auszahlung an Mieter (Stufe GA-1/GA-2). Kein eigener Testlauf (Name ohne test_-Praefix).

``AuszahlungsMixin``: Schalter ``MIET_GUTHABEN_AUSZAHLUNG_AKTIV`` EIN und die harte Code-Konstante ``_GUTHABEN_AUSZAHLUNG_FREIGEGEBEN`` zentral per Patch aufgehoben
(``freigabe_ga()``, analog ``freigabe_6c4()`` der BK-Tests); Auszahlungs-Helfer (Kontoumsaetze, Vorschau + Buchen in einem Schritt, Buchungszeilen).
``AuszahlungsBasis``: wie ``ZahlungsBasis`` (ZH-Objekt pflichtig/Soll, WJ 2027, Bank 18000, 'heute' = 15.12.2027) plus ``self.frei`` = steuerfreier Vertrag (600 + 200 = 800 brutto)
mit hinterlegter Mieter-IBAN ``IBAN``; ``self.mv`` bleibt der steuerpflichtige Vertrag (1000 + 200 netto, 19 % = 1428).
"""
from datetime import date
from unittest import mock

from django.test import override_settings
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, Kontoumsatz
from apps.buchhaltung.services import miet_guthaben_auszahlung_service as gas
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_zahlung_hilfen import ZahlungsBasis
from apps.konten.models import Konto

IBAN = 'DE89370400440532013000'
FREMD = 'DE02120300000000202051'
JAN, FEB, MAERZ, APRIL = date(2027, 1, 1), date(2027, 2, 1), date(2027, 3, 1), date(2027, 4, 1)


def freigabe_ga():
    """Hebt die harte Code-Sperre ``_GUTHABEN_AUSZAHLUNG_FREIGEGEBEN`` fuer den laufenden Test auf (zentral fuer alle Auszahlungs-Tests); ``.stop()`` zum Aufraeumen."""
    patcher = mock.patch.object(gas, '_GUTHABEN_AUSZAHLUNG_FREIGEGEBEN', True)
    patcher.start()
    return patcher


class AuszahlungsMixin:
    """Muss mit einer Testbasis kombiniert werden, die ``self.user``, ``self.objekt``, ``self.bankkonto`` und ``self.bank_konto`` kennt."""
    _ku_nr = 0

    def aktiviere_auszahlung(self, ust=False):
        cm = override_settings(MIET_GUTHABEN_AUSZAHLUNG_AKTIV=True, MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV=ust)
        cm.enable()
        self.addCleanup(cm.disable)
        self.addCleanup(freigabe_ga().stop)

    # --- Aufbau -------------------------------------------------------------------------------------------------------------------
    def setze_iban(self, mv, iban=IBAN):
        mv.mieter.ibans = [iban]
        mv.mieter.save(update_fields=['ibans'])

    def kontoumsatz(self, betrag, datum, iban=IBAN, zweck='Rueckzahlung Guthaben', objekt=None):
        AuszahlungsMixin._ku_nr += 1
        return Kontoumsatz.objects.create(
            objekt=objekt or self.objekt, bankkonto=self.bankkonto, sha256_hash=f'ga-hash-{AuszahlungsMixin._ku_nr}-{id(self)}', betrag=D(betrag),
            buchungsdatum=datum, auftraggeber_name='Mieter', auftraggeber_iban=iban, verwendungszweck=zweck,
        )

    def ausgang(self, betrag, datum, **kw):
        return self.kontoumsatz(-D(betrag), datum, **kw)

    # --- Auszahlung ---------------------------------------------------------------------------------------------------------------
    def vorschau(self, mv, betrag=None, datum=None, **kw):
        return gas.vorschau_auszahlung(mv.personenkonto, None if betrag is None else D(betrag), datum, **kw)

    def auszahlen(self, mv, betrag=None, datum=None, user=None, **kw):
        """Vorschau (liefert den Hash) und Buchen in einem Schritt; ``hash_=`` ueberschreibt, ``idempotenz_schluessel=`` wird durchgereicht."""
        hash_ = kw.pop('hash_', None)
        vor = self.vorschau(mv, betrag, datum, **{k: v for k, v in kw.items() if k != 'idempotenz_schluessel'})
        return gas.erfasse_auszahlung(
            mv.personenkonto, None if betrag is None else D(betrag), datum, user or self.user,
            vorschau_hash=hash_ if hash_ is not None else vor['vorschau_hash'], **kw,
        )

    @staticmethod
    def codes(vorschau):
        return [h['code'] for h in vorschau['hindernisse']]

    @staticmethod
    def seite(konto):
        return konto.kontonummer if konto is not None else 'PK'

    def zeile(self, b):
        """(Soll, Haben, Betrag, Steuerschluessel, BA, Buchungsdatum) - 'PK' = Personenkonto-Bein."""
        return (self.seite(b.soll_konto), self.seite(b.haben_konto), b.betrag, b.steuer_kz, b.buchungsart.nr, b.buchungsdatum)

    def zeilen_der_auszahlung(self, a):
        return [self.zeile(b) for b in Buchung.objects.filter(pk__in=[a.buchung_id] + ([a.storno_buchung_id] if a.storno_buchung_id else []))
                .select_related('soll_konto', 'haben_konto', 'buchungsart').order_by('erstellt_am', 'id')]


class AuszahlungsBasis(AuszahlungsMixin, ZahlungsBasis):

    def setUp(self):
        super().setUp()
        self.aktiviere_auszahlung()
        self.frei = self.neuer_vertrag(option=False, kalt='600.00', nk='200.00')       # steuerfrei, Brutto 800
        self.setze_iban(self.frei)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def konto_13650(self):
        return Konto.objects.get_or_create(wirtschaftsjahr=self.wj, kontonummer='13650', defaults={'kontoname': 'Forderungen aus Lastschrift', 'kontoart': 'standard'})[0]

    def zustand(self):
        """Fuer 'nichts geschrieben'-Pruefungen: Anzahl Buchungen/Auszahlungen und Kontoumsatz-Stati."""
        from apps.buchhaltung.models import MietGuthabenAuszahlung, MietZahlung
        return (
            Buchung.objects.count(), MietGuthabenAuszahlung.objects.count(),
            sorted(MietZahlung.objects.values_list('pk', 'betrag_ausgezahlt', 'status')), sorted(Kontoumsatz.objects.values_list('pk', 'status', 'buchung_id')),
        )
