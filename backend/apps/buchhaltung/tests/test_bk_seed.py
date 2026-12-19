"""Phase 6a: Seed der BK-Kostenarten (Migration 0088) - 17 BetrKV-Positionen + 2 Gewerbe-Zusatzarten, create-only, Reverse."""
import importlib
from datetime import date

from django.apps import apps
from django.test import TestCase

from apps.buchhaltung.models import BKKostenart, BKKostenzuordnung
from apps.buchhaltung.tests.bk_basis import lege_objekt

mig = importlib.import_module('apps.buchhaltung.migrations.0088_bk_stammdaten')

GEWERBE = {'verwaltung', 'instandhaltung_gemeinschaft'}


class SeedBestandTest(TestCase):

    def test_17_betrkv_und_2_gewerbe_arten(self):
        self.assertEqual(BKKostenart.objects.count(), 19)
        self.assertEqual(sorted(BKKostenart.objects.exclude(betrkv_nr=None).values_list('betrkv_nr', flat=True)), list(range(1, 18)))
        self.assertEqual(set(BKKostenart.objects.filter(betrkv_nr=None).values_list('code', flat=True)), GEWERBE)

    def test_gewerbe_zusatzarten_nicht_fuer_wohnraum(self):
        for art in BKKostenart.objects.filter(code__in=GEWERBE):
            self.assertTrue(art.gewerbe_zusatz)
            self.assertFalse(art.wohnraum_zulaessig)
        for art in BKKostenart.objects.exclude(code__in=GEWERBE):
            self.assertTrue(art.wohnraum_zulaessig)
            self.assertFalse(art.gewerbe_zusatz)

    def test_heizkosten_und_alle_aktiv(self):
        self.assertEqual(set(BKKostenart.objects.filter(heizkosten=True).values_list('betrkv_nr', flat=True)), {4, 5, 6})
        self.assertFalse(BKKostenart.objects.filter(aktiv=False).exists())

    def test_grundsteuer_vorhanden_ohne_konto(self):
        art = BKKostenart.objects.get(code='grundsteuer')
        self.assertEqual((art.betrkv_nr, art.bezeichnung), (1, 'Grundsteuer'))

    def test_kabel_hat_hinweis_ra13(self):
        art = BKKostenart.objects.get(code='kabel')
        self.assertEqual(art.betrkv_nr, 15)
        self.assertTrue(art.wohnraum_zulaessig)
        self.assertIn('7/2024', art.hinweis)
        self.assertIn('RA13', art.hinweis)

    def test_sortierung_folgt_der_betrkv_nummer(self):
        folge = [a.betrkv_nr for a in BKKostenart.objects.exclude(betrkv_nr=None)]
        self.assertEqual(folge, sorted(folge))
        self.assertEqual(BKKostenart.objects.last().code, 'instandhaltung_gemeinschaft')


class SeedFunktionTest(TestCase):

    def test_zweiter_lauf_aendert_nichts(self):
        vorher = list(BKKostenart.objects.order_by('code').values_list('pk', 'code'))
        mig.seed_kostenarten(apps, None)
        self.assertEqual(list(BKKostenart.objects.order_by('code').values_list('pk', 'code')), vorher)

    def test_fehlende_art_wird_nachgelegt(self):
        BKKostenart.objects.filter(code='hauswart').delete()
        mig.seed_kostenarten(apps, None)
        self.assertTrue(BKKostenart.objects.filter(code='hauswart').exists())
        self.assertEqual(BKKostenart.objects.count(), 19)

    def test_konflikt_bricht_ab_und_schreibt_nichts(self):
        BKKostenart.objects.filter(code='hauswart').delete()
        BKKostenart.objects.filter(code='aufzug').update(bezeichnung='Fremde Bezeichnung')
        with self.assertRaises(RuntimeError) as ctx:
            mig.seed_kostenarten(apps, None)
        self.assertIn('aufzug', str(ctx.exception))
        self.assertFalse(BKKostenart.objects.filter(code='hauswart').exists())               # vorher geprueft, nichts angelegt
        self.assertEqual(BKKostenart.objects.get(code='aufzug').bezeichnung, 'Fremde Bezeichnung')   # nichts ueberschrieben

    def test_reverse_loescht_nur_eigene_codes(self):
        BKKostenart.objects.create(code='eigene_art', bezeichnung='Eigene Art')
        mig.entferne_kostenarten(apps, None)
        self.assertEqual(list(BKKostenart.objects.values_list('code', flat=True)), ['eigene_art'])

    def test_reverse_laesst_benutzte_art_stehen(self):
        objekt = lege_objekt('990602')
        z = BKKostenzuordnung.objects.create(
            objekt=objekt, kontonummer='50100', kostenart=BKKostenart.objects.get(code='hauswart'), gueltig_ab=date(2027, 1, 1),
        )
        mig.entferne_kostenarten(apps, None)
        self.assertTrue(BKKostenart.objects.filter(code='hauswart').exists())
        self.assertEqual(BKKostenart.objects.count(), 1)
        self.assertTrue(BKKostenzuordnung.objects.filter(pk=z.pk).exists())
