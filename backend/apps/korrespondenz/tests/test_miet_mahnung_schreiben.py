"""Stufe 4d-5: Korrespondenz-Mieter-Zweig des Miet-Mahnlaufs (Design 4d, Abschnitte 5, 7 und 8; Tests T22, T23, T24-Anschluss).

Zahlenbasis wie 4d-4: Gewerbe 19 %, brutto 1428; Mieter und Vermieter Unternehmer (Aufschlag 9); FIKTIVE Basiszinsen
1,27 % ab 01.01.2027 und 1,52 % ab 01.07.2027; Bundesland BY; Mahngebuehr 2,50. Mahnung 1 am 14.06.2027 (Frist
28.06.2027), Zahlung 1000,00 am 21.06., Mahnung 2 am 12.07.2027 (OP 1862,52, Gebuehr 2,50, Zinsen 7,88, Frist
22.07.2027, Satz 1,52 + 9 = 10,52 %).

Das Schreiben entsteht echt (Vorlagen aus dem Seed, freigegeben ueber den Service), PDFs echt (WeasyPrint) in einem
temporaeren ``MEDIA_ROOT``; der Versand-Task wird abgefangen - es wird nichts versendet.
"""
import shutil
import tempfile
from datetime import date
from decimal import Decimal
from io import StringIO
from unittest import mock

import pymupdf
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.buchhaltung.models import (
    Basiszinssatz, FrontofficeAufgabe, Mahnlauf, Mahnung, MahnungMietPosten, MietSollstellung, MietVerzugszins,
)
from apps.buchhaltung.services import miet_mahnwesen
from apps.buchhaltung.services.miet_mahnwesen import MahnPosten
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import JUNI, MAHNDATUM, NfSollBasis
from apps.buchhaltung.tests.test_miet_mahnlauf import JULI, MAHN2, ZAHLTAG, MlMixin
from apps.korrespondenz.models import Schreiben, Vorlage, VorlagenVersion
from apps.korrespondenz.services import (
    brief_layout_service, kanal_service, kontext_service, mahn_anbindung_service, registry, render_service, schreiben_service, seed_daten,
    seed_service, vorlage_service,
)
from apps.korrespondenz.services.kontext_service import MAHNUNG_OP_SNAPSHOT
from apps.korrespondenz.services.mahn_anbindung_service import (
    EINGABE_MIETVERTRAGSNUMMER, EINGABE_ZINS_AUFSCHLAG, KONTOAUSZUG_SNAPSHOT, MahnBlockade,
)
from apps.korrespondenz.services.render_service import RenderFehler
from apps.korrespondenz.tests import fixtures, fixtures_brief
from apps.objekte.models import Objekt

User = get_user_model()
VERSAND_TASK = 'apps.korrespondenz.tasks.versende_schreiben.delay'
CODE_FRUEH, CODE_LETZTE = 'miet_mahnung_stufe_1', 'miet_mahnung_letzte'


class MietSchreibenBasis(MlMixin, NfSollBasis):
    """Mietobjekt mit Zahlungsverkehrskonto, Briefbogen, Betreuer, Mieter mit Anschrift, FREIGEGEBENEN Miet-Vorlagen.

    ``schreiben_entkoppeln = False``: die Korrespondenz laeuft echt (anders als in den Buchungstests der Stufe 4d-4).
    """
    schreiben_entkoppeln = False

    @classmethod
    def setUpClass(cls):
        cls._media = tempfile.mkdtemp(prefix='miet_schreiben_media_')
        cls._override = override_settings(MEDIA_ROOT=cls._media, KORRESPONDENZ_MAHNWESEN_AKTIV=False)
        cls._override.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._override.disable()
        shutil.rmtree(cls._media, ignore_errors=True)

    def setUp(self):
        super().setUp()
        self.freigeber = User.objects.create_user('freigeber', password='x', is_superuser=True)
        betreuer = User.objects.create_user('betreuer-miete', password='x', first_name='Anna', last_name='Beispiel')
        self.objekt.betreuer = betreuer
        self.objekt.save(update_fields=['betreuer'])
        self.bankkonto.zahlungsverkehr = True
        self.bankkonto.bic = 'FFVBDEFFXXX'
        self.bankkonto.kontoinhaber = 'Obj 990401'
        self.bankkonto.save()
        self.briefbogen = fixtures_brief.demme_briefbogen(self.freigeber)
        self.mieter_pflegen(self.mv)
        seed_service.seede_miet_vorlagen()
        self.vorlagen_freigeben()

    # --- Helfer ----------------------------------------------------------------------------
    @staticmethod
    def mieter_pflegen(mv, **felder):
        """Anschrift und Anrede des Mieters (der Test-Basis-Mieter hat nur einen Nachnamen)."""
        person = mv.mieter
        for name, wert in dict(
            anrede='Herr', vorname='Max', strasse='Mieterweg', hausnummer='7', plz='60311', ort='Frankfurt am Main',
            **felder,
        ).items():
            setattr(person, name, wert)
        person.briefanrede = ''
        person.save()
        person.refresh_from_db()

    def vorlagen_freigeben(self):
        for code in (CODE_FRUEH, CODE_LETZTE):
            version = VorlagenVersion.objects.get(vorlage__code=code)
            vorlage_service.freigeben(version, self.freigeber)

    def mieter_email(self, mv=None):
        person = (mv or self.mv).mieter
        person.emails = [{'adresse': 'mieter@example.org'}]
        person.zustellweg = 'email'
        person.zustellweg_zustimmung_am = timezone.now()
        person.save()

    def schreiben(self, mahnung):
        return Schreiben.objects.get(mahnung=mahnung)

    def lauf_stufe_1(self):
        self.sollstellung(JUNI)
        self.mahne(MAHNDATUM)
        return Mahnung.objects.get(mahnstufe=1)

    def lauf_stufe_2(self, mit_zahlung=True):
        """Mahnung 1 (14.06.), optional Zahlung 1000,00 (21.06.), Juli, Mahnung 2 (12.07.). Rueckgabe: (m1, m2)."""
        m1 = self.lauf_stufe_1()
        if mit_zahlung:
            self.zahle('1000.00', ZAHLTAG)
        self.sollstellung(JULI)
        self.mahne(MAHN2)
        return m1, Mahnung.objects.get(mahnstufe=2)

    def text(self, schreiben):
        """Sichtbarer Text des Briefs (aus dem gerenderten HTML, ohne Tags)."""
        import re
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', schreiben.html_gerendert))

    def gebe_frei(self, schreiben):
        """Freigabe wie nach dem Commit (PDF + Versandstoss, Task abgefangen). Rueckgabe: der Task-Mock."""
        with mock.patch(VERSAND_TASK) as versand:
            mahn_anbindung_service._gib_frei(schreiben.pk, self.user)
        return versand


