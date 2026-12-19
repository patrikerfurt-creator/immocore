"""Phase 6b-1: REST-Endpunkte der BK-Abrechnung (duenner Layer; Fachregeln sind in den Service-Tests)."""
import uuid
from datetime import date

from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, MietBKAbrechnung, MietBKKostenposition
from apps.buchhaltung.tests.bk_abrechnung_basis import AbrBasis, D

BASIS = '/api/v1'


class ApiBasis(AbrBasis):

    def liste_url(self, objekt=None):
        return f'{BASIS}/objekte/{(objekt or self.objekt).pk}/bk-abrechnungen/'

    def url(self, abr, zusatz=''):
        return f'{BASIS}/bk/abrechnungen/{abr.pk}/{zusatz}'

    def anlegen(self, **kw):
        return self.client.post(self.liste_url(), kw or {'zeitraum_von': '2027-01-01', 'zeitraum_bis': '2027-12-31'}, format='json')

    def position(self, abr, **kw):
        daten = dict(kostenart=self.art('hauswart').pk, bezeichnung='Hausmeister', betrag_netto='100.00', ust_beleg='19.00', schluessel='flaeche',
                     begruendung='Aus der WEG-Abrechnung', quelle='weg_abrechnung')
        daten.update(kw)
        return self.client.post(self.url(abr, 'kostenpositionen/'), daten, format='json')


class AnlegenApiTest(ApiBasis):

    def test_ohne_anmeldung_401(self):
        r = APIClient().get(f'{BASIS}/bk/abrechnungen/')
        self.assertIn(r.status_code, (401, 403))
        r = APIClient().post(self.liste_url(), {}, format='json')
        self.assertIn(r.status_code, (401, 403))

    def test_anlegen_201_mit_detail(self):
        r = self.anlegen()
        self.assertEqual(r.status_code, 201, r.data)
        d = r.data
        self.assertEqual((d['status'], d['version'], d['zeitraum_von'], d['zeitraum_bis'], d['aenderbar']), ('entwurf', 1, '2027-01-01', '2027-12-31', True))
        self.assertEqual(d['frist_bis'], '2028-12-31')
        for feld in ('kostenpositionen', 'nutzungsabschnitte', 'hindernisse', 'hinweise'):
            self.assertIn(feld, d)
        self.assertTrue(d['hindernisse'])
        self.assertEqual(MietBKAbrechnung.objects.count(), 1)

    def test_anlegen_nur_mit_wirtschaftsjahr(self):
        r = self.anlegen(wirtschaftsjahr=str(self.wj.pk))
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual((r.data['zeitraum_von'], r.data['zeitraum_bis']), ('2027-01-01', '2027-12-31'))

    def test_zweite_aktive_abrechnung_409(self):
        self.assertEqual(self.anlegen().status_code, 201)
        r = self.anlegen()
        self.assertEqual(r.status_code, 409)
        self.assertIn('error', r.data)
        self.assertEqual(MietBKAbrechnung.objects.count(), 1)

    def test_ueberlappender_zeitraum_409_angrenzender_201(self):
        self.anlegen(zeitraum_von='2027-01-01', zeitraum_bis='2027-06-30')
        self.assertEqual(self.anlegen(zeitraum_von='2027-06-01', zeitraum_bis='2027-12-31').status_code, 409)
        self.assertEqual(self.anlegen(zeitraum_von='2027-07-01', zeitraum_bis='2027-12-31').status_code, 201)

    def test_ungueltige_eingaben_400(self):
        for daten in (
            {}, {'zeitraum_von': '2027-06-01', 'zeitraum_bis': '2027-01-01'}, {'zeitraum_von': '2027-01-01', 'zeitraum_bis': '2028-02-01'},
            {'zeitraum_von': '2028-01-01', 'zeitraum_bis': '2028-12-31'}, {'zeitraum_von': 'kein-datum', 'zeitraum_bis': '2027-12-31'},
        ):
            r = self.client.post(self.liste_url(), daten, format='json')
            self.assertEqual(r.status_code, 400, daten)
        self.assertEqual(MietBKAbrechnung.objects.count(), 0)

    def test_weg_objekt_400(self):
        self.objekt.objekt_typ = 'WEG'
        self.objekt.save()
        r = self.anlegen()
        self.assertEqual(r.status_code, 400)
        self.assertIn('WEG', r.data['error'])

    def test_unbekanntes_objekt_404_und_ungueltige_id_400(self):
        self.assertEqual(self.client.post(f'{BASIS}/objekte/{uuid.uuid4()}/bk-abrechnungen/', {}, format='json').status_code, 404)
        self.assertEqual(self.client.get(f'{BASIS}/objekte/{uuid.uuid4()}/bk-abrechnungen/').status_code, 404)
        self.assertEqual(self.client.get(f'{BASIS}/objekte/keine-uuid/bk-abrechnungen/').status_code, 400)

    def test_anlegen_bucht_nichts(self):
        self.buche('50100', '10.00', date(2027, 2, 1))
        vorher = Buchung.objects.count()
        self.anlegen()
        self.assertEqual(Buchung.objects.count(), vorher)


