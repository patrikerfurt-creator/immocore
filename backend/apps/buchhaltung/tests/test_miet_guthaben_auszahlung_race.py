"""Stufe GA-2 (T20): echte Parallelitaet (TransactionTestCase, Threads) - Auszahlung gegen Auszahlung, Auszahlung gegen Zahlungs-Storno, Storno gegen Storno.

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

from apps.buchhaltung.models import Buchung, Buchungsart, Kontoumsatz, MietGuthabenAuszahlung, MietZahlung
from apps.buchhaltung.services import miet_guthaben_auszahlung_service as gas
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung, storniere_miet_zahlung
from apps.buchhaltung.tests.miet_basis import D, HEUTE, SERVICE, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_guthaben_auszahlung_hilfen import IBAN, freigabe_ga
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
        for nr, kz in (('019', 'GH-AUS'), ('020', 'MIET-ZA'), ('098', 'STO')):
            Buchungsart.objects.update_or_create(nr=nr, defaults=dict(
                kuerzel=kz, bezeichnung=kz, einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
                umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, system_buchungsart=True, aktiv=True,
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
