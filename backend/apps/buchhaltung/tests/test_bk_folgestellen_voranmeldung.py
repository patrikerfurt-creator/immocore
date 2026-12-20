"""Phase 6c-4: USt-Voranmeldung und BK-Abrechnung - Golden G1/G3/G4/G5, Ist-Methode, Storno im selben und im Folgemonat (Abstimmung 4d gegen ``buchung_ust``),
reine Miete unveraendert, Hash.

Version 1 wird zum 15.01.2028 verbucht (Voranmeldung Januar 2028); Storno zum 20.01.2028 bzw. 01.02.2028.
"""
from datetime import date

from unittest import mock

from apps.buchhaltung.services import ust_voranmeldung_service as uv
from apps.buchhaltung.services import ust_voranmeldung_verbuchen_service as uv_verbuchen
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D1, D2, KorrekturBasis

JAN = (date(2028, 1, 1), date(2028, 1, 31))
FEB = (date(2028, 2, 1), date(2028, 2, 29))
DEZ_2027 = (date(2027, 12, 1), date(2027, 12, 31))
D_STORNO_JAN = date(2028, 1, 20)


class VaBkBasis(KorrekturBasis):

    def auswertung(self, zeitraum=JAN):
        return uv.werte_aus([self.objekt], *zeitraum)

    @staticmethod
    def zeilen(a, kz, art):
        return [z for z in a.zeilen if z.kz == kz and z.art == art]

    @staticmethod
    def davon_bk(a, kz):
        return [z for z in a.zeilen if z.kz == kz and z.art == 'davon' and z.bezeichnung.startswith('davon BK-Abrechnung')]

    @staticmethod
    def abst(a, kennung):
        return [x for x in a.abstimmungen if x.kennung == kennung]

    def abst_status(self, a, *kennungen):
        for k in kennungen:
            eintraege = self.abst(a, k)
            self.assertEqual(len(eintraege), 1, k)
            self.assertEqual((k, eintraege[0].status, eintraege[0].betrag), (k, 'ok', D('0.00')), eintraege[0].text)

    def storno(self, abr, datum):
        self.heute.return_value = datum
        return verbuchung.storniere_abrechnung(abr.pk, self.user, 'Falsche Kosten erfasst')


class ErstattungSollTest(VaBkBasis):
    """G3/G5: V1 steuerpflichtige Erstattung -150 / -28,50, V2 steuerfreie Erstattung -70."""

    def setUp(self):
        super().setUp()
        abr = self.szenario('1050.00', '199.50', v2_alt='1319.50')
        self.verbuche(abr, D1)
        self.a = self.auswertung()

    def test_g3_kz81(self):
        (z,) = self.zeilen(self.a, '81', 'kennzahl')
        self.assertEqual((z.bemessungsgrundlage_exakt, z.steuer), (D('-150.00'), D('-28.50')))

    def test_g3_davon_bk_gleich(self):
        (z,) = self.davon_bk(self.a, '81')
        self.assertEqual((z.bemessungsgrundlage_exakt, z.steuer), (D('-150.00'), D('-28.50')))

    def test_g5_kz48_und_davon_bk(self):
        (z,) = self.zeilen(self.a, '48', 'kennzahl')
        self.assertEqual(z.bemessungsgrundlage_exakt, D('-70.00'))
        (d,) = self.davon_bk(self.a, '48')
        self.assertEqual((d.bemessungsgrundlage_exakt, d.steuer), (D('-70.00'), None))

    def test_g3_abstimmungen_4b_und_4d_ok(self):
        self.abst_status(self.a, '2', '4a', '4b', '4d')
        self.assertEqual(self.abst(self.a, '4c'), [])

    def test_4d_text_nennt_erwartung_aus_buchung_ust(self):
        (x,) = self.abst(self.a, '4d')
        self.assertIn('-28.50', x.text)

    def test_beitrag_kz83(self):
        (z,) = self.zeilen(self.a, '83', 'beitrag')
        self.assertEqual(z.steuer, D('-28.50'))

    def test_vorschau_hash_stabil(self):
        h1 = uv_verbuchen.vorschau(self.objekt, *JAN).vorschau_hash
        h2 = uv_verbuchen.vorschau(self.objekt, *JAN).vorschau_hash
        self.assertEqual(h1, h2)

    def test_csv_und_als_dict_enthalten_die_bk_zeilen(self):
        csv = uv.ust_voranmeldung_csv(self.a)
        self.assertIn('davon BK-Abrechnung', csv)
        self.assertIn('4d', csv)
        d = self.a.als_dict()
        self.assertTrue(any(z['bezeichnung'].startswith('davon BK-Abrechnung') for z in d['zeilen']))

    def test_abstimmung_4_sperrt_das_verbuchen_nicht(self):
        self.assertNotIn(4, uv_verbuchen.SPERRENDE_ABSTIMMUNGEN)


