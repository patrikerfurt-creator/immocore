"""
Stufe 5b-3b: Split-Endpoints (``POST /rechnungen/<id>/splits/``, ``DELETE /rechnungen/<id>/splits/loeschen/``) bei Vorsteuer.

* Split-USt (Satz/Betrag je Position) ist ueber ``splits_speichern`` speicherbar und danach freigabe-/bezahlfaehig.
* Eine freigegebene Rechnung mit Vorsteuerabzug ('voll') hat festgeschriebene Splits (Speichern/Loeschen -> 400).
* Alle anderen Rechnungen (''/'nicht', WEG, Altbestand) und Aufrufe ohne ``ust_*``-Felder verhalten sich wie vor der Aenderung (F8).

Zahlenbasis: 702,00 brutto = 595,00 (19 %, USt 95,00) + 107,00 (7 %, USt 7,00); Netto 600,00, USt 102,00.
"""
from datetime import date

from apps.buchhaltung.models import Buchung, KreditorOP
from apps.buchhaltung.tests.miet_basis import D
from apps.konten.models import Konto
from apps.objekte.models import Objekt, Wirtschaftsjahr
from apps.rechnungen.models import Rechnung, RechnungSplitPosition
from apps.rechnungen.services import vorsteuer_service
from apps.rechnungen.tests.test_vorsteuer_kreditor import RDATUM, VST, ZDATUM, VorsteuerBasis

SPLITS_FEST = vorsteuer_service.MSG_SPLITS_FEST


class SplitEndpointBasis(VorsteuerBasis):

    def url(self, r, ende='splits/'):
        return f'/api/v1/rechnungen/{r.id}/{ende}'

    def rechnung_702(self, **kw):
        kw.setdefault('netto', '600.00')
        kw.setdefault('ust', '102.00')
        kw.setdefault('satz', None)
        return self.rechnung(**kw)

    def body(self, konto1=None, konto2=None, ust=True, betrag1='595.00', betrag2='107.00', **extra):
        p1 = {'aufwandskonto': str((konto1 or self.k50100).id), 'betrag': betrag1}
        p2 = {'aufwandskonto': str((konto2 or self.k50200).id), 'betrag': betrag2}
        if ust:
            p1.update(ust_satz='19.00', ust_betrag='95.00')
            p2.update(ust_satz='7.00', ust_betrag='7.00')
        p1.update(extra.get('p1', {}))
        p2.update(extra.get('p2', {}))
        return {'positionen': [p1, p2]}

    def speichern(self, r, body):
        return self.api.post(self.url(r), body, format='json')

    def loeschen(self, r):
        return self.api.delete(self.url(r, 'splits/loeschen/'))

    def split_zeilen(self, r):
        return [(s.position, s.aufwandskonto.kontonummer, s.betrag, s.ust_satz, s.ust_betrag)
                for s in r.splits.all()]


