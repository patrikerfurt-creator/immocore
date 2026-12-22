"""Dok-Typ an Vorlagen: Katalog, Datenmigration, Objektart-Pruefung, Ablage nach Dok-Typ."""
import importlib
from datetime import date

from django.apps import apps as django_apps
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from rest_framework.test import APIClient

from apps.dokumente.models import Dokument
from apps.korrespondenz import dok_typen
from apps.korrespondenz.models import Vorlage
from apps.korrespondenz.services import schreiben_service, serienlauf_service, vorlage_service
from apps.objekte.models import Objekt
from apps.vorgaenge.models import Vorgang, VorgangTyp

from .basis_versand import VersandTestBasis

BASIS = '/api/v1/korrespondenz/'


def zh_objekt(nr='ZH1'):
    return Objekt.objects.create(
        objektnummer=nr, objekt_typ='ZH', bezeichnung='Zinshaus', strasse='Weg 1', plz='60311',
        ort='Frankfurt am Main', verwaltung_seit=date(2020, 1, 1), bundesland='HE')


class KatalogTest(VersandTestBasis):

    def test_katalog_werte_und_anzeige(self):
        self.assertEqual(dict(dok_typen.CHOICES), {
            'allg_schriftverkehr': 'Allg. Schriftverkehr', 'weg_abrechnung': 'WEG-Abrechnung',
            'einzelwirtschaftsplan': 'Einzelwirtschaftsplan', 'mahnung': 'Mahnung',
            'bk_abrechnung': 'BK-Abrechnung', 'einladung_etv': 'Einladung ETV',
            'sonderumlage': 'Sonderumlage'})

    def test_objektarten(self):
        self.assertTrue(dok_typen.passt_zu_objektart('weg_abrechnung', 'WEG'))
        self.assertFalse(dok_typen.passt_zu_objektart('weg_abrechnung', 'ZH'))
        self.assertFalse(dok_typen.passt_zu_objektart('einzelwirtschaftsplan', 'SEV'))
        self.assertTrue(dok_typen.passt_zu_objektart('bk_abrechnung', 'SEV'))
        self.assertFalse(dok_typen.passt_zu_objektart('bk_abrechnung', 'WEG'))
        for typ in ('WEG', 'ZH', 'SEV'):
            self.assertTrue(dok_typen.passt_zu_objektart('mahnung', typ))

    def test_standard_aus_anlass(self):
        erwartet = {'mahnung_stufe_1': 'mahnung', 'mahnung_stufe_3': 'mahnung',
                    'etv_einladung': 'einladung_etv', 'sonderumlage': 'sonderumlage',
                    'bk_abrechnung_mieter': 'bk_abrechnung',
                    'eigentuemer_allgemein': 'allg_schriftverkehr', 'vorgang_antwort': 'allg_schriftverkehr'}
        for anlass, wert in erwartet.items():
            self.assertEqual(dok_typen.aus_anlass(anlass), wert)

    def test_jeder_anlass_hat_gueltigen_standard(self):
        for anlass, _ in Vorlage.ANLASS_CHOICES:
            self.assertIn(dok_typen.aus_anlass(anlass), dict(dok_typen.CHOICES))


class DatenmigrationTest(VersandTestBasis):

    def test_anlass_wird_dok_typ(self):
        migration = importlib.import_module('apps.korrespondenz.migrations.0011_vorlage_dok_typ')
        for anlass, _ in Vorlage.ANLASS_CHOICES:
            Vorlage.objects.create(code=f'm_{anlass}', bezeichnung=anlass, anlass=anlass)
        migration.dok_typ_aus_anlass(django_apps, None)
        migration.dok_typ_aus_anlass(django_apps, None)   # idempotent
        for v in Vorlage.objects.filter(code__startswith='m_'):
            self.assertEqual(v.dok_typ, dok_typen.aus_anlass(v.anlass), v.anlass)
        self.assertEqual(Vorlage.objects.get(code='m_mahnung_stufe_2').dok_typ, 'mahnung')
        self.assertEqual(Vorlage.objects.get(code='m_eigentuemer_begruessung').dok_typ, 'allg_schriftverkehr')


