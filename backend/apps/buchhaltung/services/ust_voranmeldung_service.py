"""
Umsatzsteuer-Voranmeldung ZH/SEV (Stufe 5a-1) — AUSWERTUNG, rein lesend.

Dieses Modul schreibt nichts: keine Buchung, kein Modell, keine Migration (das Verbuchen liegt in
``ust_voranmeldung_verbuchen_service``). Es wertet das Hauptbuch
(``Buchung``) eines oder mehrerer Mietobjekte fuer einen Voranmeldungszeitraum aus und liefert die
Zahlen der Umsatzsteuer-Voranmeldung als BEITRAG der Objekte (kein ELSTER, keine Gesamt-UStVA des
Unternehmers: es gibt kein Modell "Steuerpflichtiger"; mehrere Objekte werden nur summiert).

Aufbau (eine Funktion = eine Aufgabe):

* ``werte_aus``                  Einstieg: prueft Eingaben, liest, klassifiziert, stimmt ab -> ``UStAuswertung``.
* ``ust_voranmeldung_csv``       CSV-Text (Semikolon, Betraege mit Komma; ohne BOM) einer Auswertung.

Datenquelle und Klassifikation (Design 5a, Abschnitt 1)
-------------------------------------------------------
Alle ``Buchung`` der Objekte mit Buchungsdatum im Zeitraum und ``status != 'entwurf'``, OHNE die Verrechnungsbuchungen
einer verbuchten Voranmeldung (``ust_voranmeldung`` gesetzt; sonst waere die Auswertung nach dem Verbuchen
gegenlaeufig). NICHT
``exclude(status='storniert')``: Miet-Stornos setzen das Original nicht auf 'storniert', und der generische
Storno (BuchungViewSet.stornieren) setzt es zwar, kopiert aber den Steuerschluessel nicht. Jeder Storno
saldiert sich ueber seine Gegenbuchung (Beine vertauscht, Datum des Stornos). Eine Gegenbuchung ohne eigenen
Steuerschluessel erbt Schluessel und Satz ihres Originals (``storno_von``).

Vorzeichen: es gibt keine negativen Betraege. Am Sachkonto-Bein (das andere Bein ist das Personenkonto mit
``soll_konto``/``haben_konto`` = None): Haben = +, Soll = -. Das USt-Konto (1776 bzw. das ``ust_konto`` der
Sollstellungspositionen) liefert die Umsatzsteuer, jedes andere Sachkonto die Bemessungsgrundlage;
gruppiert wird nach (steuer_kz, ust_satz).

Vorsteuer (Stufe 5b-2): Kz 66 = Soll minus Haben der 1576-Beine mit Steuerschluessel ``vorsteuer`` (Eingangsrechnungen mit
Vorsteuerabzug: Freigabe, Skonto-Korrektur, Gutschrift, Storno; Gegenbuchungen erben den Schluessel und saldieren sich).
Auch die Berichtigungsbeine eines Vorsteuer-Jahresausgleichs (Stufe 5c-4b; ``vorsteuer_ausgleich`` statt ``eingangsrechnung``, Buchungsdatum 31.12.)
tragen den Schluessel ``vorsteuer`` und gehen in Kz 66 ein; ihr Aufwandsbein zaehlt nicht (7b/Herkunft 3 kennen sie als Nebenbuch, 7g stimmt sie ab).
Diese Beine zaehlen weder als USt (1776) noch als Bemessungsgrundlage. Kz 83 = USt - Kz 66. Abstimmungen 7a-7g (nur 7a sperrt
das Verbuchen; 7e/7g Warnung, 7f Hinweis) siehe ``_abstimmungen_vorsteuer``.

BK-Abrechnung Mieter (Stufe 6c-4): Nachzahlung (BA 017) und Erstattung (BA 018, ``MietZahlung quelle='bk_erstattung'``) laufen unveraendert durch die Kennzahlen
(Erloes 41610 und USt 1776 mit Schluessel ust_pflichtig bzw. ust_frei_4_12). Zusaetzlich: je Kennzahl eine Zeile ``art='davon'`` „davon BK-Abrechnung“ (Kennzahlen selbst
unveraendert; offene Fragen S8/S9), und die USt-Beine einer BK-GUTSCHRIFT zaehlen NICHT in die Abstimmung 4b (sie haben ``miet_zahlung``, aber keine Zuordnung),
sondern in die eigene Abstimmung 4d (gegen ``MietBKMieterabrechnung.buchung_ust``). Eine Gegenbuchung (Storno, BA 098) zaehlt ueber die BA ihres Originals mit.

Zeitliche Zuordnung (kein eigener Periodenschluessel): maßgeblich ist das Buchungsdatum — bei der
Soll-Methode ``leistung_von`` der Sollstellung, bei der Ist-Methode Zahlungs- bzw. Verrechnungsdatum
(Lastschrift: Faelligkeit), bei Stornos/Ruecklastschriften das Datum der Gegenbuchung.
"""
from __future__ import annotations

import csv
import io
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Optional

from django.core.exceptions import ValidationError

from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services.miet_sollstellung_service import KONTO_UST, MIETOBJEKT_TYPEN, monatsende

D = Decimal
_CENT = D('0.01')
_NULL = D('0.00')
_HUNDERT = D('100')

KONTO_VORSTEUER = '1576'

STEUER_KZ_PFLICHTIG = 'ust_pflichtig'
STEUER_KZ_FREI = 'ust_frei_4_12'
STEUER_KZ_NICHT_STEUERBAR = ss_service.STEUER_KZ_NICHT_STEUERBAR
STEUER_KZ_VORSTEUER = 'vorsteuer'
_BEKANNTE_SCHLUESSEL = ('', STEUER_KZ_PFLICHTIG, STEUER_KZ_FREI, STEUER_KZ_NICHT_STEUERBAR, STEUER_KZ_VORSTEUER)

# Aufwandskonten der Mietobjekte (gleiche Konvention wie im Rechnungs-Modul/E-Banking): 50000-55999.
_AUFWANDSKONTO_REGEX = r'^5[0-5][0-9]{3}$'

STATUS_OK, STATUS_WARNUNG, STATUS_FEHLER = 'ok', 'warnung', 'fehler'

# ---------------------------------------------------------------------------
# Kennzahlen-Zuordnung (Kz) — gegen das UStVA-Formular des Anmeldejahres pruefen!
# ---------------------------------------------------------------------------
# Kz-Zuordnung: gegen UStVA-Formular des Anmeldejahres prüfen.
# Die Kennzahlen aendern sich von Jahr zu Jahr geringfuegig (Formular-Version). Diese Tabelle ist die
# EINZIGE Stelle im Code, die Kz-Nummern kennt; vor jeder Nutzung fuer ein neues Anmeldejahr
# gegen UStVA-Formular des Anmeldejahres prüfen (Steuerberater / BMF).
KZ_BMG_SATZ = {D('19'): '81', D('7'): '86'}          # Bemessungsgrundlage (volle Euro) je Steuersatz
KZ_ANDERE_SAETZE = '35/36'                            # 35 = Bemessungsgrundlage, 36 = Steuer (andere Saetze)
KZ_STEUERFREI = '48'                                  # steuerfreie Umsaetze ohne Vorsteuerabzug (§ 4 Nr. 12 UStG)
KZ_VORSTEUER = '66'                                   # Vorsteuerbetraege aus Rechnungen anderer Unternehmer
KZ_VERBLEIBEND = '83'                                 # verbleibende USt-Vorauszahlung (hier: Beitrag des Objekts)
KZ_BEZEICHNUNG = {
    '81': 'Lieferungen und sonstige Leistungen zu 19 % (Bemessungsgrundlage)',
    '86': 'Lieferungen und sonstige Leistungen zu 7 % (Bemessungsgrundlage)',
    KZ_ANDERE_SAETZE: 'Lieferungen und sonstige Leistungen zu anderen Steuersätzen (Bemessungsgrundlage / Steuer)',
    KZ_STEUERFREI: 'Steuerfreie Umsätze ohne Vorsteuerabzug (§ 4 Nr. 12 UStG, Vermietung)',
    KZ_VORSTEUER: 'Abziehbare Vorsteuerbeträge aus Rechnungen anderer Unternehmer',
    KZ_VERBLEIBEND: 'Beitrag des Objekts zur verbleibenden USt-Vorauszahlung (USt - Vorsteuer)',
}

HINWEIS_KZ_FORMULAR = (
    'Die Kennzahlen-Zuordnung (Kz 81, 86, 35/36, 48, 66, 83) ist in der Konstanten-Tabelle des Service hinterlegt '
    'und vor Nutzung gegen das UStVA-Formular des Anmeldejahres zu prüfen.'
)
HINWEIS_KZ66 = (
    'Vorsteuer (Kz 66) enthält nur die Vorsteuer aus Eingangsrechnungen mit Vorsteuerabzug (Freigabe, Skonto-Korrektur, '
    'Gutschrift, Storno); bei „Vorsteuer anteilig“ (§ 15 Abs. 4 UStG) nur den nach der Quote abziehbaren Anteil. '
    'NICHT enthalten: Direktaufwand ohne Rechnung (E-Banking/Journal) und Wohnungskostenzuschüsse (WKZ) — auch in '
    'gemischt genutzten Objekten ohne anteiligen Abzug, Vorsteuer nach § 13b UStG, Einfuhrumsatzsteuer, der nicht '
    'abziehbare Anteil anteiliger Rechnungen und Rechnungen mit „Kein Vorsteuerabzug“ (auch Gemeinkosten in gemischt '
    'genutzten Objekten).'
)
HINWEIS_VORSTEUER_EINFUEHRUNG = (
    'Vorsteuer wird ab Einführung der Stufe 5b aus Eingangsrechnungen mit Vorsteuerabzug erfasst; '
    'für Zeiträume davor ist Kz 66 unvollständig.'
)
HINWEIS_KZ83 = (
    'Kz 83 ist nur der Beitrag dieses Objekts (Umsatzsteuer abzüglich erfasster Vorsteuer). Die Gesamt-Voranmeldung '
    'des Unternehmers (weitere Umsätze, Vorsteuer aus anderen Quellen, Sondervorauszahlung) ist hier nicht abgebildet.'
)
HINWEIS_13B = (
    'Umsätze und Vorsteuer nach § 13b UStG (Leistungsempfänger schuldet die Steuer; u. a. Kz 46/47, 84/85, 67) '
    'werden nicht ermittelt.'
)
HINWEIS_KZ39 = (
    'Dauerfristverlängerung: Kz 39 (Anrechnung der Sondervorauszahlung) wird nicht ermittelt; ob eine '
    'Dauerfristverlängerung besteht, ist im System nicht hinterlegt.'
)
HINWEIS_J2 = 'rechtlich ungeklärt (J2, Steuerberater)'
HINWEIS_J2_TEXT = (
    'Rechnerische Umsatzsteuer auf Vorauszahlungen und Guthaben steuerpflichtiger Verträge zum Stichtag. Sie ist '
    f'NICHT in den Kennzahlen enthalten — {HINWEIS_J2}.'
)
HINWEIS_PARAGRAPH_20 = (
    'Ist-Versteuerung (§ 20 UStG): die Voraussetzungen (Antrag/Genehmigung bzw. gesetzliche Grenzen) sind '
    'Sache des Unternehmers und werden hier nicht geprüft.'
)
OFFENE_FRAGEN_STEUERBERATER = (
    'S1: Gehört der Altbestand eines Saldovortrags (steuerfrei) im Zahlungsmonat in Kz 48?',
    'S2: Wird das Storno einer Sollstellung (Soll-Versteuerung) im Zeitraum des Stornos oder des Ursprungs berücksichtigt?',
    'S3: Wird die Umsatzsteuer-Minderung einer Rücklastschrift (Ist-Versteuerung) im Zeitraum des Rücklastschrift-Datums gemeldet?',
    'S4: Entsteht die Ist-USt einer Lastschrift zum Fälligkeitsdatum oder zur Gutschrift (J10)?',
    'S5: Sind Nebenforderungen (Mahngebühr, Verzugszinsen, Rücklastschriftgebühr) nicht steuerbar (M15)?',
    'S6: Gehören steuerfreie Umsätze von Objekten „ohne Steuer“ desselben Unternehmers in Kz 48?',
    'S7: Gehört die Umsatzsteuer auf den Altbestand eines Saldovortrags steuerpflichtiger Verträge (Ist-Objekt: erst bei '
    'Zahlung, im Zahlungsmonat, anteilig, mit dem Satz zum Leistungszeitpunkt; Soll-Objekt: bereits angemeldet, keine '
    'erneute USt) wie gebucht in Kz 81/86 bzw. 35/36 — und ist die Zeile „davon Saldovortrag“ korrekt?',
    'J2: Entsteht Umsatzsteuer schon auf Vorauszahlungen/Guthaben (Ist) bzw. auf Zahlungen vor Leistungsbeginn (Soll)?',
    'S8: Entsteht die Umsatzsteuer einer BK-Nachzahlung (Soll-Versteuerung) im Voranmeldungszeitraum des Abrechnungsdatums D (und nicht im Zeitraum der Leistung)?',
    'S9: Wird die Umsatzsteuer einer BK-Erstattung (Gutschrift) auch bei Ist-Versteuerung zum Abrechnungsdatum D gemindert (und nicht erst bei der Auszahlung/Verrechnung)?',
)