class ListeDetailApiTest(ApiBasis):

    def test_objektliste(self):
        self.abrechnung(date(2027, 1, 1), date(2027, 6, 30))
        self.abrechnung(date(2027, 7, 1), date(2027, 12, 31))
        r = self.client.get(self.liste_url())
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.data), 2)

    def test_globale_liste_mit_filtern(self):
        a1 = self.abrechnung(date(2027, 1, 1), date(2027, 6, 30))
        a2 = self.abrechnung(date(2027, 7, 1), date(2027, 12, 31))
        self.setze_status(a2, 'geprueft')
        self.assertEqual(len(self.client.get(f'{BASIS}/bk/abrechnungen/').data), 2)
        r = self.client.get(f'{BASIS}/bk/abrechnungen/', {'status': 'geprueft'})
        self.assertEqual([x['id'] for x in r.data], [str(a2.pk)])
        r = self.client.get(f'{BASIS}/bk/abrechnungen/', {'objekt': str(self.objekt.pk)})
        self.assertEqual({x['id'] for x in r.data}, {str(a1.pk), str(a2.pk)})
        r = self.client.get(f'{BASIS}/bk/abrechnungen/', {'objekt': str(uuid.uuid4())})
        self.assertEqual(r.data, [])
        self.assertEqual(self.client.get(f'{BASIS}/bk/abrechnungen/', {'objekt': 'x'}).status_code, 400)

    def test_detail_und_404(self):
        abr = self.abrechnung()
        r = self.client.get(self.url(abr))
        self.assertEqual((r.status_code, r.data['id']), (200, str(abr.pk)))
        self.assertEqual(self.client.get(f'{BASIS}/bk/abrechnungen/{uuid.uuid4()}/').status_code, 404)

    def test_detail_enthaelt_hindernisse_mit_schwere(self):
        abr = self.abrechnung()
        for h in self.client.get(self.url(abr)).data['hindernisse']:
            self.assertIn(h['schwere'], ('hindernis', 'warnung'))
            self.assertIn('code', h)

    def test_nur_lesende_methoden_auf_der_liste(self):
        self.assertEqual(self.client.post(f'{BASIS}/bk/abrechnungen/', {}, format='json').status_code, 405)
        abr = self.abrechnung()
        self.assertEqual(self.client.put(self.url(abr), {}, format='json').status_code, 405)
        self.assertEqual(self.client.patch(self.url(abr), {'status': 'verbucht'}, format='json').status_code, 405)


class ErmittelnApiTest(ApiBasis):

    def test_ermittle_kosten(self):
        self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='einheiten')
        self.buche('50100', '10.00', date(2027, 2, 1))
        abr = self.abrechnung()
        r = self.client.post(self.url(abr, 'ermittle-kosten/'))
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(len(r.data['kostenpositionen']), 1)
        self.assertEqual(r.data['summe_kosten'], '10.00')
        self.assertEqual(len(r.data['kostenbasis_hash']), 64)
        pos = r.data['kostenpositionen'][0]
        self.assertEqual((pos['quelle'], pos['kontonummer'], pos['betrag_brutto']), ('buchungen', '50100', '10.00'))

    def test_ermittle_kosten_gesperrt_409(self):
        abr = self.abrechnung()
        self.setze_status(abr, 'verbucht')
        self.assertEqual(self.client.post(self.url(abr, 'ermittle-kosten/')).status_code, 409)
        self.assertEqual(self.client.post(self.url(abr, 'ermittle-abschnitte/')).status_code, 409)

    def test_ermittle_kosten_kostenquelle_manuell_400(self):
        self.objekt.bk_kostenquelle = 'manuell'
        self.objekt.save()
        abr = self.abrechnung()
        self.assertEqual(self.client.post(self.url(abr, 'ermittle-kosten/')).status_code, 400)

    def test_ermittle_abschnitte(self):
        v = self.vertrag(self.e1)
        abr = self.abrechnung()
        r = self.client.post(self.url(abr, 'ermittle-abschnitte/'))
        self.assertEqual(r.status_code, 200, r.data)
        abschnitte = r.data['nutzungsabschnitte']
        self.assertEqual(sorted((a['einheit_nr'], a['leerstand'], a['tage']) for a in abschnitte), [('1', False, 365), ('2', True, 365)])
        self.assertEqual([str(a['mietvertrag']) for a in abschnitte if not a['leerstand']], [str(v.pk)])

    def test_nur_post(self):
        abr = self.abrechnung()
        self.assertEqual(self.client.get(self.url(abr, 'ermittle-kosten/')).status_code, 405)


