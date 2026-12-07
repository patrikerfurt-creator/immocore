"""Stufe 1 Mietbuchhaltung (A3/A4): Personenkonto fuer Mieter, Anlage-Service, Nummernbereiche."""
from datetime import date

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.konten.models import Abrechnungsart, Personenkonto, Unterkonto
from apps.konten.services import (
    personenkonto_anlegen, personenkonto_fuer_mietvertrag_anlegen,
)
from apps.objekte.models import Einheit, Objekt
from apps.personen.models import EigentumsVerhaeltnis, Mietvertrag, Person


def _objekt(nr, typ='SEV', **kw):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ,
        strasse='Teststr. 1', plz='60000', ort='Teststadt',
        verwaltung_seit=date(2020, 1, 1), **kw,
    )


def _einheit(objekt, nr):
    return Einheit.objects.create(objekt=objekt, einheit_nr=nr, einheit_typ='Gewerbe', lage='EG')


def _person(name):
    return Person.objects.create(person_typ='200', nachname=name)


def _mv(einheit, mieter=None, **kw):
    return Mietvertrag.objects.create(
        einheit=einheit, mieter=mieter or _person(f'M{einheit.einheit_nr}'),
        beginn=date(2024, 1, 1), kaltmiete=500, **kw,
    )


def _ev(einheit, name=None):
    """EV anlegen; das Signal create_personenkonto erzeugt das Eigentuemerkonto."""
    return EigentumsVerhaeltnis.objects.create(
        einheit=einheit, person=_person(name or f'E{einheit.einheit_nr}'),
        beginn=date(2024, 1, 1),
    )


def _ev_ohne_konto(einheit):
    """EV ohne Personenkonto (Signal-Konto entfernt, frische Instanz ohne Cache)."""
    ev = _ev(einheit)
    ev.personenkonto.delete()
    return EigentumsVerhaeltnis.objects.get(pk=ev.pk)


