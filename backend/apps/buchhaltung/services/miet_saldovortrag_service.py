"""
Saldovortrag Mieter (Stufe 4f-4a): Altbestand offener Mietforderungen je Vertrag, nur steuerfreie Vertraege.

Ein Saldovortrag ist eine ``MietSollstellung(typ='saldovortrag')`` mit hoechstens zwei Positionen
(015 Miete, 016 Nebenkostenvorauszahlung), OHNE Umsatzsteuer und ohne Mietlauf. Er bildet den vom
Altsystem uebernommenen Rueckstand zum Stichtag (Monatserster) im Nebenbuch ab; die Tilgung laeuft
ueber den normalen Zahlungs-Service (Stufe ``hauptforderung``, aelteste zuerst).

Buchung nach ``buchungsmethode_des_objekts`` (Entscheidung D1):

* ``ist``  -> keine Hauptbuchbuchung; der Erloes (41500/41600, ``ust_frei_4_12``) entsteht erst bei der Zahlung
              im Zahlungs-Service (wie bei einer steuerfreien Miete).
* ``soll`` -> je Position eine Buchung "Personenkonto an 90080" (BA 99, ``steuer_kz=''``: der Altbestand ist
              kein Umsatz des laufenden Jahres und darf nicht in die Umsatzsteuer-Voranmeldung); die Zahlung
              bucht dann nur den Kopf (Bank an Personenkonto).

Der WEG-Saldovortrag (``saldovortrag_service.buche_saldovortrag``) ist unabhaengig und bleibt unveraendert.

Aufbau (eine Funktion = eine Aufgabe):

* ``plane_miet_saldovortrag``     alle Pruefungen + Kontenaufloesung, nur lesend (Vorschau).
* ``lege_miet_saldovortrag_an``   schreibt Kopf, Positionen und (Soll) die Buchungen, atomar.
* ``abstimmung_miet_saldovortraege`` Kontrollsummen je Objekt (Anzahl, Miete/NK/gesamt, Soll: 90080).

Nicht gemahnt, nicht verzinst, nicht per SEPA eingezogen (Entscheidungen D4/D5). Korrektur = Storno
(``storniere_miet_sollstellung``) + Neuanlage.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services.miet_sollstellung_service import (
    BA_MIETE, BA_NKVZ, BA_STORNO, TYP_MIETE, TYP_SALDOVORTRAG,
)

BA_SALDOVORTRAG = '99'                 # wie der WEG-Saldovortrag (Migration 0050)
KONTO_SALDENVORTRAG = '90080'          # Saldenvortraege Debitoren
MELDUNG_STEUERPFLICHTIG = 'Steuerpflichtige Verträge: Saldovortrag folgt mit 4f-5.'
_HOECHSTBETRAG = Decimal('10000000000')    # numeric(12,2)
_REFERENZ_MAX = 60
_CENT = Decimal('0.01')
_NULL = Decimal('0.00')


class SaldovortragBereitsVorhanden(ValidationError):
    """Fuer den Vertrag existiert bereits ein aktiver Saldovortrag (hoechstens einer je Vertrag)."""

    def __init__(self, sollstellung):
        self.sollstellung = sollstellung
        super().__init__(
            f'Für diesen Vertrag existiert bereits ein Saldovortrag zum {sollstellung.periode:%d.%m.%Y} '
            f'(OPOS-Nr. {sollstellung.opos_nr}). Zum Ändern zuerst stornieren und neu anlegen.'
        )


# ---------------------------------------------------------------------------
# Eingaben normalisieren
# ---------------------------------------------------------------------------

def _betrag(wert, name: str) -> Decimal:
    """Decimal >= 0 mit hoechstens zwei Nachkommastellen; float ist verboten, leer/None gilt als 0."""
    if wert is None or (isinstance(wert, str) and not wert.strip()):
        return _NULL
    try:
        betrag = ss_service._dezimal(wert, name)
        if not betrag.is_finite() or betrag != betrag.quantize(_CENT):
            raise ValidationError(f'{name}: Beträge dürfen höchstens zwei Nachkommastellen haben.')
    except ArithmeticError:     # z. B. 'abc', '1e400'
        raise ValidationError(f'{name}: kein gültiger Betrag.')
    if betrag < 0:
        raise ValidationError(f'{name}: Der Betrag darf nicht negativ sein (Guthaben-Vorträge gibt es nicht).')
    if betrag >= _HOECHSTBETRAG:
        raise ValidationError(f'{name}: Der Betrag ist zu groß.')
    return betrag.quantize(_CENT)


def _pruefe_stichtag(stichtag) -> date:
    if not isinstance(stichtag, date):
        raise ValidationError('stichtag: ein Datum ist erforderlich.')
    if stichtag.day != 1:
        raise ValidationError('Der Stichtag muss ein Monatserster sein.')
    return stichtag


def _pruefe_referenz(referenz) -> str:
    referenz = (referenz or '').strip()
    if len(referenz) > _REFERENZ_MAX:
        raise ValidationError(f'Die Referenz darf höchstens {_REFERENZ_MAX} Zeichen lang sein.')
    return referenz


# ---------------------------------------------------------------------------
# Planung (nur lesend)
# ---------------------------------------------------------------------------

@dataclass
class MietSaldovortragPlan:
    """Ergebnis von ``plane_miet_saldovortrag`` — alles, was die Anlage zum Schreiben braucht."""
    mietvertrag: object
    objekt: object
    personenkonto: object
    wirtschaftsjahr: object
    stichtag: date
    buchungsmethode: str                       # 'soll' | 'ist'
    betrag_miete: Decimal
    betrag_nk: Decimal
    ba_vortrag: Optional[object]               # BA 99 (nur Soll)
    gegenkonto: Optional[object]               # Konto 90080 (nur Soll)
    positionen: list = field(default_factory=list)   # [(ba_nr, Betrag, Buchungsart, Erloeskonto)]

    @property
    def summe(self) -> Decimal:
        return self.betrag_miete + self.betrag_nk

    def standardtext(self) -> str:
        return ss_service.saldovortrag_text(self.stichtag, self.mietvertrag.vertragsnummer)

    def buchungstext(self, ba_nr: str, text: str = '') -> str:
        return f'{text.strip() or self.standardtext()} — {ss_service.ba_text(ba_nr)}'

    def als_dict(self, text: str = '') -> dict:
        """Vorschau (Decimal-/date-Werte; die REST-Schicht serialisiert)."""
        soll = self.buchungsmethode == 'soll'
        hinweise = [
            'Der Saldovortrag ist nicht mahnbar, wird nicht verzinst und nicht per Lastschrift eingezogen.',
            'Korrektur nur per Storno (solange keine Zahlung zugeordnet ist) und Neuanlage.',
        ]
        hinweise.insert(0, (
            f'Soll-Methode: je Position eine Buchung Personenkonto an {KONTO_SALDENVORTRAG} (BA {BA_SALDOVORTRAG}), '
            'ohne Steuerschlüssel; die Zahlung bucht nur den Kopf.' if soll else
            'Ist-Methode: keine Hauptbuchbuchung; der steuerfreie Erlös (§ 4 Nr. 12 UStG) wird erst bei der Zahlung gebucht.'
        ))
        return {
            'mietvertrag_id': self.mietvertrag.id,
            'vertragsnummer': self.mietvertrag.vertragsnummer,
            'objekt_id': self.objekt.id,
            'stichtag': self.stichtag,
            'buchungsmethode': self.buchungsmethode,
            'variante': self.buchungsmethode,
            'betrag_miete': self.betrag_miete,
            'betrag_nk': self.betrag_nk,
            'summe': self.summe,
            'positionen': [
                {'ba_nr': ba_nr, 'bezeichnung': ss_service.ba_text(ba_nr), 'betrag': betrag,
                 'erloeskonto_nr': konto.kontonummer}
                for ba_nr, betrag, _ba, konto in self.positionen
            ],
            'buchungszeilen': [
                {'soll': 'Personenkonto', 'haben': KONTO_SALDENVORTRAG, 'betrag': betrag,
                 'buchungsart': BA_SALDOVORTRAG, 'steuer_kz': '', 'buchungsdatum': self.stichtag,
                 'text': self.buchungstext(ba_nr, text)}
                for ba_nr, betrag, _ba, _konto in self.positionen
            ] if soll else [],
            'saldo_nach_vortrag': -self.summe,
            'hinweise': hinweise,
        }


def _pruefe_vertrag_steuerfrei(mietvertrag) -> None:
    if mietvertrag.umsatzsteuer_option:
        raise ValidationError(MELDUNG_STEUERPFLICHTIG)


def _hole_personenkonto(mietvertrag):
    from apps.konten.models import Personenkonto

    personenkonto = Personenkonto.objects.filter(mietvertrag=mietvertrag).first()
    if personenkonto is None:
        raise ValidationError(
            f'Für den Vertrag {mietvertrag.vertragsnummer} existiert kein Mieterkonto '
            '(Management-Command mieterkonten_nachziehen).'
        )
    return personenkonto


def _pruefe_keine_aeltere_historie(mietvertrag, stichtag: date) -> None:
    """Kein aktiver Saldovortrag und keine aktive Miet-Sollstellung mit Periode vor dem Stichtag."""
    from apps.buchhaltung.models import MietSollstellung

    vorhanden = MietSollstellung.objects.filter(
        mietvertrag=mietvertrag, typ=TYP_SALDOVORTRAG, storniert_am__isnull=True,
    ).first()
    if vorhanden is not None:
        raise SaldovortragBereitsVorhanden(vorhanden)
    miete = MietSollstellung.objects.filter(
        mietvertrag=mietvertrag, typ=TYP_MIETE, storniert_am__isnull=True, periode__lt=stichtag,
    ).order_by('periode').first()
    if miete is not None:
        raise ValidationError(
            f'Für den Vertrag existiert bereits eine Miet-Sollstellung vor dem Stichtag '
            f'({miete.periode:%m/%Y}, OPOS-Nr. {miete.opos_nr}). Ein Saldovortrag ist nur ohne '
            'Miet-Sollstellung vor dem Stichtag möglich — zuerst diese Sollstellungen stornieren.'
        )


def _buchungsart(nr: str, bezeichnung: str):
    from apps.buchhaltung.models import Buchungsart

    ba = Buchungsart.objects.filter(nr=nr).first()
    if ba is None:
        raise ValidationError(f'Buchungsart {nr} ({bezeichnung}) fehlt (Datenmigration nicht gelaufen?).')
    return ba


def _loese_positionen_auf(methode: str, wj, betrag_miete: Decimal, betrag_nk: Decimal) -> list:
    """[(ba_nr, Betrag, Buchungsart, Konto)] — Ist: Erloeskonto der BA (41500/41600), Soll: 90080."""
    positionen = []
    for ba_nr, betrag in ((BA_MIETE, betrag_miete), (BA_NKVZ, betrag_nk)):
        if betrag <= 0:
            continue
        ba = _buchungsart(ba_nr, ss_service.ba_text(ba_nr))
        if methode == 'soll':
            konto = ss_service._konto_im_wj(wj, KONTO_SALDENVORTRAG, 'Saldenvorträge Debitoren')
        else:
            if not ba.erloeskonto_default_nr:
                raise ValidationError(f'Für Buchungsart {ba_nr} ist kein Standard-Erlöskonto hinterlegt.')
            konto = ss_service._konto_im_wj(wj, ba.erloeskonto_default_nr, f'Erlöse {ss_service.ba_text(ba_nr)}')
        positionen.append((ba_nr, betrag, ba, konto))
    return positionen


def plane_miet_saldovortrag(mietvertrag, stichtag, betrag_miete, betrag_nk=0) -> MietSaldovortragPlan:
    """Prueft einen Saldovortrag und loest die Konten auf, ohne etwas zu schreiben (Vorschau + Basis der Anlage).

    Pruefungen: Objekt ZH/SEV; Vertrag ohne Umsatzsteuer-Option; Mieterkonto vorhanden; Stichtag Monatserster
    und Wirtschaftsjahr des Stichtags vorhanden/offen (``pruefe_periode_fuer_objekt``); Vertragsbeginn vor
    dem Stichtag; kein aktiver Saldovortrag; keine aktive Miet-Sollstellung vor dem Stichtag; Betraege
    Decimal >= 0 mit hoechstens zwei Nachkommastellen, Summe > 0 (Nebenkosten optional); Konten (Ist 41500/41600,
    Soll 90080) im Wirtschaftsjahr des Stichtags; Buchungsarten 015/016 (und Soll: 99/098) vorhanden.
    Beendete Vertraege sind zugelassen. Jede Verletzung ist ein ``ValidationError``.
    """
    stichtag = _pruefe_stichtag(stichtag)
    objekt = mietvertrag.einheit.objekt
    if objekt.objekt_typ not in ss_service.MIETOBJEKT_TYPEN:
        raise ValidationError('Miet-Saldovorträge gibt es nur für ZH- und SEV-Objekte (nicht für WEG).')
    _pruefe_vertrag_steuerfrei(mietvertrag)
    personenkonto = _hole_personenkonto(mietvertrag)
    wj = ss_service.pruefe_periode_fuer_objekt(objekt, stichtag)
    if mietvertrag.beginn >= stichtag:
        raise ValidationError(
            f'Der Vertragsbeginn ({mietvertrag.beginn:%d.%m.%Y}) muss vor dem Stichtag '
            f'({stichtag:%d.%m.%Y}) liegen.'
        )
    _pruefe_keine_aeltere_historie(mietvertrag, stichtag)

    betrag_miete = _betrag(betrag_miete, 'betrag_miete')
    betrag_nk = _betrag(betrag_nk, 'betrag_nk')
    if betrag_miete + betrag_nk <= 0:
        raise ValidationError('Die Summe aus Miete und Nebenkosten muss größer als 0 sein.')

    methode = ss_service.buchungsmethode_des_objekts(objekt)
    ba_vortrag = gegenkonto = None
    if methode == 'soll':
        ba_vortrag = _buchungsart(BA_SALDOVORTRAG, 'Saldovortrag')
        _buchungsart(BA_STORNO, 'Storno')
        gegenkonto = ss_service._konto_im_wj(wj, KONTO_SALDENVORTRAG, 'Saldenvorträge Debitoren')
    positionen = _loese_positionen_auf(methode, wj, betrag_miete, betrag_nk)
    return MietSaldovortragPlan(
        mietvertrag=mietvertrag, objekt=objekt, personenkonto=personenkonto, wirtschaftsjahr=wj,
        stichtag=stichtag, buchungsmethode=methode, betrag_miete=betrag_miete, betrag_nk=betrag_nk,
        ba_vortrag=ba_vortrag, gegenkonto=gegenkonto, positionen=positionen,
    )


# ---------------------------------------------------------------------------
# Anlage
# ---------------------------------------------------------------------------

def _schreibe_kopf(plan: MietSaldovortragPlan, user, referenz: str):
    from apps.buchhaltung.models import MietSollstellung, MietSollstellungPosition
    from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr

    objekt, stichtag = plan.objekt, plan.stichtag
    ss = MietSollstellung.objects.create(
        objekt=objekt, mietvertrag=plan.mietvertrag, personenkonto=plan.personenkonto, lauf=None,
        typ=TYP_SALDOVORTRAG, periode=stichtag, leistung_von=stichtag, leistung_bis=stichtag,
        tage_anteil=0, tage_monat=ss_service.monatsende(stichtag).day,
        faellig_am=stichtag, opos_nr=naechste_opos_nr(objekt),
        umsatzsteuer_option=False, ust_satz=Decimal('0.00'),
        objekt_ust_pflichtig=objekt.umsatzsteuer_pflichtig, versteuerung_objekt=objekt.versteuerung,
        buchungsmethode=plan.buchungsmethode,
        kaltmiete_monat=_NULL, nk_monat=_NULL,
        summe_netto=plan.summe, summe_ust=_NULL, summe_brutto=plan.summe,
        ist_betrag=_NULL, status_cached='offen', erstellt_von=user, vortrag_referenz=referenz,
    )
    for _ba_nr, betrag, ba, konto in plan.positionen:
        MietSollstellungPosition.objects.create(
            sollstellung=ss, ba=ba, erloeskonto=konto, ust_konto=None,
            netto=betrag, ust_satz=None, ust_betrag=_NULL, brutto=betrag,
        )
    return ss


def _buche_vortrag_soll(ss, plan: MietSaldovortragPlan, user, text: str) -> list:
    """Soll-Methode: je Position "Personenkonto an 90080" (BA 99), ohne Steuerschluessel, festgeschrieben."""
    from apps.buchhaltung.models import Buchung

    return [
        Buchung.objects.create(
            objekt=plan.objekt, buchungsart=plan.ba_vortrag, betrag=betrag,
            soll_konto=None, haben_konto=plan.gegenkonto, personenkonto=plan.personenkonto,
            belegnr=ss.opos_nr, buchungsdatum=plan.stichtag, belegdatum=plan.stichtag,
            buchungstext=plan.buchungstext(ba_nr, text), wirtschaftsjahr=plan.wirtschaftsjahr,
            status='festgeschrieben', erstellt_von=user,
            miet_sollstellung=ss, steuer_kz='', ust_satz=None,
        )
        for ba_nr, betrag, _ba, _konto in plan.positionen
    ]


def _sperre_vertrag(mietvertrag):
    """Sperrreihenfolge wie im Zahlungs-Service: erst Personenkonto, dann Mietvertrag; liefert den frischen Vertrag."""
    from apps.konten.models import Personenkonto
    from apps.personen.models import Mietvertrag

    list(Personenkonto.objects.select_for_update(of=('self',)).filter(mietvertrag_id=mietvertrag.pk))
    return (
        Mietvertrag.objects.select_for_update(of=('self',))
        .select_related('einheit__objekt').get(pk=mietvertrag.pk)
    )


@transaction.atomic
def lege_miet_saldovortrag_an(mietvertrag, stichtag, betrag_miete, betrag_nk, user, *,
                              referenz: str = '', text: str = ''):
    """Legt den Saldovortrag eines Vertrags an (Kopf + Positionen [+ Buchungen der Soll-Methode]).

    Atomar; Sperren: Personenkonto, dann Mietvertrag (serialisiert parallele Anlagen). Hoechstens ein aktiver
    Saldovortrag je Vertrag (zusaetzlich DB-Constraint ``uniq_miet_ss_saldovortrag_aktiv``). ``referenz``:
    Altsystem-Beleg/-Stand (max. 60 Zeichen); ``text``: optionaler Buchungstext (Soll-Methode, sonst
    'Saldovortrag zum TT.MM.JJJJ <Vertrag> — Miete|Nebenkostenvorauszahlung').
    Pruefungen siehe ``plane_miet_saldovortrag``. Rueckgabe: die ``MietSollstellung``.
    """
    if user is None:
        raise ValidationError('Für den Saldovortrag ist ein Benutzer (Ersteller) erforderlich.')
    referenz = _pruefe_referenz(referenz)
    mietvertrag = _sperre_vertrag(mietvertrag)
    plan = plane_miet_saldovortrag(mietvertrag, stichtag, betrag_miete, betrag_nk)
    try:
        with transaction.atomic():      # Savepoint: ein Constraint-Verstoss laesst die aeussere Transaktion intakt
            ss = _schreibe_kopf(plan, user, referenz)
    except IntegrityError:
        # Letzte Sicherung (parallele Anlage trotz Sperre): hoechstens ein aktiver Saldovortrag je Vertrag.
        from apps.buchhaltung.models import MietSollstellung
        vorhanden = MietSollstellung.objects.filter(
            mietvertrag=mietvertrag, typ=TYP_SALDOVORTRAG, storniert_am__isnull=True,
        ).first()
        if vorhanden is not None:
            raise SaldovortragBereitsVorhanden(vorhanden)
        raise
    if plan.buchungsmethode == 'soll':
        _buche_vortrag_soll(ss, plan, user, text or '')
    return ss


# ---------------------------------------------------------------------------
# Abstimmung (Kontrollsummen je Objekt)
# ---------------------------------------------------------------------------

def abstimmung_miet_saldovortraege(objekt=None) -> dict:
    """Kontrollsummen der aktiven Saldovortraege (je Objekt oder gesamt), Decimal-Werte.

    ``anzahl``, ``summe_miete`` (Position 015), ``summe_nk`` (016), ``summe_gesamt``. Fuer Soll-Objekte
    zusaetzlich ``summe_buchungen_90080`` (Haben-Buchungen auf 90080 aus Vortraegen ohne Storno) und
    ``abweichung`` (muss 0 sein); bei Ist-Objekten (keine Hauptbuchbuchung) beide ``None``.
    """
    from django.db.models import Sum

    from apps.buchhaltung.models import Buchung, MietSollstellung, MietSollstellungPosition

    aktiv = MietSollstellung.objects.filter(typ=TYP_SALDOVORTRAG, storniert_am__isnull=True)
    if objekt is not None:
        aktiv = aktiv.filter(objekt=objekt)

    def summe(qs, feld):
        return qs.aggregate(s=Sum(feld))['s'] or _NULL

    positionen = MietSollstellungPosition.objects.filter(sollstellung__in=aktiv)
    miete = summe(positionen.filter(ba__nr=BA_MIETE), 'brutto')
    nk = summe(positionen.filter(ba__nr=BA_NKVZ), 'brutto')
    gesamt = summe(aktiv, 'summe_brutto')
    soll_vortraege = aktiv.filter(buchungsmethode='soll')
    if objekt is not None and ss_service.buchungsmethode_des_objekts(objekt) != 'soll':
        buchungen_90080 = abweichung = None
    else:
        buchungen_90080 = summe(Buchung.objects.filter(
            miet_sollstellung__in=soll_vortraege, storno_von__isnull=True,
            haben_konto__kontonummer=KONTO_SALDENVORTRAG,
        ), 'betrag')
        abweichung = buchungen_90080 - summe(soll_vortraege, 'summe_brutto')
    return {
        'anzahl': aktiv.count(), 'summe_miete': miete, 'summe_nk': nk, 'summe_gesamt': gesamt,
        'summe_buchungen_90080': buchungen_90080, 'abweichung': abweichung,
    }
