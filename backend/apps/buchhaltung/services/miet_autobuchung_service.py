"""
Auto-Buchung Mieterzahlungen ZH/SEV (Stufe 4f-9a Probelauf, 4f-9b scharf).

Eine eindeutig erkannte Mieter-Ueberweisung (Pipeline-Stufe 1m, Status 'vorschlag') wird nach einem Kontoauszug-Import gegen ein
strenges Regelwerk geprueft. Im Modus ``probelauf`` schreibt der Lauf ausschliesslich ``MietAutobuchungEntscheid`` und
``MietAutobuchungLauf`` (keine Buchung, keine ``MietZahlung``, keine Aenderung am Kontoumsatz). Im Modus ``scharf`` (4f-9b) bucht er
einen Umsatz, der ALLE Kriterien erfuellt, ueber denselben Weg wie der Klick (``erfasse_miet_zahlung``, ``quelle='ebanking'``,
Standard-Tilgung) im Namen des System-Users ``immocore-autopilot``, mit Nachkontrolle in derselben Transaktion.

Die bestehende Erkennungs-Pipeline (``fuehre_erkennung_aus``) und ``Objekt.auto_verbuchen_aktiv`` bleiben unberuehrt: dieses Modul
liest ``auto_verbuchen_aktiv`` nicht, nutzt weder ``BankMatchRegel`` noch ``verbuche()`` und lernt nichts.

Aufbau (eine Funktion = eine Aufgabe):

* ``pruefe``                 REINE Kriterienfunktion (kein Schreiben): ``Ergebnis`` mit Grundcodes, Signalen und Tilgungsplan.
* ``kandidaten``             Kontoumsaetze eines Objekts, die ein Lauf pruefen soll (kein Rueckstau, Altersgrenze, nicht gesperrt).
* ``fuehre_lauf_aus``        Lauf je Objekt (Modus/Schalter/Typ, je Umsatz eigene Transaktion mit Sperren, Entscheid, Protokoll).
* ``_buche_unter_sperren``   Buchungsweg (scharf): Idempotenz, ``erfasse_miet_zahlung``, ``_nachkontrolle``, Entscheid 'gebucht'.
* ``sperre_nach_storno``     Storno-Sperre B3: explizit aus ``storniere_miet_zahlung``/``hebe_zuordnung_auf``/``ruecklastschrift_miet_zahlung``
                             aufgerufen (keine Signals); der Umsatz wird nie wieder automatisch gebucht.
* ``markiere_geprueft``, ``markiere_geprueft_sammel``, ``mache_rueckgaengig``, ``buche_um``   Pruefliste (Aktionen).
* ``abgleich_aktualisieren`` / ``abgleich_fuer_umsatz`` / ``probelauf_quote``  Probelauf-Entscheid gegen spaeter manuell gebuchte Zahlung.
* ``scharf_voraussetzungen`` / ``wechsle_modus``  Moduswechsel (aus/probelauf/scharf) mit unveraenderlichem Einstellungsprotokoll.
* ``loese_lauf_nach_import_aus``  Hook am Ende eines camt.053-Imports (``transaction.on_commit``, nur bei Schalter an UND Objekt aktiv).

Grundcodes (``GRUND_TEXTE``), nach den NIE-Regeln des Designs gruppiert:
 1 Kaution:        kaution
 2 Mehrdeutigkeit: mehrdeutig, mehrere_alternativen, ls_einzel
 3 Guthaben:       guthaben (Ueberzahlung / ohne Sollstellung), teilzahlung
 4 Typ:            nicht_miete_typ
 5 Steuer:         ust_gesperrt
 6 Buchhaltung:    va_zeitraum_verbucht, wj_fehlt, wj_geschlossen, konto_fehlt
 7 Leistungsbeginn: vor_leistungsbeginn, nicht_faellig
 8 Vertrag:        vertrag_beendet, konto_nicht_aktiv, forderungsfall, vertrag_ausgeschlossen
 9 SEPA:           sepa_mandat
10 OPOS:           opos_abweichend
11 Limits/Zeit:   limit_betrag, limit_tag, zu_alt, vor_seit
12 Status:         bereits_storniert, status_ungeeignet
 + Signalpaar:     nur_referenz, kein_iban_signal, kein_betragssignal, kein_vorschlag, quelle_ungeeignet, veraendert
 + Rahmen:         nicht_mietobjekt, anderes_objekt, kein_eingang, plan_fehler
 + Buchungsweg (9b): plan_abweichend, buchung_abgelehnt (Ergebnis 'fehler'/'abgelehnt'), rueckgaengig_*, umgebucht, manuell_storniert

Sperrreihenfolge im Buchungsweg: Objekt (no_key, skip_locked) -> Personenkonto (aus dem gespeicherten Vorschlag, skip_locked) ->
Kontoumsatz (skip_locked) -> ``erfasse_miet_zahlung`` (Objekt/Personenkonto/Kontoumsatz erneut = dieselbe Transaktion, dann
Sollstellungen). Die Storno-Wege sperren Personenkonto -> Kontoumsatz -> Zahlung -> Sollstellungen und schreiben den Entscheid ZULETZT.
"""
from __future__ import annotations

import logging
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.buchhaltung.services import miet_erkennungs_service as erk
from apps.buchhaltung.services import miet_sollstellung_service as ss_service

logger = logging.getLogger(__name__)

MIETOBJEKT_TYPEN = ('ZH', 'SEV')
MODUS_AUS, MODUS_PROBELAUF, MODUS_SCHARF = 'aus', 'probelauf', 'scharf'
AKTIVE_MODI = (MODUS_PROBELAUF, MODUS_SCHARF)
QUELLEN = (erk.QUELLE_IBAN, erk.QUELLE_REFERENZ)
AUSLOESER = ('import', 'manuell', 'zeitplan')
AUTOPILOT_USERNAME = 'immocore-autopilot'     # System-User (Datenmigration buchhaltung 0025); nie ein echter Benutzer
IDEMPOTENZ_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_DNS, 'miet-autobuchung.immocore')
MIN_PROBELAUF_TAGE = 28                   # Scharfschaltung: Probelauf mindestens so lange (ein voller Mietzyklus, N5)
MIN_ZYKLUS_MONATE = 2                     # ... UND verglichene Zahlungen aus mindestens so vielen Kalendermonaten (oder Spanne >= 28 Tage)
# Ausnahme bei der Scharfschaltung (4f-9d): NUR diese Huerden-Codes (Probelauf-Dauer, Mindestzahl Vergleiche, Kalendermonate + Spanne = ``probelauf_zyklus``)
# darf ein Superuser mit Pflicht-Begruendung ueberspringen; alles andere (Superuser, Schalter, Bestaetigung, Quote 100 %, Regelversion/Phase) bleibt hart.
AUSNAHME_HUERDEN = ('probelauf_dauer', 'probelauf_vergleiche', 'probelauf_zyklus')
AUSNAHME_MIN_ZEICHEN = 10
AUSNAHME_PRAEFIX = 'AUSNAHME (übersprungen:'          # Beginn der Protokoll-Begruendung eines Ausnahme-Eintrags (maschinenlesbar, ``ist_ausnahme_eintrag``)
MAX_SAMMEL = 500                          # Sammelaktion 'geprueft': hoechstens so viele IDs je Aufruf
MAX_FEHLER_JE_LAUF = 3                    # Schutzschalter: mehr als 3 Fehler je Objekt und Lauf brechen den Objekt-Lauf ab
MAX_FEHLER_JE_UMSATZ = 3                  # Dauerfehler: nach so vielen aufeinanderfolgenden Fehlern wird der Umsatz gesperrt (nur manuell buchbar)
MIN_VERGLEICHE_STANDARD = 10              # Scharfschaltung: mindestens so viele verglichene Probelauf-Umsaetze (Setting ...SCHARF_MIN_VERGLEICHE)
FORDERUNGSFALL_ENDSTATI = ('erfolgreich', 'uneinbringlich', 'abschreibung')
_SIGNALE_IBAN = (erk.SIGNAL_IBAN, erk.SIGNAL_IBAN_MANDAT)
_SIGNALE_BETRAG = (erk.SIGNAL_BETRAG_EINZEL, erk.SIGNAL_BETRAG_SUMME)
_SIGNALE_REFERENZ = (erk.SIGNAL_OPOS, erk.SIGNAL_VERTRAGSNUMMER)
_NULL = Decimal('0.00')

MSG_SCHALTER_AUS = (
    'Die Auto-Buchung Mieter ist auf diesem System nicht freigeschaltet (Einstellung MIET_AUTOBUCHUNG_AKTIV ist aus).'
)
MSG_NUR_SUPERUSER = 'Die Scharfschaltung der Auto-Buchung ist nur Superusern vorbehalten.'

GRUND_TEXTE = {
    'kaution': 'Kaution (Stichwort, Kautionserkennung oder Betrag = offene Kaution/Rate)',
    'mehrdeutig': 'Mehrdeutige Zuordnung (mehrere Verträge)',
    'mehrere_alternativen': 'Mehr als ein Kandidat (Alternativen vorhanden)',
    'ls_einzel': 'Einzelgutschrift einer bereits verbuchten Lastschrift',
    'guthaben': 'Es würde Guthaben entstehen (Überzahlung oder keine passende Sollstellung)',
    'teilzahlung': 'Teilzahlung: eine Sollstellung würde nicht voll ausgeglichen',
    'nicht_miete_typ': 'Die Tilgung berührt eine Forderung, die keine Miete ist (Saldovortrag, BK-Abrechnung, Mahngebühr, Zinsen, Rücklastschriftgebühr)',
    'ust_gesperrt': 'Steuerpflichtiger Vertrag: Auto-Buchung mit Umsatzsteuer ist nicht freigeschaltet',
    'va_zeitraum_verbucht': 'Das Zahlungsdatum liegt in einem per Umsatzsteuer-Voranmeldung abgeschlossenen Zeitraum',
    'wj_fehlt': 'Für das Zahlungsdatum existiert kein Wirtschaftsjahr',
    'wj_geschlossen': 'Das Wirtschaftsjahr des Zahlungsdatums ist abgeschlossen',
    'konto_fehlt': 'Ein erforderliches Konto (Bank, Erlös, USt) fehlt im Wirtschaftsjahr',
    'vor_leistungsbeginn': 'Die Zahlung gehört zu einer Periode, die erst nach dem Vorlauf beginnt',
    'nicht_faellig': 'Eine berührte Sollstellung wird erst nach dem Vorlauf fällig',
    'vertrag_beendet': 'Der Mietvertrag ist beendet',
    'konto_nicht_aktiv': 'Das Mieterkonto ist nicht aktiv',
    'forderungsfall': 'Für das Mieterkonto läuft ein offener Forderungsfall',
    'vertrag_ausgeschlossen': 'Der Vertrag ist von der Auto-Buchung ausgeschlossen',
    'sepa_mandat': 'Der Vertrag hat ein aktives SEPA-Mandat (Zahlung per Lastschrift erwartet)',
    'opos_abweichend': 'Eine im Verwendungszweck genannte OPOS-Nummer wird von der Standard-Tilgung nicht vollständig getroffen',
    'limit_betrag': 'Der Betrag überschreitet das Limit je Umsatz',
    'limit_tag': 'Das Tageslimit (Anzahl oder Summe je Objekt) ist erreicht',
    'zu_alt': 'Der Umsatz ist älter als die zulässige Frist',
    'vor_seit': 'Der Umsatz wurde vor Beginn der Auto-Buchung importiert',
    'bereits_storniert': 'Die automatische Buchung dieses Umsatzes wurde rückgängig gemacht: nie wieder automatisch',
    'status_ungeeignet': 'Der Kontoumsatz hat nicht den Status „Vorschlag“ oder ist bereits verbucht',
    'nur_referenz': 'Nur eine Referenz (OPOS-/Vertragsnummer) ohne IBAN-Treffer: bleibt manuell',
    'kein_iban_signal': 'Kein IBAN-Signal',
    'kein_betragssignal': 'IBAN-Treffer, aber der Betrag bestätigt keine Sollstellung',
    'kein_vorschlag': 'Die Mieter-Erkennung liefert (jetzt) keinen Vorschlag',
    'quelle_ungeeignet': 'Die gespeicherte Erkennungsquelle ist keine eindeutige Mieter-Erkennung',
    'veraendert': 'Die Erkennung hat sich seit dem Import verändert (anderes Konto, andere Quelle oder andere Signale)',
    'nicht_mietobjekt': 'Das Objekt ist kein Miet-Objekt (ZH/SEV)',
    'anderes_objekt': 'Der Kontoumsatz gehört nicht zu diesem Objekt',
    'kein_eingang': 'Der Kontoumsatz ist kein Zahlungseingang',
    'plan_fehler': 'Der Tilgungsplan konnte nicht berechnet werden',
    'scharf_ohne_protokoll': 'Der Modus „scharf“ ist am Objekt gesetzt, aber nicht durch eine protokollierte Scharfschaltung gedeckt (nichts gebucht)',
    'system_user_unsicher': 'Der System-User der Auto-Buchung ist unsicher konfiguriert (Superuser/Mitarbeiter oder mit Passwort): nichts gebucht',
    'bankkonto_ruecklage': 'Das Bank-Sachkonto ist nicht das Bewirtschaftungskonto 18000 (z. B. Rücklagen-Bankkonto 18911): bleibt manuell',
    'fehler_gesperrt': 'Wiederholter Fehler bei diesem Umsatz: gesperrt, nur noch manuell buchbar',
    'scharf_nicht_gebaut': 'Der Modus „scharf“ war in Stufe 4f-9a noch nicht verfügbar (nichts gebucht)',
    'plan_abweichend': 'Die Nachkontrolle hat eine Abweichung zwischen Plan und tatsächlicher Buchung gefunden: alles zurückgerollt, nichts gebucht; der Umsatz ist gesperrt (nur manuell buchbar)',
    'buchung_abgelehnt': 'Die Buchung wurde von der Buchungs-Engine abgelehnt (nichts gebucht)',
    'fehler': 'Unerwarteter Fehler (nichts gebucht)',
    'rueckgaengig_storno': 'Rückgängig gemacht: Mietzahlung storniert (nie wieder automatisch)',
    'rueckgaengig_zuordnung_aufgehoben': 'Rückgängig gemacht: Zuordnung der Mietzahlung aufgehoben (nie wieder automatisch)',
    'rueckgaengig_ruecklastschrift': 'Rückgängig gemacht: Rücklastschrift (nie wieder automatisch)',
    'umgebucht': 'Rückgängig gemacht und manuell einem anderen Mieter zugeordnet',
    'manuell_storniert': 'Eine manuelle Mietzahlung zu diesem Umsatz wurde storniert: nie automatisch buchen',
}


