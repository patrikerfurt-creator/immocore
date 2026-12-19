"""Phase 6b-2: Verteilregeln - Vermieteranteil (Leerstand, nicht vereinbarte Kostenarten, Pauschale/keine), Gewerbe-Zusatzarten, Schluessel-Sonderfaelle,
Hindernisse beim Berechnen und die Persistenz (komplettes Ersetzen)."""

from apps.buchhaltung.models import MietBKKostenposition, MietBKMieterabrechnung, MietBKMieterposition, MietBKNutzungsabschnitt
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_berechnung_basis import BerechnungsBasis
from apps.objekte.models import Objekt, VerteilerschluesselWert


class VermieteranteilTest(BerechnungsBasis):

    def test_leerstand_geht_zum_vermieter(self):
        v1 = self.vertrag_abr(self.e1)                       # e2 bleibt das ganze Jahr leer
        abr = self.abrechnung()
        p = self.position(abr, '1000.00', '190.00', 'einheiten')
        e = self.rechne(abr)
        verteilung = next(v for q, v in e.verteilungen if q.pk == p.pk)
        self.assertEqual({g: (w['netto'], w['brutto']) for g, w in verteilung.vermieter.items()}, {'leerstand': (D('500.00'), D('595.00'))})
        self.assertEqual((self.mieter_von(e, v1).kosten_brutto, e.summe_vermieteranteil, e.summe_umgelegt), (D('595.00'), D('595.00'), D('595.00')))

    def test_kostenart_nicht_vereinbart_geht_zum_vermieter(self):
        v1 = self.vertrag_abr(self.e1, alle=False, arten=('hauswart',))
        v2 = self.vertrag_abr(self.e2)
        abr = self.abrechnung()
        p_haus = self.position(abr, '100.00', '0.00', 'einheiten', 'hauswart')
        p_vers = self.position(abr, '200.00', '0.00', 'einheiten', 'versicherung')
        e = self.rechne(abr)
        m1, m2 = self.mieter_von(e, v1), self.mieter_von(e, v2)
        self.assertEqual([p.kostenposition_id for p in m1.positionen], [p_haus.pk])
        self.assertEqual(sorted(p.kostenposition_id for p in m2.positionen), sorted([p_haus.pk, p_vers.pk]))
        self.assertEqual((m1.kosten_brutto, m2.kosten_brutto), (D('50.00'), D('150.00')))
        vers = next(v for q, v in e.verteilungen if q.pk == p_vers.pk)
        self.assertEqual({g: w['brutto'] for g, w in vers.vermieter.items()}, {'kostenart_nicht_vereinbart': D('100.00')})
        self.assertEqual(e.summe_vermieteranteil, D('100.00'))

    def test_gewerbe_zusatzart_nur_bei_ausdruecklich_angehakter_kostenart(self):
        """Verwaltung: 'alle nach BetrKV' deckt sie nicht ab; nur das Haekchen am Gewerbe-Vertrag."""
        ohne = self.vertrag_abr(self.e1, art='gewerbe', alle=True)
        mit = self.vertrag_abr(self.e2, art='gewerbe', alle=True, arten=('verwaltung',))
        abr = self.abrechnung()
        p = self.position(abr, '100.00', '0.00', 'einheiten', 'verwaltung')
        e = self.rechne(abr)
        self.assertEqual((self.mieter_von(e, ohne).positionen, self.mieter_von(e, mit).kosten_brutto), ([], D('50.00')))
        self.assertEqual(e.summe_vermieteranteil, D('50.00'))
        self.assertEqual(next(v for q, v in e.verteilungen if q.pk == p.pk).vermieter['kostenart_nicht_vereinbart']['brutto'], D('50.00'))

    def test_wohnraum_bekommt_nie_gewerbe_zusatzarten_auch_wenn_angehakt(self):
        v1 = self.vertrag_abr(self.e1, art='wohnraum', alle=True, arten=('verwaltung',))
        self.vertrag_abr(self.e2, art='gewerbe', arten=('verwaltung',))
        abr = self.abrechnung()
        self.position(abr, '100.00', '0.00', 'einheiten', 'verwaltung')
        e = self.rechne(abr)
        self.assertEqual(self.mieter_von(e, v1).positionen, [])
        self.assertIn('gewerbe_art_bei_wohnraum', self.codes(berechnung.alle_hinweise(abr, e)))      # Hindernis aus den Vertragsstammdaten

    def test_pauschale_und_keine_werden_nicht_abgerechnet_sondern_info(self):
        v1 = self.vertrag_abr(self.e1)
        pauschale = self.vertrag_abr(self.e2, modell='pauschale')
        keine = self.vertrag_abr(self.einheit_mit_werten('3', 10, 10), modell='keine')
        abr = self.abrechnung()
        self.position(abr, '300.00', '0.00', 'einheiten')
        e = self.rechne(abr)
        self.assertEqual([m.mietvertrag.pk for m in e.mieter], [v1.pk])
        self.assertEqual(self.mieter_von(e, v1).kosten_brutto, D('100.00'))
        self.assertEqual((e.summe_umgelegt, e.summe_vermieteranteil), (D('100.00'), D('200.00')))
        info = next(h for h in e.hinweise if h['code'] == 'vertrag_ohne_abrechnung')
        self.assertEqual(info['schwere'], 'info')
        self.assertIn(pauschale.vertragsnummer, info['meldung'])
        self.assertIn(keine.vertragsnummer, info['meldung'])
        self.assertEqual(len(info['mietvertrag_ids']), 2)

    def test_pauschale_ist_mit_oder_ohne_info_kein_hindernis(self):
        self.vertrag_abr(self.e1)
        self.vertrag_abr(self.e2, modell='pauschale')
        abr = self.abrechnung()
        self.position(abr, '300.00', '0.00', 'einheiten')
        self.assertEqual(self.hindernis_codes(self.rechne(abr).hinweise), [])

    def test_positionen_mit_umlegen_aus_werden_ignoriert(self):
        v1 = self.vertrag_abr(self.e1)
        self.vertrag_abr(self.e2)
        abr = self.abrechnung()
        p = self.position(abr, '300.00', '0.00', 'einheiten')
        MietBKKostenposition.objects.filter(pk=p.pk).update(umlegen=False)
        e = self.rechne(abr)
        self.assertEqual((e.verteilungen, self.mieter_von(e, v1).kosten_brutto, e.summe_kosten), ([], D('0.00'), D('0.00')))

    def test_ganz_ohne_vertraege_alles_beim_vermieter(self):
        abr = self.abrechnung()
        self.position(abr, '300.00', '57.00', 'einheiten')
        e = self.rechne(abr)
        self.assertEqual((e.mieter, e.summe_umgelegt, e.summe_vermieteranteil, e.summe_kosten), ([], D('0.00'), D('357.00'), D('357.00')))
        self.assertIn('keine_vertraege_zur_abrechnung', self.codes(e.hinweise))


