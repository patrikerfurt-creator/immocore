"""Stufe 5a-1: REST der USt-Voranmeldungs-Auswertung (nur lesend).

Routen (Praefix /api/v1/):
  GET ust-voranmeldungen/auswertung/?objekt=<id>[&objekt=<id>…]&von=&bis=
  GET ust-voranmeldungen/auswertung-export/   (CSV, UTF-8 mit BOM)
"""
import csv
import io
from datetime import date
from decimal import Decimal

from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, MietSollstellung, MietZahlung, MietZahlungZuordnung
from apps.buchhaltung.tests.miet_basis import D, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import FEB, Z1, ZahlungsBasis

URL = '/api/v1/ust-voranmeldungen/auswertung/'
EXPORT = '/api/v1/ust-voranmeldungen/auswertung-export/'


class _Api(ZahlungsBasis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def get(self, url=URL, objekte=None, von='2027-02-01', bis='2027-02-28', **extra):
        objekte = [self.objekt] if objekte is None else objekte
        q = [('objekt', str(o.id)) for o in objekte]
        if von is not None:
            q.append(('von', von))
        if bis is not None:
            q.append(('bis', bis))
        q += list(extra.items())
        return self.client.get(url, q)

    @staticmethod
    def kz(daten, kz, art='kennzahl'):
        return [z for z in daten['zeilen'] if z['kz'] == kz and z['art'] == art][0]


class AuswertungApiTest(_Api):

    def test_auswertung_json_betraege_als_text(self):
        self.sollstellung(FEB)
        resp = self.get()
        self.assertEqual(resp.status_code, 200, resp.content)
        daten = resp.json()
        kz81 = self.kz(daten, '81')
        self.assertEqual((kz81['bemessungsgrundlage'], kz81['bemessungsgrundlage_exakt'], kz81['steuer']),
                         ('1200.00', '1200.00', '228.00'))
        self.assertEqual((daten['von'], daten['bis'], daten['zeitraum_art']), ('2027-02-01', '2027-02-28', 'monat'))
        self.assertEqual(daten['nachmeldungen'], [])
        self.assertEqual({a['nummer'] for a in daten['abstimmungen']}, {1, 2, 3, 4, 5, 7})
        self.assertEqual({a['status'] for a in daten['abstimmungen']}, {'ok'})
        self.assertEqual(daten['frist'], '2027-03-10')
        self.assertEqual(daten['objekte'][0]['id'], str(self.objekt.id))
        self.assertIn('ist', daten['j2'])
        self.assertTrue(daten['hinweise'] and daten['offene_fragen'])

    def test_mehrere_objekte_summe(self):
        zweit = lege_objekt('990403', pflichtig=True, versteuerung='soll')
        lege_wj(zweit)
        self.sollstellung(FEB)
        resp = self.get(objekte=[self.objekt, zweit])
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.json()['objekte']), 2)
        self.assertEqual(self.kz(resp.json(), '81')['steuer'], '228.00')

    # --- 400 ---------------------------------------------------------------------------------
    def test_t13_fehler_400(self):
        faelle = {
            'kein_objekt': dict(objekte=[]),
            'von_fehlt': dict(von=None),
            'bis_fehlt': dict(bis=None),
            'datum_ungueltig': dict(von='01.02.2027'),
            'kein_monatserster': dict(von='2027-02-02'),
            'kein_monatsletzter': dict(bis='2027-02-27'),
            'zwei_monate': dict(bis='2027-03-31'),
            'jahreswechsel': dict(von='2027-12-01', bis='2028-01-31'),
            'kein_quartal': dict(von='2027-02-01', bis='2027-04-30'),
        }
        for name, kw in faelle.items():
            with self.subTest(name):
                for url in (URL, EXPORT):
                    resp = self.get(url, **kw)
                    self.assertEqual(resp.status_code, 400, (name, resp.content))
                    self.assertIn('error', resp.json())

    def test_objekt_ungueltig_oder_unbekannt_400(self):
        self.assertEqual(self.client.get(URL, {'objekt': 'abc', 'von': '2027-02-01', 'bis': '2027-02-28'}).status_code, 400)
        import uuid
        resp = self.client.get(URL, {'objekt': str(uuid.uuid4()), 'von': '2027-02-01', 'bis': '2027-02-28'})
        self.assertEqual((resp.status_code, resp.json()['error']), (400, 'Objekt nicht gefunden.'))

    def test_fachfehler_meldung_im_body(self):
        resp = self.get(bis='2027-03-31')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Kalendermonat oder ein Kalenderquartal', resp.json()['error'])

    # --- Authentifizierung -------------------------------------------------------------------
    def test_t13_unauthentifiziert(self):
        client = APIClient()
        for url in (URL, EXPORT):
            resp = client.get(url, {'objekt': str(self.objekt.id), 'von': '2027-02-01', 'bis': '2027-02-28'})
            self.assertIn(resp.status_code, (401, 403))

    def test_nur_lesen_post_nicht_erlaubt(self):
        for url in (URL, EXPORT):
            self.assertEqual(self.client.post(url, {}, format='json').status_code, 405)
            self.assertEqual(self.client.delete(url).status_code, 405)