class MietAutobuchungFehler(ValidationError):
    """Fachlicher Fehler (REST 400), deutsche Meldung."""


class MietAutobuchungKonflikt(MietAutobuchungFehler):
    """Zustandskonflikt (REST 409): Schalter aus."""


class MietAutobuchungVerboten(MietAutobuchungFehler):
    """Fehlende Berechtigung (REST 403): Scharfschaltung nur Superuser."""


class SystemUserUnsicher(Exception):
    """Der System-User ``immocore-autopilot`` ist nicht fail-closed konfiguriert (Superuser/Mitarbeiter oder nutzbares Passwort)."""


class PlanAbweichung(Exception):
    """Die Nachkontrolle nach der Buchung weicht vom Plan ab: die Transaktion wird zurueckgerollt (Savepoint)."""


# ---------------------------------------------------------------------------
# Schalter und Einstellungen
# ---------------------------------------------------------------------------

def autobuchung_aktiv() -> bool:
    """Globaler Schalter ``MIET_AUTOBUCHUNG_AKTIV`` (Standard False)."""
    return bool(getattr(settings, 'MIET_AUTOBUCHUNG_AKTIV', False))


def ust_aktiv() -> bool:
    """Schalter ``MIET_AUTOBUCHUNG_UST_AKTIV`` (steuerpflichtige Vertraege, Standard False)."""
    return bool(getattr(settings, 'MIET_AUTOBUCHUNG_UST_AKTIV', False))


def regel_version() -> str:
    return str(getattr(settings, 'MIET_AUTOBUCHUNG_REGEL_VERSION', '1'))


def min_vergleiche() -> int:
    """Mindestzahl verglichener Probelauf-Umsaetze fuer die Scharfschaltung (Setting ``MIET_AUTOBUCHUNG_SCHARF_MIN_VERGLEICHE``, Standard 10)."""
    return max(1, int(getattr(settings, 'MIET_AUTOBUCHUNG_SCHARF_MIN_VERGLEICHE', MIN_VERGLEICHE_STANDARD)))


def limits() -> dict:
    """Die Limits aus den Settings (Decimal/int)."""
    return {
        'max_betrag': Decimal(str(getattr(settings, 'MIET_AUTOBUCHUNG_MAX_BETRAG', '5000'))),
        'max_anzahl_tag': int(getattr(settings, 'MIET_AUTOBUCHUNG_MAX_ANZAHL_TAG', 100)),
        'max_summe_tag': Decimal(str(getattr(settings, 'MIET_AUTOBUCHUNG_MAX_SUMME_TAG', '50000'))),
        'max_alter_tage': int(getattr(settings, 'MIET_AUTOBUCHUNG_MAX_ALTER_TAGE', 45)),
        'vorlauf_tage': int(getattr(settings, 'MIET_AUTOBUCHUNG_VORLAUF_TAGE', 7)),
    }


def _heute() -> date:
    """Heutiges Datum ueber den Sollstellungs-Service (Tests verschieben es dort zentral)."""
    return ss_service._heute()


def _jetzt():
    return timezone.now()


def _dedupe(codes) -> list:
    return list(dict.fromkeys(codes))


# ---------------------------------------------------------------------------
# Ergebnis der Kriterienpruefung
# ---------------------------------------------------------------------------

@dataclass
class Ergebnis:
    """Ergebnis von ``pruefe``: ``wuerde_buchen`` oder ``abgelehnt`` mit Grundcodes, Signalen und (falls berechenbar) Tilgungsplan."""
    ergebnis: str
    gruende: list = field(default_factory=list)
    signale: list = field(default_factory=list)
    plan: Optional[dict] = None
    personenkonto_id: Optional[object] = None
    quelle: str = ''

    @property
    def wuerde_buchen(self) -> bool:
        return self.ergebnis == 'wuerde_buchen'


def _abgelehnt(gruende, signale=(), plan=None, personenkonto_id=None, quelle='') -> Ergebnis:
    return Ergebnis('abgelehnt', _dedupe(gruende), list(signale), plan, personenkonto_id, quelle)


# ---------------------------------------------------------------------------
# Kriterien (je Funktion eine Regelgruppe; alle lesend)
# ---------------------------------------------------------------------------

def _entscheid_von(ku):
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    return MietAutobuchungEntscheid.objects.filter(kontoumsatz_id=ku.pk).first()


def _rahmen_codes(ku, objekt) -> list:
    codes = []
    if objekt is None or objekt.objekt_typ not in MIETOBJEKT_TYPEN:
        codes.append('nicht_mietobjekt')
    elif ku.objekt_id != objekt.pk:
        codes.append('anderes_objekt')
    if ku.betrag is None or ku.betrag <= 0:
        codes.append('kein_eingang')
    return codes


def _status_codes(ku, entscheid) -> list:
    """Regel 12: Status ignoriert/verbucht/storniert, schon verbucht oder die Auto-Zahlung wurde schon rueckgaengig gemacht."""
    from apps.buchhaltung.models import MietZahlung

    codes = []
    if ku.status != 'vorschlag' or MietZahlung.objects.filter(kontoumsatz_id=ku.pk).exists():
        codes.append('status_ungeeignet')
    if entscheid is not None:
        if entscheid.gesperrt or entscheid.ergebnis == 'rueckgaengig':
            codes.append('bereits_storniert')
        elif entscheid.ergebnis == 'gebucht':
            codes.append('status_ungeeignet')
    return codes


def _vorschlag_codes(ku, vorschlag) -> list:
    """Regeln 1 (Stichwort/Art), 2 und die Signalpaar-Logik (IBAN UND Betrag; Referenz allein bleibt manuell)."""
    if vorschlag is None:
        return ['kein_vorschlag']
    codes = []
    if ku.erkennungs_quelle in (erk.QUELLE_MEHRDEUTIG,):
        codes.append('mehrdeutig')
    elif ku.erkennungs_quelle == erk.QUELLE_LS_EINZEL:
        codes.append('ls_einzel')
    elif ku.erkennungs_quelle == erk.QUELLE_KAUTION:
        codes.append('kaution')
    elif ku.erkennungs_quelle not in QUELLEN:
        codes.append('quelle_ungeeignet')
    if vorschlag.art == 'mehrdeutig':
        codes.append('mehrdeutig')
    elif vorschlag.art == 'ls_einzel':
        codes.append('ls_einzel')
    elif vorschlag.art == 'kaution':
        codes.append('kaution')
    elif len(vorschlag.alternativen) > 1:
        codes.append('mehrere_alternativen')
    if erk.nennt_kaution(ku):
        codes.append('kaution')
    if vorschlag.art == 'eindeutig':
        codes.extend(_signalpaar_codes(vorschlag.signale))
        codes.extend(_veraenderungs_codes(ku, vorschlag))
    return codes


def _signalpaar_codes(signale) -> list:
    """Nur IBAN-Signal (iban|iban_mandat) UND Betragssignal ergibt automatisch; Referenz allein bleibt manuell (Entscheidung N4)."""
    hat_iban = any(s in _SIGNALE_IBAN for s in signale)
    hat_betrag = any(s in _SIGNALE_BETRAG for s in signale)
    hat_referenz = any(s in _SIGNALE_REFERENZ for s in signale)
    if not hat_iban:
        return ['nur_referenz'] if hat_referenz else ['kein_iban_signal']
    return [] if hat_betrag else ['kein_betragssignal']


def _gespeicherte_signale(ku) -> Optional[set]:
    """Signale der letzten Stufe-1m-Erkennung (BankErkennungsLog) oder None, wenn kein Log existiert."""
    log = ku.erkennungs_logs.filter(stufe_erreicht='1m').order_by('-erstellt_am').first()
    if log is None or not isinstance(log.details_json, dict):
        return None
    return set(log.details_json.get('signale') or [])


def _veraenderungs_codes(ku, vorschlag) -> list:
    """Die frisch berechnete Erkennung muss der beim Import gespeicherten entsprechen (Konto, Quelle, Signale)."""
    if vorschlag.personenkonto is None or ku.erkannt_personenkonto_id != vorschlag.personenkonto.id:
        return ['veraendert']
    if ku.erkennungs_quelle != vorschlag.quelle:
        return ['veraendert']
    gespeichert = _gespeicherte_signale(ku)
    if gespeichert is not None and gespeichert != set(vorschlag.signale):
        return ['veraendert']
    return []


def _kaution_rest_trifft(mv, betrag: Decimal) -> bool:
    """True, wenn der Vertrag eine Kaution mit offenem Rest hat und der Betrag dem Rest oder einer Rate entspricht (Regel 1)."""
    from apps.buchhaltung.models import MietKaution
    from apps.buchhaltung.services.miet_kaution_service import bestand_am

    kaution = MietKaution.objects.filter(mietvertrag_id=mv.pk).first()
    if kaution is None or kaution.phase == 'abgeschlossen':
        return False
    rest = kaution.soll_betrag - bestand_am(kaution)
    if rest <= 0:
        return False
    return betrag == rest or any(r.betrag == betrag for r in kaution.raten.all())


def _forderungsfall_offen(pk) -> bool:
    from apps.buchhaltung.models import Forderungsfall

    return Forderungsfall.objects.filter(personenkonto_id=pk.pk, abgeschlossen_am__isnull=True).exclude(
        status__in=FORDERUNGSFALL_ENDSTATI,
    ).exists()


def _hat_aktives_mandat(mv) -> bool:
    from apps.personen.models import SEPAMandat

    return SEPAMandat.objects.filter(mietvertrag_id=mv.pk, aktiv=True).exists()


def _vertrag_codes(ku, pk, mv) -> list:
    """Regeln 1 (Kaution-Rest), 8 (Vertrag/Konto/Forderungsfall/Opt-out) und 9 (SEPA-Mandat)."""
    codes = []
    if _kaution_rest_trifft(mv, ku.betrag):
        codes.append('kaution')
    if mv.status == 'beendet' or (mv.ende is not None and mv.ende < ku.buchungsdatum):
        codes.append('vertrag_beendet')
    if pk.status != 'aktiv':
        codes.append('konto_nicht_aktiv')
    if _forderungsfall_offen(pk):
        codes.append('forderungsfall')
    if mv.autobuchung_ausgeschlossen:
        codes.append('vertrag_ausgeschlossen')
    if _hat_aktives_mandat(mv):
        codes.append('sepa_mandat')
    return codes


def _tageszaehler(objekt, ausser_ku) -> tuple:
    """(Anzahl, Summe) der heute bewerteten 'wuerde_buchen'/'gebucht'-Entscheide des Objekts, ohne den Umsatz selbst.

    Heute automatisch gebuchte und danach rueckgaengig gemachte Umsaetze zaehlen weiter mit (das Limit ist ein Laufschutz).
    """
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    qs = MietAutobuchungEntscheid.objects.filter(
        objekt=objekt, ergebnis__in=['wuerde_buchen', 'gebucht', 'rueckgaengig'], zuletzt_geprueft_am__date=timezone.localdate(_jetzt()),
    ).exclude(kontoumsatz_id=ausser_ku.pk)
    summe = qs.aggregate(s=Sum('kontoumsatz__betrag'))['s'] or _NULL
    return qs.count(), summe


def _limit_und_zeit_codes(ku, objekt) -> list:
    """Regel 11: Betrag, Tageslimit, Alter (ab Buchungsdatum) und Rueckstau (importiert vor Beginn der Auto-Buchung)."""
    grenzen = limits()
    codes = []
    if ku.betrag > grenzen['max_betrag']:
        codes.append('limit_betrag')
    anzahl, summe = _tageszaehler(objekt, ku)
    if anzahl + 1 > grenzen['max_anzahl_tag'] or summe + ku.betrag > grenzen['max_summe_tag']:
        codes.append('limit_tag')
    if (_heute() - ku.buchungsdatum).days > grenzen['max_alter_tage']:
        codes.append('zu_alt')
    seit = objekt.miet_autobuchung_seit
    if seit is None or ku.importiert_am < seit:
        codes.append('vor_seit')
    return codes


def _ist_steuerpflichtig(mv, touched) -> bool:
    return bool(mv.umsatzsteuer_option) or any(ss.umsatzsteuer_option for ss in touched)


def _offene_sollstellungen(mv) -> list:
    """Nicht stornierte Sollstellungen des Vertrags mit bekanntem Typ (= Filter der echten Tilgung, ``_sperre_sollstellungen``)."""
    from apps.buchhaltung.models import MietSollstellung
    from apps.buchhaltung.services.miet_zahlung_service import TILGUNGSSTUFE_JE_TYP

    return list(MietSollstellung.objects.filter(
        mietvertrag_id=mv.pk, storniert_am__isnull=True, typ__in=list(TILGUNGSSTUFE_JE_TYP),
    ))


