"""
Stufe 5b-1a: Vorsteuer auf Kreditorrechnungen ZH/SEV (Freigabe, bezahlen, Skonto, Gutschrift, Splits, Pfade).

Zahlenbasis: Rechnung 1000,00 netto + 19 % = 1190,00 brutto (USt 190,00); Skonto 2 % = 23,80 (20,00 netto + 3,80 USt).
Objekt: ZH mit Umsatzsteuer (Basis ``VaBasis``, Wirtschaftsjahr 2027, Konto 1576 vorhanden, Vertrag MIT Option).
Die Regel F8 (WEG/Altbestand unveraendert) sichert ``test_f8_charakterisierung``; hier nur ein Gegencheck fuer 'nicht'.
"""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.db.models import Sum
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, Kontoumsatz, KreditorOP
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.ust_va_hilfen import FEB_BIS, FEB_VON, VaBasis
from apps.konten.models import Konto
from apps.objekte.models import Objekt, Wirtschaftsjahr
from apps.personen.models import Mietvertrag
from apps.rechnungen.models import Kreditor, Rechnung, RechnungSplitPosition
from apps.rechnungen.services import vorsteuer_service
from apps.rechnungen.services.rechnung_op_service import rechnung_freigeben
from apps.rechnungen.services.rechnung_zahlung_service import (
    bank_abgang_buchen, buche_aufwand_aus_schwebe, rechnung_bezahlen,
)
from apps.rechnungen.tests.test_f8_charakterisierung import R, snapshot

RDATUM = date(2027, 3, 10)
ZDATUM = date(2027, 4, 15)
IBAN_KREDITOR = 'DE75200400600200467200'
VST = 'vorsteuer'


class VorsteuerBasis(VaBasis):
    """ZH mit Umsatzsteuer, Konten fuer die Kreditorbuchung, ein Kreditor, Helfer fuer Rechnungen."""

    def setUp(self):
        super().setUp()
        self.k15900 = self._konto('15900', 'Schwebende ER')
        self.k13600 = self._konto('13600', 'Zahlungsausgang')
        self.k50100 = self._konto('50100', 'Hauswart')
        self.k50200 = self._konto('50200', 'Reinigung')
        self.k1576 = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='1576')
        self.kreditor = Kreditor.objects.create(
            name='Test GmbH', kreditorennummer='70001', iban=IBAN_KREDITOR, name_normalisiert='test gmbh')
        self._rn = 0
        self.bankkonto.zahlungsverkehr = True
        self.bankkonto.save()
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.user.is_superuser = True
        self.user.is_staff = True
        self.user.save()

    def _konto(self, nr, name, wj=None):
        return Konto.objects.create(wirtschaftsjahr=wj or self.wj, kontonummer=nr, kontoname=name, kontoart='standard')

    # --- Rechnungen --------------------------------------------------------------------------------------
    def rechnung(self, netto='1000.00', ust='190.00', satz='19.00', kz='voll', gutschrift=False, skonto=None,
                 datum=RDATUM, splits=None, objekt=None, kostenverursacher=None, skonto_frist=date(2027, 4, 30),
                 status='in_buchhaltung'):
        """``splits`` = [(konto, brutto, satz, ust)]; ``skonto`` = (prozent, betrag)."""
        self._rn += 1
        netto, ust = D(netto), (D(ust) if ust is not None else None)
        brutto = netto + (ust or D('0'))
        kw = {}
        if skonto:
            kw.update(skonto_prozent=D(skonto[0]), skonto_betrag=D(skonto[1]), skonto_faellig_bis=skonto_frist)
        r = Rechnung.objects.create(
            objekt=objekt or self.objekt, kreditor=self.kreditor, rechnungsnummer='RE-001', dateiname='re001.pdf',
            sha256_hash=f'vst-{self._rn}', rechnungsdatum=datum, betrag_netto=netto, betrag_brutto=brutto,
            mwst_satz=D(satz) if satz is not None else None, ust_betrag=ust, vorsteuer_kz=kz,
            vorsteuer_betrag=(ust if kz == 'voll' else D('0')), ist_gutschrift=gutschrift, status=status,
            aufwandskonto=None if splits else self.k50100, kostenverursacher=kostenverursacher,
            erfasst_von=self.user, **kw,
        )
        if splits:
            brutto_summe = sum(D(b) for _k, b, _s, _u in splits)
            r.betrag_brutto = brutto_summe
            r.betrag_netto = brutto_summe - sum(D(u) for _k, _b, _s, u in splits)
            r.ust_betrag = sum(D(u) for _k, _b, _s, u in splits)
            r.vorsteuer_betrag = r.ust_betrag if kz == 'voll' else D('0')
            r.save()
            for i, (konto, b, s, u) in enumerate(splits):
                RechnungSplitPosition.objects.create(
                    rechnung=r, aufwandskonto=konto, betrag=D(b), position=i, ust_satz=D(s), ust_betrag=D(u))
        return r

    def freigeben(self, r=None, datum=None, **kw):
        r = r or self.rechnung(**kw)
        konto = None if r.splits.exists() else self.k50100
        rechnung_freigeben(r, konto, self.user, buchungsdatum=datum)
        r.refresh_from_db()
        return r

    # --- Auswertung --------------------------------------------------------------------------------------
    def saldo(self, nr):
        """Haben minus Soll aller Buchungen auf Konto ``nr`` (alle Wirtschaftsjahre des Objekts)."""
        haben = Buchung.objects.filter(haben_konto__kontonummer=nr, haben_konto__wirtschaftsjahr__objekt=self.objekt) \
            .aggregate(s=Sum('betrag'))['s'] or D('0')
        soll = Buchung.objects.filter(soll_konto__kontonummer=nr, soll_konto__wirtschaftsjahr__objekt=self.objekt) \
            .aggregate(s=Sum('betrag'))['s'] or D('0')
        return haben - soll

    def zeilen(self, ohne_text=True):
        return [z[:9] for z in snapshot(ohne_text=ohne_text)] if ohne_text else snapshot()

    def op(self, r):
        return KreditorOP.objects.get(rechnung=r)

    def alle_mit_eingangsrechnung(self, r, erwartete_anzahl=None):
        qs = Buchung.objects.filter(eingangsrechnung=r)
        if erwartete_anzahl is not None:
            self.assertEqual(qs.count(), erwartete_anzahl)
        return qs

    def umsatz(self, betrag, datum=ZDATUM):
        return Kontoumsatz.objects.create(
            objekt=self.objekt, bankkonto=self.bankkonto, sha256_hash=f'vst-ku-{betrag}-{datum}',
            betrag=D(betrag), buchungsdatum=datum, auftraggeber_name='Test GmbH', auftraggeber_iban=IBAN_KREDITOR,
            empfaenger_iban='DE07501900000300275532', verwendungszweck='RE-001', status='importiert',
        )

    def stichtag_vertrag(self, option, beginn=date(2027, 1, 1), ende=None):
        return self.neuer_vertrag(option=option, beginn=beginn, ende=ende, mit_konto=False)


