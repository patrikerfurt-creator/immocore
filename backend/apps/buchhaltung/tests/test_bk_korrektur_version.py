"""Phase 6c-3: ``neue_version`` - Korrekturentwurf zu einer verbuchten Abrechnung (bucht nichts, braucht keinen Schalter), Kopie, Konflikte, Loeschen des Entwurfs."""
from datetime import date

from django.test import override_settings

from apps.buchhaltung.models import Buchung, MietBKAbrechnung, MietBKKostenposition, MietBKNutzungsabschnitt, MietSollstellung
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import KorrekturBasis


class KostenpositionenKopieTest(KorrekturBasis):
    """Alle Positionen werden kopiert - auch nicht umgelegte, externe und solche mit Zusatzdaten in der Herkunft (die Originale bleiben unveraendert)."""

    def test_alle_kostenpositionen_kopiert_mit_neuen_ids_und_herkunft(self):
        abr = self.abrechnung()
        self.halb(abr, '1400.00', '266.00')
        extra = self.position(abr, D('100.00'), D('19.00'), 'flaeche', code='hauswart', quelle='weg_abrechnung', bezeichnung='WEG-Anteil')
        MietBKKostenposition.objects.filter(pk=extra.pk).update(umlegen=False, herkunft={'beleg': 'WEG-2027', 'externe_verteilung': {'x': {'betrag_netto': '1.00'}}})
        self.altsystem(abr, self.v1, '1200.00', '228.00')
        self.altsystem(abr, self.v2, '1486.00')
        self.berechne(abr)
        self.pruefe(abr)
        self.verbuche(abr)
        original = list(MietBKKostenposition.objects.filter(abrechnung=abr).order_by('bezeichnung', 'id'))
        self.assertEqual(len(original), 2)
        neu = service.neue_version(abr, self.user)
        kopien = list(MietBKKostenposition.objects.filter(abrechnung=neu).order_by('bezeichnung', 'id'))
        self.assertEqual(len(kopien), 2)
        felder = ('kostenart_id', 'kontonummer', 'bezeichnung', 'quelle', 'betrag_netto', 'ust_beleg', 'betrag_brutto', 'vorsteuer_kz_info', 'schluessel', 'umlegen',
                  'begruendung')
        for alt, kopie in zip(original, kopien):
            self.assertNotEqual(alt.pk, kopie.pk)
            self.assertEqual([getattr(alt, f) for f in felder], [getattr(kopie, f) for f in felder])
            self.assertEqual((kopie.erstellt_von, kopie.herkunft['kopiert_aus']), (self.user, str(alt.pk)))
        weg = next(k for k in kopien if k.bezeichnung == 'WEG-Anteil')
        self.assertEqual((weg.umlegen, weg.quelle, weg.herkunft['beleg'], weg.herkunft['externe_verteilung']), (False, 'weg_abrechnung', 'WEG-2027', {'x': {'betrag_netto': '1.00'}}))
        self.assertTrue(all('kopiert_aus' not in p.herkunft for p in MietBKKostenposition.objects.filter(abrechnung=abr)))        # Originale unveraendert
        self.assertEqual(neu.summe_kosten, abr.summe_kosten)

    def test_kopie_rechnet_dasselbe_ergebnis_wie_die_vorversion(self):
        abr = self.verbuchte_v1()
        neu = service.neue_version(abr, self.user)
        self.berechne(neu)
        for v in (self.v1, self.v2):
            alt, kopie = self.gespeichert(abr, v), self.gespeichert(neu, v)
            self.assertEqual((kopie.ergebnis_netto, kopie.ergebnis_ust, kopie.buchung_brutto), (alt.ergebnis_netto, alt.ergebnis_ust, D('0.00')))


