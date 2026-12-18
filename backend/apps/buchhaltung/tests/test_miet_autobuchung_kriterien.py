"""Stufe 4f-9a: Kriterienfunktion ``pruefe`` der Auto-Buchung Mieterzahlungen - jede NIE-Regel einzeln (Grundcode, nichts gebucht),
Signalpaar-Matrix, Betragsfaelle, Rueckstau/Alter, Limits. ``pruefe`` ist rein lesend: jeder Test prueft zusaetzlich, dass sich nichts aendert.
"""
from datetime import date, timedelta

from django.test import override_settings
from django.utils import timezone

from apps.buchhaltung.models import (
    Forderungsfall, Kontoumsatz, Mahnlauf, Mahnung, MietAutobuchungEntscheid, MietKaution, MietSollstellung, UStVoranmeldung,
)
from apps.buchhaltung.services.miet_sollstellung_service import lege_nebenforderung_an
from apps.buchhaltung.services.miet_saldovortrag_service import lege_miet_saldovortrag_an
from apps.buchhaltung.tests.miet_autobuchung_hilfen import (
    DATUM, FEB, FREMD_IBAN, MAERZ, P_IBAN, AutobuchungBasis, AutobuchungUstBasis, D, svc,
)
from apps.buchhaltung.tests.miet_lastschrift_hilfen import MANDAT_IBAN
from apps.konten.models import Konto
from apps.objekte.models import Wirtschaftsjahr
from apps.personen.models import Mietvertrag, SEPAMandat


class GlueckspfadTest(AutobuchungBasis):

    def test_iban_plus_betrag_wuerde_buchen_mit_plan(self):
        ss = self.sollstellung()
        ku = self.ku()
        vorher = self.zustand()
        erg = self.assert_buchen(ku)
        self.assertEqual(self.zustand(), vorher)                      # rein lesend
        self.assertEqual(erg.quelle, 'miet_iban')
        self.assertEqual(erg.personenkonto_id, self.mv.personenkonto.id)
        self.assertIn('iban', erg.signale)
        self.assertIn('betrag_einzel', erg.signale)
        plan = erg.plan
        self.assertEqual((plan['betrag'], plan['zahlungsdatum'], plan['wirtschaftsjahr'], plan['guthaben']),
                         ('1200.00', '2027-02-10', 2027, '0.00'))
        self.assertEqual(len(plan['sollstellungen']), 1)
        zeile = plan['sollstellungen'][0]
        self.assertEqual((zeile['sollstellung_id'], zeile['opos_nr'], zeile['vorgesehen'], zeile['vollstaendig']),
                         (str(ss.id), ss.opos_nr, '1200.00', True))
        self.assertEqual({(p['ba'], p['netto'], p['ust']) for p in zeile['positionen']},
                         {('015', '1000.00', '0.00'), ('016', '200.00', '0.00')})
        self.assertEqual((plan['netto_summe'], plan['ust_summe']), ('1200.00', '0.00'))

    def test_referenz_plus_iban_plus_betrag_quelle_referenz(self):
        ss = self.sollstellung()
        ku = self.ku(vz=f'Miete {ss.opos_nr}')
        self.assertEqual(ku.erkennungs_quelle, 'miet_referenz')
        erg = self.assert_buchen(ku)
        self.assertEqual(erg.quelle, 'miet_referenz')

    def test_ergebnis_unabhaengig_vom_objektmodus(self):
        """``pruefe`` ist reine Kriterienfunktion: der Modus des Objekts spielt keine Rolle (den prueft der Lauf)."""
        self.sollstellung()
        ku = self.ku()
        self.objekt_probelauf('aus')
        self.assert_buchen(ku)


