"""Gemeinsame Helfer der Saldovortrag-Tests Mieter (Stufe 4f-4a). Kein eigener Testlauf (Name ohne test_-Praefix)."""
from datetime import date

from apps.buchhaltung.models import Buchung, MietSollstellung
from apps.buchhaltung.services.miet_saldovortrag_service import lege_miet_saldovortrag_an
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_zahlung_hilfen import FEB, MAERZ, SteuerfreiIstBasis, ZahlungsBasis
from apps.konten.models import Konto
from apps.konten.services.personenkonto_service import saldi_je_personenkonto

STICHTAG = FEB                      # 01.02.2027; Vertragsbeginn der Test-Vertraege ist der 01.01.2027
__all__ = ['D', 'FEB', 'MAERZ', 'STICHTAG', 'SvMixin', 'SvIstBasis', 'SvSollBasis']


class SvMixin:
    """Konto 90080 im WJ 2027; ``self.fmv`` ist der steuerfreie Vertrag (1000 + 200), der den Vortrag bekommt."""

    def vortrag(self, miete='300.00', nk='100.00', mv=None, stichtag=STICHTAG, **kw):
        return lege_miet_saldovortrag_an(mv or self.fmv, stichtag, D(miete), D(nk), self.user, **kw)

    def hauptbuch(self, ss):
        return list(
            Buchung.objects.filter(miet_sollstellung=ss).select_related('soll_konto', 'haben_konto', 'buchungsart')
            .order_by('erstellt_am', 'id')
        )

    def saldo_von(self, mv=None):
        pk = (mv or self.fmv).personenkonto
        return saldi_je_personenkonto([pk])[pk.id]['saldo']

    def aktive_vortraege(self, mv=None):
        return MietSollstellung.objects.filter(
            mietvertrag=mv or self.fmv, typ='saldovortrag', storniert_am__isnull=True,
        )


class SvIstBasis(SvMixin, SteuerfreiIstBasis):
    """Objekt ohne Steuer, Ist-Methode; ``self.fmv`` = ``self.mv`` (steuerfrei)."""

    def setUp(self):
        super().setUp()
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='90080', kontoname='Saldenvortraege Debitoren')
        self.fmv = self.mv


class SvSollBasis(SvMixin, ZahlungsBasis):
    """Objekt pflichtig + Soll-Versteuerung (Methode 'soll'); ``self.fmv`` = zusaetzlicher STEUERFREIER Vertrag."""

    def setUp(self):
        super().setUp()
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='90080', kontoname='Saldenvortraege Debitoren')
        self.fmv = self.neuer_vertrag(option=False)
