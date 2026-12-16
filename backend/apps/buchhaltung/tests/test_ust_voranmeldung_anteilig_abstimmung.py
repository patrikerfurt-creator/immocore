"""
Stufe 5c-3: Voranmeldungs-Auswertung und anteilige Vorsteuer — Abstimmungen 7e/7f und der Hinweis „Gemeinkosten ohne Vorsteuerabzug“.

* 7e (Warnung, sperrt nichts): Quote anteiliger Rechnungen mit Freigabe im Zeitraum — Snapshot gegen aktiven vorlaeufigen Schluessel
  (Quote ersetzt) und Auto-Flaechenquote (Prognose, Stichtag Zeitraumende) gegen aktive Quote (Schwelle > 5 Prozentpunkte).
* 7f (Hinweis, Status ok + „Hinweis:“, sperrt nichts): Jahresausgleich offen im letzten Zeitraum eines Jahres und danach.
* Hinweis „Gemeinkosten ohne Vorsteuerabzug in gemischt genutzten Objekten“ (ersetzt „Aufteilung offen (Stufe 5c)“).

Zahlenbasis wie 5c-2 (``AnteiligBasis``): gemischtes Objekt, vorlaeufiger Schluessel 2027 mit 40 %, Flag an.
"""
from datetime import date
from unittest import mock

from django.test import override_settings

from apps.buchhaltung.services.ust_voranmeldung_service import UStAuswertung, ust_voranmeldung_csv, werte_aus
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import SPERRENDE_ABSTIMMUNGEN
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.ust_va_hilfen import FEB_BIS, FEB_VON, Q1_BIS, Q1_VON
from apps.objekte.models import Einheit, Verteilerschluessel, VerteilerschluesselWert
from apps.personen.models import Mietvertrag
from apps.rechnungen.tests.test_vorsteuer_anteilig_buchung import AnteiligBasis

FEB_10 = date(2027, 2, 10)
DEZ_10 = date(2027, 12, 10)
DEZ_VON, DEZ_BIS = date(2027, 12, 1), date(2027, 12, 31)
Q4_VON, Q4_BIS = date(2027, 10, 1), date(2027, 12, 31)
JUL_VON, JUL_BIS = date(2027, 7, 1), date(2027, 7, 31)
JAN28_VON, JAN28_BIS = date(2028, 1, 1), date(2028, 1, 31)
Q1_28_VON, Q1_28_BIS = date(2028, 1, 1), date(2028, 3, 31)
SERVICE_HEUTE = 'apps.buchhaltung.services.miet_sollstellung_service._heute'
URL = '/api/v1/ust-voranmeldungen/auswertung/'
EXPORT = '/api/v1/ust-voranmeldungen/auswertung-export/'


class _Basis(AnteiligBasis):

    def aus(self, von=FEB_VON, bis=FEB_BIS) -> UStAuswertung:
        return werte_aus([self.objekt], von, bis)

    @staticmethod
    def abst(a, kennung):
        treffer = [x for x in a.abstimmungen if x.kennung == kennung]
        assert len(treffer) == 1, (kennung, [x.kennung for x in a.abstimmungen])
        return treffer[0]

    @staticmethod
    def ist_hinweis(ab) -> bool:
        return ab.status == 'ok' and ab.text.startswith('Hinweis:')

    def flaechen(self, *werte):
        """Flaechenschluessel mit je einem Wert je Einheit des Objekts (Reihenfolge nach Einheitsnummer)."""
        vs = Verteilerschluessel.objects.create(objekt=self.objekt, schluessel='001', bezeichnung='Wohnfläche',
                                                vs_typ='flaeche', aktiv=True)
        einheiten = list(Einheit.objects.filter(objekt=self.objekt).order_by('einheit_nr'))
        assert len(einheiten) == len(werte), (len(einheiten), werte)
        for e, w in zip(einheiten, werte):
            VerteilerschluesselWert.objects.create(schluessel=vs, einheit=e, wirtschaftsjahr=0, beteiligt=True, wert=D(w))
        return vs

    def steuerfreie_einheit(self):
        return Einheit.objects.get(pk=Mietvertrag.objects.filter(umsatzsteuer_option=False).first().einheit_id)


