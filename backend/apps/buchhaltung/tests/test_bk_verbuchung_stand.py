"""Phase 6c-1: Schalter, ``BKVerbuchungGesperrt``, ``aktueller_stand``/``vorher_je_vertrag`` (Kette V1/V2/offener Nachfolger),
Differenzverfahren der Berechnung (``buchung_* = ergebnis_* - vorher_verbucht_*``) und der Vorschau-Hash (V1 byte-gleich zu 6b, Korrektur mit 'vorher')."""
import hashlib
import json
from datetime import date

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection
from django.db.models import QuerySet
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.test.utils import CaptureQueriesContext

from apps.buchhaltung.models import MietBKMieterabrechnung
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services.bk_verbuchung_service import BKStand, Verbucht
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_basis import lege_wj_mit_kontenrahmen
from apps.buchhaltung.tests.bk_verbuchung_basis import VerbuchungsBasis
from apps.buchhaltung import views_bk_abrechnung

VON_2028, BIS_2028 = date(2028, 1, 1), date(2028, 12, 31)


class SchalterTest(SimpleTestCase):

    def test_default_beide_aus(self):
        self.assertIs(settings.MIET_BK_ABRECHNUNG_AKTIV, False)
        self.assertIs(settings.MIET_BK_ABRECHNUNG_UST_AKTIV, False)
        self.assertEqual((verbuchung.bk_aktiv(), verbuchung.bk_ust_aktiv()), (False, False))
        self.assertEqual(verbuchung.schalterstand(), {'aktiv': False, 'ust_aktiv': False})

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=True)
    @mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', True)             # seit 6c-2: harte Code-Sperre bis 6c-4 (siehe test_bk_verbuchen_status)
    def test_nur_aktiv(self):
        self.assertEqual((verbuchung.bk_aktiv(), verbuchung.bk_ust_aktiv()), (True, False))
        verbuchung.pruefe_bk_aktiv()
        with self.assertRaises(service.BKVerbuchungGesperrt) as ctx:
            verbuchung.pruefe_bk_ust_aktiv()
        self.assertEqual(ctx.exception.fehlercode, 'ust_schalter_aus')

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=True)
    @mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', True)
    def test_beide_an(self):
        self.assertEqual(verbuchung.schalterstand(), {'aktiv': True, 'ust_aktiv': True})
        verbuchung.pruefe_bk_aktiv()
        verbuchung.pruefe_bk_ust_aktiv()

    def test_schalter_aus_wirft_gesperrt_mit_meldung_und_code(self):
        with self.assertRaises(service.BKVerbuchungGesperrt) as ctx:
            verbuchung.pruefe_bk_aktiv()
        exc = ctx.exception
        self.assertEqual(exc.fehlercode, 'schalter_aus')
        self.assertIn('MIET_BK_ABRECHNUNG_AKTIV ist aus', exc.messages[0])
        self.assertIn('Berechnen, Vorschau und Prüfen sind weiterhin möglich', exc.messages[0])
        self.assertIn('nicht freigeschaltet', exc.messages[0])

    def test_ausnahme_ist_ein_konflikt_und_validation_error(self):
        self.assertTrue(issubclass(service.BKVerbuchungGesperrt, service.BKAbrechnungKonflikt))
        self.assertTrue(issubclass(service.BKVerbuchungGesperrt, ValidationError))

    def test_fehlt_die_einstellung_gilt_aus(self):
        with override_settings():
            del settings.MIET_BK_ABRECHNUNG_AKTIV
            del settings.MIET_BK_ABRECHNUNG_UST_AKTIV
            self.assertEqual((verbuchung.bk_aktiv(), verbuchung.bk_ust_aktiv()), (False, False))

    def test_rest_409_mit_code(self):
        for pruefung, code in ((verbuchung.pruefe_bk_aktiv, 'schalter_aus'), (verbuchung.pruefe_bk_ust_aktiv, 'ust_schalter_aus')):
            with self.assertRaises(service.BKVerbuchungGesperrt) as ctx:
                pruefung()
            antwort = views_bk_abrechnung._fehler(ctx.exception)
            self.assertEqual((antwort.status_code, antwort.data['code']), (409, code))
            self.assertIn('nicht freigeschaltet', antwort.data['error'])

    def test_rest_codes_veraltet_und_kosten_veraltet_bleiben(self):
        antwort = views_bk_abrechnung._fehler(berechnung.BKAbrechnungVeraltet('Zahlen geaendert'))
        self.assertEqual((antwort.status_code, antwort.data['code']), (409, 'veraltet'))
        antwort = views_bk_abrechnung._fehler(berechnung.BKAbrechnungKostenVeraltet('Kosten', 'kosten_nicht_ermittelt'))
        self.assertEqual((antwort.status_code, antwort.data['code']), (409, 'kosten_nicht_ermittelt'))
        antwort = views_bk_abrechnung._fehler(service.BKAbrechnungKonflikt('Status'))
        self.assertEqual(antwort.status_code, 409)
        self.assertNotIn('code', antwort.data)
        antwort = views_bk_abrechnung._fehler(ValidationError('400'))
        self.assertEqual(antwort.status_code, 400)


