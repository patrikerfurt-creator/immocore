"""Phase 6c-4: Folgestellen mit Typlisten - Kontoauszug, OP-Liste (+CSV), Serializer/REST, Mahn-Info-Zeile (KeyError-Schutz) sowie die AUSSCHLUESSE: ohne vermerkten Versand
kein Mahnkandidat (mit Versand und ueberfaellig ist die Nachzahlung mahnbar - siehe ``test_bk_mahnbarkeit``), nie Verzugszinsen, Kuendigungsschwelle, Lastschrift; Mietlauf; Tilgung (TILGUNGSSTUFE_JE_TYP).

Jede Fundstelle der Typliste (``saldovortrag|TYP_MIETE|typ__in|typ='miete'|NEBENFORDERUNG_BA|nebenforderung_text``) hat hier mindestens einen Test.
"""
from datetime import date
from unittest import mock

from django.test import override_settings

from apps.buchhaltung.models import Basiszinssatz, MahnEinstellung, MietSollstellung
from apps.buchhaltung.services import miet_lastschrift_service as lastschrift
from apps.buchhaltung.services import miet_mahnwesen as mahnwesen
from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services import miet_verzugszins_service as verzug
from apps.buchhaltung.services.miet_op_service import offene_posten_csv, offene_posten_miete
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D1, D2, KorrekturBasis
from apps.buchhaltung.tests.bk_verbuchen_basis import V2_ALT_GS
from apps.konten.services.personenkonto_service import baue_kontoauszug
from apps.personen.models import Mietvertrag

HEUTE_MIETE = date(2027, 12, 15)


class TypBasis(KorrekturBasis):

    def bk_nz(self, vertrag=None):
        return self.sollstellungen(vertrag or self.v1)[0]

    def miete(self, periode, heute=HEUTE_MIETE):
        """Miet-Sollstellung (typ 'miete') fuer V1 mit der Periode; V1 bekommt 200 Nebenkosten-Vorauszahlung."""
        Mietvertrag.objects.filter(pk=self.v1.pk).update(nebenkosten_vorauszahlung=D('0.00'))
        self.v1.refresh_from_db()
        with mock.patch('apps.buchhaltung.services.miet_sollstellung_service._heute', return_value=heute):
            return ss_service.legt_miet_sollstellung_an(self.v1, periode, user=self.user)


