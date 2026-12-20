"""
Guthaben-Auszahlung an Mieter ZH/SEV (Stufe GA-2) — FINANZWIRKSAM.

Der Service DOKUMENTIERT eine bereits ausgefuehrte Ueberweisung (kein pain.001): Guthaben (nicht zugeordneter und nicht ausgezahlter Rest aktiver
``MietZahlung``en) wird an den Mieter zurueckgezahlt. Beleg: ein ausgehender Kontoumsatz ODER (ohne Kontoumsatz) eine Pflichtbegruendung
(Muster Kautionsrueckzahlung, ``miet_kaution_service.erfasse_rueckzahlung``).

Aufbau (eine Funktion = eine Aufgabe):

* ``auszahlbare_zahlungen``   Quellzahlungen in FIFO-Reihenfolge (aktiv, Guthaben > 0, Zahlungsdatum <= Auszahlungsdatum, nie Kaution, Lastschrift erst
                              56 Tage nach Einzug); optional nur ausgewaehlte ``zahlung_ids``.
* ``plane_auszahlung``        alle Pruefungen und die Aufteilung auf Teile; sammelt HINDERNISSE (Code + Meldung) statt beim ersten abzubrechen
                              und schreibt NICHTS (Muster ``bk_verbuchung_service.plane_verbuchung``).
* ``vorschau_auszahlung``     lesende Vorschau (keine Sperre, kein Schalter) inkl. ``vorschau_hash``.
* ``erfasse_auszahlung``      bucht: Schalter + harte Code-Konstante, Sperren, Plan, Hindernisse, Hash, dann Buchung/Kopf/Teile/Cache/Kontoumsatz (atomar).
* ``storniere_auszahlung``    Gegenbuchung BA 098, Teile zurueck; ohne Ruecklauf faellt der Kontoumsatz auf offen zurueck, mit Ruecklauf-Eingang wird dieser
                              mit der Gegenbuchung verbucht.
* ``buchung_gehoert_zu_auszahlung`` / ``ausgang_betrifft_mieterguthaben``  Lese-Hilfen der Riegel (generischer/E-Banking-Storno, gelernte Regel; GA-3).
* ``kandidaten_zum_kontoumsatz`` Mieterkonten mit IBAN-Treffer und ausreichendem Guthaben (Lese-Hilfe).

Bankkonto: nie ein Treuhand-Kautionskonto (Hindernis 'bank_kautionskonto': IBAN des Kontoumsatz-Bankkontos = ``MietKaution.anlage_iban`` des Objekts bzw. ohne
Kontoumsatz 18100/Anlage-Sachkonto einer Kaution). Storno mit Ruecklauf: der Eingang muss auf demselben Bankkonto liegen wie die Auszahlung ('ruecklauf_bank_abweichend').

Buchung (eine je Auszahlung, Datum = Auszahlungsdatum): Soll Personenkonto (``soll_konto=None, personenkonto=PK``) / Haben Bank-Sachkonto, BA 019 'GH-AUS',
``steuer_kz=''``, ohne USt (kein Guthaben traegt im System gebuchte USt: BK-Erstattung ist zu D gemindert, Ueberzahlung erst bei Verrechnung - J2), Beleg
``MZ-JJJJ-NNNNNN``, festgeschrieben. ``miet_zahlung`` bleibt LEER, damit weder ``hebe_zuordnung_auf`` noch ``storniere_miet_zahlung`` sie mitdrehen.

Sperrreihenfolge (kein Deadlock; wie ``erfasse_miet_zahlung``): Objekt (no_key) -> Personenkonto -> Kontoumsatz (nach ID) -> [Storno: Auszahlung] ->
Quellzahlungen (nach ID). Alles in ``transaction.atomic``. Kein Django-Signal; die GoBD-Netze liegen unveraendert in ``Buchung.save``.

SCHALTER: ``settings.MIET_GUTHABEN_AUSZAHLUNG_AKTIV`` (Default AUS) UND die harte Code-Konstante ``_GUTHABEN_AUSZAHLUNG_FREIGEGEBEN`` muessen frei sein,
sonst ``GuthabenAuszahlungGesperrt`` (409, Code 'schalter_aus') bei Erfassen und Stornieren. Guthaben aus Zahlungen auf Vertraegen mit USt-Option (ausser
BK-Gutschriften) braucht zusaetzlich ``MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV`` (Hindernis 'ust_schalter_aus', 409; Steuerberater-Frage SB-A).
Vorschau, Liste und Kandidaten sind immer erlaubt.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services import miet_zahlung_service as zs
from apps.buchhaltung.services.bk_stammdaten_service import _euro, _hindernis, _warnung

D = Decimal
_NULL = D('0.00')
BA_AUSZAHLUNG = '019'                 # GH-AUS
BA_STORNO = '098'                     # STO
KONTO_KAUTIONSKONTO = '18100'         # Treuhand-Kautionskonto (W2: nie Quelle einer Guthaben-Auszahlung)
KONTOUMSATZ_OFFEN = ('importiert', 'erkannt', 'vorschlag', 'unklar')
LASTSCHRIFT_FRIST_TAGE = 56           # N45: Lastschrift erst nach der 8-Wochen-Erstattungsfrist (SEPA-Core) auszahlbar
MIN_BEGRUENDUNG = 10

# Harte technische Sperre (unabhaengig von der Umgebung): die Guthaben-Auszahlung ist gebaut, bleibt aber bis zur ausdruecklichen Freigabe durch den
# Nutzer gesperrt (offene Steuerberater-/Anwaltsfragen SB-A..C, RA-A..E). KEIN System bucht - auch nicht mit MIET_GUTHABEN_AUSZAHLUNG_AKTIV=True.
# Nur die Freigabe-Entscheidung des Nutzers setzt diese Konstante auf True.
_GUTHABEN_AUSZAHLUNG_FREIGEGEBEN = False

MSG_SCHALTER_AUS = (
    'Die Guthaben-Auszahlung ist auf diesem System nicht freigeschaltet (Einstellung MIET_GUTHABEN_AUSZAHLUNG_AKTIV ist aus). '
    'Vorschau und Liste sind weiterhin möglich.'
)
MSG_TECHNISCH_GESPERRT = 'Die Guthaben-Auszahlung ist bis zur ausdrücklichen Freigabe technisch gesperrt.'

# Hindernis-Codes, die als Zustandskonflikt (REST 409) statt als Eingabefehler (400) gelten.
KONFLIKT_CODES = (
    'schalter_aus', 'ust_schalter_aus', 'ku_verbucht', 'veraltet', 'bereits_storniert', 'quelle_nicht_aktiv', 'idempotenz_konflikt', 'integritaetskonflikt',
)

# Constraint-Namen, die beim Anlegen des Kopfs einen bekannten Konflikt bedeuten (siehe ``_konflikt_aus_integrity``).
_CONSTRAINT_KU_AKTIV = 'uniq_miet_gh_ausz_ku_aktiv'
_CONSTRAINT_IDEMPOTENZ = 'idempotenz_schluessel'


# ---------------------------------------------------------------------------
# Fehler
# ---------------------------------------------------------------------------

class GuthabenAuszahlungFehler(ValidationError):
    """Fachlicher Fehler (REST 400) mit maschinenlesbarem ``fehlercode`` und optionaler Hindernisliste."""

    def __init__(self, meldung, fehlercode: str = '', hindernisse: Optional[list] = None):
        super().__init__(meldung)
        self.fehlercode = fehlercode
        self.hindernisse = hindernisse or []


class GuthabenAuszahlungKonflikt(GuthabenAuszahlungFehler):
    """Zustandskonflikt (REST 409): Schalter aus, Kontoumsatz verbucht, veraltete Vorschau, bereits storniert, Quelle nicht mehr aktiv."""


class GuthabenAuszahlungGesperrt(GuthabenAuszahlungKonflikt):
    """Schalter aus bzw. harte Code-Sperre (REST 409, Code 'schalter_aus')."""


# ---------------------------------------------------------------------------
# Schalter
# ---------------------------------------------------------------------------

def auszahlung_aktiv() -> bool:
    """True, wenn Erfassen/Stornieren per Umgebung freigeschaltet ist (``MIET_GUTHABEN_AUSZAHLUNG_AKTIV``, Default AUS)."""
    return bool(getattr(settings, 'MIET_GUTHABEN_AUSZAHLUNG_AKTIV', False))


def ust_aktiv() -> bool:
    """True, wenn Guthaben steuerpflichtiger Vertraege ausgezahlt werden darf (``MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV``, Default AUS)."""
    return bool(getattr(settings, 'MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV', False))


def freigabegrund() -> Optional[str]:
    """Warum Erfassen/Stornieren auf diesem System gesperrt ist (Text), oder None, wenn frei: zuerst der Umgebungsschalter, dann die Code-Konstante."""
    if not auszahlung_aktiv():
        return MSG_SCHALTER_AUS
    if not _GUTHABEN_AUSZAHLUNG_FREIGEGEBEN:
        return MSG_TECHNISCH_GESPERRT
    return None


def schalterstand() -> dict:
    """Schalter fuer die Anzeige (Vorschau/Liste)."""
    grund = freigabegrund()
    return {
        'aktiv': auszahlung_aktiv(), 'ust_aktiv': ust_aktiv(), 'freigegeben': bool(_GUTHABEN_AUSZAHLUNG_FREIGEGEBEN),
        'frei': grund is None, 'grund': grund,
    }


def pruefe_freigabe() -> None:
    """``GuthabenAuszahlungGesperrt`` (409, 'schalter_aus'), solange Schalter oder harte Code-Konstante gesperrt sind."""
    grund = freigabegrund()
    if grund is not None:
        raise GuthabenAuszahlungGesperrt(grund, 'schalter_aus')


# ---------------------------------------------------------------------------
# Kleine Helfer
# ---------------------------------------------------------------------------

def _heute() -> date:
    return ss_service._heute()


def _lies_betrag(wert, name: str = 'betrag') -> Optional[Decimal]:
    """None bleibt None; sonst Decimal > 0 mit hoechstens zwei Nachkommastellen (float -> TypeError), Fehler als ``GuthabenAuszahlungFehler``."""
    if wert is None or (isinstance(wert, str) and not wert.strip()):
        return None
    try:
        return ks._betrag(wert, name)
    except ValidationError as exc:
        raise GuthabenAuszahlungFehler(exc.messages[0], 'betrag_ungueltig') from exc


def _lies_datum(wert, name: str = 'datum') -> Optional[date]:
    if wert is None or wert == '':
        return None
    try:
        return ks._datum(wert, name)
    except ValidationError as exc:
        raise GuthabenAuszahlungFehler(exc.messages[0], 'datum_ungueltig') from exc


def _lies_ids(zahlung_ids) -> Optional[list]:
    if zahlung_ids is None:
        return None
    return [zs._uuid(z, 'zahlung_ids') for z in zahlung_ids]


def _pflicht_grund(grund, wozu: str, code: str) -> str:
    text = ks._text(grund)
    if len(text) < MIN_BEGRUENDUNG:
        raise GuthabenAuszahlungFehler(f'Für {wozu} ist eine Begründung mit mindestens {MIN_BEGRUENDUNG} Zeichen erforderlich.', code)
    return text


def _vertragstext(mv) -> str:
    return f'{mv.vertragsnummer} {mv.mieter.name}'.strip()


def _konto_text(konto) -> str:
    return f'{konto.kontonummer} {konto.kontoname}'.strip()


def _hash(daten: dict) -> str:
    return ks._hash(daten)


# ---------------------------------------------------------------------------
# Quellzahlungen
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Quelle:
    """Eine auszahlbare Quellzahlung mit ihrem Guthaben VOR der Auszahlung."""
    zahlung: object
    guthaben: Decimal


@dataclass
class _Quellen:
    quellen: list = field(default_factory=list)          # [_Quelle] in FIFO-Reihenfolge
    ausgeschlossen: list = field(default_factory=list)   # [(zahlung, guthaben, code)] - Guthaben > 0, aber nicht auszahlbar
    unbekannt: list = field(default_factory=list)        # ausdruecklich gewaehlte IDs ohne auszahlbares Guthaben


def _fifo_schluessel(z) -> tuple:
    return (z.zahlungsdatum, z.erstellt_am, str(z.pk))


def _ausschlussgrund(z, datum: date) -> Optional[str]:
    """Code, warum eine Zahlung MIT Guthaben nicht (zu diesem Datum) auszahlbar ist; None = auszahlbar."""
    if z.quelle == 'kaution' or zs._gehoert_zur_kaution(z):
        return 'quelle_kaution'
    if z.zahlungsdatum > datum:
        return 'datum_vor_quelle'
    if z.quelle == 'lastschrift' and z.zahlungsdatum + timedelta(days=LASTSCHRIFT_FRIST_TAGE) > datum:
        return 'lastschrift_erstattungsfrist'
    return None


def _klassifiziere_zahlungen(personenkonto, datum: date, zahlung_ids=None, sperren: bool = False) -> _Quellen:
    from apps.buchhaltung.models import MietZahlung

    qs = MietZahlung.objects.filter(
        personenkonto_id=personenkonto.pk, status='aktiv', betrag__gt=F('betrag_zugeordnet') + F('betrag_ausgezahlt'),
    ).select_related('mietvertrag__mieter', 'buchung')
    if sperren:
        qs = qs.select_for_update(of=('self',))
    alle = list(qs.order_by('id'))                          # Sperrreihenfolge: nach ID; die FIFO-Reihenfolge folgt erst danach
    ergebnis = _Quellen()
    gewaehlt = None if zahlung_ids is None else set(zahlung_ids)
    if gewaehlt is not None:
        vorhanden = {z.pk for z in alle}
        ergebnis.unbekannt = sorted((i for i in gewaehlt if i not in vorhanden), key=str)
        alle = [z for z in alle if z.pk in gewaehlt]
    for z in sorted(alle, key=_fifo_schluessel):
        grund = _ausschlussgrund(z, datum)
        if grund is None:
            ergebnis.quellen.append(_Quelle(z, z.guthaben))
        else:
            ergebnis.ausgeschlossen.append((z, z.guthaben, grund))
    return ergebnis


def auszahlbare_zahlungen(personenkonto, datum: date, zahlung_ids=None, sperren: bool = False) -> list:
    """Auszahlbare Quellzahlungen des Mieterkontos zum Auszahlungsdatum als ``[_Quelle(zahlung, guthaben)]`` in FIFO-Reihenfolge
    (Zahlungsdatum, Erfassung, ID): Status 'aktiv', Guthaben > 0, Zahlungsdatum <= ``datum``, nie quelle 'kaution' bzw. Mietanteil einer aufgeteilten
    Ueberweisung (N44), Lastschrift erst ab Zahlungsdatum + 56 Tage (N45). ``zahlung_ids``: nur diese. ``sperren``: ``select_for_update`` (nach ID)."""
    return _klassifiziere_zahlungen(personenkonto, datum, _lies_ids(zahlung_ids), sperren).quellen


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

@dataclass
class AuszahlungsPlan:
    """Ergebnis von ``plane_auszahlung``: Aufteilung, Konten, Hindernisse und Warnungen; schreibt nichts."""
    personenkonto: object
    betrag: Optional[Decimal] = None
    datum: Optional[date] = None
    kontoumsatz: Optional[object] = None
    ohne_grund: str = ''
    wj: Optional[object] = None
    bank: Optional[object] = None
    teile: list = field(default_factory=list)            # [(zahlung, guthaben_vorher, teilbetrag)]
    auszahlbar_gesamt: Decimal = _NULL
    offene_faellig: Decimal = _NULL
    empfaenger_iban: str = ''
    empfaenger_name: str = ''
    verwendungszweck: str = ''
    verwendungszweck_vorschlag: str = ''
    abweichend_begruendung: str = ''
    trotz_offener_posten: bool = False
    ust_noetig: bool = False
    hindernisse: list = field(default_factory=list)
    warnungen: list = field(default_factory=list)

    @property
    def mietvertrag(self):
        return self.personenkonto.mietvertrag

    @property
    def ausfuehrbar(self) -> bool:
        return not self.hindernisse

    def hindernis(self, code: str, meldung: str, **extra) -> None:
        self.hindernisse.append(_hindernis(code, meldung, **extra))

    def warnung(self, code: str, meldung: str, **extra) -> None:
        self.warnungen.append(_warnung(code, meldung, **extra))

    def hash(self) -> str:
        ku = self.kontoumsatz
        return _hash({
            'pk': self.personenkonto.pk, 'betrag': self.betrag, 'datum': self.datum,
            'ku': [ku.pk, ku.status, ku.betrag] if ku is not None else '',
            'bank': self.bank.pk if self.bank is not None else '',
            'teile': [[z.pk, g, t] for z, g, t in self.teile], 'offen_faellig': self.offene_faellig,
        })

    def buchungszeilen(self) -> list:
        if self.betrag is None or self.datum is None or self.bank is None:
            return []
        pk = self.personenkonto
        return [{
            'soll': f'Personenkonto {pk.kontonummer} {self.mietvertrag.mieter.name}'.strip(), 'haben': _konto_text(self.bank), 'betrag': self.betrag,
            'buchungsart': BA_AUSZAHLUNG, 'steuer_kz': '', 'buchungsdatum': self.datum, 'text': f'Guthaben-Auszahlung {_vertragstext(self.mietvertrag)}',
        }]

    def als_dict(self) -> dict:
        pk, mv = self.personenkonto, self.personenkonto.mietvertrag if self.personenkonto.mietvertrag_id else None
        ku = self.kontoumsatz
        return {
            'personenkonto_id': pk.pk, 'kontonummer': pk.kontonummer, 'objekt_id': pk.objekt_id,
            'mietvertrag_id': mv.pk if mv else None, 'vertragsnummer': mv.vertragsnummer if mv else '',
            'mieter_name': mv.mieter.name if mv else '',
            'betrag': self.betrag, 'datum': self.datum, 'wirtschaftsjahr': self.wj.jahr if self.wj else None,
            'kontoumsatz_id': ku.pk if ku is not None else None, 'ohne_kontoumsatz_grund': self.ohne_grund,
            'bank_konto': _konto_text(self.bank) if self.bank is not None else None,
            'teile': [{
                'zahlung_id': z.pk, 'zahlungsdatum': z.zahlungsdatum, 'quelle': z.quelle, 'belegnr': z.buchung.belegnr if z.buchung_id else '',
                'guthaben_vorher': g, 'betrag': t, 'guthaben_nachher': g - t,
            } for z, g, t in self.teile],
            'auszahlbar_gesamt': self.auszahlbar_gesamt, 'offene_posten_faellig': self.offene_faellig,
            'buchungszeilen': self.buchungszeilen(),
            'empfaenger': {
                'iban': self.empfaenger_iban, 'name': self.empfaenger_name, 'verwendungszweck_vorschlag': self.verwendungszweck_vorschlag,
                'abweichend': bool(self.abweichend_begruendung),
            },
            'ust_noetig': self.ust_noetig, 'trotz_offener_posten': self.trotz_offener_posten,
            'hindernisse': self.hindernisse, 'warnungen': self.warnungen, 'ausfuehrbar': self.ausfuehrbar,
            'schalter': schalterstand(), 'vorschau_hash': self.hash(),
        }


def _pruefe_kontoumsatz(plan: AuszahlungsPlan, ku, pk) -> None:
    """Kontoumsatz (unter Sperre, wenn der Aufrufer sperrt): offen, nicht anderweitig verbucht, gleiches Objekt, Ausgang."""
    from apps.buchhaltung.models import MietGuthabenAuszahlung, MietKautionBewegung, MietZahlung, UStFinanzamtZahlung

    if (
        ku.status == 'verbucht'
        or MietZahlung.objects.filter(kontoumsatz=ku).exists()
        or UStFinanzamtZahlung.objects.filter(kontoumsatz=ku, status='aktiv').exists()
        or MietKautionBewegung.objects.filter(kontoumsatz=ku, storniert_am__isnull=True).exists()
        or MietGuthabenAuszahlung.objects.filter(kontoumsatz=ku, status='aktiv').exists()
        or MietGuthabenAuszahlung.objects.filter(ruecklauf_kontoumsatz=ku).exists()
    ):
        plan.hindernis('ku_verbucht', 'Dieser Kontoumsatz ist bereits verbucht.')
    elif ku.status not in KONTOUMSATZ_OFFEN:
        plan.hindernis('ku_nicht_offen', f'Der Kontoumsatz hat den Status „{ku.get_status_display()}“ und kann nicht als Guthaben-Auszahlung gebucht werden.')
    if ku.objekt_id is None or ku.objekt_id != pk.objekt_id:
        plan.hindernis('ku_fremdes_objekt', 'Der Kontoumsatz gehört nicht zum Objekt des Mieterkontos.')
    if ku.betrag >= 0:
        plan.hindernis('ku_kein_ausgang', 'Der Kontoumsatz ist kein Ausgang: eine Guthaben-Auszahlung braucht eine Überweisung an den Mieter (negativer Betrag).')


def _betrag_und_datum(plan: AuszahlungsPlan, betrag, datum) -> None:
    """Betrag und Datum festlegen (mit Kontoumsatz: Betrag = -Umsatz, Datum = Umsatzdatum) und deren Hindernisse sammeln."""
    ku = plan.kontoumsatz
    plan.betrag = betrag
    plan.datum = datum
    if ku is not None:
        if ku.betrag < 0:
            if betrag is not None and betrag != -ku.betrag:
                plan.hindernis('ku_betrag_abweichend', f'Der Betrag ({_euro(betrag)}) muss dem Kontoumsatz ({_euro(-ku.betrag)}) entsprechen; eine Aufteilung ist hier nicht möglich.')
            elif betrag is None:
                plan.betrag = -ku.betrag
        if datum is not None and datum != ku.buchungsdatum:
            plan.hindernis('ku_datum_abweichend', 'Bei einem Kontoumsatz gilt das Datum des Umsatzes.')
        plan.datum = ku.buchungsdatum
    if plan.betrag is None:
        plan.hindernis('betrag_fehlt', 'Bitte den Auszahlungsbetrag angeben.')
    if plan.datum is None:
        plan.hindernis('datum_fehlt', 'Bitte das Auszahlungsdatum angeben.')
    elif plan.datum > _heute():
        plan.hindernis('datum_zukunft', 'Das Datum der Auszahlung darf nicht in der Zukunft liegen (die Überweisung muss bereits ausgeführt sein).')


def _beleg_ohne_kontoumsatz(plan: AuszahlungsPlan, ohne_grund: str) -> None:
    if plan.kontoumsatz is not None:
        plan.ohne_grund = ''
        return
    plan.ohne_grund = ohne_grund
    if len(ohne_grund) < MIN_BEGRUENDUNG:
        plan.hindernis('grund_fehlt', f'Ohne Kontoumsatz ist eine Begründung mit mindestens {MIN_BEGRUENDUNG} Zeichen (ohne_kontoumsatz_grund) erforderlich.')
    plan.warnung(
        'ohne_kontoumsatz',
        'Ohne Kontoumsatz gebucht: den Kontoumsatz dieser Überweisung später NICHT zusätzlich buchen (sonst wäre die Auszahlung doppelt erfasst).',
    )


def _bank_und_wj(plan: AuszahlungsPlan, bank_sachkonto) -> None:
    """Wirtschaftsjahr (muss existieren und offen sein) und Bank-Sachkonto (Geldkonto, nie 1650/13650/1776), strikt im Jahr des Datums."""
    from apps.buchhaltung.services.ebanking_buchungs_service import _ermittle_bank_sachkonto
    from apps.objekte.models import Wirtschaftsjahr

    pk, ku, datum = plan.personenkonto, plan.kontoumsatz, plan.datum
    if datum is None:
        return
    wj = Wirtschaftsjahr.objects.filter(objekt_id=pk.objekt_id, jahr=datum.year).first()
    if wj is None:
        plan.hindernis('wj_fehlt', f'Für das Objekt existiert kein Wirtschaftsjahr {datum.year} (Auszahlung vom {datum:%d.%m.%Y}).')
        return
    if wj.status != 'offen':
        plan.hindernis('wj_geschlossen', f'Das Wirtschaftsjahr {datum.year} ist abgeschlossen — die Auszahlung vom {datum:%d.%m.%Y} kann nicht gebucht werden.')
        return
    plan.wj = wj
    if bank_sachkonto is not None:
        wjk = bank_sachkonto.wirtschaftsjahr
        if wjk is None or wjk.objekt_id != pk.objekt_id:
            plan.hindernis('bank_ungueltig', 'Das Bank-Sachkonto gehört nicht zum Objekt des Mieterkontos.')
            return
    if ku is not None:
        bank = _ermittle_bank_sachkonto(ku)
        if bank is None or bank.wirtschaftsjahr_id != wj.pk:
            plan.hindernis('konto_fehlt', f'Kein Bank-Sachkonto (18xxx) im Wirtschaftsjahr {wj.jahr} des Umsatzdatums gefunden.')
            return
        if bank_sachkonto is not None and bank_sachkonto.kontonummer != bank.kontonummer:
            plan.hindernis('bank_ungueltig', f'Bei einem Kontoumsatz wird das Bankkonto aus dem Umsatz bestimmt ({bank.kontonummer}); das angegebene Konto {bank_sachkonto.kontonummer} weicht ab.')
            return
    else:
        if bank_sachkonto is None:
            plan.hindernis('bank_ungueltig', 'Ohne Kontoumsatz ist ein Bank-Sachkonto (bank_sachkonto) erforderlich.')
            return
        try:
            bank = zs._konto_strikt(wj, bank_sachkonto.kontonummer, bank_sachkonto.kontoname or 'Bank')
        except ValidationError as exc:
            plan.hindernis('konto_fehlt', exc.messages[0])
            return
    if not ks.ist_geldkonto(bank):
        plan.hindernis('bank_ungueltig', f'Das Konto {bank.kontonummer} ({bank.kontoname}) kann nicht als Bankkonto einer Auszahlung dienen: erlaubt sind nur Bank-Sachkonten (18xxx) und die Kasse ({ks.KONTO_KASSE}).')
        return
    try:
        zs._pruefe_bank_nicht_ust_verrechnungskonto(pk.objekt, bank, 'manuell')
    except ValidationError as exc:
        plan.hindernis('bank_ungueltig', exc.messages[0])
        return
    plan.bank = bank


def _ist_kautionskonto_umsatz(objekt_id, ku, wj) -> bool:
    """True, wenn das Bankkonto des Kontoumsatzes ein Kautionskonto (``MietKaution.anlage_iban``) des Objekts ist - egal ob zu einer oder einer anderen
    Kaution: ``_kautionsbank_des_kontoumsatzes`` meldet beides (Konto oder ValidationError), kein Treffer = None. Eine beliebige Kaution mit Anlage-IBAN
    genuegt, weil die Funktion zusaetzlich alle ANDEREN Kautionen des Objekts prueft."""
    from apps.buchhaltung.models import MietKaution

    kaution = MietKaution.objects.filter(objekt_id=objekt_id).exclude(anlage_iban='').first()
    if kaution is None:
        return False
    try:
        return ks._kautionsbank_des_kontoumsatzes(kaution, ku, wj) is not None
    except ValidationError:
        return True


def _ist_kautions_sachkonto(objekt_id, konto) -> bool:
    """True fuer das Kautionskonto 18100 und jedes als Anlage-Sachkonto einer Kaution des Objekts hinterlegte Konto (Vergleich ueber die Kontonummer)."""
    from apps.buchhaltung.models import MietKaution

    if konto.kontonummer == KONTO_KAUTIONSKONTO:
        return True
    return MietKaution.objects.filter(objekt_id=objekt_id, anlage_bank_sachkonto__kontonummer=konto.kontonummer).exists()


def _pruefe_kein_kautionskonto(plan: AuszahlungsPlan, bank_sachkonto) -> None:
    """Hindernis 'bank_kautionskonto': Guthaben wird nie vom Treuhand-Kautionskonto ausgezahlt. Mit Kontoumsatz: dessen Bankkonto ist ein Kautionskonto;
    ohne Kontoumsatz: das gewaehlte Sachkonto ist 18100 bzw. ein Anlage-Sachkonto einer Kaution."""
    ku, pk = plan.kontoumsatz, plan.personenkonto
    if plan.wj is None:
        return
    if ku is not None:
        treffer = _ist_kautionskonto_umsatz(pk.objekt_id, ku, plan.wj)
    else:
        treffer = plan.bank is not None and _ist_kautions_sachkonto(pk.objekt_id, plan.bank)
    if treffer:
        plan.hindernis(
            'bank_kautionskonto',
            'Das Bankkonto gehört zu einer Mietkaution (Treuhand-Kautionskonto): Mieterguthaben darf nicht vom Kautionskonto ausgezahlt werden. '
            'Bitte die Auszahlung vom Bewirtschaftungskonto buchen bzw. die Kaution über die Kautionsrückzahlung abwickeln.',
        )


def _empfaenger(plan: AuszahlungsPlan, abweichend: str) -> None:
    """Empfaenger-IBAN/-Name; mit Kontoumsatz muss dessen Gegen-IBAN dem Mieter gehoeren (sonst Hindernis, nur mit Begruendung aufhebbar)."""
    from apps.buchhaltung.services import miet_erkennungs_service as erk

    mv = plan.mietvertrag
    plan.verwendungszweck_vorschlag = f'Guthaben-Auszahlung {_vertragstext(mv)}'[:140]
    ku = plan.kontoumsatz
    if ku is None:
        ibans = sorted(erk._person_ibans(mv.mieter)) or sorted(erk._mandats_ibans([mv.pk]).get(mv.pk, set()))
        plan.empfaenger_iban = ibans[0] if ibans else ''
        plan.empfaenger_name = mv.mieter.name
        plan.verwendungszweck = plan.verwendungszweck_vorschlag
        return
    plan.empfaenger_iban = erk.normalisiere_iban(ku.auftraggeber_iban)
    plan.empfaenger_name = (ku.auftraggeber_name or '')[:140]
    plan.verwendungszweck = (ku.verwendungszweck or '')[:140] or plan.verwendungszweck_vorschlag
    if mv.pk in erk.mietvertrag_ids_zur_iban(ku):
        return
    if len(abweichend) >= MIN_BEGRUENDUNG:
        plan.abweichend_begruendung = abweichend
        plan.warnung('empfaenger_fremd', f'Die IBAN des Kontoumsatzes ({erk.maskiere_iban(ku.auftraggeber_iban) or "keine"}) gehört nicht zum Mieter; auf Grund der Begründung zugelassen.')
    else:
        plan.hindernis(
            'empfaenger_fremd',
            f'Die IBAN des Kontoumsatzes ({erk.maskiere_iban(ku.auftraggeber_iban) or "keine"}) gehört nicht zum Mieter dieses Kontos. '
            f'Nur mit einer Begründung (abweichender_empfaenger_begruendung, mindestens {MIN_BEGRUENDUNG} Zeichen) zulässig.',
        )


def _teile_bilden(plan: AuszahlungsPlan, quellen: _Quellen, explizit: bool) -> None:
    """FIFO-Aufteilung des Betrags auf die Quellzahlungen (der letzte Teil darf anteilig sein) samt der Hindernisse zu ausgeschlossenen Quellen."""
    plan.auszahlbar_gesamt = sum((q.guthaben for q in quellen.quellen), _NULL)
    texte = {
        'quelle_kaution': 'gehört zu einer Mietkaution (Verrechnung/Einbehalt bzw. Mietanteil einer aufgeteilten Überweisung) und ist nicht auszahlbar',
        'datum_vor_quelle': 'liegt nach dem Auszahlungsdatum',
        'lastschrift_erstattungsfrist': f'ist eine Lastschrift, die erst {LASTSCHRIFT_FRIST_TAGE} Tage nach dem Einzug (Erstattungsfrist) auszahlbar ist',
    }
    if explizit:
        for i in quellen.unbekannt:
            plan.hindernis('zahlung_nicht_auszahlbar', f'Die Zahlung {i} gehört nicht zu diesem Mieterkonto, ist nicht aktiv oder hat kein Guthaben.', zahlung_id=i)
        for z, g, code in quellen.ausgeschlossen:
            plan.hindernis(code, f'Die Zahlung {z.buchung.belegnr if z.buchung_id else z.pk} vom {z.zahlungsdatum:%d.%m.%Y} {texte[code]}.', zahlung_id=z.pk)
    rest = plan.betrag if plan.betrag is not None else _NULL
    for q in quellen.quellen:
        if rest <= 0:
            break
        teil = min(q.guthaben, rest)
        plan.teile.append((q.zahlung, q.guthaben, teil))
        rest -= teil
    if plan.betrag is not None and rest > 0:
        plan.hindernis('betrag_ueber_guthaben', f'Der Betrag ({_euro(plan.betrag)}) übersteigt das auszahlbare Guthaben ({_euro(plan.auszahlbar_gesamt)}) zum {plan.datum:%d.%m.%Y}.')
        if not explizit:
            gesehen = set()
            for _z, _g, code in quellen.ausgeschlossen:
                if code in ('quelle_kaution', 'lastschrift_erstattungsfrist') and code not in gesehen:
                    gesehen.add(code)
                    plan.hindernis(code, f'Ein Teil des Guthabens ist nicht auszahlbar: die Zahlung {texte[code]}.')


def _steuer_und_zeitraum(plan: AuszahlungsPlan) -> None:
    """USt-Schalter (Guthaben steuerpflichtiger Vertraege, ausser BK-Gutschrift) und abgeschlossene Voranmeldung zum Auszahlungsdatum."""
    from apps.buchhaltung.services.ust_voranmeldung_sperre_service import aktive_voranmeldung

    mv = plan.mietvertrag
    plan.ust_noetig = bool(mv.umsatzsteuer_option) and any(z.quelle != 'bk_erstattung' for z, _g, _t in plan.teile)
    if not plan.ust_noetig:
        return
    if not ust_aktiv():
        plan.hindernis(
            'ust_schalter_aus',
            'Guthaben aus Zahlungen auf einem Vertrag mit Umsatzsteuer-Option (ausgenommen Gutschriften aus der BK-Abrechnung) darf auf diesem System '
            'nicht ausgezahlt werden (Einstellung MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV ist aus; offene Steuerberater-Frage).',
        )
    if plan.datum is not None:
        va = aktive_voranmeldung(plan.personenkonto.objekt_id, plan.datum)
        if va is not None:
            plan.hindernis(
                'va_zeitraum_verbucht',
                f'Der Zeitraum {va.zeitraum_von:%d.%m.%Y}–{va.zeitraum_bis:%d.%m.%Y} ist per Umsatzsteuer-Voranmeldung abgeschlossen: das Guthaben dieses '
                'steuerpflichtigen Vertrags kann dort nicht ausgezahlt werden (zuerst die Voranmeldung stornieren).',
            )


def _offene_posten(plan: AuszahlungsPlan, trotz: bool) -> None:
    from apps.buchhaltung.services.miet_erkennungs_service import _offene_reste

    _liste, faellig = _offene_reste([plan.personenkonto.pk], _heute()).get(plan.personenkonto.pk, ([], _NULL))
    plan.offene_faellig = faellig
    plan.trotz_offener_posten = bool(trotz) and faellig > 0
    if faellig <= 0:
        return
    if trotz:
        plan.warnung('offene_posten', f'Der Mieter hat fällige offene Posten über {_euro(faellig)}; die Auszahlung wurde ausdrücklich bestätigt (Aufrechnung geprüft).')
    else:
        plan.hindernis(
            'offene_posten',
            f'Der Mieter hat fällige offene Posten über {_euro(faellig)}. Das Guthaben sollte zuerst verrechnet werden; '
            'eine Auszahlung trotzdem nur mit ausdrücklicher Bestätigung (trotz_offener_posten).',
        )


def _kontohinweise(plan: AuszahlungsPlan) -> None:
    pk, mv = plan.personenkonto, plan.mietvertrag
    if pk.status == 'archiviert':
        plan.warnung('konto_archiviert', 'Das Mieterkonto ist archiviert.')
    if mv.status == 'beendet':
        plan.warnung('vertrag_beendet', 'Der Mietvertrag ist beendet (Auszahlung an den ehemaligen Mieter).')


def plane_auszahlung(personenkonto, betrag, datum, *, kontoumsatz=None, bank_sachkonto=None, ohne_kontoumsatz_grund: str = '', zahlung_ids=None,
                     abweichender_empfaenger_begruendung: str = '', trotz_offener_posten: bool = False, sperren: bool = False) -> AuszahlungsPlan:
    """Alle Pruefungen einer Auszahlung auf dem uebergebenen (ggf. gesperrten) Stand; sammelt Hindernisse, schreibt NICHTS.

    ``personenkonto`` mit ``objekt``/``mietvertrag__mieter`` geladen; ``kontoumsatz`` (Ausgang) bestimmt Betrag/Datum/Bank, sonst ``bank_sachkonto`` und
    Pflichtbegruendung. ``zahlung_ids``: nur diese Quellen (FIFO, letzter Teil anteilig). ``sperren``: Quellzahlungen mit ``select_for_update`` laden.
    Rueckgabe: ``AuszahlungsPlan`` (``hindernisse`` leer = ausfuehrbar). Ungueltige Betrags-/Datumsformate: ``GuthabenAuszahlungFehler`` (400).
    """
    betrag = _lies_betrag(betrag)
    datum = _lies_datum(datum)
    ids = _lies_ids(zahlung_ids)
    plan = AuszahlungsPlan(personenkonto=personenkonto, kontoumsatz=kontoumsatz)
    objekt = personenkonto.objekt
    if not personenkonto.ist_mieterkonto or personenkonto.mietvertrag_id is None or objekt.objekt_typ not in ss_service.MIETOBJEKT_TYPEN:
        plan.hindernis('kein_mieterkonto', 'Guthaben-Auszahlungen gibt es nur für Mieterkonten mit Mietvertrag (ZH/SEV).')
        return plan
    if kontoumsatz is not None:
        _pruefe_kontoumsatz(plan, kontoumsatz, personenkonto)
    _betrag_und_datum(plan, betrag, datum)
    _beleg_ohne_kontoumsatz(plan, ks._text(ohne_kontoumsatz_grund))
    _bank_und_wj(plan, bank_sachkonto)
    _pruefe_kein_kautionskonto(plan, bank_sachkonto)
    _empfaenger(plan, ks._text(abweichender_empfaenger_begruendung))
    _kontohinweise(plan)
    _offene_posten(plan, trotz_offener_posten)
    if plan.datum is not None:
        _teile_bilden(plan, _klassifiziere_zahlungen(personenkonto, plan.datum, ids, sperren), explizit=ids is not None)
        _steuer_und_zeitraum(plan)
    return plan


# ---------------------------------------------------------------------------
# Vorschau / Erfassen
# ---------------------------------------------------------------------------

def _lade_personenkonto_lesend(personenkonto):
    from apps.konten.models import Personenkonto

    return Personenkonto.objects.select_related('objekt', 'mietvertrag__mieter', 'mietvertrag__einheit').get(pk=personenkonto.pk)


def _lade_kontoumsatz_lesend(kontoumsatz):
    return None if kontoumsatz is None else ks._lade_kontoumsatz_lesend(kontoumsatz)


def vorschau_auszahlung(personenkonto, betrag=None, datum=None, *, kontoumsatz=None, bank_sachkonto=None, ohne_kontoumsatz_grund: str = '',
                        zahlung_ids=None, abweichender_empfaenger_begruendung: str = '', trotz_offener_posten: bool = False) -> dict:
    """Vorschau (Teile je Quellzahlung, Buchungszeile, Hindernisse, Warnungen, Empfaenger, Schalterstand, ``vorschau_hash``); schreibt nichts,
    keine Sperre, prueft KEINEN Schalter (zeigt ihn nur an). Hindernisse werden gemeldet, nicht geworfen."""
    return plane_auszahlung(
        _lade_personenkonto_lesend(personenkonto), betrag, datum, kontoumsatz=_lade_kontoumsatz_lesend(kontoumsatz), bank_sachkonto=bank_sachkonto,
        ohne_kontoumsatz_grund=ohne_kontoumsatz_grund, zahlung_ids=zahlung_ids,
        abweichender_empfaenger_begruendung=abweichender_empfaenger_begruendung, trotz_offener_posten=trotz_offener_posten,
    ).als_dict()


def _pruefe_hindernisse(plan: AuszahlungsPlan) -> None:
    """Wirft bei Hindernissen: ``GuthabenAuszahlungKonflikt`` (409), wenn eines ein Konflikt-Code ist, sonst ``GuthabenAuszahlungFehler`` (400)."""
    if not plan.hindernisse:
        return
    konflikt = next((h for h in plan.hindernisse if h['code'] in KONFLIKT_CODES), None)
    erstes = konflikt or plan.hindernisse[0]
    meldung = '\n'.join(h['meldung'] for h in plan.hindernisse)
    klasse = GuthabenAuszahlungKonflikt if konflikt else GuthabenAuszahlungFehler
    raise klasse(meldung, erstes['code'], plan.hindernisse)


def _pruefe_vorschau_hash(erwartet, aktuell: str) -> None:
    erwartet = ks._text(erwartet) if erwartet is not None else ''
    if not erwartet:
        raise GuthabenAuszahlungFehler('vorschau_hash erforderlich (zuerst die Vorschau abrufen).', 'vorschau_hash_fehlt')
    if erwartet != aktuell:
        raise GuthabenAuszahlungKonflikt('Die Vorschau ist veraltet (Daten haben sich geändert) — bitte die Vorschau neu abrufen.', 'veraltet')


def _constraint_name(exc: IntegrityError) -> str:
    """Name des verletzten DB-Constraints (psycopg: ``exc.__cause__.diag.constraint_name``); '' wenn der Treiber ihn nicht liefert."""
    diag = getattr(exc.__cause__, 'diag', None)
    return getattr(diag, 'constraint_name', None) or ''


def _konflikt_aus_integrity(exc: IntegrityError) -> GuthabenAuszahlungKonflikt:
    """Uebersetzt eine ``IntegrityError`` beim Anlegen des Kopfs anhand des Constraint-Namens: gleichzeitig verbuchter Kontoumsatz -> 'ku_verbucht',
    doppelter Idempotenzschluessel -> 'idempotenz_konflikt', jeder andere Constraint -> 'integritaetskonflikt' (mit dem Namen in der Meldung)."""
    name = _constraint_name(exc)
    if name == _CONSTRAINT_KU_AKTIV:
        return GuthabenAuszahlungKonflikt('Dieser Kontoumsatz ist bereits verbucht.', 'ku_verbucht')
    if _CONSTRAINT_IDEMPOTENZ in name:
        return GuthabenAuszahlungKonflikt('Dieser Idempotenzschlüssel wurde gleichzeitig für eine andere Auszahlung verwendet.', 'idempotenz_konflikt')
    return GuthabenAuszahlungKonflikt(
        f'Die Auszahlung verletzt eine Datenbankregel{f" ({name})" if name else ""} und wurde nicht gebucht.', 'integritaetskonflikt',
    )


def _buche(plan: AuszahlungsPlan, user, idempotenz_schluessel, abweichend: str):
    """Schreibt Buchung, Kopf, Teile, Cache der Quellzahlungen und setzt den Kontoumsatz auf verbucht (der Plan ist geprueft und gesperrt)."""
    from apps.buchhaltung.models import Buchung, MietGuthabenAuszahlung, MietGuthabenAuszahlungTeil
    from apps.buchhaltung.services.zahlungsbeleg_service import naechste_zahlungsbelegnr

    pk, mv, ku = plan.personenkonto, plan.mietvertrag, plan.kontoumsatz
    belegnr = naechste_zahlungsbelegnr(pk.objekt, plan.datum.year)
    buchung = Buchung.objects.create(
        objekt=pk.objekt, buchungsart=zs._buchungsart(BA_AUSZAHLUNG), betrag=plan.betrag, soll_konto=None, haben_konto=plan.bank, personenkonto=pk,
        belegnr=belegnr, buchungsdatum=plan.datum, belegdatum=plan.datum, buchungstext=f'Guthaben-Auszahlung {_vertragstext(mv)}',
        verwendungszweck=(ku.verwendungszweck if ku is not None else ''), wirtschaftsjahr=plan.wj, wirtschaftsjahr_nr=plan.wj.jahr,
        status='festgeschrieben', erstellt_von=user, steuer_kz='', ust_satz=None,
    )
    try:
        with transaction.atomic():
            auszahlung = MietGuthabenAuszahlung.objects.create(
                objekt=pk.objekt, personenkonto=pk, mietvertrag=mv, betrag=plan.betrag, datum=plan.datum, kontoumsatz=ku,
                ohne_kontoumsatz_grund=plan.ohne_grund, empfaenger_iban=plan.empfaenger_iban, empfaenger_name=plan.empfaenger_name,
                verwendungszweck=plan.verwendungszweck, abweichender_empfaenger_begruendung=abweichend,
                trotz_offener_posten=plan.trotz_offener_posten, buchung=buchung, idempotenz_schluessel=idempotenz_schluessel, erstellt_von=user,
            )
    except IntegrityError as exc:
        raise _konflikt_aus_integrity(exc) from exc
    for zahlung, _guthaben, teil in plan.teile:
        MietGuthabenAuszahlungTeil.objects.create(auszahlung=auszahlung, zahlung=zahlung, betrag=teil)
        zahlung.betrag_ausgezahlt += teil
        zahlung.save(update_fields=['betrag_ausgezahlt'])
    if ku is not None:
        ks._setze_kontoumsatz_verbucht(ku, buchung, user)
    return auszahlung


@transaction.atomic
def erfasse_auszahlung(personenkonto, betrag, datum, user, *, kontoumsatz=None, bank_sachkonto=None, ohne_kontoumsatz_grund: str = '', zahlung_ids=None,
                       abweichender_empfaenger_begruendung: str = '', trotz_offener_posten: bool = False, vorschau_hash: Optional[str] = None,
                       idempotenz_schluessel=None):
    """Bucht die Guthaben-Auszahlung: Soll Personenkonto / Haben Bank (BA 019, festgeschrieben, ohne Steuerschluessel, ohne ``miet_zahlung``), legt Kopf und
    Teile an, erhoeht ``MietZahlung.betrag_ausgezahlt`` je Quelle und setzt den Kontoumsatz auf verbucht.

    Reihenfolge: Schalter + harte Code-Konstante (``GuthabenAuszahlungGesperrt``, 409) -> ``vorschau_hash`` Pflicht (400) -> Sperren (Objekt, Personenkonto,
    Kontoumsatz, Quellzahlungen nach ID) -> Idempotenz (gleicher Schluessel: dieselbe Auszahlung, Attribut ``idempotent_wiederholt``) -> Plan -> Hindernisse
    (``GuthabenAuszahlungFehler`` 400, bzw. ``GuthabenAuszahlungKonflikt`` 409 bei 'ku_verbucht'/'ust_schalter_aus') -> Hash (veraltet: 409 'veraltet') -> Schreiben.
    Alle Hindernisse stehen VOR dem ersten Schreiben; jeder Fehler rollt alles zurueck. Rueckgabe: die ``MietGuthabenAuszahlung``.
    """
    from apps.buchhaltung.models import MietGuthabenAuszahlung

    pruefe_freigabe()
    if user is None:
        raise GuthabenAuszahlungFehler('Für die Auszahlung ist ein Benutzer erforderlich.', 'benutzer_fehlt')
    if not ks._text(vorschau_hash or ''):
        raise GuthabenAuszahlungFehler('vorschau_hash erforderlich (zuerst die Vorschau abrufen).', 'vorschau_hash_fehlt')
    schluessel = zs._uuid(idempotenz_schluessel, 'idempotenz_schluessel')
    zs._sperre_objekt_vor_personenkonto(personenkonto.pk)
    pk = zs._sperre_personenkonto(personenkonto.pk)
    if schluessel is not None:
        vorhanden = MietGuthabenAuszahlung.objects.filter(idempotenz_schluessel=schluessel).first()
        if vorhanden is not None:
            if vorhanden.personenkonto_id != pk.pk:
                raise GuthabenAuszahlungFehler('Der Idempotenzschlüssel gehört zu einer Auszahlung eines anderen Mieterkontos.', 'idempotenz_fremd')
            vorhanden.idempotent_wiederholt = True
            return vorhanden
    ku = ks._sperre_kontoumsatz(kontoumsatz.pk) if kontoumsatz is not None else None
    plan = plane_auszahlung(
        pk, betrag, datum, kontoumsatz=ku, bank_sachkonto=bank_sachkonto, ohne_kontoumsatz_grund=ohne_kontoumsatz_grund, zahlung_ids=zahlung_ids,
        abweichender_empfaenger_begruendung=abweichender_empfaenger_begruendung, trotz_offener_posten=trotz_offener_posten, sperren=True,
    )
    _pruefe_hindernisse(plan)
    _pruefe_vorschau_hash(vorschau_hash, plan.hash())
    auszahlung = _buche(plan, user, schluessel, plan.abweichend_begruendung)
    auszahlung.idempotent_wiederholt = False
    return auszahlung


# ---------------------------------------------------------------------------
# Storno
# ---------------------------------------------------------------------------

def _pruefe_ruecklauf(a, ruecklauf) -> None:
    """Ruecklauf-Eingang (unter Sperre): offen, nicht anderweitig verbucht, Eingang ueber genau den Auszahlungsbetrag, gleiches Objekt, nicht der Ausgang."""
    from apps.buchhaltung.models import MietGuthabenAuszahlung, MietKautionBewegung, MietZahlung, UStFinanzamtZahlung

    if ruecklauf.pk == a.kontoumsatz_id:
        raise GuthabenAuszahlungFehler('Der Rücklauf-Kontoumsatz darf nicht der Ausgang der Auszahlung selbst sein.', 'ruecklauf_ungueltig')
    if (
        ruecklauf.status == 'verbucht'
        or MietZahlung.objects.filter(kontoumsatz=ruecklauf).exists()
        or UStFinanzamtZahlung.objects.filter(kontoumsatz=ruecklauf, status='aktiv').exists()
        or MietKautionBewegung.objects.filter(kontoumsatz=ruecklauf, storniert_am__isnull=True).exists()
        or MietGuthabenAuszahlung.objects.filter(kontoumsatz=ruecklauf, status='aktiv').exists()
        or MietGuthabenAuszahlung.objects.filter(ruecklauf_kontoumsatz=ruecklauf).exists()
    ):
        raise GuthabenAuszahlungKonflikt('Der Rücklauf-Kontoumsatz ist bereits verbucht.', 'ku_verbucht')
    if ruecklauf.status not in KONTOUMSATZ_OFFEN:
        raise GuthabenAuszahlungFehler(f'Der Rücklauf-Kontoumsatz hat den Status „{ruecklauf.get_status_display()}“ und kann nicht gebucht werden.', 'ku_nicht_offen')
    if ruecklauf.objekt_id != a.objekt_id:
        raise GuthabenAuszahlungFehler('Der Rücklauf-Kontoumsatz gehört nicht zum Objekt der Auszahlung.', 'ku_fremdes_objekt')
    if ruecklauf.betrag != a.betrag:
        raise GuthabenAuszahlungFehler(
            f'Der Rücklauf muss ein Eingang über genau {_euro(a.betrag)} sein (Kontoumsatz: {_euro(ruecklauf.betrag)}).', 'ruecklauf_betrag_abweichend',
        )
    if ruecklauf.buchungsdatum < a.datum:
        raise GuthabenAuszahlungFehler('Der Rücklauf darf nicht vor dem Auszahlungsdatum liegen.', 'ruecklauf_datum')


def _pruefe_ruecklauf_bank(a, ruecklauf, wj) -> None:
    """W1: Die Gegenbuchung bucht auf das Bankkonto der urspruenglichen Auszahlung. Der Ruecklauf-Eingang muss deshalb auf demselben Konto liegen
    (``_ermittle_bank_sachkonto`` des Eingangs == Konto der Auszahlungsbuchung), sonst ``ruecklauf_bank_abweichend`` (400); ein Eingang auf einem
    Kautionskonto ist 'bank_kautionskonto'. Kein Schreiben."""
    from apps.buchhaltung.services.ebanking_buchungs_service import _ermittle_bank_sachkonto

    if _ist_kautionskonto_umsatz(a.objekt_id, ruecklauf, wj):
        raise GuthabenAuszahlungFehler('Der Rücklauf-Kontoumsatz liegt auf einem Kautionskonto und kann nicht gegen eine Guthaben-Auszahlung gebucht werden.', 'bank_kautionskonto')
    original_nr = a.buchung.haben_konto.kontonummer
    bank = _ermittle_bank_sachkonto(ruecklauf)
    if bank is None or bank.kontonummer != original_nr:
        gefunden = bank.kontonummer if bank is not None else 'keines'
        raise GuthabenAuszahlungFehler(
            f'Der Rücklauf-Eingang liegt auf einem anderen Bankkonto ({gefunden}) als die Auszahlung ({original_nr}); die Gegenbuchung würde auf das falsche Konto gehen.',
            'ruecklauf_bank_abweichend',
        )


def _ruecklauf_warnungen(a, ruecklauf) -> list:
    """Hinweis (kein Hindernis), wenn die Absender-IBAN des Ruecklauf-Eingangs nicht zur Empfaenger-IBAN der Auszahlung passt."""
    from apps.buchhaltung.services import miet_erkennungs_service as erk

    if ruecklauf is None:
        return []
    erwartet, tatsaechlich = erk.normalisiere_iban(a.empfaenger_iban), erk.normalisiere_iban(ruecklauf.auftraggeber_iban)
    if erwartet and tatsaechlich and erwartet != tatsaechlich:
        return [_warnung(
            'ruecklauf_iban_abweichend',
            f'Die IBAN des Rücklaufs ({erk.maskiere_iban(ruecklauf.auftraggeber_iban)}) passt nicht zur Empfänger-IBAN der Auszahlung ({erk.maskiere_iban(a.empfaenger_iban)}); '
            'bitte prüfen, ob es sich wirklich um den Rücklauf dieser Überweisung handelt.',
        )]
    return []


def _sperre_fuer_storno(auszahlung, ruecklauf):
    """Sperrt in der Reihenfolge Objekt -> Personenkonto -> Kontoumsatz/Kontoumsaetze (nach ID) -> Auszahlung -> Quellzahlungen (nach ID);
    liefert (Auszahlung, Kontoumsatz oder None, Ruecklauf oder None, Quellzahlungen)."""
    from apps.buchhaltung.models import MietGuthabenAuszahlung, MietZahlung

    pk_id, ku_id = MietGuthabenAuszahlung.objects.values_list('personenkonto_id', 'kontoumsatz_id').get(pk=auszahlung.pk)
    zs._sperre_objekt_vor_personenkonto(pk_id)
    zs._sperre_personenkonto(pk_id)
    ids = sorted({i for i in (ku_id, ruecklauf.pk if ruecklauf is not None else None) if i is not None}, key=str)
    gesperrt = {i: ks._sperre_kontoumsatz(i) for i in ids}
    a = MietGuthabenAuszahlung.objects.select_for_update(of=('self',)).select_related('objekt', 'mietvertrag__mieter', 'buchung__haben_konto').get(pk=auszahlung.pk)
    zahlungen = list(
        MietZahlung.objects.select_for_update(of=('self',)).filter(auszahlungsteile__auszahlung=a).order_by('id')
    )
    return a, gesperrt.get(ku_id), (gesperrt.get(ruecklauf.pk) if ruecklauf is not None else None), zahlungen


@transaction.atomic
def storniere_auszahlung(auszahlung, user, grund: str, ruecklauf_kontoumsatz=None):
    """Storniert eine aktive Guthaben-Auszahlung: Gegenbuchung (BA 098, Soll Bank / Haben Personenkonto, ``storno_von`` = Original), Teile zurueck
    (``betrag_ausgezahlt`` -= Teil), Status 'storniert'.

    Nur wenn ALLE Quellzahlungen noch aktiv sind (nach einer Ruecklastschrift o. ae. ``GuthabenAuszahlungKonflikt`` 'quelle_nicht_aktiv', 409). Datum der Gegenbuchung:
    max(Original, heute) im offenen Wirtschaftsjahr, bzw. das Datum des Ruecklauf-Kontoumsatzes (Eingang ueber genau den Betrag, offen): dann bleibt der
    urspruengliche Ausgang verbucht und der Ruecklauf wird mit der Gegenbuchung verbucht (Fehlbuchung dagegen: ohne Ruecklauf faellt der Ausgangs-Kontoumsatz
    auf offen zurueck). Der Ruecklauf muss auf demselben Bankkonto liegen wie die Auszahlung (sonst 400 'ruecklauf_bank_abweichend'); passt seine IBAN nicht zur
    Empfaenger-IBAN, steht ein Hinweis in ``a.storno_warnungen`` (kein Hindernis). ``grund`` mindestens 10 Zeichen. Schalter und harte Code-Konstante
    wie beim Erfassen. Rueckgabe: die Auszahlung.
    """
    pruefe_freigabe()
    if user is None:
        raise GuthabenAuszahlungFehler('Zum Stornieren ist ein Benutzer erforderlich.', 'benutzer_fehlt')
    grund = _pflicht_grund(grund, 'das Storno', 'grund_fehlt')
    a, ku, ruecklauf, zahlungen = _sperre_fuer_storno(auszahlung, ruecklauf_kontoumsatz)
    if a.status != 'aktiv':
        raise GuthabenAuszahlungKonflikt('Die Guthaben-Auszahlung ist bereits storniert.', 'bereits_storniert')
    if any(z.status != 'aktiv' for z in zahlungen):
        raise GuthabenAuszahlungKonflikt(
            'Eine Quellzahlung der Auszahlung ist nicht mehr aktiv (storniert oder zurückgegeben, z. B. Rücklastschrift): die Auszahlung kann nicht mehr storniert werden.',
            'quelle_nicht_aktiv',
        )
    if ruecklauf is not None:
        _pruefe_ruecklauf(a, ruecklauf)
    datum = ruecklauf.buchungsdatum if ruecklauf is not None else max(a.datum, _heute())
    try:
        wj = zs._offenes_wj(a.objekt, datum, 'das Storno vom')
    except ValidationError as exc:
        raise GuthabenAuszahlungFehler(exc.messages[0], 'wj_fehlt_oder_geschlossen') from exc
    original = a.buchung
    if ruecklauf is not None:
        _pruefe_ruecklauf_bank(a, ruecklauf, wj)
    try:
        bank = zs._konto_strikt(wj, original.haben_konto.kontonummer, original.haben_konto.kontoname or 'Bank')
    except ValidationError as exc:
        raise GuthabenAuszahlungFehler(exc.messages[0], 'konto_fehlt') from exc

    from apps.buchhaltung.models import Buchung

    gegen = Buchung.objects.create(
        objekt=a.objekt, buchungsart=zs._buchungsart(BA_STORNO), betrag=original.betrag, soll_konto=bank, haben_konto=None, personenkonto=original.personenkonto,
        belegnr=original.belegnr, buchungsdatum=datum, belegdatum=datum, buchungstext=f'Storno: {original.buchungstext}',
        verwendungszweck=(ruecklauf.verwendungszweck if ruecklauf is not None else ''), wirtschaftsjahr=wj, wirtschaftsjahr_nr=wj.jahr,
        status='festgeschrieben', erstellt_von=user, storno_von=original, steuer_kz='', ust_satz=None,
    )
    je_zahlung = {z.pk: z for z in zahlungen}
    for teil in a.teile.all():
        z = je_zahlung[teil.zahlung_id]
        z.betrag_ausgezahlt -= teil.betrag
        z.save(update_fields=['betrag_ausgezahlt'])
    a.status = 'storniert'
    a.storniert_am = timezone.now()
    a.storniert_von = user
    a.storno_grund = grund
    a.storno_buchung = gegen
    a.ruecklauf_kontoumsatz = ruecklauf
    a.save(update_fields=['status', 'storniert_am', 'storniert_von', 'storno_grund', 'storno_buchung', 'ruecklauf_kontoumsatz'])
    if ruecklauf is not None:
        ks._setze_kontoumsatz_verbucht(ruecklauf, gegen, user)
    elif ku is not None and ku.status == 'verbucht' and ku.buchung_id == a.buchung_id:
        ku.status = zs._offener_status(ku)
        ku.buchung = None
        ku.verbucht_am = None
        ku.verbucht_von = None
        ku.save(update_fields=['status', 'buchung', 'verbucht_am', 'verbucht_von'])
    a.storno_warnungen = _ruecklauf_warnungen(a, ruecklauf)
    return a


# ---------------------------------------------------------------------------
# Lesen
# ---------------------------------------------------------------------------

def auszahlungen(personenkonto=None, objekt=None):
    """Queryset der Auszahlungen (neueste zuerst) mit den noetigen Relationen; optional je Personenkonto und/oder Objekt."""
    from apps.buchhaltung.models import MietGuthabenAuszahlung

    qs = MietGuthabenAuszahlung.objects.select_related(
        'objekt', 'personenkonto', 'mietvertrag__mieter', 'buchung', 'storno_buchung', 'erstellt_von', 'storniert_von',
    ).prefetch_related('teile__zahlung__buchung')
    if personenkonto is not None:
        qs = qs.filter(personenkonto=personenkonto)
    if objekt is not None:
        qs = qs.filter(objekt=objekt)
    return qs


def buchung_gehoert_zu_auszahlung(buchung_id) -> bool:
    """True, wenn die Buchung die Auszahlungsbuchung oder die Storno-Gegenbuchung einer Guthaben-Auszahlung ist (Riegel fuer generischen Storno und
    E-Banking-Storno; auch bei stornierter Auszahlung und Ruecklauf-Variante)."""
    from apps.buchhaltung.models import MietGuthabenAuszahlung

    if buchung_id is None:
        return False
    return MietGuthabenAuszahlung.objects.filter(Q(buchung_id=buchung_id) | Q(storno_buchung_id=buchung_id)).exists()


def ausgang_betrifft_mieterguthaben(ku) -> bool:
    """True, wenn ein Bank-Ausgang (``ku.betrag < 0``) an die IBAN eines Mieters des Objekts geht, dessen Vertrag auszahlbares Guthaben hat
    (aktive Zahlung mit Guthaben > 0, nie Kaution). Verwendung: eine gelernte E-Banking-Regel wird bei einem solchen Ausgang verworfen (der Umsatz
    bleibt offen und wird als Guthaben-Auszahlung gebucht, nicht auf ein Erloes-/Aufwandskonto); Muster ``miet_kaution_service.ausgang_betrifft_mietkaution``."""
    from apps.buchhaltung.models import MietZahlung
    from apps.buchhaltung.services.miet_erkennungs_service import mietvertrag_ids_zur_iban

    if ku.betrag is None or ku.betrag >= 0 or not ku.objekt_id:
        return False
    vertraege = mietvertrag_ids_zur_iban(ku)
    if not vertraege:
        return False
    return MietZahlung.objects.filter(
        mietvertrag_id__in=vertraege, objekt_id=ku.objekt_id, status='aktiv', betrag__gt=F('betrag_zugeordnet') + F('betrag_ausgezahlt'),
    ).exclude(quelle='kaution').exists()


def kandidaten_zum_kontoumsatz(kontoumsatz) -> list:
    """Mieterkonten des Objekts, deren Mieter die Gegen-IBAN des (ausgehenden) Kontoumsatzes gehoert und deren auszahlbares Guthaben zum Umsatzdatum
    mindestens |Betrag| betraegt (nur lesend). Leer bei Eingang, fehlendem Objekt oder ohne IBAN-Treffer."""
    from apps.buchhaltung.services import miet_erkennungs_service as erk
    from apps.konten.models import Personenkonto

    ku = _lade_kontoumsatz_lesend(kontoumsatz)
    if ku.betrag >= 0 or ku.objekt_id is None:
        return []
    ergebnis = []
    konten = Personenkonto.objects.filter(
        objekt_id=ku.objekt_id, mietvertrag_id__in=erk.mietvertrag_ids_zur_iban(ku),
    ).select_related('mietvertrag__mieter').order_by('mietvertrag__vertragsnummer', 'id')
    for pk in konten:
        guthaben = sum((q.guthaben for q in auszahlbare_zahlungen(pk, ku.buchungsdatum)), _NULL)
        if guthaben >= -ku.betrag:
            ergebnis.append({
                'personenkonto_id': pk.pk, 'kontonummer': pk.kontonummer, 'mietvertrag_id': pk.mietvertrag_id,
                'vertragsnummer': pk.mietvertrag.vertragsnummer, 'mieter_name': pk.mietvertrag.mieter.name, 'guthaben': guthaben,
            })
    return ergebnis


# ---------------------------------------------------------------------------
# Abstimmung A-GA1 (nur Hinweise, rein lesend)
# ---------------------------------------------------------------------------

STATUS_OK, STATUS_HINWEIS = 'ok', 'hinweis'


def _abst_eintrag(kennung: str, titel: str, ok: bool, text: str, betrag) -> dict:
    return {'kennung': kennung, 'titel': titel, 'status': STATUS_OK if ok else STATUS_HINWEIS, 'text': text, 'betrag': betrag}


def _abst_cache_gegen_teile(objekt) -> dict:
    """A-GA1a: Summe ``MietZahlung.betrag_ausgezahlt`` gegen Summe der Teile AKTIVER Auszahlungen (Gesamtsumme und Zahl der Zahlungen mit Abweichung)."""
    from apps.buchhaltung.models import MietGuthabenAuszahlungTeil, MietZahlung

    cache = {z: b for z, b in MietZahlung.objects.filter(objekt=objekt).values_list('pk', 'betrag_ausgezahlt')}
    teile = {
        z: b for z, b in MietGuthabenAuszahlungTeil.objects.filter(auszahlung__objekt=objekt, auszahlung__status='aktiv')
        .values('zahlung_id').annotate(s=Sum('betrag')).values_list('zahlung_id', 's')
    }
    abweichend = sum(1 for z in set(cache) | set(teile) if cache.get(z, _NULL) != teile.get(z, _NULL))
    return {'cache': sum(cache.values(), _NULL), 'teile': sum(teile.values(), _NULL), 'abweichende_zahlungen': abweichend}


def _abst_hauptbuch_gegen_auszahlungen(objekt) -> dict:
    """A-GA1b: Summe Hauptbuch BA 019 abzueglich ihrer Storno-Gegenbuchungen gegen die Summe der aktiven Auszahlungen."""
    from apps.buchhaltung.models import Buchung, MietGuthabenAuszahlung

    ausgezahlt = Buchung.objects.filter(objekt=objekt, buchungsart__nr=BA_AUSZAHLUNG).exclude(status='entwurf')
    gebucht = ausgezahlt.aggregate(s=Sum('betrag'))['s'] or _NULL
    gegen = Buchung.objects.filter(objekt=objekt, storno_von__in=ausgezahlt).aggregate(s=Sum('betrag'))['s'] or _NULL
    aktiv = MietGuthabenAuszahlung.objects.filter(objekt=objekt, status='aktiv').aggregate(s=Sum('betrag'))['s'] or _NULL
    return {'hauptbuch': gebucht - gegen, 'auszahlungen': aktiv}


def abstimmung_guthaben_auszahlungen(objekt) -> list:
    """Abstimmung A-GA1 der Guthaben-Auszahlungen eines Objekts - NUR HINWEISE (schreibt nichts, sperrt nichts); Eintraege wie ``bk_abstimmung``:
    ``{'kennung', 'titel', 'status' ('ok'|'hinweis'), 'text', 'betrag' (Abweichung)}``.

    * **A-GA1a** Summe ``MietZahlung.betrag_ausgezahlt`` (Cache) = Summe der Teile aktiver Auszahlungen.
    * **A-GA1b** Summe Hauptbuch BA 019 'GH-AUS' abzueglich der Storno-Gegenbuchungen = Summe der aktiven Auszahlungen.
    """
    a = _abst_cache_gegen_teile(objekt)
    b = _abst_hauptbuch_gegen_auszahlungen(objekt)
    diff_a, diff_b = a['cache'] - a['teile'], b['hauptbuch'] - b['auszahlungen']
    return [
        _abst_eintrag(
            'A-GA1a', 'Ausgezahlt je Zahlung gegen Auszahlungsteile', diff_a == 0 and a['abweichende_zahlungen'] == 0,
            f'Summe der ausgezahlten Beträge an den Zahlungen: {_euro(a["cache"])}; Summe der Teile aktiver Auszahlungen: {_euro(a["teile"])}'
            + (f'; {a["abweichende_zahlungen"]} Zahlung(en) mit Abweichung.' if a['abweichende_zahlungen'] else '.'), diff_a,
        ),
        _abst_eintrag(
            'A-GA1b', 'Hauptbuch BA 019 gegen aktive Auszahlungen', diff_b == 0,
            f'Hauptbuch (BA 019 abzüglich Storno-Gegenbuchungen): {_euro(b["hauptbuch"])}; Summe der aktiven Auszahlungen: {_euro(b["auszahlungen"])}.', diff_b,
        ),
    ]
