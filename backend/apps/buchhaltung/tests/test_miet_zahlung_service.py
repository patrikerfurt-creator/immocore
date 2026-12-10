"""Stufe 4a-2: Service der Miet-Zahlung — Erfassung, Tilgung, Ist-/Soll-Buchungen, Guthaben, Jahreswechsel.

Pflichttests T1-T6, T9, T11 aus dem Design (exakte Betraege), dazu Fehlerfaelle, Reihenfolge und
Eigenschaftstest T5. Storno/Aufheben/Verrechnung: ``test_miet_zahlung_storno.py``.
"""
import importlib
import random
import re
from datetime import date
from decimal import Decimal
from unittest import mock
from uuid import uuid4

from django.apps import apps as django_apps
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext

from apps.buchhaltung.models import (
    Buchung, Buchungsart, MietSollstellung, MietZahlung, MietZahlungZuordnung,
)
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.services.miet_zahlung_service import (
    KontoFehltImWirtschaftsjahr, KontoumsatzBereitsVerbucht, SollstellungNichtZuordenbar,
    berechne_zuordnungsteile, erfasse_miet_zahlung,
)
from apps.buchhaltung.tests.miet_basis import D, SERVICE, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import (
    FEB, MAERZ, Z1, Z2, Z3, IstBasis, SteuerfreiIstBasis, ZahlungsBasis,
)
from apps.konten.models import Konto
from apps.objekte.models import Objekt

MIG = importlib.import_module('apps.buchhaltung.migrations.0066_seed_tilgungs_prioritaet_miete')


# ---------------------------------------------------------------------------
# T1 / T1b / T2: Ist pflichtig
# ---------------------------------------------------------------------------

