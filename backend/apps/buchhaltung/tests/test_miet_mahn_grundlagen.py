"""Stufe 4d-1: Grundlagen und Riegel fuer das Mieter-Mahnwesen (Design 4d, Tests T1-T4, T-R1-T-R4).

Enthalten: Werktage/Verzugsbeginn (T1), strenger Basiszins je Halbjahr (T2), Aufschlag (T3),
Wirksamkeitsdatum der Tilgung (T4), Felder schuldner_typ/vermieter_unternehmer inkl. Vorbelegung,
die typ='miete'-Riegel an allen D6-Stellen, der WEG-Filter debitor_typ (D5) und der
Zwischenspeicher mahnstufe/letzte_mahnung_am. Neue Nebenforderungs-Typen gibt es noch nicht
(4d-2): die Riegel werden mit direkt per ORM gesetzten Typen geprueft.
"""
import importlib
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.apps import apps as django_apps
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from apps.buchhaltung.models import (
    Basiszinssatz, Buchung, MahnEinstellung, MietSollstellung, MietZahlungZuordnung, OffenerPosten,
)
from apps.buchhaltung.services import mahnwesen
from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services.basiszins_service import (
    BasiszinsFehlt, basiszins_fuer_halbjahr, halbjahresbeginn,
)
from apps.buchhaltung.services.miet_sollstellung_service import (
    SollstellungBereitsVorhanden, ba_text, legt_miet_sollstellung_an, plane_miet_sollstellung,
)
from apps.buchhaltung.services.miet_verzug_regeln import (
    verzugszins_aufschlag, wirksamkeitsdatum_tilgung,
)
from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr
from apps.buchhaltung.services.werktage import (
    BundeslandFehlt, bankarbeitstag_vorher, dritter_werktag, ist_feiertag, ist_werktag, verzug_ab,
)
from apps.buchhaltung.tests.miet_basis import D, MietBasis
from apps.buchhaltung.tests.miet_lastschrift_hilfen import EINZUG, FEB, MAERZ, LsBasis
from apps.personen.models import Mietstaffel
from apps.personen.services.miet_sperren import letzte_gestellte_leistung_bis, vertrag_sperrfehler


# ---------------------------------------------------------------------------
# T1: Werktage / verzug_ab
# ---------------------------------------------------------------------------

