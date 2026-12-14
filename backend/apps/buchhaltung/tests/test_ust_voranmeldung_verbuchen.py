"""Stufe 5a-2a: USt-Voranmeldung VERBUCHEN, STORNO, BERICHTIGUNG (finanzwirksam) — Service.

Zahlenbasis (Spec § 7): Gewerbemiete 1000 + 200 netto, 19 % -> USt 228, Bemessungsgrundlage 1200. Alle Laeufe an
echten Service-Laeufen (Sollstellung, Zahlung, Storno); handgebaute Buchungen nur fuer Fehlerfaelle.
"""
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.buchhaltung.models import Buchung, Buchungsart, UStVoranmeldung
from apps.buchhaltung.services import ust_voranmeldung_verbuchen_service as svc
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.services.ust_voranmeldung_service import werte_aus
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import (
    UStVoranmeldungKonflikt, offener_betrag,
)
from apps.buchhaltung.tests.miet_basis import D, SERVICE, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_zahlung_hilfen import FEB, MAERZ, Z1
from apps.buchhaltung.tests.ust_va_hilfen import (
    FEB_BIS, FEB_VON, MAR_BIS, MAR_VON, Q1_BIS, Q1_VON, VaBasis, VaIstBasis,
)
from apps.konten.models import Konto


