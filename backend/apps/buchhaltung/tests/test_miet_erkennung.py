"""Stufe 4b-1: Erkennung von Mieterzahlungen (Pipeline-Stufe 1m) - NUR Vorschlag, nie Buchung.

Abgedeckt: Signale (OPOS, Vertragsnummer, IBAN/Mandat, Betrag), Konfidenz-Stufen, Mehrdeutigkeit, beendete
und archivierte Vertraege, Hausgeld-Referenz, Lastschrift-Einzelgutschrift (miet_ls_einzel), Ausgang,
Nicht-Buchen, Idempotenz, Fehlerisolation, WEG-Gegenprobe, Stufe-2-Sperre, Tilgungsvorschau.
"""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.buchhaltung.models import (
    BankErkennungsLog, BankMatchRegel, Buchung, HausgeldSollstellung, HausgeldSollstellungslauf,
    Kontoumsatz, MietZahlung, MietZahlungZuordnung,
)
from apps.buchhaltung.services import miet_erkennungs_service as svc
from apps.buchhaltung.services.ebanking_erkennungs_service import fuehre_erkennung_aus, verwendungszweck_hash
from apps.buchhaltung.services.miet_zahlung_service import tilgungsvorschau
from apps.buchhaltung.services.opos_nr_service import luhn_pruefziffer, naechste_opos_nr
from apps.buchhaltung.tests.miet_lastschrift_hilfen import LsBasis, MANDAT_IBAN
from apps.konten.models import Konto
from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
from apps.objekte.models import Bankkonto, Einheit, Objekt, Wirtschaftsjahr
from apps.personen.models import EigentumsVerhaeltnis, Mietvertrag, Person, SEPAMandat

D = Decimal
P_IBAN = 'DE89 3704 0044 0532 0130 00'          # Person.ibans mit Leerzeichen (Normalisierung)
P_IBAN_NORM = 'DE89370400440532013000'
FREMD_IBAN = 'DE75512108001245126199'
DATUM = date(2027, 2, 10)
KI = 'apps.buchhaltung.services.ebanking_erkennungs_service._ki_vorschlag'
FINDE = 'apps.buchhaltung.services.miet_erkennungs_service.finde_mieter_vorschlag'


class ErkennungsBasis(LsBasis):
    """ZH-Objekt, Vertrag self.mv (Mandat mit MANDAT_IBAN, Soll-Methode), Konto 13650; Umsaetze per ``ku()``."""

    def setUp(self):
        super().setUp()
        p = mock.patch(KI, return_value=None)
        p.start()
        self.addCleanup(p.stop)
        self.mieter = self.mv.mieter
        self.mieter.ibans = [P_IBAN]
        self.mieter.save(update_fields=['ibans'])
        self._n = 0

    def ku(self, betrag='1428.00', iban='', vz='', e2e='', datum=DATUM, objekt=None):
        self._n += 1
        return Kontoumsatz.objects.create(
            objekt=objekt or self.objekt, bankkonto=self.bankkonto, sha256_hash=f'erk-{self._n}',
            betrag=D(betrag), buchungsdatum=datum, auftraggeber_name='Zahler', auftraggeber_iban=iban,
            verwendungszweck=vz, end_to_end_id=e2e, status='importiert',
        )

    def erkenne(self, **kw):
        return fuehre_erkennung_aus(self.ku(**kw))

    def vertrag_gleicher_mieter(self, kalt='500.00', nk='100.00'):
        """Zweiter Vertrag (714 brutto) derselben Person in einer weiteren Einheit."""
        self._einheit_zaehler += 1
        einheit = Einheit.objects.create(
            objekt=self.objekt, einheit_nr=f'X{self._einheit_zaehler}', einheit_typ='Gewerbe', lage='1.OG',
        )
        mv = Mietvertrag.objects.create(
            einheit=einheit, mieter=self.mieter, beginn=date(2027, 1, 1), kaltmiete=D(kalt),
            nebenkosten_vorauszahlung=D(nk), umsatzsteuer_option=True, ust_satz=D('19.00'),
        )
        personenkonto_fuer_mietvertrag_anlegen(mv)
        return mv

    def fremder_vertrag(self, iban=P_IBAN):
        mv = self.neuer_vertrag(kalt='500.00', nk='100.00')
        mv.mieter.ibans = [iban]
        mv.mieter.save(update_fields=['ibans'])
        return mv

    def pruefe_nur_vorschlag(self, ku):
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'vorschlag')
        self.assertLess(ku.erkennungs_konfidenz, D('1.00'))
        self.assertIsNone(ku.buchung_id)
        self.assertFalse(MietZahlung.objects.filter(kontoumsatz=ku).exists())
        self.assertFalse(BankErkennungsLog.objects.filter(kontoumsatz=ku, auto_verbucht=True).exists())


