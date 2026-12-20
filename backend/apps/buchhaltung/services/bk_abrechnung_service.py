"""Betriebskostenabrechnung Mieter (Phase 6b-1): Abrechnungskopf, Unveraenderlichkeit, Kostenermittlung speichern, manuelle Positionen
(Verteilung/Ergebnis/Pruefung: 6b-2, ``bk_berechnung_service``).

BUCHT NICHTS. Alles hier ist Entwurf/Rechen-Unterbau; die Verteilung auf Mieter folgt in 6b-2, Verbuchung/Versand in 6c (dort gilt erst der Schalter
``MIET_BK_ABRECHNUNG_AKTIV``; Anlegen, Kostenermittlung und Entwurf laufen IMMER).

* ``lege_abrechnung_an`` - Kopf fuer Objekt (ZH/SEV) und Zeitraum anlegen (Monatserster bis Monatsletzter, hoechstens 12 Monate, im Wirtschaftsjahr), Frist = Ende + 12 Monate,
  Nutzungsabschnitte gleich mit; 409-Konflikt bei aktiver Abrechnung (gleicher Beginn oder ueberlappender Zeitraum).
* ``ermittle_kosten`` - ersetzt die automatisch ermittelten Positionen (``quelle='buchungen'``), laesst manuelle/externe stehen.
* ``lege_kostenposition_manuell_an`` / ``loesche_kostenposition`` - manuelle/externe Positionen mit Pflichtbegruendung und Audit.
* ``neue_version`` (6c-3) - Korrekturentwurf zu einer verbuchten/versendeten Abrechnung (Version + 1, ``ersetzt``; kopiert Kostenpositionen und Altsystem-Vorauszahlungen; bucht nichts, kein Schalter).
* ``pruefe_bk_aenderbar`` - GoBD-Guard: ab Status 'verbucht' ist alles unveraenderlich (explizit aufgerufen, kein Signal).
* Sperrreihenfolge: Objekt (no_key) -> MietBKAbrechnung -> Kinder.
"""
from __future__ import annotations

import calendar
import copy
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.buchhaltung.models import (
    BKKostenart, BKKostenzuordnung, MietBKAbrechnung, MietBKKostenposition, MietBKMieterabrechnung, MietBKNutzungsabschnitt,
)
from apps.objekte.models import Objekt

from . import bk_stammdaten_service as stammdaten
from .bk_kostenermittlung_service import ermittle_kostenpositionen
from .bk_nutzungsabschnitt_service import ermittle_nutzungsabschnitte

MIETOBJEKT_TYPEN = stammdaten.MIETOBJEKT_TYPEN
STATUS_FEST = ('verbucht', 'versendet', 'storniert', 'ersetzt')       # ab hier unveraenderlich
STATUS_BEARBEITBAR = ('entwurf', 'berechnet')                         # Kostenermittlung/Positionen nur hier
MANUELLE_QUELLEN = MietBKKostenposition.QUELLEN_MIT_BEGRUENDUNG
MIN_BEGRUENDUNG = 10
_CENT = Decimal('0.01')


class BKAbrechnungKonflikt(ValidationError):
    """Zustandskonflikt (REST 409): aktive Abrechnung vorhanden, Abrechnung ab 'verbucht' gesperrt, falscher Status."""


class BKVerbuchungGesperrt(BKAbrechnungKonflikt):
    """Verbuchen/Stornieren auf diesem System nicht freigeschaltet (REST 409): ``fehlercode`` 'schalter_aus' (``MIET_BK_ABRECHNUNG_AKTIV``) bzw.
    'ust_schalter_aus' (``MIET_BK_ABRECHNUNG_UST_AKTIV``, steuerpflichtige Mieterabrechnungen). Berechnen, Vorschau und Pruefen bleiben erlaubt."""

    def __init__(self, meldung: str, fehlercode: str = 'schalter_aus'):
        self.fehlercode = fehlercode
        super().__init__(meldung)


# ---------------------------------------------------------------------------
# Unveraenderlichkeit (GoBD)
# ---------------------------------------------------------------------------

def _aktueller_status(abrechnung_oder_id) -> Optional[str]:
    """Status aus der Datenbank (nie vom evtl. veralteten Objekt); None, wenn die Abrechnung (noch) nicht gespeichert ist."""
    pk = getattr(abrechnung_oder_id, 'pk', abrechnung_oder_id)
    if pk is None:
        return None
    return MietBKAbrechnung.objects.filter(pk=pk).values_list('status', flat=True).first()


def pruefe_bk_aenderbar(abrechnung_oder_id) -> None:
    """Hart: ab Status verbucht (verbucht, versendet, storniert, ersetzt) darf an Positionen, Abschnitten und Mieterabrechnungen nichts geaendert werden."""
    status = _aktueller_status(abrechnung_oder_id)
    if status in STATUS_FEST:
        raise BKAbrechnungKonflikt(
            f'Die Betriebskostenabrechnung ist {dict(MietBKAbrechnung.STATUS_CHOICES)[status].lower()} und kann nicht mehr geändert werden. '
            'Eine Korrektur erfolgt als neue Version.'
        )


