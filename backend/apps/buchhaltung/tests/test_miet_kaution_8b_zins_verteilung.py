"""Stufe 4f-8b: Sammel-Zinsverteilung (ein Zins-Kontoumsatz auf mehrere Kautionen nach Tagesbestand).

Rechnen (Tagesbestand, Restcent nach groesstem Rest, Summe exakt), Vorschau mit Hash, Pflichtbestaetigung, Kontoumsatz einmal verbucht
(``Kontoumsatz.buchung`` = Buchung der ersten Kaution nach Vertragsnummer), Migration-0086-Constraint, atomares Gesamtstorno.
"""
from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.buchhaltung.models import Buchung, MietKautionBewegung
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services import miet_kaution_zins_service as zs
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_kaution_8b_hilfen import Kaution8bBasis
from apps.buchhaltung.tests.miet_kaution_hilfen import FEB, JAN

VON, BIS = date(2027, 1, 1), date(2027, 1, 31)
ZINSTAG = date(2027, 2, 1)


class RechnenTest(Kaution8bBasis):

    def test_bestandstage_tagesbestand_inklusive_beide_grenzen(self):
        ereignisse = [(date(2027, 1, 1), D('1000.00')), (date(2027, 1, 16), D('500.00'))]
        self.assertEqual(zs.bestandstage(ereignisse, VON, BIS), D('1000.00') * 31 + D('500.00') * 16)

    def test_bestandstage_vorlaeufer_vor_zeitraum_und_abgang(self):
        ereignisse = [(date(2026, 12, 1), D('1000.00')), (date(2027, 1, 11), D('-400.00'))]
        self.assertEqual(zs.bestandstage(ereignisse, VON, BIS), D('1000.00') * 10 + D('600.00') * 21)

    def test_bestandstage_negativ_zaehlt_null_und_ungueltiger_zeitraum(self):
        self.assertEqual(zs.bestandstage([(date(2027, 1, 1), D('-5.00'))], VON, BIS), D('0.00'))
        with self.assertRaises(ValidationError):
            zs.bestandstage([], BIS, VON)

    def test_verteile_betrag_restcent_groesster_rest_summe_exakt(self):
        self.assertEqual(zs.verteile_betrag(D('0.10'), [D('1'), D('1'), D('1')]), [D('0.04'), D('0.03'), D('0.03')])
        self.assertEqual(zs.verteile_betrag(D('10.00'), [D('31000'), D('8000')]), [D('7.95'), D('2.05')])
        for betrag, gewichte in (
            (D('100.00'), [D('1'), D('2'), D('3')]), (D('0.01'), [D('5'), D('5')]), (D('999.99'), [D('7'), D('11'), D('13'), D('17')]),
            (D('12.34'), [D('1')]),
        ):
            with self.subTest(betrag=betrag, gewichte=gewichte):
                anteile = zs.verteile_betrag(betrag, gewichte)
                self.assertEqual(sum(anteile), betrag)
                self.assertEqual(len(anteile), len(gewichte))
                self.assertTrue(all(a >= 0 for a in anteile))

    def test_verteile_betrag_nichts_zu_verteilen(self):
        with self.assertRaises(ValidationError):
            zs.verteile_betrag(D('0.00'), [D('1')])
        with self.assertRaises(ValidationError):
            zs.verteile_betrag(D('1.00'), [D('0')])


