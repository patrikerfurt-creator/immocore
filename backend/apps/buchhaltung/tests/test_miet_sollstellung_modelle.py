"""Stufe 3b: Modelle MietSollstellungslauf/-Sollstellung/-Position, Buchung-Zusatzfelder, hat_miet_sollstellungen."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone

from apps.buchhaltung.models import (
    Buchung, Buchungsart, MietSollstellung, MietSollstellungPosition, MietSollstellungslauf,
)
from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr
from apps.konten.models import Konto
from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
from apps.objekte.models import Einheit, Objekt, Wirtschaftsjahr
from apps.personen.models import Mietvertrag, Person


class MietSollstellungTestBasis(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user('ms-test', password='x')
        self.objekt = Objekt.objects.create(
            bezeichnung='MS-Obj', objektnummer='990301', objekt_typ='ZH',
            strasse='Teststr. 1', plz='60000', ort='Teststadt',
            verwaltung_seit=date(2020, 1, 1), umsatzsteuer_pflichtig=True,
        )
        self.einheit = Einheit.objects.create(
            objekt=self.objekt, einheit_nr='1', einheit_typ='Gewerbe', lage='EG',
        )
        self.mieter = Person.objects.create(person_typ='200', nachname='Mieter')
        self.mv = Mietvertrag.objects.create(
            einheit=self.einheit, mieter=self.mieter,
            beginn=date(2027, 1, 1), kaltmiete=Decimal('1000.00'),
            nebenkosten_vorauszahlung=Decimal('200.00'),
            umsatzsteuer_option=True, ust_satz=Decimal('19.00'),
        )
        self.pk, _ = personenkonto_fuer_mietvertrag_anlegen(self.mv)
        self.wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2027, beginn_monat=1)
        self.k_miete = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41500', kontoname='Erlöse Miete')
        self.k_nk = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41600', kontoname='Erlöse NK')
        self.k_ust = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='01776', kontoname='USt 19 %')
        self.ba_miete = Buchungsart.objects.get(nr='015')
        self.ba_nk = Buchungsart.objects.get(nr='016')

    def _ss(self, **kw):
        daten = dict(
            objekt=self.objekt, mietvertrag=self.mv, personenkonto=self.pk,
            periode=date(2027, 1, 1), leistung_von=date(2027, 1, 1), leistung_bis=date(2027, 1, 31),
            tage_anteil=31, tage_monat=31, faellig_am=date(2027, 1, 1),
            opos_nr=naechste_opos_nr(self.objekt),
            umsatzsteuer_option=True, ust_satz=Decimal('19.00'),
            objekt_ust_pflichtig=True, versteuerung_objekt='soll', buchungsmethode='soll',
            kaltmiete_monat=Decimal('1000.00'), nk_monat=Decimal('200.00'),
            summe_netto=Decimal('1200.00'), summe_ust=Decimal('228.00'),
            summe_brutto=Decimal('1428.00'), erstellt_von=self.user,
        )
        daten.update(kw)
        return MietSollstellung.objects.create(**daten)

    def _fehler(self, **kw):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._ss(**kw)


class MietSollstellungConstraintTest(MietSollstellungTestBasis):

    def test_anlage_ok(self):
        ss = self._ss()
        self.assertEqual(ss.status, 'offen')
        self.assertEqual(ss.ist_betrag, 0)
        self.assertEqual(ss.typ, 'miete')
        self.assertEqual(list(self.mv.miet_sollstellungen.all()), [ss])

    def test_unique_je_vertrag_und_periode(self):
        self._ss()
        self._fehler()

    def test_andere_periode_ok(self):
        self._ss()
        self._ss(periode=date(2027, 2, 1), leistung_von=date(2027, 2, 1),
                 leistung_bis=date(2027, 2, 28), tage_anteil=28, tage_monat=28,
                 faellig_am=date(2027, 2, 1))

    def test_neuanlage_nach_storno_moeglich(self):
        alt = self._ss()
        alt.storniert_am = timezone.now()
        alt.save(update_fields=['storniert_am'])
        self._ss()
        self.assertEqual(MietSollstellung.objects.filter(mietvertrag=self.mv).count(), 2)
        self.assertEqual(MietSollstellung.objects.filter(storniert_am__isnull=True).count(), 1)

    def test_brutto_gleich_netto_plus_ust(self):
        self._fehler(summe_brutto=Decimal('1429.00'))

    def test_brutto_positiv(self):
        self._fehler(summe_netto=Decimal('0'), summe_ust=Decimal('0'), summe_brutto=Decimal('0'))

    def test_brutto_negativ_abgelehnt(self):
        self._fehler(umsatzsteuer_option=False, summe_netto=Decimal('-5'), summe_ust=Decimal('0'),
                     summe_brutto=Decimal('-5'))

    def test_ohne_option_keine_ust(self):
        self._fehler(umsatzsteuer_option=False)

    def test_steuerfrei_ohne_ust_ok(self):
        self._ss(umsatzsteuer_option=False, summe_ust=Decimal('0'), summe_brutto=Decimal('1200.00'),
                 buchungsmethode='ist')

    def test_buchungsmethode_nur_soll_oder_ist(self):
        self._fehler(buchungsmethode='egal')

    def test_opos_nr_unique(self):
        ss = self._ss()
        self._fehler(periode=date(2027, 2, 1), opos_nr=ss.opos_nr)

    def test_protect_auf_mietvertrag_und_personenkonto(self):
        self._ss()
        with self.assertRaises(ProtectedError):
            self.mv.delete()

    def test_status_property(self):
        ss = self._ss()
        ss.ist_betrag = Decimal('100.00')
        self.assertEqual(ss.status, 'teilbezahlt')
        ss.ist_betrag = Decimal('1428.00')
        self.assertEqual(ss.status, 'ausgeglichen')
        ss.storniert_am = timezone.now()
        self.assertEqual(ss.status, 'storniert')


class MietSollstellungPositionTest(MietSollstellungTestBasis):

    def _pos(self, ss, **kw):
        daten = dict(
            sollstellung=ss, ba=self.ba_miete, erloeskonto=self.k_miete, ust_konto=self.k_ust,
            netto=Decimal('1000.00'), ust_satz=Decimal('19.00'),
            ust_betrag=Decimal('190.00'), brutto=Decimal('1190.00'),
        )
        daten.update(kw)
        return MietSollstellungPosition.objects.create(**daten)

    def test_anlage_ok_und_related_name(self):
        ss = self._ss()
        self._pos(ss)
        self._pos(ss, ba=self.ba_nk, erloeskonto=self.k_nk, netto=Decimal('200.00'),
                  ust_betrag=Decimal('38.00'), brutto=Decimal('238.00'))
        self.assertEqual(ss.positionen.count(), 2)

    def test_steuerfreie_position_ohne_ust_konto_und_satz(self):
        ss = self._ss(umsatzsteuer_option=False, summe_ust=Decimal('0'), summe_brutto=Decimal('1200.00'))
        pos = self._pos(ss, ust_konto=None, ust_satz=None, ust_betrag=Decimal('0'), brutto=Decimal('1000.00'))
        self.assertIsNone(pos.ust_konto)

    def test_unique_sollstellung_ba(self):
        ss = self._ss()
        self._pos(ss)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._pos(ss)

    def test_brutto_gleich_netto_plus_ust(self):
        ss = self._ss()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._pos(ss, brutto=Decimal('1191.00'))

    def test_netto_nicht_negativ(self):
        ss = self._ss()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._pos(ss, netto=Decimal('-1.00'), ust_betrag=Decimal('0'), brutto=Decimal('-1.00'))

    def test_erloeskonto_pflicht(self):
        ss = self._ss()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._pos(ss, erloeskonto=None)


class MietSollstellungslaufTest(MietSollstellungTestBasis):

    def _lauf(self, **kw):
        daten = dict(objekt=self.objekt, periode=date(2027, 1, 1), erstellt_von=self.user)
        daten.update(kw)
        return MietSollstellungslauf.objects.create(**daten)

    def test_defaults(self):
        lauf = self._lauf()
        self.assertEqual(lauf.status, 'commited')
        self.assertEqual(lauf.anzahl, 0)
        self.assertEqual(lauf.fehler_details, [])

    def test_zweiter_commited_lauf_je_objekt_periode_abgelehnt(self):
        self._lauf()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._lauf()

    def test_neuer_lauf_nach_storno_moeglich(self):
        alt = self._lauf()
        alt.status = 'storniert'
        alt.save(update_fields=['status'])
        self._lauf()

    def test_andere_periode_ok(self):
        self._lauf()
        self._lauf(periode=date(2027, 2, 1))

    def test_sollstellung_verweist_auf_lauf(self):
        lauf = self._lauf()
        ss = self._ss(lauf=lauf)
        self.assertEqual(list(lauf.sollstellungen.all()), [ss])
        with self.assertRaises(ProtectedError):
            lauf.delete()


class BuchungZusatzfelderTest(MietSollstellungTestBasis):

    def test_defaults_null_und_leer(self):
        b = Buchung.objects.create(
            objekt=self.objekt, betrag=Decimal('10.00'), buchungsdatum=date(2027, 1, 5),
            soll_konto=self.k_miete, haben_konto=self.k_nk, status='festgeschrieben',
        )
        b.refresh_from_db()
        self.assertIsNone(b.miet_sollstellung)
        self.assertIsNone(b.ust_satz)
        self.assertEqual(b.steuer_kz, '')

    def test_weg_buchung_unveraendert(self):
        weg = Objekt.objects.create(
            bezeichnung='WEG-Obj', objektnummer='990302', objekt_typ='WEG',
            strasse='Teststr. 2', plz='60000', ort='Teststadt',
            verwaltung_seit=date(2020, 1, 1),
        )
        b = Buchung.objects.create(
            objekt=weg, betrag=Decimal('50.00'), buchungsdatum=date(2027, 1, 5), status='entwurf',
        )
        b.refresh_from_db()
        self.assertEqual((b.miet_sollstellung_id, b.ust_satz, b.steuer_kz), (None, None, ''))

    def test_miet_buchung_mit_zusatzfeldern(self):
        ss = self._ss()
        b = Buchung.objects.create(
            objekt=self.objekt, betrag=Decimal('190.00'), buchungsdatum=date(2027, 1, 1),
            personenkonto=self.pk, haben_konto=self.k_ust, buchungsart=self.ba_miete,
            status='festgeschrieben', miet_sollstellung=ss,
            ust_satz=Decimal('19.00'), steuer_kz='ust_pflichtig',
        )
        b.refresh_from_db()
        self.assertEqual(b.miet_sollstellung, ss)
        self.assertEqual(b.ust_satz, Decimal('19.00'))
        self.assertEqual(b.steuer_kz, 'ust_pflichtig')
        self.assertEqual(list(ss.buchungen.all()), [b])
        with self.assertRaises(ProtectedError):
            ss.delete()


class HatMietSollstellungenTest(MietSollstellungTestBasis):

    def test_ohne_sollstellung_false(self):
        self.assertFalse(self.mv.hat_miet_sollstellungen())

    def test_mit_sollstellung_true(self):
        self._ss()
        self.assertTrue(self.mv.hat_miet_sollstellungen())

    def test_nur_stornierte_false(self):
        ss = self._ss()
        ss.storniert_am = timezone.now()
        ss.save(update_fields=['storniert_am'])
        self.assertFalse(self.mv.hat_miet_sollstellungen())

    def test_storniert_und_neu_true(self):
        alt = self._ss()
        alt.storniert_am = timezone.now()
        alt.save(update_fields=['storniert_am'])
        self._ss()
        self.assertTrue(self.mv.hat_miet_sollstellungen())

    def test_anderer_vertrag_unberuehrt(self):
        einheit2 = Einheit.objects.create(objekt=self.objekt, einheit_nr='2', einheit_typ='Gewerbe', lage='1.OG')
        mv2 = Mietvertrag.objects.create(
            einheit=einheit2, mieter=self.mieter, beginn=date(2027, 1, 1), kaltmiete=Decimal('500.00'),
        )
        self._ss()
        self.assertFalse(mv2.hat_miet_sollstellungen())

    def test_ungespeicherte_instanz_false(self):
        neu = Mietvertrag(einheit=self.einheit, mieter=self.mieter, beginn=date(2028, 1, 1), kaltmiete=1)
        self.assertFalse(neu.hat_miet_sollstellungen())