class SchluesselTest(BerechnungsBasis):

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1, personen=1)
        self.v2 = self.vertrag_abr(self.e2, personen=1)

    def teil(self, e, vertrag):
        return self.mieter_von(e, vertrag).kosten_brutto

    def test_flaeche_60_zu_40(self):
        abr = self.abrechnung()
        self.position(abr, '1000.00', '0.00', 'flaeche')
        e = self.rechne(abr)
        self.assertEqual((self.teil(e, self.v1), self.teil(e, self.v2)), (D('600.00'), D('400.00')))

    def test_mea_500_zu_500(self):
        abr = self.abrechnung()
        self.position(abr, '1001.00', '0.00', 'mea')
        e = self.rechne(abr)
        self.assertEqual({self.teil(e, self.v1), self.teil(e, self.v2)}, {D('500.50')})

    def test_nicht_beteiligte_einheit_vorwegabzug_ueber_teilmenge(self):
        """E2 ist am Schluessel nicht beteiligt: E1 traegt alles, E2 bekommt keine Zeile mit Betrag."""
        VerteilerschluesselWert.objects.filter(schluessel=self.vs_flaeche, einheit=self.e2).update(beteiligt=False)
        abr = self.abrechnung()
        self.position(abr, '1000.00', '0.00', 'flaeche')
        e = self.rechne(abr)
        self.assertEqual((self.teil(e, self.v1), self.teil(e, self.v2)), (D('1000.00'), D('0.00')))
        self.assertEqual(self.hindernis_codes(e.hinweise), [])

    def test_jahresspezifischer_wert_ueberschreibt_den_zeitlosen(self):
        VerteilerschluesselWert.objects.create(schluessel=self.vs_flaeche, einheit=self.e1, wirtschaftsjahr=2027, wert=D('80'), beteiligt=True)
        abr = self.abrechnung()
        self.position(abr, '1200.00', '0.00', 'flaeche')
        e = self.rechne(abr)                                      # 80 : 40
        self.assertEqual((self.teil(e, self.v1), self.teil(e, self.v2)), (D('800.00'), D('400.00')))

    def test_leerstand_zaehlt_beim_personenschluessel_mit_der_leerstandspersonenzahl(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(bk_leerstand_personen=2)
        self.objekt.refresh_from_db()
        e3 = self.einheit_mit_werten('3', 10, 10)                 # leer: 2 Personen (Leerstandszahl) x 365 Tage
        v1 = self.v1                                              # 1 Person x 365
        abr = self.abrechnung()
        p = self.position(abr, '1500.00', '0.00', 'personen')
        e = self.rechne(abr)                                      # Personentage 365 / 365 / 730 -> Summe 1460
        self.assertEqual((self.teil(e, v1), self.teil(e, self.v2)), (D('375.00'), D('375.00')))
        self.assertEqual(next(v for q, v in e.verteilungen if q.pk == p.pk).vermieter['leerstand']['brutto'], D('750.00'))
        self.assertEqual(e3.pk, next(a for a in e.abschnitte if a.leerstand).einheit.pk)

    def test_einheiten_zaehlen_alle_einheiten_auch_leere(self):
        self.einheit_mit_werten('3', 10, 10)
        abr = self.abrechnung()
        self.position(abr, '900.00', '0.00', 'einheiten')
        e = self.rechne(abr)
        self.assertEqual((self.teil(e, self.v1), self.teil(e, self.v2), e.summe_vermieteranteil), (D('300.00'), D('300.00'), D('300.00')))

    def test_verbrauch_mit_schluesselwerten_verteilt_wie_ein_wertschluessel(self):
        from apps.buchhaltung.tests.bk_basis import lege_vs
        from apps.objekte.models import EinheitVerbrauch
        lege_vs(self.objekt, '140', 'Waerme', 'verbrauch')
        for einheit, wert in ((self.e1, 30), (self.e2, 70)):
            EinheitVerbrauch.objects.create(wirtschaftsjahr=self.wj, einheit=einheit, vs_code='140', wert=D(wert))
        abr = self.abrechnung()
        self.position(abr, '1000.00', '0.00', 'verbrauch', 'wasserversorgung')
        e = self.rechne(abr)
        self.assertEqual((self.teil(e, self.v1), self.teil(e, self.v2)), (D('300.00'), D('700.00')))
        self.assertEqual(self.hindernis_codes(e.hinweise), [])

    def test_verbrauch_einheit_ohne_zaehler_traegt_nichts(self):
        from apps.buchhaltung.tests.bk_basis import lege_vs
        from apps.objekte.models import EinheitVerbrauch
        lege_vs(self.objekt, '140', 'Waerme', 'verbrauch')
        EinheitVerbrauch.objects.create(wirtschaftsjahr=self.wj, einheit=self.e1, vs_code='140', wert=D('10'))
        abr = self.abrechnung()
        self.position(abr, '1000.00', '0.00', 'verbrauch', 'wasserversorgung')
        e = self.rechne(abr)
        self.assertEqual((self.teil(e, self.v1), self.teil(e, self.v2)), (D('1000.00'), D('0.00')))

    def test_direkt_ohne_schluessel_am_objekt_ist_hindernis(self):
        abr = self.abrechnung()
        self.position(abr, '100.00', '0.00', 'direkt')
        e = self.rechne(abr)
        self.assertEqual(self.hindernis_codes(e.hinweise), ['schluessel_fehlt'])
        self.assertFalse(e.vollstaendig)

    def test_schluessel_mit_luecke_ist_hindernis_und_blockiert_berechnen(self):
        self.einheit_mit_werten('3', 10, 10)
        VerteilerschluesselWert.objects.filter(schluessel=self.vs_flaeche, einheit__einheit_nr='3').delete()
        abr = self.abrechnung()
        self.position(abr, '1000.00', '0.00', 'flaeche')
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            berechnung.berechne(abr, self.user)
        self.assertIn('schluessel_werte', [h['code'] for h in ctx.exception.hindernisse])
        abr.refresh_from_db()
        self.assertEqual((abr.status, MietBKMieterabrechnung.objects.count()), ('entwurf', 0))

    def test_personentage_summe_null_ist_hindernis(self):
        from apps.personen.models import MietvertragPersonen
        MietvertragPersonen.objects.update(anzahl=0)
        Objekt.objects.filter(pk=self.objekt.pk).update(bk_leerstand_personen=0)
        abr = self.abrechnung()
        self.position(abr, '100.00', '0.00', 'personen')
        e = self.rechne(abr)
        self.assertIn('schluessel_werte', self.hindernis_codes(e.hinweise))


class BerechnenTest(BerechnungsBasis):

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1)
        self.v2 = self.vertrag_abr(self.e2, art='gewerbe', option=True)
        self.abr = self.abrechnung()
        self.p = self.position(self.abr, '1000.00', '190.00', 'flaeche')

    def test_keine_kostenpositionen_ist_hindernis(self):
        MietBKKostenposition.objects.all().delete()
        e = self.rechne(self.abr)
        self.assertEqual(self.hindernis_codes(e.hinweise), ['keine_kostenpositionen'])

    def test_berechne_setzt_status_summen_audit_und_hinweise(self):
        self.berechne(self.abr)
        a = self.abr
        self.assertEqual((a.status, a.berechnet_von, a.summe_kosten, a.summe_umgelegt, a.summe_vermieteranteil),
                         ('berechnet', self.user, D('1190.00'), D('1190.00'), D('0.00')))
        self.assertIsNotNone(a.berechnet_am)
        self.assertEqual(len(a.vorschau_hash), 64)
        self.assertTrue(isinstance(a.hinweise, list) and a.hinweise)
        self.assertEqual(MietBKNutzungsabschnitt.objects.filter(abrechnung=a).count(), 2)

    def test_warnungen_stehen_im_hinweis_snapshot(self):
        v3 = self.vertrag_abr(self.einheit_mit_werten('3', 10, 10), art='gewerbe', option=True, satz='0.00')
        self.berechne(self.abr)
        codes = [h['code'] for h in self.abr.hinweise]
        self.assertIn('ust_vertrag_ohne_satz', codes)
        eintrag = next(h for h in self.abr.hinweise if h['code'] == 'ust_vertrag_ohne_satz')
        self.assertEqual(eintrag['mietvertrag_id'], str(v3.pk))                  # JSON-faehig (UUID als Text)
        self.assertNotIn('hindernis', [h['schwere'] for h in self.abr.hinweise])

    def test_erneutes_berechnen_ersetzt_alles_ohne_doppel(self):
        self.berechne(self.abr)
        erste_ids = set(MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).values_list('pk', flat=True))
        self.berechne(self.abr)
        zweite_ids = set(MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).values_list('pk', flat=True))
        self.assertEqual((len(erste_ids), len(zweite_ids), erste_ids & zweite_ids), (2, 2, set()))
        self.assertEqual(MietBKMieterposition.objects.filter(mieterabrechnung__abrechnung=self.abr).count(), 2)
        self.assertEqual(MietBKNutzungsabschnitt.objects.filter(abrechnung=self.abr).count(), 2)

    def test_neuberechnung_uebernimmt_geaenderte_vorauszahlungen(self):
        self.berechne(self.abr)
        self.assertEqual(self.gespeichert(self.abr, self.v1).vz_soll_netto, D('0.00'))
        self.v1.nebenkosten_vorauszahlung = D('10.00')
        # Vertragsfelder sind in einer berechneten Abrechnung nur bei Umlagemodell/Art/Kostenarten gesperrt
        self.v1.save(update_fields=['nebenkosten_vorauszahlung'])
        self.vorauszahlungen_stellen(self.v1, 1, 3)
        self.berechne(self.abr)
        self.assertEqual(self.gespeichert(self.abr, self.v1).vz_soll_netto, D('30.00'))

    def test_berechne_aus_entwurf_mit_hindernis_aendert_nichts(self):
        MietBKKostenposition.objects.all().delete()
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            berechnung.berechne(self.abr, self.user)
        self.assertEqual([h['code'] for h in ctx.exception.hindernisse if h['code'] == 'keine_kostenpositionen'], ['keine_kostenpositionen'])
        self.assertIn('Hindernis', str(ctx.exception.messages[0]))
        self.assertEqual(MietBKMieterabrechnung.objects.count(), 0)

    def test_hindernis_in_berechneter_abrechnung_laesst_den_stand_unveraendert(self):
        self.berechne(self.abr)
        hash_vorher = self.abr.vorschau_hash
        MietBKKostenposition.objects.filter(pk=self.p.pk).update(schluessel='direkt')           # am Guard vorbei: kein 'direkt'-Schluessel am Objekt
        with self.assertRaises(berechnung.BKAbrechnungHindernisse):
            berechnung.berechne(self.abr, self.user)
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.vorschau_hash, MietBKMieterabrechnung.objects.filter(abrechnung=self.abr).count()),
                         ('berechnet', hash_vorher, 2))

    def test_snapshots_der_mieterabrechnung(self):
        self.berechne(self.abr)
        g1, g2 = self.gespeichert(self.abr, self.v1), self.gespeichert(self.abr, self.v2)
        self.assertEqual((g1.umsatzsteuer_option, g1.ust_satz, g1.mietverhaeltnis_art, g1.buchungsmethode), (False, D('0.00'), 'wohnraum', 'soll'))
        self.assertEqual((g2.umsatzsteuer_option, g2.ust_satz, g2.mietverhaeltnis_art, g2.buchungsmethode), (True, D('19.00'), 'gewerbe', 'soll'))
        self.assertEqual((g1.personenkonto.mietvertrag_id, g1.vorher_verbucht_brutto, g1.buchung_brutto), (self.v1.pk, D('0.00'), g1.ergebnis_brutto))

    def test_ist_methode_wird_als_snapshot_uebernommen(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(versteuerung='ist')
        self.berechne(self.abr)
        self.assertEqual(self.gespeichert(self.abr, self.v2).buchungsmethode, 'ist')
