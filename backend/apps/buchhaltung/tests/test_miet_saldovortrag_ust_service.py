"""Stufe 4f-5a: Saldovortrag Mieter fuer STEUERPFLICHTIGE Vertraege (USt-Option) — Service, Zahlung, Validierung.

Rechenbeispiel (Design 4f-5): 19 %, Brutto Miete 2.380,00 (USt 380,00 / netto 2.000,00) und NK 476,00 (USt 76,00 /
netto 400,00), Stichtag 01.02.2027.

* Ist-Objekt ('bei_zahlung'): Anlage nur Nebenbuch + Personenkonto an 90080 entfaellt (wie 4f-4: keine Hauptbuchbuchung);
  die USt entsteht bei der Zahlung (Zahlung 1.000 am 15.03.: NK zuerst 400,00 + 76,00; Miete-Rest 524,00 -> USt 83,66,
  netto 440,34).
* Soll-Objekt ('bereits_versteuert'): nur Personenkonto an 90080 BRUTTO (BA 99), kein 1776-Bein, Zahlung nur Kopf.
Schalter ``MIET_SALDOVORTRAG_UST_AKTIV`` ist in den Basisklassen AN, ausser ``SchalterAusTest``.
"""
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.utils import timezone

from apps.buchhaltung.models import Buchung, MietSollstellung, MietSollstellungPosition, MietZahlungZuordnung
from apps.buchhaltung.services import miet_saldovortrag_service as sv_service
from apps.buchhaltung.services.miet_saldovortrag_service import (
    BESTAETIGUNG_TEXT, abstimmung_miet_saldovortraege, lege_miet_saldovortrag_an, plane_miet_saldovortrag,
)
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.services.miet_zahlung_service import (
    SollstellungNichtZuordenbar, hebe_zuordnung_auf, storniere_miet_zahlung, verrechne_guthaben,
)
from apps.buchhaltung.tests.miet_lastschrift_hilfen import EINZUG, LsIstBasis
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import NfMixin
from apps.buchhaltung.tests.miet_saldovortrag_hilfen import (
    D, FEB, MAERZ, STICHTAG, SvUstIstBasis, SvUstMixin, SvMixin, SvUstSollBasis,
)
from apps.buchhaltung.tests.test_miet_mahnlauf import MlMixin

ZAHLTAG = date(2027, 3, 15)
BESTAETIGUNG_IST = (
    'Ich bestätige: Die Umsatzsteuer auf diesen Altbestand wurde bisher NICHT angemeldet (Ist-Versteuerung); '
    'sie wird bei Zahlung im Zahlungsmonat gemeldet.'
)
BESTAETIGUNG_SOLL = (
    'Ich bestätige: Die Umsatzsteuer auf diesen Altbestand wurde bereits angemeldet (Soll-Versteuerung); '
    'es wird keine Umsatzsteuer gebucht.'
)


class _Hilfen:
    def teile(self, zahlung):
        """Teilbuchungen (ohne Kopf) einer Zahlung als (Konto, Betrag, Schluessel, Satz), sortiert."""
        return sorted(
            (b.haben_konto.kontonummer, b.betrag, b.steuer_kz, b.ust_satz)
            for b in Buchung.objects.filter(miet_zahlung=zahlung, parent_buchung__isnull=False, storno_von__isnull=True)
        )

    def saldo_konto(self, nr):
        return self.konto_saldo(nr)

    def positionen(self, ss):
        return {p.ba.nr: p for p in ss.positionen.select_related('ba', 'erloeskonto', 'ust_konto')}


# ---------------------------------------------------------------------------
# U1: Ist-Objekt (bei_zahlung)
# ---------------------------------------------------------------------------

