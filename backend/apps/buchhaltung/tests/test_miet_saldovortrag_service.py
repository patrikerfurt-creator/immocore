"""Stufe 4f-4a: Saldovortrag Mieter (steuerfreie Vertraege) — Service, Folgestellen, Sperren.

4f-5a: der Test auf den steuerpflichtigen Vertrag erwartet jetzt die Meldung des Schalters (Standard AUS); die
steuerpflichtigen Vortraege testen ``test_miet_saldovortrag_ust_*``.

Zahlenbasis: Vertrag 1000 + 200 (steuerfrei), Stichtag 01.02.2027, Vortrag Miete 300 / NK 100 (= 400).
Ist-Objekt (ohne Steuer): keine Hauptbuchbuchung; Soll-Objekt (pflichtig + Sollversteuerung): je Position
"Personenkonto an 90080" (BA 99). Design 4f-4, Tests T1-T7 (T0 siehe test_weg_saldovortrag_charakterisierung).
"""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.buchhaltung.models import Buchung, MietSollstellung, MietSollstellungPosition, MietZahlungZuordnung
from apps.buchhaltung.services import miet_mahnwesen, miet_saldovortrag_service as sv_service
from apps.buchhaltung.services.miet_erkennungs_service import extrahiere_opos_nummern, finde_mieter_vorschlag
from apps.buchhaltung.services.miet_lastschrift_service import _offene_sollstellungen
from apps.buchhaltung.services.miet_op_service import offene_posten_csv, offene_posten_miete
from apps.buchhaltung.services.miet_saldovortrag_service import (
    SaldovortragBereitsVorhanden, abstimmung_miet_saldovortraege, lege_miet_saldovortrag_an, plane_miet_saldovortrag,
)
from apps.buchhaltung.services.miet_sollstellung_service import (
    legt_miet_sollstellung_an, plane_miet_sollstellung, storniere_miet_sollstellung,
)
from apps.buchhaltung.services.miet_sollstellungslauf_service import fuehre_aus
from apps.buchhaltung.services.miet_verzugszins_service import berechne_verzugszinsen_vertrag
from apps.buchhaltung.services.miet_zahlung_service import tilgungsvorschau
from apps.buchhaltung.tests.miet_saldovortrag_hilfen import D, FEB, MAERZ, STICHTAG, SvIstBasis, SvSollBasis
from apps.buchhaltung.tests.miet_lastschrift_hilfen import EINZUG, LsSteuerfreiBasis, kandidaten
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import NfMixin
from apps.buchhaltung.tests.test_miet_mahnlauf import MlMixin
from apps.konten.models import Konto
from apps.konten.services.personenkonto_service import baue_kontoauszug, saldi_je_personenkonto

OPOS_TEXT = 'Zahlung Saldovortrag 01.02.2027'


# ---------------------------------------------------------------------------
# T1: Ist-Methode
# ---------------------------------------------------------------------------

