"""Review-Fix B1 (Stufe 6c): Zuordnung aufheben bei einer BK-Gutschrift (``quelle='bk_erstattung'``).

Die USt-Teilbuchung der Gutschrift (BA 018, Soll 1776, ``parent_buchung`` = Kopf) gehoert fachlich zum Kopf und darf beim Aufheben einer Zuordnung NICHT gegengebucht werden;
nur die Verrechnungs-Buchungen (Ist-Methode, ohne Parent) werden gedreht. Normale Zahlungen mit Ist-Teilbuchungen (parent = Kopf) bleiben unveraendert.
"""
from datetime import date

from apps.buchhaltung.models import Buchung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.services import ust_voranmeldung_service as uv
from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an
from apps.buchhaltung.services.miet_zahlung_service import hebe_zuordnung_auf, storniere_miet_zahlung, verrechne_guthaben
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D1, KorrekturBasis
from apps.buchhaltung.tests.bk_verbuchen_basis import V2_ALT_GS
from apps.konten.services.personenkonto_service import baue_kontoauszug
from apps.personen.models import Mietvertrag

JAN = (date(2028, 1, 1), date(2028, 1, 31))


class GutschriftBasis(KorrekturBasis):
    METHODE = None

    def setUp(self):
        super().setUp()
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS, methode=self.METHODE)       # G3: V1-Gutschrift 150 + 28,50 = 178,50 (steuerpflichtig)
        self.verbuche(abr, D1)
        self.abr = abr
        (self.gs,) = self.gutschriften(self.v1)
        Mietvertrag.objects.filter(pk=self.v1.pk).update(kaltmiete=D('100.00'), nebenkosten_vorauszahlung=D('0.00'))
        self.v1.refresh_from_db()
        self.miete = legt_miet_sollstellung_an(self.v1, date(2028, 1, 1), self.user)
        self.assertEqual(self.miete.summe_brutto, D('119.00'))
        self.saldo_ohne_gutschrift = self.pk_saldo(self.v1) - D('178.50')

    def summe_1776(self):
        return self.konten_summen(self.v1).get('1776', D('0.00'))

    def gutschrift_buchungen(self):
        return Buchung.objects.filter(miet_zahlung=self.gs)

    def stornos_der_gutschrift(self):
        return Buchung.objects.filter(miet_zahlung=self.gs, storno_von__isnull=False)

    def abstimmung_4d(self):
        a = uv.werte_aus([self.objekt], *JAN)
        eintraege = [x for x in a.abstimmungen if x.kennung == '4d']
        self.assertEqual(len(eintraege), 1)
        return eintraege[0]


class AufhebenSollTest(GutschriftBasis):
    METHODE = 'soll'

    def test_g3_aufheben_laesst_kopf_und_ust_der_gutschrift_stehen(self):
        verrechne_guthaben(self.gs, self.user, D1, [self.miete.pk])
        self.gs.refresh_from_db()
        self.assertEqual(self.gs.betrag_zugeordnet, D('119.00'))
        ust_vorher = self.summe_1776()
        hebe_zuordnung_auf(self.gs, 'Falsche Forderung gewaehlt', self.user)
        self.gs.refresh_from_db()
        self.assertEqual((self.gs.betrag_zugeordnet, self.gs.status), (D('0.00'), 'aktiv'))
        self.assertEqual(self.summe_1776(), ust_vorher)                                    # keine Haben-Gegenbuchung 28,50
        self.assertEqual(self.stornos_der_gutschrift().count(), 0)                         # Soll: keine Verrechnungsbuchung, nichts zu drehen

    def test_g3_nach_aufheben_stimmen_4d_und_nebenbuch(self):
        verrechne_guthaben(self.gs, self.user, D1, [self.miete.pk])
        hebe_zuordnung_auf(self.gs, 'Falsche Forderung gewaehlt', self.user)
        x = self.abstimmung_4d()
        self.assertEqual((x.status, x.betrag), ('ok', D('0.00')), x.text)
        self.assertEqual(self.pk_saldo(self.v1), D('59.50'))                               # 178,50 Gutschrift - 119 Miete
        self.assertEqual(baue_kontoauszug(self.v1.personenkonto)['saldo_gesamt'], float(self.pk_saldo(self.v1)))

    def test_erneutes_verrechnen_nach_aufheben_moeglich(self):
        verrechne_guthaben(self.gs, self.user, D1, [self.miete.pk])
        hebe_zuordnung_auf(self.gs, 'Falsche Forderung gewaehlt', self.user)
        verrechne_guthaben(self.gs, self.user, D1, [self.miete.pk])
        self.gs.refresh_from_db()
        self.assertEqual(self.gs.betrag_zugeordnet, D('119.00'))

    def test_storno_der_kette_nach_aufheben_summen_null(self):
        verrechne_guthaben(self.gs, self.user, D1, [self.miete.pk])
        hebe_zuordnung_auf(self.gs, 'Falsche Forderung gewaehlt', self.user)
        verbuchung.storniere_abrechnung(self.abr.pk, self.user, 'Falsche Kosten erfasst')
        self.assertEqual(self.status(self.abr), 'storniert')
        summen = {}
        for b in self.gutschrift_buchungen().select_related('soll_konto', 'haben_konto'):
            summen[self.seite(b.haben_konto)] = summen.get(self.seite(b.haben_konto), D('0')) + b.betrag
            summen[self.seite(b.soll_konto)] = summen.get(self.seite(b.soll_konto), D('0')) - b.betrag
        self.assertEqual({k: v for k, v in summen.items() if v != 0}, {})                   # Kopf, USt und deren Storno gleichen sich je Konto aus
        self.assertEqual(self.pk_saldo(self.v1), self.saldo_ohne_gutschrift)
        x = self.abstimmung_4d()
        self.assertEqual((x.status, x.betrag), ('ok', D('0.00')), x.text)

    def test_storno_der_gutschrift_direkt_dreht_kopf_und_ust(self):
        """Der vollstaendige Storno (BK-Storno, ``bk_erlaubt``) dreht weiterhin ALLE Originale, auch die USt-Teilbuchung."""
        storniere_miet_zahlung(self.gs, 'Storno der Abrechnung', self.user, bk_erlaubt=True)
        self.assertEqual(self.stornos_der_gutschrift().count(), 2)
        self.assertEqual(self.summe_1776(), D('19.00'))                                    # nur noch die USt der Miete