class NieRegelnTest(AutobuchungBasis):
    """NIE-Regeln 1 bis 12 je einzeln."""

    def vertrag_zwei(self, iban=P_IBAN):
        mv = self.neuer_vertrag(option=False)
        mv.mieter.ibans = [iban]
        mv.mieter.save(update_fields=['ibans'])
        return mv

    # --- 1 Kaution --------------------------------------------------------------------------
    def kaution(self, soll='3000.00'):
        return MietKaution.objects.create(mietvertrag=self.mv, objekt=self.objekt, soll_betrag=D(soll), erstellt_von=self.user)

    def test_1_kaution_stichwort_mit_kaution_ist_kautionsvorschlag(self):
        self.sollstellung()
        self.kaution()
        ku = self.ku(vz='Mietkaution Wohnung 1')
        self.assertEqual(ku.erkennungs_quelle, 'miet_kaution')
        self.assert_grund(ku, 'kaution')

    def test_1_kaution_stichwort_ohne_kaution_vertrag_bleibt_manuell(self):
        self.sollstellung()
        ku = self.ku(vz='Kaution fuer Miete')                       # normaler Mietvorschlag mit Warnhinweis
        self.assertEqual(ku.erkennungs_quelle, 'miet_iban')
        self.assert_grund(ku, 'kaution', exakt=True)

    def test_1_betrag_gleich_kautionsrest_oder_rate(self):
        self.sollstellung()
        self.kaution('1200.00')                                      # Rest 1200 = Betrag, Verwendungszweck unauffaellig
        self.assert_grund(self.ku(vz='Miete Februar'), 'kaution', exakt=True)

    def test_1_betrag_gleich_rate_der_kaution(self):
        from apps.buchhaltung.models import MietKautionRate
        self.sollstellung()
        k = self.kaution('3600.00')
        MietKautionRate.objects.create(kaution=k, nr=1, faellig_am=FEB, betrag=D('1200.00'))
        self.assert_grund(self.ku(vz='Miete'), 'kaution', exakt=True)

    def test_1_kaution_abgeschlossen_oder_ohne_rest_sperrt_nicht(self):
        self.sollstellung()
        k = self.kaution('1200.00')
        MietKaution.objects.filter(pk=k.pk).update(phase='abgeschlossen')
        self.assert_buchen(self.ku(vz='Miete'))

    # --- 2 Mehrdeutigkeit, Lastschrift-Einzelgutschrift -------------------------------------
    def vertrag_gleicher_mieter(self, kalt='500.00', nk='100.00'):
        """Zweiter (steuerfreier) Vertrag DERSELBEN Person in einer weiteren Einheit (600 brutto)."""
        from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
        from apps.objekte.models import Einheit
        self._einheit_zaehler += 1
        einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr=f'X{self._einheit_zaehler}', einheit_typ='Gewerbe', lage='1.OG')
        mv = Mietvertrag.objects.create(
            einheit=einheit, mieter=self.mieter, beginn=date(2027, 1, 1), kaltmiete=D(kalt), nebenkosten_vorauszahlung=D(nk),
            umsatzsteuer_option=False,
        )
        personenkonto_fuer_mietvertrag_anlegen(mv)
        return mv

    def test_2_zwei_vertraege_gleiche_iban_ohne_betragsbestaetigung_mehrdeutig(self):
        self.sollstellung()
        mv2 = self.vertrag_gleicher_mieter()
        self.sollstellung(mv=mv2)
        ku = self.ku(betrag='999.00')
        self.assertEqual(ku.erkennungs_quelle, 'miet_mehrdeutig')
        self.assert_grund(ku, 'mehrdeutig')

    def test_2_eindeutig_aber_mit_alternative(self):
        self.sollstellung()                                              # 1200
        mv2 = self.vertrag_gleicher_mieter()
        self.sollstellung(mv=mv2)                                        # 600: nur der erste Vertrag wird vom Betrag bestaetigt
        ku = self.ku()
        self.assertEqual(ku.erkennungs_quelle, 'miet_iban')
        erg = self.assert_grund(ku, 'mehrere_alternativen', exakt=True)
        self.assertEqual(erg.personenkonto_id, self.mv.personenkonto.id)

    def test_2_ls_einzel_nie_automatisch(self):
        ku = self.ku(erkennen=False)
        Kontoumsatz.objects.filter(pk=ku.pk).update(status='vorschlag', erkennungs_quelle='miet_ls_einzel')
        self.assert_grund(ku, 'ls_einzel')

    # --- 3 Guthaben -------------------------------------------------------------------------
    def test_3_ueberzahlung_ist_guthaben(self):
        self.sollstellung()
        ku = self.ku(betrag='1500.00')
        self.assert_grund(ku, 'guthaben')

    def test_3_zahlung_ohne_sollstellung_ist_guthaben(self):
        ku = self.ku()
        self.assertEqual(ku.erkennungs_quelle, 'miet_iban')
        erg = self.assert_grund(ku, 'guthaben')
        self.assertIsNone(erg.plan)

    def test_3_teilzahlung(self):
        self.sollstellung()
        self.assert_grund(self.ku(betrag='500.00'), 'teilzahlung')

    # --- 4 Typ ------------------------------------------------------------------------------
    def test_4_saldovortrag_ist_kein_miettyp(self):
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='90080', kontoname='Saldenvortraege Debitoren')
        lege_miet_saldovortrag_an(self.mv, FEB, D('300.00'), D('100.00'), self.user)
        self.sollstellung()
        ku = self.ku(betrag='1600.00')
        self.assertIn('betrag_summe_faellig', self.assert_grund(ku, 'nicht_miete_typ', exakt=True).signale)

    def test_4_mahngebuehr_ist_kein_miettyp(self):
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41940', kontoname='Erloese Mahngebuehren', kontoart='standard')
        self.sollstellung()
        lauf = Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.user)
        mahnung = Mahnung.objects.create(lauf=lauf, personenkonto=self.mv.personenkonto, mahnstufe=1, offene_posten_summe=D('1200.00'))
        lege_nebenforderung_an(self.mv, 'mahngebuehr', D('2.50'), date(2027, 2, 5), self.user, mahnung=mahnung)
        self.assert_grund(self.ku(betrag='1202.50'), 'nicht_miete_typ', exakt=True)

    # --- 6 Buchhaltung ----------------------------------------------------------------------
    def test_6_voranmeldungszeitraum_verbucht(self):
        self.sollstellung()
        UStVoranmeldung.objects.create(
            objekt=self.objekt, zeitraum_von=date(2027, 2, 1), zeitraum_bis=date(2027, 2, 28), zeitraum_art='monat', versteuerung='ist',
            ust_betrag=D('0.00'), zahllast=D('0.00'), vorschau_hash='x', erstellt_von=self.user,
        )
        self.assert_grund(self.ku(), 'va_zeitraum_verbucht', exakt=True)

    def test_6_voranmeldung_anderer_monat_sperrt_nicht(self):
        self.sollstellung()
        UStVoranmeldung.objects.create(
            objekt=self.objekt, zeitraum_von=date(2027, 1, 1), zeitraum_bis=date(2027, 1, 31), zeitraum_art='monat', versteuerung='ist',
            ust_betrag=D('0.00'), zahllast=D('0.00'), vorschau_hash='x', erstellt_von=self.user,
        )
        self.assert_buchen(self.ku())

    def test_6_wirtschaftsjahr_fehlt(self):
        self.sollstellung()
        self.assert_grund(self.ku(datum=date(2028, 1, 5)), 'wj_fehlt', exakt=True)

    def test_6_wirtschaftsjahr_geschlossen(self):
        self.sollstellung()
        ku = self.ku()
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')
        self.assert_grund(ku, 'wj_geschlossen', exakt=True)

    def test_6_bank_konto_fehlt_im_wirtschaftsjahr(self):
        self.sollstellung()
        ku = self.ku()
        Konto.objects.filter(pk=self.bank_konto.pk).delete()
        self.assert_grund(ku, 'konto_fehlt', exakt=True)

    def test_6_erloeskonto_fehlt_im_wirtschaftsjahr_der_zahlung(self):
        self.sollstellung()                                         # Positionen zeigen auf 41500/41600 im WJ 2027
        wj28 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2028, beginn_monat=1, status='offen')
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='18000', kontoname='Bank', kontoart='standard')
        self.assert_grund(self.ku(datum=date(2028, 1, 5)), 'konto_fehlt', exakt=True)

    # --- 7 Leistungsbeginn ------------------------------------------------------------------
    def test_7_periode_beginnt_nach_dem_vorlauf(self):
        self.sollstellung(periode=MAERZ)
        ku = self.ku(datum=DATUM)                                    # 10.02. + 7 Tage = 17.02. < 01.03.
        self.assert_grund(ku, 'vor_leistungsbeginn', exakt=True)

    def test_7_periode_innerhalb_des_vorlaufs_ist_erlaubt(self):
        self.sollstellung(periode=MAERZ)
        self.assert_buchen(self.ku(datum=date(2027, 2, 25)))         # 25.02. + 7 Tage = 04.03. >= 01.03.

    def test_7_teilmonat_faellig_erst_nach_dem_vorlauf(self):
        mv = self.neuer_vertrag(option=False, beginn=date(2027, 2, 20))
        mv.mieter.ibans = [FREMD_IBAN]
        mv.mieter.save(update_fields=['ibans'])
        ss = self.sollstellung(mv=mv)
        self.assertGreater(ss.faellig_am, date(2027, 2, 17))
        ku = self.ku(betrag=str(ss.summe_brutto), iban=FREMD_IBAN)
        self.assert_grund(ku, 'nicht_faellig', exakt=True)

    # --- 8 Vertrag --------------------------------------------------------------------------
    def test_8_vertrag_beendet(self):
        self.sollstellung()
        Mietvertrag.objects.filter(pk=self.mv.pk).update(status='beendet', ende=date(2027, 1, 31))
        ku = self.ku()
        self.assertEqual(ku.erkennungs_quelle, 'miet_iban')
        self.assert_grund(ku, 'vertrag_beendet', exakt=True)

    def test_8_gekuendigter_vertrag_ist_erlaubt(self):
        """N10: gekuendigte Vertraege sind einbezogen."""
        self.sollstellung()
        Mietvertrag.objects.filter(pk=self.mv.pk).update(status='gekuendigt', ende=date(2027, 6, 30))
        self.assert_buchen(self.ku())

    def test_8_mieterkonto_nicht_aktiv(self):
        pk = self.mv.personenkonto
        pk.status = 'archiviert'
        ku = self.ku(erkennen=False)
        self.assertEqual(svc._vertrag_codes(ku, pk, self.mv), ['konto_nicht_aktiv'])

    def test_8_offener_forderungsfall(self):
        self.sollstellung()
        ku = self.ku()
        fall = Forderungsfall.objects.create(
            personenkonto=self.mv.personenkonto, objekt=self.objekt, eroeffnet_von=self.user, hauptforderung=D('1200.00'),
        )
        self.assert_grund(ku, 'forderungsfall', exakt=True)
        Forderungsfall.objects.filter(pk=fall.pk).update(status='erfolgreich', abgeschlossen_am=DATUM)
        self.assert_buchen(ku)

    def test_8_vertrag_ausgeschlossen(self):
        self.sollstellung()
        ku = self.ku()
        Mietvertrag.objects.filter(pk=self.mv.pk).update(autobuchung_ausgeschlossen=True, autobuchung_ausgeschlossen_grund='Wunsch')
        self.assert_grund(ku, 'vertrag_ausgeschlossen', exakt=True)

    # --- 9 SEPA-Mandat ----------------------------------------------------------------------
    def test_9_aktives_sepa_mandat(self):
        self.sollstellung()
        SEPAMandat.objects.create(
            mandatsreferenz='MND-1', iban=MANDAT_IBAN, unterzeichnet_am=date(2026, 12, 1), aktiv=True, person=self.mieter, mietvertrag=self.mv,
        )
        self.assert_grund(self.ku(), 'sepa_mandat', exakt=True)

    def test_9_inaktives_mandat_sperrt_nicht(self):
        self.sollstellung()
        SEPAMandat.objects.create(
            mandatsreferenz='MND-2', iban=MANDAT_IBAN, unterzeichnet_am=date(2026, 12, 1), aktiv=False, person=self.mieter, mietvertrag=self.mv,
        )
        self.assert_buchen(self.ku())

    # --- 10 OPOS ----------------------------------------------------------------------------
    def test_10_genannte_opos_wird_von_der_standardtilgung_nicht_getroffen(self):
        self.sollstellung(periode=date(2027, 1, 1))
        feb = self.sollstellung()
        ku = self.ku(vz=f'Miete {feb.opos_nr}')                      # Standardtilgung zahlt die AELTESTE (Januar), genannt ist Februar
        self.assert_grund(ku, 'opos_abweichend', exakt=True)

    def test_10_genannte_opos_wird_getroffen(self):
        jan = self.sollstellung(periode=date(2027, 1, 1))
        self.sollstellung()
        self.assert_buchen(self.ku(vz=f'Miete {jan.opos_nr}'))

    # --- 11 Limits, Alter, Rueckstau --------------------------------------------------------
    def test_11_betrag_ueber_limit(self):
        self.sollstellung()
        ku = self.ku()
        with override_settings(MIET_AUTOBUCHUNG_MAX_BETRAG=D('1000')):
            self.assert_grund(ku, 'limit_betrag', exakt=True)
        with override_settings(MIET_AUTOBUCHUNG_MAX_BETRAG=D('1200')):          # Grenzwert: genau das Limit ist noch erlaubt
            self.assert_buchen(ku)

    def test_11_tageslimit_anzahl_und_summe(self):
        mv2 = self.vertrag_zwei(FREMD_IBAN)
        self.sollstellung()
        self.sollstellung(mv=mv2)
        ku1 = self.ku()
        ku2 = self.ku(iban=FREMD_IBAN, datum=date(2027, 2, 11))
        with override_settings(MIET_AUTOBUCHUNG_MAX_ANZAHL_TAG=1):
            svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        e1, e2 = (MietAutobuchungEntscheid.objects.get(kontoumsatz=k) for k in (ku1, ku2))
        self.assertEqual((e1.ergebnis, e2.ergebnis, e2.gruende), ('wuerde_buchen', 'abgelehnt', ['limit_tag']))
        MietAutobuchungEntscheid.objects.all().delete()
        with override_settings(MIET_AUTOBUCHUNG_MAX_ANZAHL_TAG=2, MIET_AUTOBUCHUNG_MAX_SUMME_TAG=D('2399.99')):
            svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        e1, e2 = (MietAutobuchungEntscheid.objects.get(kontoumsatz=k) for k in (ku1, ku2))
        self.assertEqual((e1.ergebnis, e2.ergebnis, e2.gruende), ('wuerde_buchen', 'abgelehnt', ['limit_tag']))
        MietAutobuchungEntscheid.objects.all().delete()
        with override_settings(MIET_AUTOBUCHUNG_MAX_ANZAHL_TAG=2, MIET_AUTOBUCHUNG_MAX_SUMME_TAG=D('2400.00')):    # Grenzwert
            svc.fuehre_lauf_aus([self.objekt.pk], 'manuell')
        self.assertEqual(set(MietAutobuchungEntscheid.objects.values_list('ergebnis', flat=True)), {'wuerde_buchen'})

    def test_11_umsatz_zu_alt(self):
        self.sollstellung()
        ku = self.ku()                                                # Buchungsdatum 10.02., heute 12.02. = 2 Tage alt
        with override_settings(MIET_AUTOBUCHUNG_MAX_ALTER_TAGE=1):
            self.assert_grund(ku, 'zu_alt', exakt=True)
        with override_settings(MIET_AUTOBUCHUNG_MAX_ALTER_TAGE=2):    # Grenzwert: genau 2 Tage sind erlaubt
            self.assert_buchen(ku)

    def test_11_vor_der_scharfschaltung_importiert_ist_rueckstau(self):
        self.sollstellung()
        ku = self.ku()
        Kontoumsatz.objects.filter(pk=ku.pk).update(importiert_am=timezone.now() - timedelta(days=3))
        self.assert_grund(ku, 'vor_seit', exakt=True)

    def test_11_ohne_seit_kein_kandidat(self):
        self.sollstellung()
        ku = self.ku()
        self.objekt.miet_autobuchung_seit = None
        self.assert_grund(ku, 'vor_seit', exakt=True)

    # --- 12 Status, Storno ------------------------------------------------------------------
    def test_12_status_nicht_vorschlag(self):
        self.sollstellung()
        for status in ('ignoriert', 'verbucht', 'storniert', 'importiert', 'erkannt', 'unklar'):
            ku = self.ku(vz=f'Miete {status}')
            Kontoumsatz.objects.filter(pk=ku.pk).update(status=status)
            self.assert_grund(ku, 'status_ungeeignet', exakt=True)

    def test_12_bereits_stornierte_auto_zahlung_nie_wieder(self):
        self.sollstellung()
        ku = self.ku()
        MietAutobuchungEntscheid.objects.create(
            kontoumsatz=ku, objekt=self.objekt, modus='scharf', ergebnis='rueckgaengig', rueckgaengig_am=timezone.now(),
            gesperrt=True, zuletzt_geprueft_am=timezone.now(),
        )
        self.assert_grund(ku, 'bereits_storniert', exakt=True)

    def test_12_gesperrter_entscheid_sperrt_auch_ohne_ergebnis_rueckgaengig(self):
        self.sollstellung()
        ku = self.ku()
        MietAutobuchungEntscheid.objects.create(
            kontoumsatz=ku, objekt=self.objekt, modus='probelauf', ergebnis='abgelehnt', gesperrt=True, zuletzt_geprueft_am=timezone.now(),
        )
        self.assert_grund(ku, 'bereits_storniert', exakt=True)

    # --- Rahmen -----------------------------------------------------------------------------
    def test_ausgang_ist_kein_eingang(self):
        ku = self.ku(erkennen=False, betrag='-50.00')
        self.assert_grund(ku, 'kein_eingang')

    def test_weg_objekt_ist_kein_mietobjekt(self):
        from apps.objekte.models import Objekt
        weg = Objekt.objects.create(objektnummer='990777', objekt_typ='WEG', bezeichnung='WEG', strasse='X 1', plz='60000', ort='T',
                                    verwaltung_seit=date(2020, 1, 1))
        ku = self.ku(erkennen=False, objekt=weg)
        erg = svc.pruefe(ku, weg)
        self.assertEqual((erg.ergebnis, erg.gruende), ('abgelehnt', ['nicht_mietobjekt']))

    def test_anderes_objekt(self):
        ku = self.ku(erkennen=False)
        andere = self.neues_objekt()
        erg = svc.pruefe(ku, andere)
        self.assertEqual(erg.gruende, ['anderes_objekt'])

    def neues_objekt(self):
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        return lege_objekt('990555')


