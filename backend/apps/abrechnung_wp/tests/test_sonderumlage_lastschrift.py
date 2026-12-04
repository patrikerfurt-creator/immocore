"""Tests: sonderumlage_lastschrift_service (Phase 5) — Bankdatei je Faelligkeit."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.abrechnung_wp.services import sonderumlage_lastschrift_service as ls
from apps.abrechnung_wp.services import sonderumlage_service as svc
from apps.buchhaltung.models import Buchungsart, LastschriftLauf
from apps.korrespondenz.models import Serienlauf, Vorlage, VorlagenVersion
from apps.objekte.models import (
    Bankkonto, Einheit, Objekt, Verteilerschluessel, VerteilerschluesselWert, Wirtschaftsjahr,
)
from apps.personen.models import EigentumsVerhaeltnis, Person, SEPAMandat

D = Decimal
R1, R2 = date(2026, 3, 15), date(2026, 6, 15)
RATEN = [
    {'nr': 1, 'faellig_am': R1, 'anteil_prozent': D('50.00')},
    {'nr': 2, 'faellig_am': R2, 'anteil_prozent': D('50.00')},
]


class SonderumlageLastschriftTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('su-ls', password='x')
        self.objekt = Objekt.objects.create(
            objekt_typ='WEG', bezeichnung='SU-LS-Objekt', kurzbezeichnung='SUL',
            strasse='Teststr. 1', plz='60311', ort='Frankfurt',
            verwaltung_seit=date(2020, 1, 1), glaeubiger_id='DE98ZZZ09999999999',
        )
        Bankkonto.objects.create(
            objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Bewirtschaftung',
            iban='DE02120300000000202051', bic='BYLADEM1001', kontoinhaber='WEG SUL',
            reihenfolge=1, aktiv=True, zahlungsverkehr=True,
        )
        self.wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2026, beginn_monat=1)
        self.vs = Verteilerschluessel.objects.create(
            objekt=self.objekt, schluessel='010', bezeichnung='MEA', vs_typ='mea',
        )
        Buchungsart.objects.get_or_create(
            nr='930', defaults=dict(
                kuerzel='SU', bezeichnung='Sonderumlage',
                buchungstyp='einnahme', bankkonto_typ='bewirtschaftung',
            ),
        )
        mandat = SEPAMandat.objects.create(
            mandatsreferenz='M-SU-1', iban='DE89370400440532013000', bic='COBADEFF',
            unterzeichnet_am=date(2024, 1, 15), sequence_type='RCUR',
        )
        self.ev_mit = self._ev('0001', mandat)
        self.ev_ohne = self._ev('0002', None)

    def _ev(self, nr, mandat):
        einheit = Einheit.objects.create(
            objekt=self.objekt, einheit_nr=nr, einheit_typ='Wohnung', lage=f'Lage {nr}',
        )
        VerteilerschluesselWert.objects.create(
            schluessel=self.vs, einheit=einheit, wirtschaftsjahr=0, beteiligt=True, wert=D(100),
        )
        person = Person.objects.create(
            person_typ='100', anrede='Herr', vorname='Max', nachname=f'Test{nr}',
            sepa_mandat=mandat,
        )
        return EigentumsVerhaeltnis.objects.create(
            person=person, einheit=einheit, beginn=date(2020, 1, 1),
        )

    def _erhoben(self, raten=RATEN, bez='Dachsanierung'):
        su = svc.erstelle_entwurf(self.objekt, bez, D('200.00'), self.vs, self.wj, raten, self.user)
        su = svc.binde_beschluss(su, beschluss_datum=date(2026, 2, 1), beschluss_top='TOP 3')
        vorlage = Vorlage.objects.create(
            code='su-ls', bezeichnung='SU', anlass='sonderumlage', einzeln_bearbeitbar=True,
        )
        version = VorlagenVersion.objects.create(
            vorlage=vorlage, version=1, betreff='Sonderumlage', inhalt=[], status='freigegeben',
        )
        Serienlauf.objects.create(
            vorlage_version=version, objekt=self.objekt, status='freigegeben', sonderumlage=su,
        )
        return svc.erhebe(su, self.user)

    def test_nur_ev_mit_mandat_im_lauf_ohne_mandat_im_report(self):
        su = self._erhoben()
        res = ls.erzeuge_bankdatei(su, R1, self.user)
        lauf = res['lauf']
        self.assertEqual(res['anzahl_positionen'], 1)
        self.assertEqual(len(lauf.positionen), 1)
        self.assertEqual(lauf.positionen[0]['schuldner_name'], self.ev_mit.person.name)
        self.assertEqual([o['ev_id'] for o in res['ohne_mandat']], [str(self.ev_ohne.id)])
        ss_ohne = su.sollstellungslauf.sollstellungen.get(
            eigentumsverhaeltnis=self.ev_ohne, faellig_am=R1)
        self.assertNotIn(str(ss_ohne.id), lauf.positionen[0]['sollstellung_ids'])
        self.assertEqual(ss_ohne.ist_betrag, D('0'))
        self.assertIn('<', res['xml'])

    def test_verwendungszweck_nennt_sonderumlage_nicht_hausgeld(self):
        su = self._erhoben()
        res = ls.erzeuge_bankdatei(su, R1, self.user)
        zweck = res['lauf'].positionen[0]['verwendungszweck']
        self.assertIn('Sonderumlage Dachsanierung', zweck)
        self.assertNotIn('Hausgeld', zweck)
        self.assertIn('Sonderumlage Dachsanierung', res['xml'])
        self.assertNotIn('Hausgeld', res['xml'])

    def test_zwei_raten_zwei_getrennte_laeufe(self):
        su = self._erhoben()
        l1 = ls.erzeuge_bankdatei(su, R1, self.user)['lauf']
        l2 = ls.erzeuge_bankdatei(su, R2, self.user)['lauf']
        self.assertNotEqual(l1.id, l2.id)
        self.assertEqual((l1.faelligkeitsdatum, l2.faelligkeitsdatum), (R1, R2))
        self.assertEqual(l1.positionen[0]['betrag'], '50.00')

    def test_offene_faelligkeiten_markiert_erzeugte(self):
        su = self._erhoben()
        self.assertEqual(ls.offene_faelligkeiten(su), [
            {'faellig_am': R1, 'bankdatei_erzeugt': False},
            {'faellig_am': R2, 'bankdatei_erzeugt': False},
        ])
        ls.erzeuge_bankdatei(su, R1, self.user)
        self.assertEqual([f['bankdatei_erzeugt'] for f in ls.offene_faelligkeiten(su)], [True, False])

    def test_lauf_an_sollstellungslauf_gekoppelt(self):
        su = self._erhoben()
        lauf = ls.erzeuge_bankdatei(su, R1, self.user)['lauf']
        self.assertEqual(lauf.hausgeld_sollstellungslauf_id, su.sollstellungslauf_id)
        self.assertEqual(LastschriftLauf.objects.count(), 1)

    def test_guards(self):
        su = svc.erstelle_entwurf(self.objekt, 'X', D('10.00'), self.vs, self.wj, RATEN, self.user)
        self.assertEqual(ls.offene_faelligkeiten(su), [])
        with self.assertRaises(ValidationError):
            ls.erzeuge_bankdatei(su, R1, self.user)
        su = self._erhoben()
        with self.assertRaises(ValidationError):
            ls.erzeuge_bankdatei(su, date(2027, 1, 1), self.user)
