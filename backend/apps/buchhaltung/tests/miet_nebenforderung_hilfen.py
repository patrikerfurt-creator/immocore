"""Gemeinsame Helfer der Nebenforderungs-Tests (Stufe 4d-2). Kein eigener Testlauf (Name ohne test_-Praefix)."""
from datetime import date

from apps.buchhaltung.models import Mahnlauf, Mahnung
from apps.buchhaltung.services.miet_sollstellung_service import lege_nebenforderung_an
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_lastschrift_hilfen import LsBasis, LsIstBasis
from apps.buchhaltung.tests.miet_zahlung_hilfen import IstBasis, ZahlungsBasis
from apps.konten.models import Konto
from apps.konten.services.personenkonto_service import saldi_je_personenkonto

JUNI = date(2027, 6, 1)
MAHNDATUM = date(2027, 6, 14)

KONTEN = (
    ('41940', 'Erlöse Mahngebühren'),
    ('49800', 'Zinserträge aus Verzug (Mieter)'),
    ('41941', 'Erlöse Rücklastschriftgebühren'),
)


class NfMixin:
    """Ertragskonten der Nebenforderungen im WJ 2027 + Helfer zum Anlegen."""

    def setUp(self):
        super().setUp()
        for nr, name in KONTEN:
            Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer=nr, kontoname=name, kontoart='standard')

    def neue_mahnung(self, mv=None, stufe=1):
        mv = mv or self.mv
        lauf = Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.user)
        return Mahnung.objects.create(
            lauf=lauf, personenkonto=mv.personenkonto, mahnstufe=stufe, offene_posten_summe=D('1428.00'),
        )

    def gebuehr(self, betrag='2.50', datum=MAHNDATUM, mahnung=None, mv=None):
        mv = mv or self.mv
        return lege_nebenforderung_an(
            mv, 'mahngebuehr', D(betrag), datum, self.user, mahnung=mahnung or self.neue_mahnung(mv),
        )

    def zinsen(self, betrag='4.02', datum=MAHNDATUM, mahnung=None, mv=None):
        mv = mv or self.mv
        return lege_nebenforderung_an(
            mv, 'verzugszinsen', D(betrag), datum, self.user, mahnung=mahnung or self.neue_mahnung(mv),
        )

    def saldo(self, mv=None):
        pk = (mv or self.mv).personenkonto
        return saldi_je_personenkonto([pk])[pk.id]['saldo']


class NfSollBasis(NfMixin, ZahlungsBasis):
    pass


class NfIstBasis(NfMixin, IstBasis):
    pass


class NfLsBasis(NfMixin, LsBasis):
    """Lastschrift-Basis (Soll-Methode) mit Ertragskonten der Nebenforderungen."""


class NfLsIstBasis(NfMixin, LsIstBasis):
    """Lastschrift-Basis (Ist-Methode) mit Ertragskonten der Nebenforderungen."""