class SignalpaarMatrixTest(AutobuchungBasis):

    def test_referenz_allein_bleibt_manuell(self):
        ss = self.sollstellung()
        ku = self.ku(iban=FREMD_IBAN, vz=f'Miete {ss.opos_nr}')
        self.assertEqual(ku.erkennungs_quelle, 'miet_referenz')
        erg = self.assert_grund(ku, 'nur_referenz', exakt=True)
        self.assertIn('opos_nr', erg.signale)

    def test_iban_allein_ohne_betragssignal(self):
        self.sollstellung()
        ku = self.ku(betrag='777.00')
        self.assertEqual(ku.erkennungs_quelle, 'miet_iban')
        self.assert_grund(ku, 'kein_betragssignal')

    def test_iban_plus_betrag_wuerde_buchen(self):
        self.sollstellung()
        self.assert_buchen(self.ku())

    def test_referenz_plus_iban_ohne_betrag_bleibt_manuell(self):
        ss = self.sollstellung()
        ku = self.ku(betrag='777.00', vz=f'Miete {ss.opos_nr}')
        self.assertEqual(ku.erkennungs_quelle, 'miet_referenz')
        self.assert_grund(ku, 'kein_betragssignal')

    def test_referenz_plus_iban_plus_betrag_wuerde_buchen(self):
        ss = self.sollstellung()
        self.assert_buchen(self.ku(vz=f'Miete {ss.opos_nr}'))

    def test_vertragsnummer_allein_bleibt_manuell(self):
        self.sollstellung()
        ku = self.ku(iban=FREMD_IBAN, vz=self.mv.vertragsnummer)
        self.assert_grund(ku, 'nur_referenz', exakt=True)

    def test_mandats_iban_bei_mandat_nie_automatisch(self):
        self.sollstellung()
        SEPAMandat.objects.create(
            mandatsreferenz='MND-3', iban=MANDAT_IBAN, unterzeichnet_am=date(2026, 12, 1), aktiv=True, person=self.mieter, mietvertrag=self.mv,
        )
        ku = self.ku(iban=MANDAT_IBAN)
        erg = self.assert_grund(ku, 'sepa_mandat', exakt=True)
        self.assertIn('iban_mandat', erg.signale)

    def test_betrag_allein_ergibt_keinen_vorschlag(self):
        self.sollstellung()
        ku = self.ku(iban=FREMD_IBAN)
        self.assert_grund(ku, 'status_ungeeignet')                   # Erkennung liefert gar keinen Vorschlag (Status unklar)

    def test_veraenderte_erkennung_wird_abgelehnt(self):
        self.sollstellung()
        ku = self.ku()
        # Nach dem Import wird die Sollstellung teilweise bezahlt: das gespeicherte Betragssignal gilt nicht mehr.
        self.zahle('400.00', datum=date(2027, 2, 5))
        self.assert_grund(ku, 'veraendert', 'kein_betragssignal')

    def test_gespeichertes_konto_weicht_ab(self):
        self.sollstellung()
        ku = self.ku()
        Kontoumsatz.objects.filter(pk=ku.pk).update(erkannt_personenkonto=None)
        self.assert_grund(ku, 'veraendert')

    def test_gespeicherte_quelle_ist_keine_mieter_erkennung(self):
        self.sollstellung()
        ku = self.ku()
        Kontoumsatz.objects.filter(pk=ku.pk).update(erkennungs_quelle='bank_match_regel')
        self.assert_grund(ku, 'quelle_ungeeignet', 'veraendert')