class NeueVersionTest(KorrekturBasis):

    def setUp(self):
        super().setUp()
        self.v1abr = self.verbuchte_v1()

    def test_kopf_der_neuen_version(self):
        neu = service.neue_version(self.v1abr, self.user)
        self.assertEqual((neu.version, neu.status, neu.ersetzt_id, neu.erstellt_von), (2, 'entwurf', self.v1abr.pk, self.user))
        self.assertEqual((neu.objekt_id, neu.wirtschaftsjahr_id, neu.zeitraum_von, neu.zeitraum_bis, neu.frist_bis),
                         (self.v1abr.objekt_id, self.v1abr.wirtschaftsjahr_id, self.v1abr.zeitraum_von, self.v1abr.zeitraum_bis, self.v1abr.frist_bis))
        self.assertEqual((neu.abrechnungsdatum, neu.verbucht_am, neu.vorschau_hash, neu.frist_ausnahme_begruendung), (None, None, '', ''))

    def test_kopiert_altsystem_hash_und_summen(self):
        neu = service.neue_version(self.v1abr, self.user)
        self.assertEqual(neu.altsystem_vz, self.v1abr.altsystem_vz)
        self.assertTrue(neu.altsystem_vz)
        self.assertIsNot(neu.altsystem_vz, self.v1abr.altsystem_vz)
        self.assertEqual((neu.kostenbasis_hash, neu.summe_kosten, neu.summe_nicht_umlagefaehig),
                         (self.v1abr.kostenbasis_hash, self.v1abr.summe_kosten, self.v1abr.summe_nicht_umlagefaehig))
        self.assertTrue(neu.kostenbasis_hash)

    def test_nutzungsabschnitte_neu_ermittelt(self):
        neu = service.neue_version(self.v1abr, self.user)
        alt = sorted(MietBKNutzungsabschnitt.objects.filter(abrechnung=self.v1abr).values_list('einheit_id', 'von', 'bis', 'tage', 'leerstand'))
        self.assertTrue(alt)
        self.assertEqual(sorted(MietBKNutzungsabschnitt.objects.filter(abrechnung=neu).values_list('einheit_id', 'von', 'bis', 'tage', 'leerstand')), alt)

    def test_bucht_nichts_und_aendert_die_vorversion_nicht(self):
        vorher = (MietSollstellung.objects.count(), Buchung.objects.count())
        service.neue_version(self.v1abr, self.user)
        self.assertEqual((MietSollstellung.objects.count(), Buchung.objects.count()), vorher)
        self.assertEqual(self.status(self.v1abr), 'verbucht')                      # 'ersetzt' erst beim Verbuchen der neuen Version
        self.assertEqual(MietBKAbrechnung.objects.get(pk=self.v1abr.pk).ersetzt_durch.count(), 1)

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=False, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_ohne_schalter_erlaubt(self):
        neu = service.neue_version(self.v1abr, self.user)
        self.assertEqual((neu.version, neu.status), (2, 'entwurf'))

    def test_auch_zu_versendeter_abrechnung(self):
        self.setze_fest(self.v1abr, 'versendet')
        self.assertEqual(service.neue_version(self.v1abr, self.user).version, 2)

    def test_zweite_neue_version_409_solange_folgeversion_existiert(self):
        service.neue_version(self.v1abr, self.user)
        with self.assertRaises(service.BKAbrechnungKonflikt) as ctx:
            service.neue_version(self.v1abr, self.user)
        self.assertIn('Folgeversion', ctx.exception.messages[0])
        self.assertEqual(MietBKAbrechnung.objects.filter(ersetzt=self.v1abr).count(), 1)

    def test_nur_zu_verbuchter_oder_versendeter_abrechnung_409(self):
        for status in ('storniert', 'ersetzt'):
            with self.subTest(status=status):
                self.setze_fest(self.v1abr, status)
                with self.assertRaises(service.BKAbrechnungKonflikt):
                    service.neue_version(self.v1abr, self.user)
        self.assertEqual(MietBKAbrechnung.objects.count(), 1)

    def test_entwurf_409(self):
        abr = self.abrechnung(date(2028, 1, 1), date(2028, 12, 31))
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.neue_version(abr, self.user)

    def test_ohne_benutzer_abgelehnt(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            service.neue_version(self.v1abr, None)

    def test_liest_den_status_aus_der_datenbank(self):
        veraltet = MietBKAbrechnung.objects.get(pk=self.v1abr.pk)                 # Objekt im Speicher: 'verbucht'
        self.setze_fest(self.v1abr, 'storniert')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.neue_version(veraltet, self.user)

    def test_neue_abrechnung_fuer_den_zeitraum_bleibt_gesperrt_solange_v1_gilt(self):
        service.neue_version(self.v1abr, self.user)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.lege_abrechnung_an(self.objekt, self.v1abr.zeitraum_von, self.v1abr.zeitraum_bis, self.user)


class KorrekturEntwurfLoeschenTest(KorrekturBasis):

    def setUp(self):
        super().setUp()
        self.v1abr = self.verbuchte_v1()

    def test_loeschen_des_entwurfs_gibt_v1_wieder_frei(self):
        v2 = service.neue_version(self.v1abr, self.user)
        service.loesche_abrechnung(v2)
        self.assertFalse(MietBKAbrechnung.objects.filter(pk=v2.pk).exists())
        self.assertEqual(MietBKKostenposition.objects.filter(abrechnung_id=v2.pk).count(), 0)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=self.v1abr.pk).ersetzt_durch.count(), 0)
        self.assertEqual(self.status(self.v1abr), 'verbucht')
        v2neu = service.neue_version(self.v1abr, self.user)                      # und eine neue Korrektur ist wieder moeglich
        self.assertEqual((v2neu.version, v2neu.ersetzt_id), (2, self.v1abr.pk))
        self.assertNotEqual(v2neu.pk, v2.pk)

    def test_berechnete_korrektur_erst_zuruecksetzen_dann_loeschen(self):
        v2 = self.korrekturentwurf(self.v1abr, '1500.00', '285.00')
        self.berechne(v2)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.loesche_abrechnung(v2)
        berechnung.setze_zurueck(v2, self.user)
        service.loesche_abrechnung(v2)
        self.assertEqual(MietBKAbrechnung.objects.count(), 1)

    def test_loeschen_der_verbuchten_vorversion_bleibt_verboten(self):
        service.neue_version(self.v1abr, self.user)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.loesche_abrechnung(self.v1abr)


