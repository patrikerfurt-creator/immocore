"""BK-Nachzahlung im Mahnwesen (Nutzerentscheidung, ersetzt N22): die Nachzahlung (``typ='bk_abrechnung'``) ist MAHNBAR - aber erst, wenn die Mieterabrechnung als versendet vermerkt
ist (``versendet_am``) UND ``faellig_am`` ueberschritten ist (und die Verzugs-/Karenzregeln der Miete erfuellt sind). Davor wird nie gemahnt (die Faelligkeit D + Frist wird erst beim Versand/
Zugang nach hinten verschoben). Storniert/ersetzt/bezahlt/verrechnet -> nie Kandidat. Weiterhin AUSGESCHLOSSEN: Verzugszinsen, Kuendigungsschwelle, Lastschrift, Mietlauf, Autobuchung.

Zahlen (Basis ``KorrekturBasis``): V1 steuerpflichtig, Nachzahlung 238 (Brutto), V2 steuerfrei, Nachzahlung 180; Abrechnungsdatum 15.01.2028, Faelligkeit 14.02.2028 (30 Tage), BY (kein
Feiertag im Zeitraum): 3. Werktag 16.02., Verzug ab 17.02.2028, Stufe 1 fruehestens ab 24.02.2028 (7 Tage Karenz), Fristende Stufe 1 (Mahndatum + 14 Tage). Die Verzugs-/Karenzregeln der
Miete (``verzug_ab``) gelten unveraendert auch fuer die Nachzahlung (Nutzerentscheidung: gleiche Regeln).
"""
from datetime import date, datetime, time
from unittest import mock

from django.db.models import QuerySet
from django.test import override_settings
from django.utils import timezone

from apps.buchhaltung.models import (
    Basiszinssatz, Mahnlauf, Mahnung, MahnEinstellung, MahnungMietPosten, MietBKAbrechnung, MietBKMieterabrechnung, MietSollstellung,
)
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services import miet_mahnwesen as mahnwesen
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D1, D2
from apps.buchhaltung.tests.test_bk_folgestellen_typlisten import TypBasis
from apps.buchhaltung.tests.test_bk_zugang import ZugangBasis
from apps.personen.models import Mietvertrag

STICHTAG = date(2028, 3, 1)             # nach Faelligkeit, Verzug und Karenz
NZ_BEZEICHNUNG = 'Nachzahlung Betriebskostenabrechnung 01.01.2027–31.12.2027'


class MahnKonfig:
    """Mixin: Mahnwesen eingeschaltet (BY, Unternehmer, Basiszins, Gebuehr 2,50, 2 Stufen mit Zinsen) plus Helfer. Gilt fuer jede Basis mit V1/V2 der BK-Tests."""

    def setUp(self):
        super().setUp()
        self.objekt.bundesland = 'BY'
        self.objekt.vermieter_unternehmer = True
        self.objekt.save(update_fields=['bundesland', 'vermieter_unternehmer'])
        Mietvertrag.objects.filter(pk__in=[self.v1.pk, self.v2.pk]).update(schuldner_typ='unternehmer')
        Basiszinssatz.objects.create(gueltig_ab=date(2027, 1, 1), satz=D('1.27'), quelle='FIKTIV Test')
        Basiszinssatz.objects.create(gueltig_ab=date(2027, 7, 1), satz=D('1.52'), quelle='FIKTIV Test')
        Basiszinssatz.objects.create(gueltig_ab=date(2028, 1, 1), satz=D('1.60'), quelle='FIKTIV Test')
        MahnEinstellung.objects.create(objekt=self.objekt, mahngebuehr=D('2.50'), anzahl_mahnstufen=2, zinsen_erheben=True)
        gate = override_settings(MIET_MAHNWESEN_AKTIV=True)
        gate.enable()
        self.addCleanup(gate.disable)

    def versendet(self, ss, am=date(2028, 2, 1), weg='brief'):
        """Versand der Mieterabrechnung zur Nachzahlung vermerken (ohne die Faelligkeit zu verschieben - die bleibt 14.02.2028)."""
        MietBKMieterabrechnung.objects.filter(sollstellung=ss).update(versandweg=weg, versendet_am=timezone.make_aware(datetime.combine(am, time(12, 0))))

    def kandidaten(self, vertrag, stichtag=STICHTAG):
        return [k for k in mahnwesen.plane_mahnlauf(self.objekt, stichtag).kandidaten if k.mietvertrag_id == vertrag.pk]

    def plan(self, stichtag=STICHTAG):
        return mahnwesen.plane_mahnlauf(self.objekt, stichtag)