class VerbuchenTest(VaBasis):

    # --- Spec-Beispiel ---------------------------------------------------------------------------
    def test_spec_beispiel_buchungssatz_1776_an_1780_228(self):
        self.sollstellung(FEB)
        vor = self.aus_zeilen()
        va = self.verbuche()
        buchungen = self.verrechnungsbuchungen(va)
        self.assertEqual(len(buchungen), 1)
        b = buchungen[0]
        self.assertEqual((b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag), ('1776', '1780', D('228.00')))
        self.assertEqual((b.buchungsdatum, b.buchungsart.nr, b.buchungsart.kuerzel), (FEB_BIS, '045', 'UST-VA'))
        self.assertEqual((b.status, b.steuer_kz, b.ust_satz, b.ust_voranmeldung_id), ('festgeschrieben', '', None, va.id))
        self.assertEqual((b.objekt_id, b.wirtschaftsjahr_id, b.erstellt_von_id), (self.objekt.id, self.wj.id, self.user.id))
        self.assertIsNone(b.storno_von_id)
        # 1776: Bewegung des Zeitraums danach saldo 0; Verrechnungskonto traegt die Verbindlichkeit
        self.assertEqual(self.konto_saldo('1776'), D('0.00'))
        self.assertEqual(self.konto_saldo('1780'), D('228.00'))
        # Auswertung des Zeitraums unveraendert (Verrechnungsbuchungen herausgefiltert, keine Gegenlaeufigkeit)
        self.assertEqual(self.aus_zeilen(), vor)
        # Kopf
        self.assertEqual((va.status, va.zeitraum_art, va.versteuerung, va.berichtigung), ('verbucht', 'monat', 'soll', False))
        self.assertEqual((va.ust_betrag, va.vorsteuer_betrag, va.zahllast), (D('228.00'), D('0.00'), D('228.00')))
        self.assertEqual((va.zeitraum_von, va.zeitraum_bis), (FEB_VON, FEB_BIS))
        self.assertIsNone(va.ersetzt_id)
        self.assertEqual(offener_betrag(va), D('228.00'))

    def aus_zeilen(self, von=FEB_VON, bis=FEB_BIS):
        a = werte_aus([self.objekt], von, bis)
        return [(z.kz, z.art, z.ust_satz, z.bemessungsgrundlage_exakt, z.steuer) for z in a.zeilen]

    def test_snapshot_kennzahlen_json_mit_abstimmungen(self):
        self.sollstellung(FEB)
        va = self.verbuche()
        va.refresh_from_db()
        kz81 = [z for z in va.kennzahlen['zeilen'] if z['kz'] == '81'][0]
        self.assertEqual((kz81['bemessungsgrundlage_exakt'], kz81['steuer']), ('1200.00', '228.00'))
        self.assertEqual({a['nummer'] for a in va.kennzahlen['abstimmungen']}, {1, 2, 3, 4, 5, 7})
        self.assertEqual(va.kennzahlen['von'], '2027-02-01')
        self.assertEqual(len(va.vorschau_hash), 64)

    def test_neuberechnung_nach_verbuchen_unveraendert_und_hash_stabil(self):
        self.sollstellung(FEB)
        h1 = self.vorschau().vorschau_hash
        self.assertEqual(self.vorschau().vorschau_hash, h1)            # unveraendertes Neuberechnen
        va = self.verbuche(hash_=h1)
        self.assertEqual(va.vorschau_hash, h1)
        self.assertEqual(self.vorschau().vorschau_hash, h1)            # Verrechnungsbuchungen zaehlen nicht in den Hash
        a = werte_aus([self.objekt], FEB_VON, FEB_BIS)
        self.assertEqual({x.status for x in a.abstimmungen if x.nummer <= 5}, {'ok'})
        ab6 = [x for x in a.abstimmungen if x.nummer == 6]
        self.assertEqual([x.status for x in ab6], ['ok'])
        self.assertEqual(a.nachmeldungen, ())

    # --- Konflikte (409) ---------------------------------------------------------------------------
    def test_zweites_verbuchen_ist_konflikt(self):
        self.sollstellung(FEB)
        self.verbuche()
        with self.assertRaises(UStVoranmeldungKonflikt):
            self.verbuche()
        self.assertEqual(self.anzahl_va(), 1)
        self.assertEqual(Buchung.objects.filter(ust_voranmeldung__isnull=False).count(), 1)

    def test_ueberschneidung_monat_dann_quartal_ist_konflikt(self):
        self.sollstellung(FEB)
        self.verbuche()
        with self.assertRaises(UStVoranmeldungKonflikt) as ctx:
            self.verbuche(Q1_VON, Q1_BIS)
        self.assertIn('überschneidet', ' '.join(ctx.exception.messages))
        self.assertEqual(self.anzahl_va(), 1)
        self.verbuche(MAR_VON, MAR_BIS)                       # anderer Monat im selben Quartal: keine Ueberschneidung
        self.assertEqual(self.anzahl_va(), 2)

    def test_ueberschneidung_quartal_dann_monat_ist_konflikt(self):
        self.sollstellung(FEB)
        self.verbuche(Q1_VON, Q1_BIS)
        for von, bis in ((FEB_VON, FEB_BIS), (MAR_VON, MAR_BIS), (date(2027, 1, 1), date(2027, 1, 31))):
            with self.subTest(von=von), self.assertRaises(UStVoranmeldungKonflikt):
                self.verbuche(von, bis)
        self.assertEqual(self.anzahl_va(), 1)
        self.verbuche(date(2027, 4, 1), date(2027, 4, 30))     # Folgemonat ausserhalb des Quartals geht

    def test_veralteter_hash_ist_konflikt_und_neuer_hash_geht(self):
        self.sollstellung(FEB)
        alt = self.vorschau().vorschau_hash
        self.sollstellung(FEB, mv=self.neuer_vertrag())
        with self.assertRaises(UStVoranmeldungKonflikt) as ctx:
            self.verbuche(hash_=alt)
        self.assertIn('veraltet', ' '.join(ctx.exception.messages))
        self.assertEqual(self.anzahl_va(), 0)
        neu = self.vorschau().vorschau_hash
        self.assertNotEqual(alt, neu)
        va = self.verbuche(hash_=neu)
        self.assertEqual(va.ust_betrag, D('456.00'))

    def test_leerer_oder_falscher_hash_ist_konflikt(self):
        self.sollstellung(FEB)
        for h in ('', 'abc', None):
            with self.subTest(h=h), self.assertRaises(UStVoranmeldungKonflikt):
                svc.verbuche_voranmeldung(self.objekt, FEB_VON, FEB_BIS, h, self.user)
        self.assertEqual(self.anzahl_va(), 0)

    def test_hash_aendert_sich_bei_jeder_relevanten_aenderung(self):
        self.sollstellung(FEB)
        h0 = self.vorschau().vorschau_hash
        b = Buchung.objects.filter(haben_konto__kontonummer='1776').first()
        Buchung.objects.filter(pk=b.pk).update(betrag=b.betrag + D('0.01'))
        h1 = self.vorschau().vorschau_hash
        Buchung.objects.filter(pk=b.pk).update(betrag=b.betrag, steuer_kz='')
        h2 = self.vorschau().vorschau_hash
        Buchung.objects.filter(pk=b.pk).update(steuer_kz='ust_pflichtig', buchungsdatum=date(2027, 2, 2))
        h3 = self.vorschau().vorschau_hash
        Buchung.objects.filter(pk=b.pk).update(buchungsdatum=b.buchungsdatum)
        h4 = self.vorschau().vorschau_hash
        self.assertEqual(len({h0, h1, h2, h3}), 4)
        self.assertEqual(h4, h0)

    # --- Voraussetzungen (400) --------------------------------------------------------------------------
    def test_wj_geschlossen_400_keine_teilbuchung(self):
        self.sollstellung(FEB)
        h = self.vorschau().vorschau_hash
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        with self.assertRaises(ValidationError) as ctx:
            self.verbuche(hash_=h)
        self.assertNotIsInstance(ctx.exception, UStVoranmeldungKonflikt)
        self.assertIn('abgeschlossen', ' '.join(ctx.exception.messages))
        self.assertEqual((self.anzahl_va(), Buchung.objects.filter(ust_voranmeldung__isnull=False).count()), (0, 0))

    def test_wj_fehlt_400(self):
        jan26 = (date(2026, 1, 1), date(2026, 1, 31))              # fuer 2026 gibt es kein Wirtschaftsjahr
        with self.assertRaises(ValidationError) as ctx:
            self.verbuche(*jan26)
        self.assertIn('kein Wirtschaftsjahr 2026', ' '.join(ctx.exception.messages))
        self.assertEqual(self.anzahl_va(), 0)

    def test_konto_1780_fehlt_400_keine_teilbuchung(self):
        self.sollstellung(FEB)
        h = self.vorschau().vorschau_hash
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1780').delete()
        with self.assertRaises(ValidationError) as ctx:
            self.verbuche(hash_=h)
        self.assertIn('1780', ' '.join(ctx.exception.messages))
        self.assertEqual((self.anzahl_va(), Buchung.objects.filter(ust_voranmeldung__isnull=False).count()), (0, 0))

    def test_konto_1776_fehlt_400(self):
        wj26 = lege_wj(self.objekt, jahr=2026, mit_ust=False)
        Konto.objects.create(wirtschaftsjahr=wj26, kontonummer='1780', kontoname='Verrechnung Finanzamt USt')
        with self.assertRaises(ValidationError) as ctx:
            self.verbuche(date(2026, 1, 1), date(2026, 1, 31))
        self.assertIn('1776', ' '.join(ctx.exception.messages))
        self.assertEqual(self.anzahl_va(), 0)

    def test_konten_strikt_im_wj_des_buchungsdatums(self):
        """Konten eines anderen Wirtschaftsjahres genuegen nicht (Quartal Q1 2027 braucht WJ 2027)."""
        self.sollstellung(FEB)
        wj26 = lege_wj(self.objekt, jahr=2026)
        Konto.objects.create(wirtschaftsjahr=wj26, kontonummer='1780', kontoname='Verrechnung Finanzamt USt')
        h = self.vorschau().vorschau_hash
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1780').delete()
        with self.assertRaises(ValidationError):
            self.verbuche(hash_=h)

    def test_buchungsart_045_fehlt_400_atomar(self):
        self.sollstellung(FEB)
        h = self.vorschau().vorschau_hash
        Buchungsart.objects.filter(nr='045').delete()
        with self.assertRaises(ValidationError):
            self.verbuche(hash_=h)
        self.assertEqual(self.anzahl_va(), 0)

    def test_fehler_beim_buchen_rollt_die_voranmeldung_zurueck(self):
        self.sollstellung(FEB)
        h = self.vorschau().vorschau_hash
        with mock.patch.object(svc, '_buche_verrechnung', side_effect=ValidationError('Testfehler')):
            with self.assertRaises(ValidationError):
                self.verbuche(hash_=h)
        self.assertEqual((self.anzahl_va(), Buchung.objects.filter(ust_voranmeldung__isnull=False).count()), (0, 0))

    def test_weg_objekt_400(self):
        weg = lege_objekt('990402', typ='WEG', pflichtig=False)
        with self.assertRaises(ValidationError) as ctx:
            svc.vorschau(weg, FEB_VON, FEB_BIS)
        self.assertIn('WEG', ' '.join(ctx.exception.messages))
        with self.assertRaises(ValidationError):
            svc.verbuche_voranmeldung(weg, FEB_VON, FEB_BIS, 'x', self.user)
        self.assertEqual(self.anzahl_va(), 0)

    def test_objekt_ohne_umsatzsteuer_400(self):
        self.sollstellung(FEB)
        h = self.vorschau().vorschau_hash
        self.objekt.umsatzsteuer_pflichtig = False
        self.objekt.save(update_fields=['umsatzsteuer_pflichtig'])
        with self.assertRaises(ValidationError) as ctx:
            self.verbuche(hash_=h)
        self.assertIn('nicht umsatzsteuerpflichtig', ' '.join(ctx.exception.messages))
        self.assertEqual(self.anzahl_va(), 0)

    def test_zeitraum_noch_nicht_abgelaufen_400(self):
        dez_von, dez_bis = date(2027, 12, 1), date(2027, 12, 31)        # heute = 15.12.2027
        v = self.vorschau(dez_von, dez_bis)
        self.assertFalse(v.verbuchbar)
        with self.assertRaises(ValidationError) as ctx:
            self.verbuche(dez_von, dez_bis, hash_=v.vorschau_hash)
        self.assertIn('noch nicht abgelaufen', ' '.join(ctx.exception.messages))
        # Vorabend: bis == heute - 1 ist erlaubt
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 3, 1)):
            self.assertTrue(self.vorschau(FEB_VON, FEB_BIS).verbuchbar)
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 2, 28)):
            self.assertFalse(self.vorschau(FEB_VON, FEB_BIS).verbuchbar)

    def test_ungueltiger_zeitraum_400(self):
        with self.assertRaises(ValidationError):
            self.verbuche(date(2027, 2, 2), FEB_BIS, hash_='x')

    # --- Abstimmungen: nur 2, 5 und 7a sperren (7a: test_ust_voranmeldung_vorsteuer) -------------------------------------------------------------------
    def fremd(self, soll, haben, betrag, datum=date(2027, 2, 12), **kw):
        return Buchung.objects.create(
            objekt=self.objekt, buchungsart=self.ba('098'), betrag=D(betrag), soll_konto=self.konto(soll),
            haben_konto=self.konto(haben), buchungsdatum=datum, wirtschaftsjahr=self.wj,
            status=kw.pop('status', 'festgeschrieben'), erstellt_von=self.user, **kw,
        )

    def test_abstimmung_2_1776_ohne_schluessel_sperrt(self):
        self.sollstellung(FEB)
        self.fremd('18000', '1776', '50.00')
        v = self.vorschau()
        self.assertFalse(v.verbuchbar)
        self.assertTrue(any('Abstimmung 2' in h for h in v.hindernisse))
        with self.assertRaises(ValidationError) as ctx:
            self.verbuche(hash_=v.vorschau_hash)
        self.assertNotIsInstance(ctx.exception, UStVoranmeldungKonflikt)
        self.assertEqual(self.anzahl_va(), 0)

    def test_abstimmung_5_entwurf_auf_1776_sperrt(self):
        self.sollstellung(FEB)
        self.fremd('18000', '1776', '50.00', status='entwurf', steuer_kz='ust_pflichtig', ust_satz=D('19.00'))
        v = self.vorschau()
        self.assertTrue(any('Abstimmung 5' in h for h in v.hindernisse))
        with self.assertRaises(ValidationError):
            self.verbuche(hash_=v.vorschau_hash)
        self.assertEqual(self.anzahl_va(), 0)

    def test_abstimmung_4a_fehler_sperrt_nicht(self):
        ss = self.sollstellung(FEB)
        pos = ss.positionen.first()
        type(pos).objects.filter(pk=pos.pk).update(ust_betrag=pos.ust_betrag + D('1.00'), brutto=pos.brutto + D('1.00'))
        a = werte_aus([self.objekt], FEB_VON, FEB_BIS)
        self.assertEqual([x.status for x in a.abstimmungen if x.nummer == 4][0], 'fehler')
        v = self.vorschau()
        self.assertTrue(v.verbuchbar, v.hindernisse)
        va = self.verbuche(hash_=v.vorschau_hash)
        self.assertEqual(va.ust_betrag, D('228.00'))          # verrechnet wird nach den GEBUCHTEN Werten

    def test_abstimmung_1_fehler_und_warnungen_sperren_nicht(self):
        self.sollstellung(FEB)
        Buchung.objects.filter(haben_konto__kontonummer='1776').update(betrag=D('300.00'))
        a = werte_aus([self.objekt], FEB_VON, FEB_BIS)
        self.assertEqual([x.status for x in a.abstimmungen if x.nummer == 1][0], 'fehler')
        va = self.verbuche()
        self.assertEqual(va.ust_betrag, D('600.00'))          # beide USt-Buchungen (Miete, NK) auf 300 gesetzt

    # --- Sonderfaelle ---------------------------------------------------------------------------------------
    def test_negative_ust_erstattung_tauscht_die_beine(self):
        ss = self.sollstellung(date(2027, 1, 1))
        with mock.patch(f'{SERVICE}._heute', return_value=date(2027, 2, 10)):
            storniere_miet_sollstellung(ss, self.user, 'Test')            # Gegenbuchung 10.02.2027
        v = self.vorschau()
        self.assertEqual(v.ust_betrag, D('-228.00'))
        va = self.verbuche(hash_=v.vorschau_hash)
        b = self.verrechnungsbuchungen(va)[0]
        self.assertEqual((b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag), ('1780', '1776', D('228.00')))
        self.assertEqual((va.ust_betrag, va.zahllast), (D('-228.00'), D('-228.00')))
        self.assertEqual(offener_betrag(va), D('-228.00'))
        self.assertEqual(self.konto_saldo('1780'), D('-228.00'))

    def test_ust_null_keine_buchung_voranmeldung_trotzdem_moeglich(self):
        """Dokumentiertes Verhalten: Nullmeldung — VA wird angelegt (Zeitraum abgeschlossen), es wird nichts gebucht."""
        va = self.verbuche(date(2027, 4, 1), date(2027, 4, 30))
        self.assertEqual((va.ust_betrag, va.zahllast, va.status), (D('0.00'), D('0.00'), 'verbucht'))
        self.assertEqual(self.verrechnungsbuchungen(va), [])
        self.assertEqual(offener_betrag(va), D('0.00'))

    def test_quartal_verbuchen_datum_quartalsende(self):
        self.sollstellung(FEB)
        self.sollstellung(MAERZ)
        va = self.verbuche(Q1_VON, Q1_BIS)
        b = self.verrechnungsbuchungen(va)[0]
        self.assertEqual((va.zeitraum_art, va.ust_betrag, b.betrag, b.buchungsdatum), ('quartal', D('456.00'), D('456.00'), Q1_BIS))
        self.assertIn('Q1/2027', b.buchungstext)

    def test_vorsteuer_generisch_zweite_buchung_1780_an_1576(self):
        """VSt_P ist bis 5b immer 0; der Code ist generisch: Kz 66 > 0 -> Soll 1780 / Haben 1576."""
        self.sollstellung(FEB)
        with mock.patch.object(svc, '_vorsteuer_betrag', return_value=D('10.00')):
            va = self.verbuche()
        b = self.verrechnungsbuchungen(va)
        self.assertEqual(len(b), 2)
        self.assertEqual([(x.soll_konto.kontonummer, x.haben_konto.kontonummer, x.betrag) for x in b],
                         [('1776', '1780', D('228.00')), ('1780', '1576', D('10.00'))])
        self.assertEqual((va.ust_betrag, va.vorsteuer_betrag, va.zahllast), (D('228.00'), D('10.00'), D('218.00')))
        self.assertEqual(self.konto_saldo('1780'), D('218.00'))

    def test_vorsteuer_generisch_konto_1576_fehlt_400(self):
        self.sollstellung(FEB)
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1576').delete()
        with mock.patch.object(svc, '_vorsteuer_betrag', return_value=D('10.00')):
            with self.assertRaises(ValidationError) as ctx:
                self.verbuche()
        self.assertIn('1576', ' '.join(ctx.exception.messages))
        self.assertEqual(self.anzahl_va(), 0)

    def test_ohne_1576_konto_bei_null_vorsteuer_kein_fehler(self):
        """Dokumentiert: 1576 wird nur verlangt, wenn Vorsteuer verrechnet wird."""
        self.sollstellung(FEB)
        Konto.objects.filter(wirtschaftsjahr=self.wj, kontonummer='1576').delete()
        self.assertEqual(self.verbuche().zahllast, D('228.00'))

    def test_vorschau_liefert_hinweis_bei_stornierter_voranmeldung(self):
        self.sollstellung(FEB)
        va = self.verbuche()
        self.storniere(va)
        self.assertTrue(any('Berichtigung' in h for h in self.vorschau().hinweise))

    def test_vorschau_dict_und_hindernisse_bei_aktiver_voranmeldung(self):
        self.sollstellung(FEB)
        self.verbuche()
        v = self.vorschau()
        self.assertFalse(v.verbuchbar)
        self.assertTrue(any('bereits eine Voranmeldung verbucht' in h for h in v.hindernisse))
        d = v.als_dict()
        self.assertEqual((d['ust_betrag'], d['zahllast'], d['verbuchbar']), (D('228.00'), D('228.00'), False))

    def test_db_constraint_eine_aktive_voranmeldung_je_objekt_und_von(self):
        self.sollstellung(FEB)
        va = self.verbuche()
        with self.assertRaises(IntegrityError), transaction.atomic():
            UStVoranmeldung.objects.create(
                objekt=self.objekt, zeitraum_von=FEB_VON, zeitraum_bis=FEB_BIS, zeitraum_art='monat',
                ust_betrag=D('1'), vorsteuer_betrag=D('0'), zahllast=D('1'), vorschau_hash='x', erstellt_von=self.user,
            )
        self.assertEqual(self.anzahl_va(), 1)
        self.assertTrue(va)

    def test_db_constraints_zahllast_und_zeitraum(self):
        for felder in (
            dict(zeitraum_von=FEB_VON, zeitraum_bis=FEB_BIS, ust_betrag=D('5'), vorsteuer_betrag=D('0'), zahllast=D('6')),
            dict(zeitraum_von=FEB_BIS, zeitraum_bis=FEB_VON, ust_betrag=D('5'), vorsteuer_betrag=D('0'), zahllast=D('5')),
            dict(zeitraum_von=MAR_VON, zeitraum_bis=MAR_BIS, ust_betrag=D('5'), vorsteuer_betrag=D('0'), zahllast=D('5'),
                 status='storniert'),                       # storniert ohne Grund/Zeitpunkt
            dict(zeitraum_von=MAR_VON, zeitraum_bis=MAR_BIS, ust_betrag=D('5'), vorsteuer_betrag=D('0'), zahllast=D('5'),
                 berichtigung=True),                        # Berichtigung ohne ersetzte VA
        ):
            with self.subTest(felder=felder), self.assertRaises(IntegrityError), transaction.atomic():
                UStVoranmeldung.objects.create(
                    objekt=self.objekt, zeitraum_art='monat', vorschau_hash='x', erstellt_von=self.user, **felder,
                )

    def test_nur_nutzeraktion_kein_celery_task(self):
        wurzel = Path(__file__).resolve().parents[2]
        for datei in wurzel.rglob('tasks.py'):
            self.assertNotIn('ust_voranmeldung_verbuchen', datei.read_text(encoding='utf-8'), datei)
        for datei in wurzel.rglob('*.py'):
            if '/tests/' in str(datei) or datei.name == 'ust_voranmeldung_verbuchen_service.py':
                continue
            text = datei.read_text(encoding='utf-8')
            if re.search(r'@(shared_task|app\.task)', text):
                self.assertNotIn('verbuche_voranmeldung', text, datei)


