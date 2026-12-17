"""Stufe 4f-5a: REST ``miet-saldovortraege`` fuer steuerpflichtige Vertraege (neue Eingabefelder, erweiterte Ausgabe)."""
from django.test import override_settings
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, MietSollstellung
from apps.buchhaltung.tests.miet_saldovortrag_hilfen import SvUstIstBasis, SvUstSollBasis
from apps.buchhaltung.tests.test_miet_saldovortrag_ust_service import BESTAETIGUNG_IST, BESTAETIGUNG_SOLL

URL = '/api/v1/miet-saldovortraege/'
STORNO = '/api/v1/miet-sollstellungen/{}/stornieren/'
MELDUNG_AUS = 'Saldovortrag für steuerpflichtige Verträge ist noch nicht freigegeben'


class _Api:
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def body(self, mv=None, **extra):
        daten = {'mietvertrag': str((mv or self.fmv).pk), 'stichtag': '2027-02-01',
                 'betrag_miete': '2380.00', 'betrag_nk': '476.00'}
        daten.update(extra)
        return daten

    def vorschau(self, **kw):
        return self.client.post(f'{URL}vorschau/', self.body(**kw), format='json')

    def anlegen(self, **kw):
        kw.setdefault('bestaetigung_ust', True)
        kw.setdefault('bestaetigung_behandlung', self.BEHANDLUNG)
        return self.client.post(URL, self.body(**kw), format='json')