class SaldovortragIstTest(SvIstBasis):

    def test_t1_anlage_ohne_buchung_modell_auspraegung(self):
        ss = self.vortrag(referenz='ALT-2026-12', text='ignoriert')
        self.assertEqual(Buchung.objects.count(), 0)
        self.assertEqual((ss.typ, ss.lauf_id, ss.mahnung_id, ss.bezug_zahlung_id), ('saldovortrag', None, None, None))
        self.assertEqual((ss.periode, ss.leistung_von, ss.leistung_bis, ss.faellig_am), (STICHTAG,) * 4)
        self.assertEqual((ss.tage_anteil, ss.tage_monat), (0, 28))
        self.assertEqual((ss.umsatzsteuer_option, ss.ust_satz), (False, D('0')))
        self.assertEqual((ss.kaltmiete_monat, ss.nk_monat), (D('0'), D('0')))
        self.assertEqual((ss.summe_netto, ss.summe_ust, ss.summe_brutto, ss.ist_betrag),
                         (D('400.00'), D('0'), D('400.00'), D('0')))
        self.assertEqual((ss.buchungsmethode, ss.versteuerung_objekt, ss.objekt_ust_pflichtig), ('ist', 'ist', False))
        self.assertEqual((ss.status, ss.status_cached), ('offen', 'offen'))
        self.assertEqual((ss.vortrag_referenz, ss.personenkonto_id, ss.erstellt_von), ('ALT-2026-12', self.fmv.personenkonto.id, self.user))
        self.assertEqual(len(ss.opos_nr), 15)
        pos = {p.ba.nr: p for p in ss.positionen.all()}
        self.assertEqual(sorted(pos), ['015', '016'])
        self.assertEqual((pos['015'].netto, pos['015'].brutto, pos['015'].erloeskonto.kontonummer), (D('300.00'), D('300.00'), '41500'))
        self.assertEqual((pos['016'].netto, pos['016'].brutto, pos['016'].erloeskonto.kontonummer), (D('100.00'), D('100.00'), '41600'))
        for p in pos.values():
            self.assertEqual((p.ust_konto, p.ust_satz, p.ust_betrag), (None, None, D('0')))

    def test_t1_op_400_und_saldo_minus_400(self):
        ss = self.vortrag()
        op = offene_posten_miete(self.objekt, date(2027, 2, 15))
        self.assertEqual(len(op['posten']), 1)
        self.assertEqual((op['posten'][0]['opos_nr'], op['posten'][0]['rest'], op['posten'][0]['typ']),
                         (ss.opos_nr, D('400.00'), 'saldovortrag'))
        self.assertEqual(self.saldo_von(), D('-400.00'))

    def test_nk_optional_nur_miete(self):
        ss = lege_miet_saldovortrag_an(self.fmv, STICHTAG, D('500.00'), D('0'), self.user)
        self.assertEqual([(p.ba.nr, p.brutto) for p in ss.positionen.all()], [('015', D('500.00'))])
        self.assertEqual(ss.summe_brutto, D('500.00'))

    def test_nk_optional_nur_nk_und_none(self):
        ss = lege_miet_saldovortrag_an(self.fmv, STICHTAG, None, '80.00', self.user)
        self.assertEqual([(p.ba.nr, p.brutto) for p in ss.positionen.all()], [('016', D('80.00'))])

    def test_t1_zahlung_400_bucht_kopf_und_erloese_steuerfrei(self):
        ss = self.vortrag()
        z = self.zahle('400.00', mv=self.fmv)
        buchungen = list(Buchung.objects.filter(miet_zahlung=z).order_by('erstellt_am', 'id'))
        kopf = [b for b in buchungen if b.parent_buchung_id is None]
        teile = {b.haben_konto.kontonummer: b for b in buchungen if b.parent_buchung_id is not None}
        self.assertEqual(len(kopf), 1)
        self.assertEqual((kopf[0].soll_konto, kopf[0].haben_konto, kopf[0].betrag), (self.bank_konto, None, D('400.00')))
        self.assertEqual(sorted(teile), ['41500', '41600'])
        self.assertEqual((teile['41500'].betrag, teile['41600'].betrag), (D('300.00'), D('100.00')))
        for b in teile.values():
            self.assertEqual((b.steuer_kz, b.ust_satz, b.soll_konto), ('ust_frei_4_12', None, None))
            self.assertEqual(b.personenkonto, self.fmv.personenkonto)
            self.assertEqual(b.buchungstext, f'{OPOS_TEXT} {self.fmv.vertragsnummer}')
        ss.refresh_from_db()
        self.assertEqual((ss.ist_betrag, ss.status, ss.status_cached), (D('400.00'), 'ausgeglichen', 'ausgeglichen'))
        self.assertEqual(self.saldo_von(), D('0'))
        self.assertEqual(offene_posten_miete(self.objekt, date(2027, 2, 15))['posten'], [])
        self.assertEqual({zu.tilgungsstufe for zu in MietZahlungZuordnung.objects.filter(zahlung=z)}, {'hauptforderung'})

    def test_t1_teilzahlung_150_016_vor_015(self):
        ss = self.vortrag()
        z = self.zahle('150.00', mv=self.fmv)
        je_ba = {zu.position.ba.nr: zu.betrag for zu in self.zuordnungen(z)}
        self.assertEqual(je_ba, {'016': D('100.00'), '015': D('50.00')})
        ss.refresh_from_db()
        self.assertEqual((ss.ist_betrag, ss.status), (D('150.00'), 'teilbezahlt'))
        self.assertEqual(self.saldo_von(), D('-250.00'))

    def test_storno_ist_ohne_gegenbuchung_dann_neuanlage(self):
        ss = self.vortrag()
        storniere_miet_sollstellung(ss, self.user, 'falscher Betrag')
        ss.refresh_from_db()
        self.assertEqual((ss.status, ss.storniert_grund), ('storniert', 'falscher Betrag'))
        self.assertEqual(Buchung.objects.count(), 0)
        self.assertEqual(self.saldo_von(), D('0'))
        neu = self.vortrag('250.00', '0')
        self.assertEqual(neu.summe_brutto, D('250.00'))
        self.assertEqual(self.aktive_vortraege().count(), 1)

    def test_storno_mit_zugeordneter_zahlung_abgewiesen(self):
        ss = self.vortrag()
        self.zahle('50.00', mv=self.fmv)
        with self.assertRaises(ValidationError):
            storniere_miet_sollstellung(ss, self.user, 'x')
        ss.refresh_from_db()
        self.assertIsNone(ss.storniert_am)


# ---------------------------------------------------------------------------
# T2: Soll-Methode
# ---------------------------------------------------------------------------

