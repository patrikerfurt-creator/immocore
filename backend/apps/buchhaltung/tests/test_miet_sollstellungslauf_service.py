"""Stufe 3c: Miet-Sollstellungslauf (Vorschau, Ausfuehrung, Storno, Idempotenz, Fehlerisolierung)."""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError

from apps.buchhaltung.models import (
    Buchung, HausgeldSollstellung, MietSollstellung, MietSollstellungslauf, OposSequenz,
)
from apps.buchhaltung.services.miet_sollstellung_service import (
    legt_miet_sollstellung_an, storniere_miet_sollstellung,
)
from apps.buchhaltung.services.miet_sollstellungslauf_service import (
    fuehre_aus, simuliere, storniere_lauf,
)
from apps.buchhaltung.services.sollstellungslauf_service import run_hausgeld_monat
from apps.buchhaltung.tests.miet_basis import D, SERVICE, MietBasis, lege_objekt, lege_wj
from apps.konten.models import Konto
from apps.konten.services.personenkonto_service import saldi_je_personenkonto

FEB = date(2027, 2, 1)


def saldo(mv):
    pk = mv.personenkonto
    return saldi_je_personenkonto([pk])[pk.id]['saldo']


class SimuliereTest(MietBasis):

    def test_vorschau_summen_und_nichts_geschrieben(self):
        mv1, mv2 = self.neuer_vertrag(), self.neuer_vertrag(kalt='500.00', nk='100.00', option=False)
        vorschau = simuliere(self.objekt, FEB)

        self.assertEqual(vorschau['anzahl'], 2)
        self.assertEqual((vorschau['summe_netto'], vorschau['summe_ust'], vorschau['summe_brutto']),
                         (D('1800.00'), D('228.00'), D('2028.00')))
        zeilen = {z['mietvertrag_id']: z for z in vorschau['vertraege']}
        z1 = zeilen[str(mv1.pk)]
        self.assertEqual((z1['status'], z1['buchungsmethode']), ('ok', 'soll'))
        self.assertEqual(z1['berechnung']['summe_brutto'], D('1428.00'))
        self.assertEqual([p['ba_nr'] for p in z1['berechnung']['positionen']], ['015', '016'])
        self.assertEqual(zeilen[str(mv2.pk)]['berechnung']['summe_brutto'], D('600.00'))
        self.assertEqual(vorschau['fehler'], [])
        # zustandslos
        self.assertEqual(MietSollstellung.objects.count(), 0)
        self.assertEqual(MietSollstellungslauf.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), 0)
        self.assertFalse(OposSequenz.objects.exists())

    def test_vorschau_zeigt_fehler_und_hinweise_je_vertrag(self):
        ok = self.neuer_vertrag()
        kaputt = self.neuer_vertrag(mit_konto=False)
        schon = self.neuer_vertrag()
        legt_miet_sollstellung_an(schon, FEB, user=self.user)
        vorschau = simuliere(self.objekt, FEB)
        status = {z['mietvertrag_id']: z['status'] for z in vorschau['vertraege']}
        self.assertEqual(status, {str(ok.pk): 'ok', str(kaputt.pk): 'fehler', str(schon.pk): 'hinweis'})
        self.assertEqual(vorschau['anzahl'], 1)
        self.assertEqual(len(vorschau['fehler']), 1)
        self.assertEqual(len(vorschau['hinweise']), 1)
        self.assertEqual(vorschau['fehler'][0]['art'], 'fehler')
        self.assertIn('Mieterkonto', vorschau['fehler'][0]['meldung'])

    def test_vertraege_ausserhalb_der_periode_nicht_einbezogen(self):
        self.neuer_vertrag(beginn=date(2027, 3, 1))              # beginnt danach
        self.neuer_vertrag(ende=date(2027, 1, 31))               # endete davor
        mitten = self.neuer_vertrag(beginn=date(2027, 2, 28))    # beginnt am Monatsletzten -> 1 Tag
        ende_am_ersten = self.neuer_vertrag(ende=date(2027, 2, 1))
        vorschau = simuliere(self.objekt, FEB)
        self.assertEqual({z['mietvertrag_id'] for z in vorschau['vertraege']},
                         {str(mitten.pk), str(ende_am_ersten.pk)})
        tage = {z['mietvertrag_id']: z['berechnung']['tage_anteil'] for z in vorschau['vertraege']}
        self.assertEqual(tage, {str(mitten.pk): 1, str(ende_am_ersten.pk): 1})

    def test_objektweite_fehler_werden_geworfen(self):
        with self.assertRaises(ValidationError):
            simuliere(self.objekt, date(2027, 2, 15))                 # kein Monatserster
        with self.assertRaises(ValidationError):
            simuliere(self.objekt, date(2028, 3, 1))                  # zu weit in der Zukunft
        with self.assertRaises(ValidationError):
            simuliere(self.objekt, date(2026, 2, 1))                  # kein Wirtschaftsjahr 2026
        self.wj.status = 'abgeschlossen'
        self.wj.save()
        with self.assertRaises(ValidationError):
            simuliere(self.objekt, FEB)

    def test_weg_wird_abgewiesen(self):
        weg = lege_objekt('990406', typ='WEG', pflichtig=False, versteuerung='ist')
        lege_wj(weg, mit_ust=False)
        with self.assertRaises(ValidationError):
            simuliere(weg, FEB)
        with self.assertRaises(ValidationError):
            fuehre_aus(weg, FEB, self.user)
        self.assertEqual(MietSollstellungslauf.objects.count(), 0)

    def test_nicht_numerische_objektnummer_verstaendlicher_fehler(self):
        objekt = lege_objekt('S0001')
        lege_wj(objekt)
        self.neuer_vertrag(objekt=objekt)
        for funktion in (lambda: simuliere(objekt, FEB), lambda: fuehre_aus(objekt, FEB, self.user)):
            with self.assertRaises(ValidationError) as ctx:
                funktion()
            self.assertIn('Objektnummer muss numerisch sein', ' '.join(ctx.exception.messages))


