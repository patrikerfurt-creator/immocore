"""Phase 6c-4: Sperre des Mietvertrags nach VERBUCHTER BK-Abrechnung (``bk_vertrag.bk_verbucht_sperrfehler``): Einheit, Beginn, USt-Option, USt-Satz (jede Aenderung)
und das Vertragsende (nur Verschiebung auf/vor das Zeitraumende gesperrt). Aufrufstellen: ``Mietvertrag.clean`` (damit Serializer und Admin-ModelForm), Admin-Readonly.

Zeitraum der Abrechnung 2027 (01.01.-31.12.2027); Verbuchen 15.01.2028.
"""
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.forms import modelform_factory
from django.test import SimpleTestCase

from apps.buchhaltung.models import MietBKAbrechnung
from apps.buchhaltung.tests.bk_korrektur_basis import D2, KorrekturBasis
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.personen.models import Mietvertrag
from apps.personen.serializers import MietvertragSerializer
from apps.personen.services import bk_vertrag

GESPERRT = ('beginn', 'umsatzsteuer_option', 'ust_satz')


class SperreBasis(KorrekturBasis):

    def frisch(self, v=None):
        return Mietvertrag.objects.get(pk=(v or self.v1).pk)

    def fehler(self, v):
        return bk_vertrag.bk_verbucht_sperrfehler(v)


class SperreNachVerbuchenTest(SperreBasis):

    def setUp(self):
        super().setUp()
        self.abr = self.verbuchte_v1()

    def test_unveraendert_kein_fehler(self):
        self.assertEqual(self.fehler(self.frisch()), {})

    def test_beginn(self):
        v = self.frisch()
        v.beginn = date(2026, 12, 1)
        self.assertEqual(set(self.fehler(v)), {'beginn'})
        self.assertIn('2027', self.fehler(v)['beginn'])

    def test_umsatzsteuer_option(self):
        v = self.frisch()
        v.umsatzsteuer_option = not v.umsatzsteuer_option
        self.assertEqual(set(self.fehler(v)), {'umsatzsteuer_option'})

    def test_ust_satz(self):
        v = self.frisch()
        v.ust_satz = Decimal('7.00')
        self.assertEqual(set(self.fehler(v)), {'ust_satz'})

    def test_einheit(self):
        v = self.frisch()
        v.einheit = self.e2 if v.einheit_id == self.e1.pk else self.e1
        self.assertEqual(set(self.fehler(v)), {'einheit'})

    def test_auch_der_zweite_vertrag_der_abrechnung_ist_gesperrt(self):
        v2 = self.frisch(self.v2)
        v2.beginn = date(2026, 12, 1)
        self.assertEqual(set(self.fehler(v2)), {'beginn'})

    def test_neuer_vertrag_nie_gesperrt(self):
        neu = Mietvertrag(einheit=self.e1, mieter=self.v1.mieter, beginn=date(2029, 1, 1), kaltmiete=1)
        self.assertEqual(self.fehler(neu), {})

    # --- Vertragsende -------------------------------------------------------------------------
    def test_ende_auf_oder_vor_zeitraumende_gesperrt(self):
        for ende in (date(2027, 12, 31), date(2027, 6, 30)):
            v = self.frisch()
            v.ende = ende
            self.assertEqual(set(self.fehler(v)), {'ende'}, ende)

    def test_ende_nach_zeitraumende_erlaubt(self):
        v = self.frisch()
        v.ende = date(2028, 3, 31)
        self.assertEqual(self.fehler(v), {})

    def test_ende_weiter_nach_hinten_erlaubt_und_nach_vorne_ueber_zeitraumende_erlaubt(self):
        QuerySet(Mietvertrag).filter(pk=self.v1.pk).update(ende=date(2028, 3, 31))
        v = self.frisch()
        v.ende = date(2028, 6, 30)
        self.assertEqual(self.fehler(v), {})
        v.ende = date(2028, 1, 31)
        self.assertEqual(self.fehler(v), {})

    def test_ende_von_nach_auf_vor_zeitraumende_gesperrt(self):
        QuerySet(Mietvertrag).filter(pk=self.v1.pk).update(ende=date(2028, 3, 31))
        v = self.frisch()
        v.ende = date(2027, 12, 31)
        self.assertEqual(set(self.fehler(v)), {'ende'})

    def test_ende_entfernt_bei_altem_ende_vor_zeitraumende_gesperrt(self):
        QuerySet(Mietvertrag).filter(pk=self.v1.pk).update(ende=date(2027, 9, 30))
        v = self.frisch()
        v.ende = None
        self.assertEqual(set(self.fehler(v)), {'ende'})