# ---------------------------------------------------------------------------
# Ergebnis
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class UStZeile:
    """Eine Zeile der Auswertung. ``art``: 'kennzahl' | 'davon' | 'beitrag' | 'info'.

    ``bemessungsgrundlage`` ist bei Kennzahlen auf volle Euro abgerundet (wie im Formular),
    ``bemessungsgrundlage_exakt`` die Cent-Summe. ``steuer`` ist die GEBUCHTE Umsatzsteuer (Cent);
    ``steuer_elster`` die aus der abgerundeten Bemessungsgrundlage gerechnete Steuer (nur Information).
    """
    kz: str
    bezeichnung: str
    art: str
    bemessungsgrundlage: Optional[Decimal]
    bemessungsgrundlage_exakt: Optional[Decimal]
    steuer: Optional[Decimal]
    steuer_elster: Optional[Decimal]
    ust_satz: Optional[Decimal]
    quelle: str


@dataclass(frozen=True)
class UStAbstimmung:
    """Ergebnis einer Abstimmung. ``nummer`` 1-5 (6 = Nachmeldungen, nur bei verbuchter Voranmeldung; 7 = Vorsteuer,
    Kennungen 7a-7g); ``status``: ok|warnung|fehler (7d und 7f sind reine Hinweise: Status ``ok``, Text beginnt mit
    „Hinweis:“)."""
    nummer: int
    kennung: str
    titel: str
    status: str
    text: str
    betrag: Optional[Decimal] = None


@dataclass(frozen=True)
class UStJ2Zeile:
    """Rechnerische USt auf Vorauszahlung/Guthaben je Vertrag (Hinweisblock J2, nicht in den Kennzahlen)."""
    objekt_id: object
    objekt: str
    mietvertrag_id: object
    vertragsnummer: str
    mieter: str
    art: str                    # 'guthaben' | 'vorauszahlung_kuenftige_sollstellung'
    ust_satz: Decimal
    brutto: Decimal
    rechnerische_ust: Decimal


@dataclass(frozen=True)
class UStJ2Block:
    """J2-Hinweisblock (Option A): Ist und Soll getrennt, je Vertrag, Stichtag = Ende des Zeitraums."""
    stichtag: date
    hinweis: str
    ist: tuple
    soll: tuple
    summe_ust_ist: Decimal
    summe_ust_soll: Decimal


@dataclass(frozen=True)
class UStNachmeldung:
    """Eintrag der Nachmeldungs-Abstimmung (6): Abweichung zu einer bereits verbuchten Voranmeldung (nur Warnung).

    ``art``: 'buchung' (steuerrelevante Buchung im Zeitraum, erst NACH der Verbuchung entstanden — nur ueber Altwege
    moeglich, die harte Sperre verhindert sie) | 'abweichung' (Neuberechnung weicht vom Snapshot der Voranmeldung ab).
    """
    va_id: object
    zeitraum_von: date
    zeitraum_bis: date
    art: str
    text: str
    betrag: Optional[Decimal] = None
    buchung_id: object = None


@dataclass(frozen=True)
class UStAuswertung:
    """Ergebnis von ``werte_aus`` (unveraenderlich)."""
    objekte: tuple
    von: date
    bis: date
    zeitraum_art: str                       # 'monat' | 'quartal'
    zeilen: tuple
    abstimmungen: tuple
    nachmeldungen: tuple                    # Abstimmung 6: UStNachmeldung je Abweichung zu verbuchten Voranmeldungen
    j2: UStJ2Block
    hinweise: tuple
    warnungen: tuple
    offene_fragen: tuple
    frist: date                             # Abgabefrist 10. Folgemonat (nur Anzeige)
    frist_dauerfristverlaengerung: date     # +1 Monat (nur Anzeige)

    def als_dict(self) -> dict:
        """Dict mit Decimal-/date-Werten (die REST-Schicht serialisiert)."""
        return _tupel_zu_listen(asdict(self))


def _tupel_zu_listen(wert):
    if isinstance(wert, dict):
        return {k: _tupel_zu_listen(v) for k, v in wert.items()}
    if isinstance(wert, (list, tuple)):
        return [_tupel_zu_listen(v) for v in wert]
    return wert


# ---------------------------------------------------------------------------
# Kleine Helfer
# ---------------------------------------------------------------------------

def _auf_cent(betrag: Decimal) -> Decimal:
    return betrag.quantize(_CENT, rounding=ROUND_HALF_UP)


def _volle_euro(betrag: Decimal) -> Decimal:
    """Auf volle Euro abgerundet (Richtung 0), als Betrag mit zwei Nachkommastellen."""
    return betrag.to_integral_value(rounding=ROUND_DOWN).quantize(_CENT)


def _satz_text(satz: Optional[Decimal]) -> str:
    return 'ohne Satz' if satz is None else f'{satz.normalize():f} %'


def _satz_reihenfolge(satz: Optional[Decimal]) -> tuple:
    """19 % (Kz 81) zuerst, dann 7 % (Kz 86), dann die uebrigen Saetze aufsteigend, ohne Satz zuletzt."""
    if satz is None:
        return (3, D('0'))
    return ({D('19'): 0, D('7'): 1}.get(satz, 2), satz)


def _kz_fuer_satz(satz: Optional[Decimal]) -> str:
    return KZ_BMG_SATZ.get(satz, KZ_ANDERE_SAETZE) if satz is not None else KZ_ANDERE_SAETZE


def _naechster_monatserster(tag: date) -> date:
    return date(tag.year + (tag.month == 12), tag.month % 12 + 1, 1)


# ---------------------------------------------------------------------------
# Eingaben pruefen
# ---------------------------------------------------------------------------

def _pruefe_objekte(objekte) -> list:
    """Dedupliziert, nur ZH/SEV (WEG -> Fehler), mindestens ein Objekt."""
    gesehen, ergebnis = set(), []
    for objekt in objekte or ():
        if objekt.pk in gesehen:
            continue
        gesehen.add(objekt.pk)
        if objekt.objekt_typ not in MIETOBJEKT_TYPEN:
            raise ValidationError(
                f'Die Umsatzsteuer-Voranmeldung gibt es nur für ZH- und SEV-Objekte — '
                f'„{objekt.bezeichnung}“ ist ein WEG-Objekt.'
            )
        ergebnis.append(objekt)
    if not ergebnis:
        raise ValidationError('Mindestens ein Objekt ist erforderlich.')
    return ergebnis


def _pruefe_zeitraum(von, bis) -> str:
    """Monat oder Kalenderquartal (Monatserster bis Monatsletzter, ein Jahr); liefert 'monat' | 'quartal'."""
    if not isinstance(von, date) or not isinstance(bis, date):
        raise ValidationError('von und bis müssen Datumswerte sein.')
    if von.day != 1:
        raise ValidationError('Der Zeitraum muss mit einem Monatsersten beginnen (von).')
    if bis != monatsende(bis):
        raise ValidationError('Der Zeitraum muss mit einem Monatsletzten enden (bis).')
    if bis < von:
        raise ValidationError('bis darf nicht vor von liegen.')
    if von.year != bis.year:
        raise ValidationError('Der Zeitraum darf den Jahreswechsel nicht überschreiten (Monat oder Quartal eines Kalenderjahres).')
    monate = bis.month - von.month + 1
    if monate == 1:
        return 'monat'
    if monate == 3 and von.month in (1, 4, 7, 10):
        return 'quartal'
    raise ValidationError(
        'Der Zeitraum muss ein Kalendermonat oder ein Kalenderquartal sein '
        '(Jan–Mär, Apr–Jun, Jul–Sep, Okt–Dez).'
    )


def _ust_kontonummern(objekte) -> frozenset:
    """1776 plus die USt-Konten der Sollstellungspositionen dieser Objekte."""
    from apps.buchhaltung.models import MietSollstellungPosition

    nummern = set(
        MietSollstellungPosition.objects.filter(sollstellung__objekt__in=objekte, ust_konto__isnull=False)
        .values_list('ust_konto__kontonummer', flat=True).distinct()
    )
    nummern.add(KONTO_UST)
    return frozenset(nummern)


# ---------------------------------------------------------------------------
# Klassifikation der Buchungen
# ---------------------------------------------------------------------------

@dataclass
class _Summen:
    """Sammelstand der Klassifikation (intern, veraenderlich)."""
    bmg: dict = field(default_factory=dict)             # (steuer_kz, satz) -> Betrag
    ust: dict = field(default_factory=dict)             # satz -> gebuchte USt (nur ust_pflichtig)
    ust_n: dict = field(default_factory=dict)           # satz -> Anzahl USt-Buchungen
    ust_gesamt: Decimal = _NULL                         # gesamte Bewegung auf USt-Konten
    ust_ohne_schluessel: Decimal = _NULL
    ust_ohne_schluessel_n: int = 0
    vorsteuer_1576: Decimal = _NULL                     # GESAMTE Bewegung auf 1576 (Haben +), mit und ohne Schluessel
    vorsteuer_mit_schluessel: Decimal = _NULL           # davon Beine von Buchungen mit Schluessel 'vorsteuer' (Haben +)
    vorsteuer_ohne_schluessel_n: int = 0                # Buchungen mit 1576-Bein ohne Schluessel 'vorsteuer'
    vorsteuer_ohne_rechnung_n: int = 0                  # Schluessel 'vorsteuer' ohne eingangsrechnung (Abstimmung 7b)
    vorsteuer_ohne_rechnung_betrag: Decimal = _NULL
    vorsteuer_je_rechnung: dict = field(default_factory=dict)   # rechnung_id -> Kz-66-Beitrag (Soll - Haben der 1576-Beine)
    vorsteuer_je_ausgleich: dict = field(default_factory=dict)  # ausgleich_id -> Soll - Haben der 1576-Beine des Jahresausgleichs (7g)
    erloes_ohne_schluessel: Decimal = _NULL
    erloes_ohne_schluessel_n: int = 0
    unbekannter_schluessel_n: int = 0
    fremd_n: int = 0                                    # Buchungen mit Schluessel ohne Nebenbuch-Bezug
    fremd_betrag: Decimal = _NULL
    fremd_ust_n: int = 0                                # davon auf USt-Konten (fuer Abstimmung 4)
    ss_haupt: Decimal = _NULL                           # USt-Bewegung der Buchungen mit miet_sollstellung
    ss_gegen: Decimal = _NULL                           # davon Gegenbuchungen
    z_haupt: Decimal = _NULL                            # USt-Bewegung der Buchungen mit miet_zahlung
    z_gegen: dict = field(default_factory=dict)         # original_id -> Betrag (Gegenbuchungen, mit Vorzeichen)
    kz48: list = field(default_factory=list)            # (Basis-Id, Betrag) steuerfreie Erloesbeine
    pflichtig_netto: list = field(default_factory=list) # (Basis-Id, Satz, Betrag) Erloesbeine 'ust_pflichtig' aus Mietzahlungen
    pflichtig_ust: list = field(default_factory=list)   # (Basis-Id, Satz, Betrag) USt-Beine 'ust_pflichtig' aus Mietzahlungen
    bk_bmg: dict = field(default_factory=dict)          # (steuer_kz, satz) -> Bemessungsgrundlage der BK-Beine (BA 017/018, auch Gegenbuchungen); Teilmenge von bmg
    bk_ust: dict = field(default_factory=dict)          # satz -> USt der BK-Beine; Teilmenge von ust
    bk_gs_ust: Decimal = _NULL                          # USt-Bewegung der Beine von BK-GUTSCHRIFTEN (BA 018, mit Gegenbuchungen); NICHT in z_haupt (Abstimmung 4d)
    bk_n: int = 0                                       # Anzahl BK-Beine (Bemessungsgrundlage oder USt)


def _addiere(mapping: dict, schluessel, betrag: Decimal) -> None:
    mapping[schluessel] = mapping.get(schluessel, _NULL) + betrag


def _schluessel(b) -> tuple:
    """(steuer_kz, ust_satz) der Buchung; eine Gegenbuchung ohne Schluessel erbt ihn vom Original."""
    kz, satz = b.steuer_kz or '', b.ust_satz
    if not kz and b.storno_von_id is not None:
        original = b.storno_von
        kz = original.steuer_kz or ''
        if satz is None:
            satz = original.ust_satz
    return kz, satz


def _eingangsrechnung_id(b):
    """``eingangsrechnung`` der Buchung; eine Gegenbuchung ohne eigene erbt sie vom Original (``storno_von``)."""
    if b.eingangsrechnung_id is not None:
        return b.eingangsrechnung_id
    return b.storno_von.eingangsrechnung_id if b.storno_von_id is not None else None


def _ausgleich_id(b):
    """``vorsteuer_ausgleich`` der Buchung (Berichtigungsbein des Jahresausgleichs, Stufe 5c-4); eine Gegenbuchung ohne eigene erbt sie."""
    if b.vorsteuer_ausgleich_id is not None:
        return b.vorsteuer_ausgleich_id
    return b.storno_von.vorsteuer_ausgleich_id if b.storno_von_id is not None else None


def _hat_nebenbuch_bezug(b) -> bool:
    if b.miet_sollstellung_id or b.miet_zahlung_id:
        return True
    original = b.storno_von if b.storno_von_id is not None else None
    return original is not None and bool(original.miet_sollstellung_id or original.miet_zahlung_id)


def _beine(b) -> list:
    """Sachkonto-Beine der Buchung als [(Vorzeichen, Konto)]: Haben +1, Soll -1."""
    beine = []
    if b.haben_konto_id is not None:
        beine.append((1, b.haben_konto))
    if b.soll_konto_id is not None:
        beine.append((-1, b.soll_konto))
    return beine


def _aus_mietzahlung(b) -> bool:
    """Buchung (bzw. das Original einer Gegenbuchung) gehoert zu einer Mietzahlung (Ist-Methode)."""
    if b.miet_zahlung_id is not None:
        return True
    return b.storno_von_id is not None and b.storno_von.miet_zahlung_id is not None


BA_BK_NACHZAHLUNG = ss_service.BA_BK_NACHZAHLUNG        # '017'
BA_BK_ERSTATTUNG = ss_service.BA_BK_ERSTATTUNG          # '018'


