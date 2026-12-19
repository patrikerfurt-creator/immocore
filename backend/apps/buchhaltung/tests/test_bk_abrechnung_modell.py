"""Phase 6b-1: Modelle der BK-Abrechnung - Constraints, Unveraenderlichkeit ab 'verbucht' (Service-Guard, Model-Guards), Hook ``ist_in_bk_abrechnung``."""
from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.buchhaltung.models import (
    MietBKAbrechnung, MietBKKostenposition, MietBKMieterabrechnung, MietBKMieterposition, MietBKNutzungsabschnitt,
)
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.tests.bk_abrechnung_basis import AbrBasis, BIS, D, VON, fest_felder, roh_abrechnungen
from apps.personen.models import MietvertragPersonen
from apps.personen.services import bk_vertrag, mietvertrag_personen


class ModellBasis(AbrBasis):

    def kopf(self, von=VON, bis=BIS, **kw):
        kw.setdefault('status', 'entwurf')
        return MietBKAbrechnung.objects.create(
            objekt=self.objekt, wirtschaftsjahr=self.wj, zeitraum_von=von, zeitraum_bis=bis, frist_bis=date(2028, 12, 31), erstellt_von=self.user, **kw,
        )

    def position(self, abr, **kw):
        daten = dict(abrechnung=abr, kostenart=self.art('hauswart'), bezeichnung='x', quelle='buchungen', betrag_netto=D('100'), ust_beleg=D('19'),
                     betrag_brutto=D('119'))
        daten.update(kw)
        return MietBKKostenposition.objects.create(**daten)

    def fest(self, abr, status='verbucht'):
        """Setzt den Status direkt in der Datenbank (Setup am Guard vorbei)."""
        roh_abrechnungen().filter(pk=abr.pk).update(status=status, **fest_felder(status))
        abr.refresh_from_db()
        return abr

    def verletzt(self, erzeuge):
        with self.assertRaises(IntegrityError), transaction.atomic():
            erzeuge()


class AbrechnungConstraintTest(ModellBasis):

    def test_status_nur_aus_liste(self):
        self.verletzt(lambda: self.kopf(status='irgendwas'))

    def test_bis_nicht_vor_von(self):
        self.verletzt(lambda: self.kopf(von=date(2027, 6, 1), bis=date(2027, 5, 31)))

    def test_version_mindestens_1(self):
        self.verletzt(lambda: self.kopf(version=0))

    def test_hoechstens_eine_aktive_je_objekt_und_beginn(self):
        self.kopf()
        self.verletzt(lambda: self.kopf(status='berechnet'))

    def test_stornierte_und_ersetzte_zaehlen_nicht_als_aktiv(self):
        self.kopf(status='storniert', storniert_am=timezone.now())
        self.kopf(status='ersetzt')
        self.kopf()                                   # aktive daneben ist erlaubt
        self.assertEqual(MietBKAbrechnung.objects.count(), 3)

    def test_anderer_beginn_oder_objekt_ist_erlaubt(self):
        self.kopf()
        self.kopf(von=date(2027, 7, 1))
        anderes = self.objekt.__class__.objects.create(
            bezeichnung='Anderes', objektnummer='990699', objekt_typ='ZH', strasse='S', plz='1', ort='O', verwaltung_seit=date(2020, 1, 1))
        MietBKAbrechnung.objects.create(objekt=anderes, wirtschaftsjahr=self.wj, zeitraum_von=VON, zeitraum_bis=BIS, frist_bis=date(2028, 12, 31),
                                        erstellt_von=self.user)

    def test_verbucht_und_versendet_brauchen_verbucht_am(self):
        for status in ('verbucht', 'versendet'):
            self.verletzt(lambda s=status: self.kopf(von=date(2027, 1, 1 if s == 'verbucht' else 2), status=s, abrechnungsdatum=date(2028, 1, 15)))
        self.kopf(status='verbucht', verbucht_am=timezone.now(), abrechnungsdatum=date(2028, 1, 15))

    def test_storniert_ohne_verbucht_am_ist_erlaubt(self):
        self.kopf(status='storniert', storniert_am=timezone.now())


