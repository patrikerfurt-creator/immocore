"""Stufe 4f-8b: REST-Endpunkte (zins, zins-verteilung, rueckzahlung, phase, verrechnung, split, stornieren) und E-Banking-Zweig.

Schalter AUS: alle schreibenden Endpunkte 409, nichts geschrieben. Eingabevalidierung 400, Konflikte 409.
"""
from datetime import date as date_

from apps.buchhaltung.models import Buchung, MietKautionBewegung, MietZahlung
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_kaution_8b_hilfen import JUNI, Kaution8bBasis, Kaution8bSteuerfrei
from apps.buchhaltung.tests.miet_kaution_hilfen import FEB, JAN, MAERZ, KautionSchalterAusBasis

URL = '/api/v1/miet-kautionen/'
EB = '/api/v1/e-banking/bank-buchungen/'


class Api8bTest(Kaution8bSteuerfrei):

    def setUp(self):
        super().setUp()
        self.k = self.kaution_mit_anlage('3000.00')
        self.eingang(self.k, '3000.00', FEB, bank=self.bank18100)
        self.bank_id = str(self.bank18100.pk)

    def post(self, pfad, body=None, kid=None):
        return self.client.post(f'{URL}{(kid or self.k.pk)}/{pfad}/', body or {}, format='json')

    def detail(self):
        return self.client.get(f'{URL}{self.k.pk}/').json()

    # --- Zins ----------------------------------------------------------------------------------
    def zins_body(self, **kw):
        body = {'betrag': '12.34', 'datum': '2027-06-01', 'bank_sachkonto': self.bank_id, 'ohne_kontoumsatz_grund': 'Kontoauszug'}
        body.update(kw)
        return body

    def test_zins_vorschau_dann_buchen_mit_hash_und_kumulierte_zinsen_in_liste(self):
        v = self.post('zins-vorschau', self.zins_body(kapest_info='KapESt 3,25'))
        self.assertEqual(v.status_code, 200, v.content)
        self.assertEqual(v.json()['buchungszeilen'][0]['buchungsart'], '049')
        n = Buchung.objects.count()
        r = self.post('zins', self.zins_body(vorschau_hash=v.json()['vorschau_hash'], kapest_info='KapESt 3,25'))
        self.assertEqual(r.status_code, 201, r.content)
        d = r.json()
        self.assertEqual((d['bestand'], d['zinsen_kumuliert']), ('3012.34', '12.34'))
        self.assertEqual(Buchung.objects.count(), n + 1)
        liste = self.client.get(f'{URL}?objekt={self.objekt.pk}').json()
        self.assertEqual(liste['kautionen'][0]['zinsen_kumuliert'], '12.34')
        summen = self.client.get(f'{URL}kautionsliste/?objekt={self.objekt.pk}&stichtag=2027-12-31').json()['summen']
        self.assertEqual(summen['zinsen'], '12.34')

    def test_zins_validierung_400_und_veralteter_hash_409(self):
        self.assertEqual(self.post('zins', self.zins_body(betrag='0.00')).status_code, 400)
        self.assertEqual(self.post('zins', self.zins_body(datum='kaputt')).status_code, 400)
        self.assertEqual(self.post('zins', self.zins_body(ohne_kontoumsatz_grund='')).status_code, 400)
        self.assertEqual(self.post('zins', self.zins_body(vorschau_hash='veraltet')).status_code, 409)
        self.assertEqual(MietKautionBewegung.objects.filter(typ='zins').count(), 0)

    # --- Rueckzahlung / Phase --------------------------------------------------------------------
    def test_rueckzahlung_ueber_bestand_400_dann_teilrueckzahlung_201(self):
        body = {'betrag': '3000.01', 'datum': '2027-09-01', 'bank_sachkonto': self.bank_id, 'ohne_kontoumsatz_grund': 'Ueberweisung'}
        r = self.post('rueckzahlung', body)
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('übersteigt den Kautionsbestand', r.json()['error'])
        v = self.post('rueckzahlung-vorschau', dict(body, betrag='500.00'))
        self.assertEqual(v.status_code, 200, v.content)
        r = self.post('rueckzahlung', dict(body, betrag='500.00', vorschau_hash=v.json()['vorschau_hash']))
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['bestand'], '2500.00')

    def test_phase_wechsel_und_fehler(self):
        d = self.detail()
        self.assertIn('phasen_hinweise', d)
        self.assertEqual(self.post('phase', {'phase': 'abrechnung'}).json()['phase'], 'abrechnung')
        self.assertEqual(self.post('phase', {'phase': 'abgeschlossen'}).status_code, 400)       # Bestand > 0
        self.assertEqual(self.post('phase', {'phase': 'quatsch'}).status_code, 400)
        self.assertEqual(self.post('phase', {}).status_code, 400)

    # --- Verrechnung -----------------------------------------------------------------------------
    def test_verrechnung_vorschau_buchen_pflicht_hash_und_bestaetigung_storno(self):
        self.sollstellung(MAERZ)
        self.post('phase', {'phase': 'abrechnung'})
        basis = {'betrag': '800.00', 'datum': '2027-06-01'}
        v = self.post('verrechnung-vorschau', basis)
        self.assertEqual(v.status_code, 200, v.content)
        vd = v.json()
        self.assertEqual((vd['bestand_nachher'], vd['tilgung'][0]['vorgesehen']), ('2200.00', '800.00'))
        self.assertEqual(self.post('verrechnung', dict(basis, bestaetigt=True)).status_code, 400)              # Hash fehlt
        self.assertEqual(self.post('verrechnung', dict(basis, vorschau_hash=vd['vorschau_hash'])).status_code, 400)   # Bestaetigung fehlt
        self.assertEqual(MietZahlung.objects.count(), 0)
        r = self.post('verrechnung', dict(basis, vorschau_hash=vd['vorschau_hash'], bestaetigt=True))
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['bestand'], '2200.00')
        bewegung = [b for b in r.json()['bewegungen'] if b['typ'] == 'verrechnung'][0]
        s = self.post('stornieren', {'bewegung': bewegung['id'], 'grund': 'Irrtum'})
        self.assertEqual(s.status_code, 200, s.content)
        self.assertEqual(s.json()['bestand'], '3000.00')

    def test_verrechnung_in_laufender_phase_400(self):
        self.sollstellung(MAERZ)
        r = self.post('verrechnung-vorschau', {'betrag': '100.00', 'datum': '2027-06-01'})
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('Abrechnungsphase', r.json()['error'])

    # --- Storno Zins/Rueckzahlung ----------------------------------------------------------------
    def test_stornieren_zins_und_rueckzahlung(self):
        z = self.post('zins', self.zins_body()).json()
        zid = [b for b in z['bewegungen'] if b['typ'] == 'zins'][0]['id']
        self.assertEqual(self.post('stornieren', {'bewegung': zid, 'grund': 'falsch'}).json()['bestand'], '3000.00')
        body = {'betrag': '100.00', 'datum': '2027-09-01', 'bank_sachkonto': self.bank_id, 'ohne_kontoumsatz_grund': 'x'}
        rz = self.post('rueckzahlung', body).json()
        rid = [b for b in rz['bewegungen'] if b['typ'] == 'rueckzahlung'][0]['id']
        self.assertEqual(self.post('stornieren', {'bewegung': rid, 'grund': 'falsch'}).json()['bestand'], '3000.00')


