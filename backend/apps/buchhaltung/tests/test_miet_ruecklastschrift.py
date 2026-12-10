"""Stufe 4c-2: manuelle Ruecklastschrift einer Mieter-Lastschrift (T12) — Ist und Soll, Fehlerfaelle, Folgeeinzug."""
from datetime import date

from django.core.exceptions import ValidationError
from django.db.models import Sum

from apps.buchhaltung.models import (
    Buchung, MietSollstellung, MietSollstellungPosition, MietZahlung, MietZahlungZuordnung,
)
from apps.buchhaltung.services.ebanking_buchungs_service import storniere
from apps.buchhaltung.services.miet_zahlung_service import (
    hebe_zuordnung_auf, ruecklastschrift_miet_zahlung, verrechne_guthaben,
)
from apps.buchhaltung.tests.miet_lastschrift_hilfen import (
    D, EINZUG, MAERZ, LsBasis, LsIstBasis, lege_wj,
)
from apps.buchhaltung.tests.miet_zahlung_hilfen import Z1
from apps.konten.models import Konto
from apps.konten.services.personenkonto_service import baue_kontoauszug, saldi_je_personenkonto

RUECK = date(2027, 3, 3)
GRUND = 'Konto nicht gedeckt (AM04)'


class _Rueck:
    """Mixin: Sollstellung Februar, Lastschriftlauf, Zugriff auf die Lastschrift-Zahlung."""

    def setUp(self):
        super().setUp()
        self.ss = self.sollstellung()
        self.lauf1 = self.lauf()
        self.z = self.zahlung_zu(self.lauf1)

    def rueck(self, zahlung=None, datum=RUECK, grund=GRUND, bank=None, **kw):
        return ruecklastschrift_miet_zahlung(zahlung or self.z, self.user, grund, datum, bank or self.bank_konto, **kw)

    def saldo(self):
        pk = self.mv.personenkonto
        return saldi_je_personenkonto([pk])[pk.id]['saldo']

    def zustand(self):
        """Alles, was sich bei einem abgebrochenen Vorgang nicht veraendern darf."""
        self.z.refresh_from_db()
        self.ss.refresh_from_db()
        return (
            Buchung.objects.count(), self.z.status, self.z.betrag_zugeordnet, self.z.storno_buchung_id,
            self.ss.ist_betrag, MietZahlungZuordnung.objects.filter(storniert_am__isnull=True).count(),
            sorted(MietSollstellungPosition.objects.values_list('ist_betrag_split', flat=True)),
        )


