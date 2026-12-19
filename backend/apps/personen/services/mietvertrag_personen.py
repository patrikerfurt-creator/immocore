"""Betriebskostenabrechnung Mieter (Phase 6a): Personenzahl-Historie je Mietvertrag, tagegenau.

``personen_am`` und ``personen_tage`` sind reine Auswertungen der Historie ``MietvertragPersonen`` (nur lesend, keine
Geschäftsregeln des Vertrags). Tage werden inklusive Anfangs- und Endtag gezählt (``von`` und ``bis`` zählen mit), wie die
Nutzungsabschnitte der Abrechnung. Vor dem ersten Eintrag ist die Personenzahl 0 und gilt als Hindernis (siehe
``personen_tage_ohne_angabe``). ``personenzahl_eintrag_anlegen``/``_loeschen`` sperren, sobald der Vertrag in einer BK-Abrechnung steht.
"""
from __future__ import annotations

from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from . import bk_vertrag

SPERRTEXT = (
    'Die Personenzahl kann nicht mehr geändert werden, weil der Vertrag bereits in einer Betriebskostenabrechnung enthalten ist. '
    'Zum Ändern muss zuerst die Abrechnung storniert oder durch eine Korrektur ersetzt werden.'
)


def _historie(vertrag) -> list[tuple[date, int]]:
    """Einträge aufsteigend nach Datum; nutzt einen Prefetch von ``personenzahlen``, wenn vorhanden."""
    return sorted((e.gueltig_ab, e.anzahl) for e in vertrag.personenzahlen.all())


def personen_am(vertrag, datum: date) -> int:
    """Personenzahl am Stichtag: letzter Eintrag mit ``gueltig_ab <= datum``; vor dem ersten Eintrag 0."""
    anzahl = 0
    for gueltig_ab, n in _historie(vertrag):
        if gueltig_ab > datum:
            break
        anzahl = n
    return anzahl


def _pruefe_zeitraum(von: date, bis: date) -> None:
    if bis < von:
        raise ValueError('Das Ende des Zeitraums liegt vor dem Beginn.')


def personen_tage(vertrag, von: date, bis: date) -> int:
    """Personentage im Zeitraum ``von`` bis ``bis`` (beide inklusive): Summe der Personenzahl je Kalendertag."""
    _pruefe_zeitraum(von, bis)
    historie = _historie(vertrag)
    summe = 0
    tag = von
    anzahl = 0
    index = 0
    # Stand am ersten Tag bestimmen, danach nur an Eintragsgrenzen springen (tagegenau, ohne Schleife über jeden Tag).
    while index < len(historie) and historie[index][0] <= tag:
        anzahl = historie[index][1]
        index += 1
    while tag <= bis:
        naechster = historie[index][0] if index < len(historie) else None
        ende = bis if naechster is None or naechster > bis else naechster - timedelta(days=1)
        summe += anzahl * ((ende - tag).days + 1)
        tag = ende + timedelta(days=1)
        if naechster is not None and tag == naechster:
            anzahl = historie[index][1]
            index += 1
    return summe


def personen_tage_ohne_angabe(vertrag, von: date, bis: date) -> int:
    """Anzahl Kalendertage im Zeitraum vor dem ersten Eintrag (dort ist die Personenzahl unbekannt); >0 = Hindernis."""
    _pruefe_zeitraum(von, bis)
    historie = _historie(vertrag)
    if not historie:
        return (bis - von).days + 1
    erster = historie[0][0]
    if erster <= von:
        return 0
    return (min(bis, erster - timedelta(days=1)) - von).days + 1


def personenzahl_eintrag_anlegen(vertrag, gueltig_ab: date, anzahl: int):
    """Neuen Eintrag anlegen; ValidationError bei Sperre (BK-Abrechnung), negativer Zahl oder doppeltem Datum."""
    from apps.personen.models import MietvertragPersonen
    if bk_vertrag.ist_in_bk_abrechnung(vertrag):
        raise ValidationError(SPERRTEXT)
    if anzahl < 0:
        raise ValidationError('Die Personenzahl darf nicht negativ sein.')
    try:
        with transaction.atomic():
            return MietvertragPersonen.objects.create(vertrag=vertrag, gueltig_ab=gueltig_ab, anzahl=anzahl)
    except IntegrityError:
        raise ValidationError(f'Für den {gueltig_ab.strftime("%d.%m.%Y")} gibt es bereits einen Eintrag. Bitte diesen löschen und neu anlegen.')


def personenzahl_eintrag_loeschen(eintrag) -> None:
    """Eintrag löschen; ValidationError, wenn der Vertrag in einer BK-Abrechnung steht."""
    if bk_vertrag.ist_in_bk_abrechnung(eintrag.vertrag):
        raise ValidationError(SPERRTEXT)
    eintrag.delete()