class IstPflichtigTest(IstBasis):

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()

    def test_t1_teilzahlungen_500_500_428_exakte_betraege(self):
        z1 = self.zahle('500.00', Z1)
        # Z1: 016 voll (Restregel) 200,00/38,00, 015 Teil 262,00 -> USt 41,83 / netto 220,17
        self.assertEqual(self.je_ba(z1), {
            '016': (D('238.00'), D('200.00'), D('38.00')),
            '015': (D('262.00'), D('220.17'), D('41.83')),
        })
        z2 = self.zahle('500.00', Z2)
        self.assertEqual(self.je_ba(z2), {'015': (D('500.00'), D('420.17'), D('79.83'))})
        z3 = self.zahle('428.00', Z3)
        self.assertEqual(self.je_ba(z3), {'015': (D('428.00'), D('359.66'), D('68.34'))})

        # Summen im Hauptbuch
        self.assertEqual(self.konto_saldo('41500'), D('1000.00'))
        self.assertEqual(self.konto_saldo('41600'), D('200.00'))
        self.assertEqual(self.konto_saldo('1776'), D('228.00'))     # 190,00 + 38,00
        self.assertEqual(-self.konto_saldo('18000'), D('1428.00'))  # Bank im Soll
        self.assertEqual(self.pk_saldo(), D('0.00'))

        ss = self.ss_neu(self.ss)
        self.assertEqual((ss.ist_betrag, ss.status, ss.status_cached), (D('1428.00'), 'ausgeglichen', 'ausgeglichen'))
        for z in (z1, z2, z3):
            z.refresh_from_db()
            self.assertEqual((z.betrag_zugeordnet, z.guthaben), (z.betrag, D('0.00')))

    def test_t1_teilbuchungen_der_ersten_zahlung(self):
        z1 = self.zahle('500.00', Z1)
        teile = list(Buchung.objects.filter(miet_zahlung=z1, parent_buchung=z1.buchung))
        werte = sorted(
            (b.buchungsart.nr, b.haben_konto.kontonummer, b.betrag) for b in teile
        )
        self.assertEqual(werte, [
            ('015', '1776', D('41.83')), ('015', '41500', D('220.17')),
            ('016', '1776', D('38.00')), ('016', '41600', D('200.00')),
        ])
        for b in teile:
            self.assertIsNone(b.soll_konto)
            self.assertEqual((b.personenkonto_id, b.status, b.buchungsdatum), (self.mv.personenkonto.id, 'festgeschrieben', Z1))
            self.assertIsNone(b.miet_sollstellung_id)              # N2
            self.assertEqual((b.steuer_kz, b.ust_satz), ('ust_pflichtig', D('19.00')))
            self.assertEqual(b.belegnr, z1.buchung.belegnr)

    def test_kopfbuchung_struktur(self):
        z = self.zahle('500.00', Z1, buchungstext='Miete Februar')
        k = z.buchung
        self.assertEqual((k.soll_konto.kontonummer, k.haben_konto, k.personenkonto_id, k.betrag),
                         ('18000', None, self.mv.personenkonto.id, D('500.00')))
        self.assertEqual((k.buchungsart.nr, k.status, k.buchungsdatum, k.miet_zahlung_id),
                         ('020', 'festgeschrieben', Z1, z.id))
        self.assertIsNone(k.miet_sollstellung_id)
        self.assertIsNone(k.parent_buchung_id)
        self.assertEqual(k.belegnr, 'MZ-2027-000001')
        self.assertEqual(k.buchungstext, 'Miete Februar')
        self.assertEqual((z.status, z.quelle, z.zahlungsdatum, z.objekt_id, z.mietvertrag_id),
                         ('aktiv', 'manuell', Z1, self.objekt.id, self.mv.id))
        z2 = self.zahle('10.00', Z2)
        self.assertEqual(z2.buchung.belegnr, 'MZ-2027-000002')

    def test_zuordnung_traegt_buchungsverweise_und_caches(self):
        z = self.zahle('500.00', Z1)
        for zu in self.zuordnungen(z):
            self.assertEqual(zu.tilgungsstufe, 'hauptforderung')
            self.assertEqual(zu.betrag, zu.netto_teil + zu.ust_teil)
            self.assertEqual(zu.buchung_netto.betrag, zu.netto_teil)
            self.assertEqual(zu.buchung_netto.haben_konto.kontonummer, '41600' if zu.position.ba.nr == '016' else '41500')
            self.assertEqual(zu.buchung_ust.betrag, zu.ust_teil)
            self.assertEqual(zu.buchung_ust.haben_konto.kontonummer, '1776')
            self.assertIsNone(zu.verrechnet_am)
            zu.position.refresh_from_db()
            self.assertEqual(zu.position.ist_betrag_split, zu.betrag)
        ss = self.ss_neu(self.ss)
        self.assertEqual((ss.ist_betrag, ss.status, ss.status_cached), (D('500.00'), 'teilbezahlt', 'teilbezahlt'))
        z.refresh_from_db()
        self.assertEqual((z.betrag_zugeordnet, z.guthaben), (D('500.00'), D('0.00')))

    def test_t1b_tilgungsprioritaet_015_vor_016(self):
        Buchungsart.objects.filter(nr='015').update(tilgungs_prioritaet=5)
        z1, z2, z3 = self.zahle('500.00', Z1), self.zahle('500.00', Z2), self.zahle('428.00', Z3)
        self.assertEqual(self.je_ba(z1), {'015': (D('500.00'), D('420.17'), D('79.83'))})
        self.assertEqual(self.je_ba(z2), {'015': (D('500.00'), D('420.17'), D('79.83'))})
        self.assertEqual(self.je_ba(z3), {
            '015': (D('190.00'), D('159.66'), D('30.34')),
            '016': (D('238.00'), D('200.00'), D('38.00')),
        })
        self.assertEqual(self.konto_saldo('41500'), D('1000.00'))
        self.assertEqual(self.konto_saldo('41600'), D('200.00'))
        self.assertEqual(self.konto_saldo('1776'), D('228.00'))
        self.assertEqual(self.pk_saldo(), D('0.00'))

    def test_fallback_ohne_prioritaet_ist_016_vor_015(self):
        Buchungsart.objects.filter(nr__in=['015', '016']).update(tilgungs_prioritaet=None)
        z1 = self.zahle('238.00', Z1)
        self.assertEqual(self.je_ba(z1), {'016': (D('238.00'), D('200.00'), D('38.00'))})

    def test_t2_vollzahlung_1428_vier_teilbuchungen(self):
        z = self.zahle('1428.00', Z1)
        teile = Buchung.objects.filter(miet_zahlung=z, parent_buchung=z.buchung)
        self.assertEqual(teile.count(), 4)
        self.assertEqual(
            sorted((b.haben_konto.kontonummer, b.betrag) for b in teile),
            sorted([('41500', D('1000.00')), ('1776', D('190.00')), ('41600', D('200.00')), ('1776', D('38.00'))]),
        )
        self.assertEqual({(b.ust_satz, b.steuer_kz) for b in teile}, {(D('19.00'), 'ust_pflichtig')})
        self.assertEqual(self.pk_saldo(), D('0.00'))
        self.assertEqual(self.ss_neu(self.ss).status, 'ausgeglichen')

    def test_teilbuchung_mit_betrag_null_wird_nicht_angelegt(self):
        """Eine Zuordnung, deren USt-Anteil 0,00 ist, erzeugt keine USt-Buchung."""
        z = self.zahle('0.01', Z1)
        teile = Buchung.objects.filter(miet_zahlung=z, parent_buchung=z.buchung)
        self.assertEqual([(b.haben_konto.kontonummer, b.betrag) for b in teile], [('41600', D('0.01'))])
        zu, = self.zuordnungen(z)
        self.assertEqual((zu.netto_teil, zu.ust_teil, zu.buchung_ust), (D('0.01'), D('0.00'), None))