def _ba_effektiv(b):
    """Buchungsart der Buchung; eine Gegenbuchung (Storno, BA 098) zaehlt mit der Buchungsart ihres Originals (``storno_von``). ``None``, wenn keine gesetzt ist."""
    if b.storno_von_id is not None and b.storno_von is not None:
        return b.storno_von.buchungsart
    return b.buchungsart


def _ba_nr(b) -> str:
    ba = _ba_effektiv(b)
    return ba.nr if ba is not None else ''


def _ist_bk_bein(b) -> bool:
    """Bein einer BK-Nachzahlung (BA 017) oder BK-Erstattung (BA 018), auch deren Gegenbuchungen."""
    return _ba_nr(b) in (BA_BK_NACHZAHLUNG, BA_BK_ERSTATTUNG)


def _ist_bk_gutschrift_bein(b) -> bool:
    """Bein einer BK-Gutschrift (BA 018, auch Gegenbuchung) MIT Mietzahlung: ihre USt-Beine haben keine Zuordnung (Abstimmung 4d statt 4b)."""
    return _ba_nr(b) == BA_BK_ERSTATTUNG and (b.miet_zahlung_id is not None)


def _klassifiziere(buchungen, ust_konten: frozenset) -> _Summen:
    """Ein Durchlauf ueber alle Buchungen des Zeitraums (ohne Entwuerfe); sammelt alle Summen."""
    s = _Summen()
    for b in buchungen:
        kz, satz = _schluessel(b)
        beine = _beine(b)
        ust_beine = [(v, k) for v, k in beine if k.kontonummer in ust_konten]
        vorsteuer_beine = [(v, k) for v, k in beine if k.kontonummer == KONTO_VORSTEUER]
        rechnung_id = _eingangsrechnung_id(b) if kz == STEUER_KZ_VORSTEUER else None
        ausgleich_id = _ausgleich_id(b) if kz == STEUER_KZ_VORSTEUER and rechnung_id is None else None
        for v, _k in vorsteuer_beine:
            s.vorsteuer_1576 += v * b.betrag
            if kz == STEUER_KZ_VORSTEUER:
                s.vorsteuer_mit_schluessel += v * b.betrag
                if rechnung_id is not None:
                    s.vorsteuer_je_rechnung[rechnung_id] = s.vorsteuer_je_rechnung.get(rechnung_id, _NULL) - v * b.betrag
                elif ausgleich_id is not None:
                    s.vorsteuer_je_ausgleich[ausgleich_id] = s.vorsteuer_je_ausgleich.get(ausgleich_id, _NULL) - v * b.betrag
        if vorsteuer_beine and kz != STEUER_KZ_VORSTEUER:
            s.vorsteuer_ohne_schluessel_n += 1
        if kz == STEUER_KZ_VORSTEUER and rechnung_id is None and ausgleich_id is None:
            s.vorsteuer_ohne_rechnung_n += 1
            s.vorsteuer_ohne_rechnung_betrag += b.betrag
        if kz not in _BEKANNTE_SCHLUESSEL:
            s.unbekannter_schluessel_n += 1
        # Vorsteuer-Bein einer Eingangsrechnung bzw. Berichtigungsbein eines Jahresausgleichs = Nebenbuch
        bezug = _hat_nebenbuch_bezug(b) or rechnung_id is not None or ausgleich_id is not None
        if kz and not bezug:
            s.fremd_n += 1
            s.fremd_betrag += b.betrag
            if ust_beine:
                s.fremd_ust_n += 1

        if ust_beine:
            bewegung = sum((v * b.betrag for v, _k in ust_beine), _NULL)
            s.ust_gesamt += bewegung
            if kz == STEUER_KZ_PFLICHTIG:
                _addiere(s.ust, satz, bewegung)
                s.ust_n[satz] = s.ust_n.get(satz, 0) + 1
                if _aus_mietzahlung(b):
                    s.pflichtig_ust.append((b.storno_von_id or b.id, satz, bewegung))
                if _ist_bk_bein(b):
                    _addiere(s.bk_ust, satz, bewegung)
                    s.bk_n += 1
            else:
                s.ust_ohne_schluessel += bewegung
                s.ust_ohne_schluessel_n += 1
            if b.miet_sollstellung_id:
                s.ss_haupt += bewegung
                if b.storno_von_id is not None:
                    s.ss_gegen += bewegung
            elif _ist_bk_gutschrift_bein(b):
                s.bk_gs_ust += bewegung          # Gutschrift (und ihre Gegenbuchung) aus der BK-Abrechnung: keine Zuordnung, Abstimmung 4d
            elif b.miet_zahlung_id:
                s.z_haupt += bewegung
                if b.storno_von_id is not None:
                    s.z_gegen[b.storno_von_id] = s.z_gegen.get(b.storno_von_id, _NULL) + bewegung
            continue
        if vorsteuer_beine:
            continue

        # Bemessungsgrundlage: ein Sachkonto-Bein (Mieter-Pfad). Zwei Sachkonten = Fremdbuchung bzw. generischer
        # Storno: Bilanzkonten (Klasse 0/1: Bank, Forderungen, ...) sind Gegenkonto und zaehlen nicht.
        if len(beine) == 2:
            beine = [(v, k) for v, k in beine if not k.kontonummer.startswith(('0', '1'))]
        bewegung = sum((v * b.betrag for v, _k in beine), _NULL)
        if not beine:
            continue
        if kz in (STEUER_KZ_PFLICHTIG, STEUER_KZ_FREI, STEUER_KZ_NICHT_STEUERBAR):
            gruppe = (kz, satz if kz == STEUER_KZ_PFLICHTIG else None)
            _addiere(s.bmg, gruppe, bewegung)
            if _ist_bk_bein(b) and kz in (STEUER_KZ_PFLICHTIG, STEUER_KZ_FREI):
                _addiere(s.bk_bmg, gruppe, bewegung)
                s.bk_n += 1
            if kz == STEUER_KZ_FREI:
                s.kz48.append((b.storno_von_id or b.id, bewegung))
            elif kz == STEUER_KZ_PFLICHTIG and _aus_mietzahlung(b):
                s.pflichtig_netto.append((b.storno_von_id or b.id, satz, bewegung))
        elif not kz and any(k.kontonummer.startswith('4') for _v, k in beine):
            s.erloes_ohne_schluessel += bewegung
            s.erloes_ohne_schluessel_n += 1
    return s


@dataclass(frozen=True)
class _SaldovortragAnteil:
    """Anteil der Zahlungsbuchungen von Saldovortraegen: steuerfrei (Kz 48) und je Satz (Kz 81/86/35/36)."""
    kz48: Decimal = _NULL
    je_satz: dict = field(default_factory=dict)     # satz -> (Bemessungsgrundlage, USt); nur Saetze mit Vortragsbuchungen


def _saldovortrag_anteil(summen: _Summen) -> _SaldovortragAnteil:
    """Anteil der Erloese/USt aus der Zahlung eines Saldovortrags (Ist-Methode).

    Steuerfrei (Kz 48): ``MietZahlungZuordnung.buchung_netto`` -> ``sollstellung.typ`` 'saldovortrag'.
    Steuerpflichtig (Stufe 4f-5a, Vortrag mit USt-Option, ``bei_zahlung``): dieselbe Zuordnung ueber
    ``buchung_netto`` (Bemessungsgrundlage) und ``buchung_ust`` (Steuer) der Beine mit Schluessel ``ust_pflichtig``,
    je Satz. Eine Gegenbuchung zaehlt ueber ihr Original (``storno_von``) mit. Soll-Vortraege
    (``bereits_versteuert``) haben nie ein Erloes-/USt-Bein und kommen hier nie vor.
    """
    from apps.buchhaltung.models import MietZahlungZuordnung

    def vortrag_ids(basis_ids, feld) -> set:
        if not basis_ids:
            return set()
        return set(
            MietZahlungZuordnung.objects.filter(
                **{f'{feld}__in': basis_ids}, sollstellung__typ=ss_service.TYP_SALDOVORTRAG,
            ).values_list(feld, flat=True)
        )

    sv_frei = vortrag_ids({basis for basis, _betrag in summen.kz48}, 'buchung_netto_id')
    kz48 = sum((betrag for basis, betrag in summen.kz48 if basis in sv_frei), _NULL)
    sv_netto = vortrag_ids({basis for basis, _s, _betrag in summen.pflichtig_netto}, 'buchung_netto_id')
    sv_ust = vortrag_ids({basis for basis, _s, _betrag in summen.pflichtig_ust}, 'buchung_ust_id')
    je_satz: dict = {}
    for basis, satz, betrag in summen.pflichtig_netto:
        if basis in sv_netto:
            alt = je_satz.get(satz, (_NULL, _NULL))
            je_satz[satz] = (alt[0] + betrag, alt[1])
    for basis, satz, betrag in summen.pflichtig_ust:
        if basis in sv_ust:
            alt = je_satz.get(satz, (_NULL, _NULL))
            je_satz[satz] = (alt[0], alt[1] + betrag)
    return _SaldovortragAnteil(kz48=kz48, je_satz=je_satz)


# ---------------------------------------------------------------------------
# Zeilen (Kennzahlen)
# ---------------------------------------------------------------------------

def _zeilen_bemessung(summen: _Summen, davon_je_satz: Optional[dict] = None) -> list:
    """Kz 81 / 86 (immer) und 35/36 (je abweichendem Satz) aus den Gruppen 'ust_pflichtig'.

    ``davon_je_satz`` (Stufe 4f-5a): ``{satz: (Bemessungsgrundlage, USt)}`` aus Zahlungen von Saldovortraegen; je Satz
    mit Vortragsbuchungen folgt der Kennzahl-Zeile eine Zeile ``art='davon'`` (S7). Die Kennzahlwerte aendern sich nicht.
    """
    saetze = {satz for (kz, satz) in summen.bmg if kz == STEUER_KZ_PFLICHTIG} | set(summen.ust)
    saetze |= {D('19'), D('7')}
    zeilen = []
    for satz in sorted(saetze, key=_satz_reihenfolge):
        kz = _kz_fuer_satz(satz)
        bmg = summen.bmg.get((STEUER_KZ_PFLICHTIG, satz), _NULL)
        steuer = summen.ust.get(satz, _NULL)
        bmg_euro = _volle_euro(bmg)
        elster = _auf_cent(bmg_euro * satz / _HUNDERT) if satz is not None else None
        if kz == KZ_ANDERE_SAETZE:
            bez = f'{KZ_BEZEICHNUNG[kz]} — {_satz_text(satz)}'
        else:
            bez = KZ_BEZEICHNUNG[kz]
        zeilen.append(UStZeile(
            kz=kz, bezeichnung=bez, art='kennzahl', bemessungsgrundlage=bmg_euro,
            bemessungsgrundlage_exakt=bmg, steuer=steuer, steuer_elster=elster, ust_satz=satz,
            quelle=(
                f'Hauptbuch: Erlösbuchungen (Steuerschlüssel {STEUER_KZ_PFLICHTIG}, Satz {_satz_text(satz)}) '
                f'und USt-Konto; Haben minus Soll im Zeitraum. Bemessungsgrundlage auf volle Euro abgerundet.'
            ),
        ))
        if davon_je_satz and satz in davon_je_satz:
            davon_bmg, davon_ust = davon_je_satz[satz]
            zeilen.append(UStZeile(
                kz=kz, bezeichnung='davon Saldovortrag (Altbestand, im Zahlungsmonat; offene Frage S7)', art='davon',
                bemessungsgrundlage=_volle_euro(davon_bmg), bemessungsgrundlage_exakt=davon_bmg, steuer=davon_ust,
                steuer_elster=None, ust_satz=satz,
                quelle='Zahlungsbuchungen, die über MietZahlungZuordnung.buchung_netto/buchung_ust einer Sollstellung '
                       'typ „saldovortrag“ (steuerpflichtiger Vertrag, Ist-Methode) zugeordnet sind. Soll-Methode '
                       '(bereits versteuert): nie in den Kennzahlen.',
            ))
        if satz in _bk_saetze(summen):
            zeilen.append(UStZeile(
                kz=kz, bezeichnung=TEXT_DAVON_BK, art='davon', bemessungsgrundlage=_volle_euro(summen.bk_bmg.get((STEUER_KZ_PFLICHTIG, satz), _NULL)),
                bemessungsgrundlage_exakt=summen.bk_bmg.get((STEUER_KZ_PFLICHTIG, satz), _NULL), steuer=summen.bk_ust.get(satz, _NULL),
                steuer_elster=None, ust_satz=satz, quelle=QUELLE_DAVON_BK,
            ))
    return zeilen


TEXT_DAVON_BK = 'davon BK-Abrechnung (Nachzahlung/Erstattung; offene Frage S8)'
QUELLE_DAVON_BK = (
    'Hauptbuch: Beine der Buchungsarten 017 (BK-Nachzahlung) und 018 (BK-Erstattung) einschliesslich ihrer Storno-Gegenbuchungen; Erstattungen mindern '
    '(Annahme: USt zum Abrechnungsdatum gemindert, offene Frage S9). Die Kennzahl selbst enthaelt diese Betraege bereits.'
)


def _bk_saetze(summen: _Summen) -> set:
    return {satz for (kz, satz) in summen.bk_bmg if kz == STEUER_KZ_PFLICHTIG} | set(summen.bk_ust)


