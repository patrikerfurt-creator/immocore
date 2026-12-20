"""Stufe GA-3 (T20): Auszahlung einer BK-Gutschrift gegen den Storno der BK-Abrechnung (echte Parallelitaet, TransactionTestCase, Threads).

Sperrreihenfolge beider Pfade beginnt am Objekt (no_key): Storno der Abrechnung Objekt -> Abrechnung -> Vorversionen -> Personenkonten -> Gutschriften; Auszahlung
Objekt -> Personenkonto -> [Kontoumsatz] -> Quellzahlungen. Es darf nie eine Gutschrift storniert werden, aus der ausgezahlt wurde (Code ``storno_ausgezahlt``), und nie
aus einer stornierten Gutschrift ausgezahlt werden. Basis wie ``test_bk_verbuchen_race`` (V2 bekommt eine Altsystem-Vorauszahlung ueber die Kosten + 200: Gutschrift 200).
Kein ``serialized_rollback``, kein ``--keepdb`` fuer diese Klassen.
"""
from django.test import override_settings

from apps.buchhaltung.models import Buchungsart, MietBKAbrechnung, MietBKMieterabrechnung, MietGuthabenAuszahlung, MietZahlung
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services import bk_vorauszahlung_service as vorauszahlung
from apps.buchhaltung.services import miet_guthaben_auszahlung_service as gas
from apps.buchhaltung.tests.bk_basis import D
from apps.buchhaltung.tests.miet_guthaben_auszahlung_hilfen import freigabe_ga
from apps.buchhaltung.tests.test_bk_verbuchen_race import D1, VerbuchenRaceBasis
from apps.personen.models import Mietvertrag


@override_settings(MIET_GUTHABEN_AUSZAHLUNG_AKTIV=True)
class AuszahlungGegenBKStornoTest(VerbuchenRaceBasis):

    def setUp(self):
        super().setUp()
        self.addCleanup(freigabe_ga().stop)
        Buchungsart.objects.update_or_create(nr='019', defaults=dict(
            kuerzel='GH-AUS', bezeichnung='GH-AUS', einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
            umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, system_buchungsart=True, aktiv=True,
        ))
        berechnung.setze_zurueck(MietBKAbrechnung.objects.get(pk=self.abr.pk), self.user)             # geprueft -> entwurf: Altsystem-VZ von V2 nachtragen
        berechnung.berechne(MietBKAbrechnung.objects.get(pk=self.abr.pk), self.user)
        kosten_v2 = MietBKMieterabrechnung.objects.get(abrechnung=self.abr, mietvertrag=self.v2).kosten_brutto
        vorauszahlung.setze_altsystem_vorauszahlung(
            self.v2, kosten_v2 + D('200.00'), D('0.00'), 'Vorauszahlungen aus dem Altsystem laut Mieterkonto', self.user,
            abrechnung=MietBKAbrechnung.objects.get(pk=self.abr.pk),
        )
        berechnung.berechne(MietBKAbrechnung.objects.get(pk=self.abr.pk), self.user)
        berechnung.pruefe_abrechnung(MietBKAbrechnung.objects.get(pk=self.abr.pk), self.user)
        self.abr.refresh_from_db()
        self.hash = self.abr.vorschau_hash
        self.verbuche()
        self.v2 = Mietvertrag.objects.get(pk=self.v2.pk)
        self.gs = MietZahlung.objects.get(mietvertrag=self.v2, quelle='bk_erstattung')
        self.pk2 = self.v2.personenkonto

    def storniere(self):
        return verbuchung.storniere_abrechnung(self.abr.pk, self.user, 'Falsche Kosten erfasst')

    def auszahlung(self, betrag):
        args = dict(bank_sachkonto=self.bank, ohne_kontoumsatz_grund='Ueberweisung laut Kontoauszug quittiert')

        def lauf():
            vor = gas.vorschau_auszahlung(self.pk2, D(betrag), D1, **args)
            gas.erfasse_auszahlung(self.pk2, D(betrag), D1, self.user, vorschau_hash=vor['vorschau_hash'], **args)
        return lauf

    def test_gutschrift_200_ist_auszahlbar(self):
        self.assertEqual((self.gs.betrag, self.gs.guthaben), (D('200.00'), D('200.00')))

    def test_nacheinander_auszahlung_sperrt_den_abrechnungsstorno(self):
        self.auszahlung('50.00')()
        with self.assertRaises(verbuchung.BKStornoBlockiert) as ctx:
            self.storniere()
        self.assertIn('storno_ausgezahlt', [h['code'] for h in ctx.exception.hindernisse])
        self.assertEqual(MietBKAbrechnung.objects.get(pk=self.abr.pk).status, 'verbucht')

    def test_parallel_nie_beides_und_kein_deadlock(self):
        ergebnisse = self.parallel(self.auszahlung('50.00'), self.storniere)
        abr = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        gs = MietZahlung.objects.get(pk=self.gs.pk)
        aktiv = MietGuthabenAuszahlung.objects.filter(status='aktiv')
        if ergebnisse[0] == 'ok':                                       # Auszahlung zuerst: der Storno der Abrechnung ist abgelehnt, nichts geaendert
            self.assertNotEqual(ergebnisse[1], 'ok', ergebnisse)
            self.assertEqual((abr.status, gs.status, gs.betrag_ausgezahlt, aktiv.count()), ('verbucht', 'aktiv', D('50.00'), 1), ergebnisse)
        else:                                                           # Storno zuerst: die Gutschrift ist storniert, es gibt keine Auszahlung
            self.assertEqual(ergebnisse[1], 'ok', ergebnisse)
            self.assertEqual((abr.status, gs.status, gs.betrag_ausgezahlt, aktiv.count()), ('storniert', 'storniert', D('0.00'), 0), ergebnisse)
        self.assertTrue(all(isinstance(e, str) for e in ergebnisse))

    def test_storno_der_abrechnung_nach_stornierter_auszahlung_wieder_moeglich(self):
        self.auszahlung('50.00')()
        a = MietGuthabenAuszahlung.objects.get(status='aktiv')
        gas.storniere_auszahlung(a, self.user, 'Fehlbuchung, falscher Betrag')
        self.storniere()
        self.assertEqual(MietZahlung.objects.get(pk=self.gs.pk).status, 'storniert')
