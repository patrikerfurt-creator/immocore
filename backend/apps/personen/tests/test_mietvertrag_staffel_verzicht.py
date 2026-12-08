"""Nachtrag 1D (Spec 4.1a): Staffelmiete und Kuendigungsverzicht am Mietvertrag (Backend)."""
from datetime import date
from decimal import Decimal

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase
from rest_framework.test import APIClient

from apps.objekte.models import Einheit, Objekt
from apps.personen.admin import MietvertragAdmin
from apps.personen.models import Mietstaffel, Mietvertrag, Person
from apps.personen.services.mietvertrag_warnungen import (
    datum_plus_jahre, mietvertrag_vertragswarnungen,
)

URL = '/api/v1/mietvertraege/'
WARN_URL = '/api/v1/mietvertraege/warnungen/'


def _objekt(nr, typ='ZH', **kw):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ,
        strasse='Teststr. 1', plz='60000', ort='Teststadt',
        verwaltung_seit=date(2020, 1, 1), **kw,
    )


def _einheit(objekt, nr='1', typ='Gewerbe'):
    return Einheit.objects.create(objekt=objekt, einheit_nr=nr, einheit_typ=typ, lage='EG')


def _mieter(name='Mieter'):
    return Person.objects.create(person_typ='200', nachname=name)


def _vertrag(einheit, **kw):
    daten = dict(einheit=einheit, mieter=_mieter(), beginn=date(2024, 1, 1), kaltmiete=Decimal('500.00'))
    daten.update(kw)
    return Mietvertrag.objects.create(**daten)


