"""Phase 6b-2: externe/verbrauchsabhaengige Positionen - fertige Messdienst-Betraege je Vertrag (``setze_externe_verteilung``)."""
from datetime import date

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import MietBKKostenposition
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_berechnung_basis import BerechnungsBasis

BEGR = 'Heizkostenabrechnung des Messdienstes 2027'


class ExternBasis(BerechnungsBasis):

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1, art='gewerbe', option=True)       # steuerpflichtig: netto
        self.v2 = self.vertrag_abr(self.e2)                                   # steuerfrei: brutto
        self.abr = self.abrechnung()
        self.p = self.position(self.abr, '1000.00', '190.00', 'extern', 'heizung', bezeichnung='Heizkosten', quelle='extern_heizkosten')

    def verteilung(self, n1='400.00', b1='476.00', n2='300.00', b2='357.00'):
        return {str(self.v1.pk): {'betrag_netto': n1, 'betrag_brutto': b1}, str(self.v2.pk): {'betrag_netto': n2, 'betrag_brutto': b2}}

    def setze(self, verteilung=None, begruendung=BEGR, position=None):
        return berechnung.setze_externe_verteilung(position or self.p, self.verteilung() if verteilung is None else verteilung, self.user, begruendung)

    def verteilung_von(self, e, position=None):
        position = position or self.p
        return next(v for q, v in e.verteilungen if q.pk == position.pk)


class OhneVerteilungTest(ExternBasis):

    def test_fehlende_verteilung_ist_hindernis(self):
        e = self.rechne(self.abr)
        self.assertEqual(self.hindernis_codes(e.hinweise), ['extern_ohne_verteilung'])
        self.assertFalse(e.vollstaendig)
        eintrag = next(h for h in e.hinweise if h['code'] == 'extern_ohne_verteilung')
        self.assertEqual(eintrag['kostenposition_id'], self.p.pk)

    def test_berechnen_wird_verweigert(self):
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            berechnung.berechne(self.abr, self.user)
        self.assertIn('extern_ohne_verteilung', [h['code'] for h in ctx.exception.hindernisse])

    def test_vorschau_liefert_trotzdem_das_erreichbare(self):
        daten = berechnung.vorschau(self.abr)
        self.assertEqual((daten['berechenbar'], daten['vollstaendig']), (False, False))
        self.assertIn('extern_ohne_verteilung', [h['code'] for h in daten['hindernisse']])

    def test_verbrauch_ohne_schluesselwerte_wird_wie_extern_behandelt(self):
        """'verbrauch' ohne Verbrauchs-Schluessel am Objekt: die Messdienst-Betraege muessen erfasst werden."""
        p = self.position(self.abr, '100.00', '0.00', 'verbrauch', 'wasserversorgung', bezeichnung='Wasser')
        self.assertEqual(self.hindernis_codes(self.rechne(self.abr).hinweise).count('extern_ohne_verteilung'), 2)
        self.setze({str(self.v1.pk): {'betrag_netto': '60.00', 'betrag_brutto': '60.00'}}, position=p)
        e = self.rechne(self.abr)
        self.assertEqual(self.hindernis_codes(e.hinweise), ['extern_ohne_verteilung'])        # nur noch die Heizkosten


