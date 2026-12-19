"""Phase 6c-1: Migration 0090 (bk_verbuchung) - Vorwaerts mit bestehenden berechneten Zeilen (Datenschritt), Checks greifen, Rueckwaerts-Guard.

* Vorwaerts: bestehende berechnete Mieterabrechnungen (ohne ``buchung_netto``/``buchung_ust``) bekommen sie aus dem Ergebnis; danach greifen die Checks.
* Rueckwaerts: mit BK-Buchungen (Sollstellung typ 'bk_abrechnung' / Zahlung quelle 'bk_erstattung') bricht die Migration mit RuntimeError ab und aendert nichts;
  ohne BK-Buchungen laeuft sie zurueck.
"""
import importlib
from datetime import date
from decimal import Decimal

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from apps.buchhaltung.models import MietBKAbrechnung, MietBKMieterabrechnung, MietSollstellung
from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr
from apps.buchhaltung.tests.bk_basis import lege_einheit, lege_objekt, lege_vertrag
from apps.buchhaltung.tests.miet_zahlung_hilfen import ZahlungsBasis
from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
from apps.objekte.models import Wirtschaftsjahr

D = Decimal
VOR_0090 = [('buchhaltung', '0089_bk_abrechnung')]
MIG = importlib.import_module('apps.buchhaltung.migrations.0090_bk_verbuchung')


def _spalten(tabelle):
    with connection.cursor() as cursor:
        return {c.name for c in connection.introspection.get_table_description(cursor, tabelle)}


def _migriere(ziel):
    executor = MigrationExecutor(connection)
    executor.migrate(ziel)
    return executor


class _MigrationsBasis(TransactionTestCase):

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def baue_abrechnung(self, nr):
        self.user = get_user_model().objects.create_user(f'bk-mig-{nr}', password='x')
        self.objekt = lege_objekt(nr)
        self.wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2027, beginn_monat=1, status='offen')
        self.abr = MietBKAbrechnung.objects.create(
            objekt=self.objekt, wirtschaftsjahr=self.wj, zeitraum_von=date(2027, 1, 1), zeitraum_bis=date(2027, 12, 31), version=1,
            status='berechnet', frist_bis=date(2028, 12, 31), erstellt_von=self.user,
        )

    def baue_mieterabrechnung(self, einheit_nr, **kw):
        einheit = lege_einheit(self.objekt, einheit_nr)
        vertrag = lege_vertrag(einheit, name=f'Mig {einheit_nr}')
        daten = dict(abrechnung=self.abr, mietvertrag=vertrag, von=date(2027, 1, 1), bis=date(2027, 12, 31), tage=365)
        daten.update(kw)
        return MietBKMieterabrechnung.objects.create(**daten)


