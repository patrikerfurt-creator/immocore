"""Stufe 4a-1: Schutzriegel um Buchungen/Konten der Mietbuchhaltung.

(a) generischer Buchungs-Storno / neu_buchen / PUT / PATCH / DELETE auf Zahlungsbuchungen,
(b) E-Banking-Storno (seit 4a-3: Umleitung auf den Zahlungs-Storno), (c) verbuche()-Riegel fuer Eingaenge auf Mieterloes-/USt-Konten
(inkl. Auto-Booking und BankMatchRegel-Lernen; ab 5a-2b auch Ausgaenge auf 1776/1576, siehe test_ust_verrechnungs_riegel), (d) Sollstellungs-Storno dreht keine Zahlungsbuchungen.
"""
from datetime import date

from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.buchhaltung.models import (
    BankErkennungsLog, BankMatchRegel, Buchung, Kontoumsatz, MietSollstellungPosition,
)
from apps.buchhaltung.services.ebanking_buchungs_service import (
    MSG_EINGANG_NUR_UEBER_MIETERKONTO, MSG_MIETZAHLUNG_STORNO_AM_MIETERKONTO,
    MSG_UST_KONTO_NUR_UEBER_VORANMELDUNG, ist_miet_erloes_konto, storniere, verbuche,
)
from apps.buchhaltung.services.ebanking_erkennungs_service import (
    fuehre_erkennung_aus, regel_anlegen_oder_aktualisieren, verwendungszweck_hash,
)
from apps.buchhaltung.services.miet_sollstellung_service import (
    MSG_BUCHUNG_MIET_ZAHLUNG_GESPERRT, legt_miet_sollstellung_an, pruefe_buchung_manuell_aenderbar,
    storniere_miet_sollstellung,
)
from apps.buchhaltung.tests.miet_basis import D, MietZahlungBasis, lege_objekt, lege_wj
from apps.konten.models import Konto

FEB = date(2027, 2, 1)
BUCHUNGEN = '/api/v1/buchungen/'
EBANKING = '/api/v1/e-banking/bank-buchungen/'
MSG_GESPERRT = 'Buchungen einer Mietzahlung können nur über das Storno der Zahlung am Mieterkonto geändert werden.'


class ApiBasis(MietZahlungBasis):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)


# ---------------------------------------------------------------------------
# (a) generischer Buchungs-Storno & Co.
# ---------------------------------------------------------------------------