class UstVortragIstTest(_Hilfen, SvUstIstBasis):

    def test_anlage_felder_und_keine_hauptbuchbuchung(self):
        ss = self.ust_vortrag(referenz='ALT-1')
        self.assertEqual(Buchung.objects.count(), 0)
        self.assertEqual((ss.typ, ss.lauf_id, ss.umsatzsteuer_option, ss.ust_satz), ('saldovortrag', None, True, D('19.00')))
        self.assertEqual((ss.buchungsmethode, ss.vortrag_ust_behandlung, ss.objekt_ust_pflichtig, ss.versteuerung_objekt),
                         ('ist', 'bei_zahlung', True, 'ist'))
        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto, ss.ist_betrag),
                         (D('2400.00'), D('456.00'), D('2856.00'), D('0')))
        self.assertEqual((ss.kaltmiete_monat, ss.nk_monat), (D('0'), D('0')))
        pos = self.positionen(ss)
        self.assertEqual(sorted(pos), ['015', '016'])
        self.assertEqual((pos['015'].brutto, pos['015'].netto, pos['015'].ust_betrag, pos['015'].ust_satz),
                         (D('2380.00'), D('2000.00'), D('380.00'), D('19.00')))
        self.assertEqual((pos['016'].brutto, pos['016'].netto, pos['016'].ust_betrag, pos['016'].ust_satz),
                         (D('476.00'), D('400.00'), D('76.00'), D('19.00')))
        self.assertEqual((pos['015'].erloeskonto.kontonummer, pos['015'].ust_konto.kontonummer), ('41500', '1776'))
        self.assertEqual((pos['016'].erloeskonto.kontonummer, pos['016'].ust_konto.kontonummer), ('41600', '1776'))

    def test_op_und_saldo_brutto(self):
        self.ust_vortrag()
        self.assertEqual(self.saldo_von(), D('-2856.00'))

    def test_zahlung_1000_nk_zuerst_dann_miete_rest_mit_rundung(self):
        ss = self.ust_vortrag()
        z = self.zahle('1000.00', ZAHLTAG)
        # Zuordnung: NK (016) voll 476 = 400 + 76, Miete-Rest 524 = 440,34 + 83,66
        self.assertEqual(self.je_ba(z), {'016': (D('476.00'), D('400.00'), D('76.00')),
                                         '015': (D('524.00'), D('440.34'), D('83.66'))})
        self.assertEqual(self.teile(z), sorted([
            ('41600', D('400.00'), 'ust_pflichtig', D('19.00')),
            ('1776', D('76.00'), 'ust_pflichtig', D('19.00')),
            ('41500', D('440.34'), 'ust_pflichtig', D('19.00')),
            ('1776', D('83.66'), 'ust_pflichtig', D('19.00')),
        ]))
        kopf = Buchung.objects.get(pk=z.buchung_id)
        self.assertEqual((kopf.soll_konto, kopf.haben_konto, kopf.betrag), (self.bank_konto, None, D('1000.00')))
        for b in Buchung.objects.filter(miet_zahlung=z, parent_buchung__isnull=False):
            self.assertTrue(b.buchungstext.startswith(f'Zahlung Saldovortrag 01.02.2027 {self.fmv.vertragsnummer}'))
        usts = Buchung.objects.filter(miet_zahlung=z, haben_konto__kontonummer='1776')
        self.assertTrue(all(b.buchungstext.endswith('— USt 19 %') for b in usts))
        ss.refresh_from_db()
        self.assertEqual((ss.ist_betrag, ss.status), (D('1000.00'), 'teilbezahlt'))
        self.assertEqual(self.saldo_konto('1776'), D('159.66'))
        self.assertEqual(self.saldo_von(), D('-1856.00'))

    def test_restzahlung_loest_position_exakt_auf_summe_usten_gleich_456(self):
        ss = self.ust_vortrag()
        self.zahle('1000.00', ZAHLTAG)
        z2 = self.zahle('1856.00', date(2027, 4, 2))
        # Restregel: Miete-Rest 1856 = netto 1559,66 + USt 296,34
        self.assertEqual(self.je_ba(z2), {'015': (D('1856.00'), D('1559.66'), D('296.34'))})
        ss.refresh_from_db()
        self.assertEqual((ss.ist_betrag, ss.status), (D('2856.00'), 'ausgeglichen'))
        self.assertEqual(self.saldo_konto('1776'), D('456.00'))
        self.assertEqual(self.saldo_konto('41500'), D('2000.00'))
        self.assertEqual(self.saldo_konto('41600'), D('400.00'))
        self.assertEqual(self.saldo_von(), D('0'))
        for pos in ss.positionen.all():
            self.assertEqual(pos.ist_betrag_split, pos.brutto)

    def test_teilzahlung_ohne_ueberschreitung_der_positions_ust(self):
        ss = self.ust_vortrag(miete='100.00', nk='0')
        z = self.zahle('0.01', ZAHLTAG)
        ust = sum((zu.ust_teil for zu in self.zuordnungen(z)), D('0'))
        self.assertEqual(ust, D('0.00'))
        self.zahle('99.99', date(2027, 3, 16))
        ss.refresh_from_db()
        self.assertEqual(self.saldo_konto('1776'), D('15.97'))      # 100 * 19 / 119 = 15,966 -> 15,97
        self.assertEqual(ss.status, 'ausgeglichen')

    def test_storno_der_zahlung_saldiert_1776_und_erloese(self):
        ss = self.ust_vortrag()
        z = self.zahle('1000.00', ZAHLTAG)
        storniere_miet_zahlung(z, 'falsch gebucht', self.user)
        for nr in ('1776', '41500', '41600'):
            self.assertEqual(self.saldo_konto(nr), D('0'), nr)
        ss.refresh_from_db()
        self.assertEqual((ss.ist_betrag, ss.status), (D('0'), 'offen'))
        self.assertEqual(self.saldo_von(), D('-2856.00'))
        gegen = Buchung.objects.filter(miet_zahlung=z, storno_von__isnull=False, haben_konto__isnull=True)
        self.assertTrue(gegen.exists())
        # Gegenbuchungen der USt-Beine erben den Schluessel
        usts = Buchung.objects.filter(miet_zahlung=z, storno_von__isnull=False, soll_konto__kontonummer='1776')
        self.assertEqual(sorted(b.betrag for b in usts), [D('76.00'), D('83.66')])
        self.assertEqual({(b.steuer_kz, b.ust_satz) for b in usts}, {('ust_pflichtig', D('19.00'))})

    def test_zuordnung_aufheben_wird_guthaben_und_saldiert_1776(self):
        self.ust_vortrag()
        z = self.zahle('1000.00', ZAHLTAG)
        hebe_zuordnung_auf(z, 'falsche Zuordnung', self.user)
        self.assertEqual(self.saldo_konto('1776'), D('0'))
        self.assertEqual(self.saldo_konto('41500'), D('0'))

    def test_guthaben_verrechnung_auf_vortrag_bucht_ust_im_verrechnungsmonat_vorlaeufig_bis_j2_sb4(self):
        """VORLAEUFIG bis zur Klaerung J2/SB4 (Steuerberater): Zahlung ohne offene Posten = Guthaben; die USt entsteht
        hier erst bei der Verrechnung auf den Vortrag (Verrechnungsmonat). Haelt nur den heutigen Stand fest."""
        z = self.zahle('1000.00', date(2027, 1, 20))             # vor Anlage des Vortrags: Guthaben
        self.assertEqual(self.saldo_konto('1776'), D('0'))
        ss = self.ust_vortrag()
        verrechne_guthaben(z, self.user, date(2027, 3, 10))
        self.assertEqual(self.saldo_konto('1776'), D('159.66'))
        ss.refresh_from_db()
        self.assertEqual(ss.ist_betrag, D('1000.00'))
        usts = Buchung.objects.filter(miet_zahlung=z, haben_konto__kontonummer='1776')
        self.assertEqual({b.buchungsdatum for b in usts}, {date(2027, 3, 10)})

    def test_abstimmung_ust_je_satz_und_offen(self):
        self.ust_vortrag()
        a = abstimmung_miet_saldovortraege(self.objekt)
        self.assertEqual((a['anzahl'], a['summe_miete'], a['summe_nk'], a['summe_gesamt']),
                         (1, D('2380.00'), D('476.00'), D('2856.00')))
        self.assertEqual((a['summe_netto'], a['summe_ust']), (D('2400.00'), D('456.00')))
        self.assertEqual(a['ust_je_satz'], [{'ust_satz': D('19.00'), 'netto': D('2400.00'), 'ust': D('456.00'), 'brutto': D('2856.00')}])
        self.assertEqual((a['summe_ust_bereits_versteuert'], a['ust_offen_ist']), (D('0'), D('456.00')))
        self.assertEqual((a['summe_buchungen_90080'], a['abweichung']), (None, None))
        self.zahle('1000.00', ZAHLTAG)
        self.assertEqual(abstimmung_miet_saldovortraege(self.objekt)['ust_offen_ist'], D('296.34'))
        self.zahle('1856.00', date(2027, 4, 2))
        self.assertEqual(abstimmung_miet_saldovortraege(self.objekt)['ust_offen_ist'], D('0'))

    def test_storno_ohne_zahlung_keine_buchungen_neuanlage(self):
        ss = self.ust_vortrag()
        storniere_miet_sollstellung(ss, self.user, 'falsch')
        self.assertEqual(Buchung.objects.count(), 0)
        self.assertEqual(self.saldo_von(), D('0'))
        neu = self.ust_vortrag('119.00', '0')
        self.assertEqual((neu.summe_brutto, neu.summe_ust), (D('119.00'), D('19.00')))
        self.assertEqual(abstimmung_miet_saldovortraege(self.objekt)['ust_offen_ist'], D('19.00'))

    def test_override_wird_gespeichert_und_in_zahlung_verwendet(self):
        ss = self.ust_vortrag(ust_miete='380.10')
        pos = self.positionen(ss)
        self.assertEqual((pos['015'].ust_betrag, pos['015'].netto), (D('380.10'), D('1999.90')))
        self.assertEqual((ss.summe_ust, ss.summe_netto), (D('456.10'), D('2399.90')))
        self.zahle('2856.00', ZAHLTAG)
        self.assertEqual(self.saldo_konto('1776'), D('456.10'))
        self.assertEqual(self.saldo_konto('41500'), D('1999.90'))


