"""Stufe 4f-9b: Buchungsweg der Auto-Buchung Mieterzahlungen (Modus scharf).

Bilanz, Ergebnis Zeile fuer Zeile IDENTISCH zum Klick-Weg (Ist steuerfrei, Soll, steuerpflichtig), Idempotenz, Nachkontrolle, Savepoint-Rollback,
E5/WJ/Konto fehlt => kein Teilbuchung, Limit-Grenzwerte, Abschalten mitten im Lauf, Fehlerisolation, Schutzschalter, NIE-Matrix im Modus scharf,
Schalter aus, WEG unveraendert.
"""
from datetime import date
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from apps.buchhaltung.models import (
    Mahnlauf, Mahnung, MietAutobuchungLauf, MietKaution, UStVoranmeldung,
)
from apps.buchhaltung.services import miet_zahlung_service as zahlung_service
from apps.buchhaltung.services.miet_sollstellung_service import lege_nebenforderung_an
from apps.buchhaltung.tests.miet_autobuchung_9b_hilfen import (
    D, FEB, Buchung, Kontoumsatz, MietAutobuchungEntscheid, MietZahlung, ScharfBasis, ScharfUstBasis, autopilot, svc,
)
from apps.buchhaltung.tests.miet_autobuchung_hilfen import DATUM, FREMD_IBAN, P_IBAN
from apps.konten.models import Konto
from apps.objekte.models import Objekt, Wirtschaftsjahr
from apps.personen.models import SEPAMandat


