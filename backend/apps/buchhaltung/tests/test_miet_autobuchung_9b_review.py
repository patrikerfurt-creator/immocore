"""Stufe 4f-9b, Review-Auflagen: Fail-closed-Netze (Admin-Umgehung, System-User), Dauerfehler, Kautions-Storno-Sperre, Hauptbuch-Nachkontrolle,
Ruecklagen-Bankkonto, Umbuchungs-Buchungstext.
"""
from datetime import date, timedelta

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from unittest import mock

from apps.buchhaltung.models import (
    Buchung, MietAutobuchungEinstellungsprotokoll, MietAutobuchungEntscheid,
)
from apps.buchhaltung.services import miet_zahlung_service as zahlung_service
from apps.buchhaltung.tests.miet_autobuchung_9b_hilfen import D, Kontoumsatz, MietZahlung, ScharfBasis, svc
from apps.buchhaltung.tests.miet_autobuchung_hilfen import FREMD_IBAN
from apps.buchhaltung.tests.miet_kaution_8b_hilfen import Kaution8bBasis
from apps.buchhaltung.tests.miet_kaution_hilfen import FEB, MAERZ
from apps.konten.models import Konto
from apps.objekte.models import Bankkonto, Objekt, Wirtschaftsjahr


class AdminUmgehungTest(ScharfBasis):

    def test_admin_zeigt_modus_und_seit_nur_lesend(self):
        verwaltung = admin.site._registry[Objekt]
        self.assertIn('miet_autobuchung_modus', verwaltung.readonly_fields)
        self.assertIn('miet_autobuchung_seit', verwaltung.readonly_fields)
        chef = get_user_model().objects.create_superuser('adminchef', 'a@example.org', 'x')
        self.client.force_login(chef)
        antwort = self.client.get(reverse('admin:objekte_objekt_change', args=[self.objekt.pk]))
        self.assertEqual(antwort.status_code, 200)
        html = antwort.content.decode()
        self.assertNotIn('name="miet_autobuchung_modus"', html)               # kein Eingabefeld
        self.assertNotIn('name="miet_autobuchung_seit"', html)

    def test_admin_formular_enthaelt_die_felder_nicht(self):
        chef = get_user_model().objects.create_superuser('adminchef', 'a@example.org', 'x')
        self.client.force_login(chef)
        antwort = self.client.get(reverse('admin:objekte_objekt_change', args=[self.objekt.pk]))
        formular = antwort.context['adminform'].form
        self.assertNotIn('miet_autobuchung_modus', formular.fields)
        self.assertNotIn('miet_autobuchung_seit', formular.fields)


