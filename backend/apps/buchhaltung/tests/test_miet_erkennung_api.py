"""Stufe 4b-2: API/Serializer der Mieter-Erkennung (E-Banking-Liste) - reine Lesesicht, kein Schreiben.

Abgedeckt: neue Felder (eindeutig / mehrdeutig / ls_einzel / ohne Treffer), Eigentuemer-Umsatz ohne Mieterfelder,
Filter ``mieter_vorschlag=1``, Verbuchen des vorgeschlagenen und eines anderen Mieterkontos ueber den
Debitor-Weg (MietZahlung quelle 'ebanking', keine BankMatchRegel), Berechtigungen, Fehlerisolation der
Tilgungsvorschau und Query-Anzahl der Liste (nicht proportional zur Zeilenzahl).
"""
from datetime import date
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.buchhaltung.models import BankMatchRegel, Buchung, Kontoumsatz, MietZahlung
from apps.buchhaltung.tests import test_miet_erkennung as basis
from apps.buchhaltung.tests.miet_basis import lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_lastschrift_hilfen import D, MANDAT_IBAN

EBANKING = '/api/v1/e-banking/bank-buchungen/'
NEUE_FELDER = {'erkannt_personenkonto', 'erkannt_personenkonto_detail', 'mieter_alternativen',
               'mieter_tilgungsvorschau'}
VORSCHAU = 'apps.buchhaltung.services.miet_zahlung_service.tilgungsvorschau'


