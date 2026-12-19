"""Stufe 4d-2: Tilgung nach § 367 BGB (Kosten -> Zinsen -> Hauptforderung) — Design 4d, Abschnitte 4 und 8.

T7 (Zahlenbeispiel Schritt 2, exakt), T8 (explizite Bestimmung), T9 (Lastschrift ignoriert Nebenforderungen),
T-R1 (Reihenfolge solange nur typ 'miete' existiert byte-identisch zu Stufe 4a), Storno/Zuordnung aufheben/
Ruecklastschrift einer Zahlung, die Nebenforderungen getilgt hat.

Zahlenbasis: Gewerbe 19 %, Pos. 016 = 200/38/238, Pos. 015 = 1000/190/1190, brutto 1428; Mahngebuehr 2,50,
Verzugszinsen 4,02 (die Zinsberechnung kommt erst in 4d-3, die Zinsforderung wird hier direkt angelegt).
"""
from datetime import date

from apps.buchhaltung.models import Buchung, MietSollstellung, MietZahlungZuordnung
from apps.buchhaltung.services import miet_zahlung_service as zahlung_service
from apps.buchhaltung.services.miet_lastschrift_service import kandidaten
from apps.buchhaltung.services.miet_zahlung_service import (
    hebe_zuordnung_auf, ruecklastschrift_miet_zahlung, storniere_miet_zahlung, verrechne_guthaben,
)
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_lastschrift_hilfen import EINZUG
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import (
    JUNI, NfIstBasis, NfLsIstBasis, NfLsBasis, NfSollBasis,
)
from apps.buchhaltung.tests.miet_zahlung_hilfen import FEB, MAERZ

ZAHLTAG = date(2027, 6, 21)


class _Beispiel:
    """Schritt 1 des Zahlenbeispiels: Miete Juni + Mahngebuehr 2,50 + Zinsen 4,02 (je Mahnung vom 14.06.2027)."""

    def setUp(self):
        super().setUp()
        self.miete = self.sollstellung(JUNI)
        mahnung = self.neue_mahnung()
        self.gebuehr_ss = self.gebuehr(mahnung=mahnung)
        self.zins_ss = self.zinsen(mahnung=mahnung)

    def teilbuchungen(self, zahlung):
        return [
            (t.haben_konto.kontonummer, t.betrag, t.buchungsart.nr, t.steuer_kz, t.ust_satz)
            for t in Buchung.objects.filter(miet_zahlung=zahlung, parent_buchung=zahlung.buchung)
            .select_related('haben_konto', 'buchungsart').order_by('erstellt_am', 'id')
        ]


# ---------------------------------------------------------------------------
# T7: Zahlenbeispiel Schritt 2
# ---------------------------------------------------------------------------