def _zeilen_steuerfrei(summen: _Summen, davon_saldovortrag: Decimal) -> list:
    bmg = summen.bmg.get((STEUER_KZ_FREI, None), _NULL)
    zeilen = [
        UStZeile(
            kz=KZ_STEUERFREI, bezeichnung=KZ_BEZEICHNUNG[KZ_STEUERFREI], art='kennzahl',
            bemessungsgrundlage=_volle_euro(bmg), bemessungsgrundlage_exakt=bmg, steuer=None, steuer_elster=None,
            ust_satz=None,
            quelle=f'Hauptbuch: Erlösbuchungen mit Steuerschlüssel {STEUER_KZ_FREI}; Haben minus Soll im Zeitraum.',
        ),
        UStZeile(
            kz=KZ_STEUERFREI, bezeichnung='davon Saldovortrag (Altbestand, im Zahlungsmonat; offene Frage S1)',
            art='davon', bemessungsgrundlage=_volle_euro(davon_saldovortrag),
            bemessungsgrundlage_exakt=davon_saldovortrag, steuer=None, steuer_elster=None, ust_satz=None,
            quelle='Zahlungsbuchungen, die über MietZahlungZuordnung.buchung_netto einer Sollstellung '
                   'typ „saldovortrag“ zugeordnet sind (Ist-Methode). Soll-Methode: nie in Kz 48.',
        ),
    ]
    if (STEUER_KZ_FREI, None) in summen.bk_bmg:
        bk = summen.bk_bmg[(STEUER_KZ_FREI, None)]
        zeilen.append(UStZeile(
            kz=KZ_STEUERFREI, bezeichnung=TEXT_DAVON_BK, art='davon', bemessungsgrundlage=_volle_euro(bk), bemessungsgrundlage_exakt=bk, steuer=None,
            steuer_elster=None, ust_satz=None, quelle=QUELLE_DAVON_BK,
        ))
    return zeilen


def _vorsteuer_kz66(summen: _Summen) -> Decimal:
    """Kz 66: abziehbare Vorsteuer als positiver Betrag (Gutschrift/Storno/Skonto-Korrektur mindern)."""
    return -summen.vorsteuer_mit_schluessel


def _zeilen_rest(summen: _Summen) -> list:
    """Kz 66 (Vorsteuer), Kz 83 (Beitrag = USt - Kz 66), Info-Zeilen (nicht steuerbar, Erloese ohne Schluessel)."""
    ust_gesamt = sum(summen.ust.values(), _NULL)
    vorsteuer = _vorsteuer_kz66(summen)
    zeilen = [
        UStZeile(
            kz=KZ_VORSTEUER, bezeichnung=KZ_BEZEICHNUNG[KZ_VORSTEUER], art='kennzahl', bemessungsgrundlage=None,
            bemessungsgrundlage_exakt=None, steuer=vorsteuer, steuer_elster=None, ust_satz=None,
            quelle=(
                f'Hauptbuch: Beine auf {KONTO_VORSTEUER} mit Steuerschlüssel {STEUER_KZ_VORSTEUER} (Eingangsrechnungen mit '
                'Vorsteuerabzug: Freigabe, Skonto-Korrektur, Gutschrift, Storno); Soll minus Haben im Zeitraum. '
                'Nur ein Steuerbetrag, keine Bemessungsgrundlage.'
            ),
        ),
        UStZeile(
            kz=KZ_VERBLEIBEND, bezeichnung=KZ_BEZEICHNUNG[KZ_VERBLEIBEND], art='beitrag', bemessungsgrundlage=None,
            bemessungsgrundlage_exakt=None, steuer=ust_gesamt - vorsteuer, steuer_elster=None, ust_satz=None,
            quelle='Summe der gebuchten Umsatzsteuer (alle Sätze) minus Kz 66 (negativ = Erstattung); nicht die Gesamt-UStVA.',
        ),
    ]
    nicht_steuerbar = summen.bmg.get((STEUER_KZ_NICHT_STEUERBAR, None), _NULL)
    zeilen.append(UStZeile(
        kz='', bezeichnung='Nicht steuerbare Einnahmen (Nebenforderungen: Mahngebühr, Verzugszinsen, '
                           'Rücklastschriftgebühr) — nur Information, nicht in der Voranmeldung (offene Frage S5)',
        art='info', bemessungsgrundlage=None, bemessungsgrundlage_exakt=nicht_steuerbar, steuer=None,
        steuer_elster=None, ust_satz=None,
        quelle=f'Hauptbuch: Steuerschlüssel {STEUER_KZ_NICHT_STEUERBAR}; Haben minus Soll im Zeitraum.',
    ))
    zeilen.append(UStZeile(
        kz='', bezeichnung=f'Erlösbuchungen ohne Steuerschlüssel ({summen.erloes_ohne_schluessel_n} Buchungen) '
                           '— nur Information, nicht in der Voranmeldung',
        art='info', bemessungsgrundlage=None, bemessungsgrundlage_exakt=summen.erloes_ohne_schluessel, steuer=None,
        steuer_elster=None, ust_satz=None,
        quelle='Hauptbuch: Buchungen auf Erlöskonten (4xxxx) ohne Steuerschlüssel.',
    ))
    return zeilen


# ---------------------------------------------------------------------------
# Abstimmungen
# ---------------------------------------------------------------------------

def _vortrag_override_grenze(summen: _Summen, satz: Decimal) -> Decimal:
    """Erklaerbare Differenz (Abstimmung 1) durch abweichend angegebene USt von Saldovortrag-Positionen (4f-5a).

    Summe ueber die Positionen der ``bei_zahlung``-Vortraege mit USt-Beinen dieses Satzes im Zeitraum (Original
    der Gegenbuchungen eingeschlossen) von ``|Positions-USt - Rechenwert| x (1 + Satz/100)``: die abweichende USt
    verschiebt zugleich die Bemessungsgrundlage um denselben Betrag (netto = brutto - USt). 0, wenn kein Override.
    """
    from apps.buchhaltung.models import MietZahlungZuordnung

    basis_ids = {basis for basis, s_, _betrag in summen.pflichtig_ust if s_ == satz}
    if not basis_ids:
        return _NULL
    positionen = {
        z.position_id: z.position for z in MietZahlungZuordnung.objects.filter(
            buchung_ust_id__in=basis_ids, sollstellung__typ=ss_service.TYP_SALDOVORTRAG,
            sollstellung__vortrag_ust_behandlung='bei_zahlung',
        ).select_related('position')
    }
    grenze = _NULL
    for pos in positionen.values():
        rechenwert = _auf_cent(pos.brutto * satz / (_HUNDERT + satz))
        grenze += abs(pos.ust_betrag - rechenwert) * (_HUNDERT + satz) / _HUNDERT
    return grenze


def _abstimmung_saetze(summen: _Summen) -> list:
    """(1) gebuchte USt je Satz gegen Bemessungsgrundlage x Satz (Rundungsdifferenz).

    Ueber der Rundungstoleranz: FEHLER, ausser die Differenz ist durch abweichend angegebene Vortrags-USt (Override,
    4f-5a) erklaerbar (``_vortrag_override_grenze``) - dann WARNUNG "abweichende Vortrags-USt (Override)".
    """
    titel = 'Umsatzsteuer je Satz gegen Bemessungsgrundlage × Satz'
    ergebnis = []
    saetze = {satz for (kz, satz) in summen.bmg if kz == STEUER_KZ_PFLICHTIG} | set(summen.ust)
    for satz in sorted(saetze, key=_satz_reihenfolge):
        bmg = summen.bmg.get((STEUER_KZ_PFLICHTIG, satz), _NULL)
        gebucht = summen.ust.get(satz, _NULL)
        kennung = f'1 ({_satz_text(satz)})'
        if satz is None:
            ergebnis.append(UStAbstimmung(
                1, kennung, titel, STATUS_WARNUNG,
                f'Buchungen mit Steuerschlüssel {STEUER_KZ_PFLICHTIG} ohne Steuersatz: Bemessungsgrundlage {bmg}, '
                f'gebuchte USt {gebucht} — nicht abstimmbar.', gebucht,
            ))
            continue
        erwartet = _auf_cent(bmg * satz / _HUNDERT)
        differenz = gebucht - erwartet
        n = max(1, summen.ust_n.get(satz, 0))
        toleranz = _CENT * n
        elster = _auf_cent(_volle_euro(bmg) * satz / _HUNDERT)
        zusatz = (
            f' Steuer aus abgerundeter Bemessungsgrundlage (volle Euro, wie im Formular): {elster}, '
            f'Differenz zur gebuchten USt {gebucht - elster}.'
        )
        if differenz == 0:
            status, text = STATUS_OK, f'Gebuchte USt {gebucht} = Bemessungsgrundlage {bmg} × {_satz_text(satz)}.'
        elif abs(differenz) <= toleranz:
            status = STATUS_WARNUNG
            text = (f'Rundungsdifferenz {differenz}: gebuchte USt {gebucht}, Bemessungsgrundlage {bmg} × '
                    f'{_satz_text(satz)} = {erwartet} (USt wird je Position gerundet).')
        else:
            status = STATUS_FEHLER
            text = (f'Abweichung {differenz} über der Rundungstoleranz: gebuchte USt {gebucht}, '
                    f'Bemessungsgrundlage {bmg} × {_satz_text(satz)} = {erwartet}.')
            grenze = _vortrag_override_grenze(summen, satz)
            if abs(differenz) <= grenze + toleranz:
                status = STATUS_WARNUNG
                text = (f'Abweichende Vortrags-USt (Override): Differenz {differenz} durch die abweichend angegebene USt '
                        f'von Saldovortrag-Positionen erklärt (höchstens {grenze + toleranz}); gebuchte USt {gebucht}, '
                        f'Bemessungsgrundlage {bmg} × {_satz_text(satz)} = {erwartet}.')
        ergebnis.append(UStAbstimmung(1, kennung, titel, status, text + zusatz, differenz))
    if not ergebnis:
        ergebnis.append(UStAbstimmung(1, '1', titel, STATUS_OK, 'Keine Umsatzsteuer im Zeitraum.', _NULL))
    return ergebnis


def _abstimmung_schluessel(summen: _Summen) -> UStAbstimmung:
    """(2) gesamte Bewegung auf den USt-Konten gegen die Bewegung mit Steuerschluessel."""
    titel = 'Bewegung auf dem USt-Konto gegen Bewegung mit Steuerschlüssel'
    mit = sum(summen.ust.values(), _NULL)
    ohne = summen.ust_ohne_schluessel
    text = (f'Gesamte Bewegung auf {KONTO_UST}: {summen.ust_gesamt}; davon mit Steuerschlüssel '
            f'{STEUER_KZ_PFLICHTIG}: {mit}; ohne (gültigen) Schlüssel: {ohne} ({summen.ust_ohne_schluessel_n} Buchungen).')
    if summen.ust_ohne_schluessel_n == 0:
        return UStAbstimmung(2, '2', titel, STATUS_OK, text, ohne)
    if ohne != 0:
        return UStAbstimmung(
            2, '2', titel, STATUS_FEHLER,
            text + ' Buchungen auf dem USt-Konto ohne Steuerschlüssel fehlen in der Voranmeldung.', ohne,
        )
    return UStAbstimmung(
        2, '2', titel, STATUS_WARNUNG,
        text + ' Die Buchungen ohne Schlüssel heben sich im Zeitraum auf (Original und Storno).', ohne,
    )


def _abstimmung_herkunft(summen: _Summen) -> list:
    """(3) Buchungen mit Steuerschluessel stammen aus Sollstellung/Zahlung, sonst Fremdbuchung; unbekannte Schluessel."""
    titel = 'Herkunft der Buchungen mit Steuerschlüssel'
    ergebnis = []
    if summen.fremd_n:
        ergebnis.append(UStAbstimmung(
            3, '3', titel, STATUS_WARNUNG,
            f'Fremdbuchung: {summen.fremd_n} Buchung(en) mit Steuerschlüssel (Summe {summen.fremd_betrag}) haben weder '
            'Miet-Sollstellung noch Mietzahlung und sind nicht gegen das Nebenbuch abstimmbar.', summen.fremd_betrag,
        ))
    else:
        ergebnis.append(UStAbstimmung(
            3, '3', titel, STATUS_OK, 'Alle Buchungen mit Steuerschlüssel stammen aus Miet-Sollstellung oder Mietzahlung.',
        ))
    if summen.unbekannter_schluessel_n:
        ergebnis.append(UStAbstimmung(
            3, '3b', titel, STATUS_WARNUNG,
            f'{summen.unbekannter_schluessel_n} Buchung(en) mit unbekanntem Steuerschlüssel (nicht in der Auswertung).',
        ))
    return ergebnis


