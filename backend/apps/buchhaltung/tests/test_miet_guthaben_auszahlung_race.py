"""Stufe GA-2/GA-3 (T20): echte Parallelitaet (TransactionTestCase, Threads) - Auszahlung gegen Auszahlung, gegen Zahlungs-Storno, Storno gegen Storno,
gegen ``verrechne_guthaben`` (Summe zugeordnet + ausgezahlt <= Betrag), gegen ``erfasse_miet_zahlung`` auf demselben Personenkonto und gegen den Storno einer
Kautionsverrechnung (BK-Storno: ``test_miet_guthaben_auszahlung_race_bk``).

Sperrreihenfolge: Objekt (no_key) -> Personenkonto -> Kontoumsatz -> [Storno: Auszahlung] -> Quellzahlungen (nach id). Kein Deadlock, nie mehr ausgezahlt als vorhanden.
Kein ``serialized_rollback``: Buchungsarten und Konten legt das Setup selbst an; die Tests laufen ohne --keepdb.
"""
import threading
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TransactionTestCase, override_settings

from apps.buchhaltung.models import Buchung, Buchungsart, Kontoumsatz, MietGuthabenAuszahlung, MietKautionBewegung, MietZahlung, MietZahlungZuordnung
from apps.buchhaltung.services import miet_guthaben_auszahlung_service as gas
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services import miet_kaution_verrechnung_service as vs
from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung, storniere_miet_zahlung, verrechne_guthaben
from apps.buchhaltung.tests.miet_basis import D, HEUTE, SERVICE, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_guthaben_auszahlung_hilfen import IBAN, freigabe_ga
from apps.buchhaltung.tests.miet_kaution_hilfen import lege_kautionskonten
from apps.konten.models import Konto
from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
from apps.objekte.models import Bankkonto, Einheit
from apps.personen.models import Mietvertrag, Person

T = date(2027, 3, 10)