class SaldovortragSollTest(SvSollBasis):

    def test_t2_buchungen_je_position_personenkonto_an_90080(self):
        ss = self.vortrag(text='Altbestand Dez 2026')
        self.assertEqual((ss.buchungsmethode, ss.versteuerung_objekt, ss.objekt_ust_pflichtig), ('soll', 'soll', True))
        buchungen = self.hauptbuch(ss)
        self.assertEqual(len(buchungen), 2)
        konto_90080 = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='90080')
        texte = set()
        for b in buchungen:
            self.assertIsNone(b.soll_konto)
            self.assertEqual(b.haben_konto, konto_90080)
            self.assertEqual(b.buchungsart.nr, '99')
            self.assertEqual(b.steuer_kz, '')
            self.assertIsNone(b.ust_satz)
            self.assertEqual(b.belegnr, ss.opos_nr)
            self.assertEqual((b.buchungsdatum, b.belegdatum), (STICHTAG, STICHTAG))
            self.assertEqual((b.status, b.wirtschaftsjahr, b.personenkonto), ('festgeschrieben', self.wj, self.fmv.personenkonto))
            self.assertEqual((b.miet_sollstellung, b.miet_zahlung, b.storno_von, b.erstellt_von), (ss, None, None, self.user))
            texte.add((b.betrag, b.buchungstext))
        self.assertEqual(texte, {
            (D('300.00'), 'Altbestand Dez 2026 — Miete'),
            (D('100.00'), 'Altbestand Dez 2026 — Nebenkostenvorauszahlung'),
        })
        self.assertEqual({p.erloeskonto.kontonummer for p in ss.positionen.all()}, {'90080'})
        self.assertEqual(self.pk_saldo(self.fmv), D('-400.00'))
        self.assertEqual(self.saldo_von(), D('-400.00'))

    def test_t2_standardtext(self):
        ss = self.vortrag()
        self.assertEqual(
            {b.buchungstext for b in self.hauptbuch(ss)},
            {f'Saldovortrag zum 01.02.2027 {self.fmv.vertragsnummer} — Miete',
             f'Saldovortrag zum 01.02.2027 {self.fmv.vertragsnummer} — Nebenkostenvorauszahlung'},
        )

    def test_t2_zahlung_bucht_nur_kopf_hauptbuch_saldo_null(self):
        ss = self.vortrag()
        z = self.zahle('400.00', mv=self.fmv)
        zahl_buchungen = list(Buchung.objects.filter(miet_zahlung=z))
        self.assertEqual(len(zahl_buchungen), 1)
        self.assertEqual((zahl_buchungen[0].soll_konto, zahl_buchungen[0].betrag), (self.bank_konto, D('400.00')))
        self.assertEqual(self.pk_saldo(self.fmv), D('0'))
        self.assertEqual(self.konto_saldo('90080'), D('400.00'))
        ss.refresh_from_db()
        self.assertEqual((ss.ist_betrag, ss.status), (D('400.00'), 'ausgeglichen'))

    def test_t2_storno_gegenbuchungen_ba_098(self):
        ss = self.vortrag()
        storniere_miet_sollstellung(ss, self.user, 'Irrtum')
        gegen = list(Buchung.objects.filter(miet_sollstellung=ss, storno_von__isnull=False))
        self.assertEqual(len(gegen), 2)
        konto_90080 = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='90080')
        for b in gegen:
            self.assertEqual(b.buchungsart.nr, '098')
            self.assertEqual((b.soll_konto, b.haben_konto), (konto_90080, None))
            self.assertEqual((b.steuer_kz, b.ust_satz, b.personenkonto), ('', None, self.fmv.personenkonto))
            self.assertEqual(b.storno_von.miet_sollstellung, ss)
        self.assertEqual(self.pk_saldo(self.fmv), D('0'))
        self.assertEqual(self.konto_saldo('90080'), D('0'))
        self.assertEqual(self.saldo_von(), D('0'))
        self.vortrag('100.00', '0')          # Neuanlage nach Storno
        self.assertEqual(self.aktive_vortraege().count(), 1)

    def test_t2_vorschau_nur_lesend(self):
        plan = plane_miet_saldovortrag(self.fmv, STICHTAG, D('300.00'), D('100.00'))
        daten = plan.als_dict('Mein Text')
        self.assertEqual((daten['variante'], daten['summe'], daten['saldo_nach_vortrag']), ('soll', D('400.00'), D('-400.00')))
        self.assertEqual(len(daten['buchungszeilen']), 2)
        self.assertEqual({(z['soll'], z['haben'], z['buchungsart'], z['steuer_kz']) for z in daten['buchungszeilen']},
                         {('Personenkonto', '90080', '99', '')})
        self.assertEqual(MietSollstellung.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_abstimmung_summe_90080_gleich_summe_vortraege(self):
        self.vortrag()
        v2 = self.neuer_vertrag(option=False)
        self.vortrag('50.00', '10.00', mv=v2)
        a = abstimmung_miet_saldovortraege(self.objekt)
        self.assertEqual((a['anzahl'], a['summe_miete'], a['summe_nk'], a['summe_gesamt']),
                         (2, D('350.00'), D('110.00'), D('460.00')))
        self.assertEqual((a['summe_buchungen_90080'], a['abweichung']), (D('460.00'), D('0')))
        storniere_miet_sollstellung(self.aktive_vortraege(v2).get(), self.user, 'x')
        a = abstimmung_miet_saldovortraege(self.objekt)
        self.assertEqual((a['anzahl'], a['summe_gesamt'], a['summe_buchungen_90080'], a['abweichung']),
                         (1, D('400.00'), D('400.00'), D('0')))


class SaldovortragIstAbstimmungTest(SvIstBasis):

    def test_ist_objekt_ohne_buchungssumme(self):
        self.vortrag()
        a = abstimmung_miet_saldovortraege(self.objekt)
        self.assertEqual((a['anzahl'], a['summe_gesamt'], a['summe_buchungen_90080'], a['abweichung']),
                         (1, D('400.00'), None, None))


# ---------------------------------------------------------------------------
# T3: Pruefungen und Sperren
# ---------------------------------------------------------------------------

class SaldovortragPruefungenTest(SvIstBasis):

    def abgewiesen(self, *args, meldung='', **kw):
        with self.assertRaises(ValidationError) as ctx:
            lege_miet_saldovortrag_an(*args, **kw)
        self.assertIn(meldung, ' '.join(ctx.exception.messages))
        self.assertEqual(MietSollstellung.objects.filter(typ='saldovortrag').count(), 0)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_steuerpflichtiger_vertrag_400(self):
        mv = self.neuer_vertrag(option=True)
        self.objekt.umsatzsteuer_pflichtig = True
        self.objekt.save(update_fields=['umsatzsteuer_pflichtig'])
        self.abgewiesen(mv, STICHTAG, D('10'), D('0'), self.user,
                        meldung='Saldovortrag für steuerpflichtige Verträge ist noch nicht freigegeben')

    def test_stichtag_kein_monatserster(self):
        self.abgewiesen(self.fmv, date(2027, 2, 15), D('10'), D('0'), self.user, meldung='Monatserster')

    def test_stichtag_kein_datum(self):
        self.abgewiesen(self.fmv, '2027-02-01', D('10'), D('0'), self.user, meldung='Datum')

    def test_wj_fehlt(self):
        self.abgewiesen(self.fmv, date(2028, 1, 1), D('10'), D('0'), self.user, meldung='Wirtschaftsjahr 2028')

    def test_wj_abgeschlossen(self):
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        self.abgewiesen(self.fmv, STICHTAG, D('10'), D('0'), self.user, meldung='abgeschlossen')

    def test_mieterkonto_fehlt(self):
        mv = self.neuer_vertrag(option=False, mit_konto=False)
        self.abgewiesen(mv, STICHTAG, D('10'), D('0'), self.user, meldung='kein Mieterkonto')

    def test_vertragsbeginn_nicht_vor_stichtag(self):
        mv = self.neuer_vertrag(option=False, beginn=date(2027, 2, 1))
        self.abgewiesen(mv, STICHTAG, D('10'), D('0'), self.user, meldung='Vertragsbeginn')

    def test_weg_objekt_abgewiesen(self):
        self.objekt.objekt_typ = 'WEG'
        self.objekt.save(update_fields=['objekt_typ'])
        self.abgewiesen(self.fmv, STICHTAG, D('10'), D('0'), self.user, meldung='ZH- und SEV')

    def test_konto_fehlt_ist_41600(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='41600').delete()
        self.abgewiesen(self.fmv, STICHTAG, D('10'), D('5'), self.user, meldung='41600')

    def test_konto_41600_nicht_noetig_ohne_nk(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='41600').delete()
        self.assertEqual(lege_miet_saldovortrag_an(self.fmv, STICHTAG, D('10'), D('0'), self.user).summe_brutto, D('10.00'))

    def test_beitraege(self):
        faelle = [
            ('negativ', D('-1'), D('5'), 'negativ'),
            ('negativ_nk', D('5'), D('-0.01'), 'negativ'),
            ('drei_nachkommastellen', D('1.005'), D('0'), 'Nachkommastellen'),
            ('summe_null', D('0'), D('0'), 'größer als 0'),
            ('nicht_endlich', 'NaN', D('0'), 'betrag_miete'),
            ('text', 'abc', D('0'), 'Betrag'),
            ('zu_gross', D('10000000000'), D('0'), 'zu groß'),
        ]
        for name, miete, nk, meldung in faelle:
            with self.subTest(name):
                self.abgewiesen(self.fmv, STICHTAG, miete, nk, self.user, meldung=meldung)

    def test_float_verboten(self):
        with self.assertRaises(TypeError):
            lege_miet_saldovortrag_an(self.fmv, STICHTAG, 10.5, D('0'), self.user)

    def test_referenz_zu_lang_und_ohne_benutzer(self):
        self.abgewiesen(self.fmv, STICHTAG, D('10'), D('0'), self.user, referenz='x' * 61, meldung='Referenz')
        self.abgewiesen(self.fmv, STICHTAG, D('10'), D('0'), None, meldung='Benutzer')

    def test_zweiter_vortrag_abgewiesen_mit_opos(self):
        ss = self.vortrag()
        with self.assertRaises(SaldovortragBereitsVorhanden) as ctx:
            self.vortrag('5.00', '0')
        self.assertIn(ss.opos_nr, ' '.join(ctx.exception.messages))
        self.assertEqual(ctx.exception.sollstellung, ss)
        self.assertEqual(self.aktive_vortraege().count(), 1)

    def test_vortrag_trotz_miet_sollstellung_vor_stichtag_abgewiesen(self):
        legt_miet_sollstellung_an(self.fmv, date(2027, 1, 1), user=self.user)
        self.abgewiesen(self.fmv, STICHTAG, D('10'), D('0'), self.user, meldung='vor dem Stichtag')

    def test_vortrag_nach_storno_der_fruehen_sollstellung_moeglich(self):
        jan = legt_miet_sollstellung_an(self.fmv, date(2027, 1, 1), user=self.user)
        storniere_miet_sollstellung(jan, self.user, 'x')
        self.assertEqual(self.vortrag().typ, 'saldovortrag')

    def test_miet_sollstellung_am_stichtag_oder_danach_ist_erlaubt(self):
        legt_miet_sollstellung_an(self.fmv, STICHTAG, user=self.user)
        legt_miet_sollstellung_an(self.fmv, MAERZ, user=self.user)
        self.assertEqual(self.vortrag().typ, 'saldovortrag')

    def test_mietlauf_periode_vor_stichtag_abgewiesen(self):
        self.vortrag()
        with self.assertRaises(ValidationError) as ctx:
            plane_miet_sollstellung(self.fmv, date(2027, 1, 1))
        self.assertIn('Saldovortrag', ' '.join(ctx.exception.messages))
        ergebnis = fuehre_aus(self.objekt, date(2027, 1, 1), self.user)
        self.assertEqual(ergebnis['erzeugt'], [])
        self.assertTrue(any('Saldovortrag' in str(f) for f in ergebnis['fehler']), ergebnis['fehler'])
        # Periode = Stichtag und danach bleiben moeglich
        self.assertEqual(plane_miet_sollstellung(self.fmv, STICHTAG).periode, STICHTAG)
        self.assertEqual(plane_miet_sollstellung(self.fmv, MAERZ).periode, MAERZ)

    def test_nach_storno_des_vortrags_wieder_fruehere_perioden(self):
        ss = self.vortrag()
        storniere_miet_sollstellung(ss, self.user, 'x')
        self.assertEqual(plane_miet_sollstellung(self.fmv, date(2027, 1, 1)).periode, date(2027, 1, 1))

    def test_beendeter_vertrag_zugelassen(self):
        mv = self.neuer_vertrag(option=False, ende=date(2027, 1, 31))
        self.assertEqual(self.vortrag(mv=mv).typ, 'saldovortrag')

    def test_buchungsart_fehlt(self):
        from apps.buchhaltung.models import Buchungsart
        Buchungsart.objects.filter(nr='016').update(nr='Z16')
        self.abgewiesen(self.fmv, STICHTAG, D('10'), D('5'), self.user, meldung='Buchungsart 016')

    def test_storno_mit_zahlung_abgewiesen_hinweis(self):
        ss = self.vortrag()
        self.zahle('10.00', mv=self.fmv)
        with self.assertRaises(ValidationError) as ctx:
            storniere_miet_sollstellung(ss, self.user, 'x')
        self.assertIn('Zahlungen zugeordnet', ' '.join(ctx.exception.messages))

    def test_fehlgeschlagene_anlage_hinterlaesst_nichts(self):
        from apps.buchhaltung.models import OposSequenz
        n = OposSequenz.objects.count()
        self.abgewiesen(self.fmv, STICHTAG, D('-1'), D('0'), self.user, meldung='negativ')
        self.assertEqual(OposSequenz.objects.count(), n)


class SaldovortragSollPruefungenTest(SvSollBasis):

    def test_konto_90080_fehlt(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='90080').delete()
        with self.assertRaises(ValidationError) as ctx:
            self.vortrag()
        self.assertIn('90080', ' '.join(ctx.exception.messages))
        self.assertEqual(MietSollstellung.objects.filter(typ='saldovortrag').count(), 0)

    def test_ba_99_fehlt_nur_soll(self):
        from apps.buchhaltung.models import Buchungsart
        Buchungsart.objects.filter(nr='99').update(nr='Z99')
        with self.assertRaises(ValidationError) as ctx:
            self.vortrag()
        self.assertIn('Buchungsart 99', ' '.join(ctx.exception.messages))

    def test_ba_098_fehlt_soll(self):
        from apps.buchhaltung.models import Buchungsart
        Buchungsart.objects.filter(nr='098').update(nr='Z98')
        with self.assertRaises(ValidationError) as ctx:
            self.vortrag()
        self.assertIn('Buchungsart 098', ' '.join(ctx.exception.messages))

    def test_sperre_umsatzsteuer_option_bei_aktivem_vortrag(self):
        ss = self.vortrag()
        self.fmv.umsatzsteuer_option = True
        with self.assertRaises(ValidationError) as ctx:
            self.fmv.full_clean()
        self.assertIn('Saldovortrag', ' '.join(ctx.exception.message_dict['umsatzsteuer_option']))
        storniere_miet_sollstellung(ss, self.user, 'x')
        self.fmv.refresh_from_db()
        self.fmv.umsatzsteuer_option = True
        self.fmv.full_clean()               # nach dem Storno wieder aenderbar

    def test_sperre_objekt_versteuerung_bei_aktivem_vortrag(self):
        # ZahlungsBasis hat einen Vertrag mit Option (self.mv, ohne Sollstellung) -> nur versteuerung pruefen.
        ss = self.vortrag()
        self.objekt.refresh_from_db()
        self.objekt.versteuerung = 'ist'
        with self.assertRaises(ValidationError) as ctx:
            self.objekt.clean()
        self.assertIn('Saldovortrag', ' '.join(ctx.exception.message_dict['versteuerung']))
        storniere_miet_sollstellung(ss, self.user, 'x')
        self.objekt.refresh_from_db()
        self.objekt.versteuerung = 'ist'
        self.objekt.clean()


class SaldovortragIstSperrenTest(SvIstBasis):

    def test_objekt_steuerpflicht_und_versteuerung_gesperrt(self):
        ss = self.vortrag()
        self.objekt.refresh_from_db()
        self.objekt.umsatzsteuer_pflichtig = True
        self.objekt.versteuerung = 'soll'
        with self.assertRaises(ValidationError) as ctx:
            self.objekt.clean()
        fehler = ctx.exception.message_dict
        self.assertIn('Saldovortrag', ' '.join(fehler['umsatzsteuer_pflichtig']))
        self.assertIn('Saldovortrag', ' '.join(fehler['versteuerung']))
        storniere_miet_sollstellung(ss, self.user, 'x')
        self.objekt.refresh_from_db()
        self.objekt.umsatzsteuer_pflichtig = True
        self.objekt.versteuerung = 'soll'
        self.objekt.clean()

    def test_beginn_und_miete_bleiben_aenderbar(self):
        self.vortrag()
        self.fmv.refresh_from_db()
        self.fmv.nebenkosten_vorauszahlung = D('250.00')
        self.fmv.full_clean()


# ---------------------------------------------------------------------------
# T4: Folgestellen ohne Absturz
# ---------------------------------------------------------------------------

class SaldovortragFolgestellenTest(SvIstBasis):

    def test_kontoauszug_zeile_und_saldo(self):
        ss = self.vortrag(referenz='ALT-1')
        auszug = baue_kontoauszug(self.fmv.personenkonto)
        zeilen = [e for e in auszug['positionen'] if e.get('sollstellungs_typ') == 'saldovortrag']
        self.assertEqual(len(zeilen), 1)
        z = zeilen[0]
        self.assertEqual(z['buchungstext'], 'Saldovortrag (Altbestand) zum 01.02.2027 — ALT-1')
        self.assertEqual((z['opos_nr'], z['soll'], z['haben'], z['buchungsdatum']), (ss.opos_nr, 400.0, None, '2027-02-01'))
        self.assertEqual(auszug['saldo_gesamt'], -400.0)

    def test_kontoauszug_ohne_referenz_und_storniert(self):
        ss = self.vortrag()
        storniere_miet_sollstellung(ss, self.user, 'x')
        auszug = baue_kontoauszug(self.fmv.personenkonto)
        z = [e for e in auszug['positionen'] if e.get('sollstellungs_typ') == 'saldovortrag'][0]
        self.assertEqual((z['buchungstext'], z['storniert']), ('Saldovortrag (Altbestand) zum 01.02.2027', True))
        self.assertEqual(auszug['saldo_gesamt'], 0)

    def test_saldo_mit_wj_filter(self):
        self.vortrag()
        pk = self.fmv.personenkonto
        self.assertEqual(saldi_je_personenkonto([pk], wirtschaftsjahr_id=str(self.wj.id))[pk.id]['saldo'], D('-400.00'))
        from apps.objekte.models import Wirtschaftsjahr
        wj28 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2028, beginn_monat=1, status='offen')
        self.assertEqual(saldi_je_personenkonto([pk], wirtschaftsjahr_id=str(wj28.id))[pk.id]['saldo'], D('0'))
        self.assertEqual(saldi_je_personenkonto([pk])[pk.id]['soll_je_typ'], {'saldovortrag': D('400.00')})

    def test_op_liste_und_csv_mit_typ(self):
        ss = self.vortrag()
        self.sollstellung(MAERZ, mv=self.fmv)
        ergebnis = offene_posten_miete(self.objekt, date(2027, 3, 15))
        csv_text = offene_posten_csv(ergebnis)
        zeilen = [z.split(';') for z in csv_text.strip().splitlines()]
        self.assertEqual(zeilen[0][-1], 'Typ')
        self.assertEqual(zeilen[0][-2], 'Buchungsmethode')
        je_opos = {z[0]: z for z in zeilen[1:-1]}
        self.assertEqual(je_opos[ss.opos_nr][-1], 'saldovortrag')
        self.assertEqual(je_opos[ss.opos_nr][6:9], ['400,00', '0,00', '400,00'])
        self.assertEqual({z[-1] for z in zeilen[1:-1]}, {'saldovortrag', 'miete'})
        self.assertEqual(zeilen[-1][0], 'Summe')
        self.assertEqual(len(zeilen[-1]), len(zeilen[0]))
        self.assertEqual(zeilen[-1][6], '1600,00')

    def test_lastschrift_kandidaten_ohne_vortrag(self):
        self.vortrag()
        miete = self.sollstellung(FEB, mv=self.fmv)
        je_vertrag = _offene_sollstellungen(self.objekt, date(2027, 2, 28), None)
        self.assertEqual([ss.pk for ss in je_vertrag[self.fmv.pk]], [miete.pk])
        # Nur der Vortrag offen -> kein Kandidat
        miete.refresh_from_db()
        storniere_miet_sollstellung(miete, self.user, 'x')
        self.assertEqual(_offene_sollstellungen(self.objekt, date(2027, 2, 28), None), {})

    def test_erkennung_findet_opos_nr_des_vortrags(self):
        from apps.buchhaltung.models import Kontoumsatz
        ss = self.vortrag()
        ku = Kontoumsatz.objects.create(
            objekt=self.objekt, bankkonto=self.bankkonto, sha256_hash='sv-1', betrag=D('400.00'),
            buchungsdatum=date(2027, 2, 20), auftraggeber_name='Zahler', auftraggeber_iban='',
            verwendungszweck=f'Rueckstand {ss.opos_nr}', status='importiert',
        )
        self.assertEqual(extrahiere_opos_nummern(ku), [ss.opos_nr])
        vorschlag = finde_mieter_vorschlag(ku)
        self.assertIsNotNone(vorschlag)
        self.assertEqual(vorschlag.personenkonto.id, self.fmv.personenkonto.id)

    def test_tilgungsvorschau_zeigt_vortrag(self):
        ss = self.vortrag()
        v = tilgungsvorschau(self.fmv.pk, D('400.00'), date(2027, 2, 15), [ss.opos_nr])
        self.assertEqual([(z.typ, z.vorgesehen, z.rest, z.im_verwendungszweck_genannt) for z in v.zeilen],
                         [('saldovortrag', D('400.00'), D('400.00'), True)])
        self.assertEqual(v.guthaben, D('0'))


