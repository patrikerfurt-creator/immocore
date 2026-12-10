"""Stufe 4d-2: Nebenforderungen des Mieters (Design 4d, Abschnitt 4; Tests T5, T6, Constraints, Storno-Guards,
Saldo-/Kontoauszug-/OP-Listen-Invariante).

Nebenforderung = MietSollstellung eigenen Typs (mahngebuehr / verzugszinsen / ruecklastschriftgebuehr),
angelegt nur ueber ``lege_nebenforderung_an``. Soll-Methode: Buchung bei Entstehung (PK an Ertragskonto),
Ist-Methode: erst bei Zahlung. Steuerschluessel immer ``nicht_steuerbar``.
"""
from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from apps.buchhaltung.models import (
    Buchung, Mahnlauf, Mahnung, MietSollstellung, MietZahlung, MietZahlungZuordnung,
)
from apps.buchhaltung.services.miet_op_service import offene_posten_miete
from apps.buchhaltung.services.miet_sollstellung_service import (
    NEBENFORDERUNG_BA, NEBENFORDERUNG_KONTO, SollstellungBereitsVorhanden, lege_nebenforderung_an, legt_miet_sollstellung_an,
    storniere_miet_sollstellung, storniere_nebenforderung,
)
from apps.buchhaltung.services.miet_sollstellungslauf_service import fuehre_aus, storniere_lauf
from apps.buchhaltung.tests.miet_basis import D, lege_wj
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import (
    JUNI, MAHNDATUM, NfIstBasis, NfSollBasis,
)
from apps.buchhaltung.tests.miet_zahlung_hilfen import FEB
from apps.konten.models import Konto
from apps.konten.services.personenkonto_service import baue_kontoauszug, saldi_je_personenkonto

# ---------------------------------------------------------------------------
# T5: Soll-Methode
# ---------------------------------------------------------------------------

