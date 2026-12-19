"""
Saldovortrag Mieter (Stufen 4f-4a und 4f-5a): Altbestand offener Mietforderungen je Vertrag.

Ein Saldovortrag ist eine ``MietSollstellung(typ='saldovortrag')`` mit hoechstens zwei Positionen
(015 Miete, 016 Nebenkostenvorauszahlung) und ohne Mietlauf. Er bildet den vom Altsystem uebernommenen
Rueckstand zum Stichtag (Monatserster) im Nebenbuch ab; die Tilgung laeuft ueber den normalen
Zahlungs-Service (Stufe ``hauptforderung``, aelteste zuerst).

Steuerfreie Vertraege (4f-4a): OHNE Umsatzsteuer. Steuerpflichtige Vertraege (4f-5a, USt-Option) nur hinter dem
Schalter ``settings.MIET_SALDOVORTRAG_UST_AKTIV`` (Standard AUS): die Betraege sind BRUTTO, die USt wird mit
einem Satz je Vortrag herausgerechnet (``ust = round(brutto * satz / (100 + satz))``, ROUND_HALF_UP) und nur
aufgeteilt gespeichert; der Vortrag ist KEIN neuer Umsatz (Altleistung). Behandlung nach Objektmethode
(``vortrag_ust_behandlung``, Pflichtbestaetigung des Anwenders, das System kann das Altsystem nicht pruefen):

* ``bei_zahlung`` (Ist-Objekt): die USt entsteht erst bei der Zahlung (Zahlungs-Service, Schluessel ``ust_pflichtig``
  mit dem Satz der Position, Erloes netto + 1776 im Zahlungsmonat).
* ``bereits_versteuert`` (Soll-Objekt): die USt wurde im Altsystem schon angemeldet; 1776 und Kennzahlen werden
  NICHT beruehrt, die Zahlung gleicht nur den Posten aus.

Buchung nach ``buchungsmethode_des_objekts`` (Entscheidung D1):

* ``ist``  -> keine Hauptbuchbuchung; der Erloes (41500/41600, ``ust_frei_4_12``) entsteht erst bei der Zahlung
              im Zahlungs-Service (wie bei einer steuerfreien Miete).
* ``soll`` -> je Position eine Buchung "Personenkonto an 90080" (BA 99, ``steuer_kz=''``: der Altbestand ist
              kein Umsatz des laufenden Jahres und darf nicht in die Umsatzsteuer-Voranmeldung); die Zahlung
              bucht dann nur den Kopf (Bank an Personenkonto).

Der WEG-Saldovortrag (``saldovortrag_service.buche_saldovortrag``) ist unabhaengig und bleibt unveraendert.

Aufbau (eine Funktion = eine Aufgabe):

* ``plane_miet_saldovortrag``     alle Pruefungen + Kontenaufloesung, nur lesend (Vorschau).
* ``lege_miet_saldovortrag_an``   schreibt Kopf, Positionen und (Soll) die Buchungen, atomar.
* ``abstimmung_miet_saldovortraege`` Kontrollsummen je Objekt (Anzahl, Miete/NK/gesamt, Soll: 90080).

Nicht gemahnt, nicht verzinst, nicht per SEPA eingezogen (Entscheidungen D4/D5). Korrektur = Storno
(``storniere_miet_sollstellung``) + Neuanlage.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import NamedTuple, Optional

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services.miet_sollstellung_service import (
    BA_MIETE, BA_NKVZ, BA_STORNO, TYP_MIETE, TYP_SALDOVORTRAG,
)

BA_SALDOVORTRAG = '99'                 # wie der WEG-Saldovortrag (Migration 0050)
KONTO_SALDENVORTRAG = '90080'          # Saldenvortraege Debitoren
BEHANDLUNG_BEI_ZAHLUNG = 'bei_zahlung'                  # Ist-Objekt: USt entsteht bei Zahlung
BEHANDLUNG_BEREITS_VERSTEUERT = 'bereits_versteuert'    # Soll-Objekt: USt im Altsystem schon angemeldet
MELDUNG_NICHT_FREIGEGEBEN = (
    'Saldovortrag für steuerpflichtige Verträge ist noch nicht freigegeben (Steuerberater-Abstimmung).'
)
MELDUNG_STEUERFREI_OHNE_UST = 'Steuerfreier Vertrag: keine USt-Angaben (Steuersatz/USt) zulässig.'
BESTAETIGUNG_TEXT = {
    BEHANDLUNG_BEI_ZAHLUNG: (
        'Ich bestätige: Die Umsatzsteuer auf diesen Altbestand wurde bisher NICHT angemeldet (Ist-Versteuerung); '
        'sie wird bei Zahlung im Zahlungsmonat gemeldet.'
    ),
    BEHANDLUNG_BEREITS_VERSTEUERT: (
        'Ich bestätige: Die Umsatzsteuer auf diesen Altbestand wurde bereits angemeldet (Soll-Versteuerung); '
        'es wird keine Umsatzsteuer gebucht.'
    ),
}
TOLERANZ_UST_OVERRIDE = Decimal('0.10')    # |USt-Angabe - Rechenwert| je Position (Rundungsdifferenzen: wenige Cent)
_HUNDERT = Decimal('100')
_HOECHSTBETRAG = Decimal('10000000000')    # numeric(12,2)
_REFERENZ_MAX = 60
_CENT = Decimal('0.01')
_NULL = Decimal('0.00')


class SaldovortragBereitsVorhanden(ValidationError):
    """Fuer den Vertrag existiert bereits ein aktiver Saldovortrag (hoechstens einer je Vertrag)."""

    def __init__(self, sollstellung):
        self.sollstellung = sollstellung
        super().__init__(
            f'Für diesen Vertrag existiert bereits ein Saldovortrag zum {sollstellung.periode:%d.%m.%Y} '
            f'(OPOS-Nr. {sollstellung.opos_nr}). Zum Ändern zuerst stornieren und neu anlegen.'
        )


# ---------------------------------------------------------------------------
# Eingaben normalisieren
# ---------------------------------------------------------------------------

def ust_vortrag_aktiv() -> bool:
    """True, wenn Saldovortraege fuer steuerpflichtige Vertraege erlaubt sind (``settings.MIET_SALDOVORTRAG_UST_AKTIV``)."""
    return bool(getattr(settings, 'MIET_SALDOVORTRAG_UST_AKTIV', False))


def _betrag(wert, name: str, negativ_hinweis: str = ' (Guthaben-Vorträge gibt es nicht)') -> Decimal:
    """Decimal >= 0 mit hoechstens zwei Nachkommastellen; float ist verboten, leer/None gilt als 0."""
    if wert is None or (isinstance(wert, str) and not wert.strip()):
        return _NULL
    try:
        betrag = ss_service._dezimal(wert, name)
        if not betrag.is_finite() or betrag != betrag.quantize(_CENT):
            raise ValidationError(f'{name}: Beträge dürfen höchstens zwei Nachkommastellen haben.')
    except ArithmeticError:     # z. B. 'abc', '1e400'
        raise ValidationError(f'{name}: kein gültiger Betrag.')
    if betrag < 0:
        raise ValidationError(f'{name}: Der Betrag darf nicht negativ sein{negativ_hinweis}.')
    if betrag >= _HOECHSTBETRAG:
        raise ValidationError(f'{name}: Der Betrag ist zu groß.')
    return betrag.quantize(_CENT)


def _pruefe_stichtag(stichtag) -> date:
    if not isinstance(stichtag, date):
        raise ValidationError('stichtag: ein Datum ist erforderlich.')
    if stichtag.day != 1:
        raise ValidationError('Der Stichtag muss ein Monatserster sein.')
    return stichtag


def _pruefe_referenz(referenz) -> str:
    referenz = (referenz or '').strip()
    if len(referenz) > _REFERENZ_MAX:
        raise ValidationError(f'Die Referenz darf höchstens {_REFERENZ_MAX} Zeichen lang sein.')
    return referenz


def _ist_angabe(wert) -> bool:
    """True, wenn der Aufrufer einen Wert uebergeben hat (None und leerer String gelten als "nicht angegeben")."""
    return not (wert is None or (isinstance(wert, str) and not wert.strip()))


def _pruefe_satz(wert) -> Decimal:
    """Steuersatz in Prozent: 0 < Satz <= 100, hoechstens zwei Nachkommastellen; float ist verboten."""
    if wert is None:
        raise ValidationError('ust_satz: Für den Vertrag ist kein Steuersatz hinterlegt — bitte den Steuersatz angeben.')
    try:
        satz = ss_service._dezimal(wert, 'ust_satz')
        if not satz.is_finite() or satz != satz.quantize(_CENT):
            raise ValidationError('ust_satz: Der Steuersatz darf höchstens zwei Nachkommastellen haben.')
    except ArithmeticError:
        raise ValidationError('ust_satz: kein gültiger Steuersatz.')
    if satz <= 0:
        raise ValidationError('ust_satz: Der Steuersatz muss größer als 0 sein (steuerpflichtiger Vertrag).')
    if satz > _HUNDERT:
        raise ValidationError('ust_satz: Der Steuersatz darf höchstens 100 % betragen.')
    return satz.quantize(_CENT)


def _ust_rechnerisch(brutto: Decimal, satz: Decimal) -> Decimal:
    """Enthaltene USt eines Bruttobetrags: ``round(brutto * satz / (100 + satz))`` (ROUND_HALF_UP)."""
    return (brutto * satz / (_HUNDERT + satz)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _pruefe_keine_ust_angaben(ust_satz, ust_miete, ust_nk) -> None:
    """Steuerfreier Vertrag: USt-Angaben sind nicht zulaessig (sonst waere die Eingabe stillschweigend wirkungslos)."""
    if any(_ist_angabe(w) for w in (ust_satz, ust_miete, ust_nk)):
        raise ValidationError(MELDUNG_STEUERFREI_OHNE_UST)


# ---------------------------------------------------------------------------
# Planung (nur lesend)
# ---------------------------------------------------------------------------

class PlanPosition(NamedTuple):
    """Position eines geplanten Vortrags. ``konto``: Ist Erloeskonto (41500/41600), Soll 90080; ``ust_konto``
    (1776) nur bei ``bei_zahlung``; ``ust_rechnerisch`` nur bei steuerpflichtigem Vertrag (sonst None)."""
    ba_nr: str
    brutto: Decimal
    netto: Decimal
    ust: Decimal
    ba: object
    konto: object
    ust_konto: Optional[object]
    ust_rechnerisch: Optional[Decimal] = None

@dataclass
class MietSaldovortragPlan:
    """Ergebnis von ``plane_miet_saldovortrag`` — alles, was die Anlage zum Schreiben braucht."""
    mietvertrag: object
    objekt: object
    personenkonto: object
    wirtschaftsjahr: object
    stichtag: date
    buchungsmethode: str                       # 'soll' | 'ist'
    betrag_miete: Decimal
    betrag_nk: Decimal
    ba_vortrag: Optional[object]               # BA 99 (nur Soll)
    gegenkonto: Optional[object]               # Konto 90080 (nur Soll)
    positionen: list = field(default_factory=list)   # [PlanPosition]; betrag_miete/betrag_nk sind BRUTTO
    ust_satz: Optional[Decimal] = None         # nur steuerpflichtiger Vertrag
    behandlung: str = ''                       # '' | 'bei_zahlung' | 'bereits_versteuert'
    warnungen: list = field(default_factory=list)    # nicht blockierend

    @property
    def summe(self) -> Decimal:
        return self.betrag_miete + self.betrag_nk

    @property
    def steuerpflichtig(self) -> bool:
        return bool(self.behandlung)

    @property
    def summe_ust(self) -> Decimal:
        return sum((p.ust for p in self.positionen), _NULL)

    @property
    def summe_netto(self) -> Decimal:
        return self.summe - self.summe_ust

    @property
    def bestaetigung_text(self) -> str:
        return BESTAETIGUNG_TEXT.get(self.behandlung, '')

    def ust_zusatz(self, ust: Decimal) -> str:
        """Buchungstext-Zusatz " (inkl. 19 % USt 380,00)" (nur steuerpflichtig, nur Hinweis auf die Aufteilung)."""
        if not self.steuerpflichtig:
            return ''
        return f" (inkl. {ss_service._satz_text(self.ust_satz)} % USt {str(ust).replace('.', ',')})"

    def standardtext(self) -> str:
        return ss_service.saldovortrag_text(self.stichtag, self.mietvertrag.vertragsnummer)

    def buchungstext(self, ba_nr: str, text: str = '') -> str:
        return f'{text.strip() or self.standardtext()} — {ss_service.ba_text(ba_nr)}'

    def als_dict(self, text: str = '') -> dict:
        """Vorschau (Decimal-/date-Werte; die REST-Schicht serialisiert)."""
        soll = self.buchungsmethode == 'soll'
        hinweise = [
            'Der Saldovortrag ist nicht mahnbar, wird nicht verzinst und nicht per Lastschrift eingezogen.',
            'Korrektur nur per Storno (solange keine Zahlung zugeordnet ist) und Neuanlage.',
        ]
        if self.behandlung == BEHANDLUNG_BEI_ZAHLUNG:
            methodenhinweis = (
                'Ist-Methode: keine Hauptbuchbuchung; die Umsatzsteuer entsteht erst bei der Zahlung (im Zahlungsmonat, '
                'anteilig je Teilzahlung): Erlös netto und Umsatzsteuer werden dann gebucht.'
            )
        elif self.behandlung == BEHANDLUNG_BEREITS_VERSTEUERT:
            methodenhinweis = (
                f'Soll-Methode: je Position eine Buchung Personenkonto an {KONTO_SALDENVORTRAG} (BA {BA_SALDOVORTRAG}) '
                'über den Bruttobetrag, ohne Steuerschlüssel; die Umsatzsteuer wurde im Altsystem bereits angemeldet und '
                'wird nicht gebucht; die Zahlung bucht nur den Kopf.'
            )
        else:
            methodenhinweis = (
                f'Soll-Methode: je Position eine Buchung Personenkonto an {KONTO_SALDENVORTRAG} (BA {BA_SALDOVORTRAG}), '
                'ohne Steuerschlüssel; die Zahlung bucht nur den Kopf.' if soll else
                'Ist-Methode: keine Hauptbuchbuchung; der steuerfreie Erlös (§ 4 Nr. 12 UStG) wird erst bei der Zahlung gebucht.'
            )
        hinweise.insert(0, methodenhinweis)
        return {
            'mietvertrag_id': self.mietvertrag.id,
            'vertragsnummer': self.mietvertrag.vertragsnummer,
            'objekt_id': self.objekt.id,
            'stichtag': self.stichtag,
            'buchungsmethode': self.buchungsmethode,
            'variante': self.buchungsmethode,
            'betrag_miete': self.betrag_miete,
            'betrag_nk': self.betrag_nk,
            'summe': self.summe,
            'positionen': [
                {'ba_nr': p.ba_nr, 'bezeichnung': ss_service.ba_text(p.ba_nr), 'betrag': p.brutto,
                 'erloeskonto_nr': p.konto.kontonummer,
                 'brutto': p.brutto, 'netto': p.netto, 'ust': p.ust, 'ust_rechnerisch': p.ust_rechnerisch}
                for p in self.positionen
            ],
            'buchungszeilen': [
                {'soll': 'Personenkonto', 'haben': KONTO_SALDENVORTRAG, 'betrag': p.brutto,
                 'buchungsart': BA_SALDOVORTRAG, 'steuer_kz': '', 'buchungsdatum': self.stichtag,
                 'text': self.buchungstext(p.ba_nr, text) + self.ust_zusatz(p.ust)}
                for p in self.positionen
            ] if soll else [],
            'saldo_nach_vortrag': -self.summe,
            'hinweise': hinweise,
            'ust_satz': self.ust_satz,
            'vortrag_ust_behandlung': self.behandlung,
            'summe_netto': self.summe_netto,
            'summe_ust': self.summe_ust,
            'warnungen': list(self.warnungen),
            'bestaetigung_text': self.bestaetigung_text,
            'bestaetigung_behandlung_erwartet': self.behandlung,
        }


def _pruefe_ust_vortrag(objekt) -> None:
    """Steuerpflichtiger Vertrag: Schalter ``MIET_SALDOVORTRAG_UST_AKTIV`` an und Objekt umsatzsteuerpflichtig."""
    if not ust_vortrag_aktiv():
        raise ValidationError(MELDUNG_NICHT_FREIGEGEBEN)
    if not objekt.umsatzsteuer_pflichtig:
        raise ValidationError(
            'Der Vertrag hat eine Umsatzsteuer-Option, das Objekt ist aber „ohne Steuer“ — bitte fachlich klären.'
        )


def _teile_position(name: str, brutto: Decimal, satz: Decimal, ust_angabe) -> tuple:
    """(netto, ust, ust_rechnerisch, warnungen) einer Position; ``ust_angabe`` = optionaler Override (|Delta| <= 0,10)."""
    rechnerisch = _ust_rechnerisch(brutto, satz)
    if ust_angabe is None:
        return brutto - rechnerisch, rechnerisch, rechnerisch, []
    ust = _betrag(ust_angabe, f'ust_{name}', negativ_hinweis='')
    if brutto == 0:
        if ust != 0:
            raise ValidationError(f'ust_{name}: Es gibt keinen Betrag in dieser Position, daher keine USt.')
        return _NULL, _NULL, _NULL, []
    if ust > brutto:
        raise ValidationError(f'ust_{name}: Die USt ({ust}) darf nicht größer als der Bruttobetrag ({brutto}) sein.')
    if ust > brutto * satz / _HUNDERT:
        raise ValidationError(
            f'ust_{name}: Die USt ({ust}) darf nicht größer sein als Bruttobetrag × Steuersatz '
            f'({(brutto * satz / _HUNDERT).quantize(_CENT, rounding=ROUND_HALF_UP)}).'
        )
    delta = ust - rechnerisch
    if abs(delta) > TOLERANZ_UST_OVERRIDE:
        raise ValidationError(
            f'ust_{name}: Die angegebene USt ({ust}) weicht um {delta} vom Rechenwert ({rechnerisch}) ab; '
            f'zulässig sind höchstens {TOLERANZ_UST_OVERRIDE} €.'
        )
    warnungen = []
    if delta != 0:
        warnungen.append(
            f'USt {ss_service.ba_text(BA_MIETE if name == "miete" else BA_NKVZ)} manuell angegeben: {ust} statt '
            f'Rechenwert {rechnerisch} (Differenz {delta}).'
        )
    return brutto - ust, ust, rechnerisch, warnungen


def _satz_warnungen(satz: Decimal, vertragssatz) -> list:
    warnungen = []
    if vertragssatz is None or Decimal(str(vertragssatz)) != satz:
        warnungen.append(
            f'Der Steuersatz ({ss_service._satz_text(satz)} %) weicht vom Satz des Vertrags '
            f'({ss_service._satz_text(Decimal(str(vertragssatz))) if vertragssatz is not None else "-"} %) ab.'
        )
    if satz not in (Decimal('19.00'), Decimal('7.00')):
        warnungen.append(f'Der Steuersatz ({ss_service._satz_text(satz)} %) ist weder 19 % noch 7 %.')
    return warnungen


def _hole_personenkonto(mietvertrag):
    from apps.konten.models import Personenkonto

    personenkonto = Personenkonto.objects.filter(mietvertrag=mietvertrag).first()
    if personenkonto is None:
        raise ValidationError(
            f'Für den Vertrag {mietvertrag.vertragsnummer} existiert kein Mieterkonto '
            '(Management-Command mieterkonten_nachziehen).'
        )
    return personenkonto


def _pruefe_keine_aeltere_historie(mietvertrag, stichtag: date) -> None:
    """Kein aktiver Saldovortrag und keine aktive Miet-Sollstellung mit Periode vor dem Stichtag."""
    from apps.buchhaltung.models import MietSollstellung

    vorhanden = MietSollstellung.objects.filter(
        mietvertrag=mietvertrag, typ=TYP_SALDOVORTRAG, storniert_am__isnull=True,
    ).first()
    if vorhanden is not None:
        raise SaldovortragBereitsVorhanden(vorhanden)
    miete = MietSollstellung.objects.filter(
        mietvertrag=mietvertrag, typ=TYP_MIETE, storniert_am__isnull=True, periode__lt=stichtag,
    ).order_by('periode').first()
    if miete is not None:
        raise ValidationError(
            f'Für den Vertrag existiert bereits eine Miet-Sollstellung vor dem Stichtag '
            f'({miete.periode:%m/%Y}, OPOS-Nr. {miete.opos_nr}). Ein Saldovortrag ist nur ohne '
            'Miet-Sollstellung vor dem Stichtag möglich — zuerst diese Sollstellungen stornieren.'
        )


def _buchungsart(nr: str, bezeichnung: str):
    from apps.buchhaltung.models import Buchungsart

    ba = Buchungsart.objects.filter(nr=nr).first()
    if ba is None:
        raise ValidationError(f'Buchungsart {nr} ({bezeichnung}) fehlt (Datenmigration nicht gelaufen?).')
    return ba


def _loese_positionen_auf(methode: str, wj, betrag_miete: Decimal, betrag_nk: Decimal, aufteilung=None) -> list:
    """[PlanPosition] — Ist: Erloeskonto der BA (41500/41600), Soll: 90080.

    ``aufteilung`` (nur steuerpflichtiger Vertrag): ``{ba_nr: (netto, ust, ust_rechnerisch)}``; bei Ist wird zusaetzlich
    das USt-Konto 1776 im Wirtschaftsjahr des Stichtags aufgeloest (Soll: kein USt-Konto, 1776 bleibt unberuehrt).
    Ohne ``aufteilung`` (steuerfrei) ist netto = brutto, ust = 0.
    """
    positionen = []
    ust_konto = None
    if aufteilung is not None and methode == 'ist':
        ust_konto = ss_service._konto_im_wj(wj, ss_service.KONTO_UST, 'Umsatzsteuer (Verbindlichkeit)')
    for ba_nr, betrag in ((BA_MIETE, betrag_miete), (BA_NKVZ, betrag_nk)):
        if betrag <= 0:
            continue
        ba = _buchungsart(ba_nr, ss_service.ba_text(ba_nr))
        if methode == 'soll':
            konto = ss_service._konto_im_wj(wj, KONTO_SALDENVORTRAG, 'Saldenvorträge Debitoren')
        else:
            if not ba.erloeskonto_default_nr:
                raise ValidationError(f'Für Buchungsart {ba_nr} ist kein Standard-Erlöskonto hinterlegt.')
            konto = ss_service._konto_im_wj(wj, ba.erloeskonto_default_nr, f'Erlöse {ss_service.ba_text(ba_nr)}')
        if aufteilung is None:
            positionen.append(PlanPosition(ba_nr, betrag, betrag, _NULL, ba, konto, None, None))
        else:
            netto, ust, rechnerisch = aufteilung[ba_nr]
            positionen.append(PlanPosition(ba_nr, betrag, netto, ust, ba, konto, ust_konto, rechnerisch))
    return positionen


def _berechne_aufteilung(mietvertrag, ust_satz, betrag_miete: Decimal, betrag_nk: Decimal, ust_miete, ust_nk) -> tuple:
    """(Satz, {ba_nr: (netto, ust, ust_rechnerisch)}, Warnungen) — ein Satz je Vortrag, Brutto -> USt herausgerechnet."""
    satz = _pruefe_satz(ust_satz if _ist_angabe(ust_satz) else mietvertrag.ust_satz)
    warnungen = _satz_warnungen(satz, mietvertrag.ust_satz)
    aufteilung = {}
    for ba_nr, name, brutto, angabe in ((BA_MIETE, 'miete', betrag_miete, ust_miete), (BA_NKVZ, 'nk', betrag_nk, ust_nk)):
        netto, ust, rechnerisch, warn = _teile_position(name, brutto, satz, angabe if _ist_angabe(angabe) else None)
        aufteilung[ba_nr] = (netto, ust, rechnerisch)
        warnungen += warn
    return satz, aufteilung, warnungen


def plane_miet_saldovortrag(mietvertrag, stichtag, betrag_miete, betrag_nk=0, ust_satz=None, ust_miete=None,
                            ust_nk=None, bestaetigung_ust=False) -> MietSaldovortragPlan:
    """Prueft einen Saldovortrag und loest die Konten auf, ohne etwas zu schreiben (Vorschau + Basis der Anlage).

    ``betrag_miete``/``betrag_nk`` sind BRUTTO (steuerfrei = Betrag). Steuerfreier Vertrag: ``ust_satz``/``ust_miete``/
    ``ust_nk`` duerfen nicht angegeben werden. Steuerpflichtiger Vertrag (USt-Option): nur bei eingeschaltetem
    ``MIET_SALDOVORTRAG_UST_AKTIV`` und umsatzsteuerpflichtigem Objekt; ein Satz je Vortrag (Default: Satz des
    Vertrags, 0 < Satz <= 100), optionale USt je Position mit Toleranz +-0,10 EUR zum Rechenwert; Warnungen
    (nicht blockierend) in ``plan.warnungen``. ``bestaetigung_ust`` wird hier NICHT geprueft (Pflicht erst bei der
    Anlage); ``plan.bestaetigung_text`` liefert den Text fuer die Oberflaeche.

    Pruefungen: Objekt ZH/SEV; Umsatzsteuer-Option siehe oben; Mieterkonto vorhanden; Stichtag Monatserster
    und Wirtschaftsjahr des Stichtags vorhanden/offen (``pruefe_periode_fuer_objekt``); Vertragsbeginn vor
    dem Stichtag; kein aktiver Saldovortrag; keine aktive Miet-Sollstellung vor dem Stichtag; Betraege
    Decimal >= 0 mit hoechstens zwei Nachkommastellen, Summe > 0 (Nebenkosten optional); Konten (Ist 41500/41600,
    Soll 90080) im Wirtschaftsjahr des Stichtags; Buchungsarten 015/016 (und Soll: 99/098) vorhanden.
    Beendete Vertraege sind zugelassen. Jede Verletzung ist ein ``ValidationError``.
    """
    stichtag = _pruefe_stichtag(stichtag)
    objekt = mietvertrag.einheit.objekt
    if objekt.objekt_typ not in ss_service.MIETOBJEKT_TYPEN:
        raise ValidationError('Miet-Saldovorträge gibt es nur für ZH- und SEV-Objekte (nicht für WEG).')
    if mietvertrag.umsatzsteuer_option:
        _pruefe_ust_vortrag(objekt)
    else:
        _pruefe_keine_ust_angaben(ust_satz, ust_miete, ust_nk)
    personenkonto = _hole_personenkonto(mietvertrag)
    wj = ss_service.pruefe_periode_fuer_objekt(objekt, stichtag)
    if mietvertrag.beginn >= stichtag:
        raise ValidationError(
            f'Der Vertragsbeginn ({mietvertrag.beginn:%d.%m.%Y}) muss vor dem Stichtag '
            f'({stichtag:%d.%m.%Y}) liegen.'
        )
    _pruefe_keine_aeltere_historie(mietvertrag, stichtag)

    betrag_miete = _betrag(betrag_miete, 'betrag_miete')
    betrag_nk = _betrag(betrag_nk, 'betrag_nk')
    if betrag_miete + betrag_nk <= 0:
        raise ValidationError('Die Summe aus Miete und Nebenkosten muss größer als 0 sein.')
    if betrag_nk > 0:
        # Guard (6c-2): der Nebenkosten-Anteil zaehlt als Vorauszahlung; im Zeitraum einer verbuchten BK-Abrechnung des Vertrags gibt es keine neue.
        from apps.buchhaltung.services.bk_verbuchung_service import pruefe_vz_anlage_erlaubt
        pruefe_vz_anlage_erlaubt(mietvertrag.pk, stichtag)

    satz, aufteilung, warnungen, behandlung = None, None, [], ''
    if mietvertrag.umsatzsteuer_option:
        satz, aufteilung, warnungen = _berechne_aufteilung(mietvertrag, ust_satz, betrag_miete, betrag_nk, ust_miete, ust_nk)

    methode = ss_service.buchungsmethode_des_objekts(objekt)
    if aufteilung is not None:
        behandlung = BEHANDLUNG_BEI_ZAHLUNG if methode == 'ist' else BEHANDLUNG_BEREITS_VERSTEUERT
    ba_vortrag = gegenkonto = None
    if methode == 'soll':
        ba_vortrag = _buchungsart(BA_SALDOVORTRAG, 'Saldovortrag')
        _buchungsart(BA_STORNO, 'Storno')
        gegenkonto = ss_service._konto_im_wj(wj, KONTO_SALDENVORTRAG, 'Saldenvorträge Debitoren')
    positionen = _loese_positionen_auf(methode, wj, betrag_miete, betrag_nk, aufteilung)
    return MietSaldovortragPlan(
        mietvertrag=mietvertrag, objekt=objekt, personenkonto=personenkonto, wirtschaftsjahr=wj,
        stichtag=stichtag, buchungsmethode=methode, betrag_miete=betrag_miete, betrag_nk=betrag_nk,
        ba_vortrag=ba_vortrag, gegenkonto=gegenkonto, positionen=positionen,
        ust_satz=satz, behandlung=behandlung, warnungen=warnungen,
    )


# ---------------------------------------------------------------------------
# Anlage
# ---------------------------------------------------------------------------

def _schreibe_kopf(plan: MietSaldovortragPlan, user, referenz: str):
    from apps.buchhaltung.models import MietSollstellung, MietSollstellungPosition
    from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr

    objekt, stichtag = plan.objekt, plan.stichtag
    ss = MietSollstellung.objects.create(
        objekt=objekt, mietvertrag=plan.mietvertrag, personenkonto=plan.personenkonto, lauf=None,
        typ=TYP_SALDOVORTRAG, periode=stichtag, leistung_von=stichtag, leistung_bis=stichtag,
        tage_anteil=0, tage_monat=ss_service.monatsende(stichtag).day,
        faellig_am=stichtag, opos_nr=naechste_opos_nr(objekt),
        umsatzsteuer_option=plan.steuerpflichtig, ust_satz=plan.ust_satz if plan.steuerpflichtig else Decimal('0.00'),
        objekt_ust_pflichtig=objekt.umsatzsteuer_pflichtig, versteuerung_objekt=objekt.versteuerung,
        buchungsmethode=plan.buchungsmethode,
        kaltmiete_monat=_NULL, nk_monat=_NULL,
        summe_netto=plan.summe_netto, summe_ust=plan.summe_ust, summe_brutto=plan.summe,
        ist_betrag=_NULL, status_cached='offen', erstellt_von=user, vortrag_referenz=referenz,
        vortrag_ust_behandlung=plan.behandlung,
        vortrag_ust_bestaetigt_am=timezone.now() if plan.steuerpflichtig else None,
    )
    for p in plan.positionen:
        MietSollstellungPosition.objects.create(
            sollstellung=ss, ba=p.ba, erloeskonto=p.konto, ust_konto=p.ust_konto,
            netto=p.netto, ust_satz=plan.ust_satz if plan.steuerpflichtig else None, ust_betrag=p.ust, brutto=p.brutto,
        )
    return ss


def _buche_vortrag_soll(ss, plan: MietSaldovortragPlan, user, text: str) -> list:
    """Soll-Methode: je Position "Personenkonto an 90080" (BA 99) ueber den BRUTTO-Betrag, ohne Steuerschluessel,
    festgeschrieben. Auch bei ``bereits_versteuert`` (steuerpflichtig) kein 1776-Bein: die USt ist schon angemeldet."""
    from apps.buchhaltung.models import Buchung

    return [
        Buchung.objects.create(
            objekt=plan.objekt, buchungsart=plan.ba_vortrag, betrag=p.brutto,
            soll_konto=None, haben_konto=plan.gegenkonto, personenkonto=plan.personenkonto,
            belegnr=ss.opos_nr, buchungsdatum=plan.stichtag, belegdatum=plan.stichtag,
            buchungstext=plan.buchungstext(p.ba_nr, text) + plan.ust_zusatz(p.ust), wirtschaftsjahr=plan.wirtschaftsjahr,
            status='festgeschrieben', erstellt_von=user,
            miet_sollstellung=ss, steuer_kz='', ust_satz=None,
        )
        for p in plan.positionen
    ]


def _sperre_vertrag(mietvertrag):
    """Sperrreihenfolge wie im Zahlungs-Service: erst Personenkonto, dann Mietvertrag; liefert den frischen Vertrag."""
    from apps.konten.models import Personenkonto
    from apps.personen.models import Mietvertrag

    list(Personenkonto.objects.select_for_update(of=('self',)).filter(mietvertrag_id=mietvertrag.pk))
    return (
        Mietvertrag.objects.select_for_update(of=('self',))
        .select_related('einheit__objekt').get(pk=mietvertrag.pk)
    )


@transaction.atomic
def lege_miet_saldovortrag_an(mietvertrag, stichtag, betrag_miete, betrag_nk, user, *,
                              referenz: str = '', text: str = '', ust_satz=None, ust_miete=None, ust_nk=None,
                              bestaetigung_ust: bool = False, bestaetigung_behandlung: Optional[str] = None):
    """Legt den Saldovortrag eines Vertrags an (Kopf + Positionen [+ Buchungen der Soll-Methode]).

    Atomar; Sperren: Personenkonto, dann Mietvertrag (serialisiert parallele Anlagen). Hoechstens ein aktiver
    Saldovortrag je Vertrag (zusaetzlich DB-Constraint ``uniq_miet_ss_saldovortrag_aktiv``). ``referenz``:
    Altsystem-Beleg/-Stand (max. 60 Zeichen); ``text``: optionaler Buchungstext (Soll-Methode, sonst
    'Saldovortrag zum TT.MM.JJJJ <Vertrag> — Miete|Nebenkostenvorauszahlung').
    Pruefungen siehe ``plane_miet_saldovortrag``. Steuerpflichtiger Vertrag: ``bestaetigung_ust`` muss ``True`` sein
    (Pflichtbestaetigung, Text = ``plan.bestaetigung_text``) UND ``bestaetigung_behandlung`` muss die Behandlung des
    Plans nennen (``bei_zahlung``/``bereits_versteuert``): so ist die Bestaetigung an den Text gebunden, den der
    Anwender gesehen hat. Gespeichert wird der Zeitpunkt (``vortrag_ust_bestaetigt_am``). Bei steuerfreiem Vertrag
    werden beide Angaben ignoriert.
    Rueckgabe: die ``MietSollstellung``.
    """
    if user is None:
        raise ValidationError('Für den Saldovortrag ist ein Benutzer (Ersteller) erforderlich.')
    referenz = _pruefe_referenz(referenz)
    mietvertrag = _sperre_vertrag(mietvertrag)
    plan = plane_miet_saldovortrag(
        mietvertrag, stichtag, betrag_miete, betrag_nk, ust_satz=ust_satz, ust_miete=ust_miete, ust_nk=ust_nk,
    )
    if plan.steuerpflichtig:
        if bestaetigung_ust is not True:
            raise ValidationError(f'Die Bestätigung zur Umsatzsteuer ist erforderlich. {plan.bestaetigung_text}')
        if bestaetigung_behandlung != plan.behandlung:
            raise ValidationError(
                'Die Bestätigung passt nicht zur Steuerbehandlung dieses Vortrags '
                f'(erwartet: {plan.behandlung}, bestätigt: {bestaetigung_behandlung or "keine Angabe"}). '
                f'Bitte den aktuellen Text bestätigen: {plan.bestaetigung_text}'
            )
    try:
        with transaction.atomic():      # Savepoint: ein Constraint-Verstoss laesst die aeussere Transaktion intakt
            ss = _schreibe_kopf(plan, user, referenz)
    except IntegrityError:
        # Letzte Sicherung (parallele Anlage trotz Sperre): hoechstens ein aktiver Saldovortrag je Vertrag.
        from apps.buchhaltung.models import MietSollstellung
        vorhanden = MietSollstellung.objects.filter(
            mietvertrag=mietvertrag, typ=TYP_SALDOVORTRAG, storniert_am__isnull=True,
        ).first()
        if vorhanden is not None:
            raise SaldovortragBereitsVorhanden(vorhanden)
        raise
    if plan.buchungsmethode == 'soll':
        _buche_vortrag_soll(ss, plan, user, text or '')
    return ss


# ---------------------------------------------------------------------------
# Abstimmung (Kontrollsummen je Objekt)
# ---------------------------------------------------------------------------

def _ust_je_satz(aktiv) -> list:
    """Nur ``bei_zahlung``-Vortraege (USt entsteht noch): je Satz netto/ust/brutto, nach Satz sortiert."""
    from django.db.models import Sum

    zeilen = (
        aktiv.filter(vortrag_ust_behandlung=BEHANDLUNG_BEI_ZAHLUNG).values('ust_satz')
        .annotate(n=Sum('summe_netto'), u=Sum('summe_ust'), b=Sum('summe_brutto')).order_by('ust_satz')
    )
    return [{'ust_satz': z['ust_satz'], 'netto': z['n'], 'ust': z['u'], 'brutto': z['b']} for z in zeilen]


def _ust_offen_ist(aktiv) -> Decimal:
    """USt, die bei offenen ``bei_zahlung``-Vortraegen noch entsteht: Positions-USt minus USt-Teil aktiver Zuordnungen."""
    from django.db.models import Sum

    from apps.buchhaltung.models import MietSollstellungPosition, MietZahlungZuordnung

    ist = aktiv.filter(vortrag_ust_behandlung=BEHANDLUNG_BEI_ZAHLUNG)
    gesamt = MietSollstellungPosition.objects.filter(sollstellung__in=ist).aggregate(s=Sum('ust_betrag'))['s'] or _NULL
    getilgt = MietZahlungZuordnung.objects.filter(
        sollstellung__in=ist, storniert_am__isnull=True,
    ).aggregate(s=Sum('ust_teil'))['s'] or _NULL
    return gesamt - getilgt


def abstimmung_miet_saldovortraege(objekt=None) -> dict:
    """Kontrollsummen der aktiven Saldovortraege (je Objekt oder gesamt), Decimal-Werte.

    ``anzahl``, ``summe_miete`` (Position 015, brutto), ``summe_nk`` (016, brutto), ``summe_gesamt`` (brutto). Fuer
    Soll-Objekte zusaetzlich ``summe_buchungen_90080`` (Haben-Buchungen auf 90080 aus Vortraegen ohne Storno) und
    ``abweichung`` (muss 0 sein; Soll gegen die BRUTTO-Summe, auch bei steuerpflichtigen Vortraegen); bei
    Ist-Objekten (keine Hauptbuchbuchung) beide ``None``.

    Seit 4f-5a zusaetzlich: ``summe_netto``, ``summe_ust`` (alle aktiven Vortraege), ``ust_je_satz`` (nur
    ``bei_zahlung``: Liste netto/ust/brutto je Satz), ``summe_ust_bereits_versteuert`` (im Altsystem angemeldet,
    nicht gebucht) und ``ust_offen_ist`` (USt, die bei ``bei_zahlung``-Vortraegen noch bei Zahlung entsteht).
    """
    from django.db.models import Sum

    from apps.buchhaltung.models import Buchung, MietSollstellung, MietSollstellungPosition

    aktiv = MietSollstellung.objects.filter(typ=TYP_SALDOVORTRAG, storniert_am__isnull=True)
    if objekt is not None:
        aktiv = aktiv.filter(objekt=objekt)

    def summe(qs, feld):
        return qs.aggregate(s=Sum(feld))['s'] or _NULL

    positionen = MietSollstellungPosition.objects.filter(sollstellung__in=aktiv)
    miete = summe(positionen.filter(ba__nr=BA_MIETE), 'brutto')
    nk = summe(positionen.filter(ba__nr=BA_NKVZ), 'brutto')
    gesamt = summe(aktiv, 'summe_brutto')
    soll_vortraege = aktiv.filter(buchungsmethode='soll')
    if objekt is not None and ss_service.buchungsmethode_des_objekts(objekt) != 'soll':
        buchungen_90080 = abweichung = None
    else:
        buchungen_90080 = summe(Buchung.objects.filter(
            miet_sollstellung__in=soll_vortraege, storno_von__isnull=True,
            haben_konto__kontonummer=KONTO_SALDENVORTRAG,
        ), 'betrag')
        abweichung = buchungen_90080 - summe(soll_vortraege, 'summe_brutto')
    return {
        'anzahl': aktiv.count(), 'summe_miete': miete, 'summe_nk': nk, 'summe_gesamt': gesamt,
        'summe_buchungen_90080': buchungen_90080, 'abweichung': abweichung,
        'summe_netto': summe(aktiv, 'summe_netto'), 'summe_ust': summe(aktiv, 'summe_ust'),
        'ust_je_satz': _ust_je_satz(aktiv),
        'summe_ust_bereits_versteuert': summe(aktiv.filter(vortrag_ust_behandlung=BEHANDLUNG_BEREITS_VERSTEUERT), 'summe_ust'),
        'ust_offen_ist': _ust_offen_ist(aktiv),
    }
