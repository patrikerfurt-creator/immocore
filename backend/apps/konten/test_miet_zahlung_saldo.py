"""Stufe 4a-2: Saldo und Kontoauszug des Mieterkontos auf Basis der Mietzahlungen (N1/J3).

Haben = Summe aktiver MietZahlung.betrag (Zahlungsdatum, nicht Periode); Soll = Brutto der nicht
stornierten Sollstellungen; saldo = haben - soll (negativ = Rueckstand, Ueberzahlung positiv).
Stornierte Zahlungen: als Zeile sichtbar (storniert=True, status 'storniert'), nie im Saldo.
Eigentuemerkonto-Pfade bleiben unveraendert (F8).
"""
from datetime import date
from decimal import Decimal

from django.db.models import Sum

from apps.buchhaltung.models import Buchung, HausgeldSollstellung, MietSollstellung, MietZahlung
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.services.miet_zahlung_service import (
    hebe_zuordnung_auf, storniere_miet_zahlung, verrechne_guthaben,
)
from apps.buchhaltung.tests.miet_basis import D, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import FEB, MAERZ, Z1, Z2, Z3, ZahlungsBasis
from apps.konten.models import Konto
from apps.konten.services.personenkonto_service import baue_kontoauszug, saldi_je_personenkonto
from apps.objekte.models import Einheit
from apps.personen.models import EigentumsVerhaeltnis, Person


class SaldoBasis(ZahlungsBasis):

    def saldo(self, pk=None, **kw):
        pk = pk or self.mv.personenkonto
        return saldi_je_personenkonto([pk], **kw)[pk.id]

    def auszug(self, pk=None, **kw):
        return baue_kontoauszug(pk or self.mv.personenkonto, **kw)

    def pruefe_invariante(self):
        """Summe(aktive zahlung.betrag) = Summe(ist_betrag nicht stornierter Sollstellungen) + Summe(Guthaben)."""
        aktive = MietZahlung.objects.filter(status='aktiv')
        zahlungen = aktive.aggregate(s=Sum('betrag'))['s'] or D('0')
        ist = MietSollstellung.objects.filter(storniert_am__isnull=True).aggregate(s=Sum('ist_betrag'))['s'] or D('0')
        guthaben = sum((z.guthaben for z in aktive), D('0'))
        self.assertEqual(zahlungen, ist + guthaben)


