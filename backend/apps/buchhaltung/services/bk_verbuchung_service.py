"""Betriebskostenabrechnung Mieter (Phase 6c): Verbuchung - Schalter, Stand der Versionskette, Plan, Verbuchen von Nachzahlung/Erstattung, VZ-Guards.

6c-1: Schalter, Versionskette, bisher Verbuchtes. 6c-2 (hier): ``plane_verbuchung`` (alle Hindernisse VOR dem ersten Schreiben), ``verbuche_abrechnung``
(EINE atomare Transaktion: Sollstellung ``typ='bk_abrechnung'`` bei Nachzahlung, Gutschrift ``MietZahlung quelle='bk_erstattung'`` bei Erstattung, danach der
Statuswechsel auf 'verbucht'), ``verbuchungsvorschau`` (nur lesend) und die Vorauszahlungs-Guards ``pruefe_vz_storno_erlaubt``/``pruefe_vz_anlage_erlaubt``.
6c-3 (hier): ``verbuche_abrechnung`` einer Korrekturversion (Differenz, V1 -> 'ersetzt') und ``storniere_abrechnung`` (ganze Kette).

Sperrreihenfolge von ``verbuche_abrechnung``: Objekt (no_key) -> MietBKAbrechnung -> Vorversion -> Personenkonten (nach ID); NIE der Mietvertrag. Gleiche
Richtung wie ``erfasse_miet_zahlung`` (Objekt -> Personenkonto -> Sollstellungen) und die Kaution (Objekt -> Kaution -> Personenkonto).

* Schalter ``MIET_BK_ABRECHNUNG_AKTIV`` / ``MIET_BK_ABRECHNUNG_UST_AKTIV`` (config/settings.py, Default AUS) lesen ``bk_aktiv()``/``bk_ust_aktiv()``;
  ``pruefe_bk_aktiv()``/``pruefe_bk_ust_aktiv()`` werfen ``BKVerbuchungGesperrt`` (REST 409, ``fehlercode`` 'schalter_aus'/'ust_schalter_aus').
  Berechnen, Vorschau, Pruefen und Korrekturentwurf haengen NICHT an den Schaltern.
* ``aktueller_stand(abrechnung)`` - die Versionskette (V1 ... Vn) ueber ``ersetzt``/``ersetzt_durch``, die aktive feste Version (verbucht/versendet),
  ein offener Nachfolger (Korrekturentwurf) und das kumuliert Verbuchte je Vertrag.
* ``vorher_je_vertrag(abrechnung)`` - Differenzverfahren: je Vertrag das Ergebnis (netto/USt) der Vorversion ``abrechnung.ersetzt`` (kumuliert, da jede Version
  nur die Differenz bucht); Version 1 hat nichts Vorheriges (leeres Dict).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.buchhaltung.models import MietBKAbrechnung, MietBKMieterabrechnung

from . import miet_sollstellung_service as ss_service
from .bk_abrechnung_service import BKAbrechnungKonflikt, BKVerbuchungGesperrt
from .bk_stammdaten_service import ERLOESKONTO_BK, _euro, _hindernis, _warnung, vermieter_steuerangaben_luecken

D0 = Decimal('0.00')
STATUS_FEST_AKTIV = ('verbucht', 'versendet')              # eine gueltige, nicht ersetzte/stornierte Version
STATUS_OFFEN = ('entwurf', 'berechnet', 'geprueft')

MELDUNG_SCHALTER_AUS = (
    'Die Verbuchung der Betriebskostenabrechnung ist auf diesem System nicht freigeschaltet '
    '(Einstellung MIET_BK_ABRECHNUNG_AKTIV ist aus). Berechnen, Vorschau und Prüfen sind weiterhin möglich.'
)
MELDUNG_FOLGESTELLEN_6C4 = (
    'Verbuchung ist bis zur ausdrücklichen Freigabe (Test/Prod, offene Steuerberater-/Anwaltsfragen) technisch gesperrt.'
)
MELDUNG_UST_SCHALTER_AUS = (
    'Die Verbuchung steuerpflichtiger Betriebskostenabrechnungen (Umsatzsteuer-Option) ist auf diesem System nicht freigeschaltet '
    '(Einstellung MIET_BK_ABRECHNUNG_UST_AKTIV ist aus). Berechnen, Vorschau und Prüfen sind weiterhin möglich.'
)


# ---------------------------------------------------------------------------
# Schalter
# ---------------------------------------------------------------------------

# Harte technische Sperre (unabhaengig von der Umgebung): die Folgestellen der Verbuchung (Voranmeldungszeilen, J2, Kontoauszug/OP-Liste, Vertragssperre;
# Stufe 6c-4) sind gebaut, die Verbuchung bleibt aber bis zur ausdruecklichen Freigabe (Test/Prod, offene Steuerberater-/Anwaltsfragen) gesperrt: KEIN System
# bucht - auch nicht mit MIET_BK_ABRECHNUNG_AKTIV=True. Nur die Freigabe-Entscheidung setzt diese Konstante auf True.
_FOLGESTELLEN_6C4_FERTIG = False

def bk_aktiv() -> bool:
    """True, wenn Verbuchen/Stornieren der BK-Abrechnung freigeschaltet ist (``MIET_BK_ABRECHNUNG_AKTIV``, Default AUS)."""
    return bool(getattr(settings, 'MIET_BK_ABRECHNUNG_AKTIV', False))


def bk_ust_aktiv() -> bool:
    """True, wenn steuerpflichtige Mieterabrechnungen verbucht werden duerfen (``MIET_BK_ABRECHNUNG_UST_AKTIV``, Default AUS)."""
    return bool(getattr(settings, 'MIET_BK_ABRECHNUNG_UST_AKTIV', False))


def schalterstand() -> dict:
    """Beide Schalter fuer Anzeige (z. B. Verbuchungsvorschau)."""
    return {'aktiv': bk_aktiv(), 'ust_aktiv': bk_ust_aktiv()}


def freigabegrund(ust_noetig: bool = False) -> Optional[str]:
    """Warum das Verbuchen auf diesem System gesperrt ist (Text), oder None, wenn es frei ist. Reihenfolge: Schalter AKTIV, Folgestellen 6c-4
    (``_FOLGESTELLEN_6C4_FERTIG``), bei steuerpflichtigen Mieterabrechnungen (``ust_noetig``) der USt-Schalter."""
    if not bk_aktiv():
        return MELDUNG_SCHALTER_AUS
    if not _FOLGESTELLEN_6C4_FERTIG:
        return MELDUNG_FOLGESTELLEN_6C4
    if ust_noetig and not bk_ust_aktiv():
        return MELDUNG_UST_SCHALTER_AUS
    return None


def pruefe_bk_aktiv() -> None:
    """``BKVerbuchungGesperrt('schalter_aus')``, wenn die BK-Verbuchung auf diesem System nicht freigeschaltet ist: Schalter ``MIET_BK_ABRECHNUNG_AKTIV`` aus
    ODER die Folgestellen der Stufe 6c-4 fehlen (Code-Konstante ``_FOLGESTELLEN_6C4_FERTIG``, unabhaengig von der Umgebung)."""
    if not bk_aktiv():
        raise BKVerbuchungGesperrt(MELDUNG_SCHALTER_AUS, 'schalter_aus')
    if not _FOLGESTELLEN_6C4_FERTIG:
        raise BKVerbuchungGesperrt(MELDUNG_FOLGESTELLEN_6C4, 'schalter_aus')


def pruefe_bk_ust_aktiv() -> None:
    """``BKVerbuchungGesperrt('ust_schalter_aus')``, wenn steuerpflichtige BK-Abrechnungen auf diesem System nicht freigeschaltet sind."""
    if not bk_ust_aktiv():
        raise BKVerbuchungGesperrt(MELDUNG_UST_SCHALTER_AUS, 'ust_schalter_aus')


# ---------------------------------------------------------------------------
# Versionskette und bisher Verbuchtes
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Verbucht:
    """Kumuliert Verbuchtes eines Vertrags (Ergebnis der letzten verbuchten Version) samt Steuer-Snapshot (fuer die Korrektur-Hindernisse)."""
    netto: Decimal = D0
    ust: Decimal = D0
    umsatzsteuer_option: bool = False
    ust_satz: Decimal = D0
    buchungsmethode: str = ''

    @property
    def brutto(self) -> Decimal:
        return self.netto + self.ust


@dataclass(frozen=True)
class BKStand:
    """Stand der Versionskette einer BK-Abrechnung.

    * ``kette``: alle Versionen von V1 bis zur neuesten (aufsteigend nach Version), unabhaengig vom Status.
    * ``aktiv``: die gueltige feste Version (verbucht/versendet) oder None (nichts verbucht, oder alles storniert).
    * ``offener_nachfolger``: die offene Version (entwurf/berechnet/geprueft) NACH der aktiven, also ein Korrekturentwurf; None, wenn es keine gibt
      (auch fuer eine erste Version ohne Vorgaenger).
    * ``je_vertrag``: ``{mietvertrag_id: Verbucht}`` - das mit der aktiven Version insgesamt Verbuchte (leer ohne aktive Version).
    """
    aktiv: Optional[MietBKAbrechnung]
    kette: tuple = ()
    offener_nachfolger: Optional[MietBKAbrechnung] = None
    je_vertrag: dict = field(default_factory=dict)


def _kette(abrechnung: MietBKAbrechnung) -> list:
    """Alle Versionen der Kette, aufsteigend; Start ist die frisch gelesene ``abrechnung``. Schutz gegen Zyklen."""
    start = MietBKAbrechnung.objects.get(pk=abrechnung.pk)
    gesehen = {start.pk}
    rueckwaerts = []
    aktuell = start
    while aktuell.ersetzt_id is not None and aktuell.ersetzt_id not in gesehen:
        aktuell = MietBKAbrechnung.objects.get(pk=aktuell.ersetzt_id)
        gesehen.add(aktuell.pk)
        rueckwaerts.append(aktuell)
    vorwaerts = []
    aktuell = start
    while True:
        nachfolger = MietBKAbrechnung.objects.filter(ersetzt_id=aktuell.pk).first()
        if nachfolger is None or nachfolger.pk in gesehen:
            break
        gesehen.add(nachfolger.pk)
        vorwaerts.append(nachfolger)
        aktuell = nachfolger
    return list(reversed(rueckwaerts)) + [start] + vorwaerts


def _verbucht_je_vertrag(abrechnung_id) -> dict:
    zeilen = MietBKMieterabrechnung.objects.filter(abrechnung_id=abrechnung_id).values_list(
        'mietvertrag_id', 'ergebnis_netto', 'ergebnis_ust', 'umsatzsteuer_option', 'ust_satz', 'buchungsmethode',
    )
    return {vid: Verbucht(netto, ust, option, satz, methode) for vid, netto, ust, option, satz, methode in zeilen}


def aktueller_stand(abrechnung: MietBKAbrechnung) -> BKStand:
    """Stand der Versionskette, zu der ``abrechnung`` gehoert (egal welche Version uebergeben wird); nur lesend."""
    kette = _kette(abrechnung)
    aktiv = next((a for a in reversed(kette) if a.status in STATUS_FEST_AKTIV), None)
    offener = None
    if aktiv is not None:
        offener = next((a for a in kette if a.version > aktiv.version and a.status in STATUS_OFFEN), None)
    je_vertrag = _verbucht_je_vertrag(aktiv.pk) if aktiv is not None else {}
    return BKStand(aktiv=aktiv, kette=tuple(kette), offener_nachfolger=offener, je_vertrag=je_vertrag)


def vorher_je_vertrag(abrechnung: MietBKAbrechnung) -> dict:
    """``{mietvertrag_id: Verbucht}``: das bis zur Vorversion ``abrechnung.ersetzt`` insgesamt Verbuchte je Vertrag (Differenzverfahren).

    Jede Version bucht nur ``ergebnis - vorher``; das Ergebnis der Vorversion ist daher schon das kumulierte Verbuchte. Version 1 (``ersetzt`` leer):
    leeres Dict (vorher 0). Vertraege der Vorversion, die in der neuen Version fehlen, stehen trotzdem im Ergebnis (Hindernis ``bk_korrektur_vertrag_entfallen``).
    """
    if abrechnung.ersetzt_id is None:
        return {}
    return _verbucht_je_vertrag(abrechnung.ersetzt_id)


# ===========================================================================
# 6c-2: Verbuchen
# ===========================================================================

BA_NACHZAHLUNG = '017'
BA_ERSTATTUNG = '018'
KONTO_UST = ss_service.KONTO_UST
MIN_BEGRUENDUNG_FRIST = 10
FRIST_KNAPP_TAGE = 14
_BA_VZ = '016'
_CENT = Decimal('0.01')


class BKStatusKonflikt(BKAbrechnungKonflikt):
    """Die Abrechnung hat nicht den Status 'geprueft' (REST 409, ``fehlercode`` 'status')."""
    fehlercode = 'status'


class BKVorversionInaktiv(BKAbrechnungKonflikt):
    """Die Vorversion einer Korrektur ist nicht mehr verbucht/versendet (REST 409, ``fehlercode`` 'vorversion_inaktiv')."""
    fehlercode = 'vorversion_inaktiv'


class BKOffenerNachfolger(BKAbrechnungKonflikt):
    """Storno nicht moeglich: es gibt einen offenen Korrekturentwurf (REST 409, ``fehlercode`` 'offener_nachfolger')."""
    fehlercode = 'offener_nachfolger'


class BKStornoBlockiert(BKAbrechnungKonflikt):
    """Storno nicht moeglich: Nachzahlung bezahlt/gemahnt oder Gutschrift verrechnet (REST 409, ``fehlercode`` 'storno_blockiert', Liste ``hindernisse``)."""
    fehlercode = 'storno_blockiert'

    def __init__(self, hindernisse: list):
        self.hindernisse = hindernisse
        meldungen = '; '.join(h['meldung'] for h in hindernisse[:5])
        mehr = f' (und {len(hindernisse) - 5} weitere)' if len(hindernisse) > 5 else ''
        super().__init__(f'Die Abrechnung kann nicht storniert werden: {len(hindernisse)} Beleg(e) sind bereits bezahlt, gemahnt oder verrechnet. {meldungen}{mehr}')


# ---------------------------------------------------------------------------
# Plan (nur lesend)
# ---------------------------------------------------------------------------

@dataclass
class MieterPlan:
    """Was fuer eine Mieterabrechnung zu buchen ist: ``art`` 'nachzahlung' | 'erstattung' | 'keine' (Differenz 0); Betraege wie ``buchung_*`` (vorzeichenbehaftet)."""
    mieterabrechnung: MietBKMieterabrechnung
    personenkonto: Optional[object]
    art: str
    netto: Decimal
    ust: Decimal
    brutto: Decimal
    steuerpflichtig: bool
    satz: Decimal
    methode: str
    faellig_am: Optional[date]
    zeilen: list = field(default_factory=list)


@dataclass
class VerbuchungsPlan:
    """Ergebnis von ``plane_verbuchung``: Zeilen je Mieter plus Hindernisse (blockieren) und Warnungen/Infos; nichts geschrieben."""
    abrechnung: MietBKAbrechnung
    datum: Optional[date]
    wirtschaftsjahr: Optional[object] = None
    erloeskonto: Optional[object] = None
    ust_konto: Optional[object] = None
    mieter: list = field(default_factory=list)
    hindernisse: list = field(default_factory=list)
    warnungen: list = field(default_factory=list)

    @property
    def zu_buchen(self) -> list:
        return [m for m in self.mieter if m.art != 'keine']

    @property
    def hat_gutschrift(self) -> bool:
        return any(m.art == 'erstattung' for m in self.mieter)

    @property
    def hat_soll_nachzahlung(self) -> bool:
        return any(m.art == 'nachzahlung' and m.methode == 'soll' for m in self.mieter)

    @property
    def ok(self) -> bool:
        return not self.hindernisse


def _heute() -> date:
    return ss_service._heute()


def _art(brutto: Decimal) -> str:
    if brutto > 0:
        return 'nachzahlung'
    return 'erstattung' if brutto < 0 else 'keine'


def _konto_text(konto, nr: str, name: str) -> str:
    return f'{nr} {konto.kontoname if konto is not None else name}'


def _pk_text(pk) -> str:
    return f'Personenkonto {pk.kontonummer}' if pk is not None else 'Personenkonto (fehlt)'


def _zeilen(m: MieterPlan, datum: Optional[date], erloes, ust_konto) -> list:
    """Buchungszeilen einer Mieterabrechnung (Vorschau). ``buchung`` False = nur Nebenbuch (Ist-Methode, Erloes/USt erst bei Zahlung)."""
    if m.art == 'keine' or datum is None:
        return []
    kz, satz = ('ust_pflichtig', m.satz) if m.steuerpflichtig else ('ust_frei_4_12', None)
    pk, e_text, u_text = _pk_text(m.personenkonto), _konto_text(erloes, ERLOESKONTO_BK, 'Erlöse BK-Abrechnung'), _konto_text(ust_konto, KONTO_UST, 'Umsatzsteuer')

    def zeile(art, betrag, soll, haben, ba, buchung=True, hinweis=''):
        return {'art': art, 'betrag': betrag, 'soll': soll, 'haben': haben, 'steuer_kz': kz if buchung else '', 'ust_satz': satz if buchung else None,
                'ba': ba, 'buchungsdatum': datum, 'methode': m.methode, 'buchung': buchung, 'faellig_am': m.faellig_am, 'hinweis': hinweis}

    if m.art == 'nachzahlung':
        if m.methode != 'soll':
            return [zeile('nebenbuch', m.brutto, pk, '', BA_NACHZAHLUNG, buchung=False,
                          hinweis='Forderung im Nebenbuch; Erlös und Umsatzsteuer entstehen erst bei der Zahlung (Ist-Methode).')]
        zeilen = [zeile('erloes', m.netto, pk, e_text, BA_NACHZAHLUNG)]
        if m.steuerpflichtig and m.ust > 0:
            zeilen.append(zeile('ust', m.ust, pk, u_text, BA_NACHZAHLUNG))
        return zeilen
    zeilen = [zeile('erloes', -m.netto, e_text, pk, BA_ERSTATTUNG)]
    if m.steuerpflichtig and m.ust < 0:
        zeilen.append(zeile('ust', -m.ust, u_text, pk, BA_ERSTATTUNG))
    return zeilen


def _wirtschaftsjahr_von(objekt, datum: date):
    from apps.objekte.models import Wirtschaftsjahr
    return Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=datum.year).first()


def _konto_von(wj, nr: str):
    from apps.konten.models import Konto
    return Konto.objects.filter(wirtschaftsjahr=wj, kontonummer=nr).first()


def _hindernisse_datum(abrechnung: MietBKAbrechnung, datum: date) -> list:
    if not (abrechnung.zeitraum_bis < datum <= _heute()):
        return [_hindernis('abrechnungsdatum_ungueltig',
                           f'Das Abrechnungsdatum {datum:%d.%m.%Y} ist ungültig: es muss nach dem Ende des Abrechnungszeitraums '
                           f'({abrechnung.zeitraum_bis:%d.%m.%Y}) liegen und darf nicht in der Zukunft liegen.')]
    return []


def _hindernisse_konten(objekt, datum: date, plan: VerbuchungsPlan, steuerpflichtig: bool) -> list:
    wj = _wirtschaftsjahr_von(objekt, datum)
    if wj is None:
        return [_hindernis('wj_fehlt', f'Für das Objekt existiert kein Wirtschaftsjahr {datum.year} (Abrechnungsdatum {datum:%d.%m.%Y}).')]
    plan.wirtschaftsjahr = wj
    if wj.status != 'offen':
        return [_hindernis('wj_geschlossen', f'Das Wirtschaftsjahr {datum.year} ist abgeschlossen: zum {datum:%d.%m.%Y} kann nicht gebucht werden.')]
    fehler = []
    plan.erloeskonto = _konto_von(wj, ERLOESKONTO_BK)
    if plan.erloeskonto is None:
        fehler.append(_hindernis('konto_fehlt', f'Konto {ERLOESKONTO_BK} (Erlöse BK-Abrechnung) fehlt im Wirtschaftsjahr {wj.jahr}. '
                                 'Bitte den Kontenrahmen Miete nachziehen (Management-Command kontenrahmen_miete_nachziehen).', ERLOESKONTO_BK))
    if steuerpflichtig:
        plan.ust_konto = _konto_von(wj, KONTO_UST)
        if plan.ust_konto is None:
            fehler.append(_hindernis('konto_fehlt', f'Konto {KONTO_UST} (Umsatzsteuer) fehlt im Wirtschaftsjahr {wj.jahr}. '
                                     'Bitte den Kontenrahmen Miete nachziehen (Management-Command kontenrahmen_miete_nachziehen).', KONTO_UST))
    return fehler


def _hindernis_voranmeldung(objekt, datum: date) -> list:
    from .ust_voranmeldung_sperre_service import aktive_voranmeldung, meldung_zeitraum_gesperrt
    va = aktive_voranmeldung(objekt.pk, datum)
    if va is None:
        return []
    return [_hindernis('va_zeitraum_verbucht', 'Die Buchung zum Abrechnungsdatum ist nicht möglich. ' + meldung_zeitraum_gesperrt(va))]


def _hindernisse_mieter(m: MieterPlan, mv_nr: str) -> list:
    """Personenkonto, Steuer-Konsistenz (steuerfrei ohne USt), Rundung (je Mieter, nur bei Betrag <> 0)."""
    fehler = []
    ma = m.mieterabrechnung
    if m.personenkonto is None:
        fehler.append(_hindernis('personenkonto_fehlt', f'Vertrag {mv_nr}: Es gibt kein Mieterkonto; Management-Command mieterkonten_nachziehen, danach neu berechnen.',
                                 mietvertrag_id=ma.mietvertrag_id))
    elif m.personenkonto.mietvertrag_id != ma.mietvertrag_id:
        fehler.append(_hindernis('personenkonto_falsch', f'Vertrag {mv_nr}: Das Mieterkonto der Abrechnung gehört nicht zu diesem Mietvertrag.',
                                 mietvertrag_id=ma.mietvertrag_id))
    if not m.steuerpflichtig and m.ust != 0:
        fehler.append(_hindernis('ust_bei_steuerfrei', f'Vertrag {mv_nr}: Ein steuerfreier Vertrag hat keine Umsatzsteuer (§ 14c UStG), die Abrechnung weist aber '
                                 f'{_euro(m.ust)} aus; bitte die Abrechnung neu berechnen.', mietvertrag_id=ma.mietvertrag_id))
    if (m.netto == 0 and m.ust != 0) or m.netto * m.ust < 0:
        fehler.append(_hindernis('rundung_inkonsistent', f'Vertrag {mv_nr}: Nettobetrag ({_euro(m.netto)}) und Umsatzsteuer ({_euro(m.ust)}) passen nicht zusammen '
                                 '(Rundung); bitte die Abrechnung prüfen.', mietvertrag_id=ma.mietvertrag_id))
    return fehler


def _frist_eintraege(abrechnung: MietBKAbrechnung, datum: date, m: MieterPlan, mv_nr: str, ausnahme: bool) -> tuple:
    """(Hindernisse, Warnungen) der Abrechnungsfrist (§ 556 Abs. 3 BGB) fuer eine Nachzahlung; Guthaben unterliegen ihr nicht."""
    if m.art != 'nachzahlung':
        return [], []
    frist, ma = abrechnung.frist_bis, m.mieterabrechnung
    if datum > frist:
        if ma.mietverhaeltnis_art == 'gewerbe':
            return [], [_warnung('frist_abgelaufen_gewerbe', f'Vertrag {mv_nr} (Gewerbe): Das Abrechnungsdatum {datum:%d.%m.%Y} liegt nach der Frist '
                                 f'({frist:%d.%m.%Y}); die 12-Monats-Frist des § 556 Abs. 3 BGB gilt für Wohnraum.', mietvertrag_id=ma.mietvertrag_id)]
        if ausnahme:
            return [], []
        return [_hindernis('frist_abgelaufen', f'Vertrag {mv_nr}: Die Abrechnungsfrist (§ 556 Abs. 3 BGB) ist am {frist:%d.%m.%Y} abgelaufen; eine Nachzahlung '
                           'darf nicht mehr gefordert werden (Ausnahme nur durch einen Administrator mit Begründung).', mietvertrag_id=ma.mietvertrag_id)], []
    if frist - timedelta(days=FRIST_KNAPP_TAGE) < datum:
        return [], [_warnung('frist_knapp', f'Vertrag {mv_nr}: Die Abrechnungsfrist endet am {frist:%d.%m.%Y}; die Abrechnung muss dem Mieter bis dahin zugehen.',
                             mietvertrag_id=ma.mietvertrag_id)]
    return [], []


def _hindernisse_entfallen(abrechnung: MietBKAbrechnung, rows: list) -> list:
    """Korrektur: Ein Vertrag, fuer den die Vorversion etwas verbucht hat (Netto oder USt <> 0), fehlt in dieser Version -> ``bk_korrektur_vertrag_entfallen``
    (die Differenz waere nicht zu buchen; Weg: Storno der ganzen Abrechnung). Version 1 hat keine Vorversion."""
    vorher = vorher_je_vertrag(abrechnung)
    if not vorher:
        return []
    vorhanden = {r.mietvertrag_id for r in rows}
    fehlende = [vid for vid, v in vorher.items() if vid not in vorhanden and (v.netto != 0 or v.ust != 0)]
    if not fehlende:
        return []
    from apps.personen.models import Mietvertrag
    nummern = dict(Mietvertrag.objects.filter(pk__in=fehlende).values_list('pk', 'vertragsnummer'))
    return [
        _hindernis('bk_korrektur_vertrag_entfallen',
                   f'Vertrag {nummern.get(vid, vid)}: In der verbuchten Vorversion wurden {_euro(vorher[vid].brutto)} abgerechnet, die Korrektur enthält den Vertrag aber nicht mehr; '
                   'eine Korrektur als Differenz ist so nicht möglich (Storno der Abrechnung).', mietvertrag_id=vid)
        for vid in sorted(fehlende, key=str)
    ]


MSG_KORREKTUR_GUTSCHRIFT_OFFENE_NACHZAHLUNG_IST = (
    'Korrektur-Gutschrift bei Ist-Versteuerung würde USt für eine noch nicht versteuerte Forderung mindern. '
    'Bitte zuerst die offene Nachzahlung der Vorversion klären (Zahlung/Verrechnung) – Entscheidung Steuerberater S9.'
)


@dataclass(frozen=True)
class _KorrekturKontext:
    """Je Vertrag, was die Vorversionen der Kette noch offen haben (einmal je Plan geladen, nicht je Mieter): ``offene_ss`` = Vertraege mit einer nicht stornierten,
    nicht voll bezahlten BK-Sollstellung, ``offene_gs`` = Vertraege mit einer aktiven, nicht voll verrechneten BK-Gutschrift."""
    offene_ss: frozenset = frozenset()
    offene_gs: frozenset = frozenset()


def _korrektur_kontext(abrechnung: MietBKAbrechnung) -> _KorrekturKontext:
    """Laedt Kette und Zeilen der Vorversionen sowie deren offene Sollstellungen/Gutschriften in konstant vielen Abfragen (Version 1: leer)."""
    from apps.buchhaltung.models import MietSollstellung, MietZahlung

    if abrechnung.ersetzt_id is None:
        return _KorrekturKontext()
    vorversionen = [a.pk for a in _kette_absteigend(abrechnung)[1:]]
    zeilen = list(MietBKMieterabrechnung.objects.filter(abrechnung_id__in=vorversionen).values_list('mietvertrag_id', 'sollstellung_id', 'gutschrift_id'))
    ss_zu_vertrag = {ss: vid for vid, ss, _gs in zeilen if ss is not None}
    gs_zu_vertrag = {gs: vid for vid, _ss, gs in zeilen if gs is not None}
    offene_ss = MietSollstellung.objects.filter(pk__in=list(ss_zu_vertrag), storniert_am__isnull=True, ist_betrag__lt=models.F('summe_brutto')).values_list('pk', flat=True)
    offene_gs = MietZahlung.objects.filter(
        pk__in=list(gs_zu_vertrag), status='aktiv', betrag__gt=models.F('betrag_zugeordnet') + models.F('betrag_ausgezahlt'),   # GA-1: Guthaben > 0 (verrechnet oder ausgezahlt zaehlt als erledigt)
    ).values_list('pk', flat=True)
    return _KorrekturKontext(offene_ss=frozenset(ss_zu_vertrag[pk] for pk in offene_ss), offene_gs=frozenset(gs_zu_vertrag[pk] for pk in offene_gs))


def _korrektur_eintraege(abrechnung: MietBKAbrechnung, m: MieterPlan, mv_nr: str, kontext: _KorrekturKontext) -> tuple:
    """``(Hindernisse, Warnungen)`` einer Korrekturversion, die fuer den Vertrag etwas bucht (keine automatische Verrechnung - N11):

    * HINDERNIS ``korrektur_gutschrift_offene_nachzahlung_ist``: Methode 'ist', steuerpflichtiger Vertrag, die Korrektur erzeugt eine Gutschrift, aber eine BK-Sollstellung der
      Vorversionen ist noch nicht voll bezahlt - die USt-Minderung der Gutschrift entsteht zu D fuer eine nie versteuerte Forderung (Ist: USt erst bei Zahlung).
      Konservativ gesperrt bis zur Entscheidung des Steuerberaters (S9); nach Zahlung/Verrechnung der Vorversion moeglich.
    * WARNUNG ``korrektur_gegenposten_offen``: Gegenposten - bei einer Gutschrift ist eine alte Nachzahlung noch offen, bei einer Nachzahlung eine alte Gutschrift
      noch unverrechnet; Nachzahlung und Guthaben bestehen dann nebeneinander (bitte verrechnen).
    """
    if abrechnung.ersetzt_id is None or m.art not in ('nachzahlung', 'erstattung'):
        return [], []
    mv_id = m.mieterabrechnung.mietvertrag_id
    offene_ss = mv_id in kontext.offene_ss
    offene_gs = mv_id in kontext.offene_gs
    hindernisse, warnungen = [], []
    if m.art == 'erstattung' and m.methode == 'ist' and m.steuerpflichtig and offene_ss:
        hindernisse.append(_hindernis('korrektur_gutschrift_offene_nachzahlung_ist', f'Vertrag {mv_nr}: ' + MSG_KORREKTUR_GUTSCHRIFT_OFFENE_NACHZAHLUNG_IST, mietvertrag_id=mv_id))
    if (m.art == 'erstattung' and offene_ss) or (m.art == 'nachzahlung' and offene_gs):
        gegen = ('die Korrektur erzeugt eine Gutschrift, eine alte BK-Nachzahlung ist aber noch offen' if m.art == 'erstattung'
                 else 'die Korrektur erzeugt eine Nachzahlung, eine alte BK-Gutschrift ist aber noch nicht verrechnet')
        warnungen.append(_warnung(
            'korrektur_gegenposten_offen',
            f'Vertrag {mv_nr}: Gegenposten offen - {gegen}. Bitte Nachzahlung und Guthaben am Mieterkonto verrechnen (es wird nichts automatisch verrechnet).',
            mietvertrag_id=mv_id))
    return hindernisse, warnungen


def _warnung_steuerangaben(objekt, m: MieterPlan, mv_nr: str) -> list:
    """WARNUNG ``vermieter_steuerangaben_fehlen`` (6d-1, blockiert nicht): steuerpflichtige Mieterabrechnung mit Buchungsbetrag, aber am Objekt fehlen Vermieter-Name/-Anschrift
    bzw. Steuernummer/USt-IdNr. - das Abrechnungsdokument (§ 14 Abs. 4 UStG) laesst sich dann spaeter nicht final erzeugen."""
    if not m.steuerpflichtig or m.brutto == 0:
        return []
    luecken = vermieter_steuerangaben_luecken(objekt)
    if not luecken:
        return []
    return [_warnung('vermieter_steuerangaben_fehlen',
                     f'Vertrag {mv_nr}: Am Objekt fehlen Vermieterangaben für das steuerpflichtige Abrechnungsdokument (Name, Anschrift, Steuernummer oder USt-IdNr.). '
                     'Die Verbuchung ist möglich; das PDF kann aber erst nach Pflege der Angaben erzeugt werden.',
                     mietvertrag_id=m.mieterabrechnung.mietvertrag_id, fehlend=luecken)]


def plane_verbuchung(abrechnung: MietBKAbrechnung, abrechnungsdatum: Optional[date] = None, *, frist_ausnahme: bool = False) -> VerbuchungsPlan:
    """Prueft ALLES, was das Verbuchen verhindert, und liefert die Buchungszeilen je Mieter - ohne etwas zu schreiben (Basis von ``verbuche_abrechnung``
    und ``verbuchungsvorschau``). Gelesen werden die gespeicherten Mieterabrechnungen (``buchung_*``); ihre Aktualitaet sichert der Vorschau-Hash.

    Hindernisse: ``status_nicht_geprueft``, ``vorversion_inaktiv``, ``abrechnungsdatum_ungueltig`` (Ende des Zeitraums < D <= heute),
    ``personenkonto_fehlt``/``personenkonto_falsch``, ``rundung_inkonsistent``, ``wj_fehlt``/``wj_geschlossen``, ``konto_fehlt`` (41610, bei USt-Option 1776,
    streng im Wirtschaftsjahr von D), ``va_zeitraum_verbucht`` (Voranmeldung des Zeitraums von D verbucht und Gutschrift bzw. Soll-Nachzahlung),
    ``frist_abgelaufen`` (Wohnraum-Nachzahlung nach ``frist_bis``; ``frist_ausnahme`` hebt sie auf). Warnungen: ``frist_abgelaufen_gewerbe``, ``frist_knapp``,
    ``personenkonto_archiviert``, ``vermieter_steuerangaben_fehlen`` (6d-1: steuerpflichtiger Mieter mit Betrag, am Objekt fehlen Vermieter-Name/-Anschrift/Steuernummer bzw. USt-IdNr.; blockiert nicht), bei Korrekturen ``korrektur_gegenposten_offen`` (6c-4, kein Blocker); Hindernis bei Korrekturen:
    ``korrektur_gutschrift_offene_nachzahlung_ist`` (Ist-Methode, steuerpflichtig, Gutschrift bei noch nicht bezahlter Vorversions-Nachzahlung; S9). Ohne Abrechnungsdatum
    gilt heute.
    """
    from apps.konten.models import Personenkonto

    datum = abrechnungsdatum or _heute()
    objekt = abrechnung.objekt
    plan = VerbuchungsPlan(abrechnung=abrechnung, datum=datum)
    if abrechnung.status != 'geprueft':
        anzeige = abrechnung.get_status_display()
        plan.hindernisse.append(_hindernis('status_nicht_geprueft', f'Die Abrechnung hat den Status „{anzeige}“; verbucht werden kann nur eine geprüfte Abrechnung.'))
    if abrechnung.ersetzt_id is not None:
        # Status der Vorversion aus der Datenbank (in ``verbuche_abrechnung`` die gesperrte Zeile), nie aus einer evtl. veralteten ``select_related``-Instanz.
        vorstatus = MietBKAbrechnung.objects.filter(pk=abrechnung.ersetzt_id).values_list('status', flat=True).first()
        if vorstatus not in STATUS_FEST_AKTIV:
            plan.hindernisse.append(_hindernis('vorversion_inaktiv', 'Die Vorversion, die diese Korrektur ersetzt, ist nicht mehr verbucht (storniert oder ersetzt).'))
    plan.hindernisse += _hindernisse_datum(abrechnung, datum)

    rows = list(MietBKMieterabrechnung.objects.filter(abrechnung=abrechnung).select_related('mietvertrag__mieter', 'personenkonto')
                .order_by('von', 'mietvertrag__vertragsnummer', 'pk'))
    faellig = datum + timedelta(days=objekt.bk_faelligkeit_tage)
    for ma in rows:
        art = _art(ma.buchung_brutto)
        pk = ma.personenkonto if ma.personenkonto_id is not None else None
        plan.mieter.append(MieterPlan(
            mieterabrechnung=ma, personenkonto=pk, art=art, netto=ma.buchung_netto, ust=ma.buchung_ust, brutto=ma.buchung_brutto,
            steuerpflichtig=ma.umsatzsteuer_option, satz=ma.ust_satz, methode=ma.buchungsmethode,
            faellig_am=faellig if art == 'nachzahlung' else None,
        ))
    plan.hindernisse += _hindernisse_entfallen(abrechnung, rows)
    zu_buchen = plan.zu_buchen
    korrektur_kontext = _korrektur_kontext(abrechnung) if zu_buchen else _KorrekturKontext()
    for m in zu_buchen:
        nr = m.mieterabrechnung.mietvertrag.vertragsnummer
        plan.hindernisse += _hindernisse_mieter(m, nr)
        if m.personenkonto is not None and m.personenkonto.status != 'aktiv':
            plan.warnungen.append(_warnung('personenkonto_archiviert', f'Vertrag {nr}: Das Mieterkonto ist archiviert; die Buchung erfolgt trotzdem.',
                                           mietvertrag_id=m.mieterabrechnung.mietvertrag_id))
        h, w = _frist_eintraege(abrechnung, datum, m, nr, frist_ausnahme)
        plan.hindernisse += h
        plan.warnungen += w
        h, w = _korrektur_eintraege(abrechnung, m, nr, korrektur_kontext)
        plan.hindernisse += h
        plan.warnungen += w
        plan.warnungen += _warnung_steuerangaben(objekt, m, nr)
    if zu_buchen:
        plan.hindernisse += _hindernisse_konten(objekt, datum, plan, any(m.steuerpflichtig for m in zu_buchen))
        if plan.hat_gutschrift or plan.hat_soll_nachzahlung:
            plan.hindernisse += _hindernis_voranmeldung(objekt, datum)
    for m in plan.mieter:
        m.zeilen = _zeilen(m, datum, plan.erloeskonto, plan.ust_konto)
    return plan


# ---------------------------------------------------------------------------
# Vorschau (nur lesend)
# ---------------------------------------------------------------------------

def _zeile_json(m: MieterPlan) -> dict:
    ma = m.mieterabrechnung
    return {
        'mieterabrechnung': ma.pk, 'mietvertrag': ma.mietvertrag_id, 'vertragsnummer': ma.mietvertrag.vertragsnummer,
        'mieter_name': ma.mietvertrag.mieter.name, 'personenkonto': m.personenkonto.pk if m.personenkonto is not None else None,
        'personenkonto_nummer': m.personenkonto.kontonummer if m.personenkonto is not None else None,
        'art': m.art, 'netto': m.netto, 'ust': m.ust, 'brutto': m.brutto, 'umsatzsteuer_option': m.steuerpflichtig, 'ust_satz': m.satz,
        'ergebnis_netto': ma.ergebnis_netto, 'ergebnis_ust': ma.ergebnis_ust, 'ergebnis_brutto': ma.ergebnis_brutto,
        'vorher_verbucht_netto': ma.vorher_verbucht_netto, 'vorher_verbucht_ust': ma.vorher_verbucht_ust, 'vorher_verbucht_brutto': ma.vorher_verbucht_brutto,
        'methode': m.methode, 'faellig_am': m.faellig_am, 'zeilen': m.zeilen,
    }


def _ohne_doppelte(eintraege: list) -> list:
    """Entfernt gleiche Eintraege (gleicher Code, Text, Vertrag und Konto), Reihenfolge bleibt (z. B. ``kosten_veraltet`` aus Plan und Berechnung)."""
    gesehen, ergebnis = set(), []
    for e in eintraege:
        schluessel = (e.get('code'), e.get('meldung'), str(e.get('mietvertrag_id')), str(e.get('konto')))
        if schluessel not in gesehen:
            gesehen.add(schluessel)
            ergebnis.append(e)
    return ergebnis


def verbuchungsvorschau(abrechnung: MietBKAbrechnung, abrechnungsdatum: Optional[date] = None) -> dict:
    """Vorschau der Verbuchung (nur lesend, JSON-faehig): Buchungszeilen je Mieter, Hindernisse, Warnungen und Schalterstand.

    Erlaubt in jedem Status und unabhaengig von den Schaltern (``schalter`` zeigt sie samt ``folgestellen_fertig`` und ``grund``, ``verbuchbar``
    beruecksichtigt sie). ``veraltet`` ist True, wenn die
    gespeicherte Berechnung nicht mehr zum aktuellen Stand passt (Kosten/Vorauszahlungen geaendert) - dann zuerst neu berechnen. Das Abrechnungsdatum
    (Default heute) bestimmt Wirtschaftsjahr, Konten, Faelligkeit und Frist.
    """
    from . import bk_berechnung_service as berechnung

    plan = plane_verbuchung(abrechnung, abrechnungsdatum)
    schalter = schalterstand()
    veraltet = None
    kosten = None
    hinweise_hindernisse = []
    if abrechnung.status == 'geprueft':
        kosten = berechnung._kosten_hindernis(abrechnung)
        ergebnis = berechnung.berechne_ergebnis(abrechnung)
        veraltet = ergebnis.vorschau_hash != abrechnung.vorschau_hash
        hinweise_hindernisse = berechnung.hindernisse_von(berechnung.alle_hinweise(abrechnung, ergebnis))
    hindernisse = _ohne_doppelte(list(plan.hindernisse) + ([kosten] if kosten else []) + hinweise_hindernisse)
    ust_noetig = any(m.steuerpflichtig for m in plan.zu_buchen)
    grund = freigabegrund(ust_noetig)
    schalter_ok = grund is None
    daten = {
        'abrechnung': abrechnung.pk, 'status': abrechnung.status, 'abrechnungsdatum': plan.datum, 'frist_bis': abrechnung.frist_bis,
        'vorschau_hash': abrechnung.vorschau_hash, 'veraltet': bool(veraltet), 'schalter': {**schalter, 'folgestellen_fertig': _FOLGESTELLEN_6C4_FERTIG, 'ust_noetig': ust_noetig, 'frei': schalter_ok, 'grund': grund},
        'mieter': [_zeile_json(m) for m in plan.mieter],
        'summen': {
            'nachzahlung': sum((m.brutto for m in plan.mieter if m.art == 'nachzahlung'), D0),
            'erstattung': sum((-m.brutto for m in plan.mieter if m.art == 'erstattung'), D0),
        },
        'hindernisse': hindernisse, 'warnungen': plan.warnungen,
        'verbuchbar': abrechnung.status == 'geprueft' and not hindernisse and not veraltet and schalter_ok,
    }
    return berechnung._json(daten)


# ---------------------------------------------------------------------------
# Verbuchen
# ---------------------------------------------------------------------------

def _pruefe_frist_ausnahme_recht(user, begruendung) -> str:
    """Begruendung der Fristausnahme (leer = keine Ausnahme): nur ein Superuser darf sie erteilen (``PermissionDenied``, REST 403), mindestens 10 Zeichen."""
    text = (begruendung or '').strip()
    if not text:
        return ''
    if not getattr(user, 'is_superuser', False):
        raise PermissionDenied('Eine Ausnahme von der Abrechnungsfrist darf nur ein Administrator (Superuser) erteilen.')
    if len(text) < MIN_BEGRUENDUNG_FRIST:
        raise ValidationError(f'Bitte für die Fristausnahme eine Begründung mit mindestens {MIN_BEGRUENDUNG_FRIST} Zeichen angeben.')
    return text


def _sperre_objekt_und_abrechnung(abrechnung_id) -> MietBKAbrechnung:
    """Objekt (no_key) zuerst, dann die Abrechnung (frisch gelesen, samt Objekt/Wirtschaftsjahr)."""
    from apps.objekte.models import Objekt

    objekt_id = MietBKAbrechnung.objects.filter(pk=abrechnung_id).values_list('objekt_id', flat=True).first()
    if objekt_id is None:
        raise ValidationError('Die Betriebskostenabrechnung wurde nicht gefunden.')
    Objekt.objects.select_for_update(no_key=True).get(pk=objekt_id)
    return MietBKAbrechnung.objects.select_for_update(of=('self',)).select_related('objekt', 'wirtschaftsjahr', 'ersetzt').get(pk=abrechnung_id)


def _sperre_vorversion(abrechnung: MietBKAbrechnung) -> Optional[MietBKAbrechnung]:
    """Die Vorversion einer Korrektur (``ersetzt``), frisch gelesen und gesperrt (nach der Abrechnung); None bei Version 1."""
    if abrechnung.ersetzt_id is None:
        return None
    return MietBKAbrechnung.objects.select_for_update(of=('self',)).get(pk=abrechnung.ersetzt_id)


def _sperre_personenkonten(rows) -> None:
    from apps.konten.models import Personenkonto

    # ALLE Mieterkonten der Abrechnung, auch bei Ergebnis 0: eine parallele Saldovortrag-Anlage (Personenkonto -> Vertrag) fuer einen Vertrag ohne Buchung
    # wuerde sonst am Guard vorbeilaufen (sie liest die Abrechnung als 'geprueft', waehrend das Verbuchen noch laeuft).
    ids = sorted({r.personenkonto_id for r in rows if r.personenkonto_id is not None}, key=str)
    if ids:
        list(Personenkonto.objects.select_for_update(of=('self',)).filter(pk__in=ids).order_by('id'))


def _pruefe_schalter(rows) -> None:
    pruefe_bk_aktiv()
    if any(r.umsatzsteuer_option and r.buchung_brutto != 0 for r in rows):
        pruefe_bk_ust_aktiv()


def _ausnahme_hinweis(begruendung: str, user, anzahl: int) -> dict:
    return _hindernis('frist_ausnahme', f'Fristausnahme (§ 556 Abs. 3 BGB) durch {user.get_username()}: {begruendung}'
                      + (f' ({anzahl} Nachzahlung(en) nach Fristablauf verbucht)' if anzahl else ''), art='info')


def _anzahl_nach_frist(plan: VerbuchungsPlan) -> int:
    return sum(1 for m in plan.mieter if m.art == 'nachzahlung' and plan.datum > plan.abrechnung.frist_bis and m.mieterabrechnung.mietverhaeltnis_art != 'gewerbe')


def pruefe_schreibaufruf(mieterabrechnung, abrechnung) -> None:
    """Schutz der internen Buchungsfunktionen ``lege_bk_nachzahlung_an``/``lege_bk_gutschrift_an`` gegen Aufrufe an ``verbuche_abrechnung`` vorbei (Shell, Admin,
    Celery): Schalter frei (``pruefe_bk_aktiv``, bei USt-Mieterabrechnung mit Betrag auch ``pruefe_bk_ust_aktiv``), die Mieterabrechnung gehoert zur Abrechnung
    und die Abrechnung hat in der Datenbank den Status 'geprueft' (der Statuswechsel auf 'verbucht' folgt erst nach dem Schreiben)."""
    pruefe_bk_aktiv()
    if mieterabrechnung.umsatzsteuer_option and mieterabrechnung.buchung_brutto != 0:
        pruefe_bk_ust_aktiv()
    if mieterabrechnung.abrechnung_id != abrechnung.pk:
        raise ValidationError('Die Mieterabrechnung gehört nicht zu dieser Abrechnung.')
    if not MietBKAbrechnung.objects.filter(pk=abrechnung.pk, status='geprueft').exists():
        raise BKStatusKonflikt('Gebucht wird nur aus einer geprüften Abrechnung (über das Verbuchen der Abrechnung).')


def _schreibe_buchungen(plan: VerbuchungsPlan, user) -> None:
    """Legt je Mieterabrechnung Sollstellung bzw. Gutschrift an und verknuepft sie (Kopf noch 'geprueft': die Whitelist erlaubt das)."""
    from . import miet_zahlung_service as zahlung_service

    for m in plan.zu_buchen:
        ma = m.mieterabrechnung
        if m.art == 'nachzahlung':
            ma.sollstellung = ss_service.lege_bk_nachzahlung_an(
                ma, plan.abrechnung, plan.datum, m.faellig_am, m.personenkonto, plan.wirtschaftsjahr, user,
                erloeskonto=plan.erloeskonto, ust_konto=plan.ust_konto if m.steuerpflichtig else None,
            )
            ma.save(update_fields=['sollstellung'])
        else:
            ma.gutschrift = zahlung_service.lege_bk_gutschrift_an(ma, plan.abrechnung, plan.datum, m.personenkonto, plan.wirtschaftsjahr, user)
            ma.save(update_fields=['gutschrift'])


def _plane_schreiben_behandlung(abrechnung_ids, user) -> None:
    """6d-2: Anschreiben (Korrespondenz) der stornierten/ersetzten Abrechnung(en) NACH dem Commit behandeln: offene verwerfen, versendete/freigegebene -> Frontoffice-Aufgabe.

    Bewusst ``transaction.on_commit`` und nicht in der Transaktion: der Versand-Pfad sperrt erst das Schreiben und dann das Objekt, Storno/Verbuchen sperren das Objekt zuerst -
    ein Verwerfen in dieser Transaktion koennte mit einem laufenden Versand verklemmen (Deadlock). ``behandle_storno`` wirft nie."""
    ids = list(abrechnung_ids)

    def _nach_commit():
        from apps.korrespondenz.services import bk_anbindung_service
        bk_anbindung_service.behandle_storno(ids, user)

    transaction.on_commit(_nach_commit)


@transaction.atomic
def verbuche_abrechnung(abrechnung_id, user, vorschau_hash: str, abrechnungsdatum: Optional[date] = None, frist_ausnahme_begruendung: str = '') -> MietBKAbrechnung:
    """Verbucht eine GEPRUEFTE Abrechnung: je Mieter mit Nachzahlung eine Sollstellung (typ 'bk_abrechnung'), mit Erstattung eine Gutschrift
    (``MietZahlung`` quelle 'bk_erstattung'); danach Status 'verbucht'. EINE Transaktion: jeder Fehler rollt alles zurueck.

    Sperren: Objekt (no_key) -> Abrechnung -> Vorversion -> ALLE Personenkonten der Abrechnung (nach ID); nie der Mietvertrag. Pruefreihenfolge in der Sperre: (1) Status - bei
    'verbucht' und gleichem ``vorschau_hash`` idempotent (die verbuchte Abrechnung wird unveraendert zurueckgegeben), sonst ``BKStatusKonflikt`` (409);
    (2) Schalter (``BKVerbuchungGesperrt``: beide 'schalter_aus', die USt-Mieterabrechnungen 'ust_schalter_aus'); (3) Kosten nicht ermittelt/veraltet
    (``BKAbrechnungKostenVeraltet``); (4) frisch berechneter Hash gegen gespeicherten UND eingegebenen (``BKAbrechnungVeraltet``); (5) Hindernisse der
    Berechnung und (6) des Plans (``BKAbrechnungHindernisse``, REST 400, alle VOR dem ersten Schreiben).

    ``abrechnungsdatum`` (Default heute; Zeitraumende < D <= heute) ist Buchungsdatum von Sollstellung/Gutschrift, Faelligkeit D + ``bk_faelligkeit_tage``.
    ``frist_ausnahme_begruendung``: Ausnahme von der Abrechnungsfrist (§ 556 Abs. 3 BGB) - nur Superuser (``PermissionDenied``), mindestens 10 Zeichen; sie
    wird am Kopf festgehalten (+ Hinweis ``frist_ausnahme``) und hebt nur das Hindernis ``frist_abgelaufen`` auf; liegt keine Nachzahlung nach der Frist,
    ist sie nicht noetig und wird abgelehnt (``ValidationError``, nichts gespeichert). Mieter mit Differenz 0 bekommen weder
    Sollstellung/Gutschrift noch eine OPOS-Nummer.

    Korrekturversion (``ersetzt`` gesetzt, Differenzverfahren): gebucht wird je Mieter ``buchung_*`` = Ergebnis dieser Version minus Ergebnis der Vorversion (Netto und USt
    getrennt; ein in der Vorversion fehlender Mieter hat vorher 0): positiv -> neue Sollstellung, negativ -> neue Gutschrift (Text 'Korrektur v<n>: ...'), 0 -> nichts. Die
    Buchungen der Vorversion bleiben unveraendert. Zusaetzliche Hindernisse: ``bk_korrektur_steuerstatus_geaendert`` (Berechnung), ``bk_korrektur_vertrag_entfallen`` und
    ``vorversion_inaktiv`` (Plan; 409 ``BKVorversionInaktiv``, wenn die gesperrte Vorversion nicht mehr verbucht/versendet ist). Die Frist gilt auch fuer eine positive Differenz.
    Am Ende wird die Vorversion zu 'ersetzt' (zuerst, wegen des Teilindex) und diese Version zu 'verbucht' - in derselben Transaktion. Sperren: Objekt -> diese Version ->
    Vorversion -> Personenkonten nach ID.
    """
    from . import bk_berechnung_service as berechnung

    if user is None:
        raise ValidationError('Zum Verbuchen ist ein Benutzer erforderlich.')
    begruendung = _pruefe_frist_ausnahme_recht(user, frist_ausnahme_begruendung)
    if abrechnungsdatum is not None and not isinstance(abrechnungsdatum, date):
        raise ValidationError('abrechnungsdatum: ein Datum ist erforderlich.')
    vorschau_hash = (vorschau_hash or '').strip()

    abrechnung = _sperre_objekt_und_abrechnung(getattr(abrechnung_id, 'pk', abrechnung_id))
    vorversion = _sperre_vorversion(abrechnung)                                  # Korrektur: Objekt -> V2 -> V1 (gesperrte, frische Zeile)
    if abrechnung.status == 'verbucht' and vorschau_hash and vorschau_hash == abrechnung.vorschau_hash:
        return abrechnung                                                       # (1) idempotent: Doppelklick/Retry
    if abrechnung.status != 'geprueft':
        anzeige = abrechnung.get_status_display()
        raise BKStatusKonflikt(f'Die Abrechnung hat den Status „{anzeige}“; verbucht werden kann nur eine geprüfte Abrechnung.')
    if vorversion is not None and vorversion.status not in STATUS_FEST_AKTIV:
        raise BKVorversionInaktiv('Die Vorversion, die diese Korrektur ersetzt, ist nicht mehr verbucht (storniert oder ersetzt).')

    rows = list(MietBKMieterabrechnung.objects.filter(abrechnung=abrechnung))
    _pruefe_schalter(rows)                                                       # (2)
    _sperre_personenkonten(rows)
    kosten = berechnung._kosten_hindernis(abrechnung)                            # (3)
    if kosten is not None:
        raise berechnung.BKAbrechnungKostenVeraltet(kosten['meldung'], kosten['code'])
    ergebnis = berechnung.berechne_ergebnis(abrechnung)                          # (4)
    if ergebnis.vorschau_hash != abrechnung.vorschau_hash or ergebnis.vorschau_hash != vorschau_hash:
        raise berechnung.BKAbrechnungVeraltet(
            'Die Vorschau ist veraltet: Die Zahlen der Abrechnung stimmen nicht mehr mit dem aktuellen Stand überein (oder die übergebene Prüfsumme gehört '
            'zu einem anderen Stand). Bitte die Abrechnung neu berechnen und prüfen.'
        )
    alle = berechnung.alle_hinweise(abrechnung, ergebnis)
    hindernisse = berechnung.hindernisse_von(alle)                                               # (5)
    if hindernisse:
        raise berechnung.BKAbrechnungHindernisse(hindernisse, 'Die Abrechnung kann nicht verbucht werden')
    plan = plane_verbuchung(abrechnung, abrechnungsdatum, frist_ausnahme=bool(begruendung))      # (6)
    if plan.hindernisse:
        raise berechnung.BKAbrechnungHindernisse(plan.hindernisse, 'Die Abrechnung kann nicht verbucht werden')
    if begruendung and _anzahl_nach_frist(plan) == 0:
        raise ValidationError('Eine Fristausnahme ist nicht nötig: keine Nachzahlung liegt nach der Abrechnungsfrist (§ 556 Abs. 3 BGB). '
                              'Bitte ohne Begründung verbuchen.')

    _schreibe_buchungen(plan, user)
    if vorversion is not None:
        # Korrektur: ZUERST die Vorversion auf 'ersetzt' (Teilindex ``uniq_miet_bk_abr_fest`` je Anweisung: je Objekt und Zeitraum nur EINE verbucht/versendet),
        # danach die neue Version auf 'verbucht'; beides in dieser Transaktion.
        vorversion.status = 'ersetzt'
        vorversion.save(update_fields=['status'])
        _plane_schreiben_behandlung([vorversion.pk], user)                       # 6d-2: offene Anschreiben der Vorversion verwerfen (nach dem Commit)
    hinweise = list(berechnung._json(alle + plan.warnungen))
    jetzt = timezone.now()
    abrechnung.status = 'verbucht'
    abrechnung.abrechnungsdatum = plan.datum
    abrechnung.verbucht_von, abrechnung.verbucht_am = user, jetzt
    felder = ['status', 'abrechnungsdatum', 'verbucht_von', 'verbucht_am', 'hinweise']
    if begruendung:
        abrechnung.frist_ausnahme_begruendung, abrechnung.frist_ausnahme_von, abrechnung.frist_ausnahme_am = begruendung, user, jetzt
        hinweise += berechnung._json([_ausnahme_hinweis(begruendung, user, _anzahl_nach_frist(plan))])
        felder += ['frist_ausnahme_begruendung', 'frist_ausnahme_von', 'frist_ausnahme_am']
    abrechnung.hinweise = hinweise
    abrechnung.save(update_fields=felder)
    return abrechnung


# ---------------------------------------------------------------------------
# Storno der Abrechnung (6c-3): immer die ganze Kette
# ---------------------------------------------------------------------------

MIN_STORNO_GRUND = 10


def _kette_absteigend(abrechnung: MietBKAbrechnung) -> list:
    """``abrechnung`` und alle Vorversionen (``ersetzt`` rueckwaerts), neueste zuerst. Der Aufrufer haelt die Objektsperre (Ketten aendern sich nur unter ihr)."""
    kette, gesehen, aktuell = [abrechnung], {abrechnung.pk}, abrechnung
    while aktuell.ersetzt_id is not None and aktuell.ersetzt_id not in gesehen:
        aktuell = MietBKAbrechnung.objects.get(pk=aktuell.ersetzt_id)
        gesehen.add(aktuell.pk)
        kette.append(aktuell)
    return kette


def _sperre_kette(abrechnung: MietBKAbrechnung) -> list:
    """Sperrt alle Vorversionen (absteigend nach Version; die neueste hat ``_sperre_objekt_und_abrechnung`` schon gesperrt) und liefert die frischen Zeilen."""
    kette = [abrechnung]
    for vorher in _kette_absteigend(abrechnung)[1:]:
        kette.append(MietBKAbrechnung.objects.select_for_update(of=('self',)).get(pk=vorher.pk))
    return kette


def _hat_aktive_mahnung(ss) -> bool:
    from apps.buchhaltung.models import MahnungMietPosten, MietVerzugszins

    return (
        MahnungMietPosten.objects.filter(miet_sollstellung=ss, storniert_am__isnull=True).exists()
        or MietVerzugszins.objects.filter(haupt_sollstellung=ss, storniert_am__isnull=True).exists()
    )


def _storno_blockaden(sollstellungen: list, gutschriften: list) -> list:
    """Alles, was den Storno verhindert (Hindernisse, nichts geschrieben): bezahlte/teilbezahlte/gemahnte Nachzahlungen, verrechnete, ausgezahlte oder nicht mehr aktive Gutschriften."""
    from apps.buchhaltung.models import MietZahlungZuordnung

    fehler = []
    for ss in sollstellungen:
        if ss.ist_betrag != 0:
            fehler.append(_hindernis('storno_bezahlt', f'Nachzahlung {ss.opos_nr} ({ss.mietvertrag.vertragsnummer}): Es sind bereits {_euro(ss.ist_betrag)} Zahlungen/Verrechnungen '
                                     'zugeordnet. Zuerst die Zahlung stornieren oder die Zuordnung aufheben.', sollstellung_id=ss.pk, mietvertrag_id=ss.mietvertrag_id))
        if _hat_aktive_mahnung(ss):
            fehler.append(_hindernis('storno_gemahnt', f'Nachzahlung {ss.opos_nr} ({ss.mietvertrag.vertragsnummer}) ist gemahnt bzw. verzinst. Zuerst die Mahnung stornieren.',
                                     sollstellung_id=ss.pk, mietvertrag_id=ss.mietvertrag_id))
    for z in gutschriften:
        zugeordnet = MietZahlungZuordnung.objects.filter(zahlung=z, storniert_am__isnull=True).exists()
        if z.status != 'aktiv' or z.betrag_zugeordnet != 0 or zugeordnet:
            fehler.append(_hindernis('storno_verrechnet', f'Gutschrift {z.buchung.belegnr if z.buchung_id else z.pk} ({z.mietvertrag.vertragsnummer}) ist bereits verrechnet '
                                     f'({_euro(z.betrag_zugeordnet)}) oder nicht mehr aktiv. Zuerst die Verrechnung am Mieterkonto aufheben.', zahlung_id=z.pk, mietvertrag_id=z.mietvertrag_id))
        if z.betrag_ausgezahlt > 0:
            fehler.append(_hindernis('storno_ausgezahlt', f'Gutschrift {z.buchung.belegnr if z.buchung_id else z.pk} ({z.mietvertrag.vertragsnummer}): Es wurden bereits {_euro(z.betrag_ausgezahlt)} '
                                     'an den Mieter ausgezahlt. Zuerst die Guthaben-Auszahlung am Mieterkonto stornieren.', zahlung_id=z.pk, mietvertrag_id=z.mietvertrag_id))
    return fehler


@transaction.atomic
def storniere_abrechnung(abrechnung, user, grund: str) -> MietBKAbrechnung:
    """Storniert die verbuchte/versendete BK-Abrechnung - IMMER die ganze Versionskette (alle Sollstellungen und Gutschriften aller Versionen).

    Nur die NEUESTE feste Version (verbucht/versendet) und nur ohne offenen Korrekturentwurf (sonst ``BKOffenerNachfolger``, 409: erst den Entwurf loeschen).
    ``grund`` mindestens 10 Zeichen (``ValidationError``, 400). Schalter wie beim Verbuchen (``BKVerbuchungGesperrt`` 'schalter_aus' inkl. Folgestellen-Sperre; 'ust_schalter_aus',
    wenn eine aktive USt-Sollstellung/-Gutschrift storniert werden muesste). Vorab, vor dem ersten Schreiben: jede nicht stornierte Sollstellung braucht ``ist_betrag == 0`` und
    keine aktive Mahnung/Verzinsung, jede Gutschrift Status 'aktiv', ``betrag_zugeordnet == 0`` und ``betrag_ausgezahlt == 0`` (Code ``storno_ausgezahlt``) - sonst ``BKStornoBlockiert`` (409, Liste ``hindernisse``), nichts geaendert.
    Dann je Beleg ``storniere_miet_sollstellung``/``storniere_miet_zahlung`` mit ``bk_erlaubt=True`` (Gegenbuchungen BA 098 mit gleichen Steuerschluesseln/Saetzen, Datum
    max(Original, heute), Konten streng im Wirtschaftsjahr des Stornodatums; ein fehlendes Konto/geschlossenes Jahr bricht ALLES ab). Zuletzt wird die neueste Version
    'storniert' (``storniert_von/_am``, ``storno_grund``); die Vorversionen bleiben 'ersetzt'. Danach kann fuer den Zeitraum mit ``lege_abrechnung_an`` neu abgerechnet werden.

    Sperren: Objekt (no_key) -> Abrechnung -> Vorversionen (absteigend) -> Personenkonten (nach ID) -> Sollstellungen/Gutschriften (nach ID); nie der Mietvertrag.
    """
    from apps.buchhaltung.models import MietSollstellung, MietZahlung
    from apps.konten.models import Personenkonto

    from . import miet_zahlung_service as zahlung_service

    if user is None:
        raise ValidationError('Zum Stornieren ist ein Benutzer erforderlich.')
    grund = (grund or '').strip()
    if len(grund) < MIN_STORNO_GRUND:
        raise ValidationError(f'Bitte einen Storno-Grund mit mindestens {MIN_STORNO_GRUND} Zeichen angeben.')

    abrechnung = _sperre_objekt_und_abrechnung(getattr(abrechnung, 'pk', abrechnung))
    kette = _sperre_kette(abrechnung)
    if abrechnung.status not in STATUS_FEST_AKTIV:
        anzeige = abrechnung.get_status_display()
        zusatz = ' Storniert wird die neueste Version der Abrechnung.' if abrechnung.status == 'ersetzt' else ''
        raise BKStatusKonflikt(f'Die Abrechnung hat den Status „{anzeige}“; storniert werden kann nur eine verbuchte oder versendete Abrechnung.{zusatz}')
    pruefe_bk_aktiv()
    nachfolger = MietBKAbrechnung.objects.filter(ersetzt_id=abrechnung.pk).order_by('-version').first()
    if nachfolger is not None:
        raise BKOffenerNachfolger(f'Es gibt einen offenen Korrekturentwurf (Version {nachfolger.version}, Status „{nachfolger.get_status_display()}“). '
                                  'Bitte zuerst den Korrekturentwurf löschen; dann kann die Abrechnung storniert werden.')

    rows = list(MietBKMieterabrechnung.objects.filter(abrechnung__in=[a.pk for a in kette]).select_related('mietvertrag'))
    ss_ids = [r.sollstellung_id for r in rows if r.sollstellung_id is not None]
    gs_ids = [r.gutschrift_id for r in rows if r.gutschrift_id is not None]
    pk_ids = set(MietSollstellung.objects.filter(pk__in=ss_ids).values_list('personenkonto_id', flat=True))
    pk_ids |= set(MietZahlung.objects.filter(pk__in=gs_ids).values_list('personenkonto_id', flat=True))
    if pk_ids:
        list(Personenkonto.objects.select_for_update(of=('self',)).filter(pk__in=pk_ids).order_by('id'))
    sollstellungen = list(MietSollstellung.objects.select_for_update(of=('self',)).select_related('mietvertrag')
                          .filter(pk__in=ss_ids, storniert_am__isnull=True).order_by('id'))
    gutschriften = list(MietZahlung.objects.select_for_update(of=('self',)).select_related('mietvertrag', 'buchung')
                        .filter(pk__in=gs_ids).exclude(status='storniert').order_by('id'))
    if any(ss.umsatzsteuer_option and ss.summe_brutto != 0 for ss in sollstellungen) or any(
            r.umsatzsteuer_option and r.gutschrift_id in {z.pk for z in gutschriften} for r in rows):
        pruefe_bk_ust_aktiv()
    blockaden = _storno_blockaden(sollstellungen, gutschriften)
    if blockaden:
        raise BKStornoBlockiert(blockaden)

    for ss in sollstellungen:
        ss_service.storniere_miet_sollstellung(ss, user, grund, bk_erlaubt=True)
    for z in gutschriften:
        zahlung_service.storniere_miet_zahlung(z, grund, user, bk_erlaubt=True)

    abrechnung.status = 'storniert'
    abrechnung.storniert_von, abrechnung.storniert_am, abrechnung.storno_grund = user, timezone.now(), grund
    abrechnung.save(update_fields=['status', 'storniert_von', 'storniert_am', 'storno_grund'])
    _plane_schreiben_behandlung([a.pk for a in kette], user)                    # 6d-2: Anschreiben der ganzen Kette (nach dem Commit)
    return abrechnung


# ---------------------------------------------------------------------------
# Vorauszahlungs-Guards (Abschnitt 8.9)
# ---------------------------------------------------------------------------

def _verbuchte_abrechnung_zum_monat(mietvertrag_id, periode: date) -> Optional[MietBKMieterabrechnung]:
    """Die verbuchte/versendete Mieterabrechnung dieses Vertrags, deren Zeitraum den Monat ``periode`` enthaelt (sonst None)."""
    return (
        MietBKMieterabrechnung.objects.filter(
            mietvertrag_id=mietvertrag_id, abrechnung__status__in=STATUS_FEST_AKTIV,
            abrechnung__zeitraum_von__lte=periode, abrechnung__zeitraum_bis__gte=periode,
        ).select_related('abrechnung').order_by('-abrechnung__version').first()
    )


def _zeitraum_text(ma: MietBKMieterabrechnung) -> str:
    a = ma.abrechnung
    return f'{a.zeitraum_von:%d.%m.%Y}–{a.zeitraum_bis:%d.%m.%Y} (Version {a.version})'


def pruefe_vz_storno_erlaubt(ss) -> None:
    """Guard (Storno): Eine Sollstellung mit Vorauszahlung (BA 016) im Zeitraum einer verbuchten/versendeten BK-Abrechnung dieses Vertrags ist festgeschrieben
    (sie steckt im Ergebnis der Abrechnung) -> ``ValidationError`` (REST 400); Korrektur nur ueber eine neue Version. Nach dem Storno der Abrechnung
    (oder wenn der Monat ausserhalb liegt) frei. Der Aufrufer ruft ihn NACH den Sperren."""
    if ss.typ == ss_service.TYP_BK_ABRECHNUNG or not ss.positionen.filter(ba__nr=_BA_VZ).exists():
        return
    treffer = _verbuchte_abrechnung_zum_monat(ss.mietvertrag_id, ss.periode)
    if treffer is not None:
        raise ValidationError(
            f'Die Vorauszahlung ist in der verbuchten BK-Abrechnung {_zeitraum_text(treffer)} enthalten und kann nicht storniert werden. '
            'Eine Korrektur erfolgt nur über eine neue Version der Abrechnung.'
        )


def pruefe_vz_anlage_erlaubt(mietvertrag_id, periode: date) -> None:
    """Guard (Anlage): Fuer einen Monat im Zeitraum einer verbuchten/versendeten BK-Abrechnung des Vertrags darf keine neue Vorauszahlung (BA 016) gestellt werden
    (``ValidationError``, REST 400). Aufruf bei neuen Sollstellungen mit Nebenkosten (Mietlauf) und Saldovortraegen mit Nebenkosten-Anteil."""
    treffer = _verbuchte_abrechnung_zum_monat(mietvertrag_id, periode)
    if treffer is not None:
        raise ValidationError(
            f'Für {periode:%m/%Y} kann keine Vorauszahlung mehr gestellt werden: die BK-Abrechnung {_zeitraum_text(treffer)} ist verbucht und enthält diesen Monat. '
            'Eine Korrektur erfolgt nur über eine neue Version der Abrechnung.'
        )
