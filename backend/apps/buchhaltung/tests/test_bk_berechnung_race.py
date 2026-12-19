"""Phase 6b-2: echte Parallelitaet (TransactionTestCase, Threads) - Objektsperre/Abrechnungssperre beim Berechnen und Pruefen.

Zwei parallele ``berechne`` duerfen keine doppelten Mieterabrechnungen/-positionen erzeugen; zwei parallele ``pruefe_abrechnung`` ergeben genau ein 'geprueft'.
"""
import threading
from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone

from apps.buchhaltung.models import BKKostenart, MietBKMieterabrechnung, MietBKMieterposition, MietBKNutzungsabschnitt
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.tests.bk_basis import D, lege_einheit, lege_objekt, lege_vertrag, lege_vs, setze_wert
from apps.objekte.models import Wirtschaftsjahr
from apps.personen.models import MietvertragPersonen


class ParalleleBerechnungTest(TransactionTestCase):
    # Kein serialized_rollback (siehe Kautions-Race-Test): die Kostenart wird selbst angelegt; Kostenquelle 'manuell' braucht keinen Kontenrahmen.

    def setUp(self):
        self.user = get_user_model().objects.create_user('bk-race', password='x')
        self.objekt = lege_objekt('990699', bk_kostenquelle='manuell')
        Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2027, beginn_monat=1, status='offen')
        vs = lege_vs(self.objekt, '001', 'Wohnfläche', 'flaeche')
        self.vertraege = []
        for nr, flaeche in (('1', D('60')), ('2', D('40'))):
            einheit = lege_einheit(self.objekt, nr)
            setze_wert(vs, einheit, flaeche)
            v = lege_vertrag(einheit, name=f'Race {nr}', bk_umlage_modell='abrechnung', bk_alle_betrkv=True, mietverhaeltnis_art='wohnraum',
                             mietverhaeltnis_art_bestaetigt_am=timezone.now())
            MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=date(2027, 1, 1), anzahl=2)
            self.vertraege.append(v)
        art, _ = BKKostenart.objects.get_or_create(code='hauswart', defaults={'bezeichnung': 'Hauswart', 'betrkv_nr': 14})
        self.abr = service.lege_abrechnung_an(self.objekt, date(2027, 1, 1), date(2027, 12, 31), self.user)
        service.lege_kostenposition_manuell_an(self.abr, art, '', 'Hauswart', D('1000.00'), D('190.00'), 'flaeche', 'Hausmeister laut Rechnung', 'manuell', self.user)

    def _parallel(self, funktion, anzahl=2):
        ergebnisse, barriere = [], threading.Barrier(anzahl)

        def lauf():
            try:
                barriere.wait(timeout=10)
                funktion()
                ergebnisse.append('ok')
            except ValidationError as exc:
                ergebnisse.append(f'fehler: {exc.messages[0]}')
            except Exception as exc:                                    # pragma: no cover - Diagnose
                ergebnisse.append(f'unerwartet: {exc!r}')
            finally:
                connection.close()

        threads = [threading.Thread(target=lauf) for _ in range(anzahl)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        return ergebnisse

    def test_zwei_parallele_berechne_erzeugen_keine_doppelten_datensaetze(self):
        ergebnisse = self._parallel(lambda: berechnung.berechne(service.MietBKAbrechnung.objects.get(pk=self.abr.pk), self.user))
        self.assertEqual(ergebnisse, ['ok', 'ok'], ergebnisse)        # nacheinander durch die Sperre: berechnet -> berechnet
        self.assertEqual(MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).count(), 2)
        self.assertEqual(MietBKMieterposition.objects.filter(mieterabrechnung__abrechnung=self.abr).count(), 2)
        self.assertEqual(MietBKNutzungsabschnitt.objects.filter(abrechnung=self.abr).count(), 2)
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.status, 'berechnet')
        self.assertEqual((self.abr.summe_umgelegt, self.abr.summe_vermieteranteil), (D('1190.00'), D('0.00')))
        self.assertEqual(self.abr.vorschau_hash, berechnung.berechne_ergebnis(self.abr).vorschau_hash)

    def test_zwei_parallele_pruefungen_genau_eine_gewinnt(self):
        berechnung.berechne(self.abr, self.user)
        ergebnisse = self._parallel(lambda: berechnung.pruefe_abrechnung(service.MietBKAbrechnung.objects.get(pk=self.abr.pk), self.user))
        self.assertEqual(sorted(e[:2] for e in ergebnisse), ['fe', 'ok'], ergebnisse)
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.status, 'geprueft')

    def test_berechnen_nach_der_pruefung_wird_auch_parallel_verweigert(self):
        berechnung.berechne(self.abr, self.user)
        ergebnisse = self._parallel(
            lambda: berechnung.pruefe_abrechnung(service.MietBKAbrechnung.objects.get(pk=self.abr.pk), self.user), anzahl=1,
        )
        self.assertEqual(ergebnisse, ['ok'])
        ergebnisse = self._parallel(lambda: berechnung.berechne(service.MietBKAbrechnung.objects.get(pk=self.abr.pk), self.user))
        self.assertEqual(sorted(e[:2] for e in ergebnisse), ['fe', 'fe'], ergebnisse)       # geprueft: Berechnen verweigert
        self.assertEqual(MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).count(), 2)
