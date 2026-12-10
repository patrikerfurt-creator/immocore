"""Stufe 4d-2, T10: Weiterbelastung der Ruecklastschriftgebuehr (Design 4d, Abschnitt 4, M11).

Nur bei zurueckgegebener Lastschrift, nur bei vom Mieter zu vertretender Rueckgabe (grund_code Pflicht),
0 < betrag <= tatsaechlich belastete Bankgebuehr (Kontoumsatz bzw. Beleg-Hinweis), hoechstens eine je Zahlung,
kein Aufschlag; die Bankgebuehr selbst wird nicht gebucht. Service und REST-Endpunkt
POST /api/v1/miet-zahlungen/<id>/ruecklastschrift-gebuehr/.
"""
from datetime import date

from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.buchhaltung.models import Buchung, Kontoumsatz, MietSollstellung, MietZahlungZuordnung
from apps.buchhaltung.services.miet_zahlung_service import (
    RLG_GRUND_CODES, belaste_ruecklastschriftgebuehr, ruecklastschrift_miet_zahlung,
    storniere_ruecklastschriftgebuehr,
)
from apps.buchhaltung.tests.miet_basis import D, lege_objekt
from apps.buchhaltung.tests.miet_nebenforderung_hilfen import NfLsBasis, NfLsIstBasis

RUECK = date(2027, 3, 3)
GRUND = 'keine_deckung'
URL = '/api/v1/miet-zahlungen/{}/ruecklastschrift-gebuehr/'


class _Rlg:
    """Mixin: Februar-Sollstellung, per Lastschrift eingezogen und zurueckgegeben."""

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()
        self.z = self.zahlung_zu(self.lauf())
        ruecklastschrift_miet_zahlung(self.z, self.user, 'AM04', RUECK, self.bank_konto)
        self.z.refresh_from_db()

    def belaste(self, betrag='5.00', datum=RUECK, grund=GRUND, ku=None, zahlung=None, **kw):
        if ku is None and 'beleg_hinweis' not in kw:
            kw['beleg_hinweis'] = 'Kontoauszug 03.03.2027: Rücklastschriftentgelt'
        return belaste_ruecklastschriftgebuehr(zahlung or self.z, D(betrag), datum, grund, self.user,
                                               gebuehr_kontoumsatz=ku, **kw)

    def gebuehr_ku(self, betrag='-5.00'):
        return self.neuer_kontoumsatz(betrag, RUECK)

    def zustand(self):
        self.z.refresh_from_db()
        return (MietSollstellung.objects.count(), Buchung.objects.count(), self.z.status, self.z.betrag_zugeordnet)


# ---------------------------------------------------------------------------
# Buchung und Felder
# ---------------------------------------------------------------------------

