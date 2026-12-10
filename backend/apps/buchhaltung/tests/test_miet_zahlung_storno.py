"""Stufe 4a-2: Storno, Zuordnung aufheben, Guthaben verrechnen, J2-Guthaben-Uebersicht (T7, T8, T6-Verrechnung)."""
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import Buchung, MietSollstellung, MietSollstellungPosition, MietZahlung
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.services.miet_zahlung_service import (
    KontoFehltImWirtschaftsjahr, hebe_zuordnung_auf, miet_guthaben_uebersicht, storniere_miet_zahlung,
    verrechne_guthaben,
)
from apps.buchhaltung.tests.miet_basis import D, SERVICE, HEUTE, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import (
    FEB, MAERZ, Z1, Z2, Z3, IstBasis, ZahlungsBasis,
)
from apps.konten.models import Konto
from apps.objekte.models import Objekt


class _IstDreiZahlungen(IstBasis):
    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()
        self.z1 = self.zahle('500.00', Z1)
        self.z2 = self.zahle('500.00', Z2)
        self.z3 = self.zahle('428.00', Z3)


# ---------------------------------------------------------------------------
# T7: Storno
# ---------------------------------------------------------------------------

class StornoIstTest(_IstDreiZahlungen):

    def storniere_alle(self):
        for z in (self.z3, self.z2, self.z1):
            storniere_miet_zahlung(z, 'Fehlbuchung', self.user)

    def test_t7_storno_alle_summen_null_ist_betrag_null(self):
        self.storniere_alle()
        for nr in ('41500', '41600', '1776', '18000'):
            self.assertEqual(self.konto_saldo(nr), D('0.00'), nr)
        self.assertEqual(self.pk_saldo(), D('0.00'))
        ss = self.ss_neu(self.ss)
        self.assertEqual((ss.ist_betrag, ss.status, ss.status_cached), (D('0.00'), 'offen', 'offen'))
        for pos in MietSollstellungPosition.objects.filter(sollstellung=ss):
            self.assertEqual(pos.ist_betrag_split, D('0.00'))
        for z in (self.z1, self.z2, self.z3):
            z.refresh_from_db()
            self.assertEqual((z.status, z.betrag_zugeordnet, z.guthaben), ('storniert', D('0.00'), D('0.00')))
            self.assertEqual((z.storniert_grund, z.storniert_von_id), ('Fehlbuchung', self.user.id))
            self.assertIsNotNone(z.storniert_am)

    def test_t7_gegenbuchungen_je_original(self):
        storniere_miet_zahlung(self.z1, 'Fehlbuchung', self.user)
        originale = Buchung.objects.filter(miet_zahlung=self.z1, storno_von__isnull=True)
        self.assertEqual(originale.count(), 5)                       # Kopf + 4 Teilbuchungen
        for orig in originale:
            gegen = orig.stornobuchungen.get()
            self.assertEqual((gegen.buchungsart.nr, gegen.miet_zahlung_id, gegen.betrag), ('098', self.z1.id, orig.betrag))
            self.assertIsNone(gegen.miet_sollstellung_id)
            self.assertEqual((gegen.soll_konto_id is None, gegen.haben_konto_id is None),
                             (orig.haben_konto_id is None, orig.soll_konto_id is None))
            self.assertEqual((gegen.steuer_kz, gegen.ust_satz, gegen.personenkonto_id),
                             (orig.steuer_kz, orig.ust_satz, orig.personenkonto_id))
            self.assertEqual((gegen.buchungsdatum, gegen.status), (HEUTE, 'festgeschrieben'))
            self.assertEqual(gegen.belegnr, orig.belegnr)
        kopf_gegen = self.z1.buchung.stornobuchungen.get()
        self.assertEqual((kopf_gegen.haben_konto.kontonummer, kopf_gegen.soll_konto), ('18000', None))
        self.z1.refresh_from_db()
        self.assertEqual(self.z1.storno_buchung_id, kopf_gegen.id)
        # Teil-Gegenbuchung: Soll Erloes/1776, Haben None (PK)
        for gegen in Buchung.objects.filter(miet_zahlung=self.z1, storno_von__parent_buchung=self.z1.buchung):
            self.assertIsNone(gegen.haben_konto)
            self.assertIn(gegen.soll_konto.kontonummer, ('41500', '41600', '1776'))

    def test_t7_nach_storno_ist_die_sollstellung_stornierbar(self):
        with self.assertRaises(ValidationError):
            storniere_miet_sollstellung(self.ss, self.user, 'zu frueh')
        self.storniere_alle()
        ss = storniere_miet_sollstellung(self.ss, self.user, 'falsch')
        self.assertEqual(ss.status, 'storniert')

    def test_nur_aktive_zahlung_und_grund_pflicht(self):
        with self.assertRaises(ValidationError):
            storniere_miet_zahlung(self.z1, '  ', self.user)
        storniere_miet_zahlung(self.z1, 'x', self.user)
        anzahl = Buchung.objects.count()
        with self.assertRaises(ValidationError):
            storniere_miet_zahlung(self.z1, 'nochmal', self.user)
        self.assertEqual(Buchung.objects.count(), anzahl)

    def test_storno_nach_teilzahlung_laesst_andere_zahlungen_stehen(self):
        storniere_miet_zahlung(self.z2, 'x', self.user)
        ss = self.ss_neu(self.ss)
        self.assertEqual((ss.ist_betrag, ss.status), (D('928.00'), 'teilbezahlt'))
        self.assertEqual(self.pk_saldo(), D('0.00'))      # Ist: Kopf- und Teil-Gegenbuchungen heben sich auf
        self.assertEqual(self.konto_saldo('41500'), D('1000.00') - D('420.17'))
        # die Zahlungen 1 und 3 sind unberuehrt
        self.z1.refresh_from_db()
        self.assertEqual(self.z1.status, 'aktiv')

    def test_storno_stornierte_zuordnungen_markiert(self):
        storniere_miet_zahlung(self.z1, 'Fehlbuchung', self.user)
        zu = self.zuordnungen(self.z1, aktiv=False)
        self.assertEqual(len(zu), 2)
        for z in zu:
            self.assertEqual((z.storno_grund, z.storniert_von_id), ('Fehlbuchung', self.user.id))
            self.assertIsNotNone(z.storniert_am)
        self.assertEqual(self.zuordnungen(self.z1), [])

    def test_storno_strikt_im_stornojahr_fehlt_konto_dann_fehler_und_nichts_geschrieben(self):
        wj28 = lege_wj(self.objekt, 2028, mit_konten=False)
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='18000', kontoname='Bank')
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='41600', kontoname='NK')
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='1776', kontoname='USt')      # 41500 fehlt
        anzahl = Buchung.objects.count()
        with mock.patch(f'{SERVICE}._heute', return_value=date(2028, 1, 10)):
            with self.assertRaises(KontoFehltImWirtschaftsjahr):
                storniere_miet_zahlung(self.z1, 'x', self.user)
        self.assertEqual(Buchung.objects.count(), anzahl)
        self.z1.refresh_from_db()
        self.assertEqual((self.z1.status, self.z1.betrag_zugeordnet), ('aktiv', D('500.00')))
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('1428.00'))
        self.assertEqual(len(self.zuordnungen(self.z1)), 2)

    def test_storno_im_folgejahr_bucht_dort(self):
        wj28 = lege_wj(self.objekt, 2028, mit_konten=True)
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='18000', kontoname='Bank')
        with mock.patch(f'{SERVICE}._heute', return_value=date(2028, 1, 10)):
            storniere_miet_zahlung(self.z1, 'x', self.user)
        gegen = Buchung.objects.filter(miet_zahlung=self.z1, storno_von__isnull=False)
        self.assertEqual({(g.buchungsdatum, g.wirtschaftsjahr_id) for g in gegen}, {(date(2028, 1, 10), wj28.id)})
        self.assertEqual(self.konto_saldo('41500', wj28), D('-220.17'))
        self.assertEqual(self.konto_saldo('41500', self.wj), D('1000.00'))

    def test_storno_in_abgeschlossenem_jahr_abgelehnt(self):
        self.wj.status = 'abgeschlossen'
        self.wj.save()
        with self.assertRaises(ValidationError):
            storniere_miet_zahlung(self.z1, 'x', self.user)
        self.z1.refresh_from_db()
        self.assertEqual(self.z1.status, 'aktiv')