# ---------------------------------------------------------------------------
# Vorlagen-Zuordnung, Seed
# ---------------------------------------------------------------------------

class VorlageCodeTest(MlMixin, NfSollBasis):
    schreiben_entkoppeln = True

    def test_miet_zuordnung_relativ_zur_stufenzahl(self):
        code = mahn_anbindung_service.vorlage_code
        self.assertEqual(code(1, 2, 'miete'), CODE_FRUEH)
        self.assertEqual(code(2, 2, 'miete'), CODE_LETZTE)
        self.assertEqual(code(1, 1, 'miete'), CODE_LETZTE)

    def test_weg_zuordnung_unveraendert(self):
        code = mahn_anbindung_service.vorlage_code
        self.assertEqual((code(1, 2), code(2, 2), code(1, 1)), ('mahnung_stufe_2', 'mahnung_stufe_3', 'mahnung_stufe_3'))
        self.assertEqual(code(1, 2, 'weg'), 'mahnung_stufe_2')

    def test_ungueltige_stufe_und_quelle_blockieren(self):
        for stufe, anzahl in ((0, 2), (3, 2), (2, 1), (None, 2)):
            with self.subTest(stufe=stufe, anzahl=anzahl), self.assertRaises(MahnBlockade):
                mahn_anbindung_service.vorlage_code(stufe, anzahl, 'miete')
        with self.assertRaises(MahnBlockade):
            mahn_anbindung_service.vorlage_code(1, 2, 'gibt_es_nicht')

    def test_quelle_von_personenkonto(self):
        self.assertEqual(mahn_anbindung_service.quelle_von(self.mv.personenkonto), 'miete')
        s = fixtures.szenario(wechsel=False, mahnung=False, vorgang=False)
        self.assertEqual(mahn_anbindung_service.quelle_von(s.konto), 'weg')


class SeedMietVorlagenTest(MlMixin, NfSollBasis):
    schreiben_entkoppeln = True

    def setUp(self):
        super().setUp()
        self.user_seed = User.objects.create_user('seeder', password='x', is_superuser=True)

    def test_standard_seed_legt_keine_miet_vorlagen_an(self):
        from apps.korrespondenz.models import Briefbogen
        with override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix='miet_seed_')):
            seed_service.seede(self.user_seed)
        self.assertFalse(Vorlage.objects.filter(code__startswith='miet_').exists())
        self.assertEqual(Briefbogen.objects.filter(ist_standard=True).count(), 1)

    def test_miet_seed_nur_entwurf_und_idempotent(self):
        erst = seed_service.seede_miet_vorlagen()
        self.assertEqual(sorted(erst.vorlagen_angelegt), [CODE_LETZTE, CODE_FRUEH])
        zweit = seed_service.seede_miet_vorlagen()
        self.assertEqual((zweit.vorlagen_angelegt, sorted(zweit.vorlagen_vorhanden)), ([], [CODE_LETZTE, CODE_FRUEH]))
        self.assertEqual(Vorlage.objects.count(), 2)
        for vorlage in Vorlage.objects.all():
            self.assertIsNone(vorlage.objekt_id)
            self.assertIsNone(vorlage.aktive_version_id)
            self.assertEqual([(v.version, v.status) for v in vorlage.versionen.all()], [(1, 'entwurf')])

    def test_command_flag_legt_miet_vorlagen_an_ohne_flag_nicht(self):
        with override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix='miet_seed_')):
            call_command('seed_korrespondenz', stdout=StringIO())
            self.assertFalse(Vorlage.objects.filter(code__startswith='miet_').exists())
            ausgabe = StringIO()
            call_command('seed_korrespondenz', '--miet-vorlagen', stdout=ausgabe)
            call_command('seed_korrespondenz', '--miet-vorlagen', stdout=StringIO())
        self.assertEqual(Vorlage.objects.filter(code__startswith='miet_').count(), 2)
        self.assertIn(f'Vorlage {CODE_FRUEH}: angelegt', ausgabe.getvalue())

    def test_struktur_platzhalter_dokumentiert_und_ohne_kuendigung(self):
        for daten in seed_daten.MIET_VORLAGEN:
            with self.subTest(code=daten['code']):
                self.assertEqual(seed_service.pruefe_vorlagen_daten(daten), [])
                version = VorlagenVersion(
                    betreff=daten['betreff'], inhalt=daten['inhalt'], eingabefelder=daten['eingabefelder'],
                    pflicht_platzhalter=daten['pflicht_platzhalter'],
                )
                unbekannt = render_service.verwendete_platzhalter(version) - registry.dokumentierte_namen(
                    daten['anlass'], daten['eingabefelder'])
                self.assertEqual(unbekannt, set())
                klartext = (str(daten['inhalt']) + daten['betreff']).lower()
                for wort in ('kündig', 'räumung', 'gericht', 'klage', 'anwalt'):
                    self.assertNotIn(wort, klartext)

    def test_rendern_aus_registry_beispielen_ohne_unaufgeloeste_platzhalter(self):
        for daten in seed_daten.MIET_VORLAGEN:
            with self.subTest(code=daten['code']):
                kontext = {}
                for p in registry.metadaten(daten['anlass']):
                    wert = Decimal(p['beispiel']) if p['typ'] == 'betrag' else p['beispiel']
                    kontext.setdefault(p['gruppe'], {})[p['name'].split('.', 1)[1]] = wert
                kontext['mahnung']['offene_posten'] = [{
                    'faellig_ab': date(2027, 6, 1), 'bezeichnung': 'Miete 06/2027',
                    'betrag_ursprung': Decimal('1428.00'), 'betrag_offen': Decimal('1428.00'),
                }]
                kontext['mahnung']['frist'] = date(2027, 6, 28)
                version = VorlagenVersion(
                    betreff=daten['betreff'], inhalt=daten['inhalt'], eingabefelder=daten['eingabefelder'],
                    pflicht_platzhalter=daten['pflicht_platzhalter'],
                )
                ergebnis = render_service.render(
                    version, kontext, {EINGABE_MIETVERTRAGSNUMMER: 'MV-990401-0001', EINGABE_ZINS_AUFSCHLAG: '9'})
                self.assertTrue(ergebnis.ok, ergebnis.fehler)
                for ausgabe in (ergebnis.html, ergebnis.betreff):
                    self.assertNotIn('{{', ausgabe)
                    self.assertNotIn('{%', ausgabe)
                self.assertIn('MV-990401-0001', ergebnis.betreff)


