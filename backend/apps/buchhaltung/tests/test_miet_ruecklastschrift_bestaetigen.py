"""Stufe 4f-2a: Mieter-Rücklastschrift-Hinweis BESTÄTIGEN (finanzwirksam) — Service, API, Mandatssperre, Mini-Patch.

Service: ``bestaetige_hinweis`` / ``bestaetigen_vorschau`` (miet_ruecklastschrift_hinweis_bestaetigen_service).
Routen (Praefix /api/v1/):
  GET  miet-ruecklastschrift-hinweise/<id>/bestaetigen-vorschau/   (nur lesend)
  POST miet-ruecklastschrift-hinweise/<id>/bestaetigen/            (bucht NUR hier, auf expliziten Aufruf)

Prüft: Bilanz je Beleg, 13650/Bank-Ausgleich, Ist-/Soll-Versteuerung, WJ-Grenze, Doppelklick, Mehrdeutigkeit,
gesperrte Ergebnisse, nur_verknuepfen, Kontoumsatz-Pflicht und -Prüfungen, Gebührenblock, Mandatssperre (C9),
WEG-Gegenprobe und den Erkennungs-Mini-Patch (Rückbuchung nie per gelernter Regel automatisch buchen).
"""
import uuid
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.db.models import Sum
from rest_framework.test import APIClient

from apps.buchhaltung.models import (
    BankMatchRegel, Buchung, HausgeldSollstellung, HausgeldSollstellungslauf, Kontoumsatz,
    MietRuecklastschriftHinweis, MietSollstellung, MietZahlung,
)
from apps.buchhaltung.services import camt054_service
from apps.buchhaltung.services import miet_ruecklastschrift_hinweis_bestaetigen_service as svc
from apps.buchhaltung.services.ebanking_buchungs_service import (
    MSG_MIETZAHLUNG_STORNO_AM_MIETERKONTO, MSG_RUECKLASTSCHRIFT_NICHT_STORNIERBAR, storniere,
)
from apps.buchhaltung.services.ebanking_erkennungs_service import verwendungszweck_hash
from apps.buchhaltung.services.miet_ruecklastschrift_hinweis_bestaetigen_service import (
    BestaetigenKonfliktFehler, bestaetige_hinweis, bestaetigen_vorschau,
)
from apps.buchhaltung.services.miet_ruecklastschrift_hinweis_verwerfen_service import HinweisNichtOffenFehler
from apps.buchhaltung.services.miet_zahlung_service import (
    ruecklastschrift_miet_zahlung, storniere_miet_zahlung,
)
from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr
from apps.buchhaltung.tests.miet_basis import D, SERVICE, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_lastschrift_hilfen import LsBasis, LsIstBasis, kandidaten
from apps.buchhaltung.tests.test_miet_erkennung import FREMD_IBAN, P_IBAN_NORM, ErkennungsBasis
from apps.buchhaltung.tests.test_miet_ruecklastschrift_hinweis import camt054, tx_xml, verarbeite
from apps.konten.models import Konto
from apps.objekte.models import Bankkonto, Einheit, Objekt, Wirtschaftsjahr
from apps.personen.models import EigentumsVerhaeltnis, SEPAMandat

URL = '/api/v1/miet-ruecklastschrift-hinweise/'
IBAN = 'DE02120300000000202051'                 # IBAN der camt.054 (= Konto des Objekts in diesen Tests)
RUECK = date(2027, 3, 3)
CHRGS = '<Chrgs><Amt Ccy="EUR">4.50</Amt></Chrgs>'


class _BestMixin:
    """Februar-Sollstellung, Lastschrift (Einzug 28.02.2027), Zahlung ``self.z``, Hinweis ``self.h`` (eindeutig, AM04, Gebühr 4,50)."""

    def setUp(self):
        super().setUp()
        self.bankkonto.iban = IBAN
        self.bankkonto.save(update_fields=['iban'])
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41941', kontoname='Erlöse Rücklastschriftgebühren',
                             kontoart='standard')
        self.ss = self.sollstellung()
        self.lauf1 = self.lauf()
        self.z = self.zahlung_zu(self.lauf1)
        self.e2e = self.ss.opos_nr
        self.h = self.neuer_hinweis()

    # --- Aufbau ---------------------------------------------------------------------------------
    def neuer_hinweis(self, e2e=None, rcode='AM04', chrgs=CHRGS, buchungsdatum='2027-03-03', ref='TX-1', ntry='N1'):
        e2e = e2e or self.e2e
        verarbeite(camt054(tx_xml(e2e, rcode=rcode, chrgs=chrgs, ref=ref), ntry_ref=ntry, buchungsdatum=buchungsdatum))
        return MietRuecklastschriftHinweis.objects.get(e2e=e2e, r_code=rcode, status='offen')

    def neuer_ku(self, betrag='-1428.00', datum=RUECK):
        return self.neuer_kontoumsatz(betrag, datum)

    def rueck_buche(self, zahlung):
        return ruecklastschrift_miet_zahlung(zahlung, self.user, 'manuell (AM04)', RUECK, self.bank_konto)

    def mit_r_code(self, code):
        MietRuecklastschriftHinweis.objects.filter(pk=self.h.pk).update(r_code=code)
        self.h.refresh_from_db()

    def bestaetige(self, h=None, **kw):
        h = h or self.h
        if kw.get('modus', 'buchen') == 'buchen':
            kw.setdefault('grund', 'Rückgabe laut Bank')
            if kw.get('kontoumsatz') is None:
                kw.setdefault('ohne_kontoumsatz_grund', 'Umsatz noch nicht importiert')
        return bestaetige_hinweis(h, self.user, **kw)

    def frisch(self, obj):
        obj.refresh_from_db()
        return obj

    def zustand(self):
        self.z.refresh_from_db()
        return {
            'buchung': Buchung.objects.count(), 'sollstellung': MietSollstellung.objects.count(),
            'ss': [(s.ist_betrag, s.status_cached) for s in MietSollstellung.objects.order_by('pk')],
            'zahlung': (self.z.status, self.z.betrag_zugeordnet, self.z.storno_buchung_id),
            'hinweis': list(MietRuecklastschriftHinweis.objects.order_by('pk').values_list(
                'pk', 'status', 'miet_zahlung_id', 'uebernommen_am', 'ruecklastschrift_buchung_id', 'gebuehr_sollstellung_id')),
            'kontoumsatz': list(Kontoumsatz.objects.order_by('pk').values_list('pk', 'status', 'buchung_id')),
            'mandate': list(SEPAMandat.objects.order_by('pk').values_list('pk', 'aktiv')),
        }

    def gegenbuchungen(self, zahlung=None):
        return Buchung.objects.filter(miet_zahlung=zahlung or self.z, storno_von__isnull=False)

    def mandat_aktiv(self):
        return self.frisch(self.mandat).aktiv


class _BestBasis(_BestMixin, LsBasis):
    """Soll-Methode, pflichtig."""


class _BestIstBasis(_BestMixin, LsIstBasis):
    """Ist-Methode, pflichtig."""


# ---------------------------------------------------------------------------
# Buchen
# ---------------------------------------------------------------------------

