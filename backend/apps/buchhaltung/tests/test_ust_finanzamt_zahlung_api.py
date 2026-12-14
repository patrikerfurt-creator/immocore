"""Stufe 5a-2b: REST/E-Banking der Finanzamt-Zahlung.

  POST e-banking/bank-buchungen/<id>/verbuchen/   {buchungs_typ: 'ust_finanzamt', zeitraum_von[, objekt]}
  POST e-banking/bank-buchungen/<id>/storno/      {begruendung}   (leitet auf den Finanzamt-Storno um)
  GET  ust-finanzamt-zahlungen/                   Liste (Query objekt, zeitraum_von, status)
  GET  ust-finanzamt-zahlungen/<id>/
  POST ust-finanzamt-zahlungen/<id>/stornieren/   {grund}
  POST buchungen/<id>/stornieren|neu-buchen/, PUT/PATCH/DELETE buchungen/<id>/  -> 400 (nur ueber den Finanzamt-Weg)
"""
import uuid
from datetime import date
from unittest import mock

from rest_framework.test import APIClient

from apps.buchhaltung.models import BankMatchRegel, Buchung, Kontoumsatz, UStFinanzamtZahlung
from apps.buchhaltung.services.ust_voranmeldung_sperre_service import MSG_BUCHUNG_UST_FINANZAMT_ZAHLUNG
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import UStVoranmeldungKonflikt
from apps.buchhaltung.tests.miet_basis import D, lege_objekt, lege_wj
from apps.buchhaltung.tests.ust_fa_hilfen import FaBasis, FaErstattungsBasis, ZAHLTAG
from apps.konten.models import Konto

EB = '/api/v1/e-banking/bank-buchungen/'
FA = '/api/v1/ust-finanzamt-zahlungen/'
VA = '/api/v1/ust-voranmeldungen/'
BUCHUNGEN = '/api/v1/buchungen/'


