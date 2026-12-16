"""
Stufe 5b-1b: Storno der Freigabe (Rechnungen mit Vorsteuer), GoBD-Guards, Sperren (Ausbuchung, Kreditor-Vortrag,
Reparatur-Command) und Factur-X-USt-Betrag.

Zahlenbasis wie 5b-1a: 1000,00 netto + 19 % = 1190,00 brutto (USt 190,00). Objekt: ZH mit Umsatzsteuer, Wirtschaftsjahr 2027,
Konto 1576 vorhanden (``VorsteuerBasis``). Die Regel F8 (WEG/Altbestand unveraendert) sichert ``test_f8_charakterisierung``.
"""
import shutil
import tempfile
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import SimpleTestCase

from apps.buchhaltung.models import Buchung, Buchungsart, ImportOrdnerEinstellung, KreditorOP
from apps.buchhaltung.services import kreditor_ausbuchung_service
from apps.buchhaltung.services.jahresabrechnung import kreditor_vortrag_service
from apps.buchhaltung.services.ust_voranmeldung_sperre_service import UStZeitraumGesperrt
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.ust_va_hilfen import FEB_BIS, FEB_VON
from apps.konten.models import Konto
from apps.objekte.models import Objekt, Wirtschaftsjahr
from apps.personen.models import Mietvertrag
from apps.rechnungen.models import Rechnung, Verarbeitungslog
from apps.rechnungen.services import invoice_parser, vorsteuer_service
from apps.rechnungen.services.rechnung_op_service import rechnung_freigeben
from apps.rechnungen.services.rechnung_storno_service import RechnungStornoKonflikt, storniere_rechnung_freigabe
from apps.rechnungen.services.rechnung_zahlung_service import bank_abgang_buchen, rechnung_bezahlen
from apps.rechnungen.services.verarbeitung import verarbeite_datei
from apps.rechnungen.tests.test_facturx_parser import VERKAEUFER_VOLL, ZAHLUNGSMITTEL, _xml
from apps.rechnungen.tests.test_f8_charakterisierung import snapshot
from apps.rechnungen.tests.test_vorsteuer_kreditor import RDATUM, VST, ZDATUM, VorsteuerBasis

try:
    import pymupdf
except ImportError:                                   # pragma: no cover
    import fitz as pymupdf

GRUND = 'Erfassungsfehler: falscher Kreditor'


class StornoBasis(VorsteuerBasis):

    def storno(self, r, grund=GRUND):
        return storniere_rechnung_freigabe(r, grund, self.user)

    def api_storno(self, r, grund=GRUND):
        body = {} if grund is None else {'grund': grund}
        return self.api.post(f'/api/v1/rechnungen/{r.id}/stornieren-freigabe/', body, format='json')

    @property
    def ba_sto(self):
        return Buchungsart.objects.get(nr='098')

    def feb_freigeben(self, **kw):
        return self.freigeben(datum=date(2027, 2, 10), **kw)

    def wj_2026(self):
        """Wirtschaftsjahr 2026 mit allen Konten, die Freigabe/Storno braucht."""
        wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2026, beginn_monat=1)
        for nr, name in (('15900', 'Schwebende ER'), ('13600', 'Zahlungsausgang'), ('50100', 'Hauswart'),
                         ('1576', 'Vorsteuer')):
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=name, kontoart='standard')
        return wj