class BuchenTest(_BestBasis):

    def test_buchen_mit_kontoumsatz_setzt_alles(self):
        ku = self.neuer_ku()
        erg = self.bestaetige(kontoumsatz=ku)
        self.assertEqual((erg.modus, erg.mandat_gesperrt, erg.gebuehr_sollstellung), ('buchen', False, None))
        z, h, ku = self.frisch(self.z), self.frisch(self.h), self.frisch(ku)
        self.assertEqual(z.status, 'zurueckgegeben')
        self.assertEqual((h.status, h.miet_zahlung, h.uebernommen_von), ('uebernommen', z, self.user))
        self.assertIsNotNone(h.uebernommen_am)
        self.assertEqual(h.ruecklastschrift_buchung, z.storno_buchung)
        self.assertIsNone(h.gebuehr_sollstellung)
        gegen = z.storno_buchung
        self.assertEqual(
            (gegen.soll_konto, gegen.personenkonto, gegen.haben_konto.kontonummer, gegen.betrag, gegen.buchungsdatum,
             gegen.wirtschaftsjahr, gegen.storno_von),
            (None, self.mv.personenkonto, '18000', D('1428.00'), RUECK, self.wj, z.buchung),
        )
        self.assertEqual((ku.status, ku.buchung, ku.verbucht_von), ('verbucht', gegen, self.user))
        ss = self.frisch(self.ss)
        self.assertEqual((ss.ist_betrag, ss.status), (D('0.00'), 'offen'))
        self.assertFalse(z.zuordnungen.filter(storniert_am__isnull=True).exists())
        self.assertIn(f'camt.054-Hinweis {h.pk}', z.storniert_grund)

    def test_bilanz_soll_gleich_haben_je_beleg_und_konten_ausgeglichen(self):
        self.bestaetige(kontoumsatz=self.neuer_ku())
        for b in Buchung.objects.filter(objekt=self.objekt):
            self.assertGreater(b.betrag, 0)
            self.assertTrue(b.soll_konto_id or b.personenkonto_id, b.belegnr)
            self.assertTrue(b.haben_konto_id or b.personenkonto_id, b.belegnr)
        kopf = self.z.buchung
        orig = Buchung.objects.filter(belegnr=kopf.belegnr, storno_von__isnull=True).aggregate(s=Sum('betrag'))['s']
        gegen = Buchung.objects.filter(belegnr=kopf.belegnr, storno_von__isnull=False).aggregate(s=Sum('betrag'))['s']
        self.assertEqual(orig, gegen)
        # Sammelgutschrift der Bank (Bank an 13650, wie 1b2) -> 13650 ausgeglichen, Bank netto 0 (Gutschrift - Rückbuchung)
        Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('020'), betrag=D('1428.00'), soll_konto=self.bank_konto,
            haben_konto=self.konto_13650, buchungsdatum=date(2027, 3, 1), wirtschaftsjahr=self.wj,
            status='festgeschrieben', belegnr='EB-TEST-1', erstellt_von=self.user,
        )
        self.assertEqual(self.konto_saldo('13650'), D('0.00'))
        self.assertEqual(self.konto_saldo('18000'), D('0.00'))
        self.assertEqual(self.pk_saldo(), D('-1428.00'))         # Sollstellung wieder offen (Forderung)

    def test_ohne_kontoumsatz_mit_grund(self):
        self.bestaetige(ohne_kontoumsatz_grund='Umsatz fehlt im Import')
        z = self.frisch(self.z)
        self.assertEqual(z.status, 'zurueckgegeben')
        self.assertIn('ohne Kontoumsatz: Umsatz fehlt im Import', z.storniert_grund)
        self.assertEqual(self.frisch(self.h).status, 'uebernommen')

    def test_kontoumsatz_pflicht_oder_begruendeter_ausweg(self):
        ku = self.neuer_ku()
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            bestaetige_hinweis(self.h, self.user, modus='buchen', grund='x')
        with self.assertRaises(ValidationError):
            bestaetige_hinweis(self.h, self.user, modus='buchen', grund='x', ohne_kontoumsatz_grund='   ')
        with self.assertRaises(ValidationError):                    # nicht beides
            bestaetige_hinweis(self.h, self.user, modus='buchen', grund='x', kontoumsatz=ku, ohne_kontoumsatz_grund='y')
        self.assertEqual(self.zustand(), vorher)

    def test_grund_ist_pflicht_beim_buchen(self):
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            bestaetige_hinweis(self.h, self.user, modus='buchen', grund=' ', ohne_kontoumsatz_grund='y')
        self.assertEqual(self.zustand(), vorher)

    def test_modus_und_benutzer_pflicht(self):
        with self.assertRaises(ValidationError):
            bestaetige_hinweis(self.h, self.user, modus='egal')
        with self.assertRaises(ValidationError):
            bestaetige_hinweis(self.h, None, modus='buchen', grund='x', ohne_kontoumsatz_grund='y')

    def test_kontoumsatz_pruefungen_400_und_nichts_geschrieben(self):
        bk2 = Bankkonto.objects.create(objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Zweit',
                                       iban='DE07501900000300275599')
        anderes = lege_objekt('990499')
        lege_wj(anderes)
        faelle = {
            'betrag': dict(betrag='-1000.00'),
            'datum': dict(datum=date(2027, 3, 4)),
            'positiv': dict(betrag='1428.00'),
            'iban': dict(bankkonto=bk2),
            'ohne_bankkonto': dict(bankkonto='keins'),
            'objekt': dict(objekt=anderes),
            'status': dict(status='verbucht'),
        }
        for name, f in faelle.items():
            with self.subTest(name):
                ku = self.neuer_ku(f.get('betrag', '-1428.00'), f.get('datum', RUECK))
                if 'bankkonto' in f:
                    ku.bankkonto = None if f['bankkonto'] == 'keins' else f['bankkonto']
                if 'objekt' in f:
                    ku.objekt = f['objekt']
                if 'status' in f:
                    ku.status = f['status']
                ku.save()
                vorher = self.zustand()
                with self.assertRaises(ValidationError):
                    self.bestaetige(kontoumsatz=ku)
                self.assertEqual(self.zustand(), vorher)

    def test_kontoumsatz_schon_an_mietzahlung_verknuepft_wird_abgelehnt(self):
        ku = self.neuer_ku()
        MietZahlung.objects.filter(pk=self.z.pk).update(kontoumsatz=ku)       # Test-Fabrikation
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            self.bestaetige(kontoumsatz=ku)
        self.assertEqual(self.zustand(), vorher)

    def test_ebanking_storno_des_rueckbuchungsumsatzes_neue_meldung(self):
        ku = self.neuer_ku()
        self.bestaetige(kontoumsatz=ku)
        ku = self.frisch(ku)
        with self.assertRaises(ValidationError) as cm:
            storniere(ku, 'Fehlbuchung', self.user)
        self.assertIn('Rücklastschrift – nicht stornierbar', ' '.join(cm.exception.messages))
        self.assertNotIn(MSG_MIETZAHLUNG_STORNO_AM_MIETERKONTO, ' '.join(cm.exception.messages))
        self.assertEqual(MSG_RUECKLASTSCHRIFT_NICHT_STORNIERBAR.split('.')[0], 'Rücklastschrift – nicht stornierbar')
        self.assertEqual((self.frisch(self.z).status, self.frisch(ku).status), ('zurueckgegeben', 'verbucht'))

    def test_andere_storno_gegenbuchung_behaelt_die_alte_meldung(self):
        """Nur Rückbuchungen (Status zurueckgegeben) bekommen die neue Meldung; sonst bleibt die alte."""
        storniere_miet_zahlung(self.z, 'Test', self.user)
        ku = self.neuer_ku()
        ku.status, ku.buchung = 'verbucht', self.frisch(self.z).storno_buchung
        ku.save()
        with self.assertRaises(ValidationError) as cm:
            storniere(ku, 'x', self.user)
        self.assertEqual(cm.exception.messages, [MSG_MIETZAHLUNG_STORNO_AM_MIETERKONTO])

    def test_doppelklick_zweiter_aufruf_409_und_nur_eine_buchung(self):
        self.bestaetige()
        anzahl = Buchung.objects.count()
        with self.assertRaises(HinweisNichtOffenFehler):
            self.bestaetige()
        self.assertEqual(Buchung.objects.count(), anzahl)
        self.assertEqual(self.gegenbuchungen().count(), 1)

    def test_verworfener_hinweis_nicht_bestaetigbar(self):
        MietRuecklastschriftHinweis.objects.filter(pk=self.h.pk).update(status='verworfen', verworfen_grund='x')
        with self.assertRaises(HinweisNichtOffenFehler):
            self.bestaetige()

    def test_datum_aus_valuta_ersatzweise_und_eingabe(self):
        MietRuecklastschriftHinweis.objects.filter(pk=self.h.pk).update(buchungsdatum=None, valutadatum=date(2027, 3, 4))
        self.bestaetige()
        self.assertEqual(self.frisch(self.z).storno_buchung.buchungsdatum, date(2027, 3, 4))

    def test_ohne_jedes_datum_ist_eingabe_pflicht(self):
        MietRuecklastschriftHinweis.objects.filter(pk=self.h.pk).update(buchungsdatum=None, valutadatum=None)
        with self.assertRaises(ValidationError):
            self.bestaetige()
        self.bestaetige(datum=date(2027, 3, 5))
        self.assertEqual(self.frisch(self.z).storno_buchung.buchungsdatum, date(2027, 3, 5))

    def test_eingabe_datum_weicht_vom_hinweis_ab(self):
        with self.assertRaises(ValidationError):
            self.bestaetige(datum=date(2027, 3, 5))

    def test_bankkonto_unbekannt_oder_fremd_ohne_kontoumsatz(self):
        Bankkonto.objects.filter(pk=self.bankkonto.pk).update(iban='DE07501900000300275599')
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            self.bestaetige()
        self.assertEqual(self.zustand(), vorher)

    def test_ruecklagenkonto_waehlt_18911(self):
        Bankkonto.objects.filter(pk=self.bankkonto.pk).update(konto_typ='ruecklage')
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='18911', kontoname='Bank Rücklage', kontoart='standard')
        self.bestaetige()
        self.assertEqual(self.frisch(self.z).storno_buchung.haben_konto.kontonummer, '18911')

    def test_nie_gegen_13650(self):
        self.bestaetige()
        self.assertNotEqual(self.frisch(self.z).storno_buchung.haben_konto.kontonummer, '13650')

    def test_keine_ausfuehrung_ohne_aufruf_vorschau_bucht_nicht(self):
        vorher = self.zustand()
        bestaetigen_vorschau(self.h)
        self.assertEqual(self.zustand(), vorher)


