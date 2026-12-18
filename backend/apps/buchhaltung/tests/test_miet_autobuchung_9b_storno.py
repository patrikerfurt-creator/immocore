"""Stufe 4f-9b: Storno-Sperre B3 - JEDER Weg, der eine automatisch gebuchte Zahlung storniert/aufhebt/zurueckgibt, sperrt den Entscheid
atomar ('rueckgaengig' + gesperrt); die Automatik bucht den Umsatz nie wieder. Plus Rueckgaengig und Umbuchen (Service).

Storno-Weg-Tabelle (alle hier einzeln belegt):
  storniere_miet_zahlung (Service)            -> WegStornoTest.test_service_storno
  REST miet-zahlungen/<id>/stornieren/        -> test_rest_zahlung_stornieren
  E-Banking-Storno (Umsatz stornieren)        -> test_ebanking_storno
  hebe_zuordnung_auf / REST zuordnung-aufheben -> test_zuordnung_aufheben (+ spaeter Storno)
  ruecklastschrift_miet_zahlung               -> test_ruecklastschrift (ebanking-Zahlung abgelehnt; Lastschrift-Zahlung sperrt)
  Rueckgaengig-Aktion (mache_rueckgaengig)    -> RueckgaengigTest
  Umbuchen (buche_um)                         -> UmbuchenTest
  manuelle Zahlung storniert (kein Entscheid) -> ManuellerStornoTest
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError

from apps.buchhaltung import tasks
from apps.buchhaltung.models import MietZahlungZuordnung
from apps.buchhaltung.services import miet_zahlung_service as zahlung_service
from apps.buchhaltung.services.miet_zahlung_service import (
    hebe_zuordnung_auf, ruecklastschrift_miet_zahlung, storniere_miet_zahlung,
)
from apps.buchhaltung.tests.miet_autobuchung_9b_hilfen import (
    D, EBANKING, Buchung, Kontoumsatz, MietAutobuchungEntscheid, MietZahlung, ScharfBasis, svc,
)
from apps.objekte.models import Wirtschaftsjahr


class StornoBasis(ScharfBasis):

    def auto_gebucht(self, **kw):
        self.sollstellung()
        ku = self.ku(**kw)
        self.lauf()
        zahlung = self.zahlung_zu(ku)
        self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')
        return ku, zahlung

    def assert_nie_wieder(self, ku, anzahl_zahlungen=1):
        """Danach buchen weder Lauf noch Nachzuegler-Task noch erneutes Pruefen den Umsatz je wieder."""
        zustand = self.zustand()
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gesperrt), ('rueckgaengig', True))
        self.assertIsNotNone(e.rueckgaengig_am)
        self.assertIsNotNone(e.rueckgaengig_von_id)
        self.assertEqual(list(svc.kandidaten(self.objekt)), [])
        self.assertIn('bereits_storniert', svc.pruefe(self.frisch(ku), self.objekt).gruende)
        for _ in range(2):
            self.lauf()
            tasks.task_miet_autobuchung()
        self.assertEqual(self.zustand(), zustand)
        self.assertEqual(MietZahlung.objects.filter(idempotenz_schluessel=svc.idempotenz_schluessel(ku)).count(), anzahl_zahlungen)
        self.assertEqual(MietAutobuchungEntscheid.objects.filter(kontoumsatz_id=ku.pk).count(), 1)
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz_id=ku.pk).anzahl_pruefungen, e.anzahl_pruefungen)


class WegStornoTest(StornoBasis):

    def test_service_storno(self):
        ku, z = self.auto_gebucht()
        storniere_miet_zahlung(z, 'Fehlbuchung', self.user)
        self.assertEqual(self.frisch(ku).status, 'vorschlag')              # ohne Sperre wuerde die Automatik sofort neu buchen
        e = self.entscheid(ku)
        self.assertEqual((e.rueckgaengig_von_id, e.gruende), (self.user.pk, ['rueckgaengig_storno']))
        self.assert_nie_wieder(ku)

    def test_rest_zahlung_stornieren(self):
        ku, z = self.auto_gebucht()
        resp = self.client.post(f'/api/v1/miet-zahlungen/{z.pk}/stornieren/', {'grund': 'falsch'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.frisch(ku).status, 'vorschlag')
        self.assert_nie_wieder(ku)

    def test_ebanking_storno(self):
        ku, z = self.auto_gebucht()
        resp = self.client.post(f'{EBANKING}{ku.pk}/storno/', {'begruendung': 'Irrtum'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.frisch(ku).status, 'vorschlag')
        self.assertEqual(MietZahlung.objects.get(pk=z.pk).status, 'storniert')
        self.assert_nie_wieder(ku)

    def test_zuordnung_aufheben_service_und_spaeterer_storno(self):
        ku, z = self.auto_gebucht()
        hebe_zuordnung_auf(z, 'falsche Sollstellung', self.user)
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gesperrt, e.gruende), ('rueckgaengig', True, ['rueckgaengig_zuordnung_aufgehoben']))
        self.assertEqual(self.frisch(ku).status, 'verbucht')               # der Umsatz bleibt verbucht, die Zahlung hat nun Guthaben
        self.assertEqual(MietZahlung.objects.get(pk=z.pk).guthaben, D('1200.00'))
        storniere_miet_zahlung(z, 'ganz weg', self.user)                   # jetzt wird der Umsatz wieder offen - die Sperre besteht schon
        self.assertEqual(self.frisch(ku).status, 'vorschlag')
        e = self.entscheid(ku)
        self.assertEqual(e.gruende, ['rueckgaengig_zuordnung_aufgehoben', 'rueckgaengig_storno'])
        self.assert_nie_wieder(ku)

    def test_zuordnung_aufheben_rest(self):
        ku, z = self.auto_gebucht()
        resp = self.client.post(f'/api/v1/miet-zahlungen/{z.pk}/zuordnung-aufheben/', {'grund': 'x'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(self.entscheid(ku).gesperrt)

    def test_ruecklastschrift_einer_ebanking_zahlung_wird_abgelehnt_nichts_aendert_sich(self):
        ku, z = self.auto_gebucht()
        vorher, entscheid = self.zustand(), self.entscheid(ku)
        with self.assertRaises(ValidationError):
            ruecklastschrift_miet_zahlung(z, self.user, 'AM04', date(2027, 2, 11), self.bank_konto)
        self.assertEqual(self.zustand(), vorher)
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gesperrt), (entscheid.ergebnis, entscheid.gesperrt))

    def test_ruecklastschrift_hook_sperrt_auch_dort(self):
        """Ein Weg, der eine Auto-Zahlung zurueckgibt, sperrt ebenfalls (der Hook steht in ``ruecklastschrift_miet_zahlung``)."""
        ku, z = self.auto_gebucht()
        MietZahlung.objects.filter(pk=z.pk).update(quelle='lastschrift')            # kuenstlich: nur der Hook soll geprueft werden
        z.refresh_from_db()
        ruecklastschrift_miet_zahlung(z, self.user, 'AM04', date(2027, 2, 11), self.bank_konto)
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gesperrt, e.gruende), ('rueckgaengig', True, ['rueckgaengig_ruecklastschrift']))
        self.assertIsNotNone(e.rueckgaengig_am)

    def test_hook_fehler_rollt_den_storno_zurueck_fail_closed(self):
        ku, z = self.auto_gebucht()
        vorher = self.zustand()
        with mock.patch.object(svc, 'sperre_nach_storno', side_effect=RuntimeError('Sperre kaputt')):
            with self.assertRaises(RuntimeError):
                storniere_miet_zahlung(z, 'x', self.user)
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(MietZahlung.objects.get(pk=z.pk).status, 'aktiv')
        self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')

    @staticmethod
    def sperr_tabellen(ctx):
        import re
        gesperrt = []
        for q in ctx.captured_queries:
            if re.search(r'FOR (NO KEY )?UPDATE', q['sql']):
                tabelle = re.search(r'FROM "(\w+)"', q['sql']).group(1)
                if tabelle not in gesperrt:
                    gesperrt.append(tabelle)
        return gesperrt

    def test_sperrreihenfolge_storno_einer_auto_zahlung_entscheid_zuletzt(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        ku, z = self.auto_gebucht()
        with CaptureQueriesContext(connection) as ctx:
            storniere_miet_zahlung(z, 'x', self.user)
        self.assertEqual(self.sperr_tabellen(ctx), [
            'konten_personenkonto', 'buchhaltung_kontoumsatz', 'buchhaltung_mietzahlung', 'buchhaltung_mietsollstellung',
            'buchhaltung_mietsollstellungposition', 'buchhaltung_mietautobuchungentscheid',
        ])

    def test_sperrreihenfolge_auto_buchung_objekt_personenkonto_kontoumsatz(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        self.sollstellung()
        self.ku()
        with CaptureQueriesContext(connection) as ctx:
            self.lauf()
        tabellen = self.sperr_tabellen(ctx)
        rang = {'objekte_objekt': 0, 'konten_personenkonto': 1, 'buchhaltung_kontoumsatz': 2, 'buchhaltung_mietsollstellung': 3,
                'buchhaltung_mietsollstellungposition': 4}
        bekannt = [t for t in tabellen if t in rang]
        self.assertEqual(bekannt[:3], ['objekte_objekt', 'konten_personenkonto', 'buchhaltung_kontoumsatz'])
        self.assertEqual(bekannt, sorted(bekannt, key=rang.get), tabellen)

    def test_storno_ist_unabhaengig_vom_globalen_schalter_gesperrt(self):
        from django.test import override_settings
        ku, z = self.auto_gebucht()
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=False):
            storniere_miet_zahlung(z, 'x', self.user)
        self.assertTrue(self.entscheid(ku).gesperrt)
        self.assert_nie_wieder(ku)

    def test_storno_der_erst_nach_modus_aus_passiert_sperrt_trotzdem(self):
        ku, z = self.auto_gebucht()
        self.objekt_probelauf('aus')
        storniere_miet_zahlung(z, 'x', self.user)
        self.assertTrue(self.entscheid(ku).gesperrt)
        self.objekt_probelauf('scharf')
        self.assert_nie_wieder(ku)


class ManuellerStornoTest(StornoBasis):
    """Eine MANUELL (Klick) gebuchte Zahlung wird storniert: der Umsatz ist wieder Vorschlag - die Automatik darf ihn nicht sofort neu buchen."""

    def test_manuelle_zahlung_storno_sperrt_den_umsatz(self):
        self.sollstellung()
        ku = self.ku()
        self.assertEqual(self.klick(ku).status_code, 200)
        storniere_miet_zahlung(self.zahlung_zu(ku), 'falscher Mieter', self.user)
        self.assertEqual(self.frisch(ku).status, 'vorschlag')
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gesperrt, e.gruende, e.miet_zahlung_id), ('abgelehnt', True, ['manuell_storniert'], None))
        vorher = self.zustand()
        self.lauf()
        tasks.task_miet_autobuchung()
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(list(svc.kandidaten(self.objekt)), [])

    def test_probelauf_entscheid_wird_beim_manuellen_storno_nur_gesperrt(self):
        self.objekt_probelauf('probelauf')
        self.sollstellung()
        ku = self.ku()
        self.lauf()
        self.assertEqual(self.entscheid(ku).ergebnis, 'wuerde_buchen')
        self.assertEqual(self.klick(ku).status_code, 200)
        self.assertEqual(self.entscheid(ku).abgleich, 'gleich')            # Hook am Klick
        storniere_miet_zahlung(self.zahlung_zu(ku), 'x', self.user)
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gesperrt), ('wuerde_buchen', True))        # Ergebnis bleibt (Probelauf-Quote unveraendert)
        svc.abgleich_aktualisieren(self.objekt)
        self.assertEqual(self.entscheid(ku).abgleich, 'nicht_gebucht')

    def test_modus_aus_legt_keinen_entscheid_an(self):
        self.objekt_probelauf('aus')
        self.sollstellung()
        ku = self.ku()
        self.assertEqual(self.klick(ku).status_code, 200)
        storniere_miet_zahlung(self.zahlung_zu(ku), 'x', self.user)
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())           # Objekte ohne Auto-Buchung: verhaltensneutral

    def test_zuordnung_aufheben_einer_manuellen_zahlung_aendert_nichts(self):
        self.sollstellung()
        ku = self.ku()
        self.klick(ku)
        hebe_zuordnung_auf(self.zahlung_zu(ku), 'x', self.user)
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())


class RueckgaengigTest(StornoBasis):

    def test_rueckgaengig_storniert_und_sperrt_atomar(self):
        ku, z = self.auto_gebucht()
        e = svc.mache_rueckgaengig(self.entscheid(ku), 'falscher Mieter', self.user)
        self.assertEqual((e.ergebnis, e.gesperrt, e.rueckgaengig_von_id), ('rueckgaengig', True, self.user.pk))
        z.refresh_from_db()
        self.assertEqual((z.status, z.storniert_von_id), ('storniert', self.user.pk))
        self.assertIn('Auto-Buchung rückgängig: falscher Mieter', z.storniert_grund)
        self.assertEqual(self.frisch(ku).status, 'vorschlag')
        # Gegenbuchungen: Hauptbuch ausgeglichen
        self.assertEqual(Buchung.objects.filter(miet_zahlung=z, storno_von__isnull=False).count(), Buchung.objects.filter(
            miet_zahlung=z, storno_von__isnull=True).count())
        self.assert_nie_wieder(ku)

    def test_grund_ist_pflicht_nichts_geaendert(self):
        ku, z = self.auto_gebucht()
        vorher = self.zustand()
        for grund in ('', '   ', None):
            with self.assertRaises(ValidationError):
                svc.mache_rueckgaengig(self.entscheid(ku), grund, self.user)
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')

    def test_fehler_nichts_geaendert(self):
        ku, z = self.auto_gebucht()
        vorher = self.zustand()
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')        # Storno-Datum liegt in einem geschlossenen WJ
        with self.assertRaises(ValidationError):
            svc.mache_rueckgaengig(self.entscheid(ku), 'x', self.user)
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='offen')
        self.assertEqual(self.zustand(), vorher)
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gesperrt, e.rueckgaengig_am), ('gebucht', False, None))
        self.assertEqual(MietZahlung.objects.get(pk=z.pk).status, 'aktiv')

    def test_nur_gebuchte_entscheide_und_nur_einmal(self):
        ku, z = self.auto_gebucht()
        svc.mache_rueckgaengig(self.entscheid(ku), 'x', self.user)
        with self.assertRaises(ValidationError):
            svc.mache_rueckgaengig(self.entscheid(ku), 'nochmal', self.user)
        abgelehnt_ku = self.ku(betrag='500.00', vz='zwei', datum=date(2027, 2, 11))
        self.lauf()
        with self.assertRaises(ValidationError):
            svc.mache_rueckgaengig(self.entscheid(abgelehnt_ku), 'x', self.user)

    def test_ohne_benutzer_nicht_moeglich(self):
        ku, z = self.auto_gebucht()
        with self.assertRaises(ValidationError):
            svc.mache_rueckgaengig(self.entscheid(ku), 'x', None)


class UmbuchenTest(StornoBasis):

    def zweites_konto(self):
        mv2 = self.neuer_vertrag(option=False)
        self.sollstellung(mv=mv2)
        return mv2

    def test_umbuchen_storno_und_neue_zahlung_in_einer_transaktion(self):
        ku, z = self.auto_gebucht()
        mv2 = self.zweites_konto()
        e = svc.buche_um(self.entscheid(ku), mv2.personenkonto, 'falscher Mieter', self.user)
        z.refresh_from_db()
        self.assertEqual(z.status, 'storniert')
        neu = self.zahlung_zu(ku)
        self.assertNotEqual(neu.pk, z.pk)
        self.assertEqual((neu.status, neu.personenkonto_id, neu.quelle, neu.betrag, neu.guthaben),
                         ('aktiv', mv2.personenkonto.id, 'ebanking', D('1200.00'), D('0.00')))
        self.assertEqual(neu.erstellt_von_id, self.user.pk)                                  # manuell: echter Benutzer
        self.assertIsNone(neu.idempotenz_schluessel)
        k = self.frisch(ku)
        self.assertEqual((k.status, k.buchung_id, k.verbucht_von_id), ('verbucht', neu.buchung_id, self.user.pk))
        self.assertEqual((e.ergebnis, e.gesperrt), ('rueckgaengig', True))
        self.assertEqual(e.gruende, ['rueckgaengig_storno', 'umgebucht'])
        self.assertEqual((e.plan['umbuchung']['neue_zahlung_id'], e.plan['umbuchung']['kontonummer'], e.plan['umbuchung']['von']),
                         (str(neu.pk), mv2.personenkonto.kontonummer, self.user.get_username()))
        self.assertEqual(e.miet_zahlung_id, z.pk)                  # der Entscheid dokumentiert die urspruengliche Auto-Zahlung
        self.assert_bilanz(neu)
        self.assert_nie_wieder(ku)

    def test_ziel_ungueltig_nichts_geaendert(self):
        ku, z = self.auto_gebucht()
        vorher = self.zustand()
        with self.assertRaises(ValidationError):                  # dasselbe Konto
            svc.buche_um(self.entscheid(ku), self.mv.personenkonto, 'x', self.user)
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        fremd_mv = self.neuer_vertrag(objekt=lege_objekt('990600'))
        with self.assertRaises(ValidationError):                  # Konto eines anderen Objekts
            svc.buche_um(self.entscheid(ku), fremd_mv.personenkonto, 'x', self.user)
        with self.assertRaises(ValidationError):
            svc.buche_um(self.entscheid(ku), None, 'x', self.user)
        with self.assertRaises(ValidationError):                  # Grund fehlt
            svc.buche_um(self.entscheid(ku), self.zweites_konto().personenkonto, '', self.user)
        self.assertEqual(MietZahlung.objects.get(pk=z.pk).status, 'aktiv')
        self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')
        self.assertEqual(MietZahlung.objects.count(), 1)
        self.assertEqual(Buchung.objects.filter(storno_von__isnull=False).count(), 0)
        self.assertEqual(self.zustand()[:3], vorher[:3])

    def test_fehler_bei_der_neubuchung_rollt_den_storno_zurueck(self):
        ku, z = self.auto_gebucht()
        mv2 = self.zweites_konto()
        vorher = self.zustand()
        with mock.patch.object(zahlung_service, 'erfasse_miet_zahlung', side_effect=ValidationError('Konto fehlt')):
            with self.assertRaises(ValidationError):
                svc.buche_um(self.entscheid(ku), mv2.personenkonto, 'x', self.user)
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(MietZahlung.objects.get(pk=z.pk).status, 'aktiv')
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gesperrt, e.rueckgaengig_am), ('gebucht', False, None))
        self.assertEqual(self.frisch(ku).status, 'verbucht')

    def test_ziel_wird_vom_klick_weg_genauso_getilgt(self):
        """Die Umbuchung ist ein normaler Klick auf das Zielkonto: ohne passende Sollstellung entsteht Guthaben (wie beim Klick)."""
        ku, z = self.auto_gebucht()
        mv2 = self.neuer_vertrag(option=False)
        svc.buche_um(self.entscheid(ku), mv2.personenkonto, 'x', self.user)
        neu = self.zahlung_zu(ku)
        self.assertEqual((neu.personenkonto_id, neu.guthaben), (mv2.personenkonto.id, D('1200.00')))
        self.assertEqual(MietZahlungZuordnung.objects.filter(zahlung=neu).count(), 0)
