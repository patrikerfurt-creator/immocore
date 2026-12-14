"""Stufe 5a-1: USt-Voranmeldung als AUSWERTUNG (rein lesend) — Service ``werte_aus``.

Zahlenbasis (Spec § 7): Gewerbemiete 1000 + 200 netto, 19 % -> brutto 1428 (USt 228, Bemessungsgrundlage 1200).
Alle Klassifikations-Tests laufen an ECHTEN Service-Laeufen (Sollstellung, Zahlung, Storno, Ruecklastschrift,
Saldovortrag, Nebenforderung); handgebaute Buchungen nur fuer Fremdbuchungen und Fehlerfaelle.
"""
import csv
import io
from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.buchhaltung.models import Buchung, MietSollstellung, MietZahlung, MietZahlungZuordnung
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.services.miet_sollstellung_service import monatsende
from apps.buchhaltung.services.miet_zahlung_service import ruecklastschrift_miet_zahlung, storniere_miet_zahlung
from apps.buchhaltung.services.ust_voranmeldung_service import (
    KZ_ANDERE_SAETZE, UStAuswertung, ust_voranmeldung_csv, werte_aus,
)
from apps.buchhaltung.tests.miet_basis import SERVICE, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_lastschrift_hilfen import LsIstBasis
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import NfIstBasis, NfSollBasis
from apps.buchhaltung.tests.miet_saldovortrag_hilfen import SvIstBasis, SvSollBasis
from apps.buchhaltung.tests.miet_zahlung_hilfen import (
    FEB, MAERZ, Z1, Z2, IstBasis, SteuerfreiIstBasis, ZahlungsBasis,
)
from apps.konten.models import Konto

D = Decimal
FEB_VON, FEB_BIS = date(2027, 2, 1), date(2027, 2, 28)
MAR_VON, MAR_BIS = date(2027, 3, 1), date(2027, 3, 31)
Q1_VON, Q1_BIS = date(2027, 1, 1), date(2027, 3, 31)


class _Aus:
    """Mixin: Auswertungs- und Zugriffshelfer."""

    def aus(self, von=FEB_VON, bis=FEB_BIS, objekte=None) -> UStAuswertung:
        return werte_aus(objekte or [self.objekt], von, bis)

    @staticmethod
    def zeile(a, kz, art='kennzahl', satz=None):
        treffer = [z for z in a.zeilen if z.kz == kz and z.art == art and (satz is None or z.ust_satz == satz)]
        assert len(treffer) == 1, (kz, art, satz, [(z.kz, z.art, z.ust_satz) for z in a.zeilen])
        return treffer[0]

    @staticmethod
    def abst(a, nummer):
        return [x for x in a.abstimmungen if x.nummer == nummer]

    def assert_kein_fehler(self, a):
        fehler = [(x.kennung, x.text) for x in a.abstimmungen if x.status == 'fehler']
        self.assertEqual(fehler, [])

    def assert_kz81(self, a, bmg, steuer):
        z = self.zeile(a, '81')
        self.assertEqual((z.bemessungsgrundlage_exakt, z.steuer), (D(bmg), D(steuer)))
        return z


# ---------------------------------------------------------------------------
# T1: Soll-Methode, steuerpflichtig
# ---------------------------------------------------------------------------

