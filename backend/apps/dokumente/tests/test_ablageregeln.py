"""
Tests fuer die Ablagestruktur v2: Ablageregeln, Register der Wohnungs- und
Eigentuemerakte, gemeinsames Register WE01, Herkunft des Registers,
Sammel-Einsortieren, Listenfilter und der Massenlauf ``ablageregeln_anwenden``.

Leitplanken, die hier abgesichert werden:

* Handarbeit gewinnt immer: kein Regel-Lauf ueberschreibt ein von Hand
  gesetztes Register, und "bewusst ohne Register" bleibt ohne.
* Ein Trockenlauf aendert nichts, und ein zweiter Lauf auch nicht.
* Die Aktenansicht bleibt bei vielen Dokumenten bei einer festen Zahl von
  Datenbankabfragen.
"""
import io
import shutil
import tempfile
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.dokumente.models import Ablageregel, Aktenregister, Dokument
from apps.dokumente.services import ablage_service, akten_service
from apps.objekte.models import Einheit, Objekt, Wirtschaftsjahr
from apps.personen.models import EigentumsVerhaeltnis, Person
from apps.vorgaenge.models import Vorgang, VorgangTyp

User = get_user_model()

_MEDIA_TMP = tempfile.mkdtemp(prefix="immocore_test_media_ablage_")


def tearDownModule():
    shutil.rmtree(_MEDIA_TMP, ignore_errors=True)


def _reg(code):
    return Aktenregister.objects.get(code=code, objekt__isnull=True)


@override_settings(MEDIA_ROOT=_MEDIA_TMP)
class AblageBasis(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='ablage-tester', password='x')
        self.objekt = Objekt.objects.create(
            bezeichnung='WEG Ablage', objektnummer='AB001', objekt_typ='weg',
            ort='Teststadt', verwaltung_seit=date(2015, 1, 1))
        self.einheit = Einheit.objects.create(
            objekt=self.objekt, einheit_nr='W07', einheit_typ='Wohnung', lage='2. OG')
        self.person = Person.objects.create(
            personennummer='P-AB-1', person_typ='100', vorname='Erika',
            nachname='Ablage')

    def _dokument(self, *, dateiname='d.pdf', kategorie='Test',
                  dokument_typ='sonstiges', **felder) -> Dokument:
        dokument = Dokument(
            datei=ContentFile(b'%PDF-1.4 x', name=dateiname),
            dateiname=dateiname, kategorie=kategorie, dokument_typ=dokument_typ,
            hochgeladen_von=self.user, **felder)
        dokument.full_clean()
        dokument.save()
        return dokument


class SeedTest(AblageBasis):
    def test_wohnungsakte_hat_eigene_register_plus_we01_und_21(self):
        codes = [r.code for r in akten_service.register_einer_akte(
            Aktenregister.AKTENART_WOHNUNG)]
        self.assertEqual(codes, ['W01', 'W02', 'W03', 'W04', 'W05', 'W06', 'WE01', 'WE02', '21'])

    def test_eigentuemerakte_hat_eigene_register_plus_we01_und_21(self):
        codes = [r.code for r in akten_service.register_einer_akte(
            Aktenregister.AKTENART_EIGENTUEMER)]
        self.assertEqual(codes, ['E01', 'E02', 'E03', 'E04', 'E05', 'WE01', 'WE02', '21'])

    def test_hausakte_bleibt_unveraendert(self):
        codes = [r.code for r in akten_service.register_einer_akte(
            Aktenregister.AKTENART_HAUS)]
        self.assertEqual(codes, [f'{n:02d}' for n in range(1, 22)])

    def test_we01_gilt_in_wohnungs_und_eigentuemerakte_nicht_in_hausakte(self):
        we01 = _reg('WE01')
        self.assertTrue(we01.gilt_in('wohnung'))
        self.assertTrue(we01.gilt_in('eigentuemer'))
        self.assertFalse(we01.gilt_in('haus'))

    def test_aktenregister_api_filtert_auf_wohnungsakte(self):
        client = APIClient()
        client.force_authenticate(self.user)
        antwort = client.get('/api/v1/aktenregister/', {'aktenart': 'eigentuemer'})
        codes = [r['code'] for r in antwort.data['results']] if isinstance(
            antwort.data, dict) else [r['code'] for r in antwort.data]
        self.assertIn('WE01', codes)
        self.assertIn('E03', codes)
        self.assertNotIn('W01', codes)
        self.assertNotIn('05', codes)