class SaldoTest(SaldoBasis):

    def test_ohne_zahlung_rueckstand(self):
        self.sollstellung()
        s = self.saldo()
        self.assertEqual((s['soll'], s['haben'], s['saldo']), (D('1428.00'), D('0'), D('-1428.00')))

    def test_teilzahlung(self):
        self.sollstellung()
        self.zahle('1000.00')
        s = self.saldo()
        self.assertEqual((s['soll'], s['haben'], s['saldo']), (D('1428.00'), D('1000.00'), D('-428.00')))
        self.pruefe_invariante()

    def test_vollzahlung_saldo_null(self):
        self.sollstellung()
        self.zahle('1428.00')
        self.assertEqual(self.saldo()['saldo'], D('0.00'))

    def test_ueberzahlung_ist_positiver_saldo(self):
        self.sollstellung()
        self.zahle('1500.00')
        s = self.saldo()
        self.assertEqual((s['soll'], s['haben'], s['saldo']), (D('1428.00'), D('1500.00'), D('72.00')))
        self.pruefe_invariante()

    def test_zahlung_ohne_sollstellung_ist_guthaben(self):
        self.zahle('300.00')
        self.assertEqual(self.saldo()['saldo'], D('300.00'))

    def test_haben_ist_nicht_ist_betrag(self):
        """Die Haben-Seite kommt aus den Zahlungen: ein manuell gesetzter ist_betrag aendert den Saldo nicht."""
        ss = self.sollstellung()
        MietSollstellung.objects.filter(pk=ss.pk).update(ist_betrag=D('428.00'))
        self.assertEqual(self.saldo()['saldo'], D('-1428.00'))

    def test_wirtschaftsjahr_filter_nach_zahlungsdatum_nicht_nach_periode(self):
        """Sollstellung 12/2027, Zahlung 01/2028: das Haben zaehlt im WJ 2028."""
        wj28 = lege_wj(self.objekt, 2028)
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='18000', kontoname='Bank')
        self.sollstellung(date(2027, 12, 1))
        self.zahle('1428.00', date(2028, 1, 5))
        s27 = self.saldo(wirtschaftsjahr_id=str(self.wj.id))
        s28 = self.saldo(wirtschaftsjahr_id=str(wj28.id))
        self.assertEqual((s27['soll'], s27['haben']), (D('1428.00'), D('0')))
        self.assertEqual((s28['soll'], s28['haben']), (D('0'), D('1428.00')))
        self.assertEqual(self.saldo()['saldo'], D('0.00'))

    def test_stornierte_zahlung_zaehlt_nicht(self):
        self.sollstellung()
        z = self.zahle('1428.00')
        storniere_miet_zahlung(z, 'x', self.user)
        s = self.saldo()
        self.assertEqual((s['haben'], s['saldo']), (D('0'), D('-1428.00')))
        self.pruefe_invariante()

    def test_aufheben_und_verrechnen_aendern_den_saldo_nicht(self):
        self.sollstellung(FEB)
        z = self.zahle('1428.00')
        self.assertEqual(self.saldo()['saldo'], D('0.00'))
        hebe_zuordnung_auf(z, 'x', self.user)
        self.assertEqual(self.saldo()['saldo'], D('0.00'))       # Betrag ist Guthaben, Sollstellung wieder offen
        self.assertEqual(self.saldo()['haben'], D('1428.00'))
        self.pruefe_invariante()
        verrechne_guthaben(z, self.user, verrechnungsdatum=date(2027, 2, 20))
        self.assertEqual(self.saldo()['saldo'], D('0.00'))
        self.pruefe_invariante()

    def test_stornierte_sollstellung_zaehlt_nicht_im_soll(self):
        ss = self.sollstellung()
        storniere_miet_sollstellung(ss, self.user, 'x')
        s = self.saldo()
        self.assertEqual((s['soll'], s['haben'], s['saldo']), (D('0'), D('0'), D('0')))

    def test_mehrere_mieter_getrennt(self):
        andere = self.neuer_vertrag()
        self.sollstellung()
        self.sollstellung(mv=andere)
        self.zahle('1428.00')
        salden = saldi_je_personenkonto([self.mv.personenkonto, andere.personenkonto])
        self.assertEqual(salden[self.mv.personenkonto.id]['saldo'], D('0.00'))
        self.assertEqual(salden[andere.personenkonto.id]['saldo'], D('-1428.00'))

    def test_invariante_ueber_gemischten_bestand(self):
        self.sollstellung(FEB)
        self.sollstellung(MAERZ)
        self.zahle('1000.00', Z1)
        self.zahle('2000.00', Z2)
        z3 = self.zahle('1500.00', Z3)         # 4500 gezahlt, 2856 gefordert -> 1644 Guthaben
        self.pruefe_invariante()
        self.assertEqual(self.saldo()['saldo'], D('1644.00'))
        storniere_miet_zahlung(z3, 'x', self.user)
        self.pruefe_invariante()
        self.assertEqual(self.saldo()['saldo'], D('144.00'))


