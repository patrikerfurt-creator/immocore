"""Stufe 4f-0: lesender Bereitschaftsstatus des Miet-Mahnwesens (GET /api/v1/miet-mahnlaeufe/status/).

Zahlenbasis wie ``test_miet_mahnlauf``: heute = 15.12.2027 (laufendes Halbjahr 2027-07, davor 2027-01),
fiktive Basiszinssaetze ab 01.01. und 01.07.2027, Bundesland BY, MahnEinstellung vorhanden.
"""
from unittest import mock

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.buchhaltung.models import Basiszinssatz, MahnEinstellung, MietSollstellung
from apps.buchhaltung.services import miet_mahnlauf_status
from apps.buchhaltung.tests.miet_basis import D, lege_objekt
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import NfSollBasis
from apps.buchhaltung.tests.test_miet_mahnlauf import MlMixin
from apps.korrespondenz.models import VorlagenVersion
from apps.korrespondenz.services import seed_service, vorlage_service

URL = '/api/v1/miet-mahnlaeufe/status/'


class StatusBasis(MlMixin, NfSollBasis):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def status(self):
        resp = self.client.get(URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def weiteres_objekt(self, nr, typ='ZH', bundesland='BY', mit_vertrag=True, einstellung=True):
        objekt = lege_objekt(nr, typ=typ, pflichtig=typ != 'WEG')
        objekt.bundesland = bundesland
        objekt.save(update_fields=['bundesland'])
        if mit_vertrag:
            self.neuer_vertrag(objekt=objekt)
        if einstellung:
            MahnEinstellung.objects.create(objekt=objekt, mahngebuehr=D('2.50'), anzahl_mahnstufen=2)
        return objekt


class BerechtigungTest(StatusBasis):

    def test_ohne_anmeldung_abgewiesen(self):
        resp = APIClient().get(URL)
        self.assertIn(resp.status_code, (401, 403))

    def test_angemeldet_liefert_struktur(self):
        d = self.status()
        self.assertEqual(
            set(d), {'gate_aktiv', 'basiszins', 'objekte_ohne_bundesland', 'mahn_einstellung_vorhanden',
                     'objekte_ohne_mahn_einstellung', 'vorlagen'},
        )
        self.assertEqual(set(d['basiszins']), {'halbjahre_fehlend', 'letzte_quelle'})
        self.assertEqual(set(d['vorlagen']), {'mahnung_1_freigegeben', 'mahnung_2_freigegeben'})

    def test_nur_get(self):
        self.assertEqual(self.client.post(URL, {}, format='json').status_code, 405)


class GateTest(StatusBasis):

    def test_gate_an(self):
        self.assertTrue(self.status()['gate_aktiv'])

    def test_gate_aus(self):
        with override_settings(MIET_MAHNWESEN_AKTIV=False):
            self.assertFalse(self.status()['gate_aktiv'])


class BasiszinsTest(StatusBasis):

    def test_vollstaendig(self):
        d = self.status()['basiszins']
        self.assertEqual((d['halbjahre_fehlend'], d['letzte_quelle']), ([], 'FIKTIV Test'))

    def test_laufendes_halbjahr_fehlt(self):
        Basiszinssatz.objects.filter(gueltig_ab='2027-07-01').delete()
        self.assertEqual(self.status()['basiszins']['halbjahre_fehlend'], ['2027-07'])

    def test_beide_fehlen_und_keine_quelle(self):
        Basiszinssatz.objects.all().delete()
        d = self.status()['basiszins']
        self.assertEqual((d['halbjahre_fehlend'], d['letzte_quelle']), (['2027-01', '2027-07'], None))

    def test_halbjahreswechsel_vorheriges_halbjahr_jahr_davor(self):
        from datetime import date
        self.assertEqual(
            miet_mahnlauf_status.benoetigte_halbjahre(date(2028, 2, 1)), [date(2027, 7, 1), date(2028, 1, 1)],
        )

    def test_exakter_halbjahresbeginn_wird_verlangt(self):
        # ein Satz mit abweichendem gueltig_ab zaehlt nicht (wie basiszins_fuer_halbjahr, kein Rueckfall)
        Basiszinssatz.objects.filter(gueltig_ab='2027-07-01').update(gueltig_ab='2027-07-02')
        self.assertEqual(self.status()['basiszins']['halbjahre_fehlend'], ['2027-07'])


class BundeslandTest(StatusBasis):

    def test_alles_gepflegt(self):
        self.assertEqual(self.status()['objekte_ohne_bundesland'], [])

    def test_bundesland_leer(self):
        self.objekt.bundesland = ''
        self.objekt.save(update_fields=['bundesland'])
        self.assertEqual(
            self.status()['objekte_ohne_bundesland'],
            [{'id': str(self.objekt.pk), 'bezeichnung': self.objekt.bezeichnung}],
        )

    def test_unbekanntes_bundesland_zaehlt_wie_im_mahnlauf(self):
        self.objekt.bundesland = 'XX'
        self.objekt.save(update_fields=['bundesland'])
        self.assertEqual(len(self.status()['objekte_ohne_bundesland']), 1)

    def test_weg_und_objekt_ohne_vertrag_werden_ignoriert(self):
        self.weiteres_objekt('990402', typ='WEG', bundesland='', mit_vertrag=False)
        self.weiteres_objekt('990403', typ='ZH', bundesland='', mit_vertrag=False)
        self.assertEqual(self.status()['objekte_ohne_bundesland'], [])

    def test_sev_objekt_mit_vertrag_und_leerem_bundesland(self):
        sev = self.weiteres_objekt('990404', typ='SEV', bundesland='')
        self.assertEqual(
            self.status()['objekte_ohne_bundesland'], [{'id': str(sev.pk), 'bezeichnung': sev.bezeichnung}],
        )


class MahnEinstellungTest(StatusBasis):

    def test_vorhanden(self):
        d = self.status()
        self.assertEqual((d['mahn_einstellung_vorhanden'], d['objekte_ohne_mahn_einstellung']), (True, []))

    def test_fehlt(self):
        MahnEinstellung.objects.filter(objekt=self.objekt).delete()
        d = self.status()
        self.assertFalse(d['mahn_einstellung_vorhanden'])
        self.assertEqual(d['objekte_ohne_mahn_einstellung'], [{'id': str(self.objekt.pk), 'bezeichnung': self.objekt.bezeichnung}])


class VorlagenTest(StatusBasis):

    def test_ohne_vorlagen(self):
        self.assertEqual(self.status()['vorlagen'], {'mahnung_1_freigegeben': False, 'mahnung_2_freigegeben': False})

    def test_angelegt_aber_nicht_freigegeben(self):
        seed_service.seede_miet_vorlagen()
        self.assertEqual(self.status()['vorlagen'], {'mahnung_1_freigegeben': False, 'mahnung_2_freigegeben': False})

    def test_beide_freigegeben_und_einzeln(self):
        seed_service.seede_miet_vorlagen()
        freigeber = type(self.user).objects.create_user('freigeber', password='x', is_superuser=True)
        vorlage_service.freigeben(VorlagenVersion.objects.get(vorlage__code='miet_mahnung_stufe_1'), freigeber)
        self.assertEqual(self.status()['vorlagen'], {'mahnung_1_freigegeben': True, 'mahnung_2_freigegeben': False})
        vorlage_service.freigeben(VorlagenVersion.objects.get(vorlage__code='miet_mahnung_letzte'), freigeber)
        self.assertEqual(self.status()['vorlagen'], {'mahnung_1_freigegeben': True, 'mahnung_2_freigegeben': True})


class FehlerkapselungTest(StatusBasis):

    def test_teilcheck_fehler_ergibt_null_und_rest_bleibt(self):
        with mock.patch.object(miet_mahnlauf_status, '_fehlende_halbjahre', side_effect=RuntimeError('x')), \
                mock.patch.object(miet_mahnlauf_status, '_vorlagen', side_effect=RuntimeError('y')), \
                mock.patch.object(miet_mahnlauf_status, '_mietobjekte', side_effect=RuntimeError('z')):
            d = self.status()
        self.assertIsNone(d['basiszins']['halbjahre_fehlend'])
        self.assertEqual(d['basiszins']['letzte_quelle'], 'FIKTIV Test')
        self.assertIsNone(d['vorlagen'])
        self.assertIsNone(d['objekte_ohne_bundesland'])
        self.assertIsNone(d['mahn_einstellung_vorhanden'])
        self.assertIsNone(d['objekte_ohne_mahn_einstellung'])
        self.assertTrue(d['gate_aktiv'])


class LesendTest(StatusBasis):

    def _selects(self):
        with CaptureQueriesContext(connection) as ctx:
            self.status()
        return [q['sql'] for q in ctx.captured_queries]

    def test_nur_select_keine_schreibzugriffe(self):
        sqls = self._selects()
        self.assertTrue(sqls)
        for sql in sqls:
            self.assertTrue(sql.lstrip().upper().startswith('SELECT'), sql)

    def test_datenbestand_unveraendert(self):
        vorher = (Basiszinssatz.objects.count(), MahnEinstellung.objects.count(), MietSollstellung.objects.count())
        self.status()
        self.status()
        self.assertEqual(
            vorher, (Basiszinssatz.objects.count(), MahnEinstellung.objects.count(), MietSollstellung.objects.count()),
        )

    def test_query_zahl_waechst_nicht_mit_objektzahl(self):
        klein = len(self._selects())
        for i in range(3):
            self.weiteres_objekt(f'9905{i:02d}', bundesland='' if i == 0 else 'BY', einstellung=i != 1)
        self.assertEqual(len(self._selects()), klein)
        d = self.status()
        self.assertEqual(len(d['objekte_ohne_bundesland']), 1)
        self.assertEqual(len(d['objekte_ohne_mahn_einstellung']), 1)
