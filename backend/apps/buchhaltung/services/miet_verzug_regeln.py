"""Reine Verzugsregeln fuer das Mieter-Mahnwesen (Design Stufe 4d, Abschnitte 2 und 3). Keine DB-Zugriffe.

- ``verzugszins_aufschlag``: Prozentpunkte ueber dem Basiszins (§ 288 BGB).
- ``wirksamkeitsdatum_tilgung``: ab welchem Tag eine Zahlung zinsrechnerisch tilgt.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.buchhaltung.services.werktage import bankarbeitstag_vorher

SCHULDNER_VERBRAUCHER = 'verbraucher'
SCHULDNER_UNTERNEHMER = 'unternehmer'
SCHULDNER_TYPEN = (SCHULDNER_VERBRAUCHER, SCHULDNER_UNTERNEHMER)

AUFSCHLAG_VERBRAUCHER = Decimal('5.00')   # § 288 Abs. 1 BGB
AUFSCHLAG_UNTERNEHMER = Decimal('9.00')   # § 288 Abs. 2 BGB


def pruefe_schuldner_typ(schuldner_typ) -> str:
    """Hart: ohne gueltigen Schuldnertyp keine Verzugsrechnung (kein stiller Default)."""
    if schuldner_typ not in SCHULDNER_TYPEN:
        raise ValidationError(
            'Am Mietvertrag ist kein Schuldnertyp (Verbraucher/Unternehmer) hinterlegt - '
            'Mahnwesen und Verzugszinsen nicht moeglich. Bitte im Mietvertrag pflegen.'
        )
    return schuldner_typ


def verzugszins_aufschlag(schuldner_typ, vermieter_unternehmer: bool) -> Decimal:
    """9 Pp. nur, wenn Mieter Unternehmer UND Vermieter Unternehmer (kein Verbraucher beteiligt), sonst 5 Pp."""
    pruefe_schuldner_typ(schuldner_typ)
    if schuldner_typ == SCHULDNER_UNTERNEHMER and bool(vermieter_unternehmer):
        return AUFSCHLAG_UNTERNEHMER
    return AUFSCHLAG_VERBRAUCHER


def wirksamkeitsdatum_tilgung(schuldner_typ, gutschriftsdatum: date, bundesland: str) -> date:
    """Zinsrechnerisches Wirksamkeitsdatum einer Zahlung (Design M10).

    Verbraucher: Rechtzeitigkeit = Leistungshandlung (BGH VIII ZR 222/15), Gutschrift minus
    1 Bankarbeitstag. Unternehmer: Eingang beim Glaeubiger = Gutschriftsdatum.
    """
    pruefe_schuldner_typ(schuldner_typ)
    if schuldner_typ == SCHULDNER_VERBRAUCHER:
        return bankarbeitstag_vorher(gutschriftsdatum, bundesland)
    return gutschriftsdatum