# ---------------------------------------------------------------------------
# U2: Soll-Objekt (bereits_versteuert)
# ---------------------------------------------------------------------------

class UstVortragSollTest(_Hilfen, SvUstSollBasis):

    def test_anlage_nur_90080_brutto_kein_1776_bein(self):
        ss = self.ust_vortrag()
        self.assertEqual((ss.buchungsmethode, ss.vortrag_ust_behandlung, ss.umsatzsteuer_option), ('soll', 'bereits_versteuert', True))
        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto), (D('2400.00'), D('456.00'), D('2856.00')))
        buchungen = self.hauptbuch(ss)
        self.assertEqual(len(buchungen), 2)
        self.assertEqual({(b.soll_konto, b.haben_konto.kontonummer, b.buchungsart.nr, b.steuer_kz, b.ust_satz, b.status)
                          for b in buchungen}, {(None, '90080', '99', '', None, 'festgeschrieben')})
        self.assertEqual(sorted(b.betrag for b in buchungen), [D('476.00'), D('2380.00')])
        texte = sorted(b.buchungstext for b in buchungen)
        self.assertEqual(texte, [
            f'Saldovortrag zum 01.02.2027 {self.fmv.vertragsnummer} — Miete (inkl. 19 % USt 380,00)',
            f'Saldovortrag zum 01.02.2027 {self.fmv.vertragsnummer} — Nebenkostenvorauszahlung (inkl. 19 % USt 76,00)',
        ])
        self.assertEqual({b.buchungsdatum for b in buchungen}, {STICHTAG})
        self.assertFalse(Buchung.objects.filter(haben_konto__kontonummer='1776').exists())
        self.assertFalse(Buchung.objects.filter(soll_konto__kontonummer='1776').exists())
        pos = self.positionen(ss)
        self.assertEqual((pos['015'].ust_konto, pos['015'].ust_betrag, pos['015'].netto, pos['015'].ust_satz),
                         (None, D('380.00'), D('2000.00'), D('19.00')))
        self.assertEqual(pos['015'].erloeskonto.kontonummer, '90080')
        self.assertEqual(self.saldo_von(), D('-2856.00'))

    def test_zahlung_bucht_nur_kopf(self):
        ss = self.ust_vortrag()
        vorher = Buchung.objects.count()
        z = self.zahle('1000.00', ZAHLTAG)
        neu = Buchung.objects.filter(miet_zahlung=z)
        self.assertEqual(Buchung.objects.count(), vorher + 1)
        self.assertEqual(neu.count(), 1)
        kopf = neu.get()
        self.assertEqual((kopf.soll_konto, kopf.haben_konto, kopf.betrag), (self.bank_konto, None, D('1000.00')))
        ss.refresh_from_db()
        self.assertEqual((ss.ist_betrag, ss.status), (D('1000.00'), 'teilbezahlt'))
        self.assertEqual(self.saldo_konto('1776'), D('0'))
        self.assertEqual(self.saldo_konto('90080'), D('2856.00'))       # Haben: unveraendert, Ausgleich ueber das Personenkonto
        self.assertEqual(self.saldo_von(), D('-1856.00'))

    def test_vollzahlung_ausgeglichen_ohne_ust_buchung(self):
        ss = self.ust_vortrag()
        self.zahle('2856.00', ZAHLTAG)
        ss.refresh_from_db()
        self.assertEqual(ss.status, 'ausgeglichen')
        self.assertFalse(Buchung.objects.filter(
            miet_zahlung__isnull=False, haben_konto__isnull=False).exists())
        self.assertEqual(self.saldo_von(), D('0'))

    def test_storno_gegenbuchungen_ba_098_und_abstimmung_null(self):
        ss = self.ust_vortrag()
        a = abstimmung_miet_saldovortraege(self.objekt)
        self.assertEqual((a['summe_buchungen_90080'], a['abweichung']), (D('2856.00'), D('0')))
        self.assertEqual((a['summe_ust_bereits_versteuert'], a['ust_offen_ist'], a['ust_je_satz']), (D('456.00'), D('0'), []))
        storniere_miet_sollstellung(ss, self.user, 'falsch')
        gegen = list(Buchung.objects.filter(miet_sollstellung=ss, storno_von__isnull=False).select_related('buchungsart'))
        self.assertEqual(len(gegen), 2)
        self.assertEqual({(g.buchungsart.nr, g.steuer_kz, g.soll_konto.kontonummer, g.haben_konto) for g in gegen},
                         {('098', '', '90080', None)})
        self.assertEqual(self.saldo_von(), D('0'))
        a = abstimmung_miet_saldovortraege(self.objekt)
        self.assertEqual((a['anzahl'], a['summe_gesamt'], a['abweichung'], a['summe_ust']), (0, D('0'), D('0'), D('0')))
        self.assertFalse(Buchung.objects.filter(haben_konto__kontonummer='1776').exists())

    def test_storno_der_zahlung_dann_vortrag_stornierbar(self):
        ss = self.ust_vortrag()
        z = self.zahle('500.00', ZAHLTAG)
        with self.assertRaises(ValidationError):
            storniere_miet_sollstellung(ss, self.user, 'x')
        storniere_miet_zahlung(z, 'falsch', self.user)
        storniere_miet_sollstellung(ss, self.user, 'x')
        self.assertEqual(self.saldo_von(), D('0'))


