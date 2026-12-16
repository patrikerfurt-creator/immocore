"""
Stufe 5c-4b: Sperren rund um den Vorsteuer-Jahresausgleich — Guards in Freigabe, Skonto-Zahlung, Freigabe-Storno, Schluessel, generische
Buchungswege und das zweite Netz in ``Buchung.save``.

Alle Guards gelten NUR fuer 'anteilig' und NUR, wenn ein VERBUCHTER Ausgleich (Objekt, Jahr) existiert; ohne Ausgleich (und fuer 'voll'/'nicht'/
WEG) aendert sich nichts (Regel F8). Zahlenbasis: Jahr 2027, vorlaeufig 40 %, endgueltig 45 %.
"""
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import override_settings

from apps.buchhaltung.models import Buchung, KreditorOP, VorsteuerSchluessel
from apps.buchhaltung.services import ust_voranmeldung_sperre_service as sperre
from apps.buchhaltung.services import vorsteuer_ausgleich_service as svc
from apps.buchhaltung.services.vorsteuer_schluessel_service import (
    VorsteuerSchluesselKonflikt, aktiver_schluessel, stelle_schluessel_fest, storniere_schluessel,
)
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.vorsteuer_ausgleich_buchen_hilfen import BuchenBasis
from apps.buchhaltung.tests.vorsteuer_ausgleich_hilfen import FRIST_2028, SKONTO_2PCT
from apps.objekte.models import Einheit
from apps.personen.models import Mietvertrag
from apps.rechnungen.models import Rechnung
from apps.rechnungen.services.rechnung_op_service import rechnung_freigeben
from apps.rechnungen.services.rechnung_storno_service import storniere_rechnung_freigabe
from apps.rechnungen.services.rechnung_zahlung_service import rechnung_bezahlen

NOV = date(2027, 11, 5)
BEGRUENDUNG = 'Umsatzschlüssel laut Steuerberater (Test)'


class SperrenBasis(BuchenBasis):

    def mit_ausgleich(self, **kw):
        r = self.anteilig(**kw)
        self.endgueltig('45.00')
        return r, self.ausgleich_verbuchen()

    def zustand(self):
        return (Buchung.objects.count(), KreditorOP.objects.count(), Rechnung.objects.count())

    def fehler(self, funktion):
        with self.assertRaises(ValidationError) as ctx:
            funktion()
        return ' '.join(ctx.exception.messages)

    def steuerpflichtige_einheit(self):
        return Einheit.objects.get(pk=Mietvertrag.objects.filter(umsatzsteuer_option=True).first().einheit_id)


