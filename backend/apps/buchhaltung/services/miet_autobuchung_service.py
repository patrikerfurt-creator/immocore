"""
Auto-Buchung Mieterzahlungen ZH/SEV (Stufe 4f-9a) - Backend-Kern OHNE Buchung (nur Probelauf).

Eine eindeutig erkannte Mieter-Ueberweisung (Pipeline-Stufe 1m, Status 'vorschlag') wird nach einem Kontoauszug-Import gegen ein
strenges Regelwerk geprueft. In 4f-9a wird dabei NIE gebucht: der Probelauf schreibt ausschliesslich ``MietAutobuchungEntscheid`` und
``MietAutobuchungLauf`` (keine Buchung, keine ``MietZahlung``, keine Aenderung am Kontoumsatz). Der Modus ``scharf`` ist nicht
freigeschaltet (Moduswechsel wird abgelehnt; ein trotzdem gesetzter Modus erzeugt nur einen abgelehnten Entscheid
``scharf_nicht_gebaut``).

Die bestehende Erkennungs-Pipeline (``fuehre_erkennung_aus``) und ``Objekt.auto_verbuchen_aktiv`` bleiben unberuehrt: dieses Modul
liest ``auto_verbuchen_aktiv`` nicht, nutzt weder ``BankMatchRegel`` noch ``verbuche()`` und lernt nichts.

Aufbau (eine Funktion = eine Aufgabe):

* ``pruefe``                 REINE Kriterienfunktion (kein Schreiben): ``Ergebnis`` mit Grundcodes, Signalen und Tilgungsplan.
* ``kandidaten``             Kontoumsaetze eines Objekts, die ein Lauf pruefen soll (kein Rueckstau, Altersgrenze, nicht gesperrt).
* ``fuehre_lauf_aus``        Lauf je Objekt (Modus/Schalter/Typ, je Umsatz eigene Transaktion mit Sperren, Entscheid, Protokoll).
* ``abgleich_aktualisieren`` / ``probelauf_quote``  Probelauf-Entscheid gegen spaeter manuell gebuchte Zahlung (Kriterium fuer 4f-9b).
* ``wechsle_modus``          Moduswechsel (aus <-> probelauf) mit unveraenderlichem Einstellungsprotokoll; ``scharf`` kommt in 4f-9b.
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
 + Rahmen:         nicht_mietobjekt, anderes_objekt, kein_eingang, plan_fehler, scharf_nicht_gebaut

Hook-Punkte fuer 4f-9b: ``_bearbeite_umsatz_gesperrt`` (nach ``pruefe`` unter den Sperren Objekt -> Personenkonto -> Kontoumsatz: hier
folgt ``erfasse_miet_zahlung`` im selben Savepoint samt Nachkontrolle), ``_schreibe_entscheid`` (Ergebnis 'gebucht' + ``miet_zahlung``),
Storno-Sperre (``gesperrt=True``) im Service ``miet_zahlung_service`` (alle Storno-Wege), ``wechsle_modus`` (scharf: Superuser,
voller Mietzyklus, Abgleich-Quote).
"""
from __future__ import annotations

import logging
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
MAX_FEHLER_JE_LAUF = 3                    # Schutzschalter: mehr als 3 Fehler je Objekt und Lauf brechen den Objekt-Lauf ab
FORDERUNGSFALL_ENDSTATI = ('erfolgreich', 'uneinbringlich', 'abschreibung')
_SIGNALE_IBAN = (erk.SIGNAL_IBAN, erk.SIGNAL_IBAN_MANDAT)
_SIGNALE_BETRAG = (erk.SIGNAL_BETRAG_EINZEL, erk.SIGNAL_BETRAG_SUMME)
_SIGNALE_REFERENZ = (erk.SIGNAL_OPOS, erk.SIGNAL_VERTRAGSNUMMER)
_NULL = Decimal('0.00')

MSG_SCHALTER_AUS = (
    'Die Auto-Buchung Mieter ist auf diesem System nicht freigeschaltet (Einstellung MIET_AUTOBUCHUNG_AKTIV ist aus).'
)
MSG_SCHARF_NICHT_GEBAUT = (
    'Der Modus „scharf“ ist noch nicht verfügbar: automatisches Buchen kommt erst in Stufe 4f-9b. '
    'Zulässig sind „aus“ und „probelauf“ (der Probelauf bucht nichts).'
)