# ---------------------------------------------------------------------------
# Ist-/Soll-Versteuerung
# ---------------------------------------------------------------------------

class SollVersteuerungTest(_BestBasis):

    def test_soll_methode_nur_kopf_gegengebucht(self):
        self.assertFalse(self.teilbuchungen(self.z).exists())
        self.bestaetige()
        self.assertEqual(self.gegenbuchungen().count(), 1)


class IstVersteuerungTest(_BestIstBasis):

    def test_ist_methode_teilbuchungen_gedreht_datum_und_steuerschluessel(self):
        teile = list(self.teilbuchungen(self.z).select_related('soll_konto', 'haben_konto'))
        self.assertGreaterEqual(len(teile), 2)
        self.assertIn('1776', {t.haben_konto.kontonummer for t in teile})
        self.bestaetige()
        for t in teile:
            gegen = Buchung.objects.get(storno_von=t)
            nr = lambda konto: konto.kontonummer if konto else None
            self.assertEqual((nr(gegen.soll_konto), nr(gegen.haben_konto)), (nr(t.haben_konto), nr(t.soll_konto)))
            self.assertEqual((gegen.steuer_kz, gegen.ust_satz, gegen.betrag), (t.steuer_kz, t.ust_satz, t.betrag))
            self.assertEqual((gegen.buchungsdatum, gegen.miet_zahlung), (RUECK, self.z))
        self.assertEqual(self.gegenbuchungen().count(), 1 + len(teile))
        self.assertEqual(self.konto_saldo('1776'), D('0.00'))            # USt-Minderung = Gegenbuchung
        self.assertEqual(self.frisch(self.ss).ist_betrag, D('0.00'))

    def test_vorschau_zeigt_ust_zeilen(self):
        v = bestaetigen_vorschau(self.h)
        arten = [z['art'] for z in v['buchungszeilen']]
        self.assertEqual(arten.count('kopf'), 1)
        self.assertGreaterEqual(arten.count('teilbuchung'), 2)
        ust = [z for z in v['buchungszeilen'] if z['art'] == 'teilbuchung' and z['steuer_kz']]
        self.assertTrue(ust)
        self.assertTrue(all(z['ust_satz'] is not None for z in ust if z['soll']['kontonummer'] == '1776'))


# ---------------------------------------------------------------------------
# Wirtschaftsjahr-Grenze
# ---------------------------------------------------------------------------

class WjGrenzeTest(_BestBasis):
    """Einzug 28.12.2027 (WJ 2027), Rücklastschrift 03.01.2028 -> alles im WJ 2028; WJ geschlossen/fehlend -> harter Fehler."""

    def setUp(self):
        super().setUp()
        p = mock.patch(f'{SERVICE}._heute', return_value=date(2028, 1, 10))
        p.start()
        self.addCleanup(p.stop)
        self.ss_dez = self.sollstellung(periode=date(2027, 12, 1))
        self.lauf_dez = self.lauf(date(2027, 12, 28))
        self.z_dez = self.zahlung_zu(self.lauf_dez)
        self.h_dez = self.neuer_hinweis(e2e=self.ss_dez.opos_nr, buchungsdatum='2028-01-03', ref='TX-D', ntry='D')
        self.z = self.z_dez                                      # fuer zustand()

    def wj28(self, status='offen', mit_bank=True):
        wj = lege_wj(self.objekt, 2028, status=status)
        if mit_bank:
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer='13650', kontoname='DCL', kontoart='standard')
        return wj

    def test_ruecklastschrift_im_neuen_wirtschaftsjahr(self):
        wj = self.wj28()
        self.bestaetige(self.h_dez)
        z = self.frisch(self.z_dez)
        gegen = z.storno_buchung
        self.assertEqual((gegen.buchungsdatum, gegen.wirtschaftsjahr, gegen.haben_konto.wirtschaftsjahr), (date(2028, 1, 3), wj, wj))
        self.assertEqual(self.z_dez.buchung.wirtschaftsjahr, self.wj)       # Original bleibt in WJ 2027
        self.assertEqual(self.frisch(self.h_dez).ruecklastschrift_buchung, gegen)

    def test_wj_geschlossen_harter_fehler_nichts_geschrieben(self):
        self.wj28(status='abgeschlossen')
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as cm:
            self.bestaetige(self.h_dez)
        self.assertIn('abgeschlossen', ' '.join(cm.exception.messages))
        self.assertEqual(self.zustand(), vorher)

    def test_wj_fehlt_harter_fehler_kein_ausweichen_auf_heute(self):
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            self.bestaetige(self.h_dez)
        self.assertEqual(self.zustand(), vorher)

    def test_bankkonto_fehlt_im_neuen_wj_harter_fehler(self):
        self.wj28(mit_bank=False)
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            self.bestaetige(self.h_dez)
        self.assertEqual(self.zustand(), vorher)

    def test_vorschau_meldet_geschlossenes_wj_als_sperrgrund(self):
        self.wj28(status='abgeschlossen')
        v = bestaetigen_vorschau(self.h_dez)
        self.assertFalse(v['kann_bestaetigen'])
        self.assertTrue(any('abgeschlossen' in g for g in v['sperrgruende']), v['sperrgruende'])


# ---------------------------------------------------------------------------
# Mehrdeutigkeit, gesperrte Ergebnisse, Zustand der Zahlung
# ---------------------------------------------------------------------------

