"""T0 (Stufe 4f-4a, F8): Charakterisierung des bestehenden WEG-Saldovortrags.

Haelt den heutigen Ist-Zustand von ``buche_saldovortrag`` (services/saldovortrag_service.py) und des
Endpunkts ``personenkonten/<id>/saldovortrag/`` fest, BEVOR der Mieter-Saldovortrag (eigener Service,
eigene Ressource) entsteht. Der WEG-Pfad darf durch 4f-4 nicht regredieren: dieser Test muss vor und nach
den Mieter-Aenderungen unveraendert gruen sein.

Erfasst werden Soll- und Haben-Fall mit je zwei Zeilen: alle Felder der HausgeldSollstellung, der
SollstellungSplits und der Buchungen (Konten, Beine, BA, Buchungstexte, WJ, Vorzeichen) sowie die
Antwort des Endpunkts. Es werden KEINE Produktivdaten verwendet.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, Buchungsart, HausgeldSollstellung, SollstellungSplit
from apps.buchhaltung.services.saldovortrag_service import buche_saldovortrag
from apps.konten.models import Konto
from apps.objekte.models import Einheit, Objekt, Wirtschaftsjahr
from apps.personen.models import EigentumsVerhaeltnis, Person

D = Decimal
STICHTAG = date(2026, 1, 1)


class WegSaldovortragBasis(TestCase):
    """WEG-Objekt mit WJ 2026, Konten 41900/90080, BA 900/910 und zwei Eigentuemern (je ein Personenkonto)."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('weg-savo', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.objekt = Objekt.objects.create(
            bezeichnung='WEG Savo', objektnummer='990501', objekt_typ='WEG',
            strasse='Teststr. 1', plz='60000', ort='Teststadt', verwaltung_seit=date(2020, 1, 1),
        )
        self.wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2026, beginn_monat=1, status='offen')
        self.k_90080 = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='90080', kontoname='Saldenvortraege Debitoren')
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41900', kontoname='Erloese HG')
        for nr, kuerzel, bez in (('900', 'B900', 'Hausgeld'), ('910', 'B910', 'Ruecklage')):
            Buchungsart.objects.update_or_create(nr=nr, defaults=dict(
                kuerzel=kuerzel, bezeichnung=bez, erloeskonto_default_nr='41900',
                bankkonto_typ='bewirtschaftung', system_buchungsart=False,
            ))
        self.ba_900 = Buchungsart.objects.get(nr='900')
        self.ba_910 = Buchungsart.objects.get(nr='910')
        self.ba_99 = Buchungsart.objects.get(nr='99')
        self.ev_soll = self._eigentuemer('1', 'EigSoll')
        self.ev_haben = self._eigentuemer('2', 'EigHaben')

    def _eigentuemer(self, einheit_nr, name):
        einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr=einheit_nr, einheit_typ='Wohnung', lage='EG')
        person = Person.objects.create(person_typ='200', nachname=name)
        return EigentumsVerhaeltnis.objects.create(einheit=einheit, person=person, beginn=date(2024, 1, 1))

    # -- gemeinsame Pruefung ------------------------------------------------------------------------------
    def pruefe_ergebnis(self, ev, ergebnis, vorzeichen, zeilen, text):
        """Prueft Sollstellung, Splits und Buchungen eines Saldovortrags (vorzeichen +1 'soll' / -1 'haben')."""
        pk = ev.personenkonto
        summe = sum((b for _, b in zeilen), D('0'))
        richtung = 'soll' if vorzeichen == 1 else 'haben'

        # Antwort des Service
        ss = HausgeldSollstellung.objects.get(eigentumsverhaeltnis=ev)
        buchungen = list(Buchung.objects.filter(personenkonto=pk).order_by('erstellt_am', 'id'))
        self.assertEqual(ergebnis['sollstellung_id'], str(ss.id))
        self.assertEqual(ergebnis['opos_nr'], ss.opos_nr)
        self.assertEqual(ergebnis['soll_betrag'], vorzeichen * summe)
        self.assertEqual(ergebnis['richtung'], richtung)
        self.assertEqual(ergebnis['anzahl_buchungen'], 2)
        self.assertEqual(ergebnis['buchung_ids'], [str(b.id) for b in buchungen])
        self.assertEqual(ergebnis['gegenkonto'], '90080')
        self.assertEqual(set(ergebnis), {
            'sollstellung_id', 'opos_nr', 'soll_betrag', 'richtung', 'anzahl_buchungen', 'buchung_ids', 'gegenkonto',
        })

        # Offener Posten (HausgeldSollstellung)
        self.assertEqual(HausgeldSollstellung.objects.count(), HausgeldSollstellung.objects.filter(
            sollstellungs_typ='saldovortrag').count())
        self.assertEqual(ss.objekt, self.objekt)
        self.assertEqual(ss.sollstellungs_typ, 'saldovortrag')
        self.assertEqual(ss.ba, self.ba_99)
        self.assertEqual((ss.periode, ss.faellig_am), (STICHTAG, STICHTAG))
        self.assertEqual(len(ss.opos_nr), 15)
        self.assertTrue(ss.opos_nr.startswith('990501'))
        self.assertEqual(ss.soll_betrag, vorzeichen * summe)
        self.assertEqual(ss.ist_betrag, D('0'))
        self.assertEqual((ss.status_cached, ss.status), ('offen', 'offen'))
        self.assertIsNone(ss.sollstellungslauf)
        self.assertIsNone(ss.storniert_am)
        self.assertIsNone(ss.storniert_von)
        self.assertEqual(ss.storniert_grund, '')
        self.assertEqual(ss.erstellt_von, self.user)
        self.assertIsNone(ss.korrektur_grund)
        self.assertIsNone(ss.korrektur_vorgang_id)
        self.assertIsNone(ss.neutralisiert_durch_opos)
        self.assertIsNone(ss.neutralisiert_opos_nr)
        self.assertIsNone(ss.mahnkarenz_bis)
        self.assertIsNone(ss.nachhol_aus_wp_id)
        self.assertEqual(ss.manuell_grund, '')

        # Splits: je Abrechnungsart einer, Betrag mit Vorzeichen, Erloeskonto = 90080 des WJ
        splits = list(SollstellungSplit.objects.filter(sollstellung=ss).order_by('ba__nr'))
        self.assertEqual(len(splits), 2)
        for split, (ba_nr, betrag) in zip(splits, zeilen):
            self.assertEqual(split.ba.nr, ba_nr)
            self.assertEqual(split.betrag, vorzeichen * betrag)
            self.assertIsNone(split.bankkonto_ziel)
            self.assertEqual(split.erloeskonto, self.k_90080)
            self.assertEqual(split.erloeskonto.wirtschaftsjahr, self.wj)
            self.assertEqual(split.ist_betrag_split, D('0'))

        # Hauptbuchbuchungen: je Zeile eine, Beine nach Richtung
        self.assertEqual(len(buchungen), 2)
        self.assertEqual(Buchung.objects.count(), 2)
        for b, (ba_nr, betrag) in zip(buchungen, zeilen):
            self.assertEqual(b.objekt, self.objekt)
            self.assertEqual(b.buchungsart.nr, ba_nr)
            self.assertEqual(b.betrag, betrag)                       # Buchungsbetrag immer positiv
            if vorzeichen == 1:                                       # PK im Soll / 90080 im Haben
                self.assertIsNone(b.soll_konto)
                self.assertEqual(b.haben_konto, self.k_90080)
            else:                                                     # PK im Haben / 90080 im Soll
                self.assertEqual(b.soll_konto, self.k_90080)
                self.assertIsNone(b.haben_konto)
            self.assertEqual(b.personenkonto, pk)
            self.assertEqual((b.buchungsdatum, b.belegdatum), (STICHTAG, STICHTAG))
            self.assertIsNone(b.wertstellungsdatum)
            self.assertEqual(b.buchungstext, f'{text} — {ba_nr}')
            self.assertEqual(b.wirtschaftsjahr, self.wj)
            self.assertEqual(b.status, 'festgeschrieben')
            self.assertEqual(b.erstellt_von, self.user)
            self.assertEqual(b.belegnr, '')
            self.assertEqual(b.steuer_kz, '')
            self.assertIsNone(b.ust_satz)
            self.assertIsNone(b.storno_von)
            self.assertIsNone(b.miet_sollstellung)
            self.assertIsNone(b.miet_zahlung)
            self.assertIsNone(b.kreditor)
            self.assertIsNone(b.parent_buchung)
            self.assertIsNone(b.unterkonto)
            self.assertIsNone(b.soll_unterkonto)
            self.assertIsNone(b.stapel)


