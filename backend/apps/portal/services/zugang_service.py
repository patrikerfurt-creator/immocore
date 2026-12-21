"""
Zugangs- und Token-Logik des Eigentümer-Portals (Spec 1a, Kap. 3).

Alle drei Link-Typen (Einladung, Magic Link, E-Mail-Bestätigung) laufen
über dieselbe Einlöse-Funktion ``loese_token_ein`` — damit kann die
Einmalverwendung nicht in einem der Flows versehentlich fehlen.
"""
import logging
from datetime import timedelta
from uuid import UUID

from django.core.cache import cache
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from apps.personen.models import Person
from ..models import (
    EINLADUNG_GUELTIG_STUNDEN,
    EMAIL_BESTAETIGUNG_GUELTIG_STUNDEN,
    MAGIC_LINK_GUELTIG_MINUTEN,
    SEPA_MANDAT_BESTAETIGUNG_GUELTIG_STUNDEN,
    SESSION_GUELTIG_STUNDEN,
    PortalSession,
    PortalToken,
    PortalZugang,
)

logger = logging.getLogger(__name__)


# Rate-Limiting (Spec Kap. 3.3): max. 5 Magic-Link-Anfragen je
# E-Mail-Adresse pro Stunde.
MAGIC_LINK_MAX_PRO_STUNDE = 5
_RATE_LIMIT_FENSTER_SEKUNDEN = 3600


class PortalFehler(Exception):
    """Basisklasse für fachliche Portal-Fehler."""


class TokenUngueltig(PortalFehler):
    """Token existiert nicht, ist abgelaufen oder wurde bereits verwendet."""


class ZugangGesperrt(PortalFehler):
    """Der Zugang existiert, ist aber deaktiviert."""


class RateLimitErreicht(PortalFehler):
    """Zu viele Magic-Link-Anfragen für dieselbe Adresse."""


class EinladungNichtMoeglich(PortalFehler):
    """Die Person darf (derzeit) nicht eingeladen werden; Text für die Verwaltung."""


class EigentuemerWahlFehler(PortalFehler):
    """Eigentümer-Auswahl fehlt oder ist mehrdeutig (wird zu HTTP 400)."""


PERSON_TYP_EIGENTUEMER = '100'
PERSON_TYP_BEVOLLMAECHTIGTER = '500'
PORTAL_PERSON_TYPEN = (PERSON_TYP_EIGENTUEMER, PERSON_TYP_BEVOLLMAECHTIGTER)

RUHT_BEVOLLMAECHTIGTER = 'bevollmaechtigter'
RUHT_NEU_EINLADEN = 'neu_einladen'
RUHT_KEINE_VERTRETENEN = 'keine_vertretenen'

HINWEIS_EIGENTUEMER_WAEHLEN = 'Bitte wählen Sie einen Eigentümer.'


# ---------------------------------------------------------------------------
# E-Mail-Auflösung
# ---------------------------------------------------------------------------

def person_email(person: Person) -> str:
    """Erste brauchbare E-Mail-Adresse einer Person.

    ``Person.emails`` (JSON-Liste) ist das neue Feld, ``Person.email`` das
    Legacy-Feld; beide sind im Bestand gefüllt. Einträge der JSON-Liste
    können Strings oder Dicts sein. Gleiche Reihenfolge wie in
    ``apps.versammlung.services.einladung_service._erste_email`` — bewusst
    identisches Verhalten, damit Einladungsmail und Portal-Login dieselbe
    Adresse verwenden.
    """
    for eintrag in (person.emails or []):
        if isinstance(eintrag, str) and eintrag.strip():
            return eintrag.strip()
        if isinstance(eintrag, dict):
            for schluessel in ('adresse', 'email', 'wert'):
                wert = (eintrag.get(schluessel) or '').strip()
                if wert:
                    return wert
    return (person.email or '').strip()


