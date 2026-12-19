"""Stufe 3c (Design F): Sperren an Mietvertrag, Staffeln und Objekt nach der ersten Miet-Sollstellung."""
from datetime import date
from decimal import Decimal

from django.contrib import admin
from django.core.exceptions import ValidationError
from django.test import RequestFactory
from rest_framework.test import APIClient

from apps.buchhaltung.services.miet_sollstellung_service import (
    legt_miet_sollstellung_an, storniere_miet_sollstellung,
)
from apps.buchhaltung.tests.miet_basis import D, MietBasis
from apps.objekte.models import Objekt
from apps.personen.admin import MietstaffelInline, MietvertragAdmin
from apps.personen.models import Mietstaffel, Mietvertrag

FEB, MAERZ = date(2027, 2, 1), date(2027, 3, 1)


class _Basis(MietBasis):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.mv = self.neuer_vertrag(nk='200.00')

    def stelle(self, *perioden, mv=None):
        return [legt_miet_sollstellung_an(mv or self.mv, p, user=self.user) for p in perioden]

    def patch(self, daten, mv=None):
        mv = mv or self.mv
        return self.client.patch(f'/api/v1/mietvertraege/{mv.id}/', daten, format='json')

    def stand(self, mv=None):
        return Mietvertrag.objects.get(pk=(mv or self.mv).pk)


class VertragVorErsterSollstellungFreiTest(_Basis):

    def test_alle_felder_aenderbar(self):
        resp = self.patch({
            'beginn': '2026-12-01', 'kaltmiete': '1100.00', 'ust_satz': '7.00',
            'umsatzsteuer_option': False, 'nebenkosten_vorauszahlung': '210.00',
        })
        self.assertEqual(resp.status_code, 200, resp.content)
        mv = self.stand()
        self.assertEqual((mv.beginn, mv.kaltmiete, mv.umsatzsteuer_option), (date(2026, 12, 1), D('1100.00'), False))

    def test_nur_stornierte_sollstellung_sperrt_nicht(self):
        ss, = self.stelle(FEB)
        storniere_miet_sollstellung(ss, self.user, 'x')
        self.assertFalse(self.mv.hat_miet_sollstellungen())
        self.assertEqual(self.patch({'kaltmiete': '1100.00'}).status_code, 200)


class VertragNachSollstellungGesperrtTest(_Basis):

    def setUp(self):
        super().setUp()
        self.stelle(FEB)

    def _gesperrt(self, daten, feld):
        resp = self.patch(daten)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(feld, resp.data)
        return resp

    def test_beginn_gesperrt(self):
        self._gesperrt({'beginn': '2026-12-01'}, 'beginn')
        self.assertEqual(self.stand().beginn, date(2027, 1, 1))

    def test_kaltmiete_gesperrt(self):
        self._gesperrt({'kaltmiete': '1100.00'}, 'kaltmiete')
        self.assertEqual(self.stand().kaltmiete, D('1000.00'))

    def test_umsatzsteuer_option_gesperrt(self):
        self._gesperrt({'umsatzsteuer_option': False}, 'umsatzsteuer_option')

    def test_ust_satz_gesperrt(self):
        self._gesperrt({'ust_satz': '7.00'}, 'ust_satz')

    def test_mehrere_felder_mehrere_fehler(self):
        resp = self.patch({'kaltmiete': '1.00', 'ust_satz': '7.00'})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(set(resp.data), {'kaltmiete', 'ust_satz'})

    def test_gleicher_wert_ist_keine_aenderung(self):
        resp = self.patch({'kaltmiete': '1000.00', 'ust_satz': '19', 'beginn': '2027-01-01'})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_nebenkosten_vorauszahlung_bleibt_aenderbar(self):
        resp = self.patch({'nebenkosten_vorauszahlung': '250.00'})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.stand().nebenkosten_vorauszahlung, D('250.00'))

    def test_andere_felder_frei(self):
        self.assertEqual(self.patch({'kaution': '3000.00'}).status_code, 200)

    def test_ende_nicht_vor_letzte_gestellte_periode(self):
        resp = self.patch({'ende': '2027-02-10', 'status': 'gekuendigt'})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('ende', resp.data)
        self.assertIn('28.02.2027', resp.data['ende'][0])
        self.assertIsNone(self.stand().ende)

    def test_ende_ab_letzter_periode_erlaubt(self):
        resp = self.patch({'ende': '2027-02-28', 'status': 'gekuendigt'})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.stand().ende, date(2027, 2, 28))

    def test_ende_spaeter_erlaubt(self):
        self.assertEqual(self.patch({'ende': '2027-12-31', 'status': 'gekuendigt'}).status_code, 200)

    def test_ende_bezieht_sich_auf_juengste_nicht_stornierte(self):
        ss_maerz, = self.stelle(MAERZ)
        self.assertEqual(self.patch({'ende': '2027-03-15', 'status': 'gekuendigt'}).status_code, 400)
        storniere_miet_sollstellung(ss_maerz, self.user, 'x')
        self.assertEqual(self.patch({'ende': '2027-02-28', 'status': 'gekuendigt'}).status_code, 200)

    def test_storno_hebt_sperre_auf(self):
        from apps.buchhaltung.models import MietSollstellung
        storniere_miet_sollstellung(MietSollstellung.objects.get(mietvertrag=self.mv), self.user, 'x')
        resp = self.patch({'kaltmiete': '1100.00', 'umsatzsteuer_option': False})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_andere_vertraege_nicht_betroffen(self):
        anderer = self.neuer_vertrag()
        self.assertEqual(self.patch({'kaltmiete': '1100.00'}, mv=anderer).status_code, 200)

    def test_model_clean_direkt(self):
        mv = self.stand()
        mv.kaltmiete = D('999.00')
        with self.assertRaises(ValidationError) as ctx:
            mv.clean()
        self.assertEqual(set(ctx.exception.message_dict), {'kaltmiete'})

    def test_model_clean_neue_instanz_nie_gesperrt(self):
        mv = Mietvertrag(einheit=self.mv.einheit, mieter=self.mv.mieter, beginn=date(2027, 5, 1),
                         kaltmiete=D('1.00'))
        mv.clean()


