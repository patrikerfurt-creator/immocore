"""
Einwilligungen des Portal-Nutzers (Spec Portal-Einwilligung, Kap. 2/5.1).

Alle Zustimmungen und Widerrufe sind Anhänge an ``PortalEinwilligung``; der
aktuelle Stand je Art ist die jüngste Zeile. Die Verwaltung darf nur
widerrufen und die Art der Zusatzkopie eintragen, nie eine Zustimmung (E21).
"""
import logging

from django.conf import settings
from django.db import transaction

from ..models import PortalEinwilligung
from . import einheiten_service, einwilligung_text, zugang_service
from .request_info import client_ip

logger = logging.getLogger(__name__)

PE = PortalEinwilligung
WERBE_ARTEN = (PE.ART_WERBUNG_DEMME, PE.ART_WERBUNG_MAURER)
ZUSATZKOPIE_WERTE = ('keine', 'email', 'post')


class EinwilligungFehler(Exception):
    """Fachlich unzulässige Einwilligungsänderung (wird zu HTTP 400)."""


def vertretene_namen(zugang) -> list | None:
    """``None`` beim Eigentümer, sonst die Namen der vertretenen Eigentümer
    (Textvariante für Zustellungsbevollmächtigte, Architektur 10.6)."""
    if not zugang_service.ist_bevollmaechtigter(zugang):
        return None
    return [p.name for p in zugang_service.vertretene_eigentuemer(zugang)]


def _juengste(zugang, art):
    return (
        PE.objects.filter(zugang=zugang, art=art)
        .order_by('-zeitpunkt', '-id').first()
    )


def aktueller_stand(zugang) -> dict:
    """Jüngste Zeile je Art (``None``, wenn es noch keine gibt)."""
    arten = (PE.ART_PORTAL_ZUSTELLUNG, PE.ART_ZUSATZKOPIE) + WERBE_ARTEN
    return {art: _juengste(zugang, art) for art in arten}


def zustellung_gueltig(zugang) -> bool:
    """Jüngste Portal-Zustellungs-Zeile ist ``erteilt`` (versionsunabhängig)."""
    zeile = _juengste(zugang, PE.ART_PORTAL_ZUSTELLUNG)
    return zeile is not None and zeile.wert == PE.WERT_ERTEILT


def einwilligung_erforderlich(zugang) -> bool:
    """Zeile fehlt, ist widerrufen oder hat eine veraltete Textversion (R8).

    Nur die Version der Portal-Zustellung erzwingt eine neue Abfrage.
    """
    zeile = _juengste(zugang, PE.ART_PORTAL_ZUSTELLUNG)
    if zeile is None or zeile.wert != PE.WERT_ERTEILT:
        return True
    return zeile.text_version != einwilligung_text.text_version_fuer(vertretene_namen(zugang))


def sperre_aktiv(zugang) -> bool:
    """Ob der Zugang jetzt gesperrt ist (Schalter an UND Einwilligung nötig)."""
    return bool(settings.PORTAL_EINWILLIGUNG_AKTIV) and einwilligung_erforderlich(zugang)


def _herkunft(request) -> dict:
    if request is None:
        return {'ip': None, 'user_agent': '', 'forwarded_for_roh': '',
                'portal_session_id': None}
    ip, forwarded = client_ip(request)
    session = getattr(request, 'portal_session', None)
    return {
        'ip': ip,
        'user_agent': request.META.get('HTTP_USER_AGENT', ''),
        'forwarded_for_roh': forwarded[:255],
        'portal_session_id': session.id if session is not None else None,
    }


def _schreibe_zeile(zugang, art, wert, *, quelle, request=None, erfasst_von=None):
    version, text, sha = einwilligung_text.text_mit_hash(art, wert, vertretene_namen(zugang))
    return PE.objects.create(
        zugang=zugang, person=zugang.person, art=art, wert=wert,
        text_version=version, text=text, text_sha256=sha, quelle=quelle,
        erfasst_von=erfasst_von, **_herkunft(request),
    )


