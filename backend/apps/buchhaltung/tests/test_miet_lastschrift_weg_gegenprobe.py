"""Stufe 4c-2: WEG-Gegenproben (N3, F8) und E-Banking-Summenerkennung (Stufe 1b2) fuer Mieter-Lastschriftlaeufe."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.buchhaltung.models import (
    Buchungsart, HausgeldSollstellung, HausgeldSollstellungslauf, Kontoumsatz, LastschriftLauf,
    SollstellungSplit,
)
from apps.buchhaltung.services.auto_pipeline_service import _filtere_lastschrift_kandidaten
from apps.buchhaltung.services.ebanking_buchungs_service import verbuche
from apps.buchhaltung.services.ebanking_erkennungs_service import fuehre_erkennung_aus
from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr
from apps.buchhaltung.services.sepa_lastschrift import commite_lastschriftlauf
from apps.buchhaltung.tests.miet_lastschrift_hilfen import D, EINZUG, LsIstBasis, lege_wj
from apps.buchhaltung.tests.miet_basis import lege_objekt
from apps.konten.models import Konto
from apps.objekte.models import Bankkonto, Einheit, Objekt, Wirtschaftsjahr
from apps.personen.models import EigentumsVerhaeltnis, Mietvertrag, Person, SEPAMandat
from apps.personen.services.sepa_mandat import mandate_fuer_evs

User = get_user_model()
FAELLIG = date(2027, 2, 5)


class WegHausgeldIgnoriertMieterMandatTest(TestCase):
    """N3/F8: Ein Mieter-Mandat derselben Person zaehlt nie fuer den WEG-Hausgeldeinzug; Mietlaeufe stoeren WEG nicht."""

    def setUp(self):
        self.user = User.objects.create_user('weg-gp', password='x')
        self.objekt = Objekt.objects.create(
            objektnummer='90077', objekt_typ='WEG', bezeichnung='WEG Gegenprobe', kurzbezeichnung='WGP',
            strasse='Teststr. 7', plz='12345', ort='Teststadt', verwaltung_seit=date(2020, 1, 1),
            glaeubiger_id='DE98ZZZ09999999999',
        )
        self.wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2027, beginn_monat=1, status='offen')
        self.konto_41900 = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41900', kontoname='Hausgeld',
                                                kontoart='standard')
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='13650', kontoname='DCL', kontoart='standard')
        self.bankkonto = Bankkonto.objects.create(
            objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Bew', iban='DE02120300000000202051',
            bic='BYLADEM1001', kontoinhaber='WEG', reihenfolge=1, aktiv=True, zahlungsverkehr=True,
        )
        self.ba900, _ = Buchungsart.objects.get_or_create(nr='900', defaults=dict(kuerzel='HG', bezeichnung='Hausgeld'))
        self.person = Person.objects.create(person_typ='100', vorname='Erika', nachname='Eigentuemerin')
        einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr='1', einheit_typ='Wohnung', lage='EG')
        self.ev = EigentumsVerhaeltnis.objects.create(einheit=einheit, person=self.person, beginn=date(2020, 1, 1))

        # dieselbe Person ist ausserdem Mieterin in einem ZH-Objekt und hat dort ein Mieter-Mandat
        zh = lege_objekt('990777')
        mv_einheit = Einheit.objects.create(objekt=zh, einheit_nr='M1', einheit_typ='Gewerbe', lage='EG')
        self.mv = Mietvertrag.objects.create(einheit=mv_einheit, mieter=self.person, beginn=date(2027, 1, 1),
                                             kaltmiete=D('500.00'))
        self.mieter_mandat = SEPAMandat.objects.create(
            mandatsreferenz='MIETER-1', iban='DE89370400440532013000', unterzeichnet_am=date(2026, 1, 1),
            person=self.person, mietvertrag=self.mv,
        )
        self.hg_lauf = HausgeldSollstellungslauf.objects.create(
            objekt=self.objekt, periode=date(2027, 2, 1), status='commited', erstellt_von=self.user,
        )
        self.ss = HausgeldSollstellung.objects.create(
            objekt=self.objekt, eigentumsverhaeltnis=self.ev, sollstellungslauf=self.hg_lauf,
            sollstellungs_typ='hausgeld', ba=None, periode=date(2027, 2, 1), faellig_am=date(2027, 2, 1),
            opos_nr=naechste_opos_nr(self.objekt), soll_betrag=D('300.00'), ist_betrag=D('0'),
            status_cached='offen', erstellt_von=self.user,
        )
        SollstellungSplit.objects.create(
            sollstellung=self.ss, ba=self.ba900, betrag=D('300.00'), bankkonto_ziel=self.bankkonto,
            erloeskonto=self.konto_41900,
        )

    def test_resolver_und_hausgeldlauf_ignorieren_das_mieter_mandat(self):
        self.assertIsNone(mandate_fuer_evs([self.ev])[self.ev.id])
        lauf = commite_lastschriftlauf(self.objekt, FAELLIG, [self.ss], self.user)
        self.assertEqual((lauf.quelle, lauf.anzahl_positionen, lauf.positionen), ('hausgeld', 0, []))

    def test_auto_pipeline_filter_meldet_kein_mandat(self):
        kandidaten, ausgeschlossen = _filtere_lastschrift_kandidaten(self.hg_lauf)
        self.assertEqual(kandidaten, [])
        self.assertEqual([a['warnung_typ'] for a in ausgeschlossen], ['kein_sepa_mandat'])

    def test_hausgeldlauf_mit_ev_mandat_unveraendert_und_ohne_miet_bezug(self):
        SEPAMandat.objects.create(
            mandatsreferenz='EV-1', iban='DE02120300000000202051', unterzeichnet_am=date(2026, 1, 1),
            person=self.person, eigentumsverhaeltnis=self.ev,
        )
        lauf = commite_lastschriftlauf(self.objekt, FAELLIG, [self.ss], self.user)
        self.assertEqual((lauf.quelle, lauf.anzahl_positionen), ('hausgeld', 1))
        self.assertEqual(lauf.positionen[0]['mandatsreferenz'], 'EV-1')
        self.assertEqual(lauf.hausgeld_sollstellungslauf_id, self.hg_lauf.id)
        kandidaten, _ = _filtere_lastschrift_kandidaten(self.hg_lauf)
        self.assertEqual(len(kandidaten), 1)

    def test_weg_lastschrift_endpunkte_unveraendert(self):
        SEPAMandat.objects.create(
            mandatsreferenz='EV-2', iban='DE02120300000000202051', unterzeichnet_am=date(2026, 1, 1),
            person=self.person, eigentumsverhaeltnis=self.ev,
        )
        client = APIClient()
        client.force_authenticate(self.user)
        r = client.post('/api/v1/lastschrift-laeufe/', {
            'objekt_id': str(self.objekt.id), 'hg_lauf_id': str(self.hg_lauf.id),
            'faelligkeitsdatum': '2027-02-05',
        }, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data['quelle'], 'hausgeld')
        self.assertEqual(r.data['anzahl_positionen'], 1)
        self.assertEqual(r.data['hausgeld_lauf_info']['id'], str(self.hg_lauf.id))
        lauf_id = r.data['id']
        rows = client.get('/api/v1/lastschrift-laeufe/', {'objekt': str(self.objekt.id)}).data
        rows = rows['results'] if isinstance(rows, dict) else rows
        self.assertEqual([x['id'] for x in rows], [lauf_id])
        x = client.get(f'/api/v1/lastschrift-laeufe/{lauf_id}/xml/')
        self.assertEqual(x.status_code, 200, x.content)
        lauf = LastschriftLauf.objects.get(pk=lauf_id)
        self.assertTrue(lauf.buchungen_erstellt)
        # 'quelle' ist ueber PATCH nicht aenderbar
        client.patch(f'/api/v1/lastschrift-laeufe/{lauf_id}/', {'quelle': 'miete'}, format='json')
        lauf.refresh_from_db()
        self.assertEqual(lauf.quelle, 'hausgeld')


class EbankingSummenmatchMietTest(LsIstBasis):
    """Stufe 1b2 (Sammelgutschrift = Summe des Laufs) funktioniert fuer quelle='miete' wie fuer WEG; Verbuchung Bank an 13650."""

    def setUp(self):
        super().setUp()
        self.mv2 = self.neuer_vertrag_mit_mandat(kalt='500.00', nk='100.00')
        self.sollstellung()
        self.sollstellung(mv=self.mv2)
        self.lauf_obj = self.lauf()
        self.summe = self.lauf_obj.gesamt_summe                      # 1428 + 714
        self._n = 0

    def umsatz(self, betrag, datum=date(2027, 3, 1), objekt=None):
        self._n += 1
        return Kontoumsatz.objects.create(
            objekt=objekt or self.objekt, bankkonto=self.bankkonto, betrag=betrag, buchungsdatum=datum,
            auftraggeber_name='Sammel-Lastschrift', verwendungszweck='SEPA-Lastschrift Sammler',
            end_to_end_id='', auftraggeber_iban='', sha256_hash=f'sum-{self._n}-{betrag}', status='importiert',
        )

    def test_summe_wird_als_sammellastschrift_vorgeschlagen(self):
        self.assertEqual(self.summe, D('2142.00'))
        ku = fuehre_erkennung_aus(self.umsatz(self.summe))
        self.assertEqual((ku.status, ku.erkennungs_quelle, ku.erkennungs_konfidenz),
                         ('erkannt', 'sammellastschrift', D('1.00')))
        self.assertEqual(ku.erkannt_gegenkonto, self.konto_13650)
        self.assertIsNone(ku.buchung)                                 # nur Vorschlag, keine Auto-Buchung

    def test_einzelposition_oder_fremde_summe_kein_falscher_match(self):
        for betrag in (D('1428.00'), D('714.00'), self.summe + D('0.01')):
            ku = fuehre_erkennung_aus(self.umsatz(betrag))
            self.assertNotEqual(ku.erkennungs_quelle, 'sammellastschrift', betrag)
        # ausserhalb der 7-Tage-Toleranz
        ku = fuehre_erkennung_aus(self.umsatz(self.summe, datum=date(2027, 3, 20)))
        self.assertNotEqual(ku.erkennungs_quelle, 'sammellastschrift')

    def test_anderes_objekt_matcht_nicht(self):
        anderes = lege_objekt('990555')
        lege_wj(anderes)
        ku = fuehre_erkennung_aus(self.umsatz(self.summe, objekt=anderes))
        self.assertNotEqual(ku.erkennungs_quelle, 'sammellastschrift')

    def test_verbuchung_bank_an_13650_stellt_clearing_glatt(self):
        ku = fuehre_erkennung_aus(self.umsatz(self.summe))
        b = verbuche(ku, self.user)
        self.assertEqual((b.soll_konto, b.haben_konto), (self.bank_konto, self.konto_13650))
        self.assertEqual(self.konto_saldo('13650'), D('0.00'))        # Soll aus Lauf = Haben aus Sammelgutschrift
        self.assertEqual(-self.konto_saldo('18000'), self.summe)
        # Mieterkonten und Zahlungen bleiben unberuehrt (kein zweiter Eingang)
        from apps.buchhaltung.models import MietZahlung
        self.assertEqual(MietZahlung.objects.count(), 2)