class MahnBasis(MahnKonfig, TypBasis):
    """Mahnwesen-Konfiguration auf der Typlisten-Basis (verbuchte Abrechnung V1/V2)."""


class MahnbarkeitBedingungenTest(MahnBasis):

    def test_ohne_versandvermerk_nie_mahnbar_auch_lange_ueberfaellig(self):
        self.verbuchte_v1()
        plan = self.plan(date(2029, 6, 30))
        self.assertEqual((plan.kandidaten, plan.ohne_lauf, plan.fehler), ([], [], []))

    def test_versendet_und_ueberfaellig_ist_kandidat_mit_bezeichnung(self):
        self.verbuchte_v1()
        nz = self.bk_nz()
        self.versendet(nz)
        (k,) = self.kandidaten(self.v1)
        (p,) = k.posten
        self.assertEqual((p.ref_id, p.art, p.bezeichnung, p.betrag_offen, p.faellig_am), (nz.pk, 'hauptforderung', NZ_BEZEICHNUNG, D('238.00'), date(2028, 2, 14)))
        self.assertEqual((k.naechste_stufe, k.hauptforderung_offen, k.nebenforderung_offen, k.gebuehr), (1, D('238.00'), D('0.00'), D('2.50')))
        self.assertEqual(k.zinsen, D('0.00'))                                              # Verzugszinsen nur auf Mieten: keine Zeile fuer die Nachzahlung
        self.assertEqual(k.zins_detail, ())

    def test_vor_und_am_faelligkeitstag_nicht_mahnbar(self):
        self.verbuchte_v1()
        self.versendet(self.bk_nz())
        for stichtag in (date(2028, 2, 10), date(2028, 2, 14)):
            self.assertEqual(self.kandidaten(self.v1, stichtag), [], stichtag)

    def test_nach_faelligkeit_aber_vor_verzug_und_karenz_nicht_mahnbar(self):
        self.verbuchte_v1()
        self.versendet(self.bk_nz())
        self.assertEqual(self.kandidaten(self.v1, date(2028, 2, 15)), [])                  # faellig_am ueberschritten, noch kein Verzug (3. Werktag 16.02., Verzug ab 17.02.)
        self.assertEqual(self.kandidaten(self.v1, date(2028, 2, 23)), [])                  # Verzug, aber Karenz (7 Tage) laeuft
        self.assertEqual(len(self.kandidaten(self.v1, date(2028, 2, 24))), 1)              # Stufe 1 wie bei der Miete

    def test_versand_nach_dem_stichtag_vermerkt_nicht_mahnbar(self):
        self.verbuchte_v1()
        self.versendet(self.bk_nz(), am=date(2028, 3, 5))
        self.assertEqual(self.kandidaten(self.v1, STICHTAG), [])
        self.assertEqual(len(self.kandidaten(self.v1, date(2028, 3, 5))), 1)

    def test_storniert_nie_kandidat(self):
        abr = self.verbuchte_v1()
        self.versendet(self.bk_nz())
        self.heute.return_value = D2
        with self.captureOnCommitCallbacks(execute=True):
            verbuchung.storniere_abrechnung(abr.pk, self.user, 'Storno wegen Testfall')
        self.assertTrue(self.sollstellungen(self.v1, aktiv=False)[0].storniert_am is not None)
        self.assertEqual(self.plan().kandidaten, [])

    def test_abrechnung_ersetzt_auch_bei_offener_sollstellung_kein_kandidat(self):
        abr = self.verbuchte_v1()
        self.versendet(self.bk_nz())
        QuerySet.update(MietBKAbrechnung.objects.filter(pk=abr.pk), status='ersetzt')           # am Modell-Guard (unveraenderlich) vorbei: nur der Mahn-Guard wird geprueft
        self.assertEqual(self.kandidaten(self.v1), [])
        QuerySet.update(MietBKAbrechnung.objects.filter(pk=abr.pk), status='verbucht')
        self.assertEqual(len(self.kandidaten(self.v1)), 1)

    def test_korrekturversion_alte_version_ersetzt_nie_nur_die_versendete_neue_differenz_ist_mahnbar(self):
        v1 = self.verbuchte_v1()
        alt = self.bk_nz()
        self.versendet(alt)
        self.heute.return_value = D2
        self.verbuchte_v2(v1, datum=D2)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=v1.pk).status, 'ersetzt')
        alt_ss, neu = self.sollstellungen(self.v1)                                        # Differenzverfahren: die alte Nachzahlung bleibt offen, dazu die Differenz
        self.assertEqual((alt_ss.pk, neu.summe_brutto), (alt.pk, D('119.00')))
        self.assertEqual(self.kandidaten(self.v1, date(2028, 3, 20)), [])                  # alte Version ersetzt (nie), neue Differenz noch nicht versendet
        self.versendet(neu, am=date(2028, 2, 5))
        (k,) = self.kandidaten(self.v1, date(2028, 3, 20))
        self.assertEqual([p.ref_id for p in k.posten], [neu.pk])
        self.assertEqual((k.posten[0].bezeichnung, k.hauptforderung_offen), (NZ_BEZEICHNUNG, D('119.00')))

    def test_bezahlt_nie_kandidat_teilbezahlt_mit_rest(self):
        self.verbuchte_v1()
        nz = self.bk_nz()
        self.versendet(nz)
        self.heute.return_value = D2
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
        erfasse_miet_zahlung(nz.personenkonto, self.bank(), D('200.00'), D2, self.user, sollstellungs_ids=[nz.pk])
        (k,) = self.kandidaten(self.v1)
        self.assertEqual((k.hauptforderung_offen, k.posten[0].betrag_offen, k.posten[0].betrag_ursprung), (D('38.00'), D('38.00'), D('238.00')))
        erfasse_miet_zahlung(nz.personenkonto, self.bank(), D('38.00'), D2, self.user, sollstellungs_ids=[nz.pk])
        self.assertEqual(self.kandidaten(self.v1), [])

    def test_rest_unter_mindestrueckstand_nicht_mahnbar(self):
        self.verbuchte_v1()
        nz = self.bk_nz()
        self.versendet(nz)
        self.heute.return_value = D2
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
        erfasse_miet_zahlung(nz.personenkonto, self.bank(), D('235.00'), D2, self.user, sollstellungs_ids=[nz.pk])      # Rest 3,00 < 5,00
        self.assertEqual(self.kandidaten(self.v1), [])

    def test_steuerfrei_und_steuerpflichtig_beide_mahnbar(self):
        self.verbuchte_v1()
        nz1, nz2 = self.bk_nz(self.v1), self.bk_nz(self.v2)
        self.versendet(nz1)
        self.versendet(nz2)
        k1, k2 = self.kandidaten(self.v1)[0], self.kandidaten(self.v2)[0]
        self.assertEqual((nz1.umsatzsteuer_option, k1.hauptforderung_offen), (True, D('238.00')))        # Brutto inkl. 19 % USt
        self.assertEqual((nz2.umsatzsteuer_option, k2.hauptforderung_offen), (False, D('180.00')))
        self.assertEqual(k2.posten[0].bezeichnung, NZ_BEZEICHNUNG)

    def test_nur_ein_vertrag_versendet_nur_dieser_wird_gemahnt(self):
        self.verbuchte_v1()
        self.versendet(self.bk_nz(self.v2))
        plan = self.plan()
        self.assertEqual([k.mietvertrag_id for k in plan.kandidaten], [self.v2.pk])