class KontoauszugTest(TypBasis):

    def test_nachzahlung_zeile_mit_text_datum_und_saldo(self):
        self.verbuchte_v1()
        ka = baue_kontoauszug(self.v1.personenkonto)
        (z,) = ka['positionen']
        self.assertEqual((z['sollstellungs_typ'], z['buchungstext'], z['buchungsdatum']), ('bk_abrechnung', 'BK-Nachzahlung 01.01.2027–31.12.2027', '2028-01-15'))
        self.assertEqual((z['soll'], z['netto'], z['ust'], z['brutto'], z['storniert']), (238.0, 200.0, 38.0, 238.0, False))
        self.assertEqual(ka['saldo_gesamt'], -238.0)

    def test_korrekturversion_im_text(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        self.verbuchte_v2(v1, datum=D2)
        texte = [p['buchungstext'] for p in baue_kontoauszug(self.v1.personenkonto)['positionen']]
        self.assertEqual(texte, ['BK-Nachzahlung 01.01.2027–31.12.2027', 'BK-Nachzahlung 01.01.2027–31.12.2027 (Korrektur v2)'])

    def test_gutschrift_steuerpflichtig_haben_brutto_und_saldo(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuche(abr, D1)
        ka = baue_kontoauszug(self.v1.personenkonto)
        (z,) = ka['positionen']
        self.assertEqual((z['typ'], z['quelle'], z['buchungstext'], z['haben'], z['soll']), ('buchung', 'bk_erstattung', 'BK-Erstattung 01.01.2027–31.12.2027', 178.5, None))
        self.assertEqual(ka['saldo_gesamt'], 178.5)
        self.assertEqual(ka['saldo_gesamt'], float(self.pk_saldo(self.v1)))          # Kontoauszug und Hauptbuch stimmen ueberein

    def test_gutschrift_steuerfrei(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuche(abr, D1)
        ka = baue_kontoauszug(self.v2.personenkonto)
        self.assertEqual((ka['positionen'][0]['haben'], ka['saldo_gesamt']), (70.0, 70.0))

    def test_stornierte_nachzahlung_bleibt_sichtbar_ohne_saldo(self):
        from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
        abr = self.verbuchte_v1()
        self.heute.return_value = D2
        verbuchung.storniere_abrechnung(abr.pk, self.user, 'Falsche Kosten erfasst')
        ka = baue_kontoauszug(self.v1.personenkonto)
        self.assertEqual([(p['storniert'], p['buchungstext']) for p in ka['positionen']], [(True, 'BK-Nachzahlung 01.01.2027–31.12.2027')])
        self.assertEqual(ka['saldo_gesamt'], 0.0)

    def test_nachzahlung_nach_zahlung_saldo_null(self):
        self.verbuchte_v1()
        self.heute.return_value = D2
        self.zahl_ss(self.bk_nz(), D2)
        self.assertEqual(baue_kontoauszug(self.v1.personenkonto)['saldo_gesamt'], 0.0)

    def test_rest_kontoauszug_antwortet_200(self):
        abr = self.verbuchte_v1()
        r = self.client.get(f'/api/v1/personenkonten/{self.v1.personenkonto.pk}/kontoauszug/')
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r.content))
        self.assertEqual(r.data['positionen'][0]['buchungstext'], 'BK-Nachzahlung 01.01.2027–31.12.2027')
        self.assertIsNotNone(abr)


class SaldenUebersichtTest(TypBasis):
    """Fundstelle ``saldi_je_personenkonto``: die BK-Nachzahlung zaehlt als offene Forderung des Mieterkontos (Anzeige), kein Fehler."""

    def test_saldo_je_personenkonto(self):
        from apps.konten.services.personenkonto_service import saldi_je_personenkonto
        self.verbuchte_v1()
        ergebnis = saldi_je_personenkonto([self.v1.personenkonto])
        self.assertEqual(len(ergebnis), 1)


class OpListeTest(TypBasis):

    def test_op_liste_mit_typ(self):
        self.verbuchte_v1()
        op = offene_posten_miete(self.objekt, date(2028, 3, 1))
        p1 = next(p for p in op['posten'] if p['mietvertrag_id'] == self.v1.pk)
        self.assertEqual((p1['typ'], p1['summe_brutto'], p1['rest'], p1['tage_ueberfaellig']), ('bk_abrechnung', D('238.00'), D('238.00'), 16))
        self.assertNotIn('typ_text', p1)                                   # Schluessel der OP-Liste bleiben unveraendert (bestehender API-Vertrag)
        self.assertEqual(op['summe_gesamt']['rest'], D('418.00'))

    def test_op_liste_nur_ueberfaellig_und_bezahlt_faellt_heraus(self):
        self.verbuchte_v1()
        self.assertEqual(offene_posten_miete(self.objekt, date(2028, 2, 1), nur_ueberfaellig=True)['posten'], [])
        self.heute.return_value = D2
        self.zahl_ss(self.bk_nz(), D2)
        op = offene_posten_miete(self.objekt, date(2028, 3, 1))
        self.assertEqual([p['mietvertrag_id'] for p in op['posten']], [self.v2.pk])

    def test_csv_enthaelt_typ_code(self):
        self.verbuchte_v1()
        csv = offene_posten_csv(offene_posten_miete(self.objekt, date(2028, 3, 1)))
        zeilen = csv.splitlines()
        self.assertTrue(zeilen[1].endswith(';238,00;0,00;238,00;16;soll;bk_abrechnung'), zeilen[1])
        self.assertTrue(zeilen[-1].startswith('Summe;'))

    def test_rest_offene_posten_und_export(self):
        self.verbuchte_v1()
        r = self.client.get('/api/v1/miet-sollstellungen/offene-posten/', {'objekt': str(self.objekt.pk), 'stichtag': '2028-03-01'})
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r.content))
        self.assertEqual({p['typ'] for p in r.data['posten']}, {'bk_abrechnung'})
        r = self.client.get('/api/v1/miet-sollstellungen/offene-posten-export/', {'objekt': str(self.objekt.pk), 'stichtag': '2028-03-01'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('bk_abrechnung', r.content.decode('utf-8-sig'))


class SerializerRestTest(TypBasis):

    def test_sollstellungen_liste_und_detail(self):
        self.verbuchte_v1()
        r = self.client.get('/api/v1/miet-sollstellungen/', {'objekt': str(self.objekt.pk)})
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r.content))
        liste = r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data
        self.assertEqual({s['typ'] for s in liste}, {'bk_abrechnung'})
        ss = self.bk_nz()
        r = self.client.get(f'/api/v1/miet-sollstellungen/{ss.pk}/')
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r.content))
        self.assertEqual(r.data['typ'], 'bk_abrechnung')

    def test_zahlungen_liste_und_detail_mit_gutschrift(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        self.verbuche(abr, D1)
        (gs,) = self.gutschriften(self.v1)
        r = self.client.get('/api/v1/miet-zahlungen/', {'objekt': str(self.objekt.pk)})
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r.content))
        r = self.client.get(f'/api/v1/miet-zahlungen/{gs.pk}/')
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r.content))
        self.assertEqual(r.data['quelle'], 'bk_erstattung')