class RlgSollTest(_Rlg, NfLsBasis):

    def test_t10_soll_buchung_pk_an_41941_nicht_steuerbar(self):
        ku = self.gebuehr_ku('-5.00')
        vorher = Buchung.objects.count()
        ss = self.belaste('5.00', ku=ku)
        neue = list(Buchung.objects.filter(miet_sollstellung=ss))
        self.assertEqual(Buchung.objects.count(), vorher + 1)             # nur diese eine Buchung (Bankgebuehr nicht gebucht)
        b, = neue
        self.assertIsNone(b.soll_konto)
        self.assertEqual((b.haben_konto.kontonummer, b.personenkonto, b.betrag, b.buchungsart.nr),
                         ('41941', self.mv.personenkonto, D('5.00'), '941'))
        self.assertEqual((b.steuer_kz, b.ust_satz, b.belegnr, b.buchungsdatum), ('nicht_steuerbar', None, ss.opos_nr, RUECK))
        self.assertEqual(b.buchungstext, f'Rücklastschriftgebühr 03.03.2027 {self.mv.vertragsnummer}')

    def test_felder_und_nachweis(self):
        ku = self.gebuehr_ku('-5.00')
        ss = self.belaste('4.20', ku=ku, grund='widerspruch_unberechtigt')
        self.assertEqual((ss.typ, ss.bezug_zahlung_id, ss.mahnung_id, ss.lauf_id), ('ruecklastschriftgebuehr', self.z.id, None, None))
        self.assertEqual((ss.grund_code, ss.gebuehr_kontoumsatz_id, ss.beleg_hinweis), ('widerspruch_unberechtigt', ku.id, ''))
        self.assertEqual((ss.summe_brutto, ss.summe_ust, ss.ist_betrag, ss.faellig_am, ss.periode),
                         (D('4.20'), D('0'), D('0'), RUECK, date(2027, 3, 1)))
        self.assertEqual((ss.umsatzsteuer_option, ss.status), (False, 'offen'))
        # ohne Kontoumsatz: Beleg-Hinweis wird gespeichert
        self.assertEqual(ss.positionen.get().erloeskonto.kontonummer, '41941')

    def test_saldo_rueckstand_plus_gebuehr_und_bankgebuehr_nicht_saldiert(self):
        self.assertEqual(self.saldo(), D('-1428.00'))
        self.belaste('5.00', ku=self.gebuehr_ku('-5.00'))
        self.assertEqual(self.saldo(), D('-1433.00'))
        # Bankgebuehr selbst: keine Buchung auf Aufwandskonten (55xxx), der Kontoumsatz bleibt unveraendert
        self.assertFalse(Buchung.objects.filter(haben_konto__kontonummer__startswith='55').exists())
        self.assertFalse(Buchung.objects.filter(soll_konto__kontonummer__startswith='55').exists())
        self.assertEqual(Kontoumsatz.objects.get(betrag=D('-5.00')).status, 'importiert')

    def test_default_datum_und_grund_codes(self):
        self.assertEqual(set(RLG_GRUND_CODES), {
            'keine_deckung', 'widerspruch_unberechtigt', 'konto_erloschen', 'sonstiges_vom_mieter_zu_vertreten',
        })
        for code in RLG_GRUND_CODES:
            ss = self.belaste('5.00', grund=code)
            self.assertEqual(ss.grund_code, code)
            storniere_ruecklastschriftgebuehr(ss, 'Test', self.user)


class RlgIstTest(_Rlg, NfLsIstBasis):

    def test_t10_ist_keine_buchung_bei_entstehung_teilbuchung_bei_zahlung(self):
        vorher = Buchung.objects.count()
        ss = self.belaste('5.00')
        self.assertEqual(Buchung.objects.count(), vorher)
        self.assertEqual(ss.buchungsmethode, 'ist')
        z2 = self.zahle('5.00', date(2027, 3, 10), sollstellungs_ids=[ss.id])
        t, = Buchung.objects.filter(miet_zahlung=z2, parent_buchung=z2.buchung)
        self.assertIsNone(t.soll_konto)
        self.assertEqual((t.haben_konto.kontonummer, t.personenkonto, t.betrag, t.buchungsart.nr),
                         ('41941', self.mv.personenkonto, D('5.00'), '941'))
        self.assertEqual((t.steuer_kz, t.ust_satz), ('nicht_steuerbar', None))
        self.assertEqual(t.buchungstext, f'Zahlung Rücklastschriftgebühr 03.03.2027 {self.mv.vertragsnummer}')
        zu, = MietZahlungZuordnung.objects.filter(zahlung=z2)
        self.assertEqual((zu.tilgungsstufe, zu.ust_teil), ('kosten', D('0')))

    def test_gebuehr_wird_vor_der_miete_getilgt(self):
        ss = self.belaste('5.00')
        z2 = self.zahle('100.00', date(2027, 3, 10))
        ss.refresh_from_db()
        self.assertEqual(ss.ist_betrag, D('5.00'))
        self.assertEqual(z2.betrag_zugeordnet, D('100.00'))
        self.assertEqual(MietZahlungZuordnung.objects.filter(zahlung=z2).order_by('erstellt_am').first().tilgungsstufe, 'kosten')


# ---------------------------------------------------------------------------
# Voraussetzungen und Fehlerfaelle
# ---------------------------------------------------------------------------