class BuchungTest(ScharfBasis):

    def test_lauf_bucht_ueber_die_engine_mit_plan_und_entscheid(self):
        ss = self.sollstellung()
        ku = self.ku()
        erg = self.lauf()
        self.assertEqual((erg['objekte'][0]['gebucht'], erg['objekte'][0]['abgelehnt'], erg['objekte'][0]['fehler']), (1, 0, 0))
        z = self.zahlung_zu(ku)
        self.assertEqual((z.status, z.quelle, z.betrag, z.zahlungsdatum, z.guthaben, z.personenkonto_id),
                         ('aktiv', 'ebanking', D('1200.00'), DATUM, D('0.00'), self.mv.personenkonto.id))
        self.assertEqual(z.idempotenz_schluessel, svc.idempotenz_schluessel(ku))
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.modus, e.gruende, e.miet_zahlung_id, e.gesperrt, e.geprueft_am, e.regel_version),
                         ('gebucht', 'scharf', [], z.pk, False, None, '1'))
        self.assertEqual(e.plan['sollstellungen'][0]['sollstellung_id'], str(ss.id))
        k = self.frisch(ku)
        self.assertEqual((k.status, k.buchung_id), ('verbucht', z.buchung_id))
        ss.refresh_from_db()
        self.assertEqual(ss.ist_betrag, ss.summe_brutto)
        lauf = MietAutobuchungLauf.objects.get()
        self.assertEqual((lauf.anzahl_geprueft, lauf.anzahl_gebucht, lauf.modus), (1, 1, 'scharf'))
        self.assertEqual(e.lauf_id, lauf.pk)

    def test_system_user_ist_der_autopilot_und_kein_echter_benutzer(self):
        self.sollstellung()
        ku = self.ku()
        self.lauf(mit_user=True)                                       # der Ausloeser (echter Benutzer) wird nur im Lauf-Protokoll vermerkt
        z = self.zahlung_zu(ku)
        self.assertEqual(z.erstellt_von_id, autopilot().pk)
        self.assertNotEqual(z.erstellt_von_id, self.user.pk)
        self.assertFalse(z.erstellt_von.has_usable_password())
        self.assertEqual((z.erstellt_von.is_superuser, z.erstellt_von.is_staff), (False, False))
        self.assertEqual(z.buchung.erstellt_von_id, autopilot().pk)
        self.assertEqual(self.frisch(ku).verbucht_von_id, autopilot().pk)
        self.assertTrue(all(b.erstellt_von_id == autopilot().pk for b in Buchung.objects.filter(miet_zahlung=z)))
        self.assertEqual(MietAutobuchungLauf.objects.get().ausgeloest_von_id, self.user.pk)

    def test_system_user_fehlt_wird_wie_in_der_migration_angelegt(self):
        from django.contrib.auth import get_user_model
        get_user_model().objects.filter(username='immocore-autopilot').delete()
        self.sollstellung()
        ku = self.ku()
        self.lauf()
        user = self.zahlung_zu(ku).erstellt_von
        self.assertEqual((user.username, user.is_superuser, user.has_usable_password(), user.is_active), ('immocore-autopilot', False, False, False))

    def test_buchungstext_verweist_auf_auto_buchung_und_regel(self):
        self.sollstellung()
        ku = self.ku(vz='Miete Februar')
        with override_settings(MIET_AUTOBUCHUNG_REGEL_VERSION='7'):
            self.lauf()
        text = self.zahlung_zu(ku).buchung.buchungstext
        self.assertEqual(text, 'Miete Februar — Auto-Buchung, Regel v7')
        self.assertEqual(self.entscheid(ku).regel_version, '7')

    def test_bilanz_soll_gleich_haben(self):
        self.sollstellung()
        ku = self.ku()
        self.lauf()
        self.assert_bilanz(self.zahlung_zu(ku))

    def test_zwei_laeufe_genau_eine_zahlung(self):
        self.sollstellung()
        ku = self.ku()
        self.lauf()
        zustand = self.zustand()
        zweiter = self.lauf()
        self.assertEqual(self.zustand(), zustand)
        self.assertEqual(MietZahlung.objects.filter(kontoumsatz_id=ku.pk).count(), 1)
        self.assertEqual(MietAutobuchungEntscheid.objects.filter(kontoumsatz_id=ku.pk).count(), 1)
        self.assertEqual([(o['kandidaten'], o['geprueft'], o['gebucht'], o['lauf_id']) for o in zweiter['objekte']], [(0, 0, 0, None)])
        self.assertEqual(MietAutobuchungLauf.objects.count(), 1)

    def test_probelauf_bucht_nichts_scharf_bucht(self):
        self.sollstellung()
        ku = self.ku()
        self.objekt_probelauf('probelauf')
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(self.entscheid(ku).ergebnis, 'wuerde_buchen')
        self.objekt_probelauf('scharf')
        self.lauf()
        self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')
        self.assertEqual(MietAutobuchungEntscheid.objects.filter(kontoumsatz_id=ku.pk).count(), 1)

    def test_mehrere_umsaetze_je_eine_zahlung(self):
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.sollstellung()
        self.sollstellung(mv=mv2)
        ku1 = self.ku()
        ku2 = self.ku(iban=FREMD_IBAN, datum=date(2027, 2, 11))
        self.lauf()
        self.assertEqual(MietZahlung.objects.count(), 2)
        self.assertEqual({z.personenkonto_id for z in MietZahlung.objects.all()}, {self.mv.personenkonto.id, mv2.personenkonto.id})
        for ku in (ku1, ku2):
            self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')

    def test_status_ungleich_vorschlag_und_gebuchter_umsatz_werden_nie_gebucht(self):
        self.sollstellung()
        ku = self.ku()
        Kontoumsatz.objects.filter(pk=ku.pk).update(status='ignoriert')
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher)
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())


