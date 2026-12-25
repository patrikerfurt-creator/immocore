"""Zentraler Zustell-Service für Serienbrief-Schreiben: Portal / E-Mail / E-Post.

Kapazitätsbasierte Regel je Empfänger (angewandt auf ``person.zustell_adressat()``):

1. Portal möglich          → ``portal`` (Portal-Postfach; nur bei eingeschalteter
   Portal-Zustellung, aktivem Zugang und Zustimmung)
2. E-Mail-Adresse vorhanden → ``email``  (Versand per Mail mit PDF-Anhang)
3. sonst                    → ``epost``  (personalisierte PDF als Brief in den E-Post-Ordner)

Ohne eingeschaltete Portal-Zustellung (``PORTAL_ZUSTELLUNG_AKTIV``) gibt es den Kanal
``portal`` nicht: sonst gälte ein Schreiben als versendet, das niemand sehen kann. Eine
Postkopie geht bei Bedarf über E-Post (``portal_anbindung_service``).

Eine hinterlegte E-Mail-Adresse genügt für den Mailversand - die Zustimmung zur
elektronischen Zustellung wird dann vorausgesetzt. Wer keine Adresse hat, bekommt einen
Brief (E-Post). Die Verwaltung kann den Vorschlag je Empfänger überschreiben.

Setzt auf die vorhandenen Korrespondenz-Bausteine auf (``mail_versand_service``,
``pdf_service``-Ablage, ``epost_service``) und wird vom Serienlauf-Verarbeiten je
Schreiben aufgerufen. Jeder Versuch schreibt eine ``SchreibenVersandprotokoll``-Zeile.

Gilt nur für den Serienlauf-Pfad. Einzelschreiben (Mahnung/Vorgang) behalten die
wunschbasierte ``kanal_service``-Logik (``brief``/``email``).
"""
import io
import logging
import zipfile
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.korrespondenz.models import SchreibenVersandprotokoll
from apps.portal.models import PortalZustellung
from apps.portal.services import zustellweg_service
from apps.portal.services.postfach_service import PostfachFehler

from . import epost_service, kanal_service, portal_anbindung_service, schreiben_service

logger = logging.getLogger(__name__)

PORTAL, EMAIL, EPOST = 'portal', 'email', 'epost'


@dataclass
class ZustellErgebnis:
    """Ergebnis von ``zustelle``: ``status`` ist der Protokoll-Status."""
    schreiben: object
    kanal: str
    status: str
    hinweis: str = ''


# --------------------------------------------------------------------------
# Kanalbestimmung
# --------------------------------------------------------------------------

def automatischer_kanal(person) -> str:
    """Kanal nach der kapazitätsbasierten Regel - angewandt auf den Zusteller.

    Eine hinterlegte E-Mail-Adresse genügt für den Mailversand (Zustimmung vorausgesetzt);
    ohne Adresse geht das Schreiben als Brief (E-Post).
    """
    zusteller = person.zustell_adressat()
    if zustellweg_service.portal_moeglich(zusteller):
        return PORTAL
    return _kanal_ohne_portal(zusteller)


def _kanal_ohne_portal(zusteller) -> str:
    """Mail, wenn eine Adresse vorliegt, sonst E-Post."""
    return EMAIL if kanal_service.erste_email(zusteller) else EPOST


def _empfaenger_nachweis(schreiben, kanal: str) -> str:
    """Verwendete Adresse/Anschrift als Nachweis fürs Protokoll."""
    zusteller = schreiben.empfaenger.zustell_adressat()
    if kanal == EMAIL or (kanal == PORTAL and kanal_service.erste_email(zusteller)):
        return kanal_service.erste_email(zusteller) or ''
    if kanal == EPOST:
        return epost_service._anschrift_text(zusteller)
    return 'Portal'


def versandplan(serienlauf) -> dict:
    """Vorschlag je Empfänger (Vorschau vor der Freigabe) + Zusammenfassung.

    Die Verwaltung darf jeden Kanal beim Freigeben überschreiben.
    """
    eintraege = []
    for schreiben in serienlauf.schreiben.select_related('empfaenger', 'einheit').all():
        kanal = automatischer_kanal(schreiben.empfaenger)
        zusteller = schreiben.empfaenger.zustell_adressat()
        hinweis = ''
        if kanal == EPOST and not epost_service.hat_anschrift(zusteller):
            hinweis = 'Weder Portal, E-Mail noch Anschrift - nicht zustellbar.'
        eintraege.append({
            'schreiben_id': str(schreiben.id),
            'nummer': schreiben.nummer,
            'name': schreiben.empfaenger.name,
            'kanal': kanal,
            'empfaenger': _empfaenger_nachweis(schreiben, kanal),
            'hinweis': hinweis,
        })
    eintraege.sort(key=lambda e: e['name'])
    zusammenfassung = {k: 0 for k in (PORTAL, EMAIL, EPOST)}
    for e in eintraege:
        zusammenfassung[e['kanal']] += 1
    return {
        'serienlauf_id': str(serienlauf.id),
        'eintraege': eintraege,
        'zusammenfassung': zusammenfassung,
        'anzahl': len(eintraege),
    }


