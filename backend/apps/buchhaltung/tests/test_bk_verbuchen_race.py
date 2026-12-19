"""Phase 6c-2: echte Parallelitaet (TransactionTestCase, Threads) - Verbuchen der BK-Abrechnung gegen Zahlung, Storno, Anlage und Kautionsverrechnung.

Sperrreihenfolge (Design Abschnitt 5): Objekt (no_key) -> Abrechnung -> Vorversion -> Personenkonten (nach id); der Mietvertrag wird nie gesperrt. Zahlung:
Objekt -> Personenkonto -> Kontoumsatz -> Sollstellungen. Kein Deadlock, keine doppelte Sollstellung, kein Zustand, in dem Guard und Schreibweg aneinander vorbeilaufen.

Kein ``serialized_rollback`` (siehe Kautions-Race-Test): Buchungsarten, Kostenart und Konten legt das Setup selbst an.
Mahnlauf: nicht als Thread-Test (die Fixture braucht Basiszinssaetze, Mahneinstellung und Korrespondenz-Stubs); Sperrreihenfolge siehe Bericht.
"""
import threading
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.buchhaltung.models import (
    BKKostenart, Basiszinssatz, Buchung, Buchungsart, MahnEinstellung, MietBKAbrechnung, MietBKMieterabrechnung, MietKautionBewegung, MietSollstellung, MietZahlung,
)
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services import bk_vorauszahlung_service as vorauszahlung
from apps.buchhaltung.services import miet_mahnwesen
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services import miet_kaution_verrechnung_service as vs
from apps.buchhaltung.services.miet_saldovortrag_service import lege_miet_saldovortrag_an
from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an, storniere_miet_sollstellung
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
from apps.buchhaltung.tests.bk_basis import D, lege_einheit, lege_objekt, lege_vertrag, lege_vs, setze_wert
from apps.buchhaltung.tests.bk_berechnung_basis import SERVICE
from apps.buchhaltung.tests.bk_verbuchen_basis import freigabe_6c4
from apps.buchhaltung.tests.miet_kaution_hilfen import lege_kautionskonten
from apps.konten.models import Konto, Personenkonto
from apps.konten.services import kontenrahmen_anlegen, kontenrahmen_miete_nachziehen, personenkonto_fuer_mietvertrag_anlegen
from apps.objekte.models import Wirtschaftsjahr
from apps.personen.models import MietvertragPersonen

D1 = date(2028, 1, 15)
BUCHUNGSARTEN = (
    ('015', 'MIETE', '41500'), ('016', 'NK', '41600'), ('017', 'BK-NZ', '41610'), ('018', 'BK-GS', '41610'),
    ('020', 'MIET-ZA', ''), ('048', 'KAUT-EIN', ''), ('058', 'KAUT-VER', ''), ('098', 'STO', ''), ('99', 'SALDOVORTRAG', ''),
    ('023', 'MAHNGEB', '41940'), ('024', 'VERZUG', '49800'), ('941', 'RLG', '41941'),
)


