"""Phase 6b-1: Nutzungsabschnitte - Mieterwechsel, Leerstand, Ueberlappung, Personenwechsel, tagegenau, lueckenlos, Persistenz."""
from datetime import date

from apps.buchhaltung.models import MietBKAbrechnung, MietBKNutzungsabschnitt
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services.bk_nutzungsabschnitt_service import ermittle_nutzungsabschnitte
from apps.buchhaltung.tests.bk_abrechnung_basis import AbrBasis, BIS, VON, roh_abrechnungen
from apps.personen.models import MietvertragPersonen


class NutzungsabschnittTest(AbrBasis):

    def abschnitte(self, einheit=None, von=VON, bis=BIS):
        ergebnis = ermittle_nutzungsabschnitte(self.objekt, von, bis)
        return [a for a in ergebnis.abschnitte if einheit is None or a.einheit == einheit]

    @staticmethod
    def zeilen(abschnitte):
        return [(a.von, a.bis, a.tage, a.personen, a.leerstand) for a in abschnitte]

    def pruefe_lueckenlos(self, einheit, von=VON, bis=BIS):
        """Je Einheit lueckenlos und ohne Doppelung: Abschnitte schliessen aneinander an, Summe Tage = Zeitraumtage."""
        abschnitte = self.abschnitte(einheit, von, bis)
        self.assertEqual(abschnitte[0].von, von)
        self.assertEqual(abschnitte[-1].bis, bis)
        for vorher, nachher in zip(abschnitte, abschnitte[1:]):
            self.assertEqual((nachher.von - vorher.bis).days, 1, 'Luecke oder Ueberlappung')
        self.assertEqual(sum(a.tage for a in abschnitte), (bis - von).days + 1)

    def test_einheit_ohne_vertrag_ist_ganzjaehrig_leerstand(self):
        self.objekt.bk_leerstand_personen = 2
        self.assertEqual(self.zeilen(self.abschnitte(self.e1)), [(VON, BIS, 365, 2, True)])
        self.assertIsNone(self.abschnitte(self.e1)[0].mietvertrag)

    def test_leerstandspersonen_kommen_vom_objekt(self):
        self.objekt.bk_leerstand_personen = 3
        self.assertEqual(self.abschnitte(self.e1)[0].personen, 3)

    def test_ganzjaehriger_vertrag(self):
        v = self.vertrag(self.e1, beginn=date(2020, 5, 1))
        MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=date(2020, 5, 1), anzahl=2)
        self.assertEqual(self.zeilen(self.abschnitte(self.e1)), [(VON, BIS, 365, 2, False)])
        self.assertEqual(self.abschnitte(self.e1)[0].mietvertrag, v)

    def test_mieterwechsel_am_15_juni(self):
        v1 = self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2027, 6, 14), name='Alt')
        v2 = self.vertrag(self.e1, beginn=date(2027, 6, 15), name='Neu')
        for v, n in ((v1, 1), (v2, 3)):
            MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=v.beginn, anzahl=n)
        abschnitte = self.abschnitte(self.e1)
        self.assertEqual(self.zeilen(abschnitte), [
            (date(2027, 1, 1), date(2027, 6, 14), 165, 1, False),
            (date(2027, 6, 15), date(2027, 12, 31), 200, 3, False),
        ])
        self.assertEqual([a.mietvertrag for a in abschnitte], [v1, v2])
        self.pruefe_lueckenlos(self.e1)

    def test_leerstand_drei_monate_zwischen_zwei_vertraegen(self):
        self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2027, 3, 31), name='Alt')
        self.vertrag(self.e1, beginn=date(2027, 7, 1), name='Neu')
        abschnitte = self.abschnitte(self.e1)
        leer = [a for a in abschnitte if a.leerstand]
        self.assertEqual(self.zeilen(leer), [(date(2027, 4, 1), date(2027, 6, 30), 91, 1, True)])
        self.assertEqual(len(abschnitte), 3)
        self.pruefe_lueckenlos(self.e1)

    def test_leerstand_davor_und_danach(self):
        self.vertrag(self.e1, beginn=date(2027, 3, 1), ende=date(2027, 8, 31))
        abschnitte = self.abschnitte(self.e1)
        self.assertEqual([(a.von, a.bis, a.leerstand) for a in abschnitte], [
            (date(2027, 1, 1), date(2027, 2, 28), True), (date(2027, 3, 1), date(2027, 8, 31), False), (date(2027, 9, 1), date(2027, 12, 31), True),
        ])
        self.pruefe_lueckenlos(self.e1)

    def test_vertrag_ausserhalb_des_zeitraums_zaehlt_nicht(self):
        self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2026, 12, 31))
        self.vertrag(self.e2, beginn=date(2028, 1, 1))
        for e in (self.e1, self.e2):
            self.assertEqual(self.zeilen(self.abschnitte(e)), [(VON, BIS, 365, 1, True)])

    def test_beendeter_vertrag_zaehlt_mit(self):
        v = self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2027, 12, 31))
        self.assertEqual(v.status, 'beendet')
        self.assertFalse(self.abschnitte(self.e1)[0].leerstand)

    def test_ueberlappende_vertraege_sind_ein_hindernis_und_zaehlen_keinen_tag_doppelt(self):
        v1 = self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2027, 6, 15), name='Alt')
        v2 = self.vertrag(self.e1, beginn=date(2027, 6, 15), name='Neu')            # Auszugs- und Einzugstag sind beide der 15.
        ergebnis = ermittle_nutzungsabschnitte(self.objekt, VON, BIS)
        h = [x for x in ergebnis.hindernisse if x['code'] == 'vertrag_ueberlappung']
        self.assertEqual(len(h), 1)
        self.assertEqual((h[0]['schwere'], h[0]['art'], h[0]['einheit_id'], h[0]['mietvertrag_id']), ('hindernis', 'hindernis', self.e1.pk, v2.pk))
        self.assertIn('Einheit 1', h[0]['meldung'])
        abschnitte = [a for a in ergebnis.abschnitte if a.einheit == self.e1]
        self.assertEqual([a.mietvertrag for a in abschnitte], [v1, v2])
        self.assertEqual(abschnitte[1].von, date(2027, 6, 16))                       # der spaeter beginnende Vertrag startet am ersten freien Tag
        self.pruefe_lueckenlos(self.e1)

    def test_vertrag_innerhalb_eines_anderen_ist_hindernis_und_wird_uebersprungen(self):
        self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2028, 12, 31), name='Lang')
        self.vertrag(self.e1, beginn=date(2027, 3, 1), ende=date(2027, 4, 30), name='Mitten')
        ergebnis = ermittle_nutzungsabschnitte(self.objekt, VON, BIS)
        self.assertEqual([x['code'] for x in ergebnis.hindernisse], ['vertrag_ueberlappung'])
        self.assertEqual(len([a for a in ergebnis.abschnitte if a.einheit == self.e1]), 1)

    def test_aneinander_anschliessende_vertraege_sind_keine_ueberlappung(self):
        self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2027, 6, 14))
        self.vertrag(self.e1, beginn=date(2027, 6, 15))
        self.assertEqual(ermittle_nutzungsabschnitte(self.objekt, VON, BIS).hindernisse, [])

    def test_personenwechsel_teilt_den_abschnitt(self):
        v = self.vertrag(self.e1, beginn=date(2020, 1, 1))
        for datum, n in ((date(2020, 1, 1), 2), (date(2027, 5, 1), 3), (date(2027, 10, 1), 1)):
            MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=datum, anzahl=n)
        abschnitte = self.abschnitte(self.e1)
        self.assertEqual(self.zeilen(abschnitte), [
            (date(2027, 1, 1), date(2027, 4, 30), 120, 2, False),
            (date(2027, 5, 1), date(2027, 9, 30), 153, 3, False),
            (date(2027, 10, 1), date(2027, 12, 31), 92, 1, False),
        ])
        self.assertTrue(all(a.mietvertrag == v for a in abschnitte))
        self.pruefe_lueckenlos(self.e1)

    def test_eintrag_mit_gleicher_personenzahl_teilt_nicht(self):
        v = self.vertrag(self.e1, beginn=date(2020, 1, 1))
        for datum in (date(2020, 1, 1), date(2027, 5, 1)):
            MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=datum, anzahl=2)
        self.assertEqual(len(self.abschnitte(self.e1)), 1)

    def test_eintrag_vor_dem_zeitraum_ist_der_stand_am_ersten_tag(self):
        v = self.vertrag(self.e1, beginn=date(2020, 1, 1))
        for datum, n in ((date(2020, 1, 1), 2), (date(2026, 6, 1), 4)):
            MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=datum, anzahl=n)
        self.assertEqual(self.zeilen(self.abschnitte(self.e1)), [(VON, BIS, 365, 4, False)])

    def test_eintrag_am_ersten_tag_des_zeitraums_teilt_nicht(self):
        v = self.vertrag(self.e1, beginn=date(2020, 1, 1))
        MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=VON, anzahl=2)
        self.assertEqual(len(self.abschnitte(self.e1)), 1)

    def test_personen_vor_dem_ersten_eintrag_sind_null(self):
        v = self.vertrag(self.e1, beginn=date(2027, 1, 1))
        MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=date(2027, 3, 1), anzahl=2)
        self.assertEqual([a.personen for a in self.abschnitte(self.e1)], [0, 2])

    def test_wechsel_und_personenwechsel_zusammen(self):
        v1 = self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2027, 6, 14), name='Alt')
        v2 = self.vertrag(self.e1, beginn=date(2027, 6, 15), name='Neu')
        MietvertragPersonen.objects.create(vertrag=v1, gueltig_ab=date(2020, 1, 1), anzahl=1)
        MietvertragPersonen.objects.create(vertrag=v1, gueltig_ab=date(2027, 3, 1), anzahl=2)
        MietvertragPersonen.objects.create(vertrag=v2, gueltig_ab=date(2027, 6, 15), anzahl=4)
        self.assertEqual([(a.von, a.personen) for a in self.abschnitte(self.e1)],
                         [(date(2027, 1, 1), 1), (date(2027, 3, 1), 2), (date(2027, 6, 15), 4)])
        self.pruefe_lueckenlos(self.e1)

    def test_tagegenau_ein_tag(self):
        v = self.vertrag(self.e1, beginn=date(2027, 3, 5), ende=date(2027, 3, 5))
        abschnitte = [a for a in self.abschnitte(self.e1) if a.mietvertrag == v]
        self.assertEqual(self.zeilen(abschnitte), [(date(2027, 3, 5), date(2027, 3, 5), 1, 0, False)])
        self.pruefe_lueckenlos(self.e1)

    def test_teilzeitraum_und_zeitraum_aus_einem_tag(self):
        self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2027, 5, 31))
        z = self.zeilen(self.abschnitte(self.e1, date(2027, 4, 1), date(2027, 6, 30)))
        self.assertEqual([(a[0], a[1], a[2]) for a in z], [(date(2027, 4, 1), date(2027, 5, 31), 61), (date(2027, 6, 1), date(2027, 6, 30), 30)])
        self.assertEqual(self.zeilen(self.abschnitte(self.e2, date(2027, 2, 14), date(2027, 2, 14)))[0][2], 1)

    def test_schaltjahr_zaehlt_366_tage(self):
        self.assertEqual(self.abschnitte(self.e1, date(2028, 1, 1), date(2028, 12, 31))[0].tage, 366)

    def test_summe_tage_je_einheit_ist_immer_die_zeitraumlaenge(self):
        v1 = self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2027, 2, 10))
        self.vertrag(self.e1, beginn=date(2027, 4, 20), ende=date(2027, 9, 9))
        self.vertrag(self.e1, beginn=date(2027, 11, 1))
        MietvertragPersonen.objects.create(vertrag=v1, gueltig_ab=date(2027, 1, 20), anzahl=3)
        self.vertrag(self.e2, beginn=date(2027, 7, 7))
        for einheit in (self.e1, self.e2):
            self.pruefe_lueckenlos(einheit)
            self.pruefe_lueckenlos(einheit, date(2027, 3, 3), date(2027, 10, 30))

    def test_zeitraum_ende_vor_beginn(self):
        with self.assertRaises(ValueError):
            ermittle_nutzungsabschnitte(self.objekt, BIS, VON)

    def test_nur_lesend(self):
        self.vertrag(self.e1, beginn=date(2020, 1, 1))
        self.abschnitte()
        self.assertEqual(MietBKNutzungsabschnitt.objects.count(), 0)

    def test_nur_einheiten_des_objekts(self):
        from apps.buchhaltung.tests.bk_basis import lege_einheit, lege_objekt
        anderes = lege_objekt('990695')
        lege_einheit(anderes, 'X1')
        self.assertEqual({a.einheit for a in self.abschnitte()}, {self.e1, self.e2})


