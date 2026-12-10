"""Stufe 4c-2: REST der Mieter-Lastschrift (miet-lastschriftlaeufe) und der Ruecklastschrift (miet-zahlungen)."""
import xml.etree.ElementTree as ET
from datetime import date

from rest_framework.test import APIClient

from apps.buchhaltung.models import LastschriftLauf, MietZahlung
from apps.buchhaltung.tests.miet_lastschrift_hilfen import D, EINZUG, LsIstBasis
from apps.buchhaltung.tests.miet_zahlung_hilfen import Z1

LAEUFE = '/api/v1/miet-lastschriftlaeufe/'
ZAHLUNGEN = '/api/v1/miet-zahlungen/'
WEG_LAEUFE = '/api/v1/lastschrift-laeufe/'
NS = {'p': 'urn:iso:std:iso:20022:tech:xsd:pain.008.003.02'}


class _Api:
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.ss = self.sollstellung()

    def kandidaten(self, **extra):
        p = {'objekt': str(self.objekt.id), 'einzugsdatum': EINZUG.isoformat(), **extra}
        return self.client.get(LAEUFE + 'kandidaten/', p)

    def erstellen(self, **extra):
        body = {'objekt': str(self.objekt.id), 'einzugsdatum': EINZUG.isoformat(), **extra}
        return self.client.post(LAEUFE + 'erstellen/', body, format='json')

    def lauf_ueber_api(self):
        resp = self.erstellen()
        self.assertEqual(resp.status_code, 201, resp.content)
        return LastschriftLauf.objects.get(pk=resp.data['lauf']['id'])


class KandidatenApiTest(_Api, LsIstBasis):

    def test_antwortform_betraege_als_text(self):
        mv2 = self.neuer_vertrag()                      # ohne Mandat
        self.sollstellung(mv=mv2)
        resp = self.kandidaten()
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual(d['objekt_id'], str(self.objekt.id))
        self.assertEqual(d['einzugsdatum'], '2027-02-28')
        self.assertEqual((d['anzahl_positionen'], d['summe'], d['summe_ohne_mandat'], d['summe_ausgeschlossen']),
                         (1, '1428.00', '1428.00', '0.00'))
        pos = d['positionen'][0]
        self.assertEqual((pos['betrag'], pos['seq_typ'], pos['end_to_end_id']), ('1428.00', 'RCUR', self.ss.opos_nr))
        self.assertEqual(d['ohne_mandat'][0]['grund'], 'Kein aktives SEPA-Mandat')
        self.assertEqual(d['ausgeschlossen'], [])
        self.assertIn('hinweise', d)

    def test_fehler_400(self):
        self.assertEqual(self.client.get(LAEUFE + 'kandidaten/', {'einzugsdatum': '2027-02-28'}).status_code, 400)
        self.assertEqual(self.client.get(LAEUFE + 'kandidaten/', {'objekt': str(self.objekt.id)}).status_code, 400)
        r = self.kandidaten(einzugsdatum='28.02.2027')
        self.assertEqual(r.status_code, 400)
        self.assertIn('error', r.data)

    def test_weg_objekt_400(self):
        self.objekt.objekt_typ = 'WEG'
        self.objekt.umsatzsteuer_pflichtig = False
        self.objekt.save()
        r = self.kandidaten()
        self.assertEqual(r.status_code, 400)
        self.assertIn('WEG', r.data['error'])

    def test_mietvertrag_ids_filter_und_ungueltig(self):
        self.assertEqual(self.kandidaten(mietvertrag_ids=str(self.mv.id)).data['anzahl_positionen'], 1)
        self.assertEqual(self.kandidaten(mietvertrag_ids='kein-uuid').status_code, 400)

    def test_authentifizierung_noetig(self):
        resp = APIClient().get(LAEUFE + 'kandidaten/', {'objekt': str(self.objekt.id), 'einzugsdatum': '2027-02-28'})
        self.assertIn(resp.status_code, (401, 403))


