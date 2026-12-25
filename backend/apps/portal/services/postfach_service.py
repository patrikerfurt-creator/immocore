"""
Portal-Postfach: Dokumente bereitstellen, benachrichtigen, erinnern, abrufen
(Architektur 1.3, 5, 6, 10.5).

``person`` einer Zustellung ist der Empfänger (Eigentümer), ``zugang`` der
Zugang des Zustellers (Eigentümer selbst oder sein Zustellungsbevollmächtigter).
Der physische E-Post-Versand der Postkopie liegt bei den Quellen (P4); dieser
Service legt nur Seiten, Blatt, Porto und den Status der Kopie fest.
"""
import logging
import math
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from ..models import PortalDokumentAbruf, PortalZustellung, PortoStaffel
from . import einheiten_service, einwilligung_service, mail_service, zugang_service, zustellweg_service
from .request_info import client_ip

logger = logging.getLogger(__name__)

PZ = PortalZustellung
QUELLEN = tuple(wert for wert, _ in PZ.QUELLE_CHOICES)
PORTO_FEHLT_TEXT = 'Porto-Staffel fehlt'
ERSETZT_GRUND = 'Durch eine Portal-Zustellung ersetzt.'


class PostfachFehler(Exception):
    """Fachlich unzulässige Postfach-Aktion (wird zu HTTP 400)."""


# ---------------------------------------------------------------------------
# Seiten, Blatt, Porto
# ---------------------------------------------------------------------------

def seiten_zaehlen(dokument) -> int:
    """Seitenzahl des PDF (pymupdf). Unlesbare Datei → ``PostfachFehler``."""
    import pymupdf
    from apps.dokumente.services.beleg_service import dokument_pfad

    try:
        daten = dokument_pfad(dokument).read_bytes()
        with pymupdf.open(stream=daten, filetype='pdf') as pdf:
            return pdf.page_count
    except Exception as exc:  # noqa: BLE001 - Datei fehlt, kein PDF, defekt
        raise PostfachFehler(f'Das Dokument ist keine lesbare PDF-Datei ({exc}).') from exc


def blatt_fuer(seiten: int, doppelseitig: bool) -> int:
    return math.ceil(seiten / 2) if doppelseitig else seiten


def porto_stufe_fuer(blatt: int, stichtag=None) -> PortoStaffel | None:
    """Stufe nach Architektur 1.2: gültige Preisliste = größtes ``gueltig_ab`` <= Stichtag,
    darin die kleinste ``bis_blatt`` >= Blatt. Nie schätzen: passt keine Stufe, ``None``."""
    stichtag = stichtag or timezone.localdate()
    liste = (
        PortoStaffel.objects.filter(gueltig_ab__lte=stichtag)
        .order_by('-gueltig_ab').values_list('gueltig_ab', flat=True).first()
    )
    if liste is None:
        return None
    return (
        PortoStaffel.objects.filter(gueltig_ab=liste, bis_blatt__gte=blatt)
        .order_by('bis_blatt').first()
    )


def _postkopie_gewuenscht(kopie_kanal: str, post_kostenfrei: bool) -> bool:
    return kopie_kanal == PZ.KOPIE_POST or post_kostenfrei


def _porto_felder(blatt: int) -> dict:
    """Snapshot der Portostufe (nur bei Postkopie)."""
    stufe = porto_stufe_fuer(blatt)
    return {
        'porto_stufe': stufe,
        'porto_cent': stufe.preis_cent if stufe else None,
    }


def _kosten(zustellung_felder: dict, seiten: int, post_kostenfrei: bool) -> dict:
    seitenpreis = int(settings.PORTAL_POST_SEITENPREIS_CENT)
    felder = {'seitenpreis_cent': seitenpreis}
    if post_kostenfrei:
        felder['kosten_cent'] = 0
    elif zustellung_felder['porto_cent'] is not None:
        felder['kosten_cent'] = zustellung_felder['porto_cent'] + seiten * seitenpreis
    else:
        felder['kosten_cent'] = None
    return felder


def porto_fehlt(zustellung) -> bool:
    """Kostenpflichtige Postkopie, für die keine Portostufe gefunden wurde."""
    return (
        zustellung.kopie_kanal == PZ.KOPIE_POST and not zustellung.post_kostenfrei
        and zustellung.porto_cent is None
    )


# ---------------------------------------------------------------------------
# Aufgaben für die Verwaltung
# ---------------------------------------------------------------------------