class NachzahlungSollTest(VaBkBasis):
    """G1/G4: V1 Nachzahlung 200 / 38, V2 steuerfrei 180 - Soll: die Erloese entstehen zum Abrechnungsdatum D."""

    def setUp(self):
        super().setUp()
        abr = self.szenario()
        self.verbuche(abr, D1)
        self.a = self.auswertung()

    def test_g1_kz81_und_davon(self):
        (z,) = self.zeilen(self.a, '81', 'kennzahl')
        self.assertEqual((z.bemessungsgrundlage_exakt, z.steuer), (D('200.00'), D('38.00')))
        (d,) = self.davon_bk(self.a, '81')
        self.assertEqual((d.bemessungsgrundlage_exakt, d.steuer), (D('200.00'), D('38.00')))

    def test_g4_kz48_und_davon(self):
        (z,) = self.zeilen(self.a, '48', 'kennzahl')
        self.assertEqual(z.bemessungsgrundlage_exakt, D('180.00'))
        (d,) = self.davon_bk(self.a, '48')
        self.assertEqual(d.bemessungsgrundlage_exakt, D('180.00'))

    def test_abstimmungen_ok(self):
        self.abst_status(self.a, '2', '4a', '4b', '4d')

    def test_4d_ohne_gutschrift_ist_null(self):
        (x,) = self.abst(self.a, '4d')
        self.assertEqual(x.betrag, D('0.00'))

    def test_naechster_monat_ohne_bk_zeilen(self):
        a = self.auswertung(FEB)
        self.assertEqual(self.davon_bk(a, '81'), [])
        self.assertEqual(self.abst(a, '4d'), [])


class NachzahlungIstTest(VaBkBasis):
    """G2 (Ist): zu D keine Buchung; die USt entsteht erst bei Zahlung (Teilbuchungen), 4b ok."""

    def setUp(self):
        super().setUp()
        abr = self.szenario(methode='ist')
        self.verbuche(abr, D1)

    def test_zu_d_keine_bk_zeilen(self):
        a = self.auswertung()
        self.assertEqual(self.davon_bk(a, '81'), [])
        self.assertEqual(self.abst(a, '4d'), [])
        self.abst_status(a, '4a', '4b')

    def test_nach_zahlung_davon_bk_und_4b_ok(self):
        self.heute.return_value = D2
        ss = self.sollstellungen(self.v1)[0]
        self.zahl_ss(ss, D2)
        a = self.auswertung(FEB)
        (z,) = self.zeilen(a, '81', 'kennzahl')
        self.assertEqual((z.bemessungsgrundlage_exakt, z.steuer), (D('200.00'), D('38.00')))
        (d,) = self.davon_bk(a, '81')
        self.assertEqual((d.bemessungsgrundlage_exakt, d.steuer), (D('200.00'), D('38.00')))
        self.abst_status(a, '4a', '4b', '4d')


class StornoGutschriftTest(VaBkBasis):
    """Koordinator (a): die Storno-Gegenbuchungen gehoeren in den Zeitraum des STORNODATUMS; 4b enthaelt die USt-Beine der Gutschrift nicht."""

    def setUp(self):
        super().setUp()
        self.abr = self.szenario('1050.00', '199.50', v2_alt='1319.50')
        self.verbuche(self.abr, D1)

    def test_storno_im_selben_monat(self):
        self.storno(self.abr, D_STORNO_JAN)
        a = self.auswertung(JAN)
        (z,) = self.zeilen(a, '81', 'kennzahl')
        self.assertEqual((z.bemessungsgrundlage_exakt, z.steuer), (D('0.00'), D('0.00')))
        self.abst_status(a, '2', '4a', '4b', '4d')

    def test_storno_im_folgemonat_januar_unveraendert(self):
        self.storno(self.abr, D2)
        a = self.auswertung(JAN)
        (z,) = self.zeilen(a, '81', 'kennzahl')
        self.assertEqual((z.bemessungsgrundlage_exakt, z.steuer), (D('-150.00'), D('-28.50')))
        self.abst_status(a, '2', '4a', '4b', '4d')

    def test_storno_im_folgemonat_februar_gegenbuchung(self):
        self.storno(self.abr, D2)
        a = self.auswertung(FEB)
        (z,) = self.zeilen(a, '81', 'kennzahl')
        self.assertEqual((z.bemessungsgrundlage_exakt, z.steuer), (D('150.00'), D('28.50')))
        (d,) = self.davon_bk(a, '81')
        self.assertEqual((d.bemessungsgrundlage_exakt, d.steuer), (D('150.00'), D('28.50')))
        self.abst_status(a, '2', '4a', '4b', '4d')
        (x,) = self.abst(a, '4d')
        self.assertIn('28.50', x.text)

    def test_4d_schlaegt_an_bei_abweichender_erwartung(self):
        """Das Nebenbuch erwartet -20 statt -28,50 (unmoeglicher Zustand, per Patch): FEHLER, aber 4b bleibt ok - die Gutschrift-Beine gehoeren nicht in 4b."""
        with mock.patch.object(uv, '_erwartete_bk_gutschrift_ust', return_value=D('-20.00')):
            a = self.auswertung(JAN)
        (x,) = self.abst(a, '4d')
        self.assertEqual((x.status, x.betrag), ('fehler', D('-8.50')))
        self.abst_status(a, '4b')


