"""Phase 6b-1: zeitraumbezogene Hindernisse/Warnungen ``bk_hindernisse`` (Regeln a-i, W1, W3) und die 6a-Sicht ``bk_zuordnung_hindernisse``."""
from datetime import date
from unittest import mock

from django.utils import timezone

from apps.buchhaltung.models import MietBKKostenposition
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_stammdaten_service as stammdaten
from apps.buchhaltung.services.bk_stammdaten_service import bk_hindernisse
from apps.buchhaltung.tests.bk_abrechnung_basis import AbrBasis, BIS, D, VON
from apps.buchhaltung.tests.bk_basis import lege_einheit, lege_objekt, lege_wj_mit_kontenrahmen
from apps.konten.models import Konto
from apps.objekte.models import Wirtschaftsjahr
from apps.personen.models import MietvertragPersonen


class HindernisBasis(AbrBasis):

    def h(self, von=VON, bis=BIS, objekt=None, **kw):
        return bk_hindernisse(objekt or self.objekt, von, bis, **kw)

    def codes_h(self, **kw):
        return self.codes(self.h(**kw))

    def vollstaendig(self):
        """Alle Kostenkonten zugeordnet (Vorbelegung)."""
        stammdaten.uebernehme_vorbelegung(self.objekt, self.user)

    def bestaetigt(self, vertrag, art='wohnraum'):
        vertrag.mietverhaeltnis_art = art
        vertrag.mietverhaeltnis_art_bestaetigt_am = timezone.now()
        vertrag.save()
        return vertrag

    def vertrag_fertig(self, einheit, **kw):
        """Vertrag mit Umlagemodell 'abrechnung', bestaetigter Art und 'alle BetrKV' - erzeugt kein Vertrags-Hindernis."""
        kw.setdefault('bk_umlage_modell', 'abrechnung')
        kw.setdefault('bk_alle_betrkv', True)
        return self.bestaetigt(self.vertrag(einheit, **kw))


class ZeitraumAufbauTest(HindernisBasis):

    def test_schema_der_eintraege(self):
        h = self.h()
        self.assertTrue(h)
        for e in h:
            self.assertEqual({'code', 'schwere', 'art', 'konto', 'meldung'} <= set(e), True)
            self.assertIn(e['schwere'], ('hindernis', 'warnung'))
            self.assertEqual(e['schwere'], e['art'])

    def test_ohne_passendes_wirtschaftsjahr(self):
        self.assertEqual(self.codes_h(von=date(2028, 1, 1), bis=date(2028, 12, 31)), ['kein_wirtschaftsjahr'])
        self.assertEqual(self.codes_h(von=date(2026, 7, 1), bis=date(2027, 6, 30)), ['kein_wirtschaftsjahr'])      # ueber die Jahresgrenze

    def test_vollstaendig_ist_ohne_hindernis(self):
        self.vollstaendig()
        self.assertEqual([e for e in self.h() if e['schwere'] == 'hindernis'], [])

    def test_nur_lesend(self):
        self.vollstaendig()
        self.vertrag(self.e1)
        vorher = (MietBKKostenposition.objects.count(), Konto.objects.count())
        self.h()
        self.assertEqual((MietBKKostenposition.objects.count(), Konto.objects.count()), vorher)


