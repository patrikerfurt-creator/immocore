"""Stufe 5a-2a (E5): HARTE SPERRE verbuchter USt-Voranmeldungszeitraeume + GoBD-Guards + WEG-Charakterisierung (F8).

Zentrale Stelle: ``Buchung.save`` (jede Neuanlage; ``objects.create`` ruft ``save``) bzw. ``BuchungQuerySet.bulk_create``,
Logik in ``ust_voranmeldung_sperre_service``. Gesperrt ist die NEUANLAGE einer Buchung mit steuer_kz
``ust_pflichtig``/``ust_frei_4_12`` oder einem Sachkonto-Bein 1776/1576 in einem Zeitraum mit aktiver Voranmeldung desselben
Objekts. NICHT gesperrt: ``nicht_steuerbar`` ohne 1776-Bein, Buchungen ohne Steuerbezug, andere Objekte, andere Zeitraeume,
die Verrechnungsbuchungen der Voranmeldung selbst, WEG-Objekte.
"""
import re
from datetime import date
from pathlib import Path
from unittest import mock

from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.buchhaltung.models import (
    Buchung, MietRuecklastschriftHinweis, MietSollstellung, MietZahlung,
)
from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an, storniere_miet_sollstellung
from apps.buchhaltung.services.miet_sollstellungslauf_service import fuehre_aus
from apps.buchhaltung.services.miet_zahlung_service import (
    erfasse_miet_zahlung, ruecklastschrift_miet_zahlung, storniere_miet_zahlung, verrechne_guthaben,
)
from apps.buchhaltung.services.ust_voranmeldung_sperre_service import (
    MSG_BUCHUNG_UST_VORANMELDUNG, UStZeitraumGesperrt, pruefe_buchung_nicht_ust_voranmeldung,
)
from apps.buchhaltung.tests.miet_basis import D, SERVICE, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_lastschrift_hilfen import LsIstBasis
from apps.buchhaltung.tests.miet_zahlung_hilfen import FEB, MAERZ, Z1
from apps.buchhaltung.tests.test_miet_ruecklastschrift_bestaetigen import _BestMixin
from apps.buchhaltung.tests.ust_va_hilfen import FEB_BIS, FEB_VON, MAR_BIS, MAR_VON, VaBasis, VaIstBasis, VaMixin
from apps.konten.models import Konto

BEREITS = 'abgeschlossen'
HINWEIS_ABLAUF = 'zuerst die Voranmeldung stornieren, dann buchen, dann berichtigt neu verbuchen'


class _Sperre:
    """Hilfen fuer die Sperr-Tests (Mixin)."""

    def rohbuchung(self, soll='18000', haben='1776', betrag='50.00', datum=date(2027, 2, 12), objekt=None, wj=None, **kw):
        objekt, wj = objekt or self.objekt, wj or self.wj
        return Buchung.objects.create(
            objekt=objekt, buchungsart=self.ba('098'), betrag=D(betrag),
            soll_konto=Konto.objects.get(wirtschaftsjahr=wj, kontonummer=soll) if soll else None,
            haben_konto=Konto.objects.get(wirtschaftsjahr=wj, kontonummer=haben) if haben else None,
            buchungsdatum=datum, wirtschaftsjahr=wj, status=kw.pop('status', 'festgeschrieben'),
            erstellt_von=self.user, **kw,
        )

    def assert_gesperrt(self, ctx, hinweis=True):
        text = ' '.join(ctx.exception.messages)
        self.assertIn(BEREITS, text)
        if hinweis:
            self.assertIn(HINWEIS_ABLAUF.lower(), text.lower())
        self.assertIn('Umsatzsteuer-Voranmeldung', text)

    def zaehler(self):
        return (Buchung.objects.count(), MietSollstellung.objects.count(), MietZahlung.objects.count())