class SaldovortragMahnwesenTest(MlMixin, NfMixin, SvIstBasis):
    """Mahnlauf/Verzugszinsen/Korrespondenz-Zeilen mit Saldovortrag: kein Absturz, Vortrag weder gemahnt noch verzinst."""

    def test_mahnlauf_ignoriert_vortrag_und_stuerzt_nicht_ab(self):
        ss = self.vortrag()
        miete = self.sollstellung(date(2027, 3, 1), mv=self.fmv)
        stichtag = date(2027, 6, 14)
        k = self.kandidat(stichtag, mv=self.fmv)
        self.assertIsNotNone(k)
        self.assertEqual({p.ref_id for p in k.posten}, {miete.id})
        self.assertEqual(k.hauptforderung_offen, D('1200.00'))
        self.assertEqual(k.nebenforderung_offen, D('0'))
        lauf = self.simuliere(stichtag)
        vertraege = lauf.vorschlag['vertraege']
        self.assertEqual(len(vertraege), 1)
        self.assertNotIn(ss.opos_nr, str(vertraege))

    def test_nur_vortrag_wird_nicht_gemahnt(self):
        self.vortrag()
        plan = self.plan(date(2027, 6, 14))
        self.assertEqual(plan.kandidaten, [])
        self.assertEqual(plan.fehler, [])

    def test_vortrag_neben_mahngebuehr_der_miete(self):
        """Eine Mahnung mit Nebenforderung (Mahngebuehr) laeuft mit offenem Vortrag durch (kein KeyError)."""
        self.vortrag()
        self.sollstellung(date(2027, 3, 1), mv=self.fmv)
        lauf, ergebnis = self.mahne(date(2027, 6, 14))
        self.assertEqual(MietSollstellung.objects.filter(typ='mahngebuehr', mietvertrag=self.fmv).count(), 1)
        self.assertEqual(MietSollstellung.objects.get(typ='saldovortrag').mahnstufe, 0)
        # 2. Plan mit Mahngebuehr + Vortrag offen: weiterhin kein Absturz, Vortrag nie Posten
        k = self.kandidat(date(2027, 7, 20), mv=self.fmv)
        if k is not None:
            self.assertNotIn('saldovortrag', {s.typ for s in MietSollstellung.objects.filter(id__in=[p.ref_id for p in k.posten])})

    def test_korrespondenz_op_zeilen_enthalten_info_zeile(self):
        ss = self.vortrag()
        zeilen = miet_mahnwesen.offene_posten_zeilen(self.fmv.personenkonto, date(2027, 6, 14))
        self.assertEqual(len(zeilen), 1)
        self.assertEqual(zeilen[0]['bezeichnung'], 'Saldovortrag (Altbestand) zum 01.02.2027 (nur zur Information)')
        self.assertEqual((zeilen[0]['betrag_ursprung'], zeilen[0]['betrag_offen']), (D('400.00'), D('400.00')))
        from apps.korrespondenz.services import kontext_service
        self.assertEqual(kontext_service._offene_posten_zeilen(self.fmv.personenkonto, date(2027, 6, 14)), zeilen)

    def test_verzugszinsen_ignorieren_vortrag(self):
        self.vortrag()
        ergebnis = berechne_verzugszinsen_vertrag(self.fmv, date(2027, 6, 14))
        self.assertEqual(ergebnis.zeilen, ())
        self.assertEqual(ergebnis.gesamt_neu, D('0'))
        self.assertFalse(ergebnis.erhebbar)
        self.sollstellung(date(2027, 3, 1), mv=self.fmv)
        ergebnis = berechne_verzugszinsen_vertrag(self.fmv, date(2027, 6, 14))
        self.assertEqual({z.haupt_sollstellung_id for z in ergebnis.zeilen},
                         {MietSollstellung.objects.get(typ='miete', mietvertrag=self.fmv).id})


