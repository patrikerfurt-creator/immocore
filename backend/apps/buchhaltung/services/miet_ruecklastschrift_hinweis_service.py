"""
Mieter-Rücklastschrift-Hinweise aus der camt.054 (Stufe 4f-1b) — Zuordnung, KEINE Buchung.

Dieser Service legt ausschließlich ``MietRuecklastschriftHinweis``-Zeilen an. Er ruft weder
``ruecklastschrift_miet_zahlung`` noch ``belaste_ruecklastschriftgebuehr`` noch
``erfasse_miet_zahlung`` / ``verbuche`` / ``fuehre_erkennung_aus`` auf, erzeugt keinen Kontoumsatz
und ändert weder Mietzahlung noch Sollstellung. Die Übernahme (Buchung) ist Stufe 4f-2.

Klassifikation je R-Transaktion über die EndToEndId (nicht je Datei):
  - Miete:   E2E == ``MietSollstellung.opos_nr`` (exakt, ohne '-')
  - WEG:     '{opos}-{suffix}' trifft eine ``HausgeldSollstellung``
  - sonst:   unbekannt
Nur Mieter-Treffer erzeugen einen Hinweis.

Zuordnung (nur Vorschlag + Begründung): Lauf-Positionen (``LastschriftLauf.quelle='miete'``) mit dieser E2E
-> ``zahlung_id``; Gegenprobe über die Zuordnungen der Sollstellung mit ``zahlung.quelle='lastschrift'``
(auch stornierte Zuordnungen). Eingrenzung in fester Reihenfolge, siehe ``ordne_zu``.

Datenschutz: keine Klarnamen und keine IBAN in Logger-Nachrichten.
"""
import hashlib
import logging
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import IntegrityError, transaction

logger = logging.getLogger(__name__)

KLASSE_MIETE = 'miete'
KLASSE_WEG = 'weg'
KLASSE_UNBEKANNT = 'unbekannt'

_CENT = Decimal('0.01')


@dataclass
class Zuordnung:
    """Vorschlag zu einer R-Transaktion (nichts davon wird gebucht)."""
    ergebnis: str
    begruendung: str
    sollstellung: object = None
    miet_zahlung: object = None
    kandidaten: list = field(default_factory=list)
    objekt: object = None


@dataclass
class HinweisZaehler:
    """Zähler eines Dateilaufs."""
    neu: int = 0
    duplikate: int = 0
    eindeutig: int = 0                 # Hinweise dieser Datei (neu + schon vorhanden) mit ergebnis 'eindeutig'
    nicht_mieter: int = 0              # R-Transaktionen auf WEG-/unbekannte E2E (kein Hinweis)
    fehler: list = field(default_factory=list)   # nicht lesbare Einträge (ohne Klarnamen)

    @property
    def mieter(self) -> int:
        return self.neu + self.duplikate


# ---------------------------------------------------------------------------
# Klassifikation
# ---------------------------------------------------------------------------

def klassifiziere_e2e(e2e: str) -> str:
    """'miete' | 'weg' | 'unbekannt' anhand der EndToEndId."""
    from apps.buchhaltung.models import HausgeldSollstellung, MietSollstellung

    e2e = (e2e or '').strip()
    if not e2e:
        return KLASSE_UNBEKANNT
    if MietSollstellung.objects.filter(opos_nr=e2e).exists():
        return KLASSE_MIETE
    if '-' in e2e and HausgeldSollstellung.objects.filter(opos_nr=e2e.rsplit('-', 1)[0]).exists():
        return KLASSE_WEG
    return KLASSE_UNBEKANNT


# ---------------------------------------------------------------------------
# Idempotenz-Schlüssel
# ---------------------------------------------------------------------------

def bilde_schluessel(t) -> str:
    """sha256 über IBAN, Eintrags-/Transaktionsreferenz, E2E, Originalbetrag, Buchungsdatum, R-Code."""
    teile = (
        t.konto_iban,
        t.ntry_acct_svcr_ref or t.ntry_ref,
        t.tx_acct_svcr_ref or t.tx_id,
        t.end_to_end_id,
        str(t.betrag_original.quantize(_CENT)),
        t.buchungsdatum.isoformat() if t.buchungsdatum else '',
        t.r_code,
    )
    return hashlib.sha256('|'.join(teile).encode('utf-8')).hexdigest()


# ---------------------------------------------------------------------------
# Kandidatensuche + Zuordnung
# ---------------------------------------------------------------------------

@dataclass
class _Kandidat:
    zahlung: object
    position: dict


def _zahlungs_ids(e2e: str, sollstellung) -> list:
    from apps.buchhaltung.models import LastschriftLauf, MietZahlung

    ids = set()
    laeufe = LastschriftLauf.objects.filter(quelle='miete', positionen__contains=[{'end_to_end_id': e2e}])
    for lauf in laeufe:
        for pos in lauf.positionen or []:
            if pos.get('end_to_end_id') == e2e and pos.get('zahlung_id'):
                ids.add(str(pos['zahlung_id']))
    if sollstellung is not None:   # Gegenprobe; auch stornierte Zuordnungen (die Rücklastschrift storniert sie)
        ids.update(
            str(pk) for pk in MietZahlung.objects.filter(
                quelle='lastschrift', zuordnungen__sollstellung=sollstellung,
            ).values_list('pk', flat=True).distinct()
        )
    return sorted(ids)