class IstSteuerfreiTest(SteuerfreiIstBasis):

    def test_t4_teilzahlung_700_auf_1200(self):
        ss = self.sollstellung()
        self.assertEqual((ss.summe_brutto, ss.buchungsmethode), (D('1200.00'), 'ist'))
        z = self.zahle('700.00', Z1)
        self.assertEqual(self.je_ba(z), {
            '016': (D('200.00'), D('200.00'), D('0.00')),
            '015': (D('500.00'), D('500.00'), D('0.00')),
        })
        self.assertEqual(self.konto_saldo('41600'), D('200.00'))
        self.assertEqual(self.konto_saldo('41500'), D('500.00'))
        self.assertEqual(self.konto_saldo('1776'), D('0'))
        teile = Buchung.objects.filter(miet_zahlung=z, parent_buchung=z.buchung)
        self.assertEqual(teile.count(), 2)
        self.assertEqual({(b.steuer_kz, b.ust_satz) for b in teile}, {('ust_frei_4_12', None)})
        ss = self.ss_neu(ss)
        self.assertEqual((ss.ist_betrag, ss.status), (D('700.00'), 'teilbezahlt'))
        self.assertEqual(ss.summe_brutto - ss.ist_betrag, D('500.00'))      # Rest 500 offen
        self.assertEqual(self.pk_saldo(), D('0.00'))


# ---------------------------------------------------------------------------
# T3: Soll-Methode
# ---------------------------------------------------------------------------

class SollMethodeTest(ZahlungsBasis):

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()
        self.erloese_vorher = list(Buchung.objects.filter(miet_sollstellung=self.ss).values_list('id', flat=True))

    def test_t3_vollzahlung_genau_eine_buchung_bank_an_pk(self):
        vorher = Buchung.objects.count()
        z = self.zahle('1428.00', Z1)
        self.assertEqual(Buchung.objects.count(), vorher + 1)
        k = z.buchung
        self.assertEqual((k.soll_konto.kontonummer, k.haben_konto, k.buchungsart.nr, k.betrag), ('18000', None, '020', D('1428.00')))
        self.assertFalse(Buchung.objects.filter(miet_zahlung=z, parent_buchung__isnull=False).exists())
        # Stufe-3-Erloese unveraendert
        self.assertEqual(
            list(Buchung.objects.filter(miet_sollstellung=self.ss).values_list('id', flat=True)),
            self.erloese_vorher,
        )
        self.assertEqual(self.konto_saldo('41500'), D('1000.00'))     # nur aus der Sollstellung
        self.assertEqual(self.konto_saldo('1776'), D('228.00'))
        self.assertEqual(self.pk_saldo(), D('0.00'))
        # Nebenbuch ausgeglichen; netto/ust trotzdem gerechnet und gespeichert
        self.assertEqual(self.je_ba(z), {
            '016': (D('238.00'), D('200.00'), D('38.00')),
            '015': (D('1190.00'), D('1000.00'), D('190.00')),
        })
        ss = self.ss_neu(self.ss)
        self.assertEqual((ss.ist_betrag, ss.status), (D('1428.00'), 'ausgeglichen'))
        for zu in self.zuordnungen(z):
            self.assertIsNone(zu.buchung_netto)
            self.assertIsNone(zu.buchung_ust)

    def test_teilzahlung_nur_nebenbuch_status_teilbezahlt(self):
        vorher = Buchung.objects.count()
        z = self.zahle('500.00', Z1)
        self.assertEqual(Buchung.objects.count(), vorher + 1)
        self.assertEqual(self.je_ba(z), {
            '016': (D('238.00'), D('200.00'), D('38.00')),
            '015': (D('262.00'), D('220.17'), D('41.83')),
        })
        ss = self.ss_neu(self.ss)
        self.assertEqual((ss.ist_betrag, ss.status), (D('500.00'), 'teilbezahlt'))
        self.assertEqual(self.pk_saldo(), D('-928.00'))       # Soll 1428 aus Sollstellung, Haben 500


# ---------------------------------------------------------------------------
# T6: Ueberzahlung / Guthaben
# ---------------------------------------------------------------------------

