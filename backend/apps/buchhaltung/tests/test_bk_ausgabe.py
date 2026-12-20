"""Phase 6d-1: Abrechnungsdokument (PDF) der BK-Abrechnung Mieter - Daten, Darstellung, revisionssichere Ablage, Sammel-PDF, Belegliste, API.

Golden aus 6c: Version 1 = V1 steuerpflichtiger Gewerbevertrag 19 % (200 / 38 / 238), V2 steuerfreier Wohnvertrag (Nachzahlung 180; Erstattung 70 mit ``V2_ALT_GS``).
Pruefung ueber den EXTRAHIERTEN Text der PDFs (WeasyPrint ist nicht byte-reproduzierbar). Das finale PDF gibt es nur mit beiden Freigaben (Schalter UND harte Code-Sperre
``_FOLGESTELLEN_6C4_FERTIG``; die Tests patchen zentral wie in 6c), das Entwurfs-PDF immer.
"""
import hashlib
import re
import shutil
import tempfile
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.test import override_settings

from apps.buchhaltung.models import Buchung, MietBKKostenposition, MietBKMieterabrechnung, MietBKMieterposition
from apps.buchhaltung.services import bk_ausgabe_service as ausgabe
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D2, KorrekturBasis
from apps.buchhaltung.tests.bk_verbuchen_basis import D1, V2_ALT_GS, VerbuchenBasis
from apps.buchhaltung.tests.bk_verbuchung_basis import VerbuchungsBasis
from apps.buchhaltung.tests.test_bk_verbuchen_race import VerbuchenRaceBasis
from apps.dokumente.models import Dokument
from apps.objekte.models import Bankkonto, Objekt

API = '/api/v1/bk'
STEUERWORT = re.compile(r'(?i)(umsatzsteuer|\bust\b|mwst|mehrwertsteuer|vorsteuer|\bnetto\b|\bbrutto\b|steuernummer|\d+,\d+\s?%)')
VERMIETER = {'vermieter_name': 'Haus Verwaltung GmbH', 'vermieter_anschrift': 'Hauptstraße 1\n60000 Teststadt', 'vermieter_steuernummer': '12/345/67890'}
IBAN = 'DE02120300000000202051'


def text_von(pdf: bytes) -> str:
    """Der Text aller Seiten, Whitespace vereinheitlicht."""
    import pymupdf
    with pymupdf.open(stream=pdf, filetype='pdf') as doc:
        return ' '.join(' '.join(seite.get_text() for seite in doc).split())


def seiten_von(pdf: bytes) -> int:
    import pymupdf
    with pymupdf.open(stream=pdf, filetype='pdf') as doc:
        return doc.page_count


class AusgabeBasis(VerbuchenBasis):
    """Wie ``VerbuchenBasis`` (beide Schalter EIN, Code-Sperre gepatcht), dazu Vermieterangaben und Bankkonto am Objekt und ein Wegwerf-Medienordner."""

    def setUp(self):
        super().setUp()
        medien = tempfile.mkdtemp()
        einstellung = override_settings(MEDIA_ROOT=medien)
        einstellung.enable()
        self.addCleanup(shutil.rmtree, medien, True)
        self.addCleanup(einstellung.disable)
        self.vermieter(**VERMIETER)
        Bankkonto.objects.create(objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Giro', iban=IBAN, bic='BELADEBEXXX',
                                 kontoinhaber='Haus Verwaltung GmbH', zahlungsverkehr=True)

    def vermieter(self, **felder):
        werte = {'vermieter_name': '', 'vermieter_anschrift': '', 'vermieter_steuernummer': '', 'vermieter_ust_idnr': ''}
        werte.update(felder)
        Objekt.objects.filter(pk=self.objekt.pk).update(**werte)
        self.objekt.refresh_from_db()

    def verbuchte(self, **kw):
        abr = self.szenario(**kw)
        self.verbuche(abr)
        abr.refresh_from_db()
        return abr

    def pdf_url(self, ma):
        return f'{API}/mieterabrechnungen/{ma.pk}/pdf/'

    def erzeuge(self, abr, **body):
        return self.client.post(f'{API}/abrechnungen/{abr.pk}/pdf-erzeugen/', body, format='json')

    def hole(self, ma):
        r = self.client.get(self.pdf_url(ma))
        self.assertEqual(r.status_code, 200, getattr(r, 'data', r.content))
        return r.content, r['X-BK-PDF-Art']

    def text_final(self, abr, vertrag):
        ma = self.mieter(abr, vertrag)
        inhalt, art = self.hole(ma)
        self.assertEqual(art, 'final')
        return text_von(inhalt)


