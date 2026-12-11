"""Stufe 4f-1c: REST-API der Mieter-Rücklastschrift-Hinweise (Liste/Filter/Detail, Verwerfen) und camt054-upload-Antwort.

Routen (Praefix /api/v1/):
  GET  miet-ruecklastschrift-hinweise/ , miet-ruecklastschrift-hinweise/<id>/
  POST miet-ruecklastschrift-hinweise/<id>/verwerfen/   (Pflicht: grund; nur aus 'offen'; bucht NICHTS)
  POST kontoumsaetze/camt054-upload/                    (Antwort um miet_hinweise {neu, duplikate} ergänzt)
"""
import uuid
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from apps.buchhaltung.models import CamtImportLog, MietRuecklastschriftHinweis
from apps.buchhaltung.services.camt054_r_code_text import r_code_text
from apps.buchhaltung.tests.miet_lastschrift_hilfen import MAERZ
from apps.buchhaltung.tests.test_miet_ruecklastschrift_hinweis import _Basis, camt054, tx_xml, verarbeite

URL = '/api/v1/miet-ruecklastschrift-hinweise/'
UPLOAD = '/api/v1/kontoumsaetze/camt054-upload/'
IBAN = 'DE02120300000000202051'


class _ApiBasis(_Basis):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def legen_an(self, **tx):
        """Legt per camt.054 einen Hinweis zur Zahlung self.z an (ergebnis eindeutig) und liefert ihn."""
        verarbeite(camt054(tx_xml(self.e2e, chrgs='<Chrgs><Amt Ccy="EUR">4.50</Amt></Chrgs>', **tx)))
        return MietRuecklastschriftHinweis.objects.get(e2e=self.e2e)

    def klon(self, h, n=1):
        """Test-Fabrikation weiterer Hinweise (ohne Zahlung, wegen des Riegels pro Zahlung)."""
        for i in range(n):
            h.pk, h.schluessel, h.miet_zahlung = uuid.uuid4(), f'{i:064d}', None
            h._state.adding = True
            h.save()

    def zustand(self):
        from apps.buchhaltung.tests.test_miet_ruecklastschrift_hinweis import KeinBuchenTest
        return KeinBuchenTest.zustand(self)


class ListeDetailTest(_ApiBasis):

    def test_liste_felder_und_datenschutz(self):
        h = self.legen_an(mndt=self.mandat_ref())
        resp = self.client.get(URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 1)
        d = resp.data[0]
        self.assertEqual(d['id'], str(h.pk))
        self.assertEqual((d['e2e'], d['r_code'], d['r_code_text']), (self.e2e, 'AM04', r_code_text('AM04')))
        self.assertTrue(d['r_code_text'])
        self.assertEqual((d['betrag_original'], d['betrag_buchung'], d['gebuehr']), ('1428.00', '1428.00', '4.50'))
        self.assertEqual((d['buchungsdatum'], d['valutadatum']), ('2027-03-03', '2027-03-03'))
        self.assertEqual((d['ergebnis'], d['ergebnis_anzeige'], d['status'], d['status_anzeige']),
                         ('eindeutig', 'Eindeutig zugeordnet', 'offen', 'Offen'))
        self.assertTrue(d['begruendung'])
        self.assertEqual(d['objekt'], {'id': str(self.objekt.pk), 'bezeichnung': self.objekt.bezeichnung})
        self.assertEqual(d['sollstellung'], {'id': str(self.ss.pk), 'opos_nr': self.ss.opos_nr})
        mz = d['miet_zahlung']
        self.assertEqual(mz['id'], str(self.z.pk))
        self.assertEqual((mz['betrag'], mz['status'], mz['vertragsnummer']),
                         (str(self.z.betrag), 'aktiv', self.mv.vertragsnummer))
        self.assertEqual(mz['mieter_name'], self.mv.mieter.name)
        self.assertTrue(mz['belegnr'].startswith('MZ-'), mz['belegnr'])
        k = d['kandidaten'][0]
        self.assertEqual((k['zahlung_id'], k['belegnr'], k['vertragsnummer'], k['betrag'], k['in_frage']),
                         (str(self.z.pk), mz['belegnr'], self.mv.vertragsnummer, str(self.z.betrag), True))

    def test_iban_maskiert_und_rohdaten_nie_enthalten(self):
        h = self.legen_an()
        self.assertTrue(h.rohdaten)                                   # in der DB vorhanden ...
        for url in (URL, f'{URL}{h.pk}/'):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200)
            text = resp.content.decode()
            d = resp.data[0] if url == URL else resp.data
            self.assertEqual(d['konto_iban_maskiert'], '…2051')
            self.assertNotIn('rohdaten', d)
            self.assertNotIn('konto_iban', d)
            self.assertNotIn(IBAN, text)                              # ... aber nie in der Antwort
            self.assertNotIn('Testmieterin', text)
            self.assertNotIn('<TxDtls>', text)

    def test_detail_und_unbekannte_id(self):
        h = self.legen_an()
        resp = self.client.get(f'{URL}{h.pk}/')
        self.assertEqual((resp.status_code, resp.data['id']), (200, str(h.pk)))
        self.assertEqual(self.client.get(f'{URL}{uuid.uuid4()}/').status_code, 404)

    def test_hinweis_ohne_zahlung_hat_none_statt_zahlung(self):
        ss2 = self.sollstellung(periode=MAERZ)
        verarbeite(camt054(tx_xml(ss2.opos_nr)))
        d = self.client.get(URL).data[0]
        self.assertEqual((d['ergebnis'], d['miet_zahlung'], d['kandidaten']), ('keine_lastschrift', None, []))
        self.assertEqual(d['sollstellung']['opos_nr'], ss2.opos_nr)

    def test_mehrdeutig_kandidaten_nur_sichere_felder(self):
        lauf2, z2 = self.folgeeinzug()
        from apps.buchhaltung.models import MietZahlung
        MietZahlung.objects.filter(pk=self.z.pk).update(status='aktiv')
        verarbeite(camt054(tx_xml(self.e2e), buchungsdatum='2027-03-30'))
        d = self.client.get(URL).data[0]
        self.assertEqual((d['ergebnis'], d['miet_zahlung']), ('mehrdeutig', None))
        self.assertEqual(len(d['kandidaten']), 2)
        for k in d['kandidaten']:
            self.assertEqual(set(k), {'zahlung_id', 'belegnr', 'vertragsnummer', 'betrag', 'status', 'einzugsdatum', 'in_frage'})
            self.assertTrue(k['belegnr'].startswith('MZ-'))

    def test_unbekannter_r_code_hat_leeren_klartext(self):
        self.assertEqual(r_code_text('XX99'), '')
        self.assertEqual(r_code_text(None), '')
        self.assertEqual(r_code_text('am04'), r_code_text('AM04'))
        for code in ('AC01', 'AC04', 'AC06', 'AG01', 'AM04', 'AM05', 'BE05', 'MD01', 'MD06', 'MS02', 'MS03', 'SL01', 'RR01'):
            self.assertTrue(r_code_text(code), code)


