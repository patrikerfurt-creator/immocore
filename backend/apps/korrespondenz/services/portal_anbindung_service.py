"""Anbindung der Korrespondenz an das Portal-Postfach (Architektur 4.1, 4.2, 10.5).

Gemeinsamer Kern für Einzelschreiben und Serienlauf bei eingeschalteter Portal-Zustellung:

* ``stelle_bereit_und_protokolliere``: Dokument im Postfach des Zustellers ablegen
  (``person`` der Zustellung = Empfänger/Eigentümer), Protokollzeile PORTAL/``abgelegt``
  schreiben und mit der Zustellung verknüpfen, danach die Postkopie veranlassen.
* ``lege_postkopie_ab``: Postkopie (Kopie ``post`` oder kostenfreie letzte Mahnstufe) als
  PDF in den E-Post-Ordner der Quelle, Protokollzeile EPOST/``erfolgreich``. Kein
  Statusübergang des Schreibens; die Postkopie geht an die Anschrift des Zustellers.
* ``stelle_schreiben_bereit``: Einstieg für ``schreiben_service.versenden``.

Keine Statusübergänge des Schreibens (die liegen im ``schreiben_service`` bzw. im
``zustell_service``) und keine Signals.
"""
import logging

from django.core.exceptions import ValidationError

from apps.korrespondenz.models import SchreibenVersandprotokoll
from apps.portal.models import PortalZustellung
from apps.portal.services import postfach_service
from apps.portal.services.postfach_service import PostfachFehler

from . import epost_service, kanal_service

logger = logging.getLogger(__name__)

PORTAL, EPOST = 'portal', 'epost'
KEINE_ANSCHRIFT = 'Keine Anschrift hinterlegt - Postkopie nicht zustellbar.'


def ist_letzte_mahnstufe_schreiben(schreiben) -> bool:
    """Letzte Mahnstufe (E8): Anlass der Vorlage oder Stufe der verknüpften Mahnung."""
    vorlage = schreiben.vorlage_version.vorlage
    mit_mahnung = bool(schreiben.mahnung_id)
    return kanal_service.ist_letzte_mahnstufe(
        vorlage.anlass,
        schreiben.mahnung.mahnstufe if mit_mahnung else None,
        kanal_service.letzte_stufe_von(schreiben.mahnung) if mit_mahnung else None,
    )


def _titel(schreiben) -> str:
    from .schreiben_service import SNAPSHOT_BETREFF

    return (
        (schreiben.kontext_snapshot or {}).get(SNAPSHOT_BETREFF)
        or schreiben.vorlage_version.betreff
        or schreiben.nummer
    )


def _protokoll(schreiben, kanal, user, *, empfaenger='', epost_pfad=''):
    status = 'abgelegt' if kanal == PORTAL else 'erfolgreich'
    return SchreibenVersandprotokoll.objects.create(
        schreiben=schreiben, kanal=kanal, status=status, empfaenger=empfaenger,
        epost_pfad=epost_pfad, dokument=schreiben.dokument, versendet_von=user,
    )


def _portal_protokoll(schreiben, user):
    """PORTAL/``abgelegt``-Zeile, höchstens eine je Schreiben (idempotent)."""
    vorhanden = SchreibenVersandprotokoll.objects.filter(
        schreiben=schreiben, kanal=PORTAL, status='abgelegt').first()
    if vorhanden is not None:
        return vorhanden
    zusteller = schreiben.empfaenger.zustell_adressat()
    return _protokoll(
        schreiben, PORTAL, user, empfaenger=kanal_service.erste_email(zusteller) or 'Portal')


def lege_postkopie_ab(schreiben, zustellung, user):
    """Schreibt die Postkopie in den E-Post-Ordner und vermerkt das Ergebnis an der Zustellung."""
    zusteller = schreiben.empfaenger.zustell_adressat()
    if not epost_service.hat_anschrift(zusteller):
        return postfach_service.vermerke_postkopie(zustellung, fehler=KEINE_ANSCHRIFT)
    from .schreiben_service import _lese_pdf

    try:
        ordner = epost_service.verzeichnis_fuer_schreiben(schreiben)
        pfad = epost_service.schreibe_pdf(ordner, schreiben, _lese_pdf(schreiben))
    except OSError as exc:
        logger.warning('Postkopie %s nicht geschrieben: %s', schreiben.nummer, exc)
        return postfach_service.vermerke_postkopie(zustellung, fehler=f'E-Post-Ablage fehlgeschlagen: {exc}')
    protokoll = _protokoll(
        schreiben, EPOST, user, empfaenger=epost_service._anschrift_text(zusteller), epost_pfad=str(pfad))
    return postfach_service.vermerke_postkopie(zustellung, protokoll=protokoll)


def stelle_bereit_und_protokolliere(schreiben, user, *, quelle, post_kostenfrei=False):
    """Postfach-Zustellung + Portal-Protokoll + Postkopie. Wirft ``PostfachFehler``,
    wenn das Dokument nicht bereitgestellt werden kann (dann ist nichts geschrieben)."""
    zustellung = postfach_service.stelle_bereit(
        schreiben.empfaenger, schreiben.dokument, quelle=quelle, titel=_titel(schreiben),
        kategorie=schreiben.dokument.kategorie, objekt=schreiben.objekt, einheit=schreiben.einheit,
        schreiben=schreiben, serienlauf=schreiben.serienlauf, post_kostenfrei=post_kostenfrei,
    )
    portal_protokoll = _portal_protokoll(schreiben, user)
    if zustellung.kopie_status == PortalZustellung.KOPIE_OFFEN:
        lege_postkopie_ab(schreiben, zustellung, user)
    return zustellung, portal_protokoll


def stelle_schreiben_bereit(schreiben, user=None):
    """Einzelschreiben: im Portal-Postfach bereitstellen (letzte Mahnstufe: kostenfreie Postkopie).

    Nicht bereitstellbar (z. B. unlesbare PDF) → ``ValidationError``; der Versand als Brief
    bleibt über ``kanal='brief'`` möglich."""
    try:
        zustellung, _ = stelle_bereit_und_protokolliere(
            schreiben, user, quelle=PortalZustellung.QUELLE_EINZELSCHREIBEN,
            post_kostenfrei=ist_letzte_mahnstufe_schreiben(schreiben),
        )
    except PostfachFehler as exc:
        raise ValidationError(
            f'{schreiben.nummer}: Portal-Zustellung nicht möglich ({exc}) '
            'Der Versand als Brief bleibt möglich.') from exc
    return zustellung
