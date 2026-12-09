"""
Objektanlage-Wizard (Mietbuchhaltung Stufe 1, Nachtrag 1D, Spec 9a):
Schritt 8 erfasst fuer ZH/SEV Mietvertraege statt Eigentumsverhaeltnisse.

WEG bleibt unveraendert (Gegenprobe: EV + HausgeldHistorie + Personenkonto < 5000).
"""
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.konten.models import Personenkonto
from apps.objekte.models import Einheit, Objekt
from apps.personen.models import (
    EigentumsVerhaeltnis, HausgeldHistorie, Mietstaffel, Mietvertrag, Person,
)
from apps.prozesse.models import Prozess
from apps.prozesse.validators import ObjektAnlageValidator, pruefe_schritt8_mietvertraege
from apps.prozesse.views import ProzessViewSet, schritt_definitionen

FEHLER_ALT = 'Schritt 8 bitte als Mietverträge neu erfassen'


def _person(name='Mieter'):
    return Person.objects.create(person_typ='200', nachname=name)


def _vertrag(person, einheit_nr='WE01', **kw):
    daten = {
        'einheit_nr': einheit_nr, 'person_id': str(person.id), 'person_name': person.name,
        'beginn': '2026-01-01', 'kaltmiete': '650.00',
    }
    daten.update(kw)
    return daten


class _WizardBasis(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='oa_mv', password='x')
        self.person = _person('Muster')
        self.person2 = _person('Beispiel')

    def _prozess(self, objekt_typ, nummer, vertraege, einheiten=('WE01', 'WE02'), **step1_extra):
        return Prozess.objects.create(
            prozess_typ='objekt_anlegen',
            gestartet_von=self.user,
            steps_data={
                'objektnummer': nummer,
                '1': {'objekt_typ': objekt_typ, **step1_extra},
                '2': {
                    'bezeichnung': f'Test {objekt_typ}', 'strasse': 'Teststr. 1',
                    'plz': '60000', 'ort': 'Teststadt',
                    'verwaltung_seit': '2024-01-01', 'wirtschaftsjahr_start': 1,
                },
                '3': {'eingaenge': [{'bezeichnung': 'Eingang 1', 'ist_hauptadresse': True}]},
                '4': {'jahr': 2026},
                '5': {'einheiten': [
                    {'wohnungsbezeichnung': nr, 'einheit_typ': 'Gewerbe', 'lage': 'EG'}
                    for nr in einheiten
                ]},
                '6': {'bankkonten': [{'konto_typ': 'bewirtschaftung', 'bezeichnung': 'Bewirtschaftung'}]},
                '7': {'konten': []},
                '8': {'vertraege': vertraege},
                '9': {'grenzen': [{'ab': 0, 'bis': 1000, 'freigeber': 1}]},
            },
        )

    def _abschliessen(self, prozess):
        request = APIRequestFactory().post(f'/api/prozesse/{prozess.id}/abschliessen/')
        force_authenticate(request, user=self.user)
        view = ProzessViewSet.as_view({'post': 'abschliessen'})
        return view(request, pk=str(prozess.id))

    def _patch_step(self, prozess, nr, daten):
        request = APIRequestFactory().patch(
            f'/api/prozesse/{prozess.id}/step/{nr}/', {'daten': daten}, format='json')
        force_authenticate(request, user=self.user)
        return ProzessViewSet.as_view({'patch': 'step'})(request, pk=str(prozess.id), nr=str(nr))


