"""Architekten-Review 6b: Zeitraum auf Monatsgrenzen (W3), Constraints/Versionsstruktur (W4), Sammel-Schreibpfade am Kopf (W5), Abschnitte aus der
Berechnung (W7), Zuruecksetzen (NEU) und Mietvertrag-Status (NIT)."""
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from django.utils import timezone

from apps.buchhaltung.models import MietBKAbrechnung, MietBKKostenposition, MietBKMieterabrechnung, MietBKNutzungsabschnitt
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_vorauszahlung_service as vz
from apps.buchhaltung.services.bk_nutzungsabschnitt_service import ermittle_nutzungsabschnitte
from apps.buchhaltung.tests.bk_abrechnung_basis import AbrBasis, BIS, D, VON
from apps.buchhaltung.tests.bk_berechnung_basis import BerechnungsBasis
from apps.personen.models import Mietvertrag
from apps.personen.services.bk_vertrag import ist_in_bk_abrechnung

BASIS = '/api/v1'


class RohBasis(AbrBasis):

    def roh(self, status='entwurf', von=VON, bis=BIS, **kw):
        """Kopf direkt anlegen (am Service vorbei); feste Status brauchen ``verbucht_am``."""
        if status in ('verbucht', 'versendet', 'storniert', 'ersetzt'):
            kw.setdefault('verbucht_am', timezone.now())
        return MietBKAbrechnung.objects.create(
            objekt=self.objekt, wirtschaftsjahr=self.wj, zeitraum_von=von, zeitraum_bis=bis, frist_bis=date(2028, 12, 31), erstellt_von=self.user,
            status=status, **kw,
        )


class ZeitraumMonatsgrenzenTest(AbrBasis):
    """W3: von = Monatserster, bis = Monatsletzter (die Vorauszahlungen werden je Monat gestellt)."""

    def test_krummer_beginn_wird_abgelehnt(self):
        with self.assertRaisesMessage(ValidationError, 'Monatsersten'):
            self.abrechnung(date(2027, 1, 15), BIS)

    def test_krummes_ende_wird_abgelehnt(self):
        with self.assertRaisesMessage(ValidationError, 'Monatsletzten'):
            self.abrechnung(VON, date(2027, 12, 30))

    def test_ende_30_im_31er_monat_abgelehnt_aber_30_im_30er_monat_ok(self):
        with self.assertRaises(ValidationError):
            self.abrechnung(date(2027, 1, 1), date(2027, 6, 29))
        abr = self.abrechnung(date(2027, 1, 1), date(2027, 6, 30))
        self.assertEqual(abr.zeitraum_bis, date(2027, 6, 30))

    def test_februar_ende_28_ok(self):
        abr = self.abrechnung(date(2027, 2, 1), date(2027, 2, 28))
        self.assertEqual((abr.zeitraum_von, abr.zeitraum_bis), (date(2027, 2, 1), date(2027, 2, 28)))

    def test_unterjaehriger_zeitraum_an_monatsgrenzen_ok(self):
        abr = self.abrechnung(date(2027, 4, 1), date(2027, 9, 30))
        self.assertEqual(abr.status, 'entwurf')

    def test_ganzes_wirtschaftsjahr_ohne_angabe_bleibt_moeglich(self):
        abr = service.lege_abrechnung_an(self.objekt, None, None, self.user, wirtschaftsjahr=self.wj)
        self.assertEqual((abr.zeitraum_von, abr.zeitraum_bis), (VON, BIS))

    def test_rest_krummer_zeitraum_ist_400(self):
        r = self.client.post(f'{BASIS}/objekte/{self.objekt.pk}/bk-abrechnungen/', {'zeitraum_von': '2027-06-30', 'zeitraum_bis': '2027-12-31'}, format='json')
        self.assertEqual(r.status_code, 400, r.data)
        self.assertIn('Monatsersten', r.data['error'])
        self.assertEqual(MietBKAbrechnung.objects.count(), 0)