# ===========================================================================================================
# (a) Split-USt speichern
# ===========================================================================================================
class SplitUstSpeichernTest(SplitEndpointBasis):

    def test_speichern_mit_ust_dann_freigeben_und_bezahlen(self):
        r = self.rechnung_702()
        resp = self.speichern(r, self.body())
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([(s['ust_satz'], s['ust_betrag']) for s in resp.data], [('19.00', '95.00'), ('7.00', '7.00')])
        self.assertEqual(self.split_zeilen(r), [
            (0, '50100', D('595.00'), D('19.00'), D('95.00')), (1, '50200', D('107.00'), D('7.00'), D('7.00'))])

        # Freigabe ueber die API (Legacy-/Stufe-2-Pfad ohne Vorsteuer-Angaben im Body: Werte am Datensatz gelten)
        resp = self.api.post(f'/api/v1/rechnungen/{r.id}/freigeben/', {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Buchung.objects.filter(steuer_kz=VST, eingangsrechnung=r).count(), 2)   # je Satz ein 1576-Bein
        r.refresh_from_db()
        from apps.rechnungen.services.rechnung_zahlung_service import rechnung_bezahlen
        rechnung_bezahlen(r, ZDATUM, self.user)
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))
        self.assertEqual(self.saldo('1576'), D('-102.00'))
        self.assertEqual(self.saldo('13600'), D('702.00'))
        r.refresh_from_db()
        self.assertEqual(r.status, 'bezahlt')

    def test_ersetzen_mit_ust_ueberschreibt_alte_splits(self):
        r = self.rechnung_702()
        self.assertEqual(self.speichern(r, self.body(ust=False)).status_code, 200)
        self.assertEqual(self.speichern(r, self.body()).status_code, 200)
        self.assertEqual(r.splits.count(), 2)
        self.assertEqual({s.ust_betrag for s in r.splits.all()}, {D('95.00'), D('7.00')})

    def test_ohne_ust_felder_bleiben_ust_leer_wie_bisher(self):
        for kz in ('voll', 'nicht'):
            r = self.rechnung_702(kz=kz)
            resp = self.speichern(r, self.body(ust=False))
            self.assertEqual(resp.status_code, 200, (kz, resp.content))
            self.assertEqual([(s['ust_satz'], s['ust_betrag']) for s in resp.data], [(None, None), (None, None)])
            self.assertEqual([(s.ust_satz, s.ust_betrag) for s in r.splits.all()], [(None, None), (None, None)])

    def test_leere_ust_felder_sind_wie_nicht_angegeben(self):
        r = self.rechnung_702()
        resp = self.speichern(r, self.body(p1={'ust_satz': '', 'ust_betrag': None}, p2={'ust_satz': None, 'ust_betrag': ''}))
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([(s.ust_satz, s.ust_betrag) for s in r.splits.all()], [(None, None), (None, None)])

    def test_summe_split_ust_ungleich_rechnungs_ust_ist_400_splits_unveraendert(self):
        r = self.rechnung_702()
        self.assertEqual(self.speichern(r, self.body(ust=False)).status_code, 200)
        vorher = self.split_zeilen(r)
        resp = self.speichern(r, self.body(p2={'ust_betrag': '8.00'}))           # 95 + 8 = 103 != 102
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Summe der Umsatzsteuer', resp.data['error'])
        self.assertEqual(self.split_zeilen(r), vorher)

    def test_summe_wird_nur_bei_voll_mit_gesetztem_rechnungs_ust_geprueft(self):
        # 'nicht': keine Summenpruefung (wie bisher kein Zwang); 'voll' ohne Rechnungs-USt gibt es nicht (Constraint)
        r = self.rechnung_702(kz='nicht')
        resp = self.speichern(r, self.body(p2={'ust_betrag': '8.00'}))
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(sorted(s.ust_betrag for s in r.splits.all()), [D('8.00'), D('95.00')])

    def test_bereichspruefung_ust_betrag(self):
        r = self.rechnung_702()
        for ust in ('595.01', '-0.01'):
            resp = self.speichern(r, self.body(p1={'ust_betrag': ust}))
            self.assertEqual(resp.status_code, 400, ust)
            self.assertIn('zwischen 0 und dem Positionsbetrag', resp.data['error'])
        self.assertEqual(r.splits.count(), 0)

    def test_ust_betrag_gleich_betrag_und_null_sind_erlaubt(self):
        r = self.rechnung_702(kz='nicht')
        resp = self.speichern(r, self.body(p1={'ust_betrag': '595.00'}, p2={'ust_betrag': '0.00'}))
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_ungueltiger_satz_oder_betrag_ist_400(self):
        r = self.rechnung_702()
        for feld, wert in (('ust_satz', '100.01'), ('ust_satz', '-1'), ('ust_satz', 'abc'), ('ust_betrag', 'abc'),
                           ('ust_betrag', 'NaN'), ('ust_satz', 'Infinity')):
            resp = self.speichern(r, self.body(p1={feld: wert}))
            self.assertEqual(resp.status_code, 400, (feld, wert))
            self.assertIn('error', resp.data)
        self.assertEqual(r.splits.count(), 0)

    def test_split_summe_und_mindestanzahl_wie_bisher(self):
        r = self.rechnung_702()
        resp = self.speichern(r, self.body(betrag2='100.00'))
        self.assertEqual((resp.status_code, resp.data['error']), (400, 'Split-Summe 695.00 ≠ Rechnungsbetrag 702.00.'))
        resp = self.speichern(r, {'positionen': [self.body()['positionen'][0]]})
        self.assertEqual((resp.status_code, resp.data['error']), (400, 'Mindestens 2 Split-Positionen erforderlich.'))


