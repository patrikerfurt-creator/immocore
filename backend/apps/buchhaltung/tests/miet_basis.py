"""Gemeinsame Testbasis fuer die Miet-Sollstellung (Stufe 3c). Kein eigener Testlauf (Name ohne test_-Praefix)."""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.buchhaltung.models import Buchungsart
from apps.konten.models import Konto
from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
from apps.objekte.models import Einheit, Objekt, Wirtschaftsjahr
from apps.personen.models import Mietvertrag, Person

D = Decimal
SERVICE = 'apps.buchhaltung.services.miet_sollstellung_service'
HEUTE = date(2027, 12, 15)


def lege_objekt(nr, typ='ZH', pflichtig=True, versteuerung='soll'):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ,
        strasse='Teststr. 1', plz='60000', ort='Teststadt',
        verwaltung_seit=date(2020, 1, 1),
        umsatzsteuer_pflichtig=pflichtig, versteuerung=versteuerung,
    )


def lege_wj(objekt, jahr=2027, status='offen', mit_konten=True, mit_ust=True):
    wj = Wirtschaftsjahr.objects.create(objekt=objekt, jahr=jahr, beginn_monat=1, status=status)
    if mit_konten:
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='41500', kontoname='Erloese Miete')
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='41600', kontoname='Erloese NK-Vorauszahlung')
        if mit_ust:
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer='1776', kontoname='Umsatzsteuer')
    return wj


class MietBasis(TestCase):
    """ZH-Objekt (mit Steuer, Soll-Versteuerung), WJ 2027 mit Konten, 'heute' = 15.12.2027."""
    OBJEKTNUMMER = '990401'

    def setUp(self):
        patcher = mock.patch(f'{SERVICE}._heute', return_value=HEUTE)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user = get_user_model().objects.create_user('miet-test', password='x')
        self.objekt = lege_objekt(self.OBJEKTNUMMER)
        self.wj = lege_wj(self.objekt)
        self._einheit_zaehler = 0

    def neuer_vertrag(self, objekt=None, kalt='1000.00', nk='200.00', option=True, satz='19.00',
                      beginn=date(2027, 1, 1), ende=None, status=None, mit_konto=True):
        objekt = objekt or self.objekt
        self._einheit_zaehler += 1
        einheit = Einheit.objects.create(
            objekt=objekt, einheit_nr=str(self._einheit_zaehler), einheit_typ='Gewerbe', lage='EG',
        )
        mieter = Person.objects.create(person_typ='200', nachname=f'Mieter{self._einheit_zaehler}')
        kw = {}
        if status:
            kw['status'] = status
        mv = Mietvertrag.objects.create(
            einheit=einheit, mieter=mieter, beginn=beginn, ende=ende,
            kaltmiete=D(kalt), nebenkosten_vorauszahlung=D(nk),
            umsatzsteuer_option=option, ust_satz=D(satz), **kw,
        )
        if mit_konto:
            personenkonto_fuer_mietvertrag_anlegen(mv)
        return mv

    @staticmethod
    def ba(nr):
        return Buchungsart.objects.get(nr=nr)


class MietZahlungBasis(MietBasis):
    """Erweitert die Basis um Bank-Sachkonto/Bankkonto und einen Helfer fuer Zahlungs-Kopfbuchungen (Stufe 4a-1).

    Kein Zahlungs-Service in diesem Schritt: die MietZahlung wird direkt per ORM angelegt.
    """

    def setUp(self):
        super().setUp()
        from apps.objekte.models import Bankkonto
        self.bank_konto = Konto.objects.create(
            wirtschaftsjahr=self.wj, kontonummer='18000', kontoname='Bank', kontoart='standard',
        )
        self.bankkonto = Bankkonto.objects.create(
            objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Giro',
            iban='DE07501900000300275532',
        )
        self.mv = self.neuer_vertrag()
        self._ku_zaehler = 0

    def konto(self, nr, wj=None):
        return Konto.objects.get(wirtschaftsjahr=wj or self.wj, kontonummer=nr)

    def neue_kopfbuchung(self, betrag='1428.00', datum=date(2027, 2, 1), mv=None, **extra):
        from apps.buchhaltung.models import Buchung
        mv = mv or self.mv
        return Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('020'), betrag=D(betrag),
            soll_konto=self.bank_konto, haben_konto=None, personenkonto=mv.personenkonto,
            buchungsdatum=datum, wirtschaftsjahr=self.wj, status='festgeschrieben',
            belegnr='MZ-2027-000001', erstellt_von=self.user, **extra,
        )

    def neue_zahlung(self, betrag='1428.00', mv=None, datum=date(2027, 2, 1), verknuepfe=True, **extra):
        """MietZahlung + Kopfbuchung; ``verknuepfe`` setzt Buchung.miet_zahlung (wie der spaetere Service)."""
        from apps.buchhaltung.models import MietZahlung
        mv = mv or self.mv
        kopf = self.neue_kopfbuchung(betrag, datum, mv)
        z = MietZahlung.objects.create(
            objekt=self.objekt, personenkonto=mv.personenkonto, mietvertrag=mv, buchung=kopf,
            betrag=D(betrag), zahlungsdatum=datum, erstellt_von=self.user, **extra,
        )
        if verknuepfe:
            kopf.miet_zahlung = z
            kopf.save(update_fields=['miet_zahlung'])
        return z

    def neuer_kontoumsatz(self, betrag='1428.00', datum=date(2027, 2, 1)):
        from apps.buchhaltung.models import Kontoumsatz
        self._ku_zaehler += 1
        return Kontoumsatz.objects.create(
            objekt=self.objekt, bankkonto=self.bankkonto, sha256_hash=f'mz-hash-{self._ku_zaehler}',
            betrag=D(betrag), buchungsdatum=datum, auftraggeber_name='Mieter',
            auftraggeber_iban='DE12345678901234567890', verwendungszweck='Miete',
        )