class EindeutigeSignaleTest(ErkennungsBasis):

    def test_opos_nr_plus_betrag_095(self):
        ss = self.sollstellung()
        ku = self.erkenne(vz=f'Miete Februar {ss.opos_nr}')
        self.pruefe_nur_vorschlag(ku)
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_referenz', D('0.95')))
        self.assertEqual(ku.erkannt_personenkonto, self.mv.personenkonto)
        log = ku.erkennungs_logs.get()
        self.assertEqual(log.stufe_erreicht, '1m')
        self.assertIn('opos_nr', log.details_json['signale'])

    def test_opos_nr_in_end_to_end_id_ohne_betrag_090(self):
        ss = self.sollstellung()
        ku = self.erkenne(betrag='10.00', e2e=ss.opos_nr)
        self.pruefe_nur_vorschlag(ku)
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_referenz', D('0.90')))
        self.assertEqual(ku.erkannt_personenkonto, self.mv.personenkonto)

    def test_opos_nr_mit_leerzeichen_zwischen_ziffern(self):
        ss = self.sollstellung()
        n = ss.opos_nr
        ku = self.erkenne(betrag='10.00', vz=f'RE {n[:5]} {n[5:10]} {n[10:]}')
        self.assertEqual(ku.erkannt_personenkonto, self.mv.personenkonto)

    def test_luhn_ungueltige_15_stellige_zahl_ist_kein_treffer(self):
        ss = self.sollstellung()
        n = ss.opos_nr
        falsch = n[:14] + str((int(n[14]) + 1) % 10)
        ku = self.erkenne(betrag='10.00', vz=f'Ref {falsch}')
        self.assertIsNone(ku.erkannt_personenkonto)
        self.assertEqual(ku.erkennungs_quelle, 'keine')

    def test_vertragsnummer_varianten(self):
        Mietvertrag.objects.filter(pk=self.mv.pk).update(vertragsnummer='MV-12-0003')
        for vz in ('Miete MV 12 0003 Feb', 'mv-12-0003', 'Zahlung MV/12/0003', 'MV_0012_0003'):
            ku = self.erkenne(betrag='10.00', vz=vz)
            self.assertEqual(ku.erkannt_personenkonto, self.mv.personenkonto, vz)
            self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_referenz', D('0.90')), vz)

    def test_vertragsnummer_falsche_nummer_oder_zu_kurz(self):
        Mietvertrag.objects.filter(pk=self.mv.pk).update(vertragsnummer='MV-12-0003')
        for vz in ('MV 12 0004', 'MV 13 0003', 'MV 12 03', 'XMV-12-0003'):
            ku = self.erkenne(betrag='10.00', vz=vz)
            self.assertIsNone(ku.erkannt_personenkonto, vz)

    def test_vertragsnummer_plus_iban_095(self):
        ku = self.erkenne(betrag='10.00', iban=P_IBAN, vz=self.mv.vertragsnummer)
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_referenz', D('0.95')))

    def test_iban_plus_betrag_090(self):
        self.sollstellung()
        ku = self.erkenne(iban=P_IBAN_NORM.lower())
        self.pruefe_nur_vorschlag(ku)
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_iban', D('0.90')))
        self.assertEqual(ku.erkannt_personenkonto, self.mv.personenkonto)

    def test_mandats_iban_plus_betrag_090(self):
        self.sollstellung()
        ku = self.erkenne(iban=MANDAT_IBAN)
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_iban', D('0.90')))
        self.assertIn('iban_mandat', ku.erkennungs_logs.get().details_json['signale'])

    def test_inaktives_mandat_zaehlt_nicht(self):
        SEPAMandat.objects.filter(pk=self.mandat.pk).update(aktiv=False)
        ku = self.erkenne(iban=MANDAT_IBAN)
        self.assertIsNone(ku.erkannt_personenkonto)

    def test_iban_betrag_summe_faelliger_sollstellungen(self):
        self.sollstellung()
        self.sollstellung(periode=date(2027, 3, 1))
        ku = self.erkenne(betrag='2856.00', iban=P_IBAN, datum=date(2027, 3, 10))
        self.assertEqual(ku.erkennungs_konfidenz, D('0.90'))
        self.assertIn('betrag_summe_faellig', ku.erkennungs_logs.get().details_json['signale'])

    def test_iban_mit_falschem_betrag_075(self):
        self.sollstellung()
        ku = self.erkenne(betrag='999.00', iban=P_IBAN)
        self.pruefe_nur_vorschlag(ku)
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_iban', D('0.75')))

    def test_betrag_allein_ergibt_nie_einen_vorschlag(self):
        self.sollstellung()
        ku = self.erkenne(iban=FREMD_IBAN)
        self.assertIsNone(ku.erkannt_personenkonto)
        self.assertEqual(ku.erkennungs_quelle, 'keine')
        ku = self.erkenne(iban='')
        self.assertIsNone(ku.erkannt_personenkonto)

    def test_name_ist_kein_signal(self):
        self.sollstellung()
        ku = self.ku(iban=FREMD_IBAN)
        ku.auftraggeber_name = self.mieter.name
        ku.save()
        self.assertIsNone(fuehre_erkennung_aus(ku).erkannt_personenkonto)

    def test_log_maskiert_die_iban(self):
        self.sollstellung()
        ku = self.erkenne(iban=P_IBAN)
        details = ku.erkennungs_logs.get().details_json
        self.assertEqual(details['iban'], '…3000')
        self.assertNotIn(P_IBAN_NORM, str(details))
        self.assertNotIn(P_IBAN, str(details))
        self.assertEqual(details['alternativen'][0]['personenkonto_id'], str(self.mv.personenkonto.id))
        self.assertEqual(details['alternativen'][0]['vertragsnummer'], self.mv.vertragsnummer)


