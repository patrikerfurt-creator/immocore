"""
Stufe 5c-4b: USt-Voranmeldung und Vorsteuer-Jahresausgleich — Kz 66, Klassifizierung (7b/Herkunft 3), Abstimmung 7g, 7f, Hash, Export.

Die Berichtigungsbeine des Ausgleichs liegen am 31.12.J (Dezember-/Q4-Zeitraum): Kz 66 enthaelt sie, ihr Aufwandsbein zaehlt nicht in die
Bemessungsgrundlage. Zahlenbasis: A = 1000 + 190 USt, vorlaeufig 40 %, endgueltig 45 % -> +9,50 (Rechnung im Maerz 2027).
"""
from datetime import date

from apps.buchhaltung.models import Buchung
from apps.buchhaltung.services import vorsteuer_ausgleich_service as svc
from apps.buchhaltung.services.ust_voranmeldung_service import ust_voranmeldung_csv, werte_aus
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import (
    SPERRENDE_ABSTIMMUNGEN, UStVoranmeldungKonflikt, verbuche_voranmeldung, vorschau as va_vorschau,
)
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.vorsteuer_ausgleich_buchen_hilfen import BuchenBasis
from apps.buchhaltung.tests.vorsteuer_ausgleich_hilfen import FRIST_2028, HEUTE_2029, SKONTO_2PCT, Z_2028

DEZ = (date(2027, 12, 1), date(2027, 12, 31))
Q1 = (date(2027, 1, 1), date(2027, 3, 31))
Q4 = (date(2027, 10, 1), date(2027, 12, 31))
DEZ28 = (date(2028, 12, 1), date(2028, 12, 31))


class VaBasisAusgleich(BuchenBasis):

    def aus(self, zeitraum=DEZ):
        return werte_aus([self.objekt], *zeitraum)

    @staticmethod
    def abst(a, kennung):
        treffer = [x for x in a.abstimmungen if x.kennung == kennung]
        assert len(treffer) == 1, (kennung, [x.kennung for x in a.abstimmungen])
        return treffer[0]

    @staticmethod
    def kz66(a):
        zeilen = [z for z in a.zeilen if z.kz == '66' and z.art == 'kennzahl']
        assert len(zeilen) == 1
        return zeilen[0].steuer

    def fehler(self, a):
        return [(x.kennung, x.text) for x in a.abstimmungen if x.status == 'fehler']

    def verbucht(self, quote='45.00', **kw):
        r = self.anteilig(**kw)
        self.endgueltig(quote)
        return r, self.ausgleich_verbuchen()