class KostenpositionConstraintTest(ModellBasis):

    def setUp(self):
        super().setUp()
        self.abr = self.kopf()

    def test_brutto_gleich_netto_plus_ust(self):
        self.position(self.abr)
        self.verletzt(lambda: self.position(self.abr, betrag_brutto=D('120')))

    def test_manuell_und_extern_brauchen_begruendung_ab_10_zeichen(self):
        for quelle in ('manuell', 'extern_heizkosten', 'weg_abrechnung'):
            self.verletzt(lambda q=quelle: self.position(self.abr, quelle=q, begruendung='zu kurz'))
            self.position(self.abr, quelle=quelle, begruendung='zehn Zeichen!')

    def test_buchungen_brauchen_keine_begruendung(self):
        self.position(self.abr, quelle='buchungen', begruendung='')

    def test_quelle_und_schluessel_nur_aus_liste(self):
        self.verletzt(lambda: self.position(self.abr, quelle='geraten', begruendung='mindestens zehn'))
        self.verletzt(lambda: self.position(self.abr, schluessel='geraten'))

    def test_negative_betraege_erlaubt(self):
        self.position(self.abr, betrag_netto=D('-100'), ust_beleg=D('-19'), betrag_brutto=D('-119'))


class NutzungsabschnittConstraintTest(ModellBasis):

    def setUp(self):
        super().setUp()
        self.abr = self.kopf()
        self.v = self.vertrag(self.e1)

    def abschnitt(self, **kw):
        daten = dict(abrechnung=self.abr, einheit=self.e1, mietvertrag=self.v, leerstand=False, von=date(2027, 1, 1), bis=date(2027, 1, 31), tage=31, personen=2)
        daten.update(kw)
        return MietBKNutzungsabschnitt.objects.create(**daten)

    def test_gueltige_abschnitte(self):
        self.abschnitt()
        self.abschnitt(mietvertrag=None, leerstand=True, von=date(2027, 2, 1), bis=date(2027, 2, 28), tage=28)

    def test_leerstand_genau_dann_wenn_kein_vertrag(self):
        self.verletzt(lambda: self.abschnitt(leerstand=True))                       # Leerstand mit Vertrag
        self.verletzt(lambda: self.abschnitt(mietvertrag=None, leerstand=False))    # Vertrag fehlt ohne Leerstand

    def test_bis_nicht_vor_von_und_tage_positiv(self):
        self.verletzt(lambda: self.abschnitt(von=date(2027, 2, 1), bis=date(2027, 1, 31)))
        self.verletzt(lambda: self.abschnitt(tage=0))