class MehrdeutigTest(ErkennungsBasis):

    def test_person_mit_zwei_vertraegen_betrag_passt_zu_keinem_050(self):
        mv2 = self.vertrag_gleicher_mieter()
        self.sollstellung()
        self.sollstellung(mv=mv2)
        ku = self.erkenne(betrag='99.00', iban=P_IBAN)
        self.pruefe_nur_vorschlag(ku)
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_mehrdeutig', D('0.50')))
        alt = ku.erkennungs_logs.get().details_json['alternativen']
        self.assertEqual({a['vertragsnummer'] for a in alt}, {self.mv.vertragsnummer, mv2.vertragsnummer})

    def test_person_mit_zwei_vertraegen_betrag_bestaetigt_einen_090(self):
        mv2 = self.vertrag_gleicher_mieter()
        self.sollstellung()
        self.sollstellung(mv=mv2)
        ku = self.erkenne(betrag='714.00', iban=P_IBAN)
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_iban', D('0.90')))
        self.assertEqual(ku.erkannt_personenkonto, mv2.personenkonto)

    def test_betrag_passt_nur_zur_summe_mehrerer_vertraege_aufteilung_noetig(self):
        mv2 = self.vertrag_gleicher_mieter()
        self.sollstellung()
        self.sollstellung(mv=mv2)
        ku = self.erkenne(betrag='2142.00', iban=P_IBAN)
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_mehrdeutig', D('0.50')))
        self.assertIn('Aufteilung nötig', ku.erkennungs_begruendung)

    def test_gleiche_betraege_in_zwei_vertraegen_bleiben_mehrdeutig(self):
        mv2 = self.vertrag_gleicher_mieter(kalt='1000.00', nk='200.00')
        self.sollstellung()
        self.sollstellung(mv=mv2)
        ku = self.erkenne(betrag='1428.00', iban=P_IBAN)
        self.assertEqual(ku.erkennungs_quelle, 'miet_mehrdeutig')

    def test_referenz_auf_a_iban_nur_auf_b_ist_mehrdeutig_referenz_erste_alternative(self):
        self.mieter.ibans = []
        self.mieter.save(update_fields=['ibans'])
        SEPAMandat.objects.filter(pk=self.mandat.pk).update(aktiv=False)
        mv2 = self.fremder_vertrag(iban=P_IBAN)
        self.sollstellung(mv=mv2)
        ss1 = self.sollstellung()
        ku = self.erkenne(vz=f'Miete {ss1.opos_nr}', iban=P_IBAN)
        self.pruefe_nur_vorschlag(ku)
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_mehrdeutig', D('0.50')))
        alt = ku.erkennungs_logs.get().details_json['alternativen']
        self.assertEqual(alt[0]['personenkonto_id'], str(self.mv.personenkonto.id))     # Referenz zuerst
        self.assertEqual(alt[1]['personenkonto_id'], str(mv2.personenkonto.id))
        self.assertEqual(ku.erkannt_personenkonto, self.mv.personenkonto)

    def test_referenzen_auf_mehrere_vertraege(self):
        mv2 = self.fremder_vertrag(iban=FREMD_IBAN)
        ss1 = self.sollstellung()
        ss2 = self.sollstellung(mv=mv2)
        ku = self.erkenne(betrag='10.00', vz=f'{ss1.opos_nr} und {ss2.opos_nr}')
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_mehrdeutig', D('0.50')))
        self.assertEqual(len(ku.erkennungs_logs.get().details_json['alternativen']), 2)


