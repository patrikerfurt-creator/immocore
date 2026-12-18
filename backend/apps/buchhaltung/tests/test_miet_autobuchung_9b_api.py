"""Stufe 4f-9b: REST - Scharfschaltung (alle Voraussetzungen einzeln), Pruefliste (geprueft, Sammel, Zaehler, Filter), Rueckgaengig, Umbuchen.
Der Objekt-PATCH kann den Modus weiterhin nicht aendern.
"""
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.buchhaltung.models import MietAutobuchungEinstellungsprotokoll
from apps.buchhaltung.tests.miet_autobuchung_9b_hilfen import (
    D, Kontoumsatz, MietAutobuchungEntscheid, MietZahlung, ScharfBasis, svc,
)
from apps.buchhaltung.tests.miet_autobuchung_hilfen import AutobuchungBasis, FREMD_IBAN
from apps.objekte.models import Objekt

BASIS = '/api/v1/'
ENTSCHEIDE = f'{BASIS}miet-autobuchung/entscheide/'


@override_settings(MIET_AUTOBUCHUNG_SCHARF_MIN_VERGLEICHE=2)        # Standard 10: hier 2, die Standard-Mindestzahl hat eigene Tests
class ScharfschaltungBasis(AutobuchungBasis):
    """Objekt im Probelauf mit zwei verglichenen Zahlungen (Januar und Februar, beide 'gleich'), Probelauf seit 40 Tagen."""

    def setUp(self):
        super().setUp()
        self.chef = get_user_model().objects.create_superuser('chef', 'c@example.org', 'x')
        self.client = APIClient()
        self.client.force_authenticate(self.chef)

    def url(self):
        return f'{BASIS}objekte/{self.objekt.pk}/miet-autobuchung/'

    def klick(self, ku, mv=None):
        return self.client.post(f'{BASIS}e-banking/bank-buchungen/{ku.pk}/verbuchen/', {
            'buchungs_typ': 'debitor', 'personenkonto_id': str((mv or self.mv).personenkonto.id),
        }, format='json')

    def probelauf_mit_vergleichen(self, daten=(date(2027, 1, 10), date(2027, 2, 10)), tage=40):
        """Je Zahlung: Sollstellung, Umsatz, Probelauf-Lauf, dann die manuelle Buchung (so bleibt der Plan je Umsatz vergleichbar)."""
        kus = []
        for d in daten:
            self.sollstellung(periode=d.replace(day=1))
            ku = self.ku(datum=d, vz=f'Miete {d:%m}')
            svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
            self.assertEqual(self.klick(ku).status_code, 200)
            kus.append(ku)
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_seit=timezone.now() - timedelta(days=tage, minutes=5))
        self.objekt.refresh_from_db()
        svc.abgleich_aktualisieren(self.objekt)
        return kus

    def entscheid(self, ku):
        return MietAutobuchungEntscheid.objects.get(kontoumsatz_id=ku.pk)

    def offener_umsatz(self):
        """Ein weiterer Probelauf-Umsatz (zweiter Vertrag, Februar-Sollstellung offen): der Lauf liefert 'wuerde_buchen', gebucht wird nicht."""
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.sollstellung(periode=date(2027, 2, 1), mv=mv2)
        ku = self.ku(datum=date(2027, 2, 12), vz='Miete offen', iban=FREMD_IBAN)
        svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        self.assertEqual(self.entscheid(ku).ergebnis, 'wuerde_buchen')
        return ku, mv2

    def scharf(self, client=None, **extra):
        body = {'modus': 'scharf', 'bestaetigung': True, 'begruendung': 'Probelauf einwandfrei'}
        body.update(extra)
        return (client or self.client).post(self.url(), body, format='json')

    def assert_unveraendert_probelauf(self, resp, code=400):
        self.assertEqual(resp.status_code, code, resp.content)
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'probelauf')
        self.assertFalse(MietAutobuchungEinstellungsprotokoll.objects.exists())


