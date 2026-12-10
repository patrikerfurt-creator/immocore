"""Stufe 4d-3: Verzugszinsen des Mieters (Design 4d, Abschnitte 3, 7 und 8; Tests T11-T14).

Zahlenbasis wie 4a: Gewerbe 19 %, brutto 1428 (Pos. 016 = 238, Pos. 015 = 1190); Mieter unternehmer, Vermieter
unternehmer (Aufschlag 9); FIKTIVE Basiszinssaetze 1,27 % ab 01.01.2027 und 1,52 % ab 01.07.2027; Bundesland BY.
Erwartungswerte sind unabhaengig vom Service mit Decimal gerechnet: B * (b + a) * t / 36500, Z_kum ROUND_HALF_UP.
"""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import Basiszinssatz, Buchung, MietSollstellung, MietVerzugszins
from apps.buchhaltung.services.basiszins_service import BasiszinsFehlt
from apps.buchhaltung.services.miet_verzugszins_service import (
    HINWEIS_BAGATELLE, HINWEIS_ZINS_NEGATIV, berechne_verzugszinsen_vertrag, schreibe_verzugszinsen,
    storniere_verzugszinsen,
)
from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung, verrechne_guthaben
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import JUNI, MAHNDATUM, NfIstBasis, NfMixin, NfSollBasis
from apps.buchhaltung.tests.miet_zahlung_hilfen import SteuerfreiIstBasis
from apps.buchhaltung.services.werktage import BundeslandFehlt
from apps.personen.models import Mietvertrag

JULI = date(2027, 7, 1)
MAHN2 = date(2027, 7, 12)
ZAHLTAG = date(2027, 6, 21)


def z(betrag, satz, tage) -> Decimal:
    """Zinsanteil eines Segments exakt: B * satz * t / (100 * 365)."""
    return Decimal(betrag) * Decimal(satz) * tage / Decimal(36500)


def cent(x: Decimal) -> Decimal:
    return x.quantize(Decimal('0.01'), ROUND_HALF_UP)


class VzMixin:
    """Bundesland BY, Vermieter Unternehmer, Mieter Unternehmer, fiktive Basiszinsen."""
    SCHULDNER = 'unternehmer'

    def setUp(self):
        super().setUp()
        self.objekt.bundesland = 'BY'
        self.objekt.vermieter_unternehmer = True
        self.objekt.save(update_fields=['bundesland', 'vermieter_unternehmer'])
        self.mv.schuldner_typ = self.SCHULDNER
        self.mv.save(update_fields=['schuldner_typ'])
        Basiszinssatz.objects.create(gueltig_ab=date(2027, 1, 1), satz=D('1.27'), quelle='FIKTIV Test')
        Basiszinssatz.objects.create(gueltig_ab=date(2027, 7, 1), satz=D('1.52'), quelle='FIKTIV Test')

    def rechne(self, stichtag, mv=None):
        """Berechnung mit frisch geladenem Vertrag (kein veralteter Objekt-Cache)."""
        mv = Mietvertrag.objects.get(pk=(mv or self.mv).pk)
        return berechne_verzugszinsen_vertrag(mv, stichtag)

    def zeile(self, ergebnis, ss):
        treffer = [x for x in ergebnis.zeilen if x.haupt_sollstellung_id == ss.id]
        self.assertEqual(len(treffer), 1)
        return treffer[0]

    def mahne_stufe_1(self):
        """Schritt 1 des Zahlenbeispiels: Gebuehr 2,50 + Zinsen 4,02 am 14.06.2027 (Zinsen aus der Berechnung)."""
        mahnung = self.neue_mahnung(stufe=1)
        self.gebuehr_ss = self.gebuehr(mahnung=mahnung)
        ergebnis = self.rechne(MAHNDATUM)
        self.zins_ss = schreibe_verzugszinsen(mahnung, ergebnis, self.user)
        return ergebnis


class _Beispiel(VzMixin):
    """Zahlenbeispiel Schritt 1 + 2 + Juli-Sollstellung (ohne Mahnung 2)."""

    def setUp(self):
        super().setUp()
        self.juni = self.sollstellung(JUNI)
        self.mahne_stufe_1()
        self.zahlung = self.zahle('1000.00', ZAHLTAG)
        self.juli = self.sollstellung(JULI)


# ---------------------------------------------------------------------------
# T11 / T12
# ---------------------------------------------------------------------------