class NachkontrolleUndRollbackTest(ScharfBasis):

    def test_nachkontrolle_schlaegt_an_alles_zurueckgerollt(self):
        self.sollstellung()
        ku = self.ku()
        vorher = self.zustand()
        original = zahlung_service._tilge

        def tilge_zu_wenig(zahlung, verfuegbar, ziele, user, rahmen, verrechnet_am=None):
            return original(zahlung, verfuegbar - D('10.00'), ziele, user, rahmen, verrechnet_am)

        with mock.patch.object(zahlung_service, '_tilge', side_effect=tilge_zu_wenig):
            erg = self.lauf()
        self.assertEqual(self.zustand(), vorher)                          # nichts gebucht: weder Kopf noch Teilbuchung noch Zuordnung
        self.assertEqual(self.frisch(ku).status, 'vorschlag')
        e = self.entscheid(ku)
        self.assertEqual(e.ergebnis, 'fehler')
        self.assertTrue(e.gruende[0].startswith('plan_abweichend'), e.gruende)
        self.assertIsNone(e.miet_zahlung_id)
        self.assertTrue(e.gesperrt)                                        # Dauerfehler vermeiden: nur noch manuell buchbar
        self.assertEqual((erg['objekte'][0]['fehler'], erg['objekte'][0]['gebucht']), (1, 0))
        self.assertEqual(Buchung.objects.filter(buchungstext__contains='Auto-Buchung').count(), 0)

    def test_nachkontrolle_erkennt_abweichende_tilgung(self):
        """Die Engine tilgt (aus welchem Grund auch immer) eine andere Sollstellung als geplant: Rollback."""
        jan = self.sollstellung(periode=date(2027, 1, 1))
        self.sollstellung()
        ku = self.ku()
        vorher = self.zustand()
        original = zahlung_service._lade_zielmenge

        def andere_zielmenge(mietvertrag_id, ids, stichtag):
            ziele = original(mietvertrag_id, ids, stichtag)
            return [z for z in ziele if z[0].periode != date(2027, 1, 1)]         # Januar (laut Plan zuerst) fehlt

        with mock.patch.object(zahlung_service, '_lade_zielmenge', side_effect=andere_zielmenge):
            self.lauf()
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(self.entscheid(ku).ergebnis, 'fehler')
        self.assertIsNotNone(jan)

    def test_teilbuchung_scheitert_am_e5_netz_alles_inklusive_kopf_zurueck(self):
        """``pruefe`` sieht den verbuchten Voranmeldungszeitraum nicht (gepatcht), das Netz in ``Buchung.save`` greift erst bei der
        Teilbuchung - NACH der Kopfbuchung. Der Savepoint rollt Kopf, Zahlung und Zuordnung zurueck."""
        self.sollstellung()
        ku = self.ku()
        UStVoranmeldung.objects.create(
            objekt=self.objekt, zeitraum_von=date(2027, 2, 1), zeitraum_bis=date(2027, 2, 28), zeitraum_art='monat', versteuerung='ist',
            ust_betrag=D('0.00'), zahllast=D('0.00'), vorschau_hash='x', erstellt_von=self.user,
        )
        vorher = self.zustand()
        with mock.patch.object(svc, '_buchhaltungs_codes', return_value=[]):
            erg = self.lauf()
        self.assertEqual(self.zustand(), vorher)
        e = self.entscheid(ku)
        self.assertEqual(e.ergebnis, 'abgelehnt')
        self.assertTrue(e.gruende[0].startswith('buchung_abgelehnt'), e.gruende)
        self.assertEqual((erg['objekte'][0]['gebucht'], erg['objekte'][0]['abgelehnt']), (0, 1))
        self.assertEqual(self.frisch(ku).status, 'vorschlag')

    def test_fehler_nach_der_buchung_rollt_zurueck(self):
        self.sollstellung()
        ku = self.ku()
        vorher = self.zustand()
        original = zahlung_service.erfasse_miet_zahlung

        def bucht_und_scheitert(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError('nach dem Buchen')

        with mock.patch.object(zahlung_service, 'erfasse_miet_zahlung', side_effect=bucht_und_scheitert):
            self.lauf()
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(self.entscheid(ku).gruende, ['fehler:RuntimeError'])

    def test_fehler_eines_umsatzes_isoliert_die_anderen(self):
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.sollstellung()
        self.sollstellung(mv=mv2)
        ku1 = self.ku()
        ku2 = self.ku(iban=FREMD_IBAN, datum=date(2027, 2, 11))
        original = zahlung_service.erfasse_miet_zahlung

        def kaputt_beim_ersten(pk, bank, betrag, datum, user, **kw):
            if kw['kontoumsatz'].pk == ku1.pk:
                original(pk, bank, betrag, datum, user, **kw)
                raise RuntimeError('kaputt')
            return original(pk, bank, betrag, datum, user, **kw)

        with mock.patch.object(zahlung_service, 'erfasse_miet_zahlung', side_effect=kaputt_beim_ersten):
            erg = self.lauf()
        self.assertEqual((self.entscheid(ku1).ergebnis, self.entscheid(ku2).ergebnis), ('fehler', 'gebucht'))
        self.assertIsNone(self.zahlung_zu(ku1))
        self.assertIsNotNone(self.zahlung_zu(ku2))
        self.assertEqual((erg['objekte'][0]['fehler'], erg['objekte'][0]['gebucht']), (1, 1))
        self.assert_bilanz(self.zahlung_zu(ku2))

    def test_schutzschalter_bricht_nach_vier_fehlern_ab_modus_bleibt(self):
        self.sollstellung()
        for i in range(6):
            self.ku(vz=f'Miete {i}', datum=date(2027, 2, 1 + i))
        vorher = self.zustand()
        with mock.patch.object(zahlung_service, 'erfasse_miet_zahlung', side_effect=RuntimeError('kaputt')):
            erg = self.lauf()
        lauf = MietAutobuchungLauf.objects.get()
        self.assertEqual((lauf.anzahl_fehler, lauf.abgebrochen, lauf.abbruch_grund), (4, True, 'schutzschalter_fehler'))
        self.assertEqual(erg['objekte'][0]['status'], 'abgebrochen')
        self.assertEqual(self.zustand(), vorher)
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'scharf')

    def test_paralleler_klick_schneller_ergibt_uebersprungen_bereits_verbucht(self):
        from apps.buchhaltung.services.miet_zahlung_service import KontoumsatzBereitsVerbucht
        self.sollstellung()
        ku = self.ku()
        vorher = self.zustand()
        with mock.patch.object(zahlung_service, 'erfasse_miet_zahlung', side_effect=KontoumsatzBereitsVerbucht('schon verbucht')):
            code = svc._bearbeite_umsatz(ku.pk, self.objekt.pk, None)
        self.assertEqual(code, svc.ERG_BEREITS_VERBUCHT)
        self.assertEqual(code, 'uebersprungen_bereits_verbucht')
        self.assertEqual(self.zustand(), vorher)
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())

    def test_klick_war_zwischen_kandidatenliste_und_sperre_schneller(self):
        """Der Status wird erst UNTER der Sperre gelesen: ein inzwischen manuell verbuchter Umsatz wird weder gebucht noch protokolliert."""
        self.sollstellung()
        ku = self.ku()
        self.assertEqual(self.klick(ku).status_code, 200)
        vorher = self.zustand()
        self.assertEqual(svc._bearbeite_umsatz(ku.pk, self.objekt.pk, None), 'uebersprungen_bereits_verbucht')
        self.assertEqual(self.zustand(), vorher)
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())

    def test_vorhandener_idempotenzschluessel_bucht_nicht_noch_einmal(self):
        """Existiert der Schluessel schon (z.B. nach einem Storno ohne Sperre), wird NICHT erneut gebucht, der Entscheid wird gesperrt."""
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung, storniere_miet_zahlung
        self.sollstellung()
        ku = self.ku()
        z = erfasse_miet_zahlung(self.mv.personenkonto, self.bank_konto, ku.betrag, ku.buchungsdatum, self.user, kontoumsatz=ku,
                                 quelle='ebanking', idempotenz_schluessel=svc.idempotenz_schluessel(ku))
        # Storno OHNE Sperre simulieren: die Sperr-Funktion kurz abschalten (so, als haette ein Weg sie ausgelassen)
        with mock.patch.object(zahlung_service, '_sperre_autobuchung'):
            storniere_miet_zahlung(z, 'Test', self.user)
        self.assertEqual(self.frisch(ku).status, 'vorschlag')
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher)
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gesperrt, e.miet_zahlung_id), ('rueckgaengig', True, z.pk))
        self.lauf()
        self.assertEqual(self.zustand(), vorher)