class StichtagTest(HindernisBasis):
    """(a) nur die am Stichtag (zeitraum_von) gueltige Zuordnung je Konto, nur Konten des Abrechnungs-Wirtschaftsjahres."""

    def test_zuordnung_erst_nach_dem_stichtag_gilt_nicht(self):
        self.vollstaendig()
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='50900', kontoname='Neu')
        self.zuordnung('50900', 'hauswart', gueltig_ab=date(2027, 7, 1), vs=None, schluessel_art='einheiten')
        h = [x for x in self.h() if x['code'] == 'konto_ohne_zuordnung']
        self.assertEqual([x['konto'] for x in h], ['50900'])                            # Stichtag 1.1.: Zuordnung gilt erst ab 1.7.
        self.assertEqual([x for x in self.h(von=date(2027, 7, 1)) if x['code'] == 'konto_ohne_zuordnung'], [])

    def test_juengste_gueltige_zuordnung_gewinnt(self):
        self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='flaeche')                                   # ab 1.1.: Schluessel fehlt
        self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='einheiten', gueltig_ab=date(2027, 4, 1))    # ab 1.4.: ok
        z = stammdaten.gueltige_zuordnungen(self.objekt, date(2027, 1, 1))['50100']
        self.assertEqual(z.schluessel_art, 'flaeche')
        self.assertEqual(stammdaten.gueltige_zuordnungen(self.objekt, date(2027, 4, 1))['50100'].schluessel_art, 'einheiten')
        self.assertIn('schluessel_fehlt', self.codes_h(von=date(2027, 1, 1), bis=date(2027, 3, 31)))
        self.assertNotIn('schluessel_fehlt', self.codes_h(von=date(2027, 4, 1), bis=date(2027, 12, 31)))

    def test_spaetere_zuordnung_mit_umlegen_aus_gilt_ab_dem_stichtag(self):
        self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='flaeche')
        self.zuordnung('50100', 'hauswart', vs=None, umlegen=False, gueltig_ab=date(2027, 7, 1))
        self.assertIn('schluessel_fehlt', self.codes_h())
        self.assertNotIn('schluessel_fehlt', self.codes_h(von=date(2027, 7, 1)))

    def test_nur_konten_des_abrechnungs_wirtschaftsjahres(self):
        self.vollstaendig()
        wj28 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2028, beginn_monat=1, status='offen')
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='50910', kontoname='Nur 2028')
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='50900', kontoname='Nur 2027')
        konten = {x['konto'] for x in self.h() if x['code'] == 'konto_ohne_zuordnung'}
        self.assertEqual(konten, {'50900'})
        konten28 = {x['konto'] for x in self.h(von=date(2028, 1, 1), bis=date(2028, 12, 31)) if x['code'] == 'konto_ohne_zuordnung'}
        self.assertIn('50910', konten28)
        self.assertNotIn('50900', konten28)

    def test_teilzeitraum_im_jahr_nutzt_stichtag_des_teilzeitraums(self):
        self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='einheiten', gueltig_ab=date(2027, 4, 1))
        self.assertIn('50100', [x['konto'] for x in self.h(von=date(2027, 1, 1), bis=date(2027, 3, 31)) if x['code'] == 'konto_ohne_zuordnung'])
        self.assertNotIn('50100', [x['konto'] for x in self.h(von=date(2027, 4, 1), bis=date(2027, 6, 30)) if x['code'] == 'konto_ohne_zuordnung'])


class KostenquelleManuellTest(HindernisBasis):
    """(b) SEV/manuell: keine Konto-Zuordnungs-Hindernisse, stattdessen Hinweis."""

    def test_manuell_ohne_konto_hindernisse_mit_hinweis(self):
        self.objekt.bk_kostenquelle = 'manuell'
        h = self.h()
        self.assertEqual([x for x in h if x['code'] in ('konto_ohne_zuordnung', 'schluessel_fehlt', 'kostenart_inaktiv')], [])
        hinweis = [x for x in h if x['code'] == 'kostenpositionen_manuell']
        self.assertEqual([x['schwere'] for x in hinweis], ['warnung'])
        self.assertIn('manuell erfassen', hinweis[0]['meldung'])

    def test_buchungen_hat_den_hinweis_nicht_aber_die_konto_hindernisse(self):
        codes = self.codes_h()
        self.assertIn('konto_ohne_zuordnung', codes)
        self.assertNotIn('kostenpositionen_manuell', codes)

    def test_manuell_prueft_weiter_vertraege(self):
        self.objekt.bk_kostenquelle = 'manuell'
        self.vertrag(self.e1, bk_umlage_modell='abrechnung')
        self.assertIn('mietverhaeltnis_art_fehlt', self.codes_h())

    def test_manuell_personenpruefung_nach_schluessel_der_positionen(self):
        self.objekt.bk_kostenquelle = 'manuell'
        self.vertrag(self.e1)
        abr = self.abrechnung()
        self.assertNotIn('personenzahl_fehlt', self.codes_h(abrechnung=abr))
        service.lege_kostenposition_manuell_an(abr, self.art('hauswart'), '', 'Hauswart', '100', '19', 'personen', 'Aus der WEG-Abrechnung', 'weg_abrechnung', self.user)
        self.assertIn('personenzahl_fehlt', self.codes_h(abrechnung=abr))


