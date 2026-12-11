"""
camt.054-Parser (Stufe 4f-1a) — reine Funktion, schreibt nichts.

Liest die R-Transaktionen (Rücklastschriften auf eigene Lastschriften) aus einer camt.054
(``BkToCstmrDbtCdtNtfctn``). Namespace-tolerant (lokale Tag-Namen); getestet gegen die
ISO-20022-Standardstruktur der Versionen 001.02 und 001.08, andere Versionen werden
versucht und die Version wird im Ergebnis protokolliert.

Relevant ist nur ein Eintrag mit ``CdtDbtInd = DBIT``, ``RvslInd`` nicht gesetzt und
(``RtrInf`` vorhanden oder ``BkTxCd`` = PMNT/IDDT/UPDD). Gutschriften (CRDT) und reine
Belastungsavise werden übersprungen und nur gezählt.

Je ``TxDtls`` wird eine Transaktion geliefert (Mehrfach-Einträge: ein Ergebnis je Transaktion).
Der Parser kennt weder WEG noch Miete: die Zuordnung (E2E -> Mietlastschrift) macht der
``miet_ruecklastschrift_hinweis_service``.

Datenschutz: ``schuldner_name`` ist nur Rohauszug (kein Erkennungssignal) und gehört nicht in Logs.
"""
import logging
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Optional
from xml.etree import ElementTree as ET

logger = logging.getLogger(__name__)

ROHDATEN_MAX_BYTES = 8 * 1024
ROOT_TAG = 'BkToCstmrDbtCdtNtfctn'
# BkTxCd PMNT/IDDT/UPDD = "Unpaid Direct Debit" (Rücklastschrift)
RUECKLASTSCHRIFT_BKTXCD = ('PMNT', 'IDDT', 'UPDD')
_VERSION_RE = re.compile(r'camt\.054\.(\d{3}\.\d{2})')


class Camt054ParseError(ValueError):
    """Die Datei ist keine lesbare camt.054 (kaputtes XML, falsche Wurzel, DOCTYPE)."""


@dataclass
class Camt054Transaktion:
    """Eine relevante R-Transaktion (eine ``TxDtls`` bzw. ein Eintrag ohne ``TxDtls``)."""
    konto_iban: str = ''
    ntry_ref: str = ''
    ntry_acct_svcr_ref: str = ''
    tx_acct_svcr_ref: str = ''
    tx_id: str = ''
    end_to_end_id: str = ''
    mandats_id: str = ''
    betrag_original: Optional[Decimal] = None    # InstdAmt vor TxAmt vor Ntry/Amt (nur bei einer TxDtls)
    betrag_buchung: Optional[Decimal] = None     # gebuchter Betrag (Ntry/Amt bei einer TxDtls, sonst Tx-Betrag)
    waehrung: str = ''
    gebuehr: Optional[Decimal] = None            # Summe der Chrgs; None = keine Angabe
    buchungsdatum: Optional[date] = None
    valutadatum: Optional[date] = None
    bktxcd: str = ''
    r_code: str = ''
    r_zusatzinfo: str = ''
    original_faelligkeit: Optional[date] = None  # RltdDts/IntrBkSttlmDt
    schuldner_name: str = ''                     # nur Rohauszug, kein Signal, nie loggen
    schuldner_iban: str = ''
    rohdaten: str = ''                           # TxDtls-XML, auf ROHDATEN_MAX_BYTES gekürzt


@dataclass
class Camt054Ergebnis:
    """Ergebnis eines Parserlaufs."""
    version: str = ''
    anzahl_ntry: int = 0
    transaktionen: list = field(default_factory=list)      # list[Camt054Transaktion]
    uebersprungen: int = 0                                  # Einträge ohne R-Transaktion (CRDT, Avis, Storno)
    fehler: list = field(default_factory=list)              # list[dict] nicht lesbare Einträge (ohne Klarnamen)


# ---------------------------------------------------------------------------
# XML-Hilfen (namespace-tolerant)
# ---------------------------------------------------------------------------

def _lokal(tag) -> str:
    return tag.split('}')[-1] if isinstance(tag, str) else ''


def _entferne_namespaces(root) -> None:
    for el in root.iter():
        el.tag = _lokal(el.tag)


def _kind(el, *pfad):
    """Erstes Element entlang des Kindpfads oder None."""
    for name in pfad:
        if el is None:
            return None
        el = next((c for c in el if c.tag == name), None)
    return el


def _kinder(el, name) -> list:
    return [] if el is None else [c for c in el if c.tag == name]


def _text(el, *pfad) -> str:
    ziel = _kind(el, *pfad) if pfad else el
    return (ziel.text or '').strip() if ziel is not None and ziel.text else ''


def _erstes_text(el, *pfade) -> str:
    for pfad in pfade:
        wert = _text(el, *pfad)
        if wert:
            return wert
    return ''


