"""Stufe 4f-9a, F8: Charakterisierung - die bestehende WEG-Automatik (Stufe 1b, 2, 2b) und ``auto_verbuchen_aktiv`` verhalten sich mit
eingeschaltetem globalem Schalter ``MIET_AUTOBUCHUNG_AKTIV`` exakt wie mit ausgeschaltetem. Die Auto-Buchung Mieterzahlungen beruehrt kein WEG-Objekt.
"""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.test import TestCase, override_settings

from apps.buchhaltung.models import (
    BankErkennungsLog, BankMatchRegel, Buchung, Kontoumsatz, MietAutobuchungEntscheid, MietAutobuchungLauf,
)
from apps.buchhaltung.services import miet_autobuchung_service as svc
from apps.buchhaltung.services.ebanking_erkennungs_service import fuehre_erkennung_aus, verwendungszweck_hash
from apps.buchhaltung.tests.test_ebanking import _make_ku, _make_user, _setup_objekt_und_konten
from apps.buchhaltung.tests.miet_autobuchung_hilfen import P_IBAN_NORM, AutobuchungBasis
from apps.konten.models import Abrechnungsart, Konto, Personenkonto
from apps.objekte.models import Einheit, Objekt
from apps.personen.models import EigentumsVerhaeltnis, HausgeldHistorie, Person

EV_IBAN = 'DE36512500000013496846'
REGEL_IBAN = 'DE12345678901234567890'
FINDE = 'apps.buchhaltung.services.miet_erkennungs_service.finde_mieter_vorschlag'


class WegBasis(TestCase):

    def setUp(self):
        (self.objekt, self.wj, self.bank_konto, self.aufwand_konto,
         self.erloes_konto, self.summierung_konto, self.bankkonto) = _setup_objekt_und_konten()
        self.user = _make_user()
        self.person = Person.objects.create(person_typ='100', vorname='Ella', nachname='Petrovic', ibans=[EV_IBAN])
        self.einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr='2', einheit_typ='wohnung', lage='EG')
        self.ev = EigentumsVerhaeltnis.objects.create(person=self.person, einheit=self.einheit, beginn=date(2020, 1, 1))
        self.pk = Personenkonto.objects.get(vertrag=self.ev)
        abr = Abrechnungsart.objects.create(objekt=self.objekt, code='900', bezeichnung='Hausgeld')
        HausgeldHistorie.objects.create(
            eigentumsverhaeltnis=self.ev, abrechnungsart=abr, betrag=Decimal('483.11'), gueltig_ab=date(2026, 1, 1), quelle='import',
            import_referenz='testdaten', erstellt_von=self.user,
        )
        BankMatchRegel.objects.create(
            bankkonto=self.bankkonto, kontrahent_iban=REGEL_IBAN, verwendungszweck_hash=verwendungszweck_hash('Strom Januar 2026'),
            gegenkonto=self.aufwand_konto, status='aktiv', erstellt_aus='bestaetigung', trefferzahl=1, erstellt_von=self.user,
        )

    def eingang(self, betrag, iban, hash_):
        return Kontoumsatz.objects.create(
            objekt=self.objekt, bankkonto=self.bankkonto, sha256_hash=hash_, betrag=Decimal(betrag), buchungsdatum=date(2026, 1, 15),
            auftraggeber_name='Zahler', auftraggeber_iban=iban, verwendungszweck='Strom Januar 2026',
        )

    def ergebnis(self, betrag, iban, hash_, schalter):
        """Erkennung mit Schalter an/aus: liefert alles Beobachtbare als Tupel."""
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=schalter):
            ku = fuehre_erkennung_aus(self.eingang(betrag, iban, hash_))
        ku = Kontoumsatz.objects.get(pk=ku.pk)
        log = BankErkennungsLog.objects.filter(kontoumsatz=ku).order_by('erstellt_am').last()
        return (ku.status, ku.erkennungs_quelle, ku.erkennungs_konfidenz, ku.buchung_id is not None, ku.match_regel_id is not None,
                ku.erkannt_eigentumsverhaeltnis_id, log.stufe_erreicht, log.auto_verbucht)


