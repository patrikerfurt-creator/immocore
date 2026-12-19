"""Phase 6b-1: manuelle/externe Kostenpositionen, Loeschen, Audit, Statusgrenzen und GoBD-Sperre ab 'verbucht'."""
from datetime import date

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.buchhaltung.models import MietBKAbrechnung, MietBKKostenposition, MietBKNutzungsabschnitt
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.tests.bk_abrechnung_basis import AbrBasis, D, fest_felder, roh_abrechnungen

BEGR = 'Aus der WEG-Abrechnung 2027'


class ManuellBasis(AbrBasis):

    def neu(self, abr=None, **kw):
        abr = abr or self.abrechnung()
        werte = dict(
            kostenart=self.art('hauswart'), kontonummer='', bezeichnung='Hausmeister WEG', betrag_netto='100.00', ust_beleg='19.00',
            schluessel='flaeche', begruendung=BEGR, quelle='weg_abrechnung', user=self.user,
        )
        werte.update(kw)
        return abr, service.lege_kostenposition_manuell_an(abr, werte.pop('kostenart'), werte.pop('kontonummer'), werte.pop('bezeichnung'),
                                                           werte.pop('betrag_netto'), werte.pop('ust_beleg'), werte.pop('schluessel'),
                                                           werte.pop('begruendung'), werte.pop('quelle'), werte.pop('user'))


class AnlegenTest(ManuellBasis):

    def test_position_mit_audit_und_summen(self):
        abr, p = self.neu()
        self.assertEqual((p.quelle, p.betrag_netto, p.ust_beleg, p.betrag_brutto, p.umlegen), ('weg_abrechnung', D('100.00'), D('19.00'), D('119.00'), True))
        self.assertEqual((p.erstellt_von, p.begruendung, p.schluessel), (self.user, BEGR, 'flaeche'))
        self.assertIsNotNone(p.erstellt_am)
        abr.refresh_from_db()
        self.assertEqual(abr.summe_kosten, D('119.00'))

    def test_alle_manuellen_quellen(self):
        abr = self.abrechnung()
        for q in ('manuell', 'extern_heizkosten', 'weg_abrechnung'):
            self.neu(abr, quelle=q)
        self.assertEqual(MietBKKostenposition.objects.filter(abrechnung=abr).count(), 3)

    def test_quelle_buchungen_nicht_erlaubt(self):
        with self.assertRaises(ValidationError):
            self.neu(quelle='buchungen')

    def test_begruendung_mindestens_zehn_zeichen(self):
        abr = self.abrechnung()
        for b in ('', '   ', 'kurz', '123456789', '  123456789  '):
            with self.assertRaises(ValidationError) as ctx:
                self.neu(abr, begruendung=b)
            self.assertIn('begruendung', ctx.exception.message_dict)
        self.assertEqual(MietBKKostenposition.objects.count(), 0)
        self.neu(abr, begruendung='1234567890')

    def test_pflichtfelder_und_werte(self):
        abr = self.abrechnung()
        for kw, feld in (
            (dict(bezeichnung='  '), 'bezeichnung'), (dict(schluessel='quatsch'), 'schluessel'), (dict(kontonummer='49999'), 'kontonummer'),
            (dict(kontonummer='56000'), 'kontonummer'), (dict(kontonummer='abc'), 'kontonummer'), (dict(betrag_netto='x'), 'betrag_netto'),
            (dict(betrag_netto='100', ust_beleg='-5'), 'ust_beleg'),
        ):
            with self.assertRaises(ValidationError, msg=feld) as ctx:
                self.neu(abr, **kw)
            self.assertIn(feld, ctx.exception.message_dict)

    def test_inaktive_kostenart_abgelehnt(self):
        art = self.art('hauswart')
        art.aktiv = False
        art.save()
        with self.assertRaises(ValidationError) as ctx:
            self.neu(kostenart=art)
        self.assertIn('kostenart', ctx.exception.message_dict)

    def test_kontonummer_optional_und_im_bereich(self):
        abr, _ = self.neu(kontonummer='50100')
        self.neu(abr, kontonummer='')

    def test_gutschrift_negativ_erlaubt(self):
        _, p = self.neu(betrag_netto='-100.00', ust_beleg='-19.00')
        self.assertEqual(p.betrag_brutto, D('-119.00'))

    def test_ust_leer_gilt_null(self):
        _, p = self.neu(ust_beleg=None)
        self.assertEqual((p.ust_beleg, p.betrag_brutto), (D('0.00'), D('100.00')))

    def test_nicht_umlegbar_kosten_zaehlen_nicht_in_summe(self):
        abr, p = self.neu()
        MietBKKostenposition.objects.filter(pk=p.pk).update(umlegen=False)
        service._aktualisiere_summe(abr)
        abr.refresh_from_db()
        self.assertEqual(abr.summe_kosten, D('0.00'))