class MietvertraegeAbschliessenTest(_WizardBasis):

    def _voller_vertrag(self):
        return _vertrag(
            self.person, beginn='2026-01-01', ende=None, kaltmiete='650.00',
            nebenkosten_vorauszahlung='120.50', kaution='1950.00',
            umsatzsteuer_option=True, ust_satz='19.00',
            vertragsabschluss='2025-12-01', kuendigungsverzicht_bis='2029-12-31',
            staffeln=[
                {'gueltig_ab': '2027-01-01', 'kaltmiete': '680.00'},
                {'gueltig_ab': '2028-01-01', 'kaltmiete': '710.00'},
            ],
        )

    def _pruefe_vollen_lauf(self, objekt_typ, nummer):
        p = self._prozess(objekt_typ, nummer, [self._voller_vertrag()],
                          umsatzsteuer_pflichtig=True, versteuerung='soll')
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        objekt = Objekt.objects.get(pk=response.data['objekt_id'])
        self.assertEqual(objekt.objekt_typ, objekt_typ)

        mv = Mietvertrag.objects.get(einheit__objekt=objekt)
        self.assertEqual(mv.einheit.einheit_nr, 'WE01')
        self.assertEqual(mv.mieter, self.person)
        self.assertEqual(mv.beginn, date(2026, 1, 1))
        self.assertIsNone(mv.ende)
        self.assertEqual(mv.status, 'aktiv')
        self.assertEqual(mv.kaltmiete, Decimal('650.00'))
        self.assertEqual(mv.nebenkosten_vorauszahlung, Decimal('120.50'))
        self.assertEqual(mv.kaution, Decimal('1950.00'))
        self.assertTrue(mv.umsatzsteuer_option)
        self.assertEqual(mv.ust_satz, Decimal('19.00'))
        self.assertEqual(mv.vertragsabschluss, date(2025, 12, 1))
        self.assertEqual(mv.kuendigungsverzicht_bis, date(2029, 12, 31))
        self.assertEqual(mv.vertragsnummer, f'MV-{nummer}-0001')

        staffeln = list(Mietstaffel.objects.filter(mietvertrag=mv).order_by('gueltig_ab')
                        .values_list('gueltig_ab', 'kaltmiete'))
        self.assertEqual(staffeln, [(date(2027, 1, 1), Decimal('680.00')),
                                    (date(2028, 1, 1), Decimal('710.00'))])

        konto = Personenkonto.objects.get(mietvertrag=mv)
        self.assertGreaterEqual(int(konto.kontonummer), 5000)
        self.assertEqual(konto.objekt, objekt)
        self.assertEqual(konto.eigentuemer, self.person)
        self.assertEqual(konto.debitor_typ, Personenkonto.DEBITOR_MIETER)

        # Keine EV, keine Hausgeld-Historie, kein WEG-Personenkonto
        self.assertFalse(EigentumsVerhaeltnis.objects.filter(einheit__objekt=objekt).exists())
        self.assertFalse(HausgeldHistorie.objects.filter(
            eigentumsverhaeltnis__einheit__objekt=objekt).exists())
        self.assertEqual(Personenkonto.objects.filter(objekt=objekt).count(), 1)
        # Antwort-Format unveraendert
        self.assertEqual(set(response.data), {'objekt_id', 'objektnummer', 'prozess'})
        # Einheit ohne Vertrag = leerstehend
        self.assertEqual(Mietvertrag.objects.filter(einheit__objekt=objekt).count(), 1)
        self.assertEqual(Einheit.objects.filter(objekt=objekt).count(), 2)

    def test_zh_mit_mietvertrag_staffel_und_verzicht(self):
        self._pruefe_vollen_lauf('ZH', '990201')

    def test_sev_mit_mietvertrag_staffel_und_verzicht(self):
        self._pruefe_vollen_lauf('SEV', '990202')

    def test_zwei_vertraege_zwei_einheiten_fortlaufende_nummern_und_konten(self):
        p = self._prozess('ZH', '990203', [
            _vertrag(self.person, 'WE01'),
            _vertrag(self.person2, 'WE02', ende='2026-12-31', kaltmiete='0'),
        ], umsatzsteuer_pflichtig=False)
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        vertraege = Mietvertrag.objects.filter(
            einheit__objekt_id=response.data['objekt_id']).order_by('vertragsnummer')
        self.assertEqual([v.vertragsnummer for v in vertraege], ['MV-990203-0001', 'MV-990203-0002'])
        nrs = sorted(int(k.kontonummer) for k in
                     Personenkonto.objects.filter(objekt_id=response.data['objekt_id']))
        self.assertEqual(nrs, [5000, 5001])

    def test_leerer_schritt_8_erlaubt_alle_einheiten_leer(self):
        p = self._prozess('ZH', '990204', [], umsatzsteuer_pflichtig=False)
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(Mietvertrag.objects.filter(
            einheit__objekt_id=response.data['objekt_id']).exists())

    def test_option_false_setzt_standard_satz(self):
        p = self._prozess('ZH', '990205', [_vertrag(self.person, ust_satz='7.00')],
                          umsatzsteuer_pflichtig=True, versteuerung='ist')
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        mv = Mietvertrag.objects.get(einheit__objekt_id=response.data['objekt_id'])
        self.assertFalse(mv.umsatzsteuer_option)
        self.assertEqual(mv.ust_satz, Decimal('19.00'))

    # -- Status aus Vertragsende (beendet, wenn ende < heute) ----------------

    def _status_fuer_ende(self, nummer, ende_delta):
        """Legt per Wizard einen Vertrag mit ende = heute + ende_delta Tage (None = ohne Ende) an."""
        heute = timezone.localdate()
        ende = None if ende_delta is None else (heute + timedelta(days=ende_delta)).isoformat()
        beginn = (heute - timedelta(days=400)).isoformat()
        p = self._prozess('ZH', nummer, [_vertrag(self.person, beginn=beginn, ende=ende)],
                          umsatzsteuer_pflichtig=False)
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        mv = Mietvertrag.objects.get(einheit__objekt_id=response.data['objekt_id'])
        self.assertTrue(Personenkonto.objects.filter(mietvertrag=mv).exists())
        return mv

    def test_ende_gestern_wird_beendet_mit_mieterkonto(self):
        mv = self._status_fuer_ende('990206', -1)
        self.assertEqual(mv.status, 'beendet')
        self.assertEqual(mv.ende, timezone.localdate() - timedelta(days=1))

    def test_ende_heute_bleibt_aktiv(self):
        self.assertEqual(self._status_fuer_ende('990207', 0).status, 'aktiv')

    def test_ende_morgen_bleibt_aktiv(self):
        self.assertEqual(self._status_fuer_ende('990208', 1).status, 'aktiv')

    def test_ohne_ende_bleibt_aktiv(self):
        self.assertEqual(self._status_fuer_ende('990209', None).status, 'aktiv')

    # -- Abweisungen ---------------------------------------------------------

    def _erwarte_400(self, prozess, teil, nummer):
        response = self._abschliessen(prozess)
        self.assertEqual(response.status_code, 400, getattr(response, 'data', None))
        self.assertTrue(any(teil in e for e in response.data['errors']), response.data['errors'])
        self.assertFalse(Objekt.objects.filter(objektnummer=nummer).exists())
        prozess.refresh_from_db()
        self.assertEqual(prozess.status, 'aktiv')

    def test_ust_gate_option_bei_objekt_ohne_steuer_400(self):
        p = self._prozess('ZH', '990206', [_vertrag(self.person, umsatzsteuer_option=True)],
                          umsatzsteuer_pflichtig=False)
        self._erwarte_400(p, 'Umsatzsteuer-Option nur in einem umsatzsteuerpflichtigen Objekt', '990206')
        self.assertFalse(Mietvertrag.objects.exists())

    def test_altes_ev_format_bei_zh_400(self):
        alt = {'einheit_nr': 'WE01', 'person_id': str(self.person.id), 'person_name': 'Muster',
               'beginn': '2026-01-01',
               'hausgeld_eintraege': [{'abrechnungsart_code': '900', 'betrag': '250'}]}
        p = self._prozess('ZH', '990207', [alt], umsatzsteuer_pflichtig=False)
        self._erwarte_400(p, FEHLER_ALT, '990207')

    def test_altes_ev_format_auch_mit_leerer_hausgeldliste_bei_sev_400(self):
        alt = {'einheit_nr': 'WE01', 'person_id': str(self.person.id), 'beginn': '2026-01-01',
               'hausgeld_eintraege': []}
        p = self._prozess('SEV', '990208', [alt], umsatzsteuer_pflichtig=False)
        self._erwarte_400(p, FEHLER_ALT, '990208')

    def test_zwei_vertraege_fuer_dieselbe_einheit_400(self):
        p = self._prozess('ZH', '990209', [
            _vertrag(self.person, 'WE01'), _vertrag(self.person2, 'WE01', beginn='2027-01-01'),
        ], umsatzsteuer_pflichtig=False)
        self._erwarte_400(p, 'höchstens ein Mietvertrag', '990209')

    def test_unbekannte_einheit_400(self):
        p = self._prozess('ZH', '990210', [_vertrag(self.person, 'XX99')],
                          umsatzsteuer_pflichtig=False)
        self._erwarte_400(p, 'existiert in Schritt 5 nicht', '990210')

    def test_unbekannte_person_400(self):
        p = self._prozess('ZH', '990211',
                          [_vertrag(self.person, person_id='11111111-1111-1111-1111-111111111111')],
                          umsatzsteuer_pflichtig=False)
        self._erwarte_400(p, 'Mieter existiert nicht', '990211')

    def test_mietvertrags_format_bei_weg_400(self):
        p = self._prozess('WEG', '990212', [_vertrag(self.person)])
        self._erwarte_400(p, 'nur für Mietobjekte', '990212')

    # -- Atomaritaet -----------------------------------------------------------

    def test_fehler_beim_anlegen_rollt_alles_zurueck(self):
        p = self._prozess('ZH', '990213', [_vertrag(self.person, 'WE01'),
                                           _vertrag(self.person2, 'WE02')],
                          umsatzsteuer_pflichtig=False)
        echte = Personenkonto.objects.create
        aufrufe = {'n': 0}

        def zweites_konto_scheitert(*args, **kwargs):
            aufrufe['n'] += 1
            if aufrufe['n'] == 2:
                raise RuntimeError('Konto kaputt')
            return echte(*args, **kwargs)

        with mock.patch.object(Personenkonto.objects, 'create', side_effect=zweites_konto_scheitert):
            response = self._abschliessen(p)
        self.assertEqual(response.status_code, 500)
        self.assertIn('Rollback', response.data['errors'][0])
        self.assertFalse(Objekt.objects.filter(objektnummer='990213').exists())
        self.assertFalse(Mietvertrag.objects.exists())
        self.assertFalse(Mietstaffel.objects.exists())
        self.assertFalse(Personenkonto.objects.exists())
        p.refresh_from_db()
        self.assertEqual(p.status, 'aktiv')