class SollSteuerpflichtigTest(_Aus, ZahlungsBasis):

    def test_t1_lauf_kz81_bmg_1200_ust_228_abstimmung_ok(self):
        self.sollstellung(FEB)
        a = self.aus()
        z = self.assert_kz81(a, '1200.00', '228.00')
        self.assertEqual((z.bemessungsgrundlage, z.steuer_elster, z.ust_satz), (D('1200'), D('228.00'), D('19')))
        self.assertEqual([x.status for x in a.abstimmungen], ['ok'] * len(a.abstimmungen))
        self.assertEqual({x.nummer for x in a.abstimmungen}, {1, 2, 3, 4, 5, 7})      # 7 = Vorsteuer (5b-2)
        self.assertEqual(self.zeile(a, '86').bemessungsgrundlage_exakt, D('0'))
        self.assertEqual(self.zeile(a, '48').bemessungsgrundlage_exakt, D('0'))
        self.assertEqual((a.zeitraum_art, a.von, a.bis), ('monat', FEB_VON, FEB_BIS))

    def test_t1_kz66_null_ohne_vorsteuer_mit_hinweis_und_kz83_beitrag(self):
        self.sollstellung(FEB)
        a = self.aus()
        self.assertEqual(self.zeile(a, '66').steuer, D('0.00'))
        self.assertIn('Steuerschlüssel vorsteuer', self.zeile(a, '66').quelle)       # 5b-2: echte Quelle statt „nicht erfasst“
        self.assertTrue(any('NICHT enthalten' in h and 'WKZ' in h for h in a.hinweise))
        self.assertEqual(self.zeile(a, '83', art='beitrag').steuer, D('228.00'))
        self.assertTrue(any('Kz 83 ist nur der Beitrag' in h for h in a.hinweise))
        self.assertTrue(any('§ 13b' in h for h in a.hinweise))
        self.assertTrue(any('Kz 39' in h for h in a.hinweise))

    def test_zahlung_bei_soll_methode_aendert_nichts(self):
        self.sollstellung(FEB)
        vorher = self.aus()
        self.zahle('1428.00', Z1)
        nachher = self.aus()
        self.assertEqual(vorher.zeilen, nachher.zeilen)
        self.assertEqual(nachher.nachmeldungen, ())
        self.assert_kein_fehler(nachher)

    def test_anderer_monat_leer_und_quartal_summiert(self):
        self.sollstellung(FEB)
        self.sollstellung(MAERZ)
        self.assert_kz81(self.aus(MAR_VON, MAR_BIS), '1200.00', '228.00')
        a = self.aus(Q1_VON, Q1_BIS)
        self.assertEqual(a.zeitraum_art, 'quartal')
        self.assert_kz81(a, '2400.00', '456.00')
        self.assert_kz81(self.aus(date(2027, 4, 1), date(2027, 4, 30)), '0.00', '0.00')

    def test_fristen_und_versteuerungshinweis(self):
        a = self.aus()
        self.assertEqual((a.frist, a.frist_dauerfristverlaengerung), (date(2027, 3, 10), date(2027, 4, 10)))
        self.assertTrue(any('Soll-Versteuerung' in h for h in a.hinweise))
        dez = self.aus(date(2027, 12, 1), date(2027, 12, 31))
        self.assertEqual((dez.frist, dez.frist_dauerfristverlaengerung), (date(2028, 1, 10), date(2028, 2, 10)))
        self.assertEqual(self.aus(date(2027, 10, 1), date(2027, 12, 31)).frist, date(2028, 1, 10))
        self.assertEqual(self.aus(Q1_VON, Q1_BIS).frist, date(2027, 4, 10))

    def test_kz_tabelle_nennt_pruefhinweis_formular(self):
        a = self.aus()
        self.assertTrue(any('UStVA-Formular des Anmeldejahres' in h for h in a.hinweise))
        from apps.buchhaltung.services import ust_voranmeldung_service as modul
        quelltext = open(modul.__file__, encoding='utf-8').read()
        self.assertIn('gegen UStVA-Formular des Anmeldejahres prüfen', quelltext)
        self.assertNotIn('18 Abs. 2', quelltext)                                            # keine Schwellenwerte

    def test_auswertung_ist_unveraenderlich_und_dict(self):
        self.sollstellung(FEB)
        a = self.aus()
        with self.assertRaises(Exception):
            a.von = date(2000, 1, 1)
        d = a.als_dict()
        self.assertIsInstance(d['zeilen'], list)
        self.assertEqual(d['von'], FEB_VON)
        kz81 = [z for z in d['zeilen'] if z['kz'] == '81'][0]
        self.assertEqual(kz81['steuer'], D('228.00'))
        self.assertEqual(d['nachmeldungen'], [])
        self.assertEqual(d['j2']['ist'], [])


# ---------------------------------------------------------------------------
# T2: Ist-Methode mit Teilzahlungen ueber zwei Monate
# ---------------------------------------------------------------------------

class IstTeilzahlungenTest(_Aus, IstBasis):

    def test_t2_zuordnung_nach_zahlungsmonat(self):
        self.sollstellung(FEB)
        z1 = self.zahle('500.00', Z1)
        z2 = self.zahle('500.00', Z2)
        z3 = self.zahle('428.00', date(2027, 3, 5))
        feb, mar = self.aus(FEB_VON, FEB_BIS), self.aus(MAR_VON, MAR_BIS)

        def ust(zahlungen):
            return sum((zu.ust_teil for z in zahlungen for zu in self.zuordnungen(z)), D('0.00'))
        ust_feb, ust_mar = ust([z1, z2]), ust([z3])
        self.assertEqual(ust_feb + ust_mar, D('228.00'))
        self.assertGreater(ust_feb, 0)
        self.assertGreater(ust_mar, 0)
        self.assert_kz81(feb, D('1000.00') - ust_feb, ust_feb)
        self.assert_kz81(mar, D('428.00') - ust_mar, ust_mar)
        # Summe ueber das Quartal = voller Vertrag
        q1 = self.aus(Q1_VON, Q1_BIS)
        self.assert_kz81(q1, '1200.00', '228.00')
        for a in (feb, mar, q1):
            self.assert_kein_fehler(a)
        self.assertEqual([x.status for x in self.abst(feb, 4)], ['ok', 'ok'])

    def test_ist_ohne_zahlung_ist_leer(self):
        self.sollstellung(FEB)
        self.assert_kz81(self.aus(), '0.00', '0.00')

    def test_hinweis_ist_versteuerung_paragraph_20(self):
        a = self.aus()
        self.assertTrue(any('Ist-Versteuerung' in h and '§ 20 UStG' in h for h in a.hinweise))

    def test_abstimmung_nebenbuch_erkennt_abweichung_zuordnung(self):
        self.sollstellung(FEB)
        z = self.zahle('1428.00', Z1)
        zu = self.zuordnungen(z)[0]
        MietZahlungZuordnung.objects.filter(pk=zu.pk).update(
            ust_teil=zu.ust_teil + D('1.00'), netto_teil=zu.netto_teil - D('1.00'),
        )
        a = self.aus()
        self.assertEqual([x.status for x in self.abst(a, 4)], ['ok', 'fehler'])

    def test_guthaben_verrechnung_zaehlt_zum_verrechnungsdatum(self):
        z = self.zahle('1428.00', Z1)               # Guthaben (keine Sollstellung)
        self.assert_kz81(self.aus(), '0.00', '0.00')
        self.sollstellung(FEB)
        from apps.buchhaltung.services.miet_zahlung_service import verrechne_guthaben
        verrechne_guthaben(z, self.user, date(2027, 3, 8))
        self.assert_kz81(self.aus(FEB_VON, FEB_BIS), '0.00', '0.00')
        mar = self.aus(MAR_VON, MAR_BIS)
        self.assert_kz81(mar, '1200.00', '228.00')
        self.assert_kein_fehler(mar)