class FilterTest(_ApiBasis):

    def test_filter_status_ergebnis_objekt_import_log(self):
        h = self.legen_an()
        ss2 = self.sollstellung(periode=MAERZ)
        log2 = verarbeite(camt054(tx_xml(ss2.opos_nr, ref='TX-K'), ntry_ref='K'))
        h2 = MietRuecklastschriftHinweis.objects.get(e2e=ss2.opos_nr)
        MietRuecklastschriftHinweis.objects.filter(pk=h2.pk).update(status='verworfen', verworfen_grund='Fehlalarm')

        def ids(**params):
            resp = self.client.get(URL, params)
            self.assertEqual(resp.status_code, 200, resp.content)
            return {d['id'] for d in resp.data}

        self.assertEqual(ids(), {str(h.pk), str(h2.pk)})
        self.assertEqual(ids(status='offen'), {str(h.pk)})
        self.assertEqual(ids(status='verworfen'), {str(h2.pk)})
        self.assertEqual(ids(ergebnis='keine_lastschrift'), {str(h2.pk)})
        self.assertEqual(ids(ergebnis='eindeutig'), {str(h.pk)})
        self.assertEqual(ids(objekt=str(self.objekt.pk)), {str(h.pk), str(h2.pk)})
        self.assertEqual(ids(objekt=str(uuid.uuid4())), set())
        self.assertEqual(ids(import_log=str(log2.pk)), {str(h2.pk)})
        self.assertEqual(ids(status='offen', ergebnis='keine_lastschrift'), set())

    def test_ungueltige_filterwerte_400(self):
        for params in ({'status': 'x'}, {'ergebnis': 'x'}, {'objekt': 'x'}, {'import_log': 'x'}):
            resp = self.client.get(URL, params)
            self.assertEqual(resp.status_code, 400, params)
            self.assertIn('error', resp.data)