class PositionApiTest(ApiBasis):

    def test_anlegen_201(self):
        abr = self.abrechnung()
        r = self.position(abr)
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual((r.data['quelle'], r.data['betrag_brutto'], r.data['erstellt_von']), ('weg_abrechnung', '119.00', self.user.pk))
        self.assertEqual(self.client.get(self.url(abr)).data['summe_kosten'], '119.00')

    def test_begruendung_zu_kurz_400(self):
        abr = self.abrechnung()
        r = self.position(abr, begruendung='kurz')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(MietBKKostenposition.objects.count(), 0)

    def test_ungueltige_form_400(self):
        abr = self.abrechnung()
        for kw in ({'betrag_netto': 'abc'}, {'quelle': 'buchungen'}, {'schluessel': 'xx'}, {'kostenart': str(uuid.uuid4())}):
            self.assertEqual(self.position(abr, **kw).status_code, 400, kw)

    def test_gesperrte_abrechnung_409(self):
        abr = self.abrechnung()
        self.setze_status(abr, 'verbucht')
        self.assertEqual(self.position(abr).status_code, 409)

    def test_loeschen_ueber_pfad_und_query(self):
        abr = self.abrechnung()
        p1 = self.position(abr).data['id']
        p2 = self.position(abr).data['id']
        self.assertEqual(self.client.delete(self.url(abr, f'kostenpositionen/{p1}/')).status_code, 204)
        self.assertEqual(self.client.delete(self.url(abr, f'kostenpositionen/?id={p2}')).status_code, 204)
        self.assertEqual(MietBKKostenposition.objects.count(), 0)

    def test_loeschen_fehler(self):
        abr = self.abrechnung()
        self.assertEqual(self.client.delete(self.url(abr, 'kostenpositionen/')).status_code, 400)
        self.assertEqual(self.client.delete(self.url(abr, f'kostenpositionen/{uuid.uuid4()}/')).status_code, 400)
        p = self.position(abr).data['id']
        self.setze_status(abr, 'verbucht')
        self.assertEqual(self.client.delete(self.url(abr, f'kostenpositionen/{p}/')).status_code, 409)
        self.assertEqual(MietBKKostenposition.objects.count(), 1)

    def test_position_einer_anderen_abrechnung_nicht_loeschbar(self):
        a1 = self.abrechnung(date(2027, 1, 1), date(2027, 6, 30))
        a2 = self.abrechnung(date(2027, 7, 1), date(2027, 12, 31))
        p = self.position(a1).data['id']
        self.assertEqual(self.client.delete(self.url(a2, f'kostenpositionen/{p}/')).status_code, 400)
        self.assertEqual(MietBKKostenposition.objects.count(), 1)


class LoeschenApiTest(ApiBasis):

    def test_entwurf_loeschen_204(self):
        abr = self.abrechnung()
        self.position(abr)
        self.assertEqual(self.client.delete(self.url(abr)).status_code, 204)
        self.assertEqual((MietBKAbrechnung.objects.count(), MietBKKostenposition.objects.count()), (0, 0))

    def test_ab_berechnet_409(self):
        for status in ('berechnet', 'geprueft', 'verbucht', 'versendet'):
            abr = self.abrechnung()
            self.setze_status(abr, status)
            self.assertEqual(self.client.delete(self.url(abr)).status_code, 409, status)
            self.setze_status(abr, 'storniert')

    def test_nach_loeschen_wieder_anlegbar(self):
        abr = self.abrechnung()
        self.client.delete(self.url(abr))
        self.assertEqual(self.anlegen().status_code, 201)


class LesendNachVerbuchtTest(ApiBasis):

    def test_detail_bleibt_lesbar_aenderbar_false(self):
        abr = self.abrechnung()
        self.setze_status(abr, 'verbucht')
        r = self.client.get(self.url(abr))
        self.assertEqual((r.status_code, r.data['aenderbar']), (200, False))