def zustell_email(person: Person) -> str:
    """Adresse, an die Portal-Mails tatsächlich gehen.

    Ist ein Zustellungsbevollmächtigter hinterlegt, dessen Adresse — sonst die
    der Person selbst. Bewusst getrennt von ``person_email`` (das die eigene
    Identitäts-/Login-Adresse der Person liefert und von der Selbstverwaltung
    der Stammdaten genutzt wird).
    """
    return person_email(person.zustell_adressat())


# ---------------------------------------------------------------------------
# Für wen handelt dieser Zugang? (Architektur 10.1)
# ---------------------------------------------------------------------------

def ist_bevollmaechtigter(zugang: PortalZugang) -> bool:
    return zugang.person.person_typ == PERSON_TYP_BEVOLLMAECHTIGTER


def _vertretene_von(bevollmaechtigter: Person) -> list[Person]:
    return list(
        bevollmaechtigter.vertretene_personen
        .filter(person_typ=PERSON_TYP_EIGENTUEMER)
        .order_by('nachname', 'vorname')
    )


def ruht_grund(zugang: PortalZugang) -> str | None:
    """Warum der Zugang gerade nicht nutzbar ist (live berechnet), sonst ``None``.

    * ``bevollmaechtigter``: die Person hat aktuell einen Bevollmächtigten (E19).
    * ``neu_einladen``: der Bevollmächtigte wurde ausgetragen, der Zugang wacht
      nicht von selbst auf (10.11); erst ``lade_ein`` setzt ``ruht_seit`` zurück.
    * ``keine_vertretenen``: ein Bevollmächtigter ohne vertretene Eigentümer.
    """
    person = zugang.person
    if person.person_typ == PERSON_TYP_BEVOLLMAECHTIGTER:
        if person.vertretene_personen.filter(person_typ=PERSON_TYP_EIGENTUEMER).exists():
            return None
        return RUHT_KEINE_VERTRETENEN
    if person.zustellungsbevollmaechtigter_id:
        return RUHT_BEVOLLMAECHTIGTER
    if zugang.ruht_seit is not None:
        return RUHT_NEU_EINLADEN
    return None


def markiere_ruhend(zugang: PortalZugang) -> None:
    """Defensiv: ``ruht_seit`` setzen, falls der Bevollmächtigte am Signal vorbei
    (z. B. per ``QuerySet.update``) eingetragen wurde. Nur wenn leer."""
    if zugang.ruht_seit is None and ruht_grund(zugang) == RUHT_BEVOLLMAECHTIGTER:
        jetzt = timezone.now()
        PortalZugang.objects.filter(pk=zugang.pk, ruht_seit__isnull=True).update(ruht_seit=jetzt)
        zugang.ruht_seit = jetzt


def vertretene_eigentuemer(zugang: PortalZugang, frisch: bool = False) -> list[Person]:
    """Die Eigentümer, für die dieser Zugang handelt.

    Typ 100: die Person selbst (leer, wenn der Zugang ruht). Typ 500: ihre
    vertretenen Typ-100-Personen. Das Ergebnis wird am Zugang-Objekt gemerkt
    (eine Abfrage je Request); ``frisch=True`` erzwingt eine neue Abfrage
    (für Prüfungen in Schreibpfaden mit langem Abstand zur Anforderung).
    """
    if not frisch:
        gemerkt = getattr(zugang, '_portal_vertretene', None)
        if gemerkt is not None:
            return gemerkt
    person = zugang.person
    if person.person_typ == PERSON_TYP_BEVOLLMAECHTIGTER:
        ergebnis = _vertretene_von(person)
    elif person.person_typ == PERSON_TYP_EIGENTUEMER and ruht_grund(zugang) is None:
        ergebnis = [person]
    else:
        ergebnis = []
    zugang._portal_vertretene = ergebnis
    return ergebnis


def rolle_von(zugang: PortalZugang) -> str:
    return 'bevollmaechtigter' if ist_bevollmaechtigter(zugang) else 'eigentuemer'


def vertretene_kurz(zugang: PortalZugang) -> list[dict]:
    """``[{id, name, personennummer}]`` der Vertretenen (für Kontext und Antworten)."""
    return [
        {'id': p.pk, 'name': p.name, 'personennummer': p.personennummer or ''}
        for p in vertretene_eigentuemer(zugang)
    ]