# ===========================================================================================================
# 7e
# ===========================================================================================================
class Abstimmung7eTest(_Basis):

    def test_keine_anteilig_rechnung_ist_ok(self):
        a = self.aus()
        e = self.abst(a, '7e')
        self.assertEqual(e.status, 'ok')
        self.assertIn('Keine Rechnungen', e.text)
        self.assertEqual(self.abst(a, '7e').nummer, 7)

    def test_rechnung_ausserhalb_des_zeitraums_zaehlt_nicht(self):
        self.anteilig(datum=FEB_10)
        self.schluessel_feststellen('60.00')
        self.assertEqual(self.abst(self.aus(date(2027, 3, 1), date(2027, 3, 31)), '7e').status, 'ok')

    def test_quote_unveraendert_ist_ok_auch_mit_berechenbarer_auto_quote(self):
        self.flaechen('100', '100')                                           # Auto-Quote = 50 %
        self.schluessel_feststellen('50.00')
        self.anteilig(datum=FEB_10)
        e = self.abst(self.aus(), '7e')
        self.assertEqual(e.status, 'ok', e.text)
        self.assertIn('1 Rechnung(en)', e.text)
        self.assertIn('Keine Quote-Abweichung festgestellt', e.text)

    def test_schluessel_ersetzt_warnt_mit_rechnungsnummer_und_quoten(self):
        self.anteilig(datum=FEB_10)                                           # Snapshot 40 %
        self.schluessel_feststellen('60.00')                                  # ersetzt den Schluessel
        a = self.aus()
        e = self.abst(a, '7e')
        self.assertEqual(e.status, 'warnung')
        self.assertIn('RE-001', e.text)
        self.assertIn('40.00 %', e.text)
        self.assertIn('60.00 %', e.text)
        self.assertEqual([x.kennung for x in a.abstimmungen if x.status == 'fehler'], [])

    def test_gleiche_quote_neuer_schluessel_ist_keine_abweichung(self):
        self.anteilig(datum=FEB_10)
        self.schluessel_feststellen('40.00')                                  # neue Version, gleiche Quote
        self.assertEqual(self.abst(self.aus(), '7e').status, 'ok')

    def test_viele_rechnungen_werden_gekuerzt(self):
        for _ in range(7):
            self.anteilig(datum=FEB_10)
        self.schluessel_feststellen('60.00')
        e = self.abst(self.aus(), '7e')
        self.assertEqual(e.status, 'warnung')
        self.assertIn('bei 7 Rechnung(en)', e.text)
        self.assertIn('… (+2 weitere)', e.text)
        self.assertEqual(e.text.count('Quote bei Freigabe'), 5)

    def test_auto_quote_weicht_ueber_5_prozentpunkte_ab_vertragswechsel(self):
        self.flaechen('100', '100')
        self.schluessel_feststellen('50.00')
        self.anteilig(datum=FEB_10)
        self.assertEqual(self.abst(self.aus(Q1_VON, Q1_BIS), '7e').status, 'ok')
        Mietvertrag.objects.filter(umsatzsteuer_option=False).update(umsatzsteuer_option=True)   # Vertragswechsel im Quartal
        e = self.abst(self.aus(Q1_VON, Q1_BIS), '7e')
        self.assertEqual(e.status, 'warnung')
        self.assertIn('100.00 %', e.text)
        self.assertIn('50.00 %', e.text)
        self.assertIn('Quote prüfen bzw. neu feststellen', e.text)
        self.assertIn('31.03.2027', e.text)

    def test_auto_quote_weicht_ab_ohne_snapshot_abweichung(self):
        self.flaechen('100', '100')                                           # Auto 50 %, aktiv 40 % -> 10 Pp
        self.anteilig(datum=FEB_10)
        e = self.abst(self.aus(), '7e')
        self.assertEqual(e.status, 'warnung')
        self.assertNotIn('Quote bei Freigabe', e.text)
        self.assertIn('Abweichung über 5 Prozentpunkte', e.text)

    def test_abweichung_bis_5_prozentpunkte_ist_ok_ueber_5_warnt(self):
        """Auto-Quote 50 %; Schwelle > 5 Pp (genau 5 = ok). Je Fall neuer Schluessel + neue Rechnung."""
        self.flaechen('100', '100')
        for quote, warnt in (('48.00', False), ('45.00', False), ('55.00', False), ('44.99', True), ('55.01', True)):
            with self.subTest(quote=quote):
                self.schluessel_feststellen(quote)
                self.anteilig(datum=FEB_10)
                e = self.abst(self.aus(), '7e')
                # fruehere Rechnungen tragen eine alte Quote (Snapshot-Abweichung) -> hier nur die Auto-Quote-Abweichung beurteilen
                self.assertEqual('Abweichung über 5 Prozentpunkte' in e.text, warnt, e.text)

    def test_auto_quote_nicht_berechenbar_ist_kein_fehler(self):
        self.anteilig(datum=FEB_10)                                           # kein Flaechenschluessel im Objekt
        a = self.aus()
        e = self.abst(a, '7e')
        self.assertEqual(e.status, 'ok', e.text)
        self.assertIn('nicht berechenbar', e.text)
        self.assertIn('Verteilerschlüssel', e.text)
        self.assertEqual([x.kennung for x in a.abstimmungen if x.status == 'fehler'], [])

    def test_auto_quote_nicht_berechenbar_und_snapshot_abweichung_warnt_nur_wegen_snapshot(self):
        self.anteilig(datum=FEB_10)
        self.schluessel_feststellen('70.00')
        e = self.abst(self.aus(), '7e')
        self.assertEqual(e.status, 'warnung')
        self.assertIn('nicht berechenbar', e.text)

    def test_stornierte_freigabe_zaehlt_nicht(self):
        from apps.rechnungen.services.rechnung_storno_service import storniere_rechnung_freigabe
        r = self.anteilig(datum=FEB_10)
        self.schluessel_feststellen('60.00')
        storniere_rechnung_freigabe(r, 'Erfassungsfehler', self.user)
        e = self.abst(self.aus(), '7e')
        self.assertEqual(e.status, 'ok')
        self.assertIn('Keine Rechnungen', e.text)