class NebenforderungSollTest(NfSollBasis):

    def test_t5_mahngebuehr_genau_eine_buchung(self):
        ss = self.gebuehr()
        buchungen = list(Buchung.objects.filter(miet_sollstellung=ss))
        self.assertEqual(len(buchungen), 1)
        b = buchungen[0]
        self.assertIsNone(b.soll_konto)
        self.assertEqual(b.haben_konto.kontonummer, '41940')
        self.assertEqual(b.haben_konto.wirtschaftsjahr, self.wj)
        self.assertEqual(b.personenkonto, self.mv.personenkonto)
        self.assertEqual((b.betrag, b.buchungsart.nr), (D('2.50'), '023'))
        self.assertEqual(b.steuer_kz, 'nicht_steuerbar')
        self.assertIsNone(b.ust_satz)
        self.assertEqual(b.belegnr, ss.opos_nr)
        self.assertEqual((b.buchungsdatum, b.belegdatum), (MAHNDATUM, MAHNDATUM))
        self.assertEqual((b.status, b.miet_zahlung_id, b.storno_von_id), ('festgeschrieben', None, None))
        self.assertEqual(b.buchungstext, f'Mahngebühr 14.06.2027 {self.mv.vertragsnummer}')

    def test_t5_felder_der_sollstellung(self):
        m = self.neue_mahnung()
        ss = self.gebuehr(mahnung=m)
        self.assertEqual((ss.typ, ss.mahnung_id, ss.bezug_zahlung_id, ss.lauf_id), ('mahngebuehr', m.id, None, None))
        self.assertEqual((ss.periode, ss.leistung_von, ss.leistung_bis, ss.faellig_am),
                         (JUNI, MAHNDATUM, MAHNDATUM, MAHNDATUM))
        self.assertEqual((ss.tage_anteil, ss.tage_monat), (0, 30))
        self.assertEqual((ss.kaltmiete_monat, ss.nk_monat), (D('0'), D('0')))
        self.assertEqual((ss.umsatzsteuer_option, ss.ust_satz), (False, D('0')))
        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto, ss.ist_betrag), (D('2.50'), D('0'), D('2.50'), D('0')))
        self.assertEqual((ss.buchungsmethode, ss.versteuerung_objekt, ss.objekt_ust_pflichtig), ('soll', 'soll', True))
        self.assertEqual((ss.status, ss.status_cached), ('offen', 'offen'))
        self.assertEqual(len(ss.opos_nr), 15)
        pos, = ss.positionen.all()
        self.assertEqual((pos.ba.nr, pos.erloeskonto.kontonummer, pos.ust_konto, pos.ust_satz),
                         ('023', '41940', None, None))
        self.assertEqual((pos.netto, pos.ust_betrag, pos.brutto), (D('2.50'), D('0'), D('2.50')))

    def test_t5_saldo_zusaetzlich_minus_2_50(self):
        self.assertEqual(self.saldo(), D('0'))
        self.gebuehr()
        self.assertEqual(self.saldo(), D('-2.50'))
        self.sollstellung(JUNI)
        self.assertEqual(self.saldo(), D('-1430.50'))
        self.assertEqual(self.pk_saldo(), D('-1430.50'))      # Hauptbuch: PK im Soll (Miete + Gebuehr)

    def test_typen_konten_und_ba_je_typ(self):
        z = self.neue_zahlung('10.00')
        for typ, ba, konto in (('verzugszinsen', '024', '49800'), ('ruecklastschriftgebuehr', '941', '41941')):
            bezug = {'mahnung': self.neue_mahnung()} if typ == 'verzugszinsen' else {'bezug_zahlung': z}
            ss = lege_nebenforderung_an(self.mv, typ, D('4.02'), MAHNDATUM, self.user, **bezug)
            b, = Buchung.objects.filter(miet_sollstellung=ss)
            self.assertEqual((b.buchungsart.nr, b.haben_konto.kontonummer, b.steuer_kz, b.ust_satz, b.soll_konto),
                             (ba, konto, 'nicht_steuerbar', None, None), typ)
            self.assertEqual(ss.positionen.get().ba.nr, ba)
        self.assertEqual(NEBENFORDERUNG_BA, {'mahngebuehr': '023', 'verzugszinsen': '024', 'ruecklastschriftgebuehr': '941'})
        self.assertEqual(NEBENFORDERUNG_KONTO,
                         {'mahngebuehr': '41940', 'verzugszinsen': '49800', 'ruecklastschriftgebuehr': '41941'})

    def test_konto_wird_strikt_im_wj_geloest_nicht_ueber_ba_default(self):
        # 49800 fehlt im Kontenrahmen -> harter Fehler mit Hinweis, nichts geschrieben (kein Fallback auf BA-Default)
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='49800').delete()
        vorher = (MietSollstellung.objects.count(), Buchung.objects.count())
        with self.assertRaisesMessage(ValidationError, 'Konto 49800'):
            self.zinsen()
        self.assertEqual((MietSollstellung.objects.count(), Buchung.objects.count()), vorher)

    def test_validierung_betrag_typ_user_bezug(self):
        m = self.neue_mahnung()
        for betrag in ('0', '-1.00', '2.505'):
            with self.assertRaises(ValidationError, msg=betrag):
                lege_nebenforderung_an(self.mv, 'mahngebuehr', D(betrag), MAHNDATUM, self.user, mahnung=m)
        with self.assertRaises(ValidationError):
            lege_nebenforderung_an(self.mv, 'mahngebuehr', 'abc', MAHNDATUM, self.user, mahnung=m)
        with self.assertRaises(TypeError):
            lege_nebenforderung_an(self.mv, 'mahngebuehr', 2.5, MAHNDATUM, self.user, mahnung=m)
        with self.assertRaises(ValidationError):                      # Typ 'miete' ist keine Nebenforderung
            lege_nebenforderung_an(self.mv, 'miete', D('2.50'), MAHNDATUM, self.user, mahnung=m)
        with self.assertRaises(ValidationError):
            lege_nebenforderung_an(self.mv, 'mahngebuehr', D('2.50'), MAHNDATUM, None, mahnung=m)
        with self.assertRaises(ValidationError):                      # ohne Mahnung
            lege_nebenforderung_an(self.mv, 'mahngebuehr', D('2.50'), MAHNDATUM, self.user)
        with self.assertRaises(ValidationError):                      # RLG ohne Zahlung
            lege_nebenforderung_an(self.mv, 'ruecklastschriftgebuehr', D('2.50'), MAHNDATUM, self.user)
        with self.assertRaises(ValidationError):                      # Mahnung eines fremden Mieterkontos
            lege_nebenforderung_an(self.mv, 'mahngebuehr', D('2.50'), MAHNDATUM, self.user,
                                   mahnung=self.neue_mahnung(self.neuer_vertrag()))
        self.assertEqual(MietSollstellung.objects.count(), 0)

    def test_wj_fehlt_oder_abgeschlossen_nichts_geschrieben(self):
        with self.assertRaises(ValidationError):
            lege_nebenforderung_an(self.mv, 'mahngebuehr', D('2.50'), date(2028, 1, 10), self.user,
                                   mahnung=self.neue_mahnung())
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        with self.assertRaises(ValidationError):
            self.gebuehr()
        self.assertEqual((MietSollstellung.objects.count(), Buchung.objects.count()), (0, 0))

    def test_opos_nr_wie_bei_miete_fortlaufend(self):
        miete = self.sollstellung(FEB)
        nf = self.gebuehr()
        self.assertNotEqual(miete.opos_nr, nf.opos_nr)
        self.assertEqual(nf.opos_nr[:6], miete.opos_nr[:6])
        self.assertEqual(int(nf.opos_nr[6:14]), int(miete.opos_nr[6:14]) + 1)


