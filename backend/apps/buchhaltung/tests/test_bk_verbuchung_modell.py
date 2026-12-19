"""Phase 6c-1: Constraints der Abrechnung (Fristausnahme, Abrechnungsdatum, storniert_am) und der Mieterabrechnung (Differenzverfahren, Beleg-Verknuepfung),
related_names und ``buchungsstatus``."""
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.buchhaltung.models import Buchung, Buchungsart, MietBKAbrechnung, MietBKMieterabrechnung, MietSollstellung, MietZahlung
from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr
from apps.buchhaltung.tests.bk_verbuchung_basis import VerbuchungsBasis

D = Decimal


class ModellBasis(VerbuchungsBasis):

    def setUp(self):
        super().setUp()
        self.abr = self.version1()
        self.m1 = self.gespeichert(self.abr, self.v1)                    # steuerpflichtig, 200 / 38 / 238
        self.m2 = self.gespeichert(self.abr, self.v2)                    # steuerfrei

    def verletzt(self, aenderung, abr=False):
        modell, filt = (MietBKAbrechnung, self.abr) if abr else (MietBKMieterabrechnung, self.m1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            QuerySet(modell).filter(pk=filt.pk).update(**aenderung)         # am Python-Guard vorbei: es zaehlt die Datenbank

    def bk_ss(self, mietvertrag=None, **kw):
        mietvertrag = mietvertrag or self.v1
        daten = dict(
            objekt=self.objekt, mietvertrag=mietvertrag, personenkonto=self.m1.personenkonto,
            typ='bk_abrechnung', periode=date(2028, 1, 1), leistung_von=date(2028, 1, 15), leistung_bis=date(2028, 1, 15), tage_anteil=0, tage_monat=31,
            faellig_am=date(2028, 2, 14), opos_nr=naechste_opos_nr(self.objekt), umsatzsteuer_option=True, ust_satz=D('19.00'), objekt_ust_pflichtig=True,
            versteuerung_objekt='soll', buchungsmethode='soll', kaltmiete_monat=D('0.00'), nk_monat=D('0.00'), summe_netto=D('200.00'), summe_ust=D('38.00'),
            summe_brutto=D('238.00'), erstellt_von=self.user,
        )
        daten.update(kw)
        return MietSollstellung.objects.create(**daten)

    def gutschrift(self, betrag='119.00'):
        pk = self.m1.personenkonto
        # Kopfbuchung im WJ 2028 gibt es hier nicht (nur WJ 2027): eine Kopfbuchung im WJ 2027 genuegt fuer den Constraint-Test
        kopf = Buchung.objects.create(
            objekt=self.objekt, buchungsart=Buchungsart.objects.get(nr='018'), betrag=D('100.00'), soll_konto=self.konto('41610'), haben_konto=None,
            personenkonto=pk, buchungsdatum=date(2027, 12, 20), wirtschaftsjahr=self.wj, status='festgeschrieben', belegnr='MZ-2027-000099',
            erstellt_von=self.user,
        )
        return MietZahlung.objects.create(
            objekt=self.objekt, personenkonto=pk, mietvertrag=self.v1, buchung=kopf, betrag=D(betrag), zahlungsdatum=date(2027, 12, 20),
            quelle='bk_erstattung', erstellt_von=self.user,
        )


class AbrechnungChecksTest(ModellBasis):

    def test_fristausnahme_nur_komplett(self):
        self.verletzt(dict(frist_ausnahme_begruendung='Grund ohne Person'), abr=True)
        self.verletzt(dict(frist_ausnahme_von=self.user), abr=True)
        self.verletzt(dict(frist_ausnahme_am=timezone.now()), abr=True)
        self.verletzt(dict(frist_ausnahme_begruendung='kurz', frist_ausnahme_von=self.user, frist_ausnahme_am=timezone.now()), abr=True)    # < 10 Zeichen
        self.verletzt(dict(frist_ausnahme_begruendung='', frist_ausnahme_von=self.user, frist_ausnahme_am=timezone.now()), abr=True)
        QuerySet(MietBKAbrechnung).filter(pk=self.abr.pk).update(
            frist_ausnahme_begruendung='Zugang nachweislich verspaetet', frist_ausnahme_von=self.user, frist_ausnahme_am=timezone.now())
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.frist_ausnahme_von_id, self.user.pk)

    def test_verbucht_und_versendet_brauchen_abrechnungsdatum(self):
        for status in ('verbucht', 'versendet'):
            self.verletzt(dict(status=status, verbucht_am=timezone.now()), abr=True)
        QuerySet(MietBKAbrechnung).filter(pk=self.abr.pk).update(status='verbucht', verbucht_am=timezone.now(), abrechnungsdatum=date(2028, 1, 15))

    def test_storniert_braucht_storniert_am_ersetzt_nicht_das_abrechnungsdatum(self):
        self.verletzt(dict(status='storniert'), abr=True)
        QuerySet(MietBKAbrechnung).filter(pk=self.abr.pk).update(status='ersetzt', verbucht_am=timezone.now())
        QuerySet(MietBKAbrechnung).filter(pk=self.abr.pk).update(status='storniert', storniert_am=timezone.now())

    def test_neue_felder_sind_optional_und_user_ist_geschuetzt(self):
        self.assertEqual((self.abr.frist_ausnahme_von_id, self.abr.frist_ausnahme_am, self.abr.frist_ausnahme_begruendung), (None, None, ''))
        self.assertEqual(MietBKAbrechnung._meta.get_field('frist_ausnahme_von').remote_field.on_delete.__name__, 'PROTECT')


