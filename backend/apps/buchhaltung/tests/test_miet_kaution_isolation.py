"""Stufe 4f-8a: Isolation der Kaution vom Mietkonto + Typfilter der Tilgung.

* Eine Mietzahlung tilgt nie die Kaution; ein Kautionseingang aendert weder den Mietsaldo noch die OP-Liste, die Mahnkandidaten oder die
  Lastschrift-Kandidaten (es gibt keinen Sollstellungstyp 'kaution').
* Typfilter (verhaltensneutral fuer die bekannten Typen): unbekannter Sollstellungstyp wird nie getilgt, nie gesperrt, nie als
  offener Posten gelistet und loest keinen KeyError aus.
"""
from datetime import date

from apps.buchhaltung.models import Buchung, MahnEinstellung, MietSollstellung
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services import miet_lastschrift_service as lastschrift
from apps.buchhaltung.services import miet_mahnwesen
from apps.buchhaltung.services.miet_op_service import offene_posten_miete
from apps.buchhaltung.services.miet_zahlung_service import (
    TILGUNGSSTUFE_JE_TYP, SollstellungNichtZuordenbar, _sperre_sollstellungen,
)
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_kaution_hilfen import FEB, JAN, MAERZ, KautionBasis
from apps.buchhaltung.tests.miet_zahlung_hilfen import Z1

STICHTAG = date(2027, 6, 30)


def op_form(objekt):
    erg = offene_posten_miete(objekt, STICHTAG)
    return [(p['opos_nr'], p['rest']) for p in erg['posten']], erg['summe_gesamt']


class IsolationTest(KautionBasis):

    def setUp(self):
        super().setUp()
        self.k = self.neue_kaution('3000.00')
        self.ss = self.sollstellung(FEB)                      # 1428 brutto, offen

    def momentaufnahme(self):
        MahnEinstellung.objects.get_or_create(
            objekt=self.objekt, defaults=dict(mahngebuehr=D('5.00'), anzahl_mahnstufen=2, zinsen_erheben=False),
        )
        mahn = [k.als_dict() for k in miet_mahnwesen.kandidaten(self.objekt, STICHTAG)]
        ls = lastschrift.kandidaten(self.objekt, date(2027, 7, 1))
        return {
            'op': op_form(self.objekt),
            'mietsaldo': self.pk_saldo(),
            'mahn': repr(mahn),
            'lastschrift': (len(ls.positionen), len(ls.ohne_mandat), len(ls.ausgeschlossen), ls.hinweise),
            'ss': list(MietSollstellung.objects.filter(mietvertrag=self.mv).values_list('pk', 'ist_betrag', 'status_cached')),
        }

    def test_kautionseingang_aendert_nichts_am_mietkonto(self):
        vorher = self.momentaufnahme()
        self.eingang(self.k, '1000.00', FEB)
        self.eingang(self.k, '1000.00', MAERZ)
        self.assertEqual(self.momentaufnahme(), vorher)
        self.assertEqual(self.pk_saldo(), vorher['mietsaldo'])
        self.ss.refresh_from_db()
        self.assertEqual(self.ss.ist_betrag, D('0.00'))

    def test_eroeffnung_und_storno_aendern_nichts_am_mietkonto(self):
        vorher = self.momentaufnahme()
        e = self.eroeffnung(self.k, '1000.00', JAN)
        b = self.eingang(self.k, '500.00', FEB)
        self.storno(b)
        self.storno(e)
        self.assertEqual(self.momentaufnahme(), vorher)

    def test_kautionsbuchungen_haben_kein_personenkonto_und_keine_sollstellung(self):
        self.eingang(self.k, '1000.00', FEB)
        self.eroeffnung(self.k, '500.00', JAN)
        for b in Buchung.objects.filter(miet_kaution_bewegung__isnull=False):
            self.assertIsNone(b.personenkonto_id)
            self.assertIsNone(b.miet_sollstellung_id)
            self.assertIsNone(b.miet_zahlung_id)
            self.assertEqual(b.steuer_kz, '')
            self.assertIsNone(b.ust_satz)

    def test_mietzahlung_tilgt_nie_die_kaution(self):
        self.eingang(self.k, '2000.00', FEB)
        saldo1650 = self.saldo('1650')
        bestand = self.bestand(self.k)
        z = self.zahle('1428.00', Z1)                                          # genau die Miete
        self.ss.refresh_from_db()
        self.assertEqual(self.ss.ist_betrag, D('1428.00'))
        self.assertEqual((self.saldo('1650'), self.bestand(self.k)), (saldo1650, bestand))
        for b in Buchung.objects.filter(miet_zahlung=z):
            self.assertNotIn('1650', (getattr(b.soll_konto, 'kontonummer', None), getattr(b.haben_konto, 'kontonummer', None)))
        # Ueberzahlung wird Guthaben auf dem Mieterkonto, niemals Kaution
        self.zahle('500.00', date(2027, 2, 20))
        self.assertEqual((self.saldo('1650'), self.bestand(self.k)), (saldo1650, bestand))
        self.assertEqual(self.pk_saldo(), D('500.00'))

    def test_mietzahlung_in_hoehe_der_kaution_bleibt_miete(self):
        """Eine Zahlung ohne Sollstellung (Guthaben) wird nicht auf eine offene Kaution geleitet."""
        self.ss_neu(self.ss)
        self.zahle('3000.00', Z1)
        self.assertEqual(self.bestand(self.k), D('0.00'))
        self.assertEqual(self.saldo('1650'), D('0.00'))
        self.assertEqual(ks.zahlstatus(self.k.soll_betrag, self.bestand(self.k)), 'keine')

    def test_kein_sollstellungstyp_kaution(self):
        self.assertNotIn('kaution', {kuerzel for kuerzel, _ in MietSollstellung.TYP_CHOICES})
        self.assertNotIn('kaution', TILGUNGSSTUFE_JE_TYP)


