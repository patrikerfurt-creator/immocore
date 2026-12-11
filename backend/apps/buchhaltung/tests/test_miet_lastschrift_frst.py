"""Stufe 4f-3a: FRST/RCUR der Mieter-Lastschrift (abgeleitet aus ``MietZahlung.sepa_mandat``), 36-Monats-Verfall,
gemischter Lauf (zwei PmtInf), Rueckbefuellung der Migration 0075, Default FRST fuer neue Mieter-Mandate."""
import importlib
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.buchhaltung.models import LastschriftLauf, MietZahlung
from apps.buchhaltung.services.miet_lastschrift_service import (
    GRUND_FRST, GRUND_MANDAT_VERFALLEN, KeineEinziehbarenPositionen, lastschrift_xml, wirksame_sequenz,
)
from apps.buchhaltung.services.miet_zahlung_service import (
    erfasse_miet_zahlung, ruecklastschrift_miet_zahlung, storniere_miet_zahlung,
)
from apps.buchhaltung.tests.miet_lastschrift_hilfen import (
    D, EINZUG, FEB, MAERZ, LsBasis, kandidaten,
)
from apps.personen.models import SEPAMandat

NS = {'p': 'urn:iso:std:iso:20022:tech:xsd:pain.008.003.02'}
EINZUG_MAERZ = date(2027, 3, 31)


def _setze_sequenz(mandat, wert):
    mandat.sequence_type = wert
    mandat.save(update_fields=['sequence_type'])