class BuchhaltungsNetzeTest(ScharfBasis):
    """E5, geschlossenes WJ, fehlende Konten: Vorschlag, KEINE einzige Teilbuchung."""

    def assert_unveraendert_abgelehnt(self, ku, *codes):
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher)
        e = self.entscheid(ku)
        self.assertEqual(e.ergebnis, 'abgelehnt')
        for code in codes:
            self.assertIn(code, e.gruende)
        self.assertEqual(self.frisch(ku).status, 'vorschlag')

    def test_voranmeldungszeitraum_verbucht(self):
        self.sollstellung()
        ku = self.ku()
        UStVoranmeldung.objects.create(
            objekt=self.objekt, zeitraum_von=date(2027, 2, 1), zeitraum_bis=date(2027, 2, 28), zeitraum_art='monat', versteuerung='ist',
            ust_betrag=D('0.00'), zahllast=D('0.00'), vorschau_hash='x', erstellt_von=self.user,
        )
        self.assert_unveraendert_abgelehnt(ku, 'va_zeitraum_verbucht')

    def test_wirtschaftsjahr_geschlossen(self):
        self.sollstellung()
        ku = self.ku()
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')
        self.assert_unveraendert_abgelehnt(ku, 'wj_geschlossen')

    def test_wirtschaftsjahr_fehlt(self):
        self.sollstellung()
        ku = self.ku(datum=date(2028, 1, 5))
        self.assert_unveraendert_abgelehnt(ku, 'wj_fehlt')

    def test_bankkonto_fehlt(self):
        self.sollstellung()
        ku = self.ku()
        Konto.objects.filter(pk=self.bank_konto.pk).delete()
        self.assert_unveraendert_abgelehnt(ku, 'konto_fehlt')

    def test_erloeskonto_fehlt_im_wirtschaftsjahr_der_zahlung(self):
        self.sollstellung()                                         # Positionen zeigen auf 41500/41600 im WJ 2027
        wj28 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2028, beginn_monat=1, status='offen')
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='18000', kontoname='Bank', kontoart='standard')
        ku = self.ku(datum=date(2028, 1, 5))
        self.assert_unveraendert_abgelehnt(ku, 'konto_fehlt')


