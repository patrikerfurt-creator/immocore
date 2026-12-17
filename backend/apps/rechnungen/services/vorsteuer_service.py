"""
Vorsteuer auf Kreditorrechnungen ZH/SEV (Stufe 5b-1a) — Regeln, Pflichtangaben, Aufteilung. FINANZWIRKSAM.

Dieses Modul bucht NICHTS. Es beantwortet die Fragen, die Freigabe (``rechnung_op_service``) und Zahlung
(``rechnung_zahlung_service``) vor dem Buchen brauchen, und hat bewusst nur leichte Importe (kein Buchungs-/Modell-Import
auf Modulebene).

* ``vorsteuer_aktiv``                 Objekt ist ZH/SEV mit Umsatzsteuerpflicht (nur dort gibt es Vorsteuerlogik).
* ``ust_betrag_aus_beleg``            USt-Betrag aus einer E-Rechnung (Factur-X) nur bei Plausibilitaet uebernehmen.
* ``verwerfe_veralteten_ust_betrag``  nach Aenderung von Netto/Brutto einen nicht mehr passenden USt-Betrag verwerfen.
* ``pruefe_vorsteuer_felder``         reine Wertepruefung der Erfassungsfelder (kz/USt/netto/brutto) -> abziehbarer Betrag.
* ``ist_gemischtes_objekt``          Objekt mit steuerpflichtig UND nicht steuerpflichtig vermieteten Einheiten (Leerstand = steuerfrei; nur Hinweis).
* ``plane_vorsteuer``                 alle Pflichtpruefungen der FREIGABE (inkl. F4 gemischtes Objekt) -> ``VorsteuerPlan``.
* ``positionen_der_rechnung``         Rechnung als Positionen (Splits oder eine Einzelposition) mit Brutto/USt/Satz.
* ``ust_je_satz``                     USt je Steuersatz (je Satz ein 1576-Bein).
* ``verteile_skonto``                 Skonto auf Positionen verteilen und in Netto-/USt-Anteil trennen (F5).
* ``skonto_vorsteuer_anteilig``       Skonto-Korrektur der Vorsteuer bei 'anteilig' (§ 17 UStG, Quote-Snapshot, ROUND_UP).
* ``hat_vorsteuerabzug``              True bei 'voll' und 'anteilig' (zentrale Abfrage statt ``== KZ_VOLL``).
* ``berechne_abziehbare_vorsteuer``   abziehbarer Anteil der USt einer Position (ROUND_DOWN, auch bei Gutschrift; Skonto-Korrektur ROUND_UP).
* ``finde_konto_vorsteuer``           Konto 1576 strikt im Wirtschaftsjahr des Buchungsdatums, sonst harter Fehler.
* ``pruefe_vorsteuer_nach_freigabe_unveraendert``  Snapshot-Schutz nach der Freigabe.
* ``ist_vorsteuer_freigegeben`` / ``pruefe_splits_aenderbar``  Snapshot-Schutz der Split-Positionen ('voll' + freigegeben).
* ``normalisiere_split_ust`` / ``pruefe_split_ust_summe``  Split-USt-Eingabe (Satz/Betrag je Position, Summe) vor dem Speichern.

Kennzeichen ``Rechnung.vorsteuer_kz``: ''/'nicht' = Buchung BYTE-GLEICH wie bisher (Regel F8), 'voll' = Vorsteuer wird bei
der Freigabe gebucht, 'anteilig' (Stufe 5c-2) = nur der Anteil ``vorsteuer_quote`` % der USt wird bei der Freigabe gebucht
(Quote = Snapshot des aktiven vorlaeufigen ``VorsteuerSchluessel``; der Rest bleibt im Aufwand). Fehlermeldungen sind immer einfache Strings (``ValidationError(str)``), damit die Views sie als
``exc.message`` ausgeben koennen.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal
from typing import Optional

from django.core.exceptions import ValidationError

KONTO_VORSTEUER = '1576'
STEUER_KZ_VORSTEUER = 'vorsteuer'
KZ_KEINE = ''
KZ_NICHT = 'nicht'
KZ_VOLL = 'voll'
KZ_ANTEILIG = 'anteilig'
GUELTIGE_KZ = (KZ_KEINE, KZ_NICHT, KZ_VOLL, KZ_ANTEILIG)
KZ_MIT_ABZUG = (KZ_VOLL, KZ_ANTEILIG)
UST_TOLERANZ = Decimal('0.05')

_CENT = Decimal('0.01')
_NULL = Decimal('0.00')

MSG_KZ_PFLICHT = (
    'Bei Objekten mit Umsatzsteuer muss vor der Freigabe festgelegt werden, ob die Vorsteuer abgezogen wird '
    '(„Vorsteuer voll abziehbar“ oder „Kein Vorsteuerabzug“).'
)
MSG_NUR_USTOBJEKT = (
    'Vorsteuerabzug ist nur bei Mietobjekten (Zinshaus/SEV) mit Umsatzsteuerpflicht möglich.'
)
MSG_GEMISCHT = (
    '„Vorsteuer voll abziehbar“ ist nur für Einheiten mit steuerpflichtigem Mietvertrag zulässig '
    '(Kostenverursacher mit aktivem Mietvertrag mit Umsatzsteueroption). Bei Gemeinkosten ist „voll“ nur möglich, wenn '
    'alle Einheiten des Objekts steuerpflichtig vermietet sind. Gemeinkosten und leer stehende oder steuerfrei '
    'vermietete Einheiten: bitte „Kein Vorsteuerabzug“ wählen.'
)

MSG_GEMISCHT_ANTEILIG_ZUSATZ = (
    ' Bei Gemeinkosten in gemischt genutzten Objekten ist alternativ „Vorsteuer anteilig“ möglich '
    '(Vorsteuerschlüssel des Jahres erforderlich).'
)
MSG_ANTEILIG_FLAG_AUS = (
    '„Vorsteuer anteilig“ ist noch nicht freigeschaltet — bitte „Vorsteuer voll abziehbar“ oder „Kein Vorsteuerabzug“ wählen.'
)
MSG_ANTEILIG_KOSTENVERURSACHER = (
    '„Vorsteuer anteilig“ ist nur für Gemeinkosten möglich (Rechnung ohne Kostenverursacher). Bei einem Kostenverursacher '
    'bitte „Vorsteuer voll abziehbar“ (steuerpflichtige Einheit) oder „Kein Vorsteuerabzug“ wählen.'
)
MSG_ANTEILIG_NUR_GEMISCHT = (
    '„Vorsteuer anteilig“ ist nur in gemischt genutzten Objekten möglich (steuerpflichtig und steuerfrei bzw. leer '
    'vermietete Einheiten); sonst bitte „Vorsteuer voll abziehbar“ oder „Kein Vorsteuerabzug“ wählen.'
)
MSG_ABZUG_NACH_FREIGABE = (
    'Die Rechnung wurde ohne Vorsteuerabzug freigegeben — Vorsteuerabzug kann nachträglich nicht mehr gewählt werden.'
)
MSG_ANTEILIG_UST_PFLICHT = 'Bei „Vorsteuer anteilig“ muss der USt-Betrag der Rechnung angegeben werden.'

MSG_SPLITS_FEST = (
    'Die Rechnung ist mit Vorsteuerabzug freigegeben — Split-Positionen können nicht mehr geändert werden.'
)
MSG_SPLIT_UST_BEREICH = 'Der USt-Betrag einer Split-Position muss zwischen 0 und dem Positionsbetrag liegen.'
# Status, ab denen eine Rechnung freigegeben ist (zusaetzlich zu gesetzter ``op_buchung``).
STATUS_FREIGEGEBEN = ('freigegeben', 'teilbezahlt', 'bezahlt', 'storniert')


def _runde(wert: Decimal) -> Decimal:
    return wert.quantize(_CENT, rounding=ROUND_HALF_UP)


def hat_vorsteuerabzug(kz) -> bool:
    """True, wenn das Kennzeichen einen Vorsteuerabzug bedeutet ('voll' oder 'anteilig'): die Vorsteuer liegt dann auf 1576."""
    return kz in KZ_MIT_ABZUG


def berechne_abziehbare_vorsteuer(ust: Decimal, quote: Decimal, aufrunden: bool = False) -> Decimal:
    """Abziehbarer Anteil der USt einer Position: ``ust x quote / 100`` auf 0,01 (Rundung zugunsten des Fiskus).

    Rechnung UND Gutschrift: ROUND_DOWN auf den Absolutbetrag (abziehbar wird nie zu hoch; der Restcent bleibt im Aufwand).
    Eine Gutschrift gibt damit exakt dieselbe Vorsteuer zurueck, die eine gleich hohe Rechnung gebucht hat (die 1576-Beine
    von Rechnung und Gutschrift saldieren sich auf genau 0; Nutzerentscheidung Stufe 5c-6a, vorher ROUND_UP). ``ust`` ist
    daher stets der Absolutbetrag (Gutschriften tragen ihr Vorzeichen ueber ``ist_gutschrift``, nicht ueber den Betrag).
    ``aufrunden=True`` (ROUND_UP) gilt nur noch fuer die Skonto-Korrektur (``skonto_vorsteuer_anteilig``; Annahme 5c-2, mit dem
    Steuerberater zu klaeren, Frage A7). Nie mehr als ``ust`` (Quote <= 100, ``ust`` auf Cent genau).
    """
    rundung = ROUND_UP if aufrunden else ROUND_DOWN
    return min((ust * quote / Decimal('100')).quantize(_CENT, rounding=rundung), ust)


def vorsteuer_aktiv(objekt) -> bool:
    """True, wenn das Objekt ZH/SEV mit Umsatzsteuerpflicht ist (nur dort gibt es Vorsteuerbuchungen)."""
    from apps.buchhaltung.services.miet_sollstellung_service import MIETOBJEKT_TYPEN

    return (
        objekt is not None
        and objekt.objekt_typ in MIETOBJEKT_TYPEN
        and bool(objekt.umsatzsteuer_pflichtig)
    )


# ---------------------------------------------------------------------------
# Positionen und Aufteilung
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Position:
    """Eine Buchungsposition der Rechnung: eine Split-Position oder (ohne Splits) die ganze Rechnung."""
    index: int
    aufwandskonto: object
    brutto: Decimal
    ust: Decimal
    satz: Optional[Decimal]
    ist_split: bool
    # Abziehbare Vorsteuer der Position: bei 'voll' = ust (Vorgabe), bei 'anteilig' der Snapshot/berechnete Anteil.
    vst: Optional[Decimal] = None

    def __post_init__(self):
        if self.vst is None:
            object.__setattr__(self, 'vst', self.ust)

    @property
    def netto(self) -> Decimal:
        return self.brutto - self.ust

    @property
    def aufwand(self) -> Decimal:
        """Aufwandsseite: brutto - abziehbare Vorsteuer (bei 'voll' identisch mit ``netto``)."""
        return self.brutto - self.vst


@dataclass
class VorsteuerPlan:
    """Ergebnis der Freigabepruefung: Kennzeichen, abziehbarer Betrag, 1576-Beine je Satz und Warnungen.

    Bei 'anteilig' zusaetzlich ``quote`` und ``schluessel`` (Snapshot) sowie ``vst_je_position`` (abziehbarer Betrag je
    Position in der Reihenfolge der Positionen; bei 'voll' = USt je Position; sonst leer); ``ust_je_satz`` enthaelt dann je
    Steuersatz die abziehbare Vorsteuer (die Beine auf 1576).
    """
    kz: str
    vorsteuer_betrag: Decimal = _NULL
    ust_je_satz: list = field(default_factory=list)     # [(satz, abziehbare Vorsteuer)] nur > 0
    warnungen: list = field(default_factory=list)
    quote: Optional[Decimal] = None
    schluessel: object = None
    vst_je_position: list = field(default_factory=list)

    @property
    def voll(self) -> bool:
        return self.kz == KZ_VOLL

    @property
    def anteilig(self) -> bool:
        return self.kz == KZ_ANTEILIG

    @property
    def abzug(self) -> bool:
        """Vorsteuerabzug ('voll' oder 'anteilig'): die Freigabe bucht dann das 1576-Bein in zwei/mehr Buchungen."""
        return hat_vorsteuerabzug(self.kz)


def positionen_der_rechnung(rechnung, quote: Optional[Decimal] = None) -> list:
    """Splits als Positionen (Reihenfolge ``position``); ohne Splits eine Position mit der ganzen Rechnung.

    ``Position.vst`` (abziehbare Vorsteuer): bei 'voll' (und allem ausser 'anteilig') = USt der Position. Bei 'anteilig'
    wird mit ``quote`` gerechnet (Freigabe, ``berechne_abziehbare_vorsteuer``); ohne ``quote`` gilt der Snapshot
    (``split.vorsteuer_abziehbar`` bzw. ``rechnung.vorsteuer_betrag``), fehlt er, ist das ein harter Fehler.
    """
    splits = list(rechnung.splits.select_related('aufwandskonto').order_by('position', 'id'))
    anteilig = rechnung.vorsteuer_kz == KZ_ANTEILIG

    def _vst(ust, snapshot):
        if not anteilig:
            return None
        if quote is not None:
            return berechne_abziehbare_vorsteuer(ust, quote)
        if snapshot is None:
            raise ValidationError('Der Vorsteuer-Anteil der Rechnung ist nicht festgehalten — bitte die Rechnung prüfen.')
        return snapshot

    if splits:
        return [
            Position(i, s.aufwandskonto, s.betrag, s.ust_betrag or _NULL, s.ust_satz, True,
                     _vst(s.ust_betrag or _NULL, s.vorsteuer_abziehbar))
            for i, s in enumerate(splits)
        ]
    ust = rechnung.ust_betrag or _NULL
    return [Position(0, rechnung.aufwandskonto, abs(rechnung.betrag_brutto), ust, rechnung.mwst_satz, False,
                     _vst(ust, rechnung.vorsteuer_betrag))]


def vorsteuer_je_satz(positionen) -> list:
    """[(satz, abziehbare Vorsteuer)] je Steuersatz in Reihenfolge des ersten Auftretens; Saetze ohne Vorsteuer entfallen.

    Wie ``ust_je_satz``, aber mit ``vst`` statt ``ust`` (Beine auf 1576 bei 'anteilig'; Quote 0 -> leere Liste)."""
    summen: dict = {}
    for p in positionen:
        summen[p.satz] = summen.get(p.satz, _NULL) + p.vst
    return [(satz, vst) for satz, vst in summen.items() if vst > 0]


def ust_je_satz(positionen) -> list:
    """[(satz, ust)] je Steuersatz in Reihenfolge des ersten Auftretens; Saetze ohne USt (0,00) entfallen.

    Arbeitet mit allem, was ``satz`` und ``ust`` hat (``Position`` und ``SkontoAnteil``)."""
    summen: dict = {}
    for p in positionen:
        summen[p.satz] = summen.get(p.satz, _NULL) + p.ust
    return [(satz, ust) for satz, ust in summen.items() if ust > 0]


@dataclass(frozen=True)
class SkontoAnteil:
    """Skonto-Anteil einer Position, getrennt in Netto und Umsatzsteuer."""
    index: int
    satz: Optional[Decimal]
    brutto: Decimal
    ust: Decimal

    @property
    def netto(self) -> Decimal:
        return self.brutto - self.ust


def verteile_skonto(positionen, skonto: Decimal) -> list:
    """Verteilt den Brutto-Skonto auf die Positionen und trennt je Position die USt ab (F5, Entscheidung 2026-12-14).

    Je Position: Anteil = HALF_UP(skonto x brutto_i / brutto_gesamt); der Restcent geht auf die groesste Position
    (erste bei Gleichstand). USt-Anteil = HALF_UP(anteil x ust_i / brutto_i), Netto-Anteil = Rest. Bei einer einzigen
    Position ist das genau ``HALF_UP(skonto x ust / brutto)``. Verletzt ein Anteil seine Grenzen (Anteil > Brutto der
    Position, USt-Anteil > USt der Position), wird nicht geraten, sondern abgebrochen.
    """
    gesamt = sum((p.brutto for p in positionen), _NULL)
    if gesamt <= 0 or skonto <= 0 or skonto >= gesamt:
        raise ValidationError('Skontobetrag passt nicht zum Rechnungsbetrag — Zahlung nicht möglich.')
    anteile = [_runde(skonto * p.brutto / gesamt) for p in positionen]
    rest = skonto - sum(anteile, _NULL)
    if rest != 0:
        groesste = max(range(len(positionen)), key=lambda i: (positionen[i].brutto, -i))
        anteile[groesste] += rest
    ergebnis = []
    for p, anteil in zip(positionen, anteile):
        ust_anteil = _runde(anteil * p.ust / p.brutto) if p.brutto else _NULL
        if anteil < 0 or anteil > p.brutto or ust_anteil < 0 or ust_anteil > p.ust:
            raise ValidationError('Skonto kann nicht auf die Rechnungspositionen verteilt werden — Zahlung nicht möglich.')
        ergebnis.append(SkontoAnteil(p.index, p.satz, anteil, ust_anteil))
    return ergebnis


@dataclass(frozen=True)
class SkontoVorsteuer:
    """Skonto-Anteil einer Position bei 'anteilig': Brutto-Skonto, korrigierte Vorsteuer und Aufwandsminderung."""
    index: int
    satz: Optional[Decimal]
    brutto: Decimal          # Brutto-Skonto der Position (``SkontoAnteil.brutto``)
    vst: Decimal             # zu korrigierende (abziehbare) Vorsteuer: Soll 70xxx / Haben 1576

    @property
    def aufwand(self) -> Decimal:
        """Minderung des Aufwands: Brutto-Skonto minus korrigierte Vorsteuer (Soll 70xxx / Haben 15900)."""
        return self.brutto - self.vst


def skonto_vorsteuer_anteilig(positionen, anteile, quote: Decimal) -> list:
    """Vorsteuer-Korrektur des Skontos bei 'anteilig' (§ 17 Abs. 1 UStG) je Position -> ``[SkontoVorsteuer]``.

    ``anteile`` kommt unveraendert aus ``verteile_skonto`` (Brutto-Skonto und USt-Anteil je Position, HALF_UP); ``quote`` ist
    der Quote-Snapshot der Rechnung. Je Position: ``vst = ROUND_UP(skonto_ust x quote / 100)`` (die Korrektur faellt
    konservativ eher hoeher aus, Annahme 5c-2), hoechstens die abziehbare Vorsteuer der Position (``Position.vst``): es wird nie
    mehr korrigiert als abgezogen wurde. Es gibt je Rechnung genau ein Skonto, der noch nicht korrigierte Rest ist also die
    abziehbare Vorsteuer der Position. Verletzt ein Ergebnis seine Grenzen (Aufwand der Position wuerde negativ), wird nicht
    geraten, sondern abgebrochen.

    Bei Quote 100 % ergibt das je Position genau die USt des Skonto-Anteils (wie bei 'voll'); bei Quote 0 immer 0.
    """
    nach_index = {p.index: p for p in positionen}
    ergebnis = []
    for a in anteile:
        p = nach_index[a.index]
        korrektur = min(berechne_abziehbare_vorsteuer(a.ust, quote, aufrunden=True), p.vst)
        if korrektur < 0 or p.brutto - p.vst - (a.brutto - korrektur) < 0:
            raise ValidationError('Skonto kann nicht auf die Rechnungspositionen verteilt werden — Zahlung nicht möglich.')
        ergebnis.append(SkontoVorsteuer(a.index, a.satz, a.brutto, korrektur))
    return ergebnis


# ---------------------------------------------------------------------------
# Pflichtangaben
# ---------------------------------------------------------------------------

def pruefe_vorsteuer_felder(objekt, kz, ust_betrag, netto, brutto, quote=None) -> Decimal:
    """Prueft die Erfassungsfelder (reine Werte) und liefert den abziehbaren Vorsteuerbetrag (Snapshot-Wert).

    * Kennzeichen muss gueltig sein; 'voll'/'anteilig' nur bei Objekten mit Vorsteuerlogik (ist das Objekt bekannt).
    * USt nicht negativ; sind USt, Netto und Brutto gesetzt, gilt hart brutto = netto + USt.
    * 'voll' verlangt einen USt-Betrag; er ist dann der abziehbare Betrag, sonst 0.
    * 'anteilig' verlangt USt-Betrag und ``quote`` (vom Server aus dem Schluessel, nie vom Client): abziehbar =
      ``berechne_abziehbare_vorsteuer(ust, quote)`` — fuer die ganze Rechnung als Vorschau; die endgueltige Summe je Position
      rechnet die Freigabe (``plane_vorsteuer``).
    """
    kz = kz or KZ_KEINE
    if kz not in GUELTIGE_KZ:
        raise ValidationError(f'Ungültiges Vorsteuer-Kennzeichen „{kz}“.')
    if ust_betrag is not None and ust_betrag < 0:
        raise ValidationError('Der USt-Betrag darf nicht negativ sein.')
    if ust_betrag is not None and netto is not None and brutto is not None and brutto != netto + ust_betrag:
        raise ValidationError(
            f'Brutto ({brutto}) muss Netto ({netto}) + Umsatzsteuer ({ust_betrag}) entsprechen.'
        )
    if kz == KZ_VOLL:
        if objekt is not None and not vorsteuer_aktiv(objekt):
            raise ValidationError(MSG_NUR_USTOBJEKT)
        if ust_betrag is None:
            raise ValidationError('Bei „Vorsteuer voll abziehbar“ muss der USt-Betrag der Rechnung angegeben werden.')
        return ust_betrag
    if kz == KZ_ANTEILIG:
        if objekt is not None and not vorsteuer_aktiv(objekt):
            raise ValidationError(MSG_NUR_USTOBJEKT)
        if ust_betrag is None:
            raise ValidationError(MSG_ANTEILIG_UST_PFLICHT)
        if quote is None:
            raise ValidationError('Für „Vorsteuer anteilig“ fehlt die Quote des Vorsteuerschlüssels.')
        return berechne_abziehbare_vorsteuer(ust_betrag, quote)
    return _NULL


def ust_betrag_aus_beleg(netto, brutto, ust):
    """USt-Betrag aus dem Beleg (Factur-X ``TaxTotalAmount``) -> ``(wert, hinweis)``.

    ``wert`` ist der Betrag nur, wenn er plausibel ist: Netto, Brutto und USt vorhanden, USt >= 0 und genau
    brutto = netto + USt (sonst wuerde die Datenbank-Bedingung ``ck_rg_brutto_gleich_netto_plus_ust`` verletzt und die
    Vorsteuer waere unzuverlaessig). Sonst ``wert=None`` und ``hinweis`` mit dem Grund (fuer das Verarbeitungslog).
    Ohne USt im Beleg (``ust is None``): ``(None, '')`` — der OCR-/KI-Pfad erfindet nie einen Betrag.
    """
    if ust is None:
        return None, ''
    if netto is None or brutto is None:
        return None, f'USt-Betrag {ust} aus der E-Rechnung nicht übernommen: Netto- oder Bruttobetrag fehlt.'
    if ust < 0:
        return None, f'USt-Betrag {ust} aus der E-Rechnung nicht übernommen: negativer Betrag.'
    if brutto != netto + ust:
        return None, (
            f'USt-Betrag {ust} aus der E-Rechnung nicht übernommen: Brutto ({brutto}) entspricht nicht '
            f'Netto ({netto}) + USt ({ust}).'
        )
    return ust, ''


def verwerfe_veralteten_ust_betrag(rechnung) -> bool:
    """Setzt ``rechnung.ust_betrag`` auf None, wenn nach einer Aenderung von Netto/Brutto brutto != netto + USt gilt.

    Schutz vor der Datenbank-Bedingung ``ck_rg_brutto_gleich_netto_plus_ust`` (sonst 500 statt Eingabe): Ein aus der
    E-Rechnung uebernommener USt-Betrag passt nach einer Korrektur der Betraege nicht mehr. Bei einer mit Vorsteuerabzug
    freigegebenen Rechnung ('voll'/'anteilig') wird NICHTS verworfen (Snapshot; der Schutz dort meldet die Aenderung). Nur im Speicher,
    gespeichert wird vom Aufrufer. Rueckgabe: True, wenn verworfen wurde.
    """
    if rechnung.ust_betrag is None or rechnung.betrag_netto is None or rechnung.betrag_brutto is None:
        return False
    if rechnung.op_buchung_id and hat_vorsteuerabzug(rechnung.vorsteuer_kz):
        return False
    if rechnung.betrag_brutto == rechnung.betrag_netto + rechnung.ust_betrag:
        return False
    rechnung.ust_betrag = None
    return True


def _aktive_vertraege(objekt_id, stichtag):
    """Mietvertraege des Objekts am Stichtag (Beginn <= Stichtag, Ende leer oder >= Stichtag; wie der Sollstellungslauf)."""
    from django.db.models import Q
    from apps.personen.models import Mietvertrag

    return (
        Mietvertrag.objects
        .filter(einheit__objekt_id=objekt_id, beginn__lte=stichtag)
        .filter(Q(ende__isnull=True) | Q(ende__gte=stichtag))
    )


def _einheit_ids(objekt_id) -> set:
    """Alle Einheiten des Objekts. ``Einheit`` hat kein Aktiv-/Vermietbarkeits-Flag (nur ``einheit_typ``: Wohnung, Gewerbe,
    Stellplatz, Sonstiges) -> es zaehlen ALLE Einheiten; auch Stellplaetze/Sonstiges ohne steuerpflichtigen Vertrag sind
    damit 'nicht steuerpflichtig vermietet' (konservativ)."""
    from apps.objekte.models import Einheit

    return set(Einheit.objects.filter(objekt_id=objekt_id).values_list('id', flat=True))


def _steuerpflichtige_einheit_ids(objekt_id, stichtag) -> set:
    """Einheiten des Objekts mit aktivem Mietvertrag MIT Umsatzsteueroption am Stichtag.

    Konservativ: hat dieselbe Einheit am Stichtag zugleich einen aktiven Vertrag OHNE Option (Datumsueberlappung beendeter
    Vertraege ist nicht ausgeschlossen), zaehlt sie nicht als steuerpflichtig vermietet. Leerstand (kein aktiver Vertrag)
    zaehlt wie steuerfrei (Entscheidung 2026-12-16).
    """
    vertraege = _aktive_vertraege(objekt_id, stichtag)
    mit = set(vertraege.filter(umsatzsteuer_option=True).values_list('einheit_id', flat=True))
    ohne = set(vertraege.filter(umsatzsteuer_option=False).values_list('einheit_id', flat=True))
    return mit - ohne


def ist_gemischtes_objekt(objekt_id, stichtag) -> bool:
    """True, wenn am Stichtag mindestens eine Einheit des Objekts steuerpflichtig vermietet ist UND mindestens eine nicht.

    'Nicht' = Mietvertrag ohne Umsatzsteueroption ODER kein aktiver Vertrag (Leerstand zaehlt wie steuerfrei). Nur
    Auswertungs-Hinweis ('Aufteilung offen', 5b-2); die Freigabepruefung ist ``pruefe_gemischtes_objekt``.
    """
    einheiten = _einheit_ids(objekt_id)
    steuerpflichtig = _steuerpflichtige_einheit_ids(objekt_id, stichtag) & einheiten
    return bool(steuerpflichtig) and bool(einheiten - steuerpflichtig)


def _zusatz_anteilig_moeglich() -> str:
    """Hinweis auf 'anteilig' (nur Gemeinkosten im gemischten Objekt), solange das Feature freigeschaltet ist — sonst leer.

    Solange ``VORSTEUER_ANTEILIG_AKTIV`` aus ist, verspricht kein Text etwas, was nicht geht (bestehende Texte bleiben gleich)."""
    from apps.buchhaltung.services.vorsteuer_schluessel_service import anteilig_freigeschaltet

    return MSG_GEMISCHT_ANTEILIG_ZUSATZ if anteilig_freigeschaltet() else ''


def pruefe_gemischtes_objekt(rechnung, stichtag) -> None:
    """Entscheidung F4 (erweitert 5c-0, Leerstand zaehlt wie steuerfrei): 'voll' nur fuer steuerpflichtig vermietete Flaechen.

    * Rechnung MIT Kostenverursacher: nur, wenn diese Einheit am Stichtag einen aktiven Mietvertrag mit Umsatzsteueroption
      hat (auch in einem sonst rein steuerpflichtigen Objekt; Einheit ohne Vertrag oder mit steuerfreiem Vertrag -> Fehler).
    * Rechnung OHNE Kostenverursacher (Gemeinkosten): nur, wenn ALLE Einheiten des Objekts am Stichtag einen aktiven Vertrag
      mit Option haben; jede leere oder steuerfrei vermietete Einheit -> Fehler. Hat das Objekt gar keine Einheiten, gibt es
      nichts Steuerfreies und es bleibt beim bisherigen Verhalten (erlaubt).
    Nur fuer 'voll' aufgerufen (``plane_vorsteuer``); 'nicht' und '' sind davon nie betroffen.
    """
    steuerpflichtig = _steuerpflichtige_einheit_ids(rechnung.objekt_id, stichtag)
    if rechnung.kostenverursacher_id:
        if rechnung.kostenverursacher_id in steuerpflichtig:
            return
        raise ValidationError(MSG_GEMISCHT)
    if _einheit_ids(rechnung.objekt_id) - steuerpflichtig:
        raise ValidationError(MSG_GEMISCHT + _zusatz_anteilig_moeglich())


def _warnung_abweichung(ust: Decimal, netto: Decimal, satz: Decimal, wo: str):
    """Warnung (kein Fehler), wenn die ausgewiesene USt um mehr als 0,05 EUR von netto x Satz abweicht (F12)."""
    erwartet = _runde(netto * satz / Decimal('100'))
    if abs(ust - erwartet) > UST_TOLERANZ:
        return (
            f'{wo}: Die ausgewiesene Umsatzsteuer {ust} weicht um mehr als {UST_TOLERANZ} € von Netto × Steuersatz '
            f'({netto} × {satz} % = {erwartet}) ab — bitte den Beleg prüfen.'
        )
    return None


def plane_vorsteuer(rechnung, stichtag, schluessel_sperren: bool = False) -> VorsteuerPlan:
    """Alle Pflichtpruefungen der Freigabe. Wirft ``ValidationError`` (einfacher String) oder liefert den Plan.

    ``schluessel_sperren=True`` (nur innerhalb der Freigabe-Transaktion): der Vorsteuerschluessel wird mit
    ``select_for_update`` gelesen, ein paralleles Ersetzen/Stornieren wartet bzw. wird danach als „kein Schluessel“ erkannt.

    * Objekt ohne Vorsteuerlogik (WEG, ZH/SEV ohne Steuer): 'voll' ist verboten; '' und 'nicht' bleiben wie bisher
      (keine weiteren Pflichten, keine 1576-Beine).
    * Objekt mit Vorsteuerlogik: Kennzeichen muss ausdruecklich 'voll', 'anteilig' oder 'nicht' sein (F15).
    * 'voll': Netto, Brutto und USt vorhanden und USt > 0, brutto = netto + USt hart; Splits mit Satz und USt je Position,
      0 <= USt <= Betrag, Summe der Split-USt = USt der Rechnung, Summe der Split-Betraege = Brutto; ohne Splits ein
      Steuersatz; F4 (gemischtes Objekt). Abweichung USt vs. Netto x Satz > 0,05 EUR ist nur eine Warnung.
    * 'anteilig' (Stufe 5c-2): zusaetzlich zu den Pflichten von 'voll' (gleiche Feld-/Split-/Warnungsregeln) nur zulaessig,
      wenn das Feature freigeschaltet ist, die Rechnung KEINEN Kostenverursacher hat (Gemeinkosten), das Objekt am Stichtag
      gemischt genutzt ist und fuer das Jahr des Stichtags (= Buchungsjahr der Freigabe) ein aktiver vorlaeufiger
      ``VorsteuerSchluessel`` existiert. Dessen Quote ist der Snapshot (``plan.quote``/``plan.schluessel``); abziehbar je
      Position ``berechne_abziehbare_vorsteuer`` (ROUND_DOWN, auch bei Gutschrift), Summe = ``plan.vorsteuer_betrag``.
    """
    kz = rechnung.vorsteuer_kz or KZ_KEINE
    aktiv = vorsteuer_aktiv(rechnung.objekt)
    brutto, netto, ust = rechnung.betrag_brutto, rechnung.betrag_netto, rechnung.ust_betrag

    if kz not in GUELTIGE_KZ:
        raise ValidationError(f'Ungültiges Vorsteuer-Kennzeichen „{kz}“.')
    if hat_vorsteuerabzug(kz) and not aktiv:
        raise ValidationError(MSG_NUR_USTOBJEKT)
    if aktiv and kz not in (KZ_VOLL, KZ_ANTEILIG, KZ_NICHT):
        raise ValidationError(MSG_KZ_PFLICHT)
    if kz == KZ_ANTEILIG:
        _pruefe_anteilig_zulaessig(rechnung, stichtag)
    if ust is not None:
        pruefe_vorsteuer_felder(rechnung.objekt, KZ_KEINE, ust, netto, brutto)   # USt >= 0 und brutto = netto + USt
    if not hat_vorsteuerabzug(kz):
        return VorsteuerPlan(kz=kz)

    if netto is None or ust is None:
        raise ValidationError('Für den Vorsteuerabzug werden Nettobetrag und USt-Betrag der Rechnung benötigt.')
    if ust <= 0:
        raise ValidationError(
            'Der USt-Betrag muss größer 0 sein, sonst „Kein Vorsteuerabzug“ wählen.'
        )
    if kz == KZ_VOLL:
        pruefe_gemischtes_objekt(rechnung, stichtag)

    plan = VorsteuerPlan(kz=kz, vorsteuer_betrag=ust)
    splits = list(rechnung.splits.order_by('position', 'id'))
    if splits:
        for s in splits:
            if s.ust_satz is None or s.ust_betrag is None:
                raise ValidationError(
                    f'Split-Position {s.position + 1}: Steuersatz und USt-Betrag sind für den Vorsteuerabzug Pflicht.'
                )
            if s.ust_betrag < 0 or s.ust_betrag > s.betrag:
                raise ValidationError(
                    f'Split-Position {s.position + 1}: Der USt-Betrag muss zwischen 0 und dem Positionsbetrag liegen.'
                )
        if sum((s.betrag for s in splits), _NULL) != brutto:
            raise ValidationError('Die Summe der Split-Positionen entspricht nicht dem Rechnungsbetrag.')
        if sum((s.ust_betrag for s in splits), _NULL) != ust:
            raise ValidationError(
                'Die Summe der Umsatzsteuer der Split-Positionen entspricht nicht dem USt-Betrag der Rechnung.'
            )
        for s in splits:
            warnung = _warnung_abweichung(s.ust_betrag, s.betrag - s.ust_betrag, s.ust_satz,
                                          f'Split-Position {s.position + 1}')
            if warnung:
                plan.warnungen.append(warnung)
    else:
        if rechnung.mwst_satz is None:
            raise ValidationError('Für den Vorsteuerabzug wird der Steuersatz der Rechnung benötigt.')
        warnung = _warnung_abweichung(ust, netto, rechnung.mwst_satz, 'Rechnung')
        if warnung:
            plan.warnungen.append(warnung)
    if kz == KZ_ANTEILIG:
        _berechne_anteilig(rechnung, plan, stichtag, schluessel_sperren)
    else:
        positionen = positionen_der_rechnung(rechnung)
        plan.ust_je_satz = ust_je_satz(positionen)
        plan.vst_je_position = [p.vst for p in positionen]
    return plan


def _pruefe_anteilig_zulaessig(rechnung, stichtag) -> None:
    """Zulaessigkeit von 'anteilig' ausser den Betragsfeldern: Feature, Gemeinkosten, gemischtes Objekt (in dieser Reihenfolge)."""
    from apps.buchhaltung.services.vorsteuer_schluessel_service import anteilig_freigeschaltet

    if not anteilig_freigeschaltet():
        raise ValidationError(MSG_ANTEILIG_FLAG_AUS)
    if rechnung.kostenverursacher_id:
        raise ValidationError(MSG_ANTEILIG_KOSTENVERURSACHER)
    if not ist_gemischtes_objekt(rechnung.objekt_id, stichtag):
        raise ValidationError(MSG_ANTEILIG_NUR_GEMISCHT)


def finde_vorlaeufigen_schluessel(objekt, jahr: int, sperren: bool = False):
    """Aktiver vorlaeufiger ``VorsteuerSchluessel`` des Objekts fuer das Jahr; fehlt er, ``ValidationError`` mit Hinweis.

    ``sperren=True`` liest die Zeile mit ``select_for_update`` (nur in einer Transaktion zulaessig)."""
    from apps.buchhaltung.services.vorsteuer_schluessel_service import aktiver_schluessel

    schluessel = aktiver_schluessel(objekt, jahr, 'vorlaeufig', sperren=sperren)
    if schluessel is None:
        raise ValidationError(
            f'Für „Vorsteuer anteilig“ ist kein vorläufiger Vorsteuerschlüssel für {jahr} festgestellt — '
            f'bitte zuerst den Vorsteuerschlüssel für {jahr} feststellen.'
        )
    return schluessel


def _berechne_anteilig(rechnung, plan: VorsteuerPlan, stichtag, schluessel_sperren: bool = False) -> None:
    """Quote-Snapshot aus dem aktiven vorlaeufigen Schluessel des Freigabejahres und abziehbare Vorsteuer je Position.

    Setzt ``plan.quote``, ``plan.schluessel``, ``plan.vst_je_position``, ``plan.ust_je_satz`` (je Satz Summe der
    abziehbaren Vorsteuer, nur > 0) und ``plan.vorsteuer_betrag`` (Summe der Positionen)."""
    schluessel = finde_vorlaeufigen_schluessel(rechnung.objekt, stichtag.year, sperren=schluessel_sperren)
    positionen = positionen_der_rechnung(rechnung, quote=schluessel.quote)
    plan.quote = schluessel.quote
    plan.schluessel = schluessel
    plan.vst_je_position = [p.vst for p in positionen]
    plan.vorsteuer_betrag = sum(plan.vst_je_position, _NULL)
    plan.ust_je_satz = vorsteuer_je_satz(positionen)


# ---------------------------------------------------------------------------
# Konto 1576 und Snapshot-Schutz
# ---------------------------------------------------------------------------

def finde_konto_vorsteuer(objekt_id, buchungsdatum):
    """Konto 1576 des Objekts STRIKT im Wirtschaftsjahr des Buchungsdatums; fehlt es, harter Fehler (nichts wird angelegt)."""
    from apps.konten.models import Konto

    konto = (
        Konto.objects.select_related('wirtschaftsjahr')
        .filter(wirtschaftsjahr__objekt_id=objekt_id, wirtschaftsjahr__jahr=buchungsdatum.year,
                kontonummer=KONTO_VORSTEUER)
        .first()
    )
    if konto is None:
        raise ValidationError(
            f'Konto {KONTO_VORSTEUER} (Vorsteuer) ist im Wirtschaftsjahr {buchungsdatum.year} des Objekts nicht '
            'angelegt — Buchung nicht möglich. Bitte den Kontenrahmen ergänzen.'
        )
    return konto


# Felder, die nach der Freigabe einer Rechnung mit Vorsteuerabzug nicht mehr geaendert werden duerfen.
FELDER_NACH_FREIGABE_FEST = (
    'vorsteuer_kz', 'ust_betrag', 'betrag_netto', 'betrag_brutto', 'mwst_satz', 'vorsteuer_quote', 'vorsteuer_schluessel_id',
)


def pruefe_vorsteuer_nach_freigabe_unveraendert(rechnung, neue_werte: dict) -> None:
    """Snapshot-Schutz: bei einer freigegebenen Rechnung mit 'voll'/'anteilig' duerfen die Vorsteuer-Felder nicht mehr geaendert werden.

    ``neue_werte`` = {feldname: neuer Wert}; verglichen wird mit dem Stand in der Datenbank.
    """
    if rechnung.pk is None or not rechnung.op_buchung_id:
        return
    from apps.rechnungen.models import Rechnung

    alt = Rechnung.objects.filter(pk=rechnung.pk).values('vorsteuer_kz', *FELDER_NACH_FREIGABE_FEST).first()
    if not alt:
        return
    if not hat_vorsteuerabzug(alt['vorsteuer_kz']):
        # Eine ohne Abzug freigegebene Rechnung hat weder 1576-Bein noch Quote/Snapshot: jeder nachtraegliche Wechsel auf
        # 'voll'/'anteilig' waere ein Bruch zwischen Kennzeichen und Buchungen. '' <-> 'nicht' bleibt erlaubt.
        if hat_vorsteuerabzug(neue_werte.get('vorsteuer_kz')):
            raise ValidationError(MSG_ABZUG_NACH_FREIGABE)
        return
    for feld, wert in neue_werte.items():
        if feld in FELDER_NACH_FREIGABE_FEST and alt[feld] != wert:
            raise ValidationError(
                'Die Rechnung ist mit Vorsteuerabzug freigegeben — Vorsteuerkennzeichen, Beträge und Steuersatz '
                'können nicht mehr geändert werden.'
            )


def vorsteuer_felder_fuer_entwurf(objekt, kz, ust_betrag, netto, brutto, datum):
    """Pruefung der Erfassungsfelder einer (noch nicht freigegebenen) Rechnung -> ``(vorsteuer_betrag, quote, schluessel)``.

    Wie ``pruefe_vorsteuer_felder``; bei 'anteilig' wird zusaetzlich das Feature geprueft und die Quote des aktiven
    vorlaeufigen Schluessels des Jahres von ``datum`` (Rechnungsdatum, sonst heute) als VORSCHAU gesetzt — die Datenbank
    verlangt bei 'anteilig' Quote und Schluessel. Die Quote kommt nie vom Client; die Freigabe rechnet mit dem Schluessel des
    Buchungsjahres neu und ueberschreibt die Vorschau. Fuer alle anderen Kennzeichen: ``(Betrag, None, None)``.
    """
    from apps.buchhaltung.services.vorsteuer_schluessel_service import anteilig_freigeschaltet

    if kz != KZ_ANTEILIG:
        return pruefe_vorsteuer_felder(objekt, kz, ust_betrag, netto, brutto), None, None
    if not anteilig_freigeschaltet():
        raise ValidationError(MSG_ANTEILIG_FLAG_AUS)
    if objekt is None:
        raise ValidationError('Für „Vorsteuer anteilig“ muss zuerst das Objekt der Rechnung gewählt werden.')
    if not vorsteuer_aktiv(objekt):
        raise ValidationError(MSG_NUR_USTOBJEKT)
    schluessel = finde_vorlaeufigen_schluessel(objekt, datum.year)
    betrag = pruefe_vorsteuer_felder(objekt, kz, ust_betrag, netto, brutto, quote=schluessel.quote)
    return betrag, schluessel.quote, schluessel


def ziehe_vorsteuer_im_entwurf_nach(rechnung) -> str:
    """Fuehrt Betrag/Quote/Schluessel eines Entwurfs mit 'voll'/'anteilig' nach geaenderten Rechnungsdaten nach (nur im Speicher).

    Fuer Pfade, die USt, Betraege, Objekt oder Datum nachtraeglich setzen (OCR-Wiederholung, manuelle Erfassung), ohne die
    Vorsteuer-Pruefung des Erfassungsformulars zu durchlaufen. Ist die Voraussetzung nicht mehr erfuellt (z.B. USt-Betrag
    fehlt, Schluessel fehlt), wird das Kennzeichen auf '' zurueckgesetzt (kein Abzug, Betrag 0, keine Quote) — statt die
    Datenbank-Bedingung zu verletzen oder falsch zu speichern. Rueckgabe: Hinweistext fuer das Verarbeitungslog, sonst ''.
    Unberuehrt bleiben '', 'nicht' und mit Abzug freigegebene Rechnungen (Snapshot). Gespeichert wird vom Aufrufer.
    """
    if not hat_vorsteuerabzug(rechnung.vorsteuer_kz):
        return ''
    if rechnung.op_buchung_id:
        return ''
    datum = rechnung.rechnungsdatum
    if isinstance(datum, str):                           # die manuelle Erfassung setzt das Datum noch als Text
        from django.utils.dateparse import parse_date
        datum = parse_date(datum[:10])
    try:
        (rechnung.vorsteuer_betrag, rechnung.vorsteuer_quote,
         rechnung.vorsteuer_schluessel) = vorsteuer_felder_fuer_entwurf(
            rechnung.objekt if rechnung.objekt_id else None, rechnung.vorsteuer_kz, rechnung.ust_betrag,
            rechnung.betrag_netto, rechnung.betrag_brutto, datum or date.today(),
        )
        return ''
    except ValidationError as exc:
        alt = rechnung.vorsteuer_kz
        rechnung.vorsteuer_kz = KZ_KEINE
        rechnung.vorsteuer_betrag = _NULL
        rechnung.vorsteuer_quote = None
        rechnung.vorsteuer_schluessel = None
        return (f'Vorsteuer-Kennzeichen „{alt}“ zurückgesetzt, weil die Voraussetzungen nach der Änderung nicht mehr '
                f'erfüllt sind: {" ".join(exc.messages)} Bitte in der Erfassung neu wählen.')


def ist_vorsteuer_freigegeben(rechnung) -> bool:
    """True, wenn die Rechnung 'voll'/'anteilig' (Vorsteuerabzug) ist UND bereits freigegeben (OP-Buchung oder Freigabe-Status)."""
    return hat_vorsteuerabzug(rechnung.vorsteuer_kz) and bool(
        rechnung.op_buchung_id or rechnung.status in STATUS_FREIGEGEBEN
    )


def pruefe_splits_aenderbar(rechnung) -> None:
    """Snapshot-Schutz der Split-Positionen: bei freigegebener 'voll'/'anteilig'-Rechnung duerfen sie nicht mehr geaendert/geloescht werden.

    Die Aufwandsbuchung bei der Zahlung rechnet mit ``split.betrag - split.ust_betrag``; geaenderte Splits wuerden sie
    gegenueber der gebuchten Freigabe verfaelschen. Alle anderen Rechnungen (''/'nicht', WEG, Altbestand): keine Sperre.
    """
    if ist_vorsteuer_freigegeben(rechnung):
        raise ValidationError(MSG_SPLITS_FEST)


def pruefe_split_ust_bereich(betrag, ust_betrag, position=None) -> None:
    """0 <= USt-Betrag <= Positionsbetrag (``position`` = 1-basierte Nummer fuer die Meldung, sonst ohne Praefix)."""
    if ust_betrag is None or Decimal('0') <= ust_betrag <= betrag:
        return
    raise ValidationError(MSG_SPLIT_UST_BEREICH if position is None else f'Split-Position {position}: {MSG_SPLIT_UST_BEREICH}')


def _optionale_dezimalzahl(wert, bezeichnung: str, position: int) -> Optional[Decimal]:
    """None/'' -> None; sonst auf Cent gerundete endliche Zahl, sonst ValidationError."""
    if wert in (None, ''):
        return None
    try:
        zahl = Decimal(str(wert))
    except ArithmeticError:        # InvalidOperation
        zahl = None
    if zahl is None or not zahl.is_finite():
        raise ValidationError(f'Split-Position {position}: Ungültiger Wert für {bezeichnung}.')
    return _runde(zahl)


def normalisiere_split_ust(position: int, betrag: Decimal, satz_roh, ust_roh):
    """Prueft/normalisiert Steuersatz und USt-Betrag einer Split-Position -> ``(satz, ust_betrag)``.

    Beide optional (leer -> None, dann keine Pruefung = Verhalten wie ohne USt-Angaben). Satz 0..100, USt-Betrag
    0..Positionsbetrag. ``position`` ist 1-basiert (nur fuer Meldungen).
    """
    satz = _optionale_dezimalzahl(satz_roh, 'den Steuersatz', position)
    ust = _optionale_dezimalzahl(ust_roh, 'den USt-Betrag', position)
    if satz is not None and not (Decimal('0') <= satz <= Decimal('100')):
        raise ValidationError(f'Split-Position {position}: Der Steuersatz muss zwischen 0 und 100 % liegen.')
    pruefe_split_ust_bereich(betrag, ust, position)
    return satz, ust


def pruefe_split_ust_summe(rechnung, ust_betraege) -> None:
    """Bei 'voll'/'anteilig' mit gesetztem Rechnungs-USt-Betrag und mindestens einer Split-USt muss die Summe passen (wie bei der Freigabe)."""
    if not hat_vorsteuerabzug(rechnung.vorsteuer_kz) or rechnung.ust_betrag is None:
        return
    if all(u is None for u in ust_betraege):
        return
    if sum((u or _NULL for u in ust_betraege), _NULL) != rechnung.ust_betrag:
        raise ValidationError(
            'Die Summe der Umsatzsteuer der Split-Positionen entspricht nicht dem USt-Betrag der Rechnung.'
        )