class Api8bSammelzinsUndSplitTest(Kaution8bBasis):

    def setUp(self):
        super().setUp()
        self.k1 = self.kaution_mit_anlage('1000.00')
        self.k2 = self.kaution_mit_anlage('500.00', mv=self.neuer_vertrag(option=False))
        self.eingang(self.k1, '1000.00', JAN, bank=self.bank18100)
        self.eingang(self.k2, '500.00', JAN, bank=self.bank18100)

    def test_zins_verteilung_vorschau_und_buchen(self):
        ku = self.neuer_kontoumsatz('15.00', FEB)
        body = {'kontoumsatz': str(ku.pk), 'zinszeitraum_von': '2027-01-01', 'zinszeitraum_bis': '2027-01-31'}
        v = self.client.post(f'{URL}zins-verteilung-vorschau/', body, format='json')
        self.assertEqual(v.status_code, 200, v.content)
        vd = v.json()
        self.assertEqual(sorted(D(a['betrag']) for a in vd['anteile']), [D('5.00'), D('10.00')])
        self.assertEqual(self.client.post(f'{URL}zins-verteilung/', dict(body, vorschau_hash=vd['vorschau_hash']), format='json').status_code, 400)
        r = self.client.post(f'{URL}zins-verteilung/', dict(body, vorschau_hash=vd['vorschau_hash'], bestaetigt=True), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(len(r.json()['bewegungen']), 2)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')
        # veraltet (Umsatz verbucht) -> Fehler, nichts doppelt
        r = self.client.post(f'{URL}zins-verteilung/', dict(body, vorschau_hash=vd['vorschau_hash'], bestaetigt=True), format='json')
        self.assertIn(r.status_code, (400, 409), r.content)
        self.assertEqual(MietKautionBewegung.objects.filter(typ='zins').count(), 2)

    def test_zins_verteilung_validierung(self):
        r = self.client.post(f'{URL}zins-verteilung-vorschau/', {'zinszeitraum_von': '2027-01-01'}, format='json')
        self.assertEqual(r.status_code, 400, r.content)

    def test_split_vorschau_und_buchen(self):
        k = self.kaution_mit_anlage('1000.00', mv=self.neuer_vertrag())
        ss = self.sollstellung(FEB, mv=k.mietvertrag)
        ku = self.neuer_kontoumsatz(str(D('1000.00') + ss.summe_brutto), MAERZ)
        body = {'kontoumsatz': str(ku.pk), 'kaution_betrag': '1000.00'}
        v = self.client.post(f'{URL}{k.pk}/split-vorschau/', body, format='json')
        self.assertEqual(v.status_code, 200, v.content)
        self.assertEqual(self.client.post(f'{URL}{k.pk}/split/', body, format='json').status_code, 400)         # Hash fehlt
        r = self.client.post(f'{URL}{k.pk}/split/', dict(body, vorschau_hash=v.json()['vorschau_hash']), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['bestand'], '1000.00')
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')
        self.assertEqual(MietZahlung.objects.count(), 1)


class SchalterAus8bApiTest(KautionSchalterAusBasis):

    def setUp(self):
        super().setUp()
        self.k = self.neue_kaution('3000.00', anlage_bank_sachkonto=self.konto('18100'))
        self.eingang(self.k, '1000.00', FEB, bank=self.konto('18100'))

    def test_schreibende_endpunkte_409_lesende_nicht(self):
        ku = self.neuer_kontoumsatz('10.00', MAERZ)
        n = self.zustand()
        bank = str(self.konto('18100').pk)
        k = self.k.pk
        aufrufe = [
            f'{URL}{k}/zins/', f'{URL}{k}/rueckzahlung/', f'{URL}{k}/phase/', f'{URL}{k}/verrechnung/', f'{URL}{k}/split/',
            f'{URL}zins-verteilung/',
        ]
        body = {
            'betrag': '1.00', 'datum': '2027-03-01', 'bank_sachkonto': bank, 'ohne_kontoumsatz_grund': 'x', 'phase': 'abrechnung',
            'kontoumsatz': str(ku.pk), 'kaution_betrag': '5.00', 'zinszeitraum_von': '2027-01-01', 'zinszeitraum_bis': '2027-01-31',
            'vorschau_hash': 'x', 'bestaetigt': True,
        }
        for url in aufrufe:
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url, body, format='json').status_code, 409)
        self.assertEqual(self.zustand(), n)
        vorschau_body = {key: body[key] for key in ('betrag', 'datum', 'bank_sachkonto', 'ohne_kontoumsatz_grund')}
        v = self.client.post(f'{URL}{k}/zins-vorschau/', vorschau_body, format='json')
        self.assertEqual(v.status_code, 200, v.content)
        self.assertEqual(self.zustand(), n)


