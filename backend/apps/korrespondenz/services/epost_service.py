"""E-Post-Ablage für Korrespondenz-Schreiben.

Der Papier-Fall (weder Portal noch E-Mail) wird nicht mehr manuell gedruckt,
sondern als personalisierte PDF in einen Ordner unterhalb von ``MEDIA_ROOT``
geschrieben, der an den E-Post-Dienstleister übertragen wird. Eine Begleit-CSV
(``versand.csv``) listet Empfänger und Dateinamen.

Pfade sind bewusst Container-Pfade (``/app/media/epost/…``), nie Host-/Windows-
Pfade. Dieses Modul ist modell-neutral: es bekommt ein ``Schreiben`` und fertige
PDF-Bytes und schreibt nur Dateien - Rendering und Ablage in der Akte liegen
woanders (``zustell_service``).

Generalisiert aus ``versammlung.einladung_service`` (``epost_verzeichnis``,
``_schreibe_epost``, ``_schreibe_epost_csv``).
"""
import csv
import io
from pathlib import Path

from django.conf import settings
from django.utils.text import slugify

EPOST_UNTERORDNER = 'epost'
CSV_DATEINAME = 'versand.csv'
CSV_KOPF = ['Name', 'Anschrift', 'Einheit', 'PDF-Datei']


def _empfaenger(schreiben):
    """Zusteller des Schreibens (Zustellbevollmächtigter hat Vorrang)."""
    return schreiben.empfaenger.zustell_adressat()


def _anschrift_text(person) -> str:
    """Einzeilige Anschrift aus den Einzelfeldern (Straße Hausnummer, PLZ Ort)."""
    strasse = ' '.join(
        t for t in ((person.strasse or '').strip(), (getattr(person, 'hausnummer', '') or '').strip()) if t
    )
    teile = [
        strasse,
        f"{(person.plz or '').strip()} {(person.ort or '').strip()}".strip(),
    ]
    return ', '.join(t for t in teile if t)


def hat_anschrift(person) -> bool:
    """Postanschrift in den Einzelfeldern vorhanden (E-Post braucht sie)."""
    return any((getattr(person, feld) or '').strip() for feld in ('strasse', 'plz', 'ort'))


def verzeichnis_fuer_serienlauf(serienlauf_id) -> Path:
    """Zielordner eines Serienlaufs: ``MEDIA_ROOT/epost/SL_<id>/`` (ohne Anlegen)."""
    return Path(settings.MEDIA_ROOT) / EPOST_UNTERORDNER / f'SL_{serienlauf_id}'


def verzeichnis_fuer_schreiben(schreiben) -> Path:
    """Zielordner: je Serienlauf ein Ordner, sonst je Einzelschreiben.

    Der Ordner wird angelegt (inkl. Elternverzeichnisse), falls er fehlt.
    """
    basis = Path(settings.MEDIA_ROOT) / EPOST_UNTERORDNER
    if schreiben.serienlauf_id:
        ordner = verzeichnis_fuer_serienlauf(schreiben.serienlauf_id)
    else:
        ordner = basis / f'EINZEL_{schreiben.id}'
    ordner.mkdir(parents=True, exist_ok=True)
    return ordner


def dateiname_fuer(schreiben) -> str:
    """``<name>_<nummer>.pdf`` - nach dem Empfänger benannt, eindeutig über die Nummer."""
    person = _empfaenger(schreiben)
    name = slugify(f'{person.nachname}-{person.vorname}') or slugify(person.name) or 'empfaenger'
    return f'{name}_{schreiben.nummer}.pdf'


def schreibe_pdf(ordner: Path, schreiben, pdf_bytes: bytes) -> Path:
    """Schreibt die personalisierte PDF in den E-Post-Ordner und gibt den Pfad zurück."""
    pfad = ordner / dateiname_fuer(schreiben)
    pfad.write_bytes(pdf_bytes)
    return pfad


def csv_zeile(schreiben, pdf_pfad: Path) -> list:
    """Eine Zeile der Begleit-CSV für ein E-Post-Schreiben."""
    person = _empfaenger(schreiben)
    einheit = getattr(schreiben.einheit, 'nummer', '') or ''
    return [person.name, _anschrift_text(person), einheit, pdf_pfad.name]


def csv_text(zeilen: list) -> str:
    """Inhalt der Begleitliste als String - Semikolon-getrennt, Kopfzeile vorangestellt."""
    puffer = io.StringIO()
    writer = csv.writer(puffer, delimiter=';', lineterminator='\r\n')
    writer.writerow(CSV_KOPF)
    for zeile in zeilen:
        writer.writerow(zeile)
    return puffer.getvalue()


def schreibe_csv(ordner: Path, zeilen: list) -> Path:
    """Begleitliste ``versand.csv`` - Semikolon-getrennt, UTF-8 mit BOM (Excel-freundlich)."""
    pfad = ordner / CSV_DATEINAME
    pfad.write_text(csv_text(zeilen), encoding='utf-8-sig')
    return pfad
