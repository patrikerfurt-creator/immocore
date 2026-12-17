"""Stufe 5c-6a (Teil B): weitere manuelle Pfade, die ein frei waehlbares Konto bebuchen, sperren 1576/1780 in ZH/SEV.

Gleiche Regel und gleiche Meldungen wie die manuelle Journalbuchung (``test_manuelle_buchung_1780_sperre``,
``pruefe_manuelle_buchung_nicht_auf_ust_verrechnungskonten``): nur Mietobjekte (ZH/SEV), unabhaengig von ``umsatzsteuer_pflichtig``;
WEG-Objekte und alle anderen Konten bleiben unberuehrt. Neu gesperrt:

* ``POST kontoumsaetze/{id}/buchen/``                       (Sachkonto-Auswahl Zahlungsausgang)
* Kreditor-Ausbuchung, Gegenkonto (Service + ``POST e-banking/kreditor-ops/ausbuchen/``)
* ``POST rechnungen/{id}/bankabgang/``                      (frei waehlbares Bankkonto ``haben_konto_id``)
* ``erfasse_miet_zahlung`` / ``POST personenkonten/{id}/zahlungseingang/``   (Bank-Sachkonto des Mieters)
* ``ruecklastschrift_miet_zahlung``                         (Bank-Sachkonto der Ruecklastschrift)
Nicht angefasst (E-Banking Sachkonto-Zweig sperrt 1776/1576/1780 schon seit 5a-2b, Finanzamt-Zahlung, Voranmeldung): eigene Tests.
"""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, KreditorOP, Kontoumsatz
from apps.buchhaltung.services import kreditor_ausbuchung_service
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung, ruecklastschrift_miet_zahlung
from apps.buchhaltung.services.ust_voranmeldung_sperre_service import (
    MSG_MANUELL_1576_GESPERRT, MSG_MANUELL_1780_GESPERRT,
)
from apps.buchhaltung.tests.miet_basis import D, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import ZahlungsBasis
from apps.konten.models import Konto
from apps.objekte.models import Bankkonto
from apps.rechnungen.models import Kreditor, Rechnung

NUMMERN = ('1576', '1780', '55900', '13600')


def _konten(wj):
    for nr in NUMMERN:
        Konto.objects.get_or_create(wirtschaftsjahr=wj, kontonummer=nr, defaults={'kontoname': f'Konto {nr}'})
    Konto.objects.get_or_create(wirtschaftsjahr=wj, kontonummer='18000', defaults={'kontoname': 'Bank'})


class SperrBasis(ZahlungsBasis):
    """ZH-Objekt (MietBasis) + WEG-Objekt, je mit 18000/1576/1780/55900/13600; API-Client."""

    def setUp(self):
        super().setUp()
        _konten(self.wj)
        self.weg = lege_objekt('990499', typ='WEG', pflichtig=False)
        self.wj_weg = lege_wj(self.weg, mit_konten=False)
        _konten(self.wj_weg)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def k(self, nr, wj=None):
        return Konto.objects.get(wirtschaftsjahr=wj or self.wj, kontonummer=nr)

    def assertGesperrt(self, text, nr):
        self.assertIn(MSG_MANUELL_1576_GESPERRT if nr == '1576' else MSG_MANUELL_1780_GESPERRT, text)


# ===========================================================================================================
# (1) KontoumsatzViewSet.buchen — vorbestehend nicht lauffaehig (kein Pfad zu 1576/1780)
# ===========================================================================================================
class KontoumsatzBuchenNichtErreichbarTest(SperrBasis):
    """``POST kontoumsaetze/{id}/buchen/`` filtert ``Konto.objects.filter(objekt=...)`` — ``Konto`` hat kein Feld ``objekt`` (nur die
    Property ueber das Wirtschaftsjahr). Jeder Aufruf scheitert mit FieldError, BEVOR ein Konto gewaehlt oder gebucht wird: der Pfad
    kann weder 1576/1780 noch irgendein anderes Konto bebuchen und braucht (bis zur Reparatur des Endpunkts) keine Sperre.
    Dieser Test haelt den Befund fest; wird der Endpunkt repariert, muss dort ZUERST die Sperre ergaenzt werden
    (``pruefe_manuelle_buchung_nicht_auf_ust_verrechnungskonten(ku.objekt, soll_konto, bankkonto_sachkonto)``) und dieser Test ersetzt."""

    def test_endpunkt_scheitert_vor_jeder_buchung(self):
        from django.core.exceptions import FieldError

        self._ku_zaehler += 1
        ku = Kontoumsatz.objects.create(
            objekt=self.objekt, bankkonto=self.bankkonto, sha256_hash='sperre-ku-1', betrag=D('-100.00'),
            buchungsdatum=date(2027, 3, 1), auftraggeber_name='X', verwendungszweck='Test', status='importiert',
        )
        n = Buchung.objects.count()
        client = APIClient(raise_request_exception=True)
        client.force_authenticate(self.user)
        with self.assertRaises(FieldError):
            client.post(f'/api/v1/kontoumsaetze/{ku.id}/buchen/', {'soll_konto_id': str(self.k('1780').id)}, format='json')
        self.assertEqual(Buchung.objects.count(), n)