def _abstimmung_nebenbuch(objekte, von: date, bis: date, summen: _Summen) -> list:
    """(4) Nebenbuchabgleich der USt: Sollstellungspositionen (Soll) und Zuordnungen (Ist) gegen das Hauptbuch."""
    from apps.buchhaltung.models import MietSollstellungPosition, MietZahlungZuordnung

    titel = 'Nebenbuch (Sollstellung/Zuordnung) gegen Hauptbuch'
    ergebnis = []

    # Soll: Originalbuchungen tragen das Datum leistung_von der Sollstellung; Stornos sind Gegenbuchungen.
    # Saldovortraege 'bereits_versteuert' (4f-5a) tragen eine Positions-USt ohne 1776-Buchung (im Altsystem angemeldet).
    soll_nb = sum((
        p.ust_betrag for p in MietSollstellungPosition.objects.filter(
            sollstellung__objekt__in=objekte, sollstellung__buchungsmethode='soll',
            sollstellung__leistung_von__gte=von, sollstellung__leistung_von__lte=bis,
        ).exclude(sollstellung__vortrag_ust_behandlung='bereits_versteuert').only('ust_betrag')
    ), _NULL)
    soll_erwartet = soll_nb + summen.ss_gegen
    soll_diff = summen.ss_haupt - soll_erwartet
    ergebnis.append(UStAbstimmung(
        4, '4a', titel, STATUS_OK if soll_diff == 0 else STATUS_FEHLER,
        (f'Soll-Methode: USt der Sollstellungs-Positionen mit Leistungsbeginn im Zeitraum {soll_nb} '
         f'+ Storno-Gegenbuchungen {summen.ss_gegen} = {soll_erwartet}; Hauptbuch (Buchungen mit Miet-Sollstellung) '
         f'{summen.ss_haupt}; Differenz {soll_diff}.'), soll_diff,
    ))

    # Ist: Originalbuchungen = Zuordnung.buchung_ust (Datum = Zahlungs-/Verrechnungsdatum); NICHT ueber
    # storniert_am (eine Ruecklastschrift bucht zum Ruecklastschrift-Datum, nicht zum Stornozeitpunkt).
    ist_nb = sum((
        z.ust_teil for z in MietZahlungZuordnung.objects.filter(
            zahlung__objekt__in=objekte, buchung_ust__isnull=False,
            buchung_ust__buchungsdatum__gte=von, buchung_ust__buchungsdatum__lte=bis,
        ).exclude(buchung_ust__status='entwurf').only('ust_teil')
    ), _NULL)
    original_ids = set(
        MietZahlungZuordnung.objects.filter(buchung_ust_id__in=list(summen.z_gegen))
        .values_list('buchung_ust_id', flat=True)
    ) if summen.z_gegen else set()
    ist_gegen = sum((betrag for oid, betrag in summen.z_gegen.items() if oid in original_ids), _NULL)
    ist_erwartet = ist_nb + ist_gegen
    ist_diff = summen.z_haupt - ist_erwartet
    ergebnis.append(UStAbstimmung(
        4, '4b', titel, STATUS_OK if ist_diff == 0 else STATUS_FEHLER,
        (f'Ist-Methode: USt-Anteil der Zuordnungen mit Buchungsdatum im Zeitraum {ist_nb} '
         f'+ Storno-/Rücklastschrift-Gegenbuchungen {ist_gegen} = {ist_erwartet}; Hauptbuch (Buchungen mit '
         f'Mietzahlung) {summen.z_haupt}; Differenz {ist_diff}.'), ist_diff,
    ))
    ergebnis += _abstimmung_bk_gutschriften(objekte, von, bis, summen)
    if summen.fremd_ust_n:
        ergebnis.append(UStAbstimmung(
            4, '4c', titel, STATUS_WARNUNG,
            f'Nicht abstimmbar: {summen.fremd_ust_n} Buchung(en) auf dem USt-Konto ohne Miet-Sollstellung/Mietzahlung '
            '(Fremdbuchungen haben kein Nebenbuch).',
        ))
    return ergebnis


def _erwartete_bk_gutschrift_ust(objekte, von: date, bis: date) -> Decimal:
    """Erwartete USt-Bewegung der BK-Gutschriften (Nebenbuch) im Zeitraum, mit dem Vorzeichen der Hauptbuch-Bewegung (Haben +, Soll -).

    * Gutschriften mit Zahlungsdatum (= Abrechnungsdatum) im Zeitraum: ``MietBKMieterabrechnung.buchung_ust`` (die gebuchte Differenz dieser Version, negativ);
    * Storno-Gegenbuchungen: eine stornierte Gutschrift bucht ihre USt am STORNODATUM (Datum der Kopf-Gegenbuchung, ``MietZahlung.storno_buchung``) zurueck,
      kann also in einem anderen Zeitraum liegen als die Gutschrift: ``-buchung_ust``.
    """
    from apps.buchhaltung.models import MietBKMieterabrechnung

    erwartet = _NULL
    gutschriften = MietBKMieterabrechnung.objects.filter(
        gutschrift__objekt__in=objekte, gutschrift__zahlungsdatum__gte=von, gutschrift__zahlungsdatum__lte=bis,
    ).exclude(gutschrift__buchung__status='entwurf').only('buchung_ust')
    erwartet += sum((m.buchung_ust for m in gutschriften), _NULL)
    stornos = MietBKMieterabrechnung.objects.filter(
        gutschrift__objekt__in=objekte, gutschrift__status='storniert',
        gutschrift__storno_buchung__buchungsdatum__gte=von, gutschrift__storno_buchung__buchungsdatum__lte=bis,
    ).only('buchung_ust')
    erwartet -= sum((m.buchung_ust for m in stornos), _NULL)
    return erwartet


def _abstimmung_bk_gutschriften(objekte, von: date, bis: date, summen: _Summen) -> list:
    """(4d) USt der BK-Gutschriften (Hauptbuch, ``summen.bk_gs_ust``) gegen ``buchung_ust`` der Mieterabrechnungen mit Gutschrift im Zeitraum plus Storno-Gegenbuchungen.

    Nur, wenn der Zeitraum BK-Buchungen oder BK-Gutschriften enthaelt (reine Miete: unveraendert, keine Zeile). FEHLER bei Differenz (sperrt das Verbuchen
    der Voranmeldung nicht).
    """
    erwartet = _erwartete_bk_gutschrift_ust(objekte, von, bis)
    if not (summen.bk_n or summen.bk_gs_ust or erwartet):
        return []
    diff = summen.bk_gs_ust - erwartet
    return [UStAbstimmung(
        4, '4d', 'Nebenbuch (BK-Gutschrift) gegen Hauptbuch', STATUS_OK if diff == 0 else STATUS_FEHLER,
        (f'BK-Gutschriften: USt-Anteil der Mieterabrechnungen mit Gutschrift im Zeitraum plus Storno-Gegenbuchungen (Stornodatum im Zeitraum) = {erwartet}; '
         f'Hauptbuch (USt-Beine der Buchungsart 018 samt Gegenbuchungen) {summen.bk_gs_ust}; Differenz {diff}.'), diff,
    )]


def _abstimmung_entwuerfe(objekte, von: date, bis: date, ust_konten: frozenset) -> UStAbstimmung:
    """(5) Entwuerfe auf USt-/Vorsteuerkonto bzw. mit Steuerschluessel im Zeitraum sind ein Fehler."""
    from django.db.models import Q
    from apps.buchhaltung.models import Buchung

    konten = set(ust_konten) | {KONTO_VORSTEUER}
    n = Buchung.objects.filter(
        objekt__in=objekte, status='entwurf', buchungsdatum__gte=von, buchungsdatum__lte=bis,
    ).filter(
        Q(soll_konto__kontonummer__in=konten) | Q(haben_konto__kontonummer__in=konten) | ~Q(steuer_kz=''),
    ).count()
    titel = 'Entwürfe auf USt-/Vorsteuerkonto'
    if n == 0:
        return UStAbstimmung(5, '5', titel, STATUS_OK, 'Keine Entwürfe auf USt-/Vorsteuerkonten im Zeitraum.')
    return UStAbstimmung(
        5, '5', titel, STATUS_FEHLER,
        f'{n} Entwurf/Entwürfe auf {KONTO_UST}/{KONTO_VORSTEUER} oder mit Steuerschlüssel im Zeitraum — '
        'sie sind nicht in den Zahlen; zuerst festschreiben oder verwerfen.',
        D(n),
    )


# ---------------------------------------------------------------------------
# Abstimmung 7: Vorsteuer (Stufe 5b-2)
# ---------------------------------------------------------------------------

def _abstimmung_7a_bewegung(summen: _Summen) -> UStAbstimmung:
    """(7a) FEHLER: gesamte Bewegung auf 1576 muss gleich der Bewegung mit Schluessel 'vorsteuer' sein (sperrt das Verbuchen).

    Eine 1576-Buchung ohne Schluessel fehlt sonst in Kz 66. Heben sich solche Buchungen im Zeitraum auf (Original und
    Storno), ist es nur eine Warnung.
    """
    titel = 'Bewegung auf dem Vorsteuerkonto gegen Bewegung mit Steuerschlüssel'
    gesamt, mit = summen.vorsteuer_1576, summen.vorsteuer_mit_schluessel
    ohne = gesamt - mit
    text = (f'Gesamte Bewegung auf {KONTO_VORSTEUER}: {gesamt}; davon mit Steuerschlüssel {STEUER_KZ_VORSTEUER}: {mit}; '
            f'ohne Schlüssel: {ohne} ({summen.vorsteuer_ohne_schluessel_n} Buchungen).')
    if summen.vorsteuer_ohne_schluessel_n == 0:
        return UStAbstimmung(7, '7a', titel, STATUS_OK, text, ohne)
    if ohne != 0:
        return UStAbstimmung(
            7, '7a', titel, STATUS_FEHLER,
            text + f' Buchungen auf {KONTO_VORSTEUER} ohne Steuerschlüssel fehlen in Kz 66.', ohne,
        )
    return UStAbstimmung(
        7, '7a', titel, STATUS_WARNUNG,
        text + ' Die Buchungen ohne Schlüssel heben sich im Zeitraum auf (Original und Storno).', ohne,
    )


def _abstimmung_7b_ohne_rechnung(summen: _Summen) -> UStAbstimmung:
    """(7b) WARNUNG: Buchung mit Schluessel 'vorsteuer' ohne Eingangsrechnung (kein Nebenbuch-Bezug)."""
    titel = 'Vorsteuer-Buchungen ohne Eingangsrechnung'
    if summen.vorsteuer_ohne_rechnung_n == 0:
        return UStAbstimmung(7, '7b', titel, STATUS_OK, 'Alle Buchungen mit Steuerschlüssel vorsteuer gehören zu einer Eingangsrechnung.')
    return UStAbstimmung(
        7, '7b', titel, STATUS_WARNUNG,
        f'{summen.vorsteuer_ohne_rechnung_n} Buchung(en) mit Steuerschlüssel {STEUER_KZ_VORSTEUER} (Summe '
        f'{summen.vorsteuer_ohne_rechnung_betrag}) haben keine Eingangsrechnung und sind nicht gegen das Nebenbuch abstimmbar.',
        summen.vorsteuer_ohne_rechnung_betrag,
    )


def _erwartete_vorsteuer(rechnung, von: date, bis: date):
    """Erwarteter Kz-66-Beitrag einer Rechnung im Zeitraum (Nebenbuch) oder ``None`` (nicht ermittelbar).

    Freigabe-Zeitraum (Datum der Phase-1-Buchung = ``op_buchung``): ``vorsteuer_betrag`` (Gutschrift negativ; bei 'anteilig'
    der festgehaltene abziehbare Anteil). Zahlungs-Zeitraum (Datum der Zahlungsbuchung): minus die Skonto-Korrektur (bei
    'voll' die Skonto-USt, bei 'anteilig' die korrigierte abziehbare Vorsteuer ``skonto_vorsteuer_anteilig``). Eine
    stornierte Rechnung saldiert sich im Freigabe-Zeitraum auf 0 (Gegenbuchungen zum Originaldatum).
    """
    from apps.rechnungen.services import vorsteuer_service

    if rechnung.status == 'storniert':
        return _NULL
    erwartet = _NULL
    if rechnung.op_buchung_id is not None and von <= rechnung.op_buchung.buchungsdatum <= bis:
        erwartet += -rechnung.vorsteuer_betrag if rechnung.ist_gutschrift else rechnung.vorsteuer_betrag
    if rechnung.skonto_genutzt and not rechnung.ist_gutschrift:
        op = getattr(rechnung, 'kreditor_op', None)
        zahlung = op.zahlung_buchung if op is not None else None
        if zahlung is None:
            return None
        if von <= zahlung.buchungsdatum <= bis:
            try:
                positionen = vorsteuer_service.positionen_der_rechnung(rechnung)
                anteile = vorsteuer_service.verteile_skonto(positionen, rechnung.skonto_betrag)
                if rechnung.vorsteuer_kz == vorsteuer_service.KZ_ANTEILIG:
                    if rechnung.vorsteuer_quote is None:
                        return None
                    korrektur = vorsteuer_service.skonto_vorsteuer_anteilig(positionen, anteile, rechnung.vorsteuer_quote)
                    erwartet -= sum((a.vst for a in korrektur), _NULL)
                else:
                    erwartet -= sum((a.ust for a in anteile), _NULL)
            except ValidationError:
                return None
    return erwartet


def _abstimmung_7c_nebenbuch(objekte, von: date, bis: date, summen: _Summen) -> UStAbstimmung:
    """(7c) WARNUNG: je Rechnung Summe der 1576-Beine im Zeitraum gegen die erwartete Vorsteuer (Nebenbuch).

    Gepruft werden Rechnungen mit Vorsteuer-Buchung im Zeitraum sowie Rechnungen mit Vorsteuerabzug, die im Zeitraum
    freigegeben bzw. mit Skonto bezahlt wurden (auch ohne Buchung: fehlende Vorsteuer faellt so auf).
    """
    from django.db.models import Q
    from apps.rechnungen.models import Rechnung
    from apps.rechnungen.services import vorsteuer_service

    titel = 'Vorsteuer je Rechnung (Nebenbuch) gegen Hauptbuch'
    rechnungen = (
        Rechnung.objects.filter(
            Q(pk__in=list(summen.vorsteuer_je_rechnung))
            | Q(objekt__in=objekte, vorsteuer_kz__in=vorsteuer_service.KZ_MIT_ABZUG, op_buchung__buchungsdatum__gte=von,
                op_buchung__buchungsdatum__lte=bis)
            | Q(objekt__in=objekte, vorsteuer_kz__in=vorsteuer_service.KZ_MIT_ABZUG, skonto_genutzt=True,
                kreditor_op__zahlung_buchung__buchungsdatum__gte=von, kreditor_op__zahlung_buchung__buchungsdatum__lte=bis)
        ).select_related('op_buchung', 'kreditor_op__zahlung_buchung').order_by('rechnungsnummer', 'id')
    )
    abweichungen, summe_diff, geprueft = [], _NULL, 0
    for r in rechnungen:
        geprueft += 1
        ist = summen.vorsteuer_je_rechnung.get(r.pk, _NULL)
        erwartet = _erwartete_vorsteuer(r, von, bis)
        name = r.rechnungsnummer or str(r.pk)
        if erwartet is None:
            abweichungen.append(f'Rechnung {name}: erwartete Vorsteuer nicht ermittelbar (Hauptbuch {ist})')
        elif ist != erwartet:
            summe_diff += ist - erwartet
            abweichungen.append(f'Rechnung {name}: Hauptbuch {ist}, erwartet {erwartet}')
    if abweichungen:
        return UStAbstimmung(
            7, '7c', titel, STATUS_WARNUNG,
            f'{len(abweichungen)} von {geprueft} Rechnung(en) weichen ab: ' + '; '.join(abweichungen) + '.', summe_diff,
        )
    return UStAbstimmung(
        7, '7c', titel, STATUS_OK,
        f'{geprueft} Rechnung(en) mit Vorsteuer im Zeitraum: Summe der {KONTO_VORSTEUER}-Beine = erwartete Vorsteuer.', _NULL,
    )


