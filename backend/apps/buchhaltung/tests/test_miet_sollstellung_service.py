"""Stufe 3c: Anlage und Storno der Miet-Sollstellung (Buchungen, Snapshots, Idempotenz, Fehlerfaelle)."""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, MietSollstellung, OposSequenz
from apps.buchhaltung.services.miet_sollstellung_service import (
    SollstellungBereitsVorhanden, legt_miet_sollstellung_an, storniere_miet_sollstellung,
)
from apps.buchhaltung.tests.miet_basis import D, HEUTE, SERVICE, MietBasis, lege_objekt, lege_wj
from apps.konten.models import Konto
from apps.konten.services.personenkonto_service import baue_kontoauszug, saldi_je_personenkonto

FEB = date(2027, 2, 1)


def buchungen(ss, **filter_):
    return list(Buchung.objects.filter(miet_sollstellung=ss, **filter_).order_by('erstellt_am', 'id'))


def saldo(pk):
    return saldi_je_personenkonto([pk])[pk.id]


class SollMethodeTest(MietBasis):
    """7.1: pflichtig + Soll-Versteuerung."""

    def test_buchungen_1000_200_190_38_und_brutto_1428(self):
        mv = self.neuer_vertrag()
        ss = legt_miet_sollstellung_an(mv, FEB, user=self.user)

        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto),
                         (D('1200.00'), D('228.00'), D('1428.00')))
        self.assertEqual(ss.buchungsmethode, 'soll')
        bs = buchungen(ss)
        self.assertEqual(
            [(b.betrag, b.haben_konto.kontonummer, b.buchungsart.nr) for b in bs],
            [(D('1000.00'), '41500', '015'), (D('190.00'), '1776', '015'),
             (D('200.00'), '41600', '016'), (D('38.00'), '1776', '016')],
        )
        pk = mv.personenkonto
        for b in bs:
            self.assertIsNone(b.soll_konto)
            self.assertEqual(b.personenkonto_id, pk.id)
            self.assertEqual(b.status, 'festgeschrieben')
            self.assertEqual(b.buchungsdatum, FEB)
            self.assertEqual(b.belegnr, ss.opos_nr)
            self.assertEqual(b.wirtschaftsjahr_id, self.wj.id)
            self.assertEqual(b.steuer_kz, 'ust_pflichtig')
            self.assertEqual(b.ust_satz, D('19.00'))
            self.assertEqual(b.haben_konto.wirtschaftsjahr_id, self.wj.id)
            self.assertIsNone(b.storno_von_id)
        # Hauptbuch: Erloes + USt = netto + ust = Brutto-OP
        self.assertEqual(sum(b.betrag for b in bs), D('1428.00'))

    def test_saldo_mieterkonto_1428_rueckstand(self):
        mv = self.neuer_vertrag()
        legt_miet_sollstellung_an(mv, FEB, user=self.user)
        s = saldo(mv.personenkonto)
        self.assertEqual((s['soll'], s['haben']), (D('1428.00'), D('0')))
        self.assertEqual(s['saldo'], D('-1428.00'))   # Vorzeichen wie Eigentuemerkonto: negativ = Rueckstand
        self.assertEqual(s['soll_je_typ'], {'miete': D('1428.00')})

    def test_kopf_und_positionen_snapshot(self):
        mv = self.neuer_vertrag()
        ss = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertEqual((ss.typ, ss.periode, ss.leistung_von, ss.leistung_bis, ss.faellig_am),
                         ('miete', FEB, FEB, date(2027, 2, 28), FEB))
        self.assertEqual((ss.tage_anteil, ss.tage_monat), (28, 28))
        self.assertEqual((ss.umsatzsteuer_option, ss.ust_satz, ss.objekt_ust_pflichtig,
                          ss.versteuerung_objekt), (True, D('19.00'), True, 'soll'))
        self.assertEqual((ss.kaltmiete_monat, ss.nk_monat), (D('1000.00'), D('200.00')))
        self.assertEqual((ss.ist_betrag, ss.status_cached, ss.status), (D('0'), 'offen', 'offen'))
        self.assertEqual(ss.personenkonto_id, mv.personenkonto.id)
        self.assertEqual(ss.erstellt_von_id, self.user.id)
        self.assertEqual(len(ss.opos_nr), 15)
        pos = {p.ba.nr: p for p in ss.positionen.select_related('ba', 'erloeskonto', 'ust_konto')}
        self.assertEqual(set(pos), {'015', '016'})
        self.assertEqual((pos['015'].netto, pos['015'].ust_satz, pos['015'].ust_betrag, pos['015'].brutto),
                         (D('1000.00'), D('19.00'), D('190.00'), D('1190.00')))
        self.assertEqual(pos['016'].brutto, D('238.00'))
        self.assertEqual(pos['015'].erloeskonto.kontonummer, '41500')
        self.assertEqual(pos['016'].erloeskonto.kontonummer, '41600')
        self.assertEqual(pos['015'].ust_konto.kontonummer, '1776')
        self.assertEqual(pos['015'].erloeskonto.wirtschaftsjahr_id, self.wj.id)

    def test_teilmonat_beginn_16_april_faellig_ab_beginn(self):
        mv = self.neuer_vertrag(beginn=date(2027, 4, 16))
        ss = legt_miet_sollstellung_an(mv, date(2027, 4, 1), user=self.user)
        self.assertEqual(ss.summe_brutto, D('714.00'))
        self.assertEqual((ss.tage_anteil, ss.tage_monat), (15, 30))
        self.assertEqual((ss.leistung_von, ss.leistung_bis), (date(2027, 4, 16), date(2027, 4, 30)))
        self.assertEqual(ss.faellig_am, date(2027, 4, 16))
        self.assertEqual((ss.kaltmiete_monat, ss.nk_monat), (D('1000.00'), D('200.00')))  # voller Monatswert
        self.assertEqual([b.betrag for b in buchungen(ss)],
                         [D('500.00'), D('95.00'), D('100.00'), D('19.00')])
        self.assertEqual({b.buchungsdatum for b in buchungen(ss)}, {date(2027, 4, 16)})

    def test_schaltjahr_15_februar_2028(self):
        lege_wj(self.objekt, 2028)
        with mock.patch(f'{SERVICE}._heute', return_value=date(2028, 3, 1)):
            mv = self.neuer_vertrag(beginn=date(2028, 2, 15), nk='0.00')
            ss = legt_miet_sollstellung_an(mv, date(2028, 2, 1), user=self.user)
        self.assertEqual(ss.positionen.get().netto, D('517.24'))

    def test_ende_im_monat_teilmonat_bis_ende(self):
        mv = self.neuer_vertrag(ende=date(2027, 4, 10))
        ss = legt_miet_sollstellung_an(mv, date(2027, 4, 1), user=self.user)
        self.assertEqual((ss.leistung_von, ss.leistung_bis), (date(2027, 4, 1), date(2027, 4, 10)))
        self.assertEqual(ss.summe_brutto, D('476.00'))
        self.assertEqual(ss.faellig_am, date(2027, 4, 1))

    def test_beendet_mit_ende_im_monat_wird_teilmonat(self):
        mv = self.neuer_vertrag(ende=date(2027, 4, 10), status='beendet')
        ss = legt_miet_sollstellung_an(mv, date(2027, 4, 1), user=self.user)
        self.assertEqual(ss.leistung_bis, date(2027, 4, 10))
        self.assertEqual((ss.tage_anteil, ss.tage_monat), (10, 30))

    def test_gekuendigt_laeuft_bis_ende(self):
        mv = self.neuer_vertrag(ende=date(2027, 6, 30), status='gekuendigt')
        ss = legt_miet_sollstellung_an(mv, date(2027, 6, 1), user=self.user)
        self.assertEqual(ss.summe_brutto, D('1428.00'))
        with self.assertRaises(ValidationError):
            legt_miet_sollstellung_an(mv, date(2027, 7, 1), user=self.user)

    def test_rundung_je_position_in_der_anlage(self):
        mv = self.neuer_vertrag(kalt='100.03', nk='50.03')
        ss = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto),
                         (D('150.06'), D('28.52'), D('178.58')))
        self.assertEqual([b.betrag for b in buchungen(ss)],
                         [D('100.03'), D('19.01'), D('50.03'), D('9.51')])

    def test_staffel_am_monatsersten_greift(self):
        from apps.personen.models import Mietstaffel
        mv = self.neuer_vertrag(nk='0.00')
        Mietstaffel.objects.create(mietvertrag=mv, gueltig_ab=date(2027, 3, 1), kaltmiete=D('1100.00'))
        Mietstaffel.objects.create(mietvertrag=mv, gueltig_ab=date(2027, 6, 1), kaltmiete=D('1200.00'))
        erwartet = {2: '1000.00', 3: '1100.00', 5: '1100.00', 6: '1200.00', 7: '1200.00'}
        for monat, netto in erwartet.items():
            ss = legt_miet_sollstellung_an(mv, date(2027, monat, 1), user=self.user)
            self.assertEqual(ss.summe_netto, D(netto), f'Monat {monat}')
            self.assertEqual(ss.kaltmiete_monat, D(netto))

    def test_staffel_mitten_im_monat_bestandsdaten_fehler_keine_stille_rechnung(self):
        from apps.personen.models import Mietstaffel
        mv = self.neuer_vertrag(nk='0.00')
        Mietstaffel.objects.create(mietvertrag=mv, gueltig_ab=date(2027, 3, 15), kaltmiete=D('1100.00'))
        with self.assertRaises(ValidationError) as ctx:
            legt_miet_sollstellung_an(mv, date(2027, 3, 1), user=self.user)
        self.assertIn('Monatserster', ' '.join(ctx.exception.messages))
        self.assertFalse(MietSollstellung.objects.exists())
        self.assertFalse(Buchung.objects.exists())
        # die Folgeperiode ist eindeutig und wird gerechnet
        ss = legt_miet_sollstellung_an(mv, date(2027, 4, 1), user=self.user)
        self.assertEqual(ss.summe_netto, D('1100.00'))

    def test_steuerfreier_vertrag_im_soll_objekt(self):
        """7.2: nur Erloesbuchungen, steuer_kz ust_frei_4_12, ust_satz leer, kein 1776."""
        mv = self.neuer_vertrag(option=False)
        ss = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto),
                         (D('1200.00'), D('0.00'), D('1200.00')))
        self.assertEqual(ss.buchungsmethode, 'soll')
        bs = buchungen(ss)
        self.assertEqual([(b.betrag, b.haben_konto.kontonummer) for b in bs],
                         [(D('1000.00'), '41500'), (D('200.00'), '41600')])
        for b in bs:
            self.assertEqual(b.steuer_kz, 'ust_frei_4_12')
            self.assertIsNone(b.ust_satz)
            self.assertIsNone(b.soll_konto)
        self.assertFalse(any(p.ust_konto_id for p in ss.positionen.all()))
        self.assertTrue(all(p.ust_satz is None and p.ust_betrag == 0 for p in ss.positionen.all()))
        self.assertEqual(saldo(mv.personenkonto)['saldo'], D('-1200.00'))

    def test_steuerfreier_vertrag_braucht_kein_1776(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1776').delete()
        mv = self.neuer_vertrag(option=False)
        legt_miet_sollstellung_an(mv, FEB, user=self.user)   # kein Fehler


class IstMethodeTest(MietBasis):

    def test_ist_objekt_gleicher_op_und_saldo_aber_keine_buchung(self):
        objekt = lege_objekt('990402', versteuerung='ist')
        lege_wj(objekt)
        mv = self.neuer_vertrag(objekt=objekt)
        ss = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertEqual(ss.buchungsmethode, 'ist')
        self.assertEqual(ss.versteuerung_objekt, 'ist')
        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto),
                         (D('1200.00'), D('228.00'), D('1428.00')))
        self.assertEqual(ss.positionen.count(), 2)
        self.assertEqual(Buchung.objects.count(), 0)
        s = saldo(mv.personenkonto)
        self.assertEqual((s['soll'], s['saldo']), (D('1428.00'), D('-1428.00')))

    def test_ist_methode_mit_option_ersetzt_1776_in_positionen(self):
        objekt = lege_objekt('990402', versteuerung='ist')
        lege_wj(objekt)
        mv = self.neuer_vertrag(objekt=objekt)
        ss = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertTrue(all(p.ust_konto.kontonummer == '1776' for p in ss.positionen.select_related('ust_konto')))

    def test_objekt_ohne_steuer_1200_und_keine_buchung(self):
        objekt = lege_objekt('990403', pflichtig=False, versteuerung='ist')
        lege_wj(objekt, mit_ust=False)
        mv = self.neuer_vertrag(objekt=objekt, option=False)
        ss = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertEqual((ss.buchungsmethode, ss.objekt_ust_pflichtig), ('ist', False))
        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto),
                         (D('1200.00'), D('0.00'), D('1200.00')))
        self.assertEqual(Buchung.objects.count(), 0)
        self.assertEqual(saldo(mv.personenkonto)['saldo'], D('-1200.00'))

    def test_objekt_ohne_steuer_aber_versteuerung_soll_bleibt_ist(self):
        objekt = lege_objekt('990404', pflichtig=False, versteuerung='soll')
        lege_wj(objekt, mit_ust=False)
        mv = self.neuer_vertrag(objekt=objekt, option=False)
        ss = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertEqual(ss.buchungsmethode, 'ist')
        self.assertEqual(Buchung.objects.count(), 0)