class Kz66UndKlassifizierungTest(VaBasisAusgleich):

    def test_dezember_enthaelt_die_beine_q1_bleibt_unveraendert(self):
        self.anteilig()
        self.endgueltig('45.00')
        self.assertEqual((self.kz66(self.aus(Q1)), self.kz66(self.aus(DEZ))), (D('76.00'), D('0.00')))
        self.ausgleich_verbuchen()
        self.assertEqual((self.kz66(self.aus(Q1)), self.kz66(self.aus(DEZ)), self.kz66(self.aus(Q4))),
                         (D('76.00'), D('9.50'), D('9.50')))

    def test_aufwandsbein_zaehlt_nicht_in_die_bemessungsgrundlage(self):
        self.verbucht()
        a = self.aus(DEZ)
        bmg = [z.bemessungsgrundlage_exakt for z in a.zeilen if z.art == 'kennzahl' and z.kz in ('81', '86', '35/36', '48')]
        self.assertTrue(bmg)
        self.assertEqual([x for x in bmg if x], [])                      # nirgends eine Bemessungsgrundlage (50100 / 9,50 zaehlt nicht)
        self.assertEqual(self.abst(a, '4a').status, 'ok')
        self.assertEqual(self.abst(a, '4b').status, 'ok')

    def test_quote_nach_unten_negative_kz66(self):
        self.anteilig()
        self.endgueltig('30.00')
        self.ausgleich_verbuchen()
        self.assertEqual(self.kz66(self.aus(DEZ)), D('-19.00'))          # Haben 1576 mindert die abziehbare Vorsteuer
        self.assertEqual(self.kz66(self.aus(Q4)) + self.kz66(self.aus(Q1)), D('57.00'))

    def test_keine_fehlwarnung_7b_und_herkunft_3(self):
        self.verbucht()
        a = self.aus(DEZ)
        self.assertEqual(self.abst(a, '7b').status, 'ok')
        self.assertIn('gehören zu einer Eingangsrechnung', self.abst(a, '7b').text)
        self.assertEqual(self.abst(a, '3').status, 'ok')
        self.assertEqual([x.kennung for x in a.abstimmungen if x.nummer == 3], ['3'])      # keine 3b
        self.assertEqual(self.fehler(a), [])

    def test_7a_und_7c_unveraendert(self):
        self.verbucht(skonto=SKONTO_2PCT)
        for zeitraum in (DEZ, Q1, Q4):
            a = self.aus(zeitraum)
            self.assertEqual(self.abst(a, '7a').status, 'ok', zeitraum)
            self.assertEqual(self.abst(a, '7c').status, 'ok', (zeitraum, self.abst(a, '7c').text))
            self.assertEqual(self.fehler(a), [], zeitraum)
        a = self.aus(DEZ)
        self.assertIn('0 Rechnung(en)', self.abst(a, '7c').text)         # Ausgleichsbeine sind keine Rechnungsbeine

    def test_storno_saldiert_kz66_und_7g_ok(self):
        _r, a = self.verbucht()
        self.ausgleich_stornieren(a)
        auswertung = self.aus(DEZ)
        self.assertEqual(self.kz66(auswertung), D('0.00'))               # Original + Gegenbuchung
        g = self.abst(auswertung, '7g')
        self.assertEqual((g.status, g.betrag), ('ok', D('0.00')))
        self.assertEqual((self.abst(auswertung, '7b').status, self.abst(auswertung, '3').status), ('ok', 'ok'))


class Abstimmung7gTest(VaBasisAusgleich):

    def test_ohne_ausgleichsbeine_ok(self):
        g = self.abst(self.aus(DEZ), '7g')
        self.assertEqual((g.nummer, g.status), (7, 'ok'))
        self.assertIn('Keine Berichtigungsbuchungen', g.text)

    def test_ok_bei_unveraendertem_ausgleich(self):
        self.verbucht()
        g = self.abst(self.aus(DEZ), '7g')
        self.assertEqual((g.status, g.betrag), ('ok', D('0.00')))
        self.assertIn('1 Jahresausgleich(e)', g.text)

    def test_abweichung_bei_manipuliertem_bein_warnung_nicht_sperrend(self):
        _r, a = self.verbucht()
        Buchung.objects.filter(vorsteuer_ausgleich=a).update(betrag=D('9.00'))
        auswertung = self.aus(DEZ)
        g = self.abst(auswertung, '7g')
        self.assertEqual((g.status, g.betrag), ('warnung', D('-0.50')))
        self.assertIn('Ausgleich 2027 (Verbucht): Hauptbuch 9.00, Nebenbuch 9.50', g.text)
        self.assertEqual(self.fehler(auswertung), [])
        self.assertEqual(tuple(SPERRENDE_ABSTIMMUNGEN), (2, 5, 7))
        self.assertTrue(va_vorschau(self.objekt, *DEZ).verbuchbar)

    def test_storniert_erwartet_null_und_erkennt_manipulierte_gegenbuchung(self):
        _r, a = self.verbucht()
        self.ausgleich_stornieren(a)
        gegen = Buchung.objects.get(vorsteuer_ausgleich=a, storno_von__isnull=False)
        Buchung.objects.filter(pk=gegen.pk).update(betrag=D('9.00'))
        g = self.abst(self.aus(DEZ), '7g')
        self.assertEqual(g.status, 'warnung')
        self.assertIn('Ausgleich 2027 (Storniert): Hauptbuch 0.50, Nebenbuch 0.00', g.text)

    def test_neuverbuchung_nach_storno_zwei_ausgleiche_im_zeitraum(self):
        _r, a1 = self.verbucht()
        self.ausgleich_stornieren(a1)
        a2 = self.ausgleich_verbuchen()
        g = self.abst(self.aus(DEZ), '7g')
        self.assertEqual((g.status, g.betrag), ('ok', D('0.00')))
        self.assertIn('2 Jahresausgleich(e)', g.text)
        self.assertEqual(self.kz66(self.aus(DEZ)), D('9.50'))
        Buchung.objects.filter(vorsteuer_ausgleich=a2, storno_von__isnull=True).update(betrag=D('9.40'))
        self.assertEqual(self.abst(self.aus(DEZ), '7g').status, 'warnung')

    def test_in_dict_csv_und_api_export(self):
        self.verbucht()
        a = self.aus(DEZ)
        self.assertEqual([x['kennung'] for x in a.als_dict()['abstimmungen'] if x['nummer'] == 7],
                         ['7a', '7b', '7c', '7d', '7e', '7f', '7g'])
        self.assertIn('Abstimmung 7g;', ust_voranmeldung_csv(a))
        q = [('objekt', str(self.objekt.id)), ('von', '2027-12-01'), ('bis', '2027-12-31')]
        resp = self.api.get('/api/v1/ust-voranmeldungen/auswertung/', q)
        self.assertEqual(resp.status_code, 200, resp.content)
        je_kennung = {x['kennung']: x for x in resp.json()['abstimmungen']}
        self.assertEqual(je_kennung['7g']['status'], 'ok')
        export = self.api.get('/api/v1/ust-voranmeldungen/auswertung-export/', q)
        self.assertEqual(export.status_code, 200)
        self.assertIn('Abstimmung 7g;', export.content.decode('utf-8-sig'))