class WerktageTest(SimpleTestCase):

    def test_dienstag_01_06_2027_dritter_werktag_03_06_verzug_ab_04_06(self):
        self.assertEqual(dritter_werktag(date(2027, 6, 1), 'BY'), date(2027, 6, 3))
        self.assertEqual(verzug_ab(date(2027, 6, 1), 'BY'), date(2027, 6, 4))

    def test_donnerstag_01_07_2027_wochenende_uebersprungen(self):
        # 01.07. (Do), 02.07. (Fr), Sa/So zaehlen nicht, 05.07. (Mo) = 3. Werktag.
        self.assertEqual(dritter_werktag(date(2027, 7, 1), 'BY'), date(2027, 7, 5))
        self.assertEqual(verzug_ab(date(2027, 7, 1), 'BY'), date(2027, 7, 6))

    def test_samstag_ist_nie_werktag(self):
        samstag = date(2027, 7, 3)
        self.assertEqual(samstag.weekday(), 5)
        self.assertFalse(ist_werktag(samstag, 'HE'))
        # faellig am Samstag: Zaehlung beginnt am naechsten Werktag (Mo 05.07., Di, Mi 07.07.)
        self.assertEqual(dritter_werktag(samstag, 'HE'), date(2027, 7, 7))

    def test_24_und_31_12_sind_werktage(self):
        self.assertTrue(ist_werktag(date(2027, 12, 24), 'BY'))   # Freitag
        self.assertTrue(ist_werktag(date(2027, 12, 31), 'BY'))   # Freitag
        # 24.12. (1), 25./26. Feiertag + Wochenende, 27.12. (2), 28.12. (3)
        self.assertEqual(dritter_werktag(date(2027, 12, 24), 'BY'), date(2027, 12, 28))

    def test_feiertag_im_fenster_verschiebt_bayern_dreikoenig(self):
        # 01.01.2027 Fr (Neujahr), 04.01. (1), 05.01. (2), 06.01. = Heilige Drei Koenige NUR in BY.
        self.assertEqual(dritter_werktag(date(2027, 1, 1), 'BY'), date(2027, 1, 7))
        self.assertEqual(dritter_werktag(date(2027, 1, 1), 'HE'), date(2027, 1, 6))

    def test_feiertag_im_fenster_fronleichnam_by_und_he_aber_nicht_be(self):
        # Fronleichnam 2027 = Do 27.05.; faellig Mi 26.05.: 26. (1), 28. (2), 31. (3) bei BY/HE
        self.assertEqual(dritter_werktag(date(2027, 5, 26), 'BY'), date(2027, 5, 31))
        self.assertEqual(dritter_werktag(date(2027, 5, 26), 'HE'), date(2027, 5, 31))
        self.assertEqual(dritter_werktag(date(2027, 5, 26), 'BE'), date(2027, 5, 28))

    def test_allerheiligen_01_11_2027_nur_in_by(self):
        # Mo 01.11.2027: BY Feiertag -> 02., 03., 04.11.; HE -> 01., 02., 03.11.
        self.assertEqual(dritter_werktag(date(2027, 11, 1), 'BY'), date(2027, 11, 4))
        self.assertEqual(dritter_werktag(date(2027, 11, 1), 'HE'), date(2027, 11, 3))

    def test_ostern_abhaengig_karfreitag_und_ostermontag(self):
        # 2027: Karfreitag 26.03., Ostermontag 29.03.; faellig Fr 26.03.: 30.03. (1), 31.03. (2), 01.04. (3)
        self.assertTrue(ist_feiertag(date(2027, 3, 26), 'NW'))
        self.assertTrue(ist_feiertag(date(2027, 3, 29), 'NW'))
        self.assertEqual(dritter_werktag(date(2027, 3, 26), 'NW'), date(2027, 4, 1))

    def test_rueckwirkend_korrekt_nicht_nur_um_heute(self):
        # 2020: 01.05. (Fr) Feiertag -> 04., 05., 06.05.; Karfreitag 2020 = 10.04., Ostermontag 13.04.
        self.assertEqual(dritter_werktag(date(2020, 5, 1), 'HE'), date(2020, 5, 6))
        self.assertTrue(ist_feiertag(date(2020, 4, 10), 'HE'))
        self.assertTrue(ist_feiertag(date(2020, 4, 13), 'HE'))
        self.assertEqual(verzug_ab(date(2020, 4, 10), 'HE'), date(2020, 4, 17))   # 14., 15., 16. = 3. Werktag

    def test_landesfeiertage_reformationstag_sn_und_bussbettag(self):
        self.assertTrue(ist_feiertag(date(2027, 10, 31), 'SN'))
        self.assertTrue(ist_feiertag(date(2027, 11, 17), 'SN'))
        self.assertFalse(ist_feiertag(date(2027, 11, 17), 'BY'))

    def test_bundesland_fehlt_harter_fehler_kein_fallback(self):
        for leer in ('', None, '  '):
            with self.assertRaises(BundeslandFehlt, msg=repr(leer)):
                dritter_werktag(date(2027, 6, 1), leer)
        with self.assertRaises(BundeslandFehlt):
            verzug_ab(date(2027, 6, 1), '')
        with self.assertRaises(BundeslandFehlt):
            bankarbeitstag_vorher(date(2027, 6, 7), None)
        with self.assertRaises(BundeslandFehlt):
            ist_werktag(date(2027, 6, 1), '')

    def test_unbekanntes_bundesland_harter_fehler(self):
        with self.assertRaises(BundeslandFehlt):
            dritter_werktag(date(2027, 6, 1), 'XX')
        self.assertIsInstance(BundeslandFehlt('x'), ValidationError)

    def test_kleinschreibung_wird_normalisiert(self):
        self.assertEqual(dritter_werktag(date(2027, 6, 1), 'by'), date(2027, 6, 3))