class BetragsfaelleTest(AutobuchungBasis):

    def test_exakt_summe_der_faelligen_reste(self):
        self.sollstellung(periode=date(2027, 1, 1))
        self.sollstellung()
        erg = self.assert_buchen(self.ku(betrag='2400.00'))
        self.assertIn('betrag_summe_faellig', erg.signale)
        self.assertEqual(len(erg.plan['sollstellungen']), 2)

    def test_einzelne_aelteste_sollstellung(self):
        jan = self.sollstellung(periode=date(2027, 1, 1))
        self.sollstellung()
        erg = self.assert_buchen(self.ku())
        self.assertEqual([e['sollstellung_id'] for e in erg.plan['sollstellungen']], [str(jan.id)])

    def test_nicht_faellige_ausserhalb_des_vorlaufs_nie_automatisch(self):
        self.sollstellung()
        self.sollstellung(periode=MAERZ)
        ku = self.ku(betrag='2400.00')                                # Summe aus Feb + Maerz; Maerz liegt nach 10.02. + 7 Tage
        self.assert_grund(ku, 'vor_leistungsbeginn')

    def test_teilbezahlte_sollstellung_rest_wird_voll_ausgeglichen(self):
        self.sollstellung()
        self.zahle('400.00', datum=date(2027, 2, 3))
        erg = self.assert_buchen(self.ku(betrag='800.00'))
        self.assertEqual(erg.plan['sollstellungen'][0]['rest'], '800.00')

    def test_ueberzahlung_und_teilzahlung(self):
        self.sollstellung()
        self.assert_grund(self.ku(betrag='1201.00'), 'guthaben')
        self.assert_grund(self.ku(betrag='1199.00', vz='zwei'), 'teilzahlung')

    def test_opos_konflikt(self):
        self.sollstellung(periode=date(2027, 1, 1))
        feb = self.sollstellung()
        self.assert_grund(self.ku(vz=feb.opos_nr), 'opos_abweichend')

    def test_stornierte_sollstellung_zaehlt_nicht(self):
        ss = self.sollstellung()
        MietSollstellung.objects.filter(pk=ss.pk).update(storniert_am=timezone.now())
        self.assert_grund(self.ku(), 'guthaben')

    def test_plan_entspricht_echter_tilgung(self):
        """R6: Plan (Vorschau) und echte Tilgung (Klick-Weg) liefern dieselbe Verteilung je Sollstellung und denselben Netto-Anteil."""
        self.sollstellung(periode=date(2027, 1, 1))
        self.sollstellung()
        ku = self.ku(betrag='2400.00')
        erg = self.assert_buchen(ku)
        plan = {e['sollstellung_id']: D(e['vorgesehen']) for e in erg.plan['sollstellungen']}
        zahlung = self.zahle('2400.00', datum=DATUM)
        ist = {}
        for z in self.zuordnungen(zahlung):
            ist[str(z.sollstellung_id)] = ist.get(str(z.sollstellung_id), D('0.00')) + z.betrag
        self.assertEqual(plan, ist)
        self.assertEqual(D(erg.plan['netto_summe']), sum((z.netto_teil for z in self.zuordnungen(zahlung)), D('0.00')))
        self.assertEqual(D(erg.plan['ust_summe']), sum((z.ust_teil for z in self.zuordnungen(zahlung)), D('0.00')))