class MieterabrechnungConstraintTest(ModellBasis):

    def setUp(self):
        super().setUp()
        self.abr = self.kopf()
        self.v = self.vertrag(self.e1)

    def mabr(self, abr=None, vertrag=None, **kw):
        daten = dict(abrechnung=abr or self.abr, mietvertrag=vertrag or self.v, von=date(2027, 1, 1), bis=date(2027, 12, 31), tage=365,
                     umsatzsteuer_option=True)
        daten.update(kw)
        # 6c-1: Version 1 bucht das ganze Ergebnis (Check ``ck_miet_bk_mabr_buchung_differenz``)
        daten.setdefault('buchung_netto', daten.get('ergebnis_netto', D('0.00')))
        daten.setdefault('buchung_ust', daten.get('ergebnis_ust', D('0.00')))
        daten.setdefault('buchung_brutto', daten.get('ergebnis_brutto', D('0.00')))
        return MietBKMieterabrechnung.objects.create(**daten)

    def test_standard_ist_gueltig(self):
        self.mabr()

    def test_kosten_brutto_gleich_netto_plus_ust(self):
        self.verletzt(lambda: self.mabr(kosten_netto=D('100'), kosten_ust=D('19'), kosten_brutto=D('120')))
        self.mabr(kosten_netto=D('100'), kosten_ust=D('19'), kosten_brutto=D('119'))

    def test_ergebnis_brutto_gleich_netto_plus_ust(self):
        self.verletzt(lambda: self.mabr(ergebnis_netto=D('100'), ergebnis_ust=D('19'), ergebnis_brutto=D('118')))

    def test_steuerfreier_vertrag_hat_nie_ust(self):
        self.verletzt(lambda: self.mabr(umsatzsteuer_option=False, kosten_netto=D('100'), kosten_ust=D('19'), kosten_brutto=D('119'),
                                        ergebnis_netto=D('119'), ergebnis_brutto=D('119')))
        self.verletzt(lambda: self.mabr(umsatzsteuer_option=False, kosten_netto=D('81'), kosten_brutto=D('81'),
                                        ergebnis_netto=D('81'), ergebnis_ust=D('19'), ergebnis_brutto=D('100')))
        self.mabr(umsatzsteuer_option=False, kosten_netto=D('119'), kosten_brutto=D('119'), ergebnis_netto=D('119'), ergebnis_brutto=D('119'))

    def test_steuerfreies_ergebnis_ist_kosten_brutto_minus_alle_vorauszahlungen(self):
        """W2: Kosten brutto - (VZ netto + VZ USt + Altsystem netto + Altsystem USt); steuerpflichtig ist davon unberuehrt."""
        self.verletzt(lambda: self.mabr(umsatzsteuer_option=False, kosten_netto=D('1000'), kosten_brutto=D('1000'), vz_soll_netto=D('800'),
                                        vz_soll_ust=D('152'), ergebnis_netto=D('200'), ergebnis_brutto=D('200')))
        self.mabr(umsatzsteuer_option=False, kosten_netto=D('1000'), kosten_brutto=D('1000'), vz_soll_netto=D('800'), vz_soll_ust=D('152'),
                  vz_altsystem_netto=D('10'), vz_altsystem_ust=D('1.9'), vz_altsystem_begruendung='Altsystem laut Mieterkonto',
                  ergebnis_netto=D('36.10'), ergebnis_brutto=D('36.10'))
        self.mabr(abr=self.kopf(von=date(2028, 1, 1), bis=date(2028, 12, 31)), umsatzsteuer_option=True, kosten_netto=D('1000'), kosten_ust=D('190'),
                  kosten_brutto=D('1190'), vz_soll_netto=D('800'), vz_soll_ust=D('152'), ergebnis_netto=D('200'), ergebnis_ust=D('38'), ergebnis_brutto=D('238'))

    def test_eine_mieterabrechnung_je_abrechnung_und_vertrag(self):
        self.mabr()
        self.verletzt(lambda: self.mabr())

    def test_dieselbe_person_in_anderer_abrechnung_ist_erlaubt(self):
        self.mabr()
        andere = self.kopf(von=date(2028, 1, 1), bis=date(2028, 12, 31))
        self.mabr(abr=andere)

    def test_altsystem_vorauszahlung_nur_mit_begruendung(self):
        self.verletzt(lambda: self.mabr(vz_altsystem_netto=D('50'), vz_altsystem_begruendung='kurz'))
        self.mabr(vz_altsystem_netto=D('50'), vz_altsystem_begruendung='Vorauszahlungen im Altsystem gebucht')

    def test_mieterposition_eine_je_kostenposition(self):
        m = self.mabr()
        kp = self.position_fuer(self.abr)
        MietBKMieterposition.objects.create(mieterabrechnung=m, kostenposition=kp)
        self.verletzt(lambda: MietBKMieterposition.objects.create(mieterabrechnung=m, kostenposition=kp))

    def position_fuer(self, abr):
        return MietBKKostenposition.objects.create(abrechnung=abr, kostenart=self.art('hauswart'), bezeichnung='x', quelle='buchungen',
                                                   betrag_netto=D('1'), betrag_brutto=D('1'))


