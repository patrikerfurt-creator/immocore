"""Phase 6c-2: REST - verbuchungsvorschau (GET) und verbuchen (POST), Fehlercodes, Detail mit Sollstellung/Gutschrift/Buchungsstatus."""
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APIClient

from apps.buchhaltung.models import MietBKAbrechnung, MietSollstellung, MietZahlung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.tests.bk_verbuchen_basis import D1, V2_ALT_GS, VerbuchenBasis

BASIS = '/api/v1/bk/abrechnungen'


class ApiBasis(VerbuchenBasis):

    def url(self, abr, zusatz):
        return f'{BASIS}/{abr.pk}/{zusatz}'

    def verbuchen(self, abr, daten=None, client=None, **extra):
        body = {'vorschau_hash': abr.vorschau_hash, 'abrechnungsdatum': D1.isoformat()}
        body.update(daten or {})
        return (client or self.client).post(self.url(abr, 'verbuchen/'), {**body, **extra}, format='json')


class VorschauApiTest(ApiBasis):

    def test_vorschau_buchungszeilen_je_mieter(self):
        abr = self.szenario()
        r = self.client.get(self.url(abr, 'verbuchungsvorschau/'), {'abrechnungsdatum': '2028-01-15'})
        self.assertEqual(r.status_code, 200, r.data)
        d = r.data
        self.assertEqual((d['status'], d['abrechnungsdatum'], d['vorschau_hash'], d['verbuchbar'], d['veraltet']), ('geprueft', '2028-01-15', abr.vorschau_hash, True, False))
        self.assertEqual((d['summen']['nachzahlung'], d['summen']['erstattung']), ('418.00', '0.00'))
        m1 = next(m for m in d['mieter'] if str(m['mietvertrag']) == str(self.v1.pk))
        self.assertEqual((m1['art'], m1['netto'], m1['ust'], m1['brutto'], m1['methode'], m1['faellig_am']), ('nachzahlung', '200.00', '38.00', '238.00', 'soll', '2028-02-14'))
        z1, z2 = m1['zeilen']
        self.assertEqual((z1['art'], z1['betrag'], z1['haben'], z1['steuer_kz'], z1['ust_satz'], z1['ba'], z1['buchungsdatum'], z1['buchung']),
                         ('erloes', '200.00', '41610 Erlöse BK-Abrechnung', 'ust_pflichtig', '19.00', '017', '2028-01-15', True))
        self.assertTrue(z1['soll'].startswith('Personenkonto '))
        self.assertEqual((z2['art'], z2['betrag'], z2['haben']), ('ust', '38.00', '1776 Umsatzsteuer (Verbindlichkeit)'))
        self.assertEqual(d['schalter'], {'aktiv': True, 'ust_aktiv': True, 'folgestellen_fertig': True, 'ust_noetig': True, 'frei': True, 'grund': None})
        self.assertEqual((d['hindernisse'], d['warnungen']), ([], []))
        self.assertEqual(MietSollstellung.objects.count(), 0)                 # nur lesend

    def test_ist_methode_zeigt_nur_nebenbuch(self):
        abr = self.szenario(methode='ist')
        d = self.client.get(self.url(abr, 'verbuchungsvorschau/')).data
        m1 = next(m for m in d['mieter'] if str(m['mietvertrag']) == str(self.v1.pk))
        self.assertEqual([(z['art'], z['buchung']) for z in m1['zeilen']], [('nebenbuch', False)])

    def test_erstattung_zeilen_und_summe(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        d = self.client.get(self.url(abr, 'verbuchungsvorschau/')).data
        self.assertEqual((d['summen']['nachzahlung'], d['summen']['erstattung']), ('0.00', '248.50'))
        m1 = next(m for m in d['mieter'] if str(m['mietvertrag']) == str(self.v1.pk))
        self.assertEqual([(z['art'], z['betrag'], z['ba']) for z in m1['zeilen']], [('erloes', '150.00', '018'), ('ust', '28.50', '018')])
        self.assertEqual(m1['zeilen'][0]['soll'], '41610 Erlöse BK-Abrechnung')

    def test_hindernis_datum_und_unabhaengig_vom_status(self):
        abr = self.szenario()
        d = self.client.get(self.url(abr, 'verbuchungsvorschau/'), {'abrechnungsdatum': '2027-12-31'}).data
        self.assertEqual([h['code'] for h in d['hindernisse']], ['abrechnungsdatum_ungueltig'])
        self.assertFalse(d['verbuchbar'])
        self.setze_fest(abr, 'versendet')
        r = self.client.get(self.url(abr, 'verbuchungsvorschau/'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('status_nicht_geprueft', [h['code'] for h in r.data['hindernisse']])

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=False, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_vorschau_geht_bei_ausgeschalteten_schaltern_und_zeigt_sie(self):
        abr = self.szenario()
        d = self.client.get(self.url(abr, 'verbuchungsvorschau/')).data
        self.assertEqual({k: d['schalter'][k] for k in ('aktiv', 'ust_aktiv', 'ust_noetig', 'frei')}, {'aktiv': False, 'ust_aktiv': False, 'ust_noetig': True, 'frei': False})
        self.assertIn('MIET_BK_ABRECHNUNG_AKTIV', d['schalter']['grund'])
        self.assertFalse(d['verbuchbar'])

    def test_veraltet_wird_angezeigt(self):
        abr = self.szenario()
        self.buche('50100', '100.00', date(2027, 3, 1))
        d = self.client.get(self.url(abr, 'verbuchungsvorschau/')).data
        self.assertEqual([h['code'] for h in d['hindernisse']].count('kosten_veraltet'), 1)          # N4: nicht doppelt
        self.assertFalse(d['verbuchbar'])

    def test_ungueltiges_datum_400(self):
        abr = self.szenario()
        self.assertEqual(self.client.get(self.url(abr, 'verbuchungsvorschau/'), {'abrechnungsdatum': '15.01.2028'}).status_code, 400)


class VerbuchenApiTest(ApiBasis):

    def test_verbuchen_200_mit_detail(self):
        abr = self.szenario()
        r = self.verbuchen(abr)
        self.assertEqual(r.status_code, 200, r.data)
        d = r.data
        self.assertEqual((d['status'], d['abrechnungsdatum'], d['verbucht_von'], d['aenderbar']), ('verbucht', '2028-01-15', self.user.pk, False))
        self.assertIsNone(d['ersetzt_durch'])
        m1 = next(m for m in d['mieterabrechnungen'] if str(m['mietvertrag']) == str(self.v1.pk))
        ss = MietSollstellung.objects.get(mietvertrag=self.v1, typ='bk_abrechnung')
        self.assertEqual(m1['buchungsstatus'], 'nachzahlung')
        self.assertEqual((m1['sollstellung']['id'], m1['sollstellung']['opos_nr'], m1['sollstellung']['status']), (ss.pk, ss.opos_nr, 'offen'))
        self.assertIsNone(m1['gutschrift'])
        self.assertEqual((m1['buchung_netto'], m1['buchung_ust'], m1['buchung_brutto']), ('200.00', '38.00', '238.00'))

    def test_detail_mit_gutschrift(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        d = self.verbuchen(abr).data
        m1 = next(m for m in d['mieterabrechnungen'] if str(m['mietvertrag']) == str(self.v1.pk))
        z = MietZahlung.objects.get(mietvertrag=self.v1, quelle='bk_erstattung')
        self.assertEqual((m1['buchungsstatus'], m1['sollstellung']), ('erstattung', None))
        self.assertEqual((m1['gutschrift']['id'], str(m1['gutschrift']['betrag']), str(m1['gutschrift']['guthaben']), m1['gutschrift']['status']), (z.pk, '178.50', '178.50', 'aktiv'))

    def test_detail_vor_dem_verbuchen_zeigt_offen(self):
        abr = self.szenario()
        d = self.client.get(f'{BASIS}/{abr.pk}/').data
        self.assertEqual({m['buchungsstatus'] for m in d['mieterabrechnungen']}, {'offen'})
        self.assertEqual(d['frist_bis'], '2028-12-31')

    def test_idempotent_zweiter_aufruf_200(self):
        abr = self.szenario()
        self.assertEqual(self.verbuchen(abr).status_code, 200)
        self.assertEqual(self.verbuchen(abr).status_code, 200)
        self.assertEqual(MietSollstellung.objects.filter(typ='bk_abrechnung').count(), 2)

    def test_pflichtfeld_hash(self):
        abr = self.szenario()
        self.assertEqual(self.client.post(self.url(abr, 'verbuchen/'), {}, format='json').status_code, 400)
        self.assertEqual(self.client.post(self.url(abr, 'verbuchen/'), {'vorschau_hash': 'zu kurz'}, format='json').status_code, 400)

    def test_409_veraltet_mit_code(self):
        abr = self.szenario()
        r = self.verbuchen(abr, vorschau_hash='0' * 64)
        self.assertEqual((r.status_code, r.data['code']), (409, 'veraltet'))

    def test_409_kosten_veraltet_mit_code(self):
        abr = self.szenario()
        self.buche('50100', '100.00', date(2027, 3, 1))
        r = self.verbuchen(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'kosten_veraltet'))

    def test_409_kosten_nicht_ermittelt_mit_code(self):
        abr = self.szenario()
        MietBKAbrechnung.objects.filter(pk=abr.pk).update(kostenbasis_hash='')
        r = self.verbuchen(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'kosten_nicht_ermittelt'))

    def test_409_status_mit_code(self):
        abr = self.szenario()
        self.setze_fest(abr, 'storniert')
        r = self.verbuchen(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'status'))

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=False, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_409_schalter_aus(self):
        abr = self.szenario()
        r = self.verbuchen(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'schalter_aus'))
        self.assertIn('MIET_BK_ABRECHNUNG_AKTIV', r.data['error'])

    def test_409_folgestellen_6c4_gesperrt_trotz_beider_schalter(self):
        abr = self.szenario()
        with mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            r = self.verbuchen(abr)
            vorschau = self.client.get(self.url(abr, 'verbuchungsvorschau/')).data
        self.assertEqual((r.status_code, r.data['code']), (409, 'schalter_aus'))
        self.assertIn('ausdrücklichen Freigabe', r.data['error'])
        self.assertEqual((vorschau['schalter']['folgestellen_fertig'], vorschau['schalter']['frei'], vorschau['verbuchbar']), (False, False, False))
        self.assertIn('ausdrücklichen Freigabe', vorschau['schalter']['grund'])
        self.assertEqual(MietSollstellung.objects.count(), 0)

    def test_400_fristausnahme_ohne_notwendigkeit(self):
        abr = self.szenario()
        admin = get_user_model().objects.create_superuser('api-admin2', password='x')
        client = APIClient()
        client.force_authenticate(admin)
        r = self.verbuchen(abr, client=client, frist_ausnahme_begruendung='Eine ausreichend lange Begründung')
        self.assertEqual(r.status_code, 400, r.data)
        self.assertIn('nicht nötig', r.data['error'])
        self.assertEqual(MietBKAbrechnung.objects.get(pk=abr.pk).frist_ausnahme_begruendung, '')

    def test_400_begruendung_zu_lang(self):
        abr = self.szenario()
        self.assertEqual(self.verbuchen(abr, frist_ausnahme_begruendung='x' * 2001).status_code, 400)

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=False)
    def test_409_ust_schalter_aus(self):
        abr = self.szenario()
        r = self.verbuchen(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'ust_schalter_aus'))

    def test_409_vorversion_inaktiv(self):
        abr1 = self.szenario()
        self.setze_fest(abr1, 'verbucht')
        abr2 = self.setze_fest(self.korrekturversion(abr1, '1500.00', '285.00'), 'geprueft')
        self.setze_fest(abr1, 'storniert')
        r = self.verbuchen(abr2, vorschau_hash='a' * 64)
        self.assertEqual((r.status_code, r.data['code']), (409, 'vorversion_inaktiv'))

    def test_400_hindernisse_mit_liste(self):
        abr = self.szenario()
        r = self.verbuchen(abr, abrechnungsdatum='2027-12-31')
        self.assertEqual(r.status_code, 400)
        self.assertEqual([h['code'] for h in r.data['hindernisse']], ['abrechnungsdatum_ungueltig'])
        self.assertEqual(MietSollstellung.objects.count(), 0)

    def test_403_fristausnahme_ohne_superuser(self):
        abr = self.szenario()
        self.heute.return_value = date(2029, 1, 10)
        r = self.verbuchen(abr, abrechnungsdatum='2029-01-05', frist_ausnahme_begruendung='Eine ausreichend lange Begründung')
        self.assertEqual(r.status_code, 403, r.data)
        self.assertEqual(MietSollstellung.objects.count(), 0)

    def test_fristausnahme_superuser_200(self):
        from apps.konten.services import kontenrahmen_miete_nachziehen
        from apps.objekte.models import Wirtschaftsjahr
        abr = self.szenario()
        Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2029, beginn_monat=1, status='offen')
        kontenrahmen_miete_nachziehen(self.objekt)
        self.heute.return_value = date(2029, 1, 10)
        admin = get_user_model().objects.create_superuser('api-admin', password='x')
        client = APIClient()
        client.force_authenticate(admin)
        r = self.verbuchen(abr, client=client, abrechnungsdatum='2029-01-05', frist_ausnahme_begruendung='Eine ausreichend lange Begründung')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((r.data['frist_ausnahme_begruendung'], r.data['frist_ausnahme_von']), ('Eine ausreichend lange Begründung', admin.pk))
        self.assertIsNotNone(r.data['frist_ausnahme_am'])

    def test_nicht_angemeldet_ist_401_oder_403(self):
        abr = self.szenario()
        r = APIClient().post(self.url(abr, 'verbuchen/'), {'vorschau_hash': abr.vorschau_hash}, format='json')
        self.assertIn(r.status_code, (401, 403))
        self.assertIn(APIClient().get(self.url(abr, 'verbuchungsvorschau/')).status_code, (401, 403))

    def test_unbekannte_abrechnung_404(self):
        from uuid import uuid4
        self.assertEqual(self.client.post(f'{BASIS}/{uuid4()}/verbuchen/', {'vorschau_hash': 'a' * 64}, format='json').status_code, 404)

    def test_rest_storno_der_bk_sollstellung_und_gutschrift_bleibt_400(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuchen(abr)
        z = MietZahlung.objects.filter(quelle='bk_erstattung').first()
        r = self.client.post(f'/api/v1/miet-zahlungen/{z.pk}/stornieren/', {'grund': 'Test'}, format='json')
        self.assertEqual(r.status_code, 400, r.data)
