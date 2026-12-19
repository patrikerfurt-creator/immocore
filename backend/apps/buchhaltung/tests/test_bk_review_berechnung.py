"""Architekten-Review 6b: steuerfrei behandelter Vertrag mit USt in den Vorauszahlungen (W2), strenge Betraege, Verbrauch ohne Zwischenablesung,
konsistente Anzeige ``wert_gesamt`` (NITs)."""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.buchhaltung.models import MietBKAbrechnung, MietBKKostenposition, MietBKMieterabrechnung
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_vorauszahlung_service as vorauszahlung
from apps.buchhaltung.tests.bk_abrechnung_basis import BIS, D, VON
from apps.buchhaltung.tests.bk_basis import lege_vs
from apps.buchhaltung.tests.bk_berechnung_basis import BerechnungsBasis
from apps.objekte.models import EinheitVerbrauch, Objekt

BASIS = '/api/v1'
BEGR = 'Vorauszahlungen aus dem Altsystem laut Mieterkonto'


class SteuerfreiMitVzUstBasis(BerechnungsBasis):
    """Vertrag mit USt-Option, Vorauszahlungen MIT USt gestellt (Objekt war steuerpflichtig), danach wird das Objekt als nicht steuerpflichtig gefuehrt."""

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1, art='gewerbe', option=True, nk='100.00')
        self.v2 = self.vertrag_abr(self.e2)
        self.vorauszahlungen_stellen(self.v1, 1, 12)                          # 1200,00 netto + 228,00 USt
        self.abr = self.abrechnung()
        self.position(self.abr, '2000.00', '380.00', 'einheiten')              # je Einheit 1000 + 190 = 1190 brutto

    def objekt_steuerfrei(self):
        Objekt.objects.filter(pk=self.objekt.pk).update(umsatzsteuer_pflichtig=False)
        self.objekt.refresh_from_db()
        self.abr.refresh_from_db()


