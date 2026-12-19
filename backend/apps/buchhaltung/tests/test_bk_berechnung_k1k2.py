"""Phase 6b-2: K1 (Mietergruppen: steuerpflichtig netto + USt, steuerfrei brutto) und K2 (USt direkt auf die Differenz, auch bei Erstattung).

Aufbau: zwei Einheiten, Schluessel 'einheiten' (je Haelfte, ganzjaehrig, daher exakt). Ist nur ein Vertrag da, ist die andere Einheit
Leerstand und der Mieter traegt genau die Haelfte der Position.
"""

from apps.buchhaltung.models import MietBKKostenposition
from apps.buchhaltung.services import bk_vorauszahlung_service as vorauszahlung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_berechnung_basis import BerechnungsBasis

BEGR = 'Vorauszahlungen aus dem Altsystem'


class K1Basis(BerechnungsBasis):

    def halb(self, abr, anteil_netto, anteil_ust='0.00', **kw):
        """Position ``einheiten`` mit dem doppelten Betrag: jede der zwei Einheiten traegt genau ``anteil_*``."""
        return self.position(abr, D(anteil_netto) * 2, D(anteil_ust) * 2, 'einheiten', **kw)

    def altsystem(self, abr, vertrag, netto, ust='0.00'):
        vorauszahlung.setze_altsystem_vorauszahlung(vertrag, D(netto), D(ust), BEGR, self.user, abrechnung=abr)
        abr.refresh_from_db()


class MietergruppenTest(K1Basis):

    def test_steuerpflichtig_netto_plus_ust_und_steuerfrei_brutto_nebeneinander(self):
        v1 = self.vertrag_abr(self.e1, art='gewerbe', option=True, satz='19.00')
        v2 = self.vertrag_abr(self.e2, option=False)
        abr = self.abrechnung()
        self.halb(abr, '500.00', '95.00')                                # Beleg: 1000 netto + 190 USt, je Haelfte 500 + 95
        e = self.rechne(abr)
        m1, m2 = self.mieter_von(e, v1), self.mieter_von(e, v2)
        self.assertEqual((m1.umsatzsteuer_option, m1.ust_satz), (True, D('19.00')))
        self.assertEqual((m1.kosten_netto, m1.kosten_ust, m1.kosten_brutto), (D('500.00'), D('95.00'), D('595.00')))
        self.assertEqual((m2.umsatzsteuer_option, m2.ust_satz), (False, D('0.00')))
        self.assertEqual((m2.kosten_netto, m2.kosten_ust, m2.kosten_brutto), (D('595.00'), D('0.00'), D('595.00')))     # Belegbrutto

    def test_ust_je_mieter_auf_die_summe_der_nettoanteile_nicht_je_position(self):
        """USt = round(Summe Netto x Satz), nicht Summe der je Position gerundeten USt: 3 x 0,50 netto = 1,50 -> 0,285 -> 0,29 (nicht 3 x 0,10)."""
        v1 = self.vertrag_abr(self.e1, art='gewerbe', option=True)
        self.vertrag_abr(self.e2, art='gewerbe', option=True)
        abr = self.abrechnung()
        for i in range(3):
            self.halb(abr, '0.50', '0.10', code='hauswart', bezeichnung=f'p{i}')
        m = self.mieter_von(self.rechne(abr), v1)
        self.assertEqual((m.kosten_netto, m.kosten_ust, m.kosten_brutto), (D('1.50'), D('0.29'), D('1.79')))

    def test_satz_7_prozent_am_vertrag(self):
        v1 = self.vertrag_abr(self.e1, art='gewerbe', option=True, satz='7.00')
        abr = self.abrechnung()
        self.halb(abr, '200.00', '14.00')
        m = self.mieter_von(self.rechne(abr), v1)
        self.assertEqual((m.ust_satz, m.kosten_netto, m.kosten_ust, m.kosten_brutto), (D('7.00'), D('200.00'), D('14.00'), D('214.00')))

    def test_ust_option_aber_objekt_ohne_steuer_wird_brutto_abgerechnet_mit_warnung(self):
        from apps.objekte.models import Objekt
        Objekt.objects.filter(pk=self.objekt.pk).update(umsatzsteuer_pflichtig=False)
        self.objekt.refresh_from_db()
        v1 = self.vertrag_abr(self.e1, art='gewerbe', option=True)
        abr = self.abrechnung()
        self.halb(abr, '500.00', '95.00')
        e = self.rechne(abr)
        m = self.mieter_von(e, v1)
        self.assertEqual((m.umsatzsteuer_option, m.kosten_netto, m.kosten_ust, m.kosten_brutto), (False, D('595.00'), D('0.00'), D('595.00')))
        warnung = next(h for h in e.hinweise if h['code'] == 'ust_vertrag_ohne_satz')
        self.assertEqual((warnung['schwere'], warnung['mietvertrag_id']), ('warnung', v1.pk))
        self.assertIn('nicht umsatzsteuerpflichtig', warnung['meldung'])

    def test_ust_option_mit_satz_null_wird_brutto_abgerechnet_mit_warnung(self):
        v1 = self.vertrag_abr(self.e1, art='gewerbe', option=True, satz='0.00')
        abr = self.abrechnung()
        self.halb(abr, '500.00', '95.00')
        e = self.rechne(abr)
        self.assertEqual(self.mieter_von(e, v1).kosten_brutto, D('595.00'))
        self.assertIn('ust_vertrag_ohne_satz', self.codes(e.hinweise))

    def test_steuerfreier_vertrag_hat_nie_ust(self):
        v1 = self.vertrag_abr(self.e1)
        abr = self.abrechnung()
        self.halb(abr, '500.00', '95.00')
        self.altsystem(abr, v1, '100.00')
        m = self.mieter_von(self.rechne(abr), v1)
        self.assertEqual((m.kosten_ust, m.ergebnis_ust, m.vz_altsystem_ust), (D('0.00'), D('0.00'), D('0.00')))
        self.assertEqual((m.ergebnis_netto, m.ergebnis_brutto), (D('495.00'), D('495.00')))