@override_settings(MIET_GUTHABEN_AUSZAHLUNG_AKTIV=True)
class RaceBasis(TransactionTestCase):

    def setUp(self):
        p = mock.patch(f'{SERVICE}._heute', return_value=HEUTE)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(freigabe_ga().stop)
        for nr, kz, erloes in (('015', 'MIETE', '41500'), ('016', 'NK', '41600'), ('019', 'GH-AUS', ''), ('020', 'MIET-ZA', ''), ('048', 'KAUT-EIN', ''), ('058', 'KAUT-VER', ''), ('098', 'STO', '')):
            Buchungsart.objects.update_or_create(nr=nr, defaults=dict(
                kuerzel=kz, bezeichnung=kz, einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
                umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, system_buchungsart=True, aktiv=True, erloeskonto_default_nr=erloes,
            ))
        self.user = get_user_model().objects.create_user('race-ga', password='x')
        self.objekt = lege_objekt('990498', pflichtig=False)
        self.wj = lege_wj(self.objekt, mit_ust=False)
        self.bank = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        self.bankkonto = Bankkonto.objects.create(objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Giro', iban='DE07501900000300275532')
        einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr='1', einheit_typ='Gewerbe', lage='EG')
        mieter = Person.objects.create(person_typ='200', nachname='RaceGa', ibans=[IBAN])
        self.mv = Mietvertrag.objects.create(
            einheit=einheit, mieter=mieter, beginn=date(2027, 1, 1), kaltmiete=D('600.00'), nebenkosten_vorauszahlung=D('200.00'), umsatzsteuer_option=False,
        )
        personenkonto_fuer_mietvertrag_anlegen(self.mv)
        self.pk = self.mv.personenkonto
        self.z = erfasse_miet_zahlung(self.pk, self.bank, D('50.00'), date(2027, 3, 1), self.user)           # Ueberzahlung 50, keine offene Sollstellung

    def parallel(self, *funktionen):
        ergebnisse, barriere = [None] * len(funktionen), threading.Barrier(len(funktionen))

        def huelle(i, funktion):
            try:
                barriere.wait(timeout=10)
                funktion()
                ergebnisse[i] = 'ok'
            except gas.GuthabenAuszahlungFehler as exc:
                ergebnisse[i] = f'fehler:{exc.fehlercode}'
            except ValidationError as exc:
                ergebnisse[i] = f'fehler: {exc.messages[0]}'
            except Exception as exc:                                       # pragma: no cover - Diagnose
                ergebnisse[i] = f'unerwartet: {exc!r}'
            finally:
                connection.close()

        threads = [threading.Thread(target=huelle, args=(i, f)) for i, f in enumerate(funktionen)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertFalse(any(t.is_alive() for t in threads), 'Deadlock/Haenger')
        return ergebnisse

    def auszahlung(self, betrag, **kw):
        """Hash wird in JEDEM Thread frisch geholt (sonst waere die Veraltet-Pruefung der Gewinner)."""
        def lauf():
            args = dict(bank_sachkonto=self.bank, ohne_kontoumsatz_grund='Quittung liegt vor')
            args.update(kw)
            vor = gas.vorschau_auszahlung(self.pk, D(betrag), T, **args)
            gas.erfasse_auszahlung(self.pk, D(betrag), T, self.user, vorschau_hash=vor['vorschau_hash'], **args)
        return lauf

    def auszahlungen_aktiv(self):
        return MietGuthabenAuszahlung.objects.filter(status='aktiv')

    def auszahlung_anlegen(self, betrag='50.00'):
        args = dict(bank_sachkonto=self.bank, ohne_kontoumsatz_grund='Quittung liegt vor')
        vor = gas.vorschau_auszahlung(self.pk, D(betrag), T, **args)
        return gas.erfasse_auszahlung(self.pk, D(betrag), T, self.user, vorschau_hash=vor['vorschau_hash'], **args)


@override_settings(MIET_GUTHABEN_AUSZAHLUNG_AKTIV=True)
class ParalleleAuszahlungTest(RaceBasis):

    def test_zwei_auszahlungen_je_30_aus_guthaben_50_genau_eine_gewinnt(self):
        ergebnisse = self.parallel(self.auszahlung('30.00'), self.auszahlung('30.00'))
        self.assertEqual(sorted(e[:2] for e in ergebnisse), ['fe', 'ok'], ergebnisse)
        self.z.refresh_from_db()
        self.assertEqual((self.z.betrag_ausgezahlt, self.z.guthaben), (D('30.00'), D('20.00')))
        self.assertEqual(self.auszahlungen_aktiv().count(), 1)
        self.assertEqual(Buchung.objects.filter(buchungsart__nr='019').count(), 1)

    def test_zwei_auszahlungen_die_zusammen_passen_beide_erfolgreich_oder_veraltet(self):
        ergebnisse = self.parallel(self.auszahlung('20.00'), self.auszahlung('30.00'))
        self.assertTrue(all(e == 'ok' or e.startswith('fehler') for e in ergebnisse), ergebnisse)
        self.z.refresh_from_db()
        self.assertEqual(self.z.betrag_ausgezahlt, sum(a.betrag for a in self.auszahlungen_aktiv()))
        self.assertGreaterEqual(self.z.guthaben, 0)
        self.assertEqual(self.z.betrag_ausgezahlt + self.z.guthaben, D('50.00'))

    def test_derselbe_kontoumsatz_zweimal_genau_eine_auszahlung(self):
        ku = Kontoumsatz.objects.create(
            objekt=self.objekt, bankkonto=self.bankkonto, sha256_hash='ga-race-1', betrag=D('-20.00'), buchungsdatum=T,
            auftraggeber_name='Mieter', auftraggeber_iban=IBAN, verwendungszweck='Rueckzahlung',
        )

        def lauf():
            vor = gas.vorschau_auszahlung(self.pk, None, None, kontoumsatz=ku)
            gas.erfasse_auszahlung(self.pk, None, None, self.user, kontoumsatz=ku, vorschau_hash=vor['vorschau_hash'])

        ergebnisse = self.parallel(lauf, lauf)
        self.assertEqual(sorted(e[:2] for e in ergebnisse), ['fe', 'ok'], ergebnisse)
        self.assertEqual(self.auszahlungen_aktiv().count(), 1)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')

    def test_auszahlung_gegen_storno_der_zahlung_nie_beides(self):
        ergebnisse = self.parallel(self.auszahlung('50.00'), lambda: storniere_miet_zahlung(MietZahlung.objects.get(pk=self.z.pk), 'Fehlbuchung der Zahlung', self.user))
        self.assertEqual(sum(e == 'ok' for e in ergebnisse), 1, ergebnisse)
        z = MietZahlung.objects.get(pk=self.z.pk)
        if z.status == 'storniert':
            self.assertEqual((z.betrag_ausgezahlt, self.auszahlungen_aktiv().count()), (D('0.00'), 0), ergebnisse)
        else:
            self.assertEqual((z.betrag_ausgezahlt, self.auszahlungen_aktiv().count()), (D('50.00'), 1), ergebnisse)
            self.assertIn('Auszahlung', ergebnisse[1])

    def test_zwei_stornos_derselben_auszahlung_genau_eines(self):
        a = self.auszahlung_anlegen()
        ergebnisse = self.parallel(
            lambda: gas.storniere_auszahlung(MietGuthabenAuszahlung.objects.get(pk=a.pk), self.user, 'Fehlbuchung, falscher Betrag'),
            lambda: gas.storniere_auszahlung(MietGuthabenAuszahlung.objects.get(pk=a.pk), self.user, 'Fehlbuchung, falscher Betrag'),
        )
        self.assertEqual(sorted(e[:2] for e in ergebnisse), ['fe', 'ok'], ergebnisse)
        self.assertEqual(Buchung.objects.filter(storno_von=a.buchung).count(), 1)
        z = MietZahlung.objects.get(pk=self.z.pk)
        self.assertEqual((z.betrag_ausgezahlt, z.guthaben), (D('0.00'), D('50.00')))

    def test_storno_gegen_neue_auszahlung_kein_deadlock_guthaben_konsistent(self):
        a = self.auszahlung_anlegen('30.00')
        ergebnisse = self.parallel(
            lambda: gas.storniere_auszahlung(MietGuthabenAuszahlung.objects.get(pk=a.pk), self.user, 'Fehlbuchung, falscher Betrag'),
            self.auszahlung('20.00'),
        )
        self.assertTrue(all(e == 'ok' or e.startswith('fehler') for e in ergebnisse), ergebnisse)
        z = MietZahlung.objects.get(pk=self.z.pk)
        self.assertEqual(z.betrag_ausgezahlt, sum(x.betrag for x in self.auszahlungen_aktiv()))
        self.assertEqual(z.betrag_ausgezahlt + z.guthaben, D('50.00'))


class ParalleleVerrechnungTest(RaceBasis):
    """Auszahlung gegen ``verrechne_guthaben`` auf dieselbe Zahlung: nie mehr zugeordnet + ausgezahlt als der Betrag, kein Haenger."""

    def setUp(self):
        super().setUp()
        self.ss = legt_miet_sollstellung_an(self.mv, date(2027, 3, 1), self.user)           # offen 800: nimmt das Guthaben der Zahlung auf

    def verrechne(self):
        return lambda: verrechne_guthaben(MietZahlung.objects.get(pk=self.z.pk), self.user)

    def pruefe_invarianten(self):
        z = MietZahlung.objects.get(pk=self.z.pk)
        self.assertLessEqual(z.betrag_zugeordnet + z.betrag_ausgezahlt, z.betrag)
        self.assertEqual(z.betrag_ausgezahlt, sum((a.betrag for a in self.auszahlungen_aktiv()), D('0.00')))
        zugeordnet = sum((zu.betrag for zu in MietZahlungZuordnung.objects.filter(zahlung=z, storniert_am__isnull=True)), D('0.00'))
        self.assertEqual(z.betrag_zugeordnet, zugeordnet)
        return z

    def test_volles_guthaben_auszahlung_gegen_verrechnung_genau_eines(self):
        ergebnisse = self.parallel(self.auszahlung('50.00', trotz_offener_posten=True), self.verrechne())
        self.assertEqual(sum(e == 'ok' for e in ergebnisse), 1, ergebnisse)
        z = self.pruefe_invarianten()
        self.assertEqual((z.betrag_zugeordnet, z.betrag_ausgezahlt) in ((D('0.00'), D('50.00')), (D('50.00'), D('0.00'))), True, ergebnisse)
        self.assertEqual(z.guthaben, D('0.00'))

    def test_teilauszahlung_gegen_verrechnung_summe_nie_ueber_betrag(self):
        ergebnisse = self.parallel(self.auszahlung('30.00', trotz_offener_posten=True), self.verrechne())
        self.assertTrue(all(e == 'ok' or e.startswith('fehler') for e in ergebnisse), ergebnisse)
        z = self.pruefe_invarianten()
        if ergebnisse[0] == 'ok':
            self.assertEqual((z.betrag_ausgezahlt, z.betrag_zugeordnet), (D('30.00'), D('20.00')), ergebnisse)       # Verrechnung nahm den Rest
        else:
            self.assertEqual((z.betrag_ausgezahlt, z.betrag_zugeordnet), (D('0.00'), D('50.00')), ergebnisse)       # Verrechnung war zuerst und nahm alles
        self.assertEqual(z.guthaben, D('0.00') if ergebnisse[1] == 'ok' else D('20.00'))

    def test_nach_verrechnung_ist_nichts_auszahlbar_und_umgekehrt(self):
        verrechne_guthaben(MietZahlung.objects.get(pk=self.z.pk), self.user)
        with self.assertRaises(gas.GuthabenAuszahlungFehler):
            self.auszahlung('10.00', trotz_offener_posten=True)()
        self.pruefe_invarianten()


class ParalleleZahlungTest(RaceBasis):
    """Auszahlung gegen ``erfasse_miet_zahlung`` auf demselben Personenkonto (gleiche Sperrreihenfolge Objekt -> Personenkonto)."""

    def neue_zahlung(self):
        return lambda: erfasse_miet_zahlung(self.pk, self.bank, D('100.00'), date(2027, 3, 2), self.user)

    def test_auszahlung_aus_bestehender_zahlung_gegen_neue_zahlung_beide_ok(self):
        ergebnisse = self.parallel(self.auszahlung('30.00'), self.neue_zahlung())
        self.assertTrue(all(e == 'ok' or e == 'fehler:veraltet' for e in ergebnisse), ergebnisse)
        if ergebnisse[0] == 'ok':
            self.z.refresh_from_db()
            self.assertEqual((self.z.betrag_ausgezahlt, self.z.guthaben), (D('30.00'), D('20.00')))
        self.assertEqual(MietZahlung.objects.filter(betrag=D('100.00')).count(), 1 if ergebnisse[1] == 'ok' else 0)

    def test_auszahlung_ueber_beide_quellen_je_nach_reihenfolge_ok_zu_viel_oder_veraltet(self):
        ergebnisse = self.parallel(self.auszahlung('80.00'), self.neue_zahlung())
        self.assertEqual(ergebnisse[1], 'ok', ergebnisse)
        self.assertIn(ergebnisse[0], ('ok', 'fehler:betrag_ueber_guthaben', 'fehler:veraltet'), ergebnisse)       # veraltet: die Zahlung kam zwischen Vorschau und Buchen
        for z in MietZahlung.objects.all():
            self.assertGreaterEqual(z.guthaben, 0)
            self.assertEqual(z.betrag_zugeordnet + z.betrag_ausgezahlt + z.guthaben, z.betrag)
        ausgezahlt = sum((z.betrag_ausgezahlt for z in MietZahlung.objects.all()), D('0.00'))
        self.assertEqual(ausgezahlt, D('80.00') if ergebnisse[0] == 'ok' else D('0.00'))
        self.assertEqual(ausgezahlt, sum((a.betrag for a in self.auszahlungen_aktiv()), D('0.00')))


@override_settings(MIET_KAUTION_AKTIV=True)
class ParalleleKautionsverrechnungTest(RaceBasis):
    """Auszahlung gegen den Storno einer Kautionsverrechnung desselben Mieterkontos: kein Deadlock; die Kautions-Zahlung (quelle 'kaution') ist nie auszahlbar."""

    def setUp(self):
        super().setUp()
        lege_kautionskonten(self.wj)
        self.ss = legt_miet_sollstellung_an(self.mv, date(2027, 3, 1), self.user)
        kaution = ks.lege_kaution_an(self.mv, self.user, soll_betrag=D('1000.00'), raten=None)
        ks.erfasse_eingang(kaution, D('1000.00'), date(2027, 2, 1), self.user, bank_sachkonto=self.bank, ohne_kontoumsatz_grund='bar')
        ks.wechsle_phase(kaution, 'abrechnung', self.user)
        vor = vs.vorschau_verrechnung(kaution, D('300.00'), date(2027, 4, 10))
        self.bewegung = vs.erfasse_verrechnung(kaution, D('300.00'), date(2027, 4, 10), self.user, vorschau_hash=vor['vorschau_hash'], bestaetigt=True)
        self.kaution = kaution

    def test_auszahlung_gegen_storno_der_verrechnung_kein_deadlock(self):
        ergebnisse = self.parallel(
            self.auszahlung('30.00', trotz_offener_posten=True),
            lambda: ks.storniere_bewegung(MietKautionBewegung.objects.get(pk=self.bewegung.pk), self.user, 'Fehlbuchung der Verrechnung'),
        )
        self.assertEqual(ergebnisse[1], 'ok', ergebnisse)
        self.assertIn(ergebnisse[0], ('ok', 'fehler:veraltet'), ergebnisse)                    # die fälligen offenen Posten aendern sich durch den Storno
        self.assertEqual(ks.bestand_am(MietKautionBewegung.objects.get(pk=self.bewegung.pk).kaution), D('1000.00'))
        self.assertEqual(MietZahlung.objects.get(pk=self.z.pk).betrag_ausgezahlt, D('30.00') if ergebnisse[0] == 'ok' else D('0.00'))
        self.assertFalse(MietGuthabenAuszahlung.objects.filter(teile__zahlung__quelle='kaution').exists())

    def test_kautionszahlung_ist_nie_quelle_einer_auszahlung(self):
        kz = MietZahlung.objects.get(quelle='kaution')
        vor = gas.vorschau_auszahlung(self.pk, D('10.00'), date(2027, 4, 10), bank_sachkonto=self.bank, ohne_kontoumsatz_grund='Quittung liegt vor',
                                      zahlung_ids=[kz.pk], trotz_offener_posten=True)
        self.assertIn('zahlung_nicht_auszahlbar', [h['code'] for h in vor['hindernisse']])