class SteuerfreiBehandeltMitVzUstTest(SteuerfreiMitVzUstBasis):
    """W2: Ergebnis = Kosten brutto - (VZ netto + VZ USt + Altsystem netto + Altsystem USt); keine weitere USt."""

    def test_steuerpflichtiger_gegenprobe_bleibt_netto_gerechnet(self):
        m = self.mieter_von(self.rechne(self.abr), self.v1)
        self.assertEqual((m.kosten_netto, m.kosten_ust, m.vz_soll_netto, m.vz_soll_ust), (D('1000.00'), D('190.00'), D('1200.00'), D('228.00')))
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto), (D('-200.00'), D('-38.00'), D('-238.00')))

    def test_objekt_nicht_steuerpflichtig_vz_ust_mindert_die_brutto_kosten(self):
        self.objekt_steuerfrei()
        e = self.rechne(self.abr)
        m = self.mieter_von(e, self.v1)
        self.assertEqual((m.umsatzsteuer_option, m.ust_satz), (False, D('0.00')))
        self.assertEqual((m.kosten_netto, m.kosten_ust, m.kosten_brutto), (D('1190.00'), D('0.00'), D('1190.00')))
        self.assertEqual((m.vz_soll_netto, m.vz_soll_ust), (D('1200.00'), D('228.00')))
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto), (D('-238.00'), D('0.00'), D('-238.00')))     # 1190 - (1200 + 228) = -238
        self.assertEqual(m.richtung, 'erstattung')

    def test_ergebnis_ist_nicht_mehr_nur_netto_minus_netto(self):
        """Vor der Korrektur: 1190 - 1200 = -10 (die USt der Vorauszahlungen blieb unberuecksichtigt)."""
        self.objekt_steuerfrei()
        m = self.mieter_von(self.rechne(self.abr), self.v1)
        self.assertNotEqual(m.ergebnis_netto, m.kosten_netto - m.vz_soll_netto)

    def test_satz_null_gleich_behandelt(self):
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.filter(pk=self.v1.pk).update(ust_satz=D('0.00'))
        m = self.mieter_von(self.rechne(self.abr), self.v1)
        self.assertEqual((m.umsatzsteuer_option, m.ergebnis_ust), (False, D('0.00')))
        self.assertEqual(m.ergebnis_netto, m.kosten_brutto - (m.vz_soll_netto + m.vz_soll_ust))

    def test_altsystem_ust_wird_ebenfalls_brutto_angerechnet(self):
        self.objekt_steuerfrei()
        MietBKAbrechnung.objects.filter(pk=self.abr.pk).update(altsystem_vz={
            str(self.v1.pk): {'netto': '100.00', 'ust': '19.00', 'begruendung': BEGR},
        })
        self.abr.refresh_from_db()
        m = self.mieter_von(self.rechne(self.abr), self.v1)
        self.assertEqual((m.vz_altsystem_netto, m.vz_altsystem_ust), (D('100.00'), D('19.00')))
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto), (D('-357.00'), D('0.00'), D('-357.00')))    # 1190 - (1200+228+100+19)

    def test_warnung_wenn_ein_steuerfreier_vertrag_ust_in_den_vorauszahlungen_hat(self):
        self.objekt_steuerfrei()
        e = self.rechne(self.abr)
        w = [h for h in e.hinweise if h['code'] == 'vz_ust_bei_steuerfreiem_vertrag']
        self.assertEqual((len(w), w[0]['schwere'], w[0]['mietvertrag_id']), (1, 'warnung', self.v1.pk))
        self.assertIn('228,00', w[0]['meldung'])
        self.assertIn('ust_vertrag_ohne_satz', self.codes(e.hinweise))           # die bekannte Warnung bleibt daneben bestehen
        self.assertEqual(self.hindernis_codes(e.hinweise), [])

    def test_keine_warnung_beim_steuerpflichtigen_vertrag_mit_vz_ust(self):
        e = self.rechne(self.abr)
        self.assertNotIn('vz_ust_bei_steuerfreiem_vertrag', self.codes(e.hinweise))

    def test_steuerfreier_vertrag_ohne_option_ohne_vz_ust_keine_warnung(self):
        self.vorauszahlungen_stellen(self.v2, 1, 3)
        self.assertNotIn('vz_ust_bei_steuerfreiem_vertrag', self.codes(self.rechne(self.abr).hinweise))

    def test_berechnen_speichert_konsistent_und_haelt_die_datenbankregel(self):
        self.objekt_steuerfrei()
        self.berechne(self.abr)
        g = self.gespeichert(self.abr, self.v1)
        self.assertEqual((g.ergebnis_netto, g.ergebnis_ust, g.ergebnis_brutto, g.umsatzsteuer_option), (D('-238.00'), D('0.00'), D('-238.00'), False))

    def test_datenbankregel_lehnt_die_alte_formel_ab(self):
        self.objekt_steuerfrei()
        self.berechne(self.abr)
        g = self.gespeichert(self.abr, self.v1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietBKMieterabrechnung.objects.filter(pk=g.pk).update(ergebnis_netto=D('-10.00'), ergebnis_brutto=D('-10.00'))


class AltsystemSteuerpflichtPruefungTest(SteuerfreiMitVzUstBasis):
    """W2: die Altsystem-Pruefung nutzt ``_steuerpflichtig(vertrag, objekt)`` statt der rohen Option am Vertrag."""

    def test_ust_bei_steuerpflichtigem_vertrag_erlaubt(self):
        vorauszahlung.setze_altsystem_vorauszahlung(self.v1, D('100.00'), D('19.00'), BEGR, self.user, abrechnung=self.abr)
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.altsystem_vz[str(self.v1.pk)]['ust'], '19.00')

    def test_option_aber_objekt_nicht_steuerpflichtig_ust_abgelehnt(self):
        self.objekt_steuerfrei()
        with self.assertRaisesMessage(ValidationError, 'steuerfrei abgerechnet'):
            vorauszahlung.setze_altsystem_vorauszahlung(self.v1, D('100.00'), D('19.00'), BEGR, self.user, abrechnung=self.abr)
        vorauszahlung.setze_altsystem_vorauszahlung(self.v1, D('100.00'), D('0.00'), BEGR, self.user, abrechnung=self.abr)      # ohne USt geht es

    def test_option_aber_satz_null_ust_abgelehnt(self):
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.filter(pk=self.v1.pk).update(ust_satz=D('0.00'))
        with self.assertRaises(ValidationError):
            vorauszahlung.setze_altsystem_vorauszahlung(self.v1, D('100.00'), D('19.00'), BEGR, self.user, abrechnung=self.abr)

    def test_vertrag_ohne_option_ust_abgelehnt(self):
        with self.assertRaises(ValidationError):
            vorauszahlung.setze_altsystem_vorauszahlung(self.v2, D('100.00'), D('19.00'), BEGR, self.user, abrechnung=self.abr)


