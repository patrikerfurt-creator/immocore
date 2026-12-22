"""
Tests P4c: Postkopien-Listen/CSV (Spec Kap. 9 Nr. 14, 14b) und Werbe-Export (14c).
Testdaten entstehen direkt über Modelle und ``postfach_service``.
"""
import csv
import io
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import connection
from rest_framework.test import APIClient

from apps.dokumente.models import Dokument
from apps.korrespondenz.models import Serienlauf, Vorlage, VorlagenVersion
from apps.portal.models import (
    EinwilligungUnveraenderlich, PortalEinwilligung, PortalZustellung, WerbeExport,
)
from apps.portal.services import einwilligung_service, postkopie_csv, werbe_export_service
from apps.versammlung.models import Eigentuemerversammlung
from .basis import erstelle_eigentuemer, erstelle_einheit, verknuepfe
from .test_bevollmaechtigter import erstelle_bevollmaechtigten, trage_ein
from .test_postfach import PostfachBasis, melde_an

User = get_user_model()
PE = PortalEinwilligung
PZ = PortalZustellung
BASIS = '/api/v1/portal-verwaltung/'
BERLIN = ZoneInfo('Europe/Berlin')


def lies_csv(antwort) -> tuple[list, list]:
    """(Kopfzeile, Datenzeilen als Dicts) einer CSV-Antwort; prüft BOM und Semikolon."""
    roh = antwort.content
    assert roh.startswith(b'\xef\xbb\xbf'), 'BOM fehlt'
    zeilen = list(csv.reader(io.StringIO(roh.decode('utf-8-sig')), delimiter=';'))
    kopf = zeilen[0]
    return kopf, [dict(zip(kopf, z)) for z in zeilen[1:]]


class ListenBasis(PostfachBasis):
    def setUp(self):
        super().setUp()
        einwilligung_service.aendere_zusatzkopie(self.zugang_a, 'post', mitarbeiter=self.user)
        self.staffel(datetime(2020, 1, 1).date(), [(5, 95), (20, 180)])
        vorlage = Vorlage.objects.create(code='p4c', bezeichnung='P4c', anlass='p4c')
        version = VorlagenVersion.objects.create(
            vorlage=vorlage, version=1, betreff='B', inhalt=[], status='freigegeben')
        self.lauf = Serienlauf.objects.create(
            vorlage_version=version, objekt=self.objekt, status='versendet')
        self.lauf2 = Serienlauf.objects.create(
            vorlage_version=version, objekt=self.objekt, status='versendet')
        self.ev = Eigentuemerversammlung.objects.create(
            objekt=self.objekt, erstellt_von=self.user)

    def postkopie(self, titel, seiten, **kw):
        dok = self.neues_dokument(seiten, f'{titel}.pdf')
        kw.setdefault('einheit', self.einheit)
        return self.bereit(dokument=dok, titel=titel, **kw)

    def csv(self, **params):
        antwort = self.verwaltung.get(BASIS + 'postkopien/csv/', params)
        self.assertEqual(antwort.status_code, 200, getattr(antwort, 'data', None))
        return antwort, *lies_csv(antwort)


