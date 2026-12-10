"""Stufe 4d-4: Miet-Mahnlauf (Design 4d, Abschnitte 1, 2, 5 und 8; Tests T15-T21, T24, T-R3).

Zahlenbasis wie 4a/4d-3: Gewerbe 19 %, brutto 1428 (Pos. 016 = 238, Pos. 015 = 1190); Mieter und Vermieter
Unternehmer (Aufschlag 9); FIKTIVE Basiszinsen 1,27 % ab 01.01.2027 und 1,52 % ab 01.07.2027; Bundesland BY;
Mahngebuehr 2,50. Gate ``MIET_MAHNWESEN_AKTIV`` wird je Test eingeschaltet.
"""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import override_settings

from apps.buchhaltung.models import (
    Basiszinssatz, Buchung, Forderungsfall, MahnEinstellung, Mahnlauf, Mahnsperre, Mahnung, MahnungMietPosten,
    MietSollstellung, MietVerzugszins,
)
from apps.buchhaltung.services import mahnwesen, miet_mahnwesen
from apps.buchhaltung.services.mahnwesen import MahnKonfigFehlt
from apps.buchhaltung.services.miet_mahnwesen import (
    HINWEIS_BAGATELLE, HINWEIS_KUENDIGUNGSSCHWELLE, HINWEIS_MAHNGEBUEHR_HOCH, HINWEIS_MAX_STUFE,
    MIET_MAHNSTUFEN, MahnKandidat, MahnQuelle, berechne_pruefsumme,
)
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import JUNI, MAHNDATUM, NfIstBasis, NfSollBasis
from apps.personen.models import Mietvertrag

JULI = date(2027, 7, 1)
MAI = date(2027, 5, 1)
MAHN2 = date(2027, 7, 12)
ZAHLTAG = date(2027, 6, 21)


def cent(x: Decimal) -> Decimal:
    return x.quantize(Decimal('0.01'), ROUND_HALF_UP)


def z(betrag, satz, tage) -> Decimal:
    """Zinsanteil eines Segments exakt: B * satz * t / (100 * 365)."""
    return Decimal(betrag) * Decimal(satz) * tage / Decimal(36500)


class MlMixin:
    """BY, Vermieter + Mieter Unternehmer, fiktive Basiszinsen, MahnEinstellung 2,50 mit Zinsen, Gate EIN.

    ``schreiben_entkoppeln`` (Default True): die Tests der Buchungslogik (4d-4) laufen ohne Korrespondenz - der
    Aufruf des Schreibens (``_erzeuge_schreiben``/``_storniere_schreiben``, 4d-5) ist abgeklemmt. Die Korrespondenz
    wird in ``korrespondenz/tests/test_miet_mahnung_schreiben.py`` mit ``schreiben_entkoppeln = False`` geprueft.
    """
    schreiben_entkoppeln = True

    def setUp(self):
        super().setUp()
        gate = override_settings(MIET_MAHNWESEN_AKTIV=True)
        gate.enable()
        self.addCleanup(gate.disable)
        if self.schreiben_entkoppeln:
            for name in ('_erzeuge_schreiben', '_storniere_schreiben', '_pruefe_korrespondenz'):
                patcher = mock.patch.object(miet_mahnwesen, name)
                patcher.start()
                self.addCleanup(patcher.stop)
        self.objekt.bundesland = 'BY'
        self.objekt.vermieter_unternehmer = True
        self.objekt.save(update_fields=['bundesland', 'vermieter_unternehmer'])
        self.mv.schuldner_typ = 'unternehmer'
        self.mv.save(update_fields=['schuldner_typ'])
        Basiszinssatz.objects.create(gueltig_ab=date(2027, 1, 1), satz=D('1.27'), quelle='FIKTIV Test')
        Basiszinssatz.objects.create(gueltig_ab=date(2027, 7, 1), satz=D('1.52'), quelle='FIKTIV Test')
        self.konfig = MahnEinstellung.objects.create(
            objekt=self.objekt, mahngebuehr=D('2.50'), anzahl_mahnstufen=2, zinsen_erheben=True,
        )

    # --- Helfer ----------------------------------------------------------------------------
    def zweiter_vertrag(self):
        mv2 = self.neuer_vertrag()
        mv2.schuldner_typ = 'unternehmer'
        mv2.save(update_fields=['schuldner_typ'])
        return mv2

    def plan(self, stichtag):
        return miet_mahnwesen.plane_mahnlauf(self.objekt, stichtag)

    def kandidat(self, stichtag, mv=None):
        mv = mv or self.mv
        treffer = [k for k in self.plan(stichtag).kandidaten if k.mietvertrag_id == mv.pk]
        return treffer[0] if treffer else None

    def simuliere(self, stichtag):
        return miet_mahnwesen.simuliere(self.objekt, stichtag, self.user)

    def freigabe(self, lauf, **kw):
        return miet_mahnwesen.gebe_frei(lauf, self.user, **kw)

    def mahne(self, stichtag, **kw):
        lauf = self.freigabe(self.simuliere(stichtag), **kw)
        return lauf, miet_mahnwesen.fuehre_aus(lauf, self.user)

    def buchungen(self, ss, storno=False):
        qs = Buchung.objects.filter(miet_sollstellung=ss)
        qs = qs.filter(storno_von__isnull=False) if storno else qs.filter(storno_von__isnull=True)
        return list(qs.select_related('soll_konto', 'haben_konto', 'buchungsart').order_by('erstellt_am', 'id'))

    def nebenforderung(self, mahnung, typ):
        return MietSollstellung.objects.get(mahnung=mahnung, typ=typ, storniert_am__isnull=True)

    def zustand(self):
        """Alles, was ein fehlgeschlagener Vertrag NICHT veraendert haben darf."""
        return (
            Mahnung.objects.count(), MahnungMietPosten.objects.count(), MietVerzugszins.objects.count(),
            MietSollstellung.objects.count(), Buchung.objects.count(),
        )


# ---------------------------------------------------------------------------
# T15: Stufenlogik
# ---------------------------------------------------------------------------