class MahnInfoZeileTest(TypBasis):
    """KeyError-Schutz: ``nebenforderung_text`` und die Mahn-Info-Zeile kennen den Typ bk_abrechnung."""

    def test_nebenforderung_text_kennt_bk_abrechnung(self):
        self.assertEqual(ss_service.nebenforderung_text('bk_abrechnung', date(2028, 1, 15)), 'BK-Nachzahlung 15.01.2028')

    def test_bk_nachzahlung_text(self):
        self.assertEqual(ss_service.bk_nachzahlung_text(date(2028, 1, 15)), 'BK-Nachzahlung 15.01.2028')

    def test_offene_posten_zeilen_ohne_fehler(self):
        self.verbuchte_v1()
        zeilen = mahnwesen.offene_posten_zeilen(self.v1.personenkonto, date(2028, 3, 1))
        self.assertEqual(len(zeilen), 1)
        self.assertEqual(zeilen[0]['bezeichnung'], 'BK-Nachzahlung 15.01.2028 (nur zur Information)')       # ohne Versandvermerk (mit: 'Nachzahlung Betriebskostenabrechnung <Zeitraum>')
        self.assertEqual((zeilen[0]['betrag_ursprung'], zeilen[0]['betrag_offen']), (D('238.00'), D('238.00')))

    def test_nicht_nebenforderung_nicht_saldovortrag(self):
        self.verbuchte_v1()
        ss = self.bk_nz()
        self.assertFalse(ss_service.ist_nebenforderung(ss))
        self.assertFalse(ss_service.ist_saldovortrag(ss))

    def test_posten_zeilen_im_mahnschreiben_nur_haupt_und_neben(self):
        self.assertNotIn('bk_abrechnung', mahnwesen._NEBEN_ART)