class RuecklastschriftIstTest(_Rueck, LsIstBasis):

    def test_gegenbuchungen_vollstaendig_kopf_soll_pk_haben_bank(self):
        kopf = self.kopf(self.z)
        z = self.rueck()
        gegen_kopf = Buchung.objects.get(storno_von=kopf)
        self.assertEqual(
            (gegen_kopf.soll_konto, gegen_kopf.haben_konto, gegen_kopf.personenkonto),
            (None, self.bank_konto, self.mv.personenkonto),
        )
        self.assertEqual((gegen_kopf.betrag, gegen_kopf.buchungsdatum, gegen_kopf.buchungsart.nr), (D('1428.00'), RUECK, '098'))
        self.assertEqual(gegen_kopf.miet_zahlung_id, z.id)
        self.assertIsNone(gegen_kopf.miet_sollstellung_id)
        self.assertNotEqual(gegen_kopf.haben_konto.kontonummer, '13650')
        self.assertEqual(z.storno_buchung_id, gegen_kopf.id)
        # jede Teilbuchung hat ihre Gegenbuchung (Soll Erloes bzw. 1776 / Haben None, PK)
        teile = Buchung.objects.filter(miet_zahlung=z, parent_buchung=kopf)
        self.assertEqual(teile.count(), 4)
        for t in teile:
            g = Buchung.objects.get(storno_von=t)
            self.assertEqual((g.soll_konto.kontonummer, g.haben_konto, g.personenkonto_id, g.betrag, g.buchungsdatum),
                             (t.haben_konto.kontonummer, None, t.personenkonto_id, t.betrag, RUECK))
            self.assertEqual((g.steuer_kz, g.ust_satz, g.buchungsart.nr), (t.steuer_kz, t.ust_satz, '098'))
        self.assertEqual(Buchung.objects.filter(miet_zahlung=z, storno_von__isnull=False).count(), 5)

    def test_summen_erloese_und_ust_null_und_bank_haben(self):
        self.rueck()
        for nr in ('41500', '41600', '1776'):
            self.assertEqual(self.konto_saldo(nr), D('0.00'), nr)
        self.assertEqual(-self.konto_saldo('13650'), D('1428.00'))     # 13650 bleibt unveraendert Soll
        self.assertEqual(self.konto_saldo('18000'), D('1428.00'))      # Bank Haben (Ruecklauf)
        self.assertEqual(self.pk_saldo(), D('0.00'))

    def test_status_felder_und_sollstellung_wieder_offen(self):
        z = self.rueck()
        self.assertEqual((z.status, z.betrag_zugeordnet, z.guthaben), ('zurueckgegeben', D('0.00'), D('0.00')))
        self.assertEqual((z.storniert_grund, z.storniert_von_id), (GRUND, self.user.id))
        self.assertIsNotNone(z.storniert_am)
        self.assertEqual(z.quelle, 'lastschrift')
        self.assertEqual(z.lastschrift_lauf_id, self.lauf1.id)
        self.ss.refresh_from_db()
        self.assertEqual((self.ss.ist_betrag, self.ss.status, self.ss.status_cached), (D('0.00'), 'offen', 'offen'))
        for pos in MietSollstellungPosition.objects.filter(sollstellung=self.ss):
            self.assertEqual(pos.ist_betrag_split, D('0.00'))
        self.assertFalse(MietZahlungZuordnung.objects.filter(zahlung=z, storniert_am__isnull=True).exists())
        self.assertEqual(MietZahlungZuordnung.objects.filter(zahlung=z, storno_grund=GRUND).count(), 2)      # je Position eine Zuordnung

    def test_teilzahlung_vorher_bleibt_erhalten(self):
        """Nur die Lastschrift-Zahlung wird zurueckgebucht; eine frueher gebuchte Teilzahlung bleibt."""
        self.rueck()                                       # Lauf 1 zurueck: Sollstellung wieder offen
        manuell = self.zahle('500.00', Z1)
        lauf2 = self.lauf(date(2027, 3, 4))
        self.assertEqual(lauf2.positionen[0]['betrag'], '928.00')
        z2 = self.zahlung_zu(lauf2)
        self.rueck(z2, datum=date(2027, 3, 8))
        self.ss.refresh_from_db()
        self.assertEqual((self.ss.ist_betrag, self.ss.status), (D('500.00'), 'teilbezahlt'))
        manuell.refresh_from_db()
        self.assertEqual((manuell.status, manuell.betrag_zugeordnet), ('aktiv', D('500.00')))

    def test_saldo_und_invariante(self):
        pk = self.mv.personenkonto
        self.assertEqual(self.saldo(), D('0.00'))
        self.rueck()
        self.assertEqual(self.saldo(), D('-1428.00'))      # Rueckstand wieder da
        aktiv = MietZahlung.objects.filter(mietvertrag=self.mv, status='aktiv')
        ist = MietSollstellung.objects.filter(mietvertrag=self.mv).aggregate(s=Sum('ist_betrag'))['s']
        self.assertEqual((aktiv.aggregate(s=Sum('betrag'))['s'] or D('0.00')),
                         ist + sum((a.guthaben for a in aktiv), D('0.00')))
        auszug = baue_kontoauszug(pk)
        zeile = [p for p in auszug['positionen'] if p.get('zahlung_id') == str(self.z.id)][0]
        self.assertEqual((zeile['status'], zeile['storniert']), ('zurueckgegeben', True))
        self.assertEqual(auszug['positionen'][-1]['saldo'], -1428.0)

    def test_erneuter_einzug_nach_ruecklastschrift_und_zweite_ruecklastschrift(self):
        self.rueck()
        lauf2 = self.lauf(date(2027, 3, 4))
        z2 = self.zahlung_zu(lauf2)
        self.assertNotEqual(z2.id, self.z.id)
        self.assertEqual(self.saldo(), D('0.00'))
        self.assertEqual(self.konto_saldo('41500'), D('1000.00'))
        self.rueck(z2, datum=date(2027, 3, 10))
        self.assertEqual(self.konto_saldo('41500'), D('0.00'))
        self.assertEqual(MietZahlung.objects.filter(status='zurueckgegeben').count(), 2)
        with self.assertRaises(ValidationError):
            self.rueck(z2)                                  # schon zurueckgegeben

    def test_verrechnungen_werden_mitgedreht(self):
        """Hat jemand die Zuordnung aufgehoben und das Guthaben anderweitig verrechnet, dreht die Ruecklastschrift alles."""
        hebe_zuordnung_auf(self.z, 'Umbuchung', self.user)
        self.sollstellung(MAERZ)
        verrechne_guthaben(self.z, self.user, verrechnungsdatum=date(2027, 3, 2))
        self.z.refresh_from_db()
        self.assertEqual(self.z.betrag_zugeordnet, D('1428.00'))
        self.rueck(datum=date(2027, 3, 5))
        for nr in ('41500', '41600', '1776'):
            self.assertEqual(self.konto_saldo(nr), D('0.00'), nr)
        self.assertFalse(MietZahlungZuordnung.objects.filter(zahlung=self.z, storniert_am__isnull=True).exists())
        for ss in MietSollstellung.objects.filter(mietvertrag=self.mv):
            self.assertEqual(ss.ist_betrag, D('0.00'))
        self.assertEqual(self.konto_saldo('18000'), D('1428.00'))

    def test_negativer_kontoumsatz_wird_verbucht_markiert(self):
        ku = self.neuer_kontoumsatz('-1428.00', RUECK)
        z = self.rueck(kontoumsatz=ku)
        ku.refresh_from_db()
        self.assertEqual((ku.status, ku.buchung_id, ku.verbucht_von_id), ('verbucht', z.storno_buchung_id, self.user.id))
        self.assertFalse(MietZahlung.objects.filter(kontoumsatz=ku).exists())     # nicht an die Zahlung gehaengt
        # ein E-Banking-Storno dieses Umsatzes darf die Zahlung nicht (nochmals) stornieren
        with self.assertRaises(ValidationError):
            storniere(ku, 'Test', self.user)
        z.refresh_from_db()
        self.assertEqual(z.status, 'zurueckgegeben')

    def test_kontoumsatz_falsch_kein_teilzustand(self):
        vorher = self.zustand()
        for betrag in ('1428.00', '-1000.00'):               # positiv bzw. falscher Betrag
            with self.assertRaises(ValidationError):
                self.rueck(kontoumsatz=self.neuer_kontoumsatz(betrag, RUECK))
            self.assertEqual(self.zustand(), vorher)
        ku = self.neuer_kontoumsatz('-1428.00', RUECK)
        ku.status = 'verbucht'
        ku.save(update_fields=['status'])
        with self.assertRaises(ValidationError):
            self.rueck(kontoumsatz=ku)
        self.assertEqual(self.zustand(), vorher)