class WegGegenprobeTest(_WizardBasis):
    """WEG-Wizard bleibt im Verhalten unveraendert (F8)."""

    def test_weg_legt_ev_hausgeld_und_personenkonto_unter_5000_an(self):
        alt = {'einheit_nr': 'WE01', 'person_id': str(self.person.id), 'person_name': 'Muster',
               'beginn': '2026-01-01',
               'hausgeld_eintraege': [{'abrechnungsart_code': '900', 'betrag': '250.00'}]}
        p = self._prozess('WEG', '990214', [alt])
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        objekt = Objekt.objects.get(pk=response.data['objekt_id'])

        ev = EigentumsVerhaeltnis.objects.get(einheit__objekt=objekt)
        self.assertEqual(ev.person, self.person)
        self.assertEqual(ev.beginn, date(2026, 1, 1))
        hh = HausgeldHistorie.objects.get(eigentumsverhaeltnis=ev)
        self.assertEqual(hh.betrag, Decimal('250.00'))
        self.assertEqual(hh.abrechnungsart.code, '900')
        konto = Personenkonto.objects.get(vertrag=ev)
        self.assertLess(int(konto.kontonummer), 5000)
        self.assertFalse(Mietvertrag.objects.exists())

    def test_weg_ohne_vertraege_unveraendert(self):
        p = self._prozess('WEG', '990215', [])
        response = self._abschliessen(p)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(EigentumsVerhaeltnis.objects.exists())