class MahnAusschlussTest(TypBasis):
    """Ausschluesse (Nutzerentscheidung ersetzt N22 teilweise): ohne Versandvermerk kein Mahnkandidat; weiter keine Zinsen, keine Kuendigungsschwelle, keine Lastschrift, blockiert den Mietlauf nicht.
    Die Mahnbarkeit MIT Versandvermerk und ueberschrittener Faelligkeit prueft ``test_bk_mahnbarkeit``."""

    def setUp(self):
        super().setUp()
        self.objekt.bundesland = 'BY'
        self.objekt.vermieter_unternehmer = True
        self.objekt.save(update_fields=['bundesland', 'vermieter_unternehmer'])
        Mietvertrag.objects.filter(pk__in=[self.v1.pk, self.v2.pk]).update(schuldner_typ='unternehmer')
        Basiszinssatz.objects.create(gueltig_ab=date(2027, 1, 1), satz=D('1.27'), quelle='FIKTIV Test')
        Basiszinssatz.objects.create(gueltig_ab=date(2027, 7, 1), satz=D('1.52'), quelle='FIKTIV Test')
        Basiszinssatz.objects.create(gueltig_ab=date(2028, 1, 1), satz=D('1.60'), quelle='FIKTIV Test')
        MahnEinstellung.objects.create(objekt=self.objekt, mahngebuehr=D('2.50'), anzahl_mahnstufen=2, zinsen_erheben=True)
        gate = override_settings(MIET_MAHNWESEN_AKTIV=True)
        gate.enable()
        self.addCleanup(gate.disable)

    def test_nur_bk_nachzahlung_offen_ohne_versandvermerk_kein_kandidat_und_kein_fehler(self):
        self.verbuchte_v1()
        plan = mahnwesen.plane_mahnlauf(self.objekt, date(2028, 6, 30))
        self.assertEqual((plan.kandidaten, plan.fehler, plan.ohne_lauf), ([], [], []))

    def test_miete_und_unversendete_bk_offen_posten_nur_miete_und_schwelle_nicht_durch_bk(self):
        miete = self.miete(date(2027, 12, 1))                          # 595 brutto, Monatsbrutto 595
        self.verbuchte_v1()                                            # BK-NZ 238, Periode 01/2028 (folgt auf 12/2027)
        plan = mahnwesen.plane_mahnlauf(self.objekt, date(2028, 3, 1))
        (k,) = [k for k in plan.kandidaten if k.mietvertrag_id == self.v1.pk]
        self.assertEqual([p.ref_id for p in k.posten], [miete.pk])
        self.assertEqual((k.hauptforderung_offen, k.nebenforderung_offen), (miete.summe_brutto, D('0.00')))
        self.assertNotIn(mahnwesen.HINWEIS_KUENDIGUNGSSCHWELLE, k.hinweise)
        self.assertEqual(k.hauptforderung_offen + D('238.00') > miete.summe_brutto, True)       # mit BK waere die Schwelle (> 1 Monatsbrutto, 2 folgende Monate) erreicht

    def test_kuendigungsschwelle_reine_funktion_kennt_keine_typen(self):
        self.assertFalse(mahnwesen.kuendigungsschwelle_erreicht(D('595.00'), D('595.00'), [date(2027, 12, 1)]))
        self.assertTrue(mahnwesen.kuendigungsschwelle_erreicht(D('833.00'), D('595.00'), [date(2027, 12, 1), date(2028, 1, 1)]))

    def test_verzugszinsen_nur_auf_miete(self):
        miete = self.miete(date(2027, 12, 1))
        self.verbuchte_v1()
        ergebnis = verzug.berechne_verzugszinsen_vertrag(Mietvertrag.objects.get(pk=self.v1.pk), date(2028, 6, 30))
        self.assertEqual([z.haupt_sollstellung_id for z in ergebnis.zeilen], [miete.pk])

    def test_verzugszinsen_ohne_miete_keine_zeilen(self):
        self.verbuchte_v1()
        ergebnis = verzug.berechne_verzugszinsen_vertrag(Mietvertrag.objects.get(pk=self.v1.pk), date(2028, 6, 30))
        self.assertEqual((ergebnis.zeilen, ergebnis.zu_erheben), ((), D('0.00')))

    def test_lastschrift_nimmt_nur_typ_miete(self):
        miete = self.miete(date(2027, 12, 1))
        self.verbuchte_v1()
        je_vertrag = lastschrift._offene_sollstellungen(self.objekt, date(2028, 6, 30), None)
        self.assertEqual([ss.pk for ss in je_vertrag[self.v1.pk]], [miete.pk])
        self.assertNotIn(self.v2.pk, je_vertrag)                         # V2 hat nur die BK-Nachzahlung offen

    def test_mietlauf_wird_von_bk_nachzahlung_derselben_periode_nicht_blockiert(self):
        self.verbuchte_v1()
        nz = self.bk_nz()
        self.assertEqual(nz.periode, date(2028, 1, 1))
        with mock.patch('apps.buchhaltung.services.miet_sollstellung_service._heute', return_value=D1):
            ss = ss_service.legt_miet_sollstellung_an(self.v1, date(2028, 1, 1), user=self.user)       # Idempotenzpruefung nur gegen typ 'miete'
        self.assertEqual((ss.typ, ss.periode), ('miete', date(2028, 1, 1)))
        self.assertEqual(MietSollstellung.objects.filter(mietvertrag=self.v1, periode=date(2028, 1, 1), storniert_am__isnull=True).count(), 2)


class TilgungTest(TypBasis):
    """``TILGUNGSSTUFE_JE_TYP``: die BK-Nachzahlung hat eine eigene Stufe (Rang nach Miete), unbekannte Typen werden nie getilgt."""

    def test_stufe_definiert(self):
        from apps.buchhaltung.services import miet_zahlung_service
        self.assertIn('bk_abrechnung', miet_zahlung_service.TILGUNGSSTUFE_JE_TYP)

    def test_zahlung_tilgt_miete_vor_bk_nachzahlung(self):
        miete = self.miete(date(2027, 12, 1))
        self.verbuchte_v1()
        nz = self.bk_nz()
        self.heute.return_value = D2
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
        erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), miete.summe_brutto, D2, self.user)
        miete.refresh_from_db()
        nz.refresh_from_db()
        self.assertEqual((miete.ist_betrag, nz.ist_betrag), (miete.summe_brutto, D('0.00')))

    def test_zahlung_ueber_miete_hinaus_tilgt_bk_nachzahlung(self):
        miete = self.miete(date(2027, 12, 1))
        self.verbuchte_v1()
        nz = self.bk_nz()
        self.heute.return_value = D2
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
        erfasse_miet_zahlung(self.v1.personenkonto, self.bank(), miete.summe_brutto + D('100.00'), D2, self.user)
        nz.refresh_from_db()
        self.assertEqual(nz.ist_betrag, D('100.00'))
