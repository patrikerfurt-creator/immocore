"""Phase 6b-2: REST - vorschau, berechne, pruefen, pruefung-zuruecknehmen, externe-verteilung, altsystem-vorauszahlung, Detail mit Mieterabrechnungen."""
import uuid

from rest_framework.test import APIClient

from apps.buchhaltung.models import MietBKAbrechnung, MietBKMieterabrechnung
from apps.buchhaltung.tests.bk_berechnung_basis import BerechnungsBasis

BASIS = '/api/v1'
BEGR = 'Vorauszahlungen aus dem Altsystem laut Mieterkonto'


class ApiBasis(BerechnungsBasis):

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1, art='gewerbe', option=True, nk='50.00')
        self.v2 = self.vertrag_abr(self.e2)
        self.abr = self.abrechnung()
        self.p = self.position(self.abr, '1000.00', '190.00', 'einheiten')

    def url(self, zusatz=''):
        return f'{BASIS}/bk/abrechnungen/{self.abr.pk}/{zusatz}'

    def post(self, zusatz, daten=None):
        return self.client.post(self.url(zusatz), daten or {}, format='json')

    def mieter(self, daten, vertrag):
        return next(m for m in daten['mieterabrechnungen'] if str(m['mietvertrag']) == str(vertrag.pk))


class VorschauApiTest(ApiBasis):

    def test_vorschau_ohne_persistenz_mit_hash(self):
        r = self.client.get(self.url('vorschau/'))
        self.assertEqual(r.status_code, 200, r.data)
        d = r.data
        self.assertEqual((d['status'], d['berechenbar'], d['vollstaendig'], len(d['vorschau_hash'])), ('entwurf', True, True, 64))
        self.assertEqual((d['summen']['kosten'], d['summen']['umgelegt'], d['summen']['vermieteranteil']), ('1190.00', '1190.00', '0.00'))
        m1, m2 = self.mieter(d, self.v1), self.mieter(d, self.v2)
        self.assertEqual((m1['kosten_netto'], m1['kosten_ust'], m1['kosten_brutto'], m1['richtung']), ('500.00', '95.00', '595.00', 'nachzahlung'))
        self.assertEqual((m2['kosten_netto'], m2['kosten_ust'], m2['kosten_brutto']), ('595.00', '0.00', '595.00'))
        self.assertEqual(len(m1['positionen']), 1)
        self.assertEqual(MietBKMieterabrechnung.objects.count(), 0)
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.vorschau_hash), ('entwurf', ''))

    def test_vorschau_bei_hindernis_liefert_erreichbares_und_berechenbar_false(self):
        self.position(self.abr, '10.00', '0.00', 'extern', 'heizung')
        d = self.client.get(self.url('vorschau/')).data
        self.assertEqual((d['berechenbar'], d['vollstaendig']), (False, False))
        self.assertIn('extern_ohne_verteilung', [h['code'] for h in d['hindernisse']])

    def test_404_und_401(self):
        self.assertEqual(self.client.get(f'{BASIS}/bk/abrechnungen/{uuid.uuid4()}/vorschau/').status_code, 404)
        self.assertIn(APIClient().get(self.url('vorschau/')).status_code, (401, 403))


class BerechneApiTest(ApiBasis):

    def test_berechne_200_mit_detail(self):
        r = self.post('berechne/')
        self.assertEqual(r.status_code, 200, r.data)
        d = r.data
        self.assertEqual((d['status'], d['summe_umgelegt'], d['summe_vermieteranteil'], d['berechenbar']), ('berechnet', '1190.00', '0.00', True))
        self.assertEqual(len(d['mieterabrechnungen']), 2)
        m1 = self.mieter(d, self.v1)
        self.assertEqual((m1['richtung'], m1['ergebnis_brutto'], m1['buchung_brutto'], m1['vertragsnummer'], m1['einheit_nr']),
                         ('nachzahlung', '595.00', '595.00', self.v1.vertragsnummer, '1'))
        self.assertEqual(m1['positionen'][0]['betrag_netto'], '500.00')
        self.assertEqual(d['vorschau_hash'], self.client.get(self.url('vorschau/')).data['vorschau_hash'])

    def test_berechne_mit_hindernis_400_mit_liste(self):
        self.position(self.abr, '10.00', '0.00', 'extern', 'heizung')
        r = self.post('berechne/')
        self.assertEqual(r.status_code, 400)
        self.assertIn('error', r.data)
        self.assertIn('extern_ohne_verteilung', [h['code'] for h in r.data['hindernisse']])
        self.assertEqual(MietBKMieterabrechnung.objects.count(), 0)

    def test_berechne_ab_verbucht_409(self):
        self.setze_status(self.abr, 'verbucht')
        self.assertEqual(self.post('berechne/').status_code, 409)

    def test_detail_zeigt_mieterabrechnungen_hindernisse_und_warnungen(self):
        self.post('berechne/')
        d = self.client.get(self.url()).data
        self.assertEqual(len(d['mieterabrechnungen']), 2)
        self.assertTrue(d['berechenbar'])
        self.assertIn('altsystem_vz', d)
        self.assertTrue(all(w['schwere'] != 'hindernis' for w in d['warnungen']))
        liste = self.client.get(f'{BASIS}/bk/abrechnungen/?objekt={self.objekt.pk}').data
        self.assertNotIn('mieterabrechnungen', liste[0])