class EbankingZweig8bTest(Kaution8bBasis):

    def setUp(self):
        super().setUp()
        self.k = self.kaution_mit_anlage('3000.00')
        self.eingang(self.k, '3000.00', FEB, bank=self.bank18100)

    def verbuche(self, ku, **extra):
        body = {'buchungs_typ': 'mietkaution', 'mietvertrag_id': str(self.mv.pk)}
        body.update(extra)
        return self.client.post(f'{EB}{ku.pk}/verbuchen/', body, format='json')

    def test_ausgang_ohne_art_ist_rueckzahlung(self):
        ku = self.neuer_kontoumsatz('-500.00', JUNI)
        r = self.verbuche(ku)
        self.assertEqual(r.status_code, 200, r.content)
        b = MietKautionBewegung.objects.get(typ='rueckzahlung')
        self.assertEqual((b.betrag, b.kontoumsatz_id), (D('-500.00'), ku.pk))
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')
        self.assertEqual(self.bestand_db(self.k), D('2500.00'))

    def test_ausgang_ueber_bestand_400_nichts_gebucht(self):
        ku = self.neuer_kontoumsatz('-3500.00', JUNI)
        r = self.verbuche(ku)
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('übersteigt den Kautionsbestand', r.json()['error'])
        ku.refresh_from_db()
        self.assertNotEqual(ku.status, 'verbucht')

    def test_art_und_betragsrichtung_muessen_passen(self):
        ku_aus = self.neuer_kontoumsatz('-10.00', JUNI)
        self.assertEqual(self.verbuche(ku_aus, art='zins').status_code, 400)
        self.assertEqual(self.verbuche(ku_aus, art='eingang').status_code, 400)
        ku_ein = self.neuer_kontoumsatz('10.00', JUNI)
        self.assertEqual(self.verbuche(ku_ein, art='rueckzahlung').status_code, 400)
        self.assertEqual(self.verbuche(ku_ein, art='quatsch').status_code, 400)
        self.assertEqual(MietKautionBewegung.objects.filter(typ__in=['zins', 'rueckzahlung']).count(), 0)

    def test_art_zins_und_storno_ueber_ebanking(self):
        ku = self.neuer_kontoumsatz('7.77', JUNI)
        r = self.verbuche(ku, art='zins', kapest_info='KapESt 2,05')
        self.assertEqual(r.status_code, 200, r.content)
        b = MietKautionBewegung.objects.get(typ='zins')
        self.assertEqual((b.betrag, b.kapest_info), (D('7.77'), 'KapESt 2,05'))
        s = self.client.post(f'{EB}{ku.pk}/storno/', {'begruendung': 'Irrtum'}, format='json')
        self.assertIn(s.status_code, (200, 201), s.content)
        self.assertEqual(self.bestand_db(self.k), D('3000.00'))
        ku.refresh_from_db()
        self.assertNotEqual(ku.status, 'verbucht')

    def test_art_zins_verteilung_ohne_mietvertrag_mit_hash_und_bestaetigung(self):
        from apps.buchhaltung.services import miet_kaution_zins_service as zs
        ku = self.neuer_kontoumsatz('9.00', MAERZ)
        body = {'buchungs_typ': 'mietkaution', 'art': 'zins_verteilung', 'zinszeitraum_von': '2027-02-01', 'zinszeitraum_bis': '2027-02-28'}
        self.assertEqual(self.client.post(f'{EB}{ku.pk}/verbuchen/', body, format='json').status_code, 400)
        vor = zs.vorschau_zins_verteilung(ku, date_(2027, 2, 1), date_(2027, 2, 28))
        r = self.client.post(f'{EB}{ku.pk}/verbuchen/', dict(body, vorschau_hash=vor['vorschau_hash'], bestaetigt=True), format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(MietKautionBewegung.objects.filter(typ='zins').count(), 1)

    def test_art_split_ueber_ebanking(self):
        from apps.buchhaltung.services import miet_kaution_split_service as split
        k2 = self.kaution_mit_anlage('1000.00', mv=self.neuer_vertrag(option=False))
        ss = self.sollstellung(FEB, mv=k2.mietvertrag)
        ku = self.neuer_kontoumsatz(str(D('1000.00') + ss.summe_brutto), MAERZ)
        vor = split.vorschau_split(k2, ku, D('1000.00'))
        body = {'buchungs_typ': 'mietkaution', 'art': 'split', 'mietvertrag_id': str(k2.mietvertrag_id), 'kaution_betrag': '1000.00'}
        self.assertEqual(self.client.post(f'{EB}{ku.pk}/verbuchen/', body, format='json').status_code, 400)        # Hash fehlt
        r = self.client.post(f'{EB}{ku.pk}/verbuchen/', dict(body, vorschau_hash=vor['vorschau_hash']), format='json')
        self.assertEqual(r.status_code, 200, r.content)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')
        # E-Banking-Storno nimmt beide Teile zurueck
        s = self.client.post(f'{EB}{ku.pk}/storno/', {'begruendung': 'Irrtum'}, format='json')
        self.assertIn(s.status_code, (200, 201), s.content)
        self.assertEqual(MietZahlung.objects.filter(storniert_am__isnull=False).count(), 1)
        self.assertEqual(self.bestand_db(k2), D('0.00'))

    def test_schalter_aus_409(self):
        from django.test import override_settings
        ku = self.neuer_kontoumsatz('-10.00', JUNI)
        with override_settings(MIET_KAUTION_AKTIV=False):
            self.assertEqual(self.verbuche(ku).status_code, 409)