class MehrdeutigTest(_BestBasis):

    def setUp(self):
        super().setUp()
        MietRuecklastschriftHinweis.objects.all().delete()
        self.rueck_buche(self.z)
        self.lauf2 = self.lauf(date(2027, 3, 28))
        self.z2 = self.zahlung_zu(self.lauf2)
        MietZahlung.objects.filter(pk=self.z.pk).update(status='aktiv')          # Test-Fabrikation: beide aktiv
        self.h = self.neuer_hinweis(buchungsdatum='2027-03-30')
        self.assertEqual((self.h.ergebnis, self.h.miet_zahlung_id), ('mehrdeutig', None))

    def test_ohne_zahlung_id_400(self):
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            self.bestaetige()
        self.assertEqual(self.zustand(), vorher)

    def test_mit_fremder_zahlung_id_400(self):
        for zid in (uuid.uuid4(), 'kein-uuid'):
            with self.assertRaises(ValidationError):
                self.bestaetige(zahlung_id=zid)

    def test_mit_gueltiger_zahlung_id_bucht_genau_diese(self):
        self.bestaetige(zahlung_id=self.z2.pk)
        self.assertEqual(self.frisch(self.z2).status, 'zurueckgegeben')
        self.assertEqual(self.frisch(self.h).miet_zahlung_id, self.z2.pk)
        self.assertEqual(self.frisch(self.h).status, 'uebernommen')

    def test_unique_riegel_wird_409(self):
        h = self.h
        MietRuecklastschriftHinweis.objects.create(
            import_log=h.import_log, schluessel='y' * 64, konto_iban=h.konto_iban, e2e=h.e2e,
            betrag_original=h.betrag_original, betrag_buchung=h.betrag_buchung, ergebnis='eindeutig',
            miet_zahlung=self.z2, objekt=self.objekt,
        )
        vorher = self.zustand()
        with self.assertRaises(BestaetigenKonfliktFehler):
            self.bestaetige(zahlung_id=self.z2.pk)
        self.assertEqual(self.zustand(), vorher)

    def test_vorschau_ohne_auswahl_keine_buchungszeilen_nichts_vorselektiert(self):
        v = bestaetigen_vorschau(self.h)
        self.assertTrue(v['zahlung_auswahl_erforderlich'])
        self.assertIsNone(v['zahlung'])
        self.assertEqual((v['buchungszeilen'], v['modus_moeglich'], v['kann_bestaetigen']), ([], [], False))
        self.assertEqual(len([k for k in v['zahlung_kandidaten'] if k['in_frage']]), 2)

    def test_vorschau_mit_zahlung_id(self):
        v = bestaetigen_vorschau(self.h, zahlung_id=self.z2.pk)
        self.assertFalse(v['zahlung_auswahl_erforderlich'])
        self.assertEqual((v['zahlung']['id'], v['modus_moeglich']), (str(self.z2.pk), ['buchen']))
        self.assertEqual(len(v['buchungszeilen']), 1)


class GesperrteErgebnisseTest(_BestBasis):

    def test_gesperrte_ergebnisse_nur_verwerfen(self):
        for ergebnis in svc.GESPERRTE_ERGEBNISSE:
            with self.subTest(ergebnis):
                MietRuecklastschriftHinweis.objects.filter(pk=self.h.pk).update(ergebnis=ergebnis)
                vorher = self.zustand()
                with self.assertRaises(ValidationError) as cm:
                    self.bestaetige(self.frisch(self.h))
                self.assertNotIsInstance(cm.exception, (HinweisNichtOffenFehler, BestaetigenKonfliktFehler))
                self.assertEqual(self.zustand(), vorher)
                v = bestaetigen_vorschau(self.frisch(self.h))
                self.assertFalse(v['kann_bestaetigen'])
                self.assertTrue(v['sperrgruende'])

    def test_betrag_abweichend_live_geprueft(self):
        MietRuecklastschriftHinweis.objects.filter(pk=self.h.pk).update(betrag_original=D('1000.00'))
        with self.assertRaises(ValidationError):
            self.bestaetige(self.frisch(self.h))

    def test_zahlung_inzwischen_storniert_409(self):
        storniere_miet_zahlung(self.z, 'Test', self.user)
        vorher = self.zustand()
        with self.assertRaises(BestaetigenKonfliktFehler):
            self.bestaetige()
        self.assertEqual(self.zustand(), vorher)

    def test_manuell_schon_zurueckgegeben_buchen_gesperrt_nur_verknuepfen(self):
        self.rueck_buche(self.z)
        self.z.refresh_from_db()
        with self.assertRaises(ValidationError):
            self.bestaetige()
        anzahl = Buchung.objects.count()
        self.bestaetige(modus='nur_verknuepfen')
        self.assertEqual(Buchung.objects.count(), anzahl)                      # bucht NICHTS
        h = self.frisch(self.h)
        self.assertEqual((h.status, h.ruecklastschrift_buchung, h.uebernommen_von), ('uebernommen', self.z.storno_buchung, self.user))
        self.assertIsNone(h.gebuehr_sollstellung)

    def test_hinweis_bereits_zurueckgegeben_nur_verknuepfen(self):
        MietRuecklastschriftHinweis.objects.all().delete()
        self.rueck_buche(self.z)
        h = self.neuer_hinweis()
        self.assertEqual((h.ergebnis, h.miet_zahlung_id), ('bereits_zurueckgegeben', self.z.pk))
        anzahl = Buchung.objects.count()
        with self.assertRaises(ValidationError):
            self.bestaetige(h)
        self.bestaetige(h, modus='nur_verknuepfen')
        self.assertEqual(Buchung.objects.count(), anzahl)
        self.assertEqual(self.frisch(h).status, 'uebernommen')

    def test_nur_verknuepfen_bei_aktiver_zahlung_abgelehnt(self):
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            self.bestaetige(modus='nur_verknuepfen')
        self.assertEqual(self.zustand(), vorher)

    def test_nur_verknuepfen_ohne_gebuehr_und_kontoumsatz(self):
        self.rueck_buche(self.z)
        for kw in ({'gebuehr': {'betrag': D('1.00'), 'grund_code': 'keine_deckung'}}, {'kontoumsatz': self.neuer_ku()}):
            with self.assertRaises(ValidationError):
                self.bestaetige(modus='nur_verknuepfen', **kw)


# ---------------------------------------------------------------------------
# Gebühr
# ---------------------------------------------------------------------------

def _gebuehr(betrag='4.50', code='keine_deckung', beleg=''):
    return {'betrag': D(betrag), 'grund_code': code, 'beleg_hinweis': beleg}