class PersonenTest(HindernisBasis):
    """(c) Personen-Check fuer ALLE Vertraege im Zeitraum, mit ``personen_tage_ohne_angabe``, nur bei Personenschluessel."""

    def setUp(self):
        super().setUp()
        self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='personen')

    def fehlt(self, **kw):
        return [x for x in self.h(**kw) if x['code'] == 'personenzahl_fehlt']

    def test_beendeter_vertrag_im_zeitraum_ohne_personen_ist_hindernis(self):
        v = self.vertrag(self.e1, ende=date(2027, 6, 30))
        h = self.fehlt()
        self.assertEqual([(x['mietvertrag_id'], x['fehlende_tage']) for x in h], [(v.pk, 181)])
        self.assertEqual(h[0]['konto'], '50100')

    def test_vertrag_ohne_umlagemodell_zaehlt_mit(self):
        v = self.vertrag(self.e1, bk_umlage_modell='pauschale')
        self.assertEqual([x['mietvertrag_id'] for x in self.fehlt()], [v.pk])

    def test_vertrag_vor_dem_zeitraum_beendet_ist_kein_hindernis(self):
        self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2026, 12, 31))
        self.assertEqual(self.fehlt(), [])

    def test_vertrag_nach_dem_zeitraum_ist_kein_hindernis(self):
        self.vertrag(self.e1, beginn=date(2028, 1, 1))
        self.assertEqual(self.fehlt(), [])

    def test_bestandsvertrag_mit_frueherem_eintrag_ist_abgedeckt(self):
        v = self.vertrag(self.e1, beginn=date(2020, 1, 1))
        MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=date(2026, 5, 1), anzahl=2)       # nach Vertragsbeginn, aber vor dem Zeitraum
        self.assertEqual(self.fehlt(), [])

    def test_bestandsvertrag_mit_eintrag_mitten_im_zeitraum_ist_hindernis(self):
        v = self.vertrag(self.e1, beginn=date(2020, 1, 1))
        MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=date(2027, 3, 1), anzahl=2)
        h = self.fehlt()
        self.assertEqual([x['fehlende_tage'] for x in h], [59])
        self.assertIn('01.03.2027', h[0]['meldung'])

    def test_nur_der_abgedeckte_teil_des_zeitraums_zaehlt(self):
        """Vertrag beginnt erst im Juli: der Eintrag zum Vertragsbeginn genuegt, obwohl der Zeitraum frueher beginnt."""
        v = self.vertrag(self.e1, beginn=date(2027, 7, 1))
        MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=date(2027, 7, 1), anzahl=1)
        self.assertEqual(self.fehlt(), [])

    def test_eintrag_nach_vertragsbeginn_im_zeitraum_ist_hindernis(self):
        v = self.vertrag(self.e1, beginn=date(2027, 7, 1))
        MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=date(2027, 7, 11), anzahl=1)
        self.assertEqual([x['fehlende_tage'] for x in self.fehlt()], [10])

    def test_ohne_personenschluessel_keine_pruefung(self):
        from apps.buchhaltung.models import BKKostenzuordnung
        BKKostenzuordnung.objects.all().delete()
        self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='einheiten')
        self.vertrag(self.e1)
        self.assertEqual(self.fehlt(), [])

    def test_personenschluessel_ohne_umlegen_zaehlt_nicht(self):
        from apps.buchhaltung.models import BKKostenzuordnung
        BKKostenzuordnung.objects.all().update(umlegen=False)
        self.vertrag(self.e1)
        self.assertEqual(self.fehlt(), [])

    def test_6a_sicht_unveraendert_nur_nicht_beendete_abrechnungsvertraege(self):
        self.vertrag(self.e1, ende=date(2027, 6, 30))                              # beendet
        self.vertrag(self.e2, bk_umlage_modell='pauschale')                        # kein Umlagemodell 'abrechnung'
        self.assertEqual([x for x in stammdaten.bk_zuordnung_hindernisse(self.objekt) if x['code'] == 'personenzahl_fehlt'], [])
        self.assertEqual(len(self.fehlt()), 2)


