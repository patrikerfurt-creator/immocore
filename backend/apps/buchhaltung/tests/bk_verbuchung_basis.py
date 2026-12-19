"""Gemeinsame Testbasis der BK-Verbuchung (Phase 6c-1). Kein eigener Testlauf (Name ohne test_-Praefix).

Zwei Einheiten (Flaeche 60/40, Schluessel 'einheiten' je Haelfte), V1 = steuerpflichtiger Gewerbevertrag (19 %), V2 = steuerfreier Wohnvertrag; Zeitraum 2027.
Golden-Zahlen (Design 6c): Kosten 1400 netto, Altsystem-Vorauszahlung 1200 netto + 228 USt -> Ergebnis 200 / 38 / 238 (Nachzahlung).
"""
from datetime import date

from django.db.models import QuerySet
from django.utils import timezone

from apps.buchhaltung.models import MietBKAbrechnung
from apps.buchhaltung.services import bk_vorauszahlung_service as vorauszahlung
from apps.buchhaltung.tests.bk_abrechnung_basis import BIS, D, VON
from apps.buchhaltung.tests.bk_berechnung_basis import BerechnungsBasis

BEGR = 'Vorauszahlungen aus dem Altsystem'


class VerbuchungsBasis(BerechnungsBasis):

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1, art='gewerbe', option=True, satz='19.00')       # steuerpflichtig
        self.v2 = self.vertrag_abr(self.e2)                                                  # steuerfrei

    def halb(self, abr, anteil_netto, anteil_ust='0.00', **kw):
        """Position 'einheiten' mit dem doppelten Betrag: jede der zwei Einheiten traegt genau ``anteil_*`` (Belegwerte)."""
        return self.position(abr, D(anteil_netto) * 2, D(anteil_ust) * 2, 'einheiten', **kw)

    def altsystem(self, abr, vertrag, netto, ust='0.00'):
        vorauszahlung.setze_altsystem_vorauszahlung(vertrag, D(netto), D(ust), BEGR, self.user, abrechnung=abr)
        abr.refresh_from_db()

    def version1(self, kosten_netto='1400.00', kosten_ust='266.00'):
        """V1 berechnet: V1-Vertrag 200 / 38 / 238 (bei den Standardwerten), V2-Vertrag steuerfrei mit Brutto-Anteil."""
        abr = self.abrechnung()
        self.halb(abr, kosten_netto, kosten_ust)
        self.altsystem(abr, self.v1, '1200.00', '228.00')
        self.berechne(abr)
        return abr

    @staticmethod
    def setze_fest(abr, status='verbucht', datum=date(2028, 1, 15)):
        """Status am Guard vorbei setzen (wie 6c-2 es tut): verbucht/versendet brauchen Abrechnungsdatum und ``verbucht_am``, storniert ``storniert_am``."""
        extra = {}
        if status in ('verbucht', 'versendet', 'storniert', 'ersetzt'):
            extra.update(verbucht_am=timezone.now(), abrechnungsdatum=datum)
        if status == 'storniert':
            extra['storniert_am'] = timezone.now()
        QuerySet(MietBKAbrechnung).filter(pk=abr.pk).update(status=status, **extra)
        abr.refresh_from_db()
        return abr

    def korrekturversion(self, vorgaenger, kosten_netto, kosten_ust, version=None, status='entwurf'):
        """Offene Folgeversion (ersetzt=``vorgaenger``) mit denselben Altsystem-Vorauszahlungen und einer Position; bucht nichts."""
        neu = MietBKAbrechnung.objects.create(
            objekt=vorgaenger.objekt, wirtschaftsjahr=vorgaenger.wirtschaftsjahr, zeitraum_von=vorgaenger.zeitraum_von,
            zeitraum_bis=vorgaenger.zeitraum_bis, version=version or vorgaenger.version + 1, ersetzt=vorgaenger, status=status,
            frist_bis=vorgaenger.frist_bis, erstellt_von=self.user,
        )
        self.halb(neu, kosten_netto, kosten_ust)
        self.altsystem(neu, self.v1, '1200.00', '228.00')
        self.markiere_kosten_ermittelt(neu)
        return neu