class GebuehrTest(_BestBasis):

    def gebuehr_ss(self, **filter):
        return MietSollstellung.objects.filter(typ='ruecklastschriftgebuehr', **filter)

    def test_default_ohne_gebuehr(self):
        self.bestaetige()
        self.assertFalse(self.gebuehr_ss().exists())
        self.assertIsNone(self.frisch(self.h).gebuehr_sollstellung)

    def test_mit_gebuehr_buchung_pk_an_41941_nicht_steuerbar(self):
        erg = self.bestaetige(gebuehr=_gebuehr())
        ss = self.gebuehr_ss().get()
        self.assertEqual(erg.gebuehr_sollstellung, ss)
        self.assertEqual(self.frisch(self.h).gebuehr_sollstellung, ss)
        self.assertEqual((ss.summe_brutto, ss.summe_ust, ss.grund_code, ss.bezug_zahlung), (D('4.50'), D('0.00'), 'keine_deckung', self.z))
        self.assertIn('camt.054 Import', ss.beleg_hinweis)
        self.assertIn(self.e2e, ss.beleg_hinweis)
        self.assertIn('4.50', ss.beleg_hinweis)
        b = Buchung.objects.get(miet_sollstellung=ss)
        self.assertEqual((b.soll_konto, b.personenkonto, b.haben_konto.kontonummer, b.steuer_kz, b.betrag),
                         (None, self.mv.personenkonto, '41941', 'nicht_steuerbar', D('4.50')))
        self.assertEqual(ss.positionen.get().ba.nr, '941')

    def test_niedrigerer_betrag_und_eigener_beleg_hinweis(self):
        self.bestaetige(gebuehr=_gebuehr('3.00', 'konto_erloschen', 'Kontoauszug 03.03.'))
        ss = self.gebuehr_ss().get()
        self.assertEqual((ss.summe_brutto, ss.beleg_hinweis), (D('3.00'), 'Kontoauszug 03.03.'))

    def test_r_code_sperre_md01_md06_md07_ag01_am05_be05(self):
        for code in ('MD01', 'MD06', 'MD07', 'AG01', 'AM05', 'BE05', 'md06'):
            with self.subTest(code):
                self.mit_r_code(code)
                vorher = self.zustand()
                with self.assertRaises(ValidationError):
                    self.bestaetige(self.h, gebuehr=_gebuehr())
                self.assertEqual(self.zustand(), vorher)
                self.assertFalse(self.gebuehr_ss().exists())
                self.assertFalse(svc.gebuehr_regel(code)['erlaubt'])

    def test_r_code_vorbelegung(self):
        self.assertEqual(svc.gebuehr_regel('AM04')['grund_code'], 'keine_deckung')
        self.assertEqual(svc.gebuehr_regel('AC04')['grund_code'], 'konto_erloschen')
        self.assertEqual(svc.gebuehr_regel('MS02')['grund_code'], 'widerspruch_unberechtigt')
        for code in ('AC01', 'AC06', 'MS03', 'SL01', 'RR01', '', 'XX99'):
            regel = svc.gebuehr_regel(code)
            self.assertEqual((regel['erlaubt'], regel['grund_code']), (True, None), code)

    def test_sonstige_r_codes_erlauben_gebuehr_mit_pflicht_grund(self):
        self.mit_r_code('AC01')
        self.bestaetige(self.h, gebuehr=_gebuehr(code='sonstiges_vom_mieter_zu_vertreten'))
        self.assertEqual(self.gebuehr_ss().get().grund_code, 'sonstiges_vom_mieter_zu_vertreten')

    def test_obergrenze_hinweis_gebuehr(self):
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            self.bestaetige(gebuehr=_gebuehr('4.51'))
        self.assertEqual(self.zustand(), vorher)

    def test_ungueltige_gebuehr_angaben(self):
        vorher = self.zustand()
        for g in (_gebuehr('0.00'), _gebuehr('-1.00'), _gebuehr(code=''), _gebuehr(code='quatsch'),
                  {'betrag': None, 'grund_code': 'keine_deckung'}, 'abc', {'betrag': 'x', 'grund_code': 'keine_deckung'}):
            with self.subTest(g=g), self.assertRaises(ValidationError):
                self.bestaetige(gebuehr=g)
        self.assertEqual(self.zustand(), vorher)

    def test_ohne_bankgebuehr_in_der_datei_beleg_hinweis_pflicht(self):
        MietRuecklastschriftHinweis.objects.filter(pk=self.h.pk).update(gebuehr=None)
        with self.assertRaises(ValidationError):
            self.bestaetige(self.frisch(self.h), gebuehr=_gebuehr('2.00'))
        self.bestaetige(self.frisch(self.h), gebuehr=_gebuehr('2.00', beleg='Kontoauszug'))
        self.assertEqual(self.gebuehr_ss().get().summe_brutto, D('2.00'))

    def test_gebuehrenfehler_rollt_ruecklastschrift_mandatssperre_und_kontoumsatz_zurueck(self):
        self.mit_r_code('AC04')
        Konto.objects.filter(kontonummer='41941').delete()            # Kern der Gebühr scheitert
        ku = self.neuer_ku()
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            self.bestaetige(self.h, kontoumsatz=ku, gebuehr=_gebuehr(code='konto_erloschen'))
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual((self.frisch(self.z).status, self.frisch(ku).status, self.frisch(self.h).status),
                         ('aktiv', 'importiert', 'offen'))
        self.assertTrue(self.mandat_aktiv())
        self.assertFalse(self.gegenbuchungen().exists())

    def test_vorschau_gebuehrblock(self):
        g = bestaetigen_vorschau(self.h)['gebuehr']
        self.assertEqual((g['erlaubt'], g['obergrenze'], g['grund_code_vorbelegt'], g['default_aktiv'], g['beleg_hinweis_pflicht']),
                         (True, D('4.50'), 'keine_deckung', False, False))
        self.assertIn('keine_deckung', g['grund_codes'])
        self.mit_r_code('MD06')
        g = bestaetigen_vorschau(self.h)['gebuehr']
        self.assertFalse(g['erlaubt'])
        self.assertTrue(g['sperrgrund'])


# ---------------------------------------------------------------------------
# Mandatssperre (C9)
# ---------------------------------------------------------------------------

