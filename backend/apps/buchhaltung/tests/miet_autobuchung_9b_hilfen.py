"""Gemeinsame Helfer der Auto-Buchung-Tests Stufe 4f-9b (scharf). Kein eigener Testlauf (Name ohne test_-Praefix).

``ScharfMixin`` stellt das Objekt auf 'scharf' (``miet_autobuchung_seit`` = gestern), ``lauf()`` fuehrt einen echten Lauf aus,
``snapshot()`` liefert eine normalisierte Sicht auf alles, was eine Mietzahlung im System hinterlaesst (zum Zeile-fuer-Zeile-Vergleich
Auto gegen Klick).
"""
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import override_settings
from rest_framework.test import APIClient

from apps.buchhaltung.models import (
    Buchung, MietAutobuchungEntscheid, MietSollstellung, MietZahlung, MietZahlungZuordnung,
)
from apps.buchhaltung.tests.miet_autobuchung_hilfen import (
    D, FEB, P_IBAN, AutobuchungBasis, AutobuchungMixin, AutobuchungUstBasis, Kontoumsatz, svc,
)
from apps.buchhaltung.tests.miet_zahlung_hilfen import ZahlungsBasis

EBANKING = '/api/v1/e-banking/bank-buchungen/'
__all__ = ['ScharfMixin', 'ScharfBasis', 'ScharfUstBasis', 'ScharfSollUstBasis', 'ScharfSollFreiBasis', 'D', 'FEB', 'svc', 'Kontoumsatz', 'MietZahlung', 'Buchung', 'EBANKING',
           'MietAutobuchungEntscheid']


class ScharfMixin:
    """Objekt im Modus 'scharf'; Hilfen fuer Lauf, Entscheid, Klick und Bilanz."""

    def setUp(self):
        super().setUp()
        self.objekt_probelauf('scharf')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def lauf(self, **kw):
        return svc.fuehre_lauf_aus([self.objekt.pk], kw.pop('ausloeser', 'manuell'), self.user if kw.pop('mit_user', False) else None)

    def entscheid(self, ku):
        return MietAutobuchungEntscheid.objects.get(kontoumsatz_id=ku.pk)

    def frisch(self, ku):
        return Kontoumsatz.objects.get(pk=ku.pk)

    def zahlung_zu(self, ku):
        return MietZahlung.objects.filter(kontoumsatz_id=ku.pk).first()

    def klick(self, ku, mv=None):
        """Der echte Klick-Weg: POST E-Banking verbuchen (debitor) auf das Mieterkonto."""
        return self.client.post(f'{EBANKING}{ku.pk}/verbuchen/', {
            'buchungs_typ': 'debitor', 'personenkonto_id': str((mv or self.mv).personenkonto.id),
        }, format='json')

    # --- Normalisierte Sicht (ohne Beleg-/Zeitstempel/Benutzer) ---------------------------------
    def snapshot(self, ku_id) -> dict:
        z = MietZahlung.objects.select_related('buchung').get(kontoumsatz_id=ku_id)
        kopf_id = z.buchung_id
        buchungen = []
        for b in Buchung.objects.filter(miet_zahlung=z).select_related('buchungsart', 'soll_konto', 'haben_konto').order_by('erstellt_am', 'id'):
            buchungen.append((
                b.buchungsart.nr, b.betrag, b.soll_konto.kontonummer if b.soll_konto_id else None,
                b.haben_konto.kontonummer if b.haben_konto_id else None, b.personenkonto_id, b.buchungsdatum, b.belegdatum,
                b.wirtschaftsjahr.jahr, b.belegnr, b.status, b.steuer_kz, b.ust_satz, b.parent_buchung_id == kopf_id, b.storno_von_id,
                # Der Kopf traegt bei der Auto-Buchung den Verweis „Auto-Buchung, Regel vX“ (einzige gewollte Abweichung)
                None if b.pk == kopf_id else b.buchungstext,
            ))
        zuordnungen = sorted(
            (zu.sollstellung.opos_nr, zu.position.ba.nr, zu.betrag, zu.netto_teil, zu.ust_teil, zu.tilgungsstufe, zu.verrechnet_am)
            for zu in MietZahlungZuordnung.objects.filter(zahlung=z, storniert_am__isnull=True).select_related('sollstellung', 'position__ba')
        )
        ku = Kontoumsatz.objects.get(pk=ku_id)
        return {
            'zahlung': (z.betrag, z.zahlungsdatum, z.quelle, z.status, z.betrag_zugeordnet, z.guthaben, z.personenkonto_id, z.mietvertrag_id,
                        z.objekt_id, z.storniert_am),
            'buchungen': buchungen, 'zuordnungen': zuordnungen,
            'kontoumsatz': (ku.status, ku.buchung_id == kopf_id, ku.betrag, ku.buchungsdatum),
            'sollstellungen': sorted(MietSollstellung.objects.values_list('opos_nr', 'ist_betrag', 'status_cached')),
            'kopf_text': z.buchung.buchungstext,
        }

    def klick_snapshot(self, ku, mv=None) -> dict:
        """Fuehrt den Klick in einem Savepoint aus, liefert die Sicht und rollt ALLES zurueck (gleiche Fixture fuer den Auto-Lauf)."""
        sid = transaction.savepoint()
        try:
            resp = self.klick(ku, mv)
            self.assertEqual(resp.status_code, 200, resp.content)
            return self.snapshot(ku.pk)
        finally:
            transaction.savepoint_rollback(sid)

    def assert_bilanz(self, zahlung, ist_methode=True):
        """Soll = Haben je Beleg (ueber alle Beine inkl. Mieterkonto), jede Buchung hat genau ein Konto- und ein Mieterkonto-Bein, Bank-Soll =
        Eingang; bei Methode 'ist' ist das Mieterkonto durch die Zahlung allein ausgeglichen (Kopf-Haben = Teilbuchungen-Soll)."""
        buchungen = list(Buchung.objects.filter(miet_zahlung=zahlung).select_related('soll_konto', 'haben_konto'))
        self.assertTrue(buchungen)
        je_beleg: dict = {}
        for b in buchungen:
            self.assertIsNotNone(b.personenkonto_id)
            self.assertNotEqual(b.soll_konto_id is None, b.haben_konto_id is None, 'genau ein Bein muss das Mieterkonto sein')
            saldo = je_beleg.setdefault(b.belegnr, {})
            soll = b.soll_konto.kontonummer if b.soll_konto_id else f'PK-{b.personenkonto_id}'
            haben = b.haben_konto.kontonummer if b.haben_konto_id else f'PK-{b.personenkonto_id}'
            saldo[soll] = saldo.get(soll, D('0')) + b.betrag
            saldo[haben] = saldo.get(haben, D('0')) - b.betrag
        for belegnr, saldo in je_beleg.items():
            self.assertEqual(sum(saldo.values()), D('0'), belegnr)
        gesamt: dict = {}
        for saldo in je_beleg.values():
            for key, wert in saldo.items():
                gesamt[key] = gesamt.get(key, D('0')) + wert
        self.assertEqual(gesamt['18000'], zahlung.betrag)
        pk_saldo = gesamt.get(f'PK-{zahlung.personenkonto_id}', D('0'))
        self.assertEqual(pk_saldo, D('0') if ist_methode else -zahlung.betrag)


