"""
Jahresausgleich der Vorsteuer-Aufteilung ZH/SEV (Stufe 5c-4, § 15 Abs. 4 UStG) — RECHNUNG, VORSCHAU, HASH, HINDERNISSE (5c-4a),
VERBUCHEN und STORNO (5c-4b). FINANZWIRKSAM.

Berechnung und Vorschau (``berechne_ausgleich``, ``vorschau``, ``aktiver_ausgleich``, Unveraenderlichkeit) sind rein lesend. Nur
``verbuche_ausgleich`` und ``storniere_ausgleich`` buchen — atomar, auf ausdrueckliche Nutzeraktion (REST: Stufe 5c-4c). Die Guards in
den Buchungspfaden (Freigabe, Skonto-Zahlung, Freigabe-Storno, Schluessel) rufen ``ust_voranmeldung_sperre_service`` bzw. den
Schluessel-Service; die Sperre generischer Storno/PUT/DELETE auf Ausgleichsbeine liegt in ``pruefe_buchung_nicht_vorsteuer_ausgleich``.

Aufbau (eine Funktion = eine Aufgabe):

* ``berechne_ausgleich``     Positionen, Buendel und Summen eines Jahres (``AusgleichBerechnung``) — rein rechnerisch.
* ``vorschau``               Berechnung + Hindernisse (H2-H12) + Hinweise + ``vorschau_hash`` (``AusgleichVorschau``).
* ``verbuche_ausgleich``     bucht den Ausgleich (Ausgleich + Positionen + je Buendel != 0 EINE Buchung 1576 <-> Aufwandskonto zum 31.12.).
* ``storniere_ausgleich``    Gegenbuchungen zum 31.12. (Soll/Haben vertauscht), Ausgleich 'storniert'; danach Neuverbuchung moeglich.
* ``aktiver_ausgleich``      der verbuchte Ausgleich zu (Objekt, Jahr) oder None.
* ``pruefe_ausgleich_unveraenderlich`` / ``pruefe_position_unveraenderlich`` / ``pruefe_*_update*`` / ``pruefe_nicht_loeschbar``
                             Unveraenderlichkeit (Aufruf aus Modell-``save``/QuerySet — expliziter Service-Aufruf, kein Signal).

Formel (je Bewegung m einer Position i; Bewegung = Freigabe (Phase 1) oder Skonto (Phase 2); Vorzeichen s = -1 bei Gutschrift
und bei Skonto, sonst +1):

    V(m, Q)     = die BUCHUNGSFUNKTION selbst: Freigabe ``positionen_der_rechnung(r, quote=Q)[i].vst``; Skonto
                  ``skonto_vorsteuer_anteilig(positionen_der_rechnung(r, quote=Q), anteile, Q)[i].vst`` mit
                  ``anteile = verteile_skonto(positionen, r.skonto_betrag)``
    vst_gebucht = s x Snapshot (Freigabe: ``split.vorsteuer_abziehbar`` bzw. ``r.vorsteuer_betrag``) bzw. bei Skonto s x V(m, Quote
                  der Rechnung) mit denselben Positionen wie die Zahlung (gegen das Hauptbuch abgestimmt, H8)
    vst_soll    = s x V(m, Q_end)
    differenz   = vst_soll - vst_gebucht

Soll und Ist laufen durch dieselbe Funktion: Q_end = Quote-Snapshot => Differenz exakt 0 (auch bei „Phantom-Cent“-Faellen, in denen
Rundung(Σ Basis x Q) von Σ Rundung(Basis x Q) abwiche); eine Aenderung der Rundungsregel gilt fuer beide Seiten. Stornierte Rechnungen
tragen nichts bei (Erwartung im Hauptbuch 0). Die Buendel (Aufwandskonto im Wirtschaftsjahr des Ausgleichsjahres x Steuersatz) summieren
die Differenzen: > 0 Soll 1576 / Haben Aufwand, < 0 Soll Aufwand / Haben 1576, 0 keine Buchung.

Zuordnung zu einem Ausgleichsjahr Y nach dem BEWEGUNGSDATUM: Freigabe, wenn das Jahr der OP-Buchung Y ist; Skonto, wenn das Jahr der
Zahlungsbuchung Y ist. Endquote Q_end: Quote-Jahr J (Jahr des Schluessels der Rechnung = Jahr der Freigabe) = Y -> Quote des aktiven
endgueltigen Schluessels (Objekt, Y); J < Y (Nachlaeufer: Skonto im Folgejahr) -> ``quote_endgueltig`` des aktiven Ausgleichs (Objekt, J).

Das Flag ``VORSTEUER_ANTEILIG_AKTIV`` beeinflusst die Berechnung nicht (der Ausgleich muss nach dem Abschalten moeglich bleiben).
Nullausgleich (alle Buendel-Differenzen 0): erzeugt KEINE Buchung (nur Ausgleich + Positionen, er schliesst das Jahr). Daher entfallen fuer
ihn H10 (Zeitraum per Voranmeldung verbucht) und der Teil von H5 „Wirtschaftsjahr abgeschlossen“; ein fehlendes Wirtschaftsjahr bleibt
Hindernis. Verbuchen, Storno und Neuverbuchung gehen bei verbuchter Q4-/Dezember-Voranmeldung und lassen sie unberuehrt. Die E5-Sperre
(``UStZeitraumGesperrt``) gilt unveraendert OHNE Ausnahme fuer jede tatsaechliche Buchung.
„Jahr abgelaufen“ (H2): ``jahr < heute.year``; ``heute`` kommt aus ``miet_sollstellung_service._heute`` (in Tests patchbar).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Optional

from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.buchhaltung.services import miet_sollstellung_service as ss_service

D = Decimal
_NULL = D('0.00')
_CENT = D('0.01')
_HUNDERT = D('100')

ALGO_VERSION = '5c-4/1'
KONTO_VORSTEUER = '1576'
BA_AUSGLEICH = '047'             # VST-BER (Vorsteuerberichtigung § 15 Abs. 4 UStG)
BA_STORNO = '098'                # STO
STEUER_KZ_VORSTEUER = 'vorsteuer'
BEWEGUNG_FREIGABE = 'freigabe'
BEWEGUNG_SKONTO = 'skonto'
GRENZE_QUOTE_ABWEICHUNG = D('5')      # Prozentpunkte: Endquote gegen Auto-Ist-Quote (Hinweis)
_MAX_NENNUNGEN = 5                    # Rechnungen/Konten, die ein Text namentlich nennt
JAHR_MIN, JAHR_MAX = 2000, 2100

# Felder, die nach der Anlage nie mehr geaendert werden (nur Status/Storno-Felder wechseln).
FELDER_AUSGLEICH_FEST = (
    'objekt', 'jahr', 'schluessel_endgueltig', 'quote_endgueltig', 'vorschau_hash', 'summe_vst_gebucht', 'summe_vst_soll',
    'summe_differenz', 'anzahl_rechnungen', 'ergebnis', 'belegnr', 'ersetzt', 'erstellt_von',
)
_NAMEN_AUSGLEICH_FEST = frozenset(FELDER_AUSGLEICH_FEST) | frozenset(
    f'{f}_id' for f in ('objekt', 'schluessel_endgueltig', 'ersetzt', 'erstellt_von')
)
_NAMEN_AUSGLEICH_STATUS = frozenset({'status', 'storniert_von', 'storniert_von_id', 'storniert_am', 'storno_grund'})

MSG_UNVERAENDERLICH = (
    'Ein verbuchter Vorsteuer-Jahresausgleich kann nicht geändert werden — nur über „stornieren“ (und anschließend neu verbuchen).'
)
MSG_POSITION_UNVERAENDERLICH = 'Die Positionen eines Vorsteuer-Jahresausgleichs sind unveränderlich (Nebenbuch).'
MSG_NICHT_LOESCHBAR = 'Vorsteuer-Jahresausgleiche und ihre Positionen werden nicht gelöscht — Korrektur nur über Storno.'


class VorsteuerAusgleichKonflikt(ValidationError):
    """Zustandskonflikt (Ausgleich bereits verbucht/storniert, veralteter Hash): REST 409."""


# ---------------------------------------------------------------------------
# Ergebnis-Objekte
# ---------------------------------------------------------------------------

def _s(wert) -> Optional[str]:
    return None if wert is None else str(wert)


@dataclass(frozen=True)
class AusgleichPosition:
    """Eine Bewegung (Freigabe/Skonto) einer Rechnungsposition: Nebenbuch-Zeile des Ausgleichs (alle Betraege mit Vorzeichen)."""
    rechnung_id: object
    rechnungsnummer: str
    split_id: Optional[int]
    position_index: int
    bewegung: str
    quote_jahr: int
    kontonummer: str                 # Aufwandskonto der Position
    konto_id: object                 # Aufwandskonto im Wirtschaftsjahr des Ausgleichsjahres (None = dort nicht angelegt)
    quell_konto_id: object           # Konto der Rechnungsposition (Ersatz fuer die Speicherung, wenn ``konto_id`` fehlt)
    ust_satz: Decimal
    basis_ust: Decimal               # USt-Betrag der Position bzw. USt-Anteil des Skontos (ohne Vorzeichen)
    quote_snapshot: Decimal
    quote_endgueltig: Decimal
    vst_gebucht: Decimal
    vst_soll: Decimal
    differenz: Decimal

    def als_dict(self) -> dict:
        return {
            'rechnung_id': str(self.rechnung_id), 'rechnungsnummer': self.rechnungsnummer,
            'split_id': self.split_id, 'position_index': self.position_index, 'bewegung': self.bewegung,
            'quote_jahr': self.quote_jahr, 'kontonummer': self.kontonummer, 'ust_satz': str(self.ust_satz),
            'basis_ust': str(self.basis_ust), 'quote_snapshot': str(self.quote_snapshot),
            'quote_endgueltig': str(self.quote_endgueltig), 'vst_gebucht': str(self.vst_gebucht),
            'vst_soll': str(self.vst_soll), 'differenz': str(self.differenz),
        }


@dataclass(frozen=True)
class AusgleichBuendel:
    """Summe der Differenzen je (Aufwandskonto x Steuersatz): eine Buchung 1576 <-> Aufwandskonto, wenn ``differenz`` != 0."""
    kontonummer: str
    ust_satz: Decimal
    konto_id: object                 # Aufwandskonto im Wirtschaftsjahr des Ausgleichsjahres (None = dort nicht angelegt)
    differenz: Decimal
    anzahl_positionen: int

    @property
    def richtung(self) -> Optional[str]:
        """'soll_1576' (Soll 1576 / Haben Aufwand), 'haben_1576' (Soll Aufwand / Haben 1576) oder None (keine Buchung)."""
        if self.differenz > 0:
            return 'soll_1576'
        if self.differenz < 0:
            return 'haben_1576'
        return None

    @property
    def betrag(self) -> Decimal:
        return abs(self.differenz)

    def als_dict(self) -> dict:
        return {
            'kontonummer': self.kontonummer, 'ust_satz': str(self.ust_satz), 'differenz': str(self.differenz),
            'richtung': self.richtung, 'betrag': str(self.betrag), 'anzahl_positionen': self.anzahl_positionen,
        }


@dataclass(frozen=True)
class AusgleichBerechnung:
    """Rein rechnerisches Ergebnis fuer (Objekt, Jahr) — ohne Bewertung (Hindernisse stehen in ``AusgleichVorschau``).

    ``endquote`` ist die Quote, mit der Bewegungen des Quote-Jahres = Ausgleichsjahr gerechnet wurden (aktiver endgueltiger Schluessel
    oder die uebergebene Simulationsquote; None, wenn keine vorliegt — dann fehlen deren Positionen). ``unvollstaendig`` nennt die
    Gruende, aus denen Bewegungen nicht berechnet werden konnten (H7 Nachlaeufer ohne Ausgleich, H11 inkonsistente Rechnung).
    """
    objekt_id: object
    jahr: int
    endquote: Optional[Decimal]
    endquote_simuliert: bool
    schluessel_id: object
    schluessel_quote: Optional[Decimal]
    positionen: tuple
    buendel: tuple
    summe_vst_gebucht: Decimal
    summe_vst_soll: Decimal
    summe_differenz: Decimal
    anzahl_rechnungen: int
    anzahl_bewegungen: int                  # alle gefundenen Bewegungen (auch nicht berechenbare) — Grundlage fuer H12
    vorjahr_ausgleiche: tuple               # ((jahr, ausgleich_id, quote_endgueltig), ...) der benutzten Nachlaeufer-Ausgleiche
    nachlaeufer_ohne_ausgleich: tuple       # ((quote_jahr, (rechnungsnummern...)), ...)  -> H7
    inkonsistent: tuple                     # Texte -> H11
    hauptbuch_abweichungen: tuple           # Texte -> H8
    hauptbuch_beine: tuple = field(default=(), repr=False)
    eingaben: dict = field(default_factory=dict, repr=False, compare=False)

    def als_dict(self) -> dict:
        return {
            'objekt_id': str(self.objekt_id), 'jahr': self.jahr, 'endquote': _s(self.endquote),
            'endquote_simuliert': self.endquote_simuliert, 'schluessel_id': _s(self.schluessel_id),
            'schluessel_quote': _s(self.schluessel_quote),
            'summe_vst_gebucht': str(self.summe_vst_gebucht), 'summe_vst_soll': str(self.summe_vst_soll),
            'summe_differenz': str(self.summe_differenz), 'anzahl_rechnungen': self.anzahl_rechnungen,
            'positionen': [p.als_dict() for p in self.positionen], 'buendel': [b.als_dict() for b in self.buendel],
            'vorjahr_ausgleiche': [
                {'jahr': j, 'ausgleich_id': str(a), 'quote_endgueltig': str(q)} for j, a, q in self.vorjahr_ausgleiche
            ],
        }


@dataclass(frozen=True)
class AusgleichVorschau:
    """Vorschau eines Jahresausgleichs: Berechnung, Hash, Hindernisse (leer = verbuchbar) und Hinweise (schreibt nichts)."""
    berechnung: AusgleichBerechnung
    vorschau_hash: str
    hindernisse: tuple
    hinweise: tuple
    hindernis_codes: tuple = ()            # parallel zu ``hindernisse`` ('H2'..'H12'); nicht Teil von ``als_dict``

    @property
    def verbuchbar(self) -> bool:
        return not self.hindernisse

    def als_dict(self) -> dict:
        """JSON-faehig (Decimal und IDs als Text) — auch der Snapshot ``VorsteuerAusgleich.ergebnis`` (Stufe 5c-4b)."""
        return {
            **self.berechnung.als_dict(), 'algo_version': ALGO_VERSION, 'vorschau_hash': self.vorschau_hash,
            'verbuchbar': self.verbuchbar, 'hindernisse': list(self.hindernisse), 'hinweise': list(self.hinweise),
        }


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------

def _heute() -> date:
    """Heutiges Datum ueber den Miet-Service (zentral fuer Tests verschiebbar)."""
    return ss_service._heute()


def _vz(vorzeichen: int, betrag: Decimal) -> Decimal:
    """``vorzeichen x betrag`` ohne „-0.00“ (Null bleibt +0.00)."""
    return (-betrag if vorzeichen < 0 else betrag) + _NULL


def _satz(satz) -> Optional[Decimal]:
    return None if satz is None else satz.quantize(_CENT)


def _name(rechnung) -> str:
    return rechnung.rechnungsnummer or str(rechnung.pk)


def _gekuerzt(eintraege) -> str:
    eintraege = list(eintraege)
    text = '; '.join(eintraege[:_MAX_NENNUNGEN])
    if len(eintraege) > _MAX_NENNUNGEN:
        text += f'; … (+{len(eintraege) - _MAX_NENNUNGEN} weitere)'
    return text


def _fehlertext(exc: ValidationError) -> str:
    return ' '.join(exc.messages)


def _pruefe_jahr(jahr) -> int:
    if isinstance(jahr, bool) or not isinstance(jahr, int):
        raise ValidationError('Das Jahr muss eine ganze Zahl sein.')
    if not JAHR_MIN <= jahr <= JAHR_MAX:
        raise ValidationError(f'Das Jahr muss zwischen {JAHR_MIN} und {JAHR_MAX} liegen.')
    return jahr


def _pruefe_objekt(objekt) -> None:
    from apps.rechnungen.services.vorsteuer_service import MSG_NUR_USTOBJEKT, vorsteuer_aktiv

    if not vorsteuer_aktiv(objekt):
        raise ValidationError(MSG_NUR_USTOBJEKT)


def _pruefe_endquote(endquote) -> Decimal:
    """Simulationsquote -> Decimal 0..100 mit hoechstens 2 Nachkommastellen, sonst ValidationError."""
    try:
        wert = D(str(endquote).strip().replace(',', '.'))
    except InvalidOperation:
        raise ValidationError(f'Ungültige Endquote „{endquote}“.')
    if isinstance(endquote, bool) or not wert.is_finite() or not _NULL <= wert <= _HUNDERT:
        raise ValidationError('Die Endquote muss zwischen 0,00 und 100,00 % liegen.')
    if wert != wert.quantize(_CENT, rounding=ROUND_DOWN):
        raise ValidationError('Die Endquote darf höchstens 2 Nachkommastellen haben.')
    return wert.quantize(_CENT)


def aktiver_ausgleich(objekt, jahr: int, sperren: bool = False):
    """Der verbuchte (aktive) ``VorsteuerAusgleich`` zu (Objekt, Jahr) oder None; ``sperren=True``: ``select_for_update``."""
    from apps.buchhaltung.models import VorsteuerAusgleich

    qs = VorsteuerAusgleich.objects.select_for_update() if sperren else VorsteuerAusgleich.objects
    return qs.filter(objekt=objekt, jahr=jahr, status='verbucht').first()


# ---------------------------------------------------------------------------
# Hauptbuch: 1576-Beine der anteiligen Rechnungen im Jahr (H8)
# ---------------------------------------------------------------------------

def _beine_1576(objekt, jahr: int) -> list:
    """1576-Beine der Eingangsrechnungen mit 'anteilig' (und ihrer Storno-Gegenbuchungen) im Jahr, OHNE Entwuerfe und Ausgleichsbeine.

    -> ``[dict(id, status, betrag, vorzeichen, satz, datum, rechnung_id)]``; Vorzeichen +1 = Soll 1576, -1 = Haben 1576 (wie Kz 66:
    Soll minus Haben). Eine Gegenbuchung ohne eigene Rechnung/Satz erbt sie vom Original (``storno_von``).
    """
    from apps.buchhaltung.models import Buchung

    qs = (
        Buchung.objects
        .filter(objekt=objekt, buchungsdatum__year=jahr, vorsteuer_ausgleich__isnull=True)
        .exclude(status='entwurf')
        .filter(Q(steuer_kz=STEUER_KZ_VORSTEUER) | Q(steuer_kz='', storno_von__steuer_kz=STEUER_KZ_VORSTEUER))
        .filter(Q(soll_konto__kontonummer=KONTO_VORSTEUER) | Q(haben_konto__kontonummer=KONTO_VORSTEUER))
        .filter(Q(eingangsrechnung__vorsteuer_kz='anteilig') | Q(storno_von__eingangsrechnung__vorsteuer_kz='anteilig'))
        .select_related('soll_konto', 'haben_konto', 'storno_von')
        .order_by('id')
    )
    beine = []
    for b in qs:
        soll = b.soll_konto is not None and b.soll_konto.kontonummer == KONTO_VORSTEUER
        haben = b.haben_konto is not None and b.haben_konto.kontonummer == KONTO_VORSTEUER
        if soll == haben:                   # beide oder keines: keine Vorsteuerbewegung (nicht erreichbar, defensiv)
            continue
        original = b.storno_von if b.storno_von_id is not None else None
        rechnung_id = b.eingangsrechnung_id or (original.eingangsrechnung_id if original is not None else None)
        satz = b.ust_satz if b.ust_satz is not None else (original.ust_satz if original is not None else None)
        beine.append({
            'id': b.id, 'status': b.status, 'betrag': b.betrag, 'vorzeichen': 1 if soll else -1,
            'satz': _satz(satz), 'datum': b.buchungsdatum, 'rechnung_id': rechnung_id,
        })
    return beine


# ---------------------------------------------------------------------------
# Bewegungen der Rechnungen
# ---------------------------------------------------------------------------

def _rechnungen(objekt, jahr: int, rechnung_ids_aus_beinen: set) -> list:
    """Alle Rechnungen mit 'anteilig' und OP-Buchung, die im Jahr eine Bewegung haben koennten (oder 1576-Beine im Jahr tragen).

    Dazu zaehlen Rechnungen mit genutztem Skonto OHNE Zahlungsbuchung (Dateninkonsistenz, H11). Stornierte Rechnungen sind enthalten
    (nur fuer den Hauptbuchabgleich; sie haben keine Bewegung)."""
    from apps.rechnungen.models import Rechnung

    qs = (
        Rechnung.objects.filter(objekt=objekt, vorsteuer_kz='anteilig', op_buchung__isnull=False)
        .filter(
            Q(op_buchung__buchungsdatum__year=jahr)
            | Q(skonto_genutzt=True, kreditor_op__zahlung_buchung__buchungsdatum__year=jahr)
            | Q(skonto_genutzt=True, kreditor_op__zahlung_buchung__isnull=True)
            | Q(pk__in=list(rechnung_ids_aus_beinen))
        )
        .select_related('op_buchung', 'kreditor_op__zahlung_buchung', 'vorsteuer_schluessel', 'aufwandskonto')
    )
    return sorted(qs, key=lambda r: str(r.pk))


def _zahlungsdatum(rechnung) -> Optional[date]:
    op = getattr(rechnung, 'kreditor_op', None)
    zahlung = op.zahlung_buchung if op is not None else None
    return zahlung.buchungsdatum if zahlung is not None else None


@dataclass
class _Zeile:
    index: int
    split_id: Optional[int]
    konto: object
    satz: Optional[Decimal]
    basis: Decimal
    gebucht: Decimal                         # ohne Vorzeichen s
    soll: Optional[Decimal]                  # ohne Vorzeichen s; None ohne Endquote


def _rechne_bewegung(rechnung, art: str, q_end: Optional[Decimal]) -> list:
    """Zeilen (je Position) einer Bewegung: gebuchte Vorsteuer (Ist) und — falls ``q_end`` — Soll mit der Buchungsfunktion.

    Wirft ``ValidationError`` bei Daten, die die Buchungsfunktionen ablehnen (fehlender Snapshot, Skonto nicht verteilbar)."""
    from apps.rechnungen.services.vorsteuer_service import (
        positionen_der_rechnung, skonto_vorsteuer_anteilig, verteile_skonto,
    )

    splits = list(rechnung.splits.order_by('position', 'id'))
    ist_pos = positionen_der_rechnung(rechnung)                                   # Snapshot (wie Phase 1 / Phase 2)
    if len(ist_pos) != max(len(splits), 1):
        raise ValidationError('Split-Positionen und Rechnungspositionen passen nicht zusammen.')
    if sum((p.vst for p in ist_pos), _NULL) != rechnung.vorsteuer_betrag:
        raise ValidationError(
            f'Die festgehaltene Vorsteuer der Positionen ({sum((p.vst for p in ist_pos), _NULL)}) passt nicht zum Vorsteuerbetrag '
            f'der Rechnung ({rechnung.vorsteuer_betrag}).'
        )
    soll_pos = positionen_der_rechnung(rechnung, quote=q_end) if q_end is not None else None

    if art == BEWEGUNG_FREIGABE:
        basis = [p.ust for p in ist_pos]
        gebucht = [p.vst for p in ist_pos]
        soll = [p.vst for p in soll_pos] if soll_pos is not None else None
    else:
        anteile = verteile_skonto(ist_pos, rechnung.skonto_betrag)
        basis = [a.ust for a in anteile]
        gebucht = [a.vst for a in skonto_vorsteuer_anteilig(ist_pos, anteile, rechnung.vorsteuer_quote)]
        soll = ([a.vst for a in skonto_vorsteuer_anteilig(soll_pos, anteile, q_end)] if soll_pos is not None else None)
    return [
        _Zeile(
            p.index, splits[p.index].pk if p.ist_split else None, p.aufwandskonto, _satz(p.satz), basis[i], gebucht[i],
            soll[i] if soll is not None else None,
        )
        for i, p in enumerate(ist_pos)
    ]


def _quote_jahr(rechnung) -> Optional[int]:
    """Jahr des Quote-Snapshots (Schluessel der Rechnung) oder None, wenn Quote/Schluessel fehlen."""
    if rechnung.vorsteuer_quote is None or rechnung.vorsteuer_schluessel_id is None:
        return None
    return rechnung.vorsteuer_schluessel.jahr


# ---------------------------------------------------------------------------
# Berechnung
# ---------------------------------------------------------------------------

class _Sammler:
    """Zwischenstand der Berechnung (intern)."""

    def __init__(self):
        self.zeilen: list = []                  # (rechnung, art, quote_jahr, s, _Zeile)
        self.erwartet: dict = {}                # (rechnung_id, satz) -> Σ s x gebucht (nur Rechnungen ohne Rechenfehler)
        self.rechnungen_mit_fehler: set = set()
        self.inkonsistent: list = []
        self.nachlaeufer_fehlt: dict = {}       # quote_jahr -> [Rechnungsnamen]
        self.anzahl_bewegungen = 0
        self.vorjahr: dict = {}                 # quote_jahr -> (ausgleich_id, quote)


def _bewegungen_im_jahr(rechnung, jahr: int) -> list:
    """Bewegungsarten der Rechnung im Jahr (nur nicht stornierte Rechnungen): Freigabe und/oder Skonto."""
    arten = []
    if rechnung.op_buchung.buchungsdatum.year == jahr:
        arten.append(BEWEGUNG_FREIGABE)
    if rechnung.skonto_genutzt and not rechnung.ist_gutschrift:
        zahlung = _zahlungsdatum(rechnung)
        if zahlung is not None and zahlung.year == jahr:
            arten.append(BEWEGUNG_SKONTO)
    return arten


def _pruefe_rechnung(rechnung, jahr: int) -> Optional[str]:
    """Fachliche Konsistenz einer Rechnung mit Bewegung im Jahr (H11) -> Fehlertext oder None."""
    quote_jahr = _quote_jahr(rechnung)
    if quote_jahr is None:
        return 'Quote oder Vorsteuerschlüssel der Rechnung fehlen'
    if quote_jahr != rechnung.op_buchung.buchungsdatum.year:
        return (f'Schlüsseljahr {quote_jahr} passt nicht zum Jahr der Freigabe-Buchung '
                f'({rechnung.op_buchung.buchungsdatum.year})')
    if rechnung.skonto_genutzt and not rechnung.ist_gutschrift and _zahlungsdatum(rechnung) is None:
        return 'Skonto ist als genutzt markiert, aber es gibt keine Zahlungsbuchung'
    if quote_jahr > jahr:
        return f'Quote-Jahr {quote_jahr} liegt nach dem Ausgleichsjahr {jahr} (Zahlung vor Freigabe)'
    return None


def _endquote_fuer(objekt, rechnung, quote_jahr: int, jahr: int, endquote: Optional[Decimal], sammler: _Sammler):
    """Endquote zum Quote-Jahr: = Ausgleichsjahr -> ``endquote``; Nachlaeufer (Quote-Jahr < Jahr) -> aktiver Ausgleich des Quote-Jahres."""
    if quote_jahr == jahr:
        return endquote
    if quote_jahr not in sammler.vorjahr:
        ausgleich = aktiver_ausgleich(objekt, quote_jahr)
        sammler.vorjahr[quote_jahr] = None if ausgleich is None else (ausgleich.pk, ausgleich.quote_endgueltig)
    eintrag = sammler.vorjahr[quote_jahr]
    if eintrag is None:
        sammler.nachlaeufer_fehlt.setdefault(quote_jahr, []).append(_name(rechnung))
        return None
    return eintrag[1]


def _sammle_bewegungen(objekt, jahr: int, rechnungen: list, endquote: Optional[Decimal]) -> _Sammler:
    sammler = _Sammler()
    for rechnung in rechnungen:
        if rechnung.status == 'storniert':
            continue                                                 # Erwartung 0, keine Bewegung
        arten = _bewegungen_im_jahr(rechnung, jahr)
        if not arten and not (rechnung.skonto_genutzt and not rechnung.ist_gutschrift and _zahlungsdatum(rechnung) is None):
            continue
        fehler = _pruefe_rechnung(rechnung, jahr)
        if fehler is not None:
            sammler.inkonsistent.append(f'Rechnung {_name(rechnung)}: {fehler}')
            sammler.rechnungen_mit_fehler.add(rechnung.pk)
            sammler.anzahl_bewegungen += max(len(arten), 1)
            continue
        quote_jahr = _quote_jahr(rechnung)
        for art in arten:
            sammler.anzahl_bewegungen += 1
            q_end = _endquote_fuer(objekt, rechnung, quote_jahr, jahr, endquote, sammler)
            try:
                zeilen = _rechne_bewegung(rechnung, art, q_end)
            except ValidationError as exc:
                sammler.inkonsistent.append(f'Rechnung {_name(rechnung)}: {_fehlertext(exc)}')
                sammler.rechnungen_mit_fehler.add(rechnung.pk)
                break
            s = -1 if (rechnung.ist_gutschrift or art == BEWEGUNG_SKONTO) else 1
            if any(z.satz is None for z in zeilen):
                sammler.inkonsistent.append(f'Rechnung {_name(rechnung)}: Steuersatz einer Position fehlt')
                sammler.rechnungen_mit_fehler.add(rechnung.pk)
                break
            if any(z.konto is None for z in zeilen):
                sammler.inkonsistent.append(f'Rechnung {_name(rechnung)}: Aufwandskonto einer Position fehlt')
                sammler.rechnungen_mit_fehler.add(rechnung.pk)
                break
            for z in zeilen:
                schluessel = (rechnung.pk, z.satz)
                sammler.erwartet[schluessel] = sammler.erwartet.get(schluessel, _NULL) + _vz(s, z.gebucht)
                if z.soll is not None:
                    sammler.zeilen.append((rechnung, art, quote_jahr, s, q_end, z))
    return sammler


def _baue_positionen(jahr: int, sammler: _Sammler, konten: dict) -> list:
    positionen = []
    for rechnung, art, quote_jahr, s, q_end, z in sammler.zeilen:
        if rechnung.pk in sammler.rechnungen_mit_fehler:             # nie halb gerechnete Rechnungen ausweisen
            continue
        gebucht, soll = _vz(s, z.gebucht), _vz(s, z.soll)
        konto = konten.get(z.konto.kontonummer)
        positionen.append(AusgleichPosition(
            rechnung_id=rechnung.pk, rechnungsnummer=_name(rechnung), split_id=z.split_id, position_index=z.index,
            bewegung=art, quote_jahr=quote_jahr, kontonummer=z.konto.kontonummer,
            konto_id=konto.pk if konto is not None else None, quell_konto_id=z.konto.pk, ust_satz=z.satz,
            basis_ust=z.basis, quote_snapshot=rechnung.vorsteuer_quote, quote_endgueltig=q_end,
            vst_gebucht=gebucht, vst_soll=soll, differenz=soll - gebucht,
        ))
    return positionen


def _baue_buendel(positionen: list) -> list:
    summen: dict = {}
    for p in positionen:
        eintrag = summen.setdefault((p.kontonummer, p.ust_satz), [_NULL, 0, p.konto_id])
        eintrag[0] += p.differenz
        eintrag[1] += 1
    return [
        AusgleichBuendel(nr, satz, konto_id, differenz + _NULL, anzahl)
        for (nr, satz), (differenz, anzahl, konto_id) in sorted(summen.items(), key=lambda x: (x[0][0], x[0][1]))
    ]


def _wirtschaftsjahr(objekt, jahr: int):
    from apps.objekte.models import Wirtschaftsjahr

    return Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=jahr).first()


def _konten_im_wj(wj, kontonummern) -> dict:
    """{kontonummer: Konto} STRIKT im Wirtschaftsjahr ``wj`` (nur auflösen — es wird nichts angelegt, nichts zurückgefallen)."""
    from apps.konten.models import Konto

    if wj is None:
        return {}
    return {k.kontonummer: k for k in Konto.objects.filter(wirtschaftsjahr=wj, kontonummer__in=list(kontonummern))}


def _hauptbuch_abweichungen(erwartet: dict, beine: list, namen: dict, ausgeschlossen: set) -> list:
    """H8: je (Rechnung, Satz) Σ der 1576-Beine (Soll +, Haben -) gegen Σ der gebuchten Vorsteuer des Nebenbuchs (stornierte: 0)."""
    ist: dict = {}
    for b in beine:
        schluessel = (b['rechnung_id'], b['satz'])
        ist[schluessel] = ist.get(schluessel, _NULL) + b['vorzeichen'] * b['betrag']
    texte = []
    for schluessel in sorted(set(ist) | set(erwartet), key=lambda k: (str(k[0]), k[1] if k[1] is not None else D(-1))):
        rechnung_id, satz = schluessel
        if rechnung_id in ausgeschlossen:
            continue
        hauptbuch, nebenbuch = ist.get(schluessel, _NULL), erwartet.get(schluessel, _NULL)
        if hauptbuch != nebenbuch:
            texte.append(
                f'Rechnung {namen.get(rechnung_id, rechnung_id)}, Satz {satz if satz is not None else "–"} %: '
                f'Hauptbuch {hauptbuch}, Nebenbuch {nebenbuch}'
            )
    return texte


def _eingaben_fuer_hash(rechnungen: list, beine: list) -> dict:
    """Alles, was die Berechnung beeinflusst und nicht schon in den Positionen steht (Rechnungen, Splits, 1576-Beine)."""
    zeilen = []
    for r in rechnungen:
        splits = [
            (s.pk, s.betrag, s.ust_betrag, s.ust_satz, s.aufwandskonto_id, s.vorsteuer_abziehbar)
            for s in r.splits.order_by('position', 'id')
        ]
        zahlung = _zahlungsdatum(r)
        zeilen.append({
            'id': r.pk, 'status': r.status, 'kz': r.vorsteuer_kz, 'ist_gutschrift': r.ist_gutschrift,
            'brutto': r.betrag_brutto, 'ust': r.ust_betrag, 'quote': r.vorsteuer_quote,
            'vorsteuer_betrag': r.vorsteuer_betrag, 'schluessel_id': r.vorsteuer_schluessel_id,
            'skonto_betrag': r.skonto_betrag, 'skonto_genutzt': r.skonto_genutzt, 'aufwandskonto_id': r.aufwandskonto_id,
            'op_datum': r.op_buchung.buchungsdatum if r.op_buchung_id else None, 'zahlung_datum': zahlung,
            'splits': splits,
        })
    return {
        'rechnungen': zeilen,
        'beine': [(b['id'], b['status'], b['betrag'], b['vorzeichen'], b['satz'], b['datum']) for b in beine],
    }


def berechne_ausgleich(objekt, jahr: int, endquote=None) -> AusgleichBerechnung:
    """Rechnerisches Ergebnis des Jahresausgleichs (rein lesend; siehe Modul-Docstring) -> ``AusgleichBerechnung``.

    ``endquote=None``: die Quote des aktiven endgueltigen Schluessels (Objekt, Jahr) — fehlt er, entfallen die Positionen des
    Ausgleichsjahres (H4). Eine uebergebene ``endquote`` (0..100) ersetzt sie NUR fuer diese Rechnung (Simulation: ``endquote_simuliert``);
    ``vorschau`` und das Verbuchen rechnen nie mit einer Simulationsquote. Nachlaeufer-Skonti (Quote-Jahr < Jahr) rechnen immer mit der
    ``quote_endgueltig`` des aktiven Ausgleichs ihres Quote-Jahres. Objekt nicht ZH/SEV mit Umsatzsteuer: ``ValidationError``.
    """
    from apps.buchhaltung.services.vorsteuer_schluessel_service import aktiver_schluessel

    jahr = _pruefe_jahr(jahr)
    _pruefe_objekt(objekt)
    simuliert = endquote is not None
    schluessel = aktiver_schluessel(objekt, jahr, 'endgueltig')
    if simuliert:
        q_end = _pruefe_endquote(endquote)
    else:
        q_end = schluessel.quote if schluessel is not None else None

    beine = _beine_1576(objekt, jahr)
    rechnungen = _rechnungen(objekt, jahr, {b['rechnung_id'] for b in beine if b['rechnung_id'] is not None})
    sammler = _sammle_bewegungen(objekt, jahr, rechnungen, q_end)

    konten = _konten_im_wj(_wirtschaftsjahr(objekt, jahr),
                           {z.konto.kontonummer for r, _a, _q, _s, _qe, z in sammler.zeilen if r.pk not in sammler.rechnungen_mit_fehler})
    positionen = _baue_positionen(jahr, sammler, konten)
    buendel = _baue_buendel(positionen)
    namen = {r.pk: _name(r) for r in rechnungen}
    abweichungen = _hauptbuch_abweichungen(sammler.erwartet, beine, namen, sammler.rechnungen_mit_fehler)

    gebucht = sum((p.vst_gebucht for p in positionen), _NULL)
    soll = sum((p.vst_soll for p in positionen), _NULL)
    return AusgleichBerechnung(
        objekt_id=objekt.pk, jahr=jahr, endquote=q_end, endquote_simuliert=simuliert,
        schluessel_id=schluessel.pk if schluessel is not None else None,
        schluessel_quote=schluessel.quote if schluessel is not None else None,
        positionen=tuple(positionen), buendel=tuple(buendel),
        summe_vst_gebucht=gebucht, summe_vst_soll=soll, summe_differenz=soll - gebucht,
        anzahl_rechnungen=len({p.rechnung_id for p in positionen}), anzahl_bewegungen=sammler.anzahl_bewegungen,
        vorjahr_ausgleiche=tuple(sorted((j, e[0], e[1]) for j, e in sammler.vorjahr.items() if e is not None)),
        nachlaeufer_ohne_ausgleich=tuple(sorted((j, tuple(n)) for j, n in sammler.nachlaeufer_fehlt.items())),
        inkonsistent=tuple(sammler.inkonsistent), hauptbuch_abweichungen=tuple(abweichungen),
        hauptbuch_beine=tuple(beine),
        eingaben=_eingaben_fuer_hash(rechnungen, beine),
    )


# ---------------------------------------------------------------------------
# Hash
# ---------------------------------------------------------------------------

def _berechne_hash(objekt, berechnung: AusgleichBerechnung) -> str:
    """SHA-256 ueber alles, was Ergebnis und Verbuchbarkeit bestimmt: Objekt, Jahr, Algorithmus-Version, Schluessel und Endquote,
    benutzte Vorjahres-Ausgleiche, die beteiligten Rechnungen samt Splits, die 1576-Beine des Hauptbuchs sowie alle Positionen und
    Buendel. Jede Aenderung daran (neue Zahlung, ersetzter Schluessel, Split, Buchungsstatus) aendert den Hash."""
    payload = {
        'objekt': objekt.pk, 'jahr': berechnung.jahr, 'algo': ALGO_VERSION,
        'schluessel': [berechnung.schluessel_id, berechnung.schluessel_quote],
        'endquote': berechnung.endquote, 'simuliert': berechnung.endquote_simuliert,
        'vorjahr_ausgleiche': list(berechnung.vorjahr_ausgleiche),
        'eingaben': berechnung.eingaben,
        'positionen': [p.als_dict() for p in berechnung.positionen],
        'buendel': [b.als_dict() for b in berechnung.buendel],
    }
    text = json.dumps(payload, cls=DjangoJSONEncoder, sort_keys=True)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


# ---------------------------------------------------------------------------
# Hindernisse (H2-H12) — liefern Texte, werfen nicht
# ---------------------------------------------------------------------------

def _h2_jahr_abgelaufen(jahr: int) -> Optional[str]:
    if jahr >= _heute().year:
        return (f'Das Jahr {jahr} ist noch nicht abgelaufen — der Jahresausgleich ist erst ab dem 01.01.{jahr + 1} möglich.')
    return None


def _h3_bereits_verbucht(objekt, jahr: int) -> Optional[str]:
    if aktiver_ausgleich(objekt, jahr) is not None:
        return f'Für {jahr} ist bereits ein Jahresausgleich verbucht — zuerst diesen stornieren.'
    return None


def _h4_kein_endschluessel(berechnung: AusgleichBerechnung) -> Optional[str]:
    if berechnung.schluessel_id is None and not berechnung.endquote_simuliert:
        return (f'Für {berechnung.jahr} ist kein endgültiger Vorsteuerschlüssel festgestellt — bitte zuerst den endgültigen '
                f'Schlüssel für {berechnung.jahr} feststellen.')
    return None


def _h5_wirtschaftsjahr(wj, jahr: int, wird_gebucht: bool = True) -> Optional[str]:
    """Ein fehlendes Wirtschaftsjahr ist immer ein Hindernis; ein ABGESCHLOSSENES nur, wenn tatsaechlich gebucht wird
    (``wird_gebucht``: mindestens ein Buendel mit Differenz != 0) — ein Nullausgleich erzeugt keine Buchung."""
    if wj is None:
        return f'Für das Objekt existiert kein Wirtschaftsjahr {jahr}.'
    if wird_gebucht and wj.status != 'offen':
        return f'Das Wirtschaftsjahr {jahr} ist abgeschlossen — in dieses Jahr kann nicht gebucht werden.'
    return None


def _h6_konten(wj, berechnung: AusgleichBerechnung) -> Optional[str]:
    """1576 und die Aufwandskonten der Buendel mit Differenz != 0 muessen im Wirtschaftsjahr existieren (alle fehlenden nennen)."""
    if wj is None:
        return None                                                  # H5 meldet das Wirtschaftsjahr
    buchend = [b for b in berechnung.buendel if b.differenz != 0]
    if not buchend:
        return None
    benoetigt = {KONTO_VORSTEUER} | {b.kontonummer for b in buchend}
    vorhanden = _konten_im_wj(wj, benoetigt)
    fehlend = sorted(benoetigt - set(vorhanden))
    if not fehlend:
        return None
    return (f'Im Wirtschaftsjahr {berechnung.jahr} fehlen die Konten {", ".join(fehlend)} — Berichtigungsbuchung nicht möglich. '
            'Bitte den Kontenrahmen ergänzen.')


def _h7_nachlaeufer(berechnung: AusgleichBerechnung) -> list:
    return [
        (f'Das Skonto von {_gekuerzt(namen)} gehört zur Quote {quote_jahr}, für {quote_jahr} ist aber kein Jahresausgleich '
         f'verbucht — zuerst den Jahresausgleich {quote_jahr} verbuchen.')
        for quote_jahr, namen in berechnung.nachlaeufer_ohne_ausgleich
    ]


def _h8_hauptbuch(berechnung: AusgleichBerechnung) -> Optional[str]:
    if not berechnung.hauptbuch_abweichungen:
        return None
    return (f'Hauptbuch und Nebenbuch der Vorsteuer (1576) stimmen für {berechnung.jahr} nicht überein '
            f'({len(berechnung.hauptbuch_abweichungen)} Abweichung(en)): {_gekuerzt(berechnung.hauptbuch_abweichungen)}. '
            'Bitte zuerst klären.')


def _h9_entwuerfe(objekt, jahr: int) -> Optional[str]:
    from apps.buchhaltung.models import Buchung

    n = (
        Buchung.objects.filter(objekt=objekt, buchungsdatum__year=jahr, status='entwurf')
        .filter(Q(steuer_kz=STEUER_KZ_VORSTEUER) | Q(soll_konto__kontonummer=KONTO_VORSTEUER)
                | Q(haben_konto__kontonummer=KONTO_VORSTEUER))
        .count()
    )
    if n:
        return (f'Im Jahr {jahr} gibt es {n} Buchungsentwurf/-entwürfe auf Konto {KONTO_VORSTEUER} bzw. mit Steuerschlüssel '
                f'„{STEUER_KZ_VORSTEUER}“ — bitte zuerst festschreiben oder löschen.')
    return None


def _h10_voranmeldung(objekt, jahr: int) -> Optional[str]:
    from apps.buchhaltung.services.ust_voranmeldung_sperre_service import aktive_voranmeldung

    va = aktive_voranmeldung(objekt.pk, date(jahr, 12, 31))
    if va is None:
        return None
    return (f'Zeitraum {va.zeitraum_von:%d.%m.%Y}–{va.zeitraum_bis:%d.%m.%Y} ist per Voranmeldung verbucht. '
            'Weg: Voranmeldung stornieren → Ausgleich verbuchen → Voranmeldung mit berichtigung=True neu verbuchen '
            '(Kz 10, falls übermittelt).')


def _h11_inkonsistent(berechnung: AusgleichBerechnung) -> Optional[str]:
    if not berechnung.inkonsistent:
        return None
    return (f'Rechnung(en) mit inkonsistenten Daten ({len(berechnung.inkonsistent)}): {_gekuerzt(berechnung.inkonsistent)}. '
            'Bitte die Rechnungen prüfen.')


def _h12_keine_rechnung(berechnung: AusgleichBerechnung) -> Optional[str]:
    if berechnung.anzahl_bewegungen == 0:
        return (f'Für {berechnung.jahr} gibt es keine Rechnungen mit „Vorsteuer anteilig“ (Freigabe oder Skonto-Zahlung im Jahr) '
                '— ein Ausgleich ist nicht nötig.')
    return None


def _wird_gebucht(berechnung: AusgleichBerechnung) -> bool:
    """True, wenn der Ausgleich mindestens eine Buchung erzeugt (ein Buendel mit Differenz != 0)."""
    return any(b.differenz != 0 for b in berechnung.buendel)


def _hindernisse_mit_code(objekt, berechnung: AusgleichBerechnung) -> list:
    """H2-H12 in fester Reihenfolge als ``[(Code, Text)]`` (Code 'H2'..'H12'; H3 ist hier nur ein Text, das Verbuchen wirft
    ``VorsteuerAusgleichKonflikt``).

    Ein Nullausgleich (kein Buendel != 0) erzeugt KEINE Buchung: dann entfallen H10 (Voranmeldung verbucht) und der Teil von H5
    „Wirtschaftsjahr abgeschlossen“ — es wird nichts in den Zeitraum gebucht, die Voranmeldung bleibt unberuehrt (E5 gilt weiter
    ohne Ausnahme fuer jede Buchung). Ein fehlendes Wirtschaftsjahr bleibt ein Hindernis."""
    jahr = berechnung.jahr
    wj = _wirtschaftsjahr(objekt, jahr)
    gebucht = _wird_gebucht(berechnung)
    paare = [
        ('H2', _h2_jahr_abgelaufen(jahr)), ('H3', _h3_bereits_verbucht(objekt, jahr)), ('H4', _h4_kein_endschluessel(berechnung)),
        ('H5', _h5_wirtschaftsjahr(wj, jahr, gebucht)), ('H6', _h6_konten(wj, berechnung)),
    ]
    paare += [('H7', t) for t in _h7_nachlaeufer(berechnung)]
    paare += [
        ('H8', _h8_hauptbuch(berechnung)), ('H9', _h9_entwuerfe(objekt, jahr)),
        ('H10', _h10_voranmeldung(objekt, jahr) if gebucht else None), ('H11', _h11_inkonsistent(berechnung)),
        ('H12', _h12_keine_rechnung(berechnung)),
    ]
    return [(code, text) for code, text in paare if text]


def _hindernisse(objekt, berechnung: AusgleichBerechnung) -> list:
    """Die Hindernistexte (siehe ``_hindernisse_mit_code``)."""
    return [text for _code, text in _hindernisse_mit_code(objekt, berechnung)]


# ---------------------------------------------------------------------------
# Hinweise (nicht sperrend)
# ---------------------------------------------------------------------------

def _hinweis_entwuerfe(objekt, jahr: int) -> Optional[str]:
    from apps.rechnungen.models import Rechnung

    n = (
        Rechnung.objects.filter(objekt=objekt, vorsteuer_kz='anteilig', op_buchung__isnull=True, rechnungsdatum__year=jahr)
        .exclude(status__in=('abgelehnt', 'storniert', 'duplikat', 'fehler', 'wkz_beleg'))
        .count()
    )
    if n:
        return (f'{n} noch nicht freigegebene Rechnung(en) mit „Vorsteuer anteilig“ und Rechnungsdatum in {jahr}: nach dem Ausgleich '
                f'ist ihre Freigabe nur noch mit Buchungsdatum ab dem 01.01.{jahr + 1} möglich.')
    return None


def _hinweis_endquote_grenzwert(berechnung: AusgleichBerechnung) -> Optional[str]:
    if berechnung.endquote == 0:
        return 'Endquote 0 %: die gesamte abgezogene Vorsteuer wird zurückgenommen (Aufwand statt Vorsteuer).'
    if berechnung.endquote == _HUNDERT:
        return 'Endquote 100 %: die gesamte Umsatzsteuer der Rechnungen ist abziehbar.'
    return None


def _hinweis_abweichung_auto_quote(objekt, berechnung: AusgleichBerechnung) -> Optional[str]:
    from apps.buchhaltung.services.vorsteuer_schluessel_service import MODUS_IST, berechne_flaechenquote

    if berechnung.endquote is None:
        return None
    auto = berechne_flaechenquote(objekt, berechnung.jahr, MODUS_IST)
    if auto.berechenbar and abs(auto.quote - berechnung.endquote) > GRENZE_QUOTE_ABWEICHUNG:
        return (f'Die Endquote {berechnung.endquote} % weicht um mehr als {GRENZE_QUOTE_ABWEICHUNG} Prozentpunkte von der '
                f'Flächenquote nach den Mietverträgen {auto.quote} % ab — Quote prüfen.')
    return None


def _hinweis_vorlaeufige_quote_gewechselt(berechnung: AusgleichBerechnung) -> Optional[str]:
    quoten = sorted({p.quote_snapshot for p in berechnung.positionen
                     if p.bewegung == BEWEGUNG_FREIGABE and p.quote_jahr == berechnung.jahr})
    if len(quoten) > 1:
        return (f'Die vorläufige Quote wurde {berechnung.jahr} gewechselt (Rechnungen mit '
                f'{", ".join(str(q) + " %" for q in quoten)}); der Ausgleich gleicht alle auf die Endquote aus.')
    return None


def _hinweise(objekt, berechnung: AusgleichBerechnung) -> list:
    texte = [
        _hinweis_entwuerfe(objekt, berechnung.jahr), _hinweis_endquote_grenzwert(berechnung),
        _hinweis_abweichung_auto_quote(objekt, berechnung), _hinweis_vorlaeufige_quote_gewechselt(berechnung),
    ]
    return [t for t in texte if t]


# ---------------------------------------------------------------------------
# Vorschau
# ---------------------------------------------------------------------------

def vorschau(objekt, jahr: int) -> AusgleichVorschau:
    """Vorschau des Jahresausgleichs (schreibt nichts): Berechnung, ``vorschau_hash``, Hindernisse H2-H12 und Hinweise.

    Objekt nicht ZH/SEV mit Umsatzsteuer und ungueltiges Jahr: ``ValidationError``. Alle fachlichen Hindernisse stehen in
    ``hindernisse`` (leer = verbuchbar); ein bereits verbuchter Ausgleich ist hier nur das Hindernis „bereits verbucht“ (der
    409-Typ ``VorsteuerAusgleichKonflikt`` kommt erst beim Verbuchen). Ein Nullausgleich (Rechnungen vorhanden, alle
    Differenzen 0) ist verbuchbar.
    """
    berechnung = berechne_ausgleich(objekt, jahr)
    hindernisse = _hindernisse_mit_code(objekt, berechnung)
    return AusgleichVorschau(
        berechnung=berechnung, vorschau_hash=_berechne_hash(objekt, berechnung),
        hindernisse=tuple(text for _code, text in hindernisse), hinweise=tuple(_hinweise(objekt, berechnung)),
        hindernis_codes=tuple(code for code, _text in hindernisse),
    )


# ---------------------------------------------------------------------------
# Verbuchen (Stufe 5c-4b) — FINANZWIRKSAM
# ---------------------------------------------------------------------------

MSG_VORSCHAU_VERALTET = (
    'Die Vorschau ist veraltet: Rechnungen, Zahlungen, Schlüssel oder Buchungen des Jahres haben sich geändert. Bitte die Vorschau '
    'neu laden und prüfen.'
)


@dataclass(frozen=True)
class _Plan:
    """Aufgeloeste Buchungsgrundlagen des Verbuchens (alles strikt im Wirtschaftsjahr des Ausgleichsjahres)."""
    wj: object
    ba: object
    konto_vorsteuer: object                  # None, wenn nichts gebucht wird (Nullausgleich)
    buchungen: tuple                         # ((AusgleichBuendel, Aufwandskonto), ...) nur Buendel != 0


def _sperre_objekt(objekt_id):
    """Dieselbe Objektzeilensperre wie Voranmeldung und Schluessel (FOR NO KEY UPDATE)."""
    from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import _sperre_objekt as sperre

    return sperre(objekt_id)


def _sperre_schluessel(objekt, jahr: int):
    """Endgueltigen UND vorlaeufigen Schluessel des Jahres mit ``select_for_update`` lesen -> der endgueltige (oder None).

    Der vorlaeufige Schluessel wird auch von jeder Freigabe 'anteilig' gesperrt: Verbuchen und Freigabe laufen so nacheinander."""
    from apps.buchhaltung.services.vorsteuer_schluessel_service import aktiver_schluessel

    endgueltig = aktiver_schluessel(objekt, jahr, 'endgueltig', sperren=True)
    aktiver_schluessel(objekt, jahr, 'vorlaeufig', sperren=True)
    return endgueltig


def _wirf_erstes_hindernis(objekt, vorschau_ergebnis: AusgleichVorschau) -> None:
    """Wirft das erste Hindernis: bereits verbucht (H3) als ``VorsteuerAusgleichKonflikt`` (409), alle anderen als ``ValidationError``."""
    for code, text in zip(vorschau_ergebnis.hindernis_codes, vorschau_ergebnis.hindernisse):
        if code == 'H3':
            raise VorsteuerAusgleichKonflikt(text)
        raise ValidationError(text)


def _buchungsart(nr: str):
    from apps.buchhaltung.models import Buchungsart

    ba = Buchungsart.objects.filter(nr=nr).first()
    if ba is None:
        raise ValidationError(f'Buchungsart {nr} fehlt (Datenmigration Stufe 5c-4 nicht gelaufen?).')
    return ba


def _plane_buchungen(objekt, berechnung: AusgleichBerechnung) -> _Plan:
    """Wirtschaftsjahr (offen), Buchungsart und Konten STRIKT im Wirtschaftsjahr aufloesen — BEVOR irgendetwas angelegt wird.

    Nullausgleich (kein Buendel != 0): keine Buchung, daher weder Buchungsart noch Konten noetig und ein abgeschlossenes Wirtschaftsjahr
    kein Hindernis (nur ein FEHLENDES)."""
    jahr = berechnung.jahr
    wj = _wirtschaftsjahr(objekt, jahr)
    buchend = [b for b in berechnung.buendel if b.differenz != 0]
    fehler = _h5_wirtschaftsjahr(wj, jahr, wird_gebucht=bool(buchend))        # Nullausgleich: ein abgeschlossenes WJ stoert nicht
    if fehler:
        raise ValidationError(fehler)
    if not buchend:
        return _Plan(wj, None, None, ())
    konten = {b.kontonummer: ss_service._konto_im_wj(wj, b.kontonummer, f'Aufwandskonto {b.kontonummer}') for b in buchend}
    konto_vorsteuer = ss_service._konto_im_wj(wj, KONTO_VORSTEUER, 'Vorsteuer')
    return _Plan(wj, _buchungsart(BA_AUSGLEICH), konto_vorsteuer, tuple((b, konten[b.kontonummer]) for b in buchend))


def _zuletzt_storniert(objekt, jahr: int):
    """Der zuletzt stornierte Ausgleich (Objekt, Jahr) — der Vorgaenger einer Neuverbuchung — oder None."""
    from apps.buchhaltung.models import VorsteuerAusgleich

    return (
        VorsteuerAusgleich.objects.filter(objekt=objekt, jahr=jahr, status='storniert')
        .order_by('-storniert_am', '-erstellt_am').first()
    )


def _lege_ausgleich_an(objekt, vorschau_ergebnis: AusgleichVorschau, schluessel, user):
    from apps.buchhaltung.models import VorsteuerAusgleich

    b = vorschau_ergebnis.berechnung
    return VorsteuerAusgleich.objects.create(
        objekt=objekt, jahr=b.jahr, schluessel_endgueltig=schluessel, quote_endgueltig=b.endquote, status='verbucht',
        vorschau_hash=vorschau_ergebnis.vorschau_hash, summe_vst_gebucht=b.summe_vst_gebucht, summe_vst_soll=b.summe_vst_soll,
        summe_differenz=b.summe_differenz, anzahl_rechnungen=b.anzahl_rechnungen, ergebnis=vorschau_ergebnis.als_dict(),
        belegnr=f'VSTA-{b.jahr}-{objekt.objektnummer}'[:46], ersetzt=_zuletzt_storniert(objekt, b.jahr), erstellt_von=user,
    )


def _lege_positionen_an(ausgleich, berechnung: AusgleichBerechnung) -> None:
    """Alle Positionen (auch Differenz 0) als Nebenbuch. Fehlt das Aufwandskonto im Ausgleichsjahr (nur bei Nullbuendel), steht das Konto
    der Rechnungsposition (``quell_konto_id``)."""
    from apps.buchhaltung.models import VorsteuerAusgleichPosition

    VorsteuerAusgleichPosition.objects.bulk_create([
        VorsteuerAusgleichPosition(
            ausgleich=ausgleich, rechnung_id=p.rechnung_id, split_id=p.split_id, position_index=p.position_index,
            bewegung=p.bewegung, quote_jahr=p.quote_jahr, aufwandskonto_id=p.konto_id or p.quell_konto_id, ust_satz=p.ust_satz,
            basis_ust=p.basis_ust, quote_snapshot=p.quote_snapshot, quote_endgueltig=p.quote_endgueltig,
            vst_gebucht=p.vst_gebucht, vst_soll=p.vst_soll, differenz=p.differenz,
        )
        for p in berechnung.positionen
    ])


def _buchungstext(berechnung: AusgleichBerechnung, buendel: AusgleichBuendel) -> str:
    return (f'Vorsteuerberichtigung § 15 Abs. 4 UStG {berechnung.jahr}: endgültige Quote {berechnung.endquote} % — '
            f'{buendel.kontonummer} / {buendel.ust_satz.normalize():f} %')


def _buche_buendel(ausgleich, berechnung: AusgleichBerechnung, plan: _Plan, user) -> list:
    """Je Buendel != 0 EINE Buchung: Differenz > 0 Soll 1576 / Haben Aufwand, < 0 Soll Aufwand / Haben 1576; Betrag |Σ|, 31.12.J,
    festgeschrieben. Die Buchungen tragen KEINE ``eingangsrechnung`` (Constraint: Rechnung und Ausgleich schliessen sich aus)."""
    from apps.buchhaltung.models import Buchung, VorsteuerAusgleich

    jahr = berechnung.jahr
    datum = date(jahr, 12, 31)
    lfd = VorsteuerAusgleich.objects.filter(objekt=ausgleich.objekt, jahr=jahr).count()          # inkl. stornierter und diesem
    belegnr = f'{ausgleich.belegnr}-{lfd:02d}'
    buchungen = []
    for buendel, konto in plan.buchungen:
        soll, haben = (plan.konto_vorsteuer, konto) if buendel.richtung == 'soll_1576' else (konto, plan.konto_vorsteuer)
        buchungen.append(Buchung.objects.create(
            objekt=ausgleich.objekt, buchungsart=plan.ba, betrag=buendel.betrag, soll_konto=soll, haben_konto=haben,
            buchungsdatum=datum, belegdatum=datum, belegnr=belegnr, beleg_referenz=str(ausgleich.pk),
            buchungstext=_buchungstext(berechnung, buendel), wirtschaftsjahr=plan.wj, wirtschaftsjahr_nr=plan.wj.jahr,
            status='festgeschrieben', erstellt_von=user, steuer_kz=STEUER_KZ_VORSTEUER, ust_satz=buendel.ust_satz,
            vorsteuer_ausgleich=ausgleich, eingangsrechnung=None,
        ))
    return buchungen


@transaction.atomic
def verbuche_ausgleich(objekt, jahr: int, vorschau_hash: str, user):
    """Verbucht den Jahresausgleich der anteiligen Vorsteuer von ``objekt`` fuer ``jahr`` (atomar, nur auf Nutzeraktion).

    Ablauf: (1) Objektzeile sperren (dieselbe Sperre wie Voranmeldung/Schluessel); (2) endgueltigen UND vorlaeufigen Schluessel des
    Jahres sperren (serialisiert gegen parallele Freigaben 'anteilig'); (3) frisch rechnen (``vorschau``), erstes Hindernis werfen
    (bereits verbucht -> ``VorsteuerAusgleichKonflikt``, sonst ``ValidationError``), Hash vergleichen (veraltet ->
    ``VorsteuerAusgleichKonflikt``); (4) Wirtschaftsjahr, Buchungsart und Konten strikt aufloesen — vor jeder Anlage; (5) Ausgleich,
    alle Positionen und je Buendel != 0 eine Buchung anlegen. Ein Nullausgleich legt Ausgleich und Positionen ohne Buchung an
    (er schliesst das Jahr). Die E5-Sperre in ``Buchung.save`` ist die zweite Sicherung (``UStZeitraumGesperrt`` rollt alles zurueck).
    Jeder Fehler hinterlaesst nichts. Rueckgabe: der ``VorsteuerAusgleich``.
    """
    jahr = _pruefe_jahr(jahr)
    objekt = _sperre_objekt(objekt.pk)
    schluessel = _sperre_schluessel(objekt, jahr)
    ergebnis = vorschau(objekt, jahr)                    # prueft WEG/ohne USt (ValidationError)
    _wirf_erstes_hindernis(objekt, ergebnis)
    if not vorschau_hash or vorschau_hash != ergebnis.vorschau_hash:
        raise VorsteuerAusgleichKonflikt(MSG_VORSCHAU_VERALTET)
    berechnung = ergebnis.berechnung
    if schluessel is None or schluessel.pk != berechnung.schluessel_id:            # unter der Sperre nicht erreichbar (defensiv)
        raise VorsteuerAusgleichKonflikt(MSG_VORSCHAU_VERALTET)

    plan = _plane_buchungen(objekt, berechnung)
    ausgleich = _lege_ausgleich_an(objekt, ergebnis, schluessel, user)
    _lege_positionen_an(ausgleich, berechnung)
    _buche_buendel(ausgleich, berechnung, plan, user)
    return ausgleich


# ---------------------------------------------------------------------------
# Storno (Stufe 5c-4b) — FINANZWIRKSAM
# ---------------------------------------------------------------------------

def _pruefe_grund(grund) -> str:
    grund = grund.strip() if isinstance(grund, str) else ''
    if not grund:
        raise ValidationError('Für das Storno ist eine Begründung erforderlich.')
    return grund


def _frischer_ausgleich(ausgleich):
    """Sperrt die Objektzeile und liest den Ausgleich unter Zeilensperre neu (Reihenfolge: Objekt, dann Ausgleich)."""
    from apps.buchhaltung.models import VorsteuerAusgleich

    _sperre_objekt(ausgleich.objekt_id)
    return VorsteuerAusgleich.objects.select_for_update(of=('self',)).select_related('objekt').get(pk=ausgleich.pk)


def _pruefe_keine_nachlaeufer(ausgleich) -> None:
    """Gesperrt, wenn ein aktiver Ausgleich eines SPAETEREN Jahres desselben Objekts Positionen mit ``quote_jahr`` = Jahr dieses
    Ausgleichs hat (Skonto-Nachlaeufer haengen an dessen Endquote): erst jenen stornieren."""
    from apps.buchhaltung.models import VorsteuerAusgleichPosition

    jahre = sorted(set(
        VorsteuerAusgleichPosition.objects.filter(
            ausgleich__objekt_id=ausgleich.objekt_id, ausgleich__status='verbucht', ausgleich__jahr__gt=ausgleich.jahr,
            quote_jahr=ausgleich.jahr,
        ).values_list('ausgleich__jahr', flat=True)
    ))
    if jahre:
        nennung = ', '.join(str(j) for j in jahre)
        raise ValidationError(
            f'Der Jahresausgleich {ausgleich.jahr} kann nicht storniert werden: Der Jahresausgleich {nennung} enthält Skonto-Nachläufer, '
            f'die auf der Endquote {ausgleich.jahr} beruhen. Zuerst den Jahresausgleich {nennung} stornieren.'
        )


def _pruefe_stornierbar_zum_31_12(ausgleich) -> None:
    """Gegenbuchungen liegen am 31.12.J: Wirtschaftsjahr offen, Zeitraum nicht per Voranmeldung verbucht (E5, lesbare Meldung)."""
    from apps.buchhaltung.services.ust_voranmeldung_sperre_service import UStZeitraumGesperrt, aktive_voranmeldung

    stichtag = date(ausgleich.jahr, 12, 31)
    fehler = _h5_wirtschaftsjahr(_wirtschaftsjahr(ausgleich.objekt, ausgleich.jahr), ausgleich.jahr)
    if fehler:
        raise ValidationError(fehler + ' Der Storno wird zum Originaldatum (31.12.) gebucht.')
    va = aktive_voranmeldung(ausgleich.objekt_id, stichtag)
    if va is not None:
        raise UStZeitraumGesperrt(
            f'Der Jahresausgleich {ausgleich.jahr} kann nicht storniert werden: Seine Berichtigungsbuchungen liegen am '
            f'{stichtag:%d.%m.%Y}, der Zeitraum {va.zeitraum_von:%d.%m.%Y}–{va.zeitraum_bis:%d.%m.%Y} ist per Umsatzsteuer-Voranmeldung '
            'abgeschlossen. Weg: Voranmeldung stornieren → Ausgleich stornieren (und ggf. neu verbuchen) → Voranmeldung mit '
            'berichtigung=True neu verbuchen.'
        )


def _lege_gegenbuchung_an(ausgleich, original, wj, ba, grund: str, user):
    from apps.buchhaltung.models import Buchung

    soll = ss_service._konto_im_wj(wj, original.haben_konto.kontonummer, original.haben_konto.kontoname)
    haben = ss_service._konto_im_wj(wj, original.soll_konto.kontonummer, original.soll_konto.kontoname)
    return Buchung.objects.create(
        objekt=ausgleich.objekt, buchungsart=ba, betrag=original.betrag, soll_konto=soll, haben_konto=haben,
        buchungsdatum=original.buchungsdatum, belegdatum=original.belegdatum, belegnr=original.belegnr,
        beleg_referenz=original.beleg_referenz, buchungstext=f'Storno: {original.buchungstext} — {grund[:120]}',
        wirtschaftsjahr=wj, wirtschaftsjahr_nr=wj.jahr, status='festgeschrieben', erstellt_von=user, storno_von=original,
        steuer_kz=original.steuer_kz, ust_satz=original.ust_satz, vorsteuer_ausgleich=ausgleich,
    )


def _storniere_buchungen(ausgleich, grund: str, user) -> list:
    """Gegenbuchungen zu ALLEN Originalbuchungen des Ausgleichs (Konten vorab strikt aufloesen), Originale -> 'storniert'."""
    from apps.buchhaltung.models import Buchung

    originale = list(
        Buchung.objects.filter(vorsteuer_ausgleich=ausgleich, storno_von__isnull=True)
        .select_related('soll_konto', 'haben_konto').order_by('erstellt_am', 'id')
    )
    if not originale:
        return []                                         # Nullausgleich: nichts zu buchen
    if any(o.status != 'festgeschrieben' for o in originale):
        raise ValidationError('Eine Berichtigungsbuchung des Jahresausgleichs ist nicht mehr festgeschrieben — Storno nicht möglich.')
    _pruefe_stornierbar_zum_31_12(ausgleich)
    wj = _wirtschaftsjahr(ausgleich.objekt, ausgleich.jahr)
    ba = _buchungsart(BA_STORNO)
    for o in originale:                                   # alle Konten pruefen, BEVOR etwas angelegt wird
        ss_service._konto_im_wj(wj, o.haben_konto.kontonummer, o.haben_konto.kontoname)
        ss_service._konto_im_wj(wj, o.soll_konto.kontonummer, o.soll_konto.kontoname)
    gegen = [_lege_gegenbuchung_an(ausgleich, o, wj, ba, grund, user) for o in originale]
    for o in originale:
        o.status = 'storniert'
        o.save(update_fields=['status'])
    return gegen


@transaction.atomic
def storniere_ausgleich(ausgleich, grund: str, user):
    """Storniert einen verbuchten Jahresausgleich: Gegenbuchungen zum 31.12.J (Soll/Haben vertauscht, gleicher Betrag, BA 098,
    ``storno_von`` und ``vorsteuer_ausgleich`` gesetzt, Steuerschluessel/-satz kopiert), Originale 'storniert', Ausgleich 'storniert'.

    ``grund`` ist Pflicht. Der Ausgleich wird unter Objekt- und Zeilensperre frisch gelesen; bereits storniert ->
    ``VorsteuerAusgleichKonflikt`` (409). Gesperrt (``ValidationError``), wenn ein aktiver Ausgleich eines spaeteren Jahres Skonto-Nachlaeufer
    mit Quote-Jahr = Jahr dieses Ausgleichs enthaelt, wenn das Wirtschaftsjahr abgeschlossen ist oder der 31.12. in einem per
    Voranmeldung verbuchten Zeitraum liegt (``UStZeitraumGesperrt``; bei einem Nullausgleich ohne Buchungen entfallen die beiden letzten
    Pruefungen). Die Positionen bleiben (Nebenbuch); danach ist eine Neuverbuchung moeglich (``ersetzt``). Rueckgabe: der Ausgleich.
    """
    grund = _pruefe_grund(grund)
    frisch = _frischer_ausgleich(ausgleich)
    if frisch.status != 'verbucht':
        raise VorsteuerAusgleichKonflikt('Der Jahresausgleich ist bereits storniert.')
    _pruefe_keine_nachlaeufer(frisch)
    _storniere_buchungen(frisch, grund, user)
    frisch.status = 'storniert'
    frisch.storniert_von = user
    frisch.storniert_am = timezone.now()
    frisch.storno_grund = grund
    frisch.save(update_fields=['status', 'storniert_von', 'storniert_am', 'storno_grund'])
    return frisch


# ---------------------------------------------------------------------------
# Unveraenderlichkeit (Aufruf aus Modell-save und QuerySet — expliziter Service-Aufruf, kein Signal)
# ---------------------------------------------------------------------------

def pruefe_ausgleich_unveraenderlich(ausgleich) -> None:
    """Wirft ``ValidationError``, wenn ein bereits gespeicherter Ausgleich inhaltlich geaendert wird.

    Erlaubt ist nur der Statuswechsel ``verbucht`` -> ``storniert`` samt Stornofeldern. Neuanlagen sind frei."""
    from apps.buchhaltung.models import VorsteuerAusgleich

    if ausgleich._state.adding:
        return
    alt = VorsteuerAusgleich.objects.filter(pk=ausgleich.pk).first()
    if alt is None:
        return
    for name in FELDER_AUSGLEICH_FEST:
        feld = ausgleich._meta.get_field(name)
        if feld.to_python(getattr(ausgleich, feld.attname)) != getattr(alt, feld.attname):
            raise ValidationError(MSG_UNVERAENDERLICH)
    if alt.status != 'verbucht' and (ausgleich.status != alt.status or ausgleich.storniert_am != alt.storniert_am
                                      or ausgleich.storno_grund != alt.storno_grund):
        raise ValidationError('Ein stornierter Ausgleich ändert sich nicht mehr.')


def pruefe_ausgleich_update_felder(werte: dict) -> None:
    """Sperrt ``QuerySet.update``/``bulk_update`` auf inhaltliche Felder; ``status`` nur auf ``storniert``."""
    for name, wert in werte.items():
        if name in _NAMEN_AUSGLEICH_FEST or name not in _NAMEN_AUSGLEICH_STATUS:
            raise ValidationError(MSG_UNVERAENDERLICH)
        if name == 'status' and wert not in ('storniert', None):
            raise ValidationError(MSG_UNVERAENDERLICH)


def pruefe_position_unveraenderlich(position) -> None:
    """Positionen sind nach der Anlage vollstaendig unveraenderlich (jedes ``save`` eines gespeicherten Datensatzes scheitert)."""
    if position._state.adding:
        return
    raise ValidationError(MSG_POSITION_UNVERAENDERLICH)


def pruefe_position_update() -> None:
    """``QuerySet.update``/``bulk_update`` auf Positionen ist immer gesperrt."""
    raise ValidationError(MSG_POSITION_UNVERAENDERLICH)


def pruefe_nicht_loeschbar() -> None:
    """Ausgleiche und Positionen werden nie geloescht (Nebenbuch/GoBD); Korrektur nur ueber Storno."""
    raise ValidationError(MSG_NICHT_LOESCHBAR)
