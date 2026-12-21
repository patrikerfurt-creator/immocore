"""Abgleich mit der epostbox: erfassen, hochladen, Rückmeldung auswerten.

Ablauf je Lauf (``abgleich``):

1. ``erfasse_neue``: jede neue Versandprotokoll-Zeile mit Kanal ``epost``
   (EV-Einladung oder Korrespondenz), deren PDF existiert und die nach
   ``EPOSTBOX_UPLOAD_AB`` entstanden ist, bekommt eine ``EpostboxUebertragung``.
   Ältere Zeilen werden nie angefasst - sie wurden vor der Anbindung von Hand
   verschickt.
2. ``lade_hoch``: offene Übertragungen per SFTP hochladen. Die Datei bekommt
   einen eindeutigen Namen (``IC-<8 Zeichen>_<dateiname>``), damit die
   Rückmeldung zugeordnet werden kann.
3. ``werte_rueckmeldung_aus``: ``import.csv`` (Zeilen
   ``zeit|datei|auftrag|simplex|color|art|kuvert|seiten|status``) und den
   Ordner ``problems/`` lesen.
4. ``melde_ueberfaellige``: ohne Rückmeldung nach
   ``EPOSTBOX_RUECKMELDUNG_MINUTEN`` -> ``keine_rueckmeldung`` + Aufgabe.

Grundsatz: Eine Datei wird nur dann erneut hochgeladen, wenn sicher nichts
angekommen ist (Verbindungsfehler vor dem Schreiben). Alles Ungewisse wird
gemeldet statt wiederholt - ein doppelter Upload ist ein doppelter Brief.
"""
import hashlib
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from apps.epostbox.models import EpostboxUebertragung
from apps.epostbox.services.sftp_client import EpostboxSftp, UploadFehler, VerbindungsFehler

logger = logging.getLogger(__name__)

PROTOKOLL_STATUS_OK = ('erfolgreich', 'abgelegt')
STATUS_ERFOLG = 'successfully imported'
MAX_VERBINDUNGSVERSUCHE = 5


# ---------------------------------------------------------------------------
# Konfiguration
# ---------------------------------------------------------------------------
def upload_ab():
    """Stichtag aus ``EPOSTBOX_UPLOAD_AB`` (ISO-Datum oder -Zeitpunkt), sonst ``None``."""
    roh = (settings.EPOSTBOX_UPLOAD_AB or '').strip()
    if not roh:
        return None
    zeitpunkt = parse_datetime(roh)
    if zeitpunkt is None:
        datum = parse_date(roh)
        if datum is None:
            return None
        zeitpunkt = datetime(datum.year, datum.month, datum.day)
    if timezone.is_naive(zeitpunkt):
        zeitpunkt = timezone.make_aware(zeitpunkt)
    return zeitpunkt


def konfigurationsfehler() -> str:
    """Leerer String, wenn der Abgleich laufen darf - sonst der Grund."""
    if not settings.EPOSTBOX_AKTIV:
        return 'EPOSTBOX_AKTIV ist nicht gesetzt.'
    fehlend = [
        name for name in ('EPOSTBOX_SFTP_HOST', 'EPOSTBOX_SFTP_USER')
        if not getattr(settings, name, '')
    ]
    if not (settings.EPOSTBOX_SFTP_PASSWORD or settings.EPOSTBOX_SFTP_KEY_FILE):
        fehlend.append('EPOSTBOX_SFTP_PASSWORD oder EPOSTBOX_SFTP_KEY_FILE')
    if fehlend:
        return 'Fehlende Einstellungen: ' + ', '.join(fehlend)
    if upload_ab() is None:
        return 'EPOSTBOX_UPLOAD_AB fehlt oder ist ungültig (Schutz gegen Upload des Altbestands).'
    return ''


# ---------------------------------------------------------------------------
# 1. Erfassen
# ---------------------------------------------------------------------------
def _remote_name(uebertragung_id, lokaler_pfad: str) -> str:
    stamm = re.sub(r'[^A-Za-z0-9._-]+', '-', Path(lokaler_pfad).name).strip('-') or 'brief.pdf'
    if not stamm.lower().endswith('.pdf'):
        stamm += '.pdf'
    return f'IC-{str(uebertragung_id)[:8]}_{stamm}'[:200]


