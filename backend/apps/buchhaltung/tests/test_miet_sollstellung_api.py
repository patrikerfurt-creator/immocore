"""
Stufe 3d: REST-API der Miet-Sollstellung (ZH/SEV) — DRF APIClient.

Routen (Praefix /api/v1/):
  POST miet-laeufe/simulieren/ | miet-laeufe/ausfuehren/ | miet-laeufe/<id>/stornieren/
  GET  miet-laeufe/ , miet-laeufe/<id>/
  GET  miet-sollstellungen/ , miet-sollstellungen/<id>/ ; POST miet-sollstellungen/<id>/stornieren/
"""
from datetime import date

from rest_framework.test import APIClient

from django.contrib.auth import get_user_model

from apps.buchhaltung.models import (
    Buchung, MietSollstellung, MietSollstellungslauf, OposSequenz,
)
from apps.buchhaltung.tests.miet_basis import D, MietBasis, lege_objekt, lege_wj
from apps.konten.models import Konto
from apps.konten.views import MIETERKONTO_NICHT_BEBUCHBAR

LAEUFE = '/api/v1/miet-laeufe/'
SOLLSTELLUNGEN = '/api/v1/miet-sollstellungen/'
FEB = '2027-02-01'


class ApiBasis(MietBasis):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def body(self, periode=FEB, objekt=None):
        return {'objekt': str((objekt or self.objekt).pk), 'periode': periode}

    def ausfuehren(self, periode=FEB, objekt=None):
        return self.client.post(f'{LAEUFE}ausfuehren/', self.body(periode, objekt), format='json')

    def feb(self):
        return date(2027, 2, 1)


class SimulierenApiTest(ApiBasis):

    def test_simulieren_schreibt_nichts(self):
        self.neuer_vertrag()
        self.neuer_vertrag(kalt='500.00', nk='100.00', option=False)
        resp = self.client.post(f'{LAEUFE}simulieren/', self.body(), format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        daten = resp.json()   # gerenderte JSON-Form (Decimal als String, Datum ISO)
        self.assertEqual(daten['anzahl'], 2)
        self.assertEqual(daten['summe_brutto'], '2028.00')
        self.assertEqual(daten['periode'], FEB)
        self.assertEqual(len(daten['vertraege']), 2)
        self.assertEqual(MietSollstellung.objects.count(), 0)
        self.assertEqual(MietSollstellungslauf.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), 0)
        self.assertFalse(OposSequenz.objects.exists())

    def test_periode_yyyy_mm_wird_normalisiert(self):
        self.neuer_vertrag()
        resp = self.client.post(f'{LAEUFE}simulieren/', self.body('2027-02'), format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.json()['periode'], FEB)

    def test_periode_mitten_im_monat_wird_auf_monatserster_gesetzt(self):
        self.neuer_vertrag()
        resp = self.client.post(f'{LAEUFE}simulieren/', self.body('2027-02-17'), format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.json()['periode'], FEB)

    def test_ungueltige_periode_400(self):
        for periode in ('', 'abc', '2027-13', '2027-02-30', '02/2027', None):
            for endpunkt in ('simulieren', 'ausfuehren'):
                resp = self.client.post(f'{LAEUFE}{endpunkt}/', {'objekt': str(self.objekt.pk), 'periode': periode},
                                        format='json')
                self.assertEqual(resp.status_code, 400, (periode, endpunkt, resp.data))
                self.assertIsInstance(resp.data['error'], str)

    def test_objekt_fehlt_oder_unbekannt_400(self):
        resp = self.client.post(f'{LAEUFE}simulieren/', {'periode': FEB}, format='json')
        self.assertEqual(resp.status_code, 400)
        resp = self.client.post(f'{LAEUFE}simulieren/', {'objekt': 'kein-uuid', 'periode': FEB}, format='json')
        self.assertEqual(resp.status_code, 400)
        resp = self.client.post(
            f'{LAEUFE}simulieren/', {'objekt': '11111111-1111-1111-1111-111111111111', 'periode': FEB}, format='json',
        )
        self.assertEqual(resp.status_code, 400)

    def test_weg_objekt_400(self):
        weg = lege_objekt('990402', typ='WEG', pflichtig=False)
        lege_wj(weg)
        for endpunkt in ('simulieren', 'ausfuehren'):
            resp = self.client.post(f'{LAEUFE}{endpunkt}/', self.body(objekt=weg), format='json')
            self.assertEqual(resp.status_code, 400, resp.data)
            self.assertIn('WEG', resp.data['error'])
        self.assertEqual(MietSollstellungslauf.objects.count(), 0)

    def test_zu_weit_in_der_zukunft_400(self):
        resp = self.client.post(f'{LAEUFE}simulieren/', self.body('2028-03'), format='json')
        self.assertEqual(resp.status_code, 400)


