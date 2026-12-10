"""Stufe 3c: Lese-Seite der Miet-Sollstellung (Saldo, Kontoauszug, Detail) und WEG-Regression (F8).

Mieterkonto: Soll = Brutto der nicht stornierten Sollstellungen, Haben = Summe der aktiven Mietzahlungen
(seit Stufe 4a-2; vorher ist_betrag). `ist_betrag` ist nur noch die OP-Zuordnung je Sollstellung.
Eigentuemerkonten bleiben unveraendert; Buchungen mit `miet_sollstellung` zaehlen nie als Zahlung (Z2).
"""
from datetime import date
from decimal import Decimal

from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, HausgeldSollstellung
from apps.buchhaltung.services.miet_sollstellung_service import (
    legt_miet_sollstellung_an, storniere_miet_sollstellung,
)
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
from apps.buchhaltung.tests.miet_basis import D, MietBasis, lege_objekt, lege_wj
from apps.konten.models import Konto, Personenkonto
from apps.konten.services.personenkonto_service import (
    baue_kontoauszug, miet_sollstellung_detail, saldi_je_personenkonto, sollstellungen_fuer,
)
from apps.objekte.models import Einheit
from apps.personen.models import EigentumsVerhaeltnis, Person

FEB, MAERZ = date(2027, 2, 1), date(2027, 3, 1)


class _Basis(MietBasis):
    """SEV-Objekt mit Eigentuemerkonto (Hausgeld) UND Mieterkonto (Miete) nebeneinander."""

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.mv = self.neuer_vertrag()
        self.m_pk = self.mv.personenkonto
        ev_einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr='EV1', einheit_typ='Gewerbe', lage='OG')
        self.ev = EigentumsVerhaeltnis.objects.create(
            einheit=ev_einheit, person=Person.objects.create(person_typ='200', nachname='Eigentuemer'),
            beginn=date(2024, 1, 1),
        )
        self.ev_pk = self.ev.personenkonto
        self.bank = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='18000', kontoname='Bank')

    def hausgeld(self, betrag='500.00', nr='OP-HG-0001', periode=FEB):
        return HausgeldSollstellung.objects.create(
            objekt=self.objekt, eigentumsverhaeltnis=self.ev, sollstellungs_typ='hausgeld',
            periode=periode, faellig_am=periode, opos_nr=nr, soll_betrag=D(betrag), erstellt_von=self.user,
        )

    def zahlung(self, betrag='300.00'):
        return Buchung.objects.create(
            objekt=self.objekt, betrag=D(betrag), soll_konto=self.bank, personenkonto=self.ev_pk,
            buchungsdatum=date(2027, 2, 5), wirtschaftsjahr=self.wj, status='festgeschrieben',
            erstellt_von=self.user,
        )

    def saldo(self, pk):
        return saldi_je_personenkonto([pk])[pk.id]


class MieterSaldoTest(_Basis):

    def test_saldo_summe_nicht_stornierter_brutto_minus_ist(self):
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        legt_miet_sollstellung_an(self.mv, MAERZ, user=self.user)
        self.assertEqual(self.saldo(self.m_pk)['saldo'], D('-2856.00'))
        erfasse_miet_zahlung(self.m_pk, self.bank, D('428.00'), date(2027, 2, 10), self.user)
        s = self.saldo(self.m_pk)
        self.assertEqual((s['soll'], s['haben'], s['saldo']), (D('2856.00'), D('428.00'), D('-2428.00')))

    def test_storno_ergibt_saldo_null_auch_wenn_nur_ein_vorgang(self):
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        storniere_miet_sollstellung(ss, self.user, 'x')
        s = self.saldo(self.m_pk)
        self.assertEqual((s['soll'], s['haben'], s['saldo'], s['soll_je_typ']), (D('0'), D('0'), D('0'), {}))

    def test_ist_methode_ohne_buchungen_saldo_aus_nebenbuch(self):
        objekt = lege_objekt('990402', versteuerung='ist')
        lege_wj(objekt)
        mv = self.neuer_vertrag(objekt=objekt)
        legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertEqual(Buchung.objects.filter(objekt=objekt).count(), 0)
        self.assertEqual(self.saldo(mv.personenkonto)['saldo'], D('-1428.00'))

    def test_wirtschaftsjahr_filter(self):
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        wj26 = lege_wj(self.objekt, 2026)
        self.assertEqual(
            saldi_je_personenkonto([self.m_pk], wirtschaftsjahr_id=str(self.wj.id))[self.m_pk.id]['saldo'],
            D('-1428.00'))
        self.assertEqual(
            saldi_je_personenkonto([self.m_pk], wirtschaftsjahr_id=str(wj26.id))[self.m_pk.id]['saldo'], D('0'))

    def test_mischliste_eigentuemer_und_mieter(self):
        self.hausgeld()
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        salden = saldi_je_personenkonto([self.ev_pk, self.m_pk])
        self.assertEqual(salden[self.ev_pk.id]['saldo'], D('-500.00'))
        self.assertEqual(salden[self.m_pk.id]['saldo'], D('-1428.00'))

    def test_mit_saldo_endpunkt(self):
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        resp = self.client.get('/api/v1/personenkonten/mit-saldo/', {'objekt': str(self.objekt.id)})
        self.assertEqual(resp.status_code, 200, resp.content)
        zeilen = {z['id']: z for z in resp.data}
        self.assertEqual(zeilen[str(self.m_pk.id)]['saldo_offen'], -1428.0)
        self.assertEqual(zeilen[str(self.ev_pk.id)]['saldo_offen'], 0.0)


