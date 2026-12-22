"""
Sammeleinladung zum Eigentümer-Portal je Liegenschaft.

Zweistufig: ``vorschau`` ermittelt und prüft die Kandidaten, ``starte`` legt das
Protokoll an und stößt den Versand an, ``versende`` (vom Celery-Task gerufen)
lädt je Person ein. Die Auswahl aus dem Frontend ist nur eine Teilmenge — jede
Person wird vor dem Versand frisch gegen die Einladungsregeln geprüft.
"""
import logging
import time
from uuid import UUID

from django.db import transaction

from apps.objekte.models import Objekt
from apps.personen.models import EigentumsVerhaeltnis, Person
from ..models import PortalSammeleinladung, PortalZugang
from . import mail_service, zugang_service

logger = logging.getLogger(__name__)

KAT_EINLADEN = 'einladen'
KAT_ERNEUT = 'erneut'
KAT_UEBERSPRUNGEN = 'uebersprungen'

PAUSE_SEKUNDEN = 1.0

GRUND_AKTIV = 'Hat sich bereits angemeldet.'
GRUND_GESPERRT = 'Der Zugang ist gesperrt.'
GRUND_KEINE_EMAIL = 'Keine E-Mail-Adresse hinterlegt.'
GRUND_DOPPELT = ('Die E-Mail-Adresse ist bereits Login-Adresse eines anderen Portal-Zugangs.')
GRUND_ERNEUT = 'Bereits eingeladen, noch nicht angemeldet.'


def _aktive_eigentuemer_evs(objekt: Objekt):
    """Aktuell aktive EV des Objekts (gleiche Definition wie ``aktive_evs``)."""
    from django.db.models import Q
    from django.utils import timezone
    heute = timezone.localdate()
    return (
        EigentumsVerhaeltnis.objects
        .filter(einheit__objekt=objekt, beginn__lte=heute, person__person_typ='100')
        .filter(Q(ende__isnull=True) | Q(ende__gte=heute))
        .select_related('person', 'person__zustellungsbevollmaechtigter', 'einheit')
        .order_by('einheit__einheit_nr')
    )


def _einheit_bezeichnung(einheit) -> str:
    lage = (einheit.lage or '').strip()
    return f'{einheit.einheit_nr} {lage}'.strip()


def ermittle_kandidaten(objekt: Objekt) -> list[dict]:
    """Eindeutige Kandidaten: Eigentümer ohne Bevollmächtigten, sonst dessen Bevollmächtigter."""
    kandidaten: dict = {}
    for ev in _aktive_eigentuemer_evs(objekt):
        eigentuemer = ev.person
        empfaenger = eigentuemer.zustellungsbevollmaechtigter or eigentuemer
        eintrag = kandidaten.setdefault(
            empfaenger.pk, {'person': empfaenger, 'fuer': [], 'einheiten': []})
        if empfaenger.pk != eigentuemer.pk and eigentuemer.name not in eintrag['fuer']:
            eintrag['fuer'].append(eigentuemer.name)
        bez = _einheit_bezeichnung(ev.einheit)
        if bez not in eintrag['einheiten']:
            eintrag['einheiten'].append(bez)
    return sorted(kandidaten.values(), key=lambda k: (k['person'].name or '').lower())


def klassifiziere(person: Person) -> tuple[str, str]:
    """(Kategorie, Grund) für eine Person nach den Einladungsregeln."""
    zugang = PortalZugang.objects.filter(person=person).first()
    if zugang is not None:
        if not zugang.aktiv:
            return KAT_UEBERSPRUNGEN, GRUND_GESPERRT
        ruht = zugang_service.ruht_grund(zugang)
        if ruht == zugang_service.RUHT_NEU_EINLADEN:
            # Bevollmaechtigter wurde ausgetragen: erst eine neue Einladung weckt den Zugang.
            pass
        elif ruht:
            return KAT_UEBERSPRUNGEN, f'Der Zugang ruht ({ruht}).'
        elif zugang.erstaktivierung_am is not None:
            return KAT_UEBERSPRUNGEN, GRUND_AKTIV
    if not zugang_service.person_email(person):
        return KAT_UEBERSPRUNGEN, GRUND_KEINE_EMAIL
    try:
        zugang_service.pruefe_einladbar(person)
    except zugang_service.EinladungNichtMoeglich as exc:
        text = str(exc)
        if 'bereits Login-Adresse' in text:
            text = GRUND_DOPPELT
        return KAT_UEBERSPRUNGEN, text
    if zugang is not None:
        return KAT_ERNEUT, GRUND_ERNEUT
    return KAT_EINLADEN, ''