class StrengeBetraegeTest(BerechnungsBasis):
    """NIT: mehr als zwei Nachkommastellen werden abgelehnt statt still gerundet; negative/riesige/unlesbare Werte sind Validierungsfehler."""

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1)
        self.v2 = self.vertrag_abr(self.e2)
        self.abr = self.abrechnung()
        self.p = self.position(self.abr, '1000.00', '0.00', 'extern', 'heizung', bezeichnung='Heizkosten', quelle='extern_heizkosten')

    def setze(self, netto, brutto=None):
        brutto = netto if brutto is None else brutto
        return berechnung.setze_externe_verteilung(
            self.p, {str(self.v1.pk): {'betrag_netto': netto, 'betrag_brutto': brutto}}, self.user, 'Heizkostenabrechnung des Messdienstes',
        )

    def test_drei_nachkommastellen_abgelehnt(self):
        for wert in ('10.001', '10.005', '0.999', 10.001, Decimal('10.123')):
            with self.assertRaisesMessage(ValidationError, 'Nachkommastellen'):
                self.setze(wert)
        self.assertNotIn('externe_verteilung', MietBKKostenposition.objects.get(pk=self.p.pk).herkunft)

    def test_gueltige_schreibweisen(self):
        for wert in ('10', '10.0', '10.00', '10.500', 10, Decimal('10.50'), '1e1', '1E+1'):
            self.setze(wert)

    def test_unlesbar_riesig_unendlich_abgelehnt(self):
        for wert in ('abc', '', None, 'NaN', 'Infinity', '-Infinity', '1e30', '1e12', '999999999999.00', {'x': 1}, [1]):
            with self.assertRaises(ValidationError, msg=repr(wert)):
                self.setze(wert)

    def test_negativ_bei_positiver_position_abgelehnt(self):
        with self.assertRaises(ValidationError):
            self.setze('-5.00')

    def test_manuelle_position_lehnt_drei_nachkommastellen_ab(self):
        with self.assertRaises(ValidationError) as ctx:
            service.lege_kostenposition_manuell_an(self.abr, self.art('hauswart'), '', 'Hauswart', '10.005', '0', 'flaeche', 'Test-Position fuer Betrag', 'manuell', self.user)
        self.assertIn('betrag_netto', ctx.exception.message_dict)
        self.assertEqual(MietBKKostenposition.objects.filter(abrechnung=self.abr).count(), 1)

    def test_altsystem_service_lehnt_drei_nachkommastellen_und_negative_ab(self):
        for netto, ust in (('5.123', '0'), ('5.00', '0.001'), ('-5.00', '0'), ('1e30', '0'), ('NaN', '0')):
            with self.assertRaises(ValidationError, msg=(netto, ust)):
                vorauszahlung.setze_altsystem_vorauszahlung(self.v2, netto, ust, BEGR, self.user, abrechnung=self.abr)
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.altsystem_vz, {})

    def test_altsystem_gueltig(self):
        vorauszahlung.setze_altsystem_vorauszahlung(self.v2, '5.10', '0', BEGR, self.user, abrechnung=self.abr)
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.altsystem_vz[str(self.v2.pk)]['netto'], '5.10')


class StrengeBetraegeApiTest(BerechnungsBasis):

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1)
        self.abr = self.abrechnung()
        self.p = self.position(self.abr, '1000.00', '0.00', 'extern', 'heizung', bezeichnung='Heizkosten', quelle='extern_heizkosten')

    def extern(self, netto, brutto=None):
        url = f'{BASIS}/bk/abrechnungen/{self.abr.pk}/kostenpositionen/{self.p.pk}/externe-verteilung/'
        brutto = netto if brutto is None else brutto
        return self.client.post(url, {'verteilung': {str(self.v1.pk): {'betrag_netto': netto, 'betrag_brutto': brutto}}, 'begruendung': 'Messdienst 2027 laut Abrechnung'}, format='json')

    def test_externe_verteilung_400_bei_ungueltigen_werten(self):
        for wert in ('10.001', '-5.00', '1e30', 'abc', 'NaN', '999999999999999.00'):
            r = self.extern(wert)
            self.assertEqual(r.status_code, 400, (wert, r.data))
        self.assertEqual(self.extern('10.00').status_code, 200)

    def test_altsystem_400_bei_ungueltigen_werten(self):
        url = f'{BASIS}/bk/abrechnungen/{self.abr.pk}/altsystem-vorauszahlung/'
        for netto in ('5.123', '-5.00', '1e30', 'abc', '999999999999999.00'):
            r = self.client.post(url, {'mietvertrag': str(self.v1.pk), 'netto': netto, 'ust': '0', 'begruendung': BEGR}, format='json')
            self.assertEqual(r.status_code, 400, (netto, r.data))
        self.assertEqual(self.client.post(url, {'mietvertrag': str(self.v1.pk), 'netto': '5.10', 'ust': '0', 'begruendung': BEGR}, format='json').status_code, 200)


