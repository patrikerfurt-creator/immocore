"""Phase 6c-1: Datenmigration 0091 (Buchungsarten 017 'BK-NZ' / 018 'BK-GS'), Command seed_buchungsarten, Klartext der Buchungstexte.

Vorab-Pruefung (Auftrag): die Nummern 017/018 waren im Code, in den Fixtures und in allen RunPython-Seeds unbenutzt (Treffer nur in Tests mit anderer Bedeutung: keine).
"""
import importlib
from datetime import date
from decimal import Decimal
from io import StringIO

from django.apps import apps as django_apps
from django.core.management import CommandError, call_command
from django.test import TestCase

from apps.buchhaltung.management.commands.seed_buchungsarten import BA_KATALOG, BK_BA, ERLOESKONTO_DEFAULTS
from apps.buchhaltung.models import Buchung, Buchungsart
from apps.buchhaltung.services.miet_sollstellung_service import ba_text

MIG = importlib.import_module('apps.buchhaltung.migrations.0091_bk_buchungsarten')
D = Decimal
ERWARTET = {'017': 'BK-NZ', '018': 'BK-GS'}


class BKBuchungsartenSeedTest(TestCase):

    def test_migration_hat_017_und_018_als_systemarten_angelegt(self):
        for nr, kuerzel in ERWARTET.items():
            ba = Buchungsart.objects.get(nr=nr)
            self.assertEqual((ba.kuerzel, ba.system_buchungsart, ba.aktiv, ba.buchungstyp, ba.richtung), (kuerzel, True, True, None, None), nr)
            self.assertEqual((ba.einzelabrechnung, ba.gesamtabrechnung, ba.ruecklagen_relevant, ba.umlage), ('nein', False, False, 'gesperrt'), nr)
            self.assertEqual((ba.beleg_pflicht, ba.beschluss_pflicht, ba.sperre_nach_jahresabschluss), (False, False, True), nr)
            self.assertEqual(ba.erloeskonto_default_nr, '41610', nr)
        self.assertEqual(Buchungsart.objects.get(nr='017').bezeichnung, 'Nachzahlung BK-Abrechnung Mieter (ZH/SEV)')
        self.assertEqual(Buchungsart.objects.get(nr='018').bezeichnung, 'Erstattung BK-Abrechnung Mieter (ZH/SEV)')

    def test_migration_idempotent_und_ueberschreibt_nichts(self):
        vorher = Buchungsart.objects.count()
        Buchungsart.objects.filter(nr='017').update(bezeichnung='lokal angepasst', aktiv=False)
        MIG.seed_buchungsarten_bk(django_apps, None)
        MIG.seed_buchungsarten_bk(django_apps, None)
        self.assertEqual(Buchungsart.objects.count(), vorher)
        ba = Buchungsart.objects.get(nr='017')
        self.assertEqual((ba.bezeichnung, ba.aktiv), ('lokal angepasst', False))          # gleiches Kuerzel: unveraendert gelassen

    def test_fehlende_wird_nachgelegt(self):
        Buchungsart.objects.filter(nr='018').delete()
        MIG.seed_buchungsarten_bk(django_apps, None)
        ba = Buchungsart.objects.get(nr='018')
        self.assertEqual((ba.kuerzel, ba.erloeskonto_default_nr, ba.system_buchungsart), ('BK-GS', '41610', True))

    def test_kollision_mit_fremdem_kuerzel_bricht_ab_und_schreibt_nichts(self):
        Buchungsart.objects.filter(nr='017').update(kuerzel='FREMD', bezeichnung='fremd')
        Buchungsart.objects.filter(nr='018').delete()                                       # waere anzulegen: wird erst NACH der Pruefung geschrieben
        vorher = Buchungsart.objects.count()
        with self.assertRaisesMessage(RuntimeError, 'Buchungsart-Nummer 017'):
            MIG.seed_buchungsarten_bk(django_apps, None)
        self.assertEqual(Buchungsart.objects.count(), vorher)
        self.assertFalse(Buchungsart.objects.filter(nr='018').exists())
        self.assertEqual(Buchungsart.objects.get(nr='017').bezeichnung, 'fremd')

    def test_kollision_bei_018_schreibt_017_nicht(self):
        Buchungsart.objects.filter(nr='017').delete()
        Buchungsart.objects.filter(nr='018').update(kuerzel='FREMD')
        with self.assertRaisesMessage(RuntimeError, 'Buchungsart-Nummer 018'):
            MIG.seed_buchungsarten_bk(django_apps, None)
        self.assertFalse(Buchungsart.objects.filter(nr='017').exists())

    def test_reverse_loescht_nur_exakt_unser_kuerzel(self):
        Buchungsart.objects.filter(nr='018').update(kuerzel='FREMD')
        MIG.entferne_buchungsarten_bk(django_apps, None)
        self.assertEqual(set(Buchungsart.objects.filter(nr__in=list(ERWARTET)).values_list('nr', flat=True)), {'018'})

    def test_reverse_bricht_ab_wenn_buchung_die_ba_benutzt(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        objekt = lege_objekt('990811')
        Buchung.objects.create(objekt=objekt, buchungsart=Buchungsart.objects.get(nr='017'), betrag=D('1.00'), buchungsdatum=date(2027, 1, 1), status='entwurf')
        with self.assertRaisesMessage(RuntimeError, 'Migration 0091 kann nicht zurückgenommen werden'):
            MIG.entferne_buchungsarten_bk(django_apps, None)
        self.assertTrue(Buchungsart.objects.filter(nr='017').exists())


class BKCommandUndKatalogTest(TestCase):

    def test_katalog_traegt_017_018_und_erloeskonto(self):
        katalog = {row[0]: row for row in BA_KATALOG}
        for nr, kuerzel in ERWARTET.items():
            self.assertEqual(katalog[nr][1], kuerzel)
            self.assertTrue(katalog[nr][9])                              # system_buchungsart
            self.assertIsNone(katalog[nr][12])                           # buchungstyp
            self.assertEqual(ERLOESKONTO_DEFAULTS[nr], '41610')
        self.assertEqual(BK_BA, ERWARTET)

    def test_command_bricht_bei_fremdem_kuerzel_ab_ohne_zu_schreiben(self):
        Buchungsart.objects.filter(nr='018').update(kuerzel='FREMD', bezeichnung='fremd')
        vorher = Buchungsart.objects.count()
        with self.assertRaisesMessage(CommandError, 'Buchungsart-Nummer 018'):
            call_command('seed_buchungsarten', stdout=StringIO())
        self.assertEqual(Buchungsart.objects.count(), vorher)
        self.assertEqual(Buchungsart.objects.get(nr='018').bezeichnung, 'fremd')

    def test_command_ueberschreibt_vorhandene_bk_ba_mit_gleichem_kuerzel_nicht_und_ist_idempotent(self):
        Buchungsart.objects.filter(nr='017').update(bezeichnung='lokal angepasst')
        call_command('seed_buchungsarten', stdout=StringIO())
        self.assertEqual(Buchungsart.objects.get(nr='017').bezeichnung, 'lokal angepasst')
        anzahl = Buchungsart.objects.count()
        call_command('seed_buchungsarten', stdout=StringIO())
        self.assertEqual(Buchungsart.objects.count(), anzahl)

    def test_command_legt_fehlende_bk_ba_mit_erloeskonto_an(self):
        Buchungsart.objects.filter(nr__in=list(ERWARTET)).delete()
        call_command('seed_buchungsarten', stdout=StringIO())
        self.assertEqual(
            list(Buchungsart.objects.filter(nr__in=list(ERWARTET)).order_by('nr').values_list('nr', 'kuerzel', 'erloeskonto_default_nr', 'system_buchungsart')),
            [('017', 'BK-NZ', '41610', True), ('018', 'BK-GS', '41610', True)],
        )

    def test_buchungstext_klartext(self):
        self.assertEqual((ba_text('017'), ba_text('018')), ('BK-Nachzahlung', 'BK-Erstattung'))
        self.assertEqual(ba_text('019'), 'Guthaben-Auszahlung')          # seit GA-1 belegt (BA 019 'GH-AUS')
        self.assertEqual(ba_text('999'), 'BA 999')                    # unbekannte Nr.: Rueckfall statt KeyError