class UnveraenderlichkeitTest(ModellBasis):
    """Ab Status 'verbucht' darf nichts mehr geaendert werden (Service-Guard + Model-/QuerySet-Guards)."""

    def setUp(self):
        super().setUp()
        self.abr = self.kopf()
        self.pos = self.position(self.abr)
        self.v = self.vertrag(self.e1)
        self.nabs = MietBKNutzungsabschnitt.objects.create(abrechnung=self.abr, einheit=self.e1, mietvertrag=self.v, von=VON, bis=BIS, tage=365)
        self.mabr = MietBKMieterabrechnung.objects.create(abrechnung=self.abr, mietvertrag=self.v, von=VON, bis=BIS, tage=365)
        self.mpos = MietBKMieterposition.objects.create(mieterabrechnung=self.mabr, kostenposition=self.pos)

    def test_guard_je_status(self):
        for status in ('entwurf', 'berechnet', 'geprueft'):
            roh_abrechnungen().filter(pk=self.abr.pk).update(status=status)
            service.pruefe_bk_aenderbar(self.abr)                      # kein Fehler
            service.pruefe_bk_aenderbar(self.abr.pk)
        for status in ('verbucht', 'versendet', 'storniert', 'ersetzt'):
            self.setze_status(self.abr, status)
            with self.assertRaises(service.BKAbrechnungKonflikt):
                service.pruefe_bk_aenderbar(self.abr)

    def test_guard_liest_den_status_frisch_aus_der_datenbank(self):
        veraltet = MietBKAbrechnung.objects.get(pk=self.abr.pk)         # Objekt mit Status 'entwurf'
        self.fest(self.abr)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.pruefe_bk_aenderbar(veraltet)

    def test_kinder_save_und_delete_gesperrt(self):
        self.fest(self.abr)
        self.mabr.kosten_netto = D('1.00')           # 6c-1: die Mieterabrechnung folgt der Whitelist (ein unveraendertes Speichern ist kein Eingriff)
        for objekt in (self.pos, self.nabs, self.mabr, self.mpos):
            with self.assertRaises(service.BKAbrechnungKonflikt):
                objekt.save()
            with self.assertRaises(service.BKAbrechnungKonflikt):
                objekt.delete()

    def test_kinder_neuanlage_gesperrt(self):
        self.fest(self.abr)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.position(self.abr)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKNutzungsabschnitt.objects.create(abrechnung=self.abr, einheit=self.e2, leerstand=True, von=VON, bis=BIS, tage=365)

    def test_queryset_update_delete_bulk_create_gesperrt(self):
        self.fest(self.abr)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKKostenposition.objects.filter(pk=self.pos.pk).update(bezeichnung='neu')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKKostenposition.objects.filter(abrechnung=self.abr).delete()
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKMieterposition.objects.filter(pk=self.mpos.pk).update(tage=3)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKMieterposition.objects.filter(pk=self.mpos.pk).delete()
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKNutzungsabschnitt.objects.bulk_create([MietBKNutzungsabschnitt(abrechnung=self.abr, einheit=self.e2, leerstand=True, von=VON, bis=BIS, tage=365)])
        self.pos.refresh_from_db()
        self.assertEqual(self.pos.bezeichnung, 'x')
        self.assertTrue(MietBKMieterposition.objects.filter(pk=self.mpos.pk).exists())

    def test_vor_verbucht_ist_alles_aenderbar(self):
        self.pos.bezeichnung = 'neu'
        self.pos.save()
        MietBKKostenposition.objects.filter(pk=self.pos.pk).update(bezeichnung='noch neuer')
        self.mpos.delete()
        self.nabs.delete()

    def test_kopf_inhalt_nach_verbucht_gesperrt(self):
        self.fest(self.abr)
        for feld, wert in (('zeitraum_von', date(2027, 2, 1)), ('summe_kosten', D('5')), ('kostenbasis_hash', 'x'), ('frist_bis', date(2030, 1, 1)),
                           ('abrechnungsdatum', date(2028, 1, 1)), ('version', 2)):
            kopf = MietBKAbrechnung.objects.get(pk=self.abr.pk)
            setattr(kopf, feld, wert)
            with self.assertRaises(service.BKAbrechnungKonflikt, msg=feld):
                kopf.save()

    def test_kopf_statusuebergaenge_nach_verbucht(self):
        self.fest(self.abr)
        kopf = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        kopf.status = 'entwurf'
        with self.assertRaises(service.BKAbrechnungKonflikt):
            kopf.save()                                                # kein Zurueck
        kopf = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        kopf.status, kopf.versendet_am, kopf.versendet_von = 'versendet', timezone.now(), self.user
        kopf.save()                                                    # verbucht -> versendet
        kopf = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        kopf.status, kopf.storniert_am, kopf.storniert_von, kopf.storno_grund = 'storniert', timezone.now(), self.user, 'Fehler'
        kopf.save()                                                    # versendet -> storniert
        kopf = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        kopf.status = 'versendet'
        with self.assertRaises(service.BKAbrechnungKonflikt):
            kopf.save()                                                # storniert ist endgueltig
        kopf = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        kopf.storno_grund = 'anders'
        with self.assertRaises(service.BKAbrechnungKonflikt):
            kopf.save()

    def test_kopf_verbucht_zu_ersetzt_erlaubt_sonst_nicht(self):
        self.fest(self.abr)
        kopf = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        kopf.status = 'geprueft'
        with self.assertRaises(service.BKAbrechnungKonflikt):
            kopf.save()
        kopf = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        kopf.status = 'ersetzt'
        kopf.save()

    def test_kopf_loeschen_nur_im_entwurf(self):
        for status in ('berechnet', 'geprueft', 'verbucht', 'storniert'):
            roh_abrechnungen().filter(pk=self.abr.pk).update(status=status, verbucht_am=timezone.now(), **{k: v for k, v in fest_felder(status).items() if k != 'verbucht_am'})
            kopf = MietBKAbrechnung.objects.get(pk=self.abr.pk)
            with self.assertRaises(service.BKAbrechnungKonflikt):
                kopf.delete()
        roh_abrechnungen().filter(pk=self.abr.pk).update(status='entwurf')
        self.mpos.delete()
        MietBKAbrechnung.objects.get(pk=self.abr.pk).delete()
        self.assertFalse(MietBKKostenposition.objects.filter(pk=self.pos.pk).exists())     # Cascade
        self.assertFalse(MietBKNutzungsabschnitt.objects.filter(pk=self.nabs.pk).exists())

    def test_service_operationen_nach_verbucht_gesperrt(self):
        self.fest(self.abr)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.ermittle_kosten(self.abr, self.user)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.speichere_nutzungsabschnitte(self.abr)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.lege_kostenposition_manuell_an(self.abr, self.art('hauswart'), '', 'x', '10', '0', 'flaeche', 'Begründung genug', 'manuell', self.user)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.loesche_kostenposition(self.abr, self.pos.pk)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.loesche_abrechnung(self.abr)
        self.assertTrue(MietBKKostenposition.objects.filter(pk=self.pos.pk).exists())

    def test_geprueft_sperrt_kostenaenderungen_im_service_aber_nicht_das_modell(self):
        roh_abrechnungen().filter(pk=self.abr.pk).update(status='geprueft')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.loesche_kostenposition(self.abr, self.pos.pk)