@override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=True, MIET_KAUTION_AKTIV=True)
class VerbuchenRaceBasis(TransactionTestCase):

    def setUp(self):
        patcher = mock.patch(f'{SERVICE}._heute', return_value=D1)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(freigabe_6c4().stop)
        for nr, kuerzel, erloes in BUCHUNGSARTEN:
            Buchungsart.objects.update_or_create(nr=nr, defaults=dict(
                kuerzel=kuerzel, bezeichnung=kuerzel, einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
                umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, system_buchungsart=True, aktiv=True, erloeskonto_default_nr=erloes,
            ))
        self.user = get_user_model().objects.create_user('bk-race-v', password='x')
        self.objekt = lege_objekt('990698', bk_kostenquelle='manuell', umsatzsteuer_pflichtig=True, versteuerung='soll')
        self.wj27 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2027, beginn_monat=1, status='offen')
        kontenrahmen_anlegen(wirtschaftsjahr_id=str(self.wj27.pk))
        self.wj28 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2028, beginn_monat=1, status='offen')
        kontenrahmen_miete_nachziehen(self.objekt)
        for wj in (self.wj27, self.wj28):
            Konto.objects.get_or_create(wirtschaftsjahr=wj, kontonummer='18000', defaults={'kontoname': 'Bank', 'kontoart': 'standard'})
            Konto.objects.get_or_create(wirtschaftsjahr=wj, kontonummer='90080', defaults={'kontoname': 'Saldenvorträge Debitoren', 'kontoart': 'standard'})
            lege_kautionskonten(wj)
        self.bank = Konto.objects.get(wirtschaftsjahr=self.wj27, kontonummer='18000')
        vs_flaeche = lege_vs(self.objekt, '001', 'Wohnfläche', 'flaeche')
        self.vertraege = []
        for nr, flaeche, nk in (('1', D('60'), '100.00'), ('2', D('40'), '0.00'), ('3', D('10'), '0.00')):
            einheit = lege_einheit(self.objekt, nr)
            setze_wert(vs_flaeche, einheit, flaeche)
            v = lege_vertrag(einheit, name=f'RaceV {nr}', bk_umlage_modell='abrechnung', bk_alle_betrkv=True, mietverhaeltnis_art='wohnraum',
                             mietverhaeltnis_art_bestaetigt_am=timezone.now(), nebenkosten_vorauszahlung=D(nk))
            MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=date(2027, 1, 1), anzahl=2)
            personenkonto_fuer_mietvertrag_anlegen(v)
            self.vertraege.append(v)
        self.v1, self.v2, self.v3 = self.vertraege
        self.vz = [legt_miet_sollstellung_an(self.v1, date(2027, m, 1), self.user) for m in range(1, 12)]      # Jan-Nov; Dezember bleibt fuer die Anlage-Tests frei
        art, _ = BKKostenart.objects.get_or_create(code='hauswart', defaults={'bezeichnung': 'Hauswart', 'betrkv_nr': 14})
        self.abr = service.lege_abrechnung_an(self.objekt, date(2027, 1, 1), date(2027, 12, 31), self.user)
        service.lege_kostenposition_manuell_an(self.abr, art, '', 'Hauswart', D('5000.00'), D('950.00'), 'flaeche', 'Hausmeister laut Rechnung', 'manuell', self.user)
        berechnung.berechne(self.abr, self.user)
        # V3 bekommt eine Altsystem-Vorauszahlung in Hoehe seiner Kosten: Ergebnis genau 0 (Mieterabrechnung vorhanden, nichts zu buchen)
        kosten_v3 = MietBKMieterabrechnung.objects.get(abrechnung=self.abr, mietvertrag=self.v3).kosten_brutto
        vorauszahlung.setze_altsystem_vorauszahlung(self.v3, kosten_v3, D('0.00'), 'Vorauszahlungen aus dem Altsystem laut Mieterkonto', self.user,
                                                    abrechnung=MietBKAbrechnung.objects.get(pk=self.abr.pk))
        berechnung.berechne(MietBKAbrechnung.objects.get(pk=self.abr.pk), self.user)
        berechnung.pruefe_abrechnung(MietBKAbrechnung.objects.get(pk=self.abr.pk), self.user)
        self.abr.refresh_from_db()
        self.hash = self.abr.vorschau_hash

    # --- Hilfen -----------------------------------------------------------------------------------------------------------------------

    def verbuche(self):
        return verbuchung.verbuche_abrechnung(self.abr.pk, self.user, self.hash, D1)

    @staticmethod
    def parallel(*funktionen):
        """Startet alle Funktionen gleichzeitig; Ergebnis je Funktion: 'ok' oder 'Klassenname: Meldung'. Haengt eine, wird das gemeldet."""
        ergebnisse, barriere = [None] * len(funktionen), threading.Barrier(len(funktionen))

        def huelle(index, funktion):
            try:
                barriere.wait(timeout=10)
                funktion()
                ergebnisse[index] = 'ok'
            except ValidationError as exc:
                ergebnisse[index] = f'{type(exc).__name__}: {exc.messages[0]}'
            except Exception as exc:
                ergebnisse[index] = f'{type(exc).__name__}: {exc}'
            finally:
                connection.close()

        threads = [threading.Thread(target=huelle, args=(i, f)) for i, f in enumerate(funktionen)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        if any(t.is_alive() for t in threads):
            raise AssertionError('Deadlock/Haenger')
        return ergebnisse

    def bk_sollstellungen(self):
        return MietSollstellung.objects.filter(typ='bk_abrechnung')


class ParalleleVerbuchungTest(VerbuchenRaceBasis):

    def test_zwei_parallele_verbuchungen_genau_eine_sollstellung_je_mieter(self):
        ergebnisse = self.parallel(self.verbuche, self.verbuche)
        self.assertEqual(ergebnisse, ['ok', 'ok'], ergebnisse)                 # der zweite sieht 'verbucht' mit gleicher Pruefsumme -> idempotent
        self.assertEqual(sorted(self.bk_sollstellungen().values_list('mietvertrag_id', flat=True)), sorted([self.v1.pk, self.v2.pk]))
        self.assertEqual(self.bk_sollstellungen().values_list('opos_nr', flat=True).distinct().count(), 2)
        self.assertEqual(Buchung.objects.filter(buchungsart__nr='017', miet_sollstellung__isnull=False).count(), 2)       # je Mieter eine PK/Erloes-Buchung
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.status, 'verbucht')

    def test_verbuchen_gegen_zahlung_auf_dasselbe_personenkonto(self):
        pk = Personenkonto.objects.get(mietvertrag=self.v2)

        def zahlung():
            erfasse_miet_zahlung(pk, self.bank, D('100.00'), D1, self.user)

        ergebnisse = self.parallel(self.verbuche, zahlung)
        self.assertEqual(ergebnisse, ['ok', 'ok'], ergebnisse)
        z = MietZahlung.objects.get(personenkonto=pk)
        verteilt = sum(s.ist_betrag for s in MietSollstellung.objects.filter(personenkonto=pk))
        self.assertEqual(z.betrag_zugeordnet, verteilt)                                      # kein Betrag doppelt oder verloren
        self.assertEqual(z.betrag_zugeordnet + z.guthaben, D('100.00'))
        self.assertEqual(self.bk_sollstellungen().filter(mietvertrag=self.v2).count(), 1)

    def test_verbuchen_gegen_storno_einer_vorauszahlung_nie_beides(self):
        ergebnisse = self.parallel(self.verbuche, lambda: storniere_miet_sollstellung(MietSollstellung.objects.get(pk=self.vz[4].pk), self.user, 'Fehlbuchung'))
        self.assertEqual(sum(e == 'ok' for e in ergebnisse), 1, ergebnisse)
        vz = MietSollstellung.objects.get(pk=self.vz[4].pk)
        abr = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        if abr.status == 'verbucht':
            self.assertEqual(vz.status, 'offen', ergebnisse)                               # Storno hat der Guard abgelehnt
            self.assertIn('BK-Abrechnung', ergebnisse[1])
        else:
            self.assertEqual((vz.status, abr.status), ('storniert', 'geprueft'), ergebnisse)       # Verbuchen sah die veraltete Pruefsumme
            self.assertIn('veraltet', ergebnisse[0].lower())
            self.assertEqual(self.bk_sollstellungen().count(), 0)

    def test_verbuchen_gegen_anlage_einer_vorauszahlung_nie_beides(self):
        ergebnisse = self.parallel(self.verbuche, lambda: legt_miet_sollstellung_an(self.v1, date(2027, 12, 1), self.user))
        self.assertEqual(sum(e == 'ok' for e in ergebnisse), 1, ergebnisse)
        abr = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        dezember = MietSollstellung.objects.filter(mietvertrag=self.v1, periode=date(2027, 12, 1), typ='miete')
        if abr.status == 'verbucht':
            self.assertFalse(dezember.exists(), ergebnisse)                                  # der Guard hat die Anlage abgelehnt
        else:
            self.assertEqual((dezember.count(), abr.status), (1, 'geprueft'), ergebnisse)
            self.assertEqual(self.bk_sollstellungen().count(), 0)

    def test_verbuchen_gegen_kautionsverrechnung_kein_deadlock(self):
        sollstellung = legt_miet_sollstellung_an(self.v2, date(2027, 3, 1), self.user)
        kaution = ks.lege_kaution_an(self.v2, self.user, soll_betrag=D('1000.00'), raten=None)
        ks.erfasse_eingang(kaution, D('1000.00'), date(2027, 2, 1), self.user, bank_sachkonto=self.bank, ohne_kontoumsatz_grund='bar')
        ks.wechsle_phase(kaution, 'abrechnung', self.user)

        def verrechnung():
            for versuch in range(3):                         # der Hash deckt den Stand der Posten ab: nach dem Verbuchen neu abrufen
                vor = vs.vorschau_verrechnung(kaution, D('300.00'), date(2028, 1, 10))
                try:
                    vs.erfasse_verrechnung(kaution, D('300.00'), date(2028, 1, 10), self.user, vorschau_hash=vor['vorschau_hash'], bestaetigt=True)
                    return
                except ValidationError as exc:
                    if 'veraltet' not in exc.messages[0] or versuch == 2:
                        raise

        ergebnisse = self.parallel(self.verbuche, verrechnung)
        self.assertEqual(ergebnisse, ['ok', 'ok'], ergebnisse)
        self.assertEqual(ks.bestand_am(kaution), D('700.00'))
        self.assertEqual(MietKautionBewegung.objects.filter(typ='verrechnung').count(), 1)
        self.assertEqual(self.bk_sollstellungen().count(), 2)
        sollstellung.refresh_from_db()
        gesamt = sum(s.ist_betrag for s in MietSollstellung.objects.filter(mietvertrag=self.v2))
        self.assertEqual(gesamt, D('300.00'))


