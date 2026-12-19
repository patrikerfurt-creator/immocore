"""Betriebskostenabrechnung Mieter (Phase 6c-1): Grundlagen der Verbuchung - Schalter, Stand der Versionskette, bisher Verbuchtes je Vertrag.

BUCHT NOCH NICHTS. Die Buchungslogik (``plane_verbuchung``/``verbuche_abrechnung``, Nachzahlung, Gutschrift, Frist, Storno) folgt in 6c-2/6c-3.

* Schalter ``MIET_BK_ABRECHNUNG_AKTIV`` / ``MIET_BK_ABRECHNUNG_UST_AKTIV`` (config/settings.py, Default AUS) lesen ``bk_aktiv()``/``bk_ust_aktiv()``;
  ``pruefe_bk_aktiv()``/``pruefe_bk_ust_aktiv()`` werfen ``BKVerbuchungGesperrt`` (REST 409, ``fehlercode`` 'schalter_aus'/'ust_schalter_aus').
  Berechnen, Vorschau, Pruefen und Korrekturentwurf haengen NICHT an den Schaltern.
* ``aktueller_stand(abrechnung)`` - die Versionskette (V1 ... Vn) ueber ``ersetzt``/``ersetzt_durch``, die aktive feste Version (verbucht/versendet),
  ein offener Nachfolger (Korrekturentwurf) und das kumuliert Verbuchte je Vertrag.
* ``vorher_je_vertrag(abrechnung)`` - Differenzverfahren: je Vertrag das Ergebnis (netto/USt) der Vorversion ``abrechnung.ersetzt`` (kumuliert, da jede Version
  nur die Differenz bucht); Version 1 hat nichts Vorheriges (leeres Dict).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from django.conf import settings

from apps.buchhaltung.models import MietBKAbrechnung, MietBKMieterabrechnung

from .bk_abrechnung_service import BKVerbuchungGesperrt

D0 = Decimal('0.00')
STATUS_FEST_AKTIV = ('verbucht', 'versendet')              # eine gueltige, nicht ersetzte/stornierte Version
STATUS_OFFEN = ('entwurf', 'berechnet', 'geprueft')

MELDUNG_SCHALTER_AUS = (
    'Die Verbuchung der Betriebskostenabrechnung ist auf diesem System nicht freigeschaltet '
    '(Einstellung MIET_BK_ABRECHNUNG_AKTIV ist aus). Berechnen, Vorschau und Prüfen sind weiterhin möglich.'
)
MELDUNG_UST_SCHALTER_AUS = (
    'Die Verbuchung steuerpflichtiger Betriebskostenabrechnungen (Umsatzsteuer-Option) ist auf diesem System nicht freigeschaltet '
    '(Einstellung MIET_BK_ABRECHNUNG_UST_AKTIV ist aus). Berechnen, Vorschau und Prüfen sind weiterhin möglich.'
)


# ---------------------------------------------------------------------------
# Schalter
# ---------------------------------------------------------------------------

def bk_aktiv() -> bool:
    """True, wenn Verbuchen/Stornieren der BK-Abrechnung freigeschaltet ist (``MIET_BK_ABRECHNUNG_AKTIV``, Default AUS)."""
    return bool(getattr(settings, 'MIET_BK_ABRECHNUNG_AKTIV', False))


def bk_ust_aktiv() -> bool:
    """True, wenn steuerpflichtige Mieterabrechnungen verbucht werden duerfen (``MIET_BK_ABRECHNUNG_UST_AKTIV``, Default AUS)."""
    return bool(getattr(settings, 'MIET_BK_ABRECHNUNG_UST_AKTIV', False))


def schalterstand() -> dict:
    """Beide Schalter fuer Anzeige (z. B. Verbuchungsvorschau)."""
    return {'aktiv': bk_aktiv(), 'ust_aktiv': bk_ust_aktiv()}


def pruefe_bk_aktiv() -> None:
    """``BKVerbuchungGesperrt('schalter_aus')``, wenn die BK-Verbuchung auf diesem System nicht freigeschaltet ist."""
    if not bk_aktiv():
        raise BKVerbuchungGesperrt(MELDUNG_SCHALTER_AUS, 'schalter_aus')


def pruefe_bk_ust_aktiv() -> None:
    """``BKVerbuchungGesperrt('ust_schalter_aus')``, wenn steuerpflichtige BK-Abrechnungen auf diesem System nicht freigeschaltet sind."""
    if not bk_ust_aktiv():
        raise BKVerbuchungGesperrt(MELDUNG_UST_SCHALTER_AUS, 'ust_schalter_aus')


# ---------------------------------------------------------------------------
# Versionskette und bisher Verbuchtes
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Verbucht:
    """Kumuliert Verbuchtes eines Vertrags (Ergebnis der letzten verbuchten Version) samt Steuer-Snapshot (fuer die Korrektur-Hindernisse)."""
    netto: Decimal = D0
    ust: Decimal = D0
    umsatzsteuer_option: bool = False
    ust_satz: Decimal = D0
    buchungsmethode: str = ''

    @property
    def brutto(self) -> Decimal:
        return self.netto + self.ust


@dataclass(frozen=True)
class BKStand:
    """Stand der Versionskette einer BK-Abrechnung.

    * ``kette``: alle Versionen von V1 bis zur neuesten (aufsteigend nach Version), unabhaengig vom Status.
    * ``aktiv``: die gueltige feste Version (verbucht/versendet) oder None (nichts verbucht, oder alles storniert).
    * ``offener_nachfolger``: die offene Version (entwurf/berechnet/geprueft) NACH der aktiven, also ein Korrekturentwurf; None, wenn es keine gibt
      (auch fuer eine erste Version ohne Vorgaenger).
    * ``je_vertrag``: ``{mietvertrag_id: Verbucht}`` - das mit der aktiven Version insgesamt Verbuchte (leer ohne aktive Version).
    """
    aktiv: Optional[MietBKAbrechnung]
    kette: tuple = ()
    offener_nachfolger: Optional[MietBKAbrechnung] = None
    je_vertrag: dict = field(default_factory=dict)


def _kette(abrechnung: MietBKAbrechnung) -> list:
    """Alle Versionen der Kette, aufsteigend; Start ist die frisch gelesene ``abrechnung``. Schutz gegen Zyklen."""
    start = MietBKAbrechnung.objects.get(pk=abrechnung.pk)
    gesehen = {start.pk}
    rueckwaerts = []
    aktuell = start
    while aktuell.ersetzt_id is not None and aktuell.ersetzt_id not in gesehen:
        aktuell = MietBKAbrechnung.objects.get(pk=aktuell.ersetzt_id)
        gesehen.add(aktuell.pk)
        rueckwaerts.append(aktuell)
    vorwaerts = []
    aktuell = start
    while True:
        nachfolger = MietBKAbrechnung.objects.filter(ersetzt_id=aktuell.pk).first()
        if nachfolger is None or nachfolger.pk in gesehen:
            break
        gesehen.add(nachfolger.pk)
        vorwaerts.append(nachfolger)
        aktuell = nachfolger
    return list(reversed(rueckwaerts)) + [start] + vorwaerts


def _verbucht_je_vertrag(abrechnung_id) -> dict:
    zeilen = MietBKMieterabrechnung.objects.filter(abrechnung_id=abrechnung_id).values_list(
        'mietvertrag_id', 'ergebnis_netto', 'ergebnis_ust', 'umsatzsteuer_option', 'ust_satz', 'buchungsmethode',
    )
    return {vid: Verbucht(netto, ust, option, satz, methode) for vid, netto, ust, option, satz, methode in zeilen}


def aktueller_stand(abrechnung: MietBKAbrechnung) -> BKStand:
    """Stand der Versionskette, zu der ``abrechnung`` gehoert (egal welche Version uebergeben wird); nur lesend."""
    kette = _kette(abrechnung)
    aktiv = next((a for a in reversed(kette) if a.status in STATUS_FEST_AKTIV), None)
    offener = None
    if aktiv is not None:
        offener = next((a for a in kette if a.version > aktiv.version and a.status in STATUS_OFFEN), None)
    je_vertrag = _verbucht_je_vertrag(aktiv.pk) if aktiv is not None else {}
    return BKStand(aktiv=aktiv, kette=tuple(kette), offener_nachfolger=offener, je_vertrag=je_vertrag)


def vorher_je_vertrag(abrechnung: MietBKAbrechnung) -> dict:
    """``{mietvertrag_id: Verbucht}``: das bis zur Vorversion ``abrechnung.ersetzt`` insgesamt Verbuchte je Vertrag (Differenzverfahren).

    Jede Version bucht nur ``ergebnis - vorher``; das Ergebnis der Vorversion ist daher schon das kumulierte Verbuchte. Version 1 (``ersetzt`` leer):
    leeres Dict (vorher 0). Vertraege der Vorversion, die in der neuen Version fehlen, stehen trotzdem im Ergebnis (Hindernis ``bk_korrektur_vertrag_entfallen``).
    """
    if abrechnung.ersetzt_id is None:
        return {}
    return _verbucht_je_vertrag(abrechnung.ersetzt_id)