# Mieterabrechnung (6c-1): ab Kopfstatus verbucht/versendet duerfen nur Dokument, Versand- und Zugangs-Angaben gesetzt werden (6d); storniert/ersetzt: nichts.
MIETERABRECHNUNG_ERLAUBT_NACH_VERBUCHT = frozenset({
    'dokument', 'versandweg', 'versendet_am', 'zugang_am', 'zugang_art', 'zugang_nachweis', 'zugang_erfasst_von', 'zugang_erfasst_am',
})
# Set-once (6d-2): Dokument, Versandweg und Versanddatum duerfen nur von LEER auf einen Wert gehen (einmal erzeugt/versendet, nie ueberschrieben oder geleert). Die Zugangs-Felder
# sind davon ausgenommen (Aenderung eines gesetzten ``zugang_am`` nur durch einen Superuser mit Nachweis, ``bk_versand_service.erfasse_zugang``, Stufe 6d-3).
MIETERABRECHNUNG_SET_ONCE = ('dokument', 'versandweg', 'versendet_am')


def _unerlaubte_mieterabrechnung_felder(kopf_status: str, geaendert: set) -> set:
    if kopf_status in _UEBERGAENGE:                    # verbucht/versendet
        return set(geaendert) - MIETERABRECHNUNG_ERLAUBT_NACH_VERBUCHT
    return set(geaendert)                              # storniert/ersetzt: endgueltig


def _set_once_verletzt(geaendert: set, bereits_gesetzt) -> set:
    """Die Set-once-Felder unter ``geaendert``, die schon einen Wert haben (``bereits_gesetzt(feld)`` -> bool)."""
    return {f for f in MIETERABRECHNUNG_SET_ONCE if f in geaendert and bereits_gesetzt(f)}


def _meldung_nachweis_journal(sammel: bool = False) -> str:
    art = 'Sammel-Update unzulässig' if sammel else 'geändert'
    return (f'Das Nachweis-Journal der Mieterabrechnung (zugang_nachweis) wird nur ergänzt und kann nicht überschrieben oder gekürzt werden ({art}). '
            'Ein neuer Eintrag wird an den bisherigen Text angehängt.')


def _nachweis_nur_angehaengt(alt, neu) -> bool:
    """Das Journal ``zugang_nachweis`` darf nur wachsen: der neue Wert muss mit dem alten beginnen (leer -> beliebig)."""
    return not alt or (isinstance(neu, str) and neu.startswith(alt))


def _meldung_set_once(felder: set, sammel: bool = False) -> str:
    art = 'Sammel-Update unzulässig' if sammel else 'geändert'
    return (f'Dokument und Versandangaben der Mieterabrechnung werden nur einmal gesetzt und sind danach unveränderlich ({art}: {", ".join(sorted(felder))}). '
            'Eine Korrektur erfolgt als neue Version.')


def _meldung_mieterabrechnung_unveraenderlich(kopf_status: str, felder: set, sammel: bool = False) -> str:
    anzeige = dict(MietBKAbrechnung.STATUS_CHOICES)[kopf_status]
    art = 'Sammel-Update unzulässig' if sammel else 'geändert'
    return (
        f'Die Mieterabrechnung einer Betriebskostenabrechnung im Status „{anzeige}“ ist unveränderlich ({art}: {", ".join(sorted(felder))}). '
        'Eine Korrektur erfolgt als neue Version.'
    )


def pruefe_bk_mieterabrechnung_aenderung(mieterabrechnung: MietBKMieterabrechnung, update_fields=None) -> None:
    """Guard fuer ``MietBKMieterabrechnung.save`` (explizit, kein Signal): Neuanlage nur, solange die Abrechnung nicht fest ist (``pruefe_bk_aenderbar``);
    bei bestehender Zeile gilt der in der DB gespeicherte KOPFSTATUS: verbucht/versendet -> nur ``MIETERABRECHNUNG_ERLAUBT_NACH_VERBUCHT``,
    storniert/ersetzt -> nichts (Vergleich gegen die gespeicherte Zeile). Vor 'verbucht' ist alles erlaubt (Berechnung, Verbuchen)."""
    if mieterabrechnung._state.adding:
        pruefe_bk_aenderbar(mieterabrechnung.abrechnung_id)
        return
    kopf_status = _aktueller_status(mieterabrechnung.abrechnung_id)
    if kopf_status not in STATUS_FEST:
        return
    gespeichert = MietBKMieterabrechnung.objects.filter(pk=mieterabrechnung.pk).first()
    if gespeichert is None:
        pruefe_bk_aenderbar(mieterabrechnung.abrechnung_id)          # Zeile gibt es nicht: ein Insert in eine feste Abrechnung ist verboten
        return
    felder = [f.attname for f in MietBKMieterabrechnung._meta.concrete_fields]
    if update_fields is not None:
        felder = [f for f in felder if f in update_fields or f.removesuffix('_id') in update_fields]
    geaendert = {f.removesuffix('_id') for f in felder if getattr(mieterabrechnung, f) != getattr(gespeichert, f)}
    unerlaubt = _unerlaubte_mieterabrechnung_felder(kopf_status, geaendert)
    if unerlaubt:
        raise BKAbrechnungKonflikt(_meldung_mieterabrechnung_unveraenderlich(kopf_status, unerlaubt))
    verletzt = _set_once_verletzt(geaendert, lambda f: getattr(gespeichert, f + '_id' if f == 'dokument' else f) not in (None, ''))
    if verletzt:
        raise BKAbrechnungKonflikt(_meldung_set_once(verletzt))
    if 'zugang_nachweis' in geaendert and not _nachweis_nur_angehaengt(gespeichert.zugang_nachweis, mieterabrechnung.zugang_nachweis):
        raise BKAbrechnungKonflikt(_meldung_nachweis_journal())