class PersonenkontoConstraintTest(TestCase):

    def setUp(self):
        self.objekt = _objekt('K0001')
        self.e1 = _einheit(self.objekt, '1')
        self.e2 = _einheit(self.objekt, '2')
        self.ev = _ev(self.e1)
        self.ev2 = _ev(self.e2)
        self.mv = _mv(_einheit(self.objekt, '3'))
        self.person = _person('Inhaber')

    def _pk(self, nr, **kw):
        return Personenkonto(objekt=self.objekt, eigentuemer=self.person, kontonummer=nr, **kw)

    def test_eigentuemerkonto_mit_vertrag_ok(self):
        pk = self.ev.personenkonto
        self.assertEqual(pk.debitor_typ, 'eigentuemer')
        self.assertIsNone(pk.mietvertrag)
        self.assertFalse(pk.ist_mieterkonto)

    def test_mieterkonto_mit_mietvertrag_ok(self):
        pk = self._pk('5000', debitor_typ='mieter', mietvertrag=self.mv)
        pk.save()
        self.assertTrue(pk.ist_mieterkonto)
        self.assertEqual(pk.vertragsanker, self.mv)
        self.assertEqual(pk.einheit, self.mv.einheit)
        self.assertEqual(pk.kontoinhaber, self.person)

    def test_eigentuemerkonto_vertragsanker_und_einheit(self):
        pk = self.ev.personenkonto
        self.assertEqual(pk.vertragsanker, self.ev)
        self.assertEqual(pk.einheit, self.e1)

    def test_beide_anker_verletzt_constraint(self):
        for typ in ('eigentuemer', 'mieter'):
            with self.assertRaises(IntegrityError), transaction.atomic():
                self._pk('7000', debitor_typ=typ, vertrag=self.ev2.personenkonto.vertrag,
                         mietvertrag=self.mv).save()

    def test_kein_anker_verletzt_constraint(self):
        for typ in ('eigentuemer', 'mieter'):
            with self.assertRaises(IntegrityError), transaction.atomic():
                self._pk('7001', debitor_typ=typ).save()

    def test_falscher_debitor_typ_verletzt_constraint(self):
        # Mietvertrag aber Typ eigentuemer
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._pk('7002', debitor_typ='eigentuemer', mietvertrag=self.mv).save()
        # EV aber Typ mieter: EV ohne Konto noetig -> Konto des EV entfernen
        self.ev2.personenkonto.delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._pk('7003', debitor_typ='mieter', vertrag=self.ev2).save()

    def test_unbekannter_debitor_typ_verletzt_constraint(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._pk('7004', debitor_typ='x', mietvertrag=self.mv).save()

    def test_clean_mieter_muss_zum_mietvertrag_passen(self):
        pk = self._pk('5000', debitor_typ='mieter', mietvertrag=self.mv)  # falscher Inhaber
        with self.assertRaises(ValidationError) as ctx:
            pk.clean()
        self.assertIn('eigentuemer', ctx.exception.message_dict)

    def test_clean_objekt_muss_zum_mietvertrag_passen(self):
        anderes = _objekt('K0002')
        pk = Personenkonto(objekt=anderes, eigentuemer=self.mv.mieter, kontonummer='5000',
                           debitor_typ='mieter', mietvertrag=self.mv)
        with self.assertRaises(ValidationError) as ctx:
            pk.clean()
        self.assertIn('objekt', ctx.exception.message_dict)

    def test_clean_nur_zh_sev(self):
        weg = _objekt('K0003', 'WEG')
        mv = _mv(_einheit(weg, '1'))
        pk = Personenkonto(objekt=weg, eigentuemer=mv.mieter, kontonummer='5000',
                           debitor_typ='mieter', mietvertrag=mv)
        with self.assertRaises(ValidationError) as ctx:
            pk.clean()
        self.assertIn('mietvertrag', ctx.exception.message_dict)

    def test_clean_gueltiges_mieterkonto(self):
        pk = Personenkonto(objekt=self.objekt, eigentuemer=self.mv.mieter, kontonummer='5000',
                           debitor_typ='mieter', mietvertrag=self.mv)
        pk.clean()

    def test_mietvertrag_mit_konto_nicht_loeschbar(self):
        from django.db.models import ProtectedError
        pk, _ = personenkonto_fuer_mietvertrag_anlegen(self.mv)
        with self.assertRaises(ProtectedError):
            self.mv.delete()


class MieterkontoServiceTest(TestCase):

    def test_nummern_5000_dann_5001(self):
        o = _objekt('S0001', 'ZH')
        pk1, c1 = personenkonto_fuer_mietvertrag_anlegen(_mv(_einheit(o, '1')))
        pk2, c2 = personenkonto_fuer_mietvertrag_anlegen(_mv(_einheit(o, '2')))
        self.assertTrue(c1 and c2)
        self.assertEqual((pk1.kontonummer, pk2.kontonummer), ('5000', '5001'))
        self.assertEqual(pk1.debitor_typ, 'mieter')
        self.assertIsNone(pk1.vertrag)
        self.assertEqual(pk1.eigentuemer, pk1.mietvertrag.mieter)
        self.assertEqual(pk1.status, 'aktiv')

    def test_nummern_je_objekt_getrennt(self):
        pk_a, _ = personenkonto_fuer_mietvertrag_anlegen(_mv(_einheit(_objekt('S0002', 'ZH'), '1')))
        pk_b, _ = personenkonto_fuer_mietvertrag_anlegen(_mv(_einheit(_objekt('S0003', 'SEV'), '1')))
        self.assertEqual((pk_a.kontonummer, pk_b.kontonummer), ('5000', '5000'))

    def test_idempotent(self):
        mv = _mv(_einheit(_objekt('S0004'), '1'))
        pk1, c1 = personenkonto_fuer_mietvertrag_anlegen(mv)
        pk2, c2 = personenkonto_fuer_mietvertrag_anlegen(mv)
        self.assertTrue(c1)
        self.assertFalse(c2)
        self.assertEqual(pk1.pk, pk2.pk)
        self.assertEqual(Personenkonto.objects.filter(mietvertrag=mv).count(), 1)

    def test_idempotent_mit_frischer_instanz(self):
        mv = _mv(_einheit(_objekt('S0005'), '1'))
        personenkonto_fuer_mietvertrag_anlegen(mv)
        _, created = personenkonto_fuer_mietvertrag_anlegen(Mietvertrag.objects.get(pk=mv.pk))
        self.assertFalse(created)

    def test_weg_objekt_wird_abgelehnt(self):
        mv = _mv(_einheit(_objekt('S0006', 'WEG'), '1'))
        with self.assertRaises(ValidationError):
            personenkonto_fuer_mietvertrag_anlegen(mv)
        self.assertFalse(Personenkonto.objects.filter(mietvertrag=mv).exists())

    def test_ueberlauf_ueber_9999(self):
        o = _objekt('S0007')
        mv0 = _mv(_einheit(o, '1'))
        Personenkonto.objects.create(
            objekt=o, eigentuemer=mv0.mieter, vertrag=None, mietvertrag=mv0,
            debitor_typ='mieter', kontonummer='9999',
        )
        mv = _mv(_einheit(o, '2'))
        with self.assertRaises(ValidationError):
            personenkonto_fuer_mietvertrag_anlegen(mv)

    def test_ev_nummern_springen_nicht_in_mieterbereich_signal(self):
        o = _objekt('S0008', 'SEV')
        ev1 = _ev(_einheit(o, '1'))
        ev2 = _ev(_einheit(o, '2'))
        pk_m, _ = personenkonto_fuer_mietvertrag_anlegen(_mv(_einheit(o, '3')))
        ev3 = _ev(_einheit(o, '4'))
        self.assertEqual(ev1.personenkonto.kontonummer, '0001')
        self.assertEqual(ev2.personenkonto.kontonummer, '0002')
        self.assertEqual(pk_m.kontonummer, '5000')
        self.assertEqual(ev3.personenkonto.kontonummer, '0003')

    def test_ev_nummern_springen_nicht_in_mieterbereich_service(self):
        o = _objekt('S0009', 'SEV')
        personenkonto_fuer_mietvertrag_anlegen(_mv(_einheit(o, '1')))
        ev_a = _ev_ohne_konto(_einheit(o, '2'))
        ev_b = _ev_ohne_konto(_einheit(o, '3'))
        # Startwert 1000 des Service bleibt, Mieterkonto 5000 verschiebt nichts
        self.assertEqual(personenkonto_anlegen(ev_a, o)[0].kontonummer, '1000')
        self.assertEqual(personenkonto_anlegen(ev_b, o)[0].kontonummer, '1001')

    def test_ev_service_startwert_1000_unveraendert(self):
        o = _objekt('S0010', 'WEG')
        evs = [_ev_ohne_konto(_einheit(o, str(i))) for i in range(3)]
        nummern = [personenkonto_anlegen(ev, o)[0].kontonummer for ev in evs]
        self.assertEqual(nummern, ['1000', '1001', '1002'])

    def test_ev_signal_nummern_ohne_mieterkonten_wie_vorher(self):
        o = _objekt('S0011', 'WEG')
        nummern = [_ev(_einheit(o, str(i))).personenkonto.kontonummer for i in range(4)]
        self.assertEqual(nummern, ['0001', '0002', '0003', '0004'])

    def test_keine_unterkonten_fuer_mieterkonto(self):
        o = _objekt('S0012')
        Abrechnungsart.objects.create(objekt=o, code='900', bezeichnung='Hausgeld')
        pk, _ = personenkonto_fuer_mietvertrag_anlegen(_mv(_einheit(o, '1')))
        self.assertEqual(Unterkonto.objects.filter(personenkonto=pk).count(), 0)

    def test_abrechnungsart_signal_nur_fuer_eigentuemerkonten(self):
        o = _objekt('S0013')
        ev = _ev(_einheit(o, '1'))
        pk_m, _ = personenkonto_fuer_mietvertrag_anlegen(_mv(_einheit(o, '2')))
        Abrechnungsart.objects.create(objekt=o, code='911', bezeichnung='Ruecklage')
        self.assertEqual(ev.personenkonto.unterkonten.count(), 1)
        self.assertEqual(pk_m.unterkonten.count(), 0)


class MieterkontenNachziehenCommandTest(TestCase):

    def _setup(self):
        self.zh = _objekt('C0001', 'ZH')
        self.weg = _objekt('C0002', 'WEG')
        self.mv1 = _mv(_einheit(self.zh, '1'))
        self.mv2 = _mv(_einheit(self.zh, '2'))
        self.mv_weg = _mv(_einheit(self.weg, '1'))

    def test_dry_run_schreibt_nichts(self):
        self._setup()
        call_command('mieterkonten_nachziehen', '--dry-run', stdout=_Sink())
        self.assertEqual(Personenkonto.objects.filter(debitor_typ='mieter').count(), 0)

    def test_legt_konten_an_und_ist_idempotent(self):
        self._setup()
        call_command('mieterkonten_nachziehen', stdout=_Sink())
        self.assertEqual(
            sorted(Personenkonto.objects.filter(debitor_typ='mieter').values_list('kontonummer', flat=True)),
            ['5000', '5001'],
        )
        self.assertFalse(Personenkonto.objects.filter(mietvertrag=self.mv_weg).exists())
        call_command('mieterkonten_nachziehen', stdout=_Sink())
        self.assertEqual(Personenkonto.objects.filter(debitor_typ='mieter').count(), 2)


class _Sink:
    def write(self, *a, **k):
        pass

    def flush(self):
        pass
