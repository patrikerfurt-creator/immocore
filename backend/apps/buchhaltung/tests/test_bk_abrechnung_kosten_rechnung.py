"""Phase 6b-1: Netto/USt/Brutto je Kostenbuchung aus dem Beleg (Herleitung 5b/5c) - echte Buchungen ueber Freigabe und Bezahlen.

Zahlenbasis wie 5b/5c: 1000,00 netto + 19 % = 1190,00 brutto (USt 190,00); Skonto 2 % = 23,80.
Was auf dem Aufwandskonto steht: '' / 'nicht' = brutto; 'voll' = netto; 'anteilig' = brutto minus abziehbare Vorsteuer (40 %: 1114,00).
Die Position traegt immer BELEGWERTE (netto 1000, USt 190, brutto 1190), unabhaengig davon, wie der Vermieter die Vorsteuer behandelt hat.
"""
from datetime import date

from apps.buchhaltung.models import BKKostenart, BKKostenzuordnung, Buchung, VorsteuerAusgleich
from apps.buchhaltung.services.bk_kostenermittlung_service import ermittle_kostenpositionen
from apps.buchhaltung.tests.miet_basis import D
from apps.rechnungen.models import RechnungSplitPosition, Rechnung
from apps.rechnungen.services.rechnung_zahlung_service import buche_aufwand_aus_schwebe, rechnung_bezahlen
from apps.rechnungen.tests.test_vorsteuer_anteilig_buchung import SPLITS_19_7, AnteiligBasis
from apps.rechnungen.tests.test_vorsteuer_kreditor import VorsteuerBasis, ZDATUM

VON, BIS = date(2027, 1, 1), date(2027, 12, 31)


class ZuordnungenMixin:

    def setUp(self):
        super().setUp()
        for nr, code in (('50100', 'hauswart'), ('50200', 'strassenreinigung_muell')):
            BKKostenzuordnung.objects.create(
                objekt=self.objekt, kontonummer=nr, kostenart=BKKostenart.objects.get(code=code), schluessel_art='einheiten', gueltig_ab=date(2027, 1, 1),
            )

    def kosten(self, von=VON, bis=BIS):
        return ermittle_kostenpositionen(self.objekt, von, bis)

    def pos(self, e, konto='50100'):
        treffer = [p for p in e.positionen if p['kontonummer'] == konto]
        self.assertEqual(len(treffer), 1, f'{konto}: {[p["kontonummer"] for p in e.positionen]}')
        return treffer[0]

    @staticmethod
    def werte(p):
        return p['betrag_netto'], p['ust_beleg'], p['betrag_brutto']

    def gezahlt(self, datum=ZDATUM, **kw):
        r = self.freigeben(**kw)
        rechnung_bezahlen(r, datum, self.user)
        r.refresh_from_db()
        return r

    def alt_gebucht(self, ust='190.00', header=True, datum=ZDATUM):
        """Rechnung mit Kennzeichen '' (Altbestand), nur die Aufwandsbuchung (brutto), wie ``buche_aufwand_aus_schwebe`` sie anlegt.

        ``ust=None``: kein USt-Betrag am Beleg (Netto/Brutto im Kopf bleiben); ``header=False``: auch Netto im Kopf fehlt."""
        r = self.rechnung(kz='', ust='190.00')
        if ust is None:
            Rechnung.objects.filter(pk=r.pk).update(ust_betrag=None)
        if not header:
            Rechnung.objects.filter(pk=r.pk).update(betrag_netto=None, ust_betrag=None)
        r.refresh_from_db()
        buche_aufwand_aus_schwebe(r, datum, self.user)
        r.refresh_from_db()
        return r