class Test1SteuerfreiTest(AusgabeBasis):
    """Steuerfreie Vertraege: NIE Steuerbegriffe oder Prozentsaetze, nie das Wort 'Gutschrift' - final UND Entwurf (§ 14c UStG)."""

    def pruefe_ohne_steuerworte(self, text):
        self.assertIsNone(STEUERWORT.search(text), STEUERWORT.search(text) and text[max(0, STEUERWORT.search(text).start() - 60):STEUERWORT.search(text).end() + 60])
        self.assertNotIn('%', text)
        self.assertNotIn('gutschrift', text.lower())

    def test_g4_nachzahlung_entwurf_und_final(self):
        abr = self.szenario()
        ma = self.mieter(abr, self.v2)
        inhalt, art = self.hole(ma)
        self.assertEqual(art, 'entwurf')
        entwurf = text_von(inhalt)
        for erwartet in ('Nachzahlung', '180,00 €', 'ENTWURF'):
            self.assertIn(erwartet, entwurf)
        self.pruefe_ohne_steuerworte(entwurf)
        self.verbuche(abr)
        self.assertEqual(self.erzeuge(abr).status_code, 200)
        final = self.text_final(abr, self.v2)
        for erwartet in ('Nachzahlung', '180,00 €', 'Betriebskostenabrechnung 01.01.2027 – 31.12.2027'):
            self.assertIn(erwartet, final)
        self.assertNotIn('ENTWURF', final)
        self.pruefe_ohne_steuerworte(final)

    def test_g5_erstattung_guthaben_ohne_gutschrift(self):
        abr = self.szenario('1050.00', '199.50', v2_alt=V2_ALT_GS)
        entwurf = text_von(self.hole(self.mieter(abr, self.v2))[0])
        for text in (entwurf,):
            self.assertIn('Guthaben', text)
            self.assertIn('70,00 €', text)
            self.pruefe_ohne_steuerworte(text)
        self.verbuche(abr)
        self.assertEqual(self.erzeuge(abr).status_code, 200)
        final = self.text_final(abr, self.v2)
        self.assertIn('Guthaben von 70,00 € haben wir Ihrem Mieterkonto gutgeschrieben', final)
        self.assertIn('Über Auszahlung oder Verrechnung informieren wir Sie gesondert', final)
        self.pruefe_ohne_steuerworte(final)

    def test_steuerfrei_ohne_vermieter_steuerangaben_pflicht(self):
        """Der steuerfreie Vertrag braucht keine Steuernummer: fehlt sie am Objekt, entsteht das PDF trotzdem (V2 allein)."""
        abr = self.verbuchte()
        self.vermieter()
        r = self.erzeuge(abr, mieterabrechnung_ids=[str(self.mieter(abr, self.v2).pk)])
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIsNotNone(self.mieter(abr, self.v2).dokument_id)
        self.pruefe_ohne_steuerworte(self.text_final(abr, self.v2))


class Test2SteuerpflichtigTest(AusgabeBasis):

    def test_g1_alle_pflichtangaben(self):
        abr = self.verbuchte()
        self.assertEqual(self.erzeuge(abr).status_code, 200)
        t = self.text_final(abr, self.v1)
        for erwartet in ('200,00', '38,00', '238,00', '19', 'Steuernummer: 12/345/67890', f'BK2027-{self.v1.vertragsnummer}-1-V1', 'Leistungs- und Abrechnungszeitraum',
                         '01.01.2027 – 31.12.2027', 'Haus Verwaltung GmbH', 'Hauptstraße 1', 'Abrechnungsdatum 15.01.2028', 'Nachzahlung von 238,00 €'):
            self.assertIn(erwartet, t)
        self.assertIn(IBAN[:4] + ' ' + IBAN[4:8], t)

    def test_ust_idnr_alternativ_zur_steuernummer(self):
        abr = self.verbuchte()
        self.vermieter(vermieter_name='Haus GmbH', vermieter_anschrift='Weg 1', vermieter_ust_idnr='DE123456789')
        self.assertEqual(self.erzeuge(abr).status_code, 200)
        t = self.text_final(abr, self.v1)
        self.assertIn('USt-IdNr.: DE123456789', t)
        self.assertNotIn('Steuernummer', t)

    def test_rechnungsnummer_nur_steuerpflichtig(self):
        abr = self.verbuchte()
        r = self.client.get(f'{API}/abrechnungen/{abr.pk}/').data
        je_vertrag = {str(m['mietvertrag']): m['rechnungsnummer'] for m in r['mieterabrechnungen']}
        self.assertEqual(je_vertrag, {str(self.v1.pk): f'BK2027-{self.v1.vertragsnummer}-1-V1', str(self.v2.pk): None})


