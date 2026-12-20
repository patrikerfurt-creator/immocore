"""
Stufe 4a-3: REST-API der Miet-Zahlung (ZH/SEV) — DRF APIClient.

Routen (Praefix /api/v1/):
  POST personenkonten/<id>/zahlungseingang/                      (Mieterkonto -> MietZahlung, 201)
  GET  miet-zahlungen/ , miet-zahlungen/<id>/
  POST miet-zahlungen/<id>/stornieren/ | zuordnung-aufheben/ | verrechnen/
  GET  miet-zahlungen/guthaben-uebersicht/
  GET  miet-sollstellungen/offene-posten/ | offene-posten-export/
  POST e-banking/bank-buchungen/<id>/verbuchen/ (buchungs_typ=debitor, Mieterkonto) und .../storno/
"""
import csv
import io
from datetime import date
from uuid import uuid4

from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, Kontoumsatz, MietZahlung
from apps.buchhaltung.tests.miet_basis import D, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import (
    FEB, MAERZ, Z1, Z2, IstBasis, ZahlungsBasis,
)
from apps.konten.models import Konto
from apps.konten.services.personenkonto_service import saldi_je_personenkonto

ZAHLUNGEN = '/api/v1/miet-zahlungen/'
SOLLSTELLUNGEN = '/api/v1/miet-sollstellungen/'
EBANKING = '/api/v1/e-banking/bank-buchungen/'
BUCHUNGEN = '/api/v1/buchungen/'


class _Api:
    """Mixin: eingeloggter Client und kleine Helfer fuer die HTTP-Aufrufe."""

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def eingang_url(self, mv=None):
        return f'/api/v1/personenkonten/{(mv or self.mv).personenkonto.id}/zahlungseingang/'

    def body(self, betrag='1428.00', datum='2027-02-10', **extra):
        return {'bank_sachkonto_id': str(self.bank_konto.id), 'betrag': betrag, 'buchungsdatum': datum, **extra}

    def post_eingang(self, betrag='1428.00', datum='2027-02-10', mv=None, **extra):
        return self.client.post(self.eingang_url(mv), self.body(betrag, datum, **extra), format='json')

    def zahlung_ueber_api(self, betrag='1428.00', datum='2027-02-10', mv=None, **extra):
        resp = self.post_eingang(betrag, datum, mv, **extra)
        self.assertEqual(resp.status_code, 201, resp.content)
        return MietZahlung.objects.get(pk=resp.data['id'])

    def saldo(self, mv=None):
        pk = (mv or self.mv).personenkonto
        return saldi_je_personenkonto([pk])[pk.id]['saldo']


# ---------------------------------------------------------------------------
# Zahlungseingang (konten/views.py) fuer Mieterkonten
# ---------------------------------------------------------------------------