class KontoauszugTest(SaldoBasis):

    def test_zeilen_zahlung_und_sollstellung(self):
        ss = self.sollstellung()
        z = self.zahle('1500.00', Z1, buchungstext='Ueberweisung Februar')
        auszug = self.auszug()
        soll_zeile, zahl_zeile = auszug['positionen']
        self.assertEqual((soll_zeile['typ'], soll_zeile['id'], soll_zeile['soll'], soll_zeile['haben'],
                          soll_zeile['ist_betrag'], soll_zeile['saldo']),
                         ('sollstellung', str(ss.id), 1428.0, None, 1428.0, -1428.0))
        self.assertEqual(soll_zeile['status'], 'ausgeglichen')
        self.assertEqual(
            (zahl_zeile['typ'], zahl_zeile['id'], zahl_zeile['soll'], zahl_zeile['haben'], zahl_zeile['saldo']),
            ('buchung', str(z.buchung_id), None, 1500.0, 72.0),
        )
        self.assertEqual((zahl_zeile['zahlung_id'], zahl_zeile['guthaben'], zahl_zeile['betrag_zugeordnet'], zahl_zeile['status']),
                         (str(z.id), 72.0, 1428.0, 'aktiv'))
        self.assertEqual((zahl_zeile['storniert'], zahl_zeile['opos_nr'], zahl_zeile['ist_betrag']), (False, None, None))
        self.assertEqual(zahl_zeile['buchungstext'], 'Zahlung Ueberweisung Februar')
        self.assertEqual(zahl_zeile['bu_nr'], z.buchung.belegnr)
        self.assertTrue(zahl_zeile['hat_detail'])
        self.assertEqual(auszug['saldo_gesamt'], 72.0)

    def test_chronologie_und_laufender_saldo(self):
        self.sollstellung(FEB)
        self.sollstellung(MAERZ)
        self.zahle('500.00', Z1)
        self.zahle('928.00', date(2027, 3, 5))
        zeilen = self.auszug()['positionen']
        self.assertEqual([(z['buchungsdatum'], z['typ'], z['saldo']) for z in zeilen], [
            ('2027-02-01', 'sollstellung', -1428.0),
            ('2027-02-10', 'buchung', -928.0),
            ('2027-03-01', 'sollstellung', -2356.0),
            ('2027-03-05', 'buchung', -1428.0),
        ])
        self.assertEqual(self.auszug()['saldo_gesamt'], float(self.saldo()['saldo']))

    def test_regel_stornierte_zahlung_sichtbar_aber_ohne_saldowirkung(self):
        self.sollstellung()
        z = self.zahle('1428.00', Z1)
        storniere_miet_zahlung(z, 'Fehlbuchung', self.user)
        auszug = self.auszug()
        soll_zeile, zahl_zeile = auszug['positionen']
        self.assertTrue(zahl_zeile['storniert'])
        self.assertEqual((zahl_zeile['status'], zahl_zeile['storniert_grund'], zahl_zeile['guthaben']),
                         ('storniert', 'Fehlbuchung', 0.0))
        self.assertIsNotNone(zahl_zeile['storniert_am'])
        self.assertEqual(zahl_zeile['saldo'], -1428.0)         # kein Haben-Effekt
        self.assertEqual(auszug['saldo_gesamt'], -1428.0)
        self.assertEqual(soll_zeile['status'], 'offen')
        # Storno-Gegenbuchung und Kopfbuchung tauchen nicht als eigene Zeilen auf
        self.assertEqual(len(auszug['positionen']), 2)

    def test_stornierte_sollstellung_und_zahlung_zusammen(self):
        ss = self.sollstellung()
        z = self.zahle('1428.00', Z1)
        storniere_miet_zahlung(z, 'x', self.user)
        storniere_miet_sollstellung(ss, self.user, 'y')
        auszug = self.auszug()
        self.assertTrue(all(p['storniert'] for p in auszug['positionen']))
        self.assertEqual(auszug['saldo_gesamt'], 0.0)

    def test_wirtschaftsjahr_filter(self):
        wj28 = lege_wj(self.objekt, 2028)
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='18000', kontoname='Bank')
        self.sollstellung(date(2027, 12, 1))
        self.zahle('1428.00', date(2028, 1, 5))
        a27 = self.auszug(wirtschaftsjahr_id=str(self.wj.id))
        a28 = self.auszug(wirtschaftsjahr_id=str(wj28.id))
        self.assertEqual([p['typ'] for p in a27['positionen']], ['sollstellung'])
        self.assertEqual([p['typ'] for p in a28['positionen']], ['buchung'])
        self.assertEqual(self.auszug()['saldo_gesamt'], 0.0)

    def test_verrechnung_ist_keine_eigene_zeile(self):
        self.sollstellung(FEB)
        z = self.zahle('1500.00', Z1)
        self.sollstellung(MAERZ)
        verrechne_guthaben(z, self.user, verrechnungsdatum=date(2027, 3, 3))
        typen = [p['typ'] for p in self.auszug()['positionen']]
        self.assertEqual(typen, ['sollstellung', 'buchung', 'sollstellung'])
        self.assertEqual(self.auszug()['saldo_gesamt'], -1356.0)       # 1500 gezahlt, 2856 gefordert

    def test_mahn_kontoauszug_zeigt_zahlungen(self):
        """Die Korrespondenz liest ``baue_kontoauszug`` — Zahlungszeilen haben soll/haben/saldo/storniert."""
        from apps.korrespondenz.services.kontoauszug_anlage_service import baue_daten
        self.sollstellung()
        self.zahle('500.00', Z1)
        daten = baue_daten(self.mv.personenkonto, date(2027, 12, 31))
        self.assertEqual([(p['soll'], p['haben']) for p in daten['positionen']], [('1428.00', None), (None, '500.00')])
        self.assertEqual(daten['saldo'], '-928.00')