class UeberzahlungTest(ZahlungsBasis):

    def test_t6_soll_ueberzahlung_1500(self):
        ss = self.sollstellung()
        vorher = Buchung.objects.count()
        z = self.zahle('1500.00', Z1)
        self.assertEqual(Buchung.objects.count(), vorher + 1)
        self.assertEqual(z.buchung.betrag, D('1500.00'))
        z.refresh_from_db()
        self.assertEqual((z.betrag_zugeordnet, z.guthaben), (D('1428.00'), D('72.00')))
        self.assertEqual(self.pk_saldo(), D('72.00'))           # Guthaben = Haben-Saldo des Personenkontos
        ss = self.ss_neu(ss)
        self.assertEqual((ss.ist_betrag, ss.status), (D('1428.00'), 'ausgeglichen'))   # nie ueberzahlt

    def test_t6_ist_ueberzahlung_1500(self):
        self.objekt.versteuerung = 'ist'
        self.objekt.save()
        self.sollstellung()
        z = self.zahle('1500.00', Z1)
        self.assertEqual(-self.konto_saldo('18000'), D('1500.00'))
        self.assertEqual(self.konto_saldo('41500'), D('1000.00'))
        self.assertEqual(self.konto_saldo('41600'), D('200.00'))
        self.assertEqual(self.konto_saldo('1776'), D('228.00'))       # keine USt auf das Guthaben
        self.assertEqual(self.pk_saldo(), D('72.00'))
        z.refresh_from_db()
        self.assertEqual(z.guthaben, D('72.00'))
        self.assertEqual(Buchung.objects.filter(miet_zahlung=z, parent_buchung=z.buchung).count(), 4)

    def test_zahlung_ohne_offene_sollstellung_ist_100_prozent_guthaben_nie_ba_900(self):
        for methode in ('soll', 'ist'):
            Objekt.objects.filter(pk=self.objekt.pk).update(versteuerung=methode)
            vorher = Buchung.objects.count()
            z = self.zahle('500.00', date(2027, 1, 5))
            self.assertEqual(Buchung.objects.count() - vorher, 1, methode)
            z.refresh_from_db()
            self.assertEqual((z.betrag_zugeordnet, z.guthaben), (D('0.00'), D('500.00')), methode)
            self.assertEqual(self.zuordnungen(z), [])
            self.assertEqual(z.buchung.buchungsart.nr, '020')
        self.assertFalse(Buchung.objects.filter(buchungsart__nr='900').exists())
        self.assertEqual(self.konto_saldo('1776'), D('0'))
        self.assertEqual(self.pk_saldo(), D('1000.00'))

    def test_ohne_sollstellung_ist_methode_keine_ust_keine_erloese(self):
        self.objekt.versteuerung = 'ist'
        self.objekt.save()
        z = self.zahle('500.00', Z1)
        self.assertEqual(Buchung.objects.filter(miet_zahlung=z).count(), 1)
        self.assertEqual(self.pk_saldo(), D('500.00'))
        self.assertEqual(self.konto_saldo('41500'), D('0'))
        self.assertEqual(self.konto_saldo('1776'), D('0'))


# ---------------------------------------------------------------------------
# Zielmenge und Reihenfolge
# ---------------------------------------------------------------------------

class ZielmengeTest(ZahlungsBasis):

    def test_aelteste_sollstellung_zuerst(self):
        jan = self.sollstellung(date(2027, 1, 1))
        feb = self.sollstellung(FEB)
        z = self.zahle('1528.00', date(2027, 2, 5))
        jan, feb = self.ss_neu(jan), self.ss_neu(feb)
        self.assertEqual((jan.ist_betrag, jan.status), (D('1428.00'), 'ausgeglichen'))
        self.assertEqual((feb.ist_betrag, feb.status), (D('100.00'), 'teilbezahlt'))
        z.refresh_from_db()
        self.assertEqual(z.guthaben, D('0.00'))

    def test_explizite_auswahl_geht_vor(self):
        jan = self.sollstellung(date(2027, 1, 1))
        feb = self.sollstellung(FEB)
        z = self.zahle('2000.00', date(2027, 2, 5), sollstellungs_ids=[feb.id])
        jan, feb = self.ss_neu(jan), self.ss_neu(feb)
        self.assertEqual((jan.ist_betrag, feb.ist_betrag), (D('0.00'), D('1428.00')))
        z.refresh_from_db()
        self.assertEqual(z.guthaben, D('572.00'))     # Rest bleibt Guthaben, wird nicht automatisch auf Januar gelegt

    def test_explizite_auswahl_als_strings(self):
        feb = self.sollstellung(FEB)
        z = self.zahle('100.00', Z1, sollstellungs_ids=[str(feb.id)])
        self.assertEqual(self.ss_neu(feb).ist_betrag, D('100.00'))
        self.assertEqual(z.betrag_zugeordnet, D('100.00'))

    def test_stornierte_sollstellung_nicht_auswaehlbar(self):
        feb = self.sollstellung(FEB)
        storniere_miet_sollstellung(feb, self.user, 'x')
        with self.assertRaises(SollstellungNichtZuordenbar) as ctx:
            self.zahle('100.00', Z1, sollstellungs_ids=[feb.id])
        self.assertIn('storniert', ctx.exception.messages[0])
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_stornierte_wird_bei_automatik_uebergangen(self):
        feb = self.sollstellung(FEB)
        storniere_miet_sollstellung(feb, self.user, 'x')
        maerz = self.sollstellung(MAERZ)
        z = self.zahle('100.00', date(2027, 3, 5))
        self.assertEqual(self.zuordnungen(z)[0].sollstellung_id, maerz.id)
        self.assertEqual(MietSollstellung.objects.get(pk=feb.pk).ist_betrag, D('0'))

    def test_fremde_sollstellung_abgelehnt(self):
        feb = self.sollstellung(FEB)
        anderer = self.neuer_vertrag()
        fremd = self.sollstellung(FEB, mv=anderer)
        with self.assertRaises(SollstellungNichtZuordenbar) as ctx:
            self.zahle('100.00', Z1, sollstellungs_ids=[feb.id, fremd.id])
        self.assertIn('nicht zu diesem Mietvertrag', ctx.exception.messages[0])
        self.assertEqual(MietZahlung.objects.count(), 0)
        self.assertEqual(Buchung.objects.filter(buchungsart__nr='020').count(), 0)

    def test_unbekannte_und_ungueltige_ids(self):
        with self.assertRaises(SollstellungNichtZuordenbar):
            self.zahle('100.00', Z1, sollstellungs_ids=[uuid4()])
        with self.assertRaises(ValidationError):
            self.zahle('100.00', Z1, sollstellungs_ids=['keine-uuid'])

    def test_bereits_bezahlte_explizit_gewaehlte_abgelehnt(self):
        feb = self.sollstellung(FEB)
        self.zahle('1428.00', Z1)
        with self.assertRaises(SollstellungNichtZuordenbar) as ctx:
            self.zahle('10.00', Z2, sollstellungs_ids=[feb.id])
        self.assertIn('vollständig bezahlt', ctx.exception.messages[0])

    def test_zweite_zahlung_ueberzahlt_die_sollstellung_nicht(self):
        feb = self.sollstellung(FEB)
        self.zahle('1428.00', Z1)
        z2 = self.zahle('1428.00', Z2)
        z2.refresh_from_db()
        self.assertEqual((z2.betrag_zugeordnet, z2.guthaben), (D('0.00'), D('1428.00')))
        self.assertEqual(self.ss_neu(feb).ist_betrag, D('1428.00'))

    def test_faellige_vor_nicht_faelligen(self):
        feb = self.sollstellung(FEB)
        maerz = self.sollstellung(MAERZ)
        z = self.zahle('1500.00', date(2027, 2, 10))
        self.assertEqual(self.ss_neu(feb).status, 'ausgeglichen')
        self.assertEqual(self.ss_neu(maerz).ist_betrag, D('72.00'))
        self.assertGreater(maerz.faellig_am, date(2027, 2, 10))
        self.assertEqual({zu.sollstellung_id for zu in self.zuordnungen(z)}, {feb.id, maerz.id})