def _system_user():
    from django.contrib.auth import get_user_model
    User = get_user_model()
    return (
        User.objects.filter(is_superuser=True).order_by('id').first()
        or User.objects.filter(is_staff=True).order_by('id').first()
        or User.objects.order_by('id').first()
    )


def _aufgaben_objekt(zustellung):
    """Objekt der Zustellung, sonst das erste aktuelle Objekt des Empfängers."""
    if zustellung.objekt_id:
        return zustellung.objekt
    ev = einheiten_service.aktive_evs(zustellung.person).first()
    return ev.einheit.objekt if ev else None


def _lege_aufgabe_an(zustellung, text: str, ausloeser=None) -> bool:
    from apps.buchhaltung.models import FrontofficeAufgabe

    objekt = _aufgaben_objekt(zustellung)
    benutzer = ausloeser or _system_user()
    if objekt is None or benutzer is None:
        logger.warning('Portal-Zustellung %s: Problem ohne Objekt/Benutzer, keine Aufgabe: %s',
                       zustellung.pk, text)
        return False
    FrontofficeAufgabe.objects.create(
        objekt=objekt, aufgabe_typ='portal_zustellung', beschreibung=text,
        erstellt_von=benutzer,
    )
    return True


def _melde_einmal(zustellung, text: str) -> None:
    """Höchstens eine Aufgabe je Zustellung (``aufgabe_gemeldet``)."""
    if zustellung.aufgabe_gemeldet:
        return
    if _lege_aufgabe_an(zustellung, text):
        zustellung.aufgabe_gemeldet = True
        zustellung.save(update_fields=['aufgabe_gemeldet'])


def _melde_porto_fehlt(zustellung) -> None:
    """Höchstens eine offene Aufgabe „Porto-Staffel fehlt“ je Objekt."""
    from apps.buchhaltung.models import FrontofficeAufgabe

    objekt = _aufgaben_objekt(zustellung)
    if objekt is None:
        logger.warning('Portal-Zustellung %s: Porto-Staffel fehlt, aber kein Objekt für die Aufgabe.',
                       zustellung.pk)
        return
    if FrontofficeAufgabe.objects.filter(
        objekt=objekt, aufgabe_typ='portal_zustellung', status__in=('offen', 'in_bearbeitung'),
        beschreibung__startswith=PORTO_FEHLT_TEXT,
    ).exists():
        return
    _lege_aufgabe_an(
        zustellung,
        f'{PORTO_FEHLT_TEXT}: Für eine Postkopie ({zustellung.blatt} Blatt) ist keine passende '
        'Portostufe hinterlegt. Das Porto wird nicht geschätzt. Bitte die Porto-Staffel pflegen.',
    )


# ---------------------------------------------------------------------------
# Bereitstellen
# ---------------------------------------------------------------------------

def _aktiv(person, dokument, zugang):
    return PZ.objects.filter(
        zugang=zugang, person=person, dokument=dokument, zurueckgezogen_am__isnull=True,
    ).first()