def _neu(lokaler_pfad: str, **protokoll) -> EpostboxUebertragung:
    uebertragung = EpostboxUebertragung(lokaler_pfad=lokaler_pfad, **protokoll)
    uebertragung.remote_dateiname = _remote_name(uebertragung.id, lokaler_pfad)
    if not Path(lokaler_pfad).is_file():
        uebertragung.status = 'uebersprungen'
        uebertragung.fehlertext = 'PDF im E-Post-Ordner nicht gefunden.'
    uebertragung.save()
    return uebertragung


def erfasse_neue(ab) -> int:
    from apps.korrespondenz.models import SchreibenVersandprotokoll
    from apps.versammlung.models import EVVersandprotokoll

    anzahl = 0
    ev_zeilen = (
        EVVersandprotokoll.objects
        .filter(kanal='epost', status__in=PROTOKOLL_STATUS_OK, versendet_am__gte=ab,
                epostbox_uebertragung__isnull=True)
        .exclude(epost_pfad='')
    )
    for prot in ev_zeilen:
        _neu(prot.epost_pfad, ev_versandprotokoll=prot)
        anzahl += 1

    schreiben_zeilen = (
        SchreibenVersandprotokoll.objects
        .filter(kanal='epost', status__in=PROTOKOLL_STATUS_OK, versendet_am__gte=ab,
                epostbox_uebertragung__isnull=True)
        .exclude(epost_pfad='')
        .select_related('schreiben')
    )
    for prot in schreiben_zeilen:
        uebertragung = _neu(prot.epost_pfad, schreiben_versandprotokoll=prot)
        if uebertragung.status == 'offen' and prot.schreiben.status == 'verworfen':
            uebertragung.status = 'uebersprungen'
            uebertragung.fehlertext = 'Schreiben wurde verworfen.'
            uebertragung.save(update_fields=['status', 'fehlertext'])
        anzahl += 1
    return anzahl


# ---------------------------------------------------------------------------
# 2. Hochladen
# ---------------------------------------------------------------------------
def _pruefsumme(pfad: str):
    daten = Path(pfad).read_bytes()
    return hashlib.sha256(daten).hexdigest(), len(daten)


def lade_hoch(sftp) -> int:
    """Lädt alle offenen Übertragungen hoch. Rückgabe: Anzahl hochgeladener Dateien.

    ``VerbindungsFehler`` bricht den Lauf ab (der Aufrufer zählt die Versuche).
    """
    hochgeladen = 0
    for uebertragung in EpostboxUebertragung.objects.filter(status='offen').order_by('erfasst_am'):
        try:
            sha, groesse = _pruefsumme(uebertragung.lokaler_pfad)
        except OSError as exc:
            _setze_endstatus(uebertragung, 'uebersprungen', f'PDF nicht lesbar: {exc}', melden=True)
            continue

        # Dieselbe Datei (gleicher Inhalt) schon an die epostbox gegangen? Dann
        # wurde sie nur doppelt protokolliert - kein zweiter Brief.
        doppelt = (
            EpostboxUebertragung.objects
            .filter(sha256=sha, hochgeladen_am__isnull=False)
            .exclude(pk=uebertragung.pk).first()
        )
        if doppelt:
            _setze_endstatus(
                uebertragung, 'uebersprungen',
                f'Inhaltsgleich bereits übertragen als {doppelt.remote_dateiname}.',
            )
            continue

        uebertragung.sha256, uebertragung.groesse = sha, groesse
        uebertragung.versuche += 1
        try:
            sftp.hochladen(uebertragung.lokaler_pfad, uebertragung.remote_dateiname)
        except UploadFehler as exc:
            uebertragung.save(update_fields=['sha256', 'groesse', 'versuche'])
            _setze_endstatus(
                uebertragung, 'fehler',
                f'Upload abgebrochen, Übertragung ungewiss - bitte im epostbox-Portal prüfen, '
                f'nicht automatisch wiederholt. ({exc})',
                melden=True,
            )
            continue
        uebertragung.status = 'hochgeladen'
        uebertragung.hochgeladen_am = timezone.now()
        uebertragung.fehlertext = ''
        uebertragung.save(update_fields=[
            'sha256', 'groesse', 'versuche', 'status', 'hochgeladen_am', 'fehlertext',
        ])
        hochgeladen += 1
        logger.info('epostbox: %s hochgeladen.', uebertragung.remote_dateiname)
    return hochgeladen