class T11Test(VzMixin, NfSollBasis):

    def test_t11_mahnung_1_stichtag_14_06(self):
        juni = self.sollstellung(JUNI)
        e = self.rechne(MAHNDATUM)
        self.assertEqual(z(1428, '10.27', 10), Decimal('4.017961643835616438356164384'))
        zeile = self.zeile(e, juni)
        self.assertEqual(zeile.verzug_ab, date(2027, 6, 4))
        self.assertEqual(zeile.zins_exakt.quantize(Decimal('0.000001')), D('4.017962'))
        self.assertEqual(len(zeile.segmente), 1)
        s = zeile.segmente[0]
        self.assertEqual((s.von, s.bis, s.rest, s.basiszins, s.satz, s.tage),
                         (date(2027, 6, 4), date(2027, 6, 14), D('1428.00'), D('1.27'), D('10.27'), 10))
        self.assertEqual((zeile.zins_kumuliert, zeile.bereits_erhoben, zeile.betrag), (D('4.02'), D('0.00'), D('4.02')))
        self.assertEqual((e.gesamt_neu, e.erhebbar, e.zu_erheben, e.hinweise, e.aufschlag),
                         (D('4.02'), True, D('4.02'), (), D('9.00')))

    def test_t11_nach_schreiben_ist_derselbe_stichtag_erledigt(self):
        juni = self.sollstellung(JUNI)
        self.mahne_stufe_1()
        zeile = self.zeile(self.rechne(MAHNDATUM), juni)
        self.assertEqual((zeile.zins_kumuliert, zeile.bereits_erhoben, zeile.betrag), (D('4.02'), D('4.02'), D('0.00')))
        self.assertEqual(self.zins_ss.summe_brutto, D('4.02'))


class T12Test(_Beispiel, NfIstBasis):

    def test_t12_mahnung_2_stichtag_12_07_kumulativ(self):
        e = self.rechne(MAHN2)
        self.assertEqual(e.aufschlag, D('9.00'))
        juni, juli = self.zeile(e, self.juni), self.zeile(e, self.juli)
        # Juni: 3 Segmente
        erwartet = [
            (date(2027, 6, 4), date(2027, 6, 21), D('1428.00'), D('1.27'), D('10.27'), 17, z(1428, '10.27', 17)),
            (date(2027, 6, 21), date(2027, 7, 1), D('434.52'), D('1.27'), D('10.27'), 10, z('434.52', '10.27', 10)),
            (date(2027, 7, 1), date(2027, 7, 12), D('434.52'), D('1.52'), D('10.52'), 11, z('434.52', '10.52', 11)),
        ]
        ist = [(s.von, s.bis, s.rest, s.basiszins, s.satz, s.tage, s.zins_exakt) for s in juni.segmente]
        self.assertEqual(ist, erwartet)
        self.assertEqual(cent(juni.segmente[0].zins_exakt), D('6.83'))
        self.assertEqual(juni.segmente[0].zins_exakt.quantize(Decimal('0.000001')), D('6.830535'))
        self.assertEqual(juni.segmente[1].zins_exakt.quantize(Decimal('0.000001')), D('1.222608'))
        self.assertEqual(juni.segmente[2].zins_exakt.quantize(Decimal('0.000001')), D('1.377607'))
        self.assertEqual((juni.zins_kumuliert, juni.bereits_erhoben, juni.betrag), (D('9.43'), D('4.02'), D('5.41')))
        # Juli: verzug_ab 06.07., 6 Tage zu 10,52 %
        self.assertEqual(juli.verzug_ab, date(2027, 7, 6))
        self.assertEqual(len(juli.segmente), 1)
        s = juli.segmente[0]
        self.assertEqual((s.von, s.bis, s.rest, s.satz, s.tage), (date(2027, 7, 6), MAHN2, D('1428.00'), D('10.52'), 6))
        self.assertEqual(s.zins_exakt.quantize(Decimal('0.000001')), D('2.469462'))
        self.assertEqual((juli.zins_kumuliert, juli.bereits_erhoben, juli.betrag), (D('2.47'), D('0.00'), D('2.47')))
        # Summe
        self.assertEqual((e.gesamt_neu, e.erhebbar, e.zu_erheben, e.hinweise), (D('7.88'), True, D('7.88'), ()))
        self.assertEqual(len(e.zeilen), 2)

    def test_t12_keine_zinsen_auf_nebenforderungen(self):
        e = self.rechne(MAHN2)
        ids = {x.haupt_sollstellung_id for x in e.zeilen}
        self.assertEqual(ids, {self.juni.id, self.juli.id})
        self.assertNotIn(self.gebuehr_ss.id, ids)
        self.assertNotIn(self.zins_ss.id, ids)

    def test_berechnung_schreibt_nichts(self):
        vorher = (MietSollstellung.objects.count(), MietVerzugszins.objects.count(), Buchung.objects.count())
        self.rechne(MAHN2)
        nachher = (MietSollstellung.objects.count(), MietVerzugszins.objects.count(), Buchung.objects.count())
        self.assertEqual(vorher, nachher)

    def test_schreibe_verzugszinsen_mahnung_2(self):
        e = self.rechne(MAHN2)
        mahnung = self.neue_mahnung(stufe=2)
        zins = schreibe_verzugszinsen(mahnung, e, self.user)
        self.assertEqual((zins.typ, zins.summe_brutto, zins.faellig_am, zins.mahnung_id),
                         ('verzugszinsen', D('7.88'), MAHN2, mahnung.id))
        zeilen = {x.haupt_sollstellung_id: x for x in MietVerzugszins.objects.filter(zins_sollstellung=zins)}
        self.assertEqual(set(zeilen), {self.juni.id, self.juli.id})
        j = zeilen[self.juni.id]
        self.assertEqual((j.berechnet_bis, j.aufschlag, j.zins_kumuliert, j.betrag, j.storniert_am),
                         (MAHN2, D('9.00'), D('9.43'), D('5.41'), None))
        self.assertEqual(j.segmente[0], {
            'von': '2027-06-04', 'bis': '2027-06-21', 'rest': '1428.00', 'basiszins': '1.27', 'satz': '10.27',
            'tage': 17, 'zins_exakt': '6.830535',
        })
        self.assertEqual(len(j.segmente), 3)
        self.assertEqual(zeilen[self.juli.id].zins_kumuliert, D('2.47'))
        # Zeilen summieren zur Forderung
        self.assertEqual(sum(x.betrag for x in zeilen.values()), zins.summe_brutto)
        # Folgeberechnung am selben Stichtag: nichts mehr neu
        e2 = self.rechne(MAHN2)
        self.assertEqual((e2.gesamt_neu, e2.erhebbar), (D('0.00'), False))

    def test_ist_methode_keine_buchung_bei_entstehung(self):
        e = self.rechne(MAHN2)
        zins = schreibe_verzugszinsen(self.neue_mahnung(stufe=2), e, self.user)
        self.assertEqual(zins.buchungsmethode, 'ist')
        self.assertFalse(Buchung.objects.filter(miet_sollstellung=zins).exists())