# ---------------------------------------------------------------------------
# Voraussetzungen / Fehler
# ---------------------------------------------------------------------------

class FehlerTest(ZahlungsBasis):

    def setUp(self):
        super().setUp()
        self.sollstellung()

    def nichts_geschrieben(self, vorher_buchungen):
        self.assertEqual(MietZahlung.objects.count(), 0)
        self.assertEqual(MietZahlungZuordnung.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), vorher_buchungen)

    def test_float_betrag_typeerror(self):
        with self.assertRaises(TypeError):
            erfasse_miet_zahlung(self.mv.personenkonto, self.bank_konto, 100.0, Z1, self.user)

    def test_betrag_null_negativ_oder_zu_viele_nachkommastellen(self):
        vorher = Buchung.objects.count()
        for betrag in ('0.00', '-5.00', '10.005'):
            with self.assertRaises(ValidationError):
                erfasse_miet_zahlung(self.mv.personenkonto, self.bank_konto, D(betrag), Z1, self.user)
        self.nichts_geschrieben(vorher)

    def test_kein_mieterkonto(self):
        from apps.objekte.models import Einheit
        from apps.personen.models import EigentumsVerhaeltnis, Person
        ev = EigentumsVerhaeltnis.objects.create(
            einheit=Einheit.objects.create(objekt=self.objekt, einheit_nr='EV9', einheit_typ='Gewerbe', lage='OG'),
            person=Person.objects.create(person_typ='100', nachname='Eigentuemer'), beginn=date(2024, 1, 1),
        )
        vorher = Buchung.objects.count()
        with self.assertRaises(ValidationError) as ctx:
            erfasse_miet_zahlung(ev.personenkonto, self.bank_konto, D('10.00'), Z1, self.user)
        self.assertIn('Mieterkonten', ctx.exception.messages[0])
        self.nichts_geschrieben(vorher)

    def test_wirtschaftsjahr_fehlt_oder_abgeschlossen(self):
        vorher = Buchung.objects.count()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle('10.00', date(2030, 1, 5))
        self.assertIn('kein Wirtschaftsjahr 2030', ctx.exception.messages[0])
        self.wj.status = 'abgeschlossen'
        self.wj.save()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle('10.00', Z1)
        self.assertIn('abgeschlossen', ctx.exception.messages[0])
        self.nichts_geschrieben(vorher)

    def test_bank_konto_fremdes_objekt(self):
        anderes = lege_objekt('990499')
        wj = lege_wj(anderes)
        fremd = Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank')
        with self.assertRaises(ValidationError):
            self.zahle('10.00', Z1, bank=fremd)

    def test_unbekannte_quelle(self):
        with self.assertRaises(ValidationError):
            self.zahle('10.00', Z1, quelle='bar')

    def test_ohne_user(self):
        with self.assertRaises(ValidationError):
            erfasse_miet_zahlung(self.mv.personenkonto, self.bank_konto, D('10.00'), Z1, None)


# ---------------------------------------------------------------------------
# T9: Idempotenz / Kontoumsatz / Sperrreihenfolge
# ---------------------------------------------------------------------------