class Test3RundungsausgleichTest(AusgabeBasis):

    def summen(self, daten):
        spalten = ('netto', 'ust', 'brutto')
        zeilen = daten['summenzeilen']
        return {s: sum((D(z[s]) for z in zeilen[:-1]), D('0.00')) for s in spalten}, {s: D(zeilen[-1][s]) for s in spalten}

    def test_ohne_abweichung_keine_ausgleichszeile(self):
        abr = self.szenario()
        daten = ausgabe.baue_daten(self.mieter(abr, self.v1), entwurf=False)
        self.assertEqual([z['art'] for z in daten['summenzeilen']], ['kosten', 'vorauszahlung', 'ergebnis'])
        self.assertEqual(*self.summen(daten))
        self.assertNotIn('Rundungsausgleich', text_von(self.hole(self.mieter(abr, self.v1))[0]))

    def test_mit_abweichender_vz_ust_ausgleichszeile_und_summen_gehen_auf(self):
        abr = self.szenario(v1_alt=('1200.00', '227.00'))                  # USt der Vorauszahlungen 1 EUR kleiner als 19 % -> Ausgleich -1,00
        ma = self.mieter(abr, self.v1)
        daten = ausgabe.baue_daten(ma, entwurf=False)
        self.assertEqual([z['art'] for z in daten['summenzeilen']], ['kosten', 'vorauszahlung', 'ausgleich', 'ergebnis'])
        ausgleich = daten['summenzeilen'][2]
        self.assertEqual((ausgleich['netto'], ausgleich['ust'], ausgleich['brutto']), ('0.00', '-1.00', '-1.00'))
        summe, ergebnis = self.summen(daten)
        self.assertEqual(summe, ergebnis)
        self.assertEqual((ergebnis['netto'], ergebnis['ust'], ergebnis['brutto']), (ma.ergebnis_netto, ma.ergebnis_ust, ma.ergebnis_brutto))
        t = text_von(self.hole(ma)[0])
        self.assertIn('Rundungsausgleich Umsatzsteuer', t)
        self.assertIn('-1,00 €', t)


class Test4SteuerangabenFehlenTest(AusgabeBasis):

    def setUp(self):
        super().setUp()
        self.vermieter()

    def test_vorschau_warnt_nur_fuer_den_steuerpflichtigen_mieter_und_blockiert_nicht(self):
        abr = self.szenario()
        d = self.client.get(f'{API}/abrechnungen/{abr.pk}/verbuchungsvorschau/', {'abrechnungsdatum': '2028-01-15'}).data
        treffer = [w for w in d['warnungen'] if w['code'] == 'vermieter_steuerangaben_fehlen']
        self.assertEqual([str(w['mietvertrag_id']) for w in treffer], [str(self.v1.pk)])
        self.assertEqual(sorted(treffer[0]['fehlend']), ['anschrift', 'name', 'steuernummer'])
        self.assertEqual(treffer[0]['schwere'], 'warnung')
        self.assertNotIn('vermieter_steuerangaben_fehlen', [h['code'] for h in d['hindernisse']])
        self.assertTrue(d['verbuchbar'])

    def test_vorschau_ohne_warnung_bei_vollstaendigen_angaben(self):
        self.vermieter(**VERMIETER)
        abr = self.szenario()
        d = self.client.get(f'{API}/abrechnungen/{abr.pk}/verbuchungsvorschau/').data
        self.assertEqual([w for w in d['warnungen'] if w['code'] == 'vermieter_steuerangaben_fehlen'], [])

    def test_pdf_erzeugen_400_nichts_angelegt_steuerfreier_mieter_nicht_betroffen(self):
        abr = self.verbuchte()
        vorher = Dokument.objects.count()
        r = self.erzeuge(abr)
        self.assertEqual(r.status_code, 400, r.data)
        codes = [h['code'] for h in r.data['hindernisse']]
        self.assertEqual(codes, ['vermieter_steuerangaben_fehlen'])
        self.assertEqual(str(r.data['hindernisse'][0]['mietvertrag_id']), str(self.v1.pk))
        self.assertEqual(Dokument.objects.count(), vorher)
        self.assertFalse(MietBKMieterabrechnung.objects.filter(abrechnung=abr, dokument__isnull=False).exists())      # alles oder nichts

    def test_entwurf_zeigt_roten_platzhalter(self):
        abr = self.szenario()
        t = text_von(self.hole(self.mieter(abr, self.v1))[0])
        self.assertIn('[Steuernummer fehlt]', t)
        self.assertIn('[Name des Vermieters fehlt]', t)
        self.assertIn('Eigentümer des Objekts 990601 Obj 990601', t)

    def test_steuerfreier_entwurf_ohne_platzhalter(self):
        abr = self.szenario()
        t = text_von(self.hole(self.mieter(abr, self.v2))[0])
        self.assertNotIn('fehlt]', t)

    def test_bankkonto_fehlt_bei_nachzahlung_nur_final(self):
        abr = self.verbuchte()
        self.vermieter(**VERMIETER)
        Bankkonto.objects.filter(objekt=self.objekt).delete()
        r = self.erzeuge(abr)
        self.assertEqual((r.status_code, sorted({h['code'] for h in r.data['hindernisse']})), (400, ['bankkonto_fehlt']), r.data)
        entwurf = ausgabe.entwurf_pdf(self.mieter(abr, self.v1))                # verbucht ohne Dokument: Entwurf bleibt erlaubt
        self.assertIn('[Bankverbindung fehlt]', text_von(entwurf))