class ProtokollNetzTest(ScharfBasis):
    """Fail-closed: 'scharf' am Objekt ohne passende protokollierte Freigabe wirkt wie Probelauf (nichts gebucht)."""

    def ohne_buchung(self, grund='scharf_ohne_protokoll'):
        ku = self.ku()
        vorher = self.zustand()
        erg = self.lauf()
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual((erg['objekte'][0]['gebucht'], erg['objekte'][0]['abgelehnt']), (0, 1))
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gruende, e.miet_zahlung_id), ('abgelehnt', [grund], None))
        self.assertEqual(self.frisch(ku).status, 'vorschlag')
        return ku

    def test_modus_per_queryset_update_auf_scharf_ohne_protokoll_bucht_nichts(self):
        self.sollstellung()
        MietAutobuchungEinstellungsprotokoll.objects.all().delete()                           # QuerySet.delete umgeht das Modell-Netz (nur Test)
        self.ohne_buchung()

    def test_juengster_protokolleintrag_ist_nicht_scharf(self):
        self.sollstellung()
        MietAutobuchungEinstellungsprotokoll.objects.create(
            objekt=self.objekt, modus_alt='scharf', modus_neu='probelauf', geaendert_von=self.user, begruendung='zurueck',
        )
        self.ohne_buchung()

    def test_seit_nachtraeglich_vor_das_protokoll_zurueckdatiert(self):
        self.sollstellung()
        letzter = MietAutobuchungEinstellungsprotokoll.objects.get()
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_seit=letzter.geaendert_am - timedelta(seconds=1))
        self.objekt.refresh_from_db()
        self.ohne_buchung()

    def test_kontrolle_mit_ordentlichem_protokoll_wird_gebucht(self):
        self.sollstellung()
        ku = self.ku()
        self.assertEqual(self.lauf()['objekte'][0]['gebucht'], 1)                      # Kontrolle: mit Protokoll wird gebucht
        self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')

    def test_wechsle_modus_setzt_seit_exakt_auf_den_protokollzeitpunkt(self):
        # (Anbindung: die Scharfschaltung ueber den Service bucht danach; siehe API-Tests fuer die Voraussetzungen)
        self.objekt_probelauf('probelauf')
        MietAutobuchungEinstellungsprotokoll.objects.all().delete()
        with override_settings(MIET_AUTOBUCHUNG_SCHARF_MIN_VERGLEICHE=1):
            with mock.patch.object(svc, 'scharf_voraussetzungen', return_value=[{'code': 'x', 'ok': True, 'text': ''}]):
                chef = get_user_model().objects.create_superuser('chef2', 'c@example.org', 'x')
                svc.wechsle_modus(self.objekt, 'scharf', chef, bestaetigung=True, begruendung='Freigabe')
        self.objekt.refresh_from_db()
        protokoll = MietAutobuchungEinstellungsprotokoll.objects.get()
        self.assertEqual(self.objekt.miet_autobuchung_seit, protokoll.geaendert_am)
        self.assertTrue(svc._scharf_protokolliert(self.objekt))
        self.sollstellung()
        ku = self.ku()
        self.assertEqual(self.lauf()['objekte'][0]['gebucht'], 1)


class SystemUserTest(ScharfBasis):

    def versuch(self, aendere):
        self.sollstellung()
        ku = self.ku()
        user = get_user_model().objects.get(username='immocore-autopilot')
        aendere(user)
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher)
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gruende), ('abgelehnt', ['system_user_unsicher']))
        return ku, user

    def test_superuser_wird_abgelehnt(self):
        self.versuch(lambda u: get_user_model().objects.filter(pk=u.pk).update(is_superuser=True))

    def test_mitarbeiter_wird_abgelehnt(self):
        self.versuch(lambda u: get_user_model().objects.filter(pk=u.pk).update(is_staff=True))

    def test_nutzbares_passwort_wird_abgelehnt_und_nach_korrektur_wird_gebucht(self):
        def mit_passwort(u):
            u.set_password('geheim')
            u.save()
        ku, user = self.versuch(mit_passwort)
        user.set_unusable_password()
        user.save()
        self.lauf()
        self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')

    def test_neu_angelegter_user_ist_inaktiv_ohne_passwort_und_kein_superuser(self):
        get_user_model().objects.filter(username='immocore-autopilot').delete()
        self.sollstellung()
        ku = self.ku()
        self.lauf()
        user = self.zahlung_zu(ku).erstellt_von
        self.assertEqual((user.is_active, user.is_staff, user.is_superuser, user.has_usable_password()), (False, False, False, False))
        self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')


