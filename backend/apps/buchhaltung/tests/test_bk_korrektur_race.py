"""Phase 6c-3: echte Parallelitaet (TransactionTestCase, Threads) - Verbuchen einer Korrekturversion, Storno der Abrechnung gegen Zahlung, ``neue_version`` gegen Storno/neue Version.

Sperrreihenfolge: Objekt (no_key) -> Abrechnung -> Vorversion(en) (absteigend) -> Personenkonten (nach ID) -> Belege; der Mietvertrag wird nie gesperrt. Kein Deadlock, genau ein Ergebnis je Wettlauf.
Der Aufbau (Objekt, Vertraege, Version 1) kommt aus ``VerbuchenRaceBasis`` (Race-Test 6c-2). Ohne ``--keepdb`` laufen lassen (TransactionTestCase).
"""
from decimal import Decimal

from apps.buchhaltung.models import BKKostenart, Buchung, MietBKAbrechnung, MietBKMieterabrechnung, MietSollstellung, MietZahlung
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
from apps.buchhaltung.tests.bk_basis import D
from apps.buchhaltung.tests.test_bk_verbuchen_race import D1, VerbuchenRaceBasis
from apps.konten.models import Personenkonto

GRUND = 'Falsche Kosten erfasst'


class KorrekturRaceBasis(VerbuchenRaceBasis):

    def setUp(self):
        super().setUp()
        self.verbuche()                                                         # Version 1 verbucht
        self.v1abr = MietBKAbrechnung.objects.get(pk=self.abr.pk)

    def korrektur_geprueft(self, brutto_aufschlag=Decimal('1000.00')):
        """Korrekturversion mit hoeheren Kosten, berechnet und geprueft (alle Mieter mit Kostenanteil bekommen eine positive Differenz)."""
        v2 = service.neue_version(self.v1abr, self.user)
        for p in list(v2.kostenpositionen.all()):
            service.loesche_kostenposition(v2, p.pk)
        art = BKKostenart.objects.get(code='hauswart')
        service.lege_kostenposition_manuell_an(v2, art, '', 'Hauswart', D('5000.00') + brutto_aufschlag, D('950.00'), 'flaeche', 'Hausmeister laut Rechnung', 'manuell', self.user)
        berechnung.berechne(MietBKAbrechnung.objects.get(pk=v2.pk), self.user)
        berechnung.pruefe_abrechnung(MietBKAbrechnung.objects.get(pk=v2.pk), self.user)
        return MietBKAbrechnung.objects.get(pk=v2.pk)

    def verbuche_v2(self, v2):
        return lambda: verbuchung.verbuche_abrechnung(v2.pk, self.user, v2.vorschau_hash, D1)


class ParalleleKorrekturVerbuchungTest(KorrekturRaceBasis):

    def test_zwei_parallele_verbuchungen_der_korrektur_genau_eine_differenz_je_mieter(self):
        v2 = self.korrektur_geprueft()
        vorher = self.bk_sollstellungen().count()
        self.assertEqual(vorher, 2)                                             # V1: Vertrag 1 und 2 (Vertrag 3 hat Ergebnis 0)
        ergebnisse = self.parallel(self.verbuche_v2(v2), self.verbuche_v2(v2))
        self.assertEqual(ergebnisse, ['ok', 'ok'], ergebnisse)                  # der zweite sieht 'verbucht' mit gleicher Pruefsumme -> idempotent
        mieter = list(MietBKMieterabrechnung.objects.filter(abrechnung=v2))
        mit_differenz = [m for m in mieter if m.buchung_brutto > 0]
        self.assertTrue(mit_differenz)
        self.assertEqual(self.bk_sollstellungen().count(), vorher + len(mit_differenz))
        for m in mit_differenz:
            self.assertEqual(self.bk_sollstellungen().filter(mietvertrag=m.mietvertrag, summe_brutto=m.buchung_brutto).count(), 1)
        self.assertEqual(self.bk_sollstellungen().values_list('opos_nr', flat=True).distinct().count(), self.bk_sollstellungen().count())
        self.assertEqual((MietBKAbrechnung.objects.get(pk=self.v1abr.pk).status, MietBKAbrechnung.objects.get(pk=v2.pk).status), ('ersetzt', 'verbucht'))

    def test_verbuchen_der_korrektur_gegen_zahlung_auf_dasselbe_personenkonto(self):
        v2 = self.korrektur_geprueft()
        pk = Personenkonto.objects.get(mietvertrag=self.v2)

        def zahlung():
            erfasse_miet_zahlung(pk, self.bank, D('100.00'), D1, self.user)

        ergebnisse = self.parallel(self.verbuche_v2(v2), zahlung)
        self.assertEqual(ergebnisse, ['ok', 'ok'], ergebnisse)
        z = MietZahlung.objects.get(personenkonto=pk, quelle='manuell')
        verteilt = sum(s.ist_betrag for s in MietSollstellung.objects.filter(personenkonto=pk))
        self.assertEqual(z.betrag_zugeordnet, verteilt)                         # kein Betrag doppelt oder verloren
        self.assertEqual(z.betrag_zugeordnet + z.guthaben, D('100.00'))
        self.assertEqual(MietBKAbrechnung.objects.get(pk=v2.pk).status, 'verbucht')


