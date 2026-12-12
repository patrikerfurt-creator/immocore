"""
Stufe 1 Mietbuchhaltung (B1/B2): Mieterkonten sind reine Stammdaten.

- Buchungssperren: Abgang, Saldovortrag, Dialogbuchung und der WEG-Zuordnungsservice weisen
  Mieterkonten hart ab (Service: ValidationError, API: HTTP 400) — es entsteht keine Buchung.
  Zahlungseingang und E-Banking-Debitor sind seit Stufe 4a-3 geoeffnet (positive Tests unten).
- Null-Sicherung: Debitorenliste (mit-saldo), Kontoauszug und die zentrale
  Hilfsfunktion `sollstellungen_fuer` vertragen Mieterkonten ohne Eigentumsverhaeltnis.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from apps.buchhaltung.models import (
    Buchung, Buchungsart, HausgeldSollstellung, Kontoumsatz, MietZahlung,
)
from apps.buchhaltung.services.zahlungs_zuordnung_service import verrechne_eingang_manuell
from apps.konten.models import Konto, Personenkonto
from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
from apps.konten.services.personenkonto_service import (
    baue_kontoauszug, saldi_je_personenkonto, sollstellungen_fuer,
)
from apps.objekte.models import Einheit, Objekt, Wirtschaftsjahr
from apps.personen.models import EigentumsVerhaeltnis, Mietvertrag, Person

D = Decimal
MELDUNG = 'Mieterkonten: Diese Buchung ist nicht möglich. Zahlungseingänge werden über die Mietzahlung gebucht; Abgang und Saldovortrag sind für Mieterkonten gesperrt. Saldovortrag für Mieter unter Mieterkonto → Saldovortrag.'
MELDUNG_ZUORDNUNG = 'Mieterkonten werden über die Mietzahlung gebucht.'   # zahlungs_zuordnung_service (Sperre bleibt dauerhaft)


def _objekt(nr, typ='SEV', **kw):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ,
        strasse='Teststr. 1', plz='60000', ort='Teststadt',
        verwaltung_seit=date(2020, 1, 1), **kw,
    )


def _einheit(objekt, nr, typ='Gewerbe'):
    return Einheit.objects.create(objekt=objekt, einheit_nr=nr, einheit_typ=typ, lage='EG')


def _person(name):
    return Person.objects.create(person_typ='200', nachname=name)


class _Basis(TestCase):
    """SEV-Objekt mit EV-Konto, Mieterkonto (USt) und WEG-Objekt zum Vergleich."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('sperren', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

        self.objekt = _objekt('S0001', 'SEV', umsatzsteuer_pflichtig=True)
        self.wj = Wirtschaftsjahr.objects.create(
            objekt=self.objekt, jahr=2026, beginn_monat=1, status='offen',
        )
        self.bank = Konto.objects.create(
            wirtschaftsjahr=self.wj, kontonummer='18000', kontoname='Bank',
        )
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41900', kontoname='Erloese HG')
        Buchungsart.objects.update_or_create(
            nr='900', defaults=dict(
                kuerzel='B900', bezeichnung='Hausgeld', erloeskonto_default_nr='41900',
                bankkonto_typ='bewirtschaftung', system_buchungsart=False,
            ),
        )

        self.ev_einheit = _einheit(self.objekt, '1')
        self.ev = EigentumsVerhaeltnis.objects.create(
            einheit=self.ev_einheit, person=_person('Eigentuemer'), beginn=date(2024, 1, 1),
        )
        self.ev_pk = self.ev.personenkonto

        self.mv = Mietvertrag.objects.create(
            einheit=_einheit(self.objekt, '2'), mieter=_person('Mieter'),
            beginn=date(2024, 1, 1), kaltmiete=500, umsatzsteuer_option=True,
        )
        self.m_pk, _ = personenkonto_fuer_mietvertrag_anlegen(self.mv)

        # Zweiter Mieter ohne USt-Option (fuer den ust-Filter)
        self.mv2 = Mietvertrag.objects.create(
            einheit=_einheit(self.objekt, '3'), mieter=_person('Mieter2'),
            beginn=date(2024, 1, 1), kaltmiete=300, umsatzsteuer_option=False,
        )
        self.m_pk2, _ = personenkonto_fuer_mietvertrag_anlegen(self.mv2)

    def _buchungen(self):
        return Buchung.objects.count()

    def _ss(self, soll='200', opos_nr='OP-T-0001'):
        return HausgeldSollstellung.objects.create(
            objekt=self.objekt, eigentumsverhaeltnis=self.ev, sollstellungs_typ='hausgeld',
            periode=date(2026, 1, 1), faellig_am=date(2026, 1, 3),
            opos_nr=opos_nr, soll_betrag=D(soll), erstellt_von=self.user,
        )