# ---------------------------------------------------------------------------
# T3: steuerfreier Vertrag -> Kz 48
# ---------------------------------------------------------------------------

class SteuerfreiTest(_Aus, SteuerfreiIstBasis):

    def test_t3_ist_steuerfrei_kz48(self):
        self.sollstellung(FEB)
        self.assertEqual(self.zeile(self.aus(), '48').bemessungsgrundlage_exakt, D('0'))
        self.zahle('1200.00', Z1)
        a = self.aus()
        z = self.zeile(a, '48')
        self.assertEqual((z.bemessungsgrundlage_exakt, z.bemessungsgrundlage), (D('1200.00'), D('1200')))
        self.assert_kz81(a, '0.00', '0.00')
        self.assertEqual(self.zeile(a, '48', art='davon').bemessungsgrundlage_exakt, D('0'))
        self.assert_kein_fehler(a)

    def test_t3_soll_steuerfreier_vertrag_im_pflichtigen_objekt(self):
        self.objekt.umsatzsteuer_pflichtig = True
        self.objekt.versteuerung = 'soll'
        self.objekt.save(update_fields=['umsatzsteuer_pflichtig', 'versteuerung'])
        mv = self.neuer_vertrag(option=False)
        self.sollstellung(FEB, mv=mv)
        a = self.aus()
        self.assertEqual(self.zeile(a, '48').bemessungsgrundlage_exakt, D('1200.00'))
        self.assert_kz81(a, '0.00', '0.00')
        self.assert_kein_fehler(a)


# ---------------------------------------------------------------------------
# T4: Saldovortrag
# ---------------------------------------------------------------------------

class SaldovortragIstTest(_Aus, SvIstBasis):

    def test_t4_ist_davon_saldovortrag_im_zahlungsmonat(self):
        self.vortrag('300.00', '100.00')
        a = self.aus()
        self.assertEqual(self.zeile(a, '48').bemessungsgrundlage_exakt, D('0'))
        self.zahle('400.00', Z1)
        a = self.aus()
        self.assertEqual(self.zeile(a, '48').bemessungsgrundlage_exakt, D('400.00'))
        self.assertEqual(self.zeile(a, '48', art='davon').bemessungsgrundlage_exakt, D('400.00'))
        self.assert_kein_fehler(a)
        # Vormonat unberuehrt
        self.assertEqual(self.zeile(self.aus(date(2027, 1, 1), date(2027, 1, 31)), '48').bemessungsgrundlage_exakt, D('0'))

    def test_t4_miete_und_saldovortrag_gemischt(self):
        self.vortrag('300.00', '100.00')
        self.sollstellung(MAERZ)
        self.zahle('1600.00', date(2027, 3, 5))      # aelteste zuerst: Vortrag 400, dann Miete Maerz 1200
        a = self.aus(MAR_VON, MAR_BIS)
        self.assertEqual(self.zeile(a, '48').bemessungsgrundlage_exakt, D('1600.00'))
        self.assertEqual(self.zeile(a, '48', art='davon').bemessungsgrundlage_exakt, D('400.00'))

    def test_t4_storno_der_zahlung_bringt_davon_zeile_zurueck(self):
        self.vortrag('300.00', '100.00')
        z = self.zahle('400.00', Z1)
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 3, 9)):
            storniere_miet_zahlung(z, 'Test', self.user)
        self.assertEqual(self.zeile(self.aus(), '48', art='davon').bemessungsgrundlage_exakt, D('400.00'))
        mar = self.aus(MAR_VON, MAR_BIS)
        self.assertEqual(self.zeile(mar, '48').bemessungsgrundlage_exakt, D('-400.00'))
        self.assertEqual(self.zeile(mar, '48', art='davon').bemessungsgrundlage_exakt, D('-400.00'))