class Tilgung367IstTest(_Beispiel, NfIstBasis):

    def test_t7_zahlung_1000_ohne_bestimmung_exakt(self):
        z = self.zahle('1000.00', ZAHLTAG)
        erwartet = [
            ('41940', D('2.50'), '023', 'nicht_steuerbar', None),
            ('49800', D('4.02'), '024', 'nicht_steuerbar', None),
            ('41600', D('200.00'), '016', 'ust_pflichtig', D('19.00')),
            ('1776', D('38.00'), '016', 'ust_pflichtig', D('19.00')),
            ('41500', D('634.86'), '015', 'ust_pflichtig', D('19.00')),
            ('1776', D('120.62'), '015', 'ust_pflichtig', D('19.00')),
        ]
        teile = self.teilbuchungen(z)
        self.assertEqual(teile, erwartet)
        self.assertEqual(sum((t[1] for t in teile), D('0')), D('1000.00'))
        # USt nur auf der Miete: 38,00 + 120,62
        self.assertEqual(sum((t[1] for t in teile if t[0] == '1776'), D('0')), D('158.62'))
        for t in Buchung.objects.filter(miet_zahlung=z, parent_buchung=z.buchung):
            self.assertIsNone(t.soll_konto)
            self.assertEqual(t.personenkonto, self.mv.personenkonto)

    def test_t7_zuordnungen_stufen_und_restregel(self):
        z = self.zahle('1000.00', ZAHLTAG)
        zu = MietZahlungZuordnung.objects.filter(zahlung=z).select_related('position__ba', 'sollstellung') \
            .order_by('erstellt_am', 'id')
        zeilen = [(x.sollstellung.typ, x.position.ba.nr, x.tilgungsstufe, x.betrag, x.netto_teil, x.ust_teil) for x in zu]
        self.assertEqual(zeilen, [
            ('mahngebuehr', '023', 'kosten', D('2.50'), D('2.50'), D('0')),
            ('verzugszinsen', '024', 'zinsen', D('4.02'), D('4.02'), D('0')),
            ('miete', '016', 'hauptforderung', D('238.00'), D('200.00'), D('38.00')),
            ('miete', '015', 'hauptforderung', D('755.48'), D('634.86'), D('120.62')),
        ])
        z.refresh_from_db()
        self.assertEqual((z.betrag_zugeordnet, z.guthaben), (D('1000.00'), D('0')))

    def test_t7_rest_juni_434_52_netto_365_14_ust_69_38(self):
        self.zahle('1000.00', ZAHLTAG)
        self.miete.refresh_from_db()
        self.assertEqual((self.miete.ist_betrag, self.miete.status), (D('993.48'), 'teilbezahlt'))
        p015, p016 = sorted(self.miete.positionen.all(), key=lambda p: p.ba.nr)
        self.assertEqual((p016.ist_betrag_split, p015.ist_betrag_split), (D('238.00'), D('755.48')))
        rest = self.miete.summe_brutto - self.miete.ist_betrag
        self.assertEqual(rest, D('434.52'))
        netto_get = sum((x.netto_teil for x in MietZahlungZuordnung.objects.filter(sollstellung=self.miete)), D('0'))
        ust_get = sum((x.ust_teil for x in MietZahlungZuordnung.objects.filter(sollstellung=self.miete)), D('0'))
        self.assertEqual((self.miete.summe_netto - netto_get, self.miete.summe_ust - ust_get), (D('365.14'), D('69.38')))
        for nf in (self.gebuehr_ss, self.zins_ss):
            nf.refresh_from_db()
            self.assertEqual((nf.ist_betrag, nf.status), (nf.summe_brutto, 'ausgeglichen'))
        self.assertEqual(self.saldo(), D('-434.52'))

    def test_t7_kopfbuchung_unveraendert_bank_an_pk_ba_020(self):
        z = self.zahle('1000.00', ZAHLTAG)
        kopf = z.buchung
        self.assertEqual((kopf.soll_konto.kontonummer, kopf.haben_konto, kopf.personenkonto, kopf.betrag, kopf.buchungsart.nr),
                         ('18000', None, self.mv.personenkonto, D('1000.00'), '020'))
        self.assertEqual(Buchung.objects.filter(miet_zahlung=z).count(), 7)          # Kopf + 6 Teilbuchungen

    def test_naechste_zahlung_tilgt_den_rest_der_miete(self):
        self.zahle('1000.00', ZAHLTAG)
        z2 = self.zahle('434.52', date(2027, 6, 28))
        self.assertEqual(self.teilbuchungen(z2), [
            ('41500', D('365.14'), '015', 'ust_pflichtig', D('19.00')),
            ('1776', D('69.38'), '015', 'ust_pflichtig', D('19.00')),
        ])
        self.assertEqual(self.saldo(), D('0'))