class VerbuchenIstTest(VaIstBasis):

    def test_ist_methode_ust_nach_zahlung(self):
        self.sollstellung(FEB)
        self.assertEqual(self.vorschau().ust_betrag, D('0.00'))
        self.zahle('1428.00', Z1)
        v = self.vorschau()
        self.assertEqual(v.ust_betrag, D('228.00'))
        va = self.verbuche(hash_=v.vorschau_hash)
        b = self.verrechnungsbuchungen(va)[0]
        self.assertEqual((va.versteuerung, b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag),
                         ('ist', '1776', '1780', D('228.00')))
        self.assertEqual(self.konto_saldo('1776'), D('0.00'))
        # Auswertung danach unveraendert
        self.assertEqual(self.vorschau().ust_betrag, D('228.00'))

    def test_abstimmung_4b_fehler_sperrt_nicht(self):
        from apps.buchhaltung.models import MietZahlungZuordnung
        self.sollstellung(FEB)
        z = self.zahle('1428.00', Z1)
        zu = self.zuordnungen(z)[0]
        MietZahlungZuordnung.objects.filter(pk=zu.pk).update(
            ust_teil=zu.ust_teil + D('1.00'), netto_teil=zu.netto_teil - D('1.00'),
        )
        a = werte_aus([self.objekt], FEB_VON, FEB_BIS)
        self.assertEqual([x.status for x in a.abstimmungen if x.nummer == 4], ['ok', 'fehler'])
        self.assertTrue(self.vorschau().verbuchbar)
        self.assertEqual(self.verbuche().ust_betrag, D('228.00'))

    def test_teilzahlungen_ueber_zwei_monate_je_zeitraum_eine_voranmeldung(self):
        self.sollstellung(FEB)
        z1 = self.zahle('500.00', Z1)
        z2 = self.zahle('928.00', date(2027, 3, 5))
        ust_feb = sum((zu.ust_teil for zu in self.zuordnungen(z1)), D('0.00'))
        ust_mar = sum((zu.ust_teil for zu in self.zuordnungen(z2)), D('0.00'))
        va_feb = self.verbuche()
        va_mar = self.verbuche(MAR_VON, MAR_BIS)
        self.assertEqual((va_feb.ust_betrag, va_mar.ust_betrag), (ust_feb, ust_mar))
        self.assertEqual(ust_feb + ust_mar, D('228.00'))
        self.assertEqual(self.konto_saldo('1776'), D('0.00'))