def _finde_eigentuemer(zugang: PortalZugang, wert) -> Person:
    """Löst eine vom Client gewählte Eigentümer-ID NUR gegen die serverseitige
    Liste auf. Fremde oder ungültige IDs: 404 (nie 403 — keine Existenzbestätigung)."""
    try:
        gesucht = UUID(str(wert).strip())
    except (ValueError, AttributeError):
        raise Http404('Eigentümer nicht gefunden.')
    for person in vertretene_eigentuemer(zugang):
        if person.pk == gesucht:
            return person
    raise Http404('Eigentümer nicht gefunden.')


def eigentuemer_auswahl(zugang: PortalZugang, wert=None) -> list[Person]:
    """Leer/``None`` → alle Vertretenen, sonst genau der gewählte (sonst 404)."""
    if wert is None or str(wert).strip() == '':
        return list(vertretene_eigentuemer(zugang))
    return [_finde_eigentuemer(zugang, wert)]


def eigentuemer_einzeln(zugang: PortalZugang, wert=None) -> Person:
    """Genau ein Eigentümer für Schreibaktionen. Bei mehreren Vertretenen ist die
    Angabe Pflicht (``EigentuemerWahlFehler``), bei genau einem implizit."""
    if wert is not None and str(wert).strip() != '':
        return _finde_eigentuemer(zugang, wert)
    vertretene = vertretene_eigentuemer(zugang)
    if len(vertretene) == 1:
        return vertretene[0]
    if not vertretene:
        raise Http404('Eigentümer nicht gefunden.')
    raise EigentuemerWahlFehler(HINWEIS_EIGENTUEMER_WAEHLEN)


def finde_zugang_per_email(email: str):
    """Aktiver, nicht ruhender Zugang zu einer E-Mail-Adresse, sonst ``None``.

    Gesucht wird ausschließlich über die Login-Adresse der Zugangs-Person
    (``person_email``), NICHT über ``email_pending`` (unbestätigt) und NICHT
    mehr über die Adresse eines Zustellungsbevollmächtigten: der Bevollmächtigte
    hat einen eigenen Zugang (10.4). Bei mehreren Treffern wird kein Zugang
    geliefert und ein Fehler geloggt — eine Adresse muss genau einen Zugang
    bezeichnen.

    Die Schleife statt eines DB-Filters ist Absicht: ``Person.emails`` ist
    ein JSONField mit heterogenen Einträgen (Strings wie Dicts), das sich
    nicht zuverlässig in ein ``__contains`` übersetzen lässt.
    """
    gesucht = (email or '').strip().lower()
    if not gesucht:
        return None

    treffer = [
        zugang for zugang in (
            PortalZugang.objects.select_related('person').filter(aktiv=True)
        )
        if person_email(zugang.person).lower() == gesucht and ruht_grund(zugang) is None
    ]
    if len(treffer) > 1:
        logger.error(
            'Portal: Login-Adresse %s gehört zu %d aktiven Zugängen - kein Magic Link.',
            gesucht, len(treffer),
        )
        return None
    return treffer[0] if treffer else None


# ---------------------------------------------------------------------------
# Token erzeugen
# ---------------------------------------------------------------------------

def _erzeuge_token(zugang: PortalZugang, typ: str, gueltig_bis, ziel_email: str = '') -> PortalToken:
    return PortalToken.objects.create(
        zugang=zugang, typ=typ, gueltig_bis=gueltig_bis, ziel_email=ziel_email,
    )


def _entwerte_offene_token(zugang: PortalZugang, typ: str) -> None:
    """Ältere, noch offene Token desselben Typs entwerten.

    Sonst blieben nach mehreren Anfragen mehrere gültige Magic Links
    gleichzeitig im Umlauf — jede versendete Mail wäre ein eigener,
    dauerhaft nutzbarer Schlüssel.
    """
    (
        PortalToken.objects
        .filter(zugang=zugang, typ=typ, verbraucht_am__isnull=True)
        .update(verbraucht_am=timezone.now())
    )