class ZahlungseingangSollApiTest(_Api, ZahlungsBasis):

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()

    def test_voll_zahlung_soll_eine_buchung_und_response_form(self):
        vorher = Buchung.objects.count()
        resp = self.post_eingang(buchungstext='Miete Feb')
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual(Buchung.objects.count(), vorher + 1)      # T3: genau 1 Buchung Bank an PK
        self.assertEqual(
            sorted(d),
            sorted([
                'id', 'objekt_id', 'personenkonto_id', 'mietvertrag_id', 'vertragsnummer', 'mieter_name',
                'belegnr', 'zahlungsdatum', 'betrag', 'betrag_zugeordnet', 'betrag_ausgezahlt', 'guthaben', 'quelle', 'status',
                'kontoumsatz_id', 'idempotenz_schluessel', 'lastschrift_lauf_id', 'storniert_am', 'storniert_grund',
                'storniert_von_name', 'erstellt_am', 'zuordnungen',
            ]),
        )
        self.assertEqual((d['betrag'], d['betrag_zugeordnet'], d['guthaben']), ('1428.00', '1428.00', '0.00'))
        self.assertEqual((d['quelle'], d['status'], d['zahlungsdatum']), ('manuell', 'aktiv', '2027-02-10'))
        self.assertEqual(d['personenkonto_id'], str(self.mv.personenkonto.id))
        self.assertEqual(d['mietvertrag_id'], str(self.mv.id))
        self.assertTrue(d['belegnr'].startswith('MZ-2027-'))
        self.assertEqual(d['mieter_name'], self.mv.mieter.name)
        zu = {z['ba_nr']: z for z in d['zuordnungen']}
        self.assertEqual(sorted(zu), ['015', '016'])
        self.assertEqual((zu['015']['betrag'], zu['015']['netto_teil'], zu['015']['ust_teil']),
                         ('1190.00', '1000.00', '190.00'))
        self.assertEqual((zu['016']['betrag'], zu['016']['netto_teil'], zu['016']['ust_teil']),
                         ('238.00', '200.00', '38.00'))
        self.assertEqual(zu['015']['opos_nr'], self.ss.opos_nr)
        self.assertEqual(zu['015']['periode'], '2027-02-01')
        self.assertEqual(zu['015']['tilgungsstufe'], 'hauptforderung')
        self.assertIsNone(zu['015']['verrechnet_am'])
        self.assertIsNone(zu['015']['storniert_am'])
        # keine Erloesbuchung bei Soll, Nebenbuch ausgeglichen
        self.assertFalse(Buchung.objects.filter(miet_zahlung_id=d['id'], parent_buchung__isnull=False).exists())
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('1428.00'))
        self.assertEqual(self.pk_saldo(), D('0.00'))
        self.assertEqual(self.saldo(), D('0.00'))

    def test_ohne_offene_sollstellung_ist_alles_guthaben(self):
        zweiter = self.neuer_vertrag()
        resp = self.post_eingang('300.00', mv=zweiter)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual((resp.json()['betrag_zugeordnet'], resp.json()['guthaben']), ('0.00', '300.00'))
        self.assertEqual(resp.json()['zuordnungen'], [])
        self.assertEqual(self.saldo(zweiter), D('300.00'))

    def test_ueberzahlung_rest_wird_guthaben(self):
        resp = self.post_eingang('1500.00')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual((resp.json()['betrag_zugeordnet'], resp.json()['guthaben']), ('1428.00', '72.00'))
        self.assertEqual(self.saldo(), D('72.00'))

    def test_explizite_sollstellung_bestimmung_des_mieters(self):
        maerz = self.sollstellung(MAERZ)
        resp = self.post_eingang('1428.00', sollstellungs_ids=[str(maerz.id)])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.ss_neu(maerz).ist_betrag, D('1428.00'))
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('0.00'))

    def test_sollstellungs_ids_fehler_400(self):
        for ids in ('keine-liste', [str(uuid4())], ['kaputt']):
            resp = self.post_eingang('10.00', sollstellungs_ids=ids)
            self.assertEqual(resp.status_code, 400, (ids, resp.content))
            self.assertIn('error', resp.json())
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_idempotenz_schluessel_keine_dublette(self):
        schluessel = str(uuid4())
        erste = self.post_eingang('500.00', idempotenz_schluessel=schluessel)
        zweite = self.post_eingang('500.00', idempotenz_schluessel=schluessel)
        self.assertEqual((erste.status_code, zweite.status_code), (201, 201))
        self.assertEqual(erste.json()['id'], zweite.json()['id'])
        self.assertEqual(erste.json()['idempotenz_schluessel'], schluessel)
        self.assertEqual(MietZahlung.objects.count(), 1)
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('500.00'))

    def test_idempotenz_schluessel_ungueltig_400(self):
        resp = self.post_eingang('500.00', idempotenz_schluessel='kein-uuid')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_ungueltige_betraege_400(self):
        vorher = Buchung.objects.count()
        for betrag in ('abc', '0', '-5.00', '10.005', '1e400', 'NaN', 'Infinity', '1428.0000001'):
            resp = self.post_eingang(betrag)
            self.assertEqual(resp.status_code, 400, (betrag, resp.content))
            self.assertIn('error', resp.json())
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_betrag_als_json_zahl_wird_exakt_gelesen(self):
        resp = self.client.post(
            self.eingang_url(), {**self.body(), 'betrag': 100.5}, format='json',
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()['betrag'], '100.50')

    def test_pflichtfelder_und_datum_400(self):
        for fehlt in ('bank_sachkonto_id', 'betrag', 'buchungsdatum'):
            daten = self.body()
            daten.pop(fehlt)
            self.assertEqual(self.client.post(self.eingang_url(), daten, format='json').status_code, 400, fehlt)
        self.assertEqual(self.post_eingang(datum='10.02.2027').status_code, 400)
        self.assertEqual(self.post_eingang(datum='2027-13-40').status_code, 400)

    def test_unbekanntes_sachkonto_404(self):
        daten = self.body()
        daten['bank_sachkonto_id'] = str(uuid4())
        self.assertEqual(self.client.post(self.eingang_url(), daten, format='json').status_code, 404)

    def test_datum_in_abgeschlossenem_wj_400(self):
        self.wj.status = 'abgeschlossen'
        self.wj.save()
        vorher = Buchung.objects.count()
        resp = self.post_eingang(datum='2027-02-10')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('abgeschlossen', resp.json()['error'])
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_datum_ohne_wirtschaftsjahr_400(self):
        resp = self.post_eingang(datum='2031-02-10')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Wirtschaftsjahr 2031', resp.json()['error'])

    def test_bank_konto_fremdes_objekt_400(self):
        anderes = Konto.objects.create(
            wirtschaftsjahr=lege_wj(self._fremdes_objekt()), kontonummer='18000', kontoname='Fremdbank',
        )
        daten = self.body()
        daten['bank_sachkonto_id'] = str(anderes.id)
        resp = self.client.post(self.eingang_url(), daten, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)

    def _fremdes_objekt(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        return lege_objekt('990498')

    def test_ohne_login_abgewiesen(self):
        anonym = APIClient()
        resp = anonym.post(self.eingang_url(), self.body(), format='json')
        self.assertIn(resp.status_code, (401, 403))
        self.assertEqual(MietZahlung.objects.count(), 0)


class ZahlungseingangIstApiTest(_Api, IstBasis):

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()

    def test_voll_zahlung_ist_vier_teilbuchungen(self):
        resp = self.post_eingang('1428.00')
        self.assertEqual(resp.status_code, 201, resp.content)
        zid = resp.json()['id']
        kopf = Buchung.objects.get(miet_zahlung_id=zid, parent_buchung__isnull=True)
        teile = Buchung.objects.filter(miet_zahlung_id=zid, parent_buchung=kopf)
        self.assertEqual(teile.count(), 4)                           # T2
        self.assertEqual(
            sorted((b.haben_konto.kontonummer, b.betrag) for b in teile),
            [('1776', D('38.00')), ('1776', D('190.00')), ('41500', D('1000.00')), ('41600', D('200.00'))],
        )
        for b in teile:
            self.assertEqual((b.steuer_kz, b.ust_satz), ('ust_pflichtig', D('19.00')))
        self.assertEqual(self.pk_saldo(), D('0.00'))
        self.assertEqual(self.konto_saldo('41500'), D('1000.00'))
        self.assertEqual(self.konto_saldo('1776'), D('228.00'))
        self.assertEqual(-self.konto_saldo('18000'), D('1428.00'))

    def test_teilzahlung_ist_summen(self):
        resp = self.post_eingang('500.00')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.konto_saldo('41600'), D('200.00'))     # 016 zuerst (Default-Prioritaet)
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('500.00'))