class MieterabrechnungChecksTest(ModellBasis):

    def test_ausgangslage_version_1(self):
        for m in (self.m1, self.m2):
            self.assertEqual(m.buchung_netto, m.ergebnis_netto)
            self.assertEqual(m.buchung_ust, m.ergebnis_ust)
            self.assertEqual(m.buchung_brutto, m.ergebnis_brutto)
            self.assertEqual((m.vorher_verbucht_netto, m.vorher_verbucht_ust, m.vorher_verbucht_brutto), (D('0.00'),) * 3)

    def test_brutto_gleich_netto_plus_ust(self):
        self.verletzt(dict(vorher_verbucht_brutto=D('1.00')))
        self.verletzt(dict(buchung_brutto=D('239.00')))

    def test_differenzverfahren_je_betragsart(self):
        self.verletzt(dict(buchung_netto=D('199.00'), buchung_brutto=D('237.00')))                   # Summe stimmt, Differenz nicht
        self.verletzt(dict(buchung_netto=D('201.00'), buchung_ust=D('37.00')))                       # Brutto 238 stimmt, aber netto/ust einzeln nicht
        QuerySet(MietBKMieterabrechnung).filter(pk=self.m1.pk).update(
            vorher_verbucht_netto=D('150.00'), vorher_verbucht_ust=D('28.50'), vorher_verbucht_brutto=D('178.50'),
            buchung_netto=D('50.00'), buchung_ust=D('9.50'), buchung_brutto=D('59.50'),
        )

    def test_steuerfrei_nie_ust_auch_nicht_im_differenzverfahren(self):
        pk = self.m2.pk
        self.assertFalse(self.m2.umsatzsteuer_option)
        for aenderung in (dict(vorher_verbucht_ust=D('1.00'), vorher_verbucht_brutto=D('1.00'), buchung_ust=D('-1.00'), buchung_brutto=self.m2.buchung_brutto - 1),
                          dict(buchung_ust=D('1.00'), buchung_brutto=self.m2.buchung_brutto + 1)):
            with self.assertRaises(IntegrityError), transaction.atomic():
                QuerySet(MietBKMieterabrechnung).filter(pk=pk).update(**aenderung)

    def test_sollstellung_und_gutschrift_nie_beides(self):
        ss, z = self.bk_ss(), self.gutschrift()
        with self.assertRaises(IntegrityError), transaction.atomic():
            QuerySet(MietBKMieterabrechnung).filter(pk=self.m1.pk).update(sollstellung=ss, gutschrift=z, buchung_brutto=D('238.00'))

    def test_sollstellung_nur_bei_positivem_betrag(self):
        ss = self.bk_ss()
        QuerySet(MietBKMieterabrechnung).filter(pk=self.m1.pk).update(sollstellung=ss)                # buchung_brutto 238 > 0: ok
        self.assertEqual(MietBKMieterabrechnung.objects.get(pk=self.m1.pk).sollstellung_id, ss.pk)
        ss2 = self.bk_ss(self.v2, personenkonto=self.m2.personenkonto, periode=date(2028, 2, 1), summe_netto=D('1.00'), summe_ust=D('0.00'), summe_brutto=D('1.00'),
                         umsatzsteuer_option=False)
        QuerySet(MietBKMieterabrechnung).filter(pk=self.m2.pk).update(buchung_netto=D('0.00'), ergebnis_netto=D('0.00'), kosten_netto=D('0.00'), kosten_brutto=D('0.00'),
                                                                      ergebnis_brutto=D('0.00'), buchung_brutto=D('0.00'))
        with self.assertRaises(IntegrityError), transaction.atomic():
            QuerySet(MietBKMieterabrechnung).filter(pk=self.m2.pk).update(sollstellung=ss2)           # buchung_brutto 0

    def test_gutschrift_nur_bei_negativem_betrag(self):
        z = self.gutschrift()
        with self.assertRaises(IntegrityError), transaction.atomic():
            QuerySet(MietBKMieterabrechnung).filter(pk=self.m1.pk).update(gutschrift=z)                # buchung_brutto +238
        QuerySet(MietBKMieterabrechnung).filter(pk=self.m1.pk).update(
            ergebnis_netto=D('-100.00'), ergebnis_ust=D('-19.00'), ergebnis_brutto=D('-119.00'),
            buchung_netto=D('-100.00'), buchung_ust=D('-19.00'), buchung_brutto=D('-119.00'), gutschrift=z,
        )
        m = MietBKMieterabrechnung.objects.get(pk=self.m1.pk)
        self.assertEqual(m.gutschrift_id, z.pk)

    def test_ein_beleg_gehoert_hoechstens_einer_mieterabrechnung(self):
        ss = self.bk_ss()
        QuerySet(MietBKMieterabrechnung).filter(pk=self.m1.pk).update(sollstellung=ss)
        with self.assertRaises(IntegrityError), transaction.atomic():
            QuerySet(MietBKMieterabrechnung).filter(pk=self.m2.pk).update(sollstellung=ss)
        z = self.gutschrift()
        QuerySet(MietBKMieterabrechnung).filter(pk=self.m1.pk).update(
            ergebnis_netto=D('-100.00'), ergebnis_ust=D('-19.00'), ergebnis_brutto=D('-119.00'),
            buchung_netto=D('-100.00'), buchung_ust=D('-19.00'), buchung_brutto=D('-119.00'), sollstellung=None, gutschrift=z)
        with self.assertRaises(IntegrityError), transaction.atomic():
            QuerySet(MietBKMieterabrechnung).filter(pk=self.m2.pk).update(
                ergebnis_netto=D('-119.00'), ergebnis_brutto=D('-119.00'), kosten_netto=D('-119.00'), kosten_brutto=D('-119.00'),
                buchung_netto=D('-119.00'), buchung_brutto=D('-119.00'), gutschrift=z)

    def test_related_names(self):
        ss, z = self.bk_ss(), self.gutschrift()
        QuerySet(MietBKMieterabrechnung).filter(pk=self.m1.pk).update(sollstellung=ss)
        self.assertEqual([m.pk for m in ss.bk_mieterabrechnungen.all()], [self.m1.pk])
        self.assertEqual(list(z.bk_mieterabrechnungen_gs.all()), [])


