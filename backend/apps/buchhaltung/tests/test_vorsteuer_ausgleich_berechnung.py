"""
Stufe 5c-4a: Jahresausgleich der Vorsteuer-Aufteilung — REINE BERECHNUNG (``berechne_ausgleich``), Rechenproben.

Zahlenbasis (Spec § 1.4): Jahr 2027, vorlaeufige Quote 40 %, endgueltige Quote 45 %; 1000 netto + 190 USt (19 %).
Vorsteuer gebucht 76,00, Soll 85,50, Differenz +9,50. Es wird nichts verbucht; geprueft wird, was ein Ausgleich buchen WUERDE.
"""
from decimal import ROUND_HALF_UP
from unittest import mock

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import Buchung
from apps.buchhaltung.services import vorsteuer_ausgleich_service as svc
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.vorsteuer_ausgleich_hilfen import (
    FRIST_2028, HEUTE_2029, SKONTO_2PCT, Z_2028, AusgleichBasis, splits_19_7,
)
from apps.rechnungen.services import vorsteuer_service
from apps.rechnungen.services.rechnung_storno_service import storniere_rechnung_freigabe

S19, S7 = D('19.00'), D('7.00')


class BeispieleTest(AusgleichBasis):
    """Beispiele A, A2, A3, S, G aus der Spezifikation."""

    def test_A_einfache_rechnung_plus_950(self):
        r = self.anteilig()
        self.endgueltig('45.00')
        b = self.berechne()
        self.assertEqual(len(b.positionen), 1)
        p = b.positionen[0]
        self.assertEqual((p.bewegung, p.position_index, p.split_id, p.quote_jahr, p.kontonummer, p.rechnungsnummer),
                         ('freigabe', 0, None, 2027, '50100', 'RE-001'))
        self.assertEqual((p.basis_ust, p.ust_satz, p.quote_snapshot, p.quote_endgueltig),
                         (D('190.00'), S19, D('40.00'), D('45.00')))
        self.assertEqual((p.vst_gebucht, p.vst_soll, p.differenz), (D('76.00'), D('85.50'), D('9.50')))
        self.assertEqual((p.rechnung_id, p.konto_id, p.quell_konto_id), (r.pk, self.k50100.pk, self.k50100.pk))
        self.assertEqual(self.buendel(b), {('50100', S19): D('9.50')})
        self.assertEqual((b.summe_vst_gebucht, b.summe_vst_soll, b.summe_differenz), (D('76.00'), D('85.50'), D('9.50')))
        self.assertEqual((b.anzahl_rechnungen, b.endquote, b.endquote_simuliert), (1, D('45.00'), False))
        self.assertEqual(b.hauptbuch_abweichungen, ())
        # Rechenprobe: Hauptbuch 1576 + Ausgleich = Soll = 45 % x 190
        self.assertEqual(self.hauptbuch_1576() + b.summe_differenz, D('85.50'))
        self.assertEqual(D('0.45') * D('190.00'), D('85.50'))

    def test_A2_mit_skonto_freigabe_950_skonto_minus_019_gesamt_931(self):
        r = self.anteilig(skonto=SKONTO_2PCT)
        self.bezahlen(r)
        self.endgueltig('45.00')
        b = self.berechne()
        frei, skonto = self.pos(b, 'freigabe')[0], self.pos(b, 'skonto')[0]
        self.assertEqual((frei.vst_gebucht, frei.vst_soll, frei.differenz), (D('76.00'), D('85.50'), D('9.50')))
        # Skonto: Soll -ROUND_UP(3,80 x 45 %) = -1,71, Ist -ROUND_UP(3,80 x 40 %) = -1,52
        self.assertEqual((skonto.basis_ust, skonto.vst_gebucht, skonto.vst_soll, skonto.differenz),
                         (D('3.80'), D('-1.52'), D('-1.71'), D('-0.19')))
        self.assertEqual((skonto.quote_jahr, skonto.quote_snapshot, skonto.quote_endgueltig), (2027, D('40.00'), D('45.00')))
        self.assertEqual(b.summe_differenz, D('9.31'))
        self.assertEqual(self.buendel(b), {('50100', S19): D('9.31')})
        # Rechenprobe: 1576 gesamt = 83,79 = 45 % x (190,00 - 3,80) = 45 % x 186,20
        self.assertEqual(self.hauptbuch_1576(), D('74.48'))
        self.assertEqual(self.hauptbuch_1576() + b.summe_differenz, D('83.79'))
        self.assertEqual(D('0.45') * D('186.20'), D('83.79'))
        self.assertEqual(b.hauptbuch_abweichungen, ())

    def test_A3_skonto_im_folgejahr_ist_nachlaeufer_im_ausgleich_2028(self):
        self.wj2028()
        r = self.anteilig(skonto=SKONTO_2PCT, skonto_frist=FRIST_2028)
        self.bezahlen(r, Z_2028)
        self.endgueltig('45.00')
        # Ausgleich 2027: nur die Freigabe (+9,50); das Skonto liegt im Jahr 2028
        b27 = self.berechne(2027)
        self.assertEqual([(p.bewegung, p.differenz) for p in b27.positionen], [('freigabe', D('9.50'))])
        self.assertEqual(b27.hauptbuch_abweichungen, ())
        # Ausgleich 2028: ohne Ausgleich 2027 kein Nachlaeufer-Ergebnis (H7), mit ihm -0,19
        self.heute(HEUTE_2029)
        ohne = self.berechne(2028)
        self.assertEqual((ohne.positionen, ohne.nachlaeufer_ohne_ausgleich), ((), ((2027, ('RE-001',)),)))
        ausgleich27 = self.lege_ausgleich(2027, '45.00')
        b28 = self.berechne(2028)
        self.assertEqual(len(b28.positionen), 1)
        p = b28.positionen[0]
        self.assertEqual((p.bewegung, p.quote_jahr, p.quote_snapshot, p.quote_endgueltig), ('skonto', 2027, D('40.00'), D('45.00')))
        self.assertEqual((p.vst_gebucht, p.vst_soll, p.differenz), (D('-1.52'), D('-1.71'), D('-0.19')))
        self.assertEqual(b28.vorjahr_ausgleiche, ((2027, ausgleich27.pk, D('45.00')),))
        self.assertEqual((b28.nachlaeufer_ohne_ausgleich, b28.hauptbuch_abweichungen), ((), ()))
        # Rechenprobe ueber beide Jahre: 76,00 - 1,52 + 9,50 - 0,19 = 83,79
        self.assertEqual(D('76.00') - D('1.52') + D('9.50') + D('-0.19'), D('83.79'))

    def test_S_splits_19_und_7(self):
        self.anteilig(splits=splits_19_7(self), kz='nicht')
        self.endgueltig('45.00')
        b = self.berechne()
        self.assertEqual([(p.position_index, p.kontonummer, p.ust_satz, p.vst_gebucht, p.vst_soll, p.differenz) for p in b.positionen], [
            (0, '50100', S19, D('76.00'), D('85.50'), D('9.50')),
            (1, '50200', S7, D('8.40'), D('9.45'), D('1.05')),         # DOWN(21 x 45 %) = DOWN(9,45) = 9,45 minus 8,40
        ])
        self.assertTrue(all(p.split_id is not None for p in b.positionen))
        self.assertEqual(self.buendel(b), {('50100', S19): D('9.50'), ('50200', S7): D('1.05')})
        self.assertEqual(self.hauptbuch_1576() + b.summe_differenz, D('94.95'))

    def test_G_gutschrift_minus_095(self):
        self.anteilig(netto='100.00', ust='19.00', gutschrift=True)
        self.endgueltig('45.00')
        p = self.berechne().positionen[0]
        # Gutschrift ROUND_DOWN (wie die Rechnung, 5c-6a): Soll -DOWN(8,55) = -8,55, Ist -DOWN(7,60) = -7,60
        self.assertEqual((p.basis_ust, p.vst_gebucht, p.vst_soll, p.differenz), (D('19.00'), D('-7.60'), D('-8.55'), D('-0.95')))

    def test_buendel_summieren_je_konto_und_satz(self):
        """(50100, 19 %): 9,50 + 8,36 = 17,86; (50200, 7 %): +1,05."""
        self.anteilig()
        self.anteilig(netto='880.00', ust='167.20')                   # V(40) 66,88  V(45) 75,24  -> +8,36
        self.anteilig(splits=[(self.k50200, '321.00', '7.00', '21.00')], kz='nicht')
        self.endgueltig('45.00')
        b = self.berechne()
        self.assertEqual(self.buendel(b), {('50100', S19): D('17.86'), ('50200', S7): D('1.05')})
        self.assertEqual([(x.kontonummer, x.ust_satz, x.richtung, x.betrag, x.anzahl_positionen) for x in b.buendel], [
            ('50100', S19, 'soll_1576', D('17.86'), 2), ('50200', S7, 'soll_1576', D('1.05'), 1),
        ])
        self.assertEqual(b.anzahl_rechnungen, 3)

    def test_buendel_saldierung_nullbuendel_und_vorzeichen(self):
        """Rechnung +9,50 und Gutschrift gleicher Groesse -9,50 saldieren zu einem Nullbuendel (keine Buchung)."""
        self.anteilig()
        self.anteilig(gutschrift=True)
        self.anteilig(splits=[(self.k50200, '321.00', '7.00', '21.00')], kz='nicht')
        self.endgueltig('45.00')
        b = self.berechne()
        self.assertEqual(len(b.positionen), 3)
        self.assertEqual(self.buendel(b), {('50100', S19): D('0.00'), ('50200', S7): D('1.05')})
        nullbuendel = [x for x in b.buendel if x.kontonummer == '50100'][0]
        self.assertEqual((nullbuendel.richtung, nullbuendel.betrag), (None, D('0.00')))
        self.assertEqual(b.summe_differenz, D('1.05'))
        # Quote nach unten (40 -> 35 ... hier: Endquote 30 %): Haben 1576 / Soll Aufwand
        b30 = self.berechne(endquote='30.00')
        self.assertEqual([x.richtung for x in b30.buendel], [None, 'haben_1576'])