# ---------------------------------------------------------------------------
# miet-zahlungen: Liste, Detail, Filter, Aktionen
# ---------------------------------------------------------------------------

class MietZahlungViewSetTest(_Api, ZahlungsBasis):

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()
        self.zahlung = self.zahlung_ueber_api('1428.00', '2027-02-10')

    def test_liste_und_detail(self):
        resp = self.client.get(ZAHLUNGEN, {'objekt': str(self.objekt.id)})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([z['id'] for z in resp.json()], [str(self.zahlung.id)])
        detail = self.client.get(f'{ZAHLUNGEN}{self.zahlung.id}/')
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()['id'], str(self.zahlung.id))
        self.assertEqual(len(detail.json()['zuordnungen']), 2)

    def test_kein_schreibzugriff_ueber_rest(self):
        self.assertEqual(self.client.post(ZAHLUNGEN, {}, format='json').status_code, 405)
        self.assertEqual(self.client.delete(f'{ZAHLUNGEN}{self.zahlung.id}/').status_code, 405)
        self.assertEqual(self.client.patch(f'{ZAHLUNGEN}{self.zahlung.id}/', {'betrag': '1'}, format='json')
                         .status_code, 405)

    def test_filter(self):
        anderer = self.neuer_vertrag()
        z2 = self.zahlung_ueber_api('50.00', '2027-03-05', mv=anderer)
        def ids(**params):
            resp = self.client.get(ZAHLUNGEN, params)
            self.assertEqual(resp.status_code, 200, resp.content)
            return {z['id'] for z in resp.json()}
        a, b = str(self.zahlung.id), str(z2.id)
        self.assertEqual(ids(objekt=str(self.objekt.id)), {a, b})
        self.assertEqual(ids(personenkonto=str(self.mv.personenkonto.id)), {a})
        self.assertEqual(ids(mietvertrag=str(anderer.id)), {b})
        self.assertEqual(ids(von='2027-03-01'), {b})
        self.assertEqual(ids(bis='2027-02-28'), {a})
        self.assertEqual(ids(von='2027-02-10', bis='2027-02-10'), {a})
        self.assertEqual(ids(status='aktiv'), {a, b})
        self.assertEqual(ids(status='storniert'), set())
        self.client.post(f'{ZAHLUNGEN}{b}/stornieren/', {'grund': 'Test'}, format='json')
        self.assertEqual(ids(status='storniert'), {b})
        self.assertEqual(ids(status='aktiv'), {a})

    def test_filter_ungueltig_400(self):
        for params in ({'objekt': 'x'}, {'personenkonto': '123'}, {'mietvertrag': 'zz'},
                       {'status': 'bezahlt'}, {'von': '01.02.2027'}, {'bis': 'morgen'}):
            resp = self.client.get(ZAHLUNGEN, params)
            self.assertEqual(resp.status_code, 400, (params, resp.content))
            self.assertIn('error', resp.json())

    def test_ohne_login_abgewiesen(self):
        anonym = APIClient()
        self.assertIn(anonym.get(ZAHLUNGEN).status_code, (401, 403))
        self.assertIn(anonym.post(f'{ZAHLUNGEN}{self.zahlung.id}/stornieren/', {'grund': 'x'}, format='json')
                      .status_code, (401, 403))
        self.assertIn(anonym.get(f'{SOLLSTELLUNGEN}offene-posten/').status_code, (401, 403))

    # --- stornieren -------------------------------------------------------------------------

    def test_storno_ohne_grund_400(self):
        vorher = Buchung.objects.count()
        for daten in ({}, {'grund': ''}, {'grund': '   '}):
            resp = self.client.post(f'{ZAHLUNGEN}{self.zahlung.id}/stornieren/', daten, format='json')
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn('error', resp.json())
        self.assertEqual(Buchung.objects.count(), vorher)
        self.zahlung.refresh_from_db()
        self.assertEqual(self.zahlung.status, 'aktiv')

    def test_storno_ok_saldo_wieder_rueckstand(self):
        self.assertEqual(self.saldo(), D('0.00'))
        resp = self.client.post(f'{ZAHLUNGEN}{self.zahlung.id}/stornieren/', {'grund': 'Fehlbuchung'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['status'], d['storniert_grund'], d['guthaben'], d['betrag_zugeordnet']),
                         ('storniert', 'Fehlbuchung', '0.00', '0.00'))
        self.assertIsNotNone(d['storniert_am'])
        self.assertTrue(d['storniert_von_name'])
        self.assertTrue(all(z['storniert_am'] for z in d['zuordnungen']))
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('0.00'))
        self.assertEqual(self.saldo(), D('-1428.00'))                # Rueckstand wie vor der Zahlung
        # zweites Storno: 400
        nochmal = self.client.post(f'{ZAHLUNGEN}{self.zahlung.id}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(nochmal.status_code, 400)

    def test_storno_unbekannte_zahlung_404(self):
        resp = self.client.post(f'{ZAHLUNGEN}{uuid4()}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(resp.status_code, 404)

    # --- zuordnung-aufheben / verrechnen ---------------------------------------------------

    def test_zuordnung_aufheben_grund_pflicht(self):
        resp = self.client.post(f'{ZAHLUNGEN}{self.zahlung.id}/zuordnung-aufheben/', {}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('1428.00'))

    def test_zuordnung_aufheben_ok_betrag_wird_guthaben(self):
        resp = self.client.post(
            f'{ZAHLUNGEN}{self.zahlung.id}/zuordnung-aufheben/', {'grund': 'falsche Periode'}, format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['status'], d['betrag_zugeordnet'], d['guthaben']), ('aktiv', '0.00', '1428.00'))
        self.assertTrue(all(z['storniert_am'] for z in d['zuordnungen']))
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('0.00'))
        # Kopfbuchung bleibt: Mieter-Saldo = Guthaben abzgl. Soll
        self.assertEqual(self.saldo(), D('0.00'))
        # nochmal ohne aktive Zuordnung: 400
        self.assertEqual(
            self.client.post(f'{ZAHLUNGEN}{self.zahlung.id}/zuordnung-aufheben/', {'grund': 'x'}, format='json')
            .status_code, 400)

    def test_verrechnen_nach_aufheben(self):
        self.client.post(f'{ZAHLUNGEN}{self.zahlung.id}/zuordnung-aufheben/', {'grund': 'neu'}, format='json')
        resp = self.client.post(
            f'{ZAHLUNGEN}{self.zahlung.id}/verrechnen/', {'verrechnungsdatum': '2027-02-20'}, format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['betrag_zugeordnet'], d['guthaben']), ('1428.00', '0.00'))
        aktiv = [z for z in d['zuordnungen'] if z['storniert_am'] is None]
        self.assertEqual(len(aktiv), 2)
        self.assertTrue(all(z['verrechnet_am'] == '2027-02-20' for z in aktiv))
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('1428.00'))

    def test_verrechnen_explizite_sollstellung(self):
        maerz = self.sollstellung(MAERZ)
        self.client.post(f'{ZAHLUNGEN}{self.zahlung.id}/zuordnung-aufheben/', {'grund': 'neu'}, format='json')
        resp = self.client.post(
            f'{ZAHLUNGEN}{self.zahlung.id}/verrechnen/',
            {'sollstellungs_ids': [str(maerz.id)]}, format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.ss_neu(maerz).ist_betrag, D('1428.00'))
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('0.00'))
        self.assertEqual(resp.json()['zuordnungen'][-1]['verrechnet_am'], '2027-12-15')   # Default = heute

    def test_verrechnen_fehler_400(self):
        # ohne Guthaben
        resp = self.client.post(f'{ZAHLUNGEN}{self.zahlung.id}/verrechnen/', {}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.client.post(f'{ZAHLUNGEN}{self.zahlung.id}/zuordnung-aufheben/', {'grund': 'neu'}, format='json')
        for daten in ({'verrechnungsdatum': 'gestern'}, {'sollstellungs_ids': 'x'},
                      {'verrechnungsdatum': '2027-01-01'}):     # vor Zahlungsdatum
            resp = self.client.post(f'{ZAHLUNGEN}{self.zahlung.id}/verrechnen/', daten, format='json')
            self.assertEqual(resp.status_code, 400, (daten, resp.content))
            self.assertIn('error', resp.json())

    def test_verrechnen_storniert_zahlung_400(self):
        self.client.post(f'{ZAHLUNGEN}{self.zahlung.id}/stornieren/', {'grund': 'x'}, format='json')
        resp = self.client.post(f'{ZAHLUNGEN}{self.zahlung.id}/verrechnen/', {}, format='json')
        self.assertEqual(resp.status_code, 400)


class GuthabenUebersichtApiTest(_Api, ZahlungsBasis):

    def test_nur_vertraege_mit_ust_option(self):
        ohne_option = self.neuer_vertrag(option=False)
        z_mit = self.zahlung_ueber_api('100.00', '2027-02-10')                      # self.mv: Option, ohne Soll
        self.zahlung_ueber_api('200.00', '2027-02-11', mv=ohne_option)
        resp = self.client.get(f'{ZAHLUNGEN}guthaben-uebersicht/', {'objekt': str(self.objekt.id),
                                                                    'stichtag': '2027-02-28'})
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['objekt_id'], d['stichtag']), (str(self.objekt.id), '2027-02-28'))
        self.assertEqual(len(d['guthaben']), 1)
        g = d['guthaben'][0]
        self.assertEqual(g['zahlung_id'], str(z_mit.id))
        self.assertEqual((g['betrag'], g['guthaben'], g['ust_satz'], g['buchungsmethode']),
                         ('100.00', '100.00', '19.00', 'soll'))
        self.assertEqual(g['mieter_name'], self.mv.mieter.name)
        self.assertEqual(d['summe_guthaben'], '100.00')

    def test_stichtag_vor_zahlung_leer_und_default_heute(self):
        self.zahlung_ueber_api('100.00', '2027-02-10')
        leer = self.client.get(f'{ZAHLUNGEN}guthaben-uebersicht/',
                               {'objekt': str(self.objekt.id), 'stichtag': '2027-02-01'}).json()
        self.assertEqual((leer['guthaben'], leer['summe_guthaben']), ([], '0.00'))
        heute = self.client.get(f'{ZAHLUNGEN}guthaben-uebersicht/', {'objekt': str(self.objekt.id)}).json()
        self.assertEqual(heute['stichtag'], '2027-12-15')
        self.assertEqual(len(heute['guthaben']), 1)

    def test_parameterfehler_400(self):
        url = f'{ZAHLUNGEN}guthaben-uebersicht/'
        self.assertEqual(self.client.get(url).status_code, 400)
        self.assertEqual(self.client.get(url, {'objekt': 'x'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'objekt': str(uuid4())}).status_code, 400)
        self.assertEqual(self.client.get(url, {'objekt': str(self.objekt.id), 'stichtag': '31.12.2027'})
                         .status_code, 400)