class AblageregelBeimAnlegenTest(AblageBasis):
    def test_ev_protokoll_landet_in_14(self):
        dokument = self._dokument(kategorie='EV-Protokoll', objekt=self.objekt)
        self.assertEqual(dokument.register.code, '14')
        self.assertEqual(dokument.register_quelle, 'regel')

    def test_einzelabrechnung_an_der_einheit_landet_in_we01(self):
        dokument = self._dokument(kategorie='Jahresabrechnung', einheit=self.einheit)
        self.assertEqual(dokument.register.code, 'WE01')

    def test_beschluss_ueber_dokumenttyp(self):
        dokument = self._dokument(dokument_typ='beschluss', objekt=self.objekt)
        self.assertEqual(dokument.register.code, '15')

    def test_kategorie_schlaegt_dokumenttyp(self):
        # EV-Protokoll (Kategorie -> 14) mit Typ "beschluss" (-> 15): die
        # spezifischere Kategorie gewinnt.
        dokument = self._dokument(kategorie='EV-Protokoll', dokument_typ='beschluss',
                                  objekt=self.objekt)
        self.assertEqual(dokument.register.code, '14')

    def test_abrechnung_haengt_von_der_akte_ab(self):
        am_objekt = self._dokument(dokument_typ='abrechnung', objekt=self.objekt)
        an_einheit = self._dokument(dokument_typ='abrechnung', einheit=self.einheit)
        self.assertEqual(am_objekt.register.code, '19')     # Gesamt: Hausakte 19
        self.assertEqual(an_einheit.register.code, 'WE01')  # Einzel: W + E

    def test_persoenliche_ev_einladung_in_e04(self):
        dokument = self._dokument(kategorie='EV-Einladung', person=self.person)
        self.assertEqual(dokument.register.code, 'E04')

    def test_neutrale_ev_einladung_bekommt_keine_regel(self):
        # Die legt das EV-Modul selbst nach "16/x" ab (Task 3).
        dokument = self._dokument(kategorie='EV-Einladung', objekt=self.objekt)
        self.assertIsNone(dokument.register_id)

    def test_vorgangsdokument_erbt_register_ueber_vorgangstyp(self):
        vorgang = Vorgang.objects.create(
            typ=VorgangTyp.objects.get(code='versicherungsschaden'),
            betreff='Wasserschaden', objekt=self.objekt, erstellt_von=self.user)
        dokument = self._dokument(vorgang=vorgang)
        self.assertEqual(dokument.register.code, '06')

    def test_maengelmeldung_an_einheit_geht_in_w04(self):
        vorgang = Vorgang.objects.create(
            typ=VorgangTyp.objects.get(code='maengelmeldung'),
            betreff='Fenster', einheit=self.einheit, erstellt_von=self.user)
        dokument = self._dokument(vorgang=vorgang)
        self.assertEqual(dokument.register.code, 'W04')

    def test_unbearbeitete_mail_ohne_owner_bleibt_unsortiert(self):
        from apps.vorgaenge.models import MailImportProtokoll
        protokoll = MailImportProtokoll.objects.create(
            dateiname='x.eml', status='nicht_zugeordnet')
        dokument = self._dokument(kategorie='EV-Protokoll', mail_import=protokoll)
        self.assertIsNone(dokument.register_id)

    def test_regel_greift_wenn_kontext_spaeter_nachgetragen_wird(self):
        # Posteingang: Mail wird einem Vorgang zugeordnet -> Register folgt.
        from apps.vorgaenge.models import MailImportProtokoll
        protokoll = MailImportProtokoll.objects.create(
            dateiname='y.eml', status='nicht_zugeordnet')
        dokument = self._dokument(kategorie='E-Mail Posteingang', mail_import=protokoll)
        vorgang = Vorgang.objects.create(
            typ=VorgangTyp.objects.get(code='sanierung'),
            betreff='Dach', objekt=self.objekt, erstellt_von=self.user)
        dokument.vorgang = vorgang
        dokument.save(update_fields=['vorgang'])
        dokument.refresh_from_db()
        self.assertEqual(dokument.register.code, '18')
        self.assertEqual(dokument.register_quelle, 'regel')

    def test_von_hand_gewaehltes_register_bleibt(self):
        dokument = self._dokument(kategorie='EV-Protokoll', objekt=self.objekt,
                                  register=_reg('07'), register_quelle='hand')
        self.assertEqual(dokument.register.code, '07')

    def test_bewusst_ohne_register_bleibt_ohne(self):
        dokument = self._dokument(objekt=self.objekt)
        ablage_service.einsortieren(dokument, None, quelle='hand')
        dokument.kategorie = 'EV-Protokoll'
        dokument.save()
        dokument.refresh_from_db()
        self.assertIsNone(dokument.register_id)

    def test_inaktive_regel_greift_nicht(self):
        Ablageregel.objects.filter(wert='EV-Protokoll').update(aktiv=False)
        dokument = self._dokument(kategorie='EV-Protokoll', objekt=self.objekt)
        self.assertIsNone(dokument.register_id)

    def test_revisionssicheres_dokument_bekommt_trotzdem_register(self):
        dokument = self._dokument(kategorie='EV-Protokoll', objekt=self.objekt,
                                  revisionssicher=True)
        self.assertEqual(dokument.register.code, '14')