GRUND_TEXTE = {
    'kaution': 'Kaution (Stichwort, Kautionserkennung oder Betrag = offene Kaution/Rate)',
    'mehrdeutig': 'Mehrdeutige Zuordnung (mehrere Verträge)',
    'mehrere_alternativen': 'Mehr als ein Kandidat (Alternativen vorhanden)',
    'ls_einzel': 'Einzelgutschrift einer bereits verbuchten Lastschrift',
    'guthaben': 'Es würde Guthaben entstehen (Überzahlung oder keine passende Sollstellung)',
    'teilzahlung': 'Teilzahlung: eine Sollstellung würde nicht voll ausgeglichen',
    'nicht_miete_typ': 'Die Tilgung berührt eine Forderung, die keine Miete ist (Saldovortrag, Mahngebühr, Zinsen, Rücklastschriftgebühr)',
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
    'scharf_nicht_gebaut': 'Der Modus „scharf“ ist in dieser Version noch nicht verfügbar (nichts gebucht)',
}


class MietAutobuchungFehler(ValidationError):
    """Fachlicher Fehler (REST 400), deutsche Meldung."""


class MietAutobuchungKonflikt(MietAutobuchungFehler):
    """Zustandskonflikt (REST 409): Schalter aus."""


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
    """(Anzahl, Summe) der heute bewerteten 'wuerde_buchen'/'gebucht'-Entscheide des Objekts, ohne den Umsatz selbst."""
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    qs = MietAutobuchungEntscheid.objects.filter(
        objekt=objekt, ergebnis__in=['wuerde_buchen', 'gebucht'], zuletzt_geprueft_am__date=timezone.localdate(_jetzt()),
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
    if _ermittle_bank_sachkonto(ku) is None:
        codes.append('konto_fehlt')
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
        .order_by('buchungsdatum', 'importiert_am', 'pk')
    )


# ---------------------------------------------------------------------------
# Lauf
# ---------------------------------------------------------------------------

ERG_UEBERSPRUNGEN = 'uebersprungen'
ERG_OBJEKT_GESPERRT = 'objekt_gesperrt'
ERG_MODUS_GEAENDERT = 'modus_geaendert'
ERG_FEHLER = 'fehler'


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


def _schreibe_entscheid(ku, objekt, modus: str, ergebnis: Ergebnis, lauf):
    """Legt den Entscheid an oder aktualisiert ihn (OneToOne ``kontoumsatz``): keine neue Zeile bei Neupruefung."""
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    werte = dict(
        objekt=objekt, personenkonto_id=ergebnis.personenkonto_id, lauf=lauf, modus=modus, ergebnis=ergebnis.ergebnis,
        gruende=list(ergebnis.gruende), signale=list(ergebnis.signale), plan=ergebnis.plan, regel_version=regel_version(),
        zuletzt_geprueft_am=_jetzt(),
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
    """Prueft einen Umsatz unter den Sperren Objekt (no_key) -> Personenkonto -> Kontoumsatz (nichts wartet: skip_locked).

    Modus, Status und Entscheid werden erst UNTER der Sperre geprueft. Der Probelauf schreibt nur den Entscheid. Rueckgabe:
    Ergebniscode ('wuerde_buchen' | 'abgelehnt' | ERG_*).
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

    modus = objekt.miet_autobuchung_modus
    if modus == MODUS_SCHARF:
        # 4f-9a: nichts buchen. 4f-9b ersetzt diesen Zweig durch den Buchungsweg (erfasse_miet_zahlung + Nachkontrolle).
        ergebnis = _abgelehnt(['scharf_nicht_gebaut'])
    else:
        ergebnis = pruefe(ku, objekt)
    _schreibe_entscheid(ku, objekt, modus, ergebnis, lauf)
    return ergebnis.ergebnis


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
        _schreibe_entscheid(ku, objekt, modus, Ergebnis('fehler', [f'fehler:{type(exc).__name__}']), lauf)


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
        if code != ERG_UEBERSPRUNGEN:
            _zaehle(lauf, code)
        if lauf.anzahl_fehler > MAX_FEHLER_JE_LAUF:
            lauf.abgebrochen = True
            lauf.abbruch_grund = 'schutzschalter_fehler'
            status = 'abgebrochen'
            break
    antwort = {
        'objekt_id': str(objekt.pk), 'status': status, 'kandidaten': len(ku_ids),
        'geprueft': lauf.anzahl_geprueft if lauf else 0, 'wuerde_buchen': lauf.anzahl_wuerde_buchen if lauf else 0,
        'abgelehnt': lauf.anzahl_abgelehnt if lauf else 0, 'fehler': lauf.anzahl_fehler if lauf else 0,
        'lauf_id': str(lauf.pk) if lauf is not None and lauf.anzahl_geprueft else None,
    }
    _schliesse_lauf(lauf)
    return antwort


def fuehre_lauf_aus(objekt_ids=None, ausloeser: str = 'zeitplan', user=None) -> dict:
    """Fuehrt den Auto-Buchungs-Lauf fuer die Objekte aus (``None`` = alle mit aktivem Modus).

    Bearbeitet nur Objekte mit Modus ungleich 'aus' UND ZH/SEV, und nur bei eingeschaltetem globalem Schalter (sonst sofort leer).
    Je Objekt ein Lauf-Protokoll (nur bei mindestens einem geprueften Umsatz), je Umsatz eine eigene Transaktion. In 4f-9a bucht der
    Lauf NICHTS (Probelauf: nur Entscheide). Danach wird der Abgleich der Probelauf-Entscheide mit manuellen Buchungen aktualisiert.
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
                               'wuerde_buchen': 0, 'abgelehnt': 0, 'fehler': 0, 'lauf_id': None})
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


