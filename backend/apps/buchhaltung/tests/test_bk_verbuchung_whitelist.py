"""Phase 6c-1: Whitelist-Guards der Mieterabrechnung (``pruefe_bk_mieterabrechnung_aenderung``/``_update``).

Ab gespeichertem Kopfstatus verbucht/versendet duerfen nur ``dokument``, ``versandweg``, ``versendet_am`` und die Zugangs-Felder (``zugang_am``, ``zugang_art``,
``zugang_nachweis``, ``zugang_erfasst_von``, ``zugang_erfasst_am``) geaendert werden (6d-3: Versandweg und -zeitpunkt sowie Zugangsdatum und -art nur zusammen, DB-Checks); storniert/ersetzt:
nichts; ``delete``/``bulk_create`` sind ab 'verbucht' ganz gesperrt. Vor 'verbucht' bleibt alles erlaubt (Berechnung, spaeter das Verbuchen selbst).
Der Kopfstatus kommt aus der DB, nicht vom (evtl. veralteten) Objekt im Speicher.
"""
from datetime import date

from django.utils import timezone

from apps.buchhaltung.models import MietBKKostenposition, MietBKMieterabrechnung, MietBKMieterposition
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services.bk_abrechnung_service import BKAbrechnungKonflikt
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_basis import lege_wj_mit_kontenrahmen
from apps.buchhaltung.tests.bk_verbuchung_basis import VerbuchungsBasis

ERLAUBT = {'versandweg': 'email', 'versendet_am': None, 'zugang_am': date(2028, 2, 1)}


class WhitelistBasis(VerbuchungsBasis):

    def setUp(self):
        super().setUp()
        self.abr = self.version1()
        self.m1 = self.gespeichert(self.abr, self.v1)
        self.m2 = self.gespeichert(self.abr, self.v2)

    def frisch(self, m=None):
        return MietBKMieterabrechnung.objects.get(pk=(m or self.m1).pk)


class VorVerbuchtTest(WhitelistBasis):

    def test_berechnet_und_geprueft_alles_erlaubt(self):
        for status in ('berechnet', 'geprueft'):
            self.setze_status(self.abr, status)
            m = self.frisch()
            m.buchung_netto, m.buchung_brutto = D('200.00'), D('238.00')
            m.versandweg, m.versendet_am = 'brief', timezone.now()
            m.save()
            MietBKMieterabrechnung.objects.filter(pk=m.pk).update(versandweg='', versendet_am=None)
            self.assertEqual(self.frisch().versandweg, '', status)

    def test_beim_verbuchen_duerfen_sollstellung_und_buchungsfelder_geschrieben_werden(self):
        """Die Reihenfolge des Verbuchens: erst Beleg/Buchungswerte schreiben (Kopf noch 'geprueft'), dann Status - das muss gehen."""
        from apps.buchhaltung.models import MietSollstellung
        self.setze_status(self.abr, 'geprueft')
        ss = MietSollstellung.objects.create(
            objekt=self.objekt, mietvertrag=self.v1, personenkonto=self.m1.personenkonto, typ='bk_abrechnung', periode=date(2028, 1, 1),
            leistung_von=date(2028, 1, 15), leistung_bis=date(2028, 1, 15), tage_anteil=0, tage_monat=31, faellig_am=date(2028, 2, 14), opos_nr='X-1',
            umsatzsteuer_option=True, ust_satz=D('19.00'), objekt_ust_pflichtig=True, versteuerung_objekt='soll', buchungsmethode='soll',
            kaltmiete_monat=D('0.00'), nk_monat=D('0.00'), summe_netto=D('200.00'), summe_ust=D('38.00'), summe_brutto=D('238.00'), erstellt_von=self.user,
        )
        m = self.frisch()
        m.sollstellung = ss
        m.save(update_fields=['sollstellung'])
        self.assertEqual(self.frisch().sollstellung_id, ss.pk)
        self.assertEqual(list(ss.bk_mieterabrechnungen.all()), [self.frisch()])
        MietBKMieterabrechnung.objects.filter(pk=m.pk).update(sollstellung=None)
        self.assertIsNone(self.frisch().sollstellung_id)