class ScharfBasis(ScharfMixin, AutobuchungBasis):
    """Objekt steuerfrei, Ist-Methode, Modus scharf."""


class ScharfUstBasis(ScharfMixin, AutobuchungUstBasis):
    """Objekt steuerpflichtig (Ist), Vertrag mit USt-Option (1428 brutto), Modus scharf."""


@override_settings(MIET_AUTOBUCHUNG_AKTIV=True, MIET_AUTOBUCHUNG_UST_AKTIV=True)
class ScharfSollUstBasis(ScharfMixin, AutobuchungMixin, ZahlungsBasis):
    """Objekt steuerpflichtig mit Soll-Versteuerung; Vertrag mit USt-Option (1428 brutto), UST_AKTIV an, Modus scharf."""


@override_settings(MIET_AUTOBUCHUNG_AKTIV=True, MIET_AUTOBUCHUNG_UST_AKTIV=False)
class ScharfSollFreiBasis(ScharfMixin, AutobuchungMixin, ZahlungsBasis):
    """Soll-Methode (Objekt steuerpflichtig/soll), aber STEUERFREIER Vertrag (1200 brutto); UST_AKTIV aus."""

    def setUp(self):
        super().setUp()
        alt = self.mv.mieter
        alt.ibans = []
        alt.save(update_fields=['ibans'])
        self.mv = self.neuer_vertrag(option=False)
        self.mieter = self.mv.mieter
        self.mieter.ibans = [P_IBAN]
        self.mieter.save(update_fields=['ibans'])


def autopilot():
    return get_user_model().objects.get(username='immocore-autopilot')