class WeiterhinAusgeschlossenTest(MahnBasis):
    """Verzugszinsen, Kuendigungsschwelle, Lastschrift, Mietlauf, Autobuchung bleiben fuer die BK-Nachzahlung ausgeschlossen."""

    def test_miete_und_versendete_bk_mahnposten_beide_kuendigungsschwelle_nur_mit_miete(self):
        miete = self.miete(date(2027, 12, 1))                                              # 595 brutto
        self.verbuchte_v1()
        nz = self.bk_nz()
        self.versendet(nz)
        (k,) = self.kandidaten(self.v1)
        self.assertEqual({p.ref_id for p in k.posten}, {miete.pk, nz.pk})
        self.assertEqual(k.hauptforderung_offen, miete.summe_brutto + nz.summe_brutto)
        self.assertNotIn(mahnwesen.HINWEIS_KUENDIGUNGSSCHWELLE, k.hinweise)                # Miete allein: 1 Monatsbrutto, eine Periode; BK zaehlt nicht
        self.assertEqual([z.haupt_sollstellung_id for z in k.zins_detail], [miete.pk])     # Zinsen nur auf die Miete

    def test_kuendigungsschwelle_wird_mit_mieten_weiter_ausgeloest_bk_aendert_nichts(self):
        self.miete(date(2027, 11, 1))
        self.miete(date(2027, 12, 1))
        self.verbuchte_v1()
        self.versendet(self.bk_nz())
        (k,) = self.kandidaten(self.v1, date(2028, 3, 1))
        self.assertIn(mahnwesen.HINWEIS_KUENDIGUNGSSCHWELLE, k.hinweise)                   # zwei Monatsmieten im Rueckstand (>= 2 Monatsbrutto)

    def test_verzugszinsen_service_kennt_die_nachzahlung_nicht(self):
        from apps.buchhaltung.services import miet_verzugszins_service as verzug
        self.verbuchte_v1()
        self.versendet(self.bk_nz())
        ergebnis = verzug.berechne_verzugszinsen_vertrag(Mietvertrag.objects.get(pk=self.v1.pk), STICHTAG)
        self.assertEqual((ergebnis.zeilen, ergebnis.zu_erheben), ((), D('0.00')))
        self.assertEqual(verzug.TYP_HAUPTFORDERUNG, 'miete')

    def test_lastschrift_und_mietlauf_unveraendert(self):
        from apps.buchhaltung.services import miet_lastschrift_service as lastschrift
        miete = self.miete(date(2027, 12, 1))
        self.verbuchte_v1()
        self.versendet(self.bk_nz())
        je_vertrag = lastschrift._offene_sollstellungen(self.objekt, date(2028, 6, 30), None)
        self.assertEqual([ss.pk for ss in je_vertrag[self.v1.pk]], [miete.pk])
        self.assertNotIn(self.v2.pk, je_vertrag)