class ErstellenApiTest(_Api, LsIstBasis):

    def test_201_form(self):
        resp = self.erstellen()
        self.assertEqual(resp.status_code, 201, resp.content)
        lauf = resp.data['lauf']
        self.assertEqual((lauf['quelle'], lauf['status'], lauf['faelligkeitsdatum'], lauf['anzahl_positionen'],
                          lauf['gesamt_summe'], lauf['buchungen_erstellt']),
                         ('miete', 'erstellt', '2027-02-28', 1, '1428.00', True))
        self.assertEqual(lauf['positionen'][0]['betrag'], '1428.00')
        self.assertIn('zahlung_id', lauf['positionen'][0])
        self.assertEqual(resp.data['ergebnis'], {
            'anzahl_positionen': 1, 'summe': '1428.00', 'ohne_mandat': [], 'ausgeschlossen': [],
        })
        self.assertEqual(MietZahlung.objects.filter(quelle='lastschrift').count(), 1)

    def test_zweiter_aufruf_400_mit_gruenden_kein_doppeleinzug(self):
        self.assertEqual(self.erstellen().status_code, 201)
        resp = self.erstellen()
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Keine einziehbaren Positionen', resp.data['error'])
        self.assertEqual(MietZahlung.objects.count(), 1)

    def test_400_ohne_mandat_enthaelt_gruende(self):
        self.mandat.aktiv = False
        self.mandat.save(update_fields=['aktiv'])
        resp = self.erstellen()
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(len(resp.data['ohne_mandat']), 1)
        self.assertEqual(resp.data['ausgeschlossen'], [])
        self.assertEqual(LastschriftLauf.objects.count(), 0)

    def test_validierungsfehler_400(self):
        self.assertEqual(self.client.post(LAEUFE + 'erstellen/', {'einzugsdatum': '2027-02-28'}, format='json').status_code, 400)
        self.assertEqual(self.client.post(LAEUFE + 'erstellen/', {'objekt': str(self.objekt.id)}, format='json').status_code, 400)
        self.assertEqual(self.erstellen(mietvertrag_ids='x').status_code, 400)
        self.assertEqual(self.erstellen(einzugsdatum='2029-01-05').status_code, 400)      # kein WJ 2029
        self.objekt.glaeubiger_id = ''
        self.objekt.save(update_fields=['glaeubiger_id'])
        r = self.erstellen()
        self.assertEqual(r.status_code, 400)
        self.assertIn('Gläubiger-ID', r.data['error'])
        self.assertEqual(LastschriftLauf.objects.count(), 0)

    def test_auswahl_mietvertrag_ids(self):
        mv2 = self.neuer_vertrag_mit_mandat()
        self.sollstellung(mv=mv2)
        resp = self.erstellen(mietvertrag_ids=[str(mv2.id)])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual([p['vertragsnummer'] for p in resp.data['lauf']['positionen']], [mv2.vertragsnummer])
        self.assertFalse(MietZahlung.objects.filter(mietvertrag=self.mv).exists())

    def test_authentifizierung_noetig(self):
        r = APIClient().post(LAEUFE + 'erstellen/', {'objekt': str(self.objekt.id), 'einzugsdatum': '2027-02-28'}, format='json')
        self.assertIn(r.status_code, (401, 403))
        self.assertEqual(LastschriftLauf.objects.count(), 0)


class ListeXmlApiTest(_Api, LsIstBasis):

    def setUp(self):
        super().setUp()
        self.lauf_obj = self.lauf_ueber_api()

    def test_liste_filter_und_detail(self):
        r = self.client.get(LAEUFE, {'objekt': str(self.objekt.id)})
        self.assertEqual(r.status_code, 200)
        rows = r.data['results'] if isinstance(r.data, dict) else r.data
        self.assertEqual([x['id'] for x in rows], [str(self.lauf_obj.id)])
        for params, erwartet in (
            ({'von': '2027-02-01', 'bis': '2027-02-28'}, 1), ({'von': '2027-03-01'}, 0), ({'bis': '2027-02-27'}, 0),
        ):
            rr = self.client.get(LAEUFE, params)
            rows = rr.data['results'] if isinstance(rr.data, dict) else rr.data
            self.assertEqual(len(rows), erwartet, params)
        d = self.client.get(f'{LAEUFE}{self.lauf_obj.id}/')
        self.assertEqual(d.status_code, 200)
        self.assertEqual(d.data['gesamt_summe'], '1428.00')
        self.assertEqual(self.client.get(LAEUFE, {'von': 'x'}).status_code, 400)

    def test_xml_download(self):
        r = self.client.get(f'{LAEUFE}{self.lauf_obj.id}/xml/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/xml')
        self.assertEqual(r['Content-Disposition'],
                         f'attachment; filename="lastschrift_20270228_{self.objekt.objektnummer}.xml"')
        wurzel = ET.fromstring(r.content)
        self.assertEqual(len(wurzel.findall('.//p:DrctDbtTxInf', NS)), 1)
        self.assertEqual(wurzel.find('.//p:GrpHdr/p:CtrlSum', NS).text, '1428.00')
        self.lauf_obj.refresh_from_db()
        self.assertEqual(self.lauf_obj.status, 'exportiert')
        # wiederholbar, keine zweite Verbuchung
        self.assertEqual(self.client.get(f'{LAEUFE}{self.lauf_obj.id}/xml/').status_code, 200)
        self.assertEqual(MietZahlung.objects.count(), 1)

    def test_weg_endpunkte_sehen_keine_mietlaeufe(self):
        r = self.client.get(WEG_LAEUFE)
        rows = r.data['results'] if isinstance(r.data, dict) else r.data
        self.assertEqual(rows, [])
        self.assertEqual(self.client.get(f'{WEG_LAEUFE}{self.lauf_obj.id}/').status_code, 404)
        self.assertEqual(self.client.get(f'{WEG_LAEUFE}{self.lauf_obj.id}/xml/').status_code, 404)
        self.assertEqual(self.client.patch(f'{WEG_LAEUFE}{self.lauf_obj.id}/', {'bezeichnung': 'x'}, format='json').status_code, 404)

    def test_mietendpunkt_kennt_keine_weg_laeufe(self):
        weg = LastschriftLauf.objects.create(
            objekt=self.objekt, faelligkeitsdatum=date(2027, 2, 28), erstellt_von=self.user,
        )
        self.assertEqual(self.client.get(f'{LAEUFE}{weg.id}/').status_code, 404)
        self.assertEqual(self.client.get(f'{LAEUFE}{weg.id}/xml/').status_code, 404)
        rows = self.client.get(LAEUFE).data
        rows = rows['results'] if isinstance(rows, dict) else rows
        self.assertEqual([x['id'] for x in rows], [str(self.lauf_obj.id)])
        # und der WEG-Endpunkt zeigt weiterhin nur den WEG-Lauf
        rows = self.client.get(WEG_LAEUFE).data
        rows = rows['results'] if isinstance(rows, dict) else rows
        self.assertEqual([x['id'] for x in rows], [str(weg.id)])