# ---------------------------------------------------------------------------
# U3: Validierung, Warnungen, Vorschau
# ---------------------------------------------------------------------------

class UstVortragPruefungenTest(_Hilfen, SvUstIstBasis):

    def abgewiesen(self, meldung, mv=None, miete='2380.00', nk='476.00', **kw):
        with self.assertRaises(ValidationError) as ctx:
            lege_miet_saldovortrag_an(mv or self.fmv, STICHTAG, D(miete), D(nk), self.user, **kw)
        self.assertIn(meldung, ' '.join(ctx.exception.messages))
        self.assertEqual(MietSollstellung.objects.filter(typ='saldovortrag').count(), 0)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_bestaetigung_pflicht(self):
        for wert in (False, None, 'ja', 1, 'true'):
            with self.subTest(wert=wert):
                self.abgewiesen('Bestätigung zur Umsatzsteuer', bestaetigung_ust=wert)
        self.abgewiesen(BESTAETIGUNG_IST)
        self.assertEqual(self.ust_vortrag(bestaetigung_ust=True).typ, 'saldovortrag')

    def test_bestaetigung_behandlung_muss_zur_behandlung_passen(self):
        for wert in (None, '', 'bereits_versteuert', 'egal'):
            with self.subTest(wert=wert):
                self.abgewiesen('passt nicht zur Steuerbehandlung', bestaetigung_ust=True, bestaetigung_behandlung=wert)
        with self.assertRaises(ValidationError) as ctx:
            lege_miet_saldovortrag_an(self.fmv, STICHTAG, D('100'), D('0'), self.user, bestaetigung_ust=True,
                                      bestaetigung_behandlung='bereits_versteuert')
        text = ' '.join(ctx.exception.messages)
        self.assertIn('erwartet: bei_zahlung, bestätigt: bereits_versteuert', text)
        self.assertIn(BESTAETIGUNG_IST, text)
        # ohne bestaetigung_ust bleibt die Meldung "Bestaetigung erforderlich"
        self.abgewiesen('Bestätigung zur Umsatzsteuer', bestaetigung_ust=False, bestaetigung_behandlung='bei_zahlung')

    def test_bestaetigungszeitpunkt_wird_gespeichert_nur_steuerpflichtig(self):
        vorher = timezone.now()
        ss = self.ust_vortrag()
        self.assertTrue(vorher <= ss.vortrag_ust_bestaetigt_am <= timezone.now() + timedelta(seconds=1))
        ss.refresh_from_db()
        self.assertIsNotNone(ss.vortrag_ust_bestaetigt_am)
        frei = lege_miet_saldovortrag_an(self.frei, STICHTAG, D('10.00'), D('0'), self.user)
        self.assertIsNone(frei.vortrag_ust_bestaetigt_am)

    def test_plan_liefert_erwartete_behandlung(self):
        d = plane_miet_saldovortrag(self.fmv, STICHTAG, D('100'), D('0')).als_dict()
        self.assertEqual(d['bestaetigung_behandlung_erwartet'], 'bei_zahlung')
        d = plane_miet_saldovortrag(self.frei, STICHTAG, D('100'), D('0')).als_dict()
        self.assertEqual(d['bestaetigung_behandlung_erwartet'], '')

    def test_ust_hoechstens_brutto_mal_satz(self):
        self.abgewiesen('nicht größer sein als Bruttobetrag × Steuersatz', miete='1.00', nk='0', ust_miete=D('1.00'))
        self.abgewiesen('nicht größer sein als Bruttobetrag × Steuersatz', miete='100.00', nk='0', ust_miete=D('19.01'),
                        ust_satz=D('19'))

    def test_vertragssatz_none_ohne_angabe_400_kein_500(self):
        self.fmv.ust_satz = None            # nur im Speicher (Spalte ist NOT NULL)
        with self.assertRaises(ValidationError) as ctx:
            plane_miet_saldovortrag(self.fmv, STICHTAG, D('10'), D('0'))
        self.assertIn('kein Steuersatz hinterlegt', ' '.join(ctx.exception.messages))
        plan = plane_miet_saldovortrag(self.fmv, STICHTAG, D('119'), D('0'), ust_satz=D('19'))
        self.assertEqual(plan.summe_ust, D('19.00'))

    def test_satz_null_ueber_100_negativ_nachkommastellen(self):
        self.abgewiesen('größer als 0', ust_satz=D('0'))
        self.abgewiesen('größer als 0', ust_satz=D('-5'))
        self.abgewiesen('höchstens 100', ust_satz=D('100.01'))
        self.abgewiesen('zwei Nachkommastellen', ust_satz=D('19.005'))
        with self.assertRaises(TypeError):
            plane_miet_saldovortrag(self.fmv, STICHTAG, D('10'), D('0'), ust_satz=19.0)

    def test_vertragssatz_null_ohne_angabe_abgewiesen(self):
        mv = self.neuer_vertrag(option=True, satz='0.00')
        self.abgewiesen('größer als 0', mv=mv)

    def test_satz_100_ist_zulaessig(self):
        plan = plane_miet_saldovortrag(self.fmv, STICHTAG, D('200.00'), D('0'), ust_satz=D('100'))
        self.assertEqual((plan.summe_ust, plan.summe_netto), (D('100.00'), D('100.00')))

    def test_override_ausserhalb_toleranz(self):
        self.abgewiesen('weicht um 0.11', ust_miete=D('380.11'))
        self.abgewiesen('weicht um -0.11', ust_nk=D('75.89'))
        self.abgewiesen('höchstens 0.10', ust_miete=D('381.00'))

    def test_override_genau_010_erlaubt_011_abgelehnt(self):
        self.abgewiesen('weicht um 0.11', ust_miete=D('380.11'))
        self.assertEqual(self.ust_vortrag(ust_miete=D('380.10')).summe_ust, D('456.10'))
        storniere_miet_sollstellung(self.aktive_vortraege().get(), self.user, 'x')
        self.assertEqual(self.ust_vortrag(ust_miete=D('379.90')).summe_ust, D('455.90'))

    def test_override_an_der_toleranzgrenze_zulaessig(self):
        ss = self.ust_vortrag(ust_miete=D('379.90'), ust_nk=D('76.10'))
        self.assertEqual(ss.summe_ust, D('456.00'))

    def test_override_groesser_brutto_negativ_und_ohne_betrag(self):
        self.abgewiesen('nicht größer als der Bruttobetrag', miete='0.50', nk='0', ust_miete=D('0.60'))
        self.abgewiesen('nicht negativ', ust_miete=D('-1'))
        self.abgewiesen('keinen Betrag', miete='100.00', nk='0', ust_nk=D('5.00'))

    def test_override_float_verboten(self):
        with self.assertRaises(TypeError):
            plane_miet_saldovortrag(self.fmv, STICHTAG, D('10'), D('0'), ust_miete=1.5)

    def test_steuerfreier_vertrag_mit_ust_angaben_400(self):
        for kw in ({'ust_satz': D('19')}, {'ust_miete': D('1.00')}, {'ust_nk': D('0')}):
            with self.subTest(kw):
                self.abgewiesen('Steuerfreier Vertrag', mv=self.frei, miete='100.00', nk='0', **kw)

    def test_steuerfreier_vertrag_bleibt_unveraendert(self):
        self.assertEqual(plane_miet_saldovortrag(self.frei, STICHTAG, D('1'), D('0')).bestaetigung_text, '')
        ss = lege_miet_saldovortrag_an(self.frei, STICHTAG, D('300.00'), D('100.00'), self.user, bestaetigung_ust=True)
        self.assertEqual((ss.umsatzsteuer_option, ss.ust_satz, ss.summe_netto, ss.summe_ust, ss.vortrag_ust_behandlung),
                         (False, D('0'), D('400.00'), D('0'), ''))
        self.assertEqual({p.ust_konto for p in ss.positionen.all()}, {None})
        self.assertEqual({p.ust_satz for p in ss.positionen.all()}, {None})

    def test_guthaben_negativ_400(self):
        self.abgewiesen('Guthaben-Vorträge gibt es nicht', miete='-1.00')
        self.abgewiesen('Guthaben-Vorträge gibt es nicht', miete='100.00', nk='-5.00')

    def test_summe_null_400(self):
        self.abgewiesen('größer als 0', miete='0', nk='0')

    def test_zweiter_vortrag_400(self):
        erster = self.ust_vortrag()
        with self.assertRaises(ValidationError) as ctx:
            self.ust_vortrag('10.00', '0')
        self.assertIn(erster.opos_nr, ' '.join(ctx.exception.messages))
        self.assertEqual(self.aktive_vortraege().count(), 1)

    def test_objekt_ohne_steuer_aber_vertrag_mit_option_400(self):
        self.objekt.umsatzsteuer_pflichtig = False
        self.objekt.save(update_fields=['umsatzsteuer_pflichtig'])
        self.abgewiesen('„ohne Steuer“')

    def test_beitraege_nachkommastellen_wie_4f4(self):
        self.abgewiesen('zwei Nachkommastellen', miete='1.005')

    def test_warnungen_satz_weicht_vom_vertrag_ab(self):
        plan = plane_miet_saldovortrag(self.fmv, STICHTAG, D('107.00'), D('0'), ust_satz=D('7'))
        self.assertEqual(plan.ust_satz, D('7.00'))
        self.assertEqual(len(plan.warnungen), 1)
        self.assertIn('weicht vom Satz des Vertrags (19 %) ab', plan.warnungen[0])
        self.assertEqual((plan.summe_ust, plan.summe_netto), (D('7.00'), D('100.00')))

    def test_warnung_satz_weder_19_noch_7(self):
        plan = plane_miet_saldovortrag(self.fmv, STICHTAG, D('116.00'), D('0'), ust_satz=D('16'))
        self.assertEqual(len(plan.warnungen), 2)
        self.assertTrue(any('weder 19 % noch 7 %' in w for w in plan.warnungen))
        self.assertEqual(plan.summe_ust, D('16.00'))

    def test_keine_warnung_bei_vertragssatz_19(self):
        self.assertEqual(plane_miet_saldovortrag(self.fmv, STICHTAG, D('2380'), D('476')).warnungen, [])

    def test_warnung_override_mit_differenz(self):
        plan = plane_miet_saldovortrag(self.fmv, STICHTAG, D('2380.00'), D('476.00'), ust_miete=D('380.10'))
        self.assertEqual(len(plan.warnungen), 1)
        self.assertIn('380.10 statt Rechenwert 380.00', plan.warnungen[0])
        # Override gleich Rechenwert: keine Warnung
        self.assertEqual(plane_miet_saldovortrag(self.fmv, STICHTAG, D('2380.00'), D('476.00'), ust_miete=D('380.00')).warnungen, [])

    def test_vorschau_dict_inhalt_und_nur_lesend(self):
        plan = plane_miet_saldovortrag(self.fmv, STICHTAG, D('2380.00'), D('476.00'), ust_nk=D('76.10'))
        d = plan.als_dict()
        self.assertEqual((d['variante'], d['summe'], d['saldo_nach_vortrag'], d['buchungszeilen']), ('ist', D('2856.00'), D('-2856.00'), []))
        self.assertEqual((d['ust_satz'], d['vortrag_ust_behandlung'], d['summe_netto'], d['summe_ust']),
                         (D('19.00'), 'bei_zahlung', D('2399.90'), D('456.10')))
        self.assertEqual(d['bestaetigung_text'], BESTAETIGUNG_IST)
        pos = {p['ba_nr']: p for p in d['positionen']}
        self.assertEqual((pos['015']['brutto'], pos['015']['netto'], pos['015']['ust'], pos['015']['ust_rechnerisch'], pos['015']['betrag']),
                         (D('2380.00'), D('2000.00'), D('380.00'), D('380.00'), D('2380.00')))
        self.assertEqual((pos['016']['ust'], pos['016']['ust_rechnerisch'], pos['016']['netto']), (D('76.10'), D('76.00'), D('399.90')))
        self.assertTrue(d['warnungen'])
        self.assertIn('Umsatzsteuer entsteht erst bei der Zahlung', d['hinweise'][0])
        self.assertEqual(MietSollstellung.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_bestaetigungstexte_konstanten(self):
        self.assertEqual(BESTAETIGUNG_TEXT, {'bei_zahlung': BESTAETIGUNG_IST, 'bereits_versteuert': BESTAETIGUNG_SOLL})

    def test_konto_1776_fehlt_ist(self):
        from apps.konten.models import Konto
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1776').delete()
        self.abgewiesen('1776')

    def test_konto_90080_fehlt_nur_soll_nicht_ist(self):
        from apps.konten.models import Konto
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='90080').delete()
        self.assertEqual(self.ust_vortrag().typ, 'saldovortrag')       # Ist braucht kein 90080

    def test_vorbedingungen_wie_4f4_stichtag_beginn(self):
        with self.assertRaises(ValidationError):
            lege_miet_saldovortrag_an(self.fmv, date(2027, 2, 10), D('10'), D('0'), self.user, bestaetigung_ust=True)
        with self.assertRaises(ValidationError):
            lege_miet_saldovortrag_an(self.fmv, date(2027, 1, 1), D('10'), D('0'), self.user, bestaetigung_ust=True)