class Warnung2Test(K1Basis):

    def _voll(self, abr, position):
        MietBKKostenposition.objects.filter(pk=position.pk).update(vorsteuer_kz_info='voll')

    def test_w2_vorsteuer_voll_und_anteil_eines_steuerfreien_vertrags(self):
        self.vertrag_abr(self.e1, art='gewerbe', option=True)
        v2 = self.vertrag_abr(self.e2)
        abr = self.abrechnung()
        self._voll(abr, self.halb(abr, '500.00', '95.00'))
        h = next(h for h in self.rechne(abr).hinweise if h['code'] == 'vorsteuer_voll_steuerfreier_mieter')
        self.assertEqual((h['schwere'], h['mietvertraege']), ('warnung', [v2.vertragsnummer]))

    def test_w2_nicht_bei_ausschliesslich_steuerpflichtigen_oder_anderem_kennzeichen(self):
        self.vertrag_abr(self.e1, art='gewerbe', option=True)
        self.vertrag_abr(self.e2, art='gewerbe', option=True)
        abr = self.abrechnung()
        self._voll(abr, self.halb(abr, '500.00', '95.00'))
        self.assertNotIn('vorsteuer_voll_steuerfreier_mieter', self.codes(self.rechne(abr).hinweise))

    def test_w2_nicht_ohne_anteil_des_steuerfreien_vertrags(self):
        """Der steuerfreie Vertrag traegt die Position nicht (Kostenart nicht vereinbart) -> keine Warnung."""
        self.vertrag_abr(self.e1, art='gewerbe', option=True, arten=('hauswart',), alle=False)
        self.vertrag_abr(self.e2, alle=False, arten=('versicherung',))
        abr = self.abrechnung()
        self._voll(abr, self.halb(abr, '500.00', '95.00'))
        self.assertNotIn('vorsteuer_voll_steuerfreier_mieter', self.codes(self.rechne(abr).hinweise))