class NachVerbuchtTest(WhitelistBasis):

    def setUp(self):
        super().setUp()
        self.setze_fest(self.abr, 'verbucht')

    def test_whitelist_felder_per_save(self):
        m = self.frisch()
        m.versandweg = 'email'
        m.zugang_am, m.zugang_art = date(2028, 2, 1), 'bote'
        m.versendet_am = timezone.now()
        m.save()
        gespeichert = self.frisch()
        self.assertEqual((gespeichert.versandweg, gespeichert.zugang_am), ('email', date(2028, 2, 1)))
        self.assertIsNotNone(gespeichert.versendet_am)

    def test_whitelist_felder_per_update_fields(self):
        m = self.frisch()
        m.versandweg, m.versendet_am = 'brief', timezone.now()
        m.save(update_fields=['versandweg', 'versendet_am'])
        self.assertEqual(self.frisch().versandweg, 'brief')

    def test_whitelist_felder_per_queryset_update_inklusive_dokument(self):
        n = MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).update(
            versandweg='brief', versendet_am=timezone.now(), zugang_am=date(2028, 3, 1), zugang_art='bote', dokument=None)
        self.assertEqual(n, 2)
        self.assertEqual(self.frisch().versandweg, 'brief')
        MietBKMieterabrechnung.objects.filter(pk=self.m1.pk).update(dokument_id=None)

    def test_bulk_update_der_whitelist(self):
        m1, m2 = self.frisch(self.m1), self.frisch(self.m2)
        m1.versandweg = m2.versandweg = 'email'
        m1.versendet_am = m2.versendet_am = timezone.now()
        MietBKMieterabrechnung.objects.bulk_update([m1, m2], ['versandweg', 'versendet_am'])
        self.assertEqual(self.frisch(self.m2).versandweg, 'email')

    def test_andere_felder_per_save_gesperrt(self):
        for feld, wert in (('kosten_netto', D('1.00')), ('ergebnis_brutto', D('1.00')), ('buchung_brutto', D('5.00')), ('buchung_netto', D('1.00')),
                           ('vorher_verbucht_ust', D('1.00')), ('umsatzsteuer_option', False), ('ust_satz', D('7.00')), ('von', date(2027, 2, 1))):
            with self.subTest(feld=feld), self.assertRaises(BKAbrechnungKonflikt) as ctx:
                m = self.frisch()
                setattr(m, feld, wert)
                m.save()
            self.assertIn(feld, ctx.exception.messages[0])
        self.assertEqual(self.frisch().kosten_netto, self.m1.kosten_netto)

    def test_sollstellung_und_gutschrift_nach_verbucht_gesperrt(self):
        m = self.frisch()
        m.sollstellung_id = None
        m.save()                                                              # unveraendert (None bleibt None): kein Fehler
        m.personenkonto_id = None
        with self.assertRaises(BKAbrechnungKonflikt):
            m.save()

    def test_mischung_erlaubt_plus_verboten_scheitert_komplett(self):
        m = self.frisch()
        m.versandweg = 'email'
        m.kosten_netto = D('1.00')
        with self.assertRaises(BKAbrechnungKonflikt):
            m.save()
        self.assertEqual(self.frisch().versandweg, '')

    def test_update_fields_beschraenkt_die_pruefung(self):
        """Ein im Speicher geaendertes, aber nicht in ``update_fields`` genanntes Feld wird nicht geschrieben und nicht bemaengelt."""
        m = self.frisch()
        m.kosten_netto = D('1.00')
        m.versandweg, m.versendet_am = 'email', timezone.now()
        m.save(update_fields=['versandweg', 'versendet_am'])
        gespeichert = self.frisch()
        self.assertEqual((gespeichert.versandweg, gespeichert.kosten_netto), ('email', self.m1.kosten_netto))
        m.versandweg = 'brief'
        with self.assertRaises(BKAbrechnungKonflikt):
            m.save(update_fields=['versandweg', 'kosten_netto'])

    def test_queryset_update_anderer_felder_gesperrt_auch_ausdruck(self):
        from django.db.models import F
        for kw in (dict(kosten_netto=D('1.00')), dict(buchung_brutto=D('0.00')), dict(ergebnis_netto=F('ergebnis_netto') + 1),
                   dict(versandweg='email', ergebnis_ust=D('0.00')), dict(sollstellung=None), dict(personenkonto=None), dict(abrechnung=self.abr)):
            with self.subTest(kw=list(kw)), self.assertRaises(BKAbrechnungKonflikt):
                MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).update(**kw)
        self.assertEqual(self.frisch().kosten_netto, self.m1.kosten_netto)

    def test_bulk_update_anderer_felder_gesperrt(self):
        m1 = self.frisch(self.m1)
        m1.kosten_netto = D('1.00')
        with self.assertRaises(BKAbrechnungKonflikt):
            MietBKMieterabrechnung.objects.bulk_update([m1], ['kosten_netto'])

    def test_delete_und_bulk_create_ganz_gesperrt(self):
        with self.assertRaises(BKAbrechnungKonflikt):
            self.frisch().delete()
        with self.assertRaises(BKAbrechnungKonflikt):
            MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).delete()
        with self.assertRaises(BKAbrechnungKonflikt):
            MietBKMieterabrechnung.objects.bulk_create([MietBKMieterabrechnung(
                abrechnung=self.abr, mietvertrag=self.v1, von=date(2027, 1, 1), bis=date(2027, 12, 31), tage=365)])
        with self.assertRaises(BKAbrechnungKonflikt):
            MietBKMieterabrechnung.objects.create(abrechnung=self.abr, mietvertrag=self.v1, von=date(2027, 1, 1), bis=date(2027, 12, 31), tage=365)
        self.assertEqual(MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).count(), 2)

    def test_kopfstatus_kommt_aus_der_db_nicht_vom_objekt(self):
        m = self.frisch()
        self.assertEqual(m.abrechnung.status, 'verbucht')
        veraltet = MietBKMieterabrechnung.objects.select_related('abrechnung').get(pk=self.m1.pk)
        veraltet.abrechnung.status = 'geprueft'                               # im Speicher 'geprueft', in der DB 'verbucht'
        veraltet.kosten_netto = D('1.00')
        with self.assertRaises(BKAbrechnungKonflikt):
            veraltet.save()

    def test_versendet_gilt_dieselbe_whitelist(self):
        self.setze_fest(self.abr, 'versendet')
        m = self.frisch()
        m.versandweg, m.versendet_am = 'email', timezone.now()
        m.save()
        m.kosten_netto = D('1.00')
        with self.assertRaises(BKAbrechnungKonflikt):
            m.save()
        with self.assertRaises(BKAbrechnungKonflikt):
            MietBKMieterabrechnung.objects.filter(pk=m.pk).update(buchung_ust=D('0.00'))
        MietBKMieterabrechnung.objects.filter(pk=m.pk).update(zugang_am=date(2028, 4, 1), zugang_art='einschreiben')

    def test_andere_abrechnung_ist_unberuehrt(self):
        lege_wj_mit_kontenrahmen(self.objekt, 2028)
        anderes = self.abrechnung(von=date(2028, 1, 1), bis=date(2028, 12, 31))
        self.assertEqual(anderes.status, 'entwurf')
        self.assertEqual(MietBKMieterabrechnung.objects.filter(abrechnung=anderes).update(versandweg='x'), 0)