class LimitsTest(ScharfBasis):

    def test_betrag_grenzwert(self):
        self.sollstellung()
        ku = self.ku()
        with override_settings(MIET_AUTOBUCHUNG_MAX_BETRAG=D('1199.99')):
            vorher = self.zustand()
            self.lauf()
            self.assertEqual(self.zustand(), vorher)
            self.assertEqual(self.entscheid(ku).gruende, ['limit_betrag'])
        with override_settings(MIET_AUTOBUCHUNG_MAX_BETRAG=D('1200.00')):            # Grenzwert: genau das Limit ist erlaubt
            self.lauf()
        self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')

    def test_tageslimit_anzahl_zaehlt_gebuchte_mit(self):
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.sollstellung()
        self.sollstellung(mv=mv2)
        ku1 = self.ku()
        ku2 = self.ku(iban=FREMD_IBAN, datum=date(2027, 2, 11))
        with override_settings(MIET_AUTOBUCHUNG_MAX_ANZAHL_TAG=1):
            self.lauf()
        self.assertEqual((self.entscheid(ku1).ergebnis, self.entscheid(ku2).ergebnis, self.entscheid(ku2).gruende),
                         ('gebucht', 'abgelehnt', ['limit_tag']))
        self.assertIsNone(self.zahlung_zu(ku2))
        with override_settings(MIET_AUTOBUCHUNG_MAX_ANZAHL_TAG=2):                 # Grenzwert: 2 sind erlaubt
            self.lauf()
        self.assertEqual(self.entscheid(ku2).ergebnis, 'gebucht')

    def test_tageslimit_summe_grenzwert(self):
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.sollstellung()
        self.sollstellung(mv=mv2)
        ku1 = self.ku()
        ku2 = self.ku(iban=FREMD_IBAN, datum=date(2027, 2, 11))
        with override_settings(MIET_AUTOBUCHUNG_MAX_SUMME_TAG=D('2399.99')):
            self.lauf()
        self.assertEqual((self.entscheid(ku1).ergebnis, self.entscheid(ku2).gruende), ('gebucht', ['limit_tag']))
        with override_settings(MIET_AUTOBUCHUNG_MAX_SUMME_TAG=D('2400.00')):
            self.lauf()
        self.assertEqual(self.entscheid(ku2).ergebnis, 'gebucht')

    def test_rueckgaengig_gemachte_buchung_zaehlt_fuer_das_tageslimit_weiter(self):
        from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.sollstellung()
        self.sollstellung(mv=mv2)
        ku1 = self.ku()
        with override_settings(MIET_AUTOBUCHUNG_MAX_ANZAHL_TAG=1):
            self.lauf()
            storniere_miet_zahlung(self.zahlung_zu(ku1), 'x', self.user)
            ku2 = self.ku(iban=FREMD_IBAN, datum=date(2027, 2, 11))
            self.lauf()
        self.assertEqual(self.entscheid(ku2).gruende, ['limit_tag'])

    def test_alter_grenzwert(self):
        self.sollstellung()
        ku = self.ku()                                                    # 10.02., heute 12.02. = 2 Tage
        with override_settings(MIET_AUTOBUCHUNG_MAX_ALTER_TAGE=1):
            vorher = self.zustand()
            self.lauf()
            self.assertEqual(self.zustand(), vorher)
            self.assertFalse(MietAutobuchungEntscheid.objects.exists())     # zu alt: nicht einmal Kandidat
            self.assertEqual(svc.pruefe(Kontoumsatz.objects.get(pk=ku.pk), self.objekt).gruende, ['zu_alt'])
        with override_settings(MIET_AUTOBUCHUNG_MAX_ALTER_TAGE=2):
            self.lauf()
        self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')

    def test_rueckstau_vor_scharfschaltung_wird_nie_gebucht(self):
        self.sollstellung()
        ku = self.ku()
        Kontoumsatz.objects.filter(pk=ku.pk).update(importiert_am=timezone.now() - timezone.timedelta(days=3))
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher)