class SetzeVerteilungTest(ExternBasis):

    def test_speichert_in_herkunft_und_setzt_auf_entwurf_zurueck(self):
        self.position(self.abr, '1.00', '0.00', 'einheiten', bezeichnung='nur damit etwas da ist')
        self.setze()
        p = MietBKKostenposition.objects.get(pk=self.p.pk)
        ev = p.herkunft['externe_verteilung']
        self.assertEqual(ev['je_vertrag'][str(self.v1.pk)], {'betrag_netto': '400.00', 'betrag_brutto': '476.00'})
        self.assertEqual((ev['begruendung'], ev['erfasst_von']), (BEGR, self.user.pk))
        self.assertTrue(ev['erfasst_am'])

    def test_pflichtbegruendung_mindestens_zehn_zeichen(self):
        for b in ('', '  ', 'kurz', '123456789'):
            with self.assertRaises(ValidationError):
                self.setze(begruendung=b)
        self.assertNotIn('externe_verteilung', MietBKKostenposition.objects.get(pk=self.p.pk).herkunft)
        self.setze(begruendung='1234567890')

    def test_summe_darf_die_position_nicht_uebersteigen(self):
        with self.assertRaisesMessage(ValidationError, 'übersteigt die Kostenposition'):
            self.setze(self.verteilung(n1='600.00', b1='714.00', n2='400.01', b2='400.01'))      # 1000,01 netto
        with self.assertRaisesMessage(ValidationError, 'übersteigt die Kostenposition'):
            self.setze(self.verteilung(n1='100.00', b1='700.00', n2='100.00', b2='490.01'))      # 1190,01 brutto
        self.setze(self.verteilung(n1='600.00', b1='714.00', n2='400.00', b2='476.00'))    # genau die Position: Rest 0

    def test_rest_ist_vermieteranteil(self):
        self.setze()
        v = self.verteilung_von(self.rechne(self.abr))
        self.assertEqual(v.vermieter, {'extern_rest': {'netto': D('300.00'), 'brutto': D('357.00')}})
        self.assertEqual({k: (a.betrag_netto, a.betrag_brutto) for k, a in v.je_vertrag.items()},
                         {self.v1.pk: (D('400.00'), D('476.00')), self.v2.pk: (D('300.00'), D('357.00'))})

    def test_steuerpflichtig_netto_steuerfrei_brutto_je_mietergruppe(self):
        self.setze()
        e = self.rechne(self.abr)
        m1, m2 = self.mieter_von(e, self.v1), self.mieter_von(e, self.v2)
        self.assertEqual((m1.kosten_netto, m1.kosten_ust, m1.kosten_brutto), (D('400.00'), D('76.00'), D('476.00')))
        self.assertEqual((m2.kosten_netto, m2.kosten_ust, m2.kosten_brutto), (D('357.00'), D('0.00'), D('357.00')))
        pos = m2.positionen[0].anteil
        self.assertEqual((pos.wert_nutzer, pos.wert_gesamt, pos.betrag_brutto, pos.tage), (D('357.00'), D('1190.00'), D('357.00'), 365))
        self.assertEqual(pos.anteil, D('0.3000000000'))
        self.assertEqual(self.hindernis_codes(e.hinweise), [])

    def test_vertrag_ohne_eintrag_bekommt_null_und_warnung_mieterwechsel(self):
        self.setze({str(self.v1.pk): {'betrag_netto': '400.00', 'betrag_brutto': '476.00'}})
        e = self.rechne(self.abr)
        self.assertEqual(self.mieter_von(e, self.v2).kosten_brutto, D('0.00'))
        warnung = next(h for h in e.hinweise if h['code'] == 'extern_vertrag_ohne_anteil')
        self.assertEqual(warnung['schwere'], 'warnung')
        self.assertIn(self.v2.vertragsnummer, warnung['meldung'])
        self.assertIn('Mieterwechsel ohne Zwischenablesung', warnung['meldung'])
        self.assertEqual(self.hindernis_codes(e.hinweise), [])

    def test_vollstaendige_verteilung_keine_warnung(self):
        self.setze()
        self.assertNotIn('extern_vertrag_ohne_anteil', self.codes(self.rechne(self.abr).hinweise))

    def test_unbekannter_oder_nicht_abgerechneter_vertrag_wird_abgelehnt(self):
        pauschale = self.vertrag_abr(self.einheit_mit_werten('3', 10, 10), modell='pauschale')
        with self.assertRaisesMessage(ValidationError, 'nicht (mehr) abgerechnet'):
            self.setze({str(pauschale.pk): {'betrag_netto': '1.00', 'betrag_brutto': '1.00'}})
        with self.assertRaises(ValidationError):
            self.setze({'00000000-0000-0000-0000-000000000000': {'betrag_netto': '1.00', 'betrag_brutto': '1.00'}})

    def test_ungueltige_betraege_und_vorzeichen(self):
        for werte in ({'betrag_netto': 'x', 'betrag_brutto': '1.00'}, {'betrag_netto': '10.00'}, {'betrag_netto': '-5.00', 'betrag_brutto': '5.00'},
                      {'betrag_netto': '10.00', 'betrag_brutto': '5.00'}, {'betrag_netto': '-5.00', 'betrag_brutto': '-4.00'}):
            with self.assertRaises(ValidationError, msg=str(werte)):
                self.setze({str(self.v1.pk): werte})

    def test_gutschrift_position_negative_betraege(self):
        p = self.position(self.abr, '-100.00', '-19.00', 'extern', 'heizung', bezeichnung='Gutschrift Messdienst')
        with self.assertRaises(ValidationError):                              # positive Betraege bei negativer Position
            self.setze({str(self.v1.pk): {'betrag_netto': '10.00', 'betrag_brutto': '11.90'}}, position=p)
        self.setze({str(self.v1.pk): {'betrag_netto': '-60.00', 'betrag_brutto': '-71.40'}}, position=p)
        v = self.verteilung_von(self.rechne(self.abr), p)
        self.assertEqual((v.vermieter_netto, v.vermieter_brutto), (D('-40.00'), D('-47.60')))

    def test_nur_fuer_extern_oder_verbrauch(self):
        p = self.position(self.abr, '10.00', '0.00', 'flaeche')
        with self.assertRaisesMessage(ValidationError, 'nur bei Positionen'):
            self.setze({str(self.v1.pk): {'betrag_netto': '1.00', 'betrag_brutto': '1.00'}}, position=p)

    def test_leere_verteilung_entfernt_die_gespeicherte(self):
        self.setze()
        self.setze({}, begruendung='')
        self.assertNotIn('externe_verteilung', MietBKKostenposition.objects.get(pk=self.p.pk).herkunft)
        self.assertIn('extern_ohne_verteilung', self.hindernis_codes(self.rechne(self.abr).hinweise))

    def test_nicht_vereinbarte_kostenart_der_betrag_geht_zum_vermieter(self):
        v3 = self.vertrag_abr(self.einheit_mit_werten('3', 10, 10), alle=False, arten=('versicherung',))
        verteilung = self.verteilung(n1='100.00', b1='119.00', n2='100.00', b2='119.00')
        verteilung[str(v3.pk)] = {'betrag_netto': '50.00', 'betrag_brutto': '50.00'}
        self.setze(verteilung)
        v = self.verteilung_von(self.rechne(self.abr))
        self.assertEqual(sorted(v.vermieter), ['extern_rest', 'kostenart_nicht_vereinbart'])
        self.assertNotIn(v3.pk, v.je_vertrag)
        self.assertEqual(v.vermieter_brutto, D('1190.00') - D('238.00'))

    def test_status_nur_entwurf_oder_berechnet(self):
        self.setze()
        self.berechne(self.abr)
        self.assertEqual(self.abr.status, 'berechnet')
        self.setze_status(self.abr, 'geprueft')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.setze(self.verteilung(n1='1.00', b1='1.00'))
        self.setze_status(self.abr, 'verbucht')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.setze(self.verteilung(n1='1.00', b1='1.00'))
        self.assertEqual(MietBKKostenposition.objects.get(pk=self.p.pk).herkunft['externe_verteilung']['je_vertrag'][str(self.v1.pk)]['betrag_netto'], '400.00')

    def test_aenderung_setzt_berechnete_abrechnung_auf_entwurf(self):
        self.setze()
        self.berechne(self.abr)
        self.setze(self.verteilung(n1='1.00', b1='1.19'))
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.mieterabrechnungen.count()), ('entwurf', 0))


