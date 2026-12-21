"""
Mailversand des Eigentümer-Portals (Spec 1a, Kap. 3 und 5.3).

Drei Mails, ein Muster: Einladung, Magic Link, E-Mail-Bestätigung.

Wie beim Handwerkerauftrag wird in Produktion geprüft, ob überhaupt ein
versandfähiges Backend konfiguriert ist. Ohne diese Prüfung würde bei
fehlender SMTP-Konfiguration das Konsolen-Backend greifen: ``send()``
meldet Erfolg, die Mail landet nur im Container-Log — der Eigentümer
bekäme seinen Zugangslink nie und niemand würde es merken.
"""
import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.template.loader import render_to_string

from ..models import (
    EINLADUNG_GUELTIG_STUNDEN,
    EMAIL_BESTAETIGUNG_GUELTIG_STUNDEN,
    MAGIC_LINK_GUELTIG_MINUTEN,
    SEPA_MANDAT_BESTAETIGUNG_GUELTIG_STUNDEN,
    PortalSepaMandatAenderung,
    PortalToken,
)
from .sepa_mandat_text import geltungsbereich_text_fuer_antrag, maskiere_iban

logger = logging.getLogger(__name__)

_NICHT_VERSANDFAEHIGE_BACKENDS = (
    'django.core.mail.backends.console.EmailBackend',
    'django.core.mail.backends.dummy.EmailBackend',
)


class VersandNichtKonfiguriert(Exception):
    """In Produktion ist kein versandfähiger SMTP-Weg für das Portal eingerichtet."""


def versand_konfiguriert() -> bool:
    """Portal-Einladungen laufen über einen EIGENEN SMTP-Weg (EMAIL_*-Variablen,
    Absender noreply@immospace.cloud) — NICHT über das globale EMAIL_BACKEND, das
    für info@/Graph zuständig ist.

    Versandfähig, sobald der SMTP-Host (EMAIL_HOST) konfiguriert ist. Fehlt er
    (lokal/Test), greift ``_portal_connection`` auf das globale Backend zurück —
    dann entscheidet dessen Versandfähigkeit (locmem/SMTP: ja, console/dummy: nein).
    """
    if settings.EMAIL_HOST:
        return True
    return settings.EMAIL_BACKEND not in _NICHT_VERSANDFAEHIGE_BACKENDS


def _pruefe_versandfaehig() -> None:
    """Lokal (DEBUG=True) darf das Konsolen-Backend durchlaufen — genau so
    wird der Magic Link beim lokalen Testen im Terminal sichtbar."""
    if settings.DEBUG or versand_konfiguriert():
        return
    logger.error(
        'Kein versandfähiges Mail-Backend konfiguriert (EMAIL_BACKEND=%r, '
        'EMAIL_HOST=%r) — Portal-Mail wird NICHT versendet.',
        settings.EMAIL_BACKEND, settings.EMAIL_HOST,
    )
    raise VersandNichtKonfiguriert(
        'E-Mail-Versand ist auf diesem Server nicht konfiguriert (SMTP fehlt) — '
        'der Portal-Link kann nicht zugestellt werden.'
    )


def anmelde_url(token: PortalToken) -> str:
    """Login-Link für Einladung und Magic Link.

    Beide führen auf dieselbe Frontend-Route: ``melde_an`` akzeptiert beide
    Token-Typen, und der Eigentümer soll bei beiden dasselbe erleben —
    Link klicken, eingeloggt sein.
    """
    return f'{settings.FRONTEND_BASE_URL.rstrip("/")}/portal/anmelden/{token.token}'


def email_bestaetigung_url(token: PortalToken) -> str:
    return f'{settings.FRONTEND_BASE_URL.rstrip("/")}/portal/email-bestaetigen/{token.token}'


def sepa_mandat_url(token: PortalToken) -> str:
    return f'{settings.FRONTEND_BASE_URL.rstrip("/")}/portal/sepa-mandat/bestaetigen/{token.token}'