def _hat_gesetzte_zeilen(queryset, feld: str) -> bool:
    """Gibt es in einer festen (verbucht/versendet) Abrechnung des ``queryset`` eine Zeile, deren Set-once-Feld schon einen Wert hat?"""
    gesetzt = (models.Q(dokument__isnull=False) if feld == 'dokument'
               else models.Q(versendet_am__isnull=False) if feld == 'versendet_am' else ~models.Q(versandweg=''))
    return queryset.filter(abrechnung__status__in=STATUS_FEST).filter(gesetzt).exists()


def pruefe_bk_mieterabrechnung_update(queryset, felder: dict) -> None:
    """Guard fuer ``MietBKMieterabrechnung.objects...update(**felder)`` (und damit ``bulk_update``): an Zeilen fester Abrechnungen nur die Whitelist
    (verbucht/versendet) bzw. nichts (storniert/ersetzt); ``delete``/``bulk_create`` sperrt ``BKAbrechnungKindQuerySet`` ab 'verbucht' ganz."""
    geaendert = _feldnamen(felder)
    for kopf_status in set(queryset.filter(abrechnung__status__in=STATUS_FEST).values_list('abrechnung__status', flat=True)):
        unerlaubt = _unerlaubte_mieterabrechnung_felder(kopf_status, geaendert)
        if unerlaubt:
            raise BKAbrechnungKonflikt(_meldung_mieterabrechnung_unveraenderlich(kopf_status, unerlaubt, sammel=True))
        verletzt = {f for f in MIETERABRECHNUNG_SET_ONCE if f in geaendert and _hat_gesetzte_zeilen(queryset, f)}
        if verletzt:
            raise BKAbrechnungKonflikt(_meldung_set_once(verletzt, sammel=True))
        if 'zugang_nachweis' in geaendert:
            neu = felder.get('zugang_nachweis')
            alte = queryset.filter(abrechnung__status=kopf_status).values_list('zugang_nachweis', flat=True)
            if not all(_nachweis_nur_angehaengt(alt, neu) for alt in alte):       # Ausdruecke (F/Concat) sind nicht pruefbar und gelten als Ueberschreiben
                raise BKAbrechnungKonflikt(_meldung_nachweis_journal(sammel=True))


def _pruefe_bearbeitbar(abrechnung: MietBKAbrechnung) -> None:
    """Kostenermittlung und Positionen nur im Status entwurf/berechnet (zusaetzlich zum harten Guard)."""
    pruefe_bk_aenderbar(abrechnung)
    status = _aktueller_status(abrechnung)
    if status not in STATUS_BEARBEITBAR:
        raise BKAbrechnungKonflikt(
            f'Die Abrechnung hat den Status „{dict(MietBKAbrechnung.STATUS_CHOICES).get(status, status)}“; '
            'Kosten können nur im Entwurf oder bei einer berechneten Abrechnung geändert werden.'
        )


_KOPF_ERLAUBT_NACH_VERBUCHT = {'status', 'versendet_von', 'versendet_am', 'storniert_von', 'storniert_am', 'storno_grund'}
_UEBERGAENGE = {
    'verbucht': {'versendet', 'storniert', 'ersetzt'},
    'versendet': {'storniert', 'ersetzt'},
}


def pruefe_bk_kopf_aenderung(abrechnung: MietBKAbrechnung, update_fields=None) -> None:
    """Guard fuer ``MietBKAbrechnung.save``: ab 'verbucht' aendern sich nur Status (Uebergaenge) und Versand-/Storno-Felder; storniert/ersetzt sind endgueltig."""
    if abrechnung._state.adding:
        return
    gespeichert = MietBKAbrechnung.objects.filter(pk=abrechnung.pk).first()
    if gespeichert is None or gespeichert.status not in STATUS_FEST:
        return
    felder = [f.attname for f in MietBKAbrechnung._meta.concrete_fields]
    if update_fields is not None:
        felder = [f for f in felder if f in update_fields or f.removesuffix('_id') in update_fields]
    geaendert = {f.removesuffix('_id') for f in felder if getattr(abrechnung, f) != getattr(gespeichert, f)}
    erlaubt = _KOPF_ERLAUBT_NACH_VERBUCHT if gespeichert.status in _UEBERGAENGE else set()
    unerlaubt = geaendert - erlaubt
    if 'status' in geaendert and 'status' in erlaubt and abrechnung.status not in _UEBERGAENGE[gespeichert.status]:
        unerlaubt.add('status')
    if unerlaubt:
        raise BKAbrechnungKonflikt(
            'Die verbuchte Betriebskostenabrechnung ist unveränderlich (geändert: ' + ', '.join(sorted(unerlaubt)) + '). '
            'Eine Korrektur erfolgt als neue Version.'
        )


def _feldnamen(felder) -> set:
    return {f.removesuffix('_id') for f in felder}