class IbanAenderungTest(LsBasis):

    def test_iban_patch_am_mietermandat_mit_voreinzug_bleibt_erlaubt(self):
        self.sollstellung(FEB)
        self.lauf()
        self.assertEqual(wirksame_sequenz(self.mandat), 'RCUR')
        client = APIClient()
        client.force_authenticate(self.user)
        r = client.patch(f'/api/v1/sepa-mandate/{self.mandat.id}/', {'iban': 'DE89370400440532013000'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.mandat.refresh_from_db()
        self.assertEqual(self.mandat.iban, 'DE89370400440532013000')
        self.assertEqual(self.mandat.sequence_type, 'RCUR')      # keine Folgeaenderung am Mandat


class WirksameSequenzTest(LsBasis):

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung(FEB)

    def test_erstes_mandat_frst_nach_einzug_rcur(self):
        _setze_sequenz(self.mandat, 'FRST')
        self.assertEqual(wirksame_sequenz(self.mandat), 'FRST')
        self.assertEqual(kandidaten(self.objekt, EINZUG).positionen[0]['seq_typ'], 'FRST')
        lauf = self.lauf()
        self.assertEqual(lauf.positionen[0]['seq_typ'], 'FRST')
        self.assertEqual(self.zahlung_zu(lauf).sepa_mandat_id, self.mandat.pk)
        self.assertEqual(wirksame_sequenz(self.mandat), 'RCUR')
        self.sollstellung(MAERZ)
        self.assertEqual(kandidaten(self.objekt, EINZUG_MAERZ).positionen[0]['seq_typ'], 'RCUR')
        # Das Feld am Mandat wird NIE automatisch umgeschrieben.
        self.mandat.refresh_from_db()
        self.assertEqual(self.mandat.sequence_type, 'FRST')

    def test_frst_zurueckgegeben_wieder_frst(self):
        _setze_sequenz(self.mandat, 'FRST')
        z = self.zahlung_zu(self.lauf())
        self.assertEqual(wirksame_sequenz(self.mandat), 'RCUR')
        ruecklastschrift_miet_zahlung(z, self.user, 'Konto nicht gedeckt', date(2027, 3, 3), self.bank_konto)
        z.refresh_from_db()
        self.assertEqual(z.status, 'zurueckgegeben')
        self.assertEqual(wirksame_sequenz(self.mandat), 'FRST')
        pos = kandidaten(self.objekt, date(2027, 3, 4)).positionen
        self.assertEqual(pos[0]['seq_typ'], 'FRST')

    def test_stornierte_zahlung_zaehlt_nicht(self):
        _setze_sequenz(self.mandat, 'FRST')
        z = self.zahlung_zu(self.lauf())
        storniere_miet_zahlung(z, 'Irrtum', self.user)
        self.assertEqual(wirksame_sequenz(self.mandat), 'FRST')

    def test_neues_mandat_desselben_vertrags_frst_trotz_altem_mit_zahlungen(self):
        _setze_sequenz(self.mandat, 'FRST')
        self.lauf()
        self.assertEqual(wirksame_sequenz(self.mandat), 'RCUR')
        self.mandat.aktiv = False
        self.mandat.save(update_fields=['aktiv'])
        neu = self.neues_mandat(self.mv, sequence_type='FRST')
        self.assertEqual(wirksame_sequenz(neu), 'FRST')
        self.sollstellung(MAERZ)
        pos = kandidaten(self.objekt, EINZUG_MAERZ).positionen
        self.assertEqual((pos[0]['mandatsreferenz'], pos[0]['seq_typ']), (neu.mandatsreferenz, 'FRST'))

    def test_leeres_sequence_type_ist_frst(self):
        _setze_sequenz(self.mandat, '')
        self.assertEqual(wirksame_sequenz(self.mandat), 'FRST')
        self.assertEqual(kandidaten(self.objekt, EINZUG).positionen[0]['seq_typ'], 'FRST')

    def test_bestandsmandat_rcur_ohne_voreinzug_bleibt_rcur(self):
        self.assertEqual(self.mandat.sequence_type, 'RCUR')
        self.assertEqual(wirksame_sequenz(self.mandat), 'RCUR')
        self.assertEqual(kandidaten(self.objekt, EINZUG).positionen[0]['seq_typ'], 'RCUR')

    def test_manuelle_oder_andere_zahlung_unter_mandat_zaehlt_nicht(self):
        _setze_sequenz(self.mandat, 'FRST')
        self.zahle('100.00', date(2027, 2, 10))        # manuelle Zahlung ohne Mandat
        self.assertEqual(wirksame_sequenz(self.mandat), 'FRST')

    def test_frst_wird_nicht_mehr_ausgeschlossen_und_lauf_verbucht(self):
        _setze_sequenz(self.mandat, 'FRST')
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual((len(erg.positionen), erg.ausgeschlossen), (1, []))
        lauf = self.lauf()
        self.assertEqual(lauf.anzahl_positionen, 1)
        self.assertEqual(GRUND_FRST, 'mandat_typ_frst')     # Konstante bleibt fuer alte Lauf-JSONs

    def test_erfasse_miet_zahlung_ohne_mandat_unveraendert(self):
        z = self.zahle('50.00', date(2027, 2, 10))
        self.assertIsNone(z.sepa_mandat_id)

    def test_doppeleinzug_schutz_unveraendert(self):
        _setze_sequenz(self.mandat, 'FRST')
        self.lauf()
        with self.assertRaises(KeineEinziehbarenPositionen):
            self.lauf()
        self.assertEqual(MietZahlung.objects.filter(quelle='lastschrift').count(), 1)
        self.assertEqual(LastschriftLauf.objects.filter(quelle='miete').count(), 1)


class GemischterLaufXmlTest(LsBasis):

    def test_zwei_pmtinf_bloecke_seqtp_nbooftxs_ctrlsum(self):
        mv2 = self.neuer_vertrag_mit_mandat(kalt='500.00', nk='100.00')
        mandat2 = SEPAMandat.objects.get(mietvertrag=mv2)
        _setze_sequenz(mandat2, 'FRST')
        mv3 = self.neuer_vertrag_mit_mandat(kalt='300.00', nk='0.00')
        mandat3 = SEPAMandat.objects.get(mietvertrag=mv3)
        _setze_sequenz(mandat3, 'FRST')
        for mv in (self.mv, mv2, mv3):
            self.sollstellung(FEB, mv=mv)
        self.lauf(EINZUG, mietvertrag_ids=[self.mv.id])                  # mv1: Vor-Einzug -> RCUR
        for mv in (self.mv, mv2, mv3):
            self.sollstellung(MAERZ, mv=mv)
        lauf = self.lauf(EINZUG_MAERZ)
        seq = {p['vertragsnummer']: p['seq_typ'] for p in lauf.positionen}
        self.assertEqual(seq, {self.mv.vertragsnummer: 'RCUR', mv2.vertragsnummer: 'FRST',
                               mv3.vertragsnummer: 'FRST'})
        wurzel = ET.fromstring(lastschrift_xml(lauf))
        bloecke = wurzel.findall('.//p:PmtInf', NS)
        self.assertEqual(len(bloecke), 2)
        je_seq = {}
        for b in bloecke:
            je_seq[b.find('p:PmtTpInf/p:SeqTp', NS).text] = (
                int(b.find('p:NbOfTxs', NS).text), Decimal(b.find('p:CtrlSum', NS).text),
                len(b.findall('p:DrctDbtTxInf', NS)),
            )
        betraege = {p['vertragsnummer']: Decimal(p['betrag']) for p in lauf.positionen}
        self.assertEqual(je_seq['RCUR'], (1, betraege[self.mv.vertragsnummer], 1))
        self.assertEqual(je_seq['FRST'], (2, betraege[mv2.vertragsnummer] + betraege[mv3.vertragsnummer], 2))
        grp = wurzel.find('.//p:GrpHdr', NS)
        self.assertEqual(int(grp.find('p:NbOfTxs', NS).text), 3)
        self.assertEqual(Decimal(grp.find('p:CtrlSum', NS).text), sum(betraege.values()))
        for b in bloecke:
            self.assertEqual(b.find('p:ReqdColltnDt', NS).text, EINZUG_MAERZ.isoformat())

    def test_nur_frst_ein_block(self):
        _setze_sequenz(self.mandat, 'FRST')
        self.sollstellung(FEB)
        wurzel = ET.fromstring(lastschrift_xml(self.lauf()))
        bloecke = wurzel.findall('.//p:PmtInf', NS)
        self.assertEqual([b.find('p:PmtTpInf/p:SeqTp', NS).text for b in bloecke], ['FRST'])


class MandatVerfallTest(LsBasis):
    """> 36 Monate seit dem juengsten aktiven Einzug -> ausgeschlossen; genau 36 Monate noch ok."""

    def _lauf_mit_einzug_am(self, datum):
        self.sollstellung(FEB)
        z = self.zahlung_zu(self.lauf())
        MietZahlung.objects.filter(pk=z.pk).update(zahlungsdatum=datum)    # Alterung simulieren (nur Testdaten)
        self.sollstellung(MAERZ)
        return z

    def test_genau_36_monate_noch_einziehbar(self):
        self._lauf_mit_einzug_am(date(2024, 3, 31))
        erg = kandidaten(self.objekt, EINZUG_MAERZ)
        self.assertEqual((len(erg.positionen), erg.ausgeschlossen), (1, []))
        self.assertEqual(erg.positionen[0]['seq_typ'], 'RCUR')

    def test_mehr_als_36_monate_ausgeschlossen_mit_text(self):
        self._lauf_mit_einzug_am(date(2024, 3, 30))
        erg = kandidaten(self.objekt, EINZUG_MAERZ)
        self.assertEqual(erg.positionen, [])
        self.assertEqual(erg.ausgeschlossen[0]['grund_typ'], GRUND_MANDAT_VERFALLEN)
        self.assertIn('verfallen', erg.ausgeschlossen[0]['grund'])
        self.assertIn('36 Monate', erg.ausgeschlossen[0]['grund'])
        with self.assertRaises(KeineEinziehbarenPositionen) as ctx:
            self.lauf(EINZUG_MAERZ)
        self.assertEqual(ctx.exception.ausgeschlossen[0]['grund_typ'], 'mandat_verfallen')

    def test_juengster_einzug_zaehlt(self):
        z = self._lauf_mit_einzug_am(date(2024, 1, 1))
        neu = erfasse_miet_zahlung(
            self.mv.personenkonto, self.bank_konto, D('10.00'), date(2027, 3, 1), self.user,
            quelle='lastschrift', sepa_mandat=self.mandat, idempotenz_schluessel=None,
        )
        self.assertEqual(neu.sepa_mandat_id, self.mandat.pk)
        self.assertEqual(len(kandidaten(self.objekt, EINZUG_MAERZ).positionen), 1)
        self.assertNotEqual(z.pk, neu.pk)

    def test_ohne_voreinzug_nie_verfallen(self):
        self.mandat.unterzeichnet_am = date(2015, 1, 1)
        self.mandat.save(update_fields=['unterzeichnet_am'])
        self.sollstellung(FEB)
        erg = kandidaten(self.objekt, EINZUG)
        self.assertEqual((len(erg.positionen), erg.ausgeschlossen), (1, []))

    def test_zurueckgegebener_einzug_zaehlt_nicht_fuer_verfall(self):
        z = self._lauf_mit_einzug_am(date(2024, 3, 1))
        MietZahlung.objects.filter(pk=z.pk).update(status='zurueckgegeben')
        erg = kandidaten(self.objekt, EINZUG_MAERZ)
        self.assertEqual((len(erg.positionen), erg.ausgeschlossen), (1, []))
        self.assertEqual(erg.positionen[0]['seq_typ'], 'FRST' if self.mandat.sequence_type == 'FRST' else 'RCUR')


class RueckbefuellungMigration0075Test(LsBasis):
    """Die RunPython-Funktion der Migration direkt (Idempotenz, eindeutige/fehlende/mehrdeutige Referenz)."""

    def setUp(self):
        super().setUp()
        self.migration = importlib.import_module('apps.buchhaltung.migrations.0075_miet_zahlung_sepa_mandat')
        self.sollstellung(FEB)
        self.lauf_obj = self.lauf()
        self.zahlung = self.zahlung_zu(self.lauf_obj)
        MietZahlung.objects.filter(pk=self.zahlung.pk).update(sepa_mandat=None)   # Altbestand vor 0075

    def fuehre_aus(self):
        self.migration.befuelle_sepa_mandat(django_apps, None)
        self.zahlung.refresh_from_db()

    def test_eindeutige_referenz_wird_zugeordnet_und_idempotent(self):
        self.fuehre_aus()
        self.assertEqual(self.zahlung.sepa_mandat_id, self.mandat.pk)
        self.fuehre_aus()
        self.assertEqual(self.zahlung.sepa_mandat_id, self.mandat.pk)

    def test_fehlende_referenz_bleibt_null(self):
        pos = [{k: v for k, v in p.items() if k != 'mandatsreferenz'} for p in self.lauf_obj.positionen]
        LastschriftLauf.objects.filter(pk=self.lauf_obj.pk).update(positionen=pos)
        self.fuehre_aus()
        self.assertIsNone(self.zahlung.sepa_mandat_id)

    def test_unbekannte_referenz_bleibt_null(self):
        pos = [{**p, 'mandatsreferenz': 'GIBT-ES-NICHT'} for p in self.lauf_obj.positionen]
        LastschriftLauf.objects.filter(pk=self.lauf_obj.pk).update(positionen=pos)
        self.fuehre_aus()
        self.assertIsNone(self.zahlung.sepa_mandat_id)

    def test_mandat_eines_anderen_vertrags_wird_nicht_zugeordnet(self):
        mv2 = self.neuer_vertrag_mit_mandat()
        fremd = SEPAMandat.objects.get(mietvertrag=mv2)
        pos = [{**p, 'mandatsreferenz': fremd.mandatsreferenz} for p in self.lauf_obj.positionen]
        LastschriftLauf.objects.filter(pk=self.lauf_obj.pk).update(positionen=pos)
        self.fuehre_aus()
        self.assertIsNone(self.zahlung.sepa_mandat_id)

    def test_mehrdeutige_referenzen_bleiben_null(self):
        p = self.lauf_obj.positionen[0]
        pos = [{**p, 'zahlung_id': 'x'}, {**p, 'zahlung_id': 'y', 'mandatsreferenz': 'ANDERE'}]
        LastschriftLauf.objects.filter(pk=self.lauf_obj.pk).update(positionen=pos)
        self.fuehre_aus()
        self.assertIsNone(self.zahlung.sepa_mandat_id)

    def test_manuelle_zahlung_und_bereits_gesetztes_mandat_unberuehrt(self):
        manuell = self.zahle('10.00', date(2027, 2, 10))
        andere = self.neues_mandat(self.mv, aktiv=False)
        MietZahlung.objects.filter(pk=self.zahlung.pk).update(sepa_mandat=andere)
        self.fuehre_aus()
        manuell.refresh_from_db()
        self.assertIsNone(manuell.sepa_mandat_id)
        self.assertEqual(self.zahlung.sepa_mandat_id, andere.pk)

    def test_leere_daten_ohne_fehler(self):
        MietZahlung.objects.all().update(lastschrift_lauf=None, quelle='manuell')
        self.fuehre_aus()


class MieterMandatDefaultTest(TestCase):
    URL = '/api/v1/sepa-mandate/'

    def setUp(self):
        from apps.personen.tests.test_sepa_mandat_mietvertrag import _mandat, _mietvertrag, _mieter
        self._mandat = _mandat
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user('frst-api', password='x'))
        self.mieter = _mieter()
        self.mv = _mietvertrag(self.mieter)

    def _daten(self, **kw):
        d = {'mandatsreferenz': 'D-1', 'iban': 'DE02120300000000202051', 'unterzeichnet_am': '2026-01-01',
             'person': str(self.mieter.id), 'mietvertrag': str(self.mv.id)}
        d.update(kw)
        return d

    def test_neues_mietermandat_default_frst(self):
        r = self.client.post(self.URL, self._daten(), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data['sequence_type'], 'FRST')
        self.assertEqual(SEPAMandat.objects.get(mandatsreferenz='D-1').sequence_type, 'FRST')

    def test_ausdruecklich_rcur_bleibt_rcur(self):
        r = self.client.post(self.URL, self._daten(sequence_type='RCUR'), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data['sequence_type'], 'RCUR')

    def test_sammelmandat_default_rcur_unveraendert(self):
        r = self.client.post(self.URL, {
            'mandatsreferenz': 'S-1', 'iban': 'DE02120300000000202051', 'unterzeichnet_am': '2026-01-01',
            'person': str(self.mieter.id)}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data['sequence_type'], 'RCUR')

    def test_ev_mandat_default_rcur_unveraendert(self):
        from apps.portal.tests.basis import erstelle_eigentuemer, erstelle_einheit, erstelle_objekt, verknuepfe
        eig = erstelle_eigentuemer()
        ev = verknuepfe(eig, erstelle_einheit(erstelle_objekt()))
        r = self.client.post(self.URL, {
            'mandatsreferenz': 'E-1', 'iban': 'DE02120300000000202051', 'unterzeichnet_am': '2026-01-01',
            'person': str(eig.id), 'eigentumsverhaeltnis': str(ev.id)}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data['sequence_type'], 'RCUR')


class WegGegenprobeFrstTest(TestCase):
    """WEG-Pfad unveraendert: der XML-Generator liefert fuer WEG-Positionen weiter SeqTp aus der Position (Default RCUR)."""

    def test_weg_xml_seqtp_default_und_explizit_unveraendert(self):
        from apps.buchhaltung.services.sepa_lastschrift import exportiere_lastschrift
        pos = dict(betrag=Decimal('10.00'), faelligkeitsdatum=date(2027, 2, 5), mandat_datum=date(2026, 1, 1),
                   mandatsreferenz='R1', schuldner_name='A', schuldner_iban='DE02120300000000202051',
                   schuldner_bic='NOTPROVIDED', verwendungszweck='x', end_to_end_id='E1',
                   kreditorkonto_iban='DE89370400440532013000', kreditorkonto_bic='NOTPROVIDED')
        gl = {'name': 'G', 'iban': 'DE89370400440532013000', 'bic': 'NOTPROVIDED', 'glaeubiger_id': 'DE98ZZZ09999999999'}
        xml = exportiere_lastschrift([pos, {**pos, 'end_to_end_id': 'E2', 'seq_typ': 'FRST'}], gl)
        wurzel = ET.fromstring(xml)
        seqs = sorted(b.find('p:PmtTpInf/p:SeqTp', NS).text for b in wurzel.findall('.//p:PmtInf', NS))
        self.assertEqual(seqs, ['FRST', 'RCUR'])