class WegSaldovortragServiceTest(WegSaldovortragBasis):

    def test_soll_fall_zwei_zeilen(self):
        zeilen = [{'ba_nr': '900', 'betrag': D('100.00')}, {'ba_nr': '910', 'betrag': '50.50'}]
        ergebnis = buche_saldovortrag(self.ev_soll.personenkonto, STICHTAG, 'soll', zeilen, self.user)
        self.pruefe_ergebnis(self.ev_soll, ergebnis, 1, [('900', D('100.00')), ('910', D('50.50'))],
                             'Saldovortrag 2026')
        self.assertEqual(ergebnis['soll_betrag'], D('150.50'))

    def test_haben_fall_zwei_zeilen(self):
        zeilen = [{'ba_nr': '900', 'betrag': D('80.00')}, {'ba_nr': '910', 'betrag': D('40.25')}]
        ergebnis = buche_saldovortrag(self.ev_haben.personenkonto, '2026-01-01', 'haben', zeilen, self.user,
                                      buchungstext='Altguthaben')
        self.pruefe_ergebnis(self.ev_haben, ergebnis, -1, [('900', D('80.00')), ('910', D('40.25'))],
                             'Altguthaben')
        self.assertEqual(ergebnis['soll_betrag'], D('-120.25'))

    def test_wj_strikt_aus_stichtag_statt_uebergebenem_wj(self):
        """Das uebergebene Wirtschaftsjahr wird ignoriert: massgeblich ist das Jahr des Stichtags."""
        wj_2025 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2025, beginn_monat=1, status='offen')
        ergebnis = buche_saldovortrag(
            self.ev_soll.personenkonto, STICHTAG, 'soll', [{'ba_nr': '900', 'betrag': '10'}], self.user,
            wirtschaftsjahr=wj_2025,
        )
        b = Buchung.objects.get(id=ergebnis['buchung_ids'][0])
        self.assertEqual(b.wirtschaftsjahr, self.wj)
        self.assertEqual(b.haben_konto, self.k_90080)

    def test_ablehnungen_ohne_nebenwirkung(self):
        pk = self.ev_soll.personenkonto
        faelle = [
            ('richtung', dict(richtung='x', zeilen=[{'ba_nr': '900', 'betrag': '1'}])),
            ('positiv', dict(richtung='soll', zeilen=[{'ba_nr': '900', 'betrag': '-1'}])),
            ('leer', dict(richtung='soll', zeilen=[])),
            ('ba', dict(richtung='soll', zeilen=[{'ba_nr': '777', 'betrag': '1'}])),
        ]
        for name, kw in faelle:
            with self.subTest(name), self.assertRaises(ValidationError):
                buche_saldovortrag(pk, STICHTAG, kw['richtung'], kw['zeilen'], self.user)
        with self.assertRaises(ValidationError):                    # kein WJ 2030
            buche_saldovortrag(pk, date(2030, 1, 1), 'soll', [{'ba_nr': '900', 'betrag': '1'}], self.user)
        self.assertFalse(HausgeldSollstellung.objects.exists())
        self.assertFalse(Buchung.objects.exists())


