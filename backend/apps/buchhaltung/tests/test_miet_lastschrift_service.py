"""Stufe 4c-2: Mieter-Lastschrift (Service) — T12: Rest statt Brutto, Verbuchung Ist/Soll, kein Doppeleinzug, Mandate, Fehler."""
import xml.etree.ElementTree as ET
from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum

from apps.buchhaltung.models import (
    Buchung, HausgeldSollstellungslauf, LastschriftLauf, MietZahlung, MietZahlungZuordnung,
)
from apps.buchhaltung.services.miet_lastschrift_service import (
    KeineEinziehbarenPositionen, idempotenz_schluessel, lastschrift_xml, lauf_dateiname,
)
from apps.buchhaltung.tests.miet_lastschrift_hilfen import (
    D, EINZUG, FEB, MAERZ, LsBasis, LsIstBasis, LsSteuerfreiBasis, erstelle_miet_lastschriftlauf,
    kandidaten, lege_wj,
)
from apps.buchhaltung.tests.miet_zahlung_hilfen import Z1
from apps.konten.models import Konto
from apps.konten.services.personenkonto_service import saldi_je_personenkonto
from apps.personen.models import Person, SEPAMandat

NS = {'p': 'urn:iso:std:iso:20022:tech:xsd:pain.008.003.02'}


def _gruende(eintraege):
    return {e['vertragsnummer']: e['grund'] for e in eintraege}


# ---------------------------------------------------------------------------
# Kandidaten (lesend)
# ---------------------------------------------------------------------------

