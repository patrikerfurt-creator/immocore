"""
Stufe 5c-4b: Jahresausgleich der Vorsteuer-Aufteilung — VERBUCHEN (``verbuche_ausgleich``), Buchungsbild, Hindernisse, Atomaritaet, Invarianten.

Zahlenbasis (Spec § 1.4): Jahr 2027, vorlaeufige Quote 40 %, endgueltige Quote 45 %; 1000 netto + 190 USt (19 %): Vorsteuer gebucht 76,00,
Soll 85,50, Differenz +9,50 (Soll 1576 / Haben 50100). ``heute`` = 15.01.2028.
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import Buchung, VorsteuerAusgleich, VorsteuerAusgleichPosition
from apps.buchhaltung.services import vorsteuer_ausgleich_service as svc
from apps.buchhaltung.services.ust_voranmeldung_sperre_service import UStZeitraumGesperrt
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import verbuche_voranmeldung, vorschau as va_vorschau
from apps.buchhaltung.services.vorsteuer_schluessel_service import aktiver_schluessel
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.vorsteuer_ausgleich_buchen_hilfen import BuchenBasis
from apps.buchhaltung.tests.vorsteuer_ausgleich_hilfen import FRIST_2028, HEUTE_2029, SKONTO_2PCT, Z_2028, splits_19_7
from apps.konten.models import Konto
from apps.objekte.models import Wirtschaftsjahr
from apps.rechnungen.models import Rechnung, RechnungSplitPosition
from apps.rechnungen.services.rechnung_zahlung_service import bank_abgang_buchen

S19, S7 = D('19.00'), D('7.00')
Q4 = (date(2027, 10, 1), date(2027, 12, 31))


# ===========================================================================================================
# Buchungsbild
# ===========================================================================================================
class BuchungsbildTest(BuchenBasis):

    def test_A_ausgleich_und_buchung_komplett(self):
        r = self.anteilig()
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        self.assertEqual((a.status, a.jahr, a.quote_endgueltig, a.summe_vst_gebucht, a.summe_vst_soll, a.summe_differenz,
                          a.anzahl_rechnungen), ('verbucht', 2027, D('45.00'), D('76.00'), D('85.50'), D('9.50'), 1))
        self.assertEqual(a.belegnr, f'VSTA-2027-{self.objekt.objektnummer}')
        self.assertEqual(a.schluessel_endgueltig_id, aktiver_schluessel(self.objekt, 2027, 'endgueltig').pk)
        self.assertEqual((a.erstellt_von, a.ersetzt, a.storniert_am, a.storno_grund), (self.user, None, None, ''))
        self.assertEqual(len(a.vorschau_hash), 64)

        beine = self.beine(a)
        self.assertEqual(self.bild(beine), [('1576', '50100', D('9.50'))])
        b = beine[0]
        self.assertEqual((b.buchungsart.nr, b.buchungsart.kuerzel), ('047', 'VST-BER'))
        self.assertEqual((b.buchungsdatum, b.belegdatum, b.status), (date(2027, 12, 31), date(2027, 12, 31), 'festgeschrieben'))
        self.assertEqual((b.steuer_kz, b.ust_satz, b.vorsteuer_ausgleich_id, b.eingangsrechnung_id), ('vorsteuer', S19, a.pk, None))
        self.assertEqual((b.wirtschaftsjahr_id, b.wirtschaftsjahr_nr, b.objekt_id, b.erstellt_von), (self.wj.pk, 2027, self.objekt.pk, self.user))
        self.assertEqual(b.belegnr, f'VSTA-2027-{self.objekt.objektnummer}-01')
        self.assertEqual(b.beleg_referenz, str(a.pk))
        self.assertEqual(b.buchungstext, 'Vorsteuerberichtigung § 15 Abs. 4 UStG 2027: endgültige Quote 45.00 % — 50100 / 19 %')
        self.assertIsNone(b.storno_von_id)
        # Rechenprobe: 1576 gesamt = 45 % x 190 = 85,50 (Hauptbuch-Saldo Soll)
        self.assertEqual(self.soll_saldo('1576'), D('85.50'))
        self.assertEqual(self.soll_saldo('1576'), D('0.45') * D('190.00'))
        self.assertEqual(r.vorsteuer_betrag, D('76.00'))                  # die Rechnung selbst bleibt unberuehrt (Snapshot)

    def test_ergebnis_snapshot_und_positionen(self):
        self.anteilig(skonto=SKONTO_2PCT)
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        self.assertEqual((a.ergebnis['algo_version'], a.ergebnis['verbuchbar'], a.ergebnis['summe_differenz'], a.ergebnis['jahr']),
                         ('5c-4/1', True, '9.50', 2027))
        self.assertEqual(a.ergebnis['vorschau_hash'], a.vorschau_hash)
        self.assertEqual([(p.bewegung, p.differenz) for p in a.positionen.order_by('bewegung')], [('freigabe', D('9.50'))])

    def test_positionen_vollstaendig_auch_differenz_null(self):
        """Eine Position ohne Differenz (USt 0,01 -> 0,00 bei 40 % und 45 %) wird gespeichert und liegt im Buendel, bucht aber nichts."""
        self.anteilig()
        r2 = self.anteilig(netto='0.05', ust='0.01')
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        pos = list(a.positionen.order_by('differenz'))
        self.assertEqual([(p.differenz, p.basis_ust) for p in pos], [(D('0.00'), D('0.01')), (D('9.50'), D('190.00'))])
        self.assertIn(r2.pk, {p.rechnung_id for p in pos})
        self.assertEqual(self.bild(self.beine(a)), [('1576', '50100', D('9.50'))])
        for p in pos:                                                    # jede Position vollstaendig
            self.assertEqual((p.quote_jahr, p.quote_snapshot, p.quote_endgueltig, p.ust_satz, p.aufwandskonto_id),
                             (2027, D('40.00'), D('45.00'), S19, self.k50100.pk))
            self.assertEqual(p.differenz, p.vst_soll - p.vst_gebucht)
        self.assertEqual(a.anzahl_rechnungen, 2)

    def test_buendel_je_konto_und_satz_genau_eine_buchung(self):
        """(50100, 19 %): 9,50 + 8,36 = 17,86 aus zwei Rechnungen; (50200, 7 %): +1,05 — je Buendel EINE Buchung."""
        self.anteilig()
        self.anteilig(netto='880.00', ust='167.20')
        self.anteilig(splits=[(self.k50200, '321.00', '7.00', '21.00')], kz='nicht')
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        beine = self.beine(a)
        self.assertEqual(sorted(self.bild(beine)), [('1576', '50100', D('17.86')), ('1576', '50200', D('1.05'))])
        self.assertEqual(sorted((b.ust_satz for b in beine)), [S7, S19])
        self.assertEqual({b.belegnr for b in beine}, {f'VSTA-2027-{self.objekt.objektnummer}-01'})
        self.assertEqual({t for t in (b.buchungstext.rsplit('— ', 1)[1] for b in beine)}, {'50100 / 19 %', '50200 / 7 %'})
        self.assertEqual(a.positionen.count(), 3)
        self.assertEqual(a.summe_differenz, D('18.91'))

    def test_quote_nach_unten_soll_aufwand_haben_1576(self):
        self.anteilig()
        self.endgueltig('30.00')                                         # V(30) = 57,00 gegen gebuchte 76,00 -> -19,00
        a = self.ausgleich_verbuchen()
        self.assertEqual(self.bild(self.beine(a)), [('50100', '1576', D('19.00'))])
        self.assertEqual((a.summe_differenz, self.soll_saldo('1576')), (D('-19.00'), D('57.00')))

    def test_endquote_0_und_100(self):
        self.anteilig()
        self.endgueltig('100.00')
        a = self.ausgleich_verbuchen()
        self.assertEqual(self.bild(self.beine(a)), [('1576', '50100', D('114.00'))])
        self.assertEqual(self.soll_saldo('1576'), D('190.00'))

    def test_endquote_0_nimmt_den_ganzen_abzug_zurueck(self):
        self.anteilig()
        self.endgueltig('0.00')
        a = self.ausgleich_verbuchen()
        self.assertEqual(self.bild(self.beine(a)), [('50100', '1576', D('76.00'))])
        self.assertEqual(self.soll_saldo('1576'), D('0.00'))

    def test_nullausgleich_legt_ausgleich_und_positionen_ohne_buchungen_an(self):
        r = self.anteilig(skonto=SKONTO_2PCT)
        self.bezahlen(r)
        self.endgueltig('40.00')
        vorher = Buchung.objects.count()
        a = self.ausgleich_verbuchen()
        self.assertEqual((a.summe_differenz, a.status, Buchung.objects.count()), (D('0.00'), 'verbucht', vorher))
        self.assertEqual([(p.bewegung, p.differenz) for p in a.positionen.order_by('bewegung')],
                         [('freigabe', D('0.00')), ('skonto', D('0.00'))])
        self.assertEqual(Buchung.objects.filter(vorsteuer_ausgleich=a).count(), 0)
        self.assertEqual(svc.aktiver_ausgleich(self.objekt, 2027).pk, a.pk)            # schliesst das Jahr

    def test_nullausgleich_braucht_weder_konten_noch_buchungsart(self):
        from apps.buchhaltung.models import Buchungsart

        self.schluessel_feststellen('0.00')
        self.anteilig()
        self.endgueltig('0.00')
        Buchungsart.objects.filter(nr='047').delete()
        a = self.ausgleich_verbuchen()
        self.assertEqual((a.summe_differenz, Buchung.objects.filter(vorsteuer_ausgleich=a).count()), (D('0.00'), 0))

    def test_buchungsart_047_fehlt_harter_fehler_ohne_anlage(self):
        from apps.buchhaltung.models import Buchungsart

        self.anteilig()
        self.endgueltig('45.00')
        Buchungsart.objects.filter(nr='047').delete()
        vorher = self.zaehler()
        with self.assertRaisesMessage(ValidationError, 'Buchungsart 047 fehlt'):
            self.ausgleich_verbuchen()
        self.assertEqual(self.zaehler(), vorher)

    def test_nachlaeufer_ausgleich_2028_bucht_im_wirtschaftsjahr_2028(self):
        """A3: Skonto im Folgejahr -> Ausgleich 2028 mit -0,19: Soll 50100 / Haben 1576 zum 31.12.2028 im WJ 2028."""
        wj28 = self.wj2028()
        r = self.anteilig(skonto=SKONTO_2PCT, skonto_frist=FRIST_2028)
        self.endgueltig('45.00')
        a27 = self.ausgleich_verbuchen(2027)
        self.bezahlen(r, Z_2028)
        self.heute(HEUTE_2029)
        self.endgueltig('45.00', 2028)
        a28 = self.ausgleich_verbuchen(2028)
        b = self.beine(a28)
        self.assertEqual(self.bild(b), [('50100', '1576', D('0.19'))])
        self.assertEqual((b[0].buchungsdatum, b[0].wirtschaftsjahr_id, b[0].wirtschaftsjahr_nr, b[0].ust_satz),
                         (date(2028, 12, 31), wj28.pk, 2028, S19))
        self.assertEqual(b[0].soll_konto.wirtschaftsjahr_id, wj28.pk)
        self.assertEqual(b[0].belegnr, f'VSTA-2028-{self.objekt.objektnummer}-01')
        self.assertEqual((a28.quote_endgueltig, [p.quote_jahr for p in a28.positionen.all()]), (D('45.00'), [2027]))
        self.assertEqual(self.bild(self.beine(a27)), [('1576', '50100', D('9.50'))])


# ===========================================================================================================
# Hindernisse, Hash, Konflikte
# ===========================================================================================================
class HindernisseVerbuchenTest(BuchenBasis):

    def blockiert(self, fragment, konflikt=False):
        """Verbuchen mit dem (gueltigen) Hash der aktuellen Vorschau wirft; nichts wird angelegt."""
        vorher = self.zaehler()
        hash_ = svc.vorschau(self.objekt, 2027).vorschau_hash
        with self.assertRaises(ValidationError) as ctx:
            svc.verbuche_ausgleich(self.objekt, 2027, hash_, self.user)
        self.assertEqual(isinstance(ctx.exception, svc.VorsteuerAusgleichKonflikt), konflikt, ctx.exception.messages)
        self.assertIn(fragment, ' '.join(ctx.exception.messages))
        self.assertEqual(self.zaehler(), vorher, 'es darf nichts angelegt werden')

    def normalfall(self, quote='45.00', **kw):
        r = self.anteilig(**kw)
        self.endgueltig(quote)
        return r

    def test_H2_jahr_nicht_abgelaufen(self):
        self.normalfall()
        self.heute(date(2027, 12, 31))
        self.blockiert('noch nicht abgelaufen')

    def test_H3_zweites_verbuchen_ist_konflikt(self):
        self.normalfall()
        a = self.ausgleich_verbuchen()
        self.blockiert('bereits ein Jahresausgleich verbucht', konflikt=True)
        self.assertEqual(VorsteuerAusgleich.objects.count(), 1)
        self.assertEqual(self.bild(self.beine(a)), [('1576', '50100', D('9.50'))])

    def test_H3_nur_ein_aktiver_ausgleich_je_objekt_und_jahr_auch_bei_stale_vorschau(self):
        self.normalfall()
        hash_ = svc.vorschau(self.objekt, 2027).vorschau_hash
        svc.verbuche_ausgleich(self.objekt, 2027, hash_, self.user)
        with self.assertRaises(svc.VorsteuerAusgleichKonflikt):
            svc.verbuche_ausgleich(self.objekt, 2027, hash_, self.user)           # derselbe Hash: Konflikt (aktiver Ausgleich), kein IntegrityError
        self.assertEqual(VorsteuerAusgleich.objects.filter(status='verbucht').count(), 1)

    def test_H4_kein_endgueltiger_schluessel(self):
        self.anteilig()
        self.blockiert('kein endgültiger Vorsteuerschlüssel')

    def test_H5_wirtschaftsjahr_abgeschlossen(self):
        self.normalfall()
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')
        self.blockiert('Wirtschaftsjahr 2027 ist abgeschlossen')

    def test_H6_konto_1576_fehlt(self):
        self.schluessel_feststellen('0.00')
        self.anteilig()                                                  # vorlaeufig 0 %: kein 1576-Bein, Konto loeschbar
        self.endgueltig('45.00')
        Konto.objects.filter(pk=self.k1576.pk).delete()
        self.blockiert('fehlen die Konten 1576')

    def test_H7_nachlaeufer_ohne_ausgleich_des_quote_jahres(self):
        self.wj2028()
        r = self.anteilig(skonto=SKONTO_2PCT, skonto_frist=FRIST_2028)
        self.bezahlen(r, Z_2028)
        self.heute(HEUTE_2029)
        self.endgueltig('45.00', 2028)
        vorher = self.zaehler()
        hash_ = svc.vorschau(self.objekt, 2028).vorschau_hash
        with self.assertRaises(ValidationError) as ctx:
            svc.verbuche_ausgleich(self.objekt, 2028, hash_, self.user)
        self.assertIn('für 2027 ist aber kein Jahresausgleich verbucht', ' '.join(ctx.exception.messages))
        self.assertEqual(self.zaehler(), vorher)

    def test_H8_manipuliertes_1576_bein(self):
        self.normalfall()
        Buchung.objects.filter(steuer_kz='vorsteuer').update(betrag=D('70.00'))
        self.blockiert('stimmen für 2027 nicht überein')

    def test_H9_buchungsentwurf_auf_1576(self):
        self.normalfall()
        Buchung.objects.create(
            objekt=self.objekt, soll_konto=self.k1576, haben_konto=self.k50100, betrag=D('1.00'),
            buchungsdatum=date(2027, 5, 5), wirtschaftsjahr=self.wj, status='entwurf', erstellt_von=self.user,
        )
        self.blockiert('Buchungsentwurf')

    def test_H10_voranmeldung_deckt_den_31_12_ab(self):
        self.normalfall()
        verbuche_voranmeldung(self.objekt, *Q4, va_vorschau(self.objekt, *Q4).vorschau_hash, self.user)
        self.blockiert('Zeitraum 01.10.2027–31.12.2027 ist per Voranmeldung verbucht')

    def test_H11_rechnung_inkonsistent(self):
        r = self.normalfall()
        s26 = self.schluessel_feststellen('40.00', jahr=2026)
        Rechnung.objects.filter(pk=r.pk).update(vorsteuer_schluessel=s26)          # Schluesseljahr passt nicht zur Freigabe
        self.blockiert('inkonsistenten Daten')

    def test_H11_split_snapshot_fehlt(self):
        r = self.anteilig(splits=splits_19_7(self), kz='nicht')
        self.endgueltig('45.00')
        RechnungSplitPosition.objects.filter(rechnung=r).update(vorsteuer_abziehbar=None)
        self.blockiert('inkonsistenten Daten')

    def test_H12_keine_anteilig_rechnung(self):
        self.endgueltig('45.00')
        self.blockiert('keine Rechnungen mit „Vorsteuer anteilig“')

    def test_weg_objekt_und_ungueltiges_jahr(self):
        self.normalfall()
        with self.assertRaises(ValidationError):
            svc.verbuche_ausgleich(self.objekt, 1999, 'x', self.user)
        with self.assertRaises(ValidationError):
            svc.verbuche_ausgleich(self.objekt, '2027', 'x', self.user)

    def test_hash_veraltet_ist_konflikt_und_legt_nichts_an(self):
        self.normalfall()
        hash_ = svc.vorschau(self.objekt, 2027).vorschau_hash
        self.anteilig(netto='500.00', ust='95.00')                        # neue Rechnung -> andere Positionen/Hash
        vorher = self.zaehler()
        with self.assertRaisesMessage(svc.VorsteuerAusgleichKonflikt, 'veraltet'):
            svc.verbuche_ausgleich(self.objekt, 2027, hash_, self.user)
        self.assertEqual(self.zaehler(), vorher)
        for leer in ('', None, 'x' * 64):
            with self.assertRaises(svc.VorsteuerAusgleichKonflikt):
                svc.verbuche_ausgleich(self.objekt, 2027, leer, self.user)
        self.assertEqual(self.zaehler(), vorher)
        self.ausgleich_verbuchen()                                        # mit frischem Hash geht es

    def test_hash_veraltet_nach_neuer_zahlung_und_neuem_schluessel(self):
        r = self.normalfall(skonto=SKONTO_2PCT)
        hash_ = svc.vorschau(self.objekt, 2027).vorschau_hash
        self.bezahlen(r)                                                  # Skonto-Zahlung 2027 -> neue Position
        with self.assertRaises(svc.VorsteuerAusgleichKonflikt):
            svc.verbuche_ausgleich(self.objekt, 2027, hash_, self.user)
        hash_ = svc.vorschau(self.objekt, 2027).vorschau_hash
        self.endgueltig('46.00')                                          # ersetzter Schluessel -> anderer Hash
        with self.assertRaises(svc.VorsteuerAusgleichKonflikt):
            svc.verbuche_ausgleich(self.objekt, 2027, hash_, self.user)

    def test_E5_klartext_und_vollstaendiger_weg(self):
        """Dez/Q4 verbucht: Verbuchen scheitert mit Klartext. Weg: Voranmeldung stornieren -> Ausgleich verbuchen -> Voranmeldung als
        Berichtigung neu verbuchen (Kz 66 enthaelt dann die Berichtigung)."""
        from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import storniere_voranmeldung
        self.normalfall()
        va = verbuche_voranmeldung(self.objekt, *Q4, va_vorschau(self.objekt, *Q4).vorschau_hash, self.user)
        with self.assertRaises(ValidationError) as ctx:
            self.ausgleich_verbuchen()
        self.assertEqual(ctx.exception.messages, [
            'Zeitraum 01.10.2027–31.12.2027 ist per Voranmeldung verbucht. Weg: Voranmeldung stornieren → Ausgleich verbuchen → '
            'Voranmeldung mit berichtigung=True neu verbuchen (Kz 10, falls übermittelt).'])
        storniere_voranmeldung(va, self.user, 'Berichtigung wegen Endquote')
        a = self.ausgleich_verbuchen()
        va2 = verbuche_voranmeldung(self.objekt, *Q4, va_vorschau(self.objekt, *Q4).vorschau_hash, self.user, berichtigung=True)
        self.assertEqual((va2.berichtigung, va2.ersetzt_id, va2.vorsteuer_betrag), (True, va.pk, D('9.50')))
        self.assertEqual(a.status, 'verbucht')

    def test_E5_hook_als_zweite_sicherung_rollt_alles_zurueck(self):
        """Ohne die Vorpruefung H10 faengt ``Buchung.save`` die Buchung im verbuchten Zeitraum: nichts bleibt zurueck."""
        self.normalfall()
        verbuche_voranmeldung(self.objekt, *Q4, va_vorschau(self.objekt, *Q4).vorschau_hash, self.user)
        hash_ = svc.vorschau(self.objekt, 2027).vorschau_hash
        vorher = self.zaehler()
        with mock.patch.object(svc, '_h10_voranmeldung', return_value=None):
            with self.assertRaises(UStZeitraumGesperrt):
                svc.verbuche_ausgleich(self.objekt, 2027, hash_, self.user)
        self.assertEqual(self.zaehler(), vorher)


# ===========================================================================================================
# Atomaritaet
# ===========================================================================================================
class AtomaritaetTest(BuchenBasis):

    def test_fehler_bei_der_zweiten_buchung_hinterlaesst_nichts(self):
        self.anteilig()
        self.anteilig(splits=[(self.k50200, '321.00', '7.00', '21.00')], kz='nicht')
        self.endgueltig('45.00')
        vorher = self.zaehler()
        hash_ = svc.vorschau(self.objekt, 2027).vorschau_hash
        echter_text = svc._buchungstext
        aufrufe = []

        def text_oder_fehler(berechnung, buendel):
            aufrufe.append(buendel.kontonummer)
            if len(aufrufe) == 2:
                raise RuntimeError('Testfehler bei der 2. Buchung')
            return echter_text(berechnung, buendel)

        with mock.patch.object(svc, '_buchungstext', side_effect=text_oder_fehler):
            with self.assertRaises(RuntimeError):
                svc.verbuche_ausgleich(self.objekt, 2027, hash_, self.user)
        self.assertEqual(len(aufrufe), 2)                                 # die erste Buchung wurde angelegt ...
        self.assertEqual(self.zaehler(), vorher)                          # ... und mit Ausgleich/Positionen zurueckgerollt
        self.assertEqual(self.soll_saldo('1576'), D('76.00') + D('8.40'))           # nur die Beine der Rechnungen
        a = self.ausgleich_verbuchen()                                    # danach geht der Ausgleich normal
        self.assertEqual(len(self.beine(a)), 2)

    def test_fehler_beim_anlegen_der_positionen_hinterlaesst_nichts(self):
        self.anteilig()
        self.endgueltig('45.00')
        vorher = self.zaehler()
        hash_ = svc.vorschau(self.objekt, 2027).vorschau_hash
        with mock.patch.object(svc, '_lege_positionen_an', side_effect=RuntimeError('Testfehler')):
            with self.assertRaises(RuntimeError):
                svc.verbuche_ausgleich(self.objekt, 2027, hash_, self.user)
        self.assertEqual(self.zaehler(), vorher)


# ===========================================================================================================
# Invarianten je Szenario nach jedem Schritt
# ===========================================================================================================
class InvarianteTest(BuchenBasis):
    """Aufwand + 1576 + 15900 (Soll minus Haben) = Brutto minus Skonto — nach Freigabe, Ausgleich, Zahlung, Nachlaeufer-Ausgleich."""

    def test_A_einfach(self):
        r = self.anteilig()
        self.pruefe_invariante('1190.00', 'nach Freigabe')
        self.endgueltig('45.00')
        self.ausgleich_verbuchen()
        self.pruefe_invariante('1190.00', 'nach Ausgleich')
        self.assertEqual((self.soll_saldo('1576'), self.aufwand_soll(), self.soll_saldo('15900')),
                         (D('85.50'), D('-9.50'), D('1114.00')))
        self.bezahlen(r)                                                  # Zahlung OHNE Skonto im Ausgleichsjahr bleibt erlaubt
        self.pruefe_invariante('1190.00', 'nach Zahlung')
        self.pruefe_konten_null_nach_zahlung()
        self.assertEqual(self.aufwand_soll(), D('1104.50'))              # 1190 - 85,50
        bank_abgang_buchen(r, Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='18000'), date(2027, 4, 20), self.user)
        self.assertEqual(self.saldo('13600'), D('0'))                     # 13600 ebenfalls ausgeglichen

    def test_A2_skonto_im_ausgleichsjahr(self):
        r = self.anteilig(skonto=SKONTO_2PCT)
        self.pruefe_invariante('1190.00', 'nach Freigabe')
        self.bezahlen(r)
        self.pruefe_invariante('1166.20', 'nach Zahlung mit Skonto')
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        self.pruefe_invariante('1166.20', 'nach Ausgleich')
        self.pruefe_konten_null_nach_zahlung()
        self.assertEqual(self.bild(self.beine(a)), [('1576', '50100', D('9.31'))])
        # Rechenprobe: 1576 gesamt = 45 % x (190,00 - 3,80) = 83,79
        self.assertEqual(self.soll_saldo('1576'), D('83.79'))
        self.assertEqual(D('0.45') * D('186.20'), D('83.79'))

    def test_A3_skonto_im_folgejahr_nachlaeufer(self):
        self.wj2028()
        r = self.anteilig(skonto=SKONTO_2PCT, skonto_frist=FRIST_2028)
        self.endgueltig('45.00')
        self.ausgleich_verbuchen(2027)
        self.pruefe_invariante('1190.00', 'nach Ausgleich 2027')
        self.bezahlen(r, Z_2028)                                          # Skonto in 2028: kein Ausgleich 2028 -> erlaubt
        self.pruefe_invariante('1166.20', 'nach Zahlung 2028')
        self.pruefe_konten_null_nach_zahlung()
        self.assertEqual(self.soll_saldo('1576'), D('83.98'))             # 85,50 - 1,52 (Skonto zur Quote 40 %)
        self.heute(HEUTE_2029)
        self.endgueltig('45.00', 2028)
        a28 = self.ausgleich_verbuchen(2028)
        self.pruefe_invariante('1166.20', 'nach Nachlaeufer-Ausgleich 2028')
        self.assertEqual(self.bild(self.beine(a28)), [('50100', '1576', D('0.19'))])
        self.assertEqual(self.soll_saldo('1576'), D('83.79'))
        self.assertEqual(D('0.45') * D('186.20'), D('83.79'))

    def test_S_splits_19_und_7(self):
        r = self.anteilig(splits=splits_19_7(self), kz='nicht')
        self.pruefe_invariante('1511.00', 'nach Freigabe')
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        self.pruefe_invariante('1511.00', 'nach Ausgleich')
        self.assertEqual(sorted(self.bild(self.beine(a))), [('1576', '50100', D('9.50')), ('1576', '50200', D('1.05'))])
        self.assertEqual(self.soll_saldo('1576'), D('94.95'))
        self.bezahlen(r)
        self.pruefe_invariante('1511.00', 'nach Zahlung')
        self.pruefe_konten_null_nach_zahlung()

    def test_G_gutschrift(self):
        r = self.anteilig(netto='100.00', ust='19.00', gutschrift=True)
        self.pruefe_invariante('-119.00', 'nach Freigabe')
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        self.pruefe_invariante('-119.00', 'nach Ausgleich')
        self.assertEqual(self.bild(self.beine(a)), [('50100', '1576', D('0.95'))])
        self.assertEqual(self.soll_saldo('1576'), D('-8.55'))
        self.bezahlen(r)
        self.pruefe_invariante('-119.00', 'nach Zahlung')
        self.pruefe_konten_null_nach_zahlung()

    def test_G2_rechnung_und_gutschrift_gleicher_hoehe_nullbilanz(self):
        """Stufe 5c-6a: Gutschrift rundet wie die Rechnung -> Original + Gutschrift (USt 19,10, 40 % -> 45 %) gleichen sich aus."""
        r = self.anteilig(netto='100.00', ust='19.10')
        g = self.anteilig(netto='100.00', ust='19.10', gutschrift=True)
        self.assertEqual(self.soll_saldo('1576'), D('0.00'))                       # 7,64 - 7,64
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        self.assertEqual(self.beine(a), [])                                        # Nullausgleich: kein 1576-Bein
        self.assertEqual(self.soll_saldo('1576'), D('0.00'))                       # Nullbilanz auch nach dem Ausgleich
        self.pruefe_invariante('0.00', 'nach Ausgleich')
        self.bezahlen(r)
        self.bezahlen(g)
        self.pruefe_invariante('0.00', 'nach Zahlungen')
        self.pruefe_konten_null_nach_zahlung()
        self.assertEqual(self.soll_saldo('1576'), D('0.00'))

    def test_quote_0_vorlaeufig_dann_45(self):
        self.schluessel_feststellen('0.00')
        r = self.anteilig()
        self.pruefe_invariante('1190.00', 'nach Freigabe (kein 1576-Bein)')
        self.assertEqual(self.soll_saldo('1576'), D('0'))
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        self.pruefe_invariante('1190.00', 'nach Ausgleich')
        self.assertEqual(self.bild(self.beine(a)), [('1576', '50100', D('85.50'))])
        self.bezahlen(r)
        self.pruefe_invariante('1190.00', 'nach Zahlung')
        self.pruefe_konten_null_nach_zahlung()
        self.assertEqual(self.soll_saldo('1576'), D('85.50'))

    def test_mehrere_rechnungen_buendel_und_quote_nach_unten(self):
        r1 = self.anteilig()
        r2 = self.anteilig(netto='880.00', ust='167.20')
        r3 = self.anteilig(netto='100.00', ust='19.00', gutschrift=True)
        self.pruefe_invariante('2118.20', 'nach Freigaben')                # 1190,00 + 1047,20 - 119,00
        self.endgueltig('35.00')
        self.ausgleich_verbuchen()
        self.pruefe_invariante('2118.20', 'nach Ausgleich')
        for r in (r1, r2, r3):
            self.bezahlen(r)
        self.pruefe_invariante('2118.20', 'nach Zahlungen')
        self.pruefe_konten_null_nach_zahlung()
        # 1576 gesamt je Position nach Endquote 35 %: 190 -> 66,50; 167,20 -> 58,52; Gutschrift 19 -> -6,65 (ROUND_DOWN wie die Rechnung, 5c-6a)
        self.assertEqual(self.soll_saldo('1576'), D('66.50') + D('58.52') - D('6.65'))
