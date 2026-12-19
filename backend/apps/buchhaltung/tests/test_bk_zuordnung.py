"""Phase 6a: BK-Kostenzuordnung - Constraint, Validierung (Service/Modell/API), Vorbelegung, Hindernisse, REST."""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from rest_framework import serializers

from apps.buchhaltung.models import BKKostenart, BKKostenzuordnung
from apps.buchhaltung.serializers_bk_stammdaten import BKKostenzuordnungSerializer
from apps.buchhaltung.services import bk_stammdaten_service as service
from apps.buchhaltung.tests.bk_basis import BKBasis, D, lege_einheit, lege_objekt, lege_vertrag, lege_vs, lege_wj_mit_kontenrahmen, setze_wert
from apps.konten.models import Konto
from apps.objekte.models import Verteilerschluessel
from apps.personen.models import MietvertragPersonen

ZUORDNUNGEN = '/api/v1/bk/kostenzuordnungen/'


def codes(hindernisse):
    return [h['code'] for h in hindernisse]


class ZuordnungConstraintTest(BKBasis):

    def test_unique_objekt_konto_gueltig_ab(self):
        self.zuordnung('50100', 'hauswart')
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.zuordnung('50100', 'hauswart')

    def test_anderes_datum_ist_erlaubt(self):
        self.zuordnung('50100', 'hauswart')
        self.zuordnung('50100', 'hauswart', gueltig_ab=date(2028, 1, 1))
        self.assertEqual(BKKostenzuordnung.objects.filter(kontonummer='50100').count(), 2)

    def test_konto_nicht_am_kontomodell_gespeichert(self):
        self.assertNotIn('kostenart', [f.name for f in Konto._meta.get_fields()])

    def test_verteilerschluessel_geloescht_wird_hindernis_statt_fehler(self):
        z = self.zuordnung('50100', 'hauswart')
        self.vs_flaeche.delete()
        z.refresh_from_db()
        self.assertIsNone(z.verteilerschluessel_id)
        self.assertIn('schluessel_fehlt', codes(service.bk_zuordnung_hindernisse(self.objekt)))