class SaldovortragSollTest(_Aus, SvSollBasis):

    def test_t4_soll_saldovortrag_nicht_in_kz(self):
        self.vortrag('300.00', '100.00')
        self.zahle('400.00', Z1, mv=self.fmv)
        a = self.aus()
        self.assertEqual(self.zeile(a, '48').bemessungsgrundlage_exakt, D('0'))
        self.assertEqual(self.zeile(a, '48', art='davon').bemessungsgrundlage_exakt, D('0'))
        self.assert_kz81(a, '0.00', '0.00')
        self.assertEqual(Buchung.objects.filter(soll_konto__isnull=True, haben_konto__kontonummer='90080').count(), 2)
        self.assert_kein_fehler(a)
        self.assertEqual(a.zeilen[-1].bemessungsgrundlage_exakt, D('0'))    # keine Erloese ohne Schluessel


# ---------------------------------------------------------------------------
# T5: Nebenforderungen nur Info
# ---------------------------------------------------------------------------

class NebenforderungTest(_Aus, NfSollBasis):

    def info(self, a):
        return [z for z in a.zeilen if z.art == 'info' and z.bezeichnung.startswith('Nicht steuerbare')][0]

    def test_t5_soll_mahngebuehr_nur_info(self):
        self.gebuehr('2.50')
        juni = self.aus(date(2027, 6, 1), date(2027, 6, 30))
        self.assertEqual(self.info(juni).bemessungsgrundlage_exakt, D('2.50'))
        self.assert_kz81(juni, '0.00', '0.00')
        self.assertEqual(self.zeile(juni, '48').bemessungsgrundlage_exakt, D('0'))
        self.assert_kein_fehler(juni)


class NebenforderungIstTest(_Aus, NfIstBasis):

    def test_t5_ist_zahlung_von_gebuehr_und_miete(self):
        self.sollstellung(FEB)
        self.gebuehr('2.50')
        self.zahle('1430.50', date(2027, 6, 20))
        a = self.aus(date(2027, 6, 1), date(2027, 6, 30))
        info = [z for z in a.zeilen if z.art == 'info' and z.bezeichnung.startswith('Nicht steuerbare')][0]
        self.assertEqual(info.bemessungsgrundlage_exakt, D('2.50'))
        self.assert_kz81(a, '1200.00', '228.00')
        self.assert_kein_fehler(a)


# ---------------------------------------------------------------------------
# T6 / T7 / T8: Storno, Ruecklastschrift, generischer Storno
# ---------------------------------------------------------------------------

class StornoTest(_Aus, ZahlungsBasis):

    def test_t6_storno_nach_monatswechsel_negativ_im_stornomonat(self):
        ss = self.sollstellung(FEB)
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 3, 10)):
            storniere_miet_sollstellung(ss, self.user, 'Fehlerhaft')
        feb, mar = self.aus(FEB_VON, FEB_BIS), self.aus(MAR_VON, MAR_BIS)
        self.assert_kz81(feb, '1200.00', '228.00')           # Original-Monat unveraendert
        self.assert_kz81(mar, '-1200.00', '-228.00')         # Storno im Stornomonat
        self.assert_kz81(self.aus(Q1_VON, Q1_BIS), '0.00', '0.00')
        for a in (feb, mar):
            self.assert_kein_fehler(a)
            self.assertEqual([x.status for x in self.abst(a, 4)][:1], ['ok'])
        self.assertEqual(Buchung.objects.filter(miet_sollstellung=ss, storno_von__isnull=False).count(), 4)

    def test_storno_im_selben_monat_netto_null(self):
        ss = self.sollstellung(FEB)
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 2, 20)):
            storniere_miet_sollstellung(ss, self.user, 'Fehlerhaft')
        self.assert_kz81(self.aus(), '0.00', '0.00')

    def test_t4a_abweichung_sollstellungsposition_wird_erkannt(self):
        ss = self.sollstellung(FEB)
        pos = ss.positionen.first()
        type(pos).objects.filter(pk=pos.pk).update(ust_betrag=pos.ust_betrag + D('1.00'), brutto=pos.brutto + D('1.00'))
        a = self.aus()
        self.assertEqual(self.abst(a, 4)[0].status, 'fehler')