# ---------------------------------------------------------------------------
# T2: Basiszins je Halbjahr
# ---------------------------------------------------------------------------

class BasiszinsHalbjahrTest(TestCase):

    def setUp(self):
        Basiszinssatz.objects.create(gueltig_ab=date(2027, 1, 1), satz=D('1.27'), quelle='fiktiv')
        Basiszinssatz.objects.create(gueltig_ab=date(2027, 7, 1), satz=D('1.52'), quelle='fiktiv')

    def test_halbjahresbeginn(self):
        self.assertEqual(halbjahresbeginn(date(2027, 6, 30)), date(2027, 1, 1))
        self.assertEqual(halbjahresbeginn(date(2027, 7, 1)), date(2027, 7, 1))
        self.assertEqual(halbjahresbeginn(date(2027, 12, 31)), date(2027, 7, 1))

    def test_satz_je_halbjahr(self):
        self.assertEqual(basiszins_fuer_halbjahr(date(2027, 6, 14)), D('1.27'))
        self.assertEqual(basiszins_fuer_halbjahr(date(2027, 7, 12)), D('1.52'))

    def test_fehlender_eintrag_wirft_ohne_rueckfall_auf_aelteren_satz(self):
        Basiszinssatz.objects.filter(gueltig_ab=date(2027, 7, 1)).delete()
        with self.assertRaises(BasiszinsFehlt) as ctx:
            basiszins_fuer_halbjahr(date(2027, 7, 12))
        self.assertIn('01.07.2027', str(ctx.exception))
        self.assertIsInstance(ctx.exception, ValidationError)

    def test_eintrag_mitten_im_halbjahr_zaehlt_nicht(self):
        Basiszinssatz.objects.filter(gueltig_ab=date(2027, 7, 1)).update(gueltig_ab=date(2027, 7, 15))
        with self.assertRaises(BasiszinsFehlt):
            basiszins_fuer_halbjahr(date(2027, 7, 20))

    def test_negativer_satz_zulaessig(self):
        Basiszinssatz.objects.create(gueltig_ab=date(2028, 1, 1), satz=D('-0.88'), quelle='fiktiv')
        self.assertEqual(basiszins_fuer_halbjahr(date(2028, 3, 1)), D('-0.88'))


class BasiszinsTabelleLeerTest(TestCase):
    """Keine Migration seedet Basiszinssaetze (ungepruefte Werte liegen nur als Fixture-Datei bereit)."""

    def test_tabelle_leer_dann_basiszins_fehlt(self):
        self.assertEqual(Basiszinssatz.objects.count(), 0)
        with self.assertRaises(BasiszinsFehlt):
            basiszins_fuer_halbjahr(date(2027, 6, 14))


# ---------------------------------------------------------------------------
# T3: Aufschlag, T4: Wirksamkeitsdatum
# ---------------------------------------------------------------------------

class AufschlagTest(SimpleTestCase):

    def test_unternehmer_mit_unternehmer_vermieter_9(self):
        self.assertEqual(verzugszins_aufschlag('unternehmer', True), D('9.00'))

    def test_unternehmer_mit_privatem_vermieter_5(self):
        self.assertEqual(verzugszins_aufschlag('unternehmer', False), D('5.00'))

    def test_verbraucher_5_auch_bei_unternehmer_vermieter(self):
        self.assertEqual(verzugszins_aufschlag('verbraucher', True), D('5.00'))
        self.assertEqual(verzugszins_aufschlag('verbraucher', False), D('5.00'))

    def test_fehlender_schuldnertyp_harter_fehler(self):
        for leer in (None, '', 'firma'):
            with self.assertRaises(ValidationError, msg=repr(leer)):
                verzugszins_aufschlag(leer, True)


