"""Stufe 4d-4: REST des Miet-Mahnlaufs und WEG-Gegenprobe (T-R3, T24).

Routen (Praefix /api/v1/):
  POST mahnlaeufe/simulieren/      {objekt, stichtag?}   ZH/SEV -> Miet-Mahnlauf, sonst WEG wie bisher
  POST mahnlaeufe/<id>/freigeben/  {abgewaehlte_personenkonto_ids?, abgewaehlte_posten_ids?}   (quelle miete)
  POST mahnlaeufe/<id>/ausfuehren/                       quelle miete -> miet_mahnwesen.fuehre_aus
  POST mahnlaeufe/<id>/verwerfen/  {grund?}
  POST mahnungen/<id>/stornieren/  {grund}
Fehlerform: HTTP 400 {"error": Text}.
"""
from datetime import date
from decimal import Decimal

from django.test import override_settings
from rest_framework.test import APIClient, APITestCase

from apps.buchhaltung.models import (
    Basiszinssatz, Buchung, MahnEinstellung, Mahnlauf, Mahnung, MahnungMietPosten, MietSollstellung, OffenerPosten,
)
from apps.buchhaltung.services import mahnwesen, miet_mahnwesen
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import JUNI, MAHNDATUM, NfSollBasis
from apps.buchhaltung.tests.test_miet_mahnlauf import MlMixin
from apps.korrespondenz.tests import fixtures

LAEUFE = '/api/v1/mahnlaeufe/'
MAHNUNGEN = '/api/v1/mahnungen/'
STICHTAG = '2027-06-14'


class ApiBasis(MlMixin, NfSollBasis):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.sollstellung(JUNI)

    def simuliere(self, **extra):
        return self.client.post(f'{LAEUFE}simulieren/', {'objekt': str(self.objekt.pk), 'stichtag': STICHTAG, **extra},
                                format='json')

    def freigeben(self, lauf_id, **body):
        return self.client.post(f'{LAEUFE}{lauf_id}/freigeben/', body, format='json')

    def ausfuehren(self, lauf_id):
        return self.client.post(f'{LAEUFE}{lauf_id}/ausfuehren/', {}, format='json')

    def lauf_ausgefuehrt(self):
        lauf_id = self.simuliere().json()['lauf_id']
        self.freigeben(lauf_id)
        self.assertEqual(self.ausfuehren(lauf_id).status_code, 200)
        return lauf_id


class SimulierenApiTest(ApiBasis):

    def test_simulieren_miete_legt_lauf_an_und_liefert_weg_format_plus_detail(self):
        resp = self.simuliere()
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['quelle'], d['status'], d['stichtag'], d['anzahl']), ('miete', 'simulation', STICHTAG, 1))
        self.assertEqual((d['gesamt_gebuehren'], d['gesamt_zinsen']), (2.5, 4.02))
        self.assertEqual(d['mahnungen'][0]['mahnstufe'], 1)
        self.assertEqual(d['mahnungen'][0]['zahlungsfrist_tage'], 14)
        (v,) = d['vertraege']
        self.assertEqual((v['gebuehr'], v['zinsen'], v['op_summe'], v['gesamtforderung'], v['aufschlag']),
                         ('2.50', '4.02', '1428.00', '1434.52', '9.00'))
        self.assertEqual(v['posten'][0]['bezeichnung'], 'Miete 06/2027')
        lauf = Mahnlauf.objects.get(pk=d['lauf_id'])
        self.assertEqual((lauf.quelle, lauf.status, lauf.stichtag), ('miete', 'simulation', date(2027, 6, 14)))
        self.assertEqual(Mahnung.objects.count(), 0)

    def test_simulieren_ohne_stichtag_nimmt_heute(self):
        resp = self.client.post(f'{LAEUFE}simulieren/', {'objekt': str(self.objekt.pk)}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['stichtag'], '2027-12-15')       # _heute() der Testbasis

    def test_fehler_sind_400_mit_error(self):
        for stichtag, text in (('kein-datum', 'Invalid isoformat'), ('2028-06-01', 'Zukunft')):
            resp = self.simuliere(stichtag=stichtag)
            self.assertEqual(resp.status_code, 400)
            self.assertIn(text, resp.json()['error'])
        self.assertEqual(Mahnlauf.objects.count(), 0)

    def test_zweiter_offener_lauf_400(self):
        self.assertEqual(self.simuliere().status_code, 200)
        resp = self.simuliere()
        self.assertEqual(resp.status_code, 400)
        self.assertIn('bereits ein offener Mahnlauf', resp.json()['error'])

    def test_ohne_mahn_einstellung_400(self):
        self.konfig.delete()
        resp = self.simuliere()
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Mahn-Konfiguration', resp.json()['error'])

    def test_t24_gate_aus_400_mit_text(self):
        with override_settings(MIET_MAHNWESEN_AKTIV=False):
            resp = self.simuliere()
        self.assertEqual(resp.status_code, 400)
        self.assertIn('noch nicht freigeschaltet', resp.json()['error'])
        self.assertEqual(Mahnlauf.objects.count(), 0)

    def test_gate_aus_blockiert_auch_freigabe_und_ausfuehrung(self):
        lauf_id = self.simuliere().json()['lauf_id']
        with override_settings(MIET_MAHNWESEN_AKTIV=False):
            self.assertEqual(self.freigeben(lauf_id).status_code, 400)
            self.assertEqual(self.ausfuehren(lauf_id).status_code, 400)

    def test_unauthentifiziert_abgelehnt(self):
        resp = APIClient().post(f'{LAEUFE}simulieren/', {'objekt': str(self.objekt.pk)}, format='json')
        self.assertIn(resp.status_code, (401, 403))