class DauerfehlerTest(ScharfBasis):

    def test_nachkontrolle_abweichung_sperrt_den_umsatz_sichtbar_im_protokoll(self):
        self.sollstellung()
        ku = self.ku()
        original = zahlung_service._tilge

        def tilge_zu_wenig(zahlung, verfuegbar, ziele, user, rahmen, verrechnet_am=None):
            return original(zahlung, verfuegbar - D('10.00'), ziele, user, rahmen, verrechnet_am)

        with mock.patch.object(zahlung_service, '_tilge', side_effect=tilge_zu_wenig):
            self.lauf()
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gesperrt), ('fehler', True))
        self.assertTrue(e.gruende[0].startswith('plan_abweichend'))
        vorher = self.zustand()
        self.lauf()                                                             # ohne Patch: bucht NICHT (gesperrt), nur manuell
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(self.entscheid(ku).anzahl_pruefungen, 1)
        self.assertNotIn(ku.pk, list(svc.kandidaten(self.objekt).values_list('pk', flat=True)))

    def test_dritter_fehler_sperrt_den_umsatz(self):
        self.sollstellung()
        ku = self.ku()
        with mock.patch.object(zahlung_service, 'erfasse_miet_zahlung', side_effect=RuntimeError('kaputt')):
            self.lauf()
            self.lauf()
            e = self.entscheid(ku)
            self.assertEqual((e.gruende, e.gesperrt, e.anzahl_pruefungen), (['fehler:RuntimeError'] * 2, False, 2))
            self.lauf()
        e = self.entscheid(ku)
        self.assertEqual(e.gruende, ['fehler:RuntimeError'] * 3 + ['fehler_gesperrt'])
        self.assertTrue(e.gesperrt)
        vorher = self.zustand()
        self.lauf()                                                              # auch ohne Fehlerursache: gesperrt, nur manuell
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(self.entscheid(ku).anzahl_pruefungen, 3)

    def test_alte_dauerfehler_blockieren_neue_umsaetze_nicht(self):
        self.sollstellung()
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.sollstellung(mv=mv2)
        alte = [self.ku(vz=f'alt {i}', datum=date(2027, 1, 20 + i)) for i in range(5)]
        for ku in alte:
            MietAutobuchungEntscheid.objects.create(
                kontoumsatz=ku, objekt=self.objekt, modus='scharf', ergebnis='fehler', gruende=['fehler:RuntimeError'],
                regel_version='1', zuletzt_geprueft_am=timezone.now(),
            )
        neu = self.ku(iban=FREMD_IBAN, datum=date(2027, 2, 11))
        reihenfolge = list(svc.kandidaten(self.objekt).values_list('pk', flat=True))
        self.assertEqual(reihenfolge[0], neu.pk)                                  # Umsatz mit frueherem Fehler zuletzt
        original = zahlung_service.erfasse_miet_zahlung

        def kaputt_fuer_alte(pk, bank, betrag, datum, user, **kw):
            if kw['kontoumsatz'].pk in {k.pk for k in alte}:
                raise RuntimeError('kaputt')
            return original(pk, bank, betrag, datum, user, **kw)

        with mock.patch.object(zahlung_service, 'erfasse_miet_zahlung', side_effect=kaputt_fuer_alte):
            self.lauf()
        self.assertEqual(self.entscheid(neu).ergebnis, 'gebucht')