class VorlageAnlegenTest(VersandTestBasis):

    def test_standard_aus_anlass(self):
        v = vorlage_service.lege_vorlage_an(code='x1', bezeichnung='X', anlass='mahnung_stufe_1')
        self.assertEqual(v.dok_typ, 'mahnung')

    def test_weg_abrechnung_an_zh_objekt_abgelehnt(self):
        with self.assertRaisesMessage(ValidationError, 'nur für WEG-Objekte'):
            vorlage_service.lege_vorlage_an(
                code='x2', bezeichnung='X', anlass='eigentuemer_allgemein',
                dok_typ='weg_abrechnung', objekt=zh_objekt())

    def test_bk_abrechnung_an_weg_objekt_abgelehnt(self):
        with self.assertRaises(ValidationError):
            vorlage_service.lege_vorlage_an(
                code='x3', bezeichnung='X', anlass='bk_abrechnung_mieter',
                dok_typ='bk_abrechnung', objekt=self.s.objekt)

    def test_globale_vorlage_ohne_pruefung(self):
        v = vorlage_service.lege_vorlage_an(
            code='x4', bezeichnung='X', anlass='eigentuemer_allgemein', dok_typ='weg_abrechnung')
        self.assertEqual(v.dok_typ, 'weg_abrechnung')

    def test_unbekannter_dok_typ(self):
        with self.assertRaises(ValidationError):
            vorlage_service.lege_vorlage_an(
                code='x5', bezeichnung='X', anlass='eigentuemer_allgemein', dok_typ='quatsch')


class VorlageApiTest(VersandTestBasis):

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def post(self, **kw):
        daten = {'code': 'api1', 'bezeichnung': 'Api', 'anlass': 'eigentuemer_allgemein'}
        daten.update(kw)
        return self.client.post(BASIS + 'vorlagen/', daten, format='json')

    def test_dok_typ_ist_pflicht(self):
        antwort = self.post()
        self.assertEqual(antwort.status_code, 400)
        self.assertIn('dok_typ', antwort.json())

    def test_anlegen_und_anzeige(self):
        antwort = self.post(dok_typ='mahnung')
        self.assertEqual(antwort.status_code, 201, antwort.content)
        self.assertEqual(antwort.json()['dok_typ'], 'mahnung')
        self.assertEqual(antwort.json()['dok_typ_anzeige'], 'Mahnung')

    def test_unpassender_dok_typ_zum_objekt_400_mit_text(self):
        antwort = self.post(dok_typ='weg_abrechnung', objekt=str(zh_objekt().pk))
        self.assertEqual(antwort.status_code, 400)
        self.assertIn('Dok-Typ WEG-Abrechnung ist nur für WEG-Objekte', antwort.json()['detail'])

    def test_patch_dok_typ_und_pruefung(self):
        zh = zh_objekt()
        vorlage = Vorlage.objects.create(code='p1', bezeichnung='P', anlass='eigentuemer_allgemein', objekt=zh)
        ok = self.client.patch(BASIS + f'vorlagen/{vorlage.pk}/', {'dok_typ': 'bk_abrechnung'}, format='json')
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(Vorlage.objects.get(pk=vorlage.pk).dok_typ, 'bk_abrechnung')
        falsch = self.client.patch(BASIS + f'vorlagen/{vorlage.pk}/', {'dok_typ': 'einzelwirtschaftsplan'}, format='json')
        self.assertEqual(falsch.status_code, 400)
        self.assertIn('dok_typ', falsch.json())

    def test_filter_nach_dok_typ(self):
        self.vorlage('f_a', 'eigentuemer_allgemein', dok_typ='mahnung')
        self.vorlage('f_b', 'eigentuemer_allgemein')
        antwort = self.client.get(BASIS + 'vorlagen/?dok_typ=mahnung')
        self.assertEqual([v['code'] for v in antwort.json()], ['f_a'])


class LaufzeitPruefungTest(VersandTestBasis):

    def test_einzelschreiben_unpassender_dok_typ(self):
        self.vorlage('weg_abr', 'eigentuemer_allgemein', dok_typ='bk_abrechnung')
        with self.assertRaisesMessage(ValidationError, 'Dok-Typ BK-Abrechnung ist nur für ZH und SEV-Objekte'):
            schreiben_service.erstellen(
                'weg_abr', self.s.person, objekt=self.s.objekt, einheit=self.s.einheit, user=self.user)

    def test_serienlauf_unpassender_dok_typ(self):
        version = self.vorlage('weg_abr', 'eigentuemer_allgemein', dok_typ='weg_abrechnung')
        with self.assertRaisesMessage(ValidationError, 'ist nur für WEG-Objekte'):
            serienlauf_service.anlegen(version, zh_objekt('ZH2'), user=self.user)

    def test_serienlauf_passender_dok_typ(self):
        version = self.vorlage('weg_abr', 'eigentuemer_allgemein', dok_typ='weg_abrechnung')
        lauf = serienlauf_service.anlegen(version, self.s.objekt, user=self.user)
        self.assertEqual(lauf.status, 'vorschau')


