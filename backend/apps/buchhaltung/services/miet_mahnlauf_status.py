"""Rein lesender Bereitschaftsstatus des Miet-Mahnwesens (Stufe 4f-0).

Zeigt proaktiv, woran der Miet-Mahnlauf (Stufe 4d) scheitern wuerde, statt erst bei der ersten Aktion
(``pruefe_gate``, ``BasiszinsFehlt``, ``BundeslandFehlt``, ``MahnKonfigFehlt``, ``MahnBlockade``):

* ``gate_aktiv``                MIET_MAHNWESEN_AKTIV (``miet_mahnwesen.ist_aktiv``)
* ``basiszins``                 fehlende Halbjahre (laufendes Halbjahr und das davor) + Quelle des juengsten Satzes
* ``objekte_ohne_bundesland``   ZH/SEV-Objekte mit Mietvertraegen, deren Bundesland fuer die Werktagsrechnung
                                nicht verwendbar ist (``werktage.pruefe_bundesland``: leer oder unbekannt)
* ``mahn_einstellung_vorhanden`` / ``objekte_ohne_mahn_einstellung``  ``MahnEinstellung`` je Objekt
* ``vorlagen``                  aktive Miet-Mahnvorlage (global) mit freigegebener Version

Keine Schreibzugriffe, keine Seiteneffekte. Jeder Teilcheck ist gekapselt: bei einem Fehler wird das Feld ``None``
und der Fehler nur geloggt - der Status selbst wirft nie.

Bewusst NICHT enthalten: Zahlungsverkehrskonto je Objekt. Es gibt dafuer keine wiederverwendbare Pruefung (die
Abfrage steckt inline in ``sepa_lastschrift.generiere_pain008``), und der Mahnlauf selbst braucht es nicht.
"""
from __future__ import annotations

import logging
from datetime import date

from apps.buchhaltung.services import miet_mahnwesen
from apps.buchhaltung.services.basiszins_service import basiszins_fuer_halbjahr, BasiszinsFehlt, halbjahresbeginn
from apps.buchhaltung.services.werktage import BundeslandFehlt, pruefe_bundesland

logger = logging.getLogger(__name__)


def _teilcheck(name: str, funktion, *args):
    """Fuehrt einen Teilcheck aus; jeder Fehler wird geloggt und ergibt ``None`` (nie Fehlerweitergabe)."""
    try:
        return funktion(*args)
    except Exception:  # noqa: BLE001 - Statusendpunkt darf nie an einem Teilcheck scheitern
        logger.warning('Miet-Mahnlauf-Status: Teilcheck %s fehlgeschlagen', name, exc_info=True)
        return None


def _vorheriger_halbjahresbeginn(beginn: date) -> date:
    return date(beginn.year, 1, 1) if beginn.month == 7 else date(beginn.year - 1, 7, 1)


def benoetigte_halbjahre(stichtag: date) -> list:
    """Halbjahresbeginne, fuer die der Basiszins mindestens vorliegen muss: das vorherige und das laufende Halbjahr.

    Die exakte Menge haengt vom frueheren Verzugsbeginn je offener Hauptforderung ab (Segmentierung in
    ``miet_verzugszins_service``); sie ist ohne vollstaendige Neubewertung nicht billig lesbar - daher dieser
    Mindestumfang.
    """
    laufend = halbjahresbeginn(stichtag)
    return [_vorheriger_halbjahresbeginn(laufend), laufend]


def _halbjahr_label(beginn: date) -> str:
    return f'{beginn:%Y-%m}'


def _fehlende_halbjahre(stichtag: date) -> list:
    fehlend = []
    for beginn in benoetigte_halbjahre(stichtag):
        try:
            basiszins_fuer_halbjahr(beginn)
        except BasiszinsFehlt:
            fehlend.append(_halbjahr_label(beginn))
    return fehlend


def _letzte_quelle():
    from apps.buchhaltung.models import Basiszinssatz

    quelle = Basiszinssatz.objects.order_by('-gueltig_ab').values_list('quelle', flat=True).first()
    return quelle or None


def _basiszins(stichtag: date) -> dict:
    return {
        'halbjahre_fehlend': _teilcheck('basiszins.halbjahre', _fehlende_halbjahre, stichtag),
        'letzte_quelle': _teilcheck('basiszins.quelle', _letzte_quelle),
    }


def _mietobjekte() -> list:
    """ZH/SEV-Objekte mit mindestens einem Mietvertrag, nach Bezeichnung (eine Abfrage)."""
    from apps.objekte.models import Objekt

    return list(
        Objekt.objects.filter(
            objekt_typ__in=miet_mahnwesen.MIETOBJEKT_TYPEN, einheiten__mietvertraege__isnull=False,
        ).distinct().order_by('bezeichnung').only('id', 'bezeichnung', 'bundesland')
    )


def _als_liste(objekte) -> list:
    return [{'id': str(o.id), 'bezeichnung': o.bezeichnung} for o in objekte]


def _bundesland_ungueltig(objekt) -> bool:
    try:
        pruefe_bundesland(objekt.bundesland)
    except BundeslandFehlt:
        return True
    return False


def _ohne_bundesland(objekte) -> list:
    return _als_liste(o for o in objekte if _bundesland_ungueltig(o))


def _ohne_mahn_einstellung(objekte) -> list:
    from apps.buchhaltung.models import MahnEinstellung

    mit = set(MahnEinstellung.objects.filter(objekt__in=[o.id for o in objekte]).values_list('objekt_id', flat=True))
    return _als_liste(o for o in objekte if o.id not in mit)


def _vorlage_freigegeben(code: str) -> bool:
    from apps.korrespondenz.services import vorlage_service

    try:
        vorlage_service.aktive_version(vorlage_service.aufloesen(code, None))
    except vorlage_service.VorlageNichtGefunden:
        return False
    return True


def _vorlagen() -> dict:
    from apps.korrespondenz.services import mahn_anbindung_service as anbindung

    return {
        'mahnung_1_freigegeben': _vorlage_freigegeben(anbindung.VORLAGE_MIET_FRUEHERE),
        'mahnung_2_freigegeben': _vorlage_freigegeben(anbindung.VORLAGE_MIET_LETZTE),
    }


def ermittle_status(stichtag: date | None = None) -> dict:
    """Bereitschaftsstatus des Miet-Mahnwesens (nur lesend, wirft nicht)."""
    stichtag = stichtag or _teilcheck('heute', miet_mahnwesen.heute) or date.today()
    objekte = _teilcheck('objekte', _mietobjekte)
    ohne_einstellung = None if objekte is None else _teilcheck('mahn_einstellung', _ohne_mahn_einstellung, objekte)
    return {
        'gate_aktiv': _teilcheck('gate', miet_mahnwesen.ist_aktiv),
        'basiszins': _basiszins(stichtag),
        'objekte_ohne_bundesland': None if objekte is None else _teilcheck('bundesland', _ohne_bundesland, objekte),
        'mahn_einstellung_vorhanden': None if ohne_einstellung is None else not ohne_einstellung,
        'objekte_ohne_mahn_einstellung': ohne_einstellung,
        'vorlagen': _teilcheck('vorlagen', _vorlagen),
    }