class AbschaltenTest(ScharfBasis):

    def zwei_umsaetze(self):
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.sollstellung()
        self.sollstellung(mv=mv2)
        return self.ku(), self.ku(iban=FREMD_IBAN, datum=date(2027, 2, 11))

    def test_abschalten_mitten_im_lauf_wirkt_je_umsatz(self):
        ku1, ku2 = self.zwei_umsaetze()
        original = svc._bearbeite_umsatz_gesperrt

        def schalte_nach_dem_ersten_aus(ku_id, objekt_id, lauf):
            ergebnis = original(ku_id, objekt_id, lauf)
            Objekt.objects.filter(pk=objekt_id).update(miet_autobuchung_modus='aus')
            return ergebnis

        with mock.patch.object(svc, '_bearbeite_umsatz_gesperrt', side_effect=schalte_nach_dem_ersten_aus):
            erg = self.lauf()
        self.assertEqual(erg['objekte'][0]['status'], 'modus_geaendert')
        self.assertEqual(MietZahlung.objects.count(), 1)
        self.assertEqual(self.entscheid(ku1).ergebnis, 'gebucht')
        self.assertFalse(MietAutobuchungEntscheid.objects.filter(kontoumsatz=ku2).exists())

    def test_globalen_schalter_mitten_im_lauf_ausschalten(self):
        ku1, ku2 = self.zwei_umsaetze()
        original = svc._bearbeite_umsatz_gesperrt
        ergebnisse = []

        def schalte_global_aus(ku_id, objekt_id, lauf):
            ergebnis = original(ku_id, objekt_id, lauf)
            ergebnisse.append(ergebnis)
            return ergebnis

        with mock.patch.object(svc, '_bearbeite_umsatz_gesperrt', side_effect=schalte_global_aus):
            with mock.patch.object(svc, 'autobuchung_aktiv', side_effect=[True, True, False, False]):
                self.lauf()
        self.assertEqual(MietZahlung.objects.count(), 1)

    def test_modus_wird_unter_der_objektsperre_neu_gelesen(self):
        self.sollstellung()
        ku = self.ku()
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_modus='aus')        # Lauf hat die Kandidatenliste schon
        vorher = self.zustand()
        self.assertEqual(svc._bearbeite_umsatz(ku.pk, self.objekt.pk, None), svc.ERG_MODUS_GEAENDERT)
        self.assertEqual(self.zustand(), vorher)

    def test_modus_probelauf_unter_der_sperre_bucht_nichts(self):
        self.sollstellung()
        ku = self.ku()
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_modus='probelauf')
        vorher = self.zustand()
        svc._bearbeite_umsatz(ku.pk, self.objekt.pk, None)
        self.assertEqual(self.zustand(), vorher)

    def test_globaler_schalter_aus_nichts_passiert(self):
        from apps.buchhaltung import tasks
        self.sollstellung()
        ku = self.ku()
        vorher = self.zustand()
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=False):
            self.assertEqual(svc.fuehre_lauf_aus(None, 'zeitplan'), {'aktiv': False, 'objekte': []})
            self.assertEqual(tasks.task_miet_autobuchung(), {'aktiv': False, 'objekte': []})
            self.assertFalse(svc.loese_lauf_nach_import_aus([self.objekt.pk]))
        self.assertEqual(self.zustand(), vorher)
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())
        self.assertFalse(MietAutobuchungLauf.objects.exists())
        self.assertEqual(self.frisch(ku).status, 'vorschlag')