class VorwaertsMitBestandTest(_MigrationsBasis):

    def test_datenschritt_befuellt_buchung_netto_und_ust_aus_dem_ergebnis(self):
        self.baue_abrechnung('990801')
        pflichtig = self.baue_mieterabrechnung(
            '1', umsatzsteuer_option=True, ust_satz=D('19.00'), kosten_netto=D('1400.00'), kosten_ust=D('266.00'), kosten_brutto=D('1666.00'),
            vz_soll_netto=D('1200.00'), vz_soll_ust=D('228.00'), ergebnis_netto=D('200.00'), ergebnis_ust=D('38.00'), ergebnis_brutto=D('238.00'),
            buchung_netto=D('200.00'), buchung_ust=D('38.00'), buchung_brutto=D('238.00'),
        )
        frei = self.baue_mieterabrechnung(
            '2', kosten_netto=D('-70.00'), kosten_brutto=D('-70.00'), ergebnis_netto=D('-70.00'), ergebnis_brutto=D('-70.00'),
            buchung_netto=D('-70.00'), buchung_brutto=D('-70.00'),
        )
        nichts = self.baue_mieterabrechnung('3')                                 # Ergebnis 0: nichts zu buchen
        _migriere(VOR_0090)
        spalten = _spalten('buchhaltung_mietbkmieterabrechnung')
        self.assertFalse({'buchung_netto', 'buchung_ust', 'vorher_verbucht_netto', 'vorher_verbucht_ust'} & spalten)
        self.assertNotIn('frist_ausnahme_von_id', _spalten('buchhaltung_mietbkabrechnung'))

        _migriere(MigrationExecutor(connection).loader.graph.leaf_nodes())

        for zeile, (netto, ust) in ((pflichtig, (D('200.00'), D('38.00'))), (frei, (D('-70.00'), D('0.00'))), (nichts, (D('0.00'), D('0.00')))):
            zeile.refresh_from_db()
            self.assertEqual((zeile.buchung_netto, zeile.buchung_ust), (netto, ust))
            self.assertEqual((zeile.vorher_verbucht_netto, zeile.vorher_verbucht_ust), (D('0.00'), D('0.00')))
            self.assertEqual(zeile.buchung_brutto, zeile.buchung_netto + zeile.buchung_ust)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=self.abr.pk).frist_ausnahme_von_id, None)

    def test_datenschritt_ist_idempotent(self):
        self.baue_abrechnung('990802')
        zeile = self.baue_mieterabrechnung(
            '1', umsatzsteuer_option=True, ust_satz=D('19.00'), kosten_netto=D('300.00'), kosten_ust=D('57.00'), kosten_brutto=D('357.00'),
            ergebnis_netto=D('300.00'), ergebnis_ust=D('57.00'), ergebnis_brutto=D('357.00'),
            buchung_netto=D('300.00'), buchung_ust=D('57.00'), buchung_brutto=D('357.00'),
        )
        MIG.befuelle_buchung_netto_ust(django_apps, None)
        MIG.befuelle_buchung_netto_ust(django_apps, None)
        zeile.refresh_from_db()
        self.assertEqual((zeile.buchung_netto, zeile.buchung_ust), (D('300.00'), D('57.00')))

    def test_checks_und_unique_greifen_nach_der_migration(self):
        self.baue_abrechnung('990803')
        zeile = self.baue_mieterabrechnung('1')
        fehler = [
            dict(buchung_netto=D('1.00'), buchung_brutto=D('5.00')),                                   # brutto != netto + ust
            dict(vorher_verbucht_netto=D('1.00')),                                                      # vorher_brutto != netto + ust
            dict(buchung_netto=D('5.00'), buchung_brutto=D('5.00')),                                    # netto != ergebnis - vorher
            dict(buchung_ust=D('1.00'), buchung_brutto=D('1.00')),                                      # ust != ergebnis - vorher
            dict(buchung_ust=D('1.00'), buchung_brutto=D('1.00'), ergebnis_ust=D('1.00'), ergebnis_brutto=D('1.00')),   # steuerfrei mit USt (alter Check)
        ]
        for aenderung in fehler:
            with self.subTest(aenderung=aenderung), self.assertRaises(IntegrityError), transaction.atomic():
                MietBKMieterabrechnung.objects.filter(pk=zeile.pk).update(**aenderung)
        # Abrechnung: Fristausnahme nur komplett, verbucht nur mit Abrechnungsdatum, storniert nur mit storniert_am
        from django.db.models import QuerySet
        for aenderung in (dict(frist_ausnahme_begruendung='kurz'), dict(frist_ausnahme_am=timezone.now()),
                          dict(status='verbucht', verbucht_am=timezone.now()), dict(status='storniert')):
            with self.subTest(abrechnung=aenderung), self.assertRaises(IntegrityError), transaction.atomic():
                QuerySet(MietBKAbrechnung).filter(pk=self.abr.pk).update(**aenderung)