class BuchungsstatusTest(ModellBasis):

    def frisch(self, m=None):
        return MietBKMieterabrechnung.objects.get(pk=(m or self.m1).pk)

    def test_offen_solange_nicht_verbucht(self):
        for status in ('entwurf', 'berechnet', 'geprueft'):
            self.setze_status(self.abr, status)
            self.assertEqual(self.frisch().buchungsstatus, 'offen', status)

    def test_keine_wenn_nichts_zu_buchen_ist(self):
        QuerySet(MietBKMieterabrechnung).filter(pk=self.m1.pk).update(
            ergebnis_netto=D('0.00'), ergebnis_ust=D('0.00'), ergebnis_brutto=D('0.00'), buchung_netto=D('0.00'), buchung_ust=D('0.00'), buchung_brutto=D('0.00'))
        self.assertEqual(self.frisch().buchungsstatus, 'keine')                          # auch im Status 'berechnet'

    def test_keine_wenn_verbucht_ohne_beleg(self):
        for status in ('verbucht', 'versendet', 'ersetzt'):
            self.setze_fest(self.abr, status)
            self.assertEqual(self.frisch().buchungsstatus, 'keine', status)

    def test_nachzahlung_und_storno(self):
        ss = self.bk_ss()
        QuerySet(MietBKMieterabrechnung).filter(pk=self.m1.pk).update(sollstellung=ss)
        self.setze_fest(self.abr, 'verbucht')
        self.assertEqual(self.frisch().buchungsstatus, 'nachzahlung')
        self.setze_fest(self.abr, 'ersetzt')
        self.assertEqual(self.frisch().buchungsstatus, 'nachzahlung')                    # die Buchung der ersetzten Version gilt weiter
        MietSollstellung.objects.filter(pk=ss.pk).update(storniert_am=timezone.now())
        self.assertEqual(self.frisch().buchungsstatus, 'storniert')

    def test_erstattung_und_storno(self):
        z = self.gutschrift()
        QuerySet(MietBKMieterabrechnung).filter(pk=self.m1.pk).update(
            ergebnis_netto=D('-100.00'), ergebnis_ust=D('-19.00'), ergebnis_brutto=D('-119.00'),
            buchung_netto=D('-100.00'), buchung_ust=D('-19.00'), buchung_brutto=D('-119.00'), gutschrift=z)
        self.setze_fest(self.abr, 'verbucht')
        self.assertEqual(self.frisch().buchungsstatus, 'erstattung')
        MietZahlung.objects.filter(pk=z.pk).update(status='storniert')
        self.assertEqual(self.frisch().buchungsstatus, 'storniert')

    def test_kopf_storniert_ist_storniert(self):
        self.setze_fest(self.abr, 'storniert')
        self.assertEqual(self.frisch().buchungsstatus, 'storniert')
