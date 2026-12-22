"""
Gemeinsame CSV-Ausgabe der Portal-Listen: Semikolon, UTF-8 mit BOM (Excel),
deutsche Dezimalkommas, Schutz vor Formel-Einschleusung.
"""
import csv
import io
from decimal import Decimal

BOM_ENCODING = 'utf-8-sig'
_FORMEL_ANFANG = ('=', '+', '@', '\t', '\r')


def euro(cent) -> str:
    """Cent als deutscher Eurobetrag ('1,23'); ``None`` → leer."""
    if cent is None:
        return ''
    betrag = (Decimal(int(cent)) / 100).quantize(Decimal('0.01'))
    return f'{betrag:.2f}'.replace('.', ',')


def _zelle(wert) -> str:
    text = '' if wert is None else str(wert)
    text = text.replace('\r\n', ' ').replace('\n', ' ')
    gefaehrlich = text.startswith(_FORMEL_ANFANG) or (
        text.startswith('-') and not text[1:2].isdigit())
    return "'" + text if gefaehrlich else text


def zu_csv_bytes(spalten: list, zeilen: list) -> bytes:
    """``zeilen`` sind Dicts; fehlende Schlüssel werden leer ausgegeben."""
    puffer = io.StringIO()
    schreiber = csv.writer(puffer, delimiter=';', quoting=csv.QUOTE_MINIMAL, lineterminator='\r\n')
    schreiber.writerow(spalten)
    for zeile in zeilen:
        schreiber.writerow([_zelle(zeile.get(spalte)) for spalte in spalten])
    return puffer.getvalue().encode(BOM_ENCODING)