class IdempotenzTest(ZahlungsBasis):

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()

    def test_t9_gleicher_kontoumsatz_zweimal(self):
        ku = self.neuer_kontoumsatz('1428.00', Z1)
        z = self.zahle('1428.00', Z1, kontoumsatz=ku, quelle='ebanking')
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id, ku.verbucht_von_id), ('verbucht', z.buchung_id, self.user.id))
        self.assertIsNotNone(ku.verbucht_am)
        self.assertEqual(z.kontoumsatz_id, ku.id)
        with self.assertRaises(KontoumsatzBereitsVerbucht):
            self.zahle('1428.00', Z1, kontoumsatz=ku, quelle='ebanking')
        self.assertEqual(MietZahlung.objects.count(), 1)
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('1428.00'))

    def test_kontoumsatz_status_nicht_offen(self):
        for status in ('verbucht', 'storniert', 'ignoriert'):
            ku = self.neuer_kontoumsatz('100.00', Z1)
            ku.status = status
            ku.save()
            with self.assertRaises(KontoumsatzBereitsVerbucht):
                self.zahle('100.00', Z1, kontoumsatz=ku)
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_kontoumsatz_betrag_richtung_objekt(self):
        ku = self.neuer_kontoumsatz('100.00', Z1)
        with self.assertRaises(ValidationError) as ctx:
            self.zahle('99.00', Z1, kontoumsatz=ku)
        self.assertIn('weicht', ctx.exception.messages[0])
        ausgang = self.neuer_kontoumsatz('-100.00', Z1)
        with self.assertRaises(ValidationError):
            self.zahle('100.00', Z1, kontoumsatz=ausgang)
        anderes = lege_objekt('990498')
        ku.objekt = anderes
        ku.save()
        with self.assertRaises(ValidationError):
            self.zahle('100.00', Z1, kontoumsatz=ku)
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_gleicher_idempotenzschluessel_keine_dublette(self):
        schluessel = uuid4()
        z1 = self.zahle('500.00', Z1, idempotenz_schluessel=schluessel)
        buchungen = Buchung.objects.count()
        z2 = self.zahle('500.00', Z1, idempotenz_schluessel=str(schluessel))
        self.assertEqual(z2.id, z1.id)
        self.assertEqual(MietZahlung.objects.count(), 1)
        self.assertEqual(Buchung.objects.count(), buchungen)
        self.assertEqual(self.ss_neu(self.ss).ist_betrag, D('500.00'))

    def test_idempotenzschluessel_eines_anderen_mieterkontos(self):
        schluessel = uuid4()
        self.zahle('500.00', Z1, idempotenz_schluessel=schluessel)
        anderer = self.neuer_vertrag()
        with self.assertRaises(ValidationError):
            self.zahle('500.00', Z1, mv=anderer, idempotenz_schluessel=schluessel)
        self.assertEqual(MietZahlung.objects.count(), 1)

    def test_ungueltiger_idempotenzschluessel(self):
        with self.assertRaises(ValidationError):
            self.zahle('500.00', Z1, idempotenz_schluessel='kein-uuid')

    def test_constraints_halten_die_sollstellung_vor_ueberzahlung(self):
        """Auch ohne Service: ist_betrag > summe_brutto und betrag_zugeordnet > betrag sind per Constraint unmoeglich."""
        z = self.zahle('1428.00', Z1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietSollstellung.objects.filter(pk=self.ss.pk).update(ist_betrag=D('1428.01'))
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietZahlung.objects.filter(pk=z.pk).update(betrag_zugeordnet=D('1428.01'))

    def test_sperrreihenfolge_personenkonto_kontoumsatz_sollstellung_positionen(self):
        ku = self.neuer_kontoumsatz('1428.00', Z1)
        with CaptureQueriesContext(connection) as ctx:
            self.zahle('1428.00', Z1, kontoumsatz=ku)
        gesperrt = []
        for q in ctx.captured_queries:
            if 'FOR UPDATE' in q['sql']:
                tabelle = re.search(r'FROM "(\w+)"', q['sql']).group(1)
                if tabelle not in gesperrt:
                    gesperrt.append(tabelle)
        reihenfolge = [t for t in gesperrt if t != 'objekte_objekt']      # Objekt: Belegnummernkreis
        self.assertEqual(reihenfolge, [
            'konten_personenkonto', 'buchhaltung_kontoumsatz', 'buchhaltung_mietsollstellung',
            'buchhaltung_mietsollstellungposition',
        ])

    def test_sperrreihenfolge_beim_storno(self):
        from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
        ku = self.neuer_kontoumsatz('1428.00', Z1)
        z = self.zahle('1428.00', Z1, kontoumsatz=ku)
        with CaptureQueriesContext(connection) as ctx:
            storniere_miet_zahlung(z, 'Test', self.user)
        gesperrt = []
        for q in ctx.captured_queries:
            if 'FOR UPDATE' in q['sql']:
                tabelle = re.search(r'FROM "(\w+)"', q['sql']).group(1)
                if tabelle not in gesperrt:
                    gesperrt.append(tabelle)
        self.assertEqual(gesperrt, [
            'konten_personenkonto', 'buchhaltung_kontoumsatz', 'buchhaltung_mietzahlung',
            'buchhaltung_mietsollstellung', 'buchhaltung_mietsollstellungposition',
        ])


# ---------------------------------------------------------------------------
# T11: Jahreswechsel
# ---------------------------------------------------------------------------

class JahreswechselTest(IstBasis):

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung(date(2027, 12, 1))

    def wj_2028(self, mit_41500=True):
        wj = lege_wj(self.objekt, 2028, mit_konten=False)
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='41600', kontoname='NK')
        Konto.objects.create(wirtschaftsjahr=wj, kontonummer='1776', kontoname='USt')
        if mit_41500:
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer='41500', kontoname='Miete')
        return wj

    def test_t11_zahlung_im_folgejahr_bucht_im_wj_des_zahlungsdatums(self):
        wj28 = self.wj_2028()
        z = self.zahle('1428.00', date(2028, 1, 5))
        for b in Buchung.objects.filter(miet_zahlung=z):
            self.assertEqual(b.wirtschaftsjahr_id, wj28.id)
            for konto in (b.soll_konto, b.haben_konto):
                if konto is not None:
                    self.assertEqual(konto.wirtschaftsjahr_id, wj28.id, konto)
        self.assertEqual(self.konto_saldo('41500', wj28), D('1000.00'))
        self.assertEqual(self.konto_saldo('41500', self.wj), D('0'))
        self.assertEqual(self.konto_saldo('1776', wj28), D('228.00'))
        self.assertEqual(self.pk_saldo(), D('0.00'))

    def test_t11_fehlendes_41500_im_zahljahr_harter_fehler(self):
        self.wj_2028(mit_41500=False)
        vorher = Buchung.objects.count()
        with self.assertRaises(KontoFehltImWirtschaftsjahr) as ctx:
            self.zahle('1428.00', date(2028, 1, 5))
        self.assertIn('41500', ctx.exception.messages[0])
        self.assertIn('2028', ctx.exception.messages[0])
        self.assertEqual(MietZahlung.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), vorher)
        ss = self.ss_neu(self.ss)
        self.assertEqual(ss.ist_betrag, D('0.00'))
        # kein stiller Fallback auf das Konto des Vorjahres
        self.assertFalse(Buchung.objects.filter(haben_konto__wirtschaftsjahr=self.wj, buchungsdatum__year=2028).exists())

    def test_t11_zahlung_in_abgeschlossenes_wj(self):
        self.wj_2028()
        self.wj.status = 'abgeschlossen'
        self.wj.save()
        with self.assertRaises(ValidationError) as ctx:
            self.zahle('100.00', date(2027, 12, 20))
        self.assertIn('abgeschlossen', ctx.exception.messages[0])
        self.assertEqual(MietZahlung.objects.count(), 0)

    def test_fehlendes_bankkonto_im_zahljahr(self):
        wj = self.wj_2028()
        Konto.objects.filter(wirtschaftsjahr=wj, kontonummer='18000').delete()
        with self.assertRaises(KontoFehltImWirtschaftsjahr):
            self.zahle('100.00', date(2028, 1, 5))