class UstVortragSollPruefungenTest(_Hilfen, SvUstSollBasis):

    def test_soll_warnung_und_bestaetigungstext(self):
        plan = plane_miet_saldovortrag(self.fmv, STICHTAG, D('2380.00'), D('0'))
        self.assertEqual((plan.behandlung, plan.bestaetigung_text), ('bereits_versteuert', BESTAETIGUNG_SOLL))
        self.assertEqual([(p.ba_nr, p.konto.kontonummer, p.ust_konto) for p in plan.positionen], [('015', '90080', None)])
        d = plan.als_dict('Altbestand')
        self.assertEqual(d['buchungszeilen'][0]['text'], 'Altbestand — Miete (inkl. 19 % USt 380,00)')
        self.assertEqual((d['buchungszeilen'][0]['betrag'], d['buchungszeilen'][0]['steuer_kz']), (D('2380.00'), ''))
        self.assertIn('Umsatzsteuer wurde im Altsystem bereits angemeldet', d['hinweise'][0])

    def test_soll_konto_1776_wird_nicht_benoetigt(self):
        from apps.konten.models import Konto
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1776').delete()
        self.assertEqual(self.ust_vortrag().vortrag_ust_behandlung, 'bereits_versteuert')

    def test_soll_konto_90080_fehlt(self):
        from apps.konten.models import Konto
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='90080').delete()
        with self.assertRaises(ValidationError) as ctx:
            self.ust_vortrag()
        self.assertIn('90080', ' '.join(ctx.exception.messages))
        self.assertEqual(MietSollstellung.objects.count(), 0)

    def test_fehlgeschlagene_anlage_hinterlaesst_nichts(self):
        with self.assertRaises(ValidationError):
            self.ust_vortrag(bestaetigung_ust=False)
        self.assertEqual((MietSollstellung.objects.count(), MietSollstellungPosition.objects.count(), Buchung.objects.count()), (0, 0, 0))


