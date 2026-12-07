"""Stufe 1 Mietbuchhaltung (A2): Mietvertrag-Felder, Constraints, Nummernvergabe, clean()."""
from datetime import date
from decimal import Decimal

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


def _einheit(objekt, nr='1', typ='Gewerbe', **kw):
    return Einheit.objects.create(objekt=objekt, einheit_nr=nr, einheit_typ=typ, lage='EG', **kw)


def _mieter(name='Mieter'):
    return Person.objects.create(person_typ='200', nachname=name)


def _mv(einheit, **kw):
    kw.setdefault('mieter', _mieter())
    kw.setdefault('beginn', date(2024, 1, 1))
    kw.setdefault('kaltmiete', Decimal('500'))
    return Mietvertrag.objects.create(einheit=einheit, **kw)


class MietvertragDefaultsTest(TestCase):

    def test_defaults(self):
        mv = _mv(_einheit(_objekt('M0001')))
        mv.refresh_from_db()
        self.assertFalse(mv.umsatzsteuer_option)
        self.assertEqual(mv.ust_satz, Decimal('19.00'))
        self.assertEqual(mv.kaution, Decimal('0'))
        self.assertEqual(mv.status, 'aktiv')


class MietvertragCleanTest(TestCase):

    def test_gate_f2_option_in_objekt_ohne_steuer_abgelehnt(self):
        o = _objekt('M0010', umsatzsteuer_pflichtig=False)
        mv = Mietvertrag(einheit=_einheit(o), mieter=_mieter(), beginn=date(2024, 1, 1),
                         kaltmiete=1, umsatzsteuer_option=True)
        with self.assertRaises(ValidationError) as ctx:
            mv.clean()
        self.assertIn('umsatzsteuer_option', ctx.exception.message_dict)

    def test_gate_f2_option_in_objekt_mit_steuer_ok(self):
        o = _objekt('M0011', umsatzsteuer_pflichtig=True)
        mv = Mietvertrag(einheit=_einheit(o), mieter=_mieter(), beginn=date(2024, 1, 1),
                         kaltmiete=1, umsatzsteuer_option=True)
        mv.clean()

    def test_ohne_option_in_objekt_ohne_steuer_ok(self):
        mv = Mietvertrag(einheit=_einheit(_objekt('M0012')), mieter=_mieter(),
                         beginn=date(2024, 1, 1), kaltmiete=1)
        mv.clean()

    def test_ende_vor_beginn_clean_fehler(self):
        mv = Mietvertrag(einheit=_einheit(_objekt('M0013')), mieter=_mieter(),
                         beginn=date(2024, 5, 1), ende=date(2024, 4, 30), kaltmiete=1)
        with self.assertRaises(ValidationError) as ctx:
            mv.clean()
        self.assertIn('ende', ctx.exception.message_dict)

    def test_save_fuehrt_kein_clean_aus(self):
        # Gate liegt nur in clean(): save() blockiert nicht.
        o = _objekt('M0014', umsatzsteuer_pflichtig=False)
        _mv(_einheit(o), umsatzsteuer_option=True)


class MietvertragConstraintTest(TestCase):

    def test_ust_satz_ausserhalb_bereich(self):
        e = _einheit(_objekt('M0020'))
        for satz in (Decimal('-0.01'), Decimal('100.01')):
            with self.assertRaises(IntegrityError), transaction.atomic():
                _mv(e, ust_satz=satz)

    def test_ust_satz_grenzen_ok(self):
        o = _objekt('M0021')
        _mv(_einheit(o, '1'), ust_satz=Decimal('0'))
        _mv(_einheit(o, '2'), ust_satz=Decimal('100'))

    def test_ende_vor_beginn_db(self):
        e = _einheit(_objekt('M0022'))
        with self.assertRaises(IntegrityError), transaction.atomic():
            _mv(e, beginn=date(2024, 5, 1), ende=date(2024, 4, 30), status='beendet')

    def test_ende_gleich_beginn_ok(self):
        _mv(_einheit(_objekt('M0023')), beginn=date(2024, 5, 1), ende=date(2024, 5, 1))

    def test_status_nicht_aktiv_ohne_ende(self):
        e = _einheit(_objekt('M0024'))
        for status in ('gekuendigt', 'beendet'):
            with self.assertRaises(IntegrityError), transaction.atomic():
                _mv(e, status=status)

    def test_status_nicht_aktiv_mit_ende_ok(self):
        _mv(_einheit(_objekt('M0025')), status='gekuendigt', ende=date(2030, 1, 1))

    def test_zwei_aktive_vertraege_je_einheit(self):
        e = _einheit(_objekt('M0026'))
        _mv(e)
        with self.assertRaises(IntegrityError), transaction.atomic():
            _mv(e)

    def test_beendeter_plus_aktiver_vertrag_ok(self):
        e = _einheit(_objekt('M0027'))
        _mv(e, beginn=date(2020, 1, 1), ende=date(2023, 12, 31), status='beendet')
        _mv(e, beginn=date(2024, 1, 1))

    def test_aktive_vertraege_verschiedener_einheiten_ok(self):
        o = _objekt('M0028')
        _mv(_einheit(o, '1'))
        _mv(_einheit(o, '2'))