class KorrekturGutschriftTest(VaBkBasis):
    """Korrektur mit Vorzeichenwechsel: V1 NZ 200/38; V2 (1350/256,50) -> 150/28,50, Gutschrift 59,50 (netto 50, USt 9,50) im Februar."""

    def setUp(self):
        super().setUp()
        self.v1abr = self.verbuchte_v1()
        self.heute.return_value = D2
        v2 = self.geprueft_v2(self.v1abr, '1350.00', '256.50')
        self.verbuche(v2, D2)

    def test_februar_kz81_minus_50_und_4d_gegen_buchung_ust(self):
        a = self.auswertung(FEB)
        (z,) = self.zeilen(a, '81', 'kennzahl')
        self.assertEqual((z.bemessungsgrundlage_exakt, z.steuer), (D('-50.00'), D('-9.50')))
        self.abst_status(a, '4a', '4b', '4d')
        (x,) = self.abst(a, '4d')
        self.assertIn('-9.50', x.text)


class ReineMieteTest(VaBkBasis):
    """Ohne BK-Buchungen aendern sich weder Zeilen noch Abstimmungen noch Hash."""

    def test_zeitraum_ohne_bk_hat_keine_bk_zeilen_und_kein_4d(self):
        a = self.auswertung(DEZ_2027)
        for kz in ('81', '86', '48'):
            self.assertEqual(self.davon_bk(a, kz), [])
        self.assertEqual(self.abst(a, '4d'), [])
        self.assertEqual([x.kennung for x in a.abstimmungen if x.nummer == 4], ['4a', '4b'])

    def test_offene_fragen_s8_s9(self):
        a = self.auswertung(DEZ_2027)
        text = ' '.join(a.offene_fragen)
        self.assertIn('S8', text)
        self.assertIn('S9', text)

    def test_hash_von_reiner_miete_ohne_bk_aenderung(self):
        h1 = uv_verbuchen.vorschau(self.objekt, *DEZ_2027).vorschau_hash
        h2 = uv_verbuchen.vorschau(self.objekt, *DEZ_2027).vorschau_hash
        self.assertEqual(h1, h2)


class J2Test(VaBkBasis):
    """Der J2-Block (Vorauszahlung/Guthaben) fuehrt BK-Nachzahlung und BK-Gutschrift (Guthaben) nicht auf."""

    def test_j2_ohne_bk_nachzahlung_und_ohne_bk_gutschrift(self):
        abr = self.szenario(methode='ist')
        self.verbuche(abr, D1)
        self.heute.return_value = D2
        self.zahl_ss(self.sollstellungen(self.v1)[0], D2)
        a = self.auswertung(FEB)
        self.assertEqual([z for z in a.j2.ist + a.j2.soll if z.mietvertrag_id == self.v1.pk], [])

    def test_j2_gutschrift_ist_kein_guthaben(self):
        abr = self.szenario('1050.00', '199.50', v2_alt='1319.50', methode='ist')
        self.verbuche(abr, D1)
        a = self.auswertung(JAN)
        self.assertEqual([z for z in a.j2.ist + a.j2.soll if z.art == 'guthaben'], [])


class VoranmeldungVerbuchenTest(VaBkBasis):
    """Die Voranmeldung eines Zeitraums MIT BK-Buchungen laesst sich vorschauen und verbuchen (die BK-Zeilen/-Abstimmung 4d stoeren Hash und Sperre nicht);
    danach ist das Verbuchen/Stornieren einer BK-Abrechnung mit Datum im Zeitraum gesperrt (``va_zeitraum_verbucht``, 6c-2)."""

    def setUp(self):
        super().setUp()
        self.heute.return_value = D2                      # Januar 2028 ist abgelaufen

    def _vorschau(self):
        return uv_verbuchen.vorschau(self.objekt, *JAN)

    def test_vorschau_ohne_hindernis_nachzahlung(self):
        abr = self.szenario()
        self.verbuche(abr, D1)
        v = self._vorschau()
        self.assertEqual(v.hindernisse, ())
        self.assertEqual(v.ust_betrag, D('38.00'))

    def test_vorschau_ohne_hindernis_erstattung(self):
        abr = self.szenario('1050.00', '199.50', v2_alt='1319.50')
        self.verbuche(abr, D1)
        v = self._vorschau()
        self.assertEqual(v.hindernisse, ())
        self.assertEqual(v.ust_betrag, D('-28.50'))

    def test_hash_aendert_sich_mit_der_bk_buchung(self):
        leer = self._vorschau().vorschau_hash
        abr = self.szenario()
        self.verbuche(abr, D1)
        self.assertNotEqual(self._vorschau().vorschau_hash, leer)

    def test_verbuchen_der_voranmeldung(self):
        from apps.buchhaltung.models import UStVoranmeldung
        abr = self.szenario()
        self.verbuche(abr, D1)
        v = self._vorschau()
        va = uv_verbuchen.verbuche_voranmeldung(self.objekt, JAN[0], JAN[1], v.vorschau_hash, self.user)
        self.assertEqual(UStVoranmeldung.objects.filter(pk=va.pk).count(), 1)