def _nachfahre_text(el, name) -> str:
    """Text des ersten Nachfahren mit diesem lokalen Namen (z.B. Dbtr/Nm vs. v08 Dbtr/Pty/Nm)."""
    if el is None:
        return ''
    for e in el.iter(name):
        if e.text and e.text.strip():
            return e.text.strip()
    return ''


def _betrag(el) -> Optional[Decimal]:
    if el is None or not (el.text or '').strip():
        return None
    try:
        wert = Decimal(el.text.strip())
    except InvalidOperation:
        raise Camt054ParseError('Ungültiger Betrag.')
    return abs(wert)


def _datum(el, *pfad) -> Optional[date]:
    """Datum aus ``<x><Dt>`` oder ``<x><DtTm>`` (bzw. direktem Text)."""
    knoten = _kind(el, *pfad) if pfad else el
    if knoten is None:
        return None
    roh = _erstes_text(knoten, ('Dt',), ('DtTm',)) or (knoten.text or '').strip()
    if not roh:
        return None
    try:
        return date.fromisoformat(roh[:10])
    except ValueError:
        raise Camt054ParseError('Ungültiges Datum.')


def _bktxcd(ntry) -> str:
    bk = _kind(ntry, 'BkTxCd')
    if bk is None:
        return ''
    domn = _kind(bk, 'Domn')
    if domn is not None:
        teile = (_text(domn, 'Cd'), _text(domn, 'Fmly', 'Cd'), _text(domn, 'Fmly', 'SubFmlyCd'))
        if any(teile):
            return '/'.join(teile)
    prtry = _text(bk, 'Prtry', 'Cd')
    return f'Prtry:{prtry}' if prtry else ''


def _rohdaten(tx_el, ntry) -> str:
    quelle = tx_el if tx_el is not None else ntry
    roh = ET.tostring(quelle, encoding='unicode')
    return roh.encode('utf-8')[:ROHDATEN_MAX_BYTES].decode('utf-8', errors='ignore')


def _summe_gebuehren(chrgs_elemente) -> Optional[Decimal]:
    """Chrgs: v02 Liste Amt, v08 Rcrd/Amt bzw. TtlChrgsAndTaxAmt; ein Chrgs-Block ergibt genau einen Betrag."""
    summe, gefunden = Decimal('0'), False
    for chrgs in chrgs_elemente:
        gesamt = _betrag(_kind(chrgs, 'TtlChrgsAndTaxAmt'))
        if gesamt is not None:
            summe, gefunden = summe + gesamt, True
            continue
        rcrds = [_betrag(_kind(r, 'Amt')) for r in _kinder(chrgs, 'Rcrd')]
        rcrds = [b for b in rcrds if b is not None]
        if rcrds:
            summe, gefunden = summe + sum(rcrds, Decimal('0')), True
            continue
        for amt in _kinder(chrgs, 'Amt'):
            b = _betrag(amt)
            if b is not None:
                summe, gefunden = summe + b, True
    return summe if gefunden else None


# ---------------------------------------------------------------------------
# Relevanz + Transaktion
# ---------------------------------------------------------------------------

def _ist_r_transaktion(ntry, tx_el, bktxcd: str) -> bool:
    if _text(ntry, 'CdtDbtInd') != 'DBIT':
        return False
    if _text(ntry, 'RvslInd').lower() in ('true', '1'):
        return False                   # Storno einer Belastung = faktisch Gutschrift
    hat_rtrinf = tx_el is not None and _kind(tx_el, 'RtrInf') is not None
    return hat_rtrinf or tuple(bktxcd.split('/')) == RUECKLASTSCHRIFT_BKTXCD


