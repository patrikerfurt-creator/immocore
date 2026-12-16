"""
Stufe 5c-4b, Nachbesserung nach Architekten-Review: Sperrreihenfolge (W1), Nullausgleich ohne E5/WJ-Sperre (W2), Netz in ``bulk_create`` (H1),
robuste H3-Erkennung, Mandanten-/Objekt-Isolation der Guards, Query-Anzahl fuer 'voll', E5-Hook als zweite Sicherung beim Storno,
Snapshot-Treue der Neuverbuchung.
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.buchhaltung.models import Buchung, UStVoranmeldung, VorsteuerAusgleich, VorsteuerAusgleichPosition, VorsteuerSchluessel
from apps.buchhaltung.services import ust_voranmeldung_sperre_service as sperre
from apps.buchhaltung.services import vorsteuer_ausgleich_service as svc
from apps.buchhaltung.services.ust_voranmeldung_sperre_service import UStZeitraumGesperrt
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import (
    storniere_voranmeldung, verbuche_voranmeldung, vorschau as va_vorschau,
)
from apps.buchhaltung.services.vorsteuer_schluessel_service import stelle_schluessel_fest
from apps.buchhaltung.tests.miet_basis import D, lege_objekt, lege_wj
from apps.buchhaltung.tests.vorsteuer_ausgleich_buchen_hilfen import BuchenBasis
from apps.buchhaltung.tests.vorsteuer_ausgleich_hilfen import SKONTO_2PCT
from apps.konten.models import Konto
from apps.objekte.models import Objekt, Wirtschaftsjahr
from apps.rechnungen.models import Rechnung
from apps.rechnungen.services import rechnung_storno_service
from apps.rechnungen.services.rechnung_op_service import rechnung_freigeben
from apps.rechnungen.services.rechnung_storno_service import storniere_rechnung_freigabe
from apps.rechnungen.services.rechnung_zahlung_service import rechnung_bezahlen

Q4 = (date(2027, 10, 1), date(2027, 12, 31))
NOV = date(2027, 11, 5)
T_OBJEKT = Objekt._meta.db_table
T_RECHNUNG = Rechnung._meta.db_table
T_AUSGLEICH = VorsteuerAusgleich._meta.db_table
T_SCHLUESSEL = VorsteuerSchluessel._meta.db_table


def index(queries, *teile):
    """Position der ersten SQL-Abfrage, die alle ``teile`` enthaelt (oder None)."""
    for i, q in enumerate(queries):
        if all(t in q['sql'] for t in teile):
            return i
    return None


def objektsperre(queries):
    return index(queries, 'FOR NO KEY UPDATE', f'FROM "{T_OBJEKT}"')


def rechnungssperre(queries):
    return index(queries, 'FOR UPDATE OF', f'"{T_RECHNUNG}"')


def ausgleichsabfrage(queries):
    return index(queries, f'FROM "{T_AUSGLEICH}"')


class NachBasis(BuchenBasis):

    def mit_ausgleich(self, **kw):
        r = self.anteilig(**kw)
        self.endgueltig('45.00')
        return r, self.ausgleich_verbuchen()

    def fehler(self, funktion):
        with self.assertRaises(ValidationError) as ctx:
            funktion()
        return ' '.join(ctx.exception.messages)

    def einheit_steuerpflichtig(self):
        from apps.objekte.models import Einheit
        from apps.personen.models import Mietvertrag
        return Einheit.objects.get(pk=Mietvertrag.objects.filter(umsatzsteuer_option=True).first().einheit_id)

    def voll_rechnung(self, **kw):
        return self.rechnung(kz='nicht', kostenverursacher=self.einheit_steuerpflichtig(), **kw)

    def erfasse(self, funktion):
        with CaptureQueriesContext(connection) as ctx:
            funktion()
        return ctx.captured_queries


# ===========================================================================================================
# W1: Sperrreihenfolge Objekt -> Rechnung -> Guard
# ===========================================================================================================
class SperrreihenfolgeTest(NachBasis):

    def test_freigabe_storno_anteilig_objekt_vor_rechnung_vor_guard(self):
        r = self.anteilig()
        q = self.erfasse(lambda: storniere_rechnung_freigabe(r, 'Erfassungsfehler', self.user))
        o, rg, g = objektsperre(q), rechnungssperre(q), ausgleichsabfrage(q)
        self.assertTrue(None not in (o, rg, g), (o, rg, g))
        self.assertLess(o, rg)
        self.assertLess(rg, g)
        self.assertEqual(index(q, f'FROM "{T_OBJEKT}"'), o)                # die Objektsperre ist die ERSTE Objekt-Abfrage

    def test_freigabe_storno_voll_hat_dieselbe_sperre_und_keinen_guard(self):
        r = self.voll_rechnung()
        rechnung_freigeben(r, self.k50100, self.user, vorsteuer_kz='voll')
        q = self.erfasse(lambda: storniere_rechnung_freigabe(r, 'Erfassungsfehler', self.user))
        o, rg = objektsperre(q), rechnungssperre(q)
        self.assertTrue(None not in (o, rg))
        self.assertLess(o, rg)
        self.assertIsNone(ausgleichsabfrage(q))                           # 'voll': keine Ausgleichs-Abfrage

    def test_sperre_wird_VOR_dem_guard_genommen_aufzeichnung_per_mock(self):
        """Der Guard sieht die Objektsperre bereits gehalten: die Reihenfolge wird am Aufruf selbst aufgezeichnet."""
        r = self.anteilig()
        ereignisse = []
        echt_objekt = rechnung_storno_service._sperre_objekt

        def sperre_aufzeichnen(objekt_id):
            ereignisse.append('objekt')
            return echt_objekt(objekt_id)

        echt_frisch = rechnung_storno_service._frische_rechnung

        def frisch_aufzeichnen(rechnung):
            ereignisse.append('rechnung')
            return echt_frisch(rechnung)

        echt_guard = rechnung_storno_service._pruefe_kein_jahresausgleich

        def guard_aufzeichnen(rechnung):
            ereignisse.append('guard')
            return echt_guard(rechnung)

        with mock.patch.object(rechnung_storno_service, '_sperre_objekt', side_effect=sperre_aufzeichnen), \
                mock.patch.object(rechnung_storno_service, '_frische_rechnung', side_effect=frisch_aufzeichnen), \
                mock.patch.object(rechnung_storno_service, '_pruefe_kein_jahresausgleich', side_effect=guard_aufzeichnen):
            storniere_rechnung_freigabe(r, 'Erfassungsfehler', self.user)
        self.assertEqual(ereignisse, ['objekt', 'rechnung', 'guard'])

    def test_skonto_zahlung_objekt_vor_guard(self):
        r = self.anteilig(skonto=SKONTO_2PCT)
        q = self.erfasse(lambda: rechnung_bezahlen(r, date(2027, 4, 15), self.user))
        o, g = objektsperre(q), ausgleichsabfrage(q)
        self.assertTrue(None not in (o, g), (o, g))
        self.assertLess(o, g)

    def test_freigabe_anteilig_schluessel_vor_guard(self):
        r = self.rechnung(kz='nicht')
        q = self.erfasse(lambda: rechnung_freigeben(r, self.k50100, self.user, vorsteuer_kz='anteilig'))
        s = index(q, 'FOR UPDATE', f'"{T_SCHLUESSEL}"')
        g = ausgleichsabfrage(q)
        self.assertTrue(None not in (s, g), (s, g))
        self.assertLess(s, g)

    def test_verbuchen_und_freigabe_storno_gleiche_reihenfolge_objekt_zuerst(self):
        self.anteilig()
        self.endgueltig('45.00')
        q = self.erfasse(self.ausgleich_verbuchen)
        self.assertEqual(objektsperre(q), index(q, f'FROM "{T_OBJEKT}"'))


# ===========================================================================================================
# W1: Buchungsbild des Freigabe-Stornos bei 'voll' unveraendert
# ===========================================================================================================
class FreigabeStornoVollUnveraendertTest(NachBasis):

    def test_buchungsbild_voll(self):
        r = self.voll_rechnung()
        rechnung_freigeben(r, self.k50100, self.user, vorsteuer_kz='voll')
        originale = list(Buchung.objects.order_by('erstellt_am', 'id'))
        bild_vorher = [(b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag, b.steuer_kz, b.ust_satz) for b in originale]
        self.assertEqual(bild_vorher, [('15900', '70001', D('1000.00'), '', None), ('1576', '70001', D('190.00'), 'vorsteuer', D('19.00'))])
        gegen = storniere_rechnung_freigabe(r, 'Erfassungsfehler', self.user)
        self.assertEqual(len(gegen), 2)
        self.assertEqual(
            [(b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag, b.steuer_kz, b.ust_satz, b.status, b.buchungsdatum,
              b.eingangsrechnung_id, b.vorsteuer_ausgleich_id) for b in gegen],
            [('70001', '15900', D('1000.00'), '', None, 'festgeschrieben', date(2027, 3, 10), r.pk, None),
             ('70001', '1576', D('190.00'), 'vorsteuer', D('19.00'), 'festgeschrieben', date(2027, 3, 10), r.pk, None)])
        self.assertEqual(Buchung.objects.count(), 4)
        self.assertEqual(set(Buchung.objects.filter(storno_von__isnull=True).values_list('status', flat=True)), {'storniert'})
        r.refresh_from_db()
        self.assertEqual((r.status, self.op(r).status), ('storniert', 'storniert'))
        self.assertEqual((self.saldo('15900'), self.saldo('1576'), self.saldo('70001')), (D('0'), D('0'), D('0')))

    def test_voll_im_ausgleichsjahr_nach_ausgleich_weiter_stornierbar(self):
        self.mit_ausgleich()
        r = self.voll_rechnung()
        rechnung_freigeben(r, self.k50100, self.user, buchungsdatum=NOV, vorsteuer_kz='voll')
        storniere_rechnung_freigabe(r, 'Erfassungsfehler', self.user)
        r.refresh_from_db()
        self.assertEqual(r.status, 'storniert')


# ===========================================================================================================
# W2: Nullausgleich bei verbuchter Q4-Voranmeldung
# ===========================================================================================================
class NullausgleichTest(NachBasis):

    def nullausgleich_vorbereiten(self):
        r = self.anteilig()
        self.endgueltig('40.00')                                           # = vorlaeufige Quote -> alle Differenzen 0
        return r

    def va_stand(self):
        return list(UStVoranmeldung.objects.order_by('erstellt_am', 'id').values())

    def test_verbuchen_stornieren_neu_verbuchen_bei_verbuchter_q4_va(self):
        r = self.nullausgleich_vorbereiten()
        va = verbuche_voranmeldung(self.objekt, *Q4, va_vorschau(self.objekt, *Q4).vorschau_hash, self.user)
        va_vorher, buchungen_vorher = self.va_stand(), Buchung.objects.count()
        vorschau = svc.vorschau(self.objekt, 2027)
        self.assertEqual((vorschau.verbuchbar, vorschau.hindernisse, vorschau.berechnung.summe_differenz), (True, (), D('0.00')))
        a1 = self.ausgleich_verbuchen()
        self.assertEqual((a1.status, a1.summe_differenz, a1.positionen.count(), Buchung.objects.filter(vorsteuer_ausgleich=a1).count()),
                         ('verbucht', D('0.00'), 1, 0))
        a1 = self.ausgleich_stornieren(a1)
        self.assertEqual(a1.status, 'storniert')
        a2 = self.ausgleich_verbuchen()
        self.assertEqual((a2.status, a2.ersetzt_id), ('verbucht', a1.pk))
        # Voranmeldung und Hauptbuch voellig unberuehrt
        self.assertEqual(self.va_stand(), va_vorher)
        self.assertEqual(Buchung.objects.count(), buchungen_vorher)
        va.refresh_from_db()
        self.assertEqual(va.status, 'verbucht')
        self.assertEqual(svc.berechne_ausgleich(self.objekt, 2027).hauptbuch_abweichungen, ())
        self.pruefe_invariante('1190.00')

    def test_nullausgleich_bei_abgeschlossenem_wirtschaftsjahr(self):
        self.nullausgleich_vorbereiten()
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')
        self.assertEqual(svc.vorschau(self.objekt, 2027).hindernisse, ())
        a1 = self.ausgleich_verbuchen()
        a1 = self.ausgleich_stornieren(a1)
        a2 = self.ausgleich_verbuchen()
        self.assertEqual((a1.status, a2.status, Buchung.objects.filter(vorsteuer_ausgleich__isnull=False).count()), ('storniert', 'verbucht', 0))

    def test_fehlendes_wirtschaftsjahr_bleibt_hindernis(self):
        self.assertEqual(svc._h5_wirtschaftsjahr(None, 2027, wird_gebucht=False), 'Für das Objekt existiert kein Wirtschaftsjahr 2027.')
        self.assertEqual(svc._h5_wirtschaftsjahr(None, 2027, wird_gebucht=True), 'Für das Objekt existiert kein Wirtschaftsjahr 2027.')
        wj = Wirtschaftsjahr.objects.get(pk=self.wj.pk)
        wj.status = 'abgeschlossen'
        self.assertIsNone(svc._h5_wirtschaftsjahr(wj, 2027, wird_gebucht=False))
        self.assertIn('abgeschlossen', svc._h5_wirtschaftsjahr(wj, 2027, wird_gebucht=True))
        self.assertIn('abgeschlossen', svc._h5_wirtschaftsjahr(wj, 2027))                 # Standard: es wird gebucht

    def test_ausgleich_mit_buchung_bleibt_bei_q4_va_und_abgeschlossenem_wj_gesperrt(self):
        """E5 bleibt OHNE Ausnahme: sobald ein Buendel != 0 existiert, gelten H10 und H5 weiter."""
        self.anteilig()
        self.endgueltig('45.00')
        verbuche_voranmeldung(self.objekt, *Q4, va_vorschau(self.objekt, *Q4).vorschau_hash, self.user)
        v = svc.vorschau(self.objekt, 2027)
        self.assertEqual(v.hindernis_codes, ('H10',))
        self.assertIn('per Voranmeldung verbucht', v.hindernisse[0])
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(status='abgeschlossen')
        self.assertEqual(svc.vorschau(self.objekt, 2027).hindernis_codes, ('H5', 'H10'))

    def test_nullausgleich_mit_buendel_null_aber_h11_h9_bleiben(self):
        """Nur H5 (geschlossenes WJ) und H10 entfallen; die uebrigen Hindernisse (hier H9: Entwurf auf 1576) gelten weiter."""
        self.nullausgleich_vorbereiten()
        Buchung.objects.create(
            objekt=self.objekt, soll_konto=self.k1576, haben_konto=self.k50100, betrag=D('1.00'), buchungsdatum=date(2027, 5, 5),
            wirtschaftsjahr=self.wj, status='entwurf', erstellt_von=self.user,
        )
        self.assertEqual(svc.vorschau(self.objekt, 2027).hindernis_codes, ('H9',))


class HindernisCodesTest(NachBasis):

    def test_codes_parallel_zu_texten_und_h3_konflikt_unabhaengig_vom_text(self):
        self.mit_ausgleich()
        v = svc.vorschau(self.objekt, 2027)
        self.assertEqual(v.hindernis_codes, ('H3',))
        self.assertEqual(len(v.hindernis_codes), len(v.hindernisse))
        with self.assertRaises(svc.VorsteuerAusgleichKonflikt):
            svc.verbuche_ausgleich(self.objekt, 2027, v.vorschau_hash, self.user)
        # Aenderung des Textes aendert nichts am Typ (kein Textvergleich mehr)
        with mock.patch.object(svc, '_h3_bereits_verbucht', return_value='ganz anderer Text'):
            v2 = svc.vorschau(self.objekt, 2027)
            self.assertEqual(v2.hindernis_codes, ('H3',))
            with self.assertRaises(svc.VorsteuerAusgleichKonflikt):
                svc._wirf_erstes_hindernis(self.objekt, v2)

    def test_andere_hindernisse_bleiben_validation_error_und_kein_konflikt(self):
        self.anteilig()
        v = svc.vorschau(self.objekt, 2027)
        self.assertEqual(v.hindernis_codes, ('H4',))
        with self.assertRaises(ValidationError) as ctx:
            svc._wirf_erstes_hindernis(self.objekt, v)
        self.assertNotIsInstance(ctx.exception, svc.VorsteuerAusgleichKonflikt)

    def test_codes_nicht_im_snapshot(self):
        _r, a = self.mit_ausgleich()
        self.assertNotIn('hindernis_codes', svc.vorschau(self.objekt, 2027).als_dict())
        self.assertNotIn('hindernis_codes', a.ergebnis)


# ===========================================================================================================
# H1: Netz in bulk_create; (5) Netz ohne gecachte Rechnungsinstanz
# ===========================================================================================================
class NetzBulkCreateTest(NachBasis):

    def beine(self, rechnung, datum=date(2027, 12, 1), **kw):
        felder = dict(
            objekt=self.objekt, soll_konto=self.k1576, haben_konto=self.k50100, betrag=D('1.00'), buchungsdatum=datum,
            wirtschaftsjahr=self.wj, status='festgeschrieben', erstellt_von=self.user, steuer_kz='vorsteuer', ust_satz=D('19.00'),
        )
        felder.update(kw)
        return Buchung(eingangsrechnung_id=rechnung.pk if rechnung is not None else None, **felder)

    def test_save_ohne_gecachte_instanz_laedt_die_rechnung_und_sperrt(self):
        r, _a = self.mit_ausgleich()
        b = self.beine(r)
        self.assertNotIn('eingangsrechnung', b._state.fields_cache)      # nur die ID, keine geladene Instanz
        vorher = Buchung.objects.count()
        with self.assertRaisesMessage(ValidationError, 'Die Buchung der anteiligen Vorsteuer ist nicht möglich'):
            b.save()
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_save_ohne_gecachte_instanz_voll_erlaubt(self):
        self.mit_ausgleich()
        rv = self.voll_rechnung()
        rechnung_freigeben(rv, self.k50100, self.user, buchungsdatum=NOV, vorsteuer_kz='voll')
        self.beine(rv).save()

    def test_bulk_create_im_ausgleichsjahr_scheitert_nichts_angelegt(self):
        r, _a = self.mit_ausgleich()
        vorher = Buchung.objects.count()
        with self.assertRaisesMessage(ValidationError, 'Die Buchung der anteiligen Vorsteuer ist nicht möglich'):
            Buchung.objects.bulk_create([self.beine(r, date(2027, 12, 1)), self.beine(r, date(2027, 12, 2))])
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_bulk_create_anderes_jahr_nach_storno_und_andere_arten_erlaubt(self):
        r, a = self.mit_ausgleich()
        # Buchung ohne Steuerschluessel / ohne Rechnung: erlaubt, keine Abfrage der Ausgleiche
        normal = self.beine(None, steuer_kz='', ust_satz=None, soll_konto=self.k50100, haben_konto=self.k15900)
        q = self.erfasse(lambda: Buchung.objects.bulk_create([normal]))
        self.assertIsNone(ausgleichsabfrage(q))
        # nach Storno des Ausgleichs wieder moeglich
        self.ausgleich_stornieren(a)
        Buchung.objects.bulk_create([self.beine(r, date(2027, 12, 1))])
        self.assertEqual(Buchung.objects.filter(buchungsdatum=date(2027, 12, 1), eingangsrechnung=r).count(), 1)

    def test_kein_zusatzaufwand_ohne_vorsteuerschluessel(self):
        """Frueher Return: fuer Buchungen ohne steuer_kz 'vorsteuer' keine einzige Abfrage in beiden Netzen."""
        buchung = self.beine(None, steuer_kz='', ust_satz=None)
        q = self.erfasse(lambda: sperre.pruefe_vorsteuerbuchung_nicht_im_ausgleichsjahr(buchung))
        self.assertEqual(len(q), 0)


# ===========================================================================================================
# (3) Mehrere Objekte: Ausgleich bei A sperrt B nicht
# ===========================================================================================================
class MehrereObjekteTest(NachBasis):

    def objekt_b(self):
        b = lege_objekt('990499')
        wj = lege_wj(b)
        for nr, name in (('15900', 'Schwebende ER'), ('13600', 'Zahlungsausgang'), ('50100', 'Hauswart'), ('50200', 'Reinigung'),
                         ('1576', 'Vorsteuer'), ('1780', 'Verrechnung Finanzamt USt')):
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=name, kontoart='standard')
        self.neuer_vertrag(objekt=b, option=True, mit_konto=False)
        self.neuer_vertrag(objekt=b, option=False, mit_konto=False)
        stelle_schluessel_fest(b, 2027, 'vorlaeufig', 'flaeche_manuell', self.user, quote='40.00', begruendung='Test: Objekt B, Flächenquote')
        return b, Konto.objects.get(wirtschaftsjahr=wj, kontonummer='50100')

    def rechnung_b(self, b, k50100, **kw):
        r = self.rechnung(kz='nicht', objekt=b, **kw)
        r.aufwandskonto = k50100
        r.save()
        return r

    def test_ausgleich_a_sperrt_freigabe_zahlung_storno_bei_b_nicht(self):
        self.mit_ausgleich(skonto=SKONTO_2PCT)                             # Ausgleich 2027 bei A
        b, k = self.objekt_b()
        # Kontrolle: bei A gesperrt
        rA = self.rechnung(kz='nicht')
        self.assertIn('Vorsteuer-Jahresausgleich verbucht', self.fehler(
            lambda: rechnung_freigeben(rA, self.k50100, self.user, buchungsdatum=NOV, vorsteuer_kz='anteilig')))
        # Freigabe bei B im selben Jahr
        r1 = self.rechnung_b(b, k)
        rechnung_freigeben(r1, k, self.user, buchungsdatum=NOV, vorsteuer_kz='anteilig')
        r1.refresh_from_db()
        self.assertEqual((r1.status, r1.vorsteuer_kz, r1.vorsteuer_betrag), ('freigegeben', 'anteilig', D('76.00')))
        # Zahlung mit Skonto bei B
        r2 = self.rechnung_b(b, k, skonto=SKONTO_2PCT)
        rechnung_freigeben(r2, k, self.user, buchungsdatum=date(2027, 3, 10), vorsteuer_kz='anteilig')
        rechnung_bezahlen(r2, date(2027, 4, 15), self.user)
        r2.refresh_from_db()
        self.assertEqual((r2.status, r2.skonto_genutzt), ('bezahlt', True))
        # Storno der Freigabe bei B
        storniere_rechnung_freigabe(r1, 'Erfassungsfehler', self.user)
        r1.refresh_from_db()
        self.assertEqual(r1.status, 'storniert')
        # und der Schluessel von B (endgueltig) ist feststellbar und ersetzbar
        stelle_schluessel_fest(b, 2027, 'endgueltig', 'umsatz', self.user, quote='45.00', begruendung='Test: Objekt B endgültig (Steuerberater)')
        stelle_schluessel_fest(b, 2027, 'endgueltig', 'umsatz', self.user, quote='46.00', begruendung='Test: Objekt B ersetzt (Steuerberater)')
        # A bleibt gesperrt, B hat keinen Ausgleich
        self.assertEqual(list(VorsteuerAusgleich.objects.values_list('objekt_id', flat=True)), [self.objekt.pk])

    def test_guard_funktion_nur_fuer_das_objekt_mit_ausgleich(self):
        self.mit_ausgleich()
        b, _k = self.objekt_b()
        sperre.pruefe_kein_aktiver_ausgleich(b.pk, NOV, 'Test')            # kein Fehler
        with self.assertRaises(ValidationError):
            sperre.pruefe_kein_aktiver_ausgleich(self.objekt.pk, NOV, 'Test')

    def test_ausgleich_bei_b_verbuchen_beruehrt_a_nicht(self):
        self.mit_ausgleich()
        b, k = self.objekt_b()
        r = self.rechnung_b(b, k)
        rechnung_freigeben(r, k, self.user, buchungsdatum=NOV, vorsteuer_kz='anteilig')
        stelle_schluessel_fest(b, 2027, 'endgueltig', 'umsatz', self.user, quote='45.00', begruendung='Test: Objekt B endgültig (Steuerberater)')
        a_b = self.ausgleich_verbuchen(objekt=b)
        self.assertEqual((a_b.objekt_id, a_b.summe_differenz), (b.pk, D('9.50')))
        self.assertEqual(VorsteuerAusgleich.objects.filter(objekt=self.objekt, status='verbucht').count(), 1)


# ===========================================================================================================
# (4) Query-Anzahl fuer 'voll': die Guards kosten nichts
# ===========================================================================================================
class QueryAnzahlVollTest(NachBasis):
    """Vergleich gegen den Stand OHNE Guards: dieselbe Aktion mit abgeschalteten Guards (``pruefe_kein_aktiver_ausgleich``,
    Netz in save) ergibt dieselbe Query-Anzahl. Fuer 'voll' ist der Guard-Pfad also kostenlos (er wird gar nicht betreten)."""

    def ohne_guards(self):
        return mock.patch.multiple(
            sperre, pruefe_kein_aktiver_ausgleich=mock.DEFAULT, pruefe_vorsteuerbuchung_nicht_im_ausgleichsjahr=mock.DEFAULT,
        )

    def test_freigabe_voll_gleiche_querzahl(self):
        r_warm, r_mit, r_ohne = self.voll_rechnung(), self.voll_rechnung(), self.voll_rechnung()
        rechnung_freigeben(r_warm, self.k50100, self.user, vorsteuer_kz='voll')     # legt einmalig das Kreditorkonto 70001 an
        mit = self.erfasse(lambda: rechnung_freigeben(r_mit, self.k50100, self.user, vorsteuer_kz='voll'))
        with self.ohne_guards():
            ohne = self.erfasse(lambda: rechnung_freigeben(r_ohne, self.k50100, self.user, vorsteuer_kz='voll'))
        self.assertEqual(len(mit), len(ohne))
        self.assertIsNone(ausgleichsabfrage(mit))

    def test_zahlung_voll_mit_skonto_gleiche_querzahl(self):
        r_mit, r_ohne = self.voll_rechnung(skonto=SKONTO_2PCT), self.voll_rechnung(skonto=SKONTO_2PCT)
        for r in (r_mit, r_ohne):
            rechnung_freigeben(r, self.k50100, self.user, vorsteuer_kz='voll')
        mit = self.erfasse(lambda: rechnung_bezahlen(r_mit, date(2027, 4, 15), self.user))
        with self.ohne_guards():
            ohne = self.erfasse(lambda: rechnung_bezahlen(r_ohne, date(2027, 4, 15), self.user))
        self.assertEqual(len(mit), len(ohne))
        self.assertIsNone(ausgleichsabfrage(mit))
        self.assertIsNone(objektsperre(mit))                               # keine zusaetzliche Objektsperre fuer 'voll'

    def test_guards_werden_fuer_voll_nicht_einmal_aufgerufen(self):
        r = self.voll_rechnung(skonto=SKONTO_2PCT)
        with self.ohne_guards() as gemockt:
            rechnung_freigeben(r, self.k50100, self.user, vorsteuer_kz='voll')
            rechnung_bezahlen(r, date(2027, 4, 15), self.user)
            self.assertEqual(gemockt['pruefe_kein_aktiver_ausgleich'].call_count, 0)

    def test_freigabe_storno_voll_nur_eine_zusaetzliche_query_die_objektsperre(self):
        r_mit, r_ohne = self.voll_rechnung(), self.voll_rechnung()
        for r in (r_mit, r_ohne):
            rechnung_freigeben(r, self.k50100, self.user, vorsteuer_kz='voll')
        mit = self.erfasse(lambda: storniere_rechnung_freigabe(r_mit, 'Erfassungsfehler', self.user))
        with mock.patch.object(rechnung_storno_service, '_sperre_objekt'):
            ohne = self.erfasse(lambda: storniere_rechnung_freigabe(r_ohne, 'Erfassungsfehler', self.user))
        self.assertEqual(len(mit) - len(ohne), 1)
        self.assertIsNone(ausgleichsabfrage(mit))


# ===========================================================================================================
# (6) Storno: E5-Hook als zweite Sicherung; (8) Snapshot-Treue
# ===========================================================================================================
class StornoE5HookTest(NachBasis):

    def test_e5_hook_greift_wenn_die_vorpruefung_fehlt_alles_zurueck(self):
        self.anteilig()
        self.anteilig(splits=[(self.k50200, '321.00', '7.00', '21.00')], kz='nicht')      # zweites Buendel (50200 / 7 %)
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        self.assertEqual(Buchung.objects.filter(vorsteuer_ausgleich=a).count(), 2)
        verbuche_voranmeldung(self.objekt, *Q4, va_vorschau(self.objekt, *Q4).vorschau_hash, self.user)     # deckt den 31.12. ab
        vorher = self.zaehler()
        stand = list(Buchung.objects.order_by('id').values_list('id', 'status'))
        with mock.patch.object(svc, '_pruefe_stornierbar_zum_31_12'):
            with self.assertRaises(UStZeitraumGesperrt):
                self.ausgleich_stornieren(a)
        self.assertEqual(self.zaehler(), vorher)
        self.assertEqual(list(Buchung.objects.order_by('id').values_list('id', 'status')), stand)
        a.refresh_from_db()
        self.assertEqual((a.status, a.storno_grund), ('verbucht', ''))
        # ohne Mock: lesbare Vorpruefung, ebenfalls ohne Nebenwirkung
        with self.assertRaises(UStZeitraumGesperrt):
            self.ausgleich_stornieren(a)
        self.assertEqual(self.zaehler(), vorher)

    def test_spaeterer_fehler_nach_der_ersten_gegenbuchung_rollt_alles_zurueck(self):
        self.anteilig()
        self.anteilig(splits=[(self.k50200, '321.00', '7.00', '21.00')], kz='nicht')
        self.endgueltig('45.00')
        a = self.ausgleich_verbuchen()
        vorher = self.zaehler()
        echt = svc._lege_gegenbuchung_an
        aufrufe = []

        def zweiter_scheitert(*args, **kwargs):
            aufrufe.append(1)
            if len(aufrufe) == 2:
                raise UStZeitraumGesperrt('Simulierter E5-Fehler bei der zweiten Gegenbuchung')
            return echt(*args, **kwargs)

        with mock.patch.object(svc, '_lege_gegenbuchung_an', side_effect=zweiter_scheitert):
            with self.assertRaises(UStZeitraumGesperrt):
                self.ausgleich_stornieren(a)
        self.assertEqual(len(aufrufe), 2)                                  # die erste Gegenbuchung WAR angelegt
        self.assertEqual(self.zaehler(), vorher)                            # ... und ist zurueckgerollt
        a.refresh_from_db()
        self.assertEqual(a.status, 'verbucht')
        self.assertEqual(set(Buchung.objects.filter(vorsteuer_ausgleich=a).values_list('status', flat=True)), {'festgeschrieben'})


class SnapshotTreueTest(NachBasis):

    def test_vorlaeufigen_schluessel_ersetzen_dann_storno_und_neuverbuchung_unveraendert(self):
        r, a1 = self.mit_ausgleich()
        bild1 = self.bild(self.beine(a1))
        pos1 = sorted((p.rechnung_id, p.bewegung, p.quote_snapshot, p.quote_endgueltig, p.vst_gebucht, p.vst_soll, p.differenz)
                      for p in a1.positionen.all())
        neu = self.schluessel_feststellen('50.00')                        # vorlaeufigen Schluessel ersetzen (bei aktivem Ausgleich erlaubt)
        self.assertEqual((neu.art, neu.quote), ('vorlaeufig', D('50.00')))
        a1 = self.ausgleich_stornieren(a1)
        self.assertEqual(self.soll_saldo('1576'), D('76.00'))
        vorschau = svc.vorschau(self.objekt, 2027)
        self.assertEqual((vorschau.hindernisse, vorschau.berechnung.summe_differenz), ((), D('9.50')))   # Snapshot der Rechnung (40 %), nicht 50 %
        a2 = self.ausgleich_verbuchen()
        self.assertEqual((a2.ersetzt_id, a2.summe_vst_gebucht, a2.summe_vst_soll, a2.summe_differenz, a2.quote_endgueltig),
                         (a1.pk, a1.summe_vst_gebucht, a1.summe_vst_soll, a1.summe_differenz, a1.quote_endgueltig))
        self.assertEqual(self.bild(self.beine(a2)), bild1)
        pos2 = sorted((p.rechnung_id, p.bewegung, p.quote_snapshot, p.quote_endgueltig, p.vst_gebucht, p.vst_soll, p.differenz)
                      for p in a2.positionen.all())
        self.assertEqual(pos2, pos1)
        self.assertEqual(self.soll_saldo('1576'), D('85.50'))
        self.pruefe_invariante('1190.00')
        self.assertEqual(VorsteuerAusgleichPosition.objects.filter(ausgleich=a1).count(), len(pos1))      # Nebenbuch des Stornierten bleibt