class AblageregelValidierungTest(AblageBasis):
    def test_regel_darf_nicht_in_register_fremder_akte_zeigen(self):
        regel = Ablageregel(merkmal='kategorie', wert='X', aktenart='wohnung',
                            register=_reg('05'))
        with self.assertRaises(ValidationError):
            regel.full_clean()

    def test_regel_ohne_aktenart_sortiert_nicht_in_fremde_akte(self):
        # Regel "jede Akte" -> 05 Wartung; ein Dokument an der Einheit
        # bekaeme damit ein Register, das in seiner Wohnungsakte nicht
        # erscheint. Das darf nicht passieren.
        Ablageregel.objects.create(merkmal='kategorie', wert='Wartungsvertrag',
                                   register=_reg('05'))
        an_einheit = self._dokument(kategorie='Wartungsvertrag', einheit=self.einheit)
        am_objekt = self._dokument(kategorie='Wartungsvertrag', objekt=self.objekt)
        self.assertIsNone(an_einheit.register_id)
        self.assertEqual(am_objekt.register.code, '05')


class AkteMitWe01Test(AblageBasis):
    def test_einzelabrechnung_in_wohnungs_und_eigentuemerakte_unter_we01(self):
        EigentumsVerhaeltnis.objects.create(
            person=self.person, einheit=self.einheit, beginn=date(2020, 1, 1))
        dokument = self._dokument(kategorie='Jahresabrechnung', einheit=self.einheit,
                                  dokument_datum=date(2025, 12, 31))

        for aktenart, menge in (
                ('wohnung', akten_service.wohnungsakte(self.einheit)),
                ('eigentuemer', akten_service.eigentuemerakte(self.person))):
            with self.subTest(aktenart=aktenart):
                gruppen = akten_service.nach_registern(menge, aktenart)
                we01 = next(g for g in gruppen if g['code'] == 'WE01')
                self.assertIn(dokument, we01['dokumente'])

    def test_in_hausakte_unter_andere_akte_nicht_in_arbeitsliste(self):
        dokument = self._dokument(kategorie='Jahresabrechnung', einheit=self.einheit)
        gruppen = akten_service.nach_registern(
            akten_service.hausakte(self.objekt), 'haus', objekt=self.objekt)
        nach_art = {g['art']: g for g in gruppen if g['art'] != 'register'}
        self.assertIn(dokument, nach_art['andere_akte']['dokumente'])
        self.assertNotIn('ohne_register', nach_art)

    def test_besitzzeit_gilt_auch_fuer_we01(self):
        # Verkauf zum 30.06.2025: der Plan fuer 2026 gehoert dem Kaeufer.
        kaeufer = Person.objects.create(
            personennummer='P-AB-2', person_typ='100', vorname='Neu', nachname='Kaeufer')
        EigentumsVerhaeltnis.objects.create(
            person=self.person, einheit=self.einheit,
            beginn=date(2020, 1, 1), ende=date(2025, 6, 30))
        EigentumsVerhaeltnis.objects.create(
            person=kaeufer, einheit=self.einheit, beginn=date(2025, 7, 1))
        plan_2026 = self._dokument(kategorie='Einzelwirtschaftsplan',
                                   dokument_typ='abrechnung', einheit=self.einheit,
                                   dokument_datum=date(2026, 1, 1))
        self.assertNotIn(plan_2026, set(akten_service.eigentuemerakte(self.person)))
        self.assertIn(plan_2026, set(akten_service.eigentuemerakte(kaeufer)))

    def test_abfragezahl_der_akte_waechst_nicht_mit_den_dokumenten(self):
        for i in range(5):
            self._dokument(dateiname=f'a{i}.pdf', einheit=self.einheit)
        client = APIClient()
        client.force_authenticate(self.user)
        with CaptureQueriesContext(connection) as wenige:
            client.get('/api/v1/akten/hausakte/', {'objekt': str(self.objekt.id)})
        for i in range(40):
            self._dokument(dateiname=f'b{i}.pdf', einheit=self.einheit)
        with CaptureQueriesContext(connection) as viele:
            antwort = client.get('/api/v1/akten/hausakte/', {'objekt': str(self.objekt.id)})
        self.assertEqual(antwort.status_code, 200)
        self.assertEqual(len(viele), len(wenige))