class WegUnberuehrtTest(SaldoBasis):
    """F8: Eigentuemerkonto im selben Objekt bleibt von Mietzahlungen unberuehrt."""

    def setUp(self):
        super().setUp()
        ev_einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr='EV1', einheit_typ='Gewerbe', lage='OG')
        self.ev = EigentumsVerhaeltnis.objects.create(
            einheit=ev_einheit, person=Person.objects.create(person_typ='200', nachname='Eigentuemer'),
            beginn=date(2024, 1, 1),
        )
        self.ev_pk = self.ev.personenkonto
        HausgeldSollstellung.objects.create(
            objekt=self.objekt, eigentumsverhaeltnis=self.ev, sollstellungs_typ='hausgeld',
            periode=FEB, faellig_am=FEB, opos_nr='OP-HG-0001', soll_betrag=D('500.00'), erstellt_von=self.user,
        )
        Buchung.objects.create(
            objekt=self.objekt, betrag=D('300.00'), soll_konto=self.bank_konto, personenkonto=self.ev_pk,
            buchungsdatum=date(2027, 2, 5), wirtschaftsjahr=self.wj, status='festgeschrieben', erstellt_von=self.user,
        )

    def test_eigentuemer_saldo_und_auszug_unveraendert_durch_mietzahlungen(self):
        vorher = (saldi_je_personenkonto([self.ev_pk])[self.ev_pk.id], baue_kontoauszug(self.ev_pk))
        self.assertEqual(vorher[0]['saldo'], D('-200.00'))
        self.sollstellung()
        self.zahle('1500.00', Z1)
        storniere_miet_zahlung(self.zahle('100.00', Z2), 'x', self.user)
        nachher = (saldi_je_personenkonto([self.ev_pk])[self.ev_pk.id], baue_kontoauszug(self.ev_pk))
        self.assertEqual(nachher, vorher)
        self.assertEqual([p['typ'] for p in nachher[1]['positionen']], ['sollstellung', 'buchung'])
        self.assertNotIn('zahlung_id', nachher[1]['positionen'][1])

    def test_mietzahlungsbuchungen_zaehlen_nie_im_eigentuemerkonto(self):
        self.sollstellung()
        self.zahle('1428.00', Z1)
        self.assertEqual(saldi_je_personenkonto([self.ev_pk])[self.ev_pk.id]['haben'], D('300.00'))
        # Mieter- und Eigentuemerkonto gemeinsam berechnet: keine Vermischung
        salden = saldi_je_personenkonto([self.ev_pk, self.mv.personenkonto])
        self.assertEqual(salden[self.ev_pk.id]['saldo'], D('-200.00'))
        self.assertEqual(salden[self.mv.personenkonto.id]['saldo'], D('0.00'))