class RueckwaertsTest(_MigrationsBasis):

    def baue_bk_sollstellung(self, nr):
        self.baue_abrechnung(nr)
        vertrag = lege_vertrag(lege_einheit(self.objekt, '1'), name='Rueck')
        pk, _neu = personenkonto_fuer_mietvertrag_anlegen(vertrag)
        return MietSollstellung.objects.create(
            objekt=self.objekt, mietvertrag=vertrag, personenkonto=pk, typ='bk_abrechnung', periode=date(2028, 1, 1), leistung_von=date(2028, 1, 15),
            leistung_bis=date(2028, 1, 15), tage_anteil=0, tage_monat=31, faellig_am=date(2028, 2, 14), opos_nr=naechste_opos_nr(self.objekt),
            umsatzsteuer_option=False, ust_satz=D('0.00'), objekt_ust_pflichtig=False, versteuerung_objekt='', buchungsmethode='ist',
            kaltmiete_monat=D('0.00'), nk_monat=D('0.00'), summe_netto=D('180.00'), summe_ust=D('0.00'), summe_brutto=D('180.00'),
            erstellt_von=self.user,
        )

    def test_rueckwaerts_mit_bk_sollstellung_bricht_ab_und_aendert_nichts(self):
        ss = self.baue_bk_sollstellung('990804')
        _migriere([('buchhaltung', '0090_bk_verbuchung')])                  # 0091 (nur Seed) laeuft zurueck, die BA ist unbenutzt
        with self.assertRaisesMessage(RuntimeError, 'Rückbau nur ohne BK-Buchungen'):
            _migriere(VOR_0090)
        # alles wie vorher (Migration ist atomar): Spalten da, Zeile da
        self.assertIn('buchung_netto', _spalten('buchhaltung_mietbkmieterabrechnung'))
        self.assertIn('frist_ausnahme_am', _spalten('buchhaltung_mietbkabrechnung'))
        self.assertEqual(MietSollstellung.objects.filter(pk=ss.pk, typ='bk_abrechnung').count(), 1)
        # ohne BK-Buchung laeuft der Rueckbau
        MietSollstellung.objects.filter(pk=ss.pk).delete()
        _migriere(VOR_0090)
        self.assertNotIn('buchung_netto', _spalten('buchhaltung_mietbkmieterabrechnung'))
        self.assertNotIn('frist_ausnahme_am', _spalten('buchhaltung_mietbkabrechnung'))

    def test_rueckwaerts_ohne_bk_buchungen_laeuft_und_vorwaerts_wieder(self):
        self.baue_abrechnung('990805')
        _migriere(VOR_0090)
        self.assertNotIn('vorher_verbucht_netto', _spalten('buchhaltung_mietbkmieterabrechnung'))
        _migriere(MigrationExecutor(connection).loader.graph.leaf_nodes())
        angewendet = MigrationExecutor(connection).loader.applied_migrations                     # frisch gelesen
        self.assertIn(('buchhaltung', '0090_bk_verbuchung'), angewendet)
        self.assertIn(('buchhaltung', '0091_bk_buchungsarten'), angewendet)
        self.assertIn('buchung_netto', _spalten('buchhaltung_mietbkmieterabrechnung'))


class RueckbauGuardTest(ZahlungsBasis):
    """Die Guard-Funktion direkt (schnell): Sollstellung typ 'bk_abrechnung' oder Zahlung quelle 'bk_erstattung' verhindern den Rueckbau."""

    def test_ohne_bk_buchungen_kein_fehler(self):
        self.sollstellung()
        self.neue_zahlung()
        MIG.pruefe_rueckbau_ohne_bk_buchungen(django_apps, None)

    def test_bk_sollstellung_verhindert_rueckbau(self):
        ss = self.sollstellung()
        MietSollstellung.objects.filter(pk=ss.pk).update(typ='bk_abrechnung', kaltmiete_monat=0, nk_monat=0)
        with self.assertRaisesMessage(RuntimeError, 'Rückbau nur ohne BK-Buchungen'):
            MIG.pruefe_rueckbau_ohne_bk_buchungen(django_apps, None)

    def test_bk_gutschrift_verhindert_rueckbau(self):
        self.neue_zahlung(quelle='bk_erstattung')
        with self.assertRaisesMessage(RuntimeError, 'Rückbau nur ohne BK-Buchungen'):
            MIG.pruefe_rueckbau_ohne_bk_buchungen(django_apps, None)