# ---------------------------------------------------------------------------
# T5: Eigenschaftstest
# ---------------------------------------------------------------------------

class EigenschaftsTest(ZahlungsBasis):
    """Zufaellige Teilzahlungsfolgen (deterministischer Seed) gegen die Invarianten der Rechenregel."""
    SEED = 20271215
    BETRAEGE = (('100.03', '50.03'), ('1000.00', '200.00'), ('333.33', '66.67'), ('0.07', '0.05'), ('77.77', '12.34'))

    def erloese(self):
        return self.konto_saldo('41500') + self.konto_saldo('41600')

    def pruefe_invarianten(self, ss, zahlungen):
        zuordnungen = list(MietZahlungZuordnung.objects.filter(sollstellung=ss, storniert_am__isnull=True))
        for zu in zuordnungen:
            self.assertGreaterEqual(zu.netto_teil, 0)
            self.assertGreaterEqual(zu.ust_teil, 0)
            self.assertGreater(zu.betrag, 0)
            self.assertEqual(zu.betrag, zu.netto_teil + zu.ust_teil)
        ss.refresh_from_db()
        je_pos = {}
        for zu in zuordnungen:
            n, u = je_pos.get(zu.position_id, (D('0'), D('0')))
            je_pos[zu.position_id] = (n + zu.netto_teil, u + zu.ust_teil)
        positionen = list(ss.positionen.all())
        for pos in positionen:
            n, u = je_pos.get(pos.id, (D('0'), D('0')))
            self.assertLessEqual(n, pos.netto)
            self.assertLessEqual(u, pos.ust_betrag)
            self.assertEqual(pos.ist_betrag_split, n + u)
        self.assertEqual(ss.ist_betrag, sum((p.ist_betrag_split for p in positionen), D('0')))
        self.assertEqual(ss.ist_betrag, sum((zu.betrag for zu in zuordnungen), D('0')))
        for z in zahlungen:                                 # Summe(Zahlungen) = ist_betrag + Guthaben
            z.refresh_from_db()
        self.assertEqual(
            sum((z.betrag for z in zahlungen), D('0')),
            ss.ist_betrag + sum((z.guthaben for z in zahlungen), D('0')),
        )
        return positionen, je_pos

    def serie(self, rnd, option, methode, wiederholungen=4):
        """Je Betragspaar und Wiederholung eine Sollstellung, bis zur Vollzahlung in Zufallsschritten bezahlt."""
        for kalt, nk in self.BETRAEGE:
            for _ in range(wiederholungen):
                mv = self.neuer_vertrag(kalt=kalt, nk=nk, option=option)
                ss = self.sollstellung(MAERZ, mv=mv)
                erloese_vorher = self.erloese()
                zahlungen, tag = [], 1
                while len(zahlungen) < 60:
                    rest = ss.summe_brutto - MietSollstellung.objects.get(pk=ss.pk).ist_betrag
                    if rest <= 0:
                        break
                    art = rnd.random()
                    if art < 0.3:
                        betrag = D('0.01')
                    elif art < 0.4:
                        betrag = rest
                    else:
                        betrag = (D(rnd.randint(1, int(rest * 100))) / 100).quantize(D('0.01'))
                    tag = min(tag + 1, 28)
                    zahlungen.append(self.zahle(betrag, date(2027, 3, tag), mv=mv))
                    positionen, je_pos = self.pruefe_invarianten(ss, zahlungen)
                ss.refresh_from_db()
                self.assertEqual((ss.ist_betrag, ss.status), (ss.summe_brutto, 'ausgeglichen'), (kalt, nk))
                for pos in positionen:       # Vollzahlung: Summen exakt
                    self.assertEqual(je_pos[pos.id], (pos.netto, pos.ust_betrag), (kalt, nk, pos.ba.nr))
                self.assertEqual(self.pk_saldo(mv), D('0.00'))
                nach_zahlung = self.erloese() - erloese_vorher
                self.assertEqual(nach_zahlung, ss.summe_netto if methode == 'ist' else D('0'))

    def test_t5_pflichtig_ist(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(versteuerung='ist')
        self.serie(random.Random(self.SEED), True, 'ist')

    def test_t5_pflichtig_soll(self):
        self.serie(random.Random(self.SEED + 1), True, 'soll')

    def test_t5_steuerfrei_ist(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(versteuerung='ist', umsatzsteuer_pflichtig=False)
        self.serie(random.Random(self.SEED + 2), False, 'ist')

    def test_zuordnungsteile_reine_rechnung(self):
        # Restregel
        self.assertEqual(berechne_zuordnungsteile(D('1190'), D('190'), D('1000'), D('190'), D('1190')), (D('1000'), D('190')))
        # Teil: 262 * 190 / 1190 = 41,8319 -> 41,83
        self.assertEqual(berechne_zuordnungsteile(D('1190'), D('190'), D('1000'), D('190'), D('262')), (D('220.17'), D('41.83')))
        # Halbe Cent werden aufgerundet (ROUND_HALF_UP): 0,05 * 19 / 119 = 0,00798 -> 0,01
        self.assertEqual(berechne_zuordnungsteile(D('119'), D('19'), D('100'), D('19'), D('0.05')), (D('0.04'), D('0.01')))
        # Begrenzung auf den USt-Rest
        netto, ust = berechne_zuordnungsteile(D('119'), D('19'), D('100'), D('0.01'), D('50'))
        self.assertEqual((netto, ust), (D('49.99'), D('0.01')))
        # Netto-Rest aufgebraucht: der Rest geht in die USt
        netto, ust = berechne_zuordnungsteile(D('119'), D('19'), D('0.01'), D('19'), D('10'))
        self.assertEqual((netto, ust), (D('0.01'), D('9.99')))
        # steuerfrei
        self.assertEqual(berechne_zuordnungsteile(D('500'), D('0'), D('500'), D('0'), D('123.45')), (D('123.45'), D('0.00')))
        with self.assertRaises(ValueError):
            berechne_zuordnungsteile(D('119'), D('19'), D('100'), D('19'), D('120'))


# ---------------------------------------------------------------------------
# Seed-Migration 0066
# ---------------------------------------------------------------------------

class SeedTilgungsprioritaetTest(ZahlungsBasis):

    def test_seed_vorhanden_016_vor_015(self):
        self.assertEqual(Buchungsart.objects.get(nr='016').tilgungs_prioritaet, 10)
        self.assertEqual(Buchungsart.objects.get(nr='015').tilgungs_prioritaet, 20)

    def test_idempotent_und_nur_wenn_leer(self):
        Buchungsart.objects.filter(nr='016').update(tilgungs_prioritaet=None)
        Buchungsart.objects.filter(nr='015').update(tilgungs_prioritaet=3)
        MIG.seed_tilgungs_prioritaet(django_apps, None)
        MIG.seed_tilgungs_prioritaet(django_apps, None)
        self.assertEqual(Buchungsart.objects.get(nr='016').tilgungs_prioritaet, 10)
        self.assertEqual(Buchungsart.objects.get(nr='015').tilgungs_prioritaet, 3)