# ===========================================================================================================
# Storno der Freigabe
# ===========================================================================================================
class StornoFreigabeTest(StornoBasis):

    def test_storno_unbezahlt_saldiert_alle_beine(self):
        r = self.freigeben()
        gegen = self.storno(r)
        self.assertEqual(len(gegen), 2)
        self.assertEqual(self.zeilen(), [
            ('15900', '70001', '1000.00', 'storniert', '2027-03-10', 'ER-2027-00001', '', None, None),
            ('1576', '70001', '190.00', 'storniert', '2027-03-10', 'ER-2027-00001', VST, D('19.00'), None),
            ('70001', '15900', '1000.00', 'festgeschrieben', '2027-03-10', 'ER-2027-00001', '', None, self.ba_sto.id),
            ('70001', '1576', '190.00', 'festgeschrieben', '2027-03-10', 'ER-2027-00001', VST, D('19.00'),
             self.ba_sto.id),
        ])
        self.assertEqual((self.saldo('15900'), self.saldo('70001'), self.saldo('1576')), (D('0'), D('0'), D('0')))
        r.refresh_from_db()
        self.assertEqual(r.status, 'storniert')
        op = self.op(r)
        self.assertEqual((op.status, op.betrag_offen, op.betrag_ursprung), ('storniert', D('0.00'), D('1190.00')))

    def test_gegenbuchungen_tragen_verweise_und_erben_den_schluessel(self):
        r = self.freigeben()
        self.storno(r)
        for orig in Buchung.objects.filter(storno_von__isnull=True):
            gegen = Buchung.objects.get(storno_von=orig)
            self.assertEqual(gegen.eingangsrechnung_id, r.id)
            self.assertEqual((gegen.steuer_kz, gegen.ust_satz), (orig.steuer_kz, orig.ust_satz))
            self.assertEqual((gegen.buchungsdatum, gegen.belegnr, gegen.betrag), (orig.buchungsdatum, orig.belegnr, orig.betrag))
            self.assertEqual((gegen.soll_konto_id, gegen.haben_konto_id), (orig.haben_konto_id, orig.soll_konto_id))
            self.assertEqual((gegen.status, gegen.erstellt_von_id, gegen.buchungsart.nr),
                             ('festgeschrieben', self.user.id, '098'))
            self.assertTrue(gegen.buchungstext.startswith('Storno: '))
            self.assertIn(GRUND, gegen.buchungstext)
        self.assertEqual(Buchung.objects.filter(eingangsrechnung=r).count(), 4)

    def test_protokoll_und_rueckgabeobjekt(self):
        r = self.freigeben()
        self.storno(r)
        self.assertEqual(r.status, 'storniert')                     # uebergebenes Objekt ist aktualisiert
        log = Verarbeitungslog.objects.get(rechnung=r, aktion='Freigabe storniert')
        self.assertIn(GRUND, log.details)

    def test_originaldatum_nicht_heute(self):
        r = self.freigeben(datum=date(2027, 1, 20))
        self.storno(r)
        self.assertEqual(set(Buchung.objects.values_list('buchungsdatum', flat=True)), {date(2027, 1, 20)})
        self.assertEqual(r.rechnungsdatum, RDATUM)                  # nur zur Klarheit: Buchungsdatum != Rechnungsdatum

    def test_splits_je_satz_ein_gegenbein(self):
        splits = [(self.k50100, '595.00', '19.00', '95.00'), (self.k50200, '107.00', '7.00', '7.00')]
        r = self.freigeben(splits=splits, kz='voll')
        gegen = self.storno(r)
        self.assertEqual(len(gegen), 3)
        self.assertEqual((self.saldo('15900'), self.saldo('70001'), self.saldo('1576')), (D('0'), D('0'), D('0')))
        self.assertEqual(sorted(b.ust_satz for b in gegen if b.steuer_kz == VST), [D('7.00'), D('19.00')])
        self.assertEqual(self.op(r).status, 'storniert')

    def test_gutschrift_storno(self):
        r = self.freigeben(gutschrift=True)
        gegen = self.storno(r)
        self.assertEqual(len(gegen), 2)
        self.assertEqual((self.saldo('15900'), self.saldo('70001'), self.saldo('1576')), (D('0'), D('0'), D('0')))
        # Gegenbuchung einer Gutschrift: Beine des Originals (Soll 70001) wieder vertauscht
        netto = [b for b in gegen if not b.steuer_kz][0]
        self.assertEqual((netto.soll_konto.kontonummer, netto.haben_konto.kontonummer), ('15900', '70001'))
        op = self.op(r)
        self.assertEqual((op.status, op.betrag_offen, op.betrag_ursprung), ('storniert', D('0.00'), D('-1190.00')))

    def test_stornierte_rechnung_ist_nicht_mehr_bezahlbar_oder_freigebbar(self):
        r = self.freigeben()
        self.storno(r)
        with self.assertRaises(ValidationError):
            rechnung_bezahlen(r, ZDATUM, self.user)
        with self.assertRaises(ValidationError):
            rechnung_freigeben(r, self.k50100, self.user)
        resp = self.api.post(f'/api/v1/rechnungen/{r.id}/ablehnen/', {'begruendung': 'x'}, format='json')
        self.assertEqual(resp.status_code, 400)                      # Status darf nicht auf 'abgelehnt' kippen
        r.refresh_from_db()
        self.assertEqual(r.status, 'storniert')

    def test_vorsteuer_felder_bleiben_nach_storno_fest(self):
        r = self.freigeben()
        self.storno(r)
        r.refresh_from_db()
        self.assertEqual((r.vorsteuer_kz, r.vorsteuer_betrag, r.ust_betrag), ('voll', D('190.00'), D('190.00')))
        with self.assertRaises(ValidationError):
            vorsteuer_service.pruefe_vorsteuer_nach_freigabe_unveraendert(r, {'ust_betrag': D('1.00')})

    def test_kz66_der_auswertung_saldiert_sich(self):
        """Das 1576-Gegenbein erbt den Schluessel 'vorsteuer' und die Zeitraumzuordnung des Originals."""
        from apps.buchhaltung.services.ust_voranmeldung_service import werte_aus
        r = self.freigeben(datum=date(2027, 2, 10))
        self.storno(r)
        a = werte_aus([self.objekt], FEB_VON, FEB_BIS)
        self.assertEqual(r.status, 'storniert')
        eigene = [z for z in a.zeilen if z.kz == '66' and z.art == 'kennzahl']
        self.assertEqual([z.steuer for z in eigene], [D('0.00')])    # (bis 5b-2 ohnehin 0; hier kein Abbruch durch Storno)


class StornoResetTest(StornoBasis):
    """Storno-Gegenbuchungen tragen eingangsrechnung (PROTECT) und storno_von: Test-Reset und Purge muessen sie loswerden."""

    def _bestand(self):
        r = self.freigeben()
        self.storno(r)
        self.assertEqual(Buchung.objects.count(), 4)

    def test_reset_testdaten(self):
        self._bestand()
        self.user.email = 'p.maurer@demme-immobilien.de'
        self.user.save(update_fields=['email'])
        resp = self.api.post('/api/v1/reset-testdaten/')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual((Rechnung.objects.count(), Buchung.objects.count(), KreditorOP.objects.count()), (0, 0, 0))

    def test_rechnungen_purge(self):
        self._bestand()
        call_command('rechnungen_purge', '--force', stdout=StringIO())
        self.assertEqual((Rechnung.objects.count(), Buchung.objects.count(), KreditorOP.objects.count()), (0, 0, 0))


