"""Gemeinsame Helfer der Mietkaution-Tests (Stufe 4f-8a). Kein eigener Testlauf (Name ohne test_-Praefix).

ZH-Objekt (Soll-Versteuerung, ``ZahlungsBasis``), WJ 2027 mit Konten 18000 (Bank), 18100 (Kautionskonto), 1650, 90000; ``heute`` = 15.12.2027;
Schalter ``MIET_KAUTION_AKTIV`` ist in ``KautionBasis`` EIN (``KautionSchalterAusBasis`` aus).
"""
from datetime import date
from unittest import mock

from django.db.models import Sum
from django.test import override_settings
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, Kontoumsatz, MietKaution
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.tests.miet_basis import D, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import ZahlungsBasis
from apps.konten.models import Konto

JAN, FEB, MAERZ = date(2027, 1, 1), date(2027, 2, 1), date(2027, 3, 1)


def lege_kautionskonten(wj, nummern=(('1650', 'Erhaltene Mietkautionen (Treuhand)'), ('18100', 'Kautionskonto (Treuhand)'),
                                      ('90000', 'Saldenvorträge Sachkonten'))):
    for nr, name in nummern:
        Konto.objects.get_or_create(
            wirtschaftsjahr=wj, kontonummer=nr, defaults={'kontoname': name, 'direktes_buchen': False, 'kontoart': 'standard'},
        )


@override_settings(MIET_KAUTION_AKTIV=True)
class KautionBasis(ZahlungsBasis):
    """Basis mit Kautionskonten und eingeschaltetem Schalter."""

    def setUp(self):
        super().setUp()
        lege_kautionskonten(self.wj)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    # --- Aufbau -----------------------------------------------------------------------------
    def neue_kaution(self, soll='3000.00', mv=None, raten=ks.VORSCHLAG, **kw):
        return ks.lege_kaution_an(mv or self.mv, self.user, soll_betrag=D(soll), raten=raten, **kw)

    def eingang(self, kaution, betrag='1000.00', datum=FEB, bank=None, grund='Barzahlung quittiert', **kw):
        return ks.erfasse_eingang(
            kaution, D(betrag), datum, self.user, bank_sachkonto=bank or self.bank_konto, ohne_kontoumsatz_grund=grund, **kw,
        )

    def eroeffnung(self, kaution, betrag='1000.00', stichtag=JAN, bestaetigt=True):
        vorschau = ks.vorschau_eroeffnung(kaution, D(betrag), stichtag)
        return ks.lege_eroeffnung_an(
            kaution, D(betrag), stichtag, self.user, vorschau_hash=vorschau['vorschau_hash'], bestaetigt=bestaetigt,
        )

    def storno(self, bewegung, grund='Fehlbuchung'):
        return ks.storniere_bewegung(bewegung, self.user, grund)

    def bestand(self, kaution, datum=None):
        return ks.bestand_am(kaution, datum)

    # --- Auswertung -------------------------------------------------------------------------
    def saldo(self, nr, wj=None):
        """Haben minus Soll aller Buchungen auf Konto ``nr`` im WJ (Gegenbuchungen eingerechnet)."""
        return self.konto_saldo(nr, wj)

    def hauptbuch_1650(self):
        haben = Buchung.objects.filter(haben_konto__kontonummer='1650', haben_konto__wirtschaftsjahr__objekt=self.objekt) \
            .aggregate(s=Sum('betrag'))['s'] or D('0')
        soll = Buchung.objects.filter(soll_konto__kontonummer='1650', soll_konto__wirtschaftsjahr__objekt=self.objekt) \
            .aggregate(s=Sum('betrag'))['s'] or D('0')
        return haben - soll

    def zustand(self):
        """Fuer 'kein Teilzustand'-Pruefungen: Anzahl Buchungen/Bewegungen/Kautionen und Kontoumsatz-Stati."""
        from apps.buchhaltung.models import MietKautionBewegung
        return (
            Buchung.objects.count(), MietKautionBewegung.objects.count(), MietKaution.objects.count(),
            sorted(Kontoumsatz.objects.values_list('pk', 'status', 'buchung_id')),
        )

    def wj_2028(self, mit_konten=True, status='offen'):
        wj = lege_wj(self.objekt, jahr=2028, mit_konten=False, status=status)
        if mit_konten:
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank 1', kontoart='standard')
            lege_kautionskonten(wj)
        return wj

    def wohnung(self, mv=None):
        from apps.objekte.models import Einheit
        mv = mv or self.mv
        Einheit.objects.filter(pk=mv.einheit_id).update(einheit_typ='Wohnung')
        mv.refresh_from_db()
        return mv


@override_settings(MIET_KAUTION_AKTIV=False)
class KautionSchalterAusBasis(KautionBasis):
    """Wie ``KautionBasis``, aber Schalter AUS (Standard in Produktion).

    Die Aufbau-Helfer (neue_kaution, eingang, eroeffnung, storno) umgehen den Schalter ausdruecklich (nur fuer den Testaufbau);
    direkte ``ks.*``-Aufrufe und die REST-Endpunkte bleiben gesperrt.
    """

    @staticmethod
    def _ohne_schalter():
        return mock.patch.object(ks, 'pruefe_schalter')

    def neue_kaution(self, *a, **kw):
        with self._ohne_schalter():
            return super().neue_kaution(*a, **kw)

    def eingang(self, *a, **kw):
        with self._ohne_schalter():
            return super().eingang(*a, **kw)

    def eroeffnung(self, *a, **kw):
        with self._ohne_schalter():
            return super().eroeffnung(*a, **kw)

    def storno(self, *a, **kw):
        with self._ohne_schalter():
            return super().storno(*a, **kw)


def weg_objekt_mit_konten(nr='990497'):
    """WEG-Objekt mit WJ 2027 und den Konten 18000/1650/90000 (1650 existiert dort als ganz normales Sachkonto)."""
    objekt = lege_objekt(nr, typ='WEG', pflichtig=False)
    wj = lege_wj(objekt, mit_konten=False)
    Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank 1', kontoart='standard')
    Konto.objects.create(wirtschaftsjahr=wj, kontonummer='1650', kontoname='Test 1650', kontoart='standard', direktes_buchen=True)
    Konto.objects.create(wirtschaftsjahr=wj, kontonummer='55900', kontoname='Aufwand', kontoart='standard')
    return objekt, wj
