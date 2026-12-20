"""Gemeinsame Testbasis des Verbuchens der BK-Abrechnung (Phase 6c-2). Kein eigener Testlauf (Name ohne test_-Praefix).

Aufbau wie ``VerbuchungsBasis`` (6c-1: V1 = steuerpflichtiger Gewerbevertrag 19 %, V2 = steuerfreier Wohnvertrag; Zeitraum 2027), dazu 'heute' = 15.01.2028,
das Wirtschaftsjahr 2028 mit Kontenrahmen (dort liegt das Abrechnungsdatum) und beide Schalter EIN. Die Zahlen:

* ``szenario('1400.00', '266.00')`` (Standard): V1 Nachzahlung 200 / 38 / 238 (Kosten 1400 netto, Altsystem-Vorauszahlung 1200 + 228), V2 (steuerfrei,
  Kosten brutto 1666, Altsystem 1486) Nachzahlung 180.
* ``szenario('1050.00', '199.50', v2_alt='1319.50')``: V1 Erstattung -150 / -28,50 / -178,50, V2 Erstattung -70.
"""
from datetime import date
from unittest import mock

from django.test import override_settings

from apps.buchhaltung.models import Buchung, OposSequenz
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_verbuchung_service as verbuchung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_berechnung_basis import SERVICE
from apps.buchhaltung.tests.bk_verbuchung_basis import VerbuchungsBasis
from apps.konten.models import Konto
from apps.konten.services import kontenrahmen_miete_nachziehen
from apps.objekte.models import Objekt, Wirtschaftsjahr

D1 = date(2028, 1, 15)               # Abrechnungsdatum der Tests (und 'heute')
V2_ALT_NZ = '1486.00'
V2_ALT_GS = '1319.50'


def freigabe_6c4():
    """Hebt die harte Code-Sperre bis Stufe 6c-4 (``_FOLGESTELLEN_6C4_FERTIG``) fuer den laufenden Test auf (zentral fuer alle Verbuchungs-Tests)."""
    patcher = mock.patch.object(verbuchung, '_FOLGESTELLEN_6C4_FERTIG', True)
    patcher.start()
    return patcher


@override_settings(MIET_BK_ABRECHNUNG_AKTIV=True, MIET_BK_ABRECHNUNG_UST_AKTIV=True)
class VerbuchenBasis(VerbuchungsBasis):

    def setUp(self):
        super().setUp()
        patcher = mock.patch(f'{SERVICE}._heute', return_value=D1)
        self.heute = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(freigabe_6c4().stop)
        self.wj28 = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2028, beginn_monat=1, status='offen')
        kontenrahmen_miete_nachziehen(self.objekt)                      # neuestes offenes WJ = 2028 (der Weg, den auch der Betrieb geht)
        # 6d-1: Vermieterangaben am Objekt (sonst warnt die Verbuchungsvorschau fuer den steuerpflichtigen Mieter: ``vermieter_steuerangaben_fehlen``); die Tests der
        # Warnung selbst (test_bk_ausgabe) leeren sie wieder.
        Objekt.objects.filter(pk=self.objekt.pk).update(
            vermieter_name='Testvermieter GmbH', vermieter_anschrift='Teststr. 1\n60000 Teststadt', vermieter_steuernummer='12/345/67890')
        self.objekt.refresh_from_db()

    # --- Aufbau -----------------------------------------------------------------------------------------------------------------------

    def setze_methode(self, methode):
        """Soll-/Ist-Versteuerung des Objekts (VOR dem Berechnen, die Methode steckt im Snapshot der Mieterabrechnung)."""
        Objekt.objects.filter(pk=self.objekt.pk).update(versteuerung=methode)
        self.objekt.refresh_from_db()

    def szenario(self, kosten_netto='1400.00', kosten_ust='266.00', v1_alt=('1200.00', '228.00'), v2_alt=V2_ALT_NZ, methode=None):
        """Berechnete UND geprueft Abrechnung 2027 (Status 'geprueft'); ``halb`` = Belegwerte je Einheit."""
        if methode is not None:
            self.setze_methode(methode)
        abr = self.abrechnung()
        self.halb(abr, kosten_netto, kosten_ust)
        if v1_alt:
            self.altsystem(abr, self.v1, *v1_alt)
        if v2_alt:
            self.altsystem(abr, self.v2, v2_alt)
        self.berechne(abr)
        return self.pruefe(abr)

    def pruefe(self, abr):
        berechnung.pruefe_abrechnung(abr, self.user)
        abr.refresh_from_db()
        return abr

    def verbuche(self, abr, datum=D1, **kw):
        return verbuchung.verbuche_abrechnung(abr.pk, self.user, kw.pop('hash_', abr.vorschau_hash), datum, **kw)

    # --- Auswertung -------------------------------------------------------------------------------------------------------------------

    @staticmethod
    def seite(konto):
        return konto.kontonummer if konto is not None else 'PK'

    def zeile(self, b):
        """(Soll, Haben, Betrag, Steuerschluessel, Satz, BA, Buchungsdatum, Beleg) - 'PK' = Personenkonto-Bein."""
        return (self.seite(b.soll_konto), self.seite(b.haben_konto), b.betrag, b.steuer_kz, b.ust_satz, b.buchungsart.nr, b.buchungsdatum, b.belegnr)

    def zeilen_der_ss(self, ss):
        return [self.zeile(b) for b in Buchung.objects.filter(miet_sollstellung=ss).select_related('soll_konto', 'haben_konto', 'buchungsart')
                .order_by('erstellt_am', 'id')]

    def zeilen_der_zahlung(self, z):
        return [self.zeile(b) for b in Buchung.objects.filter(miet_zahlung=z).select_related('soll_konto', 'haben_konto', 'buchungsart')
                .order_by('erstellt_am', 'id')]

    def mieter(self, abr, vertrag):
        abr.refresh_from_db()
        return abr.mieterabrechnungen.select_related('sollstellung', 'gutschrift').get(mietvertrag=vertrag)

    def opos_stand(self):
        seq = OposSequenz.objects.filter(objekt=self.objekt).first()
        return seq.naechste_lfd_nr if seq is not None else None

    def pk_saldo(self, vertrag):
        """Haben minus Soll des Personenkontos im Hauptbuch (Konto-Bein None = Personenkonto)."""
        from django.db.models import Sum
        pk = vertrag.personenkonto
        haben = Buchung.objects.filter(personenkonto=pk, haben_konto__isnull=True).aggregate(s=Sum('betrag'))['s'] or D('0')
        soll = Buchung.objects.filter(personenkonto=pk, soll_konto__isnull=True).aggregate(s=Sum('betrag'))['s'] or D('0')
        return haben - soll

    def bank(self):
        return Konto.objects.get(wirtschaftsjahr=self.wj28, kontonummer='18000')