class T12SollTest(_Beispiel, NfSollBasis):

    def test_soll_methode_buchung_pk_an_49800_nicht_steuerbar(self):
        e = self.rechne(MAHN2)
        zins = schreibe_verzugszinsen(self.neue_mahnung(stufe=2), e, self.user)
        buchungen = list(Buchung.objects.filter(miet_sollstellung=zins))
        self.assertEqual(len(buchungen), 1)
        b = buchungen[0]
        self.assertIsNone(b.soll_konto)
        self.assertEqual(b.personenkonto, self.mv.personenkonto)
        self.assertEqual((b.haben_konto.kontonummer, b.betrag, b.buchungsart.nr, b.steuer_kz, b.ust_satz, b.belegnr),
                         ('49800', D('7.88'), '024', 'nicht_steuerbar', None, zins.opos_nr))

    def test_t12_werte_unabhaengig_von_buchungsmethode(self):
        e = self.rechne(MAHN2)
        self.assertEqual((e.gesamt_neu, [x.betrag for x in e.zeilen]), (D('7.88'), [D('5.41'), D('2.47')]))


# ---------------------------------------------------------------------------
# T13: rueckdatierte Zahlung -> negativ
# ---------------------------------------------------------------------------

class T13Test(VzMixin, NfSollBasis):

    def test_rueckdatierte_zahlung_nach_zinserhebung_negativ_null_hinweis(self):
        juni = self.sollstellung(JUNI)
        self.mahne_stufe_1()                                        # 4,02 erhoben
        # Zahlung nachgetragen, gebucht auf die Miete, Zahlungsdatum 05.06.2027 (vor der Zinserhebung)
        self.zahle('1428.00', date(2027, 6, 5), sollstellungs_ids=[juni.id])
        zinsen_vorher = MietSollstellung.objects.filter(typ='verzugszinsen').count()
        saldo_vorher = self.saldo()
        e = self.rechne(date(2027, 6, 21))
        zeile = self.zeile(e, juni)
        self.assertEqual(zeile.zins_exakt, z(1428, '10.27', 1))
        self.assertEqual((zeile.zins_kumuliert, zeile.bereits_erhoben, zeile.neu_rechnerisch, zeile.betrag),
                         (D('0.40'), D('4.02'), D('-3.62'), D('0.00')))
        self.assertEqual((e.gesamt_neu, e.erhebbar, e.zu_erheben), (D('0.00'), False, D('0.00')))
        self.assertIn(HINWEIS_ZINS_NEGATIV, e.hinweise)
        # keine Gutschrift, nichts geschrieben
        self.assertIsNone(schreibe_verzugszinsen(self.neue_mahnung(stufe=2), e, self.user))
        self.assertEqual(MietSollstellung.objects.filter(typ='verzugszinsen').count(), zinsen_vorher)
        self.assertEqual(self.saldo(), saldo_vorher)
        self.assertEqual(MietVerzugszins.objects.filter(storniert_am__isnull=True).count(), 1)

    def test_negative_zeile_mindert_nicht_die_positive_summe(self):
        juni = self.sollstellung(JUNI)
        self.mahne_stufe_1()
        self.zahle('1428.00', date(2027, 6, 5), sollstellungs_ids=[juni.id])
        juli = self.sollstellung(JULI)
        e = self.rechne(MAHN2)
        self.assertEqual(self.zeile(e, juni).betrag, D('0.00'))
        self.assertEqual(self.zeile(e, juli).betrag, D('2.47'))
        self.assertEqual(e.gesamt_neu, D('2.47'))                    # kein Verrechnen mit dem negativen Juni
        self.assertEqual(e.hinweise, (HINWEIS_ZINS_NEGATIV,))
        self.assertTrue(e.erhebbar)