class AusfuehrenApiTest(ApiBasis):

    def test_ausfuehren_legt_sollstellungen_an(self):
        mv1 = self.neuer_vertrag()
        mv2 = self.neuer_vertrag(kalt='500.00', nk='100.00', option=False)
        resp = self.ausfuehren()
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['erzeugt'], 2)
        self.assertEqual(resp.data['fehler'], [])
        self.assertEqual(resp.data['hinweise'], [])
        lauf = resp.data['lauf']
        self.assertEqual(lauf['status'], 'commited')
        self.assertEqual(lauf['anzahl'], 2)
        self.assertEqual(lauf['summe_brutto'], '2028.00')
        self.assertEqual(lauf['objekt_id'], str(self.objekt.pk))
        self.assertEqual(lauf['periode'], FEB)
        self.assertEqual(lauf['erstellt_von_name'], 'miet-test')
        self.assertEqual(MietSollstellung.objects.filter(lauf_id=lauf['id']).count(), 2)
        self.assertEqual(
            {ss.mietvertrag_id for ss in MietSollstellung.objects.all()}, {mv1.pk, mv2.pk},
        )

    def test_zweiter_aufruf_hinweis_ohne_dubletten(self):
        self.neuer_vertrag()
        self.ausfuehren()
        resp = self.ausfuehren()
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['erzeugt'], 0)
        self.assertEqual(len(resp.data['hinweise']), 1)
        self.assertEqual(resp.data['hinweise'][0]['art'], 'hinweis')
        self.assertIn('existiert bereits', resp.data['hinweise'][0]['meldung'])
        self.assertEqual(MietSollstellung.objects.count(), 1)
        self.assertEqual(MietSollstellungslauf.objects.count(), 1)

    def test_mischlauf_fehler_vertrag_ohne_konto_1776(self):
        ok = self.neuer_vertrag(option=False)
        kaputt = self.neuer_vertrag(option=True)   # braucht 1776
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1776').delete()
        resp = self.ausfuehren()
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['erzeugt'], 1)
        self.assertEqual(len(resp.data['fehler']), 1)
        fehler = resp.data['fehler'][0]
        self.assertEqual(fehler['art'], 'fehler')
        self.assertEqual(fehler['mietvertrag_id'], str(kaputt.pk))
        self.assertIn('1776', fehler['meldung'])
        self.assertEqual(resp.data['lauf']['status'], 'commited')
        self.assertEqual(resp.data['lauf']['anzahl'], 1)
        self.assertEqual(
            [e['art'] for e in resp.data['lauf']['fehler_details']], ['fehler'],
        )
        self.assertEqual(list(MietSollstellung.objects.values_list('mietvertrag_id', flat=True)), [ok.pk])

    def test_nur_fehler_ergibt_stornierten_protokoll_lauf(self):
        self.neuer_vertrag(option=True)
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1776').delete()
        resp = self.ausfuehren()
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['erzeugt'], 0)
        self.assertEqual(len(resp.data['fehler']), 1)
        self.assertEqual(resp.data['lauf']['status'], 'storniert')
        self.assertEqual(MietSollstellung.objects.count(), 0)

    def test_nichts_zu_tun_lauf_ist_null(self):
        resp = self.ausfuehren()
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIsNone(resp.data['lauf'])
        self.assertEqual(resp.data['erzeugt'], 0)