class ExportApiTest(_Api):

    def test_t13_csv_format(self):
        self.sollstellung(FEB)
        resp = self.get(EXPORT)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'text/csv; charset=utf-8-sig')
        self.assertIn('ust-voranmeldung-2027-02-01-2027-02-28.csv', resp['Content-Disposition'])
        roh = resp.content
        self.assertTrue(roh.startswith(b'\xef\xbb\xbf'))                          # UTF-8-BOM
        zeilen = list(csv.reader(io.StringIO(roh.decode('utf-8-sig')), delimiter=';'))
        self.assertEqual(zeilen[0], ['Kz', 'Bezeichnung', 'Bemessungsgrundlage', 'Steuer', 'Quelle'])
        self.assertTrue(all(len(z) == 5 for z in zeilen))
        kz81 = [z for z in zeilen if z[0] == '81'][0]
        self.assertEqual((kz81[2], kz81[3]), ('1200,00', '228,00'))               # Dezimalkomma
        kennungen = {z[0].split(' ')[0] for z in zeilen}
        self.assertTrue({'Hinweis', 'Abstimmung', 'Zeitraum', 'J2'} <= kennungen)
        self.assertIn('Beitrag des Objekts', roh.decode('utf-8-sig'))             # Umlaute/Text unversehrt lesbar
        self.assertIn('Rücklastschriftgebühr', roh.decode('utf-8-sig'))


class WegUndLesendTest(_Api):

    def weg_mit_buchung(self):
        """WEG-Objekt mit einer (hausgeldartigen) Buchung auf einem 1776-Konto im Zeitraum."""
        from apps.konten.models import Konto
        weg = lege_objekt('990402', typ='WEG', pflichtig=False)
        wj = lege_wj(weg)
        Buchung.objects.create(
            objekt=weg, betrag=D('99.00'), soll_konto=Konto.objects.get(wirtschaftsjahr=wj, kontonummer='41500'),
            haben_konto=Konto.objects.get(wirtschaftsjahr=wj, kontonummer='1776'), buchungsdatum=date(2027, 2, 10),
            wirtschaftsjahr=wj, status='festgeschrieben', steuer_kz='ust_pflichtig', ust_satz=D('19.00'),
        )
        return weg

    def test_t14_weg_objekt_400_und_kein_zugriff(self):
        weg = self.weg_mit_buchung()
        for url in (URL, EXPORT):
            resp = self.get(url, objekte=[weg])
            self.assertEqual(resp.status_code, 400)
            self.assertIn('WEG', resp.json()['error'])
            self.assertNotIn('99.00', resp.content.decode())
            gemischt = self.get(url, objekte=[self.objekt, weg])
            self.assertEqual(gemischt.status_code, 400)

    def test_t14_weg_buchung_fliesst_nie_in_zh_auswertung(self):
        self.weg_mit_buchung()
        self.sollstellung(FEB)
        daten = self.get().json()
        self.assertEqual(self.kz(daten, '81')['steuer'], '228.00')
        self.assertEqual(self.kz(daten, '83', 'beitrag')['steuer'], '228.00')
        self.assertEqual({a['status'] for a in daten['abstimmungen']}, {'ok'})

    def zaehler(self):
        return (Buchung.objects.count(), MietSollstellung.objects.count(), MietZahlung.objects.count(),
                MietZahlungZuordnung.objects.count())

    def test_t14_auswertung_aendert_nichts(self):
        self.sollstellung(FEB)
        self.zahle('500.00', Z1)
        vorher = self.zaehler()
        for url in (URL, EXPORT):
            self.assertEqual(self.get(url).status_code, 200)
        self.assertEqual(self.get(bis='2027-03-31').status_code, 400)
        self.assertEqual(vorher, self.zaehler())
        ss = MietSollstellung.objects.get()
        self.assertEqual((ss.ist_betrag, ss.status_cached), (D('500.00'), 'teilbezahlt'))

    def test_wert_ist_decimal_exakt(self):
        self.sollstellung(FEB)
        self.assertEqual(Decimal(self.kz(self.get().json(), '81')['steuer']), D('228.00'))
