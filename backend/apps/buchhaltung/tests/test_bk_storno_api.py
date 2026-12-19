"""Phase 6c-3: REST - ``korrektur`` (POST, 201 neue Version) und ``stornieren`` (POST, ganze Kette), Fehlercodes, Detail mit ``ersetzt``/``ersetzt_durch``/``storniert_*``."""
from unittest import mock
from uuid import uuid4

from django.test import override_settings
from rest_framework.test import APIClient

from apps.buchhaltung.models import MietBKAbrechnung, MietSollstellung, MietZahlung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D1, D2, KorrekturBasis
from apps.buchhaltung.tests.bk_verbuchen_basis import V2_ALT_GS
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung

BASIS = '/api/v1/bk/abrechnungen'
GRUND = 'Falsche Kosten erfasst'


class ApiKorrekturBasis(KorrekturBasis):

    def url(self, abr, zusatz):
        return f'{BASIS}/{abr.pk}/{zusatz}'

    def korrektur(self, abr, client=None):
        return (client or self.client).post(self.url(abr, 'korrektur/'), {}, format='json')

    def stornieren(self, abr, grund=GRUND, client=None):
        self.heute.return_value = D2
        return (client or self.client).post(self.url(abr, 'stornieren/'), {'grund': grund}, format='json')