class HauptbuchNachkontrolleTest(ScharfBasis):

    def gebucht(self):
        self.sollstellung()
        ku = self.ku()
        self.lauf()
        z = self.zahlung_zu(ku)
        e = self.entscheid(ku)
        return ku, z, svc.Ergebnis('gebucht', [], [], e.plan, z.personenkonto_id)

    def test_unversehrte_buchung_besteht(self):
        ku, z, erg = self.gebucht()
        svc._nachkontrolle_hauptbuch(z, ku, erg)

    def test_kopf_betrag_abweichend(self):
        ku, z, erg = self.gebucht()
        Buchung.objects.filter(pk=z.buchung_id).update(betrag=D('1199.00'))
        with self.assertRaises(svc.PlanAbweichung):
            svc._nachkontrolle_hauptbuch(z, ku, erg)

    def test_kopf_nicht_auf_dem_bank_sachkonto(self):
        ku, z, erg = self.gebucht()
        anderes = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='18999', kontoname='Anderes', kontoart='standard')
        Buchung.objects.filter(pk=z.buchung_id).update(soll_konto=anderes)
        with self.assertRaises(svc.PlanAbweichung):
            svc._nachkontrolle_hauptbuch(z, ku, erg)

    def test_teilbuchung_haben_summe_abweichend(self):
        ku, z, erg = self.gebucht()
        teil = Buchung.objects.filter(parent_buchung_id=z.buchung_id, haben_konto__isnull=False).first()
        Buchung.objects.filter(pk=teil.pk).update(betrag=teil.betrag - D('1.00'))
        with self.assertRaises(svc.PlanAbweichung):
            svc._nachkontrolle_hauptbuch(z, ku, erg)

    def test_fehlende_teilbuchungen_bei_ist_methode(self):
        ku, z, erg = self.gebucht()
        Buchung.objects.filter(parent_buchung_id=z.buchung_id).update(parent_buchung=None)
        with self.assertRaises(svc.PlanAbweichung):
            svc._nachkontrolle_hauptbuch(z, ku, erg)

    def test_abweichung_im_lauf_rollt_alles_zurueck_und_sperrt(self):
        self.sollstellung()
        ku = self.ku()
        vorher = self.zustand()
        with mock.patch.object(svc, '_nachkontrolle_hauptbuch', side_effect=svc.PlanAbweichung('Hauptbuch')):
            self.lauf()
        self.assertEqual(self.zustand(), vorher)
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gesperrt), ('fehler', True))


class RuecklageBankkontoTest(ScharfBasis):

    def test_ruecklagen_bankkonto_wird_ausgeschlossen(self):
        self.sollstellung()
        ku = self.ku()
        wj = Wirtschaftsjahr.objects.get(objekt=self.objekt, jahr=2027)
        Konto.objects.get_or_create(wirtschaftsjahr=wj, kontonummer='18911', defaults=dict(kontoname='Bank Rücklage', kontoart='standard'))
        ruecklage = Bankkonto.objects.create(objekt=self.objekt, konto_typ='ruecklage', bezeichnung='Rücklage', iban='DE02120300000000202051')
        Kontoumsatz.objects.filter(pk=ku.pk).update(bankkonto=ruecklage)
        erg = svc.pruefe(self.frisch(ku), self.objekt)
        self.assertEqual(erg.ergebnis, 'abgelehnt')
        self.assertIn('bankkonto_ruecklage', erg.gruende)
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher)
        self.assertIn('bankkonto_ruecklage', self.entscheid(ku).gruende)
        self.assertEqual(self.entscheid(ku).ergebnis, 'abgelehnt')

    def test_fehlendes_bewirtschaftungskonto_mit_fallback_auf_18911_wird_ausgeschlossen(self):
        self.sollstellung()
        ku = self.ku()
        wj = Wirtschaftsjahr.objects.get(objekt=self.objekt, jahr=2027)
        Konto.objects.get_or_create(wirtschaftsjahr=wj, kontonummer='18911', defaults=dict(kontoname='Bank Rücklage', kontoart='standard'))
        Konto.objects.filter(wirtschaftsjahr=wj, kontonummer='18000').update(kontonummer='18099')
        erg = svc.pruefe(self.frisch(ku), self.objekt)
        self.assertIn('bankkonto_ruecklage', erg.gruende)
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher)

    def test_bewirtschaftungskonto_18000_wird_gebucht(self):
        self.sollstellung()
        ku = self.ku()
        erg = svc.pruefe(self.frisch(ku), self.objekt)
        self.assertEqual((erg.ergebnis, erg.gruende), ('wuerde_buchen', []))


