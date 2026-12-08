"""Nicht blockierende Vertragswarnungen zu Kuendigungsverzicht und Staffelmiete.

Spec MODUL_MIETBUCHHALTUNG.md 4.1a. Reine Funktion ohne DB-Zugriff: sie speist
``Mietvertrag.konsistenz_warnungen()`` und den zustandslosen Endpunkt
``POST /api/v1/mietvertraege/warnungen/`` (eine Quelle der Warnlogik).
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Iterable, Optional, Tuple

VERZICHT_MAX_JAHRE = 4
STAFFEL_MIN_ABSTAND_MONATE = 12


def _datum_de(tag: date) -> str:
    return tag.strftime('%d.%m.%Y')


def _betrag_de(betrag: Decimal) -> str:
    return f'{Decimal(betrag):,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


def datum_plus_jahre(tag: date, jahre: int) -> date:
    """Addiert Kalenderjahre; der 29.02. wird in Nicht-Schaltjahren zum 28.02."""
    try:
        return tag.replace(year=tag.year + jahre)
    except ValueError:
        return tag.replace(year=tag.year + jahre, day=28)


def datum_plus_monate(tag: date, monate: int) -> date:
    """Addiert Kalendermonate; ein nicht existierender Tag wird auf den Monatsletzten gekappt."""
    jahr, monat0 = divmod(tag.year * 12 + (tag.month - 1) + monate, 12)
    monat = monat0 + 1
    return date(jahr, monat, min(tag.day, monthrange(jahr, monat)[1]))


def _warnung_kuendigungsverzicht(beginn, vertragsabschluss, kuendigungsverzicht_bis):
    if not kuendigungsverzicht_bis:
        return None
    fristbeginn = vertragsabschluss or beginn
    if not fristbeginn:
        return None
    if kuendigungsverzicht_bis > datum_plus_jahre(fristbeginn, VERZICHT_MAX_JAHRE):
        return (
            'Kündigungsverzicht überschreitet 4 Jahre ab Vertragsabschluss/-beginn; '
            'insbesondere bei Wohnraum kann die Klausel (teilweise) unwirksam sein '
            '— bitte rechtlich prüfen.'
        )
    return None


def _warnungen_staffeln(beginn, ende, kaltmiete, staffeln):
    warnungen = []
    if not staffeln:
        return warnungen
    stufen = sorted(staffeln, key=lambda s: s[0])
    vorher_datum = beginn
    vorher_miete = kaltmiete
    for gueltig_ab, stufe_miete in stufen:
        if vorher_datum is not None and gueltig_ab < datum_plus_monate(
            vorher_datum, STAFFEL_MIN_ABSTAND_MONATE
        ):
            warnungen.append(
                f'Staffel ab {_datum_de(gueltig_ab)}: Der Abstand zur vorherigen '
                f'Stufe ({_datum_de(vorher_datum)}) beträgt weniger als 12 Monate '
                '(§ 557a Abs. 2 BGB: die Miete muss jeweils mindestens ein Jahr '
                'unverändert bleiben).'
            )
        if (
            vorher_miete is not None
            and stufe_miete is not None
            and Decimal(stufe_miete) <= Decimal(vorher_miete)
        ):
            warnungen.append(
                f'Staffel ab {_datum_de(gueltig_ab)}: Die Kaltmiete '
                f'({_betrag_de(stufe_miete)} €) ist nicht höher als die der Vorstufe '
                f'({_betrag_de(vorher_miete)} €).'
            )
        if ende is not None and gueltig_ab > ende:
            warnungen.append(
                f'Staffel ab {_datum_de(gueltig_ab)} liegt nach dem Vertragsende '
                f'({_datum_de(ende)}) und wird nie wirksam.'
            )
        vorher_datum = gueltig_ab
        vorher_miete = stufe_miete
    return warnungen


def mietvertrag_vertragswarnungen(
    beginn: Optional[date],
    ende: Optional[date],
    vertragsabschluss: Optional[date],
    kuendigungsverzicht_bis: Optional[date],
    kaltmiete: Optional[Decimal],
    staffeln: Iterable[Tuple[date, Optional[Decimal]]],
) -> list[str]:
    """Liefert deutsche Warntexte zu Kuendigungsverzicht und Staffelmiete.

    ``staffeln`` ist eine Liste von ``(gueltig_ab, kaltmiete)``; ``kaltmiete`` ist
    die Anfangsmiete. Fehlende Angaben (``None``) werden uebersprungen statt Fehler
    zu werfen. Die Warnungen sind nicht blockierend.
    """
    warnungen = []
    verzicht = _warnung_kuendigungsverzicht(beginn, vertragsabschluss, kuendigungsverzicht_bis)
    if verzicht:
        warnungen.append(verzicht)
    warnungen.extend(_warnungen_staffeln(beginn, ende, kaltmiete, list(staffeln or [])))
    return warnungen