class HookIstInBkAbrechnungTest(ModellBasis):
    """Echte Pruefung ohne Mock: der Vertrag steht in einer nicht stornierten/ersetzten Mieterabrechnung."""

    def setUp(self):
        super().setUp()
        self.v = self.vertrag(self.e1, bk_umlage_modell='abrechnung')
        self.abr = self.kopf()

    def mabr(self, abr=None):
        return MietBKMieterabrechnung.objects.create(abrechnung=abr or self.abr, mietvertrag=self.v, von=VON, bis=BIS, tage=365)

    def test_ohne_mieterabrechnung_false(self):
        self.assertFalse(bk_vertrag.ist_in_bk_abrechnung(self.v))

    def test_nutzungsabschnitt_allein_sperrt_nicht(self):
        MietBKNutzungsabschnitt.objects.create(abrechnung=self.abr, einheit=self.e1, mietvertrag=self.v, von=VON, bis=BIS, tage=365)
        self.assertFalse(bk_vertrag.ist_in_bk_abrechnung(self.v))

    def test_mit_mieterabrechnung_je_aktivem_status_true(self):
        self.mabr()
        for status in ('entwurf', 'berechnet', 'geprueft', 'verbucht', 'versendet'):
            roh_abrechnungen().filter(pk=self.abr.pk).update(status=status, verbucht_am=timezone.now(), **{k: v for k, v in fest_felder(status).items() if k != 'verbucht_am'})
            self.assertTrue(bk_vertrag.ist_in_bk_abrechnung(self.v), status)

    def test_storniert_und_ersetzt_geben_den_vertrag_frei(self):
        self.mabr()
        for status in ('storniert', 'ersetzt'):
            roh_abrechnungen().filter(pk=self.abr.pk).update(status=status, **fest_felder(status))
            self.assertFalse(bk_vertrag.ist_in_bk_abrechnung(self.v), status)

    def test_anderer_vertrag_bleibt_frei(self):
        self.mabr()
        anderer = self.vertrag(self.e2, bk_umlage_modell='abrechnung')
        self.assertFalse(bk_vertrag.ist_in_bk_abrechnung(anderer))

    def test_nicht_gespeicherter_vertrag_false(self):
        self.assertFalse(bk_vertrag.ist_in_bk_abrechnung(type(self.v)(einheit=self.e1)))

    def test_vertragsfelder_sind_in_abrechnung_gesperrt_ohne_mock(self):
        vertrag = type(self.v).objects.get(pk=self.v.pk)
        vertrag.bk_umlage_modell = 'pauschale'
        self.assertEqual(bk_vertrag.bk_sperrfehler(vertrag), {})          # noch keine Abrechnung
        self.mabr()
        vertrag.bk_umlage_modell = 'pauschale'
        self.assertEqual(set(bk_vertrag.bk_sperrfehler(vertrag)), {'bk_umlage_modell'})
        with self.assertRaises(ValidationError) as ctx:
            vertrag.clean()
        self.assertIn('bk_umlage_modell', ctx.exception.message_dict)
        vertrag = type(self.v).objects.get(pk=self.v.pk)
        vertrag.mietverhaeltnis_art = 'gewerbe'
        self.assertEqual(set(bk_vertrag.bk_sperrfehler(vertrag)), {'mietverhaeltnis_art'})

    def test_kostenarten_gesperrt_ohne_mock(self):
        self.mabr()
        self.assertTrue(bk_vertrag.bk_kostenarten_sperrfehler(self.v, [self.art('hauswart')]))
        self.assertEqual(bk_vertrag.bk_kostenarten_sperrfehler(self.v, []), '')       # keine Aenderung

    def test_personenzahl_historie_gesperrt_ohne_mock(self):
        eintrag = mietvertrag_personen.personenzahl_eintrag_anlegen(self.v, date(2027, 1, 1), 2)
        self.mabr()
        with self.assertRaises(ValidationError):
            mietvertrag_personen.personenzahl_eintrag_anlegen(self.v, date(2027, 6, 1), 3)
        with self.assertRaises(ValidationError):
            mietvertrag_personen.personenzahl_eintrag_loeschen(eintrag)
        self.assertEqual(MietvertragPersonen.objects.filter(vertrag=self.v).count(), 1)
        roh_abrechnungen().filter(pk=self.abr.pk).update(status='storniert', **fest_felder('storniert'))
        mietvertrag_personen.personenzahl_eintrag_anlegen(self.v, date(2027, 6, 1), 3)