class ScharfschaltungTest(ScharfschaltungBasis):

    def test_mit_allen_voraussetzungen_wird_scharf_geschaltet_und_protokolliert(self):
        self.probelauf_mit_vergleichen()
        vor = timezone.now()
        resp = self.scharf()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'scharf')
        self.assertGreaterEqual(self.objekt.miet_autobuchung_seit, vor)                  # kein Rueckstau
        p = MietAutobuchungEinstellungsprotokoll.objects.get()
        self.assertEqual((p.modus_alt, p.modus_neu, p.geaendert_von_id), ('probelauf', 'scharf', self.chef.pk))
        self.assertIn('Probelauf einwandfrei', p.begruendung)
        self.assertIn('Freigabe scharf', p.begruendung)
        self.assertIn('Quote 100.0 % (2/2, 2 Monate, Spanne 31 Tage)', p.begruendung)
        self.assertEqual(resp.json()['modus'], 'scharf')

    def test_ab_jetzt_bucht_der_lauf_aber_alte_umsaetze_nicht(self):
        kus = self.probelauf_mit_vergleichen()
        alt = self.ku(vz='alt', betrag='1200.00', datum=date(2027, 2, 11))      # vor der Scharfschaltung importiert
        self.assertEqual(self.scharf().status_code, 200)
        vorher = self.zustand()
        svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        self.assertEqual(self.zustand(), vorher)                                    # Rueckstau: ``alt`` wird nicht gebucht
        self.assertFalse(MietZahlung.objects.filter(kontoumsatz_id=alt.pk).exists())

    def test_kein_superuser_403(self):
        self.probelauf_mit_vergleichen()
        normal = APIClient()
        normal.force_authenticate(self.user)
        self.assert_unveraendert_probelauf(self.scharf(normal), 403)
        self.assertIn('Superuser', self.scharf(normal).json()['error'])

    def test_globaler_schalter_aus_409(self):
        self.probelauf_mit_vergleichen()
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=False):
            self.assert_unveraendert_probelauf(self.scharf(), 409)

    def test_ohne_bestaetigung_oder_begruendung(self):
        self.probelauf_mit_vergleichen()
        for body in ({'bestaetigung': False}, {'bestaetigung': 'true'}, {'begruendung': ''}, {'begruendung': '   '}):
            self.assert_unveraendert_probelauf(self.scharf(**body))

    def test_nur_aus_dem_probelauf(self):
        self.probelauf_mit_vergleichen()
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_modus='aus')
        resp = self.scharf()
        self.assertEqual(resp.status_code, 400)
        self.assertIn('nur aus dem Probelauf', resp.json()['error'])
        self.assertFalse(MietAutobuchungEinstellungsprotokoll.objects.exists())

    def test_zu_kurzer_probelauf(self):
        self.probelauf_mit_vergleichen(tage=27)
        resp = self.scharf()
        self.assert_unveraendert_probelauf(resp)
        self.assertIn('Der Probelauf läuft erst seit 27 Tag(en); mindestens 28', resp.json()['error'])

    def test_grenzwert_28_tage_genuegt(self):
        self.probelauf_mit_vergleichen(tage=28)
        self.assertEqual(self.scharf().status_code, 200)

    def test_keine_verglichenen_umsaetze(self):
        resp = self.scharf()
        self.assert_unveraendert_probelauf(resp)
        self.assertIn('erst 0 Probelauf-Umsätze', resp.json()['error'])
        self.assertIn('mindestens 2 sind erforderlich', resp.json()['error'])

    def test_nur_ein_kalendermonat_ist_kein_voller_zyklus(self):
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.sollstellung(periode=date(2027, 2, 1))
        self.sollstellung(periode=date(2027, 2, 1), mv=mv2)
        ku1 = self.ku(datum=date(2027, 2, 3), vz='Miete')
        ku2 = self.ku(datum=date(2027, 2, 10), vz='Miete', iban=FREMD_IBAN)
        svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        self.assertEqual(self.klick(ku1).status_code, 200)
        self.assertEqual(self.klick(ku2, mv2).status_code, 200)
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_seit=timezone.now() - timedelta(days=60))
        self.objekt.refresh_from_db()
        resp = self.scharf()
        self.assert_unveraendert_probelauf(resp)
        self.assertIn('1 Kalendermonat(en) (Spanne 7 Tage)', resp.json()['error'])
        self.assertIn('2 Kalendermonate UND 28 Tage Spanne', resp.json()['error'])

    def test_quote_unter_100_blockiert_mit_konkreter_meldung(self):
        kus = self.probelauf_mit_vergleichen()
        # zweiten Umsatz auf ein anderes Konto umbuchen: Abweichung 'anderes_konto'
        from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
        storniere_miet_zahlung(MietZahlung.objects.get(kontoumsatz_id=kus[1].pk), 'x', self.user)
        mv2 = self.neuer_vertrag(option=False)
        self.sollstellung(periode=date(2027, 2, 1), mv=mv2)
        self.assertEqual(self.klick(kus[1], mv2).status_code, 200)
        resp = self.scharf()
        self.assert_unveraendert_probelauf(resp)
        fehler = resp.json()['error']
        self.assertIn('Quote 50,0 % (1/2)', fehler)
        self.assertIn('Abweichung: 10.02.2027 1200.00 €', fehler)
        self.assertIn('anderes Konto', fehler)

    def abweichung_herstellen(self):
        kus = self.probelauf_mit_vergleichen()
        from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
        storniere_miet_zahlung(MietZahlung.objects.get(kontoumsatz_id=kus[1].pk), 'x', self.user)
        mv2 = self.neuer_vertrag(option=False)
        self.sollstellung(periode=date(2027, 2, 1), mv=mv2)
        self.assertEqual(self.klick(kus[1], mv2).status_code, 200)
        return kus

    def test_es_gibt_keine_ausnahme_mehr_die_abweichung_blockiert_immer(self):
        self.abweichung_herstellen()
        for zusatz in ({}, {'abweichungen_begruendung': 'Mieterwechsel, Fall geklaert'}):
            resp = self.scharf(**zusatz)
            self.assert_unveraendert_probelauf(resp)
        self.assertIn('keine Ausnahme', self.scharf().json()['error'])
        with self.assertRaises(TypeError):
            svc.wechsle_modus(self.objekt, 'scharf', self.chef, bestaetigung=True, begruendung='x', abweichungen_begruendung='y')

    def test_der_parameter_abweichungen_begruendung_wird_abgelehnt_auch_bei_erfuellten_voraussetzungen(self):
        self.probelauf_mit_vergleichen()
        resp = self.scharf(abweichungen_begruendung='egal')
        self.assert_unveraendert_probelauf(resp)
        self.assertIn('Ausnahme', resp.json()['error'])

    def test_standard_mindestzahl_vergleiche_ist_zehn(self):
        from django.conf import settings as dj_settings
        self.assertEqual(svc.MIN_VERGLEICHE_STANDARD, 10)
        with override_settings():
            del dj_settings.MIET_AUTOBUCHUNG_SCHARF_MIN_VERGLEICHE
            self.assertEqual(svc.min_vergleiche(), 10)
        self.probelauf_mit_vergleichen()
        with override_settings(MIET_AUTOBUCHUNG_SCHARF_MIN_VERGLEICHE=10):
            resp = self.scharf()
            self.assert_unveraendert_probelauf(resp)
            self.assertIn('erst 2 Probelauf-Umsätze', resp.json()['error'])
            self.assertIn('mindestens 10 sind erforderlich', resp.json()['error'])

    def test_monate_und_spanne_muessen_beide_erreicht_sein(self):
        # zwei Kalendermonate, aber nur 3 Tage Spanne (31.01. und 03.02.)
        self.probelauf_mit_vergleichen(daten=(date(2027, 1, 31), date(2027, 2, 3)))
        resp = self.scharf()
        self.assert_unveraendert_probelauf(resp)
        self.assertIn('2 Kalendermonat(en) (Spanne 3 Tage)', resp.json()['error'])

    def test_nur_entscheide_der_aktuellen_regelversion_zaehlen(self):
        self.probelauf_mit_vergleichen()
        MietAutobuchungEntscheid.objects.filter(kontoumsatz__buchungsdatum=date(2027, 2, 10)).update(regel_version='0')
        resp = self.scharf()
        self.assert_unveraendert_probelauf(resp)
        self.assertIn('erst 1 Probelauf-Umsätze', resp.json()['error'])

    def test_nur_entscheide_der_aktuellen_probelaufphase_zaehlen(self):
        self.probelauf_mit_vergleichen()
        MietAutobuchungEntscheid.objects.filter(kontoumsatz__buchungsdatum=date(2027, 1, 10)).update(
            zuletzt_geprueft_am=timezone.now() - timedelta(days=90),
        )
        resp = self.scharf()
        self.assert_unveraendert_probelauf(resp)
        self.assertIn('erst 1 Probelauf-Umsätze', resp.json()['error'])

    def test_ignorierter_umsatz_ist_eine_abweichung_und_faellt_nicht_aus_dem_nenner(self):
        self.probelauf_mit_vergleichen()
        ku3, _mv2 = self.offener_umsatz()
        Kontoumsatz.objects.filter(pk=ku3.pk).update(status='ignoriert')
        svc.abgleich_aktualisieren(self.objekt)
        q = svc.probelauf_quote(self.objekt)
        self.assertEqual((q['gleich'], q['nicht_gebucht_abweichend'], q['abweichungen'], q['bewertet'], q['quote_prozent']), (2, 1, 1, 3, '66.7'))
        resp = self.scharf()
        self.assertEqual(resp.status_code, 400)
        self.assertIn('ignoriert oder manuell gebucht und wieder storniert', resp.json()['error'])

    def test_manuell_gebucht_und_wieder_storniert_ist_eine_abweichung(self):
        kus = self.probelauf_mit_vergleichen()
        from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
        storniere_miet_zahlung(MietZahlung.objects.get(kontoumsatz_id=kus[1].pk), 'Fehlbuchung', self.user)
        svc.abgleich_aktualisieren(self.objekt)
        e = self.entscheid(kus[1])
        self.assertEqual((e.abgleich, e.gesperrt), ('nicht_gebucht', True))
        q = svc.probelauf_quote(self.objekt)
        self.assertEqual((q['gleich'], q['abweichungen'], q['bewertet']), (1, 1, 2))
        self.assert_unveraendert_probelauf(self.scharf())

    def test_noch_offener_probelauf_umsatz_zaehlt_weder_als_vergleich_noch_als_abweichung(self):
        self.probelauf_mit_vergleichen()
        self.offener_umsatz()
        q = svc.probelauf_quote(self.objekt)
        self.assertEqual((q['gesamt_wuerde_buchen'], q['bewertet'], q['abweichungen'], q['nicht_gebucht']), (3, 2, 0, 1))

    def test_quote_wird_je_status_anfrage_nur_einmal_berechnet(self):
        self.probelauf_mit_vergleichen()
        with mock.patch.object(svc, 'probelauf_quote', wraps=svc.probelauf_quote) as spion:
            self.assertEqual(self.client.get(self.url()).status_code, 200)
        self.assertEqual(spion.call_count, 1)

    def test_status_zeigt_voraussetzungen_und_verfuegbarkeit(self):
        data = self.client.get(self.url()).json()
        self.assertFalse(data['scharf_verfuegbar'])
        offen = {v['code'] for v in data['scharf_voraussetzungen'] if not v['ok']}
        self.assertEqual(offen, {'probelauf_dauer', 'probelauf_zyklus', 'probelauf_vergleiche'})
        self.probelauf_mit_vergleichen()
        data = self.client.get(self.url()).json()
        self.assertTrue(data['scharf_verfuegbar'], data['scharf_voraussetzungen'])
        normal = APIClient()
        normal.force_authenticate(self.user)
        data = normal.get(self.url()).json()
        self.assertFalse(data['scharf_verfuegbar'])                                    # kein Superuser
        self.assertIn('superuser', {v['code'] for v in data['scharf_voraussetzungen'] if not v['ok']})

    def test_zurueck_auf_probelauf_und_aus_jederzeit_ohne_bestaetigung(self):
        self.probelauf_mit_vergleichen()
        self.assertEqual(self.scharf().status_code, 200)
        self.objekt.refresh_from_db()
        seit = self.objekt.miet_autobuchung_seit
        normal = APIClient()
        normal.force_authenticate(self.user)                                                 # auch ein Nicht-Superuser darf abschalten
        self.assertEqual(normal.post(self.url(), {'modus': 'probelauf'}, format='json').status_code, 200)
        self.assertEqual(normal.post(self.url(), {'modus': 'aus'}, format='json').status_code, 200)
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=False):
            Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_modus='scharf')
            self.assertEqual(normal.post(self.url(), {'modus': 'aus'}, format='json').status_code, 200)
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_seit, seit)
        self.assertEqual(MietAutobuchungEinstellungsprotokoll.objects.count(), 4)

    def test_objekt_patch_und_put_koennen_den_modus_nicht_auf_scharf_setzen(self):
        self.probelauf_mit_vergleichen()
        resp = self.client.patch(f'{BASIS}objekte/{self.objekt.pk}/', {'miet_autobuchung_modus': 'scharf', 'bezeichnung': 'N'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.objekt.refresh_from_db()
        self.assertEqual((self.objekt.bezeichnung, self.objekt.miet_autobuchung_modus), ('N', 'probelauf'))
        daten = self.client.get(f'{BASIS}objekte/{self.objekt.pk}/').json()
        daten['miet_autobuchung_modus'] = 'scharf'
        self.assertEqual(self.client.put(f'{BASIS}objekte/{self.objekt.pk}/', daten, format='json').status_code, 200)
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'probelauf')
        self.assertFalse(MietAutobuchungEinstellungsprotokoll.objects.exists())

    def test_ungueltiger_modus_und_service_ohne_benutzer(self):
        self.assertEqual(self.client.post(self.url(), {'modus': 'turbo'}, format='json').status_code, 400)
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            svc.wechsle_modus(self.objekt, 'scharf', None, bestaetigung=True, begruendung='x')

    def test_service_verlangt_superuser_auch_ohne_rest(self):
        self.probelauf_mit_vergleichen()
        with self.assertRaises(svc.MietAutobuchungVerboten):
            svc.wechsle_modus(self.objekt, 'scharf', self.user, bestaetigung=True, begruendung='x')
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'probelauf')