def vorschau(objekt: Objekt) -> dict:
    zeilen = []
    for k in ermittle_kandidaten(objekt):
        person = k['person']
        kategorie, grund = klassifiziere(person)
        zeilen.append({
            'person_id': str(person.pk),
            'name': person.name,
            'personennummer': person.personennummer or '',
            'person_typ': person.person_typ,
            'fuer': k['fuer'],
            'einheiten': k['einheiten'],
            'email': zugang_service.person_email(person),
            'kategorie': kategorie,
            'grund': grund,
        })
    zaehler = {kat: sum(1 for z in zeilen if z['kategorie'] == kat)
               for kat in (KAT_EINLADEN, KAT_ERNEUT, KAT_UEBERSPRUNGEN)}
    return {'kandidaten': zeilen, 'zaehler': zaehler}


def waehle_gueltige(objekt: Objekt, person_ids, erneut: bool) -> list[Person]:
    """Schnittmenge aus Frontend-Auswahl und frischer Vorschau (nur gültige Kategorien)."""
    gewaehlt = set()
    for wert in person_ids or []:
        try:
            gewaehlt.add(str(UUID(str(wert))))
        except (ValueError, AttributeError):
            continue
    erlaubt = {KAT_EINLADEN} | ({KAT_ERNEUT} if erneut else set())
    kandidaten = {str(k['person'].pk): k['person'] for k in ermittle_kandidaten(objekt)}
    return [
        person for pid, person in kandidaten.items()
        if pid in gewaehlt and klassifiziere(person)[0] in erlaubt
    ]


def ausfuehren(objekt: Objekt, mitarbeiter, person_ids, erneut: bool = False) -> PortalSammeleinladung:
    """Legt das Protokoll an und stößt den Versand nach dem Commit an."""
    personen = waehle_gueltige(objekt, person_ids, erneut)
    protokoll = PortalSammeleinladung.objects.create(
        objekt=objekt, erstellt_von=mitarbeiter, anzahl_geplant=len(personen),
        person_ids=[str(p.pk) for p in personen],
        status=(PortalSammeleinladung.STATUS_LAUFEND if personen
                else PortalSammeleinladung.STATUS_FERTIG),
    )
    if personen:
        from ..tasks import sammeleinladung_versenden
        protokoll_id = str(protokoll.pk)
        transaction.on_commit(lambda: sammeleinladung_versenden.delay(protokoll_id))
    return protokoll


def _lade_eine_person_ein(person: Person, mitarbeiter) -> None:
    empfaenger = zugang_service.pruefe_einladbar(person)
    _zugang, token = zugang_service.lade_ein(person, mitarbeiter)
    mail_service.versende_einladung(token, empfaenger)


def versende(protokoll_id, pause: float = PAUSE_SEKUNDEN) -> PortalSammeleinladung:
    """Versendet die geprüfte Auswahl; Fehler je Person, Lauf wird immer beendet."""
    protokoll = PortalSammeleinladung.objects.select_related('erstellt_von').get(pk=protokoll_id)
    if protokoll.status == PortalSammeleinladung.STATUS_FERTIG:
        return protokoll
    personen = {str(p.pk): p for p in Person.objects.filter(pk__in=protokoll.person_ids)}
    erste = True
    for pid in protokoll.person_ids:
        person = personen.get(pid)
        if person is None:
            continue
        if not erste and pause:
            time.sleep(pause)
        erste = False
        try:
            _lade_eine_person_ein(person, protokoll.erstellt_von)
            protokoll.anzahl_versendet += 1
        except Exception as exc:  # je Person isoliert: ein Fehler stoppt den Lauf nicht
            if not isinstance(exc, (zugang_service.PortalFehler, mail_service.VersandNichtKonfiguriert)):
                logger.exception('Sammeleinladung: Fehler bei Person %s', pid)
                text = 'Unerwarteter Fehler beim Versand.'
            else:
                text = str(exc)
            protokoll.anzahl_fehler += 1
            protokoll.fehler = protokoll.fehler + [{'person': person.name, 'text': text}]
        protokoll.save(update_fields=['anzahl_versendet', 'anzahl_fehler', 'fehler'])
    protokoll.status = PortalSammeleinladung.STATUS_FERTIG
    protokoll.save(update_fields=['status'])
    return protokoll