class WegAutomatikUnveraendertTest(WegBasis):

    def vergleiche(self, betrag, iban, erwartet):
        aus = self.ergebnis(betrag, iban, f'h_{betrag}_{iban}_aus', False)
        an = self.ergebnis(betrag, iban, f'h_{betrag}_{iban}_an', True)
        self.assertEqual(aus, an)
        self.assertEqual(aus[:4], erwartet)

    def test_stufe_1b_iban_und_betrag_gleich_soll_bucht_automatisch(self):
        self.vergleiche('483.11', EV_IBAN, ('verbucht', 'iban_ev', Decimal('1.00'), True))

    def test_stufe_2b_abweichender_betrag_bleibt_vorschlag(self):
        self.vergleiche('400.00', EV_IBAN, ('vorschlag', 'iban_ev_abweichend', Decimal('0.70'), False))

    def test_stufe_2_regel_bucht_bei_auto_verbuchen_aktiv(self):
        self.vergleiche('-500.00', REGEL_IBAN, ('verbucht', 'bank_match_regel', Decimal('1.00'), True))

    def test_stufe_2_regel_ohne_auto_verbuchen_nur_vorschlag(self):
        self.objekt.auto_verbuchen_aktiv = False
        self.objekt.save(update_fields=['auto_verbuchen_aktiv'])
        self.vergleiche('-500.00', REGEL_IBAN, ('erkannt', 'bank_match_regel', Decimal('1.00'), False))

    def test_weg_objekt_wird_vom_lauf_nie_beruehrt(self):
        self.eingang('-500.00', REGEL_IBAN, 'h_lauf')
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=True):
            self.assertEqual(svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')['objekte'], [])
            self.assertEqual(svc.fuehre_lauf_aus(None, 'zeitplan')['objekte'], [])
            self.assertFalse(svc.loese_lauf_nach_import_aus([self.objekt.pk]))
        buchungen = Buchung.objects.count()
        self.assertEqual((MietAutobuchungEntscheid.objects.count(), MietAutobuchungLauf.objects.count()), (0, 0))
        self.assertEqual(Buchung.objects.count(), buchungen)

    def test_weg_objekt_hat_modus_aus_und_kein_kandidat(self):
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'aus')
        self.assertEqual(list(svc.kandidaten(self.objekt)), [])


class Stufe2SperreMitSchalterTest(AutobuchungBasis):
    """Die Stufe-2-Sperre (Regel auf Mieter-IBAN darf nie buchen) bleibt bei eingeschaltetem Schalter und aktivem Modus wirksam."""

    def test_stufe_2_regel_auf_mieter_iban_bucht_nie(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(auto_verbuchen_aktiv=True)
        konto = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Strom', kontoart='standard',
                                     direktes_buchen=True)
        regel = BankMatchRegel.objects.create(
            bankkonto=self.bankkonto, kontrahent_iban=P_IBAN_NORM, verwendungszweck_hash=verwendungszweck_hash('Zahlung'),
            gegenkonto=konto, status='aktiv', erstellt_aus='manuell', trefferzahl=1, erstellt_von=self.user,
        )
        with mock.patch(FINDE, return_value=None):
            ku = self.ku(vz='Zahlung')
        self.assertNotEqual(ku.erkennungs_quelle, 'bank_match_regel')
        self.assertIsNone(ku.buchung_id)
        regel.refresh_from_db()
        self.assertEqual(regel.trefferzahl, 1)

    def test_mieter_erkennung_bucht_mit_auto_verbuchen_und_probelauf_nie(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(auto_verbuchen_aktiv=True)
        self.sollstellung()
        buchungen = Buchung.objects.count()
        ku = self.ku()
        svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        self.assertEqual((ku.status, ku.erkennungs_quelle), ('vorschlag', 'miet_iban'))
        self.assertEqual(Buchung.objects.count(), buchungen)