class PruefListeTest(ScharfBasis):

    def setUp(self):
        super().setUp()
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.mv2 = mv2
        self.sollstellung()
        self.sollstellung(mv=mv2)
        self.ku1 = self.ku()
        self.ku2 = self.ku(iban=FREMD_IBAN, datum=date(2027, 2, 11))
        self.ku3 = self.ku(betrag='500.00', vz='abgelehnt', datum=date(2027, 2, 9))
        self.lauf()
        self.e1, self.e2, self.e3 = (self.entscheid(k) for k in (self.ku1, self.ku2, self.ku3))

    def liste(self, **params):
        resp = self.client.get(ENTSCHEIDE, params)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def test_liste_ungeprueft_filter_und_felder(self):
        zeilen = self.liste(ungeprueft='1')
        self.assertEqual({z['id'] for z in zeilen}, {str(self.e1.pk), str(self.e2.pk)})
        z = zeilen[0]
        self.assertEqual((z['ergebnis'], z['ungeprueft'], z['zahlung_status'], z['geprueft_von_name'], z['rueckgaengig_von_name']),
                         ('gebucht', True, 'aktiv', None, None))
        self.assertEqual(len(self.liste()), 3)
        self.assertEqual(len(self.liste(ergebnis='gebucht')), 2)

    def test_zaehler_badge(self):
        resp = self.client.get(f'{ENTSCHEIDE}zaehler/')
        self.assertEqual(resp.json(), {'gesamt': 2, 'je_objekt': {str(self.objekt.pk): 2}})
        self.assertEqual(self.client.get(f'{ENTSCHEIDE}zaehler/', {'objekt': str(self.objekt.pk)}).json()['gesamt'], 2)
        self.assertEqual(self.client.get(f'{ENTSCHEIDE}zaehler/', {'objekt': 'kaputt'}).status_code, 400)
        self.assertEqual(self.client.get(f'{ENTSCHEIDE}zaehler/', {'objekt': '00000000-0000-0000-0000-000000000000'}).status_code, 404)
        self.assertEqual(self.client.get(f'{BASIS}objekte/{self.objekt.pk}/miet-autobuchung/').json()['ungeprueft'], 2)

    def test_geprueft_einzeln_idempotent(self):
        url = f'{ENTSCHEIDE}{self.e1.pk}/geprueft/'
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual((resp.json()['ungeprueft'], resp.json()['geprueft_von_name']), (False, self.user.get_username()))
        am = MietAutobuchungEntscheid.objects.get(pk=self.e1.pk).geprueft_am
        self.assertIsNotNone(am)
        self.assertEqual(self.client.post(url, {}, format='json').status_code, 200)
        self.assertEqual(MietAutobuchungEntscheid.objects.get(pk=self.e1.pk).geprueft_am, am)           # unveraendert
        self.assertEqual(self.client.get(f'{ENTSCHEIDE}zaehler/').json()['gesamt'], 1)
        self.assertEqual(len(self.liste(ungeprueft='1')), 1)

    def test_geprueft_nur_fuer_gebuchte(self):
        resp = self.client.post(f'{ENTSCHEIDE}{self.e3.pk}/geprueft/', {}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIsNone(MietAutobuchungEntscheid.objects.get(pk=self.e3.pk).geprueft_am)
        self.assertEqual(self.client.post(f'{ENTSCHEIDE}00000000-0000-0000-0000-000000000000/geprueft/', {}, format='json').status_code, 404)

    def test_sammelaktion_nur_gebuchte_rest_wird_gemeldet(self):
        ids = [str(self.e1.pk), str(self.e2.pk), str(self.e3.pk), '00000000-0000-0000-0000-000000000000', str(self.e1.pk)]
        resp = self.client.post(f'{ENTSCHEIDE}geprueft-sammel/', {'ids': ids}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        self.assertEqual((data['geprueft'], data['bereits_geprueft']), (2, 0))
        gruende = {u['id']: u['grund'] for u in data['uebersprungen']}
        self.assertEqual(set(gruende), {str(self.e3.pk), '00000000-0000-0000-0000-000000000000'})
        self.assertIn('nicht „gebucht“', gruende[str(self.e3.pk)])
        self.assertIsNone(MietAutobuchungEntscheid.objects.get(pk=self.e3.pk).geprueft_am)
        self.assertEqual(self.client.get(f'{ENTSCHEIDE}zaehler/').json()['gesamt'], 0)
        zweiter = self.client.post(f'{ENTSCHEIDE}geprueft-sammel/', {'ids': ids[:2]}, format='json').json()
        self.assertEqual((zweiter['geprueft'], zweiter['bereits_geprueft']), (0, 2))

    def test_sammelaktion_eingabepruefung(self):
        for body in ({}, {'ids': []}, {'ids': 'abc'}, {'ids': ['kaputt']}, {'ids': [str(self.e1.pk)] * 501}):
            self.assertEqual(self.client.post(f'{ENTSCHEIDE}geprueft-sammel/', body, format='json').status_code, 400, body)
        self.assertEqual(self.client.get(f'{ENTSCHEIDE}zaehler/').json()['gesamt'], 2)

    def test_rueckgaengig_endpunkt(self):
        url = f'{ENTSCHEIDE}{self.e1.pk}/rueckgaengig/'
        self.assertEqual(self.client.post(url, {}, format='json').status_code, 400)                    # Grund Pflicht
        self.assertEqual(self.client.post(url, {'grund': ''}, format='json').status_code, 400)
        self.assertEqual(self.entscheid(self.ku1).ergebnis, 'gebucht')
        resp = self.client.post(url, {'grund': 'falscher Mieter'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        self.assertEqual((data['ergebnis'], data['gesperrt'], data['zahlung_status'], data['rueckgaengig_von_name']),
                         ('rueckgaengig', True, 'storniert', self.user.get_username()))
        self.assertEqual(self.frisch(self.ku1).status, 'vorschlag')
        self.assertEqual(self.client.get(f'{ENTSCHEIDE}zaehler/').json()['gesamt'], 1)                # rueckgaengig zaehlt nicht mehr
        self.assertEqual(self.client.post(url, {'grund': 'nochmal'}, format='json').status_code, 400)
        vorher = self.zustand()
        self.lauf()
        self.assertEqual(self.zustand(), vorher)

    def test_umbuchen_endpunkt(self):
        mv3 = self.neuer_vertrag(option=False)
        self.sollstellung(mv=mv3)
        url = f'{ENTSCHEIDE}{self.e1.pk}/umbuchen/'
        self.assertEqual(self.client.post(url, {'grund': 'x'}, format='json').status_code, 400)                      # Ziel fehlt
        self.assertEqual(self.client.post(url, {'personenkonto_id': str(mv3.personenkonto.id)}, format='json').status_code, 400)    # Grund fehlt
        self.assertEqual(self.client.post(url, {'personenkonto_id': 'kaputt', 'grund': 'x'}, format='json').status_code, 400)
        self.assertEqual(self.client.post(url, {'personenkonto_id': str(self.mv.personenkonto.id), 'grund': 'x'}, format='json').status_code, 400)
        self.assertEqual(self.entscheid(self.ku1).ergebnis, 'gebucht')
        resp = self.client.post(url, {'personenkonto_id': str(mv3.personenkonto.id), 'grund': 'anderer Mieter'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual((resp.json()['ergebnis'], resp.json()['gesperrt']), ('rueckgaengig', True))
        neu = MietZahlung.objects.get(kontoumsatz_id=self.ku1.pk)
        self.assertEqual((neu.personenkonto_id, neu.status, neu.erstellt_von_id), (mv3.personenkonto.id, 'aktiv', self.user.pk))
        self.assertEqual(resp.json()['plan']['umbuchung']['neue_zahlung_id'], str(neu.pk))

    def test_aktionen_nur_fuer_angemeldete(self):
        anonym = APIClient()
        for pfad in (f'{ENTSCHEIDE}{self.e1.pk}/geprueft/', f'{ENTSCHEIDE}{self.e1.pk}/rueckgaengig/', f'{ENTSCHEIDE}{self.e1.pk}/umbuchen/',
                     f'{ENTSCHEIDE}geprueft-sammel/'):
            self.assertEqual(anonym.post(pfad, {}, format='json').status_code, 401, pfad)
        self.assertEqual(anonym.get(f'{ENTSCHEIDE}zaehler/').status_code, 401)

    def test_liste_bleibt_read_only_aktionen_nur_per_post(self):
        self.assertEqual(self.client.post(ENTSCHEIDE, {}, format='json').status_code, 405)
        self.assertEqual(self.client.get(f'{ENTSCHEIDE}{self.e1.pk}/geprueft/').status_code, 405)
        self.assertEqual(self.client.patch(f'{ENTSCHEIDE}{self.e1.pk}/', {'ergebnis': 'abgelehnt'}, format='json').status_code, 405)


class KlickHookTest(AutobuchungBasis):
    """Abgleich Probelauf <-> manuelle Buchung wird beim Klick sofort aktualisiert; ein Fehler dort bricht den Klick nie ab."""

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def klick(self, ku):
        return self.client.post(f'{BASIS}e-banking/bank-buchungen/{ku.pk}/verbuchen/', {
            'buchungs_typ': 'debitor', 'personenkonto_id': str(self.mv.personenkonto.id),
        }, format='json')

    def test_klick_aktualisiert_den_abgleich_sofort(self):
        self.sollstellung()
        ku = self.ku()
        svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku).abgleich, 'nicht_gebucht')
        self.assertEqual(self.klick(ku).status_code, 200)
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku).abgleich, 'gleich')

    def test_klick_ohne_entscheid_unveraendert(self):
        self.sollstellung()
        ku = self.ku()
        self.assertEqual(self.klick(ku).status_code, 200)
        self.assertFalse(MietAutobuchungEntscheid.objects.exists())

    def test_fehler_im_hook_bricht_den_klick_nicht_ab(self):
        self.sollstellung()
        ku = self.ku()
        svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        with mock.patch.object(svc, 'berechne_abgleich', side_effect=RuntimeError('kaputt')):
            self.assertEqual(self.klick(ku).status_code, 200)
        self.assertEqual(Kontoumsatz.objects.get(pk=ku.pk).status, 'verbucht')
        self.assertEqual(MietZahlung.objects.filter(kontoumsatz_id=ku.pk, status='aktiv').count(), 1)
        self.assertEqual(MietAutobuchungEntscheid.objects.get(kontoumsatz=ku).abgleich, 'nicht_gebucht')    # Hook gescheitert: Stand des Laufs
        self.assertEqual(D('1200.00'), MietZahlung.objects.get(kontoumsatz_id=ku.pk).betrag)