class RuecklastschriftSollTest(_Rueck, LsBasis):

    def test_soll_nur_kopf_gegenbuchung_gegen_bank(self):
        kopf = self.kopf(self.z)
        z = self.rueck()
        gegen = Buchung.objects.filter(miet_zahlung=z, storno_von__isnull=False)
        self.assertEqual(gegen.count(), 1)
        g = gegen.get()
        self.assertEqual((g.storno_von_id, g.soll_konto, g.haben_konto, g.personenkonto), (kopf.id, None, self.bank_konto, self.mv.personenkonto))
        self.assertEqual((g.betrag, g.buchungsdatum), (D('1428.00'), RUECK))
        self.assertEqual(self.konto_saldo('18000'), D('1428.00'))
        self.assertEqual(self.saldo(), D('-1428.00'))
        self.ss.refresh_from_db()
        self.assertEqual((self.ss.ist_betrag, self.ss.status), (D('0.00'), 'offen'))
        self.assertEqual(z.status, 'zurueckgegeben')

    def test_erneuter_einzug_soll(self):
        self.rueck()
        lauf2 = self.lauf(date(2027, 3, 4))
        self.assertEqual(lauf2.anzahl_positionen, 1)
        self.assertEqual(self.saldo(), D('0.00'))
        self.assertEqual(-self.konto_saldo('13650'), D('2856.00'))   # beide Einzuege stehen im Soll von 13650