class BelegwerteTest(ZuordnungenMixin, VorsteuerBasis):

    def test_voll_aufwand_ist_netto_position_hat_belegwerte(self):
        r = self.gezahlt()
        self.assertEqual(r.aufwand_buchung.betrag, D('1000.00'))
        p = self.pos(self.kosten())
        self.assertEqual(self.werte(p), (D('1000.00'), D('190.00'), D('1190.00')))
        self.assertEqual(p['vorsteuer_kz_info'], 'voll')
        self.assertEqual(p['herkunft']['buchungen'][0]['rechnung_id'], str(r.pk))
        self.assertEqual(p['herkunft']['buchungen'][0]['gebucht'], '1000.00')

    def test_nicht_aufwand_ist_brutto_position_hat_dieselben_belegwerte(self):
        r = self.gezahlt(kz='nicht')
        self.assertEqual(r.aufwand_buchung.betrag, D('1190.00'))
        p = self.pos(self.kosten())
        self.assertEqual(self.werte(p), (D('1000.00'), D('190.00'), D('1190.00')))
        self.assertEqual(p['vorsteuer_kz_info'], 'nicht')

    def test_skonto_voll(self):
        r = self.gezahlt(skonto=('2.00', '23.80'))
        self.assertEqual(r.aufwand_buchung.betrag, D('980.00'))
        self.assertEqual(self.werte(self.pos(self.kosten())), (D('980.00'), D('186.20'), D('1166.20')))

    def test_skonto_nicht(self):
        r = self.gezahlt(kz='nicht', skonto=('2.00', '23.80'))
        self.assertEqual(r.aufwand_buchung.betrag, D('1166.20'))
        self.assertEqual(self.werte(self.pos(self.kosten())), (D('980.00'), D('186.20'), D('1166.20')))

    def test_gutschrift_voll_negativ(self):
        self.gezahlt(gutschrift=True)
        self.assertEqual(self.werte(self.pos(self.kosten())), (D('-1000.00'), D('-190.00'), D('-1190.00')))

    def test_gutschrift_nicht_negativ(self):
        self.gezahlt(gutschrift=True, kz='nicht')
        self.assertEqual(self.werte(self.pos(self.kosten())), (D('-1000.00'), D('-190.00'), D('-1190.00')))

    def test_splits_voll_je_konto(self):
        r = self.gezahlt(splits=[(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')], kz='voll')
        e = self.kosten()
        self.assertEqual(self.werte(self.pos(e, '50100')), (D('500.00'), D('95.00'), D('595.00')))
        self.assertEqual(self.werte(self.pos(e, '50200')), (D('100.00'), D('7.00'), D('107.00')))
        self.assertEqual({x['rechnung_id'] for p in e.positionen for x in p['herkunft']['buchungen']}, {str(r.pk)})

    def test_splits_nicht_auch_die_schwesterbuchung_findet_die_rechnung(self):
        r = self.gezahlt(splits=[(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')], kz='nicht')
        self.assertEqual(r.aufwand_buchung.betrag, D('595.00'))                     # nur die erste Splitbuchung ist an der Rechnung verlinkt
        e = self.kosten()
        self.assertEqual(self.werte(self.pos(e, '50100')), (D('500.00'), D('95.00'), D('595.00')))
        self.assertEqual(self.werte(self.pos(e, '50200')), (D('100.00'), D('7.00'), D('107.00')))
        self.assertEqual([x['rechnung_id'] for x in self.pos(e, '50200')['herkunft']['buchungen']], [str(r.pk)])
        self.assertEqual(e.ohne_beleg_ust, [])

    def test_splits_nicht_ohne_ust_je_split_ratio_aus_dem_kopf(self):
        r = self.rechnung(kz='nicht', splits=[(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')])
        RechnungSplitPosition.objects.filter(rechnung=r).update(ust_betrag=None, ust_satz=None)
        Rechnung.objects.filter(pk=r.pk).update(ust_betrag=None)
        r.refresh_from_db()
        self.assertEqual((r.betrag_netto, r.betrag_brutto), (D('600.00'), D('702.00')))
        from apps.rechnungen.services.rechnung_op_service import rechnung_freigeben
        rechnung_freigeben(r, None, self.user, vorsteuer_kz='nicht')
        rechnung_bezahlen(r, ZDATUM, self.user)
        e = self.kosten()
        self.assertEqual(self.werte(self.pos(e, '50100')), (D('508.55'), D('86.45'), D('595.00')))
        self.assertEqual(self.werte(self.pos(e, '50200')), (D('91.45'), D('15.55'), D('107.00')))
        self.assertEqual(sum(p['betrag_netto'] for p in e.positionen), D('600.00'))
        self.assertEqual(e.ohne_beleg_ust, [])

    def test_altbestand_leeres_kennzeichen_mit_ust_im_kopf(self):
        r = self.alt_gebucht()
        self.assertEqual(r.aufwand_buchung.betrag, D('1190.00'))
        p = self.pos(self.kosten())
        self.assertEqual(self.werte(p), (D('1000.00'), D('190.00'), D('1190.00')))
        self.assertEqual(p['vorsteuer_kz_info'], 'keine')

    def test_altbestand_ohne_ust_betrag_aber_netto_und_brutto_im_kopf(self):
        self.alt_gebucht(ust=None)
        self.assertEqual(self.werte(self.pos(self.kosten())), (D('1000.00'), D('190.00'), D('1190.00')))

    def test_altbestand_ohne_jede_ust_angabe_ist_netto_gleich_brutto_mit_warnung(self):
        r = self.alt_gebucht(ust=None, header=False)
        e = self.kosten()
        p = self.pos(e)
        self.assertEqual(self.werte(p), (D('1190.00'), D('0.00'), D('1190.00')))
        self.assertEqual([(t['buchung_id'], t['grund']) for t in e.ohne_beleg_ust], [(r.aufwand_buchung_id, 'beleg_ohne_ust')])
        self.assertTrue(p['herkunft']['buchungen'][0]['beleg_ust_unbekannt'])

    def test_mehrere_rechnungen_auf_einem_konto_summieren_und_sind_gemischt(self):
        self.gezahlt(kz='voll')
        self.gezahlt(kz='nicht', datum=date(2027, 5, 20))
        p = self.pos(self.kosten())
        self.assertEqual(self.werte(p), (D('2000.00'), D('380.00'), D('2380.00')))
        self.assertEqual(p['vorsteuer_kz_info'], 'gemischt')

    def test_beleg_und_buchung_ohne_beleg_gemischt(self):
        self.gezahlt(kz='voll')
        Buchung.objects.create(objekt=self.objekt, soll_konto=self.k50100, haben_konto=self.k15900, betrag=D('50.00'), buchungsdatum=date(2027, 6, 1),
                               status='festgeschrieben', wirtschaftsjahr=self.wj)
        e = self.kosten()
        p = self.pos(e)
        self.assertEqual(self.werte(p), (D('1050.00'), D('190.00'), D('1240.00')))
        self.assertEqual((p['vorsteuer_kz_info'], len(e.ohne_beleg_ust)), ('gemischt', 1))

    def test_zahlungsdatum_bestimmt_den_zeitraum_nicht_das_rechnungsdatum(self):
        self.gezahlt(datum=date(2028, 1, 10))                                  # Rechnung 2027, bezahlt 2028
        self.assertEqual(self.kosten().positionen, [])

    def test_storno_der_aufwandsbuchung_im_selben_zeitraum(self):
        r = self.gezahlt()
        self.storno(r.aufwand_buchung, date(2027, 4, 20))
        self.assertEqual(self.kosten().positionen, [])

    def test_storno_im_folgequartal_nimmt_die_belegwerte_der_rechnung_mit(self):
        r = self.gezahlt()
        self.storno(r.aufwand_buchung, date(2027, 8, 1))
        q2 = self.kosten(date(2027, 4, 1), date(2027, 6, 30))
        q3 = self.kosten(date(2027, 7, 1), date(2027, 9, 30))
        self.assertEqual(self.werte(self.pos(q2)), (D('1000.00'), D('190.00'), D('1190.00')))
        self.assertEqual(self.werte(self.pos(q3)), (D('-1000.00'), D('-190.00'), D('-1190.00')))

    def storno(self, original, datum):
        Buchung.objects.filter(pk=original.pk).update(status='storniert')
        return Buchung.objects.create(
            objekt=self.objekt, soll_konto=original.haben_konto, haben_konto=original.soll_konto, betrag=original.betrag, buchungsdatum=datum,
            status='festgeschrieben', storno_von=original, wirtschaftsjahr=self.wj,
        )

    def test_ohne_zuordnung_wird_die_rechnung_nicht_umgelegt(self):
        BKKostenzuordnung.objects.filter(kontonummer='50100').delete()
        self.gezahlt()
        e = self.kosten()
        self.assertEqual(e.positionen, [])
        self.assertEqual([(k['kontonummer'], k['betrag_netto'], k['betrag_ust'], k['betrag_brutto']) for k in e.nicht_umgelegt],
                         [('50100', D('1000.00'), D('190.00'), D('1190.00'))])


class AnteiligKostenTest(ZuordnungenMixin, AnteiligBasis):
    """'anteilig' (40 %): Aufwand = brutto - abziehbare Vorsteuer (1114,00); die Belegwerte bleiben 1000/190/1190."""

    def test_anteilig_ohne_skonto(self):
        r = self.anteilig()
        self.bezahlen(r)
        self.assertEqual(r.aufwand_buchung.betrag, D('1114.00'))
        p = self.pos(self.kosten())
        self.assertEqual(self.werte(p), (D('1000.00'), D('190.00'), D('1190.00')))
        self.assertEqual(p['vorsteuer_kz_info'], 'anteilig')

    def test_anteilig_mit_skonto(self):
        r = self.anteilig(skonto=('2.00', '23.80'))
        self.bezahlen(r)
        self.assertEqual(r.aufwand_buchung.betrag, D('1091.72'))
        self.assertEqual(self.werte(self.pos(self.kosten())), (D('980.00'), D('186.20'), D('1166.20')))

    def test_anteilig_splits(self):
        r = self.anteilig(splits=SPLITS_19_7(self))
        self.bezahlen(r)
        e = self.kosten()
        self.assertEqual(self.werte(self.pos(e, '50100')), (D('500.00'), D('95.00'), D('595.00')))
        self.assertEqual(self.werte(self.pos(e, '50200')), (D('100.00'), D('7.00'), D('107.00')))

    def test_anteilig_gutschrift(self):
        r = self.anteilig(gutschrift=True)
        self.bezahlen(r)
        self.assertEqual(self.werte(self.pos(self.kosten())), (D('-1000.00'), D('-190.00'), D('-1190.00')))

    def test_jahresausgleich_beine_zaehlen_nicht_und_werden_gemeldet(self):
        r = self.anteilig()
        self.bezahlen(r)
        ausgleich = VorsteuerAusgleich.objects.create(
            objekt=self.objekt, jahr=2027, schluessel_endgueltig=self.schluessel, quote_endgueltig=D('45.00'), status='verbucht', vorschau_hash='x' * 64,
            summe_vst_gebucht=D('76.00'), summe_vst_soll=D('85.50'), summe_differenz=D('9.50'), anzahl_rechnungen=1, belegnr='VSTA-2027-T-01',
            erstellt_von=self.user,
        )
        Buchung.objects.create(
            objekt=self.objekt, soll_konto=self.k1576, haben_konto=self.k50100, betrag=D('9.50'), buchungsdatum=date(2027, 12, 31), status='festgeschrieben',
            steuer_kz='vorsteuer', ust_satz=D('19.00'), vorsteuer_ausgleich=ausgleich, wirtschaftsjahr=self.wj,
        )
        e = self.kosten()
        self.assertEqual(self.werte(self.pos(e)), (D('1000.00'), D('190.00'), D('1190.00')))              # unveraendert
        self.assertEqual([(h['code'], h['anzahl'], h['summe']) for h in e.hinweise if h['code'] == 'vorsteuer_ausgleich_ausgeschlossen'],
                         [('vorsteuer_ausgleich_ausgeschlossen', 1, D('-9.50'))])
