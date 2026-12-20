"""Phase 6c-1: neue Typen der Verbuchung - MietSollstellung typ 'bk_abrechnung' und MietZahlung quelle 'bk_erstattung'.

Constraints (Form der BK-Nachzahlung, Gutschrift ohne Bankbezug) und Guards gegen REST-Storno und freie Erfassung. Es wird noch nichts gebucht: die
Objekte werden hier direkt per ORM angelegt, die Buchungsfunktionen (``lege_bk_nachzahlung_an``/``lege_bk_gutschrift_an``) folgen in 6c-2.
"""
from datetime import date
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, MahnungMietPosten, MietSollstellung, MietZahlung
from apps.buchhaltung.serializers import MietZahlungSerializer
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung, storniere_miet_zahlung
from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import NfSollBasis
from apps.buchhaltung.tests.miet_zahlung_hilfen import Z1, ZahlungsBasis

SOLLSTELLUNGEN = '/api/v1/miet-sollstellungen/'
ZAHLUNGEN = '/api/v1/miet-zahlungen/'


class BKTypenBasis(NfSollBasis):

    def bk_ss(self, mv=None, **kw):
        """BK-Nachzahlung 200 netto + 38 USt (19 %) im Januar 2028, Ist-Methode (nur Nebenbuch, keine Hauptbuchung)."""
        mv = mv or self.mv
        daten = dict(
            objekt=self.objekt, mietvertrag=mv, personenkonto=mv.personenkonto, typ='bk_abrechnung', periode=date(2028, 1, 1),
            leistung_von=date(2028, 1, 15), leistung_bis=date(2028, 1, 15), tage_anteil=0, tage_monat=31, faellig_am=date(2028, 2, 14),
            opos_nr=naechste_opos_nr(self.objekt), umsatzsteuer_option=True, ust_satz=D('19.00'), objekt_ust_pflichtig=True,
            versteuerung_objekt='ist', buchungsmethode='ist', kaltmiete_monat=D('0.00'), nk_monat=D('0.00'),
            summe_netto=D('200.00'), summe_ust=D('38.00'), summe_brutto=D('238.00'), erstellt_von=self.user,
        )
        daten.update(kw)
        return MietSollstellung.objects.create(**daten)

    def fehler(self, **kw):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.bk_ss(**kw)

    def gutschrift(self, **kw):
        return self.neue_zahlung(quelle='bk_erstattung', **kw)


class SollstellungConstraintTest(BKTypenBasis):

    def test_typ_ist_waehlbar_und_anlage_ok(self):
        ss = self.bk_ss()
        self.assertIn('bk_abrechnung', dict(MietSollstellung.TYP_CHOICES))
        self.assertEqual((ss.typ, ss.status, ss.summe_ust), ('bk_abrechnung', 'offen', D('38.00')))
        self.assertEqual(list(ss.bk_mieterabrechnungen.all()), [])

    def test_bk_darf_ust_tragen_andere_nebenforderung_nicht(self):
        self.bk_ss()                                                       # ck_miet_ss_nebenford_ohne_ust_lauf: bk_abrechnung erlaubt wie saldovortrag
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietSollstellung.objects.filter(pk=self.sollstellung().pk).update(typ='kaution_x', kaltmiete_monat=0, nk_monat=0)

    def test_nie_aus_einem_lauf(self):
        from apps.buchhaltung.models import MietSollstellungslauf
        lauf = MietSollstellungslauf.objects.create(objekt=self.objekt, periode=date(2028, 1, 1), erstellt_von=self.user)
        self.fehler(lauf=lauf)

    def test_keine_monatswerte(self):
        self.fehler(kaltmiete_monat=D('1.00'))
        self.fehler(nk_monat=D('1.00'))

    def test_kein_mahn_oder_zahlungsbezug_und_keine_vortrag_behandlung(self):
        self.fehler(bezug_zahlung=self.neue_zahlung())
        self.fehler(vortrag_ust_behandlung='bei_zahlung')
        self.fehler(mahnung=self.neue_mahnung())                           # ck_miet_ss_typ_mahnung greift ebenfalls

    def test_brutto_bleibt_positiv_und_brutto_gleich_netto_plus_ust(self):
        self.fehler(summe_netto=D('-1.00'), summe_ust=D('0.00'), summe_brutto=D('-1.00'), umsatzsteuer_option=False)
        self.fehler(summe_brutto=D('239.00'))

    def test_miete_bleibt_unveraendert_moeglich(self):
        ss = self.sollstellung()                                           # typ miete mit nk_monat > 0 und USt
        self.assertEqual((ss.typ, ss.nk_monat), ('miete', D('200.00')))