def pruefe_bk_kopf_update(queryset, felder: dict) -> None:
    """Guard fuer ``MietBKAbrechnung.objects...update(**felder)``: an festen Zeilen (verbucht/versendet/storniert/ersetzt) nur die Felder/Uebergaenge,
    die auch ``save`` erlaubt (verbucht/versendet: Status-Uebergang, Versand-/Storno-Felder); storniert/ersetzt sind endgueltig. Ein Status wird nur
    als Konstante bewertet; ein Ausdruck gilt als unerlaubt."""
    geaendert = _feldnamen(felder)
    for status in set(queryset.filter(status__in=STATUS_FEST).values_list('status', flat=True)):
        erlaubt = _KOPF_ERLAUBT_NACH_VERBUCHT if status in _UEBERGAENGE else set()
        unerlaubt = geaendert - erlaubt
        if 'status' in geaendert and 'status' in erlaubt and felder.get('status', felder.get('status_id')) not in _UEBERGAENGE[status]:
            unerlaubt.add('status')
        if unerlaubt:
            raise BKAbrechnungKonflikt(
                f'Eine Betriebskostenabrechnung im Status „{dict(MietBKAbrechnung.STATUS_CHOICES)[status]}“ ist unveränderlich '
                f'(Sammel-Update unzulässig: {", ".join(sorted(unerlaubt))}). Eine Korrektur erfolgt als neue Version.'
            )


def pruefe_bk_kopf_loeschbar(queryset) -> None:
    """Guard fuer ``MietBKAbrechnung.objects...delete()``: nur, wenn alle betroffenen Zeilen im Entwurf sind."""
    if queryset.exclude(status='entwurf').exists():
        raise BKAbrechnungKonflikt('Nur Abrechnungen im Entwurf können gelöscht werden; sonst bitte stornieren oder durch eine neue Version ersetzen.')


def pruefe_bk_loeschbar(abrechnung: MietBKAbrechnung) -> None:
    """Loeschen nur im Entwurf."""
    status = _aktueller_status(abrechnung)
    if status is not None and status != 'entwurf':
        raise BKAbrechnungKonflikt('Nur eine Abrechnung im Entwurf kann gelöscht werden; sonst bitte stornieren oder durch eine neue Version ersetzen.')


# ---------------------------------------------------------------------------
# Zeitraum
# ---------------------------------------------------------------------------

def monate_addieren(datum: date, monate: int) -> date:
    """``datum`` plus ``monate`` Monate; der Tag wird auf das Monatsende gekuerzt (31.01. + 1 Monat = 28./29.02.)."""
    gesamt = datum.year * 12 + (datum.month - 1) + monate
    jahr, monat = divmod(gesamt, 12)
    monat += 1
    return date(jahr, monat, min(datum.day, calendar.monthrange(jahr, monat)[1]))


def frist_bis(zeitraum_bis: date) -> date:
    """Abrechnungsfrist § 556 Abs. 3 BGB: 12 Monate nach Ende des Abrechnungszeitraums."""
    return monate_addieren(zeitraum_bis, 12)


def _pruefe_zeitraum(objekt, wirtschaftsjahr, zeitraum_von, zeitraum_bis):
    """Gibt (Wirtschaftsjahr, von, bis) zurueck oder wirft ValidationError. Ohne Zeitraum gilt das ganze Wirtschaftsjahr.

    Der Zeitraum beginnt am Monatsersten und endet am Monatsletzten: die Vorauszahlungen (BA 016) werden je Monat gestellt; ein krummer Zeitraum
    wuerde ganze Monatssollstellungen halb zaehlen."""
    if wirtschaftsjahr is not None:
        if wirtschaftsjahr.objekt_id != objekt.pk:
            raise ValidationError('Das Wirtschaftsjahr gehört nicht zu diesem Objekt.')
        zeitraum_von = zeitraum_von or wirtschaftsjahr.beginn_datum
        zeitraum_bis = zeitraum_bis or wirtschaftsjahr.ende_datum
    if zeitraum_von is None or zeitraum_bis is None:
        raise ValidationError('Bitte den Abrechnungszeitraum (von/bis) oder das Wirtschaftsjahr angeben.')
    if zeitraum_bis < zeitraum_von:
        raise ValidationError('Das Ende des Abrechnungszeitraums liegt vor dem Beginn.')
    if zeitraum_von.day != 1:
        raise ValidationError('Der Abrechnungszeitraum muss am Monatsersten beginnen (die Vorauszahlungen werden je Monat gestellt).')
    if zeitraum_bis.day != calendar.monthrange(zeitraum_bis.year, zeitraum_bis.month)[1]:
        raise ValidationError('Der Abrechnungszeitraum muss am Monatsletzten enden (die Vorauszahlungen werden je Monat gestellt).')
    if zeitraum_bis > monate_addieren(zeitraum_von, 12) - date.resolution:
        raise ValidationError('Der Abrechnungszeitraum darf höchstens 12 Monate umfassen.')
    wj = wirtschaftsjahr or stammdaten.wirtschaftsjahr_fuer_zeitraum(objekt, zeitraum_von, zeitraum_bis)
    if wj is None or not (wj.beginn_datum <= zeitraum_von and zeitraum_bis <= wj.ende_datum):
        raise ValidationError('Der Abrechnungszeitraum muss innerhalb eines Wirtschaftsjahres des Objekts liegen (dort ist der Kontenrahmen angelegt).')
    return wj, zeitraum_von, zeitraum_bis


# ---------------------------------------------------------------------------
# Anlegen / Loeschen
# ---------------------------------------------------------------------------

def _sperre_objekt(objekt) -> Objekt:
    return Objekt.objects.select_for_update(no_key=True).get(pk=objekt.pk)


def _sperre_abrechnung(abrechnung) -> MietBKAbrechnung:
    """Objekt (no_key) zuerst, dann die Abrechnung; gibt die frisch gelesene Abrechnung zurueck."""
    _sperre_objekt(abrechnung.objekt)
    return MietBKAbrechnung.objects.select_for_update().get(pk=abrechnung.pk)