# ---------------------------------------------------------------------------
# T6: Ist-Methode
# ---------------------------------------------------------------------------

class NebenforderungIstTest(NfIstBasis):

    def test_t6_bei_entstehung_keine_buchung(self):
        vorher = Buchung.objects.count()
        ss = self.gebuehr()
        self.assertEqual(Buchung.objects.count(), vorher)
        self.assertFalse(Buchung.objects.filter(miet_sollstellung=ss).exists())
        self.assertEqual(ss.buchungsmethode, 'ist')
        self.assertEqual(self.saldo(), D('-2.50'))                 # Nebenbuch zaehlt trotzdem
        self.assertEqual(self.pk_saldo(), D('0'))

    def test_t6_bei_zahlung_teilbuchung_pk_an_41940(self):
        ss = self.gebuehr()
        z = self.zahle('2.50', date(2027, 6, 21))
        teile = list(Buchung.objects.filter(miet_zahlung=z, parent_buchung=z.buchung))
        self.assertEqual(len(teile), 1)
        t = teile[0]
        self.assertIsNone(t.soll_konto)
        self.assertEqual((t.haben_konto.kontonummer, t.personenkonto), ('41940', self.mv.personenkonto))
        self.assertEqual((t.betrag, t.buchungsart.nr, t.steuer_kz, t.ust_satz), (D('2.50'), '023', 'nicht_steuerbar', None))
        self.assertEqual((t.miet_zahlung_id, t.miet_sollstellung_id, t.parent_buchung_id), (z.id, None, z.buchung_id))
        self.assertEqual((t.buchungsdatum, t.belegnr), (date(2027, 6, 21), z.buchung.belegnr))
        self.assertEqual(t.buchungstext, f'Zahlung Mahngebühr 14.06.2027 {self.mv.vertragsnummer}')
        zu, = MietZahlungZuordnung.objects.filter(zahlung=z)
        self.assertEqual((zu.tilgungsstufe, zu.betrag, zu.netto_teil, zu.ust_teil, zu.sollstellung_id),
                         ('kosten', D('2.50'), D('2.50'), D('0'), ss.id))
        self.assertEqual(zu.buchung_netto_id, t.id)
        self.assertIsNone(zu.buchung_ust_id)
        ss.refresh_from_db()
        self.assertEqual((ss.ist_betrag, ss.status, ss.status_cached), (D('2.50'), 'ausgeglichen', 'ausgeglichen'))
        self.assertEqual(self.konto_saldo('41940'), D('2.50'))

    def test_teilzahlung_einer_nebenforderung_nie_ust(self):
        self.zinsen('4.02')
        z = self.zahle('1.00', date(2027, 6, 21))
        t, = Buchung.objects.filter(miet_zahlung=z, parent_buchung=z.buchung)
        self.assertEqual((t.betrag, t.haben_konto.kontonummer, t.steuer_kz, t.ust_satz), (D('1.00'), '49800', 'nicht_steuerbar', None))
        zu, = MietZahlungZuordnung.objects.filter(zahlung=z)
        self.assertEqual((zu.netto_teil, zu.ust_teil, zu.tilgungsstufe), (D('1.00'), D('0'), 'zinsen'))

    def test_konto_im_zahlungsjahr_strikt_fehlt_dann_fehler_und_nichts_geschrieben(self):
        from apps.buchhaltung.services.miet_zahlung_service import KontoFehltImWirtschaftsjahr
        self.gebuehr()
        wj28 = lege_wj(self.objekt, 2028)                          # ohne 41940 (Kontenrahmen nicht nachgezogen)
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='18000', kontoname='Bank', kontoart='standard')
        vorher = (Buchung.objects.count(), MietZahlung.objects.count(), MietZahlungZuordnung.objects.count())
        with self.assertRaises(KontoFehltImWirtschaftsjahr):
            self.zahle('2.50', date(2028, 1, 10), bank=Konto.objects.get(wirtschaftsjahr=wj28, kontonummer='18000'))
        self.assertEqual(
            (Buchung.objects.count(), MietZahlung.objects.count(), MietZahlungZuordnung.objects.count()), vorher,
        )


