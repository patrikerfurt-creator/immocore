"""
Mietkaution ZH/SEV (Stufe 4f-8a, § 551 BGB) — Nebenbuch je Vertrag, Sammelkonto 1650 im Hauptbuch. FINANZWIRKSAM.

Umfang 4f-8a (Backend-Kern): Stammdaten und Raten, Warnungen (§ 551), Eingang (Zahlung des Mieters), Eroeffnungsbestand
(Altuebernahme), Storno (nur Fehlbuchung/Fehlzuordnung; Rueckueberweisung = Rueckzahlung in 8b), Bestand, Abstimmung (K1/K2), Kautionsliste. NICHT enthalten (8b/8c): Zinsen, Rueckzahlung, Verrechnung/
Einbehalt, Split Kaution + Miete, Erkennungssignal, Oberflaeche. Die Bewegungstypen zins/verrechnung/rueckzahlung existieren im
Modell, haben aber keinen Service-Pfad.

Aufbau (eine Funktion = eine Aufgabe):

* ``kaution_aktiv`` / ``pruefe_schalter``   Schalter ``settings.MIET_KAUTION_AKTIV`` (Standard AUS): sperrt ALLE schreibenden
                                            Funktionen (``MietKautionKonflikt``, REST 409); lesende bleiben offen.
* ``lege_kaution_an`` / ``aendere_kaution`` / ``setze_raten``   Stammdaten + Raten; ``Mietvertrag.kaution`` ist ein Spiegel
                                            von ``soll_betrag``.
* ``warnungen_551``                         nicht blockierende Hinweise (nur Wohnraum).
* ``vorschau_eingang`` / ``erfasse_eingang``   Zahlung des Mieters: Soll Bank-Sachkonto / Haben 1650 (BA 048).
* ``vorschau_eroeffnung`` / ``lege_eroeffnung_an``   Altbestand: Soll 90000 / Haben 1650 (BA 059), Pflichtbestaetigung.
* ``storniere_bewegung``                    Gegenbuchungen BA 098 (Eingang/Eroeffnung) bei Fehlbuchung/Fehlzuordnung; eine echte
                                            Rueckueberweisung an den Mieter ist eine Rueckzahlung (8b), kein Storno.
* ``bestand_am``, ``abstimmung_miet_kautionen`` (K1 Fehler / K2 Hinweis), ``kautionsliste`` + ``kautionsliste_csv``.

Buchungen auf 1650 haben NIE ein Personenkonto-Bein und keinen Steuerschluessel (Kaution ist nicht steuerbar); jede Buchung traegt
``miet_kaution_bewegung`` (Netz in ``Buchung.save`` siehe ``miet_kaution_sperre_service``). Mietsaldo, OP-Liste, Mahnwesen und
Lastschriftmengen bleiben unberuehrt (kein Sollstellungstyp 'kaution').

Konten: strikt im Wirtschaftsjahr des Buchungsdatums (fehlt eines: harter Fehler, nichts wird geschrieben); das Wirtschaftsjahr muss
offen sein. Es gibt keinen Sachkonten-Saldovortrag: der Bestand liegt ueber alle Wirtschaftsjahre im Nebenbuch, K1 vergleicht das
Hauptbuch 1650 ueber ALLE Wirtschaftsjahre des Objekts mit der Summe der Nebenbuch-Bestaende.

Invariante: der Bestandsverlauf (kumulierte Summe nach Datum) wird an keinem Datum negativ. Sperrreihenfolge: Objektzeile ->
MietKaution -> Kontoumsatz (-> Bewegung); alles in ``transaction.atomic``.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services.miet_kaution_sperre_service import KONTO_KAUTION

D = Decimal
_CENT = D('0.01')
_NULL = D('0.00')
_HOECHSTBETRAG = D('10000000000')          # numeric(12,2)

BA_EINGANG = '048'                          # KAUT-EIN
BA_EROEFFNUNG = '059'                       # KAUT-EB
BA_STORNO = '098'                           # STO
KONTO_SALDENVORTRAG_SACHKONTEN = '90000'    # Gegenkonto des Eroeffnungsbestands (Saldenvortraege Sachkonten)
VORSCHLAG = 'vorschlag'                     # lege_kaution_an(raten=VORSCHLAG): 3-Raten-Vorschlag verwenden

# Kontoumsatz-Status, in denen ein Umsatz noch gebucht werden darf (wie bei Mietzahlung und Finanzamt-Zahlung).
KONTOUMSATZ_OFFEN = ('importiert', 'erkannt', 'vorschlag', 'unklar')

ZAHLSTATUS = ('keine', 'teilweise', 'vollstaendig', 'ueberzahlt')

MSG_SCHALTER_AUS = (
    'Die Mietkaution ist noch nicht freigegeben (Schalter MIET_KAUTION_AKTIV ist ausgeschaltet; Einschalten erst nach '
    'Klärung mit Rechtsanwalt/Steuerberater). Lesen und Vorschau sind möglich, Buchen und Ändern nicht.'
)
MSG_RUECKZAHLUNG_8B = (
    'Die Rückzahlung der Kaution (Ausgang an den Mieter) kommt erst in Stufe 4f-8b und ist hier noch nicht möglich.'
)
MSG_SPLIT_8B = (
    'Die Aufteilung einer Überweisung (z. B. Kaution + Miete) ist erst in Stufe 4f-8b möglich; '
    'bitte den Betrag des Kontoumsatzes nicht ändern.'
)
BESTAETIGUNG_EROEFFNUNG = (
    'Ich bestätige: Der Betrag entspricht dem tatsächlich vom Mieter geleisteten und noch treuhänderisch verwahrten '
    'Kautionsbestand zum Stichtag (abgeglichen mit Altsystem und Bank). Die Gegenbuchung erfolgt auf '
    f'{KONTO_SALDENVORTRAG_SACHKONTEN} (Saldenvorträge Sachkonten); es wird kein Geldeingang gebucht.'
)


# ---------------------------------------------------------------------------
# Fehler, Schalter
# ---------------------------------------------------------------------------

class MietKautionKonflikt(ValidationError):
    """Zustandskonflikt (REST 409): Schalter aus, veraltete Vorschau, bereits storniert, Kaution/Eroeffnung schon vorhanden."""


def kaution_aktiv() -> bool:
    """True, wenn schreibende Mietkaution-Funktionen erlaubt sind (``settings.MIET_KAUTION_AKTIV``, Standard False)."""
    return bool(getattr(settings, 'MIET_KAUTION_AKTIV', False))


def pruefe_schalter() -> None:
    """Wirft ``MietKautionKonflikt`` (409), solange der Schalter ``MIET_KAUTION_AKTIV`` ausgeschaltet ist."""
    if not kaution_aktiv():
        raise MietKautionKonflikt(MSG_SCHALTER_AUS)


# ---------------------------------------------------------------------------
# Eingaben normalisieren
# ---------------------------------------------------------------------------

def _betrag(wert, name: str, minimum_null_erlaubt: bool = False) -> Decimal:
    """Decimal mit hoechstens zwei Nachkommastellen, > 0 (oder >= 0); float ist verboten."""
    if isinstance(wert, float):
        raise TypeError(f'{name}: float ist nicht erlaubt (Decimal verwenden).')
    if wert is None or (isinstance(wert, str) and not wert.strip()):
        raise ValidationError(f'{name}: ein Betrag ist erforderlich.')
    try:
        betrag = wert if isinstance(wert, Decimal) else D(str(wert).strip())
        if not betrag.is_finite() or betrag != betrag.quantize(_CENT):
            raise ValidationError(f'{name}: Beträge dürfen höchstens zwei Nachkommastellen haben.')
    except ArithmeticError:
        raise ValidationError(f'{name}: kein gültiger Betrag.')
    if betrag < 0 or (betrag == 0 and not minimum_null_erlaubt):
        raise ValidationError(f'{name}: Der Betrag muss größer als 0 sein.' if not minimum_null_erlaubt
                              else f'{name}: Der Betrag darf nicht negativ sein.')
    if betrag >= _HOECHSTBETRAG:
        raise ValidationError(f'{name}: Der Betrag ist zu groß.')
    return betrag.quantize(_CENT)


def _datum(wert, name: str) -> date:
    if isinstance(wert, datetime):
        return wert.date()
    if not isinstance(wert, date):
        raise ValidationError(f'{name}: ein Datum ist erforderlich.')
    return wert


def _text(wert) -> str:
    return wert.strip() if isinstance(wert, str) else ''


def _pflicht_grund(grund, zweck: str) -> str:
    grund = _text(grund)
    if not grund:
        raise ValidationError(f'Für {zweck} ist eine Begründung erforderlich.')
    return grund


def _normalisiere_iban(iban) -> str:
    return ''.join((iban or '').split()).upper()


def _heute() -> date:
    return ss_service._heute()


def _pruefe_miet_objekt(objekt) -> None:
    if objekt.objekt_typ not in ss_service.MIETOBJEKT_TYPEN:
        raise ValidationError('Mietkautionen gibt es nur für ZH- und SEV-Objekte (nicht für WEG).')


# ---------------------------------------------------------------------------
# Sperren (Reihenfolge: Objekt -> MietKaution -> Kontoumsatz)
# ---------------------------------------------------------------------------

def _sperre_objekt(objekt_id):
    """Sperrt die Objektzeile (FOR NO KEY UPDATE, wie bei Voranmeldung/Finanzamt-Zahlung)."""
    from apps.objekte.models import Objekt

    return Objekt.objects.select_for_update(no_key=True).get(pk=objekt_id)


def _sperre_kaution(kaution_id):
    from apps.buchhaltung.models import MietKaution

    return (
        MietKaution.objects.select_for_update(of=('self',))
        .select_related('objekt', 'mietvertrag__einheit', 'mietvertrag__mieter', 'anlage_bank_sachkonto')
        .get(pk=kaution_id)
    )


def _sperre_kontoumsatz(kontoumsatz_id):
    from apps.buchhaltung.models import Kontoumsatz

    return Kontoumsatz.objects.select_for_update(of=('self',)).select_related('objekt', 'bankkonto').get(pk=kontoumsatz_id)


def _objekt_id_der_kaution(kaution_id):
    """Objekt-ID der Kaution (ungesperrt gelesen, damit die Objektzeile VOR der Kaution gesperrt werden kann)."""
    from apps.buchhaltung.models import MietKaution

    return MietKaution.objects.values_list('objekt_id', flat=True).get(pk=kaution_id)


# ---------------------------------------------------------------------------
# Bestand
# ---------------------------------------------------------------------------

def bestand_am(kaution, datum: Optional[date] = None) -> Decimal:
    """Bestand der Kaution (Summe der Bewegungen) zum Datum (inklusive); ohne Datum der aktuelle Gesamtbestand."""
    from apps.buchhaltung.models import MietKautionBewegung

    qs = MietKautionBewegung.objects.filter(kaution=kaution)
    if datum is not None:
        qs = qs.filter(datum__lte=datum)
    return qs.aggregate(s=Sum('betrag'))['s'] or _NULL


def zahlstatus(soll_betrag: Decimal, bestand: Decimal) -> str:
    """'keine' | 'teilweise' | 'vollstaendig' | 'ueberzahlt' (Bestand gegen Soll-Betrag)."""
    if bestand <= 0:
        return 'keine'
    if bestand < soll_betrag:
        return 'teilweise'
    return 'vollstaendig' if bestand == soll_betrag else 'ueberzahlt'


def _erster_negativer_stichtag(ereignisse) -> Optional[date]:
    """Erstes Datum, an dem die kumulierte Summe der (datum, betrag)-Ereignisse negativ ist; sonst None (je Datum zusammengefasst)."""
    summe = _NULL
    je_datum: dict = {}
    for datum, betrag in ereignisse:
        je_datum[datum] = je_datum.get(datum, _NULL) + betrag
    for datum in sorted(je_datum):
        summe += je_datum[datum]
        if summe < 0:
            return datum
    return None


def _verlauf(kaution, zusaetzlich=()) -> list:
    from apps.buchhaltung.models import MietKautionBewegung

    ereignisse = list(MietKautionBewegung.objects.filter(kaution=kaution).values_list('datum', 'betrag'))
    return ereignisse + list(zusaetzlich)


def _pruefe_verlauf_nie_negativ(kaution, zusaetzlich=(), vorgang: str = 'Die Buchung') -> None:
    """Der Bestandsverlauf darf an keinem Datum negativ werden (auch nicht durch eine rueckwirkende Aenderung)."""
    datum = _erster_negativer_stichtag(_verlauf(kaution, zusaetzlich))
    if datum is not None:
        raise ValidationError(
            f'{vorgang} würde den Kautionsbestand zum {datum:%d.%m.%Y} negativ machen und ist deshalb nicht möglich '
            '(spätere Rückzahlung/Verrechnung/Zinsen zuerst prüfen).'
        )


# ---------------------------------------------------------------------------
# Stammdaten: Vorbelegung, Raten, Warnungen
# ---------------------------------------------------------------------------

def wohnraum_vorbelegung(mietvertrag) -> bool:
    """Vorbelegung ``wohnraum``: Einheit 'Wohnung' = ja, 'Gewerbe' = nein, sonst (Stellplatz/Sonstiges) = Vertrag ohne USt-Option."""
    typ = mietvertrag.einheit.einheit_typ
    if typ == 'Wohnung':
        return True
    if typ == 'Gewerbe':
        return False
    return not mietvertrag.umsatzsteuer_option


def _monat_plus(tag: date, monate: int) -> date:
    gesamt = tag.year * 12 + (tag.month - 1) + monate
    return date(gesamt // 12, gesamt % 12 + 1, 1)


def vorschlag_raten(soll_betrag, mietbeginn: date, anzahl: int = 3) -> list:
    """Vorschlag: ``anzahl`` (3) gleiche Raten (§ 551 Abs. 2 BGB): erste Rate am Mietbeginn, die weiteren zu den beiden folgenden
    Monatsersten; ein Rest-Cent geht in die erste Rate. ``[]`` bei Soll 0. Eine Liste von ``{'nr', 'faellig_am', 'betrag'}``."""
    soll = _betrag(soll_betrag, 'soll_betrag', minimum_null_erlaubt=True)
    if soll == 0 or anzahl < 1:
        return []
    teil = (soll / anzahl).quantize(_CENT, rounding=ROUND_HALF_UP)
    betraege = [teil] * anzahl
    betraege[0] += soll - sum(betraege, _NULL)
    termine = [mietbeginn] + [_monat_plus(mietbeginn, i) for i in range(1, anzahl)]
    return [{'nr': i + 1, 'faellig_am': termine[i], 'betrag': betraege[i]} for i in range(anzahl)]


def _normalisiere_raten(raten, soll: Decimal) -> list:
    """Raten pruefen und nach Faelligkeit nummerieren: je Rate Datum + Betrag > 0, Summe = Soll-Betrag. ``[]`` = keine Raten."""
    if not raten:
        return []
    ergebnis = []
    for rate in raten:
        try:
            faellig, betrag = rate['faellig_am'], rate['betrag']
        except (KeyError, TypeError):
            raise ValidationError('Jede Rate braucht faellig_am und betrag.')
        ergebnis.append((_datum(faellig, 'faellig_am'), _betrag(betrag, 'betrag der Rate')))
    ergebnis.sort(key=lambda r: r[0])
    summe = sum((b for _d, b in ergebnis), _NULL)
    if summe != soll:
        raise ValidationError(f'Die Summe der Raten ({summe} €) muss dem Soll-Betrag ({soll} €) entsprechen.')
    return [{'nr': i + 1, 'faellig_am': d, 'betrag': b} for i, (d, b) in enumerate(ergebnis)]


def warnungen_551(mietvertrag, soll_betrag, wohnraum: bool, anlageart: str, hat_anlagekonto: bool, raten) -> list:
    """Nicht blockierende Hinweise nach § 551 BGB, NUR bei Wohnraum; Liste von ``{'code', 'text'}``.

    * ``obergrenze``       Soll-Betrag > 3 Nettokaltmieten (Kaltmiete des Vertrags ohne Nebenkosten-Vorauszahlung/Anfangsmiete).
    * ``raten_anzahl``     mehr als 3 Raten.
    * ``raten_ungleich``   Raten, die sich um mehr als 0,02 € unterscheiden.
    * ``rate_vor_beginn``  erste Rate faellig vor Mietbeginn.
    * ``anlagekonto``      Barkaution ohne Anlagekonto (kein Bank-Sachkonto und keine IBAN).
    """
    if not wohnraum:
        return []
    warnungen = []
    soll = D(str(soll_betrag))
    kaltmiete = D(str(mietvertrag.kaltmiete))
    if soll > 3 * kaltmiete:
        warnungen.append({
            'code': 'obergrenze',
            'text': f'Die Kaution ({soll} €) übersteigt drei Nettokaltmieten ({3 * kaltmiete} €); '
                    'bei Wohnraum ist das nach § 551 Abs. 1 BGB unzulässig (ohne Nebenkosten-Vorauszahlung gerechnet).',
        })
    liste = [(r['faellig_am'], D(str(r['betrag']))) for r in (raten or [])]
    if len(liste) > 3:
        warnungen.append({'code': 'raten_anzahl', 'text': f'{len(liste)} Raten: Der Mieter darf die Kaution in bis zu drei Raten zahlen (§ 551 Abs. 2 BGB).'})
    if liste and max(b for _d, b in liste) - min(b for _d, b in liste) > D('0.02'):
        warnungen.append({'code': 'raten_ungleich', 'text': 'Die Raten sind nicht gleich hoch (§ 551 Abs. 2 BGB: gleiche monatliche Teilzahlungen).'})
    if liste and min(d for d, _b in liste) < mietvertrag.beginn:
        warnungen.append({
            'code': 'rate_vor_beginn',
            'text': f'Die erste Rate ist vor Mietbeginn ({mietvertrag.beginn:%d.%m.%Y}) fällig; sie darf erst zu Beginn des Mietverhältnisses fällig sein.',
        })
    if anlageart in ('bar_treuhand_sammel', 'bar_einzelkonto') and not hat_anlagekonto:
        warnungen.append({
            'code': 'anlagekonto',
            'text': 'Barkaution ohne Anlagekonto: Der Vermieter muss die Kaution getrennt von seinem Vermögen anlegen (§ 551 Abs. 3 BGB).',
        })
    return warnungen


KONTO_KASSE = '16000'


def ist_geldkonto(konto) -> bool:
    """Positivliste der Geldkonten fuer Kautionen: Bank-Sachkonten 18xxx (inkl. 18100 Kautionskonto) und 16000 Kasse.
    Alles andere (90000, Erloes-, USt-Konten, 1650, ...) ist KEIN Geldkonto."""
    nr = konto.kontonummer
    return nr == KONTO_KASSE or (len(nr) == 5 and nr.isdigit() and nr.startswith('18'))


def _pruefe_geldkonto(konto, wozu: str) -> None:
    if not ist_geldkonto(konto):
        raise ValidationError(
            f'Das Konto {konto.kontonummer} ({konto.kontoname}) kann nicht als {wozu} dienen: erlaubt sind nur Bank-Sachkonten (18xxx) '
            f'und die Kasse ({KONTO_KASSE}).'
        )


def _anlage_felder(objekt, anlageart, anlage_bank_sachkonto, anlage_iban, anlage_institut, anlage_kontonr_text) -> dict:
    """Gepruefte und normalisierte Anlagefelder: Anlageart gueltig, Anlage-Sachkonto gehoert zum Objekt und steht auf der Positivliste der Geldkonten."""
    from apps.buchhaltung.models import MietKaution

    if anlageart not in dict(MietKaution.ANLAGEART_CHOICES):
        raise ValidationError(f'Unbekannte Anlageart „{anlageart}“.')
    iban = _normalisiere_iban(anlage_iban)
    if len(iban) > 34:
        raise ValidationError('anlage_iban: höchstens 34 Zeichen.')
    if anlage_bank_sachkonto is not None:
        wj = anlage_bank_sachkonto.wirtschaftsjahr
        if wj is None or wj.objekt_id != objekt.pk:
            raise ValidationError('Das Bank-Sachkonto der Anlage gehört nicht zum Objekt.')
        _pruefe_geldkonto(anlage_bank_sachkonto, 'Anlagekonto der Kaution')
    institut, kontonr = _text(anlage_institut), _text(anlage_kontonr_text)
    if len(institut) > 120:
        raise ValidationError('anlage_institut: höchstens 120 Zeichen.')
    if len(kontonr) > 60:
        raise ValidationError('anlage_kontonr_text: höchstens 60 Zeichen.')
    return {
        'anlageart': anlageart, 'anlage_bank_sachkonto': anlage_bank_sachkonto, 'anlage_iban': iban,
        'anlage_institut': institut, 'anlage_kontonr_text': kontonr,
    }


def _speichere_raten(kaution, raten: list) -> None:
    """Ersetzt die Raten der Kaution (Raten sind Vereinbarungsdaten, keine Buchungssaetze)."""
    from apps.buchhaltung.models import MietKautionRate

    MietKautionRate.objects.filter(kaution=kaution).delete()
    MietKautionRate.objects.bulk_create([
        MietKautionRate(kaution=kaution, nr=r['nr'], faellig_am=r['faellig_am'], betrag=r['betrag']) for r in raten
    ])


def _spiegele_soll(kaution) -> None:
    """``Mietvertrag.kaution`` = ``soll_betrag`` (Spiegel; per Update, damit der Mietvertrag sonst unberuehrt bleibt)."""
    from apps.personen.models import Mietvertrag

    Mietvertrag.objects.filter(pk=kaution.mietvertrag_id).update(kaution=kaution.soll_betrag)


def raten_der_kaution(kaution) -> list:
    return [{'nr': r.nr, 'faellig_am': r.faellig_am, 'betrag': r.betrag} for r in kaution.raten.all().order_by('nr')]


def warnungen_der_kaution(kaution) -> list:
    """``warnungen_551`` fuer eine angelegte Kaution (Zustand aus der Datenbank)."""
    hat_konto = bool(kaution.anlage_bank_sachkonto_id or kaution.anlage_iban)
    return warnungen_551(
        kaution.mietvertrag, kaution.soll_betrag, kaution.wohnraum, kaution.anlageart, hat_konto, raten_der_kaution(kaution),
    )


@transaction.atomic
def lege_kaution_an(mietvertrag, user, *, soll_betrag=None, wohnraum: Optional[bool] = None,
                    anlageart: str = 'bar_treuhand_sammel', anlage_bank_sachkonto=None, anlage_iban: str = '',
                    anlage_institut: str = '', anlage_kontonr_text: str = '', raten=None):
    """Legt die Mietkaution eines Vertrags an (Stammdaten + Raten); ``Mietvertrag.kaution`` wird auf den Soll-Betrag gespiegelt.

    ``soll_betrag`` > 0 (Default: ``Mietvertrag.kaution``). ``wohnraum`` Default: ``wohnraum_vorbelegung``. ``raten``: ``None`` = keine,
    ``VORSCHLAG`` = 3-Raten-Vorschlag, sonst Liste ``{faellig_am, betrag}`` (Summe = Soll). Hoechstens eine Kaution je Vertrag
    (``MietKautionKonflikt``). Nur ZH/SEV. Schalter ``MIET_KAUTION_AKTIV``. Rueckgabe: die ``MietKaution``.
    """
    from apps.buchhaltung.models import MietKaution
    from apps.personen.models import Mietvertrag

    pruefe_schalter()
    if user is None:
        raise ValidationError('Für die Mietkaution ist ein Benutzer erforderlich.')
    vertrag = Mietvertrag.objects.select_related('einheit__objekt', 'mieter').get(pk=mietvertrag.pk)
    objekt = vertrag.einheit.objekt
    _pruefe_miet_objekt(objekt)
    _sperre_objekt(objekt.pk)
    Mietvertrag.objects.select_for_update(of=('self',), no_key=True).get(pk=vertrag.pk)
    if MietKaution.objects.filter(mietvertrag=vertrag).exists():
        raise MietKautionKonflikt('Für diesen Mietvertrag existiert bereits eine Mietkaution.')
    soll = _betrag(vertrag.kaution if soll_betrag is None else soll_betrag, 'soll_betrag')
    if wohnraum is None:
        wohnraum = wohnraum_vorbelegung(vertrag)
    anlage = _anlage_felder(objekt, anlageart, anlage_bank_sachkonto, anlage_iban, anlage_institut, anlage_kontonr_text)
    raten_liste = (
        vorschlag_raten(soll, vertrag.beginn) if raten == VORSCHLAG else _normalisiere_raten(raten, soll)
    )
    kaution = MietKaution.objects.create(
        mietvertrag=vertrag, objekt=objekt, soll_betrag=soll, wohnraum=bool(wohnraum), phase='laufend',
        erstellt_von=user, **anlage,
    )
    _speichere_raten(kaution, raten_liste)
    _spiegele_soll(kaution)
    return kaution


@transaction.atomic
def aendere_kaution(kaution, user, *, grund: str = '', raten=None, **felder):
    """Aendert Stammdaten der Kaution (nur Phase 'laufend').

    ``felder``: ``soll_betrag``, ``wohnraum``, ``anlageart``, ``anlage_bank_sachkonto``, ``anlage_iban``, ``anlage_institut``,
    ``anlage_kontonr_text`` (nur die uebergebenen werden geaendert). ``raten``: ``None`` = unveraendert, sonst die neue Liste.

    Soll-Betrag: nach der ersten Bewegung nur mit Pflicht-``grund`` (wird gespeichert) und nie unter den Bestand; bestehende Raten
    muessen bei geaendertem Soll-Betrag neu angegeben werden (Summe = Soll). Eine nicht-bare Anlageart ist mit Bestand > 0 nicht
    moeglich. ``Mietvertrag.kaution`` wird gespiegelt. Schalter ``MIET_KAUTION_AKTIV``. Rueckgabe: die ``MietKaution``.
    """
    pruefe_schalter()
    erlaubt = {'soll_betrag', 'wohnraum', 'anlageart', 'anlage_bank_sachkonto', 'anlage_iban', 'anlage_institut', 'anlage_kontonr_text'}
    unbekannt = set(felder) - erlaubt
    if unbekannt:
        raise ValidationError(f'Unbekannte Felder: {", ".join(sorted(unbekannt))}.')
    _sperre_objekt(_objekt_id_der_kaution(kaution.pk))
    k = _sperre_kaution(kaution.pk)
    if k.phase != 'laufend':
        raise ValidationError('Die Stammdaten einer Kaution können nur im laufenden Mietverhältnis geändert werden.')
    bestand = bestand_am(k)
    hat_bewegungen = k.bewegungen.exists()

    neu_soll = k.soll_betrag
    if 'soll_betrag' in felder:
        neu_soll = _betrag(felder['soll_betrag'], 'soll_betrag')
    if neu_soll != k.soll_betrag:
        if hat_bewegungen:
            k.soll_aenderung_grund = _pflicht_grund(grund, 'die Änderung des Soll-Betrags nach der ersten Bewegung')
        if neu_soll < bestand:
            raise ValidationError(f'Der Soll-Betrag ({neu_soll} €) darf nicht unter dem Bestand ({bestand} €) liegen.')
        vorhanden = raten_der_kaution(k)
        if vorhanden and raten is None:
            raise ValidationError('Der Soll-Betrag ändert sich: bitte die Raten neu angeben (Summe = Soll-Betrag).')
    anlage = _anlage_felder(
        k.objekt,
        felder.get('anlageart', k.anlageart),
        felder['anlage_bank_sachkonto'] if 'anlage_bank_sachkonto' in felder else k.anlage_bank_sachkonto,
        felder.get('anlage_iban', k.anlage_iban), felder.get('anlage_institut', k.anlage_institut),
        felder.get('anlage_kontonr_text', k.anlage_kontonr_text),
    )
    if bestand > 0 and anlage['anlageart'] not in k.BAR_ANLAGEARTEN:
        raise ValidationError('Mit vorhandenem Bestand ist nur eine Barkaution (Sammel-Treuhandkonto/Einzelkonto) möglich.')
    k.soll_betrag = neu_soll
    if 'wohnraum' in felder:
        k.wohnraum = bool(felder['wohnraum'])
    for name, wert in anlage.items():
        setattr(k, name, wert)
    k.save()
    if raten is not None:
        _speichere_raten(k, _normalisiere_raten(raten, k.soll_betrag))
    _spiegele_soll(k)
    return k


@transaction.atomic
def setze_raten(kaution, raten, user):
    """Ersetzt die Raten (Summe = Soll-Betrag); eine leere Liste entfernt alle Raten. Nur Phase 'laufend'. Schalter beachtet."""
    pruefe_schalter()
    _sperre_objekt(_objekt_id_der_kaution(kaution.pk))
    k = _sperre_kaution(kaution.pk)
    if k.phase != 'laufend':
        raise ValidationError('Die Raten können nur im laufenden Mietverhältnis geändert werden.')
    _speichere_raten(k, _normalisiere_raten(raten, k.soll_betrag))
    return k


# ---------------------------------------------------------------------------
# Hilfen fuer Buchungen
# ---------------------------------------------------------------------------

def _hash(daten: dict) -> str:
    return hashlib.sha256(json.dumps(daten, sort_keys=True, default=str).encode('utf-8')).hexdigest()


def _pruefe_hash(erwartet: Optional[str], aktuell: str, pflicht: bool) -> None:
    """Veralteter Hash = ``MietKautionKonflikt`` (409). ``pflicht``: ohne Hash ``ValidationError`` (zuerst die Vorschau abrufen)."""
    erwartet = _text(erwartet) if erwartet is not None else ''
    if not erwartet:
        if pflicht:
            raise ValidationError('vorschau_hash erforderlich (zuerst die Vorschau abrufen).')
        return
    if erwartet != aktuell:
        raise MietKautionKonflikt('Die Vorschau ist veraltet (Daten haben sich geändert) — bitte die Vorschau neu abrufen.')


def _belegnr(prefix: str, datum: date, bewegung) -> str:
    return f'{prefix}-{datum:%Y%m%d}-{str(bewegung.pk)[:8].upper()}'[:50]


def _vertragstext(kaution) -> str:
    mv = kaution.mietvertrag
    return f'{mv.vertragsnummer} {mv.mieter.name}'.strip()


def _legt_buchung_an(kaution, bewegung, wj, user, betrag: Decimal, soll, haben, ba, text: str, belegnr: str, datum: date,
                     verwendungszweck: str = '', storno_von=None):
    from apps.buchhaltung.models import Buchung

    return Buchung.objects.create(
        objekt=kaution.objekt, buchungsart=ba, betrag=betrag, soll_konto=soll, haben_konto=haben, personenkonto=None,
        belegnr=belegnr, buchungsdatum=datum, belegdatum=datum, buchungstext=text, verwendungszweck=verwendungszweck,
        wirtschaftsjahr=wj, wirtschaftsjahr_nr=wj.jahr, status='festgeschrieben', erstellt_von=user,
        steuer_kz='', ust_satz=None, miet_kaution_bewegung=bewegung, storno_von=storno_von,
    )


def _setze_kontoumsatz_verbucht(ku, buchung, user) -> None:
    ku.status = 'verbucht'
    ku.buchung = buchung
    ku.verbucht_am = timezone.now()
    ku.verbucht_von = user
    ku.save(update_fields=['status', 'buchung', 'verbucht_am', 'verbucht_von'])


def _buchungszeile(soll_konto, haben_konto, betrag, ba_nr, datum, text) -> dict:
    return {
        'soll': f'{soll_konto.kontonummer} {soll_konto.kontoname}', 'haben': f'{haben_konto.kontonummer} {haben_konto.kontoname}',
        'betrag': betrag, 'buchungsart': ba_nr, 'steuer_kz': '', 'buchungsdatum': datum, 'text': text,
    }


# ---------------------------------------------------------------------------
# Eingang (Zahlung des Mieters)
# ---------------------------------------------------------------------------

@dataclass
class _EingangPlan:
    kaution: object
    betrag: Decimal
    datum: date
    wj: object
    bank: object
    kautionskonto: object
    ba: object
    kontoumsatz: Optional[object]
    ohne_grund: str
    bestand: Decimal
    hinweise: list = field(default_factory=list)

    def hash(self) -> str:
        return _hash({
            'art': 'eingang', 'kaution': self.kaution.pk, 'soll': self.kaution.soll_betrag, 'bestand': self.bestand,
            'phase': self.kaution.phase, 'betrag': self.betrag, 'datum': self.datum,
            'ku': self.kontoumsatz.pk if self.kontoumsatz else '', 'ku_status': self.kontoumsatz.status if self.kontoumsatz else '',
            'bank': self.bank.pk, 'k1650': self.kautionskonto.pk, 'ohne_grund': self.ohne_grund,
        })

    @property
    def text(self) -> str:
        return f'Mietkaution Eingang {_vertragstext(self.kaution)}'

    def als_dict(self) -> dict:
        k = self.kaution
        nachher = self.bestand + self.betrag
        return {
            'kaution_id': k.pk, 'mietvertrag_id': k.mietvertrag_id, 'vertragsnummer': k.mietvertrag.vertragsnummer,
            'mieter_name': k.mietvertrag.mieter.name, 'soll_betrag': k.soll_betrag, 'bestand_vorher': self.bestand,
            'betrag': self.betrag, 'bestand_nachher': nachher, 'offen_nachher': max(_NULL, k.soll_betrag - nachher),
            'datum': self.datum, 'wirtschaftsjahr': self.wj.jahr,
            'kontoumsatz_id': self.kontoumsatz.pk if self.kontoumsatz else None,
            'ohne_kontoumsatz_grund': self.ohne_grund,
            'buchungszeilen': [_buchungszeile(self.bank, self.kautionskonto, self.betrag, BA_EINGANG, self.datum, self.text)],
            'hinweise': ['Kein Personenkonto-Bein, kein Steuerschlüssel: die Kaution ist nicht steuerbar und ändert weder den '
                         'Mietsaldo noch die Offene-Posten-Liste.'] + self.hinweise,
            'warnungen': warnungen_der_kaution(k),
            'vorschau_hash': self.hash(),
        }


def _kautionsbank_des_kontoumsatzes(kaution, ku, wj):
    """Bank-Sachkonto fuer einen Umsatz eines KAUTIONSKONTOS (IBAN-Zuordnung), strikt im Wirtschaftsjahr ``wj``; sonst None.

    * IBAN gehoert zu dieser Kaution und es ist ein Anlage-Sachkonto hinterlegt -> dieses Konto.
    * IBAN gehoert zu dieser Kaution, aber ohne Anlage-Sachkonto -> 400 (kein stilles Buchen auf 18000).
    * IBAN gehoert zur Anlage einer ANDEREN Kaution desselben Objekts -> 400 (W1: kein Fallback auf ``_ermittle_bank_sachkonto``).
    * sonst None (-> ``_ermittle_bank_sachkonto``).

    Hintergrund: ``_ermittle_bank_sachkonto`` kennt nur 18000/18911 (nach ``konto_typ`` des Bankkontos) und wuerde einen Umsatz des
    Kautionskontos (eigene IBAN) stillschweigend auf 18000 buchen.
    """
    from apps.buchhaltung.models import MietKaution

    if ku.bankkonto is None or not ku.bankkonto.iban:
        return None
    iban = _normalisiere_iban(ku.bankkonto.iban)
    if iban and _normalisiere_iban(kaution.anlage_iban) == iban:
        if kaution.anlage_bank_sachkonto_id is None:
            raise ValidationError(
                'Die IBAN des Kontoumsatzes ist als Anlagekonto dieser Kaution hinterlegt, aber ohne Bank-Sachkonto: '
                'bitte zuerst das Anlage-Sachkonto der Kaution setzen.'
            )
        from apps.buchhaltung.services.miet_zahlung_service import _konto_strikt

        return _konto_strikt(wj, kaution.anlage_bank_sachkonto.kontonummer, kaution.anlage_bank_sachkonto.kontoname or 'Kautionskonto')
    if iban and any(
        _normalisiere_iban(i) == iban
        for i in MietKaution.objects.filter(objekt_id=kaution.objekt_id).exclude(pk=kaution.pk).exclude(anlage_iban='')
        .values_list('anlage_iban', flat=True)
    ):
        raise ValidationError(
            'Die IBAN des Kontoumsatzes gehört zum Anlagekonto einer anderen Mietkaution dieses Objekts, nicht zu dieser Kaution.'
        )
    return None


def _loese_bank_auf(kaution, ku, bank_sachkonto, wj):
    """Geldkonto des Eingangs, strikt im Wirtschaftsjahr ``wj``.

    * Mit Kontoumsatz: das Konto wird aus dem Umsatz ermittelt (Kautionskonto-IBAN bzw. ``_ermittle_bank_sachkonto``); ein angegebenes
      ``bank_sachkonto`` muss None oder genau dieses Konto sein, sonst 400 (keine Uebersteuerung).
    * Ohne Kontoumsatz: ``bank_sachkonto`` ist Pflicht und muss auf der Positivliste der Geldkonten stehen (``ist_geldkonto``).
    """
    from apps.buchhaltung.services.ebanking_buchungs_service import _ermittle_bank_sachkonto
    from apps.buchhaltung.services.miet_zahlung_service import _konto_strikt

    if bank_sachkonto is not None:
        wjk = bank_sachkonto.wirtschaftsjahr
        if wjk is None or wjk.objekt_id != kaution.objekt_id:
            raise ValidationError('Das Bank-Sachkonto gehört nicht zum Objekt der Kaution.')
        _pruefe_geldkonto(bank_sachkonto, 'Bankkonto eines Kautionseingangs')
    if ku is None:
        if bank_sachkonto is None:
            raise ValidationError('Ohne Kontoumsatz ist ein Bank-Sachkonto (bank_sachkonto) erforderlich.')
        return _konto_strikt(wj, bank_sachkonto.kontonummer, bank_sachkonto.kontoname or 'Bank')
    bank = _kautionsbank_des_kontoumsatzes(kaution, ku, wj) or _ermittle_bank_sachkonto(ku)
    if bank is None or bank.wirtschaftsjahr_id != wj.pk:
        raise ValidationError(f'Kein Bank-Sachkonto (18xxx) im Wirtschaftsjahr {wj.jahr} des Umsatzdatums gefunden.')
    if bank_sachkonto is not None and bank_sachkonto.kontonummer != bank.kontonummer:
        raise ValidationError(
            f'Bei einem Kontoumsatz wird das Bankkonto aus dem Umsatz bestimmt ({bank.kontonummer}); '
            f'das angegebene Konto {bank_sachkonto.kontonummer} weicht ab und wird nicht übernommen.'
        )
    return bank


def _pruefe_kontoumsatz(kaution, ku) -> None:
    """Kontoumsatz unter Sperre: zum Objekt gehoerig, offen, Eingang, nicht anderweitig verbucht/verknuepft."""
    from apps.buchhaltung.models import MietKautionBewegung, MietZahlung, UStFinanzamtZahlung

    if (
        ku.status == 'verbucht'
        or MietZahlung.objects.filter(kontoumsatz=ku).exists()
        or UStFinanzamtZahlung.objects.filter(kontoumsatz=ku, status='aktiv').exists()
        or MietKautionBewegung.objects.filter(kontoumsatz=ku, storniert_am__isnull=True).exists()
    ):
        raise MietKautionKonflikt('Dieser Kontoumsatz ist bereits verbucht.')
    if ku.status not in KONTOUMSATZ_OFFEN:
        raise ValidationError(f'Der Kontoumsatz hat den Status „{ku.get_status_display()}“ und kann nicht als Kaution gebucht werden.')
    if ku.objekt_id is None or ku.objekt_id != kaution.objekt_id:
        raise ValidationError('Der Kontoumsatz gehört nicht zum Objekt der Kaution.')
    if ku.betrag < 0:
        raise ValidationError(MSG_RUECKZAHLUNG_8B)
    if ku.betrag == 0:
        raise ValidationError('Der Kontoumsatz hat den Betrag 0 — es gibt nichts zu buchen.')


def _plane_eingang(kaution, betrag, datum, ku, bank_sachkonto, ohne_grund) -> _EingangPlan:
    """Alle Pruefungen und die Kontenaufloesung eines Eingangs auf dem uebergebenen (ggf. gesperrten) Stand; schreibt nichts."""
    from apps.buchhaltung.services.miet_zahlung_service import _buchungsart, _konto_strikt, _offenes_wj

    _pruefe_miet_objekt(kaution.objekt)
    if kaution.phase != 'laufend':
        raise ValidationError('Ein Kautionseingang ist nur im laufenden Mietverhältnis möglich.')
    ohne_grund = _text(ohne_grund)
    if ku is not None:
        _pruefe_kontoumsatz(kaution, ku)
        if betrag is not None and _betrag(betrag, 'betrag') != ku.betrag:
            raise ValidationError(MSG_SPLIT_8B)
        betrag = ku.betrag
        if datum is not None and _datum(datum, 'datum') != ku.buchungsdatum:
            raise ValidationError('Bei einem Kontoumsatz gilt das Datum des Umsatzes.')
        datum = ku.buchungsdatum
        ohne_grund = ''
    else:
        betrag = _betrag(betrag, 'betrag')
        datum = _datum(datum, 'datum')
        if not ohne_grund:
            raise ValidationError('Ohne Kontoumsatz ist eine Begründung (ohne_kontoumsatz_grund) erforderlich.')
        if datum > _heute():
            raise ValidationError('Das Eingangsdatum darf nicht in der Zukunft liegen.')
    bestand = bestand_am(kaution)
    offen = kaution.soll_betrag - bestand
    if betrag > offen:
        zusatz = f' {MSG_SPLIT_8B}' if ku is not None else ''
        raise ValidationError(
            f'Der Betrag ({betrag} €) übersteigt die offene Kaution ({max(offen, _NULL)} € = Soll {kaution.soll_betrag} € − '
            f'Bestand {bestand} €).{zusatz}'
        )
    wj = _offenes_wj(kaution.objekt, datum, 'der Kautionseingang vom')
    bank = _loese_bank_auf(kaution, ku, bank_sachkonto, wj)
    kautionskonto = _konto_strikt(wj, KONTO_KAUTION, 'Erhaltene Mietkautionen (Treuhand)')
    ba = _buchungsart(BA_EINGANG)
    plan = _EingangPlan(
        kaution=kaution, betrag=betrag, datum=datum, wj=wj, bank=bank, kautionskonto=kautionskonto, ba=ba,
        kontoumsatz=ku, ohne_grund=ohne_grund, bestand=bestand,
    )
    if kaution.anlage_bank_sachkonto_id and bank.kontonummer != kaution.anlage_bank_sachkonto.kontonummer:
        plan.hinweise.append(
            f'Das Geld geht auf {bank.kontonummer}, die Anlage ist auf {kaution.anlage_bank_sachkonto.kontonummer} hinterlegt: '
            'bitte die Überweisung auf das Kautionskonto separat (Bankübertrag) buchen.'
        )
    return plan


def vorschau_eingang(kaution, betrag=None, datum=None, *, kontoumsatz=None, bank_sachkonto=None,
                     ohne_kontoumsatz_grund: str = '') -> dict:
    """Vorschau eines Kautionseingangs (Buchungssatz, Bestand, Warnungen, ``vorschau_hash``); schreibt nichts, keine Sperre.

    Gleiche Pruefungen wie ``erfasse_eingang`` (Eingang <= Soll - Bestand, WJ offen, Konten strikt). Mit ``kontoumsatz`` gelten
    Betrag und Datum des Umsatzes. Der Schalter wird NICHT geprueft (lesend).
    """
    from apps.buchhaltung.models import MietKaution

    k = MietKaution.objects.select_related(
        'objekt', 'mietvertrag__einheit', 'mietvertrag__mieter', 'anlage_bank_sachkonto',
    ).get(pk=kaution.pk)
    ku = None
    if kontoumsatz is not None:
        from apps.buchhaltung.models import Kontoumsatz
        ku = Kontoumsatz.objects.select_related('objekt', 'bankkonto').get(pk=kontoumsatz.pk)
    return _plane_eingang(k, betrag, datum, ku, bank_sachkonto, ohne_kontoumsatz_grund).als_dict()


@transaction.atomic
def erfasse_eingang(kaution, betrag, datum, user, *, kontoumsatz=None, bank_sachkonto=None,
                    ohne_kontoumsatz_grund: str = '', vorschau_hash: Optional[str] = None):
    """Bucht die Zahlung eines Mieters auf die Kaution: Soll Bank-Sachkonto / Haben 1650 (BA 048, festgeschrieben, KEIN Personenkonto,
    KEIN Steuerschluessel, ``miet_kaution_bewegung`` gesetzt) und legt die Eingangsbewegung an.

    Voraussetzungen: Schalter ``MIET_KAUTION_AKTIV``; ZH/SEV; Phase 'laufend'; Betrag <= Soll - Bestand (unter Sperre geprueft);
    Wirtschaftsjahr des Datums offen, Bank-Sachkonto und 1650 strikt in diesem Wirtschaftsjahr. Mit ``kontoumsatz``: Betrag und Datum
    des Umsatzes, der Umsatz wird 'verbucht' (keine Aufteilung in 8a); Bank-Sachkonto per ``_ermittle_bank_sachkonto`` bzw. dem
    Anlage-Sachkonto der Kaution (IBAN des Kautionskontos), sonst ausdruecklich ``bank_sachkonto`` + Pflicht-
    ``ohne_kontoumsatz_grund``. ``vorschau_hash`` (optional, wenn angegeben muss er zur aktuellen Vorschau passen, sonst
    ``MietKautionKonflikt``). Sperrreihenfolge Objekt -> MietKaution -> Kontoumsatz. Rueckgabe: die ``MietKautionBewegung``.
    """
    from apps.buchhaltung.models import MietKautionBewegung

    pruefe_schalter()
    if user is None:
        raise ValidationError('Für den Kautionseingang ist ein Benutzer erforderlich.')
    _sperre_objekt(_objekt_id_der_kaution(kaution.pk))
    k = _sperre_kaution(kaution.pk)
    ku = _sperre_kontoumsatz(kontoumsatz.pk) if kontoumsatz is not None else None
    plan = _plane_eingang(k, betrag, datum, ku, bank_sachkonto, ohne_kontoumsatz_grund)
    _pruefe_hash(vorschau_hash, plan.hash(), pflicht=False)
    _pruefe_verlauf_nie_negativ(k, [(plan.datum, plan.betrag)], 'Der Eingang')
    bewegung = MietKautionBewegung.objects.create(
        kaution=k, typ='eingang', betrag=plan.betrag, datum=plan.datum, kontoumsatz=ku,
        ohne_kontoumsatz_grund=plan.ohne_grund, erstellt_von=user,
    )
    buchung = _legt_buchung_an(
        k, bewegung, plan.wj, user, plan.betrag, plan.bank, plan.kautionskonto, plan.ba, plan.text,
        _belegnr('KT', plan.datum, bewegung), plan.datum, verwendungszweck=ku.verwendungszweck if ku else '',
    )
    if ku is not None:
        _setze_kontoumsatz_verbucht(ku, buchung, user)
    return bewegung


# ---------------------------------------------------------------------------
# Eroeffnungsbestand (Altuebernahme)
# ---------------------------------------------------------------------------

@dataclass
class _EroeffnungPlan:
    kaution: object
    betrag: Decimal
    stichtag: date
    wj: object
    gegenkonto: object
    kautionskonto: object
    ba: object
    bestand: Decimal

    def hash(self) -> str:
        return _hash({
            'art': 'eroeffnung', 'kaution': self.kaution.pk, 'soll': self.kaution.soll_betrag, 'bestand': self.bestand,
            'phase': self.kaution.phase, 'betrag': self.betrag, 'stichtag': self.stichtag,
            'gegen': self.gegenkonto.pk, 'k1650': self.kautionskonto.pk,
        })

    @property
    def text(self) -> str:
        return f'Mietkaution Eröffnungsbestand {_vertragstext(self.kaution)}'

    def als_dict(self) -> dict:
        k = self.kaution
        nachher = self.bestand + self.betrag
        return {
            'kaution_id': k.pk, 'mietvertrag_id': k.mietvertrag_id, 'vertragsnummer': k.mietvertrag.vertragsnummer,
            'mieter_name': k.mietvertrag.mieter.name, 'soll_betrag': k.soll_betrag, 'bestand_vorher': self.bestand,
            'betrag': self.betrag, 'bestand_nachher': nachher, 'stichtag': self.stichtag, 'wirtschaftsjahr': self.wj.jahr,
            'buchungszeilen': [_buchungszeile(self.gegenkonto, self.kautionskonto, self.betrag, BA_EROEFFNUNG, self.stichtag, self.text)],
            'hinweise': [
                'Der Eröffnungsbestand ist kein Geldeingang: Gegenbuchung auf Saldenvorträge Sachkonten, kein Bankkonto.',
                'Höchstens ein Eröffnungsbestand je Kaution; Korrektur nur per Storno und Neuanlage.',
            ],
            'warnungen': warnungen_der_kaution(k), 'bestaetigung_text': BESTAETIGUNG_EROEFFNUNG,
            'vorschau_hash': self.hash(),
        }


def _plane_eroeffnung(kaution, betrag, stichtag) -> _EroeffnungPlan:
    from apps.buchhaltung.models import MietKautionBewegung
    from apps.buchhaltung.services.miet_zahlung_service import _buchungsart, _konto_strikt, _offenes_wj

    _pruefe_miet_objekt(kaution.objekt)
    if kaution.phase != 'laufend':
        raise ValidationError('Ein Eröffnungsbestand ist nur im laufenden Mietverhältnis möglich.')
    betrag = _betrag(betrag, 'betrag')
    stichtag = _datum(stichtag, 'stichtag')
    if stichtag > _heute():
        raise ValidationError('Der Stichtag des Eröffnungsbestands darf nicht in der Zukunft liegen.')
    if MietKautionBewegung.objects.filter(kaution=kaution, typ='eroeffnung', storniert_am__isnull=True).exists():
        raise MietKautionKonflikt('Für diese Kaution existiert bereits ein Eröffnungsbestand (zum Ändern zuerst stornieren).')
    bestand = bestand_am(kaution)
    if betrag > kaution.soll_betrag - bestand:
        raise ValidationError(
            f'Der Eröffnungsbestand ({betrag} €) übersteigt die offene Kaution '
            f'({max(kaution.soll_betrag - bestand, _NULL)} € = Soll {kaution.soll_betrag} € − Bestand {bestand} €).'
        )
    wj = _offenes_wj(kaution.objekt, stichtag, 'der Eröffnungsbestand vom')
    return _EroeffnungPlan(
        kaution=kaution, betrag=betrag, stichtag=stichtag, wj=wj,
        gegenkonto=_konto_strikt(wj, KONTO_SALDENVORTRAG_SACHKONTEN, 'Saldenvorträge Sachkonten'),
        kautionskonto=_konto_strikt(wj, KONTO_KAUTION, 'Erhaltene Mietkautionen (Treuhand)'),
        ba=_buchungsart(BA_EROEFFNUNG), bestand=bestand,
    )


def vorschau_eroeffnung(kaution, betrag, stichtag) -> dict:
    """Vorschau des Eroeffnungsbestands (Buchungssatz Soll 90000 / Haben 1650, Bestaetigungstext, ``vorschau_hash``); schreibt nichts."""
    from apps.buchhaltung.models import MietKaution

    k = MietKaution.objects.select_related('objekt', 'mietvertrag__einheit', 'mietvertrag__mieter').get(pk=kaution.pk)
    return _plane_eroeffnung(k, betrag, stichtag).als_dict()


@transaction.atomic
def lege_eroeffnung_an(kaution, betrag, stichtag, user, *, vorschau_hash: Optional[str], bestaetigt: bool = False):
    """Uebernimmt einen Kautionsbestand aus dem Altsystem: Soll 90000 / Haben 1650 (BA 059, festgeschrieben) + Eroeffnungsbewegung.

    ``vorschau_hash`` ist PFLICHT (veraltet = ``MietKautionKonflikt``), ebenso ``bestaetigt=True`` (Pflichtbestaetigung, Text
    ``BESTAETIGUNG_EROEFFNUNG``; der Zeitpunkt wird in ``bestaetigt_am`` gespeichert). Hoechstens ein aktiver Eroeffnungsbestand je
    Kaution (zusaetzlich Datenbank-Constraint), Betrag <= Soll - Bestand, Stichtag nicht in der Zukunft, Wirtschaftsjahr offen,
    Konten strikt. Schalter ``MIET_KAUTION_AKTIV``. Rueckgabe: die ``MietKautionBewegung``.
    """
    from apps.buchhaltung.models import MietKautionBewegung

    pruefe_schalter()
    if user is None:
        raise ValidationError('Für den Eröffnungsbestand ist ein Benutzer erforderlich.')
    _sperre_objekt(_objekt_id_der_kaution(kaution.pk))
    k = _sperre_kaution(kaution.pk)
    plan = _plane_eroeffnung(k, betrag, stichtag)
    _pruefe_hash(vorschau_hash, plan.hash(), pflicht=True)
    if bestaetigt is not True:
        raise ValidationError(f'Die Bestätigung ist erforderlich. {BESTAETIGUNG_EROEFFNUNG}')
    _pruefe_verlauf_nie_negativ(k, [(plan.stichtag, plan.betrag)], 'Der Eröffnungsbestand')
    try:
        with transaction.atomic():
            bewegung = MietKautionBewegung.objects.create(
                kaution=k, typ='eroeffnung', betrag=plan.betrag, datum=plan.stichtag, bestaetigt_am=timezone.now(),
                erstellt_von=user,
            )
    except IntegrityError:
        raise MietKautionKonflikt('Für diese Kaution existiert bereits ein Eröffnungsbestand (zum Ändern zuerst stornieren).')
    _legt_buchung_an(
        k, bewegung, plan.wj, user, plan.betrag, plan.gegenkonto, plan.kautionskonto, plan.ba, plan.text,
        _belegnr('KE', plan.stichtag, bewegung), plan.stichtag,
    )
    return bewegung


# ---------------------------------------------------------------------------
# Storno
# ---------------------------------------------------------------------------

def _pruefe_storno_zu_original(kaution, original, betrag: Decimal) -> None:
    """Konsistenz einer Storno-Bewegung (nicht per Constraint ausdrueckbar): gleiche Kaution wie das Original, Betrag = -Original."""
    if original.kaution_id != kaution.pk:
        raise ValidationError('Das Storno muss zur selben Kaution gehören wie die stornierte Bewegung.')
    if betrag != -original.betrag:
        raise ValidationError('Der Betrag des Stornos muss dem negativen Betrag der stornierten Bewegung entsprechen.')


@transaction.atomic
def storniere_bewegung(bewegung, user, grund: str):
    """Storniert eine Eingangs- oder Eroeffnungsbewegung: Gegenbuchungen (BA 098) zum Datum max(Original, heute), Konten strikt im
    Wirtschaftsjahr dieses Datums (offen), Storno-Bewegung mit umgekehrtem Betrag, Original wird markiert (``storniert_am``).

    Das Storno einer Eingangsbewegung korrigiert eine FEHLBUCHUNG bzw. FEHLZUORDNUNG (z. B. falscher Vertrag): der Kontoumsatz faellt auf
    offen/erkannt zurueck (nicht 'storniert') und ist neu zuordenbar. Eine echte Rueckueberweisung an den Mieter ist KEIN Storno,
    sondern eine Rueckzahlung (Stufe 4f-8b). ``grund`` ist Pflicht. Der Bestandsverlauf darf an keinem Datum negativ werden
    (``ValidationError``). Bereits storniert/Storno-Bewegung selbst: ``MietKautionKonflikt``/``ValidationError``. Zinsen, Verrechnung
    und Rueckzahlung sind in 4f-8a nicht stornierbar. Schalter ``MIET_KAUTION_AKTIV``. Rueckgabe: die Storno-Bewegung.
    """
    from apps.buchhaltung.models import Buchung, MietKautionBewegung
    from apps.buchhaltung.services.miet_zahlung_service import _buchungsart, _konto_strikt, _offenes_wj
    from apps.buchhaltung.services.ust_finanzamt_zahlung_service import _gib_kontoumsatz_frei

    pruefe_schalter()
    grund = _pflicht_grund(grund, 'das Storno')
    if user is None:
        raise ValidationError('Für das Storno ist ein Benutzer erforderlich.')
    kaution_id, ku_id = MietKautionBewegung.objects.values_list('kaution_id', 'kontoumsatz_id').get(pk=bewegung.pk)
    _sperre_objekt(_objekt_id_der_kaution(kaution_id))
    k = _sperre_kaution(kaution_id)
    ku = _sperre_kontoumsatz(ku_id) if ku_id else None
    orig = MietKautionBewegung.objects.select_for_update(of=('self',)).get(pk=bewegung.pk)

    if orig.typ == 'storno':
        raise ValidationError('Ein Storno kann nicht storniert werden — die Bewegung bei Bedarf neu erfassen.')
    if orig.typ not in ('eingang', 'eroeffnung'):
        raise ValidationError('Diese Bewegung kann in Stufe 4f-8a nicht storniert werden (nur Eingang und Eröffnungsbestand).')
    if orig.storniert_am is not None:
        raise MietKautionKonflikt('Die Bewegung ist bereits storniert.')
    datum = max(orig.datum, _heute())
    wj = _offenes_wj(k.objekt, datum, 'das Storno vom')
    _pruefe_verlauf_nie_negativ(k, [(datum, -orig.betrag)], 'Das Storno')

    originale = list(
        Buchung.objects.filter(miet_kaution_bewegung=orig, storno_von__isnull=True, stornobuchungen__isnull=True)
        .select_related('soll_konto', 'haben_konto').order_by('erstellt_am', 'id')
    )

    def spiegel(konto):
        return None if konto is None else _konto_strikt(wj, konto.kontonummer, konto.kontoname)

    gegen_konten = [(spiegel(o.haben_konto), spiegel(o.soll_konto)) for o in originale]     # vor dem Schreiben: fehlt ein Konto, nichts passiert
    ba = _buchungsart(BA_STORNO)
    _pruefe_storno_zu_original(k, orig, -orig.betrag)
    storno = MietKautionBewegung.objects.create(
        kaution=k, typ='storno', betrag=-orig.betrag, datum=datum, storno_von=orig, grund=grund, erstellt_von=user,
    )
    for o, (soll, haben) in zip(originale, gegen_konten):
        _legt_buchung_an(
            k, storno, wj, user, o.betrag, soll, haben, ba, f'Storno: {o.buchungstext}', o.belegnr, datum,
            verwendungszweck=o.verwendungszweck, storno_von=o,
        )
    MietKautionBewegung.objects.filter(pk=orig.pk).update(storniert_am=timezone.now())
    if ku is not None:
        for o in originale:
            _gib_kontoumsatz_frei(ku, o.pk)
    return storno


# ---------------------------------------------------------------------------
# Erkennung: Ausgaenge an Mieter mit Kaution (Luecke in der gelernten Regel)
# ---------------------------------------------------------------------------

def ausgang_betrifft_mietkaution(ku) -> bool:
    """True, wenn ein Bank-Ausgang (``ku.betrag < 0``) an die IBAN eines Mieters geht, dessen Vertrag eine Mietkaution mit Bestand > 0
    hat, oder wenn der Verwendungszweck das Stichwort „kaution“ enthaelt UND die IBAN einem Mieter des Objekts gehoert.

    Verwendung: eine gelernte Regel wird bei einem solchen Ausgang verworfen (Rueckzahlung nur ueber die Mietkaution, 4f-8b); der Umsatz
    bleibt offen. Ohne Mieter-IBAN (z. B. WEG) immer False.
    """
    from apps.buchhaltung.models import MietKaution
    from apps.buchhaltung.services.miet_erkennungs_service import mietvertrag_ids_zur_iban

    if ku.betrag is None or ku.betrag >= 0 or not ku.objekt_id:
        return False
    vertraege = mietvertrag_ids_zur_iban(ku)
    if not vertraege:
        return False
    if 'kaution' in (ku.verwendungszweck or '').lower():
        return True
    return any(
        bestand_am(k) > 0 for k in MietKaution.objects.filter(mietvertrag_id__in=vertraege, objekt_id=ku.objekt_id)
    )


# ---------------------------------------------------------------------------
# Abstimmung
# ---------------------------------------------------------------------------

def abstimmung_miet_kautionen(objekt) -> dict:
    """Abstimmung der Mietkautionen eines Objekts (nur lesend, keine Sperre, Decimal-Werte).

    * **K1 (Fehler)**: Hauptbuch 1650 ueber ALLE Wirtschaftsjahre des Objekts (Haben - Soll, inkl. Gegenbuchungen) = Summe der
      Nebenbuch-Bestaende. ``status`` 'ok' oder 'fehler'; ``abweichung`` = Hauptbuch - Nebenbuch (muss 0 sein).
    * **K2 (Hinweis)**: Bestand der Barkautionen vs. kumulierter Saldo (Soll - Haben, alle Wirtschaftsjahre) der Anlage-Sachkonten der
      Kautionen. 'nicht_pruefbar' ohne Anlage-Sachkonto; sonst 'ok' oder 'hinweis'. Kein Sachkonten-Saldovortrag: der Saldo ist nur
      aussagekraeftig, wenn die Bankbewegungen seit Einfuehrung vollstaendig gebucht sind. Es zaehlen nur Barkautionen, deren
      Anlagekonto in den geprueften Kontonummern liegt.
    """
    from apps.buchhaltung.models import Buchung, MietKaution, MietKautionBewegung

    def summe(qs, feld='betrag'):
        return qs.aggregate(s=Sum(feld))['s'] or _NULL

    haben = summe(Buchung.objects.filter(
        haben_konto__kontonummer=KONTO_KAUTION, haben_konto__wirtschaftsjahr__objekt=objekt,
    ))
    soll = summe(Buchung.objects.filter(
        soll_konto__kontonummer=KONTO_KAUTION, soll_konto__wirtschaftsjahr__objekt=objekt,
    ))
    hauptbuch = haben - soll
    nebenbuch = summe(MietKautionBewegung.objects.filter(kaution__objekt=objekt))
    abweichung = hauptbuch - nebenbuch

    kautionen = list(MietKaution.objects.filter(objekt=objekt).select_related('anlage_bank_sachkonto'))
    nummern = sorted({k.anlage_bank_sachkonto.kontonummer for k in kautionen if k.anlage_bank_sachkonto_id})
    # nur Barkautionen, deren Anlagekonto in den geprueften Kontonummern liegt (sonst verfaelscht jede Kaution ohne Anlagekonto K2)
    bar_bestand = sum(
        (bestand_am(k) for k in kautionen
         if k.anlageart in MietKaution.BAR_ANLAGEARTEN and k.anlage_bank_sachkonto_id
         and k.anlage_bank_sachkonto.kontonummer in nummern), _NULL,
    )
    if nummern:
        bank_soll = summe(Buchung.objects.filter(
            soll_konto__kontonummer__in=nummern, soll_konto__wirtschaftsjahr__objekt=objekt,
        ))
        bank_haben = summe(Buchung.objects.filter(
            haben_konto__kontonummer__in=nummern, haben_konto__wirtschaftsjahr__objekt=objekt,
        ))
        bank_saldo = bank_soll - bank_haben
        k2_status = 'ok' if bank_saldo == bar_bestand else 'hinweis'
        k2_abweichung = bank_saldo - bar_bestand
    else:
        bank_saldo = k2_abweichung = None
        k2_status = 'nicht_pruefbar'
    return {
        'anzahl_kautionen': len(kautionen),
        'k1': {
            'hauptbuch_1650': hauptbuch, 'nebenbuch_summe': nebenbuch, 'abweichung': abweichung,
            'status': 'ok' if abweichung == 0 else 'fehler',
            'text': 'Hauptbuch 1650 (alle Wirtschaftsjahre) = Summe der Kautionsbestände (Nebenbuch).',
        },
        'k2': {
            'bar_bestand': bar_bestand, 'kautionsbank_konten': nummern, 'kautionsbank_saldo': bank_saldo,
            'abweichung': k2_abweichung, 'status': k2_status,
            'text': 'Hinweis: Bestand der Barkautionen im Vergleich zum Saldo des Kautionsbank-Sachkontos '
                    '(Trennungsgebot, § 551 Abs. 3 BGB; nicht erzwingbar).',
        },
    }


# ---------------------------------------------------------------------------
# Kautionsliste
# ---------------------------------------------------------------------------

CSV_KOPF = [
    'Vertragsnummer', 'Mieter', 'Einheit', 'Mietbeginn', 'Mietende', 'Wohnraum', 'Anlageart', 'IBAN', 'Institut',
    'Phase', 'Soll', 'Bestand zum Stichtag', 'Offen', 'Zahlstatus', 'Ratenrückstand',
]


def _ratenrueckstand(kaution, stichtag: date, bestand: Decimal) -> Decimal:
    faellig = sum((r.betrag for r in kaution.raten.all() if r.faellig_am <= stichtag), _NULL)
    return max(_NULL, faellig - bestand)


def kautionsliste(objekt, stichtag: date) -> dict:
    """Kautionsliste des Objekts zum Stichtag (Bestand per ``bestand_am``): je Kaution Vertrag, Mieter, Soll, Bestand, Offen,
    Zahlstatus, Anlage, Phase, Ratenrueckstand (nur Anzeige, nicht mahnbar). Dazu Summen. Nur lesend."""
    from apps.buchhaltung.models import MietKaution

    stichtag = _datum(stichtag, 'stichtag')
    zeilen = []
    summen = {'soll': _NULL, 'bestand': _NULL, 'offen': _NULL, 'rueckstand': _NULL}
    qs = (
        MietKaution.objects.filter(objekt=objekt)
        .select_related('mietvertrag__mieter', 'mietvertrag__einheit', 'anlage_bank_sachkonto')
        .prefetch_related('raten').order_by('mietvertrag__vertragsnummer')
    )
    for k in qs:
        bestand = bestand_am(k, stichtag)
        offen = max(_NULL, k.soll_betrag - bestand)
        rueckstand = _ratenrueckstand(k, stichtag, bestand)
        mv = k.mietvertrag
        zeilen.append({
            'kaution_id': k.pk, 'mietvertrag_id': mv.pk, 'vertragsnummer': mv.vertragsnummer, 'mieter_name': mv.mieter.name,
            'einheit_nr': mv.einheit.einheit_nr, 'mietbeginn': mv.beginn, 'mietende': mv.ende, 'wohnraum': k.wohnraum,
            'anlageart': k.anlageart, 'anlage_iban': k.anlage_iban, 'anlage_institut': k.anlage_institut, 'phase': k.phase,
            'soll_betrag': k.soll_betrag, 'bestand': bestand, 'offen': offen, 'zahlstatus': zahlstatus(k.soll_betrag, bestand),
            'ratenrueckstand': rueckstand,
        })
        summen['soll'] += k.soll_betrag
        summen['bestand'] += bestand
        summen['offen'] += offen
        summen['rueckstand'] += rueckstand
    return {'objekt_id': objekt.pk, 'stichtag': stichtag, 'kautionen': zeilen, 'summen': summen}


def _komma(betrag: Decimal) -> str:
    return str(betrag).replace('.', ',')


def kautionsliste_csv(liste: dict) -> str:
    """CSV-Text (Semikolon, Dezimalkomma) einer ``kautionsliste``-Ausgabe; ohne BOM (die REST-Schicht kodiert utf-8-sig)."""
    ausgabe = io.StringIO()
    w = csv.writer(ausgabe, delimiter=';')
    w.writerow(CSV_KOPF)
    for z in liste['kautionen']:
        w.writerow([
            z['vertragsnummer'], z['mieter_name'], z['einheit_nr'], z['mietbeginn'].strftime('%d.%m.%Y'),
            z['mietende'].strftime('%d.%m.%Y') if z['mietende'] else '', 'ja' if z['wohnraum'] else 'nein', z['anlageart'],
            z['anlage_iban'], z['anlage_institut'], z['phase'], _komma(z['soll_betrag']), _komma(z['bestand']),
            _komma(z['offen']), z['zahlstatus'], _komma(z['ratenrueckstand']),
        ])
    s = liste['summen']
    w.writerow(['Summe', '', '', '', '', '', '', '', '', '', _komma(s['soll']), _komma(s['bestand']), _komma(s['offen']), '', _komma(s['rueckstand'])])
    return ausgabe.getvalue()
