"""Betriebskostenabrechnung Mieter (Phase 6b-1): Kostenermittlung aus den Buchungen (Kostenquelle 'buchungen') - reine Berechnung, keine Buchung.

``ermittle_kostenpositionen(objekt, von, bis)`` liefert je Kostenkonto eine Kostenposition mit BELEGWERTEN (netto, USt des Belegs, brutto).

Welche Buchungen zaehlen (Abflussprinzip, Entscheidung N2: Kosten nach Zahlungsdatum)
--------------------------------------------------------------------------------------
* Buchungen des Objekts mit ``buchungsdatum`` im Zeitraum (beide Tage inklusive), auf einem Aufwandskonto 50000-55999. Das Datum der Phase-2-
  Buchung einer Eingangsrechnung ist das Zahlungsdatum; Rechnungsdatum oder Leistungszeitraum zaehlen nicht (die Rechnung kennt keinen Leistungszeitraum).
* Entwuerfe zaehlen NICHT (nur ``festgeschrieben`` und stornierte Originale), sie werden als Warnung ausgewiesen.
* Storno saldiert sich ueber die Gegenbuchung (wie die USt-Voranmeldung): das stornierte Original und die Storno-Gegenbuchung zaehlen
  beide, je mit ihrem Buchungsdatum; im selben Zeitraum ergibt das 0, bei Storno im Folgejahr eine Gutschrift im Folgejahr.
* Betrag je Buchung mit Vorzeichen: Soll auf dem Kostenkonto = +, Haben = - (Gutschriften der Lieferanten, Storno).
* Die Berichtigungsbeine des Vorsteuer-Jahresausgleichs (5c-4: Buchungen mit ``vorsteuer_ausgleich``, Konto 1576 <-> Aufwandskonto) zaehlen
  NICHT: sie verschieben nur den nicht abziehbaren Vorsteueranteil zwischen 1576 und Aufwand, aendern aber die Beleghoehe nicht. Weil die
  Belegwerte aus der Rechnung kommen, waere eine Doppelzaehlung falsch. Der Ausschluss wird als Warnung ausgewiesen.
* Zuordnung: nur Konten mit am Stichtag ``von`` gueltiger Zuordnung und ``umlegen=True`` werden Kostenpositionen; alle anderen Konten
  (ohne Zuordnung, ``umlegen=False``) erscheinen als ``nicht_umgelegt`` (Warnung W3, Summe ausgewiesen).

Herleitung Netto/USt je Buchung (Belegwerte aus 5b/5c)
------------------------------------------------------
Was auf dem Aufwandskonto steht, haengt von ``Rechnung.vorsteuer_kz`` ab (``rechnung_zahlung_service``: ``buche_aufwand_aus_schwebe``,
``rechnung_bezahlen``, ``_bezahle_mit_vorsteuer``). Mit G = gebuchter Betrag (mit Vorzeichen) auf dem Konto K und den Beleg-Summen je Konto
B_K (brutto), U_K (USt), N_K = B_K - U_K (netto), V_K (abziehbare Vorsteuer, Snapshot der Freigabe) aus den Positionen der Rechnung
(``positionen_der_rechnung``: Splits bzw. die ganze Rechnung):

* ``''``/``'nicht'`` (kein Vorsteuerabzug): G ist BRUTTO (Zahlbetrag, bei Skonto brutto minus Skonto) -> netto = G x N_K / B_K, USt = G - netto,
  brutto = G. Die USt je Konto kommt aus den Splits bzw. ``Rechnung.ust_betrag``; fehlen diese, aus ``betrag_netto``/``betrag_brutto`` im
  Kopf; fehlt auch das, gilt netto = brutto = G (Warnung W1).
* ``'voll'``: G ist NETTO (die Vorsteuer liegt auf 1576, Skonto mindert den Nettobetrag) -> netto = G, USt = G x U_K / N_K, brutto = netto + USt.
* ``'anteilig'``: G = brutto - abziehbare Vorsteuer (Snapshot; der nicht abziehbare Anteil bleibt im Aufwand), also G = (B_K - V_K) x f
  -> f = G / (B_K - V_K), netto = N_K x f, USt = U_K x f, brutto = netto + USt. Der Jahresausgleich (5c-4) aendert V_K nachtraeglich, deshalb
  die Beine des Ausgleichs aussen vor bleiben (siehe oben) und die Belegwerte nur vom Zahlungsbuchungssatz ausgehen.
* ohne Rechnung (Journal, WKZ, E-Banking-Direktaufwand): netto = brutto = G, USt 0, Warnung W1 (bei Objekten mit steuerpflichtigen Vertraegen).

Die Rechnung zur Buchung: ``Buchung.eingangsrechnung`` (voll/anteilig), sonst ``Rechnung.aufwand_buchung`` (die erste Aufwandsbuchung), sonst bei Splits
ohne Vorsteuer die Schwesterbuchungen derselben Zahlung (gleiche ``belegnr``, ``beleg_referenz`` und Buchungsdatum, eindeutiger Treffer). Bei einer
Storno-Gegenbuchung gilt die Rechnung des stornierten Originals. Alles Rechnen mit ``Decimal``, Cent-Rundung HALF_UP.

Persistenz und Orchestrierung: ``bk_abrechnung_service``.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from django.core.exceptions import ValidationError
from django.db.models import Prefetch, Q

from apps.buchhaltung.models import Buchung
from apps.rechnungen.models import Rechnung, RechnungSplitPosition
from apps.rechnungen.services.vorsteuer_service import KZ_ANTEILIG, KZ_VOLL, positionen_der_rechnung

from .bk_stammdaten_service import _hindernis, _warnung, gueltige_zuordnungen

KOSTENKONTO_REGEX = r'^5[0-5][0-9]{3}$'      # Aufwandskonten 50000-55999
_CENT = Decimal('0.01')
D0 = Decimal('0.00')


def _runde(wert: Decimal) -> Decimal:
    return wert.quantize(_CENT, rounding=ROUND_HALF_UP)


@dataclass
class KostenErgebnis:
    """Ergebnis der Kostenermittlung (noch nicht gespeichert)."""
    positionen: list = field(default_factory=list)            # je Konto mit umlegen=True: dict (siehe ``_position``)
    kostenbasis_hash: str = ''                                # SHA-256 ueber Buchungsbeine, Belegwerte und Kontozuordnungen (``kostenbasis_hash``)
    nicht_umgelegt: list = field(default_factory=list)        # je Konto ohne Zuordnung/umlegen=False: {kontonummer, kontoname, grund, ...}
    summe_nicht_umgelegt_brutto: Decimal = D0
    ohne_beleg_ust: list = field(default_factory=list)        # Teile ohne USt-Angabe des Belegs (W1): {buchung_id, betrag, grund}
    hinweise: list = field(default_factory=list)              # fertige Warnungen (Entwuerfe, Jahresausgleich)

    @property
    def summe_kosten_brutto(self) -> Decimal:
        return sum((p['betrag_brutto'] for p in self.positionen), D0)


@dataclass(frozen=True)
class _Teil:
    buchung_id: object
    kontonummer: str
    kontoname: str
    gebucht: Decimal
    netto: Decimal
    ust: Decimal
    brutto: Decimal
    rechnung_id: Optional[object]
    kz_info: str
    grund: Optional[str]          # None | 'ohne_beleg' | 'beleg_ohne_ust' | 'konto_nicht_im_beleg'
    abweichung: tuple = ()        # Gruende, warum der gebuchte Aufwand vom Belegwert abweicht (siehe ``_abweichung``)


class _Beleg:
    """Beleg-Summen je Aufwandskonto einer Rechnung: ``je_konto[kontonummer] = (brutto, ust, vst)``; ``ust_bekannt`` = USt-Angabe vorhanden."""

    def __init__(self, je_konto: dict, ust_bekannt: bool):
        self.je_konto = je_konto
        self.ust_bekannt = ust_bekannt

    def enthaelt(self, kontonummer: str) -> bool:
        return kontonummer in self.je_konto

    def summen(self, kontonummer: str):
        """(brutto, ust, vst) des Kontos; kommt das Konto unter den Rechnungspositionen nicht vor, gilt das Verhaeltnis der GANZEN Rechnung
        (``_belegwerte`` kennzeichnet das mit dem Grund ``konto_nicht_im_beleg``)."""
        if kontonummer in self.je_konto:
            return self.je_konto[kontonummer]
        return tuple(sum((w[i] for w in self.je_konto.values()), D0) for i in range(3))


def _beleg_summen(rechnung) -> Optional[_Beleg]:
    """Beleg-Summen der Rechnung je Aufwandskonto; None, wenn sich keine verlaesslichen Werte bilden lassen."""
    try:
        positionen = positionen_der_rechnung(rechnung)
    except ValidationError:
        return None                                     # z. B. 'anteilig' ohne festgehaltenen Vorsteuer-Anteil
    je_konto: dict = {}
    for p in positionen:
        nr = p.aufwandskonto.kontonummer if p.aufwandskonto is not None else ''
        b, u, v = je_konto.get(nr, (D0, D0, D0))
        je_konto[nr] = (b + p.brutto, u + p.ust, v + p.vst)
    if rechnung.vorsteuer_kz in (KZ_VOLL, KZ_ANTEILIG):
        return _Beleg(je_konto, True)                   # USt je Position ist hier Pflicht (Freigabe prueft es)
    splits = list(rechnung.splits.all())
    ust_bekannt = all(s.ust_betrag is not None for s in splits) if splits else rechnung.ust_betrag is not None
    if ust_bekannt:
        return _Beleg(je_konto, True)
    brutto, netto = rechnung.betrag_brutto, rechnung.betrag_netto          # Kopf (OCR/Erfassung), z. B. Altbestand
    gesamt = sum((w[0] for w in je_konto.values()), D0)
    if brutto is None or netto is None or not brutto or not gesamt:
        return None
    ust_gesamt = max(abs(brutto) - abs(netto), D0)
    return _Beleg({nr: (b, _runde(ust_gesamt * b / gesamt), _runde(ust_gesamt * b / gesamt)) for nr, (b, _u, _v) in je_konto.items()}, True)


def _belegwerte(rechnung, beleg: Optional[_Beleg], kontonummer: str, gebucht: Decimal):
    """(netto, ust, brutto, grund) eines gebuchten Betrags auf ``kontonummer``; Herleitung siehe Moduldoku."""
    if rechnung is None:
        return gebucht, D0, gebucht, 'ohne_beleg'
    if beleg is None:
        return gebucht, D0, gebucht, 'beleg_ohne_ust'
    grund = None if beleg.enthaelt(kontonummer) else 'konto_nicht_im_beleg'
    brutto_k, ust_k, vst_k = beleg.summen(kontonummer)
    netto_k = brutto_k - ust_k
    kz = rechnung.vorsteuer_kz
    if kz == KZ_VOLL:
        ust = _runde(gebucht * ust_k / netto_k) if netto_k else D0
        return gebucht, ust, gebucht + ust, grund
    if kz == KZ_ANTEILIG:
        basis = brutto_k - vst_k
        if not basis:
            return gebucht, D0, gebucht, grund
        faktor = gebucht / basis
        netto, ust = _runde(netto_k * faktor), _runde(ust_k * faktor)
        return netto, ust, netto + ust, grund
    if not brutto_k:
        return gebucht, D0, gebucht, grund
    netto = _runde(gebucht * netto_k / brutto_k)
    return netto, gebucht - netto, gebucht, grund


ABWEICHUNG_TEXT = {
    'vorsteuer_voll': 'Vorsteuer voll abgezogen (Aufwand netto gebucht, Belegwert brutto)',
    'vorsteuer_anteilig': 'Vorsteuer anteilig abgezogen (nur der nicht abziehbare Teil steht im Aufwand)',
    'skonto_oder_teilzahlung': 'Skonto, Teilzahlung oder Gutschrift (der gebuchte Betrag weicht vom Rechnungsbetrag ab)',
    'konto_nicht_im_beleg': 'Das Konto kommt in den Rechnungspositionen nicht vor (Belegwerte nach dem Verhältnis der ganzen Rechnung)',
}


def _abweichung(rechnung, beleg: Optional[_Beleg], kontonummer: str, gebucht: Decimal, brutto: Decimal, grund: Optional[str]) -> tuple:
    """Warum der gebuchte Aufwand (``gebucht``) vom Belegbrutto abweicht: Vorsteuerabzug (voll/anteilig), Skonto/Teilzahlung/Gutschrift, Konto nicht
    im Beleg. Leer, wenn beides uebereinstimmt oder es keine Rechnung gibt."""
    if rechnung is None or beleg is None:
        return ()
    gruende = []
    kz = rechnung.vorsteuer_kz
    if brutto != gebucht and kz in (KZ_VOLL, KZ_ANTEILIG):
        gruende.append('vorsteuer_voll' if kz == KZ_VOLL else 'vorsteuer_anteilig')
    brutto_k, ust_k, vst_k = beleg.summen(kontonummer)
    basis = brutto_k - ust_k if kz == KZ_VOLL else (brutto_k - vst_k if kz == KZ_ANTEILIG else brutto_k)
    if basis and abs(gebucht) != abs(basis):
        gruende.append('skonto_oder_teilzahlung')
    if grund == 'konto_nicht_im_beleg':
        gruende.append('konto_nicht_im_beleg')
    return tuple(gruende)


class _RechnungsZuordnung:
    """Findet zu einer Buchung die Rechnung (eine Abfrage fuer alle Buchungen) und cacht die Beleg-Summen."""

    def __init__(self, objekt, buchungen):
        ursprung = [b.storno_von or b for b in buchungen]
        eingangs_ids = {b.eingangsrechnung_id for b in ursprung if b.eingangsrechnung_id}
        buchungs_ids = {b.pk for b in ursprung}
        belegnrn = {b.belegnr for b in ursprung if b.belegnr}
        rechnungen = (
            Rechnung.objects.filter(
                Q(pk__in=eingangs_ids) | Q(aufwand_buchung_id__in=buchungs_ids)
                | Q(objekt=objekt, aufwand_buchung__belegnr__in=belegnrn)
            ).select_related('aufwand_buchung', 'aufwandskonto')
            .prefetch_related(Prefetch('splits', queryset=RechnungSplitPosition.objects.select_related('aufwandskonto').order_by('position', 'id')))
        )
        self._je_id = {r.pk: r for r in rechnungen}
        self._je_aufwand_buchung = {r.aufwand_buchung_id: r for r in self._je_id.values() if r.aufwand_buchung_id}
        self._je_belegnr: dict = {}
        for r in self._je_id.values():
            if r.aufwand_buchung_id and r.aufwand_buchung.belegnr:
                self._je_belegnr.setdefault(r.aufwand_buchung.belegnr, []).append(r)
        self._beleg: dict = {}

    def rechnung(self, buchung, kontonummer: str):
        b = buchung.storno_von or buchung
        if b.eingangsrechnung_id:
            return self._je_id.get(b.eingangsrechnung_id)
        if b.pk in self._je_aufwand_buchung:
            return self._je_aufwand_buchung[b.pk]
        kandidaten = [r for r in self._je_belegnr.get(b.belegnr, []) if self._schwester(r, b, kontonummer)] if b.belegnr else []
        return kandidaten[0] if len(kandidaten) == 1 else None

    @staticmethod
    def _schwester(rechnung, buchung, kontonummer: str) -> bool:
        """Weitere Aufwandsbuchung (Split) derselben Zahlung: Datum, Beleg-Referenz und ein Split-Konto passen."""
        if rechnung.aufwand_buchung.buchungsdatum != buchung.buchungsdatum:
            return False
        if buchung.beleg_referenz != (rechnung.rechnungsnummer or str(rechnung.id)):
            return False
        return kontonummer in {s.aufwandskonto.kontonummer for s in rechnung.splits.all()}

    def beleg(self, rechnung) -> Optional[_Beleg]:
        if rechnung.pk not in self._beleg:
            self._beleg[rechnung.pk] = _beleg_summen(rechnung)
        return self._beleg[rechnung.pk]


def _kostenbeine(buchung):
    """Die Beine einer Buchung auf Kostenkonten: ``[(Kontonummer, Konto, Betrag mit Vorzeichen)]`` (Soll +, Haben -)."""
    import re
    muster = re.compile(KOSTENKONTO_REGEX)
    beine = []
    if buchung.soll_konto_id and muster.match(buchung.soll_konto.kontonummer):
        beine.append((buchung.soll_konto.kontonummer, buchung.soll_konto, buchung.betrag))
    if buchung.haben_konto_id and muster.match(buchung.haben_konto.kontonummer):
        beine.append((buchung.haben_konto.kontonummer, buchung.haben_konto, -buchung.betrag))
    return beine


def _kostenbuchungen(objekt, von: date, bis: date, status_filter):
    return (
        Buchung.objects.filter(objekt=objekt, buchungsdatum__gte=von, buchungsdatum__lte=bis)
        .filter(Q(soll_konto__kontonummer__regex=KOSTENKONTO_REGEX) | Q(haben_konto__kontonummer__regex=KOSTENKONTO_REGEX))
        .filter(status_filter)
        .select_related('soll_konto', 'haben_konto', 'storno_von')
        .order_by('buchungsdatum', 'erstellt_am', 'id')
    )


def _ist_ausgleichsbein(buchung) -> bool:
    """Bein des Vorsteuer-Jahresausgleichs: die Buchung selbst ODER - bei einer Storno-Gegenbuchung - das stornierte Original traegt den Ausgleich
    (``vorsteuer_ausgleich_service`` setzt ihn auch an der Gegenbuchung; die Pruefung am Original ist der doppelte Boden)."""
    return bool(buchung.vorsteuer_ausgleich_id or (buchung.storno_von is not None and buchung.storno_von.vorsteuer_ausgleich_id))


def _kz_info(rechnung) -> str:
    if rechnung is None:
        return 'ohne_beleg'
    return rechnung.vorsteuer_kz or 'keine'


def ermittle_kostenpositionen(objekt, von: date, bis: date) -> KostenErgebnis:
    """Kostenpositionen aus den Buchungen fuer ``von``..``bis`` (inklusive); nur lesend. Regeln und Herleitung: siehe Moduldoku."""
    if bis < von:
        raise ValueError('Das Ende des Zeitraums liegt vor dem Beginn.')
    zuordnungen = gueltige_zuordnungen(objekt, von)
    buchungen = list(_kostenbuchungen(objekt, von, bis, ~Q(status='entwurf')))
    zuordnung_zu = _RechnungsZuordnung(objekt, buchungen)
    ergebnis = KostenErgebnis()
    teile: list[_Teil] = []
    ausgleich_summe, ausgleich_anzahl = D0, 0
    for b in buchungen:
        ist_ausgleich = _ist_ausgleichsbein(b)
        for kontonummer, konto, gebucht in _kostenbeine(b):
            if ist_ausgleich:
                ausgleich_summe, ausgleich_anzahl = ausgleich_summe + gebucht, ausgleich_anzahl + 1
                continue
            rechnung = zuordnung_zu.rechnung(b, kontonummer)
            beleg = zuordnung_zu.beleg(rechnung) if rechnung else None
            netto, ust, brutto, grund = _belegwerte(rechnung, beleg, kontonummer, gebucht)
            teile.append(_Teil(b.pk, kontonummer, konto.kontoname, gebucht, netto, ust, brutto,
                               rechnung.pk if rechnung else None, _kz_info(rechnung), grund,
                               _abweichung(rechnung, beleg, kontonummer, gebucht, brutto, grund)))
    umgelegt, nicht_umgelegt = [], {}
    for t in teile:
        z = zuordnungen.get(t.kontonummer)
        if z is not None and z.umlegen:
            umgelegt.append(t)
        else:
            nicht_umgelegt.setdefault(t.kontonummer, []).append(t)
    ergebnis.positionen = [p for p in (_position(nr, [t for t in umgelegt if t.kontonummer == nr], zuordnungen[nr], von)
                                       for nr in sorted({t.kontonummer for t in umgelegt})) if p is not None]
    ergebnis.nicht_umgelegt = [_nicht_umgelegt(nr, ts, zuordnungen.get(nr)) for nr, ts in sorted(nicht_umgelegt.items())]
    ergebnis.nicht_umgelegt = [k for k in ergebnis.nicht_umgelegt if k['betrag_brutto'] or k['betrag_netto']]
    ergebnis.summe_nicht_umgelegt_brutto = sum((k['betrag_brutto'] for k in ergebnis.nicht_umgelegt), D0)
    ergebnis.ohne_beleg_ust = [
        {'buchung_id': t.buchung_id, 'betrag': t.gebucht, 'grund': t.grund} for t in umgelegt if t.grund in ('ohne_beleg', 'beleg_ohne_ust')
    ]
    ergebnis.kostenbasis_hash = kostenbasis_hash(umgelegt, zuordnungen)
    ergebnis.hinweise = (_hinweise(objekt, von, bis, ausgleich_anzahl, ausgleich_summe) + _hinweise_konto_nicht_im_beleg(umgelegt)
                         + _hinweise_abweichung(ergebnis.positionen))
    return ergebnis


def kostenbasis_hash(teile, zuordnungen: dict) -> str:
    """Stabiler SHA-256 ueber die Kostenbasis (Reihenfolge egal).

    Je einbezogenem Buchungsbein: Buchungs-ID, Betrag mit Vorzeichen, Konto, Rechnung und die daraus hergeleiteten Belegwerte (netto, USt, brutto);
    je Konto die am Stichtag gueltige Zuordnung (ID, Kostenart, Schluesselart, Verteilerschluessel, Umlegen). Aendert sich einer dieser Werte
    (z. B. Rechnung nachtraeglich korrigiert, Schluessel am Konto gewechselt), gilt die Kostenermittlung als veraltet."""
    zeilen = sorted(
        [str(t.buchung_id), format(t.gebucht, 'f'), t.kontonummer, str(t.rechnung_id or ''), format(t.netto, 'f'), format(t.ust, 'f'), format(t.brutto, 'f')]
        for t in teile
    )
    konten = sorted(
        [nr, str(z.pk), str(z.kostenart_id), z.schluessel_art, str(z.verteilerschluessel_id or ''), bool(z.umlegen)]
        for nr, z in ((nr, zuordnungen.get(nr)) for nr in {t.kontonummer for t in teile}) if z is not None
    )
    return hashlib.sha256(json.dumps({'teile': zeilen, 'konten': konten}, ensure_ascii=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def _position(kontonummer: str, teile: list, zuordnung, stichtag: date) -> Optional[dict]:
    netto, ust, brutto = (sum((getattr(t, f) for t in teile), D0) for f in ('netto', 'ust', 'brutto'))
    if not (netto or ust or brutto):
        return None                                       # Beine heben sich auf (z. B. Buchung und Storno im selben Zeitraum)
    infos = sorted({t.kz_info for t in teile})
    summe_gebucht = sum((t.gebucht for t in teile), D0)
    gruende = sorted({g for t in teile for g in t.abweichung})
    return {
        'kostenart': zuordnung.kostenart,
        'kontonummer': kontonummer,
        'bezeichnung': f'{kontonummer} {teile[0].kontoname}',
        'quelle': 'buchungen',
        'betrag_netto': netto,
        'ust_beleg': ust,
        'betrag_brutto': brutto,
        'vorsteuer_kz_info': infos[0] if len(infos) == 1 else 'gemischt',
        'schluessel': zuordnung.schluessel_art,
        'umlegen': True,
        'begruendung': '',
        'herkunft': {
            'zuordnung_id': str(zuordnung.pk),
            'stichtag': stichtag.isoformat(),
            # Aufwand laut Buchungen (Summe der gebuchten Betraege) neben den Belegwerten; die Abweichung erklaeren die Gruende
            'summe_gebucht': format(summe_gebucht, 'f'),
            'abweichung': {'betrag': format(brutto - summe_gebucht, 'f'), 'gruende': gruende},
            'buchungen': [
                {'buchung_id': str(t.buchung_id), 'gebucht': format(t.gebucht, 'f'), 'rechnung_id': str(t.rechnung_id) if t.rechnung_id else None,
                 'netto': format(t.netto, 'f'), 'ust': format(t.ust, 'f'), 'brutto': format(t.brutto, 'f'),
                 'beleg_ust_unbekannt': t.grund in ('ohne_beleg', 'beleg_ohne_ust'), 'grund': t.grund, 'abweichung': list(t.abweichung)}
                for t in teile
            ],
        },
    }


def _nicht_umgelegt(kontonummer: str, teile: list, zuordnung) -> dict:
    return {
        'kontonummer': kontonummer,
        'kontoname': teile[0].kontoname,
        'grund': 'umlegen_aus' if zuordnung is not None else 'keine_zuordnung',
        'betrag_netto': sum((t.netto for t in teile), D0),
        'betrag_ust': sum((t.ust for t in teile), D0),
        'betrag_brutto': sum((t.brutto for t in teile), D0),
    }


def _euro(betrag) -> str:
    return f'{betrag:,.2f} €'.replace(',', 'X').replace('.', ',').replace('X', '.')


def _hinweise_konto_nicht_im_beleg(umgelegt: list) -> list[dict]:
    """Warnung je Konto: Die Buchung gehoert zu einer Rechnung, deren Positionen das Konto nicht nennen (Fallback: Verhaeltnis der ganzen Rechnung)."""
    hinweise = []
    for nr in sorted({t.kontonummer for t in umgelegt if t.grund == 'konto_nicht_im_beleg'}):
        buchungen = [str(t.buchung_id) for t in umgelegt if t.kontonummer == nr and t.grund == 'konto_nicht_im_beleg']
        hinweise.append(_warnung(
            'konto_nicht_im_beleg',
            f'Konto {nr}: {len(buchungen)} Buchung(en) gehören zu einer Rechnung, deren Positionen dieses Konto nicht enthalten. Die Belegwerte (netto/USt) '
            'wurden nach dem Verhältnis der ganzen Rechnung hergeleitet; bitte prüfen.', nr, buchungen=buchungen[:50],
        ))
    return hinweise


def _hinweise_abweichung(positionen: list) -> list[dict]:
    """Info je Konto: Der Aufwand laut Buchungen weicht von den Belegwerten (brutto) ab - mit Grund (Vorsteuerabzug, Skonto, ...)."""
    hinweise = []
    for p in positionen:
        ab = p['herkunft']['abweichung']
        if Decimal(ab['betrag']) == 0 and not ab['gruende']:
            continue
        gruende = '; '.join(ABWEICHUNG_TEXT[g] for g in ab['gruende']) or 'keine Angabe'
        hinweise.append(_hindernis(
            'abweichung_aufwand_beleg',
            f'Konto {p["kontonummer"]}: gebucht {_euro(Decimal(p["herkunft"]["summe_gebucht"]))}, Belegwert brutto {_euro(p["betrag_brutto"])} '
            f'(Abweichung {_euro(Decimal(ab["betrag"]))}). Grund: {gruende}.', p['kontonummer'], art='info',
            summe_gebucht=p['herkunft']['summe_gebucht'], betrag_brutto=p['betrag_brutto'], abweichung=ab['betrag'], gruende=ab['gruende'],
        ))
    return hinweise


def _hinweise(objekt, von: date, bis: date, ausgleich_anzahl: int, ausgleich_summe: Decimal) -> list[dict]:
    hinweise = []
    entwuerfe = list(_kostenbuchungen(objekt, von, bis, Q(status='entwurf')))
    if entwuerfe:
        summe = sum((bein[2] for b in entwuerfe for bein in _kostenbeine(b)), D0)
        hinweise.append(_warnung(
            'entwurf_buchungen_ignoriert',
            f'Im Zeitraum gibt es {len(entwuerfe)} Kostenbuchung(en) im Entwurf (Saldo {_euro(summe)}). Entwürfe zählen nicht; '
            'bitte festschreiben und die Kosten danach neu ermitteln.', anzahl=len(entwuerfe), summe=summe,
        ))
    if ausgleich_anzahl:
        hinweise.append(_warnung(
            'vorsteuer_ausgleich_ausgeschlossen',
            f'{ausgleich_anzahl} Buchung(en) des Vorsteuer-Jahresausgleichs (Saldo {_euro(ausgleich_summe)}) auf Kostenkonten bleiben außen vor: '
            'Sie verschieben nur nicht abziehbare Vorsteuer und ändern die Belegbeträge nicht.', anzahl=ausgleich_anzahl, summe=ausgleich_summe,
        ))
    return hinweise