def _akteur(request, mitarbeiter, portal_quelle):
    """Quelle und ``erfasst_von`` der Änderung; genau ein Akteur ist Pflicht."""
    if (request is None) == (mitarbeiter is None):
        raise EinwilligungFehler('Entweder Portal-Request oder Mitarbeiter angeben.')
    if request is not None:
        return portal_quelle, None
    user = getattr(mitarbeiter, 'user', mitarbeiter)
    return PE.QUELLE_VERWALTUNG, user


def _pruefe_zusatzkopie(wert):
    if wert not in ZUSATZKOPIE_WERTE:
        raise EinwilligungFehler('Ungültige Auswahl für die zusätzliche Kopie.')


def speichere_erstanmeldung(zugang, request, daten: dict) -> list:
    """Speichert die Willkommen-Seite atomar (alles oder nichts).

    ``daten``: ``zustellung`` (Pflicht, True), ``zusatzkopie`` (Vorgabe
    ``keine``), ``werbung_demme``, ``werbung_maurer``. Schreibt immer
    ``portal_zustellung`` und ``zusatzkopie``; Werbung nur bei neuem Haken oder
    geändertem Text (bzw. als Widerruf, wenn ein früherer Haken jetzt fehlt).
    """
    if daten.get('zustellung') is not True:
        raise EinwilligungFehler(einwilligung_text.ZUSTELLUNG_HINWEIS_OHNE)
    kopie = daten.get('zusatzkopie') or PE.WERT_KEINE
    _pruefe_zusatzkopie(kopie)
    if request is None or getattr(request, 'portal_session', None) is None:
        raise EinwilligungFehler('Ohne Portal-Sitzung ist keine Erstanmeldung möglich.')

    with transaction.atomic():
        zeilen = [
            _schreibe_zeile(zugang, PE.ART_PORTAL_ZUSTELLUNG, PE.WERT_ERTEILT,
                            quelle=PE.QUELLE_ERSTANMELDUNG, request=request),
            _schreibe_zeile(zugang, PE.ART_ZUSATZKOPIE, kopie,
                            quelle=PE.QUELLE_ERSTANMELDUNG, request=request),
        ]
        for art in WERBE_ARTEN:
            wunsch = bool(daten.get(art))
            aktuell = _juengste(zugang, art)
            erteilt = aktuell is not None and aktuell.wert == PE.WERT_ERTEILT
            # Geänderter Wortlaut braucht einen neuen Nachweis: Die alte Zeile
            # belegt nur den alten Text (z. B. ohne Weitergabe an Maurer).
            text_neu = erteilt and aktuell.text_sha256 != einwilligung_text.text_mit_hash(
                art, PE.WERT_ERTEILT, vertretene_namen(zugang))[2]
            if wunsch and (not erteilt or text_neu):
                wert = PE.WERT_ERTEILT
            elif not wunsch and erteilt:
                wert = PE.WERT_WIDERRUFEN
            else:
                continue
            zeilen.append(_schreibe_zeile(zugang, art, wert,
                                          quelle=PE.QUELLE_ERSTANMELDUNG, request=request))
    return zeilen


def aendere_zusatzkopie(zugang, wert, request=None, mitarbeiter=None):
    """Neue Zusatzkopie-Zeile; ``None``, wenn sich nichts ändert."""
    _pruefe_zusatzkopie(wert)
    quelle, user = _akteur(request, mitarbeiter, PE.QUELLE_MEINE_DATEN)
    aktuell = _juengste(zugang, PE.ART_ZUSATZKOPIE)
    if aktuell is not None and aktuell.wert == wert:
        return None
    return _schreibe_zeile(zugang, PE.ART_ZUSATZKOPIE, wert, quelle=quelle,
                           request=request, erfasst_von=user)


def werbung_erteilen(zugang, art, request):
    """Sofort wirksam, kein Double-Opt-In, keine Mail (E16/R6). Nur im Portal."""
    if art not in WERBE_ARTEN:
        raise EinwilligungFehler('Unbekannte Werbe-Einwilligung.')
    if request is None:
        raise EinwilligungFehler('Eine Zustimmung kann nur der Nutzer selbst im Portal geben.')
    aktuell = _juengste(zugang, art)
    if aktuell is not None and aktuell.wert == PE.WERT_ERTEILT:
        return None
    return _schreibe_zeile(zugang, art, PE.WERT_ERTEILT,
                           quelle=PE.QUELLE_MEINE_DATEN, request=request)