# ---------------------------------------------------------------------------
# T14: Bagatelle
# ---------------------------------------------------------------------------

class T14Test(VzMixin, NfSollBasis):

    def test_keine_zinsen_auf_gebuehr_und_zins_sollstellung(self):
        juni = self.sollstellung(JUNI)
        self.zahle('1428.00', date(2027, 6, 3), sollstellungs_ids=[juni.id])    # vor verzug_ab voll bezahlt
        mahnung = self.neue_mahnung()
        gebuehr = self.gebuehr(mahnung=mahnung)
        zins = self.zinsen(mahnung=mahnung)
        e = self.rechne(date(2027, 12, 1))                       # Nebenforderungen ueberfaellig, Haupt bezahlt
        self.assertEqual(e.zeilen, ())
        self.assertEqual((e.gesamt_neu, e.erhebbar, e.hinweise), (D('0.00'), False, ()))
        self.assertEqual(MietSollstellung.objects.filter(pk__in=[gebuehr.pk, zins.pk]).count(), 2)

    def test_bagatelle_nicht_erhoben_und_im_naechsten_lauf_kumuliert(self):
        juni = self.sollstellung(JUNI)
        self.zahle('1276.00', date(2027, 6, 3))                  # Rest 152,00 ab verzug_ab
        e1 = self.rechne(date(2027, 6, 18))
        zeile = self.zeile(e1, juni)
        self.assertEqual(zeile.segmente[0].rest, D('152.00'))
        self.assertEqual((zeile.zins_kumuliert, zeile.betrag), (D('0.60'), D('0.60')))
        self.assertEqual((e1.gesamt_neu, e1.erhebbar, e1.zu_erheben), (D('0.60'), False, D('0.00')))
        self.assertEqual(e1.hinweise, (HINWEIS_BAGATELLE,))
        mahnung = self.neue_mahnung()
        self.assertIsNone(schreibe_verzugszinsen(mahnung, e1, self.user))
        self.assertFalse(MietSollstellung.objects.filter(typ='verzugszinsen').exists())
        self.assertFalse(MietVerzugszins.objects.exists())
        # naechster Lauf: kumuliert (bereits 0), jetzt >= 1,00
        e2 = self.rechne(date(2027, 7, 5))
        erwartet = cent(z(152, '10.27', 27) + z(152, '10.52', 4))
        self.assertEqual(erwartet, D('1.33'))
        zeile2 = self.zeile(e2, juni)
        self.assertEqual((zeile2.zins_kumuliert, zeile2.bereits_erhoben, zeile2.betrag), (D('1.33'), D('0.00'), D('1.33')))
        self.assertEqual((e2.gesamt_neu, e2.erhebbar, e2.hinweise), (D('1.33'), True, ()))
        zins = schreibe_verzugszinsen(self.neue_mahnung(stufe=2), e2, self.user)
        self.assertEqual(zins.summe_brutto, D('1.33'))


# ---------------------------------------------------------------------------
# Sensitivitaet: Stichtag exklusiv, Zahlung tilgt ab D
# ---------------------------------------------------------------------------