class SaldovortragLastschriftTest(LsSteuerfreiBasis):
    """D4: Altrueckstaende werden nie per SEPA eingezogen (Kandidaten und Lauf ohne Saldovortrag)."""

    def setUp(self):
        super().setUp()
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='90080', kontoname='Saldenvortraege Debitoren')

    def test_kandidaten_und_lauf_ohne_vortrag(self):
        vortrag = lege_miet_saldovortrag_an(self.mv, FEB, D('300.00'), D('100.00'), self.user)
        miete = self.sollstellung(FEB)
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual(len(erg.positionen), 1)
        self.assertEqual(erg.positionen[0]['betrag'], '1200.00')
        lauf = self.lauf()
        z = self.zahlung_zu(lauf)
        self.assertEqual(z.betrag, D('1200.00'))
        vortrag.refresh_from_db()
        miete.refresh_from_db()
        self.assertEqual((vortrag.ist_betrag, vortrag.status), (D('0'), 'offen'))
        self.assertEqual(miete.status, 'ausgeglichen')

    def test_nur_vortrag_offen_kein_kandidat(self):
        lege_miet_saldovortrag_an(self.mv, FEB, D('300.00'), D('100.00'), self.user)
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual(erg.positionen, [])
        self.assertEqual(erg.ohne_mandat, [])