class MieterKontoauszugTest(_Basis):

    def test_zeile_mit_netto_ust_brutto_und_saldo(self):
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        auszug = baue_kontoauszug(self.m_pk)
        self.assertEqual(auszug['saldo_gesamt'], -1428.0)
        zeile, = auszug['positionen']
        self.assertEqual((zeile['id'], zeile['typ'], zeile['opos_nr'], zeile['soll'], zeile['haben']),
                         (str(ss.id), 'sollstellung', ss.opos_nr, 1428.0, None))
        self.assertEqual((zeile['netto'], zeile['ust'], zeile['brutto']), (1200.0, 228.0, 1428.0))
        self.assertEqual((zeile['status'], zeile['storniert'], zeile['hat_detail'], zeile['saldo']),
                         ('offen', False, True, -1428.0))
        self.assertEqual(zeile['buchungstext'], 'Miete 02/2027')
        self.assertEqual(auszug['personenkonto']['kontonummer'], self.m_pk.kontonummer)

    def test_storno_zeile_bleibt_sichtbar_ohne_saldowirkung_und_ohne_pseudo_zahlung(self):
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        neu = legt_miet_sollstellung_an(self.mv, MAERZ, user=self.user)
        storniere_miet_sollstellung(ss, self.user, 'falsch')
        auszug = baue_kontoauszug(self.m_pk)
        self.assertEqual([p['typ'] for p in auszug['positionen']], ['sollstellung', 'sollstellung'])
        feb, maerz = auszug['positionen']
        self.assertTrue(feb['storniert'])
        self.assertEqual((feb['status'], feb['storniert_grund']), ('storniert', 'falsch'))
        self.assertEqual(maerz['id'], str(neu.id))
        self.assertEqual(auszug['saldo_gesamt'], -1428.0)     # nur der Maerz zaehlt
        self.assertEqual(maerz['saldo'], -1428.0)

    def test_teilzahlung_steht_als_zahlungszeile_und_ist_betrag_als_op_spalte(self):
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        erfasse_miet_zahlung(self.m_pk, self.bank, D('428.00'), date(2027, 2, 10), self.user)
        zeile, zahlung = baue_kontoauszug(self.m_pk)['positionen']
        # Sollstellungszeile: haben leer (nicht Teil der Saldorechnung), ist_betrag = OP-Spalte
        self.assertEqual((zeile['typ'], zeile['haben'], zeile['soll'], zeile['status'], zeile['ist_betrag'], zeile['saldo']),
                         ('sollstellung', None, 1428.0, 'teilbezahlt', 428.0, -1428.0))
        self.assertEqual((zahlung['haben'], zahlung['soll'], zahlung['saldo']), (428.0, None, -1000.0))

    def test_endpunkt(self):
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        resp = self.client.get(f'/api/v1/personenkonten/{self.m_pk.id}/kontoauszug/')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data['saldo_gesamt'], -1428.0)
        self.assertEqual(len(resp.data['positionen']), 1)