# ---------------------------------------------------------------------------
# T22: Schreiben Mieter
# ---------------------------------------------------------------------------

class T22SchreibenMieterTest(MietSchreibenBasis):

    def test_stufe_1_empfaenger_einheit_vorlage_und_status(self):
        m1 = self.lauf_stufe_1()
        s = self.schreiben(m1)
        self.assertEqual(s.status, 'zur_pruefung')
        self.assertEqual(s.empfaenger, self.mv.mieter)
        self.assertEqual(s.empfaenger, m1.personenkonto.eigentuemer)       # Mieter per Constraint
        self.assertEqual(s.einheit, self.mv.einheit)
        self.assertEqual(s.objekt, self.objekt)
        self.assertIsNone(s.eigentumsverhaeltnis)
        self.assertEqual(s.vorlage_version.vorlage.code, CODE_FRUEH)
        self.assertEqual(s.unterzeichner, self.objekt.betreuer)
        self.assertEqual(Schreiben.objects.count(), 1)

    def test_snapshot_summe_ist_die_offene_posten_summe_der_mahnung(self):
        m1 = self.lauf_stufe_1()
        zeilen = self.schreiben(m1).eingabewerte[MAHNUNG_OP_SNAPSHOT]
        self.assertEqual(
            [(z['bezeichnung'], z['betrag_ursprung'], z['betrag_offen']) for z in zeilen],
            [('Miete 06/2027', '1428.00', '1428.00')],
        )
        summe = sum((Decimal(z['betrag_offen']) for z in zeilen), Decimal('0'))
        self.assertEqual(summe, m1.offene_posten_summe)
        mahn_anbindung_service._pruefe_summe(m1, self.schreiben(m1).eingabewerte)       # wirft nicht
        falsch = {MAHNUNG_OP_SNAPSHOT: [{**zeilen[0], 'betrag_offen': '1427.99'}]}
        with self.assertRaises(MahnBlockade):
            mahn_anbindung_service._pruefe_summe(m1, falsch)

    def test_snapshot_stufe_2_nach_zahlung_nur_restposten(self):
        _, m2 = self.lauf_stufe_2()
        zeilen = self.schreiben(m2).eingabewerte[MAHNUNG_OP_SNAPSHOT]
        self.assertEqual([(z['bezeichnung'], z['betrag_offen']) for z in zeilen],
                         [('Miete 06/2027', '434.52'), ('Miete 07/2027', '1428.00')])
        self.assertEqual(m2.offene_posten_summe, D('1862.52'))
        self.assertEqual(sum(Decimal(z['betrag_offen']) for z in zeilen), m2.offene_posten_summe)

    def test_snapshot_stufe_2_ohne_zahlung_enthaelt_alte_nebenforderungen(self):
        m1, m2 = self.lauf_stufe_2(mit_zahlung=False)
        zeilen = self.schreiben(m2).eingabewerte[MAHNUNG_OP_SNAPSHOT]
        bezeichnungen = [z['bezeichnung'] for z in zeilen]
        self.assertIn('Mahngebühr 1. Mahnung 14.06.2027', bezeichnungen)
        self.assertEqual(len(zeilen), 4)                      # Juni, Mahngebuehr, Zinsen (alt), Juli
        self.assertEqual(sum(Decimal(z['betrag_offen']) for z in zeilen), m2.offene_posten_summe)
        # die NEUE Gebuehr/Zinsen dieser Mahnung stehen nicht in der Tabelle (eigene Summanden im Brief)
        self.assertEqual([b for b in bezeichnungen if b.startswith('Mahngebühr')], ['Mahngebühr 1. Mahnung 14.06.2027'])
        self.assertEqual(len([b for b in bezeichnungen if b.startswith('Verzugszinsen')]), 1)       # nur die alte Zins-SS

    def test_zinssatz_10_52_nicht_6_52_bei_aufschlag_9(self):
        _, m2 = self.lauf_stufe_2()
        self.assertEqual(m2.zins_aufschlag, D('9.00'))
        s = self.schreiben(m2)
        self.assertEqual(s.vorlage_version.vorlage.code, CODE_LETZTE)
        self.assertEqual(s.eingabewerte[EINGABE_ZINS_AUFSCHLAG], '9')
        kontext = self.kontext(s)['mahnung']
        self.assertEqual((kontext['basiszinssatz'], kontext['zinssatz']), ('1,52 %', '10,52 %'))
        text = self.text(s)
        self.assertIn('10,52 %', text)
        self.assertIn('1,52 %', text)
        self.assertIn('9 Prozentpunkte', text)
        self.assertNotIn('6,52 %', text)

    def test_zinssatz_stufe_1_nutzt_das_halbjahr_des_mahndatums(self):
        m1 = self.lauf_stufe_1()
        self.assertEqual(self.kontext(self.schreiben(m1))['mahnung']['zinssatz'], '10,27 %')       # 1,27 + 9

    def test_verbraucher_aufschlag_5(self):
        self.mv.schuldner_typ = 'verbraucher'
        self.mv.save(update_fields=['schuldner_typ'])
        m1 = self.lauf_stufe_1()
        self.assertEqual(m1.zins_aufschlag, D('5.00'))
        s = self.schreiben(m1)
        self.assertEqual(s.eingabewerte[EINGABE_ZINS_AUFSCHLAG], '5')
        self.assertEqual(self.kontext(s)['mahnung']['zinssatz'], '6,27 %')

    def test_kontextwerte_und_brieftext(self):
        _, m2 = self.lauf_stufe_2()
        s = self.schreiben(m2)
        k = self.kontext(s)['mahnung']
        self.assertEqual(k['stufe'], 2)
        self.assertEqual((k['summe_hauptforderung'], k['gebuehr'], k['zinsen'], k['gesamtbetrag']),
                         (D('1862.52'), D('2.50'), D('7.88'), D('1872.90')))
        self.assertEqual(k['frist'], date(2027, 7, 22))          # 12.07. + 10 Tage, Donnerstag
        text = self.text(s)
        for erwartet in ('1.862,52 €', '2,50 €', '7,88 €', '1.872,90 €', '22.07.2027', 'MV-', 'Einheit 1',
                         'Miete 06/2027', 'Miete 07/2027', 'DE07 5019 0000 0300 2755 32'):
            self.assertIn(erwartet, text)
        self.assertEqual(s.eingabewerte[EINGABE_MIETVERTRAGSNUMMER], self.mv.vertragsnummer)
        self.assertIn(self.mv.vertragsnummer, s.kontext_snapshot[schreiben_service.SNAPSHOT_BETREFF])
        self.assertIn('Herr', ' '.join(self.kontext(s)['empfaenger']['anschrift_zeilen']))
        self.assertTrue(self.kontext(s)['empfaenger']['briefanrede'].startswith('Sehr geehrter Herr'))

    def test_kein_kuendigungstext_auch_bei_kuendigungsschwelle(self):
        """Hinweis KUENDIGUNGSSCHWELLE steht nur im Vorschlag (Design 2) - nie im Brief (T21)."""
        _, m2 = self.lauf_stufe_2()
        lauf = m2.lauf
        self.assertIn(miet_mahnwesen.HINWEIS_KUENDIGUNGSSCHWELLE, lauf.vorschlag['vertraege'][0]['hinweise'])
        text = self.text(self.schreiben(m2)).lower()
        for wort in ('kündig', 'räumung', 'gericht', 'klage'):
            self.assertNotIn(wort, text)

    def test_kontext_liefert_mieter_bankkonto_nur_fuer_miet_mahnungen(self):
        m1 = self.lauf_stufe_1()
        k = self.kontext(self.schreiben(m1))
        self.assertEqual(k['bank']['iban'], 'DE07501900000300275532')
        # ohne Miet-Mahnung bleibt die Bankgruppe fuer ZH-Objekte leer (WEG-Regel unveraendert)
        ohne = kontext_service.baue_kontext(
            'eigentuemer_allgemein', person=self.mv.mieter, objekt=self.objekt, einheit=self.mv.einheit,
            briefbogen=self.briefbogen, heute=date(2027, 6, 14),
        )
        self.assertNotIn('bank', ohne)

    def test_ohne_zinsen_braucht_der_brief_keinen_basiszins(self):
        self.konfig.zinsen_erheben = False
        self.konfig.save()
        Basiszinssatz.objects.all().delete()
        m1 = self.lauf_stufe_1()
        self.assertEqual(m1.zinsen, D('0.00'))
        s = self.schreiben(m1)
        self.assertEqual(s.status, 'zur_pruefung')
        self.assertNotIn('Verzugszinsen', self.text(s))
        self.assertNotIn('zinssatz', self.kontext(s)['mahnung'])

    def kontext(self, s, heute=None):
        return schreiben_service._baue_kontext(s, self.briefbogen, heute or date(2027, 7, 12))

    # --- Kontextaufbau direkt ---------------------------------------------------------------
    def test_basiszins_fehlt_strikt_kein_stiller_rueckfall(self):
        _, m2 = self.lauf_stufe_2()
        s = self.schreiben(m2)
        Basiszinssatz.objects.filter(gueltig_ab=date(2027, 7, 1)).delete()           # 2027-01 (1,27) bliebe als Rueckfall
        with self.assertRaisesMessage(RenderFehler, 'Basiszinssatz'):
            self.kontext(s)
        # kein Rueckfall auf 3,62 % (WEG-Altverhalten) und keiner auf den aelteren Satz
        Basiszinssatz.objects.all().delete()
        with self.assertRaises(RenderFehler):
            self.kontext(s)

    def test_fehlender_basiszins_macht_das_schreiben_nicht_erzeugbar(self):
        """Erzeugung: kontext -> RenderFehler -> Entwurf mit Fehler -> MahnBlockade (nicht 'unerwarteter Fehler')."""
        _, m2 = self.lauf_stufe_2()
        s = self.schreiben(m2)
        Basiszinssatz.objects.filter(gueltig_ab=date(2027, 7, 1)).delete()
        Schreiben.objects.filter(pk=s.pk).update(status='entwurf')
        s.refresh_from_db()
        s = schreiben_service.erneut_erzeugen(s)
        self.assertEqual(s.status, 'entwurf')
        self.assertIn('Basiszinssatz', s.fehler)
        self.assertNotIn('Unerwarteter Fehler', s.fehler)

    def test_erfasse_snapshots_generisch_fuer_mieterkonto(self):
        self.sollstellung(JUNI)
        pk = self.mv.personenkonto
        snap = mahn_anbindung_service.erfasse_snapshots([{'personenkonto_id': str(pk.pk)}], MAHNDATUM)
        eintrag = snap[str(pk.pk)]
        self.assertEqual([(z['bezeichnung'], z['betrag_offen']) for z in eintrag[MAHNUNG_OP_SNAPSHOT]],
                         [('Miete 06/2027', '1428.00')])
        self.assertEqual(eintrag[KONTOAUSZUG_SNAPSHOT]['kopf']['personenkonto'], pk.kontonummer)