# ---------------------------------------------------------------------------
# Constraints (DB)
# ---------------------------------------------------------------------------

class NebenforderungConstraintTest(NfSollBasis):

    def roh(self, **kw):
        """Roh-ORM-Anlage einer Nebenforderung/Miete (umgeht den Service, prueft die DB-Constraints)."""
        felder = dict(
            objekt=self.objekt, mietvertrag=self.mv, personenkonto=self.mv.personenkonto, typ='mahngebuehr',
            periode=JUNI, leistung_von=JUNI, leistung_bis=JUNI, tage_anteil=0, tage_monat=30, faellig_am=JUNI,
            opos_nr=f'9999{MietSollstellung.objects.count():011d}', umsatzsteuer_option=False, ust_satz=D('0'),
            objekt_ust_pflichtig=True, versteuerung_objekt='soll', buchungsmethode='ist',
            kaltmiete_monat=D('0'), nk_monat=D('0'), summe_netto=D('2.50'), summe_ust=D('0'),
            summe_brutto=D('2.50'), erstellt_von=self.user,
        )
        felder.update(kw)
        with transaction.atomic():
            return MietSollstellung.objects.create(**felder)

    def test_check_mahnung_je_typ(self):
        m = self.neue_mahnung()
        with self.assertRaises(IntegrityError):                          # Mahngebuehr ohne Mahnung
            self.roh(typ='mahngebuehr')
        with self.assertRaises(IntegrityError):                          # Verzugszinsen ohne Mahnung
            self.roh(typ='verzugszinsen')
        with self.assertRaises(IntegrityError):                          # Miete MIT Mahnung
            self.roh(typ='miete', mahnung=m, summe_netto=D('100'), summe_brutto=D('100'))
        with self.assertRaises(IntegrityError):                          # RLG MIT Mahnung (und ohne Zahlung)
            self.roh(typ='ruecklastschriftgebuehr', mahnung=m)
        self.assertEqual(self.roh(typ='mahngebuehr', mahnung=m).typ, 'mahngebuehr')

    def test_check_bezug_zahlung_je_typ(self):
        z = self.neue_zahlung('10.00')
        with self.assertRaises(IntegrityError):                          # RLG ohne Zahlung
            self.roh(typ='ruecklastschriftgebuehr')
        with self.assertRaises(IntegrityError):                          # Mahngebuehr MIT Zahlung
            self.roh(typ='mahngebuehr', mahnung=self.neue_mahnung(), bezug_zahlung=z)
        with self.assertRaises(IntegrityError):                          # Miete MIT Zahlung
            self.roh(typ='miete', bezug_zahlung=z, summe_netto=D('100'), summe_brutto=D('100'))
        self.assertEqual(self.roh(typ='ruecklastschriftgebuehr', bezug_zahlung=z).typ, 'ruecklastschriftgebuehr')

    def test_check_nebenforderung_ohne_ust_und_ohne_lauf(self):
        m = self.neue_mahnung()
        with self.assertRaises(IntegrityError):                          # USt > 0 (Option True, brutto = netto + ust)
            self.roh(typ='mahngebuehr', mahnung=m, umsatzsteuer_option=True, summe_netto=D('2.00'),
                     summe_ust=D('0.50'), summe_brutto=D('2.50'))
        mietlauf = self._mietlauf()
        with self.assertRaises(IntegrityError):                          # Nebenforderung mit Lauf
            self.roh(typ='mahngebuehr', mahnung=m, lauf=mietlauf)

    def _mietlauf(self):
        from apps.buchhaltung.models import MietSollstellungslauf
        return MietSollstellungslauf.objects.create(objekt=self.objekt, periode=FEB, erstellt_von=self.user)

    def test_unique_je_mahnung_und_typ_hart_und_nach_storno_wieder_moeglich(self):
        m = self.neue_mahnung()
        erste = self.gebuehr(mahnung=m)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.gebuehr(mahnung=m)
        self.assertEqual(MietSollstellung.objects.filter(mahnung=m).count(), 1)
        self.zinsen(mahnung=m)                                            # anderer Typ derselben Mahnung: ok
        storniere_nebenforderung(erste, self.user, 'Korrektur')
        zweite = self.gebuehr(mahnung=m)                                  # nach Storno wieder moeglich
        self.assertNotEqual(zweite.id, erste.id)

    def test_unique_ruecklastschriftgebuehr_je_zahlung(self):
        z = self.neue_zahlung('10.00')
        lege_nebenforderung_an(self.mv, 'ruecklastschriftgebuehr', D('3.00'), MAHNDATUM, self.user, bezug_zahlung=z)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                lege_nebenforderung_an(self.mv, 'ruecklastschriftgebuehr', D('2.00'), MAHNDATUM, self.user,
                                       bezug_zahlung=z)

    def test_unique_vertrag_periode_nur_fuer_miete(self):
        self.sollstellung(JUNI)
        with self.assertRaises(IntegrityError):                          # zweite aktive Miete derselben Periode
            self.roh(typ='miete', periode=JUNI, summe_netto=D('100'), summe_brutto=D('100'))
        # Nebenforderungen derselben Periode (auch mehrere) sind zulaessig, ebenso eine Miete nach ihnen
        self.gebuehr()
        self.gebuehr()                                                    # andere Mahnung, gleiche Periode
        self.assertEqual(MietSollstellung.objects.filter(mietvertrag=self.mv, periode=JUNI).count(), 3)
        # Gegenprobe: eine andere Periode laeuft durch, also blockiert wirklich nur das Unique
        self.roh(typ='miete', periode=date(2027, 9, 1), summe_netto=D('100'), summe_brutto=D('100'))
        legt_miet_sollstellung_an(self.mv, date(2027, 7, 1), user=self.user)
        self.gebuehr(datum=date(2027, 7, 12))
        with self.assertRaises(SollstellungBereitsVorhanden):             # Dublette der Miete Juli bleibt verboten
            legt_miet_sollstellung_an(self.mv, date(2027, 7, 1), user=self.user)

    def test_typ_feld_fasst_laengsten_typ(self):
        z = self.neue_zahlung('10.00')
        nf = lege_nebenforderung_an(self.mv, 'ruecklastschriftgebuehr', D('3.00'), MAHNDATUM, self.user, bezug_zahlung=z)
        nf.refresh_from_db()
        self.assertEqual(nf.typ, 'ruecklastschriftgebuehr')
        self.assertGreater(len('ruecklastschriftgebuehr'), 20)         # 23 Zeichen: Verbreiterung war noetig