class T15StufenTest(MlMixin, NfSollBasis):

    def test_stufe_1_nicht_vor_verzug_ab_plus_7(self):
        self.sollstellung(JUNI)                      # verzug_ab 04.06.2027 (Fr), +7 = 11.06.
        self.assertIsNone(self.kandidat(date(2027, 6, 10)))
        k = self.kandidat(date(2027, 6, 11))
        self.assertIsNotNone(k)
        self.assertEqual(k.naechste_stufe, 1)

    def test_vor_verzug_ab_kein_kandidat_und_kein_bundesland_noetig(self):
        self.sollstellung(JUNI)
        self.objekt.bundesland = ''
        self.objekt.save(update_fields=['bundesland'])
        plan = self.plan(date(2027, 5, 31))          # nichts faellig -> kein Fehler, kein Kandidat
        self.assertEqual((plan.kandidaten, plan.fehler, plan.ohne_lauf), ([], [], []))

    def test_stufe_2_nicht_vor_fristende_der_stufe_1(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)                        # Frist 14 Tage -> Fristende Mo 28.06.2027
        self.assertIsNone(self.kandidat(date(2027, 6, 28)))
        k = self.kandidat(date(2027, 6, 29))
        self.assertEqual((k.naechste_stufe, MIET_MAHNSTUFEN[k.naechste_stufe]['frist']), (2, 10))

    def test_fristende_wird_auf_den_naechsten_werktag_verschoben(self):
        # Mahndatum So 20.06. + 14 = So 04.07. -> Mo 05.07.; Mo 14.06. + 14 = Mo 28.06. (bleibt)
        self.assertEqual(miet_mahnwesen.fristende(date(2027, 6, 20), 14, 'BY'), date(2027, 7, 5))
        self.assertEqual(miet_mahnwesen.fristende(date(2027, 6, 14), 14, 'BY'), date(2027, 6, 28))

    def test_nach_hoechster_stufe_kein_lauf_und_hinweis_max_stufe(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        self.mahne(date(2027, 6, 29))                # Stufe 2 = anzahl_mahnstufen
        plan = self.plan(date(2027, 7, 30))
        self.assertEqual(plan.kandidaten, [])
        self.assertEqual(len(plan.ohne_lauf), 1)
        ohne = plan.ohne_lauf[0]
        self.assertEqual((ohne['grund'], ohne['personenkonto_id']), (HINWEIS_MAX_STUFE, str(self.mv.personenkonto.id)))
        self.assertIn(HINWEIS_MAX_STUFE, ohne['hinweise'])
        lauf = self.simuliere(date(2027, 7, 30))     # auch die Simulation fuehrt es auf, ohne Kandidat
        self.assertEqual(lauf.vorschlag['vertraege'], [])
        self.assertEqual(lauf.vorschlag['ohne_lauf'][0]['grund'], HINWEIS_MAX_STUFE)
        self.assertEqual(Forderungsfall.objects.count(), 0)          # kein Statuswechsel, keine Automatik

    def test_eine_konfigurierte_stufe_ist_gleich_die_letzte(self):
        self.konfig.anzahl_mahnstufen = 1
        self.konfig.save()
        self.sollstellung(JUNI)
        self.assertEqual(self.kandidat(MAHNDATUM).naechste_stufe, 1)
        self.mahne(MAHNDATUM)
        self.assertEqual(self.plan(date(2027, 7, 5)).ohne_lauf[0]['grund'], HINWEIS_MAX_STUFE)

    def test_mindestrueckstand_4_99_keine_mahnung_5_00_schon(self):
        self.sollstellung(JUNI)
        self.zahle('1423.01', date(2027, 6, 2))     # Rest 4,99
        self.assertIsNone(self.kandidat(MAHNDATUM))
        self.assertEqual(self.plan(MAHNDATUM).fehler, [])
        self.assertEqual(self.simuliere(MAHNDATUM).vorschlag['vertraege'], [])

    def test_mindestrueckstand_genau_5_00_wird_gemahnt(self):
        self.sollstellung(JUNI)
        self.zahle('1423.00', date(2027, 6, 2))     # Rest 5,00
        k = self.kandidat(MAHNDATUM)
        self.assertIsNotNone(k)
        self.assertEqual(k.hauptforderung_offen, D('5.00'))

    def test_zukunftsfaellige_forderung_zaehlt_nicht(self):
        self.sollstellung(JUNI)
        self.sollstellung(JULI)
        k = self.kandidat(MAHNDATUM)
        self.assertEqual([p.opos_nr for p in k.posten], [MietSollstellung.objects.get(periode=JUNI).opos_nr])

    def test_stufe_2_nimmt_neuen_monat_mit_stufe_der_mahnung(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        juli = self.sollstellung(JULI)
        k = self.kandidat(date(2027, 7, 12))
        self.assertEqual(k.naechste_stufe, 2)
        stufen = {p.opos_nr: p.mahnstufe for p in k.posten if p.art == 'hauptforderung'}
        self.assertEqual(stufen[juli.opos_nr], 0)
        self.mahne(date(2027, 7, 12))
        self.assertEqual({m.miet_sollstellung.periode: m.mahnstufe for m in MahnungMietPosten.objects.filter(mahnung__mahnstufe=2)},
                         {JUNI: 2, JULI: 2})

    def test_bezahlte_rueckstaende_setzen_den_mahnstand_zurueck(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        self.zahle('1428.00', date(2027, 6, 20))     # tilgt erst Gebuehr/Zinsen, dann Juni (Rest 6,52)
        self.zahle('7.00', date(2027, 6, 21))
        self.sollstellung(JULI)                      # neuer Rueckstand ohne Mahnung -> wieder Stufe 1
        k = self.kandidat(date(2027, 7, 20))
        self.assertEqual(k.naechste_stufe, 1)


# ---------------------------------------------------------------------------
# T16: Mahnsperre
# ---------------------------------------------------------------------------

class T16MahnsperreTest(MlMixin, NfSollBasis):

    def sperre(self, bis, aufgehoben=False):
        from django.utils import timezone
        return Mahnsperre.objects.create(
            personenkonto=self.mv.personenkonto, gesperrt_bis=bis, grund='Klaerung', gesetzt_von=self.user,
            aufgehoben_am=timezone.now() if aufgehoben else None,
        )

    def test_aktive_mahnsperre_kein_kandidat(self):
        self.sollstellung(JUNI)
        self.sperre(date(2027, 6, 30))
        self.assertIsNone(self.kandidat(MAHNDATUM))
        self.assertEqual(self.simuliere(MAHNDATUM).vorschlag['vertraege'], [])

    def test_abgelaufene_oder_aufgehobene_sperre_zaehlt_nicht(self):
        self.sollstellung(JUNI)
        self.sperre(date(2027, 6, 13))
        self.sperre(date(2027, 12, 31), aufgehoben=True)
        self.assertIsNotNone(self.kandidat(MAHNDATUM))

    def test_sperre_gilt_je_vertrag(self):
        mv2 = self.zweiter_vertrag()
        self.sollstellung(JUNI)
        self.sollstellung(JUNI, mv=mv2)
        self.sperre(date(2027, 6, 30))
        self.assertIsNone(self.kandidat(MAHNDATUM))
        self.assertIsNotNone(self.kandidat(MAHNDATUM, mv2))


# ---------------------------------------------------------------------------
# Zahlenbeispiel Abschnitt 8 end-to-end ueber den Lauf (Soll-Methode)
# ---------------------------------------------------------------------------

class ZahlenbeispielSollTest(MlMixin, NfSollBasis):

    def test_schritt_1_mahnlauf_stufe_1(self):
        juni = self.sollstellung(JUNI)
        k = self.kandidat(MAHNDATUM)
        self.assertEqual(
            (k.naechste_stufe, k.hauptforderung_offen, k.nebenforderung_offen, k.gebuehr, k.zinsen, k.aufschlag),
            (1, D('1428.00'), D('0.00'), D('2.50'), D('4.02'), D('9.00')),
        )
        self.assertEqual(k.op_summe + k.gebuehr + k.zinsen, D('1434.52'))
        self.assertEqual(k.hinweise, ())
        self.assertEqual(k.als_dict()['zahlungsfrist_tage'], 14)

        lauf, erg = self.mahne(MAHNDATUM)
        self.assertEqual((erg['ok'], erg['uebersprungen'], erg['fehler']), (1, 0, 0))
        lauf.refresh_from_db()
        self.assertEqual((lauf.status, lauf.anzahl_mahnungen, lauf.gesamt_gebuehren, lauf.gesamt_zinsen),
                         ('ausgefuehrt', 1, D('2.50'), D('4.02')))
        m = Mahnung.objects.get()
        self.assertEqual(
            (m.mahnstufe, m.offene_posten_summe, m.gebuehr, m.zinsen, m.zins_aufschlag, m.mahndatum, m.lauf_id),
            (1, D('1428.00'), D('2.50'), D('4.02'), D('9.00'), MAHNDATUM, lauf.id),
        )
        posten = MahnungMietPosten.objects.get()
        self.assertEqual((posten.miet_sollstellung_id, posten.mahnstufe, posten.betrag_offen_snapshot),
                         (juni.id, 1, D('1428.00')))
        juni.refresh_from_db()
        self.assertEqual((juni.mahnstufe, juni.letzte_mahnung_am), (1, MAHNDATUM))

        gebuehr, zins = self.nebenforderung(m, 'mahngebuehr'), self.nebenforderung(m, 'verzugszinsen')
        self.assertEqual((gebuehr.summe_brutto, gebuehr.faellig_am), (D('2.50'), MAHNDATUM))
        self.assertEqual((zins.summe_brutto, zins.faellig_am), (D('4.02'), MAHNDATUM))
        (bg,), (bz,) = self.buchungen(gebuehr), self.buchungen(zins)
        self.assertEqual((bg.soll_konto, bg.haben_konto.kontonummer, bg.buchungsart.nr, bg.betrag, bg.steuer_kz, bg.ust_satz),
                         (None, '41940', '023', D('2.50'), 'nicht_steuerbar', None))
        self.assertEqual((bz.soll_konto, bz.haben_konto.kontonummer, bz.buchungsart.nr, bz.betrag, bz.steuer_kz),
                         (None, '49800', '024', D('4.02'), 'nicht_steuerbar'))
        self.assertEqual(bg.personenkonto_id, self.mv.personenkonto.id)
        zeile = MietVerzugszins.objects.get()
        self.assertEqual((zeile.zins_sollstellung_id, zeile.haupt_sollstellung_id, zeile.betrag, zeile.zins_kumuliert),
                         (zins.id, juni.id, D('4.02'), D('4.02')))
        self.assertEqual(self.saldo(), D('-1434.52'))

    def test_schritt_1_bis_3_stufe_2_mit_kuendigungsschwelle(self):
        juni = self.sollstellung(JUNI)
        k1 = self.kandidat(MAHNDATUM)
        self.assertNotIn(HINWEIS_KUENDIGUNGSSCHWELLE, k1.hinweise)       # 1428 ist NICHT > 1 Monatsbrutto
        _, erg1 = self.mahne(MAHNDATUM)
        self.zahle('1000.00', ZAHLTAG)                                    # Schritt 2 (§ 367): Rest Juni 434,52
        juli = self.sollstellung(JULI)

        k = self.kandidat(MAHN2)
        self.assertEqual(k.naechste_stufe, 2)
        self.assertEqual(
            [(p.art, p.betrag_offen, p.mahnstufe) for p in k.posten],
            [('hauptforderung', D('434.52'), 1), ('hauptforderung', D('1428.00'), 0)],
        )
        self.assertEqual((k.hauptforderung_offen, k.nebenforderung_offen), (D('1862.52'), D('0.00')))
        self.assertEqual((k.gebuehr, k.zinsen), (D('2.50'), D('7.88')))
        self.assertEqual(k.op_summe + k.gebuehr + k.zinsen, D('1872.90'))
        self.assertEqual(k.als_dict()['zahlungsfrist_tage'], 10)
        self.assertIn(HINWEIS_KUENDIGUNGSSCHWELLE, k.hinweise)           # T21
        self.assertEqual([(zl.opos_nr, zl.zins_kumuliert, zl.betrag) for zl in k.zins_detail],
                         [(juni.opos_nr, D('9.43'), D('5.41')), (juli.opos_nr, D('2.47'), D('2.47'))])

        lauf, erg = self.mahne(MAHN2)
        lauf.refresh_from_db()
        self.assertEqual((erg['ok'], lauf.anzahl_mahnungen, lauf.gesamt_gebuehren, lauf.gesamt_zinsen),
                         (1, 1, D('2.50'), D('7.88')))
        m = Mahnung.objects.get(mahnstufe=2)
        self.assertEqual((m.offene_posten_summe, m.gebuehr, m.zinsen, m.zins_aufschlag, m.mahndatum),
                         (D('1862.52'), D('2.50'), D('7.88'), D('9.00'), MAHN2))
        for ss in (juni, juli):
            ss.refresh_from_db()
            self.assertEqual((ss.mahnstufe, ss.letzte_mahnung_am), (2, MAHN2))
        zins2 = self.nebenforderung(m, 'verzugszinsen')
        self.assertEqual(zins2.summe_brutto, D('7.88'))
        self.assertEqual(
            sorted((zl.haupt_sollstellung.periode, zl.betrag, zl.zins_kumuliert) for zl in zins2.verzugszins_zeilen.all()),
            [(JUNI, D('5.41'), D('9.43')), (JULI, D('2.47'), D('2.47'))],
        )
        # T21: Hinweis nur im Vorschlag - kein Statuswechsel, keine Eskalation, keine Kuendigungsautomatik.
        self.assertEqual(Forderungsfall.objects.count(), 0)
        self.assertFalse(miet_mahnwesen.kandidat_als_json(k)['abgewaehlt'])
        # Nach der letzten Stufe traegt der MAX_STUFE-Eintrag die Kuendigungsschwelle weiter (nur Hinweis).
        self.assertEqual(self.plan(date(2027, 8, 2)).ohne_lauf[0]['hinweise'],
                         [HINWEIS_MAX_STUFE, HINWEIS_KUENDIGUNGSSCHWELLE])

    def test_gesamtforderung_und_dictformat_wie_weg(self):
        self.sollstellung(JUNI)
        (k,) = miet_mahnwesen.kandidaten(self.objekt, MAHNDATUM)
        d = k.als_dict()
        self.assertEqual(set(d), {'personenkonto_id', 'eigentuemer', 'mahnstufe', 'op_summe', 'gebuehr', 'zinsen',
                                  'zahlungsfrist_tage', 'eskaliert_zu_forderungsfall'})
        self.assertEqual((d['op_summe'], d['gebuehr'], d['zinsen'], d['eskaliert_zu_forderungsfall']),
                         (1428.0, 2.5, 4.02, False))
        self.assertEqual(d['personenkonto_id'], str(self.mv.personenkonto.id))
        self.assertEqual(d['eigentuemer'], self.mv.mieter.name)


class ZahlenbeispielIstTest(MlMixin, NfIstBasis):

    def test_ist_methode_keine_hauptbuchung_bei_entstehung_dann_teilbuchungen_bei_zahlung(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        m = Mahnung.objects.get()
        gebuehr, zins = self.nebenforderung(m, 'mahngebuehr'), self.nebenforderung(m, 'verzugszinsen')
        self.assertEqual((self.buchungen(gebuehr), self.buchungen(zins)), ([], []))
        zahlung = self.zahle('1000.00', ZAHLTAG)
        teil = {b.haben_konto.kontonummer: b for b in Buchung.objects.filter(
            miet_zahlung=zahlung, haben_konto__kontonummer__in=['41940', '49800'],
        ).select_related('haben_konto', 'buchungsart')}
        self.assertEqual((teil['41940'].betrag, teil['41940'].buchungsart.nr, teil['41940'].steuer_kz),
                         (D('2.50'), '023', 'nicht_steuerbar'))
        self.assertEqual((teil['49800'].betrag, teil['49800'].buchungsart.nr), (D('4.02'), '024'))

    def test_ist_methode_storno_ohne_gegenbuchungen(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        m = Mahnung.objects.get()
        miet_mahnwesen.storniere_miet_mahnung(m, 'Irrtum', self.user)
        self.assertEqual(Buchung.objects.filter(storno_von__isnull=False).count(), 0)
        self.assertEqual(MietSollstellung.objects.filter(typ__in=['mahngebuehr', 'verzugszinsen'],
                                                         storniert_am__isnull=True).count(), 0)


# ---------------------------------------------------------------------------
# Gebuehr, Zinsen, Teilzahlung
# ---------------------------------------------------------------------------

class GebuehrZinsenTest(MlMixin, NfSollBasis):

    def test_gebuehr_null_keine_gebuehr_sollstellung(self):
        self.konfig.mahngebuehr = D('0.00')
        self.konfig.save()
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        m = Mahnung.objects.get()
        self.assertEqual(m.gebuehr, D('0.00'))
        self.assertFalse(MietSollstellung.objects.filter(typ='mahngebuehr').exists())
        self.assertTrue(MietSollstellung.objects.filter(typ='verzugszinsen').exists())

    def test_zinsen_nicht_erheben_keine_zins_sollstellung_und_kein_basiszins_noetig(self):
        self.konfig.zinsen_erheben = False
        self.konfig.save()
        Basiszinssatz.objects.all().delete()
        self.sollstellung(JUNI)
        k = self.kandidat(MAHNDATUM)
        self.assertEqual((k.zinsen, k.zins_detail), (D('0.00'), ()))
        self.mahne(MAHNDATUM)
        self.assertEqual(Mahnung.objects.get().zinsen, D('0.00'))
        self.assertFalse(MietSollstellung.objects.filter(typ='verzugszinsen').exists())
        self.assertFalse(MietVerzugszins.objects.exists())

    def test_bagatelle_zinsen_nicht_erhoben_mit_hinweis(self):
        self.sollstellung(JUNI)
        self.zahle('1423.00', date(2027, 6, 4))      # Rest 5,00 ab verzug_ab: 7 Tage * 5,00 -> 0,01 EUR
        k = self.kandidat(date(2027, 6, 11))
        self.assertEqual(k.zinsen, D('0.00'))
        self.assertIn(HINWEIS_BAGATELLE, k.hinweise)
        self.mahne(date(2027, 6, 11))
        self.assertEqual(Mahnung.objects.get().zinsen, D('0.00'))
        self.assertFalse(MietSollstellung.objects.filter(typ='verzugszinsen').exists())

    def test_hohe_mahngebuehr_warnt(self):
        self.konfig.mahngebuehr = D('6.00')
        self.konfig.save()
        self.sollstellung(JUNI)
        self.assertIn(HINWEIS_MAHNGEBUEHR_HOCH, self.kandidat(MAHNDATUM).hinweise)
        self.konfig.mahngebuehr = D('5.00')
        self.konfig.save()
        self.assertNotIn(HINWEIS_MAHNGEBUEHR_HOCH, self.kandidat(MAHNDATUM).hinweise)

    def test_teilzahlung_rest_live_und_zinsen_ueber_zeitachse(self):
        self.sollstellung(JUNI)
        self.zahle('500.00', date(2027, 6, 10))      # Rest 928,00 ab 10.06.
        k = self.kandidat(MAHNDATUM)
        self.assertEqual(k.hauptforderung_offen, D('928.00'))
        erwartet = cent(z(1428, '10.27', 6) + z(928, '10.27', 4))
        self.assertEqual(k.zinsen, erwartet)
        self.mahne(MAHNDATUM)
        m = Mahnung.objects.get()
        self.assertEqual((m.offene_posten_summe, m.zinsen), (D('928.00'), erwartet))
        self.assertEqual(MahnungMietPosten.objects.get().betrag_offen_snapshot, D('928.00'))

    def test_alte_offene_nebenforderungen_gehen_in_die_op_summe_ein(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)                         # Gebuehr 2,50 + Zinsen 4,02 bleiben offen
        k = self.kandidat(date(2027, 6, 29))
        self.assertEqual(k.nebenforderung_offen, D('6.52'))
        self.assertEqual(k.hauptforderung_offen, D('1428.00'))
        self.assertEqual(k.op_summe, D('1434.52'))
        self.assertEqual(sorted(p.art for p in k.posten), ['hauptforderung', 'kosten', 'zinsen'])
        self.mahne(date(2027, 6, 29))
        self.assertEqual(Mahnung.objects.get(mahnstufe=2).offene_posten_summe, D('1434.52'))
        # MahnungMietPosten nur fuer Hauptforderungen
        self.assertEqual(MahnungMietPosten.objects.filter(mahnung__mahnstufe=2).count(), 1)


# ---------------------------------------------------------------------------
# Simulation, Freigabe, Abwahl
# ---------------------------------------------------------------------------

class SimulationFreigabeTest(MlMixin, NfSollBasis):

    def test_simulation_legt_lauf_an_und_schreibt_nichts_fachliches(self):
        self.sollstellung(JUNI)
        vorher = self.zustand()
        lauf = self.simuliere(MAHNDATUM)
        self.assertEqual((lauf.quelle, lauf.status, lauf.stichtag, lauf.objekt_id), ('miete', 'simulation', MAHNDATUM, self.objekt.id))
        self.assertEqual(self.zustand(), vorher)
        (e,) = lauf.vorschlag['vertraege']
        self.assertEqual((e['mahnstufe'], e['gebuehr'], e['zinsen'], e['op_summe'], e['gesamtforderung']),
                         (1, '2.50', '4.02', '1428.00', '1434.52'))
        self.assertEqual(e['pruefsumme'], self.kandidat(MAHNDATUM).pruefsumme)
        self.assertEqual(len(e['posten']), 1)
        self.assertEqual(e['zins_detail'][0]['betrag'], '4.02')

    def test_stichtag_in_der_zukunft_wird_abgelehnt(self):
        self.sollstellung(JUNI)
        with self.assertRaisesMessage(ValidationError, 'Zukunft'):
            self.simuliere(date(2028, 1, 1))

    def test_nur_mietobjekte(self):
        self.objekt.objekt_typ = 'WEG'
        self.objekt.umsatzsteuer_pflichtig = False
        self.objekt.save(update_fields=['objekt_typ', 'umsatzsteuer_pflichtig'])
        with self.assertRaisesMessage(ValidationError, 'Zinshaus'):
            self.simuliere(MAHNDATUM)

    def test_ohne_mahn_einstellung_blockiert(self):
        self.konfig.delete()
        with self.assertRaises(MahnKonfigFehlt):
            self.simuliere(MAHNDATUM)

    def test_freigabe_setzt_status_user_und_zeit_derselbe_nutzer_zulaessig(self):
        self.sollstellung(JUNI)
        lauf = self.freigabe(self.simuliere(MAHNDATUM))
        lauf.refresh_from_db()
        self.assertEqual((lauf.status, lauf.freigabe_user_id, lauf.ausgefuehrt_von_id), ('freigegeben', self.user.id, self.user.id))
        self.assertIsNotNone(lauf.freigabe_am)
        self.assertEqual(lauf.vorschlag['abwahl']['posten'], [])

    def test_freigabe_nur_aus_simulation(self):
        self.sollstellung(JUNI)
        lauf = self.freigabe(self.simuliere(MAHNDATUM))
        with self.assertRaisesMessage(ValidationError, 'Nur Simulationen'):
            self.freigabe(lauf)

    def test_abwahl_eines_vertrags_protokolliert_und_nicht_gemahnt(self):
        mv2 = self.zweiter_vertrag()
        self.sollstellung(JUNI)
        self.sollstellung(JUNI, mv=mv2)
        lauf, erg = self.mahne(MAHNDATUM, abgewaehlte_personenkonto_ids=[str(mv2.personenkonto.id)])
        self.assertEqual((erg['ok'], erg['abgewaehlt']), (1, 1))
        self.assertEqual(Mahnung.objects.get().personenkonto_id, self.mv.personenkonto.id)
        lauf.refresh_from_db()
        self.assertEqual(lauf.vorschlag['abwahl']['personenkonten'], [str(mv2.personenkonto.id)])
        self.assertEqual([p['status'] for p in lauf.protokoll if p['personenkonto_id'] == str(mv2.personenkonto.id)],
                         ['abgewaehlt'])
        mv2.refresh_from_db()
        self.assertFalse(MietSollstellung.objects.filter(mietvertrag=mv2).exclude(typ='miete').exists())

    def test_abwahl_eines_postens_ohne_mahnung_zinsen_und_stufe(self):
        mai = self.sollstellung(MAI)
        juni = self.sollstellung(JUNI)
        voll = self.kandidat(MAHNDATUM)
        self.assertEqual(voll.hauptforderung_offen, D('2856.00'))
        self.assertGreater(voll.zinsen, D('4.02'))
        lauf, erg = self.mahne(MAHNDATUM, abgewaehlte_posten_ids=[str(mai.id)])
        self.assertEqual(erg['ok'], 1)
        m = Mahnung.objects.get()
        self.assertEqual((m.offene_posten_summe, m.zinsen, m.gebuehr), (D('1428.00'), D('4.02'), D('2.50')))
        self.assertEqual([p.miet_sollstellung_id for p in MahnungMietPosten.objects.all()], [juni.id])
        self.assertEqual([zl.haupt_sollstellung_id for zl in MietVerzugszins.objects.all()], [juni.id])
        mai.refresh_from_db()
        self.assertEqual((mai.mahnstufe, mai.letzte_mahnung_am), (0, None))
        lauf.refresh_from_db()
        self.assertEqual(lauf.vorschlag['abwahl']['posten'], [str(mai.id)])
        (e,) = lauf.vorschlag['vertraege']
        self.assertEqual(e['ausgeschlossene_posten'], [str(mai.id)])

    def test_abwahl_unbekannte_oder_ungueltige_ids_und_nebenforderung(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        lauf = self.simuliere(date(2027, 6, 29))
        with self.assertRaisesMessage(ValidationError, 'keine gültige ID'):
            self.freigabe(lauf, abgewaehlte_posten_ids=['x'])
        with self.assertRaisesMessage(ValidationError, 'gehören nicht zu diesem Mahnlauf'):
            self.freigabe(lauf, abgewaehlte_personenkonto_ids=['00000000-0000-0000-0000-000000000001'])
        neben = MietSollstellung.objects.get(typ='mahngebuehr')
        with self.assertRaisesMessage(ValidationError, 'nur Hauptforderungen'):
            self.freigabe(lauf, abgewaehlte_posten_ids=[str(neben.id)])
        lauf.refresh_from_db()
        self.assertEqual(lauf.status, 'simulation')       # nichts halb freigegeben

    def test_postenabwahl_nach_aenderung_seit_simulation_verlangt_neue_simulation(self):
        self.sollstellung(MAI)
        juni = self.sollstellung(JUNI)
        lauf = self.simuliere(MAHNDATUM)
        self.zahle('100.00', date(2027, 6, 5))
        with self.assertRaisesMessage(ValidationError, 'neu simulieren'):
            self.freigabe(lauf, abgewaehlte_posten_ids=[str(juni.id)])

    def test_abwahl_aller_posten_macht_den_vertrag_zum_abgewaehlten(self):
        mai = self.sollstellung(MAI)
        lauf = self.freigabe(self.simuliere(MAHNDATUM), abgewaehlte_posten_ids=[str(mai.id)])
        self.assertTrue(lauf.vorschlag['vertraege'][0]['abgewaehlt'])
        erg = miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assertEqual((erg['ok'], erg['abgewaehlt']), (0, 1))
        self.assertEqual(Mahnung.objects.count(), 0)

    def test_simulationsergebnis_hat_weg_format(self):
        self.sollstellung(JUNI)
        erg = miet_mahnwesen.simulationsergebnis(self.simuliere(MAHNDATUM))
        self.assertEqual((erg['anzahl'], erg['gesamt_gebuehren'], erg['gesamt_zinsen'], erg['stichtag'], erg['quelle']),
                         (1, 2.5, 4.02, '2027-06-14', 'miete'))
        self.assertEqual(erg['mahnungen'][0]['zahlungsfrist_tage'], 14)
        self.assertEqual(erg['fehler'], [])


# ---------------------------------------------------------------------------
# T17: Pruefsumme / Aenderung seit Freigabe
# ---------------------------------------------------------------------------

class T17PruefsummeTest(MlMixin, NfSollBasis):

    def test_zahlung_zwischen_freigabe_und_ausfuehrung_vertrag_uebersprungen(self):
        mv2 = self.zweiter_vertrag()
        self.sollstellung(JUNI)
        self.sollstellung(JUNI, mv=mv2)
        lauf = self.freigabe(self.simuliere(MAHNDATUM))
        self.zahle('100.00', date(2027, 6, 12))                   # nur Vertrag 1 aendert sich
        vorher = Mahnung.objects.count()
        erg = miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assertEqual((erg['ok'], erg['uebersprungen'], erg['fehler']), (1, 1, 0))
        uebersprungen = [p for p in erg['protokoll'] if p['status'] == 'uebersprungen']
        self.assertEqual(len(uebersprungen), 1)
        self.assertEqual(uebersprungen[0]['personenkonto_id'], str(self.mv.personenkonto.id))
        self.assertIn('neu simulieren', uebersprungen[0]['text'])
        self.assertEqual(Mahnung.objects.count(), vorher + 1)
        self.assertEqual(Mahnung.objects.get().personenkonto_id, mv2.personenkonto.id)
        self.assertFalse(MietSollstellung.objects.filter(mietvertrag=self.mv).exclude(typ='miete').exists())
        lauf.refresh_from_db()
        self.assertEqual((lauf.status, lauf.anzahl_mahnungen), ('ausgefuehrt', 1))
        self.assertEqual(lauf.protokoll, erg['protokoll'])

    def test_vollstaendige_zahlung_kein_mahnanlass_mehr(self):
        self.sollstellung(JUNI)
        lauf = self.freigabe(self.simuliere(MAHNDATUM))
        self.zahle('1428.00', date(2027, 6, 12))
        erg = miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assertEqual((erg['ok'], erg['uebersprungen']), (0, 1))
        self.assertEqual(Mahnung.objects.count(), 0)

    def test_aenderung_der_zinsen_oder_gebuehr_seit_freigabe_wird_nicht_still_angepasst(self):
        self.sollstellung(JUNI)
        lauf = self.freigabe(self.simuliere(MAHNDATUM))
        self.konfig.mahngebuehr = D('3.00')
        self.konfig.save()
        erg = miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assertEqual((erg['ok'], erg['uebersprungen']), (0, 1))

    def test_pruefsumme_ist_sha256_ueber_ref_betrag_stufe_sortiert(self):
        self.sollstellung(MAI)
        self.sollstellung(JUNI)
        k = self.kandidat(MAHNDATUM)
        zeilen = sorted(f'{p.ref_id}|{p.betrag_offen:.2f}|{p.mahnstufe}' for p in k.posten)
        import hashlib
        self.assertEqual(k.pruefsumme, hashlib.sha256('\n'.join(zeilen).encode()).hexdigest())
        self.assertEqual(len(k.pruefsumme), 64)
        self.assertEqual(berechne_pruefsumme(reversed(k.posten)), k.pruefsumme)


# ---------------------------------------------------------------------------
# T18 / T19: Dublettenschutz, Status
# ---------------------------------------------------------------------------

class T18DublettenschutzTest(MlMixin, NfSollBasis):

    def test_doppelt_ausfuehren_wirft_und_aendert_nichts(self):
        self.sollstellung(JUNI)
        lauf, _ = self.mahne(MAHNDATUM)
        vorher = self.zustand()
        with self.assertRaisesMessage(ValidationError, 'bereits ausgeführt'):
            miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assertEqual(self.zustand(), vorher)

    def test_zweiter_offener_lauf_fuer_dasselbe_konto_abgelehnt(self):
        self.sollstellung(JUNI)
        erster = self.simuliere(MAHNDATUM)
        with self.assertRaisesMessage(ValidationError, 'bereits ein offener Mahnlauf'):
            self.simuliere(MAHNDATUM)
        self.freigabe(erster)                                      # auch freigegeben blockiert
        with self.assertRaisesMessage(ValidationError, 'bereits ein offener Mahnlauf'):
            self.simuliere(MAHNDATUM)
        self.assertEqual(Mahnlauf.objects.filter(quelle='miete').count(), 1)

    def test_nach_verwerfen_ist_neuer_lauf_moeglich(self):
        self.sollstellung(JUNI)
        erster = self.simuliere(MAHNDATUM)
        verworfen = miet_mahnwesen.verwirf(erster, self.user, 'Zahlung erwartet')
        self.assertEqual(verworfen.status, 'verworfen')
        self.assertEqual(self.simuliere(MAHNDATUM).status, 'simulation')
        with self.assertRaisesMessage(ValidationError, 'Nur offene Mahnläufe'):
            miet_mahnwesen.verwirf(verworfen, self.user)

    def test_abgewaehltes_konto_blockiert_keinen_neuen_lauf(self):
        self.sollstellung(JUNI)
        self.freigabe(self.simuliere(MAHNDATUM), abgewaehlte_personenkonto_ids=[str(self.mv.personenkonto.id)])
        self.assertEqual(self.simuliere(MAHNDATUM).status, 'simulation')

    def test_nach_ausfuehrung_wieder_simulierbar(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        self.assertEqual(self.simuliere(date(2027, 6, 29)).vorschlag['vertraege'][0]['mahnstufe'], 2)

    def test_unique_posten_je_hauptforderung_und_stufe_hart(self):
        juni = self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        m1 = Mahnung.objects.get()
        andere = Mahnung.objects.create(
            lauf=Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.user, quelle='miete', stichtag=MAHNDATUM),
            personenkonto=self.mv.personenkonto, mahnstufe=1, offene_posten_summe=D('1.00'), mahndatum=MAHNDATUM,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            MahnungMietPosten.objects.create(mahnung=andere, miet_sollstellung=juni, mahnstufe=1,
                                             betrag_offen_snapshot=D('1.00'))
        # derselbe Satz mit anderer Stufe ist kein Duplikat
        MahnungMietPosten.objects.create(mahnung=andere, miet_sollstellung=juni, mahnstufe=2, betrag_offen_snapshot=D('1.00'))
        self.assertEqual(m1.miet_posten.count(), 1)

    def test_unique_mahnung_je_lauf_und_konto_nur_fuer_miete(self):
        self.sollstellung(JUNI)
        lauf, _ = self.mahne(MAHNDATUM)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Mahnung.objects.create(lauf=lauf, personenkonto=self.mv.personenkonto, mahnstufe=2,
                                   offene_posten_summe=D('1.00'), mahndatum=MAHNDATUM)
        # WEG-Mahnungen (mahndatum leer) bleiben davon unberuehrt
        weg_lauf = Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.user)
        for _ in range(2):
            Mahnung.objects.create(lauf=weg_lauf, personenkonto=self.mv.personenkonto, mahnstufe=1,
                                   offene_posten_summe=D('1.00'))

    def test_unique_nebenforderung_je_mahnung_und_typ_hart(self):
        from apps.buchhaltung.services.miet_sollstellung_service import lege_nebenforderung_an
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        m = Mahnung.objects.get()
        with self.assertRaises((IntegrityError, ValidationError)), transaction.atomic():
            lege_nebenforderung_an(self.mv, 'mahngebuehr', D('2.50'), MAHNDATUM, self.user, mahnung=m)
        self.assertEqual(MietSollstellung.objects.filter(typ='mahngebuehr', mahnung=m).count(), 1)

    def test_mahnlauf_check_miete_braucht_stichtag(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.user, quelle='miete')


class T19StatusTest(MlMixin, NfSollBasis):

    def test_ausfuehrung_aus_simulation_abgelehnt(self):
        self.sollstellung(JUNI)
        lauf = self.simuliere(MAHNDATUM)
        vorher = self.zustand()
        with self.assertRaisesMessage(ValidationError, 'nur freigegebene Läufe'):
            miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assertEqual(self.zustand(), vorher)
        lauf.refresh_from_db()
        self.assertEqual(lauf.status, 'simulation')

    def test_ausfuehrung_aus_verworfen_abgelehnt(self):
        self.sollstellung(JUNI)
        lauf = miet_mahnwesen.verwirf(self.simuliere(MAHNDATUM), self.user)
        with self.assertRaisesMessage(ValidationError, 'nur freigegebene Läufe'):
            miet_mahnwesen.fuehre_aus(lauf, self.user)

    def test_weg_lauf_wird_vom_miet_service_abgelehnt(self):
        weg = Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.user, status='freigegeben')
        with self.assertRaisesMessage(ValidationError, 'kein Miet-Mahnlauf'):
            miet_mahnwesen.fuehre_aus(weg, self.user)
        with self.assertRaisesMessage(ValidationError, 'kein Miet-Mahnlauf'):
            miet_mahnwesen.gebe_frei(weg, self.user)


# ---------------------------------------------------------------------------
# Fehler je Vertrag ohne Teilzustand, Rest des Laufs laeuft
# ---------------------------------------------------------------------------

class FehlerJeVertragTest(MlMixin, NfSollBasis):

    def test_fehlendes_bundesland_ist_fehlereintrag_nicht_abbruch(self):
        self.sollstellung(JUNI)
        self.objekt.bundesland = ''
        self.objekt.save(update_fields=['bundesland'])
        lauf = self.simuliere(MAHNDATUM)
        self.assertEqual(lauf.vorschlag['vertraege'], [])
        (f,) = lauf.vorschlag['fehler']
        self.assertEqual(f['personenkonto_id'], str(self.mv.personenkonto.id))
        self.assertIn('Bundesland', f['fehler'])

    def test_fehlender_basiszins_und_schuldner_typ_sind_fehlereintraege(self):
        mv2 = self.zweiter_vertrag()
        self.sollstellung(JUNI)
        self.sollstellung(JUNI, mv=mv2)
        Mietvertrag.objects.filter(pk=mv2.pk).update(schuldner_typ=None)
        plan = self.plan(MAHNDATUM)
        self.assertEqual(len(plan.kandidaten), 1)
        self.assertEqual([(f['mietvertrag_id']) for f in plan.fehler], [str(mv2.pk)])
        self.assertIn('Schuldnertyp', plan.fehler[0]['fehler'])
        Basiszinssatz.objects.filter(gueltig_ab=date(2027, 1, 1)).delete()
        plan = self.plan(MAHNDATUM)
        self.assertEqual(len(plan.kandidaten), 0)
        self.assertEqual(len(plan.fehler), 2)
        self.assertTrue(any('Basiszinssatz' in f['fehler'] for f in plan.fehler))

    def test_fehler_bei_ausfuehrung_rollt_nur_diesen_vertrag_zurueck(self):
        mv2 = self.zweiter_vertrag()
        self.sollstellung(JUNI)
        juni2 = self.sollstellung(JUNI, mv=mv2)
        lauf = self.freigabe(self.simuliere(MAHNDATUM))
        echt = miet_mahnwesen.ss_service.lege_nebenforderung_an

        def lege(mietvertrag, typ, *args, **kw):
            if mietvertrag.pk == mv2.pk and typ == 'verzugszinsen':
                raise ValidationError('Konto fehlt')
            return echt(mietvertrag, typ, *args, **kw)

        with mock.patch.object(miet_mahnwesen.ss_service, 'lege_nebenforderung_an', side_effect=lege):
            erg = miet_mahnwesen.fuehre_aus(lauf, self.user)
        # mv2: Mahnung, Posten und Gebuehr (alle VOR dem Fehler) sind zurueckgerollt
        self.assertEqual((erg['ok'], erg['fehler']), (1, 1))
        self.assertEqual(Mahnung.objects.filter(personenkonto=mv2.personenkonto).count(), 0)
        self.assertEqual(MahnungMietPosten.objects.filter(miet_sollstellung=juni2).count(), 0)
        self.assertFalse(MietSollstellung.objects.filter(mietvertrag=mv2).exclude(typ='miete').exists())
        juni2.refresh_from_db()
        self.assertEqual((juni2.mahnstufe, juni2.letzte_mahnung_am), (0, None))
        fehler = [p for p in erg['protokoll'] if p['status'] == 'fehler']
        self.assertEqual([p['personenkonto_id'] for p in fehler], [str(mv2.personenkonto.id)])
        self.assertIn('Konto fehlt', fehler[0]['text'])
        # Vertrag 1 vollstaendig gemahnt
        self.assertEqual(Mahnung.objects.get().personenkonto_id, self.mv.personenkonto.id)
        self.assertEqual(MietSollstellung.objects.filter(mietvertrag=self.mv).exclude(typ='miete').count(), 2)

    def test_schuldner_typ_fehlt_nach_freigabe_fehlerprotokoll_ohne_teilzustand(self):
        mv2 = self.zweiter_vertrag()
        self.sollstellung(JUNI)
        self.sollstellung(JUNI, mv=mv2)
        lauf = self.freigabe(self.simuliere(MAHNDATUM))
        Mietvertrag.objects.filter(pk=mv2.pk).update(schuldner_typ=None)
        erg = miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assertEqual((erg['ok'], erg['fehler']), (1, 1))
        self.assertEqual(Mahnung.objects.count(), 1)
        self.assertFalse(MietSollstellung.objects.filter(mietvertrag=mv2).exclude(typ='miete').exists())

    def test_fehlendes_ertragskonto_fehlerprotokoll_ohne_teilzustand(self):
        self.sollstellung(JUNI)
        lauf = self.freigabe(self.simuliere(MAHNDATUM))
        from apps.konten.models import Konto
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='41940').delete()
        erg = miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assertEqual((erg['ok'], erg['fehler']), (0, 1))
        self.assertEqual(Mahnung.objects.count(), 0)
        self.assertEqual(MahnungMietPosten.objects.count(), 0)


# ---------------------------------------------------------------------------
# Aufruf der Korrespondenz (4d-5; Inhalt: korrespondenz/tests/test_miet_mahnung_schreiben.py)
# ---------------------------------------------------------------------------

class SchreibenHookTest(MlMixin, NfSollBasis):

    def test_hook_wird_je_mahnung_aufgerufen_und_lauf_funktioniert_ohne_schreiben(self):
        self.sollstellung(JUNI)
        with mock.patch.object(miet_mahnwesen, '_erzeuge_schreiben') as hook:
            self.mahne(MAHNDATUM)
        hook.assert_called_once()
        mahnung, user, posten = hook.call_args.args
        self.assertEqual((mahnung, user), (Mahnung.objects.get(), self.user))
        self.assertEqual(sum(p.betrag_offen for p in posten), mahnung.offene_posten_summe)

    def test_blockade_im_hook_rollt_den_ganzen_lauf_zurueck(self):
        self.sollstellung(JUNI)
        lauf = self.freigabe(self.simuliere(MAHNDATUM))
        vorher = self.zustand()
        with mock.patch.object(miet_mahnwesen, '_erzeuge_schreiben', side_effect=ValueError('Vorlage fehlt')):
            with self.assertRaisesMessage(ValueError, 'Vorlage fehlt'):
                miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assertEqual(self.zustand(), vorher)
        lauf.refresh_from_db()
        self.assertEqual(lauf.status, 'freigegeben')


# ---------------------------------------------------------------------------
# T20: Storno einer Mahnung
# ---------------------------------------------------------------------------

class T20StornoTest(MlMixin, NfSollBasis):

    def test_storno_gegenbuchungen_caches_zinszeilen_und_neue_zinsen(self):
        juni = self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        m = Mahnung.objects.get()
        gebuehr, zins = self.nebenforderung(m, 'mahngebuehr'), self.nebenforderung(m, 'verzugszinsen')
        saldo_vorher = self.saldo()

        ergebnis = miet_mahnwesen.storniere_miet_mahnung(m, 'Irrtum', self.user)
        self.assertIsNotNone(ergebnis.storniert_am)
        m.refresh_from_db()
        self.assertEqual((m.storniert_von_id, m.storniert_grund), (self.user.id, 'Irrtum'))
        gebuehr.refresh_from_db()
        zins.refresh_from_db()
        self.assertEqual((gebuehr.status, zins.status), ('storniert', 'storniert'))
        (gg,), (gz,) = self.buchungen(gebuehr, storno=True), self.buchungen(zins, storno=True)
        self.assertEqual((gg.soll_konto.kontonummer, gg.haben_konto, gg.betrag, gg.buchungsart.nr, gg.steuer_kz),
                         ('41940', None, D('2.50'), '098', 'nicht_steuerbar'))
        self.assertEqual((gz.soll_konto.kontonummer, gz.haben_konto, gz.betrag), ('49800', None, D('4.02')))
        self.assertEqual(self.saldo(), saldo_vorher + D('6.52'))
        # Originalbuchungen bleiben, nichts geloescht
        self.assertEqual(len(self.buchungen(gebuehr)), 1)
        self.assertEqual((MahnungMietPosten.objects.count(), MietVerzugszins.objects.count()), (1, 1))
        self.assertIsNotNone(MahnungMietPosten.objects.get().storniert_am)
        self.assertIsNotNone(MietVerzugszins.objects.get().storniert_am)
        juni.refresh_from_db()
        self.assertEqual((juni.mahnstufe, juni.letzte_mahnung_am), (0, None))

        # Zinsen und Stufe 1 beim naechsten Lauf wieder komplett neu
        k = self.kandidat(MAHNDATUM)
        self.assertEqual((k.naechste_stufe, k.zinsen, k.gebuehr, k.nebenforderung_offen), (1, D('4.02'), D('2.50'), D('0.00')))
        self.mahne(MAHNDATUM)
        self.assertEqual(Mahnung.objects.filter(storniert_am__isnull=True).count(), 1)
        self.assertEqual(Mahnung.objects.count(), 2)
        juni.refresh_from_db()
        self.assertEqual((juni.mahnstufe, juni.letzte_mahnung_am), (1, MAHNDATUM))

    def test_storno_stufe_2_setzt_caches_auf_stufe_1_zurueck(self):
        juni = self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        self.zahle('1000.00', ZAHLTAG)
        juli = self.sollstellung(JULI)
        self.mahne(MAHN2)
        m2 = Mahnung.objects.get(mahnstufe=2)
        miet_mahnwesen.storniere_miet_mahnung(m2, 'Test', self.user)
        juni.refresh_from_db()
        juli.refresh_from_db()
        self.assertEqual((juni.mahnstufe, juni.letzte_mahnung_am), (1, MAHNDATUM))
        self.assertEqual((juli.mahnstufe, juli.letzte_mahnung_am), (0, None))
        # Zinsen: Juni-Stufe-1-Zeile aktiv (4,02), die der Stufe 2 storniert -> naechster Lauf kumuliert neu
        k = self.kandidat(MAHN2)
        self.assertEqual((k.naechste_stufe, k.zinsen), (2, D('7.88')))

    def test_storno_bei_bezahlter_gebuehr_abgelehnt_und_unveraendert(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        m = Mahnung.objects.get()
        self.zahle('2.50', date(2027, 6, 15))                   # § 367: Kosten zuerst -> Gebuehr bezahlt
        vorher = self.zustand()
        with self.assertRaisesMessage(ValidationError, 'Zuordnung'):
            miet_mahnwesen.storniere_miet_mahnung(m, 'x', self.user)
        self.assertEqual(self.zustand(), vorher)
        m.refresh_from_db()
        self.assertIsNone(m.storniert_am)
        self.assertEqual(MahnungMietPosten.objects.get().storniert_am, None)

    def test_storno_bei_bezahlten_zinsen_abgelehnt(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        self.zahle('6.52', date(2027, 6, 15))
        with self.assertRaisesMessage(ValidationError, 'Zuordnung'):
            miet_mahnwesen.storniere_miet_mahnung(Mahnung.objects.get(), 'x', self.user)

    def test_storno_miet_sollstellung_mit_aktiver_mahnung_abgelehnt(self):
        juni = self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        with self.assertRaisesMessage(ValidationError, 'zuerst die Mahnung stornieren'):
            storniere_miet_sollstellung(juni, self.user, 'x')
        juni.refresh_from_db()
        self.assertIsNone(juni.storniert_am)
        miet_mahnwesen.storniere_miet_mahnung(Mahnung.objects.get(), 'Irrtum', self.user)
        storniere_miet_sollstellung(juni, self.user, 'x')          # jetzt moeglich
        juni.refresh_from_db()
        self.assertIsNotNone(juni.storniert_am)

    def test_nur_juengste_mahnung_stornierbar(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        self.mahne(date(2027, 6, 29))
        m1 = Mahnung.objects.get(mahnstufe=1)
        with self.assertRaisesMessage(ValidationError, 'spätere Mahnung'):
            miet_mahnwesen.storniere_miet_mahnung(m1, 'x', self.user)
        miet_mahnwesen.storniere_miet_mahnung(Mahnung.objects.get(mahnstufe=2), 'x', self.user)
        miet_mahnwesen.storniere_miet_mahnung(m1, 'x', self.user)

    def test_grund_pflicht_doppeltes_storno_und_weg_mahnung(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        m = Mahnung.objects.get()
        with self.assertRaisesMessage(ValidationError, 'Grund'):
            miet_mahnwesen.storniere_miet_mahnung(m, '  ', self.user)
        miet_mahnwesen.storniere_miet_mahnung(m, 'x', self.user)
        with self.assertRaisesMessage(ValidationError, 'bereits storniert'):
            miet_mahnwesen.storniere_miet_mahnung(m, 'x', self.user)
        weg = Mahnung.objects.create(
            lauf=Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.user),
            personenkonto=self.mv.personenkonto, mahnstufe=1, offene_posten_summe=D('1.00'),
        )
        with self.assertRaisesMessage(ValidationError, 'keine Miet-Mahnung'):
            miet_mahnwesen.storniere_miet_mahnung(weg, 'x', self.user)

    def test_storno_ruft_hook_auf(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        with mock.patch.object(miet_mahnwesen, '_storniere_schreiben') as hook:
            miet_mahnwesen.storniere_miet_mahnung(Mahnung.objects.get(), 'x', self.user)
        hook.assert_called_once()

    def test_einzelstorno_der_nebenforderung_bleibt_gesperrt(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        with self.assertRaises(ValidationError):
            storniere_miet_sollstellung(MietSollstellung.objects.get(typ='mahngebuehr'), self.user, 'x')


# ---------------------------------------------------------------------------
# T24: Gate
# ---------------------------------------------------------------------------

class T24GateTest(MlMixin, NfSollBasis):

    def test_gate_aus_simuliere_freigabe_ausfuehrung_abgelehnt(self):
        self.sollstellung(JUNI)
        lauf = self.simuliere(MAHNDATUM)
        with override_settings(MIET_MAHNWESEN_AKTIV=False):
            with self.assertRaisesMessage(ValidationError, 'MIET_MAHNWESEN_AKTIV'):
                self.simuliere(MAHNDATUM)
            with self.assertRaisesMessage(ValidationError, 'nicht freigeschaltet'):
                self.freigabe(lauf)
            with self.assertRaisesMessage(ValidationError, 'nicht freigeschaltet'):
                miet_mahnwesen.fuehre_aus(lauf, self.user)
        lauf.refresh_from_db()
        self.assertEqual(lauf.status, 'simulation')

    def test_gate_default_ist_aus(self):
        from django.conf import settings
        with override_settings():
            del settings.MIET_MAHNWESEN_AKTIV
            self.assertFalse(miet_mahnwesen.ist_aktiv())

    def test_storno_und_verwerfen_bleiben_ohne_gate_moeglich(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        lauf = self.simuliere(date(2027, 6, 29))
        with override_settings(MIET_MAHNWESEN_AKTIV=False):
            miet_mahnwesen.verwirf(lauf, self.user)
            miet_mahnwesen.storniere_miet_mahnung(Mahnung.objects.get(), 'x', self.user)


# ---------------------------------------------------------------------------
# Schnittstelle (Protokoll, Staffel)
# ---------------------------------------------------------------------------

class SchnittstelleTest(MlMixin, NfSollBasis):

    def test_miet_quelle_erfuellt_protokoll_und_liefert_datenklassen(self):
        self.sollstellung(JUNI)
        quelle: MahnQuelle = miet_mahnwesen.MietMahnQuelle()
        (k,) = quelle.kandidaten(self.objekt, MAHNDATUM)
        self.assertIsInstance(k, MahnKandidat)
        self.assertEqual((k.personenkonto_id, k.mietvertrag_id, k.empfaenger), (
            self.mv.personenkonto.id, self.mv.id, self.mv.mieter.name))
        p = k.posten[0]
        self.assertEqual((p.quelle, p.art, p.bezeichnung, p.faellig_am, p.verzug_ab, p.betrag_ursprung, p.betrag_offen, p.mahnstufe),
                         ('miete', 'hauptforderung', 'Miete 06/2027', JUNI, date(2027, 6, 4), D('1428.00'), D('1428.00'), 0))
        with self.assertRaises(Exception):
            k.gebuehr = D('1')                                          # frozen

    def test_kandidaten_liest_nur_und_schreibt_nichts(self):
        self.sollstellung(JUNI)
        vorher = self.zustand(), Mahnlauf.objects.count()
        miet_mahnwesen.kandidaten(self.objekt, MAHNDATUM)
        self.assertEqual((self.zustand(), Mahnlauf.objects.count()), vorher)

    def test_fristen_identisch_zur_weg_staffel(self):
        for stufe, eintrag in MIET_MAHNSTUFEN.items():
            self.assertEqual(eintrag['frist'], mahnwesen.zahlungsfrist_tage(stufe))
        self.assertEqual(MIET_MAHNSTUFEN[1]['karenz_tage'], 7)

    def test_bezeichnung_nebenforderungen_in_posten(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        k = self.kandidat(date(2027, 6, 29))
        namen = sorted(p.bezeichnung for p in k.posten if p.art != 'hauptforderung')
        self.assertEqual(namen, ['Mahngebühr 1. Mahnung 14.06.2027', 'Verzugszinsen 14.06.2027'])

    def test_mieterkonto_taucht_nur_mit_aktivem_konto_auf(self):
        self.sollstellung(JUNI)
        from apps.konten.models import Personenkonto
        Personenkonto.objects.filter(pk=self.mv.personenkonto.pk).update(status='archiviert')
        self.assertIsNone(self.kandidat(MAHNDATUM))
