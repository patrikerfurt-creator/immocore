"""Stufe 4f-4a: REST-Ressource ``miet-saldovortraege`` (Liste mit Abstimmung, Vorschau, Anlage) + Storno ueber
``miet-sollstellungen/<id>/stornieren/``. Der WEG-Endpunkt ``personenkonten/<id>/saldovortrag/`` bleibt fuer Mieter 400 (F8).
"""
from datetime import date

from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, MietSollstellung, OposSequenz
from apps.buchhaltung.tests.miet_saldovortrag_hilfen import D, SvIstBasis, SvSollBasis
from apps.konten.views import MIETERKONTO_NICHT_BEBUCHBAR

URL = '/api/v1/miet-saldovortraege/'
_ABST_4F4 = ('anzahl', 'summe_miete', 'summe_nk', 'summe_gesamt', 'summe_buchungen_90080', 'abweichung')
STORNO = '/api/v1/miet-sollstellungen/{}/stornieren/'


class ApiMixin:
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def body(self, mv=None, **extra):
        daten = {'mietvertrag': str((mv or self.fmv).pk), 'stichtag': '2027-02-01',
                 'betrag_miete': '300.00', 'betrag_nk': '100.00'}
        daten.update(extra)
        return daten

    def anlegen(self, **kw):
        return self.client.post(URL, self.body(**kw), format='json')


