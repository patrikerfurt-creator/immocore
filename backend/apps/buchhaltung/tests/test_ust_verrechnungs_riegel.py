"""Stufe 5a-2b, E7: Riegel-Verstaerkung fuer 1776/1576/1780 in ZH/SEV-Objekten (Nutzerentscheidung 2026-12-13).

* 1776 und 1576: weder Eingang noch Ausgang ueber den generischen E-Banking-Sachkonto-Zweig.
* 1780: beide Richtungen NUR ueber den Finanzamt-Pfad, unabhaengig von ``direktes_buchen``.
* Nie lernen (keine BankMatchRegel); bestehende Regeln auf diese Konten loesen keinen Vorschlag/keine Auto-Buchung aus
  (auch kein KI-Vorschlag).
* WEG-Objekte: Verhalten unveraendert (F8) — Charakterisierung.
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import BankErkennungsLog, BankMatchRegel, Buchung, Kontoumsatz
from apps.buchhaltung.services.ebanking_buchungs_service import (
    MSG_EINGANG_NUR_UEBER_MIETERKONTO, MSG_FINANZAMT_NUR_UEBER_FINANZAMT_ZAHLUNG, MSG_UST_KONTO_NUR_UEBER_VORANMELDUNG,
    ist_ust_verrechnungskonto_gesperrt, verbuche,
)
from apps.buchhaltung.services.ebanking_erkennungs_service import (
    fuehre_erkennung_aus, regel_anlegen_oder_aktualisieren, verwendungszweck_hash,
)
from apps.buchhaltung.tests.miet_basis import D, lege_objekt, lege_wj
from apps.buchhaltung.tests.test_miet_zahlung_riegel import EBANKING, ApiBasis
from apps.konten.models import Konto

KONTEN = {'1776': 'Umsatzsteuer', '1576': 'Vorsteuer', '1780': 'Verrechnung Finanzamt USt'}
SERVICE_ERK = 'apps.buchhaltung.services.ebanking_erkennungs_service'


class _Basis(ApiBasis):

    def setUp(self):
        super().setUp()
        for nr in ('1576', '1780'):
            Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer=nr, kontoname=KONTEN[nr])

    def meldung(self, nr):
        return MSG_FINANZAMT_NUR_UEBER_FINANZAMT_ZAHLUNG if nr == '1780' else MSG_UST_KONTO_NUR_UEBER_VORANMELDUNG

    def api_verbuchen(self, ku, konto):
        return self.client.post(
            f'{EBANKING}{ku.pk}/verbuchen/', {'buchungs_typ': 'sachkonto', 'gegenkonto_id': str(konto.pk)}, format='json',
        )


class SachkontoZweigGesperrtTest(_Basis):

    def test_service_beide_richtungen_gesperrt_unabhaengig_von_direktes_buchen(self):
        for nr in ('1776', '1576', '1780'):
            for flag in (True, False):
                Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer=nr).update(direktes_buchen=flag)
                for betrag in ('-40.00', '40.00'):
                    ku = self.neuer_kontoumsatz(betrag)
                    vorher = Buchung.objects.count()
                    with self.assertRaises(ValidationError) as ctx:
                        verbuche(ku, self.user, gegenkonto=self.konto(nr))
                    meldungen = ctx.exception.messages
                    if betrag == '40.00' and nr == '1776':
                        self.assertEqual(meldungen, [MSG_EINGANG_NUR_UEBER_MIETERKONTO])   # bestehender Eingangs-Riegel zuerst
                    else:
                        self.assertEqual(meldungen, [self.meldung(nr)], (nr, flag, betrag))
                    ku.refresh_from_db()
                    self.assertNotEqual(ku.status, 'verbucht')
                    self.assertEqual(Buchung.objects.count(), vorher)

    def test_api_sachkonto_zweig_400_mit_klarer_meldung_auch_mit_direktes_buchen(self):
        for nr in ('1776', '1576', '1780'):
            Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer=nr).update(direktes_buchen=True)
            for betrag in ('-40.00', '40.00'):
                ku = self.neuer_kontoumsatz(betrag)
                resp = self.api_verbuchen(ku, self.konto(nr))
                self.assertEqual(resp.status_code, 400, (nr, betrag, resp.data))
                if (nr, betrag) == ('1776', '40.00'):
                    self.assertEqual(resp.data['error'], MSG_EINGANG_NUR_UEBER_MIETERKONTO)     # bestehender Riegel zuerst
                else:
                    self.assertEqual(resp.data['error'], self.meldung(nr), (nr, betrag))
        self.assertEqual(Buchung.objects.count(), 0)
        self.assertEqual(BankMatchRegel.objects.count(), 0)
        self.assertEqual(Kontoumsatz.objects.filter(status='verbucht').count(), 0)

    def test_1780_meldung_verweist_auf_finanzamt_zahlung(self):
        resp = self.api_verbuchen(self.neuer_kontoumsatz('-40.00'), self.konto('1780'))
        self.assertEqual(resp.data['error'], MSG_FINANZAMT_NUR_UEBER_FINANZAMT_ZAHLUNG)
        self.assertIn('Finanzamt', resp.data['error'])

    def test_gegenkonto_aus_erkennung_wird_ebenfalls_geprueft(self):
        ku = self.neuer_kontoumsatz('-40.00')
        ku.erkannt_gegenkonto = self.konto('1780')
        ku.save(update_fields=['erkannt_gegenkonto'])
        with self.assertRaises(ValidationError):
            verbuche(ku, self.user)

    def test_sev_objekt_ebenfalls_gesperrt(self):
        sev = lege_objekt('990416', typ='SEV')
        wj = lege_wj(sev)
        for nr in ('1576', '1780'):
            self.assertTrue(ist_ust_verrechnungskonto_gesperrt(Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname='x')))
        self.assertTrue(ist_ust_verrechnungskonto_gesperrt(Konto.objects.get(wirtschaftsjahr=wj, kontonummer='1776')))

    def test_andere_konten_unveraendert(self):
        erlaubt = Konto.objects.create(
            wirtschaftsjahr=self.wj, kontonummer='41900', kontoname='Sonstige Erloese', direktes_buchen=True,
        )
        self.assertFalse(ist_ust_verrechnungskonto_gesperrt(erlaubt))
        self.assertFalse(ist_ust_verrechnungskonto_gesperrt(None))
        b = verbuche(self.neuer_kontoumsatz('75.00'), self.user, gegenkonto=erlaubt)
        self.assertEqual(b.haben_konto.kontonummer, '41900')

    def test_unbekanntes_objekt_vorsichtshalber_gesperrt(self):
        self.assertTrue(ist_ust_verrechnungskonto_gesperrt(Konto(kontonummer='1780', kontoname='lose')))


class NieLernenTest(_Basis):

    def test_regel_anlegen_liefert_none_fuer_gesperrte_konten_beide_richtungen(self):
        for nr in ('1776', '1576', '1780'):
            for betrag in ('-100.00', '100.00'):
                ku = self.neuer_kontoumsatz(betrag)
                self.assertIsNone(regel_anlegen_oder_aktualisieren(ku, self.konto(nr), 'bestaetigung', self.user), (nr, betrag))
        self.assertEqual(BankMatchRegel.objects.count(), 0)

    def test_gelernt_wird_weiterhin_auf_normalen_konten(self):
        erlaubt = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Aufwand')
        ku = self.neuer_kontoumsatz('-100.00')
        self.assertIsNotNone(regel_anlegen_oder_aktualisieren(ku, erlaubt, 'bestaetigung', self.user))


class BestehendeRegelTest(_Basis):
    """Altbestand: eine Stufe-2-Regel zeigt auf 1780/1776/1576 -> kein Vorschlag, keine Auto-Buchung."""

    def setUp(self):
        super().setUp()
        self.objekt.auto_verbuchen_aktiv = True
        self.objekt.save(update_fields=['auto_verbuchen_aktiv'])

    def regel(self, konto, ku):
        return BankMatchRegel.objects.create(
            bankkonto=self.bankkonto, kontrahent_iban=ku.auftraggeber_iban,
            verwendungszweck_hash=verwendungszweck_hash(ku.verwendungszweck),
            gegenkonto=konto, status='aktiv', erstellt_aus='manuell', trefferzahl=1, erstellt_von=self.user,
        )

    def test_regel_loest_weder_vorschlag_noch_auto_buchung_aus(self):
        for nr in ('1780', '1776', '1576'):
            for betrag in ('-100.00', '100.00'):
                BankMatchRegel.objects.all().delete()
                ku = self.neuer_kontoumsatz(betrag)
                regel = self.regel(self.konto(nr), ku)
                vorher = Buchung.objects.count()
                with self.assertLogs(SERVICE_ERK, level='INFO') as logs:
                    fuehre_erkennung_aus(ku)
                ku.refresh_from_db()
                regel.refresh_from_db()
                msg = (nr, betrag)
                self.assertNotEqual(ku.status, 'verbucht', msg)
                self.assertIsNone(ku.buchung_id, msg)
                self.assertNotEqual(ku.erkennungs_quelle, 'bank_match_regel', msg)
                self.assertIsNone(ku.match_regel_id, msg)
                self.assertIsNone(ku.erkannt_gegenkonto_id, msg)         # kein Vorschlag auf das gesperrte Konto
                self.assertEqual(regel.trefferzahl, 1, msg)
                self.assertEqual(Buchung.objects.count(), vorher, msg)
                self.assertFalse(BankErkennungsLog.objects.filter(kontoumsatz=ku, auto_verbucht=True).exists(), msg)
                self.assertTrue(any('USt-Verrechnungskonto' in m and 'ignoriert' in m for m in logs.output), msg)
                self.assertFalse(any('Auto-Booking Fehler' in m for m in logs.output), msg)

    def test_regel_auf_normales_konto_bucht_weiter_automatisch(self):
        erlaubt = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41900', kontoname='Sonstige Erloese')
        ku = self.neuer_kontoumsatz('100.00')
        self.regel(erlaubt, ku)
        fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')

    def test_regel_im_vorjahr_konto_wird_ueber_jahr_aufgeloest_und_gesperrt(self):
        """Die Regel zeigt auf das 1780 eines anderen WJ desselben Objekts: nach der Jahresaufloesung ebenfalls gesperrt."""
        wj26 = lege_wj(self.objekt, jahr=2026, mit_konten=False)
        alt = Konto.objects.create(wirtschaftsjahr=wj26, kontonummer='1780', kontoname='Verrechnung Finanzamt USt')
        ku = self.neuer_kontoumsatz('-100.00')
        self.regel(alt, ku)
        fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertIsNone(ku.match_regel_id)
        self.assertNotEqual(ku.status, 'verbucht')

    def test_ki_vorschlag_auf_gesperrtes_konto_wird_verworfen(self):
        ku = self.neuer_kontoumsatz('-100.00')
        ki = {'konfidenz_decimal': D('0.80'), 'gegenkonto': self.konto('1780'), 'begruendung': 'Finanzamt', 'raw_response': {}}
        with mock.patch(f'{SERVICE_ERK}._ki_vorschlag', return_value=ki):
            fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'vorschlag')
        self.assertEqual(ku.erkennungs_quelle, 'ki')
        self.assertIsNone(ku.erkannt_gegenkonto_id)
        self.assertIn('USt-Konten', ku.erkennungs_begruendung)

    def test_ki_vorschlag_auf_normales_konto_unveraendert(self):
        erlaubt = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Aufwand')
        ku = self.neuer_kontoumsatz('-100.00')
        ki = {'konfidenz_decimal': D('0.80'), 'gegenkonto': erlaubt, 'begruendung': 'Aufwand', 'raw_response': {}}
        with mock.patch(f'{SERVICE_ERK}._ki_vorschlag', return_value=ki):
            fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertEqual(ku.erkannt_gegenkonto_id, erlaubt.id)


class WegCharakterisierungTest(_Basis):
    """F8: WEG-Objekte verhalten sich unveraendert — 1776/1576/1780 sind dort normale Sachkonten."""

    def weg_umfeld(self):
        from apps.objekte.models import Bankkonto
        weg = lege_objekt('990417', typ='WEG', pflichtig=False)
        wj = lege_wj(weg, mit_konten=False)
        bank = Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        konten = {
            nr: Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=f'WEG {nr}', direktes_buchen=True)
            for nr in ('1776', '1576', '1780')
        }
        bankkonto = Bankkonto.objects.create(
            objekt=weg, konto_typ='bewirtschaftung', bezeichnung='Giro WEG', iban='DE89370400440532013000',
        )
        return weg, bank, konten, bankkonto

    def ku(self, weg, bankkonto, betrag, nr):
        return Kontoumsatz.objects.create(
            objekt=weg, bankkonto=bankkonto, sha256_hash=f'weg-riegel-{nr}-{betrag}', betrag=D(betrag),
            buchungsdatum=date(2027, 2, 1), auftraggeber_name='X', auftraggeber_iban='DE12345678901234567890',
            verwendungszweck=f'Test {nr}',
        )

    def test_weg_bucht_weiter_in_beide_richtungen_auf_1780_1776_1576(self):
        weg, bank, konten, bankkonto = self.weg_umfeld()
        for nr, konto in konten.items():
            self.assertFalse(ist_ust_verrechnungskonto_gesperrt(konto), nr)
            self.assertFalse(ist_ust_verrechnungskonto_gesperrt(konto, weg.id), nr)
            aus = verbuche(self.ku(weg, bankkonto, '-40.00', nr), self.user, gegenkonto=konto)
            self.assertEqual((aus.soll_konto.kontonummer, aus.haben_konto.kontonummer, aus.betrag), (nr, '18000', D('40.00')))
            ein = verbuche(self.ku(weg, bankkonto, '60.00', nr), self.user, gegenkonto=konto)
            self.assertEqual((ein.soll_konto.kontonummer, ein.haben_konto.kontonummer, ein.betrag), ('18000', nr, D('60.00')))

    def test_weg_api_sachkonto_zweig_unveraendert(self):
        weg, bank, konten, bankkonto = self.weg_umfeld()
        ku = self.ku(weg, bankkonto, '-40.00', '1780')
        resp = self.api_verbuchen(ku, konten['1780'])
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'verbucht')

    def test_weg_lernt_weiterhin_auf_1780(self):
        weg, bank, konten, bankkonto = self.weg_umfeld()
        ku = self.ku(weg, bankkonto, '-40.00', '1780')
        self.assertIsNotNone(regel_anlegen_oder_aktualisieren(ku, konten['1780'], 'bestaetigung', self.user))
        self.assertEqual(BankMatchRegel.objects.count(), 1)

    def test_weg_bestehende_regel_auf_1780_greift_weiterhin(self):
        weg, bank, konten, bankkonto = self.weg_umfeld()
        weg.auto_verbuchen_aktiv = True
        weg.save(update_fields=['auto_verbuchen_aktiv'])
        ku = self.ku(weg, bankkonto, '-40.00', '1780')
        BankMatchRegel.objects.create(
            bankkonto=bankkonto, kontrahent_iban=ku.auftraggeber_iban,
            verwendungszweck_hash=verwendungszweck_hash(ku.verwendungszweck),
            gegenkonto=konten['1780'], status='aktiv', erstellt_aus='manuell', trefferzahl=1, erstellt_von=self.user,
        )
        fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.erkennungs_quelle), ('verbucht', 'bank_match_regel'))
        self.assertEqual(ku.buchung.soll_konto.kontonummer, '1780')

    def test_weg_generischer_storno_unveraendert(self):
        weg, bank, konten, bankkonto = self.weg_umfeld()
        b = verbuche(self.ku(weg, bankkonto, '-40.00', '1780'), self.user, gegenkonto=konten['1780'])
        resp = self.client.post(f'/api/v1/buchungen/{b.pk}/stornieren/', {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