class HalfUpUndDifferenzTest(K1Basis):
    """Kostenanteil X (Haelfte der Position); Vorauszahlung = 2X als Altsystem (Erstattung X), also ergebnis_netto = -X."""

    # (Anteil netto, Satz, USt auf den Anteil) - Grenzfaelle der Cent-Rundung HALF_UP
    FAELLE = [
        ('0.50', '19.00', '0.10'),     # 0,0950 -> aufrunden
        ('0.50', '7.00', '0.04'),      # 0,0350
        ('0.30', '19.00', '0.06'),     # 0,0570
        ('0.24', '19.00', '0.05'),     # 0,0456
        ('0.02', '19.00', '0.00'),     # 0,0038 -> abrunden
        ('10.50', '19.00', '2.00'),    # 1,9950
        ('1.15', '7.00', '0.08'),      # 0,0805
    ]

    def _lauf(self, anteil, satz, ust):
        v1 = self.vertrag_abr(self.e1, art='gewerbe', option=True, satz=satz)
        abr = self.abrechnung()
        self.halb(abr, anteil, '0.00')
        m = self.mieter_von(self.rechne(abr), v1)
        self.assertEqual((m.kosten_netto, m.kosten_ust), (D(anteil), D(ust)))
        self.altsystem(abr, v1, D(anteil) * 2)                         # Vorauszahlung doppelt so hoch -> Erstattung in Hoehe des Anteils
        m = self.mieter_von(self.rechne(abr), v1)
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.richtung), (-D(anteil), -D(ust), 'erstattung' if D(anteil) else None))
        self.assertEqual(m.ergebnis_brutto, -(D(anteil) + D(ust)))
        self.assertEqual(m.buchung_brutto, m.ergebnis_brutto)

    def test_ust_direkt_auf_die_differenz_nicht_differenz_der_ust(self):
        """Kosten 0,03 netto, Vorauszahlung 0,01: Differenz 0,02 -> USt 0,0038 -> 0,00 (Differenz der USt waere 0,01 - 0,00 = 0,01)."""
        v1 = self.vertrag_abr(self.e1, art='gewerbe', option=True)
        abr = self.abrechnung()
        self.halb(abr, '0.03')
        self.altsystem(abr, v1, '0.01', '0.00')
        m = self.mieter_von(self.rechne(abr), v1)
        self.assertEqual((m.kosten_ust, m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto), (D('0.01'), D('0.02'), D('0.00'), D('0.02')))

    def test_erstattung_und_nachzahlung_gegenueber_derselben_basis(self):
        v1 = self.vertrag_abr(self.e1, art='gewerbe', option=True)
        abr = self.abrechnung()
        self.halb(abr, '500.00', '95.00')
        self.altsystem(abr, v1, '600.00', '114.00')
        m = self.mieter_von(self.rechne(abr), v1)
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto, m.richtung), (D('-100.00'), D('-19.00'), D('-119.00'), 'erstattung'))
        self.altsystem(abr, v1, '400.00', '76.00')
        m = self.mieter_von(self.rechne(abr), v1)
        self.assertEqual((m.ergebnis_netto, m.ergebnis_ust, m.ergebnis_brutto, m.richtung), (D('100.00'), D('19.00'), D('119.00'), 'nachzahlung'))
        self.altsystem(abr, v1, '500.00', '95.00')
        m = self.mieter_von(self.rechne(abr), v1)
        self.assertEqual((m.ergebnis_brutto, m.richtung), (D('0.00'), None))


def _fall(anteil, satz, ust):
    def test(self):
        self._lauf(anteil, satz, ust)
    test.__doc__ = f'Anteil {anteil} netto bei {satz} % -> USt {ust}; Erstattung vorzeichentreu'
    return test


for _i, (_a, _s, _u) in enumerate(HalfUpUndDifferenzTest.FAELLE):
    setattr(HalfUpUndDifferenzTest, f'test_half_up_fall_{_i}_{_a.replace(".", "_")}_bei_{_s[:-3]}', _fall(_a, _s, _u))