class LoeschenTest(ManuellBasis):

    def test_loeschen_aktualisiert_summe(self):
        abr, p = self.neu()
        self.neu(abr, betrag_netto='50.00', ust_beleg='0')
        service.loesche_kostenposition(abr, p.pk)
        abr.refresh_from_db()
        self.assertEqual((MietBKKostenposition.objects.filter(abrechnung=abr).count(), abr.summe_kosten), (1, D('50.00')))

    def test_fremde_position_abgelehnt(self):
        abr, _ = self.neu()
        _, fremd = self.neu(self.abrechnung(objekt=self.anderes_objekt()))
        with self.assertRaises(ValidationError):
            service.loesche_kostenposition(abr, fremd.pk)
        self.assertTrue(MietBKKostenposition.objects.filter(pk=fremd.pk).exists())

    def anderes_objekt(self):
        from apps.buchhaltung.tests.bk_basis import lege_objekt, lege_wj_mit_kontenrahmen
        o = lege_objekt('990688')
        lege_wj_mit_kontenrahmen(o)
        return o

    def test_automatisch_ermittelte_position_ist_loeschbar(self):
        self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='einheiten')
        self.buche('50100', '10.00', date(2027, 2, 1))
        abr = self.abrechnung()
        service.ermittle_kosten(abr, self.user)
        p = MietBKKostenposition.objects.get(abrechnung=abr)
        service.loesche_kostenposition(abr, p.pk)
        self.assertFalse(MietBKKostenposition.objects.filter(abrechnung=abr).exists())


class StatusTest(ManuellBasis):

    def test_berechnet_faellt_auf_entwurf_zurueck(self):
        abr = self.abrechnung()
        self.setze_status(abr, 'berechnet')
        self.neu(abr)
        abr.refresh_from_db()
        self.assertEqual(abr.status, 'entwurf')

    def test_ab_geprueft_gesperrt_fuer_anlegen_und_loeschen(self):
        abr, p = self.neu()
        for status in ('geprueft', 'verbucht', 'versendet', 'storniert', 'ersetzt'):
            self.setze_status(abr, status)
            with self.assertRaises(service.BKAbrechnungKonflikt, msg=status):
                self.neu(abr)
            with self.assertRaises(service.BKAbrechnungKonflikt, msg=status):
                service.loesche_kostenposition(abr, p.pk)
        self.assertEqual(MietBKKostenposition.objects.filter(abrechnung=abr).count(), 1)

    def test_loeschen_der_abrechnung_nur_im_entwurf(self):
        abr, _ = self.neu()
        for status in ('berechnet', 'geprueft', 'verbucht', 'versendet', 'storniert'):
            self.setze_status(abr, status)
            with self.assertRaises(service.BKAbrechnungKonflikt, msg=status):
                service.loesche_abrechnung(abr)
        self.setze_status(abr, 'entwurf')
        service.loesche_abrechnung(abr)
        self.assertFalse(MietBKAbrechnung.objects.filter(pk=abr.pk).exists())
        self.assertFalse(MietBKKostenposition.objects.exists())