# ===========================================================================================================
# 7f
# ===========================================================================================================
class Abstimmung7fTest(_Basis):

    def test_zeitraum_mitten_im_jahr_kein_hinweis(self):
        self.anteilig(datum=FEB_10)
        for von, bis in ((FEB_VON, FEB_BIS), (Q1_VON, Q1_BIS), (JUL_VON, JUL_BIS)):
            f = self.abst(self.aus(von, bis), '7f')
            self.assertEqual(f.status, 'ok')
            self.assertFalse(self.ist_hinweis(f), (von, f.text))

    def test_letzter_zeitraum_dezember_zeigt_hinweis(self):
        self.anteilig(datum=FEB_10)
        f = self.abst(self.aus(DEZ_VON, DEZ_BIS), '7f')
        self.assertTrue(self.ist_hinweis(f), f.text)
        self.assertIn('Jahresausgleich für 2027 noch offen', f.text)
        self.assertNotIn('Stufe 5c-4', f.text)                                  # 5c-4b: Platzhaltertext entfernt
        self.assertIn('1 Rechnung(en)', f.text)
        self.assertIn('76.00', f.text)

    def test_letzter_zeitraum_q4_zeigt_hinweis(self):
        self.anteilig(datum=DEZ_10)
        self.assertTrue(self.ist_hinweis(self.abst(self.aus(Q4_VON, Q4_BIS), '7f')))

    def test_folgejahr_zeigt_hinweis(self):
        self.anteilig(datum=FEB_10)
        for von, bis in ((JAN28_VON, JAN28_BIS), (Q1_28_VON, Q1_28_BIS)):
            f = self.abst(self.aus(von, bis), '7f')
            self.assertTrue(self.ist_hinweis(f), (von, f.text))
            self.assertIn('Jahresausgleich für 2027', f.text)

    def test_kein_anteilig_im_jahr_kein_hinweis(self):
        self.freigeben(datum=FEB_10, kz='nicht')                              # nur 'nicht', keine anteilige Rechnung
        for von, bis in ((DEZ_VON, DEZ_BIS), (JAN28_VON, JAN28_BIS)):
            f = self.abst(self.aus(von, bis), '7f')
            self.assertFalse(self.ist_hinweis(f), f.text)
            self.assertEqual(f.status, 'ok')

    def test_anteilig_nur_im_folgejahr_kein_hinweis_fuer_vorjahr(self):
        self.schluessel_feststellen('40.00', jahr=2028)
        self.assertFalse(self.ist_hinweis(self.abst(self.aus(DEZ_VON, DEZ_BIS), '7f')))

    def test_stornierte_freigabe_zaehlt_nicht(self):
        from apps.rechnungen.services.rechnung_storno_service import storniere_rechnung_freigabe
        r = self.anteilig(datum=FEB_10)
        storniere_rechnung_freigabe(r, 'Erfassungsfehler', self.user)
        self.assertFalse(self.ist_hinweis(self.abst(self.aus(DEZ_VON, DEZ_BIS), '7f')))

    def test_gutschrift_mindert_die_summe(self):
        self.anteilig(datum=FEB_10)
        self.anteilig(datum=FEB_10, gutschrift=True, netto='100.00', ust='19.00')      # 40 % von 19,00 = 7,60
        f = self.abst(self.aus(DEZ_VON, DEZ_BIS), '7f')
        self.assertIn('2 Rechnung(en)', f.text)
        self.assertIn('68.40', f.text)                                                 # 76,00 - 7,60

    def test_bedingung_ist_in_funktion_gekapselt(self):
        from apps.buchhaltung.services import ust_voranmeldung_service as svc
        self.anteilig(datum=FEB_10)
        with mock.patch.object(svc, '_jahresausgleich_offen', return_value=False):    # 5c-4: Ausgleich bereits verbucht
            f = self.abst(self.aus(DEZ_VON, DEZ_BIS), '7f')
        self.assertFalse(self.ist_hinweis(f))
        self.assertTrue(svc._jahresausgleich_offen(self.objekt, 2027))