class SperreKetteTest(SperreBasis):
    """Massgeblich ist die AKTIVE feste Version der Kette (nicht die ersetzte V1); nach dem Storno der Kette ist alles frei."""

    def test_entwurf_und_geprueft_sperren_nicht(self):
        self.szenario()
        v = self.frisch()
        v.beginn = date(2026, 12, 1)
        self.assertEqual(self.fehler(v), {})

    def test_ersetzte_vorversion_ohne_aktive_nachfolgerin_sperrt_nicht(self):
        abr = self.verbuchte_v1()
        self.setze_fest(abr, 'ersetzt')
        v = self.frisch()
        v.beginn = date(2026, 12, 1)
        self.assertEqual(self.fehler(v), {})

    def test_aktive_korrekturversion_sperrt(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        self.verbuchte_v2(v1, datum=D2)
        self.assertEqual(MietBKAbrechnung.objects.get(pk=v1.pk).status, 'ersetzt')
        v = self.frisch()
        v.beginn = date(2026, 12, 1)
        self.assertEqual(set(self.fehler(v)), {'beginn'})

    def test_versendet_sperrt(self):
        abr = self.verbuchte_v1()
        self.setze_fest(abr, 'versendet')
        v = self.frisch()
        v.ust_satz = Decimal('7.00')
        self.assertEqual(set(self.fehler(v)), {'ust_satz'})

    def test_frei_nach_storno_der_kette(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        v2 = self.verbuchte_v2(v1, datum=D2)
        verbuchung.storniere_abrechnung(v2.pk, self.user, 'Falsche Kosten erfasst')
        v = self.frisch()
        v.beginn = date(2026, 12, 1)
        v.ust_satz = Decimal('7.00')
        v.ende = date(2027, 6, 30)
        self.assertEqual(self.fehler(v), {})


class SperreAufrufstellenTest(SperreBasis):
    """``Mietvertrag.clean`` ist die einzige Aufrufstelle; Serializer (merged.clean) und Admin-ModelForm laufen darueber."""

    def setUp(self):
        super().setUp()
        self.verbuchte_v1()

    def test_clean(self):
        v = self.frisch()
        v.beginn = date(2026, 12, 1)
        with self.assertRaises(ValidationError) as ctx:
            v.clean()
        self.assertIn('beginn', ctx.exception.message_dict)

    def test_clean_ohne_aenderung_ok(self):
        self.frisch().clean()

    def test_serializer_lehnt_ab(self):
        ser = MietvertragSerializer(self.frisch(), data={'beginn': '2026-12-01'}, partial=True)
        self.assertFalse(ser.is_valid())
        self.assertIn('beginn', ser.errors)

    def test_serializer_ende_nach_zeitraumende_ok_und_davor_abgelehnt(self):
        ok = MietvertragSerializer(self.frisch(), data={'ende': '2028-03-31'}, partial=True)
        self.assertTrue(ok.is_valid(), ok.errors)
        schlecht = MietvertragSerializer(self.frisch(), data={'ende': '2027-06-30'}, partial=True)
        self.assertFalse(schlecht.is_valid())
        self.assertIn('ende', schlecht.errors)

    def test_serializer_unveraenderte_werte_ok(self):
        v = self.frisch()
        ser = MietvertragSerializer(v, data={'beginn': v.beginn.isoformat(), 'ust_satz': str(v.ust_satz)}, partial=True)
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_admin_modelform_lehnt_ab(self):
        formklasse = modelform_factory(Mietvertrag, fields=['beginn', 'ende'])
        v = self.frisch()
        form = formklasse({'beginn': '2026-12-01', 'ende': ''}, instance=v)
        self.assertFalse(form.is_valid())
        self.assertIn('beginn', form.errors)

    def test_admin_readonly_felder(self):
        from django.contrib import admin as dj_admin
        from django.test import RequestFactory

        from apps.personen.admin import MietvertragAdmin

        request = RequestFactory().get('/')
        request.user = self.user
        admin_instanz = MietvertragAdmin(Mietvertrag, dj_admin.site)
        gesperrt = admin_instanz.get_readonly_fields(request, self.frisch())
        for feld in ('einheit',) + GESPERRT:
            self.assertIn(feld, gesperrt)
        self.assertNotIn('ende', gesperrt)

    def test_admin_readonly_nicht_bei_neuem_vertrag(self):
        from django.contrib import admin as dj_admin
        from django.test import RequestFactory

        from apps.personen.admin import MietvertragAdmin

        request = RequestFactory().get('/')
        request.user = self.user
        gesperrt = MietvertragAdmin(Mietvertrag, dj_admin.site).get_readonly_fields(request, Mietvertrag(einheit=self.e1))
        self.assertNotIn('beginn', gesperrt)


class ObjektSperreTest(SperreBasis):
    """Fundstelle ``Objekt._hat_miet_sollstellungen``: Steuerpflicht und Versteuerungsart des Objekts sind auch nach einer VERBUCHTEN BK-Abrechnung gesperrt."""

    def objekt_frisch(self):
        from apps.objekte.models import Objekt
        return Objekt.objects.get(pk=self.objekt.pk)

    def test_entwurf_und_geprueft_sperren_nicht(self):
        self.szenario()
        o = self.objekt_frisch()
        o.versteuerung = 'ist' if o.versteuerung == 'soll' else 'soll'
        o.clean()

    def test_nach_verbuchen_gesperrt(self):
        self.verbuchte_v1()
        o = self.objekt_frisch()
        o.versteuerung = 'ist' if o.versteuerung == 'soll' else 'soll'
        with self.assertRaises(ValidationError) as ctx:
            o.clean()
        self.assertIn('versteuerung', ctx.exception.message_dict)
        self.assertIn('verbuchte Betriebskostenabrechnung', ctx.exception.message_dict['versteuerung'][0])

    def test_unveraendert_ok_und_andere_felder_frei(self):
        self.verbuchte_v1()
        o = self.objekt_frisch()
        o.clean()

    def test_frei_nach_storno(self):
        abr = self.verbuchte_v1()
        self.heute.return_value = D2
        verbuchung.storniere_abrechnung(abr.pk, self.user, 'Falsche Kosten erfasst')
        o = self.objekt_frisch()
        o.versteuerung = 'ist' if o.versteuerung == 'soll' else 'soll'
        o.clean()


class SchreibwegeWachtestTest(SimpleTestCase):
    """Review W2: Alle Schreibwege auf gesperrte Vertragsfelder (einheit, beginn, ende, status, umsatzsteuer_option, ust_satz) laufen ueber ``Mietvertrag.clean()``
    (Serializer, Admin-ModelForm, Wizard-Anlage) - ``save()`` ruft ``clean()`` NICHT selbst auf. Dieser Waechter faellt auf, wenn jemand einen Weg am ``clean()`` vorbei
    baut (``QuerySet.update``/``bulk_update`` auf ``Mietvertrag`` bzw. direkte Zuweisung an eine Vertrags-Instanz ausserhalb der bekannten Stellen)."""

    ERLAUBT_UPDATE = {('apps/buchhaltung/services/miet_kaution_service.py', 'update(kaution=')}          # Feld ``kaution``: nicht gesperrt

    @staticmethod
    def quelldateien():
        wurzel = Path(__file__).resolve().parents[3]
        for pfad in (wurzel / 'apps').rglob('*.py'):
            teile = pfad.relative_to(wurzel).parts
            if 'tests' in teile or 'migrations' in teile or pfad.name.startswith('test_') or pfad.name in ('tests.py',):
                continue
            yield pfad.relative_to(wurzel).as_posix(), pfad.read_text(encoding='utf-8')

    def test_kein_update_oder_bulk_update_auf_mietvertrag(self):
        muster = re.compile(r'Mietvertrag\.objects[^\n]*\.(update|bulk_update)\(([^)\n]*)|Mietvertrag\.objects\.bulk_update')
        funde, gesehen = [], 0
        for pfad, text in self.quelldateien():
            gesehen += 1
            for treffer in muster.finditer(text):
                if (pfad, f'{treffer.group(1)}({treffer.group(2)[:8]}') not in self.ERLAUBT_UPDATE:
                    funde.append((pfad, treffer.group(0)))
        self.assertGreater(gesehen, 100)                                                  # der Waechter sieht den Quelltext wirklich
        self.assertEqual(funde, [], 'Schreibweg auf Mietvertrag am clean() vorbei: bk_verbucht_sperrfehler(vertrag) aufrufen oder hier begruendet erlauben')

    def test_keine_direkte_zuweisung_an_gesperrte_felder_ausserhalb_von_serializer_admin(self):
        muster = re.compile(r'\b(?:mietvertrag|vertrag|mv)\.(?:ende|status|einheit|einheit_id|beginn|umsatzsteuer_option|ust_satz)\s*=[^=]')
        funde = [pfad for pfad, text in self.quelldateien() if muster.search(text)]
        self.assertEqual(funde, [])