class WirksamkeitsdatumTest(SimpleTestCase):

    def test_verbraucher_minus_ein_bankarbeitstag_montag_wird_freitag(self):
        gutschrift = date(2027, 6, 7)
        self.assertEqual(gutschrift.weekday(), 0)
        wirksam = wirksamkeitsdatum_tilgung('verbraucher', gutschrift, 'BY')
        self.assertEqual(wirksam, date(2027, 6, 4))
        self.assertEqual(wirksam, verzug_ab(date(2027, 6, 1), 'BY'))       # = verzug_ab -> zinsfrei

    def test_unternehmer_gutschriftsdatum(self):
        self.assertEqual(wirksamkeitsdatum_tilgung('unternehmer', date(2027, 6, 7), 'BY'), date(2027, 6, 7))

    def test_verbraucher_ueberspringt_feiertag_und_wochenende(self):
        # Di 18.05.2027, Pfingstmontag 17.05. -> Fr 14.05.2027
        self.assertEqual(wirksamkeitsdatum_tilgung('verbraucher', date(2027, 5, 18), 'BY'), date(2027, 5, 14))

    def test_verbraucher_beispiel_21_06_wirkt_ab_18_06(self):
        # Design Abschnitt 8, Variante Verbraucher: Zahlung Mo 21.06.2027 wirkt ab Fr 18.06.
        self.assertEqual(wirksamkeitsdatum_tilgung('verbraucher', date(2027, 6, 21), 'BY'), date(2027, 6, 18))

    def test_bankarbeitstag_vorher_zaehlt_das_datum_selbst_nie(self):
        self.assertEqual(bankarbeitstag_vorher(date(2027, 6, 2), 'BY'), date(2027, 6, 1))
        self.assertEqual(bankarbeitstag_vorher(date(2027, 6, 5), 'BY'), date(2027, 6, 4))   # Sa -> Fr

    def test_fehlender_schuldnertyp_oder_bundesland_harter_fehler(self):
        with self.assertRaises(ValidationError):
            wirksamkeitsdatum_tilgung(None, date(2027, 6, 7), 'BY')
        with self.assertRaises(BundeslandFehlt):
            wirksamkeitsdatum_tilgung('verbraucher', date(2027, 6, 7), '')


# ---------------------------------------------------------------------------
# Felder: schuldner_typ, vermieter_unternehmer, Zwischenspeicher
# ---------------------------------------------------------------------------