class StaffelSperreTest(_Basis):
    """Staffeln 03-01 (1100) und 06-01 (1200); Sollstellungen Feb und Maerz (letzte Leistung bis 31.03.)."""

    def setUp(self):
        super().setUp()
        self.s_maerz = Mietstaffel.objects.create(mietvertrag=self.mv, gueltig_ab=MAERZ, kaltmiete=D('1100.00'))
        self.s_juni = Mietstaffel.objects.create(mietvertrag=self.mv, gueltig_ab=date(2027, 6, 1), kaltmiete=D('1200.00'))
        self.stelle(FEB, MAERZ)

    def stufen(self):
        return sorted((s.gueltig_ab.isoformat(), str(s.kaltmiete)) for s in self.stand().staffeln.all())

    def test_nested_unveraendert_plus_neue_kuenftige_stufe_erlaubt(self):
        resp = self.patch({'staffeln': [
            {'gueltig_ab': '2027-03-01', 'kaltmiete': '1100.00'},
            {'gueltig_ab': '2027-06-01', 'kaltmiete': '1200.00'},
            {'gueltig_ab': '2027-09-01', 'kaltmiete': '1300.00'},
        ]})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(self.stufen()), 3)

    def test_nested_kuenftige_stufe_aendern_und_loeschen_erlaubt(self):
        resp = self.patch({'staffeln': [
            {'gueltig_ab': '2027-03-01', 'kaltmiete': '1100.00'},
            {'gueltig_ab': '2027-07-01', 'kaltmiete': '1250.00'},    # Juni-Stufe ersetzt
        ]})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.stufen(), [('2027-03-01', '1100.00'), ('2027-07-01', '1250.00')])

    def test_nested_gestellte_stufe_loeschen_gesperrt(self):
        resp = self.patch({'staffeln': [{'gueltig_ab': '2027-06-01', 'kaltmiete': '1200.00'}]})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('staffeln', resp.data)
        self.assertIn('01.03.2027', resp.data['staffeln'][0])
        self.assertEqual(len(self.stufen()), 2)   # nichts geloescht

    def test_nested_alle_staffeln_loeschen_gesperrt(self):
        resp = self.patch({'staffeln': []})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(len(self.stufen()), 2)

    def test_nested_gestellte_stufe_aendern_gesperrt(self):
        resp = self.patch({'staffeln': [
            {'gueltig_ab': '2027-03-01', 'kaltmiete': '1111.00'},
            {'gueltig_ab': '2027-06-01', 'kaltmiete': '1200.00'},
        ]})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self.stufen()[0], ('2027-03-01', '1100.00'))

    def test_nested_neue_stufe_in_gestelltem_zeitraum_gesperrt(self):
        resp = self.patch({'staffeln': [
            {'gueltig_ab': '2027-02-01', 'kaltmiete': '1050.00'},
            {'gueltig_ab': '2027-03-01', 'kaltmiete': '1100.00'},
            {'gueltig_ab': '2027-06-01', 'kaltmiete': '1200.00'},
        ]})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('angelegt', resp.data['staffeln'][0])
        self.assertEqual(len(self.stufen()), 2)

    def test_nested_gestellte_stufe_verschieben_gesperrt(self):
        resp = self.patch({'staffeln': [
            {'gueltig_ab': '2027-02-01', 'kaltmiete': '1100.00'},     # 03-01 -> 02-01
            {'gueltig_ab': '2027-06-01', 'kaltmiete': '1200.00'},
        ]})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_ohne_staffeln_im_payload_bleiben_stufen(self):
        self.assertEqual(self.patch({'nebenkosten_vorauszahlung': '1.00'}).status_code, 200)
        self.assertEqual(len(self.stufen()), 2)

    def test_stufe_genau_am_ende_der_letzten_leistung(self):
        """Stufe ab 01.04. liegt nach der letzten gestellten Leistung (31.03.) und ist frei."""
        resp = self.patch({'staffeln': [
            {'gueltig_ab': '2027-03-01', 'kaltmiete': '1100.00'},
            {'gueltig_ab': '2027-04-01', 'kaltmiete': '1150.00'},
            {'gueltig_ab': '2027-06-01', 'kaltmiete': '1200.00'},
        ]})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_nach_storno_des_maerz_ist_die_maerz_stufe_wieder_frei(self):
        from apps.buchhaltung.models import MietSollstellung
        storniere_miet_sollstellung(
            MietSollstellung.objects.get(mietvertrag=self.mv, periode=MAERZ), self.user, 'x')
        resp = self.patch({'staffeln': [{'gueltig_ab': '2027-06-01', 'kaltmiete': '1200.00'}]})
        self.assertEqual(resp.status_code, 200, resp.content)   # 03-01 liegt nach Feb (28.02.)

    # -- Modell ------------------------------------------------------------

    def test_model_neue_staffel_im_gestellten_zeitraum(self):
        neu = Mietstaffel(mietvertrag=self.mv, gueltig_ab=date(2027, 2, 1), kaltmiete=D('1.00'))
        with self.assertRaises(ValidationError):
            neu.clean()

    def test_model_neue_kuenftige_staffel_frei(self):
        Mietstaffel(mietvertrag=self.mv, gueltig_ab=date(2027, 9, 1), kaltmiete=D('1.00')).clean()

    def test_model_gestellte_staffel_aendern_gesperrt_unveraendert_ok(self):
        self.s_maerz.clean()                                     # unveraendert
        self.s_maerz.kaltmiete = D('1.00')
        with self.assertRaises(ValidationError):
            self.s_maerz.clean()

    def test_model_kuenftige_staffel_in_gestellten_zeitraum_verschieben_gesperrt(self):
        self.s_juni.gueltig_ab = date(2027, 2, 1)
        with self.assertRaises(ValidationError):
            self.s_juni.clean()

    def test_model_kuenftige_staffel_aendern_frei(self):
        self.s_juni.kaltmiete = D('1.00')
        self.s_juni.clean()

    def test_model_delete_gestellte_staffel_gesperrt(self):
        with self.assertRaises(ValidationError):
            self.s_maerz.delete()
        self.assertTrue(Mietstaffel.objects.filter(pk=self.s_maerz.pk).exists())

    def test_model_delete_kuenftige_staffel_frei(self):
        self.s_juni.delete()
        self.assertFalse(Mietstaffel.objects.filter(pk=self.s_juni.pk).exists())

    def test_model_monatserster_regel_bleibt(self):
        with self.assertRaises(ValidationError):
            Mietstaffel(mietvertrag=self.mv, gueltig_ab=date(2027, 9, 15), kaltmiete=D('1.00')).clean()