class Tilgung367SollTest(_Beispiel, NfSollBasis):

    def test_t7_soll_methode_nur_kopf_bei_zahlung(self):
        z = self.zahle('1000.00', ZAHLTAG)
        buchungen = list(Buchung.objects.filter(miet_zahlung=z))
        self.assertEqual(len(buchungen), 1)
        kopf = buchungen[0]
        self.assertEqual((kopf.soll_konto.kontonummer, kopf.haben_konto, kopf.personenkonto, kopf.betrag, kopf.buchungsart.nr),
                         ('18000', None, self.mv.personenkonto, D('1000.00'), '020'))
        # die Ertraege stehen aus den Sollbuchungen (Miete 4 + Gebuehr 1 + Zinsen 1)
        self.assertEqual(Buchung.objects.filter(miet_sollstellung__in=[self.miete, self.gebuehr_ss, self.zins_ss]).count(), 6)
        self.assertEqual(self.konto_saldo('41940'), D('2.50'))
        self.assertEqual(self.konto_saldo('49800'), D('4.02'))
        # Zuordnungen identisch zur Ist-Methode
        stufen = list(MietZahlungZuordnung.objects.filter(zahlung=z).order_by('erstellt_am', 'id')
                      .values_list('tilgungsstufe', 'betrag', 'netto_teil', 'ust_teil'))
        self.assertEqual(stufen, [
            ('kosten', D('2.50'), D('2.50'), D('0')), ('zinsen', D('4.02'), D('4.02'), D('0')),
            ('hauptforderung', D('238.00'), D('200.00'), D('38.00')),
            ('hauptforderung', D('755.48'), D('634.86'), D('120.62')),
        ])
        self.assertEqual(self.pk_saldo(), D('-434.52'))


# ---------------------------------------------------------------------------
# T8: explizite Bestimmung geht vor
# ---------------------------------------------------------------------------

class ExpliziteAuswahlTest(_Beispiel, NfIstBasis):

    def test_t8_nur_miete_juni_gebuehr_und_zinsen_bleiben_offen(self):
        z = self.zahle('1000.00', ZAHLTAG, sollstellungs_ids=[self.miete.id])
        for nf in (self.gebuehr_ss, self.zins_ss):
            nf.refresh_from_db()
            self.assertEqual((nf.ist_betrag, nf.status), (D('0'), 'offen'))
        self.miete.refresh_from_db()
        self.assertEqual(self.miete.ist_betrag, D('1000.00'))
        self.assertEqual({x.tilgungsstufe for x in MietZahlungZuordnung.objects.filter(zahlung=z)}, {'hauptforderung'})
        self.assertEqual({t[0] for t in self.teilbuchungen(z)}, {'41600', '1776', '41500'})
        self.assertEqual(self.saldo(), D('-434.52'))      # 1000 gezahlt auf Miete; Gebuehr + Zinsen (6,52) offen

    def test_t8_explizit_nur_gebuehr_miete_unberuehrt(self):
        z = self.zahle('10.00', ZAHLTAG, sollstellungs_ids=[self.gebuehr_ss.id])
        self.assertEqual(z.betrag_zugeordnet, D('2.50'))
        self.assertEqual(z.guthaben, D('7.50'))
        self.miete.refresh_from_db()
        self.assertEqual(self.miete.ist_betrag, D('0'))

    def test_explizit_ausgeglichene_nebenforderung_ist_fehler(self):
        from apps.buchhaltung.services.miet_zahlung_service import SollstellungNichtZuordenbar
        self.zahle('2.50', ZAHLTAG, sollstellungs_ids=[self.gebuehr_ss.id])
        with self.assertRaises(SollstellungNichtZuordenbar):
            self.zahle('1.00', ZAHLTAG, sollstellungs_ids=[self.gebuehr_ss.id])

    def test_verrechnung_von_guthaben_folgt_ebenfalls_367(self):
        z = self.zahle('10.00', ZAHLTAG, sollstellungs_ids=[self.gebuehr_ss.id])        # 7,50 Guthaben
        verrechne_guthaben(z, self.user, verrechnungsdatum=date(2027, 6, 22))
        self.zins_ss.refresh_from_db()
        self.assertEqual(self.zins_ss.ist_betrag, D('4.02'))                            # Zinsen vor Miete
        self.miete.refresh_from_db()
        self.assertEqual(self.miete.ist_betrag, D('3.48'))
        stufen = list(MietZahlungZuordnung.objects.filter(zahlung=z, verrechnet_am__isnull=False)
                      .order_by('erstellt_am', 'id').values_list('tilgungsstufe', flat=True))
        self.assertEqual(stufen, ['zinsen', 'hauptforderung'])


# ---------------------------------------------------------------------------
# Reihenfolge: Faelligkeit vor Stufe, Stufe vor Alter
# ---------------------------------------------------------------------------