class KandidatenTest(LsBasis):

    def test_rest_statt_brutto_e2e_aelteste_und_felder(self):
        ss = self.sollstellung()                      # 1428,00
        self.zahle('500.00', Z1)                       # Teilzahlung vorher
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual(len(erg.positionen), 1)
        pos = erg.positionen[0]
        self.assertEqual(pos['betrag'], '928.00')      # nur der Rest
        self.assertEqual(pos['end_to_end_id'], ss.opos_nr)
        self.assertLessEqual(len(pos['end_to_end_id']), 35)
        self.assertEqual(pos['seq_typ'], 'RCUR')
        self.assertEqual(pos['mandatsreferenz'], self.mandat.mandatsreferenz)
        self.assertEqual(pos['schuldner_iban'], self.mandat.iban)
        self.assertEqual(pos['faelligkeitsdatum'], EINZUG.isoformat())
        self.assertEqual(pos['sollstellung_ids'], [str(ss.id)])
        self.assertIn('02/2027', pos['verwendungszweck'])
        self.assertIn(self.mv.vertragsnummer, pos['verwendungszweck'])
        self.assertEqual(erg.als_dict()['summe'], '928.00')

    def test_mehrere_perioden_eine_position_e2e_der_aeltesten(self):
        s1 = self.sollstellung(FEB)
        s2 = self.sollstellung(MAERZ)
        pos = kandidaten(self.objekt, date(2027, 3, 31)).positionen
        self.assertEqual(len(pos), 1)
        self.assertEqual(pos[0]['betrag'], '2856.00')
        self.assertEqual(pos[0]['end_to_end_id'], s1.opos_nr)
        self.assertEqual(pos[0]['sollstellung_ids'], [str(s1.id), str(s2.id)])
        self.assertIn('02/2027-03/2027', pos[0]['verwendungszweck'])

    def test_nicht_faellige_sollstellung_nicht_enthalten(self):
        self.sollstellung(MAERZ)                       # faellig 01.03. > Einzugsdatum 28.02.
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual((erg.positionen, erg.ohne_mandat, erg.ausgeschlossen), ([], [], []))

    def test_stornierte_und_ausgeglichene_nicht_enthalten(self):
        from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
        ss = self.sollstellung(FEB)
        storniere_miet_sollstellung(ss, self.user, 'Test')
        self.assertEqual(kandidaten(self.objekt, EINZUG).positionen, [])
        self.sollstellung(MAERZ)
        self.zahle('1428.00', date(2027, 3, 2), sollstellungs_ids=None)
        self.assertEqual(kandidaten(self.objekt, date(2027, 3, 31)).positionen, [])

    def test_schreibt_nichts(self):
        self.sollstellung()
        vorher = (Buchung.objects.count(), MietZahlung.objects.count(), LastschriftLauf.objects.count())
        kandidaten(self.objekt, EINZUG)
        self.assertEqual(
            (Buchung.objects.count(), MietZahlung.objects.count(), LastschriftLauf.objects.count()), vorher)

    def test_weg_objekt_fehler(self):
        self.objekt.objekt_typ = 'WEG'
        self.objekt.umsatzsteuer_pflichtig = False
        self.objekt.save()
        with self.assertRaises(ValidationError):
            kandidaten(self.objekt, EINZUG)
        with self.assertRaises(ValidationError):
            erstelle_miet_lastschriftlauf(self.objekt, EINZUG, self.user)

    def test_auswahl_fremder_vertrag_fehler(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        fremd = lege_objekt('990499')
        lege_wj(fremd)
        mv_fremd = self.neuer_vertrag(objekt=fremd)
        with self.assertRaises(ValidationError):
            kandidaten(self.objekt, EINZUG, [mv_fremd.id])

    def test_auswahl_beschraenkt_und_meldet_vertrag_ohne_offene_posten(self):
        self.sollstellung()
        mv2 = self.neuer_vertrag_mit_mandat()
        erg = kandidaten(self.objekt, EINZUG, [mv2.id])
        self.assertEqual(erg.positionen, [])
        self.assertEqual(len(erg.ausgeschlossen), 1)
        self.assertEqual(erg.ausgeschlossen[0]['grund_typ'], 'keine_offenen_sollstellungen')

    def test_hinweis_ohne_glaeubiger_id(self):
        self.sollstellung()
        self.objekt.glaeubiger_id = ''
        self.objekt.save(update_fields=['glaeubiger_id'])
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual(len(erg.positionen), 1)
        self.assertTrue(any('Gläubiger-ID' in h for h in erg.hinweise))


class MandatsregelnTest(LsBasis):

    def setUp(self):
        super().setUp()
        self.sollstellung()

    def test_ohne_mandat_mit_grund_und_nicht_im_lauf(self):
        mv2 = self.neuer_vertrag()
        self.sollstellung(FEB, mv=mv2)
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual([p['vertragsnummer'] for p in erg.positionen], [self.mv.vertragsnummer])
        self.assertEqual(_gruende(erg.ohne_mandat), {mv2.vertragsnummer: 'Kein aktives SEPA-Mandat'})
        self.assertEqual(erg.ohne_mandat[0]['betrag'], '1428.00')
        lauf = self.lauf()
        self.assertEqual([p['vertragsnummer'] for p in lauf.positionen], [self.mv.vertragsnummer])
        self.assertEqual(len(lauf.ohne_mandat), 1)
        self.assertFalse(MietZahlung.objects.filter(mietvertrag=mv2).exists())

    def test_inaktives_mandat_wie_ohne_mandat(self):
        self.mandat.aktiv = False
        self.mandat.save(update_fields=['aktiv'])
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual(erg.positionen, [])
        self.assertEqual(len(erg.ohne_mandat), 1)
        with self.assertRaises(KeineEinziehbarenPositionen) as ctx:
            self.lauf()
        self.assertEqual(len(ctx.exception.ohne_mandat), 1)

    def test_mandat_nach_einzugsdatum_unterzeichnet_gilt_noch_nicht(self):
        self.mandat.unterzeichnet_am = date(2027, 3, 15)
        self.mandat.save(update_fields=['unterzeichnet_am'])
        self.assertEqual(len(kandidaten(self.objekt, EINZUG).ohne_mandat), 1)

    def test_mandat_anderer_person_ausgeschlossen(self):
        andere = Person.objects.create(person_typ='200', nachname='Altmieter')
        self.mandat.person = andere
        self.mandat.save(update_fields=['person'])
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual(erg.positionen, [])
        self.assertEqual(_gruende(erg.ausgeschlossen), {self.mv.vertragsnummer: 'Mandatsgeber nicht mehr Mieter'})
        with self.assertRaises(KeineEinziehbarenPositionen):
            self.lauf()

    def test_frst_mandat_wird_ab_4f3a_als_frst_position_eingezogen(self):
        self.mandat.sequence_type = 'FRST'
        self.mandat.save(update_fields=['sequence_type'])
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual(erg.ausgeschlossen, [])
        self.assertEqual([p['seq_typ'] for p in erg.positionen], ['FRST'])

    def test_mandat_ohne_iban_ausgeschlossen(self):
        self.mandat.iban = ''
        self.mandat.save(update_fields=['iban'])
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual(erg.ausgeschlossen[0]['grund_typ'], 'keine_iban')

    def test_beendeter_vertrag_ausgeschlossen(self):
        self.mv.status = 'beendet'
        self.mv.ende = date(2027, 2, 15)
        self.mv.save(update_fields=['status', 'ende'])
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual(erg.positionen, [])
        self.assertEqual(erg.ausgeschlossen[0]['grund_typ'], 'vertrag_beendet')

    def test_vertrag_ohne_mieterkonto_ausgeschlossen(self):
        mv2 = self.neuer_vertrag(mit_konto=False)
        self.neues_mandat(mv2)
        from apps.buchhaltung.models import MietSollstellung  # Sollstellung ohne Konto nicht anlegbar -> direkt pruefen
        erg = kandidaten(self.objekt, EINZUG)
        self.assertNotIn(mv2.vertragsnummer, [p['vertragsnummer'] for p in erg.positionen])
        self.assertFalse(MietSollstellung.objects.filter(mietvertrag=mv2).exists())

    def test_sammelmandat_der_person_zaehlt_nicht(self):
        self.mandat.aktiv = False
        self.mandat.save(update_fields=['aktiv'])
        SEPAMandat.objects.create(
            mandatsreferenz='SAMMEL-1', iban='DE02120300000000202051', unterzeichnet_am=date(2026, 1, 1),
            person=self.mv.mieter,
        )
        self.assertEqual(len(kandidaten(self.objekt, EINZUG).ohne_mandat), 1)


# ---------------------------------------------------------------------------
# Lauf + Verbuchung
# ---------------------------------------------------------------------------

class LaufIstTest(LsIstBasis):

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()

    def test_t12_ist_verbuchung_teilbuchungen_zum_faelligkeitsdatum_und_kopf_13650(self):
        lauf = self.lauf()
        z = self.zahlung_zu(lauf)
        kopf = self.kopf(z)
        self.assertEqual((kopf.soll_konto, kopf.haben_konto, kopf.personenkonto), (self.konto_13650, None, self.mv.personenkonto))
        self.assertEqual((kopf.betrag, kopf.buchungsdatum, kopf.buchungsart.nr), (D('1428.00'), EINZUG, '020'))
        teile = self.teilbuchungen(z)
        self.assertEqual(teile.count(), 4)
        self.assertEqual({t.buchungsdatum for t in teile}, {EINZUG})
        self.assertTrue(all(t.soll_konto is None and t.personenkonto_id == self.mv.personenkonto.id for t in teile))
        self.assertEqual(self.konto_saldo('41500'), D('1000.00'))
        self.assertEqual(self.konto_saldo('41600'), D('200.00'))
        self.assertEqual(self.konto_saldo('1776'), D('228.00'))
        self.assertEqual(-self.konto_saldo('13650'), D('1428.00'))      # Soll
        self.assertEqual(self.konto_saldo('18000'), D('0.00'))          # Bank erst mit der Sammelgutschrift
        self.assertEqual(self.pk_saldo(), D('0.00'))

    def test_zahlung_felder_status_und_nebenbuch(self):
        lauf = self.lauf()
        z = self.zahlung_zu(lauf)
        self.assertEqual((z.quelle, z.status, z.lastschrift_lauf_id, z.zahlungsdatum),
                         ('lastschrift', 'aktiv', lauf.id, EINZUG))
        self.assertEqual((z.betrag, z.betrag_zugeordnet, z.guthaben), (D('1428.00'), D('1428.00'), D('0.00')))
        self.assertEqual(z.idempotenz_schluessel, idempotenz_schluessel(lauf, self.mv.pk))
        self.assertIsNone(z.kontoumsatz_id)
        self.ss.refresh_from_db()
        self.assertEqual((self.ss.ist_betrag, self.ss.status), (D('1428.00'), 'ausgeglichen'))
        self.assertTrue(all(b.miet_sollstellung_id is None for b in Buchung.objects.filter(miet_zahlung=z)))

    def test_lauf_felder(self):
        lauf = self.lauf()
        self.assertEqual((lauf.quelle, lauf.status, lauf.lauf_quelle), ('miete', 'erstellt', 'manuell'))
        self.assertIsNone(lauf.hausgeld_sollstellungslauf_id)
        self.assertTrue(lauf.buchungen_erstellt)
        self.assertEqual((lauf.buchungen_datum, lauf.faelligkeitsdatum), (EINZUG, EINZUG))
        self.assertEqual((lauf.anzahl_positionen, lauf.gesamt_summe), (1, D('1428.00')))
        pos = lauf.positionen[0]
        z = self.zahlung_zu(lauf)
        self.assertEqual((pos['zahlung_id'], pos['buchung_id'], pos['belegnr']),
                         (str(z.id), str(z.buchung_id), z.buchung.belegnr))
        self.assertEqual(lauf.ohne_mandat, [])
        self.assertEqual(lauf.ausgeschlossen, [])

    def test_teilzahlung_vorher_position_nur_rest_und_summen(self):
        self.zahle('500.00', Z1)
        lauf = self.lauf()
        self.assertEqual(lauf.positionen[0]['betrag'], '928.00')
        z = self.zahlung_zu(lauf)
        self.assertEqual(z.betrag, D('928.00'))
        self.ss.refresh_from_db()
        self.assertEqual(self.ss.ist_betrag, D('1428.00'))
        # Summen ueber beide Zahlungen: wie T1/T2 (Erloese komplett, USt 228)
        self.assertEqual(self.konto_saldo('41500'), D('1000.00'))
        self.assertEqual(self.konto_saldo('41600'), D('200.00'))
        self.assertEqual(self.konto_saldo('1776'), D('228.00'))
        # 13650 nur in Hoehe des Einzugs
        self.assertEqual(-self.konto_saldo('13650'), D('928.00'))

    def test_zweiter_lauf_zieht_nicht_doppelt_ein(self):
        self.lauf()
        zahlungen = MietZahlung.objects.count()
        buchungen = Buchung.objects.count()
        with self.assertRaises(KeineEinziehbarenPositionen):
            self.lauf()
        self.assertEqual((MietZahlung.objects.count(), Buchung.objects.count()), (zahlungen, buchungen))
        self.assertEqual(LastschriftLauf.objects.filter(quelle='miete').count(), 1)
        self.assertEqual(kandidaten(self.objekt, EINZUG).positionen, [])

    def test_mehrere_perioden_eine_zahlung_alle_zuordnungen(self):
        self.sollstellung(MAERZ)
        lauf = self.lauf(date(2027, 3, 31))
        self.assertEqual(lauf.anzahl_positionen, 1)
        z = self.zahlung_zu(lauf)
        self.assertEqual(z.betrag, D('2856.00'))
        self.assertEqual(MietZahlungZuordnung.objects.filter(zahlung=z, storniert_am__isnull=True).count(), 4)
        self.assertEqual(self.konto_saldo('41500'), D('2000.00'))

    def test_invarianten_saldo_und_zahlungssumme(self):
        pk = self.mv.personenkonto
        self.assertEqual(saldi_je_personenkonto([pk])[pk.id]['saldo'], D('-1428.00'))
        self.lauf()
        self.assertEqual(saldi_je_personenkonto([pk])[pk.id]['saldo'], D('0.00'))
        zahlungen = MietZahlung.objects.filter(mietvertrag=self.mv, status='aktiv')
        summe_zahlung = zahlungen.aggregate(s=Sum('betrag'))['s']
        guthaben = sum((z.guthaben for z in zahlungen), D('0.00'))
        from apps.buchhaltung.models import MietSollstellung
        ist = MietSollstellung.objects.filter(mietvertrag=self.mv).aggregate(s=Sum('ist_betrag'))['s']
        self.assertEqual(summe_zahlung, ist + guthaben)

    def test_kontoauszug_zeigt_zahlungszeile(self):
        from apps.konten.services.personenkonto_service import baue_kontoauszug
        self.lauf()
        auszug = baue_kontoauszug(self.mv.personenkonto)
        zahlungen = [p for p in auszug['positionen'] if p.get('zahlung_id')]
        self.assertEqual(len(zahlungen), 1)
        self.assertEqual(zahlungen[0]['haben'], 1428.0)
        self.assertEqual(auszug['positionen'][-1]['saldo'], 0.0)

    def test_kontoauszug_traegt_herkunft_lastschrift(self):
        from apps.konten.services.personenkonto_service import baue_kontoauszug
        lauf = self.lauf()
        auszug = baue_kontoauszug(self.mv.personenkonto)
        zeile = [p for p in auszug['positionen'] if p.get('zahlung_id')][0]
        self.assertEqual(zeile['quelle'], 'lastschrift')
        self.assertEqual(zeile['lastschrift_lauf_id'], str(lauf.id))

    def test_kontoauszug_traegt_herkunft_manuell(self):
        from apps.konten.services.personenkonto_service import baue_kontoauszug
        self.zahle('100.00')
        auszug = baue_kontoauszug(self.mv.personenkonto)
        zeile = [p for p in auszug['positionen'] if p.get('zahlung_id')][0]
        self.assertEqual(zeile['quelle'], 'manuell')
        self.assertIsNone(zeile['lastschrift_lauf_id'])


class LaufSollTest(LsBasis):

    def test_t12_soll_nur_kopf_soll_13650_an_personenkonto(self):
        ss = self.sollstellung()
        lauf = self.lauf()
        z = self.zahlung_zu(lauf)
        buchungen = Buchung.objects.filter(miet_zahlung=z)
        self.assertEqual(buchungen.count(), 1)
        kopf = buchungen.get()
        self.assertEqual((kopf.soll_konto, kopf.haben_konto, kopf.personenkonto),
                         (self.konto_13650, None, self.mv.personenkonto))
        self.assertFalse(Buchung.objects.filter(miet_zahlung=z, haben_konto__kontonummer__in=['41500', '41600', '1776']).exists())
        # Nebenbuch getilgt
        ss.refresh_from_db()
        self.assertEqual(ss.ist_betrag, D('1428.00'))
        self.assertEqual(MietZahlungZuordnung.objects.filter(zahlung=z).count(), 2)
        self.assertEqual(self.pk_saldo(), D('0.00'))      # Sollstellung (Soll) und Einzug (Haben) gleichen sich aus

    def test_zweiter_lauf_soll_kein_doppeleinzug(self):
        self.sollstellung()
        self.lauf()
        with self.assertRaises(KeineEinziehbarenPositionen):
            self.lauf()
        self.assertEqual(MietZahlung.objects.count(), 1)


class LaufSteuerfreiTest(LsSteuerfreiBasis):

    def test_steuerfrei_ist_ohne_ust_zeile(self):
        self.sollstellung()
        lauf = self.lauf()
        z = self.zahlung_zu(lauf)
        self.assertEqual(lauf.positionen[0]['betrag'], '1200.00')
        self.assertEqual(self.teilbuchungen(z).count(), 2)
        self.assertEqual(self.konto_saldo('41500'), D('1000.00'))
        self.assertEqual(self.konto_saldo('41600'), D('200.00'))


# ---------------------------------------------------------------------------
# Fehlerfaelle, kein Teilzustand
# ---------------------------------------------------------------------------

class FehlerTest(LsIstBasis):
    """Dezember-Sollstellung (WJ 2027, 41500/41600/1776 vorhanden), Einzug im Januar 2028 (WJ 2028 teils ohne Konten)."""
    EINZUG_2028 = date(2028, 1, 5)

    def setUp(self):
        super().setUp()
        self.mv_steuerfrei = self.neuer_vertrag_mit_mandat(option=False)
        self.sollstellung(date(2027, 12, 1))
        self.sollstellung(date(2027, 12, 1), mv=self.mv_steuerfrei)

    def wj2028(self, mit_ust=False, mit_13650=True, mit_41500=True, bank=True):
        wj = lege_wj(self.objekt, 2028, mit_konten=False)
        if mit_41500:
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer='41500', kontoname='Erloese Miete')
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer='41600', kontoname='Erloese NK')
        if mit_ust:
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer='1776', kontoname='USt')
        if mit_13650:
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer='13650', kontoname='Forderungen aus Lastschrift', kontoart='standard')
        if bank:
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        return wj

    def test_fehlendes_ust_konto_schliesst_nur_diesen_vertrag_aus(self):
        self.wj2028(mit_ust=False)                      # 1776 fehlt: pflichtiger Vertrag scheitert, steuerfreier nicht
        lauf = self.lauf(self.EINZUG_2028)
        self.assertEqual([p['vertragsnummer'] for p in lauf.positionen], [self.mv_steuerfrei.vertragsnummer])
        self.assertEqual(len(lauf.ausgeschlossen), 1)
        fehler = lauf.ausgeschlossen[0]
        self.assertEqual((fehler['vertragsnummer'], fehler['grund_typ']), (self.mv.vertragsnummer, 'buchungsfehler'))
        self.assertIn('1776', fehler['grund'])
        # kein Teilzustand: nichts fuer den ausgeschlossenen Vertrag
        self.assertFalse(MietZahlung.objects.filter(mietvertrag=self.mv).exists())
        self.assertFalse(Buchung.objects.filter(personenkonto=self.mv.personenkonto, miet_zahlung__isnull=False).exists())
        from apps.buchhaltung.models import MietSollstellung
        self.assertEqual(MietSollstellung.objects.get(mietvertrag=self.mv).ist_betrag, D('0.00'))

    def test_xml_enthaelt_nur_verbuchte_positionen(self):
        self.wj2028(mit_ust=False)
        lauf = self.lauf(self.EINZUG_2028)
        wurzel = ET.fromstring(lastschrift_xml(lauf))
        tx = wurzel.findall('.//p:DrctDbtTxInf', NS)
        self.assertEqual(len(tx), 1)
        self.assertEqual(wurzel.find('.//p:GrpHdr/p:NbOfTxs', NS).text, '1')
        self.assertEqual(wurzel.find('.//p:GrpHdr/p:CtrlSum', NS).text, '1200.00')
        self.assertEqual(tx[0].find('p:PmtId/p:EndToEndId', NS).text,
                         lauf.positionen[0]['end_to_end_id'])

    def test_alle_scheitern_kein_lauf_kein_teilzustand(self):
        self.wj2028(mit_41500=False)                    # weder Erloes- noch USt-Konten
        buchungen = Buchung.objects.count()
        with self.assertRaises(KeineEinziehbarenPositionen) as ctx:
            self.lauf(self.EINZUG_2028)
        self.assertEqual(len(ctx.exception.ausgeschlossen), 2)
        self.assertRegex(str(ctx.exception.messages), r'Konto 41[56]00')
        self.assertEqual(LastschriftLauf.objects.count(), 0)
        self.assertEqual(MietZahlung.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), buchungen)

    def test_fehlendes_konto_13650_im_wj_kein_lauf(self):
        self.wj2028(mit_ust=True, mit_13650=False)
        buchungen = Buchung.objects.count()
        with self.assertRaises(KeineEinziehbarenPositionen) as ctx:
            self.lauf(self.EINZUG_2028)
        self.assertIn('13650', ' '.join(ctx.exception.messages))
        self.assertEqual((LastschriftLauf.objects.count(), MietZahlung.objects.count(), Buchung.objects.count()),
                         (0, 0, buchungen))

    def test_wj_fehlt_oder_abgeschlossen_objektweiter_fehler(self):
        with self.assertRaises(ValidationError):
            self.lauf(date(2029, 1, 5))                 # kein WJ 2029
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        with self.assertRaises(ValidationError):
            self.lauf(date(2027, 12, 20))
        self.assertEqual(LastschriftLauf.objects.count(), 0)

    def test_ohne_glaeubiger_id_oder_bankkonto_kein_lauf(self):
        self.objekt.glaeubiger_id = ''
        self.objekt.save(update_fields=['glaeubiger_id'])
        with self.assertRaises(ValidationError):
            self.lauf(date(2027, 12, 20))
        self.objekt.glaeubiger_id = 'DE98ZZZ09999999999'
        self.objekt.save(update_fields=['glaeubiger_id'])
        self.bankkonto.delete()
        with self.assertRaises(ValidationError):
            self.lauf(date(2027, 12, 20))
        self.assertEqual(LastschriftLauf.objects.count(), 0)

    def test_constraint_miete_lauf_nicht_mit_hausgeldlauf(self):
        hg = HausgeldSollstellungslauf.objects.create(
            objekt=self.objekt, periode=date(2027, 12, 1), erstellt_von=self.user,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            LastschriftLauf.objects.create(
                objekt=self.objekt, quelle='miete', hausgeld_sollstellungslauf=hg,
                faelligkeitsdatum=date(2027, 12, 20), erstellt_von=self.user,
            )
        # Hausgeld-Lauf mit und ohne Bezug bleibt moeglich (Bestand)
        LastschriftLauf.objects.create(
            objekt=self.objekt, hausgeld_sollstellungslauf=hg, faelligkeitsdatum=date(2027, 12, 20),
            erstellt_von=self.user,
        )
        LastschriftLauf.objects.create(
            objekt=self.objekt, faelligkeitsdatum=date(2027, 12, 20), erstellt_von=self.user,
        )


# ---------------------------------------------------------------------------
# XML
# ---------------------------------------------------------------------------

class XmlTest(LsIstBasis):

    def setUp(self):
        super().setUp()
        self.mv2 = self.neuer_vertrag_mit_mandat()
        self.mv3 = self.neuer_vertrag_mit_mandat(kalt='500.00', nk='100.00')
        self.ss1 = self.sollstellung()
        self.ss2 = self.sollstellung(mv=self.mv2)
        self.ss3 = self.sollstellung(mv=self.mv3)
        self.zahle('500.00', Z1, mv=self.mv2)         # mv2: Rest 928

    def test_summe_anzahl_e2e_eindeutig(self):
        lauf = self.lauf()
        self.assertEqual(lauf.anzahl_positionen, 3)
        erwartet = D('1428.00') + D('928.00') + D('714.00')
        self.assertEqual(lauf.gesamt_summe, erwartet)
        wurzel = ET.fromstring(lastschrift_xml(lauf))
        tx = wurzel.findall('.//p:DrctDbtTxInf', NS)
        self.assertEqual(len(tx), 3)
        self.assertEqual(wurzel.find('.//p:GrpHdr/p:NbOfTxs', NS).text, '3')
        self.assertEqual(D(wurzel.find('.//p:GrpHdr/p:CtrlSum', NS).text), erwartet)
        e2e = [t.find('p:PmtId/p:EndToEndId', NS).text for t in tx]
        self.assertEqual(len(set(e2e)), 3)
        self.assertEqual(set(e2e), {self.ss1.opos_nr, self.ss2.opos_nr, self.ss3.opos_nr})
        self.assertTrue(all(len(e) <= 35 for e in e2e))
        betraege = sorted(D(t.find('p:InstdAmt', NS).text) for t in tx)
        self.assertEqual(betraege, sorted([D('1428.00'), D('928.00'), D('714.00')]))
        self.assertEqual({e.text for e in wurzel.findall('.//p:SeqTp', NS)}, {'RCUR'})
        self.assertEqual({e.text for e in wurzel.findall('.//p:ReqdColltnDt', NS)}, {EINZUG.isoformat()})
        mandate = {SEPAMandat.objects.get(mietvertrag=mv, aktiv=True).mandatsreferenz
                   for mv in (self.mv, self.mv2, self.mv3)}
        self.assertEqual({e.text for e in wurzel.findall('.//p:MndtId', NS)}, mandate)
        self.assertEqual(wurzel.find('.//p:CdtrSchmeId//p:Othr/p:Id', NS).text, 'DE98ZZZ09999999999')
        self.assertEqual(wurzel.find('.//p:CdtrAcct//p:IBAN', NS).text, self.bankkonto.iban)

    def test_dateiname_nach_weg_muster(self):
        lauf = self.lauf()
        self.assertEqual(lauf_dateiname(lauf), f'lastschrift_20270228_{self.objekt.objektnummer}.xml')

    def test_xml_nur_fuer_mietlauf(self):
        lauf = self.lauf()
        lauf.quelle = 'hausgeld'
        with self.assertRaises(ValidationError):
            lastschrift_xml(lauf)

    def test_zwei_laeufe_zwei_xml_dateien_nach_ruecklastschrift_moeglich(self):
        """Der UniqueConstraint (lauf, mietvertrag) gilt je Lauf: ein neuer Lauf fuer denselben Vertrag ist moeglich."""
        from apps.buchhaltung.services.miet_zahlung_service import ruecklastschrift_miet_zahlung
        lauf1 = self.lauf()
        z = self.zahlung_zu(lauf1, self.mv)
        ruecklastschrift_miet_zahlung(z, self.user, 'Konto nicht gedeckt', date(2027, 3, 3), self.bank_konto)
        lauf2 = self.lauf(date(2027, 3, 4))
        self.assertEqual([p['vertragsnummer'] for p in lauf2.positionen], [self.mv.vertragsnummer])
        self.assertEqual(lauf2.positionen[0]['betrag'], '1428.00')
        self.assertEqual(lauf2.positionen[0]['end_to_end_id'], self.ss1.opos_nr)
        self.assertEqual(MietZahlung.objects.filter(mietvertrag=self.mv, lastschrift_lauf__isnull=False).count(), 2)
