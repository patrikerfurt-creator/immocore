"""Stufe 5a-2b: Zahlungsweg ans Finanzamt (finanzwirksam) — Service ``verbuche_finanzamt_zahlung`` / Storno.

Zahlenbasis: Voranmeldung Februar 2027, Zahllast 228,00 (Spec § 7). Bankausgang = ``betrag < 0``, Eingang ``> 0``.
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.buchhaltung.models import Buchung, Kontoumsatz, UStFinanzamtZahlung, UStVoranmeldung
from apps.buchhaltung.services import ebanking_buchungs_service as eb
from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import (
    UStVoranmeldungKonflikt, offener_betrag, vorschau,
)
from apps.buchhaltung.tests.miet_basis import D, SERVICE, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import FEB, MAERZ
from apps.buchhaltung.tests.ust_fa_hilfen import FaBasis, FaErstattungsBasis, ZAHLTAG
from apps.buchhaltung.tests.ust_va_hilfen import FEB_BIS, FEB_VON, MAR_BIS, MAR_VON, Q1_BIS, Q1_VON
from apps.konten.models import Konto


class ZahlungTest(FaBasis):

    def test_ausgang_voll_buchungssatz_exakt(self):
        ku = self.ku('-228.00')
        z = self.zahle(ku)
        b = z.buchung
        self.assertEqual((b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag), ('1780', '18000', D('228.00')))
        self.assertEqual((b.buchungsart.nr, b.buchungsart.kuerzel), ('046', 'UST-FA'))
        self.assertEqual((b.buchungsdatum, b.belegdatum, b.status, b.steuer_kz, b.ust_satz), (ZAHLTAG, ZAHLTAG, 'festgeschrieben', '', None))
        self.assertEqual((b.wirtschaftsjahr_id, b.objekt_id, b.erstellt_von_id), (self.wj.id, self.objekt.id, self.user.id))
        self.assertIsNone(b.ust_voranmeldung_id)          # keine Verrechnungsbuchung der VA
        self.assertIsNone(b.storno_von_id)
        self.assertEqual((z.betrag, z.datum, z.status, z.objekt_id), (D('228.00'), ZAHLTAG, 'aktiv', self.objekt.id))
        self.assertEqual((z.zeitraum_von, z.zeitraum_bis, z.kontoumsatz_id, z.buchung_id), (FEB_VON, FEB_BIS, ku.id, b.id))
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id, ku.verbucht_von_id), ('verbucht', b.id, self.user.id))
        self.assertIsNotNone(ku.verbucht_am)
        self.assertEqual(self.offen(), D('0.00'))
        # 1780: Verrechnung (Haben 228) und Zahlung (Soll 228) gleichen sich aus
        self.assertEqual(self.konto_saldo('1780'), D('0.00'))
        self.assertEqual(self.konto_saldo('18000'), D('228.00'))          # Haben Bank (Abgang)

    def test_teilzahlungen_offener_betrag_sinkt_bis_null(self):
        z1 = self.zahle(self.ku('-100.00'))
        self.assertEqual(self.offen(), D('128.00'))
        z2 = self.zahle(self.ku('-28.00', date(2027, 3, 11)))
        self.assertEqual(self.offen(), D('100.00'))
        z3 = self.zahle(self.ku('-100.00', date(2027, 3, 12)))
        self.assertEqual(self.offen(), D('0.00'))
        self.assertEqual([z1.betrag, z2.betrag, z3.betrag], [D('100.00'), D('28.00'), D('100.00')])
        self.assertEqual(self.konto_saldo('1780'), D('0.00'))
        # nichts mehr offen: weitere Zahlung wird abgewiesen
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(self.ku('-1.00', date(2027, 3, 13)))
        self.assertIn('nichts mehr offen', ' '.join(ctx.exception.messages))
        self.assertEqual(self.zustand()[:2], (vorher[0], vorher[1]))

    def test_zu_hoch_400_mit_hinweis_zuschlaege_nichts_gebucht(self):
        ku = self.ku('-228.01')
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(ku)
        text = ' '.join(ctx.exception.messages)
        self.assertIn('übersteigt', text)
        self.assertIn('zuschläge', text)
        self.assertNotIsInstance(ctx.exception, UStVoranmeldungKonflikt)
        self.assertEqual(self.zustand(), vorher)

    def test_zweite_teilzahlung_ueber_restbetrag_hinaus_400(self):
        self.zahle(self.ku('-200.00'))
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(self.ku('-28.01', date(2027, 3, 11)))
        self.assertIn('übersteigt', ' '.join(ctx.exception.messages))
        self.assertEqual(self.offen(), D('28.00'))
        self.assertEqual(self.zustand()[:2], (vorher[0], vorher[1]))

    def test_wiederholung_desselben_kontoumsatzes_konflikt(self):
        ku = self.ku('-100.00')
        stale = Kontoumsatz.objects.get(pk=ku.pk)          # Objekt mit veraltetem Status 'importiert'
        self.zahle(ku)
        vorher = self.zustand()
        for objekt_ku in (ku, stale):
            with self.assertRaises(UStVoranmeldungKonflikt):
                self.zahle(objekt_ku)
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(self.offen(), D('128.00'))

    def test_kontoumsatz_wird_unter_zeilensperre_gelesen(self):
        ku = self.ku('-100.00')
        with CaptureQueriesContext(connection) as ctx:
            self.zahle(ku)
        sperren = [q['sql'] for q in ctx.captured_queries if 'FOR UPDATE' in q['sql'] or 'FOR NO KEY UPDATE' in q['sql']]
        self.assertTrue(any('buchhaltung_kontoumsatz' in q for q in sperren), sperren)
        self.assertTrue(any('objekte_objekt' in q for q in sperren), sperren)

    def test_falsche_richtung_eingang_bei_zahllast(self):
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(self.ku('228.00'))
        self.assertIn('Falsche Richtung', ' '.join(ctx.exception.messages))
        self.assertEqual(self.zustand()[:2], (vorher[0], vorher[1]))

    def test_nullbetrag_400(self):
        with self.assertRaises(ValidationError):
            self.zahle(self.ku('0.00'))

    def test_keine_voranmeldung_zum_zeitraum_400(self):
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(self.ku('-10.00'), von=MAR_VON)
        self.assertIn('keine verbuchte Voranmeldung', ' '.join(ctx.exception.messages))
        with self.assertRaises(ValidationError):
            self.zahle(self.ku('-10.00', date(2027, 3, 11)), von=date(2027, 2, 2))    # kein Zeitraumbeginn
        self.assertEqual(self.zustand()[:2], (vorher[0], vorher[1]))

    def test_stornierte_voranmeldung_400(self):
        self.storniere(self.va)
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(self.ku('-228.00'))
        self.assertIn('storniert', ' '.join(ctx.exception.messages))
        self.assertEqual(UStFinanzamtZahlung.objects.count(), 0)

    def test_weg_objekt_400(self):
        weg = lege_objekt('990402', typ='WEG', pflichtig=False)
        lege_wj(weg, mit_konten=False)
        ku = self.ku('-10.00')
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(ku, objekt=weg)
        self.assertIn('kein Miet-Objekt', ' '.join(ctx.exception.messages))
        self.assertEqual(self.zustand(), vorher)

    def test_kontoumsatz_anderes_objekt_oder_ohne_objekt_400(self):
        anderes = lege_objekt('990403')
        lege_wj(anderes)
        vorher = self.zustand()
        for kw in ({'objekt': anderes}, {'objekt': None}):
            ku = self.ku('-10.00')
            Kontoumsatz.objects.filter(pk=ku.pk).update(**kw)
            ku.refresh_from_db()
            with self.assertRaises(ValidationError) as ctx:
                self.zahle(ku)
            self.assertIn('gehört nicht zum Objekt', ' '.join(ctx.exception.messages))
        self.assertEqual(UStFinanzamtZahlung.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), vorher[0])

    def test_kontoumsatz_status_storniert_oder_ignoriert_400(self):
        for status in ('storniert', 'ignoriert', 'unbekannt'):
            with self.assertRaises(ValidationError, msg=status):
                self.zahle(self.ku('-10.00', status=status))
        self.assertEqual(UStFinanzamtZahlung.objects.count(), 0)

    def test_offene_status_alle_buchbar(self):
        for i, status in enumerate(('importiert', 'erkannt', 'vorschlag', 'unklar')):
            self.zahle(self.ku('-10.00', date(2027, 3, 10 + i), status=status))
        self.assertEqual(self.offen(), D('188.00'))

    # --- Wirtschaftsjahr / Konten ---------------------------------------------------------------
    def test_wj_des_umsatzdatums_fehlt_400_ohne_teilzustand(self):
        ku = self.ku('-100.00', date(2028, 1, 10))
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(ku)
        self.assertIn('2028', ' '.join(ctx.exception.messages))
        self.assertEqual(self.zustand(), vorher)

    def test_wj_geschlossen_400_ohne_teilzustand(self):
        self.wj_2028(status='abgeschlossen')
        ku = self.ku('-100.00', date(2028, 1, 10))
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(ku)
        self.assertIn('abgeschlossen', ' '.join(ctx.exception.messages))
        self.assertEqual(self.zustand(), vorher)

    def test_konto_1780_fehlt_im_wj_harter_fehler_nichts_angelegt(self):
        self.wj_2028(finanzamt=False)
        ku = self.ku('-100.00', date(2028, 1, 10))
        vorher = self.zustand()
        konten = Konto.objects.count()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(ku)
        self.assertIn('1780', ' '.join(ctx.exception.messages))
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(Konto.objects.count(), konten)          # nichts angelegt

    def test_bank_sachkonto_fehlt_im_wj_400(self):
        self.wj_2028(bank=False)
        ku = self.ku('-100.00', date(2028, 1, 10))
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(ku)
        self.assertIn('Bank-Sachkonto', ' '.join(ctx.exception.messages))
        self.assertEqual(self.zustand(), vorher)

    def test_zeitraumsperre_blockiert_finanzamt_zahlung_nicht(self):
        """Zahlung datiert INNERHALB des abgeschlossenen Zeitraums: 1780/Bank sind nicht gesperrt (E5)."""
        z = self.zahle(self.ku('-228.00', date(2027, 2, 20)))
        self.assertEqual(z.buchung.buchungsdatum, date(2027, 2, 20))
        self.assertGreaterEqual(z.buchung.buchungsdatum, FEB_VON)
        self.assertLessEqual(z.buchung.buchungsdatum, FEB_BIS)
        # und das Storno innerhalb des Zeitraums ebenfalls
        self.storniere_fa(z)
        self.assertEqual(self.offen(), D('228.00'))

    def test_zahlung_beruehrt_1776_1576_nicht_und_aendert_auswertung_nicht(self):
        vor = vorschau(self.objekt, FEB_VON, FEB_BIS).vorschau_hash
        saldo = (self.konto_saldo('1776'), self.konto_saldo('1576'))
        self.zahle(self.ku('-228.00'))
        self.assertEqual((self.konto_saldo('1776'), self.konto_saldo('1576')), saldo)
        self.assertEqual(vorschau(self.objekt, FEB_VON, FEB_BIS).vorschau_hash, vor)


class OffenerPostenJeZeitraumTest(FaBasis):

    def test_zahlung_wirkt_nur_auf_den_eigenen_zeitraum(self):
        self.sollstellung(MAERZ)
        va_maerz = self.verbuche(MAR_VON, MAR_BIS)
        self.zahle(self.ku('-100.00'), von=MAR_VON)
        self.assertEqual(self.offen(va_maerz), D('128.00'))
        self.assertEqual(self.offen(self.va), D('228.00'))
        z = UStFinanzamtZahlung.objects.get()
        self.assertEqual((z.zeitraum_von, z.zeitraum_bis), (MAR_VON, MAR_BIS))

    def test_quartals_voranmeldung_zeitraum_von_ist_quartalsbeginn(self):
        self.storniere(self.va)
        self.sollstellung(MAERZ)
        q1 = self.verbuche(Q1_VON, Q1_BIS)
        self.assertEqual(q1.zahllast, D('456.00'))
        z = self.zahle(self.ku('-456.00'), von=Q1_VON)
        self.assertEqual((z.zeitraum_von, z.zeitraum_bis), (Q1_VON, Q1_BIS))
        self.assertEqual(self.offen(q1), D('0.00'))
        with self.assertRaises(ValidationError):
            self.zahle(self.ku('-1.00', date(2027, 4, 11)), von=FEB_VON)      # Februar ist nicht mehr aktiv


class ErstattungTest(FaErstattungsBasis):

    def test_ausgangsvoraussetzung_erstattung_offen(self):
        self.assertEqual(self.va.zahllast, D('-228.00'))
        self.assertEqual(self.offen(), D('-228.00'))

    def test_erstattung_per_eingang_buchungssatz(self):
        ku = self.ku('228.00')
        z = self.zahle(ku)
        b = z.buchung
        self.assertEqual((b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag), ('18000', '1780', D('228.00')))
        self.assertEqual((b.buchungsart.nr, b.buchungsdatum, b.ust_voranmeldung_id), ('046', ZAHLTAG, None))
        self.assertEqual(z.betrag, D('-228.00'))
        self.assertEqual(self.offen(), D('0.00'))
        self.assertEqual(self.konto_saldo('1780'), D('0.00'))
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')

    def test_teilerstattung_und_zu_hoch(self):
        self.zahle(self.ku('100.00'))
        self.assertEqual(self.offen(), D('-128.00'))
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(self.ku('128.01', date(2027, 3, 11)))
        self.assertIn('übersteigt', ' '.join(ctx.exception.messages))
        self.assertEqual(self.zustand()[:2], (vorher[0], vorher[1]))
        self.zahle(self.ku('128.00', date(2027, 3, 12)))
        self.assertEqual(self.offen(), D('0.00'))

    def test_falsche_richtung_ausgang_bei_erstattung(self):
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle(self.ku('-228.00'))
        self.assertIn('Falsche Richtung', ' '.join(ctx.exception.messages))
        self.assertEqual(self.zustand()[:2], (vorher[0], vorher[1]))

    def test_storno_der_erstattung(self):
        z = self.zahle(self.ku('228.00'))
        z = self.storniere_fa(z)
        gegen = z.storno_buchung
        self.assertEqual((gegen.soll_konto.kontonummer, gegen.haben_konto.kontonummer), ('1780', '18000'))
        self.assertEqual(self.offen(), D('-228.00'))


class StornoTest(FaBasis):

    def test_storno_gegenbuchung_status_kontoumsatz_frei_offener_betrag_hoch(self):
        ku = self.ku('-228.00', date(2027, 3, 10))
        z = self.zahle(ku)
        orig = z.buchung
        res = self.storniere_fa(z, 'Falscher Umsatz')
        self.assertEqual(res.pk, z.pk)
        z.refresh_from_db()
        self.assertEqual((z.status, z.storno_grund, z.storniert_von_id), ('storniert', 'Falscher Umsatz', self.user.id))
        self.assertIsNotNone(z.storniert_am)
        g = z.storno_buchung
        self.assertEqual((g.storno_von_id, g.buchungsart.nr, g.betrag, g.status), (orig.id, '098', D('228.00'), 'festgeschrieben'))
        self.assertEqual((g.soll_konto.kontonummer, g.haben_konto.kontonummer), ('18000', '1780'))     # Beine vertauscht
        self.assertEqual((g.buchungsdatum, g.wirtschaftsjahr_id, g.steuer_kz), (orig.buchungsdatum, self.wj.id, ''))
        self.assertIsNone(g.ust_voranmeldung_id)
        self.assertEqual(self.konto_saldo('1780'), D('228.00'))          # nur die Verrechnung bleibt stehen
        self.assertEqual(self.konto_saldo('18000'), D('0.00'))
        self.assertEqual(self.offen(), D('228.00'))
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'importiert')                         # wieder frei, nicht 'storniert'
        self.assertIsNone(ku.buchung_id)
        self.assertIsNone(ku.verbucht_am)
        self.assertIsNone(ku.verbucht_von_id)
        # Kontoumsatz ist wieder buchbar (die stornierte Zahlung bleibt als Historie)
        z2 = self.zahle(ku)
        self.assertEqual(z2.status, 'aktiv')
        self.assertEqual(self.offen(), D('0.00'))
        self.assertEqual(UStFinanzamtZahlung.objects.filter(kontoumsatz=ku).count(), 2)

    def test_storno_stellt_erkannten_status_wieder_her(self):
        from decimal import Decimal
        ku = self.ku('-228.00', status='erkannt', erkennungs_quelle='bank_match_regel', erkennungs_konfidenz=Decimal('1.00'))
        z = self.zahle(ku)
        self.storniere_fa(z)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'erkannt')

    def test_grund_ist_pflicht(self):
        z = self.zahle(self.ku('-228.00'))
        vorher = self.zustand()
        for grund in ('', '   ', None):
            with self.assertRaises(ValidationError):
                self.storniere_fa(z, grund)
        self.assertEqual(self.zustand(), vorher)
        z.refresh_from_db()
        self.assertEqual(z.status, 'aktiv')

    def test_doppeltes_storno_konflikt(self):
        z = self.zahle(self.ku('-228.00'))
        self.storniere_fa(z)
        vorher = self.zustand()
        with self.assertRaises(UStVoranmeldungKonflikt):
            self.storniere_fa(z)                                  # auch mit veralteter Instanz
        self.assertEqual(self.zustand(), vorher)

    def test_storno_im_geschlossenen_wj_des_originals_400_ohne_teilzustand(self):
        z = self.zahle(self.ku('-228.00'))
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.storniere_fa(z)
        self.assertIn('abgeschlossen', ' '.join(ctx.exception.messages))
        self.assertEqual(self.zustand(), vorher)
        z.refresh_from_db()
        self.assertEqual(z.status, 'aktiv')

    def test_ebanking_storno_wird_auf_eigenen_storno_umgeleitet(self):
        ku = self.ku('-228.00')
        z = self.zahle(ku)
        ku.refresh_from_db()
        storno = eb.storniere(ku, 'Irrtum', self.user)
        z.refresh_from_db()
        self.assertEqual((z.status, z.storno_grund), ('storniert', 'Irrtum'))
        self.assertEqual(storno.pk, z.storno_buchung_id)
        self.assertEqual(storno.storno_von_id, z.buchung_id)
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id), ('importiert', None))        # nicht 'storniert'
        self.assertEqual(self.offen(), D('228.00'))
        z.buchung.refresh_from_db()
        self.assertEqual(z.buchung.status, 'festgeschrieben')                      # kein generischer Storno

    def test_ebanking_storno_leerer_grund_nimmt_default(self):
        ku = self.ku('-228.00')
        z = self.zahle(ku)
        ku.refresh_from_db()
        eb.storniere(ku, '', self.user)
        z.refresh_from_db()
        self.assertEqual(z.storno_grund, 'E-Banking-Storno')

    def test_storno_der_voranmeldung_laesst_zahlungen_bestehen(self):
        z = self.zahle(self.ku('-100.00'))
        self.storniere(self.va)
        z.refresh_from_db()
        self.assertEqual(z.status, 'aktiv')
        self.va.refresh_from_db()
        self.assertEqual(offener_betrag(self.va), D('0.00'))              # stornierte VA: kein offener Posten
        # Berichtigung: neue VA zum selben Zeitraum, die Zahlung haengt weiter am Zeitraum
        self.sollstellung(FEB, mv=self.neuer_vertrag())
        neu = self.verbuche(berichtigung=True)
        self.assertEqual(neu.zahllast, D('456.00'))
        self.assertEqual(offener_betrag(neu), D('356.00'))
        # die Zahlung ist nach der Berichtigung der neuen VA zuzurechnen und weiter stornierbar
        self.storniere_fa(z)
        self.assertEqual(offener_betrag(neu), D('456.00'))


class JahreswechselTest(FaBasis):
    """E10: Q4-Voranmeldung bis 31.12.; Zahlung am 10.01. liegt im neuen WJ. OP je Zeitraum, 1780 je WJ nicht ausgeglichen."""

    def test_q4_zahlung_im_januar_neues_wj(self):
        wj28 = self.wj_2028()
        q4_von, q4_bis = date(2027, 10, 1), date(2027, 12, 31)
        self.sollstellung(date(2027, 10, 1))
        with mock.patch(f'{SERVICE}._heute', return_value=date(2028, 1, 5)):
            q4 = self.verbuche(q4_von, q4_bis)
            self.assertEqual(q4.zahllast, D('228.00'))
            self.assertEqual(self.konto_saldo('1780'), D('456.00'))        # Feb (228) + Q4 (228) im alten WJ
            z = self.zahle(self.ku('-228.00', date(2028, 1, 10)), von=q4_von)
        b = z.buchung
        self.assertEqual((b.buchungsdatum, b.wirtschaftsjahr_id), (date(2028, 1, 10), wj28.id))
        self.assertEqual((b.soll_konto.wirtschaftsjahr_id, b.haben_konto.wirtschaftsjahr_id), (wj28.id, wj28.id))
        self.assertEqual((b.soll_konto.kontonummer, b.haben_konto.kontonummer), ('1780', '18000'))
        self.assertEqual((z.zeitraum_von, z.zeitraum_bis), (q4_von, q4_bis))
        self.assertEqual(self.offen(q4), D('0.00'))                          # OP je Zeitraum ausgeglichen
        self.assertEqual(self.offen(self.va), D('228.00'))                   # Februar unberuehrt
        # 1780 je WJ nicht ausgeglichen (kein Sachkonten-Saldovortrag): alt +456, neu -228
        self.assertEqual(self.konto_saldo('1780'), D('456.00'))
        self.assertEqual(self.konto_saldo('1780', wj28), D('-228.00'))
        # Zeitraumsperre blockiert nicht (Buchung liegt ausserhalb; 1780 ist ohnehin nicht gesperrt)
        self.assertEqual(UStVoranmeldung.objects.filter(status='verbucht').count(), 2)

    def test_q4_zahlung_storno_im_neuen_wj_zum_originaldatum(self):
        wj28 = self.wj_2028()
        self.sollstellung(date(2027, 10, 1))
        with mock.patch(f'{SERVICE}._heute', return_value=date(2028, 1, 5)):
            q4 = self.verbuche(date(2027, 10, 1), date(2027, 12, 31))
            z = self.zahle(self.ku('-228.00', date(2028, 1, 10)), von=date(2027, 10, 1))
        z = self.storniere_fa(z)
        self.assertEqual(z.storno_buchung.buchungsdatum, date(2028, 1, 10))
        self.assertEqual(z.storno_buchung.wirtschaftsjahr_id, wj28.id)
        self.assertEqual(self.konto_saldo('1780', wj28), D('0.00'))
        self.assertEqual(self.offen(q4), D('228.00'))


class WegGrenzeTest(FaBasis):
    def test_weg_objekt_kann_nicht_ueber_finanzamt_pfad_buchen_und_hat_keine_voranmeldung(self):
        weg = lege_objekt('990404', typ='WEG', pflichtig=False)
        wj = lege_wj(weg, mit_konten=False)
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank')
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='1780', kontoname='Sachkonto', direktes_buchen=True)
        ku = self.ku('-10.00')
        Kontoumsatz.objects.filter(pk=ku.pk).update(objekt=weg)
        ku.refresh_from_db()
        with self.assertRaises(ValidationError):
            self.zahle(ku, objekt=weg)
        self.assertEqual(UStFinanzamtZahlung.objects.count(), 0)