class VersionsConstraintsTest(RohBasis):
    """W4: je (Objekt, Zeitraumbeginn) eine offene und eine feste Abrechnung; eine Version wird hoechstens einmal ersetzt."""

    def test_zwei_offene_je_zeitraumbeginn_unmoeglich(self):
        self.roh('entwurf')
        for status in ('entwurf', 'berechnet', 'geprueft'):
            with self.assertRaises(IntegrityError), transaction.atomic():
                self.roh(status)

    def test_zwei_feste_je_zeitraumbeginn_unmoeglich(self):
        self.roh('verbucht')
        for status in ('verbucht', 'versendet'):
            with self.assertRaises(IntegrityError), transaction.atomic():
                self.roh(status)

    def test_offene_neben_verbuchter_vorversion_moeglich(self):
        """Eine neue Version (6c) entsteht als Entwurf neben der verbuchten, bis sie diese ersetzt."""
        fest = self.roh('verbucht')
        neu = self.roh('entwurf', version=2, ersetzt=fest)
        self.assertEqual((neu.status, neu.ersetzt_id), ('entwurf', fest.pk))

    def test_offene_neben_versendeter_vorversion_moeglich(self):
        self.roh('versendet')
        self.roh('berechnet', version=2)

    def test_stornierte_und_ersetzte_zaehlen_nicht(self):
        self.roh('storniert')
        self.roh('ersetzt', version=2)
        self.roh('entwurf', version=3)
        self.roh('verbucht', version=4)

    def test_ersetzt_nur_einmal(self):
        alt = self.roh('verbucht')
        self.roh('ersetzt', version=2, ersetzt=alt)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.roh('entwurf', version=3, ersetzt=alt)

    def test_andere_zeitraumbeginne_unabhaengig(self):
        self.roh('entwurf', date(2027, 1, 1), date(2027, 6, 30))
        self.roh('entwurf', date(2027, 7, 1), date(2027, 12, 31))

    def test_verbuchen_der_zweiten_festen_scheitert_in_der_datenbank(self):
        self.roh('verbucht')
        zweite = self.roh('entwurf', version=2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietBKAbrechnung.objects.filter(pk=zweite.pk).update(status='verbucht', verbucht_am=timezone.now())

    def test_constraint_namen(self):
        namen = {c.name for c in MietBKAbrechnung._meta.constraints}
        self.assertTrue({'uniq_miet_bk_abr_offen', 'uniq_miet_bk_abr_fest', 'uniq_miet_bk_abr_ersetzt'} <= namen)
        self.assertNotIn('uniq_miet_bk_abr_aktiv', namen)


class KollisionPruefungTest(RohBasis):
    """W4: Ueberlappungspruefung beim Anlegen nach Status getrennt (neue Version neben verbuchter Vorversion erlaubt)."""

    def test_offene_abrechnung_blockiert_anlegen_409(self):
        self.abrechnung()
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.abrechnung()

    def test_verbuchte_abrechnung_blockiert_ohne_ersetzt(self):
        self.roh('verbucht')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.abrechnung()

    def test_ueberlappung_mit_offener_blockiert(self):
        self.roh('berechnet', date(2027, 1, 1), date(2027, 6, 30))
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.abrechnung(date(2027, 4, 1), date(2027, 9, 30))

    def test_ueberlappung_mit_fester_blockiert(self):
        self.roh('versendet', date(2027, 1, 1), date(2027, 6, 30))
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.abrechnung(date(2027, 6, 1), date(2027, 12, 31))

    def test_stornierte_blockiert_nicht(self):
        self.roh('storniert')
        self.assertEqual(self.abrechnung().status, 'entwurf')

    def test_ersetzte_vorversion_ist_keine_kollision(self):
        fest = self.roh('verbucht')
        service._pruefe_kollision(self.objekt, VON, BIS, ersetzt=fest)       # wirft nicht

    def test_ersetzen_trotzdem_blockiert_bei_weiterer_offener_version(self):
        fest = self.roh('verbucht')
        self.roh('entwurf', version=2, ersetzt=fest)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service._pruefe_kollision(self.objekt, VON, BIS, ersetzt=fest)

    def test_ersetzen_blockiert_bei_ueberlappender_anderer_abrechnung(self):
        fest = self.roh('verbucht', date(2027, 1, 1), date(2027, 6, 30))
        self.roh('entwurf', date(2027, 4, 1), date(2027, 9, 30))
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service._pruefe_kollision(self.objekt, date(2027, 1, 1), date(2027, 6, 30), ersetzt=fest)

    def test_ersetzt_braucht_gleichen_zeitraum(self):
        fest = self.roh('verbucht', date(2027, 1, 1), date(2027, 6, 30))
        with self.assertRaises(ValidationError):
            service._pruefe_kollision(self.objekt, date(2027, 1, 1), date(2027, 12, 31), ersetzt=fest)

    def test_ersetzt_nur_verbuchte_oder_versendete(self):
        offen = self.roh('berechnet')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service._pruefe_kollision(self.objekt, VON, BIS, ersetzt=offen)


class KopfQuerySetTest(RohBasis):
    """W5: ``update()``/``delete()`` am Kopf folgen den Regeln von ``save``/``delete``."""

    def update(self, abr, **kw):
        return MietBKAbrechnung.objects.filter(pk=abr.pk).update(**kw)

    def test_update_am_entwurf_und_berechnet_erlaubt(self):
        for status in ('entwurf', 'berechnet'):
            abr = self.roh(status, version={'entwurf': 1, 'berechnet': 2}[status], von=date(2027, 1, 1) if status == 'entwurf' else date(2027, 2, 1),
                           bis=BIS)
            self.assertEqual(self.update(abr, summe_kosten=D('5.00')), 1)

    def test_update_an_verbuchter_abrechnung_verboten(self):
        abr = self.roh('verbucht')
        for felder in ({'summe_kosten': D('5.00')}, {'kostenbasis_hash': 'x'}, {'hinweise': []}, {'zeitraum_bis': date(2027, 11, 30)}):
            with self.assertRaises(service.BKAbrechnungKonflikt):
                self.update(abr, **felder)
        abr.refresh_from_db()
        self.assertEqual(abr.summe_kosten, D('0.00'))

    def test_update_an_festen_status_verboten(self):
        for i, status in enumerate(('versendet', 'storniert', 'ersetzt')):
            abr = self.roh(status, version=i + 1, von=date(2027, 1 + i, 1), bis=BIS)
            with self.assertRaises(service.BKAbrechnungKonflikt):
                self.update(abr, summe_kosten=D('1.00'))

    def test_whitelist_felder_an_verbuchter_erlaubt(self):
        abr = self.roh('verbucht')
        self.assertEqual(self.update(abr, versendet_von=self.user, versendet_am=timezone.now(), status='versendet'), 1)
        abr.refresh_from_db()
        self.assertEqual(abr.status, 'versendet')

    def test_unerlaubter_statuswechsel_an_verbuchter_verboten(self):
        abr = self.roh('verbucht')
        for neu in ('entwurf', 'berechnet', 'geprueft', 'verbucht'):
            with self.assertRaises(service.BKAbrechnungKonflikt):
                self.update(abr, status=neu)

    def test_storno_ueber_update_an_verbuchter_erlaubt(self):
        abr = self.roh('verbucht')
        self.update(abr, status='storniert', storniert_von=self.user, storniert_am=timezone.now(), storno_grund='Fehlbuchung korrigiert')
        abr.refresh_from_db()
        self.assertEqual(abr.status, 'storniert')

    def test_storniert_ist_endgueltig_auch_ueber_whitelist_felder(self):
        abr = self.roh('storniert')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.update(abr, storno_grund='nachtraeglich')

    def test_gemischte_menge_wird_ganz_abgelehnt(self):
        """Eine feste Zeile in der Menge sperrt das ganze Update; auch die offene Zeile bleibt unveraendert."""
        offen = self.roh('entwurf', date(2027, 1, 1), date(2027, 6, 30))
        fest = self.roh('verbucht', date(2027, 7, 1), date(2027, 12, 31))
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKAbrechnung.objects.filter(pk__in=[offen.pk, fest.pk]).update(summe_kosten=D('9.00'))
        offen.refresh_from_db()
        self.assertEqual(offen.summe_kosten, D('0.00'))

    def test_bulk_update_an_fester_zeile_verboten(self):
        abr = self.roh('verbucht')
        abr.summe_kosten = D('7.00')
        with self.assertRaises(service.BKAbrechnungKonflikt), transaction.atomic():
            MietBKAbrechnung.objects.bulk_update([abr], ['summe_kosten'])
        abr.refresh_from_db()
        self.assertEqual(abr.summe_kosten, D('0.00'))

    def test_bulk_update_an_offener_zeile_erlaubt(self):
        abr = self.roh('entwurf')
        abr.summe_kosten = D('7.00')
        MietBKAbrechnung.objects.bulk_update([abr], ['summe_kosten'])
        abr.refresh_from_db()
        self.assertEqual(abr.summe_kosten, D('7.00'))

    def test_save_bleibt_geschuetzt(self):
        abr = self.roh('verbucht')
        abr.summe_kosten = D('3.00')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            abr.save()

    def test_queryset_delete_nur_im_entwurf(self):
        offen = self.roh('entwurf', date(2027, 1, 1), date(2027, 6, 30))
        self.assertEqual(MietBKAbrechnung.objects.filter(pk=offen.pk).delete()[0], 1)
        self.assertFalse(MietBKAbrechnung.objects.filter(pk=offen.pk).exists())

    def test_queryset_delete_verbotene_status(self):
        for i, status in enumerate(('berechnet', 'geprueft', 'verbucht', 'versendet', 'storniert', 'ersetzt')):
            abr = self.roh(status, version=i + 1, von=date(2027, 1 + i, 1), bis=BIS)
            with self.assertRaises(service.BKAbrechnungKonflikt):
                MietBKAbrechnung.objects.filter(pk=abr.pk).delete()
            self.assertTrue(MietBKAbrechnung.objects.filter(pk=abr.pk).exists())

    def test_queryset_delete_gemischte_menge_loescht_nichts(self):
        offen = self.roh('entwurf', date(2027, 1, 1), date(2027, 6, 30))
        fest = self.roh('verbucht', date(2027, 7, 1), date(2027, 12, 31))
        with self.assertRaises(service.BKAbrechnungKonflikt):
            MietBKAbrechnung.objects.all().delete()
        self.assertEqual(MietBKAbrechnung.objects.filter(pk__in=[offen.pk, fest.pk]).count(), 2)

    def test_instanz_delete_bleibt_geschuetzt(self):
        abr = self.roh('berechnet')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            abr.delete()

    def test_erstellt_von_der_kostenposition_ist_protect(self):
        feld = MietBKKostenposition._meta.get_field('erstellt_von')
        self.assertIs(feld.remote_field.on_delete, models.PROTECT)

    def test_benutzer_mit_kostenposition_nicht_loeschbar(self):
        andere = get_user_model().objects.create_user('bk-zweiter', password='x')
        abr = self.abrechnung()
        service.lege_kostenposition_manuell_an(abr, self.art('hauswart'), '', 'Hauswart', '10.00', '0.00', 'flaeche', 'Test-Position fuer Protect', 'manuell', andere)
        with self.assertRaises(models.ProtectedError), transaction.atomic():
            andere.delete()
        self.assertTrue(get_user_model().objects.filter(pk=andere.pk).exists())


class AbschnitteAusDerBerechnungTest(BerechnungsBasis):
    """W7: ``berechne`` speichert genau die Abschnitte der Rechnung (kein zweites Ermitteln)."""

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1, beginn=date(2027, 1, 1), ende=date(2027, 6, 30))
        self.v2 = self.vertrag_abr(self.e1, beginn=date(2027, 7, 1), ende=None)
        self.v3 = self.vertrag_abr(self.e2)
        self.abr = self.abrechnung()
        self.position(self.abr, '1000.00', '0.00', 'flaeche')

    @staticmethod
    def zeilen(abschnitte):
        return sorted((str(a.einheit.pk), str(a.mietvertrag.pk) if a.mietvertrag else '', a.leerstand, a.von, a.bis, a.tage, a.personen) for a in abschnitte)

    def test_gespeicherte_abschnitte_entsprechen_der_rechnung(self):
        ergebnis = berechnung.berechne_ergebnis(self.abr)
        self.berechne(self.abr)
        gespeichert = list(MietBKNutzungsabschnitt.objects.filter(abrechnung=self.abr).select_related('einheit', 'mietvertrag'))
        self.assertEqual(self.zeilen(gespeichert), self.zeilen(ergebnis.abschnitte))
        self.assertEqual(self.zeilen(gespeichert), self.zeilen(ermittle_nutzungsabschnitte(self.objekt, VON, BIS).abschnitte))

    def test_berechnen_ermittelt_die_abschnitte_nicht_noch_einmal_fuer_das_speichern(self):
        with mock.patch.object(service, 'ermittle_nutzungsabschnitte', side_effect=AssertionError('zweites Ermitteln')):
            self.berechne(self.abr)
        self.assertEqual(self.abr.status, 'berechnet')
        self.assertTrue(MietBKNutzungsabschnitt.objects.filter(abrechnung=self.abr).exists())

    def test_wiederholtes_berechnen_ersetzt_die_abschnitte_ohne_duplikate(self):
        self.berechne(self.abr)
        anzahl = MietBKNutzungsabschnitt.objects.filter(abrechnung=self.abr).count()
        self.berechne(self.abr)
        self.assertEqual(MietBKNutzungsabschnitt.objects.filter(abrechnung=self.abr).count(), anzahl)

    def test_speichere_nutzungsabschnitte_bleibt_eigenstaendig(self):
        n = service.speichere_nutzungsabschnitte(self.abr)
        self.assertEqual(n, MietBKNutzungsabschnitt.objects.filter(abrechnung=self.abr).count())
        self.assertGreater(n, 0)

    def test_uebernehme_nutzungsabschnitte_verwirft_die_ableitung(self):
        self.berechne(self.abr)
        service.uebernehme_nutzungsabschnitte(self.abr, ermittle_nutzungsabschnitte(self.objekt, VON, BIS).abschnitte)
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).count()), ('entwurf', 0))

    def test_uebernehme_nutzungsabschnitte_nicht_bei_festem_status(self):
        self.setze_status(self.abr, 'verbucht')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.uebernehme_nutzungsabschnitte(self.abr, [])