class KandidatenTest(AutobuchungBasis):

    def test_nur_vorschlaege_mit_mieter_erkennung(self):
        self.sollstellung()
        ku = self.ku()
        sonstige = self.ku(iban=FREMD_IBAN, vz='anderes')              # unklar
        self.assertEqual(set(svc.kandidaten(self.objekt)), {ku})
        self.assertNotIn(sonstige, svc.kandidaten(self.objekt))

    def test_rueckstau_vor_seit_ist_kein_kandidat(self):
        self.sollstellung()
        ku = self.ku()
        Kontoumsatz.objects.filter(pk=ku.pk).update(importiert_am=timezone.now() - timedelta(days=2))
        self.assertEqual(list(svc.kandidaten(self.objekt)), [])

    def test_altersgrenze(self):
        self.sollstellung()
        ku = self.ku()
        with override_settings(MIET_AUTOBUCHUNG_MAX_ALTER_TAGE=1):
            self.assertEqual(list(svc.kandidaten(self.objekt)), [])
        with override_settings(MIET_AUTOBUCHUNG_MAX_ALTER_TAGE=2):
            self.assertEqual(list(svc.kandidaten(self.objekt)), [ku])

    def test_ohne_seit_keine_kandidaten(self):
        self.sollstellung()
        self.ku()
        Objekt = type(self.objekt)
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_seit=None)
        self.objekt.refresh_from_db()
        self.assertEqual(list(svc.kandidaten(self.objekt)), [])

    def test_gesperrte_und_gebuchte_entscheide_sind_ausgenommen(self):
        self.sollstellung()
        ku = self.ku()
        e = MietAutobuchungEntscheid.objects.create(
            kontoumsatz=ku, objekt=self.objekt, modus='probelauf', ergebnis='abgelehnt', zuletzt_geprueft_am=timezone.now(),
        )
        self.assertEqual(list(svc.kandidaten(self.objekt)), [ku])      # abgelehnt = Neupruefung
        MietAutobuchungEntscheid.objects.filter(pk=e.pk).update(gesperrt=True)
        self.assertEqual(list(svc.kandidaten(self.objekt)), [])
        MietAutobuchungEntscheid.objects.filter(pk=e.pk).update(gesperrt=False, ergebnis='rueckgaengig', rueckgaengig_am=timezone.now())
        self.assertEqual(list(svc.kandidaten(self.objekt)), [])

    def test_anderes_objekt_ist_kein_kandidat(self):
        self.sollstellung()
        self.ku()
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        anderes = lege_objekt('990556')
        self.assertEqual(list(svc.kandidaten(anderes)), [])