class ReihenfolgeTest(NfIstBasis):

    def test_nicht_faellige_nebenforderung_zahlt_nach_der_faelligen_miete(self):
        miete = self.sollstellung(date(2027, 6, 1))
        spaet = self.gebuehr(datum=date(2027, 6, 30))                                    # am 21.06. noch nicht faellig
        self.zahle('1428.00', ZAHLTAG)
        miete.refresh_from_db()
        spaet.refresh_from_db()
        self.assertEqual((miete.ist_betrag, spaet.ist_betrag), (D('1428.00'), D('0')))

    def test_kosten_vor_zinsen_vor_hauptforderung_bei_gleicher_faelligkeit(self):
        miete = self.sollstellung(date(2027, 6, 1))
        m = self.neue_mahnung()
        zins = self.zinsen(mahnung=m)
        gebuehr = self.gebuehr(mahnung=m)                                                # spaeter angelegt, trotzdem zuerst
        z = self.zahle('3.00', ZAHLTAG)
        gebuehr.refresh_from_db(), zins.refresh_from_db(), miete.refresh_from_db()
        self.assertEqual((gebuehr.ist_betrag, zins.ist_betrag, miete.ist_betrag), (D('2.50'), D('0.50'), D('0')))
        z.refresh_from_db()
        self.assertEqual(z.betrag_zugeordnet, D('3.00'))

    def test_aeltere_nebenforderung_innerhalb_einer_stufe_zuerst(self):
        g1 = self.gebuehr(datum=date(2027, 6, 14))
        g2 = self.gebuehr(datum=date(2027, 6, 18), betrag='3.00')
        self.zahle('3.00', ZAHLTAG)
        g1.refresh_from_db(), g2.refresh_from_db()
        self.assertEqual((g1.ist_betrag, g2.ist_betrag), (D('2.50'), D('0.50')))


# ---------------------------------------------------------------------------
# T-R1: ohne Nebenforderungen byte-identisch zu Stufe 4a
# ---------------------------------------------------------------------------

class Regression4aTest(NfIstBasis):

    @staticmethod
    def alter_schluessel(ss, stichtag):
        """Der Sortierschluessel aus Stufe 4a (vor 4d-2), wortgleich."""
        return (0 if ss.faellig_am <= stichtag else 1, ss.faellig_am, ss.periode, ss.opos_nr, str(ss.id))

    def test_tr1_sortierung_nur_miete_identisch(self):
        sollstellungen = [self.sollstellung(p) for p in (MAERZ, FEB, date(2027, 4, 1), date(2027, 5, 1))]
        mv2 = self.neuer_vertrag()
        sollstellungen += [self.sollstellung(p, mv=mv2) for p in (date(2027, 5, 1), FEB)]
        for stichtag in (date(2027, 1, 15), date(2027, 2, 1), date(2027, 3, 15), date(2027, 4, 30), date(2027, 12, 31)):
            neu = sorted(sollstellungen, key=lambda ss: zahlung_service._sollstellung_sortierung(ss, stichtag))
            alt = sorted(sollstellungen, key=lambda ss: self.alter_schluessel(ss, stichtag))
            self.assertEqual([s.id for s in neu], [s.id for s in alt], stichtag)

    def test_tr1_rang_aller_miet_sollstellungen_gleich(self):
        ss = self.sollstellung(FEB)
        self.assertEqual(zahlung_service.tilgungsstufe_von(ss), 'hauptforderung')
        schluessel = zahlung_service._sollstellung_sortierung(ss, date(2027, 2, 15))
        self.assertEqual(schluessel[:3], (0, 2, 0))             # seit 6c-2: Typrang (Miete 0, BK-Nachzahlung 1) zwischen Stufe und Faelligkeit
        self.assertEqual(schluessel[3:], self.alter_schluessel(ss, date(2027, 2, 15))[1:])

    def test_tr1_zahlung_tilgt_aelteste_zuerst_wie_bisher_und_stufe_hauptforderung(self):
        feb, maerz = self.sollstellung(FEB), self.sollstellung(MAERZ)
        z = self.zahle('1500.00', date(2027, 3, 10))
        feb.refresh_from_db(), maerz.refresh_from_db()
        self.assertEqual((feb.ist_betrag, maerz.ist_betrag), (D('1428.00'), D('72.00')))
        self.assertEqual({x.tilgungsstufe for x in MietZahlungZuordnung.objects.filter(zahlung=z)}, {'hauptforderung'})
        # Ist-Methode, Miete: Buchungen mit Steuerschluessel der Miete (nicht 'nicht_steuerbar')
        kz = set(Buchung.objects.filter(miet_zahlung=z, parent_buchung=z.buchung).values_list('steuer_kz', flat=True))
        self.assertEqual(kz, {'ust_pflichtig'})

    def test_unbekannter_typ_ist_ein_lauter_fehler(self):
        ss = self.sollstellung(FEB)
        ss.typ = 'unbekannt'
        with self.assertRaises(KeyError):
            zahlung_service.tilgungsstufe_von(ss)