class PostkopienCsvTest(ListenBasis):
    def test_14_nur_postkopien_des_laufs_mit_seiten_und_summe(self):
        self.postkopie('Brief1', 3, quelle='serienlauf', serienlauf=self.lauf)
        self.postkopie('Brief2', 7, quelle='serienlauf', serienlauf=self.lauf)
        self.postkopie('Anderer Lauf', 2, quelle='serienlauf', serienlauf=self.lauf2)
        self.postkopie('Ohne Lauf', 2, quelle='einzelschreiben')
        antwort, kopf, zeilen = self.csv(serienlauf=str(self.lauf.pk))
        self.assertEqual(kopf, postkopie_csv.SPALTEN)
        daten, summe = zeilen[:-1], zeilen[-1]
        self.assertEqual(sorted(z['dokument'] for z in daten), ['Brief1', 'Brief2'])
        je = {z['dokument']: z for z in daten}
        self.assertEqual(je['Brief1']['seiten'], '3')
        self.assertEqual(je['Brief1']['eigentuemer_nr'], 'P-PF-A')
        self.assertEqual(je['Brief1']['eigentuemer_name'], self.a.name)
        self.assertEqual(je['Brief1']['porto_eur'], '0,95')
        self.assertEqual(je['Brief1']['seitenpreis_eur'], '0,30')
        self.assertEqual(je['Brief1']['seiten_eur'], '0,90')
        self.assertEqual(je['Brief1']['summe_eur'], '1,85')
        self.assertEqual(je['Brief1']['kostenfrei'], 'nein')
        self.assertEqual(je['Brief1']['hinweis'], '')
        self.assertEqual(je['Brief2']['blatt'], '7')
        self.assertEqual(je['Brief2']['porto_eur'], '1,80')
        self.assertEqual(je['Brief2']['summe_eur'], '3,90')
        self.assertEqual(summe['eigentuemer_name'], 'Summe')
        self.assertEqual(summe['seiten'], '10')
        self.assertEqual(summe['summe_eur'], '5,75')
        self.assertIn('postkopien_serienlauf_', antwort['Content-Disposition'])

    def test_14_ev_filter(self):
        self.postkopie('Einladung', 4, quelle='versammlung', ev=self.ev)
        self.postkopie('Brief', 4, quelle='serienlauf', serienlauf=self.lauf)
        _, _, zeilen = self.csv(ev=str(self.ev.pk))
        self.assertEqual([z['dokument'] for z in zeilen[:-1]], ['Einladung'])

    def test_keine_postkopie_oder_zurueckgezogen_nicht_enthalten(self):
        einwilligung_service.aendere_zusatzkopie(self.zugang_a, 'keine', mitarbeiter=self.user)
        self.postkopie('Ohne Kopie', 3, quelle='serienlauf', serienlauf=self.lauf)
        einwilligung_service.aendere_zusatzkopie(self.zugang_a, 'post', mitarbeiter=self.user)
        weg = self.postkopie('Zurueck', 3, quelle='serienlauf', serienlauf=self.lauf)
        self.postkopie('Bleibt', 3, quelle='serienlauf', serienlauf=self.lauf)
        self.verwaltung.post(f'{BASIS}zustellungen/{weg.pk}/zurueckziehen/',
                             {'grund': 'Irrtum'}, format='json')
        _, _, zeilen = self.csv(serienlauf=str(self.lauf.pk))
        self.assertEqual([z['dokument'] for z in zeilen[:-1]], ['Bleibt'])

    def test_14b_monat_nur_einzelschreiben_des_monats(self):
        z_mai = self.postkopie('Mai', 2, quelle='einzelschreiben')
        z_jun = self.postkopie('Juni', 2, quelle='einzelschreiben')
        z_lauf = self.postkopie('Lauf', 2, quelle='serienlauf', serienlauf=self.lauf)
        PZ.objects.filter(pk=z_mai.pk).update(
            bereitgestellt_am=datetime(2026, 5, 31, 23, 30, tzinfo=ZoneInfo('UTC')))  # 01.06. Berlin
        PZ.objects.filter(pk=z_jun.pk).update(
            bereitgestellt_am=datetime(2026, 6, 15, 10, 0, tzinfo=BERLIN))
        PZ.objects.filter(pk=z_lauf.pk).update(
            bereitgestellt_am=datetime(2026, 6, 15, 10, 0, tzinfo=BERLIN))
        antwort, _, zeilen = self.csv(monat='2026-06')
        self.assertEqual(sorted(z['dokument'] for z in zeilen[:-1]), ['Juni', 'Mai'])
        self.assertIn('postkopien_einzelschreiben_2026-06.csv', antwort['Content-Disposition'])
        _, _, mai = self.csv(monat='2026-05')
        self.assertEqual(mai, [mai[-1]])  # nur Summenzeile
        self.assertEqual(mai[-1]['seiten'], '0')

    def test_zu_haenden_und_anschrift_des_zustellers_bei_bevollmaechtigtem(self):
        bev = erstelle_bevollmaechtigten(email='bev@example.org')
        trage_ein(self.a, bev)
        zugang_bev, session = melde_an(bev)
        self.als(session)
        self.stimme_zu('post')
        z = self.postkopie('Vollmacht', 3, quelle='serienlauf', serienlauf=self.lauf)
        self.assertEqual(z.zugang, zugang_bev)
        _, _, zeilen = self.csv(serienlauf=str(self.lauf.pk))
        zeile = zeilen[0]
        self.assertEqual(zeile['eigentuemer_nr'], 'P-PF-A')
        self.assertEqual(zeile['eigentuemer_name'], self.a.name)
        self.assertEqual(zeile['zu_haenden'], bev.name)
        self.assertIn('Vollmachtweg', zeile['anschrift'])
        self.assertNotIn('Altstra', zeile['anschrift'])
        eigen = self.postkopie_ohne_vollmacht_zeile()
        self.assertEqual(eigen['zu_haenden'], '')

    def postkopie_ohne_vollmacht_zeile(self):
        b = erstelle_eigentuemer('Beta', 'beta@example.org', 'P-PF-B')
        verknuepfe(b, erstelle_einheit(self.objekt, '0002', 'EG rechts'))
        _, session_b = melde_an(b)
        self.als(session_b)
        self.stimme_zu('post')
        self.postkopie('Eigen', 2, person=b, quelle='serienlauf', serienlauf=self.lauf)
        _, _, zeilen = self.csv(serienlauf=str(self.lauf.pk))
        return next(z for z in zeilen if z['dokument'] == 'Eigen')

    def test_porto_fehlt_hinweis_und_summenwarnung(self):
        from apps.portal.models import PortoStaffel
        PortoStaffel.objects.all().delete()
        self.postkopie('Ohne Porto', 3, quelle='serienlauf', serienlauf=self.lauf)
        _, _, zeilen = self.csv(serienlauf=str(self.lauf.pk))
        self.assertEqual(zeilen[0]['hinweis'], 'Porto fehlt')
        self.assertEqual(zeilen[0]['porto_eur'], '')
        self.assertEqual(zeilen[0]['summe_eur'], '')
        self.assertIn('Porto fehlt', zeilen[-1]['hinweis'])

    def test_kostenfrei_ohne_hinweis_auch_ohne_zusatzkopie(self):
        einwilligung_service.aendere_zusatzkopie(self.zugang_a, 'keine', mitarbeiter=self.user)
        self.postkopie('Letzte Mahnung', 3, quelle='serienlauf', serienlauf=self.lauf,
                       post_kostenfrei=True)
        _, _, zeilen = self.csv(serienlauf=str(self.lauf.pk))
        zeile = zeilen[0]
        self.assertEqual(zeile['kostenfrei'], 'ja')
        self.assertEqual(zeile['summe_eur'], '0,00')
        self.assertEqual(zeile['hinweis'], '')

    def test_json_liste_gleiche_daten(self):
        self.postkopie('Brief1', 3, quelle='serienlauf', serienlauf=self.lauf)
        for params in ({'serienlauf': str(self.lauf.pk)}, ):
            antwort = self.verwaltung.get(BASIS + 'postkopien/', params)
            self.assertEqual(antwort.status_code, 200)
            self.assertEqual(len(antwort.data['zeilen']), 1)
            self.assertEqual(antwort.data['summe']['summe_cent'], 185)
            self.assertEqual(antwort.data['summe']['seiten'], 3)
        self.assertEqual(self.verwaltung.get(BASIS + 'postkopien/', {'monat': '2026-01'})
                         .data['zeilen'], [])
        self.assertEqual(self.verwaltung.get(BASIS + 'postkopien/', {'ev': str(self.ev.pk)})
                         .status_code, 200)

    def test_genau_ein_filter_und_gueltige_werte(self):
        for pfad in ('postkopien/', 'postkopien/csv/'):
            for params in ({}, {'serienlauf': str(self.lauf.pk), 'monat': '2026-06'},
                           {'monat': '2026-13'}, {'monat': 'abc'}, {'serienlauf': 'kaputt'}):
                antwort = self.verwaltung.get(BASIS + pfad, params)
                self.assertEqual(antwort.status_code, 400, (pfad, params))

    def test_csv_formelschutz(self):
        self.a.vorname = '=HYPERLINK("x")'
        self.a.save()
        self.postkopie('Brief', 3, quelle='serienlauf', serienlauf=self.lauf)
        _, _, zeilen = self.csv(serienlauf=str(self.lauf.pk))
        self.assertTrue(zeilen[0]['eigentuemer_name'].startswith("'="))

    def test_rechte_nur_mitarbeiter(self):
        anonym = APIClient()
        urls = ['postkopien/', 'postkopien/csv/', 'werbe-export/', 'werbe-export/gesamtliste/']
        for url in urls:
            self.assertEqual(anonym.get(BASIS + url, {'monat': '2026-06'}).status_code, 401, url)
        self.assertEqual(anonym.post(BASIS + 'werbe-export/').status_code, 401)
        portal = APIClient()
        portal.credentials(HTTP_AUTHORIZATION=f'Portal {self.session_a.token}')
        for url in urls:
            self.assertIn(portal.get(BASIS + url, {'monat': '2026-06'}).status_code, (401, 403), url)
        self.assertIn(portal.post(BASIS + 'werbe-export/').status_code, (401, 403))


