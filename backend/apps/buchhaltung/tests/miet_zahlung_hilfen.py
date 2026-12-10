"""Gemeinsame Helfer der Miet-Zahlungs-Tests (Stufe 4a-2). Kein eigener Testlauf (Name ohne test_-Praefix)."""
from datetime import date
from decimal import Decimal

from django.db.models import Sum

from apps.buchhaltung.models import Buchung, MietZahlungZuordnung
from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
from apps.buchhaltung.tests.miet_basis import D, MietZahlungBasis, lege_objekt, lege_wj

FEB, MAERZ = date(2027, 2, 1), date(2027, 3, 1)
Z1, Z2, Z3 = date(2027, 2, 10), date(2027, 2, 15), date(2027, 2, 20)


class ZahlungsBasis(MietZahlungBasis):
    """Soll-Objekt (pflichtig, 'soll'), Vertrag 1000 + 200 netto, 19 % -> Brutto 1428 (015: 1190, 016: 238)."""

    def sollstellung(self, periode=FEB, mv=None):
        return legt_miet_sollstellung_an(mv or self.mv, periode, user=self.user)

    def zahle(self, betrag, datum=Z1, mv=None, bank=None, **kw):
        mv = mv or self.mv
        return erfasse_miet_zahlung(
            mv.personenkonto, bank or self.bank_konto, D(betrag), datum, self.user, **kw,
        )

    # --- Auswertung -------------------------------------------------------------------------
    def zuordnungen(self, zahlung, aktiv=True):
        qs = MietZahlungZuordnung.objects.filter(zahlung=zahlung).select_related('position__ba', 'sollstellung')
        if aktiv:
            qs = qs.filter(storniert_am__isnull=True)
        return list(qs.order_by('erstellt_am', 'position__ba__nr'))

    def je_ba(self, zahlung):
        """{ba_nr: (betrag, netto_teil, ust_teil)} der aktiven Zuordnungen (eine Sollstellung)."""
        return {z.position.ba.nr: (z.betrag, z.netto_teil, z.ust_teil) for z in self.zuordnungen(zahlung)}

    def konto_saldo(self, nr, wj=None):
        """Haben minus Soll aller Buchungen auf Konto ``nr`` im WJ (Gegenbuchungen eingerechnet)."""
        wj = wj or self.wj
        haben = Buchung.objects.filter(haben_konto__wirtschaftsjahr=wj, haben_konto__kontonummer=nr) \
            .aggregate(s=Sum('betrag'))['s'] or D('0')
        soll = Buchung.objects.filter(soll_konto__wirtschaftsjahr=wj, soll_konto__kontonummer=nr) \
            .aggregate(s=Sum('betrag'))['s'] or D('0')
        return haben - soll

    def pk_saldo(self, mv=None):
        """Hauptbuch-Saldo des Personenkontos, Haben positiv (Konto-Bein None = Personenkonto)."""
        pk = (mv or self.mv).personenkonto
        haben = Buchung.objects.filter(personenkonto=pk, haben_konto__isnull=True) \
            .aggregate(s=Sum('betrag'))['s'] or D('0')
        soll = Buchung.objects.filter(personenkonto=pk, soll_konto__isnull=True) \
            .aggregate(s=Sum('betrag'))['s'] or D('0')
        return haben - soll

    def ss_neu(self, ss):
        ss.refresh_from_db()
        return ss


class IstBasis(ZahlungsBasis):
    """Wie ZahlungsBasis, aber Objekt mit Ist-Versteuerung (Sollstellung ohne Sachbuchung)."""

    def setUp(self):
        super().setUp()
        self.objekt.versteuerung = 'ist'
        self.objekt.save(update_fields=['versteuerung'])


class SteuerfreiIstBasis(ZahlungsBasis):
    """Objekt ohne Steuer, Vertrag ohne Option: 1000 + 200 = 1200 brutto, Ist-Methode."""

    def setUp(self):
        super().setUp()
        self.objekt.umsatzsteuer_pflichtig = False
        self.objekt.versteuerung = 'ist'
        self.objekt.save(update_fields=['umsatzsteuer_pflichtig', 'versteuerung'])
        self.mv = self.neuer_vertrag(option=False)