class ZuruecksetzenTest(BerechnungsBasis):
    """NEU: berechnet|geprueft -> entwurf, der Weg aus der Vertragssperre."""

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1, nk='100.00')
        self.v2 = self.vertrag_abr(self.e2)
        self.abr = self.abrechnung()
        self.p = self.position(self.abr, '1000.00', '0.00', 'flaeche')
        vz.setze_altsystem_vorauszahlung(self.v2, D('5.00'), D('0.00'), 'Altsystem laut Mieterkonto', self.user, abrechnung=self.abr)
        self.abr.refresh_from_db()

    def test_berechnet_wird_entwurf(self):
        self.berechne(self.abr)
        self.assertGreater(MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).count(), 0)
        berechnung.setze_zurueck(self.abr, self.user)
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.vorschau_hash, self.abr.berechnet_von_id, self.abr.berechnet_am), ('entwurf', '', None, None))
        self.assertEqual(MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).count(), 0)
        self.assertEqual((self.abr.summe_umgelegt, self.abr.summe_vermieteranteil), (D('0.00'), D('0.00')))

    def test_geprueft_wird_entwurf_mit_leerem_pruefstempel(self):
        self.berechne(self.abr)
        berechnung.pruefe_abrechnung(self.abr, self.user)
        berechnung.setze_zurueck(self.abr, self.user)
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.geprueft_von_id, self.abr.geprueft_am), ('entwurf', None, None))

    def test_positionen_abschnitte_und_altsystem_bleiben(self):
        self.berechne(self.abr)
        abschnitte = MietBKNutzungsabschnitt.objects.filter(abrechnung=self.abr).count()
        berechnung.setze_zurueck(self.abr, self.user)
        self.abr.refresh_from_db()
        self.assertEqual(MietBKKostenposition.objects.filter(abrechnung=self.abr).count(), 1)
        self.assertEqual(MietBKNutzungsabschnitt.objects.filter(abrechnung=self.abr).count(), abschnitte)
        self.assertIn(str(self.v2.pk), self.abr.altsystem_vz)
        self.assertNotEqual(self.abr.kostenbasis_hash, '')

    def test_danach_wieder_berechenbar_mit_gleichem_ergebnis(self):
        self.berechne(self.abr)
        hash_vorher = self.abr.vorschau_hash
        berechnung.setze_zurueck(self.abr, self.user)
        self.berechne(self.abr)
        self.assertEqual((self.abr.status, self.abr.vorschau_hash), ('berechnet', hash_vorher))

    def test_protokoll_hinweis_wer_wann_woher(self):
        self.berechne(self.abr)
        berechnung.pruefe_abrechnung(self.abr, self.user)
        berechnung.setze_zurueck(self.abr, self.user)
        self.abr.refresh_from_db()
        eintrag = next(h for h in self.abr.hinweise if h['code'] == 'zurueckgesetzt')
        self.assertEqual((eintrag['schwere'], eintrag['von_status'], eintrag['user_id']), ('info', 'geprueft', self.user.pk))
        self.assertIn('Geprüft', eintrag['meldung'])
        self.assertIn(self.user.get_username(), eintrag['meldung'])

    def test_zweimal_zuruecksetzen_haeuft_keine_eintraege_an(self):
        for _ in range(2):
            self.berechne(self.abr)
            berechnung.setze_zurueck(self.abr, self.user)
            self.abr.refresh_from_db()
        self.assertEqual(len([h for h in self.abr.hinweise if h['code'] == 'zurueckgesetzt']), 1)

    def test_entwurf_ist_409(self):
        with self.assertRaises(service.BKAbrechnungKonflikt):
            berechnung.setze_zurueck(self.abr, self.user)

    def test_feste_status_sind_409(self):
        self.berechne(self.abr)
        for status in ('verbucht', 'versendet'):
            self.setze_status(self.abr, status)
            with self.assertRaises(service.BKAbrechnungKonflikt):
                berechnung.setze_zurueck(self.abr, self.user)
            self.abr.refresh_from_db()
            self.assertEqual(self.abr.status, status)
        self.assertGreater(MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).count(), 0)

    def test_stornierte_ist_409(self):
        self.setze_status(self.abr, 'storniert')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            berechnung.setze_zurueck(self.abr, self.user)

    def test_ersetzte_ist_409(self):
        self.setze_status(self.abr, 'ersetzt')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            berechnung.setze_zurueck(self.abr, self.user)

    def test_laeuft_unter_der_sperre_objekt_dann_abrechnung(self):
        self.berechne(self.abr)
        reihenfolge = []
        objekt_sperre, abr_sperre = service._sperre_objekt, service.MietBKAbrechnung.objects.select_for_update

        def objekt_gesperrt(objekt):
            reihenfolge.append('objekt')
            return objekt_sperre(objekt)

        with mock.patch.object(service, '_sperre_objekt', side_effect=objekt_gesperrt):
            with mock.patch.object(service, '_sperre_abrechnung', wraps=service._sperre_abrechnung) as sperre:
                berechnung.setze_zurueck(self.abr, self.user)
        self.assertEqual(sperre.call_count, 1)
        self.assertEqual(reihenfolge[:1], ['objekt'])

    def test_vertragssperre_semantik_bleibt_und_zuruecksetzen_hebt_sie_auf(self):
        """``ist_in_bk_abrechnung`` ist unveraendert: gesperrt ab 'berechnet'; Zuruecksetzen ist der Weg heraus."""
        self.assertFalse(ist_in_bk_abrechnung(self.v1))
        self.berechne(self.abr)
        self.assertTrue(ist_in_bk_abrechnung(self.v1))
        berechnung.setze_zurueck(self.abr, self.user)
        self.assertFalse(ist_in_bk_abrechnung(self.v1))
        v1 = Mietvertrag.objects.get(pk=self.v1.pk)
        v1.bk_umlage_modell = 'pauschale'
        v1.save()                                                   # nicht mehr gesperrt