class StornoTest(VaBasis):

    def test_storno_gegenbuchungen_zum_originaldatum(self):
        self.sollstellung(FEB)
        va = self.verbuche()
        orig = self.verrechnungsbuchungen(va)[0]
        storno = self.storniere(va, 'Zahlen falsch')
        self.assertEqual((storno.status, storno.storno_grund, storno.storniert_von_id), ('storniert', 'Zahlen falsch', self.user.id))
        self.assertIsNotNone(storno.storniert_am)
        gegen = [b for b in self.verrechnungsbuchungen(va) if b.storno_von_id]
        self.assertEqual(len(gegen), 1)
        g = gegen[0]
        self.assertEqual(g.storno_von_id, orig.id)
        self.assertEqual((g.soll_konto.kontonummer, g.haben_konto.kontonummer, g.betrag), ('1780', '1776', D('228.00')))
        self.assertEqual((g.buchungsdatum, g.buchungsart.nr, g.status, g.steuer_kz, g.ust_voranmeldung_id),
                         (FEB_BIS, '098', 'festgeschrieben', '', va.id))
        self.assertEqual(self.konto_saldo('1780'), D('0.00'))
        self.assertEqual(self.konto_saldo('1776'), D('228.00'))          # Verbindlichkeit wieder offen
        self.assertEqual(offener_betrag(storno), D('0.00'))
        # Auswertung des Zeitraums danach weiter unveraendert
        self.assertEqual(self.vorschau().ust_betrag, D('228.00'))

    def test_storno_zeitraum_wieder_verbuchbar(self):
        self.sollstellung(FEB)
        va = self.verbuche()
        self.storniere(va)
        self.assertTrue(self.vorschau().verbuchbar)
        neu = self.verbuche()
        self.assertEqual((neu.status, neu.berichtigung, neu.ersetzt_id), ('verbucht', False, None))
        self.assertEqual(self.konto_saldo('1780'), D('228.00'))
        self.assertEqual(UStVoranmeldung.objects.filter(status='verbucht').count(), 1)

    def test_grund_ist_pflicht(self):
        self.sollstellung(FEB)
        va = self.verbuche()
        for grund in ('', '   ', None):
            with self.subTest(grund=grund), self.assertRaises(ValidationError):
                svc.storniere_voranmeldung(va, self.user, grund)
        va.refresh_from_db()
        self.assertEqual(va.status, 'verbucht')
        self.assertEqual(Buchung.objects.filter(ust_voranmeldung=va).count(), 1)

    def test_storno_einer_stornierten_voranmeldung_ist_konflikt(self):
        self.sollstellung(FEB)
        va = self.verbuche()
        self.storniere(va)
        with self.assertRaises(UStVoranmeldungKonflikt):
            self.storniere(va)
        self.assertEqual(Buchung.objects.filter(ust_voranmeldung=va).count(), 2)

    def test_storno_wj_geschlossen_fehler_nichts_geaendert(self):
        self.sollstellung(FEB)
        va = self.verbuche()
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        with self.assertRaises(ValidationError) as ctx:
            self.storniere(va)
        self.assertIn('abgeschlossen', ' '.join(ctx.exception.messages))
        va.refresh_from_db()
        self.assertEqual(va.status, 'verbucht')
        self.assertEqual(Buchung.objects.filter(ust_voranmeldung=va).count(), 1)

    def test_storno_vorsteuerbuchung_wird_mitgedreht(self):
        self.sollstellung(FEB)
        with mock.patch.object(svc, '_vorsteuer_betrag', return_value=D('10.00')):
            va = self.verbuche()
        self.storniere(va)
        self.assertEqual(self.konto_saldo('1780'), D('0.00'))
        self.assertEqual(self.konto_saldo('1576'), D('0.00'))
        self.assertEqual(Buchung.objects.filter(ust_voranmeldung=va, storno_von__isnull=False).count(), 2)

    def test_gegenbuchung_nicht_in_der_auswertung(self):
        self.sollstellung(FEB)
        va = self.verbuche()
        self.storniere(va)
        a = werte_aus([self.objekt], FEB_VON, FEB_BIS)
        self.assertEqual([z.steuer for z in a.zeilen if z.kz == '81'], [D('228.00')])
        self.assertEqual({x.status for x in a.abstimmungen if x.nummer <= 5}, {'ok'})