class GenerischerStornoTest(_Aus, ZahlungsBasis):

    def fremd(self, soll, haben, betrag, datum=date(2027, 2, 10), **kw):
        return Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D(betrag), soll_konto=self.konto(soll),
            haben_konto=self.konto(haben), buchungsdatum=datum, wirtschaftsjahr=self.wj,
            status='festgeschrieben', erstellt_von=self.user, buchungstext='Fremd', **kw,
        )

    def test_t8_generischer_storno_fremdbuchung_netto_null_nicht_doppelt(self):
        from rest_framework.test import APIClient

        erloes = self.fremd('18000', '41500', '100.00', steuer_kz='ust_pflichtig', ust_satz=D('19.00'))
        ust = self.fremd('18000', '1776', '19.00', steuer_kz='ust_pflichtig', ust_satz=D('19.00'))
        vorher = self.aus()
        self.assert_kz81(vorher, '100.00', '19.00')
        self.assertEqual(self.abst(vorher, 3)[0].status, 'warnung')          # Fremdbuchung
        self.assertIn('Fremdbuchung', self.abst(vorher, 3)[0].text)

        class Heute(date):
            @classmethod
            def today(cls):
                return date(2027, 2, 20)
        client = APIClient()
        client.force_authenticate(self.user)
        with mock.patch('apps.buchhaltung.views.date', Heute):
            for original in (erloes, ust):
                resp = client.post(f'/api/v1/buchungen/{original.id}/stornieren/')
                self.assertEqual(resp.status_code, 200, resp.content)
        erloes.refresh_from_db()
        self.assertEqual(erloes.status, 'storniert')
        gegen = Buchung.objects.get(storno_von=ust)
        self.assertEqual((gegen.steuer_kz, gegen.ust_satz), ('', None))      # generischer Storno kopiert den Schluessel nicht
        nachher = self.aus()
        self.assert_kz81(nachher, '0.00', '0.00')                            # netto 0, nicht doppelt gezaehlt
        self.assertEqual(self.abst(nachher, 2)[0].status, 'ok')              # Gegenbuchung erbt den Schluessel
        self.assertEqual(self.zeile(nachher, '83', art='beitrag').steuer, D('0.00'))

    def test_generischer_storno_original_in_vormonat_gegenbuchung_im_folgemonat(self):
        ust = self.fremd('18000', '1776', '19.00', steuer_kz='ust_pflichtig', ust_satz=D('19.00'))
        Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D('19.00'), soll_konto=self.konto('1776'),
            haben_konto=self.konto('18000'), buchungsdatum=date(2027, 3, 4), wirtschaftsjahr=self.wj,
            status='festgeschrieben', storno_von=ust,
        )
        ust.status = 'storniert'
        ust.save(update_fields=['status'])
        self.assertEqual(self.zeile(self.aus(FEB_VON, FEB_BIS), '81').steuer, D('19.00'))
        self.assertEqual(self.zeile(self.aus(MAR_VON, MAR_BIS), '81').steuer, D('-19.00'))
        self.assertEqual(self.zeile(self.aus(Q1_VON, Q1_BIS), '81').steuer, D('0.00'))


class RuecklastschriftTest(_Aus, LsIstBasis):

    def test_t7_ruecklastschrift_zurueckdatiert(self):
        self.sollstellung(FEB)
        z = self.zahlung_zu(self.lauf())
        von = z.zahlungsdatum.replace(day=1)                          # Monat der Lastschrift (Faelligkeit, J10)
        bis = monatsende(von)
        rueck = date(2027, 4, 6)                                      # zurueckdatiert gegenueber "heute" (15.12.2027)
        ruecklastschrift_miet_zahlung(z, self.user, 'Konto nicht gedeckt', rueck, self.bank_konto)
        orig, rl = self.aus(von, bis), self.aus(date(2027, 4, 1), date(2027, 4, 30))
        self.assert_kz81(orig, '1200.00', '228.00')
        self.assert_kz81(rl, '-1200.00', '-228.00')                  # zum Rücklastschrift-Datum, nicht zum heutigen
        self.assert_kz81(self.aus(date(2027, 12, 1), date(2027, 12, 31)), '0.00', '0.00')
        for a in (orig, rl):
            self.assert_kein_fehler(a)
            self.assertEqual([x.status for x in self.abst(a, 4)], ['ok', 'ok'])
        self.assert_kz81(self.aus(Q1_VON, Q1_BIS) if von.month <= 3 else orig, '1200.00', '228.00')


# ---------------------------------------------------------------------------
# T9: Fehler
# ---------------------------------------------------------------------------