def _login_adresse_vergeben(email: str, ausser_person: Person) -> bool:
    """Ob die Adresse schon Login-Adresse eines anderen aktiven, nicht ruhenden Zugangs ist."""
    gesucht = (email or '').strip().lower()
    for zugang in PortalZugang.objects.select_related('person').filter(aktiv=True):
        if zugang.person_id == ausser_person.pk:
            continue
        if person_email(zugang.person).lower() == gesucht and ruht_grund(zugang) is None:
            return True
    return False


def pruefe_einladbar(person: Person) -> str:
    """Prüft die Einladungsregeln und liefert die Login-Adresse (``person_email``).

    Zulässig: Typ 100 ohne Bevollmächtigten, Typ 500 mit mindestens einem
    vertretenen Eigentümer (E18/E19). Wirft ``EinladungNichtMoeglich`` mit
    Nutzertext.
    """
    if person.person_typ not in PORTAL_PERSON_TYPEN:
        raise EinladungNichtMoeglich(
            'Ein Portal-Zugang ist nur für Eigentümer und Zustellungsbevollmächtigte vorgesehen.')
    _pruefe_kein_bevollmaechtigter(person)
    if (person.person_typ == PERSON_TYP_BEVOLLMAECHTIGTER
            and not person.vertretene_personen.filter(person_typ=PERSON_TYP_EIGENTUEMER).exists()):
        raise EinladungNichtMoeglich(
            'Für diesen Zustellungsbevollmächtigten ist kein Eigentümer eingetragen.')
    empfaenger = person_email(person)
    if not empfaenger:
        raise EinladungNichtMoeglich('Für diese Person ist keine E-Mail-Adresse hinterlegt.')
    if _login_adresse_vergeben(empfaenger, person):
        raise EinladungNichtMoeglich(
            'Diese E-Mail-Adresse ist bereits Login-Adresse eines anderen Portal-Zugangs. '
            'Bitte hinterlegen Sie eine eigene Adresse.')
    return empfaenger


def _pruefe_kein_bevollmaechtigter(person: Person) -> None:
    if person.person_typ == PERSON_TYP_EIGENTUEMER and person.zustellungsbevollmaechtigter_id:
        raise EinladungNichtMoeglich(
            f'Für diese Person ist {person.zustellungsbevollmaechtigter.name} als '
            'Zustellungsbevollmächtigter eingetragen. '
            'Bitte laden Sie den Bevollmächtigten ein.')


@transaction.atomic
def lade_ein(person: Person, mitarbeiter=None) -> tuple[PortalZugang, PortalToken]:
    """Portal-Zugang anlegen (falls nötig) und Einladungs-Token erzeugen.

    Idempotent bezogen auf den Zugang: eine erneute Einladung legt keinen
    zweiten Zugang an, sondern erzeugt einen frischen Einladungslink.
    Ein bereits aktivierter Zugang wird dabei NICHT zurückgesetzt —
    ``erstaktivierung_am`` bleibt als Historie erhalten. Eine neue Einladung
    beendet das Ruhen nach einem ausgetragenen Bevollmächtigten (``ruht_seit``);
    solange einer eingetragen ist, wird nicht eingeladen (E19).
    """
    _pruefe_kein_bevollmaechtigter(person)
    zugang, neu = PortalZugang.objects.get_or_create(
        person=person,
        defaults={'eingeladen_von': mitarbeiter, 'eingeladen_am': timezone.now()},
    )
    if not neu:
        zugang.eingeladen_von = mitarbeiter or zugang.eingeladen_von
        zugang.eingeladen_am = timezone.now()
        if not zugang.aktiv:
            zugang.aktiv = True
        # Neue Einladung = Aufwachen nach einem Bevollmächtigten (10.11).
        zugang.ruht_seit = None
        zugang.save(update_fields=[
            'eingeladen_von', 'eingeladen_am', 'aktiv', 'ruht_seit', 'geaendert_am',
        ])

    _entwerte_offene_token(zugang, PortalToken.TYP_EINLADUNG)
    token = _erzeuge_token(
        zugang,
        PortalToken.TYP_EINLADUNG,
        timezone.now() + timedelta(hours=EINLADUNG_GUELTIG_STUNDEN),
    )
    return zugang, token