class IdempotenzTest(MietBasis):

    def test_zweiter_aufruf_keine_dublette(self):
        mv = self.neuer_vertrag()
        ss = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        with self.assertRaises(SollstellungBereitsVorhanden) as ctx:
            legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertEqual(ctx.exception.sollstellung.pk, ss.pk)
        self.assertIsInstance(ctx.exception, ValidationError)
        self.assertEqual(MietSollstellung.objects.count(), 1)
        self.assertEqual(Buchung.objects.count(), 4)
        # OPOS-Nummer wurde durch den gescheiterten Versuch nicht verbraucht
        self.assertEqual(OposSequenz.objects.get(objekt=self.objekt).naechste_lfd_nr, 2)

    def test_andere_periode_und_anderer_vertrag_ok(self):
        mv, mv2 = self.neuer_vertrag(), self.neuer_vertrag()
        legt_miet_sollstellung_an(mv, FEB, user=self.user)
        legt_miet_sollstellung_an(mv, date(2027, 3, 1), user=self.user)
        legt_miet_sollstellung_an(mv2, FEB, user=self.user)
        self.assertEqual(MietSollstellung.objects.count(), 3)
        self.assertEqual(len({s.opos_nr for s in MietSollstellung.objects.all()}), 3)

    def test_neuanlage_nach_storno_moeglich(self):
        mv = self.neuer_vertrag()
        alt = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        storniere_miet_sollstellung(alt, self.user, 'Fehler')
        neu = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertNotEqual(alt.pk, neu.pk)
        self.assertNotEqual(alt.opos_nr, neu.opos_nr)
        self.assertEqual(MietSollstellung.objects.filter(storniert_am__isnull=True).count(), 1)
        # Saldo nur die neue Sollstellung
        self.assertEqual(saldo(mv.personenkonto)['saldo'], D('-1428.00'))
        self.assertEqual(Buchung.objects.count(), 12)   # 4 Original + 4 Gegen + 4 neu