def probelauf_quote(objekt) -> dict:
    """Probelauf-Quote eines Objekts (Kriterium der Scharfschaltung, 4f-9b): Anteil 'gleich' an den bereits manuell gebuchten Entscheiden."""
    from collections import Counter
    from apps.buchhaltung.models import MietAutobuchungEntscheid

    zaehler = Counter(MietAutobuchungEntscheid.objects.filter(
        objekt=objekt, modus=MODUS_PROBELAUF, ergebnis='wuerde_buchen',
    ).values_list('abgleich', flat=True))
    bewertet = zaehler['gleich'] + zaehler['anderes_konto'] + zaehler['anderer_betrag']
    quote = (Decimal(zaehler['gleich']) * 100 / bewertet).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP) if bewertet else None
    seit = objekt.miet_autobuchung_seit
    return {
        'gesamt_wuerde_buchen': sum(zaehler.values()), 'gleich': zaehler['gleich'], 'anderes_konto': zaehler['anderes_konto'],
        'anderer_betrag': zaehler['anderer_betrag'], 'nicht_gebucht': zaehler['nicht_gebucht'], 'noch_nicht_verglichen': zaehler[''],
        'bewertet': bewertet, 'quote_prozent': None if quote is None else str(quote),
        'seit': seit.isoformat() if seit else None, 'tage_im_probelauf': (_jetzt() - seit).days if seit else None,
    }


# ---------------------------------------------------------------------------
# Moduswechsel und Status
# ---------------------------------------------------------------------------

def pruefe_protokoll_unveraenderlich(protokoll) -> None:
    """Einstellungsprotokoll-Zeilen werden nur angelegt, nie geaendert."""
    if not protokoll._state.adding:
        raise ValidationError('Das Einstellungsprotokoll der Auto-Buchung ist unveränderlich.')


def pruefe_protokoll_nicht_loeschbar() -> None:
    raise ValidationError('Das Einstellungsprotokoll der Auto-Buchung kann nicht gelöscht werden.')