class BuchungsSchutzApiTest(ApiBasis):

    def setUp(self):
        super().setUp()
        self.zahlung = self.neue_zahlung()
        self.kopf = self.zahlung.buchung

    def test_text_konstante(self):
        self.assertEqual(MSG_BUCHUNG_MIET_ZAHLUNG_GESPERRT, MSG_GESPERRT)

    def test_stornieren_400_und_nichts_veraendert(self):
        vorher = Buchung.objects.count()
        resp = self.client.post(f'{BUCHUNGEN}{self.kopf.pk}/stornieren/', {}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data['error'], MSG_GESPERRT)
        self.kopf.refresh_from_db()
        self.assertEqual(self.kopf.status, 'festgeschrieben')
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_neu_buchen_400_auch_bei_status_storniert(self):
        Buchung.objects.filter(pk=self.kopf.pk).update(status='storniert')
        vorher = Buchung.objects.count()
        resp = self.client.post(f'{BUCHUNGEN}{self.kopf.pk}/neu-buchen/', {}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data['error'], MSG_GESPERRT)
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_put_patch_delete_400(self):
        for methode in ('put', 'patch'):
            resp = getattr(self.client, methode)(
                f'{BUCHUNGEN}{self.kopf.pk}/', {'buchungstext': 'manipuliert'}, format='json',
            )
            self.assertEqual(resp.status_code, 400, (methode, resp.data))
            self.assertEqual(resp.data['error'], MSG_GESPERRT)
        resp = self.client.delete(f'{BUCHUNGEN}{self.kopf.pk}/')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data['error'], MSG_GESPERRT)
        self.kopf.refresh_from_db()
        self.assertNotEqual(self.kopf.buchungstext, 'manipuliert')

    def test_teilbuchung_mit_miet_zahlung_ebenfalls_gesperrt(self):
        teil = Buchung.objects.create(
            objekt=self.objekt, betrag=D('10.00'), soll_konto=None, haben_konto=self.konto('41500'),
            personenkonto=self.mv.personenkonto, buchungsdatum=FEB, wirtschaftsjahr=self.wj,
            status='festgeschrieben', parent_buchung=self.kopf, miet_zahlung=self.zahlung,
            erstellt_von=self.user,
        )
        self.assertEqual(self.client.post(f'{BUCHUNGEN}{teil.pk}/stornieren/', {}, format='json').status_code, 400)
        self.assertEqual(self.client.delete(f'{BUCHUNGEN}{teil.pk}/').status_code, 400)

    def test_miet_zahlung_ueber_api_nicht_setzbar(self):
        """POST darf miet_zahlung nicht uebernehmen (read-only wie miet_sollstellung)."""
        resp = self.client.post(BUCHUNGEN, {
            'objekt': str(self.objekt.pk), 'betrag': '10.00', 'buchungsdatum': '2027-02-01',
            'soll_konto': str(self.konto('41500').pk), 'haben_konto': str(self.konto('41600').pk),
            'miet_zahlung': str(self.zahlung.pk),
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertIsNone(Buchung.objects.get(pk=resp.data['id']).miet_zahlung_id)

    def test_helper_prueft_beide_fks(self):
        with self.assertRaises(ValidationError) as ctx:
            pruefe_buchung_manuell_aenderbar(self.kopf)
        self.assertEqual(ctx.exception.messages, [MSG_GESPERRT])
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        b_ss = Buchung.objects.filter(miet_sollstellung=ss).first()
        with self.assertRaises(ValidationError) as ctx:
            pruefe_buchung_manuell_aenderbar(b_ss)
        self.assertIn('Storno der Sollstellung', ctx.exception.messages[0])


class WegBuchungUnveraendertTest(ApiBasis):
    """Buchungen ohne Miet-FKs (WEG und alle anderen) bleiben aenderbar, stornierbar, loeschbar."""

    def setUp(self):
        super().setUp()
        self.weg = lege_objekt('990412', typ='WEG', pflichtig=False)
        wj = lege_wj(self.weg, mit_ust=False)
        self.k1 = Konto.objects.get(wirtschaftsjahr=wj, kontonummer='41500')
        self.k2 = Konto.objects.get(wirtschaftsjahr=wj, kontonummer='41600')
        self.wj_weg = wj

    def neue_weg_buchung(self, status='festgeschrieben'):
        return Buchung.objects.create(
            objekt=self.weg, betrag=D('10.00'), soll_konto=self.k1, haben_konto=self.k2,
            buchungsdatum=FEB, buchungstext='alt', wirtschaftsjahr=self.wj_weg, status=status,
            erstellt_von=self.user,
        )

    def test_stornieren_ok(self):
        b = self.neue_weg_buchung()
        resp = self.client.post(f'{BUCHUNGEN}{b.pk}/stornieren/', {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        b.refresh_from_db()
        self.assertEqual(b.status, 'storniert')
        self.assertTrue(Buchung.objects.filter(storno_von=b).exists())

    def test_neu_buchen_ok(self):
        b = self.neue_weg_buchung(status='storniert')
        resp = self.client.post(f'{BUCHUNGEN}{b.pk}/neu-buchen/', {}, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_patch_und_delete_ok(self):
        b = self.neue_weg_buchung(status='entwurf')
        resp = self.client.patch(f'{BUCHUNGEN}{b.pk}/', {'buchungstext': 'neu'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        b.refresh_from_db()
        self.assertEqual(b.buchungstext, 'neu')
        self.assertEqual(self.client.delete(f'{BUCHUNGEN}{b.pk}/').status_code, 204)


# ---------------------------------------------------------------------------
# (b) E-Banking-Storno
# ---------------------------------------------------------------------------

class EbankingStornoRiegelTest(ApiBasis):

    def verbuchter_umsatz(self, ueber_fk=True):
        ku = self.neuer_kontoumsatz()
        z = self.neue_zahlung(kontoumsatz=ku, quelle='ebanking', verknuepfe=ueber_fk)
        ku.buchung = z.buchung
        ku.status = 'verbucht'
        ku.save(update_fields=['buchung', 'status'])
        return ku, z

    def test_service_leitet_auf_zahlungs_storno_um_ueber_buchung_fk(self):
        """Stufe 4a-3 (vorher Ablehnung): storniere() dreht die ganze Mietzahlung."""
        ku, z = self.verbuchter_umsatz()
        vorher = Buchung.objects.count()
        storno = storniere(ku, 'Fehler', self.user)
        self.assertEqual(MSG_MIETZAHLUNG_STORNO_AM_MIETERKONTO, 'Mietzahlungen werden am Mieterkonto storniert.')
        ku.refresh_from_db()
        z.refresh_from_db()
        self.assertEqual(z.status, 'storniert')
        self.assertEqual(z.storniert_grund, 'Fehler')
        self.assertEqual(storno.pk, z.storno_buchung_id)
        self.assertEqual(storno.storno_von_id, z.buchung_id)
        self.assertEqual(ku.status, 'importiert')      # wieder offen, nicht 'storniert'
        self.assertIsNone(ku.buchung_id)
        self.assertIsNone(z.kontoumsatz_id)
        self.assertEqual(Buchung.objects.count(), vorher + 1)

    def test_service_leitet_auch_ueber_kontoumsatz_verknuepfung_um(self):
        """Auch wenn Buchung.miet_zahlung (noch) fehlt: die Verknuepfung Kontoumsatz -> MietZahlung genuegt."""
        ku, z = self.verbuchter_umsatz(ueber_fk=False)
        self.assertIsNone(z.buchung.miet_zahlung_id)
        storniere(ku, 'Fehler', self.user)
        z.refresh_from_db()
        self.assertEqual(z.status, 'storniert')

    def test_leere_begruendung_nimmt_default(self):
        ku, z = self.verbuchter_umsatz()
        storniere(ku, '', self.user)
        z.refresh_from_db()
        self.assertEqual(z.storniert_grund, 'E-Banking-Storno')

    def test_view_storno_leitet_um_gleiche_antwortform(self):
        ku, z = self.verbuchter_umsatz()
        resp = self.client.post(f'{EBANKING}{ku.pk}/storno/', {'begruendung': 'Irrtum'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['id'], str(ku.pk))
        self.assertEqual(resp.data['status'], 'importiert')
        z.refresh_from_db()
        self.assertEqual((z.status, z.storniert_grund), ('storniert', 'Irrtum'))

    def test_view_storno_ohne_begruendung_400(self):
        ku, z = self.verbuchter_umsatz()
        resp = self.client.post(f'{EBANKING}{ku.pk}/storno/', {}, format='json')
        self.assertEqual(resp.status_code, 400)
        z.refresh_from_db()
        self.assertEqual(z.status, 'aktiv')

    def test_zahlung_bereits_storniert_dann_ablehnung(self):
        ku, z = self.verbuchter_umsatz()
        storniere(ku, 'Fehler', self.user)
        with self.assertRaises(ValidationError):
            storniere(ku, 'nochmal', self.user)     # Umsatz ist wieder offen -> kein Storno moeglich

    def test_normaler_umsatz_storno_unveraendert(self):
        ku = self.neuer_kontoumsatz('-50.00')
        b = verbuche(ku, self.user, gegenkonto=self.neues_konto('55400'))
        storno = storniere(ku, 'Irrtum', self.user)
        self.assertEqual(storno.storno_von_id, b.id)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'storniert')

    def neues_konto(self, nr, wj=None, name='Testkonto', **kw):
        return Konto.objects.create(wirtschaftsjahr=wj or self.wj, kontonummer=nr, kontoname=name, **kw)


# ---------------------------------------------------------------------------
# (c) verbuche()-Riegel
# ---------------------------------------------------------------------------

class VerbucheRiegelTest(ApiBasis):

    def eingang(self, betrag='100.00'):
        return self.neuer_kontoumsatz(betrag)

    def test_eingang_auf_erloes_und_ust_konten_abgelehnt(self):
        for nr in ('41500', '41600', '1776'):
            ku = self.eingang()
            vorher = Buchung.objects.count()
            with self.assertRaises(ValidationError) as ctx:
                verbuche(ku, self.user, gegenkonto=self.konto(nr))
            self.assertEqual(ctx.exception.messages, ['Mietzahlungen nur über das Mieterkonto buchen.'], nr)
            ku.refresh_from_db()
            self.assertNotEqual(ku.status, 'verbucht')
            self.assertEqual(Buchung.objects.count(), vorher)

    def test_unabhaengig_von_direktes_buchen(self):
        for nr in ('41500', '41600', '1776'):
            for flag in (True, False):
                Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer=nr).update(direktes_buchen=flag)
                with self.assertRaises(ValidationError) as ctx:
                    verbuche(self.eingang(), self.user, gegenkonto=self.konto(nr))
                self.assertEqual(ctx.exception.messages, [MSG_EINGANG_NUR_UEBER_MIETERKONTO], (nr, flag))

    def test_gegenkonto_aus_erkennung_wird_ebenfalls_geprueft(self):
        ku = self.eingang()
        ku.erkannt_gegenkonto = self.konto('41500')
        ku.save(update_fields=['erkannt_gegenkonto'])
        with self.assertRaises(ValidationError):
            verbuche(ku, self.user)

    def test_konto_aus_sollstellungsposition_wird_abgelehnt(self):
        """Erloes-/USt-Konto aus einer Position gilt auch bei abweichender Nummer; jahresuebergreifend ueber Nummer+Objekt."""
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        eigenes = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41510', kontoname='Sondererloes')
        eigenes_ust = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='17760', kontoname='USt Sonder')
        MietSollstellungPosition.objects.filter(sollstellung=ss, ba__nr='015').update(erloeskonto=eigenes)
        MietSollstellungPosition.objects.filter(sollstellung=ss, ba__nr='016').update(ust_konto=eigenes_ust)
        for konto in (eigenes, eigenes_ust):
            with self.assertRaises(ValidationError) as ctx:
                verbuche(self.eingang(), self.user, gegenkonto=konto)
            self.assertEqual(ctx.exception.messages, [MSG_EINGANG_NUR_UEBER_MIETERKONTO])

        # gleiche Nummer im Folgejahr desselben Objekts: ebenfalls gesperrt
        wj28 = lege_wj(self.objekt, jahr=2028, mit_konten=False)
        konto28 = Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='41510', kontoname='Sondererloes')
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='18000', kontoname='Bank')
        ku28 = self.neuer_kontoumsatz('50.00', date(2028, 1, 10))
        with self.assertRaises(ValidationError):
            verbuche(ku28, self.user, gegenkonto=konto28)

    def test_gleiche_nummer_in_anderem_objekt_nicht_gesperrt(self):
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        eigenes = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41510', kontoname='Sondererloes')
        MietSollstellungPosition.objects.filter(sollstellung=ss, ba__nr='015').update(erloeskonto=eigenes)
        anderes = lege_objekt('990413', typ='WEG', pflichtig=False)
        wj_a = lege_wj(anderes, mit_konten=False)
        fremd = Konto.objects.create(wirtschaftsjahr=wj_a, kontonummer='41510', kontoname='Erloes')
        self.assertTrue(ist_miet_erloes_konto(eigenes))
        self.assertFalse(ist_miet_erloes_konto(fremd))

    def test_eingang_auf_erlaubtes_sachkonto_unveraendert(self):
        erlaubt = Konto.objects.create(
            wirtschaftsjahr=self.wj, kontonummer='41900', kontoname='Sonstige Erloese', direktes_buchen=True,
        )
        ku = self.eingang('75.00')
        b = verbuche(ku, self.user, gegenkonto=erlaubt)
        self.assertEqual((b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag),
                         ('18000', '41900', D('75.00')))
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')
        self.assertIsNone(b.miet_zahlung_id)

    def test_ausgang_auf_erloeskonto_nicht_gesperrt_auf_1776_seit_5a2b_gesperrt(self):
        """Ausgaenge (Erloesminderung) auf 41500 bleiben erlaubt. GEAENDERT in Stufe 5a-2b (E7, Nutzerentscheidung
        2026-12-13): Ausgaenge auf 1776 sind in ZH/SEV nicht mehr ueber den Sachkonto-Weg buchbar (vorher erlaubt;
        die USt-Zahlung ans Finanzamt laeuft ueber den Finanzamt-Pfad, siehe test_ust_verrechnungs_riegel)."""
        ku = self.neuer_kontoumsatz('-40.00')
        b = verbuche(ku, self.user, gegenkonto=self.konto('41500'))
        self.assertEqual((b.soll_konto.kontonummer, b.haben_konto.kontonummer), ('41500', '18000'))

        ku = self.neuer_kontoumsatz('-40.00')
        vorher = Buchung.objects.count()
        with self.assertRaises(ValidationError) as ctx:
            verbuche(ku, self.user, gegenkonto=self.konto('1776'))
        self.assertEqual(ctx.exception.messages, [MSG_UST_KONTO_NUR_UEBER_VORANMELDUNG])
        ku.refresh_from_db()
        self.assertNotEqual(ku.status, 'verbucht')
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_api_verbuchen_400_und_keine_regel_gelernt(self):
        ku = self.eingang()
        resp = self.client.post(
            f'{EBANKING}{ku.pk}/verbuchen/',
            {'buchungs_typ': 'sachkonto', 'gegenkonto_id': str(self.konto('41500').pk)}, format='json',
        )
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data['error'], MSG_EINGANG_NUR_UEBER_MIETERKONTO)
        self.assertEqual(BankMatchRegel.objects.count(), 0)


class FesteListeNurFuerMietobjekteTest(ApiBasis):
    """4a-2: Die feste Liste 41500/41600/1776 gilt nur in ZH/SEV-Objekten; WEG-Objekte bleiben unberuehrt (F8)."""

    def weg_umfeld(self):
        from apps.objekte.models import Bankkonto
        weg = lege_objekt('990414', typ='WEG', pflichtig=False)
        wj = lege_wj(weg, mit_konten=False)
        bank = Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        eigenes = Konto.objects.create(
            wirtschaftsjahr=wj, kontonummer='1776', kontoname='Eigenes Sachkonto', direktes_buchen=True,
        )
        bankkonto = Bankkonto.objects.create(
            objekt=weg, konto_typ='bewirtschaftung', bezeichnung='Giro WEG', iban='DE89370400440532013000',
        )
        return weg, wj, bank, eigenes, bankkonto

    def test_weg_objekt_mit_eigenem_konto_1776_eingang_erlaubt(self):
        weg, wj, bank, eigenes, bankkonto = self.weg_umfeld()
        self.assertFalse(ist_miet_erloes_konto(eigenes))
        self.assertFalse(ist_miet_erloes_konto(eigenes, weg.id))
        ku = Kontoumsatz.objects.create(
            objekt=weg, bankkonto=bankkonto, sha256_hash='weg-hash-1', betrag=D('90.00'),
            buchungsdatum=date(2027, 2, 1), auftraggeber_name='X', verwendungszweck='Sonstiges',
        )
        b = verbuche(ku, self.user, gegenkonto=eigenes)
        self.assertEqual((b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag), ('18000', '1776', D('90.00')))
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')

    def test_weg_objekt_41500_41600_ebenfalls_nicht_betroffen(self):
        weg, wj, bank, eigenes, bankkonto = self.weg_umfeld()
        for nr in ('41500', '41600'):
            konto = Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname='WEG-Konto', direktes_buchen=True)
            self.assertFalse(ist_miet_erloes_konto(konto), nr)

    def test_zh_objekt_eingang_auf_liste_gesperrt(self):
        for nr in ('41500', '41600', '1776'):
            konto = self.konto(nr)
            self.assertTrue(ist_miet_erloes_konto(konto), nr)
            self.assertTrue(ist_miet_erloes_konto(konto, self.objekt.id), nr)
            with self.assertRaises(ValidationError):
                verbuche(self.neuer_kontoumsatz('100.00'), self.user, gegenkonto=konto)

    def test_sev_objekt_ebenfalls_gesperrt(self):
        sev = lege_objekt('990415', typ='SEV')
        wj = lege_wj(sev)
        self.assertTrue(ist_miet_erloes_konto(Konto.objects.get(wirtschaftsjahr=wj, kontonummer='41500')))

    def test_unbekanntes_objekt_vorsichtshalber_gesperrt(self):
        ohne_jahr = Konto(kontonummer='1776', kontoname='lose')
        self.assertTrue(ist_miet_erloes_konto(ohne_jahr))

    def test_positionsabfrage_bleibt_unabhaengig(self):
        """Ein Konto, das eine Sollstellungsposition nutzt, bleibt auch im Mietobjekt gesperrt (Nummer ausserhalb der Liste)."""
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        eigenes = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41510', kontoname='Sondererloes')
        MietSollstellungPosition.objects.filter(sollstellung=ss, ba__nr='015').update(erloeskonto=eigenes)
        self.assertTrue(ist_miet_erloes_konto(eigenes))


class AutoBookingRiegelTest(ApiBasis):
    """BankMatchRegel-Auto-Booking: gelernte Regel auf ein Mieterloeskonto bucht nie automatisch."""

    def setUp(self):
        super().setUp()
        self.objekt.auto_verbuchen_aktiv = True
        self.objekt.save(update_fields=['auto_verbuchen_aktiv'])

    def regel(self, konto, ku):
        return BankMatchRegel.objects.create(
            bankkonto=self.bankkonto, kontrahent_iban=ku.auftraggeber_iban,
            verwendungszweck_hash=verwendungszweck_hash(ku.verwendungszweck),
            gegenkonto=konto, status='aktiv', erstellt_aus='manuell', trefferzahl=1, erstellt_von=self.user,
        )

    def test_regel_auf_41500_bucht_nicht_automatisch(self):
        ku = self.neuer_kontoumsatz('100.00')
        self.regel(self.konto('41500'), ku)
        vorher = Buchung.objects.count()
        with self.assertLogs('apps.buchhaltung.services.ebanking_erkennungs_service', level='INFO') as logs:
            fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertNotEqual(ku.status, 'verbucht')
        self.assertIsNone(ku.buchung_id)
        self.assertEqual(Buchung.objects.count(), vorher)
        log = BankErkennungsLog.objects.filter(kontoumsatz=ku).first()
        self.assertFalse(log.auto_verbucht)
        # Stufe 4a-3: Regel wird ignoriert (nicht angewandt, kein Fehler-Log je Lauf)
        self.assertNotEqual(ku.erkennungs_quelle, 'bank_match_regel')
        self.assertIsNone(ku.match_regel_id)
        self.assertEqual(BankMatchRegel.objects.get().trefferzahl, 1)
        self.assertTrue(any('ignoriert' in m for m in logs.output))
        self.assertFalse(any('Auto-Booking Fehler' in m for m in logs.output))

    def test_regel_auf_erlaubtes_konto_bucht_weiter_automatisch(self):
        erlaubt = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41900', kontoname='Sonstige Erloese')
        ku = self.neuer_kontoumsatz('100.00')
        self.regel(erlaubt, ku)
        fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')

    def test_regel_ausgang_auf_41500_unveraendert(self):
        ku = self.neuer_kontoumsatz('-100.00')
        self.regel(self.konto('41500'), ku)
        fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')


class RegelLernenRiegelTest(ApiBasis):

    def test_eingang_auf_gesperrte_konten_wird_nicht_gelernt(self):
        for nr in ('41500', '41600', '1776'):
            ku = self.neuer_kontoumsatz('100.00')
            self.assertIsNone(regel_anlegen_oder_aktualisieren(ku, self.konto(nr), 'bestaetigung', self.user))
        self.assertEqual(BankMatchRegel.objects.count(), 0)

    def test_eingang_auf_erlaubtes_konto_wird_gelernt(self):
        erlaubt = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41900', kontoname='Sonstige Erloese')
        ku = self.neuer_kontoumsatz('100.00')
        regel = regel_anlegen_oder_aktualisieren(ku, erlaubt, 'bestaetigung', self.user)
        self.assertIsNotNone(regel)
        self.assertEqual(BankMatchRegel.objects.count(), 1)

    def test_ausgang_auf_41500_wird_gelernt(self):
        ku = self.neuer_kontoumsatz('-100.00')
        self.assertIsNotNone(regel_anlegen_oder_aktualisieren(ku, self.konto('41500'), 'bestaetigung', self.user))


# ---------------------------------------------------------------------------
# (d) Sperrtext Zahlungszuordnung
# ---------------------------------------------------------------------------

class SperrtextZuordnungTest(ApiBasis):
    def test_verrechne_eingang_manuell_mieterkonto_neuer_text(self):
        from apps.buchhaltung.services.zahlungs_zuordnung_service import verrechne_eingang_manuell
        with self.assertRaises(ValidationError) as ctx:
            verrechne_eingang_manuell(
                self.mv.personenkonto, self.bank_konto, D('100'), FEB, 'Miete', self.wj, self.user,
            )
        self.assertEqual(ctx.exception.messages, ['Mieterkonten werden über die Mietzahlung gebucht.'])


# ---------------------------------------------------------------------------
# (e) N2: Sollstellungs-Storno dreht keine Zahlungsbuchungen
# ---------------------------------------------------------------------------

class SollstellungStornoLaesstZahlungenUnangetastetTest(ApiBasis):

    def test_zahlungsbuchungen_bleiben_unangetastet(self):
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        z = self.neue_zahlung('1428.00')
        teil = Buchung.objects.create(
            objekt=self.objekt, betrag=D('1000.00'), soll_konto=None, haben_konto=self.konto('41500'),
            personenkonto=self.mv.personenkonto, buchungsdatum=FEB, wirtschaftsjahr=self.wj,
            status='festgeschrieben', parent_buchung=z.buchung, miet_zahlung=z, erstellt_von=self.user,
        )
        self.assertIsNone(teil.miet_sollstellung_id)
        zahlungs_ids = {z.buchung_id, teil.id}
        zahl_vorher = list(Buchung.objects.filter(pk__in=zahlungs_ids).values_list('pk', 'status', 'betrag'))

        storniere_miet_sollstellung(ss, self.user, 'Test')

        ss.refresh_from_db()
        self.assertEqual(ss.status, 'storniert')
        # Es entstanden genau die 4 Gegenbuchungen der Sollstellung, keine zur Zahlung.
        gegen = Buchung.objects.filter(storno_von__isnull=False)
        self.assertEqual(gegen.count(), 4)
        self.assertTrue(all(g.miet_sollstellung_id == ss.id and g.miet_zahlung_id is None for g in gegen))
        self.assertFalse(Buchung.objects.filter(storno_von__in=zahlungs_ids).exists())
        self.assertEqual(
            list(Buchung.objects.filter(pk__in=zahlungs_ids).values_list('pk', 'status', 'betrag')), zahl_vorher,
        )

    def test_guard_bei_buchung_mit_beiden_fks_bricht_hart_ab(self):
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        z = self.neue_zahlung('1428.00')
        original = Buchung.objects.filter(miet_sollstellung=ss).first()
        Buchung.objects.filter(pk=original.pk).update(miet_zahlung=z)   # inkonsistenter Bestand
        vorher = Buchung.objects.count()
        with self.assertRaises(ValidationError) as ctx:
            storniere_miet_sollstellung(ss, self.user, 'Test')
        self.assertIn('Inkonsistente Buchung', ctx.exception.messages[0])
        ss.refresh_from_db()
        self.assertIsNone(ss.storniert_am)
        self.assertEqual(Buchung.objects.count(), vorher)