class Abstimmung7fTest(VaBasisAusgleich):

    def test_offen_dann_ok_nach_ausgleich_dann_offen_nach_storno(self):
        self.anteilig()
        self.endgueltig('45.00')
        f = self.abst(self.aus(DEZ), '7f')
        self.assertTrue(f.text.startswith('Hinweis: Jahresausgleich für 2027 noch offen'), f.text)
        self.assertNotIn('Stufe 5c-4', f.text)
        a = self.ausgleich_verbuchen()
        f = self.abst(self.aus(DEZ), '7f')
        self.assertEqual((f.status, f.text), ('ok', 'Kein Jahresausgleich der anteiligen Vorsteuer offen (oder noch nicht fällig).'))
        self.ausgleich_stornieren(a)
        self.assertTrue(self.abst(self.aus(DEZ), '7f').text.startswith('Hinweis: Jahresausgleich für 2027 noch offen'))

    def test_nullausgleich_schliesst_das_jahr(self):
        self.anteilig()
        self.endgueltig('40.00')
        self.ausgleich_verbuchen()
        self.assertTrue(svc.aktiver_ausgleich(self.objekt, 2027))
        self.assertIn('Kein Jahresausgleich', self.abst(self.aus(DEZ), '7f').text)

    def test_folgejahr_zeigt_hinweis_bis_ausgleich_verbucht(self):
        self.anteilig()
        self.endgueltig('45.00')
        jan = (date(2028, 1, 1), date(2028, 1, 31))
        self.assertIn('Jahresausgleich für 2027 noch offen', self.abst(self.aus(jan), '7f').text)
        self.ausgleich_verbuchen()
        self.assertIn('Kein Jahresausgleich', self.abst(self.aus(jan), '7f').text)

    def test_nachlaeufer_jahr_nur_skonto_zahlung_im_folgejahr(self):
        """A3: Freigabe 2027, Skonto-Zahlung 2028. Nach Ausgleich 2027 bleibt fuer 2028 ein Ausgleich offen (nur Nachlaeufer)."""
        self.wj2028()
        r = self.anteilig(skonto=SKONTO_2PCT, skonto_frist=FRIST_2028)
        self.endgueltig('45.00')
        self.ausgleich_verbuchen(2027)
        self.bezahlen(r, Z_2028)
        f = self.abst(self.aus(DEZ28), '7f')
        self.assertTrue(f.text.startswith('Hinweis: Jahresausgleich für 2028 noch offen'), f.text)
        self.assertIn('1 Skonto-Zahlung(en) zu Rechnungen früherer Jahre', f.text)
        self.assertNotIn('2027:', f.text)                                 # 2027 ist ausgeglichen
        self.heute(HEUTE_2029)
        self.endgueltig('45.00', 2028)
        self.ausgleich_verbuchen(2028)
        self.assertIn('Kein Jahresausgleich', self.abst(self.aus(DEZ28), '7f').text)

    def test_skonto_im_selben_jahr_zaehlt_nicht_doppelt(self):
        r = self.anteilig(skonto=SKONTO_2PCT)
        self.bezahlen(r)
        self.endgueltig('45.00')
        f = self.abst(self.aus(DEZ), '7f')
        self.assertIn('1 Rechnung(en), abgezogene Vorsteuer Σ 76.00', f.text)
        self.assertNotIn('Skonto-Zahlung', f.text)

    def test_bedingung_in_funktion_gekapselt(self):
        from apps.buchhaltung.services import ust_voranmeldung_service as ust
        self.assertTrue(ust._jahresausgleich_offen(self.objekt, 2027))
        self.anteilig()
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        self.assertFalse(ust._jahresausgleich_offen(self.objekt, 2027))
        self.ausgleich_stornieren(a)
        self.assertTrue(ust._jahresausgleich_offen(self.objekt, 2027))
        self.assertTrue(ust._jahresausgleich_offen(self.objekt, 2026))