class _Api(FaBasis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def verbuche_api(self, ku, von='2027-02-01', **extra):
        body = {'buchungs_typ': 'ust_finanzamt', 'zeitraum_von': von}
        body.update(extra)
        return self.client.post(f'{EB}{ku.pk}/verbuchen/', body, format='json')


class EbankingZweigTest(_Api):

    def test_verbuchen_200_buchung_zahlung_kontoumsatz(self):
        ku = self.ku('-100.00')
        resp = self.verbuche_api(ku, notiz='Zahlung USt 02/2027')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual((resp.data['id'], resp.data['status']), (str(ku.pk), 'verbucht'))
        z = UStFinanzamtZahlung.objects.get()
        self.assertEqual((z.betrag, z.status, z.kontoumsatz_id), (D('100.00'), 'aktiv', ku.id))
        b = z.buchung
        self.assertEqual((b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.buchungsart.nr), ('1780', '18000', '046'))
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id, ku.notiz), ('verbucht', b.id, 'Zahlung USt 02/2027'))
        self.assertEqual(self.offen(), D('128.00'))

    def test_nichts_gelernt_keine_regel(self):
        ku = self.ku('-228.00')
        self.assertEqual(self.verbuche_api(ku).status_code, 200)
        self.assertEqual(BankMatchRegel.objects.count(), 0)

    def test_objekt_parameter_optional_aber_muss_passen(self):
        ku = self.ku('-10.00')
        ok = self.verbuche_api(ku, objekt=str(self.objekt.pk))
        self.assertEqual(ok.status_code, 200, ok.data)
        fremd = lege_objekt('990405')
        ku2 = self.ku('-10.00', date(2027, 3, 11))
        resp = self.verbuche_api(ku2, objekt=str(fremd.pk))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(UStFinanzamtZahlung.objects.count(), 1)

    def test_fehler_400_ohne_zustandsaenderung(self):
        ku = self.ku('-10.00')
        vorher = self.zustand()
        faelle = [
            ({'zeitraum_von': None}, 'zeitraum_von'),                                    # fehlt
            ({'zeitraum_von': 'kein-datum'}, 'ungültiges Datum'),
            ({'zeitraum_von': '2027-03-01'}, 'keine verbuchte Voranmeldung'),
            ({'zeitraum_von': '2027-02-02'}, 'keine verbuchte Voranmeldung'),
            ({'objekt': 'xyz'}, 'ungültige ID'),
        ]
        for extra, text in faelle:
            body = {'buchungs_typ': 'ust_finanzamt', 'zeitraum_von': '2027-02-01'}
            body.update(extra)
            body = {k: v for k, v in body.items() if v is not None}
            resp = self.client.post(f'{EB}{ku.pk}/verbuchen/', body, format='json')
            self.assertEqual(resp.status_code, 400, (extra, resp.data))
            self.assertIn(text, str(resp.data['error']), extra)
        self.assertEqual(self.zustand(), vorher)

    def test_zu_hoch_und_falsche_richtung_400(self):
        for betrag, text in (('-228.01', 'übersteigt'), ('228.00', 'Falsche Richtung')):
            ku = self.ku(betrag)
            resp = self.verbuche_api(ku)
            self.assertEqual(resp.status_code, 400, resp.data)
            self.assertIn(text, resp.data['error'])
        self.assertEqual(UStFinanzamtZahlung.objects.count(), 0)

    def test_bereits_verbucht_400_und_nicht_doppelt(self):
        ku = self.ku('-100.00')
        self.assertEqual(self.verbuche_api(ku).status_code, 200)
        resp = self.verbuche_api(ku)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('bereits verbucht', resp.data['error'])
        self.assertEqual(UStFinanzamtZahlung.objects.count(), 1)

    def test_zustandskonflikt_aus_dem_service_ist_409(self):
        ku = self.ku('-100.00')
        with mock.patch(
            'apps.buchhaltung.services.ust_finanzamt_zahlung_service.verbuche_finanzamt_zahlung',
            side_effect=UStVoranmeldungKonflikt('Dieser Kontoumsatz ist bereits verbucht.'),
        ):
            resp = self.verbuche_api(ku)
        self.assertEqual(resp.status_code, 409, resp.data)

    def test_kontoumsatz_ohne_objekt_400(self):
        ku = self.ku('-10.00', objekt=None)
        resp = self.verbuche_api(ku)
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_wj_geschlossen_400(self):
        self.wj_2028(status='abgeschlossen')
        ku = self.ku('-10.00', date(2028, 1, 10))
        resp = self.verbuche_api(ku)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('abgeschlossen', resp.data['error'])
        self.assertEqual(UStFinanzamtZahlung.objects.count(), 0)