class VertragsHindernisTest(HindernisBasis):
    """(d) Art leer/unbestaetigt, (e) weder BetrKV noch Kostenarten, (f) Gewerbe-Zusatzart bei Wohnraum."""

    def test_art_leer(self):
        v = self.vertrag(self.e1, bk_umlage_modell='abrechnung', bk_alle_betrkv=True)
        h = [x for x in self.h() if x['code'] == 'mietverhaeltnis_art_fehlt']
        self.assertEqual([x['mietvertrag_id'] for x in h], [v.pk])
        self.assertEqual(h[0]['schwere'], 'hindernis')

    def test_art_gesetzt_aber_nicht_bestaetigt(self):
        v = self.vertrag(self.e1, bk_umlage_modell='abrechnung', bk_alle_betrkv=True, mietverhaeltnis_art='wohnraum')
        self.assertIsNone(v.mietverhaeltnis_art_bestaetigt_am)
        self.assertIn('mietverhaeltnis_art_fehlt', self.codes_h())

    def test_art_bestaetigt_ist_ok(self):
        self.vertrag_fertig(self.e1)
        self.assertNotIn('mietverhaeltnis_art_fehlt', self.codes_h())

    def test_nur_vertraege_mit_umlagemodell_abrechnung(self):
        self.vertrag(self.e1, bk_umlage_modell='pauschale')
        self.vertrag(self.e2, bk_umlage_modell='keine')
        codes = self.codes_h()
        for c in ('mietverhaeltnis_art_fehlt', 'vertrag_ohne_kostenarten', 'gewerbe_art_bei_wohnraum'):
            self.assertNotIn(c, codes)

    def test_beendeter_vertrag_im_zeitraum_wird_geprueft(self):
        v = self.vertrag(self.e1, bk_umlage_modell='abrechnung', ende=date(2027, 3, 31))
        self.assertIn(v.pk, [x['mietvertrag_id'] for x in self.h() if x['code'] == 'mietverhaeltnis_art_fehlt'])

    def test_vertrag_vor_dem_zeitraum_wird_nicht_geprueft(self):
        self.vertrag(self.e1, bk_umlage_modell='abrechnung', beginn=date(2020, 1, 1), ende=date(2026, 12, 31))
        self.assertNotIn('mietverhaeltnis_art_fehlt', self.codes_h())

    def test_weder_betrkv_noch_kostenarten(self):
        v = self.bestaetigt(self.vertrag(self.e1, bk_umlage_modell='abrechnung'))
        self.assertEqual([x['mietvertrag_id'] for x in self.h() if x['code'] == 'vertrag_ohne_kostenarten'], [v.pk])
        v.bk_alle_betrkv = True
        v.save()
        self.assertNotIn('vertrag_ohne_kostenarten', self.codes_h())
        v.bk_alle_betrkv = False
        v.save()
        v.bk_kostenarten.add(self.art('hauswart'))
        self.assertNotIn('vertrag_ohne_kostenarten', self.codes_h())

    def test_gewerbe_zusatzart_bei_wohnraum(self):
        v = self.vertrag_fertig(self.e1, bk_alle_betrkv=False)
        v.bk_kostenarten.add(self.art('hauswart'), self.art('verwaltung'))
        h = [x for x in self.h() if x['code'] == 'gewerbe_art_bei_wohnraum']
        self.assertEqual([x['mietvertrag_id'] for x in h], [v.pk])
        self.assertIn('Verwaltung', h[0]['meldung'])

    def test_gewerbe_zusatzart_bei_gewerbe_ist_ok(self):
        v = self.vertrag_fertig(self.e1, bk_alle_betrkv=False)
        v.mietverhaeltnis_art = 'gewerbe'
        v.save()
        v.bk_kostenarten.add(self.art('verwaltung'))
        self.assertNotIn('gewerbe_art_bei_wohnraum', self.codes_h())