class KorrekturApiTest(ApiKorrekturBasis):

    def test_korrektur_201_mit_detail_der_neuen_version(self):
        v1abr = self.verbuchte_v1()
        r = self.korrektur(v1abr)
        self.assertEqual(r.status_code, 201, r.data)
        d = r.data
        self.assertEqual((d['version'], d['status'], str(d['ersetzt']), d['ersetzt_durch'], d['aenderbar']), (2, 'entwurf', str(v1abr.pk), None, True))
        self.assertEqual((d['zeitraum_von'], d['zeitraum_bis'], d['frist_bis']), ('2027-01-01', '2027-12-31', '2028-12-31'))
        self.assertEqual(len(d['kostenpositionen']), 1)
        self.assertNotEqual(str(d['id']), str(v1abr.pk))
        self.assertEqual(MietBKAbrechnung.objects.count(), 2)

    def test_detail_der_vorversion_zeigt_ersetzt_durch(self):
        v1abr = self.verbuchte_v1()
        neu = self.korrektur(v1abr).data
        d = self.client.get(f'{BASIS}/{v1abr.pk}/').data
        self.assertEqual((d['status'], str(d['ersetzt_durch']), d['ersetzt']), ('verbucht', str(neu['id']), None))

    def test_zweite_korrektur_409(self):
        v1abr = self.verbuchte_v1()
        self.assertEqual(self.korrektur(v1abr).status_code, 201)
        r = self.korrektur(v1abr)
        self.assertEqual(r.status_code, 409, r.data)
        self.assertIn('Folgeversion', r.data['error'])
        self.assertEqual(MietBKAbrechnung.objects.count(), 2)

    def test_korrektur_eines_entwurfs_409(self):
        abr = self.szenario()
        self.assertEqual(self.korrektur(abr).status_code, 409)

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=False, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_korrektur_ohne_schalter_201(self):
        v1abr = self.szenario()
        self.setze_fest(v1abr, 'verbucht')
        self.assertEqual(self.korrektur(v1abr).status_code, 201)

    def test_unbekannt_404_und_nicht_angemeldet(self):
        v1abr = self.verbuchte_v1()
        self.assertEqual(self.client.post(f'{BASIS}/{uuid4()}/korrektur/', {}, format='json').status_code, 404)
        self.assertIn(APIClient().post(self.url(v1abr, 'korrektur/'), {}, format='json').status_code, (401, 403))

    def test_korrektur_verbuchen_ueber_rest_und_detail(self):
        v1abr = self.verbuchte_v1()
        neu = self.korrektur(v1abr).data
        v2 = MietBKAbrechnung.objects.get(pk=neu['id'])
        from apps.buchhaltung.services import bk_abrechnung_service as service
        for p in list(v2.kostenpositionen.all()):
            service.loesche_kostenposition(v2, p.pk)
        self.halb(v2, '1500.00', '285.00')
        self.berechne(v2)
        self.pruefe(v2)
        self.heute.return_value = D2
        r = self.client.post(self.url(v2, 'verbuchen/'), {'vorschau_hash': v2.vorschau_hash, 'abrechnungsdatum': D2.isoformat()}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        d = r.data
        m1 = next(m for m in d['mieterabrechnungen'] if str(m['mietvertrag']) == str(self.v1.pk))
        self.assertEqual((d['status'], str(d['ersetzt'])), ('verbucht', str(v1abr.pk)))
        self.assertEqual((m1['vorher_verbucht_brutto'], m1['buchung_netto'], m1['buchung_ust'], m1['buchung_brutto'], m1['buchungsstatus']), ('238.00', '100.00', '19.00', '119.00', 'nachzahlung'))
        self.assertEqual(self.client.get(f'{BASIS}/{v1abr.pk}/').data['status'], 'ersetzt')


class StornoApiTest(ApiKorrekturBasis):

    def test_stornieren_200_detail(self):
        abr = self.verbuchte_v1()
        r = self.stornieren(abr)
        self.assertEqual(r.status_code, 200, r.data)
        d = r.data
        self.assertEqual((d['status'], d['storniert_von'], d['storno_grund']), ('storniert', self.user.pk, GRUND))
        self.assertIsNotNone(d['storniert_am'])
        self.assertEqual({m['buchungsstatus'] for m in d['mieterabrechnungen']}, {'storniert'})
        self.assertEqual(MietSollstellung.objects.filter(typ='bk_abrechnung', storniert_am__isnull=False).count(), 2)

    def test_stornieren_der_gutschriften(self):
        abr = self.verbuchte_v1('1050.00', '199.50', v2_alt=V2_ALT_GS)
        r = self.stornieren(abr)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(MietZahlung.objects.filter(quelle='bk_erstattung', status='storniert').count(), 2)
        m1 = next(m for m in r.data['mieterabrechnungen'] if str(m['mietvertrag']) == str(self.v1.pk))
        self.assertEqual((m1['buchungsstatus'], m1['gutschrift']['status']), ('storniert', 'storniert'))

    def test_grund_pflicht_mindestens_10_zeichen_400(self):
        abr = self.verbuchte_v1()
        self.assertEqual(self.client.post(self.url(abr, 'stornieren/'), {}, format='json').status_code, 400)
        for grund in ('', 'kurz', '         x'):
            self.assertEqual(self.client.post(self.url(abr, 'stornieren/'), {'grund': grund}, format='json').status_code, 400, grund)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=abr.pk).status, 'verbucht')

    def test_409_status_mit_code(self):
        abr = self.szenario()                                                          # geprueft
        r = self.stornieren(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'status'))

    def test_409_bezahlt_mit_liste(self):
        abr = self.verbuchte_v1()
        ss = self.sollstellungen(self.v1)[0]
        erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), D('0.01'), D1, self.user, sollstellungs_ids=[ss.pk])
        r = self.stornieren(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'storno_blockiert'))
        self.assertEqual([(h['code'], h['mietvertrag_id']) for h in r.data['hindernisse']], [('storno_bezahlt', str(self.v1.pk))])
        self.assertEqual(MietBKAbrechnung.objects.get(pk=abr.pk).status, 'verbucht')

    def test_409_offener_nachfolger(self):
        abr = self.verbuchte_v1()
        self.assertEqual(self.korrektur(abr).status_code, 201)
        r = self.stornieren(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'offener_nachfolger'))
        self.assertIn('Korrekturentwurf', r.data['error'])
        neu = MietBKAbrechnung.objects.get(ersetzt=abr)
        self.assertEqual(self.client.delete(f'{BASIS}/{neu.pk}/').status_code, 204)          # Entwurf loeschen ...
        self.assertEqual(self.stornieren(abr).status_code, 200)                              # ... dann geht der Storno

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=False, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_409_schalter_aus(self):
        abr = self.szenario()
        self.setze_fest(abr, 'verbucht')
        r = self.stornieren(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'schalter_aus'))

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_409_ust_schalter_aus(self):
        abr = self.szenario()
        # (Schalter beim Verbuchen EIN gewesen: Beleg direkt anlegen ist ohne Schalter nicht moeglich, daher Zustand ueber den Service mit offenem UST-Schalter herstellen)
        with override_settings(MIET_BK_ABRECHNUNG_UST_AKTIV=True):
            self.verbuche(abr)
        r = self.stornieren(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'ust_schalter_aus'))

    def test_folgestellen_sperre_409(self):
        abr = self.verbuchte_v1()
        with mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            r = self.stornieren(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'schalter_aus'))

    def test_kette_per_rest_stornieren_und_detail_beider_versionen(self):
        v1abr = self.verbuchte_v1()
        v2abr = self.verbuchte_v2(v1abr, datum=D1)
        self.assertEqual(self.stornieren(v1abr).status_code, 409)                              # nur die neueste Version
        r = self.stornieren(v2abr)
        self.assertEqual(r.status_code, 200, r.data)
        d1 = self.client.get(f'{BASIS}/{v1abr.pk}/').data
        self.assertEqual((d1['status'], str(d1['ersetzt_durch'])), ('ersetzt', str(v2abr.pk)))
        self.assertEqual((r.data['status'], str(r.data['ersetzt'])), ('storniert', str(v1abr.pk)))
        self.assertEqual(MietSollstellung.objects.filter(typ='bk_abrechnung', storniert_am__isnull=True).count(), 0)

    def test_unbekannt_404_und_nicht_angemeldet(self):
        abr = self.verbuchte_v1()
        self.assertEqual(self.client.post(f'{BASIS}/{uuid4()}/stornieren/', {'grund': GRUND}, format='json').status_code, 404)
        self.assertIn(APIClient().post(self.url(abr, 'stornieren/'), {'grund': GRUND}, format='json').status_code, (401, 403))
        self.assertEqual(MietBKAbrechnung.objects.get(pk=abr.pk).status, 'verbucht')
