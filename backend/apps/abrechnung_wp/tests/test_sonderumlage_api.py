"""Tests: Sonderumlage-API (Phase 7a) — DRF APIClient."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.abrechnung_wp.models import Sonderumlage
from apps.buchhaltung.models import Buchungsart
from apps.korrespondenz.models import Serienlauf, Vorlage, VorlagenVersion
from apps.objekte.models import (
    Bankkonto, Einheit, Objekt, Verteilerschluessel, VerteilerschluesselWert, Wirtschaftsjahr,
)
from apps.personen.models import EigentumsVerhaeltnis, Person, SEPAMandat

D = Decimal
BASE = '/api/v1/sonderumlagen/'
R1, R2 = date(2026, 3, 15), date(2026, 6, 15)


class SonderumlageApiTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('su-api', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.objekt = Objekt.objects.create(
            objekt_typ='WEG', bezeichnung='SU-API-Objekt', kurzbezeichnung='SUA',
            strasse='Teststr. 1', plz='60311', ort='Frankfurt',
            verwaltung_seit=date(2020, 1, 1), glaeubiger_id='DE98ZZZ09999999999',
        )
        Bankkonto.objects.create(
            objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Bewirtschaftung',
            iban='DE02120300000000202051', bic='BYLADEM1001', kontoinhaber='WEG SUA',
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
            mandatsreferenz='M-SUA-1', iban='DE89370400440532013000', bic='COBADEFF',
            unterzeichnet_am=date(2024, 1, 15), sequence_type='RCUR',
        )
        self._ev('0001', mandat)
        self._ev('0002', None)
        self._ev('0003', None)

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

    def _payload(self, **kw):
        p = {
            'objekt_id': str(self.objekt.id), 'bezeichnung': 'Dach',
            'betrag_gesamt': '100.00', 'verteilerschluessel_id': str(self.vs.id),
            'wirtschaftsjahr_id': str(self.wj.id),
            'raten': [
                {'nr': 1, 'faellig_am': R1.isoformat(), 'anteil_prozent': '50.00'},
                {'nr': 2, 'faellig_am': R2.isoformat(), 'anteil_prozent': '50.00'},
            ],
        }
        p.update(kw)
        return p

    def _create(self):
        r = self.client.post(BASE, self._payload(), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        return r.data

    def _version(self):
        vorlage = Vorlage.objects.create(
            code='su-api', bezeichnung='SU', anlass='sonderumlage', einzeln_bearbeitbar=True,
        )
        return VorlagenVersion.objects.create(
            vorlage=vorlage, version=1, betreff='Sonderumlage', inhalt=[], status='freigegeben',
        )

    def test_create_201_entwurf_mit_anteilen(self):
        d = self._create()
        self.assertEqual(d['status'], 'entwurf')
        self.assertEqual(len(d['anteile']), 3)
        self.assertEqual(len(d['raten']), 2)
        self.assertFalse(d['kann_erheben'])
        self.assertEqual(sum(D(a['betrag_anteil']) for a in d['anteile']), D('100.00'))

    def test_create_unbekanntes_objekt_404(self):
        r = self.client.post(BASE, self._payload(
            objekt_id='00000000-0000-0000-0000-000000000000'), format='json')
        self.assertEqual(r.status_code, 404)

    def test_create_raten_ungleich_100_400(self):
        raten = [{'nr': 1, 'faellig_am': R1.isoformat(), 'anteil_prozent': '60.00'}]
        r = self.client.post(BASE, self._payload(raten=raten), format='json')
        self.assertEqual(r.status_code, 400)

    def test_liste_filter_objekt(self):
        self._create()
        r = self.client.get(BASE, {'objekt': str(self.objekt.id)})
        self.assertEqual(r.status_code, 200)
        rows = r.data['results'] if isinstance(r.data, dict) else r.data
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['anzahl_anteile'], 3)

    def test_simulieren_summe_gleich_betrag(self):
        r = self.client.post(BASE + 'simulieren/', self._payload(), format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(sum(D(a['betrag_anteil']) for a in r.data['anteile']), D('100.00'))
        self.assertEqual(D(r.data['summe']), D(r.data['summe_gesamt']))
        self.assertEqual(Sonderumlage.objects.count(), 0)

    def test_erheben_ohne_beschluss_400(self):
        d = self._create()
        r = self.client.post(f"{BASE}{d['id']}/erheben/")
        self.assertEqual(r.status_code, 400)
        self.assertIn('beschlossen', r.data['detail'])

    def test_erheben_ohne_anschreiben_400_r5(self):
        d = self._create()
        r = self.client.post(f"{BASE}{d['id']}/beschluss/",
                             {'beschluss_datum': '2026-02-01', 'beschluss_top': 'TOP 3'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data['status'], 'beschlossen')
        r = self.client.post(f"{BASE}{d['id']}/erheben/")
        self.assertEqual(r.status_code, 400)
        self.assertIn('R5', r.data['detail'])

    def test_happy_path_bis_bankdatei(self):
        d = self._create()
        sid = d['id']
        r = self.client.post(f"{BASE}{sid}/anschreiben/",
                             {'version_id': str(self._version().id)}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        lauf = Serienlauf.objects.get(id=r.data['serienlauf_id'])
        self.assertEqual(lauf.sonderumlage_id.hex, sid.replace('-', ''))
        self.assertEqual(Sonderumlage.objects.get(id=sid).status, 'anschreiben')
        # Freigabe des Serienlaufs (Versand/Verarbeitung ist nicht Gegenstand dieses Tests)
        Serienlauf.objects.filter(id=lauf.id).update(status='freigegeben')

        r = self.client.post(f"{BASE}{sid}/beschluss/",
                             {'beschluss_datum': '2026-02-01'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.data['kann_erheben'])

        r = self.client.post(f"{BASE}{sid}/erheben/")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data['status'], 'erhoben')
        self.assertIsNotNone(r.data['sollstellungslauf_id'])

        r = self.client.get(f"{BASE}{sid}/faelligkeiten/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual([f['faellig_am'] for f in r.data], [R1.isoformat(), R2.isoformat()])

        r = self.client.post(f"{BASE}{sid}/bankdatei/", {'faellig_am': R1.isoformat()}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIsInstance(r.data['xml'], str)
        self.assertIn('<', r.data['xml'])
        self.assertEqual(r.data['anzahl_positionen'], 1)
        self.assertEqual(len(r.data['ohne_mandat']), 2)
        self.assertTrue(r.data['dateiname'].startswith('SEPA_Sonderumlage_'))
        self.assertTrue(r.data['dateiname'].endswith(f'_{R1.isoformat()}.xml'))

    def test_stornieren(self):
        d = self._create()
        r = self.client.post(f"{BASE}{d['id']}/stornieren/", {'grund': 'Irrtum'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data['status'], 'storniert')

    def test_stornieren_ohne_grund_400(self):
        d = self._create()
        r = self.client.post(f"{BASE}{d['id']}/stornieren/", {}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_unauthentifiziert_401_403(self):
        r = APIClient().get(BASE)
        self.assertIn(r.status_code, (401, 403))