class RlgVoraussetzungenTest(_Rlg, NfLsBasis):

    def test_nur_bei_zurueckgegebener_lastschrift(self):
        mv2 = self.neuer_vertrag_mit_mandat()
        self.sollstellung(mv=mv2)
        aktiv = self.zahlung_zu(self.lauf(mietvertrag_ids=[mv2.id]), mv=mv2)
        vorher = self.zustand()
        with self.assertRaisesMessage(ValidationError, 'zurückgegebene Lastschrift'):
            self.belaste(zahlung=aktiv)
        manuell = self.zahle('10.00', date(2027, 2, 10), mv=mv2)             # quelle 'manuell'
        with self.assertRaises(ValidationError):
            self.belaste(zahlung=manuell)
        from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
        storniere_miet_zahlung(manuell, 'weg', self.user)                    # status 'storniert' (quelle manuell)
        with self.assertRaises(ValidationError):
            self.belaste(zahlung=manuell)
        self.assertEqual(MietSollstellung.objects.filter(typ='ruecklastschriftgebuehr').count(), 0)
        self.assertEqual(vorher[0], self.zustand()[0])

    def test_betrag_ueber_bankgebuehr_fehler_kein_aufschlag(self):
        ku = self.gebuehr_ku('-5.00')
        with self.assertRaisesMessage(ValidationError, 'tatsächlich belastete Bankgebühr'):
            self.belaste('5.01', ku=ku)
        self.assertEqual(MietSollstellung.objects.filter(typ='ruecklastschriftgebuehr').count(), 0)
        ss = self.belaste('5.00', ku=ku)                                      # genau die Gebuehr: ok
        self.assertEqual(ss.summe_brutto, D('5.00'))

    def test_ohne_kontoumsatz_beleg_hinweis_pflicht(self):
        with self.assertRaisesMessage(ValidationError, 'Beleg-Hinweis'):
            belaste_ruecklastschriftgebuehr(self.z, D('5.00'), RUECK, GRUND, self.user)
        with self.assertRaises(ValidationError):
            belaste_ruecklastschriftgebuehr(self.z, D('5.00'), RUECK, GRUND, self.user, beleg_hinweis='   ')
        ss = belaste_ruecklastschriftgebuehr(self.z, D('5.00'), RUECK, GRUND, self.user, beleg_hinweis='Beleg 4711')
        self.assertEqual((ss.beleg_hinweis, ss.gebuehr_kontoumsatz_id), ('Beleg 4711', None))

    def test_betrag_muss_positiv_cent_genau_decimal_sein(self):
        for betrag in (D('0'), D('-1.00'), D('2.505')):
            with self.assertRaises(ValidationError, msg=str(betrag)):
                belaste_ruecklastschriftgebuehr(self.z, betrag, RUECK, GRUND, self.user, beleg_hinweis='x')
        with self.assertRaises(TypeError):
            belaste_ruecklastschriftgebuehr(self.z, 5.0, RUECK, GRUND, self.user, beleg_hinweis='x')

    def test_zweite_weiterbelastung_fehler_nach_storno_wieder_moeglich(self):
        erste = self.belaste('5.00')
        with self.assertRaisesMessage(ValidationError, 'bereits weiterbelastet'):
            self.belaste('1.00')
        self.assertEqual(MietSollstellung.objects.filter(typ='ruecklastschriftgebuehr', storniert_am__isnull=True).count(), 1)
        storniere_ruecklastschriftgebuehr(erste, 'Betrag falsch', self.user)
        zweite = self.belaste('4.00')
        self.assertEqual(zweite.summe_brutto, D('4.00'))

    def test_grund_code_pflicht_und_nur_vom_mieter_zu_vertreten(self):
        for code in ('', None, 'vermieterfehler', 'sonstiges'):
            with self.assertRaises(ValidationError, msg=repr(code)) as ctx:
                self.belaste('5.00', grund=code)
            self.assertIn('Mieter', ' '.join(ctx.exception.messages))
            self.assertIn('Fehler des Vermieters', ' '.join(ctx.exception.messages))
        self.assertEqual(MietSollstellung.objects.filter(typ='ruecklastschriftgebuehr').count(), 0)

    def test_datum_nicht_vor_einzug_nicht_in_der_zukunft(self):
        with self.assertRaisesMessage(ValidationError, 'vor dem Einzugsdatum'):
            self.belaste(datum=date(2027, 2, 27))
        with self.assertRaisesMessage(ValidationError, 'Zukunft'):
            self.belaste(datum=date(2027, 12, 16))

    def test_kontoumsatz_muss_belastung_im_selben_objekt_sein_und_nur_einmal(self):
        with self.assertRaisesMessage(ValidationError, 'negativ'):
            self.belaste('5.00', ku=self.gebuehr_ku('5.00'))
        fremd = Kontoumsatz.objects.create(
            objekt=lege_objekt('990402'), sha256_hash='fremd-1', betrag=D('-5.00'), buchungsdatum=RUECK,
            auftraggeber_name='Bank', verwendungszweck='Gebuehr',
        )
        with self.assertRaisesMessage(ValidationError, 'Objekt'):
            self.belaste('5.00', ku=fremd)
        ku = self.gebuehr_ku('-5.00')
        erste = self.belaste('5.00', ku=ku)
        with self.assertRaisesMessage(ValidationError, 'bereits'):
            self.belaste('5.00', ku=ku, zahlung=self._zweite_zurueckgegebene())
        storniere_ruecklastschriftgebuehr(erste, 'frei', self.user)
        self.belaste('5.00', ku=ku, zahlung=self._zweite_zurueckgegebene())

    def _zweite_zurueckgegebene(self):
        if getattr(self, '_z2', None) is None:
            mv2 = self.neuer_vertrag_mit_mandat()
            self.sollstellung(mv=mv2)
            z2 = self.zahlung_zu(self.lauf(mietvertrag_ids=[mv2.id]), mv=mv2)
            ruecklastschrift_miet_zahlung(z2, self.user, 'AM04', RUECK, self.bank_konto)
            self._z2 = z2
        return self._z2

    def test_fehler_hinterlassen_nichts(self):
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            self.belaste('5.00', grund='falsch')
        with self.assertRaises(ValidationError):
            self.belaste('5.00', datum=date(2027, 2, 1))
        self.assertEqual(self.zustand(), vorher)

    def test_storniere_ruecklastschriftgebuehr_guards(self):
        ss = self.belaste('5.00')
        with self.assertRaises(ValidationError):
            storniere_ruecklastschriftgebuehr(ss, '', self.user)             # Grund Pflicht
        with self.assertRaises(ValidationError):
            storniere_ruecklastschriftgebuehr(self.ss, 'x', self.user)       # Miete ist keine RLG
        storniere_ruecklastschriftgebuehr(ss, 'ok', self.user)
        ss.refresh_from_db()
        self.assertEqual(ss.status, 'storniert')
        gegen = Buchung.objects.get(storno_von__miet_sollstellung=ss)
        self.assertEqual((gegen.soll_konto.kontonummer, gegen.steuer_kz, gegen.ust_satz), ('41941', 'nicht_steuerbar', None))
        self.assertEqual(self.saldo(), D('-1428.00'))