# ===========================================================================================================
# Freigabe
# ===========================================================================================================
class FreigabeSperreTest(SperrenBasis):

    def test_freigabe_anteilig_im_ausgleichsjahr_gesperrt(self):
        self.mit_ausgleich()
        r2 = self.rechnung(kz='nicht')
        vorher = self.zustand()
        text = self.fehler(lambda: rechnung_freigeben(r2, self.k50100, self.user, buchungsdatum=NOV, vorsteuer_kz='anteilig'))
        self.assertIn('Die Freigabe einer Rechnung mit „Vorsteuer anteilig“ ist nicht möglich', text)
        self.assertIn('Für 2027 ist ein Vorsteuer-Jahresausgleich verbucht', text)
        self.assertIn('05.11.2027', text)
        self.assertIn('Weg: Ausgleich 2027 stornieren → Vorgang durchführen → Ausgleich 2027 neu verbuchen.', text)
        self.assertEqual(self.zustand(), vorher)
        r2.refresh_from_db()
        self.assertEqual((r2.status, r2.op_buchung_id), ('in_buchhaltung', None))

    def test_freigabe_anteilig_gesperrt_auch_bei_quote_null(self):
        """Quote 0 -> kein 1576-Bein; der Guard der Freigabe greift trotzdem (das Netz in Buchung.save koennte hier nichts fassen)."""
        self.mit_ausgleich()
        self.schluessel_feststellen('0.00')                              # vorlaeufigen Schluessel ersetzen: erlaubt
        r2 = self.rechnung(kz='nicht')
        vorher = self.zustand()
        text = self.fehler(lambda: rechnung_freigeben(r2, self.k50100, self.user, buchungsdatum=NOV, vorsteuer_kz='anteilig'))
        self.assertIn('Vorsteuer-Jahresausgleich verbucht', text)
        self.assertEqual(self.zustand(), vorher)

    def test_freigabe_im_folgejahr_oder_anderen_jahr_bleibt_erlaubt(self):
        self.mit_ausgleich()
        self.wj2028()
        self.schluessel_feststellen('40.00', jahr=2028)
        r = self.anteilig(datum=date(2028, 2, 10))
        self.assertEqual((r.status, r.vorsteuer_kz, r.vorsteuer_quote), ('freigegeben', 'anteilig', D('40.00')))

    def test_nicht_und_voll_im_selben_jahr_nicht_betroffen(self):
        self.mit_ausgleich()
        rn = self.rechnung(kz='nicht')
        rechnung_freigeben(rn, self.k50100, self.user, buchungsdatum=NOV, vorsteuer_kz='nicht')
        rn.refresh_from_db()
        self.assertEqual((rn.status, rn.vorsteuer_kz), ('freigegeben', 'nicht'))
        rv = self.rechnung(kz='nicht', kostenverursacher=self.steuerpflichtige_einheit())
        rechnung_freigeben(rv, self.k50100, self.user, buchungsdatum=NOV, vorsteuer_kz='voll')
        rv.refresh_from_db()
        self.assertEqual((rv.status, rv.vorsteuer_kz, rv.vorsteuer_betrag), ('freigegeben', 'voll', D('190.00')))
        self.assertEqual(svc.berechne_ausgleich(self.objekt, 2027).hauptbuch_abweichungen, ())

    def test_nach_storno_des_ausgleichs_wieder_erlaubt(self):
        _r, a = self.mit_ausgleich()
        self.ausgleich_stornieren(a)
        r2 = self.anteilig(datum=NOV)
        self.assertEqual((r2.status, r2.vorsteuer_kz), ('freigegeben', 'anteilig'))
        # und der Ausgleich kann mit der neuen Rechnung neu verbucht werden
        a2 = self.ausgleich_verbuchen()
        self.assertEqual((a2.anzahl_rechnungen, a2.summe_differenz, a2.ersetzt_id), (2, D('19.00'), a.pk))

    def test_api_freigabe_liefert_400_mit_klartext(self):
        self.mit_ausgleich()
        r2 = self.rechnung(kz='nicht')
        resp = self.api.post(f'/api/v1/rechnungen/{r2.id}/freigeben/', {'vorsteuer_kz': 'anteilig', 'buchungsdatum': '2027-11-05'},
                             format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Vorsteuer-Jahresausgleich', str(resp.data))


# ===========================================================================================================
# Zahlung / Skonto
# ===========================================================================================================
class ZahlungSperreTest(SperrenBasis):

    def test_zahlung_mit_skonto_im_ausgleichsjahr_gesperrt_nichts_gebucht(self):
        r, _a = self.mit_ausgleich(skonto=SKONTO_2PCT)
        vorher = self.zustand()
        text = self.fehler(lambda: rechnung_bezahlen(r, date(2027, 4, 15), self.user))
        self.assertIn('Die Zahlung mit Skonto einer Rechnung mit „Vorsteuer anteilig“ ist nicht möglich', text)
        self.assertIn('Weg: Ausgleich 2027 stornieren', text)
        self.assertEqual(self.zustand(), vorher)
        r.refresh_from_db()
        self.assertEqual((r.status, r.skonto_genutzt, self.op(r).status), ('freigegeben', False, 'offen'))
        self.pruefe_invariante('1190.00')

    def test_zahlung_ohne_skonto_bleibt_erlaubt(self):
        r1, _a = self.mit_ausgleich()                                    # Rechnung ohne Skonto
        self.bezahlen(r1)                                                # Zahlung im Ausgleichsjahr: kein 1576-Bein, erlaubt
        self.assertEqual((r1.status, r1.skonto_genutzt), ('bezahlt', False))
        self.pruefe_invariante('1190.00')
        self.pruefe_konten_null_nach_zahlung()

    def test_zahlung_nach_skontofrist_ist_ohne_skonto_und_erlaubt(self):
        r, _a = self.mit_ausgleich(skonto=SKONTO_2PCT)
        self.bezahlen(r, date(2027, 5, 10))                              # Frist 30.04.: kein Skonto anwendbar
        self.assertEqual((r.status, r.skonto_genutzt), ('bezahlt', False))
        self.pruefe_invariante('1190.00')
        self.pruefe_konten_null_nach_zahlung()

    def test_skonto_zahlung_im_folgejahr_ohne_ausgleich_2028_erlaubt(self):
        self.wj2028()
        r, _a = self.mit_ausgleich(skonto=SKONTO_2PCT, skonto_frist=FRIST_2028)
        self.bezahlen(r, date(2028, 1, 10))
        self.assertEqual((r.status, r.skonto_genutzt), ('bezahlt', True))
        self.pruefe_invariante('1166.20')

    def test_nach_storno_des_ausgleichs_wieder_erlaubt(self):
        r, a = self.mit_ausgleich(skonto=SKONTO_2PCT)
        self.ausgleich_stornieren(a)
        self.bezahlen(r)
        self.assertEqual((r.status, r.skonto_genutzt), ('bezahlt', True))
        self.pruefe_invariante('1166.20')

    def test_voll_mit_skonto_im_ausgleichsjahr_nicht_betroffen(self):
        self.mit_ausgleich()
        rv = self.rechnung(kz='nicht', kostenverursacher=self.steuerpflichtige_einheit(), skonto=SKONTO_2PCT)
        rechnung_freigeben(rv, self.k50100, self.user, buchungsdatum=date(2027, 4, 1), vorsteuer_kz='voll')
        self.bezahlen(rv)                                                # 'voll' mit Skonto im Ausgleichsjahr: unveraendert moeglich
        self.assertEqual((rv.status, rv.skonto_genutzt), ('bezahlt', True))


# ===========================================================================================================
# Freigabe-Storno
# ===========================================================================================================
class FreigabeStornoSperreTest(SperrenBasis):

    def test_storno_der_freigabe_nach_ausgleich_gesperrt(self):
        r, a = self.mit_ausgleich()
        vorher = self.zustand()
        text = self.fehler(lambda: storniere_rechnung_freigabe(r, 'Erfassungsfehler', self.user))
        self.assertIn('Der Storno der Freigabe einer Rechnung mit „Vorsteuer anteilig“ ist nicht möglich', text)
        self.assertIn('10.03.2027', text)
        self.assertEqual(self.zustand(), vorher)
        r.refresh_from_db()
        self.assertEqual(r.status, 'freigegeben')
        # nach dem Storno des Ausgleichs wieder erlaubt
        self.ausgleich_stornieren(a)
        gegen = storniere_rechnung_freigabe(r, 'Erfassungsfehler', self.user)
        self.assertEqual(len(gegen), 2)
        r.refresh_from_db()
        self.assertEqual(r.status, 'storniert')
        self.assertEqual(self.soll_saldo('1576'), D('0'))

    def test_storno_der_freigabe_ohne_ausgleich_unveraendert(self):
        r = self.anteilig()
        self.endgueltig('45.00')
        storniere_rechnung_freigabe(r, 'Erfassungsfehler', self.user)
        r.refresh_from_db()
        self.assertEqual(r.status, 'storniert')

    def test_storno_im_anderen_jahr_nicht_betroffen(self):
        self.wj2028()
        self.schluessel_feststellen('40.00', jahr=2028)
        r28 = self.anteilig(datum=date(2028, 2, 10))
        self.mit_ausgleich()                                             # Ausgleich 2027, Rechnung 2028 liegt in einem anderen Jahr
        storniere_rechnung_freigabe(r28, 'Erfassungsfehler', self.user)
        r28.refresh_from_db()
        self.assertEqual(r28.status, 'storniert')

    def test_api_storno_freigabe_400(self):
        r, _a = self.mit_ausgleich()
        resp = self.api.post(f'/api/v1/rechnungen/{r.id}/stornieren-freigabe/', {'grund': 'Fehler'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Vorsteuer-Jahresausgleich', str(resp.data))


# ===========================================================================================================
# Schluessel
# ===========================================================================================================
class SchluesselSperreTest(SperrenBasis):

    def feststellen_endgueltig(self, quote='46.00'):
        return stelle_schluessel_fest(self.objekt, 2027, 'endgueltig', 'umsatz', self.user, quote=quote, begruendung=BEGRUENDUNG)

    def test_endgueltigen_schluessel_ersetzen_gesperrt_409_typ(self):
        _r, a = self.mit_ausgleich()
        aktiv = aktiver_schluessel(self.objekt, 2027, 'endgueltig')
        with self.assertRaises(VorsteuerSchluesselKonflikt) as ctx:
            self.feststellen_endgueltig()
        text = ' '.join(ctx.exception.messages)
        self.assertIn('endgültige Schlüssel 2027 kann nicht ersetzt werden', text)
        self.assertIn('Weg: Ausgleich 2027 stornieren → Schlüssel neu feststellen → Ausgleich 2027 neu verbuchen', text)
        self.assertEqual(aktiver_schluessel(self.objekt, 2027, 'endgueltig').pk, aktiv.pk)
        self.assertEqual(VorsteuerSchluessel.objects.filter(art='endgueltig').count(), 1)

    def test_endgueltigen_schluessel_stornieren_gesperrt(self):
        _r, a = self.mit_ausgleich()
        aktiv = aktiver_schluessel(self.objekt, 2027, 'endgueltig')
        with self.assertRaises(VorsteuerSchluesselKonflikt) as ctx:
            storniere_schluessel(aktiv, 'Falscher Schluessel', self.user)
        self.assertIn('kann nicht storniert werden', ' '.join(ctx.exception.messages))
        aktiv.refresh_from_db()
        self.assertEqual(aktiv.status, 'aktiv')

    def test_vorlaeufigen_schluessel_ersetzen_bleibt_erlaubt(self):
        self.mit_ausgleich()
        neu = self.schluessel_feststellen('50.00')
        self.assertEqual((neu.art, neu.status, neu.quote), ('vorlaeufig', 'aktiv', D('50.00')))
        self.assertEqual(svc.aktiver_ausgleich(self.objekt, 2027).status, 'verbucht')

    def test_nach_storno_des_ausgleichs_wieder_moeglich(self):
        _r, a = self.mit_ausgleich()
        self.ausgleich_stornieren(a)
        neu = self.feststellen_endgueltig()
        self.assertEqual((neu.status, neu.quote), ('aktiv', D('46.00')))
        storniere_schluessel(neu, 'Zurueck auf den alten Stand', self.user)
        self.assertEqual(VorsteuerSchluessel.objects.get(pk=neu.pk).status, 'storniert')

    def test_anderes_jahr_nicht_betroffen(self):
        self.mit_ausgleich()
        self.heute(date(2029, 1, 15))
        neu = stelle_schluessel_fest(self.objekt, 2028, 'endgueltig', 'umsatz', self.user, quote='10.00', begruendung=BEGRUENDUNG)
        self.assertEqual(neu.status, 'aktiv')

    def test_api_feststellen_endgueltig_409(self):
        self.mit_ausgleich()
        body = {'objekt': str(self.objekt.pk), 'jahr': 2027, 'art': 'endgueltig', 'methode': 'umsatz', 'quote': '46', 'begruendung': BEGRUENDUNG}
        resp = self.api.post('/api/v1/vorsteuer-schluessel/feststellen/', body, format='json')
        self.assertEqual(resp.status_code, 409, resp.content)
        body.update(art='vorlaeufig', quote='41')
        self.assertEqual(self.api.post('/api/v1/vorsteuer-schluessel/feststellen/', body, format='json').status_code, 201)


# ===========================================================================================================
# Generische Buchungswege
# ===========================================================================================================
class BuchungswegeSperreTest(SperrenBasis):

    def test_guard_funktion_originale_und_gegenbuchungen(self):
        _r, a = self.mit_ausgleich()
        original = self.beine(a)[0]
        with self.assertRaisesMessage(ValidationError, 'nur über den Jahresausgleich stornieren'):
            sperre.pruefe_buchung_nicht_vorsteuer_ausgleich(original)
        with self.assertRaisesMessage(ValidationError, 'nur über den Jahresausgleich stornieren'):
            sperre.pruefe_buchung_nicht_ust_verrechnung(original)           # in den Sammel-Guard eingehaengt
        self.ausgleich_stornieren(a)
        gegen = [b for b in self.beine(a) if b.storno_von_id][0]
        with self.assertRaises(ValidationError):
            sperre.pruefe_buchung_nicht_ust_verrechnung(gegen)
        # Rechnungsbeine und normale Buchungen sind vom NEUEN Guard nicht betroffen
        rechnungsbein = Buchung.objects.filter(steuer_kz='vorsteuer', vorsteuer_ausgleich__isnull=True).first()
        sperre.pruefe_buchung_nicht_vorsteuer_ausgleich(rechnungsbein)

    def test_api_stornieren_put_patch_delete_neu_buchen_400(self):
        _r, a = self.mit_ausgleich()
        self.ausgleich_stornieren(a)
        for buchung in self.beine(a):                                    # Original (storniert) UND Gegenbuchung
            url = f'/api/v1/buchungen/{buchung.pk}/'
            for name, resp in (
                ('stornieren', self.api.post(url + 'stornieren/', {}, format='json')),
                ('neu-buchen', self.api.post(url + 'neu-buchen/', {}, format='json')),
                ('patch', self.api.patch(url, {'buchungstext': 'x'}, format='json')),
                ('put', self.api.put(url, {'buchungstext': 'x'}, format='json')),
                ('delete', self.api.delete(url)),
            ):
                with self.subTest(weg=name, buchung=str(buchung.pk)):
                    self.assertEqual(resp.status_code, 400, resp.content)
                    if not (name == 'stornieren' and buchung.status == 'storniert'):        # sonst meldet die View „bereits storniert“
                        self.assertIn('Jahresausgleich', str(resp.data))
        self.assertEqual(Buchung.objects.filter(vorsteuer_ausgleich=a).count(), 2)

    def test_api_stornieren_des_aktiven_ausgleichsbeins_400_ohne_nebenwirkung(self):
        _r, a = self.mit_ausgleich()
        bein = self.beine(a)[0]
        vorher = Buchung.objects.count()
        resp = self.api.post(f'/api/v1/buchungen/{bein.pk}/stornieren/', {}, format='json')
        self.assertEqual(resp.status_code, 400)
        bein.refresh_from_db()
        self.assertEqual((bein.status, Buchung.objects.count()), ('festgeschrieben', vorher))

    def test_manueller_1576_riegel_f9_unveraendert(self):
        self.mit_ausgleich()
        with self.assertRaisesMessage(ValidationError, '1576 wird nur über Eingangsrechnungen'):
            sperre.pruefe_manuelle_buchung_nicht_auf_vorsteuerkonto(self.objekt, self.k1576, self.k50100)


# ===========================================================================================================
# Zweites Netz in Buchung.save
# ===========================================================================================================
class BuchungSaveNetzTest(SperrenBasis):

    def vorsteuerbuchung(self, rechnung, datum, **kw):
        daten = dict(
            objekt=self.objekt, soll_konto=self.k1576, haben_konto=Konto_70001(self), betrag=D('1.00'), buchungsdatum=datum,
            wirtschaftsjahr=self.wj, status='festgeschrieben', erstellt_von=self.user, steuer_kz='vorsteuer', ust_satz=D('19.00'),
            eingangsrechnung=rechnung,
        )
        daten.update(kw)
        return Buchung.objects.create(**daten)

    def test_neuanlage_im_ausgleichsjahr_scheitert(self):
        r, _a = self.mit_ausgleich()
        vorher = Buchung.objects.count()
        with self.assertRaisesMessage(ValidationError, 'Die Buchung der anteiligen Vorsteuer ist nicht möglich'):
            self.vorsteuerbuchung(r, date(2027, 12, 1))
        self.assertEqual(Buchung.objects.count(), vorher)

    def test_anderes_jahr_ohne_ausgleich_und_andere_arten_nicht_betroffen(self):
        r, _a = self.mit_ausgleich()
        self.wj2028()
        self.vorsteuerbuchung(r, date(2028, 2, 1), soll_konto=_konto_2028(self, '1576'), haben_konto=_konto_2028(self, '70001'),
                              wirtschaftsjahr=_konto_2028(self, '1576').wirtschaftsjahr)
        # 'voll'-Rechnung im Ausgleichsjahr: nicht betroffen
        rv = self.rechnung(kz='nicht', kostenverursacher=self.steuerpflichtige_einheit())
        rechnung_freigeben(rv, self.k50100, self.user, buchungsdatum=NOV, vorsteuer_kz='voll')
        rv.refresh_from_db()
        self.vorsteuerbuchung(rv, date(2027, 12, 1))
        # Buchung ohne Schluessel 'vorsteuer' / ohne Rechnung
        self.vorsteuerbuchung(r, date(2027, 12, 2), steuer_kz='', ust_satz=None, soll_konto=self.k50100, haben_konto=self.k15900)

    def test_ausgleichsbeine_selbst_und_nach_storno_wieder_moeglich(self):
        r, a = self.mit_ausgleich()
        self.ausgleich_stornieren(a)
        self.vorsteuerbuchung(r, date(2027, 12, 1))                      # kein verbuchter Ausgleich mehr
        self.assertEqual(Buchung.objects.filter(vorsteuer_ausgleich=a).count(), 2)

    def test_luecke_quote_null_service_guard_primaer_netz_nur_bei_bein(self):
        """Bekannte Luecke: ohne 1576-Bein (Quote 0) kann nur der Service-Guard der Freigabe sperren. Hier wird er ausgeschaltet."""
        self.mit_ausgleich()
        echte = sperre.pruefe_kein_aktiver_ausgleich

        def ohne_freigabe_guard(objekt_id, datum, was):
            if was.startswith('Die Freigabe'):
                return None
            return echte(objekt_id, datum, was)

        with mock.patch.object(sperre, 'pruefe_kein_aktiver_ausgleich', side_effect=ohne_freigabe_guard):
            # Quote 40 %: das 1576-Bein faengt das Netz
            r2 = self.rechnung(kz='nicht')
            vorher = Buchung.objects.count()
            with self.assertRaisesMessage(ValidationError, 'Die Buchung der anteiligen Vorsteuer'):
                rechnung_freigeben(r2, self.k50100, self.user, buchungsdatum=NOV, vorsteuer_kz='anteilig')
            self.assertEqual(Buchung.objects.count(), vorher)
            # Quote 0 %: kein Bein, das Netz greift nicht (dokumentierte Luecke) — deshalb der Service-Guard
            self.schluessel_feststellen('0.00')
            r3 = self.rechnung(kz='nicht')
            rechnung_freigeben(r3, self.k50100, self.user, buchungsdatum=NOV, vorsteuer_kz='anteilig')
            r3.refresh_from_db()
            self.assertEqual((r3.status, r3.vorsteuer_betrag), ('freigegeben', D('0.00')))


def Konto_70001(basis):
    from apps.konten.models import Konto
    return Konto.objects.get(wirtschaftsjahr=basis.wj, kontonummer='70001')


def _konto_2028(basis, nr):
    from apps.konten.models import Konto
    return Konto.objects.get(wirtschaftsjahr__objekt=basis.objekt, wirtschaftsjahr__jahr=2028, kontonummer=nr)


# ===========================================================================================================
# Flag
# ===========================================================================================================
class FlagNachAusgleichTest(SperrenBasis):

    def test_flag_aus_alles_weiter_bedienbar(self):
        r, a = self.mit_ausgleich(skonto=SKONTO_2PCT)
        with override_settings(VORSTEUER_ANTEILIG_AKTIV=False):
            # Vorschau, Storno, Neuverbuchung, Zahlung: unabhaengig vom Flag
            self.assertTrue(svc.vorschau(self.objekt, 2027).berechnung.positionen)
            self.ausgleich_stornieren(a)
            a2 = self.ausgleich_verbuchen()
            self.assertEqual((a2.status, a2.ersetzt_id), ('verbucht', a.pk))
            r_andere = self.rechnung(kz='nicht')
            self.assertEqual(r_andere.status, 'in_buchhaltung')
            # Zahlung ohne Skonto im Ausgleichsjahr (nach Frist)
            self.bezahlen(r, date(2027, 5, 10))
            self.assertEqual(r.status, 'bezahlt')
            self.pruefe_invariante('1190.00')
            # Freigabe 'anteilig' bleibt wegen des Flags UND des Ausgleichs gesperrt (Flag-Meldung zuerst)
            text = self.fehler(lambda: rechnung_freigeben(r_andere, self.k50100, self.user, buchungsdatum=NOV, vorsteuer_kz='anteilig'))
            self.assertIn('nicht freigeschaltet', text)