class StornoSollUndKontoumsatzTest(ZahlungsBasis):

    def test_soll_storno_kopf_gegenbuchung_keine_teile(self):
        ss = self.sollstellung()
        z = self.zahle('1428.00', Z1)
        storniere_miet_zahlung(z, 'falsch', self.user)
        self.assertEqual(Buchung.objects.filter(miet_zahlung=z).count(), 2)       # Kopf + Gegenbuchung
        self.assertEqual(self.pk_saldo(), D('-1428.00'))                          # Sollstellung wieder offen
        self.assertEqual(self.ss_neu(ss).ist_betrag, D('0.00'))
        self.assertEqual(self.konto_saldo('18000'), D('0.00'))

    def test_t7_sollstellungsstorno_dreht_keine_zahlungsbuchung(self):
        ss = self.sollstellung()
        z = self.zahle('1428.00', Z1)
        storniere_miet_zahlung(z, 'falsch', self.user)
        zahlungs_buchungen = list(Buchung.objects.filter(miet_zahlung=z).values_list('id', flat=True))
        storniere_miet_sollstellung(ss, self.user, 'falsch')
        self.assertEqual(
            sorted(Buchung.objects.filter(miet_zahlung=z).values_list('id', flat=True)), sorted(zahlungs_buchungen),
        )
        self.assertFalse(Buchung.objects.filter(miet_zahlung__isnull=False, miet_sollstellung__isnull=False).exists())
        self.assertEqual(self.pk_saldo(), D('0.00'))

    def test_kontoumsatz_wird_geloest_und_ist_wieder_erfassbar(self):
        self.sollstellung()
        ku = self.neuer_kontoumsatz('1428.00', Z1)
        z = self.zahle('1428.00', Z1, kontoumsatz=ku)
        storniere_miet_zahlung(z, 'falsch zugeordnet', self.user)
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id, ku.verbucht_am, ku.verbucht_von_id), ('importiert', None, None, None))
        z.refresh_from_db()
        self.assertIsNone(z.kontoumsatz_id)
        z2 = self.zahle('1428.00', Z1, kontoumsatz=ku)        # erneut erfassbar
        self.assertEqual(MietZahlung.objects.filter(status='aktiv').count(), 1)
        self.assertEqual(z2.kontoumsatz_id, ku.id)

    def test_erkannter_kontoumsatz_faellt_auf_erkannt_zurueck(self):
        self.sollstellung()
        ku = self.neuer_kontoumsatz('1428.00', Z1)
        ku.status, ku.erkennungs_quelle, ku.erkennungs_konfidenz = 'erkannt', 'iban_ev', D('1.00')
        ku.save()
        z = self.zahle('1428.00', Z1, kontoumsatz=ku)
        storniere_miet_zahlung(z, 'x', self.user)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'erkannt')

    def test_guthaben_zahlung_storno(self):
        z = self.zahle('300.00', Z1)               # keine Sollstellung -> 100 % Guthaben
        storniere_miet_zahlung(z, 'x', self.user)
        self.assertEqual(self.pk_saldo(), D('0.00'))
        self.assertEqual(self.konto_saldo('18000'), D('0.00'))


