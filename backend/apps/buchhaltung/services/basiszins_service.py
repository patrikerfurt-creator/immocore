"""Strikter Basiszinssatz je Halbjahr fuer das Mieter-Mahnwesen (Design Stufe 4d, Abschnitt 3).

Der Basiszinssatz (§ 247 BGB) aendert sich zum 01.01. und 01.07. Anders als
``zinsen.get_basiszinssatz`` (WEG: letzter Satz <= Stichtag, stiller Fallback auf 3,62 %)
verlangt ``basiszins_fuer_halbjahr`` einen Eintrag, dessen ``gueltig_ab`` genau dem
Halbjahresbeginn entspricht. Fehlt er, wird ``BasiszinsFehlt`` geworfen - kein Rueckfall auf
einen aelteren Satz, damit nie mit einem veralteten Satz gemahnt wird.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError

# UNGEPRUEFT - Abgleich mit Bundesbank vor Merge/Prod; Seed erst nach Pruefung per Pflege-UI/Command einspielen.
# Die Werte (aus dem Gedaechtnis, 2026-07 fehlt) liegen NICHT als Migration vor, weil sie das WEG-Verhalten
# (zinsen.get_basiszinssatz: letzter Satz <= Stichtag) aendern wuerden. Ablage als nicht ausgefuehrte Daten:
# backend/apps/buchhaltung/fixtures/basiszinssatz_ungeprueft.json (kein Migrations- oder Startpfad liest sie).


class BasiszinsFehlt(ValidationError):
    """Fuer das Halbjahr ist kein Basiszinssatz gepflegt."""


def halbjahresbeginn(datum: date) -> date:
    """01.01. bzw. 01.07. des Halbjahres, in dem ``datum`` liegt."""
    return date(datum.year, 1 if datum.month <= 6 else 7, 1)


def basiszins_fuer_halbjahr(datum: date) -> Decimal:
    """Basiszinssatz (in Prozent, ggf. negativ) des Halbjahres von ``datum``; ohne Eintrag ``BasiszinsFehlt``."""
    from apps.buchhaltung.models import Basiszinssatz

    beginn = halbjahresbeginn(datum)
    eintrag = Basiszinssatz.objects.filter(gueltig_ab=beginn).first()
    if eintrag is None:
        raise BasiszinsFehlt(
            f'Fuer das Halbjahr ab {beginn:%d.%m.%Y} ist kein Basiszinssatz gepflegt '
            '(Deutsche Bundesbank, Bekanntmachung nach § 247 BGB) - bitte unter Basiszinssaetze nachtragen.'
        )
    return eintrag.satz