class NutzungsabschnittPersistenzTest(AbrBasis):

    def test_speichern_ersetzt_die_vorhandenen(self):
        abr = self.abrechnung()
        self.assertEqual(MietBKNutzungsabschnitt.objects.filter(abrechnung=abr).count(), 2)
        self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2027, 6, 14))
        self.assertEqual(service.speichere_nutzungsabschnitte(abr), 3)
        self.assertEqual(MietBKNutzungsabschnitt.objects.filter(abrechnung=abr).count(), 3)
        self.assertEqual(service.speichere_nutzungsabschnitte(abr), 3)                  # idempotent
        self.assertEqual(MietBKNutzungsabschnitt.objects.filter(abrechnung=abr).count(), 3)

    def test_gespeicherte_werte(self):
        v = self.vertrag(self.e1, beginn=date(2020, 1, 1), ende=date(2027, 6, 14))
        MietvertragPersonen.objects.create(vertrag=v, gueltig_ab=date(2020, 1, 1), anzahl=2)
        abr = self.abrechnung()
        a = MietBKNutzungsabschnitt.objects.get(abrechnung=abr, einheit=self.e1, mietvertrag=v)
        self.assertEqual((a.von, a.bis, a.tage, a.personen, a.leerstand), (date(2027, 1, 1), date(2027, 6, 14), 165, 2, False))
        leer = MietBKNutzungsabschnitt.objects.get(abrechnung=abr, einheit=self.e1, leerstand=True)
        self.assertEqual((leer.mietvertrag, leer.tage), (None, 200))

    def test_speichern_nur_im_bearbeitbaren_status(self):
        abr = self.abrechnung()
        roh_abrechnungen().filter(pk=abr.pk).update(status='geprueft')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.speichere_nutzungsabschnitte(abr)