# ---------------------------------------------------------------------------
# T8: Zuordnung aufheben
# ---------------------------------------------------------------------------

class ZuordnungAufhebenTest(_IstDreiZahlungen):

    def test_t8_kopf_bleibt_guthaben_gleich_betrag_teilbuchungen_gegengebucht(self):
        z = hebe_zuordnung_auf(self.z1, 'falsche Sollstellung', self.user)
        self.assertEqual(z.status, 'aktiv')
        z.refresh_from_db()
        self.assertEqual((z.betrag_zugeordnet, z.guthaben), (D('0.00'), D('500.00')))
        self.assertIsNone(z.storno_buchung_id)
        self.assertFalse(z.buchung.stornobuchungen.exists())                      # Kopf bleibt
        teile = Buchung.objects.filter(miet_zahlung=z, parent_buchung=z.buchung)
        self.assertEqual(teile.count(), 4)
        for t in teile:
            self.assertEqual(t.stornobuchungen.count(), 1)
        self.assertEqual(self.zuordnungen(z), [])
        self.assertEqual(len(self.zuordnungen(z, aktiv=False)), 2)
        ss = self.ss_neu(self.ss)
        self.assertEqual((ss.ist_betrag, ss.status), (D('928.00'), 'teilbezahlt'))
        # Hauptbuch: Bank 500 bleibt, Erloese nur noch aus Z2/Z3, Guthaben 500 auf dem PK
        self.assertEqual(-self.konto_saldo('18000'), D('1428.00'))
        self.assertEqual(self.konto_saldo('41600'), D('0.00'))
        self.assertEqual(self.pk_saldo(), D('500.00'))

    def test_aufheben_dann_neu_zuordnen_per_verrechnung(self):
        hebe_zuordnung_auf(self.z1, 'neu', self.user)
        verrechne_guthaben(self.z1, self.user, verrechnungsdatum=date(2027, 3, 1))
        self.z1.refresh_from_db()
        self.assertEqual(self.z1.guthaben, D('0.00'))
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('1428.00'))
        self.assertEqual(self.pk_saldo(), D('0.00'))

    def test_ohne_aktive_zuordnung_oder_inaktive_zahlung_fehler(self):
        hebe_zuordnung_auf(self.z1, 'x', self.user)
        with self.assertRaises(ValidationError):
            hebe_zuordnung_auf(self.z1, 'nochmal', self.user)
        storniere_miet_zahlung(self.z2, 'x', self.user)
        with self.assertRaises(ValidationError):
            hebe_zuordnung_auf(self.z2, 'x', self.user)
        with self.assertRaises(ValidationError):
            hebe_zuordnung_auf(self.z3, '', self.user)

    def test_aufheben_soll_methode(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(versteuerung='soll')
        mv = self.neuer_vertrag()
        ss = self.sollstellung(mv=mv)
        z = self.zahle('1428.00', Z1, mv=mv)
        anzahl = Buchung.objects.count()
        hebe_zuordnung_auf(z, 'x', self.user)
        self.assertEqual(Buchung.objects.count(), anzahl)         # Soll: keine Hauptbuchung
        z.refresh_from_db()
        self.assertEqual(z.guthaben, D('1428.00'))
        self.assertEqual(self.ss_neu(ss).ist_betrag, D('0.00'))


# ---------------------------------------------------------------------------
# T6: Verrechnung
# ---------------------------------------------------------------------------

class VerrechnungTest(ZahlungsBasis):

    def ueberzahlung(self, methode):
        Objekt.objects.filter(pk=self.objekt.pk).update(versteuerung=methode)
        self.sollstellung(FEB)
        self.z = self.zahle('1500.00', Z1)
        self.folge = self.sollstellung(MAERZ)
        self.anzahl = Buchung.objects.count()

    def test_t6_ist_verrechnung_bucht_anteilig_zum_verrechnungsdatum(self):
        self.ueberzahlung('ist')
        z = verrechne_guthaben(self.z, self.user, verrechnungsdatum=date(2027, 3, 3))
        self.assertEqual((z.betrag_zugeordnet, z.guthaben), (D('1500.00'), D('0.00')))
        # 016 zuerst: 72 von 238 -> USt q(72*38/238)=11,50 / netto 60,50
        zu, = [x for x in self.zuordnungen(z) if x.verrechnet_am]
        self.assertEqual((zu.position.ba.nr, zu.betrag, zu.netto_teil, zu.ust_teil, zu.verrechnet_am),
                         ('016', D('72.00'), D('60.50'), D('11.50'), date(2027, 3, 3)))
        neu = Buchung.objects.filter(miet_zahlung=z).order_by('-erstellt_am')[:2]
        self.assertEqual(Buchung.objects.count(), self.anzahl + 2)
        self.assertEqual(sorted((b.haben_konto.kontonummer, b.betrag) for b in neu),
                         [('1776', D('11.50')), ('41600', D('60.50'))])
        for b in neu:
            self.assertEqual((b.buchungsdatum, b.parent_buchung_id, b.miet_zahlung_id, b.soll_konto),
                             (date(2027, 3, 3), None, z.id, None))      # eigenstaendig, ohne Parent
            self.assertIsNone(b.miet_sollstellung_id)
            self.assertEqual((b.steuer_kz, b.ust_satz, b.buchungsart.nr), ('ust_pflichtig', D('19.00'), '016'))
        self.assertEqual(self.ss_neu(self.folge).ist_betrag, D('72.00'))
        self.assertEqual(self.pk_saldo(), D('0.00'))     # Guthaben aufgebraucht (Ist: Sollstellungen nur im Nebenbuch)
        self.assertEqual(self.konto_saldo('41600'), D('260.50'))

    def test_t6_soll_verrechnung_bucht_nichts(self):
        self.ueberzahlung('soll')
        z = verrechne_guthaben(self.z, self.user, verrechnungsdatum=date(2027, 3, 3))
        self.assertEqual(Buchung.objects.count(), self.anzahl)
        self.assertEqual(z.guthaben, D('0.00'))
        self.assertEqual(self.ss_neu(self.folge).ist_betrag, D('72.00'))
        zu = [x for x in self.zuordnungen(z) if x.verrechnet_am][0]
        self.assertEqual((zu.betrag, zu.netto_teil, zu.ust_teil), (D('72.00'), D('60.50'), D('11.50')))
        self.assertIsNone(zu.buchung_netto)

    def test_verrechnung_ohne_guthaben_oder_offene_sollstellung(self):
        self.sollstellung(FEB)
        z = self.zahle('1428.00', Z1)
        with self.assertRaises(ValidationError) as ctx:
            verrechne_guthaben(z, self.user, verrechnungsdatum=Z2)
        self.assertIn('kein Guthaben', ctx.exception.messages[0])
        z2 = self.zahle('100.00', Z2)         # alles bezahlt -> Guthaben, aber nichts offen
        with self.assertRaises(ValidationError) as ctx:
            verrechne_guthaben(z2, self.user, verrechnungsdatum=Z3)
        self.assertIn('keine offene Sollstellung', ctx.exception.messages[0])

    def test_verrechnungsdatum_nicht_vor_zahlung_und_wj_offen(self):
        self.ueberzahlung('ist')
        with self.assertRaises(ValidationError):
            verrechne_guthaben(self.z, self.user, verrechnungsdatum=date(2027, 2, 1))
        with self.assertRaises(ValidationError):
            verrechne_guthaben(self.z, self.user, verrechnungsdatum=date(2028, 1, 5))      # kein WJ 2028

    def test_verrechnung_konto_im_jahr_des_verrechnungsdatums_strikt(self):
        self.ueberzahlung('ist')
        wj28 = lege_wj(self.objekt, 2028, mit_konten=False)
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='41600', kontoname='NK')
        # 1776 fehlt in 2028
        anzahl = Buchung.objects.count()
        with self.assertRaises(KontoFehltImWirtschaftsjahr):
            verrechne_guthaben(self.z, self.user, verrechnungsdatum=date(2028, 1, 5))
        self.assertEqual(Buchung.objects.count(), anzahl)
        self.z.refresh_from_db()
        self.assertEqual(self.z.guthaben, D('72.00'))
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='1776', kontoname='USt')
        verrechne_guthaben(self.z, self.user, verrechnungsdatum=date(2028, 1, 5))
        self.assertEqual(self.konto_saldo('41600', wj28), D('60.50'))

    def test_explizite_sollstellung_bei_verrechnung(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(versteuerung='soll')
        self.sollstellung(FEB)
        z = self.zahle('1500.00', Z1)
        april = self.sollstellung(date(2027, 4, 1))
        maerz = self.sollstellung(MAERZ)
        verrechne_guthaben(z, self.user, verrechnungsdatum=date(2027, 4, 2), sollstellungs_ids=[april.id])
        self.assertEqual((self.ss_neu(april).ist_betrag, self.ss_neu(maerz).ist_betrag), (D('72.00'), D('0.00')))

    def test_storno_dreht_verrechnungen_mit(self):
        self.ueberzahlung('ist')
        verrechne_guthaben(self.z, self.user, verrechnungsdatum=date(2027, 3, 3))
        storniere_miet_zahlung(self.z, 'alles falsch', self.user)
        for nr in ('41500', '41600', '1776', '18000'):
            self.assertEqual(self.konto_saldo(nr), D('0.00'), nr)
        self.assertEqual(self.ss_neu(self.folge).ist_betrag, D('0.00'))
        self.assertEqual(MietSollstellung.objects.filter(ist_betrag__gt=0).count(), 0)
        self.assertEqual(self.zuordnungen(self.z), [])
        self.assertEqual(self.pk_saldo(), D('0.00'))


# ---------------------------------------------------------------------------
# J2: Guthaben-Uebersicht
# ---------------------------------------------------------------------------

class GuthabenUebersichtTest(IstBasis):

    def test_liste_nur_vertraege_mit_ust_option(self):
        self.sollstellung(FEB)
        z = self.zahle('1500.00', Z1)
        ohne_option = self.neuer_vertrag(option=False)
        self.zahle('300.00', Z2, mv=ohne_option)           # Guthaben, aber steuerfrei -> nicht gelistet
        liste = miet_guthaben_uebersicht(self.objekt, date(2027, 2, 28))
        self.assertEqual(len(liste), 1)
        g = liste[0]
        self.assertEqual((g.zahlung_id, g.mietvertrag_id, g.guthaben, g.betrag, g.zahlungsdatum, g.ust_satz),
                         (z.id, self.mv.id, D('72.00'), D('1500.00'), Z1, D('19.00')))
        self.assertEqual((g.kontonummer, g.vertragsnummer, g.buchungsmethode),
                         (self.mv.personenkonto.kontonummer, self.mv.vertragsnummer, 'ist'))

    def test_stichtag_vor_zahlung_leer(self):
        self.sollstellung(FEB)
        self.zahle('1500.00', Z1)
        self.assertEqual(miet_guthaben_uebersicht(self.objekt, date(2027, 2, 9)), [])

    def test_nach_verrechnung_und_storno_nicht_mehr_gelistet_aber_stichtag_historisch(self):
        self.sollstellung(FEB)
        z = self.zahle('1500.00', Z1)
        self.sollstellung(MAERZ)
        verrechne_guthaben(z, self.user, verrechnungsdatum=date(2027, 3, 3))
        self.assertEqual(miet_guthaben_uebersicht(self.objekt, date(2027, 3, 31)), [])
        historisch = miet_guthaben_uebersicht(self.objekt, date(2027, 2, 28))
        self.assertEqual([g.guthaben for g in historisch], [D('72.00')])
        # Storno nach dem Stichtag: zum Stichtag war das Guthaben noch da
        jetzt = datetime(2027, 4, 5, 12, 0, tzinfo=timezone.utc)
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 4, 5)), \
                mock.patch('django.utils.timezone.now', return_value=jetzt):
            storniere_miet_zahlung(z, 'x', self.user)
        self.assertEqual([g.guthaben for g in miet_guthaben_uebersicht(self.objekt, date(2027, 2, 28))], [D('72.00')])
        self.assertEqual(miet_guthaben_uebersicht(self.objekt, date(2027, 4, 30)), [])