class KautionsStornoSperreTest(Kaution8bBasis):
    """Storno einer Kautions-Buchung (Eingang, Split): der freigegebene Umsatz darf nie automatisch als Miete gebucht werden."""

    def setUp(self):
        super().setUp()
        self.k = self.kaution_mit_anlage('1000.00')

    def modus(self, modus):
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_modus=modus, miet_autobuchung_seit=timezone.now() - timedelta(days=1))

    def test_storno_kautionseingang_sperrt_den_umsatz_ohne_vorhandenen_entscheid(self):
        self.modus('probelauf')
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        b = self.eingang(self.k, '1000.00', FEB, grund='', kontoumsatz=ku)
        self.assertEqual(Kontoumsatz.objects.get(pk=ku.pk).status, 'verbucht')
        self.storno(b)
        self.assertNotEqual(Kontoumsatz.objects.get(pk=ku.pk).status, 'verbucht')
        e = MietAutobuchungEntscheid.objects.get(kontoumsatz=ku)
        self.assertEqual((e.gesperrt, e.ergebnis, e.gruende), (True, 'abgelehnt', ['manuell_storniert']))

    def test_storno_kautionseingang_sperrt_einen_vorhandenen_probelauf_entscheid(self):
        self.modus('probelauf')
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        e = MietAutobuchungEntscheid.objects.create(
            kontoumsatz=ku, objekt=self.objekt, modus='probelauf', ergebnis='wuerde_buchen', regel_version='1', zuletzt_geprueft_am=timezone.now(),
        )
        b = self.eingang(self.k, '1000.00', FEB, grund='', kontoumsatz=ku)
        self.storno(b)
        e.refresh_from_db()
        self.assertEqual((e.gesperrt, e.ergebnis), (True, 'wuerde_buchen'))

    def test_storno_des_split_sperrt_den_kontoumsatz_obwohl_die_mietzahlung_keinen_kontoumsatz_traegt(self):
        self.modus('probelauf')
        ss = self.sollstellung(FEB)
        ku = self.neuer_kontoumsatz('2428.00', MAERZ)
        b = self.teile(self.k, ku, '1000.00')
        self.assertIsNone(b.split_miet_zahlung.kontoumsatz_id)
        self.storno(b)
        e = MietAutobuchungEntscheid.objects.get(kontoumsatz=ku)
        self.assertEqual((e.gesperrt, e.gruende), (True, ['manuell_storniert']))
        self.assertIsNotNone(ss)

    def test_ebanking_storno_des_kautionsumsatzes_sperrt(self):
        from apps.buchhaltung.services.ebanking_buchungs_service import storniere
        self.modus('scharf')
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        self.eingang(self.k, '1000.00', FEB, grund='', kontoumsatz=ku)
        storniere(Kontoumsatz.objects.get(pk=ku.pk), 'Fehlzuordnung', self.user)
        self.assertTrue(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku).gesperrt)

    def test_modus_aus_erzeugt_keinen_entscheid(self):
        self.modus('aus')
        ku = self.neuer_kontoumsatz('1000.00', FEB)
        b = self.eingang(self.k, '1000.00', FEB, grund='', kontoumsatz=ku)
        self.storno(b)
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())

    def test_ohne_kontoumsatz_keine_sperre(self):
        self.modus('probelauf')
        b = self.eingang(self.k, '1000.00', FEB)
        self.storno(b)
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())


class UmbuchenBuchungstextTest(ScharfBasis):

    def test_buchungstext_der_neuen_zahlung_verweist_auf_den_auto_entscheid(self):
        self.sollstellung()
        ku = self.ku(vz='Miete Februar')
        self.lauf()
        e = self.entscheid(ku)
        mv2 = self.neuer_vertrag(option=False)
        self.sollstellung(mv=mv2)
        svc.buche_um(e, mv2.personenkonto, 'falscher Mieter', self.user)
        neu = MietZahlung.objects.get(kontoumsatz_id=ku.pk, status='aktiv')
        self.assertEqual(neu.buchung.buchungstext, f'Miete Februar — Umbuchung Auto-Entscheid {e.pk}')
        self.assertEqual(neu.quelle, 'ebanking')
        self.assertEqual(neu.erstellt_von_id, self.user.pk)
