"""reset_testdaten (config/urls.py): Loeschreihenfolge mit den Mietmodellen (Stufe 3/4) und 403 fuer Fremd-E-Mail."""
from datetime import date

from rest_framework.test import APIClient

from apps.buchhaltung.models import (
    Buchung, LastschriftLauf, MietSollstellung, MietSollstellungPosition, MietSollstellungslauf,
    MietZahlung, MietZahlungZuordnung,
)
from apps.buchhaltung.services.miet_sollstellungslauf_service import fuehre_aus
from apps.buchhaltung.services.miet_zahlung_service import (
    belaste_ruecklastschriftgebuehr, ruecklastschrift_miet_zahlung,
)
from apps.buchhaltung.tests.miet_lastschrift_hilfen import D, EINZUG, MAERZ, LsIstBasis
from apps.konten.models import Konto, Personenkonto
from apps.personen.models import Mietvertrag, Person

URL = '/api/v1/reset-testdaten/'
RESET_EMAIL = 'p.maurer@demme-immobilien.de'


class ResetTestdatenTest(LsIstBasis):

    def _bestand_aufbauen(self):
        """Sollstellung (ueber den Lauf), Mieter-Lastschriftlauf mit Zahlung + Ruecklastschrift, manuelle Zahlung."""
        fuehre_aus(self.objekt, date(2027, 2, 1), self.user)
        fuehre_aus(self.objekt, MAERZ, self.user)
        lauf = self.lauf()
        z = self.zahlung_zu(lauf)
        ruecklastschrift_miet_zahlung(z, self.user, 'AM04', date(2027, 3, 3), self.bank_konto)
        # Stufe 4d-2: Weiterbelastung (MietSollstellung -> PROTECT -> MietZahlung und Kontoumsatz)
        Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41941', kontoname='RLG', kontoart='standard')
        belaste_ruecklastschriftgebuehr(
            z, D('5.00'), date(2027, 3, 3), 'keine_deckung', self.user,
            gebuehr_kontoumsatz=self.neuer_kontoumsatz('-5.00', date(2027, 3, 3)),
        )
        self.assertTrue(MietSollstellung.objects.filter(typ='ruecklastschriftgebuehr').exists())
        self.zahle('100.00')
        # Ist-Versteuerung bucht bei der Sollstellung nichts: eine Soll-artige Buchung mit Verweis nachstellen
        ss = MietSollstellung.objects.filter(personenkonto=self.mv.personenkonto).first()
        self.neue_kopfbuchung(miet_sollstellung=ss)
        self.assertTrue(MietSollstellungslauf.objects.exists())
        self.assertTrue(MietZahlung.objects.filter(quelle='lastschrift').exists())
        self.assertTrue(MietZahlungZuordnung.objects.filter(buchung_netto__isnull=False).exists())
        self.assertTrue(Buchung.objects.filter(miet_sollstellung__isnull=False).exists())
        self.assertTrue(MietZahlung.objects.filter(storno_buchung__isnull=False).exists())

    def _client(self, email):
        self.user.email = email
        self.user.save(update_fields=['email'])
        client = APIClient()
        client.force_authenticate(self.user)
        return client

    def test_reset_loescht_mietmodelle_und_laeuft_durch(self):
        self._bestand_aufbauen()
        resp = self._client(RESET_EMAIL).post(URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data['ok'])
        for modell in (MietZahlungZuordnung, MietZahlung, MietSollstellungPosition, MietSollstellung,
                       MietSollstellungslauf, LastschriftLauf, Buchung):
            self.assertEqual(modell.objects.count(), 0, modell.__name__)
        geloescht = resp.data['geloescht']
        for schluessel in ('miet_zahlung_zuordnungen', 'miet_zahlungen', 'miet_sollstellung_positionen',
                           'miet_sollstellungen', 'miet_sollstellungslaeufe', 'lastschrift_laeufe', 'buchungen'):
            self.assertGreater(geloescht[schluessel], 0, schluessel)

    def test_stammdaten_bleiben_bestehen(self):
        self._bestand_aufbauen()
        vorher = (Mietvertrag.objects.count(), Person.objects.count(), Personenkonto.objects.count())
        self.assertEqual(self._client(RESET_EMAIL).post(URL).status_code, 200)
        self.assertEqual((Mietvertrag.objects.count(), Person.objects.count(), Personenkonto.objects.count()), vorher)

    def test_leerer_bestand_ohne_miete_laeuft_durch(self):
        self.assertEqual(self._client(RESET_EMAIL).post(URL).status_code, 200)

    def test_fremde_email_403_und_nichts_geloescht(self):
        self._bestand_aufbauen()
        buchungen = Buchung.objects.count()
        resp = self._client('anderer@example.de').post(URL)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(Buchung.objects.count(), buchungen)
        self.assertTrue(MietZahlung.objects.exists())

    def test_nicht_angemeldet_abgewiesen(self):
        self.assertIn(APIClient().post(URL).status_code, (401, 403))