class QuotenTest(AusgleichBasis):

    def test_quote_nach_unten_45_auf_40(self):
        self.schluessel_feststellen('45.00')                             # vorlaeufig 45 (ersetzt 40)
        self.anteilig()
        self.endgueltig('40.00')
        b = self.berechne()
        p = b.positionen[0]
        self.assertEqual((p.vst_gebucht, p.vst_soll, p.differenz), (D('85.50'), D('76.00'), D('-9.50')))
        self.assertEqual([x.richtung for x in b.buendel], ['haben_1576'])

    def test_endquote_0_nimmt_die_ganze_vorsteuer_zurueck(self):
        self.anteilig()
        self.endgueltig('0.00')
        b = self.berechne()
        self.assertEqual((b.positionen[0].vst_soll, b.summe_differenz), (D('0.00'), D('-76.00')))

    def test_endquote_100_alles_abziehbar(self):
        self.anteilig()
        self.endgueltig('100.00')
        b = self.berechne()
        self.assertEqual((b.positionen[0].vst_soll, b.summe_differenz), (D('190.00'), D('114.00')))

    def test_vorlaeufig_0_dann_endquote_45(self):
        """Vorlaeufig 0 % (kein 1576-Bein bei der Freigabe): Soll 85,50, gebucht 0 -> +85,50."""
        self.schluessel_feststellen('0.00')
        self.anteilig()
        self.endgueltig('45.00')
        b = self.berechne()
        p = b.positionen[0]
        self.assertEqual((p.vst_gebucht, p.vst_soll, p.differenz, p.quote_snapshot), (D('0.00'), D('85.50'), D('85.50'), D('0.00')))
        self.assertEqual(b.hauptbuch_abweichungen, ())
        self.assertEqual(self.hauptbuch_1576(), D('0.00'))

    def test_simulierte_endquote_ersetzt_den_schluessel_nur_in_dieser_rechnung(self):
        self.anteilig()
        b = self.berechne(endquote='100')                                 # ohne endgueltigen Schluessel moeglich
        self.assertEqual((b.endquote, b.endquote_simuliert, b.schluessel_id, b.summe_differenz),
                         (D('100.00'), True, None, D('114.00')))
        schluessel = self.endgueltig('45.00')
        b = self.berechne(endquote='0')                                   # Simulation geht vor dem Schluessel
        self.assertEqual((b.endquote, b.schluessel_id, b.summe_differenz), (D('0.00'), schluessel.pk, D('-76.00')))
        self.assertEqual(self.berechne().endquote, D('45.00'))

    def test_ungueltige_simulierte_endquote(self):
        for wert in ('101', '-1', 'abc', '45.001', True, float('nan')):
            with self.subTest(wert=wert), self.assertRaises(ValidationError):
                self.berechne(endquote=wert)

    def test_ohne_endgueltigen_schluessel_keine_positionen_aber_hauptbuch_abgleich(self):
        self.anteilig()
        b = self.berechne()
        self.assertEqual((b.positionen, b.endquote, b.anzahl_bewegungen, b.schluessel_id), ((), None, 1, None))
        self.assertEqual(b.hauptbuch_abweichungen, ())

    def test_mehrere_vorlaeufige_snapshots_je_rechnung_eigene_quote(self):
        self.anteilig()                                                   # 40 %
        self.schluessel_feststellen('30.00')                              # ersetzt den vorlaeufigen Schluessel
        self.anteilig()                                                   # 30 %
        self.endgueltig('45.00')
        b = self.berechne()
        self.assertEqual(sorted((p.quote_snapshot, p.vst_gebucht, p.vst_soll, p.differenz) for p in b.positionen), [
            (D('30.00'), D('57.00'), D('85.50'), D('28.50')), (D('40.00'), D('76.00'), D('85.50'), D('9.50')),
        ])
        self.assertEqual(b.summe_differenz, D('38.00'))


