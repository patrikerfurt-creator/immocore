"""
Stufe 5c-4b: Jahresausgleich der Vorsteuer-Aufteilung — STORNO (``storniere_ausgleich``) und Neuverbuchung.

Zahlenbasis wie ``test_vorsteuer_ausgleich_verbuchen`` (Jahr 2027, vorlaeufig 40 %, endgueltig 45 %, A: +9,50). Stornieren heisst: Gegenbuchungen zum
31.12.J (Soll/Haben vertauscht, gleicher Betrag), Originale 'storniert', Ausgleich 'storniert'; die Positionen bleiben.
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import Buchung, VorsteuerAusgleich
from apps.buchhaltung.services import vorsteuer_ausgleich_service as svc
from apps.buchhaltung.services.ust_voranmeldung_sperre_service import UStZeitraumGesperrt
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import (
    storniere_voranmeldung, verbuche_voranmeldung, vorschau as va_vorschau,
)
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.vorsteuer_ausgleich_buchen_hilfen import BuchenBasis
from apps.buchhaltung.tests.vorsteuer_ausgleich_hilfen import FRIST_2028, HEUTE_2029, SKONTO_2PCT, Z_2028, splits_19_7
from apps.objekte.models import Wirtschaftsjahr

Q4 = (date(2027, 10, 1), date(2027, 12, 31))
GRUND = 'Endquote war falsch'


class StornoBasis(BuchenBasis):

    def verbucht(self, quote='45.00', **kw):
        r = self.anteilig(**kw)
        self.endgueltig(quote)
        return r, self.ausgleich_verbuchen()


class StornoBuchungenTest(StornoBasis):

    def test_gegenbuchungen_exakt_gespiegelt_konten_wie_vorher(self):
        r = self.anteilig()
        self.anteilig(splits=[(self.k50200, '321.00', '7.00', '21.00')], kz='nicht')
        self.endgueltig('45.00')
        salden_vorher = {nr: self.soll_saldo(nr) for nr in ('1576', '50100', '50200', '15900')}
        a = self.ausgleich_verbuchen()
        originale = self.beine(a)
        self.assertEqual(len(originale), 2)
        salden_ausgleich = {nr: self.soll_saldo(nr) for nr in salden_vorher}
        self.assertNotEqual(salden_ausgleich, salden_vorher)

        storniert = self.ausgleich_stornieren(a, GRUND)
        self.assertEqual(storniert.pk, a.pk)
        self.assertEqual({nr: self.soll_saldo(nr) for nr in salden_vorher}, salden_vorher)       # Konten wie vorher

        alle = self.beine(a)
        gegen = [b for b in alle if b.storno_von_id is not None]
        self.assertEqual((len(alle), len(gegen)), (4, 2))
        for orig in originale:
            orig.refresh_from_db()
            g = next(b for b in gegen if b.storno_von_id == orig.pk)
            self.assertEqual(orig.status, 'storniert')
            self.assertEqual((g.soll_konto.kontonummer, g.haben_konto.kontonummer, g.betrag),
                             (orig.haben_konto.kontonummer, orig.soll_konto.kontonummer, orig.betrag))
            self.assertEqual((g.buchungsdatum, g.belegdatum, g.status, g.buchungsart.nr), (date(2027, 12, 31), date(2027, 12, 31),
                                                                                          'festgeschrieben', '098'))
            self.assertEqual((g.steuer_kz, g.ust_satz, g.vorsteuer_ausgleich_id, g.eingangsrechnung_id),
                             (orig.steuer_kz, orig.ust_satz, a.pk, None))
            self.assertEqual((g.belegnr, g.beleg_referenz, g.wirtschaftsjahr_id, g.wirtschaftsjahr_nr, g.erstellt_von),
                             (orig.belegnr, orig.beleg_referenz, orig.wirtschaftsjahr_id, 2027, self.user))
            self.assertTrue(g.buchungstext.startswith('Storno: Vorsteuerberichtigung § 15 Abs. 4 UStG 2027'))
            self.assertTrue(g.buchungstext.endswith(GRUND))
        # Ausgleich: storniert, Positionen bleiben
        a.refresh_from_db()
        self.assertEqual((a.status, a.storniert_von, a.storno_grund), ('storniert', self.user, GRUND))
        self.assertIsNotNone(a.storniert_am)
        self.assertEqual(a.positionen.count(), 2)
        self.assertEqual(r.vorsteuer_betrag, D('76.00'))
        self.assertIsNone(svc.aktiver_ausgleich(self.objekt, 2027))

    def test_storno_gegenbuchung_einer_quote_nach_unten(self):
        self.anteilig()
        self.endgueltig('30.00')
        a = self.ausgleich_verbuchen()
        self.ausgleich_stornieren(a)
        g = [b for b in self.beine(a) if b.storno_von_id][0]
        self.assertEqual((g.soll_konto.kontonummer, g.haben_konto.kontonummer, g.betrag), ('1576', '50100', D('19.00')))
        self.assertEqual(self.soll_saldo('1576'), D('76.00'))

    def test_invariante_nach_storno_und_hauptbuch_abgleich_bleibt_ok(self):
        r, a = self.verbucht()
        self.ausgleich_stornieren(a)
        self.pruefe_invariante('1190.00', 'nach Storno')
        self.bezahlen(r)
        self.pruefe_invariante('1190.00', 'nach Zahlung')
        self.assertEqual(self.berechne().hauptbuch_abweichungen, ())

    def test_nullausgleich_storno_ohne_buchungen(self):
        self.anteilig()
        self.endgueltig('40.00')
        a = self.ausgleich_verbuchen()
        vorher = Buchung.objects.count()
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')       # nichts zu buchen: WJ-Pruefung entfaellt
        a = self.ausgleich_stornieren(a)
        self.assertEqual((a.status, Buchung.objects.count()), ('storniert', vorher))
        self.assertEqual(a.positionen.count(), 1)

    def test_atomar_fehler_bei_der_zweiten_gegenbuchung(self):
        self.anteilig()
        self.anteilig(splits=[(self.k50200, '321.00', '7.00', '21.00')], kz='nicht')
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        vorher = self.zaehler()
        echte = svc._lege_gegenbuchung_an
        n = []

        def fehler_beim_zweiten(*args, **kw):
            n.append(1)
            if len(n) == 2:
                raise RuntimeError('Testfehler')
            return echte(*args, **kw)

        with mock.patch.object(svc, '_lege_gegenbuchung_an', side_effect=fehler_beim_zweiten):
            with self.assertRaises(RuntimeError):
                self.ausgleich_stornieren(a)
        self.assertEqual(self.zaehler(), vorher)
        a.refresh_from_db()
        self.assertEqual(a.status, 'verbucht')
        self.assertEqual({b.status for b in self.beine(a)}, {'festgeschrieben'})
        self.ausgleich_stornieren(a)                                       # danach geht der Storno normal


class StornoPflichtenTest(StornoBasis):

    def test_grund_ist_pflicht(self):
        _r, a = self.verbucht()
        for grund in ('', '   ', None):
            with self.assertRaisesMessage(ValidationError, 'Begründung'):
                svc.storniere_ausgleich(a, grund, self.user)
        self.assertEqual(Buchung.objects.filter(vorsteuer_ausgleich=a).count(), 1)
        a2 = svc.storniere_ausgleich(a, '  mit Leerzeichen  ', self.user)
        self.assertEqual(a2.storno_grund, 'mit Leerzeichen')

    def test_doppelter_storno_ist_konflikt_auch_mit_veralteter_instanz(self):
        _r, a = self.verbucht()
        veraltet = VorsteuerAusgleich.objects.get(pk=a.pk)                # Status 'verbucht' im Speicher
        self.ausgleich_stornieren(a)
        vorher = self.zaehler()
        with self.assertRaisesMessage(svc.VorsteuerAusgleichKonflikt, 'bereits storniert'):
            self.ausgleich_stornieren(veraltet)
        self.assertEqual(self.zaehler(), vorher)

    def test_geschlossenes_wirtschaftsjahr_sperrt(self):
        _r, a = self.verbucht()
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')
        vorher = self.zaehler()
        with self.assertRaisesMessage(ValidationError, 'Wirtschaftsjahr 2027 ist abgeschlossen'):
            self.ausgleich_stornieren(a)
        self.assertEqual(self.zaehler(), vorher)
        a.refresh_from_db()
        self.assertEqual(a.status, 'verbucht')

    def test_E5_voranmeldung_sperrt_mit_klartext_und_weg(self):
        _r, a = self.verbucht()
        va = verbuche_voranmeldung(self.objekt, *Q4, va_vorschau(self.objekt, *Q4).vorschau_hash, self.user)
        self.assertEqual(va.vorsteuer_betrag, D('9.50'))
        vorher = self.zaehler()
        with self.assertRaises(UStZeitraumGesperrt) as ctx:
            self.ausgleich_stornieren(a)
        text = ' '.join(ctx.exception.messages)
        self.assertIn('Voranmeldung stornieren → Ausgleich stornieren', text)
        self.assertIn('01.10.2027–31.12.2027', text)
        self.assertEqual(self.zaehler(), vorher)
        # Weg: Voranmeldung stornieren -> Ausgleich stornieren -> neu verbuchen -> Voranmeldung als Berichtigung
        storniere_voranmeldung(va, self.user, 'Berichtigung')
        self.ausgleich_stornieren(a)
        self.endgueltig('50.00')
        a2 = self.ausgleich_verbuchen()
        va2 = verbuche_voranmeldung(self.objekt, *Q4, va_vorschau(self.objekt, *Q4).vorschau_hash, self.user, berichtigung=True)
        self.assertEqual((va2.vorsteuer_betrag, va2.berichtigung, a2.ersetzt_id), (D('19.00'), True, a.pk))

    def test_nur_verbuchte_ausgleiche_zaehlen_unique_aktiv_nach_storno_frei(self):
        _r, a = self.verbucht()
        self.ausgleich_stornieren(a)
        self.assertEqual(VorsteuerAusgleich.objects.filter(status='verbucht').count(), 0)


class NeuverbuchungTest(StornoBasis):

    def test_neuverbuchung_mit_ersetzt_und_laufender_belegnummer(self):
        _r, a1 = self.verbucht('45.00')
        self.ausgleich_stornieren(a1)
        self.endgueltig('50.00')                                           # endgueltigen Schluessel ersetzen: erlaubt (kein aktiver Ausgleich)
        a2 = self.ausgleich_verbuchen()
        self.assertEqual((a2.ersetzt_id, a2.status, a2.quote_endgueltig, a2.summe_differenz), (a1.pk, 'verbucht', D('50.00'), D('19.00')))
        b2 = self.beine(a2)
        self.assertEqual(self.bild(b2), [('1576', '50100', D('19.00'))])
        self.assertEqual(b2[0].belegnr, f'VSTA-2027-{self.objekt.objektnummer}-02')
        self.assertEqual(self.soll_saldo('1576'), D('95.00'))              # 50 % x 190
        self.pruefe_invariante('1190.00')
        # dritter Durchlauf: ersetzt = zuletzt stornierter (a2), lfd 03
        self.ausgleich_stornieren(a2)
        a3 = self.ausgleich_verbuchen()
        self.assertEqual((a3.ersetzt_id, self.beine(a3)[0].belegnr), (a2.pk, f'VSTA-2027-{self.objekt.objektnummer}-03'))
        self.assertEqual(VorsteuerAusgleich.objects.filter(jahr=2027).count(), 3)
        self.assertEqual(self.soll_saldo('1576'), D('95.00'))

    def test_neuverbuchung_unveraendert_gleiche_quote(self):
        _r, a1 = self.verbucht('45.00')
        self.ausgleich_stornieren(a1)
        a2 = self.ausgleich_verbuchen()
        self.assertEqual((self.bild(self.beine(a2)), a2.ersetzt_id), ([('1576', '50100', D('9.50'))], a1.pk))
        self.assertEqual(self.soll_saldo('1576'), D('85.50'))


class FolgejahrSperreTest(StornoBasis):

    def a3_beide_jahre(self):
        """A3: Ausgleich 2027 (+9,50), Skonto-Zahlung 2028 (Nachlaeufer), Ausgleich 2028 (-0,19)."""
        self.wj2028()
        r = self.anteilig(skonto=SKONTO_2PCT, skonto_frist=FRIST_2028)
        self.endgueltig('45.00')
        a27 = self.ausgleich_verbuchen(2027)
        self.bezahlen(r, Z_2028)
        self.heute(HEUTE_2029)
        self.endgueltig('45.00', 2028)
        return a27, self.ausgleich_verbuchen(2028)

    def test_gesperrt_bei_aktivem_folgejahr_mit_nachlaeufern(self):
        a27, a28 = self.a3_beide_jahre()
        vorher = self.zaehler()
        with self.assertRaises(ValidationError) as ctx:
            self.ausgleich_stornieren(a27)
        text = ' '.join(ctx.exception.messages)
        self.assertIn('Jahresausgleich 2027 kann nicht storniert werden', text)
        self.assertIn('Zuerst den Jahresausgleich 2028 stornieren', text)
        self.assertEqual(self.zaehler(), vorher)
        # nach dem Storno des Folgejahres ist 2027 stornierbar
        self.ausgleich_stornieren(a28)
        self.ausgleich_stornieren(a27)
        self.assertEqual(VorsteuerAusgleich.objects.filter(status='verbucht').count(), 0)
        self.pruefe_invariante('1166.20', 'nach beiden Stornos')

    def test_erlaubt_wenn_folgejahr_keine_nachlaeufer_hat(self):
        self.wj2028()
        self.anteilig()                                                    # Freigabe 2027
        self.endgueltig('45.00')
        a27 = self.ausgleich_verbuchen(2027)
        self.schluessel_feststellen('40.00', jahr=2028)
        self.anteilig(datum=date(2028, 3, 10))                             # Freigabe 2028, keine Beziehung zu 2027
        self.heute(HEUTE_2029)
        self.endgueltig('45.00', 2028)
        a28 = self.ausgleich_verbuchen(2028)
        self.assertEqual([p.quote_jahr for p in a28.positionen.all()], [2028])
        self.ausgleich_stornieren(a27)                                     # 2028 hat keine Positionen mit quote_jahr 2027
        self.assertEqual((VorsteuerAusgleich.objects.get(pk=a27.pk).status, VorsteuerAusgleich.objects.get(pk=a28.pk).status),
                         ('storniert', 'verbucht'))

    def test_storniertes_folgejahr_sperrt_nicht(self):
        a27, a28 = self.a3_beide_jahre()
        self.ausgleich_stornieren(a28)
        self.ausgleich_stornieren(a27)                                     # kein aktiver Folgejahres-Ausgleich mehr