class StornoTest(MietBasis):

    def setUp(self):
        super().setUp()
        self.mv = self.neuer_vertrag()
        self.ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)

    def _original_stand(self):
        return [(b.id, b.betrag, b.status, b.soll_konto_id, b.haben_konto_id, b.personenkonto_id,
                 b.buchungsdatum, b.storno_von_id, b.miet_sollstellung_id)
                for b in buchungen(self.ss, storno_von__isnull=True)]

    def test_gegenbuchungen_saldo_null_originale_unveraendert(self):
        vorher = self._original_stand()
        ss = storniere_miet_sollstellung(self.ss, self.user, 'falscher Betrag')

        self.assertIsNotNone(ss.storniert_am)
        self.assertEqual((ss.storniert_von_id, ss.storniert_grund, ss.status_cached, ss.status),
                         (self.user.id, 'falscher Betrag', 'storniert', 'storniert'))
        self.assertEqual(self.ss.status_cached, 'storniert')   # uebergebene Instanz nachgezogen
        self.assertEqual(self._original_stand(), vorher)

        gegen = buchungen(self.ss, storno_von__isnull=False)
        self.assertEqual(len(gegen), 4)
        originale = {b.id: b for b in buchungen(self.ss, storno_von__isnull=True)}
        for g in gegen:
            o = originale[g.storno_von_id]
            self.assertEqual(g.buchungsart.nr, '098')
            self.assertEqual(g.betrag, o.betrag)
            self.assertEqual(g.soll_konto_id, o.haben_konto_id)       # Beine vertauscht
            self.assertIsNone(g.haben_konto)
            self.assertEqual(g.personenkonto_id, o.personenkonto_id)
            self.assertEqual(g.miet_sollstellung_id, self.ss.id)
            self.assertEqual((g.steuer_kz, g.ust_satz), (o.steuer_kz, o.ust_satz))
            self.assertEqual(g.buchungsdatum, max(o.buchungsdatum, HEUTE))
            self.assertEqual(g.status, 'festgeschrieben')
            self.assertEqual(g.belegnr, self.ss.opos_nr)
        # Sachkonten gleichen sich aus
        for nr in ('41500', '41600', '1776'):
            konto = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer=nr)
            soll = sum(b.betrag for b in Buchung.objects.filter(soll_konto=konto))
            haben = sum(b.betrag for b in Buchung.objects.filter(haben_konto=konto))
            self.assertEqual(soll, haben, nr)

    def test_keine_pseudo_zahlung_saldo_null(self):
        storniere_miet_sollstellung(self.ss, self.user, 'x')
        s = saldo(self.mv.personenkonto)
        self.assertEqual((s['soll'], s['haben'], s['saldo']), (D('0'), D('0'), D('0')))
        auszug = baue_kontoauszug(self.mv.personenkonto)
        self.assertEqual(auszug['saldo_gesamt'], 0.0)
        self.assertEqual(len(auszug['positionen']), 1)
        self.assertTrue(auszug['positionen'][0]['storniert'])
        # keine Haben-Zeile aus der Gegenbuchung (Z2)
        self.assertEqual([p['typ'] for p in auszug['positionen']], ['sollstellung'])

    def test_storno_datum_nie_vor_originaldatum(self):
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 1, 5)):
            storniere_miet_sollstellung(self.ss, self.user, 'x')
        self.assertEqual({g.buchungsdatum for g in buchungen(self.ss, storno_von__isnull=False)}, {FEB})

    def test_storno_mit_ist_betrag_abgewiesen(self):
        MietSollstellung.objects.filter(pk=self.ss.pk).update(ist_betrag=D('100.00'))
        with self.assertRaises(ValidationError):
            storniere_miet_sollstellung(self.ss, self.user, 'x')
        self.ss.refresh_from_db()
        self.assertIsNone(self.ss.storniert_am)
        self.assertEqual(Buchung.objects.count(), 4)   # keine Gegenbuchung

    def test_doppeltes_storno_abgewiesen(self):
        storniere_miet_sollstellung(self.ss, self.user, 'x')
        with self.assertRaises(ValidationError):
            storniere_miet_sollstellung(self.ss, self.user, 'x')
        self.assertEqual(Buchung.objects.count(), 8)

    def test_storno_ist_methode_ohne_buchung(self):
        objekt = lege_objekt('990402', versteuerung='ist')
        lege_wj(objekt)
        mv = self.neuer_vertrag(objekt=objekt)
        ss = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        storniere_miet_sollstellung(ss, self.user, 'x')
        self.assertEqual(Buchung.objects.filter(objekt=objekt).count(), 0)
        self.assertEqual(saldo(mv.personenkonto)['saldo'], D('0'))

    def test_storno_ohne_konto_im_stornojahr_harter_fehler_ohne_teilzustand(self):
        with mock.patch(f'{SERVICE}._heute', return_value=date(2028, 1, 10)):
            with self.assertRaises(ValidationError):   # kein WJ 2028
                storniere_miet_sollstellung(self.ss, self.user, 'x')
        self.ss.refresh_from_db()
        self.assertIsNone(self.ss.storniert_am)
        self.assertEqual(Buchung.objects.count(), 4)

    def test_storno_im_folgejahr_bucht_in_dessen_konten(self):
        wj28 = lege_wj(self.objekt, 2028)
        with mock.patch(f'{SERVICE}._heute', return_value=date(2028, 1, 10)):
            storniere_miet_sollstellung(self.ss, self.user, 'x')
        for g in buchungen(self.ss, storno_von__isnull=False):
            self.assertEqual(g.wirtschaftsjahr_id, wj28.id)
            self.assertEqual(g.soll_konto.wirtschaftsjahr_id, wj28.id)
            self.assertEqual(g.buchungsdatum, date(2028, 1, 10))