class VerteilungTest(Kaution8bBasis):

    def setUp(self):
        super().setUp()
        self.k1 = self.kaution_mit_anlage('1000.00')
        self.mv2 = self.neuer_vertrag(option=False)
        self.k2 = self.kaution_mit_anlage('500.00', mv=self.mv2)
        self.eingang(self.k1, '1000.00', JAN, bank=self.bank18100)
        self.eingang(self.k2, '500.00', date(2027, 1, 16), bank=self.bank18100)
        self.ku = self.neuer_kontoumsatz('10.00', ZINSTAG)

    def erste_kaution(self):
        return min((self.k1, self.k2), key=lambda k: k.mietvertrag.vertragsnummer)

    def test_vorschau_anteile_nach_tagesbestand_summe_exakt_und_schreibt_nichts(self):
        n = self.zustand()
        vor = zs.vorschau_zins_verteilung(self.ku, VON, BIS)
        self.assertEqual(self.zustand(), n)
        anteile = {a['kaution_id']: a for a in vor['anteile']}
        self.assertEqual((anteile[self.k1.pk]['betrag'], anteile[self.k2.pk]['betrag']), (D('7.95'), D('2.05')))
        self.assertEqual((anteile[self.k1.pk]['euro_tage'], anteile[self.k2.pk]['euro_tage']), (D('31000.00'), D('8000.00')))
        self.assertEqual((vor['summe_anteile'], vor['tage']), (D('10.00'), 31))
        self.assertTrue(vor['vorschau_hash'] and vor['bestaetigung_text'])

    def test_buchung_je_kaution_netto_ba049_summe_gleich_umsatz_und_kontoumsatz_einmal_verbucht(self):
        bew = self.zins_verteilung(self.ku, VON, BIS)
        self.assertEqual(len(bew), 2)
        self.assertEqual(sum(b.betrag for b in bew), D('10.00'))
        buchungen = [Buchung.objects.get(miet_kaution_bewegung=b) for b in bew]
        for b, buchung in zip(bew, buchungen):
            self.assertEqual((buchung.soll_konto.kontonummer, buchung.haben_konto.kontonummer, buchung.buchungsart.nr), ('18000', '1650', '049'))   # Bank = Konto des Kontoumsatzes
            self.assertEqual((buchung.betrag, buchung.personenkonto_id, buchung.steuer_kz), (b.betrag, None, ''))
            self.assertEqual((b.typ, b.kontoumsatz_id, b.datum), ('zins', self.ku.pk, ZINSTAG))
        self.ku.refresh_from_db()
        self.assertEqual(self.ku.status, 'verbucht')
        self.assertEqual(self.ku.buchung_id, buchungen[0].pk)                     # Konvention: Buchung der ersten Kaution (Vertragsnummer)
        self.assertEqual(bew[0].kaution_id, self.erste_kaution().pk)
        self.assertEqual(ks.bestand_am(self.k1) + ks.bestand_am(self.k2), D('1510.00'))
        a = ks.abstimmung_miet_kautionen(self.objekt)
        self.assertEqual(a['k1']['status'], 'ok')

    def test_hash_und_bestaetigung_pflicht(self):
        vor = zs.vorschau_zins_verteilung(self.ku, VON, BIS)
        n = self.zustand()
        with self.assertRaises(ValidationError):
            zs.erfasse_zins_verteilung(self.ku, VON, BIS, self.user, vorschau_hash=None, bestaetigt=True)
        with self.assertRaises(ValidationError):
            zs.erfasse_zins_verteilung(self.ku, VON, BIS, self.user, vorschau_hash=vor['vorschau_hash'], bestaetigt=False)
        with self.assertRaises(ValidationError):
            zs.erfasse_zins_verteilung(self.ku, VON, BIS, self.user, vorschau_hash=vor['vorschau_hash'])
        self.assertEqual(self.zustand(), n)

    def test_veraltete_vorschau_409_und_nichts_geschrieben(self):
        vor = zs.vorschau_zins_verteilung(self.ku, VON, BIS)
        mv3 = self.neuer_vertrag(option=False)
        k3 = self.kaution_mit_anlage('500.00', mv=mv3)
        self.eingang(k3, '500.00', JAN, bank=self.bank18100)                       # dritte zinsfaehige Kaution -> Verteilung aendert sich
        n = self.zustand()
        with self.assertRaises(ks.MietKautionKonflikt):
            zs.erfasse_zins_verteilung(self.ku, VON, BIS, self.user, vorschau_hash=vor['vorschau_hash'], bestaetigt=True)
        self.assertEqual(self.zustand(), n)

    def test_auswahl_kaution_ids_und_unzulaessige_kaution(self):
        bew = self.zins_verteilung(self.ku, VON, BIS, kaution_ids=[self.k1.pk])
        self.assertEqual([(b.kaution_id, b.betrag) for b in bew], [(self.k1.pk, D('10.00'))])

    def test_kaution_ohne_anlagekonto_wird_ausgeschlossen_gemeldet(self):
        k3 = self.neue_kaution('500.00', mv=self.neuer_vertrag(option=False), raten=None)
        vor = zs.vorschau_zins_verteilung(self.ku, VON, BIS)
        self.assertIn(k3.pk, [a['kaution_id'] for a in vor['ausgeschlossen']])
        with self.assertRaises(ValidationError):
            zs.vorschau_zins_verteilung(self.ku, VON, BIS, kaution_ids=[k3.pk])

    def test_ausgeschlossene_kaution_mit_bestand_im_zeitraum_harter_fehler_keine_stille_umverteilung(self):
        k3 = self.neue_kaution('800.00', mv=self.neuer_vertrag(option=False), raten=None)             # Barkaution OHNE Anlagekonto
        self.eingang(k3, '800.00', JAN, bank=self.bank18100)
        with self.assertRaisesMessage(ValidationError, 'keine stille Umverteilung'):
            zs.vorschau_zins_verteilung(self.ku, VON, BIS)
        n = self.zustand()
        with self.assertRaises(ValidationError):
            zs.erfasse_zins_verteilung(self.ku, VON, BIS, self.user, vorschau_hash='x', bestaetigt=True)
        self.assertEqual(self.zustand(), n)
        # bewusste Auswahl der beteiligten Kautionen: erlaubt
        vor = zs.vorschau_zins_verteilung(self.ku, VON, BIS, kaution_ids=[self.k1.pk, self.k2.pk])
        self.assertEqual(vor['summe_anteile'], D('10.00'))

    def test_abgeschlossene_kaution_mit_bestand_im_zeitraum_harter_fehler(self):
        self.abrechnung(self.k2)
        self.rueckzahlung(self.k2, '500.00', datum=date(2027, 1, 20))                                  # Phase -> abgeschlossen
        self.k2.refresh_from_db()
        self.assertEqual(self.k2.phase, 'abgeschlossen')
        with self.assertRaisesMessage(ValidationError, 'keine stille Umverteilung'):
            zs.vorschau_zins_verteilung(self.ku, VON, BIS)
        with self.assertRaisesMessage(ValidationError, 'Zinsen können nur im laufenden Mietverhältnis'):
            zs.vorschau_zins_verteilung(self.ku, VON, BIS, kaution_ids=[self.k2.pk])

    def test_zeitraum_pruefungen(self):
        with self.assertRaises(ValidationError):
            zs.vorschau_zins_verteilung(self.ku, BIS, VON)
        with self.assertRaises(ValidationError):
            zs.vorschau_zins_verteilung(self.ku, VON, date(2027, 2, 2))                 # nach der Gutschrift
        with self.assertRaises(ValidationError):
            zs.vorschau_zins_verteilung(self.ku, date(2025, 1, 1), BIS)                 # laenger als 366 Tage

    def test_kein_bestand_im_zeitraum_nichts_zu_verteilen(self):
        with self.assertRaises(ValidationError):
            zs.vorschau_zins_verteilung(self.ku, date(2026, 6, 1), date(2026, 6, 30))

    def test_ausgang_oder_verbucht_oder_fremdes_objekt_abgelehnt(self):
        ku_aus = self.neuer_kontoumsatz('-10.00', ZINSTAG)
        with self.assertRaises(ValidationError):
            zs.vorschau_zins_verteilung(ku_aus, VON, BIS)
        self.zins_verteilung(self.ku, VON, BIS)
        with self.assertRaises((ValidationError, ks.MietKautionKonflikt)):
            zs.vorschau_zins_verteilung(self.ku, VON, BIS)

    def test_gesamtstorno_atomar_ueber_jede_einzelbewegung(self):
        bew = self.zins_verteilung(self.ku, VON, BIS)
        s = self.storno(bew[1])                                                          # Storno einer Teilbewegung storniert ALLE
        for b in bew:
            b.refresh_from_db()
            self.assertIsNotNone(b.storniert_am)
        self.assertEqual(MietKautionBewegung.objects.filter(typ='storno', storno_von__in=bew).count(), 2)
        self.assertEqual(ks.bestand_am(self.k1) + ks.bestand_am(self.k2), D('1500.00'))
        self.ku.refresh_from_db()
        self.assertNotEqual(self.ku.status, 'verbucht')
        self.assertIsNone(self.ku.buchung_id)
        self.assertEqual(self.hauptbuch_1650(), D('1500.00'))
        self.assertIsNotNone(s)
        self.assertEqual(ks.abstimmung_miet_kautionen(self.objekt)['k1']['status'], 'ok')

    def test_nach_gesamtstorno_erneut_verteilbar(self):
        bew = self.zins_verteilung(self.ku, VON, BIS)
        self.storno(bew[0])
        bew2 = self.zins_verteilung(self.ku, VON, BIS)
        self.assertEqual(sum(b.betrag for b in bew2), D('10.00'))

    def test_zinsen_kumuliert_je_kaution(self):
        self.zins_verteilung(self.ku, VON, BIS)
        self.assertEqual((ks.zinsen_kumuliert(self.k1), ks.zinsen_kumuliert(self.k2)), (D('7.95'), D('2.05')))

    def test_constraint_zwei_aktive_zins_je_kontoumsatz_und_kaution_verboten(self):
        """Migration 0086: je (Kontoumsatz, Kaution) hoechstens eine aktive Zinsbewegung; je Kontoumsatz aber mehrere Kautionen erlaubt."""
        MietKautionBewegung.objects.create(kaution=self.k1, typ='zins', betrag=D('1.00'), datum=ZINSTAG, kontoumsatz=self.ku, erstellt_von=self.user)
        MietKautionBewegung.objects.create(kaution=self.k2, typ='zins', betrag=D('1.00'), datum=ZINSTAG, kontoumsatz=self.ku, erstellt_von=self.user)
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietKautionBewegung.objects.create(
                kaution=self.k1, typ='zins', betrag=D('1.00'), datum=ZINSTAG, kontoumsatz=self.ku, erstellt_von=self.user,
            )

    def test_constraint_eingang_je_kontoumsatz_weiter_eindeutig(self):
        ku = self.neuer_kontoumsatz('100.00', FEB)
        MietKautionBewegung.objects.create(kaution=self.k1, typ='eingang', betrag=D('100.00'), datum=FEB, kontoumsatz=ku, erstellt_von=self.user)
        with self.assertRaises(IntegrityError), transaction.atomic():
            MietKautionBewegung.objects.create(
                kaution=self.k2, typ='eingang', betrag=D('100.00'), datum=FEB, kontoumsatz=ku, erstellt_von=self.user,
            )