class SperreSollTest(_Sperre, VaBasis):
    """Soll-Objekt: Sollstellung/Lauf/Storno und generische Buchungen."""

    def setUp(self):
        super().setUp()
        self.sollstellung(FEB)
        self.va = self.verbuche()
        self.vorher = self.zaehler()

    # --- Sollstellung / Sollstellungslauf ---------------------------------------------------------------
    def test_sollstellung_mit_leistung_von_im_zeitraum_gesperrt_atomar(self):
        mv2 = self.neuer_vertrag()
        with self.assertRaises(UStZeitraumGesperrt) as ctx:
            legt_miet_sollstellung_an(mv2, FEB, user=self.user)
        self.assert_gesperrt(ctx)
        self.assertEqual(self.zaehler(), self.vorher)                    # keine Teilanlage (Kopf, Positionen, Buchungen)

    def test_sollstellungslauf_meldet_fehler_je_vertrag_ohne_500(self):
        self.neuer_vertrag()
        ergebnis = fuehre_aus(self.objekt, FEB, self.user)
        self.assertEqual(ergebnis['erzeugt'], [])
        self.assertEqual(len(ergebnis['fehler']), 1)
        self.assertIn(BEREITS, str(ergebnis['fehler'][0]))
        self.assertEqual(MietSollstellung.objects.count(), self.vorher[1])
        self.assertEqual(Buchung.objects.count(), self.vorher[0])

    def test_sollstellungslauf_rest_200_mit_fehlerliste(self):
        self.neuer_vertrag()
        client = APIClient()
        client.force_authenticate(self.user)
        resp = client.post('/api/v1/miet-laeufe/ausfuehren/', {'objekt': str(self.objekt.id), 'periode': '2027-02-01'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        daten = resp.json()
        self.assertEqual(daten['erzeugt'], 0)
        self.assertIn(BEREITS, str(daten['fehler']))
        self.assertEqual(Buchung.objects.count(), self.vorher[0])

    def test_sollstellung_anderer_monat_nicht_gesperrt(self):
        self.sollstellung(MAERZ, mv=self.mv)
        self.assertEqual(MietSollstellung.objects.count(), self.vorher[1] + 1)

    # --- Storno-Gegenbuchungen -----------------------------------------------------------------------------
    def test_storno_sollstellung_heute_nach_zeitraum_nicht_gesperrt(self):
        """Regelfall: Datum = max(Original, heute) liegt nach dem Zeitraum (bis < heute) -> Storno bucht in den aktuellen Zeitraum."""
        ss = MietSollstellung.objects.get(mietvertrag=self.mv, periode=FEB)
        storniere_miet_sollstellung(ss, self.user, 'Test')
        gegen = Buchung.objects.filter(miet_sollstellung=ss, storno_von__isnull=False)
        self.assertEqual(gegen.count(), 4)
        self.assertEqual({b.buchungsdatum for b in gegen}, {date(2027, 12, 15)})

    def test_storno_sollstellung_kuenstlich_im_zeitraum_gesperrt(self):
        ss = MietSollstellung.objects.get(mietvertrag=self.mv, periode=FEB)
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 2, 20)):
            with self.assertRaises(UStZeitraumGesperrt) as ctx:
                storniere_miet_sollstellung(ss, self.user, 'Test')
        self.assert_gesperrt(ctx)
        ss.refresh_from_db()
        self.assertIsNone(ss.storniert_am)
        self.assertEqual(Buchung.objects.count(), self.vorher[0])

    # --- generische / manuelle Buchung ----------------------------------------------------------------------------
    def test_manuelle_buchung_1776_gesperrt(self):
        with self.assertRaises(UStZeitraumGesperrt) as ctx:
            self.rohbuchung('18000', '1776')
        self.assert_gesperrt(ctx)
        self.assertEqual(Buchung.objects.count(), self.vorher[0])

    def test_manuelle_buchung_1576_gesperrt(self):
        with self.assertRaises(UStZeitraumGesperrt):
            self.rohbuchung('1576', '18000')

    def test_manuelle_buchung_mit_steuerschluessel_gesperrt(self):
        for kz in ('ust_pflichtig', 'ust_frei_4_12'):
            with self.subTest(kz=kz), self.assertRaises(UStZeitraumGesperrt):
                self.rohbuchung('18000', '41500', steuer_kz=kz)

    def test_entwurf_wird_ebenfalls_gesperrt(self):
        with self.assertRaises(UStZeitraumGesperrt):
            self.rohbuchung('18000', '1776', status='entwurf')

    def test_bulk_create_wird_ebenfalls_geprueft(self):
        b = Buchung(
            objekt=self.objekt, betrag=D('5.00'), soll_konto=self.konto('18000'), haben_konto=self.konto('1776'),
            buchungsdatum=date(2027, 2, 12), wirtschaftsjahr=self.wj, status='festgeschrieben',
        )
        with self.assertRaises(UStZeitraumGesperrt):
            Buchung.objects.bulk_create([b])
        self.assertEqual(Buchung.objects.count(), self.vorher[0])
        ok = Buchung(
            objekt=self.objekt, betrag=D('5.00'), soll_konto=self.konto('18000'), haben_konto=self.konto('41500'),
            buchungsdatum=date(2027, 2, 12), wirtschaftsjahr=self.wj, status='festgeschrieben',
        )
        Buchung.objects.bulk_create([ok])
        self.assertEqual(Buchung.objects.count(), self.vorher[0] + 1)

    def test_im_code_gibt_es_kein_buchung_bulk_create(self):
        """Absicherung der Annahme 'alle Pfade laufen ueber Buchung.save': kein Buchung-bulk_create ausser dem geprueften."""
        wurzel = Path(__file__).resolve().parents[2]
        for datei in wurzel.rglob('*.py'):
            if '/tests/' in str(datei) or '/migrations/' in str(datei) or datei.name.startswith('test'):
                continue
            text = datei.read_text(encoding='utf-8')
            self.assertIsNone(re.search(r'\bBuchung\.objects\.bulk_(create|update)', text), datei)

    def test_entwurf_nachtraeglich_relevant_machen_gesperrt(self):
        """Ein Entwurf ohne Steuerbezug darf nicht nachtraeglich auf 1776 umgeschrieben werden (Umgehung per Update)."""
        entwurf = self.rohbuchung('18000', '41500', datum=date(2027, 2, 12), status='entwurf')
        entwurf.haben_konto = self.konto('1776')
        with self.assertRaises(UStZeitraumGesperrt):
            entwurf.save()
        entwurf.refresh_from_db()
        self.assertEqual(entwurf.haben_konto.kontonummer, '41500')

    def test_bestehende_buchung_im_zeitraum_darf_weiter_gespeichert_werden(self):
        b = Buchung.objects.filter(miet_sollstellung__isnull=False, haben_konto__kontonummer='1776').first()
        b.status = 'storniert'
        b.save(update_fields=['status'])                                 # kein Neuanlage-Fall, keine Sperre
        b.refresh_from_db()
        self.assertEqual(b.status, 'storniert')

    def test_nicht_gesperrt_nicht_steuerbar_andere_zeitraeume_und_objekte(self):
        """Dokumentiert: nicht_steuerbar (Nebenforderung ohne 1776-Bein) und steuerlich neutrale Buchungen sind NICHT gesperrt."""
        self.rohbuchung('18000', '41600', steuer_kz='nicht_steuerbar')              # Nebenforderung
        self.rohbuchung('18000', '41500')                                            # kein Steuerbezug
        self.rohbuchung('18000', '1776', datum=date(2027, 3, 1))                     # anderer Zeitraum (Maerz)
        self.rohbuchung('18000', '1776', datum=date(2027, 1, 31))                    # Zeitraum davor
        anderes = lege_objekt('990499')
        wj2 = lege_wj(anderes)
        Konto.objects.create(wirtschaftsjahr=wj2, kontonummer='18000', kontoname='Bank')
        self.rohbuchung('18000', '1776', objekt=anderes, wj=wj2)                     # anderes Objekt
        self.assertEqual(Buchung.objects.count(), self.vorher[0] + 5)

    def test_verrechnungsbuchung_der_voranmeldung_ist_ausgenommen(self):
        b = self.rohbuchung('1776', '1780', betrag='1.00', ust_voranmeldung=self.va)
        self.assertEqual(b.ust_voranmeldung_id, self.va.id)

    def test_nach_storno_der_voranmeldung_wieder_buchbar_und_neu_verbuchbar(self):
        self.storniere(self.va)
        b = self.rohbuchung('18000', '1776', steuer_kz='ust_pflichtig', ust_satz=D('19.00'))
        self.assertIsNotNone(b.pk)
        self.sollstellung(FEB, mv=self.neuer_vertrag())
        neu = self.verbuche(berichtigung=True)
        self.assertEqual(neu.ersetzt_id, self.va.id)
        with self.assertRaises(UStZeitraumGesperrt):                                 # und wieder zu
            self.rohbuchung('18000', '1776')

    def test_quartals_voranmeldung_sperrt_alle_drei_monate(self):
        self.storniere(self.va)
        self.verbuche(date(2027, 1, 1), MAR_BIS)
        for datum in (date(2027, 1, 5), date(2027, 2, 12), date(2027, 3, 31)):
            with self.subTest(datum=datum), self.assertRaises(UStZeitraumGesperrt):
                self.rohbuchung('18000', '1776', datum=datum)
        self.rohbuchung('18000', '1776', datum=date(2027, 4, 1))                    # Folgetag ok

    # --- REST: kein 500 -----------------------------------------------------------------------------------------
    def api_client(self):
        c = APIClient()
        c.force_authenticate(self.user)
        return c

    def test_rest_manuelle_buchung_400_mit_meldung(self):
        payload = {
            'objekt': str(self.objekt.id), 'betrag': '50.00', 'soll_konto': str(self.konto('18000').id),
            'haben_konto': str(self.konto('1776').id), 'buchungsdatum': '2027-02-12', 'status': 'entwurf',
            'buchungstext': 'Test', 'wirtschaftsjahr': str(self.wj.id),
        }
        resp = self.api_client().post('/api/v1/buchungen/', payload, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(BEREITS, resp.json()['error'])
        self.assertEqual(Buchung.objects.count(), self.vorher[0])

    def test_rest_ust_voranmeldung_feld_ist_nicht_setzbar_keine_umgehung(self):
        payload = {
            'objekt': str(self.objekt.id), 'betrag': '50.00', 'soll_konto': str(self.konto('18000').id),
            'haben_konto': str(self.konto('1776').id), 'buchungsdatum': '2027-02-12', 'status': 'entwurf',
            'wirtschaftsjahr': str(self.wj.id), 'ust_voranmeldung': str(self.va.id),
        }
        resp = self.api_client().post('/api/v1/buchungen/', payload, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Buchung.objects.count(), self.vorher[0])

    def test_rest_neutrale_buchung_nicht_betroffen(self):
        payload = {
            'objekt': str(self.objekt.id), 'betrag': '50.00', 'soll_konto': str(self.konto('18000').id),
            'haben_konto': str(self.konto('41500').id), 'buchungsdatum': '2027-02-12', 'status': 'entwurf',
            'wirtschaftsjahr': str(self.wj.id),
        }
        resp = self.api_client().post('/api/v1/buchungen/', payload, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_rest_patch_entwurf_auf_1776_umschreiben_400(self):
        entwurf = self.rohbuchung('18000', '41500', status='entwurf')
        resp = self.api_client().patch(
            f'/api/v1/buchungen/{entwurf.id}/', {'haben_konto': str(self.konto('1776').id)}, format='json',
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(BEREITS, resp.json()['error'])


class SperreGuardTest(_Sperre, VaBasis):
    """D) Guards: Verrechnungsbuchungen sind gegen generischen Storno, neu_buchen, PUT/PATCH/DELETE geschuetzt."""

    def setUp(self):
        super().setUp()
        self.sollstellung(FEB)
        self.va = self.verbuche()
        self.vb = self.verrechnungsbuchungen(self.va)[0]
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def test_guard_funktion(self):
        with self.assertRaises(ValidationError) as ctx:
            pruefe_buchung_nicht_ust_voranmeldung(self.vb)
        self.assertEqual(ctx.exception.messages, [MSG_BUCHUNG_UST_VORANMELDUNG])
        self.assertIn('nur über die Voranmeldung stornieren', MSG_BUCHUNG_UST_VORANMELDUNG)
        pruefe_buchung_nicht_ust_voranmeldung(Buchung.objects.filter(ust_voranmeldung__isnull=True).first())   # kein Fehler

    def assert_400(self, resp):
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('nur über die Voranmeldung stornieren', resp.json()['error'])

    def test_generischer_storno_400(self):
        n = Buchung.objects.count()
        self.assert_400(self.api.post(f'/api/v1/buchungen/{self.vb.id}/stornieren/', {}, format='json'))
        self.assertEqual(Buchung.objects.count(), n)
        self.vb.refresh_from_db()
        self.assertEqual(self.vb.status, 'festgeschrieben')

    def test_neu_buchen_400(self):
        Buchung.objects.filter(pk=self.vb.pk).update(status='storniert')
        n = Buchung.objects.count()
        self.assert_400(self.api.post(f'/api/v1/buchungen/{self.vb.id}/neu-buchen/', {}, format='json'))
        self.assertEqual(Buchung.objects.count(), n)

    def test_put_patch_delete_400(self):
        self.assert_400(self.api.patch(f'/api/v1/buchungen/{self.vb.id}/', {'buchungstext': 'x'}, format='json'))
        self.assert_400(self.api.put(f'/api/v1/buchungen/{self.vb.id}/', {'buchungstext': 'x'}, format='json'))
        self.assert_400(self.api.delete(f'/api/v1/buchungen/{self.vb.id}/'))
        self.assertTrue(Buchung.objects.filter(pk=self.vb.pk).exists())

    def test_andere_buchungen_weiter_stornierbar(self):
        """Gegenprobe: eine normale Buchung (hier ausserhalb jeder Voranmeldung) ist weiter generisch stornierbar."""
        b = self.rohbuchung('18000', '41500', datum=date(2027, 4, 2))
        resp = self.api.post(f'/api/v1/buchungen/{b.id}/stornieren/', {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)


class SperreIstTest(_Sperre, VaIstBasis):
    """Ist-Objekt: Zahlung, Guthaben-Verrechnung, Storno, Guthaben-Kopf (nicht gesperrt)."""

    def test_zahlung_mit_datum_im_zeitraum_gesperrt_atomar(self):
        self.sollstellung(FEB)
        self.verbuche()                                                    # Nullmeldung: Ist, noch keine Zahlung
        vorher = self.zaehler()
        with self.assertRaises(UStZeitraumGesperrt) as ctx:
            self.zahle('1428.00', Z1)
        self.assert_gesperrt(ctx)
        self.assertEqual(self.zaehler(), vorher)                           # auch der Kopf (Bank an Mieter) ist zurueckgerollt

    def test_zahlung_im_folgemonat_nicht_gesperrt(self):
        self.sollstellung(FEB)
        self.verbuche()
        z = self.zahle('1428.00', date(2027, 3, 5))
        self.assertEqual(z.status, 'aktiv')

    def test_guthaben_zahlung_ohne_sollstellung_im_zeitraum_nicht_gesperrt(self):
        """Dokumentiert: eine Zahlung ohne Zuordnung (Guthaben) ist nur Kopfbuchung (steuer_kz '') -> nicht gesperrt."""
        self.verbuche()
        z = self.zahle('1428.00', Z1)                                      # keine Sollstellung -> reines Guthaben
        self.assertEqual(z.guthaben, D('1428.00'))

    def test_guthaben_verrechnung_zum_datum_im_zeitraum_gesperrt(self):
        z = self.zahle('1428.00', date(2027, 1, 20))                       # Guthaben im Januar
        self.sollstellung(FEB)
        self.verbuche()                                                    # Februar abgeschlossen (Nullmeldung)
        vorher = self.zaehler()
        with self.assertRaises(UStZeitraumGesperrt) as ctx:
            verrechne_guthaben(z, self.user, date(2027, 2, 20))
        self.assert_gesperrt(ctx)
        self.assertEqual(self.zaehler(), vorher)
        verrechne_guthaben(z, self.user, date(2027, 3, 8))                 # Maerz ist offen
        self.assertEqual(self.ss_neu(MietSollstellung.objects.get(mietvertrag=self.mv, periode=FEB)).ist_betrag, D('1428.00'))

    def test_storno_der_zahlung_im_zeitraum_kuenstlich_gesperrt_regelfall_nicht(self):
        self.sollstellung(FEB)
        z = self.zahle('1428.00', Z1)
        va = self.verbuche()
        self.assertEqual(va.ust_betrag, D('228.00'))
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 2, 20)):
            with self.assertRaises(UStZeitraumGesperrt):
                storniere_miet_zahlung(z, 'Test', self.user)
        z.refresh_from_db()
        self.assertEqual(z.status, 'aktiv')
        storniere_miet_zahlung(z, 'Test', self.user)                      # heute = 15.12. -> Gegenbuchung im Dezember
        z.refresh_from_db()
        self.assertEqual(z.status, 'storniert')

    def test_sollstellung_im_zeitraum_ist_methode_nicht_gesperrt(self):
        """Ist-Methode: die Sollstellung hat keine Sachbuchung (nur Nebenbuch) -> keine Sperre; Dokumentation."""
        self.verbuche()
        self.sollstellung(FEB)
        self.assertEqual(MietSollstellung.objects.filter(periode=FEB).count(), 1)


class SperreLastschriftTest(_Sperre, VaMixin, LsIstBasis):
    """Ruecklastschrift mit zurueckdatiertem ruecklastschrift_datum in einen verbuchten Zeitraum."""

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()
        self.lauf1 = self.lauf()
        self.z = self.zahlung_zu(self.lauf1)

    def test_ruecklastschrift_zurueckdatiert_gesperrt_regelfall_nicht(self):
        va = self.verbuche()
        self.assertEqual(va.ust_betrag, D('228.00'))                        # Einzug 28.02.2027
        vorher = self.zaehler()
        with self.assertRaises(UStZeitraumGesperrt) as ctx:
            ruecklastschrift_miet_zahlung(self.z, self.user, 'AM04', date(2027, 2, 28), self.bank_konto)
        self.assert_gesperrt(ctx)
        self.assertEqual(self.zaehler(), vorher)
        self.z.refresh_from_db()
        self.assertEqual(self.z.status, 'aktiv')
        ruecklastschrift_miet_zahlung(self.z, self.user, 'AM04', date(2027, 3, 3), self.bank_konto)   # Maerz: erlaubt
        self.z.refresh_from_db()
        self.assertEqual(self.z.status, 'zurueckgegeben')


class SperreCamtGebuehrTest(_BestMixin, _Sperre, VaMixin, LsIstBasis):
    """camt.054-Rueckgabe (Bestaetigen inkl. Gebuehr) mit Buchungsdatum im verbuchten Zeitraum."""

    def test_bestaetigen_mit_datum_im_zeitraum_gesperrt_nichts_geaendert(self):
        self.verbuche()
        MietRuecklastschriftHinweis.objects.filter(pk=self.h.pk).update(buchungsdatum=date(2027, 2, 28))
        self.h.refresh_from_db()
        vorher = self.zustand()
        with self.assertRaises(UStZeitraumGesperrt) as ctx:
            self.bestaetige(gebuehr={'betrag': D('4.50'), 'grund_code': 'keine_deckung', 'beleg_hinweis': 'x'})
        self.assert_gesperrt(ctx)
        self.assertEqual(self.zustand(), vorher)

    def test_bestaetigen_rest_liefert_400_statt_500(self):
        self.verbuche()
        MietRuecklastschriftHinweis.objects.filter(pk=self.h.pk).update(buchungsdatum=date(2027, 2, 28))
        client = APIClient()
        client.force_authenticate(self.user)
        vorher = self.zustand()
        resp = client.post(
            f'/api/v1/miet-ruecklastschrift-hinweise/{self.h.pk}/bestaetigen/',
            {'modus': 'buchen', 'grund': 'Rückgabe laut Bank', 'ohne_kontoumsatz_grund': 'Umsatz noch nicht importiert'},
            format='json',
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(BEREITS, resp.json()['error'])
        self.assertEqual(self.zustand(), vorher)

    def test_bestaetigen_im_maerz_weiter_moeglich(self):
        self.verbuche()
        self.bestaetige()
        self.z.refresh_from_db()
        self.assertEqual(self.z.status, 'zurueckgegeben')


class WegUnberuehrtTest(_Sperre, VaBasis):
    """F8: WEG-Objekte haben nie eine Voranmeldung und werden von Sperre/Guards nie beruehrt."""

    def test_weg_buchungen_im_zeitraum_nie_gesperrt(self):
        self.sollstellung(FEB)
        self.verbuche()
        weg = lege_objekt('990498', typ='WEG', pflichtig=False)
        wj = lege_wj(weg)
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank')
        for kz, haben in (('ust_pflichtig', '1776'), ('ust_frei_4_12', '41500'), ('', '1776')):
            b = self.rohbuchung('18000', haben, objekt=weg, wj=wj, steuer_kz=kz)
            self.assertIsNotNone(b.pk)

    def test_weg_generischer_storno_unveraendert(self):
        weg = lege_objekt('990497', typ='WEG', pflichtig=False)
        wj = lege_wj(weg)
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank')
        b = self.rohbuchung('18000', '41500', objekt=weg, wj=wj)
        client = APIClient()
        client.force_authenticate(self.user)
        resp = client.post(f'/api/v1/buchungen/{b.id}/stornieren/', {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        b.refresh_from_db()
        self.assertEqual(b.status, 'storniert')
        self.assertEqual(Buchung.objects.filter(storno_von=b).count(), 1)

    def test_weg_ust_voranmeldung_nie_anlegbar(self):
        from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import verbuche_voranmeldung
        weg = lege_objekt('990496', typ='WEG', pflichtig=False)
        with self.assertRaises(ValidationError):
            verbuche_voranmeldung(weg, FEB_VON, FEB_BIS, 'x', self.user)
        self.assertEqual(self.anzahl_va(), 0)