class SchrittPatchUndDefinitionenTest(_WizardBasis):

    def test_step_patch_prueft_mietvertraege_gegen_schritt_1_und_5(self):
        p = self._prozess('ZH', '990216', [], umsatzsteuer_pflichtig=False)
        response = self._patch_step(p, 8, {'vertraege': [_vertrag(self.person, umsatzsteuer_option=True)]})
        self.assertEqual(response.status_code, 400)
        self.assertTrue(any('Umsatzsteuer-Option' in e for e in response.data['errors']))

        response = self._patch_step(p, 8, {'vertraege': [_vertrag(self.person)]})
        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))
        p.refresh_from_db()
        self.assertEqual(p.steps_data['8']['vertraege'][0]['kaltmiete'], '650.00')

    def test_step_patch_weist_altes_format_bei_zh_ab(self):
        p = self._prozess('ZH', '990217', [], umsatzsteuer_pflichtig=False)
        alt = {'einheit_nr': 'WE01', 'person_id': str(self.person.id), 'beginn': '2026-01-01',
               'hausgeld_eintraege': []}
        response = self._patch_step(p, 8, {'vertraege': [alt]})
        self.assertEqual(response.status_code, 400)
        self.assertTrue(any(FEHLER_ALT in e for e in response.data['errors']))

    def test_step_patch_weg_bleibt_wie_bisher(self):
        p = self._prozess('WEG', '990218', [])
        alt = {'einheit_nr': 'WE01', 'person_id': str(self.person.id), 'beginn': '2026-01-01',
               'hausgeld_eintraege': [{'abrechnungsart_code': '900', 'betrag': '1'}]}
        response = self._patch_step(p, 8, {'vertraege': [alt]})
        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))

    def test_schritt_definition_8_je_objekttyp(self):
        zh = self._prozess('ZH', '990219', [], umsatzsteuer_pflichtig=False)
        sev = self._prozess('SEV', '990220', [], umsatzsteuer_pflichtig=False)
        weg = self._prozess('WEG', '990221', [])
        self.assertEqual(schritt_definitionen(zh)[8], {'bezeichnung': 'Mietverträge', 'typ': 'mietvertraege'})
        self.assertEqual(schritt_definitionen(sev)[8]['bezeichnung'], 'Mietverträge')
        self.assertEqual(schritt_definitionen(weg)[8], {'bezeichnung': 'Verträge', 'typ': 'vertraege'})
        self.assertEqual(len(schritt_definitionen(zh)), 10)
        # Ohne Schritt 1 (noch nicht erfasst): Standard
        leer = Prozess.objects.create(prozess_typ='objekt_anlegen', gestartet_von=self.user, steps_data={})
        self.assertEqual(schritt_definitionen(leer)[8]['bezeichnung'], 'Verträge')