@override_settings(MIET_SALDOVORTRAG_UST_AKTIV=False)
class SchalterAusTest(_Hilfen, SvUstIstBasis):
    UST_AKTIV = False
    MELDUNG = 'Saldovortrag für steuerpflichtige Verträge ist noch nicht freigegeben (Steuerberater-Abstimmung).'

    def test_standard_ist_aus(self):
        from django.conf import settings as dj_settings
        with override_settings():
            del dj_settings.MIET_SALDOVORTRAG_UST_AKTIV
            self.assertFalse(sv_service.ust_vortrag_aktiv())

    def test_anlage_und_plan_400(self):
        self.assertFalse(sv_service.ust_vortrag_aktiv())
        for funktion in (
            lambda: plane_miet_saldovortrag(self.fmv, STICHTAG, D('100'), D('0')),
            lambda: lege_miet_saldovortrag_an(self.fmv, STICHTAG, D('100'), D('0'), self.user, bestaetigung_ust=True),
        ):
            with self.assertRaises(ValidationError) as ctx:
                funktion()
            self.assertEqual(ctx.exception.messages, [self.MELDUNG])
        self.assertEqual((MietSollstellung.objects.count(), Buchung.objects.count()), (0, 0))

    def test_steuerfreier_vertrag_unberuehrt(self):
        ss = lege_miet_saldovortrag_an(self.frei, STICHTAG, D('300.00'), D('100.00'), self.user)
        self.assertEqual((ss.summe_brutto, ss.vortrag_ust_behandlung), (D('400.00'), ''))

    def test_bestehender_ust_vortrag_bleibt_nutzbar_wenn_schalter_wieder_aus(self):
        """Der Schalter gilt nur fuer Vorschau/Anlage; Zahlung auf einen bestehenden Vortrag laeuft weiter."""
        with override_settings(MIET_SALDOVORTRAG_UST_AKTIV=True):
            ss = self.ust_vortrag()
        self.zahle('2856.00', ZAHLTAG)
        ss.refresh_from_db()
        self.assertEqual(ss.status, 'ausgeglichen')
        self.assertEqual(self.konto_saldo('1776'), D('456.00'))


# ---------------------------------------------------------------------------
# U6: Sperren
# ---------------------------------------------------------------------------