class VertragsstatusTest(ErkennungsBasis):

    def _beende(self, mv):
        Mietvertrag.objects.filter(pk=mv.pk).update(status='beendet', ende=date(2027, 1, 31))

    def test_beendeter_vertrag_mit_rest_ist_kandidat(self):
        self.sollstellung(periode=date(2027, 1, 1))
        self._beende(self.mv)
        ku = self.erkenne(betrag='999.00', iban=P_IBAN)
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_iban', D('0.75')))
        self.assertIn('beendet', ku.erkennungs_begruendung)

    def test_beendeter_vertrag_ohne_rest_kein_iban_signal(self):
        self._beende(self.mv)
        ku = self.erkenne(betrag='999.00', iban=P_IBAN)
        self.assertIsNone(ku.erkannt_personenkonto)

    def test_beendeter_vertrag_vollstaendig_bezahlt_kein_iban_signal(self):
        self.sollstellung(periode=date(2027, 1, 1))
        self.zahle('1428.00', datum=date(2027, 1, 5))
        self._beende(self.mv)
        ku = self.erkenne(betrag='999.00', iban=P_IBAN)
        self.assertIsNone(ku.erkannt_personenkonto)

    def test_referenz_gilt_auch_bei_beendetem_vertrag_ohne_rest(self):
        self._beende(self.mv)
        ku = self.erkenne(betrag='10.00', vz=self.mv.vertragsnummer)
        self.assertEqual(ku.erkannt_personenkonto, self.mv.personenkonto)
        self.assertEqual(ku.erkennungs_konfidenz, D('0.90'))

    def test_gekuendigter_vertrag_ist_kandidat(self):
        Mietvertrag.objects.filter(pk=self.mv.pk).update(status='gekuendigt', ende=date(2027, 6, 30))
        ku = self.erkenne(betrag='999.00', iban=P_IBAN)
        self.assertEqual(ku.erkennungs_konfidenz, D('0.75'))

    def test_archiviertes_mieterkonto_ist_kein_kandidat(self):
        ss = self.sollstellung()
        pk = self.mv.personenkonto
        pk.status = 'archiviert'
        pk.save(update_fields=['status'])
        for kw in (dict(iban=P_IBAN), dict(vz=ss.opos_nr), dict(vz=self.mv.vertragsnummer)):
            ku = self.erkenne(**kw)
            self.assertIsNone(ku.erkannt_personenkonto, kw)


class HausgeldUndLastschriftTest(ErkennungsBasis):

    def _hausgeld_opos(self):
        person = Person.objects.create(person_typ='100', vorname='Erika', nachname='Eigentuemerin')
        einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr='H1', einheit_typ='Wohnung', lage='EG')
        ev = EigentumsVerhaeltnis.objects.create(einheit=einheit, person=person, beginn=date(2020, 1, 1))
        lauf = HausgeldSollstellungslauf.objects.create(
            objekt=self.objekt, periode=date(2027, 2, 1), status='commited', erstellt_von=self.user,
        )
        ss = HausgeldSollstellung.objects.create(
            objekt=self.objekt, eigentumsverhaeltnis=ev, sollstellungslauf=lauf, sollstellungs_typ='hausgeld',
            ba=None, periode=date(2027, 2, 1), faellig_am=date(2027, 2, 1), opos_nr=naechste_opos_nr(self.objekt),
            soll_betrag=D('300.00'), ist_betrag=D('0'), status_cached='offen', erstellt_von=self.user,
        )
        return ss.opos_nr

    def test_hausgeld_opos_ist_kein_mieter_treffer(self):
        self.sollstellung()
        opos = self._hausgeld_opos()
        # IBAN und Betrag wuerden sonst einen Mieter-Vorschlag liefern
        ku = self.erkenne(iban=P_IBAN, vz=f'Hausgeld {opos}')
        self.assertIsNone(ku.erkannt_personenkonto)
        self.assertFalse(ku.erkennungs_logs.filter(stufe_erreicht='1m').exists())

    def test_lastschrift_einzelgutschrift_geht_auf_13650(self):
        ss = self.sollstellung()
        self.lauf()
        self.assertTrue(MietZahlungZuordnung.objects.filter(
            sollstellung=ss, zahlung__quelle='lastschrift', storniert_am__isnull=True).exists())
        zahlungen_vorher = MietZahlung.objects.count()
        ku = self.erkenne(iban=MANDAT_IBAN, e2e=ss.opos_nr, datum=date(2027, 3, 20))
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.erkennungs_quelle), ('vorschlag', 'miet_ls_einzel'))
        self.assertEqual(ku.erkannt_gegenkonto, self.konto_13650)
        self.assertIsNone(ku.erkannt_personenkonto)
        self.assertLess(ku.erkennungs_konfidenz, D('1.00'))
        self.assertIsNone(ku.buchung_id)
        self.assertEqual(MietZahlung.objects.count(), zahlungen_vorher)
        log = ku.erkennungs_logs.get()
        self.assertEqual((log.stufe_erreicht, log.quelle, log.gegenkonto_vorschlag), ('1m', 'miet_ls_einzel', self.konto_13650))

    def test_ohne_lastschrift_verbuchung_normaler_referenz_vorschlag(self):
        ss = self.sollstellung()
        ku = self.erkenne(iban=MANDAT_IBAN, e2e=ss.opos_nr, datum=date(2027, 3, 20))
        self.assertEqual(ku.erkennungs_quelle, 'miet_referenz')
        self.assertEqual(ku.erkannt_personenkonto, self.mv.personenkonto)
        self.assertIsNone(ku.erkannt_gegenkonto)

    def test_zurueckgegebene_lastschrift_sperrt_nicht(self):
        ss = self.sollstellung()
        self.lauf()
        MietZahlung.objects.update(status='zurueckgegeben')
        ku = self.erkenne(e2e=ss.opos_nr, datum=date(2027, 3, 20))
        self.assertEqual(ku.erkennungs_quelle, 'miet_referenz')