# ---------------------------------------------------------------------------
# T9: Lastschrift ignoriert Nebenforderungen
# ---------------------------------------------------------------------------

class LastschriftIgnoriertNebenforderungenTest(NfLsBasis):

    def test_t9_kandidatenbetrag_ohne_gebuehr_und_zinsen(self):
        miete = self.sollstellung(FEB)
        m = self.neue_mahnung()
        self.gebuehr(datum=date(2027, 2, 20), mahnung=m)
        self.zinsen(datum=date(2027, 2, 20), mahnung=m)
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual(len(erg.positionen), 1)
        self.assertEqual(erg.positionen[0]['betrag'], '1428.00')
        self.assertEqual(erg.positionen[0]['sollstellung_ids'], [str(miete.id)])
        self.assertEqual(erg.summe, D('1428.00'))

    def test_t9_lauf_tilgt_nur_miete(self):
        miete = self.sollstellung(FEB)
        gebuehr = self.gebuehr(datum=date(2027, 2, 20))
        zins = self.zinsen(datum=date(2027, 2, 20))
        z = self.zahlung_zu(self.lauf())
        self.assertEqual(z.betrag, D('1428.00'))
        for nf in (gebuehr, zins):
            nf.refresh_from_db()
            self.assertEqual(nf.ist_betrag, D('0'))
            self.assertFalse(MietZahlungZuordnung.objects.filter(sollstellung=nf).exists())
        miete.refresh_from_db()
        self.assertEqual(miete.status, 'ausgeglichen')
        self.assertEqual(self.saldo(), D('-6.52'))

    def test_t9_vertrag_nur_mit_nebenforderung_ist_kein_kandidat(self):
        self.gebuehr(datum=date(2027, 2, 20))
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual((erg.positionen, erg.ausgeschlossen, erg.ohne_mandat), ([], [], []))


# ---------------------------------------------------------------------------
# Storno / Zuordnung aufheben / Ruecklastschrift einer Zahlung mit Nebenforderungs-Tilgung
# ---------------------------------------------------------------------------