def _pruefe_kollision(objekt, von: date, bis: date, ersetzt: Optional[MietBKAbrechnung] = None) -> None:
    """409, wenn fuer den Zeitraum schon eine Abrechnung laeuft. Offene (entwurf/berechnet/geprueft) kollidieren bei jeder Ueberlappung, feste
    (verbucht/versendet) ebenso - AUSSER es ist die Vorversion, die die neue Abrechnung ersetzt (``ersetzt``, gleicher Zeitraum; Korrektur ab 6c).
    Stornierte/ersetzte zaehlen nie."""
    kandidaten = MietBKAbrechnung.objects.filter(objekt=objekt, zeitraum_von__lte=bis, zeitraum_bis__gte=von).exclude(status__in=MietBKAbrechnung.STATUS_INAKTIV)
    if ersetzt is not None:
        if (ersetzt.objekt_id, ersetzt.zeitraum_von, ersetzt.zeitraum_bis) != (objekt.pk, von, bis):
            raise ValidationError('Eine neue Version muss denselben Zeitraum wie die ersetzte Abrechnung haben.')
        if ersetzt.status not in ('verbucht', 'versendet'):
            raise BKAbrechnungKonflikt('Ersetzt werden kann nur eine verbuchte oder versendete Abrechnung.')
        kandidaten = kandidaten.exclude(pk=ersetzt.pk)
    kollision = kandidaten.order_by('zeitraum_von', 'version').first()
    if kollision is not None:
        raise BKAbrechnungKonflikt(
            f'Für diesen Zeitraum gibt es bereits eine Abrechnung ({kollision.zeitraum_von.strftime("%d.%m.%Y")} bis '
            f'{kollision.zeitraum_bis.strftime("%d.%m.%Y")}, Status „{kollision.get_status_display()}“). '
            'Bitte diese bearbeiten, stornieren oder durch eine neue Version ersetzen.'
        )


@transaction.atomic
def lege_abrechnung_an(objekt, zeitraum_von: Optional[date], zeitraum_bis: Optional[date], user, wirtschaftsjahr=None) -> MietBKAbrechnung:
    """Legt eine BK-Abrechnung im Status 'entwurf' (Version 1) an und ermittelt die Nutzungsabschnitte.

    Nur ZH/SEV; Zeitraum von einem Monatsersten bis zu einem Monatsletzten, hoechstens 12 Monate und innerhalb eines Wirtschaftsjahres (ohne Angabe:
    das ganze Wirtschaftsjahr); ``frist_bis`` = Zeitraumende + 12 Monate. Objekt-Sperre (no_key) serialisiert parallele Anlagen; ist fuer den Zeitraum
    schon eine aktive (nicht stornierte/ersetzte) Abrechnung vorhanden - gleicher Beginn oder ueberlappend, offen oder fest -, wirft das
    ``BKAbrechnungKonflikt`` (409; ``_pruefe_kollision``: eine neue Version darf neben ihrer verbuchten Vorversion entstehen, ab 6c).
    """
    if objekt.objekt_typ not in MIETOBJEKT_TYPEN:
        raise ValidationError('Betriebskosten für Mieter gibt es nur bei Zinshaus- und Sondereigentumsobjekten (ZH/SEV), nicht bei einer WEG.')
    _sperre_objekt(objekt)
    wj, von, bis = _pruefe_zeitraum(objekt, wirtschaftsjahr, zeitraum_von, zeitraum_bis)
    _pruefe_kollision(objekt, von, bis)
    abrechnung = MietBKAbrechnung.objects.create(
        objekt=objekt, wirtschaftsjahr=wj, zeitraum_von=von, zeitraum_bis=bis, version=1, status='entwurf',
        frist_bis=frist_bis(bis), erstellt_von=user,
    )
    speichere_nutzungsabschnitte(abrechnung)
    return abrechnung


_KOPIE_AUSGELASSEN = frozenset({'id', 'abrechnung', 'erstellt_am', 'erstellt_von', 'herkunft'})


def _kopiere_kostenpositionen(vorversion: MietBKAbrechnung, neu: MietBKAbrechnung, user) -> int:
    """Kopiert alle Kostenpositionen der Vorversion (neue IDs); ``herkunft`` bleibt erhalten (samt externer Verteilung) und bekommt ``kopiert_aus`` = ID der
    Originalposition, ``erstellt_von`` ist der Benutzer der Korrektur. Gibt die Anzahl zurueck."""
    felder = [f.name for f in MietBKKostenposition._meta.concrete_fields if f.name not in _KOPIE_AUSGELASSEN]
    kopien = []
    for p in MietBKKostenposition.objects.filter(abrechnung=vorversion).order_by('kontonummer', 'bezeichnung', 'id'):
        herkunft = copy.deepcopy(p.herkunft or {})
        herkunft['kopiert_aus'] = str(p.pk)
        kopien.append(MietBKKostenposition(
            abrechnung=neu, erstellt_von=user, herkunft=herkunft, **{f: getattr(p, f) for f in felder},
        ))
    MietBKKostenposition.objects.bulk_create(kopien)
    return len(kopien)


