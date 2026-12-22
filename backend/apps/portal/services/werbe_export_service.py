"""
Werbe-Export (Spec §5.2, E16, Architektur 1.5): Einwilligungen in Werbung für
Maurer Immobilien Service bzw. Demme, als CSV für die jeweilige Firma.

Stand je Zugang ist die jüngste Zeile der Art. ``erstelle_export`` liefert, was
seit dem letzten Export dieser Firma neu ist (aktuell erteilt) bzw. widerrufen
wurde (nur wenn die Erteilung in einem früheren Export stand). Die Zeilen werden
einmalig am Export protokolliert; ``csv_fuer_export`` erzeugt daraus jederzeit
dieselbe Datei.
"""
from django.db import connection, transaction

from ..models import PortalEinwilligung, WerbeExport
from . import zugang_service
from .csv_ausgabe import zu_csv_bytes
from .postkopie_csv import BERLIN

PE = PortalEinwilligung
ART_JE_FIRMA = {
    WerbeExport.FIRMA_MAURER: PE.ART_WERBUNG_MAURER,
    WerbeExport.FIRMA_DEMME: PE.ART_WERBUNG_DEMME,
}
SPALTEN_EXPORT = ['aktion', 'name', 'anrede', 'email', 'anschrift', 'erteilt_am',
                  'widerrufen_am', 'textversion']
SPALTEN_GESAMT = ['name', 'anrede', 'email', 'anschrift', 'erteilt_am', 'textversion']


class WerbeExportFehler(Exception):
    """Unbekannte Firma o. Ä. (wird zu HTTP 400)."""


def _art(firma: str) -> str:
    if firma not in ART_JE_FIRMA:
        raise WerbeExportFehler('Unbekannte Firma (maurer oder demme).')
    return ART_JE_FIRMA[firma]


def _juengste_je_zugang(art: str):
    """Jüngste Zeile der Art je Zugang (PostgreSQL ``DISTINCT ON``)."""
    return (
        PE.objects.filter(art=art).select_related('person')
        .order_by('zugang_id', '-zeitpunkt', '-id').distinct('zugang_id')
    )


def _bereits_exportiert_ids(firma: str) -> set:
    return set(
        WerbeExport.einwilligungen.through.objects
        .filter(werbeexport__firma=firma).values_list('portaleinwilligung_id', flat=True)
    )


def _war_erteilung_exportiert(zeile, exportiert: set) -> bool:
    erteilungen = PE.objects.filter(zugang_id=zeile.zugang_id, art=zeile.art,
                                    wert=PE.WERT_ERTEILT, pk__in=exportiert)
    return erteilungen.exists()


def _neue_und_widerrufene(firma: str) -> tuple[list, list]:
    exportiert = _bereits_exportiert_ids(firma)
    neu, widerruf = [], []
    for zeile in _juengste_je_zugang(_art(firma)):
        if zeile.pk in exportiert:
            continue
        if zeile.wert == PE.WERT_ERTEILT:
            neu.append(zeile)
        elif _war_erteilung_exportiert(zeile, exportiert):
            widerruf.append(zeile)
    return neu, widerruf


def _sperre(firma: str) -> None:
    """Serialisiert gleichzeitige Exporte derselben Firma (bis Transaktionsende)."""
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [f'werbe_export_{firma}'])


def erstelle_export(firma: str, user) -> WerbeExport:
    """Legt einen neuen Export an (auch leer, damit der Zeitpunkt protokolliert ist)."""
    _art(firma)
    with transaction.atomic():
        _sperre(firma)
        neu, widerruf = _neue_und_widerrufene(firma)
        export = WerbeExport.objects.create(
            firma=firma, erstellt_von=user,
            anzahl_neu=len(neu), anzahl_widerrufen=len(widerruf),
        )
        export.einwilligungen.add(*neu, *widerruf)
    return export


def _datum(zeitpunkt) -> str:
    return zeitpunkt.astimezone(BERLIN).strftime('%d.%m.%Y %H:%M') if zeitpunkt else ''


def _stammdaten(zeile) -> dict:
    person = zeile.person
    return {
        'name': person.name,
        'anrede': person.anrede,
        'email': zugang_service.person_email(person),
        'anschrift': ', '.join(t.strip() for t in (person.adresse or '').splitlines() if t.strip()),
        'textversion': zeile.text_version,
    }


def _erteilung_vor(zeile):
    return (PE.objects.filter(zugang_id=zeile.zugang_id, art=zeile.art, wert=PE.WERT_ERTEILT,
                              zeitpunkt__lte=zeile.zeitpunkt)
            .order_by('-zeitpunkt', '-id').first())


def _export_zeile(zeile) -> dict:
    daten = _stammdaten(zeile)
    if zeile.wert == PE.WERT_ERTEILT:
        return {**daten, 'aktion': 'neu', 'erteilt_am': _datum(zeile.zeitpunkt)}
    erteilung = _erteilung_vor(zeile)
    return {**daten, 'aktion': 'widerruf', 'widerrufen_am': _datum(zeile.zeitpunkt),
            'erteilt_am': _datum(erteilung.zeitpunkt) if erteilung else ''}


def csv_fuer_export(export: WerbeExport) -> bytes:
    """Reproduziert die CSV allein aus den protokollierten Zeilen."""
    zeilen = (export.einwilligungen.select_related('person')
              .order_by('wert', 'person__nachname', 'person__firmenname', 'zeitpunkt'))
    ausgabe = [_export_zeile(z) for z in zeilen]
    ausgabe.sort(key=lambda z: (z['aktion'] != 'neu', z['name']))
    return zu_csv_bytes(SPALTEN_EXPORT, ausgabe)


def gesamtliste(firma: str) -> bytes:
    """CSV aller aktuell gültigen (nicht widerrufenen) Einwilligungen der Firma."""
    zeilen = [z for z in _juengste_je_zugang(_art(firma)) if z.wert == PE.WERT_ERTEILT]
    ausgabe = [{**_stammdaten(z), 'erteilt_am': _datum(z.zeitpunkt)} for z in zeilen]
    ausgabe.sort(key=lambda z: z['name'])
    return zu_csv_bytes(SPALTEN_GESAMT, ausgabe)


def dateiname_export(export: WerbeExport) -> str:
    return f'werbe_export_{export.firma}_{export.zeitpunkt.astimezone(BERLIN):%Y%m%d_%H%M}.csv'


def dateiname_gesamtliste(firma: str) -> str:
    from django.utils import timezone
    return f'werbe_gesamtliste_{firma}_{timezone.localdate():%Y%m%d}.csv'
