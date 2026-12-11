"""Stufe 4f-1b: Mieter-Rücklastschrift-Hinweise aus der camt.054 — Zuordnung, Idempotenz, F8 und: es wird NIE gebucht."""
import logging
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.forms.models import model_to_dict
from django.test import TestCase

from apps.buchhaltung.models import (
    BankErkennungsLog, Buchung, Buchungsart, CamtImportLog, HausgeldSollstellung, HausgeldSollstellungslauf,
    Kontoumsatz, MietRuecklastschriftHinweis, MietSollstellung, MietZahlung, MietZahlungZuordnung,
)
from apps.buchhaltung.services import camt054_service, miet_ruecklastschrift_hinweis_service as hinweis_service
from apps.buchhaltung.services.camt054_parser import Camt054Transaktion
from apps.buchhaltung.services.camt054_service import verarbeite_camt054
from apps.buchhaltung.services.miet_zahlung_service import (
    ruecklastschrift_miet_zahlung, storniere_miet_zahlung,
)
from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr
from apps.buchhaltung.tests.miet_lastschrift_hilfen import D, MAERZ, LsBasis
from apps.objekte.models import Einheit, Objekt
from apps.personen.models import EigentumsVerhaeltnis, Person

User = get_user_model()
RUECK = date(2027, 3, 3)
NOTIZ_ALT = "camt.054 angenommen ({n} Einträge). Verarbeitung erfolgt mit Mahnwesen-Spec."


def tx_xml(e2e, betrag='1428.00', rcode='AM04', mndt='', ref='TX-1', chrgs=''):
    mndt = f'<MndtId>{mndt}</MndtId>' if mndt else ''
    return (
        f'<TxDtls><Refs><AcctSvcrRef>{ref}</AcctSvcrRef><EndToEndId>{e2e}</EndToEndId>{mndt}</Refs>'
        f'<AmtDtls><InstdAmt><Amt Ccy="EUR">{betrag}</Amt></InstdAmt></AmtDtls>{chrgs}'
        f'<RltdPties><Dbtr><Nm>Erika Testmieterin</Nm></Dbtr></RltdPties>'
        f'<RtrInf><Rsn><Cd>{rcode}</Cd></Rsn></RtrInf></TxDtls>'
    )


def camt054(*txs, ntry_ref='NTRY-1', buchungsdatum='2027-03-03', betrag=None):
    """Eine camt.054 (001.02) mit je einem Ntry pro Transaktion."""
    ntries = ''.join(
        f'<Ntry><NtryRef>{ntry_ref}-{i}</NtryRef><Amt Ccy="EUR">{betrag or "1428.00"}</Amt><CdtDbtInd>DBIT</CdtDbtInd>'
        f'<BookgDt><Dt>{buchungsdatum}</Dt></BookgDt><ValDt><Dt>{buchungsdatum}</Dt></ValDt>'
        f'<BkTxCd><Domn><Cd>PMNT</Cd><Fmly><Cd>IDDT</Cd><SubFmlyCd>UPDD</SubFmlyCd></Fmly></Domn></BkTxCd>'
        f'<NtryDtls>{tx}</NtryDtls></Ntry>'
        for i, tx in enumerate(txs)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.054.001.02">'
        '<BkToCstmrDbtCdtNtfctn><GrpHdr><MsgId>T</MsgId></GrpHdr><Ntfctn><Id>N</Id>'
        '<Acct><Id><IBAN>DE02120300000000202051</IBAN></Id></Acct>' + ntries + '</Ntfctn></BkToCstmrDbtCdtNtfctn></Document>'
    )


def verarbeite(xml):
    log = CamtImportLog.objects.create(typ='camt054', anzahl_dateien=1)
    log._xml_inhalt = xml
    verarbeite_camt054(log)
    log.refresh_from_db()
    return log


class _Basis(LsBasis):
    """Sollstellung Februar, Lastschriftlauf (Einzug 28.02.2027), Zahlung ``self.z``; E2E = OPOS-Nr. der Sollstellung."""

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()
        self.lauf1 = self.lauf()
        self.z = self.zahlung_zu(self.lauf1)
        self.e2e = self.ss.opos_nr

    def mandat_ref(self):
        return self.mandat.mandatsreferenz

    def hinweis(self, **filter):
        return MietRuecklastschriftHinweis.objects.get(**filter)

    def rueck_buche(self, zahlung):
        """Test-Vorbereitung: bucht die Rücklastschrift wie ein Sachbearbeiter (NICHT durch 4f-1)."""
        return ruecklastschrift_miet_zahlung(zahlung, self.user, 'Konto nicht gedeckt (AM04)', RUECK, self.bank_konto)

    def folgeeinzug(self, einzug=date(2027, 3, 28)):
        self.rueck_buche(self.z)
        lauf2 = self.lauf(einzug)
        return lauf2, self.zahlung_zu(lauf2)