# ---------------------------------------------------------------------------
# _mahnfrist: Mieter vs. WEG
# ---------------------------------------------------------------------------

class MahnfristMieterTest(MietSchreibenBasis):

    def mahnung(self, mahndatum, stufe=1):
        lauf = Mahnlauf.objects.create(objekt=self.objekt, ausgefuehrt_von=self.user, quelle='miete', stichtag=mahndatum)
        return Mahnung.objects.create(
            lauf=lauf, personenkonto=self.mv.personenkonto, mahnstufe=stufe, offene_posten_summe=D('1428.00'),
            mahndatum=mahndatum, zins_aufschlag=D('9.00'),
        )

    def frist(self, mahnung, heute):
        refs = kontext_service._Refs(anlass='mahnung_stufe_2', person=self.mv.mieter, objekt=self.objekt,
                                     mahnung=mahnung, heute=heute)
        return kontext_service._mahnfrist(refs)

    def test_frist_haengt_am_mahndatum_nicht_an_heute_rueckwirkender_stichtag(self):
        m = self.mahnung(date(2027, 6, 14))
        self.assertEqual(self.frist(m, heute=date(2027, 6, 14)), date(2027, 6, 28))
        self.assertEqual(self.frist(m, heute=date(2030, 1, 1)), date(2027, 6, 28))        # spaet gerendert, gleiche Frist
        self.assertEqual(self.frist(m, heute=date(2026, 12, 10)), date(2027, 6, 28))

    def test_stufe_2_frist_10_tage(self):
        self.assertEqual(self.frist(self.mahnung(date(2027, 7, 12), stufe=2), heute=date(2030, 1, 1)), date(2027, 7, 22))

    def test_feiertag_im_stichtagsjahr_verschiebt_je_bundesland(self):
        # 18.10.2027 (Mo) + 14 = Mo 01.11.2027: Allerheiligen ist in BY gesetzlicher Feiertag -> Di 02.11.
        m = self.mahnung(date(2027, 10, 18))
        self.assertEqual(self.frist(m, heute=date(2030, 1, 1)), date(2027, 11, 2))
        self.objekt.bundesland = 'BE'
        self.assertEqual(self.frist(m, heute=date(2030, 1, 1)), date(2027, 11, 1))

    def test_wochenende_wird_auf_den_werktag_verschoben(self):
        # 20.06.2027 (So) + 14 = So 04.07. -> Mo 05.07. (wie miet_mahnwesen.fristende)
        self.assertEqual(self.frist(self.mahnung(date(2027, 6, 20)), heute=date(2030, 1, 1)), date(2027, 7, 5))

    def test_fehlendes_bundesland_ist_render_fehler(self):
        m = self.mahnung(date(2027, 6, 14))
        self.objekt.bundesland = ''
        with self.assertRaises(RenderFehler):
            self.frist(m, heute=date(2027, 6, 14))