class FehlerTest(_Aus, ZahlungsBasis):

    def buchung_1776(self, status='festgeschrieben', **kw):
        return Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D('50.00'), soll_konto=self.konto('18000'),
            haben_konto=self.konto('1776'), buchungsdatum=date(2027, 2, 12), wirtschaftsjahr=self.wj,
            status=status, erstellt_von=self.user, **kw,
        )

    def test_t9_entwurf_auf_1776_ist_fehler_und_nicht_in_den_zahlen(self):
        self.sollstellung(FEB)
        self.buchung_1776(status='entwurf', steuer_kz='ust_pflichtig', ust_satz=D('19.00'))
        a = self.aus()
        self.assertEqual(self.abst(a, 5)[0].status, 'fehler')
        self.assert_kz81(a, '1200.00', '228.00')                     # Entwurf zaehlt nicht

    def test_t9_1776_bewegung_ohne_schluessel_ist_fehler(self):
        self.sollstellung(FEB)
        self.buchung_1776()
        a = self.aus()
        ab = self.abst(a, 2)[0]
        self.assertEqual((ab.status, ab.betrag), ('fehler', D('50.00')))
        self.assert_kz81(a, '1200.00', '228.00')                     # nicht in Kz 81

    def test_t9_ohne_schluessel_original_und_storno_heben_sich_auf_warnung(self):
        orig = self.buchung_1776()
        Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D('50.00'), soll_konto=self.konto('1776'),
            haben_konto=self.konto('18000'), buchungsdatum=date(2027, 2, 13), wirtschaftsjahr=self.wj,
            status='festgeschrieben', storno_von=orig,
        )
        self.assertEqual(self.abst(self.aus(), 2)[0].status, 'warnung')

    def test_entwurf_mit_steuerschluessel_ohne_1776_ist_fehler(self):
        Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D('50.00'), soll_konto=self.konto('18000'),
            haben_konto=self.konto('41500'), buchungsdatum=date(2027, 2, 12), wirtschaftsjahr=self.wj,
            status='entwurf', steuer_kz='ust_pflichtig', ust_satz=D('19.00'),
        )
        self.assertEqual(self.abst(self.aus(), 5)[0].status, 'fehler')

    def test_1576_bewegung_ohne_schluessel_ist_fehler_7a_und_kz66_bleibt_null(self):
        """5b-2: die alte Warnung „Bewegung auf 1576“ entfaellt; eine 1576-Buchung ohne Schluessel ist Abstimmung 7a (Fehler)."""
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='1576', kontoname='Vorsteuer')
        Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D('19.00'), soll_konto=self.konto('1576'),
            haben_konto=self.konto('18000'), buchungsdatum=date(2027, 2, 12), wirtschaftsjahr=self.wj,
            status='festgeschrieben',
        )
        a = self.aus()
        self.assertEqual(self.zeile(a, '66').steuer, D('0.00'))
        self.assertFalse(any('1576' in w for w in a.warnungen))
        self.assertEqual(self.abst(a, 7)[0].status, 'fehler')

    def test_erloes_ohne_schluessel_nur_info(self):
        Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D('77.00'), soll_konto=self.konto('18000'),
            haben_konto=self.konto('41500'), buchungsdatum=date(2027, 2, 12), wirtschaftsjahr=self.wj,
            status='festgeschrieben',
        )
        a = self.aus()
        info = [z for z in a.zeilen if z.art == 'info' and z.bezeichnung.startswith('Erlösbuchungen ohne')][0]
        self.assertEqual(info.bemessungsgrundlage_exakt, D('77.00'))
        self.assert_kz81(a, '0.00', '0.00')
        self.assert_kein_fehler(a)

    def test_anderer_satz_kz35_36_mit_warnung(self):
        Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D('100.00'), soll_konto=self.konto('18000'),
            haben_konto=self.konto('41500'), buchungsdatum=date(2027, 2, 12), wirtschaftsjahr=self.wj,
            status='festgeschrieben', steuer_kz='ust_pflichtig', ust_satz=D('16.00'),
        )
        Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D('16.00'), soll_konto=self.konto('18000'),
            haben_konto=self.konto('1776'), buchungsdatum=date(2027, 2, 12), wirtschaftsjahr=self.wj,
            status='festgeschrieben', steuer_kz='ust_pflichtig', ust_satz=D('16.00'),
        )
        a = self.aus()
        z = self.zeile(a, KZ_ANDERE_SAETZE)
        self.assertEqual((z.bemessungsgrundlage_exakt, z.steuer, z.ust_satz), (D('100.00'), D('16.00'), D('16.00')))
        self.assert_kz81(a, '0.00', '0.00')
        self.assertTrue(any('Kz 35/36' in w for w in a.warnungen))
        self.assertEqual(self.zeile(a, '83', art='beitrag').steuer, D('16.00'))


# ---------------------------------------------------------------------------
# T10: Rundung
# ---------------------------------------------------------------------------

class RundungTest(_Aus, ZahlungsBasis):

    def test_t10_drei_positionen_33_33(self):
        for _ in range(3):
            mv = self.neuer_vertrag(kalt='33.33', nk='0.00')
            self.sollstellung(FEB, mv=mv)
        a = self.aus()
        z = self.assert_kz81(a, '99.99', '18.99')                    # 3 x USt 6,33
        self.assertEqual((z.bemessungsgrundlage, z.steuer_elster), (D('99.00'), D('18.81')))   # volle Euro, ELSTER-Rechnung
        ab = self.abst(a, 1)[0]
        self.assertEqual((ab.status, ab.betrag), ('warnung', D('-0.01')))   # 99,99 x 19 % = 19,00
        self.assertIn('Rundungsdifferenz', ab.text)
        self.assertEqual([x.status for x in self.abst(a, 4)][:1], ['ok'])
        self.assert_kein_fehler(a)

    def test_grosse_abweichung_ist_fehler(self):
        self.sollstellung(FEB)
        Buchung.objects.filter(haben_konto__kontonummer='1776').update(betrag=D('300.00'))
        self.assertEqual(self.abst(self.aus(), 1)[0].status, 'fehler')


# ---------------------------------------------------------------------------
# T11: Validierung, mehrere Objekte
# ---------------------------------------------------------------------------

