"""Stufe 4f-8b: Erkennungssignal Kaution (Pipeline-Stufe 1m).

Teilstring „kaution“ (gross/klein; trifft auch „Mietkaution“, „Kautionszahlung“) + Mieter-IBAN oder Vertragsnummer + EXISTIERENDE MietKaution
des Vertrags -> Vorschlag mit Quelle ``miet_kaution`` (Konfidenz <= 0.90), nie vorausgewaehlt (kein ``erkannt_personenkonto``), nie gelernt, nie
automatisch gebucht, vom Mieterzahlungs-Zweig abgelehnt. Ohne Kaution des Vertrags oder mit OPOS-Referenz: normaler Mietvorschlag mit
Warnhinweis „Verwendungszweck nennt Kaution“; ohne das Stichwort bleibt das bisherige Verhalten unveraendert.
"""
from django.test import override_settings

from apps.buchhaltung.models import BankMatchRegel, Buchung, Kontoumsatz, MietKautionBewegung, MietZahlung
from apps.buchhaltung.services import miet_erkennungs_service as svc
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.tests.test_miet_erkennung import D, FREMD_IBAN, P_IBAN, ErkennungsBasis
from apps.personen.models import Mietvertrag


@override_settings(MIET_KAUTION_AKTIV=True)
class KautionSignalTest(ErkennungsBasis):

    def setUp(self):
        super().setUp()
        self.kaution = ks.lege_kaution_an(self.mv, self.user, soll_betrag=D('3000.00'), raten=None)

    def nur_vorschlag(self, ku):
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'vorschlag')
        self.assertIsNone(ku.buchung_id)
        self.assertFalse(MietZahlung.objects.filter(kontoumsatz=ku).exists())
        self.assertFalse(MietKautionBewegung.objects.exists())
        self.assertFalse(ku.erkennungs_logs.filter(auto_verbucht=True).exists())

    def test_stichwort_plus_iban_ist_kautionsvorschlag_ohne_vorauswahl(self):
        ku = self.erkenne(betrag='3000.00', iban=P_IBAN, vz='Kaution Wohnung 1')
        self.nur_vorschlag(ku)
        self.assertEqual(ku.erkennungs_quelle, 'miet_kaution')
        self.assertLessEqual(ku.erkennungs_konfidenz, D('0.90'))
        self.assertIn('Kaution', ku.erkennungs_begruendung)
        self.assertIsNone(ku.erkannt_personenkonto)                              # keine Vorauswahl eines Mieterkontos
        log = ku.erkennungs_logs.get()
        self.assertEqual((log.stufe_erreicht, log.quelle, log.details_json['art']), ('1m', 'miet_kaution', 'kaution'))
        self.assertIn('kaution_stichwort', log.details_json['signale'])
        self.assertEqual(len(log.details_json['alternativen']), 1)               # Kandidat nur als Alternative im Log

    def test_teilstring_trifft_mietkaution_und_kautionszahlung(self):
        for vz in ('Mietkaution Wohnung', 'KAUTION', 'Mieter-Kaution 1/3', 'Kautionszahlung', 'Rate 1 kaution.'):
            ku = self.erkenne(betrag='1000.00', iban=P_IBAN, vz=vz)
            self.assertEqual(ku.erkennungs_quelle, 'miet_kaution', vz)

    def test_stichwort_plus_vertragsnummer_ohne_iban(self):
        Mietvertrag.objects.filter(pk=self.mv.pk).update(vertragsnummer='MV-12-0003')
        ku = self.erkenne(betrag='1000.00', vz='Kaution MV-12-0003', iban=FREMD_IBAN)
        self.nur_vorschlag(ku)
        self.assertEqual(ku.erkennungs_quelle, 'miet_kaution')

    def test_konfidenz_nie_ueber_090_auch_bei_vertragsnummer_plus_iban(self):
        Mietvertrag.objects.filter(pk=self.mv.pk).update(vertragsnummer='MV-12-0003')
        ku = self.erkenne(betrag='1000.00', iban=P_IBAN, vz='Kaution MV-12-0003')
        self.assertEqual(ku.erkennungs_quelle, 'miet_kaution')
        self.assertLessEqual(ku.erkennungs_konfidenz, D('0.90'))

    def test_mehrere_vertraege_gleicher_mieter_konfidenz_050_alternativen(self):
        mv2 = self.vertrag_gleicher_mieter()
        ks.lege_kaution_an(mv2, self.user, soll_betrag=D('1000.00'), raten=None)
        ku = self.erkenne(betrag='1000.00', iban=P_IBAN, vz='Kaution')
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_kaution', D('0.50')))
        self.assertEqual(len(ku.erkennungs_logs.get().details_json['alternativen']), 2)

    def test_nur_vertraege_mit_kaution_sind_kandidaten(self):
        self.vertrag_gleicher_mieter()                                            # zweiter Vertrag OHNE Kaution
        ku = self.erkenne(betrag='1000.00', iban=P_IBAN, vz='Kaution')
        self.assertEqual(ku.erkennungs_quelle, 'miet_kaution')
        self.assertEqual(len(ku.erkennungs_logs.get().details_json['alternativen']), 1)

    def test_ohne_existierende_kaution_normaler_mietvorschlag_mit_warnhinweis(self):
        self.kaution.delete()
        ku = self.erkenne(betrag='1000.00', iban=P_IBAN, vz='Kaution Wohnung')
        self.assertEqual(ku.erkennungs_quelle, 'miet_iban')
        self.assertIn(svc.WARNUNG_KAUTION, ku.erkennungs_begruendung)
        self.assertEqual(ku.erkannt_personenkonto, self.mv.personenkonto)

    def test_vorschlag_objekt_art_und_nie_auto_vorauswahl(self):
        ku = self.ku(betrag='1000.00', iban=P_IBAN, vz='Kaution')
        v = svc.finde_mieter_vorschlag(ku)
        self.assertEqual((v.art, v.quelle), ('kaution', 'miet_kaution'))
        self.assertFalse(v.eindeutig)

    def test_ohne_stichwort_unveraendert(self):
        self.sollstellung()
        ku = self.erkenne(betrag='1428.00', iban=P_IBAN, vz='Miete Februar')
        self.assertEqual((ku.erkennungs_quelle, ku.erkennungs_konfidenz), ('miet_iban', D('0.90')))
        self.assertNotIn('Kaution', ku.erkennungs_begruendung)

    def test_normaler_mietvorschlag_mit_stichwort_und_opos_bekommt_warnhinweis(self):
        ss = self.sollstellung()
        ku = self.erkenne(betrag='1428.00', iban=P_IBAN, vz=f'Miete und Kaution {ss.opos_nr}')    # OPOS-Referenz: bleibt Mietvorschlag
        self.assertEqual(ku.erkennungs_quelle, 'miet_referenz')
        self.assertIn(svc.WARNUNG_KAUTION, ku.erkennungs_begruendung)
        self.assertIn('Verwendungszweck nennt', ku.erkennungs_begruendung)
        self.assertEqual(ku.erkannt_personenkonto, self.mv.personenkonto)

    def test_fremde_iban_ohne_vertragsnummer_kein_kautionsvorschlag(self):
        ku = self.erkenne(betrag='1000.00', iban=FREMD_IBAN, vz='Kaution')
        self.assertNotEqual(ku.erkennungs_quelle, 'miet_kaution')

    def test_ausgang_wird_nicht_erkannt(self):
        ku = self.erkenne(betrag='-1000.00', iban=P_IBAN, vz='Kaution Rueckzahlung')
        self.assertNotEqual(ku.erkennungs_quelle, 'miet_kaution')

    def test_nie_gebucht_nie_gelernt(self):
        n_buchungen, n_regeln = Buchung.objects.count(), BankMatchRegel.objects.count()
        ku = self.erkenne(betrag='1000.00', iban=P_IBAN, vz='Kaution')
        self.nur_vorschlag(ku)
        self.assertEqual((Buchung.objects.count(), BankMatchRegel.objects.count()), (n_buchungen, n_regeln))
        erneut = self.erkenne(betrag='1000.00', iban=P_IBAN, vz='Kaution')                 # Idempotenz: wieder nur Vorschlag
        self.nur_vorschlag(erneut)
        self.assertEqual(Buchung.objects.count(), n_buchungen)

    def test_mieterzahlungs_zweig_lehnt_kautionsvorschlag_ab(self):
        from rest_framework.test import APIClient
        ku = self.erkenne(betrag='1428.00', iban=P_IBAN, vz='Kaution')
        client = APIClient()
        client.force_authenticate(self.user)
        r = client.post(
            f'/api/v1/e-banking/bank-buchungen/{ku.pk}/verbuchen/',
            {'buchungs_typ': 'debitor', 'personenkonto_id': str(self.mv.personenkonto.pk)}, format='json',
        )
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('Mietkaution', r.json()['error'])
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'vorschlag')
        self.assertFalse(MietZahlung.objects.exists())

    def test_ansicht_kennt_quelle_ohne_tilgungsvorschau(self):
        from apps.buchhaltung.services import miet_erkennung_ansicht as ansicht
        self.assertIn('miet_kaution', ansicht.MIETER_QUELLEN)
        self.assertNotIn('miet_kaution', ansicht.VORSCHAU_QUELLEN)
        ku = self.erkenne(betrag='1000.00', iban=P_IBAN, vz='Kaution')
        daten = ansicht.baue_mieter_ansichten([ku])[ku.pk]
        self.assertIsNone(daten.get('tilgungsvorschau'))
        self.assertEqual(len(daten['alternativen']), 1)

    def test_quelle_ist_im_modell_gueltig(self):
        werte = [w for w, _ in Kontoumsatz.ERKENNUNGS_QUELLE_CHOICES]
        self.assertIn('miet_kaution', werte)