class Test5EntwurfTest(AusgabeBasis):

    def test_berechnet_und_geprueft_200_mit_wasserzeichen_ohne_dms(self):
        abr = self.version1()                                                   # berechnet
        vorher = Dokument.objects.count()
        for stand in ('berechnet', 'geprueft'):
            if stand == 'geprueft':
                abr = self.pruefe(abr)
            ma = self.mieter(abr, self.v2)
            inhalt, art = self.hole(ma)
            self.assertEqual(art, 'entwurf')
            self.assertEqual(inhalt[:5], b'%PDF-')
            t = text_von(inhalt)
            self.assertIn('ENTWURF – nicht versenden', t)
            self.assertIn('ENTWURF', t)
        self.assertEqual(Dokument.objects.count(), vorher)
        self.assertIsNone(MietBKMieterabrechnung.objects.get(pk=ma.pk).dokument_id)

    def test_status_entwurf_409(self):
        abr = self.version1()
        self.setze_status(abr, 'entwurf')                                       # Mieterabrechnungen bleiben stehen (am Guard vorbei)
        r = self.client.get(self.pdf_url(self.mieter(abr, self.v2)))
        self.assertEqual((r.status_code, r.data['code']), (409, 'status'))

    def test_storniert_ohne_dokument_409(self):
        abr = self.version1()
        self.setze_status(abr, 'storniert')
        r = self.client.get(self.pdf_url(self.mieter(abr, self.v2)))
        self.assertEqual(r.status_code, 409, r.content)

    def test_entwurf_braucht_keine_schalter(self):
        abr = self.szenario()
        with override_settings(MIET_BK_ABRECHNUNG_AKTIV=False, MIET_BK_ABRECHNUNG_UST_AKTIV=False), mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            self.assertEqual(self.client.get(self.pdf_url(self.mieter(abr, self.v1))).status_code, 200)

    def test_unbekannte_mieterabrechnung_404(self):
        self.assertEqual(self.client.get(f'{API}/mieterabrechnungen/{abr_id()}/pdf/').status_code, 404)


def abr_id():
    from uuid import uuid4
    return uuid4()


class Test6FinalTest(AusgabeBasis):

    def test_idempotent_sha256_revisionssicher_kontext_nur_mieter(self):
        abr = self.verbuchte()
        r = self.erzeuge(abr)
        self.assertEqual(r.status_code, 200, r.data)
        ma = self.mieter(abr, self.v1)
        d1 = ma.dokument
        self.assertIsNotNone(d1)
        angezeigt = next(m for m in r.data['mieterabrechnungen'] if str(m['mietvertrag']) == str(self.v1.pk))
        self.assertEqual(angezeigt['dokument'], {'id': d1.pk, 'dateiname': d1.dateiname, 'sha256': d1.sha256})
        with d1.datei.open('rb') as f:
            inhalt = f.read()
        self.assertEqual(hashlib.sha256(inhalt).hexdigest(), d1.sha256)
        self.assertEqual((d1.revisionssicher, d1.dokument_typ, d1.kategorie, d1.dokument_datum, d1.hochgeladen_von), (True, 'abrechnung', 'BK-Abrechnung Mieter', D1, self.user))
        self.assertIsNotNone(d1.revisionssicher_seit)
        self.assertEqual(d1.dateiname, f'BK_990601_2027_{self.v1.vertragsnummer}_V1.pdf')
        self.assertEqual((d1.person_id, d1.objekt_id, d1.einheit_id, d1.vorgang_id), (self.v1.mieter_id, None, None, None))
        with self.assertRaises(ValidationError):
            d1.delete()
        anzahl = Dokument.objects.count()
        self.assertEqual(self.erzeuge(abr).status_code, 200)                    # zweiter Aufruf: dieselben Dokumente
        self.assertEqual(Dokument.objects.count(), anzahl)
        self.assertEqual(self.mieter(abr, self.v1).dokument_id, d1.pk)
        self.assertEqual(ausgabe.erzeuge_final_pdf(ma, self.user).pk, d1.pk)
        pdf, art = self.hole(ma)
        self.assertEqual((art, pdf), ('final', inhalt))                         # GET liefert exakt die gespeicherte Datei

    def test_jede_mieterabrechnung_bekommt_ein_dokument_auch_ergebnis_null(self):
        abr = self.verbuchte()
        self.assertEqual(self.erzeuge(abr).status_code, 200)
        self.assertEqual(MietBKMieterabrechnung.objects.filter(abrechnung=abr, dokument__isnull=False).count(), 2)
        self.assertEqual(Dokument.objects.filter(kategorie='BK-Abrechnung Mieter').count(), 2)

    def test_manipulierte_datei_wird_nicht_ausgeliefert(self):
        abr = self.verbuchte()
        self.erzeuge(abr)
        ma = self.mieter(abr, self.v2)
        with ma.dokument.datei.open('rb') as f:
            original = f.read()
        with open(ma.dokument.datei.path, 'wb') as f:
            f.write(original + b'\n%manipuliert')
        r = self.client.get(self.pdf_url(ma))
        self.assertEqual((r.status_code, r.data['code']), (409, 'dokument_pruefsumme'))

    def test_vor_verbucht_409_status(self):
        abr = self.szenario()
        r = self.erzeuge(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'status'))
        self.assertEqual(Dokument.objects.count(), 0)
        with self.assertRaises(ausgabe.BKAusgabeKonflikt):
            ausgabe.erzeuge_final_pdf(self.mieter(abr, self.v2), self.user)

    def test_schalter_aus_409_entwurf_bleibt_200(self):
        abr = self.verbuchte()
        for einstellung, patch_sperre in (({'MIET_BK_ABRECHNUNG_AKTIV': False}, True), ({}, False)):
            with override_settings(**einstellung), mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', patch_sperre):
                r = self.erzeuge(abr)
                self.assertEqual((r.status_code, r.data['code']), (409, 'schalter_aus'), (einstellung, r.data))
                self.assertEqual(self.client.get(self.pdf_url(self.mieter(abr, self.v2))).status_code, 200)    # Entwurf (verbucht ohne Dokument)
        self.assertEqual(Dokument.objects.count(), 0)

    def test_ust_schalter_aus_nur_fuer_steuerpflichtige(self):
        abr = self.verbuchte()
        with override_settings(MIET_BK_ABRECHNUNG_UST_AKTIV=False):
            r = self.erzeuge(abr)
            self.assertEqual((r.status_code, r.data['code']), (409, 'ust_schalter_aus'))
            r = self.erzeuge(abr, mieterabrechnung_ids=[str(self.mieter(abr, self.v2).pk)])
            self.assertEqual(r.status_code, 200, r.data)

    def test_fremde_mieterabrechnung_400(self):
        abr = self.verbuchte()
        r = self.erzeuge(abr, mieterabrechnung_ids=[str(abr_id())])
        self.assertEqual(r.status_code, 400, r.data)

    def test_versendet_erlaubt_storniert_409(self):
        abr = self.verbuchte()
        self.setze_fest(abr, 'versendet')
        self.assertEqual(self.erzeuge(abr).status_code, 200)
        self.setze_fest(abr, 'storniert')
        r = self.client.get(self.pdf_url(self.mieter(abr, self.v1)))
        self.assertEqual(r.status_code, 200)                                    # das gespeicherte Dokument bleibt abrufbar (Archiv)
        self.assertEqual(r['X-BK-PDF-Art'], 'final')

    def test_storniert_ohne_dokument_409_beim_erzeugen(self):
        abr = self.verbuchte()
        self.setze_fest(abr, 'storniert')
        r = self.erzeuge(abr)
        self.assertEqual((r.status_code, r.data['code']), (409, 'status'))