class WerbeExportTest(PostfachBasis):
    def setUp(self):
        super().setUp()
        self.b = erstelle_eigentuemer('Beta', 'beta@example.org', 'P-PF-B')
        self.zugang_b, _ = melde_an(self.b)
        self.c = erstelle_eigentuemer('Gamma', 'gamma@example.org', 'P-PF-C')
        self.zugang_c, _ = melde_an(self.c)

    def erteile(self, zugang, art='werbung_maurer', version='werbung-v1'):
        return PE.objects.create(
            zugang=zugang, person=zugang.person, art=art, wert='erteilt', text_version=version,
            text='Text', text_sha256='0' * 64, quelle='meine_daten', portal_session_id=uuid4())

    def widerrufe(self, zugang, art='werbung_maurer'):
        return einwilligung_service.werbung_widerrufen(zugang, art, mitarbeiter=self.user)

    def export(self, firma='maurer'):
        antwort = self.verwaltung.post(BASIS + 'werbe-export/', {'firma': firma}, format='json')
        self.assertEqual(antwort.status_code, 201, antwort.data)
        return antwort.data

    def lade(self, daten):
        antwort = self.verwaltung.get(daten['csv_url'].replace('/api/v1/', '/api/v1/'))
        self.assertEqual(antwort.status_code, 200)
        return lies_csv(antwort)

    def test_14c_nur_erteilte_maurer_nicht_demme_nicht_widerrufene(self):
        self.erteile(self.zugang_a)
        self.erteile(self.zugang_b)
        self.widerrufe(self.zugang_b)           # erteilt und wieder widerrufen -> nicht enthalten
        self.erteile(self.zugang_c, 'werbung_demme')
        daten = self.export()
        self.assertEqual((daten['anzahl_neu'], daten['anzahl_widerrufen']), (1, 0))
        kopf, zeilen = self.lade(daten)
        self.assertEqual(kopf, werbe_export_service.SPALTEN_EXPORT)
        self.assertEqual(len(zeilen), 1)
        z = zeilen[0]
        self.assertEqual((z['aktion'], z['name'], z['email']), ('neu', self.a.name, 'alpha@example.org'))
        self.assertEqual(z['anrede'], 'Frau')
        self.assertEqual(z['textversion'], 'werbung-v1')
        self.assertIn('Altstraße', z['anschrift'])
        self.assertTrue(z['erteilt_am'])

    def test_14c_widerruf_seit_letztem_export_zweiter_export_leer(self):
        self.erteile(self.zugang_a)
        self.erteile(self.zugang_b)
        erster = self.export()
        self.assertEqual(erster['anzahl_neu'], 2)
        zweiter = self.export()                  # ohne Aenderung
        self.assertEqual((zweiter['anzahl_neu'], zweiter['anzahl_widerrufen']), (0, 0))
        self.assertEqual(self.lade(zweiter)[1], [])
        self.widerrufe(self.zugang_a)
        self.erteile(self.zugang_c)
        dritter = self.export()
        self.assertEqual((dritter['anzahl_neu'], dritter['anzahl_widerrufen']), (1, 1))
        _, zeilen = self.lade(dritter)
        je = {z['aktion']: z for z in zeilen}
        self.assertEqual(je['neu']['name'], self.c.name)
        self.assertEqual(je['widerruf']['name'], self.a.name)
        self.assertTrue(je['widerruf']['widerrufen_am'])
        self.assertTrue(je['widerruf']['erteilt_am'])
        self.assertEqual(self.export()['anzahl_widerrufen'], 0)   # Widerruf nur einmal

    def test_widerruf_ohne_vorherigen_export_wird_nicht_gemeldet(self):
        self.erteile(self.zugang_a)
        self.widerrufe(self.zugang_a)
        daten = self.export()
        self.assertEqual((daten['anzahl_neu'], daten['anzahl_widerrufen']), (0, 0))

    def test_erneute_erteilung_nach_export_und_widerruf_ist_neu(self):
        self.erteile(self.zugang_a)
        self.export()
        self.widerrufe(self.zugang_a)
        self.erteile(self.zugang_a, version='werbung-v2')
        daten = self.export()
        self.assertEqual((daten['anzahl_neu'], daten['anzahl_widerrufen']), (1, 0))

    def test_erneuter_download_reproduzierbar(self):
        self.erteile(self.zugang_a)
        daten = self.export()
        erste = self.verwaltung.get(daten['csv_url']).content
        self.widerrufe(self.zugang_a)
        self.erteile(self.zugang_b)
        self.export()
        self.assertEqual(self.verwaltung.get(daten['csv_url']).content, erste)

    def test_liste_der_exporte_und_firmenfilter(self):
        self.erteile(self.zugang_a)
        e1 = self.export()
        self.export('demme')
        antwort = self.verwaltung.get(BASIS + 'werbe-export/')
        self.assertEqual(len(antwort.data), 2)
        nur = self.verwaltung.get(BASIS + 'werbe-export/', {'firma': 'maurer'}).data
        self.assertEqual([e['id'] for e in nur], [e1['id']])
        self.assertEqual(self.verwaltung.post(
            BASIS + 'werbe-export/', {'firma': 'xyz'}, format='json').status_code, 400)

    def test_firmen_sind_unabhaengig(self):
        self.erteile(self.zugang_a, 'werbung_demme')
        self.assertEqual(self.export('maurer')['anzahl_neu'], 0)
        self.assertEqual(self.export('demme')['anzahl_neu'], 1)

    def test_gesamtliste_nur_aktuell_gueltige(self):
        self.erteile(self.zugang_a)
        self.erteile(self.zugang_b)
        self.widerrufe(self.zugang_b)
        self.erteile(self.zugang_c, 'werbung_demme')
        antwort = self.verwaltung.get(BASIS + 'werbe-export/gesamtliste/')
        kopf, zeilen = lies_csv(antwort)
        self.assertEqual(kopf, werbe_export_service.SPALTEN_GESAMT)
        self.assertEqual([z['name'] for z in zeilen], [self.a.name])
        self.assertIn('werbe_gesamtliste_maurer_', antwort['Content-Disposition'])
        demme = lies_csv(self.verwaltung.get(BASIS + 'werbe-export/gesamtliste/',
                                             {'firma': 'demme'}))[1]
        self.assertEqual([z['name'] for z in demme], [self.c.name])
        self.assertEqual(self.verwaltung.get(
            BASIS + 'werbe-export/gesamtliste/', {'firma': 'x'}).status_code, 400)
        # Die Gesamtliste protokolliert nichts.
        self.assertEqual(WerbeExport.objects.count(), 0)

    def test_append_only(self):
        self.erteile(self.zugang_a)
        export = WerbeExport.objects.get(pk=self.export()['id'])
        export.anzahl_neu = 99
        with self.assertRaises(EinwilligungUnveraenderlich):
            export.save()
        with self.assertRaises(EinwilligungUnveraenderlich):
            export.delete()
        self.assertEqual(WerbeExport.objects.get(pk=export.pk).anzahl_neu, 1)