class ValidierungTest(_Aus, ZahlungsBasis):

    def test_t11_zeitraum_fehler(self):
        faelle = [
            (date(2027, 2, 2), date(2027, 2, 28)),      # kein Monatserster
            (date(2027, 2, 1), date(2027, 2, 27)),      # kein Monatsletzter
            (date(2027, 2, 1), date(2027, 3, 31)),      # zwei Monate
            (date(2027, 12, 1), date(2028, 1, 31)),     # Jahreswechsel
            (date(2027, 2, 1), date(2027, 4, 30)),      # drei Monate, aber kein Kalenderquartal
            (date(2027, 4, 1), date(2027, 3, 31)),      # bis vor von
            (date(2027, 1, 1), date(2027, 12, 31)),     # Jahr
            ('2027-02-01', date(2027, 2, 28)),          # kein Datum
        ]
        for von, bis in faelle:
            with self.subTest(von=von, bis=bis), self.assertRaises(ValidationError):
                self.aus(von, bis)

    def test_t11_gueltige_zeitraeume(self):
        for von, bis, art in [
            (date(2027, 1, 1), date(2027, 1, 31), 'monat'), (date(2028, 2, 1), date(2028, 2, 29), 'monat'),
            (date(2027, 1, 1), date(2027, 3, 31), 'quartal'), (date(2027, 4, 1), date(2027, 6, 30), 'quartal'),
            (date(2027, 7, 1), date(2027, 9, 30), 'quartal'), (date(2027, 10, 1), date(2027, 12, 31), 'quartal'),
        ]:
            with self.subTest(von=von):
                self.assertEqual(self.aus(von, bis).zeitraum_art, art)

    def test_t11_weg_objekt_abgewiesen(self):
        weg = lege_objekt('990402', typ='WEG', pflichtig=False)
        with self.assertRaises(ValidationError) as ctx:
            self.aus(objekte=[weg])
        self.assertIn('WEG', ' '.join(ctx.exception.messages))
        with self.assertRaises(ValidationError):
            self.aus(objekte=[self.objekt, weg])

    def test_keine_objekte_abgewiesen(self):
        with self.assertRaises(ValidationError):
            werte_aus([], FEB_VON, FEB_BIS)

    def test_t11_mehrere_objekte_summe_und_warnung(self):
        zweit = lege_objekt('990403', pflichtig=True, versteuerung='ist')
        bank2 = Konto.objects.create(wirtschaftsjahr=lege_wj(zweit), kontonummer='18000', kontoname='Bank')
        mv2 = self.neuer_vertrag(objekt=zweit)
        self.sollstellung(FEB)                                           # Objekt 1: Soll
        self.sollstellung(FEB, mv=mv2)                                   # Objekt 2: Ist, Zahlung im Februar
        self.zahle('1428.00', Z1, mv=mv2, bank=bank2)
        a = self.aus(objekte=[self.objekt, zweit])
        self.assert_kz81(a, '2400.00', '456.00')
        self.assertTrue(any('unterschiedliche Versteuerungsarten' in w for w in a.warnungen))
        self.assertTrue(any('gehören die Objekte zu einem Steuerpflichtigen' in h for h in a.hinweise))
        self.assertEqual(len(a.objekte), 2)
        self.assert_kein_fehler(a)
        # je Objekt einzeln
        self.assert_kz81(self.aus(objekte=[zweit]), '1200.00', '228.00')
        self.assert_kz81(self.aus(objekte=[self.objekt, self.objekt]), '1200.00', '228.00')   # Dublette ignoriert

    def test_gleiche_versteuerung_keine_warnung(self):
        zweit = lege_objekt('990403', pflichtig=True, versteuerung='soll')
        lege_wj(zweit)
        a = self.aus(objekte=[self.objekt, zweit])
        self.assertFalse(any('unterschiedliche Versteuerungsarten' in w for w in a.warnungen))

    def test_fremdes_objekt_buchung_zaehlt_nicht(self):
        zweit = lege_objekt('990403', pflichtig=True, versteuerung='soll')
        lege_wj(zweit)
        self.sollstellung(FEB)
        self.assert_kz81(self.aus(objekte=[zweit]), '0.00', '0.00')

    def test_zeitraum_noch_nicht_abgelaufen_warnung(self):
        a = self.aus(date(2027, 12, 1), date(2027, 12, 31))              # "heute" = 15.12.2027
        self.assertTrue(any('noch nicht abgelaufen' in w for w in a.warnungen))
        self.assertFalse(any('noch nicht abgelaufen' in w for w in self.aus().warnungen))


# ---------------------------------------------------------------------------
# T12: J2-Block
# ---------------------------------------------------------------------------

