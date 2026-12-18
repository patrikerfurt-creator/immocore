"""Stufe 4f-8b: echte Parallelitaet (TransactionTestCase, Threads) — Bestand wird nie negativ.

* zwei parallele Rueckzahlungen, die zusammen den Bestand uebersteigen: genau eine gewinnt
* Rueckzahlung und Zinsgutschrift gleichzeitig: konsistent, Bestand = Summe der Bewegungen
(Verrechnung gegen Mietzahlung: siehe ``test_miet_kaution_8b_verrechnung.VerrechnungSperrreihenfolgeTest``.)
"""
import threading
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TransactionTestCase, override_settings

from apps.buchhaltung.models import Buchung, Buchungsart, MietKautionBewegung
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.tests.miet_basis import D, HEUTE, SERVICE, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_kaution_hilfen import lege_kautionskonten
from apps.konten.models import Konto
from apps.objekte.models import Einheit
from apps.personen.models import Mietvertrag, Person


@override_settings(MIET_KAUTION_AKTIV=True)
class ParalleleRueckzahlungenTest(TransactionTestCase):

    def setUp(self):
        p = mock.patch(f'{SERVICE}._heute', return_value=HEUTE)
        p.start()
        self.addCleanup(p.stop)
        for nr, kz in (('048', 'KAUT-EIN'), ('049', 'KAUT-ZIN'), ('057', 'KAUT-RZ'), ('098', 'STO')):
            Buchungsart.objects.update_or_create(nr=nr, defaults=dict(
                kuerzel=kz, bezeichnung=kz, einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
                umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, system_buchungsart=True, aktiv=True,
            ))
        self.user = get_user_model().objects.create_user('race8b', password='x')
        self.objekt = lege_objekt('990497')
        self.wj = lege_wj(self.objekt)
        self.bank = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        lege_kautionskonten(self.wj)
        einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr='1', einheit_typ='Gewerbe', lage='EG')
        mieter = Person.objects.create(person_typ='200', nachname='Race8b')
        mv = Mietvertrag.objects.create(
            einheit=einheit, mieter=mieter, beginn=date(2027, 1, 1), kaltmiete=D('1000.00'),
            nebenkosten_vorauszahlung=D('0.00'), umsatzsteuer_option=False,
        )
        self.kaution = ks.lege_kaution_an(
            mv, self.user, soll_betrag=D('2000.00'), raten=None, anlage_bank_sachkonto=Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='18100'),
        )
        ks.erfasse_eingang(self.kaution, D('2000.00'), date(2027, 2, 1), self.user, bank_sachkonto=self.bank, ohne_kontoumsatz_grund='bar')

    def laufe_parallel(self, *funktionen):
        ergebnisse, barriere = [], threading.Barrier(len(funktionen))

        def huelle(funktion):
            try:
                barriere.wait(timeout=10)
                funktion()
                ergebnisse.append('ok')
            except ValidationError as exc:
                ergebnisse.append(f'fehler: {exc.messages[0]}')
            except Exception as exc:                                   # pragma: no cover - Diagnose
                ergebnisse.append(f'unerwartet: {exc!r}')
            finally:
                connection.close()

        threads = [threading.Thread(target=huelle, args=(f,)) for f in funktionen]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertFalse(any(t.is_alive() for t in threads), 'Deadlock/Haenger')
        return ergebnisse

    def rueckzahlung(self, betrag):
        return lambda: ks.erfasse_rueckzahlung(
            self.kaution, D(betrag), date(2027, 6, 1), self.user, bank_sachkonto=self.bank, ohne_kontoumsatz_grund='Ueberweisung',
        )

    def test_zwei_parallele_rueckzahlungen_ueber_bestand_genau_eine_gewinnt(self):
        ergebnisse = self.laufe_parallel(self.rueckzahlung('1500.00'), self.rueckzahlung('1500.00'))
        self.assertEqual(sorted(e[:2] for e in ergebnisse), ['fe', 'ok'], ergebnisse)
        self.assertTrue(any('übersteigt den Kautionsbestand' in e or 'negativ' in e for e in ergebnisse), ergebnisse)
        self.assertEqual(ks.bestand_am(self.kaution), D('500.00'))
        self.assertEqual(MietKautionBewegung.objects.filter(typ='rueckzahlung').count(), 1)
        self.assertEqual(ks.abstimmung_miet_kautionen(self.objekt)['k1']['status'], 'ok')

    def test_zwei_parallele_rueckzahlungen_die_zusammen_passen_beide_erfolgreich(self):
        ergebnisse = self.laufe_parallel(self.rueckzahlung('1000.00'), self.rueckzahlung('1000.00'))
        self.assertEqual(ergebnisse, ['ok', 'ok'], ergebnisse)
        self.assertEqual(ks.bestand_am(self.kaution), D('0.00'))
        self.assertEqual(Buchung.objects.filter(miet_kaution_bewegung__typ='rueckzahlung').count(), 2)

    def test_rueckzahlung_und_zins_gleichzeitig_konsistent(self):
        zins = lambda: ks.erfasse_zins(                                                   # noqa: E731
            self.kaution, D('10.00'), date(2027, 6, 1), self.user, bank_sachkonto=self.bank, ohne_kontoumsatz_grund='Zins',
        )
        ergebnisse = self.laufe_parallel(self.rueckzahlung('2000.00'), zins)
        bestand = ks.bestand_am(self.kaution)
        self.assertGreaterEqual(bestand, 0)
        summe = sum(b.betrag for b in MietKautionBewegung.objects.filter(kaution=self.kaution))
        self.assertEqual(bestand, summe)
        self.assertEqual(ks.abstimmung_miet_kautionen(self.objekt)['k1']['status'], 'ok')
