"""Stufe 4f-8a: Datenmigration 0085 (Buchungsarten der Mietkaution) und Command seed_buchungsarten (gleiche Eintraege, idempotent)."""
import importlib
from io import StringIO

from django.apps import apps as django_apps
from django.core.management import CommandError, call_command
from django.test import TestCase

from apps.buchhaltung.management.commands.seed_buchungsarten import BA_KATALOG
from apps.buchhaltung.models import Buchungsart

MIG = importlib.import_module('apps.buchhaltung.migrations.0085_seed_buchungsarten_miet_kaution')
ERWARTET = {
    '048': 'KAUT-EIN', '049': 'KAUT-ZINS', '057': 'KAUT-RZ', '058': 'KAUT-VERR', '059': 'KAUT-EB',
}


class KautionBuchungsartenTest(TestCase):

    def test_migration_hat_die_fuenf_buchungsarten_als_systemarten_angelegt(self):
        for nr, kuerzel in ERWARTET.items():
            ba = Buchungsart.objects.get(nr=nr)
            self.assertEqual((ba.kuerzel, ba.system_buchungsart, ba.aktiv, ba.buchungstyp), (kuerzel, True, True, None), nr)
            self.assertEqual((ba.umlage, ba.beleg_pflicht, ba.erloeskonto_default_nr), ('gesperrt', False, ''), nr)

    def test_migration_idempotent_und_ueberschreibt_nichts(self):
        vorher = Buchungsart.objects.count()
        Buchungsart.objects.filter(nr='048').update(bezeichnung='lokal angepasst', aktiv=False)
        MIG.seed_buchungsarten_kaution(django_apps, None)
        MIG.seed_buchungsarten_kaution(django_apps, None)
        self.assertEqual(Buchungsart.objects.count(), vorher)
        ba = Buchungsart.objects.get(nr='048')
        self.assertEqual((ba.bezeichnung, ba.aktiv), ('lokal angepasst', False))        # gleiches Kuerzel: unveraendert gelassen

    def test_migration_legt_fehlende_an_und_bricht_bei_fremdem_kuerzel_hart_ab(self):
        Buchungsart.objects.filter(nr='057').delete()
        MIG.seed_buchungsarten_kaution(django_apps, None)
        self.assertEqual(Buchungsart.objects.get(nr='057').kuerzel, 'KAUT-RZ')
        # Nummer 049 mit fremdem Kuerzel belegt; 058 fehlt -> Abbruch, 058 wird NICHT angelegt (erst pruefen, dann schreiben)
        Buchungsart.objects.filter(nr='049').update(kuerzel='FREMD')
        Buchungsart.objects.filter(nr='058').delete()
        with self.assertRaisesMessage(RuntimeError, 'Buchungsart-Nummer 049'):
            MIG.seed_buchungsarten_kaution(django_apps, None)
        self.assertEqual(Buchungsart.objects.get(nr='049').kuerzel, 'FREMD')
        self.assertFalse(Buchungsart.objects.filter(nr='058').exists())

    def test_reverse_loescht_nur_exakt_unser_kuerzel_und_nur_unbenutzte(self):
        Buchungsart.objects.filter(nr='049').update(kuerzel='FREMD')
        MIG.entferne_buchungsarten_kaution(django_apps, None)
        self.assertEqual(set(Buchungsart.objects.filter(nr__in=list(ERWARTET)).values_list('nr', flat=True)), {'049'})
        self.assertEqual(Buchungsart.objects.get(nr='049').kuerzel, 'FREMD')

    def test_command_bricht_bei_fremdem_kuerzel_ab_ohne_zu_schreiben(self):
        Buchungsart.objects.filter(nr='058').update(kuerzel='FREMD', bezeichnung='fremd')
        vorher = Buchungsart.objects.count()
        with self.assertRaisesMessage(CommandError, 'Buchungsart-Nummer 058'):
            call_command('seed_buchungsarten', stdout=StringIO())
        self.assertEqual(Buchungsart.objects.count(), vorher)
        self.assertEqual(Buchungsart.objects.get(nr='058').bezeichnung, 'fremd')

    def test_command_ueberschreibt_vorhandene_kautions_ba_mit_gleichem_kuerzel_nicht(self):
        Buchungsart.objects.filter(nr='059').update(bezeichnung='lokal angepasst')
        call_command('seed_buchungsarten', stdout=StringIO())
        self.assertEqual(Buchungsart.objects.get(nr='059').bezeichnung, 'lokal angepasst')

    def test_command_traegt_dieselben_eintraege_und_ist_idempotent(self):
        katalog = {row[0]: row for row in BA_KATALOG}
        for nr, kuerzel in ERWARTET.items():
            self.assertEqual(katalog[nr][1], kuerzel)
            self.assertTrue(katalog[nr][9])                              # system_buchungsart
            self.assertIsNone(katalog[nr][12])                           # buchungstyp
        call_command('seed_buchungsarten', stdout=StringIO())
        nach_erstem_lauf = Buchungsart.objects.count()                  # der Command legt auch die Nicht-Migrations-BAs an
        call_command('seed_buchungsarten', stdout=StringIO())
        self.assertEqual(Buchungsart.objects.count(), nach_erstem_lauf)

    def test_nicht_in_der_dialogbuchhaltung_waehlbar(self):
        for nr in ERWARTET:
            self.assertIsNone(Buchungsart.objects.get(nr=nr).buchungstyp)