class GleicheQuoteTest(AusgleichBasis):
    """Endquote = Quote-Snapshot => alle Differenzen exakt 0 (Soll und Ist laufen durch dieselbe Funktion)."""

    def test_alle_beispiele_mit_gleicher_quote_exakt_null(self):
        self.wj2028()
        r1 = self.anteilig(skonto=SKONTO_2PCT)
        self.bezahlen(r1)
        self.anteilig(splits=splits_19_7(self), kz='nicht')
        self.anteilig(netto='100.00', ust='19.00', gutschrift=True)
        self.anteilig(netto='100.10', ust='19.02', gutschrift=True)       # Gutschrift mit Rundungsrest
        self.anteilig(splits=[(self.k50100, '50.00', '19.00', '7.98'), (self.k50200, '50.00', '7.00', '3.27')], kz='nicht')
        self.endgueltig('40.00')
        b = self.berechne()
        self.assertTrue(len(b.positionen) >= 8)
        self.assertEqual([p.differenz for p in b.positionen if p.differenz != 0], [])
        self.assertEqual((b.summe_differenz, [x.differenz for x in b.buendel if x.differenz != 0]), (D('0.00'), []))

    def test_phantom_cent_ust_19001_skonto_ust_381_bei_40_prozent(self):
        """Je Bewegung 76,00 - 1,53 = 74,47, aber Rundung(40 % x (190,01 - 3,81)) = 74,48: der Ausgleich darf keinen Cent erfinden."""
        r = self.anteilig(netto='1000.00', ust='190.01', skonto=('2.00', '23.86'))
        self.bezahlen(r)
        self.endgueltig('40.00')
        b = self.berechne()
        frei, skonto = self.pos(b, 'freigabe')[0], self.pos(b, 'skonto')[0]
        self.assertEqual((frei.basis_ust, frei.vst_gebucht, frei.vst_soll), (D('190.01'), D('76.00'), D('76.00')))
        self.assertEqual((skonto.basis_ust, skonto.vst_gebucht, skonto.vst_soll), (D('3.81'), D('-1.53'), D('-1.53')))
        self.assertEqual((frei.differenz, skonto.differenz, b.summe_differenz), (D('0.00'), D('0.00'), D('0.00')))
        self.assertEqual(self.hauptbuch_1576(), D('74.47'))
        naiv = (D('0.40') * (D('190.01') - D('3.81'))).quantize(D('0.01'), rounding=ROUND_HALF_UP)
        self.assertEqual(naiv, D('74.48'))                                 # die naive Summenformel haette +0,01 erzeugt
        self.assertEqual(b.hauptbuch_abweichungen, ())

    def test_phantom_cent_mit_hoeherer_endquote_bleibt_je_bewegung_gerechnet(self):
        r = self.anteilig(netto='1000.00', ust='190.01', skonto=('2.00', '23.86'))
        self.bezahlen(r)
        self.endgueltig('45.00')
        b = self.berechne()
        # Freigabe: DOWN(190,01 x 45 %) = DOWN(85,5045) = 85,50; Skonto: UP(3,81 x 45 %) = UP(1,7145) = 1,72
        self.assertEqual([(p.bewegung, p.vst_soll, p.differenz) for p in b.positionen],
                         [('freigabe', D('85.50'), D('9.50')), ('skonto', D('-1.72'), D('-0.19'))])


