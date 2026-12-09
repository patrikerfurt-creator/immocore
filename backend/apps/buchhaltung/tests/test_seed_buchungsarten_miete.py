"""Stufe 3a: Datenmigration 0064 (Buchungsarten 010-024, 098) und Command seed_buchungsarten."""
import importlib
from io import StringIO

from django.apps import apps as django_apps
from django.core.management import call_command
from django.test import TestCase

from apps.buchhaltung.models import Buchungsart

MIG = importlib.import_module('apps.buchhaltung.migrations.0064_seed_buchungsarten_miete')

NRN_010_024 = ['010', '011', '012', '013', '014', '015', '016', '020', '021', '022', '023', '024']


def _seed():
    MIG.seed_buchungsarten_miete(django_apps, None)


class SeedMigrationTest(TestCase):
    """Die Test-DB wird per migrate aufgebaut - die Migration ist also bereits gelaufen."""

    def test_migration_legt_010_bis_024_und_098_an(self):
        nrn = set(Buchungsart.objects.values_list('nr', flat=True))
        for nr in NRN_010_024 + ['098']:
            self.assertIn(nr, nrn, f'BA {nr} fehlt nach Migration')

    def test_miete_und_nkvz_haben_erloeskonto_default(self):
        self.assertEqual(Buchungsart.objects.get(nr='015').erloeskonto_default_nr, '41500')
        self.assertEqual(Buchungsart.objects.get(nr='016').erloeskonto_default_nr, '41600')

    def test_storno_ba_098(self):
        ba = Buchungsart.objects.get(nr='098')
        self.assertEqual(ba.kuerzel, 'STO')
        self.assertTrue(ba.aktiv)

    def test_bereits_gesetzter_default_bleibt(self):
        Buchungsart.objects.filter(nr='015').update(erloeskonto_default_nr='41599')
        _seed()
        self.assertEqual(Buchungsart.objects.get(nr='015').erloeskonto_default_nr, '41599')

    def test_leerer_default_wird_gefuellt(self):
        Buchungsart.objects.filter(nr='016').update(erloeskonto_default_nr='')
        _seed()
        self.assertEqual(Buchungsart.objects.get(nr='016').erloeskonto_default_nr, '41600')

    def test_vorhandene_ba_wird_nicht_ueberschrieben(self):
        Buchungsart.objects.filter(nr='015').update(bezeichnung='Eigene Bezeichnung', aktiv=False)
        Buchungsart.objects.filter(nr='012').update(vier_augen_schwelle=1)
        _seed()
        ba = Buchungsart.objects.get(nr='015')
        self.assertEqual(ba.bezeichnung, 'Eigene Bezeichnung')
        self.assertFalse(ba.aktiv)
        self.assertEqual(Buchungsart.objects.get(nr='012').vier_augen_schwelle, 1)

    def test_fehlende_ba_wird_neu_angelegt_idempotent(self):
        Buchungsart.objects.filter(nr='098').delete()
        Buchungsart.objects.filter(nr='015').delete()
        _seed()
        _seed()
        self.assertEqual(Buchungsart.objects.filter(nr='098').count(), 1)
        self.assertEqual(Buchungsart.objects.get(nr='015').erloeskonto_default_nr, '41500')

    def test_andere_ba_bekommen_keinen_erloeskonto_default(self):
        self.assertEqual(Buchungsart.objects.get(nr='020').erloeskonto_default_nr, '')


class SeedCommandTest(TestCase):

    def test_command_ueberschreibt_gesetzten_default_nicht(self):
        Buchungsart.objects.filter(nr='015').update(erloeskonto_default_nr='41599')
        call_command('seed_buchungsarten', stdout=StringIO())
        self.assertEqual(Buchungsart.objects.get(nr='015').erloeskonto_default_nr, '41599')

    def test_command_fuellt_leeren_default_fuer_015_016(self):
        Buchungsart.objects.filter(nr__in=['015', '016']).update(erloeskonto_default_nr='')
        call_command('seed_buchungsarten', stdout=StringIO())
        self.assertEqual(Buchungsart.objects.get(nr='015').erloeskonto_default_nr, '41500')
        self.assertEqual(Buchungsart.objects.get(nr='016').erloeskonto_default_nr, '41600')

    def test_command_laesst_andere_defaults_unangetastet(self):
        Buchungsart.objects.filter(nr='900').update(erloeskonto_default_nr='41999')
        call_command('seed_buchungsarten', stdout=StringIO())
        self.assertEqual(Buchungsart.objects.get(nr='900').erloeskonto_default_nr, '41999')

    def test_command_idempotent(self):
        call_command('seed_buchungsarten', stdout=StringIO())
        anzahl = Buchungsart.objects.count()
        call_command('seed_buchungsarten', stdout=StringIO())
        self.assertEqual(Buchungsart.objects.count(), anzahl)