def _ausgaenge_ohne_rechnung(objekte, von: date, bis: date):
    """Ausgaenge des Zeitraums ohne Eingangsrechnung: Soll Aufwandskonto 50000-55999 / Haben Bank (18xxx) oder Kreditor (70xxx).

    Das sind direkt auf Aufwand gebuchte Bankumsaetze (E-Banking), Dialog-/Journalbuchungen und WKZ-Buchungen. Rechnungen
    buchen ueber 15900 (Haben 15900, nicht Bank/Kreditor) und werden nicht mitgezaehlt; Stornierte und Gegenbuchungen
    ebenso nicht (kein Ueberzaehlen).
    """
    from django.db.models import Q, Sum
    from apps.buchhaltung.models import Buchung

    qs = (
        Buchung.objects.filter(
            objekt__in=objekte, buchungsdatum__gte=von, buchungsdatum__lte=bis, ust_voranmeldung__isnull=True,
            eingangsrechnung__isnull=True, storno_von__isnull=True,
            soll_konto__kontonummer__regex=_AUFWANDSKONTO_REGEX,
        )
        .exclude(status__in=('entwurf', 'storniert'))
        .filter(Q(haben_konto__kontonummer__startswith='18') | Q(haben_konto__kontonummer__startswith='70'))
    )
    return qs.count(), qs.aggregate(s=Sum('betrag'))['s'] or _NULL


def _abstimmung_7d_ausgaenge(objekte, von: date, bis: date) -> UStAbstimmung:
    """(7d) HINWEIS (Status bleibt ok, sperrt nichts): Ausgaenge auf Aufwandskonten ohne Eingangsrechnung, inkl. WKZ."""
    titel = 'Ausgaben ohne Eingangsrechnung (Vorsteuer evtl. nicht erfasst)'
    n, brutto = _ausgaenge_ohne_rechnung(objekte, von, bis)
    if n == 0:
        return UStAbstimmung(7, '7d', titel, STATUS_OK, 'Keine Ausgaben auf Aufwandskonten ohne Eingangsrechnung im Zeitraum.', _NULL)
    return UStAbstimmung(
        7, '7d', titel, STATUS_OK,
        f'Hinweis: Vorsteuer evtl. nicht erfasst: {n} Buchungen, Σ brutto {brutto} (Ausgaben auf Aufwandskonten '
        f'50000–55999 ohne Eingangsrechnung, z. B. E-Banking-Direktaufwand, Journal, WKZ). Sie sind nicht in Kz 66.', brutto,
    )


GRENZE_QUOTE_ABWEICHUNG = D('5')      # Prozentpunkte: Auto-Flaechenquote gegen aktive vorlaeufige Quote (7e)
_MAX_NENNUNGEN = 5                    # Rechnungen/Objekte, die ein Abstimmungstext namentlich nennt


def _gekuerzt(eintraege: list) -> str:
    """Hoechstens ``_MAX_NENNUNGEN`` Eintraege, der Rest als „… (+n weitere)“."""
    text = '; '.join(eintraege[:_MAX_NENNUNGEN])
    if len(eintraege) > _MAX_NENNUNGEN:
        text += f'; … (+{len(eintraege) - _MAX_NENNUNGEN} weitere)'
    return text


def _anteilig_rechnungen(objekte, von: date, bis: date, jahr_bis: Optional[int] = None):
    """Freigegebene (nicht stornierte) Rechnungen mit ``vorsteuer_kz='anteilig'``, Freigabe-Buchung im Zeitraum.

    Mit ``jahr_bis``: stattdessen alle mit Freigabe-Buchungsdatum bis einschliesslich Ende dieses Kalenderjahres (``von``/``bis`` ignoriert).
    """
    from apps.rechnungen.models import Rechnung
    from apps.rechnungen.services.vorsteuer_service import KZ_ANTEILIG

    qs = Rechnung.objects.filter(objekt__in=objekte, vorsteuer_kz=KZ_ANTEILIG, op_buchung__isnull=False).exclude(status='storniert')
    if jahr_bis is not None:
        qs = qs.filter(op_buchung__buchungsdatum__year__lte=jahr_bis)
    else:
        qs = qs.filter(op_buchung__buchungsdatum__gte=von, op_buchung__buchungsdatum__lte=bis)
    return qs.select_related('objekt', 'op_buchung').order_by('rechnungsnummer', 'id')


def _snapshot_abweichungen(rechnungen: list, jahr: int) -> tuple:
    """(7e a) -> (Texte, {objekt_id: aktiver vorlaeufiger Schluessel oder None}): Snapshot-Quote gegen aktiven Schluessel."""
    from apps.buchhaltung.services.vorsteuer_schluessel_service import aktiver_schluessel

    aktiv, texte = {}, []
    for r in rechnungen:
        if r.objekt_id not in aktiv:
            aktiv[r.objekt_id] = aktiver_schluessel(r.objekt, jahr, 'vorlaeufig')
        schluessel = aktiv[r.objekt_id]
        name = r.rechnungsnummer or str(r.pk)
        if schluessel is None:
            texte.append(f'Rechnung {name}: kein aktiver vorläufiger Schlüssel {jahr} mehr (Quote bei Freigabe {r.vorsteuer_quote} %)')
        elif r.vorsteuer_quote != schluessel.quote:
            texte.append(
                f'Rechnung {name}: Quote bei Freigabe {r.vorsteuer_quote} %, aktiver Schlüssel {jahr} jetzt {schluessel.quote} %'
            )
    return texte, aktiv


def _auto_quote_abweichungen(rechnungen: list, aktiv: dict, jahr: int, bis: date) -> tuple:
    """(7e b) -> (Abweichungs-Texte, Texte „nicht berechenbar“): Prognose-Flaechenquote (Stichtag Zeitraumende) gegen aktive Quote."""
    from apps.buchhaltung.services.vorsteuer_schluessel_service import MODUS_PROGNOSE, berechne_flaechenquote

    abweichungen, unberechenbar, objekte = [], [], {r.objekt_id: r.objekt for r in rechnungen}
    for objekt_id, objekt in sorted(objekte.items(), key=lambda x: x[1].bezeichnung):
        schluessel = aktiv.get(objekt_id)
        if schluessel is None:
            continue
        auto = berechne_flaechenquote(objekt, jahr, MODUS_PROGNOSE, bis)
        if not auto.berechenbar:
            unberechenbar.append(f'{objekt.bezeichnung}: {" ".join(auto.hindernisse)}')
        elif abs(auto.quote - schluessel.quote) > GRENZE_QUOTE_ABWEICHUNG:
            abweichungen.append(
                f'{objekt.bezeichnung}: Flächenquote nach den Mietverträgen zum {bis:%d.%m.%Y} {auto.quote} %, aktive vorläufige '
                f'Quote {jahr} {schluessel.quote} % (Abweichung über {GRENZE_QUOTE_ABWEICHUNG} Prozentpunkte; z. B. Vertragswechsel) '
                '— Quote prüfen bzw. neu feststellen'
            )
    return abweichungen, unberechenbar


def _abstimmung_7e_quote(objekte, von: date, bis: date) -> UStAbstimmung:
    """(7e) WARNUNG (sperrt nichts): Plausibilitaet der Quote anteiliger Rechnungen mit Freigabe im Zeitraum.

    (a) Snapshot-Quote einer Rechnung weicht vom jetzt aktiven vorlaeufigen Schluessel des Objekts/Jahres ab (Quote wurde ersetzt);
    (b) Auto-Flaechenquote (Prognose, Stichtag Zeitraumende) weicht um mehr als 5 Prozentpunkte von der aktiven Quote ab. Ist keine
    Auto-Quote berechenbar, ist das kein Fehler, nur ein Hinweistext im Detail.
    """
    titel = 'Quote anteiliger Vorsteuer (Plausibilität)'
    rechnungen = list(_anteilig_rechnungen(objekte, von, bis))
    if not rechnungen:
        return UStAbstimmung(7, '7e', titel, STATUS_OK, 'Keine Rechnungen mit „Vorsteuer anteilig“ mit Freigabe im Zeitraum.')
    jahr = von.year
    snapshot, aktiv = _snapshot_abweichungen(rechnungen, jahr)
    auto, unberechenbar = _auto_quote_abweichungen(rechnungen, aktiv, jahr, bis)
    text = f'{len(rechnungen)} Rechnung(en) mit „Vorsteuer anteilig“ im Zeitraum.'
    if snapshot:
        text += f' Quote seit der Freigabe ersetzt bei {len(snapshot)} Rechnung(en): {_gekuerzt(snapshot)}.'
    if auto:
        text += f' {_gekuerzt(auto)}.'
    if unberechenbar:
        text += f' Automatische Quote zur Gegenprobe nicht berechenbar ({_gekuerzt(unberechenbar)}).'
    if snapshot or auto:
        return UStAbstimmung(7, '7e', titel, STATUS_WARNUNG, text)
    return UStAbstimmung(7, '7e', titel, STATUS_OK, text + ' Keine Quote-Abweichung festgestellt.')


def _jahresausgleich_offen(objekt, jahr: int) -> bool:
    """True, wenn fuer (Objekt, Jahr) der Jahresausgleich der anteiligen Vorsteuer noch nicht verbucht ist (Stufe 5c-4b).

    Offen = es gibt keinen verbuchten (nicht stornierten) ``VorsteuerAusgleich`` zu (Objekt, Jahr). Ein Nullausgleich schliesst das Jahr
    ebenfalls. Der Aufrufer (7f) prueft nur, ob anteilige Rechnungen (Freigabe oder Skonto-Zahlung) im Jahr existieren."""
    from apps.buchhaltung.models import VorsteuerAusgleich

    return not VorsteuerAusgleich.objects.filter(objekt=objekt, jahr=jahr, status='verbucht').exists()


def _ausgleichs_jahr_grenze(von: date, bis: date) -> int:
    """Letztes Jahr, fuer das der Zeitraum den Ausgleichs-Hinweis zeigt: das laufende Jahr nur im letzten Zeitraum (Dez/Q4),
    sonst nur die Vorjahre."""
    return bis.year if bis.month == 12 else von.year - 1


def _anteilig_skonto_nachlaeufer(objekte, jahr_bis: int):
    """Freigegebene (nicht stornierte) Rechnungen 'anteilig' mit genutztem Skonto, deren Zahlungsjahr bis ``jahr_bis`` reicht UND vom Jahr
    der Freigabe abweicht (Nachlaeufer: die Skonto-Korrektur gehoert zum Ausgleich des Zahlungsjahres). Gutschriften haben kein Skonto."""
    from apps.rechnungen.models import Rechnung
    from apps.rechnungen.services.vorsteuer_service import KZ_ANTEILIG

    qs = (
        Rechnung.objects.filter(
            objekt__in=objekte, vorsteuer_kz=KZ_ANTEILIG, op_buchung__isnull=False, skonto_genutzt=True, ist_gutschrift=False,
            kreditor_op__zahlung_buchung__buchungsdatum__year__lte=jahr_bis,
        )
        .exclude(status='storniert').select_related('objekt', 'op_buchung', 'kreditor_op__zahlung_buchung')
        .order_by('rechnungsnummer', 'id')
    )
    return [r for r in qs if r.kreditor_op.zahlung_buchung.buchungsdatum.year != r.op_buchung.buchungsdatum.year]


def _gruppen_7f(objekte, von: date, bis: date) -> dict:
    """(Jahr, Objektbezeichnung) -> [Objekt, Anzahl Freigaben, abgezogene Vorsteuer, Anzahl Nachlaeufer-Skonti]."""
    grenze = _ausgleichs_jahr_grenze(von, bis)
    gruppen: dict = {}
    for r in _anteilig_rechnungen(objekte, von, bis, jahr_bis=grenze):
        gruppe = gruppen.setdefault((r.op_buchung.buchungsdatum.year, r.objekt.bezeichnung), [r.objekt, 0, _NULL, 0])
        gruppe[1] += 1
        gruppe[2] += -r.vorsteuer_betrag if r.ist_gutschrift else r.vorsteuer_betrag
    for r in _anteilig_skonto_nachlaeufer(objekte, grenze):
        gruppe = gruppen.setdefault((r.kreditor_op.zahlung_buchung.buchungsdatum.year, r.objekt.bezeichnung), [r.objekt, 0, _NULL, 0])
        gruppe[3] += 1
    return gruppen


def _text_7f_gruppe(jahr: int, objekt, n: int, summe: Decimal, n_skonto: int) -> str:
    teile = []
    if n:
        teile.append(f'{n} Rechnung(en), abgezogene Vorsteuer Σ {summe}')
    if n_skonto:
        teile.append(f'{n_skonto} Skonto-Zahlung(en) zu Rechnungen früherer Jahre')
    return f'{jahr}: {objekt.bezeichnung} ({", ".join(teile)})'