# ---------------------------------------------------------------------------
# 3. Rückmeldung
# ---------------------------------------------------------------------------
def parse_import_csv(text: str) -> dict:
    """``{dateiname: felder}`` aus ``import.csv``; spätere Zeilen gewinnen."""
    ergebnis = {}
    for zeile in (text or '').splitlines():
        felder = [f.strip() for f in zeile.strip().split('|')]
        if len(felder) < 3 or not felder[1]:
            continue
        ergebnis[felder[1]] = felder
    return ergebnis


def werte_rueckmeldung_aus(sftp) -> dict:
    offen = {u.remote_dateiname: u for u in EpostboxUebertragung.objects.filter(status='hochgeladen')}
    zaehler = {'bestaetigt': 0, 'abgelehnt': 0}
    if not offen:
        return zaehler

    zeilen = parse_import_csv(sftp.lese_text(settings.EPOSTBOX_RUECKLAUF_DATEI) or '')
    for name, felder in zeilen.items():
        uebertragung = offen.pop(name, None)
        if uebertragung is None:
            continue
        status_text = felder[-1] if len(felder) >= 9 else ''
        uebertragung.rueckmeldung = '|'.join(felder)[:500]
        uebertragung.rueckmeldung_am = timezone.now()
        uebertragung.auftragsnummer = felder[2][:30] if len(felder) > 2 else ''
        if len(felder) > 7 and felder[7].isdigit():
            uebertragung.seiten = int(felder[7])
        if status_text.lower() == STATUS_ERFOLG:
            uebertragung.status = 'bestaetigt'
            uebertragung.save()
            zaehler['bestaetigt'] += 1
        else:
            uebertragung.save()
            _setze_endstatus(
                uebertragung, 'abgelehnt',
                f'epostbox meldet: {status_text or uebertragung.rueckmeldung}', melden=True,
            )
            zaehler['abgelehnt'] += 1

    if offen:
        problemdateien = sftp.liste(settings.EPOSTBOX_PROBLEM_ORDNER)
        for name, uebertragung in list(offen.items()):
            treffer = next((p for p in problemdateien if name in p), None)
            if treffer is None:
                continue
            uebertragung.rueckmeldung = f'{settings.EPOSTBOX_PROBLEM_ORDNER}/{treffer}'[:500]
            uebertragung.rueckmeldung_am = timezone.now()
            uebertragung.save(update_fields=['rueckmeldung', 'rueckmeldung_am'])
            _setze_endstatus(
                uebertragung, 'abgelehnt',
                f'Datei liegt im epostbox-Ordner "{settings.EPOSTBOX_PROBLEM_ORDNER}" '
                f'(nicht verarbeitet): {treffer}',
                melden=True,
            )
            zaehler['abgelehnt'] += 1
    return zaehler


# ---------------------------------------------------------------------------
# 4. Überfällige
# ---------------------------------------------------------------------------
def melde_ueberfaellige() -> int:
    grenze = timezone.now() - timedelta(minutes=settings.EPOSTBOX_RUECKMELDUNG_MINUTEN)
    anzahl = 0
    for uebertragung in EpostboxUebertragung.objects.filter(status='hochgeladen', hochgeladen_am__lt=grenze):
        _setze_endstatus(
            uebertragung, 'keine_rueckmeldung',
            f'Keine Rückmeldung der epostbox nach {settings.EPOSTBOX_RUECKMELDUNG_MINUTEN} Minuten - '
            f'bitte im epostbox-Portal prüfen, ob der Brief angekommen ist.',
            melden=True,
        )
        anzahl += 1
    return anzahl


# ---------------------------------------------------------------------------
# Melden
# ---------------------------------------------------------------------------
def _kontext(uebertragung):
    """(objekt, person_name, auslöser, beschreibung) des Briefs."""
    if uebertragung.ev_versandprotokoll_id:
        prot = uebertragung.ev_versandprotokoll
        ev = prot.ev
        return (
            ev.objekt, prot.person.name, prot.versendet_von,
            f'EV-Einladung {ev.termin:%d.%m.%Y}' if ev.termin else 'EV-Einladung',
        )
    if uebertragung.schreiben_versandprotokoll_id:
        prot = uebertragung.schreiben_versandprotokoll
        schreiben = prot.schreiben
        return (
            schreiben.objekt, schreiben.empfaenger.name, prot.versendet_von,
            f'Schreiben {schreiben.nummer}',
        )
    return None, '', None, 'Brief'