class StichtagTest(VzMixin, NfSollBasis):

    def test_stichtag_gleich_verzug_ab_keine_zinsen_ein_tag_spaeter_ein_tag(self):
        juni = self.sollstellung(JUNI)
        self.assertEqual(self.rechne(date(2027, 6, 4)).zeilen, ())
        e = self.rechne(date(2027, 6, 5))
        zeile = self.zeile(e, juni)
        self.assertEqual(zeile.segmente[0].tage, 1)
        self.assertEqual(zeile.zins_exakt, z(1428, '10.27', 1))

    def test_zahlung_am_stichtag_wirkt_noch_nicht_zahlung_am_vortag_schon(self):
        juni = self.sollstellung(JUNI)
        self.zahle('428.00', ZAHLTAG, sollstellungs_ids=[juni.id])
        # Stichtag 21.06.: Tag 21.06. zaehlt nicht mit, die Zahlung wirkt "ab 21.06." -> kein Effekt
        e = self.rechne(ZAHLTAG)
        zeile = self.zeile(e, juni)
        self.assertEqual([(s.von, s.bis, s.rest) for s in zeile.segmente],
                         [(date(2027, 6, 4), ZAHLTAG, D('1428.00'))])
        # Stichtag 22.06.: Tag 21.06. ist bereits zinsfrei auf den Restbetrag
        e = self.rechne(date(2027, 6, 22))
        zeile = self.zeile(e, juni)
        self.assertEqual([(s.von, s.bis, s.rest, s.tage) for s in zeile.segmente],
                         [(date(2027, 6, 4), ZAHLTAG, D('1428.00'), 17), (ZAHLTAG, date(2027, 6, 22), D('1000.00'), 1)])

    def test_mehrere_zahlungen_am_selben_tag_eine_gemeinsame_grenze(self):
        juni = self.sollstellung(JUNI)
        self.zahle('300.00', ZAHLTAG, sollstellungs_ids=[juni.id])
        self.zahle('200.00', ZAHLTAG, sollstellungs_ids=[juni.id])
        e = self.rechne(MAHN2)
        zeile = self.zeile(e, juni)
        self.assertEqual([(s.von, s.bis, s.rest, s.tage) for s in zeile.segmente], [
            (date(2027, 6, 4), ZAHLTAG, D('1428.00'), 17),
            (ZAHLTAG, date(2027, 7, 1), D('928.00'), 10),
            (date(2027, 7, 1), MAHN2, D('928.00'), 11),
        ])
        erwartet = cent(z(1428, '10.27', 17) + z(928, '10.27', 10) + z(928, '10.52', 11))
        self.assertEqual(erwartet, D('12.38'))
        self.assertEqual(zeile.zins_kumuliert, D('12.38'))

    def test_zwei_zahlungen_an_verschiedenen_tagen(self):
        juni = self.sollstellung(JUNI)
        self.zahle('300.00', date(2027, 6, 10), sollstellungs_ids=[juni.id])
        self.zahle('200.00', date(2027, 6, 15), sollstellungs_ids=[juni.id])
        zeile = self.zeile(self.rechne(date(2027, 6, 20)), juni)
        self.assertEqual([(s.von, s.rest, s.tage) for s in zeile.segmente], [
            (date(2027, 6, 4), D('1428.00'), 6), (date(2027, 6, 10), D('1128.00'), 5), (date(2027, 6, 15), D('928.00'), 5),
        ])

    def test_zahlung_vor_verzug_ab_mindert_rest_ab_dem_ersten_tag(self):
        juni = self.sollstellung(JUNI)
        self.zahle('400.00', date(2027, 6, 2), sollstellungs_ids=[juni.id])
        zeile = self.zeile(self.rechne(date(2027, 6, 10)), juni)
        self.assertEqual([(s.von, s.rest) for s in zeile.segmente], [(date(2027, 6, 4), D('1028.00'))])

    def test_stornierte_zahlung_zaehlt_nicht(self):
        juni = self.sollstellung(JUNI)
        zahlung = self.zahle('1000.00', ZAHLTAG, sollstellungs_ids=[juni.id])
        mit = self.zeile(self.rechne(MAHN2), juni).zins_kumuliert
        storniere_miet_zahlung(zahlung, 'Fehlbuchung', self.user)
        ohne = self.zeile(self.rechne(MAHN2), juni)
        self.assertNotEqual(mit, ohne.zins_kumuliert)
        self.assertEqual(ohne.zins_kumuliert, cent(z(1428, '10.27', 27) + z(1428, '10.52', 11)))
        self.assertEqual(len(ohne.segmente), 2)                  # nur die Halbjahresgrenze

    def test_aufgehobene_zuordnung_zaehlt_nicht(self):
        from apps.buchhaltung.services.miet_zahlung_service import hebe_zuordnung_auf
        juni = self.sollstellung(JUNI)
        zahlung = self.zahle('1000.00', ZAHLTAG, sollstellungs_ids=[juni.id])
        hebe_zuordnung_auf(zahlung, 'Umbuchung', self.user)
        zeile = self.zeile(self.rechne(MAHN2), juni)
        self.assertEqual(len(zeile.segmente), 2)
        self.assertEqual(zeile.segmente[0].rest, D('1428.00'))

    def test_guthaben_verrechnung_wirkt_ab_verrechnungsdatum_nicht_ab_zahlungsdatum(self):
        # Zahlung vor der Sollstellung -> Guthaben; Verrechnung am 10.06.2027
        zahlung = self.zahle('1428.00', date(2027, 5, 20))
        juni = self.sollstellung(JUNI)
        verrechne_guthaben(zahlung, self.user, date(2027, 6, 10))
        zeile = self.zeile(self.rechne(date(2027, 6, 20)), juni)
        self.assertEqual([(s.von, s.bis, s.rest, s.tage) for s in zeile.segmente],
                         [(date(2027, 6, 4), date(2027, 6, 10), D('1428.00'), 6)])
        self.assertEqual(zeile.zins_kumuliert, D('2.41'))

    def test_guthaben_verrechnung_verbraucher_ohne_bankarbeitstag_vorverlegung(self):
        self.mv.schuldner_typ = 'verbraucher'
        self.mv.save(update_fields=['schuldner_typ'])
        zahlung = self.zahle('1428.00', date(2027, 5, 20))
        juni = self.sollstellung(JUNI)
        verrechne_guthaben(zahlung, self.user, date(2027, 6, 10))
        zeile = self.zeile(self.rechne(date(2027, 6, 20)), juni)
        self.assertEqual([(s.von, s.bis, s.rest) for s in zeile.segmente],
                         [(date(2027, 6, 4), date(2027, 6, 10), D('1428.00'))])