def _rate_limit_schluessel(email: str) -> str:
    return f'portal:magic:{email.strip().lower()}'


def pruefe_rate_limit(email: str) -> None:
    """Zählt eine Magic-Link-Anfrage und wirft bei Überschreitung.

    Bewusst VOR der Prüfung, ob es den Zugang überhaupt gibt: sonst wäre
    aus dem unterschiedlichen Verhalten ablesbar, welche Adressen im
    System existieren (Enumeration, Spec Kap. 3.2).
    """
    schluessel = _rate_limit_schluessel(email)
    try:
        # Legt den Zähler mit TTL an, falls er noch nicht existiert — ``incr``
        # allein würde bei fehlendem Schlüssel scheitern und (je nach Backend)
        # einen Zähler ohne Ablaufzeit hinterlassen.
        cache.get_or_set(schluessel, 0, _RATE_LIMIT_FENSTER_SEKUNDEN)
        anzahl = cache.incr(schluessel)
    except ValueError:
        # Schlüssel zwischen get_or_set und incr abgelaufen — neu beginnen.
        cache.set(schluessel, 1, _RATE_LIMIT_FENSTER_SEKUNDEN)
        anzahl = 1
    except Exception:
        # Cache-Ausfall darf den Login nicht blockieren; das Rate-Limit ist
        # ein Missbrauchsschutz, keine Sicherheitsgrenze.
        logger.exception('Rate-Limit-Zähler nicht verfügbar — Anfrage wird durchgelassen.')
        return

    if anzahl > MAGIC_LINK_MAX_PRO_STUNDE:
        raise RateLimitErreicht(
            f'Mehr als {MAGIC_LINK_MAX_PRO_STUNDE} Anfragen pro Stunde.'
        )


@transaction.atomic
def erzeuge_magic_link(zugang: PortalZugang) -> PortalToken:
    _entwerte_offene_token(zugang, PortalToken.TYP_MAGIC)
    return _erzeuge_token(
        zugang,
        PortalToken.TYP_MAGIC,
        timezone.now() + timedelta(minutes=MAGIC_LINK_GUELTIG_MINUTEN),
    )


@transaction.atomic
def erzeuge_email_bestaetigung(zugang: PortalZugang, neue_email: str) -> PortalToken:
    _entwerte_offene_token(zugang, PortalToken.TYP_EMAIL_BESTAETIGUNG)
    return _erzeuge_token(
        zugang,
        PortalToken.TYP_EMAIL_BESTAETIGUNG,
        timezone.now() + timedelta(hours=EMAIL_BESTAETIGUNG_GUELTIG_STUNDEN),
        ziel_email=neue_email.strip(),
    )


@transaction.atomic
def erzeuge_sepa_mandat_token(zugang: PortalZugang) -> PortalToken:
    """Bestätigungs-Token für ein SEPA-Mandat (24 h), ältere werden entwertet."""
    _entwerte_offene_token(zugang, PortalToken.TYP_SEPA_MANDAT)
    return _erzeuge_token(
        zugang,
        PortalToken.TYP_SEPA_MANDAT,
        timezone.now() + timedelta(hours=SEPA_MANDAT_BESTAETIGUNG_GUELTIG_STUNDEN),
    )


# ---------------------------------------------------------------------------
# Token einlösen
# ---------------------------------------------------------------------------