class FelderTest(MietBasis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.mv = self.neuer_vertrag()

    def test_defaults(self):
        self.assertIsNone(self.mv.schuldner_typ)
        self.assertFalse(self.objekt.vermieter_unternehmer)

    def test_api_liefert_und_speichert_schuldner_typ(self):
        antwort = self.client.get(f'/api/v1/mietvertraege/{self.mv.id}/')
        self.assertEqual(antwort.status_code, 200)
        self.assertIsNone(antwort.json()['schuldner_typ'])
        antwort = self.client.patch(
            f'/api/v1/mietvertraege/{self.mv.id}/', {'schuldner_typ': 'unternehmer'}, format='json',
        )
        self.assertEqual(antwort.status_code, 200, antwort.content)
        self.mv.refresh_from_db()
        self.assertEqual(self.mv.schuldner_typ, 'unternehmer')

    def test_api_lehnt_unbekannten_schuldner_typ_ab(self):
        antwort = self.client.patch(
            f'/api/v1/mietvertraege/{self.mv.id}/', {'schuldner_typ': 'firma'}, format='json',
        )
        self.assertEqual(antwort.status_code, 400)

    def test_schuldner_typ_aendern_ist_auch_nach_sollstellung_moeglich(self):
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        antwort = self.client.patch(
            f'/api/v1/mietvertraege/{self.mv.id}/', {'schuldner_typ': 'verbraucher'}, format='json',
        )
        self.assertEqual(antwort.status_code, 200, antwort.content)

    def test_api_objekt_vermieter_unternehmer(self):
        antwort = self.client.get(f'/api/v1/objekte/{self.objekt.id}/')
        self.assertEqual(antwort.status_code, 200)
        self.assertIs(antwort.json()['vermieter_unternehmer'], False)
        antwort = self.client.patch(
            f'/api/v1/objekte/{self.objekt.id}/', {'vermieter_unternehmer': True}, format='json',
        )
        self.assertEqual(antwort.status_code, 200, antwort.content)
        self.objekt.refresh_from_db()
        self.assertTrue(self.objekt.vermieter_unternehmer)

    def test_zwischenspeicher_defaults_an_sollstellung(self):
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        ss.refresh_from_db()
        self.assertEqual((ss.mahnstufe, ss.letzte_mahnung_am), (0, None))

    def test_backfill_vorbelegung_gewerbe_unternehmer_sonst_verbraucher_idempotent(self):
        from apps.objekte.models import Einheit
        from apps.personen.models import Mietvertrag, Person
        migration = importlib.import_module('apps.personen.migrations.0033_mietvertrag_schuldner_typ_backfill')
        wohnung = Einheit.objects.create(objekt=self.objekt, einheit_nr='W1', einheit_typ='Wohnung', lage='1. OG')
        mv_wohnung = Mietvertrag.objects.create(
            einheit=wohnung, mieter=Person.objects.create(person_typ='200', nachname='Wohn'),
            beginn=date(2027, 1, 1), kaltmiete=D('500.00'),
        )
        mv_bestaetigt = self.neuer_vertrag()
        Mietvertrag.objects.filter(pk=mv_bestaetigt.pk).update(schuldner_typ='verbraucher')
        editor = SimpleNamespace(connection=SimpleNamespace(alias='default'))
        migration.vorbelegen(django_apps, editor)
        migration.vorbelegen(django_apps, editor)
        stand = {m.pk: m.schuldner_typ for m in Mietvertrag.objects.all()}
        self.assertEqual(stand[self.mv.pk], 'unternehmer')            # Einheitentyp Gewerbe
        self.assertEqual(stand[mv_wohnung.pk], 'verbraucher')         # Wohnung
        self.assertEqual(stand[mv_bestaetigt.pk], 'verbraucher')      # nicht ueberschrieben


# ---------------------------------------------------------------------------
# T-R2: typ='miete'-Riegel (Sperren, Dublette, hat_miet_sollstellungen)
# ---------------------------------------------------------------------------

class _NebenforderungMixin:
    """Legt eine Sollstellung mit Nebenforderungs-Typ direkt per ORM an (ohne Service/Buchung).

    Seit 4d-2 verlangen die Check-Constraints den Bezug je Typ: Mahngebuehr/Verzugszinsen eine Mahnung,
    Ruecklastschriftgebuehr eine Zahlung (Basis mit ``neue_zahlung``).
    """

    def nebenforderung(self, mv=None, typ='mahngebuehr', periode=date(2027, 12, 1), brutto='2.50', faellig=None):
        from apps.buchhaltung.models import Mahnlauf, Mahnung
        mv = mv or self.mv
        brutto = D(brutto)
        bezug = {}
        if typ in ('mahngebuehr', 'verzugszinsen'):
            lauf = Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.user)
            bezug['mahnung'] = Mahnung.objects.create(
                lauf=lauf, personenkonto=mv.personenkonto, mahnstufe=1, offene_posten_summe=D('1428.00'),
            )
        elif typ == 'ruecklastschriftgebuehr':
            bezug['bezug_zahlung'] = self.neue_zahlung('10.00', mv=mv)
        return MietSollstellung.objects.create(
            objekt=self.objekt, mietvertrag=mv, personenkonto=mv.personenkonto, typ=typ,
            periode=periode, leistung_von=periode, leistung_bis=periode, tage_anteil=0, tage_monat=31,
            faellig_am=faellig or periode, opos_nr=naechste_opos_nr(self.objekt),
            umsatzsteuer_option=False, ust_satz=D('0'), objekt_ust_pflichtig=True,
            versteuerung_objekt='soll', buchungsmethode='ist',
            kaltmiete_monat=D('0'), nk_monat=D('0'),
            summe_netto=brutto, summe_ust=D('0'), summe_brutto=brutto, erstellt_von=self.user, **bezug,
        )