class ErloeskontoTest(HindernisBasis):
    """(g) Konto 41610 im Wirtschaftsjahr des (spaeteren) Abrechnungsdatums: Warnung, Hindernis erst in 6c."""

    def w(self, **kw):
        return [x for x in self.h(**kw) if x['code'] == 'erloeskonto_41610_fehlt']

    def test_vorhanden_keine_warnung(self):
        with mock.patch.object(stammdaten, '_heute', return_value=date(2027, 6, 1)):
            self.assertEqual(self.w(), [])

    def test_fehlt_im_wirtschaftsjahr_warnung(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='41610').delete()
        with mock.patch.object(stammdaten, '_heute', return_value=date(2027, 6, 1)):
            w = self.w()
        self.assertEqual([(x['schwere'], x['konto']) for x in w], [('warnung', '41610')])
        self.assertIn('2027', w[0]['meldung'])

    def test_abrechnungsdatum_der_abrechnung_bestimmt_das_jahr(self):
        abr = self.abrechnung()
        wj28 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2028, beginn_monat=1, status='offen')
        self.assertEqual(wj28.jahr, 2028)                                           # ohne Kontenrahmen: kein 41610
        abr.abrechnungsdatum = date(2028, 3, 1)
        abr.save()
        self.assertEqual(len(self.w(abrechnung=abr)), 1)
        abr.abrechnungsdatum = date(2027, 12, 1)
        abr.save()
        self.assertEqual(self.w(abrechnung=abr), [])

    def test_kein_wirtschaftsjahr_zum_abrechnungsdatum(self):
        with mock.patch.object(stammdaten, '_heute', return_value=date(2030, 1, 1)):
            w = self.w()
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]['schwere'], 'warnung')

    def test_ist_nie_ein_hindernis_in_6b1(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='41610').delete()
        with mock.patch.object(stammdaten, '_heute', return_value=date(2027, 6, 1)):
            self.assertTrue(all(x['schwere'] == 'warnung' for x in self.w()))


class SchluesselUndEinheitenTest(HindernisBasis):

    def test_einheiten_schluessel_ohne_einheiten(self):
        leer = lege_objekt('990694')
        lege_wj_mit_kontenrahmen(leer)
        self.zuordnung('50100', 'hauswart', objekt=leer, vs=None, schluessel_art='einheiten')
        self.assertIn('keine_einheiten', self.codes_h(objekt=leer))

    def test_personenschluessel_ohne_einheiten(self):
        leer = lege_objekt('990693')
        lege_wj_mit_kontenrahmen(leer)
        self.zuordnung('50100', 'hauswart', objekt=leer, vs=None, schluessel_art='personen')
        self.assertIn('keine_einheiten', self.codes_h(objekt=leer))

    def test_flaeche_ohne_einheiten_ist_kein_einheitenhindernis(self):
        leer = lege_objekt('990692')
        lege_wj_mit_kontenrahmen(leer)
        self.zuordnung('50100', 'hauswart', objekt=leer, vs=None, schluessel_art='extern')
        self.assertNotIn('keine_einheiten', self.codes_h(objekt=leer))

    def test_mit_einheiten_kein_hindernis(self):
        self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='einheiten')
        self.assertNotIn('keine_einheiten', self.codes_h())

    def test_einheit_ohne_flaechenwert_bleibt_hindernis(self):
        self.zuordnung('50100', 'hauswart')
        lege_einheit(self.objekt, '3')
        self.assertIn('schluessel_werte', self.codes_h())