class MahnlaufBkTest(MahnBasis):
    """Simulation -> Freigabe -> Ausfuehrung mit einer versendeten BK-Nachzahlung (Korrespondenz abgeklemmt)."""

    def setUp(self):
        super().setUp()
        for name in ('_erzeuge_schreiben', '_storniere_schreiben', '_pruefe_korrespondenz'):
            patcher = mock.patch.object(mahnwesen, name)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.heute.return_value = STICHTAG

    def lauf(self):
        lauf = mahnwesen.simuliere(self.objekt, STICHTAG, self.user)
        lauf = mahnwesen.gebe_frei(lauf, self.user)
        return lauf, mahnwesen.fuehre_aus(lauf, self.user)

    def test_ohne_versand_kein_lauf_mit_versand_wird_gemahnt(self):
        self.verbuchte_v1()
        nz = self.bk_nz()
        sim = mahnwesen.simuliere(self.objekt, STICHTAG, self.user)
        self.assertEqual(sim.vorschlag['vertraege'], [])
        mahnwesen.verwirf(sim, self.user)
        self.versendet(nz)
        lauf, ergebnis = self.lauf()
        self.assertEqual((ergebnis['ok'], ergebnis['fehler'], ergebnis['uebersprungen']), (1, 0, 0), ergebnis)
        m = Mahnung.objects.get(lauf=lauf, personenkonto=self.v1.personenkonto)
        self.assertEqual((m.mahnstufe, m.offene_posten_summe, m.gebuehr, m.zinsen, m.mahndatum), (1, D('238.00'), D('2.50'), D('0.00'), STICHTAG))
        (mp,) = MahnungMietPosten.objects.filter(mahnung=m)
        self.assertEqual((mp.miet_sollstellung_id, mp.mahnstufe, mp.betrag_offen_snapshot), (nz.pk, 1, D('238.00')))
        nz.refresh_from_db()
        self.assertEqual((nz.mahnstufe, nz.letzte_mahnung_am), (1, STICHTAG))
        gebuehr = MietSollstellung.objects.get(mahnung=m, typ='mahngebuehr')
        self.assertEqual(gebuehr.summe_brutto, D('2.50'))
        self.assertEqual(Mahnlauf.objects.get(pk=lauf.pk).status, 'ausgefuehrt')

    def test_zweiter_lauf_stufe_2_erst_nach_fristende_und_stufe_2_ist_die_letzte(self):
        self.verbuchte_v1()
        self.versendet(self.bk_nz())
        self.lauf()
        self.assertEqual(self.kandidaten(self.v1, date(2028, 3, 15)), [])                  # Fristende Stufe 1 = 15.03.2028 (14 Tage), Stichtag muss danach liegen
        (k,) = self.kandidaten(self.v1, date(2028, 3, 16))
        self.assertEqual(k.naechste_stufe, 2)
        self.assertEqual({p.art for p in k.posten}, {'hauptforderung', 'kosten'})          # die Mahngebuehr der 1. Mahnung ist Nebenposten
        self.assertEqual(k.nebenforderung_offen, D('2.50'))

    def test_gemahnte_nachzahlung_blockiert_den_abrechnungsstorno_weiter(self):
        abr = self.verbuchte_v1()
        self.versendet(self.bk_nz())
        self.lauf()
        with self.assertRaises(verbuchung.BKStornoBlockiert) as ctx:
            verbuchung.storniere_abrechnung(abr.pk, self.user, 'Storno trotz Mahnung')
        self.assertIn('storno_gemahnt', [h['code'] for h in ctx.exception.hindernisse])

    def test_storno_der_mahnung_stellt_den_stand_wieder_her(self):
        self.verbuchte_v1()
        nz = self.bk_nz()
        self.versendet(nz)
        lauf, _ = self.lauf()
        m = Mahnung.objects.get(lauf=lauf, personenkonto=self.v1.personenkonto)
        mahnwesen.storniere_miet_mahnung(m, 'Testgrund', self.user)
        nz.refresh_from_db()
        self.assertEqual((nz.mahnstufe, nz.letzte_mahnung_am), (0, None))
        self.assertEqual(len(self.kandidaten(self.v1)), 1)

    def test_abwahl_der_nachzahlung_als_posten_moeglich(self):
        self.miete(date(2027, 12, 1))
        self.verbuchte_v1()
        nz = self.bk_nz()
        self.versendet(nz)
        sim = mahnwesen.simuliere(self.objekt, STICHTAG, self.user)
        lauf = mahnwesen.gebe_frei(sim, self.user, abgewaehlte_posten_ids=[nz.pk])
        (e,) = [e for e in lauf.vorschlag['vertraege'] if e['mietvertrag_id'] == str(self.v1.pk)]
        self.assertEqual([p['art'] for p in e['posten']], ['hauptforderung'])
        self.assertEqual(e['ausgeschlossene_posten'], [str(nz.pk)])