class MieterDetailTest(_Basis):

    def setUp(self):
        super().setUp()
        self.ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)

    def test_service_liefert_positionen_netto_ust_brutto(self):
        detail = miet_sollstellung_detail(self.m_pk, self.ss.id)
        self.assertEqual((detail['opos_nr'], detail['periode'], detail['buchungsmethode']),
                         (self.ss.opos_nr, '2027-02-01', 'soll'))
        self.assertEqual((detail['summe_netto'], detail['summe_ust'], detail['summe_brutto'], detail['soll_betrag']),
                         (1200.0, 228.0, 1428.0, 1428.0))
        p15, p16 = detail['positionen']
        self.assertEqual((p15['ba'], p15['erloeskonto'], p15['netto'], p15['ust_satz'], p15['ust_betrag'], p15['brutto']),
                         ('MIETE', '41500', 1000.0, 19.0, 190.0, 1190.0))
        self.assertEqual((p16['ba'], p16['erloeskonto'], p16['brutto'], p16['ist_betrag_split']),
                         ('NKVZ', '41600', 238.0, 0.0))

    def test_endpunkt_mieterkonto(self):
        resp = self.client.get(f'/api/v1/personenkonten/{self.m_pk.id}/sollstellung-detail/',
                               {'sollstellung_id': str(self.ss.id)})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data['summe_brutto'], 1428.0)
        self.assertEqual(len(resp.data['positionen']), 2)

    def test_fremde_oder_ungueltige_id_ist_404(self):
        self.assertIsNone(miet_sollstellung_detail(self.ev_pk, self.ss.id))      # Eigentuemerkonto
        self.assertIsNone(miet_sollstellung_detail(self.m_pk, 'keine-uuid'))
        hg = self.hausgeld()
        for ss_id in (str(hg.id), 'keine-uuid'):
            resp = self.client.get(f'/api/v1/personenkonten/{self.m_pk.id}/sollstellung-detail/',
                                   {'sollstellung_id': ss_id})
            self.assertEqual(resp.status_code, 404, resp.content)
        # eine Miet-Sollstellung ist ueber das Eigentuemerkonto nicht abrufbar
        resp = self.client.get(f'/api/v1/personenkonten/{self.ev_pk.id}/sollstellung-detail/',
                               {'sollstellung_id': str(self.ss.id)})
        self.assertEqual(resp.status_code, 404)


class SollstellungenFuerTest(_Basis):

    def test_mieterkonto_liefert_nur_miet_sollstellungen(self):
        self.hausgeld()
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        self.assertEqual(list(sollstellungen_fuer(self.m_pk)), [ss])

    def test_eigentuemerkonto_liefert_nur_hausgeld(self):
        hg = self.hausgeld()
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        qs = sollstellungen_fuer(self.ev_pk)
        self.assertEqual(qs.model, HausgeldSollstellung)
        self.assertEqual(list(qs), [hg])

    def test_hausgeld_querysets_enthalten_keine_mieterzeilen(self):
        self.hausgeld()
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        self.assertEqual(HausgeldSollstellung.objects.filter(objekt=self.objekt).count(), 1)
        self.assertEqual(HausgeldSollstellung.objects.filter(eigentumsverhaeltnis__einheit__objekt=self.objekt).count(), 1)
        resp = self.client.get('/api/v1/hg-sollstellungen/', {'objekt': str(self.objekt.id)})
        self.assertEqual(resp.status_code, 200, resp.content)
        daten = resp.data['results'] if isinstance(resp.data, dict) and 'results' in resp.data else resp.data
        self.assertEqual(len(daten), 1)