# ---------------------------------------------------------------------------
# Verbraucher, steuerfreier Wohnraum 1200, Halbjahreswechsel
# ---------------------------------------------------------------------------

class VerbraucherSteuerfreiTest(VzMixin, NfMixin, SteuerfreiIstBasis):
    SCHULDNER = 'verbraucher'

    def test_aufschlag_5_zahlung_21_06_wirkt_ab_18_06_ohne_ust_zeilen(self):
        juni = self.sollstellung(JUNI)
        self.assertEqual(juni.summe_brutto, D('1200.00'))
        self.assertEqual(juni.summe_ust, D('0.00'))
        e1 = self.mahne_stufe_1()
        self.assertEqual(e1.aufschlag, D('5.00'))
        self.assertEqual(e1.gesamt_neu, D('2.06'))                   # 1200 * 6,27 % * 10/365 = 2,0614
        self.zahle('1000.00', ZAHLTAG)                               # Mo 21.06. -> wirksam Fr 18.06.
        # Tilgung: Kosten 2,50, Zinsen 2,06, Juni 995,44 -> Rest 204,56
        juni.refresh_from_db()
        self.assertEqual(juni.summe_brutto - juni.ist_betrag, D('204.56'))
        e = self.rechne(MAHN2)
        zeile = self.zeile(e, juni)
        self.assertEqual([(s.von, s.bis, s.rest, s.basiszins, s.satz, s.tage) for s in zeile.segmente], [
            (date(2027, 6, 4), date(2027, 6, 18), D('1200.00'), D('1.27'), D('6.27'), 14),
            (date(2027, 6, 18), date(2027, 7, 1), D('204.56'), D('1.27'), D('6.27'), 13),
            (date(2027, 7, 1), MAHN2, D('204.56'), D('1.52'), D('6.52'), 11),
        ])
        erwartet = cent(z(1200, '6.27', 14) + z('204.56', '6.27', 13) + z('204.56', '6.52', 11))
        self.assertEqual(erwartet, D('3.74'))
        self.assertEqual((zeile.zins_kumuliert, zeile.bereits_erhoben, zeile.betrag), (D('3.74'), D('2.06'), D('1.68')))
        self.assertEqual(e.gesamt_neu, D('1.68'))
        self.assertTrue(e.erhebbar)

    def test_steuerfrei_keine_ust_in_den_buchungen(self):
        self.sollstellung(JUNI)
        self.mahne_stufe_1()
        zahlung = self.zahle('1000.00', ZAHLTAG)
        konten = set(Buchung.objects.filter(miet_zahlung=zahlung, parent_buchung=zahlung.buchung)
                     .values_list('haben_konto__kontonummer', flat=True))
        self.assertNotIn('1776', konten)
        self.assertEqual(konten, {'41940', '49800', '41600', '41500'})

    def test_unternehmer_derselbe_vertrag_wirkt_am_zahltag(self):
        self.mv.schuldner_typ = 'unternehmer'
        self.mv.save(update_fields=['schuldner_typ'])
        juni = self.sollstellung(JUNI)
        self.zahle('500.00', ZAHLTAG, sollstellungs_ids=[juni.id])
        zeile = self.zeile(self.rechne(MAHN2), juni)
        self.assertEqual(zeile.segmente[1].von, ZAHLTAG)             # nicht 18.06.
        self.assertEqual(zeile.segmente[0].satz, D('10.27'))


class VerbraucherVermieterPrivatTest(VzMixin, NfSollBasis):
    """Aufschlag 5 auch bei Unternehmer-Mieter, wenn der Vermieter kein Unternehmer ist."""

    def test_vermieter_kein_unternehmer_aufschlag_5(self):
        self.objekt.vermieter_unternehmer = False
        self.objekt.save(update_fields=['vermieter_unternehmer'])
        juni = self.sollstellung(JUNI)
        e = self.rechne(MAHNDATUM)
        self.assertEqual(e.aufschlag, D('5.00'))
        self.assertEqual(self.zeile(e, juni).segmente[0].satz, D('6.27'))


class HalbjahreswechselTest(VzMixin, NfSollBasis):

    def test_segment_wird_zum_01_07_geteilt_mit_wechselndem_basiszins(self):
        juni = self.sollstellung(JUNI)
        zeile = self.zeile(self.rechne(date(2027, 7, 10)), juni)
        self.assertEqual([(s.von, s.bis, s.basiszins, s.tage) for s in zeile.segmente], [
            (date(2027, 6, 4), date(2027, 7, 1), D('1.27'), 27),
            (date(2027, 7, 1), date(2027, 7, 10), D('1.52'), 9),
        ])

    def test_stichtag_01_07_kein_leeres_segment_und_kein_basiszins_juli_noetig(self):
        Basiszinssatz.objects.filter(gueltig_ab=date(2027, 7, 1)).delete()
        juni = self.sollstellung(JUNI)
        zeile = self.zeile(self.rechne(date(2027, 7, 1)), juni)
        self.assertEqual([(s.von, s.bis) for s in zeile.segmente], [(date(2027, 6, 4), date(2027, 7, 1))])

    def test_jahreswechsel_braucht_basiszins_01_01(self):
        dez = self.sollstellung(date(2027, 12, 1))
        with self.assertRaises(BasiszinsFehlt):
            self.rechne(date(2028, 1, 10))
        Basiszinssatz.objects.create(gueltig_ab=date(2028, 1, 1), satz=D('2.00'), quelle='FIKTIV Test')
        zeile = self.zeile(self.rechne(date(2028, 1, 10)), dez)
        self.assertEqual([(s.von, s.bis, s.basiszins) for s in zeile.segmente], [
            (date(2027, 12, 4), date(2028, 1, 1), D('1.52')), (date(2028, 1, 1), date(2028, 1, 10), D('2.00')),
        ])