class ApiBasis(basis.ErkennungsBasis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def liste(self, **params):
        params.setdefault('objekt', str(self.objekt.id))
        resp = self.client.get(EBANKING, params)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def eintrag(self, ku, **params):
        zeilen = [z for z in self.liste(**params) if z['id'] == str(ku.pk)]
        self.assertEqual(len(zeilen), 1)
        return zeilen[0]

    def verbuche(self, ku, mv=None):
        return self.client.post(f'{EBANKING}{ku.pk}/verbuchen/', {
            'buchungs_typ': 'debitor', 'personenkonto_id': str((mv or self.mv).personenkonto.id),
        }, format='json')

    def eindeutiger_umsatz(self):
        ss = self.sollstellung()
        return ss, self.erkenne(vz=f'Miete Februar {ss.opos_nr}')

    def mehrdeutiger_umsatz(self):
        mv2 = self.vertrag_gleicher_mieter()
        self.sollstellung()
        self.sollstellung(mv=mv2)
        return mv2, self.erkenne(betrag='99.00', iban=basis.P_IBAN)


# ---------------------------------------------------------------------------
# Felder
# ---------------------------------------------------------------------------

class FelderTest(ApiBasis):

    def test_eindeutig_detail_alternativen_und_vorschau(self):
        ss, ku = self.eindeutiger_umsatz()
        z = self.eintrag(ku)
        pk = self.mv.personenkonto
        self.assertEqual(z['erkannt_personenkonto'], str(pk.id))
        self.assertEqual(z['erkennungs_quelle'], 'miet_referenz')
        self.assertEqual(z['erkannt_personenkonto_detail'], {
            'personenkonto_id': str(pk.id), 'kontonummer': pk.kontonummer, 'mietvertrag_id': str(self.mv.id),
            'mieter': self.mv.mieter.name, 'vertragsnummer': self.mv.vertragsnummer,
            'einheit_nr': self.mv.einheit.einheit_nr, 'vertragsstatus': 'aktiv',
            'vertragsstatus_anzeige': 'Aktiv', 'saldo': '-1428.00',
        })
        alt = z['mieter_alternativen']
        self.assertEqual([a['personenkonto_id'] for a in alt], [str(pk.id)])
        self.assertEqual(alt[0]['mieter'], self.mv.mieter.name)
        self.assertEqual(alt[0]['vertragsnummer'], self.mv.vertragsnummer)
        self.assertEqual(alt[0]['einheit_nr'], self.mv.einheit.einheit_nr)
        self.assertEqual(alt[0]['konfidenz'], '0.95')
        self.assertIn('opos_nr', alt[0]['signale'])
        v = z['mieter_tilgungsvorschau']
        self.assertEqual((v['personenkonto_id'], v['betrag'], v['guthaben'], v['hinweise']),
                         (str(pk.id), '1428.00', '0.00', []))
        self.assertEqual(len(v['zeilen']), 1)
        self.assertEqual(v['zeilen'][0], {
            'sollstellung_id': str(ss.id), 'opos_nr': ss.opos_nr, 'typ': ss.typ, 'periode': '2027-02-01',
            'faellig_am': '2027-02-01', 'rest': '1428.00', 'vorgesehen': '1428.00',
            'im_verwendungszweck_genannt': True,
        })

    def test_saldo_kommt_aus_dem_personenkonto_service(self):
        from apps.konten.services.personenkonto_service import saldi_je_personenkonto
        _, ku = self.eindeutiger_umsatz()
        pk = self.mv.personenkonto
        erwartet = saldi_je_personenkonto([pk])[pk.id]['saldo']
        self.assertEqual(D(self.eintrag(ku)['erkannt_personenkonto_detail']['saldo']), erwartet)

    def test_mehrdeutig_alternativen_erste_ist_erkannt_und_vorschau_vorhanden(self):
        mv2, ku = self.mehrdeutiger_umsatz()
        z = self.eintrag(ku)
        self.assertEqual(z['erkennungs_quelle'], 'miet_mehrdeutig')
        alt = z['mieter_alternativen']
        self.assertEqual({a['vertragsnummer'] for a in alt}, {self.mv.vertragsnummer, mv2.vertragsnummer})
        self.assertEqual(z['erkannt_personenkonto'], alt[0]['personenkonto_id'])
        self.assertTrue(all(D(a['konfidenz']) < D('1.00') for a in alt))
        self.assertEqual(z['erkannt_personenkonto_detail']['personenkonto_id'], alt[0]['personenkonto_id'])
        self.assertIsNotNone(z['mieter_tilgungsvorschau'])
        self.assertEqual(z['mieter_tilgungsvorschau']['personenkonto_id'], alt[0]['personenkonto_id'])
        # 99 EUR auf eine Miete von 1428 -> Teilzahlung, kein Guthaben
        self.assertEqual(z['mieter_tilgungsvorschau']['zeilen'][0]['vorgesehen'], '99.00')

    def test_ls_einzel_ohne_konto_aber_mit_gegenkonto_13650(self):
        ss = self.sollstellung()
        self.lauf()
        ku = self.erkenne(iban=MANDAT_IBAN, e2e=ss.opos_nr, datum=date(2027, 3, 20))
        z = self.eintrag(ku)
        self.assertEqual(z['erkennungs_quelle'], 'miet_ls_einzel')
        self.assertIsNone(z['erkannt_personenkonto'])
        self.assertIsNone(z['erkannt_personenkonto_detail'])
        self.assertIsNone(z['mieter_tilgungsvorschau'])
        self.assertEqual(z['erkannt_gegenkonto'], str(self.konto_13650.id))
        self.assertIsInstance(z['mieter_alternativen'], list)

    def test_ohne_treffer_alles_leer(self):
        ku = self.erkenne(betrag='5.00', iban=basis.FREMD_IBAN)
        z = self.eintrag(ku)
        self.assertEqual(z['status'], 'unklar')
        self.assertIsNone(z['erkannt_personenkonto'])
        self.assertIsNone(z['erkannt_personenkonto_detail'])
        self.assertEqual(z['mieter_alternativen'], [])
        self.assertIsNone(z['mieter_tilgungsvorschau'])

    def test_eigentuemer_umsatz_unveraendert_und_ohne_mieterfelder(self):
        konto = self.bank_konto
        ku = self.ku(betrag='250.00', iban=basis.FREMD_IBAN)
        Kontoumsatz.objects.filter(pk=ku.pk).update(
            status='vorschlag', erkennungs_quelle='iban_ev', erkennungs_konfidenz=D('0.80'),
            erkennungs_begruendung='IBAN-Match', erkannt_gegenkonto=konto,
        )
        z = self.eintrag(ku)
        self.assertIsNone(z['erkannt_personenkonto'])
        self.assertIsNone(z['erkannt_personenkonto_detail'])
        self.assertEqual(z['mieter_alternativen'], [])
        self.assertIsNone(z['mieter_tilgungsvorschau'])
        # bestehende Felder unveraendert
        self.assertEqual((z['status'], z['erkennungs_quelle'], z['erkennungs_konfidenz'], z['erkannt_gegenkonto']),
                         ('vorschlag', 'iban_ev', '0.80', str(konto.id)))
        self.assertEqual(z['erkannt_gegenkonto_detail']['kontonummer'], konto.kontonummer)
        self.assertEqual(z['erkennungs_log'], [])
        for feld in ('erkannt_kreditor', 'erkannt_eigentumsverhaeltnis', 'buchung', 'match_regel'):
            self.assertIn(feld, z)

    def test_vorschau_nur_fuer_offene_umsaetze(self):
        _, ku = self.eindeutiger_umsatz()
        self.assertEqual(self.verbuche(ku).status_code, 200)
        z = self.eintrag(ku)
        self.assertEqual(z['status'], 'verbucht')
        self.assertIsNone(z['mieter_tilgungsvorschau'])

    def test_fehler_in_der_vorschau_ergibt_none_und_liste_bleibt_200(self):
        _, ku = self.eindeutiger_umsatz()
        with mock.patch(VORSCHAU, side_effect=RuntimeError('kaputt')):
            z = self.eintrag(ku)
        self.assertIsNone(z['mieter_tilgungsvorschau'])
        self.assertEqual(z['erkannt_personenkonto'], str(self.mv.personenkonto.id))
        self.assertIsNotNone(z['erkannt_personenkonto_detail'])

    def test_alternativen_nur_gleiches_objekt_und_defekte_eintraege_entfallen(self):
        _, ku = self.eindeutiger_umsatz()
        fremd = lege_objekt('990496')
        lege_wj(fremd)
        fremder_mv = self.neuer_vertrag(objekt=fremd)
        log = ku.erkennungs_logs.get(stufe_erreicht='1m')
        log.details_json['alternativen'] += [
            {'personenkonto_id': str(fremder_mv.personenkonto.id), 'vertragsnummer': 'X', 'konfidenz': '0.50',
             'signale': []},
            {'personenkonto_id': 'kein-uuid', 'vertragsnummer': 'Y', 'konfidenz': '0.50', 'signale': []},
            'muell',
        ]
        log.save()
        alt = self.eintrag(ku)['mieter_alternativen']
        self.assertEqual([a['personenkonto_id'] for a in alt], [str(self.mv.personenkonto.id)])

    def test_neuestes_1m_log_zaehlt(self):
        _, ku = self.eindeutiger_umsatz()
        ku = self.erkenne_nochmal(ku)
        z = self.eintrag(ku)
        self.assertEqual(len(z['mieter_alternativen']), 1)

    def erkenne_nochmal(self, ku):
        from apps.buchhaltung.services.ebanking_erkennungs_service import fuehre_erkennung_aus
        return fuehre_erkennung_aus(ku)

    def test_detail_endpunkt_liefert_dieselben_felder(self):
        _, ku = self.eindeutiger_umsatz()
        resp = self.client.get(f'{EBANKING}{ku.pk}/')
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertTrue(NEUE_FELDER <= set(d))
        self.assertEqual(d['erkannt_personenkonto'], str(self.mv.personenkonto.id))
        self.assertIsNotNone(d['mieter_tilgungsvorschau'])

    def test_erkannt_personenkonto_ist_per_patch_nicht_schreibbar(self):
        _, ku = self.eindeutiger_umsatz()
        mv2 = self.vertrag_gleicher_mieter()
        resp = self.client.patch(f'{EBANKING}{ku.pk}/', {'erkannt_personenkonto': str(mv2.personenkonto.id)},
                                 format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        ku.refresh_from_db()
        self.assertEqual(ku.erkannt_personenkonto, self.mv.personenkonto)


# ---------------------------------------------------------------------------
# Filter
# ---------------------------------------------------------------------------

class FilterTest(ApiBasis):

    def test_mieter_vorschlag_nur_offene_mit_vorgeschlagenem_konto(self):
        ss, ku_ok = self.eindeutiger_umsatz()
        mv2 = self.vertrag_gleicher_mieter(kalt='300.00', nk='50.00')
        ss2 = self.sollstellung(mv=mv2)
        ku_verbucht = self.erkenne(betrag='357.00', vz=f'Miete {ss2.opos_nr}')
        Kontoumsatz.objects.filter(pk=ku_verbucht.pk).update(status='verbucht')
        ku_unklar = self.erkenne(betrag='5.00', iban=basis.FREMD_IBAN)
        eigentuemer = self.ku(betrag='10.00')
        Kontoumsatz.objects.filter(pk=eigentuemer.pk).update(status='vorschlag', erkennungs_quelle='iban_ev')

        alle = {z['id'] for z in self.liste()}
        self.assertEqual(alle, {str(k.pk) for k in (ku_ok, ku_verbucht, ku_unklar, eigentuemer)})
        gefiltert = [z['id'] for z in self.liste(mieter_vorschlag='1')]
        self.assertEqual(gefiltert, [str(ku_ok.pk)])

    def test_filter_ohne_parameter_oder_mit_0_filtert_nicht(self):
        _, ku = self.eindeutiger_umsatz()
        ohne = self.erkenne(betrag='5.00', iban=basis.FREMD_IBAN)
        for wert in ('0', ''):
            self.assertEqual({z['id'] for z in self.liste(mieter_vorschlag=wert)}, {str(ku.pk), str(ohne.pk)})

    def test_filter_kombinierbar_mit_status(self):
        _, ku = self.eindeutiger_umsatz()
        self.assertEqual([z['id'] for z in self.liste(mieter_vorschlag='1', status='vorschlag')], [str(ku.pk)])
        self.assertEqual(self.liste(mieter_vorschlag='1', status='unklar'), [])


# ---------------------------------------------------------------------------
# Verbuchen (bestehender Debitor-Weg, unveraendert)
# ---------------------------------------------------------------------------

class VerbuchenTest(ApiBasis):

    def keine_regel_entstanden(self, ku):
        self.assertEqual(BankMatchRegel.objects.count(), 0)
        ku.refresh_from_db()
        self.assertIsNone(ku.match_regel)

    def test_bestaetigen_des_vorschlags_legt_mietzahlung_ebanking_an(self):
        ss, ku = self.eindeutiger_umsatz()
        vorschlag = ku.erkannt_personenkonto
        resp = self.verbuche(ku)
        self.assertEqual(resp.status_code, 200, resp.content)
        z = MietZahlung.objects.get(kontoumsatz=ku)
        self.assertEqual((z.quelle, z.personenkonto, z.betrag), ('ebanking', vorschlag, D('1428.00')))
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id), ('verbucht', z.buchung_id))
        self.assertEqual(ku.erkannt_personenkonto, vorschlag)
        self.keine_regel_entstanden(ku)
        d = resp.json()
        self.assertEqual(d['erkannt_personenkonto'], str(vorschlag.id))
        self.assertIsNone(d['mieter_tilgungsvorschau'])

    def test_anderes_mieterkonto_waehlen_bucht_dorthin_und_lernt_nichts(self):
        mv2, ku = self.mehrdeutiger_umsatz()
        vorschlag = ku.erkannt_personenkonto
        anderes = mv2 if vorschlag == self.mv.personenkonto else self.mv
        anderes_konto = anderes.personenkonto
        resp = self.verbuche(ku, mv=anderes)
        self.assertEqual(resp.status_code, 200, resp.content)
        z = MietZahlung.objects.get(kontoumsatz=ku)
        self.assertEqual((z.quelle, z.personenkonto), ('ebanking', anderes_konto))
        self.assertNotEqual(z.personenkonto, ku.erkannt_personenkonto)     # Abweichung nachvollziehbar
        self.assertEqual(MietZahlung.objects.count(), 1)
        self.keine_regel_entstanden(ku)

    def test_bestehende_regel_wird_nicht_veraendert(self):
        _, ku = self.eindeutiger_umsatz()
        regeln = list(BankMatchRegel.objects.values_list('pk', 'trefferzahl'))
        self.assertEqual(self.verbuche(ku).status_code, 200)
        self.assertEqual(list(BankMatchRegel.objects.values_list('pk', 'trefferzahl')), regeln)

    def test_erkennung_und_liste_buchen_nie(self):
        _, ku = self.eindeutiger_umsatz()
        buchungen = Buchung.objects.count()
        self.liste()
        self.client.get(f'{EBANKING}{ku.pk}/')
        self.assertEqual((Buchung.objects.count(), MietZahlung.objects.count()), (buchungen, 0))
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'vorschlag')