def wechsle_modus(objekt, neuer_modus: str, user, *, bestaetigung: bool = False, begruendung: str = ''):
    """Aendert den Auto-Buchungs-Modus eines Objekts (aus <-> probelauf) und protokolliert die Aenderung unveraenderlich.

    * 'scharf' wird in 4f-9a hart abgelehnt (MietAutobuchungFehler, Meldung „kommt in 4f-9b“).
    * Wechsel nach 'probelauf' nur bei eingeschaltetem globalem Schalter (sonst MietAutobuchungKonflikt = 409); aus -> probelauf
      verlangt ``bestaetigung=True`` und eine Begruendung und setzt ``miet_autobuchung_seit`` = jetzt (kein Rueckstau).
    * Abschalten ('aus') ist jederzeit ohne Bestaetigung moeglich; der Lauf liest den Modus je Umsatz unter der Objektsperre neu.
    * Nur ZH/SEV. Gleicher Modus -> Fehler. Rueckgabe: das aktualisierte Objekt.
    """
    from apps.buchhaltung.models import MietAutobuchungEinstellungsprotokoll
    from apps.objekte.models import Objekt

    if neuer_modus not in (MODUS_AUS, MODUS_PROBELAUF, MODUS_SCHARF):
        raise MietAutobuchungFehler('Ungültiger Modus (erlaubt: aus, probelauf).')
    if neuer_modus == MODUS_SCHARF:
        raise MietAutobuchungFehler(MSG_SCHARF_NICHT_GEBAUT)
    if user is None:
        raise MietAutobuchungFehler('Für den Moduswechsel ist ein Benutzer erforderlich.')
    begruendung = (begruendung or '').strip()
    with transaction.atomic():
        gesperrt = Objekt.objects.select_for_update(no_key=True).get(pk=objekt.pk)
        if gesperrt.objekt_typ not in MIETOBJEKT_TYPEN:
            raise MietAutobuchungFehler('Die Auto-Buchung Mieter gibt es nur für Zinshaus-/SEV-Objekte.')
        alt = gesperrt.miet_autobuchung_modus
        if alt == neuer_modus:
            raise MietAutobuchungFehler(f'Der Modus ist bereits „{alt}“.')
        felder = {'miet_autobuchung_modus': neuer_modus}
        if neuer_modus == MODUS_PROBELAUF:
            if not autobuchung_aktiv():
                raise MietAutobuchungKonflikt(MSG_SCHALTER_AUS)
            if alt == MODUS_AUS:
                if not bestaetigung:
                    raise MietAutobuchungFehler('Das Einschalten muss ausdrücklich bestätigt werden (bestaetigung).')
                if not begruendung:
                    raise MietAutobuchungFehler('Für das Einschalten ist eine Begründung erforderlich.')
                felder['miet_autobuchung_seit'] = _jetzt()
        Objekt.objects.filter(pk=gesperrt.pk).update(**felder)
        MietAutobuchungEinstellungsprotokoll.objects.create(
            objekt=gesperrt, modus_alt=alt, modus_neu=neuer_modus, geaendert_von=user, begruendung=begruendung,
        )
    objekt.refresh_from_db()
    return objekt


def status_des_objekts(objekt) -> dict:
    """Status der Auto-Buchung eines Objekts: Modus, globale Schalter, Limits, Probelauf-Quote, letzter Lauf, letzte Aenderungen."""
    from apps.buchhaltung.models import MietAutobuchungEinstellungsprotokoll, MietAutobuchungLauf

    grenzen = limits()
    letzter = MietAutobuchungLauf.objects.filter(objekt=objekt).first()
    protokoll = MietAutobuchungEinstellungsprotokoll.objects.filter(objekt=objekt).select_related('geaendert_von')[:20]
    return {
        'objekt_id': str(objekt.pk), 'objekt_typ': objekt.objekt_typ, 'modus': objekt.miet_autobuchung_modus,
        'seit': objekt.miet_autobuchung_seit.isoformat() if objekt.miet_autobuchung_seit else None,
        'global_aktiv': autobuchung_aktiv(), 'ust_aktiv': ust_aktiv(), 'scharf_verfuegbar': False,
        'moeglich': objekt.objekt_typ in MIETOBJEKT_TYPEN, 'regel_version': regel_version(),
        'limits': {k: str(v) for k, v in grenzen.items()},
        'probelauf_quote': probelauf_quote(objekt),
        'letzter_lauf': None if letzter is None else {
            'id': str(letzter.pk), 'gestartet_am': letzter.gestartet_am.isoformat(), 'ausloeser': letzter.ausloeser,
            'modus': letzter.modus, 'anzahl_geprueft': letzter.anzahl_geprueft, 'anzahl_wuerde_buchen': letzter.anzahl_wuerde_buchen,
            'anzahl_abgelehnt': letzter.anzahl_abgelehnt, 'anzahl_fehler': letzter.anzahl_fehler, 'abgebrochen': letzter.abgebrochen,
        },
        'protokoll': [
            {'modus_alt': p.modus_alt, 'modus_neu': p.modus_neu, 'geaendert_am': p.geaendert_am.isoformat(),
             'geaendert_von': p.geaendert_von.get_username(), 'begruendung': p.begruendung}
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
