"""
Listen der Postkopien (Spec §5.2, Architektur 10.5): je Serienlauf, je Versammlung
oder je Monat (Einzelschreiben). Eine Zeile je Postkopie, Kosten laufen auf den
Eigentümer (``person``), die Anschrift ist die des Zustellers (``zugang.person``).
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db.models import Q

from ..models import PortalZustellung
from .csv_ausgabe import euro, zu_csv_bytes

PZ = PortalZustellung
BERLIN = ZoneInfo('Europe/Berlin')
PORTO_FEHLT = 'Porto fehlt'

SPALTEN = [
    'eigentuemer_nr', 'eigentuemer_name', 'zu_haenden', 'anschrift', 'objekt', 'einheit',
    'dokument', 'datum', 'seiten', 'blatt', 'porto_stufe', 'porto_eur', 'seitenpreis_eur',
    'seiten_eur', 'summe_eur', 'kostenfrei', 'kopie_status', 'hinweis',
]


class ListenFehler(Exception):
    """Ungültige Auswahl (wird zu HTTP 400)."""


def parse_monat(text: str) -> tuple[datetime, datetime]:
    """'YYYY-MM' → [Monatsbeginn, nächster Monatsbeginn) in Europe/Berlin."""
    try:
        jahr, monat = (int(teil) for teil in str(text).split('-'))
        beginn = datetime(jahr, monat, 1, tzinfo=BERLIN)
    except (ValueError, TypeError) as exc:
        raise ListenFehler('Der Monat muss das Format JJJJ-MM haben.') from exc
    ende = datetime(jahr + (monat == 12), monat % 12 + 1, 1, tzinfo=BERLIN)
    return beginn, ende


def _postkopien():
    return (
        PZ.objects.filter(zurueckgezogen_am__isnull=True)
        .filter(Q(kopie_kanal=PZ.KOPIE_POST) | Q(post_kostenfrei=True))
        .select_related('person', 'zugang__person', 'objekt', 'einheit', 'porto_stufe')
        .order_by('person__personennummer', 'objekt__objektnummer', 'einheit__einheit_nr',
                  'titel', 'bereitgestellt_am')
    )


def waehle_postkopien(*, serienlauf=None, ev=None, monat=None):
    """Genau eine Auswahl: Serienlauf-ID, EV-ID oder Monat ('YYYY-MM')."""
    gesetzt = [wert for wert in (serienlauf, ev, monat) if wert]
    if len(gesetzt) != 1:
        raise ListenFehler('Bitte genau einen Filter angeben: serienlauf, ev oder monat.')
    qs = _postkopien()
    try:
        if serienlauf:
            return qs.filter(serienlauf_id=serienlauf)
        if ev:
            return qs.filter(ev_id=ev)
    except (ValidationError, ValueError) as exc:  # ungültige UUID
        raise ListenFehler('Ungültige ID.') from exc
    beginn, ende = parse_monat(monat)
    return qs.filter(quelle=PZ.QUELLE_EINZELSCHREIBEN,
                     bereitgestellt_am__gte=beginn, bereitgestellt_am__lt=ende)


def _anschrift(zusteller) -> str:
    return ', '.join(teil.strip() for teil in (zusteller.adresse or '').splitlines() if teil.strip())


def _objekt(zustellung) -> str:
    objekt = zustellung.objekt or (zustellung.einheit.objekt if zustellung.einheit else None)
    return objekt.bezeichnung if objekt else ''


def zeile_fuer(zustellung) -> dict:
    """Eine Postkopie als Zeile; Beträge zusätzlich als Cent für die JSON-Liste."""
    zusteller = zustellung.zugang.person
    kostenfrei = zustellung.post_kostenfrei
    seiten = zustellung.seiten
    seiten_cent = (seiten * zustellung.seitenpreis_cent
                   if seiten is not None and zustellung.seitenpreis_cent is not None else None)
    porto_fehlt = zustellung.porto_cent is None and not kostenfrei
    summe_cent = 0 if kostenfrei else zustellung.kosten_cent
    stufe = zustellung.porto_stufe
    return {
        'id': str(zustellung.pk),
        'eigentuemer_nr': zustellung.person.personennummer,
        'eigentuemer_name': zustellung.person.name,
        'zu_haenden': zusteller.name if zusteller.pk != zustellung.person_id else '',
        'anschrift': _anschrift(zusteller),
        'objekt': _objekt(zustellung),
        'einheit': zustellung.einheit.einheit_nr if zustellung.einheit else '',
        'dokument': zustellung.titel,
        'datum': zustellung.bereitgestellt_am.astimezone(BERLIN).strftime('%d.%m.%Y'),
        'seiten': '' if seiten is None else seiten,
        'blatt': '' if zustellung.blatt is None else zustellung.blatt,
        'porto_stufe': stufe.bezeichnung if stufe else '',
        'porto_eur': euro(zustellung.porto_cent),
        'seitenpreis_eur': euro(zustellung.seitenpreis_cent),
        'seiten_eur': euro(seiten_cent),
        'summe_eur': euro(summe_cent),
        'kostenfrei': 'ja' if kostenfrei else 'nein',
        'kopie_status': zustellung.get_kopie_status_display(),
        'hinweis': PORTO_FEHLT if porto_fehlt else '',
        'porto_cent': zustellung.porto_cent,
        'seiten_cent': seiten_cent,
        'summe_cent': summe_cent,
        'porto_fehlt': porto_fehlt,
    }


def summe_fuer(zeilen: list) -> dict:
    """Summen über alle Zeilen; fehlende Beträge zählen 0, ``anzahl_porto_fehlt`` warnt."""
    def _summe(schluessel):
        return sum(z[schluessel] or 0 for z in zeilen)

    return {
        'anzahl': len(zeilen),
        'seiten': sum(z['seiten'] or 0 for z in zeilen),
        'blatt': sum(z['blatt'] or 0 for z in zeilen),
        'porto_cent': _summe('porto_cent'),
        'seiten_cent': _summe('seiten_cent'),
        'summe_cent': _summe('summe_cent'),
        'anzahl_porto_fehlt': sum(1 for z in zeilen if z['porto_fehlt']),
    }


def liste_fuer(**auswahl) -> dict:
    """``{'zeilen': [...], 'summe': {...}}`` für die JSON-Ansicht."""
    zeilen = [zeile_fuer(z) for z in waehle_postkopien(**auswahl)]
    return {'zeilen': zeilen, 'summe': summe_fuer(zeilen)}


def _summenzeile(summe: dict) -> dict:
    return {
        'eigentuemer_name': 'Summe', 'seiten': summe['seiten'], 'blatt': summe['blatt'],
        'porto_eur': euro(summe['porto_cent']), 'seiten_eur': euro(summe['seiten_cent']),
        'summe_eur': euro(summe['summe_cent']),
        'hinweis': (f"{summe['anzahl_porto_fehlt']} x {PORTO_FEHLT}"
                    if summe['anzahl_porto_fehlt'] else ''),
    }


def erzeuge_csv(**auswahl) -> bytes:
    daten = liste_fuer(**auswahl)
    return zu_csv_bytes(SPALTEN, daten['zeilen'] + [_summenzeile(daten['summe'])])


def dateiname(*, serienlauf=None, ev=None, monat=None) -> str:
    if monat:
        return f'postkopien_einzelschreiben_{monat}.csv'
    if serienlauf:
        return f'postkopien_serienlauf_{str(serienlauf)[:8]}_{date.today():%Y%m%d}.csv'
    return f'postkopien_versammlung_{str(ev)[:8]}_{date.today():%Y%m%d}.csv'
