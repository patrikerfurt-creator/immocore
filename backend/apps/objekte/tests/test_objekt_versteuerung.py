"""Stufe 1 Mietbuchhaltung (A1): Objekt.versteuerung, DB-Constraints und clean()-Sperren."""
from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.objekte.models import Einheit, Objekt
from apps.personen.models import Mietvertrag, Person


def _objekt(nr, typ='ZH', **kw):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ,
        strasse='Teststr. 1', plz='60000', ort='Teststadt',
        verwaltung_seit=date(2020, 1, 1), **kw,
    )


def _einheit(objekt, nr='1', typ='Gewerbe'):
    return Einheit.objects.create(objekt=objekt, einheit_nr=nr, einheit_typ=typ, lage='EG')


def _mieter(name='Mieter'):
    return Person.objects.create(person_typ='200', nachname=name)


class ObjektConstraintTest(TestCase):

    def test_default_versteuerung_ist(self):
        self.assertEqual(_objekt('V0001').versteuerung, 'ist')

    def test_weg_mit_umsatzsteuer_verletzt_constraint(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            _objekt('V0002', 'WEG', umsatzsteuer_pflichtig=True)

    def test_weg_ohne_umsatzsteuer_ok(self):
        _objekt('V0003', 'WEG', umsatzsteuer_pflichtig=False, versteuerung='soll')

    def test_kleinschreibung_weg_stoert_constraint_nicht(self):
        # Bestehende Tests legen Objekte mit objekt_typ='weg' an; der Constraint
        # vergleicht exakt mit 'WEG' und darf diese nicht treffen.
        _objekt('V0004', 'weg', umsatzsteuer_pflichtig=True)

    def test_ungueltige_versteuerung_verletzt_constraint(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            _objekt('V0005', 'ZH', versteuerung='xx')

    def test_zh_und_sev_mit_steuer_und_soll_ok(self):
        for nr, typ in (('V0006', 'ZH'), ('V0007', 'SEV')):
            o = _objekt(nr, typ, umsatzsteuer_pflichtig=True, versteuerung='soll')
            o.refresh_from_db()
            self.assertTrue(o.umsatzsteuer_pflichtig)
            self.assertEqual(o.versteuerung, 'soll')


class ObjektCleanTest(TestCase):

    def test_weg_mit_umsatzsteuer_clean_fehler(self):
        o = Objekt(bezeichnung='x', objektnummer='C0001', objekt_typ='WEG',
                   strasse='s', plz='1', ort='o', verwaltung_seit=date(2020, 1, 1),
                   umsatzsteuer_pflichtig=True)
        with self.assertRaises(ValidationError) as ctx:
            o.clean()
        self.assertIn('umsatzsteuer_pflichtig', ctx.exception.message_dict)

    def test_neues_objekt_zh_mit_steuer_clean_ok(self):
        o = Objekt(bezeichnung='x', objektnummer='C0002', objekt_typ='ZH',
                   strasse='s', plz='1', ort='o', verwaltung_seit=date(2020, 1, 1),
                   umsatzsteuer_pflichtig=True)
        o.clean()

    def test_ust_true_nach_false_gesperrt_bei_steuerpflichtigem_vertrag(self):
        o = _objekt('C0003', 'ZH', umsatzsteuer_pflichtig=True)
        Mietvertrag.objects.create(
            einheit=_einheit(o), mieter=_mieter(), beginn=date(2024, 1, 1),
            kaltmiete=500, umsatzsteuer_option=True,
        )
        o.umsatzsteuer_pflichtig = False
        with self.assertRaises(ValidationError) as ctx:
            o.clean()
        self.assertIn('umsatzsteuer_pflichtig', ctx.exception.message_dict)

    def test_ust_true_nach_false_ok_ohne_steuerpflichtigen_vertrag(self):
        o = _objekt('C0004', 'ZH', umsatzsteuer_pflichtig=True)
        Mietvertrag.objects.create(
            einheit=_einheit(o), mieter=_mieter(), beginn=date(2024, 1, 1),
            kaltmiete=500, umsatzsteuer_option=False,
        )
        o.umsatzsteuer_pflichtig = False
        o.clean()

    def test_typwechsel_auf_weg_gesperrt_bei_mietvertrag(self):
        o = _objekt('C0005', 'SEV')
        Mietvertrag.objects.create(
            einheit=_einheit(o), mieter=_mieter(), beginn=date(2024, 1, 1), kaltmiete=500,
        )
        o.objekt_typ = 'WEG'
        with self.assertRaises(ValidationError) as ctx:
            o.clean()
        self.assertIn('objekt_typ', ctx.exception.message_dict)

    def test_typwechsel_auf_weg_gesperrt_bei_mieterkonto(self):
        from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
        o = _objekt('C0006', 'ZH')
        mv = Mietvertrag.objects.create(
            einheit=_einheit(o), mieter=_mieter(), beginn=date(2024, 1, 1), kaltmiete=500,
        )
        personenkonto_fuer_mietvertrag_anlegen(mv)
        o.objekt_typ = 'WEG'
        with self.assertRaises(ValidationError):
            o.clean()

    def test_typwechsel_auf_weg_ok_ohne_vertraege(self):
        o = _objekt('C0007', 'ZH')
        o.objekt_typ = 'WEG'
        o.clean()