# ---------------------------------------------------------------------------
# REST
# ---------------------------------------------------------------------------

class RlgApiTest(_Rlg, NfLsBasis):

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def post(self, **body):
        return self.client.post(URL.format(self.z.id), body, format='json')

    def test_201_mit_sollstellung_und_kontoumsatz(self):
        ku = self.gebuehr_ku('-5.00')
        antwort = self.post(betrag='5.00', datum='2027-03-03', grund_code='keine_deckung', kontoumsatz_id=str(ku.id))
        self.assertEqual(antwort.status_code, 201, antwort.content)
        d = antwort.data
        self.assertEqual((d['typ'], d['summe_brutto'], d['summe_ust'], d['status']), ('ruecklastschriftgebuehr', '5.00', '0.00', 'offen'))
        self.assertEqual((d['bezug_zahlung_id'], d['grund_code'], d['gebuehr_kontoumsatz_id']),
                         (str(self.z.id), 'keine_deckung', str(ku.id)))
        self.assertEqual(d['faellig_am'], '2027-03-03')
        pos, = d['positionen']
        self.assertEqual((pos['ba_nr'], pos['erloeskonto_nr'], pos['ust_satz'], pos['brutto']), ('941', '41941', None, '5.00'))
        self.assertEqual(Buchung.objects.filter(miet_sollstellung__id=d['id']).count(), 1)

    def test_201_mit_beleg_hinweis_und_default_datum_heute(self):
        antwort = self.post(betrag='3.50', grund_code='konto_erloschen', beleg_hinweis='Kontoauszug vom 03.03.')
        self.assertEqual(antwort.status_code, 201, antwort.content)
        self.assertEqual((antwort.data['faellig_am'], antwort.data['beleg_hinweis']), ('2027-12-15', 'Kontoauszug vom 03.03.'))

    def test_400_aktive_zahlung(self):
        mv2 = self.neuer_vertrag_mit_mandat()
        self.sollstellung(mv=mv2)
        aktiv = self.zahlung_zu(self.lauf(mietvertrag_ids=[mv2.id]), mv=mv2)
        antwort = self.client.post(URL.format(aktiv.id), {'betrag': '5.00', 'grund_code': GRUND, 'beleg_hinweis': 'x'}, format='json')
        self.assertEqual(antwort.status_code, 400, antwort.content)
        self.assertIn('zurückgegebene Lastschrift', antwort.data['error'])

    def test_400_fehlende_oder_falsche_angaben(self):
        faelle = [
            ({'grund_code': GRUND, 'beleg_hinweis': 'x'}, 'betrag'),                 # betrag fehlt
            ({'betrag': 'abc', 'grund_code': GRUND, 'beleg_hinweis': 'x'}, 'Betrag'),
            ({'betrag': '5.00', 'beleg_hinweis': 'x'}, 'grund_code'),                # grund_code fehlt
            ({'betrag': '5.00', 'grund_code': 'vermieterfehler', 'beleg_hinweis': 'x'}, 'Mieter'),
            ({'betrag': '5.00', 'grund_code': GRUND}, 'Beleg-Hinweis'),              # kein Nachweis
            ({'betrag': '0', 'grund_code': GRUND, 'beleg_hinweis': 'x'}, 'größer als 0'),
            ({'betrag': '5.00', 'grund_code': GRUND, 'beleg_hinweis': 'x', 'datum': '03.03.2027'}, 'datum'),
            ({'betrag': '5.00', 'grund_code': GRUND, 'kontoumsatz_id': 'kaputt'}, 'ungültige ID'),
        ]
        for body, teil in faelle:
            antwort = self.post(**body)
            self.assertEqual(antwort.status_code, 400, (body, antwort.content))
            self.assertIn(teil, antwort.data['error'], body)
        self.assertEqual(MietSollstellung.objects.filter(typ='ruecklastschriftgebuehr').count(), 0)

    def test_400_betrag_ueber_bankgebuehr_und_doppelt(self):
        ku = self.gebuehr_ku('-5.00')
        antwort = self.post(betrag='6.00', grund_code=GRUND, kontoumsatz_id=str(ku.id))
        self.assertEqual(antwort.status_code, 400)
        self.assertIn('übersteigt', antwort.data['error'])
        self.assertEqual(self.post(betrag='5.00', grund_code=GRUND, kontoumsatz_id=str(ku.id)).status_code, 201)
        zweite = self.post(betrag='1.00', grund_code=GRUND, beleg_hinweis='x')
        self.assertEqual(zweite.status_code, 400)
        self.assertIn('bereits weiterbelastet', zweite.data['error'])

    def test_unbekannter_kontoumsatz_404_artig_400(self):
        antwort = self.post(betrag='5.00', grund_code=GRUND, kontoumsatz_id='11111111-1111-1111-1111-111111111111')
        self.assertEqual(antwort.status_code, 400)
        self.assertIn('Kontoumsatz nicht gefunden', antwort.data['error'])

    def test_ohne_login_nicht_erlaubt(self):
        antwort = APIClient().post(URL.format(self.z.id), {'betrag': '5.00', 'grund_code': GRUND}, format='json')
        self.assertIn(antwort.status_code, (401, 403))