class KorrekturArbeitenTest(KorrekturBasis):
    """Berechnen, Pruefen, Zuruecknehmen und Zuruecksetzen funktionieren fuer die Korrekturversion wie fuer Version 1 - ohne zu buchen."""

    def setUp(self):
        super().setUp()
        self.v1abr = self.verbuchte_v1()
        self.v2 = self.korrekturentwurf(self.v1abr, '1500.00', '285.00')

    def test_berechnen_zeigt_gesamtergebnis_und_differenz(self):
        self.berechne(self.v2)
        m1 = self.gespeichert(self.v2, self.v1)
        self.assertEqual((m1.ergebnis_netto, m1.ergebnis_ust, m1.ergebnis_brutto), (D('300.00'), D('57.00'), D('357.00')))
        self.assertEqual((m1.vorher_verbucht_netto, m1.vorher_verbucht_ust, m1.vorher_verbucht_brutto), (D('200.00'), D('38.00'), D('238.00')))
        self.assertEqual((m1.buchung_netto, m1.buchung_ust, m1.buchung_brutto), (D('100.00'), D('19.00'), D('119.00')))
        self.assertEqual(self.status(self.v2), 'berechnet')

    def test_pruefen_zuruecknehmen_zuruecksetzen(self):
        self.berechne(self.v2)
        self.pruefe(self.v2)
        self.assertEqual(self.status(self.v2), 'geprueft')
        berechnung.nehme_pruefung_zurueck(self.v2, self.user)
        self.assertEqual(self.status(self.v2), 'berechnet')
        berechnung.setze_zurueck(self.v2, self.user)
        self.assertEqual(self.status(self.v2), 'entwurf')
        self.assertEqual(self.v2.mieterabrechnungen.count(), 0)
        self.assertEqual(self.status(self.v1abr), 'verbucht')

    def test_nichts_gebucht_bis_zum_verbuchen(self):
        self.berechne(self.v2)
        self.pruefe(self.v2)
        self.assertEqual(len(self.sollstellungen(self.v1)), 1)                      # nur die der Version 1
        self.assertEqual(verbuchung.aktueller_stand(self.v2).aktiv.pk, self.v1abr.pk)
        self.assertEqual(verbuchung.aktueller_stand(self.v2).offener_nachfolger.pk, self.v2.pk)