class AdminSperreTest(_Basis):

    def setUp(self):
        super().setUp()
        from django.contrib.auth import get_user_model
        self.su = get_user_model().objects.create_superuser('su', 'su@example.org', 'x')
        self.request = RequestFactory().get('/')
        self.request.user = self.su
        self.s_maerz = Mietstaffel.objects.create(mietvertrag=self.mv, gueltig_ab=MAERZ, kaltmiete=D('1100.00'))
        self.s_juni = Mietstaffel.objects.create(mietvertrag=self.mv, gueltig_ab=date(2027, 6, 1), kaltmiete=D('1200.00'))
        self.stelle(FEB, MAERZ)

    def _vertragsform(self, **aenderung):
        form_klasse = MietvertragAdmin(Mietvertrag, admin.site).get_form(self.request, self.mv)
        daten = {
            'einheit': str(self.mv.einheit_id), 'mieter': str(self.mv.mieter_id),
            'beginn': '2027-01-01', 'kaltmiete': '1000.00', 'nebenkosten_vorauszahlung': '200.00',
            'umsatzsteuer_option': 'on', 'ust_satz': '19.00', 'kaution': '0', 'status': 'aktiv',
            'bk_umlage_modell': 'keine',   # Phase 6a: Pflichtfeld im Admin-Formular (Default 'keine')
        }
        daten.update(aenderung)
        return form_klasse(daten, instance=self.stand())

    def test_vertragsform_gesperrtes_feld_ungueltig(self):
        form = self._vertragsform(kaltmiete='1111.00')
        self.assertFalse(form.is_valid())
        self.assertIn('kaltmiete', form.errors)

    def test_vertragsform_nk_aenderung_gueltig(self):
        form = self._vertragsform(nebenkosten_vorauszahlung='260.00')
        self.assertTrue(form.is_valid(), form.errors)

    def _staffelformset(self, loeschen):
        formset_klasse = MietstaffelInline(Mietvertrag, admin.site).get_formset(self.request, self.stand())
        daten = {
            'staffeln-TOTAL_FORMS': '2', 'staffeln-INITIAL_FORMS': '2',
            'staffeln-MIN_NUM_FORMS': '0', 'staffeln-MAX_NUM_FORMS': '1000',
        }
        for i, s in enumerate((self.s_maerz, self.s_juni)):
            daten.update({
                f'staffeln-{i}-id': str(s.id), f'staffeln-{i}-mietvertrag': str(self.mv.id),
                f'staffeln-{i}-gueltig_ab': s.gueltig_ab.isoformat(),
                f'staffeln-{i}-kaltmiete': str(s.kaltmiete),
            })
            if s.pk == loeschen.pk:
                daten[f'staffeln-{i}-DELETE'] = 'on'
        return formset_klasse(daten, instance=self.stand())

    def test_inline_loeschen_gestellter_staffel_ungueltig(self):
        formset = self._staffelformset(self.s_maerz)
        self.assertFalse(formset.is_valid())
        self.assertIn('Zeitraum', ' '.join(formset.non_form_errors()))

    def test_inline_loeschen_kuenftiger_staffel_gueltig(self):
        formset = self._staffelformset(self.s_juni)
        self.assertTrue(formset.is_valid(), formset.errors or formset.non_form_errors())