class StornoVerweigertTest(StornoBasis):

    def _unveraendert(self, vorher, r=None):
        self.assertEqual(snapshot(), vorher)
        if r is not None:
            r.refresh_from_db()
            self.assertEqual(r.status, 'freigegeben' if r.status != 'bezahlt' else 'bezahlt')

    def test_ohne_grund_ist_fehler(self):
        r = self.freigeben()
        vorher = snapshot()
        for grund in (None, '', '   '):
            with self.assertRaises(ValidationError) as ctx:
                storniere_rechnung_freigabe(r, grund, self.user)
            self.assertIn('Begründung', ctx.exception.message)
        self.assertEqual(snapshot(), vorher)
        r.refresh_from_db()
        self.assertEqual((r.status, self.op(r).status), ('freigegeben', 'offen'))
        resp = self.api_storno(r, grund=None)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Begründung', resp.data['error'])
        self.assertEqual(snapshot(), vorher)

    def test_bezahlte_rechnung_400_korrektur_per_gutschrift(self):
        r = self.freigeben()
        rechnung_bezahlen(r, ZDATUM, self.user)
        vorher = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            self.storno(r)
        self.assertIn('Gutschrift', ctx.exception.message)
        self.assertEqual(snapshot(), vorher)
        resp = self.api_storno(r)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Gutschrift', resp.data['error'])
        r.refresh_from_db()
        self.assertEqual(r.status, 'bezahlt')
        self.assertEqual(self.op(r).status, 'bezahlt')

    def test_bezahlt_ueber_e_banking_ausgleich_400(self):
        from apps.buchhaltung.services.ebanking_buchungs_service import verbuche
        r = self.freigeben()
        verbuche(self.umsatz('-1190.00'), self.user,
                 gegenkonto=Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='70001'))
        vorher = snapshot()
        with self.assertRaises(ValidationError):
            self.storno(r)
        self.assertEqual(snapshot(), vorher)

    def test_op_ausgebucht_oder_vorgetragen_oder_teilbezahlt_400(self):
        for aenderung in ({'status': 'ausgebucht'}, {'status': 'teilbezahlt'}, {'betrag_offen': D('1000.00')}):
            r = self.freigeben()
            KreditorOP.objects.filter(rechnung=r).update(**aenderung)
            vorher = snapshot()
            with self.assertRaises(ValidationError):
                self.storno(r)
            self.assertEqual(snapshot(), vorher, aenderung)
            r.refresh_from_db()
            self.assertEqual(r.status, 'freigegeben')

    def test_nicht_und_altrechnung_kein_storno_service(self):
        for kz in ('nicht', ''):
            r = self.freigeben(kz='nicht')
            if kz == '':
                Rechnung.objects.filter(pk=r.pk).update(vorsteuer_kz='')       # Altrechnung wie vor 5b
                r.refresh_from_db()
            vorher = snapshot()
            with self.assertRaises(ValidationError) as ctx:
                self.storno(r)
            self.assertIn('Kein Storno-Service', ctx.exception.message)
            self.assertIn('WEG-/Altbestand', ctx.exception.message)
            resp = self.api_storno(r)
            self.assertEqual(resp.status_code, 400)
            self.assertIn('Kein Storno-Service', resp.data['error'])
            self.assertEqual(snapshot(), vorher)
            r.refresh_from_db()
            self.assertEqual(r.status, 'freigegeben')

    def test_weg_rechnung_kein_storno_service(self):
        objekt = Objekt.objects.create(
            bezeichnung='WEG Z', objektnummer='WZ1', objekt_typ='WEG', strasse='S 1', plz='60000', ort='O',
            verwaltung_seit=date(2020, 1, 1), umsatzsteuer_pflichtig=False)
        wj = Wirtschaftsjahr.objects.create(objekt=objekt, jahr=2027, beginn_monat=1)
        for nr, name in (('15900', 'S'), ('13600', 'Z'), ('50100', 'A')):
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=name, kontoart='standard')
        r = self.rechnung(kz='', ust=None, objekt=objekt)
        rechnung_freigeben(r, Konto.objects.get(wirtschaftsjahr=wj, kontonummer='50100'), self.user)
        vorher = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            self.storno(r)
        self.assertIn('Kein Storno-Service', ctx.exception.message)
        self.assertEqual(self.api_storno(r).status_code, 400)
        self.assertEqual(snapshot(), vorher)

    def test_falscher_status_400(self):
        r = self.rechnung()                                  # nicht freigegeben (in_buchhaltung)
        with self.assertRaises(ValidationError) as ctx:
            self.storno(r)
        self.assertIn('kann nicht storniert werden', ctx.exception.message)
        self.assertEqual(Buchung.objects.count(), 0)

    def test_doppelter_storno_ist_konflikt(self):
        r = self.freigeben()
        self.storno(r)
        anzahl = Buchung.objects.count()
        with self.assertRaises(RechnungStornoKonflikt):
            self.storno(r)
        self.assertEqual(Buchung.objects.count(), anzahl)
        resp = self.api_storno(r)
        self.assertEqual(resp.status_code, 409)
        self.assertIn('bereits storniert', resp.data['error'])
        self.assertEqual(Buchung.objects.count(), anzahl)

    def test_wirtschaftsjahr_geschlossen_harter_fehler_nichts_angelegt(self):
        r = self.freigeben()
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        vorher = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            self.storno(r)
        self.assertIn('abgeschlossen', ctx.exception.message)
        self.assertEqual(snapshot(), vorher)
        r.refresh_from_db()
        self.assertEqual((r.status, self.op(r).status), ('freigegeben', 'offen'))
        resp = self.api_storno(r)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('abgeschlossen', resp.data['error'])

    def test_wirtschaftsjahr_des_originaldatums_fehlt_harter_fehler(self):
        r = self.freigeben()
        Wirtschaftsjahr.objects.filter(pk=self.wj.pk).update(jahr=2028)       # 2027 existiert nicht mehr
        vorher = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            self.storno(r)
        self.assertIn('Wirtschaftsjahr 2027', ctx.exception.message)
        self.assertEqual(snapshot(), vorher)

    def test_konto_fehlt_im_wirtschaftsjahr_des_originaldatums(self):
        """Die Gegenbuchung nimmt das gleichnamige Konto STRIKT im Wirtschaftsjahr des Originaldatums (kein Fallback)."""
        r = self.freigeben()
        wj28 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2028, beginn_monat=1)
        fremd = Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='15900X', kontoname='S', kontoart='standard')
        # Altdaten-Fall: ein Bein haengt an einem Konto eines anderen Wirtschaftsjahres, das es im Jahr 2027 nicht gibt
        Buchung.objects.filter(pk=r.op_buchung_id).update(soll_konto=fremd)
        vorher = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            self.storno(r)
        self.assertIn('15900X', ctx.exception.message)
        self.assertIn('Wirtschaftsjahr 2027', ctx.exception.message)
        self.assertEqual(snapshot(), vorher)
        r.refresh_from_db()
        self.assertEqual((r.status, self.op(r).status), ('freigegeben', 'offen'))

    def test_folgebuchungen_vorhanden_400(self):
        """Weitere Buchungen mit eingangsrechnung (hier ein Fremdling) verhindern den Storno."""
        r = self.freigeben()
        Buchung.objects.create(
            objekt=self.objekt, soll_konto=self.k15900, haben_konto=self.k13600, betrag=D('1.00'),
            buchungsdatum=ZDATUM, belegnr='KR-X', status='festgeschrieben', eingangsrechnung=r)
        vorher = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            self.storno(r)
        self.assertIn('weitere Buchungen', ctx.exception.message)
        self.assertEqual(snapshot(), vorher)

    def test_rest_ohne_berechtigung_403(self):
        from django.contrib.auth import get_user_model
        r = self.freigeben()
        fremd = get_user_model().objects.create_user('fremd', password='x')
        self.api.force_authenticate(fremd)
        vorher = snapshot()
        resp = self.api_storno(r)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(snapshot(), vorher)