class WegUnveraendertTest(MietSchreibenBasis):
    """Der WEG-Zweig von ``_gruppe_mahnung``/``_mahnfrist`` bleibt Altverhalten (Basiszins "heute" + 5)."""

    def test_weg_zinssatz_basiszins_plus_5_und_frist_ab_heute(self):
        s = fixtures.szenario(wechsel=False, mahnung=True, vorgang=False)
        s.mahnung.zins_aufschlag = D('9.00')            # wuerde fuer Mieter gelten, fuer WEG nie
        kontext = kontext_service.baue_kontext(
            'mahnung_stufe_1', person=s.person, objekt=s.objekt, einheit=s.einheit, eigentumsverhaeltnis=s.ev,
            mahnung=s.mahnung, briefbogen=s.briefbogen, heute=date(2026, 9, 29),
        )['mahnung']
        self.assertEqual((kontext['basiszinssatz'], kontext['zinssatz']), ('3,62 %', '8,62 %'))
        self.assertEqual(kontext['frist'], date(2026, 10, 13))         # 29.09. + 14 (Staffel), nicht Mahndatum-basiert
        self.assertEqual(kontext_service._ist_miet_mahnung(s.mahnung), False)

    def test_weg_ohne_gepflegten_basiszins_faellt_weiter_zurueck_mieter_nicht(self):
        Basiszinssatz.objects.all().delete()
        s = fixtures.szenario(wechsel=False, mahnung=True, vorgang=False)
        kontext = kontext_service.baue_kontext(
            'mahnung_stufe_1', person=s.person, objekt=s.objekt, einheit=s.einheit, eigentumsverhaeltnis=s.ev,
            mahnung=s.mahnung, briefbogen=s.briefbogen, heute=date(2026, 9, 29),
        )['mahnung']
        self.assertEqual(kontext['basiszinssatz'], '3,62 %')


# ---------------------------------------------------------------------------
# Kanal
# ---------------------------------------------------------------------------

class KanalMieterTest(MietSchreibenBasis):

    def test_ohne_zustimmung_brief(self):
        m1 = self.lauf_stufe_1()
        s = self.schreiben(m1)
        self.assertEqual(s.vorlage_version.vorlage.kanal_standard, 'email')
        self.assertEqual(s.kanal, 'brief')
        self.assertTrue(kanal_service.braucht_brief(s))

    def test_zustellweg_email_ohne_zustimmung_brief(self):
        person = self.mv.mieter
        person.emails = [{'adresse': 'mieter@example.org'}]
        person.zustellweg = 'email'
        person.save()
        self.assertEqual(self.schreiben(self.lauf_stufe_1()).kanal, 'brief')

    def test_mit_zustimmung_stufe_1_email_ohne_brief(self):
        self.mieter_email()
        s = self.schreiben(self.lauf_stufe_1())
        self.assertEqual(s.kanal, 'email')
        self.assertFalse(kanal_service.auch_brief(s))
        self.assertFalse(kanal_service.braucht_brief(s))

    def test_letzte_stufe_brief_pflicht_auch_mit_zustimmung(self):
        self.mieter_email()
        _, m2 = self.lauf_stufe_2()
        s = self.schreiben(m2)
        self.assertEqual(s.vorlage_version.vorlage.code, CODE_LETZTE)
        self.assertEqual(s.kanal, 'email')
        self.assertTrue(kanal_service.auch_brief(s))
        self.assertTrue(kanal_service.braucht_brief(s))

    def test_brief_pflicht_greift_ueber_mahnstufe_unabhaengig_vom_vorlagen_anlass(self):
        """Stufe 2 von 2 (``Mahnung.mahnstufe``/MahnEinstellung): Brief-Pflicht selbst mit der Vorlage der fruehen Stufe."""
        self.mieter_email()
        _, m2 = self.lauf_stufe_2()
        frueh = Vorlage.objects.get(code=CODE_FRUEH)
        self.assertEqual(kanal_service.letzte_stufe_von(m2), 2)
        entscheidung = kanal_service.kanal_aufloesen(
            frueh, self.mv.mieter, mahnstufe=m2.mahnstufe, letzte_stufe=kanal_service.letzte_stufe_von(m2))
        self.assertEqual((entscheidung.kanal, entscheidung.auch_brief), ('email', True))
        stufe_1 = kanal_service.kanal_aufloesen(frueh, self.mv.mieter, mahnstufe=1, letzte_stufe=2)
        self.assertEqual((stufe_1.kanal, stufe_1.auch_brief), ('email', False))

    def test_eine_konfigurierte_stufe_nutzt_die_letzte_vorlage_mit_brief_pflicht(self):
        self.konfig.anzahl_mahnstufen = 1
        self.konfig.save()
        self.mieter_email()
        s = self.schreiben(self.lauf_stufe_1())
        self.assertEqual(s.vorlage_version.vorlage.code, CODE_LETZTE)
        self.assertTrue(kanal_service.braucht_brief(s))

    def test_mieter_haben_keinen_portalweg_versand_laeuft_ueber_mail_oder_druckstapel(self):
        """Freigabe/Versandstoss ueber ``schreiben_service`` (Mail/Druckstapel) - der Portalweg (zustell_service) ist nicht beteiligt."""
        s = self.schreiben(self.lauf_stufe_1())
        with mock.patch('apps.korrespondenz.services.zustell_service.zustelle') as zustelle:
            self.gebe_frei(s)
        zustelle.assert_not_called()


