"""Stufe 5c-1: Feststellung, Versionierung, Storno, Flag, Unveraenderlichkeit und DB-Constraints des VorsteuerSchluessel.

Heute = 15.12.2027 (MietBasis). Keine Buchungswirkung: Buchungen/Rechnungen bleiben unberuehrt.
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import override_settings

from apps.buchhaltung.models import Buchung, VorsteuerSchluessel
from apps.buchhaltung.services import vorsteuer_schluessel_service as svc
from apps.buchhaltung.tests.miet_basis import D, lege_objekt
from apps.buchhaltung.tests.vorsteuer_schluessel_hilfen import ALT, SchluesselBasis
from apps.rechnungen.models import Rechnung

BEGRUENDUNG = 'Umsatzschlüssel laut Steuerberater'                  # >= 20 Zeichen


class _Basis(SchluesselBasis):
    """Objekt mit zwei Einheiten: eine steuerpflichtig, eine steuerfrei vermietet -> Auto-Quote 50,00 %."""

    def setUp(self):
        super().setUp()
        self.e1 = self.einheit_mit_vertrag(True)
        self.e2 = self.einheit_mit_vertrag(False)

    def fest(self, art='vorlaeufig', methode='flaeche', jahr=2027, **kw):
        return svc.stelle_schluessel_fest(self.objekt, jahr, art, methode, self.user, **kw)

    def manuell(self, quote='40', art='vorlaeufig', jahr=2027, methode='umsatz', begruendung=BEGRUENDUNG):
        return self.fest(art, methode, jahr, quote=quote, begruendung=begruendung)

    def fehler(self, *args, **kw):
        with self.assertRaises(ValidationError) as ctx:
            self.fest(*args, **kw)
        return ' '.join(ctx.exception.messages)


@override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
class FeststellungAutoTest(_Basis):

    def test_auto_vorlaeufig_rechnet_prognose_serverseitig(self):
        s = self.fest()
        self.assertEqual((s.herkunft, s.methode, s.art, s.status), ('auto', 'flaeche', 'vorlaeufig', 'aktiv'))
        self.assertEqual(s.quote, D('50.00'))
        self.assertEqual((s.flaeche_steuerpflichtig_tage, s.flaeche_gesamt_tage), (D('36500.0000'), D('73000.0000')))
        self.assertEqual(s.grundlage['berechnungsmodus'], 'prognose')
        self.assertEqual(s.grundlage['stichtag'], '2027-12-15')                      # Default: heute, aufs Jahr begrenzt
        self.assertEqual(len(s.grundlage['einheiten']), 2)
        self.assertEqual((s.festgestellt_am, s.erstellt_von, s.begruendung, s.ersetzt), (date(2027, 12, 15), self.user, '', None))
        s.refresh_from_db()
        self.assertEqual(s.quote, D('50.00'))

    def test_auto_endgueltig_rechnet_ist_tage_genau(self):
        e = self.einheit('100')
        self.vertrag(e, False, ALT, date(2026, 6, 30))
        self.vertrag(e, True, date(2026, 7, 1))
        s = self.fest('endgueltig', jahr=2026)
        self.assertEqual(s.grundlage['berechnungsmodus'], 'ist')
        # (365 + 0 + 184) / (3 * 365) = 50,13...
        self.assertEqual(s.quote, D('50.13'))

    def test_client_quote_bei_auto_wird_abgelehnt(self):
        self.assertIn('serverseitig berechnet', self.fehler(quote='99'))
        self.assertIn('serverseitig berechnet', self.fehler(quote=0))
        self.assertEqual(VorsteuerSchluessel.objects.count(), 0)

    def test_auto_mit_leerer_quote_zeichenkette_ist_wie_keine_quote(self):
        self.assertEqual(self.fest(quote='').quote, D('50.00'))

    def test_auto_hindernis_klartext(self):
        self.einheit(None)
        meldung = self.fehler()
        self.assertIn('automatische Quote kann nicht berechnet werden', meldung)
        self.assertIn('Flächenwert', meldung)
        self.assertEqual(VorsteuerSchluessel.objects.count(), 0)

    def test_auto_stichtag_wirkt_nur_auf_die_prognose(self):
        e = self.einheit('200')
        self.vertrag(e, False, ALT, date(2027, 6, 30))
        self.vertrag(e, True, date(2027, 7, 1))
        self.assertEqual(self.fest(stichtag=date(2027, 1, 1)).quote, D('25.00'))     # 100 / 400 am 01.01. (explizit)
        self.assertEqual(self.fest().quote, D('75.00'))                              # Default heute (15.12.): Option aktiv
        s = self.fest(stichtag=date(2027, 8, 1))
        self.assertEqual(s.quote, D('75.00'))                                        # (100 + 200) / 400
        self.assertEqual(s.grundlage['stichtag'], '2027-08-01')


@override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
class VersionierungTest(_Basis):

    def test_neue_feststellung_ersetzt_den_aktiven(self):
        v1 = self.fest()
        v2 = self.manuell('30')
        v1.refresh_from_db()
        self.assertEqual((v1.status, v2.status, v2.ersetzt_id), ('ersetzt', 'aktiv', v1.pk))
        self.assertEqual(svc.aktiver_schluessel(self.objekt, 2027, 'vorlaeufig'), v2)
        v3 = self.manuell('20')
        v2.refresh_from_db()
        self.assertEqual((v2.status, v3.ersetzt_id), ('ersetzt', v2.pk))
        self.assertEqual(
            list(VorsteuerSchluessel.objects.filter(status='aktiv').values_list('pk', flat=True)), [v3.pk],
        )
        self.assertEqual(VorsteuerSchluessel.objects.count(), 3)                    # Historie bleibt

    def test_andere_art_jahr_objekt_werden_nicht_ersetzt(self):
        v = self.fest()
        end = self.fest('endgueltig', jahr=2026)
        andere = self.manuell('10', jahr=2028)
        zweites = lege_objekt('990498')
        sonstige = svc.stelle_schluessel_fest(zweites, 2027, 'vorlaeufig', 'sonstig', self.user, quote='5',
                                              begruendung=BEGRUENDUNG)
        for s in (v, end, andere, sonstige):
            s.refresh_from_db()
            self.assertEqual(s.status, 'aktiv')

    def test_unique_aktiv_in_der_datenbank(self):
        v = self.fest()
        with self.assertRaises(IntegrityError), transaction.atomic():
            VorsteuerSchluessel.objects.create(
                objekt=self.objekt, jahr=2027, art='vorlaeufig', herkunft='manuell', methode='umsatz', quote=D('1'),
                begruendung=BEGRUENDUNG, festgestellt_am=date(2027, 12, 15), erstellt_von=self.user,
            )
        v.status = 'ersetzt'
        v.save(update_fields=['status'])                                              # danach ist die Stelle frei
        self.manuell('1')

    def test_aktiver_schluessel_none_ohne_feststellung(self):
        self.assertIsNone(svc.aktiver_schluessel(self.objekt, 2027))
        self.assertIsNone(svc.aktiver_schluessel(self.objekt, 2027, 'endgueltig'))


@override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
class ManuellTest(_Basis):

    def test_manuell_mit_begruendung(self):
        for methode in ('flaeche_manuell', 'umsatz', 'sonstig'):
            with self.subTest(methode):
                s = self.manuell('42.5', methode=methode, jahr=2020 + len(methode))
                self.assertEqual((s.herkunft, s.methode, s.quote, s.grundlage), ('manuell', methode, D('42.50'), {}))
                self.assertEqual((s.flaeche_steuerpflichtig_tage, s.flaeche_gesamt_tage), (None, None))
                self.assertEqual(s.begruendung, BEGRUENDUNG)

    def test_begruendung_pflicht_mindestens_20_zeichen_nach_strip(self):
        for text in ('', '   ', 'zu kurz', 'x' * 19, ' ' * 30 + 'x' * 19 + ' ' * 5):
            with self.subTest(text=text):
                self.assertIn('mindestens 20 Zeichen', self.fehler(methode='umsatz', quote='40', begruendung=text))
        self.assertEqual(self.manuell(begruendung='x' * 20).begruendung, 'x' * 20)
        self.assertEqual(VorsteuerSchluessel.objects.count(), 1)

    def test_begruendung_none_ist_fehler(self):
        self.assertIn('Begründung', self.fehler(methode='umsatz', quote='40', begruendung=None))

    def test_quote_pflicht_und_bereich(self):
        self.assertIn('die Quote erforderlich', self.fehler(methode='umsatz', begruendung=BEGRUENDUNG))
        for quote, text in (('100.01', 'zwischen 0,00 und 100,00'), (-1, 'zwischen 0,00 und 100,00'),
                            ('abc', 'Ungültige Quote'), ('NaN', 'Ungültige Quote'), (True, 'die Quote erforderlich'),
                            ('12.345', 'höchstens 2 Nachkommastellen'), ('1e30', 'zwischen 0,00 und 100,00')):
            with self.subTest(quote=quote):
                self.assertIn(text, self.fehler(methode='umsatz', quote=quote, begruendung=BEGRUENDUNG))

    def test_quote_grenzen_und_schreibweisen(self):
        for quote, erwartet in (('0', D('0.00')), ('100', D('100.00')), ('12,5', D('12.50')), (33, D('33.00')),
                                (D('7.25'), D('7.25')), (12.5, D('12.50'))):
            with self.subTest(quote=quote):
                self.assertEqual(self.manuell(quote).quote, erwartet)

    def test_methode_pruefung(self):
        self.assertIn('Ungültige Methode', self.fehler(methode='raten', quote='1', begruendung=BEGRUENDUNG))
        self.assertIn('Ungültige Methode', self.fehler(methode='', quote='1', begruendung=BEGRUENDUNG))


@override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
class VoraussetzungenTest(_Basis):

    def test_endgueltig_nur_nach_jahresende(self):
        self.assertIn('erst nach Ablauf des Jahres 2027', self.fehler('endgueltig', jahr=2027))
        self.assertIn('erst nach Ablauf', self.fehler('endgueltig', jahr=2028))
        self.assertEqual(self.fest('endgueltig', jahr=2026).art, 'endgueltig')
        # vorlaeufig fuer das laufende und ein kuenftiges Jahr ist erlaubt
        self.assertEqual(self.fest(jahr=2027).jahr, 2027)
        self.assertEqual(self.manuell(jahr=2028).jahr, 2028)

    def test_endgueltig_stichtag_ueber_heute_injizierbar(self):
        with mock.patch('apps.buchhaltung.services.miet_sollstellung_service._heute', return_value=date(2028, 1, 1)):
            self.assertEqual(self.fest('endgueltig', jahr=2027).jahr, 2027)
        with mock.patch('apps.buchhaltung.services.miet_sollstellung_service._heute', return_value=date(2027, 12, 31)):
            self.assertIn('erst nach Ablauf', self.fehler('endgueltig', jahr=2027))

    def test_jahr_plausibel(self):
        for jahr in (1999, 2101, 0):
            with self.subTest(jahr=jahr):
                self.assertIn('zwischen 2000 und 2100', self.fehler(jahr=jahr))
        for jahr in ('2027', 2027.0, True, None):
            with self.subTest(jahr=jahr):
                self.assertIn('ganze Zahl', self.fehler(jahr=jahr))

    def test_art_ungueltig(self):
        with self.assertRaises(ValidationError):
            svc.stelle_schluessel_fest(self.objekt, 2027, 'irgendwie', 'flaeche', self.user)

    def test_weg_objekt_und_objekt_ohne_steuer_abgelehnt(self):
        weg = lege_objekt('990497', typ='WEG', pflichtig=False)
        ohne = lege_objekt('990496', typ='ZH', pflichtig=False)
        sev_ohne = lege_objekt('990495', typ='SEV', pflichtig=False)
        for objekt in (weg, ohne, sev_ohne):
            with self.subTest(objekt=objekt.objektnummer), self.assertRaises(ValidationError) as ctx:
                svc.stelle_schluessel_fest(objekt, 2027, 'vorlaeufig', 'umsatz', self.user, quote='0', begruendung=BEGRUENDUNG)
            self.assertIn('Vorsteuerlogik nur bei ZH/SEV mit Umsatzsteuer', ' '.join(ctx.exception.messages))
        self.assertEqual(VorsteuerSchluessel.objects.count(), 0)

    def test_sev_mit_steuer_ist_erlaubt(self):
        sev = lege_objekt('990494', typ='SEV', pflichtig=True)
        s = svc.stelle_schluessel_fest(sev, 2027, 'vorlaeufig', 'umsatz', self.user, quote='5', begruendung=BEGRUENDUNG)
        self.assertEqual(s.objekt, sev)


class FlagTest(_Basis):

    @override_settings(VORSTEUER_ANTEILIG_AKTIV=False)
    def test_flag_aus_quote_null_ist_erlaubt(self):
        self.assertFalse(svc.anteilig_freigeschaltet())
        s = self.manuell('0')
        self.assertEqual((s.quote, s.status), (D('0.00'), 'aktiv'))
        self.assertEqual(self.manuell('0', art='endgueltig', jahr=2026).quote, D('0.00'))

    @override_settings(VORSTEUER_ANTEILIG_AKTIV=False)
    def test_flag_aus_auto_quote_null_ist_erlaubt(self):
        self.e1.mietvertraege.all().update(umsatzsteuer_option=False)               # alles steuerfrei -> 0,00
        self.assertEqual(self.fest().quote, D('0.00'))

    @override_settings(VORSTEUER_ANTEILIG_AKTIV=False)
    def test_flag_aus_quote_groesser_null_wird_abgelehnt(self):
        meldung = 'Vorsteuer-Aufteilung ist noch nicht freigeschaltet (VORSTEUER_ANTEILIG_AKTIV)'
        self.assertIn(meldung, self.fehler())                                         # auto: 50,00
        self.assertIn(meldung, self.fehler(methode='umsatz', quote='0.01', begruendung=BEGRUENDUNG))
        self.assertIn(meldung, self.fehler('endgueltig', jahr=2026))
        self.assertEqual(VorsteuerSchluessel.objects.count(), 0)

    @override_settings(VORSTEUER_ANTEILIG_AKTIV=False)
    def test_flag_aus_ablehnung_laesst_den_aktiven_schluessel_unberuehrt(self):
        alt = self.manuell('0')
        self.fehler(methode='umsatz', quote='10', begruendung=BEGRUENDUNG)
        alt.refresh_from_db()
        self.assertEqual((alt.status, VorsteuerSchluessel.objects.count()), ('aktiv', 1))

    @override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
    def test_flag_an_quote_groesser_null_ist_erlaubt(self):
        self.assertTrue(svc.anteilig_freigeschaltet())
        self.assertEqual(self.fest().quote, D('50.00'))
        self.assertEqual(self.manuell('100').quote, D('100.00'))

    def test_flag_default_ist_aus(self):
        from django.conf import settings
        self.assertFalse(getattr(settings, 'VORSTEUER_ANTEILIG_AKTIV'))

    def test_flag_aus_vorschau_und_berechnung_bleiben_erlaubt(self):
        with override_settings(VORSTEUER_ANTEILIG_AKTIV=False):
            self.assertEqual(svc.berechne_flaechenquote(self.objekt, 2027, 'prognose').quote, D('50.00'))
            self.assertEqual(svc.vorschlag_vorlaeufige_quote(self.objekt, 2027).vorschlag, D('50.00'))


@override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
class StornoTest(_Basis):

    def test_storno_aktiv(self):
        s = self.manuell()
        svc.storniere_schluessel(s, '  Quote war falsch erfasst  ', self.user)
        s.refresh_from_db()
        self.assertEqual((s.status, s.storno_grund, s.storniert_von), ('storniert', 'Quote war falsch erfasst', self.user))
        self.assertIsNotNone(s.storniert_am)
        self.assertIsNone(svc.aktiver_schluessel(self.objekt, 2027))

    def test_grund_ist_pflicht(self):
        s = self.manuell()
        for grund in ('', '   ', None):
            with self.subTest(grund=grund), self.assertRaises(ValidationError):
                svc.storniere_schluessel(s, grund, self.user)
        s.refresh_from_db()
        self.assertEqual(s.status, 'aktiv')

    def test_nur_aktive_werden_storniert(self):
        v1 = self.manuell('10')
        v2 = self.manuell('20')
        with self.assertRaises(svc.VorsteuerSchluesselKonflikt) as ctx:                # v1 ist 'ersetzt'
            svc.storniere_schluessel(v1, 'Grund', self.user)
        self.assertIn('nicht aktiv', ' '.join(ctx.exception.messages))
        svc.storniere_schluessel(v2, 'Grund', self.user)
        with self.assertRaises(svc.VorsteuerSchluesselKonflikt):                      # v2 ist jetzt 'storniert'
            svc.storniere_schluessel(v2, 'nochmal', self.user)

    def test_veraltete_instanz_wird_gegen_den_db_stand_geprueft(self):
        s = self.manuell()
        veraltet = VorsteuerSchluessel.objects.get(pk=s.pk)
        svc.storniere_schluessel(s, 'Grund', self.user)
        with self.assertRaises(svc.VorsteuerSchluesselKonflikt):
            svc.storniere_schluessel(veraltet, 'Grund', self.user)

    def test_vorgaenger_wird_nicht_reaktiviert_und_neu_feststellen_geht(self):
        v1 = self.manuell('10')
        v2 = self.manuell('20')
        svc.storniere_schluessel(v2, 'Grund', self.user)
        v1.refresh_from_db()
        self.assertEqual(v1.status, 'ersetzt')
        self.assertIsNone(svc.aktiver_schluessel(self.objekt, 2027))
        v3 = self.manuell('30')
        self.assertEqual((v3.status, v3.ersetzt), ('aktiv', None))                    # kein aktiver Vorgaenger

    def test_hook_keine_rechnung_verweist_wird_aufgerufen_und_kann_sperren(self):
        s = self.manuell()
        self.assertIsNone(svc._pruefe_keine_rechnung_verweist(s))                     # 5c-1: prueft nichts
        with mock.patch.object(svc, '_pruefe_keine_rechnung_verweist',
                               side_effect=ValidationError('Rechnung verweist')) as hook:
            with self.assertRaises(ValidationError):
                svc.storniere_schluessel(s, 'Grund', self.user)
        hook.assert_called_once()
        s.refresh_from_db()
        self.assertEqual(s.status, 'aktiv')


@override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
class UnveraenderlichTest(_Basis):

    def test_save_mit_geaenderten_inhalten_wird_abgelehnt(self):
        s = self.fest()
        aenderungen = {
            'quote': D('99.00'), 'methode': 'umsatz', 'herkunft': 'manuell', 'art': 'endgueltig', 'jahr': 2026,
            'grundlage': {'x': 1}, 'begruendung': 'nachtraeglich geaendert', 'objekt': lege_objekt('990493'),
            'flaeche_gesamt_tage': D('1.0000'), 'festgestellt_am': date(2020, 1, 1),
        }
        for feld, wert in aenderungen.items():
            with self.subTest(feld=feld):
                s = VorsteuerSchluessel.objects.get(pk=s.pk)
                setattr(s, feld, wert)
                with self.assertRaises(ValidationError):
                    s.save()
                with self.assertRaises(ValidationError):
                    s.save(update_fields=[feld])
        s.refresh_from_db()
        self.assertEqual((s.quote, s.methode, s.jahr), (D('50.00'), 'flaeche', 2027))

    def test_save_ohne_aenderung_und_statuswechsel_sind_erlaubt(self):
        s = self.fest()
        s.save()                                                                      # unveraendert
        s.status = 'ersetzt'
        s.save(update_fields=['status'])
        s.refresh_from_db()
        self.assertEqual(s.status, 'ersetzt')

    def test_terminaler_status_kann_nicht_zurueckgesetzt_werden(self):
        s = self.fest()
        self.manuell('10')                                                            # s -> ersetzt
        s.refresh_from_db()
        s.status = 'aktiv'
        with self.assertRaises(ValidationError):
            s.save()
        t = self.manuell('20')
        svc.storniere_schluessel(t, 'Grund', self.user)
        t.refresh_from_db()
        t.status = 'aktiv'
        with self.assertRaises(ValidationError):
            t.save()

    def test_queryset_update_auf_inhalte_wird_abgelehnt(self):
        s = self.fest()
        for kw in ({'quote': D('1')}, {'methode': 'umsatz'}, {'herkunft': 'manuell'}, {'grundlage': {}}, {'art': 'endgueltig'},
                   {'jahr': 2026}, {'objekt': lege_objekt('990492')}, {'begruendung': 'x'}, {'status': 'aktiv'},
                   {'ersetzt': None}):
            with self.subTest(kw=list(kw)), self.assertRaises(ValidationError):
                VorsteuerSchluessel.objects.filter(pk=s.pk).update(**kw)
        s.refresh_from_db()
        self.assertEqual((s.quote, s.status), (D('50.00'), 'aktiv'))

    def test_queryset_update_status_ersetzt_ist_erlaubt(self):
        s = self.fest()
        VorsteuerSchluessel.objects.filter(pk=s.pk).update(status='ersetzt')
        s.refresh_from_db()
        self.assertEqual(s.status, 'ersetzt')

    def test_bulk_update_auf_inhalte_wird_abgelehnt(self):
        s = self.fest()
        s.quote = D('1.00')
        with self.assertRaises(ValidationError):
            VorsteuerSchluessel.objects.bulk_update([s], ['quote'])
        s.refresh_from_db()
        self.assertEqual(s.quote, D('50.00'))


class ConstraintTest(_Basis):
    """Die Datenbank-Bedingungen gelten auch ohne Service (direktes ORM)."""

    def neu(self, **kw):
        werte = dict(
            objekt=self.objekt, jahr=2027, art='vorlaeufig', herkunft='manuell', methode='umsatz', quote=D('10'),
            begruendung=BEGRUENDUNG, status='aktiv', festgestellt_am=date(2027, 12, 15), erstellt_von=self.user,
        )
        werte.update(kw)
        return VorsteuerSchluessel.objects.create(**werte)

    def verletzt(self, name, **kw):
        with self.assertRaises(IntegrityError) as ctx, transaction.atomic():
            self.neu(**kw)
        self.assertIn(name, str(ctx.exception))

    def test_gueltiger_datensatz_geht(self):
        self.assertEqual(self.neu().quote, D('10.00'))

    def test_quote_bereich(self):
        self.verletzt('ck_vstschl_quote_bereich', quote=D('100.01'))
        self.verletzt('ck_vstschl_quote_bereich', quote=D('-0.01'))
        self.assertEqual(self.neu(quote=D('0')).quote, D('0'))
        self.assertEqual(self.neu(quote=D('100'), jahr=2028).quote, D('100'))

    def test_werte_gueltig(self):
        self.verletzt('ck_vstschl_art_gueltig', art='egal')
        self.verletzt('ck_vstschl_herkunft_gueltig', herkunft='egal')
        self.verletzt('ck_vstschl_methode_gueltig', methode='egal')
        self.verletzt('ck_vstschl_status_gueltig', status='egal')

    def test_begruendung_bei_manuell(self):
        self.verletzt('ck_vstschl_begruendung_bei_manuell', begruendung='')
        auto = self.neu(herkunft='auto', methode='flaeche', begruendung='')
        self.assertEqual(auto.begruendung, '')

    def test_auto_nur_mit_methode_flaeche(self):
        self.verletzt('ck_vstschl_auto_methode', herkunft='auto', methode='umsatz', begruendung='')
        self.verletzt('ck_vstschl_auto_methode', herkunft='auto', methode='flaeche_manuell', begruendung='x')

    def test_unique_aktiv_je_objekt_jahr_art(self):
        self.neu()
        self.verletzt('uq_vstschl_aktiv')
        self.neu(art='endgueltig')                                                    # andere Art
        self.neu(jahr=2028)                                                           # anderes Jahr
        self.neu(status='ersetzt')                                                    # nicht aktiv: mehrfach moeglich
        self.neu(status='storniert')

    def test_objekt_ist_geschuetzt(self):
        from django.db.models import ProtectedError
        self.neu()
        with self.assertRaises(ProtectedError):
            self.objekt.delete()


@override_settings(VORSTEUER_ANTEILIG_AKTIV=True)
class KeineBuchungswirkungTest(_Basis):

    def test_feststellung_und_storno_aendern_keine_buchungen_oder_rechnungen(self):
        vorher = (Buchung.objects.count(), Rechnung.objects.count())
        s = self.fest()
        self.fest('endgueltig', jahr=2026)
        t = self.manuell('30')
        svc.storniere_schluessel(t, 'Grund', self.user)
        self.assertEqual((Buchung.objects.count(), Rechnung.objects.count()), vorher)
        self.assertEqual(s.status, 'aktiv')