def _portal_connection():
    """Eigene SMTP-Verbindung für den Portal-Versand (noreply@immospace.cloud).

    Ohne konfigurierten EMAIL_HOST (lokal/Test) → None: dann versendet ``send()``
    über das globale Backend (Konsole/locmem), so bleibt der Magic Link beim
    lokalen Testen im Terminal sichtbar. In Produktion baut die Funktion die
    SMTP-Verbindung aus den EMAIL_*-Variablen — bewusst getrennt vom globalen
    Graph-Backend (info@)."""
    if not settings.EMAIL_HOST:
        return None
    return get_connection(
        backend='django.core.mail.backends.smtp.EmailBackend',
        host=settings.EMAIL_HOST,
        port=settings.EMAIL_PORT,
        username=settings.EMAIL_HOST_USER,
        password=settings.EMAIL_HOST_PASSWORD,
        use_tls=settings.EMAIL_USE_TLS,
    )


def _sende(betreff: str, vorlage: str, empfaenger: str, kontext: dict,
           anhaenge: list | None = None) -> None:
    """``anhaenge``: Liste von ``(dateiname, bytes, mime_type)``."""
    _pruefe_versandfaehig()
    text_body = render_to_string(f'email/{vorlage}.txt', kontext)
    html_body = render_to_string(f'email/{vorlage}.html', kontext)

    mail = EmailMultiAlternatives(
        subject=betreff,
        body=text_body,
        from_email=settings.PORTAL_FROM_EMAIL,
        to=[empfaenger],
        connection=_portal_connection(),
    )
    mail.attach_alternative(html_body, 'text/html')
    for name, inhalt, mime in (anhaenge or []):
        mail.attach(name, inhalt, mime)
    mail.send()


def versende_einladung(token: PortalToken, empfaenger: str) -> None:
    _sende(
        betreff='Ihr Zugang zum Eigentümer-Portal',
        vorlage='portal_einladung',
        empfaenger=empfaenger,
        kontext={
            'person': token.zugang.person,
            'link': anmelde_url(token),
            'gueltig_stunden': EINLADUNG_GUELTIG_STUNDEN,
        },
    )


def versende_magic_link(token: PortalToken, empfaenger: str) -> None:
    _sende(
        betreff='Ihr Anmeldelink für das Eigentümer-Portal',
        vorlage='portal_magic_link',
        empfaenger=empfaenger,
        kontext={
            'person': token.zugang.person,
            'link': anmelde_url(token),
            'gueltig_minuten': MAGIC_LINK_GUELTIG_MINUTEN,
        },
    )


def versende_email_bestaetigung(token: PortalToken) -> None:
    """Geht bewusst an die NEUE Adresse (``token.ziel_email``) — nur wer
    das neue Postfach erreicht, kann die Änderung wirksam machen."""
    _sende(
        betreff='Bitte bestätigen Sie Ihre neue E-Mail-Adresse',
        vorlage='portal_email_bestaetigung',
        empfaenger=token.ziel_email,
        kontext={
            'person': token.zugang.person,
            'link': email_bestaetigung_url(token),
            'neue_email': token.ziel_email,
            'gueltig_stunden': EMAIL_BESTAETIGUNG_GUELTIG_STUNDEN,
        },
    )


def versende_sepa_mandat_link(pending: PortalSepaMandatAenderung) -> None:
    """Bestätigungslink für ein SEPA-Mandat.

    Geht an ``pending.empfaenger_email`` = Login-Adresse des handelnden Zugangs:
    beim Eigentümer seine eigene, bei einem Zustellungsbevollmächtigten dessen
    Adresse (Architektur 10.7). Kontoinhaber im Text bleibt der Eigentümer.
    Der Mandatstext steht vollständig in der Mail, identisch zur Bestätigungsseite.
    """
    _sende(
        betreff='Bitte bestätigen Sie Ihr SEPA-Lastschriftmandat',
        vorlage='portal_sepa_mandat',
        empfaenger=pending.empfaenger_email,
        kontext={
            'person': pending.zugang.person,  # Empfänger der Mail (Anrede)
            'name': pending.kontoinhaber_name,
            'durch_bevollmaechtigten': pending.zugang.person_id != pending.person_id,
            'url': sepa_mandat_url(pending.token),
            'mandatstext': pending.mandatstext,
            'mandatsreferenz': pending.mandatsreferenz,
            'iban_maskiert': maskiere_iban(pending.iban),
            'geltungsbereich_text': geltungsbereich_text_fuer_antrag(pending),
            'aenderung': pending.aktion == PortalSepaMandatAenderung.AKTION_AENDERUNG,
            'gueltig_stunden': SEPA_MANDAT_BESTAETIGUNG_GUELTIG_STUNDEN,
        },
    )