class J2IstTest(_Aus, IstBasis):

    def test_t12_guthaben_steuerpflichtiger_vertrag_im_block_nicht_in_kz(self):
        self.zahle('2000.00', Z1)                                        # keine Sollstellung -> Guthaben
        a = self.aus()
        self.assert_kz81(a, '0.00', '0.00')
        self.assertEqual(self.zeile(a, '83', art='beitrag').steuer, D('0.00'))
        self.assertEqual(a.j2.soll, ())
        self.assertEqual(len(a.j2.ist), 1)
        zeile = a.j2.ist[0]
        self.assertEqual((zeile.vertragsnummer, zeile.art, zeile.brutto, zeile.ust_satz),
                         (self.mv.vertragsnummer, 'guthaben', D('2000.00'), D('19.00')))
        self.assertEqual(zeile.rechnerische_ust, D('319.33'))            # 2000 x 19 / 119
        self.assertEqual(a.j2.summe_ust_ist, D('319.33'))
        self.assertEqual(a.j2.stichtag, FEB_BIS)
        self.assertIn('rechtlich ungeklärt (J2, Steuerberater)', a.j2.hinweis)

    def test_stichtag_ist_zeitraumende(self):
        self.zahle('2000.00', date(2027, 3, 3))
        self.assertEqual(self.aus(FEB_VON, FEB_BIS).j2.ist, ())
        self.assertEqual(len(self.aus(MAR_VON, MAR_BIS).j2.ist), 1)

    def test_steuerfreier_vertrag_nicht_im_block(self):
        mv = self.neuer_vertrag(option=False)
        self.zahle('500.00', Z1, mv=mv)
        self.assertEqual(self.aus().j2.ist, ())

    def test_guthaben_wird_verrechnet_verschwindet_aus_block(self):
        z = self.zahle('1428.00', Z1)
        self.sollstellung(FEB)
        from apps.buchhaltung.services.miet_zahlung_service import verrechne_guthaben
        verrechne_guthaben(z, self.user, date(2027, 3, 8))
        self.assertEqual(len(self.aus(FEB_VON, FEB_BIS).j2.ist), 1)
        self.assertEqual(self.aus(MAR_VON, MAR_BIS).j2.ist, ())


class J2SollTest(_Aus, ZahlungsBasis):

    def test_t12_soll_zahlung_auf_kuenftige_sollstellung(self):
        self.sollstellung(FEB)
        self.sollstellung(MAERZ)
        self.zahle('2856.00', Z1)                                        # Februar + Maerz im Voraus
        a = self.aus()
        self.assert_kz81(a, '1200.00', '228.00')                         # nur die Februar-Sollstellung
        self.assertEqual(a.j2.ist, ())
        self.assertEqual(len(a.j2.soll), 1)
        zeile = a.j2.soll[0]
        self.assertEqual((zeile.art, zeile.brutto, zeile.rechnerische_ust),
                         ('vorauszahlung_kuenftige_sollstellung', D('1428.00'), D('228.00')))
        self.assertEqual(a.j2.summe_ust_soll, D('228.00'))
        self.assertEqual(self.aus(MAR_VON, MAR_BIS).j2.soll, ())         # im Maerz ist die Leistung erbracht

    def test_soll_guthaben_ueber_alle_sollstellungen_hinaus(self):
        self.sollstellung(FEB)
        self.zahle('2000.00', Z1)                                        # 1428 getilgt, 572 Guthaben
        a = self.aus()
        guthaben = [z for z in a.j2.soll if z.art == 'guthaben']
        self.assertEqual(len(guthaben), 1)
        self.assertEqual((guthaben[0].brutto, guthaben[0].rechnerische_ust), (D('572.00'), D('91.33')))


# ---------------------------------------------------------------------------
# Keine Schreibzugriffe, CSV
# ---------------------------------------------------------------------------

class LesendTest(_Aus, IstBasis):

    def test_keine_schreibzugriffe(self):
        self.sollstellung(FEB)
        self.zahle('500.00', Z1)
        self.zahle('2000.00', Z2)
        zaehler = (Buchung.objects.count(), MietSollstellung.objects.count(), MietZahlung.objects.count(),
                   MietZahlungZuordnung.objects.count())
        with CaptureQueriesContext(connection) as ctx:
            self.aus()
            self.aus(Q1_VON, Q1_BIS)
        schreibend = [q['sql'][:60] for q in ctx.captured_queries
                      if q['sql'].lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE'))
                      or ' FOR UPDATE' in q['sql'].upper()]
        self.assertEqual(schreibend, [])
        self.assertEqual(zaehler, (Buchung.objects.count(), MietSollstellung.objects.count(),
                                   MietZahlung.objects.count(), MietZahlungZuordnung.objects.count()))

    def test_csv_aufbau(self):
        self.sollstellung(FEB)
        self.zahle('1428.00', Z1)
        text = ust_voranmeldung_csv(self.aus())
        zeilen = list(csv.reader(io.StringIO(text), delimiter=';'))
        self.assertEqual(zeilen[0], ['Kz', 'Bezeichnung', 'Bemessungsgrundlage', 'Steuer', 'Quelle'])
        kz81 = [z for z in zeilen if z[0] == '81'][0]
        self.assertEqual((kz81[2], kz81[3]), ('1200,00', '228,00'))
        arten = {z[0].split(' ')[0] for z in zeilen[1:]}
        self.assertTrue({'Hinweis', 'Abstimmung', 'Zeitraum', 'J2', 'Frage'} <= arten)
        self.assertFalse(text.startswith('﻿'))                      # BOM setzt die View

    def test_csv_formelschutz(self):
        from apps.buchhaltung.services.ust_voranmeldung_service import _text
        self.assertEqual(_text('=1+1'), "'=1+1")
        self.assertEqual(_text('Text'), 'Text')