class HeizkostenExternTest(HindernisBasis):
    """(i) Heizkosten extern ohne Daten: Hinweis (Warnung); er entfaellt erst, wenn alle Positionen mit Schluessel 'extern' eine externe Verteilung haben."""

    def setUp(self):
        super().setUp()
        self.zuordnung('50320', 'heizung', vs=None, schluessel_art='extern')

    def test_hinweis_ohne_extern_position(self):
        h = [x for x in self.h() if x['code'] == 'heizkosten_extern_ohne_daten']
        self.assertEqual([(x['schwere'], x['konto']) for x in h], [('warnung', '50320')])
        self.assertIn('Messdienst', h[0]['meldung'])

    def test_extern_position_ohne_verteilung_haelt_den_hinweis_aufrecht(self):
        abr = self.abrechnung()
        self.assertIn('heizkosten_extern_ohne_daten', self.codes_h(abrechnung=abr))
        service.lege_kostenposition_manuell_an(abr, self.art('heizung'), '50320', 'Heizkosten', '1000', '190', 'extern', 'Abrechnung des Messdienstes', 'extern_heizkosten', self.user)
        self.assertIn('heizkosten_extern_ohne_daten', self.codes_h(abrechnung=abr))

    def test_kein_hinweis_wenn_die_extern_position_eine_verteilung_hat(self):
        abr = self.abrechnung()
        p = service.lege_kostenposition_manuell_an(abr, self.art('heizung'), '50320', 'Heizkosten', '1000', '190', 'extern', 'Abrechnung des Messdienstes', 'extern_heizkosten', self.user)
        MietBKKostenposition.objects.filter(pk=p.pk).update(herkunft={'externe_verteilung': {'je_vertrag': {}, 'begruendung': 'Messdienst-Abrechnung 2027'}})
        self.assertNotIn('heizkosten_extern_ohne_daten', self.codes_h(abrechnung=abr))

    def test_manuelle_position_anderer_quelle_ersetzt_den_hinweis_nicht(self):
        abr = self.abrechnung()
        service.lege_kostenposition_manuell_an(abr, self.art('heizung'), '50320', 'Heizkosten', '1000', '190', 'extern', 'Nur von Hand erfasst', 'manuell', self.user)
        self.assertIn('heizkosten_extern_ohne_daten', self.codes_h(abrechnung=abr))