class BerichtigungTest(VaBasis):

    def test_berichtige_atomar_storno_plus_neuverbuchung(self):
        self.sollstellung(FEB)
        alt = self.verbuche()
        neu = self.berichtige(alt)
        alt.refresh_from_db()
        self.assertEqual((alt.status, alt.storno_grund), ('storniert', 'Berichtigung'))
        self.assertEqual((neu.status, neu.berichtigung, neu.ersetzt_id), ('verbucht', True, alt.id))
        self.assertEqual((neu.ust_betrag, neu.zahllast), (D('228.00'), D('228.00')))
        self.assertEqual(Buchung.objects.filter(ust_voranmeldung=alt).count(), 2)       # Original + Storno
        self.assertEqual(Buchung.objects.filter(ust_voranmeldung=neu).count(), 1)
        self.assertEqual(self.konto_saldo('1780'), D('228.00'))
        self.assertEqual(self.konto_saldo('1776'), D('0.00'))
        self.assertEqual(offener_betrag(neu), D('228.00'))
        self.assertEqual(offener_betrag(alt), D('0.00'))

    def test_berichtige_rollback_bei_veraltetem_hash(self):
        self.sollstellung(FEB)
        alt = self.verbuche()
        with self.assertRaises(UStVoranmeldungKonflikt):
            svc.berichtige_voranmeldung(alt, self.user, 'x', 'falscher-hash')
        alt.refresh_from_db()
        self.assertEqual(alt.status, 'verbucht')
        self.assertEqual(Buchung.objects.filter(ust_voranmeldung__isnull=False).count(), 1)
        self.assertEqual(self.anzahl_va(), 1)

    def test_berichtige_rollback_wenn_neuverbuchung_fehlschlaegt(self):
        self.sollstellung(FEB)
        alt = self.verbuche()
        h = self.vorschau().vorschau_hash
        with mock.patch.object(svc, '_buche_verrechnung', side_effect=ValidationError('Testfehler')):
            with self.assertRaises(ValidationError):
                svc.berichtige_voranmeldung(alt, self.user, 'x', h)
        alt.refresh_from_db()
        self.assertEqual(alt.status, 'verbucht')
        self.assertEqual(Buchung.objects.filter(ust_voranmeldung__isnull=False).count(), 1)
        self.assertEqual(self.anzahl_va(), 1)

    def test_berichtige_pflicht_grund_und_nur_verbuchte(self):
        self.sollstellung(FEB)
        alt = self.verbuche()
        with self.assertRaises(ValidationError):
            self.berichtige(alt, grund=' ')
        h = self.vorschau().vorschau_hash
        self.storniere(alt)
        with self.assertRaises(UStVoranmeldungKonflikt):
            svc.berichtige_voranmeldung(alt, self.user, 'x', h)

    def test_weg_storno_nachbuchen_neu_verbuchen_mit_berichtigung(self):
        self.sollstellung(FEB)
        alt = self.verbuche()
        self.storniere(alt)
        self.sollstellung(FEB, mv=self.neuer_vertrag())                 # Nachbuchung: nur moeglich, solange storniert
        v = self.vorschau()
        self.assertEqual(v.ust_betrag, D('456.00'))
        neu = self.verbuche(hash_=v.vorschau_hash, berichtigung=True)
        self.assertEqual((neu.berichtigung, neu.ersetzt_id, neu.ust_betrag), (True, alt.id, D('456.00')))
        self.assertEqual(self.konto_saldo('1776'), D('0.00'))
        self.assertEqual(self.konto_saldo('1780'), D('456.00'))
        # alt ist nun ersetzt: eine weitere Berichtigung ersetzt die NEUE (nach deren Storno), nicht die alte
        self.storniere(neu)
        dritte = self.verbuche(berichtigung=True)
        self.assertEqual(dritte.ersetzt_id, neu.id)

    def test_berichtigung_ohne_stornierte_voranmeldung_fehler(self):
        self.sollstellung(FEB)
        with self.assertRaises(ValidationError) as ctx:
            self.verbuche(berichtigung=True)
        self.assertIn('keine stornierte Voranmeldung', ' '.join(ctx.exception.messages))
        self.assertEqual(self.anzahl_va(), 0)

    def test_ersetzt_ohne_berichtigung_oder_falsche_va_fehler(self):
        self.sollstellung(FEB)
        alt = self.verbuche()
        self.storniere(alt)
        with self.assertRaises(ValidationError):
            self.verbuche(berichtigung=False, ersetzt=alt)
        mar = self.verbuche(MAR_VON, MAR_BIS)
        self.storniere(mar)
        with self.assertRaises(ValidationError):                            # stornierte VA eines anderen Zeitraums
            self.verbuche(berichtigung=True, ersetzt=mar)
        neu = self.verbuche(berichtigung=True, ersetzt=alt)
        self.assertEqual(neu.ersetzt_id, alt.id)
        self.storniere(neu)
        with self.assertRaises(ValidationError):                            # alt ist bereits ersetzt
            self.verbuche(berichtigung=True, ersetzt=alt)

    def test_neuverbuchung_ohne_berichtigungsflag_nach_storno_erlaubt(self):
        """Dokumentiert: ohne explizites berichtigung=True bleibt das Flag (Kz 10) aus — Hinweis in der Vorschau."""
        self.sollstellung(FEB)
        self.storniere(self.verbuche())
        self.assertFalse(self.verbuche().berichtigung)