# ---------------------------------------------------------------------------
# Freigabe nach dem Commit (nichts wird versendet)
# ---------------------------------------------------------------------------

class FreigabeNachCommitTest(MietSchreibenBasis):

    def fuehre_mit_commit_aus(self, stichtag=MAHNDATUM):
        lauf = self.freigabe(self.simuliere(stichtag))
        with mock.patch(VERSAND_TASK) as versand, self.captureOnCommitCallbacks(execute=True) as callbacks:
            miet_mahnwesen.fuehre_aus(lauf, self.user)
        return versand, callbacks

    def test_ohne_commit_kein_versandstoss_schreiben_bleibt_zur_pruefung(self):
        self.sollstellung(JUNI)
        lauf = self.freigabe(self.simuliere(MAHNDATUM))
        with mock.patch(VERSAND_TASK) as versand:
            miet_mahnwesen.fuehre_aus(lauf, self.user)                 # TestCase-Transaktion: Callbacks laufen nicht
        versand.assert_not_called()
        self.assertEqual(Schreiben.objects.get().status, 'zur_pruefung')

    def test_on_commit_gibt_frei_setzt_pdf_pfad_und_stoesst_den_versand_an(self):
        self.sollstellung(JUNI)
        versand, callbacks = self.fuehre_mit_commit_aus()
        self.assertEqual(len(callbacks), 1)
        m = Mahnung.objects.get()
        s = self.schreiben(m)
        self.assertEqual(s.status, 'freigegeben')
        self.assertTrue(s.dokument_id)
        self.assertEqual(m.pdf_pfad, s.dokument.datei.name)
        versand.assert_called_once_with(str(s.pk), self.user.pk)
        with s.dokument.datei.open('rb') as datei:
            pdf = pymupdf.open(stream=datei.read(), filetype='pdf')
        text = ' '.join(seite.get_text() for seite in pdf)
        self.assertGreaterEqual(pdf.page_count, 2)                      # Brief + Kontoauszug-Anlage
        for erwartet in ('Mahnung Mietzahlung', 'Miete 06/2027', '1.428,00', '10,27', '28.06.2027', 'Kontoauszug'):
            self.assertIn(erwartet, text)
        self.assertNotIn('{{', text)
        self.assertNotIn('ündig', text)

    def test_kontoauszug_anlage_zeigt_den_stand_nach_den_mahnbuchungen(self):
        self.sollstellung(JUNI)
        self.fuehre_mit_commit_aus()
        daten = self.schreiben(Mahnung.objects.get()).eingabewerte[KONTOAUSZUG_SNAPSHOT]
        texte = ' '.join(p['text'] for p in daten['positionen'])
        self.assertIn('Mahngebühr', texte)
        self.assertEqual(Decimal(daten['saldo']), -D('1434.52'))          # 1428,00 + 2,50 + 4,02

    def test_nichts_wird_versendet_ohne_task_aufruf(self):
        """Das Anlegen des Schreibens selbst stoesst nie einen Versand an (nur on_commit, in Tests abgefangen)."""
        self.sollstellung(JUNI)
        lauf = self.freigabe(self.simuliere(MAHNDATUM))
        with mock.patch(VERSAND_TASK) as versand, mock.patch(
                'apps.korrespondenz.services.mail_versand_service.sende_schreiben') as mail:
            miet_mahnwesen.fuehre_aus(lauf, self.user)
        versand.assert_not_called()
        mail.assert_not_called()


# ---------------------------------------------------------------------------
# T23: Blockade und kompletter Rollback
# ---------------------------------------------------------------------------