# ---------------------------------------------------------------------------
# Mieter-OP-Liste
# ---------------------------------------------------------------------------

class OffenePostenApiTest(_Api, ZahlungsBasis):
    URL = f'{SOLLSTELLUNGEN}offene-posten/'
    EXPORT = f'{SOLLSTELLUNGEN}offene-posten-export/'

    def setUp(self):
        super().setUp()
        self.feb = self.sollstellung(FEB)
        self.maerz = self.sollstellung(MAERZ)

    def liste(self, **params):
        params = {'objekt': str(self.objekt.id), 'stichtag': '2027-03-15', **params}
        resp = self.client.get(self.URL, params)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def test_nur_offene_mit_rest_und_tage_ueberfaellig(self):
        self.zahlung_ueber_api('1428.00', '2027-02-10', sollstellungs_ids=[str(self.feb.id)])   # Feb ausgeglichen
        self.zahlung_ueber_api('428.00', '2027-03-10', sollstellungs_ids=[str(self.maerz.id)])  # Maerz teilbezahlt
        d = self.liste()
        self.assertEqual((d['objekt_id'], d['stichtag'], d['nur_ueberfaellig']),
                         (str(self.objekt.id), '2027-03-15', False))
        self.assertEqual([p['opos_nr'] for p in d['posten']], [self.maerz.opos_nr])
        p = d['posten'][0]
        self.assertEqual((p['summe_brutto'], p['ist_betrag'], p['rest']), ('1428.00', '428.00', '1000.00'))
        self.assertEqual(p['tage_ueberfaellig'], 14)                       # faellig 01.03., Stichtag 15.03.
        self.assertEqual(p['faellig_am'], '2027-03-01')
        self.assertEqual(p['periode'], '2027-03-01')
        self.assertEqual(p['buchungsmethode'], 'soll')
        self.assertEqual(p['mietvertrag_id'], str(self.mv.id))
        self.assertEqual(p['vertragsnummer'], self.mv.vertragsnummer)
        self.assertEqual(p['mieter_name'], self.mv.mieter.name)
        self.assertEqual(p['einheit_nr'], self.mv.einheit.einheit_nr)
        self.assertEqual(p['personenkonto_id'], str(self.mv.personenkonto.id))
        self.assertEqual(sorted(p), sorted([
            'opos_nr', 'sollstellung_id', 'mietvertrag_id', 'vertragsnummer', 'mieter_name', 'einheit_nr',
            'personenkonto_id', 'periode', 'faellig_am', 'summe_brutto', 'ist_betrag', 'rest',
            'tage_ueberfaellig', 'buchungsmethode', 'typ',          # 'typ' seit 4d-2 (Nebenforderungen)
        ]))
        self.assertEqual(p['typ'], 'miete')

    def test_summen_je_mieter_und_gesamt(self):
        anderer = self.neuer_vertrag(kalt='500.00', nk='100.00', option=False)
        ss3 = self.sollstellung(FEB, mv=anderer)                            # 600,00
        self.zahlung_ueber_api('428.00', '2027-02-10', sollstellungs_ids=[str(self.feb.id)])
        d = self.liste()
        self.assertEqual(len(d['posten']), 3)
        je = {m['mietvertrag_id']: m for m in d['summen_je_mieter']}
        self.assertEqual(len(je), 2)
        m1, m2 = je[str(self.mv.id)], je[str(anderer.id)]
        self.assertEqual((m1['anzahl'], m1['summe_brutto'], m1['ist_betrag'], m1['rest']),
                         (2, '2856.00', '428.00', '2428.00'))
        self.assertEqual((m2['anzahl'], m2['rest'], m2['vertragsnummer']), (1, '600.00', anderer.vertragsnummer))
        g = d['summe_gesamt']
        self.assertEqual((g['anzahl'], g['summe_brutto'], g['ist_betrag'], g['rest']),
                         (3, '3456.00', '428.00', '3028.00'))
        self.assertEqual(g['rest_ueberfaellig'], '3028.00')                 # alle faellig vor 15.03.
        self.assertEqual(ss3.opos_nr in [p['opos_nr'] for p in d['posten']], True)

    def test_nur_ueberfaellig_und_stichtag(self):
        d = self.liste(stichtag='2027-02-15', nur_ueberfaellig='true')
        self.assertEqual([p['opos_nr'] for p in d['posten']], [self.feb.opos_nr])    # Maerz noch nicht faellig
        self.assertTrue(d['nur_ueberfaellig'])
        d = self.liste(stichtag='2027-02-15', nur_ueberfaellig='false')
        self.assertEqual(len(d['posten']), 2)
        nicht_faellig = [p for p in d['posten'] if p['opos_nr'] == self.maerz.opos_nr][0]
        self.assertEqual(nicht_faellig['tage_ueberfaellig'], 0)               # nie negativ
        d = self.liste(stichtag='2027-02-01', nur_ueberfaellig='true')        # faellig_am == Stichtag: nicht ueberfaellig
        self.assertEqual(d['posten'], [])

    def test_stornierte_nicht_gelistet(self):
        from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
        storniere_miet_sollstellung(self.maerz, self.user, 'Test')
        d = self.liste()
        self.assertEqual([p['opos_nr'] for p in d['posten']], [self.feb.opos_nr])

    def test_default_stichtag_ist_heute(self):
        resp = self.client.get(self.URL, {'objekt': str(self.objekt.id)})
        self.assertEqual(resp.json()['stichtag'], '2027-12-15')

    def test_fremdes_objekt_leer_und_parameterfehler(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        fremd = lege_objekt('990497')
        self.assertEqual(self.client.get(self.URL, {'objekt': str(fremd.id)}).json()['posten'], [])
        self.assertEqual(self.client.get(self.URL).status_code, 400)
        self.assertEqual(self.client.get(self.URL, {'objekt': 'x'}).status_code, 400)
        self.assertEqual(self.client.get(self.URL, {'objekt': str(self.objekt.id), 'stichtag': 'x'}).status_code, 400)
        self.assertEqual(self.client.get(self.URL, {'objekt': str(self.objekt.id), 'nur_ueberfaellig': 'vielleicht'})
                         .status_code, 400)

    def test_csv_export_format(self):
        self.zahlung_ueber_api('428.00', '2027-02-10', sollstellungs_ids=[str(self.feb.id)])
        resp = self.client.get(self.EXPORT, {'objekt': str(self.objekt.id), 'stichtag': '2027-03-15'})
        self.assertEqual(resp.status_code, 200)
        self.assertIn('text/csv', resp['Content-Type'])
        self.assertIn('attachment', resp['Content-Disposition'])
        roh = resp.content
        self.assertTrue(roh.startswith(b'\xef\xbb\xbf'))                    # UTF-8 mit BOM
        zeilen = list(csv.reader(io.StringIO(roh.decode('utf-8-sig')), delimiter=';'))
        self.assertEqual(zeilen[0][:3], ['OPOS-Nr', 'Vertragsnummer', 'Mieter'])
        self.assertEqual(zeilen[0][-2:], ['Buchungsmethode', 'Typ'])        # 4f-4a: Spalte 'Typ' hinten angefuegt
        self.assertEqual(len(zeilen), 1 + 2 + 1)                            # Kopf + 2 Posten + Summenzeile
        feb = [z for z in zeilen if z[0] == self.feb.opos_nr][0]
        self.assertEqual(feb[4:], ['02/2027', '01.02.2027', '1428,00', '428,00', '1000,00', '42', 'soll', 'miete'])
        self.assertEqual(zeilen[-1][0], 'Summe')
        self.assertEqual(zeilen[-1][6:9], ['2856,00', '428,00', '2428,00'])

    def test_csv_parameterfehler_400(self):
        self.assertEqual(self.client.get(self.EXPORT).status_code, 400)


# ---------------------------------------------------------------------------
# E-Banking: Debitor-Zweig und Storno fuer Mieterkonten
# ---------------------------------------------------------------------------

class EbankingMieterApiTest(_Api, ZahlungsBasis):

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()
        self.ku = self.neuer_kontoumsatz('1428.00', date(2027, 2, 10))

    def verbuche(self, ku=None, mv=None, **extra):
        return self.client.post(f'{EBANKING}{(ku or self.ku).pk}/verbuchen/', {
            'buchungs_typ': 'debitor', 'personenkonto_id': str((mv or self.mv).personenkonto.id), **extra,
        }, format='json')

    def test_verbuchen_legt_mietzahlung_an_und_tilgt(self):
        resp = self.verbuche(notiz='Dauerauftrag')
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['id'], d['status']), (str(self.ku.pk), 'verbucht'))
        self.assertEqual(d['verbucht_personenkonto_detail']['nummer'], self.mv.personenkonto.kontonummer)
        self.assertEqual(d['verbucht_personenkonto_detail']['einheit_nr'], self.mv.einheit.einheit_nr)
        self.ku.refresh_from_db()
        self.assertEqual(self.ku.notiz, 'Dauerauftrag')
        z = MietZahlung.objects.get(kontoumsatz=self.ku)
        self.assertEqual((z.quelle, z.betrag, z.zahlungsdatum, z.guthaben), ('ebanking', D('1428.00'), date(2027, 2, 10), D('0.00')))
        self.assertEqual(self.ku.buchung_id, z.buchung_id)
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('1428.00'))
        self.assertEqual(z.buchung.buchungstext, 'Miete')

    def test_zweiter_versuch_400_keine_dublette(self):
        self.assertEqual(self.verbuche().status_code, 200)
        vorher = Buchung.objects.count()
        resp = self.verbuche()
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(MietZahlung.objects.count(), 1)
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_status_unter_sperre_geprueft(self):
        """Stale-Instanz-Fall: Umsatz ist in der DB schon verbucht -> der Service lehnt unter Sperre ab."""
        Kontoumsatz.objects.filter(pk=self.ku.pk).update(status='ignoriert')
        resp = self.verbuche()
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Status', resp.json()['error'])
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_umsatz_ausgang_oder_ohne_bank_400(self):
        ausgang = self.neuer_kontoumsatz('-50.00', date(2027, 2, 10))
        self.assertEqual(self.verbuche(ausgang).status_code, 400)
        Konto.objects.filter(kontonummer__in=['18000', '18911']).update(aktiv=False)
        resp = self.verbuche()
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Bank-Sachkonto', resp.json()['error'])
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_umsatz_datum_im_abgeschlossenen_wj_400_umsatz_bleibt_offen(self):
        self.wj.status = 'abgeschlossen'
        self.wj.save()
        resp = self.verbuche()
        self.assertEqual(resp.status_code, 400, resp.content)
        self.ku.refresh_from_db()
        self.assertEqual(self.ku.status, 'importiert')
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_personenkonto_fremdes_objekt_400(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        fremd = lege_objekt('990496')
        lege_wj(fremd)
        fremder_mv = self.neuer_vertrag(objekt=fremd)
        resp = self.verbuche(mv=fremder_mv)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_storno_ueber_ebanking_storniert_zahlung_umsatz_wieder_offen(self):
        self.verbuche()
        resp = self.client.post(f'{EBANKING}{self.ku.pk}/storno/', {'begruendung': 'Irrtum'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['status'], 'importiert')
        z = MietZahlung.objects.get()
        self.assertEqual((z.status, z.storniert_grund), ('storniert', 'Irrtum'))
        self.assertIsNone(z.kontoumsatz_id)
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('0.00'))
        self.assertEqual(self.saldo(), D('-1428.00'))
        # Umsatz ist wieder verbuchbar -> zweite, neue Zahlung
        self.assertEqual(self.verbuche().status_code, 200)
        self.assertEqual(MietZahlung.objects.filter(status='aktiv').count(), 1)
        self.assertEqual(MietZahlung.objects.count(), 2)

    def test_storno_ueber_zahlungs_endpunkt_gibt_umsatz_frei(self):
        self.verbuche()
        z = MietZahlung.objects.get()
        resp = self.client.post(f'{ZAHLUNGEN}{z.id}/stornieren/', {'grund': 'Irrtum'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNone(resp.json()['kontoumsatz_id'])
        self.ku.refresh_from_db()
        self.assertEqual(self.ku.status, 'importiert')

    def test_generischer_buchungs_storno_bleibt_gesperrt(self):
        self.verbuche()
        z = MietZahlung.objects.get()
        vorher = Buchung.objects.count()
        for url in (f'{BUCHUNGEN}{z.buchung_id}/stornieren/', f'{BUCHUNGEN}{z.buchung_id}/neu-buchen/'):
            resp = self.client.post(url, {}, format='json')
            self.assertEqual(resp.status_code, 400, (url, resp.content))
        self.assertEqual(Buchung.objects.count(), vorher)
        z.refresh_from_db()
        self.assertEqual(z.status, 'aktiv')

    def test_ohne_login_abgewiesen(self):
        anonym = APIClient()
        resp = anonym.post(f'{EBANKING}{self.ku.pk}/verbuchen/', {'buchungs_typ': 'debitor'}, format='json')
        self.assertIn(resp.status_code, (401, 403))


# ---------------------------------------------------------------------------
# Sollstellungs-Storno: Meldung nennt den Weg ueber das Mieterkonto
# ---------------------------------------------------------------------------

class SollstellungStornoMeldungTest(_Api, ZahlungsBasis):

    def test_bezahlte_sollstellung_meldung(self):
        ss = self.sollstellung()
        self.zahlung_ueber_api('100.00', '2027-02-10')
        resp = self.client.post(f'{SOLLSTELLUNGEN}{ss.id}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Zuerst am Mieterkonto die Zuordnung aufheben oder die Zahlung stornieren.',
                      resp.json()['error'])