class AusgangUndNichtBuchenTest(ErkennungsBasis):

    def test_ausgang_bleibt_unveraendert(self):
        ss = self.sollstellung()
        ku = self.erkenne(betrag='-1428.00', iban=P_IBAN, vz=ss.opos_nr)
        self.assertIsNone(ku.erkannt_personenkonto)
        self.assertEqual((ku.status, ku.erkennungs_quelle), ('unklar', 'keine'))
        self.assertFalse(ku.erkennungs_logs.filter(stufe_erreicht='1m').exists())

    def test_kein_objekt_ueberspringt_die_stufe(self):
        ku = self.ku(iban=P_IBAN)
        ku.objekt = None
        ku.save()
        ku = fuehre_erkennung_aus(ku)
        self.assertIsNone(ku.erkannt_personenkonto)

    def test_kein_auto_buchen_auch_mit_auto_verbuchen_und_regel_auf_mieter_iban(self):
        self.objekt.auto_verbuchen_aktiv = True
        self.objekt.save(update_fields=['auto_verbuchen_aktiv'])
        self.sollstellung()
        konto = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Strom',
                                     kontoart='standard', direktes_buchen=True)
        vz = 'Miete Februar'
        regel = BankMatchRegel.objects.create(
            bankkonto=self.bankkonto, kontrahent_iban=P_IBAN_NORM, verwendungszweck_hash=verwendungszweck_hash(vz),
            gegenkonto=konto, status='aktiv', erstellt_aus='manuell', trefferzahl=3, erstellt_von=self.user,
        )
        buchungen = Buchung.objects.count()
        ku = self.erkenne(iban=P_IBAN_NORM, vz=vz)
        self.pruefe_nur_vorschlag(ku)
        self.assertEqual(ku.erkennungs_quelle, 'miet_iban')
        self.assertIsNone(ku.match_regel_id)
        self.assertEqual(Buchung.objects.count(), buchungen)
        regel.refresh_from_db()
        self.assertEqual(regel.trefferzahl, 3)

    def test_stufe_2_sperre_verwirft_regel_bei_mieter_iban(self):
        """Defense in Depth: auch wenn Stufe 1m nichts liefert, bucht eine Regel einen Mieter-Eingang nie."""
        self.objekt.auto_verbuchen_aktiv = True
        self.objekt.save(update_fields=['auto_verbuchen_aktiv'])
        konto = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Strom',
                                     kontoart='standard', direktes_buchen=True)
        vz = 'Zahlung'
        regel = BankMatchRegel.objects.create(
            bankkonto=self.bankkonto, kontrahent_iban=P_IBAN_NORM, verwendungszweck_hash=verwendungszweck_hash(vz),
            gegenkonto=konto, status='aktiv', erstellt_aus='manuell', trefferzahl=1, erstellt_von=self.user,
        )
        with mock.patch(FINDE, return_value=None):
            ku = self.erkenne(iban=P_IBAN_NORM, vz=vz)
        ku.refresh_from_db()
        self.assertNotEqual(ku.erkennungs_quelle, 'bank_match_regel')
        self.assertIsNone(ku.match_regel_id)
        self.assertIsNone(ku.buchung_id)
        regel.refresh_from_db()
        self.assertEqual(regel.trefferzahl, 1)

    def test_stufe_2_regel_fremder_iban_bleibt_wirksam(self):
        self.objekt.auto_verbuchen_aktiv = False
        self.objekt.save(update_fields=['auto_verbuchen_aktiv'])
        konto = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Strom',
                                     kontoart='standard', direktes_buchen=True)
        vz = 'Erstattung'
        regel = BankMatchRegel.objects.create(
            bankkonto=self.bankkonto, kontrahent_iban=FREMD_IBAN, verwendungszweck_hash=verwendungszweck_hash(vz),
            gegenkonto=konto, status='aktiv', erstellt_aus='manuell', trefferzahl=1, erstellt_von=self.user,
        )
        ku = self.erkenne(iban=FREMD_IBAN, vz=vz, betrag='50.00')
        self.assertEqual((ku.status, ku.erkennungs_quelle), ('erkannt', 'bank_match_regel'))
        self.assertEqual(ku.match_regel, regel)

    def test_stufe_2_regel_bei_ausgang_nicht_gesperrt(self):
        konto = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Strom',
                                     kontoart='standard', direktes_buchen=True)
        vz = 'Rueckzahlung'
        BankMatchRegel.objects.create(
            bankkonto=self.bankkonto, kontrahent_iban=P_IBAN_NORM, verwendungszweck_hash=verwendungszweck_hash(vz),
            gegenkonto=konto, status='aktiv', erstellt_aus='manuell', trefferzahl=1, erstellt_von=self.user,
        )
        ku = self.erkenne(iban=P_IBAN_NORM, vz=vz, betrag='-50.00')
        self.assertEqual(ku.erkennungs_quelle, 'bank_match_regel')

    def test_stufe_1m_ruft_keine_buchungsfunktion_auf(self):
        self.sollstellung()
        with mock.patch('apps.buchhaltung.services.miet_zahlung_service.erfasse_miet_zahlung') as erfasse, \
                mock.patch('apps.buchhaltung.services.zahlungs_zuordnung_service.verrechne_eingang_manuell') as verr, \
                mock.patch('apps.buchhaltung.services.ebanking_buchungs_service.verbuche') as verbuche:
            ku = self.erkenne(iban=P_IBAN)
        self.assertEqual(ku.erkennungs_quelle, 'miet_iban')
        erfasse.assert_not_called()
        verr.assert_not_called()
        verbuche.assert_not_called()