class RuecklastschriftApiTest(_Api, LsIstBasis):

    def setUp(self):
        super().setUp()
        self.lauf_obj = self.lauf_ueber_api()
        self.z = MietZahlung.objects.get(lastschrift_lauf=self.lauf_obj)

    def url(self, z=None):
        return f'{ZAHLUNGEN}{(z or self.z).id}/ruecklastschrift/'

    def body(self, **extra):
        return {'grund': 'AM04 Konto nicht gedeckt', 'datum': '2027-03-03', 'bank_sachkonto_id': str(self.bank_konto.id), **extra}

    def test_200_form(self):
        r = self.client.post(self.url(), self.body(), format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.data['status'], r.data['quelle'], r.data['guthaben'], r.data['betrag_zugeordnet']),
                         ('zurueckgegeben', 'lastschrift', '0.00', '0.00'))
        self.assertEqual((r.data['storniert_grund'], r.data['lastschrift_lauf_id']),
                         ('AM04 Konto nicht gedeckt', str(self.lauf_obj.id)))
        self.assertEqual(r.data['betrag'], '1428.00')
        self.ss.refresh_from_db()
        self.assertEqual(self.ss.ist_betrag, D('0.00'))
        # Kandidaten zeigen den Rueckstand wieder
        self.assertEqual(self.kandidaten(einzugsdatum='2027-03-04').data['summe'], '1428.00')

    def test_grund_pflicht_und_pflichtfelder_400(self):
        for body in (self.body(grund=''), {k: v for k, v in self.body().items() if k != 'grund'},
                     {k: v for k, v in self.body().items() if k != 'bank_sachkonto_id'},
                     self.body(datum='03.03.2027'), self.body(bank_sachkonto_id='x')):
            r = self.client.post(self.url(), body, format='json')
            self.assertEqual(r.status_code, 400, body)
            self.assertIn('error', r.data)
        self.z.refresh_from_db()
        self.assertEqual(self.z.status, 'aktiv')

    def test_nur_lastschrift_und_aktiv_sonst_400(self):
        manuell = self.zahle('100.00', Z1)
        r = self.client.post(self.url(manuell), self.body(), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.post(self.url(), self.body(), format='json').status_code, 200)
        self.assertEqual(self.client.post(self.url(), self.body(), format='json').status_code, 400)

    def test_mit_kontoumsatz(self):
        ku = self.neuer_kontoumsatz('-1428.00', date(2027, 3, 3))
        r = self.client.post(self.url(), self.body(kontoumsatz_id=str(ku.id)), format='json')
        self.assertEqual(r.status_code, 200, r.content)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')
        self.assertEqual(self.client.post(self.url(), self.body(kontoumsatz_id=str(ku.id)), format='json').status_code, 400)

    def test_bank_13650_400(self):
        r = self.client.post(self.url(), self.body(bank_sachkonto_id=str(self.konto_13650.id)), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('13650', r.data['error'])

    def test_stornieren_endpunkt_unveraendert_auch_fuer_lastschrift_zahlung(self):
        r = self.client.post(f'{ZAHLUNGEN}{self.z.id}/stornieren/', {'grund': 'Test'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['status'], 'storniert')