def _position_zu(zahlung) -> dict:
    lauf = zahlung.lastschrift_lauf
    if lauf is None:
        return {}
    return next((p for p in (lauf.positionen or []) if str(p.get('zahlung_id')) == str(zahlung.pk)), {})


def _finde_kandidaten(e2e: str, sollstellung) -> list:
    from apps.buchhaltung.models import MietZahlung

    ids = _zahlungs_ids(e2e, sollstellung)
    zahlungen = MietZahlung.objects.filter(pk__in=ids).select_related('lastschrift_lauf').order_by('zahlungsdatum', 'pk')
    return [_Kandidat(z, _position_zu(z)) for z in zahlungen]


def _einzugsdatum(c: _Kandidat):
    lauf = c.zahlung.lastschrift_lauf
    return lauf.faelligkeitsdatum if lauf is not None else c.zahlung.zahlungsdatum


def _grenze_ein(pool: list, t) -> list:
    """Schritte 2-5 (weich): ein Schritt wird nur angewendet, wenn er mindestens einen Kandidaten übrig lässt."""
    schritte = (
        lambda c: c.zahlung.betrag == t.betrag_original,
        lambda c: t.buchungsdatum is None or _einzugsdatum(c) <= t.buchungsdatum,
        lambda c: t.original_faelligkeit is None or _einzugsdatum(c) == t.original_faelligkeit,
        lambda c: not t.mandats_id or c.position.get('mandatsreferenz') == t.mandats_id,
    )
    for schritt in schritte:
        if len(pool) <= 1:
            break
        enger = [c for c in pool if schritt(c)]
        if enger:
            pool = enger
    return pool


def _kandidaten_json(kandidaten: list, in_frage: list) -> list:
    ids = {c.zahlung.pk for c in in_frage}
    return [
        {
            'zahlung_id': str(c.zahlung.pk), 'betrag': str(c.zahlung.betrag), 'status': c.zahlung.status,
            'zahlungsdatum': c.zahlung.zahlungsdatum.isoformat(),
            'einzugsdatum': _einzugsdatum(c).isoformat(),
            'lauf_id': str(c.zahlung.lastschrift_lauf_id) if c.zahlung.lastschrift_lauf_id else '',
            'in_frage': c.zahlung.pk in ids,
        }
        for c in kandidaten
    ]


def _objekt_zu(t, zahlung, sollstellung):
    from apps.objekte.models import Bankkonto

    if zahlung is not None:
        return zahlung.objekt
    if sollstellung is not None:
        return sollstellung.objekt
    bk = Bankkonto.objects.filter(iban__iexact=t.konto_iban).first() if t.konto_iban else None
    return bk.objekt if bk else None


def ordne_zu(t) -> Zuordnung:
    """Vorschlag zu einer R-Transaktion. Schreibt nichts.

    Eingrenzung in fester Reihenfolge: (1) Status aktiv; (2) ``zahlung.betrag == betrag_original``;
    (3) Einzugsdatum <= Buchungsdatum; (4) Einzugsdatum == Original-Fälligkeit (RltdDts), falls vorhanden;
    (5) MndtId == Mandatsreferenz der Lauf-Position. Schritte 2-5 nur, soweit sie nicht alle Kandidaten
    entfernen. ``miet_zahlung`` nur bei genau einem verbleibenden Kandidaten.
    """
    from apps.buchhaltung.models import MietSollstellung

    sollstellung = MietSollstellung.objects.filter(opos_nr=t.end_to_end_id).select_related('objekt').first()
    kandidaten = _finde_kandidaten(t.end_to_end_id, sollstellung)

    if not kandidaten:
        return Zuordnung(
            'keine_lastschrift', 'Zur EndToEndId wurde keine Lastschrift-Zahlung gefunden.',
            sollstellung=sollstellung, objekt=_objekt_zu(t, None, sollstellung),
        )

    aktiv = [c for c in kandidaten if c.zahlung.status == 'aktiv']
    if aktiv:
        mit_betrag = [c for c in aktiv if c.zahlung.betrag == t.betrag_original]
        if mit_betrag:
            pool = _grenze_ein(mit_betrag, t)
            ergebnis = 'eindeutig' if len(pool) == 1 else 'mehrdeutig'
            text = ('Genau eine aktive Lastschrift-Zahlung passt zu Betrag und Datum.' if len(pool) == 1
                    else f'{len(pool)} aktive Lastschrift-Zahlungen kommen in Frage; bitte manuell prüfen.')
        else:
            pool = _grenze_ein(aktiv, t)
            ergebnis = 'betrag_abweichend'
            text = ('Der zurückgegebene Betrag weicht vom Betrag der Lastschrift-Zahlung ab.' if len(pool) == 1
                    else 'Der zurückgegebene Betrag passt zu keiner aktiven Lastschrift-Zahlung.')
    else:
        zurueck = [c for c in kandidaten if c.zahlung.status == 'zurueckgegeben']
        ergebnis = 'bereits_zurueckgegeben' if zurueck else 'storniert'
        pool = _grenze_ein(zurueck or kandidaten, t)
        text = ('Die Lastschrift-Zahlung wurde bereits als Rücklastschrift gebucht.' if zurueck
                else 'Die Lastschrift-Zahlung ist storniert.')

    zahlung = pool[0].zahlung if len(pool) == 1 else None
    return Zuordnung(
        ergebnis, text, sollstellung=sollstellung, miet_zahlung=zahlung,
        kandidaten=_kandidaten_json(kandidaten, pool), objekt=_objekt_zu(t, zahlung, sollstellung),
    )