class MassenlaufTest(AblageBasis):
    """``ablageregeln_anwenden`` ueber einen Bestand, der VOR den Regeln
    entstanden ist (simuliert: Regeln aus, anlegen, Regeln an)."""

    def setUp(self):
        super().setUp()
        Ablageregel.objects.update(aktiv=False)
        self.protokolle = [self._dokument(dateiname=f'p{i}.pdf', kategorie='EV-Protokoll',
                                          objekt=self.objekt) for i in range(30)]
        self.abrechnungen = [self._dokument(dateiname=f'a{i}.pdf',
                                            kategorie='Jahresabrechnung',
                                            einheit=self.einheit) for i in range(20)]
        self.sonstige = [self._dokument(dateiname=f's{i}.pdf', objekt=self.objekt)
                         for i in range(10)]
        self.hand = self._dokument(dateiname='hand.pdf', kategorie='EV-Protokoll',
                                   objekt=self.objekt)
        ablage_service.einsortieren(self.hand, _reg('07'), quelle='hand')
        Ablageregel.objects.update(aktiv=True)

    def _lauf(self, *args):
        out = io.StringIO()
        call_command('ablageregeln_anwenden', *args, stdout=out)
        return out.getvalue()

    def test_trockenlauf_aendert_nichts(self):
        ausgabe = self._lauf()
        self.assertIn('50 Dokument(e)', ausgabe)
        self.assertEqual(Dokument.objects.filter(register_quelle='regel').count(), 0)

    def test_lauf_sortiert_ein_und_ist_wiederholbar(self):
        self._lauf('--ja')
        self.assertEqual(Dokument.objects.filter(register__code='14',
                                                 register_quelle='regel').count(), 30)
        self.assertEqual(Dokument.objects.filter(register__code='WE01').count(), 20)
        self.assertEqual(Dokument.objects.filter(
            pk__in=[d.pk for d in self.sonstige], register__isnull=True).count(), 10)
        self.hand.refresh_from_db()
        self.assertEqual(self.hand.register.code, '07')
        self.assertIn('0 Dokument(e)', self._lauf('--ja'))

    def test_zuruecksetzen_nimmt_nur_regel_register_zurueck(self):
        self._lauf('--ja')
        self._lauf('--zuruecksetzen', '--ja')
        self.assertEqual(Dokument.objects.filter(register_quelle='regel').count(), 0)
        self.assertEqual(Dokument.objects.filter(register__isnull=False).count(), 1)
        self.hand.refresh_from_db()
        self.assertEqual(self.hand.register.code, '07')

    def test_csv_zum_bewerten(self):
        pfad = f'{_MEDIA_TMP}/lauf.csv'
        self._lauf('--csv', pfad)
        with open(pfad, encoding='utf-8') as f:
            zeilen = f.read().splitlines()
        self.assertEqual(len(zeilen), 51)
        self.assertTrue(zeilen[0].endswith('bewertung'))


