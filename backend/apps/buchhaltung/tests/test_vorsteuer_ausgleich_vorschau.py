"""
Stufe 5c-4a: Vorschau des Jahresausgleichs — Hindernisse H2-H12 einzeln und in Reihenfolge, Hinweise, Hash, Nullausgleich.

Basis wie ``test_vorsteuer_ausgleich_berechnung`` (``heute`` = 15.01.2028, Jahr 2027, vorlaeufig 40 %, endgueltig 45 %). Die Vorschau
schreibt nichts; verbucht wird in dieser Stufe nicht.
"""
import json
from datetime import date
from unittest import mock

from django.utils import timezone

from apps.buchhaltung.models import (
    Buchung, KreditorOP, VorsteuerAusgleich, VorsteuerAusgleichPosition, VorsteuerSchluessel,
)
from apps.buchhaltung.services import vorsteuer_ausgleich_service as svc
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.vorsteuer_ausgleich_hilfen import (
    FRIST_2028, HEUTE_2029, SKONTO_2PCT, Z_2028, AusgleichBasis, splits_19_7,
)
from apps.konten.models import Konto
from apps.objekte.models import Einheit, Verteilerschluessel, VerteilerschluesselWert, Wirtschaftsjahr
from apps.rechnungen.models import Rechnung, RechnungSplitPosition
from apps.rechnungen.services.rechnung_storno_service import storniere_rechnung_freigabe

Q4 = (date(2027, 10, 1), date(2027, 12, 31))
H10_TEXT = (
    'Zeitraum 01.10.2027–31.12.2027 ist per Voranmeldung verbucht. Weg: Voranmeldung stornieren → Ausgleich verbuchen → '
    'Voranmeldung mit berichtigung=True neu verbuchen (Kz 10, falls übermittelt).'
)


class VorschauBasis(AusgleichBasis):

    def hindernisse(self, jahr=2027):
        return list(self.ausgleich_vorschau(jahr).hindernisse)

    def hinweise(self, jahr=2027):
        return list(self.ausgleich_vorschau(jahr).hinweise)

    def gibt(self, fragment, texte):
        treffer = [t for t in texte if fragment in t]
        self.assertTrue(treffer, f'„{fragment}“ nicht in {texte}')
        return treffer[0]

    def gibt_nicht(self, fragment, texte):
        self.assertEqual([t for t in texte if fragment in t], [], texte)

    def normalfall(self, quote='45.00', **kw):
        r = self.anteilig(**kw)
        self.endgueltig(quote)
        return r


class VerbuchbarTest(VorschauBasis):

    def test_normalfall_ist_verbuchbar(self):
        self.normalfall()
        v = self.ausgleich_vorschau()
        self.assertEqual((v.verbuchbar, v.hindernisse), (True, ()))
        self.assertEqual(len(v.vorschau_hash), 64)
        self.assertEqual(v.berechnung.summe_differenz, D('9.50'))

    def test_nullausgleich_ist_verbuchbar(self):
        """Rechnungen vorhanden, alle Differenzen 0: schliesst das Jahr (keine Buchung, aber verbuchbar)."""
        self.normalfall(quote='40.00', skonto=SKONTO_2PCT)
        v = self.ausgleich_vorschau()
        self.assertTrue(v.verbuchbar, v.hindernisse)
        self.assertEqual((v.berechnung.summe_differenz, [b.richtung for b in v.berechnung.buendel], len(v.berechnung.positionen)),
                         (D('0.00'), [None], 1))

    def test_nullausgleich_braucht_keine_konten_im_wirtschaftsjahr(self):
        """Quote 0 -> 0: kein 1576-Bein, Buendel 0: ein fehlendes 1576 sperrt nicht (H6 gilt nur fuer Buendel != 0)."""
        self.schluessel_feststellen('0.00')
        self.anteilig()
        self.endgueltig('0.00')
        Konto.objects.filter(pk=self.k1576.pk).delete()
        v = self.ausgleich_vorschau()
        self.assertTrue(v.verbuchbar, v.hindernisse)

    def test_als_dict_ist_json_faehig(self):
        self.normalfall(skonto=SKONTO_2PCT)
        d = self.ausgleich_vorschau().als_dict()
        json.dumps(d)
        self.assertEqual((d['algo_version'], d['verbuchbar'], d['jahr'], d['summe_differenz']), ('5c-4/1', True, 2027, '9.50'))
        self.assertEqual(d['buendel'][0]['richtung'], 'soll_1576')