class MietvertragNummerTest(TestCase):

    def test_format_und_fortlaufen_je_objekt(self):
        o1 = _objekt('N0001')
        o2 = _objekt('N0002', 'SEV')
        a = _mv(_einheit(o1, '1'))
        b = _mv(_einheit(o1, '2'))
        c = _mv(_einheit(o2, '1'))
        self.assertEqual(a.vertragsnummer, 'MV-N0001-0001')
        self.assertEqual(b.vertragsnummer, 'MV-N0001-0002')
        self.assertEqual(c.vertragsnummer, 'MV-N0002-0001')

    def test_nummer_bleibt_beim_erneuten_speichern(self):
        mv = _mv(_einheit(_objekt('N0003')))
        nr = mv.vertragsnummer
        mv.kaltmiete = Decimal('600')
        mv.save()
        mv.refresh_from_db()
        self.assertEqual(mv.vertragsnummer, nr)

    def test_vorgegebene_nummer_wird_nicht_ueberschrieben(self):
        mv = _mv(_einheit(_objekt('N0004')), vertragsnummer='MV-SONDER-1')
        self.assertEqual(mv.vertragsnummer, 'MV-SONDER-1')

    def test_keine_wiederverwendung_nach_loeschen_eines_mittleren_vertrags(self):
        o = _objekt('N0005')
        a = _mv(_einheit(o, '1'))
        b = _mv(_einheit(o, '2'))
        c = _mv(_einheit(o, '3'))
        self.assertEqual(
            [a.vertragsnummer[-4:], b.vertragsnummer[-4:], c.vertragsnummer[-4:]],
            ['0001', '0002', '0003'],
        )
        b.delete()
        d = _mv(_einheit(o, '4'))
        self.assertEqual(d.vertragsnummer, 'MV-N0005-0004')
        a.refresh_from_db()
        c.refresh_from_db()
        self.assertEqual(a.vertragsnummer, 'MV-N0005-0001')
        self.assertEqual(c.vertragsnummer, 'MV-N0005-0003')

    def test_mehrere_vertraege_je_einheit_nacheinander(self):
        e = _einheit(_objekt('N0006'))
        a = _mv(e, beginn=date(2020, 1, 1), ende=date(2021, 12, 31), status='beendet')
        b = _mv(e, beginn=date(2022, 1, 1))
        self.assertEqual((a.vertragsnummer[-4:], b.vertragsnummer[-4:]), ('0001', '0002'))


class MietvertragKonsistenzWarnungenTest(TestCase):

    def test_keine_warnung_ohne_option(self):
        e = _einheit(_objekt('W0001'), typ='Wohnung', umsatzsteuer_abrechnungsart='brutto')
        self.assertEqual(_mv(e).konsistenz_warnungen(), [])

    def test_warnung_bei_option_und_brutto(self):
        o = _objekt('W0002', umsatzsteuer_pflichtig=True)
        e = _einheit(o, typ='Gewerbe', umsatzsteuer_abrechnungsart='brutto')
        self.assertEqual(len(_mv(e, umsatzsteuer_option=True).konsistenz_warnungen()), 1)

    def test_warnung_bei_option_und_wohnung(self):
        o = _objekt('W0003', umsatzsteuer_pflichtig=True)
        e = _einheit(o, typ='Wohnung', umsatzsteuer_abrechnungsart='netto')
        self.assertEqual(len(_mv(e, umsatzsteuer_option=True).konsistenz_warnungen()), 1)

    def test_zwei_warnungen_bei_wohnung_brutto(self):
        o = _objekt('W0004', umsatzsteuer_pflichtig=True)
        e = _einheit(o, typ='Wohnung', umsatzsteuer_abrechnungsart='brutto')
        self.assertEqual(len(_mv(e, umsatzsteuer_option=True).konsistenz_warnungen()), 2)

    def test_keine_warnung_bei_gewerbe_netto(self):
        o = _objekt('W0005', umsatzsteuer_pflichtig=True)
        e = _einheit(o, typ='Gewerbe', umsatzsteuer_abrechnungsart='netto')
        self.assertEqual(_mv(e, umsatzsteuer_option=True).konsistenz_warnungen(), [])
