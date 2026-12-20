"""Stufe GA-1 (T21): Migrationen 0092 (Schema) und 0093 (Buchungsart 019 'GH-AUS').

* 0092: Rueckbau-Guard (Auszahlung oder ausgezahlter Betrag verhindert den Rueckbau), Rueckwaerts/Vorwaerts ohne Daten laeuft, Constraints greifen danach.
* 0093: Seed frei / gleiches Kuerzel (idempotent) / fremdes Kuerzel (Abbruch, nichts geschrieben); Reverse nur ohne Buchung.
"""
import importlib
from types import SimpleNamespace
from datetime import date

from django.apps import apps as django_apps
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import override_settings

from apps.buchhaltung.models import Buchung, Buchungsart, MietGuthabenAuszahlung, MietZahlung
from apps.buchhaltung.services import miet_guthaben_auszahlung_service as gas
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_guthaben_auszahlung_hilfen import AuszahlungsBasis
from apps.buchhaltung.tests.test_miet_guthaben_auszahlung_race import RaceBasis

MIG_92 = importlib.import_module('apps.buchhaltung.migrations.0092_miet_guthaben_auszahlung')
MIG_93 = importlib.import_module('apps.buchhaltung.migrations.0093_ba_guthaben_auszahlung')
SCHEMA = SimpleNamespace(connection=connection)           # was die Migration vom schema_editor braucht
VOR_0092 = [('buchhaltung', '0091_bk_buchungsarten')]


def _tabellen():
    return set(connection.introspection.table_names())


def _spalten(tabelle):
    with connection.cursor() as cursor:
        return {c.name for c in connection.introspection.get_table_description(cursor, tabelle)}


def _migriere(ziel):
    executor = MigrationExecutor(connection)
    executor.migrate(ziel)
    return executor