class HindernisseEinzelnTest(VorschauBasis):

    def test_H2_jahr_nicht_abgelaufen(self):
        self.normalfall()
        for heute in (date(2027, 12, 15), date(2027, 12, 31)):
            with self.subTest(heute=heute):
                self.heute(heute)
                h = self.hindernisse()
                self.assertEqual(h[0], 'Das Jahr 2027 ist noch nicht abgelaufen — der Jahresausgleich ist erst ab dem 01.01.2028 möglich.')
        self.heute(date(2028, 1, 1))
        self.assertEqual(self.hindernisse(), [])

    def test_H3_bereits_verbucht_und_storniert_nicht(self):
        self.normalfall()
        a = self.lege_ausgleich(2027, '45.00')
        self.assertEqual(self.gibt('bereits ein Jahresausgleich verbucht', self.hindernisse()),
                         'Für 2027 ist bereits ein Jahresausgleich verbucht — zuerst diesen stornieren.')
        VorsteuerAusgleich.objects.filter(pk=a.pk).update(status='storniert', storniert_am=a.erstellt_am, storno_grund='Test')
        self.assertEqual(self.hindernisse(), [])

    def test_H4_kein_endgueltiger_schluessel(self):
        self.anteilig()
        h = self.hindernisse()
        self.assertIn('Für 2027 ist kein endgültiger Vorsteuerschlüssel festgestellt', h[0])
        self.assertEqual(len(h), 1)

    def test_H5_wirtschaftsjahr_abgeschlossen_und_fehlend(self):
        self.normalfall()
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')
        self.assertEqual(self.hindernisse(), ['Das Wirtschaftsjahr 2027 ist abgeschlossen — in dieses Jahr kann nicht gebucht werden.'])
        h = self.hindernisse(2026)                                         # kein Wirtschaftsjahr 2026, keine Rechnungen
        self.assertEqual(h[1], 'Für das Objekt existiert kein Wirtschaftsjahr 2026.')

    def test_H6_konto_1576_fehlt_nur_bei_buendel_ungleich_null(self):
        self.schluessel_feststellen('0.00')
        self.anteilig()                                                    # vorlaeufig 0 %: kein 1576-Bein
        self.endgueltig('45.00')
        Konto.objects.filter(pk=self.k1576.pk).delete()
        h = self.hindernisse()
        self.assertEqual(h, ['Im Wirtschaftsjahr 2027 fehlen die Konten 1576 — Berichtigungsbuchung nicht möglich. '
                             'Bitte den Kontenrahmen ergänzen.'])

    def test_H6_nennt_alle_fehlenden_konten_aufwand_und_1576(self):
        """Nachlaeufer-Skonto im Jahr 2028 auf zwei Aufwandskonten; 2028 hat weder 50100/50200 noch (nach Loeschen) ..."""
        self.wj2028(mit_aufwand=False)
        r = self.anteilig(splits=splits_19_7(self), kz='nicht', skonto=SKONTO_2PCT, skonto_frist=FRIST_2028)
        self.bezahlen(r, Z_2028)
        self.heute(HEUTE_2029)
        self.lege_ausgleich(2027, '45.00')
        self.endgueltig('45.00', 2028)
        h = self.hindernisse(2028)
        self.assertEqual(h, ['Im Wirtschaftsjahr 2028 fehlen die Konten 50100, 50200 — Berichtigungsbuchung nicht möglich. '
                             'Bitte den Kontenrahmen ergänzen.'])
        b = self.berechne(2028)
        # fehlt das Konto im Ausgleichsjahr, steht fuer die Speicherung das Konto der Rechnungsposition (konto_id bleibt None)
        self.assertEqual({(p.kontonummer, p.konto_id is None, p.quell_konto_id) for p in b.positionen},
                         {('50100', True, self.k50100.pk), ('50200', True, self.k50200.pk)})

    def test_H7_nachlaeufer_ohne_ausgleich_des_quote_jahres(self):
        self.wj2028()
        r = self.anteilig(skonto=SKONTO_2PCT, skonto_frist=FRIST_2028)
        self.bezahlen(r, Z_2028)
        self.heute(HEUTE_2029)
        self.endgueltig('45.00', 2028)
        h = self.hindernisse(2028)
        self.assertEqual(h, ['Das Skonto von RE-001 gehört zur Quote 2027, für 2027 ist aber kein Jahresausgleich verbucht — '
                             'zuerst den Jahresausgleich 2027 verbuchen.'])
        self.endgueltig('45.00', 2027)
        self.lege_ausgleich(2027, '45.00')
        self.assertEqual(self.hindernisse(2028), [])
        # ein stornierter Ausgleich 2027 genuegt nicht
        VorsteuerAusgleich.objects.filter(jahr=2027).update(status='storniert', storniert_am=timezone.now(), storno_grund='Test')
        self.gibt('für 2027 ist aber kein Jahresausgleich verbucht', self.hindernisse(2028))

    def test_H8_manipuliertes_1576_bein(self):
        self.normalfall()
        Buchung.objects.filter(steuer_kz='vorsteuer').update(betrag=D('70.00'))
        h = self.hindernisse()
        text = self.gibt('stimmen für 2027 nicht überein', h)
        self.assertIn('Rechnung RE-001, Satz 19.00 %: Hauptbuch 70.00, Nebenbuch 76.00', text)
        self.assertEqual(len(h), 1)

    def test_H8_stornierte_rechnung_erwartung_null(self):
        r = self.anteilig()
        self.endgueltig('45.00')
        storniere_rechnung_freigabe(r, 'Falsch', self.user)
        self.assertEqual([h for h in self.hindernisse() if 'Hauptbuch' in h], [])
        gegen = Buchung.objects.get(steuer_kz='vorsteuer', storno_von__isnull=False)
        Buchung.objects.filter(pk=gegen.pk).update(betrag=D('75.00'))
        self.gibt('Hauptbuch 1.00, Nebenbuch 0.00', self.hindernisse())       # Original +76, Gegenbuchung -75

    def test_H8_skonto_und_gutschrift_werden_mitgeprueft(self):
        r = self.anteilig(skonto=SKONTO_2PCT)
        self.bezahlen(r)
        self.anteilig(netto='100.00', ust='19.00', gutschrift=True)
        self.endgueltig('45.00')
        self.assertEqual(self.hindernisse(), [])
        skonto_bein = Buchung.objects.get(steuer_kz='vorsteuer', buchungstext__contains='Skonto')
        Buchung.objects.filter(pk=skonto_bein.pk).update(betrag=D('1.00'))
        self.gibt('Hauptbuch 75.00, Nebenbuch 74.48', self.hindernisse())

    def test_H8_und_H9_entwurf_auf_dem_1576_bein(self):
        self.normalfall()
        Buchung.objects.filter(steuer_kz='vorsteuer').update(status='entwurf')
        h = self.hindernisse()
        self.gibt('Hauptbuch 0.00, Nebenbuch 76.00', h)                    # Entwuerfe zaehlen im Hauptbuch nicht
        self.assertEqual(self.gibt('Buchungsentwurf', h),
                         'Im Jahr 2027 gibt es 1 Buchungsentwurf/-entwürfe auf Konto 1576 bzw. mit Steuerschlüssel „vorsteuer“ — '
                         'bitte zuerst festschreiben oder löschen.')

    def test_H9_manueller_entwurf_auf_1576(self):
        self.normalfall()
        Buchung.objects.create(
            objekt=self.objekt, soll_konto=self.k1576, haben_konto=self.k50100, betrag=D('1.00'),
            buchungsdatum=date(2027, 5, 5), wirtschaftsjahr=self.wj, status='entwurf', erstellt_von=self.user,
        )
        h = self.hindernisse()
        self.assertEqual(len(h), 1)
        self.gibt('1 Buchungsentwurf', h)
        # ein Entwurf in einem anderen Jahr sperrt nicht
        Buchung.objects.filter(status='entwurf').update(buchungsdatum=date(2026, 5, 5))
        self.assertEqual(self.hindernisse(), [])

    def test_H10_voranmeldung_deckt_den_31_12_ab_und_ablauf_storno(self):
        self.normalfall()
        va = self.verbuche(*Q4)
        self.assertEqual(self.hindernisse(), [H10_TEXT])
        self.storniere(va)
        self.assertEqual(self.hindernisse(), [])

    def test_H10_auch_bei_monatsvoranmeldung_dezember(self):
        self.normalfall()
        self.verbuche(date(2027, 12, 1), date(2027, 12, 31))
        self.assertEqual(self.hindernisse(), [H10_TEXT.replace('01.10.2027', '01.12.2027')])
        # eine Voranmeldung fuer einen anderen Zeitraum sperrt nicht
        self.assertEqual(self.hindernisse(2026)[-1:], ['Für 2026 gibt es keine Rechnungen mit „Vorsteuer anteilig“ '
                                                       '(Freigabe oder Skonto-Zahlung im Jahr) — ein Ausgleich ist nicht nötig.'])

    def test_H11_schluesseljahr_passt_nicht_zur_freigabe(self):
        r = self.normalfall()
        s26 = self.schluessel_feststellen('40.00', jahr=2026)
        Rechnung.objects.filter(pk=r.pk).update(vorsteuer_schluessel=s26)
        h = self.hindernisse()
        text = self.gibt('inkonsistenten Daten (1)', h)
        self.assertIn('Rechnung RE-001: Schlüsseljahr 2026 passt nicht zum Jahr der Freigabe-Buchung (2027)', text)
        self.assertEqual(self.berechne().positionen, ())                    # nicht halb gerechnet
        self.assertNotIn('Hauptbuch', ' '.join(h))                          # eine nicht rechenbare Rechnung bleibt im Abgleich aussen vor

    def test_H11_snapshot_der_splits_weicht_vom_vorsteuerbetrag_ab(self):
        r = self.anteilig(splits=splits_19_7(self), kz='nicht')
        self.endgueltig('45.00')
        s = RechnungSplitPosition.objects.filter(rechnung=r).order_by('position').first()
        RechnungSplitPosition.objects.filter(pk=s.pk).update(vorsteuer_abziehbar=s.vorsteuer_abziehbar - D('0.01'))
        text = self.gibt('inkonsistenten Daten', self.hindernisse())
        self.assertIn('Die festgehaltene Vorsteuer der Positionen (84.39) passt nicht zum Vorsteuerbetrag der Rechnung (84.40)', text)

    def test_nicht_gesplittete_rechnung_mit_manipuliertem_vorsteuerbetrag_faellt_im_hauptbuchabgleich_auf(self):
        """Ohne Splits ist ``vorsteuer_betrag`` selbst der Snapshot — die Abweichung zeigt dann das Hauptbuch (H8)."""
        r = self.normalfall()
        Rechnung.objects.filter(pk=r.pk).update(vorsteuer_betrag=D('70.00'))
        self.gibt('Hauptbuch 76.00, Nebenbuch 70.00', self.hindernisse())

    def test_H11_split_snapshot_fehlt(self):
        r = self.anteilig(splits=splits_19_7(self), kz='nicht')
        self.endgueltig('45.00')
        RechnungSplitPosition.objects.filter(rechnung=r).update(vorsteuer_abziehbar=None)
        text = self.gibt('inkonsistenten Daten', self.hindernisse())
        self.assertIn('Der Vorsteuer-Anteil der Rechnung ist nicht festgehalten', text)

    def test_H11_skonto_genutzt_ohne_zahlungsbuchung(self):
        r = self.normalfall()
        Rechnung.objects.filter(pk=r.pk).update(skonto_genutzt=True)
        text = self.gibt('inkonsistenten Daten', self.hindernisse())
        self.assertIn('Skonto ist als genutzt markiert, aber es gibt keine Zahlungsbuchung', text)

    def test_H11_nur_die_betroffene_rechnung_faellt_heraus(self):
        r1 = self.anteilig(splits=splits_19_7(self), kz='nicht')
        self.anteilig()
        self.endgueltig('45.00')
        RechnungSplitPosition.objects.filter(rechnung=r1).update(vorsteuer_abziehbar=D('0.00'))
        b = self.berechne()
        self.assertEqual((len(b.positionen), len(b.inkonsistent), b.anzahl_rechnungen, b.anzahl_bewegungen), (1, 1, 1, 2))
        self.assertEqual(b.hauptbuch_abweichungen, ())                       # die defekte Rechnung bleibt aus dem Abgleich

    def test_H12_keine_anteilig_rechnung(self):
        self.endgueltig('45.00')
        h = self.hindernisse()
        self.assertEqual(h, ['Für 2027 gibt es keine Rechnungen mit „Vorsteuer anteilig“ (Freigabe oder Skonto-Zahlung im Jahr) '
                             '— ein Ausgleich ist nicht nötig.'])

    def test_H12_nur_stornierte_rechnung(self):
        r = self.normalfall()
        storniere_rechnung_freigabe(r, 'Falsch', self.user)
        self.gibt('keine Rechnungen mit „Vorsteuer anteilig“', self.hindernisse())

    def test_reihenfolge_h2_h3_h5_h8_h9(self):
        self.normalfall()
        self.lege_ausgleich(2027, '45.00')
        Buchung.objects.filter(steuer_kz='vorsteuer').update(betrag=D('70.00'))
        Buchung.objects.create(
            objekt=self.objekt, soll_konto=self.k1576, haben_konto=self.k50100, betrag=D('1.00'),
            buchungsdatum=date(2027, 5, 5), wirtschaftsjahr=self.wj, status='entwurf', erstellt_von=self.user,
        )
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')
        self.heute(date(2027, 12, 15))
        h = self.hindernisse()
        reihenfolge = ['noch nicht abgelaufen', 'bereits ein Jahresausgleich', 'ist abgeschlossen', 'stimmen für 2027 nicht überein',
                       'Buchungsentwurf']
        self.assertEqual([next(i for i, t in enumerate(h) if f in t) for f in reihenfolge], list(range(5)))

    def test_flag_aus_sperrt_den_ausgleich_nicht(self):
        from django.test import override_settings
        self.normalfall()
        with override_settings(VORSTEUER_ANTEILIG_AKTIV=False):
            self.assertEqual(self.hindernisse(), [])