class MandatSperreTest(_BestBasis):

    def _bestaetige_mit(self, code, **kw):
        self.mit_r_code(code)
        return self.bestaetige(self.h, **kw)

    def _pruefe(self, code, erwartet_gesperrt):
        erg = self._bestaetige_mit(code)
        self.assertEqual(erg.mandat_gesperrt, erwartet_gesperrt)
        self.assertEqual(self.mandat_aktiv(), not erwartet_gesperrt)
        self.assertEqual(erg.mandat_referenz, self.mandat.mandatsreferenz if erwartet_gesperrt else '')
        self.assertEqual(self.frisch(self.z).status, 'zurueckgegeben')

    def test_ac04_sperrt(self):
        self._pruefe('AC04', True)

    def test_md01_sperrt(self):
        self._pruefe('MD01', True)

    def test_md07_sperrt(self):
        self._pruefe('MD07', True)

    def test_kleinschreibung_sperrt_ebenfalls(self):
        self._pruefe('ac04', True)

    def test_am04_sperrt_nicht(self):
        self._pruefe('AM04', False)

    def test_ms02_sperrt_nicht(self):
        self._pruefe('MS02', False)

    def test_andere_r_codes_sperren_nicht(self):
        for code in ('AC01', 'AC06', 'MD06', 'AG01', 'AM05', 'BE05', 'MS03', 'SL01', 'RR01', '', 'XX99'):
            self.assertFalse(svc.mandat_wird_gesperrt_bei(code), code)
        self._pruefe('MD06', False)

    def test_nur_verknuepfen_sperrt_nicht(self):
        self.rueck_buche(self.z)
        self.mit_r_code('AC04')
        erg = self.bestaetige(self.h, modus='nur_verknuepfen')
        self.assertFalse(erg.mandat_gesperrt)
        self.assertTrue(self.mandat_aktiv())

    def test_vertrag_ohne_aktives_mandat_kein_fehler(self):
        SEPAMandat.objects.filter(pk=self.mandat.pk).update(aktiv=False)
        erg = self._bestaetige_mit('AC04')
        self.assertFalse(erg.mandat_gesperrt)
        self.assertEqual(erg.mandat_referenz, '')

    def test_sammel_ev_und_fremde_mieter_mandate_bleiben_unberuehrt(self):
        mieter = self.mv.mieter
        sammel = SEPAMandat.objects.create(
            mandatsreferenz='SAMMEL-1', iban=IBAN, unterzeichnet_am=date(2026, 1, 1), person=mieter, aktiv=True)
        weg = Objekt.objects.create(
            objektnummer='90066', objekt_typ='WEG', bezeichnung='WEG Sperre', kurzbezeichnung='WSP',
            strasse='Teststr. 6', plz='12345', ort='Teststadt', verwaltung_seit=date(2020, 1, 1))
        einheit = Einheit.objects.create(objekt=weg, einheit_nr='1', einheit_typ='Wohnung', lage='EG')
        ev = EigentumsVerhaeltnis.objects.create(einheit=einheit, person=mieter, beginn=date(2020, 1, 1))
        ev_mandat = SEPAMandat.objects.create(
            mandatsreferenz='EV-1', iban=IBAN, unterzeichnet_am=date(2026, 1, 1), person=mieter,
            eigentumsverhaeltnis=ev, aktiv=True)
        mv2 = self.neuer_vertrag_mit_mandat()
        mandat2 = SEPAMandat.objects.get(mietvertrag=mv2)
        self._bestaetige_mit('AC04')
        self.assertFalse(self.mandat_aktiv())
        for m in (sammel, ev_mandat, mandat2):
            self.assertTrue(self.frisch(m).aktiv, m.mandatsreferenz)

    def test_naechster_kandidatenlauf_schliesst_vertrag_aus(self):
        self._bestaetige_mit('AC04')
        erg = kandidaten(self.objekt, date(2027, 3, 28))
        self.assertEqual([p['vertragsnummer'] for p in erg.ohne_mandat], [self.mv.vertragsnummer])
        self.assertEqual(erg.positionen, [])

    def test_kontrolle_ohne_sperre_bleibt_vertrag_einziehbar(self):
        self._bestaetige_mit('AM04')
        erg = kandidaten(self.objekt, date(2027, 3, 28))
        self.assertEqual(erg.ohne_mandat, [])
        self.assertEqual(len(erg.positionen), 1)

    def test_vorschau_zeigt_sperre_vorab(self):
        self.assertEqual(bestaetigen_vorschau(self.h)['mandat'], {'wird_gesperrt': False, 'referenz': None})
        self.mit_r_code('MD07')
        self.assertEqual(bestaetigen_vorschau(self.h)['mandat'],
                         {'wird_gesperrt': True, 'referenz': self.mandat.mandatsreferenz})
        self.assertTrue(self.mandat_aktiv())                                  # Vorschau sperrt nicht

    def test_reaktivierung_ueber_vorhandene_mandatspflege(self):
        """PATCH /api/v1/sepa-mandate/<id>/ {aktiv: true} macht ein gesperrtes Mieter-Mandat wieder aktiv."""
        self._bestaetige_mit('MD01')
        self.assertFalse(self.mandat_aktiv())
        client = APIClient()
        client.force_authenticate(self.user)
        r = client.patch(f'/api/v1/sepa-mandate/{self.mandat.pk}/', {'aktiv': True}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(self.mandat_aktiv())


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

class ApiTest(_BestBasis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def vorschau(self, h=None, **params):
        return self.client.get(f'{URL}{(h or self.h).pk}/bestaetigen-vorschau/', params)

    def post(self, h=None, **body):
        return self.client.post(f'{URL}{(h or self.h).pk}/bestaetigen/', body, format='json')

    def body(self, **kw):
        b = {'modus': 'buchen', 'grund': 'Rückgabe laut Bank', 'ohne_kontoumsatz_grund': 'Umsatz fehlt'}
        b.update(kw)
        return b

    # --- Vorschau -----------------------------------------------------------------------------------
    def test_vorschau_struktur_und_liest_nur(self):
        vorher = self.zustand()
        r = self.vorschau()
        self.assertEqual(r.status_code, 200, r.content)
        d = r.data
        self.assertEqual((d['hinweis_id'], d['ergebnis'], d['status'], d['r_code']), (str(self.h.pk), 'eindeutig', 'offen', 'AM04'))
        self.assertEqual((d['kann_bestaetigen'], d['modus_moeglich'], d['sperrgruende']), (True, ['buchen'], []))
        self.assertEqual((d['zahlung']['id'], d['zahlung']['betrag'], d['zahlung']['status']), (str(self.z.pk), '1428.00', 'aktiv'))
        self.assertFalse(d['zahlung_auswahl_erforderlich'])
        self.assertEqual((d['ruecklastschrift_datum'], d['datum_quelle']), ('2027-03-03', 'buchungsdatum'))
        self.assertEqual(d['bank_sachkonto']['kontonummer'], '18000')
        zeile = d['buchungszeilen'][0]
        self.assertEqual((zeile['art'], zeile['betrag'], zeile['buchungsdatum'], zeile['wirtschaftsjahr']),
                         ('kopf', '1428.00', '2027-03-03', 2027))
        self.assertTrue(zeile['soll']['personenkonto'])
        self.assertEqual(zeile['haben']['kontonummer'], '18000')
        self.assertEqual([(s['opos_nr'], s['betrag']) for s in d['sollstellungen_wieder_offen']], [(self.ss.opos_nr, '1428.00')])
        self.assertTrue(d['kontoumsatz_pflicht'])
        self.assertEqual(d['mandat'], {'wird_gesperrt': False, 'referenz': None})
        self.assertEqual((d['gebuehr']['erlaubt'], d['gebuehr']['obergrenze'], d['gebuehr']['grund_code_vorbelegt']),
                         (True, '4.50', 'keine_deckung'))
        self.assertEqual(self.zustand(), vorher)

    def test_vorschau_kontoumsatz_kandidat_wird_vorgewaehlt_aber_angezeigt(self):
        ku = self.neuer_ku()
        d = self.vorschau().data
        self.assertEqual([k['id'] for k in d['kontoumsatz_kandidaten']], [str(ku.pk)])
        self.assertTrue(d['kontoumsatz_kandidaten'][0]['datum_passt'])
        self.assertEqual(d['kontoumsatz_vorgewaehlt'], str(ku.pk))

    def test_vorschau_kandidat_mit_anderem_datum_wird_nicht_vorgewaehlt(self):
        ku = self.neuer_ku(datum=date(2027, 3, 5))
        d = self.vorschau().data
        self.assertEqual([k['id'] for k in d['kontoumsatz_kandidaten']], [str(ku.pk)])
        self.assertFalse(d['kontoumsatz_kandidaten'][0]['datum_passt'])
        self.assertIsNone(d['kontoumsatz_vorgewaehlt'])

    def test_vorschau_kandidatenfilter(self):
        self.neuer_ku('-1000.00')                          # Betrag
        self.neuer_ku(datum=date(2027, 3, 20))             # > 3 Tage
        bk2 = Bankkonto.objects.create(objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Z', iban='DE07501900000300275599')
        ku3 = self.neuer_ku()
        Kontoumsatz.objects.filter(pk=ku3.pk).update(bankkonto=bk2)       # fremde IBAN
        ku4 = self.neuer_ku()
        Kontoumsatz.objects.filter(pk=ku4.pk).update(status='verbucht')   # nicht offen
        self.assertEqual(self.vorschau().data['kontoumsatz_kandidaten'], [])

    def test_vorschau_mandat_und_status_nicht_offen(self):
        self.mit_r_code('AC04')
        self.assertEqual(self.vorschau().data['mandat'], {'wird_gesperrt': True, 'referenz': self.mandat.mandatsreferenz})
        self.mit_r_code('AM04')
        self.assertEqual(self.post(**self.body()).status_code, 200)
        d = self.vorschau().data
        self.assertEqual((d['kann_bestaetigen'], d['status']), (False, 'uebernommen'))

    def test_vorschau_bereits_zurueckgegeben_nur_verknuepfen(self):
        self.rueck_buche(self.z)
        d = self.vorschau().data
        self.assertEqual((d['modus_moeglich'], d['kann_bestaetigen']), (['nur_verknuepfen'], True))

    def test_vorschau_fehler_und_rechte(self):
        self.assertEqual(self.client.get(f'{URL}{uuid.uuid4()}/bestaetigen-vorschau/').status_code, 404)
        self.assertEqual(self.vorschau(zahlung_id='kein-uuid').status_code, 400)
        self.assertEqual(self.vorschau(kontoumsatz_id=str(uuid.uuid4())).status_code, 400)
        self.assertEqual(APIClient().get(f'{URL}{self.h.pk}/bestaetigen-vorschau/').status_code, 401)

    # --- Bestätigen -----------------------------------------------------------------------------------
    def test_bestaetigen_buchen_200_antwort(self):
        ku = self.neuer_ku()
        r = self.post(**self.body(kontoumsatz_id=str(ku.pk), ohne_kontoumsatz_grund=''))
        self.assertEqual(r.status_code, 200, r.content)
        d = r.data
        self.assertEqual((d['status'], d['modus'], d['mandat_gesperrt'], d['mandat_referenz']), ('uebernommen', 'buchen', False, None))
        self.assertEqual(d['miet_zahlung']['status'], 'zurueckgegeben')
        self.assertEqual(d['ruecklastschrift_buchung']['betrag'], '1428.00')
        self.assertEqual(d['ruecklastschrift_buchung']['buchungsdatum'], '2027-03-03')
        self.assertIsNone(d['gebuehr_sollstellung'])
        self.assertTrue(d['uebernommen_am'])
        self.assertEqual(d['uebernommen_von_name'], self.user.get_full_name() or self.user.get_username())
        self.assertEqual(self.frisch(ku).status, 'verbucht')

    def test_bestaetigen_mit_ac04_und_gebuehr_antwort(self):
        self.mit_r_code('AC04')
        r = self.post(**self.body(gebuehr={'betrag': '4.50', 'grund_code': 'konto_erloschen', 'beleg_hinweis': ''}))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.data['mandat_gesperrt'], r.data['mandat_referenz']), (True, self.mandat.mandatsreferenz))
        self.assertEqual(r.data['gebuehr_sollstellung']['betrag'], '4.50')
        self.assertFalse(self.mandat_aktiv())

    def test_bestaetigen_nur_verknuepfen_200(self):
        self.rueck_buche(self.z)
        r = self.post(modus='nur_verknuepfen')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.data['modus'], r.data['status'], r.data['mandat_gesperrt']), ('nur_verknuepfen', 'uebernommen', False))

    def test_zweiter_aufruf_409_mit_aktuellem_stand(self):
        self.assertEqual(self.post(**self.body()).status_code, 200)
        anzahl = Buchung.objects.count()
        r = self.post(**self.body())
        self.assertEqual(r.status_code, 409, r.content)
        self.assertEqual(r.data['hinweis']['status'], 'uebernommen')
        self.assertIn('error', r.data)
        self.assertEqual(Buchung.objects.count(), anzahl)

    def test_409_zahlung_storniert(self):
        storniere_miet_zahlung(self.z, 'Test', self.user)
        r = self.post(**self.body())
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.data['hinweis']['status'], 'offen')

    def test_400_fachliche_fehler_ohne_schreiben(self):
        vorher = self.zustand()
        faelle = {
            'modus_fehlt': {'grund': 'x', 'ohne_kontoumsatz_grund': 'y'},
            'modus_ungueltig': self.body(modus='kaputt'),
            'weder_ku_noch_ausweg': {'modus': 'buchen', 'grund': 'x'},
            'grund_fehlt': {'modus': 'buchen', 'ohne_kontoumsatz_grund': 'y'},
            'ku_unbekannt': self.body(kontoumsatz_id=str(uuid.uuid4()), ohne_kontoumsatz_grund=''),
            'zahlung_id_ungueltig': self.body(zahlung_id='kein-uuid'),
            'datum_ungueltig': self.body(datum='03.03.2027'),
            'gebuehr_kein_objekt': self.body(gebuehr='4.50'),
            'gebuehr_betrag_fehlt': self.body(gebuehr={'grund_code': 'keine_deckung'}),
            'gebuehr_betrag_unlesbar': self.body(gebuehr={'betrag': 'abc', 'grund_code': 'keine_deckung'}),
            'gebuehr_ueber_obergrenze': self.body(gebuehr={'betrag': '9.99', 'grund_code': 'keine_deckung'}),
            'gebuehr_ohne_grund_code': self.body(gebuehr={'betrag': '4.50'}),
            'nur_verknuepfen_bei_aktiver_zahlung': {'modus': 'nur_verknuepfen'},
        }
        for name, body in faelle.items():
            with self.subTest(name):
                r = self.client.post(f'{URL}{self.h.pk}/bestaetigen/', body, format='json')
                self.assertEqual(r.status_code, 400, r.content)
                self.assertTrue(r.data['error'])
        self.assertEqual(self.zustand(), vorher)

    def test_400_gebuehr_bei_gesperrtem_r_code(self):
        self.mit_r_code('MD01')
        r = self.post(**self.body(gebuehr={'betrag': '4.50', 'grund_code': 'keine_deckung'}))
        self.assertEqual(r.status_code, 400)
        self.assertIn('MD01', r.data['error'])

    def test_400_gesperrtes_ergebnis(self):
        MietRuecklastschriftHinweis.objects.filter(pk=self.h.pk).update(ergebnis='keine_lastschrift')
        r = self.post(**self.body())
        self.assertEqual(r.status_code, 400)
        self.assertIn('verworfen', r.data['error'])

    def test_rechte_404_und_keine_get_buchung(self):
        self.assertEqual(APIClient().post(f'{URL}{self.h.pk}/bestaetigen/', self.body(), format='json').status_code, 401)
        self.assertEqual(self.client.post(f'{URL}{uuid.uuid4()}/bestaetigen/', self.body(), format='json').status_code, 404)
        vorher = self.zustand()
        self.assertEqual(self.client.get(f'{URL}{self.h.pk}/bestaetigen/').status_code, 405)
        self.assertEqual(self.zustand(), vorher)

    def test_liste_und_detail_buchen_nie_und_zeigen_neue_felder(self):
        vorher = self.zustand()
        d = self.client.get(f'{URL}{self.h.pk}/').data
        for feld in ('uebernommen_am', 'uebernommen_von_name', 'ruecklastschrift_buchung', 'gebuehr_sollstellung'):
            self.assertIn(feld, d)
            self.assertIsNone(d[feld])
        self.assertEqual(self.client.get(URL).status_code, 200)
        self.assertEqual(self.zustand(), vorher)

    def test_verwerfen_bleibt_unveraendert(self):
        r = self.client.post(f'{URL}{self.h.pk}/verwerfen/', {'grund': 'Fehlalarm'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.post(**self.body()).status_code, 409)


# ---------------------------------------------------------------------------
# Nur auf explizite Aufrufe buchen
# ---------------------------------------------------------------------------

class NurAufKlickTest(_BestBasis):

    def test_import_erkennung_und_upload_rufen_den_bestaetigen_service_nie_auf(self):
        with mock.patch.object(svc, 'bestaetige_hinweis') as m, \
                mock.patch.object(svc, '_buche_ruecklastschrift') as n:
            self.neuer_hinweis(e2e=self.e2e, rcode='MS02', ref='TX-2', ntry='N2')     # Import (verarbeite_camt054)
            bestaetigen_vorschau(self.h)
        self.assertFalse(m.called or n.called)
        self.assertEqual(self.frisch(self.h).status, 'offen')

    def test_kein_aufruf_aus_camt054_modulen(self):
        import inspect
        from apps.buchhaltung.services import camt054_parser, miet_ruecklastschrift_hinweis_service
        for modul in (camt054_service, camt054_parser, miet_ruecklastschrift_hinweis_service):
            self.assertNotIn('hinweis_bestaetigen_service', inspect.getsource(modul), modul.__name__)


# ---------------------------------------------------------------------------
# WEG-Gegenprobe
# ---------------------------------------------------------------------------

class WegGegenprobeTest(_BestBasis):

    def setUp(self):
        super().setUp()
        self.weg = Objekt.objects.create(
            objektnummer='90055', objekt_typ='WEG', bezeichnung='WEG Gegenprobe', kurzbezeichnung='WGB',
            strasse='Teststr. 5', plz='12345', ort='Teststadt', verwaltung_seit=date(2020, 1, 1))
        einheit = Einheit.objects.create(objekt=self.weg, einheit_nr='1', einheit_typ='Wohnung', lage='EG')
        self.ev = EigentumsVerhaeltnis.objects.create(einheit=einheit, person=self.mv.mieter, beginn=date(2020, 1, 1))
        self.ev_mandat = SEPAMandat.objects.create(
            mandatsreferenz='EV-W', iban=IBAN, unterzeichnet_am=date(2026, 1, 1), person=self.mv.mieter,
            eigentumsverhaeltnis=self.ev, aktiv=True)
        lauf = HausgeldSollstellungslauf.objects.create(
            objekt=self.weg, periode=date(2027, 2, 1), status='commited', erstellt_von=self.user)
        self.hg = HausgeldSollstellung.objects.create(
            objekt=self.weg, eigentumsverhaeltnis=self.ev, sollstellungslauf=lauf, sollstellungs_typ='hausgeld', ba=None,
            periode=date(2027, 2, 1), faellig_am=date(2027, 2, 1), opos_nr=naechste_opos_nr(self.weg),
            soll_betrag=D('300.00'), ist_betrag=D('0'), status_cached='offen', erstellt_von=self.user)

    def weg_zustand(self):
        return {
            'hg': list(HausgeldSollstellung.objects.order_by('pk').values()),
            'lauf': list(HausgeldSollstellungslauf.objects.order_by('pk').values_list('pk', 'status')),
            'buchungen': Buchung.objects.filter(objekt=self.weg).count(),
            'ev_mandat': self.frisch(self.ev_mandat).aktiv,
        }

    def test_mieter_bestaetigung_laesst_weg_unveraendert_auch_bei_mandatssperre(self):
        vorher = self.weg_zustand()
        self.mit_r_code('AC04')
        self.bestaetige(self.h, gebuehr=_gebuehr())
        self.assertEqual(self.weg_zustand(), vorher)
        self.assertFalse(self.mandat_aktiv())                       # nur das Mieter-Mandat derselben Person
        self.assertTrue(self.frisch(self.ev_mandat).aktiv)

    def test_weg_camt054_datei_bleibt_pending_und_bit_identisch(self):
        from django.forms.models import model_to_dict
        xml = camt054(tx_xml(f'{self.hg.opos_nr}-B', betrag='300.00'), betrag='300.00')
        neu = verarbeite(xml)
        with mock.patch.object(camt054_service, 'parse_camt054', side_effect=RuntimeError('alt')):
            alt = verarbeite(xml)
        ignoriert = {'id', 'zeitpunkt'}
        self.assertEqual({k: v for k, v in model_to_dict(neu).items() if k not in ignoriert},
                         {k: v for k, v in model_to_dict(alt).items() if k not in ignoriert})
        self.assertEqual(neu.status, 'pending_mahnwesen_spec')
        self.assertEqual(MietRuecklastschriftHinweis.objects.count(), 1)       # nur der Mieter-Hinweis aus setUp

    def test_weg_e2e_im_hinweis_wird_nie_gebucht(self):
        """Ein Hinweis kann nur zu Mieter-Zahlungen bestätigt werden: eine WEG-E2E erzeugt gar keinen Hinweis."""
        verarbeite(camt054(tx_xml(f'{self.hg.opos_nr}-B', betrag='300.00', ref='TX-W'), ntry_ref='W', betrag='300.00'))
        self.assertFalse(MietRuecklastschriftHinweis.objects.filter(e2e__startswith=self.hg.opos_nr).exists())


# ---------------------------------------------------------------------------
# Mini-Patch Erkennung: Rückbuchung nie per gelernter Regel automatisch buchen
# ---------------------------------------------------------------------------

class ErkennungRueckbuchungsSperreTest(ErkennungsBasis):

    def setUp(self):
        super().setUp()
        self.objekt.auto_verbuchen_aktiv = True
        self.objekt.save(update_fields=['auto_verbuchen_aktiv'])
        self.konto = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Strom',
                                          kontoart='standard', direktes_buchen=True)
        self.ss = self.sollstellung()
        self.z = self.zahlung_zu(self.lauf())                      # Lastschrift 1428,00 (WJ 2027)

    def regel(self, iban, vz):
        return BankMatchRegel.objects.create(
            bankkonto=self.bankkonto, kontrahent_iban=iban, verwendungszweck_hash=verwendungszweck_hash(vz),
            gegenkonto=self.konto, status='aktiv', erstellt_aus='manuell', trefferzahl=2, erstellt_von=self.user)

    def test_rueckbuchung_von_mieter_iban_wird_nicht_automatisch_gebucht(self):
        regel = self.regel(P_IBAN_NORM, 'Ruecklastschrift')
        anzahl = Buchung.objects.count()
        ku = self.erkenne(betrag='-1428.00', iban=P_IBAN_NORM, vz='Ruecklastschrift')
        ku.refresh_from_db()
        self.assertNotEqual(ku.status, 'verbucht')
        self.assertIsNone(ku.buchung_id)
        self.assertNotEqual(ku.erkennungs_quelle, 'bank_match_regel')
        self.assertEqual(Buchung.objects.count(), anzahl)
        regel.refresh_from_db()
        self.assertEqual(regel.trefferzahl, 2)

    def test_gleicher_betrag_fremde_iban_unveraendert_automatisch(self):
        self.regel(FREMD_IBAN, 'Lieferant')
        ku = self.erkenne(betrag='-1428.00', iban=FREMD_IBAN, vz='Lieferant')
        ku.refresh_from_db()
        self.assertEqual((ku.erkennungs_quelle, ku.status), ('bank_match_regel', 'verbucht'))

    def test_anderer_betrag_mieter_iban_unveraendert_automatisch(self):
        # Stufe 4f-8a: das Stichwort "Kaution" an einen Mieter ist NICHT mehr automatisch (siehe naechster Test); ein anderer
        # Ausgang an dieselbe IBAN (hier: Erstattung) bleibt wie bisher automatisch, solange keine Kaution mit Bestand existiert.
        self.regel(P_IBAN_NORM, 'Erstattung Guthaben')
        ku = self.erkenne(betrag='-50.00', iban=P_IBAN_NORM, vz='Erstattung Guthaben')
        ku.refresh_from_db()
        self.assertEqual((ku.erkennungs_quelle, ku.status), ('bank_match_regel', 'verbucht'))

    def test_kautionsrueckzahlung_mieter_iban_nicht_mehr_automatisch(self):
        # Stufe 4f-8a (Luecke aus 4b geschlossen): Ausgang an Mieter-IBAN mit Stichwort Kaution wird nie ueber eine gelernte
        # Regel gebucht, der Umsatz bleibt offen (Rueckzahlung nur ueber die Mietkaution, 4f-8b).
        regel = self.regel(P_IBAN_NORM, 'Kautionsrueckzahlung')
        anzahl = Buchung.objects.count()
        ku = self.erkenne(betrag='-50.00', iban=P_IBAN_NORM, vz='Kautionsrueckzahlung')
        ku.refresh_from_db()
        self.assertNotEqual(ku.status, 'verbucht')
        self.assertNotEqual(ku.erkennungs_quelle, 'bank_match_regel')
        self.assertEqual(Buchung.objects.count(), anzahl)
        regel.refresh_from_db()
        self.assertEqual(regel.trefferzahl, 2)

    def test_weg_objekt_ohne_mieter_lastschriften_unveraendert(self):
        weg = Objekt.objects.create(
            objektnummer='90044', objekt_typ='WEG', bezeichnung='WEG Erk', kurzbezeichnung='WEK',
            strasse='Teststr. 4', plz='12345', ort='Teststadt', verwaltung_seit=date(2020, 1, 1),
            auto_verbuchen_aktiv=True)
        wj = Wirtschaftsjahr.objects.create(objekt=weg, jahr=2027, beginn_monat=1, status='offen')
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        konto = Konto.objects.create(wirtschaftsjahr=wj, kontonummer='55400', kontoname='Strom', kontoart='standard',
                                     direktes_buchen=True)
        bk = Bankkonto.objects.create(objekt=weg, konto_typ='bewirtschaftung', bezeichnung='W', iban='DE07501900000300275511')
        BankMatchRegel.objects.create(
            bankkonto=bk, kontrahent_iban=FREMD_IBAN, verwendungszweck_hash=verwendungszweck_hash('Strom'),
            gegenkonto=konto, status='aktiv', erstellt_aus='manuell', trefferzahl=1, erstellt_von=self.user)
        ku = Kontoumsatz.objects.create(
            objekt=weg, bankkonto=bk, sha256_hash='weg-erk-1', betrag=D('-1428.00'), buchungsdatum=date(2027, 2, 10),
            auftraggeber_name='Stadtwerke', auftraggeber_iban=FREMD_IBAN, verwendungszweck='Strom', status='importiert')
        from apps.buchhaltung.services.ebanking_erkennungs_service import fuehre_erkennung_aus
        ku = fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertEqual((ku.erkennungs_quelle, ku.status), ('bank_match_regel', 'verbucht'))