class AblageNachDokTypTest(VersandTestBasis):
    """Freigabe legt das Dokument mit Kategorie/Typ des Dok-Typs an; die Ablageregel setzt das Register."""

    def freigabe(self, dok_typ, **kw):
        self.vorlage(f'a_{dok_typ}', 'eigentuemer_allgemein', dok_typ=dok_typ)
        s = schreiben_service.erstellen(
            f'a_{dok_typ}', self.s.person, objekt=self.s.objekt, einheit=self.s.einheit,
            user=self.user, **kw)
        return Dokument.objects.get(pk=schreiben_service.freigeben(s, self.user).dokument_id)

    def pruefe(self, dok_typ, kategorie, typ, register):
        dokument = self.freigabe(dok_typ)
        self.assertEqual((dokument.kategorie, dokument.dokument_typ), (kategorie, typ))
        self.assertEqual(dokument.register.code if dokument.register_id else None, register)
        if register:
            self.assertEqual(dokument.register_quelle, 'regel')

    def test_allg_schriftverkehr(self):
        self.pruefe('allg_schriftverkehr', 'Allg. Schriftverkehr', 'korrespondenz', '21')

    def test_mahnung(self):
        self.pruefe('mahnung', 'Mahnung', 'korrespondenz', 'E03')

    def test_einladung_etv(self):
        self.pruefe('einladung_etv', 'EV-Einladung', 'korrespondenz', 'E04')

    def test_sonderumlage(self):
        self.pruefe('sonderumlage', 'Sonderumlage', 'korrespondenz', 'WE01')

    def test_weg_abrechnung(self):
        self.pruefe('weg_abrechnung', 'Jahresabrechnung', 'abrechnung', 'WE01')

    def test_einzelwirtschaftsplan(self):
        self.pruefe('einzelwirtschaftsplan', 'Einzelwirtschaftsplan', 'abrechnung', 'WE01')

    def test_bk_abrechnung_kategorie_im_hausakten_vorgang_landet_in_19(self):
        """Regel 'BK-Abrechnung Mieter' (Hausakte) -> 19; BK-Briefe sind 'korrespondenz', nicht 'abrechnung'."""
        eintrag = dok_typen.eintrag('bk_abrechnung')
        self.assertEqual((eintrag.kategorie, eintrag.dokument_typ), ('BK-Abrechnung Mieter', 'korrespondenz'))
        typ = VorgangTyp.objects.get_or_create(code='test_bk', defaults={'bezeichnung': 'BK'})[0]
        vorgang = Vorgang.objects.create(
            typ=typ, objekt=self.s.objekt, betreff='BK', erstellt_von=self.s.ersteller)
        dokument = Dokument.objects.create(
            datei=ContentFile(b'%PDF-1.4 test', name='x.pdf'), dateiname='x.pdf',
            kategorie=eintrag.kategorie, dokument_typ=eintrag.dokument_typ, vorgang=vorgang,
            hochgeladen_von=self.user)
        self.assertEqual(dokument.register.code, '19')

    def test_bk_abrechnung_an_person_ohne_register(self):
        """Person-Kontext (Mieter): kein Hausakten-Register moeglich und kein Fehlgriff nach WE01."""
        eintrag = dok_typen.eintrag('bk_abrechnung')
        dokument = Dokument.objects.create(
            datei=ContentFile(b'%PDF-1.4 test', name='x.pdf'), dateiname='x.pdf',
            kategorie=eintrag.kategorie, dokument_typ=eintrag.dokument_typ, person=self.s.person,
            hochgeladen_von=self.user)
        self.assertIsNone(dokument.register_id)

    def test_schreiben_mit_vorgang_am_objekt_und_person(self):
        """Mahnung zu einem Vorgang (Einheit/Objekt/Person): Kontext Vorgang -> Wohnungsakte, kein E03-Treffer
        ausser ueber die Eigentuemerakte; das Dokument wird trotzdem mit Mahnung-Kategorie abgelegt."""
        vorgang = self.s_vorgang()
        self.vorlage('a_mv', 'eigentuemer_allgemein', dok_typ='mahnung')
        s = schreiben_service.erstellen(
            'a_mv', self.s.person, vorgang=vorgang, user=self.user)
        dokument = Dokument.objects.get(pk=schreiben_service.freigeben(s, self.user).dokument_id)
        self.assertEqual(dokument.vorgang_id, vorgang.pk)
        self.assertEqual((dokument.kategorie, dokument.dokument_typ), ('Mahnung', 'korrespondenz'))

    def s_vorgang(self):
        typ = VorgangTyp.objects.get_or_create(code='test_v', defaults={'bezeichnung': 'V'})[0]
        return Vorgang.objects.create(
            typ=typ, objekt=self.s.objekt, einheit=self.s.einheit, person=self.s.person,
            betreff='Schaden', erstellt_von=self.s.ersteller)