class HinweiseTest(VorschauBasis):

    def _entwurf_anteilig(self, datum=date(2027, 12, 20)):
        r = self.rechnung(kz='nicht', datum=datum)
        Rechnung.objects.filter(pk=r.pk).update(
            vorsteuer_kz='anteilig', vorsteuer_quote=D('40.00'), vorsteuer_schluessel=self.schluessel, vorsteuer_betrag=D('76.00'))
        return r

    def flaechen(self, *werte):
        vs = Verteilerschluessel.objects.create(objekt=self.objekt, schluessel='001', bezeichnung='Wohnfläche', vs_typ='flaeche', aktiv=True)
        for e, w in zip(Einheit.objects.filter(objekt=self.objekt).order_by('einheit_nr'), werte):
            VerteilerschluesselWert.objects.create(schluessel=vs, einheit=e, wirtschaftsjahr=0, beteiligt=True, wert=D(w))

    def test_entwurf_mit_rechnungsdatum_im_jahr(self):
        self.normalfall()
        self._entwurf_anteilig()
        self.assertEqual(self.hindernisse(), [])                          # sperrt nicht
        self.assertEqual(self.gibt('noch nicht freigegebene', self.hinweise()),
                         '1 noch nicht freigegebene Rechnung(en) mit „Vorsteuer anteilig“ und Rechnungsdatum in 2027: nach dem Ausgleich '
                         'ist ihre Freigabe nur noch mit Buchungsdatum ab dem 01.01.2028 möglich.')

    def test_entwurf_anderes_jahr_oder_abgelehnt_zaehlt_nicht(self):
        self.normalfall()
        self._entwurf_anteilig(datum=date(2026, 12, 20))
        r = self._entwurf_anteilig()
        Rechnung.objects.filter(pk=r.pk).update(status='abgelehnt')
        self.gibt_nicht('noch nicht freigegebene', self.hinweise())

    def test_endquote_0_und_100(self):
        self.anteilig()
        self.endgueltig('0.00')
        self.gibt('Endquote 0 %', self.hinweise())
        self.endgueltig('100.00')
        self.gibt('Endquote 100 %', self.hinweise())
        self.endgueltig('50.00')
        self.gibt_nicht('Endquote 0 %', self.hinweise())
        self.gibt_nicht('Endquote 100 %', self.hinweise())

    def test_abweichung_zur_auto_quote_ueber_5_prozentpunkte(self):
        self.flaechen('100', '100')                                       # Auto-Ist-Quote 2027 = 50 %
        self.anteilig()
        self.endgueltig('60.00')
        text = self.gibt('Flächenquote', self.hinweise())
        self.assertIn('Endquote 60.00 %', text)
        self.assertIn('50.00 %', text)
        self.endgueltig('55.00')                                          # genau 5 Prozentpunkte: kein Hinweis
        self.gibt_nicht('Flächenquote', self.hinweise())

    def test_keine_auto_quote_kein_hinweis(self):
        self.anteilig()
        self.endgueltig('60.00')                                          # kein Flaechenschluessel -> nicht berechenbar
        self.gibt_nicht('Flächenquote', self.hinweise())

    def test_vorlaeufige_quote_im_jahr_gewechselt(self):
        self.anteilig()
        self.gibt_nicht('gewechselt', self.hinweise())
        self.schluessel_feststellen('30.00')
        self.anteilig()
        self.endgueltig('45.00')
        text = self.gibt('gewechselt', self.hinweise())
        self.assertIn('30.00 %, 40.00 %', text)

    def test_hinweise_sperren_nie(self):
        self.anteilig()
        self.endgueltig('0.00')
        self._entwurf_anteilig()
        v = self.ausgleich_vorschau()
        self.assertTrue(v.verbuchbar)
        self.assertEqual(len(v.hinweise), 2)


