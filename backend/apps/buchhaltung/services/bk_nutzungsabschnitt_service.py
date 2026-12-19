"""Betriebskostenabrechnung Mieter (Phase 6b-1): Nutzungsabschnitte je Einheit - reine Berechnung, keine Buchung.

``ermittle_nutzungsabschnitte(objekt, von, bis)`` zerlegt den Abrechnungszeitraum je Einheit LUECKENLOS in Abschnitte:

* je Mietvertrag (jeder Status, auch beendet), der den Zeitraum ueberschneidet, ein Abschnitt ``max(beginn, von)`` .. ``min(ende, bis)``;
* dazwischen/davor/danach Leerstandsabschnitte (``mietvertrag=None``, Personen = ``Objekt.bk_leerstand_personen``);
* tagegenau: Anfangs- UND Endtag zaehlen, ``tage = (bis - von) + 1``; je Einheit ist die Summe der Tage immer gleich den Zeitraumtagen
  (auch bei ueberlappenden Vertraegen, siehe unten);
* ``personen`` ist je Abschnitt konstant: Aendert sich die Personenzahl des Vertrags (``MietvertragPersonen``) innerhalb eines Abschnitts,
  wird er an der Aenderung geteilt (nur bei tatsaechlich anderer Zahl). Vor dem ersten Eintrag ist die Zahl 0 (Hindernis ``personenzahl_fehlt``
  in ``bk_stammdaten_service``).

Ueberlappende Vertraege derselben Einheit sind ein Hindernis (``vertrag_ueberlappung``): der spaeter beginnende Vertrag wird dann ab dem
ersten freien Tag gerechnet, damit kein Tag doppelt zaehlt. Der Einzug am Tag des Auszugs des Vorgaengers ist ebenfalls eine Ueberlappung
(beide Tage zaehlen).

Persistenz (``MietBKNutzungsabschnitt``): ``bk_abrechnung_service.speichere_nutzungsabschnitte``.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from django.db.models import Q

from apps.objekte.models import Einheit, Objekt
from apps.personen.models import Mietvertrag
from apps.personen.services.mietvertrag_personen import personen_am

from .bk_stammdaten_service import _hindernis


@dataclass(frozen=True)
class Abschnitt:
    """Ein Nutzungsabschnitt (noch nicht gespeichert)."""
    einheit: Einheit
    mietvertrag: Optional[Mietvertrag]
    von: date
    bis: date
    personen: int

    @property
    def tage(self) -> int:
        return (self.bis - self.von).days + 1

    @property
    def leerstand(self) -> bool:
        return self.mietvertrag is None


@dataclass
class NutzungsErgebnis:
    abschnitte: list = field(default_factory=list)
    hindernisse: list = field(default_factory=list)


def _tage(von: date, bis: date) -> int:
    return (bis - von).days + 1


def _personen_segmente(vertrag, von: date, bis: date) -> list[tuple[date, date, int]]:
    """Teilt ``von``..``bis`` an jeder Aenderung der Personenzahl des Vertrags (gleiche Zahl = kein Schnitt)."""
    aenderungen = sorted({e.gueltig_ab for e in vertrag.personenzahlen.all() if von < e.gueltig_ab <= bis})
    segmente = []
    start, aktuell = von, personen_am(vertrag, von)
    for datum in aenderungen:
        neu = personen_am(vertrag, datum)
        if neu == aktuell:
            continue
        segmente.append((start, datum - timedelta(days=1), aktuell))
        start, aktuell = datum, neu
    segmente.append((start, bis, aktuell))
    return segmente


def _abschnitte_einer_einheit(einheit, vertraege, von: date, bis: date, leerstand_personen: int, hindernisse: list) -> list[Abschnitt]:
    abschnitte: list[Abschnitt] = []
    naechster_tag = von                    # erster noch nicht zugeordneter Tag
    for v in vertraege:
        start, ende = max(v.beginn, von), min(v.ende or bis, bis)
        if start < naechster_tag:          # ueberlappt mit dem Vorgaenger
            hindernisse.append(_hindernis(
                'vertrag_ueberlappung',
                f'Einheit {einheit.einheit_nr}: Der Vertrag {v.vertragsnummer} überschneidet sich mit einem anderen Vertrag derselben Einheit '
                f'(ab {start.strftime("%d.%m.%Y")}). Bitte Beginn bzw. Ende der Verträge korrigieren; Ein- und Auszugstag zählen beide.',
                einheit_id=einheit.pk, mietvertrag_id=v.pk,
            ))
            start = naechster_tag
        if ende < start:
            continue                       # vollstaendig ueberdeckt
        if start > naechster_tag:
            abschnitte.append(Abschnitt(einheit, None, naechster_tag, start - timedelta(days=1), leerstand_personen))
        for seg_von, seg_bis, personen in _personen_segmente(v, start, ende):
            abschnitte.append(Abschnitt(einheit, v, seg_von, seg_bis, personen))
        naechster_tag = ende + timedelta(days=1)
    if naechster_tag <= bis:
        abschnitte.append(Abschnitt(einheit, None, naechster_tag, bis, leerstand_personen))
    return abschnitte


def ermittle_nutzungsabschnitte(objekt: Objekt, von: date, bis: date) -> NutzungsErgebnis:
    """Nutzungsabschnitte aller Einheiten des Objekts fuer ``von``..``bis`` (inklusive) plus Hindernisse. Nur lesend."""
    if bis < von:
        raise ValueError('Das Ende des Zeitraums liegt vor dem Beginn.')
    je_einheit: dict = defaultdict(list)
    # Alle Vertragsstatus (aktiv/gekuendigt/beendet) zaehlen: ein beendeter Vertrag war im Zeitraum Mieter. Das Modell kennt weder Entwurf noch
    # storniert (``Mietvertrag.STATUS_CHOICES``); es gibt also nichts auszuschliessen.
    vertraege = (
        Mietvertrag.objects.filter(einheit__objekt=objekt, beginn__lte=bis).filter(Q(ende__isnull=True) | Q(ende__gte=von))
        .prefetch_related('personenzahlen').order_by('beginn', 'pk')
    )
    for v in vertraege:
        je_einheit[v.einheit_id].append(v)
    ergebnis = NutzungsErgebnis()
    for einheit in Einheit.objects.filter(objekt=objekt).order_by('einheit_nr', 'pk'):
        ergebnis.abschnitte += _abschnitte_einer_einheit(
            einheit, je_einheit.get(einheit.pk, []), von, bis, objekt.bk_leerstand_personen, ergebnis.hindernisse,
        )
    return ergebnis