class GutschriftRundungTest(AusgleichBasis):
    """Stufe 5c-6a: die Gutschrift rundet symmetrisch wie die Rechnung (ROUND_DOWN auf den Absolutbetrag). Die Rundung steckt in
    der Buchungsfunktion; wird sie umgeschaltet, folgen Soll und Ist gemeinsam (alter Modus ROUND_UP nur per Patch)."""

    ORIGINAL = staticmethod(vorsteuer_service.berechne_abziehbare_vorsteuer)

    def _patch_gutschrift_aufrunden(self):
        """Simuliert den frueheren Modus: ROUND_UP fuer die Gutschrift (Aufrufer mit ``aufrunden=True``) in der Buchungsfunktion."""
        original = self.ORIGINAL

        def alt(ust, quote, aufrunden=False, **kw):
            return original(ust, quote, aufrunden=True)

        patcher = mock.patch.object(vorsteuer_service, 'berechne_abziehbare_vorsteuer', alt)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _gutschrift(self):
        # USt 19,10: 40 % = 7,64 (exakt), 45 % = 8,595 -> DOWN 8,59 / UP 8,60
        self.anteilig(netto='100.00', ust='19.10', gutschrift=True)
        self.endgueltig('45.00')
        return self.berechne().positionen[0]

    def test_standard_abrunden_wie_rechnung(self):
        p = self._gutschrift()
        self.assertEqual((p.vst_gebucht, p.vst_soll, p.differenz), (D('-7.64'), D('-8.59'), D('-0.95')))

    def test_gleiche_quote_ist_null_auch_mit_rundungsrest(self):
        self.anteilig(netto='100.00', ust='19.02', gutschrift=True)       # 40 %: 7,608 -> 7,60 (DOWN, wie die Rechnung)
        self.endgueltig('40.00')
        p = self.berechne().positionen[0]
        self.assertEqual((p.vst_gebucht, p.vst_soll, p.differenz), (D('-7.60'), D('-7.60'), D('0.00')))

    def test_nullbilanz_original_und_gutschrift_gleicher_hoehe(self):
        """Rechnung und Gutschrift gleicher Hoehe gleichen sich im Ausgleich exakt aus (vorher blieb 0,01 Rundungsrest)."""
        r_re = self.anteilig(netto='100.00', ust='19.10')
        r_gs = self.anteilig(netto='100.00', ust='19.10', gutschrift=True)
        self.endgueltig('45.00')
        b = self.berechne()
        # Reihenfolge der Positionen folgt str(pk) der Rechnungen (UUID, zufaellig): nach Rechnung zuordnen, nicht per Index
        self.assertEqual(len(b.positionen), 2)
        (re,), (gs,) = self.pos(b, rechnung=r_re), self.pos(b, rechnung=r_gs)
        self.assertEqual((re.differenz, gs.differenz), (D('0.95'), D('-0.95')))
        self.assertEqual(b.summe_differenz, D('0.00'))
        self.assertEqual(self.buendel(b), {('50100', S19): D('0.00')})
        self.assertEqual(self.hauptbuch_1576(), D('0.00'))                # 1576-Beine von Rechnung und Gutschrift saldieren exakt 0
        self.assertEqual(b.hauptbuch_abweichungen, ())

    def test_nullbilanz_bei_vielen_rundungsresten(self):
        """Je Betrag Rechnung + Gutschrift gleicher Hoehe: Ist, Soll und Differenz saldieren je Paar exakt auf 0."""
        usts = ('19.02', '0.19', '63.33', '190.01', '0.01')
        for ust in usts:
            self.anteilig(netto='333.33', ust=ust)
            self.anteilig(netto='333.33', ust=ust, gutschrift=True)
        self.endgueltig('45.00')
        b = self.berechne()
        self.assertEqual(len(b.positionen), 2 * len(usts))
        self.assertEqual((b.summe_vst_gebucht, b.summe_vst_soll, b.summe_differenz), (D('0.00'), D('0.00'), D('0.00')))
        self.assertEqual(self.hauptbuch_1576(), D('0.00'))
        self.assertEqual(b.hauptbuch_abweichungen, ())

    def test_alter_modus_aufrunden_gebucht_und_soll_folgen_gemeinsam(self):
        self._patch_gutschrift_aufrunden()
        p = self._gutschrift()                                            # gebucht UND berechnet unter derselben Funktion
        self.assertEqual((p.vst_gebucht, p.vst_soll, p.differenz), (D('-7.64'), D('-8.60'), D('-0.96')))

    def test_umgeschaltet_nach_der_buchung_soll_folgt_der_funktion_nicht_dem_snapshot(self):
        """Gutschrift mit DOWN gebucht (7,60), danach auf UP umgeschaltet: Soll rechnet mit der neuen Funktion (7,61); die
        Rundungsaenderung zeigt sich als Differenz -0,01 (Ist bleibt der Snapshot)."""
        self.anteilig(netto='100.00', ust='19.02', gutschrift=True)
        self.endgueltig('40.00')
        self.assertEqual(self.berechne().positionen[0].differenz, D('0.00'))
        self._patch_gutschrift_aufrunden()
        p = self.berechne().positionen[0]
        self.assertEqual((p.vst_gebucht, p.vst_soll, p.differenz), (D('-7.60'), D('-7.61'), D('-0.01')))


