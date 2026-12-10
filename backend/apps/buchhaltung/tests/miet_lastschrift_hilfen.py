"""Gemeinsame Helfer der Mieter-Lastschrift-Tests (Stufe 4c-2). Kein eigener Testlauf (Name ohne test_-Praefix)."""
from datetime import date

from apps.buchhaltung.models import Buchung, LastschriftLauf, MietZahlung
from apps.buchhaltung.services.miet_lastschrift_service import (
    erstelle_miet_lastschriftlauf, kandidaten,
)
from apps.buchhaltung.tests.miet_basis import D, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import (
    FEB, MAERZ, IstBasis, SteuerfreiIstBasis, ZahlungsBasis,
)
from apps.konten.models import Konto
from apps.personen.models import Person, SEPAMandat

EINZUG = date(2027, 2, 28)          # Februar ist faellig (faellig_am = Monatserster), Maerz nicht
MANDAT_IBAN = 'DE02120300000000202051'

__all__ = [
    'D', 'FEB', 'MAERZ', 'EINZUG', 'MANDAT_IBAN', 'LsMixin', 'LsBasis', 'LsIstBasis', 'LsSteuerfreiBasis',
    'Buchung', 'LastschriftLauf', 'MietZahlung', 'erstelle_miet_lastschriftlauf', 'kandidaten', 'lege_wj',
]


class LsMixin:
    """Objekt mit Glaeubiger-ID, Konto 13650 im WJ 2027 und aktivem Mieter-Mandat fuer ``self.mv``."""

    def setUp(self):
        super().setUp()
        self.objekt.glaeubiger_id = 'DE98ZZZ09999999999'
        self.objekt.save(update_fields=['glaeubiger_id'])
        self.konto_13650 = Konto.objects.create(
            wirtschaftsjahr=self.wj, kontonummer='13650', kontoname='Forderungen aus Lastschrift',
            kontoart='standard',
        )
        self._mandat_zaehler = 0
        self.mandat = self.neues_mandat(self.mv)

    def neues_mandat(self, mv, **kw):
        self._mandat_zaehler += 1
        felder = dict(
            mandatsreferenz=f'MND-{mv.vertragsnummer}-{self._mandat_zaehler}', iban=MANDAT_IBAN,
            bic='', unterzeichnet_am=date(2026, 12, 1), aktiv=True, person=mv.mieter, mietvertrag=mv,
        )
        felder.update(kw)
        return SEPAMandat.objects.create(**felder)

    def neuer_vertrag_mit_mandat(self, **kw):
        mv = self.neuer_vertrag(**kw)
        self.neues_mandat(mv)
        return mv

    def lauf(self, einzug=EINZUG, mietvertrag_ids=None):
        return erstelle_miet_lastschriftlauf(self.objekt, einzug, self.user, mietvertrag_ids=mietvertrag_ids)

    def kopf(self, zahlung):
        return Buchung.objects.get(pk=zahlung.buchung_id)

    def teilbuchungen(self, zahlung):
        return Buchung.objects.filter(miet_zahlung=zahlung, parent_buchung=zahlung.buchung_id)

    def zahlung_zu(self, lauf, mv=None):
        return MietZahlung.objects.get(lastschrift_lauf=lauf, mietvertrag=mv or self.mv)


class LsBasis(LsMixin, ZahlungsBasis):
    """Soll-Methode (pflichtig), Vertrag 1428 brutto, Mandat vorhanden."""


class LsIstBasis(LsMixin, IstBasis):
    """Ist-Methode (pflichtig), Vertrag 1428 brutto, Mandat vorhanden."""


class LsSteuerfreiBasis(LsMixin, SteuerfreiIstBasis):
    """Ist-Methode, steuerfreier Vertrag 1200 brutto (Mandat liegt auf dem steuerfreien Vertrag)."""