class ObjektSperreTest(_Basis):
    """Steuerfelder des Objekts sind nach der ersten nicht stornierten Miet-Sollstellung eingefroren."""

    def patch_objekt(self, daten):
        return self.client.patch(f'/api/v1/objekte/{self.objekt.id}/', daten, format='json')

    def setUp(self):
        super().setUp()
        # Vertrag ohne Option, damit nur die Sollstellungs-Sperre (nicht die Option-Sperre) greift.
        Mietvertrag.objects.filter(pk=self.mv.pk).update(umsatzsteuer_option=False)
        self.mv = self.stand()

    def test_vor_sollstellung_frei(self):
        self.assertEqual(self.patch_objekt({'versteuerung': 'ist'}).status_code, 200)
        self.assertEqual(self.patch_objekt({'umsatzsteuer_pflichtig': False}).status_code, 200)

    def test_versteuerung_gesperrt(self):
        self.stelle(FEB)
        resp = self.patch_objekt({'versteuerung': 'ist'})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('versteuerung', resp.data)
        self.assertEqual(Objekt.objects.get(pk=self.objekt.pk).versteuerung, 'soll')

    def test_umsatzsteuer_pflichtig_gesperrt_auch_ohne_option_vertraege(self):
        self.stelle(FEB)
        resp = self.patch_objekt({'umsatzsteuer_pflichtig': False})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('umsatzsteuer_pflichtig', resp.data)
        self.assertTrue(Objekt.objects.get(pk=self.objekt.pk).umsatzsteuer_pflichtig)

    def test_gleicher_wert_und_andere_felder_frei(self):
        self.stelle(FEB)
        self.assertEqual(self.patch_objekt({'versteuerung': 'soll', 'umsatzsteuer_pflichtig': True}).status_code, 200)
        self.assertEqual(self.patch_objekt({'bezeichnung': 'Neuer Name'}).status_code, 200)

    def test_nach_storno_aller_sollstellungen_wieder_frei(self):
        ss, = self.stelle(FEB)
        storniere_miet_sollstellung(ss, self.user, 'x')
        self.assertEqual(self.patch_objekt({'versteuerung': 'ist'}).status_code, 200)

    def test_sollstellung_in_anderem_objekt_sperrt_nicht(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt, lege_wj
        anderes = lege_objekt('990408')
        lege_wj(anderes)
        self.stelle(FEB, mv=self.neuer_vertrag(objekt=anderes))
        self.assertEqual(self.patch_objekt({'versteuerung': 'ist'}).status_code, 200)

    def test_model_clean_direkt(self):
        self.stelle(FEB)
        objekt = Objekt.objects.get(pk=self.objekt.pk)
        objekt.versteuerung = 'ist'
        with self.assertRaises(ValidationError) as ctx:
            objekt.clean()
        self.assertIn('versteuerung', ctx.exception.message_dict)