class VerbrauchZwischenablesungTest(BerechnungsBasis):
    """NIT (N7): Verbrauchsschluessel mit Werten und Nutzerwechsel in einer Einheit -> Warnung."""

    def setUp(self):
        super().setUp()
        lege_vs(self.objekt, '140', 'Waerme', 'verbrauch')
        for einheit, wert in ((self.e1, 30), (self.e2, 70)):
            EinheitVerbrauch.objects.create(wirtschaftsjahr=self.wj, einheit=einheit, vs_code='140', wert=D(wert))

    def warnungen(self, e):
        return [h for h in e.hinweise if h['code'] == 'verbrauch_ohne_zwischenablesung']

    def test_mieterwechsel_in_einer_einheit_warnt(self):
        self.vertrag_abr(self.e1, beginn=date(2027, 1, 1), ende=date(2027, 6, 30))
        self.vertrag_abr(self.e1, beginn=date(2027, 7, 1))
        self.vertrag_abr(self.e2)
        abr = self.abrechnung()
        p = self.position(abr, '1000.00', '0.00', 'verbrauch', 'wasserversorgung')
        w = self.warnungen(self.rechne(abr))
        self.assertEqual((len(w), w[0]['schwere'], w[0]['kostenposition_id'], w[0]['einheiten']), (1, 'warnung', p.pk, ['1']))
        self.assertIn('Zwischenablesung', w[0]['meldung'])

    def test_leerstand_in_der_einheit_warnt(self):
        self.vertrag_abr(self.e1, beginn=date(2027, 1, 1), ende=date(2027, 6, 30))
        self.vertrag_abr(self.e2)
        abr = self.abrechnung()
        self.position(abr, '1000.00', '0.00', 'verbrauch', 'wasserversorgung')
        self.assertEqual(len(self.warnungen(self.rechne(abr))), 1)

    def test_ohne_wechsel_keine_warnung(self):
        self.vertrag_abr(self.e1)
        self.vertrag_abr(self.e2)
        abr = self.abrechnung()
        self.position(abr, '1000.00', '0.00', 'verbrauch', 'wasserversorgung')
        self.assertEqual(self.warnungen(self.rechne(abr)), [])

    def test_personenwechsel_im_selben_vertrag_ist_kein_nutzerwechsel(self):
        from apps.personen.models import MietvertragPersonen
        v1 = self.vertrag_abr(self.e1)
        self.vertrag_abr(self.e2)
        MietvertragPersonen.objects.create(vertrag=v1, gueltig_ab=date(2027, 7, 1), anzahl=3)
        abr = self.abrechnung()
        self.position(abr, '1000.00', '0.00', 'verbrauch', 'wasserversorgung')
        self.assertEqual(self.warnungen(self.rechne(abr)), [])

    def test_andere_schluessel_warnen_nicht(self):
        self.vertrag_abr(self.e1, beginn=date(2027, 1, 1), ende=date(2027, 6, 30))
        self.vertrag_abr(self.e1, beginn=date(2027, 7, 1))
        abr = self.abrechnung()
        self.position(abr, '1000.00', '0.00', 'flaeche')
        self.assertEqual(self.warnungen(self.rechne(abr)), [])

    def test_warnung_blockiert_nicht(self):
        self.vertrag_abr(self.e1, beginn=date(2027, 1, 1), ende=date(2027, 6, 30))
        self.vertrag_abr(self.e1, beginn=date(2027, 7, 1))
        self.vertrag_abr(self.e2)
        abr = self.abrechnung()
        self.position(abr, '1000.00', '0.00', 'verbrauch', 'wasserversorgung')
        self.assertEqual(self.berechne(abr).status, 'berechnet')
        self.assertIn('verbrauch_ohne_zwischenablesung', [h['code'] for h in abr.hinweise])


class WertGesamtAnzeigeTest(BerechnungsBasis):
    """NIT: ``wert_gesamt`` ist die Summe der Gewichte, damit ``wert_nutzer / wert_gesamt = anteil`` auch bei unterjaehrigem Wechsel gilt."""

    def test_wert_nutzer_durch_wert_gesamt_ist_der_anteil(self):
        self.vertrag_abr(self.e1, beginn=date(2027, 1, 1), ende=date(2027, 6, 30))
        self.vertrag_abr(self.e1, beginn=date(2027, 7, 1))
        self.vertrag_abr(self.e2, beginn=date(2027, 3, 1))
        abr = self.abrechnung()
        self.position(abr, '1000.00', '0.00', 'flaeche')
        self.position(abr, '500.00', '0.00', 'mea', 'hauswart', bezeichnung='nach MEA')
        e = self.rechne(abr)
        gesehen = 0
        for m in e.mieter:
            for p in m.positionen:
                a = p.anteil
                self.assertLess(abs(a.wert_nutzer / a.wert_gesamt - a.anteil), Decimal('0.00001'), (m.mietvertrag.vertragsnummer, a))
                gesehen += 1
        self.assertGreaterEqual(gesehen, 6)

    def test_personentage_unveraendert_summe_der_personentage(self):
        self.vertrag_abr(self.e1, personen=2)
        self.vertrag_abr(self.e2, personen=3)
        abr = self.abrechnung()
        self.position(abr, '1000.00', '0.00', 'personen')
        e = self.rechne(abr)
        a = e.mieter[0].positionen[0].anteil
        self.assertEqual(a.wert_gesamt, Decimal(5 * 365))
