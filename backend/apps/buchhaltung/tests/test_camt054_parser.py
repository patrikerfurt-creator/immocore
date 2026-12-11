"""Stufe 4f-1a: camt.054-Parser (reine Funktion). Fixtures: tests/fixtures/camt054/ (ISO-20022-Standardstruktur, synthetisch)."""
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from django.test import SimpleTestCase

from apps.buchhaltung.services.camt054_parser import (
    ROHDATEN_MAX_BYTES, Camt054ParseError, parse_camt054,
)

FIXTURES = Path(__file__).parent / 'fixtures' / 'camt054'
IBAN = 'DE02120300000000202051'


def _lade(name):
    return (FIXTURES / name).read_bytes()


class ParserV02Test(SimpleTestCase):

    def test_einzelne_txdtls_alle_felder(self):
        erg = parse_camt054(_lade('v02_einzeln_am04.xml'))
        self.assertEqual((erg.version, erg.anzahl_ntry, erg.uebersprungen, erg.fehler), ('001.02', 1, 0, []))
        self.assertEqual(len(erg.transaktionen), 1)
        t = erg.transaktionen[0]
        self.assertEqual(t.konto_iban, IBAN)
        self.assertEqual((t.ntry_ref, t.ntry_acct_svcr_ref, t.tx_acct_svcr_ref), ('NTRY-1', 'NTRYSVC-NTRY-1', 'TXREF'))
        self.assertEqual((t.end_to_end_id, t.mandats_id), ('E2EV02000000001', 'MND-V02-1'))
        self.assertEqual((t.betrag_original, t.betrag_buchung, t.waehrung), (D('1428.00'), D('1428.00'), 'EUR'))
        self.assertEqual(t.gebuehr, D('8.50'))                      # zwei Chrgs/Amt summiert
        self.assertEqual((t.buchungsdatum, t.valutadatum), (date(2027, 3, 3), date(2027, 3, 3)))
        self.assertEqual(t.bktxcd, 'PMNT/IDDT/UPDD')
        self.assertEqual(t.r_code, 'AM04')
        self.assertIn('AM04', t.r_zusatzinfo)
        self.assertEqual(t.original_faelligkeit, date(2027, 2, 26))
        self.assertEqual((t.schuldner_name, t.schuldner_iban), ('Erika Testmieterin', 'DE89370400440532013000'))
        self.assertIn('E2EV02000000001', t.rohdaten)

    def test_mehrere_txdtls_je_transaktion_ein_ergebnis(self):
        erg = parse_camt054(_lade('v02_mehrere_txdtls.xml'))
        self.assertEqual(erg.anzahl_ntry, 1)
        self.assertEqual(
            [(t.end_to_end_id, t.r_code, t.betrag_original, t.betrag_buchung) for t in erg.transaktionen],
            [('E2EV02000000002', 'AC04', D('1000.00'), D('1000.00')),
             ('E2EV02000000003', 'MD06', D('1000.00'), D('1000.00'))],
        )
        # Ntry/Amt (2000) ist die Summe: darf nicht als Originalbetrag je Transaktion gelten
        self.assertNotIn(D('2000.00'), {t.betrag_original for t in erg.transaktionen})
        self.assertEqual([t.gebuehr for t in erg.transaktionen], [None, D('3.25')])   # Rcrd/Amt summiert

    def test_dttm_statt_dt_und_nur_bktxcd_updd_ohne_rtrinf(self):
        erg = parse_camt054(_lade('v02_dttm_ohne_rtrinf_updd.xml'))
        self.assertEqual(len(erg.transaktionen), 1)
        t = erg.transaktionen[0]
        self.assertEqual((t.buchungsdatum, t.valutadatum), (date(2027, 3, 3), date(2027, 3, 4)))
        self.assertEqual((t.r_code, t.r_zusatzinfo, t.bktxcd), ('', '', 'PMNT/IDDT/UPDD'))

    def test_gemischte_datei_crdt_und_belastungsavis_uebersprungen(self):
        erg = parse_camt054(_lade('v02_gemischt_crdt.xml'))
        self.assertEqual((erg.anzahl_ntry, erg.uebersprungen), (4, 2))
        self.assertEqual([(t.end_to_end_id, t.r_code) for t in erg.transaktionen],
                         [('E2EV02000000006', 'MS02'), ('E2EV02000000007', 'AG01')])