class SaldovortragGegenVerbuchenTest(VerbuchenRaceBasis):
    """W2: Saldovortrag-Anlage (Personenkonto -> Vertrag) mit Nebenkosten im Zeitraum gegen das Verbuchen - auch fuer V3 mit Ergebnis 0 (sein Konto wird mitgesperrt)."""

    def saldovortrag(self):
        lege_miet_saldovortrag_an(self.v3, date(2027, 6, 1), D('100.00'), D('50.00'), self.user)

    def test_v3_hat_ergebnis_null_und_eine_mieterabrechnung(self):
        ma = MietBKMieterabrechnung.objects.get(abrechnung=self.abr, mietvertrag=self.v3)
        self.assertEqual((ma.buchung_brutto, ma.personenkonto_id), (D('0.00'), Personenkonto.objects.get(mietvertrag=self.v3).pk))

    def test_nacheinander_zuerst_verbuchen_dann_guard_400(self):
        self.verbuche()
        with self.assertRaises(ValidationError) as ctx:
            self.saldovortrag()
        self.assertIn('keine Vorauszahlung mehr gestellt werden', ctx.exception.messages[0])
        self.assertFalse(MietSollstellung.objects.filter(mietvertrag=self.v3, typ='saldovortrag').exists())

    def test_nacheinander_zuerst_saldovortrag_dann_verbuchen_veraltet(self):
        self.saldovortrag()
        with self.assertRaises(berechnung.BKAbrechnungVeraltet):
            self.verbuche()
        self.assertEqual(MietBKAbrechnung.objects.get(pk=self.abr.pk).status, 'geprueft')
        self.assertEqual(self.bk_sollstellungen().count(), 0)

    def test_parallel_entweder_guard_oder_veraltet_nie_beides_ok(self):
        ergebnisse = self.parallel(self.verbuche, self.saldovortrag)
        self.assertEqual(sum(e == 'ok' for e in ergebnisse), 1, ergebnisse)
        abr = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        saldovortrag = MietSollstellung.objects.filter(mietvertrag=self.v3, typ='saldovortrag')
        if abr.status == 'verbucht':
            self.assertFalse(saldovortrag.exists(), ergebnisse)
            self.assertIn('keine Vorauszahlung mehr gestellt werden', ergebnisse[1])
        else:
            self.assertEqual((abr.status, saldovortrag.count()), ('geprueft', 1), ergebnisse)
            self.assertIn('veraltet', ergebnisse[0].lower())