class NieMatrixImScharfModusTest(ScharfBasis):
    """Stichproben der NIE-Faelle aus 9a im Modus 'scharf': es wird NICHTS gebucht, der Entscheid nennt den Grund."""

    def nie(self, ku, *codes, kandidat=True):
        """Lauf im Modus scharf: nichts gebucht. ``kandidat=False``: der Umsatz ist (wegen seiner Erkennungsquelle) gar kein Kandidat des Laufs;
        ``pruefe`` nennt trotzdem die Grundcodes."""
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher, 'es darf nichts gebucht werden')
        erg = svc.pruefe(self.frisch(ku), self.objekt)
        self.assertEqual(erg.ergebnis, 'abgelehnt')
        e = MietAutobuchungEntscheid.objects.filter(kontoumsatz_id=ku.pk).first()
        if kandidat:
            self.assertEqual((e.ergebnis, e.modus, e.miet_zahlung_id), ('abgelehnt', 'scharf', None))
            for code in codes:
                self.assertIn(code, e.gruende)
        else:
            self.assertIsNone(e)
        for code in codes:
            self.assertIn(code, erg.gruende)
        self.assertEqual(self.frisch(ku).status, 'vorschlag')
        self.assertFalse(MietZahlung.objects.exists())

    def test_kaution_stichwort(self):
        self.sollstellung()
        MietKaution.objects.create(mietvertrag=self.mv, objekt=self.objekt, soll_betrag=D('3000.00'), erstellt_von=self.user)
        self.nie(self.ku(vz='Mietkaution Wohnung 1'), 'kaution', kandidat=False)         # Quelle miet_kaution: kein Kandidat

    def test_betrag_gleich_kautionsrest(self):
        self.sollstellung()
        MietKaution.objects.create(mietvertrag=self.mv, objekt=self.objekt, soll_betrag=D('1200.00'), erstellt_von=self.user)
        self.nie(self.ku(vz='Miete Februar'), 'kaution')

    def test_teilzahlung(self):
        self.sollstellung()
        self.nie(self.ku(betrag='500.00'), 'teilzahlung')

    def test_ueberzahlung_guthaben(self):
        self.sollstellung()
        self.nie(self.ku(betrag='1300.00'), 'guthaben')

    def test_zahlung_ohne_sollstellung(self):
        self.nie(self.ku(), 'guthaben')

    def test_nicht_miete_typ_mahngebuehr(self):
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41940', kontoname='Erloese Mahngebuehren', kontoart='standard')
        self.sollstellung()
        lauf = Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.user)
        mahnung = Mahnung.objects.create(lauf=lauf, personenkonto=self.mv.personenkonto, mahnstufe=1, offene_posten_summe=D('1200.00'))
        lege_nebenforderung_an(self.mv, 'mahngebuehr', D('2.50'), date(2027, 2, 5), self.user, mahnung=mahnung)
        self.nie(self.ku(betrag='1202.50'), 'nicht_miete_typ')

    def test_vertrag_ausgeschlossen(self):
        self.sollstellung()
        type(self.mv).objects.filter(pk=self.mv.pk).update(autobuchung_ausgeschlossen=True)
        self.nie(self.ku(), 'vertrag_ausgeschlossen')

    def test_sepa_mandat(self):
        self.sollstellung()
        SEPAMandat.objects.create(
            mandatsreferenz='MND-1', iban='DE02120300000000202051', unterzeichnet_am=date(2026, 12, 1), aktiv=True, person=self.mieter,
            mietvertrag=self.mv,
        )
        self.nie(self.ku(), 'sepa_mandat')

    def test_mehrdeutig_zwei_vertraege_gleiche_iban(self):
        from apps.buchhaltung.tests.test_miet_autobuchung_kriterien import NieRegelnTest
        self.sollstellung()
        mv2 = NieRegelnTest.vertrag_gleicher_mieter(self)
        self.sollstellung(mv=mv2)
        self.nie(self.ku(betrag='999.00'), 'mehrdeutig', kandidat=False)               # Quelle miet_mehrdeutig: kein Kandidat

    def test_nur_referenz_ohne_iban(self):
        ss = self.sollstellung()
        self.nie(self.ku(vz=f'Miete {ss.opos_nr}', iban=FREMD_IBAN), 'nur_referenz')

    def test_vertrag_beendet(self):
        self.sollstellung()
        ku = self.ku()
        type(self.mv).objects.filter(pk=self.mv.pk).update(status='beendet', ende=date(2027, 1, 31))
        self.nie(ku, 'vertrag_beendet')

    def test_limit_betrag(self):
        self.sollstellung()
        ku = self.ku()
        with override_settings(MIET_AUTOBUCHUNG_MAX_BETRAG=D('100')):
            self.nie(ku, 'limit_betrag')


