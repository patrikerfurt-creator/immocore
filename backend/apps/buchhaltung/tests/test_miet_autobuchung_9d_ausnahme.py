"""Stufe 4f-9d: Scharfschaltung MIT Ausnahme - ein Superuser darf NUR die Mindest-Lauf-/Mengen-Huerden (Probelauf-Dauer, Mindestzahl Vergleiche,
Kalendermonate + Spanne) mit Pflicht-Begruendung ueberspringen; alles andere (Superuser, Schalter, Bestaetigung, Quote 100 %, mindestens 1 Vergleich,
Modus) bleibt hart. Protokoll ueber das vorhandene Begruendungsfeld (Praefix), keine Migration.
"""
from datetime import date

from django.test import override_settings
from rest_framework.test import APIClient

from apps.buchhaltung.models import Kontoumsatz, MietAutobuchungEinstellungsprotokoll, MietZahlung
from apps.buchhaltung.tests.miet_autobuchung_hilfen import FREMD_IBAN, svc
from apps.buchhaltung.tests.test_miet_autobuchung_9b_api import ScharfschaltungBasis
from apps.objekte.models import Objekt

AUSNAHME = 'Mieter seit Jahren bekannt, Bestand aus Altverwaltung uebernommen'
ZYKLUS_DATEN = (date(2027, 1, 31), date(2027, 2, 3))        # 2 Kalendermonate, aber nur 3 Tage Spanne


class AusnahmeBasis(ScharfschaltungBasis):

    def ausnahme(self, text=AUSNAHME, client=None, **extra):
        return self.scharf(client, ausnahme_begruendung=text, **extra)

    def offene_huerden(self):
        return {v['code'] for v in self.client.get(self.url()).json()['scharf_voraussetzungen'] if not v['ok']}

    def assert_ausnahme_ok(self, uebersprungen):
        resp = self.ausnahme()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'scharf')
        p = MietAutobuchungEinstellungsprotokoll.objects.get()
        self.assertTrue(p.begruendung.startswith(f'AUSNAHME (übersprungen: {", ".join(uebersprungen)}): {AUSNAHME} | '), p.begruendung)
        self.assertIn('Probelauf einwandfrei', p.begruendung)
        self.assertIn('Freigabe scharf', p.begruendung)
        self.assertTrue(svc.ist_ausnahme_eintrag(p))
        self.assertEqual(self.objekt.miet_autobuchung_seit, p.geaendert_am)
        return resp, p