def _plan_positionen(touched_zeilen, ss_je_id) -> list:
    """Simuliert ``_tilge``: Netto/USt je Position einer Sollstellung (ohne Schreiben)."""
    from apps.buchhaltung.models import MietSollstellungPosition
    from apps.buchhaltung.services.miet_zahlung_service import (
        _getilgt_je_position, _position_sortierung, berechne_zuordnungsteile,
    )

    ss_ids = [z.sollstellung_id for z in touched_zeilen]
    positionen = list(MietSollstellungPosition.objects.select_related('ba').filter(sollstellung_id__in=ss_ids).order_by('sollstellung_id', 'id'))
    getilgt = _getilgt_je_position(p.id for p in positionen)
    je_ss: dict = {}
    for pos in positionen:
        je_ss.setdefault(pos.sollstellung_id, []).append(pos)
    ergebnis = []
    for zeile in touched_zeilen:
        verfuegbar = zeile.vorgesehen
        teile = []
        for pos in sorted(je_ss.get(zeile.sollstellung_id, []), key=_position_sortierung):
            if verfuegbar <= 0:
                break
            n_get, u_get = getilgt.get(pos.id, (_NULL, _NULL))
            netto_rest, ust_rest = pos.netto - n_get, pos.ust_betrag - u_get
            if netto_rest + ust_rest <= 0:
                continue
            teil = min(verfuegbar, netto_rest + ust_rest)
            netto_teil, ust_teil = berechne_zuordnungsteile(pos.brutto, pos.ust_betrag, netto_rest, ust_rest, teil)
            verfuegbar -= teil
            teile.append({
                'ba': pos.ba.nr, 'betrag': str(teil), 'netto': str(netto_teil), 'ust': str(ust_teil),
                'erloeskonto': pos.erloeskonto.kontonummer, 'ust_konto': pos.ust_konto.kontonummer if pos.ust_konto_id else '',
            })
        ergebnis.append(teile)
    return ergebnis


def _baue_plan(ku, vorschau, touched_zeilen, ss_je_id, fenster_bis: date) -> dict:
    """Tilgungsplan als JSON-faehiges Dict: Sollstellungen mit Positionen (Netto/USt), Datum, Wirtschaftsjahr, Methode."""
    positionen = _plan_positionen(touched_zeilen, ss_je_id)
    eintraege = []
    netto_summe = ust_summe = _NULL
    for zeile, teile in zip(touched_zeilen, positionen):
        ss = ss_je_id[zeile.sollstellung_id]
        for t in teile:
            netto_summe += Decimal(t['netto'])
            ust_summe += Decimal(t['ust'])
        eintraege.append({
            'sollstellung_id': str(zeile.sollstellung_id), 'opos_nr': zeile.opos_nr, 'typ': zeile.typ,
            'periode': zeile.periode.isoformat(), 'faellig_am': zeile.faellig_am.isoformat(),
            'rest': str(zeile.rest), 'vorgesehen': str(zeile.vorgesehen), 'vollstaendig': zeile.vorgesehen == zeile.rest,
            'buchungsmethode': ss.buchungsmethode, 'umsatzsteuer_option': bool(ss.umsatzsteuer_option), 'positionen': teile,
        })
    return {
        'betrag': str(ku.betrag), 'zahlungsdatum': ku.buchungsdatum.isoformat(), 'wirtschaftsjahr': ku.buchungsdatum.year,
        'vorlauf_bis': fenster_bis.isoformat(), 'guthaben': str(vorschau.guthaben),
        'netto_summe': str(netto_summe), 'ust_summe': str(ust_summe), 'sollstellungen': eintraege,
    }


def _betrags_codes(ku, mv, steuerpflichtig_vorab: bool) -> tuple:
    """Regeln 3, 4, 5, 7, 10: Betragslogik ueber ``tilgungsvorschau``. Liefert (Plan oder None, Grundcodes)."""
    from apps.buchhaltung.services.miet_zahlung_service import tilgungsvorschau

    sollstellungen = _offene_sollstellungen(mv)
    ss_je_id = {ss.id: ss for ss in sollstellungen}
    genannt = erk.extrahiere_opos_nummern(ku)
    try:
        # Stichtag = Zahlungsdatum, wie in ``erfasse_miet_zahlung`` (R6: dieselbe Filter-/Sortierlogik wie die echte Tilgung)
        vorschau = tilgungsvorschau(
            mv.pk, ku.betrag, ku.buchungsdatum, genannt, sollstellungen=sollstellungen, umsatzsteuer_option=mv.umsatzsteuer_option,
        )
    except ValidationError:
        return None, ['plan_fehler']
    touched = [z for z in vorschau.zeilen if z.vorgesehen > 0]
    steuerpflichtig = steuerpflichtig_vorab or _ist_steuerpflichtig(mv, [ss_je_id[z.sollstellung_id] for z in touched])
    vorlauf = timedelta(days=0 if steuerpflichtig else limits()['vorlauf_tage'])     # bei steuerpflichtig kein Fenster
    fenster_bis = ku.buchungsdatum + vorlauf

    codes = []
    if vorschau.guthaben > 0 or not touched:
        codes.append('guthaben')
    if any(z.vorgesehen < z.rest for z in touched):
        codes.append('teilzahlung')
    if any(z.typ != ss_service.TYP_MIETE for z in touched):
        codes.append('nicht_miete_typ')
    if any(z.periode > fenster_bis for z in touched):
        codes.append('vor_leistungsbeginn')
    elif any(z.faellig_am > fenster_bis for z in touched):
        codes.append('nicht_faellig')
    codes.extend(_opos_codes(ku, mv, genannt, touched))
    plan = _baue_plan(ku, vorschau, touched, ss_je_id, fenster_bis) if touched else None
    if plan is not None:
        plan['steuerpflichtig'] = steuerpflichtig
    return plan, codes


def _opos_codes(ku, mv, genannt, touched) -> list:
    """Regel 10: jede im Text genannte OPOS-Nummer einer Miet-Sollstellung des Objekts muss von der Standard-Tilgung voll getroffen werden."""
    from apps.buchhaltung.models import MietSollstellung

    if not genannt:
        return []
    bekannt = set(MietSollstellung.objects.filter(
        opos_nr__in=genannt, objekt_id=ku.objekt_id, storniert_am__isnull=True,
    ).values_list('opos_nr', flat=True))
    voll = {z.opos_nr for z in touched if z.vorgesehen == z.rest}
    return ['opos_abweichend'] if bekannt - voll else []


def _steuer_codes(mv, plan, steuerpflichtig: bool) -> list:
    """Regel 5: steuerpflichtige Vertraege nur, wenn ``MIET_AUTOBUCHUNG_UST_AKTIV`` an ist."""
    if (steuerpflichtig or (plan or {}).get('steuerpflichtig')) and not ust_aktiv():
        return ['ust_gesperrt']
    return []


def _buchhaltungs_codes(ku, objekt, plan) -> list:
    """Regel 6: Wirtschaftsjahr, Konten, verbuchter Voranmeldungszeitraum (E5 mit derselben Funktion wie das Netz in ``Buchung.save``)."""
    from apps.buchhaltung.models import Buchung
    from apps.buchhaltung.services.ebanking_buchungs_service import _ermittle_bank_sachkonto
    from apps.buchhaltung.services.ust_voranmeldung_sperre_service import UStZeitraumGesperrt, pruefe_ust_zeitraum_offen
    from apps.konten.models import Konto
    from apps.objekte.models import Wirtschaftsjahr

    datum = ku.buchungsdatum
    wj = Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=datum.year).first()
    if wj is None:
        return ['wj_fehlt']
    if wj.status != 'offen':
        return ['wj_geschlossen']
    codes = []
    bank = _ermittle_bank_sachkonto(ku)
    if bank is None:
        codes.append('konto_fehlt')
    elif bank.kontonummer != '18000':                 # Ruecklagen-Bankkonto (18911) oder Fallback auf ein anderes Konto: nie automatisch
        codes.append('bankkonto_ruecklage')
    if plan is None:
        return codes
    ist_methode = any(e['buchungsmethode'] == 'ist' for e in plan['sollstellungen'])
    benoetigt = set()
    schluessel = set()
    for e in plan['sollstellungen']:
        if e['buchungsmethode'] != 'ist':
            continue
        schluessel.add('ust_pflichtig' if e['umsatzsteuer_option'] else 'ust_frei_4_12')
        for t in e['positionen']:
            if Decimal(t['netto']) > 0:
                benoetigt.add(t['erloeskonto'])
            if Decimal(t['ust']) > 0 and t['ust_konto']:
                benoetigt.add(t['ust_konto'])
            elif Decimal(t['ust']) > 0:
                benoetigt.add(ss_service.KONTO_UST)
    if benoetigt and set(Konto.objects.filter(wirtschaftsjahr=wj, kontonummer__in=benoetigt).values_list('kontonummer', flat=True)) != benoetigt:
        codes.append('konto_fehlt')
    if ist_methode:
        for kz in sorted(schluessel):
            try:
                pruefe_ust_zeitraum_offen(Buchung(objekt_id=objekt.pk, buchungsdatum=datum, steuer_kz=kz))
            except UStZeitraumGesperrt:
                codes.append('va_zeitraum_verbucht')
                break
    return codes


# ---------------------------------------------------------------------------
# Kriterienfunktion (REIN)
# ---------------------------------------------------------------------------

def pruefe(ku, objekt=None) -> Ergebnis:
    """Prueft EINEN Kontoumsatz gegen alle NIE-Regeln (Design 4f-9). Rein lesend: kein Schreiben, keine Sperre, keine Buchung.

    Liefert ``wuerde_buchen`` (kein Grundcode) oder ``abgelehnt`` mit der Liste aller zutreffenden Grundcodes (``GRUND_TEXTE``).
    ``objekt`` Default ``ku.objekt``. Die Funktion ist idempotent und unabhaengig vom Objekt-Modus (den prueft der Lauf).
    """
    objekt = objekt if objekt is not None else ku.objekt
    gruende = _rahmen_codes(ku, objekt)
    if gruende:
        return _abgelehnt(gruende)
    gruende = _status_codes(ku, _entscheid_von(ku))
    if gruende:
        return _abgelehnt(gruende)

    vorschlag = erk.finde_mieter_vorschlag(ku)
    gruende = _vorschlag_codes(ku, vorschlag)
    signale = list(vorschlag.signale) if vorschlag is not None else []
    if vorschlag is None or vorschlag.art != 'eindeutig' or vorschlag.personenkonto is None:
        return _abgelehnt(gruende or ['kein_vorschlag'], signale)

    pk = vorschlag.personenkonto
    mv = pk.mietvertrag
    gruende += _vertrag_codes(ku, pk, mv)
    gruende += _limit_und_zeit_codes(ku, objekt)
    plan, betrags_codes = _betrags_codes(ku, mv, bool(mv.umsatzsteuer_option))
    gruende += betrags_codes
    gruende += _steuer_codes(mv, plan, bool(mv.umsatzsteuer_option))
    gruende += _buchhaltungs_codes(ku, objekt, plan)
    gruende = _dedupe(gruende)
    if gruende:
        return _abgelehnt(gruende, signale, plan, pk.id, vorschlag.quelle)
    return Ergebnis('wuerde_buchen', [], signale, plan, pk.id, vorschlag.quelle)


# ---------------------------------------------------------------------------
# Kandidaten
# ---------------------------------------------------------------------------

def kandidaten(objekt):
    """QuerySet der Kontoumsaetze, die ein Lauf fuer ``objekt`` pruefen soll.

    Eingaenge im Status 'vorschlag' mit Mieter-Erkennung (miet_iban|miet_referenz), nicht aelter als die Altersgrenze, importiert ab
    ``miet_autobuchung_seit`` (kein Rueckstau; ohne ``seit`` keine Kandidaten) und ohne gesperrten/gebuchten/rueckgaengig gemachten
    Entscheid. Bereits abgelehnte Umsaetze bleiben Kandidaten (Neupruefung aktualisiert den Entscheid).
    """
    from apps.buchhaltung.models import Kontoumsatz

    from django.db.models import Case, IntegerField, Value, When

    seit = objekt.miet_autobuchung_seit
    if seit is None:
        return Kontoumsatz.objects.none()
    grenze = _heute() - timedelta(days=limits()['max_alter_tage'])
    return (
        Kontoumsatz.objects.filter(
            objekt=objekt, status='vorschlag', erkennungs_quelle__in=list(QUELLEN), betrag__gt=0,
            buchungsdatum__gte=grenze, importiert_am__gte=seit,
        )
        .exclude(autobuchung_entscheid__gesperrt=True)
        .exclude(autobuchung_entscheid__ergebnis__in=['gebucht', 'rueckgaengig'])
        # Umsaetze mit frueherem Fehler zuletzt: ein haengender alter Umsatz blockiert weder neue Umsaetze noch loest er dauerhaft den Schutzschalter aus
        .annotate(fehler_rang=Case(When(autobuchung_entscheid__ergebnis='fehler', then=Value(1)), default=Value(0), output_field=IntegerField()))
        .order_by('fehler_rang', 'buchungsdatum', 'importiert_am', 'pk')
    )


# ---------------------------------------------------------------------------
# Lauf
# ---------------------------------------------------------------------------

ERG_UEBERSPRUNGEN = 'uebersprungen'
ERG_OBJEKT_GESPERRT = 'objekt_gesperrt'
ERG_MODUS_GEAENDERT = 'modus_geaendert'
ERG_FEHLER = 'fehler'
ERG_BEREITS_VERBUCHT = 'uebersprungen_bereits_verbucht'      # paralleler Klick/Lauf war schneller oder Idempotenzschluessel existiert
_UEBERSPRUNGEN = (ERG_UEBERSPRUNGEN, ERG_BEREITS_VERBUCHT)