# ===========================================================================================================
# Sperren / Verbuchen / Export
# ===========================================================================================================
class SperreUndExportTest(_Basis):

    def test_sperrende_abstimmungen_unveraendert_und_7e_7f_sind_nie_fehler(self):
        self.assertEqual(tuple(SPERRENDE_ABSTIMMUNGEN), (2, 5, 7))
        self.anteilig(datum=FEB_10)
        self.schluessel_feststellen('60.00')
        for von, bis in ((FEB_VON, FEB_BIS), (DEZ_VON, DEZ_BIS), (JAN28_VON, JAN28_BIS)):
            a = self.aus(von, bis)
            self.assertNotEqual(self.abst(a, '7e').status, 'fehler')
            self.assertNotEqual(self.abst(a, '7f').status, 'fehler')

    def test_verbuchen_gelingt_mit_7e_warnung(self):
        r = self.anteilig(datum=FEB_10)
        self.schluessel_feststellen('60.00')
        self.assertEqual(self.abst(self.aus(), '7e').status, 'warnung')
        v = self.vorschau()
        self.assertTrue(v.verbuchbar, v.hindernisse)
        va = self.verbuche()
        self.assertEqual(va.vorsteuer_betrag, r.vorsteuer_betrag)

    def test_verbuchen_gelingt_mit_7f_hinweis_im_dezember(self):
        self.anteilig(datum=DEZ_10)
        with mock.patch(SERVICE_HEUTE, return_value=date(2028, 1, 15)):
            a = self.aus(DEZ_VON, DEZ_BIS)
            self.assertTrue(self.ist_hinweis(self.abst(a, '7f')))
            v = self.vorschau(DEZ_VON, DEZ_BIS)
            self.assertTrue(v.verbuchbar, v.hindernisse)
            va = self.verbuche(DEZ_VON, DEZ_BIS)
        self.assertEqual(va.vorsteuer_betrag, D('76.00'))

    def test_dict_und_csv_enthalten_7e_und_7f(self):
        self.anteilig(datum=FEB_10)
        self.schluessel_feststellen('60.00')
        a = self.aus(DEZ_VON, DEZ_BIS)
        self.assertEqual([x['kennung'] for x in a.als_dict()['abstimmungen'] if x['nummer'] == 7],
                         ['7a', '7b', '7c', '7d', '7e', '7f', '7g'])
        csv_text = ust_voranmeldung_csv(self.aus())
        self.assertIn('Abstimmung 7e;', csv_text)
        self.assertIn('Abstimmung 7f;', csv_text)

    def test_api_auswertung_und_export_enthalten_7e_7f(self):
        self.anteilig(datum=FEB_10)
        self.schluessel_feststellen('60.00')
        q = [('objekt', str(self.objekt.id)), ('von', '2027-02-01'), ('bis', '2027-02-28')]
        resp = self.api.get(URL, q)
        self.assertEqual(resp.status_code, 200, resp.content)
        je_kennung = {x['kennung']: x for x in resp.json()['abstimmungen']}
        self.assertEqual(je_kennung['7e']['status'], 'warnung')
        self.assertEqual(je_kennung['7f']['status'], 'ok')
        self.assertEqual({'nummer', 'kennung', 'titel', 'status', 'text', 'betrag'}, set(je_kennung['7e']))
        export = self.api.get(EXPORT, q)
        self.assertEqual(export.status_code, 200)
        text = export.content.decode('utf-8-sig')
        self.assertIn('Abstimmung 7e;', text)
        self.assertIn('Abstimmung 7f;', text)