def _abstimmung_7f_jahresausgleich(objekte, von: date, bis: date) -> UStAbstimmung:
    """(7f) HINWEIS (Status bleibt ok, sperrt nichts): Jahresausgleich der anteiligen Vorsteuer noch offen.

    Im letzten Zeitraum eines Kalenderjahres und in jedem spaeteren Zeitraum fuer jedes Jahr J, in dem anteilige Rechnungen freigegeben
    wurden (Freigabe-Buchungsdatum) ODER Skonto-Zahlungen zu Rechnungen frueherer Jahre liegen (Zahlungsdatum; Nachlaeufer) und
    ``_jahresausgleich_offen`` gilt (kein verbuchter Ausgleich zu Objekt und Jahr).
    """
    titel = 'Jahresausgleich der anteiligen Vorsteuer'
    gruppen = _gruppen_7f(objekte, von, bis)
    offen_gruppen = [(jahr, g) for (jahr, _name), g in sorted(gruppen.items()) if _jahresausgleich_offen(g[0], jahr)]
    offen = [_text_7f_gruppe(jahr, objekt, n, summe, n_skonto) for jahr, (objekt, n, summe, n_skonto) in offen_gruppen]
    if not offen:
        return UStAbstimmung(7, '7f', titel, STATUS_OK, 'Kein Jahresausgleich der anteiligen Vorsteuer offen (oder noch nicht fällig).')
    jahre = ', '.join(str(j) for j in sorted({jahr for jahr, _g in offen_gruppen}))
    return UStAbstimmung(
        7, '7f', titel, STATUS_OK,
        f'Hinweis: Jahresausgleich für {jahre} noch offen: {_gekuerzt(offen)}. Die Vorsteuer wurde mit der vorläufigen '
        'Quote abgezogen; die Berichtigung nach der endgültigen Quote erfolgt über den Jahresausgleich.',
    )


def _abstimmung_7g_ausgleich(summen: _Summen) -> UStAbstimmung:
    """(7g) WARNUNG (sperrt nichts): je Jahresausgleich mit Beinen im Zeitraum die Summe der 1576-Beine im Hauptbuch (Soll minus Haben)
    gegen die Summe der Differenzen seiner Positionen (Nebenbuch). Bei einem stornierten Ausgleich ist die Erwartung 0 (Original und
    Gegenbuchung saldieren sich)."""
    from django.db.models import Sum
    from apps.buchhaltung.models import VorsteuerAusgleich

    titel = 'Vorsteuer-Jahresausgleich: Beine (Hauptbuch) gegen Nebenbuch'
    ausgleiche = list(
        VorsteuerAusgleich.objects.filter(pk__in=list(summen.vorsteuer_je_ausgleich))
        .annotate(summe_positionen=Sum('positionen__differenz')).order_by('jahr', 'erstellt_am')
    )
    if not ausgleiche:
        return UStAbstimmung(7, '7g', titel, STATUS_OK, 'Keine Berichtigungsbuchungen eines Vorsteuer-Jahresausgleichs im Zeitraum.', _NULL)
    abweichungen, summe_diff = [], _NULL
    for a in ausgleiche:
        ist = summen.vorsteuer_je_ausgleich.get(a.pk, _NULL)
        erwartet = _NULL if a.status == 'storniert' else (a.summe_positionen or _NULL)
        if ist != erwartet:
            summe_diff += ist - erwartet
            abweichungen.append(f'Ausgleich {a.jahr} ({a.get_status_display()}): Hauptbuch {ist}, Nebenbuch {erwartet}')
    if abweichungen:
        return UStAbstimmung(
            7, '7g', titel, STATUS_WARNUNG,
            f'{len(abweichungen)} von {len(ausgleiche)} Jahresausgleich(en) weichen ab: ' + '; '.join(abweichungen) + '.', summe_diff,
        )
    return UStAbstimmung(
        7, '7g', titel, STATUS_OK,
        f'{len(ausgleiche)} Jahresausgleich(e) mit Beinen im Zeitraum: Summe der {KONTO_VORSTEUER}-Beine = Summe der Differenzen '
        '(stornierte: 0).', _NULL,
    )


def _abstimmungen_vorsteuer(objekte, von: date, bis: date, summen: _Summen) -> list:
    """Abstimmung 7 (7a-7g). Nur 7a (Fehler) sperrt das Verbuchen; 7e/7g sind Warnungen, 7d/7f reine Hinweise."""
    return [
        _abstimmung_7a_bewegung(summen), _abstimmung_7b_ohne_rechnung(summen),
        _abstimmung_7c_nebenbuch(objekte, von, bis, summen), _abstimmung_7d_ausgaenge(objekte, von, bis),
        _abstimmung_7e_quote(objekte, von, bis), _abstimmung_7f_jahresausgleich(objekte, von, bis),
        _abstimmung_7g_ausgleich(summen),
    ]


# ---------------------------------------------------------------------------
# J2-Hinweisblock (Option A)
# ---------------------------------------------------------------------------

def _wirksam(zuordnung) -> date:
    return zuordnung.verrechnet_am or zuordnung.zahlung.zahlungsdatum


def _j2_guthaben_zeilen(objekt, stichtag: date) -> list:
    """Guthaben steuerpflichtiger Vertraege je Vertrag (aus ``miet_guthaben_uebersicht``), Brutto -> rechnerische USt."""
    from apps.buchhaltung.services.miet_zahlung_service import miet_guthaben_uebersicht

    je_vertrag: dict = {}
    for g in miet_guthaben_uebersicht(objekt, stichtag):
        eintrag = je_vertrag.setdefault(g.mietvertrag_id, [g, _NULL])
        eintrag[1] += g.guthaben
    zeilen = []
    for g, brutto in je_vertrag.values():
        ust = _auf_cent(brutto * g.ust_satz / (_HUNDERT + g.ust_satz))
        zeilen.append((g.buchungsmethode, UStJ2Zeile(
            objekt_id=objekt.id, objekt=objekt.bezeichnung, mietvertrag_id=g.mietvertrag_id,
            vertragsnummer=g.vertragsnummer, mieter=g.mieter, art='guthaben', ust_satz=g.ust_satz,
            brutto=brutto, rechnerische_ust=ust,
        )))
    return zeilen


def _j2_vorauszahlung_zeilen(objekt, stichtag: date) -> list:
    """Soll-Methode: Zahlungen bis zum Stichtag auf Sollstellungen, deren Leistung erst danach beginnt."""
    from apps.buchhaltung.models import MietZahlungZuordnung

    zuordnungen = MietZahlungZuordnung.objects.filter(
        zahlung__objekt=objekt, sollstellung__buchungsmethode='soll', sollstellung__umsatzsteuer_option=True,
        sollstellung__leistung_von__gt=stichtag, ust_teil__gt=0,
    ).exclude(sollstellung__vortrag_ust_behandlung='bereits_versteuert').exclude(
        sollstellung__typ=ss_service.TYP_BK_ABRECHNUNG,           # BK-Nachzahlung ist keine Vorauszahlung auf kuenftige Leistung (6c-4)
    ).select_related('zahlung__mietvertrag__mieter', 'sollstellung')
    je_vertrag: dict = {}
    for zu in zuordnungen:
        if _wirksam(zu) > stichtag:
            continue
        if zu.storniert_am is not None and zu.storniert_am.date() <= stichtag:
            continue
        mv = zu.zahlung.mietvertrag
        eintrag = je_vertrag.setdefault(mv.id, [mv, zu.sollstellung.ust_satz, _NULL, _NULL])
        eintrag[2] += zu.betrag
        eintrag[3] += zu.ust_teil
    return [
        ('soll', UStJ2Zeile(
            objekt_id=objekt.id, objekt=objekt.bezeichnung, mietvertrag_id=mv.id, vertragsnummer=mv.vertragsnummer,
            mieter=str(mv.mieter), art='vorauszahlung_kuenftige_sollstellung', ust_satz=satz, brutto=brutto,
            rechnerische_ust=ust,
        ))
        for mv, satz, brutto, ust in je_vertrag.values()
    ]


def _j2_block(objekte, stichtag: date) -> UStJ2Block:
    """Rechnerische USt auf Vorauszahlungen/Guthaben zum Stichtag (nicht in den Kennzahlen)."""
    ist, soll = [], []
    for objekt in objekte:
        for methode, zeile in _j2_guthaben_zeilen(objekt, stichtag) + _j2_vorauszahlung_zeilen(objekt, stichtag):
            (soll if methode == 'soll' else ist).append(zeile)
    return UStJ2Block(
        stichtag=stichtag, hinweis=HINWEIS_J2_TEXT, ist=tuple(ist), soll=tuple(soll),
        summe_ust_ist=sum((z.rechnerische_ust for z in ist), _NULL),
        summe_ust_soll=sum((z.rechnerische_ust for z in soll), _NULL),
    )


# ---------------------------------------------------------------------------
# Hinweise / Warnungen
# ---------------------------------------------------------------------------

def _frist(bis: date, zusatzmonate: int) -> date:
    erster = _naechster_monatserster(bis)
    for _ in range(zusatzmonate):
        erster = _naechster_monatserster(erster)
    return erster.replace(day=10)


def _objekt_hinweise(objekte) -> list:
    hinweise = []
    for o in objekte:
        if not o.umsatzsteuer_pflichtig:
            hinweise.append(f'{o.bezeichnung}: Objekt ist als „ohne Steuer“ geführt (nicht umsatzsteuerpflichtig).')
        elif o.versteuerung == 'soll':
            hinweise.append(f'{o.bezeichnung}: Soll-Versteuerung (Umsatzsteuer entsteht mit der Leistung/Sollstellung).')
        else:
            hinweise.append(
                f'{o.bezeichnung}: Ist-Versteuerung (Umsatzsteuer entsteht mit der Vereinnahmung). {HINWEIS_PARAGRAPH_20}'
            )
    return hinweise


def _warnungen(objekte, summen: _Summen, bis: date) -> list:
    warnungen = []
    if len({o.versteuerung for o in objekte}) > 1:
        warnungen.append(
            'Die Objekte haben unterschiedliche Versteuerungsarten (Soll/Ist). Die Auswertung summiert sie trotzdem — '
            'bitte fachlich prüfen.'
        )
    if bis >= ss_service._heute():
        warnungen.append('Der Zeitraum ist noch nicht abgelaufen — die Werte sind vorläufig.')
    if any(satz not in KZ_BMG_SATZ for (kz, satz) in summen.bmg if kz == STEUER_KZ_PFLICHTIG) or any(
        satz not in KZ_BMG_SATZ for satz in summen.ust
    ):
        warnungen.append('Umsätze zu anderen Steuersätzen als 19 % und 7 % (Kz 35/36) vorhanden — bitte prüfen.')
    if any(not o.umsatzsteuer_pflichtig for o in objekte) and summen.ust:
        warnungen.append('Ein Objekt „ohne Steuer“ hat Buchungen mit Umsatzsteuer — bitte fachlich klären.')
    return warnungen


def _gemeinkosten_hinweis(rechnungen: list, objekte, bis: date, ust) -> list:
    """Hinweis auf Gemeinkosten (``nicht``, ohne Kostenverursacher) in am Zeitraumende gemischt genutzten Objekten."""
    from apps.buchhaltung.services.vorsteuer_schluessel_service import anteilig_freigeschaltet
    from apps.rechnungen.services.vorsteuer_service import ist_gemischtes_objekt

    gemischt = {o.pk: ist_gemischtes_objekt(o.pk, bis) for o in objekte}
    gemeinkosten = [r for r in rechnungen if r.kostenverursacher_id is None and gemischt.get(r.objekt_id)]
    if not gemeinkosten:
        return []
    stand = 'freigeschaltet' if anteilig_freigeschaltet() else (
        'noch nicht freigeschaltet (Freischaltung erst nach Klärung mit dem Steuerberater; Flag VORSTEUER_ANTEILIG_AKTIV)'
    )
    return [
        f'Gemeinkosten ohne Vorsteuerabzug in gemischt genutzten Objekten: {len(gemeinkosten)} Rechnungen, '
        f'Σ USt {sum((ust(r) for r in gemeinkosten), _NULL)} — bewusst „Kein Vorsteuerabzug“ (Aufteilung nach § 15 Abs. 4 UStG '
        f'nur über „Vorsteuer anteilig“, derzeit {stand}).'
    ]


def _hinweise_vorsteuer(objekte, von: date, bis: date) -> list:
    """Hinweise zu Rechnungen ohne Vorsteuerabzug im Zeitraum (Freigabedatum): Anzahl/USt, davon Gemeinkosten im gemischten Objekt."""
    from apps.rechnungen.models import Rechnung
    from apps.rechnungen.services.vorsteuer_service import KZ_NICHT

    rechnungen = list(
        Rechnung.objects.filter(
            objekt__in=objekte, vorsteuer_kz=KZ_NICHT,
            op_buchung__buchungsdatum__gte=von, op_buchung__buchungsdatum__lte=bis,
        ).exclude(status='storniert').only('id', 'objekt_id', 'ust_betrag', 'ist_gutschrift', 'kostenverursacher')
    )
    if not rechnungen:
        return []

    def ust(r) -> Decimal:
        wert = r.ust_betrag or _NULL
        return -wert if r.ist_gutschrift else wert

    hinweise = [
        f'Rechnungen ohne Vorsteuerabzug („Kein Vorsteuerabzug“) im Zeitraum: {len(rechnungen)} Rechnungen, '
        f'Σ USt laut Rechnung {sum((ust(r) for r in rechnungen), _NULL)} — nicht in Kz 66.'
    ]
    return hinweise + _gemeinkosten_hinweis(rechnungen, objekte, bis, ust)