class NachmeldungsAbstimmungTest(VaBasis):

    def test_nachmeldung_buchung_nach_verbuchung_ueber_altweg(self):
        self.sollstellung(FEB)
        va = self.verbuche()
        # Altweg: die Sperre umgehen (so etwas kann nur vor Einfuehrung der Sperre entstanden sein)
        with mock.patch('apps.buchhaltung.services.ust_voranmeldung_sperre_service.pruefe_ust_zeitraum_offen'):
            spaet = self.sollstellung(FEB, mv=self.neuer_vertrag())
        a = werte_aus([self.objekt], FEB_VON, FEB_BIS)
        ab6 = [x for x in a.abstimmungen if x.nummer == 6]
        self.assertEqual([x.status for x in ab6], ['warnung'])
        arten = sorted(n.art for n in a.nachmeldungen)
        self.assertEqual(arten, ['abweichung'] + ['buchung'] * 4)
        self.assertEqual({n.va_id for n in a.nachmeldungen}, {va.id})
        buchung_ids = {n.buchung_id for n in a.nachmeldungen if n.art == 'buchung'}
        self.assertEqual(buchung_ids, set(Buchung.objects.filter(miet_sollstellung=spaet).values_list('id', flat=True)))
        abw = [n for n in a.nachmeldungen if n.art == 'abweichung'][0]
        self.assertEqual(abw.betrag, D('228.00'))
        self.assertIn('Kz 81', abw.text)
        # nur Warnung: kein Abstimmungsfehler durch Nr. 6
        self.assertNotIn('fehler', [x.status for x in ab6])
        d = a.als_dict()
        self.assertEqual(len(d['nachmeldungen']), 5)

    def test_nachmeldungen_stehen_im_csv_export(self):
        from apps.buchhaltung.services.ust_voranmeldung_service import ust_voranmeldung_csv
        self.sollstellung(FEB)
        self.verbuche()
        b = Buchung.objects.filter(haben_konto__kontonummer='41500', ust_voranmeldung__isnull=True).first()
        Buchung.objects.filter(pk=b.pk).update(betrag=b.betrag + D('10.00'))
        csv_text = ust_voranmeldung_csv(werte_aus([self.objekt], FEB_VON, FEB_BIS))
        self.assertIn('Nachmeldung (abweichung)', csv_text)
        self.assertIn('Abstimmung 6', csv_text)

    def test_quartalsauswertung_beruehrt_monats_voranmeldung(self):
        self.sollstellung(FEB)
        self.verbuche()
        a = werte_aus([self.objekt], Q1_VON, Q1_BIS)
        self.assertEqual([x.status for x in a.abstimmungen if x.nummer == 6], ['ok'])

    def test_abweichung_snapshot_gegen_neuberechnung_ohne_neue_buchung(self):
        self.sollstellung(FEB)
        self.verbuche()
        b = Buchung.objects.filter(haben_konto__kontonummer='41500', ust_voranmeldung__isnull=True).first()
        Buchung.objects.filter(pk=b.pk).update(betrag=b.betrag + D('10.00'))        # nachtraegliche Aenderung (Altweg)
        a = werte_aus([self.objekt], FEB_VON, FEB_BIS)
        self.assertEqual([n.art for n in a.nachmeldungen], ['abweichung'])
        self.assertEqual([x.status for x in a.abstimmungen if x.nummer == 6], ['warnung'])

    def test_stornierte_voranmeldung_loest_keine_nachmeldung_aus(self):
        self.sollstellung(FEB)
        va = self.verbuche()
        self.storniere(va)
        self.sollstellung(FEB, mv=self.neuer_vertrag())
        a = werte_aus([self.objekt], FEB_VON, FEB_BIS)
        self.assertEqual(a.nachmeldungen, ())
        self.assertEqual([x for x in a.abstimmungen if x.nummer == 6], [])


