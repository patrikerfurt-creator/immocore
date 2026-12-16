"""
Vorsteuer-Schluessel ZH/SEV (Stufe 5c-1, § 15 Abs. 4 UStG) — Auto-Quote, Feststellung, Versionierung. OHNE Buchungswirkung.

Dieses Modul stellt je Objekt/Jahr/Art eine Vorsteuer-Quote fest (``VorsteuerSchluessel``); es bucht selbst NICHTS (die
Eingangsrechnung mit ``vorsteuer_kz='anteilig'`` haelt die Quote bei der Freigabe als Snapshot fest, Stufe 5c-2; ein Schluessel,
auf den freigegebene Rechnungen verweisen, kann nicht mehr storniert, nur ersetzt werden). Alle Berechnungen sind rein lesend.

Aufbau (eine Funktion = eine Aufgabe):

* ``berechne_flaechenquote``       zeitanteilige Flaechenquote eines Objekts/Jahres (nur lesend) -> ``QuoteBerechnung``.
* ``vorschlag_vorlaeufige_quote``  Bestandteile eines Vorschlags fuer die vorlaeufige Quote (KEINE automatische Feststellung).
* ``stelle_schluessel_fest``       Feststellung (atomar, Objektzeilensperre); der bisher aktive Schluessel wird ``ersetzt``.
* ``storniere_schluessel``         Storno eines aktiven Schluessels (Pflichtgrund, Vorgaenger bleibt ``ersetzt``).
* ``aktiver_schluessel``           der aktive Schluessel zu (Objekt, Jahr, Art) oder None.
* ``anteilig_freigeschaltet``      Feature-Flag ``settings.VORSTEUER_ANTEILIG_AKTIV`` (Default AUS).
* ``pruefe_schluessel_unveraenderlich`` / ``pruefe_update_felder``  Unveraenderlichkeit (aus ``save``/``QuerySet.update``).

Fachregel der Flaechenquote: Quote = Summe(Flaeche x steuerpflichtige Tage) / Summe(Flaeche x Tage des Jahres) x 100, auf
2 Nachkommastellen ABGERUNDET (ROUND_DOWN). Einbezogen sind ALLE Einheiten des Objekts; Leerstand steht nur im Nenner.
Ein steuerpflichtiger Tag einer Einheit ist ein Kalendertag, an dem sie einen Mietvertrag mit Umsatzsteueroption hat UND
keinen zugleich laufenden Vertrag ohne Option (konservativ, wie ``vorsteuer_service._steuerpflichtige_einheit_ids``).
Die Flaeche kommt aus dem Verteilerschluessel ``vs_typ='flaeche'`` des Objekts (Wert des Jahres vor dem zeitlosen Wert
``wirtschaftsjahr=0``; nur ``beteiligt`` mit ``wert > 0``). Fehlt sie oder ist sie mehrdeutig, gibt es KEINE Auto-Quote
(``quote=None`` mit Hindernissen) — dann ist nur die manuelle Feststellung moeglich.

Modus ``ist``: tatsaechliche Vertragslage im Jahr (Tage-genau). Modus ``prognose``: Vertragslage an einem Stichtag
(Default: heute, auf das Jahr begrenzt = max(1.1.J, min(heute, 31.12.J)); konservativ, bereits beendete Vertraege zaehlen nicht), auf das GANZE Jahr fortgeschrieben (Option unveraendert, Vertrag gilt ganzjaehrig).

Fehlermeldungen sind einfache Strings (``ValidationError(str)``), damit die Views sie als Text ausgeben koennen.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, Decimal, InvalidOperation, localcontext
from typing import Optional

from django.core.exceptions import ValidationError
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

D = Decimal
_NULL = D('0.00')
_HUNDERT = D('100')
_QUOTE_STELLEN = D('0.01')
_TAGE_STELLEN = D('0.0001')

JAHR_MIN, JAHR_MAX = 2000, 2100
MIN_BEGRUENDUNG = 20

ARTEN = ('vorlaeufig', 'endgueltig')
MODUS_IST, MODUS_PROGNOSE = 'ist', 'prognose'
METHODE_AUTO = 'flaeche'
METHODEN_MANUELL = ('flaeche_manuell', 'umsatz', 'sonstig')
STATUS_AKTIV, STATUS_ERSETZT, STATUS_STORNIERT = 'aktiv', 'ersetzt', 'storniert'

MSG_NUR_USTOBJEKT = 'Vorsteuerlogik nur bei ZH/SEV mit Umsatzsteuer.'
MSG_FLAG_AUS = (
    'Vorsteuer-Aufteilung ist noch nicht freigeschaltet (VORSTEUER_ANTEILIG_AKTIV) — '
    'es kann nur eine Quote von 0,00 % festgestellt werden.'
)

# Inhalte, die nach der Anlage nie mehr geaendert werden (nur der Status wechselt aktiv -> ersetzt/storniert).
FELDER_FEST = (
    'objekt', 'jahr', 'art', 'herkunft', 'methode', 'quote', 'flaeche_steuerpflichtig_tage', 'flaeche_gesamt_tage',
    'grundlage', 'begruendung', 'ersetzt', 'festgestellt_am', 'erstellt_von',
)
_FELDNAMEN_FEST = frozenset(FELDER_FEST) | frozenset(f'{f}_id' for f in ('objekt', 'ersetzt', 'erstellt_von'))


class VorsteuerSchluesselKonflikt(ValidationError):
    """Zustandskonflikt (Schluessel ist nicht mehr aktiv): REST 409."""


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------

def _heute() -> date:
    """Heutiges Datum ueber den Miet-Service (zentral fuer Tests verschiebbar)."""
    from apps.buchhaltung.services import miet_sollstellung_service as ss_service
    return ss_service._heute()


def anteilig_freigeschaltet() -> bool:
    """True, wenn Quoten > 0 festgestellt werden duerfen (``settings.VORSTEUER_ANTEILIG_AKTIV``, Default AUS)."""
    return bool(getattr(settings, 'VORSTEUER_ANTEILIG_AKTIV', False))


def pruefe_jahr(jahr) -> int:
    if isinstance(jahr, bool) or not isinstance(jahr, int):
        raise ValidationError('Das Jahr muss eine ganze Zahl sein.')
    if not JAHR_MIN <= jahr <= JAHR_MAX:
        raise ValidationError(f'Das Jahr muss zwischen {JAHR_MIN} und {JAHR_MAX} liegen.')
    return jahr


def _pruefe_art(art) -> str:
    if art not in ARTEN:
        raise ValidationError(f'Ungültige Art „{art}“ (erlaubt: vorlaeufig, endgueltig).')
    return art


# ---------------------------------------------------------------------------
# Intervallrechnung (Tage als Ordinalzahlen, geschlossene Intervalle)
# ---------------------------------------------------------------------------

def _vereinige(intervalle) -> list:
    """Sortiert und fasst ueberlappende/aneinandergrenzende Intervalle ``(von, bis)`` zusammen."""
    ergebnis: list = []
    for von, bis in sorted(intervalle):
        if ergebnis and von <= ergebnis[-1][1] + 1:
            if bis > ergebnis[-1][1]:
                ergebnis[-1] = (ergebnis[-1][0], bis)
        else:
            ergebnis.append((von, bis))
    return ergebnis


def _ziehe_ab(a: list, b: list) -> list:
    """``a`` minus ``b`` (beide bereits vereinigt)."""
    ergebnis = []
    for von, bis in a:
        start = von
        for b_von, b_bis in b:
            if b_bis < start or b_von > bis:
                continue
            if b_von > start:
                ergebnis.append((start, b_von - 1))
            start = max(start, b_bis + 1)
            if start > bis:
                break
        if start <= bis:
            ergebnis.append((start, bis))
    return ergebnis


def _zaehle_tage(intervalle: list) -> int:
    return sum(bis - von + 1 for von, bis in intervalle)


def _beschneide(beginn: date, ende: Optional[date], jahr_von: date, jahr_bis: date):
    """Vertragszeitraum auf das Jahr begrenzt als Ordinal-Intervall oder None."""
    start = max(beginn, jahr_von)
    stop = jahr_bis if ende is None else min(ende, jahr_bis)
    return (start.toordinal(), stop.toordinal()) if start <= stop else None


# ---------------------------------------------------------------------------
# Berechnung der Flaechenquote
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class QuoteBerechnung:
    """Ergebnis der Flaechenquote (nur lesend). ``quote=None`` heisst: keine Auto-Quote (siehe ``hindernisse``)."""
    jahr: int
    modus: str
    stichtag: Optional[date]
    quote: Optional[Decimal]
    flaeche_steuerpflichtig_tage: Optional[Decimal]
    flaeche_gesamt_tage: Optional[Decimal]
    einheiten: tuple = ()
    hindernisse: tuple = ()
    hinweise: tuple = ()
    flaechenschluessel: Optional[dict] = None

    @property
    def berechenbar(self) -> bool:
        return self.quote is not None

    def grundlage(self) -> dict:
        """JSON-faehiger Snapshot (Texte statt Decimal/date), wie er im ``VorsteuerSchluessel`` gespeichert wird."""
        return {
            'jahr': self.jahr,
            'berechnungsmodus': self.modus,
            'stichtag': self.stichtag.isoformat() if self.stichtag else None,
            'flaechenschluessel': self.flaechenschluessel,
            'einheiten': [dict(e) for e in self.einheiten],
            'hinweise': list(self.hinweise),
        }

    def als_dict(self) -> dict:
        return {
            'jahr': self.jahr, 'modus': self.modus, 'stichtag': self.stichtag.isoformat() if self.stichtag else None,
            'quote': None if self.quote is None else str(self.quote),
            'flaeche_steuerpflichtig_tage': (
                None if self.flaeche_steuerpflichtig_tage is None else str(self.flaeche_steuerpflichtig_tage)),
            'flaeche_gesamt_tage': None if self.flaeche_gesamt_tage is None else str(self.flaeche_gesamt_tage),
            'berechenbar': self.berechenbar,
            'flaechenschluessel': self.flaechenschluessel,
            'einheiten': [dict(e) for e in self.einheiten],
            'hindernisse': list(self.hindernisse), 'hinweise': list(self.hinweise),
        }


def _flaechen(objekt, jahr: int):
    """-> (Flaechenschluessel-Info oder None, {einheit_id: (flaeche, quelle)}, Hindernisse).

    Hindernisse: kein oder mehrere (aktive) Flaechenschluessel. Je Einheit gilt der Wert des Jahres vor dem zeitlosen
    (``wirtschaftsjahr=0``); nur ``beteiligt`` mit ``wert > 0`` zaehlt.
    """
    from apps.objekte.models import Verteilerschluessel, VerteilerschluesselWert

    schluessel = list(Verteilerschluessel.objects.filter(objekt=objekt, vs_typ='flaeche', aktiv=True).order_by('schluessel', 'bezeichnung'))
    if not schluessel:
        return None, {}, ['Das Objekt hat keinen Verteilerschlüssel vom Typ „Fläche“ — keine automatische Quote möglich.']
    if len(schluessel) > 1:
        namen = ', '.join(f'{s.schluessel} {s.bezeichnung}'.strip() for s in schluessel)
        return None, {}, [
            f'Das Objekt hat mehrere Flächenschlüssel ({namen}) — keine automatische Quote möglich (Schlüssel nicht eindeutig).'
        ]
    vs = schluessel[0]
    info = {'id': str(vs.pk), 'schluessel': vs.schluessel, 'bezeichnung': vs.bezeichnung}
    werte = VerteilerschluesselWert.objects.filter(
        schluessel=vs, wirtschaftsjahr__in=(jahr, 0), beteiligt=True, wert__gt=0,
    )
    je_einheit: dict = {}
    for w in werte:
        quelle = 'jahr' if w.wirtschaftsjahr == jahr else 'zeitlos'
        if w.einheit_id not in je_einheit or quelle == 'jahr':
            je_einheit[w.einheit_id] = (w.wert, quelle)
    return info, je_einheit, []


def _vertraege_ist(objekt_id, jahr_von: date, jahr_bis: date) -> dict:
    """{einheit_id: [Vertragszeile]} aller Vertraege des Objekts, die das Jahr beruehren (Beginn/Ende ueberlappen)."""
    from apps.personen.models import Mietvertrag

    zeilen = (
        Mietvertrag.objects.filter(einheit__objekt_id=objekt_id, beginn__lte=jahr_bis)
        .filter(Q(ende__isnull=True) | Q(ende__gte=jahr_von))
        .values('id', 'einheit_id', 'beginn', 'ende', 'umsatzsteuer_option')
    )
    je_einheit: dict = {}
    for z in zeilen:
        je_einheit.setdefault(z['einheit_id'], []).append(z)
    return je_einheit


def _vertraege_prognose(objekt_id, stichtag: date) -> dict:
    """{einheit_id: [Vertragszeile]} der Vertraege, die am Stichtag aktiv sind (wie der Sollstellungslauf)."""
    from apps.rechnungen.services.vorsteuer_service import _aktive_vertraege

    zeilen = _aktive_vertraege(objekt_id, stichtag).values('id', 'einheit_id', 'beginn', 'ende', 'umsatzsteuer_option')
    je_einheit: dict = {}
    for z in zeilen:
        je_einheit.setdefault(z['einheit_id'], []).append(z)
    return je_einheit


def _steuerpflichtige_tage_ist(vertraege: list, jahr_von: date, jahr_bis: date) -> int:
    """Tage des Jahres mit Option-Vertrag und OHNE zugleich laufenden Vertrag ohne Option."""
    mit, ohne = [], []
    for v in vertraege:
        iv = _beschneide(v['beginn'], v['ende'], jahr_von, jahr_bis)
        if iv is not None:
            (mit if v['umsatzsteuer_option'] else ohne).append(iv)
    return _zaehle_tage(_ziehe_ab(_vereinige(mit), _vereinige(ohne)))


def _steuerpflichtige_tage_prognose(vertraege: list, tage_jahr: int) -> int:
    """Alle Tage des Jahres, wenn am Stichtag ein Option-Vertrag und kein Vertrag ohne Option aktiv ist, sonst 0."""
    mit = any(v['umsatzsteuer_option'] for v in vertraege)
    ohne = any(not v['umsatzsteuer_option'] for v in vertraege)
    return tage_jahr if mit and not ohne else 0


def _einheit_zeile(einheit, flaeche, quelle, steuer_tage: int, tage_jahr: int, vertraege: list) -> dict:
    return {
        'einheit_id': str(einheit.pk),
        'einheit_nr': einheit.einheit_nr,
        'flaechennummer': einheit.flaechennummer,
        'flaeche': None if flaeche is None else str(flaeche),
        'flaeche_quelle': quelle,
        'steuerpflichtige_tage': steuer_tage,
        'tage': tage_jahr,
        'vertrag_ids': sorted(str(v['id']) for v in vertraege),
    }


def _hinweise(modus: str, stichtag: Optional[date], jahr: int, zeilen: list, vertraege_je_einheit: dict) -> list:
    hinweise = []
    if modus == MODUS_PROGNOSE:
        hinweise.append(
            f'Prognose: Vertragslage am {stichtag:%d.%m.%Y} (Option unverändert, Verträge gelten ganzjährig) '
            f'auf das gesamte Jahr {jahr} fortgeschrieben.'
        )
    elif jahr >= _heute().year:
        hinweise.append(f'Das Jahr {jahr} ist noch nicht abgelaufen — die Ist-Quote ist vorläufig und ändert sich mit der Vertragslage.')
    ohne_pflicht = [z for z in zeilen if z['steuerpflichtige_tage'] == 0]
    if ohne_pflicht:
        hinweise.append(
            f'{len(ohne_pflicht)} Einheit(en) ohne steuerpflichtige Tage (Leerstand oder steuerfrei vermietet) '
            'zählen nur im Nenner (konservativ; steuerliche Behandlung des Leerstands mit dem Steuerberater klären).'
        )
    gemischt = [
        z for z in zeilen
        if any(not v['umsatzsteuer_option'] for v in vertraege_je_einheit.get(z['einheit_id'], []))
        and any(v['umsatzsteuer_option'] for v in vertraege_je_einheit.get(z['einheit_id'], []))
    ]
    if gemischt:
        hinweise.append(
            f'{len(gemischt)} Einheit(en) mit Verträgen mit und ohne Umsatzsteueroption: Tage mit gleichzeitig '
            'laufendem steuerfreiem Vertrag zählen nicht als steuerpflichtig.'
        )
    return hinweise


def standard_stichtag(jahr: int) -> date:
    """Default-Stichtag der Prognose: heute (injizierbar ueber ``_heute``), auf das Jahr begrenzt.

    ``max(1.1.jahr, min(heute, 31.12.jahr))``: laufendes Jahr -> heute; Zukunftsjahr -> 1. Januar; Vorjahr -> 31. Dezember.
    Konservativ: am Stichtag bereits beendete Vertraege zaehlen in der Prognose nicht mit."""
    return max(date(jahr, 1, 1), min(_heute(), date(jahr, 12, 31)))


def berechne_flaechenquote(objekt, jahr: int, modus: str = MODUS_IST, stichtag: Optional[date] = None) -> QuoteBerechnung:
    """Zeitanteilige Flaechenquote (Prozent, ROUND_DOWN auf 2 Nachkommastellen) — NUR LESEND, keine Buchungswirkung.

    Siehe Modul-Docstring. ``modus='prognose'`` nutzt ``stichtag`` (Default: heute, begrenzt auf das Jahr, siehe ``standard_stichtag``); bei ``'ist'`` wird er
    ignoriert. Hindernisse (kein/mehrere Flaechenschluessel, Einheit ohne Flaechenwert, Flaeche gesamt 0) fuehren zu
    ``quote=None``; die Einheiten-Grundlage wird soweit moeglich trotzdem geliefert.
    """
    from apps.objekte.models import Einheit

    jahr = pruefe_jahr(jahr)
    if modus not in (MODUS_IST, MODUS_PROGNOSE):
        raise ValidationError(f'Ungültiger Berechnungsmodus „{modus}“ (erlaubt: ist, prognose).')
    if modus == MODUS_PROGNOSE:
        stichtag = stichtag or standard_stichtag(jahr)
    else:
        stichtag = None
    jahr_von, jahr_bis = date(jahr, 1, 1), date(jahr, 12, 31)
    tage_jahr = (jahr_bis - jahr_von).days + 1

    schluessel_info, flaechen, hindernisse = _flaechen(objekt, jahr)
    einheiten = list(Einheit.objects.filter(objekt=objekt).order_by('flaechennummer', 'einheit_nr', 'id'))
    vertraege = (
        _vertraege_prognose(objekt.pk, stichtag) if modus == MODUS_PROGNOSE
        else _vertraege_ist(objekt.pk, jahr_von, jahr_bis)
    )

    zeilen: list = []
    vertraege_je_zeile: dict = {}
    summe_pflicht = summe_gesamt = _NULL
    fehlende = []
    for e in einheiten:
        vs = vertraege.get(e.pk, [])
        steuer_tage = (
            _steuerpflichtige_tage_prognose(vs, tage_jahr) if modus == MODUS_PROGNOSE
            else _steuerpflichtige_tage_ist(vs, jahr_von, jahr_bis)
        )
        flaeche, quelle = flaechen.get(e.pk, (None, None))
        zeile = _einheit_zeile(e, flaeche, quelle, steuer_tage, tage_jahr, vs)
        zeilen.append(zeile)
        vertraege_je_zeile[zeile['einheit_id']] = vs
        if flaeche is None:
            fehlende.append(e)
        else:
            summe_pflicht += flaeche * steuer_tage
            summe_gesamt += flaeche * tage_jahr

    if schluessel_info is not None:
        if not einheiten:
            hindernisse.append('Das Objekt hat keine Einheiten — keine automatische Quote möglich.')
        if fehlende:
            namen = ', '.join(e.flaechennummer or e.einheit_nr for e in fehlende)
            hindernisse.append(
                f'Für {len(fehlende)} Einheit(en) fehlt ein Flächenwert im Flächenschlüssel oder er ist 0 ({namen}) — '
                'keine automatische Quote möglich.'
            )
        elif einheiten and summe_gesamt <= 0:
            hindernisse.append('Die Summe der Flächen ist 0 — keine automatische Quote möglich.')

    hinweise = _hinweise(modus, stichtag, jahr, zeilen, vertraege_je_zeile)
    if hindernisse:
        return QuoteBerechnung(
            jahr, modus, stichtag, None, None, None, tuple(zeilen), tuple(hindernisse), tuple(hinweise), schluessel_info,
        )
    with localcontext() as ctx:
        ctx.prec = 60
        quote = (summe_pflicht * _HUNDERT / summe_gesamt).quantize(_QUOTE_STELLEN, rounding=ROUND_DOWN)
    return QuoteBerechnung(
        jahr, modus, stichtag, quote, summe_pflicht.quantize(_TAGE_STELLEN), summe_gesamt.quantize(_TAGE_STELLEN),
        tuple(zeilen), (), tuple(hinweise), schluessel_info,
    )


# ---------------------------------------------------------------------------
# Abfragen und Vorschlag
# ---------------------------------------------------------------------------

def aktiver_schluessel(objekt, jahr: int, art: str = 'vorlaeufig', sperren: bool = False):
    """Der aktive ``VorsteuerSchluessel`` zu (Objekt, Jahr, Art) oder None; ``sperren=True``: ``select_for_update`` (in Transaktion)."""
    from apps.buchhaltung.models import VorsteuerSchluessel

    qs = VorsteuerSchluessel.objects.select_for_update() if sperren else VorsteuerSchluessel.objects
    return qs.filter(objekt=objekt, jahr=jahr, art=art, status=STATUS_AKTIV).first()


@dataclass(frozen=True)
class VorlaeufigerVorschlag:
    """Bestandteile eines Vorschlags fuer die vorlaeufige Quote; ``vorschlag`` ist nur ein Vorschlag (keine Feststellung)."""
    prognose: QuoteBerechnung
    vorjahr_endquote: Optional[Decimal]
    vorschlag: Optional[Decimal]

    def als_dict(self) -> dict:
        return {
            'prognose_quote': None if self.prognose.quote is None else str(self.prognose.quote),
            'vorjahr_endquote': None if self.vorjahr_endquote is None else str(self.vorjahr_endquote),
            'vorschlag': None if self.vorschlag is None else str(self.vorschlag),
        }


def vorschlag_vorlaeufige_quote(objekt, jahr: int, stichtag: Optional[date] = None) -> VorlaeufigerVorschlag:
    """Prognose-Quote, Endquote des Vorjahres (aktiver ``endgueltig``-Schluessel) und konservatives Minimum der vorhandenen.

    Stellt NICHTS fest (ob eine vorlaeufige Quote zulaessig ist, ist beim Steuerberater offen, Frage A6)."""
    jahr = pruefe_jahr(jahr)
    prognose = berechne_flaechenquote(objekt, jahr, MODUS_PROGNOSE, stichtag)
    vorjahr = aktiver_schluessel(objekt, jahr - 1, 'endgueltig')
    vorjahr_quote = vorjahr.quote if vorjahr is not None else None
    vorhandene = [q for q in (prognose.quote, vorjahr_quote) if q is not None]
    return VorlaeufigerVorschlag(prognose, vorjahr_quote, min(vorhandene) if vorhandene else None)


# ---------------------------------------------------------------------------
# Feststellung
# ---------------------------------------------------------------------------

def feststellung_hindernisse(objekt, jahr: int, art: str) -> list:
    """Gruende, die eine Feststellung unabhaengig von der Quote verhindern (Objektart, 'endgueltig' vor Jahresende)."""
    from apps.rechnungen.services.vorsteuer_service import vorsteuer_aktiv

    hindernisse = []
    if not vorsteuer_aktiv(objekt):
        hindernisse.append(MSG_NUR_USTOBJEKT)
    if art == 'endgueltig' and jahr >= _heute().year:
        hindernisse.append(
            f'Ein endgültiger Schlüssel kann erst nach Ablauf des Jahres {jahr} festgestellt werden '
            f'(erst ab 01.01.{jahr + 1}).'
        )
    return hindernisse


def _lese_quote(quote) -> Decimal:
    """Manuell uebergebene Quote -> Decimal mit hoechstens 2 Nachkommastellen im Bereich 0..100, sonst ValidationError."""
    if isinstance(quote, bool) or quote is None or (isinstance(quote, str) and not quote.strip()):
        raise ValidationError('Bei einem manuellen Schlüssel ist die Quote erforderlich.')
    try:
        wert = D(str(quote).strip().replace(',', '.')) if isinstance(quote, str) else D(str(quote))
    except InvalidOperation:
        raise ValidationError(f'Ungültige Quote „{quote}“.')
    if not wert.is_finite():
        raise ValidationError(f'Ungültige Quote „{quote}“.')
    if not _NULL <= wert <= _HUNDERT:
        raise ValidationError('Die Quote muss zwischen 0,00 und 100,00 % liegen.')
    if wert != wert.quantize(_QUOTE_STELLEN, rounding=ROUND_DOWN):
        raise ValidationError('Die Quote darf höchstens 2 Nachkommastellen haben.')
    return wert.quantize(_QUOTE_STELLEN)


def _manuelle_felder(methode: str, quote, begruendung: str) -> Decimal:
    if methode not in METHODEN_MANUELL:
        raise ValidationError(
            f'Ungültige Methode „{methode}“ (erlaubt: flaeche = automatisch, flaeche_manuell, umsatz, sonstig).'
        )
    wert = _lese_quote(quote)
    if len(begruendung) < MIN_BEGRUENDUNG:
        raise ValidationError(
            f'Bei einem manuellen Schlüssel ist eine Begründung mit mindestens {MIN_BEGRUENDUNG} Zeichen erforderlich.'
        )
    return wert


def _auto_berechnung(objekt, jahr: int, art: str, quote, stichtag) -> QuoteBerechnung:
    """Serverseitige Neuberechnung (vorlaeufig -> Prognose, endgueltig -> Ist); Hindernisse -> ValidationError."""
    if quote is not None and not (isinstance(quote, str) and not quote.strip()):
        raise ValidationError(
            'Bei der automatischen Berechnung (Methode „flaeche“) darf keine Quote übergeben werden — '
            'sie wird serverseitig berechnet. Für eine eigene Quote bitte eine manuelle Methode mit Begründung wählen.'
        )
    modus = MODUS_PROGNOSE if art == 'vorlaeufig' else MODUS_IST
    berechnung = berechne_flaechenquote(objekt, jahr, modus, stichtag)
    if not berechnung.berechenbar:
        raise ValidationError('Die automatische Quote kann nicht berechnet werden: ' + ' '.join(berechnung.hindernisse))
    return berechnung


def _sperre_objekt(objekt_id):
    """Sperrt die Objektzeile (FOR NO KEY UPDATE, wie bei der Voranmeldung)."""
    from apps.objekte.models import Objekt

    return Objekt.objects.select_for_update(no_key=True).get(pk=objekt_id)


def _pruefe_kein_aktiver_ausgleich(objekt, jahr: int, art: str, ersetzen: bool) -> None:
    """Jahresausgleich (Stufe 5c-4b): der ENDGUELTIGE Schluessel (Objekt, Jahr) ist die Grundlage eines verbuchten Jahresausgleichs und
    deshalb bei verbuchtem Ausgleich weder ersetzbar noch stornierbar (``VorsteuerSchluesselKonflikt``, REST 409). Der vorlaeufige
    Schluessel bleibt frei aenderbar (bereits freigegebene Rechnungen behalten ihren Snapshot).
    Aufruf nach dem Sperren der Objektzeile (serialisiert gegen das Verbuchen/Stornieren des Ausgleichs)."""
    if art != 'endgueltig':
        return
    from apps.buchhaltung.services.vorsteuer_ausgleich_service import aktiver_ausgleich

    ausgleich = aktiver_ausgleich(objekt, jahr)
    if ausgleich is not None:
        was, weg = ('ersetzt', 'neu feststellen') if ersetzen else ('storniert', 'stornieren')
        raise VorsteuerSchluesselKonflikt(
            f'Der endgültige Schlüssel {jahr} kann nicht {was} werden: Für {jahr} ist ein Vorsteuer-Jahresausgleich verbucht '
            f'(Quote {ausgleich.quote_endgueltig} %). Weg: Ausgleich {jahr} stornieren → Schlüssel {weg} → Ausgleich {jahr} neu verbuchen.'
        )


@transaction.atomic
def stelle_schluessel_fest(objekt, jahr: int, art: str, methode: str, user, quote=None, begruendung: str = '',
                           stichtag: Optional[date] = None):
    """Stellt den Vorsteuer-Schluessel fest (atomar, Objektzeilensperre) und ersetzt den bisher aktiven gleicher Art.

    * ``methode='flaeche'`` (automatisch): ``quote`` MUSS leer sein; die Quote wird serverseitig berechnet
      (``art='vorlaeufig'`` -> Prognose, ``'endgueltig'`` -> Ist); Hindernisse -> ``ValidationError``.
    * ``methode`` in flaeche_manuell/umsatz/sonstig (manuell): ``quote`` Pflicht (0..100, 2 Nachkommastellen),
      ``begruendung`` mindestens 20 Zeichen (nach strip).
    * ``art='endgueltig'`` nur fuer abgelaufene Jahre; Jahr 2000..2100; Objekt ZH/SEV mit Umsatzsteuer.
    * Flag ``VORSTEUER_ANTEILIG_AKTIV`` AUS: nur Quote 0,00 (jede Art/Herkunft), sonst ``ValidationError``.
    Ersetzen eines endgueltigen Schluessels (Objekt, Jahr) ist bei verbuchtem Jahresausgleich gesperrt (``VorsteuerSchluesselKonflikt``,
    Stufe 5c-4b); der vorlaeufige Schluessel bleibt ersetzbar.
    ``stichtag`` wirkt nur bei der Prognose (Default ``standard_stichtag``: heute, auf das Jahr begrenzt). Keine Buchungswirkung. Rueckgabe: der neue Schluessel.
    """
    from apps.buchhaltung.models import VorsteuerSchluessel

    jahr = pruefe_jahr(jahr)
    _pruefe_art(art)
    begruendung = begruendung.strip() if isinstance(begruendung, str) else ''
    objekt = _sperre_objekt(objekt.pk)
    hindernisse = feststellung_hindernisse(objekt, jahr, art)
    if hindernisse:
        raise ValidationError(' '.join(hindernisse))
    _pruefe_kein_aktiver_ausgleich(objekt, jahr, art, ersetzen=True)

    if methode == METHODE_AUTO:
        berechnung = _auto_berechnung(objekt, jahr, art, quote, stichtag)
        herkunft, wert, grundlage = 'auto', berechnung.quote, berechnung.grundlage()
        summen = (berechnung.flaeche_steuerpflichtig_tage, berechnung.flaeche_gesamt_tage)
    else:
        herkunft, wert, grundlage, summen = 'manuell', _manuelle_felder(methode, quote, begruendung), {}, (None, None)

    if wert > 0 and not anteilig_freigeschaltet():
        raise ValidationError(MSG_FLAG_AUS)

    bisher = (
        VorsteuerSchluessel.objects.select_for_update()
        .filter(objekt=objekt, jahr=jahr, art=art, status=STATUS_AKTIV).first()
    )
    if bisher is not None:
        bisher.status = STATUS_ERSETZT
        bisher.save(update_fields=['status'])
    return VorsteuerSchluessel.objects.create(
        objekt=objekt, jahr=jahr, art=art, herkunft=herkunft, methode=methode, quote=wert,
        flaeche_steuerpflichtig_tage=summen[0], flaeche_gesamt_tage=summen[1], grundlage=grundlage,
        begruendung=begruendung, status=STATUS_AKTIV, ersetzt=bisher, festgestellt_am=_heute(), erstellt_von=user,
    )


# ---------------------------------------------------------------------------
# Storno
# ---------------------------------------------------------------------------

MSG_RECHNUNGEN_VERWEISEN = (
    'Der Schlüssel kann nicht storniert werden: Rechnungen verweisen darauf (Quote-Snapshot der Freigabe). '
    'Bitte einen neuen Schlüssel feststellen — der bisherige wird dabei ersetzt, die bereits freigegebenen Rechnungen '
    'behalten ihre Quote (ersetzen statt stornieren).'
)


def _pruefe_keine_rechnung_verweist(schluessel) -> None:
    """Ein Schluessel, auf den eine FREIGEGEBENE Eingangsrechnung verweist, darf nicht storniert werden (REST 409).

    Massgeblich ist ``Rechnung.vorsteuer_schluessel`` mit gesetzter OP-Buchung (Freigabe; auch Rechnungen, deren Freigabe
    storniert wurde, bleiben als Beleg der Quote bestehen). Entwuerfe zaehlen nicht: ihre Quote/ihr Schluessel ist nur eine
    Vorschau, die die Freigabe neu setzt. Ersetzen bleibt immer erlaubt (alte Rechnungen behalten ihren Snapshot)."""
    from apps.rechnungen.models import Rechnung

    if Rechnung.objects.filter(vorsteuer_schluessel=schluessel, op_buchung__isnull=False).exists():
        raise VorsteuerSchluesselKonflikt(MSG_RECHNUNGEN_VERWEISEN)


@transaction.atomic
def storniere_schluessel(schluessel, grund: str, user):
    """Storniert einen AKTIVEN Schluessel (Pflichtgrund). Der Vorgaenger bleibt ``ersetzt`` (keine Reaktivierung).

    Nicht (mehr) aktiv -> ``VorsteuerSchluesselKonflikt`` (REST 409); ebenso ein endgueltiger Schluessel, auf dem ein verbuchter Jahresausgleich
    beruht (Stufe 5c-4b). Keine Buchungswirkung."""
    from apps.buchhaltung.models import VorsteuerSchluessel

    grund = grund.strip() if isinstance(grund, str) else ''
    if not grund:
        raise ValidationError('Für das Storno ist eine Begründung erforderlich.')
    objekt = _sperre_objekt(schluessel.objekt_id)
    aktuell = VorsteuerSchluessel.objects.select_for_update().get(pk=schluessel.pk)
    if aktuell.status != STATUS_AKTIV:
        raise VorsteuerSchluesselKonflikt(
            f'Der Schlüssel ist nicht aktiv (Status „{aktuell.status}“) und kann nicht storniert werden.'
        )
    _pruefe_kein_aktiver_ausgleich(objekt, aktuell.jahr, aktuell.art, ersetzen=False)
    _pruefe_keine_rechnung_verweist(aktuell)
    aktuell.status = STATUS_STORNIERT
    aktuell.storno_grund = grund
    aktuell.storniert_von = user
    aktuell.storniert_am = timezone.now()
    aktuell.save(update_fields=['status', 'storno_grund', 'storniert_von', 'storniert_am'])
    return aktuell


# ---------------------------------------------------------------------------
# Unveraenderlichkeit (Aufruf aus Modell-save und QuerySet.update — expliziter Service-Aufruf, kein Signal)
# ---------------------------------------------------------------------------

MSG_UNVERAENDERLICH = (
    'Ein festgestellter Vorsteuer-Schlüssel kann nicht geändert werden — bitte einen neuen Schlüssel feststellen '
    '(der bisherige wird dabei ersetzt) oder den aktiven Schlüssel stornieren.'
)


def pruefe_schluessel_unveraenderlich(schluessel) -> None:
    """Wirft ``ValidationError``, wenn ein bereits gespeicherter Schluessel inhaltlich geaendert wird.

    Erlaubt ist nur der Statuswechsel ``aktiv`` -> ``ersetzt``/``storniert`` (samt Stornofeldern). Neuanlagen sind frei."""
    from apps.buchhaltung.models import VorsteuerSchluessel

    if schluessel._state.adding:
        return
    alt = VorsteuerSchluessel.objects.filter(pk=schluessel.pk).first()
    if alt is None:
        return
    for name in FELDER_FEST:
        feld = schluessel._meta.get_field(name)
        neu = feld.to_python(getattr(schluessel, feld.attname))
        if neu != getattr(alt, feld.attname):
            raise ValidationError(MSG_UNVERAENDERLICH)
    if alt.status != STATUS_AKTIV and schluessel.status != alt.status:
        raise ValidationError('Ein ersetzter oder stornierter Schlüssel ändert seinen Status nicht mehr.')


def pruefe_update_felder(werte: dict) -> None:
    """Sperrt ``QuerySet.update``/``bulk_update`` auf inhaltliche Felder; ``status`` nur auf ersetzt/storniert."""
    for name, wert in werte.items():
        if name in _FELDNAMEN_FEST:
            raise ValidationError(MSG_UNVERAENDERLICH)
        if name == 'status' and wert not in (STATUS_ERSETZT, STATUS_STORNIERT):
            raise ValidationError(MSG_UNVERAENDERLICH)