# ===========================================================================================================
# (b) Snapshot-Schutz
# ===========================================================================================================
class SplitSnapshotSchutzTest(SplitEndpointBasis):

    def _freigegeben_voll(self):
        r = self.freigeben(self.rechnung(splits=[
            (self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')], kz='voll'))
        self.assertEqual((r.vorsteuer_kz, r.status), ('voll', 'freigegeben'))
        return r

    def test_freigegeben_voll_speichern_ist_400_splits_unveraendert(self):
        r = self._freigegeben_voll()
        vorher = self.split_zeilen(r)
        for body in (self.body(), self.body(ust=False), self.body(betrag1='500.00', betrag2='202.00')):
            resp = self.speichern(r, body)
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.data['error'], SPLITS_FEST)
        self.assertEqual(self.split_zeilen(r), vorher)

    def test_freigegeben_voll_loeschen_ist_400_splits_unveraendert(self):
        r = self._freigegeben_voll()
        vorher = self.split_zeilen(r)
        resp = self.loeschen(r)
        self.assertEqual((resp.status_code, resp.data['error']), (400, SPLITS_FEST))
        self.assertEqual(self.split_zeilen(r), vorher)

    def test_bezahlte_voll_rechnung_bleibt_geschuetzt_und_buchung_stimmt(self):
        from apps.rechnungen.services.rechnung_zahlung_service import rechnung_bezahlen
        r = self._freigegeben_voll()
        rechnung_bezahlen(r, ZDATUM, self.user)
        self.assertEqual(self.speichern(r, self.body()).status_code, 400)
        self.assertEqual(self.loeschen(r).status_code, 400)
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))

    def test_schutz_greift_auch_nur_ueber_den_status(self):
        # Konsistente Daten haben bei freigegeben/bezahlt/storniert eine op_buchung; der Status allein genuegt trotzdem.
        for status in ('freigegeben', 'bezahlt', 'storniert'):
            r = self.rechnung_702(status=status)
            RechnungSplitPosition.objects.create(rechnung=r, aufwandskonto=self.k50100, betrag=D('702.00'), position=0)
            self.assertIsNone(r.op_buchung_id)
            self.assertEqual(self.speichern(r, self.body()).status_code, 400, status)
            self.assertEqual(self.loeschen(r).status_code, 400, status)
            self.assertEqual(r.splits.count(), 1)

    def test_vor_der_freigabe_ist_voll_frei_aenderbar_und_loeschbar(self):
        for status in ('in_buchhaltung', 'zur_freigabe', 'in_pruefung'):
            r = self.rechnung_702(status=status)
            self.assertEqual(self.speichern(r, self.body()).status_code, 200, status)
            self.assertEqual(self.loeschen(r).data, {'geloescht': 2}, status)

    def test_nicht_nach_freigabe_unveraendert_aenderbar_und_loeschbar(self):
        r = self.freigeben(self.rechnung(splits=[
            (self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')], kz='nicht'))
        self.assertEqual((r.vorsteuer_kz, r.status), ('nicht', 'freigegeben'))
        resp = self.speichern(r, self.body(betrag1='500.00', betrag2='202.00', ust=False))
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.split_zeilen(r), [
            (0, '50100', D('500.00'), None, None), (1, '50200', D('202.00'), None, None)])
        resp = self.loeschen(r)
        self.assertEqual((resp.status_code, resp.data), (200, {'geloescht': 2}))

    def _weg_rechnung_freigegeben(self, kz, nr):
        objekt = Objekt.objects.create(
            bezeichnung=f'W {nr}', objektnummer=nr, objekt_typ='WEG', strasse='S 1', plz='60000', ort='O',
            verwaltung_seit=date(2020, 1, 1), umsatzsteuer_pflichtig=False)
        wj = Wirtschaftsjahr.objects.create(objekt=objekt, jahr=2027, beginn_monat=1)
        konten = {n: Konto.objects.create(wirtschaftsjahr=wj, kontonummer=n, kontoname=n, kontoart='standard')
                  for n in ('15900', '13600', '50100', '50200', '1576')}
        r = Rechnung.objects.create(
            objekt=objekt, kreditor=self.kreditor, rechnungsnummer='RE-W', sha256_hash=f'weg-{nr}',
            rechnungsdatum=RDATUM, betrag_netto=D('702.00'), betrag_brutto=D('702.00'), vorsteuer_kz=kz,
            status='in_buchhaltung', erfasst_von=self.user)
        for i, (n, b) in enumerate((('50100', '595.00'), ('50200', '107.00'))):
            RechnungSplitPosition.objects.create(rechnung=r, aufwandskonto=konten[n], betrag=D(b), position=i)
        from apps.rechnungen.services.rechnung_op_service import rechnung_freigeben
        rechnung_freigeben(r, None, self.user)
        r.refresh_from_db()
        return r, konten

    def test_weg_nach_freigabe_unveraendert_aenderbar_und_loeschbar(self):
        for kz, nr in (('', 'W10'), ('nicht', 'W11')):
            r, konten = self._weg_rechnung_freigegeben(kz, nr)
            self.assertEqual((r.status, r.vorsteuer_kz), ('freigegeben', kz))
            self.assertIsNotNone(r.op_buchung_id)
            body = {'positionen': [{'aufwandskonto': str(konten['50100'].id), 'betrag': '500.00'},
                                   {'aufwandskonto': str(konten['50200'].id), 'betrag': '202.00'}]}
            resp = self.speichern(r, body)
            self.assertEqual(resp.status_code, 200, (kz, resp.content))
            self.assertEqual([s.betrag for s in r.splits.all()], [D('500.00'), D('202.00')])
            resp = self.loeschen(r)
            self.assertEqual((resp.status_code, resp.data), (200, {'geloescht': 2}), kz)

    def test_helfer_ist_vorsteuer_freigegeben(self):
        r = self.rechnung_702()
        self.assertFalse(vorsteuer_service.ist_vorsteuer_freigegeben(r))
        r.status = 'freigegeben'
        self.assertTrue(vorsteuer_service.ist_vorsteuer_freigegeben(r))
        r.vorsteuer_kz = 'nicht'
        self.assertFalse(vorsteuer_service.ist_vorsteuer_freigegeben(r))
        r.vorsteuer_kz = ''
        self.assertFalse(vorsteuer_service.ist_vorsteuer_freigegeben(r))


# ===========================================================================================================
# (c) Freigabe ohne Vorsteuer-Angaben (Legacy-Pfad, z.B. Pruefansicht)
# ===========================================================================================================
class FreigabeOhneVorsteuerAngabenTest(SplitEndpointBasis):

    def _freigeben(self, r, body=None):
        return self.api.post(f'/api/v1/rechnungen/{r.id}/freigeben/', body or {}, format='json')

    def test_legacy_status_im_ust_objekt_ohne_entscheidung_ist_400_mit_text(self):
        for status in ('in_pruefung', 'erfasst', 'importiert'):
            r = self.rechnung(kz='', ust=None, status=status)
            resp = self._freigeben(r)
            self.assertEqual(resp.status_code, 400, status)
            self.assertIn('Vorsteuer abgezogen wird', resp.data['error'])
            r.refresh_from_db()
            self.assertEqual((r.status, r.op_buchung_id), (status, None))
        self.assertEqual((Buchung.objects.count(), KreditorOP.objects.count()), (0, 0))

    def test_gesplittete_legacy_rechnung_ohne_entscheidung_ist_400(self):
        r = self.rechnung_702(kz='', status='in_pruefung')
        RechnungSplitPosition.objects.create(rechnung=r, aufwandskonto=self.k50100, betrag=D('595.00'), position=0)
        RechnungSplitPosition.objects.create(rechnung=r, aufwandskonto=self.k50200, betrag=D('107.00'), position=1)
        resp = self._freigeben(r)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Vorsteuer', resp.data['error'])
        self.assertEqual(Buchung.objects.count(), 0)

    def test_voll_mit_splits_ohne_split_ust_ist_400_mit_positionshinweis(self):
        r = self.rechnung_702(kz='voll', status='in_pruefung')
        self.assertEqual(self.speichern(r, self.body(ust=False)).status_code, 200)
        resp = self._freigeben(r)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Split-Position 1: Steuersatz und USt-Betrag', resp.data['error'])
        self.assertEqual(Buchung.objects.count(), 0)
        # nach dem Nachtragen der Split-USt geht es
        self.assertEqual(self.speichern(r, self.body()).status_code, 200)
        self.assertEqual(self._freigeben(r).status_code, 200)