class GoBDSperreTest(ManuellBasis):
    """Ab 'verbucht' sind Kopf, Positionen und Abschnitte unveraenderlich (Model- und QuerySet-Guards, ohne Signals)."""

    def verbuchte(self):
        abr, p = self.neu()
        self.vertrag(self.e1)
        service.speichere_nutzungsabschnitte(abr)
        a = MietBKNutzungsabschnitt.objects.filter(abrechnung=abr).first()
        self.setze_status(abr, 'verbucht')
        return abr, p, a

    def test_position_save_und_delete_gesperrt(self):
        abr, p, _ = self.verbuchte()
        p.bezeichnung = 'anders'
        with self.assertRaises(ValidationError):
            p.save()
        with self.assertRaises(ValidationError):
            p.delete()
        with self.assertRaises(ValidationError):
            MietBKKostenposition.objects.filter(pk=p.pk).update(bezeichnung='x')
        with self.assertRaises(ValidationError):
            MietBKKostenposition.objects.filter(pk=p.pk).delete()
        self.assertEqual(MietBKKostenposition.objects.get(pk=p.pk).bezeichnung, 'Hausmeister WEG')

    def test_neue_position_und_bulk_create_gesperrt(self):
        abr, p, _ = self.verbuchte()
        with self.assertRaises(ValidationError):
            MietBKKostenposition.objects.create(
                abrechnung=abr, kostenart=p.kostenart, bezeichnung='neu', quelle='manuell', betrag_netto=D('1'), ust_beleg=D('0'), betrag_brutto=D('1'),
                schluessel='flaeche', begruendung=BEGR,
            )
        with self.assertRaises(ValidationError):
            MietBKKostenposition.objects.bulk_create([MietBKKostenposition(
                abrechnung=abr, kostenart=p.kostenart, bezeichnung='neu', quelle='manuell', betrag_netto=D('1'), ust_beleg=D('0'), betrag_brutto=D('1'),
                schluessel='flaeche', begruendung=BEGR,
            )])

    def test_abschnitt_gesperrt(self):
        _, _, a = self.verbuchte()
        a.personen = 9
        with self.assertRaises(ValidationError):
            a.save()
        with self.assertRaises(ValidationError):
            a.delete()
        with self.assertRaises(ValidationError):
            MietBKNutzungsabschnitt.objects.filter(pk=a.pk).update(personen=9)

    def test_kopf_kernfelder_gesperrt_aber_nicht_der_statuswechsel(self):
        abr, _, _ = self.verbuchte()
        abr.zeitraum_bis = abr.zeitraum_bis.replace(day=30)
        with self.assertRaises(ValidationError):
            abr.save()
        abr.refresh_from_db()
        abr.status = 'versendet'
        abr.save(update_fields=['status'])                                   # Folgestatus erlaubt

    def test_kopf_loeschen_nur_im_entwurf(self):
        abr, _, _ = self.verbuchte()
        with self.assertRaises(ValidationError):
            abr.delete()

    def test_ableitungen_ermitteln_gesperrt(self):
        abr, _, _ = self.verbuchte()
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.speichere_nutzungsabschnitte(abr)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.ermittle_kosten(abr, self.user)

    def test_pruefe_bk_aenderbar_liest_frischen_status(self):
        abr = self.abrechnung()
        service.pruefe_bk_aenderbar(abr)                                      # entwurf: ok
        roh_abrechnungen().filter(pk=abr.pk).update(status='verbucht', **fest_felder('verbucht'))    # Objekt im Speicher noch 'entwurf'
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.pruefe_bk_aenderbar(abr)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.pruefe_bk_aenderbar(abr.pk)

    def test_neue_version_nur_zu_verbuchter_abrechnung(self):
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.neue_version(self.abrechnung(), self.user)         # Entwurf: 409 (die Korrektur selbst: test_bk_korrektur_*)