class MahnKontextBkTest(MahnBasis):
    """Mahn-Schreiben-Kontext (OP-Snapshot, Gruppe ``mahnung``) und Kontoauszug-Anlage mit einer BK-Nachzahlung ohne Absturz."""

    def setUp(self):
        super().setUp()
        for name in ('_erzeuge_schreiben', '_storniere_schreiben', '_pruefe_korrespondenz'):
            patcher = mock.patch.object(mahnwesen, name)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.heute.return_value = STICHTAG
        self.verbuchte_v1()
        self.nz = self.bk_nz()
        self.versendet(self.nz)
        lauf = mahnwesen.simuliere(self.objekt, STICHTAG, self.user)
        lauf = mahnwesen.gebe_frei(lauf, self.user)
        mahnwesen.fuehre_aus(lauf, self.user)
        self.mahnung = Mahnung.objects.get(lauf=lauf, personenkonto=self.v1.personenkonto)

    def test_posten_zeilen_und_live_op_zeilen_tragen_die_bk_bezeichnung(self):
        self.versendet(self.bk_nz(self.v2))
        (k,) = self.kandidaten(self.v2)
        self.assertEqual([(z['bezeichnung'], z['betrag_offen']) for z in mahnwesen.posten_zeilen(k.posten)], [(NZ_BEZEICHNUNG, D('180.00'))])
        live = mahnwesen.offene_posten_zeilen(self.v1.personenkonto, STICHTAG)
        self.assertEqual([z['bezeichnung'] for z in live], [NZ_BEZEICHNUNG, 'Mahngebühr 1. Mahnung 01.03.2028'])

    def test_live_zeile_ohne_versandvermerk_bleibt_info_zeile(self):
        live = mahnwesen.offene_posten_zeilen(self.v2.personenkonto, STICHTAG)
        self.assertEqual([z['bezeichnung'] for z in live], ['BK-Nachzahlung 15.01.2028 (nur zur Information)'])

    def test_kontext_der_mahnung_ohne_absturz(self):
        from apps.korrespondenz.services import kontext_service
        kontext = kontext_service.baue_kontext('mahnung_stufe_2', person=self.v1.mieter, mahnung=self.mahnung, heute=STICHTAG)['mahnung']
        self.assertEqual((kontext['stufe'], kontext['summe_hauptforderung'], kontext['gebuehr'], kontext['zinsen']), (1, D('238.00'), D('2.50'), D('0.00')))
        self.assertEqual([z['bezeichnung'] for z in kontext['offene_posten']], [NZ_BEZEICHNUNG, 'Mahngebühr 1. Mahnung 01.03.2028'])
        eingefroren = kontext_service.friere_offene_posten_ein(self.v1.personenkonto, STICHTAG)
        self.assertEqual(eingefroren[0]['bezeichnung'], NZ_BEZEICHNUNG)

    def test_kontoauszug_anlage_ohne_absturz(self):
        from apps.korrespondenz.services import kontoauszug_anlage_service as anlage
        daten = anlage.baue_daten(self.v1.personenkonto, STICHTAG)
        texte = [p['text'] for p in daten['positionen']]
        self.assertIn('BK-Nachzahlung 01.01.2027–31.12.2027', texte)
        self.assertTrue(anlage.baue_template_kontext(daten)['zeilen'])