class WegRegressionTest(_Basis):
    """F8: Saldo und Kontoauszug des Eigentuemerkontos bleiben exakt wie bisher."""

    def test_eigentuemer_saldo_und_kontoauszug_unveraendert(self):
        self.hausgeld('500.00')
        self.zahlung('300.00')
        s = self.saldo(self.ev_pk)
        self.assertEqual((s['soll'], s['haben'], s['saldo'], s['soll_je_typ']),
                         (D('500.00'), D('300.00'), D('-200.00'), {'hausgeld': D('500.00')}))
        auszug = baue_kontoauszug(self.ev_pk)
        self.assertEqual(auszug['saldo_gesamt'], -200.0)
        self.assertEqual([(p['typ'], p['soll'], p['haben']) for p in auszug['positionen']],
                         [('sollstellung', 500.0, None), ('buchung', None, 300.0)])
        self.assertEqual(set(auszug['positionen'][0]), {
            'id', 'typ', 'opos_nr', 'bu_nr', 'buchungsdatum', 'buchungstext', 'soll', 'haben',
            'hat_detail', 'status', 'ist_betrag', 'storniert', 'storniert_am', 'storniert_grund', 'saldo',
        })   # keine Mieter-Zusatzfelder (netto/ust/brutto)

    def test_miet_sollstellung_im_selben_objekt_veraendert_eigentuemerkonto_nicht(self):
        self.hausgeld('500.00')
        self.zahlung('300.00')
        vorher = (self.saldo(self.ev_pk), baue_kontoauszug(self.ev_pk))
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        storniere_miet_sollstellung(ss, self.user, 'x')
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        self.assertEqual((self.saldo(self.ev_pk), baue_kontoauszug(self.ev_pk)), vorher)

    def test_z2_buchung_mit_miet_sollstellung_zaehlt_nie_als_zahlung(self):
        """Pin des Filters: soll_konto gesetzt + miet_sollstellung gesetzt (Storno-Gegenbuchung) ist keine Zahlung."""
        self.hausgeld('500.00')
        self.zahlung('300.00')
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        Buchung.objects.create(
            objekt=self.objekt, betrag=D('999.00'), soll_konto=self.bank, personenkonto=self.ev_pk,
            buchungsdatum=date(2027, 2, 6), wirtschaftsjahr=self.wj, status='festgeschrieben',
            erstellt_von=self.user, miet_sollstellung=ss,
        )
        self.assertEqual(self.saldo(self.ev_pk)['haben'], D('300.00'))
        self.assertEqual(baue_kontoauszug(self.ev_pk)['saldo_gesamt'], -200.0)
        self.assertEqual(len([p for p in baue_kontoauszug(self.ev_pk)['positionen'] if p['typ'] == 'buchung']), 1)

    def test_hausgeld_kontoauszug_endpunkt_unveraendert(self):
        self.hausgeld('500.00')
        resp = self.client.get(f'/api/v1/personenkonten/{self.ev_pk.id}/kontoauszug/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['saldo_gesamt'], -500.0)


class Stufe1bSperrenBleibenTest(_Basis):
    """Abgang/Saldovortrag/Dialogbuchung auf Mieterkonten bleiben auch mit Sollstellungen gesperrt (400).

    Der Zahlungseingang ist seit Stufe 4a-3 geoeffnet (siehe ``test_zahlungseingang_tilgt_sollstellung``).
    """

    def test_abgang_und_saldovortrag_400(self):
        legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        vorher = Buchung.objects.count()
        for aktion, body in (
            ('abgang', {'bank_sachkonto_id': str(self.bank.id), 'betrag': '100.00',
                        'buchungsdatum': '2027-02-10'}),
            ('saldovortrag', {'stichtag': '2027-01-01', 'richtung': 'soll',
                              'zeilen': [{'ba_nr': '900', 'betrag': '10.00'}]}),
        ):
            resp = self.client.post(f'/api/v1/personenkonten/{self.m_pk.id}/{aktion}/', body, format='json')
            self.assertEqual(resp.status_code, 400, f'{aktion}: {resp.content}')
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_zahlungseingang_tilgt_sollstellung(self):
        ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)
        resp = self.client.post(f'/api/v1/personenkonten/{self.m_pk.id}/zahlungseingang/', {
            'bank_sachkonto_id': str(self.bank.id), 'betrag': '100.00', 'buchungsdatum': '2027-02-10',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        ss.refresh_from_db()
        self.assertEqual(ss.ist_betrag, D('100.00'))

    def test_buchung_api_auf_mieterkonto_400(self):
        resp = self.client.post('/api/v1/buchungen/', {
            'objekt': str(self.objekt.id), 'betrag': '5.00', 'soll_konto': str(self.bank.id),
            'personenkonto': str(self.m_pk.id), 'buchungsdatum': '2027-02-02',
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