def _sperre_objekt(objekt_id):
    """Objekt (FOR NO KEY UPDATE, skip_locked) - None, wenn gerade anderweitig gesperrt."""
    from apps.objekte.models import Objekt

    return Objekt.objects.select_for_update(no_key=True, skip_locked=True).filter(pk=objekt_id).first()


def _sperre_personenkonto_skip(pk_id):
    from apps.konten.models import Personenkonto

    return Personenkonto.objects.select_for_update(of=('self',), skip_locked=True).filter(pk=pk_id).first()


def _sperre_kontoumsatz_skip(ku_id):
    from apps.buchhaltung.models import Kontoumsatz

    return Kontoumsatz.objects.select_for_update(of=('self',), skip_locked=True).select_related('objekt', 'bankkonto').filter(pk=ku_id).first()


def _schreibe_entscheid(ku, objekt, modus: str, ergebnis: Ergebnis, lauf, miet_zahlung=None, **extra):
    """Legt den Entscheid an oder aktualisiert ihn (OneToOne ``kontoumsatz``): keine neue Zeile bei Neupruefung.

    ``miet_zahlung`` nur beim Ergebnis 'gebucht' (die automatisch erzeugte Zahlung); ``extra``: weitere Felder (z.B. ``gesperrt``,
    ``rueckgaengig_am``), die zusammen mit dem Ergebnis geschrieben werden muessen (CheckConstraints).
    """
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    werte = dict(
        objekt=objekt, personenkonto_id=ergebnis.personenkonto_id, lauf=lauf, modus=modus, ergebnis=ergebnis.ergebnis,
        gruende=list(ergebnis.gruende), signale=list(ergebnis.signale), plan=ergebnis.plan, regel_version=regel_version(),
        zuletzt_geprueft_am=_jetzt(), miet_zahlung=miet_zahlung, **extra,
    )
    entscheid = MietAutobuchungEntscheid.objects.filter(kontoumsatz_id=ku.pk).first()
    if entscheid is None:
        return MietAutobuchungEntscheid.objects.create(kontoumsatz=ku, anzahl_pruefungen=1, **werte)
    for name, wert in werte.items():
        setattr(entscheid, name, wert)
    entscheid.anzahl_pruefungen += 1
    entscheid.save()
    return entscheid


def _geschuetzter_entscheid(ku) -> bool:
    """True, wenn der Entscheid nie mehr ueberschrieben werden darf (gesperrt, gebucht, rueckgaengig)."""
    e = _entscheid_von(ku)
    return e is not None and (e.gesperrt or e.ergebnis in ('gebucht', 'rueckgaengig'))


def _bearbeite_umsatz_gesperrt(ku_id, objekt_id, lauf) -> str:
    """Prueft (und im Modus 'scharf' bucht) einen Umsatz unter den Sperren Objekt (no_key) -> Personenkonto -> Kontoumsatz.

    Nichts wartet (skip_locked). Modus, Status und Entscheid-Sperre werden erst UNTER den Sperren gelesen. Der Probelauf schreibt nur
    den Entscheid, der Modus 'scharf' bucht bei ``wuerde_buchen`` ueber ``_buche_unter_sperren``. Rueckgabe: Ergebniscode
    ('wuerde_buchen' | 'gebucht' | 'abgelehnt' | ERG_*).
    """
    objekt = _sperre_objekt(objekt_id)
    if objekt is None:
        return ERG_OBJEKT_GESPERRT
    if not autobuchung_aktiv() or objekt.miet_autobuchung_modus not in AKTIVE_MODI or objekt.objekt_typ not in MIETOBJEKT_TYPEN:
        return ERG_MODUS_GEAENDERT
    from apps.buchhaltung.models import Kontoumsatz

    vorschlag_pk = Kontoumsatz.objects.filter(pk=ku_id).values_list('erkannt_personenkonto_id', flat=True).first()
    if vorschlag_pk is not None and _sperre_personenkonto_skip(vorschlag_pk) is None:
        return ERG_UEBERSPRUNGEN
    ku = _sperre_kontoumsatz_skip(ku_id)
    if ku is None or _geschuetzter_entscheid(ku):
        return ERG_UEBERSPRUNGEN
    if ku.erkannt_personenkonto_id != vorschlag_pk:        # Erkennung zwischen Lesen und Sperre geaendert: gesperrt wurde das falsche Konto
        return ERG_UEBERSPRUNGEN
    if ku.status != 'vorschlag':                           # paralleler Klick (oder anderer Weg) war schneller: nichts schreiben, nichts buchen
        return ERG_BEREITS_VERBUCHT if ku.status == 'verbucht' else ERG_UEBERSPRUNGEN

    modus = objekt.miet_autobuchung_modus
    ergebnis = pruefe(ku, objekt)
    if modus == MODUS_SCHARF and ergebnis.wuerde_buchen:
        return _buche_unter_sperren(ku, objekt, ergebnis, lauf)
    _schreibe_entscheid(ku, objekt, modus, ergebnis, lauf)
    return ergebnis.ergebnis


# ---------------------------------------------------------------------------
# Buchungsweg (Modus scharf)
# ---------------------------------------------------------------------------