class OhnePatchTest(VerbuchungsBasis):
    """OHNE die zentrale Aufhebung der Code-Sperre: finales PDF immer 409 schalter_aus - auch mit beiden Schaltern EIN; der Entwurf bleibt 200."""

    @override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=True)
    def test_konstante_false_sperrt_final_entwurf_geht(self):
        self.assertFalse(verbuchung._FOLGESTELLEN_6C4_FERTIG)
        abr = self.version1()
        berechnung.pruefe_abrechnung(abr, self.user)
        abr.refresh_from_db()
        self.setze_fest(abr, 'verbucht')
        r = self.client.post(f'{API}/abrechnungen/{abr.pk}/pdf-erzeugen/', {}, format='json')
        self.assertEqual((r.status_code, r.data['code']), (409, 'schalter_aus'))
        with self.assertRaises(verbuchung.BKVerbuchungGesperrt):
            ausgabe.erzeuge_final_pdf(self.gespeichert(abr, self.v2), self.user)
        r = self.client.get(f'{API}/mieterabrechnungen/{self.gespeichert(abr, self.v2).pk}/pdf/')
        self.assertEqual((r.status_code, r['X-BK-PDF-Art']), (200, 'entwurf'))
        self.assertEqual(Dokument.objects.count(), 0)


class Test8SummeTest(AusgabeBasis):

    def test_summe_der_positionen_gleich_kosten(self):
        abr = self.szenario()
        for vertrag, soll_feld in ((self.v1, 'kosten_netto'), (self.v2, 'kosten_brutto')):
            ma = self.mieter(abr, vertrag)
            positionen = ma.positionen.all()
            summe = sum((p.betrag_netto if vertrag == self.v1 else p.betrag_brutto for p in positionen), D('0.00'))
            self.assertEqual(summe, getattr(ma, soll_feld))
            self.assertEqual(ausgabe.ausgabe_hindernisse(ma, final=True), [])

    def test_manipulierte_position_summe_inkonsistent_entwurf_und_final(self):
        abr = self.szenario()
        ma = self.mieter(abr, self.v2)
        mp = ma.positionen.get()
        QuerySet(MietBKMieterposition).filter(pk=mp.pk).update(betrag_brutto=mp.betrag_brutto + D('0.01'))      # am Guard vorbei
        r = self.client.get(self.pdf_url(ma))
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual([h['code'] for h in r.data['hindernisse']], ['summe_inkonsistent'])
        self.verbuche_roh(abr)
        r = self.erzeuge(abr, mieterabrechnung_ids=[str(ma.pk)])
        self.assertEqual((r.status_code, [h['code'] for h in r.data['hindernisse']]), (400, ['summe_inkonsistent']))
        self.assertEqual(Dokument.objects.count(), 0)

    def verbuche_roh(self, abr):
        self.setze_fest(abr, 'verbucht')

    def test_ust_bei_steuerfrei_hindernis(self):
        abr = self.szenario()
        ma = ausgabe._lade(self.mieter(abr, self.v2))
        ma.ergebnis_ust = D('1.00')
        with mock.patch.object(ausgabe, '_lade', return_value=ma):
            codes = [h['code'] for h in ausgabe.ausgabe_hindernisse(ma, final=False)]
        self.assertEqual(codes, ['ust_bei_steuerfrei'])