def stelle_bereit(person, dokument, *, quelle, titel, kategorie='', objekt=None, einheit=None,
                  schreiben=None, serienlauf=None, ev=None, post_kostenfrei=False):
    """Legt ein Dokument im Portal-Postfach an (idempotent).

    ``person`` ist der Empfänger (Eigentümer). Der Zugang ist der des Zustellers
    ``person.zustell_adressat()``. Existiert für (Zugang, Person, Dokument) schon eine
    nicht zurückgezogene Zeile, wird sie ohne neue Benachrichtigung zurückgegeben.
    Die Benachrichtigung läuft nach dem Commit als Celery-Task.
    """
    if quelle not in QUELLEN:
        raise PostfachFehler(f'Unbekannte Quelle {quelle!r}.')
    if schreiben is not None and ev is not None:
        raise PostfachFehler('Ein Dokument hat höchstens eine Quelle (Schreiben oder Versammlung).')
    zusteller = person.zustell_adressat()
    zugang = zustellweg_service.zugang_fuer_empfaenger(person)
    if zugang is None:
        raise PostfachFehler(f'{zusteller.name} hat keinen Portal-Zugang.')

    vorhanden = _aktiv(person, dokument, zugang)
    if vorhanden is not None and vorhanden.nachgetragen_am is None:
        return vorhanden

    stand = einwilligung_service.aktueller_stand(zugang)
    zustimmung = stand['portal_zustellung']
    if zustimmung is None or zustimmung.wert != 'erteilt':
        raise PostfachFehler('Keine gültige Zustimmung zur Portal-Zustellung.')
    kopie = stand['zusatzkopie']
    kopie_kanal = kopie.wert if kopie is not None else PZ.KOPIE_KEINE

    seiten = seiten_zaehlen(dokument)
    doppelseitig = bool(settings.PORTAL_POST_DRUCK_DOPPELSEITIG)
    blatt = blatt_fuer(seiten, doppelseitig)
    post = _postkopie_gewuenscht(kopie_kanal, post_kostenfrei)
    felder = {}
    if post:
        felder.update(_porto_felder(blatt))
        felder.update(_kosten(felder, seiten, post_kostenfrei))

    try:
        with transaction.atomic():
            if vorhanden is not None:
                # Bisher nur nachgetragen: die echte Zustellung ersetzt die Zeile.
                PZ.objects.filter(pk=vorhanden.pk, zurueckgezogen_am__isnull=True).update(
                    zurueckgezogen_am=timezone.now(), zurueckgezogen_grund=ERSETZT_GRUND)
            zustellung = PZ.objects.create(
                zugang=zugang, person=person, quelle=quelle, objekt=objekt, einheit=einheit,
                dokument=dokument, titel=titel[:255], kategorie=(kategorie or '')[:100],
                schreiben=schreiben, serienlauf=serienlauf, ev=ev, einwilligung=zustimmung,
                kopie_kanal=kopie_kanal,
                kopie_status=PZ.KOPIE_OFFEN if post else PZ.KOPIE_NICHT_NOETIG,
                post_kostenfrei=post_kostenfrei, seiten=seiten, blatt=blatt,
                doppelseitig=doppelseitig, **felder,
            )
    except IntegrityError:
        # Wettlauf: eine parallele Anfrage war schneller.
        vorhanden = _aktiv(person, dokument, zugang)
        if vorhanden is None:
            raise
        return vorhanden

    if post and porto_fehlt(zustellung):
        _melde_porto_fehlt(zustellung)
    _plane_benachrichtigung(zustellung.pk)
    return zustellung


def _plane_benachrichtigung(zustellung_id) -> None:
    from ..tasks import benachrichtige_zustellung

    transaction.on_commit(lambda: benachrichtige_zustellung.delay(str(zustellung_id)))


def vermerke_postkopie(zustellung, protokoll=None, ev_protokoll=None, fehler='') -> PortalZustellung:
    """Hält das Ergebnis des E-Post-Versands der Postkopie fest (macht die Quelle).

    Mit ``fehler`` → ``fehlgeschlagen`` + Aufgabe, sonst ``erledigt`` und Verknüpfung
    mit der E-Post-Protokollzeile."""
    if fehler:
        zustellung.kopie_status = PZ.KOPIE_FEHLGESCHLAGEN
        zustellung.kopie_fehler = fehler
        zustellung.save(update_fields=['kopie_status', 'kopie_fehler'])
        _lege_aufgabe_an(zustellung, f'Postkopie von „{zustellung.titel}“ an '
                                     f'{zustellung.zugang.person.name} nicht versendet: {fehler}')
        return zustellung
    zustellung.kopie_status = PZ.KOPIE_ERLEDIGT
    zustellung.kopie_fehler = ''
    zustellung.kopie_versandprotokoll = protokoll
    zustellung.kopie_ev_versandprotokoll = ev_protokoll
    zustellung.save(update_fields=[
        'kopie_status', 'kopie_fehler', 'kopie_versandprotokoll', 'kopie_ev_versandprotokoll',
    ])
    return zustellung


def zurueckziehen(zustellung, grund: str, user) -> PortalZustellung:
    """Zieht ein falsch bereitgestelltes Dokument zurück (R7): Zeitstempel + Pflichtgrund,
    nichts wird gelöscht."""
    grund = (grund or '').strip()
    if not grund:
        raise PostfachFehler('Bitte einen Grund für den Rückzug angeben.')
    with transaction.atomic():
        gesperrt = PZ.objects.select_for_update().get(pk=zustellung.pk)
        if gesperrt.zurueckgezogen_am is not None:
            raise PostfachFehler('Das Dokument ist bereits zurückgezogen.')
        gesperrt.zurueckgezogen_am = timezone.now()
        gesperrt.zurueckgezogen_grund = grund
        gesperrt.zurueckgezogen_von = user
        gesperrt.save(update_fields=[
            'zurueckgezogen_am', 'zurueckgezogen_grund', 'zurueckgezogen_von',
        ])
    zustellung.refresh_from_db()
    return zustellung