class StornoGegenZahlungTest(KorrekturRaceBasis):

    def test_storno_gegen_zahlung_auf_die_nachzahlung_nie_beides(self):
        ss = self.bk_sollstellungen().get(mietvertrag=self.v2)
        pk = Personenkonto.objects.get(mietvertrag=self.v2)

        def zahlung():
            erfasse_miet_zahlung(pk, self.bank, D('0.01'), D1, self.user, sollstellungs_ids=[ss.pk])

        ergebnisse = self.parallel(lambda: verbuchung.storniere_abrechnung(self.abr.pk, self.user, GRUND), zahlung)
        self.assertEqual(sum(e == 'ok' for e in ergebnisse), 1, ergebnisse)
        abr = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        ss.refresh_from_db()
        if abr.status == 'storniert':
            self.assertEqual((ss.ist_betrag, ss.status_cached), (D('0.00'), 'storniert'), ergebnisse)       # die Zahlung kam zu spaet (Sollstellung storniert)
            self.assertFalse(MietZahlung.objects.filter(personenkonto=pk, quelle='manuell').exists(), ergebnisse)
        else:
            self.assertEqual((abr.status, ss.ist_betrag), ('verbucht', D('0.01')), ergebnisse)             # Storno sah die Zahlung und lehnte ab
            self.assertIn('bereits', ergebnisse[0])
            self.assertEqual(self.bk_sollstellungen().filter(storniert_am__isnull=False).count(), 0)

    def test_zwei_parallele_stornos_genau_einer(self):
        ergebnisse = self.parallel(lambda: verbuchung.storniere_abrechnung(self.abr.pk, self.user, GRUND),
                                   lambda: verbuchung.storniere_abrechnung(self.abr.pk, self.user, GRUND))
        self.assertEqual(sorted(e == 'ok' for e in ergebnisse), [False, True], ergebnisse)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=self.abr.pk).status, 'storniert')
        # genau eine Gegenbuchung je Original (kein doppeltes Storno)
        originale = Buchung.objects.filter(miet_sollstellung__typ='bk_abrechnung', storno_von__isnull=True)
        self.assertEqual(Buchung.objects.filter(storno_von__in=originale).count(), originale.count())


class NeueVersionRaceTest(KorrekturRaceBasis):

    def test_zwei_parallele_neue_versionen_genau_eine(self):
        ergebnisse = self.parallel(lambda: service.neue_version(self.v1abr, self.user), lambda: service.neue_version(self.v1abr, self.user))
        self.assertEqual(sum(e == 'ok' for e in ergebnisse), 1, ergebnisse)
        self.assertEqual(MietBKAbrechnung.objects.filter(ersetzt_id=self.v1abr.pk).count(), 1)
        self.assertEqual(MietBKAbrechnung.objects.count(), 2)

    def test_neue_version_gegen_storno_genau_eines(self):
        ergebnisse = self.parallel(lambda: service.neue_version(self.v1abr, self.user), lambda: verbuchung.storniere_abrechnung(self.abr.pk, self.user, GRUND))
        self.assertEqual(sum(e == 'ok' for e in ergebnisse), 1, ergebnisse)
        abr = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        nachfolger = MietBKAbrechnung.objects.filter(ersetzt_id=self.abr.pk)
        if abr.status == 'storniert':
            self.assertEqual(nachfolger.count(), 0, ergebnisse)                 # keine Korrektur zu einer stornierten Abrechnung
        else:
            self.assertEqual((abr.status, nachfolger.count()), ('verbucht', 1), ergebnisse)
            self.assertEqual(self.bk_sollstellungen().filter(storniert_am__isnull=False).count(), 0)

    def test_storno_gegen_verbuchen_der_korrektur_gleicher_kette(self):
        """V2 geprueft, V1 verbucht: ein Storno von V1 ist wegen des offenen Nachfolgers immer 409; Verbuchen von V2 gelingt - kein Deadlock, kein Mischzustand."""
        v2 = self.korrektur_geprueft()
        ergebnisse = self.parallel(self.verbuche_v2(v2), lambda: verbuchung.storniere_abrechnung(self.abr.pk, self.user, GRUND))
        self.assertEqual(ergebnisse[0], 'ok', ergebnisse)
        self.assertNotEqual(ergebnisse[1], 'ok', ergebnisse)
        self.assertEqual((MietBKAbrechnung.objects.get(pk=self.v1abr.pk).status, MietBKAbrechnung.objects.get(pk=v2.pk).status), ('ersetzt', 'verbucht'))
        self.assertEqual(self.bk_sollstellungen().filter(storniert_am__isnull=False).count(), 0)