@transaction.atomic
def neue_version(abrechnung: MietBKAbrechnung, user) -> MietBKAbrechnung:
    """Korrektur einer verbuchten/versendeten Abrechnung als neue Version (Entwurf, ``ersetzt`` = Vorversion). BUCHT NICHTS und braucht keinen Schalter.

    Sperre Objekt (no_key) -> Vorversion. 409 (``BKAbrechnungKonflikt``), wenn die Vorversion nicht verbucht/versendet ist oder schon eine Folgeversion hat
    (offener Korrekturentwurf: erst loeschen oder weiterbearbeiten). Die neue Version hat denselben Zeitraum, dasselbe Wirtschaftsjahr und dieselbe Frist, Version + 1,
    Status 'entwurf'; kopiert werden ``altsystem_vz``, ``kostenbasis_hash``, ``summe_kosten``, ``summe_nicht_umlagefaehig`` und ALLE Kostenpositionen (neue IDs, Quelle,
    Betraege, Schluessel, Begruendung, ``herkunft`` + ``kopiert_aus``); die Nutzungsabschnitte werden neu ermittelt. Die Vorversion wird erst beim Verbuchen der
    neuen Version zu 'ersetzt' (``bk_verbuchung_service.verbuche_abrechnung``); loescht man den Entwurf, ist sie wieder frei.
    """
    if user is None:
        raise ValidationError('Für die Korrektur ist ein Benutzer erforderlich.')
    vorversion = _sperre_abrechnung(abrechnung)
    if vorversion.status not in ('verbucht', 'versendet'):
        raise BKAbrechnungKonflikt(
            f'Die Abrechnung hat den Status „{vorversion.get_status_display()}“; eine neue Version kann nur zu einer verbuchten oder versendeten Abrechnung '
            'angelegt werden (bei einer ersetzten Abrechnung zur neuesten Version).'
        )
    nachfolger = MietBKAbrechnung.objects.filter(ersetzt_id=vorversion.pk).order_by('-version').first()
    if nachfolger is not None:
        raise BKAbrechnungKonflikt(
            f'Zu dieser Abrechnung gibt es schon eine Folgeversion (Version {nachfolger.version}, Status „{nachfolger.get_status_display()}“). '
            'Bitte diese bearbeiten oder, wenn sie ein offener Entwurf ist, zuerst löschen.'
        )
    objekt = vorversion.objekt
    _pruefe_kollision(objekt, vorversion.zeitraum_von, vorversion.zeitraum_bis, ersetzt=vorversion)
    neu = MietBKAbrechnung.objects.create(
        objekt=objekt, wirtschaftsjahr=vorversion.wirtschaftsjahr, zeitraum_von=vorversion.zeitraum_von, zeitraum_bis=vorversion.zeitraum_bis,
        version=vorversion.version + 1, ersetzt=vorversion, status='entwurf', frist_bis=vorversion.frist_bis, erstellt_von=user,
        altsystem_vz=copy.deepcopy(vorversion.altsystem_vz or {}), kostenbasis_hash=vorversion.kostenbasis_hash,
        summe_kosten=vorversion.summe_kosten, summe_nicht_umlagefaehig=vorversion.summe_nicht_umlagefaehig,
    )
    _kopiere_kostenpositionen(vorversion, neu, user)
    speichere_nutzungsabschnitte(neu)
    return neu


@transaction.atomic
def loesche_abrechnung(abrechnung: MietBKAbrechnung) -> None:
    """Loescht eine Abrechnung samt Positionen/Abschnitten - nur im Status 'entwurf'."""
    abrechnung = _sperre_abrechnung(abrechnung)
    if abrechnung.status != 'entwurf':
        raise BKAbrechnungKonflikt('Nur eine Abrechnung im Entwurf kann gelöscht werden; sonst bitte stornieren oder durch eine neue Version ersetzen.')
    abrechnung.delete()


# ---------------------------------------------------------------------------
# Nutzungsabschnitte
# ---------------------------------------------------------------------------

def _verwerfe_ableitung(abrechnung: MietBKAbrechnung) -> None:
    """Aendern sich Kosten oder Abschnitte, ist alles daraus Abgeleitete (Mieterabrechnungen, ab 6b-2) ungueltig: loeschen, Status zurueck auf 'entwurf'
    (Berechnungs- und Pruefstempel, Hash und abgeleitete Summen werden geleert)."""
    if MietBKMieterabrechnung.objects.filter(abrechnung=abrechnung).exists():
        MietBKMieterabrechnung.objects.filter(abrechnung=abrechnung).delete()
    if abrechnung.status != 'entwurf':
        abrechnung.status = 'entwurf'
        abrechnung.berechnet_von = abrechnung.berechnet_am = abrechnung.geprueft_von = abrechnung.geprueft_am = None
        abrechnung.vorschau_hash = ''
        abrechnung.summe_umgelegt = abrechnung.summe_vermieteranteil = Decimal('0.00')
        abrechnung.save(update_fields=[
            'status', 'berechnet_von', 'berechnet_am', 'geprueft_von', 'geprueft_am', 'vorschau_hash', 'summe_umgelegt', 'summe_vermieteranteil',
        ])


def _ersetze_nutzungsabschnitte(abrechnung: MietBKAbrechnung, abschnitte) -> int:
    """Ersetzt die gespeicherten Abschnitte durch ``abschnitte`` (Objekte mit einheit, mietvertrag, leerstand, von, bis, tage, personen)."""
    MietBKNutzungsabschnitt.objects.filter(abrechnung=abrechnung).delete()
    MietBKNutzungsabschnitt.objects.bulk_create([
        MietBKNutzungsabschnitt(
            abrechnung=abrechnung, einheit=a.einheit, mietvertrag=a.mietvertrag, leerstand=a.leerstand,
            von=a.von, bis=a.bis, tage=a.tage, personen=a.personen,
        ) for a in abschnitte
    ])
    return len(abschnitte)