class ZuordnungTest(_Basis):

    def test_eindeutig_alle_felder_und_log(self):
        chrgs = '<Chrgs><Amt Ccy="EUR">4.50</Amt></Chrgs>'
        log = verarbeite(camt054(tx_xml(self.e2e, mndt=self.mandat_ref(), chrgs=chrgs)))
        h = self.hinweis()
        self.assertEqual((h.ergebnis, h.status), ('eindeutig', 'offen'))
        self.assertEqual((h.miet_zahlung, h.sollstellung, h.objekt), (self.z, self.ss, self.objekt))
        self.assertEqual((h.e2e, h.r_code, h.gebuehr, h.betrag_original, h.betrag_buchung, h.waehrung),
                         (self.e2e, 'AM04', D('4.50'), D('1428.00'), D('1428.00'), 'EUR'))
        self.assertEqual((h.konto_iban, h.mandatsreferenz, h.buchungsdatum), ('DE02120300000000202051', self.mandat_ref(), RUECK))
        self.assertEqual(h.import_log, log)
        self.assertEqual(len(h.schluessel), 64)
        self.assertEqual([k['zahlung_id'] for k in h.kandidaten], [str(self.z.pk)])
        self.assertTrue(h.begruendung)
        # Log: alle R-Einträge sind Miete
        self.assertEqual((log.status, log.anzahl_importiert, log.anzahl_duplikate, log.anzahl_erkannt, log.fehler_details),
                         ('miet_hinweise', 1, 0, 1, []))
        self.assertTrue(log.notiz.startswith('camt.054 angenommen (1 Einträge).'))

    def test_betrag_abweichend(self):
        verarbeite(camt054(tx_xml(self.e2e, betrag='1000.00'), betrag='1000.00'))
        h = self.hinweis()
        self.assertEqual(h.ergebnis, 'betrag_abweichend')
        self.assertEqual(h.miet_zahlung, self.z)               # genau eine aktive Zahlung -> nur Vorschlag

    def test_keine_lastschrift(self):
        ss2 = self.sollstellung(periode=MAERZ)                  # Sollstellung ohne Lastschrift
        verarbeite(camt054(tx_xml(ss2.opos_nr)))
        h = self.hinweis()
        self.assertEqual((h.ergebnis, h.miet_zahlung, h.sollstellung, h.objekt), ('keine_lastschrift', None, ss2, self.objekt))

    def test_bereits_zurueckgegeben(self):
        self.rueck_buche(self.z)
        verarbeite(camt054(tx_xml(self.e2e)))
        h = self.hinweis()
        self.assertEqual((h.ergebnis, h.miet_zahlung), ('bereits_zurueckgegeben', self.z))

    def test_storniert(self):
        storniere_miet_zahlung(self.z, 'Test', self.user)
        verarbeite(camt054(tx_xml(self.e2e)))
        h = self.hinweis()
        self.assertEqual((h.ergebnis, h.miet_zahlung), ('storniert', self.z))

    def test_erneuter_einzug_gleiche_e2e_waehlt_die_aktive_zahlung(self):
        lauf2, z2 = self.folgeeinzug()
        self.assertEqual(lauf2.positionen[0]['end_to_end_id'], self.e2e)       # Voraussetzung: gleiche E2E
        verarbeite(camt054(tx_xml(self.e2e)))
        h = self.hinweis()
        self.assertEqual((h.ergebnis, h.miet_zahlung), ('eindeutig', z2))
        self.assertEqual(len(h.kandidaten), 2)
        self.assertEqual({k['zahlung_id']: k['in_frage'] for k in h.kandidaten},
                         {str(self.z.pk): False, str(z2.pk): True})

    def _zwei_aktive(self):
        lauf2, z2 = self.folgeeinzug()
        MietZahlung.objects.filter(pk=self.z.pk).update(status='aktiv')       # Test-Fabrikation: beide aktiv
        return z2

    def test_mehrdeutig_wenn_nichts_eingrenzt(self):
        self._zwei_aktive()
        verarbeite(camt054(tx_xml(self.e2e), buchungsdatum='2027-03-30'))
        h = self.hinweis()
        self.assertEqual((h.ergebnis, h.miet_zahlung), ('mehrdeutig', None))
        self.assertEqual(len(h.kandidaten), 2)
        self.assertTrue(all(k['in_frage'] for k in h.kandidaten))

    def test_einzugsdatum_grenzt_ein(self):
        self._zwei_aktive()
        verarbeite(camt054(tx_xml(self.e2e), buchungsdatum='2027-03-05'))      # nur Lauf 1 (28.02.) liegt davor
        h = self.hinweis()
        self.assertEqual((h.ergebnis, h.miet_zahlung), ('eindeutig', self.z))

    def test_mandatsreferenz_grenzt_ein(self):
        z2 = self._zwei_aktive()
        lauf2 = z2.lastschrift_lauf
        pos = dict(lauf2.positionen[0], mandatsreferenz='ANDERES-MANDAT')
        lauf2.positionen = [pos]
        lauf2.save(update_fields=['positionen'])
        verarbeite(camt054(tx_xml(self.e2e, mndt=self.mandat_ref()), buchungsdatum='2027-03-30'))
        self.assertEqual(self.hinweis().miet_zahlung, self.z)

    def test_original_faelligkeit_grenzt_ein(self):
        self._zwei_aktive()
        xml = camt054(tx_xml(self.e2e), buchungsdatum='2027-03-30').replace(
            '<RtrInf>', '<RltdDts><IntrBkSttlmDt>2027-03-28</IntrBkSttlmDt></RltdDts><RtrInf>')
        verarbeite(xml)
        self.assertEqual(self.hinweis().miet_zahlung.lastschrift_lauf.faelligkeitsdatum, date(2027, 3, 28))

    def test_kein_vorschlag_fuer_den_rueckgabegrund(self):
        verarbeite(camt054(tx_xml(self.e2e, rcode='MD06')))
        h = self.hinweis()
        self.assertEqual(h.r_code, 'MD06')
        self.assertFalse(hasattr(h, 'grund_code'))