class FreigabeAusfuehrungApiTest(ApiBasis):

    def test_freigeben_ausfuehren_ende_zu_ende(self):
        lauf_id = self.simuliere().json()['lauf_id']
        resp = self.freigeben(lauf_id)
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['status'], d['freigabe_user'], d['quelle']), ('freigegeben', self.user.id, 'miete'))
        self.assertEqual(d['abwahl']['posten'], [])
        resp = self.ausfuehren(lauf_id)
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual((d['ok'], d['uebersprungen'], d['fehler'], d['abgewaehlt']), (1, 0, 0, 0))
        self.assertEqual(d['protokoll'][0]['status'], 'gemahnt')
        m = Mahnung.objects.get()
        self.assertEqual((m.mahnstufe, m.gebuehr, m.zinsen), (1, D('2.50'), D('4.02')))

    def test_abwahl_per_api(self):
        lauf_id = self.simuliere().json()['lauf_id']
        pk_id = str(self.mv.personenkonto.id)
        resp = self.freigeben(lauf_id, abgewaehlte_personenkonto_ids=[pk_id])
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['anzahl'], 0)
        d = self.ausfuehren(lauf_id).json()
        self.assertEqual((d['ok'], d['abgewaehlt']), (0, 1))

    def test_ausfuehren_aus_simulation_400(self):
        lauf_id = self.simuliere().json()['lauf_id']
        resp = self.ausfuehren(lauf_id)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('nur freigegebene Läufe', resp.json()['error'])
        self.assertEqual(Mahnung.objects.count(), 0)

    def test_doppelt_ausfuehren_400(self):
        lauf_id = self.lauf_ausgefuehrt()
        resp = self.ausfuehren(lauf_id)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('bereits ausgeführt', resp.json()['error'])
        self.assertEqual(Mahnung.objects.count(), 1)

    def test_freigeben_zweimal_oder_ungueltige_ids_400(self):
        lauf_id = self.simuliere().json()['lauf_id']
        self.assertEqual(self.freigeben(lauf_id, abgewaehlte_posten_ids=['x']).status_code, 400)
        self.assertEqual(self.freigeben(lauf_id).status_code, 200)
        resp = self.freigeben(lauf_id)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Nur Simulationen', resp.json()['error'])

    def test_verwerfen(self):
        lauf_id = self.simuliere().json()['lauf_id']
        resp = self.client.post(f'{LAEUFE}{lauf_id}/verwerfen/', {'grund': 'Zahlung erwartet'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['status'], 'verworfen')
        self.assertEqual(self.ausfuehren(lauf_id).status_code, 400)
        self.assertEqual(self.simuliere().status_code, 200)             # Konto wieder frei
        resp = self.client.post(f'{LAEUFE}{lauf_id}/verwerfen/', {}, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_quelle_stichtag_vorschlag_nicht_per_api_schreibbar(self):
        resp = self.client.post(LAEUFE, {
            'objekt': str(self.objekt.pk), 'quelle': 'miete', 'stichtag': STICHTAG, 'vorschlag': {'x': 1},
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        lauf = Mahnlauf.objects.get(pk=resp.json()['id'])
        self.assertEqual((lauf.quelle, lauf.stichtag, lauf.vorschlag), ('weg', None, {}))

    def test_lauf_liste_filter_quelle(self):
        self.simuliere()
        Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.user)
        daten = self.client.get(LAEUFE, {'quelle': 'miete'}).json()
        daten = daten['results'] if isinstance(daten, dict) else daten
        self.assertEqual([x['quelle'] for x in daten], ['miete'])


class MahnungStornoApiTest(ApiBasis):

    def test_mahnung_felder_und_storno(self):
        self.lauf_ausgefuehrt()
        m = Mahnung.objects.get()
        liste = self.client.get(MAHNUNGEN, {'lauf': str(m.lauf_id)}).json()
        eintraege = liste['results'] if isinstance(liste, dict) else liste
        self.assertEqual((eintraege[0]['mahndatum'], eintraege[0]['zins_aufschlag'], eintraege[0]['storniert_am']),
                         (STICHTAG, '9.00', None))
        resp = self.client.post(f'{MAHNUNGEN}{m.pk}/stornieren/', {'grund': 'Irrtum'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNotNone(resp.json()['storniert_am'])
        self.assertEqual(resp.json()['storniert_grund'], 'Irrtum')
        self.assertFalse(MietSollstellung.objects.filter(typ__in=['mahngebuehr', 'verzugszinsen'],
                                                         storniert_am__isnull=True).exists())
        self.assertEqual(MahnungMietPosten.objects.filter(storniert_am__isnull=True).count(), 0)

    def test_storno_fehler_400(self):
        self.lauf_ausgefuehrt()
        m = Mahnung.objects.get()
        resp = self.client.post(f'{MAHNUNGEN}{m.pk}/stornieren/', {}, format='json')
        self.assertEqual((resp.status_code, 'Grund' in resp.json()['error']), (400, True))
        self.zahle('2.50', date(2027, 6, 15))
        resp = self.client.post(f'{MAHNUNGEN}{m.pk}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Zuordnung', resp.json()['error'])
        m.refresh_from_db()
        self.assertIsNone(m.storniert_am)

    def test_storno_weg_mahnung_400(self):
        weg = Mahnung.objects.create(
            lauf=Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.user),
            personenkonto=self.mv.personenkonto, mahnstufe=1, offene_posten_summe=D('1.00'),
        )
        resp = self.client.post(f'{MAHNUNGEN}{weg.pk}/stornieren/', {'grund': 'x'}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('keine Miet-Mahnung', resp.json()['error'])


# ---------------------------------------------------------------------------
# T-R3: WEG-Gegenprobe
# ---------------------------------------------------------------------------

class WegGegenprobeApiTest(APITestCase):
    """WEG-Verhalten unveraendert (simulieren/freigeben/ausfuehren), Quelle weg als Default."""

    def setUp(self):
        self.s = fixtures.szenario(wechsel=False, mahnung=False, vorgang=False)
        self.objekt = self.s.objekt
        Basiszinssatz.objects.get_or_create(gueltig_ab=date(2020, 1, 1), defaults={'satz': Decimal('3.62')})
        MahnEinstellung.objects.create(objekt=self.objekt, mahngebuehr=Decimal('7.50'), anzahl_mahnstufen=2)
        buchung = Buchung.objects.create(objekt=self.objekt, betrag=Decimal('350.00'), buchungsdatum=date(2026, 8, 1),
                                         buchungstext='Hausgeld 08/2026')
        OffenerPosten.objects.create(
            buchung=buchung, personenkonto=self.s.konto, betrag_ursprung=Decimal('350.00'),
            betrag_offen=Decimal('350.00'), faellig_ab=date(2026, 8, 1),
        )
        self.client.force_authenticate(self.s.ersteller)

    def test_weg_simulieren_unveraendert_und_ohne_lauf(self):
        resp = self.client.post(f'{LAEUFE}simulieren/', {'objekt': str(self.objekt.pk)}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        d = resp.json()
        self.assertEqual(set(d), {'stichtag', 'anzahl', 'gesamt_gebuehren', 'gesamt_zinsen', 'mahnungen'})
        self.assertEqual((d['anzahl'], d['mahnungen'][0]['gebuehr']), (1, 7.5))
        self.assertEqual(Mahnlauf.objects.count(), 0)

    def test_weg_lauf_default_quelle_weg_und_ausfuehren_unveraendert(self):
        lauf = Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.s.ersteller)
        self.assertEqual((lauf.quelle, lauf.stichtag, lauf.vorschlag), ('weg', None, {}))
        resp = self.client.post(f'{LAEUFE}{lauf.pk}/ausfuehren/', {}, format='json')
        self.assertEqual((resp.status_code, resp.json()), (200, {'ok': 1}))
        m = Mahnung.objects.get()
        self.assertEqual((m.mahndatum, m.zins_aufschlag, m.storniert_am), (None, None, None))
        lauf.refresh_from_db()
        self.assertEqual((lauf.status, lauf.quelle, lauf.protokoll), ('ausgefuehrt', 'weg', []))
        resp = self.client.post(f'{LAEUFE}{lauf.pk}/ausfuehren/', {}, format='json')
        self.assertEqual(resp.status_code, 400)            # bisheriges Verhalten: Status ausgefuehrt

    def test_weg_freigeben_unveraendert(self):
        lauf = Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.s.ersteller)
        resp = self.client.post(f'{LAEUFE}{lauf.pk}/freigeben/', {}, format='json')
        self.assertEqual((resp.status_code, resp.json()['status']), (200, 'freigegeben'))
        resp = self.client.post(f'{LAEUFE}{lauf.pk}/freigeben/', {}, format='json')
        self.assertEqual((resp.status_code, resp.json()),
                         (200, {'error': 'Nur Simulationen können freigegeben werden'}))   # bestehendes Verhalten

    def test_weg_objekt_nicht_im_miet_lauf(self):
        from django.core.exceptions import ValidationError
        with override_settings(MIET_MAHNWESEN_AKTIV=True):
            with self.assertRaises(ValidationError):
                miet_mahnwesen.simuliere(self.objekt, date(2026, 12, 1), self.s.ersteller)
            with self.assertRaises(ValidationError):
                miet_mahnwesen.kandidaten(self.objekt, date(2026, 12, 1))

    def test_weg_service_unveraendert_eigentuemer_gemahnt(self):
        vorschau = mahnwesen.simuliere_mahnlauf(str(self.objekt.pk), date(2026, 12, 1))
        self.assertEqual((vorschau['anzahl'], vorschau['mahnungen'][0]['personenkonto_id']),
                         (1, str(self.s.konto.id)))


class MieterEigentuemerTrennungTest(MlMixin, NfSollBasis):

    def test_mieterkonto_taucht_im_weg_lauf_nicht_auf_und_eigentuemerkonto_nicht_im_miet_lauf(self):
        self.sollstellung(JUNI)
        # WEG-Lauf desselben Objekts: Mieterkonto mit ueberfaelliger Miete wird nicht gemahnt.
        vorschau = mahnwesen.simuliere_mahnlauf(str(self.objekt.pk), date(2027, 6, 14))
        self.assertEqual((vorschau['anzahl'], vorschau['mahnungen']), (0, []))
        # Miet-Lauf: nur Mieterkonten, auch wenn ein Eigentuemerkonto ueberfaellige Posten hat.
        from apps.konten.models import Personenkonto
        from apps.personen.models import EigentumsVerhaeltnis, Person
        person = Person.objects.create(person_typ='100', nachname='Eigentuemer')
        ev = EigentumsVerhaeltnis.objects.create(einheit=self.mv.einheit, person=person, beginn=date(2027, 1, 1))
        konto = Personenkonto.objects.get(vertrag=ev)
        buchung = Buchung.objects.create(objekt=self.objekt, betrag=D('350.00'), buchungsdatum=date(2027, 5, 1),
                                         buchungstext='Hausgeld')
        OffenerPosten.objects.create(buchung=buchung, personenkonto=konto, betrag_ursprung=D('350.00'),
                                     betrag_offen=D('350.00'), faellig_ab=date(2027, 5, 1))
        kandidaten = miet_mahnwesen.kandidaten(self.objekt, date(2027, 6, 14))
        self.assertEqual([k.personenkonto_id for k in kandidaten], [self.mv.personenkonto.id])
        lauf = self.simuliere(date(2027, 6, 14))
        self.assertNotIn(str(konto.id), [v['personenkonto_id'] for v in lauf.vorschlag['vertraege']])