class ParserV08Test(SimpleTestCase):

    def test_v08_einzeln(self):
        erg = parse_camt054(_lade('v08_einzeln_md01.xml'))
        self.assertEqual((erg.version, len(erg.transaktionen)), ('001.08', 1))
        t = erg.transaktionen[0]
        self.assertEqual((t.end_to_end_id, t.mandats_id, t.tx_id), ('E2EV08000000001', 'MND-V08-1', 'TXID-TXREF08'))
        self.assertEqual((t.betrag_original, t.gebuehr, t.r_code), (D('1428.00'), D('4.00'), 'MD01'))
        self.assertEqual(t.buchungsdatum, date(2027, 3, 3))             # aus DtTm
        self.assertEqual(t.schuldner_name, 'Max Testmieter')            # v08: Dbtr/Pty/Nm

    def test_v08_mehrere_txdtls_ttlchrgs_und_proprietaerer_code(self):
        erg = parse_camt054(_lade('v08_mehrere_txdtls.xml'))
        a, b = erg.transaktionen
        self.assertEqual((a.end_to_end_id, a.betrag_original, a.betrag_buchung, a.gebuehr, a.r_code),
                         ('E2EV08000000002', D('1000.00'), D('1000.00'), D('6.50'), 'AM04'))
        self.assertEqual((b.end_to_end_id, b.betrag_original, b.gebuehr, b.r_code),
                         ('E2EV08000000003', D('600.00'), None, 'MS03'))     # Rsn/Prtry


class ParserRobustheitTest(SimpleTestCase):

    def test_kaputtes_xml_wirft_parse_error(self):
        with self.assertRaises(Camt054ParseError):
            parse_camt054(_lade('kaputt.xml'))

    def test_falsche_wurzel_wirft_parse_error(self):
        with self.assertRaises(Camt054ParseError):
            parse_camt054(b'<Document><BkToCstmrStmt/></Document>')

    def test_doctype_wird_abgelehnt(self):
        xml = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><Document><BkToCstmrDbtCdtNtfctn/></Document>'
        with self.assertRaises(Camt054ParseError):
            parse_camt054(xml)

    def test_ohne_namespace_und_unbekannte_version(self):
        xml = (_lade('v02_einzeln_am04.xml').decode()
               .replace(' xmlns="urn:iso:std:iso:20022:tech:xsd:camt.054.001.02"', ''))
        erg = parse_camt054(xml)
        self.assertEqual((erg.version, len(erg.transaktionen)), ('', 1))
        neu = _lade('v02_einzeln_am04.xml').decode().replace('camt.054.001.02', 'camt.054.001.11')
        erg = parse_camt054(neu)
        self.assertEqual((erg.version, len(erg.transaktionen)), ('001.11', 1))

    def test_str_und_bytes_liefern_gleiches_ergebnis(self):
        roh = _lade('v02_mehrere_txdtls.xml')
        self.assertEqual(
            [t.end_to_end_id for t in parse_camt054(roh).transaktionen],
            [t.end_to_end_id for t in parse_camt054(roh.decode('utf-8')).transaktionen],
        )

    def test_rohdaten_auf_8kb_gekuerzt(self):
        lang = 'x' * 20000
        xml = _lade('v02_einzeln_am04.xml').decode().replace('Rueckgabegrund AM04', lang)
        t = parse_camt054(xml).transaktionen[0]
        self.assertLessEqual(len(t.rohdaten.encode('utf-8')), ROHDATEN_MAX_BYTES)
        self.assertGreater(len(t.rohdaten), 1000)

    def test_ungueltiger_betrag_landet_in_fehler_nicht_in_transaktionen(self):
        # der Betrag steht mehrfach (Ntry/Amt, InstdAmt, TxAmt): alle 900.00 unlesbar machen
        xml = _lade('v02_gemischt_crdt.xml').decode().replace('>900.00<', '>abc<')
        erg = parse_camt054(xml)
        self.assertEqual([t.end_to_end_id for t in erg.transaktionen], ['E2EV02000000007'])
        self.assertEqual(len(erg.fehler), 1)
        self.assertNotIn('Testmieterin', str(erg.fehler))

    def test_belastung_mit_rvslind_ist_storno_und_wird_uebersprungen(self):
        basis = _lade('v02_einzeln_am04.xml').decode()
        storno = basis.replace('<CdtDbtInd>DBIT</CdtDbtInd>', '<CdtDbtInd>DBIT</CdtDbtInd><RvslInd>true</RvslInd>')
        erg = parse_camt054(storno)
        self.assertEqual((len(erg.transaktionen), erg.uebersprungen), (0, 1))

    def test_eintrag_ohne_txdtls_wird_nicht_zur_transaktion(self):
        xml = (b'<Document><BkToCstmrDbtCdtNtfctn><Ntfctn><Ntry><Amt Ccy="EUR">10.00</Amt><CdtDbtInd>DBIT</CdtDbtInd>'
               b'</Ntry></Ntfctn></BkToCstmrDbtCdtNtfctn></Document>')
        erg = parse_camt054(xml)
        self.assertEqual((erg.anzahl_ntry, len(erg.transaktionen), erg.uebersprungen), (1, 0, 1))