class IdempotenzUndDoppeltTest(_Basis):

    def test_doppel_upload_ein_hinweis_ein_duplikat(self):
        xml = camt054(tx_xml(self.e2e))
        log1 = verarbeite(xml)
        log2 = verarbeite(xml)
        self.assertEqual(MietRuecklastschriftHinweis.objects.count(), 1)
        self.assertEqual((log1.anzahl_importiert, log1.anzahl_duplikate), (1, 0))
        self.assertEqual((log2.status, log2.anzahl_importiert, log2.anzahl_duplikate), ('miet_hinweise', 0, 1))
        self.assertEqual(self.hinweis().import_log, log1)

    def test_fachliches_duplikat_mit_anderen_referenzen_wird_doppelt(self):
        verarbeite(camt054(tx_xml(self.e2e, ref='TX-A'), ntry_ref='A'))
        verarbeite(camt054(tx_xml(self.e2e, ref='TX-B'), ntry_ref='B'))
        a, b = MietRuecklastschriftHinweis.objects.order_by('erstellt_am')
        self.assertEqual((a.ergebnis, a.miet_zahlung), ('eindeutig', self.z))
        self.assertEqual((b.ergebnis, b.miet_zahlung, b.sollstellung), ('doppelt', None, self.ss))

    def test_verworfener_hinweis_blockiert_neuen_hinweis_nicht(self):
        verarbeite(camt054(tx_xml(self.e2e, ref='TX-A'), ntry_ref='A'))
        a = self.hinweis()
        a.status, a.verworfen_grund = 'verworfen', 'Fehlalarm'
        a.save()
        verarbeite(camt054(tx_xml(self.e2e, ref='TX-B'), ntry_ref='B'))
        self.assertEqual(MietRuecklastschriftHinweis.objects.exclude(pk=a.pk).get().ergebnis, 'eindeutig')

    def test_datenbank_riegel_zweiter_aktiver_hinweis_zur_selben_zahlung(self):
        verarbeite(camt054(tx_xml(self.e2e)))
        h = self.hinweis()
        felder = {k: getattr(h, k) for k in (
            'import_log', 'konto_iban', 'e2e', 'betrag_original', 'betrag_buchung', 'ergebnis', 'miet_zahlung')}
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietRuecklastschriftHinweis.objects.create(schluessel='x' * 64, **felder)

    def test_race_integrityerror_im_savepoint_wird_zu_doppelt(self):
        verarbeite(camt054(tx_xml(self.e2e, ref='TX-A'), ntry_ref='A'))
        with mock.patch.object(hinweis_service, '_hat_aktiven_hinweis', return_value=False):   # Vorab-Prüfung übersehen
            log = verarbeite(camt054(tx_xml(self.e2e, ref='TX-B'), ntry_ref='B'))
        self.assertEqual(MietRuecklastschriftHinweis.objects.count(), 2)
        self.assertEqual(MietRuecklastschriftHinweis.objects.filter(ergebnis='doppelt', miet_zahlung=None).count(), 1)
        self.assertEqual((log.status, log.anzahl_importiert), ('miet_hinweise', 1))

    def test_check_verworfen_braucht_grund(self):
        verarbeite(camt054(tx_xml(self.e2e)))
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietRuecklastschriftHinweis.objects.filter().update(status='verworfen')

    def test_schluessel_stabil_und_unterscheidet_r_code(self):
        t = Camt054Transaktion(konto_iban='DE02', ntry_ref='N', end_to_end_id='E', betrag_original=D('1.00'),
                               betrag_buchung=D('1.00'), buchungsdatum=date(2027, 3, 3), r_code='AM04')
        k1 = hinweis_service.bilde_schluessel(t)
        self.assertEqual(k1, hinweis_service.bilde_schluessel(t))
        t.r_code = 'MD06'
        self.assertNotEqual(k1, hinweis_service.bilde_schluessel(t))


