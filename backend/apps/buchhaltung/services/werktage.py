"""Werktage und Bankarbeitstage fuer das Mieter-Mahnwesen (Design Stufe 4d, Abschnitt 2, D7/M9).

Anders als ``sepa_fristen_service`` (Feiertage nur fuer ein Fenster um *heute*, bei unbekanntem
Bundesland stiller Rueckfall auf HE) rechnet dieses Modul **rueckwirkend und vorwaerts** korrekt:
die Feiertage werden je Kalenderjahr des betrachteten Datums geladen, das Bundesland ist Pflicht
und ein fehlendes oder unbekanntes Bundesland ist ein harter Fehler (kein Fallback).

Begriffe (§ 556b Abs. 1 BGB, bei Gewerberaum ueber § 579 Abs. 2 BGB):
- Werktag = Montag bis Freitag ohne gesetzlichen Feiertag im Bundesland des Objekts. Der Samstag
  ist nie Werktag (BGH VIII ZR 129/09 vom 13.07.2010); 24.12. und 31.12. sind Werktage.
- 3. Werktag ab Faelligkeit: der Faelligkeitstag selbst zaehlt mit, wenn er ein Werktag ist.
- Verzug ab = Tag nach dem 3. Werktag.
- Bankarbeitstag = derselbe Kalender wie der Werktag (wie ``sepa_fristen_service``: Mo-Fr ohne
  Landesfeiertage). Banken behandeln 24.12./31.12. haeufig nicht als Geschaeftstag; hier bewusst
  nicht modelliert (Abgleich mit Steuerberater/Anwalt, siehe Design M10).

Feiertagsbestand: Bibliothek ``holidays`` (Germany, je Bundesland) - enthaelt u. a. BY Heilige
Drei Koenige, Fronleichnam (BW/BY/HE/NW/RP/SL), Reformationstag (BB/HB/HH/MV/NI/SN/ST/SH/TH),
Buss- und Bettag (SN), Frauentag (BE). Kommunale Feiertage (z. B. Augsburger Friedensfest,
Mariae Himmelfahrt in BY) sind nicht Teil der Landesfeiertage und werden nicht beruecksichtigt.
"""
from __future__ import annotations

import functools
from datetime import date, timedelta

from django.core.exceptions import ValidationError

BUNDESLAENDER = frozenset({
    'BB', 'BE', 'BW', 'BY', 'HB', 'HE', 'HH', 'MV', 'NI', 'NW', 'RP', 'SH', 'SL', 'SN', 'ST', 'TH',
})

WERKTAGE_BIS_VERZUG = 3
_SUCHGRENZE_TAGE = 60  # Schutz gegen Endlosschleifen; 3 Werktage liegen immer binnen weniger Tage


class BundeslandFehlt(ValidationError):
    """Bundesland am Objekt fehlt oder ist unbekannt - Werktagsrechnung nicht moeglich."""


def pruefe_bundesland(bundesland) -> str:
    """Gibt das normalisierte Kuerzel (z. B. 'BY') zurueck oder wirft ``BundeslandFehlt``."""
    kuerzel = (bundesland or '').strip().upper()
    if not kuerzel:
        raise BundeslandFehlt(
            'Am Objekt ist kein Bundesland hinterlegt - Werktage und Feiertage lassen sich '
            'nicht bestimmen. Bitte das Bundesland im Objekt pflegen.'
        )
    if kuerzel not in BUNDESLAENDER:
        raise BundeslandFehlt(
            f'Unbekanntes Bundesland „{bundesland}“ - erwartet wird ein Kuerzel wie BY oder HE.'
        )
    return kuerzel


@functools.lru_cache(maxsize=256)
def _feiertage(bundesland: str, jahr: int) -> frozenset:
    import holidays
    return frozenset(holidays.Germany(state=bundesland, years={jahr}).keys())


def ist_feiertag(datum: date, bundesland: str) -> bool:
    """True, wenn ``datum`` ein gesetzlicher Feiertag im Bundesland ist (Jahr des Datums, rueckwirkend/vorwaerts)."""
    kuerzel = pruefe_bundesland(bundesland)
    return datum in _feiertage(kuerzel, datum.year)


def ist_werktag(datum: date, bundesland: str) -> bool:
    """Montag bis Freitag und kein gesetzlicher Feiertag im Bundesland (Samstag nie Werktag)."""
    kuerzel = pruefe_bundesland(bundesland)
    return datum.weekday() < 5 and datum not in _feiertage(kuerzel, datum.year)


def dritter_werktag(faellig_am: date, bundesland: str) -> date:
    """3. Werktag ab ``faellig_am`` (der Faelligkeitstag zaehlt mit, falls er ein Werktag ist)."""
    pruefe_bundesland(bundesland)
    gezaehlt = 0
    tag = faellig_am
    for _ in range(_SUCHGRENZE_TAGE):
        if ist_werktag(tag, bundesland):
            gezaehlt += 1
            if gezaehlt == WERKTAGE_BIS_VERZUG:
                return tag
        tag += timedelta(days=1)
    raise ValidationError(f'3. Werktag ab {faellig_am:%d.%m.%Y} nicht bestimmbar.')


def verzug_ab(faellig_am: date, bundesland: str) -> date:
    """Erster Verzugstag: der Tag nach dem 3. Werktag ab ``faellig_am``."""
    return dritter_werktag(faellig_am, bundesland) + timedelta(days=1)


def bankarbeitstag_vorher(datum: date, bundesland: str) -> date:
    """Letzter Bankarbeitstag *vor* ``datum`` (``datum`` selbst zaehlt nie)."""
    pruefe_bundesland(bundesland)
    tag = datum - timedelta(days=1)
    for _ in range(_SUCHGRENZE_TAGE):
        if ist_werktag(tag, bundesland):
            return tag
        tag -= timedelta(days=1)
    raise ValidationError(f'Bankarbeitstag vor {datum:%d.%m.%Y} nicht bestimmbar.')