# ---------------------------------------------------------------------------
# T5: Tilgungsreihenfolge Vortrag + laufende Miete
# ---------------------------------------------------------------------------

class SaldovortragTilgungTest(SvIstBasis):

    def test_t5_default_aeltester_zuerst_vortrag_vor_miete(self):
        vortrag = self.vortrag()                                   # 400, faellig 01.02.
        miete = self.sollstellung(MAERZ, mv=self.fmv)              # 1200, faellig 01.03.
        z = self.zahle('1000.00', datum=date(2027, 3, 10), mv=self.fmv)
        vortrag.refresh_from_db()
        miete.refresh_from_db()
        self.assertEqual((vortrag.ist_betrag, vortrag.status), (D('400.00'), 'ausgeglichen'))
        self.assertEqual((miete.ist_betrag, miete.status), (D('600.00'), 'teilbezahlt'))
        self.assertEqual({zu.sollstellung.typ for zu in self.zuordnungen(z)}, {'saldovortrag', 'miete'})

    def test_t5_explizit_gewaehlte_miete_zuerst(self):
        vortrag = self.vortrag()
        miete = self.sollstellung(MAERZ, mv=self.fmv)
        self.zahle('1200.00', datum=date(2027, 3, 10), mv=self.fmv, sollstellungs_ids=[miete.id])
        vortrag.refresh_from_db()
        miete.refresh_from_db()
        self.assertEqual((vortrag.ist_betrag, miete.status), (D('0'), 'ausgeglichen'))

    def test_t5_explizit_nur_vortrag_rest_guthaben(self):
        vortrag = self.vortrag()
        z = self.zahle('500.00', datum=date(2027, 3, 10), mv=self.fmv, sollstellungs_ids=[vortrag.id])
        vortrag.refresh_from_db()
        self.assertEqual(vortrag.status, 'ausgeglichen')
        self.assertEqual(z.guthaben, D('100.00'))

    def test_zahlung_stornieren_dreht_buchungen_zurueck(self):
        from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
        vortrag = self.vortrag()
        z = self.zahle('400.00', mv=self.fmv)
        storniere_miet_zahlung(z, 'Fehlbuchung', self.user)
        vortrag.refresh_from_db()
        self.assertEqual((vortrag.ist_betrag, vortrag.status), (D('0'), 'offen'))
        self.assertEqual(self.konto_saldo('41500'), D('0'))
        self.assertEqual(self.konto_saldo('41600'), D('0'))
        self.assertEqual(self.saldo_von(), D('-400.00'))