class FehlerfaelleTest(MietBasis):

    def _fehler(self, mv, periode=FEB):
        with self.assertRaises(ValidationError) as ctx:
            legt_miet_sollstellung_an(mv, periode, user=self.user)
        self.assertEqual(MietSollstellung.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), 0)
        return ' '.join(ctx.exception.messages)

    def test_fehlendes_erloeskonto_41600(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='41600').delete()
        meldung = self._fehler(self.neuer_vertrag())
        self.assertIn('41600', meldung)

    def test_fehlendes_erloeskonto_41500(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='41500').delete()
        self.assertIn('41500', self._fehler(self.neuer_vertrag()))

    def test_fehlendes_1776_bei_option(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1776').delete()
        self.assertIn('1776', self._fehler(self.neuer_vertrag()))

    def test_konto_nur_im_anderen_wirtschaftsjahr_zaehlt_nicht(self):
        """Kein stiller Fallback auf ein anderes Jahr: 41500 gibt es nur 2026."""
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='41500').delete()
        wj26 = lege_wj(self.objekt, 2026)
        self.assertTrue(Konto.objects.filter(wirtschaftsjahr=wj26, kontonummer='41500').exists())
        self.assertIn('41500', self._fehler(self.neuer_vertrag()))

    def test_buchungsart_ohne_erloeskonto_default(self):
        from apps.buchhaltung.models import Buchungsart
        Buchungsart.objects.filter(nr='015').update(erloeskonto_default_nr='')
        self.assertIn('Erlöskonto', self._fehler(self.neuer_vertrag()))

    def test_abgeschlossenes_wirtschaftsjahr(self):
        self.wj.status = 'abgeschlossen'
        self.wj.save()
        self.assertIn('abgeschlossen', self._fehler(self.neuer_vertrag()))

    def test_wirtschaftsjahr_fehlt(self):
        mv = self.neuer_vertrag(beginn=date(2026, 1, 1))
        self.assertIn('Wirtschaftsjahr', self._fehler(mv, date(2026, 5, 1)))

    def test_option_mit_ust_satz_null(self):
        self.assertIn('fachlich klären', self._fehler(self.neuer_vertrag(satz='0.00')))

    def test_option_im_objekt_ohne_steuer(self):
        objekt = lege_objekt('990405', pflichtig=False, versteuerung='ist')
        lege_wj(objekt)
        mv = self.neuer_vertrag(objekt=objekt, option=False)
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.filter(pk=mv.pk).update(umsatzsteuer_option=True)   # Bestandsdaten-Schieflage
        with self.assertRaises(ValidationError):
            legt_miet_sollstellung_an(Mietvertrag.objects.get(pk=mv.pk), FEB, user=self.user)

    def test_nicht_numerische_objektnummer(self):
        objekt = lege_objekt('S0001')
        lege_wj(objekt)
        mv = self.neuer_vertrag(objekt=objekt)
        with self.assertRaises(ValidationError) as ctx:   # nicht ValueError aus luhn_pruefziffer
            legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertIn('Objektnummer muss numerisch sein', ' '.join(ctx.exception.messages))
        self.assertEqual(MietSollstellung.objects.count(), 0)
        self.assertFalse(OposSequenz.objects.filter(objekt=objekt).exists())

    def test_objektnummer_zu_lang(self):
        objekt = lege_objekt('1234567')
        lege_wj(objekt)
        mv = self.neuer_vertrag(objekt=objekt)
        with self.assertRaises(ValidationError):
            legt_miet_sollstellung_an(mv, FEB, user=self.user)

    def test_vertrag_beginnt_nach_der_periode(self):
        mv = self.neuer_vertrag(beginn=date(2027, 3, 1))
        self.assertIn('deckt', self._fehler(mv))

    def test_vertrag_endet_vor_der_periode(self):
        mv = self.neuer_vertrag(ende=date(2027, 1, 31))
        self.assertIn('deckt', self._fehler(mv))

    def test_ohne_personenkonto(self):
        mv = self.neuer_vertrag(mit_konto=False)
        self.assertIn('Mieterkonto', self._fehler(mv))

    def test_zeitfenster_folgemonat_ok_danach_nicht(self):
        lege_wj(self.objekt, 2028)
        mv = self.neuer_vertrag()
        legt_miet_sollstellung_an(mv, date(2028, 1, 1), user=self.user)   # heute = 15.12.2027 -> Folgemonat
        meldung = self._fehler_ohne_leerpruefung(mv, date(2028, 2, 1))
        self.assertIn('Zukunft', meldung)

    def _fehler_ohne_leerpruefung(self, mv, periode):
        with self.assertRaises(ValidationError) as ctx:
            legt_miet_sollstellung_an(mv, periode, user=self.user)
        return ' '.join(ctx.exception.messages)

    def test_rueckwirkende_periode_erlaubt(self):
        lege_wj(self.objekt, 2026)
        mv = self.neuer_vertrag(beginn=date(2026, 1, 1))
        legt_miet_sollstellung_an(mv, date(2026, 5, 1), user=self.user)

    def test_periode_kein_monatserster(self):
        self.assertIn('Monatserster', self._fehler(self.neuer_vertrag(), date(2027, 2, 15)))

    def test_weg_objekt_abgewiesen(self):
        weg = lege_objekt('990406', typ='WEG', pflichtig=False, versteuerung='ist')
        lege_wj(weg, mit_ust=False)
        mv = self.neuer_vertrag(objekt=weg, option=False, mit_konto=False)
        with self.assertRaises(ValidationError) as ctx:
            legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertIn('WEG', ' '.join(ctx.exception.messages))

    def test_nullbetrag_wird_nicht_angelegt(self):
        mv = self.neuer_vertrag(kalt='0.00', nk='0.00')
        self.assertIn('0,00', self._fehler(mv))

    def test_user_pflicht(self):
        with self.assertRaises(ValidationError):
            legt_miet_sollstellung_an(self.neuer_vertrag(), FEB)

    def test_kein_teilzustand_wenn_buchen_scheitert(self):
        """Scheitert die Buchung mitten in der Anlage, bleibt weder Kopf noch Buchung zurueck."""
        mv = self.neuer_vertrag()
        original = Buchung.objects.create
        aufrufe = []

        def explodiert(**kw):
            aufrufe.append(1)
            if len(aufrufe) == 3:
                raise ValidationError('Testfehler beim dritten Buchen')
            return original(**kw)

        with mock.patch.object(Buchung.objects, 'create', side_effect=explodiert):
            with self.assertRaises(ValidationError):
                legt_miet_sollstellung_an(mv, FEB, user=self.user)
        self.assertEqual(len(aufrufe), 3)
        self.assertEqual(MietSollstellung.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), 0)
        # auch die OPOS-Sequenz (in derselben Transaktion angelegt) ist zurueckgerollt
        self.assertFalse(OposSequenz.objects.filter(objekt=self.objekt).exists())