class TypMieteRiegelTest(_NebenforderungMixin, MietBasis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.mv = self.neuer_vertrag()

    # --- hat_miet_sollstellungen / Sperren ------------------------------------------------
    def test_nebenforderung_allein_zaehlt_nicht_in_hat_miet_sollstellungen(self):
        self.nebenforderung(typ='mahngebuehr')
        self.nebenforderung(typ='verzugszinsen', periode=date(2028, 1, 1))
        self.assertFalse(self.mv.hat_miet_sollstellungen())
        self.assertFalse(self.objekt._hat_miet_sollstellungen())
        self.assertIsNone(letzte_gestellte_leistung_bis(self.mv))

    def test_miete_zaehlt_weiterhin(self):
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        self.assertTrue(self.mv.hat_miet_sollstellungen())
        self.assertTrue(self.objekt._hat_miet_sollstellungen())
        self.assertEqual(letzte_gestellte_leistung_bis(self.mv), date(2027, 2, 28))

    def test_nebenforderung_sperrt_keine_vertragsaenderung(self):
        self.nebenforderung()
        antwort = self.client.patch(
            f'/api/v1/mietvertraege/{self.mv.id}/',
            {'beginn': '2026-12-01', 'kaltmiete': '1100.00', 'umsatzsteuer_option': False}, format='json',
        )
        self.assertEqual(antwort.status_code, 200, antwort.content)

    def test_nebenforderung_sperrt_keine_objekt_steuerfelder(self):
        self.nebenforderung()
        antwort = self.client.patch(
            f'/api/v1/objekte/{self.objekt.id}/', {'versteuerung': 'ist'}, format='json',
        )
        self.assertEqual(antwort.status_code, 200, antwort.content)

    def test_nebenforderung_mit_spaeter_periode_sperrt_staffel_und_ende_nicht(self):
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        self.nebenforderung(periode=date(2027, 12, 1))                    # leistung_bis 2027-12-01
        # Staffel in den Zeitraum der Nebenforderung (nach der gestellten Miete) bleibt zulaessig ...
        Mietstaffel(mietvertrag=self.mv, gueltig_ab=date(2027, 6, 1), kaltmiete=D('1100.00')).full_clean()
        # ... ebenso ein Vertragsende nach der zuletzt gestellten MIETE (nicht nach der Nebenforderung).
        self.mv.ende = date(2027, 3, 31)
        self.assertEqual(vertrag_sperrfehler(self.mv), {})
        # Gegenprobe: Staffel im gestellten Mietzeitraum bleibt gesperrt.
        with self.assertRaises(ValidationError):
            Mietstaffel(mietvertrag=self.mv, gueltig_ab=date(2027, 2, 1), kaltmiete=D('1100.00')).full_clean()
        self.mv.ende = date(2027, 2, 15)
        self.assertIn('ende', vertrag_sperrfehler(self.mv))

    # --- Dublettenpruefung ----------------------------------------------------------------
    def test_dublettenpruefung_greift_fuer_miete(self):
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        with self.assertRaises(SollstellungBereitsVorhanden):
            plane_miet_sollstellung(self.mv, FEB)

    def test_dublettenpruefung_ignoriert_nebenforderung_gleicher_periode(self):
        self.nebenforderung(periode=FEB, faellig=FEB)
        plan = plane_miet_sollstellung(self.mv, FEB)                    # kein SollstellungBereitsVorhanden
        self.assertIsNotNone(plan)
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)    # DB-Unique gilt nur fuer typ 'miete'
        self.assertEqual(ss.typ, 'miete')

    # --- _BA_TEXT-Schutz ---------------------------------------------------------------------
    def test_ba_text_kennt_nebenforderungen_und_wirft_nie_keyerror(self):
        self.assertEqual(ba_text('015'), 'Miete')
        self.assertEqual(ba_text('016'), 'Nebenkostenvorauszahlung')
        self.assertEqual(ba_text('023'), 'Mahngebühr')
        self.assertEqual(ba_text('024'), 'Verzugszinsen')
        self.assertEqual(ba_text('941'), 'Rücklastschriftgebühr')
        self.assertEqual(ba_text('999'), 'BA 999')
        self.assertTrue({'023', '024', '941'} <= set(ss_service._BA_TEXT))