class FaelligkeitNachVersandTest(MahnKonfig, ZugangBasis):
    """Die Faelligkeit wird erst beim Versand nach hinten verschoben: bis dahin nie gemahnt, danach erst nach der NEUEN Faelligkeit (kein Verzug auf der alten)."""

    def test_versand_ueber_den_service_schiebt_und_mahnbar_erst_nach_neuer_faelligkeit(self):
        self.assertEqual(self.faellig(), date(2028, 2, 14))
        self.assertEqual(self.kandidaten(self.v2, date(2028, 3, 1)), [])                    # vor dem Versand: laengst faellig, aber nie gemahnt
        self.ok(self.manuell(self.v2, weg='brief', am=date(2028, 2, 10)))
        self.assertEqual(self.faellig(), date(2028, 3, 15))                                 # 10.02. + 4 Tage Puffer + 30 Tage
        self.assertEqual(self.kandidaten(self.v2, date(2028, 3, 1)), [])                    # versendet, aber die neue Faelligkeit ist noch nicht erreicht
        self.assertEqual(self.kandidaten(self.v2, date(2028, 3, 15)), [])
        self.assertEqual(self.kandidaten(self.v2, date(2028, 3, 24)), [])                   # Verzug ab 18.03., Karenz bis 24.03.
        (k,) = self.kandidaten(self.v2, date(2028, 3, 25))
        self.assertEqual((k.hauptforderung_offen, k.naechste_stufe, k.posten[0].bezeichnung), (D('180.00'), 1, NZ_BEZEICHNUNG))

    def test_zugang_schiebt_weiter_und_mahnung_haelt_die_faelligkeit_fest(self):
        self.ok(self.manuell(self.v2, weg='persoenlich', am=date(2028, 2, 10)))
        self.assertEqual(self.faellig(), date(2028, 3, 11))                                 # 10.02. + 30
        self.ok(self.zugang(self.v2, am=date(2028, 2, 20), art='persoenlich', nachweis='Übergabe gegen Unterschrift'))
        self.assertEqual(self.faellig(), date(2028, 3, 21))                                 # Zugang + 30: erst danach mahnbar
        self.assertEqual(self.kandidaten(self.v2, date(2028, 3, 30)), [])
        self.assertEqual(len(self.kandidaten(self.v2, date(2028, 4, 5))), 1)
