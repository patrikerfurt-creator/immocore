"""Mieter-Rücklastschrift-Hinweis bestätigen (Stufe 4f-2a) — FINANZWIRKSAM, nur auf expliziten Aufruf.

Dünne Orchestrierung um die vorhandenen Kerne (unverändert):

* ``ruecklastschrift_miet_zahlung``       bucht die Rücklastschrift (Gegenbuchungen, Status ``zurueckgegeben``)
* ``belaste_ruecklastschriftgebuehr``     optionale Weiterbelastung der Bankgebühr (Nebenforderung)
* ``_ermittle_bank_sachkonto``            Bank-Sachkonto aus dem Kontoumsatz bzw. dem Bankkonto

Aufgerufen wird ``bestaetige_hinweis`` NUR vom REST-Endpunkt ``POST .../bestaetigen/`` (Klick des Benutzers),
nie aus Import, Erkennung oder Upload. ``bestaetigen_vorschau`` ist rein lesend.

Ablauf in EINER Transaktion, Sperrreihenfolge: Hinweis -> Personenkonto -> Kontoumsatz -> Zahlung (danach die
Sperren der Kerne in derselben Reihenfolge). Entschieden wird nach dem Zustand unter Sperre, das Feld ``ergebnis``
des Hinweises ist nur Vorfilter. Fehler in irgendeinem Schritt (Rücklastschrift, Gebühr, Mandat) rollen ALLES
zurück. Es gibt KEIN Undo (die Zahlung ist danach ``zurueckgegeben``, Endzustand).

Modi:
  ``buchen``          Rücklastschrift buchen (Zahlung muss ``aktiv`` sein). Bank-Gegenbein immer Bank (18xxx), nie 13650.
  ``nur_verknuepfen`` die Rücklastschrift wurde schon manuell gebucht (Zahlung ``zurueckgegeben``): es wird NICHTS
                      gebucht, der Hinweis wird nur auf ``uebernommen`` gesetzt (``ruecklastschrift_buchung`` =
                      ``zahlung.storno_buchung``). Keine Gebühr, keine Mandatssperre.

Mandatssperre (Nutzerentscheidung C9): bei ``buchen`` und R-Code AC04/MD01/MD07 wird das vertragsgebundene aktive
Mieter-Mandat des Mietvertrags der Zahlung in derselben Transaktion deaktiviert (``SEPAMandat.aktiv = False``).

Datenschutz: keine Klarnamen und keine IBAN in Logger-Nachrichten.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.buchhaltung.services.miet_ruecklastschrift_hinweis_verwerfen_service import HinweisNichtOffenFehler

logger = logging.getLogger(__name__)

MODUS_BUCHEN = 'buchen'
MODUS_NUR_VERKNUEPFEN = 'nur_verknuepfen'
MODI = (MODUS_BUCHEN, MODUS_NUR_VERKNUEPFEN)

# Ergebnisse, die NUR verworfen werden dürfen (Vorfilter; die Zahlung wird trotzdem unter Sperre geprüft).
GESPERRTE_ERGEBNISSE = ('betrag_abweichend', 'storniert', 'keine_lastschrift', 'doppelt')

# R-Code-Regeln (Nutzerentscheidung C2; Anwalt bestätigt vor Prod).
R_CODES_GEBUEHR_GESPERRT = ('MD01', 'MD06', 'MD07', 'AG01', 'AM05', 'BE05')
R_CODE_GRUND_VORBELEGUNG = {'AM04': 'keine_deckung', 'AC04': 'konto_erloschen', 'MS02': 'widerspruch_unberechtigt'}
# Mandatssperre (Nutzerentscheidung C9).
R_CODES_MANDAT_SPERRE = ('AC04', 'MD01', 'MD07')

KONTOUMSATZ_TOLERANZ_TAGE = 3


class BestaetigenKonfliktFehler(ValidationError):
    """Konflikt mit dem aktuellen Zustand (REST: 409): Zahlung storniert, Zahlung schon vergeben."""


@dataclass
class BestaetigungsErgebnis:
    """Ergebnis von ``bestaetige_hinweis``."""
    hinweis: object
    zahlung: object
    modus: str
    mandat_gesperrt: bool = False
    mandat_referenz: str = ''
    gebuehr_sollstellung: object = None


# ---------------------------------------------------------------------------
# Kleine Helfer / R-Code-Regeln (reine Funktionen)
# ---------------------------------------------------------------------------

def normalisiere_r_code(r_code) -> str:
    return str(r_code or '').strip().upper()


def _norm_iban(iban) -> str:
    from apps.buchhaltung.services.miet_erkennungs_service import normalisiere_iban
    return normalisiere_iban(iban)


def gebuehr_regel(r_code) -> dict:
    """Gebührenregel zum R-Code: ``erlaubt`` (False = hart gesperrt), ``grund_code`` (Vorbelegung oder None)."""
    code = normalisiere_r_code(r_code)
    if code in R_CODES_GEBUEHR_GESPERRT:
        return {
            'erlaubt': False, 'grund_code': None,
            'sperrgrund': (
                f'Bei Rückgabegrund {code} darf die Bankgebühr nicht weiterbelastet werden '
                '(kein vom Mieter zu vertretender Grund).'
            ),
        }
    return {'erlaubt': True, 'grund_code': R_CODE_GRUND_VORBELEGUNG.get(code), 'sperrgrund': ''}


def mandat_wird_gesperrt_bei(r_code) -> bool:
    return normalisiere_r_code(r_code) in R_CODES_MANDAT_SPERRE


def _als_uuid(wert, name: str):
    if wert is None or wert == '':
        return None
    try:
        return wert if isinstance(wert, UUID) else UUID(str(wert))
    except ValueError:
        raise ValidationError(f'{name}: keine gültige ID.')


def _betrag(wert, name: str) -> Decimal:
    if wert is None or (isinstance(wert, str) and not wert.strip()):
        raise ValidationError(f'{name}: ein Betrag ist erforderlich.')
    if isinstance(wert, float):
        raise ValidationError(f'{name}: ungültiger Betrag.')
    try:
        betrag = wert if isinstance(wert, Decimal) else Decimal(str(wert).strip())
    except InvalidOperation:
        raise ValidationError(f'{name}: ungültiger Betrag.')
    if not betrag.is_finite() or betrag != betrag.quantize(Decimal('0.01')):
        raise ValidationError(f'{name}: Beträge dürfen höchstens zwei Nachkommastellen haben.')
    return betrag


def _text(wert) -> str:
    return wert.strip() if isinstance(wert, str) else ''


# ---------------------------------------------------------------------------
# Datum, Bank-Sachkonto
# ---------------------------------------------------------------------------

def ermittle_ruecklastschrift_datum(hinweis, eingabe=None) -> date:
    """Datum der Rücklastschrift: Buchungsdatum der camt.054, ersatzweise Valuta, sonst die Eingabe."""
    datum = hinweis.buchungsdatum or hinweis.valutadatum
    if datum is None:
        if eingabe is None:
            raise ValidationError('Der Hinweis enthält kein Datum — bitte das Rücklastschriftdatum (datum) angeben.')
        return eingabe
    if eingabe is not None and eingabe != datum:
        raise ValidationError(
            f'Das Rücklastschriftdatum ist durch die camt.054 vorgegeben ({datum:%d.%m.%Y}) und nicht änderbar.'
        )
    return datum


def finde_bankkonto(hinweis, objekt):
    """Bankkonto des Objekts mit der IBAN der camt.054; fremde/unbekannte IBAN -> Fehler."""
    from apps.objekte.models import Bankkonto

    iban = _norm_iban(hinweis.konto_iban)
    if iban:
        for bk in Bankkonto.objects.filter(objekt=objekt).order_by('reihenfolge', 'bezeichnung'):
            if _norm_iban(bk.iban) == iban:
                return bk
    raise ValidationError('Die IBAN der camt.054 gehört zu keinem Bankkonto des Objekts der Lastschrift-Zahlung.')


def ermittle_bank_sachkonto_fuer_hinweis(hinweis, zahlung, datum: date, kontoumsatz=None):
    """Bank-Sachkonto (18xxx) im Wirtschaftsjahr des Rücklastschriftdatums. Nie 13650.

    Mit Kontoumsatz: ``_ermittle_bank_sachkonto(ku)`` (Bankkonto des Umsatzes). Ohne: über das Bankkonto des
    Objekts mit der IBAN der camt.054 (gleiche Ermittlung, Umsatz-Ersatz mit Objekt/Bankkonto/Datum).
    """
    from apps.buchhaltung.services.ebanking_buchungs_service import _ermittle_bank_sachkonto

    if kontoumsatz is not None:
        konto = _ermittle_bank_sachkonto(kontoumsatz)
    else:
        bankkonto = finde_bankkonto(hinweis, zahlung.objekt)
        konto = _ermittle_bank_sachkonto(SimpleNamespace(objekt=zahlung.objekt, bankkonto=bankkonto, buchungsdatum=datum))
    if konto is None:
        raise ValidationError(
            f'Kein Bank-Sachkonto (18xxx) im Wirtschaftsjahr {datum.year} des Objekts gefunden — '
            'die Rücklastschrift wird strikt im Jahr des Rücklastschriftdatums gebucht.'
        )
    return konto


# ---------------------------------------------------------------------------
# Kontoumsatz (camt.053-Rückbuchung)
# ---------------------------------------------------------------------------

def finde_kontoumsatz_kandidaten(hinweis, zahlung, datum: date) -> list:
    """Noch unverknüpfte, offene Rückbuchungs-Umsätze: Objekt, Betrag = -Zahlungsbetrag, Bankkonto = IBAN der camt.054,
    Buchungsdatum höchstens 3 Tage vom Hinweisdatum entfernt. Nur lesend."""
    from apps.buchhaltung.models import Kontoumsatz
    from apps.buchhaltung.services.miet_zahlung_service import _KONTOUMSATZ_OFFEN

    bezug = hinweis.buchungsdatum or datum
    toleranz = timedelta(days=KONTOUMSATZ_TOLERANZ_TAGE)
    iban = _norm_iban(hinweis.konto_iban)
    qs = (
        Kontoumsatz.objects.filter(
            objekt_id=zahlung.objekt_id, betrag=-zahlung.betrag, status__in=_KONTOUMSATZ_OFFEN,
            buchungsdatum__gte=bezug - toleranz, buchungsdatum__lte=bezug + toleranz,
            miet_zahlung__isnull=True,
        )
        .select_related('bankkonto').order_by('buchungsdatum', 'importiert_am', 'id')
    )
    return [ku for ku in qs if iban and ku.bankkonto is not None and _norm_iban(ku.bankkonto.iban) == iban]


def pruefe_kontoumsatz_fuer_hinweis(ku, hinweis, zahlung, datum: date) -> None:
    """Der gewählte Umsatz (unter Sperre) muss zur Rückbuchung passen; sonst ``ValidationError`` (400)."""
    from apps.buchhaltung.models import MietZahlung
    from apps.buchhaltung.services.miet_zahlung_service import _KONTOUMSATZ_OFFEN

    if MietZahlung.objects.filter(kontoumsatz=ku).exists():
        raise ValidationError('Der Kontoumsatz ist bereits mit einer Mietzahlung verknüpft.')
    if ku.status not in _KONTOUMSATZ_OFFEN:
        raise ValidationError(
            f'Der Kontoumsatz hat den Status „{ku.get_status_display()}“ und kann nicht als Rücklastschrift '
            'verbucht werden.'
        )
    if ku.objekt_id != zahlung.objekt_id:
        raise ValidationError('Der Kontoumsatz gehört nicht zum Objekt der Lastschrift-Zahlung.')
    if ku.betrag >= 0 or -ku.betrag != zahlung.betrag:
        raise ValidationError(
            f'Der Betrag des Kontoumsatzes ({ku.betrag} €) passt nicht zur Rücklastschrift (-{zahlung.betrag} €).'
        )
    if ku.buchungsdatum != datum:
        raise ValidationError(
            f'Das Buchungsdatum des Kontoumsatzes ({ku.buchungsdatum:%d.%m.%Y}) weicht vom Rücklastschriftdatum '
            f'({datum:%d.%m.%Y}) ab.'
        )
    if ku.bankkonto is None or _norm_iban(ku.bankkonto.iban) != _norm_iban(hinweis.konto_iban):
        raise ValidationError('Der Kontoumsatz gehört nicht zum Bankkonto der camt.054 (IBAN).')


# ---------------------------------------------------------------------------
# Zahlung wählen und prüfen
# ---------------------------------------------------------------------------

def waehle_zahlung_id(hinweis, zahlung_id):
    """ID der Zahlung: Vorschlag des Hinweises, sonst die gewählte Zahlung aus den Kandidaten ``in_frage``.

    Bei mehrdeutigem Hinweis ist ``zahlung_id`` Pflicht (nichts wird vorgewählt)."""
    gewaehlt = _als_uuid(zahlung_id, 'zahlung_id')
    if hinweis.miet_zahlung_id:
        if gewaehlt is not None and gewaehlt != hinweis.miet_zahlung_id:
            raise ValidationError('Die gewählte Zahlung passt nicht zum Hinweis.')
        return hinweis.miet_zahlung_id
    if gewaehlt is None:
        raise ValidationError('Der Hinweis ist mehrdeutig: bitte die Lastschrift-Zahlung wählen (zahlung_id).')
    in_frage = {str(k.get('zahlung_id')) for k in (hinweis.kandidaten or []) if k.get('in_frage')}
    if str(gewaehlt) not in in_frage:
        raise ValidationError('Die gewählte Zahlung kommt für diesen Hinweis nicht in Frage.')
    return gewaehlt


def pruefe_zahlung_fuer_modus(hinweis, zahlung, modus: str) -> None:
    """Zustand der (gesperrten) Zahlung gegen den Modus. 409 bei storniert, sonst 400."""
    if zahlung.quelle != 'lastschrift':
        raise ValidationError('Nur Lastschrift-Zahlungen können als Rücklastschrift bestätigt werden.')
    if zahlung.status == 'storniert':
        raise BestaetigenKonfliktFehler('Die Lastschrift-Zahlung wurde inzwischen storniert.')
    if hinweis.objekt_id is not None and hinweis.objekt_id != zahlung.objekt_id:
        raise ValidationError('Hinweis und Lastschrift-Zahlung gehören zu verschiedenen Objekten.')
    if hinweis.betrag_original != zahlung.betrag:
        raise ValidationError(
            f'Der zurückgegebene Betrag ({hinweis.betrag_original} €) weicht vom Betrag der Zahlung '
            f'({zahlung.betrag} €) ab.'
        )
    if modus == MODUS_BUCHEN and zahlung.status != 'aktiv':
        raise ValidationError(
            'Die Lastschrift-Zahlung ist bereits als Rücklastschrift gebucht — bitte den Hinweis nur verknüpfen '
            f'(modus „{MODUS_NUR_VERKNUEPFEN}“).'
        )
    if modus == MODUS_NUR_VERKNUEPFEN and zahlung.status != 'zurueckgegeben':
        raise ValidationError(
            'Die Lastschrift-Zahlung ist noch nicht als Rücklastschrift gebucht — nur Buchen ist möglich '
            f'(modus „{MODUS_BUCHEN}“).'
        )


def _verknuepfe_hinweis_mit_zahlung(hinweis, zahlung) -> None:
    """Setzt ``hinweis.miet_zahlung`` im Savepoint; der Unique-Riegel je aktiver Zahlung wird zu 409."""
    hinweis.miet_zahlung = zahlung
    try:
        with transaction.atomic():
            hinweis.save(update_fields=['miet_zahlung'])
    except IntegrityError:
        raise BestaetigenKonfliktFehler('Zu dieser Lastschrift-Zahlung liegt bereits ein anderer aktiver Hinweis vor.')


# ---------------------------------------------------------------------------
# Gebühr
# ---------------------------------------------------------------------------

def beleg_hinweis_vorschlag(hinweis) -> str:
    teile = [f'camt.054 Import {hinweis.import_log_id}']
    if hinweis.e2e:
        teile.append(f'E2E {hinweis.e2e}')
    if hinweis.gebuehr is not None:
        teile.append(f'Chrgs {hinweis.gebuehr} €')
    return ', '.join(teile)


def pruefe_gebuehr(hinweis, gebuehr) -> dict:
    """Normalisiert und prüft den Gebührenblock (vor jeder Buchung): R-Code-Sperre, Obergrenze, Grund, Beleg."""
    from apps.buchhaltung.services.miet_zahlung_service import RLG_GRUND_CODES

    if not isinstance(gebuehr, dict):
        raise ValidationError('gebuehr muss ein Objekt {betrag, grund_code, beleg_hinweis} sein.')
    regel = gebuehr_regel(hinweis.r_code)
    if not regel['erlaubt']:
        raise ValidationError(regel['sperrgrund'])
    betrag = _betrag(gebuehr.get('betrag'), 'gebuehr.betrag')
    if betrag <= 0:
        raise ValidationError('Der weiterbelastete Betrag muss größer als 0 sein.')
    if hinweis.gebuehr is not None and betrag > hinweis.gebuehr:
        raise ValidationError(
            f'Der weiterbelastete Betrag ({betrag} €) übersteigt die laut camt.054 belastete Bankgebühr '
            f'({hinweis.gebuehr} €) — Aufschläge sind nicht zulässig.'
        )
    grund_code = _text(gebuehr.get('grund_code'))
    if grund_code not in RLG_GRUND_CODES:
        raise ValidationError(
            f'gebuehr.grund_code ist Pflicht und muss einer von {", ".join(RLG_GRUND_CODES)} sein '
            '(der Mieter muss die Rückgabe zu vertreten haben).'
        )
    beleg = _text(gebuehr.get('beleg_hinweis'))
    if hinweis.gebuehr is None and not beleg:
        raise ValidationError(
            'Die camt.054 nennt keine Bankgebühr: als Nachweis ist ein Beleg-Hinweis (gebuehr.beleg_hinweis) erforderlich.'
        )
    return {'betrag': betrag, 'grund_code': grund_code, 'beleg_hinweis': beleg or beleg_hinweis_vorschlag(hinweis)}


def _belaste_gebuehr(zahlung, gebuehr: dict, datum: date, user):
    from apps.buchhaltung.services.miet_zahlung_service import belaste_ruecklastschriftgebuehr

    return belaste_ruecklastschriftgebuehr(
        zahlung, gebuehr['betrag'], datum, gebuehr['grund_code'], user, beleg_hinweis=gebuehr['beleg_hinweis'],
    )


# ---------------------------------------------------------------------------
# Mandatssperre (C9)
# ---------------------------------------------------------------------------

def finde_zu_sperrendes_mandat(zahlung, r_code):
    """Aktives vertragsgebundenes Mieter-Mandat des Mietvertrags der Zahlung bei AC04/MD01/MD07, sonst None.

    Nur ``mandat_fuer_mietvertrag`` (nie Sammel-/EV-/WEG-Mandate)."""
    if not mandat_wird_gesperrt_bei(r_code):
        return None
    from apps.personen.services.sepa_mandat import mandat_fuer_mietvertrag

    return mandat_fuer_mietvertrag(zahlung.mietvertrag)


def sperre_mandat(mandat, hinweis) -> bool:
    """Deaktiviert das Mandat (``aktiv=False``) unter Zeilensperre. Das Modell kennt kein Sperrdatum/-grund-Feld."""
    from apps.personen.models import SEPAMandat

    gesperrt = SEPAMandat.objects.select_for_update().get(pk=mandat.pk)
    if not gesperrt.aktiv or gesperrt.mietvertrag_id is None:
        return False
    gesperrt.aktiv = False
    gesperrt.save(update_fields=['aktiv'])
    logger.info(
        'Mieter-Mandat %s nach Rücklastschrift %s (camt.054-Hinweis %s) gesperrt.',
        gesperrt.mandatsreferenz, normalisiere_r_code(hinweis.r_code), hinweis.pk,
    )
    return True


# ---------------------------------------------------------------------------
# Bestätigen
# ---------------------------------------------------------------------------

def _sperre_hinweis(hinweis):
    from apps.buchhaltung.models import MietRuecklastschriftHinweis

    return MietRuecklastschriftHinweis.objects.select_for_update().get(pk=hinweis.pk)


def _pruefe_hinweis_bestaetigbar(hinweis) -> None:
    if hinweis.status != 'offen':
        raise HinweisNichtOffenFehler(
            f"Der Hinweis hat den Status '{hinweis.get_status_display()}' und kann nur im Status 'Offen' bestätigt werden."
        )
    if hinweis.ergebnis in GESPERRTE_ERGEBNISSE:
        raise ValidationError(
            f'Ein Hinweis mit dem Ergebnis „{hinweis.get_ergebnis_display()}“ kann nicht gebucht werden '
            '— er kann nur verworfen werden.'
        )


def _sperre_zahlung_und_umsatz(zahlung_pk, kontoumsatz):
    """Sperrreihenfolge: Personenkonto -> Kontoumsatz -> Zahlung. Liefert (Zahlung, Kontoumsatz oder None)."""
    from apps.buchhaltung.models import MietZahlung
    from apps.buchhaltung.services.miet_zahlung_service import _sperre_kontoumsatz, _sperre_personenkonto

    try:
        pk_id = MietZahlung.objects.values_list('personenkonto_id', flat=True).get(pk=zahlung_pk)
    except MietZahlung.DoesNotExist:
        raise ValidationError('Die Lastschrift-Zahlung wurde nicht gefunden.')
    _sperre_personenkonto(pk_id)
    ku = _sperre_kontoumsatz(kontoumsatz.pk) if kontoumsatz is not None else None
    z = (
        MietZahlung.objects.select_for_update(of=('self',))
        .select_related('objekt', 'personenkonto', 'mietvertrag').get(pk=zahlung_pk)
    )
    return z, ku


def _kontoumsatz_vorgabe(kontoumsatz, ohne_kontoumsatz_grund: str) -> str:
    """Kontoumsatz ist Pflicht, Ausweg nur mit Begründung. Liefert die Begründung ('' bei Kontoumsatz)."""
    ohne = _text(ohne_kontoumsatz_grund)
    if kontoumsatz is not None and ohne:
        raise ValidationError('Entweder einen Kontoumsatz verknüpfen oder „ohne Kontoumsatz“ begründen — nicht beides.')
    if kontoumsatz is None and not ohne:
        raise ValidationError(
            'Bitte den Kontoumsatz der Rückbuchung verknüpfen (kontoumsatz_id) oder eine Begründung für „ohne '
            'Kontoumsatz“ angeben (ohne_kontoumsatz_grund): ein ungebundener Umsatz könnte im E-Banking ein zweites '
            'Mal gegen die Bank gebucht werden.'
        )
    return ohne


def _grund_text(grund: str, hinweis, ohne_kontoumsatz_grund: str) -> str:
    text = f'{grund} [camt.054-Hinweis {hinweis.pk}, R-Code {normalisiere_r_code(hinweis.r_code) or "-"}]'
    if ohne_kontoumsatz_grund:
        text += f' [ohne Kontoumsatz: {ohne_kontoumsatz_grund}]'
    return text


def _schliesse_hinweis_ab(hinweis, user, ruecklastschrift_buchung, gebuehr_sollstellung) -> None:
    hinweis.status = 'uebernommen'
    hinweis.uebernommen_am = timezone.now()
    hinweis.uebernommen_von = user
    hinweis.ruecklastschrift_buchung = ruecklastschrift_buchung
    hinweis.gebuehr_sollstellung = gebuehr_sollstellung
    hinweis.save(update_fields=[
        'status', 'uebernommen_am', 'uebernommen_von', 'ruecklastschrift_buchung', 'gebuehr_sollstellung',
    ])


def _verknuepfe_ohne_buchung(hinweis, zahlung, user) -> BestaetigungsErgebnis:
    """Modus ``nur_verknuepfen``: nichts buchen, nur den Hinweis abschließen."""
    if zahlung.storno_buchung_id is None:
        raise ValidationError('Die zurückgegebene Zahlung hat keine Rücklastschrift-Buchung — Verknüpfen nicht möglich.')
    _schliesse_hinweis_ab(hinweis, user, zahlung.storno_buchung, None)
    return BestaetigungsErgebnis(hinweis=hinweis, zahlung=zahlung, modus=MODUS_NUR_VERKNUEPFEN)


def _buche_ruecklastschrift(hinweis, zahlung, user, kontoumsatz, ohne_kontoumsatz_grund, grund, gebuehr, datum_eingabe):
    """Modus ``buchen``: Kern aufrufen, optional Gebühr, optional Mandatssperre, Hinweis abschließen."""
    from apps.buchhaltung.services.miet_zahlung_service import ruecklastschrift_miet_zahlung

    grund = _text(grund)
    if not grund:
        raise ValidationError('Für die Rücklastschrift ist eine Begründung (grund) erforderlich.')
    ohne_ku = _kontoumsatz_vorgabe(kontoumsatz, ohne_kontoumsatz_grund)
    datum = ermittle_ruecklastschrift_datum(hinweis, datum_eingabe)
    gebuehr_norm = pruefe_gebuehr(hinweis, gebuehr) if gebuehr is not None else None
    if kontoumsatz is not None:
        pruefe_kontoumsatz_fuer_hinweis(kontoumsatz, hinweis, zahlung, datum)
    bank = ermittle_bank_sachkonto_fuer_hinweis(hinweis, zahlung, datum, kontoumsatz)
    mandat = finde_zu_sperrendes_mandat(zahlung, hinweis.r_code)

    gebucht = ruecklastschrift_miet_zahlung(
        zahlung, user, _grund_text(grund, hinweis, ohne_ku), datum, bank, kontoumsatz=kontoumsatz,
    )
    gebuehr_ss = _belaste_gebuehr(gebucht, gebuehr_norm, datum, user) if gebuehr_norm is not None else None
    gesperrt = sperre_mandat(mandat, hinweis) if mandat is not None else False

    _schliesse_hinweis_ab(hinweis, user, gebucht.storno_buchung, gebuehr_ss)
    return BestaetigungsErgebnis(
        hinweis=hinweis, zahlung=gebucht, modus=MODUS_BUCHEN, mandat_gesperrt=gesperrt,
        mandat_referenz=mandat.mandatsreferenz if gesperrt else '', gebuehr_sollstellung=gebuehr_ss,
    )


@transaction.atomic
def bestaetige_hinweis(hinweis, user, *, modus: str = MODUS_BUCHEN, zahlung_id=None, kontoumsatz=None,
                       ohne_kontoumsatz_grund: str = '', grund: str = '', gebuehr=None, datum=None):
    """Bestätigt einen offenen Rücklastschrift-Hinweis (Buchen bzw. nur Verknüpfen). FINANZWIRKSAM.

    ``modus``: ``buchen`` | ``nur_verknuepfen``. ``zahlung_id``: Pflicht bei mehrdeutigem Hinweis (aus den Kandidaten
    ``in_frage``). ``kontoumsatz``: negativer Bank-Umsatz der Rückbuchung (Pflicht bei ``buchen``, Ausweg:
    ``ohne_kontoumsatz_grund``). ``grund``: Pflicht bei ``buchen``. ``gebuehr``: optional
    ``{betrag, grund_code, beleg_hinweis}`` (Betrag höchstens ``hinweis.gebuehr``; gesperrt bei MD01/MD06/MD07/AG01/AM05/BE05).
    ``datum``: nur nötig, wenn der Hinweis weder Buchungs- noch Valutadatum hat.

    Fehler: ``HinweisNichtOffenFehler`` / ``BestaetigenKonfliktFehler`` (REST 409), sonst ``ValidationError`` (400);
    jeder Fehler hinterlässt NICHTS (atomar). Rückgabe: ``BestaetigungsErgebnis``.
    """
    if modus not in MODI:
        raise ValidationError(f'modus muss einer von {", ".join(MODI)} sein.')
    if user is None:
        raise ValidationError('Für die Bestätigung ist ein Benutzer erforderlich.')
    if modus == MODUS_NUR_VERKNUEPFEN and (gebuehr is not None or kontoumsatz is not None):
        raise ValidationError('Beim reinen Verknüpfen werden weder Kontoumsatz noch Gebühr verarbeitet.')

    gesperrt = _sperre_hinweis(hinweis)                    # 1. Sperre: Hinweis
    _pruefe_hinweis_bestaetigbar(gesperrt)
    zahlung_pk = waehle_zahlung_id(gesperrt, zahlung_id)
    zahlung, ku = _sperre_zahlung_und_umsatz(zahlung_pk, kontoumsatz)   # 2.-4. Sperre
    pruefe_zahlung_fuer_modus(gesperrt, zahlung, modus)
    _verknuepfe_hinweis_mit_zahlung(gesperrt, zahlung)

    if modus == MODUS_NUR_VERKNUEPFEN:
        ergebnis = _verknuepfe_ohne_buchung(gesperrt, zahlung, user)
    else:
        ergebnis = _buche_ruecklastschrift(
            gesperrt, zahlung, user, ku, ohne_kontoumsatz_grund, grund, gebuehr, datum,
        )
    hinweis.refresh_from_db()
    ergebnis.hinweis = hinweis
    return ergebnis


# ---------------------------------------------------------------------------
# Vorschau (rein lesend)
# ---------------------------------------------------------------------------

def _konto_dict(konto, personenkonto=None):
    if konto is None:
        return {
            'kontonummer': None,
            'bezeichnung': f'Personenkonto {personenkonto.kontonummer}' if personenkonto is not None else 'Personenkonto',
            'personenkonto': True,
        }
    return {'kontonummer': konto.kontonummer, 'bezeichnung': konto.kontoname, 'personenkonto': False}


def _wj_und_sperrgruende(objekt, datum: date, konten: list) -> tuple:
    """Wirtschaftsjahr des Buchungsdatums (offen) und fehlende Konten als Sperrgründe — ohne zu schreiben."""
    from apps.buchhaltung.services.miet_zahlung_service import _konto_strikt, _offenes_wj

    gruende = []
    try:
        wj = _offenes_wj(objekt, datum, 'die Rücklastschrift vom')
    except ValidationError as e:
        return None, [m for m in e.messages]
    for konto in konten:
        if konto is None:
            continue
        try:
            _konto_strikt(wj, konto.kontonummer, konto.kontoname or konto.kontonummer)
        except ValidationError as e:
            gruende.extend(e.messages)
    return wj, gruende


def vorschau_buchungszeilen(zahlung, datum: date, bank_konto) -> tuple:
    """(Zeilen, Sperrgründe): die Gegenbuchungen, die der Kern bei der Rücklastschrift erzeugen würde. Nur lesend."""
    from apps.buchhaltung.models import Buchung

    originale = (
        Buchung.objects.filter(miet_zahlung=zahlung, storno_von__isnull=True, stornobuchungen__isnull=True)
        .select_related('soll_konto', 'haben_konto').order_by('erstellt_am', 'id')
    )
    zeilen, gruende, geprueft = [], [], set()
    for orig in originale:
        ist_kopf = orig.pk == zahlung.buchung_id
        buchungsdatum = max(orig.buchungsdatum, datum)
        soll_orig, haben_orig = orig.haben_konto, orig.soll_konto     # Beine vertauscht
        haben = bank_konto if ist_kopf and bank_konto is not None else haben_orig
        wj, fehler = _wj_und_sperrgruende(zahlung.objekt, buchungsdatum, [soll_orig, haben])
        if (buchungsdatum.year, tuple(fehler)) not in geprueft:
            geprueft.add((buchungsdatum.year, tuple(fehler)))
            gruende.extend(fehler)
        zeilen.append({
            'art': 'kopf' if ist_kopf else 'teilbuchung',
            'belegnr': orig.belegnr,
            'buchungsdatum': buchungsdatum.isoformat(),
            'wirtschaftsjahr': wj.jahr if wj else buchungsdatum.year,
            'soll': _konto_dict(soll_orig, zahlung.personenkonto),
            'haben': _konto_dict(haben, zahlung.personenkonto),
            'betrag': orig.betrag,
            'steuer_kz': orig.steuer_kz or '',
            'ust_satz': orig.ust_satz,
            'buchungstext': f'Rücklastschrift: {orig.buchungstext}',
        })
    return zeilen, gruende


def vorschau_offene_sollstellungen(zahlung) -> list:
    """Sollstellungen, die durch die Rücklastschrift wieder (teilweise) offen werden: aktive Zuordnungen je Sollstellung."""
    from apps.buchhaltung.models import MietZahlungZuordnung

    je_ss: dict = {}
    for z in MietZahlungZuordnung.objects.filter(zahlung=zahlung, storniert_am__isnull=True).select_related('sollstellung'):
        eintrag = je_ss.setdefault(z.sollstellung_id, {
            'sollstellung_id': str(z.sollstellung_id), 'opos_nr': z.sollstellung.opos_nr, 'typ': z.sollstellung.typ,
            'periode': z.sollstellung.periode.isoformat(), 'betrag': Decimal('0.00'),
        })
        eintrag['betrag'] += z.betrag
    return sorted(je_ss.values(), key=lambda e: (e['periode'], e['opos_nr']))


def _zahlung_kandidaten(hinweis) -> list:
    from apps.buchhaltung.models import MietZahlung

    ids = [k.get('zahlung_id') for k in (hinweis.kandidaten or []) if k.get('zahlung_id')]
    zahlungen = {
        str(z.pk): z for z in MietZahlung.objects.filter(pk__in=ids).select_related('buchung', 'mietvertrag')
    } if ids else {}
    ergebnis = []
    for k in hinweis.kandidaten or []:
        z = zahlungen.get(str(k.get('zahlung_id')))
        ergebnis.append({
            'zahlung_id': k.get('zahlung_id'), 'belegnr': z.buchung.belegnr if z else None,
            'vertragsnummer': z.mietvertrag.vertragsnummer if z else None,
            'betrag': k.get('betrag'), 'status': z.status if z else k.get('status'),
            'einzugsdatum': k.get('einzugsdatum'), 'in_frage': bool(k.get('in_frage')),
        })
    return ergebnis


def _zahlung_info(z) -> dict:
    return {
        'id': str(z.pk), 'belegnr': z.buchung.belegnr, 'betrag': z.betrag, 'zahlungsdatum': z.zahlungsdatum.isoformat(),
        'status': z.status, 'vertragsnummer': z.mietvertrag.vertragsnummer, 'mieter_name': z.mietvertrag.mieter.name,
    }


def _ku_info(ku, datum) -> dict:
    return {
        'id': str(ku.pk), 'buchungsdatum': ku.buchungsdatum.isoformat(), 'betrag': ku.betrag, 'status': ku.status,
        'verwendungszweck': (ku.verwendungszweck or '')[:80],
        'bankkonto': ku.bankkonto.bezeichnung if ku.bankkonto else '',
        'datum_passt': datum is not None and ku.buchungsdatum == datum,
    }


def _gebuehr_vorschau(hinweis) -> dict:
    from apps.buchhaltung.services.miet_zahlung_service import RLG_GRUND_CODES

    regel = gebuehr_regel(hinweis.r_code)
    return {
        'erlaubt': regel['erlaubt'], 'sperrgrund': regel['sperrgrund'],
        'obergrenze': hinweis.gebuehr, 'grund_code_vorbelegt': regel['grund_code'],
        'grund_codes': list(RLG_GRUND_CODES), 'beleg_hinweis_vorschlag': beleg_hinweis_vorschlag(hinweis),
        'beleg_hinweis_pflicht': hinweis.gebuehr is None, 'default_aktiv': False,
    }


def _vorschau_zahlung(hinweis, zahlung_id, sperr: list) -> tuple:
    """(Zahlung oder None, Auswahl erforderlich). Mehrdeutig ohne Auswahl ist KEIN Sperrgrund."""
    from apps.buchhaltung.models import MietZahlung

    try:
        zid = waehle_zahlung_id(hinweis, zahlung_id)
    except ValidationError as e:
        if not hinweis.miet_zahlung_id and _als_uuid_oder_none(zahlung_id) is None:
            return None, True
        sperr.extend(e.messages)
        return None, False
    z = MietZahlung.objects.select_related('objekt', 'personenkonto', 'mietvertrag__mieter', 'buchung').filter(pk=zid).first()
    if z is None:
        sperr.append('Die Lastschrift-Zahlung wurde nicht gefunden.')
    return z, False


def _als_uuid_oder_none(wert):
    try:
        return _als_uuid(wert, 'zahlung_id')
    except ValidationError:
        return wert


def _vorschau_modus(hinweis, z, sperr: list) -> list:
    """Mögliche Modi nach dem LIVE-Zustand der Zahlung; Sperrgründe werden ergänzt."""
    if z is None:
        return []
    if z.quelle != 'lastschrift':
        sperr.append('Nur Lastschrift-Zahlungen können als Rücklastschrift bestätigt werden.')
        return []
    if z.status == 'storniert':
        sperr.append('Die Lastschrift-Zahlung wurde inzwischen storniert.')
        return []
    if hinweis.betrag_original != z.betrag:
        sperr.append(
            f'Der zurückgegebene Betrag ({hinweis.betrag_original} €) weicht vom Betrag der Zahlung ({z.betrag} €) ab.'
        )
        return []
    return [MODUS_BUCHEN] if z.status == 'aktiv' else [MODUS_NUR_VERKNUEPFEN]


def _vorschau_buchen(hinweis, z, kontoumsatz, sperr: list) -> dict:
    """Datum, Bank, Buchungszeilen, offene Sollstellungen, Kontoumsatz-Kandidaten, Mandat — nur lesend."""
    teil = {'ruecklastschrift_datum': None, 'datum_quelle': 'eingabe_noetig', 'bank_sachkonto': None,
            'buchungszeilen': [], 'sollstellungen_wieder_offen': [], 'kontoumsatz_kandidaten': [],
            'kontoumsatz_vorgewaehlt': None, 'mandat': {'wird_gesperrt': False, 'referenz': None}}
    try:
        datum = ermittle_ruecklastschrift_datum(hinweis)
    except ValidationError:
        datum = None
    if datum is not None:
        teil['ruecklastschrift_datum'] = datum.isoformat()
        teil['datum_quelle'] = 'buchungsdatum' if hinweis.buchungsdatum else 'valutadatum'
        if datum < z.zahlungsdatum:
            sperr.append('Das Rücklastschriftdatum liegt vor dem Einzugsdatum.')
    kandidaten = finde_kontoumsatz_kandidaten(hinweis, z, datum or hinweis.buchungsdatum or z.zahlungsdatum)
    teil['kontoumsatz_kandidaten'] = [_ku_info(k, datum) for k in kandidaten]
    passend = [k for k in kandidaten if datum is not None and k.buchungsdatum == datum]
    if kontoumsatz is not None:
        teil['kontoumsatz_vorgewaehlt'] = str(kontoumsatz.pk)
    elif len(kandidaten) == 1 and len(passend) == 1:
        teil['kontoumsatz_vorgewaehlt'] = str(passend[0].pk)

    bank = None
    if datum is not None:
        ku_vorschau = kontoumsatz or (passend[0] if len(kandidaten) == 1 and len(passend) == 1 else None)
        try:
            bank = ermittle_bank_sachkonto_fuer_hinweis(hinweis, z, datum, ku_vorschau)
            teil['bank_sachkonto'] = {'kontonummer': bank.kontonummer, 'bezeichnung': bank.kontoname}
        except ValidationError as e:
            sperr.extend(e.messages)
        zeilen, gruende = vorschau_buchungszeilen(z, datum, bank)
        teil['buchungszeilen'] = zeilen
        sperr.extend(g for g in gruende if g not in sperr)
    teil['sollstellungen_wieder_offen'] = vorschau_offene_sollstellungen(z)
    mandat = finde_zu_sperrendes_mandat(z, hinweis.r_code)
    if mandat is not None:
        teil['mandat'] = {'wird_gesperrt': True, 'referenz': mandat.mandatsreferenz}
    return teil


def bestaetigen_vorschau(hinweis, zahlung_id=None, kontoumsatz=None) -> dict:
    """Rein lesende Vorschau zum Bestätigen: Buchungszeilen, wieder offene Sollstellungen, Kontoumsatz-Kandidaten,
    Gebühr-/Grund-Vorbelegung, Mandatssperre, Sperrgründe. Schreibt nichts, sperrt nichts, wirft keine Fachfehler.

    Mehrdeutiger Hinweis: ohne ``zahlung_id`` nur die Auswahl (``zahlung_auswahl_erforderlich``), keine Buchungszeilen.
    """
    sperr: list = []
    if hinweis.status != 'offen':
        sperr.append(f"Der Hinweis hat den Status '{hinweis.get_status_display()}' und ist nicht mehr bestätigbar.")
    if hinweis.ergebnis in GESPERRTE_ERGEBNISSE:
        sperr.append(
            f'Ein Hinweis mit dem Ergebnis „{hinweis.get_ergebnis_display()}“ kann nicht gebucht werden — nur verwerfen.'
        )
    z, auswahl = (None, False) if hinweis.ergebnis in GESPERRTE_ERGEBNISSE else _vorschau_zahlung(hinweis, zahlung_id, sperr)
    modi = _vorschau_modus(hinweis, z, sperr) if hinweis.status == 'offen' else []

    daten = {
        'hinweis_id': str(hinweis.pk), 'ergebnis': hinweis.ergebnis, 'status': hinweis.status,
        'r_code': normalisiere_r_code(hinweis.r_code),
        'zahlung': _zahlung_info(z) if z is not None else None,
        'zahlung_auswahl_erforderlich': auswahl, 'zahlung_kandidaten': _zahlung_kandidaten(hinweis),
        'modus_moeglich': modi, 'kontoumsatz_pflicht': True,
        'grund_vorschlag': f'Rücklastschrift {normalisiere_r_code(hinweis.r_code) or "(ohne R-Code)"} laut camt.054',
        'ruecklastschrift_datum': None, 'datum_quelle': 'eingabe_noetig', 'bank_sachkonto': None,
        'buchungszeilen': [], 'sollstellungen_wieder_offen': [], 'kontoumsatz_kandidaten': [],
        'kontoumsatz_vorgewaehlt': None, 'mandat': {'wird_gesperrt': False, 'referenz': None},
        'gebuehr': _gebuehr_vorschau(hinweis),
    }
    if z is not None and MODUS_BUCHEN in modi:
        daten.update(_vorschau_buchen(hinweis, z, kontoumsatz, sperr))
    daten['sperrgruende'] = sperr
    daten['kann_bestaetigen'] = bool(modi) and not sperr
    return daten
