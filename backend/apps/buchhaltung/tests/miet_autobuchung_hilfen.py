"""Gemeinsame Helfer der Auto-Buchung-Tests (Stufe 4f-9a). Kein eigener Testlauf (Name ohne test_-Praefix).

ZH-Objekt (Ist-Versteuerung, steuerfreier Vertrag ``self.mv`` mit 1000 + 200 = 1200 brutto), WJ 2027, Person mit IBAN ``P_IBAN``,
Objekt im Modus 'probelauf' seit gestern, globaler Schalter EIN, 'heute' = 12.02.2027 (Zahlungsdatum ``DATUM`` = 10.02.2027).
Ein Umsatz entsteht ueber ``ku()`` und laeuft durch die ECHTE Erkennungs-Pipeline (``fuehre_erkennung_aus``).
"""
from datetime import date, timedelta
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from apps.buchhaltung.models import Buchung, Kontoumsatz, MietZahlung, MietZahlungZuordnung
from apps.buchhaltung.services import miet_autobuchung_service as svc
from apps.buchhaltung.services.ebanking_erkennungs_service import fuehre_erkennung_aus
from apps.buchhaltung.tests.miet_basis import D, lege_objekt
from apps.buchhaltung.tests.miet_zahlung_hilfen import FEB, MAERZ, IstBasis, SteuerfreiIstBasis
from apps.objekte.models import Objekt

P_IBAN = 'DE89 3704 0044 0532 0130 00'
P_IBAN_NORM = 'DE89370400440532013000'
FREMD_IBAN = 'DE75512108001245126199'
DATUM = date(2027, 2, 10)
HEUTE_AB = date(2027, 2, 12)
KI = 'apps.buchhaltung.services.ebanking_erkennungs_service._ki_vorschlag'
SERVICE = 'apps.buchhaltung.services.miet_sollstellung_service'

__all__ = [
    'D', 'FEB', 'MAERZ', 'P_IBAN', 'P_IBAN_NORM', 'FREMD_IBAN', 'DATUM', 'HEUTE_AB', 'AutobuchungBasis', 'AutobuchungUstBasis', 'svc', 'Buchung',
    'Kontoumsatz', 'MietZahlung', 'MietZahlungZuordnung', 'date', 'timedelta', 'timezone', 'mock', 'lege_scharf_protokoll',
]


def lege_scharf_protokoll(objekt, user, seit):
    """Testhelfer: der Protokolleintrag einer ordnungsgemaessen Scharfschaltung (``wechsle_modus``), auf ``seit`` zurueckdatiert (die Tests setzen
    ``miet_autobuchung_seit`` per QuerySet.update; der Lauf verlangt ``seit >= Protokollzeitpunkt``). ``geaendert_am`` ist ``auto_now_add`` und das
    Modell unveraenderlich - daher QuerySet.update."""
    from apps.buchhaltung.models import MietAutobuchungEinstellungsprotokoll

    protokoll = MietAutobuchungEinstellungsprotokoll.objects.create(
        objekt=objekt, modus_alt='probelauf', modus_neu='scharf', geaendert_von=user, begruendung='Testfreigabe',
    )
    MietAutobuchungEinstellungsprotokoll.objects.filter(pk=protokoll.pk).update(geaendert_am=seit - timedelta(minutes=1))
    return protokoll


class AutobuchungMixin:
    """Objekt im Probelauf; ``ku()`` legt einen Umsatz an und erkennt ihn mit der echten Pipeline."""

    def setUp(self):
        super().setUp()
        p = mock.patch(f'{SERVICE}._heute', return_value=HEUTE_AB)
        p.start()
        self.addCleanup(p.stop)
        k = mock.patch(KI, return_value=None)
        k.start()
        self.addCleanup(k.stop)
        self.mieter = self.mv.mieter
        self.mieter.ibans = [P_IBAN]
        self.mieter.save(update_fields=['ibans'])
        self.objekt_probelauf()
        self._n = 0

    # --- Aufbau -----------------------------------------------------------------------------
    def objekt_probelauf(self, modus='probelauf'):
        seit = timezone.now() - timedelta(days=1)
        Objekt.objects.filter(pk=self.objekt.pk).update(miet_autobuchung_modus=modus, miet_autobuchung_seit=seit)
        if modus == 'scharf':
            lege_scharf_protokoll(self.objekt, self.user, seit)          # ohne protokollierte Freigabe bucht der Lauf nie (Fail-closed-Netz)
        self.objekt.refresh_from_db()

    def ku(self, betrag='1200.00', iban=P_IBAN, vz='Miete', e2e='', datum=DATUM, objekt=None, erkennen=True):
        self._n += 1
        ku = Kontoumsatz.objects.create(
            objekt=objekt or self.objekt, bankkonto=self.bankkonto, sha256_hash=f'ab-{self._n}', betrag=D(betrag),
            buchungsdatum=datum, auftraggeber_name='Zahler', auftraggeber_iban=iban, verwendungszweck=vz,
            end_to_end_id=e2e, status='importiert',
        )
        if erkennen:
            fuehre_erkennung_aus(ku)
            ku.refresh_from_db()
        return ku

    def pruefe(self, ku):
        ku.refresh_from_db()
        return svc.pruefe(ku, self.objekt)

    def assert_buchen(self, ku):
        erg = self.pruefe(ku)
        self.assertEqual((erg.ergebnis, erg.gruende), ('wuerde_buchen', []), erg)
        return erg

    def assert_grund(self, ku, *codes, exakt=False):
        """Der Umsatz wird abgelehnt und nennt mindestens (exakt=True: genau) die Grundcodes."""
        erg = self.pruefe(ku)
        self.assertEqual(erg.ergebnis, 'abgelehnt', erg)
        for code in codes:
            self.assertIn(code, erg.gruende, erg)
        if exakt:
            self.assertEqual(sorted(erg.gruende), sorted(codes))
        return erg

    def zustand(self):
        """Zaehler fuer 'es wurde nichts gebucht': Buchungen, Zahlungen, Zuordnungen, Kontoumsatz-Stati, Sollstellungs-Stand."""
        from apps.buchhaltung.models import MietSollstellung
        return (
            Buchung.objects.count(), MietZahlung.objects.count(), MietZahlungZuordnung.objects.count(),
            sorted(Kontoumsatz.objects.values_list('pk', 'status', 'buchung_id', 'verbucht_am')),
            sorted(MietSollstellung.objects.values_list('pk', 'ist_betrag', 'status_cached')),
        )


@override_settings(MIET_AUTOBUCHUNG_AKTIV=True, MIET_AUTOBUCHUNG_UST_AKTIV=False)
class AutobuchungBasis(AutobuchungMixin, SteuerfreiIstBasis):
    """Objekt ohne Steuer, Ist-Methode; ``self.mv`` steuerfrei (1200 brutto)."""


@override_settings(MIET_AUTOBUCHUNG_AKTIV=True, MIET_AUTOBUCHUNG_UST_AKTIV=False)
class AutobuchungUstBasis(AutobuchungMixin, IstBasis):
    """Objekt steuerpflichtig (Ist-Versteuerung); ``self.mv`` mit USt-Option (1000 + 200 netto, 19 % = 1428 brutto)."""