class HashTest(VorschauBasis):

    def hash(self, jahr=2027):
        return self.ausgleich_vorschau(jahr).vorschau_hash

    def test_stabil_bei_gleichen_eingaben(self):
        self.normalfall(skonto=SKONTO_2PCT)
        self.assertEqual(self.hash(), self.hash())
        self.assertRegex(self.hash(), r'^[0-9a-f]{64}$')

    def test_neue_zahlung_aendert_den_hash(self):
        r = self.normalfall()
        h = self.hash()
        self.bezahlen(r)
        self.assertNotEqual(self.hash(), h)

    def test_skonto_zahlung_aendert_den_hash(self):
        r = self.normalfall(skonto=SKONTO_2PCT)
        h = self.hash()
        self.bezahlen(r)
        self.assertNotEqual(self.hash(), h)

    def test_neue_rechnung_aendert_den_hash(self):
        self.normalfall()
        h = self.hash()
        self.anteilig()
        self.assertNotEqual(self.hash(), h)

    def test_schluessel_ersetzt_aendert_den_hash_auch_bei_gleicher_quote(self):
        self.normalfall()
        h = self.hash()
        self.endgueltig('45.00')                                           # neue Version, gleiche Quote
        self.assertNotEqual(self.hash(), h)

    def test_quote_geaendert_aendert_den_hash(self):
        self.normalfall()
        h = self.hash()
        self.endgueltig('46.00')
        self.assertNotEqual(self.hash(), h)

    def test_split_aendert_den_hash(self):
        r = self.normalfall(splits=splits_19_7(self), kz='nicht')
        h = self.hash()
        s = RechnungSplitPosition.objects.filter(rechnung=r).order_by('position').first()
        RechnungSplitPosition.objects.filter(pk=s.pk).update(vorsteuer_abziehbar=s.vorsteuer_abziehbar - D('0.01'))
        self.assertNotEqual(self.hash(), h)

    def test_buchungsstatus_aendert_den_hash(self):
        self.normalfall()
        h = self.hash()
        Buchung.objects.filter(steuer_kz='vorsteuer').update(status='storniert')
        self.assertNotEqual(self.hash(), h)

    def test_algo_version_geht_in_den_hash_ein(self):
        self.normalfall()
        h = self.hash()
        with mock.patch.object(svc, 'ALGO_VERSION', '5c-4/2'):
            self.assertNotEqual(self.hash(), h)

    def test_hash_ist_je_jahr_und_objekt_verschieden(self):
        self.normalfall()
        self.assertNotEqual(self.hash(2027), self.hash(2026))

    def test_vorjahres_ausgleich_geht_in_den_hash_ein(self):
        self.wj2028()
        r = self.anteilig(skonto=SKONTO_2PCT, skonto_frist=FRIST_2028)
        self.bezahlen(r, Z_2028)
        self.heute(HEUTE_2029)
        self.endgueltig('45.00', 2028)
        a = self.lege_ausgleich(2027, '45.00')
        h = self.hash(2028)
        VorsteuerAusgleich.objects.filter(pk=a.pk).update(status='storniert', storniert_am=a.erstellt_am, storno_grund='Test')
        self.lege_ausgleich(2027, '50.00', schluessel_endgueltig=a.schluessel_endgueltig)
        self.assertNotEqual(self.hash(2028), h)