class WegSaldovortragEndpunktTest(WegSaldovortragBasis):

    def _post(self, pk, body):
        return self.client.post(f'/api/v1/personenkonten/{pk.id}/saldovortrag/', body, format='json')

    def test_endpunkt_soll_antwort_und_daten(self):
        pk = self.ev_soll.personenkonto
        resp = self._post(pk, {
            'richtung': 'soll', 'buchungsdatum': '2026-01-01', 'buchungstext': 'Altbestand',
            'zeilen': [{'ba_nr': '900', 'betrag': '100.00'}, {'ba_nr': '910', 'betrag': '50.50'}],
        })
        self.assertEqual(resp.status_code, 201, resp.content)
        ss = HausgeldSollstellung.objects.get(eigentumsverhaeltnis=self.ev_soll)
        ids = [str(b.id) for b in Buchung.objects.filter(personenkonto=pk).order_by('erstellt_am', 'id')]
        self.assertEqual(resp.json(), {
            'sollstellung_id': str(ss.id), 'opos_nr': ss.opos_nr, 'soll_betrag': 150.5, 'richtung': 'soll',
            'anzahl_buchungen': 2, 'buchung_ids': ids, 'gegenkonto': '90080',
            'nachricht': f'Saldovortrag (soll) gebucht — OPOS {ss.opos_nr}, 2 Buchung(en) gegen 90080.',
        })
        self.pruefe_ergebnis(self.ev_soll, {
            'sollstellung_id': str(ss.id), 'opos_nr': ss.opos_nr, 'soll_betrag': D('150.50'), 'richtung': 'soll',
            'anzahl_buchungen': 2, 'buchung_ids': ids, 'gegenkonto': '90080',
        }, 1, [('900', D('100.00')), ('910', D('50.50'))], 'Altbestand')

    def test_endpunkt_haben_antwort_und_daten(self):
        pk = self.ev_haben.personenkonto
        resp = self._post(pk, {
            'richtung': 'haben', 'buchungsdatum': '2026-01-01',
            'zeilen': [{'ba_nr': '900', 'betrag': '80.00'}, {'ba_nr': '910', 'betrag': '40.25'}],
        })
        self.assertEqual(resp.status_code, 201, resp.content)
        ss = HausgeldSollstellung.objects.get(eigentumsverhaeltnis=self.ev_haben)
        ids = [str(b.id) for b in Buchung.objects.filter(personenkonto=pk).order_by('erstellt_am', 'id')]
        self.assertEqual(resp.json(), {
            'sollstellung_id': str(ss.id), 'opos_nr': ss.opos_nr, 'soll_betrag': -120.25, 'richtung': 'haben',
            'anzahl_buchungen': 2, 'buchung_ids': ids, 'gegenkonto': '90080',
            'nachricht': f'Saldovortrag (haben) gebucht — OPOS {ss.opos_nr}, 2 Buchung(en) gegen 90080.',
        })
        self.pruefe_ergebnis(self.ev_haben, {
            'sollstellung_id': str(ss.id), 'opos_nr': ss.opos_nr, 'soll_betrag': D('-120.25'), 'richtung': 'haben',
            'anzahl_buchungen': 2, 'buchung_ids': ids, 'gegenkonto': '90080',
        }, -1, [('900', D('80.00')), ('910', D('40.25'))], 'Saldovortrag 2026')

    def test_endpunkt_pflichtfelder_und_fehler_400(self):
        pk = self.ev_soll.personenkonto
        resp = self._post(pk, {'richtung': 'soll', 'buchungsdatum': '2026-01-01', 'zeilen': []})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json(), {'error': 'richtung, buchungsdatum und mindestens eine Zeile sind erforderlich'})
        resp = self._post(pk, {'richtung': 'soll', 'buchungsdatum': '2030-01-01',
                               'zeilen': [{'ba_nr': '900', 'betrag': '1'}]})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Kein Wirtschaftsjahr 2030', resp.json()['error'])
        self.assertFalse(HausgeldSollstellung.objects.exists())
        self.assertFalse(Buchung.objects.exists())