# ===========================================================================================================
# Phase 1: Freigabe
# ===========================================================================================================
class FreigabeVollTest(VorsteuerBasis):

    def test_freigabe_voll_zwei_beine_festgeschrieben_op_brutto(self):
        r = self.freigeben()
        text = 'ER RE-001 / Test GmbH'
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1000.00', 'festgeschrieben', '2027-03-10', 'ER-2027-00001', text),
            R('1576', '70001', '190.00', 'festgeschrieben', '2027-03-10', 'ER-2027-00001', f'{text} (Vorsteuer 19 %)',
              steuer_kz=VST, ust_satz=D('19.00')),
        ])
        self.assertEqual(self.alle_mit_eingangsrechnung(r, 2).count(), 2)
        self.assertEqual((r.status, r.vorsteuer_kz, r.vorsteuer_betrag), ('freigegeben', 'voll', D('190.00')))
        netto_leg = Buchung.objects.get(soll_konto__kontonummer='15900')
        self.assertEqual(r.op_buchung_id, netto_leg.id)
        op = self.op(r)
        self.assertEqual((op.betrag_ursprung, op.betrag_offen, op.status, op.buchung_id),
                         (D('1190.00'), D('1190.00'), 'offen', netto_leg.id))
        self.assertEqual((self.saldo('70001'), self.saldo('15900'), self.saldo('1576')),
                         (D('1190.00'), D('-1000.00'), D('-190.00')))
        # Beide Beine: derselbe Beleg, nur das 1576-Bein traegt den Steuerschluessel
        self.assertEqual(Buchung.objects.exclude(steuer_kz='').count(), 1)

    def test_freigabe_voll_gutschrift_beine_vertauscht(self):
        r = self.freigeben(gutschrift=True)
        text = 'GS RE-001 / Test GmbH'
        self.assertEqual(snapshot(), [
            R('70001', '15900', '1000.00', 'festgeschrieben', '2027-03-10', 'ER-2027-00001', text),
            R('70001', '1576', '190.00', 'festgeschrieben', '2027-03-10', 'ER-2027-00001', f'{text} (Vorsteuer 19 %)',
              steuer_kz=VST, ust_satz=D('19.00')),
        ])
        op = self.op(r)
        self.assertEqual((op.betrag_ursprung, op.betrag_offen), (D('-1190.00'), D('-1190.00')))
        self.assertEqual(self.saldo('1576'), D('190.00'))     # Haben 1576: mindert die abziehbare Vorsteuer

    def test_freigabe_voll_splits_je_satz_ein_1576_bein(self):
        splits = [(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')]
        r = self.freigeben(splits=splits, kz='voll')
        self.assertEqual(self.zeilen(), [
            ('15900', '70001', '600.00', 'festgeschrieben', '2027-03-10', 'ER-2027-00001', '', None, None),
            ('1576', '70001', '95.00', 'festgeschrieben', '2027-03-10', 'ER-2027-00001', VST, D('19.00'), None),
            ('1576', '70001', '7.00', 'festgeschrieben', '2027-03-10', 'ER-2027-00001', VST, D('7.00'), None),
        ])
        self.assertEqual(self.op(r).betrag_ursprung, D('702.00'))
        self.assertEqual(r.vorsteuer_betrag, D('102.00'))
        self.assertEqual(r.aufwandskonto_id, self.k50100.id)

    def test_freigabe_voll_gleicher_satz_in_splits_wird_zusammengefasst(self):
        splits = [(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '119.00', '19.00', '19.00')]
        self.freigeben(splits=splits, kz='voll')
        self.assertEqual([(z[0], z[1], z[2]) for z in self.zeilen()],
                         [('15900', '70001', '600.00'), ('1576', '70001', '114.00')])

    def test_freigabe_nicht_ist_buchung_wie_bisher(self):
        r = self.freigeben(kz='nicht')
        self.assertEqual(snapshot(), [
            R('15900', '70001', '1190.00', 'entwurf', '2027-03-10', 'ER-2027-00001', 'ER RE-001 / Test GmbH')])
        self.assertEqual((r.vorsteuer_kz, r.vorsteuer_betrag), ('nicht', D('0')))
        self.assertFalse(Buchung.objects.filter(eingangsrechnung__isnull=False).exists())
        self.assertEqual(self.op(r).betrag_ursprung, D('1190.00'))

    def test_freigabe_ohne_entscheidung_im_ust_objekt_ist_fehler_ohne_buchung(self):
        r = self.rechnung(kz='')
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, self.k50100, self.user)
        self.assertIn('Vorsteuer', ctx.exception.message)
        self.assertEqual(Buchung.objects.count(), 0)
        self.assertEqual(KreditorOP.objects.count(), 0)
        r.refresh_from_db()
        self.assertEqual((r.status, r.op_buchung_id), ('in_buchhaltung', None))

    def test_freigabe_parameter_ueberschreiben_den_datensatz(self):
        r = self.rechnung(kz='', ust=None)
        rechnung_freigeben(r, self.k50100, self.user, vorsteuer_kz='nicht')
        r.refresh_from_db()
        self.assertEqual(r.vorsteuer_kz, 'nicht')
        r2 = self.rechnung(kz='', ust=None)
        r2.betrag_brutto = D('1190.00')
        r2.save()
        rechnung_freigeben(r2, self.k50100, self.user, vorsteuer_kz='voll', ust_betrag=D('190.00'))
        r2.refresh_from_db()
        self.assertEqual((r2.vorsteuer_kz, r2.ust_betrag, r2.vorsteuer_betrag), ('voll', D('190.00'), D('190.00')))

    def test_voll_ohne_ust_betrag_ist_fehler(self):
        r = self.rechnung(kz='nicht', ust=None)
        r.vorsteuer_kz = 'voll'
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, self.k50100, self.user)
        self.assertIn('USt', ctx.exception.message)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_voll_mit_ust_null_ist_fehler(self):
        r = self.rechnung(netto='1000.00', ust='0.00', kz='nicht')
        r.vorsteuer_kz = 'voll'
        with self.assertRaises(ValidationError):
            rechnung_freigeben(r, self.k50100, self.user)

    def test_voll_ohne_steuersatz_ist_fehler(self):
        r = self.rechnung(satz=None)
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, self.k50100, self.user)
        self.assertIn('Steuersatz', ctx.exception.message)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_split_pflichtangaben_fehlen(self):
        r = self.rechnung(splits=[(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')])
        RechnungSplitPosition.objects.filter(rechnung=r, position=1).update(ust_satz=None)
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, None, self.user)
        self.assertIn('Split-Position 2', ctx.exception.message)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_split_ust_summe_muss_zur_rechnung_passen(self):
        r = self.rechnung(splits=[(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')])
        RechnungSplitPosition.objects.filter(rechnung=r, position=1).update(ust_betrag=D('6.00'))
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, None, self.user)
        self.assertIn('Summe der Umsatzsteuer', ctx.exception.message)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_toleranzwarnung_ist_keine_sperre(self):
        r = self.rechnung(netto='1000.00', ust='195.00')            # erwartet 190,00 -> Abweichung 5,00
        rechnung_freigeben(r, self.k50100, self.user)
        self.assertEqual(len(r.vorsteuer_warnungen), 1)
        self.assertIn('weicht', r.vorsteuer_warnungen[0])
        self.assertEqual(Buchung.objects.filter(steuer_kz=VST).get().betrag, D('195.00'))   # keine Auto-Rundung

    def test_toleranz_genau_005_keine_warnung(self):
        r = self.rechnung(netto='1000.00', ust='190.05')
        rechnung_freigeben(r, self.k50100, self.user)
        self.assertEqual(r.vorsteuer_warnungen, [])

    def test_freigabe_api_warnung_und_pflichtangabe(self):
        r = self.rechnung(kz='', ust=None)
        resp = self.api.post(f'/api/v1/rechnungen/{r.id}/freigeben/', {}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Vorsteuer', resp.data['error'])
        self.assertEqual(Buchung.objects.count(), 0)
        resp = self.api.post(f'/api/v1/rechnungen/{r.id}/freigeben/',
                             {'vorsteuer_kz': 'voll', 'ust_betrag': '195.00'}, format='json')
        self.assertEqual(resp.status_code, 400)                      # brutto 1000 != netto 1000 + 195
        self.assertIn('Netto', resp.data['error'])
        Rechnung.objects.filter(pk=r.pk).update(betrag_brutto=D('1195.00'))
        resp = self.api.post(f'/api/v1/rechnungen/{r.id}/freigeben/',
                             {'vorsteuer_kz': 'voll', 'ust_betrag': '195.00'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data['warnungen']), 1)
        self.assertEqual(resp.data['vorsteuer_kz'], 'voll')
        self.assertEqual(Buchung.objects.filter(eingangsrechnung=r).count(), 2)


# ===========================================================================================================
# WEG / Objekte ohne Steuer / gemischte Objekte (F4)
# ===========================================================================================================
class ObjektRegelnTest(VorsteuerBasis):

    def _objekt_ohne_vorsteuer(self, typ, pflichtig, nr):
        objekt = Objekt.objects.create(
            bezeichnung=f'X {nr}', objektnummer=nr, objekt_typ=typ, strasse='S 1', plz='60000', ort='O',
            verwaltung_seit=date(2020, 1, 1), umsatzsteuer_pflichtig=pflichtig,
        )
        wj = Wirtschaftsjahr.objects.create(objekt=objekt, jahr=2027, beginn_monat=1)
        for nr_, name in (('15900', 'S'), ('13600', 'Z'), ('50100', 'A'), ('1576', 'V')):
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr_, kontoname=name, kontoart='standard')
        return objekt, wj

    def _rechnung_in(self, objekt, wj, kz):
        r = Rechnung.objects.create(
            objekt=objekt, kreditor=self.kreditor, rechnungsnummer='RE-X', sha256_hash=f'x-{objekt.pk}',
            rechnungsdatum=RDATUM, betrag_netto=D('1000.00'), betrag_brutto=D('1190.00'), mwst_satz=D('19.00'),
            ust_betrag=D('190.00'), vorsteuer_kz='nicht', status='in_buchhaltung',
            aufwandskonto=Konto.objects.get(wirtschaftsjahr=wj, kontonummer='50100'), erfasst_von=self.user,
        )
        r.vorsteuer_kz = kz                   # in der Datenbank nicht moeglich ('voll' braucht vorsteuer_betrag) -> nur im Speicher
        return r

    def test_weg_kann_nie_voll_werden_service(self):
        objekt, wj = self._objekt_ohne_vorsteuer('WEG', False, 'W1')
        r = self._rechnung_in(objekt, wj, 'voll')
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, r.aufwandskonto, self.user)
        self.assertIn('nur bei Mietobjekten', ctx.exception.message)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_zh_ohne_steuer_kann_nie_voll_werden(self):
        objekt, wj = self._objekt_ohne_vorsteuer('ZH', False, 'Z1')
        r = self._rechnung_in(objekt, wj, 'voll')
        with self.assertRaises(ValidationError):
            rechnung_freigeben(r, r.aufwandskonto, self.user)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_weg_erfassen_voll_ist_400(self):
        objekt, wj = self._objekt_ohne_vorsteuer('WEG', False, 'W2')
        resp = self.api.post('/api/v1/rechnungen/erfassen/', {
            'objekt': str(objekt.id), 'kreditor': str(self.kreditor.id), 'rechnungsnummer': 'W-1',
            'betrag_netto': '1000.00', 'betrag_brutto': '1190.00', 'ust_betrag': '190.00', 'vorsteuer_kz': 'voll',
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('nur bei Mietobjekten', resp.data['error'])
        self.assertEqual(Rechnung.objects.filter(rechnungsnummer='W-1').count(), 0)

    def test_weg_und_zh_ohne_steuer_leer_und_nicht_buchen_wie_bisher(self):
        for typ, nr, kz in (('WEG', 'W3', ''), ('ZH', 'Z3', ''), ('ZH', 'Z4', 'nicht')):
            objekt, wj = self._objekt_ohne_vorsteuer(typ, False, nr)
            r = self._rechnung_in(objekt, wj, kz)
            Rechnung.objects.filter(pk=r.pk).update(vorsteuer_kz=kz)
            r.refresh_from_db()
            rechnung_freigeben(r, r.aufwandskonto, self.user)
            zeilen = [(b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag, b.status, b.steuer_kz,
                       b.eingangsrechnung_id) for b in Buchung.objects.filter(objekt=objekt)]
            self.assertEqual(zeilen, [('15900', '70001', D('1190.00'), 'entwurf', '', None)], (typ, kz))

    @staticmethod
    def _folgevertrag(mv, beginn, option):
        """Weiterer Mietvertrag derselben Einheit (Folgemieter) ab ``beginn``."""
        return Mietvertrag.objects.create(
            einheit=mv.einheit, mieter=mv.mieter, beginn=beginn, kaltmiete=mv.kaltmiete,
            nebenkosten_vorauszahlung=mv.nebenkosten_vorauszahlung, umsatzsteuer_option=option, ust_satz=mv.ust_satz)

    def test_f4_rein_steuerpflichtig_voll_erlaubt(self):
        self.freigeben()                         # Vertrag self.mv hat Option, sonst keiner
        self.assertEqual(Buchung.objects.filter(steuer_kz=VST).count(), 1)

    def test_f4_objekt_ohne_vertraege_voll_erlaubt(self):
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.update(ende=date(2027, 1, 31))      # am Stichtag 10.03.2027 kein aktiver Vertrag
        # 5c-0: Leerstand zaehlt wie steuerfrei -> die Einheit braucht am Stichtag einen steuerpflichtigen Folgevertrag
        self._folgevertrag(self.mv, beginn=date(2027, 2, 1), option=True)
        self.freigeben()
        self.assertEqual(Buchung.objects.filter(steuer_kz=VST).count(), 1)

    def test_f4_gemischt_kostenverursacher_steuerpflichtig_voll_erlaubt(self):
        self.stichtag_vertrag(option=False)
        self.freigeben(kostenverursacher=self.mv.einheit)
        self.assertEqual(Buchung.objects.filter(steuer_kz=VST).count(), 1)

    def test_f4_gemischt_kostenverursacher_ohne_option_nur_nicht(self):
        mv2 = self.stichtag_vertrag(option=False)
        r = self.rechnung(kostenverursacher=mv2.einheit)
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, self.k50100, self.user)
        self.assertIn('Einheiten mit steuerpflichtigem Mietvertrag', ctx.exception.message)   # MSG_GEMISCHT (5c-0: Text neu)
        self.assertEqual(Buchung.objects.count(), 0)
        r.vorsteuer_kz = 'nicht'
        r.vorsteuer_betrag = D('0')
        r.save()
        rechnung_freigeben(r, self.k50100, self.user)       # 'nicht' ist immer erlaubt
        self.assertEqual(Buchung.objects.filter(steuer_kz=VST).count(), 0)

    def test_f4_gemischt_gemeinkosten_ohne_kostenverursacher_nur_nicht(self):
        self.stichtag_vertrag(option=False)
        r = self.rechnung()
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, self.k50100, self.user)
        self.assertIn('Einheiten mit steuerpflichtigem Mietvertrag', ctx.exception.message)   # MSG_GEMISCHT (5c-0: Text neu)

    def test_f4_beendeter_vertrag_ohne_option_zaehlt_nicht(self):
        mv2 = self.stichtag_vertrag(option=False, beginn=date(2026, 1, 1), ende=date(2027, 2, 28))
        # 5c-0: Leerstand zaehlt wie steuerfrei -> die zweite Einheit braucht am Stichtag einen steuerpflichtigen Folgevertrag
        self._folgevertrag(mv2, beginn=date(2027, 3, 1), option=True)
        self.freigeben()                          # am 10.03.2027 nicht mehr aktiv -> nicht gemischt
        self.assertEqual(Buchung.objects.filter(steuer_kz=VST).count(), 1)

    def test_objekt_flag_wechselt_nach_freigabe_snapshot_bleibt(self):
        r = self.freigeben()
        self.objekt.umsatzsteuer_pflichtig = False
        self.objekt.save(update_fields=['umsatzsteuer_pflichtig'])
        rechnung_bezahlen(r, ZDATUM, self.user)
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))
        aufwand = Buchung.objects.get(soll_konto__kontonummer='50100')
        self.assertEqual((aufwand.betrag, aufwand.eingangsrechnung_id), (D('1000.00'), r.id))
        r.refresh_from_db()
        self.assertEqual(r.vorsteuer_kz, 'voll')


# ===========================================================================================================
# Phase 2: Bezahlen, Skonto, Gutschrift, Pfade
# ===========================================================================================================
class BezahlenVollTest(VorsteuerBasis):

    def test_bezahlen_aufwand_netto_konten_gehen_auf_null(self):
        r = self.freigeben()
        aufw, kred = rechnung_bezahlen(r, ZDATUM, self.user)
        zeilen = self.zeilen(ohne_text=False)
        self.assertEqual(zeilen[2:], [
            R('50100', '15900', '1000.00', 'festgeschrieben', '2027-04-15', 'KR-2027-00001', 'Zahlung RE-001 / Test GmbH'),
            R('70001', '13600', '1190.00', 'festgeschrieben', '2027-04-15', 'KR-2027-00001', 'Zahlung RE-001 / Test GmbH'),
        ])
        self.assertEqual((self.saldo('15900'), self.saldo('70001'), self.saldo('13600'), self.saldo('1576')),
                         (D('0'), D('0'), D('1190.00'), D('-190.00')))
        r.refresh_from_db()
        self.assertEqual((r.status, r.aufwand_buchung_id, r.buchung_id, r.skonto_genutzt),
                         ('bezahlt', aufw.id, aufw.id, False))
        op = self.op(r)
        self.assertEqual((op.status, op.betrag_offen, op.zahlung_buchung_id), ('bezahlt', D('0.00'), kred.id))
        self.assertEqual(self.alle_mit_eingangsrechnung(r).count(), 4)      # 2 Phase 1 + 2 Phase 2
        self.assertEqual(aufw.eingangsrechnung_id, r.id)

    def test_phase3_bankabgang_unveraendert_brutto(self):
        r = self.freigeben()
        rechnung_bezahlen(r, ZDATUM, self.user)
        r.refresh_from_db()
        b = bank_abgang_buchen(r, self.bank_konto, date(2027, 4, 16), self.user)
        self.assertEqual((b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag, b.status, b.steuer_kz),
                         ('13600', '18000', D('1190.00'), 'festgeschrieben', ''))
        self.assertIsNone(b.eingangsrechnung_id)
        self.assertEqual(self.saldo('13600'), D('0'))

    def test_skonto_2_prozent_teilt_netto_und_vorsteuer(self):
        r = self.freigeben(skonto=('2.00', '23.80'))
        rechnung_bezahlen(r, ZDATUM, self.user)
        t = 'Zahlung RE-001 / Test GmbH'
        self.assertEqual(snapshot()[2:], [
            R('50100', '15900', '980.00', 'festgeschrieben', '2027-04-15', 'KR-2027-00001', t),
            R('70001', '13600', '1166.20', 'festgeschrieben', '2027-04-15', 'KR-2027-00001', t),
            R('70001', '15900', '20.00', 'festgeschrieben', '2027-04-15', 'KR-2027-00001', f'{t} (Skonto netto 20.00)'),
            R('70001', '1576', '3.80', 'festgeschrieben', '2027-04-15', 'KR-2027-00001',
              f'{t} (Skonto Vorsteuer 3.80)', steuer_kz=VST, ust_satz=D('19.00')),
        ])
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))
        # Vorsteuer: 190,00 im Maerz (Freigabe), -3,80 im April (Zahlung)
        monat = lambda m: Buchung.objects.filter(soll_konto__kontonummer='1576', buchungsdatum__month=m) \
            .aggregate(s=Sum('betrag'))['s']
        monat_h = lambda m: Buchung.objects.filter(haben_konto__kontonummer='1576', buchungsdatum__month=m) \
            .aggregate(s=Sum('betrag'))['s']
        self.assertEqual((monat(3), monat_h(4)), (D('190.00'), D('3.80')))
        self.assertEqual(self.saldo('1576'), D('-186.20'))
        r.refresh_from_db()
        self.assertTrue(r.skonto_genutzt)
        self.assertTrue(all(b.eingangsrechnung_id == r.id for b in Buchung.objects.filter(
            buchungsdatum=ZDATUM, soll_konto__kontonummer__in=('50100', '70001'))))
        # Bankabgang bucht nur den Zahlbetrag
        b = bank_abgang_buchen(r, self.bank_konto, date(2027, 4, 16), self.user)
        self.assertEqual(b.betrag, D('1166.20'))
        self.assertEqual(self.saldo('13600'), D('0'))

    def test_skonto_nach_frist_wird_nicht_gezogen(self):
        r = self.freigeben(skonto=('2.00', '23.80'))
        rechnung_bezahlen(r, date(2027, 5, 15), self.user)
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[2:]],
                         [('50100', '15900', '1000.00'), ('70001', '13600', '1190.00')])
        self.assertEqual(self.saldo('1576'), D('-190.00'))

    def test_gutschrift_bezahlen_beine_vertauscht(self):
        r = self.freigeben(gutschrift=True)
        rechnung_bezahlen(r, ZDATUM, self.user)
        t = 'Gutschrift RE-001 / Test GmbH'
        self.assertEqual(snapshot()[2:], [
            R('15900', '50100', '1000.00', 'festgeschrieben', '2027-04-15', 'KR-2027-00001', t),
            R('13600', '70001', '1190.00', 'festgeschrieben', '2027-04-15', 'KR-2027-00001', t),
        ])
        self.assertEqual((self.saldo('15900'), self.saldo('70001'), self.saldo('1576')),
                         (D('0'), D('0'), D('190.00')))

    def test_splits_19_7_bezahlen_aufwand_je_split_netto(self):
        splits = [(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')]
        r = self.freigeben(splits=splits, kz='voll')
        rechnung_bezahlen(r, ZDATUM, self.user)
        self.assertEqual([(z[0], z[1], z[2], z[9]) for z in snapshot()[3:]], [
            ('50100', '15900', '500.00', 'Zahlung RE-001 / Test GmbH (Split 1/2)'),
            ('50200', '15900', '100.00', 'Zahlung RE-001 / Test GmbH (Split 2/2)'),
            ('70001', '13600', '702.00', 'Zahlung RE-001 / Test GmbH'),
        ])
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))
        r.refresh_from_db()
        self.assertEqual(r.aufwand_buchung.betrag, D('500.00'))

    def test_splits_skonto_restcent_auf_groesste_position(self):
        # 2 x 50,00 brutto (19 % / 7 %), Skonto 1,01: je Position HALF_UP 0,51 + 0,51 = 1,02 -> Restcent -0,01 auf Position 1
        splits = [(self.k50100, '50.00', '19.00', '7.98'), (self.k50200, '50.00', '7.00', '3.27')]
        r = self.freigeben(splits=splits, kz='voll', skonto=('1.01', '1.01'))
        rechnung_bezahlen(r, ZDATUM, self.user)
        self.assertEqual([(z[0], z[1], z[2], z[6], z[7]) for z in snapshot()[3:]], [
            ('50100', '15900', '41.60', '', None),
            ('50200', '15900', '46.25', '', None),
            ('70001', '13600', '98.99', '', None),
            ('70001', '15900', '0.90', '', None),
            ('70001', '1576', '0.08', VST, D('19.00')),
            ('70001', '1576', '0.03', VST, D('7.00')),
        ])
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))

    def test_e_banking_op_ausgleich_bucht_aufwand_netto(self):
        from apps.buchhaltung.services.ebanking_buchungs_service import verbuche
        r = self.freigeben()
        k70001 = Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='70001')
        verbuche(self.umsatz('-1190.00'), self.user, gegenkonto=k70001)
        r.refresh_from_db()
        self.assertEqual(r.status, 'bezahlt')
        aufw = r.aufwand_buchung
        self.assertEqual((aufw.soll_konto.kontonummer, aufw.haben_konto.kontonummer, aufw.betrag, aufw.status,
                          aufw.eingangsrechnung_id), ('50100', '15900', D('1000.00'), 'festgeschrieben', r.id))
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))
        self.assertEqual(self.saldo('1576'), D('-190.00'))
        self.assertIsNone(buche_aufwand_aus_schwebe(r, ZDATUM, self.user))     # idempotent

    def test_e_banking_op_ausgleich_splits_netto_je_split(self):
        from apps.buchhaltung.services.ebanking_buchungs_service import verbuche
        splits = [(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')]
        self.freigeben(splits=splits, kz='voll')
        verbuche(self.umsatz('-702.00'), self.user, gegenkonto=Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='70001'))
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[3:]],
                         [('70001', '18000', '702.00'), ('50100', '15900', '500.00'), ('50200', '15900', '100.00')])
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))

    def test_sepa_zahllauf(self):
        r = self.freigeben()
        resp = self.api.post('/api/v1/rechnungen/sepa-export/',
                             {'rechnung_ids': [str(r.id)], 'faelligkeitsdatum': '2027-04-15'}, format='json')
        self.assertEqual(resp.status_code, 200, getattr(resp, 'content', b'')[:300])
        self.assertNotIn('X-Buchungs-Fehler', resp)
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[2:]],
                         [('50100', '15900', '1000.00'), ('70001', '13600', '1190.00')])
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))

    def test_sepa_zahllauf_mit_skonto(self):
        r = self.freigeben(skonto=('2.00', '23.80'))
        resp = self.api.post('/api/v1/rechnungen/sepa-export/',
                             {'rechnung_ids': [str(r.id)], 'faelligkeitsdatum': '2027-04-15'}, format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[2:]],
                         [('50100', '15900', '980.00'), ('70001', '13600', '1166.20'),
                          ('70001', '15900', '20.00'), ('70001', '1576', '3.80')])

    def test_camt_matching(self):
        from apps.buchhaltung.services.camt_matching_service import buche_camt_dbit_kreditor
        r = self.freigeben()
        ku = self.umsatz('-1190.00')
        ergebnis = buche_camt_dbit_kreditor(ku, self.user)
        self.assertTrue(ergebnis['gebucht'])
        self.assertEqual([(z[0], z[1], z[2]) for z in snapshot()[2:]],
                         [('50100', '15900', '1000.00'), ('70001', '13600', '1190.00'), ('13600', '18000', '1190.00')])
        self.assertEqual((self.saldo('15900'), self.saldo('70001'), self.saldo('13600')),
                         (D('0'), D('0'), D('0')))
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'gebucht')

    def test_bezahlen_api(self):
        r = self.freigeben(skonto=('2.00', '23.80'))
        resp = self.api.post(f'/api/v1/rechnungen/{r.id}/bezahlen/', {'buchungsdatum': '2027-04-15'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Buchung.objects.filter(steuer_kz=VST, buchungsdatum=ZDATUM).get().betrag, D('3.80'))


# ===========================================================================================================
# Sperre verbuchter Zeitraeume, fehlendes Konto 1576, Atomaritaet
# ===========================================================================================================
class SperreUndAtomaritaetTest(VorsteuerBasis):

    def _feb_verbuchen(self):
        self.verbuche(FEB_VON, FEB_BIS)         # Nullmeldung schliesst den Zeitraum

    def test_freigabe_in_verbuchtem_zeitraum_400_atomar(self):
        self._feb_verbuchen()
        vorher = Buchung.objects.count()
        r = self.rechnung(datum=date(2027, 2, 10))
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, self.k50100, self.user)
        self.assertIn('abgeschlossen', ' '.join(ctx.exception.messages))
        self.assertEqual(Buchung.objects.count(), vorher)
        self.assertEqual(KreditorOP.objects.count(), 0)
        r.refresh_from_db()
        self.assertEqual((r.status, r.op_buchung_id, r.vorsteuer_kz), ('in_buchhaltung', None, 'voll'))
        # REST: lesbarer 400er, kein 500
        resp = self.api.post(f'/api/v1/rechnungen/{r.id}/freigeben/', {}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('abgeschlossen', resp.data['error'])
        self.assertEqual(Buchung.objects.count(), vorher)
        # anderes Datum im offenen Zeitraum geht
        resp = self.api.post(f'/api/v1/rechnungen/{r.id}/freigeben/', {'buchungsdatum': '2027-03-10'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_freigabe_nicht_in_verbuchtem_zeitraum_ist_erlaubt(self):
        self._feb_verbuchen()
        self.freigeben(kz='nicht', datum=date(2027, 2, 10))
        self.assertEqual(Buchung.objects.filter(buchungsdatum=date(2027, 2, 10)).count(), 1)

    def test_skonto_im_verbuchten_zeitraum_rollt_bezahlen_zurueck(self):
        r = self.freigeben(datum=date(2027, 1, 10), skonto=('2.00', '23.80'), skonto_frist=date(2027, 2, 28))
        self._feb_verbuchen()
        vorher = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            rechnung_bezahlen(r, date(2027, 2, 15), self.user)
        self.assertIn('abgeschlossen', ' '.join(ctx.exception.messages))
        self.assertEqual(snapshot(), vorher)                        # kein Teilzustand
        r.refresh_from_db()
        self.assertEqual((r.status, r.aufwand_buchung_id, r.skonto_genutzt), ('freigegeben', None, False))
        self.assertEqual(self.op(r).status, 'offen')
        # REST
        resp = self.api.post(f'/api/v1/rechnungen/{r.id}/bezahlen/', {'buchungsdatum': '2027-02-15'}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('abgeschlossen', resp.data['error'])
        self.assertEqual(snapshot(), vorher)
        # ohne Skonto (Frist verstrichen) im selben Zeitraum: keine 1576-Buchung -> erlaubt
        Rechnung.objects.filter(pk=r.pk).update(skonto_faellig_bis=date(2027, 2, 1))
        r.refresh_from_db()
        rechnung_bezahlen(r, date(2027, 2, 15), self.user)
        self.assertEqual(Buchung.objects.filter(buchungsdatum=date(2027, 2, 15)).count(), 2)

    def test_camt_skonto_im_gesperrten_zeitraum_umsatz_bleibt_offen(self):
        from apps.buchhaltung.services.camt_matching_service import buche_camt_dbit_kreditor
        r = self.freigeben(datum=date(2027, 1, 10), skonto=('2.00', '23.80'), skonto_frist=date(2027, 2, 28))
        self._feb_verbuchen()
        vorher = snapshot()
        ku = self.umsatz('-1190.00', datum=date(2027, 2, 15))
        with self.assertRaises(ValidationError):
            buche_camt_dbit_kreditor(ku, self.user)
        self.assertEqual(snapshot(), vorher)
        ku.refresh_from_db()
        r.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id, r.status, self.op(r).status),
                         ('importiert', None, 'freigegeben', 'offen'))

    def test_sepa_zahllauf_skonto_gesperrt_meldet_fehler_ohne_buchung(self):
        r = self.freigeben(datum=date(2027, 1, 10), skonto=('2.00', '23.80'), skonto_frist=date(2027, 2, 28))
        self._feb_verbuchen()
        vorher = snapshot()
        resp = self.api.post('/api/v1/rechnungen/sepa-export/',
                             {'rechnung_ids': [str(r.id)], 'faelligkeitsdatum': '2027-02-15'}, format='json')
        self.assertEqual(resp.status_code, 200)
        from apps.buchhaltung.models import SepaZahlungslauf
        self.assertIn('abgeschlossen', ' '.join(SepaZahlungslauf.objects.get().buchungs_fehler))
        self.assertEqual(snapshot(), vorher)
        r.refresh_from_db()
        self.assertEqual(r.status, 'freigegeben')

    def test_konto_1576_fehlt_im_wj_harter_fehler_ohne_teilzustand(self):
        Konto.objects.filter(pk=self.k1576.pk).delete()
        r = self.rechnung()
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, self.k50100, self.user)
        self.assertIn('1576', ctx.exception.message)
        self.assertEqual((Buchung.objects.count(), KreditorOP.objects.count()), (0, 0))
        self.assertFalse(Konto.objects.filter(kontonummer='1576', wirtschaftsjahr=self.wj).exists())   # nichts angelegt
        # 'nicht' braucht 1576 nicht
        r.vorsteuer_kz, r.vorsteuer_betrag = 'nicht', D('0')
        r.save()
        rechnung_freigeben(r, self.k50100, self.user)

    def test_konto_1576_strikt_im_wj_des_buchungsdatums(self):
        wj26 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2026, beginn_monat=1)
        for nr in ('15900', '13600'):
            self._konto(nr, nr, wj=wj26)
        Mietvertrag.objects.update(beginn=date(2026, 1, 1))     # 5c-0: Einheit muss am Stichtag 20.12.2026 steuerpflichtig vermietet sein
        r = self.rechnung(datum=date(2026, 12, 20))            # 1576 existiert nur 2027 -> kein Ausweichen
        with self.assertRaises(ValidationError) as ctx:
            rechnung_freigeben(r, self.k50100, self.user)
        self.assertIn('Wirtschaftsjahr 2026', ctx.exception.message)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_skonto_konto_1576_fehlt_im_zahlungsjahr_rollt_zurueck(self):
        r = self.freigeben(datum=date(2027, 12, 20), skonto=('2.00', '23.80'), skonto_frist=date(2028, 1, 31))
        wj28 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2028, beginn_monat=1)
        for nr in ('15900', '13600'):
            self._konto(nr, nr, wj=wj28)
        vorher = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            rechnung_bezahlen(r, date(2028, 1, 15), self.user)
        self.assertIn('1576', ctx.exception.message)
        self.assertEqual(snapshot(), vorher)
        r.refresh_from_db()
        self.assertEqual((r.status, self.op(r).status), ('freigegeben', 'offen'))