def werbung_widerrufen(zugang, art, request=None, mitarbeiter=None):
    if art not in WERBE_ARTEN:
        raise EinwilligungFehler('Unbekannte Werbe-Einwilligung.')
    quelle, user = _akteur(request, mitarbeiter, PE.QUELLE_MEINE_DATEN)
    aktuell = _juengste(zugang, art)
    if aktuell is None or aktuell.wert != PE.WERT_ERTEILT:
        return None
    return _schreibe_zeile(zugang, art, PE.WERT_WIDERRUFEN, quelle=quelle,
                           request=request, erfasst_von=user)


def _system_user():
    from django.contrib.auth import get_user_model
    User = get_user_model()
    return (
        User.objects.filter(is_superuser=True).order_by('id').first()
        or User.objects.filter(is_staff=True).order_by('id').first()
        or User.objects.order_by('id').first()
    )


def _melde_widerruf_aufgaben(zugang, ausloeser) -> int:
    """Je Objekt der aktiven Eigentumsverhältnisse eine Aufgabe für die Verwaltung.

    Bei einem Bevollmächtigten zählen die Objekte ALLER vertretenen Eigentümer;
    ohne Vertretene (Typ 100, ruhender Zugang) die der Person selbst."""
    from apps.buchhaltung.models import FrontofficeAufgabe

    benutzer = ausloeser or _system_user()
    betroffene = zugang_service.vertretene_eigentuemer(zugang, frisch=True) or [zugang.person]
    objekte = {}
    for eigentuemer in betroffene:
        for ev in einheiten_service.aktive_evs(eigentuemer):
            objekte[ev.einheit.objekt_id] = ev.einheit.objekt
    if zugang_service.ist_bevollmaechtigter(zugang):
        wer = (f'{zugang.person.name} (Zustellungsbevollmächtigter für '
               f'{", ".join(p.name for p in betroffene)})')
    else:
        wer = zugang.person.name
    if benutzer is None or not objekte:
        logger.warning('Portal-Widerruf ohne Objekt/Benutzer, keine Aufgabe (%s).',
                       zugang.person)
        return 0
    for objekt in objekte.values():
        FrontofficeAufgabe.objects.create(
            objekt=objekt, aufgabe_typ='portal_zustellung',
            beschreibung=(
                f'{wer} hat die Zustellung über das Portal widerrufen. '
                'Der Portal-Zugang ist beendet; Schreiben gehen wieder per E-Mail '
                '(nur mit Zustimmung) oder Post.'
            ),
            erstellt_von=benutzer,
        )
    return len(objekte)


def zustellung_widerrufen(zugang, request=None, mitarbeiter=None):
    """Widerruf der Portal-Zustellung (E7), atomar.

    Neue Zeile ``widerrufen``, laufende Sitzungen werden gelöscht,
    ``zugang.aktiv`` bleibt unverändert (der Zugang scheitert an der fehlenden
    Zustimmung), je Objekt eine Aufgabe für die Verwaltung.
    """
    quelle, user = _akteur(request, mitarbeiter, PE.QUELLE_MEINE_DATEN)
    with transaction.atomic():
        if not zustellung_gueltig(zugang):
            raise EinwilligungFehler('Es liegt keine Zustimmung zur Portal-Zustellung vor.')
        zeile = _schreibe_zeile(zugang, PE.ART_PORTAL_ZUSTELLUNG, PE.WERT_WIDERRUFEN,
                                quelle=quelle, request=request, erfasst_von=user)
        zugang.sessions.all().delete()
        _melde_widerruf_aufgaben(zugang, user)
    return zeile


def verlauf(zugang) -> list:
    """Alle Zeilen, jüngste zuerst (für die Verwaltung)."""
    return list(PE.objects.filter(zugang=zugang).order_by('-zeitpunkt', '-id'))