class VerwerfenTest(_ApiBasis):

    def url(self, h):
        return f'{URL}{h.pk}/verwerfen/'

    def test_verwerfen_mit_grund(self):
        h = self.legen_an()
        resp = self.client.post(self.url(h), {'grund': '  Fehlalarm der Bank  '}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual((resp.data['status'], resp.data['verworfen_grund']), ('verworfen', 'Fehlalarm der Bank'))
        self.assertTrue(resp.data['verworfen_am'])
        self.assertNotIn('rohdaten', resp.data)
        h.refresh_from_db()
        self.assertEqual((h.status, h.verworfen_von, h.verworfen_grund), ('verworfen', self.user, 'Fehlalarm der Bank'))
        self.assertIsNotNone(h.verworfen_am)

    def test_ohne_grund_400_und_unveraendert(self):
        h = self.legen_an()
        for body in ({}, {'grund': ''}, {'grund': '   '}, {'grund': None}, {'grund': 5}):
            resp = self.client.post(self.url(h), body, format='json')
            self.assertEqual(resp.status_code, 400, body)
            self.assertIn('Begründung', resp.data['error'])
        h.refresh_from_db()
        self.assertEqual((h.status, h.verworfen_am, h.verworfen_grund), ('offen', None, ''))

    def test_nur_aus_offen_sonst_409_mit_meldung(self):
        h = self.legen_an()
        self.assertEqual(self.client.post(self.url(h), {'grund': 'a'}, format='json').status_code, 200)
        resp = self.client.post(self.url(h), {'grund': 'b'}, format='json')
        self.assertEqual(resp.status_code, 409)
        self.assertIn('Verworfen', resp.data['error'])
        # Test-Fabrikation; der CheckConstraint (4f-2a, Migration 0074) verlangt bei 'uebernommen' Zeitpunkt und Buchung
        MietRuecklastschriftHinweis.objects.filter(pk=h.pk).update(
            status='uebernommen', uebernommen_am=timezone.now(), ruecklastschrift_buchung=self.z.buchung)
        resp = self.client.post(self.url(h), {'grund': 'c'}, format='json')
        self.assertEqual(resp.status_code, 409)
        self.assertIn('Übernommen', resp.data['error'])
        h.refresh_from_db()
        self.assertEqual((h.status, h.verworfen_grund), ('uebernommen', 'a'))      # nichts überschrieben

    def test_verwerfen_bucht_nichts(self):
        h = self.legen_an()
        ziele = [
            'apps.buchhaltung.services.miet_zahlung_service.ruecklastschrift_miet_zahlung',
            'apps.buchhaltung.services.miet_zahlung_service.belaste_ruecklastschriftgebuehr',
            'apps.buchhaltung.services.miet_zahlung_service.erfasse_miet_zahlung',
            'apps.buchhaltung.services.miet_zahlung_service.storniere_miet_zahlung',
            'apps.buchhaltung.services.ebanking_buchungs_service.verbuche',
            'apps.buchhaltung.services.ebanking_erkennungs_service.fuehre_erkennung_aus',
        ]
        patches = [mock.patch(z) for z in ziele]
        mocks = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        vorher = self.zustand()
        self.assertEqual(self.client.post(self.url(h), {'grund': 'Fehlalarm'}, format='json').status_code, 200)
        self.assertEqual(self.zustand(), vorher)
        for m, name in zip(mocks, ziele):
            self.assertFalse(m.called, name)
        h.refresh_from_db()
        self.assertEqual((h.uebernommen_am, h.uebernommen_von, h.ruecklastschrift_buchung, h.gebuehr_sollstellung),
                         (None, None, None, None))
        self.assertEqual(h.miet_zahlung, self.z)                      # Zuordnung unangetastet

    def test_verworfen_gibt_die_zahlung_fuer_neuen_hinweis_frei(self):
        h = self.legen_an()
        self.client.post(self.url(h), {'grund': 'Fehlalarm'}, format='json')
        verarbeite(camt054(tx_xml(self.e2e, ref='TX-B'), ntry_ref='B'))
        self.assertEqual(MietRuecklastschriftHinweis.objects.exclude(pk=h.pk).get().ergebnis, 'eindeutig')

    def test_get_auf_verwerfen_nicht_erlaubt_und_kein_schreiben_ueber_liste(self):
        h = self.legen_an()
        self.assertEqual(self.client.get(self.url(h)).status_code, 405)
        self.assertEqual(self.client.post(URL, {}, format='json').status_code, 405)
        self.assertEqual(self.client.patch(f'{URL}{h.pk}/', {'status': 'verworfen'}, format='json').status_code, 405)
        self.assertEqual(self.client.delete(f'{URL}{h.pk}/').status_code, 405)


class RechteUndQueriesTest(_ApiBasis):

    def test_anonym_401_oder_403(self):
        h = self.legen_an()
        anonym = APIClient()
        self.assertIn(anonym.get(URL).status_code, (401, 403))
        self.assertIn(anonym.get(f'{URL}{h.pk}/').status_code, (401, 403))
        self.assertIn(anonym.post(f'{URL}{h.pk}/verwerfen/', {'grund': 'x'}, format='json').status_code, (401, 403))
        h.refresh_from_db()
        self.assertEqual(h.status, 'offen')

    def _queries(self, url):
        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        return len(ctx)

    def test_query_zahl_konstant(self):
        h = self.legen_an()
        eins = self._queries(URL)
        self.klon(MietRuecklastschriftHinweis.objects.get(pk=h.pk), n=8)
        self.assertEqual(MietRuecklastschriftHinweis.objects.count(), 9)
        self.assertEqual(self._queries(URL), eins)
        self.assertEqual(len(self.client.get(URL).data), 9)

    def test_query_zahl_konstant_mit_mehreren_kandidaten(self):
        lauf2, z2 = self.folgeeinzug()
        from apps.buchhaltung.models import MietZahlung
        MietZahlung.objects.filter(pk=self.z.pk).update(status='aktiv')
        verarbeite(camt054(tx_xml(self.e2e), buchungsdatum='2027-03-30'))
        h = MietRuecklastschriftHinweis.objects.get()
        eins = self._queries(URL)
        self.klon(h, n=5)
        self.assertEqual(self._queries(URL), eins)


class UploadAntwortTest(_ApiBasis):

    def post(self, xml):
        datei = SimpleUploadedFile('r.xml', xml.encode('utf-8'), content_type='text/xml')
        return self.client.post(UPLOAD, {'datei': datei}, format='multipart')

    def test_antwort_enthaelt_miet_hinweise_neu_und_duplikate(self):
        xml = camt054(tx_xml(self.e2e))
        r1 = self.post(xml)
        self.assertEqual(r1.status_code, 201, r1.content)
        self.assertEqual(r1.data['miet_hinweise'], {'neu': 1, 'duplikate': 0})
        self.assertEqual(r1.data['status'], 'miet_hinweise')
        self.assertEqual({'id', 'typ', 'status', 'notiz', 'datei', 'miet_hinweise'}, set(r1.data))
        r2 = self.post(xml)
        self.assertEqual(r2.data['miet_hinweise'], {'neu': 0, 'duplikate': 1})
        self.assertEqual(MietRuecklastschriftHinweis.objects.count(), 1)

    def test_datei_ohne_mieter_treffer_meldet_null(self):
        r = self.post(camt054(tx_xml('UNBEKANNT')))
        self.assertEqual(r.status_code, 201)
        self.assertEqual((r.data['status'], r.data['miet_hinweise']), ('pending_mahnwesen_spec', {'neu': 0, 'duplikate': 0}))
        self.assertEqual(MietRuecklastschriftHinweis.objects.count(), 0)

    def test_kaputte_datei_bleibt_pending_ohne_fehler(self):
        r = self.post('<kaputt')
        self.assertEqual(r.status_code, 201)
        self.assertEqual((r.data['status'], r.data['miet_hinweise']), ('pending_mahnwesen_spec', {'neu': 0, 'duplikate': 0}))

    def test_ohne_datei_400(self):
        self.assertEqual(self.client.post(UPLOAD, {}, format='multipart').status_code, 400)


class VorschauHinweisTest(_ApiBasis):
    """camt-vorschau meldet camt.054 ohne zu speichern; der Hinweistext behauptet keine Speicherung mehr."""
    VORSCHAU = '/api/v1/kontoumsaetze/camt-vorschau/'

    def test_camt054_hinweistext_passt_zum_neuen_ablauf_und_nichts_wird_gespeichert(self):
        xml = camt054(tx_xml(self.e2e))
        datei = SimpleUploadedFile('r.xml', xml.encode('utf-8'), content_type='text/xml')
        vorher = (CamtImportLog.objects.count(), MietRuecklastschriftHinweis.objects.count())
        r = self.client.post(self.VORSCHAU, {'objekt': str(self.objekt.pk), 'datei': datei}, format='multipart')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data['camt_typ'], 'camt054')
        self.assertEqual(r.data['transaktionen'], [])
        self.assertNotIn('sicher gespeichert', r.data['hinweis'])
        self.assertIn('camt054-upload', r.data['hinweis'])
        self.assertIn('nichts gebucht', r.data['hinweis'])
        self.assertEqual(vorher, (CamtImportLog.objects.count(), MietRuecklastschriftHinweis.objects.count()))

    def test_kaputte_xml_wird_von_der_vorschau_mit_400_abgelehnt(self):
        datei = SimpleUploadedFile('k.xml', b'<kaputt', content_type='text/xml')
        r = self.client.post(self.VORSCHAU, {'objekt': str(self.objekt.pk), 'datei': datei}, format='multipart')
        self.assertEqual(r.status_code, 400)