class PruefenApiTest(ApiBasis):

    def test_pruefen_und_zuruecknehmen(self):
        self.post('berechne/')
        r = self.post('pruefen/')
        self.assertEqual((r.status_code, r.data['status']), (200, 'geprueft'))
        r = self.post('pruefung-zuruecknehmen/')
        self.assertEqual((r.status_code, r.data['status']), (200, 'berechnet'))

    def test_pruefen_aus_entwurf_409(self):
        r = self.post('pruefen/')
        self.assertEqual(r.status_code, 409)
        self.assertIn('zuerst berechnen', r.data['error'])

    def test_pruefen_veraltet_409_mit_hinweis(self):
        self.post('berechne/')
        self.vorauszahlungen_stellen(self.v1, 1, 1)
        r = self.post('pruefen/')
        self.assertEqual(r.status_code, 409)
        self.assertIn('Kosten haben sich geändert, neu berechnen', r.data['error'])

    def test_zuruecknehmen_ohne_pruefung_409(self):
        self.post('berechne/')
        self.assertEqual(self.post('pruefung-zuruecknehmen/').status_code, 409)


class ExterneVerteilungApiTest(ApiBasis):

    def setUp(self):
        super().setUp()
        self.p_ext = self.position(self.abr, '1000.00', '190.00', 'extern', 'heizung', bezeichnung='Heizung')

    def daten(self, **kw):
        d = {'verteilung': {str(self.v1.pk): {'betrag_netto': '400.00', 'betrag_brutto': '476.00'},
                            str(self.v2.pk): {'betrag_netto': '300.00', 'betrag_brutto': '357.00'}}, 'begruendung': 'Messdienst-Abrechnung 2027'}
        d.update(kw)
        return d

    def test_setzen_200_und_danach_berechenbar(self):
        r = self.post(f'kostenpositionen/{self.p_ext.pk}/externe-verteilung/', self.daten())
        self.assertEqual(r.status_code, 200, r.data)
        pos = next(p for p in r.data['kostenpositionen'] if p['id'] == str(self.p_ext.pk))
        self.assertIn('externe_verteilung', pos['herkunft'])
        self.assertEqual(self.post('berechne/').status_code, 200)

    def test_fehler_400_404(self):
        self.assertEqual(self.post(f'kostenpositionen/{self.p_ext.pk}/externe-verteilung/', self.daten(begruendung='kurz')).status_code, 400)
        r = self.post(f'kostenpositionen/{self.p_ext.pk}/externe-verteilung/', self.daten(verteilung={str(self.v1.pk): {'betrag_netto': '9999', 'betrag_brutto': '9999'}}))
        self.assertEqual(r.status_code, 400)
        self.assertIn('übersteigt', r.data['error'])
        self.assertEqual(self.post(f'kostenpositionen/{uuid.uuid4()}/externe-verteilung/', self.daten()).status_code, 404)
        self.assertEqual(self.post(f'kostenpositionen/{self.p_ext.pk}/externe-verteilung/', {'begruendung': 'Messdienst-Abrechnung'}).status_code, 400)

    def test_position_mit_anderem_schluessel_400(self):
        r = self.post(f'kostenpositionen/{self.p.pk}/externe-verteilung/', self.daten())
        self.assertEqual(r.status_code, 400)

    def test_ab_verbucht_409(self):
        self.setze_status(self.abr, 'verbucht')
        self.assertEqual(self.post(f'kostenpositionen/{self.p_ext.pk}/externe-verteilung/', self.daten()).status_code, 409)

    def test_loeschen_der_position_ueber_delete_bleibt_moeglich(self):
        r = self.client.delete(self.url(f'kostenpositionen/{self.p_ext.pk}/'))
        self.assertEqual(r.status_code, 204)


class AltsystemApiTest(ApiBasis):

    def daten(self, **kw):
        d = {'mietvertrag': str(self.v1.pk), 'netto': '100.00', 'ust': '19.00', 'begruendung': BEGR}
        d.update(kw)
        return d

    def test_setzen_200_und_im_detail_sichtbar(self):
        self.post('berechne/')
        r = self.post('altsystem-vorauszahlung/', self.daten())
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['status'], 'entwurf')
        self.assertEqual(r.data['altsystem_vz'][str(self.v1.pk)]['netto'], '100.00')
        r = self.post('berechne/')
        m1 = self.mieter(r.data, self.v1)
        self.assertEqual((m1['vz_altsystem_netto'], m1['vz_altsystem_begruendung'], m1['ergebnis_netto']), ('100.00', BEGR, '400.00'))

    def test_fehler(self):
        self.assertEqual(self.post('altsystem-vorauszahlung/', self.daten(begruendung='kurz')).status_code, 400)
        self.assertEqual(self.post('altsystem-vorauszahlung/', self.daten(netto='-5.00')).status_code, 400)
        self.assertEqual(self.post('altsystem-vorauszahlung/', self.daten(mietvertrag=str(uuid.uuid4()))).status_code, 400)
        self.assertEqual(self.post('altsystem-vorauszahlung/', {'netto': '1.00'}).status_code, 400)
        self.assertEqual(self.post('altsystem-vorauszahlung/', self.daten(mietvertrag=str(self.v2.pk))).status_code, 400)      # steuerfrei mit USt
        self.setze_status(self.abr, 'geprueft')
        self.assertEqual(self.post('altsystem-vorauszahlung/', self.daten()).status_code, 409)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=self.abr.pk).altsystem_vz, {})