class AbzweigUndF8Test(_Basis):

    def test_unbekannte_e2e_kein_hinweis_log_bleibt_pending(self):
        xml = camt054(tx_xml('UNBEKANNT123'))
        log = verarbeite(xml)
        self.assertEqual(MietRuecklastschriftHinweis.objects.count(), 0)
        self.assertEqual((log.status, log.anzahl_importiert, log.anzahl_duplikate, log.anzahl_erkannt, log.fehler_details),
                         ('pending_mahnwesen_spec', 0, 0, 0, []))
        self.assertEqual(log.notiz, NOTIZ_ALT.format(n=1))

    def test_gemischte_datei_bleibt_pending_mit_zusatz(self):
        log = verarbeite(camt054(tx_xml(self.e2e, ref='A'), tx_xml('UNBEKANNT123', ref='B')))
        self.assertEqual(MietRuecklastschriftHinweis.objects.count(), 1)
        self.assertEqual(log.status, 'pending_mahnwesen_spec')
        self.assertEqual(log.notiz, NOTIZ_ALT.format(n=2) + ' davon 1 Mieter-Hinweise.')
        self.assertEqual((log.anzahl_importiert, log.anzahl_duplikate, log.anzahl_erkannt), (1, 0, 1))

    def test_nicht_lesbarer_eintrag_haelt_log_auf_pending_und_landet_in_fehler_details(self):
        kaputt = camt054(tx_xml(self.e2e, betrag='abc', ref='A'), betrag='abc')
        xml = camt054(tx_xml(self.e2e, ref='B')).replace('</Ntfctn>', kaputt.split('</Acct>')[1].split('</Ntfctn>')[0] + '</Ntfctn>')
        log = verarbeite(xml)
        self.assertEqual(MietRuecklastschriftHinweis.objects.count(), 1)
        self.assertEqual(log.status, 'pending_mahnwesen_spec')
        self.assertEqual(len(log.fehler_details), 1)
        self.assertNotIn('Testmieterin', str(log.fehler_details))

    def test_f8_snapshot_aller_log_felder_ohne_mieter_treffer(self):
        """Datei ohne Mieter-Treffer: alle CamtImportLog-Felder identisch zum alten Stub-Pfad (Parser deaktiviert)."""
        dateien = [
            camt054(tx_xml('UNBEKANNT123')),
            camt054(tx_xml(f'{self.e2e}-A')),                         # E2E im WEG-Format, aber kein Treffer
            '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.054.001.02"><BkToCstmrDbtCdtNtfctn><GrpHdr/>'
            '<Ntfctn><Id>NTFCTN001</Id><Ntry><Amt Ccy="EUR">100.00</Amt></Ntry></Ntfctn></BkToCstmrDbtCdtNtfctn></Document>',
            '<kaputt',
        ]
        for xml in dateien:
            with self.subTest(xml=xml[:40]):
                neu = verarbeite(xml)
                with mock.patch.object(camt054_service, 'parse_camt054', side_effect=RuntimeError('alt')):
                    alt = verarbeite(xml)
                ignoriert = {'id', 'zeitpunkt'}
                self.assertEqual(
                    {k: v for k, v in model_to_dict(neu).items() if k not in ignoriert},
                    {k: v for k, v in model_to_dict(alt).items() if k not in ignoriert},
                )
                self.assertEqual((neu.typ, neu.status, neu.anzahl_importiert, neu.anzahl_duplikate, neu.anzahl_erkannt,
                                  neu.anzahl_fehler, neu.fehler_details, neu.import_ordner, neu.anzahl_dateien),
                                 ('camt054', 'pending_mahnwesen_spec', 0, 0, 0, 0, [], '', 1))
        self.assertEqual(MietRuecklastschriftHinweis.objects.count(), 0)

    def test_parserfehler_wirft_nicht_und_log_bleibt_pending(self):
        log = CamtImportLog.objects.create(typ='camt054')
        log._xml_inhalt = '<BkToCstmrDbtCdtNtfctn><Ntry>'
        with self.assertLogs(camt054_service.logger, level='WARNING') as cm:
            verarbeite_camt054(log)
        log.refresh_from_db()
        self.assertEqual((log.status, log.notiz), ('pending_mahnwesen_spec', NOTIZ_ALT.format(n=1)))
        self.assertTrue(any('Mieter-Hinweise nicht angelegt' in m for m in cm.output))

    def test_fehler_im_mieter_zweig_rollt_alles_zurueck(self):
        echt = hinweis_service.lege_hinweis_an
        aufrufe = []

        def zweiter_wirft(import_log, t):
            aufrufe.append(1)
            if len(aufrufe) == 2:
                raise RuntimeError('Datenbank kaputt')
            return echt(import_log, t)

        ss2 = self.sollstellung(periode=MAERZ)
        with mock.patch.object(hinweis_service, 'lege_hinweis_an', side_effect=zweiter_wirft), \
                self.assertLogs(camt054_service.logger, level='WARNING') as cm:
            log = verarbeite(camt054(tx_xml(self.e2e, ref='A'), tx_xml(ss2.opos_nr, ref='B')))
        self.assertEqual(MietRuecklastschriftHinweis.objects.count(), 0)              # Savepoint zurückgerollt
        self.assertEqual((log.status, log.anzahl_importiert, log.notiz), ('pending_mahnwesen_spec', 0, NOTIZ_ALT.format(n=2)))
        self.assertFalse(any('Datenbank kaputt' in m for m in cm.output))             # keine Fremdtexte im Log

    def test_keine_iban_und_kein_klarname_im_log_output(self):
        with self.assertLogs(level='DEBUG') as cm:
            logging.getLogger('test').debug('start')
            verarbeite(camt054(tx_xml(self.e2e)))
        text = '\n'.join(cm.output)
        self.assertNotIn('DE02120300000000202051', text)
        self.assertNotIn('Testmieterin', text)

    def test_rohdaten_gekuerzt_und_ohne_dateikopf(self):
        lang = camt054(tx_xml(self.e2e, rcode='AM04')).replace('<RtrInf>', '<RtrInf><AddtlInf>' + 'x' * 30000 + '</AddtlInf>')
        verarbeite(lang)
        h = self.hinweis()
        self.assertLessEqual(len(h.rohdaten.encode('utf-8')), 8 * 1024)
        self.assertIn(self.e2e, h.rohdaten)