class SchreibtNichtTest(VorschauBasis):

    @staticmethod
    def zaehler():
        return tuple(m.objects.count() for m in (
            Buchung, VorsteuerAusgleich, VorsteuerAusgleichPosition, VorsteuerSchluessel, Konto, KreditorOP, Rechnung,
            Wirtschaftsjahr,
        ))

    def test_vorschau_und_berechnung_legen_nichts_an(self):
        r = self.normalfall(skonto=SKONTO_2PCT)
        self.bezahlen(r)
        self.anteilig(splits=splits_19_7(self), kz='nicht')
        vorher = self.zaehler()
        inhalt = list(Buchung.objects.order_by('id').values_list('id', 'status', 'betrag'))
        for jahr in (2026, 2027, 2028):
            self.ausgleich_vorschau(jahr)
            self.berechne(jahr)
        self.berechne(2027, endquote='10.00')
        self.assertEqual(self.zaehler(), vorher)
        self.assertEqual(list(Buchung.objects.order_by('id').values_list('id', 'status', 'betrag')), inhalt)

    def test_vorschau_bei_hindernissen_legt_auch_keine_fehlenden_konten_an(self):
        self.schluessel_feststellen('0.00')
        self.anteilig()
        self.endgueltig('45.00')
        Konto.objects.filter(pk=self.k1576.pk).delete()
        vorher = self.zaehler()
        self.assertTrue(self.hindernisse())
        self.assertEqual(self.zaehler(), vorher)
        self.assertFalse(Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1576').exists())