class ZuruecksetzenApiTest(BerechnungsBasis):

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1)
        self.abr = self.abrechnung()
        self.position(self.abr, '100.00', '0.00', 'flaeche')

    def url(self):
        return f'{BASIS}/bk/abrechnungen/{self.abr.pk}/zuruecksetzen/'

    def test_berechnet_200_entwurf(self):
        self.berechne(self.abr)
        r = self.client.post(self.url(), {}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((r.data['status'], len(r.data['mieterabrechnungen'])), ('entwurf', 0))

    def test_entwurf_409(self):
        r = self.client.post(self.url(), {}, format='json')
        self.assertEqual(r.status_code, 409, r.data)

    def test_verbucht_409_und_nichts_veraendert(self):
        self.berechne(self.abr)
        self.setze_status(self.abr, 'verbucht')
        r = self.client.post(self.url(), {}, format='json')
        self.assertEqual(r.status_code, 409, r.data)
        self.assertEqual(MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).count(), 1)

    def test_unbekannte_abrechnung_404_und_ohne_login_401(self):
        import uuid
        from rest_framework.test import APIClient
        self.assertEqual(self.client.post(f'{BASIS}/bk/abrechnungen/{uuid.uuid4()}/zuruecksetzen/', {}, format='json').status_code, 404)
        self.assertIn(APIClient().post(self.url(), {}, format='json').status_code, (401, 403))


