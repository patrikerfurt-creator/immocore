"""Betriebskostenabrechnung Mieter (Phase 6b-2): Vorauszahlungen je Vertrag und Altsystem-Vorauszahlungen - keine Buchung.

Herleitung der Vorauszahlungen (Soll-Ansatz, Entscheidung N8)
-------------------------------------------------------------
Abgezogen werden die GESTELLTEN Vorauszahlungen: alle Positionen der Buchungsart 016 (Nebenkostenvorauszahlung) von nicht stornierten
``MietSollstellung`` des Vertrags, deren ``periode`` (Monatserster) im Abrechnungszeitraum liegt (Monat von ``zeitraum_von`` bis ``zeitraum_bis``;
der Monat des Beginns zaehlt ganz). Die Betraege stammen aus dem Snapshot der Position (``netto``/``ust_betrag``/``brutto``): Staffeln oder
Aenderungen der Vorauszahlung im Jahr sind dadurch automatisch richtig (jede Sollstellung hat ihren eigenen ``nk_monat``), Teilmonate stehen
schon anteilig in der Position. Steuerfreie Vertraege haben netto = brutto und USt 0.

``vz_bezahlt``/``vz_offen`` sind nur Information (brutto): bezahlt = Summe der aktiven ``MietZahlungZuordnung`` auf genau diese Positionen
(die Zuordnung ist je Position ableitbar; stornierte Zuordnungen und nicht aktive Zahlungen zaehlen nicht), offen = Soll brutto - bezahlt.
Sie gehen NICHT in das Ergebnis und nicht in den Vorschau-Hash ein (offene Vorauszahlungen bleiben eigene offene Posten, RA11).

Altsystem-Vorauszahlungen (Uebergangsjahr): je Vertrag netto/USt mit Pflichtbegruendung (mindestens 10 Zeichen) am Abrechnungskopf
(``MietBKAbrechnung.altsystem_vz``, JSON) - dort ueberleben sie jede Neuberechnung, auch wenn die Mieterabrechnungen verworfen werden.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.buchhaltung.models import MietBKAbrechnung, MietSollstellungPosition, MietZahlungZuordnung

BA_NKVZ = '016'
MIN_BEGRUENDUNG = 10
D0 = Decimal('0.00')


@dataclass(frozen=True)
class Vorauszahlung:
    """Gestellte Vorauszahlungen eines Vertrags im Zeitraum."""
    soll_netto: Decimal = D0
    soll_ust: Decimal = D0
    soll_brutto: Decimal = D0
    bezahlt: Decimal = D0
    offen: Decimal = D0
    anzahl: int = 0


def monatserster(datum: date) -> date:
    return date(datum.year, datum.month, 1)


def vorauszahlungen_je_vertrag(vertrag_ids, von: date, bis: date) -> dict:
    """Gestellte Vorauszahlungen je Vertrag-ID (nur lesend); Vertraege ohne Sollstellung liefern eine leere ``Vorauszahlung``."""
    vertrag_ids = list(vertrag_ids)
    ergebnis = {vid: Vorauszahlung() for vid in vertrag_ids}
    positionen = list(
        MietSollstellungPosition.objects.filter(
            ba__nr=BA_NKVZ, sollstellung__mietvertrag_id__in=vertrag_ids, sollstellung__storniert_am__isnull=True,
            sollstellung__periode__gte=monatserster(von), sollstellung__periode__lte=bis,
        ).select_related('sollstellung')
    )
    bezahlt = _bezahlt_je_position([p.pk for p in positionen])
    summen: dict = {}
    for p in positionen:
        s = summen.setdefault(p.sollstellung.mietvertrag_id, [D0, D0, D0, D0, 0])
        s[0] += p.netto
        s[1] += p.ust_betrag
        s[2] += p.brutto
        s[3] += bezahlt.get(p.pk, D0)
        s[4] += 1
    for vid, (netto, ust, brutto, gezahlt, anzahl) in summen.items():
        ergebnis[vid] = Vorauszahlung(netto, ust, brutto, gezahlt, max(brutto - gezahlt, D0), anzahl)
    return ergebnis


def _bezahlt_je_position(position_ids: list) -> dict:
    zeilen = (
        MietZahlungZuordnung.objects.filter(position_id__in=position_ids, storniert_am__isnull=True, zahlung__status='aktiv')
        .values('position_id').annotate(summe=Sum('betrag'))
    )
    return {z['position_id']: z['summe'] for z in zeilen}


# ---------------------------------------------------------------------------
# Altsystem-Vorauszahlungen
# ---------------------------------------------------------------------------

def altsystem_je_vertrag(abrechnung: MietBKAbrechnung) -> dict:
    """``{vertrag_id (UUID-Text): {'netto': Decimal, 'ust': Decimal, 'begruendung': str}}`` aus dem Abrechnungskopf."""
    ergebnis = {}
    for vertrag_id, e in (abrechnung.altsystem_vz or {}).items():
        ergebnis[vertrag_id] = {'netto': Decimal(e['netto']), 'ust': Decimal(e['ust']), 'begruendung': e.get('begruendung', '')}
    return ergebnis


def _betrag_nicht_negativ(wert, name: str) -> Decimal:
    """Betrag >= 0 mit hoechstens zwei Nachkommastellen (siehe ``bk_abrechnung_service._betrag``); leer = 0."""
    from . import bk_abrechnung_service as abr
    betrag = abr._betrag(wert if wert not in (None, '') else '0', name)
    if betrag < 0:
        raise ValidationError(f'{name}: bitte einen Betrag von 0,00 oder mehr angeben.')
    return betrag


@transaction.atomic
def setze_altsystem_vorauszahlung(ziel, netto, ust, begruendung: str, user, abrechnung=None) -> MietBKAbrechnung:
    """Haelt die im Altsystem gestellten Vorauszahlungen eines Vertrags fest (Pflichtbegruendung, nur Status entwurf/berechnet).

    ``ziel`` ist eine ``MietBKMieterabrechnung`` (die Abrechnung ergibt sich daraus) oder ein ``Mietvertrag`` bzw. seine ID (dann ``abrechnung``
    angeben). Der Vertrag muss in dieser Abrechnung abgerechnet werden (Umlagemodell 'abrechnung', Abschnitt im Zeitraum). Steuerfreie Vertraege
    haben keine USt. ``netto`` und ``ust`` jeweils 0 entfernt den Eintrag (ohne Begruendung). Die abgeleiteten Mieterabrechnungen werden verworfen
    (Status 'entwurf'); der Eintrag bleibt bei jeder Neuberechnung erhalten. Gibt die aktualisierte Abrechnung zurueck.
    """
    from . import bk_abrechnung_service as abr
    from .bk_berechnung_service import _steuerpflichtig, abrechenbare_vertraege

    if hasattr(ziel, 'abrechnung_id') and hasattr(ziel, 'mietvertrag_id'):
        abrechnung, vertrag_id = ziel.abrechnung, ziel.mietvertrag_id
    else:
        if abrechnung is None:
            raise ValidationError('Bitte die Abrechnung angeben.')
        vertrag_id = getattr(ziel, 'pk', ziel)
    abrechnung = abr._sperre_abrechnung(abrechnung)
    abr._pruefe_bearbeitbar(abrechnung)
    vertraege = abrechenbare_vertraege(abrechnung)
    vertrag = vertraege.get(vertrag_id) or vertraege.get(_als_uuid(vertrag_id))
    if vertrag is None:
        raise ValidationError('Dieser Mietvertrag wird in dieser Abrechnung nicht abgerechnet (Umlagemodell oder Zeitraum).')
    netto, ust = _betrag_nicht_negativ(netto, 'Netto'), _betrag_nicht_negativ(ust, 'USt')
    begruendung = (begruendung or '').strip()
    eintraege = dict(abrechnung.altsystem_vz or {})
    if netto == 0 and ust == 0:
        eintraege.pop(str(vertrag.pk), None)
    else:
        if len(begruendung) < MIN_BEGRUENDUNG:
            raise ValidationError(f'Bitte eine Begründung mit mindestens {MIN_BEGRUENDUNG} Zeichen angeben.')
        if ust and not _steuerpflichtig(vertrag, abrechnung.objekt):
            raise ValidationError('Ein steuerfrei abgerechneter Vertrag (keine USt-Option, Objekt nicht steuerpflichtig oder Satz 0) hat keine '
                                  'Umsatzsteuer (§ 14c UStG); bitte die USt mit 0,00 angeben.')
        eintraege[str(vertrag.pk)] = {
            'netto': format(netto, 'f'), 'ust': format(ust, 'f'), 'begruendung': begruendung,
            'erfasst_von': user.pk if user is not None else None, 'erfasst_am': timezone.now().isoformat(),
        }
    abr._verwerfe_ableitung(abrechnung)
    abrechnung.refresh_from_db()
    abrechnung.altsystem_vz = eintraege
    abrechnung.save(update_fields=['altsystem_vz'])
    return abrechnung


def _als_uuid(wert):
    import uuid
    try:
        return uuid.UUID(str(wert))
    except (ValueError, TypeError, AttributeError):
        return None