class RueckbauGuard0092Test(AuszahlungsBasis):
    """Die Guard-Funktion direkt (schnell)."""

    def test_ohne_auszahlungen_kein_fehler(self):
        self.zahle('50.00', date(2027, 3, 1), mv=self.frei)
        MIG_92.pruefe_rueckbau_ohne_auszahlungen(django_apps, None)

    def test_auszahlung_verhindert_rueckbau_auch_wenn_storniert(self):
        self.zahle('50.00', date(2027, 3, 1), mv=self.frei)
        a = self.auszahlen(self.frei, '50.00', date(2027, 3, 10), bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        with self.assertRaisesMessage(RuntimeError, 'Rückbau nur ohne Auszahlungen'):
            MIG_92.pruefe_rueckbau_ohne_auszahlungen(django_apps, None)
        gas.storniere_auszahlung(a, self.user, 'Fehlbuchung, falscher Betrag')
        with self.assertRaisesMessage(RuntimeError, 'Rückbau nur ohne Auszahlungen'):
            MIG_92.pruefe_rueckbau_ohne_auszahlungen(django_apps, None)

    def test_ausgezahlter_betrag_ohne_auszahlungszeile_verhindert_rueckbau(self):
        z = self.zahle('50.00', date(2027, 3, 1), mv=self.frei)
        MietZahlung.objects.filter(pk=z.pk).update(betrag_ausgezahlt=D('1.00'))
        with self.assertRaisesMessage(RuntimeError, 'Rückbau nur ohne Auszahlungen'):
            MIG_92.pruefe_rueckbau_ohne_auszahlungen(django_apps, None)


class Seed0093Test(AuszahlungsBasis):

    def setUp(self):
        super().setUp()
        Buchungsart.objects.filter(nr='019').delete()

    def test_nummer_frei_wird_angelegt_mit_allen_merkmalen(self):
        MIG_93.seed_buchungsart_guthaben_auszahlung(django_apps, None)
        ba = Buchungsart.objects.get(nr='019')
        self.assertEqual((ba.kuerzel, ba.system_buchungsart, ba.erloeskonto_default_nr, ba.umlage, ba.beleg_pflicht, ba.aktiv), ('GH-AUS', True, '', 'gesperrt', False, True))

    def test_zweimal_ist_idempotent(self):
        MIG_93.seed_buchungsart_guthaben_auszahlung(django_apps, None)
        pk = Buchungsart.objects.get(nr='019').pk
        MIG_93.seed_buchungsart_guthaben_auszahlung(django_apps, None)
        self.assertEqual(list(Buchungsart.objects.filter(nr='019').values_list('pk', flat=True)), [pk])

    def test_fremdes_kuerzel_bricht_ab_und_aendert_nichts(self):
        Buchungsart.objects.create(nr='019', kuerzel='FREMD', bezeichnung='Fremde Art', einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
                                   umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, aktiv=True)
        with self.assertRaisesMessage(RuntimeError, 'Buchungsart-Nummer 019'):
            MIG_93.seed_buchungsart_guthaben_auszahlung(django_apps, None)
        ba = Buchungsart.objects.get(nr='019')
        self.assertEqual((ba.kuerzel, ba.bezeichnung), ('FREMD', 'Fremde Art'))

    def test_reverse_loescht_nur_unser_kuerzel_und_nur_ohne_buchung(self):
        MIG_93.seed_buchungsart_guthaben_auszahlung(django_apps, None)
        ba = Buchungsart.objects.get(nr='019')
        self.zahle('50.00', date(2027, 3, 1), mv=self.frei)
        self.auszahlen(self.frei, '50.00', date(2027, 3, 10), bank_sachkonto=self.bank_konto, ohne_kontoumsatz_grund='Quittung liegt vor')
        self.assertTrue(Buchung.objects.filter(buchungsart=ba).exists())
        with self.assertRaisesMessage(RuntimeError, 'Rückbau nur ohne Guthaben-Auszahlungen'):
            MIG_93.entferne_buchungsart_guthaben_auszahlung(django_apps, SCHEMA)
        self.assertTrue(Buchungsart.objects.filter(nr='019').exists())

    def test_reverse_ohne_buchung_loescht_und_laesst_fremde_nummer_stehen(self):
        MIG_93.seed_buchungsart_guthaben_auszahlung(django_apps, None)
        MIG_93.entferne_buchungsart_guthaben_auszahlung(django_apps, SCHEMA)
        self.assertFalse(Buchungsart.objects.filter(nr='019').exists())
        Buchungsart.objects.create(nr='019', kuerzel='FREMD', bezeichnung='Fremde Art', einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
                                   umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, aktiv=True)
        MIG_93.entferne_buchungsart_guthaben_auszahlung(django_apps, SCHEMA)
        self.assertTrue(Buchungsart.objects.filter(nr='019', kuerzel='FREMD').exists())


@override_settings(MIET_GUTHABEN_AUSZAHLUNG_AKTIV=True)
class EchterRueckbauTest(RaceBasis):
    """0092/0093 wirklich zurueck und wieder vor (TransactionTestCase, keine --keepdb-Nutzung)."""

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_mit_auszahlung_bricht_der_rueckbau_ab_nichts_geaendert_ohne_auszahlung_laeuft_er(self):
        vor = gas.vorschau_auszahlung(self.pk, D('50.00'), date(2027, 3, 10), bank_sachkonto=self.bank, ohne_kontoumsatz_grund='Quittung liegt vor')
        gas.erfasse_auszahlung(self.pk, D('50.00'), date(2027, 3, 10), self.user, bank_sachkonto=self.bank, ohne_kontoumsatz_grund='Quittung liegt vor',
                               vorschau_hash=vor['vorschau_hash'])
        with self.assertRaisesMessage(RuntimeError, 'kann nicht zurückgenommen werden'):                       # 0093 (BA benutzt) greift vor 0092 (Auszahlung)
            _migriere(VOR_0092)
        self.assertIn('buchhaltung_mietguthabenauszahlung', _tabellen())
        self.assertIn('betrag_ausgezahlt', _spalten('buchhaltung_mietzahlung'))
        self.assertEqual(MietGuthabenAuszahlung.objects.count(), 1)
        self.assertTrue(Buchungsart.objects.filter(nr='019', kuerzel='GH-AUS').exists())

    def test_rueckwaerts_ohne_auszahlung_und_wieder_vorwaerts_constraints_greifen(self):
        _migriere(VOR_0092)
        self.assertNotIn('buchhaltung_mietguthabenauszahlung', _tabellen())
        self.assertNotIn('betrag_ausgezahlt', _spalten('buchhaltung_mietzahlung'))
        self.assertFalse(Buchungsart.objects.filter(nr='019', kuerzel='GH-AUS').exists())          # 0093 hat die unbenutzte BA zurueckgenommen
        _migriere(MigrationExecutor(connection).loader.graph.leaf_nodes())
        angewendet = MigrationExecutor(connection).loader.applied_migrations
        self.assertIn(('buchhaltung', '0092_miet_guthaben_auszahlung'), angewendet)
        self.assertIn(('buchhaltung', '0093_ba_guthaben_auszahlung'), angewendet)
        self.assertIn('betrag_ausgezahlt', _spalten('buchhaltung_mietzahlung'))
        self.assertTrue(Buchungsart.objects.filter(nr='019', kuerzel='GH-AUS').exists())
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietZahlung.objects.filter(pk=self.z.pk).update(betrag_ausgezahlt=D('50.01'))             # ausgezahlt > betrag
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietZahlung.objects.filter(pk=self.z.pk).update(betrag_zugeordnet=D('30.00'), betrag_ausgezahlt=D('30.00'))
        MietZahlung.objects.filter(pk=self.z.pk).update(betrag_zugeordnet=D('20.00'), betrag_ausgezahlt=D('30.00'))      # genau 50: erlaubt

    def test_vorwaerts_zweimal_idempotenter_seed(self):
        MIG_93.seed_buchungsart_guthaben_auszahlung(django_apps, None)
        MIG_93.seed_buchungsart_guthaben_auszahlung(django_apps, None)
        self.assertEqual(Buchungsart.objects.filter(nr='019').count(), 1)