class AusschlussTest(AusgleichBasis):

    def test_stornierte_rechnung_ist_ausgeschlossen(self):
        r1 = self.anteilig()
        r2 = self.anteilig()
        storniere_rechnung_freigabe(r1, 'Falsch erfasst', self.user)
        self.endgueltig('45.00')
        b = self.berechne()
        self.assertEqual([p.rechnung_id for p in b.positionen], [r2.pk])
        self.assertEqual((b.summe_vst_gebucht, b.summe_differenz, b.anzahl_rechnungen), (D('76.00'), D('9.50'), 1))
        self.assertEqual(b.hauptbuch_abweichungen, ())                    # storniert: Erwartung 0, Original + Gegenbuchung = 0

    def test_nur_stornierte_rechnungen_keine_bewegung(self):
        r = self.anteilig()
        storniere_rechnung_freigabe(r, 'Falsch erfasst', self.user)
        self.endgueltig('45.00')
        b = self.berechne()
        self.assertEqual((b.positionen, b.anzahl_bewegungen, b.hauptbuch_abweichungen), ((), 0, ()))

    def test_entwurf_und_andere_kennzeichen_zaehlen_nicht(self):
        self.rechnung(kz='nicht')                                         # Entwurf, nicht freigegeben
        self.freigeben(kz='nicht')                                        # ohne Vorsteuerabzug: kein 1576-Bein
        self.endgueltig('45.00')
        b = self.berechne()
        self.assertEqual((b.positionen, b.anzahl_bewegungen, b.hauptbuch_abweichungen), ((), 0, ()))

    def test_bewegung_zaehlt_nur_im_jahr_ihres_datums(self):
        self.anteilig()                                                   # Freigabe 2027
        self.endgueltig('45.00')
        self.assertEqual([self.berechne(j).anzahl_bewegungen for j in (2026, 2027, 2028)], [0, 1, 0])

    def test_objekt_ohne_vorsteuerlogik_validation_error(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        for objekt in (lege_objekt('990402', typ='WEG', pflichtig=False), lege_objekt('990403', pflichtig=False)):
            with self.subTest(objekt=objekt.objekt_typ), self.assertRaises(ValidationError):
                svc.berechne_ausgleich(objekt, 2027)
            with self.assertRaises(ValidationError):
                svc.vorschau(objekt, 2027)

    def test_ungueltiges_jahr(self):
        for jahr in (1999, 2101, '2027', None, True):
            with self.subTest(jahr=jahr), self.assertRaises(ValidationError):
                svc.berechne_ausgleich(self.objekt, jahr)

    def test_flag_aus_aendert_die_berechnung_nicht(self):
        from django.test import override_settings
        self.anteilig(skonto=SKONTO_2PCT)
        self.endgueltig('45.00')
        mit = self.berechne().als_dict()
        with override_settings(VORSTEUER_ANTEILIG_AKTIV=False):
            self.assertEqual(self.berechne().als_dict(), mit)

    def test_berechnung_ist_json_faehig_und_schreibt_nichts(self):
        import json
        self.anteilig(skonto=SKONTO_2PCT)
        self.endgueltig('45.00')
        vorher = (Buchung.objects.count(),)
        v = self.ausgleich_vorschau()
        json.dumps(v.als_dict())
        self.assertEqual((Buchung.objects.count(),), vorher)
