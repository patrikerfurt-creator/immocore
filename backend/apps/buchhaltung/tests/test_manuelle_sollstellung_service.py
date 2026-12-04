"""
Unit-Tests: lege_manuelle_sollstellung_an (manuelle Sollstellung je Personenkonto).

Deckt ab: Forderung (+Soll) und Guthaben (−Soll, Entscheidung E1), Split-Anlage,
Routing (Bankkonto/Erlöskonto je BA) und die Validierungen.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.buchhaltung.models import Buchungsart, HausgeldSollstellung, SollstellungSplit
from apps.buchhaltung.services.sollstellung_service import lege_manuelle_sollstellung_an

User = get_user_model()


def _user():
    u, _ = User.objects.get_or_create(username='test-manuell', defaults={'is_staff': True})
    return u


def _objekt():
    from apps.objekte.models import Objekt
    return Objekt.objects.create(
        objekt_typ='WEG',
        bezeichnung='Manuell-Test-Objekt',
        kurzbezeichnung='MTO',
        strasse='Teststraße 1',
        plz='60311',
        ort='Frankfurt',
        verwaltung_seit=date(2020, 1, 1),
        glaeubiger_id='DE98ZZZ09999999999',
    )


def _wj_mit_konten(objekt, jahr=2026):
    """Wirtschaftsjahr + Erlöskonten 41900/41911 anlegen."""
    from apps.objekte.models import Wirtschaftsjahr
    from apps.konten.models import Konto
    wj = Wirtschaftsjahr.objects.create(
        objekt=objekt, jahr=jahr, beginn_monat=1, status='offen',
    )
    for nr, name in (('41900', 'Erlöse Hausgeld VZ'), ('41911', 'Erlöse Rücklage I')):
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=name)
    return wj


def _bankkonten(objekt):
    from apps.objekte.models import Bankkonto
    Bankkonto.objects.create(
        objekt=objekt, konto_typ='bewirtschaftung', bezeichnung='Bewirtschaftung',
        reihenfolge=1, aktiv=True,
    )
    Bankkonto.objects.create(
        objekt=objekt, konto_typ='ruecklage', bezeichnung='Rücklage I',
        reihenfolge=1, aktiv=True,
    )


def _ba(nr, bezeichnung, erloes, bankkonto_typ, ruecklage=False):
    return Buchungsart.objects.update_or_create(
        nr=nr,
        defaults=dict(
            kuerzel=f'B{nr}', bezeichnung=bezeichnung,
            erloeskonto_default_nr=erloes, bankkonto_typ=bankkonto_typ,
            ruecklagen_relevant=ruecklage, system_buchungsart=False,
        ),
    )[0]


def _ev(objekt, einheit_nr='WE01'):
    from apps.objekte.models import Einheit
    from apps.personen.models import Person, EigentumsVerhaeltnis
    einheit = Einheit.objects.create(
        objekt=objekt, einheit_nr=einheit_nr, einheit_typ='Wohnung', lage=f'Lage {einheit_nr}',
    )
    person = Person.objects.create(person_typ='100', anrede='Herr', vorname='Max', nachname='Muster')
    return EigentumsVerhaeltnis.objects.create(person=person, einheit=einheit, beginn=date(2020, 1, 1))


class ManuelleSollstellungTest(TestCase):
    def setUp(self):
        self.user = _user()
        self.objekt = _objekt()
        _wj_mit_konten(self.objekt)
        _bankkonten(self.objekt)
        self.ba900 = _ba('900', 'Hausgeld', '41900', 'bewirtschaftung')
        self.ba911 = _ba('911', 'Rücklage I', '41911', 'ruecklage_nach_index', ruecklage=True)
        self.ev = _ev(self.objekt)

    # ---- Forderung ----------------------------------------------------------

    def test_forderung_legt_header_und_splits_an(self):
        ss = lege_manuelle_sollstellung_an(
            self.ev, periode=date(2026, 3, 1), faellig_am=date(2026, 3, 15),
            betraege_je_ba={self.ba900: Decimal('250.00'), self.ba911: Decimal('50.00')},
            richtung='forderung', grund='Nachforderung TOP 4', user=self.user,
        )
        self.assertEqual(ss.sollstellungs_typ, 'manuell')
        self.assertIsNone(ss.ba_id)
        self.assertIsNone(ss.sollstellungslauf_id)
        self.assertEqual(ss.soll_betrag, Decimal('300.00'))
        self.assertEqual(ss.ist_betrag, Decimal('0'))
        self.assertEqual(ss.status_cached, 'offen')
        self.assertEqual(ss.manuell_grund, 'Nachforderung TOP 4')
        self.assertTrue(ss.opos_nr)

        splits = {s.ba.nr: s for s in ss.splits.all()}
        self.assertEqual(set(splits), {'900', '911'})
        self.assertEqual(splits['900'].betrag, Decimal('250.00'))
        self.assertEqual(splits['911'].betrag, Decimal('50.00'))

    def test_summe_je_split_ist_header_soll(self):
        ss = lege_manuelle_sollstellung_an(
            self.ev, date(2026, 3, 1), date(2026, 3, 15),
            {self.ba900: Decimal('123.45'), self.ba911: Decimal('76.55')},
            user=self.user,
        )
        split_summe = sum((s.betrag for s in ss.splits.all()), Decimal('0'))
        self.assertEqual(split_summe, ss.soll_betrag)
        self.assertEqual(ss.soll_betrag, Decimal('200.00'))

    def test_routing_bankkonto_und_erloeskonto(self):
        ss = lege_manuelle_sollstellung_an(
            self.ev, date(2026, 3, 1), date(2026, 3, 15),
            {self.ba900: Decimal('100.00'), self.ba911: Decimal('40.00')},
            user=self.user,
        )
        splits = {s.ba.nr: s for s in ss.splits.select_related('bankkonto_ziel', 'erloeskonto')}
        self.assertEqual(splits['900'].erloeskonto.kontonummer, '41900')
        self.assertEqual(splits['900'].bankkonto_ziel.konto_typ, 'bewirtschaftung')
        self.assertEqual(splits['911'].erloeskonto.kontonummer, '41911')
        self.assertEqual(splits['911'].bankkonto_ziel.konto_typ, 'ruecklage')

    # ---- Guthaben (E1, −Soll) ----------------------------------------------

    def test_guthaben_wird_negativ_gebucht(self):
        ss = lege_manuelle_sollstellung_an(
            self.ev, date(2026, 3, 1), date(2026, 3, 15),
            {self.ba900: Decimal('80.00')},
            richtung='guthaben', grund='Gutschrift zu viel gezahltes Hausgeld', user=self.user,
        )
        self.assertEqual(ss.soll_betrag, Decimal('-80.00'))
        self.assertEqual(ss.status_cached, 'offen')
        split = ss.splits.get()
        self.assertEqual(split.betrag, Decimal('-80.00'))
        # DB-Persistenz trotz CheckConstraint negative_betrag_nur_korrektur
        ss.refresh_from_db()
        self.assertEqual(ss.soll_betrag, Decimal('-80.00'))

    # ---- Validierungen ------------------------------------------------------

    def test_leere_positionen_abgelehnt(self):
        with self.assertRaises(ValidationError):
            lege_manuelle_sollstellung_an(
                self.ev, date(2026, 3, 1), date(2026, 3, 15), {}, user=self.user,
            )

    def test_negativer_eingabebetrag_abgelehnt(self):
        with self.assertRaises(ValidationError):
            lege_manuelle_sollstellung_an(
                self.ev, date(2026, 3, 1), date(2026, 3, 15),
                {self.ba900: Decimal('-5.00')}, user=self.user,
            )

    def test_ungueltige_richtung_abgelehnt(self):
        with self.assertRaises(ValidationError):
            lege_manuelle_sollstellung_an(
                self.ev, date(2026, 3, 1), date(2026, 3, 15),
                {self.ba900: Decimal('10.00')}, richtung='xyz', user=self.user,
            )

    def test_nicht_9xx_ba_abgelehnt(self):
        ba040 = _ba('040', 'Sachkonto', '', 'bewirtschaftung')
        with self.assertRaises(ValidationError):
            lege_manuelle_sollstellung_an(
                self.ev, date(2026, 3, 1), date(2026, 3, 15),
                {ba040: Decimal('10.00')}, user=self.user,
            )

    def test_ba_ohne_erloeskonto_im_objekt_abgelehnt(self):
        # BA 912 ist 9xx, hat aber im Objekt kein Erlöskonto (kein 41912-Konto).
        ba912 = _ba('912', 'Rücklage II', '41912', 'ruecklage_nach_index', ruecklage=True)
        with self.assertRaises(ValidationError):
            lege_manuelle_sollstellung_an(
                self.ev, date(2026, 3, 1), date(2026, 3, 15),
                {ba912: Decimal('10.00')}, user=self.user,
            )
        self.assertFalse(
            HausgeldSollstellung.objects.filter(sollstellungs_typ='manuell').exists()
        )