def epost_paket(serienlauf) -> bytes:
    """ZIP-Bytes des E-Post-Pakets eines Laufs (abgelegte PDFs + ``versand.csv``).

    Gibt ``None`` zurück, wenn der Lauf keine erfolgreich abgelegten E-Post-Schreiben hat.
    Vorbild: ``versammlung`` schreibt Ordner + CSV auf Platte; hier bündeln wir sie zur Übergabe.
    """
    protokolle = (
        SchreibenVersandprotokoll.objects
        .filter(schreiben__serienlauf=serienlauf, kanal=EPOST, status='erfolgreich')
        .exclude(epost_pfad='')
        .select_related('schreiben', 'schreiben__empfaenger', 'schreiben__einheit')
        .order_by('schreiben__empfaenger__nachname', 'schreiben__nummer')
    )
    eintraege = [p for p in protokolle if Path(p.epost_pfad).exists()]
    if not eintraege:
        return None
    puffer = io.BytesIO()
    zeilen = []
    with zipfile.ZipFile(puffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        for prot in eintraege:
            pfad = Path(prot.epost_pfad)
            zf.write(pfad, arcname=pfad.name)
            zeilen.append(epost_service.csv_zeile(prot.schreiben, pfad))
        csv_text = epost_service.csv_text(zeilen)
        zf.writestr(epost_service.CSV_DATEINAME, csv_text.encode('utf-8-sig'))
    return puffer.getvalue()


# --------------------------------------------------------------------------
# Zustellung je Schreiben
# --------------------------------------------------------------------------

def _protokoll(schreiben, kanal, status, user, *, empfaenger='', epost_pfad='', fehlertext='',
               dokument=None) -> None:
    SchreibenVersandprotokoll.objects.create(
        schreiben=schreiben, kanal=kanal, status=status, empfaenger=empfaenger,
        epost_pfad=epost_pfad, fehlertext=fehlertext, dokument=dokument, versendet_von=user,
    )


def _zustelle_email(schreiben, user) -> ZustellErgebnis:
    message_id, fehler = schreiben_service._sende_mail(schreiben)
    nachweis = _empfaenger_nachweis(schreiben, EMAIL)
    if fehler:
        schreiben_service._uebergang(schreiben, 'versand_fehlgeschlagen', fehler=fehler)
        _protokoll(schreiben, EMAIL, 'fehlgeschlagen', user, empfaenger=nachweis, fehlertext=fehler)
        return ZustellErgebnis(schreiben, EMAIL, 'fehlgeschlagen', fehler)
    schreiben_service._uebergang(
        schreiben, 'versendet', versendet_am=timezone.now(), mail_message_id=message_id, fehler='',
    )
    _protokoll(schreiben, EMAIL, 'erfolgreich', user, empfaenger=nachweis, dokument=schreiben.dokument)
    return ZustellErgebnis(schreiben, EMAIL, 'erfolgreich')


def _zustelle_epost(schreiben, user) -> ZustellErgebnis:
    zusteller = schreiben.empfaenger.zustell_adressat()
    if not epost_service.hat_anschrift(zusteller):
        fehler = 'Keine Anschrift hinterlegt - E-Post nicht zustellbar.'
        schreiben_service._uebergang(schreiben, 'versand_fehlgeschlagen', fehler=fehler)
        _protokoll(schreiben, EPOST, 'fehlgeschlagen', user, fehlertext=fehler)
        return ZustellErgebnis(schreiben, EPOST, 'fehlgeschlagen', fehler)
    ordner = epost_service.verzeichnis_fuer_schreiben(schreiben)
    pfad = epost_service.schreibe_pdf(ordner, schreiben, schreiben_service._lese_pdf(schreiben))
    schreiben_service._uebergang(schreiben, 'versendet', versendet_am=timezone.now(), fehler='')
    _protokoll(
        schreiben, EPOST, 'erfolgreich', user, empfaenger=epost_service._anschrift_text(zusteller),
        epost_pfad=str(pfad), dokument=schreiben.dokument,
    )
    return ZustellErgebnis(schreiben, EPOST, 'erfolgreich', f'E-Post: {pfad.name}')


def _zustelle_portal_postfach(schreiben, user) -> ZustellErgebnis:
    """Portal-Postfach (Schalter an): Dokument bereitstellen, Benachrichtigung läuft über den
    Portal-Mailservice (keine Mail-Brücke). Postkopie bei Kopie ``post`` über E-Post.

    Lässt sich das Dokument nicht bereitstellen, geht das Schreiben auf dem bisherigen Weg
    (Mail/E-Post) raus; der Lauf bricht nicht ab.
    """
    try:
        zustellung, _ = portal_anbindung_service.stelle_bereit_und_protokolliere(
            schreiben, user, quelle=PortalZustellung.QUELLE_SERIENLAUF)
    except PostfachFehler as exc:
        return _rueckfall_ohne_portal(schreiben, user, str(exc))
    schreiben_service._uebergang(schreiben, 'versendet', versendet_am=timezone.now(), fehler='')
    hinweis = 'Im Portal-Postfach bereitgestellt.'
    if zustellung.kopie_status == PortalZustellung.KOPIE_ERLEDIGT:
        hinweis += ' Postkopie über E-Post abgelegt.'
    elif zustellung.kopie_status == PortalZustellung.KOPIE_FEHLGESCHLAGEN:
        hinweis += f' Postkopie nicht abgelegt: {zustellung.kopie_fehler}'
    return ZustellErgebnis(schreiben, PORTAL, 'abgelegt', hinweis)


def _rueckfall_ohne_portal(schreiben, user, grund: str) -> ZustellErgebnis:
    """Portal nicht möglich: bisheriger Weg (E-Mail, sonst E-Post) mit Hinweis."""
    kanal = _kanal_ohne_portal(schreiben.empfaenger.zustell_adressat())
    logger.warning('Serienlauf: Schreiben %s nicht im Portal bereitstellbar (%s) - Rückfall auf %s.',
                   schreiben.nummer, grund, kanal)
    schreiben.kanal = kanal
    schreiben.save(update_fields=['kanal'])
    ergebnis = _zustelle_email(schreiben, user) if kanal == EMAIL else _zustelle_epost(schreiben, user)
    ergebnis.hinweis = f'Portal nicht möglich ({grund}) - zugestellt per {kanal}. {ergebnis.hinweis}'.strip()
    return ergebnis


@transaction.atomic
def zustelle(schreiben, user=None, *, kanal: str = None) -> ZustellErgebnis:
    """Stellt ein freigegebenes Schreiben über Portal / E-Mail / E-Post zu.

    Läuft in einer eigenen Transaktion: ``_sperre`` braucht sie für
    ``select_for_update``. Der Serienlauf-Task ruft ohne umgebende Transaktion
    auf - ohne diese Klammer scheiterte jede Zustellung im Celery-Worker
    (``TransactionManagementError``), in Tests fiel das nicht auf, weil
    ``TestCase`` selbst eine Transaktion öffnet. Wie ``schreiben_service.versenden``.

    ``kanal`` überschreibt die automatische Bestimmung (Verwaltungs-Override).
    Erwartet ein freigegebenes Schreiben mit abgelegtem Dokument.
    """
    schreiben = schreiben_service._sperre(schreiben)
    if not schreiben.dokument_id:
        fehler = 'Schreiben ist nicht freigegeben (kein Dokument) - nicht zustellbar.'
        _protokoll(schreiben, kanal or EPOST, 'fehlgeschlagen', user, fehlertext=fehler)
        return ZustellErgebnis(schreiben, kanal or EPOST, 'fehlgeschlagen', fehler)
    kanal = kanal or automatischer_kanal(schreiben.empfaenger)
    vorab = ''
    if kanal == PORTAL:
        kanal, vorab = _pruefe_portal_override(schreiben, kanal)
    if schreiben.kanal != kanal:
        schreiben.kanal = kanal
        schreiben.save(update_fields=['kanal'])
    if kanal == EMAIL:
        ergebnis = _zustelle_email(schreiben, user)
    elif kanal == EPOST:
        ergebnis = _zustelle_epost(schreiben, user)
    else:
        ergebnis = _zustelle_portal_postfach(schreiben, user)
    if vorab:
        ergebnis.hinweis = f'{vorab} {ergebnis.hinweis}'.strip()
    return ergebnis


def _pruefe_portal_override(schreiben, kanal: str) -> tuple:
    """``(kanal, hinweis)``: Portal nur, wenn es für den Zusteller möglich ist, sonst
    Rückfall auf den automatischen Kanal ohne Portal."""
    zusteller = schreiben.empfaenger.zustell_adressat()
    grund = (zustellweg_service.ablehnungsgrund(zusteller) if settings.PORTAL_ZUSTELLUNG_AKTIV
             else 'Die Portal-Zustellung ist ausgeschaltet.')
    if grund is None:
        return kanal, ''
    ersatz = _kanal_ohne_portal(zusteller)
    return ersatz, f'Portal nicht möglich ({grund}) - zugestellt per {ersatz}.'
