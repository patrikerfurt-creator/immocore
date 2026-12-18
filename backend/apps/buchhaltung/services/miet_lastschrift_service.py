"""
Mieter-Lastschrift (ZH/SEV, Stufe 4c-2) — Kandidaten, Lauf mit sofortiger Verbuchung, pain.008.

Aufbau (eine Funktion = eine Aufgabe):

* ``kandidaten``                   nur lesend: einziehbare Positionen, Mietvertraege ohne Mandat,
                                   ausgeschlossene Mietvertraege (je mit Grund), Summen.
* ``erstelle_miet_lastschriftlauf`` bildet den ``LastschriftLauf`` (``quelle='miete'``) und VERBUCHT
                                   sofort je Position (``erfasse_miet_zahlung``, ``quelle='lastschrift'``).
* ``lastschrift_xml``              pain.008 aus den gespeicherten Positionen.
* ``exportiere_lauf``              wie ``lastschrift_xml``, setzt zusaetzlich den Status 'exportiert'.
* ``lauf_dateiname``               Dateiname nach dem WEG-Muster.

Regeln (Design Stufe 4, F)
--------------------------
* Nur ZH/SEV-Objekte. Je Mietvertrag EINE Position: Betrag = Summe der offenen RESTbetraege
  (``summe_brutto - ist_betrag``, nie ``summe_brutto``) aller nicht stornierten, faelligen
  (``faellig_am <= einzugsdatum``) Sollstellungen. E2E-ID = ``opos_nr`` der aeltesten Sollstellung
  (faellig_am, periode, opos_nr), Sequenztyp = ``wirksame_sequenz(mandat)`` (FRST/RCUR, siehe dort).
* Mandat: nur das vertragsgebundene aktive Mandat (``mandate_fuer_mietvertraege``; kein
  Sammelmandat, J6). Ausgeschlossen (mit Grund, nicht im Lauf): kein Mandat (-> ``ohne_mandat``),
  Mandatsgeber ist nicht (mehr) der Mieter, keine IBAN, Mietvertrag beendet, Mandat verfallen
  (letzter aktiver Einzug unter dem Mandat > 36 Monate her). FRST-Mandate sind seit Stufe 4f-3a NICHT
  mehr ausgeschlossen: die Position geht als FRST raus (eigener PmtInf-Block im pain.008).
* Verbuchung bei Erzeugung (Datum = Einzugsdatum = Faelligkeit): Kopf Soll 13650 / Haben None (PK),
  danach Tilgung wie bei jeder Mietzahlung (Ist: Erloes-/USt-Teilbuchungen, Soll: nur Nebenbuch).
  Die Sollstellungen haben danach Rest 0 -> ein zweiter Lauf zieht nichts doppelt ein.
* Je Mietvertrag ein Savepoint. Scheitert ein Vertrag (z.B. Konto im Wirtschaftsjahr fehlt), steht er
  mit Grund in ``lauf.ausgeschlossen`` und NICHT in XML/Positionen; es bleibt kein Teilzustand.
  Gibt es keine verbuchte Position, entsteht kein Lauf (``KeineEinziehbarenPositionen``).
* Sperrreihenfolge: alle Personenkonten der Kandidaten (nach ID sortiert) -> je Vertrag die
  Zahlungssperren des Zahlungsservices (Kontoumsatz entfaellt, Sollstellungen, Positionen). Die
  Vorabsperre aller Personenkonten verhindert Deadlocks mit der Objektsperre der Belegnummernvergabe.

Der WEG-Pfad (``sepa_lastschrift``) bleibt unveraendert; ``exportiere_lastschrift`` wird nur genutzt.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.buchhaltung.services.miet_sollstellung_service import MIETOBJEKT_TYPEN
from apps.buchhaltung.services.miet_zahlung_service import (
    KONTO_LASTSCHRIFT, _konto_strikt, _offenes_wj, erfasse_miet_zahlung,
)

_NULL = Decimal('0.00')
_IDEMPOTENZ_NAMENSRAUM = uuid.UUID('6f4c2e8a-3b1d-4a77-9c5e-0d2f7a1b9e34')

# Gruende (grund_typ) der Ausschluss-/Ohne-Mandat-Eintraege
GRUND_KEIN_MANDAT = 'kein_mandat'
GRUND_MANDATSGEBER = 'mandatsgeber_nicht_mieter'
GRUND_FRST = 'mandat_typ_frst'   # nur noch fuer alte Lauf-JSONs (bis 4f-2); wird nicht mehr vergeben
GRUND_MANDAT_VERFALLEN = 'mandat_verfallen'
VERFALL_MONATE = 36
GRUND_KEINE_IBAN = 'keine_iban'
GRUND_BEENDET = 'vertrag_beendet'
GRUND_NICHTS_OFFEN = 'keine_offenen_sollstellungen'
GRUND_BUCHUNGSFEHLER = 'buchungsfehler'
GRUND_KEIN_PERSONENKONTO = 'kein_personenkonto'


class KeineEinziehbarenPositionen(ValidationError):
    """Kein Mietvertrag ist einziehbar bzw. verbuchbar. Traegt die Gruende (``ohne_mandat``, ``ausgeschlossen``)."""

    def __init__(self, message: str, ohne_mandat: list, ausgeschlossen: list):
        super().__init__(message)
        self.ohne_mandat = ohne_mandat
        self.ausgeschlossen = ausgeschlossen


# ---------------------------------------------------------------------------
# Datenstrukturen
# ---------------------------------------------------------------------------

@dataclass
class _Kandidat:
    """Ein einziehbarer Mietvertrag (intern): Vertrag, Mandat, offene Sollstellungen in Tilgungsreihenfolge."""
    mietvertrag: object
    mandat: object
    sollstellungen: list


@dataclass
class Ergebnis:
    """Ergebnis von ``kandidaten`` (JSON-tauglich ueber ``als_dict``; Betraege als Text)."""
    positionen: list = field(default_factory=list)
    ohne_mandat: list = field(default_factory=list)
    ausgeschlossen: list = field(default_factory=list)
    hinweise: list = field(default_factory=list)

    @staticmethod
    def _summe(eintraege: list) -> Decimal:
        return sum((Decimal(e['betrag']) for e in eintraege), _NULL)

    @property
    def summe(self) -> Decimal:
        return self._summe(self.positionen)

    def als_dict(self) -> dict:
        return {
            'positionen': self.positionen,
            'ohne_mandat': self.ohne_mandat,
            'ausgeschlossen': self.ausgeschlossen,
            'hinweise': self.hinweise,
            'anzahl_positionen': len(self.positionen),
            'summe': str(self.summe),
            'summe_ohne_mandat': str(self._summe(self.ohne_mandat)),
            'summe_ausgeschlossen': str(self._summe(self.ausgeschlossen)),
        }


# ---------------------------------------------------------------------------
# Kleine Helfer
# ---------------------------------------------------------------------------

def _datum(wert, name: str) -> date:
    if isinstance(wert, datetime):
        return wert.date()
    if not isinstance(wert, date):
        raise ValidationError(f'{name}: ein Datum ist erforderlich.')
    return wert


def _pruefe_objekt(objekt) -> None:
    if objekt.objekt_typ not in MIETOBJEKT_TYPEN:
        raise ValidationError('Mieter-Lastschriften gibt es nur für ZH- und SEV-Objekte (nicht für WEG).')


def _rest(ss) -> Decimal:
    return ss.summe_brutto - ss.ist_betrag


def _periode_text(sollstellungen: list) -> str:
    perioden = sorted({ss.periode for ss in sollstellungen})
    erste, letzte = perioden[0], perioden[-1]
    if erste == letzte:
        return f'{erste:%m/%Y}'
    return f'{erste:%m/%Y}-{letzte:%m/%Y}'


def _eintrag(mv, sollstellungen: list, grund_typ: str, grund: str) -> dict:
    return {
        'mietvertrag_id': str(mv.pk),
        'vertragsnummer': mv.vertragsnummer,
        'mieter': mv.mieter.name,
        'einheit': mv.einheit.einheit_nr,
        'sollstellung_ids': [str(ss.pk) for ss in sollstellungen],
        'betrag': str(sum((_rest(ss) for ss in sollstellungen), _NULL)),
        'grund_typ': grund_typ,
        'grund': grund,
    }


def _kreditor(objekt):
    """Gläubiger-Bankkonto (Bewirtschaftung, wie im WEG-Pfad) oder ``None``."""
    from apps.objekte.models import Bankkonto

    return Bankkonto.objects.filter(objekt=objekt, konto_typ='bewirtschaftung', aktiv=True).first()


def _pruefe_glaeubiger(objekt, kreditor) -> None:
    if not (objekt.glaeubiger_id or '').strip():
        raise ValidationError('Am Objekt ist keine Gläubiger-ID hinterlegt.')
    if kreditor is None:
        raise ValidationError('Kein aktives Bewirtschaftungs-Bankkonto am Objekt hinterlegt.')
    if not (kreditor.iban or '').strip():
        raise ValidationError('Das Bewirtschaftungs-Bankkonto hat keine IBAN.')


def _letzter_aktiver_einzug(mandat) -> Optional[date]:
    """Zahlungsdatum des juengsten aktiven Lastschrift-Einzugs unter diesem Mandat oder ``None``.

    Stornierte und zurueckgegebene Zahlungen zaehlen nicht (Rücklastschrift -> Mandat wieder ohne Vor-Einzug).
    """
    from django.db.models import Max

    from apps.buchhaltung.models import MietZahlung

    return (
        MietZahlung.objects.filter(sepa_mandat=mandat, quelle='lastschrift', status='aktiv')
        .aggregate(letzter=Max('zahlungsdatum'))['letzter']
    )


def wirksame_sequenz(mandat) -> str:
    """Sequenztyp (SEPA ``SeqTp``) des naechsten Einzugs unter ``mandat``: 'FRST' oder 'RCUR'.

    'RCUR', wenn es einen aktiven Lastschrift-Einzug unter genau diesem Mandat gibt; sonst der
    gespeicherte ``sequence_type`` (leer = 'FRST'; ein gesetztes 'RCUR' bei einem Bestandsmandat ohne
    Vor-Einzug bleibt 'RCUR'). ``SEPAMandat.sequence_type`` wird nie automatisch umgeschrieben.
    """
    if _letzter_aktiver_einzug(mandat) is not None:
        return 'RCUR'
    return mandat.sequence_type or 'FRST'


def _ist_verfallen(mandat, einzugsdatum: date) -> bool:
    """Mandat verfallen: es gab einen aktiven Einzug und der juengste liegt > 36 Monate vor dem Einzugsdatum.

    Genau 36 Monate sind noch zulaessig. Mandate ohne Vor-Einzug gelten nie als verfallen.
    """
    from dateutil.relativedelta import relativedelta

    letzter = _letzter_aktiver_einzug(mandat)
    return letzter is not None and letzter < einzugsdatum - relativedelta(months=VERFALL_MONATE)


def _ausschlussgrund(mv, mandat, einzugsdatum: date) -> Optional[tuple]:
    """(grund_typ, Text), wenn der Vertrag trotz Mandat nicht einziehbar ist; sonst ``None``."""
    if mv.status == 'beendet':
        return GRUND_BEENDET, 'Mietvertrag ist beendet'
    if mandat.person_id != mv.mieter_id:
        return GRUND_MANDATSGEBER, 'Mandatsgeber nicht mehr Mieter'
    if not (mandat.iban or '').strip():
        return GRUND_KEINE_IBAN, 'Keine IBAN im SEPA-Mandat hinterlegt'
    if _ist_verfallen(mandat, einzugsdatum):
        return GRUND_MANDAT_VERFALLEN, (
            f'Mandat verfallen — letzter Einzug mehr als {VERFALL_MONATE} Monate her, neues Mandat nötig'
        )
    return None


# ---------------------------------------------------------------------------
# Ermittlung (lesend)
# ---------------------------------------------------------------------------

def _offene_sollstellungen(objekt, einzugsdatum: date, vertrag_ids) -> dict:
    """{mietvertrag_id: [Sollstellung, ...]} faelliger, nicht stornierter Mietsollstellungen (typ 'miete') mit Rest > 0 (aelteste zuerst).

    Nebenforderungen (Mahngebuehr, Verzugszinsen, ...) werden nie per Lastschrift eingezogen (Design M12).
    """
    from django.db.models import F

    from apps.buchhaltung.models import MietSollstellung

    qs = (
        MietSollstellung.objects
        .filter(objekt=objekt, storniert_am__isnull=True, faellig_am__lte=einzugsdatum,
                ist_betrag__lt=F('summe_brutto'), typ='miete')
        .select_related('mietvertrag__mieter', 'mietvertrag__einheit', 'mietvertrag__personenkonto')
        .order_by('faellig_am', 'periode', 'opos_nr', 'id')
    )
    if vertrag_ids is not None:
        qs = qs.filter(mietvertrag_id__in=vertrag_ids)
    je_vertrag: dict = {}
    for ss in qs:
        je_vertrag.setdefault(ss.mietvertrag_id, []).append(ss)
    return je_vertrag


def _normalisiere_vertrag_ids(objekt, mietvertrag_ids) -> Optional[set]:
    """Explizite Auswahl pruefen: gueltige IDs, alle im Objekt. ``None`` = alle Vertraege des Objekts."""
    from apps.personen.models import Mietvertrag

    if mietvertrag_ids is None:
        return None
    ids = set()
    for roh in mietvertrag_ids:
        try:
            ids.add(roh if isinstance(roh, uuid.UUID) else uuid.UUID(str(roh)))
        except ValueError:
            raise ValidationError(f'mietvertrag_ids: „{roh}“ ist keine gültige ID.')
    if not ids:
        raise ValidationError('mietvertrag_ids ist leer.')
    gefunden = set(Mietvertrag.objects.filter(pk__in=ids, einheit__objekt=objekt).values_list('pk', flat=True))
    if gefunden != ids:
        raise ValidationError('Mindestens ein gewählter Mietvertrag gehört nicht zum Objekt.')
    return ids


def _ermittle(objekt, einzugsdatum: date, vertrag_ids: Optional[set]):
    """Teilt die Vertraege mit offenem Rest in einziehbar / ohne Mandat / ausgeschlossen.

    Rueckgabe: ``([_Kandidat], ohne_mandat, ausgeschlossen)`` (Eintraege als dicts, siehe ``_eintrag``).
    """
    from apps.personen.services.sepa_mandat import mandate_fuer_mietvertraege

    je_vertrag = _offene_sollstellungen(objekt, einzugsdatum, vertrag_ids)
    vertraege = {ss_liste[0].mietvertrag_id: ss_liste[0].mietvertrag for ss_liste in je_vertrag.values()}
    mandate = mandate_fuer_mietvertraege(vertraege.values(), stichtag=einzugsdatum)

    kandidaten_liste, ohne_mandat, ausgeschlossen = [], [], []
    for mv_id in sorted(vertraege, key=lambda i: vertraege[i].vertragsnummer):
        mv = vertraege[mv_id]
        sollstellungen = je_vertrag[mv_id]
        mandat = mandate.get(mv_id)
        if not hasattr(mv, 'personenkonto'):
            ausgeschlossen.append(_eintrag(mv, sollstellungen, GRUND_KEIN_PERSONENKONTO, 'Kein Mieterkonto am Mietvertrag'))
            continue
        if mandat is None:
            ohne_mandat.append(_eintrag(mv, sollstellungen, GRUND_KEIN_MANDAT, 'Kein aktives SEPA-Mandat'))
            continue
        grund = _ausschlussgrund(mv, mandat, einzugsdatum)
        if grund is not None:
            ausgeschlossen.append(_eintrag(mv, sollstellungen, *grund))
            continue
        kandidaten_liste.append(_Kandidat(mietvertrag=mv, mandat=mandat, sollstellungen=sollstellungen))

    if vertrag_ids is not None:
        from apps.personen.models import Mietvertrag
        for mv in Mietvertrag.objects.filter(pk__in=vertrag_ids - set(vertraege)).select_related('mieter', 'einheit'):
            ausgeschlossen.append(_eintrag(
                mv, [], GRUND_NICHTS_OFFEN, 'Keine fälligen offenen Sollstellungen zum Einzugsdatum',
            ))
    return kandidaten_liste, ohne_mandat, ausgeschlossen


def _baue_position(kandidat: _Kandidat, einzugsdatum: date, kreditor) -> dict:
    """Eine Lastschrift-Position (JSON-tauglich) je Mietvertrag; Format wie die WEG-Positionen."""
    mv, mandat, sollstellungen = kandidat.mietvertrag, kandidat.mandat, kandidat.sollstellungen
    betrag = sum((_rest(ss) for ss in sollstellungen), _NULL)
    return {
        'mietvertrag_id': str(mv.pk),
        'vertragsnummer': mv.vertragsnummer,
        'einheit_nr': mv.einheit.einheit_nr,
        'personenkonto_id': str(mv.personenkonto.pk),
        'sollstellung_ids': [str(ss.pk) for ss in sollstellungen],
        'opos_nrn': [ss.opos_nr for ss in sollstellungen],
        'betrag': str(betrag),
        'end_to_end_id': sollstellungen[0].opos_nr,
        'schuldner_name': mv.mieter.name,
        'schuldner_iban': mandat.iban.replace(' ', '').upper(),
        'schuldner_bic': mandat.bic or 'NOTPROVIDED',
        'mandatsreferenz': mandat.mandatsreferenz,
        'mandat_datum': mandat.unterzeichnet_am.isoformat(),
        'verwendungszweck': f'Miete {_periode_text(sollstellungen)} {mv.vertragsnummer}'[:140],
        'faelligkeitsdatum': einzugsdatum.isoformat(),
        'seq_typ': wirksame_sequenz(mandat),
        'kreditorkonto_iban': kreditor.iban if kreditor else '',
        'kreditorkonto_bic': (kreditor.bic if kreditor else '') or 'NOTPROVIDED',
    }


def kandidaten(objekt, einzugsdatum, mietvertrag_ids=None) -> Ergebnis:
    """Vorschau des Einzugs zum ``einzugsdatum`` (nur lesend, schreibt nichts).

    Je Mietvertrag mit faelligen offenen Sollstellungen: einziehbare Position (Betrag = Summe der
    Restbetraege) oder Eintrag in ``ohne_mandat`` bzw. ``ausgeschlossen`` mit Grund. ``mietvertrag_ids``
    beschraenkt auf eine Auswahl. WEG-Objekte -> ``ValidationError``. Fehlt am Objekt die Gläubiger-ID
    oder das Bewirtschaftungskonto, steht dies in ``hinweise`` (``erstelle_miet_lastschriftlauf`` lehnt ab).
    """
    einzugsdatum = _datum(einzugsdatum, 'einzugsdatum')
    _pruefe_objekt(objekt)
    ids = _normalisiere_vertrag_ids(objekt, mietvertrag_ids)
    kreditor = _kreditor(objekt)
    ergebnis = Ergebnis()
    try:
        _pruefe_glaeubiger(objekt, kreditor)
    except ValidationError as exc:
        ergebnis.hinweise.append(' '.join(exc.messages))
    kandidaten_liste, ergebnis.ohne_mandat, ergebnis.ausgeschlossen = _ermittle(objekt, einzugsdatum, ids)
    ergebnis.positionen = [_baue_position(k, einzugsdatum, kreditor) for k in kandidaten_liste]
    return ergebnis


# ---------------------------------------------------------------------------
# Lauf + Verbuchung
# ---------------------------------------------------------------------------

def idempotenz_schluessel(lauf, mietvertrag_id) -> uuid.UUID:
    """Deterministischer Idempotenzschluessel der Lastschrift-Zahlung (Lauf x Mietvertrag)."""
    return uuid.uuid5(_IDEMPOTENZ_NAMENSRAUM, f'miet-lastschrift:{lauf.pk}:{mietvertrag_id}')


def _sperre_personenkonten(kandidaten_liste: list) -> None:
    """Sperrt die Personenkonten aller Kandidaten in fester Reihenfolge (ID), bevor irgendetwas gebucht wird."""
    from apps.konten.models import Personenkonto

    ids = sorted(k.mietvertrag.personenkonto.pk for k in kandidaten_liste)
    list(Personenkonto.objects.select_for_update(of=('self',)).filter(pk__in=ids).order_by('pk'))


def _verbuche_position(lauf, kandidat: _Kandidat, position: dict, einzugsdatum: date, wj, user) -> dict:
    """Verbucht eine Position (Savepoint durch den Aufrufer); liefert die um Zahlung/Buchung ergaenzte Position."""
    mv = kandidat.mietvertrag
    konto_ls = _konto_strikt(wj, KONTO_LASTSCHRIFT, 'Forderungen aus Lastschrift')
    zahlung = erfasse_miet_zahlung(
        mv.personenkonto, konto_ls, Decimal(position['betrag']), einzugsdatum, user,
        buchungstext=f"SEPA-Lastschrift {position['verwendungszweck']}",
        sollstellungs_ids=[ss.pk for ss in kandidat.sollstellungen],
        idempotenz_schluessel=idempotenz_schluessel(lauf, mv.pk),
        quelle='lastschrift', lastschrift_lauf=lauf, sepa_mandat=kandidat.mandat,
    )
    if zahlung.betrag_zugeordnet != zahlung.betrag:
        # Darf nicht vorkommen (Betrag = Summe der Reste unter Sperre); lieber ausschliessen als Guthaben erzeugen.
        raise ValidationError('Die Lastschrift konnte nicht vollständig den Sollstellungen zugeordnet werden.')
    return {**position, 'zahlung_id': str(zahlung.pk), 'buchung_id': str(zahlung.buchung_id),
            'belegnr': zahlung.buchung.belegnr}


def _fehler_eintrag(kandidat: _Kandidat, meldung: str) -> dict:
    return _eintrag(kandidat.mietvertrag, kandidat.sollstellungen, GRUND_BUCHUNGSFEHLER, meldung)


def _grundtext(eintraege: list) -> str:
    return '; '.join(f"{e['vertragsnummer']}: {e['grund']}" for e in eintraege)


@transaction.atomic
def erstelle_miet_lastschriftlauf(objekt, einzugsdatum, user, mietvertrag_ids=None):
    """Bildet den Mieter-Lastschriftlauf (``quelle='miete'``) und verbucht ihn sofort. Regeln: siehe Modul-Docstring.

    Rueckgabe: der ``LastschriftLauf`` (``positionen`` = nur verbuchte Positionen, ``ohne_mandat`` und
    ``ausgeschlossen`` mit Gruenden, ``buchungen_erstellt=True``, ``buchungen_datum=einzugsdatum``).
    Fehler: ``ValidationError`` (objektweit) bzw. ``KeineEinziehbarenPositionen`` (nichts verbucht, kein Lauf).
    """
    from apps.buchhaltung.models import LastschriftLauf

    einzugsdatum = _datum(einzugsdatum, 'einzugsdatum')
    if user is None:
        raise ValidationError('Für den Lastschriftlauf ist ein Benutzer erforderlich.')
    _pruefe_objekt(objekt)
    kreditor = _kreditor(objekt)
    _pruefe_glaeubiger(objekt, kreditor)
    ids = _normalisiere_vertrag_ids(objekt, mietvertrag_ids)
    wj = _offenes_wj(objekt, einzugsdatum, 'der Einzug vom')

    # Sperrreihenfolge (Stufe 4f-8b): Objektzeile VOR den Personenkonten (wie ``erfasse_miet_zahlung`` und der Kautions-Service).
    from apps.objekte.models import Objekt
    Objekt.objects.select_for_update(no_key=True).get(pk=objekt.pk)
    # Vorabsperre der Personenkonten, danach die endgueltige Ermittlung (Reste unter Sperre).
    vorab, _om, _ag = _ermittle(objekt, einzugsdatum, ids)
    _sperre_personenkonten(vorab)
    kandidaten_liste, ohne_mandat, ausgeschlossen = _ermittle(objekt, einzugsdatum, ids)
    if not kandidaten_liste:
        raise KeineEinziehbarenPositionen(
            'Keine einziehbaren Positionen' + (f': {_grundtext(ohne_mandat + ausgeschlossen)}'
                                               if ohne_mandat or ausgeschlossen else '.'),
            ohne_mandat, ausgeschlossen,
        )

    lauf = LastschriftLauf.objects.create(
        objekt=objekt, quelle='miete', bezeichnung=f'Miete {einzugsdatum:%m/%Y}',
        faelligkeitsdatum=einzugsdatum, erstellt_von=user, lauf_quelle='manuell',
    )
    verbucht = []
    for kandidat in kandidaten_liste:
        position = _baue_position(kandidat, einzugsdatum, kreditor)
        try:
            with transaction.atomic():   # Savepoint je Mietvertrag: kein Teilzustand bei Fehler
                verbucht.append(_verbuche_position(lauf, kandidat, position, einzugsdatum, wj, user))
        except (ValidationError, IntegrityError) as exc:
            meldung = ' '.join(exc.messages) if isinstance(exc, ValidationError) else f'Datenbankfehler: {exc}'
            ausgeschlossen.append(_fehler_eintrag(kandidat, meldung))

    if not verbucht:
        raise KeineEinziehbarenPositionen(
            f'Keine einziehbaren Positionen: {_grundtext(ohne_mandat + ausgeschlossen)}',
            ohne_mandat, ausgeschlossen,    # die Transaktion (inkl. Lauf) wird zurueckgerollt
        )

    lauf.positionen = verbucht
    lauf.anzahl_positionen = len(verbucht)
    lauf.gesamt_summe = sum((Decimal(p['betrag']) for p in verbucht), _NULL)
    lauf.ohne_mandat = ohne_mandat
    lauf.ausgeschlossen = ausgeschlossen
    lauf.buchungen_erstellt = True
    lauf.buchungen_datum = einzugsdatum
    lauf.save(update_fields=[
        'positionen', 'anzahl_positionen', 'gesamt_summe', 'ohne_mandat', 'ausgeschlossen',
        'buchungen_erstellt', 'buchungen_datum',
    ])
    return lauf


# ---------------------------------------------------------------------------
# pain.008
# ---------------------------------------------------------------------------

def _pruefe_mietlauf(lauf) -> None:
    if lauf.quelle != 'miete':
        raise ValidationError('Kein Mieter-Lastschriftlauf.')


def lastschrift_xml(lauf) -> bytes:
    """pain.008.003.02 aus den gespeicherten Positionen des Mietlaufs (UTF-8-Bytes).

    Analog ``sepa_lastschrift.exportiere_lastschrift``; Glaeubiger wie im WEG-Download
    (Bewirtschaftungskonto, Glaeubiger-ID des Objekts). Enthaelt nur verbuchte Positionen.
    """
    from apps.buchhaltung.services.sepa_lastschrift import exportiere_lastschrift

    _pruefe_mietlauf(lauf)
    if not lauf.positionen:
        raise ValidationError('Keine Positionen vorhanden.')
    objekt = lauf.objekt
    kreditor = _kreditor(objekt)
    _pruefe_glaeubiger(objekt, kreditor)
    glaeubiger = {
        'name': kreditor.kontoinhaber or objekt.bezeichnung,
        'iban': kreditor.iban,
        'bic': kreditor.bic or 'NOTPROVIDED',
        'glaeubiger_id': objekt.glaeubiger_id,
    }
    lastschriften = []
    for pos in lauf.positionen:
        eintrag = dict(pos)
        eintrag['betrag'] = Decimal(pos['betrag'])
        eintrag['faelligkeitsdatum'] = date.fromisoformat(pos['faelligkeitsdatum'])
        eintrag['mandat_datum'] = date.fromisoformat(pos['mandat_datum'])
        lastschriften.append(eintrag)
    return exportiere_lastschrift(lastschriften, glaeubiger, erstellungsdatum=lauf.faelligkeitsdatum)


def exportiere_lauf(lauf) -> bytes:
    """Wie ``lastschrift_xml``; setzt den Lauf von 'erstellt' auf 'exportiert'."""
    xml = lastschrift_xml(lauf)
    if lauf.status == 'erstellt':
        lauf.status = 'exportiert'
        lauf.save(update_fields=['status'])
    return xml


def lauf_dateiname(lauf) -> str:
    """Dateiname nach WEG-Muster: ``lastschrift_JJJJMMTT_<objektnummer>.xml``."""
    return f"lastschrift_{lauf.faelligkeitsdatum.strftime('%Y%m%d')}_{lauf.objekt.objektnummer}.xml"