class ZahlungConstraintTest(BKTypenBasis):

    def test_quelle_waehlbar_und_hat_platz(self):
        z = self.gutschrift()
        self.assertIn('bk_erstattung', dict(MietZahlung.QUELLE_CHOICES))
        self.assertEqual(MietZahlung.objects.get(pk=z.pk).quelle, 'bk_erstattung')                  # 13 Zeichen: max_length 20
        self.assertEqual(MietZahlung._meta.get_field('quelle').max_length, 20)
        self.assertEqual(list(z.bk_mieterabrechnungen_gs.all()), [])

    def test_gutschrift_nie_mit_bankbezug(self):
        for extra in (dict(kontoumsatz=self.neuer_kontoumsatz()), dict(idempotenz_schluessel=uuid4())):
            with self.subTest(extra=list(extra)), self.assertRaises(IntegrityError), transaction.atomic():
                self.gutschrift(**extra)

    def test_gutschrift_nie_mit_lastschrift_oder_mandat(self):
        from apps.buchhaltung.models import LastschriftLauf
        lauf = LastschriftLauf.objects.create(
            objekt=self.objekt, quelle='miete', bezeichnung='Lauf', faelligkeitsdatum=date(2028, 2, 1), erstellt_von=self.user,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.gutschrift(lastschrift_lauf=lauf)

    def test_andere_quellen_duerfen_bankbezug_haben(self):
        z = self.neue_zahlung(quelle='ebanking', kontoumsatz=self.neuer_kontoumsatz())
        self.assertEqual(z.quelle, 'ebanking')


class StornoGuardTest(BKTypenBasis):

    def test_service_storno_der_bk_nachzahlung_ohne_freigabe_verboten(self):
        ss = self.bk_ss()
        with self.assertRaisesMessage(ValidationError, 'nur über den Storno der Betriebskostenabrechnung'):
            storniere_miet_sollstellung(ss, self.user, 'Fehler')
        ss.refresh_from_db()
        self.assertIsNone(ss.storniert_am)

    def test_service_storno_mit_bk_erlaubt_geht(self):
        ss = self.bk_ss()
        storniere_miet_sollstellung(ss, self.user, 'Storno der BK-Abrechnung', bk_erlaubt=True)
        ss.refresh_from_db()
        self.assertEqual((ss.status, ss.status_cached, ss.storniert_grund), ('storniert', 'storniert', 'Storno der BK-Abrechnung'))

    def test_aktive_mahnung_blockiert_auch_mit_bk_erlaubt(self):
        ss = self.bk_ss()
        # Mahnstand ohne Constraint auf den Typ (das Mahnwesen mahnt die BK-Nachzahlung nur nach vermerktem Versand und ueberschrittener Faelligkeit; der Guard schuetzt die gemahnte Nachzahlung vor dem Storno)
        MahnungMietPosten.objects.create(mahnung=self.neue_mahnung(), miet_sollstellung=ss, mahnstufe=1, betrag_offen_snapshot=D('238.00'))
        with self.assertRaisesMessage(ValidationError, 'zuerst die Mahnung stornieren'):
            storniere_miet_sollstellung(ss, self.user, 'x', bk_erlaubt=True)
        ss.refresh_from_db()
        self.assertIsNone(ss.storniert_am)

    def test_bk_erlaubt_wirkt_nicht_auf_andere_nebenforderungen(self):
        gebuehr = self.gebuehr()
        with self.assertRaisesMessage(ValidationError, 'können nicht einzeln storniert werden'):
            storniere_miet_sollstellung(gebuehr, self.user, 'x', bk_erlaubt=True)

    def test_miete_storno_unveraendert(self):
        ss = self.sollstellung()
        storniere_miet_sollstellung(ss, self.user, 'Test')
        self.assertEqual(self.ss_neu(ss).status, 'storniert')

    def test_rest_storno_der_bk_nachzahlung_ist_400(self):
        ss = self.bk_ss()
        client = APIClient()
        client.force_authenticate(self.user)
        antwort = client.post(f'{SOLLSTELLUNGEN}{ss.pk}/stornieren/', {'grund': 'Test'}, format='json')
        self.assertEqual(antwort.status_code, 400)
        self.assertIn('Storno der Betriebskostenabrechnung', antwort.json()['error'])
        ss.refresh_from_db()
        self.assertIsNone(ss.storniert_am)

    def test_service_storno_der_gutschrift_ohne_freigabe_verboten(self):
        z = self.gutschrift()
        with self.assertRaisesMessage(ValidationError, 'nur über den Storno der Betriebskostenabrechnung'):
            storniere_miet_zahlung(z, 'Fehler', self.user)
        z.refresh_from_db()
        self.assertEqual((z.status, z.storniert_am), ('aktiv', None))

    def test_service_storno_der_gutschrift_mit_bk_erlaubt_geht(self):
        z = self.gutschrift()
        storniere_miet_zahlung(z, 'Storno der BK-Abrechnung', self.user, bk_erlaubt=True)
        z.refresh_from_db()
        self.assertEqual((z.status, z.storniert_grund), ('storniert', 'Storno der BK-Abrechnung'))

    def test_rest_storno_der_gutschrift_ist_400(self):
        z = self.gutschrift()
        client = APIClient()
        client.force_authenticate(self.user)
        antwort = client.post(f'{ZAHLUNGEN}{z.pk}/stornieren/', {'grund': 'Test'}, format='json')
        self.assertEqual(antwort.status_code, 400)
        self.assertIn('Storno der Betriebskostenabrechnung', antwort.json()['error'])
        z.refresh_from_db()
        self.assertEqual(z.status, 'aktiv')

    def test_normale_zahlung_storno_unveraendert(self):
        self.sollstellung()
        z = self.zahle('500.00', Z1)
        storniere_miet_zahlung(z, 'Fehlbuchung', self.user)
        z.refresh_from_db()
        self.assertEqual(z.status, 'storniert')


class ErfassungGuardTest(BKTypenBasis):

    def test_erfasse_miet_zahlung_mit_quelle_bk_erstattung_immer_abgelehnt(self):
        self.sollstellung()
        vorher = (MietZahlung.objects.count(), Buchung.objects.count())
        with self.assertRaisesMessage(ValidationError, 'Gutschrift aus BK-Abrechnung'):
            erfasse_miet_zahlung(self.mv.personenkonto, self.bank_konto, D('100.00'), Z1, self.user, quelle='bk_erstattung')
        self.assertEqual((MietZahlung.objects.count(), Buchung.objects.count()), vorher)

    def test_auch_mit_idempotenzschluessel_oder_zielmenge_abgelehnt(self):
        ss = self.sollstellung()
        with self.assertRaises(ValidationError):
            erfasse_miet_zahlung(self.mv.personenkonto, self.bank_konto, D('100.00'), Z1, self.user, quelle='bk_erstattung',
                                 idempotenz_schluessel=uuid4(), sollstellungs_ids=[ss.pk])
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_unbekannte_quelle_weiter_abgelehnt_und_bekannte_gehen(self):
        self.sollstellung()
        with self.assertRaisesMessage(ValidationError, 'Unbekannte Quelle'):
            erfasse_miet_zahlung(self.mv.personenkonto, self.bank_konto, D('100.00'), Z1, self.user, quelle='irgendwas')
        z = erfasse_miet_zahlung(self.mv.personenkonto, self.bank_konto, D('100.00'), Z1, self.user, quelle='manuell')
        self.assertEqual(z.quelle, 'manuell')

    def test_rest_zahlungseingang_nimmt_keine_quelle_an(self):
        """``POST personenkonten/<id>/zahlungseingang/`` kennt keine Quelle: eine mitgeschickte 'quelle' wird ignoriert, die Zahlung ist 'manuell'."""
        self.sollstellung()
        client = APIClient()
        client.force_authenticate(self.user)
        antwort = client.post(
            f'/api/v1/personenkonten/{self.mv.personenkonto.pk}/zahlungseingang/',
            {'bank_sachkonto_id': str(self.bank_konto.pk), 'betrag': '100.00', 'buchungsdatum': '2027-02-10', 'quelle': 'bk_erstattung'},
            format='json',
        )
        self.assertEqual(antwort.status_code, 201, antwort.content)
        self.assertEqual(MietZahlung.objects.get(pk=antwort.data['id']).quelle, 'manuell')
        self.assertFalse(MietZahlung.objects.filter(quelle='bk_erstattung').exists())

    def test_serializer_quelle_ist_nur_lesend_und_zahlungen_sind_nicht_per_rest_anlegbar(self):
        self.assertIn('quelle', MietZahlungSerializer.Meta.read_only_fields)
        client = APIClient()
        client.force_authenticate(self.user)
        antwort = client.post(ZAHLUNGEN, {'quelle': 'bk_erstattung', 'betrag': '10.00'}, format='json')
        self.assertEqual(antwort.status_code, 405)
        self.assertFalse(MietZahlung.objects.filter(quelle='bk_erstattung').exists())