def bereitstellen_manuell(person, dokument, user) -> PortalZustellung:
    """Verwaltung stellt ein vorhandenes Dokument von Hand bereit (``quelle='manuell'``)."""
    if not settings.PORTAL_ZUSTELLUNG_AKTIV:
        raise PostfachFehler('Die Portal-Zustellung ist nicht eingeschaltet.')
    zusteller = person.zustell_adressat()
    grund = zustellweg_service.ablehnungsgrund(zusteller)
    if grund:
        raise PostfachFehler(f'Portal-Zustellung für {person.name} nicht möglich: {grund}')
    return stelle_bereit(
        person, dokument, quelle=PZ.QUELLE_MANUELL,
        titel=dokument.titel or dokument.dateiname, kategorie=dokument.kategorie,
        objekt=dokument.objekt, einheit=dokument.einheit,
    )


# ---------------------------------------------------------------------------
# Benachrichtigung und Erinnerung
# ---------------------------------------------------------------------------

def benachrichtige(zustellung_id) -> PortalZustellung | None:
    """Verschickt die Benachrichtigung einer Zustellung (Task-Kern und „erneut senden“).

    Nichts zu tun, wenn schon benachrichtigt oder zurückgezogen. Fehler stehen in
    ``benachrichtigung_fehler``; höchstens eine Aufgabe je Zustellung (R3)."""
    with transaction.atomic():
        zustellung = (
            PZ.objects.select_for_update(of=('self',))
            .select_related('zugang__person', 'person', 'dokument')
            .filter(pk=zustellung_id).first()
        )
        if zustellung is None:
            return None
        if (zustellung.benachrichtigt_am is not None or zustellung.zurueckgezogen_am is not None
                or zustellung.nachgetragen_am is not None):
            return zustellung
        try:
            mail_service.versende_neues_dokument(
                zustellung, mit_anhang=zustellung.kopie_kanal == PZ.KOPIE_EMAIL)
        except Exception as exc:  # noqa: BLE001 - jeder Mailfehler wird vermerkt
            logger.warning('Portal-Benachrichtigung %s fehlgeschlagen: %s', zustellung.pk, exc)
            zustellung.benachrichtigung_fehler = str(exc)[:2000] or exc.__class__.__name__
            zustellung.save(update_fields=['benachrichtigung_fehler'])
            _melde_einmal(
                zustellung,
                f'Portal-Benachrichtigung für „{zustellung.titel}“ an '
                f'{zustellung.zugang.person.name} konnte nicht versendet werden: '
                f'{zustellung.benachrichtigung_fehler}',
            )
            return zustellung
        zustellung.benachrichtigt_am = timezone.now()
        zustellung.benachrichtigung_fehler = ''
        zustellung.save(update_fields=['benachrichtigt_am', 'benachrichtigung_fehler'])
        return zustellung


def wiederhole_benachrichtigung(zustellung) -> PortalZustellung:
    """Verwaltungs-Aktion „Benachrichtigung erneut senden“ (synchron)."""
    zustellung.refresh_from_db()
    if zustellung.zurueckgezogen_am is not None:
        raise PostfachFehler('Das Dokument ist zurückgezogen.')
    if zustellung.nachgetragen_am is not None:
        raise PostfachFehler('Für nachgetragene frühere Dokumente gibt es keine Benachrichtigung.')
    if zustellung.benachrichtigt_am is not None:
        raise PostfachFehler('Die Benachrichtigung wurde bereits versendet.')
    return benachrichtige(zustellung.pk)


def _erinnerung_zulaessig(zustellung) -> bool:
    zugang = zustellung.zugang
    return zugang.status == 'aktiv' and einwilligung_service.zustellung_gueltig(zugang)