class AusnahmeEingabeTest(AusnahmeBasis):

    def test_ausnahme_ohne_oder_mit_kurzer_begruendung_400(self):
        self.probelauf_mit_vergleichen(tage=5)
        for text in ('   ', '          ', 'zu kurz', '123456789', '   kurz   '):
            resp = self.ausnahme(text)
            self.assert_unveraendert_probelauf(resp)
            self.assertIn('Begründung der Ausnahme zu kurz', resp.json()['error'])
        resp = self.ausnahme(12345)                                           # kein String
        self.assert_unveraendert_probelauf(resp)

    def test_leerer_oder_fehlender_wert_ist_das_normale_verhalten(self):
        self.probelauf_mit_vergleichen(tage=5)
        for extra in ({}, {'ausnahme_begruendung': ''}, {'ausnahme_begruendung': None}):
            resp = self.scharf(**extra)
            self.assert_unveraendert_probelauf(resp)
            self.assertIn('Scharfschaltung nicht möglich', resp.json()['error'])
            self.assertIn('läuft erst seit 5 Tag(en)', resp.json()['error'])

    def test_genau_zehn_zeichen_genuegen(self):
        self.probelauf_mit_vergleichen(tage=5)
        self.assertEqual(self.ausnahme('1234567890').status_code, 200)

    def test_nicht_superuser_403_auch_mit_gueltiger_ausnahme(self):
        self.probelauf_mit_vergleichen(tage=5)
        normal = APIClient()
        normal.force_authenticate(self.user)
        resp = self.ausnahme(client=normal)
        self.assert_unveraendert_probelauf(resp, 403)
        self.assertIn('Superuser', resp.json()['error'])

    def test_globaler_schalter_aus_lehnt_die_ausnahme_ab(self):
        self.probelauf_mit_vergleichen(tage=5)
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=False):
            self.assert_unveraendert_probelauf(self.ausnahme(), 409)

    def test_ohne_bestaetigung_oder_normale_begruendung_bleibt_pflicht(self):
        self.probelauf_mit_vergleichen(tage=5)
        for body in ({'bestaetigung': False}, {'begruendung': ''}, {'begruendung': '   '}):
            self.assert_unveraendert_probelauf(self.ausnahme(**body))

    def test_ausnahme_bei_anderem_modus_400(self):
        self.probelauf_mit_vergleichen(tage=5)
        for modus in ('aus', 'probelauf'):
            resp = self.client.post(self.url(), {'modus': modus, 'ausnahme_begruendung': AUSNAHME}, format='json')
            self.assert_unveraendert_probelauf(resp)
            self.assertIn('nur bei der Scharfschaltung', resp.json()['error'])
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_modus='aus')
        resp = self.client.post(self.url(), {
            'modus': 'probelauf', 'bestaetigung': True, 'begruendung': 'Start', 'ausnahme_begruendung': AUSNAHME,
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.objekt.refresh_from_db()
        self.assertEqual(self.objekt.miet_autobuchung_modus, 'aus')

    def test_abweichungen_begruendung_bleibt_abgelehnt_auch_mit_ausnahme(self):
        self.probelauf_mit_vergleichen(tage=5)
        resp = self.ausnahme(abweichungen_begruendung='egal')
        self.assert_unveraendert_probelauf(resp)
        self.assertIn('Ausnahme von der Probelauf-Quote gibt es nicht mehr', resp.json()['error'])
        with self.assertRaises(TypeError):
            svc.wechsle_modus(self.objekt, 'scharf', self.chef, bestaetigung=True, begruendung='x', abweichungen_begruendung='y')

    def test_service_nicht_superuser_403_vor_ausnahmepruefung(self):
        self.probelauf_mit_vergleichen(tage=5)
        with self.assertRaises(svc.MietAutobuchungVerboten):
            svc.wechsle_modus(self.objekt, 'scharf', self.user, bestaetigung=True, begruendung='x', ausnahme_begruendung=AUSNAHME)


class AusnahmeHuerdenTest(AusnahmeBasis):

    def test_ohne_ausnahme_bleiben_alle_huerden_hart(self):
        self.probelauf_mit_vergleichen(tage=5)
        self.assert_unveraendert_probelauf(self.scharf())

    def test_nur_probelauf_dauer(self):
        self.probelauf_mit_vergleichen(tage=5)
        self.assertEqual(self.offene_huerden(), {'probelauf_dauer'})
        self.assert_ausnahme_ok(['probelauf_dauer'])

    def test_nur_mindestzahl_vergleiche(self):
        self.probelauf_mit_vergleichen(tage=40)
        with override_settings(MIET_AUTOBUCHUNG_SCHARF_MIN_VERGLEICHE=3):
            self.assertEqual(self.offene_huerden(), {'probelauf_vergleiche'})
            self.assert_unveraendert_probelauf(self.scharf())
            self.assert_ausnahme_ok(['probelauf_vergleiche'])

    def test_nur_monate_und_spanne(self):
        self.probelauf_mit_vergleichen(daten=ZYKLUS_DATEN, tage=40)
        self.assertEqual(self.offene_huerden(), {'probelauf_zyklus'})
        self.assert_ausnahme_ok(['probelauf_zyklus'])

    def test_alle_huerden_gemeinsam(self):
        self.probelauf_mit_vergleichen(daten=(date(2027, 2, 10),), tage=1)         # 1 Vergleich, 1 Tag, 1 Monat
        self.assertEqual(self.offene_huerden(), {'probelauf_dauer', 'probelauf_vergleiche', 'probelauf_zyklus'})
        self.assert_unveraendert_probelauf(self.scharf())
        self.assert_ausnahme_ok(['probelauf_dauer', 'probelauf_vergleiche', 'probelauf_zyklus'])

    def test_ausnahme_ohne_offene_huerde_ist_eine_normale_freigabe(self):
        self.probelauf_mit_vergleichen()
        resp = self.ausnahme()
        self.assertEqual(resp.status_code, 200, resp.content)
        p = MietAutobuchungEinstellungsprotokoll.objects.get()
        self.assertFalse(svc.ist_ausnahme_eintrag(p))
        self.assertTrue(p.begruendung.startswith('Probelauf einwandfrei'))
        self.assertIn(f'keine Hürde offen: {AUSNAHME}', p.begruendung)


class AusnahmeHartTest(AusnahmeBasis):
    """Nicht uebersteuerbar: Quote 100 % (jede Abweichung), mindestens 1 Vergleich, Modus."""

    def test_eine_abweichung_blockiert_auch_mit_ausnahme(self):
        kus = self.probelauf_mit_vergleichen(tage=5)
        from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
        storniere_miet_zahlung(MietZahlung.objects.get(kontoumsatz_id=kus[1].pk), 'x', self.user)
        mv2 = self.neuer_vertrag(option=False)
        self.sollstellung(periode=date(2027, 2, 1), mv=mv2)
        self.assertEqual(self.klick(kus[1], mv2).status_code, 200)
        resp = self.ausnahme()
        self.assert_unveraendert_probelauf(resp)
        fehler = resp.json()['error']
        self.assertTrue(fehler.startswith('Ausnahme nicht möglich: '), fehler)
        self.assertIn('Quote 50,0 % (1/2)', fehler)
        self.assertIn('anderes Konto', fehler)
        self.assertFalse(self.client.get(self.url()).json()['scharf_mit_ausnahme_moeglich'])

    def test_nicht_gebucht_abweichend_blockiert_auch_mit_ausnahme(self):
        self.probelauf_mit_vergleichen(tage=5)
        ku3, _mv2 = self.offener_umsatz()
        Kontoumsatz.objects.filter(pk=ku3.pk).update(status='ignoriert')
        svc.abgleich_aktualisieren(self.objekt)
        self.assertEqual(svc.probelauf_quote(self.objekt)['nicht_gebucht_abweichend'], 1)
        resp = self.ausnahme()
        self.assert_unveraendert_probelauf(resp)
        self.assertIn('Ausnahme nicht möglich', resp.json()['error'])
        self.assertIn('ignoriert oder manuell gebucht und wieder storniert', resp.json()['error'])
        self.assertFalse(self.client.get(self.url()).json()['scharf_mit_ausnahme_moeglich'])

    def test_null_vergleiche_auch_mit_ausnahme_abgelehnt(self):
        self.assertEqual(svc.probelauf_quote(self.objekt)['bewertet'], 0)
        resp = self.ausnahme()
        self.assert_unveraendert_probelauf(resp)
        self.assertIn('Ausnahme nicht möglich', resp.json()['error'])
        self.assertIn('kein einziger Probelauf-Umsatz', resp.json()['error'])
        self.assertFalse(self.client.get(self.url()).json()['scharf_mit_ausnahme_moeglich'])

    def test_nur_ein_offener_noch_nicht_verglichener_umsatz_zaehlt_nicht_als_vergleich(self):
        self.offener_umsatz()
        self.assertEqual(svc.probelauf_quote(self.objekt)['bewertet'], 0)
        self.assert_unveraendert_probelauf(self.ausnahme())

    def test_nur_aus_dem_probelauf_auch_mit_ausnahme(self):
        self.probelauf_mit_vergleichen(tage=5)
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_modus='aus')
        resp = self.ausnahme()
        self.assertEqual(resp.status_code, 400)
        self.assertIn('nur aus dem Probelauf', resp.json()['error'])
        self.assertFalse(MietAutobuchungEinstellungsprotokoll.objects.exists())

    def test_regelversion_gilt_weiter(self):
        self.probelauf_mit_vergleichen(tage=5)
        from apps.buchhaltung.models import MietAutobuchungEntscheid
        MietAutobuchungEntscheid.objects.update(regel_version='0')                    # keine Entscheide der aktuellen Regelversion mehr
        resp = self.ausnahme()
        self.assert_unveraendert_probelauf(resp)
        self.assertIn('kein einziger Probelauf-Umsatz', resp.json()['error'])


class AusnahmeStatusTest(AusnahmeBasis):

    def test_status_felder_ausnahme_moeglich_und_scharf_mit_ausnahme_moeglich(self):
        self.probelauf_mit_vergleichen(tage=5)
        data = self.client.get(self.url()).json()
        flags = {v['code']: v['ausnahme_moeglich'] for v in data['scharf_voraussetzungen']}
        self.assertEqual(flags, {
            'global_aktiv': False, 'superuser': False, 'im_probelauf': False, 'probelauf_dauer': True,
            'probelauf_vergleiche': True, 'probelauf_zyklus': True, 'probelauf_quote': False,
        })
        self.assertFalse(data['scharf_verfuegbar'])                                  # unveraendert: ohne Ausnahme gerechnet
        self.assertTrue(data['scharf_mit_ausnahme_moeglich'])

    def test_scharf_mit_ausnahme_moeglich_nur_fuer_superuser_mit_schalter(self):
        self.probelauf_mit_vergleichen(tage=5)
        normal = APIClient()
        normal.force_authenticate(self.user)
        self.assertFalse(normal.get(self.url()).json()['scharf_mit_ausnahme_moeglich'])
        with override_settings(MIET_AUTOBUCHUNG_AKTIV=False):
            self.assertFalse(self.client.get(self.url()).json()['scharf_mit_ausnahme_moeglich'])
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_modus='aus')
        self.assertFalse(self.client.get(self.url()).json()['scharf_mit_ausnahme_moeglich'])

    def test_ohne_vergleich_ist_scharf_mit_ausnahme_nicht_moeglich(self):
        data = self.client.get(self.url()).json()
        self.assertFalse(data['scharf_verfuegbar'])
        self.assertFalse(data['scharf_mit_ausnahme_moeglich'])

    def test_protokollzeile_traegt_ausnahme_flag(self):
        self.probelauf_mit_vergleichen(tage=5)
        self.assertEqual(self.ausnahme().status_code, 200)
        self.assertEqual(self.client.post(self.url(), {'modus': 'probelauf'}, format='json').status_code, 200)
        protokoll = self.client.get(self.url()).json()['protokoll']
        self.assertEqual([(z['modus_neu'], z['ausnahme']) for z in protokoll], [('probelauf', False), ('scharf', True)])
        self.assertTrue(protokoll[1]['begruendung'].startswith('AUSNAHME (übersprungen: probelauf_dauer): '))

    def test_normale_scharfschaltung_hat_kein_ausnahme_flag(self):
        self.probelauf_mit_vergleichen()
        resp = self.scharf()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([z['ausnahme'] for z in resp.json()['protokoll']], [False])

    def test_ist_ausnahme_eintrag_nur_bei_scharf_und_praefix(self):
        self.assertTrue(svc.ist_ausnahme_eintrag('AUSNAHME (übersprungen: probelauf_dauer): x | y'))
        self.assertFalse(svc.ist_ausnahme_eintrag('Probelauf einwandfrei AUSNAHME (übersprungen: x)'))
        self.assertFalse(svc.ist_ausnahme_eintrag(''))
        p = MietAutobuchungEinstellungsprotokoll(modus_alt='scharf', modus_neu='probelauf', begruendung='AUSNAHME (übersprungen: x): y')
        self.assertFalse(svc.ist_ausnahme_eintrag(p))

    def test_protokoll_bleibt_unveraendert_und_unloeschbar(self):
        from django.core.exceptions import ValidationError
        self.probelauf_mit_vergleichen(tage=5)
        self.assertEqual(self.ausnahme().status_code, 200)
        p = MietAutobuchungEinstellungsprotokoll.objects.get()
        p.begruendung = 'nachtraeglich geaendert'
        with self.assertRaises(ValidationError):
            p.save()
        with self.assertRaises(ValidationError):
            p.delete()
        self.assertTrue(svc.ist_ausnahme_eintrag(MietAutobuchungEinstellungsprotokoll.objects.get()))


class AusnahmeBuchtDanachTest(AusnahmeBasis):

    def test_nach_ausnahme_scharfschaltung_bucht_der_lauf_und_seit_ist_protokollzeit(self):
        self.probelauf_mit_vergleichen(daten=(date(2027, 2, 10),), tage=1)
        _resp, p = self.assert_ausnahme_ok(['probelauf_dauer', 'probelauf_vergleiche', 'probelauf_zyklus'])
        self.assertTrue(svc._scharf_protokolliert(self.objekt))
        mv2 = self.neuer_vertrag(option=False)
        mv2.mieter.ibans = [FREMD_IBAN]
        mv2.mieter.save(update_fields=['ibans'])
        self.sollstellung(periode=date(2027, 2, 1), mv=mv2)
        ku = self.ku(datum=date(2027, 2, 12), vz='Miete neu', iban=FREMD_IBAN)
        ergebnis = svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        self.assertEqual(ergebnis['objekte'][0]['gebucht'], 1, ergebnis)
        self.assertEqual(self.entscheid(ku).ergebnis, 'gebucht')
        self.assertTrue(MietZahlung.objects.filter(kontoumsatz_id=ku.pk).exists())