class KeinBuchenTest(_Basis):
    """4f-1 bucht nie: nichts in Buchung/Kontoumsatz/MietZahlung/Sollstellung/Erkennungslog, keine Folgeaufrufe."""

    def zustand(self):
        z = MietZahlung.objects.get(pk=self.z.pk)
        return {
            'buchung': Buchung.objects.count(), 'kontoumsatz': Kontoumsatz.objects.count(),
            'miet_zahlung': MietZahlung.objects.count(), 'sollstellung': MietSollstellung.objects.count(),
            'erkennungslog': BankErkennungsLog.objects.count(),
            'zuordnung': MietZahlungZuordnung.objects.count(),
            'zuordnung_aktiv': MietZahlungZuordnung.objects.filter(storniert_am__isnull=True).count(),
            'zahlung': (z.status, z.betrag_zugeordnet, z.storno_buchung_id, z.storniert_am),
            'ss': [(s.ist_betrag, s.status_cached, s.storniert_am) for s in MietSollstellung.objects.order_by('pk')],
        }

    def test_nichts_gebucht_und_keine_buchungsfunktion_aufgerufen(self):
        ziele = [
            'apps.buchhaltung.services.miet_zahlung_service.ruecklastschrift_miet_zahlung',
            'apps.buchhaltung.services.miet_zahlung_service.belaste_ruecklastschriftgebuehr',
            'apps.buchhaltung.services.miet_zahlung_service.erfasse_miet_zahlung',
            'apps.buchhaltung.services.ebanking_buchungs_service.verbuche',
            'apps.buchhaltung.services.ebanking_erkennungs_service.fuehre_erkennung_aus',
        ]
        vorher = self.zustand()
        patches = [mock.patch(z) for z in ziele]
        mocks = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        log = verarbeite(camt054(tx_xml(self.e2e, chrgs='<Chrgs><Amt Ccy="EUR">4.50</Amt></Chrgs>'),
                                 tx_xml('UNBEKANNT', ref='B')))
        verarbeite(camt054(tx_xml(self.e2e, chrgs='<Chrgs><Amt Ccy="EUR">4.50</Amt></Chrgs>'),
                           tx_xml('UNBEKANNT', ref='B')))                     # Duplikat-Lauf
        self.assertEqual(self.zustand(), vorher)
        for m, name in zip(mocks, ziele):
            self.assertFalse(m.called, name)
        h = self.hinweis()
        self.assertEqual((h.uebernommen_am, h.uebernommen_von, h.ruecklastschrift_buchung, h.gebuehr_sollstellung),
                         (None, None, None, None))
        self.assertEqual(h.status, 'offen')
        self.assertEqual(log.anzahl_importiert, 1)

    def test_vorbuchte_ruecklastschrift_aendert_sich_ebenfalls_nicht(self):
        self.rueck_buche(self.z)
        vorher = self.zustand()
        verarbeite(camt054(tx_xml(self.e2e)))
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(self.hinweis().ergebnis, 'bereits_zurueckgegeben')