# ---------------------------------------------------------------------------
# Storno-Guards
# ---------------------------------------------------------------------------

class NebenforderungStornoGuardTest(NfSollBasis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_storniere_miet_sollstellung_lehnt_nebenforderung_ab(self):
        ss = self.gebuehr()
        with self.assertRaisesMessage(ValidationError, 'nicht einzeln storniert'):
            storniere_miet_sollstellung(ss, self.user, 'x')
        ss.refresh_from_db()
        self.assertIsNone(ss.storniert_am)
        self.assertEqual(Buchung.objects.filter(miet_sollstellung=ss).count(), 1)     # keine Gegenbuchung

    def test_rest_storno_endpunkt_400(self):
        ss = self.gebuehr()
        antwort = self.client.post(f'/api/v1/miet-sollstellungen/{ss.id}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(antwort.status_code, 400, antwort.content)
        self.assertIn('error', antwort.data)
        ss.refresh_from_db()
        self.assertIsNone(ss.storniert_am)

    def test_miete_storno_unveraendert_ueber_alten_weg(self):
        miete = self.sollstellung(FEB)
        storniere_miet_sollstellung(miete, self.user, 'x')
        miete.refresh_from_db()
        self.assertIsNotNone(miete.storniert_am)

    def test_storniere_nebenforderung_nur_fuer_nebenforderungen(self):
        miete = self.sollstellung(FEB)
        with self.assertRaises(ValidationError):
            storniere_nebenforderung(miete, self.user, 'x')
        miete.refresh_from_db()
        self.assertIsNone(miete.storniert_am)

    def test_storno_soll_gegenbuchung_nicht_steuerbar_saldo_null(self):
        ss = self.gebuehr()
        self.assertEqual(self.saldo(), D('-2.50'))
        storniere_nebenforderung(ss, self.user, 'Irrtum')
        ss.refresh_from_db()
        self.assertEqual((ss.status, ss.status_cached), ('storniert', 'storniert'))
        orig, gegen = Buchung.objects.filter(miet_sollstellung=ss).order_by('erstellt_am')
        self.assertEqual(gegen.storno_von_id, orig.id)
        self.assertEqual((gegen.soll_konto.kontonummer, gegen.haben_konto, gegen.personenkonto, gegen.betrag),
                         ('41940', None, self.mv.personenkonto, D('2.50')))
        self.assertEqual((gegen.steuer_kz, gegen.ust_satz, gegen.buchungsart.nr), ('nicht_steuerbar', None, '098'))
        self.assertEqual(self.saldo(), D('0'))
        self.assertEqual(self.pk_saldo(), D('0'))
        self.assertEqual(self.konto_saldo('41940'), D('0'))

    def test_storno_nur_ohne_zahlung(self):
        ss = self.gebuehr()
        z = self.zahle('2.50', date(2027, 6, 21))
        with self.assertRaisesMessage(ValidationError, 'Zahlungen zugeordnet'):
            storniere_nebenforderung(ss, self.user, 'x')
        from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
        storniere_miet_zahlung(z, 'Fehlbuchung', self.user)
        storniere_nebenforderung(ss, self.user, 'jetzt ok')
        ss.refresh_from_db()
        self.assertIsNotNone(ss.storniert_am)

    def test_mietlauf_storno_beruehrt_nebenforderung_nicht(self):
        fuehre_aus(self.objekt, FEB, self.user)
        lauf = self.objekt.miet_sollstellungslaeufe.get(periode=FEB, status='commited')
        nf = self.gebuehr(datum=date(2027, 2, 20))
        storniere_lauf(lauf, self.user, 'Test')
        nf.refresh_from_db()
        self.assertIsNone(nf.storniert_am)
        self.assertEqual(self.saldo(), D('-2.50'))

    def test_manuelle_buchungsaenderung_der_nebenforderungsbuchung_gesperrt(self):
        from apps.buchhaltung.services.miet_sollstellung_service import pruefe_buchung_manuell_aenderbar
        ss = self.gebuehr()
        b = Buchung.objects.get(miet_sollstellung=ss)
        with self.assertRaises(ValidationError):
            pruefe_buchung_manuell_aenderbar(b)


# ---------------------------------------------------------------------------
# Saldo-, Kontoauszug- und OP-Listen-Invariante (T-R4)
# ---------------------------------------------------------------------------

class _Invariante:
    def pruefe_invariante(self):
        aktive = MietZahlung.objects.filter(mietvertrag=self.mv, status='aktiv')
        summe_zahlungen = sum((z.betrag for z in aktive), D('0.00'))
        summe_ist = sum((ss.ist_betrag for ss in MietSollstellung.objects.filter(mietvertrag=self.mv, storniert_am__isnull=True)),
                        D('0.00'))
        summe_guthaben = sum((z.guthaben for z in aktive), D('0.00'))
        self.assertEqual(summe_zahlungen, summe_ist + summe_guthaben)
        offen = sum((ss.summe_brutto - ss.ist_betrag
                     for ss in MietSollstellung.objects.filter(mietvertrag=self.mv, storniert_am__isnull=True)), D('0.00'))
        self.assertEqual(self.saldo(), -offen + summe_guthaben)
        return offen, summe_guthaben


class NebenforderungInvarianteTest(_Invariante, NfIstBasis):

    def setUp(self):
        super().setUp()
        self.miete = self.sollstellung(JUNI)
        self.gebuehr_ss = self.gebuehr()
        self.zins_ss = self.zinsen()

    def test_invariante_ueber_mehrere_zahlungen_und_ueberzahlung(self):
        self.assertEqual(self.pruefe_invariante(), (D('1434.52'), D('0')))
        self.zahle('700.00', date(2027, 6, 21))
        self.assertEqual(self.pruefe_invariante(), (D('734.52'), D('0')))
        self.assertEqual(self.saldo(), D('-734.52'))
        z2 = self.zahle('900.00', date(2027, 6, 25))
        offen, guthaben = self.pruefe_invariante()
        self.assertEqual((offen, guthaben, self.saldo()), (D('0.00'), D('165.48'), D('165.48')))
        self.assertEqual(z2.guthaben, D('165.48'))

    def test_op_liste_zeigt_nebenforderungen_mit_typ(self):
        ergebnis = offene_posten_miete(self.objekt, date(2027, 6, 30))
        typen = {p['opos_nr']: p['typ'] for p in ergebnis['posten']}
        self.assertEqual(typen, {self.miete.opos_nr: 'miete', self.gebuehr_ss.opos_nr: 'mahngebuehr',
                                 self.zins_ss.opos_nr: 'verzugszinsen'})
        self.assertEqual(ergebnis['summe_gesamt']['rest'], D('1434.52'))
        self.zahle('6.52', date(2027, 6, 21))                       # tilgt Gebuehr + Zinsen (Kosten, Zinsen vor Miete)
        ergebnis = offene_posten_miete(self.objekt, date(2027, 6, 30))
        self.assertEqual([p['typ'] for p in ergebnis['posten']], ['miete'])
        self.assertEqual(ergebnis['summe_gesamt']['rest'], D('1428.00'))

    def test_kontoauszug_zeilen_mit_text_datum_und_saldo(self):
        auszug = baue_kontoauszug(self.mv.personenkonto)
        zeilen = {z['opos_nr']: z for z in auszug['positionen']}
        g = zeilen[self.gebuehr_ss.opos_nr]
        self.assertEqual((g['buchungstext'], g['buchungsdatum'], g['soll'], g['netto'], g['ust'], g['brutto']),
                         ('Mahngebühr 14.06.2027', '2027-06-14', 2.5, 2.5, 0.0, 2.5))
        self.assertEqual(g['sollstellungs_typ'], 'mahngebuehr')
        z = zeilen[self.zins_ss.opos_nr]
        self.assertEqual((z['buchungstext'], z['soll']), ('Verzugszinsen 14.06.2027', 4.02))
        m = zeilen[self.miete.opos_nr]
        self.assertEqual((m['buchungstext'], m['sollstellungs_typ']), ('Miete 06/2027', 'miete'))
        self.assertAlmostEqual(auszug['saldo_gesamt'], -1434.52, places=2)

    def test_saldo_je_typ_enthaelt_nebenforderungen(self):
        pk = self.mv.personenkonto
        je_typ = saldi_je_personenkonto([pk])[pk.id]['soll_je_typ']
        self.assertEqual(je_typ, {'miete': D('1428.00'), 'mahngebuehr': D('2.50'), 'verzugszinsen': D('4.02')})