# ===========================================================================================================
# (2) Kreditor-Ausbuchung: Gegenkonto
# ===========================================================================================================
class KreditorAusbuchungSperreTest(SperrBasis):

    def setUp(self):
        super().setUp()
        self.kreditor = Kreditor.objects.create(name='Sperre Handwerk', kreditorennummer='70077')
        self._nr = 98000000

    def op(self, objekt, betrag='50.00', urspr=None):
        self._nr += 1
        return KreditorOP.objects.create(
            op_nummer=self._nr, kreditor=self.kreditor, objekt=objekt, betrag_ursprung=D(urspr or betrag),
            betrag_offen=D(betrag), faellig_ab=date(2027, 3, 1), status='offen',
        )

    def ausbuchen(self, objekt, ops, gegenkonto):
        return kreditor_ausbuchung_service.ausbuchen(
            objekt=objekt, op_nummern=[o.op_nummer for o in ops], gegenkonto=gegenkonto,
            buchungsdatum='2027-12-01', user=self.user,
        )

    def test_service_zh_1576_1780_gesperrt_nichts_gebucht(self):
        for nr in ('1576', '1780'):
            for urspr in ('50.00', '-50.00'):                       # Verbindlichkeit und Forderung
                op = self.op(self.objekt, urspr=urspr)
                n = Buchung.objects.count()
                with self.assertRaises(ValidationError) as ctx:
                    self.ausbuchen(self.objekt, [op], self.k(nr))
                self.assertGesperrt(' '.join(ctx.exception.messages), nr)
                self.assertEqual(Buchung.objects.count(), n)
                op.refresh_from_db()
                self.assertEqual((op.status, op.betrag_offen), ('offen', D('50.00')))

    def test_api_400_mit_meldung(self):
        op = self.op(self.objekt)
        resp = self.client.post('/api/v1/e-banking/kreditor-ops/ausbuchen/', {
            'objekt': str(self.objekt.id), 'op_nummern': [op.op_nummer], 'gegenkonto': str(self.k('1780').id),
            'buchungsdatum': '2027-12-01',
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(MSG_MANUELL_1780_GESPERRT, resp.json()['error'])

    def test_weg_und_andere_konten_weiterhin_moeglich(self):
        op_weg = self.op(self.weg)
        self.assertEqual(self.ausbuchen(self.weg, [op_weg], self.k('1780', self.wj_weg))['anzahl'], 1)
        op = self.op(self.objekt)
        self.assertEqual(self.ausbuchen(self.objekt, [op], self.k('55900'))['anzahl'], 1)


# ===========================================================================================================
# (3) Rechnung: Bankabgang mit frei waehlbarem Bankkonto
# ===========================================================================================================
class RechnungBankabgangSperreTest(SperrBasis):

    def rechnung(self, objekt):
        return Rechnung.objects.create(
            objekt=objekt, kreditor=Kreditor.objects.get_or_create(name='Bank GmbH', kreditorennummer='70088')[0],
            rechnungsnummer='RE-9', dateiname='re9.pdf', sha256_hash=f'bank-{objekt.pk}', rechnungsdatum=date(2027, 3, 10),
            betrag_netto=D('100.00'), betrag_brutto=D('100.00'), status='bezahlt', erfasst_von=self.user,
        )

    def bankabgang(self, r, konto):
        return self.client.post(f'/api/v1/rechnungen/{r.id}/bankabgang/',
                                {'haben_konto_id': str(konto.id), 'buchungsdatum': '2027-04-16'}, format='json')

    def test_zh_1576_und_1780_als_bankkonto_gesperrt(self):
        r = self.rechnung(self.objekt)
        for nr in ('1576', '1780'):
            n = Buchung.objects.count()
            resp = self.bankabgang(r, self.k(nr))
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertGesperrt(resp.json()['error'], nr)
            self.assertEqual(Buchung.objects.count(), n)

    def test_zh_normales_bankkonto_und_weg_weiterhin_moeglich(self):
        resp = self.bankabgang(self.rechnung(self.objekt), self.k('18000'))
        self.assertEqual(resp.status_code, 200, resp.content)
        b = Buchung.objects.get(soll_konto__kontonummer='13600', soll_konto__wirtschaftsjahr=self.wj)
        self.assertEqual(b.haben_konto.kontonummer, '18000')
        r_weg = self.rechnung(self.weg)
        resp = self.bankabgang(r_weg, self.k('1780', self.wj_weg))
        self.assertEqual(resp.status_code, 200, resp.content)


# ===========================================================================================================
# (4) Mietzahlung / Ruecklastschrift: Bank-Sachkonto
# ===========================================================================================================
class MietZahlungBankkontoSperreTest(SperrBasis):

    def test_service_1576_und_1780_als_bank_gesperrt(self):
        for nr in ('1576', '1780'):
            n = Buchung.objects.count()
            with self.assertRaises(ValidationError) as ctx:
                erfasse_miet_zahlung(self.mv.personenkonto, self.k(nr), D('10.00'), date(2027, 2, 1), self.user)
            self.assertGesperrt(' '.join(ctx.exception.messages), nr)
            self.assertEqual(Buchung.objects.count(), n)

    def test_service_normale_bank_weiterhin_moeglich(self):
        z = erfasse_miet_zahlung(self.mv.personenkonto, self.bank_konto, D('10.00'), date(2027, 2, 1), self.user)
        self.assertEqual(z.buchung.soll_konto.kontonummer, '18000')

    def test_api_zahlungseingang_mieterkonto_400(self):
        resp = self.client.post(f'/api/v1/personenkonten/{self.mv.personenkonto.id}/zahlungseingang/', {
            'bank_sachkonto_id': str(self.k('1780').id), 'betrag': '10.00', 'buchungsdatum': '2027-02-01',
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(MSG_MANUELL_1780_GESPERRT, resp.json()['error'])
        resp = self.client.post(f'/api/v1/personenkonten/{self.mv.personenkonto.id}/zahlungseingang/', {
            'bank_sachkonto_id': str(self.k('18000').id), 'betrag': '10.00', 'buchungsdatum': '2027-02-01',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_ruecklastschrift_bank_1576_1780_gesperrt(self):
        z = self.neue_zahlung(quelle='lastschrift')
        for nr in ('1576', '1780'):
            n = Buchung.objects.count()
            with self.assertRaises(ValidationError) as ctx:
                ruecklastschrift_miet_zahlung(z, self.user, 'Nicht gedeckt', date(2027, 2, 10), self.k(nr))
            self.assertGesperrt(' '.join(ctx.exception.messages), nr)
            self.assertEqual(Buchung.objects.count(), n)
            z.refresh_from_db()
            self.assertEqual(z.status, 'aktiv')
        ruecklastschrift_miet_zahlung(z, self.user, 'Nicht gedeckt', date(2027, 2, 10), self.bank_konto)
        z.refresh_from_db()
        self.assertEqual(z.status, 'zurueckgegeben')


# ===========================================================================================================
# Bewusst unveraendert: bestehende Sperren und interne Pfade
# ===========================================================================================================
class BestehendeSperrenUnveraendertTest(SperrBasis):

    def test_ebanking_sachkonto_zweig_sperrt_1776_1576_1780_schon_bisher(self):
        """verbuche() (E-Banking): 1776/1576/1780 in ZH/SEV gesperrt (5a-2b), WEG offen — hier nur der Gegencheck."""
        from apps.buchhaltung.services.ebanking_buchungs_service import (
            ist_ust_verrechnungskonto_gesperrt, MSG_FINANZAMT_NUR_UEBER_FINANZAMT_ZAHLUNG, UST_VERRECHNUNGS_KONTONUMMERN,
        )
        self.assertEqual(UST_VERRECHNUNGS_KONTONUMMERN, ('1776', '1576', '1780'))
        for nr in ('1576', '1780'):
            self.assertTrue(ist_ust_verrechnungskonto_gesperrt(self.k(nr)))
            self.assertFalse(ist_ust_verrechnungskonto_gesperrt(self.k(nr, self.wj_weg)))
        self.assertTrue(MSG_FINANZAMT_NUR_UEBER_FINANZAMT_ZAHLUNG)

    def test_journal_sperre_laesst_1776_weiterhin_zu(self):
        """Konsistenz zur bestehenden Regel: die Journalsperre betrifft nur 1576/1780, nicht 1776 (nicht geaendert)."""
        from apps.buchhaltung.services.ust_voranmeldung_sperre_service import (
            pruefe_manuelle_buchung_nicht_auf_ust_verrechnungskonten as pruefe,
        )
        Konto.objects.get_or_create(wirtschaftsjahr=self.wj, kontonummer='1776', defaults={'kontoname': 'USt'})
        pruefe(self.objekt, self.k('1776'), self.k('18000'))                 # kein Fehler
        with self.assertRaises(ValidationError):
            pruefe(self.objekt, self.k('1780'), self.k('18000'))
        pruefe(self.weg, self.k('1780', self.wj_weg), self.k('18000', self.wj_weg))