# ===========================================================================================================
# Hinweis „Gemeinkosten ohne Vorsteuerabzug in gemischt genutzten Objekten“
# ===========================================================================================================
class GemeinkostenHinweisTest(_Basis):

    @staticmethod
    def gemeinkosten(a):
        return [h for h in a.hinweise if h.startswith('Gemeinkosten ohne Vorsteuerabzug in gemischt genutzten Objekten')]

    def test_gemeinkosten_im_gemischten_objekt_werden_gezaehlt_neuer_text(self):
        self.freigeben(datum=FEB_10, kz='nicht')                              # Gemeinkosten (kein Kostenverursacher)
        a = self.aus()
        treffer = self.gemeinkosten(a)
        self.assertEqual(len(treffer), 1)
        self.assertIn('1 Rechnungen, Σ USt 190.00', treffer[0])
        self.assertIn('bewusst „Kein Vorsteuerabzug“', treffer[0])
        self.assertIn('§ 15 Abs. 4 UStG', treffer[0])
        self.assertIn('nur über „Vorsteuer anteilig“, derzeit freigeschaltet', treffer[0])      # Flag an (Klassen-Override)
        self.assertFalse(any(h.startswith('Aufteilung offen') for h in a.hinweise))

    def test_flag_aus_text_nennt_noch_nicht_freigeschaltet(self):
        self.freigeben(datum=FEB_10, kz='nicht')
        with override_settings(VORSTEUER_ANTEILIG_AKTIV=False):
            treffer = self.gemeinkosten(self.aus())
        self.assertIn('derzeit noch nicht freigeschaltet', treffer[0])
        self.assertIn('VORSTEUER_ANTEILIG_AKTIV', treffer[0])

    def test_rechnung_fuer_steuerfreie_einheit_wird_nicht_mitgezaehlt(self):
        self.freigeben(datum=FEB_10, kz='nicht', kostenverursacher=self.steuerfreie_einheit())
        a = self.aus()
        self.assertEqual(self.gemeinkosten(a), [])
        self.assertTrue(any('1 Rechnungen' in h and 'ohne Vorsteuerabzug' in h for h in a.hinweise))   # allgemeiner Hinweis bleibt

    def test_nur_die_gemeinkosten_zaehlen_bei_mischung(self):
        self.freigeben(datum=FEB_10, kz='nicht')
        self.freigeben(datum=FEB_10, kz='nicht', netto='500.00', ust='95.00', kostenverursacher=self.steuerfreie_einheit())
        a = self.aus()
        allgemein = [h for h in a.hinweise if h.startswith('Rechnungen ohne Vorsteuerabzug')]
        self.assertIn('2 Rechnungen', allgemein[0])
        self.assertIn('1 Rechnungen, Σ USt 190.00', self.gemeinkosten(a)[0])

    def test_anteilig_wird_nicht_mitgezaehlt(self):
        self.anteilig(datum=FEB_10)
        a = self.aus()
        self.assertEqual(self.gemeinkosten(a), [])
        self.assertFalse(any(h.startswith('Rechnungen ohne Vorsteuerabzug') for h in a.hinweise))
        self.freigeben(datum=FEB_10, kz='nicht', netto='500.00', ust='95.00')
        treffer = self.gemeinkosten(self.aus())
        self.assertIn('1 Rechnungen, Σ USt 95.00', treffer[0])

    def test_rein_steuerpflichtiges_objekt_kein_hinweis(self):
        Mietvertrag.objects.filter(umsatzsteuer_option=False).update(umsatzsteuer_option=True)
        self.freigeben(datum=FEB_10, kz='nicht')
        self.assertEqual(self.gemeinkosten(self.aus()), [])


# ===========================================================================================================
# Kz-66-Hinweistext
# ===========================================================================================================
class Kz66HinweisTextTest(_Basis):

    def test_text_nennt_anteiligen_abzug_und_ausnahmen(self):
        h = [x for x in self.aus().hinweise if x.startswith('Vorsteuer (Kz 66) enthält nur')]
        self.assertEqual(len(h), 1)
        self.assertIn('„Vorsteuer anteilig“', h[0])
        self.assertIn('nach der Quote abziehbaren Anteil', h[0])
        self.assertIn('Direktaufwand ohne Rechnung', h[0])
        self.assertIn('WKZ', h[0])
        self.assertIn('auch in gemischt genutzten Objekten ohne anteiligen Abzug', h[0])
        self.assertNotIn('Aufteilung der Vorsteuer in gemischt genutzten Objekten (Stufe 5c)', h[0])