class KostenWarnungenTest(HindernisBasis):
    """W1 Buchung ohne Beleg-USt bei Objekt mit steuerpflichtigen Vertraegen, W3 nicht umgelegte Kosten."""

    def setUp(self):
        super().setUp()
        self.vollstaendig()

    def test_w1_nur_mit_steuerpflichtigem_vertrag(self):
        self.buche('50100', '100.00', date(2027, 3, 1))
        self.assertNotIn('buchung_ohne_beleg_ust', self.codes_h())
        self.vertrag(self.e1, umsatzsteuer_option=True)
        w = [x for x in self.h() if x['code'] == 'buchung_ohne_beleg_ust']
        self.assertEqual([(x['schwere'], x['summe']) for x in w], [('warnung', D('100.00'))])

    def test_w1_nicht_ohne_buchung_ohne_beleg(self):
        self.vertrag(self.e1, umsatzsteuer_option=True)
        self.assertNotIn('buchung_ohne_beleg_ust', self.codes_h())

    def test_w1_steuerpflichtiger_vertrag_ausserhalb_des_zeitraums_zaehlt_nicht(self):
        self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2026, 12, 31), umsatzsteuer_option=True)
        self.buche('50100', '100.00', date(2027, 3, 1))
        self.assertNotIn('buchung_ohne_beleg_ust', self.codes_h())

    def test_w3_konto_ohne_zuordnung_summe_ausgewiesen(self):
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='50900', kontoname='Neu')
        self.buche('50900', '250.00', date(2027, 3, 1))
        self.buche('50900', '50.00', date(2027, 4, 1))
        w = [x for x in self.h() if x['code'] == 'kosten_nicht_umgelegt']
        self.assertEqual(len(w), 1)
        self.assertEqual((w[0]['schwere'], w[0]['summe']), ('warnung', D('300.00')))
        self.assertEqual([(k['kontonummer'], k['grund']) for k in w[0]['konten']], [('50900', 'keine_zuordnung')])

    def test_w3_umlegen_aus(self):
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='50900', kontoname='Neu')
        self.zuordnung('50900', 'hauswart', vs=None, schluessel_art='einheiten', umlegen=False)
        self.buche('50900', '80.00', date(2027, 3, 1))
        w = [x for x in self.h() if x['code'] == 'kosten_nicht_umgelegt']
        self.assertEqual([k['grund'] for k in w[0]['konten']], ['umlegen_aus'])

    def test_w3_nicht_ohne_buchungen_und_nicht_fuer_zugeordnete_konten(self):
        self.buche('50100', '80.00', date(2027, 3, 1))
        self.assertNotIn('kosten_nicht_umgelegt', self.codes_h())

    def test_w3_auch_fuer_verwaltungskonten_ohne_zuordnung(self):
        self.buche('55100', '120.00', date(2027, 3, 1))
        w = [x for x in self.h() if x['code'] == 'kosten_nicht_umgelegt']
        self.assertEqual(w[0]['summe'], D('120.00'))

    def test_manuell_bucht_keine_kostenwarnungen(self):
        self.objekt.bk_kostenquelle = 'manuell'
        self.vertrag(self.e1, umsatzsteuer_option=True)
        self.buche('50100', '100.00', date(2027, 3, 1))
        codes = self.codes_h()
        self.assertNotIn('buchung_ohne_beleg_ust', codes)
        self.assertNotIn('kosten_nicht_umgelegt', codes)

    def test_entwurf_buchung_warnung(self):
        self.buche('50100', '100.00', date(2027, 3, 1), status='entwurf')
        w = [x for x in self.h() if x['code'] == 'entwurf_buchungen_ignoriert']
        self.assertEqual([x['anzahl'] for x in w], [1])


class SechsASichtTest(HindernisBasis):
    """``bk_zuordnung_hindernisse`` bleibt die Stammdaten-Sicht der 6a (Zeitraum: neuestes offenes Wirtschaftsjahr)."""

    def test_nur_stammdaten_codes(self):
        self.vertrag(self.e1, bk_umlage_modell='abrechnung')
        self.zuordnung('50320', 'heizung', vs=None, schluessel_art='extern')
        for e in stammdaten.bk_zuordnung_hindernisse(self.objekt):
            self.assertIn(e['code'], stammdaten.STAMMDATEN_CODES)

    def test_dieselben_stammdaten_hindernisse_wie_die_zeitraumsicht(self):
        alt = [(e['code'], e['konto']) for e in stammdaten.bk_zuordnung_hindernisse(self.objekt)]
        neu = [(e['code'], e['konto']) for e in self.h(nur_stammdaten=True)]
        self.assertEqual(alt, neu)
        self.assertEqual(len(alt), 28)

    def test_ohne_wirtschaftsjahr(self):
        self.assertEqual(self.codes(stammdaten.bk_zuordnung_hindernisse(lege_objekt('990691'))), ['kein_wirtschaftsjahr'])