@override_settings(MIET_MAHNWESEN_AKTIV=True)
class MahnlaufGegenVerbuchenTest(VerbuchenRaceBasis):
    """W3: Mahnlauf (Simulation, Ausfuehrung) und Mahnungs-Storno gegen das Verbuchen auf demselben Objekt: kein Deadlock.

    Befund (Code): ``fuehre_aus`` laeuft in EINER Transaktion und sperrt als Erstes ``Mahnlauf`` samt Objekt (``select_for_update().select_related('objekt')`` ohne ``of``:
    FOR UPDATE auf beide Tabellen); Personenkonten/OposSequenz kommen erst danach und bleiben bis zum Ende der Transaktion. Das Verbuchen sperrt ebenfalls zuerst das
    Objekt (no_key; FOR UPDATE und FOR NO KEY UPDATE schliessen sich aus). Beide serialisieren sich also am Objekt, bevor einer ein Personenkonto haelt.
    """

    def setUp(self):
        super().setUp()
        for name in ('_erzeuge_schreiben', '_storniere_schreiben', '_pruefe_korrespondenz'):
            patcher = mock.patch.object(miet_mahnwesen, name)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.objekt.bundesland = 'BY'
        self.objekt.vermieter_unternehmer = True
        self.objekt.save(update_fields=['bundesland', 'vermieter_unternehmer'])
        for v in (self.v1, self.v2, self.v3):
            v.schuldner_typ = 'unternehmer'
            v.save(update_fields=['schuldner_typ'])
        for ab, satz in ((date(2027, 1, 1), '1.27'), (date(2027, 7, 1), '1.52'), (date(2028, 1, 1), '1.60')):
            Basiszinssatz.objects.create(gueltig_ab=ab, satz=D(satz), quelle='FIKTIV Test')
        MahnEinstellung.objects.create(objekt=self.objekt, mahngebuehr=D('2.50'), anzahl_mahnstufen=2, zinsen_erheben=True)
        simulation = miet_mahnwesen.simuliere(self.objekt, D1, self.user)
        self.assertEqual((simulation.vorschlag['fehler'], len(simulation.vorschlag['vertraege'])), ([], 1), simulation.vorschlag)     # V1 ist mahnbar
        self.lauf = miet_mahnwesen.gebe_frei(simulation, self.user)

    def test_sperre_lauf_sperrt_mahnlauf_und_objekt_ohne_of(self):
        from django.db import transaction
        from django.test.utils import CaptureQueriesContext
        with transaction.atomic(), CaptureQueriesContext(connection) as q:
            miet_mahnwesen._sperre_lauf(self.lauf)
        sperre = [s['sql'] for s in q.captured_queries if 'FOR UPDATE' in s['sql']]
        self.assertEqual(len(sperre), 1)
        self.assertIn('"objekte_objekt"', sperre[0])
        self.assertNotIn(' OF ', sperre[0])                       # ohne OF: alle Tabellen der Abfrage (Mahnlauf UND Objekt) werden gesperrt

    def test_mahnlauf_ausfuehren_gegen_verbuchen_kein_deadlock(self):
        ergebnisse = self.parallel(self.verbuche, lambda: miet_mahnwesen.fuehre_aus(self.lauf, self.user))
        self.assertEqual(ergebnisse, ['ok', 'ok'], ergebnisse)
        self.lauf.refresh_from_db()
        self.assertEqual(self.lauf.status, 'ausgefuehrt')
        self.assertEqual([p['status'] for p in self.lauf.protokoll], ['gemahnt'], self.lauf.protokoll)             # der Lauf hat wirklich gebucht (nicht nur geschwiegen)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=self.abr.pk).status, 'verbucht')
        self.assertEqual(self.bk_sollstellungen().count(), 2)

    def test_mahnlauf_simulation_gegen_verbuchen_kein_deadlock(self):
        miet_mahnwesen.verwirf(self.lauf, self.user, 'Platz fuer die parallele Simulation')      # sonst waere das Mieterkonto durch den Setup-Lauf belegt
        ergebnisse = self.parallel(self.verbuche, lambda: miet_mahnwesen.simuliere(self.objekt, D1, self.user))
        self.assertEqual(ergebnisse, ['ok', 'ok'], ergebnisse)

    def test_mahnung_stornieren_gegen_verbuchen_kein_deadlock(self):
        erg = miet_mahnwesen.fuehre_aus(self.lauf, self.user)
        self.assertEqual(erg['ok'], 1, (erg, self.lauf.vorschlag))
        mahnung = self.lauf.mahnungen.get()
        ergebnisse = self.parallel(self.verbuche, lambda: miet_mahnwesen.storniere_miet_mahnung(mahnung, 'Fehlmahnung', self.user))
        self.assertEqual(ergebnisse, ['ok', 'ok'], ergebnisse)
        mahnung.refresh_from_db()
        self.assertIsNotNone(mahnung.storniert_am)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=self.abr.pk).status, 'verbucht')