class IdempotenzUndFehlerTest(ErkennungsBasis):

    def test_zweiter_lauf_liefert_dasselbe_und_neuen_logeintrag(self):
        self.sollstellung()
        ku = self.erkenne(iban=P_IBAN)
        erster = (ku.status, ku.erkennungs_quelle, ku.erkennungs_konfidenz, ku.erkannt_personenkonto_id)
        ku = fuehre_erkennung_aus(ku)
        self.assertEqual((ku.status, ku.erkennungs_quelle, ku.erkennungs_konfidenz, ku.erkannt_personenkonto_id), erster)
        self.assertEqual(ku.erkennungs_logs.filter(stufe_erreicht='1m').count(), 2)

    def test_reset_der_altfelder_im_1m_zweig(self):
        self.sollstellung()
        konto = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Strom',
                                     kontoart='standard', direktes_buchen=True)
        regel = BankMatchRegel.objects.create(
            bankkonto=self.bankkonto, kontrahent_iban='NO_IBAN', verwendungszweck_hash='x', gegenkonto=konto,
            status='aktiv', erstellt_aus='manuell', trefferzahl=1, erstellt_von=self.user,
        )
        ku = self.ku(iban=P_IBAN)
        ku.erkannt_gegenkonto = konto
        ku.erkannt_kreditor = self.mieter
        ku.match_regel = regel
        ku.save()
        ku = fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertEqual(ku.erkennungs_quelle, 'miet_iban')
        self.assertIsNone(ku.erkannt_gegenkonto_id)
        self.assertIsNone(ku.erkannt_eigentumsverhaeltnis_id)
        self.assertIsNone(ku.erkannt_kreditor_id)
        self.assertIsNone(ku.match_regel_id)

    def test_reset_von_erkannt_personenkonto_am_lauf_anfang(self):
        self.sollstellung()
        ku = self.erkenne(iban=P_IBAN)
        self.assertIsNotNone(ku.erkannt_personenkonto_id)
        Kontoumsatz.objects.filter(pk=ku.pk).update(auftraggeber_iban='')
        ku.refresh_from_db()
        ku = fuehre_erkennung_aus(ku)
        ku.refresh_from_db()
        self.assertIsNone(ku.erkannt_personenkonto_id)
        self.assertEqual(ku.erkennungs_quelle, 'keine')

    def test_exception_in_1m_laesst_die_pipeline_weiterlaufen(self):
        self.sollstellung()
        with mock.patch(FINDE, side_effect=RuntimeError('kaputt')):
            ku = self.erkenne(iban=P_IBAN)
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.erkennungs_quelle), ('unklar', 'keine'))
        self.assertIsNone(ku.erkannt_personenkonto_id)
        self.assertEqual(ku.erkennungs_logs.get().stufe_erreicht, '5')

    def test_datenbankfehler_in_1m_wird_per_savepoint_abgefangen(self):
        from django.db import connection, IntegrityError

        def kaputt(ku):
            with connection.cursor() as cur:
                cur.execute('SELECT 1 FROM tabelle_gibt_es_nicht')

        with mock.patch(FINDE, side_effect=kaputt):
            ku = self.erkenne(iban=P_IBAN)
        # ohne Savepoint waere die Transaktion nach dem DB-Fehler abgebrochen (TransactionManagementError)
        self.assertEqual(Kontoumsatz.objects.get(pk=ku.pk).erkennungs_quelle, 'keine')


