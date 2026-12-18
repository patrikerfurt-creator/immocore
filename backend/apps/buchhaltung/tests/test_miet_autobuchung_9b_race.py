"""Stufe 4f-9b: echte Parallelitaet (TransactionTestCase, Threads) der Auto-Buchung Mieterzahlungen.

* Lauf gegen Lauf: genau EINE Zahlung je Umsatz, kein Deadlock (der zweite Lauf ueberspringt das gesperrte Objekt)
* Klick gegen Lauf: genau eine Zahlung, kein Deadlock, Hauptbuch konsistent
* zwei Laeufe und ein Klick gleichzeitig
* Rueckgaengig (Storno + Sperre) gegen Lauf eines anderen Umsatzes: kein Deadlock, Sperre gesetzt
Mehrere Wiederholungen mit frischen Faellen decken verschiedene Verzahnungen ab.
"""
import threading
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.buchhaltung.models import (
    Buchung, Buchungsart, Kontoumsatz, MietAutobuchungEntscheid, MietZahlung,
)
from apps.buchhaltung.services import miet_autobuchung_service as svc
from apps.buchhaltung.services.ebanking_erkennungs_service import fuehre_erkennung_aus
from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an
from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
from apps.buchhaltung.tests.miet_autobuchung_hilfen import lege_scharf_protokoll
from apps.buchhaltung.tests.miet_basis import D, lege_objekt, lege_wj
from apps.konten.models import Konto
from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
from apps.objekte.models import Bankkonto, Einheit, Objekt
from apps.personen.models import Mietvertrag, Person

SERVICE = 'apps.buchhaltung.services.miet_sollstellung_service'
KI = 'apps.buchhaltung.services.ebanking_erkennungs_service._ki_vorschlag'
HEUTE = date(2027, 2, 12)
DATUM = date(2027, 2, 10)
IBANS = ['DE89370400440532013000', 'DE75512108001245126199', 'DE02120300000000202051', 'DE91100000000123456794',
         'DE44500105175407324931', 'DE12500105170648489890']


