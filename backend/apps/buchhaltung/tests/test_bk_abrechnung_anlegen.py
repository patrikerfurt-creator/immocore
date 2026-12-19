"""Phase 6b-1: Abrechnung anlegen - Zeitraum-Regeln, ZH/SEV, Frist, 409 bei aktiver Abrechnung, Objektsperre, Loeschen."""
from datetime import date

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.buchhaltung.models import MietBKAbrechnung, MietBKNutzungsabschnitt
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.tests.bk_abrechnung_basis import AbrBasis, BIS, VON, fest_felder, roh_abrechnungen
from apps.buchhaltung.tests.bk_basis import lege_objekt, lege_wj_mit_kontenrahmen
from apps.objekte.models import Wirtschaftsjahr


class AnlegenTest(AbrBasis):

    def anlegen(self, von=VON, bis=BIS, **kw):
        return service.lege_abrechnung_an(self.objekt, von, bis, self.user, **kw)

    def test_ganzes_wirtschaftsjahr(self):
        a = self.anlegen()
        self.assertEqual((a.status, a.version, a.objekt, a.wirtschaftsjahr), ('entwurf', 1, self.objekt, self.wj))
        self.assertEqual((a.zeitraum_von, a.zeitraum_bis, a.erstellt_von), (VON, BIS, self.user))
        self.assertIsNone(a.ersetzt)
        self.assertEqual(a.summe_kosten, 0)

    def test_nur_wirtschaftsjahr_angegeben_nimmt_das_ganze_jahr(self):
        a = service.lege_abrechnung_an(self.objekt, None, None, self.user, wirtschaftsjahr=self.wj)
        self.assertEqual((a.zeitraum_von, a.zeitraum_bis), (VON, BIS))

    def test_teilzeitraum_im_wirtschaftsjahr(self):
        a = self.anlegen(date(2027, 4, 1), date(2027, 6, 30))
        self.assertEqual((a.zeitraum_von, a.zeitraum_bis), (date(2027, 4, 1), date(2027, 6, 30)))

    def test_frist_ist_ende_plus_12_monate(self):
        self.assertEqual(self.anlegen().frist_bis, date(2028, 12, 31))

    def test_frist_monatsende_wird_gekuerzt(self):
        self.assertEqual(service.frist_bis(date(2027, 2, 28)), date(2028, 2, 28))
        self.assertEqual(service.frist_bis(date(2027, 8, 31)), date(2028, 8, 31))
        self.assertEqual(service.monate_addieren(date(2027, 1, 31), 1), date(2027, 2, 28))
        self.assertEqual(service.monate_addieren(date(2027, 1, 31), 13), date(2028, 2, 29))      # Schaltjahr
        self.assertEqual(service.frist_bis(date(2027, 6, 30)), date(2028, 6, 30))

    def test_zeitraum_hoechstens_12_monate(self):
        wj2 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2028, beginn_monat=1, status='offen')
        with self.assertRaises(ValidationError) as ctx:
            self.anlegen(date(2027, 1, 1), date(2028, 1, 31))             # ein Monat zu lang
        self.assertIn('12 Monate', ctx.exception.messages[0])
        self.assertEqual(wj2.jahr, 2028)

    def test_12_monate_ueber_den_jahreswechsel_sind_nur_im_passenden_wirtschaftsjahr_erlaubt(self):
        """Ein Zeitraum von 12 Monaten, der kein Wirtschaftsjahr ist, liegt in keinem Wirtschaftsjahr -> abgelehnt."""
        Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2028, beginn_monat=1, status='offen')
        with self.assertRaises(ValidationError) as ctx:
            self.anlegen(date(2027, 7, 1), date(2028, 6, 30))
        self.assertIn('Wirtschaftsjahr', ctx.exception.messages[0])

    def test_nicht_im_wirtschaftsjahr(self):
        with self.assertRaises(ValidationError):
            self.anlegen(date(2026, 12, 1), date(2027, 2, 28))
        with self.assertRaises(ValidationError):
            self.anlegen(date(2028, 1, 1), date(2028, 12, 31))           # kein WJ 2028

    def test_ende_vor_beginn_und_fehlende_angaben(self):
        with self.assertRaises(ValidationError):
            self.anlegen(date(2027, 6, 1), date(2027, 5, 31))
        with self.assertRaises(ValidationError):
            service.lege_abrechnung_an(self.objekt, None, None, self.user)

    def test_wirtschaftsjahr_eines_anderen_objekts(self):
        anderes = lege_objekt('990698')
        wj = lege_wj_mit_kontenrahmen(anderes)
        with self.assertRaises(ValidationError):
            service.lege_abrechnung_an(self.objekt, None, None, self.user, wirtschaftsjahr=wj)

    def test_sev_ist_erlaubt_weg_nicht(self):
        sev = lege_objekt('990697', 'SEV')
        lege_wj_mit_kontenrahmen(sev)
        self.assertEqual(service.lege_abrechnung_an(sev, VON, BIS, self.user).objekt, sev)
        weg = lege_objekt('990696', 'WEG')
        lege_wj_mit_kontenrahmen(weg)
        with self.assertRaises(ValidationError) as ctx:
            service.lege_abrechnung_an(weg, VON, BIS, self.user)
        self.assertIn('WEG', ctx.exception.messages[0])
        self.assertFalse(MietBKAbrechnung.objects.filter(objekt=weg).exists())

    def test_aktive_abrechnung_gleicher_beginn_409(self):
        self.anlegen()
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.anlegen()
        self.assertEqual(MietBKAbrechnung.objects.count(), 1)

    def test_ueberlappender_zeitraum_409(self):
        self.anlegen(date(2027, 1, 1), date(2027, 6, 30))
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.anlegen(date(2027, 6, 1), date(2027, 12, 31))         # ein gemeinsamer Monat
        self.anlegen(date(2027, 7, 1), date(2027, 12, 31))              # direkt anschliessend ist erlaubt

    def test_konflikt_ist_eine_validation_error(self):
        self.anlegen()
        with self.assertRaises(ValidationError):
            self.anlegen()

    def test_nach_storno_oder_ersetzt_ist_neu_anlegen_moeglich(self):
        for status in ('storniert', 'ersetzt'):
            a = self.anlegen()
            roh_abrechnungen().filter(pk=a.pk).update(status=status, **fest_felder(status))
        neu = self.anlegen()
        self.assertEqual(neu.status, 'entwurf')
        self.assertEqual(MietBKAbrechnung.objects.filter(objekt=self.objekt).count(), 3)

    def test_anlegen_sperrt_das_objekt(self):
        with CaptureQueriesContext(connection) as ctx:
            self.anlegen()
        self.assertTrue(any('FOR NO KEY UPDATE' in q['sql'] and 'objekte_objekt' in q['sql'] for q in ctx.captured_queries))

    def test_nutzungsabschnitte_werden_mit_angelegt(self):
        self.vertrag(self.e1, ende=date(2027, 6, 14))
        a = self.anlegen()
        abschnitte = MietBKNutzungsabschnitt.objects.filter(abrechnung=a, einheit=self.e1).order_by('von')
        self.assertEqual([(x.von, x.bis, x.leerstand) for x in abschnitte],
                         [(date(2027, 1, 1), date(2027, 6, 14), False), (date(2027, 6, 15), date(2027, 12, 31), True)])
        self.assertEqual(MietBKNutzungsabschnitt.objects.filter(abrechnung=a, einheit=self.e2).count(), 1)

    def test_neue_version_nur_zu_verbuchter_abrechnung(self):
        a = self.anlegen()
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.neue_version(a, self.user)                         # Entwurf: 409 (die Korrektur selbst: test_bk_korrektur_*)

    def test_loeschen_nur_im_entwurf(self):
        a = self.anlegen()
        service.loesche_abrechnung(a)
        self.assertFalse(MietBKAbrechnung.objects.filter(pk=a.pk).exists())
        self.assertEqual(MietBKNutzungsabschnitt.objects.count(), 0)
        b = self.anlegen()
        roh_abrechnungen().filter(pk=b.pk).update(status='berechnet')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.loesche_abrechnung(b)
        self.assertTrue(MietBKAbrechnung.objects.filter(pk=b.pk).exists())

    def test_anlegen_bucht_nichts(self):
        from apps.buchhaltung.models import Buchung
        vorher = Buchung.objects.count()
        self.anlegen()
        self.assertEqual(Buchung.objects.count(), vorher)