class Test9InhalteTest(AusgabeBasis):

    def text_entwurf(self, abr, vertrag):
        return text_von(self.hole(self.mieter(abr, vertrag))[0])

    def test_nutzungszeitraum_und_leerstand(self):
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.filter(pk=self.v2.pk).update(beginn=date(2027, 6, 15))     # V2 zieht am 15.06. ein: davor Leerstand der Einheit 2
        abr = self.szenario()
        t = self.text_entwurf(abr, self.v2)
        self.assertIn('Ihr Nutzungszeitraum 15.06.2027 – 31.12.2027 (200 Tage)', t)
        self.assertIn('leer standen', t)
        self.assertNotIn('Ihr Nutzungszeitraum', self.text_entwurf(abr, self.v1))      # V1 volles Jahr: kein abweichender Zeitraum
        self.assertIn('leer standen', self.text_entwurf(abr, self.v1))               # Leerstand im Abrechnungszeitraum gilt fuer alle Mieter

    def test_kein_leerstandshinweis_ohne_leerstand(self):
        abr = self.szenario()
        self.assertNotIn('leer standen', self.text_entwurf(abr, self.v2))
        self.assertNotIn('Ihr Nutzungszeitraum', self.text_entwurf(abr, self.v2))

    def test_heizkosten_hinweis_nur_bei_heizkostenart(self):
        abr = self.szenario()
        self.assertNotIn('Messdienst', self.text_entwurf(abr, self.v2))
        daten = ausgabe.baue_daten(self.mieter(abr, self.v2), entwurf=True)
        self.assertFalse(daten['heizkosten'])
        daten['heizkosten'] = True                                                    # die Darstellung folgt dem Flag der Daten
        self.assertIn('Messdienst', text_von(ausgabe.rendere_pdf(daten)))

    def test_heizkosten_position_setzt_flag(self):
        from apps.buchhaltung.models import BKKostenart
        art = BKKostenart.objects.filter(heizkosten=True).first()
        abr = self.abrechnung()
        self.position(abr, D('100.00'), '0.00', 'einheiten', code=art.code, bezeichnung='Heizung')
        self.halb(abr, '1400.00', '266.00')
        self.altsystem(abr, self.v1, '1200.00', '228.00')
        self.altsystem(abr, self.v2, '1486.00')
        self.berechne(abr)
        daten = ausgabe.baue_daten(self.mieter(abr, self.v2), entwurf=True)
        self.assertTrue(daten['heizkosten'])
        self.assertIn('Heiz- und Warmwasserkosten', text_von(ausgabe.rendere_pdf(daten)))

    def test_vorauszahlungen_altsystem_und_offen(self):
        abr = self.szenario()
        t = self.text_entwurf(abr, self.v2)
        self.assertIn('Ihre Vorauszahlungen wurden von den umgelegten Kosten abgezogen', t)
        self.assertIn('Vorauszahlungen aus dem früheren Abrechnungssystem in Höhe von 1.486,00 €', t)
        self.assertNotIn('nicht bei uns eingegangen', t)
        ma = self.mieter(abr, self.v2)
        MietBKMieterabrechnung.objects.filter(pk=ma.pk).update(vz_offen=D('300.00'))
        t = self.text_entwurf(abr, self.v2)
        self.assertIn('bisher 300,00 € nicht bei uns eingegangen', t)
        self.assertIn('weiterhin', t.replace('bleibt als offene Forderung bestehen', 'weiterhin'))

    def test_einwendungen_wohnraum_mit_paragraph_gewerbe_ohne(self):
        abr = self.szenario()
        wohn, gewerbe = self.text_entwurf(abr, self.v2), self.text_entwurf(abr, self.v1)
        self.assertIn('§ 556 Abs. 3 Satz 5', wohn)
        self.assertNotIn('556', gewerbe)
        self.assertIn('Einwendungen', gewerbe)
        for t in (wohn, gewerbe):
            self.assertIn('§ 259 BGB', t)

    def test_zahlung_relative_faelligkeit_iban_verwendungszweck(self):
        abr = self.szenario()
        t = self.text_entwurf(abr, self.v2)
        self.assertIn('innerhalb von 30 Tagen nach Zugang dieser Abrechnung', t)
        self.assertIn('IBAN DE02 1203 0000 0000 2020 51', t)
        self.assertIn(f'Verwendungszweck Betriebskostenabrechnung Vertrag {self.v2.vertragsnummer}', t)
        self.assertNotRegex(t, r'fällig am|zahlbar bis')

    def test_ergebnis_null_ausgeglichen(self):
        abr = self.szenario(v2_alt='1666.00')
        ma = self.mieter(abr, self.v2)
        self.assertEqual(ma.ergebnis_brutto, D('0.00'))
        t = self.text_entwurf(abr, self.v2)
        self.assertIn('Die Abrechnung ist ausgeglichen', t)
        self.assertIsNone(STEUERWORT.search(t))

    def test_kostentabelle_bgh_angaben(self):
        abr = self.szenario()
        daten = ausgabe.baue_daten(self.mieter(abr, self.v2), entwurf=True)
        p = daten['positionen'][0]
        self.assertEqual((p['gesamtkosten'], p['anteil'], p['schluessel']), ('3332.00', '1666.00', 'einheiten'))
        t = self.text_entwurf(abr, self.v2)
        for spalte in ('Kostenart', 'Gesamtkosten', 'Verteilerschlüssel', 'Einheiten gesamt', 'Ihre Einheiten', 'Tage', 'Ihr Anteil'):
            self.assertIn(spalte, t)
        self.assertIn('3.332,00 €', t)
        self.assertIn('Je Einheit (gleiche Anteile)', t)