@override_settings(MIET_AUTOBUCHUNG_AKTIV=True, MIET_AUTOBUCHUNG_UST_AKTIV=False)
class AutobuchungRaceTest(TransactionTestCase):
    # Kein serialized_rollback (vgl. test_miet_kaution_race): Buchungsarten und System-User legt setUp selbst an.

    def setUp(self):
        for p in (mock.patch(f'{SERVICE}._heute', return_value=HEUTE), mock.patch(KI, return_value=None)):
            p.start()
            self.addCleanup(p.stop)
        erloes = {'015': '41500', '016': '41600'}
        for nr, kz in (('020', 'MIET-ZA'), ('015', 'MIETE'), ('016', 'NK'), ('098', 'STO')):
            Buchungsart.objects.update_or_create(nr=nr, defaults=dict(
                kuerzel=kz, bezeichnung=kz, einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
                umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, system_buchungsart=True, aktiv=True,
                erloeskonto_default_nr=erloes.get(nr, ''),
            ))
        User = get_user_model()
        self.user = User.objects.create_user('race9b', password='x')
        User.objects.get_or_create(username='immocore-autopilot', defaults=dict(is_active=True, password='!autopilot-no-login'))
        self.objekt = lege_objekt('990700')
        self.objekt.umsatzsteuer_pflichtig = False
        self.objekt.versteuerung = 'ist'
        self.objekt.save(update_fields=['umsatzsteuer_pflichtig', 'versteuerung'])
        self.wj = lege_wj(self.objekt)
        self.bank = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        self.bankkonto = Bankkonto.objects.create(objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Giro', iban='DE07501900000300275532')
        seit = timezone.now() - timedelta(days=1)
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_modus='scharf', miet_autobuchung_seit=seit)
        lege_scharf_protokoll(self.objekt, self.user, seit)
        self.objekt.refresh_from_db()
        self._n = 0

    def neuer_fall(self):
        """Neuer Mieter (eigene IBAN), Vertrag, Februar-Sollstellung (1200 brutto) und erkannter Umsatz."""
        self._n += 1
        einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr=str(self._n), einheit_typ='Gewerbe', lage='EG')
        mieter = Person.objects.create(person_typ='200', nachname=f'Mieter{self._n}', ibans=[IBANS[self._n]])
        mv = Mietvertrag.objects.create(
            einheit=einheit, mieter=mieter, beginn=date(2027, 1, 1), kaltmiete=D('1000.00'), nebenkosten_vorauszahlung=D('200.00'),
            umsatzsteuer_option=False,
        )
        personenkonto_fuer_mietvertrag_anlegen(mv)
        legt_miet_sollstellung_an(mv, date(2027, 2, 1), user=self.user)
        ku = Kontoumsatz.objects.create(
            objekt=self.objekt, bankkonto=self.bankkonto, sha256_hash=f'race-{self._n}', betrag=D('1200.00'), buchungsdatum=DATUM,
            auftraggeber_name='Zahler', auftraggeber_iban=IBANS[self._n], verwendungszweck='Miete', status='importiert',
        )
        fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.erkennungs_quelle), ('vorschlag', 'miet_iban'))
        return mv, ku

    def parallel(self, *funktionen):
        ergebnisse, barriere = [], threading.Barrier(len(funktionen))

        def huelle(funktion):
            try:
                barriere.wait(timeout=10)
                ergebnisse.append(('ok', funktion()))
            except ValidationError as exc:
                ergebnisse.append(('validierung', exc.messages[0]))
            except Exception as exc:                                         # pragma: no cover - Diagnose
                ergebnisse.append(('unerwartet', repr(exc)))
            finally:
                connection.close()

        threads = [threading.Thread(target=huelle, args=(f,)) for f in funktionen]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=90)
        self.assertFalse(any(t.is_alive() for t in threads), 'Deadlock/Haenger')
        self.assertFalse([e for e in ergebnisse if e[0] == 'unerwartet'], ergebnisse)
        return ergebnisse

    def lauf(self):
        return svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')

    def klick(self, mv, ku):
        def aktion():
            frisch = Kontoumsatz.objects.get(pk=ku.pk)
            return erfasse_miet_zahlung(
                mv.personenkonto, self.bank, frisch.betrag, frisch.buchungsdatum, self.user, buchungstext='Mietzahlung',
                kontoumsatz=frisch, quelle='ebanking',
            ).pk
        return aktion

    def assert_genau_eine_konsistente_zahlung(self, ku, mv):
        zahlungen = MietZahlung.objects.filter(kontoumsatz_id=ku.pk, status='aktiv')
        self.assertEqual(zahlungen.count(), 1)
        self.assertEqual(MietZahlung.objects.filter(personenkonto=mv.personenkonto).count(), 1)
        z = zahlungen.get()
        self.assertEqual((z.betrag, z.guthaben, z.personenkonto_id), (D('1200.00'), D('0.00'), mv.personenkonto.id))
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id), ('verbucht', z.buchung_id))
        self.assertEqual(Buchung.objects.filter(miet_zahlung=z, soll_konto__kontonummer='18000').count(), 1)         # genau EIN Bank-Kopf
        self.assertEqual(sum(b.betrag for b in Buchung.objects.filter(miet_zahlung=z, haben_konto__isnull=False)), D('1200.00'))
        return z

    def test_lauf_gegen_lauf_genau_eine_zahlung(self):
        for _ in range(3):
            mv, ku = self.neuer_fall()
            self.parallel(self.lauf, self.lauf)
            z = self.assert_genau_eine_konsistente_zahlung(ku, mv)
            e = MietAutobuchungEntscheid.objects.get(kontoumsatz_id=ku.pk)
            self.assertEqual((e.ergebnis, e.miet_zahlung_id), ('gebucht', z.pk))
            self.assertEqual(MietAutobuchungEntscheid.objects.filter(kontoumsatz_id=ku.pk).count(), 1)

    def test_drei_laeufe_gleichzeitig(self):
        mv, ku = self.neuer_fall()
        self.parallel(self.lauf, self.lauf, self.lauf)
        self.assert_genau_eine_konsistente_zahlung(ku, mv)

    def test_klick_gegen_lauf_genau_eine_zahlung(self):
        gewinner = set()
        for _ in range(4):
            mv, ku = self.neuer_fall()
            ergebnisse = self.parallel(self.klick(mv, ku), self.lauf)
            z = self.assert_genau_eine_konsistente_zahlung(ku, mv)
            gewinner.add('auto' if z.idempotenz_schluessel == svc.idempotenz_schluessel(ku) else 'klick')
            e = MietAutobuchungEntscheid.objects.filter(kontoumsatz_id=ku.pk).first()
            if z.idempotenz_schluessel == svc.idempotenz_schluessel(ku):
                self.assertEqual((e.ergebnis, e.miet_zahlung_id), ('gebucht', z.pk))
                self.assertEqual([r[0] for r in ergebnisse].count('validierung'), 1)           # der Klick scheitert sauber
            else:
                self.assertIsNone(e)                                                           # Klick war schneller: der Lauf schreibt nichts
        self.assertTrue(gewinner)                                                              # welcher gewinnt, ist Timing; beides ist korrekt

    def test_zwei_laeufe_und_ein_klick(self):
        mv, ku = self.neuer_fall()
        self.parallel(self.lauf, self.klick(mv, ku), self.lauf)
        self.assert_genau_eine_konsistente_zahlung(ku, mv)

    def test_viele_umsaetze_zwei_laeufe_je_umsatz_genau_eine_zahlung(self):
        faelle = [self.neuer_fall() for _ in range(4)]
        self.parallel(self.lauf, self.lauf)
        self.lauf()                                                         # ein ggf. wegen gesperrtem Objekt uebersprungener Rest
        for mv, ku in faelle:
            self.assert_genau_eine_konsistente_zahlung(ku, mv)

    def test_rueckgaengig_und_lauf_parallel_kein_deadlock_sperre_gesetzt(self):
        mv1, ku1 = self.neuer_fall()
        self.lauf()
        entscheid = MietAutobuchungEntscheid.objects.get(kontoumsatz_id=ku1.pk)
        self.assertEqual(entscheid.ergebnis, 'gebucht')
        mv2, ku2 = self.neuer_fall()

        def rueckgaengig():
            svc.mache_rueckgaengig(entscheid, 'Test', self.user)

        self.parallel(rueckgaengig, self.lauf)
        self.lauf()
        e1 = MietAutobuchungEntscheid.objects.get(kontoumsatz_id=ku1.pk)
        self.assertEqual((e1.ergebnis, e1.gesperrt), ('rueckgaengig', True))
        self.assertEqual(MietZahlung.objects.get(kontoumsatz_id=None, personenkonto=mv1.personenkonto).status, 'storniert')
        self.assertEqual(MietZahlung.objects.filter(kontoumsatz_id=ku1.pk).count(), 0)
        self.assert_genau_eine_konsistente_zahlung(ku2, mv2)
        self.lauf()
        self.assertEqual(MietZahlung.objects.filter(personenkonto=mv1.personenkonto).count(), 1)       # nie wieder gebucht
        self.assertEqual(Kontoumsatz.objects.get(pk=ku1.pk).status, 'vorschlag')

    def test_storno_per_klick_und_lauf_parallel_ueber_denselben_umsatz_nie_neu_gebucht(self):
        """Storno der Auto-Zahlung (andere Sperrreihenfolge: Personenkonto -> Kontoumsatz -> Zahlung) gegen einen weiteren Lauf auf dasselbe Objekt."""
        from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
        mv, ku = self.neuer_fall()
        self.lauf()
        zahlung = MietZahlung.objects.get(kontoumsatz_id=ku.pk)
        for _ in range(3):
            self.parallel(lambda: storniere_miet_zahlung(zahlung, 'x', self.user) if MietZahlung.objects.get(pk=zahlung.pk).status == 'aktiv' else None,
                          self.lauf)
        self.lauf()
        self.assertEqual(MietZahlung.objects.filter(personenkonto=mv.personenkonto).count(), 1)
        self.assertEqual(MietZahlung.objects.get(pk=zahlung.pk).status, 'storniert')
        self.assertTrue(MietAutobuchungEntscheid.objects.get(kontoumsatz_id=ku.pk).gesperrt)