class MigrationStammdatenTest(VaBasis):

    def test_buchungsarten_045_046_vorhanden(self):
        for nr, kuerzel in (('045', 'UST-VA'), ('046', 'UST-FA')):
            ba = Buchungsart.objects.get(nr=nr)
            self.assertEqual((ba.kuerzel, ba.system_buchungsart, ba.buchungstyp, ba.aktiv), (kuerzel, True, None, True))

    def test_seed_command_idempotent_und_traegt_045_046(self):
        from django.core.management import call_command
        anzahl = Buchungsart.objects.count()
        call_command('seed_buchungsarten', verbosity=0)
        call_command('seed_buchungsarten', verbosity=0)
        self.assertEqual(Buchungsart.objects.filter(nr__in=('045', '046')).count(), 2)
        self.assertEqual(Buchungsart.objects.get(nr='045').bezeichnung, 'USt-Verrechnung Voranmeldung')
        self.assertGreaterEqual(Buchungsart.objects.count(), anzahl)

    def test_migration_seed_ist_idempotent_und_reverse_loescht_nur_unbenutzte(self):
        import importlib
        from django.apps import apps
        mig = importlib.import_module('apps.buchhaltung.migrations.0078_seed_buchungsarten_ust_voranmeldung')
        mig.seed_buchungsarten_ust(apps, None)
        mig.seed_buchungsarten_ust(apps, None)
        self.assertEqual(Buchungsart.objects.filter(nr__in=('045', '046')).count(), 2)
        self.sollstellung(FEB)
        self.verbuche()                                                  # 045 ist in Benutzung (PROTECT)
        mig.entferne_buchungsarten_ust(apps, None)
        self.assertTrue(Buchungsart.objects.filter(nr='045').exists())
        self.assertFalse(Buchungsart.objects.filter(nr='046').exists())
        mig.seed_buchungsarten_ust(apps, None)                           # wieder anlegbar
        self.assertTrue(Buchungsart.objects.filter(nr='046').exists())
