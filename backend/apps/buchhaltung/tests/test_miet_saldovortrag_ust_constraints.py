"""Stufe 4f-5a (U4): DB-Constraints (Matrix) und Migration buchhaltung 0083 vor/zurueck.

Constraint ``ck_miet_ss_saldovortrag_ust``: steuerfrei ('' , Option aus, summe_ust 0) ODER Option + Ist + bei_zahlung ODER
Option + Soll + bereits_versteuert; andere Typen ohne Behandlung. ``ck_miet_ss_nebenford_ohne_ust_lauf`` laesst USt nur
beim Saldovortrag zu (ohne Lauf). 4f-4a-Bestandszeilen (Behandlung '') bleiben gueltig.
"""
from datetime import date

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from apps.buchhaltung.models import MietSollstellung, MietSollstellungslauf
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import NfMixin
from apps.buchhaltung.tests.miet_saldovortrag_hilfen import D, STICHTAG, SvUstIstBasis, SvUstSollBasis

OPOS = iter(range(999999000000100, 999999000009999))


def _basis_felder(user, ss, **kw):
    felder = dict(
        objekt=ss.objekt, mietvertrag=ss.mietvertrag, personenkonto=ss.personenkonto, typ='saldovortrag',
        periode=STICHTAG, leistung_von=STICHTAG, leistung_bis=STICHTAG, tage_anteil=0, tage_monat=28,
        faellig_am=STICHTAG, objekt_ust_pflichtig=True, versteuerung_objekt='ist',
        kaltmiete_monat=D('0'), nk_monat=D('0'), erstellt_von=user, storniert_am=None,
        umsatzsteuer_option=True, ust_satz=D('19.00'), buchungsmethode='ist', vortrag_ust_behandlung='bei_zahlung',
        summe_netto=D('100.00'), summe_ust=D('19.00'), summe_brutto=D('119.00'),
    )
    felder.update(kw)
    felder['opos_nr'] = str(next(OPOS))
    return felder


class ConstraintMatrixTest(SvUstIstBasis):

    def setUp(self):
        super().setUp()
        # Vorlage: ein stornierter Vortrag (belegt nichts), dessen FKs die Matrix-Zeilen wiederverwenden.
        from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
        self.vorlage = self.ust_vortrag()
        storniere_miet_sollstellung(self.vorlage, self.user, 'Vorlage')

    def versuche(self, **kw):
        MietSollstellung.objects.create(**_basis_felder(self.user, self.vorlage, **kw))

    def test_gueltige_kombinationen(self):
        faelle = [
            ('ist_bei_zahlung', {}),
            ('soll_bereits_versteuert', {'buchungsmethode': 'soll', 'vortrag_ust_behandlung': 'bereits_versteuert'}),
            ('steuerfrei', {'umsatzsteuer_option': False, 'ust_satz': D('0'), 'buchungsmethode': 'ist', 'vortrag_ust_behandlung': '',
                            'summe_netto': D('119.00'), 'summe_ust': D('0.00'), 'objekt_ust_pflichtig': False}),
            ('steuerfrei_soll', {'umsatzsteuer_option': False, 'ust_satz': D('0'), 'buchungsmethode': 'soll', 'vortrag_ust_behandlung': '',
                                 'summe_netto': D('119.00'), 'summe_ust': D('0.00')}),
            ('miete_ohne_behandlung', {'typ': 'miete', 'vortrag_ust_behandlung': ''}),
        ]
        for name, kw in faelle:
            with self.subTest(name), transaction.atomic():
                self.versuche(**kw)
                transaction.set_rollback(True)

    def test_ungueltige_kombinationen(self):
        faelle = [
            ('option_ist_ohne_behandlung', {'vortrag_ust_behandlung': ''}),
            ('option_ist_mit_bereits_versteuert', {'vortrag_ust_behandlung': 'bereits_versteuert'}),
            ('option_soll_mit_bei_zahlung', {'buchungsmethode': 'soll', 'vortrag_ust_behandlung': 'bei_zahlung'}),
            ('option_soll_ohne_behandlung', {'buchungsmethode': 'soll', 'vortrag_ust_behandlung': ''}),
            ('ohne_option_mit_bei_zahlung', {'umsatzsteuer_option': False, 'ust_satz': D('0'), 'summe_netto': D('119.00'), 'summe_ust': D('0.00')}),
            ('ohne_option_mit_ust', {'umsatzsteuer_option': False, 'vortrag_ust_behandlung': ''}),
            ('unbekannte_behandlung', {'vortrag_ust_behandlung': 'egal'}),
            ('miete_mit_behandlung', {'typ': 'miete'}),
        ]
        for name, kw in faelle:
            with self.subTest(name), self.assertRaises(IntegrityError), transaction.atomic():
                self.versuche(**kw)

    def test_neue_zeile_zweiter_aktiver_vortrag_weiter_verboten(self):
        self.versuche()                       # erster aktiver (Vorlage ist storniert)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.versuche()

    def test_nachtraegliche_aenderung_zu_ungueltiger_kombination_scheitert(self):
        ss = self.ust_vortrag()
        for aenderung in ({'vortrag_ust_behandlung': ''}, {'vortrag_ust_behandlung': 'bereits_versteuert'}, {'umsatzsteuer_option': False}):
            with self.subTest(aenderung), self.assertRaises(IntegrityError), transaction.atomic():
                MietSollstellung.objects.filter(pk=ss.pk).update(**aenderung)

    def test_summe_ust_gilt_nur_fuer_saldovortrag_nebenforderung_ohne_ust(self):
        """Lockerung nur fuer typ 'saldovortrag': eine Miete mit lauf=None und USt war schon vorher erlaubt (typ='miete')."""
        from apps.buchhaltung.models import MietSollstellung as M
        constraint = next(c for c in M._meta.constraints if c.name == 'ck_miet_ss_nebenford_ohne_ust_lauf')
        self.assertIn('saldovortrag', str(constraint.condition))