@transaction.atomic
def uebernehme_nutzungsabschnitte(abrechnung: MietBKAbrechnung, abschnitte) -> int:
    """Speichert bereits ermittelte Abschnitte (z. B. die der Berechnung, damit Rechnung und gespeicherte Abschnitte identisch sind) und verwirft die
    Ableitung (nur Status entwurf/berechnet). Gibt die Anzahl zurueck."""
    abrechnung = _sperre_abrechnung(abrechnung)
    _pruefe_bearbeitbar(abrechnung)
    _verwerfe_ableitung(abrechnung)
    return _ersetze_nutzungsabschnitte(abrechnung, abschnitte)


@transaction.atomic
def speichere_nutzungsabschnitte(abrechnung: MietBKAbrechnung) -> int:
    """Ermittelt die Nutzungsabschnitte neu und ersetzt die gespeicherten (nur Status entwurf/berechnet). Gibt die Anzahl zurueck."""
    abrechnung = _sperre_abrechnung(abrechnung)
    _pruefe_bearbeitbar(abrechnung)
    ergebnis = ermittle_nutzungsabschnitte(abrechnung.objekt, abrechnung.zeitraum_von, abrechnung.zeitraum_bis)
    return uebernehme_nutzungsabschnitte(abrechnung, ergebnis.abschnitte)


# ---------------------------------------------------------------------------
# Kostenermittlung speichern
# ---------------------------------------------------------------------------

def _summe_kosten(abrechnung: MietBKAbrechnung) -> Decimal:
    return sum((p.betrag_brutto for p in MietBKKostenposition.objects.filter(abrechnung=abrechnung, umlegen=True)), Decimal('0.00'))


@transaction.atomic
def ermittle_kosten(abrechnung: MietBKAbrechnung, user) -> dict:
    """Ermittelt die Kostenpositionen aus den Buchungen neu (nur Kostenquelle 'buchungen', Status entwurf/berechnet).

    Ersetzt die zuvor automatisch ermittelten Positionen (``quelle='buchungen'``); manuell/extern erfasste bleiben stehen. Setzt Kostenbasis-Hash,
    Summen und den Hinweis-Snapshot (``hinweise``) am Kopf und aktualisiert die Nutzungsabschnitte. Blockiert nicht bei Hindernissen
    (der Nutzer soll die Kosten sehen, waehrend er sie behebt); die Hindernisse zeigt ``bk_hindernisse``.
    Rueckgabe: {'positionen': n, 'nicht_umgelegt': Summe brutto, 'kostenbasis_hash': ...}.
    """
    abrechnung = _sperre_abrechnung(abrechnung)
    _pruefe_bearbeitbar(abrechnung)
    if abrechnung.objekt.bk_kostenquelle == 'manuell':
        raise ValidationError('Bei diesem Objekt werden die Kosten nicht aus den Buchungen gelesen (Kostenquelle „manuell“). Bitte die Kostenpositionen manuell erfassen.')
    _verwerfe_ableitung(abrechnung)
    ergebnis = ermittle_kostenpositionen(abrechnung.objekt, abrechnung.zeitraum_von, abrechnung.zeitraum_bis)
    extern = _externe_verteilungen_je_konto(abrechnung)
    for p in ergebnis.positionen:
        if p['kontonummer'] in extern:
            p['herkunft']['externe_verteilung'] = extern[p['kontonummer']]
    MietBKKostenposition.objects.filter(abrechnung=abrechnung, quelle='buchungen').delete()
    MietBKKostenposition.objects.bulk_create([
        MietBKKostenposition(abrechnung=abrechnung, erstellt_von=user, **p) for p in ergebnis.positionen
    ])
    speichere_nutzungsabschnitte(abrechnung)
    abrechnung.kostenbasis_hash = ergebnis.kostenbasis_hash
    abrechnung.summe_nicht_umlagefaehig = ergebnis.summe_nicht_umgelegt_brutto
    abrechnung.summe_kosten = _summe_kosten(abrechnung)
    abrechnung.hinweise = _hinweise_snapshot(abrechnung)
    abrechnung.save(update_fields=['kostenbasis_hash', 'summe_nicht_umlagefaehig', 'summe_kosten', 'hinweise'])
    return {
        'positionen': len(ergebnis.positionen),
        'nicht_umgelegt': ergebnis.summe_nicht_umgelegt_brutto,
        'kostenbasis_hash': ergebnis.kostenbasis_hash,
    }


def _externe_verteilungen_je_konto(abrechnung: MietBKAbrechnung) -> dict:
    """Die erfasste externe Verteilung (Messdienst-Betraege, 6b-2) der automatisch ermittelten Positionen je Konto: sie ueberlebt die Neuermittlung
    der Kosten (die Positionen werden ersetzt); ob sie noch zum Betrag passt, zeigt die Berechnung (Hindernis ``extern_verteilung_ungueltig``)."""
    return {
        p.kontonummer: p.herkunft['externe_verteilung']
        for p in MietBKKostenposition.objects.filter(abrechnung=abrechnung, quelle='buchungen') if (p.herkunft or {}).get('externe_verteilung')
    }


def _hinweise_snapshot(abrechnung: MietBKAbrechnung) -> list:
    """Warnungen/Hindernisse als JSON-faehige Liste (Decimal/UUID -> Text) fuer ``MietBKAbrechnung.hinweise``."""
    import json
    from django.core.serializers.json import DjangoJSONEncoder
    eintraege = stammdaten.bk_hindernisse(abrechnung.objekt, abrechnung.zeitraum_von, abrechnung.zeitraum_bis, abrechnung)
    return json.loads(json.dumps(eintraege, cls=DjangoJSONEncoder))