# ---------------------------------------------------------------------------
# T6: Nebenlaeufigkeit (soweit in der Test-DB abbildbar: DB-Constraint + Fallback)
# ---------------------------------------------------------------------------

class SaldovortragNebenlaeufigkeitTest(SvIstBasis):

    def test_t6_db_constraint_zweiter_aktiver_vortrag(self):
        ss = self.vortrag()
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietSollstellung.objects.create(
                objekt=ss.objekt, mietvertrag=ss.mietvertrag, personenkonto=ss.personenkonto, typ='saldovortrag',
                periode=STICHTAG, leistung_von=STICHTAG, leistung_bis=STICHTAG, tage_anteil=0, tage_monat=28,
                faellig_am=STICHTAG, opos_nr='999999000000011', umsatzsteuer_option=False, ust_satz=D('0'),
                objekt_ust_pflichtig=False, versteuerung_objekt='ist', buchungsmethode='ist',
                kaltmiete_monat=D('0'), nk_monat=D('0'), summe_netto=D('1'), summe_ust=D('0'), summe_brutto=D('1'),
                erstellt_von=self.user,
            )
        # storniert zaehlt nicht mehr
        storniere_miet_sollstellung(ss, self.user, 'x')
        self.assertEqual(self.vortrag().typ, 'saldovortrag')

    def test_t6_db_constraint_steuerfrei_check(self):
        ss = self.vortrag()
        storniere_miet_sollstellung(ss, self.user, 'x')
        for aenderung in ({'umsatzsteuer_option': True}, {'summe_ust': D('1'), 'summe_netto': D('399'), 'umsatzsteuer_option': True}):
            with self.subTest(aenderung), self.assertRaises(IntegrityError), transaction.atomic():
                MietSollstellung.objects.filter(pk=ss.pk).update(**aenderung)

    def test_t6_paralleler_zweiter_versuch_hit_constraint_wird_validation_error(self):
        """Simuliert die Race: die Vorpruefung sieht den (parallel angelegten) Vortrag nicht -> Constraint greift."""
        self.vortrag()
        with mock.patch.object(sv_service, '_pruefe_keine_aeltere_historie'):
            with self.assertRaises(SaldovortragBereitsVorhanden):
                self.vortrag('7.00', '0')
        self.assertEqual(self.aktive_vortraege().count(), 1)
        self.assertEqual(MietSollstellungPosition.objects.filter(sollstellung__typ='saldovortrag').count(), 2)

    def test_t6_sperrreihenfolge_personenkonto_vor_vertrag(self):
        from apps.konten.models import Personenkonto
        from apps.personen.models import Mietvertrag
        eltern = mock.Mock()
        with mock.patch.object(Personenkonto.objects, 'select_for_update',
                               wraps=Personenkonto.objects.select_for_update) as m_pk, \
             mock.patch.object(Mietvertrag.objects, 'select_for_update',
                               wraps=Mietvertrag.objects.select_for_update) as m_mv:
            eltern.attach_mock(m_pk, 'pk')
            eltern.attach_mock(m_mv, 'mv')
            self.vortrag()
        self.assertEqual([c[0] for c in eltern.mock_calls if c[0] in ('pk', 'mv')][:2], ['pk', 'mv'])