# ---------------------------------------------------------------------------
# Anlage der Hinweise
# ---------------------------------------------------------------------------

def _felder(import_log, t, schluessel: str, z: Zuordnung) -> dict:
    return dict(
        import_log=import_log, schluessel=schluessel, objekt=z.objekt,
        konto_iban=t.konto_iban[:34], e2e=t.end_to_end_id[:64], mandatsreferenz=t.mandats_id[:64],
        r_code=t.r_code[:35], r_zusatzinfo=t.r_zusatzinfo,
        betrag_original=t.betrag_original, betrag_buchung=t.betrag_buchung, gebuehr=t.gebuehr,
        waehrung=t.waehrung[:3], buchungsdatum=t.buchungsdatum, valutadatum=t.valutadatum,
        bktxcd=t.bktxcd[:80], rohdaten=t.rohdaten,
        ergebnis=z.ergebnis, begruendung=z.begruendung, sollstellung=z.sollstellung,
        miet_zahlung=z.miet_zahlung, kandidaten=z.kandidaten,
    )


def _wegen_doppelt(z: Zuordnung) -> Zuordnung:
    return Zuordnung(
        'doppelt', 'Zu dieser Lastschrift-Zahlung liegt bereits ein anderer Rücklastschrift-Hinweis vor.',
        sollstellung=z.sollstellung, miet_zahlung=None, kandidaten=z.kandidaten, objekt=z.objekt,
    )


def _hat_aktiven_hinweis(zahlung) -> bool:
    from apps.buchhaltung.models import MietRuecklastschriftHinweis

    return MietRuecklastschriftHinweis.objects.filter(miet_zahlung=zahlung).exclude(status='verworfen').exists()


def _lege_an(import_log, t, schluessel: str, z: Zuordnung):
    """Legt einen Hinweis im eigenen Savepoint an. Rückgabe: Hinweis oder None bei Idempotenz-Treffer (Race)."""
    from apps.buchhaltung.models import MietRuecklastschriftHinweis

    try:
        with transaction.atomic():
            return MietRuecklastschriftHinweis.objects.create(**_felder(import_log, t, schluessel, z))
    except IntegrityError:
        if MietRuecklastschriftHinweis.objects.filter(schluessel=schluessel).exists():
            return None
        if z.miet_zahlung is None:
            raise
        # fachlicher Zweitriegel (gleichzeitig angelegter Hinweis zur selben Zahlung)
        z2 = _wegen_doppelt(z)
        with transaction.atomic():
            return MietRuecklastschriftHinweis.objects.create(**_felder(import_log, t, schluessel, z2))


def lege_hinweis_an(import_log, t) -> tuple:
    """Hinweis zu einer Mieter-R-Transaktion: ``(hinweis, neu)``. Vorhandener Schlüssel -> ``(bestehender, False)``."""
    from apps.buchhaltung.models import MietRuecklastschriftHinweis

    schluessel = bilde_schluessel(t)
    vorhanden = MietRuecklastschriftHinweis.objects.filter(schluessel=schluessel).first()
    if vorhanden is not None:
        return vorhanden, False
    z = ordne_zu(t)
    if z.miet_zahlung is not None and _hat_aktiven_hinweis(z.miet_zahlung):
        z = _wegen_doppelt(z)
    hinweis = _lege_an(import_log, t, schluessel, z)
    if hinweis is None:
        return MietRuecklastschriftHinweis.objects.get(schluessel=schluessel), False
    return hinweis, True


def lege_hinweise_an(import_log, parser_ergebnis) -> HinweisZaehler:
    """Legt zu allen Mieter-R-Transaktionen des Parser-Ergebnisses je einen Hinweis an (idempotent).

    WEG-/unbekannte E2E erzeugen keinen Hinweis (nur Zähler ``nicht_mieter``). Bucht nichts.
    """
    zaehler = HinweisZaehler(fehler=list(parser_ergebnis.fehler))
    for t in parser_ergebnis.transaktionen:
        if klassifiziere_e2e(t.end_to_end_id) != KLASSE_MIETE:
            zaehler.nicht_mieter += 1
            continue
        hinweis, neu = lege_hinweis_an(import_log, t)
        if neu:
            zaehler.neu += 1
        else:
            zaehler.duplikate += 1
        if hinweis.ergebnis == 'eindeutig':
            zaehler.eindeutig += 1
    return zaehler
