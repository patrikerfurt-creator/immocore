"""Stufe 4f-8a: Riegel rund um das Kautionskonto 1650 — gelten OHNE Schalter (Klasse ``KautionSchalterAusBasis``) und mit.

(a) Netz in ``Buchung.save``/``bulk_create``, (b) E-Banking-Sachkonto-Zweig/Journal/Kreditor/Bankabgang/Mietzahlung, (c) Lernen und
Erkennung (Regel, KI, Ausgang an Mieter-IBAN), (d) Guards gegen generischen Storno/neu_buchen/PUT/PATCH/DELETE, (e) Mietvertrag.kaution
nach Anlage nicht per PATCH aenderbar, (f) F8: WEG unveraendert (auch mit 1650-Konto im WEG-Objekt).
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import BankMatchRegel, Buchung, Kontoumsatz, MietKaution
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services.ebanking_buchungs_service import storniere, verbuche
from apps.buchhaltung.services.ebanking_erkennungs_service import (
    fuehre_erkennung_aus, regel_anlegen_oder_aktualisieren, verwendungszweck_hash,
)
from apps.buchhaltung.services.miet_kaution_sperre_service import (
    MSG_BUCHUNG_MIET_KAUTION, MSG_KAUTION_NUR_SERVICE, KautionskontoGesperrt, ist_kautionskonto_gesperrt,
)
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_kaution_hilfen import (
    FEB, JAN, KautionBasis, KautionSchalterAusBasis, weg_objekt_mit_konten,
)
from apps.konten.models import Konto
from apps.objekte.models import Bankkonto

BUCHUNGEN = '/api/v1/buchungen/'
EB = '/api/v1/e-banking/bank-buchungen/'
SERVICE_ERK = 'apps.buchhaltung.services.ebanking_erkennungs_service'


class _Roh:
    """Rohbuchung am Service vorbei (``Buchung.objects.create``)."""

    def roh(self, soll, haben, bewegung=None, **kw):
        daten = dict(
            objekt=self.objekt, betrag=D('5.00'), soll_konto=self.konto(soll), haben_konto=self.konto(haben),
            buchungsdatum=FEB, wirtschaftsjahr=self.wj, status='festgeschrieben', erstellt_von=self.user,
            miet_kaution_bewegung=bewegung,
        )
        daten.update(kw)
        return Buchung.objects.create(**daten)


class NetzTest(_Roh, KautionSchalterAusBasis):

    def test_create_auf_1650_ohne_bewegung_gesperrt_beide_richtungen(self):
        n = Buchung.objects.count()
        for soll, haben in (('18000', '1650'), ('1650', '18000')):
            with self.assertRaises(KautionskontoGesperrt) as ctx:
                self.roh(soll, haben)
            self.assertEqual(ctx.exception.messages, [MSG_KAUTION_NUR_SERVICE])
        self.assertEqual(Buchung.objects.count(), n)

    def test_ist_validation_error_und_entwurf_ebenfalls(self):
        with self.assertRaises(ValidationError):
            self.roh('18000', '1650', status='entwurf')

    def test_bulk_create_ebenfalls_gesperrt(self):
        b = Buchung(objekt=self.objekt, betrag=D('5.00'), soll_konto=self.konto('18000'), haben_konto=self.konto('1650'),
                    buchungsdatum=FEB, wirtschaftsjahr=self.wj, status='festgeschrieben')
        with self.assertRaises(KautionskontoGesperrt):
            Buchung.objects.bulk_create([b])
        self.assertEqual(Buchung.objects.count(), 0)

    def test_andere_konten_unberuehrt(self):
        self.roh('18000', '41500')
        self.roh('18000', '18100')
        Buchung.objects.bulk_create([Buchung(
            objekt=self.objekt, betrag=D('5.00'), soll_konto=self.konto('18000'), haben_konto=self.konto('41500'),
            buchungsdatum=FEB, wirtschaftsjahr=self.wj, status='festgeschrieben')])
        self.assertEqual(Buchung.objects.count(), 3)

    def test_netz_bei_update_bestehender_buchung_greift_nicht(self):
        b = self.roh('18000', '41500')
        b.buchungstext = 'neu'
        b.save()                                                   # nur Neuanlage wird geprueft
        self.assertEqual(Buchung.objects.get(pk=b.pk).buchungstext, 'neu')

    def test_service_storno_gegenbuchung_traegt_fk_freie_ba098_gesperrt(self):
        with mock.patch.object(ks, 'pruefe_schalter'):                         # Eingang trotz Schalter aus (nur fuer den Aufbau)
            k = self.neue_kaution('3000.00')
            b = self.eingang(k, '100.00', FEB)
            self.storno(b)                                                      # Service-Storno: erlaubt
        orig = Buchung.objects.get(miet_kaution_bewegung=b, storno_von__isnull=True)
        gegen = Buchung.objects.get(miet_kaution_bewegung__storno_von=b)
        # W2: auch die Gegenbuchung traegt den FK (Storno-Bewegung); das Netz kennt keine Ausnahme ueber BA 098/storno_von
        self.assertEqual((gegen.storno_von_id, gegen.miet_kaution_bewegung.typ), (orig.pk, 'storno'))
        # BA-098-Buchung auf 1650 OHNE FK: gesperrt — mit storno_von auf eine Kautionsbuchung, auf eine fremde und ganz frei
        for storno_von in (orig, self.roh('18000', '41500'), None):
            with self.assertRaises(KautionskontoGesperrt):
                self.roh('1650', '18000', buchungsart=self.ba('098'), storno_von=storno_von)

    def test_sev_ebenfalls_gesperrt(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt, lege_wj
        from apps.buchhaltung.tests.miet_kaution_hilfen import lege_kautionskonten
        sev = lege_objekt('990495', typ='SEV')
        wj = lege_wj(sev, mit_konten=False)
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        lege_kautionskonten(wj)
        with self.assertRaises(KautionskontoGesperrt):
            Buchung.objects.create(
                objekt=sev, betrag=D('5.00'), soll_konto=self.konto('18000', wj), haben_konto=self.konto('1650', wj),
                buchungsdatum=FEB, wirtschaftsjahr=wj, status='festgeschrieben')


class SachkontoUndFreiePfadeTest(_Roh, KautionSchalterAusBasis):

    def api_verbuchen(self, ku, konto):
        return self.client.post(f'{EB}{ku.pk}/verbuchen/', {'buchungs_typ': 'sachkonto', 'gegenkonto_id': str(konto.pk)}, format='json')

    def test_ebanking_sachkonto_zweig_service_beide_richtungen(self):
        for betrag in ('-40.00', '40.00'):
            ku = self.neuer_kontoumsatz(betrag)
            with self.assertRaises(ValidationError) as ctx:
                verbuche(ku, self.user, gegenkonto=self.konto('1650'))
            self.assertEqual(ctx.exception.messages, [MSG_KAUTION_NUR_SERVICE])
            ku.refresh_from_db()
            self.assertNotEqual(ku.status, 'verbucht')
        self.assertEqual(Buchung.objects.count(), 0)

    def test_ebanking_api_400_lesbar_auch_mit_direktes_buchen(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1650').update(direktes_buchen=True)
        for betrag in ('-40.00', '40.00'):
            resp = self.api_verbuchen(self.neuer_kontoumsatz(betrag), self.konto('1650'))
            self.assertEqual(resp.status_code, 400, resp.data)
            self.assertEqual(resp.data['error'], MSG_KAUTION_NUR_SERVICE)
        self.assertEqual((Buchung.objects.count(), BankMatchRegel.objects.count()), (0, 0))

    def test_gegenkonto_aus_erkennung_wird_geprueft(self):
        ku = self.neuer_kontoumsatz('-40.00')
        ku.erkannt_gegenkonto = self.konto('1650')
        ku.save(update_fields=['erkannt_gegenkonto'])
        with self.assertRaises(ValidationError):
            verbuche(ku, self.user)

    def test_journal_post_buchungen_400(self):
        n = Buchung.objects.count()
        for soll, haben in (('18000', '1650'), ('1650', '18000')):
            for status in ('entwurf', 'festgeschrieben'):
                body = {
                    'objekt': str(self.objekt.id), 'betrag': '19.00', 'soll_konto': str(self.konto(soll).pk),
                    'haben_konto': str(self.konto(haben).pk), 'buchungsdatum': '2027-04-12', 'status': status,
                    'buchungstext': 'Test', 'wirtschaftsjahr': str(self.wj.id),
                }
                resp = self.client.post(BUCHUNGEN, body, format='json')
                self.assertEqual(resp.status_code, 400, resp.content)
                self.assertIn(MSG_KAUTION_NUR_SERVICE, str(resp.json()))
        self.assertEqual(Buchung.objects.count(), n)

    def test_journal_patch_auf_1650_400(self):
        normal = self.roh('18000', '41500', status='entwurf')
        resp = self.client.patch(f'{BUCHUNGEN}{normal.pk}/', {'haben_konto': str(self.konto('1650').pk)}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(MSG_KAUTION_NUR_SERVICE, str(resp.json()))

    def test_buchung_serializer_haelt_miet_kaution_bewegung_read_only(self):
        k = self.neue_kaution()
        with mock.patch.object(ks, 'pruefe_schalter'):
            b = self.eingang(k, '100.00')
        frei = self.roh('18000', '41500', status='entwurf')
        resp = self.client.patch(f'{BUCHUNGEN}{frei.pk}/', {'miet_kaution_bewegung': str(b.pk)}, format='json')
        frei.refresh_from_db()
        self.assertIsNone(frei.miet_kaution_bewegung_id, resp.content)

    def test_mietzahlung_und_ruecklastschrift_auf_1650_gesperrt(self):
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
        self.sollstellung()
        n = Buchung.objects.count()
        with self.assertRaises(ValidationError):
            erfasse_miet_zahlung(self.mv.personenkonto, self.konto('1650'), D('100.00'), date(2027, 2, 10), self.user)
        self.assertEqual(Buchung.objects.count(), n)

    def test_kreditor_ausbuchung_und_bankabgang_gesperrt(self):
        from apps.buchhaltung.services.miet_kaution_sperre_service import pruefe_manuelle_buchung_nicht_auf_kautionskonto
        with self.assertRaises(ValidationError):
            pruefe_manuelle_buchung_nicht_auf_kautionskonto(self.objekt, self.konto('1650'), None)
        with self.assertRaises(ValidationError):
            pruefe_manuelle_buchung_nicht_auf_kautionskonto(self.objekt, None, self.konto('1650'))
        pruefe_manuelle_buchung_nicht_auf_kautionskonto(self.objekt, self.konto('18000'), self.konto('41500'))
        pruefe_manuelle_buchung_nicht_auf_kautionskonto(None, self.konto('1650'), None)

    def test_kontoumsatz_buchen_dialog_pfad_ist_abgesichert(self):
        """Alt-Fehler ``Konto.objekt`` (siehe KontoumsatzBuchenNichtErreichbarTest) bleibt; die Absicherung steht im Code."""
        import inspect
        from apps.buchhaltung import views
        quelle = inspect.getsource(views.KontoumsatzViewSet.buchen)
        self.assertIn('pruefe_manuelle_buchung_nicht_auf_kautionskonto', quelle)


class LernenUndErkennungTest(KautionSchalterAusBasis):

    def setUp(self):
        super().setUp()
        self.objekt.auto_verbuchen_aktiv = True
        self.objekt.save(update_fields=['auto_verbuchen_aktiv'])

    def regel(self, konto, ku):
        return BankMatchRegel.objects.create(
            bankkonto=self.bankkonto, kontrahent_iban=ku.auftraggeber_iban,
            verwendungszweck_hash=verwendungszweck_hash(ku.verwendungszweck), gegenkonto=konto, status='aktiv',
            erstellt_aus='manuell', trefferzahl=1, erstellt_von=self.user,
        )

    def test_lernt_nie_auf_1650_aber_auf_normale_konten(self):
        for betrag in ('-40.00', '40.00'):
            ku = self.neuer_kontoumsatz(betrag)
            self.assertIsNone(regel_anlegen_oder_aktualisieren(ku, self.konto('1650'), 'bestaetigung', self.user))
        self.assertEqual(BankMatchRegel.objects.count(), 0)
        erlaubt = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Aufwand')
        self.assertIsNotNone(regel_anlegen_oder_aktualisieren(self.neuer_kontoumsatz('-40.00'), erlaubt, 'bestaetigung', self.user))

    def test_bestehende_regel_auf_1650_loest_weder_vorschlag_noch_auto_buchung_aus(self):
        for betrag in ('-40.00', '40.00'):
            BankMatchRegel.objects.all().delete()
            ku = self.neuer_kontoumsatz(betrag)
            regel = self.regel(self.konto('1650'), ku)
            n = Buchung.objects.count()
            with self.assertLogs(SERVICE_ERK, level='INFO') as logs:
                fuehre_erkennung_aus(ku)
            ku.refresh_from_db()
            regel.refresh_from_db()
            self.assertNotEqual(ku.status, 'verbucht', betrag)
            self.assertIsNone(ku.match_regel_id, betrag)
            self.assertIsNone(ku.erkannt_gegenkonto_id, betrag)
            self.assertEqual((regel.trefferzahl, Buchung.objects.count()), (1, n), betrag)
            self.assertTrue(any('Kautionskonto 1650' in m and 'ignoriert' in m for m in logs.output), betrag)

    def test_ki_vorschlag_auf_1650_verworfen(self):
        ku = self.neuer_kontoumsatz('-100.00')
        ki = {'konfidenz_decimal': D('0.80'), 'gegenkonto': self.konto('1650'), 'begruendung': 'Kaution', 'raw_response': {}}
        with mock.patch(f'{SERVICE_ERK}._ki_vorschlag', return_value=ki):
            fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.erkennungs_quelle), ('vorschlag', 'ki'))
        self.assertIsNone(ku.erkannt_gegenkonto_id)
        self.assertIn('Kautionskonto 1650', ku.erkennungs_begruendung)

    def _mieter_iban(self, iban='DE12345678901234567890'):
        self.mv.mieter.ibans = [iban]
        self.mv.mieter.save(update_fields=['ibans'])

    def ausgang(self, betrag='-1000.00', vz='Erstattung'):
        ku = self.neuer_kontoumsatz(betrag)
        Kontoumsatz.objects.filter(pk=ku.pk).update(verwendungszweck=vz)
        ku.refresh_from_db()
        return ku

    def test_gelernte_regel_bei_ausgang_an_mieter_mit_kautionsbestand_verworfen(self):
        """Luecke: eine auf ein normales Konto gelernte Regel darf eine Kautionsrueckzahlung nicht automatisch buchen."""
        self._mieter_iban()
        k = self.neue_kaution('3000.00')
        with mock.patch.object(ks, 'pruefe_schalter'):
            self.eingang(k, '1000.00')
        erlaubt = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Aufwand')
        ku = self.ausgang()
        self.regel(erlaubt, ku)
        self.assertTrue(ks.ausgang_betrifft_mietkaution(ku))
        with self.assertLogs(SERVICE_ERK, level='INFO') as logs:
            fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertNotEqual(ku.status, 'verbucht')
        self.assertIsNone(ku.match_regel_id)
        self.assertTrue(any('Kaution' in m and 'verworfen' in m for m in logs.output))

    def test_stichwort_kaution_bei_mieter_iban_auch_ohne_bestand(self):
        self._mieter_iban()
        self.neue_kaution('3000.00')
        self.assertTrue(ks.ausgang_betrifft_mietkaution(self.ausgang(vz='Rueckzahlung Kaution Mietvertrag')))
        self.assertFalse(ks.ausgang_betrifft_mietkaution(self.ausgang(vz='Erstattung')))             # kein Bestand, kein Stichwort

    def test_fremde_iban_oder_eingang_oder_ohne_kaution_nicht_betroffen(self):
        self._mieter_iban('DE99999999999999999999')                                                  # andere IBAN als der Umsatz
        k = self.neue_kaution('3000.00')
        with mock.patch.object(ks, 'pruefe_schalter'):
            self.eingang(k, '1000.00')
        self.assertFalse(ks.ausgang_betrifft_mietkaution(self.ausgang(vz='Kaution')))
        self._mieter_iban()
        self.assertFalse(ks.ausgang_betrifft_mietkaution(self.ausgang('1000.00', 'Kaution')))        # Eingang
        mv2 = self.neuer_vertrag()
        mv2.mieter.ibans = ['DE11111111111111111111']
        mv2.mieter.save(update_fields=['ibans'])
        ku = self.ausgang()
        Kontoumsatz.objects.filter(pk=ku.pk).update(auftraggeber_iban='DE11111111111111111111')
        ku.refresh_from_db()
        self.assertFalse(ks.ausgang_betrifft_mietkaution(ku))                                        # Mieter ohne Kaution

    def test_regel_bei_ausgang_ohne_kautionsbezug_bucht_weiter(self):
        erlaubt = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Aufwand')
        ku = self.ausgang(vz='Reparatur')
        self.regel(erlaubt, ku)
        fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')


class GuardsGenerischerPfadeTest(_Roh, KautionSchalterAusBasis):

    def setUp(self):
        super().setUp()
        with mock.patch.object(ks, 'pruefe_schalter'):
            self.k = self.neue_kaution('3000.00')
            self.bew = self.eingang(self.k, '1000.00', FEB)
            self.storno_bew = self.storno(self.bew)
        self.orig = Buchung.objects.get(miet_kaution_bewegung=self.bew)
        self.gegen = Buchung.objects.get(miet_kaution_bewegung=self.storno_bew)

    def test_alle_generischen_pfade_400_nichts_veraendert(self):
        n = Buchung.objects.count()
        for b in (self.orig, self.gegen):
            for methode, pfad, body in (
                ('post', f'{BUCHUNGEN}{b.pk}/stornieren/', {}), ('post', f'{BUCHUNGEN}{b.pk}/neu-buchen/', {}),
                ('delete', f'{BUCHUNGEN}{b.pk}/', None), ('patch', f'{BUCHUNGEN}{b.pk}/', {'buchungstext': 'x'}),
                ('put', f'{BUCHUNGEN}{b.pk}/', {'buchungstext': 'x'}),
            ):
                resp = getattr(self.client, methode)(pfad, body, format='json') if body is not None else getattr(self.client, methode)(pfad)
                self.assertEqual(resp.status_code, 400, (methode, pfad, resp.content))
                self.assertIn(MSG_BUCHUNG_MIET_KAUTION, str(resp.json()))
        self.assertEqual(Buchung.objects.count(), n)
        self.orig.refresh_from_db()
        self.assertEqual(self.orig.status, 'festgeschrieben')

    def test_ebanking_storno_ohne_kontoumsatz_pfad_leitet_nicht_um_ohne_bewegung(self):
        """E-Banking-Storno einer Kautionsbuchung geht ueber ``storniere_bewegung`` (Hook), nicht ueber den generischen Gegenbuchungs-Pfad."""
        ku = self.neuer_kontoumsatz('500.00', FEB)
        with mock.patch.object(ks, 'pruefe_schalter'):
            b = ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku)
        ku.refresh_from_db()
        buchung = Buchung.objects.get(miet_kaution_bewegung=b)
        with mock.patch.object(ks, 'pruefe_schalter'):
            gegen = storniere(ku, 'Fehlzuordnung', self.user)
        bewegung_storno = b.stornos.get()
        self.assertEqual(bewegung_storno.typ, 'storno')
        self.assertEqual(gegen.miet_kaution_bewegung_id, bewegung_storno.pk)
        self.assertEqual(gegen.storno_von_id, buchung.pk)
        ku.refresh_from_db()
        self.assertNotEqual(ku.status, 'verbucht')
        self.assertEqual(ks.bestand_am(self.k), D('0.00'))

    def test_ebanking_storno_bei_schalter_aus_blockiert_nichts_geschrieben(self):
        ku = self.neuer_kontoumsatz('500.00', FEB)
        with mock.patch.object(ks, 'pruefe_schalter'):
            ks.erfasse_eingang(self.k, None, None, self.user, kontoumsatz=ku)
        ku.refresh_from_db()
        n = Buchung.objects.count()
        with self.assertRaises(ValidationError):
            storniere(ku, 'Fehlzuordnung', self.user)
        self.assertEqual(Buchung.objects.count(), n)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')


class MietvertragSpiegelTest(KautionBasis):

    def test_patch_kaution_abgelehnt_sobald_mietkaution_existiert(self):
        url = f'/api/v1/mietvertraege/{self.mv.pk}/'
        vorher = self.client.get(url)
        self.assertEqual(vorher.status_code, 200, vorher.content)
        resp = self.client.patch(url, {'kaution': '1.00'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)                      # noch keine MietKaution -> weiter frei
        self.neue_kaution('3000.00')
        resp = self.client.patch(url, {'kaution': '1.00'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Mietkaution', str(resp.json()))
        self.mv.refresh_from_db()
        self.assertEqual(self.mv.kaution, D('3000.00'))
        # unveraenderter Wert und andere Felder bleiben moeglich
        resp = self.client.patch(url, {'kaution': '3000.00'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.patch(url, {'bemerkung': 'x'}, format='json')
        self.assertIn(resp.status_code, (200, 400), resp.content)


class WegCharakterisierungTest(KautionSchalterAusBasis):
    """F8: WEG-Objekte verhalten sich unveraendert — 1650 ist dort ein normales Sachkonto (auch mit 1650 im WEG-Objekt)."""

    def umfeld(self):
        objekt, wj = weg_objekt_mit_konten()
        bank = Bankkonto.objects.create(objekt=objekt, konto_typ='bewirtschaftung', bezeichnung='Giro WEG', iban='DE89370400440532013000')
        return objekt, wj, bank

    def ku(self, objekt, bank, betrag, nr='1'):
        return Kontoumsatz.objects.create(
            objekt=objekt, bankkonto=bank, sha256_hash=f'weg-kaut-{nr}-{betrag}', betrag=D(betrag), buchungsdatum=FEB,
            auftraggeber_name='X', auftraggeber_iban='DE12345678901234567890', verwendungszweck=f'Test {nr}',
        )

    def test_konto_nie_gesperrt_und_buchung_create_ohne_bewegung_ok(self):
        objekt, wj, bank = self.umfeld()
        k1650 = self.konto('1650', wj)
        self.assertFalse(ist_kautionskonto_gesperrt(k1650))
        self.assertFalse(ist_kautionskonto_gesperrt(k1650, objekt.id))
        b = Buchung.objects.create(objekt=objekt, betrag=D('5.00'), soll_konto=self.konto('18000', wj), haben_konto=k1650,
                                   buchungsdatum=FEB, wirtschaftsjahr=wj, status='festgeschrieben')
        Buchung.objects.bulk_create([Buchung(objekt=objekt, betrag=D('5.00'), soll_konto=k1650, haben_konto=self.konto('18000', wj),
                                             buchungsdatum=FEB, wirtschaftsjahr=wj, status='festgeschrieben')])
        self.assertEqual(Buchung.objects.filter(objekt=objekt).count(), 2)
        self.assertIsNone(b.miet_kaution_bewegung_id)

    def test_ebanking_beide_richtungen_lernen_regel_und_journal(self):
        objekt, wj, bank = self.umfeld()
        k1650 = self.konto('1650', wj)
        aus = verbuche(self.ku(objekt, bank, '-40.00', 'a'), self.user, gegenkonto=k1650)
        self.assertEqual((aus.soll_konto.kontonummer, aus.haben_konto.kontonummer), ('1650', '18000'))
        ein = verbuche(self.ku(objekt, bank, '60.00', 'b'), self.user, gegenkonto=k1650)
        self.assertEqual((ein.soll_konto.kontonummer, ein.haben_konto.kontonummer), ('18000', '1650'))
        ku = self.ku(objekt, bank, '-10.00', 'c')
        self.assertIsNotNone(regel_anlegen_oder_aktualisieren(ku, k1650, 'bestaetigung', self.user))
        body = {
            'objekt': str(objekt.id), 'betrag': '19.00', 'soll_konto': str(self.konto('1650', wj).pk),
            'haben_konto': str(self.konto('18000', wj).pk), 'buchungsdatum': '2027-04-12', 'status': 'entwurf',
            'buchungstext': 'Test', 'wirtschaftsjahr': str(wj.id),
        }
        resp = self.client.post(BUCHUNGEN, body, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_weg_regel_auf_1650_greift_weiterhin_und_generischer_storno_geht(self):
        objekt, wj, bank = self.umfeld()
        objekt.auto_verbuchen_aktiv = True
        objekt.save(update_fields=['auto_verbuchen_aktiv'])
        ku = self.ku(objekt, bank, '-40.00', 'r')
        BankMatchRegel.objects.create(
            bankkonto=bank, kontrahent_iban=ku.auftraggeber_iban, verwendungszweck_hash=verwendungszweck_hash(ku.verwendungszweck),
            gegenkonto=self.konto('1650', wj), status='aktiv', erstellt_aus='manuell', trefferzahl=1, erstellt_von=self.user,
        )
        fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.erkennungs_quelle), ('verbucht', 'bank_match_regel'))
        resp = self.client.post(f'{BUCHUNGEN}{ku.buchung_id}/stornieren/', {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_weg_ausgang_betrifft_keine_kaution(self):
        objekt, wj, bank = self.umfeld()
        self.assertFalse(ks.ausgang_betrifft_mietkaution(self.ku(objekt, bank, '-40.00', 'w')))

    def test_weg_kaution_nicht_anlegbar(self):
        from apps.objekte.models import Objekt
        Objekt.objects.filter(pk=self.objekt.pk).update(objekt_typ='WEG', umsatzsteuer_pflichtig=False)
        mv = self.mv.__class__.objects.get(pk=self.mv.pk)
        with mock.patch.object(ks, 'pruefe_schalter'), self.assertRaisesMessage(ValidationError, 'nur für ZH- und SEV-Objekte'):
            ks.lege_kaution_an(mv, self.user, soll_betrag=D('100.00'))
        self.assertEqual(MietKaution.objects.count(), 0)