class T23BlockadeRollbackTest(MietSchreibenBasis):

    def vorbereitet(self):
        self.sollstellung(JUNI)
        return self.freigabe(self.simuliere(MAHNDATUM))

    def assert_nichts_zurueckgeblieben(self, lauf, vorher):
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(Schreiben.objects.count(), 0)
        lauf.refresh_from_db()
        self.assertEqual((lauf.status, lauf.anzahl_mahnungen), ('freigegeben', 0))

    def test_fehlende_vorlage_blockiert_vor_jeder_buchung(self):
        lauf = self.vorbereitet()
        vorher = self.zustand()
        Vorlage.objects.filter(code=CODE_FRUEH).update(aktiv=False)
        with self.assertRaisesMessage(MahnBlockade, CODE_FRUEH):
            miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assert_nichts_zurueckgeblieben(lauf, vorher)
        # kein Teilzustand: weder Sollstellung (Gebuehr/Zinsen) noch Buchung noch Mahnung/Verzugszins
        self.assertEqual((Mahnung.objects.count(), MietVerzugszins.objects.count()), (0, 0))
        self.assertFalse(MietSollstellung.objects.exclude(typ='miete').exists())

    def test_vorlage_ohne_freigegebene_version_blockiert(self):
        lauf = self.vorbereitet()
        vorher = self.zustand()
        Vorlage.objects.filter(code=CODE_FRUEH).update(aktive_version=None)
        with self.assertRaisesMessage(MahnBlockade, 'keine freigegebene Version'):
            miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assert_nichts_zurueckgeblieben(lauf, vorher)

    def test_blockade_ist_value_error_und_greift_unabhaengig_von_korrespondenz_schalter(self):
        self.assertTrue(issubclass(MahnBlockade, ValueError))
        lauf = self.vorbereitet()
        Vorlage.objects.filter(code=CODE_FRUEH).update(aktiv=False)
        for schalter in (False, True):
            with self.subTest(KORRESPONDENZ_MAHNWESEN_AKTIV=schalter), override_settings(
                    KORRESPONDENZ_MAHNWESEN_AKTIV=schalter), self.assertRaises(MahnBlockade):
                miet_mahnwesen.fuehre_aus(lauf, self.user)

    def test_nur_die_benoetigte_stufe_wird_geprueft(self):
        """Fehlt nur die Vorlage der letzten Stufe, ist ein Lauf der Stufe 1 nicht blockiert."""
        Vorlage.objects.filter(code=CODE_LETZTE).update(aktiv=False)
        m1 = self.lauf_stufe_1()
        self.assertEqual(self.schreiben(m1).vorlage_version.vorlage.code, CODE_FRUEH)

    def test_nicht_erzeugbar_in_der_transaktion_rollt_komplett_zurueck(self):
        """Render-/Layoutfehler (hier: kein eindeutiges Zahlungsverkehrskonto) NACH den Buchungen -> alles zurueck."""
        lauf = self.vorbereitet()
        vorher = self.zustand()
        self.bankkonto.zahlungsverkehr = False
        self.bankkonto.save()
        with mock.patch(VERSAND_TASK) as versand, self.captureOnCommitCallbacks(execute=True):
            with self.assertRaisesMessage(MahnBlockade, 'Schreiben nicht erzeugbar'):
                miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assert_nichts_zurueckgeblieben(lauf, vorher)
        versand.assert_not_called()                                       # on_commit-Callbacks wurden verworfen

    def test_blockade_meldung_nennt_mieter_und_ursache(self):
        lauf = self.vorbereitet()
        self.bankkonto.zahlungsverkehr = False
        self.bankkonto.save()
        with self.assertRaises(MahnBlockade) as ctx:
            miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assertIn(self.mv.mieter.name, str(ctx.exception))
        self.assertIn('bank.iban', str(ctx.exception))

    def test_ein_fehlerhafter_zweiter_vertrag_rollt_auch_den_ersten_zurueck(self):
        mv2 = self.zweiter_vertrag()
        self.mieter_pflegen(mv2)
        self.sollstellung(JUNI)
        self.sollstellung(JUNI, mv=mv2)
        lauf = self.freigabe(self.simuliere(MAHNDATUM))
        self.assertEqual(len(lauf.vorschlag['vertraege']), 2)
        from apps.personen.models import Person
        Person.objects.filter(pk=mv2.mieter_id).update(briefanrede='')    # zweiter Mieter: Brief nicht erzeugbar
        vorher = self.zustand()
        with self.assertRaisesMessage(MahnBlockade, 'Briefanrede'):
            miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assert_nichts_zurueckgeblieben(lauf, vorher)

    def test_basiszins_nach_der_freigabe_geloescht_fehler_je_vertrag_ohne_teilzustand(self):
        """Strikter Basiszins schon in der Zinsrechnung: Vertrag -> Fehlerprotokoll, nichts bleibt zurueck."""
        lauf = self.vorbereitet()
        vorher = self.zustand()
        Basiszinssatz.objects.filter(gueltig_ab=date(2027, 1, 1)).delete()
        erg = miet_mahnwesen.fuehre_aus(lauf, self.user)
        self.assertEqual((erg['ok'], erg['fehler']), (0, 1))
        self.assertEqual(Schreiben.objects.count(), 0)
        self.assertEqual(self.zustand(), vorher)


class T24AnschlussApiTest(MietSchreibenBasis):
    """Miet-Lauf ueber die REST-Schicht: Blockade -> 400 mit Text; Gate bleibt wirksam."""

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.sollstellung(JUNI)

    def lauf_id(self):
        antwort = self.client.post('/api/v1/mahnlaeufe/simulieren/', {
            'objekt': str(self.objekt.pk), 'stichtag': '2027-06-14'}, format='json')
        self.assertEqual(antwort.status_code, 200, antwort.content)
        lauf_id = antwort.json()['lauf_id']
        self.assertEqual(self.client.post(f'/api/v1/mahnlaeufe/{lauf_id}/freigeben/', {}, format='json').status_code, 200)
        return lauf_id

    def test_fehlende_vorlage_400_mit_text_und_nichts_gebucht(self):
        lauf_id = self.lauf_id()
        vorher = self.zustand()
        Vorlage.objects.filter(code=CODE_FRUEH).update(aktiv=False)
        antwort = self.client.post(f'/api/v1/mahnlaeufe/{lauf_id}/ausfuehren/', {}, format='json')
        self.assertEqual(antwort.status_code, 400)
        self.assertIn(CODE_FRUEH, antwort.json()['error'])
        self.assertEqual(self.zustand(), vorher)
        self.assertEqual(Mahnlauf.objects.get(pk=lauf_id).status, 'freigegeben')

    def test_ausfuehren_mit_vorlage_erzeugt_das_schreiben(self):
        lauf_id = self.lauf_id()
        antwort = self.client.post(f'/api/v1/mahnlaeufe/{lauf_id}/ausfuehren/', {}, format='json')
        self.assertEqual(antwort.status_code, 200, antwort.content)
        self.assertEqual(antwort.json()['ok'], 1)
        self.assertEqual(Schreiben.objects.get().status, 'zur_pruefung')

    def test_gate_aus_ausfuehren_400_kein_schreiben(self):
        lauf_id = self.lauf_id()
        with override_settings(MIET_MAHNWESEN_AKTIV=False):
            antwort = self.client.post(f'/api/v1/mahnlaeufe/{lauf_id}/ausfuehren/', {}, format='json')
        self.assertEqual(antwort.status_code, 400)
        self.assertIn('MIET_MAHNWESEN_AKTIV', antwort.json()['error'])
        self.assertEqual(Schreiben.objects.count(), 0)

    def test_gate_aus_simulieren_400(self):
        with override_settings(MIET_MAHNWESEN_AKTIV=False):
            antwort = self.client.post('/api/v1/mahnlaeufe/simulieren/', {'objekt': str(self.objekt.pk)}, format='json')
        self.assertEqual(antwort.status_code, 400)
        self.assertIn('MIET_MAHNWESEN_AKTIV', antwort.json()['error'])


# ---------------------------------------------------------------------------
# Storno
# ---------------------------------------------------------------------------