def versende_sepa_mandat_bestaetigung(pending: PortalSepaMandatAenderung) -> None:
    """Bestätigung nach wirksamem Mandat (Nachweis für den Empfänger der Mail:
    Eigentümer bzw. Bevollmächtigter; es gibt keine Info-Mail an den Eigentümer, F6 = Nein)."""
    aenderung = pending.aktion == PortalSepaMandatAenderung.AKTION_AENDERUNG
    _sende(
        betreff=(
            'Ihr SEPA-Lastschriftmandat wurde geändert' if aenderung
            else 'Ihr SEPA-Lastschriftmandat wurde erteilt'
        ),
        vorlage='portal_sepa_mandat_bestaetigt',
        empfaenger=pending.empfaenger_email,
        kontext={
            'person': pending.zugang.person,  # Empfänger der Mail (Anrede)
            'name': pending.kontoinhaber_name,
            'durch_bevollmaechtigten': pending.zugang.person_id != pending.person_id,
            'mandatstext': pending.mandatstext,
            'mandatsreferenz': pending.mandatsreferenz,
            'iban_maskiert': maskiere_iban(pending.iban),
            'bestaetigt_am': pending.bestaetigt_am,
            'glaeubiger': pending.abgedeckte_glaeubiger,
            'aenderung': aenderung,
        },
    )


# ---------------------------------------------------------------------------
# Portal-Postfach (Architektur 6, 10.5)
# ---------------------------------------------------------------------------

def portal_url() -> str:
    return f'{settings.FRONTEND_BASE_URL.rstrip("/")}/portal/dokumente'


def _zustellung_kontext(zustellung) -> dict:
    """Kein Dokumentinhalt, nur Titel, Datum und Link. Der Empfänger der Mail ist der
    Zusteller (``zugang.person``); bei einem Bevollmächtigten steht „für {Eigentümer}“."""
    zusteller = zustellung.zugang.person
    fuer = zustellung.person.name if zustellung.person_id != zusteller.pk else ''
    return {
        'person': zusteller,
        'fuer_eigentuemer': fuer,
        'titel': zustellung.titel,
        'bereitgestellt_am': zustellung.bereitgestellt_am,
        'link': portal_url(),
    }


def versende_neues_dokument(zustellung, mit_anhang: bool = False) -> None:
    """Benachrichtigung über ein neues Dokument; bei Zusatzkopie ``email`` mit PDF-Anhang.

    Fehler (auch ``VersandNichtKonfiguriert``) werden nicht gefangen: der Aufrufer
    vermerkt sie an der Zustellung.
    """
    from . import zugang_service

    anhaenge = None
    if mit_anhang:
        anhaenge = [_pdf_anhang(zustellung.dokument)]
    kontext = _zustellung_kontext(zustellung)
    kontext['mit_anhang'] = bool(mit_anhang)
    _sende(
        betreff=(f'Neues Dokument für {kontext["fuer_eigentuemer"]} im Eigentümer-Portal'
                 if kontext['fuer_eigentuemer'] else 'Neues Dokument im Eigentümer-Portal'),
        vorlage='portal_neues_dokument',
        empfaenger=zugang_service.person_email(zustellung.zugang.person),
        kontext=kontext,
        anhaenge=anhaenge,
    )


def versende_erinnerung(zustellung) -> None:
    from . import zugang_service

    kontext = _zustellung_kontext(zustellung)
    _sende(
        betreff='Erinnerung: Dokument im Eigentümer-Portal',
        vorlage='portal_erinnerung',
        empfaenger=zugang_service.person_email(zustellung.zugang.person),
        kontext=kontext,
    )


def _pdf_anhang(dokument) -> tuple:
    from apps.dokumente.services.beleg_service import dokument_pfad

    name = dokument.dateiname or 'dokument.pdf'
    if not name.lower().endswith('.pdf'):
        name += '.pdf'
    return (name, dokument_pfad(dokument).read_bytes(), 'application/pdf')
