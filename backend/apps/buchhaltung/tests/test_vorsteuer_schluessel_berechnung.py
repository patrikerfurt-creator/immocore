"""Stufe 5c-1: Auto-Quote (Flaechenquote, nur lesend) und Vorschlag der vorlaeufigen Quote.

Heute = 15.12.2027 (MietBasis); Jahr 2026 hat 365 Tage, 2024 ist ein Schaltjahr (366 Tage).
"""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import override_settings

from apps.buchhaltung.models import Buchung, VorsteuerSchluessel
from apps.buchhaltung.services import vorsteuer_schluessel_service as svc
from apps.buchhaltung.tests.miet_basis import D, lege_objekt
from apps.buchhaltung.tests.vorsteuer_schluessel_hilfen import ALT, SchluesselBasis
from apps.rechnungen.models import Rechnung


class FlaechenquoteTest(SchluesselBasis):

    def quote(self, jahr=2026, modus='ist', stichtag=None, objekt=None):
        return svc.berechne_flaechenquote(objekt or self.objekt, jahr, modus, stichtag)

    def test_zwei_einheiten_steuerpflichtig_und_steuerfrei(self):
        e1 = self.einheit_mit_vertrag(True)
        e2 = self.einheit_mit_vertrag(False)
        b = self.quote()
        self.assertEqual(b.quote, D('50.00'))
        self.assertEqual(b.flaeche_steuerpflichtig_tage, D('36500.0000'))
        self.assertEqual(b.flaeche_gesamt_tage, D('73000.0000'))
        self.assertEqual(b.hindernisse, ())
        self.assertEqual(self.zeile(b, e1)['steuerpflichtige_tage'], 365)
        self.assertEqual(self.zeile(b, e2)['steuerpflichtige_tage'], 0)
        self.assertEqual(self.zeile(b, e1)['tage'], 365)

    def test_unterjaehriger_wechsel_steuerfrei_zu_steuerpflichtig(self):
        e = self.einheit('100')
        self.vertrag(e, False, ALT, date(2026, 6, 30))
        self.vertrag(e, True, date(2026, 7, 1))
        b = self.quote()
        self.assertEqual(self.zeile(b, e)['steuerpflichtige_tage'], 184)             # 01.07.-31.12.
        self.assertEqual(b.quote, D('50.41'))                                        # 184/365 = 50,4109...
        self.assertEqual(len(self.zeile(b, e)['vertrag_ids']), 2)

    def test_wechsel_im_schaltjahr_366_tage(self):
        e = self.einheit('100')
        self.vertrag(e, False, ALT, date(2024, 6, 30))
        self.vertrag(e, True, date(2024, 7, 1))
        b = self.quote(2024)
        self.assertEqual((self.zeile(b, e)['steuerpflichtige_tage'], self.zeile(b, e)['tage']), (184, 366))
        self.assertEqual(b.quote, D('50.27'))                                        # 184/366 = 50,2732...

    def test_tage_gewichtung_mit_flaeche_ueber_zwei_einheiten(self):
        self.einheit_mit_vertrag(True, flaeche='100', beginn=date(2026, 7, 1))
        self.einheit_mit_vertrag(False, flaeche='100')
        b = self.quote()
        self.assertEqual(b.quote, D('25.20'))                                        # 100*184 / (200*365) = 25,205...

    def test_leerstand_steht_nur_im_nenner(self):
        self.einheit_mit_vertrag(True, flaeche='100')
        leer = self.einheit('100')                                                   # nie vermietet
        b = self.quote()
        self.assertEqual(b.quote, D('50.00'))
        self.assertEqual((self.zeile(b, leer)['steuerpflichtige_tage'], self.zeile(b, leer)['vertrag_ids']), (0, []))
        self.assertTrue(any('Leerstand' in h for h in b.hinweise))

    def test_leerstand_vor_vertragsbeginn_und_nach_vertragsende(self):
        e = self.einheit('100')
        self.vertrag(e, True, date(2026, 4, 1), date(2026, 9, 30))                   # 30+31+30+31+31+30 = 183 Tage... 01.04.-30.09.
        b = self.quote()
        self.assertEqual(self.zeile(b, e)['steuerpflichtige_tage'], 183)
        self.assertEqual(b.quote, D('50.13'))                                        # 183/365 = 50,1369...

    def test_vertrag_ohne_ende_laeuft_bis_jahresende(self):
        e = self.einheit('100')
        self.vertrag(e, True, date(2026, 12, 1))
        self.assertEqual(self.zeile(self.quote(), e)['steuerpflichtige_tage'], 31)

    def test_vertrag_ausserhalb_des_jahres_zaehlt_nicht(self):
        e1 = self.einheit('100')
        self.vertrag(e1, True, ALT, date(2025, 12, 31))
        e2 = self.einheit('100')
        self.vertrag(e2, True, date(2027, 1, 1))
        b = self.quote()
        self.assertEqual(b.quote, D('0.00'))
        self.assertEqual((self.zeile(b, e1)['vertrag_ids'], self.zeile(b, e2)['vertrag_ids']), ([], []))

    def test_jahreswert_gewinnt_vor_zeitlosem_wert(self):
        e1 = self.einheit('100')                                                     # zeitlos 100
        self.flaeche_wert(e1, '50', wirtschaftsjahr=2026)                            # Jahreswert 50
        self.vertrag(e1, True)
        e2 = self.einheit_mit_vertrag(False, flaeche='100')                          # nur zeitlos
        b = self.quote()
        self.assertEqual((self.zeile(b, e1)['flaeche'], self.zeile(b, e1)['flaeche_quelle']), ('50.0000', 'jahr'))
        self.assertEqual((self.zeile(b, e2)['flaeche'], self.zeile(b, e2)['flaeche_quelle']), ('100.0000', 'zeitlos'))
        self.assertEqual(b.quote, D('33.33'))                                        # 50 / 150
        self.assertEqual(self.quote(2025).quote, D('50.00'))                         # anderes Jahr: zeitlos 100 / 200

    def test_nicht_beteiligte_oder_nullwerte_zaehlen_nicht_als_flaeche(self):
        self.einheit_mit_vertrag(True, flaeche='100')
        self.einheit_mit_vertrag(False, flaeche='100', beteiligt=False)
        b = self.quote()
        self.assertIsNone(b.quote)
        self.assertIn('fehlt ein Flächenwert', b.hindernisse[0])

    def test_inaktiver_flaechenschluessel_wird_ignoriert(self):
        self.vs.aktiv = False
        self.vs.save()
        weiterer = self.flaechenschluessel(schluessel='002', bezeichnung='Nutzfläche')
        e = self.einheit('80', vs=weiterer)
        self.vertrag(e, True)
        self.assertEqual(self.quote().quote, D('100.00'))

    # --- Hindernisse ----------------------------------------------------------------------------
    def test_hindernis_kein_flaechenschluessel(self):
        self.vs.delete()
        e = self.einheit(None)
        self.vertrag(e, True)
        b = self.quote()
        self.assertIsNone(b.quote)
        self.assertFalse(b.berechenbar)
        self.assertIn('keinen Verteilerschlüssel vom Typ „Fläche“', b.hindernisse[0])
        self.assertIsNone(b.flaeche_gesamt_tage)

    def test_hindernis_mehrere_flaechenschluessel(self):
        self.flaechenschluessel(schluessel='002', bezeichnung='Nutzfläche')
        self.einheit_mit_vertrag(True)
        b = self.quote()
        self.assertIsNone(b.quote)
        self.assertIn('mehrere Flächenschlüssel', b.hindernisse[0])

    def test_hindernis_einheit_ohne_flaechenwert(self):
        self.einheit_mit_vertrag(True)
        ohne = self.einheit(None)
        b = self.quote()
        self.assertIsNone(b.quote)
        self.assertIn(ohne.flaechennummer, b.hindernisse[0])
        self.assertEqual(self.zeile(b, ohne)['flaeche'], None)                       # Grundlage trotzdem geliefert
        self.assertEqual(len(b.einheiten), 2)

    def test_hindernis_flaeche_null(self):
        self.einheit_mit_vertrag(True, flaeche='0')
        self.assertIsNone(self.quote().quote)

    def test_hindernis_objekt_ohne_einheiten_summe_null(self):
        b = self.quote()
        self.assertIsNone(b.quote)
        self.assertIn('keine Einheiten', b.hindernisse[0])

    # --- Rundung ---------------------------------------------------------------------------------
    def test_rundung_wird_abgerundet(self):
        self.einheit_mit_vertrag(True)
        self.einheit_mit_vertrag(False)
        self.einheit_mit_vertrag(False)
        self.assertEqual(self.quote().quote, D('33.33'))                             # 1/3 = 33,333...

    def test_rundung_zwei_drittel_nicht_aufgerundet(self):
        self.einheit_mit_vertrag(True)
        self.einheit_mit_vertrag(True)
        self.einheit_mit_vertrag(False)
        self.assertEqual(self.quote().quote, D('66.66'))                             # nicht 66,67

    def test_quote_100_wenn_alle_steuerpflichtig(self):
        self.einheit_mit_vertrag(True)
        self.einheit_mit_vertrag(True, flaeche='33.3333')
        self.assertEqual(self.quote().quote, D('100.00'))

    # --- Vertragslage ---------------------------------------------------------------------------
    def test_gleichzeitig_aktiver_vertrag_ohne_option_zaehlt_nicht(self):
        e = self.einheit('100')
        self.vertrag(e, True, ALT, date(2026, 12, 31))
        self.vertrag(e, False, date(2026, 4, 1))                                     # laeuft ab 01.04. parallel
        b = self.quote()
        self.assertEqual(self.zeile(b, e)['steuerpflichtige_tage'], 90)              # nur 01.01.-31.03.
        self.assertEqual(b.quote, D('24.65'))                                        # 90/365 = 24,657...
        self.assertTrue(any('mit und ohne Umsatzsteueroption' in h for h in b.hinweise))

    def test_zwei_option_vertraege_ueberlappend_zaehlen_tage_nur_einmal(self):
        e = self.einheit('100')
        self.vertrag(e, True, ALT, date(2026, 6, 30))
        self.vertrag(e, True, date(2026, 3, 1))
        self.assertEqual(self.zeile(self.quote(), e)['steuerpflichtige_tage'], 365)

    def test_einheit_eines_anderen_objekts_zaehlt_nicht(self):
        fremd = lege_objekt('990499')
        fremd_vs = self.flaechenschluessel(objekt=fremd)
        f = self.einheit('500', objekt=fremd, vs=fremd_vs)
        self.vertrag(f, False)
        self.einheit_mit_vertrag(True, flaeche='100')
        b = self.quote()
        self.assertEqual(b.quote, D('100.00'))
        self.assertEqual(len(b.einheiten), 1)
        self.assertEqual(self.quote(objekt=fremd).quote, D('0.00'))

    # --- Modus Prognose -------------------------------------------------------------------------
    def test_prognose_stichtag_1_januar_schreibt_ganzes_jahr_fort(self):
        e1 = self.einheit_mit_vertrag(True, beginn=ALT)                              # am 01.01. aktiv, mit Option
        e2 = self.einheit('100')
        self.vertrag(e2, False, ALT, date(2026, 6, 30))                              # am 01.01. steuerfrei
        self.vertrag(e2, True, date(2026, 7, 1))                                     # ab 01.07. Option -> Ist-Tage 184
        ist = self.quote(modus='ist')
        # Stichtag explizit 1.1.: der Default ist seit der Nachbesserung 'heute, auf das Jahr begrenzt' (31.12.2026)
        prognose = self.quote(modus='prognose', stichtag=date(2026, 1, 1))
        self.assertEqual(ist.quote, D('75.20'))                                      # (365 + 184) / 730 = 75,205...
        self.assertEqual(prognose.quote, D('50.00'))                                 # e2 am Stichtag steuerfrei
        self.assertEqual(prognose.stichtag, date(2026, 1, 1))
        self.assertEqual(self.zeile(prognose, e1)['steuerpflichtige_tage'], 365)
        self.assertTrue(any('Prognose' in h for h in prognose.hinweise))
        self.assertIsNone(ist.stichtag)

    def test_prognose_mit_eigenem_stichtag(self):
        e = self.einheit('100')
        self.vertrag(e, False, ALT, date(2026, 6, 30))
        self.vertrag(e, True, date(2026, 7, 1))
        self.assertEqual(self.quote(modus='prognose', stichtag=date(2026, 1, 1)).quote, D('0.00'))   # Default waere 31.12.
        b = self.quote(modus='prognose', stichtag=date(2026, 8, 1))
        self.assertEqual(b.quote, D('100.00'))                                       # ganzjaehrig fortgeschrieben
        self.assertEqual(self.zeile(b, e)['steuerpflichtige_tage'], 365)

    # --- Default-Stichtag der Prognose: heute, auf das Jahr begrenzt -----------------------------
    def test_default_stichtag_laufendes_jahr_ist_heute_und_beendete_vertraege_zaehlen_nicht(self):
        e1 = self.einheit_mit_vertrag(True, beginn=ALT, ende=date(2027, 3, 31))      # am 01.01.2027 aktiv, vor heute beendet
        e2 = self.einheit_mit_vertrag(True, beginn=ALT)
        b = self.quote(2027, modus='prognose')
        self.assertEqual(b.stichtag, date(2027, 12, 15))                              # heute (HEUTE der Testbasis)
        self.assertEqual((self.zeile(b, e1)['steuerpflichtige_tage'], self.zeile(b, e2)['steuerpflichtige_tage']), (0, 365))
        self.assertEqual(b.quote, D('50.00'))
        # zum Vergleich: expliziter Stichtag 1.1. zaehlt den beendeten Vertrag noch mit
        self.assertEqual(self.quote(2027, modus='prognose', stichtag=date(2027, 1, 1)).quote, D('100.00'))
        self.assertEqual(svc.vorschlag_vorlaeufige_quote(self.objekt, 2027).prognose.stichtag, date(2027, 12, 15))

    def test_default_stichtag_zukunftsjahr_ist_1_januar_vorjahr_ist_31_dezember(self):
        self.assertEqual(svc.standard_stichtag(2028), date(2028, 1, 1))
        self.assertEqual(svc.standard_stichtag(2100), date(2100, 1, 1))
        self.assertEqual(svc.standard_stichtag(2027), date(2027, 12, 15))
        self.assertEqual(svc.standard_stichtag(2026), date(2026, 12, 31))
        self.assertEqual(svc.standard_stichtag(2000), date(2000, 12, 31))
        self.einheit_mit_vertrag(True, beginn=date(2028, 1, 1))                       # erst im Zukunftsjahr beginnend
        self.assertEqual(self.quote(2028, modus='prognose').stichtag, date(2028, 1, 1))
        self.assertEqual(self.quote(2028, modus='prognose').quote, D('100.00'))
        e = self.einheit('100')
        self.vertrag(e, True, ALT, date(2026, 12, 30))                                # vor dem 31.12. beendet
        self.assertEqual(self.quote(2026, modus='prognose').stichtag, date(2026, 12, 31))
        self.assertEqual(self.zeile(self.quote(2026, modus='prognose'), e)['steuerpflichtige_tage'], 0)

    def test_default_stichtag_ist_ueber_heute_injizierbar(self):
        from unittest import mock
        with mock.patch('apps.buchhaltung.services.miet_sollstellung_service._heute', return_value=date(2026, 5, 20)):
            self.assertEqual(svc.standard_stichtag(2026), date(2026, 5, 20))
            self.assertEqual(svc.standard_stichtag(2025), date(2025, 12, 31))
            self.assertEqual(svc.standard_stichtag(2027), date(2027, 1, 1))

    def test_prognose_nur_vertraege_die_am_stichtag_aktiv_sind(self):
        e = self.einheit_mit_vertrag(True, beginn=ALT, ende=date(2026, 3, 31))       # vor dem Stichtag beendet
        b = self.quote(modus='prognose', stichtag=date(2026, 6, 1))
        self.assertEqual((b.quote, self.zeile(b, e)['vertrag_ids']), (D('0.00'), []))

    def test_prognose_gleichzeitiger_vertrag_ohne_option_am_stichtag(self):
        e = self.einheit('100')
        self.vertrag(e, True, ALT, date(2026, 12, 31))
        self.vertrag(e, False, date(2026, 4, 1))
        self.assertEqual(self.quote(modus='prognose', stichtag=date(2026, 5, 1)).quote, D('0.00'))
        self.assertEqual(self.quote(modus='prognose', stichtag=date(2026, 2, 1)).quote, D('100.00'))

    def test_ungueltige_eingaben(self):
        for jahr in (1999, 2101, '2026', True, None):
            with self.subTest(jahr=jahr), self.assertRaises(ValidationError):
                self.quote(jahr)
        with self.assertRaises(ValidationError):
            self.quote(modus='irgendwas')

    def test_grundlage_ist_json_faehig_und_vollstaendig(self):
        import json
        e = self.einheit_mit_vertrag(True)
        g = self.quote().grundlage()
        json.dumps(g)
        self.assertEqual(g['berechnungsmodus'], 'ist')
        self.assertEqual(g['jahr'], 2026)
        self.assertEqual(g['flaechenschluessel']['bezeichnung'], 'Wohnfläche')
        zeile = g['einheiten'][0]
        self.assertEqual(
            set(zeile), {'einheit_id', 'einheit_nr', 'flaechennummer', 'flaeche', 'flaeche_quelle',
                         'steuerpflichtige_tage', 'tage', 'vertrag_ids'},
        )
        self.assertEqual(zeile['einheit_id'], str(e.pk))

    def test_berechnung_veraendert_keine_buchungen_oder_rechnungen(self):
        self.einheit_mit_vertrag(True)
        self.einheit_mit_vertrag(False)
        vorher = (Buchung.objects.count(), Rechnung.objects.count(), VorsteuerSchluessel.objects.count())
        self.quote()
        self.quote(modus='prognose')
        svc.vorschlag_vorlaeufige_quote(self.objekt, 2026)
        self.assertEqual(
            (Buchung.objects.count(), Rechnung.objects.count(), VorsteuerSchluessel.objects.count()), vorher,
        )