def _baue_transaktion(ntry, tx_el, anzahl_tx: int, iban: str, bktxcd: str) -> Camt054Transaktion:
    ntry_amt = _kind(ntry, 'Amt')
    ntry_betrag = _betrag(ntry_amt)
    t = Camt054Transaktion(konto_iban=iban, bktxcd=bktxcd)
    t.ntry_ref = _text(ntry, 'NtryRef')
    t.ntry_acct_svcr_ref = _text(ntry, 'AcctSvcrRef')
    t.waehrung = (ntry_amt.get('Ccy') if ntry_amt is not None else '') or ''
    t.buchungsdatum = _datum(ntry, 'BookgDt')
    t.valutadatum = _datum(ntry, 'ValDt')

    tx_betrag, original = None, None
    if tx_el is not None:
        refs = _kind(tx_el, 'Refs')
        t.end_to_end_id = _text(refs, 'EndToEndId')
        t.mandats_id = _text(refs, 'MndtId')
        t.tx_acct_svcr_ref = _text(refs, 'AcctSvcrRef')
        t.tx_id = _text(refs, 'TxId')
        t.r_code = _erstes_text(tx_el, ('RtrInf', 'Rsn', 'Cd'), ('RtrInf', 'Rsn', 'Prtry'))
        t.r_zusatzinfo = ' '.join(
            (e.text or '').strip() for e in _kinder(_kind(tx_el, 'RtrInf'), 'AddtlInf') if (e.text or '').strip()
        )
        t.original_faelligkeit = _datum(tx_el, 'RltdDts', 'IntrBkSttlmDt')
        pty = _kind(tx_el, 'RltdPties')
        t.schuldner_name = _nachfahre_text(_kind(pty, 'Dbtr'), 'Nm')
        t.schuldner_iban = _text(pty, 'DbtrAcct', 'Id', 'IBAN')

        instd = _betrag(_kind(tx_el, 'AmtDtls', 'InstdAmt', 'Amt'))
        tx_amt = _betrag(_kind(tx_el, 'AmtDtls', 'TxAmt', 'Amt'))
        tx_direkt = _betrag(_kind(tx_el, 'Amt'))            # v08: TxDtls/Amt
        tx_betrag = tx_amt if tx_amt is not None else tx_direkt
        original = instd if instd is not None else tx_betrag
        t.gebuehr = _summe_gebuehren(_kinder(tx_el, 'Chrgs'))

    if original is None and anzahl_tx <= 1:
        original = ntry_betrag
    if t.gebuehr is None and anzahl_tx <= 1:
        t.gebuehr = _summe_gebuehren(_kinder(ntry, 'Chrgs'))
    t.betrag_original = original
    # gebuchter Betrag: bei genau einer TxDtls der Eintragsbetrag, sonst der Tx-Betrag
    t.betrag_buchung = ntry_betrag if anzahl_tx <= 1 else (tx_betrag if tx_betrag is not None else original)
    if not t.waehrung and tx_el is not None:
        for pfad in (('AmtDtls', 'InstdAmt', 'Amt'), ('AmtDtls', 'TxAmt', 'Amt'), ('Amt',)):
            amt = _kind(tx_el, *pfad)
            if amt is not None and amt.get('Ccy'):
                t.waehrung = amt.get('Ccy')
                break
    if t.betrag_original is None or t.betrag_buchung is None:
        raise Camt054ParseError('Betrag nicht bestimmbar.')
    t.rohdaten = _rohdaten(tx_el, ntry)
    return t


def _version(xml_text: str) -> str:
    treffer = _VERSION_RE.search(xml_text[:4096])
    return treffer.group(1) if treffer else ''


def parse_camt054(xml_bytes) -> Camt054Ergebnis:
    """Parst eine camt.054; liefert die relevanten R-Transaktionen.

    Nicht lesbare Einträge landen in ``ergebnis.fehler`` (Position, Meldung — keine Klarnamen),
    die Datei selbst als Ganzes unlesbar -> ``Camt054ParseError``.
    """
    # str wird von expat als UTF-8 gelesen (die XML-Encoding-Deklaration ist dann wirkungslos, gewollt:
    # die Aufrufer haben bereits dekodiert); bytes folgen der Deklaration.
    ist_text = isinstance(xml_bytes, str)
    kopf = xml_bytes[:4096] if ist_text else xml_bytes[:4096].decode('utf-8', errors='replace')
    gross = (xml_bytes if ist_text else xml_bytes.decode('utf-8', errors='replace')).upper()
    if '<!DOCTYPE' in gross or '<!ENTITY' in gross:
        raise Camt054ParseError('DOCTYPE/ENTITY ist in camt.054 nicht zulässig.')
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise Camt054ParseError(f'XML nicht lesbar: {exc}') from exc

    _entferne_namespaces(root)
    wurzel = root if root.tag == ROOT_TAG else _kind(root, ROOT_TAG)
    if wurzel is None:
        raise Camt054ParseError('Keine camt.054 (BkToCstmrDbtCdtNtfctn fehlt).')

    ergebnis = Camt054Ergebnis(version=_version(kopf))
    for ntfctn in _kinder(wurzel, 'Ntfctn'):
        iban = _text(ntfctn, 'Acct', 'Id', 'IBAN').replace(' ', '').upper()
        for ntry in _kinder(ntfctn, 'Ntry'):
            ergebnis.anzahl_ntry += 1
            position = ergebnis.anzahl_ntry
            bktxcd = _bktxcd(ntry)
            tx_liste = [tx for det in _kinder(ntry, 'NtryDtls') for tx in _kinder(det, 'TxDtls')]
            # Eintrag ohne TxDtls: eine Pseudo-Transaktion aus dem Eintrag selbst
            kandidaten = tx_liste or [None]
            relevant = False
            for tx_el in kandidaten:
                try:
                    if not _ist_r_transaktion(ntry, tx_el, bktxcd):
                        continue
                    relevant = True
                    ergebnis.transaktionen.append(
                        _baue_transaktion(ntry, tx_el, len(tx_liste), iban, bktxcd)
                    )
                except Camt054ParseError as exc:
                    ergebnis.fehler.append({'eintrag': position, 'meldung': str(exc)})
            if not relevant:
                ergebnis.uebersprungen += 1
    return ergebnis