class TypfilterTest(KautionBasis):
    """Verhaltensneutral fuer alle bekannten Typen; unbekannter Typ (kuenstlich per Update, die Spalte hat keinen Constraint)."""

    def setUp(self):
        super().setUp()
        self.ss_bekannt = self.sollstellung(FEB)
        self.ss_unbekannt = self.sollstellung(MAERZ)
        # unbekannter Typ kuenstlich: wie jede Nebenforderung ohne USt und ohne Lauf (Constraint ck_miet_ss_nebenford_ohne_ust_lauf)
        MietSollstellung.objects.filter(pk=self.ss_unbekannt.pk).update(
            typ='kaution_unbekannt', summe_ust=D('0.00'), summe_brutto=D('1200.00'),
        )

    def test_tilgung_automatisch_ignoriert_unbekannten_typ_ohne_keyerror(self):
        self.zahle('5000.00', Z1)                                              # mehr als die bekannte Sollstellung (1428)
        self.ss_neu(self.ss_bekannt)
        self.ss_unbekannt.refresh_from_db()
        self.assertEqual(self.ss_bekannt.ist_betrag, D('1428.00'))
        self.assertEqual(self.ss_unbekannt.ist_betrag, D('0.00'))              # nie getilgt
        self.assertEqual(MietSollstellung.objects.get(pk=self.ss_unbekannt.pk).typ, 'kaution_unbekannt')

    def test_explizite_auswahl_unbekannter_typ_klare_meldung(self):
        n = Buchung.objects.count()
        with self.assertRaisesMessage(SollstellungNichtZuordenbar, 'unbekannten Typ „kaution_unbekannt“'):
            self.zahle('100.00', Z1, sollstellungs_ids=[self.ss_unbekannt.pk])
        self.assertEqual(Buchung.objects.count(), n)

    def test_sperre_sollstellungen_filtert(self):
        ids = {ss.pk for ss in _sperre_sollstellungen(self.mv.pk)}
        self.assertEqual(ids, {self.ss_bekannt.pk})

    def test_op_liste_enthaelt_nur_bekannte_typen(self):
        posten, summe = op_form(self.objekt)
        self.assertEqual([p[0] for p in posten], [self.ss_bekannt.opos_nr])
        self.assertEqual(summe['anzahl'], 1)

    def test_bekannte_typen_sind_genau_die_der_tilgungsstufen(self):
        """Verhaltensneutral: jeder Typ aus TYP_CHOICES ist in TILGUNGSSTUFE_JE_TYP (sonst wuerde der Filter ihn verbergen)."""
        typen = {kuerzel for kuerzel, _ in MietSollstellung.TYP_CHOICES}
        # 'bk_abrechnung' (6c-1) ist als Typ bekannt, die Tilgung (TILGUNGSSTUFE_JE_TYP, Typrang) folgt mit der Verbuchung in 6c-2;
        # bis dahin gibt es keine BK-Nachzahlung und die Tilgung ignorierte sie wie jeden unbekannten Typ.
        self.assertEqual(typen - {'bk_abrechnung'}, set(TILGUNGSSTUFE_JE_TYP))
        # Die uebrigen Typen haengen an Constraints (Mahnung, Zahlung); ihr Verhalten decken die bestehenden Tilgungs-/OP-Tests ab.
        self.assertEqual({ss.pk for ss in _sperre_sollstellungen(self.mv.pk)}, {self.ss_bekannt.pk})
        self.assertEqual(self.ss_bekannt.typ, 'miete')
