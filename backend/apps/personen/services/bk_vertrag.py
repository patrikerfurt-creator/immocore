"""Betriebskostenabrechnung Mieter (Phase 6a): Regeln am Mietvertrag - Vorschlag, Bestätigung, Sperre.

Reine Regelfunktionen; ausgelöst von ``Mietvertrag.clean()`` und ``MietvertragSerializer``. Keine Berechnung, keine Buchung.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional

# Einheitentyp -> Vorschlag. Stellplatz/Sonstiges: kein Vorschlag (kann zu Wohnung oder Gewerbe gehören), der Nutzer entscheidet.
_VORSCHLAG_JE_EINHEITENTYP = {
    'Wohnung': 'wohnraum',
    'Gewerbe': 'gewerbe',
}

GESPERRTE_FELDER_IN_ABRECHNUNG = ('bk_umlage_modell', 'mietverhaeltnis_art', 'bk_alle_betrkv')   # plus M2M bk_kostenarten (eigene Funktion)
SPERRTEXT = (
    'Das Umlagemodell, die Art des Mietverhältnisses (Wohnraum/Gewerbe) und die vereinbarten Kostenarten können nicht mehr geändert werden, '
    'weil der Vertrag bereits in einer Betriebskostenabrechnung enthalten ist. '
    'Zum Ändern muss zuerst die Abrechnung storniert oder durch eine Korrektur ersetzt werden.'
)


def ist_in_bk_abrechnung(vertrag) -> bool:
    """True, wenn der Vertrag in einer nicht stornierten/ersetzten BK-Abrechnung vorkommt (``MietBKMieterabrechnung``).

    Seit 6b-1 echte Abfrage. Seit 6b-2 fuellt ``bk_berechnung_service.berechne`` die Mieterabrechnungen: ein berechneter/gepruefter Vertrag ist
    gesperrt, bis die Abrechnung durch eine Aenderung (Kosten, Abschnitte, Verteilung) wieder auf 'entwurf' faellt (Nutzungsabschnitte allein
    sperren nichts: sie werden bei jeder Neuermittlung ersetzt). Alle Aufrufer (Sperre am Vertrag, Personenzahl-Historie)
    nutzen ausschliesslich diese Funktion. Ein noch nicht gespeicherter Vertrag ist nie in einer Abrechnung.
    """
    if vertrag is None or vertrag.pk is None or getattr(vertrag._state, 'adding', False):
        return False
    from apps.buchhaltung.models import MietBKAbrechnung, MietBKMieterabrechnung
    return MietBKMieterabrechnung.objects.filter(mietvertrag_id=vertrag.pk).exclude(
        abrechnung__status__in=MietBKAbrechnung.STATUS_INAKTIV,
    ).exists()


def mietverhaeltnis_art_vorschlag(vertrag) -> str:
    """Vorschlag 'wohnraum' | 'gewerbe' aus ``Einheit.einheit_typ``; '' = kein Vorschlag (Stellplatz, Sonstiges, keine Einheit)."""
    if not vertrag.einheit_id:
        return ''
    return _VORSCHLAG_JE_EINHEITENTYP.get(vertrag.einheit.einheit_typ, '')


def bk_sperrfehler(vertrag) -> dict[str, str]:
    """Fehler je Feld: Umlagemodell und Mietverhältnis-Art sind nach Aufnahme in eine BK-Abrechnung nicht mehr änderbar."""
    if vertrag._state.adding or vertrag.pk is None:
        return {}
    from apps.personen.models import Mietvertrag
    gespeichert = Mietvertrag.objects.filter(pk=vertrag.pk).values(*GESPERRTE_FELDER_IN_ABRECHNUNG).first()
    if gespeichert is None:
        return {}
    geaendert = [feld for feld in GESPERRTE_FELDER_IN_ABRECHNUNG if getattr(vertrag, feld) != gespeichert[feld]]
    if not geaendert or not ist_in_bk_abrechnung(vertrag):
        return {}
    return {feld: SPERRTEXT for feld in geaendert}


# Felder, die nach der Verbuchung einer BK-Abrechnung (Stufe 6c-4) nicht mehr geaendert werden duerfen (``ende`` mit Sonderregel).
GESPERRTE_FELDER_NACH_VERBUCHUNG = ('einheit', 'beginn', 'umsatzsteuer_option', 'ust_satz')
SPERRTEXT_VERBUCHT = (
    'Dieses Feld kann nicht mehr geändert werden, weil der Vertrag in einer verbuchten Betriebskostenabrechnung ({zeitraum}) enthalten ist. '
    'Zum Ändern muss zuerst die Abrechnung storniert werden (Korrektur nur über eine neue Version).'
)
SPERRTEXT_ENDE_VERBUCHT = (
    'Das Vertragsende kann nicht auf oder vor das Ende einer verbuchten Betriebskostenabrechnung ({zeitraum}) gelegt oder von dort verschoben werden. '
    'Eine spätere Kündigung (Ende nach dem Abrechnungszeitraum) bleibt möglich; sonst zuerst die Abrechnung stornieren.'
)


def _verbuchte_abrechnungen_des_vertrags(vertrag) -> list:
    """Die aktiven festen Abrechnungen (Status verbucht/versendet - eine ersetzte oder stornierte Version zaehlt nicht) mit einer Mieterabrechnung des Vertrags."""
    from apps.buchhaltung.models import MietBKAbrechnung
    return list(MietBKAbrechnung.objects.filter(
        status__in=('verbucht', 'versendet'), mieterabrechnungen__mietvertrag_id=vertrag.pk,
    ).distinct().order_by('zeitraum_bis'))


def hat_verbuchte_bk_abrechnung(vertrag) -> bool:
    """True, wenn der Vertrag in einer aktiven festen (verbuchten/versendeten) BK-Abrechnung steht (Admin: Felder schreibgeschuetzt)."""
    if vertrag is None or vertrag.pk is None or getattr(vertrag._state, 'adding', False):
        return False
    return bool(_verbuchte_abrechnungen_des_vertrags(vertrag))


def bk_verbucht_sperrfehler(vertrag) -> dict[str, str]:
    """Fehler je Feld (Stufe 6c-4): Nach der Verbuchung einer BK-Abrechnung sind Einheit, Beginn, USt-Option und USt-Satz des Vertrags gesperrt (jede Aenderung);
    das Vertragsende nur, wenn es sich aendert und das fruehere der beiden Enden (alt/neu, ohne Ende = unbegrenzt) nicht nach dem groessten Zeitraumende
    der verbuchten Abrechnungen liegt. Eine spaetere Kuendigung bleibt damit moeglich. Massgeblich sind nur aktive feste Versionen (verbucht/versendet);
    nach dem Storno der Kette ist alles frei. Neue Vertraege: nichts gesperrt."""
    if vertrag._state.adding or vertrag.pk is None:
        return {}
    from datetime import date as _date
    from apps.personen.models import Mietvertrag
    gespeichert = Mietvertrag.objects.filter(pk=vertrag.pk).values('einheit_id', 'beginn', 'umsatzsteuer_option', 'ust_satz', 'ende').first()
    if gespeichert is None:
        return {}
    alt_neu = {
        'einheit': (gespeichert['einheit_id'], vertrag.einheit_id),
        'beginn': (gespeichert['beginn'], vertrag.beginn),
        'umsatzsteuer_option': (bool(gespeichert['umsatzsteuer_option']), bool(vertrag.umsatzsteuer_option)),
        'ust_satz': (Decimal(str(gespeichert['ust_satz'])), Decimal(str(vertrag.ust_satz))),
    }
    geaendert = [feld for feld, (alt, neu) in alt_neu.items() if alt != neu]
    ende_alt, ende_neu = gespeichert['ende'], vertrag.ende
    if ende_alt != ende_neu:
        geaendert.append('ende')
    if not geaendert:
        return {}
    abrechnungen = _verbuchte_abrechnungen_des_vertrags(vertrag)
    if not abrechnungen:
        return {}
    max_bis = max(a.zeitraum_bis for a in abrechnungen)
    zeitraum = ', '.join(f'{a.zeitraum_von:%d.%m.%Y}–{a.zeitraum_bis:%d.%m.%Y}' for a in abrechnungen)
    fehler = {}
    for feld in geaendert:
        if feld == 'ende':
            unendlich = _date.max
            if min(ende_alt or unendlich, ende_neu or unendlich) <= max_bis:
                fehler['ende'] = SPERRTEXT_ENDE_VERBUCHT.format(zeitraum=zeitraum)
        else:
            fehler[feld] = SPERRTEXT_VERBUCHT.format(zeitraum=zeitraum)
    return fehler


def bk_kostenarten_sperrfehler(vertrag, neue_kostenarten) -> str:
    """Fehlertext (leer = ok): die vereinbarten Kostenarten (M2M) dürfen sich in einer BK-Abrechnung nicht mehr ändern.

    ``neue_kostenarten``: Kostenart-Objekte oder IDs des neuen Stands; ``None`` = nicht geschrieben. Gleiche Menge = keine Änderung.
    """
    if neue_kostenarten is None or vertrag._state.adding or vertrag.pk is None:
        return ''
    neu = {getattr(k, 'pk', k) for k in neue_kostenarten}
    alt = set(vertrag.bk_kostenarten.values_list('pk', flat=True))
    if neu == alt or not ist_in_bk_abrechnung(vertrag):
        return ''
    return SPERRTEXT


def kostenarten_fehler(art: str, kostenarten, bisherige_ids=()) -> str:
    """Fehlertext für die vereinbarten Kostenarten (leer = ok).

    * Bei Wohnraum sind Gewerbe-Zusatzarten (Verwaltung, Instandhaltung Gemeinschaftsflächen) nicht zulässig.
    * Neu hinzugefügte Kostenarten müssen aktiv sein (bereits gewählte inaktive bleiben erhalten).
    """
    kostenarten = list(kostenarten)
    if art == 'wohnraum':
        unzulaessig = [k.bezeichnung for k in kostenarten if not k.wohnraum_zulaessig]
        if unzulaessig:
            return (
                'Bei Wohnraum können diese Kostenarten nicht vereinbart werden: ' + ', '.join(unzulaessig) +
                '. Sie sind nur bei Gewerbe zulässig.'
            )
    inaktiv = [k.bezeichnung for k in kostenarten if not k.aktiv and k.pk not in set(bisherige_ids)]
    if inaktiv:
        return 'Diese Kostenarten sind nicht mehr aktiv und können nicht neu vereinbart werden: ' + ', '.join(inaktiv) + '.'
    return ''


def bestaetigungsfelder(art_alt: str, bestaetigt_am_alt: Optional[datetime], art_neu: str, user, jetzt: datetime) -> dict:
    """Nachweis der Bestätigung (serverseitig): Felder, die nach dem Schreiben von ``mietverhaeltnis_art`` zu setzen sind.

    * neue Art gesetzt und (geändert oder bisher unbestätigt): Zeitstempel und Benutzer;
    * Art zurückgesetzt auf '' : Nachweis wird gelöscht;
    * unverändert bestätigt: nichts ändern (leeres Ergebnis).
    """
    if not art_neu:
        return {'mietverhaeltnis_art_bestaetigt_am': None, 'mietverhaeltnis_art_bestaetigt_von': None}
    if art_neu != art_alt or bestaetigt_am_alt is None:
        return {'mietverhaeltnis_art_bestaetigt_am': jetzt, 'mietverhaeltnis_art_bestaetigt_von': user}
    return {}