def _system_user():
    """Der System-User ``immocore-autopilot`` (Datenmigration 0025), FAIL-CLOSED: ist der vorhandene Benutzer Superuser/Mitarbeiter oder hat er ein
    nutzbares Passwort, wird nicht gebucht (``SystemUserUnsicher``). Fehlt er (z.B. nach einem Flush), wird er inaktiv und ohne nutzbares Passwort
    angelegt (``erstellt_von``/``verbucht_von`` sind Fremdschluessel und verlangen keinen aktiven Benutzer). Nie wird ein echter Benutzer verwendet."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.hashers import make_password

    user, _neu = get_user_model().objects.get_or_create(
        username=AUTOPILOT_USERNAME,
        defaults=dict(
            first_name='IMMOCORE', last_name='Autopilot', email='autopilot@noreply.immocore.local', is_active=False,
            is_staff=False, is_superuser=False, password=make_password(None),
        ),
    )
    if user.is_superuser or user.is_staff or user.has_usable_password():
        raise SystemUserUnsicher(f'Der Benutzer {AUTOPILOT_USERNAME} ist Superuser/Mitarbeiter oder hat ein nutzbares Passwort.')
    return user


def _scharf_protokolliert(objekt) -> bool:
    """Fail-closed-Netz gegen eine Umgehung der Scharfschaltung (Admin, Shell, QuerySet.update): der juengste Eintrag des Einstellungsprotokolls
    muss 'scharf' sein, und ``miet_autobuchung_seit`` darf nicht VOR dessen Zeitpunkt liegen (kein Rueckdatieren)."""
    from apps.buchhaltung.models import MietAutobuchungEinstellungsprotokoll

    letzter = MietAutobuchungEinstellungsprotokoll.objects.filter(objekt=objekt).order_by('-geaendert_am').first()
    seit = objekt.miet_autobuchung_seit
    return letzter is not None and letzter.modus_neu == MODUS_SCHARF and seit is not None and seit >= letzter.geaendert_am


def idempotenz_schluessel(ku) -> uuid.UUID:
    """Deterministischer Idempotenzschluessel der Auto-Buchung eines Umsatzes (genau eine Zahlung je Umsatz)."""
    return uuid.uuid5(IDEMPOTENZ_NAMESPACE, f'miet-auto:{ku.pk}')


def _buchungstext(ku) -> str:
    return f"{ku.verwendungszweck or 'E-Banking Zahlungseingang'} — Auto-Buchung, Regel v{regel_version()}"


def _plan_positionen_soll(plan) -> list:
    """Geplante Positionen als sortierte Tupel (Sollstellung, BA, Betrag, Netto, USt) fuer den Vergleich mit der echten Tilgung."""
    ergebnis = []
    for eintrag in plan['sollstellungen']:
        for t in eintrag['positionen']:
            ergebnis.append((eintrag['sollstellung_id'], t['ba'], Decimal(t['betrag']), Decimal(t['netto']), Decimal(t['ust'])))
    return sorted(ergebnis)


def _nachkontrolle(zahlung, ku, ergebnis: Ergebnis) -> None:
    """Prueft die gebuchte Zahlung gegen den Plan (dieselbe Transaktion): Abweichung => ``PlanAbweichung`` => Rollback.

    Kontrolliert: Zahlung aktiv/ebanking/richtiges Konto, Betrag und Datum = Umsatz, Guthaben 0 (Cache UND Summe der Zuordnungen),
    getilgte Positionen (Sollstellung, BA, Betrag, Netto, USt) exakt = Plan, jede getilgte Sollstellung voll bezahlt, Umsatz verbucht.
    """
    from apps.buchhaltung.models import Kontoumsatz, MietSollstellung, MietZahlung, MietZahlungZuordnung

    z = MietZahlung.objects.get(pk=zahlung.pk)
    plan = ergebnis.plan or {}
    if (z.status != 'aktiv' or z.quelle != 'ebanking' or z.kontoumsatz_id != ku.pk or z.personenkonto_id != ergebnis.personenkonto_id
            or z.betrag != ku.betrag or z.zahlungsdatum != ku.buchungsdatum):
        raise PlanAbweichung('Die Zahlung entspricht nicht dem Kontoumsatz oder dem geplanten Mieterkonto.')
    zuordnungen = list(MietZahlungZuordnung.objects.select_related('position__ba').filter(zahlung=z, storniert_am__isnull=True))
    if z.guthaben != 0 or z.betrag_zugeordnet != z.betrag or sum(zu.betrag for zu in zuordnungen) != z.betrag:
        raise PlanAbweichung('Es ist Guthaben entstanden oder die Zuordnung deckt den Betrag nicht voll ab.')
    ist = sorted((str(zu.sollstellung_id), zu.position.ba.nr, zu.betrag, zu.netto_teil, zu.ust_teil) for zu in zuordnungen)
    if ist != _plan_positionen_soll(plan):
        raise PlanAbweichung('Die getilgten Positionen weichen vom Tilgungsplan ab.')
    if sum(zu.netto_teil for zu in zuordnungen) != Decimal(plan['netto_summe']) or sum(zu.ust_teil for zu in zuordnungen) != Decimal(plan['ust_summe']):
        raise PlanAbweichung('Netto/USt der Tilgung weichen vom Plan ab.')
    for ss in MietSollstellung.objects.filter(pk__in={zu.sollstellung_id for zu in zuordnungen}):
        if ss.ist_betrag != ss.summe_brutto:
            raise PlanAbweichung(f'Die Sollstellung {ss.opos_nr} ist nach der Tilgung nicht voll bezahlt.')
    ku_neu = Kontoumsatz.objects.get(pk=ku.pk)
    if ku_neu.status != 'verbucht' or ku_neu.buchung_id != z.buchung_id:
        raise PlanAbweichung('Der Kontoumsatz ist nach der Buchung nicht verbucht.')
    _nachkontrolle_hauptbuch(z, ku, ergebnis)


def _nachkontrolle_hauptbuch(zahlung, ku, ergebnis: Ergebnis) -> None:
    """Hauptbuch-Pruefung der gebuchten Zahlung (reine Pruefung im Auto-Pfad): Kopfbuchung Soll = Bank-Sachkonto des Umsatzes (genau eine
    Bank-Soll-Buchung), Betrag = Umsatz, Mieterkonto-Bein; Teilbuchungen-Haben (Ist-Erloes/USt) = Summe der Ist-Sollstellungen des Plans."""
    from apps.buchhaltung.models import Buchung
    from apps.buchhaltung.services.ebanking_buchungs_service import _ermittle_bank_sachkonto

    bank = _ermittle_bank_sachkonto(ku)
    kopf = Buchung.objects.filter(pk=zahlung.buchung_id).first()
    if (bank is None or kopf is None or kopf.soll_konto_id != bank.pk or kopf.haben_konto_id is not None or kopf.betrag != ku.betrag
            or kopf.personenkonto_id != zahlung.personenkonto_id or kopf.buchungsdatum != ku.buchungsdatum):
        raise PlanAbweichung('Die Kopfbuchung entspricht nicht dem Umsatz (Bank-Sachkonto, Betrag, Mieterkonto oder Datum).')
    if Buchung.objects.filter(miet_zahlung_id=zahlung.pk, soll_konto_id=bank.pk).count() != 1:
        raise PlanAbweichung('Es gibt nicht genau eine Bank-Buchung zu dieser Zahlung.')
    ist_haben = sum(b.betrag for b in Buchung.objects.filter(parent_buchung_id=kopf.pk, haben_konto__isnull=False))
    erwartet = sum(Decimal(e['vorgesehen']) for e in (ergebnis.plan or {}).get('sollstellungen', []) if e['buchungsmethode'] == 'ist')
    if ist_haben != erwartet:
        raise PlanAbweichung(f'Die Ist-Erlös-/USt-Teilbuchungen ({ist_haben}) weichen vom Plan ({erwartet}) ab.')


def _sperre_entscheid_zu_vorhandener_zahlung(ku, objekt, zahlung, lauf) -> None:
    """Der Idempotenzschluessel existiert schon, der Umsatz ist aber wieder offen: die vorhandene Zahlung wurde storniert/zurueckgegeben
    ohne dass die Storno-Sperre gesetzt wurde. Nichts buchen; den Entscheid auf 'rueckgaengig' + gesperrt ziehen (nie wieder automatisch)."""
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    if zahlung.status == 'aktiv' or MietAutobuchungEntscheid.objects.filter(miet_zahlung_id=zahlung.pk).exists():
        return
    ergebnis = Ergebnis('rueckgaengig', ['bereits_storniert'], [], None, zahlung.personenkonto_id, '')
    _schreibe_entscheid(
        ku, objekt, MODUS_SCHARF, ergebnis, lauf, miet_zahlung=zahlung, gesperrt=True,
        rueckgaengig_am=zahlung.storniert_am or _jetzt(), rueckgaengig_von=zahlung.storniert_von,
    )


def _fehler_ergebnis(ergebnis: Ergebnis, code: str, art: str = 'fehler') -> Ergebnis:
    return Ergebnis(art, [code], ergebnis.signale, ergebnis.plan, ergebnis.personenkonto_id, ergebnis.quelle)


def _buche_unter_sperren(ku, objekt, ergebnis: Ergebnis, lauf) -> str:
    """Bucht einen Umsatz, der ``pruefe`` bestanden hat. Aufruf NUR unter den Sperren Objekt -> Personenkonto -> Kontoumsatz.

    Dieselbe Engine wie der Klick (``erfasse_miet_zahlung``, ``quelle='ebanking'``, ``sollstellungs_ids=None`` = Standard-Tilgung), User =
    System-User, Idempotenzschluessel je Umsatz. Buchung + ``_nachkontrolle`` laufen in einem Savepoint: jede Abweichung rollt ALLES
    zurueck (nichts gebucht, Entscheid 'fehler' mit Grundcode, zaehlt fuer den Schutzschalter). Engine-Ablehnung (ValidationError, z.B.
    zwischenzeitlich geschlossenes WJ) => 'abgelehnt'. Bereits verbucht (paralleler Klick) => ``ERG_BEREITS_VERBUCHT``.
    """
    from apps.buchhaltung.models import MietZahlung
    from apps.buchhaltung.services.ebanking_buchungs_service import _ermittle_bank_sachkonto
    from apps.buchhaltung.services.miet_zahlung_service import KontoumsatzBereitsVerbucht, erfasse_miet_zahlung
    from apps.konten.models import Personenkonto

    if not _scharf_protokolliert(objekt):              # Fail-closed: Modus 'scharf' ohne protokollierte Freigabe wirkt wie Probelauf
        logger.error('Auto-Buchung Mieter: Objekt %s steht auf scharf ohne passenden Protokolleintrag - nichts gebucht', objekt.pk)
        _schreibe_entscheid(ku, objekt, MODUS_SCHARF, _fehler_ergebnis(ergebnis, 'scharf_ohne_protokoll', 'abgelehnt'), lauf)
        return 'abgelehnt'
    try:
        user = _system_user()
    except SystemUserUnsicher as exc:
        logger.error('Auto-Buchung Mieter: %s - nichts gebucht', exc)
        _schreibe_entscheid(ku, objekt, MODUS_SCHARF, _fehler_ergebnis(ergebnis, 'system_user_unsicher', 'abgelehnt'), lauf)
        return 'abgelehnt'
    schluessel = idempotenz_schluessel(ku)
    vorhanden = MietZahlung.objects.filter(idempotenz_schluessel=schluessel).first()
    if vorhanden is not None:
        _sperre_entscheid_zu_vorhandener_zahlung(ku, objekt, vorhanden, lauf)
        return ERG_BEREITS_VERBUCHT
    pk = Personenkonto.objects.select_related('mietvertrag').filter(pk=ergebnis.personenkonto_id).first()
    bank = _ermittle_bank_sachkonto(ku)
    if pk is None or pk.objekt_id != objekt.pk or bank is None:
        _schreibe_entscheid(ku, objekt, MODUS_SCHARF, _fehler_ergebnis(ergebnis, 'konto_fehlt', 'abgelehnt'), lauf)
        return 'abgelehnt'
    try:
        with transaction.atomic():
            zahlung = erfasse_miet_zahlung(
                pk, bank, ku.betrag, ku.buchungsdatum, user, buchungstext=_buchungstext(ku), sollstellungs_ids=None,
                idempotenz_schluessel=schluessel, kontoumsatz=ku, quelle='ebanking',
            )
            _nachkontrolle(zahlung, ku, ergebnis)
    except KontoumsatzBereitsVerbucht:
        return ERG_BEREITS_VERBUCHT
    except PlanAbweichung as exc:
        logger.error('Auto-Buchung Mieter: Nachkontrolle fuer Kontoumsatz %s fehlgeschlagen (zurueckgerollt): %s', ku.pk, exc)
        # Dauerfehler vermeiden: der Umsatz wird gesperrt (nur noch manuell buchbar), sonst wuerde jeder Lauf ihn erneut buchen und zurückrollen
        _schreibe_entscheid(ku, objekt, MODUS_SCHARF, _fehler_ergebnis(ergebnis, f'plan_abweichend:{exc}'[:200]), lauf, gesperrt=True)
        return ERG_FEHLER
    except ValidationError as exc:
        text = ' '.join(getattr(exc, 'messages', None) or [str(exc)])
        logger.warning('Auto-Buchung Mieter: Engine lehnt Kontoumsatz %s ab (nichts gebucht): %s', ku.pk, text)
        _schreibe_entscheid(ku, objekt, MODUS_SCHARF, _fehler_ergebnis(ergebnis, f'buchung_abgelehnt:{text}'[:200], 'abgelehnt'), lauf)
        return 'abgelehnt'
    gebucht = Ergebnis('gebucht', [], ergebnis.signale, ergebnis.plan, ergebnis.personenkonto_id, ergebnis.quelle)
    _schreibe_entscheid(ku, objekt, MODUS_SCHARF, gebucht, lauf, miet_zahlung=zahlung)
    return 'gebucht'


def _speichere_fehler(ku_id, objekt_id, lauf, exc) -> None:
    """Haelt einen unerwarteten Fehler als Entscheid 'fehler' fest (eigene Transaktion; nur der Exceptiontyp, keine Daten)."""
    from apps.buchhaltung.models import Kontoumsatz
    from apps.objekte.models import Objekt

    with transaction.atomic():
        ku = Kontoumsatz.objects.filter(pk=ku_id).first()
        objekt = Objekt.objects.filter(pk=objekt_id).first()
        if ku is None or objekt is None or _geschuetzter_entscheid(ku):
            return
        modus = objekt.miet_autobuchung_modus if objekt.miet_autobuchung_modus in AKTIVE_MODI else MODUS_PROBELAUF
        vorher = _entscheid_von(ku)
        fruehere = [g for g in (vorher.gruende or []) if str(g).startswith('fehler:')] if vorher is not None and vorher.ergebnis == 'fehler' else []
        gruende = fruehere + [f'fehler:{type(exc).__name__}']          # Zaehler = Zahl der Eintraege 'fehler:...' (aufeinanderfolgende Fehler)
        sperren = len(gruende) >= MAX_FEHLER_JE_UMSATZ
        if sperren:
            gruende.append('fehler_gesperrt')
        _schreibe_entscheid(ku, objekt, modus, Ergebnis('fehler', gruende), lauf, gesperrt=sperren)


def _bearbeite_umsatz(ku_id, objekt_id, lauf) -> str:
    """Ein Umsatz = eine eigene Transaktion (Savepoint innerhalb einer aeusseren). Ein Fehler bleibt auf diesen Umsatz beschraenkt."""
    try:
        with transaction.atomic():
            return _bearbeite_umsatz_gesperrt(ku_id, objekt_id, lauf)
    except Exception as exc:
        logger.exception('Auto-Buchung Mieter: Fehler bei Kontoumsatz %s', ku_id)
        try:
            _speichere_fehler(ku_id, objekt_id, lauf, exc)
        except Exception:
            logger.exception('Auto-Buchung Mieter: Fehler-Entscheid fuer %s nicht speicherbar', ku_id)
        return ERG_FEHLER


def _neuer_lauf(objekt, ausloeser: str, user):
    from apps.buchhaltung.models import MietAutobuchungLauf

    return MietAutobuchungLauf.objects.create(
        objekt=objekt, ausloeser=ausloeser, modus=objekt.miet_autobuchung_modus, regel_version=regel_version(),
        gestartet_am=_jetzt(), ausgeloest_von=user if (user is not None and getattr(user, 'pk', None)) else None,
    )


def _zaehle(lauf, ergebnis: str) -> None:
    lauf.anzahl_geprueft += 1
    if ergebnis == 'wuerde_buchen':
        lauf.anzahl_wuerde_buchen += 1
    elif ergebnis == 'gebucht':
        lauf.anzahl_gebucht += 1
    elif ergebnis == 'abgelehnt':
        lauf.anzahl_abgelehnt += 1
    elif ergebnis == ERG_FEHLER:
        lauf.anzahl_fehler += 1


def _schliesse_lauf(lauf) -> None:
    """Protokoll nur, wenn mindestens ein Umsatz geprueft wurde; sonst wird der leere Lauf wieder entfernt."""
    if lauf is None:
        return
    if lauf.anzahl_geprueft == 0:
        lauf.delete()
        return
    lauf.beendet_am = _jetzt()
    lauf.save()


def _lauf_fuer_objekt(objekt, ausloeser: str, user) -> dict:
    """Alle Kandidaten eines Objekts; Schutzschalter bei mehr als ``MAX_FEHLER_JE_LAUF`` Fehlern (Modus bleibt unveraendert)."""
    ku_ids = list(kandidaten(objekt).values_list('pk', flat=True))
    lauf = None
    status = 'gelaufen'
    for ku_id in ku_ids:
        if lauf is None:
            lauf = _neuer_lauf(objekt, ausloeser, user)
        code = _bearbeite_umsatz(ku_id, objekt.pk, lauf)
        if code == ERG_OBJEKT_GESPERRT:
            status = 'objekt_gesperrt'
            break
        if code == ERG_MODUS_GEAENDERT:
            status = 'modus_geaendert'
            break
        if code not in _UEBERSPRUNGEN:
            _zaehle(lauf, code)
        if lauf.anzahl_fehler > MAX_FEHLER_JE_LAUF:
            lauf.abgebrochen = True
            lauf.abbruch_grund = 'schutzschalter_fehler'
            status = 'abgebrochen'
            break
    antwort = {
        'objekt_id': str(objekt.pk), 'status': status, 'kandidaten': len(ku_ids),
        'geprueft': lauf.anzahl_geprueft if lauf else 0, 'wuerde_buchen': lauf.anzahl_wuerde_buchen if lauf else 0,
        'gebucht': lauf.anzahl_gebucht if lauf else 0, 'abgelehnt': lauf.anzahl_abgelehnt if lauf else 0, 'fehler': lauf.anzahl_fehler if lauf else 0,
        'lauf_id': str(lauf.pk) if lauf is not None and lauf.anzahl_geprueft else None,
    }
    _schliesse_lauf(lauf)
    return antwort


def fuehre_lauf_aus(objekt_ids=None, ausloeser: str = 'zeitplan', user=None) -> dict:
    """Fuehrt den Auto-Buchungs-Lauf fuer die Objekte aus (``None`` = alle mit aktivem Modus).

    Bearbeitet nur Objekte mit Modus ungleich 'aus' UND ZH/SEV, und nur bei eingeschaltetem globalem Schalter (sonst sofort leer).
    Je Objekt ein Lauf-Protokoll (nur bei mindestens einem geprueften Umsatz), je Umsatz eine eigene Transaktion. Im Probelauf werden
    nur Entscheide geschrieben, im Modus 'scharf' wird gebucht. Danach wird der Abgleich der Probelauf-Entscheide mit manuellen
    Buchungen aktualisiert.
    Rueckgabe: JSON-faehiges Dict ``{'aktiv': bool, 'objekte': [...]}``.
    """
    from apps.objekte.models import Objekt

    if ausloeser not in AUSLOESER:
        raise MietAutobuchungFehler(f'Unbekannter Auslöser „{ausloeser}“.')
    if not autobuchung_aktiv():
        return {'aktiv': False, 'objekte': []}
    qs = Objekt.objects.filter(miet_autobuchung_modus__in=list(AKTIVE_MODI), objekt_typ__in=list(MIETOBJEKT_TYPEN))
    if objekt_ids is not None:
        qs = qs.filter(pk__in=[str(i) for i in objekt_ids])
    ergebnisse = []
    for objekt in qs.order_by('objektnummer', 'pk'):
        try:
            ergebnisse.append(_lauf_fuer_objekt(objekt, ausloeser, user))
            abgleich_aktualisieren(objekt)
        except Exception:
            logger.exception('Auto-Buchung Mieter: Lauf fuer Objekt %s fehlgeschlagen', objekt.pk)
            ergebnisse.append({'objekt_id': str(objekt.pk), 'status': 'fehler', 'kandidaten': 0, 'geprueft': 0,
                               'wuerde_buchen': 0, 'gebucht': 0, 'abgelehnt': 0, 'fehler': 0, 'lauf_id': None})
    return {'aktiv': True, 'objekte': ergebnisse}


# ---------------------------------------------------------------------------
# Abgleich Probelauf <-> manuelle Buchung, Quote
# ---------------------------------------------------------------------------

def berechne_abgleich(entscheid) -> str:
    """Vergleicht einen Probelauf-Entscheid ('wuerde_buchen') mit der danach manuell gebuchten Mietzahlung (nur lesend).

    'gleich': gleiches Mieterkonto und je Sollstellung genau der geplante Betrag, kein Guthaben. 'anderes_konto': auf ein anderes
    Mieterkonto gebucht oder auf anderem Weg verbucht (kein Mietzahlungs-Weg). 'anderer_betrag': gleiches Konto, aber die Tilgung
    weicht vom Plan ab. 'nicht_gebucht': noch keine aktive Mietzahlung zum Umsatz.
    """
    from apps.buchhaltung.models import MietZahlung, MietZahlungZuordnung

    ku = entscheid.kontoumsatz
    zahlung = MietZahlung.objects.filter(kontoumsatz_id=ku.pk, status='aktiv').first()
    if zahlung is None:
        return 'anderes_konto' if ku.status == 'verbucht' else 'nicht_gebucht'
    if zahlung.personenkonto_id != entscheid.personenkonto_id:
        return 'anderes_konto'
    ist: dict = {}
    for ss_id, betrag in MietZahlungZuordnung.objects.filter(zahlung=zahlung, storniert_am__isnull=True).values_list('sollstellung_id', 'betrag'):
        ist[str(ss_id)] = ist.get(str(ss_id), _NULL) + betrag
    plan = entscheid.plan or {}
    soll = {e['sollstellung_id']: Decimal(e['vorgesehen']) for e in plan.get('sollstellungen', [])}
    return 'gleich' if (ist == soll and zahlung.guthaben == 0) else 'anderer_betrag'


def abgleich_aktualisieren(objekt=None) -> int:
    """Aktualisiert ``abgleich`` aller Probelauf-Entscheide 'wuerde_buchen' (eines Objekts oder aller); liefert die Zahl der Aenderungen."""
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    qs = MietAutobuchungEntscheid.objects.filter(modus=MODUS_PROBELAUF, ergebnis='wuerde_buchen').select_related('kontoumsatz')
    if objekt is not None:
        qs = qs.filter(objekt=objekt)
    geaendert = 0
    for entscheid in qs:
        neu = berechne_abgleich(entscheid)
        if neu != entscheid.abgleich:
            MietAutobuchungEntscheid.objects.filter(pk=entscheid.pk).update(abgleich=neu, abgleich_am=_jetzt())
            geaendert += 1
    return geaendert


def abgleich_nach_manueller_buchung(kontoumsatz) -> None:
    """Hook nach einer erfolgreichen manuellen (Klick-)Buchung eines Umsatzes: aktualisiert den Abgleich eines Probelauf-Entscheids dieses
    Umsatzes. Ohne Entscheid ein No-op; ein Fehler hier darf die Buchung nie beeintraechtigen (eigener Savepoint, Fehler nur geloggt)."""
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    try:
        with transaction.atomic():
            entscheid = MietAutobuchungEntscheid.objects.select_related('kontoumsatz').filter(
                kontoumsatz_id=kontoumsatz.pk, modus=MODUS_PROBELAUF, ergebnis='wuerde_buchen',
            ).first()
            if entscheid is None:
                return
            neu = berechne_abgleich(entscheid)
            if neu != entscheid.abgleich:
                MietAutobuchungEntscheid.objects.filter(pk=entscheid.pk).update(abgleich=neu, abgleich_am=_jetzt())
    except Exception:
        logger.exception('Auto-Buchung Mieter: Abgleich nach manueller Buchung (Kontoumsatz %s) fehlgeschlagen', kontoumsatz.pk)


_ABWEICHUNG_TEXT_NICHT_GEBUCHT = 'ignoriert oder manuell gebucht und wieder storniert'


def _vergleichsklasse(entscheid) -> str:
    """'gleich' | 'abweichung' | 'offen' fuer einen Probelauf-Entscheid. 'nicht_gebucht' ist eine Abweichung, wenn der Umsatz ignoriert wurde oder die
    manuelle Zahlung wieder storniert wurde (Entscheid ``gesperrt``) - er faellt nie still aus dem Nenner; sonst ist er noch offen (kein Vergleich)."""
    if entscheid.abgleich == 'gleich':
        return 'gleich'
    if entscheid.abgleich in ('anderes_konto', 'anderer_betrag'):
        return 'abweichung'
    if entscheid.abgleich == 'nicht_gebucht' and (entscheid.gesperrt or entscheid.kontoumsatz.status == 'ignoriert'):
        return 'abweichung'
    return 'offen'


def _abweichung_text(entscheid) -> str:
    ku = entscheid.kontoumsatz
    art = _ABWEICHUNG_TEXT_NICHT_GEBUCHT if entscheid.abgleich == 'nicht_gebucht' else entscheid.get_abgleich_display()
    return f'{ku.buchungsdatum:%d.%m.%Y} {ku.betrag} € ({art})'


def probelauf_quote(objekt, abweichungen_limit: int = 3) -> dict:
    """Probelauf-Quote eines Objekts (Kriterium der Scharfschaltung, 4f-9b), in EINEM Durchgang berechnet (einmal je Aufruf von Status/Freigabe).

    Es zaehlen nur Probelauf-Entscheide 'wuerde_buchen' der AKTUELLEN Regelversion und der AKTUELLEN Probelaufphase
    (``zuletzt_geprueft_am >= miet_autobuchung_seit``). Verglichen (``bewertet``) = gleich + Abweichungen; Abweichungen sind 'anderes_konto',
    'anderer_betrag' und 'nicht_gebucht' bei ignoriertem Umsatz bzw. manuell gebuchter und wieder stornierter Zahlung. Zusaetzlich: Zahl der
    Kalendermonate und Spanne (Tage) der verglichenen Zahlungsdaten sowie die ersten Abweichungen als Text.
    """
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    seit = objekt.miet_autobuchung_seit
    entscheide = [] if seit is None else list(MietAutobuchungEntscheid.objects.filter(
        objekt=objekt, modus=MODUS_PROBELAUF, ergebnis='wuerde_buchen', regel_version=regel_version(), zuletzt_geprueft_am__gte=seit,
    ).select_related('kontoumsatz').order_by('kontoumsatz__buchungsdatum', 'pk'))
    klassen = [(e, _vergleichsklasse(e)) for e in entscheide]
    gleich = sum(1 for _e, k in klassen if k == 'gleich')
    abweichend = [e for e, k in klassen if k == 'abweichung']
    verglichen = [e.kontoumsatz.buchungsdatum for e, k in klassen if k != 'offen']
    bewertet = gleich + len(abweichend)
    quote = (Decimal(gleich) * 100 / bewertet).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP) if bewertet else None
    je_abgleich = Counter(e.abgleich for e in entscheide)
    text = '; '.join(_abweichung_text(e) for e in abweichend[:abweichungen_limit]) + (' …' if len(abweichend) > abweichungen_limit else '')
    return {
        'gesamt_wuerde_buchen': len(entscheide), 'gleich': gleich, 'anderes_konto': je_abgleich['anderes_konto'],
        'anderer_betrag': je_abgleich['anderer_betrag'], 'nicht_gebucht': je_abgleich['nicht_gebucht'],
        'nicht_gebucht_abweichend': sum(1 for e in abweichend if e.abgleich == 'nicht_gebucht'),
        'abweichungen': len(abweichend), 'abweichungen_text': text, 'noch_nicht_verglichen': je_abgleich[''],
        'bewertet': bewertet, 'quote_prozent': None if quote is None else str(quote),
        'monate': len({(d.year, d.month) for d in verglichen}), 'spanne_tage': (max(verglichen) - min(verglichen)).days if verglichen else 0,
        'mindestens_vergleiche': min_vergleiche(),
        'seit': seit.isoformat() if seit else None, 'tage_im_probelauf': (_jetzt() - seit).days if seit else None,
    }


# ---------------------------------------------------------------------------
# Storno-Sperre B3 (explizit aus dem Buchungspfad, KEINE Signals)
# ---------------------------------------------------------------------------

WEG_STORNO, WEG_ZUORDNUNG_AUFGEHOBEN, WEG_RUECKLASTSCHRIFT = 'storno', 'zuordnung_aufgehoben', 'ruecklastschrift'


def _setze_rueckgaengig(entscheid, weg: str, user) -> None:
    """Entscheid 'rueckgaengig' + gesperrt (atomar mit dem Storno): der Umsatz wird nie wieder automatisch gebucht."""
    jetzt = _jetzt()
    entscheid.ergebnis = 'rueckgaengig'
    entscheid.gesperrt = True
    entscheid.rueckgaengig_am = entscheid.rueckgaengig_am or jetzt
    entscheid.rueckgaengig_von = entscheid.rueckgaengig_von or user
    entscheid.gruende = _dedupe(list(entscheid.gruende or []) + [f'rueckgaengig_{weg}'])
    entscheid.save()


def _entscheid_gesperrt_holen(**filter):
    """Entscheid (FOR UPDATE) nach Filter, oder None. Existiert keiner, wird NICHT gesperrt (kein zusaetzliche Sperre fuer Objekte ohne
    Auto-Buchung, die Sperrreihenfolge der Storno-Wege bleibt unveraendert); ein Entscheid zu einer Zahlung/einem Umsatz entsteht nur
    unter der Kontoumsatz-Sperre, die der Aufrufer haelt."""
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    qs = MietAutobuchungEntscheid.objects.filter(**filter)
    if not qs.exists():
        return None
    return qs.select_for_update().first()


def _sperre_umsatz_nach_manuellem_storno(kontoumsatz) -> None:
    """Eine MANUELL gebuchte E-Banking-Mietzahlung wurde storniert, der Umsatz ist wieder 'Vorschlag': die Automatik darf ihn nicht
    sofort neu buchen. Vorhandener Entscheid => gesperrt; sonst (nur bei Modus ungleich 'aus') ein gesperrter, abgelehnter Entscheid."""
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    entscheid = _entscheid_gesperrt_holen(kontoumsatz_id=kontoumsatz.pk)
    if entscheid is not None:
        if not entscheid.gesperrt:
            entscheid.gesperrt = True
            entscheid.save(update_fields=['gesperrt'])
        return
    objekt = kontoumsatz.objekt
    if objekt is None or objekt.miet_autobuchung_modus not in AKTIVE_MODI:
        return
    MietAutobuchungEntscheid.objects.create(
        kontoumsatz=kontoumsatz, objekt=objekt, modus=objekt.miet_autobuchung_modus, ergebnis='abgelehnt', gruende=['manuell_storniert'],
        regel_version=regel_version(), zuletzt_geprueft_am=_jetzt(), gesperrt=True,
    )


def sperre_kontoumsatz_nach_storno(kontoumsatz) -> None:
    """Oeffentlicher Einstieg fuer Storno-Wege OHNE Mietzahlung am Umsatz (Kautions-Storno: Eingang, Split, Zins, Rueckzahlung): der Umsatz faellt
    auf offen/erkannt/vorschlag zurueck und darf nicht automatisch als Miete neu gebucht werden. Aufrufer haelt die Kontoumsatz-Sperre."""
    _sperre_umsatz_nach_manuellem_storno(kontoumsatz)


def sperre_nach_storno(zahlung, weg: str, user, kontoumsatz=None) -> None:
    """Storno-Sperre (Design B3): nach JEDEM Storno/Aufheben einer Mietzahlung explizit aus dem Service aufgerufen.

    * Gehoert die Zahlung zu einem Entscheid (automatisch gebucht): Entscheid atomar auf 'rueckgaengig' + ``gesperrt`` (+ am/von, Weg als
      Grundcode). Das gilt unabhaengig vom globalen Schalter (eine Sperre darf nie an einem ausgeschalteten Schalter scheitern).
    * Sonst, bei einer E-Banking-Zahlung mit Kontoumsatz (``kontoumsatz``, nur der Storno loest den Umsatz): der Umsatz wird gegen
      automatisches Neubuchen gesperrt (siehe ``_sperre_umsatz_nach_manuellem_storno``).

    Muss in der Transaktion des Stornos laufen (Aufrufer sind ``transaction.atomic``): ein Fehler hier rollt den Storno zurueck.
    Sperrreihenfolge: der Aufrufer haelt Personenkonto -> Kontoumsatz -> Zahlung; der Entscheid wird ZULETZT gesperrt.
    """
    entscheid = _entscheid_gesperrt_holen(miet_zahlung_id=zahlung.pk)
    if entscheid is not None:
        _setze_rueckgaengig(entscheid, weg, user)
        return
    if kontoumsatz is not None and zahlung.quelle == 'ebanking':
        _sperre_umsatz_nach_manuellem_storno(kontoumsatz)


# ---------------------------------------------------------------------------
# Pruefliste: geprueft, rueckgaengig, umbuchen, Zaehler
# ---------------------------------------------------------------------------

def _gebuchter_entscheid(entscheid):
    """Aktuelle Zeile eines Entscheids; muss 'gebucht' mit aktiver Zahlung sein (sonst Fehler)."""
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    e = MietAutobuchungEntscheid.objects.select_related('kontoumsatz', 'miet_zahlung').get(pk=entscheid.pk)
    if e.ergebnis != 'gebucht' or e.miet_zahlung_id is None:
        raise MietAutobuchungFehler('Nur automatisch gebuchte Umsätze (Ergebnis „gebucht“) können bearbeitet werden.')
    if e.miet_zahlung.status != 'aktiv':
        raise MietAutobuchungFehler('Die automatisch erzeugte Mietzahlung ist nicht mehr aktiv.')
    return e


def markiere_geprueft(entscheid, user):
    """Menschlicher Pruefvermerk (geprueft_am/-von) fuer EINEN automatisch gebuchten Entscheid. Idempotent (bereits geprueft: unveraendert)."""
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    if user is None:
        raise MietAutobuchungFehler('Für den Prüfvermerk ist ein Benutzer erforderlich.')
    with transaction.atomic():
        e = MietAutobuchungEntscheid.objects.select_for_update().get(pk=entscheid.pk)
        if e.ergebnis != 'gebucht':
            raise MietAutobuchungFehler('Nur automatisch gebuchte Umsätze (Ergebnis „gebucht“) können als geprüft markiert werden.')
        if e.geprueft_am is None:
            e.geprueft_am = _jetzt()
            e.geprueft_von = user
            e.save(update_fields=['geprueft_am', 'geprueft_von'])
    return e


def markiere_geprueft_sammel(ids, user) -> dict:
    """Sammelaktion 'geprueft': nur Entscheide mit Ergebnis 'gebucht' werden markiert, alle anderen (und unbekannte IDs) werden mit Grund
    gemeldet, nicht als Fehler. Hoechstens ``MAX_SAMMEL`` IDs. Zeilen werden in fester Reihenfolge (pk) gesperrt."""
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    if user is None:
        raise MietAutobuchungFehler('Für den Prüfvermerk ist ein Benutzer erforderlich.')
    if not isinstance(ids, (list, tuple)) or not ids:
        raise MietAutobuchungFehler('ids muss eine nicht leere Liste von Entscheid-IDs sein.')
    if len(ids) > MAX_SAMMEL:
        raise MietAutobuchungFehler(f'Höchstens {MAX_SAMMEL} Entscheide je Aufruf.')
    try:
        gewuenscht = list(dict.fromkeys(uuid.UUID(str(i)) for i in ids))
    except ValueError:
        raise MietAutobuchungFehler('ids enthält eine ungültige ID.')
    geprueft, bereits, uebersprungen = [], [], []
    with transaction.atomic():
        zeilen = list(MietAutobuchungEntscheid.objects.select_for_update().filter(pk__in=gewuenscht).order_by('pk'))
        jetzt = _jetzt()
        for e in zeilen:
            if e.ergebnis != 'gebucht':
                uebersprungen.append({'id': str(e.pk), 'grund': 'Ergebnis ist nicht „gebucht“.'})
            elif e.geprueft_am is not None:
                bereits.append(str(e.pk))
            else:
                MietAutobuchungEntscheid.objects.filter(pk=e.pk).update(geprueft_am=jetzt, geprueft_von=user)
                geprueft.append(str(e.pk))
        uebersprungen += [{'id': str(i), 'grund': 'Entscheid nicht gefunden.'} for i in gewuenscht if i not in {z.pk for z in zeilen}]
    return {'geprueft': len(geprueft), 'bereits_geprueft': len(bereits), 'uebersprungen': uebersprungen, 'geprueft_ids': geprueft}


def _grund_pflicht(grund) -> str:
    grund = (grund or '').strip()
    if not grund:
        raise MietAutobuchungFehler('Ein Grund ist erforderlich.')
    return grund


def mache_rueckgaengig(entscheid, grund: str, user):
    """„Rueckgaengig“ einer Auto-Buchung: ``storniere_miet_zahlung`` (alle Gegenbuchungen, Umsatz wieder offen) und - atomar im selben
    Service-Aufruf (``sperre_nach_storno``) - Entscheid 'rueckgaengig' + gesperrt. Jeder Fehler rollt alles zurueck (nichts geaendert)."""
    from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung

    grund = _grund_pflicht(grund)
    if user is None:
        raise MietAutobuchungFehler('Für das Rückgängigmachen ist ein Benutzer erforderlich.')
    with transaction.atomic():
        e = _gebuchter_entscheid(entscheid)
        storniere_miet_zahlung(e.miet_zahlung, f'Auto-Buchung rückgängig: {grund}', user)
        e.refresh_from_db()
        if e.ergebnis != 'rueckgaengig' or not e.gesperrt:        # Netz: die Sperre MUSS gesetzt sein, sonst Rollback
            raise MietAutobuchungFehler('Interner Fehler: die Storno-Sperre wurde nicht gesetzt (alles zurückgerollt).')
    return e


def buche_um(entscheid, personenkonto, grund: str, user):
    """„Rueckgaengig und anderem Mieter zuordnen“: Storno der Auto-Zahlung und manuelle (Klick-)Buchung desselben Umsatzes auf ein anderes
    Mieterkonto in EINER Transaktion. Der Entscheid bleibt 'rueckgaengig' + gesperrt und dokumentiert die Umbuchung (``plan['umbuchung']``,
    Grundcode 'umgebucht'). Fehler (z.B. Ziel ungueltig, WJ/Konto fehlt) => nichts geaendert."""
    from apps.buchhaltung.models import Kontoumsatz
    from apps.buchhaltung.services.ebanking_buchungs_service import _ermittle_bank_sachkonto
    from apps.buchhaltung.services.miet_zahlung_service import (
        _sperre_objekt_vor_personenkonto, erfasse_miet_zahlung, storniere_miet_zahlung,
    )

    grund = _grund_pflicht(grund)
    if user is None:
        raise MietAutobuchungFehler('Für die Umbuchung ist ein Benutzer erforderlich.')
    with transaction.atomic():
        e = _gebuchter_entscheid(entscheid)
        alt = e.miet_zahlung
        if personenkonto is None or not personenkonto.ist_mieterkonto or personenkonto.mietvertrag_id is None:
            raise MietAutobuchungFehler('Das Zielkonto muss ein Mieterkonto mit Mietvertrag sein.')
        if personenkonto.objekt_id != e.kontoumsatz.objekt_id:
            raise MietAutobuchungFehler('Das Zielkonto gehört nicht zum Objekt des Kontoumsatzes.')
        if personenkonto.pk == alt.personenkonto_id:
            raise MietAutobuchungFehler('Das Zielkonto ist das bisherige Mieterkonto: bitte ein anderes wählen.')
        _sperre_objekt_vor_personenkonto(personenkonto.pk)            # Objekt zuerst (wie erfasse_miet_zahlung)
        storniere_miet_zahlung(alt, f'Auto-Buchung rückgängig und umgebucht: {grund}', user)
        ku = Kontoumsatz.objects.get(pk=e.kontoumsatz_id)
        bank = _ermittle_bank_sachkonto(ku)
        if bank is None:
            raise MietAutobuchungFehler('Kein Bank-Sachkonto (18xxx) im Wirtschaftsjahr des Umsatzdatums gefunden.')
        neu = erfasse_miet_zahlung(
            personenkonto, bank, ku.betrag, ku.buchungsdatum, user,
            buchungstext=f"{ku.verwendungszweck or 'E-Banking Zahlungseingang'} — Umbuchung Auto-Entscheid {e.pk}",
            kontoumsatz=ku, quelle='ebanking',
        )
        e.refresh_from_db()
        if e.ergebnis != 'rueckgaengig' or not e.gesperrt:
            raise MietAutobuchungFehler('Interner Fehler: die Storno-Sperre wurde nicht gesetzt (alles zurückgerollt).')
        plan = dict(e.plan or {})
        plan['umbuchung'] = {
            'neue_zahlung_id': str(neu.pk), 'personenkonto_id': str(personenkonto.pk), 'kontonummer': personenkonto.kontonummer,
            'am': _jetzt().isoformat(), 'von': user.get_username(), 'grund': grund,
        }
        e.plan = plan
        e.gruende = _dedupe(list(e.gruende or []) + ['umgebucht'])
        e.save(update_fields=['plan', 'gruende'])
    return e


def ungeprueft_zaehler(objekt=None) -> dict:
    """Zaehler fuer das Badge „Automatisch gebucht - bitte pruefen“: automatisch gebuchte Entscheide ohne Pruefvermerk, gesamt und je Objekt."""
    from django.db.models import Count

    from apps.buchhaltung.models import MietAutobuchungEntscheid

    qs = MietAutobuchungEntscheid.objects.filter(ergebnis='gebucht', geprueft_am__isnull=True)
    if objekt is not None:
        qs = qs.filter(objekt=objekt)
    je_objekt = {str(o): n for o, n in qs.values_list('objekt_id').annotate(n=Count('id')).order_by()}
    return {'gesamt': sum(je_objekt.values()), 'je_objekt': je_objekt}


# ---------------------------------------------------------------------------
# Moduswechsel und Status
# ---------------------------------------------------------------------------

def pruefe_protokoll_unveraenderlich(protokoll) -> None:
    """Einstellungsprotokoll-Zeilen werden nur angelegt, nie geaendert."""
    if not protokoll._state.adding:
        raise ValidationError('Das Einstellungsprotokoll der Auto-Buchung ist unveränderlich.')


def pruefe_protokoll_nicht_loeschbar() -> None:
    raise ValidationError('Das Einstellungsprotokoll der Auto-Buchung kann nicht gelöscht werden.')


def scharf_voraussetzungen(objekt, user=None, quote=None) -> list:
    """Alle Voraussetzungen der Scharfschaltung als Liste ``{code, ok, text}`` (nur lesend; Grundlage von ``wechsle_modus`` und Status).

    Regeln (alle zugleich, konservativ): globaler Schalter an; Benutzer ist Superuser (nur wenn ``user`` angegeben); Objekt steht im
    Probelauf; Probelauf laeuft seit mindestens ``MIN_PROBELAUF_TAGE`` Tagen; mindestens ``min_vergleiche()`` verglichene Probelauf-Umsaetze UND diese
    stammen aus mindestens ``MIN_ZYKLUS_MONATE`` Kalendermonaten UND spannen mindestens ``MIN_PROBELAUF_TAGE`` Tage; Quote 100 % (keine Abweichung).
    ``quote``: bereits berechnetes ``probelauf_quote`` (damit es je Anfrage nur einmal berechnet wird).
    Jeder Eintrag traegt ``ausnahme_moeglich``: True NUR fuer die Hürden-Codes ``AUSNAHME_HUERDEN`` (ein Superuser darf sie mit Pflicht-Begruendung
    ueberspringen, 4f-9d); die 100-%-Quote und alle uebrigen Voraussetzungen sind nie uebersteuerbar.
    """
    quote = quote if quote is not None else probelauf_quote(objekt)
    seit = objekt.miet_autobuchung_seit
    tage = (_jetzt() - seit).days if seit else None
    quote_text = (str(quote['quote_prozent']).replace('.', ',') + ' %') if quote['quote_prozent'] is not None else 'keine'
    mindest = quote['mindestens_vergleiche']
    liste = [
        {'code': 'global_aktiv', 'ok': autobuchung_aktiv(), 'text': 'Der globale Schalter MIET_AUTOBUCHUNG_AKTIV ist eingeschaltet.'},
    ]
    if user is not None:
        liste.append({'code': 'superuser', 'ok': bool(getattr(user, 'is_superuser', False)), 'text': MSG_NUR_SUPERUSER})
    liste += [
        {'code': 'im_probelauf', 'ok': objekt.miet_autobuchung_modus == MODUS_PROBELAUF,
         'text': f'Das Objekt muss im Modus „probelauf“ stehen (aktuell „{objekt.miet_autobuchung_modus}“).'},
        {'code': 'probelauf_dauer', 'ok': tage is not None and tage >= MIN_PROBELAUF_TAGE,
         'text': f'Der Probelauf läuft erst seit {tage if tage is not None else 0} Tag(en); mindestens {MIN_PROBELAUF_TAGE} Tage (ein voller Mietzyklus) sind erforderlich.'},
        {'code': 'probelauf_vergleiche', 'ok': quote['bewertet'] >= mindest,
         'text': f'Es wurden erst {quote["bewertet"]} Probelauf-Umsätze mit einer manuellen Buchung verglichen; mindestens {mindest} sind erforderlich '
                 '(nur Entscheide der aktuellen Regelversion und der aktuellen Probelaufphase zählen).'},
        {'code': 'probelauf_zyklus', 'ok': quote['monate'] >= MIN_ZYKLUS_MONATE and quote['spanne_tage'] >= MIN_PROBELAUF_TAGE,
         'text': f'Die verglichenen Zahlungen stammen aus {quote["monate"]} Kalendermonat(en) (Spanne {quote["spanne_tage"]} Tage); '
                 f'erforderlich sind mindestens {MIN_ZYKLUS_MONATE} Kalendermonate UND {MIN_PROBELAUF_TAGE} Tage Spanne.'},
        {'code': 'probelauf_quote', 'ok': quote['abweichungen'] == 0,
         'text': f'Probelauf-Quote {quote_text} ({quote["gleich"]}/{quote["bewertet"]}), Abweichung: {quote["abweichungen_text"]}. '
                 'Jede Abweichung blockiert die Scharfschaltung (100 % erforderlich, keine Ausnahme).'
                 if quote['abweichungen'] else f'Probelauf-Quote {quote_text} ({quote["gleich"]}/{quote["bewertet"]}).'},
    ]
    for eintrag in liste:
        eintrag['ausnahme_moeglich'] = eintrag['code'] in AUSNAHME_HUERDEN
    return liste


def ausnahme_hindernisse(voraussetzungen: list, quote: dict) -> list:
    """Gruende, warum die Scharfschaltung auch MIT Ausnahme nicht moeglich ist (leer = Ausnahme zulaessig): jede offene Voraussetzung, die keine
    Huerde ist (Superuser, Schalter, Modus, Quote 100 %), jede Abweichung, und - Systemannahme, damit die Quote ueberhaupt etwas belegt - mindestens
    ein verglichener Probelauf-Umsatz."""
    gruende = [v['text'] for v in voraussetzungen if not v['ok'] and not v.get('ausnahme_moeglich')]
    if quote['abweichungen'] and not any(not v['ok'] and v['code'] == 'probelauf_quote' for v in voraussetzungen):
        gruende.append(f'Es gibt {quote["abweichungen"]} Abweichung(en) im Probelauf: {quote["abweichungen_text"]}')
    if quote['bewertet'] < 1:
        gruende.append('Es wurde noch kein einziger Probelauf-Umsatz mit einer manuellen Buchung verglichen; auch mit Ausnahme muss die Quote etwas belegen '
                       '(mindestens 1 Vergleich).')
    return gruende


def ist_ausnahme_eintrag(protokoll) -> bool:
    """True, wenn der Protokolleintrag (oder dessen Begruendungstext) eine Scharfschaltung MIT Ausnahme ist (konstantes Praefix ``AUSNAHME_PRAEFIX``)."""
    if isinstance(protokoll, str):
        text = protokoll
    else:
        if getattr(protokoll, 'modus_neu', MODUS_SCHARF) != MODUS_SCHARF:
            return False
        text = getattr(protokoll, 'begruendung', '') or ''
    return text.startswith(AUSNAHME_PRAEFIX)


def _pruefe_ausnahme_begruendung(neuer_modus: str, ausnahme_begruendung) -> str:
    """Normalisiert den Parameter: None/'' => '' (normales Verhalten, alle Huerden); sonst nur bei 'scharf' und mit mindestens
    ``AUSNAHME_MIN_ZEICHEN`` Zeichen (nach strip), sonst MietAutobuchungFehler. Rueckgabe: bereinigter Text."""
    if ausnahme_begruendung is None or ausnahme_begruendung == '':
        return ''
    if not isinstance(ausnahme_begruendung, str):
        raise MietAutobuchungFehler('Begründung der Ausnahme zu kurz')
    if neuer_modus != MODUS_SCHARF:
        raise MietAutobuchungFehler('Eine Ausnahme (ausnahme_begruendung) gibt es nur bei der Scharfschaltung (modus „scharf“).')
    text = ausnahme_begruendung.strip()
    if len(text) < AUSNAHME_MIN_ZEICHEN:
        raise MietAutobuchungFehler(f'Begründung der Ausnahme zu kurz (mindestens {AUSNAHME_MIN_ZEICHEN} Zeichen).')
    return text


def _scharf_freigabe(objekt, user, bestaetigung: bool, begruendung: str, ausnahme: str = '') -> tuple:
    """Prueft ALLE Voraussetzungen der Scharfschaltung (unter der Objektsperre) und liefert ``(Protokoll-Zusatz, uebersprungene Huerden-Codes)``;
    sonst Fehler mit allen konkreten Gruenden.

    Mit ``ausnahme`` (bereits geprueft, nicht leer) werden NUR die offenen Huerden aus ``AUSNAHME_HUERDEN`` uebersprungen; alles andere
    (Superuser, Schalter, Modus, Bestaetigung, Begruendung, Quote 100 %, mindestens 1 Vergleich) laeuft unveraendert."""
    if not getattr(user, 'is_superuser', False):
        raise MietAutobuchungVerboten(MSG_NUR_SUPERUSER)
    if not autobuchung_aktiv():
        raise MietAutobuchungKonflikt(MSG_SCHALTER_AUS)
    if objekt.miet_autobuchung_modus != MODUS_PROBELAUF:
        raise MietAutobuchungFehler('Die Scharfschaltung ist nur aus dem Probelauf möglich: zuerst den Probelauf starten und auswerten.')
    if not bestaetigung:
        raise MietAutobuchungFehler('Die Scharfschaltung muss ausdrücklich bestätigt werden (bestaetigung).')
    if not begruendung:
        raise MietAutobuchungFehler('Für die Scharfschaltung ist eine Begründung erforderlich.')
    quote = probelauf_quote(objekt)
    voraussetzungen = scharf_voraussetzungen(objekt, user, quote)
    offen = [v for v in voraussetzungen if not v['ok']]
    uebersprungen = []                                         # ohne offene Huerde: normale Freigabe (auch wenn eine Ausnahme beantragt wurde)
    if offen and ausnahme:
        hindernisse = ausnahme_hindernisse(voraussetzungen, quote)
        if hindernisse:
            raise MietAutobuchungFehler('Ausnahme nicht möglich: ' + ' | '.join(hindernisse))
        uebersprungen = [v['code'] for v in offen]
    elif offen:
        raise MietAutobuchungFehler('Scharfschaltung nicht möglich: ' + ' | '.join(v['text'] for v in offen))
    return (f'[Freigabe scharf: Probelauf seit {quote["tage_im_probelauf"]} Tagen, Quote {quote["quote_prozent"]} % '
            f'({quote["gleich"]}/{quote["bewertet"]}, {quote["monate"]} Monate, Spanne {quote["spanne_tage"]} Tage), Regel v{regel_version()}]'), uebersprungen


def _scharf_protokolltext(begruendung: str, zusatz: str, ausnahme: str, uebersprungen: list) -> str:
    """Begruendungstext des Protokolleintrags der Scharfschaltung. Mit uebersprungenen Huerden:
    ``AUSNAHME (übersprungen: <Codes>): <Ausnahme-Begruendung> | <Begruendung> <Zusatz>``."""
    normal = f'{begruendung} {zusatz}'
    if uebersprungen:
        return f'{AUSNAHME_PRAEFIX} {", ".join(uebersprungen)}): {ausnahme} | {normal}'
    if ausnahme:
        return f'{normal} [Ausnahme beantragt, aber keine Hürde offen: {ausnahme}]'
    return normal


def wechsle_modus(objekt, neuer_modus: str, user, *, bestaetigung: bool = False, begruendung: str = '', ausnahme_begruendung=None):
    """Aendert den Auto-Buchungs-Modus eines Objekts (aus / probelauf / scharf) und protokolliert die Aenderung unveraenderlich.

    * Wechsel nach 'probelauf' nur bei eingeschaltetem globalem Schalter (sonst MietAutobuchungKonflikt = 409); aus -> probelauf
      verlangt ``bestaetigung=True`` und eine Begruendung und setzt ``miet_autobuchung_seit`` = jetzt (kein Rueckstau).
    * Wechsel nach 'scharf' (nur aus 'probelauf'): ``bestaetigung`` + ``begruendung`` Pflicht und ALLE Voraussetzungen von
      ``scharf_voraussetzungen`` (Superuser, Schalter, Probelauf-Dauer/-Zyklus, Mindestzahl Vergleiche, Quote 100 %).
      ``miet_autobuchung_seit`` wird auf den Zeitpunkt des Protokolleintrags gesetzt (kein Rueckstau; der Lauf prueft genau diese Kopplung).
      Der Protokolltext haelt die Freigabe-Kennzahlen fest. Nicht-Superuser => MietAutobuchungVerboten (403).
    * ``ausnahme_begruendung`` (4f-9d, nur 'scharf', mindestens 10 Zeichen): ein Superuser darf NUR die Huerden Probelauf-Dauer, Mindestzahl
      Vergleiche und Monate/Spanne ueberspringen (Protokoll-Praefix ``AUSNAHME (übersprungen: ...)``). Quote 100 % (auch ``nicht_gebucht``
      abweichend), mindestens 1 Vergleich und alle uebrigen Pruefungen bleiben hart.
    * Zurueck auf 'probelauf'/'aus' ist jederzeit ohne Bestaetigung moeglich (``seit`` bleibt); der Lauf liest den Modus je Umsatz unter
      der Objektsperre neu.
    * Nur ZH/SEV. Gleicher Modus -> Fehler. Rueckgabe: das aktualisierte Objekt.
    """
    from apps.buchhaltung.models import MietAutobuchungEinstellungsprotokoll
    from apps.objekte.models import Objekt

    if neuer_modus not in (MODUS_AUS, MODUS_PROBELAUF, MODUS_SCHARF):
        raise MietAutobuchungFehler('Ungültiger Modus (erlaubt: aus, probelauf, scharf).')
    if user is None:
        raise MietAutobuchungFehler('Für den Moduswechsel ist ein Benutzer erforderlich.')
    if neuer_modus == MODUS_SCHARF:
        if not getattr(user, 'is_superuser', False):
            raise MietAutobuchungVerboten(MSG_NUR_SUPERUSER)
    ausnahme = _pruefe_ausnahme_begruendung(neuer_modus, ausnahme_begruendung)
    if neuer_modus == MODUS_SCHARF:
        abgleich_aktualisieren(objekt)        # vor der Objektsperre: der Abgleich schreibt Entscheid-Zeilen, die Pruefung unten nur liest
    begruendung = (begruendung or '').strip()
    with transaction.atomic():
        gesperrt = Objekt.objects.select_for_update(no_key=True).get(pk=objekt.pk)
        if gesperrt.objekt_typ not in MIETOBJEKT_TYPEN:
            raise MietAutobuchungFehler('Die Auto-Buchung Mieter gibt es nur für Zinshaus-/SEV-Objekte.')
        alt = gesperrt.miet_autobuchung_modus
        if alt == neuer_modus:
            raise MietAutobuchungFehler(f'Der Modus ist bereits „{alt}“.')
        felder = {'miet_autobuchung_modus': neuer_modus}
        seit_neu = False
        if neuer_modus == MODUS_PROBELAUF:
            if not autobuchung_aktiv():
                raise MietAutobuchungKonflikt(MSG_SCHALTER_AUS)
            if alt == MODUS_AUS:
                if not bestaetigung:
                    raise MietAutobuchungFehler('Das Einschalten muss ausdrücklich bestätigt werden (bestaetigung).')
                if not begruendung:
                    raise MietAutobuchungFehler('Für das Einschalten ist eine Begründung erforderlich.')
                seit_neu = True
        elif neuer_modus == MODUS_SCHARF:
            zusatz, uebersprungen = _scharf_freigabe(gesperrt, user, bestaetigung, begruendung, ausnahme)
            begruendung = _scharf_protokolltext(begruendung, zusatz, ausnahme, uebersprungen)
            seit_neu = True
        protokoll = MietAutobuchungEinstellungsprotokoll.objects.create(
            objekt=gesperrt, modus_alt=alt, modus_neu=neuer_modus, geaendert_von=user, begruendung=begruendung,
        )
        if seit_neu:
            felder['miet_autobuchung_seit'] = protokoll.geaendert_am       # exakt der Protokollzeitpunkt (Netz ``_scharf_protokolliert``)
        Objekt.objects.filter(pk=gesperrt.pk).update(**felder)
    objekt.refresh_from_db()
    return objekt


def status_des_objekts(objekt, user=None) -> dict:
    """Status der Auto-Buchung eines Objekts: Modus, globale Schalter, Limits, Probelauf-Quote, Voraussetzungen der Scharfschaltung,
    Zaehler 'ungeprueft', letzter Lauf, letzte Aenderungen."""
    from apps.buchhaltung.models import MietAutobuchungEinstellungsprotokoll, MietAutobuchungLauf

    grenzen = limits()
    letzter = MietAutobuchungLauf.objects.filter(objekt=objekt).first()
    protokoll = MietAutobuchungEinstellungsprotokoll.objects.filter(objekt=objekt).select_related('geaendert_von')[:20]
    quote = probelauf_quote(objekt)                                   # nur EINMAL je Anfrage
    voraussetzungen = scharf_voraussetzungen(objekt, user, quote) if objekt.objekt_typ in MIETOBJEKT_TYPEN else []
    ausnahme_moeglich = (
        bool(voraussetzungen) and bool(getattr(user, 'is_superuser', False)) and autobuchung_aktiv()
        and not ausnahme_hindernisse(voraussetzungen, quote)
    )
    return {
        'objekt_id': str(objekt.pk), 'objekt_typ': objekt.objekt_typ, 'modus': objekt.miet_autobuchung_modus,
        'seit': objekt.miet_autobuchung_seit.isoformat() if objekt.miet_autobuchung_seit else None,
        'global_aktiv': autobuchung_aktiv(), 'ust_aktiv': ust_aktiv(),
        'scharf_verfuegbar': bool(voraussetzungen) and all(v['ok'] for v in voraussetzungen), 'scharf_voraussetzungen': voraussetzungen,
        'scharf_mit_ausnahme_moeglich': ausnahme_moeglich,
        'ungeprueft': ungeprueft_zaehler(objekt)['gesamt'],
        'moeglich': objekt.objekt_typ in MIETOBJEKT_TYPEN, 'regel_version': regel_version(),
        'limits': {k: str(v) for k, v in grenzen.items()},
        'probelauf_quote': quote,
        'letzter_lauf': None if letzter is None else {
            'id': str(letzter.pk), 'gestartet_am': letzter.gestartet_am.isoformat(), 'ausloeser': letzter.ausloeser,
            'modus': letzter.modus, 'anzahl_geprueft': letzter.anzahl_geprueft, 'anzahl_wuerde_buchen': letzter.anzahl_wuerde_buchen,
            'anzahl_abgelehnt': letzter.anzahl_abgelehnt, 'anzahl_fehler': letzter.anzahl_fehler, 'abgebrochen': letzter.abgebrochen,
        },
        'protokoll': [
            {'modus_alt': p.modus_alt, 'modus_neu': p.modus_neu, 'geaendert_am': p.geaendert_am.isoformat(),
             'geaendert_von': p.geaendert_von.get_username(), 'begruendung': p.begruendung,
             'ausnahme': ist_ausnahme_eintrag(p)}
            for p in protokoll
        ],
    }


# ---------------------------------------------------------------------------
# Ausloesung nach dem Import
# ---------------------------------------------------------------------------

def _sende_task(objekt_ids: list) -> None:
    """Stoesst die Celery-Task an; ein nicht erreichbarer Broker darf den Import nie beeintraechtigen."""
    try:
        from apps.buchhaltung.tasks import task_miet_autobuchung

        task_miet_autobuchung.delay(objekt_ids, 'import')
    except Exception:
        logger.exception('Auto-Buchung Mieter: Task konnte nicht angestossen werden (Nachzuegler holt es nach)')


def loese_lauf_nach_import_aus(objekt_ids) -> bool:
    """Hook am Ende eines camt.053-Imports (Scan und Upload): plant per ``transaction.on_commit`` die Task.

    Nur bei eingeschaltetem globalem Schalter UND mindestens einem Objekt mit Modus ungleich 'aus' (ZH/SEV); sonst weder Task noch
    Abfrage (Schalter aus: nicht einmal eine Datenbankabfrage). Rueckgabe: True, wenn eine Task eingeplant wurde.
    """
    from apps.objekte.models import Objekt

    if not autobuchung_aktiv():
        return False
    ids = sorted({str(i) for i in (objekt_ids or ()) if i})
    if not ids:
        return False
    aktive = [str(pk) for pk in Objekt.objects.filter(
        pk__in=ids, miet_autobuchung_modus__in=list(AKTIVE_MODI), objekt_typ__in=list(MIETOBJEKT_TYPEN),
    ).values_list('pk', flat=True)]
    if not aktive:
        return False
    transaction.on_commit(lambda: _sende_task(aktive))
    return True