def _pruefe_gueltig(tok: PortalToken | None) -> PortalToken:
    """Gemeinsame Gültigkeitsprüfung von ``pruefe_token`` und ``loese_token_ein``.

    Der Fehlertext ist bewusst für alle Fälle identisch — er darf nicht
    verraten, ob ein Token existiert, abgelaufen oder schon benutzt ist.
    """
    if tok is None or not tok.ist_gueltig():
        raise TokenUngueltig('Dieser Link ist ungültig oder abgelaufen.')
    if not tok.zugang.aktiv:
        raise ZugangGesperrt('Dieser Zugang ist nicht aktiv.')
    grund = ruht_grund(tok.zugang)
    if grund:
        # Läuft ``loese_token_ein`` (atomar), wird dieses Markieren mit dem Fehler
        # zurückgerollt; primär setzt das Person-Signal ``ruht_seit``.
        markiere_ruhend(tok.zugang)
        raise ZugangGesperrt(f'Dieser Zugang ruht ({grund}).')
    return tok


def pruefe_token(token_wert: str, erwartete_typen: tuple[str, ...]) -> PortalToken:
    """Prüft einen Token, OHNE ihn zu verbrauchen (kein ``select_for_update``).

    Für lesende Vorschauen: Mail-Scanner und Link-Vorschauen rufen solche
    Endpunkte ab, der Einmal-Token darf dadurch nicht verbraucht werden.
    Wirft ``TokenUngueltig`` bzw. ``ZugangGesperrt``.
    """
    tok = (
        PortalToken.objects
        .select_related('zugang', 'zugang__person')
        .filter(token=(token_wert or '').strip(), typ__in=erwartete_typen)
        .first()
    )
    return _pruefe_gueltig(tok)

@transaction.atomic
def loese_token_ein(token_wert: str, erwartete_typen: tuple[str, ...]) -> PortalToken:
    """Prüft und verbraucht einen Token. Wirft ``TokenUngueltig``.

    ``select_for_update`` gegen die Doppelverwendung bei zwei fast
    gleichzeitigen Klicks (Mail-Client mit Linkvorschau + Nutzerklick).
    Der Fehlertext ist bewusst für alle Fälle identisch — er darf nicht
    verraten, ob ein Token existiert, abgelaufen oder schon benutzt ist.
    """
    tok = (
        PortalToken.objects
        .select_for_update()
        .select_related('zugang', 'zugang__person')
        .filter(token=(token_wert or '').strip(), typ__in=erwartete_typen)
        .first()
    )
    _pruefe_gueltig(tok)

    tok.verbraucht_am = timezone.now()
    tok.save(update_fields=['verbraucht_am'])
    return tok


@transaction.atomic
def melde_an(token_wert: str) -> tuple[PortalSession, PortalToken, bool]:
    """Login per Einladungs- oder Magic-Link-Token.

    Beide Typen werden hier angenommen: fachlich ist die Einladung ein
    Magic Link mit längerer Frist (Spec Kap. 3.1: "Klick aktiviert den
    Zugang und loggt direkt ein").

    ``erstaktivierung_am`` haengt am ERFOLGREICHEN LOGIN, nicht am
    Token-Typ: laesst der Eingeladene den 72-Stunden-Link verfallen und
    meldet sich danach per Magic Link an, ist der Zugang genauso in
    Benutzung — der Verwaltung als "eingeladen, noch nicht aktiviert"
    anzuzeigen waere schlicht falsch.

    Drittes Rueckgabeelement: ob DIESER Login die Erstaktivierung war.
    """
    tok = loese_token_ein(
        token_wert, (PortalToken.TYP_EINLADUNG, PortalToken.TYP_MAGIC)
    )
    zugang = tok.zugang

    jetzt = timezone.now()
    felder = ['letzter_login', 'geaendert_am']
    zugang.letzter_login = jetzt
    erstanmeldung = zugang.erstaktivierung_am is None
    if erstanmeldung:
        zugang.erstaktivierung_am = jetzt
        felder.append('erstaktivierung_am')
    zugang.save(update_fields=felder)

    session = PortalSession.objects.create(
        zugang=zugang,
        gueltig_bis=jetzt + timedelta(hours=SESSION_GUELTIG_STUNDEN),
    )
    return session, tok, erstanmeldung


def melde_ab(session: PortalSession) -> None:
    session.delete()