class WegGegenprobeTest(TestCase):
    """Eigentuemerpfad: ein WEG-Umsatz verhaelt sich unveraendert, Mieterfelder bleiben leer."""

    def setUp(self):
        p = mock.patch(KI, return_value=None)
        p.start()
        self.addCleanup(p.stop)
        self.objekt = Objekt.objects.create(
            objektnummer='90088', objekt_typ='WEG', bezeichnung='WEG Gegenprobe 4b', kurzbezeichnung='WG4',
            strasse='Teststr. 8', plz='12345', ort='Teststadt', verwaltung_seit=date(2020, 1, 1),
        )
        Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2027, beginn_monat=1, status='offen')
        self.bankkonto = Bankkonto.objects.create(
            objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Bew', iban='DE02120300000000202051',
            bic='BYLADEM1001', kontoinhaber='WEG', reihenfolge=1, aktiv=True, zahlungsverkehr=True,
        )
        self.person = Person.objects.create(person_typ='100', vorname='Erika', nachname='Eigentuemerin',
                                            ibans=[P_IBAN])
        einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr='1', einheit_typ='Wohnung', lage='EG')
        self.ev = EigentumsVerhaeltnis.objects.create(einheit=einheit, person=self.person, beginn=date(2020, 1, 1))
        self._n = 0

    def ku(self, **kw):
        self._n += 1
        felder = dict(objekt=self.objekt, bankkonto=self.bankkonto, sha256_hash=f'weg-{self._n}',
                      betrag=D('123.45'), buchungsdatum=DATUM, auftraggeber_name='Zahler', status='importiert')
        felder.update(kw)
        return Kontoumsatz.objects.create(**felder)

    def test_unbekannter_umsatz_bleibt_unklar_ohne_mieterfelder(self):
        ku = fuehre_erkennung_aus(self.ku(auftraggeber_iban=FREMD_IBAN, verwendungszweck='MV-90088-0001 Miete'))
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('unklar', 'keine', D('0.00')))
        self.assertIsNone(ku.erkannt_personenkonto_id)
        self.assertEqual([l.stufe_erreicht for l in ku.erkennungs_logs.all()], ['5'])

    def test_eigentuemer_iban_abweichender_betrag_stufe_2b_wie_bisher(self):
        ku = fuehre_erkennung_aus(self.ku(auftraggeber_iban=P_IBAN))
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.erkennungs_quelle, ku.erkennungs_konfidenz),
                         ('vorschlag', 'iban_ev_abweichend', D('0.70')))
        self.assertEqual(ku.erkannt_eigentumsverhaeltnis, self.ev)
        self.assertIsNone(ku.erkannt_personenkonto_id)
        self.assertEqual([l.stufe_erreicht for l in ku.erkennungs_logs.all()], ['2b'])

    def test_weg_ruft_keine_mieterkonten_ab(self):
        with mock.patch.object(svc, '_mieterkonten') as mk:
            fuehre_erkennung_aus(self.ku(auftraggeber_iban=FREMD_IBAN))
        mk.assert_not_called()

    def test_ist_mieter_iban_false_in_weg(self):
        self.assertFalse(svc.ist_mieter_iban(self.ku(auftraggeber_iban=P_IBAN)))


class IstMieterIbanTest(ErkennungsBasis):

    def test_person_iban_und_mandats_iban_und_fremde(self):
        self.assertTrue(svc.ist_mieter_iban(self.ku(iban=P_IBAN)))
        self.assertTrue(svc.ist_mieter_iban(self.ku(iban=MANDAT_IBAN.lower())))
        self.assertFalse(svc.ist_mieter_iban(self.ku(iban=FREMD_IBAN)))
        self.assertFalse(svc.ist_mieter_iban(self.ku(iban='')))

    def test_gilt_nur_im_eigenen_objekt(self):
        anderes = Objekt.objects.create(
            bezeichnung='Anderes', objektnummer='990888', objekt_typ='ZH', strasse='X 1', plz='60000', ort='T',
            verwaltung_seit=date(2020, 1, 1),
        )
        self.assertFalse(svc.ist_mieter_iban(self.ku(iban=P_IBAN, objekt=anderes)))

    def test_auch_archiviertes_konto_zaehlt(self):
        pk = self.mv.personenkonto
        pk.status = 'archiviert'
        pk.save(update_fields=['status'])
        self.assertTrue(svc.ist_mieter_iban(self.ku(iban=P_IBAN)))