class UstVortragSperrenTest(_Hilfen, SvUstIstBasis):

    def test_option_des_vertrags_gesperrt(self):
        ss = self.ust_vortrag()
        self.fmv.umsatzsteuer_option = False
        with self.assertRaises(ValidationError) as ctx:
            self.fmv.full_clean()
        self.assertIn('Saldovortrag', ' '.join(ctx.exception.message_dict['umsatzsteuer_option']))
        storniere_miet_sollstellung(ss, self.user, 'x')
        self.fmv.refresh_from_db()
        self.fmv.umsatzsteuer_option = False
        self.fmv.full_clean()

    def test_objekt_versteuerung_und_pflicht_gesperrt(self):
        ss = self.ust_vortrag()
        self.objekt.refresh_from_db()
        self.objekt.versteuerung = 'soll'
        with self.assertRaises(ValidationError) as ctx:
            self.objekt.clean()
        self.assertIn('Saldovortrag', ' '.join(ctx.exception.message_dict['versteuerung']))
        self.objekt.refresh_from_db()
        self.objekt.umsatzsteuer_pflichtig = False
        with self.assertRaises(ValidationError) as ctx:          # zusaetzlich durch die Vertragsoption gesperrt
            self.objekt.clean()
        self.assertIn('umsatzsteuer_pflichtig', ctx.exception.message_dict)
        storniere_miet_sollstellung(ss, self.user, 'x')
        self.objekt.refresh_from_db()
        self.objekt.versteuerung = 'soll'
        self.objekt.clean()

    def test_vertragssatz_bleibt_aenderbar_vortrag_hat_snapshot(self):
        ss = self.ust_vortrag()
        self.fmv.ust_satz = D('7.00')
        self.fmv.full_clean()           # nicht gesperrt
        self.fmv.save()
        ss.refresh_from_db()
        self.assertEqual(ss.ust_satz, D('19.00'))
        self.assertEqual(ss.summe_ust, D('456.00'))
        self.zahle('2856.00', ZAHLTAG)
        self.assertEqual(self.konto_saldo('1776'), D('456.00'))     # Zahlung nutzt den Satz der Position


# ---------------------------------------------------------------------------
# U7: Folgestellen mit steuerpflichtigem Vortrag
# ---------------------------------------------------------------------------

class UstVortragFolgestellenTest(_Hilfen, SvUstIstBasis):

    def test_kontoauszug_zeigt_netto_ust_brutto_und_saldo(self):
        from apps.konten.services.personenkonto_service import baue_kontoauszug
        ss = self.ust_vortrag(referenz='ALT-9')
        auszug = baue_kontoauszug(self.fmv.personenkonto)
        z = [e for e in auszug['positionen'] if e.get('sollstellungs_typ') == 'saldovortrag'][0]
        self.assertEqual((z['soll'], z['netto'], z['ust'], z['brutto'], z['opos_nr']), (2856.0, 2400.0, 456.0, 2856.0, ss.opos_nr))
        self.assertEqual(z['buchungstext'], 'Saldovortrag (Altbestand) zum 01.02.2027 — ALT-9')
        self.assertEqual(auszug['saldo_gesamt'], -2856.0)

    def test_op_liste_csv_und_tilgungsvorschau(self):
        from apps.buchhaltung.services.miet_op_service import offene_posten_csv, offene_posten_miete
        from apps.buchhaltung.services.miet_zahlung_service import tilgungsvorschau
        ss = self.ust_vortrag()
        erg = offene_posten_miete(self.objekt, date(2027, 2, 15))
        self.assertEqual([(p['opos_nr'], p['rest'], p['typ']) for p in erg['posten']], [(ss.opos_nr, D('2856.00'), 'saldovortrag')])
        self.assertIn('2856,00', offene_posten_csv(erg))
        v = tilgungsvorschau(self.fmv.pk, D('1000.00'), date(2027, 3, 15), [ss.opos_nr])
        self.assertEqual([(z.typ, z.vorgesehen, z.rest) for z in v.zeilen], [('saldovortrag', D('1000.00'), D('2856.00'))])

    def test_mahnwesen_verzugszinsen_lastschrift_ignorieren_vortrag(self):
        from apps.buchhaltung.services import miet_mahnwesen
        from apps.buchhaltung.services.miet_lastschrift_service import _offene_sollstellungen
        from apps.buchhaltung.services.miet_verzugszins_service import berechne_verzugszinsen_vertrag
        self.ust_vortrag()
        self.fmv.schuldner_typ = 'unternehmer'
        self.fmv.save(update_fields=['schuldner_typ'])
        self.objekt.bundesland = 'BY'
        self.objekt.vermieter_unternehmer = True
        self.objekt.save(update_fields=['bundesland', 'vermieter_unternehmer'])
        stichtag = date(2027, 6, 14)
        zeilen = miet_mahnwesen.offene_posten_zeilen(self.fmv.personenkonto, stichtag)
        self.assertEqual(len(zeilen), 1)
        self.assertEqual((zeilen[0]['bezeichnung'], zeilen[0]['betrag_ursprung'], zeilen[0]['betrag_offen']),
                         ('Saldovortrag (Altbestand) zum 01.02.2027 (nur zur Information)', D('2856.00'), D('2856.00')))
        erg = berechne_verzugszinsen_vertrag(self.fmv, stichtag)
        self.assertEqual((erg.zeilen, erg.gesamt_neu, erg.erhebbar), ((), D('0'), False))
        self.assertEqual(_offene_sollstellungen(self.objekt, date(2027, 2, 28), None), {})
        miete = self.sollstellung(MAERZ, mv=self.fmv)
        je_vertrag = _offene_sollstellungen(self.objekt, date(2027, 3, 31), None)
        self.assertEqual([s.pk for s in je_vertrag[self.fmv.pk]], [miete.pk])


class UstVortragMahnwesenTest(MlMixin, NfMixin, SvUstIstBasis):
    """Mahnlauf/Verzugszinsen mit steuerpflichtigem Vortrag: Vortrag weder gemahnt noch verzinst, kein Absturz."""

    def test_nur_vortrag_keine_kandidaten(self):
        self.ust_vortrag()
        plan = self.plan(date(2027, 6, 14))
        self.assertEqual((plan.kandidaten, plan.fehler), ([], []))

    def test_vortrag_neben_miete_wird_nicht_gemahnt(self):
        ss = self.ust_vortrag()
        miete = self.sollstellung(MAERZ)
        stichtag = date(2027, 6, 14)
        k = self.kandidat(stichtag)
        self.assertIsNotNone(k)
        self.assertEqual({p.ref_id for p in k.posten}, {miete.id})
        self.assertEqual(k.hauptforderung_offen, D('1428.00'))
        lauf, _ergebnis = self.mahne(stichtag)
        self.assertEqual(MietSollstellung.objects.filter(typ='mahngebuehr', mietvertrag=self.fmv).count(), 1)
        ss.refresh_from_db()
        self.assertEqual(ss.mahnstufe, 0)
        self.assertEqual(MietSollstellung.objects.get(pk=ss.pk).summe_ust, D('456.00'))


# ---------------------------------------------------------------------------
# Abstimmung: steuerfreie Vortraege unveraendert, gemischter Bestand
# ---------------------------------------------------------------------------