class StornoApiTest(ApiBasis):

    def lauf_mit_vertrag(self):
        mv = self.neuer_vertrag()
        lauf = self.ausfuehren().data['lauf']
        return mv, lauf, MietSollstellung.objects.get(mietvertrag=mv)

    def test_storno_sollstellung_ohne_grund_400(self):
        _mv, _lauf, ss = self.lauf_mit_vertrag()
        for body in ({}, {'grund': ''}, {'grund': '   '}):
            resp = self.client.post(f'{SOLLSTELLUNGEN}{ss.pk}/stornieren/', body, format='json')
            self.assertEqual(resp.status_code, 400, resp.data)
            self.assertIn('Begründung', resp.data['error'])
        ss.refresh_from_db()
        self.assertIsNone(ss.storniert_am)

    def test_storno_lauf_ohne_grund_400(self):
        _mv, lauf, _ss = self.lauf_mit_vertrag()
        resp = self.client.post(f'{LAEUFE}{lauf["id"]}/stornieren/', {}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(MietSollstellungslauf.objects.get(pk=lauf['id']).status, 'commited')

    def test_storno_sollstellung_mit_zahlung_400(self):
        _mv, _lauf, ss = self.lauf_mit_vertrag()
        MietSollstellung.objects.filter(pk=ss.pk).update(ist_betrag=D('100.00'))
        resp = self.client.post(f'{SOLLSTELLUNGEN}{ss.pk}/stornieren/', {'grund': 'Test'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('Zahlungen', resp.data['error'])
        ss.refresh_from_db()
        self.assertIsNone(ss.storniert_am)

    def test_storno_lauf_mit_zahlung_400_nichts_geaendert(self):
        mv, lauf, ss = self.lauf_mit_vertrag()
        MietSollstellung.objects.filter(pk=ss.pk).update(ist_betrag=D('100.00'))
        resp = self.client.post(f'{LAEUFE}{lauf["id"]}/stornieren/', {'grund': 'Test'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn(ss.opos_nr, resp.data['error'])
        self.assertEqual(MietSollstellungslauf.objects.get(pk=lauf['id']).status, 'commited')
        ss.refresh_from_db()
        self.assertIsNone(ss.storniert_am)

    def test_storno_sollstellung_ok_saldo_null(self):
        mv, _lauf, ss = self.lauf_mit_vertrag()
        pk = mv.personenkonto
        auszug = self.client.get(f'/api/v1/personenkonten/{pk.id}/kontoauszug/')
        self.assertEqual(auszug.data['saldo_gesamt'], -1428.0)

        resp = self.client.post(
            f'{SOLLSTELLUNGEN}{ss.pk}/stornieren/', {'grund': 'Falsche Miete'}, format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'storniert')
        self.assertEqual(resp.data['storniert_grund'], 'Falsche Miete')
        self.assertEqual(resp.data['storniert_von_name'], 'miet-test')
        self.assertIsNotNone(resp.data['storniert_am'])

        auszug = self.client.get(f'/api/v1/personenkonten/{pk.id}/kontoauszug/')
        self.assertEqual(auszug.status_code, 200)
        self.assertEqual(auszug.data['saldo_gesamt'], 0.0)
        liste = self.client.get(f'/api/v1/personenkonten/mit-saldo/?objekt={self.objekt.pk}')
        self.assertEqual(liste.data[0]['saldo_offen'], 0.0)

        # zweites Storno: Regelverstoss -> 400
        nochmal = self.client.post(f'{SOLLSTELLUNGEN}{ss.pk}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(nochmal.status_code, 400)

    def test_storno_lauf_ok(self):
        mv1 = self.neuer_vertrag()
        mv2 = self.neuer_vertrag(option=False)
        lauf = self.ausfuehren().data['lauf']
        resp = self.client.post(f'{LAEUFE}{lauf["id"]}/stornieren/', {'grund': 'Neu starten'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'storniert')
        self.assertEqual(resp.data['storniert_grund'], 'Neu starten')
        self.assertEqual(MietSollstellung.objects.filter(storniert_am__isnull=True).count(), 0)
        for mv in (mv1, mv2):
            auszug = self.client.get(f'/api/v1/personenkonten/{mv.personenkonto.id}/kontoauszug/')
            self.assertEqual(auszug.data['saldo_gesamt'], 0.0)
        # bereits storniert -> 400
        nochmal = self.client.post(f'{LAEUFE}{lauf["id"]}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(nochmal.status_code, 400)
        # Neuanlage nach Storno moeglich
        neu = self.ausfuehren()
        self.assertEqual(neu.data['erzeugt'], 2)


class LeseApiTest(ApiBasis):

    def setUp(self):
        super().setUp()
        self.mv1 = self.neuer_vertrag()
        self.mv2 = self.neuer_vertrag(kalt='500.00', nk='0.00', option=False)
        self.lauf_feb = self.ausfuehren(FEB).data['lauf']
        self.lauf_mrz = self.ausfuehren('2027-03').data['lauf']
        self.objekt2 = lege_objekt('990403')
        lege_wj(self.objekt2)
        self.mv_o2 = self.neuer_vertrag(objekt=self.objekt2)
        self.assertEqual(self.ausfuehren(FEB, objekt=self.objekt2).data['erzeugt'], 1)

    def ids(self, resp):
        daten = resp.data['results'] if isinstance(resp.data, dict) and 'results' in resp.data else resp.data
        return [d['id'] for d in daten]

    def test_lauf_liste_und_filter(self):
        self.assertEqual(len(self.ids(self.client.get(LAEUFE))), 3)
        resp = self.client.get(f'{LAEUFE}?objekt={self.objekt.pk}')
        self.assertEqual(set(self.ids(resp)), {self.lauf_feb['id'], self.lauf_mrz['id']})
        resp = self.client.get(f'{LAEUFE}?objekt={self.objekt.pk}&periode=2027-02')
        self.assertEqual(self.ids(resp), [self.lauf_feb['id']])
        resp = self.client.get(f'{LAEUFE}?objekt={self.objekt.pk}&periode=2027-03-01')
        self.assertEqual(self.ids(resp), [self.lauf_mrz['id']])
        self.client.post(f'{LAEUFE}{self.lauf_mrz["id"]}/stornieren/', {'grund': 'x'}, format='json')
        resp = self.client.get(f'{LAEUFE}?objekt={self.objekt.pk}&status=storniert')
        self.assertEqual(self.ids(resp), [self.lauf_mrz['id']])
        resp = self.client.get(f'{LAEUFE}?objekt={self.objekt.pk}&status=commited')
        self.assertEqual(self.ids(resp), [self.lauf_feb['id']])
        self.assertEqual(self.client.get(f'{LAEUFE}?status=unsinn').status_code, 400)
        self.assertEqual(self.client.get(f'{LAEUFE}?periode=unsinn').status_code, 400)
        self.assertEqual(self.client.get(f'{LAEUFE}?objekt=unsinn').status_code, 400)

    def test_lauf_detail(self):
        resp = self.client.get(f'{LAEUFE}{self.lauf_feb["id"]}/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            set(resp.data),
            {'id', 'objekt_id', 'objekt_bezeichnung', 'periode', 'status', 'anzahl', 'summe_brutto',
             'fehler_details', 'erstellt_am', 'erstellt_von_name', 'storniert_am', 'storniert_von_name',
             'storniert_grund'},
        )
        self.assertEqual(resp.data['anzahl'], 2)

    def test_sollstellung_filter(self):
        resp = self.client.get(f'{SOLLSTELLUNGEN}?objekt={self.objekt.pk}')
        self.assertEqual(len(self.ids(resp)), 4)
        resp = self.client.get(f'{SOLLSTELLUNGEN}?mietvertrag={self.mv1.pk}')
        self.assertEqual(len(self.ids(resp)), 2)
        resp = self.client.get(f'{SOLLSTELLUNGEN}?personenkonto={self.mv2.personenkonto.pk}&periode=2027-03')
        self.assertEqual(len(self.ids(resp)), 1)
        resp = self.client.get(f'{SOLLSTELLUNGEN}?lauf={self.lauf_feb["id"]}')
        self.assertEqual(len(self.ids(resp)), 2)
        resp = self.client.get(f'{SOLLSTELLUNGEN}?objekt={self.objekt2.pk}&periode=2027-02-01')
        self.assertEqual(len(self.ids(resp)), 1)
        self.assertEqual(len(self.ids(self.client.get(f'{SOLLSTELLUNGEN}?periode=2027-04'))), 0)

    def test_sollstellung_status_filter(self):
        s = {ss.mietvertrag_id: ss for ss in MietSollstellung.objects.filter(periode=date(2027, 2, 1), objekt=self.objekt)}
        teil, voll, ueber = s[self.mv1.pk], s[self.mv2.pk], None
        MietSollstellung.objects.filter(pk=teil.pk).update(ist_betrag=D('100.00'))
        MietSollstellung.objects.filter(pk=voll.pk).update(ist_betrag=voll.summe_brutto)
        # Stufe 4a-1: ist_betrag > summe_brutto ist per CheckConstraint unmoeglich (Ueberzahlung wird Guthaben).
        mrz = MietSollstellung.objects.get(mietvertrag=self.mv2, periode=date(2027, 3, 1))   # bleibt offen
        stornieren = MietSollstellung.objects.get(mietvertrag=self.mv1, periode=date(2027, 3, 1))
        self.client.post(f'{SOLLSTELLUNGEN}{stornieren.pk}/stornieren/', {'grund': 'x'}, format='json')

        def ids(status_wert):
            resp = self.client.get(f'{SOLLSTELLUNGEN}?objekt={self.objekt.pk}&status={status_wert}')
            self.assertEqual(resp.status_code, 200, resp.data)
            return set(self.ids(resp))

        self.assertEqual(ids('teilbezahlt'), {str(teil.pk)})
        self.assertEqual(ids('ausgeglichen'), {str(voll.pk)})
        self.assertEqual(ids('ueberzahlt'), set())
        self.assertEqual(ids('storniert'), {str(stornieren.pk)})
        self.assertEqual(ids('offen'), {str(mrz.pk)})
        self.assertEqual(self.client.get(f'{SOLLSTELLUNGEN}?status=unsinn').status_code, 400)

    def test_sollstellung_detail_form(self):
        ss = MietSollstellung.objects.get(mietvertrag=self.mv1, periode=date(2027, 2, 1))
        resp = self.client.get(f'{SOLLSTELLUNGEN}{ss.pk}/')
        self.assertEqual(resp.status_code, 200)
        d = resp.data
        self.assertEqual(d['opos_nr'], ss.opos_nr)
        self.assertEqual(d['objekt_id'], str(self.objekt.pk))
        self.assertEqual(d['mietvertrag_id'], str(self.mv1.pk))
        self.assertEqual(d['vertragsnummer'], self.mv1.vertragsnummer)
        self.assertEqual(d['mieter_name'], self.mv1.mieter.name)
        self.assertEqual(d['einheit_nr'], self.mv1.einheit.einheit_nr)
        self.assertEqual(d['einheit_bezeichnung'], 'EG')
        self.assertEqual(d['personenkonto_id'], str(self.mv1.personenkonto.pk))
        self.assertEqual((d['periode'], d['leistung_von'], d['leistung_bis']), (FEB, FEB, '2027-02-28'))
        self.assertEqual((d['tage_anteil'], d['tage_monat']), (28, 28))
        self.assertEqual(d['faellig_am'], FEB)
        self.assertEqual(d['buchungsmethode'], 'soll')
        self.assertEqual((d['summe_netto'], d['summe_ust'], d['summe_brutto']), ('1200.00', '228.00', '1428.00'))
        self.assertEqual(d['ist_betrag'], '0.00')
        self.assertEqual(d['status'], 'offen')
        self.assertEqual(d['lauf_id'], self.lauf_feb['id'])
        pos = {p['ba_nr']: p for p in d['positionen']}
        self.assertEqual(set(pos), {'015', '016'})
        self.assertEqual(pos['015']['erloeskonto_nr'], '41500')
        self.assertEqual(pos['016']['erloeskonto_nr'], '41600')
        self.assertEqual(pos['015']['netto'], '1000.00')
        self.assertEqual(pos['015']['ust_satz'], '19.00')
        self.assertEqual(pos['015']['ust_betrag'], '190.00')
        self.assertEqual(pos['015']['brutto'], '1190.00')
        self.assertEqual(pos['015']['ba_kuerzel'], self.ba('015').kuerzel)
        self.assertIn('ist_betrag_split', pos['015'])


class KontoauszugMieterApiTest(ApiBasis):

    def test_kontoauszug_saldo_und_mit_saldo_nach_lauf(self):
        mv = self.neuer_vertrag()
        self.ausfuehren()
        pk = mv.personenkonto
        auszug = self.client.get(f'/api/v1/personenkonten/{pk.id}/kontoauszug/')
        self.assertEqual(auszug.status_code, 200)
        self.assertEqual(auszug.data['saldo_gesamt'], -1428.0)
        self.assertEqual(len(auszug.data['positionen']), 1)
        self.assertEqual(auszug.data['positionen'][0]['soll'], 1428.0)
        mit_saldo = self.client.get(f'/api/v1/personenkonten/mit-saldo/?objekt={self.objekt.pk}&debitor_typ=mieter')
        self.assertEqual(mit_saldo.status_code, 200)
        self.assertEqual(len(mit_saldo.data), 1)
        self.assertEqual(mit_saldo.data[0]['saldo_offen'], -1428.0)
        self.assertEqual(mit_saldo.data[0]['mietvertrag_id'], str(mv.pk))


class ZugriffApiTest(ApiBasis):

    def test_ohne_login_abgewiesen(self):
        anonym = APIClient()
        ss_id = '11111111-1111-1111-1111-111111111111'
        for methode, url in (
            ('get', LAEUFE), ('get', SOLLSTELLUNGEN),
            ('post', f'{LAEUFE}simulieren/'), ('post', f'{LAEUFE}ausfuehren/'),
            ('post', f'{LAEUFE}{ss_id}/stornieren/'), ('post', f'{SOLLSTELLUNGEN}{ss_id}/stornieren/'),
        ):
            resp = getattr(anonym, methode)(url, {}, format='json')
            self.assertIn(resp.status_code, (401, 403), (url, resp.status_code))
        self.assertEqual(MietSollstellungslauf.objects.count(), 0)

    def test_gleiche_zugriffsregel_wie_hausgeld_pendant(self):
        """Hausgeld-Laeufe: jeder angemeldete Nutzer darf (nur IsAuthenticated) — Miet-Laeufe genauso."""
        self.neuer_vertrag()
        anderer = get_user_model().objects.create_user('ohne-rolle', password='x')
        client = APIClient()
        client.force_authenticate(anderer)
        self.assertEqual(client.get('/api/v1/hg-laeufe/').status_code, 200)
        self.assertEqual(client.get(LAEUFE).status_code, 200)
        resp = client.post(f'{LAEUFE}ausfuehren/', self.body(), format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['lauf']['erstellt_von_name'], 'ohne-rolle')

    def test_schreibmethoden_auf_listen_nicht_erlaubt(self):
        self.assertEqual(self.client.post(LAEUFE, {}, format='json').status_code, 405)
        self.assertEqual(self.client.post(SOLLSTELLUNGEN, {}, format='json').status_code, 405)
        ss_lauf = self.neuer_vertrag() and self.ausfuehren().data['lauf']
        self.assertEqual(self.client.delete(f'{LAEUFE}{ss_lauf["id"]}/').status_code, 405)
        self.assertEqual(self.client.patch(f'{LAEUFE}{ss_lauf["id"]}/', {}, format='json').status_code, 405)


class BuchungHaertungApiTest(ApiBasis):

    def miet_buchung(self):
        self.neuer_vertrag()
        self.ausfuehren()
        return Buchung.objects.filter(miet_sollstellung__isnull=False).first()

    def test_update_und_delete_auf_miet_buchung_400(self):
        b = self.miet_buchung()
        self.assertIsNotNone(b)
        for methode in ('put', 'patch'):
            resp = getattr(self.client, methode)(
                f'/api/v1/buchungen/{b.pk}/', {'buchungstext': 'manipuliert'}, format='json',
            )
            self.assertEqual(resp.status_code, 400, (methode, resp.data))
            self.assertIn('Storno der Sollstellung', resp.data['error'])
        resp = self.client.delete(f'/api/v1/buchungen/{b.pk}/')
        self.assertEqual(resp.status_code, 400, resp.data)
        b.refresh_from_db()
        self.assertNotEqual(b.buchungstext, 'manipuliert')

    def test_normale_buchung_bleibt_aenderbar_und_loeschbar(self):
        konto1 = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='41500')
        konto2 = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='41600')
        normal = Buchung.objects.create(
            objekt=self.objekt, betrag=D('10.00'), soll_konto=konto1, haben_konto=konto2,
            buchungsdatum=date(2027, 2, 1), buchungstext='alt', wirtschaftsjahr=self.wj, status='entwurf',
            erstellt_von=self.user,
        )
        resp = self.client.patch(f'/api/v1/buchungen/{normal.pk}/', {'buchungstext': 'neu'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        normal.refresh_from_db()
        self.assertEqual(normal.buchungstext, 'neu')
        resp = self.client.delete(f'/api/v1/buchungen/{normal.pk}/')
        self.assertEqual(resp.status_code, 204, getattr(resp, 'data', None))
        self.assertFalse(Buchung.objects.filter(pk=normal.pk).exists())


class SperrtextTest(ApiBasis):

    def test_konstante_und_text(self):
        self.assertEqual(
            MIETERKONTO_NICHT_BEBUCHBAR, 'Mieterkonten: Diese Buchung ist nicht möglich. Zahlungseingänge werden über die Mietzahlung gebucht; Abgang und Saldovortrag sind für Mieterkonten gesperrt. Saldovortrag für Mieter unter Mieterkonto → Saldovortrag.',
        )

    def test_buchung_auf_mieterkonto_bleibt_400_mit_neuem_text(self):
        mv = self.neuer_vertrag()
        konto = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='41500')
        resp = self.client.post('/api/v1/buchungen/', {
            'objekt': str(self.objekt.pk), 'betrag': '10.00', 'buchungsdatum': '2027-02-01',
            'haben_konto': str(konto.pk), 'personenkonto': str(mv.personenkonto.pk),
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn(MIETERKONTO_NICHT_BEBUCHBAR, str(resp.data))
        self.assertNotIn('Stufe 3', str(resp.data))


class SimulierenJsonFormTest(ApiBasis):

    def test_betraege_als_strings_wie_serializer(self):
        self.neuer_vertrag()
        daten = self.client.post(f'{LAEUFE}simulieren/', self.body(), format='json').json()
        zeile = daten['vertraege'][0]
        self.assertEqual(zeile['status'], 'ok')
        self.assertEqual(zeile['berechnung']['summe_brutto'], '1428.00')
        self.assertEqual(zeile['berechnung']['positionen'][0]['ust_satz'], '19.00')
        self.assertEqual(zeile['berechnung']['leistung_von'], FEB)
        self.assertEqual(daten['summe_ust'], '228.00')