# ---------------------------------------------------------------------------
# Harte Fehler
# ---------------------------------------------------------------------------

class FehlerTest(VzMixin, NfSollBasis):

    def test_fehlendes_basiszins_halbjahr_propagiert_basiszinsfehlt(self):
        self.sollstellung(JUNI)
        Basiszinssatz.objects.filter(gueltig_ab=date(2027, 7, 1)).delete()
        self.rechne(date(2027, 6, 20))                               # Juni-Halbjahr reicht
        with self.assertRaises(BasiszinsFehlt):
            self.rechne(MAHN2)

    def test_fehlendes_erstes_halbjahr(self):
        self.sollstellung(JUNI)
        Basiszinssatz.objects.filter(gueltig_ab=date(2027, 1, 1)).delete()
        with self.assertRaises(BasiszinsFehlt):
            self.rechne(MAHNDATUM)

    def test_kein_basiszins_noetig_wenn_nichts_verzinst_wird(self):
        Basiszinssatz.objects.all().delete()
        self.sollstellung(JUNI)
        e = self.rechne(date(2027, 6, 4))
        self.assertEqual(e.zeilen, ())

    def test_bundesland_fehlt_harter_fehler(self):
        self.sollstellung(JUNI)
        self.objekt.bundesland = ''
        self.objekt.save(update_fields=['bundesland'])
        with self.assertRaises(BundeslandFehlt):
            self.rechne(MAHNDATUM)

    def test_schuldner_typ_none_harter_fehler(self):
        self.sollstellung(JUNI)
        self.mv.schuldner_typ = None
        self.mv.save(update_fields=['schuldner_typ'])
        with self.assertRaises(ValidationError) as ctx:
            self.rechne(MAHNDATUM)
        self.assertIn('Schuldnertyp', str(ctx.exception))

    def test_stichtag_muss_datum_sein(self):
        with self.assertRaises(ValidationError):
            self.rechne('2027-06-14')

    def test_vertrag_ohne_sollstellung_leeres_ergebnis(self):
        e = self.rechne(MAHN2)
        self.assertEqual((e.zeilen, e.gesamt_neu, e.erhebbar, e.hinweise), ((), D('0.00'), False, ()))

    def test_stornierte_hauptforderung_zinst_nicht(self):
        from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
        juni = self.sollstellung(JUNI)
        storniere_miet_sollstellung(juni, self.user, 'Test')
        self.assertEqual(self.rechne(MAHN2).zeilen, ())


# ---------------------------------------------------------------------------
# Persistenz / Storno
# ---------------------------------------------------------------------------