def _system_user():
    from django.contrib.auth import get_user_model
    User = get_user_model()
    return (
        User.objects.filter(is_superuser=True).order_by('id').first()
        or User.objects.filter(is_staff=True).order_by('id').first()
        or User.objects.order_by('id').first()
    )


def _melde_aufgabe(uebertragung, grund: str) -> bool:
    from apps.buchhaltung.models import FrontofficeAufgabe

    objekt, name, ausloeser, was = _kontext(uebertragung)
    if objekt is None:
        logger.warning('epostbox: Problem ohne Objektbezug, keine Aufgabe möglich (%s): %s',
                       uebertragung.remote_dateiname, grund)
        return False
    benutzer = ausloeser or _system_user()
    if benutzer is None:
        return False
    FrontofficeAufgabe.objects.create(
        objekt=objekt, aufgabe_typ='epostbox_problem',
        beschreibung=f'epostbox-Postversand {was} an {name}: {grund} (Datei {uebertragung.remote_dateiname})',
        erstellt_von=benutzer,
    )
    return True


def _setze_endstatus(uebertragung, status: str, grund: str, melden: bool = False) -> None:
    uebertragung.status = status
    uebertragung.fehlertext = grund
    felder = ['status', 'fehlertext']
    if melden and not uebertragung.aufgabe_gemeldet:
        try:
            with transaction.atomic():
                uebertragung.aufgabe_gemeldet = _melde_aufgabe(uebertragung, grund)
        except Exception:  # noqa: BLE001 - Melden darf den Abgleich nie abbrechen
            logger.exception('epostbox: Aufgabe für %s konnte nicht angelegt werden.',
                             uebertragung.remote_dateiname)
        felder.append('aufgabe_gemeldet')
    uebertragung.save(update_fields=felder)
    logger.warning('epostbox: %s -> %s: %s', uebertragung.remote_dateiname, status, grund)


# ---------------------------------------------------------------------------
# Gesamtlauf
# ---------------------------------------------------------------------------
def abgleich(sftp_factory=EpostboxSftp) -> dict:
    """Ein vollständiger Abgleich. Wirft nie; Rückgabe für Log/Task-Ergebnis."""
    grund = konfigurationsfehler()
    if grund:
        return {'ok': False, 'uebersprungen': grund}

    ergebnis = {'ok': True, 'erfasst': erfasse_neue(upload_ab())}
    braucht_verbindung = EpostboxUebertragung.objects.filter(status__in=('offen', 'hochgeladen')).exists()
    if braucht_verbindung:
        try:
            with sftp_factory() as sftp:
                ergebnis['hochgeladen'] = lade_hoch(sftp)
                ergebnis.update(werte_rueckmeldung_aus(sftp))
        except VerbindungsFehler as exc:
            ergebnis['ok'] = False
            ergebnis['fehler'] = str(exc)
            _zaehle_verbindungsfehler(str(exc))
    ergebnis['ohne_rueckmeldung'] = melde_ueberfaellige()
    return ergebnis


def _zaehle_verbindungsfehler(text: str) -> None:
    """Nach mehreren gescheiterten Verbindungen offene Übertragungen melden (einmalig)."""
    for uebertragung in EpostboxUebertragung.objects.filter(status='offen'):
        uebertragung.versuche += 1
        uebertragung.fehlertext = f'Verbindung zur epostbox gescheitert: {text}'
        uebertragung.save(update_fields=['versuche', 'fehlertext'])
        if uebertragung.versuche >= MAX_VERBINDUNGSVERSUCHE and not uebertragung.aufgabe_gemeldet:
            # Bleibt ``offen`` - es ist sicher nichts angekommen, also darf
            # ein späterer Lauf weiter versuchen. Nur einmal melden.
            try:
                with transaction.atomic():
                    uebertragung.aufgabe_gemeldet = _melde_aufgabe(
                        uebertragung,
                        f'Seit {uebertragung.versuche} Versuchen keine Verbindung zur epostbox '
                        f'({text}). Der Brief wird automatisch nachgereicht, sobald sie wieder steht.',
                    )
                uebertragung.save(update_fields=['aufgabe_gemeldet'])
            except Exception:  # noqa: BLE001
                logger.exception('epostbox: Aufgabe für %s konnte nicht angelegt werden.',
                                 uebertragung.remote_dateiname)
