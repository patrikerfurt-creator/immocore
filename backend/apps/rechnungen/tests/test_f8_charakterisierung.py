"""
F8-Charakterisierung der Kreditor-Buchungslogik (Stufe 5b-1a, VOR dem Umbau geschrieben).

Zweck (Spec Regel F8): Fuer WEG-Objekte, ZH/SEV-Objekte OHNE Steuer und Altrechnungen in ZH/SEV-Objekten MIT Steuer
(``vorsteuer_kz`` leer) muss die Buchungslogik Byte fuer Byte bleiben. Die Tests halten die EXAKTEN Buchungssaetze
(Konten, Betraege, Status, Datum, Belegnummer, Buchungsart, Steuerschluessel, Buchungstext) und die Folgezustaende
(Rechnung, KreditorOP) fest — fuer Freigabe (Phase 1, auch Gutschrift/Splits), Bezahlen (Phase 2 mit/ohne Skonto, Splits,
Gutschrift), SEPA-Zahllauf, CAMT-Matching, E-Banking-OP-Ausgleich, Bankabgang (Phase 3), WKZ-Bankabgang, Ausbuchung und
Kreditor-Vortrag. Dieselben erwarteten Listen gelten fuer ALLE DREI Varianten (``weg``, ``zh_ohne``, ``zh_mit``).

Variante ``zh_mit`` = ZH-Objekt mit Umsatzsteuer, Rechnung mit leerem Vorsteuer-Kennzeichen (Altrechnung). Seit 5b-1a
verlangt die Freigabe in einem USt-Objekt eine ausdrueckliche Entscheidung (F15). Der Helfer ``_freigeben`` bildet deshalb
den Altzustand nach: Freigabe mit ``vorsteuer_kz='nicht'`` (= Buchung wie bisher) und danach Rueckstellen des Kennzeichens auf
'' (so sah eine vor 5b freigegebene Rechnung aus). Der Helfer greift nur, wenn das Feld existiert; vor dem Umbau tut er nichts.
Diese Datei darf nach dem Umbau NICHT angepasst werden.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, Kontoumsatz, KreditorOP
from apps.konten.models import Konto
from apps.objekte.models import Bankkonto, Objekt, Wirtschaftsjahr
from apps.rechnungen.models import Kreditor, Rechnung, RechnungSplitPosition
from apps.rechnungen.services.rechnung_op_service import rechnung_freigeben
from apps.rechnungen.services.rechnung_zahlung_service import bank_abgang_buchen, rechnung_bezahlen

User = get_user_model()
D = Decimal

HAT_VORSTEUER_FELD = hasattr(Rechnung, 'vorsteuer_kz')

VARIANTEN = {
    'weg': dict(objekt_typ='WEG', umsatzsteuer_pflichtig=False),
    'zh_ohne': dict(objekt_typ='ZH', umsatzsteuer_pflichtig=False),
    'zh_mit': dict(objekt_typ='ZH', umsatzsteuer_pflichtig=True, versteuerung='soll'),
}

KREDITOR_IBAN = 'DE75200400600200467200'
RECHNUNGSDATUM = date(2026, 3, 10)
ZAHLDATUM = date(2026, 4, 15)


def R(soll, haben, betrag, status, datum, belegnr, text, steuer_kz='', ust_satz=None, ba=None):
    """Eine erwartete Buchungszeile (gleiche Reihenfolge wie ``snapshot``)."""
    return (soll, haben, betrag, status, datum, belegnr, steuer_kz, ust_satz, ba, text)


def snapshot(ohne_text=False, nur_belegnr_prefix=None):
    """Alle Buchungen in Anlegereihenfolge als Tupel (siehe ``R``)."""
    rows = []
    qs = Buchung.objects.select_related('soll_konto', 'haben_konto').order_by('erstellt_am', 'id')
    for b in qs:
        if nur_belegnr_prefix and not b.belegnr.startswith(nur_belegnr_prefix):
            continue
        rows.append((
            b.soll_konto.kontonummer if b.soll_konto else None,
            b.haben_konto.kontonummer if b.haben_konto else None,
            str(b.betrag), b.status, b.buchungsdatum.isoformat(), b.belegnr,
            b.steuer_kz, b.ust_satz, b.buchungsart_id,
            None if ohne_text else b.buchungstext,
        ))
    return rows


def _ist_ust_objekt(objekt):
    return objekt.objekt_typ in ('ZH', 'SEV') and objekt.umsatzsteuer_pflichtig


def _freigeben(rechnung, aufwandskonto, user, **kw):
    """Freigabe wie vor 5b (siehe Modul-Docstring); gibt die frisch geladene Rechnung zurueck."""
    if HAT_VORSTEUER_FELD and _ist_ust_objekt(rechnung.objekt):
        Rechnung.objects.filter(pk=rechnung.pk).update(vorsteuer_kz='nicht')
        rechnung.refresh_from_db()
    rechnung_freigeben(rechnung, aufwandskonto, user, **kw)
    if HAT_VORSTEUER_FELD and _ist_ust_objekt(rechnung.objekt):
        Rechnung.objects.filter(pk=rechnung.pk).update(vorsteuer_kz='')
    rechnung.refresh_from_db()
    return rechnung


class F8Basis:
    """Gemeinsame Tests; die Unterklassen setzen ``VARIANTE``."""
    VARIANTE = None

    def setUp(self):
        self.user = User.objects.create_user('f8-tester', password='x', is_superuser=True, is_staff=True)
        self.objekt = Objekt.objects.create(
            bezeichnung=f'F8 {self.VARIANTE}', objektnummer=f'F8{self.VARIANTE[:6].upper()}',
            strasse='Teststr. 1', plz='60000', ort='Teststadt',
            verwaltung_seit=date(2020, 1, 1), **VARIANTEN[self.VARIANTE],
        )
        self.wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2026, beginn_monat=1)
        self.wj27 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2027, beginn_monat=1)
        for wj in (self.wj, self.wj27):
            for nr, name in (('15900', 'Schwebende ER'), ('13600', 'Zahlungsausgang'), ('18000', 'Bank'),
                             ('50100', 'Hauswart'), ('50200', 'Reinigung'), ('55900', 'Periodenfremd')):
                setattr(self, f'k{nr}' if wj is self.wj else f'k{nr}_27',
                        Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=name, kontoart='standard'))
            if self.VARIANTE == 'zh_mit':
                Konto.objects.create(wirtschaftsjahr=wj, kontonummer='1576', kontoname='Vorsteuer')
        self.bankkonto = Bankkonto.objects.create(
            objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Giro',
            iban='DE07501900000300275532', zahlungsverkehr=True,
        )
        self.kreditor = Kreditor.objects.create(
            name='Test GmbH', kreditorennummer='70001', iban=KREDITOR_IBAN, name_normalisiert='test gmbh',
        )
        self._nr = 0

    # --- Aufbau ------------------------------------------------------------------------------------------
    def rechnung(self, brutto='1190.00', gutschrift=False, skonto=False, status='in_buchhaltung',
                 aufwand=True, splits=None):
        self._nr += 1
        kw = {}
        if skonto:
            kw.update(skonto_prozent=D('2.00'), skonto_betrag=D('23.80'), skonto_faellig_bis=date(2026, 4, 30))
        r = Rechnung.objects.create(
            objekt=self.objekt, kreditor=self.kreditor, rechnungsnummer='RE-001',
            dateiname='re001.pdf', sha256_hash=f'f8-{self.VARIANTE}-{self._nr}',
            rechnungsdatum=RECHNUNGSDATUM, betrag_netto=D('1000.00'), betrag_brutto=D(brutto), mwst_satz=D('19.00'),
            status=status, aufwandskonto=self.k50100 if aufwand else None,
            ist_gutschrift=gutschrift, erfasst_von=self.user, **kw,
        )
        for i, (konto, betrag) in enumerate(splits or []):
            RechnungSplitPosition.objects.create(rechnung=r, aufwandskonto=konto, betrag=D(betrag), position=i)
        return r

    def freigegeben(self, **kw):
        splits = kw.get('splits')
        r = self.rechnung(**kw)
        konto = None if splits else self.k50100
        return _freigeben(r, konto, self.user)

    def saldo(self, nr):
        haben = Buchung.objects.filter(haben_konto__kontonummer=nr, haben_konto__wirtschaftsjahr__objekt=self.objekt) \
            .aggregate(s=Sum('betrag'))['s'] or D('0')
        soll = Buchung.objects.filter(soll_konto__kontonummer=nr, soll_konto__wirtschaftsjahr__objekt=self.objekt) \
            .aggregate(s=Sum('betrag'))['s'] or D('0')
        return haben - soll

    def op(self, r):
        return KreditorOP.objects.get(rechnung=r)

    # Phase-1-Zeilen
    def p1(self, betrag='1190.00', gutschrift=False, datum='2026-03-10'):
        if gutschrift:
            return R('70001', '15900', betrag, 'entwurf', datum, 'ER-2026-00001', 'GS RE-001 / Test GmbH')
        return R('15900', '70001', betrag, 'entwurf', datum, 'ER-2026-00001', 'ER RE-001 / Test GmbH')

    # --- Phase 1: Freigabe -------------------------------------------------------------------------------
    def test_freigabe_normal(self):
        r = self.freigegeben()
        self.assertEqual(snapshot(), [self.p1()])
        self.assertEqual(r.status, 'freigegeben')
        self.assertEqual(r.aufwandskonto_id, self.k50100.id)
        b = Buchung.objects.get()
        self.assertEqual(r.op_buchung_id, b.id)
        self.assertIsNone(r.aufwand_buchung_id)
        self.assertIsNone(r.buchung_id)
        self.assertEqual(b.wirtschaftsjahr_id, self.wj.id)
        self.assertEqual(b.wirtschaftsjahr_nr, 2026)
        self.assertEqual(b.beleg_referenz, 'RE-001')
        self.assertEqual(b.erstellt_von_id, self.user.id)
        self.assertIsNone(b.kreditor_id)
        self.assertTrue(Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='70001').exists())
        op = self.op(r)
        self.assertEqual((op.betrag_ursprung, op.betrag_offen, op.status, op.faellig_ab, op.herkunft),
                         (D('1190.00'), D('1190.00'), 'offen', RECHNUNGSDATUM, 'eingangsrechnung'))
        self.assertEqual((op.buchung_id, op.zahlung_buchung_id, op.kreditor_id), (b.id, None, self.kreditor.id))

    def test_freigabe_gutschrift(self):
        r = self.freigegeben(gutschrift=True)
        self.assertEqual(snapshot(), [self.p1(gutschrift=True)])
        op = self.op(r)
        self.assertEqual((op.betrag_ursprung, op.betrag_offen, op.status), (D('-1190.00'), D('-1190.00'), 'offen'))

    def test_freigabe_mit_splits(self):
        r = self.freigegeben(splits=[(self.k50100, '700.00'), (self.k50200, '490.00')], aufwand=False)
        self.assertEqual(snapshot(), [self.p1()])
        self.assertEqual(r.aufwandskonto_id, self.k50100.id)   # erstes Split-Konto als Hauptkonto
        self.assertEqual(r.status, 'freigegeben')
        self.assertEqual(self.op(r).betrag_ursprung, D('1190.00'))

    def test_freigabe_mit_buchungsdatum_und_faelligkeit(self):
        r = self.rechnung()
        r.faelligkeitsdatum = date(2026, 4, 9)
        r.save(update_fields=['faelligkeitsdatum'])
        _freigeben(r, self.k50100, self.user, buchungsdatum=date(2026, 5, 2))
        self.assertEqual(snapshot(), [self.p1(datum='2026-05-02')])
        self.assertEqual(self.op(r).faellig_ab, date(2026, 4, 9))

    def test_freigabe_api(self):
        r = self.rechnung()
        if HAT_VORSTEUER_FELD and _ist_ust_objekt(self.objekt):
            Rechnung.objects.filter(pk=r.pk).update(vorsteuer_kz='nicht')
        c = APIClient()
        c.force_authenticate(self.user)
        resp = c.post(f'/api/v1/rechnungen/{r.id}/freigeben/', {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(snapshot(), [self.p1()])
        r.refresh_from_db()
        self.assertEqual(r.status, 'freigegeben')

    # --- Phase 2: Bezahlen -------------------------------------------------------------------------------
    def test_bezahlen_ohne_skonto(self):
        r = self.freigegeben()
        aufw, kred = rechnung_bezahlen(r, ZAHLDATUM, self.user)
        self.assertEqual(snapshot(), [
            self.p1(),
            R('50100', '15900', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
            R('70001', '13600', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
        ])
        r.refresh_from_db()
        self.assertEqual((r.status, r.skonto_genutzt, r.aufwand_buchung_id, r.buchung_id),
                         ('bezahlt', False, aufw.id, aufw.id))
        op = self.op(r)
        self.assertEqual((op.status, op.betrag_offen, op.zahlung_buchung_id), ('bezahlt', D('0.00'), kred.id))
        self.assertEqual((self.saldo('15900'), self.saldo('70001'), self.saldo('13600')),
                         (D('0'), D('0'), D('1190.00')))

    def test_bezahlen_mit_skonto_in_frist(self):
        r = self.freigegeben(skonto=True)
        rechnung_bezahlen(r, ZAHLDATUM, self.user)
        self.assertEqual(snapshot(), [
            self.p1(),
            R('50100', '15900', '1166.20', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
            R('70001', '13600', '1166.20', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
            R('70001', '15900', '23.80', 'festgeschrieben', '2026-04-15', 'KR-2026-00001',
              'Zahlung RE-001 / Test GmbH (Skonto 23.80)'),
        ])
        r.refresh_from_db()
        self.assertTrue(r.skonto_genutzt)
        self.assertEqual(self.op(r).betrag_offen, D('0.00'))
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))

    def test_bezahlen_nach_skontofrist(self):
        r = self.freigegeben(skonto=True)
        rechnung_bezahlen(r, date(2026, 5, 15), self.user)
        self.assertEqual(snapshot()[1:], [
            R('50100', '15900', '1190.00', 'festgeschrieben', '2026-05-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
            R('70001', '13600', '1190.00', 'festgeschrieben', '2026-05-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
        ])
        r.refresh_from_db()
        self.assertFalse(r.skonto_genutzt)

    def test_bezahlen_mit_splits_ignoriert_skonto(self):
        r = self.freigegeben(splits=[(self.k50100, '700.00'), (self.k50200, '490.00')], aufwand=False, skonto=True)
        aufw, kred = rechnung_bezahlen(r, ZAHLDATUM, self.user)
        self.assertEqual(snapshot()[1:], [
            R('50100', '15900', '700.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001',
              'Zahlung RE-001 / Test GmbH (Split 1/2)'),
            R('50200', '15900', '490.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001',
              'Zahlung RE-001 / Test GmbH (Split 2/2)'),
            R('70001', '13600', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
        ])
        r.refresh_from_db()
        self.assertEqual((r.status, r.skonto_genutzt, r.aufwand_buchung_id, r.buchung_id),
                         ('bezahlt', False, aufw.id, aufw.id))
        self.assertEqual(aufw.betrag, D('700.00'))
        self.assertEqual(self.op(r).zahlung_buchung_id, kred.id)
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))

    def test_bezahlen_gutschrift(self):
        r = self.freigegeben(gutschrift=True)
        rechnung_bezahlen(r, ZAHLDATUM, self.user)
        self.assertEqual(snapshot(), [
            self.p1(gutschrift=True),
            R('15900', '50100', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Gutschrift RE-001 / Test GmbH'),
            R('13600', '70001', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Gutschrift RE-001 / Test GmbH'),
        ])
        op = self.op(r)
        self.assertEqual((op.status, op.betrag_offen), ('bezahlt', D('0.00')))
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))

    def test_bezahlen_gutschrift_mit_splits(self):
        r = self.freigegeben(gutschrift=True, splits=[(self.k50100, '700.00'), (self.k50200, '490.00')], aufwand=False)
        rechnung_bezahlen(r, ZAHLDATUM, self.user)
        self.assertEqual(snapshot()[1:], [
            R('15900', '50100', '700.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001',
              'Gutschrift RE-001 / Test GmbH (Split 1/2)'),
            R('15900', '50200', '490.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001',
              'Gutschrift RE-001 / Test GmbH (Split 2/2)'),
            R('13600', '70001', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Gutschrift RE-001 / Test GmbH'),
        ])

    def test_bezahlen_api(self):
        r = self.freigegeben()
        c = APIClient()
        c.force_authenticate(self.user)
        resp = c.post(f'/api/v1/rechnungen/{r.id}/bezahlen/', {'buchungsdatum': '2026-04-15'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(snapshot()[1:], [
            R('50100', '15900', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
            R('70001', '13600', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
        ])
        resp = c.post(f'/api/v1/rechnungen/{r.id}/bezahlen/', {'buchungsdatum': '2026-04-15'}, format='json')
        self.assertEqual(resp.status_code, 400)   # bereits bezahlt

    # --- Phase 3: Bankabgang -----------------------------------------------------------------------------
    def test_bankabgang_normal(self):
        r = self.freigegeben()
        rechnung_bezahlen(r, ZAHLDATUM, self.user)
        r.refresh_from_db()
        bank_abgang_buchen(r, self.k18000, date(2026, 4, 16), self.user)
        self.assertEqual(snapshot()[3:], [
            R('13600', '18000', '1190.00', 'festgeschrieben', '2026-04-16', 'KR-2026-00002', 'Bankabgang RE-001 / Test GmbH'),
        ])
        self.assertEqual((self.saldo('13600'), self.saldo('18000')), (D('0.00'), D('1190.00')))

    def test_bankabgang_nach_skonto(self):
        r = self.freigegeben(skonto=True)
        rechnung_bezahlen(r, ZAHLDATUM, self.user)
        r.refresh_from_db()
        bank_abgang_buchen(r, self.k18000, date(2026, 4, 16), self.user)
        self.assertEqual(snapshot()[-1], R('13600', '18000', '1166.20', 'festgeschrieben', '2026-04-16',
                                           'KR-2026-00002', 'Bankabgang RE-001 / Test GmbH'))
        self.assertEqual(self.saldo('13600'), D('0.00'))

    def test_bankabgang_gutschrift(self):
        r = self.freigegeben(gutschrift=True)
        rechnung_bezahlen(r, ZAHLDATUM, self.user)
        r.refresh_from_db()
        bank_abgang_buchen(r, self.k18000, date(2026, 4, 16), self.user)
        self.assertEqual(snapshot()[-1], R('18000', '13600', '1190.00', 'festgeschrieben', '2026-04-16',
                                           'KR-2026-00002', 'Bankeingang Gutschrift RE-001 / Test GmbH'))

    def test_bankabgang_api(self):
        r = self.freigegeben()
        rechnung_bezahlen(r, ZAHLDATUM, self.user)
        c = APIClient()
        c.force_authenticate(self.user)
        resp = c.post(f'/api/v1/rechnungen/{r.id}/bankabgang/',
                      {'haben_konto_id': str(self.k18000.id), 'buchungsdatum': '2026-04-16'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(snapshot()[-1], R('13600', '18000', '1190.00', 'festgeschrieben', '2026-04-16',
                                           'KR-2026-00002', 'Bankabgang RE-001 / Test GmbH'))

    # --- SEPA-Zahllauf (rechnung_bezahlen ueber den Export) ----------------------------------------------
    def test_sepa_zahllauf_bezahlt_ueber_rechnung_bezahlen(self):
        r = self.freigegeben()
        c = APIClient()
        c.force_authenticate(self.user)
        resp = c.post('/api/v1/rechnungen/sepa-export/',
                      {'rechnung_ids': [str(r.id)], 'faelligkeitsdatum': '2026-04-15'}, format='json')
        self.assertEqual(resp.status_code, 200, getattr(resp, 'content', b'')[:300])
        self.assertNotIn('X-Buchungs-Fehler', resp)
        self.assertEqual(snapshot()[1:], [
            R('50100', '15900', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
            R('70001', '13600', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
        ])
        r.refresh_from_db()
        self.assertEqual(r.status, 'bezahlt')
        self.assertEqual(self.op(r).status, 'bezahlt')

    def test_sepa_zahllauf_mit_skonto(self):
        r = self.freigegeben(skonto=True)
        c = APIClient()
        c.force_authenticate(self.user)
        resp = c.post('/api/v1/rechnungen/sepa-export/',
                      {'rechnung_ids': [str(r.id)], 'faelligkeitsdatum': '2026-04-15'}, format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[1:]],
                         [('50100', '15900', '1166.20'), ('70001', '13600', '1166.20'), ('70001', '15900', '23.80')])

    # --- CAMT-Matching -----------------------------------------------------------------------------------
    def _umsatz(self, betrag, datum=ZAHLDATUM, **kw):
        return Kontoumsatz.objects.create(
            objekt=self.objekt, bankkonto=self.bankkonto, sha256_hash=f'f8-ku-{betrag}-{datum}-{self.VARIANTE}',
            betrag=D(betrag), buchungsdatum=datum, auftraggeber_name='Test GmbH',
            auftraggeber_iban=KREDITOR_IBAN, empfaenger_iban='DE07501900000300275532',
            verwendungszweck='RE-001', status='importiert', **kw,
        )

    def test_camt_matching_bezahlt_und_bankabgang(self):
        from apps.buchhaltung.services.camt_matching_service import buche_camt_dbit_kreditor
        r = self.freigegeben()
        ku = self._umsatz('-1190.00')
        ergebnis = buche_camt_dbit_kreditor(ku, self.user)
        self.assertEqual((ergebnis['matched'], ergebnis['gebucht']), (True, True))
        self.assertEqual(snapshot()[1:], [
            R('50100', '15900', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
            R('70001', '13600', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', 'Zahlung RE-001 / Test GmbH'),
            R('13600', '18000', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00002', 'Bankabgang RE-001 / Test GmbH'),
        ])
        ku.refresh_from_db()
        r.refresh_from_db()
        self.assertEqual((ku.status, r.status, self.op(r).status), ('gebucht', 'bezahlt', 'bezahlt'))
        self.assertEqual((self.saldo('15900'), self.saldo('70001'), self.saldo('13600')), (D('0'), D('0'), D('0')))

    # --- E-Banking: OP-Ausgleich ueber Kreditorkonto -> buche_aufwand_aus_schwebe ------------------------
    def _verbuche_op(self, ku, **kw):
        from apps.buchhaltung.services.ebanking_buchungs_service import verbuche
        return verbuche(ku, self.user, gegenkonto=Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='70001'), **kw)

    def test_ebanking_op_ausgleich_normal(self):
        r = self.freigegeben()
        self._verbuche_op(self._umsatz('-1190.00'))
        rows = snapshot(ohne_text=True)
        self.assertEqual(len(rows), 3)
        bank = rows[1]
        self.assertEqual(bank[:5], ('70001', '18000', '1190.00', 'festgeschrieben', '2026-04-15'))
        self.assertTrue(bank[5].startswith('EB-20260415-'))
        self.assertEqual(rows[2], R('50100', '15900', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', None))
        r.refresh_from_db()
        self.assertEqual(r.status, 'bezahlt')
        aufw = Buchung.objects.get(pk=r.aufwand_buchung_id)
        self.assertEqual(aufw.buchungstext, 'Aufwand RE-001 / Test GmbH — Auflösung 15900')
        self.assertEqual(r.buchung_id, aufw.id)
        self.assertEqual((self.op(r).status, self.op(r).betrag_offen), ('bezahlt', D('0.00')))
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))

    def test_ebanking_op_ausgleich_mit_splits(self):
        r = self.freigegeben(splits=[(self.k50100, '700.00'), (self.k50200, '490.00')], aufwand=False)
        self._verbuche_op(self._umsatz('-1190.00'))
        rows = snapshot()
        self.assertEqual([(z[0], z[1], z[2]) for z in rows[2:]], [('50100', '15900', '700.00'), ('50200', '15900', '490.00')])
        self.assertEqual(rows[2][9], 'Aufwand RE-001 / Test GmbH — Auflösung 15900 (Split 1/2)')
        self.assertEqual(rows[3][9], 'Aufwand RE-001 / Test GmbH — Auflösung 15900 (Split 2/2)')
        r.refresh_from_db()
        self.assertEqual(r.aufwand_buchung.betrag, D('700.00'))
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))

    def test_ebanking_op_ausgleich_gutschrift(self):
        r = self.freigegeben(gutschrift=True)
        op = self.op(r)
        self._verbuche_op(self._umsatz('1190.00'), kreditor_op_id=op.pk)
        rows = snapshot(ohne_text=True)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][:5], ('18000', '70001', '1190.00', 'festgeschrieben', '2026-04-15'))
        self.assertEqual(rows[2], R('15900', '50100', '1190.00', 'festgeschrieben', '2026-04-15', 'KR-2026-00001', None))
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))

    # --- Ausbuchung (BA 056) und Kreditor-Vortrag --------------------------------------------------------
    def test_ausbuchung_offener_kreditor_op(self):
        from apps.buchhaltung.services import kreditor_ausbuchung_service
        r = self.freigegeben()
        op = self.op(r)
        kreditor_ausbuchung_service.ausbuchen(
            objekt=self.objekt, op_nummern=[op.op_nummer], gegenkonto=self.k55900,
            buchungsdatum='2026-12-31', user=self.user,
        )
        b = Buchung.objects.get(beleg_referenz=f'KREDITOR-OP-AUSBUCHUNG-{op.op_nummer}')
        self.assertEqual((b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag, b.status, b.buchungsart.nr,
                          b.buchungsdatum, b.steuer_kz, b.ust_satz, b.kreditor_id),
                         ('70001', '55900', D('1190.00'), 'festgeschrieben', '056', date(2026, 12, 31), '', None,
                          self.kreditor.id))
        op.refresh_from_db()
        self.assertEqual(op.status, 'ausgebucht')
        self.assertEqual(Buchung.objects.count(), 2)

    def _jahresabrechnung(self):
        from apps.buchhaltung.models import Jahresabrechnung
        from apps.prozesse.models import Prozess
        prozess = Prozess.objects.create(prozess_typ='jahresabrechnung', objekt=self.objekt, gestartet_von=self.user)
        return Jahresabrechnung.objects.create(
            objekt=self.objekt, wirtschaftsjahr=self.wj, prozess=prozess, erstellt_von=self.user)

    def test_kreditor_vortrag_entwurf_nur_op(self):
        from apps.buchhaltung.services.jahresabrechnung import kreditor_vortrag_service
        r = self.freigegeben()
        op = self.op(r)
        ergebnis = kreditor_vortrag_service.vortrage_kreditor_ops(self._jahresabrechnung(), [op.op_nummer], self.user)
        self.assertEqual((ergebnis['anzahl'], ergebnis['anzahl_gebucht']), (1, 0))
        self.assertEqual(Buchung.objects.count(), 1)       # nur die Freigabebuchung
        op.refresh_from_db()
        self.assertEqual((op.vortrag_wj_id, op.status), (self.wj27.id, 'offen'))

    def test_kreditor_vortrag_festgeschriebene_ursprungsbuchung(self):
        from apps.buchhaltung.services.jahresabrechnung import kreditor_vortrag_service
        r = self.freigegeben()
        op = self.op(r)
        Buchung.objects.filter(pk=op.buchung_id).update(status='festgeschrieben')
        ergebnis = kreditor_vortrag_service.vortrage_kreditor_ops(self._jahresabrechnung(), [op.op_nummer], self.user)
        self.assertEqual((ergebnis['anzahl'], ergebnis['anzahl_gebucht']), (1, 1))
        rows = snapshot(ohne_text=True)[1:]
        self.assertEqual([(z[0], z[1], z[2], z[3], z[4], z[6], z[7]) for z in rows], [
            ('70001', '15900', '1190.00', 'festgeschrieben', '2026-12-31', '', None),
            ('15900', '70001', '1190.00', 'festgeschrieben', '2027-01-01', '', None),
        ])
        self.assertEqual([z[5] for z in rows], ['KV-2026-00001', 'KV-2027-00001'])

    # --- WKZ (P6): Bankabgang einer Wiederkehrenden Buchung ------------------------------------------------
    def test_wkz_bankabgang(self):
        from apps.buchhaltung.services.wkz.buchungs_service import verbuche_bankabgang
        from apps.buchhaltung.tests.test_wkz_buchung import _vorlage_und_op
        _vorlage, wkz_op = _vorlage_und_op(self.objekt, self.kreditor, self.user)
        ku = self._umsatz('-850.00', datum=date(2026, 4, 1))
        verbuche_bankabgang(wkz_op, ku, user=self.user)
        rows = snapshot(ohne_text=True)
        self.assertEqual(len(rows), 3)
        self.assertEqual([(z[0], z[1], z[2], z[3], z[4], z[6], z[7]) for z in rows], [
            ('50100', '70001', '570.00', 'festgeschrieben', '2026-04-01', '', None),
            ('50200', '70001', '280.00', 'festgeschrieben', '2026-04-01', '', None),
            ('70001', '18000', '850.00', 'festgeschrieben', '2026-04-01', '', None),
        ])
        self.assertEqual(len({z[5] for z in rows}), 1)
        self.assertEqual(self.saldo('70001'), D('0'))


class F8WegTest(F8Basis, TestCase):
    VARIANTE = 'weg'


class F8ZhOhneSteuerTest(F8Basis, TestCase):
    VARIANTE = 'zh_ohne'


class F8ZhMitSteuerAltrechnungTest(F8Basis, TestCase):
    VARIANTE = 'zh_mit'