class ApiTest(AblageBasis):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_sammel_einsortieren(self):
        a = self._dokument(dateiname='a.pdf', objekt=self.objekt)
        b = self._dokument(dateiname='b.pdf', objekt=self.objekt)
        antwort = self.client.post('/api/v1/dokumente/einsortieren-sammel/', {
            'dokumente': [str(a.id), str(b.id)], 'register': str(_reg('06').id),
        }, format='json')
        self.assertEqual(antwort.status_code, 200, antwort.data)
        self.assertEqual(antwort.data['anzahl'], 2)
        for d in (a, b):
            d.refresh_from_db()
            self.assertEqual(d.register.code, '06')
            self.assertEqual(d.register_quelle, 'hand')

    def test_sammel_einsortieren_alles_oder_nichts(self):
        fremdes = Objekt.objects.create(
            bezeichnung='WEG Fremd', objektnummer='AB002', objekt_typ='weg',
            ort='Teststadt', verwaltung_seit=date(2015, 1, 1))
        eigenes_register = Aktenregister.objects.create(
            code='05/A', bezeichnung='Hebeanlage', objekt=self.objekt,
            eltern=_reg('05'), sortierung=50)
        hier = self._dokument(dateiname='hier.pdf', objekt=self.objekt)
        dort = self._dokument(dateiname='dort.pdf', objekt=fremdes)
        antwort = self.client.post('/api/v1/dokumente/einsortieren-sammel/', {
            'dokumente': [str(hier.id), str(dort.id)], 'register': str(eigenes_register.id),
        }, format='json')
        self.assertEqual(antwort.status_code, 400)
        hier.refresh_from_db()
        self.assertIsNone(hier.register_id)

    def test_sammel_einsortieren_unbekannte_id(self):
        antwort = self.client.post('/api/v1/dokumente/einsortieren-sammel/', {
            'dokumente': ['00000000-0000-0000-0000-000000000000'], 'register': None,
        }, format='json')
        self.assertEqual(antwort.status_code, 400)

    def test_einzel_einsortieren_setzt_quelle_hand(self):
        d = self._dokument(objekt=self.objekt)
        self.client.post(f'/api/v1/dokumente/{d.id}/einsortieren/',
                         {'register': str(_reg('08').id)}, format='json')
        d.refresh_from_db()
        self.assertEqual(d.register_quelle, 'hand')

    def _ids(self, **params):
        antwort = self.client.get('/api/v1/dokumente/', params)
        self.assertEqual(antwort.status_code, 200)
        daten = antwort.data['results'] if isinstance(antwort.data, dict) else antwort.data
        return {d['id'] for d in daten}

    def test_listenfilter(self):
        protokoll = self._dokument(kategorie='EV-Protokoll', objekt=self.objekt,
                                   dokument_datum=date(2024, 5, 1))
        unsortiert = self._dokument(objekt=self.objekt, dokument_datum=date(2025, 1, 1))
        unter = Aktenregister.objects.create(
            code='14/A', bezeichnung='EV 2024', objekt=self.objekt,
            eltern=_reg('14'), sortierung=140)
        im_unterregister = self._dokument(objekt=self.objekt, register=unter)

        self.assertEqual(self._ids(register=str(_reg('14').id)),
                         {str(protokoll.id), str(im_unterregister.id)})
        self.assertIn(str(unsortiert.id), self._ids(register='ohne'))
        self.assertNotIn(str(protokoll.id), self._ids(register='ohne'))
        # im_unterregister hat kein fachliches Datum -> zaehlt das Ablagejahr.
        self.assertEqual(self._ids(jahr='2024', objekt=str(self.objekt.id)),
                         {str(protokoll.id)})
        self.assertIn(str(protokoll.id), self._ids(dokument_typ='sonstiges'))

    def test_suche_findet_titel(self):
        d = self._dokument(objekt=self.objekt, titel='Brandschutzgutachten Tiefgarage')
        self.assertIn(str(d.id), self._ids(search='Brandschutz'))

    def test_api_setzt_register_quelle_selbst(self):
        antwort = self.client.post('/api/v1/dokumente/', {
            'datei': ContentFile(b'%PDF-1.4 x', name='u.pdf'),
            'kategorie': 'allgemein', 'objekt': str(self.objekt.id),
            'register': str(_reg('10').id), 'register_quelle': 'regel',
        }, format='multipart')
        self.assertEqual(antwort.status_code, 201, antwort.data)
        self.assertEqual(Dokument.objects.get(pk=antwort.data['id']).register_quelle, 'hand')

    def test_akte_liefert_art_und_jahr(self):
        self._dokument(objekt=self.objekt, dokument_datum=date(2023, 3, 3))
        antwort = self.client.get('/api/v1/akten/hausakte/', {'objekt': str(self.objekt.id)})
        letzte = antwort.data['register'][-1]
        self.assertEqual(letzte['art'], 'ohne_register')
        self.assertEqual(letzte['dokumente'][0]['jahr'], 2023)
        self.assertEqual(antwort.data['register'][0]['art'], 'register')