class StornoMitNebenforderungenTest(_Beispiel, NfIstBasis):

    def setUp(self):
        super().setUp()
        self.z = self.zahle('1000.00', ZAHLTAG)

    def pruefe_alles_null(self):
        for nr in ('41940', '49800', '41500', '41600', '1776', '18000'):
            self.assertEqual(self.konto_saldo(nr), D('0.00'), nr)
        self.assertEqual(self.pk_saldo(), D('0.00'))

    def test_storno_gegenbuchungen_nicht_steuerbar_salden_null(self):
        storniere_miet_zahlung(self.z, 'Fehlbuchung', self.user)
        self.pruefe_alles_null()
        for orig in Buchung.objects.filter(miet_zahlung=self.z, parent_buchung=self.z.buchung,
                                           haben_konto__kontonummer__in=['41940', '49800']):
            gegen = Buchung.objects.get(storno_von=orig)
            self.assertEqual((gegen.soll_konto.kontonummer, gegen.haben_konto, gegen.betrag, gegen.buchungsart.nr),
                             (orig.haben_konto.kontonummer, None, orig.betrag, '098'))
            self.assertEqual((gegen.steuer_kz, gegen.ust_satz), ('nicht_steuerbar', None))
            self.assertEqual(gegen.miet_zahlung_id, self.z.id)
            self.assertIsNone(gegen.miet_sollstellung_id)
        self.assertEqual(Buchung.objects.filter(miet_zahlung=self.z, storno_von__isnull=False).count(), 7)

    def test_storno_ist_betraege_null_und_saldo_wieder_voll_offen(self):
        storniere_miet_zahlung(self.z, 'Fehlbuchung', self.user)
        for ss in (self.miete, self.gebuehr_ss, self.zins_ss):
            ss.refresh_from_db()
            self.assertEqual((ss.ist_betrag, ss.status, ss.status_cached), (D('0'), 'offen', 'offen'))
            for pos in ss.positionen.all():
                self.assertEqual(pos.ist_betrag_split, D('0'))
        self.assertEqual(self.saldo(), D('-1434.52'))
        self.assertFalse(MietZahlungZuordnung.objects.filter(zahlung=self.z, storniert_am__isnull=True).exists())

    def test_zuordnung_aufheben_dreht_nebenforderungsbuchungen_und_macht_guthaben(self):
        hebe_zuordnung_auf(self.z, 'Umbuchung', self.user)
        self.z.refresh_from_db()
        self.assertEqual((self.z.betrag_zugeordnet, self.z.guthaben), (D('0'), D('1000.00')))
        for nr in ('41940', '49800', '41500', '41600', '1776'):
            self.assertEqual(self.konto_saldo(nr), D('0.00'), nr)
        self.gebuehr_ss.refresh_from_db()
        self.assertEqual(self.gebuehr_ss.ist_betrag, D('0'))
        # Neu zuordnen: wieder Kosten -> Zinsen -> Hauptforderung
        verrechne_guthaben(self.z, self.user, verrechnungsdatum=date(2027, 6, 22))
        self.gebuehr_ss.refresh_from_db(), self.zins_ss.refresh_from_db()
        self.assertEqual((self.gebuehr_ss.ist_betrag, self.zins_ss.ist_betrag), (D('2.50'), D('4.02')))
        self.assertEqual(self.konto_saldo('41940'), D('2.50'))


class RuecklastschriftMitNebenforderungenTest(NfLsIstBasis):

    def test_ruecklastschrift_dreht_getilgte_nebenforderungen_zurueck(self):
        miete = self.sollstellung(FEB)
        m = self.neue_mahnung()
        gebuehr = self.gebuehr(datum=date(2027, 2, 20), mahnung=m)
        zins = self.zinsen(datum=date(2027, 2, 20), mahnung=m)
        z = self.zahlung_zu(self.lauf())
        hebe_zuordnung_auf(z, 'Umbuchung auf Kosten zuerst', self.user)
        verrechne_guthaben(z, self.user, verrechnungsdatum=date(2027, 3, 1))
        gebuehr.refresh_from_db(), zins.refresh_from_db(), miete.refresh_from_db()
        self.assertEqual((gebuehr.ist_betrag, zins.ist_betrag, miete.ist_betrag),
                         (D('2.50'), D('4.02'), D('1421.48')))
        self.assertEqual(self.konto_saldo('41940'), D('2.50'))

        ruecklastschrift_miet_zahlung(z, self.user, 'AM04 Konto nicht gedeckt', date(2027, 3, 3), self.bank_konto)

        for ss in (gebuehr, zins, miete):
            ss.refresh_from_db()
            self.assertEqual((ss.ist_betrag, ss.status), (D('0'), 'offen'))
        for nr in ('41940', '49800', '41500', '41600', '1776'):
            self.assertEqual(self.konto_saldo(nr), D('0.00'), nr)
        gegen = Buchung.objects.filter(miet_zahlung=z, storno_von__isnull=False,
                                       soll_konto__kontonummer__in=['41940', '49800'])
        self.assertEqual(gegen.count(), 2)
        for g in gegen:
            self.assertEqual((g.steuer_kz, g.ust_satz, g.haben_konto, g.buchungsart.nr), ('nicht_steuerbar', None, None, '098'))
        self.assertEqual(self.saldo(), D('-1434.52'))
        z.refresh_from_db()
        self.assertEqual(z.status, 'zurueckgegeben')
        self.assertEqual(MietSollstellung.objects.filter(mietvertrag=self.mv, storniert_am__isnull=True).count(), 3)