# ---------------------------------------------------------------------------
# Manuelle / externe Positionen
# ---------------------------------------------------------------------------

def _betrag(wert, name: str) -> Decimal:
    """Geldbetrag mit hoechstens zwei Nachkommastellen (mehr wird abgelehnt statt still gerundet); endlich und betragsmaessig unter 1e12."""
    try:
        roh = Decimal(str(wert))
        betrag = roh.quantize(_CENT)
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError(f'{name}: ungültiger Betrag.')
    if not betrag.is_finite() or abs(betrag) >= Decimal('1e12'):
        raise ValidationError(f'{name}: ungültiger Betrag.')
    if betrag != roh:
        raise ValidationError(f'{name}: bitte höchstens zwei Nachkommastellen angeben (Cent), es wird nicht gerundet.')
    return betrag


@transaction.atomic
def lege_kostenposition_manuell_an(abrechnung: MietBKAbrechnung, kostenart: BKKostenart, kontonummer: str, bezeichnung: str, betrag_netto,
                                   ust_beleg, schluessel: str, begruendung: str, quelle: str, user) -> MietBKKostenposition:
    """Erfasst eine Kostenposition von Hand (``manuell``), als Heizkosten vom Messdienst (``extern_heizkosten``) oder aus der WEG-Abrechnung
    (``weg_abrechnung``). Pflichtbegruendung (mindestens 10 Zeichen), Audit (``erstellt_von``/``erstellt_am``); Status entwurf/berechnet.

    ``betrag_netto`` und ``ust_beleg`` sind Belegwerte (brutto = netto + USt); ``ust_beleg`` hat dasselbe Vorzeichen wie der Nettobetrag oder ist 0.
    Eine berechnete Abrechnung faellt auf 'entwurf' zurueck (abgeleitete Mieterabrechnungen werden verworfen).
    """
    abrechnung = _sperre_abrechnung(abrechnung)
    _pruefe_bearbeitbar(abrechnung)
    if quelle not in MANUELLE_QUELLEN:
        raise ValidationError('Quelle: bitte „manuell“, „extern_heizkosten“ oder „weg_abrechnung“ wählen.')
    bezeichnung = (bezeichnung or '').strip()
    begruendung = (begruendung or '').strip()
    kontonummer = (kontonummer or '').strip()
    fehler: dict[str, str] = {}
    if not bezeichnung:
        fehler['bezeichnung'] = 'Bitte eine Bezeichnung angeben.'
    if len(begruendung) < MIN_BEGRUENDUNG:
        fehler['begruendung'] = f'Bitte eine Begründung mit mindestens {MIN_BEGRUENDUNG} Zeichen angeben.'
    if schluessel not in dict(BKKostenzuordnung.SCHLUESSEL_ART_CHOICES):
        fehler['schluessel'] = 'Ungültige Schlüsselart.'
    if not kostenart.aktiv:
        fehler['kostenart'] = f'Die Kostenart „{kostenart.bezeichnung}“ ist nicht mehr aktiv.'
    if kontonummer and not (kontonummer.isdigit() and stammdaten.ZUORDNUNG_KONTO_VON <= int(kontonummer) <= stammdaten.ZUORDNUNG_KONTO_BIS):
        fehler['kontonummer'] = 'Bitte ein Kostenkonto aus dem Bereich 50000 bis 55999 angeben (oder leer lassen).'
    try:
        netto, ust = _betrag(betrag_netto, 'Nettobetrag'), _betrag(ust_beleg if ust_beleg not in (None, '') else '0', 'USt')
        if netto * ust < 0:
            fehler['ust_beleg'] = 'Die Umsatzsteuer muss dasselbe Vorzeichen wie der Nettobetrag haben.'
    except ValidationError as exc:
        fehler['betrag_netto'] = exc.messages[0]
        netto = ust = Decimal('0.00')
    if fehler:
        raise ValidationError(fehler)
    _verwerfe_ableitung(abrechnung)
    position = MietBKKostenposition.objects.create(
        abrechnung=abrechnung, kostenart=kostenart, kontonummer=kontonummer, bezeichnung=bezeichnung, quelle=quelle,
        betrag_netto=netto, ust_beleg=ust, betrag_brutto=netto + ust, schluessel=schluessel, umlegen=True, begruendung=begruendung,
        herkunft={'erfasst_von': user.pk if user is not None else None}, erstellt_von=user,
    )
    _aktualisiere_summe(abrechnung)
    return position


@transaction.atomic
def loesche_kostenposition(abrechnung: MietBKAbrechnung, position_id) -> None:
    """Loescht eine Kostenposition (manuell/extern ODER automatisch ermittelte) - nur Status entwurf/berechnet."""
    abrechnung = _sperre_abrechnung(abrechnung)
    _pruefe_bearbeitbar(abrechnung)
    position = MietBKKostenposition.objects.filter(pk=position_id, abrechnung=abrechnung).first()
    if position is None:
        raise ValidationError('Die Kostenposition gehört nicht zu dieser Abrechnung.')
    _verwerfe_ableitung(abrechnung)
    position.delete()
    _aktualisiere_summe(abrechnung)


def _aktualisiere_summe(abrechnung: MietBKAbrechnung) -> None:
    abrechnung.summe_kosten = _summe_kosten(abrechnung)
    abrechnung.save(update_fields=['summe_kosten'])