@override_settings(MEDIA_ROOT=_MEDIA_TMP)
class EinzelwirtschaftsplanAblageTest(AblageBasis):
    def setUp(self):
        super().setUp()
        from apps.abrechnung_wp.models import Wirtschaftsplan
        self.zweite = Einheit.objects.create(
            objekt=self.objekt, einheit_nr='W08', einheit_typ='Wohnung', lage='3. OG')
        wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2026, beginn_monat=1)
        self.wp = Wirtschaftsplan.objects.create(
            wirtschaftsjahr=wj, status='beschlossen', wirkung_ab=date(2026, 1, 1),
            beschluss_datum=date(2025, 11, 20), erstellt_von=self.user)

    def _archiviere(self):
        from apps.abrechnung_wp.services import wp_pdf_service
        with mock.patch.object(wp_pdf_service, 'render_einzel_pdf',
                               return_value=b'%PDF-1.4 ewp'):
            return wp_pdf_service.archiviere_einzelwirtschaftsplaene(self.wp, self.user)

    def test_je_einheit_ein_dokument_in_we01(self):
        self.assertEqual(self._archiviere(), 2)
        plaene = Dokument.objects.filter(kategorie='Einzelwirtschaftsplan')
        self.assertEqual(plaene.count(), 2)
        for plan in plaene:
            self.assertEqual(plan.register.code, 'WE01')
            self.assertEqual(plan.dokument_datum, date(2026, 1, 1))
            self.assertIsNotNone(plan.einheit_id)
            self.assertIsNone(plan.objekt_id)

    def test_idempotent(self):
        self._archiviere()
        self.assertEqual(self._archiviere(), 0)
        self.assertEqual(Dokument.objects.filter(kategorie='Einzelwirtschaftsplan').count(), 2)

    def test_entwurf_wird_nicht_archiviert(self):
        self.wp.status = 'entwurf'
        self.wp.save(update_fields=['status'])
        self.assertEqual(self._archiviere(), 0)


@override_settings(MEDIA_ROOT=_MEDIA_TMP, ANTHROPIC_API_KEY='')
class DmsTestimportTest(AblageBasis):
    def setUp(self):
        super().setUp()
        self.ordner = tempfile.mkdtemp(prefix='dms_testimport_', dir=_MEDIA_TMP)
        import pathlib
        p = pathlib.Path(self.ordner)
        # Objektnummer als eigenes Token im Dateinamen -> Owner deterministisch
        for i in range(3):
            (p / f'AB001_Protokoll_{i}.txt').write_text('Protokoll', encoding='utf-8')
        (p / 'unbekannt.txt').write_text('ohne Bezug', encoding='utf-8')
        (p / 'bild.exe').write_bytes(b'x')   # falsche Endung: ignoriert

    def _lauf(self, *args):
        out = io.StringIO()
        call_command('dms_testimport', *args, stdout=out)
        return out.getvalue()

    def test_trockenlauf_legt_nichts_an_und_schreibt_csv(self):
        csv_pfad = f'{self.ordner}/ergebnis.csv'
        ausgabe = self._lauf('--ordner', self.ordner, '--ohne-ki', '--csv', csv_pfad)
        self.assertIn('4 Datei(en)', ausgabe)
        self.assertFalse(Dokument.objects.filter(kategorie='DMS-Testimport').exists())
        with open(csv_pfad, encoding='utf-8') as f:
            zeilen = f.read().splitlines()
        self.assertEqual(len(zeilen), 5)
        self.assertEqual(sum(';objekt;' in z for z in zeilen), 3)

    def test_anlegen_und_entfernen(self):
        User.objects.create_superuser('admin-ti', 'a@example.org', 'x')
        ausgabe = self._lauf('--ordner', self.ordner, '--ohne-ki', '--ja')
        self.assertIn('Angelegt: 3, ohne Owner nicht ablegbar: 1', ausgabe)
        angelegt = Dokument.objects.filter(kategorie='DMS-Testimport')
        self.assertEqual(angelegt.count(), 3)
        self.assertTrue(all(d.objekt_id == self.objekt.id for d in angelegt))

        self._lauf('--entfernen', '--ja')
        self.assertFalse(Dokument.objects.filter(kategorie='DMS-Testimport').exists())