class ErstattungApiTest(FaErstattungsBasis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_erstattung_per_eingang(self):
        ku = self.ku('228.00')
        resp = self.client.post(
            f'{EB}{ku.pk}/verbuchen/', {'buchungs_typ': 'ust_finanzamt', 'zeitraum_von': '2027-02-01'}, format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        z = UStFinanzamtZahlung.objects.get()
        self.assertEqual(z.betrag, D('-228.00'))
        self.assertEqual(self.offen(), D('0.00'))
        liste = self.client.get(FA, {'objekt': str(self.objekt.pk)}).json()
        self.assertEqual(liste[0]['art'], 'erstattung')


class EbankingStornoApiTest(_Api):

    def test_storno_leitet_um(self):
        ku = self.ku('-228.00')
        self.assertEqual(self.verbuche_api(ku).status_code, 200)
        resp = self.client.post(f'{EB}{ku.pk}/storno/', {'begruendung': 'Irrtum'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'importiert')
        z = UStFinanzamtZahlung.objects.get()
        self.assertEqual((z.status, z.storno_grund), ('storniert', 'Irrtum'))
        self.assertEqual(self.offen(), D('228.00'))
        self.assertEqual(self.konto_saldo('18000'), D('0.00'))

    def test_storno_ohne_begruendung_400(self):
        ku = self.ku('-228.00')
        self.verbuche_api(ku)
        resp = self.client.post(f'{EB}{ku.pk}/storno/', {}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(UStFinanzamtZahlung.objects.get().status, 'aktiv')


class GenerischeGuardsTest(_Api):

    def setUp(self):
        super().setUp()
        self.verbuche_api(self.ku('-100.00'))
        self.z = UStFinanzamtZahlung.objects.get()
        self.b = self.z.buchung

    def test_stornieren_400(self):
        vorher = Buchung.objects.count()
        resp = self.client.post(f'{BUCHUNGEN}{self.b.pk}/stornieren/', {}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data['error'], MSG_BUCHUNG_UST_FINANZAMT_ZAHLUNG)
        self.b.refresh_from_db()
        self.assertEqual(self.b.status, 'festgeschrieben')
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_neu_buchen_400_auch_bei_status_storniert(self):
        Buchung.objects.filter(pk=self.b.pk).update(status='storniert')
        vorher = Buchung.objects.count()
        resp = self.client.post(f'{BUCHUNGEN}{self.b.pk}/neu-buchen/', {}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data['error'], MSG_BUCHUNG_UST_FINANZAMT_ZAHLUNG)
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_put_patch_delete_400(self):
        for methode in ('put', 'patch'):
            resp = getattr(self.client, methode)(f'{BUCHUNGEN}{self.b.pk}/', {'buchungstext': 'manipuliert'}, format='json')
            self.assertEqual(resp.status_code, 400, (methode, resp.data))
            self.assertEqual(resp.data['error'], MSG_BUCHUNG_UST_FINANZAMT_ZAHLUNG)
        resp = self.client.delete(f'{BUCHUNGEN}{self.b.pk}/')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.b.refresh_from_db()
        self.assertNotEqual(self.b.buchungstext, 'manipuliert')
        self.assertTrue(Buchung.objects.filter(pk=self.b.pk).exists())

    def test_storno_gegenbuchung_ebenfalls_geschuetzt(self):
        z = self.storniere_fa(self.z)
        gegen = z.storno_buchung
        for pfad, methode in ((f'{BUCHUNGEN}{gegen.pk}/stornieren/', 'post'), (f'{BUCHUNGEN}{gegen.pk}/', 'delete')):
            resp = getattr(self.client, methode)(pfad)
            self.assertEqual(resp.status_code, 400, (pfad, resp.data))
            self.assertEqual(resp.data['error'], MSG_BUCHUNG_UST_FINANZAMT_ZAHLUNG)

    def test_fremde_buchung_unveraendert_stornierbar(self):
        """Der Guard trifft nur Finanzamt-Zahlungen: eine normale Buchung desselben Objekts bleibt stornierbar."""
        frei = Buchung.objects.create(
            objekt=self.objekt, betrag=D('5.00'), soll_konto=self.konto('1780'), haben_konto=self.konto('18000'),
            buchungsdatum=ZAHLTAG, wirtschaftsjahr=self.wj, status='festgeschrieben', erstellt_von=self.user,
        )
        resp = self.client.post(f'{BUCHUNGEN}{frei.pk}/stornieren/', {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)


class RestEndpunkteTest(_Api):

    def setUp(self):
        super().setUp()
        self.verbuche_api(self.ku('-100.00'))
        self.verbuche_api(self.ku('-28.00', date(2027, 3, 11)))
        self.z1 = UStFinanzamtZahlung.objects.get(betrag=D('100.00'))

    def test_liste_filter_und_felder(self):
        liste = self.client.get(FA, {'objekt': str(self.objekt.pk), 'zeitraum_von': '2027-02-01'}).json()
        self.assertEqual([z['betrag'] for z in liste], ['28.00', '100.00'])       # neueste zuerst
        z = liste[1]
        self.assertEqual(
            (z['status'], z['art'], z['zeitraum_von'], z['zeitraum_bis'], z['datum'], z['objekt_id'], z['buchung_id']),
            ('aktiv', 'zahlung', '2027-02-01', '2027-02-28', '2027-03-10', str(self.objekt.pk), str(self.z1.buchung_id)),
        )
        self.assertEqual(z['kontoumsatz_id'], str(self.z1.kontoumsatz_id))
        self.assertEqual(self.client.get(FA, {'objekt': str(self.objekt.pk), 'zeitraum_von': '2027-03-01'}).json(), [])
        self.assertEqual(self.client.get(FA, {'status': 'storniert'}).json(), [])
        andere = lege_objekt('990406')
        self.assertEqual(self.client.get(FA, {'objekt': str(andere.pk)}).json(), [])
        self.assertEqual(self.client.get(FA, {'objekt': 'xyz'}).status_code, 400)

    def test_retrieve_und_404(self):
        self.assertEqual(self.client.get(f'{FA}{self.z1.pk}/').json()['id'], str(self.z1.pk))
        self.assertEqual(self.client.get(f'{FA}{uuid.uuid4()}/').status_code, 404)

    def test_serializer_read_only_keine_schreibwege(self):
        self.assertEqual(self.client.post(FA, {'betrag': '1.00'}, format='json').status_code, 405)
        self.assertEqual(self.client.delete(f'{FA}{self.z1.pk}/').status_code, 405)
        self.assertEqual(self.client.patch(f'{FA}{self.z1.pk}/', {'betrag': '1.00'}, format='json').status_code, 405)

    def test_nur_angemeldet(self):
        anonym = APIClient()
        self.assertIn(anonym.get(FA).status_code, (401, 403))
        self.assertIn(anonym.post(f'{FA}{self.z1.pk}/stornieren/', {'grund': 'x'}, format='json').status_code, (401, 403))

    def test_stornieren_200(self):
        resp = self.client.post(f'{FA}{self.z1.pk}/stornieren/', {'grund': 'Falsche Zuordnung'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual((resp.data['status'], resp.data['storno_grund']), ('storniert', 'Falsche Zuordnung'))
        self.assertIsNotNone(resp.data['storno_buchung_id'])
        self.assertEqual(self.offen(), D('200.00'))
        ku = Kontoumsatz.objects.get(pk=self.z1.kontoumsatz_id)
        self.assertEqual(ku.status, 'importiert')

    def test_stornieren_ohne_grund_400(self):
        for body in ({}, {'grund': ''}, {'grund': '  '}):
            resp = self.client.post(f'{FA}{self.z1.pk}/stornieren/', body, format='json')
            self.assertEqual(resp.status_code, 400, resp.data)
        self.z1.refresh_from_db()
        self.assertEqual(self.z1.status, 'aktiv')

    def test_stornieren_doppelt_409_unbekannt_404(self):
        self.assertEqual(self.client.post(f'{FA}{self.z1.pk}/stornieren/', {'grund': 'x'}, format='json').status_code, 200)
        resp = self.client.post(f'{FA}{self.z1.pk}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(resp.status_code, 409, resp.data)
        self.assertEqual(self.client.post(f'{FA}{uuid.uuid4()}/stornieren/', {'grund': 'x'}, format='json').status_code, 404)
        self.assertEqual(self.client.post(f'{FA}kaputt/stornieren/', {'grund': 'x'}, format='json').status_code, 400)

    def test_stornieren_geschlossenes_wj_400(self):
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        resp = self.client.post(f'{FA}{self.z1.pk}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.z1.refresh_from_db()
        self.assertEqual(self.z1.status, 'aktiv')

    def test_voranmeldung_zeigt_offenen_betrag_konsistent(self):
        d = self.client.get(f'{VA}{self.va.pk}/').json()
        self.assertEqual((d['zahllast'], d['offener_betrag']), ('228.00', '100.00'))
        self.client.post(f'{FA}{self.z1.pk}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(self.client.get(f'{VA}{self.va.pk}/').json()['offener_betrag'], '200.00')

    def test_voranmeldung_storno_warnt_bei_aktiven_zahlungen(self):
        resp = self.client.post(f'{VA}{self.va.pk}/stornieren/', {'grund': 'Fehler'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.json()['status'], 'storniert')
        hinweise = resp.json()['hinweise']
        self.assertEqual(len(hinweise), 1)
        self.assertIn('2 aktive Zahlung', hinweise[0])
        self.assertIn('128.00', hinweise[0])
        # die Zahlungen bleiben aktiv
        self.assertEqual(UStFinanzamtZahlung.objects.filter(status='aktiv').count(), 2)

    def test_voranmeldung_storno_ohne_zahlungen_kein_hinweis(self):
        for z in UStFinanzamtZahlung.objects.filter(status='aktiv'):
            self.client.post(f'{FA}{z.pk}/stornieren/', {'grund': 'x'}, format='json')
        resp = self.client.post(f'{VA}{self.va.pk}/stornieren/', {'grund': 'Fehler'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertNotIn('hinweise', resp.json())