class StornoUstSperreTest(StornoBasis):

    def _feb_verbuchen(self):
        return self.verbuche(FEB_VON, FEB_BIS)

    def test_originaldatum_im_verbuchten_zeitraum_400_atomar_dann_nach_va_storno_moeglich(self):
        r = self.feb_freigeben()
        va = self._feb_verbuchen()
        vorher = snapshot()
        with self.assertRaises(UStZeitraumGesperrt) as ctx:
            self.storno(r)
        self.assertIn('Voranmeldung stornieren', ctx.exception.message)
        self.assertEqual(snapshot(), vorher)                          # nichts angelegt, Originale unveraendert
        r.refresh_from_db()
        self.assertEqual((r.status, self.op(r).status), ('freigegeben', 'offen'))
        resp = self.api_storno(r)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('abgeschlossen', resp.data['error'])
        self.assertEqual(snapshot(), vorher)
        # Voranmeldung stornieren -> Zeitraum wieder offen -> Rechnungs-Storno geht
        self.storniere(va)
        gegen = self.storno(r)
        self.assertEqual(len(gegen), 2)
        self.assertEqual({b.buchungsdatum for b in gegen}, {date(2027, 2, 10)})
        self.assertEqual((self.saldo('15900'), self.saldo('70001'), self.saldo('1576')), (D('0'), D('0'), D('0')))

    def test_zeitraumsperre_in_buchung_save_bleibt_zweite_sicherung(self):
        """Selbst ohne die Vorpruefung wuerde Buchung.save das 1576-Gegenbein im gesperrten Zeitraum ablehnen."""
        r = self.feb_freigeben()
        self._feb_verbuchen()
        vorher = snapshot()
        with patch('apps.rechnungen.services.rechnung_storno_service._pruefe_ust_zeitraum'):
            with self.assertRaises(UStZeitraumGesperrt):
                self.storno(r)
        self.assertEqual(snapshot(), vorher)                          # atomar: auch das Netto-Gegenbein ist weg
        r.refresh_from_db()
        self.assertEqual((r.status, self.op(r).status), ('freigegeben', 'offen'))

    def test_anderer_zeitraum_ist_nicht_betroffen(self):
        r = self.freigeben(datum=date(2027, 3, 10))
        self._feb_verbuchen()
        self.storno(r)
        self.assertEqual(r.status, 'storniert')


class StornoZeitraumTest(StornoBasis):

    def test_konten_strikt_im_wj_des_originaldatums_nicht_im_heutigen(self):
        wj26 = self.wj_2026()
        Mietvertrag.objects.update(beginn=date(2026, 1, 1))     # 5c-0: Einheit muss am Stichtag 20.12.2026 steuerpflichtig vermietet sein
        r = self.freigeben(datum=date(2026, 12, 20))
        gegen = self.storno(r)
        for b in gegen:
            self.assertEqual(b.buchungsdatum, date(2026, 12, 20))
            self.assertEqual(b.wirtschaftsjahr_id, wj26.id)
            self.assertEqual(b.soll_konto.wirtschaftsjahr_id, wj26.id)
            self.assertEqual(b.haben_konto.wirtschaftsjahr_id, wj26.id)
        self.assertEqual((self.saldo('15900'), self.saldo('1576'), self.saldo('70001')), (D('0'), D('0'), D('0')))


# ===========================================================================================================
# GoBD-Guards auf generische Buchungs-Endpunkte
# ===========================================================================================================
class BuchungGuardTest(StornoBasis):

    def _pruefe_gesperrt(self, buchung, storno_text=True):
        base = f'/api/v1/buchungen/{buchung.id}/'
        antworten = {
            'stornieren': self.api.post(base + 'stornieren/', {}, format='json'),
            'neu-buchen': self.api.post(base + 'neu-buchen/', {}, format='json'),
            'put': self.api.put(base, {'betrag': '1.00'}, format='json'),
            'patch': self.api.patch(base, {'buchungstext': 'x'}, format='json'),
            'delete': self.api.delete(base),
        }
        for name, resp in antworten.items():
            self.assertEqual(resp.status_code, 400, (name, buchung.buchungstext, getattr(resp, 'data', None)))
            if name == 'stornieren' and not storno_text:
                continue                      # bereits stornierte Buchung: der generische Storno meldet das zuerst
            self.assertIn('Eingangsrechnung mit Vorsteuer', resp.data['error'], name)
            self.assertIn('nur über die Rechnung bearbeiten/stornieren', resp.data['error'], name)

    def test_phase1_aufwand_skonto_alle_gesperrt(self):
        r = self.freigeben(skonto=('2.00', '23.80'))
        rechnung_bezahlen(r, ZDATUM, self.user)
        beine = list(Buchung.objects.filter(eingangsrechnung=r))
        self.assertEqual(len(beine), 6)            # 2 Phase 1 + Aufwand + Kreditor + Skonto netto + Skonto 1576
        vorher = snapshot()
        for b in beine:
            self._pruefe_gesperrt(b)
        self.assertEqual(snapshot(), vorher)
        self.assertEqual(Buchung.objects.count(), 6)

    def test_storno_gegenbuchungen_gesperrt(self):
        r = self.freigeben()
        gegen = self.storno(r)
        vorher = snapshot()
        for b in gegen:
            self._pruefe_gesperrt(b)
        for orig in Buchung.objects.filter(storno_von__isnull=True):        # stornierte Originale ebenso
            self._pruefe_gesperrt(orig, storno_text=False)
        self.assertEqual(snapshot(), vorher)

    def test_bank_buchung_phase3_bleibt_wie_bisher_generisch_stornierbar(self):
        """Phase 3 (Bankabgang) traegt keine eingangsrechnung und ist vom Guard nicht betroffen."""
        r = self.freigeben()
        rechnung_bezahlen(r, ZDATUM, self.user)
        bank = bank_abgang_buchen(r, self.bankkonto_sachkonto(), ZDATUM, self.user)
        self.assertIsNone(bank.eingangsrechnung_id)
        resp = self.api.post(f'/api/v1/buchungen/{bank.id}/stornieren/', {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)

    def bankkonto_sachkonto(self):
        return Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='18000')

    def test_buchungen_ohne_eingangsrechnung_unveraendert(self):
        """Eine gewoehnliche Buchung (auch im selben Objekt/Konto 15900) bleibt wie bisher bearbeitbar/stornierbar."""
        b = Buchung.objects.create(
            objekt=self.objekt, soll_konto=self.k50100, haben_konto=self.k13600, betrag=D('5.00'),
            buchungsdatum=ZDATUM, belegnr='X-1', status='entwurf')
        self.assertEqual(self.api.patch(f'/api/v1/buchungen/{b.id}/', {'buchungstext': 'ok'}, format='json').status_code, 200)
        self.assertEqual(self.api.delete(f'/api/v1/buchungen/{b.id}/').status_code, 204)

    def test_ebanking_storno_der_bank_buchung_p2d_verhalten_dokumentiert(self):
        """E-Banking-Ausgleich gegen 70001 (P2d) + E-Banking-Storno der Bankbuchung: unveraendertes Verhalten.

        Der Storno dreht NUR die Bankbuchung; Aufwand-Buchung (netto), Rechnung ('bezahlt') und OP ('bezahlt') bleiben —
        wie bei Rechnungen ohne Vorsteuer. Die 1576-Buchung bleibt unberuehrt.
        """
        from apps.buchhaltung.services.ebanking_buchungs_service import storniere, verbuche
        r = self.freigeben()
        ku = self.umsatz('-1190.00')
        verbuche(ku, self.user, gegenkonto=Konto.objects.get(wirtschaftsjahr=self.wj, kontonummer='70001'))
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')
        bank = ku.buchung
        self.assertIsNone(bank.eingangsrechnung_id)
        with patch('apps.buchhaltung.services.ebanking_buchungs_service.timezone') as tz:
            tz.now.return_value = __import__('datetime').datetime(2027, 5, 2, 10, 0)
            storniere(ku, 'Fehlbuchung', self.user)
        bank.refresh_from_db()
        self.assertEqual(bank.status, 'storniert')
        r.refresh_from_db()
        self.assertEqual((r.status, self.op(r).status), ('bezahlt', 'bezahlt'))
        self.assertEqual(self.saldo('1576'), D('-190.00'))
        self.assertEqual(self.saldo('15900'), D('0'))
        # Der Rechnungs-Storno bleibt danach verweigert (bezahlt): Korrektur per Gutschrift
        with self.assertRaises(ValidationError):
            self.storno(r)