class ZuordnungValidierungTest(BKBasis):

    def pruefe(self, konto='50100', code='hauswart', vs='default', art='flaeche', objekt=None):
        vs = self.vs_flaeche if vs == 'default' else vs
        service.pruefe_zuordnung(objekt or self.objekt, konto, self.art(code), vs, art)

    def fehler(self, **kw):
        with self.assertRaises(ValidationError) as ctx:
            self.pruefe(**kw)
        return ctx.exception.message_dict

    def test_gueltige_zuordnung(self):
        self.pruefe()

    def test_weg_objekt_abgelehnt(self):
        weg = lege_objekt('990603', 'WEG')
        lege_wj_mit_kontenrahmen(weg)
        self.assertIn('objekt', self.fehler(objekt=weg, vs=None, art='extern'))

    def test_konto_nicht_im_kontenrahmen(self):
        self.assertIn('kontonummer', self.fehler(konto='50111'))

    def test_konto_anderes_objekt(self):
        anderes = lege_objekt('990604')
        lege_wj_mit_kontenrahmen(anderes)
        Konto.objects.filter(wirtschaftsjahr__objekt=anderes, kontonummer='50100').delete()
        self.assertIn('kontonummer', self.fehler(objekt=anderes, vs=None, art='extern', konto='50100'))

    def test_summenkonto_abgelehnt(self):
        self.assertIn('Summenkonto', self.fehler(konto='50299')['kontonummer'][0])

    def test_konto_ausserhalb_kostenbereich(self):
        self.assertIn('kontonummer', self.fehler(konto='41500'))

    def test_verwaltungskonto_zuordenbar(self):
        self.pruefe(konto='55100', code='verwaltung', vs=self.vs_flaeche)

    def test_inaktive_kostenart(self):
        BKKostenart.objects.filter(code='hauswart').update(aktiv=False)
        self.assertIn('kostenart', self.fehler())

    def test_verwaltungskonto_nur_gewerbe_zusatzart(self):
        self.assertIn('Gewerbe-Zusatzkostenart', self.fehler(konto='55100', code='hauswart')['kostenart'][0])
        self.assertIn('kostenart', self.fehler(konto='55200', code='sonstige_betriebskosten'))
        self.pruefe(konto='55200', code='instandhaltung_gemeinschaft')

    def test_gewerbe_zusatzart_auf_50xxx_kein_harter_fehler_aber_warnung(self):
        self.pruefe(konto='50100', code='verwaltung')
        w = service.zuordnung_warnungen(self.objekt, '50100', self.art('verwaltung'), 'flaeche')
        self.assertEqual(len(w), 1)
        self.assertIn('nur bei Gewerbe', w[0])
        self.assertEqual(service.zuordnung_warnungen(self.objekt, '55100', self.art('verwaltung'), 'flaeche'), [])

    def test_arge_konto_mit_flaeche_warnung_mit_extern_nicht(self):
        self.pruefe(konto='50300', code='wasserversorgung')                 # kein harter Fehler
        w = service.zuordnung_warnungen(self.objekt, '50300', self.art('wasserversorgung'), 'flaeche')
        self.assertEqual(len(w), 1)
        self.assertIn('doppelt umgelegt', w[0])
        self.assertEqual(service.zuordnung_warnungen(self.objekt, '50300', self.art('wasserversorgung'), 'extern'), [])
        self.assertEqual(service.zuordnung_warnungen(self.objekt, '50100', self.art('hauswart'), 'flaeche'), [])

    def test_vs_anderes_objekt(self):
        anderes = lege_objekt('990605')
        fremd = lege_vs(anderes, '001', 'Fremd', 'flaeche')
        self.assertIn('gehört nicht zu diesem Objekt', self.fehler(vs=fremd)['verteilerschluessel'][0])

    def test_flaeche_ohne_vs_abgelehnt_extern_verbrauch_einheiten_personen_ok(self):
        self.assertIn('verteilerschluessel', self.fehler(vs=None))
        for art in ('extern', 'verbrauch', 'einheiten', 'personen'):
            self.pruefe(vs=None, art=art)

    def test_vs_typ_passt_nicht_zur_schluesselart(self):
        self.assertIn('passt nicht', self.fehler(vs=self.vs_mea, art='flaeche')['verteilerschluessel'][0])