@override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
class VorschlagTest(SchluesselBasis):

    def test_vorschlag_ist_das_minimum_von_prognose_und_vorjahr(self):
        self.einheit_mit_vertrag(True)
        self.einheit_mit_vertrag(False)                                              # Prognose 2027: 50,00
        svc.stelle_schluessel_fest(self.objekt, 2026, 'endgueltig', 'umsatz', self.user, quote='30',
                                   begruendung='Umsatzschlüssel laut Steuerberater')
        v = svc.vorschlag_vorlaeufige_quote(self.objekt, 2027)
        self.assertEqual((v.prognose.quote, v.vorjahr_endquote, v.vorschlag), (D('50.00'), D('30.00'), D('30.00')))
        self.assertEqual(v.als_dict(), {'prognose_quote': '50.00', 'vorjahr_endquote': '30.00', 'vorschlag': '30.00'})

    def test_vorschlag_minimum_wenn_vorjahr_hoeher(self):
        self.einheit_mit_vertrag(True)
        self.einheit_mit_vertrag(False)
        svc.stelle_schluessel_fest(self.objekt, 2026, 'endgueltig', 'umsatz', self.user, quote='80',
                                   begruendung='Umsatzschlüssel laut Steuerberater')
        self.assertEqual(svc.vorschlag_vorlaeufige_quote(self.objekt, 2027).vorschlag, D('50.00'))

    def test_vorjahr_fehlt_vorschlag_ist_die_prognose(self):
        self.einheit_mit_vertrag(True)
        v = svc.vorschlag_vorlaeufige_quote(self.objekt, 2027)
        self.assertEqual((v.vorjahr_endquote, v.vorschlag), (None, D('100.00')))

    def test_prognose_nicht_berechenbar_vorschlag_ist_das_vorjahr(self):
        self.einheit_mit_vertrag(True)
        self.einheit(None)                                                           # Flaechenwert fehlt
        svc.stelle_schluessel_fest(self.objekt, 2026, 'endgueltig', 'sonstig', self.user, quote='40',
                                   begruendung='Schlüssel sonstiger Art laut StB')
        v = svc.vorschlag_vorlaeufige_quote(self.objekt, 2027)
        self.assertEqual((v.prognose.quote, v.vorschlag), (None, D('40.00')))

    def test_nichts_vorhanden_kein_vorschlag(self):
        v = svc.vorschlag_vorlaeufige_quote(self.objekt, 2027)
        self.assertEqual((v.prognose.quote, v.vorjahr_endquote, v.vorschlag), (None, None, None))

    def test_nur_aktiver_endgueltiger_vorjahresschluessel_zaehlt(self):
        self.einheit_mit_vertrag(True)
        vorl = svc.stelle_schluessel_fest(self.objekt, 2026, 'vorlaeufig', 'umsatz', self.user, quote='10',
                                          begruendung='vorläufig laut Steuerberater')
        end = svc.stelle_schluessel_fest(self.objekt, 2026, 'endgueltig', 'umsatz', self.user, quote='20',
                                         begruendung='endgültig laut Steuerberater')
        svc.storniere_schluessel(end, 'falsch erfasst', self.user)
        v = svc.vorschlag_vorlaeufige_quote(self.objekt, 2027)
        self.assertIsNone(v.vorjahr_endquote)                                        # vorlaeufig zaehlt nicht, storniert auch nicht
        self.assertEqual(vorl.status, 'aktiv')