class Test10KorrekturTest(KorrekturBasis):

    def setUp(self):
        super().setUp()
        medien = tempfile.mkdtemp()
        einstellung = override_settings(MEDIA_ROOT=medien)
        einstellung.enable()
        self.addCleanup(shutil.rmtree, medien, True)
        self.addCleanup(einstellung.disable)
        Objekt.objects.filter(pk=self.objekt.pk).update(**VERMIETER)
        Bankkonto.objects.create(objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Giro', iban=IBAN, bic='BELADEBEXXX', kontoinhaber='Haus GmbH', zahlungsverkehr=True)

    def test_g6_korrektur_bisher_neu_differenz(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        v2 = self.verbuchte_v2(v1, '1500.00', '285.00', datum=D2)
        ma = self.mieter(v2, self.v1)
        self.assertEqual((ma.vorher_verbucht_brutto, ma.ergebnis_brutto, ma.buchung_brutto), (D('238.00'), D('357.00'), D('119.00')))
        from apps.buchhaltung.services import bk_ausgabe_service as service
        dokument = service.erzeuge_final_pdf(ma, self.user)
        with dokument.datei.open('rb') as f:
            t = text_von(f.read())
        for erwartet in ('Korrektur (Version 2) der Abrechnung vom 15.01.2028', 'Bisher abgerechnet', 'Nachzahlung 238,00 €', 'Neues Ergebnis', '357,00 €', 'Differenz',
                         '119,00 €', '100,00 €', '19,00 €', f'BK2027-{self.v1.vertragsnummer}-1-V2', 'Nachzahlung von 119,00 €'):
            self.assertIn(erwartet, t)
        self.assertEqual(dokument.dateiname, f'BK_990601_2027_{self.v1.vertragsnummer}_V2.pdf')

    def test_korrektur_steuerfrei_ohne_steuerworte(self):
        v1 = self.verbuchte_v1()
        self.heute.return_value = D2
        v2 = self.verbuchte_v2(v1, '1500.00', '285.00', datum=D2)
        dokument = ausgabe.erzeuge_final_pdf(self.mieter(v2, self.v2), self.user)
        with dokument.datei.open('rb') as f:
            t = text_von(f.read())
        self.assertIn('Korrektur (Version 2)', t)
        self.assertIn('Bisher abgerechnet', t)
        self.assertIn('Nachzahlung 180,00 €', t)           # bisher
        self.assertIn('Nachzahlung 299,00 €', t)           # neues Ergebnis (Design 6c: Vertrag 2 = 299, Differenz 119)
        self.assertIn('119,00 €', t)
        self.assertIsNone(STEUERWORT.search(t))
        self.assertNotIn('%', t)


class Test19BeleglisteTest(AusgabeBasis):

    def test_belege_kreditoren_keine_mieterdaten_manuell_mit_begruendung(self):
        from apps.buchhaltung.models import BKKostenart
        from apps.rechnungen.models import Kreditor, Rechnung
        abr = self.szenario()
        kreditor = Kreditor.objects.create(name='Hauswart Müller GmbH')
        rechnung = Rechnung.objects.create(objekt=self.objekt, kreditor=kreditor, rechnungsnummer='RE-2027-0815', rechnungsdatum=date(2027, 3, 3))
        b = Buchung.objects.filter(objekt=self.objekt).first() or self.buche('50100', '100.00', date(2027, 3, 5), belegnr='B-4711')
        Buchung.objects.filter(pk=b.pk).update(belegnr='B-4711')
        art = BKKostenart.objects.get(code='hauswart')
        QuerySet(MietBKKostenposition).create(
            abrechnung=abr, kostenart=art, kontonummer='50100', bezeichnung='50100 Hauswart', quelle='buchungen', betrag_netto=D('100.00'), ust_beleg=D('19.00'),
            betrag_brutto=D('119.00'), schluessel='einheiten',
            herkunft={'buchungen': [{'buchung_id': str(b.pk), 'gebucht': '100.00', 'rechnung_id': str(rechnung.pk), 'netto': '100.00', 'ust': '19.00', 'brutto': '119.00'}]},
        )
        r = self.client.get(f'{API}/abrechnungen/{abr.pk}/belegliste/')
        self.assertEqual((r.status_code, r['Content-Type']), (200, 'application/pdf'))
        t = text_von(r.content)
        for erwartet in ('Belegliste', 'B-4711', 'Hauswart Müller GmbH', 'RE-2027-0815', '03.03.2027', '119,00 €', 'Manuell erfasst', 'Test-Position aus der Fixture'):
            self.assertIn(erwartet, t)
        self.assertNotIn('Mieter 1', t)
        self.assertNotIn('Mieter 2', t)
        for vertrag in (self.v1, self.v2):
            self.assertNotIn(vertrag.vertragsnummer, t)

    def test_belegliste_in_jedem_status_ohne_schalter(self):
        abr = self.szenario()
        with override_settings(MIET_BK_ABRECHNUNG_AKTIV=False), mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', False):
            self.assertEqual(self.client.get(f'{API}/abrechnungen/{abr.pk}/belegliste/').status_code, 200)

    def test_sammel_pdf(self):
        abr = self.szenario()
        r = self.client.get(f'{API}/abrechnungen/{abr.pk}/pdf/')
        self.assertEqual((r.status_code, r['X-BK-PDF-Art']), (200, 'entwurf'))
        einzeln = sum(seiten_von(self.hole(m)[0]) for m in abr.mieterabrechnungen.all())
        self.assertEqual(seiten_von(r.content), einzeln)
        t = text_von(r.content)
        self.assertIn('Mieter 1', t)
        self.assertIn('Mieter 2', t)
        self.assertEqual(Dokument.objects.count(), 0)
        self.verbuche(abr)
        self.erzeuge(abr)
        r = self.client.get(f'{API}/abrechnungen/{abr.pk}/pdf/')
        self.assertEqual(r['X-BK-PDF-Art'], 'final')
        self.assertEqual(Dokument.objects.count(), 2)                        # das Sammel-PDF legt nichts ab

    def test_sammel_pdf_status_entwurf_409(self):
        abr = self.abrechnung()
        self.assertEqual(self.client.get(f'{API}/abrechnungen/{abr.pk}/pdf/').status_code, 409)


class Test21ThreadsTest(VerbuchenRaceBasis):
    """Zwei parallele ``erzeuge_final_pdf`` fuer dieselbe Mieterabrechnung: genau ein Dokument, beide Aufrufe liefern es (Sperren Objekt -> Abrechnung -> Mieterabrechnung)."""

    def setUp(self):
        super().setUp()
        medien = tempfile.mkdtemp()
        einstellung = override_settings(MEDIA_ROOT=medien)
        einstellung.enable()
        self.addCleanup(shutil.rmtree, medien, True)
        self.addCleanup(einstellung.disable)
        from apps.objekte.models import Bankkonto as Bank
        Bank.objects.create(objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Giro', iban=IBAN, bic='BELADEBEXXX', kontoinhaber='Race GmbH', zahlungsverkehr=True)
        self.verbuche()
        self.ma = MietBKMieterabrechnung.objects.get(abrechnung=self.abr, mietvertrag=self.v1)

    def test_zwei_parallele_erzeugungen_ein_dokument(self):
        ergebnisse = []

        def erzeuge():
            ergebnisse.append(ausgabe.erzeuge_final_pdf(self.ma, self.user).pk)

        status = self.parallel(erzeuge, erzeuge)
        self.assertEqual(status, ['ok', 'ok'], status)
        self.assertEqual(Dokument.objects.filter(kategorie='BK-Abrechnung Mieter').count(), 1)
        self.assertEqual(len(set(ergebnisse)), 1)
        self.assertEqual(MietBKMieterabrechnung.objects.get(pk=self.ma.pk).dokument_id, ergebnisse[0])

    def test_parallele_erzeugung_ueber_alle_mieter_je_mieter_ein_dokument(self):
        status = self.parallel(lambda: ausgabe.erzeuge_final_pdfs(self.abr, self.user), lambda: ausgabe.erzeuge_final_pdfs(self.abr, self.user))
        self.assertEqual(status, ['ok', 'ok'], status)
        self.assertEqual(Dokument.objects.filter(kategorie='BK-Abrechnung Mieter').count(), 3)        # V1, V2, V3 (Ergebnis 0)
        self.assertEqual(MietBKMieterabrechnung.objects.filter(abrechnung=self.abr, dokument__isnull=False).count(), 3)
