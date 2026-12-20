"""
Miet-Zahlung (ZH/SEV, Stufe 4a-2) — Erfassung, Tilgung, Storno, Zuordnung aufheben, Guthaben verrechnen.

Aufbau (eine Funktion = eine Aufgabe):

* ``erfasse_miet_zahlung``   Geldeingang eines Mieters: Kopfbuchung, Tilgung der Sollstellungen,
                             Ist-Erloes/-USt, Guthaben.
* ``storniere_miet_zahlung`` Storno der ganzen Zahlung (Kopf + Teilbuchungen + Verrechnungen).
* ``ruecklastschrift_miet_zahlung`` Ruecklastschrift einer Lastschrift-Zahlung (Stufe 4c): wie Storno,
                             aber der Kopf wird gegen die BANK (nicht 13650) gegengebucht.
* ``belaste_ruecklastschriftgebuehr`` Weiterbelastung der Bankgebuehr einer Ruecklastschrift an den Mieter
                             (Nebenforderung typ 'ruecklastschriftgebuehr', Stufe 4d-2);
                             ``storniere_ruecklastschriftgebuehr`` nimmt sie zurueck.
* ``hebe_zuordnung_auf``     "Umbuchung": Kopf bleibt, Zuordnungen werden gedreht, Betrag wird Guthaben.
* ``verrechne_guthaben``     Guthaben (nicht zugeordneter Rest) auf offene Sollstellungen verrechnen.
* ``tilgungsvorschau``       Lese-Hilfe (Stufe 4b): wie ein Eingang getilgt WUERDE (nur Anzeige, ohne Sperre).
* ``miet_guthaben_uebersicht`` Lese-Hilfe: Guthaben auf USt-pflichtigen Vertraegen (J2-Warnliste).

Buchungslogik (Design Stufe 4, C/D)
-----------------------------------
Kopfbuchung (immer): Soll Bank / Haben None, ``personenkonto`` gesetzt, BA 020 (Verrechnung der Kaution: Soll 1650, BA 058), Betrag = gesamter
Eingang inklusive Guthaben, Belegnummer ``MZ-JJJJ-NNNNNN``. Bei Methode 'soll' gibt es darueber
hinaus KEINE Hauptbuchung (die Erloese stehen schon aus der Sollstellung); der Nebenbuch-Anteil
liegt in ``MietZahlungZuordnung``. Bei Methode 'ist' je Zuordnung Teilbuchungen "Personenkonto an
Erloeskonto" (netto) und "Personenkonto an 1776" (USt), Buchungsdatum = Zahlungsdatum, Konten
strikt im Kontensatz des Wirtschaftsjahres des Zahlungsdatums (N5: fehlt eines -> harter Fehler).

Zahlungsbuchungen tragen NIE ``miet_sollstellung`` (N2), sondern ``miet_zahlung`` — der Storno einer
Sollstellung dreht damit nie Zahlungsbuchungen. Ueberzahlung / Zahlung ohne offene Sollstellung:
der Rest bleibt Guthaben an der Zahlung (kein Zuordnungssatz, nie BA 900, keine USt; J2-Default:
USt erst bei Verrechnung).

Sperrreihenfolge in allen schreibenden Funktionen (kein Deadlock; seit 4f-8b MIT Objekt zuerst):
Objekt (FOR NO KEY UPDATE, wegen der Belegnummernvergabe) -> [MietKaution, nur Kautions-Pfade] -> Personenkonto -> Kontoumsatz -> Zahlung
-> MietSollstellungen (faellig_am, periode, opos_nr, id) -> Positionen; alles in ``transaction.atomic``. ``erfasse_miet_zahlung`` und
der Lastschriftlauf sperren das Objekt ausdruecklich vor dem Personenkonto; die uebrigen Pfade siehe Bericht zu 4f-8b (Analyse).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services.miet_sollstellung_service import (
    BA_MIETE, BA_NKVZ, BA_STORNO, KONTO_UST, STEUER_KZ_NICHT_STEUERBAR,
)

BA_EINGANG = '020'
BA_KAUTION_VERRECHNUNG = '058'  # KAUT-VERR: Kopfbuchung einer Verrechnung/eines Einbehalts der Mietkaution (Stufe 4f-8b)
KONTO_LASTSCHRIFT = '13650'     # Forderungen aus Lastschrift (Kopf der Lastschrift-Zahlung)
KONTO_KAUTION = '1650'
MSG_QUELLE_KAUTION_8B = (
    'Die Zahlungsquelle „Kaution“ (Verrechnung/Einbehalt, Stufe 4f-8b) ist nur über den Kautions-Service möglich '
    '(Mietkaution → Verrechnung), nicht als freie Mietzahlung.'
)
MSG_QUELLE_BK_ERSTATTUNG = (
    'Die Zahlungsquelle „Gutschrift aus BK-Abrechnung“ ist nur über die Verbuchung der Betriebskostenabrechnung möglich '
    '(Stufe 6c), nicht als freie Mietzahlung.'
)
MSG_BK_GUTSCHRIFT_NUR_UEBER_ABRECHNUNG = (
    'Die Gutschrift gehört zu einer Betriebskostenabrechnung und kann nur über den Storno der Betriebskostenabrechnung storniert werden '
    '(zuvor kann das Guthaben verrechnet werden).'
)
MSG_ZAHLUNG_AUSGEZAHLT = (
    'Aus dieser Zahlung wurde Guthaben an den Mieter ausgezahlt. Zuerst die Guthaben-Auszahlung am Mieterkonto stornieren, '
    'dann kann die Zahlung storniert werden.'
)
MSG_ZAHLUNG_NUR_UEBER_KAUTION = (
    'Diese Zahlung gehört zu einer Mietkaution (Verrechnung/Einbehalt bzw. Aufteilung einer Überweisung in Kaution und Miete) und '
    'kann nur über die Mietkaution storniert bzw. geändert werden (Bewegung stornieren).'
)
TILGUNGSSTUFE_HAUPTFORDERUNG = 'hauptforderung'
TILGUNGSSTUFE_RANG = {'kosten': 0, 'zinsen': 1, 'hauptforderung': 2}
# Innerhalb der Stufe 'hauptforderung': laufende Miete und Saldovortrag vor der BK-Nachzahlung (6c-2, Annahme N23; der Mieter kann ausdruecklich anders waehlen).
TYP_RANG = {'miete': 0, 'saldovortrag': 0, 'bk_abrechnung': 1}
# § 367 Abs. 1 BGB: Kosten -> Zinsen -> Hauptforderung. Stufe je MietSollstellung.typ (Design 4d, M1).
TILGUNGSSTUFE_JE_TYP = {
    'miete': TILGUNGSSTUFE_HAUPTFORDERUNG,
    'saldovortrag': TILGUNGSSTUFE_HAUPTFORDERUNG,     # Altbestand (4f-4a, Entscheidung D3): wie Miete, aelteste zuerst
    'bk_abrechnung': TILGUNGSSTUFE_HAUPTFORDERUNG,    # Nachzahlung BK-Abrechnung (6c-2): Hauptforderung, aber NACH Miete/Saldovortrag (Typrang)
    'mahngebuehr': 'kosten',
    'ruecklastschriftgebuehr': 'kosten',
    'verzugszinsen': 'zinsen',
}
# Rücklastschriftgebühr: Gründe, die der Mieter zu vertreten hat (§ 280 Abs. 1 BGB).
RLG_GRUND_CODES = (
    'keine_deckung', 'widerspruch_unberechtigt', 'konto_erloschen', 'sonstiges_vom_mieter_zu_vertreten',
)

# Fallback, falls Buchungsart.tilgungs_prioritaet leer ist (Seed: Migration 0066). Kleiner = zuerst.
_DEFAULT_PRIORITAET = {BA_NKVZ: 10, BA_MIETE: 20}
_KEINE_PRIORITAET = 99

# Kontoumsatz-Status, in denen ein Umsatz noch als Mietzahlung erfasst werden darf.
_KONTOUMSATZ_OFFEN = ('importiert', 'erkannt', 'vorschlag', 'unklar')

_CENT = Decimal('0.01')
_NULL = Decimal('0.00')


# ---------------------------------------------------------------------------
# Fehler
# ---------------------------------------------------------------------------

class MietZahlungFehler(ValidationError):
    """Basis der fachlichen Fehler der Mietzahlung (deutsche Meldung)."""


class KontoumsatzBereitsVerbucht(MietZahlungFehler):
    """Der Kontoumsatz ist schon mit einer Mietzahlung verknuepft bzw. nicht mehr offen."""


class KontoFehltImWirtschaftsjahr(MietZahlungFehler):
    """Ein Erloes-/USt-/Bankkonto fehlt im Kontensatz des Buchungsjahres (N5, kein stiller Fallback)."""


class SollstellungNichtZuordenbar(MietZahlungFehler):
    """Eine explizit gewaehlte Sollstellung gehoert nicht zum Vertrag, ist storniert oder bereits bezahlt."""


# ---------------------------------------------------------------------------
# Kleine Helfer
# ---------------------------------------------------------------------------

def _auf_cent(betrag: Decimal) -> Decimal:
    return betrag.quantize(_CENT, rounding=ROUND_HALF_UP)


def _geld(wert, name: str) -> Decimal:
    """Decimal mit hoechstens 2 Nachkommastellen; float ist verboten (wie in Stufe 3)."""
    if isinstance(wert, float):
        raise TypeError(f'{name}: float ist nicht erlaubt (Decimal verwenden).')
    try:
        betrag = wert if isinstance(wert, Decimal) else Decimal(str(wert))
        if not betrag.is_finite() or betrag != _auf_cent(betrag):
            raise ValidationError(f'{name}: Beträge dürfen höchstens zwei Nachkommastellen haben.')
    except ArithmeticError:     # z.B. '1e400' (quantize ueberlaeuft), 'abc'
        raise ValidationError(f'{name}: kein gültiger Betrag.')
    return betrag


def _datum(wert, name: str) -> date:
    if isinstance(wert, datetime):
        return wert.date()
    if not isinstance(wert, date):
        raise ValidationError(f'{name}: ein Datum ist erforderlich.')
    return wert


def _uuid(wert, name: str) -> Optional[UUID]:
    if wert is None or wert == '':
        return None
    try:
        return wert if isinstance(wert, UUID) else UUID(str(wert))
    except ValueError:
        raise ValidationError(f'{name}: keine gültige ID.')


def _pruefe_bank_nicht_ust_verrechnungskonto(objekt, bank_sachkonto, quelle: str = 'manuell') -> None:
    """Stufe 5c-6a: das uebergebene Bank-Sachkonto darf in ZH/SEV-Objekten nie 1576/1780 sein (wie die Journalbuchung).

    Stufe 4f-8a: ebenso nie das Kautionskonto 1650 — ausser bei ``quelle='kaution'`` (Verrechnung/Einbehalt, Kopfkonto 1650
    statt Bank; die Tilgungs-Engine bleibt dieselbe).
    """
    from apps.buchhaltung.services.miet_kaution_sperre_service import pruefe_manuelle_buchung_nicht_auf_kautionskonto
    from apps.buchhaltung.services.ust_voranmeldung_sperre_service import (
        pruefe_manuelle_buchung_nicht_auf_ust_verrechnungskonten,
    )

    pruefe_manuelle_buchung_nicht_auf_ust_verrechnungskonten(objekt, bank_sachkonto, None)
    if quelle != 'kaution':
        pruefe_manuelle_buchung_nicht_auf_kautionskonto(objekt, bank_sachkonto, None)


def _heute() -> date:
    """Heutiges Datum ueber den Sollstellungs-Service (Tests verschieben es dort zentral)."""
    return ss_service._heute()


def _satz_text(satz: Decimal) -> str:
    return f'{satz.normalize():f}'


def _offenes_wj(objekt, datum: date, zweck: str):
    """Wirtschaftsjahr des Datums; fehlt es oder ist es abgeschlossen -> Fehler."""
    from apps.objekte.models import Wirtschaftsjahr

    wj = Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=datum.year).first()
    if wj is None:
        raise ValidationError(
            f'Für das Objekt existiert kein Wirtschaftsjahr {datum.year} ({zweck} {datum:%d.%m.%Y}).'
        )
    if wj.status != 'offen':
        raise ValidationError(
            f'Das Wirtschaftsjahr {datum.year} ist abgeschlossen — {zweck} {datum:%d.%m.%Y} '
            'kann nicht gebucht werden.'
        )
    return wj


def _konto_strikt(wj, kontonummer: str, bezeichnung: str):
    """Konto im Kontensatz genau dieses Wirtschaftsjahres; fehlt es, harter Fehler (N5)."""
    from apps.konten.models import Konto

    konto = Konto.objects.filter(wirtschaftsjahr=wj, kontonummer=kontonummer).first()
    if konto is None:
        raise KontoFehltImWirtschaftsjahr(
            f'Konto {kontonummer} ({bezeichnung}) fehlt im Wirtschaftsjahr {wj.jahr}. '
            'Bitte den Kontenrahmen Miete nachziehen (Management-Command kontenrahmen_miete_nachziehen).'
        )
    return konto


def _buchungsart(nr: str):
    from apps.buchhaltung.models import Buchungsart

    ba = Buchungsart.objects.filter(nr=nr).first()
    if ba is None:
        raise ValidationError(f'Buchungsart {nr} fehlt (Datenmigration nicht gelaufen?).')
    return ba


# ---------------------------------------------------------------------------
# Sperren (Reihenfolge siehe Modul-Docstring)
# ---------------------------------------------------------------------------

def _sperre_objekt_vor_personenkonto(personenkonto_id) -> None:
    """Sperrt die Objektzeile des Mieterkontos (FOR NO KEY UPDATE) VOR dem Personenkonto (Stufe 4f-8b).

    Gemeinsame Sperrreihenfolge mit dem Kautions-Service: Objekt -> MietKaution -> Personenkonto -> Kontoumsatz -> Sollstellungen.
    Die Belegnummernvergabe (``naechste_zahlungsbelegnr``) sperrt die Objektzeile ohnehin bis zum Transaktionsende; sie spaeter
    zu sperren (nach dem Personenkonto) wuerde gegen eine Kautions-Verrechnung (Objekt, dann Personenkonto) einen Deadlock ergeben.
    """
    from apps.konten.models import Personenkonto
    from apps.objekte.models import Objekt

    objekt_id = Personenkonto.objects.values_list('objekt_id', flat=True).get(pk=personenkonto_id)
    Objekt.objects.select_for_update(no_key=True).get(pk=objekt_id)


def _sperre_personenkonto(personenkonto_id):
    from apps.konten.models import Personenkonto

    return (
        Personenkonto.objects.select_for_update(of=('self',))
        .select_related('objekt', 'mietvertrag').get(pk=personenkonto_id)
    )


def _sperre_kontoumsatz(kontoumsatz_id):
    from apps.buchhaltung.models import Kontoumsatz

    return Kontoumsatz.objects.select_for_update().get(pk=kontoumsatz_id)


def _sperre_sollstellungen(mietvertrag_id, ids=None, sperren: bool = True) -> list:
    """Nicht stornierte Sollstellungen des Vertrags, in Sperr-Reihenfolge (faellig_am, periode, opos_nr, id).

    Nur BEKANNTE Typen (Schluessel von ``TILGUNGSSTUFE_JE_TYP``): ein unbekannter Typ wird nie gesperrt, nie getilgt und loest nie
    einen KeyError aus (Stufe 4f-8a: Typfilter; fuer alle bestehenden Typen verhaltensneutral). ``sperren=False``: nur lesen (Vorschau).
    """
    from apps.buchhaltung.models import MietSollstellung

    qs = MietSollstellung.objects.filter(
        mietvertrag_id=mietvertrag_id, storniert_am__isnull=True, typ__in=list(TILGUNGSSTUFE_JE_TYP),
    )
    if sperren:
        qs = qs.select_for_update(of=('self',))
    if ids is not None:
        qs = qs.filter(pk__in=ids)
    return list(qs.order_by('faellig_am', 'periode', 'opos_nr', 'id'))


def _sperre_positionen(sollstellungen) -> dict:
    """Positionen der Sollstellungen (gesperrt) je Sollstellungs-ID."""
    from apps.buchhaltung.models import MietSollstellungPosition

    je_ss: dict = {ss.id: [] for ss in sollstellungen}
    qs = (
        MietSollstellungPosition.objects.select_for_update(of=('self',))
        .select_related('ba', 'erloeskonto', 'ust_konto')
        .filter(sollstellung_id__in=list(je_ss))
        .order_by('sollstellung_id', 'id')
    )
    for pos in qs:
        je_ss[pos.sollstellung_id].append(pos)
    return je_ss


# ---------------------------------------------------------------------------
# Tilgungsreihenfolge und Rechenregel (reine Funktionen)
# ---------------------------------------------------------------------------

def _position_sortierung(pos) -> tuple:
    """Innerhalb einer Sollstellung nach ``Buchungsart.tilgungs_prioritaet`` (kleiner = zuerst, wie WEG)."""
    prio = pos.ba.tilgungs_prioritaet
    if prio is None:
        prio = _DEFAULT_PRIORITAET.get(pos.ba.nr, _KEINE_PRIORITAET)
    return (prio, pos.ba.nr)


def tilgungsstufe_von(ss) -> str:
    """Tilgungsstufe (§ 367 Abs. 1 BGB) einer Sollstellung nach ihrem Typ; unbekannter Typ -> KeyError (laut)."""
    return TILGUNGSSTUFE_JE_TYP[ss.typ]


def _sollstellung_sortierung(ss, stichtag: date) -> tuple:
    """Faellige (faellig_am <= Stichtag) vor nicht faelligen, dann Kosten -> Zinsen -> Hauptforderung
    (§ 367 Abs. 1 BGB), dann aelteste zuerst (§ 366 Abs. 2 BGB).

    Innerhalb einer Stufe zaehlt der Typrang (``TYP_RANG``: Miete/Saldovortrag vor BK-Nachzahlung); ohne BK-Nachzahlung ist er fuer alle gleich
    (Reihenfolge wie in Stufe 4a).
    """
    return (
        0 if ss.faellig_am <= stichtag else 1, TILGUNGSSTUFE_RANG[tilgungsstufe_von(ss)], TYP_RANG.get(ss.typ, 0),
        ss.faellig_am, ss.periode, ss.opos_nr, str(ss.id),
    )


def berechne_zuordnungsteile(pos_brutto: Decimal, pos_ust: Decimal, netto_rest: Decimal,
                             ust_rest: Decimal, teil: Decimal) -> tuple[Decimal, Decimal]:
    """Zerlegt einen Zuordnungsbetrag ``teil`` einer Position in (netto_teil, ust_teil) — Design C.

    * ``teil`` == Restbrutto (netto_rest + ust_rest): Restregel, die Position wird exakt aufgeloest.
    * sonst ``ust_teil = q(teil * pos_ust / pos_brutto)`` (ROUND_HALF_UP), begrenzt auf
      ``0 <= ust_teil <= ust_rest``; ``netto_teil = teil - ust_teil``; ueberschreitet das den
      Netto-Rest, wird ``netto_teil = netto_rest`` und ``ust_teil = teil - netto_rest``.

    Rein rechnerisch, kein DB-Zugriff. Voraussetzung: ``0 < teil <= netto_rest + ust_rest``.
    """
    if teil <= 0 or teil > netto_rest + ust_rest:
        raise ValueError('teil muss > 0 und <= Restbrutto sein.')
    if teil == netto_rest + ust_rest:
        return netto_rest, ust_rest
    ust_teil = _auf_cent(teil * pos_ust / pos_brutto)
    ust_teil = max(Decimal('0.00'), min(ust_teil, ust_rest, teil))
    netto_teil = teil - ust_teil
    if netto_teil > netto_rest:
        netto_teil = netto_rest
        ust_teil = teil - netto_rest
    return netto_teil, ust_teil


def _getilgt_je_position(position_ids) -> dict:
    """Summe aktiver Zuordnungen je Position: {position_id: (netto_teil, ust_teil)}."""
    from apps.buchhaltung.models import MietZahlungZuordnung

    zeilen = (
        MietZahlungZuordnung.objects.filter(position_id__in=list(position_ids), storniert_am__isnull=True)
        .values('position_id').annotate(n=Sum('netto_teil'), u=Sum('ust_teil'))
    )
    return {z['position_id']: (z['n'], z['u']) for z in zeilen}


# ---------------------------------------------------------------------------
# Zielmenge der Tilgung
# ---------------------------------------------------------------------------

def _vortrag_vor_stichtag(ss, datum: date) -> bool:
    """True bei einem STEUERPFLICHTIGEN Saldovortrag (4f-5a), dessen Stichtag nach ``datum`` liegt (Zahlung/Verrechnung
    davor ist fachlich nicht tilgbar: die USt des Altbestands haengt am Zahlungsmonat). Steuerfreie Vortraege: nie."""
    return bool(ss.vortrag_ust_behandlung) and ss.faellig_am > datum


def lese_zielmenge(mietvertrag_id, sollstellungs_ids, stichtag: date) -> list:
    """Wie ``_lade_zielmenge``, aber OHNE Sperre und ohne Positionen: die Sollstellungen in Tilgungsreihenfolge (Vorschau der Kaution-
    Verrechnung). Gleiche Auswahlregeln und Fehler wie ``_lade_zielmenge``."""
    return _waehle_zielmenge(mietvertrag_id, sollstellungs_ids, stichtag, sperren=False)[0]


def _lade_zielmenge(mietvertrag_id, sollstellungs_ids, stichtag: date) -> list:
    """Sperrt Sollstellungen + Positionen und liefert [(Sollstellung, [Positionen])] in Tilgungsreihenfolge.

    Ohne ``sollstellungs_ids``: alle nicht stornierten Sollstellungen mit Rest > 0. Mit expliziter
    Auswahl (Bestimmung des Mieters, § 366 Abs. 1 BGB): nur diese; fremde, stornierte oder bereits
    ausgeglichene Sollstellungen sind ein Fehler.

    Steuerpflichtiger Saldovortrag (4f-5a) mit Stichtag NACH ``stichtag`` (Zahlungs-/Verrechnungsdatum): bei
    automatischer Zielmenge nicht enthalten (der Betrag bleibt fuer die uebrigen Posten bzw. wird Guthaben), bei
    expliziter Auswahl ein Fehler. Steuerfreie Vortraege sind davon nicht betroffen.
    """
    sollstellungen, _ids = _waehle_zielmenge(mietvertrag_id, sollstellungs_ids, stichtag, sperren=True)
    positionen = _sperre_positionen(sollstellungen)
    return [
        (ss, sorted(positionen[ss.id], key=_position_sortierung))
        for ss in sollstellungen
    ]


def _waehle_zielmenge(mietvertrag_id, sollstellungs_ids, stichtag: date, sperren: bool) -> tuple:
    """(Sollstellungen in Tilgungsreihenfolge, ids): Auswahl und Pruefung der Zielmenge (mit ``sperren`` unter Zeilensperre)."""
    from apps.buchhaltung.models import MietSollstellung

    ids = None
    if sollstellungs_ids:
        ids = {_uuid(i, 'sollstellungs_ids') for i in sollstellungs_ids}
    sollstellungen = _sperre_sollstellungen(mietvertrag_id, ids, sperren=sperren)
    if ids is not None:
        gefunden = {ss.id for ss in sollstellungen}
        fehlend = ids - gefunden
        if fehlend:
            for ss in MietSollstellung.objects.filter(pk__in=fehlend):
                if ss.typ not in TILGUNGSSTUFE_JE_TYP:
                    grund = f'hat den unbekannten Typ „{ss.typ}“ und kann nicht getilgt werden'
                elif ss.storniert_am is not None:
                    grund = 'ist storniert'
                else:
                    grund = 'gehört nicht zu diesem Mietvertrag'
                raise SollstellungNichtZuordenbar(f'Sollstellung {ss.opos_nr} {grund}.')
            raise SollstellungNichtZuordenbar('Eine gewählte Sollstellung existiert nicht.')
        for ss in sollstellungen:
            if ss.ist_betrag >= ss.summe_brutto:
                raise SollstellungNichtZuordenbar(f'Sollstellung {ss.opos_nr} ist bereits vollständig bezahlt.')
            if _vortrag_vor_stichtag(ss, stichtag):
                raise SollstellungNichtZuordenbar(
                    f'Der Saldovortrag {ss.opos_nr} (Stichtag {ss.faellig_am:%d.%m.%Y}) kann nicht mit einer Zahlung '
                    f'bzw. Verrechnung vom {stichtag:%d.%m.%Y} beglichen werden: bei steuerpflichtigen Saldovorträgen '
                    'muss das Datum am oder nach dem Stichtag liegen.'
                )
    else:
        sollstellungen = [
            ss for ss in sollstellungen if ss.ist_betrag < ss.summe_brutto and not _vortrag_vor_stichtag(ss, stichtag)
        ]

    sollstellungen.sort(key=lambda ss: _sollstellung_sortierung(ss, stichtag))
    return sollstellungen, ids


# ---------------------------------------------------------------------------
# Buchungen
# ---------------------------------------------------------------------------

@dataclass
class _Rahmen:
    """Buchungsrahmen einer Tilgung: Buchungsdatum, Wirtschaftsjahr dieses Datums, Beleg, Parent."""
    datum: date
    wj: object
    belegnr: str
    parent: Optional[object]   # Kopfbuchung bei Zahlung, None bei eigenstaendiger Verrechnung


def _buche_ist_teil(zahlung, ss, pos, betrag: Decimal, haben_konto, rahmen: _Rahmen, user,
                    text: str, kz: str, satz):
    from apps.buchhaltung.models import Buchung

    return Buchung.objects.create(
        objekt=zahlung.objekt, buchungsart=pos.ba, betrag=betrag,
        soll_konto=None, haben_konto=haben_konto, personenkonto=zahlung.personenkonto,
        parent_buchung=rahmen.parent, miet_zahlung=zahlung,
        belegnr=rahmen.belegnr, buchungsdatum=rahmen.datum, belegdatum=rahmen.datum,
        buchungstext=text, wirtschaftsjahr=rahmen.wj, status='festgeschrieben', erstellt_von=user,
        steuer_kz=kz, ust_satz=satz,
    )


def _buche_ist_zuordnung(zahlung, ss, pos, netto_teil: Decimal, ust_teil: Decimal,
                         rahmen: _Rahmen, user, vertragsnr: str):
    """Ist-Methode: Erloesbuchung (netto) und USt-Buchung einer Zuordnung. Betrag 0,00 wird nie gebucht.

    Steuerschluessel zuerst nach ``ss.typ``: Nebenforderungen (Mahngebuehr, Verzugszinsen,
    Ruecklastschriftgebuehr) sind ``nicht_steuerbar`` (ohne Satz, nie USt-Buchung, Text mit
    Entstehungsdatum); erst danach nach ``umsatzsteuer_option`` der Miete.
    """
    if ss_service.ist_nebenforderung(ss):
        if ust_teil > 0:
            raise ValidationError(
                f'Inkonsistente Nebenforderung {ss.opos_nr}: ein USt-Anteil ist nicht zulässig.'
            )
        kz, satz = STEUER_KZ_NICHT_STEUERBAR, None
        text = f'Zahlung {ss_service.nebenforderung_text(ss.typ, ss.faellig_am, vertragsnr)}'
    elif ss.typ == ss_service.TYP_BK_ABRECHNUNG:
        # Nachzahlung BK-Abrechnung (6c-2, Ist-Methode): Erloes 41610 netto + USt 1776 erst jetzt, im Zahlungsmonat; Satz der Position (wie eine laufende Miete).
        text = f'Zahlung BK-Abrechnung {ss.leistung_von:%d.%m.%Y} {vertragsnr}'.strip()
        if ss.umsatzsteuer_option:
            kz, satz = 'ust_pflichtig', pos.ust_satz
        else:
            if ust_teil > 0:
                raise ValidationError(
                    f'Inkonsistente BK-Nachzahlung {ss.opos_nr}: ein USt-Anteil ist nicht zulässig.'
                )
            kz, satz = 'ust_frei_4_12', None
    elif ss_service.ist_saldovortrag(ss):
        # Saldovortrag: Text mit Stichtag statt Periode. Steuerpflichtiger Vortrag (4f-5a, Ist-Methode, 'bei_zahlung'):
        # die USt entsteht erst jetzt, im Zahlungsmonat, mit dem Satz der Position (wie eine laufende Miete).
        # Steuerfreier Vortrag (4f-4a): immer steuerfrei (Constraint), nie ein USt-Anteil.
        text = f'Zahlung Saldovortrag {ss.faellig_am:%d.%m.%Y} {vertragsnr}'.strip()
        if ss.umsatzsteuer_option:
            kz, satz = 'ust_pflichtig', pos.ust_satz
        else:
            if ust_teil > 0:
                raise ValidationError(
                    f'Inkonsistenter Saldovortrag {ss.opos_nr}: ein USt-Anteil ist nicht zulässig.'
                )
            kz, satz = 'ust_frei_4_12', None
    elif ss.umsatzsteuer_option:
        kz, satz = 'ust_pflichtig', pos.ust_satz
        text = f'Zahlung {ss_service.ba_text(pos.ba.nr)} {ss.periode:%m/%Y} {vertragsnr}'
    else:
        kz, satz = 'ust_frei_4_12', None
        text = f'Zahlung {ss_service.ba_text(pos.ba.nr)} {ss.periode:%m/%Y} {vertragsnr}'
    buchung_netto = buchung_ust = None
    if netto_teil > 0:
        erloes = _konto_strikt(rahmen.wj, pos.erloeskonto.kontonummer,
                               f'Erlöse {ss_service.ba_text(pos.ba.nr)}')
        buchung_netto = _buche_ist_teil(zahlung, ss, pos, netto_teil, erloes, rahmen, user, text, kz, satz)
    if ust_teil > 0:
        ust_nr = pos.ust_konto.kontonummer if pos.ust_konto_id else KONTO_UST
        ust_konto = _konto_strikt(rahmen.wj, ust_nr, 'Umsatzsteuer (Verbindlichkeit)')
        buchung_ust = _buche_ist_teil(
            zahlung, ss, pos, ust_teil, ust_konto, rahmen, user,
            f'{text} — USt {_satz_text(pos.ust_satz)} %' if pos.ust_satz is not None else text, kz, satz,
        )
    return buchung_netto, buchung_ust


# ---------------------------------------------------------------------------
# Tilgung (gemeinsamer Kern von Erfassung und Verrechnung)
# ---------------------------------------------------------------------------

def _tilge(zahlung, verfuegbar: Decimal, ziele: list, user, rahmen: _Rahmen,
           verrechnet_am: Optional[date] = None) -> Decimal:
    """Ordnet ``verfuegbar`` der Reihe nach den Positionen zu; liefert den zugeordneten Betrag.

    Je Zuordnung: Rechenregel (netto/USt), ``MietZahlungZuordnung``, bei Methode 'ist' die
    Hauptbuch-Teilbuchungen, Caches (Position, Sollstellung inkl. Status, Zahlung).
    """
    from apps.buchhaltung.models import MietZahlungZuordnung

    getilgt = _getilgt_je_position(p.id for _, positionen in ziele for p in positionen)
    vertragsnr = zahlung.mietvertrag.vertragsnummer
    zugeordnet = _NULL
    for ss, positionen in ziele:
        geaendert = False
        for pos in positionen:
            if verfuegbar <= 0:
                break
            n_get, u_get = getilgt.get(pos.id, (_NULL, _NULL))
            netto_rest, ust_rest = pos.netto - n_get, pos.ust_betrag - u_get
            if netto_rest + ust_rest <= 0:
                continue
            teil = min(verfuegbar, netto_rest + ust_rest)
            netto_teil, ust_teil = berechne_zuordnungsteile(pos.brutto, pos.ust_betrag, netto_rest, ust_rest, teil)
            b_netto = b_ust = None
            if ss.buchungsmethode == 'ist':
                b_netto, b_ust = _buche_ist_zuordnung(zahlung, ss, pos, netto_teil, ust_teil, rahmen, user, vertragsnr)
            MietZahlungZuordnung.objects.create(
                zahlung=zahlung, sollstellung=ss, position=pos, betrag=teil,
                netto_teil=netto_teil, ust_teil=ust_teil, tilgungsstufe=tilgungsstufe_von(ss),
                verrechnet_am=verrechnet_am, buchung_netto=b_netto, buchung_ust=b_ust,
            )
            pos.ist_betrag_split += teil
            pos.save(update_fields=['ist_betrag_split'])
            ss.ist_betrag += teil
            verfuegbar -= teil
            zugeordnet += teil
            geaendert = True
        if geaendert:
            ss.status_cached = ss.status
            ss.save(update_fields=['ist_betrag', 'status_cached'])
    return zugeordnet


# ---------------------------------------------------------------------------
# Erfassung
# ---------------------------------------------------------------------------

def _pruefe_kontoumsatz(ku, personenkonto, betrag: Decimal) -> None:
    """Kontoumsatz unter Sperre: noch nicht verknuepft, offen, Eingang, gleicher Betrag, gleiches Objekt."""
    from apps.buchhaltung.models import MietZahlung

    if MietZahlung.objects.filter(kontoumsatz=ku).exists():
        raise KontoumsatzBereitsVerbucht('Dieser Kontoumsatz ist bereits mit einer Mietzahlung verknüpft.')
    if ku.status not in _KONTOUMSATZ_OFFEN:
        raise KontoumsatzBereitsVerbucht(
            f'Der Kontoumsatz hat den Status „{ku.get_status_display()}“ und kann nicht als '
            'Mietzahlung erfasst werden.'
        )
    if ku.objekt_id is not None and ku.objekt_id != personenkonto.objekt_id:
        raise ValidationError('Der Kontoumsatz gehört nicht zum Objekt des Mieterkontos.')
    if ku.betrag <= 0:
        raise ValidationError('Der Kontoumsatz ist kein Zahlungseingang.')
    if ku.betrag != betrag:
        raise ValidationError(
            f'Der Betrag ({betrag} €) weicht vom Kontoumsatz ({ku.betrag} €) ab.'
        )


def _verbuche_kontoumsatz(ku, kopf, user) -> None:
    ku.status = 'verbucht'
    ku.buchung = kopf
    ku.verbucht_am = timezone.now()
    ku.verbucht_von = user
    ku.save(update_fields=['status', 'buchung', 'verbucht_am', 'verbucht_von'])


def _offener_status(ku) -> str:
    """Status, in den ein Kontoumsatz nach Storno zurueckfaellt (offen bzw. erkannt/Vorschlag)."""
    if ku.erkennungs_quelle and ku.erkennungs_quelle != 'keine':
        return 'erkannt' if (ku.erkennungs_konfidenz or 0) >= 1 else 'vorschlag'
    return 'importiert'


def _pruefe_kaution_quelle(quelle: str, kaution_bewegung, bank_sachkonto) -> None:
    """``quelle='kaution'`` nur mit vorab angelegter Verrechnungsbewegung und Konto 1650; ``kaution_bewegung`` nur bei dieser Quelle."""
    if quelle != 'kaution':
        if kaution_bewegung is not None:
            raise ValidationError('Eine Kautionsbewegung ist nur bei der Zahlungsquelle „Kaution“ zulässig.')
        return
    if (
        kaution_bewegung is None or kaution_bewegung.typ != 'verrechnung' or kaution_bewegung.miet_zahlung_id is not None
        or bank_sachkonto is None or bank_sachkonto.kontonummer != KONTO_KAUTION
    ):
        raise ValidationError(MSG_QUELLE_KAUTION_8B)


def _pruefe_kaution_bewegung_passt(pk, kaution_bewegung, betrag: Decimal, zahlungsdatum: date) -> None:
    """Die Verrechnungsbewegung muss zur Zahlung passen: Kaution desselben Mietvertrags wie das Mieterkonto, Betrag = -Zahlungsbetrag,
    Datum = Zahlungsdatum (sonst 400; Schutz vor falsch verdrahteten Aufrufen)."""
    if kaution_bewegung.kaution.mietvertrag_id != pk.mietvertrag_id:
        raise ValidationError('Die Kautionsbewegung gehört nicht zum Mietvertrag des Mieterkontos.')
    if kaution_bewegung.betrag != -betrag:
        raise ValidationError('Der Betrag der Verrechnungsbewegung muss dem negativen Zahlungsbetrag entsprechen.')
    if kaution_bewegung.datum != zahlungsdatum:
        raise ValidationError('Das Datum der Verrechnungsbewegung muss dem Zahlungsdatum entsprechen.')


@transaction.atomic
def erfasse_miet_zahlung(
    personenkonto, bank_sachkonto, betrag, zahlungsdatum, user, buchungstext: str = '',
    sollstellungs_ids=None, idempotenz_schluessel=None, kontoumsatz=None,
    quelle: str = 'manuell', lastschrift_lauf=None, sepa_mandat=None, kaution_bewegung=None,
):
    """Erfasst einen Geldeingang eines Mieters und tilgt dessen offene Sollstellungen.

    ``personenkonto``: Mieterkonto mit Mietvertrag. ``bank_sachkonto``: Bank-Sachkonto (18xxx);
    es wird strikt im Kontensatz des Wirtschaftsjahres des Zahlungsdatums aufgeloest.
    ``betrag``: Decimal > 0 (float -> TypeError). ``zahlungsdatum``: Datum; sein Wirtschaftsjahr muss
    existieren und offen sein. ``sollstellungs_ids``: optionale Bestimmung des Mieters (nur diese
    Sollstellungen, Rest = Guthaben); ohne Angabe gilt die Tilgungsreihenfolge: faellige vor nicht
    faelligen, dann Kosten (Mahngebuehr, Ruecklastschriftgebuehr) -> Zinsen -> Hauptforderung (Miete,
    § 367 Abs. 1 BGB), dann aelteste zuerst, innerhalb Sollstellung nach tilgungs_prioritaet.

    Idempotent ueber ``idempotenz_schluessel``: existiert die Zahlung schon, wird sie unveraendert
    zurueckgegeben. Ein ``kontoumsatz`` darf nur einmal verknuepft werden und wird auf 'verbucht'
    gesetzt. Nicht zugeordneter Rest ist Guthaben (``MietZahlung.guthaben``), nie BA 900.
    ``sepa_mandat``: optional, das Mandat einer Lastschrift (Grundlage der FRST/RCUR-Ableitung).

    ``quelle='kaution'`` (Stufe 4f-8b, Verrechnung/Einbehalt der Mietkaution) ist NUR ueber den Kautions-Service moeglich: er
    uebergibt die vorab angelegte ``kaution_bewegung`` (typ 'verrechnung'). ``bank_sachkonto`` ist dann das Konto 1650; die Kopfbuchung
    lautet Soll 1650 / Haben Personenkonto (``personenkonto=pk``, ``haben_konto=None``, wie jede Zahlungs-Kopfbuchung mit Bank -> 1650) mit
    BA 058, ohne Steuerschluessel, und traegt ``miet_kaution_bewegung``. Das Netz in ``Buchung.save`` erlaubt das Personenkonto an einer
    1650-Buchung NUR fuer genau diese Verrechnungs-Kopfbuchung (und deren Storno-Gegenbuchung). Tilgung, Ist-Erloes- und USt-Teilbuchungen
    sind die normale Engine. Ohne
    ``kaution_bewegung`` (oder mit einer anderen Quelle) wird ``quelle='kaution'`` abgelehnt.

    Sperrreihenfolge: Objekt -> Personenkonto -> Kontoumsatz -> Sollstellungen (der Kautions-Service haelt Objekt und MietKaution
    schon vorher).

    Rueckgabe: die ``MietZahlung``. Jede Verletzung ist ein ``ValidationError`` und hinterlaesst
    nichts (atomar).
    """
    from apps.buchhaltung.models import Buchung, MietZahlung

    betrag = _geld(betrag, 'betrag')
    zahlungsdatum = _datum(zahlungsdatum, 'zahlungsdatum')
    schluessel = _uuid(idempotenz_schluessel, 'idempotenz_schluessel')
    if user is None:
        raise ValidationError('Für die Zahlung ist ein Benutzer erforderlich.')
    if quelle == 'bk_erstattung':
        raise ValidationError(MSG_QUELLE_BK_ERSTATTUNG)     # nie als freie Erfassung; die Gutschrift legt nur ``lege_bk_gutschrift_an`` an (6c-2)
    if quelle not in dict(MietZahlung.QUELLE_CHOICES):
        raise ValidationError(f'Unbekannte Quelle „{quelle}“.')
    _pruefe_kaution_quelle(quelle, kaution_bewegung, bank_sachkonto)
    ist_kaution = quelle == 'kaution'
    if betrag <= 0:
        raise ValidationError('Der Zahlungsbetrag muss größer als 0 sein.')

    # 0. Sperre: Objekt (vor dem Personenkonto, siehe ``_sperre_objekt_vor_personenkonto``); 1. Sperre: Personenkonto
    _sperre_objekt_vor_personenkonto(personenkonto.pk)
    pk = _sperre_personenkonto(personenkonto.pk)
    if not pk.ist_mieterkonto or pk.mietvertrag_id is None:
        raise ValidationError('Mietzahlungen gibt es nur für Mieterkonten mit Mietvertrag.')
    if ist_kaution:
        _pruefe_kaution_bewegung_passt(pk, kaution_bewegung, betrag, zahlungsdatum)

    if schluessel is not None:
        vorhanden = MietZahlung.objects.filter(idempotenz_schluessel=schluessel).first()
        if vorhanden is not None:
            if vorhanden.personenkonto_id != pk.pk:
                raise ValidationError('Der Idempotenzschlüssel gehört zu einer Zahlung eines anderen Mieterkontos.')
            return vorhanden

    # 2. Sperre: Kontoumsatz
    ku = None
    if kontoumsatz is not None:
        ku = _sperre_kontoumsatz(kontoumsatz.pk)
        _pruefe_kontoumsatz(ku, pk, betrag)

    objekt = pk.objekt
    wj = _offenes_wj(objekt, zahlungsdatum, 'die Zahlung vom')
    if bank_sachkonto is None:
        raise ValidationError('Für die Zahlung ist ein Bank-Sachkonto erforderlich.')
    if bank_sachkonto.wirtschaftsjahr_id is None or bank_sachkonto.wirtschaftsjahr.objekt_id != objekt.pk:
        raise ValidationError('Das Bank-Sachkonto gehört nicht zum Objekt des Mieterkontos.')
    _pruefe_bank_nicht_ust_verrechnungskonto(objekt, bank_sachkonto, quelle)
    bank = _konto_strikt(wj, bank_sachkonto.kontonummer, bank_sachkonto.kontoname or 'Bank')

    # 3./4. Sperre: Sollstellungen, Positionen
    ziele = _lade_zielmenge(pk.mietvertrag_id, sollstellungs_ids, zahlungsdatum)

    from apps.buchhaltung.services.zahlungsbeleg_service import naechste_zahlungsbelegnr
    belegnr = naechste_zahlungsbelegnr(objekt, zahlungsdatum.year)
    kopf = Buchung.objects.create(
        objekt=objekt, buchungsart=_buchungsart(BA_KAUTION_VERRECHNUNG if ist_kaution else BA_EINGANG), betrag=betrag,
        soll_konto=bank, haben_konto=None,
        personenkonto=pk,       # Haben-Bein = Mieterkonto (Engine-Konvention); bei der Verrechnung ist ``bank`` das Konto 1650 (enge Ausnahme im Netz)
        belegnr=belegnr, buchungsdatum=zahlungsdatum, belegdatum=zahlungsdatum,
        buchungstext=buchungstext or ('Verrechnung Mietkaution' if ist_kaution else 'Mietzahlung'), wirtschaftsjahr=wj,
        status='festgeschrieben', erstellt_von=user,
        miet_kaution_bewegung=kaution_bewegung if ist_kaution else None,
    )
    zahlung = MietZahlung.objects.create(
        objekt=objekt, personenkonto=pk, mietvertrag=pk.mietvertrag, buchung=kopf,
        betrag=betrag, zahlungsdatum=zahlungsdatum, quelle=quelle, kontoumsatz=ku,
        lastschrift_lauf=lastschrift_lauf, sepa_mandat=sepa_mandat, idempotenz_schluessel=schluessel,
        betrag_zugeordnet=_NULL, status='aktiv', erstellt_von=user,
    )
    kopf.miet_zahlung = zahlung
    kopf.save(update_fields=['miet_zahlung'])

    rahmen = _Rahmen(datum=zahlungsdatum, wj=wj, belegnr=belegnr, parent=kopf)
    zugeordnet = _tilge(zahlung, betrag, ziele, user, rahmen)
    if zugeordnet:
        zahlung.betrag_zugeordnet = zugeordnet
        zahlung.save(update_fields=['betrag_zugeordnet'])
    if ku is not None:
        _verbuche_kontoumsatz(ku, kopf, user)
    return zahlung


# ---------------------------------------------------------------------------
# Gutschrift aus der BK-Abrechnung (Stufe 6c-2) - nur ueber ``bk_verbuchung_service.verbuche_abrechnung``
# ---------------------------------------------------------------------------

BA_BK_ERSTATTUNG = ss_service.BA_BK_ERSTATTUNG
ERLOESKONTO_BK = '41610'


@transaction.atomic
def lege_bk_gutschrift_an(mieterabrechnung, abrechnung, datum: date, personenkonto, wj, user):
    """Legt die Erstattung einer BK-Abrechnung als Gutschrift an: ``MietZahlung(quelle='bk_erstattung')`` samt Hauptbuch (INTERN; Aufrufer ``verbuche_abrechnung``).

    Betraege: ``mieterabrechnung.buchung_*`` (Erstattung: Brutto < 0). ``MietZahlung.betrag`` = Brutto (|buchung_brutto|, das Guthaben des Mieters), ohne
    Kontoumsatz/Lastschrift/Mandat; ``zahlungsdatum`` = ``datum``. Beide Methoden buchen die Gutschrift sofort (Annahme Q52): Kopfbuchung Soll 41610 / Haben
    Personenkonto (BA 018, Betrag = NETTO, Beleg ``MZ-JJJJ-NNNNNN``) und bei USt-Option die Teilbuchung Soll 1776 / Haben Personenkonto (USt, ``parent_buchung`` =
    Kopf, nur wenn > 0). Steuerfrei: Kopf Soll 41610 / Haben Personenkonto ueber den Bruttobetrag (``ust_frei_4_12``). Steuerpflichtig ist die Kopfbuchung
    (netto) also KLEINER als ``MietZahlung.betrag`` (brutto): wer den Gutschriftsbetrag braucht, liest ``MietZahlung.betrag``, nie ``buchung.betrag``.
    Keine automatische Verrechnung (N11): das Guthaben bleibt, bis der Mieter es verrechnet. Konten strikt im Wirtschaftsjahr ``wj`` von ``datum``.
    Rueckgabe: die ``MietZahlung``.
    """
    from apps.buchhaltung.models import Buchung, MietZahlung
    from apps.buchhaltung.services.bk_verbuchung_service import pruefe_schreibaufruf
    from apps.buchhaltung.services.zahlungsbeleg_service import naechste_zahlungsbelegnr

    m = mieterabrechnung
    pruefe_schreibaufruf(m, abrechnung)                   # nie an ``verbuche_abrechnung`` vorbei (Schalter, Zugehoerigkeit, Status 'geprueft')
    brutto, netto, ust = -m.buchung_brutto, -m.buchung_netto, -m.buchung_ust
    if brutto <= 0 or netto <= 0:
        raise ValidationError('Eine BK-Gutschrift braucht einen negativen Abrechnungsbetrag (Erstattung) mit Nettobetrag.')
    if personenkonto is None or personenkonto.mietvertrag_id != m.mietvertrag_id:
        raise ValidationError('Das Mieterkonto gehört nicht zum Mietvertrag der Abrechnung.')
    if not m.umsatzsteuer_option and ust != 0:
        raise ValidationError('Ein steuerfreier Vertrag hat keine Umsatzsteuer (§ 14c UStG).')
    objekt = abrechnung.objekt
    erloes = _konto_strikt(wj, ERLOESKONTO_BK, 'Erlöse BK-Abrechnung')
    ust_konto = _konto_strikt(wj, KONTO_UST, 'Umsatzsteuer (Verbindlichkeit)') if ust > 0 else None
    ba = _buchungsart(BA_BK_ERSTATTUNG)
    kz, satz = ('ust_pflichtig', m.ust_satz) if m.umsatzsteuer_option else ('ust_frei_4_12', None)
    text = ss_service.bk_buchungstext('Erstattung', abrechnung, m.mietvertrag.vertragsnummer)
    belegnr = naechste_zahlungsbelegnr(objekt, datum.year)
    kopf = Buchung.objects.create(
        objekt=objekt, buchungsart=ba, betrag=netto, soll_konto=erloes, haben_konto=None, personenkonto=personenkonto,
        belegnr=belegnr, buchungsdatum=datum, belegdatum=datum, buchungstext=text, wirtschaftsjahr=wj,
        status='festgeschrieben', erstellt_von=user, steuer_kz=kz, ust_satz=satz,
    )
    zahlung = MietZahlung.objects.create(
        objekt=objekt, personenkonto=personenkonto, mietvertrag=m.mietvertrag, buchung=kopf, betrag=brutto, zahlungsdatum=datum,
        quelle='bk_erstattung', betrag_zugeordnet=_NULL, status='aktiv', erstellt_von=user,
    )
    kopf.miet_zahlung = zahlung
    kopf.save(update_fields=['miet_zahlung'])
    if ust > 0:
        Buchung.objects.create(
            objekt=objekt, buchungsart=ba, betrag=ust, soll_konto=ust_konto, haben_konto=None, personenkonto=personenkonto,
            parent_buchung=kopf, miet_zahlung=zahlung, belegnr=belegnr, buchungsdatum=datum, belegdatum=datum,
            buchungstext=f'{text} — USt {_satz_text(m.ust_satz)} %', wirtschaftsjahr=wj, status='festgeschrieben', erstellt_von=user,
            steuer_kz=kz, ust_satz=satz,
        )
    return zahlung


# ---------------------------------------------------------------------------
# Storno / Zuordnung aufheben
# ---------------------------------------------------------------------------

def _gegenbuchungen_zahlung(zahlung, user, heute: date, mit_kopf: bool, kopf_bank=None,
                            text_praefix: str = 'Storno', kaution_storno_bewegung=None):
    """Gegenbuchung je noch nicht gegengebuchtem Original der Zahlung (Beine vertauscht).

    ``mit_kopf=False`` laesst die Kopfbuchung aus (Zuordnung aufheben), bei ``quelle='bk_erstattung'`` auch deren USt-Teilbuchung. BA 098, ``storno_von`` =
    Original, ``miet_zahlung`` gesetzt (nie ``miet_sollstellung``), Steuerschluessel uebernommen,
    Datum = max(Original, heute) im offenen WJ dieses Datums, Konten strikt in diesem WJ.
    ``kopf_bank`` (nur Ruecklastschrift): Haben-Bein der Kopf-Gegenbuchung ist dieses Bank-Konto
    (strikt im WJ des Buchungsdatums) statt des Soll-Kontos des Originals (13650).
    ``kaution_storno_bewegung`` (nur Storno einer Kautions-Verrechnung): die Storno-Bewegung, die jede Gegenbuchung eines Originals mit
    ``miet_kaution_bewegung`` (die 1650-Kopfbuchung) tragen muss (Netz in ``Buchung.save``); ohne sie bricht der Storno ab.
    Liefert die Gegenbuchung des Kopfes (oder None).
    """
    from apps.buchhaltung.models import Buchung

    originale = (
        Buchung.objects.filter(miet_zahlung=zahlung, storno_von__isnull=True, stornobuchungen__isnull=True)
        .select_related('soll_konto', 'haben_konto')
        .order_by('erstellt_am', 'id')
    )
    ba_sto = _buchungsart(BA_STORNO)
    kopf_gegen = None
    for orig in originale:
        ist_kopf = orig.pk == zahlung.buchung_id
        # Bei einer BK-Gutschrift gehoert die USt-Teilbuchung (parent = Kopf, BA 018) fachlich zum Kopf: Zuordnung aufheben laesst sie stehen.
        # Nur fuer quelle 'bk_erstattung' - Ist-Teilbuchungen normaler Zahlungen tragen ebenfalls parent = Kopf und sind zu drehen.
        zum_kopf = ist_kopf or (zahlung.quelle == 'bk_erstattung' and orig.parent_buchung_id == zahlung.buchung_id)
        if zum_kopf and not mit_kopf:
            continue
        datum = max(orig.buchungsdatum, heute)
        wj = _offenes_wj(zahlung.objekt, datum, 'das Storno vom')
        if orig.miet_kaution_bewegung_id and kaution_storno_bewegung is None:
            raise ValidationError(MSG_ZAHLUNG_NUR_UEBER_KAUTION)

        def spiegel(konto):
            if konto is None:
                return None
            return _konto_strikt(wj, konto.kontonummer, konto.kontoname)

        if ist_kopf and kopf_bank is not None:
            haben = _konto_strikt(wj, kopf_bank.kontonummer, kopf_bank.kontoname or 'Bank')
        else:
            haben = spiegel(orig.soll_konto)
        gegen = Buchung.objects.create(
            objekt=orig.objekt, buchungsart=ba_sto, betrag=orig.betrag,
            soll_konto=spiegel(orig.haben_konto), haben_konto=haben,
            personenkonto=orig.personenkonto,
            belegnr=orig.belegnr, buchungsdatum=datum, belegdatum=datum,
            buchungstext=f'{text_praefix}: {orig.buchungstext}',
            wirtschaftsjahr=wj, status='festgeschrieben', erstellt_von=user,
            storno_von=orig, miet_zahlung=zahlung,
            steuer_kz=orig.steuer_kz, ust_satz=orig.ust_satz,
            miet_kaution_bewegung=kaution_storno_bewegung if orig.miet_kaution_bewegung_id else None,
        )
        if ist_kopf:
            kopf_gegen = gegen
    return kopf_gegen


def _sperre_zahlung(zahlung):
    """Sperrt Personenkonto -> Kontoumsatz -> Zahlung; liefert (Zahlung, Kontoumsatz oder None)."""
    from apps.buchhaltung.models import MietZahlung

    pk_id, ku_id = MietZahlung.objects.values_list('personenkonto_id', 'kontoumsatz_id').get(pk=zahlung.pk)
    _sperre_personenkonto(pk_id)
    ku = _sperre_kontoumsatz(ku_id) if ku_id else None
    z = MietZahlung.objects.select_for_update().select_related('objekt', 'personenkonto').get(pk=zahlung.pk)
    return z, ku


def _drehe_zuordnungen_zurueck(zahlung, grund: str, user) -> int:
    """Storniert alle aktiven Zuordnungen der Zahlung und fuehrt die Caches zurueck; liefert die Anzahl."""
    from apps.buchhaltung.models import MietZahlungZuordnung

    zuordnungen = list(MietZahlungZuordnung.objects.filter(zahlung=zahlung, storniert_am__isnull=True))
    if not zuordnungen:
        return 0
    ss_ids = {z.sollstellung_id for z in zuordnungen}
    sollstellungen = {ss.id: ss for ss in _sperre_sollstellungen_nach_ids(ss_ids)}
    positionen = {
        pos.pk: pos for liste in _sperre_positionen(list(sollstellungen.values())).values() for pos in liste
    }

    je_position: dict = {}
    je_ss: dict = {}
    for z in zuordnungen:
        je_position[z.position_id] = je_position.get(z.position_id, _NULL) + z.betrag
        je_ss[z.sollstellung_id] = je_ss.get(z.sollstellung_id, _NULL) + z.betrag
    for pos_id, summe in je_position.items():
        pos = positionen[pos_id]
        pos.ist_betrag_split -= summe
        pos.save(update_fields=['ist_betrag_split'])
    for ss_id, summe in je_ss.items():
        ss = sollstellungen[ss_id]
        ss.ist_betrag -= summe
        ss.status_cached = ss.status
        ss.save(update_fields=['ist_betrag', 'status_cached'])

    jetzt = timezone.now()
    MietZahlungZuordnung.objects.filter(pk__in=[z.pk for z in zuordnungen]).update(
        storniert_am=jetzt, storniert_von=user, storno_grund=grund,
    )
    return len(zuordnungen)


def _sperre_sollstellungen_nach_ids(ss_ids) -> list:
    """Sollstellungen (auch stornierte) nach IDs, gesperrt in der Sperr-Reihenfolge."""
    from apps.buchhaltung.models import MietSollstellung

    return list(
        MietSollstellung.objects.select_for_update(of=('self',)).filter(pk__in=list(ss_ids))
        .order_by('faellig_am', 'periode', 'opos_nr', 'id')
    )


def _pflicht_grund(grund) -> str:
    grund = (grund or '').strip()
    if not grund:
        raise ValidationError('Ein Grund ist erforderlich.')
    return grund


def _gehoert_zur_kaution(z) -> bool:
    """True bei einer Kautions-Verrechnung (quelle 'kaution') oder dem Mietanteil einer aufgeteilten Ueberweisung (4f-8b)."""
    from apps.buchhaltung.models import MietKautionBewegung

    return z.quelle == 'kaution' or MietKautionBewegung.objects.filter(
        split_miet_zahlung=z, storniert_am__isnull=True,
    ).exists()


def _sperre_autobuchung(zahlung, weg: str, user, kontoumsatz=None) -> None:
    """Storno-Sperre der Auto-Buchung Mieter (Stufe 4f-9b, Design B3): expliziter Service-Aufruf (KEIN Signal) nach jedem Storno, jedem
    Aufheben der Zuordnung und jeder Ruecklastschrift. Eine automatisch gebuchte Zahlung sperrt ihren Entscheid atomar ('rueckgaengig' +
    gesperrt); eine stornierte manuelle E-Banking-Zahlung sperrt den Umsatz gegen sofortiges Neubuchen. Laeuft in der Transaktion des
    Aufrufers (ein Fehler rollt den Storno zurueck, fail-closed)."""
    from apps.buchhaltung.services.miet_autobuchung_service import sperre_nach_storno

    sperre_nach_storno(zahlung, weg, user, kontoumsatz=kontoumsatz)


@transaction.atomic
def storniere_miet_zahlung(zahlung, grund: str, user, *, kaution_storno_bewegung=None, bk_erlaubt: bool = False):
    """Storniert eine aktive Mietzahlung vollstaendig.

    Alle aktiven Zuordnungen (auch Guthaben-Verrechnungen) werden storniert und die Caches
    (Position, Sollstellung inkl. Status, ``betrag_zugeordnet``) zurueckgefuehrt. Hauptbuch: je
    Original (Kopf, Teilbuchungen, Verrechnungen) eine Gegenbuchung mit vertauschten Beinen
    (BA 098, ``storno_von``, ``miet_zahlung``; Datum = max(Original, heute) im offenen
    Wirtschaftsjahr des Stornodatums). Fehlt dort ein Konto, bricht alles ab, nichts wird
    geschrieben. Ein verknuepfter Kontoumsatz wird geloest und faellt auf offen/erkannt zurueck.

    ``grund`` ist Pflicht; nur Zahlungen mit Status 'aktiv'. Die Sollstellungen bleiben bestehen
    (danach ggf. stornierbar). Rueckgabe: die stornierte ``MietZahlung``.

    Eine Zahlung, die zu einer Mietkaution gehoert (Verrechnung quelle 'kaution' oder Mietanteil einer aufgeteilten Ueberweisung),
    storniert nur der Kautions-Service und uebergibt dabei die Storno-Bewegung (``kaution_storno_bewegung``); sonst Fehler.

    Eine Gutschrift aus der BK-Abrechnung (quelle 'bk_erstattung', Stufe 6c-1) storniert nur der Storno der Abrechnung (``bk_erlaubt=True``); sonst Fehler.
    """
    grund = _pflicht_grund(grund)
    z, ku = _sperre_zahlung(zahlung)
    if z.status != 'aktiv':
        raise ValidationError('Nur aktive Mietzahlungen können storniert werden.')
    if z.betrag_ausgezahlt > 0:      # GA-1: gilt auch fuer bk_erlaubt (Storno der Abrechnung prueft vorab 'storno_ausgezahlt'); Cache steht unter der Zahlungssperre
        raise ValidationError(MSG_ZAHLUNG_AUSGEZAHLT)
    if z.quelle == 'bk_erstattung' and not bk_erlaubt:
        raise ValidationError(MSG_BK_GUTSCHRIFT_NUR_UEBER_ABRECHNUNG)
    if kaution_storno_bewegung is None and _gehoert_zur_kaution(z):
        raise ValidationError(MSG_ZAHLUNG_NUR_UEBER_KAUTION)

    _drehe_zuordnungen_zurueck(z, grund, user)
    kopf_gegen = _gegenbuchungen_zahlung(z, user, _heute(), mit_kopf=True, kaution_storno_bewegung=kaution_storno_bewegung)

    z.status = 'storniert'
    z.storniert_am = timezone.now()
    z.storniert_von = user
    z.storniert_grund = grund
    z.storno_buchung = kopf_gegen
    z.betrag_zugeordnet = _NULL
    felder = ['status', 'storniert_am', 'storniert_von', 'storniert_grund', 'storno_buchung', 'betrag_zugeordnet']
    if ku is not None:
        if ku.status == 'verbucht' and ku.buchung_id == z.buchung_id:
            ku.status = _offener_status(ku)
            ku.buchung = None
            ku.verbucht_am = None
            ku.verbucht_von = None
            ku.save(update_fields=['status', 'buchung', 'verbucht_am', 'verbucht_von'])
        z.kontoumsatz = None     # Verknuepfung loesen: der Umsatz kann neu zugeordnet werden
        felder.append('kontoumsatz')
    z.save(update_fields=felder)
    _sperre_autobuchung(z, 'storno', user, ku)
    zahlung.refresh_from_db()
    return z


@transaction.atomic
def hebe_zuordnung_auf(zahlung, grund: str, user):
    """"Umbuchung" innerhalb eines Mieters: dreht alle aktiven Zuordnungen der Zahlung zurueck.

    Die Kopfbuchung bleibt; der Betrag wird Guthaben (danach ``verrechne_guthaben`` fuer die
    neue Zuordnung). Methode 'ist': nur die Teil-/Verrechnungsbuchungen werden gegengebucht
    (BA 098, wie beim Storno). Caches werden zurueckgefuehrt. Nur bei aktiver Zahlung mit
    mindestens einer aktiven Zuordnung. Rueckgabe: die ``MietZahlung``.
    """
    grund = _pflicht_grund(grund)
    z, _ku = _sperre_zahlung(zahlung)
    if z.status != 'aktiv':
        raise ValidationError('Nur bei aktiven Mietzahlungen kann die Zuordnung aufgehoben werden.')
    if z.quelle == 'kaution':
        raise ValidationError(MSG_ZAHLUNG_NUR_UEBER_KAUTION)
    if _drehe_zuordnungen_zurueck(z, grund, user) == 0:
        raise ValidationError('Die Zahlung hat keine aktive Zuordnung.')
    _gegenbuchungen_zahlung(z, user, _heute(), mit_kopf=False)
    z.betrag_zugeordnet = _NULL
    z.save(update_fields=['betrag_zugeordnet'])
    _sperre_autobuchung(z, 'zuordnung_aufgehoben', user)
    zahlung.refresh_from_db()
    return z


# ---------------------------------------------------------------------------
# Ruecklastschrift (Stufe 4c)
# ---------------------------------------------------------------------------

def _pruefe_ruecklastschrift_kontoumsatz(ku, z) -> None:
    """Negativer Kontoumsatz einer Ruecklastschrift: offen, noch ohne Verbuchung, Betrag = -Zahlungsbetrag."""
    if ku.status not in _KONTOUMSATZ_OFFEN:
        raise KontoumsatzBereitsVerbucht(
            f'Der Kontoumsatz hat den Status „{ku.get_status_display()}“ und kann nicht als '
            'Rücklastschrift verbucht werden.'
        )
    if ku.objekt_id is not None and ku.objekt_id != z.objekt_id:
        raise ValidationError('Der Kontoumsatz gehört nicht zum Objekt der Zahlung.')
    if ku.betrag >= 0:
        raise ValidationError('Der Kontoumsatz ist keine Rücklastschrift (Betrag muss negativ sein).')
    if -ku.betrag != z.betrag:
        raise ValidationError(
            f'Der Betrag des Kontoumsatzes ({ku.betrag} €) passt nicht zur Lastschrift ({z.betrag} €).'
        )


@transaction.atomic
def ruecklastschrift_miet_zahlung(zahlung, user, grund: str, ruecklastschrift_datum, bank_sachkonto,
                                  kontoumsatz=None):
    """Bucht die Ruecklastschrift einer Lastschrift-Zahlung (``quelle='lastschrift'``, ``status='aktiv'``).

    Wie ``storniere_miet_zahlung`` (Zuordnungen storniert, Caches zurueck, Teilbuchungen und
    Verrechnungen gegengebucht, BA 098, ``storno_von``/``miet_zahlung``, Steuerschluessel uebernommen),
    ABER die Kopf-Gegenbuchung lautet Soll Personenkonto (None) / Haben ``bank_sachkonto`` — das Geld
    kommt von der Bank zurueck, nicht ueber 13650. Alle Gegenbuchungen tragen
    ``ruecklastschrift_datum`` (mindestens das Datum des jeweiligen Originals), im dann offenen
    Wirtschaftsjahr, Konten strikt in diesem Jahr; fehlt eines, bricht alles ab (atomar).

    ``grund`` ist Pflicht. ``ruecklastschrift_datum``: nicht vor dem Zahlungsdatum, nicht in der
    Zukunft. ``bank_sachkonto``: Konto des Objekts, nie 13650. Optional ``kontoumsatz``: der negative
    Bankumsatz wird auf 'verbucht' gesetzt (``buchung`` = Kopf-Gegenbuchung); er wird NICHT an die
    Zahlung gehaengt. Die Sollstellungen sind danach wieder offen. Die Bankgebuehr (BA 941) wird
    nicht gebucht (Folgepunkt, Weiterbelastung Stufe 4d). Status der Zahlung: 'zurueckgegeben'.
    """
    from apps.buchhaltung.models import MietZahlung

    grund = _pflicht_grund(grund)
    datum = _datum(ruecklastschrift_datum, 'ruecklastschrift_datum')
    if user is None:
        raise ValidationError('Für die Rücklastschrift ist ein Benutzer erforderlich.')

    pk_id = MietZahlung.objects.values_list('personenkonto_id', flat=True).get(pk=zahlung.pk)
    _sperre_personenkonto(pk_id)
    ku = _sperre_kontoumsatz(kontoumsatz.pk) if kontoumsatz is not None else None
    z = MietZahlung.objects.select_for_update().select_related('objekt', 'personenkonto').get(pk=zahlung.pk)

    if z.quelle != 'lastschrift':
        raise ValidationError('Nur Lastschrift-Zahlungen können als Rücklastschrift gebucht werden.')
    if z.status != 'aktiv':
        raise ValidationError('Nur aktive Lastschrift-Zahlungen können als Rücklastschrift gebucht werden.')
    if datum < z.zahlungsdatum:
        raise ValidationError('Das Rücklastschriftdatum darf nicht vor dem Einzugsdatum liegen.')
    if datum > _heute():
        raise ValidationError('Das Rücklastschriftdatum darf nicht in der Zukunft liegen.')
    if bank_sachkonto is None:
        raise ValidationError('Für die Rücklastschrift ist ein Bank-Sachkonto erforderlich.')
    if bank_sachkonto.wirtschaftsjahr_id is None or bank_sachkonto.wirtschaftsjahr.objekt_id != z.objekt_id:
        raise ValidationError('Das Bank-Sachkonto gehört nicht zum Objekt der Zahlung.')
    _pruefe_bank_nicht_ust_verrechnungskonto(z.objekt, bank_sachkonto)
    if bank_sachkonto.kontonummer == KONTO_LASTSCHRIFT:
        raise ValidationError(f'Die Rücklastschrift wird gegen die Bank gebucht, nicht gegen {KONTO_LASTSCHRIFT}.')
    if ku is not None:
        _pruefe_ruecklastschrift_kontoumsatz(ku, z)

    _drehe_zuordnungen_zurueck(z, grund, user)
    kopf_gegen = _gegenbuchungen_zahlung(
        z, user, datum, mit_kopf=True, kopf_bank=bank_sachkonto, text_praefix='Rücklastschrift',
    )

    z.status = 'zurueckgegeben'
    z.storniert_am = timezone.now()
    z.storniert_von = user
    z.storniert_grund = grund
    z.storno_buchung = kopf_gegen
    z.betrag_zugeordnet = _NULL
    z.save(update_fields=[
        'status', 'storniert_am', 'storniert_von', 'storniert_grund', 'storno_buchung', 'betrag_zugeordnet',
    ])
    if ku is not None:
        _verbuche_kontoumsatz(ku, kopf_gegen, user)
    _sperre_autobuchung(z, 'ruecklastschrift', user)
    zahlung.refresh_from_db()
    return z


# ---------------------------------------------------------------------------
# Weiterbelastung der Ruecklastschriftgebuehr (Stufe 4d-2)
# ---------------------------------------------------------------------------

MSG_RLG_NUR_MIETER_VERTRETEN = (
    'Die Bankgebühr einer Rücklastschrift darf nur weiterbelastet werden, wenn der Mieter die Rückgabe zu '
    'vertreten hat (z. B. keine Deckung, unberechtigter Widerspruch, erloschenes Konto) — nicht bei einem '
    'Fehler des Vermieters (falscher Betrag, kein gültiges Mandat, Einzug vor Fälligkeit bzw. ohne '
    'Vorankündigung).'
)


def _pruefe_rlg_kontoumsatz(ku, z, betrag: Decimal) -> None:
    """Beleg der Bankgebuehr: Abbuchung (negativ) im Objekt der Zahlung, Betrag <= belastete Gebuehr, nur einmal."""
    from apps.buchhaltung.models import MietSollstellung

    if ku.objekt_id is not None and ku.objekt_id != z.objekt_id:
        raise ValidationError('Der Kontoumsatz gehört nicht zum Objekt der Zahlung.')
    if ku.betrag >= 0:
        raise ValidationError('Der Kontoumsatz ist keine Gebührenbelastung (Betrag muss negativ sein).')
    if betrag > -ku.betrag:
        raise ValidationError(
            f'Der weiterbelastete Betrag ({betrag} €) übersteigt die tatsächlich belastete Bankgebühr '
            f'({-ku.betrag} €) — Aufschläge sind nicht zulässig.'
        )
    if MietSollstellung.objects.filter(
        gebuehr_kontoumsatz=ku, storniert_am__isnull=True, typ='ruecklastschriftgebuehr',
    ).exists():
        raise ValidationError('Dieser Kontoumsatz ist bereits für eine Gebührenweiterbelastung verwendet worden.')


@transaction.atomic
def belaste_ruecklastschriftgebuehr(zahlung, betrag, datum, grund_code: str, user,
                                    gebuehr_kontoumsatz=None, beleg_hinweis: str = ''):
    """Belastet dem Mieter die Bankgebuehr einer Ruecklastschrift weiter (Nebenforderung 'ruecklastschriftgebuehr').

    Voraussetzungen: ``zahlung.quelle == 'lastschrift'`` und ``status == 'zurueckgegeben'``;
    ``grund_code`` aus ``RLG_GRUND_CODES`` (Pflicht — der Mieter muss die Rueckgabe zu vertreten haben,
    § 280 Abs. 1 BGB, NICHT bei Vermieterfehler); ``0 < betrag <=`` tatsaechlich belastete Bankgebuehr,
    ohne Aufschlag: mit ``gebuehr_kontoumsatz`` (negativer Bankumsatz) gilt ``betrag <= -ku.betrag``, ohne
    ihn ist ein ``beleg_hinweis`` Pflicht. Hoechstens eine aktive Weiterbelastung je Zahlung (und je
    Kontoumsatz). ``datum`` (Default heute): nicht vor dem Zahlungsdatum, nicht in der Zukunft.

    Die Bankgebuehr selbst wird NICHT gebucht oder saldiert (bleibt Aufwand im E-Banking-Zweig). Buchung
    und Tilgung der Nebenforderung siehe ``lege_nebenforderung_an`` und ``_buche_ist_zuordnung``.
    Rueckgabe: die ``MietSollstellung`` der Weiterbelastung.
    """
    from apps.buchhaltung.models import MietSollstellung, MietZahlung

    betrag = _geld(betrag, 'betrag')
    datum = _datum(datum, 'datum') if datum is not None else _heute()
    if user is None:
        raise ValidationError('Für die Gebührenweiterbelastung ist ein Benutzer erforderlich.')
    if grund_code not in RLG_GRUND_CODES:
        raise ValidationError(
            f'Der Grund (grund_code) ist Pflicht und muss einer von {", ".join(RLG_GRUND_CODES)} sein. '
            + MSG_RLG_NUR_MIETER_VERTRETEN
        )
    if betrag <= 0:
        raise ValidationError('Der weiterbelastete Betrag muss größer als 0 sein.')
    beleg_hinweis = (beleg_hinweis or '').strip()
    if gebuehr_kontoumsatz is None and not beleg_hinweis:
        raise ValidationError(
            'Als Nachweis der belasteten Bankgebühr ist ein Kontoumsatz oder ein Beleg-Hinweis erforderlich.'
        )

    # Sperrreihenfolge: Personenkonto -> Kontoumsatz -> Zahlung -> (neue Sollstellung)
    pk_id = MietZahlung.objects.values_list('personenkonto_id', flat=True).get(pk=zahlung.pk)
    _sperre_personenkonto(pk_id)
    ku = _sperre_kontoumsatz(gebuehr_kontoumsatz.pk) if gebuehr_kontoumsatz is not None else None
    z = (
        MietZahlung.objects.select_for_update(of=('self',))
        .select_related('objekt', 'personenkonto', 'mietvertrag').get(pk=zahlung.pk)
    )

    if z.quelle != 'lastschrift':
        raise ValidationError('Nur bei einer Rücklastschrift (Lastschrift-Zahlung) kann eine Gebühr weiterbelastet werden.')
    if z.status != 'zurueckgegeben':
        raise ValidationError(
            'Die Gebühr kann nur für eine zurückgegebene Lastschrift weiterbelastet werden — '
            'zuerst die Rücklastschrift buchen.'
        )
    if datum < z.zahlungsdatum:
        raise ValidationError('Das Weiterbelastungsdatum darf nicht vor dem Einzugsdatum liegen.')
    if datum > _heute():
        raise ValidationError('Das Weiterbelastungsdatum darf nicht in der Zukunft liegen.')
    if MietSollstellung.objects.filter(
        bezug_zahlung=z, typ='ruecklastschriftgebuehr', storniert_am__isnull=True,
    ).exists():
        raise ValidationError('Für diese Rücklastschrift wurde die Gebühr bereits weiterbelastet.')
    if ku is not None:
        _pruefe_rlg_kontoumsatz(ku, z, betrag)

    return ss_service.lege_nebenforderung_an(
        z.mietvertrag, 'ruecklastschriftgebuehr', betrag, datum, user,
        bezug_zahlung=z, grund_code=grund_code, beleg_hinweis=beleg_hinweis, gebuehr_kontoumsatz=ku,
    )


@transaction.atomic
def storniere_ruecklastschriftgebuehr(sollstellung, grund: str, user):
    """Nimmt eine Weiterbelastung zurueck (nur typ 'ruecklastschriftgebuehr', nur solange ``ist_betrag == 0``).

    Service-Pfad ohne REST-Endpunkt; Soll-Methode mit Gegenbuchung (``nicht_steuerbar``). Ist die Gebuehr
    schon (teilweise) bezahlt, zuerst die Zuordnung aufheben bzw. die Zahlung stornieren. Danach ist eine
    neue Weiterbelastung der Zahlung moeglich.
    """
    grund = _pflicht_grund(grund)
    if sollstellung.typ != 'ruecklastschriftgebuehr':
        raise ValidationError('Das ist keine Rücklastschriftgebühr.')
    _sperre_personenkonto(sollstellung.personenkonto_id)
    return ss_service.storniere_nebenforderung(sollstellung, user, grund)


# ---------------------------------------------------------------------------
# Guthaben verrechnen
# ---------------------------------------------------------------------------

@transaction.atomic
def verrechne_guthaben(zahlung, user, verrechnungsdatum: Optional[date] = None, sollstellungs_ids=None):
    """Verrechnet das Guthaben (``MietZahlung.guthaben`` = ``betrag - betrag_zugeordnet - betrag_ausgezahlt``) einer aktiven Zahlung auf offene Sollstellungen.

    Gleiche Tilgungs- und Rechenregel wie bei der Erfassung (faellig bezogen auf das
    Verrechnungsdatum). Zuordnungen tragen ``verrechnet_am``. Methode 'soll': keine Hauptbuchung.
    Methode 'ist': EIGENSTAENDIGE Buchungen (ohne Parent, ``miet_zahlung`` gesetzt) "Personenkonto an
    Erloeskonto bzw. 1776" zum Verrechnungsdatum, Konten strikt im Wirtschaftsjahr dieses Datums
    (J2-Default: die USt auf Guthaben entsteht erst hier). ``verrechnungsdatum`` Default heute,
    nicht vor dem Zahlungsdatum. Rueckgabe: die ``MietZahlung``.
    """
    z, _ku = _sperre_zahlung(zahlung)
    if z.status != 'aktiv':
        raise ValidationError('Nur aktive Mietzahlungen können verrechnet werden.')
    if z.quelle == 'kaution':
        raise ValidationError(MSG_ZAHLUNG_NUR_UEBER_KAUTION)
    guthaben = z.guthaben      # GA-1: bereits ausgezahltes Guthaben ist nicht mehr verrechenbar
    if guthaben <= 0:
        raise ValidationError('Die Zahlung hat kein Guthaben.')
    verrechnungsdatum = _datum(verrechnungsdatum, 'verrechnungsdatum') if verrechnungsdatum else _heute()
    if verrechnungsdatum < z.zahlungsdatum:
        raise ValidationError('Das Verrechnungsdatum darf nicht vor dem Zahlungsdatum liegen.')
    wj = _offenes_wj(z.objekt, verrechnungsdatum, 'die Verrechnung vom')

    ziele = _lade_zielmenge(z.mietvertrag_id, sollstellungs_ids, verrechnungsdatum)
    if not ziele:
        raise ValidationError('Es gibt keine offene Sollstellung, auf die das Guthaben verrechnet werden könnte.')
    rahmen = _Rahmen(datum=verrechnungsdatum, wj=wj, belegnr=z.buchung.belegnr, parent=None)
    zugeordnet = _tilge(z, guthaben, ziele, user, rahmen, verrechnet_am=verrechnungsdatum)
    if zugeordnet:
        z.betrag_zugeordnet += zugeordnet
        z.save(update_fields=['betrag_zugeordnet'])
    zahlung.refresh_from_db()
    return z


# ---------------------------------------------------------------------------
# Lese-Hilfe: Guthaben auf USt-pflichtigen Vertraegen (J2)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MietGuthaben:
    """Guthaben einer Mietzahlung auf einem Vertrag mit USt-Option (Warnliste zum Monatsende)."""
    zahlung_id: UUID
    personenkonto_id: UUID
    kontonummer: str
    mietvertrag_id: UUID
    vertragsnummer: str
    mieter: str
    zahlungsdatum: date
    betrag: Decimal
    guthaben: Decimal
    ust_satz: Decimal
    buchungsmethode: str       # 'soll' | 'ist' (Objekt-Methode)


def _auszahlung_wirksam_zum_stichtag(auszahlung, stichtag: date) -> bool:
    """True, wenn die Guthaben-Auszahlung am ``stichtag`` das Guthaben mindert: Auszahlungsdatum <= Stichtag und zum Stichtag nicht storniert.
    Storno-Zeitpunkt = Buchungsdatum der Storno-Gegenbuchung (bei Ruecklauf das Datum des Eingangs), sonst der Tag von ``storniert_am``."""
    if auszahlung.datum > stichtag:
        return False
    if auszahlung.storniert_am is None:
        return True
    storno_datum = auszahlung.storno_buchung.buchungsdatum if auszahlung.storno_buchung_id else auszahlung.storniert_am.date()
    return storno_datum > stichtag


def _ausgezahlt_zum_stichtag(zahlung, stichtag: date) -> Decimal:
    """GA-3: Summe der Teile von Guthaben-Auszahlungen dieser Zahlung, die am Stichtag wirksam waren (``auszahlungsteile`` vorab geladen)."""
    return sum((t.betrag for t in zahlung.auszahlungsteile.all() if _auszahlung_wirksam_zum_stichtag(t.auszahlung, stichtag)), _NULL)


def miet_guthaben_uebersicht(objekt, stichtag: date) -> list[MietGuthaben]:
    """Guthaben (nicht zugeordneter und nicht ausgezahlter Rest) aktiver Mietzahlungen auf Vertraegen mit USt-Option (nur lesend).

    Stand zum ``stichtag``: beruecksichtigt werden Zahlungen mit Zahlungsdatum <= Stichtag, die
    zum Stichtag noch nicht storniert waren; Zuordnungen zaehlen ab ihrem Wirksamkeitsdatum
    (``verrechnet_am`` bzw. Zahlungsdatum) und entfallen, wenn sie am Stichtag schon storniert waren. Teile von Guthaben-Auszahlungen (GA-3) mindern das
    Guthaben ab ihrem Auszahlungsdatum und entfallen, wenn die Auszahlung am Stichtag schon storniert war (``_auszahlung_wirksam_zum_stichtag``).
    Liefert nur Zahlungen mit Guthaben > 0, sortiert nach Zahlungsdatum. Gutschriften aus der BK-Abrechnung (quelle 'bk_erstattung', 6c-4) fehlen
    bewusst: ihre Umsatzsteuer ist bereits zum Abrechnungsdatum gemindert (kein J2-Guthaben).
    """
    from apps.buchhaltung.models import MietZahlung

    zahlungen = (
        MietZahlung.objects.filter(
            objekt=objekt, zahlungsdatum__lte=stichtag, mietvertrag__umsatzsteuer_option=True,
        )
        .exclude(quelle='bk_erstattung')    # 6c-4: die USt der BK-Gutschrift ist zu D gemindert (Annahme Q52/S9), kein J2-Guthaben (auch stornierte/Korrekturgutschriften)
        .select_related('personenkonto', 'mietvertrag__mieter')
        .prefetch_related('zuordnungen', 'auszahlungsteile__auszahlung__storno_buchung')
        .order_by('zahlungsdatum', 'erstellt_am')
    )
    methode = 'soll' if (objekt.umsatzsteuer_pflichtig and objekt.versteuerung == 'soll') else 'ist'
    ergebnis = []
    for z in zahlungen:
        if z.storniert_am is not None and z.storniert_am.date() <= stichtag:
            continue
        zugeordnet = _NULL
        for zu in z.zuordnungen.all():
            wirksam = zu.verrechnet_am or z.zahlungsdatum
            if wirksam > stichtag:
                continue
            if zu.storniert_am is not None and zu.storniert_am.date() <= stichtag:
                continue
            zugeordnet += zu.betrag
        guthaben = z.betrag - zugeordnet - _ausgezahlt_zum_stichtag(z, stichtag)
        if guthaben <= 0:
            continue
        mv = z.mietvertrag
        ergebnis.append(MietGuthaben(
            zahlung_id=z.id, personenkonto_id=z.personenkonto_id, kontonummer=z.personenkonto.kontonummer,
            mietvertrag_id=mv.id, vertragsnummer=mv.vertragsnummer, mieter=str(mv.mieter),
            zahlungsdatum=z.zahlungsdatum, betrag=z.betrag, guthaben=guthaben,
            ust_satz=mv.ust_satz, buchungsmethode=methode,
        ))
    return ergebnis


# ---------------------------------------------------------------------------
# Lese-Hilfe: Tilgungsvorschau (Stufe 4b, nur Anzeige)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TilgungsVorschauZeile:
    """Eine offene Sollstellung in Tilgungsreihenfolge mit dem vorgesehenen Betrag."""
    sollstellung_id: UUID
    opos_nr: str
    typ: str
    periode: date
    faellig_am: date
    rest: Decimal
    vorgesehen: Decimal
    im_verwendungszweck_genannt: bool = False


@dataclass(frozen=True)
class TilgungsVorschau:
    """Ergebnis von ``tilgungsvorschau``: Zeilen, Guthaben-Rest und Hinweise (z.B. J2)."""
    betrag: Decimal
    zeilen: tuple
    guthaben: Decimal
    hinweise: tuple


def tilgungsvorschau(mietvertrag_id, betrag, stichtag, referenzierte_opos_nrs=(), *,
                     sollstellungen=None, umsatzsteuer_option=None) -> TilgungsVorschau:
    """Zeigt, wie ``betrag`` bei Standard-Tilgung auf die offenen Sollstellungen verteilt WUERDE.

    Reine Lesefunktion: keine Sperre, kein Schreiben. Filter und Reihenfolge wie ``_lade_zielmenge``
    ohne ``sollstellungs_ids`` (nicht stornierte Sollstellungen mit Rest > 0, sortiert nach
    ``_sollstellung_sortierung``: faellige zuerst, Kosten -> Zinsen -> Hauptforderung, aelteste zuerst).
    ``referenzierte_opos_nrs`` werden nur markiert ("im Verwendungszweck genannt"); sie veraendern die
    Verteilung NICHT (keine § 366-Bestimmung, Entscheidung Stufe 4f). Ein Rest nach der letzten Zeile
    ist Guthaben; bei Vertrag mit USt-Option kommt der J2-Hinweis (USt entsteht erst bei Verrechnung).

    Fuer Listenansichten (Stufe 4b-2) koennen ``sollstellungen`` (Sollstellungen dieses Vertrags, noch
    ungefiltert) und ``umsatzsteuer_option`` vorab gesammelt uebergeben werden: dann entfallen die
    Einzelabfragen (kein N+1). Ergebnis und Filter sind identisch.
    """
    from apps.buchhaltung.models import MietSollstellung
    from apps.personen.models import Mietvertrag

    betrag = _geld(betrag, 'betrag')
    stichtag = _datum(stichtag, 'stichtag')
    if betrag <= 0:
        raise ValidationError('betrag: ein positiver Betrag ist erforderlich.')
    genannt = {str(n) for n in (referenzierte_opos_nrs or ())}

    if sollstellungen is None:
        sollstellungen = MietSollstellung.objects.filter(mietvertrag_id=mietvertrag_id, storniert_am__isnull=True)
    sollstellungen = [
        ss for ss in sollstellungen if ss.storniert_am is None and ss.ist_betrag < ss.summe_brutto
        and not _vortrag_vor_stichtag(ss, stichtag)       # steuerpflichtiger Saldovortrag nach dem Stichtag (4f-5a)
    ]
    sollstellungen.sort(key=lambda ss: _sollstellung_sortierung(ss, stichtag))

    verfuegbar = betrag
    zeilen = []
    for ss in sollstellungen:
        rest = ss.summe_brutto - ss.ist_betrag
        teil = min(verfuegbar, rest)
        verfuegbar -= teil
        zeilen.append(TilgungsVorschauZeile(
            sollstellung_id=ss.id, opos_nr=ss.opos_nr, typ=ss.typ, periode=ss.periode,
            faellig_am=ss.faellig_am, rest=rest, vorgesehen=teil,
            im_verwendungszweck_genannt=ss.opos_nr in genannt,
        ))

    hinweise = []
    if verfuegbar > 0:
        if umsatzsteuer_option is None:
            mv = Mietvertrag.objects.filter(pk=mietvertrag_id).only('umsatzsteuer_option').first()
            umsatzsteuer_option = mv is not None and mv.umsatzsteuer_option
        if umsatzsteuer_option:
            hinweise.append(
                'Guthaben auf einem Vertrag mit Umsatzsteuer-Option: Die USt entsteht erst bei der '
                'Verrechnung des Guthabens (J2), nicht beim Zahlungseingang.'
            )
    return TilgungsVorschau(betrag=betrag, zeilen=tuple(zeilen), guthaben=verfuegbar, hinweise=tuple(hinweise))