def erinnere_ungeoeffnete() -> dict:
    """Genau eine Erinnerung je Zustellung nach ``PORTAL_ERINNERUNG_NACH_TAGEN`` ohne Abruf.

    Je Zeile eigene Transaktion mit ``skip_locked``; ein Fehler bricht die übrigen
    nicht ab. Nur bei gültiger Zustimmung und nicht ruhendem Zugang."""
    grenze = timezone.now() - timedelta(days=int(settings.PORTAL_ERINNERUNG_NACH_TAGEN))
    kandidaten = list(
        PZ.objects.filter(
            benachrichtigt_am__lte=grenze, zuerst_abgerufen_am__isnull=True,
            erinnert_am__isnull=True, zurueckgezogen_am__isnull=True,
        ).values_list('pk', flat=True)
    )
    ergebnis = {'erinnert': 0, 'uebersprungen': 0, 'fehler': 0}
    for pk in kandidaten:
        with transaction.atomic():
            zustellung = (
                PZ.objects.select_for_update(skip_locked=True, of=('self',))
                .select_related('zugang__person', 'person', 'dokument')
                .filter(
                    pk=pk, benachrichtigt_am__lte=grenze, zuerst_abgerufen_am__isnull=True,
                    erinnert_am__isnull=True, zurueckgezogen_am__isnull=True,
                ).first()
            )
            if zustellung is None or not _erinnerung_zulaessig(zustellung):
                ergebnis['uebersprungen'] += 1
                continue
            try:
                mail_service.versende_erinnerung(zustellung)
            except Exception as exc:  # noqa: BLE001
                logger.warning('Portal-Erinnerung %s fehlgeschlagen: %s', pk, exc)
                zustellung.erinnerung_fehler = str(exc)[:2000] or exc.__class__.__name__
                zustellung.save(update_fields=['erinnerung_fehler'])
                _melde_einmal(
                    zustellung,
                    f'Portal-Erinnerung für „{zustellung.titel}“ an '
                    f'{zustellung.zugang.person.name} konnte nicht versendet werden: '
                    f'{zustellung.erinnerung_fehler}',
                )
                ergebnis['fehler'] += 1
                continue
            zustellung.erinnert_am = timezone.now()
            zustellung.erinnerung_fehler = ''
            zustellung.save(update_fields=['erinnert_am', 'erinnerung_fehler'])
            ergebnis['erinnert'] += 1
    return ergebnis


# ---------------------------------------------------------------------------
# Portal-Sicht und Abruf
# ---------------------------------------------------------------------------

def zustellungen_fuer_portal(zugang, eigentuemer=None, einheit_id=None, ungelesen=False):
    """Nicht zurückgezogene Zustellungen DIESES Zugangs, deren Empfänger aktuell vertreten
    wird (Architektur 10.5). ``eigentuemer`` ist die rohe Client-Angabe und wird nur gegen
    die serverseitige Liste aufgelöst (fremd → 404)."""
    auswahl = zugang_service.eigentuemer_auswahl(zugang, eigentuemer)
    qs = (
        PZ.objects.filter(zugang=zugang, person__in=auswahl, zurueckgezogen_am__isnull=True)
        .select_related('person', 'objekt', 'einheit', 'einheit__objekt')
        .order_by('-bereitgestellt_am')
    )
    if einheit_id:
        qs = qs.filter(einheit_id=einheit_id)
    if ungelesen:
        qs = qs.filter(zuerst_abgerufen_am__isnull=True, nachgetragen_am__isnull=True)
    return qs


def finde_fuer_portal(zugang, zustellung_id) -> PortalZustellung | None:
    """Eine Zustellung des Zugangs (aktuell vertretener Empfänger, nicht zurückgezogen)."""
    try:
        return zustellungen_fuer_portal(zugang).filter(pk=zustellung_id).first()
    except (ValueError, TypeError):
        return None


def registriere_abruf(zustellung, zugang, art: str, request=None) -> PortalZustellung:
    """Schreibt die Abruf-Zeile und zählt atomar hoch (select_for_update + F())."""
    if art not in (PortalDokumentAbruf.ART_ANSICHT, PortalDokumentAbruf.ART_DOWNLOAD):
        raise PostfachFehler('Ungültige Abrufart.')
    jetzt = timezone.now()
    ip, user_agent, session_id = None, '', None
    if request is not None:
        ip, _ = client_ip(request)
        user_agent = request.META.get('HTTP_USER_AGENT', '')
        session = getattr(request, 'portal_session', None)
        session_id = session.id if session is not None else None
    with transaction.atomic():
        gesperrt = PZ.objects.select_for_update().get(pk=zustellung.pk)
        PortalDokumentAbruf.objects.create(
            zustellung=gesperrt, zugang=zugang, portal_session_id=session_id,
            zeitpunkt=jetzt, art=art, ip=ip, user_agent=user_agent,
        )
        PZ.objects.filter(pk=gesperrt.pk).update(
            abruf_anzahl=F('abruf_anzahl') + 1,
            zuletzt_abgerufen_am=jetzt,
            zuerst_abgerufen_am=(gesperrt.zuerst_abgerufen_am or jetzt),
        )
    zustellung.refresh_from_db()
    return zustellung