class ZuordnungApiTest(BKBasis):

    def daten(self, **kw):
        d = {
            'objekt': str(self.objekt.pk), 'kontonummer': '50100', 'kostenart': str(self.art('hauswart').pk),
            'verteilerschluessel': str(self.vs_flaeche.pk), 'schluessel_art': 'flaeche', 'gueltig_ab': '2027-01-01',
        }
        d.update(kw)
        return d

    def test_anlegen_liste_aendern_loeschen(self):
        r = self.client.post(ZUORDNUNGEN, self.daten(), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data['kostenart_code'], 'hauswart')
        self.assertEqual(BKKostenzuordnung.objects.get().erstellt_von, self.user)
        liste = self.client.get(ZUORDNUNGEN, {'objekt': str(self.objekt.pk)})
        self.assertEqual(len(liste.data), 1)
        r2 = self.client.patch(f'{ZUORDNUNGEN}{r.data["id"]}/', {'umlegen': False, 'bemerkung': 'Test'}, format='json')
        self.assertEqual(r2.status_code, 200, r2.content)
        self.assertFalse(BKKostenzuordnung.objects.get().umlegen)
        self.assertEqual(self.client.delete(f'{ZUORDNUNGEN}{r.data["id"]}/').status_code, 204)
        self.assertFalse(BKKostenzuordnung.objects.exists())

    def test_doppelt_400_deutsch(self):
        self.client.post(ZUORDNUNGEN, self.daten(), format='json')
        r = self.client.post(ZUORDNUNGEN, self.daten(), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('bereits eine Zuordnung', r.data['kontonummer'][0])

    def test_weg_objekt_400(self):
        weg = lege_objekt('990606', 'WEG')
        r = self.client.post(ZUORDNUNGEN, self.daten(objekt=str(weg.pk), verteilerschluessel=None, schluessel_art='extern'), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('objekt', r.data)

    def test_fremdes_konto_summenkonto_und_inaktive_kostenart_400(self):
        self.assertIn('kontonummer', self.client.post(ZUORDNUNGEN, self.daten(kontonummer='50111'), format='json').data)
        self.assertIn('kontonummer', self.client.post(ZUORDNUNGEN, self.daten(kontonummer='50299'), format='json').data)
        BKKostenart.objects.filter(code='hauswart').update(aktiv=False)
        self.assertIn('kostenart', self.client.post(ZUORDNUNGEN, self.daten(), format='json').data)

    def test_vs_fremdes_objekt_400(self):
        fremd = lege_vs(lege_objekt('990607'), '001', 'Fremd', 'flaeche')
        r = self.client.post(ZUORDNUNGEN, self.daten(verteilerschluessel=str(fremd.pk)), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('verteilerschluessel', r.data)

    def test_extern_und_verbrauch_ohne_vs_ok(self):
        r = self.client.post(ZUORDNUNGEN, self.daten(kontonummer='50320', verteilerschluessel=None, schluessel_art='extern'), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        r = self.client.post(ZUORDNUNGEN, self.daten(kontonummer='50300', verteilerschluessel=None, schluessel_art='verbrauch'), format='json')
        self.assertEqual(r.status_code, 201, r.content)

    def test_objekt_nicht_aenderbar(self):
        r = self.client.post(ZUORDNUNGEN, self.daten(), format='json')
        anderes = lege_objekt('990608')
        r2 = self.client.patch(f'{ZUORDNUNGEN}{r.data["id"]}/', {'objekt': str(anderes.pk)}, format='json')
        self.assertEqual(r2.status_code, 400)
        self.assertIn('objekt', r2.data)

    def test_unauthentifiziert_401(self):
        from rest_framework.test import APIClient
        self.assertEqual(APIClient().get(ZUORDNUNGEN).status_code, 401)

    def test_verwaltungskonto_mit_wohnraumart_400_gewerbeart_201(self):
        r = self.client.post(ZUORDNUNGEN, self.daten(kontonummer='55100'), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('kostenart', r.data)
        r = self.client.post(ZUORDNUNGEN, self.daten(kontonummer='55100', kostenart=str(self.art('verwaltung').pk)), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data['warnungen'], [])

    def test_warnungen_in_der_antwort_nicht_blockierend(self):
        r = self.client.post(ZUORDNUNGEN, self.daten(kontonummer='50300', kostenart=str(self.art('wasserversorgung').pk)), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(len(r.data['warnungen']), 1)
        r = self.client.post(ZUORDNUNGEN, self.daten(kontonummer='50110', kostenart=str(self.art('verwaltung').pk)), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertIn('nur bei Gewerbe', r.data['warnungen'][0])

    def test_unique_race_wird_400_statt_500(self):
        original = serializers.ModelSerializer.create

        def konkurrierend(serializer, validated_data):
            # Eine parallele Anfrage hat die gleiche Zuordnung zwischen Pruefung und Speichern angelegt.
            BKKostenzuordnung.objects.create(
                objekt=validated_data['objekt'], kontonummer=validated_data['kontonummer'],
                kostenart=validated_data['kostenart'], gueltig_ab=validated_data['gueltig_ab'],
            )
            return original(serializer, validated_data)

        with mock.patch.object(BKKostenzuordnungSerializer, 'create', konkurrierend):
            r = self.client.post(ZUORDNUNGEN, self.daten(), format='json')
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('bereits eine Zuordnung', r.data['kontonummer'][0])

    def test_unique_race_beim_aendern_wird_400(self):
        a = self.client.post(ZUORDNUNGEN, self.daten(), format='json').data
        self.client.post(ZUORDNUNGEN, self.daten(gueltig_ab='2028-01-01'), format='json')
        original = serializers.ModelSerializer.update

        def konkurrierend(serializer, instance, validated_data):
            validated_data['gueltig_ab'] = date(2028, 1, 1)         # kollidiert erst beim Speichern
            return original(serializer, instance, validated_data)

        with mock.patch.object(BKKostenzuordnungSerializer, 'update', konkurrierend):
            r = self.client.patch(f'{ZUORDNUNGEN}{a["id"]}/', {'bemerkung': 'x'}, format='json')
        self.assertEqual(r.status_code, 400, r.content)

    def test_kostenarten_nur_lesend(self):
        r = self.client.get('/api/v1/bk/kostenarten/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.data), 19)
        self.assertEqual(self.client.post('/api/v1/bk/kostenarten/', {'code': 'x', 'bezeichnung': 'x'}, format='json').status_code, 405)
        art = BKKostenart.objects.get(code='kabel')
        self.assertEqual(self.client.delete(f'/api/v1/bk/kostenarten/{art.pk}/').status_code, 405)
        self.assertEqual(self.client.patch(f'/api/v1/bk/kostenarten/{art.pk}/', {'aktiv': False}, format='json').status_code, 405)
        BKKostenart.objects.filter(code='hauswart').update(aktiv=False)
        self.assertEqual(len(self.client.get('/api/v1/bk/kostenarten/', {'aktiv': '1'}).data), 18)


class VorbelegungTest(BKBasis):

    def vorschlag(self, konto):
        return next((v for v in service.vorbelegung(self.objekt) if v['kontonummer'] == konto), None)

    def test_vorschlaege_nur_fuer_zuordenbare_kostenkonten(self):
        nummern = [v['kontonummer'] for v in service.vorbelegung(self.objekt)]
        self.assertEqual(sorted(nummern), sorted(service.KONTO_ZU_KOSTENART))
        self.assertEqual(len(nummern), 28)
        self.assertNotIn('50299', nummern)           # Summierungskonto
        self.assertTrue(all(50100 <= int(n) <= 50800 for n in nummern))

    def test_kostenart_je_konto(self):
        self.assertEqual(self.vorschlag('50100')['kostenart_code'], 'hauswart')
        self.assertEqual(self.vorschlag('50240')['kostenart_code'], 'beleuchtung')
        self.assertEqual(self.vorschlag('50600')['kostenart_code'], 'kabel')
        self.assertEqual(self.vorschlag('50700')['kostenart_code'], 'versicherung')

    def test_schluessel_ist_flaechenschluessel_nicht_konto_vs_010(self):
        self.assertEqual(Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='50100').verteilerschluessel, '010')
        v = self.vorschlag('50100')
        self.assertEqual(v['schluessel_art'], 'flaeche')
        self.assertEqual(v['verteilerschluessel_id'], self.vs_flaeche.pk)
        self.assertNotEqual(v['verteilerschluessel_id'], self.vs_mea.pk)

    def test_ohne_flaechenschluessel_kein_vs(self):
        self.vs_flaeche.delete()
        self.assertIsNone(self.vorschlag('50100')['verteilerschluessel_id'])

    def test_zwei_flaechenschluessel_nicht_raten(self):
        lege_vs(self.objekt, '002', 'Nutzfläche', 'flaeche')
        self.assertIsNone(self.vorschlag('50100')['verteilerschluessel_id'])

    def test_inaktiver_flaechenschluessel_zaehlt_nicht(self):
        lege_vs(self.objekt, '002', 'Alt', 'flaeche', aktiv=False)
        self.assertEqual(self.vorschlag('50100')['verteilerschluessel_id'], self.vs_flaeche.pk)

    def test_heizkosten_extern_ohne_vs(self):
        v = self.vorschlag('50320')
        self.assertEqual((v['kostenart_code'], v['schluessel_art'], v['verteilerschluessel_id']), ('heizung', 'extern', None))

    def test_alle_arge_konten_extern_ohne_vs_nicht_flaeche(self):
        arge = set(Konto.objects.filter(wirtschaftsjahr=self.wj, arge_konto=True).values_list('kontonummer', flat=True))
        self.assertEqual(arge, {'50300', '50310', '50320', '50330', '50340', '50350', '50360'})
        for nr in ('50300', '50310', '50350'):          # Wasser, Abwasser, Schornsteinfeger: keine Heizkosten-Kostenart, aber Messdienst-Konto
            v = self.vorschlag(nr)
            self.assertEqual((v['schluessel_art'], v['verteilerschluessel_id']), ('extern', None), nr)
        for nr in arge:
            self.assertEqual(self.vorschlag(nr)['schluessel_art'], 'extern', nr)
        self.assertEqual(self.vorschlag('50100')['schluessel_art'], 'flaeche')        # kein arge-Konto

    def test_keine_vorschlaege_fuer_verwaltungskonten_55xxx(self):
        self.assertFalse([v for v in service.vorbelegung(self.objekt) if int(v['kontonummer']) >= 55000])
        self.assertTrue(all(not self.art(c).gewerbe_zusatz for c in service.KONTO_ZU_KOSTENART.values()))

    def test_bereits_zugeordnetes_konto_kein_vorschlag(self):
        self.zuordnung('50100', 'sonstige_betriebskosten')
        self.assertIsNone(self.vorschlag('50100'))

    def test_weg_leer(self):
        weg = lege_objekt('990609', 'WEG')
        lege_wj_mit_kontenrahmen(weg)
        self.assertEqual(service.vorbelegung(weg), [])

    def test_ohne_wirtschaftsjahr_leer(self):
        self.assertEqual(service.vorbelegung(lege_objekt('990610')), [])

    def test_kein_neues_grundsteuerkonto_und_keine_grundsteuer_zuordnung(self):
        service.uebernehme_vorbelegung(self.objekt, self.user)
        self.assertFalse(Konto.objects.filter(kontonummer='50050').exists())
        self.assertFalse(BKKostenzuordnung.objects.filter(kostenart__code='grundsteuer').exists())


class UebernahmeTest(BKBasis):

    def test_legt_alle_vorschlaege_an(self):
        r = service.uebernehme_vorbelegung(self.objekt, self.user)
        self.assertEqual(r['angelegt'], 28)
        self.assertEqual(BKKostenzuordnung.objects.filter(objekt=self.objekt).count(), 28)
        z = BKKostenzuordnung.objects.get(objekt=self.objekt, kontonummer='50100')
        self.assertEqual((z.kostenart.code, z.verteilerschluessel_id, z.schluessel_art, z.umlegen), ('hauswart', self.vs_flaeche.pk, 'flaeche', True))
        self.assertEqual(z.erstellt_von, self.user)
        self.assertEqual(z.gueltig_ab, date(2027, 1, 1))      # Beginn des aeltesten Wirtschaftsjahres

    def test_zweiter_aufruf_legt_nichts_an(self):
        service.uebernehme_vorbelegung(self.objekt, self.user)
        r = service.uebernehme_vorbelegung(self.objekt, self.user)
        self.assertEqual(r['angelegt'], 0)
        self.assertEqual(BKKostenzuordnung.objects.filter(objekt=self.objekt).count(), 28)

    def test_uebernahme_sperrt_das_objekt(self):
        with CaptureQueriesContext(connection) as ctx:
            service.uebernehme_vorbelegung(self.objekt, self.user)
        sperren = [q['sql'] for q in ctx.captured_queries if 'FOR NO KEY UPDATE' in q['sql']]
        self.assertEqual(len(sperren), 1)
        self.assertIn('objekte_objekt', sperren[0])
        self.assertLess(ctx.captured_queries.index(next(q for q in ctx.captured_queries if 'FOR NO KEY UPDATE' in q['sql'])),
                        ctx.captured_queries.index(next(q for q in ctx.captured_queries if 'INSERT INTO "buchhaltung_bkkostenzuordnung"' in q['sql'])))

    def test_vorschlag_nach_parallelem_anlegen_wird_nicht_doppelt_angelegt(self):
        # Konkurrierende Transaktion hat zwischen Lesen und Schreiben ein Konto zugeordnet: die Uebernahme sieht den Stand unter Sperre.
        original = service.vorbelegung

        def mit_parallelem_anlegen(objekt):
            ergebnis = original(objekt)
            BKKostenzuordnung.objects.create(
                objekt=objekt, kontonummer='50100', kostenart=BKKostenart.objects.get(code='hauswart'), gueltig_ab=date(2027, 1, 1),
            )
            return ergebnis

        with mock.patch.object(service, 'vorbelegung', mit_parallelem_anlegen):
            r = service.uebernehme_vorbelegung(self.objekt, self.user)
        self.assertEqual((r['angelegt'], r['uebersprungen']), (27, ['50100']))
        self.assertEqual(BKKostenzuordnung.objects.filter(kontonummer='50100').count(), 1)

    def test_ueberschreibt_nie(self):
        vorhanden = self.zuordnung('50100', 'sonstige_betriebskosten', schluessel_art='mea', vs=self.vs_mea, umlegen=False,
                                   bemerkung='von Hand', gueltig_ab=date(2028, 1, 1))
        r = service.uebernehme_vorbelegung(self.objekt, self.user)
        self.assertEqual(r['angelegt'], 27)
        self.assertEqual(BKKostenzuordnung.objects.filter(kontonummer='50100').count(), 1)
        vorhanden.refresh_from_db()
        self.assertEqual((vorhanden.kostenart.code, vorhanden.schluessel_art, vorhanden.verteilerschluessel_id, vorhanden.umlegen, vorhanden.bemerkung),
                         ('sonstige_betriebskosten', 'mea', self.vs_mea.pk, False, 'von Hand'))

    def test_explizites_gueltig_ab(self):
        service.uebernehme_vorbelegung(self.objekt, self.user, date(2026, 7, 1))
        self.assertEqual(set(BKKostenzuordnung.objects.values_list('gueltig_ab', flat=True)), {date(2026, 7, 1)})

    def test_weg_abgelehnt(self):
        weg = lege_objekt('990611', 'WEG')
        with self.assertRaises(ValidationError):
            service.uebernehme_vorbelegung(weg, self.user)
        self.assertFalse(BKKostenzuordnung.objects.exists())

    def test_ohne_flaechenschluessel_entsteht_hindernis(self):
        self.vs_flaeche.delete()
        service.uebernehme_vorbelegung(self.objekt, self.user)
        h = [x for x in service.bk_zuordnung_hindernisse(self.objekt) if x['code'] == 'schluessel_fehlt']
        self.assertEqual(len(h), 21)         # 28 Konten minus 7 Messdienst-Unterkonten 50300-50360 (extern: VS optional)


class HindernisseTest(BKBasis):

    def test_warnung_arge_konto_ohne_extern_ist_art_warnung(self):
        self.zuordnung('50300', 'wasserversorgung')                 # flaeche auf Messdienst-Konto
        w = [x for x in self.hindernisse() if x['code'] == 'arge_konto_ohne_extern']
        self.assertEqual([(x['art'], x['konto']) for x in w], [('warnung', '50300')])
        self.zuordnung('50310', 'entwaesserung', schluessel_art='extern', vs=None)
        self.assertEqual(len([x for x in self.hindernisse() if x['code'] == 'arge_konto_ohne_extern']), 1)

    def test_warnung_gewerbeart_auf_50xxx_und_nicht_bei_nicht_umlegen(self):
        self.zuordnung('50110', 'verwaltung')
        self.zuordnung('50300', 'wasserversorgung', umlegen=False)
        h = self.hindernisse()
        self.assertEqual([(x['code'], x['art']) for x in h if x['art'] == 'warnung'], [('gewerbe_art_auf_betriebskostenkonto', 'warnung')])
        self.assertTrue(all(x['art'] == 'hindernis' for x in h if x['code'] == 'konto_ohne_zuordnung'))

    def test_vollstaendig_zugeordnet_auch_keine_warnungen(self):
        service.uebernehme_vorbelegung(self.objekt, self.user)
        self.assertEqual(self.hindernisse(), [])

    def hindernisse(self):
        return service.bk_zuordnung_hindernisse(self.objekt)

    def test_ohne_wirtschaftsjahr(self):
        self.assertEqual(codes(service.bk_zuordnung_hindernisse(lege_objekt('990612'))), ['kein_wirtschaftsjahr'])

    def test_konten_ohne_zuordnung(self):
        h = self.hindernisse()
        self.assertEqual(set(codes(h)), {'konto_ohne_zuordnung'})
        konten = {x['konto'] for x in h}
        self.assertEqual(len(konten), 28)
        self.assertNotIn('50299', konten)             # Summierungskonto
        self.assertNotIn('55100', konten)             # nur 50xxx

    def test_vollstaendig_zugeordnet_keine_hindernisse(self):
        service.uebernehme_vorbelegung(self.objekt, self.user)
        self.assertEqual(self.hindernisse(), [])

    def test_eigenes_unterkonto_50xxx_ohne_zuordnung(self):
        service.uebernehme_vorbelegung(self.objekt, self.user)
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='50900', kontoname='Neu')
        h = self.hindernisse()
        self.assertEqual([(x['code'], x['konto']) for x in h], [('konto_ohne_zuordnung', '50900')])

    def test_nicht_umlegen_ist_kein_hindernis_fuer_schluessel(self):
        self.zuordnung('50100', 'hauswart', vs=None, umlegen=False)
        h = [x for x in self.hindernisse() if x['code'] != 'konto_ohne_zuordnung']
        self.assertEqual(h, [])

    def test_vs_typ_passt_nicht(self):
        self.zuordnung('50100', 'hauswart', vs=self.vs_mea, schluessel_art='flaeche')
        self.assertIn('schluessel_typ_passt_nicht', codes(self.hindernisse()))

    def test_kostenart_inaktiv(self):
        self.zuordnung('50100', 'hauswart')
        BKKostenart.objects.filter(code='hauswart').update(aktiv=False)
        self.assertIn('kostenart_inaktiv', codes(self.hindernisse()))

    def test_flaechenwert_einer_einheit_fehlt(self):
        self.zuordnung('50100', 'hauswart')
        self.vs_flaeche.werte.filter(einheit=self.e2).delete()
        h = [x for x in self.hindernisse() if x['code'] == 'schluessel_werte']
        self.assertEqual(len(h), 1)
        self.assertIn('2', h[0]['meldung'])
        self.assertIn('kein Wert', h[0]['meldung'])

    def test_flaechenwert_none_meldet_den_service(self):
        self.zuordnung('50100', 'hauswart')
        self.vs_flaeche.werte.filter(einheit=self.e2).update(wert=None)
        h = [x for x in self.hindernisse() if x['code'] == 'schluessel_werte']
        self.assertEqual(len(h), 1)
        self.assertIn('unvollständig', h[0]['meldung'])

    def test_keine_werte_ueberhaupt(self):
        self.zuordnung('50100', 'hauswart')
        self.vs_flaeche.werte.all().delete()
        self.assertIn('schluessel_werte', codes(self.hindernisse()))

    def test_ausgeschlossene_einheit_beteiligt_false_ist_keine_luecke(self):
        e3 = lege_einheit(self.objekt, '3', 'Stellplatz')
        setze_wert(self.vs_flaeche, e3, D('0'), beteiligt=False)
        self.zuordnung('50100', 'hauswart')
        self.assertNotIn('schluessel_werte', codes(self.hindernisse()))

    def test_jahresspezifischer_wert_zaehlt(self):
        self.zuordnung('50100', 'hauswart')
        self.vs_flaeche.werte.filter(einheit=self.e2).delete()
        setze_wert(self.vs_flaeche, self.e2, D('40'), jahr=2027)
        self.assertNotIn('schluessel_werte', codes(self.hindernisse()))

    def test_ein_hindernis_je_schluessel_mit_allen_konten(self):
        self.zuordnung('50100', 'hauswart')
        self.zuordnung('50110', 'gebaeudereinigung_ungeziefer')
        self.vs_flaeche.werte.all().delete()
        h = [x for x in self.hindernisse() if x['code'] == 'schluessel_werte']
        self.assertEqual(len(h), 1)
        self.assertIn('50100, 50110', h[0]['meldung'])

    def test_personenschluessel_ohne_personenzahlen(self):
        self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='personen')
        v = lege_vertrag(self.e1, bk_umlage_modell='abrechnung')
        andere = lege_vertrag(self.e2, name='Zwei')           # Modell 'keine': nicht abgerechnet, kein Hindernis
        h = [x for x in self.hindernisse() if x['code'] == 'personenzahl_fehlt']
        self.assertEqual([x['mietvertrag_id'] for x in h], [v.pk])
        self.assertNotIn(andere.pk, [x['mietvertrag_id'] for x in h])
        MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=date(2027, 1, 1), anzahl=2)
        self.assertNotIn('personenzahl_fehlt', codes(self.hindernisse()))

    def test_personenzahl_erst_nach_vertragsbeginn(self):
        self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='personen')
        v = lege_vertrag(self.e1, bk_umlage_modell='abrechnung')
        MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=date(2027, 3, 1), anzahl=2)
        h = [x for x in self.hindernisse() if x['code'] == 'personenzahl_fehlt']
        self.assertEqual(len(h), 1)
        self.assertIn('01.03.2027', h[0]['meldung'])

    def test_ohne_personenschluessel_keine_personenpruefung(self):
        lege_vertrag(self.e1, bk_umlage_modell='abrechnung')
        self.assertNotIn('personenzahl_fehlt', codes(self.hindernisse()))

    def test_beendeter_vertrag_ohne_personen_ist_kein_hindernis(self):
        self.zuordnung('50100', 'hauswart', vs=None, schluessel_art='personen')
        lege_vertrag(self.e1, bk_umlage_modell='abrechnung', ende=date(2027, 6, 30), status='beendet')
        self.assertNotIn('personenzahl_fehlt', codes(self.hindernisse()))

    def test_nur_lesend(self):
        self.zuordnung('50100', 'hauswart')
        vorher = (BKKostenzuordnung.objects.count(), Konto.objects.count())
        self.hindernisse()
        self.assertEqual((BKKostenzuordnung.objects.count(), Konto.objects.count()), vorher)


class StammdatenApiTest(BKBasis):

    def url(self, objekt=None, teil=''):
        return f'/api/v1/objekte/{(objekt or self.objekt).pk}/bk-stammdaten/{teil}'

    def test_get_liefert_alle_bloecke(self):
        self.zuordnung('50100', 'hauswart')
        r = self.client.get(self.url())
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(set(r.data), {'objekt', 'zuordnungen', 'vorbelegung', 'hindernisse'})
        self.assertEqual(len(r.data['zuordnungen']), 1)
        self.assertEqual(len(r.data['vorbelegung']), 27)
        self.assertEqual(r.data['objekt']['bk_faelligkeit_tage'], 30)
        self.assertEqual(r.data['objekt']['bk_kostenquelle_empfehlung'], 'buchungen')
        self.assertTrue(r.data['hindernisse'])

    def test_sev_empfehlung_manuell(self):
        sev = lege_objekt('990613', 'SEV')
        lege_wj_mit_kontenrahmen(sev)
        self.assertEqual(self.client.get(self.url(sev)).data['objekt']['bk_kostenquelle_empfehlung'], 'manuell')

    def test_post_uebernahme_201_dann_200(self):
        r = self.client.post(self.url(teil='uebernehme-vorbelegung/'), {}, format='json')
        self.assertEqual((r.status_code, r.data['angelegt']), (201, 28))
        r = self.client.post(self.url(teil='uebernehme-vorbelegung/'), {}, format='json')
        self.assertEqual((r.status_code, r.data['angelegt']), (200, 0))
        self.assertEqual(self.client.get(self.url()).data['hindernisse'], [])

    def test_post_gueltig_ab_und_ungueltiges_datum(self):
        r = self.client.post(self.url(teil='uebernehme-vorbelegung/'), {'gueltig_ab': '2026-01-01'}, format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(BKKostenzuordnung.objects.first().gueltig_ab, date(2026, 1, 1))
        self.assertEqual(self.client.post(self.url(teil='uebernehme-vorbelegung/'), {'gueltig_ab': 'morgen'}, format='json').status_code, 400)

    def test_weg_400_unbekanntes_objekt_404(self):
        weg = lege_objekt('990614', 'WEG')
        self.assertEqual(self.client.get(self.url(weg)).status_code, 400)
        self.assertEqual(self.client.post(self.url(weg, 'uebernehme-vorbelegung/'), {}, format='json').status_code, 400)
        self.assertEqual(self.client.get('/api/v1/objekte/00000000-0000-0000-0000-000000000000/bk-stammdaten/').status_code, 404)

    def test_unauthentifiziert_401(self):
        from rest_framework.test import APIClient
        self.assertEqual(APIClient().get(self.url()).status_code, 401)
