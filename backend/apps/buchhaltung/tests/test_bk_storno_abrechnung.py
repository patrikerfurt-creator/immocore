"""Phase 6c-3: Storno der BK-Abrechnung (``storniere_abrechnung``) - immer die ganze Kette, Gegenbuchungen vollstaendig und mit gleichen Schluesseln, Sperren bei bezahlt/verrechnet (G10),
Schalter, Atomaritaet, Neuabrechnung danach (G9).

Version 1 wird zum 15.01.2028 verbucht, der Storno am 01.02.2028 gebucht (Gegenbuchungen dann zu diesem Datum: max(Original, heute)).
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import override_settings

from apps.buchhaltung.models import Buchung, MietBKAbrechnung, MietSollstellung, MietZahlung
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an, storniere_miet_sollstellung
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung, storniere_miet_zahlung, verrechne_guthaben
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D1, D2, KorrekturBasis
from apps.buchhaltung.tests.bk_verbuchen_basis import V2_ALT_GS
from apps.personen.models import Mietvertrag

GRUND = 'Falsche Kosten erfasst'


class StornoBasis(KorrekturBasis):

    def storno(self, abr, grund=GRUND, datum=D2):
        self.heute.return_value = datum
        return verbuchung.storniere_abrechnung(abr.pk, self.user, grund)

    def pruefe_gegenbuchungen_vollstaendig(self, originale_qs, datum=D2):
        """Zu JEDER Originalbuchung genau eine Gegenbuchung: BA 098, ``storno_von``, Beine vertauscht, gleicher Betrag/Beleg/Steuerschluessel/Satz, Datum max(Original, heute)."""
        originale = list(originale_qs.filter(storno_von__isnull=True).select_related('soll_konto', 'haben_konto'))
        self.assertTrue(originale)
        for o in originale:
            gegen = list(Buchung.objects.filter(storno_von=o).select_related('soll_konto', 'haben_konto', 'buchungsart'))
            self.assertEqual(len(gegen), 1, o.buchungstext)
            g = gegen[0]
            self.assertEqual((g.buchungsart.nr, g.betrag, g.belegnr, g.steuer_kz, g.ust_satz, g.personenkonto_id, g.status, g.buchungsdatum),
                             ('098', o.betrag, o.belegnr, o.steuer_kz, o.ust_satz, o.personenkonto_id, 'festgeschrieben', max(o.buchungsdatum, datum)))
            self.assertEqual((self.seite(g.soll_konto), self.seite(g.haben_konto)), (self.seite(o.haben_konto), self.seite(o.soll_konto)))
            self.assertEqual((g.miet_sollstellung_id, g.miet_zahlung_id), (o.miet_sollstellung_id, o.miet_zahlung_id))
            self.assertEqual(g.wirtschaftsjahr.jahr, g.buchungsdatum.year)
            if g.soll_konto is not None:
                self.assertEqual(g.soll_konto.wirtschaftsjahr_id, g.wirtschaftsjahr_id)               # Konten streng im Wirtschaftsjahr des Stornodatums
            if g.haben_konto is not None:
                self.assertEqual(g.haben_konto.wirtschaftsjahr_id, g.wirtschaftsjahr_id)


class StornoV1UnbezahltTest(StornoBasis):
    """G9: Storno von V1 (Soll, unbezahlt): Gegenbuchungen BA 098 zu max(D, heute), Abrechnung storniert, danach neue Abrechnung moeglich."""

    def setUp(self):
        super().setUp()
        self.abr = self.verbuchte_v1()
        self.ss1 = self.sollstellungen(self.v1)[0]
        self.ss2 = self.sollstellungen(self.v2)[0]
        self.zeilen_vorher = self.alle_zeilen(self.v1)
        self.ergebnis = self.storno(self.abr)

    def test_kopf_storniert(self):
        abr = MietBKAbrechnung.objects.get(pk=self.abr.pk)
        self.assertEqual((abr.status, abr.storniert_von, abr.storno_grund), ('storniert', self.user, GRUND))
        self.assertIsNotNone(abr.storniert_am)
        self.assertEqual(self.ergebnis.pk, self.abr.pk)
        self.assertEqual(self.ergebnis.status, 'storniert')

    def test_sollstellungen_storniert(self):
        for ss in (self.ss1, self.ss2):
            ss.refresh_from_db()
            self.assertEqual((ss.status_cached, ss.storniert_von, ss.storniert_grund), ('storniert', self.user, GRUND))
            self.assertIsNotNone(ss.storniert_am)

    def test_gegenbuchungen_ba_098_vertauscht_zum_stornodatum(self):
        opos = self.ss1.opos_nr
        gegen = [self.zeile(b) for b in Buchung.objects.filter(miet_sollstellung=self.ss1, storno_von__isnull=False).select_related('soll_konto', 'haben_konto', 'buchungsart')
                 .order_by('erstellt_am', 'id')]
        self.assertEqual(gegen, [
            ('41610', 'PK', D('200.00'), 'ust_pflichtig', D('19.00'), '098', D2, opos),
            ('1776', 'PK', D('38.00'), 'ust_pflichtig', D('19.00'), '098', D2, opos),
        ])
        self.pruefe_gegenbuchungen_vollstaendig(Buchung.objects.filter(miet_sollstellung__in=[self.ss1, self.ss2]))

    def test_steuerfreier_vertrag_gegenbuchung_ust_frei(self):
        gegen = Buchung.objects.get(miet_sollstellung=self.ss2, storno_von__isnull=False)
        self.assertEqual(self.zeile(gegen), ('41610', 'PK', D('180.00'), 'ust_frei_4_12', None, '098', D2, self.ss2.opos_nr))

    def test_summe_je_konto_ist_null_und_saldo_null(self):
        for v in (self.v1, self.v2):
            self.assertEqual({k: x for k, x in self.konten_summen(v).items() if x != 0}, {})
            self.assertEqual(self.pk_saldo(v), D('0.00'))
        self.assertEqual(len(self.alle_zeilen(self.v1)), len(self.zeilen_vorher) + 2)               # Originale bleiben, nur Gegenbuchungen kommen dazu

    def test_originalbuchungen_unveraendert(self):
        originale = list(Buchung.objects.filter(miet_sollstellung=self.ss1, storno_von__isnull=True).order_by('erstellt_am', 'id'))
        self.assertEqual([self.zeile(b) for b in originale], [
            ('PK', '41610', D('200.00'), 'ust_pflichtig', D('19.00'), '017', D1, self.ss1.opos_nr),
            ('PK', '1776', D('38.00'), 'ust_pflichtig', D('19.00'), '017', D1, self.ss1.opos_nr),
        ])

    def test_mieterabrechnung_zeigt_storniert(self):
        self.assertEqual([self.mieter(self.abr, v).buchungsstatus for v in (self.v1, self.v2)], ['storniert', 'storniert'])

    def test_danach_neue_abrechnung_fuer_den_zeitraum_moeglich_und_verbuchbar(self):
        neu = self.abrechnung()                                                      # lege_abrechnung_an: kein 409 mehr
        self.assertEqual((neu.version, neu.status, neu.ersetzt_id), (1, 'entwurf', None))
        self.halb(neu, '1400.00', '266.00')
        self.altsystem(neu, self.v1, '1200.00', '228.00')
        self.altsystem(neu, self.v2, '1486.00')
        self.berechne(neu)
        self.pruefe(neu)
        self.heute.return_value = D2
        self.verbuche(neu, D2)
        self.assertEqual(self.status(neu), 'verbucht')
        self.assertEqual(self.pk_saldo(self.v1), D('-238.00'))                       # nur die neue Nachzahlung, die storniert Alte ist neutral
        neue_ss = self.mieter(neu, self.v1).sollstellung
        self.assertNotEqual(neue_ss.pk, self.ss1.pk)
        self.assertEqual(self.mieter(neu, self.v1).vorher_verbucht_brutto, D('0.00'))        # keine Differenz zur stornierten Abrechnung

    def test_vz_guard_nach_storno_frei(self):
        # die Vorauszahlung eines Monats im Zeitraum darf wieder gestellt werden (Abrechnung nicht mehr verbucht)
        ss = legt_miet_sollstellung_an(self.v1, date(2027, 12, 1), self.user)
        self.assertEqual(ss.typ, 'miete')

    def test_zweiter_storno_409_status(self):
        with self.assertRaises(service.BKAbrechnungKonflikt) as ctx:
            self.storno(self.abr)
        self.assertEqual(ctx.exception.fehlercode, 'status')


class StornoIstMethodeTest(StornoBasis):

    def test_ist_methode_nur_nebenbuch_keine_gegenbuchung(self):
        abr = self.verbuchte_v1(methode='ist')
        ss = self.sollstellungen(self.v1)[0]
        buchungen = Buchung.objects.count()
        self.storno(abr)
        ss.refresh_from_db()
        self.assertEqual((ss.status_cached, self.status(abr)), ('storniert', 'storniert'))
        self.assertEqual(Buchung.objects.count(), buchungen)                         # nichts gebucht, nichts zu stornieren

    def test_ist_methode_bezahlt_blockiert(self):
        abr = self.verbuchte_v1(methode='ist')
        self.zahl_ss(self.sollstellungen(self.v1)[0], D1)
        with self.assertRaises(verbuchung.BKStornoBlockiert):
            self.storno(abr)


class StornoGutschriftTest(StornoBasis):
    """Storno einer Erstattung: Kopf- UND USt-Gegenbuchung mit gleichem Steuerschluessel/Satz wie das Original, Soll/Haben gespiegelt (Review-Punkt)."""

    def setUp(self):
        super().setUp()
        self.abr = self.verbuchte_v1('1050.00', '199.50', v2_alt=V2_ALT_GS)         # V1-Vertrag -150 / -28,50 / -178,50; V2-Vertrag -70 (steuerfrei)
        self.gs1 = self.gutschriften(self.v1)[0]
        self.gs2 = self.gutschriften(self.v2)[0]
        self.storno(self.abr)

    def test_gutschrift_storniert(self):
        for z in (self.gs1, self.gs2):
            z.refresh_from_db()
            self.assertEqual((z.status, z.storniert_von, z.storniert_grund, z.betrag_zugeordnet), ('storniert', self.user, GRUND, D('0.00')))
            self.assertIsNotNone(z.storniert_am)
            self.assertIsNotNone(z.storno_buchung_id)
        self.assertEqual(self.status(self.abr), 'storniert')

    def test_gegenbuchungen_der_steuerpflichtigen_gutschrift(self):
        beleg = self.gs1.buchung.belegnr
        self.assertEqual(self.zeilen_der_zahlung(self.gs1), [
            ('41610', 'PK', D('150.00'), 'ust_pflichtig', D('19.00'), '018', D1, beleg),
            ('1776', 'PK', D('28.50'), 'ust_pflichtig', D('19.00'), '018', D1, beleg),
            ('PK', '41610', D('150.00'), 'ust_pflichtig', D('19.00'), '098', D2, beleg),
            ('PK', '1776', D('28.50'), 'ust_pflichtig', D('19.00'), '098', D2, beleg),
        ])
        self.pruefe_gegenbuchungen_vollstaendig(Buchung.objects.filter(miet_zahlung=self.gs1))

    def test_storno_buchung_ist_die_kopf_gegenbuchung(self):
        self.gs1.refresh_from_db()
        sto = self.gs1.storno_buchung
        self.assertEqual((sto.storno_von_id, self.zeile(sto)[:6]), (self.gs1.buchung_id, ('PK', '41610', D('150.00'), 'ust_pflichtig', D('19.00'), '098')))

    def test_ust_teilbuchung_gespiegelt(self):
        ust_orig = Buchung.objects.get(miet_zahlung=self.gs1, soll_konto__kontonummer='1776', storno_von__isnull=True)
        ust_gegen = Buchung.objects.get(storno_von=ust_orig)
        self.assertEqual((ust_orig.soll_konto.kontonummer, ust_orig.haben_konto), ('1776', None))
        self.assertEqual((ust_gegen.soll_konto, ust_gegen.haben_konto.kontonummer), (None, '1776'))
        self.assertEqual((ust_gegen.steuer_kz, ust_gegen.ust_satz, ust_gegen.betrag), ('ust_pflichtig', D('19.00'), D('28.50')))

    def test_steuerfreie_gutschrift_gegenbuchung(self):
        beleg = self.gs2.buchung.belegnr
        gegen = Buchung.objects.get(miet_zahlung=self.gs2, storno_von__isnull=False)
        self.assertEqual(self.zeile(gegen), ('PK', '41610', D('70.00'), 'ust_frei_4_12', None, '098', D2, beleg))

    def test_summe_je_konto_null_saldo_null(self):
        for v in (self.v1, self.v2):
            self.assertEqual({k: x for k, x in self.konten_summen(v).items() if x != 0}, {})
            self.assertEqual(self.pk_saldo(v), D('0.00'))
        from apps.konten.services.personenkonto_service import saldi_je_personenkonto
        saldo = saldi_je_personenkonto([self.v1.personenkonto])[self.v1.personenkonto.pk]
        self.assertEqual((saldo['soll'], saldo['haben'], saldo['saldo']), (D('0.00'), D('0.00'), D('0.00')))        # stornierte Gutschrift zaehlt nicht mehr


class StornoKetteTest(StornoBasis):
    """Storno storniert IMMER die ganze Kette: alle Belege aller Versionen."""

    def test_kette_v1_v2_alle_belege_storniert(self):
        v1abr = self.verbuchte_v1()
        self.heute.return_value = D2
        v2abr = self.verbuchte_v2(v1abr, datum=D2)
        belege = list(MietSollstellung.objects.filter(typ='bk_abrechnung'))
        self.assertEqual(len(belege), 4)
        self.storno(v2abr, datum=date(2028, 3, 1))
        self.assertEqual([self.status(a) for a in (v1abr, v2abr)], ['ersetzt', 'storniert'])            # Vorversionen bleiben 'ersetzt'
        for ss in MietSollstellung.objects.filter(typ='bk_abrechnung'):
            self.assertIsNotNone(ss.storniert_am)
            self.assertEqual(ss.storniert_grund, GRUND)
        for v in (self.v1, self.v2):
            self.assertEqual({k: x for k, x in self.konten_summen(v).items() if x != 0}, {})
            self.assertEqual(self.pk_saldo(v), D('0.00'))
        self.pruefe_gegenbuchungen_vollstaendig(Buchung.objects.filter(miet_sollstellung__in=belege), datum=date(2028, 3, 1))
        self.assertEqual(Buchung.objects.filter(storno_von__isnull=False, buchungsart__nr='098').count(), 2 + 2 + 1 + 1)       # V1: 2+1, V2-Differenz: 2+1
        self.assertEqual(self.mieter(v2abr, self.v1).buchungsstatus, 'storniert')

    def test_storno_der_ersetzten_vorversion_409_mit_hinweis(self):
        v1abr = self.verbuchte_v1()
        v2abr = self.verbuchte_v2(v1abr, datum=D1)
        with self.assertRaises(service.BKAbrechnungKonflikt) as ctx:
            self.storno(v1abr)
        self.assertEqual(ctx.exception.fehlercode, 'status')
        self.assertIn('neueste Version', ctx.exception.messages[0])
        self.assertEqual((self.status(v1abr), self.status(v2abr)), ('ersetzt', 'verbucht'))
        self.assertEqual(MietSollstellung.objects.filter(typ='bk_abrechnung', storniert_am__isnull=False).count(), 0)

    def test_mischkette_erstattung_dann_nachzahlung(self):
        v1abr = self.verbuchte_v1('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.heute.return_value = D2
        v2abr = self.verbuchte_v2(v1abr, '1500.00', '285.00', datum=D2)
        self.assertEqual((len(self.gutschriften(self.v1)), len(self.sollstellungen(self.v1))), (1, 1))
        self.storno(v2abr, datum=date(2028, 3, 1))
        self.assertEqual((len(self.gutschriften(self.v1)), len(self.sollstellungen(self.v1))), (0, 0))              # nichts Aktives mehr
        for v in (self.v1, self.v2):
            self.assertEqual({k: x for k, x in self.konten_summen(v).items() if x != 0}, {})

    def test_neue_abrechnung_nach_storno_der_kette(self):
        v1abr = self.verbuchte_v1()
        v2abr = self.verbuchte_v2(v1abr, datum=D1)
        self.storno(v2abr)
        neu = self.abrechnung()
        self.assertEqual((neu.version, neu.ersetzt_id, neu.status), (1, None, 'entwurf'))
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.neue_version(v2abr, self.user)                                    # storniert: keine Korrektur


class StornoBlockiertTest(StornoBasis):
    """G10: Storno nach Teilzahlung 0,01 bzw. Verrechnung 0,01 => 409, nichts geaendert."""

    def schnappschuss(self, *abrechnungen):
        return (
            [self.status(a) for a in abrechnungen], Buchung.objects.count(), MietZahlung.objects.count(),
            sorted(MietSollstellung.objects.values_list('pk', 'storniert_am', 'ist_betrag', 'status_cached')),
            sorted(MietZahlung.objects.values_list('pk', 'status', 'betrag_zugeordnet')),
        )

    def test_teilzahlung_ein_cent_409_nichts_geaendert(self):
        abr = self.verbuchte_v1()
        ss1 = self.sollstellungen(self.v1)[0]
        erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), D('0.01'), D1, self.user, sollstellungs_ids=[ss1.pk])
        ss1.refresh_from_db()
        self.assertEqual(ss1.ist_betrag, D('0.01'))
        vorher = self.schnappschuss(abr)
        with self.assertRaises(verbuchung.BKStornoBlockiert) as ctx:
            self.storno(abr)
        self.assertEqual(ctx.exception.fehlercode, 'storno_blockiert')
        self.assertEqual([(h['code'], h['mietvertrag_id']) for h in ctx.exception.hindernisse], [('storno_bezahlt', self.v1.pk)])
        self.assertIn(ss1.opos_nr, ctx.exception.hindernisse[0]['meldung'])
        self.assertEqual(self.schnappschuss(abr), vorher)
        self.assertEqual(self.status(abr), 'verbucht')

    def test_alle_blockaden_werden_aufgelistet(self):
        abr = self.verbuchte_v1()
        for v in (self.v1, self.v2):
            erfasse_miet_zahlung(v.personenkonto, self.bank(), D('0.01'), D1, self.user, sollstellungs_ids=[self.sollstellungen(v)[0].pk])
        with self.assertRaises(verbuchung.BKStornoBlockiert) as ctx:
            self.storno(abr)
        self.assertEqual(sorted(h['mietvertrag_id'] for h in ctx.exception.hindernisse), sorted([self.v1.pk, self.v2.pk]))

    def test_zahlung_in_aelterer_version_blockiert_die_kette(self):
        v1abr = self.verbuchte_v1()
        erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), D('0.01'), D1, self.user, sollstellungs_ids=[self.sollstellungen(self.v1)[0].pk])
        v2abr = self.verbuchte_v2(v1abr, datum=D1)
        vorher = self.schnappschuss(v1abr, v2abr)
        with self.assertRaises(verbuchung.BKStornoBlockiert):
            self.storno(v2abr)
        self.assertEqual(self.schnappschuss(v1abr, v2abr), vorher)

    def test_stornierte_zahlung_gibt_den_storno_frei(self):
        abr = self.verbuchte_v1()
        ss1 = self.sollstellungen(self.v1)[0]
        z = erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), D('0.01'), D1, self.user, sollstellungs_ids=[ss1.pk])
        with self.assertRaises(verbuchung.BKStornoBlockiert):
            self.storno(abr)
        storniere_miet_zahlung(z, 'Fehlbuchung der Zahlung', self.user)
        self.storno(abr)
        self.assertEqual(self.status(abr), 'storniert')

    def test_verrechnung_ein_cent_aus_der_gutschrift_409_nichts_geaendert(self):
        abr = self.verbuchte_v1('1050.00', '199.50', v2_alt=V2_ALT_GS)               # V2-Vertrag: Gutschrift 70
        gs = self.gutschriften(self.v2)[0]
        Mietvertrag.objects.filter(pk=self.v2.pk).update(kaltmiete=D('0.01'), nebenkosten_vorauszahlung=D('0.00'))
        miete = legt_miet_sollstellung_an(self.v2, date(2028, 1, 1), self.user)
        self.assertEqual(miete.summe_brutto, D('0.01'))
        verrechne_guthaben(gs, self.user, D1, [miete.pk])
        gs.refresh_from_db()
        self.assertEqual(gs.betrag_zugeordnet, D('0.01'))
        vorher = self.schnappschuss(abr)
        with self.assertRaises(verbuchung.BKStornoBlockiert) as ctx:
            self.storno(abr)
        self.assertEqual([(h['code'], h['mietvertrag_id']) for h in ctx.exception.hindernisse], [('storno_verrechnet', self.v2.pk)])
        self.assertEqual(self.schnappschuss(abr), vorher)

    def test_aufgehobene_verrechnung_gibt_den_storno_frei(self):
        from apps.buchhaltung.services.miet_zahlung_service import hebe_zuordnung_auf
        abr = self.verbuchte_v1('1050.00', '199.50', v2_alt=V2_ALT_GS)
        gs = self.gutschriften(self.v2)[0]
        Mietvertrag.objects.filter(pk=self.v2.pk).update(kaltmiete=D('0.01'), nebenkosten_vorauszahlung=D('0.00'))
        miete = legt_miet_sollstellung_an(self.v2, date(2028, 1, 1), self.user)
        verrechne_guthaben(gs, self.user, D1, [miete.pk])
        with self.assertRaises(verbuchung.BKStornoBlockiert):
            self.storno(abr)
        hebe_zuordnung_auf(gs, 'Verrechnung zurueck', self.user)
        self.storno(abr)
        self.assertEqual(self.status(abr), 'storniert')
        self.assertEqual(MietZahlung.objects.get(pk=gs.pk).status, 'storniert')

    def test_gemahnte_nachzahlung_blockiert(self):
        abr = self.verbuchte_v1()
        with mock.patch.object(verbuchung, '_hat_aktive_mahnung', return_value=True):
            with self.assertRaises(verbuchung.BKStornoBlockiert) as ctx:
                self.storno(abr)
        self.assertEqual({h['code'] for h in ctx.exception.hindernisse}, {'storno_gemahnt'})
        self.assertEqual(self.status(abr), 'verbucht')

    def test_atomar_fehlendes_wirtschaftsjahr_rollt_alles_zurueck(self):
        abr = self.verbuchte_v1()
        vorher = self.schnappschuss(abr)
        with self.assertRaises(ValidationError):
            self.storno(abr, datum=date(2029, 3, 1))                                  # fuer 2029 gibt es kein Wirtschaftsjahr
        self.assertEqual(self.schnappschuss(abr), vorher)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=abr.pk).storno_grund, '')

    def test_atomar_fehler_beim_zweiten_beleg_rollt_den_ersten_zurueck(self):
        abr = self.verbuchte_v1()
        vorher = self.schnappschuss(abr)
        original = storniere_miet_sollstellung
        aufrufe = []

        def zweiter_scheitert(*a, **kw):
            aufrufe.append(1)
            if len(aufrufe) == 2:
                raise ValidationError('Simulierter Fehler')
            return original(*a, **kw)

        with mock.patch('apps.buchhaltung.services.miet_sollstellung_service.storniere_miet_sollstellung', side_effect=zweiter_scheitert):
            with self.assertRaises(ValidationError):
                self.storno(abr)
        self.assertEqual(len(aufrufe), 2)
        self.assertEqual(self.schnappschuss(abr), vorher)


class StornoNachfolgerTest(StornoBasis):

    def test_offener_korrekturentwurf_409_erst_loeschen(self):
        v1abr = self.verbuchte_v1()
        v2 = service.neue_version(v1abr, self.user)
        with self.assertRaises(verbuchung.BKOffenerNachfolger) as ctx:
            self.storno(v1abr)
        self.assertEqual(ctx.exception.fehlercode, 'offener_nachfolger')
        self.assertIn('Korrekturentwurf löschen', ctx.exception.messages[0])
        self.assertEqual((self.status(v1abr), MietSollstellung.objects.filter(storniert_am__isnull=False).count()), ('verbucht', 0))
        service.loesche_abrechnung(v2)
        self.storno(v1abr)
        self.assertEqual(self.status(v1abr), 'storniert')

    def test_berechneter_und_gepruefter_nachfolger_ebenso(self):
        v1abr = self.verbuchte_v1()
        v2 = self.geprueft_v2(v1abr, '1500.00', '285.00')
        with self.assertRaises(verbuchung.BKOffenerNachfolger):
            self.storno(v1abr)
        self.assertEqual(self.status(v2), 'geprueft')

    def test_storno_eines_entwurfs_409_status(self):
        v1abr = self.verbuchte_v1()
        v2 = service.neue_version(v1abr, self.user)
        with self.assertRaises(service.BKAbrechnungKonflikt) as ctx:
            self.storno(v2)
        self.assertEqual(ctx.exception.fehlercode, 'status')

    def test_versendete_abrechnung_kann_storniert_werden(self):
        v1abr = self.verbuchte_v1()
        self.setze_fest(v1abr, 'versendet')
        self.storno(v1abr)
        self.assertEqual(self.status(v1abr), 'storniert')


class StornoGrundUndSchalterTest(StornoBasis):

    def test_grund_mindestens_10_zeichen(self):
        abr = self.verbuchte_v1()
        for grund in ('', '   ', 'kurz', 'neun Zeic', ' zehn Zeic '):
            with self.subTest(grund=grund):
                with self.assertRaises(ValidationError) as ctx:
                    verbuchung.storniere_abrechnung(abr.pk, self.user, grund)
                self.assertNotIsInstance(ctx.exception, service.BKAbrechnungKonflikt)
        self.assertEqual(self.status(abr), 'verbucht')
        verbuchung.storniere_abrechnung(abr.pk, self.user, 'genau zehn')
        self.assertEqual(self.status(abr), 'storniert')

    def test_ohne_benutzer_abgelehnt(self):
        abr = self.verbuchte_v1()
        with self.assertRaises(ValidationError):
            verbuchung.storniere_abrechnung(abr.pk, None, GRUND)

    def nichts_geaendert(self, abr):
        self.assertEqual((self.status(abr), MietSollstellung.objects.filter(storniert_am__isnull=False).count()), ('verbucht', 0))

    def test_schalter_aus_409(self):
        abr = self.verbuchte_v1()
        with override_settings(MIET_BK_ABRECHNUNG_AKTIV=False, MIET_BK_ABRECHNUNG_UST_AKTIV=False):
            with self.assertRaises(service.BKVerbuchungGesperrt) as ctx:
                self.storno(abr)
        self.assertEqual(ctx.exception.fehlercode, 'schalter_aus')
        self.nichts_geaendert(abr)

    def test_folgestellen_sperre_409(self):
        abr = self.verbuchte_v1()
        with mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            with self.assertRaises(service.BKVerbuchungGesperrt) as ctx:
                self.storno(abr)
        self.assertEqual(ctx.exception.fehlercode, 'schalter_aus')
        self.nichts_geaendert(abr)

    def test_ust_schalter_aus_bei_aktiver_ust_sollstellung_409(self):
        abr = self.verbuchte_v1()
        with override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=False):
            with self.assertRaises(service.BKVerbuchungGesperrt) as ctx:
                self.storno(abr)
        self.assertEqual(ctx.exception.fehlercode, 'ust_schalter_aus')
        self.nichts_geaendert(abr)

    def test_ust_schalter_aus_bei_aktiver_ust_gutschrift_409(self):
        abr = self.verbuchte_v1('1050.00', '199.50', v2_alt=V2_ALT_GS)
        with override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=False):
            with self.assertRaises(service.BKVerbuchungGesperrt) as ctx:
                self.storno(abr)
        self.assertEqual(ctx.exception.fehlercode, 'ust_schalter_aus')
        self.assertEqual((self.status(abr), MietZahlung.objects.filter(status='storniert').count()), ('verbucht', 0))

    def test_nur_steuerfreie_belege_brauchen_den_ust_schalter_nicht(self):
        abr = self.verbuchte_v1('1200.00', '228.00', v2_alt='1248.00')               # V1-Vertrag Ergebnis 0 (kein Beleg), V2-Vertrag steuerfrei 180
        self.assertEqual(len(self.sollstellungen(self.v1)), 0)
        with override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=False):
            self.storno(abr)
        self.assertEqual(self.status(abr), 'storniert')
        self.assertEqual(MietSollstellung.objects.get(mietvertrag=self.v2, typ='bk_abrechnung').status_cached, 'storniert')

    def test_nullergebnis_abrechnung_kann_storniert_werden(self):
        abr = self.verbuchte_v1('1200.00', '228.00', v2_alt='1428.00')
        self.storno(abr)
        self.assertEqual(self.status(abr), 'storniert')
        self.assertEqual(MietSollstellung.objects.count(), 0)


class EinzelstornoGuardTest(StornoBasis):
    """Die Belege der Abrechnung bleiben ausserhalb von ``storniere_abrechnung`` unstornierbar (Guards aus 6c-1)."""

    def test_sollstellung_und_gutschrift_nicht_einzeln_stornierbar(self):
        self.verbuchte_v1()
        ss = self.sollstellungen(self.v1)[0]
        with self.assertRaises(ValidationError):
            storniere_miet_sollstellung(ss, self.user, 'Einzelstorno')
        self.assertIsNone(MietSollstellung.objects.get(pk=ss.pk).storniert_am)

    def test_gutschrift_nicht_einzeln_stornierbar(self):
        self.verbuchte_v1('1050.00', '199.50', v2_alt=V2_ALT_GS)
        gs = self.gutschriften(self.v1)[0]
        with self.assertRaises(ValidationError):
            storniere_miet_zahlung(gs, 'Einzelstorno', self.user)
        self.assertEqual(MietZahlung.objects.get(pk=gs.pk).status, 'aktiv')