class RuecklastschriftFehlerTest(_Rueck, LsIstBasis):

    def test_grund_pflicht(self):
        vorher = self.zustand()
        for grund in ('', '   ', None):
            with self.assertRaises(ValidationError):
                self.rueck(grund=grund)
        self.assertEqual(self.zustand(), vorher)

    def test_nur_quelle_lastschrift(self):
        sonst = self.zahle('100.00', Z1)                    # quelle 'manuell'
        vorher = self.zustand()
        with self.assertRaisesMessage(ValidationError, 'Lastschrift'):
            self.rueck(sonst)
        self.assertEqual(self.zustand(), vorher)

    def test_nur_aktiv(self):
        self.rueck()
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            self.rueck()
        self.assertEqual(self.zustand(), vorher)
        from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung
        lauf2 = self.lauf(date(2027, 3, 4))
        z2 = self.zahlung_zu(lauf2)
        storniere_miet_zahlung(z2, 'Fehler', self.user)
        with self.assertRaises(ValidationError):
            self.rueck(z2)

    def test_datum_nicht_vor_einzug_nicht_zukunft(self):
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            self.rueck(datum=date(2027, 2, 27))
        with self.assertRaises(ValidationError):
            self.rueck(datum=date(2027, 12, 16))             # 'heute' ist 15.12.2027
        self.assertEqual(self.zustand(), vorher)

    def test_bank_13650_und_fremdes_objekt_abgelehnt(self):
        vorher = self.zustand()
        with self.assertRaises(ValidationError):
            self.rueck(bank=self.konto_13650)
        from apps.buchhaltung.tests.miet_basis import lege_objekt
        fremd = lege_objekt('990498')
        wj = lege_wj(fremd)
        fremdbank = Konto.objects.create(wirtschaftsjahr=wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        with self.assertRaises(ValidationError):
            self.rueck(bank=fremdbank)
        with self.assertRaises(ValidationError):
            ruecklastschrift_miet_zahlung(self.z, self.user, GRUND, RUECK, None)
        self.assertEqual(self.zustand(), vorher)

    def test_wj_abgeschlossen_ohne_teilzustand(self):
        vorher = self.zustand()
        self.wj.status = 'abgeschlossen'
        self.wj.save(update_fields=['status'])
        with self.assertRaises(ValidationError):
            self.rueck()
        self.wj.status = 'offen'
        self.wj.save(update_fields=['status'])
        self.assertEqual(self.zustand(), vorher)

    def test_bankkonto_fehlt_im_wj_ohne_teilzustand(self):
        """Das Bank-Sachkonto muss in dem Wirtschaftsjahr existieren, in dem die Rueckbuchung liegt (strikt)."""
        wj26 = lege_wj(self.objekt, 2026, mit_konten=False)
        bank26 = Konto.objects.create(wirtschaftsjahr=wj26, kontonummer='18100', kontoname='Bank alt', kontoart='standard')
        vorher = self.zustand()
        with self.assertRaises(ValidationError) as ctx:
            self.rueck(bank=bank26)
        self.assertIn('18100', ' '.join(ctx.exception.messages))
        self.assertEqual(self.zustand(), vorher)
        self.z.refresh_from_db()
        self.assertEqual(self.z.status, 'aktiv')
        self.assertFalse(Buchung.objects.filter(storno_von__isnull=False).exists())

    def test_gegenbuchungs_konto_fehlt_im_wj_der_rueckbuchung_ohne_teilzustand(self):
        """Fehlt ein Erloes-/USt-Konto im Jahr der Rueckbuchung, bricht alles ab (vorher bereits zurueckgedrehte Caches inklusive)."""
        z_neu = self.z
        wj28 = lege_wj(self.objekt, 2028, mit_konten=False)
        Konto.objects.create(wirtschaftsjahr=wj28, kontonummer='18000', kontoname='Bank', kontoart='standard')
        vorher = self.zustand()
        # 'heute' in 2028 verschieben, damit das Rueckbuchungsdatum dort liegen darf
        from unittest import mock
        from apps.buchhaltung.tests.miet_basis import SERVICE
        with mock.patch(f'{SERVICE}._heute', return_value=date(2028, 1, 10)):
            with self.assertRaises(ValidationError):
                ruecklastschrift_miet_zahlung(z_neu, self.user, GRUND, date(2028, 1, 5), self.bank_konto)
        self.assertEqual(self.zustand(), vorher)