class ScharfUstTest(ScharfUstBasis):

    def test_ust_gesperrt_ohne_schalter(self):
        self.sollstellung()
        ku = self.ku(betrag='1428.00')
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher)
        e = self.entscheid(ku)
        self.assertEqual((e.ergebnis, e.gruende), ('abgelehnt', ['ust_gesperrt']))

    def test_steuerpflichtig_mit_schalter_bucht_mit_ust(self):
        self.sollstellung()
        ku = self.ku(betrag='1428.00')
        with override_settings(MIET_AUTOBUCHUNG_UST_AKTIV=True):
            self.lauf()
        z = self.zahlung_zu(ku)
        self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')
        self.assertEqual((z.betrag, z.guthaben), (D('1428.00'), D('0.00')))
        self.assert_bilanz(z)
        ust = sum(b.betrag for b in Buchung.objects.filter(miet_zahlung=z, haben_konto__kontonummer='1776'))
        self.assertEqual(ust, D('228.00'))


class WegUnveraendertTest(ScharfBasis):

    def test_weg_objekt_wird_nie_gebucht_und_eigentuemer_automatik_unberuehrt(self):
        weg = Objekt.objects.create(objektnummer='990888', objekt_typ='WEG', bezeichnung='WEG', strasse='X 1', plz='60000', ort='T',
                                    verwaltung_seit=date(2020, 1, 1))
        self.sollstellung()
        ku_weg = Kontoumsatz.objects.create(
            objekt=weg, bankkonto=self.bankkonto, sha256_hash='weg-ku', betrag=D('1200.00'), buchungsdatum=DATUM,
            auftraggeber_name='Zahler', auftraggeber_iban=P_IBAN, verwendungszweck='Miete', status='importiert',
        )
        vorher = Kontoumsatz.objects.filter(pk=ku_weg.pk).values().get()
        self.assertEqual(svc.fuehre_lauf_aus([weg.pk], 'manuell')['objekte'], [])
        alle = svc.fuehre_lauf_aus(None, 'zeitplan')['objekte']                           # nur das ZH-Objekt, ohne Kandidat
        self.assertEqual([(o['objekt_id'], o['geprueft']) for o in alle], [(str(self.objekt.pk), 0)])
        self.assertEqual(Kontoumsatz.objects.filter(pk=ku_weg.pk).values().get(), vorher)
        self.assertFalse(MietAutobuchungEntscheid.objects.filter(objekt=weg).exists())
        self.assertFalse(MietZahlung.objects.filter(objekt=weg).exists())