class ModellTest(TestCase):

    def setUp(self):
        self.objekt = _objekt('SV001')
        self.mv = _vertrag(_einheit(self.objekt))

    def test_verzicht_vor_beginn_verletzt_constraint(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            _vertrag(_einheit(self.objekt, '2'), kuendigungsverzicht_bis=date(2023, 12, 31))

    def test_verzicht_am_beginn_und_leer_ok(self):
        _vertrag(_einheit(self.objekt, '2'), kuendigungsverzicht_bis=date(2024, 1, 1))
        _vertrag(_einheit(self.objekt, '3'), kuendigungsverzicht_bis=None)

    def test_clean_verzicht_vor_beginn(self):
        from django.core.exceptions import ValidationError
        self.mv.kuendigungsverzicht_bis = date(2023, 1, 1)
        with self.assertRaises(ValidationError) as ctx:
            self.mv.clean()
        self.assertIn('kuendigungsverzicht_bis', ctx.exception.message_dict)

    def test_staffel_negative_kaltmiete_verletzt_constraint(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Mietstaffel.objects.create(
                mietvertrag=self.mv, gueltig_ab=date(2025, 1, 1), kaltmiete=Decimal('-1'),
            )

    def test_staffel_nullmiete_ok(self):
        Mietstaffel.objects.create(mietvertrag=self.mv, gueltig_ab=date(2025, 1, 1), kaltmiete=0)

    def test_staffel_eindeutig_je_vertrag_und_datum(self):
        Mietstaffel.objects.create(mietvertrag=self.mv, gueltig_ab=date(2025, 1, 1), kaltmiete=600)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Mietstaffel.objects.create(
                mietvertrag=self.mv, gueltig_ab=date(2025, 1, 1), kaltmiete=700,
            )

    def test_staffel_ordering_str_und_cascade(self):
        spaet = Mietstaffel.objects.create(mietvertrag=self.mv, gueltig_ab=date(2026, 1, 1), kaltmiete=700)
        frueh = Mietstaffel.objects.create(mietvertrag=self.mv, gueltig_ab=date(2025, 1, 1), kaltmiete=600)
        self.assertEqual(list(self.mv.staffeln.all()), [frueh, spaet])
        self.assertIn('600', str(frueh))
        self.mv.delete()
        self.assertEqual(Mietstaffel.objects.count(), 0)

    def test_kaltmiete_am(self):
        Mietstaffel.objects.create(mietvertrag=self.mv, gueltig_ab=date(2025, 1, 1), kaltmiete=Decimal('600'))
        Mietstaffel.objects.create(mietvertrag=self.mv, gueltig_ab=date(2026, 1, 1), kaltmiete=Decimal('700'))
        # vor Beginn -> Anfangsmiete
        self.assertEqual(self.mv.kaltmiete_am(date(2023, 6, 1)), Decimal('500.00'))
        # ab Beginn bis zur ersten Stufe
        self.assertEqual(self.mv.kaltmiete_am(date(2024, 1, 1)), Decimal('500.00'))
        self.assertEqual(self.mv.kaltmiete_am(date(2024, 12, 31)), Decimal('500.00'))
        # Stufenbeginn gilt bereits
        self.assertEqual(self.mv.kaltmiete_am(date(2025, 1, 1)), Decimal('600'))
        self.assertEqual(self.mv.kaltmiete_am(date(2025, 12, 31)), Decimal('600'))
        # nach der letzten Stufe
        self.assertEqual(self.mv.kaltmiete_am(date(2026, 1, 1)), Decimal('700'))
        self.assertEqual(self.mv.kaltmiete_am(date(2040, 1, 1)), Decimal('700'))

    def test_kaltmiete_am_ohne_staffeln(self):
        self.assertEqual(self.mv.kaltmiete_am(date(2030, 1, 1)), Decimal('500.00'))

    def test_konsistenz_warnungen_enthaelt_vertragswarnungen_und_einheitswarnung(self):
        objekt = _objekt('SV002', umsatzsteuer_pflichtig=True)
        mv = _vertrag(
            _einheit(objekt, typ='Wohnung'), umsatzsteuer_option=True,
            kuendigungsverzicht_bis=date(2030, 1, 1),
        )
        warnungen = mv.konsistenz_warnungen()
        self.assertTrue(any('Wohnung' in w for w in warnungen))
        self.assertTrue(any('Kündigungsverzicht' in w for w in warnungen))

    def test_konsistenz_warnungen_nutzt_staffeln_aus_db(self):
        Mietstaffel.objects.create(mietvertrag=self.mv, gueltig_ab=date(2024, 6, 1), kaltmiete=600)
        warnungen = Mietvertrag.objects.get(pk=self.mv.pk).konsistenz_warnungen()
        self.assertEqual(len(warnungen), 1)
        self.assertIn('12 Monate', warnungen[0])

    def test_ungespeicherte_instanz_ohne_staffeln_kein_fehler(self):
        mv = Mietvertrag(
            einheit=self.mv.einheit, mieter=self.mv.mieter,
            beginn=date(2024, 1, 1), kaltmiete=100,
            kuendigungsverzicht_bis=date(2030, 1, 1),
        )
        self.assertEqual(len(mv.konsistenz_warnungen()), 1)


class WarnungenFunktionTest(TestCase):
    B = date(2024, 1, 1)

    def _w(self, **kw):
        args = dict(
            beginn=self.B, ende=None, vertragsabschluss=None,
            kuendigungsverzicht_bis=None, kaltmiete=Decimal('500'), staffeln=[],
        )
        args.update(kw)
        return mietvertrag_vertragswarnungen(**args)

    def test_ohne_angaben_keine_warnung(self):
        self.assertEqual(self._w(), [])

    # (a) Kuendigungsverzicht
    def test_verzicht_genau_4_jahre_keine_warnung(self):
        self.assertEqual(self._w(kuendigungsverzicht_bis=date(2028, 1, 1)), [])

    def test_verzicht_4_jahre_plus_1_tag_warnt(self):
        w = self._w(kuendigungsverzicht_bis=date(2028, 1, 2))
        self.assertEqual(len(w), 1)
        self.assertIn('Kündigungsverzicht überschreitet 4 Jahre', w[0])
        self.assertIn('bitte rechtlich prüfen', w[0])

    def test_verzicht_fristbeginn_ist_vertragsabschluss(self):
        # Abschluss frueher als Beginn: Frist laeuft ab Abschluss
        self.assertEqual(
            self._w(vertragsabschluss=date(2023, 6, 1), kuendigungsverzicht_bis=date(2027, 6, 1)), [],
        )
        self.assertEqual(
            len(self._w(vertragsabschluss=date(2023, 6, 1), kuendigungsverzicht_bis=date(2027, 6, 2))), 1,
        )

    def test_verzicht_fristbeginn_fallback_auf_beginn(self):
        # Ohne Abschluss zaehlt der Beginn: 2028-01-02 ueberschreitet
        self.assertEqual(len(self._w(kuendigungsverzicht_bis=date(2028, 1, 2))), 1)
        # Mit spaeterem Abschluss waere dasselbe Datum noch zulaessig
        self.assertEqual(
            self._w(vertragsabschluss=date(2024, 3, 1), kuendigungsverzicht_bis=date(2028, 1, 2)), [],
        )

    def test_verzicht_schaltjahr_29_februar(self):
        # 29.02.2024 + 4 Jahre = 29.02.2028 (Schaltjahr)
        beginn = date(2024, 2, 29)
        self.assertEqual(self._w(beginn=beginn, kuendigungsverzicht_bis=date(2028, 2, 29)), [])
        self.assertEqual(len(self._w(beginn=beginn, kuendigungsverzicht_bis=date(2028, 3, 1))), 1)

    def test_datum_plus_jahre_29_februar_ohne_schaltjahr(self):
        self.assertEqual(datum_plus_jahre(date(2096, 2, 29), 4), date(2100, 2, 28))
        self.assertEqual(datum_plus_jahre(date(2024, 2, 29), 4), date(2028, 2, 29))
        self.assertEqual(datum_plus_jahre(date(2024, 2, 29), 1), date(2025, 2, 28))

    # (b) Abstand
    def test_abstand_unter_12_monate_beginn_zur_ersten_stufe(self):
        w = self._w(staffeln=[(date(2024, 12, 31), Decimal('600'))])
        self.assertEqual(len(w), 1)
        self.assertIn('12 Monate', w[0])
        self.assertIn('§ 557a', w[0])

    def test_abstand_genau_12_monate_keine_warnung(self):
        self.assertEqual(self._w(staffeln=[(date(2025, 1, 1), Decimal('600'))]), [])

    def test_abstand_zwischen_zwei_stufen(self):
        w = self._w(staffeln=[
            (date(2025, 1, 1), Decimal('600')), (date(2025, 12, 1), Decimal('700')),
        ])
        self.assertEqual(len(w), 1)
        self.assertIn('01.01.2025', w[0])
        self.assertIn('01.12.2025', w[0])

    def test_abstand_zwischen_zwei_stufen_genau_12_monate_ok(self):
        self.assertEqual(self._w(staffeln=[
            (date(2025, 1, 1), Decimal('600')), (date(2026, 1, 1), Decimal('700')),
        ]), [])

    def test_stufen_werden_sortiert_verarbeitet(self):
        self.assertEqual(self._w(staffeln=[
            (date(2026, 1, 1), Decimal('700')), (date(2025, 1, 1), Decimal('600')),
        ]), [])

    # (c) nicht hoeher
    def test_stufe_nicht_hoeher_als_anfangsmiete(self):
        w = self._w(staffeln=[(date(2025, 1, 1), Decimal('500'))])
        self.assertEqual(len(w), 1)
        self.assertIn('nicht höher', w[0])

    def test_stufe_nicht_hoeher_als_vorstufe(self):
        w = self._w(staffeln=[
            (date(2025, 1, 1), Decimal('600')), (date(2026, 1, 1), Decimal('550')),
        ])
        self.assertEqual(len(w), 1)
        self.assertIn('nicht höher', w[0])
        self.assertIn('01.01.2026', w[0])

    def test_stufe_hoeher_keine_warnung(self):
        self.assertEqual(self._w(staffeln=[(date(2025, 1, 1), Decimal('500.01'))]), [])

    def test_ohne_anfangsmiete_wird_erste_stufe_nicht_verglichen(self):
        self.assertEqual(self._w(kaltmiete=None, staffeln=[(date(2025, 1, 1), Decimal('1'))]), [])

    # (d) nach Ende
    def test_stufe_nach_ende_warnt(self):
        w = self._w(ende=date(2025, 6, 30), staffeln=[(date(2026, 1, 1), Decimal('600'))])
        self.assertEqual(len(w), 1)
        self.assertIn('nach dem Vertragsende', w[0])

    def test_stufe_am_ende_oder_ohne_ende_keine_warnung(self):
        self.assertEqual(
            self._w(ende=date(2025, 1, 1), staffeln=[(date(2025, 1, 1), Decimal('600'))]), [],
        )
        self.assertEqual(self._w(ende=None, staffeln=[(date(2030, 1, 1), Decimal('600'))]), [])

    def test_mehrere_regeln_gleichzeitig(self):
        w = self._w(
            ende=date(2024, 6, 1), kuendigungsverzicht_bis=date(2030, 1, 1),
            staffeln=[(date(2024, 7, 1), Decimal('400'))],
        )
        self.assertEqual(len(w), 4)


class SerializerApiTest(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user('sv-api', password='x'))
        self.objekt = _objekt('SA001')
        self.einheit = _einheit(self.objekt)
        self.mieter = _mieter()

    def _daten(self, **kw):
        daten = {
            'einheit': str(self.einheit.id), 'mieter': str(self.mieter.id),
            'beginn': '2024-01-01', 'kaltmiete': '500.00',
        }
        daten.update(kw)
        return daten

    def _post(self, **kw):
        return self.client.post(URL, self._daten(**kw), format='json')

    def test_anlegen_mit_staffeln_und_verzicht(self):
        resp = self._post(
            vertragsabschluss='2023-12-01', kuendigungsverzicht_bis='2027-12-01',
            staffeln=[
                {'gueltig_ab': '2026-01-01', 'kaltmiete': '700.00'},
                {'gueltig_ab': '2025-01-01', 'kaltmiete': '600.00'},
            ],
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data['vertragsabschluss'], '2023-12-01')
        self.assertEqual(resp.data['kuendigungsverzicht_bis'], '2027-12-01')
        self.assertEqual(
            [(s['gueltig_ab'], s['kaltmiete']) for s in resp.data['staffeln']],
            [('2025-01-01', '600.00'), ('2026-01-01', '700.00')],
        )
        self.assertTrue(all(s['id'] for s in resp.data['staffeln']))
        self.assertEqual(resp.data['warnungen'], [])
        self.assertEqual(Mietstaffel.objects.filter(mietvertrag_id=resp.data['id']).count(), 2)

    def test_anlegen_ohne_staffeln_liefert_leere_liste(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data['staffeln'], [])
        self.assertIsNone(resp.data['kuendigungsverzicht_bis'])

    def test_warnungen_in_antwort_bei_anlage(self):
        resp = self._post(
            kuendigungsverzicht_bis='2030-01-01',
            staffeln=[{'gueltig_ab': '2024-06-01', 'kaltmiete': '400.00'}],
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        texte = ' | '.join(resp.data['warnungen'])
        self.assertIn('Kündigungsverzicht', texte)
        self.assertIn('12 Monate', texte)
        self.assertIn('nicht höher', texte)

    def test_aendern_ersetzt_staffeln(self):
        resp = self._post(staffeln=[
            {'gueltig_ab': '2025-01-01', 'kaltmiete': '600.00'},
            {'gueltig_ab': '2026-01-01', 'kaltmiete': '700.00'},
        ])
        mv_id = resp.data['id']
        alte_ids = {s['id'] for s in resp.data['staffeln']}
        resp = self.client.patch(
            f'{URL}{mv_id}/',
            {'staffeln': [{'gueltig_ab': '2027-01-01', 'kaltmiete': '800.00'}]},
            format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(
            [(s['gueltig_ab'], s['kaltmiete']) for s in resp.data['staffeln']],
            [('2027-01-01', '800.00')],
        )
        neue_ids = {str(i) for i in Mietstaffel.objects.values_list('id', flat=True)}
        self.assertFalse(alte_ids & neue_ids)
        self.assertEqual(Mietstaffel.objects.filter(mietvertrag_id=mv_id).count(), 1)
        # GET zeigt ebenfalls den neuen Stand (Prefetch)
        get = self.client.get(f'{URL}{mv_id}/')
        self.assertEqual(len(get.data['staffeln']), 1)

    def test_aendern_ohne_staffeln_im_payload_laesst_staffeln_unberuehrt(self):
        resp = self._post(staffeln=[{'gueltig_ab': '2025-01-01', 'kaltmiete': '600.00'}])
        mv_id = resp.data['id']
        resp = self.client.patch(f'{URL}{mv_id}/', {'kaltmiete': '510.00'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data['staffeln']), 1)
        self.assertEqual(Mietstaffel.objects.filter(mietvertrag_id=mv_id).count(), 1)

    def test_aendern_mit_leerer_liste_loescht_staffeln(self):
        resp = self._post(staffeln=[{'gueltig_ab': '2025-01-01', 'kaltmiete': '600.00'}])
        mv_id = resp.data['id']
        resp = self.client.patch(f'{URL}{mv_id}/', {'staffeln': []}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data['staffeln'], [])
        self.assertEqual(Mietstaffel.objects.filter(mietvertrag_id=mv_id).count(), 0)

    def test_fehler_stufe_am_oder_vor_beginn(self):
        for datum in ('2024-01-01', '2023-12-31'):
            resp = self._post(staffeln=[{'gueltig_ab': datum, 'kaltmiete': '600.00'}])
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn('staffeln', resp.data)
        self.assertEqual(Mietvertrag.objects.count(), 0)

    def test_fehler_doppeltes_datum(self):
        resp = self._post(staffeln=[
            {'gueltig_ab': '2025-01-01', 'kaltmiete': '600.00'},
            {'gueltig_ab': '2025-01-01', 'kaltmiete': '650.00'},
        ])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('mehrfach', str(resp.data['staffeln']))
        self.assertEqual(Mietvertrag.objects.count(), 0)

    def test_fehler_negative_kaltmiete_der_stufe(self):
        resp = self._post(staffeln=[{'gueltig_ab': '2025-01-01', 'kaltmiete': '-1.00'}])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('staffeln', resp.data)

    def test_fehler_verzicht_vor_beginn(self):
        resp = self._post(kuendigungsverzicht_bis='2023-12-31')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('kuendigungsverzicht_bis', resp.data)

    def test_fehler_beginn_aendern_hinter_bestehende_stufe(self):
        resp = self._post(staffeln=[{'gueltig_ab': '2025-01-01', 'kaltmiete': '600.00'}])
        mv_id = resp.data['id']
        resp = self.client.patch(f'{URL}{mv_id}/', {'beginn': '2025-06-01'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('staffeln', resp.data)

    def test_fehlgeschlagene_aenderung_laesst_staffeln_unberuehrt(self):
        resp = self._post(staffeln=[{'gueltig_ab': '2025-01-01', 'kaltmiete': '600.00'}])
        mv_id = resp.data['id']
        resp = self.client.patch(
            f'{URL}{mv_id}/',
            {'staffeln': [{'gueltig_ab': '2023-01-01', 'kaltmiete': '1.00'}]}, format='json',
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(
            list(Mietstaffel.objects.filter(mietvertrag_id=mv_id).values_list('kaltmiete', flat=True)),
            [Decimal('600.00')],
        )

    def test_liste_enthaelt_staffeln(self):
        self._post(staffeln=[{'gueltig_ab': '2025-01-01', 'kaltmiete': '600.00'}])
        resp = self.client.get(URL)
        daten = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(daten[0]['staffeln']), 1)


class WarnungenEndpunktTest(TestCase):

    def setUp(self):
        self.client = APIClient()

    def _auth(self):
        self.client.force_authenticate(get_user_model().objects.create_user('sv-warn', password='x'))

    def test_ohne_anmeldung_abgelehnt(self):
        resp = self.client.post(WARN_URL, {'beginn': '2024-01-01'}, format='json')
        self.assertIn(resp.status_code, (401, 403))

    def test_nur_post(self):
        self._auth()
        self.assertEqual(self.client.get(WARN_URL).status_code, 405)

    def test_minimal_payload_keine_warnungen(self):
        self._auth()
        resp = self.client.post(WARN_URL, {'beginn': '2024-01-01'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json(), {'warnungen': []})

    def test_alle_warnungen(self):
        self._auth()
        resp = self.client.post(WARN_URL, {
            'beginn': '2024-01-01', 'ende': '2024-06-01', 'vertragsabschluss': None,
            'kuendigungsverzicht_bis': '2030-01-01', 'kaltmiete': '500.00',
            'staffeln': [{'gueltig_ab': '2024-07-01', 'kaltmiete': '400.00'}],
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.json()['warnungen']), 4)

    def test_schreibt_nichts_in_die_db(self):
        self._auth()
        self.client.post(WARN_URL, {
            'beginn': '2024-01-01', 'kaltmiete': '500.00',
            'staffeln': [{'gueltig_ab': '2025-01-01', 'kaltmiete': '600.00'}],
        }, format='json')
        self.assertEqual(Mietvertrag.objects.count(), 0)
        self.assertEqual(Mietstaffel.objects.count(), 0)

    def test_ungueltige_eingaben_400(self):
        self._auth()
        faelle = [
            ({}, 'beginn'),
            ({'beginn': 'kein-datum'}, 'beginn'),
            ({'beginn': '2024-01-01', 'kaltmiete': '-5'}, 'kaltmiete'),
            ({'beginn': '2024-01-01', 'staffeln': [{'gueltig_ab': '2025-01-01'}]}, 'staffeln'),
            ({'beginn': '2024-01-01', 'staffeln': [{'gueltig_ab': 'x', 'kaltmiete': '1'}]}, 'staffeln'),
            ({'beginn': '2024-01-01', 'staffeln': 'nein'}, 'staffeln'),
        ]
        for payload, feld in faelle:
            resp = self.client.post(WARN_URL, payload, format='json')
            self.assertEqual(resp.status_code, 400, (payload, resp.content))
            self.assertIn(feld, resp.json())


class AdminTest(TestCase):

    def test_inline_registriert(self):
        modell_admin = MietvertragAdmin(Mietvertrag, admin.site)
        self.assertEqual(
            [i.model for i in modell_admin.inlines],
            [Mietstaffel],
        )

    def test_save_related_warnt_mit_neuem_staffelstand_ohne_duplikate(self):
        user = get_user_model().objects.create_superuser('sv-admin', 'a@example.org', 'x')
        mv = _vertrag(_einheit(_objekt('SV900')), kuendigungsverzicht_bis=date(2030, 1, 1))
        request = RequestFactory().post('/admin/')
        request.user = user
        request.session = {}
        request._messages = FallbackStorage(request)
        modell_admin = MietvertragAdmin(Mietvertrag, admin.site)
        modell_admin.save_model(request, mv, form=None, change=True)
        Mietstaffel.objects.create(mietvertrag=mv, gueltig_ab=date(2024, 6, 1), kaltmiete=400)

        class _Form:
            instance = mv
            def save_m2m(self):
                pass
        modell_admin.save_related(request, _Form(), [], True)
        meldungen = [str(m) for m in request._messages]
        self.assertEqual(sum('Kündigungsverzicht' in m for m in meldungen), 1)
        self.assertTrue(any('12 Monate' in m for m in meldungen))