# ===========================================================================================================
# Sperren: Ausbuchung, Kreditor-Vortrag, Reparatur-Command
# ===========================================================================================================
class AusbuchungSperreTest(StornoBasis):

    def _ausbuchen(self, ops, datum='2027-12-31'):
        return kreditor_ausbuchung_service.ausbuchen(
            objekt=self.objekt, op_nummern=[o.op_nummer for o in ops], gegenkonto=self.k50200,
            buchungsdatum=datum, user=self.user)

    def test_ausbuchung_voll_gesperrt_nichts_gebucht(self):
        r = self.freigeben()
        op = self.op(r)
        vorher = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            self._ausbuchen([op])
        self.assertIn('Ausbuchung bei Rechnungen mit Vorsteuer noch nicht unterstützt', ctx.exception.message)
        self.assertIn('§ 17 Abs. 2 Nr. 1 UStG', ctx.exception.message)
        self.assertEqual(snapshot(), vorher)
        op.refresh_from_db()
        self.assertEqual((op.status, op.betrag_offen), ('offen', D('1190.00')))

    def test_ausbuchung_batch_mit_einem_voll_op_bricht_ganz_ab(self):
        r_nicht = self.freigeben(kz='nicht')
        r_voll = self.freigeben()
        vorher = snapshot()
        with self.assertRaises(ValidationError):
            self._ausbuchen([self.op(r_nicht), self.op(r_voll)])
        self.assertEqual(snapshot(), vorher)
        self.assertEqual(self.op(r_nicht).status, 'offen')

    def test_ausbuchung_api_400(self):
        r = self.freigeben()
        resp = self.api.post('/api/v1/e-banking/kreditor-ops/ausbuchen/', {
            'objekt': str(self.objekt.id), 'op_nummern': [self.op(r).op_nummer], 'gegenkonto': str(self.k50200.id),
            'buchungsdatum': '2027-12-31'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('Vorsteuer', resp.data['error'])

    def test_ausbuchung_nicht_und_altrechnung_unveraendert(self):
        for kz in ('nicht', ''):
            r = self.freigeben(kz='nicht')
            if kz == '':
                Rechnung.objects.filter(pk=r.pk).update(vorsteuer_kz='')
            op = self.op(r)
            ergebnis = self._ausbuchen([op])
            self.assertEqual(ergebnis['anzahl'], 1)
            op.refresh_from_db()
            self.assertEqual((op.status, op.betrag_offen), ('ausgebucht', D('0.00')))
        b = Buchung.objects.filter(beleg_referenz__startswith='KREDITOR-OP-AUSBUCHUNG')
        self.assertEqual(b.count(), 2)
        self.assertEqual(set(b.values_list('betrag', flat=True)), {D('1190.00')})
        self.assertFalse(b.filter(eingangsrechnung__isnull=False).exists())


class VortragSperreTest(StornoBasis):

    def setUp(self):
        super().setUp()
        self.wj28 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2028, beginn_monat=1, vorjahr=self.wj)
        Konto.objects.create(wirtschaftsjahr=self.wj28, kontonummer='15900', kontoname='Schwebende ER',
                             kontoart='standard')
        self.ja = SimpleNamespace(status='entwurf', wirtschaftsjahr=self.wj, objekt=self.objekt)

    def _nicht_festschreiben(self, r):
        Buchung.objects.filter(pk=r.op_buchung_id).update(status='festgeschrieben')

    def test_voll_op_wird_uebersprungen_uebrige_laufen_unveraendert(self):
        r_nicht = self.freigeben(kz='nicht')
        self._nicht_festschreiben(r_nicht)
        r_voll = self.freigeben()
        op_nicht, op_voll = self.op(r_nicht), self.op(r_voll)
        vorher = Buchung.objects.count()
        ergebnis = kreditor_vortrag_service.vortrage_kreditor_ops(
            self.ja, [op_nicht.op_nummer, op_voll.op_nummer], self.user)
        self.assertEqual(ergebnis['anzahl'], 1)
        self.assertEqual([o['op_nummer'] for o in ergebnis['ops']], [op_nicht.op_nummer])
        self.assertEqual([u['op_nummer'] for u in ergebnis['uebersprungen']], [op_voll.op_nummer])
        self.assertIn('Vorsteuer', ergebnis['uebersprungen'][0]['hinweis'])
        self.assertEqual(Decimal(ergebnis['summe']), D('1190.00'))
        op_nicht.refresh_from_db()
        op_voll.refresh_from_db()
        self.assertEqual(op_nicht.vortrag_wj_id, self.wj28.id)
        self.assertIsNone(op_voll.vortrag_wj_id)
        self.assertEqual(op_voll.status, 'offen')
        neue = Buchung.objects.count() - vorher
        self.assertEqual(neue, 2)                                  # nur das Paar des 'nicht'-OP
        self.assertFalse(Buchung.objects.filter(beleg_referenz=f'KREDITOR-OP-VORTRAG-{op_voll.op_nummer}').exists())

    def test_nur_voll_ops_ist_kein_fehler_und_bucht_nichts(self):
        r = self.freigeben()
        vorher = snapshot()
        ergebnis = kreditor_vortrag_service.vortrage_kreditor_ops(self.ja, [self.op(r).op_nummer], self.user)
        self.assertEqual((ergebnis['anzahl'], ergebnis['anzahl_gebucht'], len(ergebnis['uebersprungen'])), (0, 0, 1))
        self.assertEqual(snapshot(), vorher)
        self.assertIsNone(self.op(r).vortrag_wj_id)

    def test_ohne_voll_ops_leere_uebersprungenliste(self):
        r = self.freigeben(kz='nicht')
        self._nicht_festschreiben(r)
        ergebnis = kreditor_vortrag_service.vortrage_kreditor_ops(self.ja, [self.op(r).op_nummer], self.user)
        self.assertEqual((ergebnis['anzahl'], ergebnis['uebersprungen']), (1, []))


class ReparaturCommandSperreTest(StornoBasis):

    def _wkz_beleg(self, kz='voll', ust='190.00'):
        return self.rechnung(kz=kz, ust=ust, status='wkz_beleg')

    def _lauf(self, *args):
        out = StringIO()
        call_command('repariere_wkz_fehlbelege', *args, stdout=out)
        return out.getvalue()

    def test_freigegebene_voll_rechnung_wird_nicht_angefasst(self):
        r = self.freigeben()
        vorher = snapshot()
        ausgabe = self._lauf('--alle', '--commit')
        self.assertIn('Keine passenden Rechnungen', ausgabe)
        self.assertEqual(snapshot(), vorher)
        r.refresh_from_db()
        self.assertEqual(r.status, 'freigegeben')

    def test_wkz_beleg_mit_vorhandenem_op_oder_buchungen_wird_uebersprungen(self):
        r = self._wkz_beleg()
        KreditorOP.objects.create(
            op_nummer=27000001, rechnung=r, kreditor=self.kreditor, objekt=self.objekt,
            betrag_ursprung=D('1190.00'), betrag_offen=D('1190.00'), faellig_ab=ZDATUM)
        ausgabe = self._lauf('--alle', '--commit')
        self.assertIn('ÜBERSPRUNGEN', ausgabe)
        self.assertIn('bereits Buchungen/Kreditor-OP', ausgabe)
        r.refresh_from_db()
        self.assertEqual((r.status, r.op_buchung_id), ('wkz_beleg', None))
        self.assertEqual(Buchung.objects.count(), 0)

    def test_ust_objekt_ohne_angaben_wird_gemeldet_nie_still_freigegeben(self):
        r = self._wkz_beleg(kz='', ust=None)
        for args in (('--alle',), ('--alle', '--commit'), ('--rechnung', 'RE-001', '--commit')):
            ausgabe = self._lauf(*args)
            self.assertIn('ÜBERSPRUNGEN', ausgabe, args)
            self.assertIn('Vorsteuer', ausgabe, args)
            r.refresh_from_db()
            self.assertEqual((r.status, r.op_buchung_id), ('wkz_beleg', None), args)
        self.assertEqual((Buchung.objects.count(), KreditorOP.objects.count()), (0, 0))

    def test_voll_mit_angaben_wird_regulaer_mit_vorsteuer_freigegeben(self):
        """Dokumentiert (5b-1a-Entscheidung): vorab erfasste 'voll'-Angaben laufen ueber den regulaeren Freigabe-Service."""
        r = self._wkz_beleg()
        self._lauf('--alle', '--commit')
        r.refresh_from_db()
        self.assertEqual(r.status, 'freigegeben')
        self.assertEqual(Buchung.objects.filter(eingangsrechnung=r, steuer_kz=VST).count(), 1)

    def test_nicht_wird_wie_bisher_ohne_1576_freigegeben(self):
        r = self._wkz_beleg(kz='nicht')
        self._lauf('--alle', '--commit')
        r.refresh_from_db()
        self.assertEqual(r.status, 'freigegeben')
        self.assertFalse(Buchung.objects.filter(eingangsrechnung__isnull=False).exists())
        self.assertEqual(Buchung.objects.get().betrag, D('1190.00'))


# ===========================================================================================================
# Factur-X: USt-Betrag
# ===========================================================================================================
class UstBetragAusBelegTest(SimpleTestCase):

    def test_plausibel(self):
        self.assertEqual(vorsteuer_service.ust_betrag_aus_beleg(D('204.00'), D('242.76'), D('38.76')),
                         (D('38.76'), ''))

    def test_null_ust_ist_plausibel(self):
        self.assertEqual(vorsteuer_service.ust_betrag_aus_beleg(D('100.00'), D('100.00'), D('0.00')),
                         (D('0.00'), ''))

    def test_unplausibel_wird_nicht_uebernommen_mit_hinweis(self):
        wert, hinweis = vorsteuer_service.ust_betrag_aus_beleg(D('204.00'), D('242.76'), D('30.00'))
        self.assertIsNone(wert)
        self.assertIn('nicht übernommen', hinweis)
        self.assertIn('Netto (204.00) + USt (30.00)', hinweis)

    def test_ohne_ust_kein_wert_kein_hinweis(self):
        self.assertEqual(vorsteuer_service.ust_betrag_aus_beleg(D('204.00'), D('242.76'), None), (None, ''))

    def test_fehlende_betraege_und_negative_ust(self):
        for netto, brutto, ust in ((None, D('10'), D('1')), (D('9'), None, D('1')), (D('11'), D('10'), D('-1'))):
            wert, hinweis = vorsteuer_service.ust_betrag_aus_beleg(netto, brutto, ust)
            self.assertIsNone(wert)
            self.assertIn('nicht übernommen', hinweis)


class FacturXPipelineTest(StornoBasis):
    """Echte Factur-X-Testdatei (PDF mit eingebetteter CII-XML) durch ``verarbeite_datei``; KI und Erkennung ersetzt."""

    KI = {'supplier': 'Daniel Muster GmbH', 'invoice_number': 'R021376', 'gross_amount': '242.76',
          'net_amount': '204.00', 'vat_rate': '19', 'description': 'Filterwechsel'}

    def setUp(self):
        super().setUp()
        self._tmp = tempfile.mkdtemp(prefix='immocore_test_facturx_')
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        self.archiv = Path(self._tmp) / 'archiv'
        self.archiv.mkdir()
        ImportOrdnerEinstellung.objects.create(bereich='rechnungen', archiv_ordner=str(self.archiv))
        self._n = 0
        for ziel in ('apps.rechnungen.recognition.fuehre_erkennung_aus',):
            p = patch(ziel, side_effect=lambda r: r)
            p.start()
            self.addCleanup(p.stop)

    def _pdf(self, xml):
        self._n += 1
        pfad = Path(self._tmp) / f'rechnung-{self._n}.pdf'
        doc = pymupdf.open()
        seite = doc.new_page()
        seite.insert_textbox(pymupdf.Rect(50, 50, 550, 300),
                             f'Rechnung R021376 Nr {self._n} vom 07.09.2026 Nettosumme 204,00 EUR Endsumme 242,76 EUR. '
                             'Zahlbar sofort und ohne Abzug, vielen Dank fuer Ihren Auftrag und Ihr Vertrauen.', fontsize=11)
        if xml is not None:
            doc.embfile_add('factur-x.xml', xml)
        doc.save(str(pfad))
        doc.close()
        return str(pfad)

    def _verarbeite(self, xml, ki=None):
        pfad = self._pdf(xml)
        ki = self.KI if ki is None else ki
        with patch.object(invoice_parser, '_parse_with_ai', return_value=ki), \
             patch.object(invoice_parser, '_parse_pdf_direct_with_ai', return_value=ki):
            ergebnis = verarbeite_datei(pfad, self.archiv)
        return Rechnung.objects.get(pk=ergebnis['rechnung_id'])

    def test_plausibler_ust_betrag_wird_gespeichert(self):
        r = self._verarbeite(_xml(VERKAEUFER_VOLL, zahlungsmittel=ZAHLUNGSMITTEL))
        self.assertEqual((r.betrag_netto, r.betrag_brutto, r.ust_betrag), (D('204.00'), D('242.76'), D('38.76')))
        self.assertEqual(r.ki_extraktion['quellen']['vat_amount'], 'xml')
        self.assertFalse(Verarbeitungslog.objects.filter(rechnung=r, aktion__contains='USt-Betrag nicht').exists())
        self.assertEqual((r.vorsteuer_kz, r.vorsteuer_betrag), ('', D('0')))     # nur gespeichert, nichts entschieden

    def test_unplausibler_ust_betrag_wird_nicht_gespeichert_und_protokolliert(self):
        xml = _xml(VERKAEUFER_VOLL, zahlungsmittel=ZAHLUNGSMITTEL).replace(b'38.76</ram:TaxTotalAmount>',
                                                                           b'30.00</ram:TaxTotalAmount>')
        r = self._verarbeite(xml)
        self.assertIsNone(r.ust_betrag)
        self.assertEqual((r.betrag_netto, r.betrag_brutto), (D('204.00'), D('242.76')))
        log = Verarbeitungslog.objects.get(rechnung=r, aktion='E-Rechnung: USt-Betrag nicht übernommen')
        self.assertIn('30.00', log.details)

    def test_ocr_ki_pfad_erfindet_keinen_ust_betrag(self):
        r = self._verarbeite(None)
        self.assertEqual((r.betrag_netto, r.betrag_brutto), (D('204.00'), D('242.76')))
        self.assertIsNone(r.ust_betrag)
        self.assertFalse(Verarbeitungslog.objects.filter(rechnung=r, aktion__contains='USt-Betrag').exists())

    def test_gutschrift_ust_betrag_positiv(self):
        xml = _xml(VERKAEUFER_VOLL, zahlungsmittel=ZAHLUNGSMITTEL, typcode='381')
        r = self._verarbeite(xml)
        self.assertTrue(r.ist_gutschrift)
        self.assertEqual(r.ust_betrag, D('38.76'))

    def test_parser_reicht_vat_amount_nur_aus_der_xml_durch(self):
        pfad = self._pdf(_xml(VERKAEUFER_VOLL, zahlungsmittel=ZAHLUNGSMITTEL))
        with patch.object(invoice_parser, '_parse_with_ai', return_value={'vat_amount': '1.00'}), \
             patch.object(invoice_parser, '_parse_pdf_direct_with_ai', return_value={'vat_amount': '1.00'}):
            d = invoice_parser.extract_invoice_data(pfad)
        self.assertEqual(d['vat_amount'], D('38.76'))                         # nie der KI-Wert
        pfad = self._pdf(None)
        with patch.object(invoice_parser, '_parse_with_ai', return_value={'vat_amount': '1.00'}), \
             patch.object(invoice_parser, '_parse_pdf_direct_with_ai', return_value={'vat_amount': '1.00'}):
            d = invoice_parser.extract_invoice_data(pfad)
        self.assertIsNone(d['vat_amount'])

    def test_ocr_wiederholt_verwirft_veralteten_ust_betrag(self):
        from apps.rechnungen.services.verarbeitung import ocr_erneut_ausfuehren
        r = self.rechnung(kz='nicht', ust='190.00', status='prueffall')
        parsed = {
            'invoice_number': 'RE-001', 'gross_amount': D('1250.00'), 'net_amount': D('1050.00'), 'vat_rate': D('19'),
            'vat_amount': None, 'supplier': None, 'iban': None,
        }
        # 1050 + 190 != 1250 -> der alte USt-Betrag passt nicht mehr
        with patch('apps.rechnungen.services.verarbeitung.extract_invoice_data', return_value=parsed), \
             patch('apps.rechnungen.recognition.fuehre_erkennung_aus', side_effect=lambda x: x):
            ocr_erneut_ausfuehren(r)
        r.refresh_from_db()
        self.assertIsNone(r.ust_betrag)
        self.assertTrue(Verarbeitungslog.objects.filter(rechnung=r, aktion='E-Rechnung: USt-Betrag nicht übernommen').exists())


class UstBetragWegUnveraendertTest(StornoBasis):

    def _weg(self):
        objekt = Objekt.objects.create(
            bezeichnung='WEG U', objektnummer='WU1', objekt_typ='WEG', strasse='S 1', plz='60000', ort='O',
            verwaltung_seit=date(2020, 1, 1), umsatzsteuer_pflichtig=False)
        wj = Wirtschaftsjahr.objects.create(objekt=objekt, jahr=2027, beginn_monat=1)
        for nr, name in (('15900', 'S'), ('13600', 'Z'), ('50100', 'A')):
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=name, kontoart='standard')
        return objekt, Konto.objects.get(wirtschaftsjahr=wj, kontonummer='50100')

    def _lauf(self, ust, nr):
        objekt = Objekt.objects.create(
            bezeichnung=f'WEG {nr}', objektnummer=nr, objekt_typ='WEG', strasse='S 1', plz='60000', ort='O',
            verwaltung_seit=date(2020, 1, 1), umsatzsteuer_pflichtig=False)
        wj = Wirtschaftsjahr.objects.create(objekt=objekt, jahr=2027, beginn_monat=1)
        for nr_, name in (('15900', 'S'), ('13600', 'Z'), ('50100', 'A')):
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr_, kontoname=name, kontoart='standard')
        r = self.rechnung(kz='', ust=ust, objekt=objekt)
        Rechnung.objects.filter(pk=r.pk).update(betrag_brutto=D('1190.00'))      # beide Laeufe: brutto 1190 (netto 1000)
        r.refresh_from_db()
        rechnung_freigeben(r, Konto.objects.get(wirtschaftsjahr=wj, kontonummer='50100'), self.user)
        rechnung_bezahlen(r, ZDATUM, self.user)
        zeilen = [
            (b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag, b.status, b.buchungsdatum, b.steuer_kz,
             b.ust_satz, b.eingangsrechnung_id)
            for b in Buchung.objects.filter(objekt=objekt).order_by('erstellt_am', 'id')
        ]
        r.refresh_from_db()
        return zeilen, (r.status, r.vorsteuer_kz, r.vorsteuer_betrag)

    def test_ust_betrag_bei_weg_aendert_nichts_an_den_buchungen(self):
        ohne = self._lauf(None, 'WA')
        mit = self._lauf('190.00', 'WB')
        self.assertEqual(mit, ohne)
        zeilen = mit[0]
        self.assertEqual(len(zeilen), 3)       # Freigabe, Aufwand, Kreditor-Ausgleich (brutto), KEIN 1576-Bein
        self.assertEqual({z[0] + '/' + z[1] for z in zeilen}, {'15900/70001', '50100/15900', '70001/13600'})
        self.assertEqual(zeilen[0][2], D('1190.00'))
        self.assertTrue(all(z[5] == '' and z[7] is None for z in zeilen))