class ZahlungszuordnungSperreTest(_Basis):

    def test_service_weist_mieterkonto_ab_ohne_buchung(self):
        vorher = self._buchungen()
        with self.assertRaises(ValidationError) as ctx:
            verrechne_eingang_manuell(
                self.m_pk, self.bank, D('100'), date(2026, 3, 1), 'Miete', self.wj, self.user,
            )
        self.assertIn(MELDUNG_ZUORDNUNG, ctx.exception.messages)
        self.assertEqual(self._buchungen(), vorher)

    def test_ev_konto_ohne_sollstellung_bucht_weiter_auf_ba_900(self):
        b = verrechne_eingang_manuell(
            self.ev_pk, self.bank, D('100'), date(2026, 3, 1), 'HG', self.wj, self.user,
        )
        self.assertEqual(b.buchungsart.nr, '900')
        self.assertEqual(b.personenkonto, self.ev_pk)

    def test_endpunkt_zahlungseingang_mieterkonto_legt_zahlung_an(self):
        """Stufe 4a-3 (vorher 400): Zahlungseingang auf Mieterkonto -> MietZahlung, ohne Sollstellung 100 % Guthaben."""
        vorher = self._buchungen()
        resp = self.client.post(f'/api/v1/personenkonten/{self.m_pk.id}/zahlungseingang/', {
            'bank_sachkonto_id': str(self.bank.id), 'betrag': '100',
            'buchungsdatum': '2026-03-01',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data['betrag'], '100.00')
        self.assertEqual(resp.data['guthaben'], '100.00')
        self.assertEqual(resp.data['zuordnungen'], [])
        zahlung = MietZahlung.objects.get(pk=resp.data['id'])
        self.assertEqual(zahlung.personenkonto_id, self.m_pk.id)
        self.assertEqual(self._buchungen(), vorher + 1)   # nur die Kopfbuchung
        self.assertEqual(zahlung.buchung.buchungsart.nr, '020')

    def test_endpunkt_zahlungseingang_eigentuemer_pfad_unveraendert(self):
        """Eigentuemer-Konto geht weiter an verrechne_eingang_manuell (Antwortform buchung_id/betrag/nachricht)."""
        from unittest import mock
        with mock.patch(
            'apps.buchhaltung.services.zahlungs_zuordnung_service.verrechne_eingang_manuell',
        ) as dienst:
            dienst.return_value = Buchung.objects.create(
                objekt=self.objekt, betrag=D('100'), soll_konto=self.bank,
                buchungsdatum=date(2026, 3, 1), personenkonto=self.ev_pk,
            )
            resp = self.client.post(f'/api/v1/personenkonten/{self.ev_pk.id}/zahlungseingang/', {
                'bank_sachkonto_id': str(self.bank.id), 'betrag': '100',
                'buchungsdatum': '2026-03-01',
            }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(set(resp.data), {'buchung_id', 'betrag', 'nachricht'})
        self.assertEqual(dienst.call_count, 1)
        self.assertFalse(MietZahlung.objects.exists())

    def test_kontoumsatz_verbuchen_debitor_auf_mieterkonto_legt_zahlung_an(self):
        """Stufe 4a-3 (vorher 400): E-Banking-Debitor auf Mieterkonto -> MietZahlung quelle 'ebanking', Umsatz verbucht."""
        ku = Kontoumsatz.objects.create(
            objekt=self.objekt, sha256_hash='a' * 64, betrag=D('100'),
            buchungsdatum=date(2026, 3, 1), status='erkannt',
        )
        vorher = self._buchungen()
        resp = self.client.post(f'/api/v1/e-banking/bank-buchungen/{ku.id}/verbuchen/', {
            'buchungs_typ': 'debitor', 'personenkonto_id': str(self.m_pk.id),
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._buchungen(), vorher + 1)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')
        zahlung = MietZahlung.objects.get(kontoumsatz=ku)
        self.assertEqual((zahlung.quelle, zahlung.betrag, zahlung.guthaben), ('ebanking', D('100'), D('100')))
        self.assertEqual(ku.buchung_id, zahlung.buchung_id)


    def test_kontoumsatz_verbuchen_debitor_eigentuemer_pfad_unveraendert(self):
        """Eigentuemer-Konto: weiter verrechne_eingang_manuell, keine MietZahlung (WEG-Regression)."""
        from unittest import mock
        ku = Kontoumsatz.objects.create(
            objekt=self.objekt, sha256_hash='b' * 64, betrag=D('100'),
            buchungsdatum=date(2026, 3, 1), status='erkannt',
        )
        with mock.patch(
            'apps.buchhaltung.services.zahlungs_zuordnung_service.verrechne_eingang_manuell',
        ) as dienst:
            dienst.return_value = Buchung.objects.create(
                objekt=self.objekt, betrag=D('100'), soll_konto=self.bank,
                buchungsdatum=date(2026, 3, 1), personenkonto=self.ev_pk,
            )
            resp = self.client.post(f'/api/v1/e-banking/bank-buchungen/{ku.id}/verbuchen/', {
                'buchungs_typ': 'debitor', 'personenkonto_id': str(self.ev_pk.id),
            }, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(dienst.call_count, 1)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')
        self.assertFalse(MietZahlung.objects.exists())


class AbgangSaldovortragBuchungSperreTest(_Basis):

    def test_abgang_auf_mieterkonto_400(self):
        vorher = self._buchungen()
        resp = self.client.post(f'/api/v1/personenkonten/{self.m_pk.id}/abgang/', {
            'bank_sachkonto_id': str(self.bank.id), 'betrag': '50',
            'buchungsdatum': '2026-03-01',
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data['error'], MELDUNG)
        self.assertEqual(self._buchungen(), vorher)

    def test_saldovortrag_auf_mieterkonto_400(self):
        vorher = self._buchungen()
        resp = self.client.post(f'/api/v1/personenkonten/{self.m_pk.id}/saldovortrag/', {
            'richtung': 'soll', 'buchungsdatum': '2026-01-01',
            'zeilen': [{'ba_nr': '900', 'betrag': '10'}],
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data['error'], MELDUNG)
        self.assertEqual(self._buchungen(), vorher)
        self.assertFalse(HausgeldSollstellung.objects.exists())

    def test_buchung_anlegen_mit_mieterkonto_400(self):
        vorher = self._buchungen()
        resp = self.client.post('/api/v1/buchungen/', {
            'objekt': str(self.objekt.id), 'betrag': '10.00',
            'soll_konto': str(self.bank.id), 'buchungsdatum': '2026-03-01',
            'personenkonto': str(self.m_pk.id),
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('personenkonto', resp.data)
        self.assertEqual(self._buchungen(), vorher)

    def test_buchung_anlegen_mit_ev_konto_wird_nicht_vom_sperrcheck_getroffen(self):
        resp = self.client.post('/api/v1/buchungen/', {
            'objekt': str(self.objekt.id), 'betrag': '10.00',
            'soll_konto': str(self.bank.id), 'buchungsdatum': '2026-03-01',
            'personenkonto': str(self.ev_pk.id),
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_buchung_aendern_auf_mieterkonto_400(self):
        b = Buchung.objects.create(
            objekt=self.objekt, betrag=D('10'), soll_konto=self.bank,
            buchungsdatum=date(2026, 3, 1), personenkonto=self.ev_pk,
        )
        resp = self.client.patch(f'/api/v1/buchungen/{b.id}/', {
            'personenkonto': str(self.m_pk.id),
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('personenkonto', resp.data)
        b.refresh_from_db()
        self.assertEqual(b.personenkonto_id, self.ev_pk.id)


class DebitorenlisteTest(_Basis):

    def _liste(self, **params):
        params = {'objekt': str(self.objekt.id), **params}
        resp = self.client.get('/api/v1/personenkonten/mit-saldo/', params)
        self.assertEqual(resp.status_code, 200, resp.content)
        return {row['id']: row for row in resp.data}

    def test_gemischte_konten_200_mit_neuen_feldern(self):
        zeilen = self._liste()
        self.assertEqual(len(zeilen), 3)

        ev = zeilen[str(self.ev_pk.id)]
        self.assertEqual(ev['debitor_typ'], 'eigentuemer')
        self.assertIsNone(ev['mietvertrag_id'])
        self.assertIsNone(ev['umsatzsteuer_option'])
        self.assertEqual(ev['vertrag_id'], str(self.ev.id))
        self.assertEqual(ev['einheit_nr'], '1')

        m = zeilen[str(self.m_pk.id)]
        self.assertEqual(m['saldo_offen'], 0.0)
        self.assertIsNone(m['sepa_mandat'])
        self.assertIsNone(m['vertrag_id'])
        self.assertEqual(m['debitor_typ'], 'mieter')
        self.assertEqual(m['mietvertrag_id'], str(self.mv.id))
        self.assertIs(m['umsatzsteuer_option'], True)
        self.assertEqual(m['einheit_nr'], '2')
        self.assertEqual(m['eigentuemer_name'], self.m_pk.eigentuemer.name)

        self.assertIs(zeilen[str(self.m_pk2.id)]['umsatzsteuer_option'], False)

    def test_filter_debitor_typ(self):
        self.assertEqual(
            set(self._liste(debitor_typ='mieter')),
            {str(self.m_pk.id), str(self.m_pk2.id)},
        )
        self.assertEqual(set(self._liste(debitor_typ='eigentuemer')), {str(self.ev_pk.id)})

    def test_filter_ust(self):
        self.assertEqual(set(self._liste(ust='true')), {str(self.m_pk.id)})
        self.assertEqual(set(self._liste(ust='false')), {str(self.m_pk2.id)})

    def test_viewset_liste_filter_und_felder(self):
        resp = self.client.get('/api/v1/personenkonten/', {
            'objekt': str(self.objekt.id), 'debitor_typ': 'mieter', 'ust': 'true',
        })
        self.assertEqual(resp.status_code, 200)
        daten = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual([r['id'] for r in daten], [str(self.m_pk.id)])
        self.assertEqual(daten[0]['debitor_typ'], 'mieter')

    def test_reines_weg_objekt_ausgabe_wie_vorher_plus_neue_felder(self):
        weg = _objekt('W0001', 'WEG')
        ev = EigentumsVerhaeltnis.objects.create(
            einheit=_einheit(weg, '1', 'Wohnung'), person=_person('WEG-Eigentuemer'),
            beginn=date(2024, 1, 1),
        )
        resp = self.client.get('/api/v1/personenkonten/mit-saldo/', {'objekt': str(weg.id)})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)
        zeile = resp.data[0]
        self.assertEqual(list(zeile.keys()), [
            'id', 'vertrag_id', 'kontonummer', 'eigentuemer_id', 'eigentuemer_name',
            'eigentuemer_ibans', 'einheit_nr', 'status', 'saldo_offen', 'sepa_mandat',
            'debitor_typ', 'mietvertrag_id', 'umsatzsteuer_option',
        ])
        self.assertEqual(zeile['vertrag_id'], str(ev.id))
        self.assertEqual(zeile['debitor_typ'], 'eigentuemer')
        self.assertIsNone(zeile['mietvertrag_id'])
        self.assertIsNone(zeile['umsatzsteuer_option'])

    def test_saldi_mieterkonto_hat_eintrag_mit_saldo_null(self):
        salden = saldi_je_personenkonto(Personenkonto.objects.filter(objekt=self.objekt))
        self.assertEqual(salden[self.m_pk.id]['saldo'], D('0'))
        self.assertEqual(salden[self.m_pk.id]['soll_je_typ'], {})


class KontoauszugTest(_Basis):

    def test_kontoauszug_mieterkonto_wohlgeformt_und_leer(self):
        resp = self.client.get(f'/api/v1/personenkonten/{self.m_pk.id}/kontoauszug/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['positionen'], [])
        self.assertEqual(resp.data['saldo_gesamt'], 0.0)
        info = resp.data['personenkonto']
        self.assertEqual(info['kontonummer'], self.m_pk.kontonummer)
        self.assertEqual(info['einheit_nr'], '2')
        self.assertEqual(info['eigentuemer_name'], self.m_pk.eigentuemer.name)

    def test_kontoauszug_ev_konto_im_selben_objekt_unveraendert(self):
        self._ss()
        auszug = baue_kontoauszug(self.ev_pk)
        self.assertEqual(len(auszug['positionen']), 1)
        self.assertEqual(auszug['positionen'][0]['soll'], 200.0)
        self.assertEqual(auszug['saldo_gesamt'], -200.0)
        self.assertEqual(auszug['personenkonto']['einheit_nr'], '1')
        # Das Mieterkonto bleibt davon unberuehrt
        self.assertEqual(baue_kontoauszug(self.m_pk)['positionen'], [])

    def test_sollstellung_detail_auf_mieterkonto_404(self):
        ss = self._ss()
        resp = self.client.get(
            f'/api/v1/personenkonten/{self.m_pk.id}/sollstellung-detail/',
            {'sollstellung_id': str(ss.id)},
        )
        self.assertEqual(resp.status_code, 404)
        resp = self.client.get(
            f'/api/v1/personenkonten/{self.ev_pk.id}/sollstellung-detail/',
            {'sollstellung_id': str(ss.id)},
        )
        self.assertEqual(resp.status_code, 200)


class SollstellungenFuerTest(_Basis):

    def test_ev_konto_liefert_seine_sollstellungen(self):
        ss = self._ss()
        self.assertEqual(list(sollstellungen_fuer(self.ev_pk)), [ss])

    def test_mieterkonto_liefert_leer(self):
        self._ss()
        qs = sollstellungen_fuer(self.m_pk)
        self.assertFalse(qs.exists())
        self.assertEqual(qs.count(), 0)