class AufhebenIstTest(GutschriftBasis):
    METHODE = 'ist'

    def test_g3_ist_nur_verrechnungsbuchungen_werden_gedreht(self):
        verrechne_guthaben(self.gs, self.user, D1, [self.miete.pk])
        verrechnung = list(Buchung.objects.filter(miet_zahlung=self.gs, parent_buchung__isnull=True).exclude(pk=self.gs.buchung_id))
        self.assertGreaterEqual(len(verrechnung), 2)                                       # Erloes (netto 100) und USt 19 der Verrechnung
        kopf_und_ust = list(Buchung.objects.filter(miet_zahlung=self.gs).exclude(pk__in=[b.pk for b in verrechnung]))
        self.assertEqual(len(kopf_und_ust), 2)
        ust_vorher = self.summe_1776()
        hebe_zuordnung_auf(self.gs, 'Falsche Forderung gewaehlt', self.user)
        gedreht = {b.storno_von_id for b in self.stornos_der_gutschrift()}
        self.assertEqual(gedreht, {b.pk for b in verrechnung})
        for b in kopf_und_ust:
            self.assertFalse(b.stornobuchungen.exists(), b.buchungstext)                    # Kopf und USt-Teil der Gutschrift bleiben
        self.assertEqual(self.summe_1776(), ust_vorher - D('19.00'))                         # nur die 19 der Verrechnung (Haben) sind wieder weg
        self.assertEqual(self.summe_1776(), D('-28.50'))                                     # es bleibt allein die USt-Minderung der Gutschrift

    def test_g3_ist_4d_ok_und_storno_der_kette_summen_null(self):
        verrechne_guthaben(self.gs, self.user, D1, [self.miete.pk])
        hebe_zuordnung_auf(self.gs, 'Falsche Forderung gewaehlt', self.user)
        x = self.abstimmung_4d()
        self.assertEqual((x.status, x.betrag), ('ok', D('0.00')), x.text)
        verbuchung.storniere_abrechnung(self.abr.pk, self.user, 'Falsche Kosten erfasst')
        summen = {}
        for b in self.gutschrift_buchungen().select_related('soll_konto', 'haben_konto'):
            summen[self.seite(b.haben_konto)] = summen.get(self.seite(b.haben_konto), D('0')) + b.betrag
            summen[self.seite(b.soll_konto)] = summen.get(self.seite(b.soll_konto), D('0')) - b.betrag
        self.assertEqual({k: v for k, v in summen.items() if v != 0}, {})
        self.assertEqual(self.pk_saldo(self.v1), self.saldo_ohne_gutschrift)


class AufhebenNormaleZahlungUnveraendertTest(KorrekturBasis):
    """(d) Eine normale Zahlung (nicht bk_erstattung) mit Ist-Teilbuchungen (parent = Kopf): Aufheben dreht die Teilbuchungen, der Kopf bleibt."""

    def test_ist_teilbuchungen_werden_gedreht_kopf_bleibt(self):
        self.verbuchte_v1(methode='ist')
        z = self.zahl_ss(self.sollstellungen(self.v1)[0], D1)
        teile = list(Buchung.objects.filter(miet_zahlung=z, parent_buchung_id=z.buchung_id))
        self.assertEqual(len(teile), 2)                                                     # Erloes und USt (Ist)
        hebe_zuordnung_auf(z, 'Falsche Forderung gewaehlt', self.user)
        gedreht = {b.storno_von_id for b in Buchung.objects.filter(miet_zahlung=z, storno_von__isnull=False)}
        self.assertEqual(gedreht, {b.pk for b in teile})
        self.assertFalse(Buchung.objects.get(pk=z.buchung_id).stornobuchungen.exists())