class Schritt8ValidatorTest(SimpleTestCase):
    """Reine Format-/Datums-/Betragspruefung (ohne Personen-Lookup: person_id fehlt bewusst nicht)."""

    STEP1_ZH = {'objekt_typ': 'ZH', 'umsatzsteuer_pflichtig': True, 'versteuerung': 'ist'}
    STEP5 = {'einheiten': [{'wohnungsbezeichnung': 'WE01'}]}

    def _fehler(self, **kw):
        eintrag = {'einheit_nr': 'WE01', 'person_id': 'kein-uuid', 'beginn': '2026-01-01',
                   'kaltmiete': '500'}
        eintrag.update(kw)
        # person_id ist absichtlich ungueltig: der Fehler "Mieter existiert nicht" wird herausgefiltert.
        fehler = pruefe_schritt8_mietvertraege(self.STEP1_ZH, self.STEP5, {'vertraege': [eintrag]})
        return [f for f in fehler if 'Mieter existiert nicht' not in f]

    def test_gueltiger_eintrag(self):
        self.assertEqual(self._fehler(), [])

    def test_pflichtfelder(self):
        self.assertTrue(any('Vertragsbeginn' in f for f in self._fehler(beginn='')))
        self.assertTrue(any('Kaltmiete' in f for f in self._fehler(kaltmiete='')))
        fehler = pruefe_schritt8_mietvertraege(
            self.STEP1_ZH, self.STEP5, {'vertraege': [{'einheit_nr': 'WE01'}]})
        self.assertTrue(any('Mieter wählen' in f for f in fehler))

    def test_negative_kaltmiete_und_zu_viele_nachkommastellen(self):
        self.assertTrue(any('negativ' in f for f in self._fehler(kaltmiete='-1')))
        self.assertTrue(any('Nachkommastellen' in f for f in self._fehler(kaltmiete='1.234')))
        self.assertTrue(any('keine gültige Zahl' in f for f in self._fehler(kaution='abc')))

    def test_datumslogik(self):
        self.assertTrue(any('Vertragsende darf nicht vor' in f for f in self._fehler(ende='2025-12-31')))
        self.assertTrue(any('Kündigungsverzichts darf nicht vor' in f
                            for f in self._fehler(kuendigungsverzicht_bis='2025-12-31')))
        self.assertEqual(self._fehler(kuendigungsverzicht_bis='2026-01-01', ende='2026-01-01'), [])
        self.assertTrue(any('kein gültiges Datum' in f for f in self._fehler(beginn='01.01.2026')))

    def test_staffeln(self):
        self.assertTrue(any('nach dem Vertragsbeginn' in f for f in self._fehler(
            staffeln=[{'gueltig_ab': '2026-01-01', 'kaltmiete': '600'}])))
        self.assertTrue(any('mehrfach vergeben' in f for f in self._fehler(
            staffeln=[{'gueltig_ab': '2027-01-01', 'kaltmiete': '600'},
                      {'gueltig_ab': '2027-01-01', 'kaltmiete': '700'}])))
        self.assertTrue(any('negativ' in f for f in self._fehler(
            staffeln=[{'gueltig_ab': '2027-01-01', 'kaltmiete': '-5'}])))
        self.assertEqual(self._fehler(
            staffeln=[{'gueltig_ab': '2027-01-01', 'kaltmiete': '0'}]), [])

    def test_option_muss_bool_sein_und_satz_bereich(self):
        self.assertTrue(any('ja oder nein' in f for f in self._fehler(umsatzsteuer_option='ja')))
        self.assertTrue(any('USt-Satz' in f for f in self._fehler(umsatzsteuer_option=True, ust_satz='101')))
        self.assertEqual(self._fehler(umsatzsteuer_option=True, ust_satz='7.00'), [])

    def test_unbekannter_objekttyp_wird_nicht_geprueft(self):
        self.assertEqual(
            ObjektAnlageValidator().validate_step(8, {'vertraege': [{'kaltmiete': 'x'}]}, {}), [])
        self.assertEqual(ObjektAnlageValidator().validate_step(8, {'vertraege': [{'kaltmiete': 'x'}]}), [])

    def test_weg_ohne_mietvertragsfelder_ist_gueltig(self):
        alt = {'einheit_nr': 'WE01', 'person_id': 'x', 'beginn': '2026-01-01', 'hausgeld_eintraege': []}
        self.assertEqual(pruefe_schritt8_mietvertraege({'objekt_typ': 'WEG'}, {}, {'vertraege': [alt]}), [])