class FuehreAusTest(MietBasis):

    def setUp(self):
        super().setUp()
        self.mv1 = self.neuer_vertrag()
        self.mv2 = self.neuer_vertrag(kalt='500.00', nk='100.00', option=False)

    def test_lauf_legt_sollstellungen_an_und_fuellt_felder(self):
        erg = fuehre_aus(self.objekt, FEB, self.user)
        lauf = erg['lauf']
        self.assertEqual((lauf.status, lauf.anzahl, lauf.summe_brutto, lauf.periode, lauf.objekt_id),
                         ('commited', 2, D('2028.00'), FEB, self.objekt.id))
        self.assertEqual(lauf.erstellt_von_id, self.user.id)
        self.assertEqual(len(erg['erzeugt']), 2)
        self.assertEqual((erg['fehler'], erg['hinweise']), ([], []))
        self.assertEqual({s.lauf_id for s in MietSollstellung.objects.all()}, {lauf.id})
        self.assertEqual(Buchung.objects.count(), 4 + 2)         # mv1: 4 (Soll-Objekt), mv2 steuerfrei: 2
        self.assertEqual(saldo(self.mv1), D('-1428.00'))
        self.assertEqual(saldo(self.mv2), D('-600.00'))
        self.assertEqual(lauf.fehler_details, [])

    def test_zweiter_lauf_keine_dubletten_gleicher_lauf(self):
        erg1 = fuehre_aus(self.objekt, FEB, self.user)
        vorher = (MietSollstellung.objects.count(), Buchung.objects.count())
        erg2 = fuehre_aus(self.objekt, FEB, self.user)
        self.assertEqual((MietSollstellung.objects.count(), Buchung.objects.count()), vorher)
        self.assertEqual(MietSollstellungslauf.objects.count(), 1)
        self.assertEqual(erg2['lauf'].pk, erg1['lauf'].pk)
        self.assertEqual(erg2['erzeugt'], [])
        self.assertEqual(len(erg2['hinweise']), 2)
        self.assertTrue(all(h['art'] == 'hinweis' and 'bereits' in h['meldung'] for h in erg2['hinweise']))
        erg2['lauf'].refresh_from_db()
        self.assertEqual((erg2['lauf'].anzahl, erg2['lauf'].summe_brutto, erg2['lauf'].status),
                         (2, D('2028.00'), 'commited'))

    def test_neuanlage_einzelner_vertrag_nach_storno_im_selben_lauf(self):
        lauf = fuehre_aus(self.objekt, FEB, self.user)['lauf']
        ss = MietSollstellung.objects.get(mietvertrag=self.mv1)
        storniere_miet_sollstellung(ss, self.user, 'x')
        erg = fuehre_aus(self.objekt, FEB, self.user)
        self.assertEqual(erg['lauf'].pk, lauf.pk)
        self.assertEqual([s.mietvertrag_id for s in erg['erzeugt']], [self.mv1.pk])
        lauf.refresh_from_db()
        self.assertEqual((lauf.anzahl, lauf.summe_brutto), (2, D('2028.00')))
        self.assertEqual(MietSollstellung.objects.filter(storniert_am__isnull=True).count(), 2)
        self.assertEqual(saldo(self.mv1), D('-1428.00'))

    def test_fehler_je_vertrag_werden_gesammelt_lauf_trotzdem_commited(self):
        kaputt = self.neuer_vertrag(mit_konto=False)
        erg = fuehre_aus(self.objekt, FEB, self.user)
        lauf = erg['lauf']
        self.assertEqual((lauf.status, lauf.anzahl, lauf.summe_brutto), ('commited', 2, D('2028.00')))
        self.assertEqual(len(erg['fehler']), 1)
        eintrag = lauf.fehler_details[0]
        self.assertEqual((eintrag['art'], eintrag['mietvertrag_id'], eintrag['vertragsnummer']),
                         ('fehler', str(kaputt.pk), kaputt.vertragsnummer))
        self.assertIn('Mieterkonto', eintrag['meldung'])
        lauf.refresh_from_db()
        self.assertEqual(lauf.fehler_details[0]['mietvertrag_id'], str(kaputt.pk))   # JSON gespeichert
        self.assertFalse(MietSollstellung.objects.filter(mietvertrag=kaputt).exists())

    def test_fehlendes_erloeskonto_fehlereintrag_kein_none_split_kein_teilzustand(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='41600').delete()
        erg = fuehre_aus(self.objekt, FEB, self.user)
        self.assertEqual(len(erg['fehler']), 2)
        self.assertTrue(all('41600' in f['meldung'] for f in erg['fehler']))
        self.assertEqual(MietSollstellung.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), 0)
        from apps.buchhaltung.models import MietSollstellungPosition
        self.assertEqual(MietSollstellungPosition.objects.count(), 0)

    def test_fehlendes_1776_nur_vertrag_mit_option_betroffen(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1776').delete()
        erg = fuehre_aus(self.objekt, FEB, self.user)
        self.assertEqual([f['mietvertrag_id'] for f in erg['fehler']], [str(self.mv1.pk)])
        self.assertIn('1776', erg['fehler'][0]['meldung'])
        self.assertEqual([s.mietvertrag_id for s in erg['erzeugt']], [self.mv2.pk])
        self.assertEqual(erg['lauf'].anzahl, 1)

    def test_nichts_angelegt_nur_fehler_lauf_protokolliert_aber_nicht_commited(self):
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='41500').delete()
        erg = fuehre_aus(self.objekt, FEB, self.user)
        lauf = erg['lauf']
        self.assertEqual((lauf.status, lauf.anzahl, lauf.summe_brutto), ('storniert', 0, D('0')))
        self.assertEqual(len(lauf.fehler_details), 2)
        self.assertIn('Automatisch verworfen', lauf.storniert_grund)
        self.assertEqual(MietSollstellungslauf.objects.filter(status='commited').count(), 0)
        # Wiederholungslauf nach Behebung ist nicht blockiert
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41500', kontoname='Erloese Miete')
        erg2 = fuehre_aus(self.objekt, FEB, self.user)
        self.assertEqual((erg2['lauf'].status, erg2['lauf'].anzahl), ('commited', 2))
        self.assertNotEqual(erg2['lauf'].pk, lauf.pk)
        self.assertEqual(MietSollstellungslauf.objects.count(), 2)

    def test_nichts_zu_tun_ohne_fehler_legt_keinen_lauf_an(self):
        objekt = lege_objekt('990407')
        lege_wj(objekt)
        erg = fuehre_aus(objekt, FEB, self.user)
        self.assertIsNone(erg['lauf'])
        self.assertEqual(erg['erzeugt'], [])
        self.assertEqual(MietSollstellungslauf.objects.filter(objekt=objekt).count(), 0)

    def test_savepoint_je_vertrag_keine_halbe_sollstellung(self):
        """Scheitert die Anlage eines Vertrags mitten im Buchen, bleibt von ihm nichts zurueck."""
        import apps.buchhaltung.services.miet_sollstellung_service as modul
        original = modul._buchungen_zur_sollstellung

        def mal_kaputt(ss, plan, user):
            if plan.mietvertrag.pk == self.mv1.pk:
                Buchung.objects.create(
                    objekt=plan.objekt, betrag=D('1.00'), buchungsdatum=FEB, status='festgeschrieben',
                    miet_sollstellung=ss,
                )   # halbe Buchung ...
                raise ValidationError('Testfehler mitten im Buchen')
            return original(ss, plan, user)

        with mock.patch.object(modul, '_buchungen_zur_sollstellung', side_effect=mal_kaputt):
            erg = fuehre_aus(self.objekt, FEB, self.user)
        self.assertEqual([f['mietvertrag_id'] for f in erg['fehler']], [str(self.mv1.pk)])
        self.assertIn('Testfehler', erg['fehler'][0]['meldung'])
        self.assertFalse(MietSollstellung.objects.filter(mietvertrag=self.mv1).exists())
        self.assertFalse(Buchung.objects.filter(personenkonto=self.mv1.personenkonto).exists())
        self.assertFalse(Buchung.objects.filter(betrag=D('1.00')).exists())
        self.assertEqual(MietSollstellung.objects.filter(mietvertrag=self.mv2).count(), 1)   # der andere Vertrag ist durch
        self.assertEqual(erg['lauf'].anzahl, 1)

    def test_alle_vertraege_scheitern_beim_anlegen_lauf_wird_verworfen_nicht_commited(self):
        import apps.buchhaltung.services.miet_sollstellung_service as modul

        def immer_kaputt(ss, plan, user):
            raise ValidationError('Testfehler')

        with mock.patch.object(modul, '_buchungen_zur_sollstellung', side_effect=immer_kaputt):
            erg = fuehre_aus(self.objekt, FEB, self.user)
        self.assertEqual(len(erg['fehler']), 2)
        self.assertEqual((erg['lauf'].status, erg['lauf'].anzahl), ('storniert', 0))
        self.assertEqual(MietSollstellungslauf.objects.filter(status='commited').count(), 0)
        self.assertEqual(MietSollstellung.objects.count(), 0)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_abgeschlossenes_wj_abgewiesen_ohne_lauf(self):
        self.wj.status = 'abgeschlossen'
        self.wj.save()
        with self.assertRaises(ValidationError):
            fuehre_aus(self.objekt, FEB, self.user)
        self.assertEqual(MietSollstellungslauf.objects.count(), 0)
        self.assertEqual(MietSollstellung.objects.count(), 0)

    def test_vertraege_ausserhalb_periode_nicht_einbezogen_teilmonate_ok(self):
        self.neuer_vertrag(beginn=date(2027, 3, 1))
        self.neuer_vertrag(ende=date(2027, 1, 31))
        teil = self.neuer_vertrag(beginn=date(2027, 2, 15), nk='0.00', option=False)
        erg = fuehre_aus(self.objekt, FEB, self.user)
        self.assertEqual(erg['lauf'].anzahl, 3)
        self.assertEqual(MietSollstellung.objects.get(mietvertrag=teil).summe_brutto, D('500.00'))

    def test_hausgeld_lauf_ignoriert_mieter_und_umgekehrt(self):
        fuehre_aus(self.objekt, FEB, self.user)
        hg = run_hausgeld_monat(self.objekt, FEB, self.user, skip_freigabe=True)
        self.assertEqual(hg.anzahl_sollstellungen, 0)
        self.assertEqual(HausgeldSollstellung.objects.filter(objekt=self.objekt).count(), 0)
        self.assertEqual(MietSollstellung.objects.filter(storniert_am__isnull=True).count(), 2)