class StaleUstBetragTest(StornoBasis):
    """Ein gespeicherter USt-Betrag darf eine Betragskorrektur nicht an der DB-Bedingung scheitern lassen (500)."""

    def test_patch_brutto_verwirft_veralteten_ust_betrag(self):
        r = self.rechnung(kz='nicht', ust='190.00')
        resp = self.api.patch(f'/api/v1/rechnungen/{r.id}/', {'betrag_brutto': '1250.00'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        r.refresh_from_db()
        self.assertEqual((r.betrag_brutto, r.ust_betrag), (D('1250.00'), None))

    def test_patch_konsistent_laesst_ust_betrag_stehen(self):
        r = self.rechnung(kz='nicht', ust='190.00')
        resp = self.api.patch(f'/api/v1/rechnungen/{r.id}/', {'betrag_brutto': '1190.00', 'betrag_netto': '1000.00'},
                              format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        r.refresh_from_db()
        self.assertEqual(r.ust_betrag, D('190.00'))

    def test_patch_nach_freigabe_voll_bleibt_fest(self):
        r = self.freigeben()
        resp = self.api.patch(f'/api/v1/rechnungen/{r.id}/', {'betrag_brutto': '1250.00'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        r.refresh_from_db()
        self.assertEqual((r.betrag_brutto, r.ust_betrag), (D('1190.00'), D('190.00')))

    def test_erfassen_verwirft_veralteten_ust_betrag(self):
        r = self.rechnung(kz='nicht', ust='190.00')
        resp = self.api.post('/api/v1/rechnungen/erfassen/', {'id': str(r.id), 'betrag_brutto': '1250.00'},
                             format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        r.refresh_from_db()
        self.assertEqual((r.betrag_brutto, r.ust_betrag), (D('1250.00'), None))

    def test_service_helfer(self):
        r = SimpleNamespace(ust_betrag=D('10.00'), betrag_netto=D('100.00'), betrag_brutto=D('110.00'),
                            op_buchung_id=None, vorsteuer_kz='')
        self.assertFalse(vorsteuer_service.verwerfe_veralteten_ust_betrag(r))
        r.betrag_brutto = D('111.00')
        self.assertTrue(vorsteuer_service.verwerfe_veralteten_ust_betrag(r))
        self.assertIsNone(r.ust_betrag)
        fest = SimpleNamespace(ust_betrag=D('10.00'), betrag_netto=D('100.00'), betrag_brutto=D('999.00'),
                               op_buchung_id='x', vorsteuer_kz='voll')
        self.assertFalse(vorsteuer_service.verwerfe_veralteten_ust_betrag(fest))
        self.assertEqual(fest.ust_betrag, D('10.00'))