class UstVortragAbstimmungGemischtTest(_Hilfen, SvUstIstBasis):

    def test_summen_steuerfrei_und_pflichtig_gemischt(self):
        self.ust_vortrag()                                              # 2856 brutto, USt 456
        lege_miet_saldovortrag_an(self.frei, STICHTAG, D('300.00'), D('100.00'), self.user)
        a = abstimmung_miet_saldovortraege(self.objekt)
        self.assertEqual((a['anzahl'], a['summe_gesamt'], a['summe_netto'], a['summe_ust']),
                         (2, D('3256.00'), D('2800.00'), D('456.00')))
        self.assertEqual([(z['ust_satz'], z['ust']) for z in a['ust_je_satz']], [(D('19.00'), D('456.00'))])

    def test_je_satz_getrennt(self):
        self.ust_vortrag()
        mv7 = self.neuer_vertrag(option=True, satz='7.00')
        self.ust_vortrag('107.00', '0', mv=mv7)
        a = abstimmung_miet_saldovortraege(self.objekt)
        self.assertEqual([(z['ust_satz'], z['netto'], z['ust'], z['brutto']) for z in a['ust_je_satz']],
                         [(D('7.00'), D('100.00'), D('7.00'), D('107.00')), (D('19.00'), D('2400.00'), D('456.00'), D('2856.00'))])
        self.assertEqual(a['ust_offen_ist'], D('463.00'))


# ---------------------------------------------------------------------------
# W1: Zahlung/Verrechnung VOR dem Stichtag tilgt keinen steuerpflichtigen Vortrag
# ---------------------------------------------------------------------------

class _VorStichtag(_Hilfen):

    def test_zahlung_vor_stichtag_automatisch_wird_guthaben(self):
        ss = self.ust_vortrag()
        z = self.zahle('1000.00', date(2027, 1, 20))
        ss.refresh_from_db()
        self.assertEqual((ss.ist_betrag, ss.status), (D('0'), 'offen'))
        z.refresh_from_db()
        self.assertEqual((z.betrag_zugeordnet, z.guthaben), (D('0'), D('1000.00')))
        self.assertFalse(MietZahlungZuordnung.objects.filter(sollstellung=ss).exists())
        self.assertEqual(self.saldo_konto('1776'), D('0'))

    def test_zahlung_vor_stichtag_explizite_auswahl_400_atomar(self):
        ss = self.ust_vortrag()
        vorher = Buchung.objects.count()
        with self.assertRaises(SollstellungNichtZuordenbar) as ctx:
            self.zahle('1000.00', date(2027, 1, 20), sollstellungs_ids=[ss.id])
        self.assertIn('am oder nach dem Stichtag', ' '.join(ctx.exception.messages))
        self.assertIn(ss.opos_nr, ' '.join(ctx.exception.messages))
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_zahlung_am_stichtag_ist_zulaessig(self):
        ss = self.ust_vortrag()
        self.zahle('100.00', STICHTAG)
        ss.refresh_from_db()
        self.assertEqual(ss.ist_betrag, D('100.00'))

    def test_verrechnung_vor_stichtag_nicht_moeglich_danach_schon(self):
        z = self.zahle('1000.00', date(2027, 1, 20))
        ss = self.ust_vortrag()
        with self.assertRaises(ValidationError) as ctx:
            verrechne_guthaben(z, self.user, date(2027, 1, 25))
        self.assertIn('keine offene Sollstellung', ' '.join(ctx.exception.messages))
        with self.assertRaises(SollstellungNichtZuordenbar):
            verrechne_guthaben(z, self.user, date(2027, 1, 25), sollstellungs_ids=[ss.id])
        verrechne_guthaben(z, self.user, STICHTAG)
        ss.refresh_from_db()
        self.assertEqual(ss.ist_betrag, D('1000.00'))

    def test_tilgungsvorschau_zeigt_vortrag_vor_stichtag_nicht(self):
        from apps.buchhaltung.services.miet_zahlung_service import tilgungsvorschau
        self.ust_vortrag()
        v = tilgungsvorschau(self.fmv.pk, D('100.00'), date(2027, 1, 20))
        self.assertEqual((v.zeilen, v.guthaben), ((), D('100.00')))
        v = tilgungsvorschau(self.fmv.pk, D('100.00'), STICHTAG)
        self.assertEqual([z.typ for z in v.zeilen], ['saldovortrag'])

    def test_steuerfreier_vortrag_unveraendert_zahlung_davor_tilgt(self):
        """4f-4-Verhalten bleibt: ein steuerfreier Vortrag wird auch von einer Zahlung VOR dem Stichtag getilgt."""
        ss = lege_miet_saldovortrag_an(self.frei, STICHTAG, D('300.00'), D('100.00'), self.user)
        self.zahle('50.00', date(2027, 1, 20), mv=self.frei)
        ss.refresh_from_db()
        self.assertEqual(ss.ist_betrag, D('50.00'))


class VorStichtagIstTest(_VorStichtag, SvUstIstBasis):
    pass


class VorStichtagSollTest(_VorStichtag, SvUstSollBasis):
    pass


# ---------------------------------------------------------------------------
# Lastschrift-Zahlung bei aktivem USt-Vortrag tilgt die eingezogene Sollstellung, nicht den Vortrag
# ---------------------------------------------------------------------------

class UstVortragLastschriftTest(_Hilfen, SvUstMixin, SvMixin, LsIstBasis):
    BEHANDLUNG = 'bei_zahlung'

    def test_lastschrift_tilgt_miete_nicht_vortrag(self):
        ss = self.ust_vortrag()
        miete = self.sollstellung(FEB)
        z = self.zahlung_zu(self.lauf())
        ss.refresh_from_db()
        miete.refresh_from_db()
        self.assertEqual((ss.ist_betrag, ss.status), (D('0'), 'offen'))
        self.assertEqual(miete.status, 'ausgeglichen')
        self.assertEqual({zu.sollstellung_id for zu in MietZahlungZuordnung.objects.filter(zahlung=z)}, {miete.id})
        usts = Buchung.objects.filter(miet_zahlung=z, haben_konto__kontonummer='1776')
        self.assertEqual(sum(b.betrag for b in usts), D('228.00'))      # nur die laufende Miete
        self.assertEqual(abstimmung_miet_saldovortraege(self.objekt)['ust_offen_ist'], D('456.00'))