class StandBasis(VerbuchungsBasis):

    def test_dataclasses(self):
        stand = BKStand(aktiv=None)
        self.assertEqual((stand.kette, stand.offener_nachfolger, stand.je_vertrag), ((), None, {}))
        self.assertEqual(Verbucht(D('200.00'), D('38.00')).brutto, D('238.00'))


class AktuellerStandTest(StandBasis):

    def test_erste_version_im_entwurf(self):
        v1 = self.abrechnung()
        stand = verbuchung.aktueller_stand(v1)
        self.assertEqual((stand.aktiv, [a.pk for a in stand.kette], stand.offener_nachfolger, stand.je_vertrag), (None, [v1.pk], None, {}))

    def test_erste_version_verbucht(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        stand = verbuchung.aktueller_stand(v1)
        self.assertEqual((stand.aktiv.pk, [a.pk for a in stand.kette], stand.offener_nachfolger), (v1.pk, [v1.pk], None))
        self.assertEqual(stand.je_vertrag[self.v1.pk], Verbucht(D('200.00'), D('38.00'), True, D('19.00'), 'soll'))
        self.assertEqual(stand.je_vertrag[self.v2.pk].ust, D('0.00'))
        self.assertEqual(set(stand.je_vertrag), {self.v1.pk, self.v2.pk})

    def test_versendet_zaehlt_als_aktiv(self):
        v1 = self.setze_fest(self.version1(), 'versendet')
        self.assertEqual(verbuchung.aktueller_stand(v1).aktiv.pk, v1.pk)

    def test_verbuchte_version_mit_offenem_nachfolger_von_beiden_seiten(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        for start in (v1, v2):
            stand = verbuchung.aktueller_stand(start)
            self.assertEqual((stand.aktiv.pk, [a.pk for a in stand.kette], stand.offener_nachfolger.pk), (v1.pk, [v1.pk, v2.pk], v2.pk))
            self.assertEqual(stand.je_vertrag[self.v1.pk].netto, D('200.00'))                  # verbucht ist V1, nicht der Entwurf

    def test_alle_offenen_stati_des_nachfolgers(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        for status in ('entwurf', 'berechnet', 'geprueft'):
            self.setze_status(v2, status)
            self.assertEqual(verbuchung.aktueller_stand(v1).offener_nachfolger.pk, v2.pk, status)

    def test_nachfolger_verbucht_vorgaenger_ersetzt(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        self.berechne(v2)
        self.setze_fest(v1, 'ersetzt')
        self.setze_fest(v2, 'verbucht')
        stand = verbuchung.aktueller_stand(v1)
        self.assertEqual((stand.aktiv.pk, [a.pk for a in stand.kette], stand.offener_nachfolger), (v2.pk, [v1.pk, v2.pk], None))
        self.assertEqual((stand.je_vertrag[self.v1.pk].netto, stand.je_vertrag[self.v1.pk].ust), (D('300.00'), D('57.00')))   # kumuliert V2

    def test_dreier_kette_mit_offener_dritter_version(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        self.berechne(v2)
        self.setze_fest(v1, 'ersetzt')
        self.setze_fest(v2, 'verbucht')
        v3 = self.korrekturversion(v2, '1350.00', '256.50')
        stand = verbuchung.aktueller_stand(v1)
        self.assertEqual(([a.version for a in stand.kette], stand.aktiv.pk, stand.offener_nachfolger.pk), ([1, 2, 3], v2.pk, v3.pk))

    def test_storniert_ist_nicht_aktiv(self):
        v1 = self.setze_fest(self.version1(), 'storniert')
        stand = verbuchung.aktueller_stand(v1)
        self.assertEqual((stand.aktiv, stand.offener_nachfolger, stand.je_vertrag), (None, None, {}))

    def test_andere_abrechnung_desselben_objekts_gehoert_nicht_zur_kette(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        lege_wj_mit_kontenrahmen(self.objekt, 2028)
        anderes_jahr = self.abrechnung(von=VON_2028, bis=BIS_2028)
        self.assertEqual([a.pk for a in verbuchung.aktueller_stand(v1).kette], [v1.pk])
        self.assertEqual([a.pk for a in verbuchung.aktueller_stand(anderes_jahr).kette], [anderes_jahr.pk])

    def test_nur_lesend(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        vorher = list(MietBKMieterabrechnung.objects.values_list('pk', 'buchung_brutto'))
        with CaptureQueriesContext(connection) as erfasst:
            verbuchung.aktueller_stand(v1)
            verbuchung.vorher_je_vertrag(v1)
        self.assertTrue(erfasst.captured_queries)
        self.assertTrue(all(q['sql'].lstrip().upper().startswith('SELECT') for q in erfasst.captured_queries))
        self.assertEqual(list(MietBKMieterabrechnung.objects.values_list('pk', 'buchung_brutto')), vorher)



class VorherJeVertragTest(StandBasis):

    def test_version_1_hat_kein_vorher(self):
        v1 = self.version1()
        self.assertEqual(verbuchung.vorher_je_vertrag(v1), {})

    def test_korrekturversion_liest_das_ergebnis_der_vorversion(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        vorher = verbuchung.vorher_je_vertrag(v2)
        self.assertEqual(set(vorher), {self.v1.pk, self.v2.pk})
        self.assertEqual(vorher[self.v1.pk], Verbucht(D('200.00'), D('38.00'), True, D('19.00'), 'soll'))
        self.assertEqual(vorher[self.v2.pk].brutto, self.gespeichert(v1, self.v2).ergebnis_brutto)

    def test_dritte_version_liest_die_zweite_kumuliert(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        self.berechne(v2)
        self.setze_fest(v1, 'ersetzt')
        self.setze_fest(v2, 'verbucht')
        v3 = self.korrekturversion(v2, '1350.00', '256.50')
        vorher = verbuchung.vorher_je_vertrag(v3)
        self.assertEqual((vorher[self.v1.pk].netto, vorher[self.v1.pk].ust), (D('300.00'), D('57.00')))

    def test_vertrag_der_vorversion_der_in_der_neuen_fehlt_bleibt_im_ergebnis(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        self.assertIn(self.v2.pk, verbuchung.vorher_je_vertrag(v2))


class DifferenzverfahrenTest(StandBasis):
    """G6/G7: buchung_netto/_ust = Ergebnis - vorher je Betragsart (kumulative USt bleibt exakt)."""

    def test_version_1_bucht_das_ganze_ergebnis(self):
        v1 = self.version1()
        m = self.gespeichert(v1, self.v1)
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto), (D('200.00'), D('38.00'), D('238.00')))
        self.assertEqual((m.vorher_verbucht_netto, m.vorher_verbucht_ust, m.vorher_verbucht_brutto), (D('0.00'),) * 3)
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('200.00'), D('38.00'), D('238.00')))
        f = self.gespeichert(v1, self.v2)                                           # steuerfrei: netto traegt das Brutto, nie USt
        self.assertEqual((f.buchung_netto, f.buchung_ust, f.buchung_brutto), (f.ergebnis_netto, D('0.00'), f.ergebnis_brutto))

    def test_g6_nachzahlungsdifferenz(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        self.berechne(v2)
        m = self.gespeichert(v2, self.v1)
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto), (D('300.00'), D('57.00'), D('357.00')))
        self.assertEqual((m.vorher_verbucht_netto, m.vorher_verbucht_ust, m.vorher_verbucht_brutto), (D('200.00'), D('38.00'), D('238.00')))
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('100.00'), D('19.00'), D('119.00')))

    def test_g6_erstattungsdifferenz_gegen_die_erste_version(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1350.00', '256.50')
        self.berechne(v2)
        m = self.gespeichert(v2, self.v1)
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto), (D('150.00'), D('28.50'), D('178.50')))
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('-50.00'), D('-9.50'), D('-59.50')))

    def test_keine_aenderung_ergibt_differenz_null(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1400.00', '266.00')
        self.berechne(v2)
        for vertrag in (self.v1, self.v2):
            m = self.gespeichert(v2, vertrag)
            self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('0.00'),) * 3)

    def test_g7_rundung_differenz_netto_ohne_ust(self):
        """V1 10,52 netto -> USt 2,00 (1,9988); V2 10,53 -> USt 2,00 (2,0007): Differenz 0,01 netto, 0,00 USt, brutto 0,01."""
        v1 = self.abrechnung()
        self.halb(v1, '10.52', '0.00')
        self.berechne(v1)
        self.setze_fest(v1, 'verbucht')
        v2 = self.korrekturversion_ohne_vz(v1, '10.53')
        self.berechne(v2)
        m = self.gespeichert(v2, self.v1)
        self.assertEqual((m.vorher_verbucht_netto, m.vorher_verbucht_ust), (D('10.52'), D('2.00')))
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust), (D('10.53'), D('2.00')))
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('0.01'), D('0.00'), D('0.01')))

    def test_g7_umgekehrt_erstattung_ein_cent(self):
        v1 = self.abrechnung()
        self.halb(v1, '10.53', '0.00')
        self.berechne(v1)
        self.setze_fest(v1, 'verbucht')
        v2 = self.korrekturversion_ohne_vz(v1, '10.52')
        self.berechne(v2)
        m = self.gespeichert(v2, self.v1)
        self.assertEqual((m.buchung_netto, m.buchung_ust, m.buchung_brutto), (D('-0.01'), D('0.00'), D('-0.01')))

    def korrekturversion_ohne_vz(self, vorgaenger, kosten_netto):
        from apps.buchhaltung.models import MietBKAbrechnung
        neu = MietBKAbrechnung.objects.create(
            objekt=vorgaenger.objekt, wirtschaftsjahr=vorgaenger.wirtschaftsjahr, zeitraum_von=vorgaenger.zeitraum_von,
            zeitraum_bis=vorgaenger.zeitraum_bis, version=2, ersetzt=vorgaenger, status='entwurf', frist_bis=vorgaenger.frist_bis, erstellt_von=self.user,
        )
        self.halb(neu, kosten_netto, '0.00')
        self.markiere_kosten_ermittelt(neu)
        return neu

    def test_vorschau_zeigt_die_neuen_felder(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        e = self.rechne(v2)
        m = self.mieter_von(e, self.v1)
        self.assertEqual((m.vorher_verbucht_netto, m.vorher_verbucht_ust, m.buchung_netto, m.buchung_ust), (D('200.00'), D('38.00'), D('100.00'), D('19.00')))
        daten = berechnung.vorschau(v2)
        zeile = next(z for z in daten['mieterabrechnungen'] if z['mietvertrag'] == self.v1.pk or str(z['mietvertrag']) == str(self.v1.pk))
        for feld in ('vorher_verbucht_netto', 'vorher_verbucht_ust', 'vorher_verbucht_brutto', 'buchung_netto', 'buchung_ust', 'buchung_brutto'):
            self.assertIn(feld, zeile)

    def test_steuerstatus_geaendert_ist_hindernis_und_nichts_wird_gespeichert(self):
        """Wechselt die USt-Option (oder Satz/Methode) zwischen V1 und V2, waere die Differenz sinnlos (und die Checks verletzt): Hindernis statt IntegrityError."""
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.filter(pk=self.v1.pk).update(umsatzsteuer_option=False)
        e = self.rechne(v2)
        h = [x for x in e.hindernisse if x['code'] == 'bk_korrektur_steuerstatus_geaendert']
        self.assertEqual(len(h), 1)
        self.assertEqual(h[0]['mietvertrag_id'], self.v1.pk)
        with self.assertRaises(berechnung.BKAbrechnungHindernisse):
            berechnung.berechne(v2, self.user)
        self.assertFalse(MietBKMieterabrechnung.objects.filter(abrechnung=v2).exists())

    def test_satzwechsel_ist_ebenfalls_hindernis(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.filter(pk=self.v1.pk).update(ust_satz=D('7.00'))
        self.assertIn('bk_korrektur_steuerstatus_geaendert', [h['code'] for h in self.rechne(v2).hindernisse])

    def test_ohne_aenderung_kein_steuerstatus_hindernis(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        self.assertNotIn('bk_korrektur_steuerstatus_geaendert', [h['code'] for h in self.rechne(v2).hindernisse])


def _hash_wie_6b(abrechnung, positionen, ergebnis):
    """Referenz: der Vorschau-Hash exakt wie in Stufe 6b (ohne den Schluessel 'vorher'; Kopie der damaligen Struktur)."""
    f = berechnung._f
    daten = {
        'kostenbasis': abrechnung.kostenbasis_hash,
        'zeitraum': [abrechnung.zeitraum_von.isoformat(), abrechnung.zeitraum_bis.isoformat()],
        'positionen': sorted(
            [str(p.pk), p.kontonummer, p.quelle, p.schluessel, f(p.betrag_netto), f(p.betrag_brutto), (p.herkunft or {}).get('externe_verteilung')]
            for p in positionen
        ),
        'abschnitte': sorted(
            [str(a.einheit.pk), str(a.mietvertrag.pk) if a.mietvertrag else '', a.von.isoformat(), a.bis.isoformat(), a.tage, a.personen]
            for a in ergebnis.abschnitte
        ),
        'mieter': sorted(
            [str(m.mietvertrag.pk), str(m.personenkonto_id or ''), m.umsatzsteuer_option, f(m.ust_satz), m.buchungsmethode, m.mietverhaeltnis_art, m.von.isoformat(), m.bis.isoformat(),
             m.tage, f(m.kosten_netto), f(m.kosten_ust), f(m.kosten_brutto), f(m.vz_soll_netto), f(m.vz_soll_ust),
             f(m.vz_altsystem_netto), f(m.vz_altsystem_ust), m.vz_altsystem_begruendung, f(m.ergebnis_netto), f(m.ergebnis_ust),
             f(m.ergebnis_brutto),
             sorted([str(p.kostenposition_id), f(p.anteil.wert_nutzer), f(p.anteil.wert_gesamt), p.anteil.tage, f(p.anteil.anteil),
                     f(p.anteil.betrag_netto), f(p.anteil.betrag_brutto)] for p in m.positionen)]
            for m in ergebnis.mieter
        ),
        'summen': [f(ergebnis.summe_kosten), f(ergebnis.summe_umgelegt), f(ergebnis.summe_vermieteranteil), f(ergebnis.vermieter_netto)],
    }
    text = json.dumps(daten, sort_keys=True, separators=(',', ':'), ensure_ascii=True, cls=DjangoJSONEncoder)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


class VorschauHashTest(StandBasis):

    def test_version_1_hash_ist_byte_gleich_zu_6b(self):
        abr = self.abrechnung()
        self.halb(abr, '1400.00', '266.00')
        self.altsystem(abr, self.v1, '1200.00', '228.00')
        e = self.rechne(abr)
        self.assertEqual(e.vorschau_hash, _hash_wie_6b(abr, e and sorted(
            abr.kostenpositionen.filter(umlegen=True), key=lambda p: (p.kontonummer, p.bezeichnung, str(p.pk))), e))
        self.assertEqual(len(e.vorschau_hash), 64)

    def test_version_1_hash_bleibt_nach_berechnen_und_verbuchen_gleich(self):
        abr = self.version1()
        gespeichert = abr.vorschau_hash
        self.setze_fest(abr, 'verbucht')
        self.assertEqual(self.rechne(abr).vorschau_hash, gespeichert)

    def test_korrekturversion_bekommt_den_schluessel_vorher(self):
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        e = self.rechne(v2)
        positionen = sorted(v2.kostenpositionen.filter(umlegen=True), key=lambda p: (p.kontonummer, p.bezeichnung, str(p.pk)))
        self.assertNotEqual(e.vorschau_hash, _hash_wie_6b(v2, positionen, e))                 # 6b-Struktur allein reicht nicht mehr
        self.assertEqual(set(e.vorher), {self.v1.pk, self.v2.pk})

    def test_vorher_aendert_den_hash_der_korrekturversion(self):
        """Aendert sich das bisher Verbuchte (hier: die Vorversion am Guard vorbei), aendert sich der Hash der Korrektur - die Vorschau ist dann veraltet."""
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1500.00', '285.00')
        vorher = self.rechne(v2).vorschau_hash
        self.assertEqual(self.rechne(v2).vorschau_hash, vorher)                              # stabil
        QuerySet(MietBKMieterabrechnung).filter(abrechnung=v1, mietvertrag=self.v1).update(
            ergebnis_netto=D('250.00'), ergebnis_ust=D('47.50'), ergebnis_brutto=D('297.50'),
            buchung_netto=D('250.00'), buchung_ust=D('47.50'), buchung_brutto=D('297.50'),
        )
        self.assertNotEqual(self.rechne(v2).vorschau_hash, vorher)

    def test_gleiche_zahlen_ohne_vorgaenger_anderer_hash_als_mit(self):
        """Der Schluessel 'vorher' steckt nur in Korrekturversionen: dieselbe Abrechnung mit und ohne ``ersetzt`` hat verschiedene Hashes."""
        v1 = self.setze_fest(self.version1(), 'verbucht')
        v2 = self.korrekturversion(v1, '1400.00', '266.00')
        positionen = sorted(v2.kostenpositionen.filter(umlegen=True), key=lambda p: (p.kontonummer, p.bezeichnung, str(p.pk)))
        e = self.rechne(v2)
        self.assertEqual(e.vorschau_hash, self.rechne(v2).vorschau_hash)
        self.assertNotEqual(e.vorschau_hash, _hash_wie_6b(v2, positionen, e))