class StornoSchreibenTest(MietSchreibenBasis):

    def aufgaben(self):
        return list(FrontofficeAufgabe.objects.filter(objekt=self.objekt))

    def test_nicht_versendet_zur_pruefung_wird_verworfen(self):
        m1 = self.lauf_stufe_1()
        s = self.schreiben(m1)
        self.assertEqual(s.status, 'zur_pruefung')
        miet_mahnwesen.storniere_miet_mahnung(m1, 'Irrtum', self.user)
        s.refresh_from_db()
        self.assertEqual(s.status, 'verworfen')
        self.assertEqual(self.aufgaben(), [])
        self.assertEqual(Schreiben.objects.count(), 1)                    # nichts geloescht
        m1.refresh_from_db()
        self.assertIsNotNone(m1.storniert_am)

    def test_freigegeben_nicht_versendet_bleibt_mit_korrekturaufgabe(self):
        m1 = self.lauf_stufe_1()
        s = self.schreiben(m1)
        self.gebe_frei(s)
        s.refresh_from_db()
        self.assertEqual(s.status, 'freigegeben')
        miet_mahnwesen.storniere_miet_mahnung(m1, 'Falscher Betrag', self.user)
        s.refresh_from_db()
        self.assertEqual(s.status, 'freigegeben')                         # revisionssicheres PDF bleibt
        self.assertTrue(s.dokument_id)
        (aufgabe,) = self.aufgaben()
        self.assertEqual((aufgabe.aufgabe_typ, aufgabe.status, aufgabe.objekt), ('schreiben_zur_pruefung', 'offen', self.objekt))
        self.assertIn('Korrekturschreiben', aufgabe.beschreibung)
        self.assertIn(s.nummer, aufgabe.beschreibung)
        self.assertIn('Falscher Betrag', aufgabe.beschreibung)
        self.assertIn('freigegeben', aufgabe.beschreibung)
        self.assertEqual(aufgabe.einheit_nr, self.mv.einheit.einheit_nr)

    def test_versendet_bleibt_mit_korrekturaufgabe(self):
        m1 = self.lauf_stufe_1()
        s = self.schreiben(m1)
        self.gebe_frei(s)
        Schreiben.objects.filter(pk=s.pk).update(status='versendet', versendet_am=timezone.now())
        miet_mahnwesen.storniere_miet_mahnung(m1, 'Irrtum', self.user)
        s.refresh_from_db()
        self.assertEqual(s.status, 'versendet')
        (aufgabe,) = self.aufgaben()
        self.assertIn('Korrekturschreiben', aufgabe.beschreibung)
        self.assertIn('bereits versendet', aufgabe.beschreibung)

    def test_mahnung_ohne_schreiben_storno_ohne_aufgabe(self):
        m1 = self.lauf_stufe_1()
        Schreiben.objects.all().delete()
        self.assertEqual(mahn_anbindung_service.behandle_storno(m1, self.user), 'kein_schreiben')
        miet_mahnwesen.storniere_miet_mahnung(m1, 'Irrtum', self.user)
        self.assertEqual(self.aufgaben(), [])

    def test_behandle_storno_rueckgabewerte(self):
        m1 = self.lauf_stufe_1()
        s = self.schreiben(m1)
        self.assertEqual(mahn_anbindung_service.behandle_storno(m1, self.user), 'verworfen')
        self.assertEqual(mahn_anbindung_service.behandle_storno(m1, self.user), 'verworfen')      # idempotent
        Schreiben.objects.filter(pk=s.pk).update(status='versendet')
        self.assertEqual(mahn_anbindung_service.behandle_storno(m1, self.user), 'korrektur')

    def test_storno_abgelehnt_laesst_das_schreiben_unveraendert(self):
        """Gebuehr bezahlt -> Storno 400 (4d-4) -> das Schreiben wird NICHT angefasst (gleiche Transaktion)."""
        m1 = self.lauf_stufe_1()
        self.zahle('2.50', date(2027, 6, 15))
        with self.assertRaises(ValidationError):
            miet_mahnwesen.storniere_miet_mahnung(m1, 'Irrtum', self.user)
        self.assertEqual(self.schreiben(m1).status, 'zur_pruefung')
        self.assertEqual(self.aufgaben(), [])

    def test_storno_der_stufe_2_laesst_das_schreiben_der_stufe_1_unberuehrt(self):
        m1, m2 = self.lauf_stufe_2()
        miet_mahnwesen.storniere_miet_mahnung(m2, 'Irrtum', self.user)
        self.assertEqual(self.schreiben(m2).status, 'verworfen')
        self.assertEqual(self.schreiben(m1).status, 'zur_pruefung')
        self.assertEqual(Mahnung.objects.filter(storniert_am__isnull=True).count(), 1)
        self.assertEqual(MahnungMietPosten.objects.filter(storniert_am__isnull=True, mahnung=m1).count(), 1)


# ---------------------------------------------------------------------------
# Regression: WEG-Pfad und Abgrenzung
# ---------------------------------------------------------------------------

class WegPfadUnveraendertTest(MietSchreibenBasis):

    def test_weg_vorlagen_und_pruefung_unveraendert(self):
        self.assertEqual(mahn_anbindung_service.VORLAGE_LETZTE_STUFE, 'mahnung_stufe_3')
        self.assertEqual(mahn_anbindung_service.VORLAGE_FRUEHERE_STUFE, 'mahnung_stufe_2')
        with self.assertRaisesMessage(MahnBlockade, 'KORRESPONDENZ_MAHNWESEN_AKTIV abschalten'):
            mahn_anbindung_service.pruefe_vorlagen([1], self.objekt, 2)
        with self.assertRaisesMessage(MahnBlockade, 'seed_korrespondenz --miet-vorlagen'):
            Vorlage.objects.filter(code=CODE_FRUEH).update(aktiv=False)
            mahn_anbindung_service.pruefe_vorlagen([1], self.objekt, 2, quelle='miete')

    def test_miet_vorlagen_ersetzen_keine_weg_vorlagen(self):
        self.assertFalse(Vorlage.objects.filter(code__in=('mahnung_stufe_2', 'mahnung_stufe_3')).exists())
        self.assertEqual(Vorlage.objects.count(), 2)

    def test_mieter_objekt_ist_kein_weg_brief(self):
        s = self.schreiben(self.lauf_stufe_1())
        kontext = self.kontext_fuer(s)
        self.assertFalse(kontext['objekt']['ist_weg'])
        self.assertEqual(brief_layout_service.baue_fusszeile(self.briefbogen, kontext)['typ'], 'firma')

    def kontext_fuer(self, s):
        return schreiben_service._baue_kontext(s, self.briefbogen, date(2027, 6, 14))