class UeberlebenTest(ExternBasis):

    def test_verteilung_ueberlebt_die_neuermittlung_der_kosten_aus_den_buchungen(self):
        """Position aus den Buchungen (Heizkonto 50320, Schluessel 'extern' aus der Vorbelegung): die erfasste Verteilung bleibt beim Neuermitteln."""
        self.buche('50320', '800.00', date(2027, 3, 1))
        service.ermittle_kosten(self.abr, self.user)
        p = MietBKKostenposition.objects.get(abrechnung=self.abr, quelle='buchungen', kontonummer='50320')
        self.assertEqual(p.schluessel, 'extern')
        self.setze({str(self.v1.pk): {'betrag_netto': '500.00', 'betrag_brutto': '500.00'}}, position=p)
        service.ermittle_kosten(self.abr, self.user)
        neu = MietBKKostenposition.objects.get(abrechnung=self.abr, quelle='buchungen', kontonummer='50320')
        self.assertNotEqual(neu.pk, p.pk)
        self.assertEqual(neu.herkunft['externe_verteilung']['je_vertrag'][str(self.v1.pk)]['betrag_netto'], '500.00')
        self.assertNotIn('extern_verteilung_ungueltig', self.codes(self.rechne(self.abr).hinweise))

    def test_passt_die_gespeicherte_verteilung_nicht_mehr_zum_betrag_ist_das_ein_hindernis(self):
        self.buche('50320', '800.00', date(2027, 3, 1))
        service.ermittle_kosten(self.abr, self.user)
        p = MietBKKostenposition.objects.get(abrechnung=self.abr, quelle='buchungen', kontonummer='50320')
        self.setze({str(self.v1.pk): {'betrag_netto': '700.00', 'betrag_brutto': '700.00'}}, position=p)
        self.buche('50320', '300.00', date(2027, 4, 1), gutschrift=True)       # Gutschrift: Position nur noch 500,00
        service.ermittle_kosten(self.abr, self.user)
        e = self.rechne(self.abr)
        self.assertIn('extern_verteilung_ungueltig', self.hindernis_codes(e.hinweise))