class SnapshotTest(MietBasis):

    def test_vertragsaenderung_nach_lauf_aendert_sollstellung_nicht_und_nk_wirkt_nur_voraus(self):
        mv = self.neuer_vertrag()
        feb = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        mv.nebenkosten_vorauszahlung = D('250.00')
        mv.full_clean(exclude=['vertragsnummer'])   # NK-VZ bleibt aenderbar
        mv.save()
        feb.refresh_from_db()
        self.assertEqual((feb.nk_monat, feb.summe_brutto), (D('200.00'), D('1428.00')))
        maerz = legt_miet_sollstellung_an(mv, date(2027, 3, 1), user=self.user)
        self.assertEqual((maerz.nk_monat, maerz.summe_netto, maerz.summe_brutto),
                         (D('250.00'), D('1250.00'), D('1487.50')))
        self.assertEqual(feb.positionen.get(ba__nr='016').netto, D('200.00'))

    def test_objekt_aenderung_nach_sollstellung_snapshot_bleibt(self):
        mv = self.neuer_vertrag()
        ss = legt_miet_sollstellung_an(mv, FEB, user=self.user)
        from apps.objekte.models import Objekt
        Objekt.objects.filter(pk=self.objekt.pk).update(versteuerung='ist')   # am Modell vorbei
        ss.refresh_from_db()
        self.assertEqual((ss.versteuerung_objekt, ss.buchungsmethode), ('soll', 'soll'))