class VerbuchenUndHashTest(VaBasisAusgleich):

    def test_voranmeldung_dezember_nach_ausgleich_verbuchbar_mit_kz66(self):
        self.verbucht()
        v = va_vorschau(self.objekt, *DEZ)
        self.assertEqual((v.verbuchbar, v.vorsteuer_betrag, v.zahllast), (True, D('9.50'), D('-9.50')))
        va = verbuche_voranmeldung(self.objekt, *DEZ, v.vorschau_hash, self.user)
        self.assertEqual((va.vorsteuer_betrag, va.status), (D('9.50'), 'verbucht'))
        buchungen = list(Buchung.objects.filter(ust_voranmeldung=va).select_related('soll_konto', 'haben_konto'))
        self.assertEqual([(b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag) for b in buchungen],
                         [('1780', '1576', D('9.50'))])
        self.assertEqual(self.soll_saldo('1576'), D('76.00'))             # 85,50 - 9,50 Verrechnung (Q1 noch offen)

    def test_hash_aelterer_vorschau_nach_ausgleich_ist_veraltet(self):
        self.anteilig()
        self.endgueltig('45.00')
        alt = va_vorschau(self.objekt, *DEZ).vorschau_hash
        self.ausgleich_verbuchen()
        neu = va_vorschau(self.objekt, *DEZ).vorschau_hash
        self.assertNotEqual(alt, neu)                                     # Ausgleichsbeine sind Teil des UStVA-Hash
        vorher = Buchung.objects.count()
        with self.assertRaisesMessage(UStVoranmeldungKonflikt, 'veraltet'):
            verbuche_voranmeldung(self.objekt, *DEZ, alt, self.user)
        self.assertEqual(Buchung.objects.count(), vorher)
        verbuche_voranmeldung(self.objekt, *DEZ, neu, self.user)

    def test_hash_aendert_sich_auch_beim_storno_des_ausgleichs(self):
        _r, a = self.verbucht()
        mit = va_vorschau(self.objekt, *DEZ).vorschau_hash
        self.ausgleich_stornieren(a)
        self.assertNotEqual(va_vorschau(self.objekt, *DEZ).vorschau_hash, mit)
