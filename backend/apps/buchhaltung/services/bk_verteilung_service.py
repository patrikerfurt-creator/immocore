"""Betriebskostenabrechnung Mieter (Phase 6b-2): Verteilung einer Kostenposition auf die Nutzungsabschnitte - reine Berechnung, keine Buchung.

Zweistufig (Design Abschnitt 2):

1. Gesamtmenge je Schluessel: ``flaeche``/``mea``/``direkt`` (und ``verbrauch`` mit Schluesselwerten) lesen die Werte je Einheit ueber
   ``alle_werte_und_gesamt`` (nur ``beteiligt``; wirtschaftsjahr 0 = zeitlos, jahresspezifisch ueberschreibt). ``einheiten`` zaehlt jede Einheit
   des Objekts mit 1. ``personen`` rechnet in Personentagen (Leerstand zaehlt mit ``Objekt.bk_leerstand_personen``).
2. Anteil je Abschnitt tagegenau: ``Einheitswert x Abschnittstage / Zeitraumtage / Gesamtmenge`` (Anfangs- und Endtag zaehlen); beim
   Personenschluessel ``Personentage des Abschnitts / Summe der Personentage``.

Alle Anteile sind exakte Bruchzahlen (``fractions.Fraction``). Die Betraege werden CENT-GENAU nach dem Verfahren des groessten Rests auf die
Abschnitte verteilt (``restcent_verteilung``): je Kostenposition und je Betragsart (netto, brutto) ist die Summe aller Abschnittsbetraege
(Mieter + Vermieter) exakt der Positionsbetrag. Gleichstand beim Rest entscheidet der stabile Sortierschluessel des Abschnitts
(Einheit-Nr., Einheit-ID, Beginn, Vertrags-ID) - in der Vorschau gibt es noch keine Abschnitts-IDs.

Zum Vermieter gehoeren: Leerstandsabschnitte, Abschnitte von Vertraegen ohne Umlagemodell 'abrechnung' (Pauschale/keine) und Abschnitte, deren
Vertrag die Kostenart nicht vereinbart hat (``ist_kostenart_vereinbart``). Das ist ein reiner Ausweis (``summe_vermieteranteil``), keine Buchung.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Any, Optional

from apps.objekte.models import Verteilerschluessel

from .bk_stammdaten_service import ART_ZU_VS_TYP, _werte_fehler
from .jahresabrechnung.verteilerschluessel_service import alle_werte_und_gesamt

D0 = Decimal('0.00')
_CENT = Decimal('0.01')
WERT_SCHLUESSEL = ('flaeche', 'mea', 'direkt', 'verbrauch')     # brauchen Schluesselwerte je Einheit


# ---------------------------------------------------------------------------
# Restcent (groesster Rest)
# ---------------------------------------------------------------------------

def restcent_verteilung(betrag: Decimal, anteile: dict[Any, Fraction]) -> dict[Any, Decimal]:
    """Verteilt ``betrag`` (Cent-genau, ggf. negativ) nach exakten ``anteile`` (Summe genau 1) nach dem Verfahren des groessten Rests.

    Jeder Schluessel bekommt zunaechst den abgerundeten Cent-Anteil; die uebrigen Cents gehen an die groessten Reste, bei Gleichstand an den
    kleinsten Schluessel (Sortierreihenfolge). Die Summe der Ergebnisse ist immer genau ``betrag``. Gibt Decimal mit 2 Nachkommastellen zurueck.
    """
    if sum(anteile.values(), Fraction(0)) != 1:
        raise ValueError('Die Anteile muessen sich exakt zu 1 summieren.')
    cent = int((betrag * 100).to_integral_value())
    vorzeichen = -1 if cent < 0 else 1
    gesamt = abs(cent)
    quoten = {k: Fraction(gesamt) * a for k, a in anteile.items()}
    boden = {k: q.numerator // q.denominator for k, q in quoten.items()}
    rest = gesamt - sum(boden.values())
    nach_rest = sorted(quoten, key=lambda k: (-(quoten[k] - boden[k]), k))
    for k in nach_rest[:rest]:
        boden[k] += 1
    return {k: (Decimal(vorzeichen * c) / 100).quantize(_CENT) for k, c in boden.items()}


# ---------------------------------------------------------------------------
# Vereinbarte Kostenarten
# ---------------------------------------------------------------------------

def ist_kostenart_vereinbart(vertrag, kostenart) -> bool:
    """True, wenn die Kostenart auf diesen Vertrag umgelegt werden darf (Umlagemodell 'abrechnung' vorausgesetzt).

    * Wohnraum (und noch nicht bestaetigte Art): keine Gewerbe-Zusatzarten (``wohnraum_zulaessig`` False / ``gewerbe_zusatz``).
    * Gewerbe-Zusatzarten (Verwaltung, Instandhaltung Gemeinschaftsflaechen): nur bei ausdruecklich angehakter Kostenart (``bk_kostenarten``);
      ``bk_alle_betrkv`` deckt sie NICHT ab.
    * Alle anderen Kostenarten (BetrKV § 2): ``bk_alle_betrkv`` oder in ``bk_kostenarten``.
    """
    if vertrag.bk_umlage_modell != 'abrechnung':
        return False
    angehakt = kostenart.pk in {k.pk for k in vertrag.bk_kostenarten.all()}
    gewerbe = vertrag.mietverhaeltnis_art == 'gewerbe'
    if kostenart.gewerbe_zusatz or not kostenart.wohnraum_zulaessig:
        return gewerbe and angehakt
    return vertrag.bk_alle_betrkv or angehakt


def vermieter_grund(abschnitt, kostenart) -> Optional[str]:
    """Warum der Anteil dieses Abschnitts beim Vermieter bleibt; None = Mieter traegt ihn."""
    if abschnitt.mietvertrag is None:
        return 'leerstand'
    if abschnitt.mietvertrag.bk_umlage_modell != 'abrechnung':
        return 'kein_umlagemodell'
    if not ist_kostenart_vereinbart(abschnitt.mietvertrag, kostenart):
        return 'kostenart_nicht_vereinbart'
    return None


# ---------------------------------------------------------------------------
# Verteilerschluessel der Position
# ---------------------------------------------------------------------------

def schluessel_der_position(objekt, position, zuordnungen: dict) -> Optional[Verteilerschluessel]:
    """Der Verteilerschluessel der Position (nur fuer flaeche/mea/direkt/verbrauch).

    1. Die am Stichtag gueltige Zuordnung des Kontos (``zuordnungen``) mit Verteilerschluessel passender Art;
    2. sonst (manuelle Positionen) der einzige aktive Verteilerschluessel des Objekts mit dem zur Art passenden ``vs_typ``;
    3. sonst None (Hindernis ``schluessel_fehlt``) - es wird nie geraten.
    """
    erforderlich = ART_ZU_VS_TYP.get(position.schluessel)
    zuordnung = zuordnungen.get(position.kontonummer) if position.kontonummer else None
    if zuordnung is not None and zuordnung.verteilerschluessel_id and zuordnung.verteilerschluessel.vs_typ == erforderlich:
        return zuordnung.verteilerschluessel
    treffer = list(Verteilerschluessel.objects.filter(objekt=objekt, vs_typ=erforderlich, aktiv=True).order_by('schluessel')[:2])
    return treffer[0] if len(treffer) == 1 else None


@dataclass
class Schluesselwerte:
    """Werte je Einheit (Fraction) und Gesamtmenge eines Schluessels (Cache je Verteilerschluessel)."""
    je_einheit: dict
    gesamt: Fraction
    fehler: Optional[str] = None


def lade_schluesselwerte(objekt, wj, vs) -> Schluesselwerte:
    """Liest die Werte je Einheit (``alle_werte_und_gesamt``); Luecken/Fehler stehen in ``fehler`` (Hindernis ``schluessel_werte``)."""
    meldung = _werte_fehler(objekt, wj, vs)
    if meldung:
        return Schluesselwerte({}, Fraction(0), meldung)
    werte, gesamt = alle_werte_und_gesamt(vs.schluessel, objekt, wj)
    return Schluesselwerte({e: Fraction(w) for e, w in werte.items()}, Fraction(gesamt))


def einheiten_werte(einheiten) -> Schluesselwerte:
    """Schluessel 'einheiten': jede Einheit des Objekts zaehlt gleich (1)."""
    return Schluesselwerte({e.pk: Fraction(1) for e in einheiten}, Fraction(len(einheiten)))


# ---------------------------------------------------------------------------
# Gewichte und Verteilung
# ---------------------------------------------------------------------------

def gewichte_je_abschnitt(art: str, abschnitte: list, werte: Optional[Schluesselwerte], zeitraum_tage: int) -> list[Fraction]:
    """Gewicht je Abschnitt: Personentage (``personen``) bzw. Einheitswert x Abschnittstage / Zeitraumtage. Einheiten ohne Wert: 0."""
    if art == 'personen':
        return [Fraction(a.personen * a.tage) for a in abschnitte]
    return [werte.je_einheit.get(a.einheit.pk, Fraction(0)) * Fraction(a.tage, zeitraum_tage) for a in abschnitte]


def sortierschluessel(abschnitt) -> tuple:
    """Stabiler Sortierschluessel eines Abschnitts (Einheit-Nr., Einheit-ID, Beginn, Vertrags-ID; Leerstand = '')."""
    return (abschnitt.einheit.einheit_nr, str(abschnitt.einheit.pk), abschnitt.von.isoformat(),
            str(abschnitt.mietvertrag.pk) if abschnitt.mietvertrag is not None else '')


@dataclass
class VertragsAnteil:
    """Anteil eines Vertrags an einer Kostenposition (-> ``MietBKMieterposition``)."""
    wert_nutzer: Decimal = Decimal('0')
    wert_gesamt: Decimal = Decimal('0')
    tage: int = 0
    anteil: Decimal = Decimal('0')
    betrag_netto: Decimal = D0
    betrag_brutto: Decimal = D0


@dataclass
class PositionsVerteilung:
    """Ergebnis der Verteilung einer Kostenposition."""
    position_id: Any
    je_vertrag: dict = field(default_factory=dict)            # mietvertrag_id -> VertragsAnteil (nur Vertraege, die die Kostenart tragen)
    vermieter: dict = field(default_factory=dict)             # grund -> {'netto': Decimal, 'brutto': Decimal}
    hinweise: list = field(default_factory=list)              # Hindernisse (dann ``verteilt`` False) und Warnungen dieser Position
    verteilt: bool = True

    @property
    def vermieter_netto(self) -> Decimal:
        return sum((v['netto'] for v in self.vermieter.values()), D0)

    @property
    def vermieter_brutto(self) -> Decimal:
        return sum((v['brutto'] for v in self.vermieter.values()), D0)


def _dezimal(wert: Fraction, stellen: int) -> Decimal:
    """Fraction -> Decimal mit ``stellen`` Nachkommastellen (HALF_UP)."""
    from decimal import ROUND_HALF_UP, localcontext
    with localcontext() as ctx:
        ctx.prec = 60
        return (Decimal(wert.numerator) / Decimal(wert.denominator)).quantize(Decimal(1).scaleb(-stellen), rounding=ROUND_HALF_UP)


def verteile_nach_gewichten(position, kostenart, abschnitte: list, gewichte: list[Fraction], wert_gesamt: Fraction) -> PositionsVerteilung:
    """Verteilt Netto- und Bruttobetrag der Position cent-genau auf die Abschnitte und fasst je Vertrag bzw. Vermieter zusammen.

    ``abschnitte`` und ``gewichte`` sind gleich lang; die Anteile sind ``gewicht / Summe der Gewichte`` (Summe = 1, exakt).
    ``wert_gesamt`` ist nur die Anzeige-Bezugsgroesse (Gesamtmenge des Schluessels bzw. Summe der Personentage).
    """
    ergebnis = PositionsVerteilung(position_id=position.pk)
    summe = sum(gewichte, Fraction(0))
    if not abschnitte or not summe:
        ergebnis.verteilt = False
        return ergebnis
    reihenfolge = sorted(range(len(abschnitte)), key=lambda i: sortierschluessel(abschnitte[i]))
    schluessel = {i: n for n, i in enumerate(reihenfolge)}                  # Rang = stabile Gleichstandsregel
    anteile = {schluessel[i]: gewichte[i] / summe for i in range(len(abschnitte))}
    netto = restcent_verteilung(position.betrag_netto, anteile)
    brutto = restcent_verteilung(position.betrag_brutto, anteile)
    gewicht_je_vertrag: dict = {}
    for i, a in enumerate(abschnitte):
        n, b = netto[schluessel[i]], brutto[schluessel[i]]
        grund = vermieter_grund(a, kostenart)
        if grund is not None:
            eintrag = ergebnis.vermieter.setdefault(grund, {'netto': D0, 'brutto': D0})
            eintrag['netto'] += n
            eintrag['brutto'] += b
            continue
        v = ergebnis.je_vertrag.setdefault(a.mietvertrag.pk, VertragsAnteil(wert_gesamt=_dezimal(wert_gesamt, 6)))
        v.tage += a.tage
        v.betrag_netto += n
        v.betrag_brutto += b
        gewicht_je_vertrag[a.mietvertrag.pk] = gewicht_je_vertrag.get(a.mietvertrag.pk, Fraction(0)) + gewichte[i]
    for vertrag_id, v in ergebnis.je_vertrag.items():
        v.wert_nutzer = _dezimal(gewicht_je_vertrag[vertrag_id], 6)
        v.anteil = _dezimal(gewicht_je_vertrag[vertrag_id] / summe, 10)
    return ergebnis
