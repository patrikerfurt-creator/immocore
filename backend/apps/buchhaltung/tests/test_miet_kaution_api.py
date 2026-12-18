"""Stufe 4f-8a: REST /api/v1/miet-kautionen/ und E-Banking-Zweig buchungs_typ='mietkaution'.

Schalter AUS: alle schreibenden Endpunkte 409, lesende (inkl. Vorschauen) 200. Schalter EIN: Happy Path, Hash 409, Pflichtbestaetigung,
CSV (UTF-8 mit BOM, Semikolon, Dezimalkomma).
"""
from unittest import mock

from apps.buchhaltung.models import BankMatchRegel, Buchung, Kontoumsatz, MietKaution, MietKautionBewegung
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_kaution_hilfen import FEB, JAN, MAERZ, KautionBasis, KautionSchalterAusBasis

URL = '/api/v1/miet-kautionen/'
EB = '/api/v1/e-banking/bank-buchungen/'


def eingang_body(**kw):
    body = {'betrag': '1000.00', 'datum': '2027-02-01', 'ohne_kontoumsatz_grund': 'Barzahlung quittiert'}
    body.update(kw)
    return body


class SchalterAusApiTest(KautionSchalterAusBasis):

    def setUp(self):
        super().setUp()
        with mock.patch.object(ks, 'pruefe_schalter'):
            self.k = self.neue_kaution('3000.00')
            self.bew = self.eingang(self.k, '1000.00', FEB)
        self.bank = self.bank_konto

    def test_schreibende_endpunkte_409_nichts_geschrieben(self):
        n = self.zustand()
        mv2 = self.neuer_vertrag()
        aufrufe = [
            ('post', URL, {'mietvertrag': str(mv2.pk), 'soll_betrag': '1000.00'}),
            ('patch', f'{URL}{self.k.pk}/', {'wohnraum': True}),
            ('post', f'{URL}{self.k.pk}/raten/', {'raten': []}),
            ('post', f'{URL}{self.k.pk}/eingang/', eingang_body(bank_sachkonto=str(self.bank.pk))),
            ('post', f'{URL}{self.k.pk}/eroeffnung/', {'betrag': '10.00', 'stichtag': '2027-01-01', 'vorschau_hash': 'x', 'bestaetigt': True}),
            ('post', f'{URL}{self.k.pk}/stornieren/', {'bewegung': str(self.bew.pk), 'grund': 'x'}),
        ]
        for methode, pfad, body in aufrufe:
            resp = getattr(self.client, methode)(pfad, body, format='json')
            self.assertEqual(resp.status_code, 409, (methode, pfad, resp.content))
            self.assertIn('MIET_KAUTION_AKTIV', resp.json()['error'])
        self.assertEqual(self.zustand(), n)

    def test_ebanking_zweig_409(self):
        ku = self.neuer_kontoumsatz('500.00', MAERZ)
        resp = self.client.post(f'{EB}{ku.pk}/verbuchen/', {'buchungs_typ': 'mietkaution', 'mietvertrag_id': str(self.mv.pk)}, format='json')
        self.assertEqual(resp.status_code, 409, resp.content)
        ku.refresh_from_db()
        self.assertNotEqual(ku.status, 'verbucht')

    def test_lesende_endpunkte_und_vorschauen_200(self):
        for pfad in (URL, f'{URL}?objekt={self.objekt.pk}', f'{URL}{self.k.pk}/', f'{URL}vorbelegung/?mietvertrag={self.mv.pk}',
                     f'{URL}abstimmung/?objekt={self.objekt.pk}', f'{URL}kautionsliste/?objekt={self.objekt.pk}&stichtag=2027-02-01',
                     f'{URL}liste-export/?objekt={self.objekt.pk}&stichtag=2027-02-01'):
            resp = self.client.get(pfad)
            self.assertEqual(resp.status_code, 200, (pfad, resp.content))
        resp = self.client.post(f'{URL}{self.k.pk}/eingang-vorschau/', eingang_body(bank_sachkonto=str(self.bank.pk), datum='2027-03-01'), format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f'{URL}{self.k.pk}/eroeffnung-vorschau/', {'betrag': '10.00', 'stichtag': '2027-01-01'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(self.client.get(f'{URL}{self.k.pk}/').json()['kaution_aktiv'])
        self.assertFalse(self.client.get(URL).json()['kaution_aktiv'])

    def test_unauthentifiziert_401(self):
        from rest_framework.test import APIClient
        self.assertEqual(APIClient().get(URL).status_code, 401)


class KautionApiTest(KautionBasis):

    def anlegen(self, **extra):
        body = {'mietvertrag': str(self.mv.pk), 'soll_betrag': '3000.00', 'raten_vorschlag': True}
        body.update(extra)
        return self.client.post(URL, body, format='json')

    def test_anlegen_detail_liste_und_spiegel(self):
        resp = self.anlegen()
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['soll_betrag'], d['bestand'], d['offen'], d['zahlstatus'], d['phase']), ('3000.00', '0.00', '3000.00', 'keine', 'laufend'))
        self.assertEqual([r['betrag'] for r in d['raten']], ['1000.00'] * 3)
        self.assertTrue(d['kaution_aktiv'])
        self.assertEqual((d['bewegungen'], d['vertragsnummer'], d['mietvertrag_id']), ([], self.mv.vertragsnummer, str(self.mv.pk)))
        self.mv.refresh_from_db()
        self.assertEqual(self.mv.kaution, D('3000.00'))
        zweite = self.anlegen()
        self.assertEqual(zweite.status_code, 409, zweite.content)
        liste = self.client.get(f'{URL}?objekt={self.objekt.pk}').json()
        self.assertEqual(len(liste['kautionen']), 1)
        self.assertEqual(liste['abstimmung']['k1']['status'], 'ok')
        self.assertEqual(self.client.get(f'{URL}?mietvertrag={self.mv.pk}&phase=abrechnung').json()['kautionen'], [])

    def test_anlegen_validierung(self):
        self.assertEqual(self.client.post(URL, {'soll_betrag': '1.00'}, format='json').status_code, 400)
        self.assertEqual(self.anlegen(soll_betrag='0.00').status_code, 400)
        self.assertEqual(self.anlegen(anlageart='gibtsnicht').status_code, 400)
        r = self.anlegen(raten=[{'faellig_am': '2027-01-01', 'betrag': '1.00'}], raten_vorschlag=True)
        self.assertEqual(r.status_code, 400, r.content)
        r = self.anlegen(raten_vorschlag=False, raten=[{'faellig_am': '2027-01-01', 'betrag': '1.00'}])
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('Summe der Raten', r.json()['error'])
        self.assertEqual(MietKaution.objects.count(), 0)

    def test_aendern_und_raten(self):
        kid = self.anlegen().json()['id']
        resp = self.client.patch(f'{URL}{kid}/', {'soll_betrag': '2000.00', 'raten': [{'faellig_am': '2027-01-01', 'betrag': '2000.00'}]}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['soll_betrag'], '2000.00')
        resp = self.client.post(f'{URL}{kid}/raten/', {'raten': [{'faellig_am': '2027-02-01', 'betrag': '1000.00'}, {'faellig_am': '2027-01-01', 'betrag': '1000.00'}]}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([(r['nr'], r['faellig_am']) for r in resp.json()['raten']], [(1, '2027-01-01'), (2, '2027-02-01')])
        resp = self.client.post(f'{URL}{kid}/raten/', {'raten': [{'faellig_am': '2027-02-01', 'betrag': '1.00'}]}, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_soll_aenderung_nach_bewegung_braucht_grund(self):
        kid = self.anlegen().json()['id']
        self.client.post(f'{URL}{kid}/eingang/', eingang_body(bank_sachkonto=str(self.bank_konto.pk)), format='json')
        neu = {'soll_betrag': '2500.00', 'raten': [{'faellig_am': '2027-01-01', 'betrag': '2500.00'}]}
        resp = self.client.patch(f'{URL}{kid}/', neu, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Begründung', resp.json()['error'])
        resp = self.client.patch(f'{URL}{kid}/', dict(neu, grund='Nachtrag'), format='json')
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_vorbelegung(self):
        resp = self.client.get(f'{URL}vorbelegung/?mietvertrag={self.mv.pk}')
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['wohnraum'], d['vorhanden'], d['raten_vorschlag']), (False, False, []))      # Kaution 0 am Vertrag
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.filter(pk=self.mv.pk).update(kaution=D('3000.00'))
        d = self.client.get(f'{URL}vorbelegung/?mietvertrag={self.mv.pk}').json()
        self.assertEqual([r['betrag'] for r in d['raten_vorschlag']], ['1000.00'] * 3)
        self.assertEqual(self.client.get(f'{URL}vorbelegung/?mietvertrag=kaputt').status_code, 400)

    def test_eingang_vorschau_und_buchen_mit_hash(self):
        kid = self.anlegen().json()['id']
        body = eingang_body(bank_sachkonto=str(self.bank_konto.pk))
        v = self.client.post(f'{URL}{kid}/eingang-vorschau/', body, format='json')
        self.assertEqual(v.status_code, 200, v.content)
        vd = v.json()
        self.assertEqual((vd['betrag'], vd['bestand_nachher'], vd['buchungszeilen'][0]['buchungsart']), ('1000.00', '1000.00', '048'))
        self.assertEqual(Buchung.objects.count(), 0)                                    # Vorschau schreibt nichts
        resp = self.client.post(f'{URL}{kid}/eingang/', dict(body, vorschau_hash=vd['vorschau_hash']), format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        d = resp.json()
        self.assertEqual((d['bestand'], d['zahlstatus'], len(d['bewegungen'])), ('1000.00', 'teilweise', 1))
        self.assertEqual(len(d['bewegungen'][0]['buchung_ids']), 1)
        # Hash jetzt veraltet -> 409
        veraltet = self.client.post(f'{URL}{kid}/eingang/', dict(body, vorschau_hash=vd['vorschau_hash']), format='json')
        self.assertEqual(veraltet.status_code, 409, veraltet.content)
        self.assertEqual(MietKautionBewegung.objects.count(), 1)

    def test_eingang_ueber_soll_400_lesbar(self):
        kid = self.anlegen(soll_betrag='500.00').json()['id']
        resp = self.client.post(f'{URL}{kid}/eingang/', eingang_body(bank_sachkonto=str(self.bank_konto.pk)), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('übersteigt die offene Kaution', resp.json()['error'])

    def test_eingang_mit_kontoumsatz(self):
        kid = self.anlegen().json()['id']
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        resp = self.client.post(f'{URL}{kid}/eingang/', {'kontoumsatz': str(ku.pk)}, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')

    def test_eroeffnung_hash_pflicht_bestaetigung_und_409(self):
        kid = self.anlegen().json()['id']
        basis = {'betrag': '1200.00', 'stichtag': '2027-01-01'}
        v = self.client.post(f'{URL}{kid}/eroeffnung-vorschau/', basis, format='json').json()
        self.assertIn('Ich bestätige', v['bestaetigung_text'])
        self.assertTrue(v['buchungszeilen'][0]['soll'].startswith('90000'))
        # ohne Hash -> 400; ohne Bestaetigung -> 400
        r = self.client.post(f'{URL}{kid}/eroeffnung/', dict(basis, bestaetigt=True), format='json')
        self.assertEqual((r.status_code, 'vorschau_hash' in r.json()['error']), (400, True), r.content)
        r = self.client.post(f'{URL}{kid}/eroeffnung/', dict(basis, vorschau_hash=v['vorschau_hash']), format='json')
        self.assertEqual((r.status_code, 'Bestätigung' in r.json()['error']), (400, True), r.content)
        self.assertEqual(MietKautionBewegung.objects.count(), 0)
        # Bestand aendert sich -> Hash veraltet -> 409
        self.client.post(f'{URL}{kid}/eingang/', eingang_body(betrag='100.00', bank_sachkonto=str(self.bank_konto.pk)), format='json')
        r = self.client.post(f'{URL}{kid}/eroeffnung/', dict(basis, vorschau_hash=v['vorschau_hash'], bestaetigt=True), format='json')
        self.assertEqual(r.status_code, 409, r.content)
        v2 = self.client.post(f'{URL}{kid}/eroeffnung-vorschau/', basis, format='json').json()
        r = self.client.post(f'{URL}{kid}/eroeffnung/', dict(basis, vorschau_hash=v2['vorschau_hash'], bestaetigt=True), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['bestand'], '1300.00')
        # zweite aktive Eroeffnung -> 409
        v3 = self.client.post(f'{URL}{kid}/eroeffnung-vorschau/', {'betrag': '10.00', 'stichtag': '2027-01-01'}, format='json')
        self.assertEqual(v3.status_code, 409, v3.content)

    def test_stornieren(self):
        kid = self.anlegen().json()['id']
        d = self.client.post(f'{URL}{kid}/eingang/', eingang_body(bank_sachkonto=str(self.bank_konto.pk)), format='json').json()
        bid = d['bewegungen'][0]['id']
        r = self.client.post(f'{URL}{kid}/stornieren/', {'bewegung': bid}, format='json')
        self.assertEqual(r.status_code, 400, r.content)                                  # Pflichtgrund
        r = self.client.post(f'{URL}{kid}/stornieren/', {'bewegung': bid, 'grund': 'Fehlbuchung'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()['bestand'], len(r.json()['bewegungen'])), ('0.00', 2))
        r = self.client.post(f'{URL}{kid}/stornieren/', {'bewegung': bid, 'grund': 'nochmal'}, format='json')
        self.assertEqual(r.status_code, 409, r.content)
        other = self.neue_kaution('100.00', mv=self.neuer_vertrag(), raten=None)
        r = self.client.post(f'{URL}{other.pk}/stornieren/', {'bewegung': bid, 'grund': 'x'}, format='json')
        self.assertEqual(r.status_code, 404, r.content)

    def test_404_und_ungueltige_id(self):
        import uuid
        self.assertEqual(self.client.get(f'{URL}{uuid.uuid4()}/').status_code, 404)
        self.assertEqual(self.client.post(f'{URL}{uuid.uuid4()}/eingang/', eingang_body(), format='json').status_code, 404)
        self.assertEqual(self.client.get(f'{URL}nicht-uuid/').status_code, 400)

    def test_abstimmung_kautionsliste_und_csv(self):
        kid = self.anlegen().json()['id']
        self.client.post(f'{URL}{kid}/eingang/', eingang_body(bank_sachkonto=str(self.bank_konto.pk)), format='json')
        a = self.client.get(f'{URL}abstimmung/?objekt={self.objekt.pk}').json()
        self.assertEqual((a['k1']['hauptbuch_1650'], a['k1']['nebenbuch_summe'], a['k1']['status']), ('1000.00', '1000.00', 'ok'))
        self.assertEqual(self.client.get(f'{URL}abstimmung/').status_code, 400)
        liste = self.client.get(f'{URL}kautionsliste/?objekt={self.objekt.pk}&stichtag=2027-03-01').json()
        self.assertEqual((liste['summen']['soll'], liste['summen']['bestand'], liste['kautionen'][0]['zahlstatus']), ('3000.00', '1000.00', 'teilweise'))
        resp = self.client.get(f'{URL}liste-export/?objekt={self.objekt.pk}&stichtag=2027-03-01')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b'\xef\xbb\xbf'))
        text = resp.content.decode('utf-8-sig')
        self.assertTrue(text.startswith('Vertragsnummer;Mieter;'))
        self.assertIn('3000,00;1000,00;2000,00;teilweise', text)
        self.assertIn('attachment', resp['Content-Disposition'])
        self.assertEqual(self.client.get(f'{URL}liste-export/?objekt={self.objekt.pk}&stichtag=kaputt').status_code, 400)


class EbankingZweigTest(KautionBasis):

    def setUp(self):
        super().setUp()
        self.k = self.neue_kaution('3000.00')

    def verbuche_api(self, ku, **extra):
        body = {'buchungs_typ': 'mietkaution', 'mietvertrag_id': str(self.mv.pk)}
        body.update(extra)
        return self.client.post(f'{EB}{ku.pk}/verbuchen/', body, format='json')

    def test_verbuchen_200_buchung_bewegung_kontoumsatz_nichts_gelernt(self):
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        resp = self.verbuche_api(ku, notiz='Kaution Rate 1')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual((resp.data['id'], resp.data['status']), (str(ku.pk), 'verbucht'))
        b = MietKautionBewegung.objects.get()
        buchung = Buchung.objects.get(miet_kaution_bewegung=b)
        self.assertEqual((b.typ, b.betrag, b.kontoumsatz_id), ('eingang', D('1000.00'), ku.pk))
        self.assertEqual((buchung.soll_konto.kontonummer, buchung.haben_konto.kontonummer, buchung.buchungsart.nr), ('18000', '1650', '048'))
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id, ku.notiz), ('verbucht', buchung.pk, 'Kaution Rate 1'))
        self.assertEqual(BankMatchRegel.objects.count(), 0)
        self.assertEqual(ks.bestand_am(self.k), D('1000.00'))

    def test_pflichtauswahl_vertrag_und_kaution_muss_existieren(self):
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        r = self.client.post(f'{EB}{ku.pk}/verbuchen/', {'buchungs_typ': 'mietkaution'}, format='json')
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('mietvertrag_id', r.json()['error'])
        mv2 = self.neuer_vertrag()
        r = self.verbuche_api(ku, mietvertrag_id=str(mv2.pk))
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('keine Mietkaution', r.json()['error'])
        r = self.verbuche_api(ku, mietvertrag_id='kaputt')
        self.assertEqual(r.status_code, 400, r.content)
        ku.refresh_from_db()
        self.assertNotEqual(ku.status, 'verbucht')

    def test_eingang_ueber_soll_minus_bestand_abgelehnt(self):
        self.eingang(self.k, '2500.00', JAN)
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        r = self.verbuche_api(ku)
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('übersteigt die offene Kaution', r.json()['error'])
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id), ('importiert', None))
        self.assertEqual(MietKautionBewegung.objects.count(), 1)

    def test_ausgang_als_eingang_wird_abgelehnt(self):
        """Ein Ausgang mit ausdruecklicher Art 'eingang' wird abgelehnt (ohne Art ist ein Ausgang eine Rueckzahlung, siehe 8b-Tests)."""
        ku = self.neuer_kontoumsatz('-1000.00', FEB)
        r = self.verbuche_api(ku, art='eingang')
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('Rückzahlung', r.json()['error'])
        self.assertEqual(Buchung.objects.count(), 0)

    def test_doppelt_verbuchen_409(self):
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        self.assertEqual(self.verbuche_api(ku).status_code, 200)
        r = self.verbuche_api(ku)
        self.assertIn(r.status_code, (400, 409), r.content)
        self.assertEqual(MietKautionBewegung.objects.count(), 1)

    def test_vertrag_eines_anderen_objekts(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        fremd = lege_objekt('990494')
        mv_fremd = self.neuer_vertrag(objekt=fremd)
        ks_fremd = None
        ku = self.neuer_kontoumsatz('100.00', FEB)
        r = self.verbuche_api(ku, mietvertrag_id=str(mv_fremd.pk))
        self.assertEqual(r.status_code, 400, r.content)

    def test_storno_ueber_ebanking_storno_endpunkt(self):
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        self.verbuche_api(ku)
        r = self.client.post(f'{EB}{ku.pk}/storno/', {'begruendung': 'Fehlzuordnung'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(ks.bestand_am(self.k), D('0.00'))
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'importiert')