class TilgungsvorschauTest(ErkennungsBasis):

    def test_verteilung_faellige_zuerst_aelteste_zuerst(self):
        s_feb = self.sollstellung()
        s_mar = self.sollstellung(periode=date(2027, 3, 1))
        v = tilgungsvorschau(self.mv.id, D('2000.00'), date(2027, 3, 15))
        self.assertEqual([z.opos_nr for z in v.zeilen], [s_feb.opos_nr, s_mar.opos_nr])
        self.assertEqual([z.vorgesehen for z in v.zeilen], [D('1428.00'), D('572.00')])
        self.assertEqual([z.rest for z in v.zeilen], [D('1428.00'), D('1428.00')])
        self.assertEqual(v.guthaben, D('0.00'))
        self.assertEqual(v.hinweise, ())

    def test_nicht_faellige_kommen_nach_den_faelligen(self):
        s_feb = self.sollstellung()
        s_mar = self.sollstellung(periode=date(2027, 3, 1))
        v = tilgungsvorschau(self.mv.id, D('1428.00'), date(2027, 2, 15))     # Maerz noch nicht faellig
        self.assertEqual([z.opos_nr for z in v.zeilen], [s_feb.opos_nr, s_mar.opos_nr])
        self.assertEqual([z.vorgesehen for z in v.zeilen], [D('1428.00'), D('0.00')])

    def test_teilbezahlte_sollstellung_zeigt_rest(self):
        self.sollstellung()
        self.zahle('400.00')
        v = tilgungsvorschau(self.mv.id, D('2000.00'), date(2027, 2, 15))
        self.assertEqual((v.zeilen[0].rest, v.zeilen[0].vorgesehen), (D('1028.00'), D('1028.00')))
        self.assertEqual(v.guthaben, D('972.00'))

    def test_guthaben_auf_steuerpflichtigem_vertrag_j2_hinweis(self):
        self.sollstellung()
        v = tilgungsvorschau(self.mv.id, D('2000.00'), date(2027, 2, 15))
        self.assertEqual(v.guthaben, D('572.00'))
        self.assertEqual(len(v.hinweise), 1)
        self.assertIn('J2', v.hinweise[0])

    def test_guthaben_auf_steuerfreiem_vertrag_ohne_j2_hinweis(self):
        mv = self.neuer_vertrag(option=False)
        self.sollstellung(mv=mv)
        v = tilgungsvorschau(mv.id, D('2000.00'), date(2027, 2, 15))
        self.assertGreater(v.guthaben, 0)
        self.assertEqual(v.hinweise, ())

    def test_referenzierte_opos_nur_markiert_nicht_bevorzugt(self):
        s_feb = self.sollstellung()
        s_mar = self.sollstellung(periode=date(2027, 3, 1))
        v = tilgungsvorschau(self.mv.id, D('1428.00'), date(2027, 3, 15), referenzierte_opos_nrs=[s_mar.opos_nr])
        self.assertEqual([z.opos_nr for z in v.zeilen], [s_feb.opos_nr, s_mar.opos_nr])        # unveraendert
        self.assertEqual([z.vorgesehen for z in v.zeilen], [D('1428.00'), D('0.00')])
        self.assertEqual([z.im_verwendungszweck_genannt for z in v.zeilen], [False, True])

    def test_reine_lesefunktion_schreibt_nichts(self):
        ss = self.sollstellung()
        vorher = (Buchung.objects.count(), MietZahlung.objects.count(), MietZahlungZuordnung.objects.count(),
                  ss.ist_betrag, ss.status_cached)
        tilgungsvorschau(self.mv.id, D('1428.00'), date(2027, 2, 15))
        ss.refresh_from_db()
        nachher = (Buchung.objects.count(), MietZahlung.objects.count(), MietZahlungZuordnung.objects.count(),
                   ss.ist_betrag, ss.status_cached)
        self.assertEqual(vorher, nachher)

    def test_stornierte_und_ausgeglichene_fehlen(self):
        self.sollstellung()
        self.zahle('1428.00')
        v = tilgungsvorschau(self.mv.id, D('100.00'), date(2027, 2, 15))
        self.assertEqual(v.zeilen, ())
        self.assertEqual(v.guthaben, D('100.00'))

    def test_eingabepruefung(self):
        with self.assertRaises(TypeError):
            tilgungsvorschau(self.mv.id, 100.0, date(2027, 2, 15))
        with self.assertRaises(ValidationError):
            tilgungsvorschau(self.mv.id, D('0.00'), date(2027, 2, 15))
        with self.assertRaises(ValidationError):
            tilgungsvorschau(self.mv.id, D('1.005'), date(2027, 2, 15))


class ZusammensetzungsTest(TestCase):
    """Reine Funktionen des Services ohne Datenbank."""

    def test_maskiere_iban(self):
        self.assertEqual(svc.maskiere_iban('de89 3704 0044 0532 0130 00'), '…3000')
        self.assertEqual(svc.maskiere_iban(''), '')
        self.assertEqual(svc.maskiere_iban(None), '')

    def test_opos_extraktion_nur_luhn_gueltige(self):
        basis = '99040100000001'
        gueltig = basis + str(luhn_pruefziffer(basis))
        ungueltig = basis + str((luhn_pruefziffer(basis) + 1) % 10)
        ku = mock.Mock(end_to_end_id='', verwendungszweck=f'{gueltig} und {ungueltig} und 1{gueltig}')
        self.assertEqual(svc.extrahiere_opos_nummern(ku), [gueltig])

    def test_vertragsnummer_extraktion(self):
        ku = mock.Mock(verwendungszweck='MV 0012 0003 / mv-7-0001 / MV 1 23')
        self.assertEqual(svc.extrahiere_vertragsnummern(ku), ['MV-12-0003', 'MV-7-0001'])