class StorniereLaufTest(MietBasis):

    def setUp(self):
        super().setUp()
        self.mv1 = self.neuer_vertrag()
        self.mv2 = self.neuer_vertrag(option=False)
        self.lauf = fuehre_aus(self.objekt, FEB, self.user)['lauf']

    def test_storniert_alle_sollstellungen_und_den_lauf(self):
        lauf = storniere_lauf(self.lauf, self.user, 'Lauf war falsch')
        self.assertEqual((lauf.status, lauf.storniert_von_id, lauf.storniert_grund),
                         ('storniert', self.user.id, 'Lauf war falsch'))
        self.assertEqual(self.lauf.status, 'storniert')
        self.assertIsNotNone(lauf.storniert_am)
        self.assertEqual(MietSollstellung.objects.filter(storniert_am__isnull=True).count(), 0)
        self.assertEqual(MietSollstellung.objects.filter(status_cached='storniert').count(), 2)
        self.assertEqual(saldo(self.mv1), D('0'))
        self.assertEqual(saldo(self.mv2), D('0'))
        self.assertEqual(Buchung.objects.filter(storno_von__isnull=False).count(), 4 + 2)
        self.assertEqual(Buchung.objects.count(), 12)

    def test_neuer_lauf_nach_storno_moeglich(self):
        storniere_lauf(self.lauf, self.user, 'x')
        erg = fuehre_aus(self.objekt, FEB, self.user)
        self.assertNotEqual(erg['lauf'].pk, self.lauf.pk)
        self.assertEqual((erg['lauf'].status, erg['lauf'].anzahl), ('commited', 2))
        self.assertEqual(saldo(self.mv1), D('-1428.00'))

    def test_lauf_mit_zahlung_wird_abgewiesen_und_nichts_veraendert(self):
        MietSollstellung.objects.filter(mietvertrag=self.mv2).update(ist_betrag=D('10.00'))
        with self.assertRaises(ValidationError) as ctx:
            storniere_lauf(self.lauf, self.user, 'x')
        self.assertIn('Zahlungen', ' '.join(ctx.exception.messages))
        self.lauf.refresh_from_db()
        self.assertEqual(self.lauf.status, 'commited')
        self.assertEqual(MietSollstellung.objects.filter(storniert_am__isnull=True).count(), 2)
        self.assertEqual(Buchung.objects.filter(storno_von__isnull=False).count(), 0)

    def test_bereits_stornierter_lauf(self):
        storniere_lauf(self.lauf, self.user, 'x')
        with self.assertRaises(ValidationError):
            storniere_lauf(self.lauf, self.user, 'x')

    def test_bereits_einzeln_stornierte_sollstellung_wird_uebersprungen(self):
        ss = MietSollstellung.objects.get(mietvertrag=self.mv1)
        storniere_miet_sollstellung(ss, self.user, 'einzeln')
        storniere_lauf(self.lauf, self.user, 'rest')
        self.assertEqual(MietSollstellung.objects.filter(storniert_am__isnull=True).count(), 0)
        ss.refresh_from_db()
        self.assertEqual(ss.storniert_grund, 'einzeln')