class UstApiIstTest(_Api, SvUstIstBasis):

    def test_vorschau_aufteilung_warnungen_bestaetigungstext(self):
        resp = self.vorschau(ust_nk='76.10')
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['variante'], d['summe'], d['ust_satz'], d['vortrag_ust_behandlung']), ('ist', '2856.00', '19.00', 'bei_zahlung'))
        self.assertEqual((d['summe_netto'], d['summe_ust']), ('2399.90', '456.10'))
        self.assertEqual(d['bestaetigung_text'], BESTAETIGUNG_IST)
        pos = {p['ba_nr']: p for p in d['positionen']}
        self.assertEqual((pos['015']['brutto'], pos['015']['netto'], pos['015']['ust'], pos['015']['ust_rechnerisch']),
                         ('2380.00', '2000.00', '380.00', '380.00'))
        self.assertEqual((pos['016']['ust'], pos['016']['ust_rechnerisch']), ('76.10', '76.00'))
        self.assertEqual(len(d['warnungen']), 1)
        self.assertEqual((MietSollstellung.objects.count(), Buchung.objects.count()), (0, 0))

    def test_vorschau_satz_abweichend(self):
        resp = self.vorschau(ust_satz='7', betrag_miete='107.00', betrag_nk='0')
        d = resp.json()
        self.assertEqual((d['ust_satz'], d['summe_ust']), ('7.00', '7.00'))
        self.assertEqual(len(d['warnungen']), 1)

    def test_anlegen_201_antwort(self):
        resp = self.anlegen(referenz='ALT-5')
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['typ'], d['vortrag_ust_behandlung'], d['umsatzsteuer_option'], d['ust_satz'], d['buchungsmethode']),
                         ('saldovortrag', 'bei_zahlung', True, '19.00', 'ist'))
        self.assertEqual((d['summe_netto'], d['summe_ust'], d['summe_brutto']), ('2400.00', '456.00', '2856.00'))
        self.assertEqual({p['ba_nr']: (p['brutto'], p['netto'], p['ust_betrag'], p['ust_satz'], p['erloeskonto_nr'])
                          for p in d['positionen']},
                         {'015': ('2380.00', '2000.00', '380.00', '19.00', '41500'),
                          '016': ('476.00', '400.00', '76.00', '19.00', '41600')})
        self.assertEqual(Buchung.objects.count(), 0)

    def test_anlegen_ohne_bestaetigung_400(self):
        resp = self.client.post(URL, self.body(), format='json')                       # Feld fehlt
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Bestätigung zur Umsatzsteuer', resp.json()['error'])
        self.assertIn(BESTAETIGUNG_IST, resp.json()['error'])
        self.assertEqual(self.anlegen(bestaetigung_ust=False).status_code, 400)
        self.assertEqual(MietSollstellung.objects.count(), 0)

    def test_eingabefehler_400(self):
        faelle = [
            ('satz_null', {'ust_satz': '0'}),
            ('satz_zu_gross', {'ust_satz': '100.01'}),
            ('satz_text', {'ust_satz': 'abc'}),
            ('override_ausserhalb', {'ust_miete': '382.00'}),
            ('override_negativ', {'ust_miete': '-1.00'}),
            ('override_nachkommastellen', {'ust_nk': '76.005'}),
            ('guthaben', {'betrag_miete': '-10.00'}),
        ]
        for name, extra in faelle:
            with self.subTest(name):
                resp = self.anlegen(**extra)
                self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(MietSollstellung.objects.count(), 0)

    def test_steuerfreier_vertrag_mit_ust_angabe_400(self):
        resp = self.anlegen(mv=self.frei, ust_satz='19')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Steuerfreier Vertrag', resp.json()['error'])
        resp = self.vorschau(mv=self.frei, ust_miete='1.00')
        self.assertEqual(resp.status_code, 400)

    def test_steuerfreier_vertrag_antwort_unveraendert_plus_neue_felder(self):
        resp = self.anlegen(mv=self.frei, betrag_miete='300.00', betrag_nk='100.00', bestaetigung_ust=False)
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['summe_ust'], d['umsatzsteuer_option'], d['vortrag_ust_behandlung'], d['ust_satz']), ('0.00', False, '', '0.00'))
        v = self.vorschau(mv=self.neuer_vertrag(option=False), betrag_miete='5.00', betrag_nk='0').json()
        self.assertEqual((v['ust_satz'], v['vortrag_ust_behandlung'], v['bestaetigung_text'], v['warnungen']), (None, '', '', []))

    def test_liste_schalter_und_abstimmung(self):
        self.anlegen()
        d = self.client.get(URL, {'objekt': str(self.objekt.pk)}).json()
        self.assertIs(d['ust_vortrag_aktiv'], True)
        a = d['abstimmung']
        self.assertEqual((a['summe_gesamt'], a['summe_netto'], a['summe_ust'], a['ust_offen_ist'], a['summe_ust_bereits_versteuert']),
                         ('2856.00', '2400.00', '456.00', '456.00', '0.00'))
        self.assertEqual(a['ust_je_satz'], [{'ust_satz': '19.00', 'netto': '2400.00', 'ust': '456.00', 'brutto': '2856.00'}])
        v = d['saldovortraege'][0]
        self.assertEqual((v['ust_satz'], v['summe_ust'], v['vortrag_ust_behandlung']), ('19.00', '456.00', 'bei_zahlung'))
        with override_settings(MIET_SALDOVORTRAG_UST_AKTIV=False):
            self.assertIs(self.client.get(URL).json()['ust_vortrag_aktiv'], False)

    def test_schalter_aus_400_vorschau_und_anlage(self):
        with override_settings(MIET_SALDOVORTRAG_UST_AKTIV=False):
            for resp in (self.vorschau(), self.anlegen()):
                self.assertEqual(resp.status_code, 400)
                self.assertIn(MELDUNG_AUS, resp.json()['error'])
        self.assertEqual(MietSollstellung.objects.count(), 0)

    def test_storno_ueber_sollstellung_endpunkt(self):
        angelegt = self.anlegen().json()
        resp = self.client.post(STORNO.format(angelegt['id']), {'grund': 'falscher Stand'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['status'], 'storniert')
        self.assertEqual(self.client.get(URL, {'objekt': str(self.objekt.pk)}).json()['abstimmung']['ust_offen_ist'], '0.00')

    def test_zahlung_danach_in_der_liste_ust_offen(self):
        self.anlegen()
        self.zahle('1000.00', mv=self.fmv)
        a = self.client.get(URL, {'objekt': str(self.objekt.pk)}).json()['abstimmung']
        self.assertEqual(a['ust_offen_ist'], '296.34')


class UstApiSollTest(_Api, SvUstSollBasis):

    def test_vorschau_soll_buchungszeilen_mit_ust_hinweis(self):
        d = self.vorschau(text='Alt').json()
        self.assertEqual((d['variante'], d['vortrag_ust_behandlung'], d['bestaetigung_text']), ('soll', 'bereits_versteuert', BESTAETIGUNG_SOLL))
        self.assertEqual([(z['betrag'], z['steuer_kz'], z['buchungsart'], z['text']) for z in d['buchungszeilen']],
                         [('2380.00', '', '99', 'Alt — Miete (inkl. 19 % USt 380,00)'),
                          ('476.00', '', '99', 'Alt — Nebenkostenvorauszahlung (inkl. 19 % USt 76,00)')])

    def test_anlegen_und_abstimmung(self):
        resp = self.anlegen()
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['vortrag_ust_behandlung'], d['buchungsmethode'], d['summe_ust']), ('bereits_versteuert', 'soll', '456.00'))
        self.assertFalse(Buchung.objects.filter(haben_konto__kontonummer='1776').exists())
        a = self.client.get(URL, {'objekt': str(self.objekt.pk)}).json()['abstimmung']
        self.assertEqual((a['summe_buchungen_90080'], a['abweichung'], a['summe_ust_bereits_versteuert'], a['ust_offen_ist'], a['ust_je_satz']),
                         ('2856.00', '0.00', '456.00', '0.00', []))

    def test_anlegen_ohne_bestaetigung_400(self):
        resp = self.client.post(URL, self.body(), format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn(BESTAETIGUNG_SOLL, resp.json()['error'])
        self.assertEqual((MietSollstellung.objects.count(), Buchung.objects.count()), (0, 0))