class MietvertragStatusTest(BerechnungsBasis):
    """NIT: Das Modell kennt nur aktiv/gekuendigt/beendet - alle waren im Zeitraum Mieter und zaehlen als Nutzungsabschnitt."""

    def test_modell_kennt_keine_entwurfs_oder_storno_status(self):
        self.assertEqual({k for k, _ in Mietvertrag.STATUS_CHOICES}, {'aktiv', 'gekuendigt', 'beendet'})

    def test_alle_status_bilden_abschnitte(self):
        v1 = self.vertrag_abr(self.e1, beginn=date(2027, 1, 1), ende=date(2027, 3, 31))
        v2 = self.vertrag_abr(self.e1, beginn=date(2027, 4, 1), ende=date(2027, 8, 31))
        v3 = self.vertrag_abr(self.e1, beginn=date(2027, 9, 1))
        Mietvertrag.objects.filter(pk=v1.pk).update(status='beendet')
        Mietvertrag.objects.filter(pk=v2.pk).update(status='gekuendigt')
        Mietvertrag.objects.filter(pk=v3.pk).update(status='aktiv')
        ids = {a.mietvertrag.pk for a in ermittle_nutzungsabschnitte(self.objekt, VON, BIS).abschnitte if a.mietvertrag}
        self.assertEqual(ids, {v1.pk, v2.pk, v3.pk})