class NebenforderungUstConstraintTest(NfMixin, SvUstIstBasis):
    """``ck_miet_ss_nebenford_ohne_ust_lauf``: nur der Saldovortrag darf USt tragen; Nebenforderungen nie."""

    def setUp(self):
        super().setUp()
        self.vorlage = self.ust_vortrag()
        self.nf_zaehler = 0

    def mit_ust(self, **kw):
        felder = _basis_felder(self.user, self.vorlage, vortrag_ust_behandlung='', **kw)
        with self.assertRaises(IntegrityError) as ctx, transaction.atomic():
            MietSollstellung.objects.create(**felder)
        self.assertIn('ck_miet_ss_nebenford_ohne_ust_lauf', str(ctx.exception))

    def test_mahngebuehr_und_verzugszinsen_mit_ust_abgewiesen(self):
        self.mit_ust(typ='mahngebuehr', mahnung=self.neue_mahnung(self.fmv))
        self.mit_ust(typ='verzugszinsen', mahnung=self.neue_mahnung(self.fmv))

    def test_ruecklastschriftgebuehr_mit_ust_abgewiesen(self):
        z = self.zahle('10.00', date(2027, 3, 5))
        self.mit_ust(typ='ruecklastschriftgebuehr', bezug_zahlung=z)

    def test_nebenforderung_ohne_ust_weiter_gueltig(self):
        g = self.gebuehr('2.50', mv=self.fmv)
        self.assertEqual((g.typ, g.summe_ust), ('mahngebuehr', D('0')))


class ConstraintMatrixLaufTest(SvUstIstBasis):

    def test_saldovortrag_mit_lauf_abgewiesen(self):
        vorlage = self.ust_vortrag()
        from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
        storniere_miet_sollstellung(vorlage, self.user, 'Vorlage')
        lauf = MietSollstellungslauf.objects.create(objekt=self.objekt, periode=STICHTAG, erstellt_von=self.user)
        for kw in ({}, {'umsatzsteuer_option': False, 'ust_satz': D('0'), 'vortrag_ust_behandlung': '',
                       'summe_netto': D('119.00'), 'summe_ust': D('0.00')}):
            with self.subTest(kw), self.assertRaises(IntegrityError), transaction.atomic():
                MietSollstellung.objects.create(**_basis_felder(self.user, vorlage, lauf=lauf, **kw))


class ConstraintSollTest(SvUstSollBasis):
    def test_soll_anlage_schreibt_gueltige_zeile(self):
        ss = self.ust_vortrag()
        self.assertEqual((ss.buchungsmethode, ss.vortrag_ust_behandlung, ss.summe_ust), ('soll', 'bereits_versteuert', D('456.00')))