# ---------------------------------------------------------------------------
# Berechtigungen
# ---------------------------------------------------------------------------

class BerechtigungTest(ApiBasis):

    def test_ohne_login_abgewiesen(self):
        _, ku = self.eindeutiger_umsatz()
        anonym = APIClient()
        self.assertIn(anonym.get(EBANKING).status_code, (401, 403))
        self.assertIn(anonym.get(f'{EBANKING}{ku.pk}/').status_code, (401, 403))
        resp = anonym.post(f'{EBANKING}{ku.pk}/verbuchen/', {'buchungs_typ': 'debitor'}, format='json')
        self.assertIn(resp.status_code, (401, 403))
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_angemeldeter_benutzer_wie_bei_bestehenden_endpunkten(self):
        self.eindeutiger_umsatz()
        self.assertEqual(self.client.get(EBANKING).status_code, 200)


# ---------------------------------------------------------------------------
# Performance
# ---------------------------------------------------------------------------

class QueryAnzahlTest(ApiBasis):

    def _zaehle(self):
        with CaptureQueriesContext(connection) as ctx:
            self.liste()
        return len(ctx)

    def _weiterer_umsatz(self):
        mv = self.neuer_vertrag()
        ss = self.sollstellung(mv=mv)
        return self.erkenne(vz=f'Miete {ss.opos_nr}')

    def test_query_anzahl_unabhaengig_von_der_zeilenzahl(self):
        # Basis: je ein eindeutiger, mehrdeutiger und ungeklaerter Umsatz (alle Abfragearten kommen vor)
        self.eindeutiger_umsatz()
        self.sollstellung(mv=self.vertrag_gleicher_mieter())      # self.mv hat die Februar-Sollstellung schon
        self.erkenne(betrag='99.00', iban=basis.P_IBAN)           # mehrdeutig (zwei Vertraege derselben Person)
        self.erkenne(betrag='5.00', iban=basis.FREMD_IBAN)
        wenige = self._zaehle()
        zeilen_wenige = len(self.liste())
        for _ in range(6):
            self._weiterer_umsatz()
        self.erkenne(betrag='98.00', iban=basis.P_IBAN)
        self.erkenne(betrag='4.00', iban=basis.FREMD_IBAN)
        viele = self._zaehle()
        self.assertEqual((zeilen_wenige, len(self.liste())), (3, 11))
        self.assertEqual(viele, wenige, f'{wenige} Abfragen bei 3 Zeilen, {viele} bei 11 Zeilen')

    def test_umsaetze_ohne_mieter_vorschlag_loesen_keine_mieter_abfragen_aus(self):
        self.erkenne(betrag='5.00', iban=basis.FREMD_IBAN)
        eine = self._zaehle()
        for i in range(4):
            self.erkenne(betrag=f'{6 + i}.00', iban=basis.FREMD_IBAN)
        self.assertEqual(self._zaehle(), eine)