class JournalNullBeinTest(MietBasis):
    """Einseitige Buchungen (soll_konto/haben_konto None) in Journal, Kontoblatt, CSV-Export."""

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.get(username='miet-test'))
        self.mv = self.neuer_vertrag()
        self.ss = legt_miet_sollstellung_an(self.mv, FEB, user=self.user)

    def test_csv_export_mit_leerem_konto_bein(self):
        resp = self.client.get('/api/v1/buchungen/export-csv/', {'objekt': str(self.objekt.id)})
        self.assertEqual(resp.status_code, 200)
        zeilen = resp.content.decode('utf-8-sig').strip().splitlines()
        self.assertEqual(len(zeilen), 1 + 4)
        self.assertTrue(any('41500' in z for z in zeilen))

    def test_journal_liste_200(self):
        resp = self.client.get('/api/v1/buchungen/', {'objekt': str(self.objekt.id)})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_kontoblatt_sachkonto_vor_und_nach_storno(self):
        konto = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='41500')
        resp = self.client.get(f'/api/v1/konten/{konto.id}/kontoauszug/')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data['saldo_gesamt'], -1000.0)   # Haben-Buchung (Erloes)
        self.assertIn('5000', resp.data['positionen'][0]['gegenkonto'])   # Personenkonto als Gegenkonto
        storniere_miet_sollstellung(self.ss, self.user, 'x')
        resp = self.client.get(f'/api/v1/konten/{konto.id}/kontoauszug/')
        self.assertEqual(resp.data['saldo_gesamt'], 0.0)
        self.assertEqual(len(resp.data['positionen']), 2)

    def test_bebuchte_konten_saldo_null_nach_storno(self):
        storniere_miet_sollstellung(self.ss, self.user, 'x')
        resp = self.client.get('/api/v1/konten/bebuchte/', {'objekt': str(self.objekt.id)})
        self.assertEqual(resp.status_code, 200, resp.content)
        nummern = {k['kontonummer']: k for k in resp.data}
        self.assertEqual(set(nummern), {'41500', '41600', '1776'})
        for k in nummern.values():
            self.assertEqual(k['saldo'], 0.0)
            self.assertGreater(k['soll_summe'], 0.0)

    def test_manuelles_stornieren_einer_miet_buchung_ueber_journal_gesperrt(self):
        b = buchungen(self.ss)[0]
        resp = self.client.post(f'/api/v1/buchungen/{b.id}/stornieren/')
        self.assertEqual(resp.status_code, 400, resp.content)
        b.refresh_from_db()
        self.assertEqual(b.status, 'festgeschrieben')
        self.assertEqual(Buchung.objects.count(), 4)

    def test_buchung_api_setzt_miet_sollstellung_nicht(self):
        konto = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='41500')
        resp = self.client.post('/api/v1/buchungen/', {
            'objekt': str(self.objekt.id), 'betrag': '5.00', 'haben_konto': str(konto.id),
            'buchungsdatum': '2027-02-02', 'miet_sollstellung': str(self.ss.id),
        }, format='json')
        if resp.status_code == 201:
            self.assertIsNone(Buchung.objects.get(pk=resp.data['id']).miet_sollstellung_id)