class SteuerTest(AutobuchungUstBasis):
    """NIE-Regel 5 (steuerpflichtige Vertraege nur mit ``MIET_AUTOBUCHUNG_UST_AKTIV``) und Plan mit Netto/USt."""

    def test_5_steuerpflichtiger_vertrag_ust_gesperrt(self):
        self.sollstellung()
        ku = self.ku(betrag='1428.00')
        self.assertEqual(ku.erkennungs_quelle, 'miet_iban')
        vorher = self.zustand()
        self.assert_grund(ku, 'ust_gesperrt', exakt=True)
        self.assertEqual(self.zustand(), vorher)

    def test_5_mit_schalter_wuerde_buchen_plan_mit_netto_und_ust(self):
        self.sollstellung()
        ku = self.ku(betrag='1428.00')
        with override_settings(MIET_AUTOBUCHUNG_UST_AKTIV=True):
            erg = self.assert_buchen(ku)
        self.assertEqual((erg.plan['netto_summe'], erg.plan['ust_summe'], erg.plan['steuerpflichtig']), ('1200.00', '228.00', True))
        self.assertEqual({(p['ba'], p['netto'], p['ust']) for p in erg.plan['sollstellungen'][0]['positionen']},
                         {('015', '1000.00', '190.00'), ('016', '200.00', '38.00')})

    def test_5_steuerpflichtig_kein_vorlauf_fenster(self):
        """Bei steuerpflichtig entsteht die USt im Zahlungsmonat: keine vorgezogene Periode (Fenster = 0 Tage)."""
        self.sollstellung(periode=MAERZ)
        ku = self.ku(betrag='1428.00', datum=date(2027, 2, 25))
        with override_settings(MIET_AUTOBUCHUNG_UST_AKTIV=True):
            erg = self.assert_grund(ku, 'vor_leistungsbeginn', exakt=True)
        self.assertIsNotNone(erg.plan)

    def test_5_voranmeldung_verbucht_sperrt_auch_mit_schalter(self):
        self.sollstellung()
        UStVoranmeldung.objects.create(
            objekt=self.objekt, zeitraum_von=date(2027, 2, 1), zeitraum_bis=date(2027, 2, 28), zeitraum_art='monat', versteuerung='ist',
            ust_betrag=D('0.00'), zahllast=D('0.00'), vorschau_hash='x', erstellt_von=self.user,
        )
        ku = self.ku(betrag='1428.00')
        with override_settings(MIET_AUTOBUCHUNG_UST_AKTIV=True):
            self.assert_grund(ku, 'va_zeitraum_verbucht', exakt=True)

    def test_5_ust_aktiv_gilt_nicht_fuer_steuerfreie_vertraege(self):
        mv = self.neuer_vertrag(option=False)
        mv.mieter.ibans = [FREMD_IBAN]
        mv.mieter.save(update_fields=['ibans'])
        self.sollstellung(mv=mv)
        self.assert_buchen(self.ku(betrag='1200.00', iban=FREMD_IBAN))