def _hinweise(objekte, von: date, bis: date, frist: date, frist_dauer: date) -> list:
    hinweise = _objekt_hinweise(objekte)
    if len(objekte) > 1:
        hinweise.append(
            f'Summe über {len(objekte)} Objekte: gehören die Objekte zu einem Steuerpflichtigen? Nur dann ist die '
            'Summe als gemeinsame Voranmeldung verwendbar.'
        )
    hinweise += [
        f'Abgabefrist: {frist:%d.%m.%Y} (10. Tag nach Ablauf des Zeitraums; mit Dauerfristverlängerung '
        f'{frist_dauer:%d.%m.%Y}; nur Anzeige, Wochenend-/Feiertagsverschiebung nicht berücksichtigt).',
        HINWEIS_KZ66, HINWEIS_VORSTEUER_EINFUEHRUNG,
    ]
    hinweise += _hinweise_vorsteuer(objekte, von, bis)
    hinweise += [
        HINWEIS_KZ83, HINWEIS_13B, HINWEIS_KZ39, HINWEIS_KZ_FORMULAR,
        'Die Auswertung ist rein lesend: es wird nichts gebucht oder gemeldet (kein ELSTER).',
    ]
    return hinweise


def _objekt_infos(objekte) -> tuple:
    return tuple(
        {'id': o.id, 'bezeichnung': o.bezeichnung, 'objektnummer': o.objektnummer, 'objekt_typ': o.objekt_typ,
         'umsatzsteuer_pflichtig': o.umsatzsteuer_pflichtig, 'versteuerung': o.versteuerung}
        for o in objekte
    )


# ---------------------------------------------------------------------------
# Einstieg
# ---------------------------------------------------------------------------

def _nachmeldung_buchungen(va) -> list:
    """Steuerrelevante Buchungen im Zeitraum der Voranmeldung, die erst nach deren Verbuchung entstanden sind."""
    from django.db.models import Q
    from apps.buchhaltung.models import Buchung
    from apps.buchhaltung.services.ust_voranmeldung_sperre_service import SPERR_KONTEN, SPERR_STEUER_KZ

    buchungen = (
        Buchung.objects.filter(
            objekt=va.objekt, buchungsdatum__gte=va.zeitraum_von, buchungsdatum__lte=va.zeitraum_bis,
            ust_voranmeldung__isnull=True, erstellt_am__gt=va.erstellt_am,
        ).filter(
            Q(steuer_kz__in=SPERR_STEUER_KZ) | Q(soll_konto__kontonummer__in=SPERR_KONTEN)
            | Q(haben_konto__kontonummer__in=SPERR_KONTEN),
        ).order_by('erstellt_am', 'id').distinct()
    )
    return [
        UStNachmeldung(
            va_id=va.id, zeitraum_von=va.zeitraum_von, zeitraum_bis=va.zeitraum_bis, art='buchung',
            text=(f'Buchung vom {b.buchungsdatum:%d.%m.%Y} ({b.betrag} €, {b.buchungstext or b.belegnr or b.id}) wurde '
                  f'erst nach der Verbuchung der Voranmeldung angelegt und ist darin nicht enthalten.'),
            betrag=b.betrag, buchung_id=b.id,
        )
        for b in buchungen
    ]


def _snapshot_kennzahlen(zeilen) -> dict:
    """{(kz, art, satz): (Bemessungsgrundlage exakt, Steuer)} aus Zeilen-Dicts (Snapshot) oder -Objekten."""
    ergebnis = {}
    for z in zeilen:
        d = z if isinstance(z, dict) else asdict(z)
        if d['art'] not in ('kennzahl', 'beitrag'):
            continue

        def zahl(wert):
            return None if wert is None else D(str(wert))
        satz = zahl(d.get('ust_satz'))
        ergebnis[(d['kz'], d['art'], satz)] = (zahl(d.get('bemessungsgrundlage_exakt')), zahl(d.get('steuer')))
    return ergebnis


def _nachmeldung_abweichung(va, objekt) -> list:
    """Neuberechnung des Zeitraums gegen den Snapshot der Voranmeldung (USt-Betrag und Kennzahlen)."""
    frisch, summen = _berechne([objekt], va.zeitraum_von, va.zeitraum_bis, mit_nachmeldungen=False)
    unterschiede = []
    vorsteuer = _vorsteuer_kz66(summen)
    if summen.ust_gesamt != va.ust_betrag:
        unterschiede.append(f'USt {va.ust_betrag} (verbucht) gegen {summen.ust_gesamt} (Neuberechnung)')
    if vorsteuer != va.vorsteuer_betrag:
        unterschiede.append(f'Vorsteuer {va.vorsteuer_betrag} (verbucht) gegen {vorsteuer} (Neuberechnung)')
    alt, neu = _snapshot_kennzahlen((va.kennzahlen or {}).get('zeilen', [])), _snapshot_kennzahlen(frisch.zeilen)
    for schluessel in sorted(set(alt) | set(neu), key=lambda k: (k[0], k[1], k[2] or D('0'))):
        if alt.get(schluessel) != neu.get(schluessel):
            kz, _art, satz = schluessel
            unterschiede.append(f'Kz {kz}{"" if satz is None else f" ({_satz_text(satz)})"}: {alt.get(schluessel)} gegen {neu.get(schluessel)}')
    if not unterschiede:
        return []
    return [UStNachmeldung(
        va_id=va.id, zeitraum_von=va.zeitraum_von, zeitraum_bis=va.zeitraum_bis, art='abweichung',
        text='Neuberechnung weicht von der verbuchten Voranmeldung ab: ' + '; '.join(unterschiede) + '.',
        betrag=(summen.ust_gesamt - vorsteuer) - va.zahllast,       # Differenz der Zahllast (USt - Vorsteuer)
    )]


def _nachmeldungen(objekte, von: date, bis: date) -> tuple:
    """Abstimmung 6: ``(nachmeldungen, abstimmungen)`` zu den verbuchten Voranmeldungen, die den Zeitraum beruehren.

    Ohne verbuchte Voranmeldung im Zeitraum: ``((), [])``. Abweichungen sind WARNUNGEN (kein Fehler, sperren nichts).
    """
    from apps.buchhaltung.models import UStVoranmeldung

    vas = list(
        UStVoranmeldung.objects.filter(
            objekt__in=objekte, status='verbucht', zeitraum_von__lte=bis, zeitraum_bis__gte=von,
        ).select_related('objekt').order_by('zeitraum_von', 'erstellt_am')
    )
    if not vas:
        return (), []
    eintraege = []
    for va in vas:
        eintraege += _nachmeldung_buchungen(va) + _nachmeldung_abweichung(va, va.objekt)
    titel = 'Nachmeldungen zu verbuchten Voranmeldungen'
    if eintraege:
        text = (f'{len(eintraege)} Abweichung(en) zu {len(vas)} verbuchten Voranmeldung(en): '
                + ' | '.join(e.text for e in eintraege))
        abstimmung = UStAbstimmung(6, '6', titel, STATUS_WARNUNG, text, D(len(eintraege)))
    else:
        abstimmung = UStAbstimmung(
            6, '6', titel, STATUS_OK,
            f'{len(vas)} verbuchte Voranmeldung(en) im Zeitraum; Neuberechnung stimmt mit dem Snapshot überein, '
            'keine späteren steuerrelevanten Buchungen.',
        )
    return tuple(eintraege), [abstimmung]


def _berechne(objekte, von: date, bis: date, mit_nachmeldungen: bool = True) -> tuple:
    """Kern von ``werte_aus``: liefert ``(UStAuswertung, _Summen)``; schreibt nichts."""
    from apps.buchhaltung.models import Buchung

    objekte = _pruefe_objekte(objekte)
    art = _pruefe_zeitraum(von, bis)
    ust_konten = _ust_kontonummern(objekte)

    buchungen = (
        Buchung.objects.filter(
            objekt__in=objekte, buchungsdatum__gte=von, buchungsdatum__lte=bis,
            ust_voranmeldung__isnull=True,      # Verrechnungsbuchungen einer verbuchten Voranmeldung zaehlen nicht mit
        )
        .exclude(status='entwurf')     # NICHT exclude(status='storniert'): Storno saldiert sich ueber die Gegenbuchung
        .select_related('soll_konto', 'haben_konto', 'storno_von', 'buchungsart', 'storno_von__buchungsart')
        .order_by('buchungsdatum', 'erstellt_am', 'id')
    )
    summen = _klassifiziere(buchungen, ust_konten)

    anteil = _saldovortrag_anteil(summen)
    zeilen = _zeilen_bemessung(summen, anteil.je_satz) + _zeilen_steuerfrei(summen, anteil.kz48) + _zeilen_rest(summen)
    abstimmungen = (
        _abstimmung_saetze(summen) + [_abstimmung_schluessel(summen)] + _abstimmung_herkunft(summen)
        + _abstimmung_nebenbuch(objekte, von, bis, summen) + [_abstimmung_entwuerfe(objekte, von, bis, ust_konten)]
    )
    nachmeldungen = ()
    if mit_nachmeldungen:
        nachmeldungen, abst6 = _nachmeldungen(objekte, von, bis)
        abstimmungen += abst6
    abstimmungen += _abstimmungen_vorsteuer(objekte, von, bis, summen)
    frist, frist_dauer = _frist(bis, 0), _frist(bis, 1)
    auswertung = UStAuswertung(
        objekte=_objekt_infos(objekte), von=von, bis=bis, zeitraum_art=art,
        zeilen=tuple(zeilen), abstimmungen=tuple(abstimmungen), nachmeldungen=nachmeldungen,
        j2=_j2_block(objekte, bis),
        hinweise=tuple(_hinweise(objekte, von, bis, frist, frist_dauer)),
        warnungen=tuple(_warnungen(objekte, summen, bis)),
        offene_fragen=OFFENE_FRAGEN_STEUERBERATER,
        frist=frist, frist_dauerfristverlaengerung=frist_dauer,
    )
    return auswertung, summen


def werte_aus_mit_summen(objekte, von: date, bis: date) -> tuple:
    """Wie ``werte_aus``, liefert zusaetzlich den internen Sammelstand (fuer ``ust_voranmeldung_verbuchen_service``)."""
    return _berechne(objekte, von, bis)


def werte_aus(objekte, von: date, bis: date) -> UStAuswertung:
    """Wertet die Umsatzsteuer-Voranmeldung fuer ``objekte`` im Zeitraum ``von``..``bis`` aus (nur lesend).

    ``objekte``: ZH/SEV-Objekte (WEG -> ``ValidationError``); mehrere Objekte werden nur SUMMIERT (Warnung bei
    unterschiedlicher ``versteuerung``). ``von``: Monatserster, ``bis``: Monatsletzter, genau ein Kalendermonat
    oder ein Kalenderquartal. Jede Verletzung ist ein ``ValidationError``; es wird nie geschrieben.
    Beruehrt der Zeitraum eine verbuchte Voranmeldung, kommt die Nachmeldungs-Abstimmung (6) hinzu.
    """
    return _berechne(objekte, von, bis)[0]


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

CSV_KOPF = ('Kz', 'Bezeichnung', 'Bemessungsgrundlage', 'Steuer', 'Quelle')


def _komma(betrag: Optional[Decimal]) -> str:
    return '' if betrag is None else str(betrag).replace('.', ',')


def _text(wert: str) -> str:
    """Schutz vor Formel-Injektion in Tabellenkalkulationen (Textzellen, die mit = + - @ beginnen)."""
    return f"'{wert}" if wert[:1] in ('=', '+', '-', '@') else wert


def ust_voranmeldung_csv(a: UStAuswertung) -> str:
    """CSV-Text (Semikolon, Betraege mit Komma, ohne BOM) einer ``UStAuswertung``.

    Spalten: Kz;Bezeichnung;Bemessungsgrundlage;Steuer;Quelle — danach Warnungs-, Hinweis-, Abstimmungs-,
    Nachmeldungs- und J2-Zeilen (Kz-Spalte nennt die Art der Zeile).
    """
    ausgabe = io.StringIO()
    w = csv.writer(ausgabe, delimiter=';')
    w.writerow(CSV_KOPF)
    for z in a.zeilen:
        bmg = z.bemessungsgrundlage if z.bemessungsgrundlage is not None else z.bemessungsgrundlage_exakt
        w.writerow([z.kz, _text(z.bezeichnung), _komma(bmg), _komma(z.steuer), _text(z.quelle)])
    w.writerow(['Zeitraum', f'{a.von:%d.%m.%Y} – {a.bis:%d.%m.%Y} ({a.zeitraum_art})', '', '', ''])
    for o in a.objekte:
        w.writerow(['Objekt', _text(f"{o['objektnummer']} {o['bezeichnung']}"), '', '', ''])
    for text in a.warnungen:
        w.writerow(['Warnung', _text(text), '', '', ''])
    for text in a.hinweise:
        w.writerow(['Hinweis', _text(text), '', '', ''])
    for ab in a.abstimmungen:
        w.writerow([f'Abstimmung {ab.kennung}', _text(f'{ab.titel}: {ab.text}'), _komma(ab.betrag), '', ab.status])
    for n in a.nachmeldungen:
        w.writerow([f'Nachmeldung ({n.art})', _text(n.text), '', _komma(n.betrag), f'{n.zeitraum_von:%d.%m.%Y}–{n.zeitraum_bis:%d.%m.%Y}'])
    for text in a.offene_fragen:
        w.writerow(['Frage Steuerberater', _text(text), '', '', ''])
    j2 = a.j2
    w.writerow(['J2 (nicht in Kz)', _text(j2.hinweis), '', _komma(j2.summe_ust_ist + j2.summe_ust_soll), f'Stichtag {j2.stichtag:%d.%m.%Y}'])
    for methode, liste in (('Ist', j2.ist), ('Soll', j2.soll)):
        for z in liste:
            w.writerow([
                f'J2 {methode}', _text(f'{z.objekt} / {z.vertragsnummer} {z.mieter} ({z.art}, brutto {z.brutto})'),
                _komma(z.brutto), _komma(z.rechnerische_ust), _text(HINWEIS_J2),
            ])
    return ausgabe.getvalue()
