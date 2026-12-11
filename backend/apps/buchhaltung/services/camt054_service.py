"""
camt.054-Abzweig (STUB v1.0).

Erkennt camt.054-Dateien (Wurzelelement <BkToCstmrDbtCdtNtfctn>),
parkt sie als CamtImportLog mit typ='camt054' und Status 'pending_mahnwesen_spec'.
Vollständige R-Transactions-Verarbeitung ist Teil der Mahnwesen-Spec.
"""
import logging
from xml.etree import ElementTree as ET

from django.db import transaction

from .camt054_parser import Camt054ParseError, parse_camt054
from .miet_ruecklastschrift_hinweis_service import lege_hinweise_an

logger = logging.getLogger(__name__)

CAMT054_ROOT_TAGS = {
    'BkToCstmrDbtCdtNtfctn',
}
CAMT053_ROOT_TAGS = {
    'BkToCstmrStmt',
}


def erkenne_camt_typ(xml_bytes: bytes) -> str:
    """
    Erkennt ob eine XML-Datei camt.053 oder camt.054 ist.
    Gibt 'camt053' oder 'camt054' zurück.
    """
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return 'camt053'

    local_name = root.tag.split('}')[-1] if '}' in root.tag else root.tag

    if local_name in CAMT054_ROOT_TAGS:
        return 'camt054'

    # Auch direkte Kinder prüfen (manche camt.054 haben Document als Root)
    for child in root:
        child_local = child.tag.split('}')[-1] if '}' in child.tag else child.tag
        if child_local in CAMT054_ROOT_TAGS:
            return 'camt054'

    return 'camt053'


def verarbeite_camt054(camt_import_log) -> None:
    """
    STUB v1.0 — vollständige R-Transactions-Verarbeitung
    ist Teil der Mahnwesen-Spec (siehe HAUSGELD_NEBENBUCH v1.1 Kap. 11).

    Parkt den Import mit Status 'pending_mahnwesen_spec'.
    Kein BankBuchung / Kontoumsatz wird erzeugt.
    """
    # Nur Eintrag-Zahl mitzählen (leichtgewichtig)
    xml_inhalt = getattr(camt_import_log, '_xml_inhalt', '')
    anzahl_entries = _zaehle_ntry(xml_inhalt) if xml_inhalt else 0

    camt_import_log.typ    = 'camt054'
    camt_import_log.status = 'pending_mahnwesen_spec'
    camt_import_log.notiz  = (
        f"camt.054 angenommen ({anzahl_entries} Einträge). "
        f"Verarbeitung erfolgt mit Mahnwesen-Spec."
    )
    camt_import_log.save(update_fields=['typ', 'status', 'notiz'])

    logger.warning(
        "camt.054 import %s parked — implementation pending (Mahnwesen-Spec).",
        camt_import_log.id,
    )

    # Stufe 4f-1: Mieter-Rücklastschriften als Hinweise (bucht nichts). Fehler dürfen den
    # geparkten Import nicht gefährden: eigener Savepoint, bei Fehler bleibt der Log 'pending'.
    try:
        with transaction.atomic():
            _lege_mieter_hinweise_an(camt_import_log, xml_inhalt)
    except Exception as exc:
        camt_import_log.refresh_from_db(fields=[
            'typ', 'status', 'notiz', 'anzahl_importiert', 'anzahl_duplikate', 'anzahl_erkannt', 'fehler_details',
        ])
        detail = str(exc) if isinstance(exc, Camt054ParseError) else ''
        logger.warning(
            "camt.054 import %s: Mieter-Hinweise nicht angelegt (%s%s).",
            camt_import_log.id, type(exc).__name__, f': {detail}' if detail else '',
        )


def _lege_mieter_hinweise_an(camt_import_log, xml_inhalt: str) -> None:
    """Mieter-Zweig: Hinweise anlegen und Log-Felder NUR bei mindestens einem Mieter-Treffer ändern."""
    if not xml_inhalt:
        return
    parser_ergebnis = parse_camt054(xml_inhalt)
    zaehler = lege_hinweise_an(camt_import_log, parser_ergebnis)
    if zaehler.mieter == 0:
        return

    alle_mieter = zaehler.nicht_mieter == 0 and not zaehler.fehler
    if alle_mieter:
        camt_import_log.status = 'miet_hinweise'
        camt_import_log.notiz += f" {zaehler.mieter} Mieter-Rücklastschrift-Hinweise."
    else:
        camt_import_log.notiz += f" davon {zaehler.mieter} Mieter-Hinweise."
    camt_import_log.anzahl_importiert = zaehler.neu
    camt_import_log.anzahl_duplikate = zaehler.duplikate
    camt_import_log.anzahl_erkannt = zaehler.eindeutig
    camt_import_log.fehler_details = zaehler.fehler
    camt_import_log.save(update_fields=[
        'status', 'notiz', 'anzahl_importiert', 'anzahl_duplikate', 'anzahl_erkannt', 'fehler_details',
    ])


def _zaehle_ntry(xml_inhalt: str) -> int:
    return xml_inhalt.count('<Ntry>')