class PersistenzTest(VzMixin, NfSollBasis):

    def test_nichts_zu_erheben_nichts_geschrieben(self):
        e = self.rechne(MAHNDATUM)                                    # keine Sollstellung
        self.assertIsNone(schreibe_verzugszinsen(self.neue_mahnung(), e, self.user))
        self.assertFalse(MietSollstellung.objects.exists())

    def test_veraltetes_ergebnis_wird_abgelehnt_und_rollt_zurueck(self):
        self.sollstellung(JUNI)
        e = self.rechne(MAHNDATUM)
        schreibe_verzugszinsen(self.neue_mahnung(stufe=1), e, self.user)
        anzahl = MietSollstellung.objects.filter(typ='verzugszinsen').count()
        with self.assertRaises(ValidationError):
            schreibe_verzugszinsen(self.neue_mahnung(stufe=2), e, self.user)    # dasselbe, nun veraltete DTO
        self.assertEqual(MietSollstellung.objects.filter(typ='verzugszinsen').count(), anzahl)
        self.assertEqual(MietVerzugszins.objects.count(), 1)

    def test_zweimal_dieselbe_mahnung_wird_hart_abgelehnt(self):
        self.sollstellung(JUNI)
        mahnung = self.neue_mahnung()
        schreibe_verzugszinsen(mahnung, self.rechne(MAHNDATUM), self.user)
        with self.assertRaises(Exception):
            schreibe_verzugszinsen(mahnung, self.rechne(date(2027, 6, 30)), self.user)

    def test_fremde_mahnung_wird_abgelehnt(self):
        self.sollstellung(JUNI)
        anderer = self.neuer_vertrag()
        anderer.schuldner_typ = 'unternehmer'
        anderer.save(update_fields=['schuldner_typ'])
        fremd = self.neue_mahnung(mv=anderer)
        with self.assertRaises(ValidationError):
            schreibe_verzugszinsen(fremd, self.rechne(MAHNDATUM), self.user)
        self.assertFalse(MietVerzugszins.objects.exists())

    def test_storno_gegenbuchung_nachweiszeilen_und_neuberechnung(self):
        self.sollstellung(JUNI)
        self.mahne_stufe_1()
        zins = self.zins_ss
        self.assertEqual(self.rechne(MAHNDATUM).gesamt_neu, D('0.00'))
        storniere_verzugszinsen(zins, 'Fehler in der Berechnung', self.user)
        zins.refresh_from_db()
        self.assertIsNotNone(zins.storniert_am)
        zeilen = list(MietVerzugszins.objects.filter(zins_sollstellung=zins))
        self.assertEqual(len(zeilen), 1)
        self.assertIsNotNone(zeilen[0].storniert_am)             # Zeile bleibt (GoBD), nur storniert
        gegen = Buchung.objects.filter(miet_sollstellung=zins, storno_von__isnull=False)
        self.assertEqual(gegen.count(), 1)
        g = gegen.get()
        self.assertEqual((g.soll_konto.kontonummer, g.haben_konto, g.betrag, g.buchungsart.nr, g.steuer_kz),
                         ('49800', None, D('4.02'), '098', 'nicht_steuerbar'))
        # die stornierten Betraege zaehlen nicht mehr: Zinsen werden neu berechnet
        e = self.rechne(MAHNDATUM)
        self.assertEqual((e.gesamt_neu, e.zeilen[0].bereits_erhoben, e.zeilen[0].betrag), (D('4.02'), D('0.00'), D('4.02')))
        # Neue Zins-SS zu einer neuen Mahnung ist moeglich
        neu = schreibe_verzugszinsen(self.neue_mahnung(), e, self.user)
        self.assertEqual(neu.summe_brutto, D('4.02'))
        self.assertEqual(MietVerzugszins.objects.filter(storniert_am__isnull=True).count(), 1)

    def test_storno_bei_gezahlter_zinsforderung_abgelehnt_nachweis_bleibt_aktiv(self):
        self.sollstellung(JUNI)
        self.mahne_stufe_1()
        self.zahle('6.52', date(2027, 6, 15), sollstellungs_ids=[self.gebuehr_ss.id, self.zins_ss.id])
        with self.assertRaises(ValidationError):
            storniere_verzugszinsen(self.zins_ss, 'zu spaet', self.user)
        self.assertEqual(MietVerzugszins.objects.filter(storniert_am__isnull=True).count(), 1)
        self.zins_ss.refresh_from_db()
        self.assertIsNone(self.zins_ss.storniert_am)

    def test_storno_grund_pflicht_und_falscher_typ(self):
        self.sollstellung(JUNI)
        self.mahne_stufe_1()
        with self.assertRaises(ValidationError):
            storniere_verzugszinsen(self.zins_ss, '  ', self.user)
        with self.assertRaises(ValidationError):
            storniere_verzugszinsen(self.gebuehr_ss, 'x', self.user)
        self.zins_ss.refresh_from_db()
        self.assertIsNone(self.zins_ss.storniert_am)


# ---------------------------------------------------------------------------
# Modell-Constraints
# ---------------------------------------------------------------------------

class ModellTest(VzMixin, NfSollBasis):

    def _zeile(self, **kw):
        juni = self.sollstellung(JUNI)
        mahnung = self.neue_mahnung()
        zins = self.zinsen(mahnung=mahnung)
        werte = dict(zins_sollstellung=zins, haupt_sollstellung=juni, berechnet_bis=MAHNDATUM, aufschlag=D('9.00'),
                     zins_kumuliert=D('4.02'), betrag=D('4.02'), segmente=[])
        werte.update(kw)
        return MietVerzugszins.objects.create(**werte)

    def test_betrag_muss_positiv_sein(self):
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._zeile(betrag=D('0.00'))

    def test_betrag_nicht_groesser_als_kumuliert(self):
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._zeile(betrag=D('5.00'), zins_kumuliert=D('4.02'))

    def test_je_zins_und_haupt_nur_eine_zeile(self):
        from django.db import IntegrityError, transaction
        erste = self._zeile()
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietVerzugszins.objects.create(
                zins_sollstellung=erste.zins_sollstellung, haupt_sollstellung=erste.haupt_sollstellung,
                berechnet_bis=MAHNDATUM, aufschlag=D('9.00'), zins_kumuliert=D('4.02'), betrag=D('1.00'),
            )

    def test_protect_zins_sollstellung_nicht_loeschbar(self):
        from django.db.models import ProtectedError
        zeile = self._zeile()
        with self.assertRaises(ProtectedError):
            zeile.haupt_sollstellung.delete()