class MigrationTest(TransactionTestCase):
    """Migration 0083 vor/zurueck (MigrationExecutor), danach immer zurueck auf den aktuellen Stand."""

    vor = [('buchhaltung', '0082_seed_buchungsart_vorsteuerberichtigung')]
    nach = [('buchhaltung', '0083_miet_saldovortrag_ust')]

    def _migriere(self, ziel):
        executor = MigrationExecutor(connection)
        executor.migrate(ziel)
        return MigrationExecutor(connection).loader.project_state(ziel).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def spalten(self):
        with connection.cursor() as cur:
            return {c.name for c in connection.introspection.get_table_description(cur, 'buchhaltung_mietsollstellung')}

    def constraints(self):
        with connection.cursor() as cur:
            return set(connection.introspection.get_constraints(cur, 'buchhaltung_mietsollstellung'))

    def angewandt(self):
        return ('buchhaltung', '0083_miet_saldovortrag_ust') in MigrationExecutor(connection).loader.applied_migrations

    def stammdaten(self):
        """Objekt, steuerpflichtiger Vertrag mit Mieterkonto und Benutzer (nicht von 0083 betroffene Tabellen)."""
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
        from apps.objekte.models import Einheit
        from apps.personen.models import Mietvertrag, Person
        user = get_user_model().objects.create_user('mig-test', password='x')
        objekt = lege_objekt('990499')
        einheit = Einheit.objects.create(objekt=objekt, einheit_nr='1', einheit_typ='Gewerbe', lage='EG')
        mieter = Person.objects.create(person_typ='200', nachname='Mig')
        mv = Mietvertrag.objects.create(
            einheit=einheit, mieter=mieter, beginn=date(2027, 1, 1), kaltmiete=D('1000'),
            nebenkosten_vorauszahlung=D('200'), umsatzsteuer_option=True, ust_satz=D('19.00'),
        )
        personenkonto_fuer_mietvertrag_anlegen(mv)
        return user, objekt, mv

    def test_vor_und_zurueck(self):
        self._migriere(self.vor)
        self.assertNotIn('vortrag_ust_behandlung', self.spalten())
        self.assertNotIn('vortrag_ust_bestaetigt_am', self.spalten())
        c = self.constraints()
        self.assertIn('ck_miet_ss_saldovortrag_steuerfrei', c)
        self.assertNotIn('ck_miet_ss_saldovortrag_ust', c)
        self._migriere(self.nach)
        self.assertIn('vortrag_ust_behandlung', self.spalten())
        self.assertIn('vortrag_ust_bestaetigt_am', self.spalten())
        c = self.constraints()
        self.assertNotIn('ck_miet_ss_saldovortrag_steuerfrei', c)
        self.assertIn('ck_miet_ss_saldovortrag_ust', c)
        self.assertIn('ck_miet_ss_nebenford_ohne_ust_lauf', c)
        # zweiter Durchlauf (vor/zurueck/vor)
        self._migriere(self.vor)
        self._migriere(self.nach)
        self.assertIn('vortrag_ust_behandlung', self.spalten())

    def test_vorwaerts_mit_vorhandener_4f4_bestandszeile(self):
        user, objekt, mv = self.stammdaten()
        alt = self._migriere(self.vor)
        Alt = alt.get_model('buchhaltung', 'MietSollstellung')
        zeile = Alt.objects.create(
            objekt_id=objekt.pk, mietvertrag_id=mv.pk, personenkonto_id=mv.personenkonto.pk, typ='saldovortrag',
            periode=STICHTAG, leistung_von=STICHTAG, leistung_bis=STICHTAG, tage_anteil=0, tage_monat=28,
            faellig_am=STICHTAG, opos_nr='990499000000001', umsatzsteuer_option=False, ust_satz=D('0'),
            objekt_ust_pflichtig=False, versteuerung_objekt='ist', buchungsmethode='ist',
            kaltmiete_monat=D('0'), nk_monat=D('0'), summe_netto=D('400'), summe_ust=D('0'), summe_brutto=D('400'),
            erstellt_von_id=user.pk,
        )
        self._migriere(self.nach)
        row = MietSollstellung.objects.get(pk=zeile.pk)
        self.assertEqual((row.vortrag_ust_behandlung, row.vortrag_ust_bestaetigt_am, row.umsatzsteuer_option, row.summe_ust),
                         ('', None, False, D('0.00')))
        self.assertTrue(self.angewandt())

    def test_rueckwaerts_mit_steuerpflichtigem_vortrag_scheitert_ohne_teilzustand(self):
        user, objekt, mv = self.stammdaten()
        felder = dict(
            objekt=objekt, mietvertrag=mv, personenkonto=mv.personenkonto, typ='saldovortrag', periode=STICHTAG,
            leistung_von=STICHTAG, leistung_bis=STICHTAG, tage_anteil=0, tage_monat=28, faellig_am=STICHTAG,
            opos_nr='990499000000002', umsatzsteuer_option=True, ust_satz=D('19.00'), objekt_ust_pflichtig=True,
            versteuerung_objekt='ist', buchungsmethode='ist', vortrag_ust_behandlung='bei_zahlung',
            vortrag_ust_bestaetigt_am=timezone.now(), kaltmiete_monat=D('0'), nk_monat=D('0'),
            summe_netto=D('100.00'), summe_ust=D('19.00'), summe_brutto=D('119.00'), erstellt_von=user,
        )
        MietSollstellung.objects.create(**felder)
        with self.assertRaises(IntegrityError):
            self._migriere(self.vor)
        # unveraendert auf Stand 0083: Spalten, Constraints, Migrationsstand, Datenzeile
        self.assertTrue(self.angewandt())
        self.assertIn('vortrag_ust_behandlung', self.spalten())
        self.assertIn('vortrag_ust_bestaetigt_am', self.spalten())
        c = self.constraints()
        self.assertIn('ck_miet_ss_saldovortrag_ust', c)
        self.assertNotIn('ck_miet_ss_saldovortrag_steuerfrei', c)
        self.assertEqual(MietSollstellung.objects.get(opos_nr='990499000000002').vortrag_ust_behandlung, 'bei_zahlung')