class StorniertErsetztTest(WhitelistBasis):

    def test_storniert_und_ersetzt_nichts_erlaubt(self):
        for status in ('storniert', 'ersetzt'):
            self.setze_fest(self.abr, status)
            for feld, wert in ERLAUBT.items():
                with self.subTest(status=status, feld=feld):
                    wert = 'email' if feld == 'versandweg' else (date(2028, 2, 1) if feld == 'zugang_am' else timezone.now())
                    m = self.frisch()
                    setattr(m, feld, wert)
                    with self.assertRaises(BKAbrechnungKonflikt):
                        m.save()
                    with self.assertRaises(BKAbrechnungKonflikt):
                        MietBKMieterabrechnung.objects.filter(pk=m.pk).update(**{feld: wert})
            with self.assertRaises(BKAbrechnungKonflikt):
                self.frisch().delete()
            with self.assertRaises(BKAbrechnungKonflikt):
                MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).delete()

    def test_unveraendertes_speichern_stoert_nicht(self):
        self.setze_fest(self.abr, 'storniert')
        self.frisch().save()                                                  # kein Feld geaendert: keine Sperre noetig


class KindtabellenBleibenGesperrtTest(WhitelistBasis):
    """Kostenposition, Nutzungsabschnitt und Mieterposition bleiben bei ``pruefe_bk_aenderbar`` (ab 'verbucht' ganz gesperrt)."""

    def test_nach_verbucht_ganz_gesperrt(self):
        self.setze_fest(self.abr, 'verbucht')
        position = MietBKKostenposition.objects.filter(abrechnung=self.abr).first()
        position.bezeichnung = 'geaendert'
        with self.assertRaises(BKAbrechnungKonflikt):
            position.save()
        mpos = MietBKMieterposition.objects.filter(mieterabrechnung__abrechnung=self.abr).first()
        mpos.tage = 1
        with self.assertRaises(BKAbrechnungKonflikt):
            mpos.save()
        with self.assertRaises(BKAbrechnungKonflikt):
            MietBKMieterposition.objects.filter(mieterabrechnung__abrechnung=self.abr).update(tage=1)
        with self.assertRaises(BKAbrechnungKonflikt):
            self.abr.nutzungsabschnitte.all().update(tage=1)

    def test_whitelist_konstante(self):
        self.assertEqual(service.MIETERABRECHNUNG_ERLAUBT_NACH_VERBUCHT, {
            'dokument', 'versandweg', 'versendet_am', 'zugang_am', 'zugang_art', 'zugang_nachweis', 'zugang_erfasst_von', 'zugang_erfasst_am'})