# ===========================================================================================================
# Constraints, Erfassung/REST, Snapshot-Schutz, Reparatur-Command
# ===========================================================================================================
class ConstraintsTest(VorsteuerBasis):

    def _verletzt(self, fn):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                fn()

    def test_vorsteuer_kz_gueltig(self):
        r = self.rechnung(kz='nicht', ust=None)
        self._verletzt(lambda: Rechnung.objects.filter(pk=r.pk).update(vorsteuer_kz='anteilig'))

    def test_ust_nicht_negativ(self):
        r = self.rechnung(kz='nicht', ust=None)
        self._verletzt(lambda: Rechnung.objects.filter(pk=r.pk).update(ust_betrag=D('-1.00')))

    def test_brutto_gleich_netto_plus_ust(self):
        r = self.rechnung(kz='nicht', ust=None)
        self._verletzt(lambda: Rechnung.objects.filter(pk=r.pk).update(ust_betrag=D('190.00'), betrag_brutto=D('1191.00')))
        Rechnung.objects.filter(pk=r.pk).update(ust_betrag=D('190.00'), betrag_brutto=D('1190.00'))   # konsistent: ok
        # Altzeilen: ust_betrag NULL -> beliebige Betraege erlaubt, auch fehlendes Netto
        Rechnung.objects.filter(pk=r.pk).update(ust_betrag=None, betrag_netto=None, betrag_brutto=D('5.00'))

    def test_vorsteuer_betrag_passt_zum_kennzeichen(self):
        r = self.rechnung(kz='nicht', ust='190.00')
        self._verletzt(lambda: Rechnung.objects.filter(pk=r.pk).update(vorsteuer_betrag=D('1.00')))       # nicht => 0
        self._verletzt(lambda: Rechnung.objects.filter(pk=r.pk).update(vorsteuer_kz='voll'))              # voll => = ust
        Rechnung.objects.filter(pk=r.pk).update(vorsteuer_kz='voll', vorsteuer_betrag=D('190.00'))
        self._verletzt(lambda: Rechnung.objects.filter(pk=r.pk).update(ust_betrag=None, betrag_brutto=D('1000.00')))

    def test_split_ust_bereich(self):
        r = self.rechnung(splits=[(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')])
        s = r.splits.first()
        self._verletzt(lambda: RechnungSplitPosition.objects.filter(pk=s.pk).update(ust_betrag=D('-0.01')))
        self._verletzt(lambda: RechnungSplitPosition.objects.filter(pk=s.pk).update(ust_betrag=s.betrag + D('0.01')))
        RechnungSplitPosition.objects.filter(pk=s.pk).update(ust_betrag=None)                               # Altzeile

    def test_buchung_vorsteuer_braucht_eingangsrechnung(self):
        def anlegen(**kw):
            return Buchung.objects.create(
                objekt=self.objekt, betrag=D('1.00'), soll_konto=self.k1576, haben_konto=self.k13600,
                buchungsdatum=date(2027, 3, 1), wirtschaftsjahr=self.wj, status='festgeschrieben',
                steuer_kz=VST, ust_satz=D('19.00'), **kw)
        self._verletzt(anlegen)
        r = self.rechnung()
        anlegen(eingangsrechnung=r)
        # PROTECT: Rechnung mit Buchungen ist nicht loeschbar
        from django.db.models import ProtectedError
        with self.assertRaises((ProtectedError, ValidationError)):
            r.delete()


class ErfassenRestTest(VorsteuerBasis):

    def _body(self, **kw):
        body = {
            'objekt': str(self.objekt.id), 'kreditor': str(self.kreditor.id), 'rechnungsnummer': 'E-1',
            'betrag_netto': '1000.00', 'betrag_brutto': '1190.00', 'mwst_satz': '19.00', 'ust_betrag': '190.00',
            'vorsteuer_kz': 'voll', 'aufwandskonto': str(self.k50100.id), 'rechnungsdatum': '2027-03-10',
        }
        body.update(kw)
        return body

    def test_erfassen_speichert_vorsteuer_felder_und_synchronisiert_betrag(self):
        resp = self.api.post('/api/v1/rechnungen/erfassen/', self._body(), format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        r = Rechnung.objects.get(rechnungsnummer='E-1')
        self.assertEqual((r.vorsteuer_kz, r.ust_betrag, r.vorsteuer_betrag), ('voll', D('190.00'), D('190.00')))
        # Aendern auf 'nicht' setzt den abziehbaren Betrag zurueck
        resp = self.api.post('/api/v1/rechnungen/erfassen/', {'id': str(r.id), 'vorsteuer_kz': 'nicht'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        r.refresh_from_db()
        self.assertEqual((r.vorsteuer_kz, r.vorsteuer_betrag), ('nicht', D('0.00')))

    def test_erfassen_ungueltiges_kennzeichen_und_brutto_netto_ust(self):
        resp = self.api.post('/api/v1/rechnungen/erfassen/', self._body(vorsteuer_kz='anteilig'), format='json')
        self.assertEqual(resp.status_code, 400)
        resp = self.api.post('/api/v1/rechnungen/erfassen/', self._body(betrag_brutto='1191.00'), format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Netto', resp.data['error'])
        resp = self.api.post('/api/v1/rechnungen/erfassen/', self._body(ust_betrag=''), format='json')
        self.assertEqual(resp.status_code, 400)               # 'voll' ohne USt
        self.assertEqual(Rechnung.objects.count(), 0)

    def test_erfassen_splits_mit_satz_und_ust(self):
        resp = self.api.post('/api/v1/rechnungen/erfassen/', self._body(
            betrag_netto='600.00', betrag_brutto='702.00', ust_betrag='102.00', mwst_satz='',
            aufwandskonto='', splits=[
                {'aufwandskonto': str(self.k50100.id), 'betrag': '595.00', 'ust_satz': '19.00', 'ust_betrag': '95.00'},
                {'aufwandskonto': str(self.k50200.id), 'betrag': '107.00', 'ust_satz': '7.00', 'ust_betrag': '7.00'},
            ]), format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        r = Rechnung.objects.get(rechnungsnummer='E-1')
        self.assertEqual([(s.ust_satz, s.ust_betrag) for s in r.splits.all()],
                         [(D('19.00'), D('95.00')), (D('7.00'), D('7.00'))])
        self.assertEqual([(s['ust_satz'], s['ust_betrag']) for s in resp.data['splits']], [('19.00', '95.00'), ('7.00', '7.00')])
        rechnung_freigeben(r, None, self.user)
        self.assertEqual(Buchung.objects.filter(steuer_kz=VST).count(), 2)

    def test_erfassen_split_ust_ausserhalb_des_bereichs_ist_400(self):
        resp = self.api.post('/api/v1/rechnungen/erfassen/', self._body(
            betrag_netto='600.00', betrag_brutto='702.00', ust_betrag='102.00', aufwandskonto='', splits=[
                {'aufwandskonto': str(self.k50100.id), 'betrag': '595.00', 'ust_satz': '19.00', 'ust_betrag': '600.00'},
                {'aufwandskonto': str(self.k50200.id), 'betrag': '107.00', 'ust_satz': '7.00', 'ust_betrag': '7.00'},
            ]), format='json')
        self.assertEqual(resp.status_code, 400)

    def test_nach_freigabe_sind_vorsteuerfelder_fest(self):
        r = self.freigeben()
        for aenderung in ({'vorsteuer_kz': 'nicht'}, {'ust_betrag': '100.00', 'betrag_brutto': '1100.00'},
                          {'betrag_netto': '900.00'}, {'mwst_satz': '7.00'}):
            resp = self.api.post('/api/v1/rechnungen/erfassen/', {'id': str(r.id), **aenderung}, format='json')
            self.assertEqual(resp.status_code, 400, aenderung)
        resp = self.api.post('/api/v1/rechnungen/erfassen/', {'id': str(r.id), 'splits': []}, format='json')
        self.assertEqual(resp.status_code, 400)
        r.refresh_from_db()
        self.assertEqual((r.vorsteuer_kz, r.vorsteuer_betrag, r.ust_betrag), ('voll', D('190.00'), D('190.00')))

    def test_patch_serializer_snapshot_schutz_und_betrag_read_only(self):
        r = self.freigeben()
        resp = self.api.patch(f'/api/v1/rechnungen/{r.id}/', {'vorsteuer_kz': 'nicht'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.api.patch(f'/api/v1/rechnungen/{r.id}/', {'vorsteuer_betrag': '1.00'}, format='json')
        self.assertEqual(resp.status_code, 200)
        r.refresh_from_db()
        self.assertEqual(r.vorsteuer_betrag, D('190.00'))              # read-only: Wert ignoriert
        r2 = self.rechnung(kz='nicht', ust=None)
        resp = self.api.patch(f'/api/v1/rechnungen/{r2.id}/', {'vorsteuer_kz': 'voll'}, format='json')
        self.assertEqual(resp.status_code, 400)                        # 'voll' ohne USt
        resp = self.api.patch(f'/api/v1/rechnungen/{r2.id}/', {'vorsteuer_kz': 'voll', 'ust_betrag': '190.00',
                                                              'betrag_brutto': '1190.00'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        r2.refresh_from_db()
        self.assertEqual((r2.vorsteuer_kz, r2.vorsteuer_betrag), ('voll', D('190.00')))

    def test_legacy_patch_ohne_vorsteuerfelder_unveraendert(self):
        r = self.freigeben(kz='nicht')
        resp = self.api.patch(f'/api/v1/rechnungen/{r.id}/', {'leistungsbeschreibung': 'x'}, format='json')
        self.assertEqual(resp.status_code, 200)


class ReparaturCommandTest(VorsteuerBasis):

    def _wkz_beleg(self, kz):
        r = self.rechnung(kz=kz, ust=None if kz == '' else '190.00', status='wkz_beleg')
        return r

    def test_ohne_angaben_im_ust_objekt_wird_nicht_stillschweigend_freigegeben(self):
        from io import StringIO
        r = self._wkz_beleg('')
        out = StringIO()
        call_command('repariere_wkz_fehlbelege', '--alle', '--commit', stdout=out)
        r.refresh_from_db()
        self.assertEqual((r.status, r.op_buchung_id), ('wkz_beleg', None))
        self.assertEqual(Buchung.objects.count(), 0)
        self.assertIn('ÜBERSPRUNGEN', out.getvalue())
        self.assertIn('Vorsteuer', out.getvalue())
        # Dry-Run meldet es ebenfalls
        out = StringIO()
        call_command('repariere_wkz_fehlbelege', '--alle', stdout=out)
        self.assertIn('ÜBERSPRUNGEN', out.getvalue())

    def test_mit_entscheidung_wird_freigegeben(self):
        from io import StringIO
        r = self._wkz_beleg('voll')
        out = StringIO()
        call_command('repariere_wkz_fehlbelege', '--alle', '--commit', stdout=out)
        r.refresh_from_db()
        self.assertEqual(r.status, 'freigegeben')
        self.assertEqual(Buchung.objects.filter(eingangsrechnung=r).count(), 2)

    def test_gesperrter_zeitraum_laesst_status_unveraendert(self):
        from io import StringIO
        self.verbuche(FEB_VON, FEB_BIS)
        r = self._wkz_beleg('voll')
        Rechnung.objects.filter(pk=r.pk).update(rechnungsdatum=date(2027, 2, 10))
        out = StringIO()
        call_command('repariere_wkz_fehlbelege', '--alle', '--commit', stdout=out)
        r.refresh_from_db()
        self.assertEqual((r.status, r.op_buchung_id), ('wkz_beleg', None))     # atomar zurueckgerollt
        self.assertIn('FEHLER', out.getvalue())


class VorsteuerServiceUnitTest(VorsteuerBasis):

    def test_vorsteuer_aktiv(self):
        self.assertTrue(vorsteuer_service.vorsteuer_aktiv(self.objekt))
        self.objekt.umsatzsteuer_pflichtig = False
        self.assertFalse(vorsteuer_service.vorsteuer_aktiv(self.objekt))
        self.assertFalse(vorsteuer_service.vorsteuer_aktiv(None))
        self.objekt.umsatzsteuer_pflichtig = True
        self.objekt.objekt_typ = 'WEG'
        self.assertFalse(vorsteuer_service.vorsteuer_aktiv(self.objekt))
        self.objekt.objekt_typ = 'SEV'
        self.assertTrue(vorsteuer_service.vorsteuer_aktiv(self.objekt))

    def test_verteile_skonto_einzelposition_ist_halfup_formel(self):
        pos = [vorsteuer_service.Position(0, None, D('1190.00'), D('190.00'), D('19.00'), False)]
        a, = vorsteuer_service.verteile_skonto(pos, D('23.80'))
        self.assertEqual((a.brutto, a.ust, a.netto), (D('23.80'), D('3.80'), D('20.00')))
        a, = vorsteuer_service.verteile_skonto(pos, D('10.00'))          # 10 x 190 / 1190 = 1,5966 -> 1,60
        self.assertEqual((a.ust, a.netto), (D('1.60'), D('8.40')))

    def test_verteile_skonto_ungueltig(self):
        pos = [vorsteuer_service.Position(0, None, D('100.00'), D('19.00'), D('19.00'), False)]
        with self.assertRaises(ValidationError):
            vorsteuer_service.verteile_skonto(pos, D('100.00'))


class ResetUndPurgeTest(VorsteuerBasis):
    """Buchung.eingangsrechnung ist PROTECT: Test-Reset und Purge muessen den Verweis zuerst loesen."""

    def _bestand(self):
        r = self.freigeben(skonto=('2.00', '23.80'))
        rechnung_bezahlen(r, ZDATUM, self.user)
        self.assertEqual(Buchung.objects.filter(eingangsrechnung__isnull=False).count(), 6)

    def test_reset_testdaten(self):
        self._bestand()
        self.user.email = 'p.maurer@demme-immobilien.de'
        self.user.save(update_fields=['email'])
        resp = self.api.post('/api/v1/reset-testdaten/')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual((Rechnung.objects.count(), Buchung.objects.count(), KreditorOP.objects.count()), (0, 0, 0))

    def test_rechnungen_purge(self):
        self._bestand()
        call_command('rechnungen_purge', '--force', stdout=__import__('io').StringIO())
        self.assertEqual((Rechnung.objects.count(), Buchung.objects.count(), KreditorOP.objects.count()), (0, 0, 0))


class BuchungApiGuardTest(VorsteuerBasis):
    """Die generische Buchungs-API darf weder 'eingangsrechnung' noch den Schluessel 'vorsteuer' vergeben."""

    def test_steuerschluessel_vorsteuer_ueber_buchungs_api_abgelehnt(self):
        resp = self.api.post('/api/v1/buchungen/', {
            'betrag': '19.00', 'buchungsdatum': '2027-03-10', 'beschreibung': 'x', 'steuer_kz': 'vorsteuer',
            'objekt': str(self.objekt.pk), 'soll_konto': str(self.k1576.pk), 'haben_konto': str(self.k13600.pk),
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('steuer_kz', resp.json())
        self.assertFalse(Buchung.objects.filter(steuer_kz='vorsteuer').exists())