class WegKlassifikationTest(TestCase):
    """E2E im Format '{opos}-{suffix}' einer HausgeldSollstellung = WEG: kein Hinweis, Log bleibt pending."""

    def setUp(self):
        user = User.objects.create_user('weg-hw', password='x')
        objekt = Objekt.objects.create(
            objektnummer='90088', objekt_typ='WEG', bezeichnung='WEG Hinweis', kurzbezeichnung='WHW',
            strasse='Teststr. 8', plz='12345', ort='Teststadt', verwaltung_seit=date(2020, 1, 1),
        )
        person = Person.objects.create(person_typ='100', vorname='Erika', nachname='Eigentuemerin')
        einheit = Einheit.objects.create(objekt=objekt, einheit_nr='1', einheit_typ='Wohnung', lage='EG')
        ev = EigentumsVerhaeltnis.objects.create(einheit=einheit, person=person, beginn=date(2020, 1, 1))
        lauf = HausgeldSollstellungslauf.objects.create(
            objekt=objekt, periode=date(2027, 2, 1), status='commited', erstellt_von=user,
        )
        self.ss = HausgeldSollstellung.objects.create(
            objekt=objekt, eigentumsverhaeltnis=ev, sollstellungslauf=lauf, sollstellungs_typ='hausgeld', ba=None,
            periode=date(2027, 2, 1), faellig_am=date(2027, 2, 1), opos_nr=naechste_opos_nr(objekt),
            soll_betrag=D('300.00'), ist_betrag=D('0'), status_cached='offen', erstellt_von=user,
        )

    def test_klassifikation(self):
        k = hinweis_service.klassifiziere_e2e
        self.assertEqual(k(f'{self.ss.opos_nr}-B'), 'weg')
        self.assertEqual(k(self.ss.opos_nr), 'unbekannt')          # ohne Suffix kein WEG-Format, aber auch keine Miete
        self.assertEqual(k(''), 'unbekannt')
        self.assertEqual(k('NOTPROVIDED'), 'unbekannt')

    def test_weg_datei_unveraendert_pending_ohne_hinweis(self):
        log = verarbeite(camt054(tx_xml(f'{self.ss.opos_nr}-B', betrag='300.00'), betrag='300.00'))
        self.assertEqual(MietRuecklastschriftHinweis.objects.count(), 0)
        self.assertEqual((log.status, log.notiz, log.anzahl_importiert), ('pending_mahnwesen_spec', NOTIZ_ALT.format(n=1), 0))