# ---------------------------------------------------------------------------
# T-R2/T9: Lastschrift zieht nur typ='miete'
# ---------------------------------------------------------------------------

class LastschriftTypMieteTest(_NebenforderungMixin, LsBasis):

    def test_kandidatenbetrag_ohne_nebenforderung(self):
        ss = self.sollstellung(FEB)
        self.nebenforderung(typ='mahngebuehr', periode=MAERZ, faellig=FEB, brutto='2.50')
        self.nebenforderung(typ='verzugszinsen', periode=date(2027, 4, 1), faellig=FEB, brutto='4.02')
        ergebnis = self.lauf_vorschau()
        self.assertEqual(len(ergebnis.positionen), 1)
        self.assertEqual(D(ergebnis.positionen[0]['betrag']), ss.summe_brutto)
        self.assertEqual(ergebnis.summe, D('1428.00'))

    def test_vertrag_nur_mit_nebenforderung_ist_kein_kandidat(self):
        self.nebenforderung(typ='ruecklastschriftgebuehr', periode=FEB, faellig=FEB, brutto='5.00')
        ergebnis = self.lauf_vorschau()
        self.assertEqual(ergebnis.positionen, [])
        self.assertEqual(ergebnis.ausgeschlossen, [])
        self.assertEqual(ergebnis.ohne_mandat, [])

    def test_lauf_tilgt_nur_die_miete(self):
        ss = self.sollstellung(FEB)
        neben = self.nebenforderung(typ='mahngebuehr', periode=MAERZ, faellig=FEB, brutto='2.50')
        lauf = self.lauf()
        zahlung = self.zahlung_zu(lauf)
        self.assertEqual(zahlung.betrag, D('1428.00'))
        ss.refresh_from_db()
        neben.refresh_from_db()
        self.assertEqual(ss.ist_betrag, D('1428.00'))
        self.assertEqual(neben.ist_betrag, D('0'))
        self.assertFalse(MietZahlungZuordnung.objects.filter(sollstellung=neben).exists())

    # --- Helfer -------------------------------------------------------------------------------
    def sollstellung(self, periode):
        return legt_miet_sollstellung_an(self.mv, periode, user=self.user)

    def lauf_vorschau(self):
        from apps.buchhaltung.services.miet_lastschrift_service import kandidaten
        return kandidaten(self.objekt, EINZUG)


# ---------------------------------------------------------------------------
# T-R3: WEG-Mahnlauf nur fuer Eigentuemerkonten (D5)
# ---------------------------------------------------------------------------

class WegMahnlaufDebitorFilterTest(MietBasis):

    def test_mieterkonto_mit_ueberfaelligem_op_taucht_im_weg_lauf_nicht_auf(self):
        mv = self.neuer_vertrag()
        stichtag = date(2027, 9, 30)
        MahnEinstellung.objects.create(objekt=self.objekt, mahngebuehr=D('7.50'), anzahl_mahnstufen=2)
        faellig = stichtag - timedelta(days=60)
        buchung = Buchung.objects.create(
            objekt=self.objekt, betrag=D('350.00'), buchungsdatum=faellig, buchungstext='Miete',
        )
        OffenerPosten.objects.create(
            buchung=buchung, personenkonto=mv.personenkonto, betrag_ursprung=D('350.00'),
            betrag_offen=D('350.00'), faellig_ab=faellig,
        )
        self.assertEqual(mv.personenkonto.debitor_typ, 'mieter')
        vorschau = mahnwesen.simuliere_mahnlauf(str(self.objekt.pk), stichtag)
        self.assertEqual(vorschau['anzahl'], 0)
        self.assertEqual(vorschau['mahnungen'], [])