class SaldovortragApiIstTest(ApiMixin, SvIstBasis):

    def test_anlegen_201_antwort(self):
        resp = self.anlegen(referenz='ALT-77', text='ignoriert in Ist')
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['typ'], d['status'], d['vortrag_referenz']), ('saldovortrag', 'offen', 'ALT-77'))
        self.assertEqual((d['summe_brutto'], d['summe_ust'], d['umsatzsteuer_option'], d['buchungsmethode']),
                         ('400.00', '0.00', False, 'ist'))
        self.assertEqual((d['periode'], d['faellig_am'], d['lauf_id']), ('2027-02-01', '2027-02-01', None))
        self.assertEqual({p['ba_nr']: (p['brutto'], p['erloeskonto_nr']) for p in d['positionen']},
                         {'015': ('300.00', '41500'), '016': ('100.00', '41600')})
        self.assertEqual(d['vertragsnummer'], self.fmv.vertragsnummer)
        self.assertEqual(Buchung.objects.count(), 0)
        self.assertEqual(MietSollstellung.objects.get(pk=d['id']).erstellt_von, self.user)

    def test_vorschau_schreibt_nichts(self):
        resp = self.client.post(f'{URL}vorschau/', self.body(), format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['variante'], d['summe'], d['saldo_nach_vortrag'], d['buchungszeilen']),
                         ('ist', '400.00', '-400.00', []))
        self.assertEqual([(p['ba_nr'], p['betrag'], p['erloeskonto_nr']) for p in d['positionen']],
                         [('015', '300.00', '41500'), ('016', '100.00', '41600')])
        self.assertEqual(MietSollstellung.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), 0)
        self.assertFalse(OposSequenz.objects.exists())

    def test_vorschau_zeigt_fehler(self):
        resp = self.client.post(f'{URL}vorschau/', self.body(stichtag='2027-02-10'), format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Monatserster', resp.json()['error'])

    def test_zweiter_vortrag_400_mit_opos(self):
        erster = self.anlegen().json()
        resp = self.anlegen(betrag_miete='5.00')
        self.assertEqual(resp.status_code, 400)
        self.assertIn(erster['opos_nr'], resp.json()['error'])
        self.assertEqual(MietSollstellung.objects.filter(typ='saldovortrag').count(), 1)

    def test_eingabefehler_400(self):
        faelle = [
            ('negativ', {'betrag_miete': '-1.00'}),
            ('nachkommastellen', {'betrag_miete': '1.005'}),
            ('summe_null', {'betrag_miete': '0', 'betrag_nk': '0'}),
            ('stichtag_fehlt', {'stichtag': None}),
            ('mietvertrag_ungueltig', {'mietvertrag': 'xyz'}),
            ('referenz_zu_lang', {'referenz': 'x' * 61}),
        ]
        for name, extra in faelle:
            with self.subTest(name):
                daten = self.body(**extra)
                daten = {k: v for k, v in daten.items() if v is not None}
                resp = self.client.post(URL, daten, format='json')
                self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(MietSollstellung.objects.count(), 0)

    def test_unbekannter_vertrag_400(self):
        resp = self.anlegen(mietvertrag='00000000-0000-0000-0000-000000000000')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Mietvertrag nicht gefunden', resp.json()['error'])

    def test_nur_nk_ohne_miete(self):
        resp = self.client.post(URL, {'mietvertrag': str(self.fmv.pk), 'stichtag': '2027-02-01', 'betrag_nk': '80.00'}, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual([p['ba_nr'] for p in resp.json()['positionen']], ['016'])

    def test_nicht_angemeldet(self):
        self.client.force_authenticate(None)
        for methode, url in ((self.client.get, URL), (self.client.post, URL), (self.client.post, f'{URL}vorschau/')):
            self.assertIn(methode(url, {}, format='json').status_code, (401, 403))

    def test_liste_mit_abstimmung_ist(self):
        self.anlegen()
        resp = self.client.get(URL, {'objekt': str(self.objekt.pk)})
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        # 4f-5a erweitert die Abstimmung um USt-Felder; die 4f-4a-Felder bleiben unveraendert.
        self.assertEqual({k: v for k, v in d['abstimmung'].items() if k in _ABST_4F4}, {
            'anzahl': 1, 'summe_miete': '300.00', 'summe_nk': '100.00', 'summe_gesamt': '400.00',
            'summe_buchungen_90080': None, 'abweichung': None,
        })
        self.assertEqual({k: v for k, v in d['abstimmung'].items() if k not in _ABST_4F4}, {
            'summe_netto': '400.00', 'summe_ust': '0.00', 'ust_je_satz': [],
            'summe_ust_bereits_versteuert': '0.00', 'ust_offen_ist': '0.00',
        })
        self.assertIs(d['ust_vortrag_aktiv'], False)
        self.assertEqual([v['typ'] for v in d['saldovortraege']], ['saldovortrag'])

    def test_liste_filter_und_storno(self):
        angelegt = self.anlegen().json()
        andere = lege_anderes_objekt_ohne_vortrag(self)
        self.assertEqual(self.client.get(URL, {'objekt': str(andere.pk)}).json()['abstimmung']['anzahl'], 0)
        resp = self.client.post(STORNO.format(angelegt['id']), {'grund': 'falscher Stand'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual((resp.json()['status'], resp.json()['storniert_grund']), ('storniert', 'falscher Stand'))
        d = self.client.get(URL, {'objekt': str(self.objekt.pk)}).json()
        self.assertEqual(d['abstimmung']['anzahl'], 0)
        self.assertEqual(len(d['saldovortraege']), 1)                    # storniert bleibt sichtbar
        self.assertEqual(self.client.get(URL, {'objekt': str(self.objekt.pk), 'status': 'storniert'}).json()['saldovortraege'][0]['id'], angelegt['id'])
        self.assertEqual(self.anlegen(betrag_miete='10.00').status_code, 201)   # Neuanlage nach Storno

    def test_storno_ohne_grund_400(self):
        angelegt = self.anlegen().json()
        resp = self.client.post(STORNO.format(angelegt['id']), {}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIsNone(MietSollstellung.objects.get(pk=angelegt['id']).storniert_am)

    def test_storno_mit_zahlung_400(self):
        angelegt = self.anlegen().json()
        self.zahle('50.00', mv=self.fmv)
        resp = self.client.post(STORNO.format(angelegt['id']), {'grund': 'x'}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Zahlungen zugeordnet', resp.json()['error'])
        self.assertIsNone(MietSollstellung.objects.get(pk=angelegt['id']).storniert_am)

    def test_liste_objekt_unbekannt_400(self):
        resp = self.client.get(URL, {'objekt': '00000000-0000-0000-0000-000000000000'})
        self.assertEqual(resp.status_code, 400)

    def test_detail(self):
        angelegt = self.anlegen().json()
        resp = self.client.get(f'{URL}{angelegt["id"]}/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['opos_nr'], angelegt['opos_nr'])

    def test_op_export_csv_enthaelt_typ(self):
        self.anlegen()
        resp = self.client.get('/api/v1/miet-sollstellungen/offene-posten-export/',
                               {'objekt': str(self.objekt.pk), 'stichtag': '2027-02-15'})
        self.assertEqual(resp.status_code, 200)
        zeilen = resp.content.decode('utf-8-sig').strip().splitlines()
        self.assertTrue(zeilen[0].endswith(';Typ'))
        self.assertTrue(zeilen[1].endswith(';saldovortrag'))

    def test_op_liste_json_hat_typ(self):
        self.anlegen()
        resp = self.client.get('/api/v1/miet-sollstellungen/offene-posten/',
                               {'objekt': str(self.objekt.pk), 'stichtag': '2027-02-15'})
        self.assertEqual([p['typ'] for p in resp.json()['posten']], ['saldovortrag'])

    def test_weg_endpunkt_bleibt_fuer_mieter_gesperrt(self):
        vorher = Buchung.objects.count()
        resp = self.client.post(f'/api/v1/personenkonten/{self.fmv.personenkonto.id}/saldovortrag/', {
            'richtung': 'soll', 'buchungsdatum': '2027-02-01', 'zeilen': [{'ba_nr': '900', 'betrag': '10'}],
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['error'], MIETERKONTO_NICHT_BEBUCHBAR)
        self.assertIn('Saldovortrag für Mieter unter Mieterkonto → Saldovortrag', resp.json()['error'])
        self.assertEqual(Buchung.objects.count(), vorher)
        self.assertEqual(MietSollstellung.objects.count(), 0)


class SaldovortragApiSollTest(ApiMixin, SvSollBasis):

    def test_anlegen_und_liste_mit_abstimmung_soll(self):
        resp = self.anlegen(text='Altbestand')
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['buchungsmethode'], d['objekt_ust_pflichtig']), ('soll', True))
        self.assertEqual({p['erloeskonto_nr'] for p in d['positionen']}, {'90080'})
        buchungen = Buchung.objects.filter(miet_sollstellung_id=d['id'])
        self.assertEqual((buchungen.count(), {b.buchungsart.nr for b in buchungen}, {b.steuer_kz for b in buchungen}),
                         (2, {'99'}, {''}))
        liste = self.client.get(URL, {'objekt': str(self.objekt.pk)}).json()
        self.assertEqual({k: v for k, v in liste['abstimmung'].items() if k in _ABST_4F4}, {
            'anzahl': 1, 'summe_miete': '300.00', 'summe_nk': '100.00', 'summe_gesamt': '400.00',
            'summe_buchungen_90080': '400.00', 'abweichung': '0.00',
        })

    def test_vorschau_zeigt_buchungszeilen(self):
        resp = self.client.post(f'{URL}vorschau/', self.body(text='Alt'), format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual(d['variante'], 'soll')
        self.assertEqual([(z['soll'], z['haben'], z['betrag'], z['buchungsart'], z['steuer_kz'], z['text']) for z in d['buchungszeilen']],
                         [('Personenkonto', '90080', '300.00', '99', '', 'Alt — Miete'),
                          ('Personenkonto', '90080', '100.00', '99', '', 'Alt — Nebenkostenvorauszahlung')])
        self.assertEqual(Buchung.objects.count(), 0)

    def test_steuerpflichtiger_vertrag_400(self):
        resp = self.anlegen(mv=self.mv)       # self.mv: Vertrag mit USt-Option
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Saldovortrag für steuerpflichtige Verträge ist noch nicht freigegeben', resp.json()['error'])
        self.assertEqual(MietSollstellung.objects.count(), 0)
        resp = self.client.post(f'{URL}vorschau/', self.body(mv=self.mv), format='json')
        self.assertEqual(resp.status_code, 400)

    def test_sperren_ueber_rest_mietvertrag_und_objekt(self):
        """T3: USt-Option des Vertrags bzw. Versteuerung des Objekts sind bei aktivem Vortrag per REST gesperrt."""
        angelegt = self.anlegen().json()
        resp = self.client.patch(f'/api/v1/mietvertraege/{self.fmv.pk}/', {'umsatzsteuer_option': True}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Saldovortrag', str(resp.json()))
        self.fmv.refresh_from_db()
        self.assertFalse(self.fmv.umsatzsteuer_option)
        resp = self.client.patch(f'/api/v1/objekte/{self.objekt.pk}/', {'versteuerung': 'ist'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Saldovortrag', str(resp.json()))
        # nach dem Storno wieder aenderbar
        self.client.post(STORNO.format(angelegt['id']), {'grund': 'x'}, format='json')
        resp = self.client.patch(f'/api/v1/mietvertraege/{self.fmv.pk}/', {'umsatzsteuer_option': True}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_storno_ueber_miet_sollstellungen_mit_gegenbuchung(self):
        angelegt = self.anlegen().json()
        resp = self.client.post(STORNO.format(angelegt['id']), {'grund': 'Irrtum'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        gegen = Buchung.objects.filter(miet_sollstellung_id=angelegt['id'], storno_von__isnull=False)
        self.assertEqual((gegen.count(), {b.buchungsart.nr for b in gegen}), (2, {'098'}))
        self.assertEqual(self.pk_saldo(self.fmv), D('0'))
        liste = self.client.get(URL, {'objekt': str(self.objekt.pk)}).json()
        self.assertEqual((liste['abstimmung']['anzahl'], liste['abstimmung']['summe_buchungen_90080']), (0, '0.00'))


def lege_anderes_objekt_ohne_vortrag(testfall):
    from apps.buchhaltung.tests.miet_basis import lege_objekt
    return lege_objekt('990499')
