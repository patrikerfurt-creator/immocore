"""
Erkennung von Mieterzahlungen (Stufe 4b) - NUR VORSCHLAG.

Dieses Modul liest ausschliesslich. Es bucht nie: keine MietZahlung, keine Buchung, kein Lernen und keine
BankMatchRegel fuer Mieter (Design Stufe 4b, Spec §7.7/§7.8). Verbucht wird erst, wenn ein Benutzer den
Vorschlag ueber den bestehenden Debitor-Weg bestaetigt (``erfasse_miet_zahlung``).

Aufbau (eine Funktion = eine Aufgabe):

* ``finde_mieter_vorschlag``  Einstieg der Pipeline-Stufe 1m: liefert ``MieterVorschlag`` oder ``None``.
* ``ist_mieter_iban``         Defense in Depth fuer Stufe 2: gehoert die Auftraggeber-IBAN einem Mieter des Objekts?

Signale (je Mieterkonto/Vertrag eines Objekts)
----------------------------------------------
(a) OPOS-Nummer einer MietSollstellung in End-to-End-Id/Verwendungszweck (15 Ziffern, Luhn),
(b) Vertragsnummer ``MV-<objektnr>-<lfd4>`` im Verwendungszweck,
(c) IBAN = Person.ibans des Mieters oder IBAN des aktiven Mieter-Mandats dieses Vertrags,
(d) Betrag = Rest genau einer offenen Sollstellung oder Summe der Reste aller faelligen.
Der Name ist kein Signal. Betrag allein ergibt nie einen Vorschlag.

Konfidenz (nie 1.00): Referenz + (IBAN oder Betrag) 0.95, Referenz 0.90, IBAN + Betrag 0.90, IBAN 0.75,
mehrdeutig 0.50.

Kaution (Stufe 4f-8b): enthaelt der Verwendungszweck den Teilstring „kaution“ (gross/klein egal; trifft auch „Mietkaution“, „Kautionszahlung“,
einheitlich mit ``ausgang_betrifft_mietkaution``) UND fuehrt die IBAN des Mieters oder eine Vertragsnummer ``MV-...`` auf einen Vertrag, FUER
DEN EINE MietKaution EXISTIERT, ist das KEIN Mietvorschlag, sondern ein Kautionsvorschlag (Quelle ``miet_kaution``, Art 'kaution', Konfidenz
hoechstens 0.90): nie vorauswaehlen (``erkannt_personenkonto`` bleibt leer, die Kandidaten stehen nur in den Alternativen des Logs), nie lernen,
nie automatisch buchen — der Benutzer waehlt im E-Banking ausdruecklich die Art „Mietkaution“ (Eingang oder Aufteilung Kaution + Miete); der
Mieterzahlungs-Zweig lehnt Umsaetze dieser Quelle ab. Verweist der Text zusaetzlich per OPOS-Nummer auf eine Sollstellung oder existiert fuer
den Vertrag keine Kaution, bleibt es ein Mietvorschlag; jeder normale Mietvorschlag bei diesem Stichwort bekommt einen deutlichen
Warnhinweis „Verwendungszweck nennt Kaution“. Nur Eingaenge (Ausgaenge werden nicht erkannt).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional

KONFIDENZ_REFERENZ_PLUS = Decimal('0.95')
KONFIDENZ_REFERENZ = Decimal('0.90')
KONFIDENZ_IBAN_BETRAG = Decimal('0.90')
KONFIDENZ_IBAN = Decimal('0.75')
KONFIDENZ_MEHRDEUTIG = Decimal('0.50')
KONFIDENZ_LS_EINZEL = Decimal('0.90')
KONFIDENZ_KAUTION_MAX = Decimal('0.90')

QUELLE_REFERENZ = 'miet_referenz'
QUELLE_IBAN = 'miet_iban'
QUELLE_MEHRDEUTIG = 'miet_mehrdeutig'
QUELLE_LS_EINZEL = 'miet_ls_einzel'
QUELLE_KAUTION = 'miet_kaution'

SIGNAL_OPOS = 'opos_nr'
SIGNAL_VERTRAGSNUMMER = 'vertragsnummer'
SIGNAL_IBAN = 'iban'
SIGNAL_IBAN_MANDAT = 'iban_mandat'
SIGNAL_BETRAG_EINZEL = 'betrag_einzel'
SIGNAL_BETRAG_SUMME = 'betrag_summe_faellig'
SIGNAL_KAUTION_STICHWORT = 'kaution_stichwort'

_MIETOBJEKT_TYPEN = ('ZH', 'SEV')
_OPOS_MUSTER = re.compile(r'(?<!\d)\d{15}(?!\d)')
_VERTRAGSNR_MUSTER = re.compile(r'(?i)\bMV[\s\-_/]*(\d+)[\s\-_/]*(\d{4})\b')
_VERTRAGSNR_NORM = re.compile(r'^MV-(\d+)-(\d{4})$')
_KAUTION_MUSTER = re.compile(r'(?i)kaution')      # Teilstring wie ``miet_kaution_service.ausgang_betrifft_mietkaution`` (Mietkaution, Kautionszahlung)
WARNUNG_KAUTION = (
    'ACHTUNG: Der Verwendungszweck nennt „Kaution“. Prüfen, ob es sich um eine Mietkaution handelt (Art „Mietkaution“ wählen) '
    'und nicht um Miete — eine Kaution gehört nicht auf das Mieterkonto.'
)


# ---------------------------------------------------------------------------
# Ergebnis
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MieterAlternative:
    """Ein Kandidat (Mieterkonto/Vertrag) mit seiner Einzelkonfidenz und den zutreffenden Signalen."""
    personenkonto_id: str
    vertragsnummer: str
    konfidenz: Decimal
    signale: tuple
    mieter: str = ''        # nur Anzeige, kein Signal
    beendet: bool = False

    def als_dict(self) -> dict:
        """JSON-faehig fuer ``BankErkennungsLog.details_json`` (ohne Klarnamen)."""
        return {
            'personenkonto_id': self.personenkonto_id,
            'vertragsnummer': self.vertragsnummer,
            'konfidenz': str(self.konfidenz),
            'signale': list(self.signale),
        }


@dataclass(frozen=True)
class MieterVorschlag:
    """Ergebnis der Mieter-Erkennung. ``art``: 'eindeutig' | 'mehrdeutig' | 'ls_einzel' | 'kaution'.

    Bei 'eindeutig' ist ``personenkonto`` das vorgeschlagene Konto; bei 'mehrdeutig' und 'kaution' das erste (beste)
    Konto der Alternativen (der Aufrufer darf es NICHT vorauswaehlen); bei 'ls_einzel' ``None`` und
    ``gegenkonto`` das Sachkonto 13650 (Einzelgutschrift einer bereits verbuchten Lastschrift).
    """
    art: str
    quelle: str
    konfidenz: Decimal
    begruendung: str
    personenkonto: Optional[object] = None
    gegenkonto: Optional[object] = None
    alternativen: tuple = ()
    signale: tuple = ()

    @property
    def eindeutig(self) -> bool:
        return self.art == 'eindeutig'


@dataclass
class _Kandidat:
    """Arbeitsobjekt je Mieterkonto: Signale und Reste (nur intern)."""
    pk: object
    mv: object
    ref_signale: list = field(default_factory=list)
    iban_signale: list = field(default_factory=list)
    betrag_signale: list = field(default_factory=list)
    rest_gesamt: Decimal = Decimal('0.00')
    rest_faellig: Decimal = Decimal('0.00')

    @property
    def hat_ref(self) -> bool:
        return bool(self.ref_signale)

    @property
    def hat_iban(self) -> bool:
        return bool(self.iban_signale)

    @property
    def hat_betrag(self) -> bool:
        return bool(self.betrag_signale)

    @property
    def signale(self) -> tuple:
        return tuple(self.ref_signale + self.iban_signale + self.betrag_signale)

    @property
    def beendet(self) -> bool:
        return self.mv.status == 'beendet'

    def einzel_konfidenz(self) -> Decimal:
        if self.hat_ref:
            return KONFIDENZ_REFERENZ_PLUS if (self.hat_iban or self.hat_betrag) else KONFIDENZ_REFERENZ
        if self.hat_iban:
            return KONFIDENZ_IBAN_BETRAG if self.hat_betrag else KONFIDENZ_IBAN
        return KONFIDENZ_MEHRDEUTIG


# ---------------------------------------------------------------------------
# Kleine Helfer
# ---------------------------------------------------------------------------

def normalisiere_iban(iban) -> str:
    """Grossgeschrieben, ohne Leerzeichen; leer bei None."""
    return re.sub(r'\s+', '', str(iban or '')).upper()


def maskiere_iban(iban) -> str:
    """Letzte vier Zeichen der normalisierten IBAN mit fuehrendem Auslassungszeichen (Datenschutz)."""
    norm = normalisiere_iban(iban)
    return f'…{norm[-4:]}' if norm else ''


def _texte(ku) -> list:
    return [t for t in ((ku.end_to_end_id or ''), (ku.verwendungszweck or '')) if t.strip()]


def extrahiere_opos_nummern(ku) -> list:
    """15-stellige, Luhn-gueltige Ziffernfolgen aus End-to-End-Id und Verwendungszweck (roh und ohne
    Leerzeichen zwischen Ziffern), eindeutig und in stabiler Reihenfolge."""
    from apps.buchhaltung.services.opos_nr_service import validiere_opos_nr

    gefunden: list = []
    for text in _texte(ku):
        for variante in (text, re.sub(r'(?<=\d)\s+(?=\d)', '', text)):
            for treffer in _OPOS_MUSTER.findall(variante):
                if treffer not in gefunden and validiere_opos_nr(treffer):
                    gefunden.append(treffer)
    return gefunden


def _normalisiere_vertragsnummer(nummer: str) -> str:
    """'MV-0012-0003' und 'MV-12-0003' sind dieselbe Nummer; sonstige Formen bleiben unveraendert (upper)."""
    nummer = (nummer or '').strip().upper()
    m = _VERTRAGSNR_NORM.match(nummer)
    return f'MV-{int(m.group(1))}-{m.group(2)}' if m else nummer


def extrahiere_vertragsnummern(ku) -> list:
    """Vertragsnummern im ROHEN Verwendungszweck, zusammengesetzt als ``MV-<int>-<4 Ziffern>``.

    Bewusst nicht ueber ``normalisiere_verwendungszweck`` (das entfernt 4+-stellige Zahlen).
    """
    gefunden: list = []
    for m in _VERTRAGSNR_MUSTER.finditer(ku.verwendungszweck or ''):
        nummer = f'MV-{int(m.group(1))}-{m.group(2)}'
        if nummer not in gefunden:
            gefunden.append(nummer)
    return gefunden


def _person_ibans(person) -> set:
    return {i for i in (normalisiere_iban(x) for x in (person.ibans or [])) if i}


def _mandats_ibans(mietvertrag_ids) -> dict:
    """{mietvertrag_id: {iban}} der aktiven Mieter-Mandate."""
    from apps.personen.models import SEPAMandat

    je_mv: dict = {}
    for mv_id, iban in SEPAMandat.objects.filter(
        mietvertrag_id__in=list(mietvertrag_ids), aktiv=True,
    ).values_list('mietvertrag_id', 'iban'):
        norm = normalisiere_iban(iban)
        if norm:
            je_mv.setdefault(mv_id, set()).add(norm)
    return je_mv


def _mieterkonten(objekt_id, nur_aktiv: bool):
    from apps.konten.models import Personenkonto

    qs = Personenkonto.objects.filter(
        objekt_id=objekt_id, debitor_typ=Personenkonto.DEBITOR_MIETER, mietvertrag__isnull=False,
    ).select_related('mietvertrag__mieter', 'mietvertrag__einheit')
    if nur_aktiv:
        qs = qs.filter(status='aktiv')
    return list(qs.order_by('mietvertrag__vertragsnummer', 'id'))


# ---------------------------------------------------------------------------
# Defense in Depth fuer Stufe 2
# ---------------------------------------------------------------------------

def ist_mieter_iban(ku) -> bool:
    """True, wenn die Auftraggeber-IBAN des Umsatzes einem Mieter des Objekts gehoert.

    Sachliche Grenze: nur Mieterkonten des Umsatz-Objekts (in WEG-Objekten gibt es keine -> False),
    unabhaengig von Konto-/Vertragsstatus (bewusst weit: eine gelernte Regel darf nie eine Mieterzahlung
    automatisch buchen). Treffer: ``Person.ibans`` des Mieters oder IBAN eines aktiven Mieter-Mandats.
    """
    iban = normalisiere_iban(ku.auftraggeber_iban)
    if not iban or not ku.objekt_id:
        return False
    konten = _mieterkonten(ku.objekt_id, nur_aktiv=False)
    if not konten:
        return False
    mandate = _mandats_ibans(k.mietvertrag_id for k in konten)
    return any(
        iban in _person_ibans(k.mietvertrag.mieter) or iban in mandate.get(k.mietvertrag_id, set())
        for k in konten
    )


def mietvertrag_ids_zur_iban(ku) -> set:
    """IDs der Mietvertraege des Umsatz-Objekts, deren Mieter die Auftraggeber-IBAN gehoert (Person.ibans oder aktives Mandat).

    Gleiche Trefferlogik wie ``ist_mieter_iban``, liefert aber die Vertraege (Stufe 4f-8a: Kautionsrueckzahlung nie ueber eine
    gelernte Regel). Leer, wenn keine IBAN/kein Objekt/keine Mieterkonten (WEG).
    """
    iban = normalisiere_iban(ku.auftraggeber_iban)
    if not iban or not ku.objekt_id:
        return set()
    konten = _mieterkonten(ku.objekt_id, nur_aktiv=False)
    if not konten:
        return set()
    mandate = _mandats_ibans(k.mietvertrag_id for k in konten)
    return {
        k.mietvertrag_id for k in konten
        if iban in _person_ibans(k.mietvertrag.mieter) or iban in mandate.get(k.mietvertrag_id, set())
    }


# ---------------------------------------------------------------------------
# Signale
# ---------------------------------------------------------------------------

def _offene_reste(personenkonto_ids, stichtag: date) -> dict:
    """{personenkonto_id: (restliste_alle, summe_faellig)} nicht stornierter Miet-Sollstellungen mit Rest > 0."""
    from apps.buchhaltung.models import MietSollstellung

    je_pk: dict = {}
    for pk_id, summe, ist, faellig in MietSollstellung.objects.filter(
        personenkonto_id__in=list(personenkonto_ids), storniert_am__isnull=True,
    ).values_list('personenkonto_id', 'summe_brutto', 'ist_betrag', 'faellig_am'):
        rest = summe - ist
        if rest <= 0:
            continue
        eintrag = je_pk.setdefault(pk_id, ([], Decimal('0.00')))
        eintrag[0].append(rest)
        if faellig <= stichtag:
            je_pk[pk_id] = (eintrag[0], eintrag[1] + rest)
    return je_pk


def _setze_reste(kandidaten: list, betrag: Decimal, stichtag: date) -> None:
    """Reste je Kandidat und Betragssignal (d): Rest EINER Sollstellung oder Summe der faelligen Reste."""
    reste = _offene_reste((k.pk.id for k in kandidaten), stichtag)
    for k in kandidaten:
        liste, faellig = reste.get(k.pk.id, ([], Decimal('0.00')))
        k.rest_gesamt = sum(liste, Decimal('0.00'))
        k.rest_faellig = faellig
        if betrag in liste:
            k.betrag_signale.append(SIGNAL_BETRAG_EINZEL)
        elif faellig > 0 and faellig == betrag:
            k.betrag_signale.append(SIGNAL_BETRAG_SUMME)


def _setze_referenzen(kandidaten: list, opos_treffer_je_pk: dict, vertragsnummern: list) -> None:
    """Signale (a)/(b) - unabhaengig vom Vertragsstatus."""
    gewuenscht = {_normalisiere_vertragsnummer(n) for n in vertragsnummern}
    for k in kandidaten:
        if opos_treffer_je_pk.get(k.pk.id):
            k.ref_signale.append(SIGNAL_OPOS)
        if gewuenscht and _normalisiere_vertragsnummer(k.mv.vertragsnummer) in gewuenscht:
            k.ref_signale.append(SIGNAL_VERTRAGSNUMMER)


def _setze_iban(kandidaten: list, iban: str) -> None:
    """Signal (c): nur Vertraege aktiv/gekuendigt oder beendet mit offenem Rest (E1)."""
    if not iban:
        return
    mandate = _mandats_ibans(k.mv.id for k in kandidaten)
    for k in kandidaten:
        if k.beendet and k.rest_gesamt <= 0:
            continue
        if iban in _person_ibans(k.mv.mieter):
            k.iban_signale.append(SIGNAL_IBAN)
        if iban in mandate.get(k.mv.id, set()):
            k.iban_signale.append(SIGNAL_IBAN_MANDAT)


# ---------------------------------------------------------------------------
# Entscheidung
# ---------------------------------------------------------------------------

def _alternative(k: _Kandidat) -> MieterAlternative:
    return MieterAlternative(
        personenkonto_id=str(k.pk.id), vertragsnummer=k.mv.vertragsnummer,
        konfidenz=k.einzel_konfidenz(), signale=k.signale,
        mieter=k.mv.mieter.name or '', beendet=k.beendet,
    )


def _signal_text(k: _Kandidat) -> str:
    teile = []
    if SIGNAL_OPOS in k.ref_signale:
        teile.append('OPOS-Nr im Verwendungszweck/End-to-End-Id')
    if SIGNAL_VERTRAGSNUMMER in k.ref_signale:
        teile.append('Vertragsnummer im Verwendungszweck')
    if k.hat_iban:
        teile.append('IBAN des Mieters/Mandats')
    if SIGNAL_BETRAG_EINZEL in k.betrag_signale:
        teile.append('Betrag = offene Sollstellung')
    if SIGNAL_BETRAG_SUMME in k.betrag_signale:
        teile.append('Betrag = Summe der fälligen Sollstellungen')
    return ', '.join(teile)


def _bezeichnung(k: _Kandidat) -> str:
    name = k.mv.mieter.name or ''
    text = f'{k.mv.vertragsnummer} ({name})' if name else k.mv.vertragsnummer
    if k.beendet:
        text += ' - Vertrag beendet, Rest offen' if k.rest_gesamt > 0 else ' - Vertrag beendet'
    return text


def _geordnet(kandidaten: list) -> list:
    """Referenz zuerst, dann Betragsbestaetigung, dann Rest; innerhalb stabil nach Vertragsnummer."""
    return sorted(kandidaten, key=lambda k: (not k.hat_ref, not k.hat_betrag, k.mv.vertragsnummer, str(k.pk.id)))


def _mehrdeutig(kandidaten: list, grund: str) -> MieterVorschlag:
    geordnet = _geordnet(kandidaten)
    alternativen = tuple(_alternative(k) for k in geordnet)
    signale = tuple(dict.fromkeys(s for k in geordnet for s in k.signale))
    aufzaehlung = '; '.join(f'{_bezeichnung(k)} [{_signal_text(k)}]' for k in geordnet)
    return MieterVorschlag(
        art='mehrdeutig', quelle=QUELLE_MEHRDEUTIG, konfidenz=KONFIDENZ_MEHRDEUTIG,
        begruendung=f'Mehrdeutige Mieterzuordnung: {grund}. Kandidaten: {aufzaehlung}. Bitte Vertrag manuell wählen.',
        personenkonto=geordnet[0].pk, alternativen=alternativen, signale=signale,
    )


def _eindeutig(k: _Kandidat, andere: list) -> MieterVorschlag:
    konfidenz = k.einzel_konfidenz()
    quelle = QUELLE_REFERENZ if k.hat_ref else QUELLE_IBAN
    alternativen = (_alternative(k),) + tuple(_alternative(a) for a in _geordnet(andere))
    return MieterVorschlag(
        art='eindeutig', quelle=quelle, konfidenz=konfidenz,
        begruendung=f'Mieterkonto {k.pk.kontonummer}, Vertrag {_bezeichnung(k)}: {_signal_text(k)}. '
                    'Nur Vorschlag - verbucht wird erst mit Bestätigen.',
        personenkonto=k.pk, alternativen=alternativen, signale=k.signale,
    )


def _entscheide_referenz(ref: list, iban: list) -> MieterVorschlag:
    if len(ref) > 1:
        return _mehrdeutig(
            ref + [k for k in iban if k not in ref], 'Referenzen im Verwendungszweck führen auf mehrere Verträge',
        )
    r = ref[0]
    fremde_iban = [k for k in iban if k is not r]
    if fremde_iban and r not in iban:
        return _mehrdeutig([r] + fremde_iban, 'Referenz und IBAN führen auf verschiedene Verträge')
    return _eindeutig(r, [])


def _entscheide_iban(iban: list) -> MieterVorschlag:
    if len(iban) == 1:
        return _eindeutig(iban[0], [])
    bestaetigt = [k for k in iban if k.hat_betrag]
    if len(bestaetigt) == 1:
        return _eindeutig(bestaetigt[0], [k for k in iban if k is not bestaetigt[0]])
    return _mehrdeutig(iban, 'IBAN gehört zu mehreren Verträgen und der Betrag bestätigt keinen eindeutig')


def _aufteilung_hinweis(vorschlag: MieterVorschlag, iban: list, betrag: Decimal) -> MieterVorschlag:
    """Betrag passt nur zur Summe mehrerer Vertraege: Hinweis 'Aufteilung nötig' an die Begruendung."""
    summe = sum((k.rest_faellig for k in iban), Decimal('0.00'))
    if vorschlag.art != 'mehrdeutig' or len(iban) < 2 or summe != betrag:
        return vorschlag
    return MieterVorschlag(
        art=vorschlag.art, quelle=vorschlag.quelle, konfidenz=vorschlag.konfidenz,
        begruendung=vorschlag.begruendung + ' Der Betrag entspricht der Summe der fälligen Reste mehrerer '
                                            'Verträge: Aufteilung nötig.',
        personenkonto=vorschlag.personenkonto, gegenkonto=vorschlag.gegenkonto,
        alternativen=vorschlag.alternativen, signale=vorschlag.signale,
    )


# ---------------------------------------------------------------------------
# Kaution (Stufe 4f-8b): Stichwort + IBAN/Vertragsnummer -> Kautionsvorschlag, sonst Warnhinweis am Mietvorschlag
# ---------------------------------------------------------------------------

def nennt_kaution(ku) -> bool:
    """True, wenn der Verwendungszweck den Teilstring „kaution“ enthaelt (nicht die End-to-End-Id)."""
    return bool(_KAUTION_MUSTER.search(ku.verwendungszweck or ''))


def _mit_warnung(vorschlag: MieterVorschlag) -> MieterVorschlag:
    """Dieselbe Entscheidung mit vorangestelltem Warnhinweis (Stichwort „Kaution“ am normalen Mietvorschlag)."""
    return MieterVorschlag(
        art=vorschlag.art, quelle=vorschlag.quelle, konfidenz=vorschlag.konfidenz,
        begruendung=f'{WARNUNG_KAUTION} {vorschlag.begruendung}', personenkonto=vorschlag.personenkonto,
        gegenkonto=vorschlag.gegenkonto, alternativen=vorschlag.alternativen, signale=vorschlag.signale,
    )


def _kaution_vorschlag(kandidaten: list) -> MieterVorschlag:
    """Kautionsvorschlag: nie vorauswaehlen, Konfidenz hoechstens 0.90 (mehrere Kandidaten: 0.50)."""
    geordnet = _geordnet(kandidaten)
    einzeln = len(geordnet) == 1
    konfidenz = min(geordnet[0].einzel_konfidenz(), KONFIDENZ_KAUTION_MAX) if einzeln else KONFIDENZ_MEHRDEUTIG
    aufzaehlung = '; '.join(f'{_bezeichnung(k)} [{_signal_text(k)}]' for k in geordnet)
    return MieterVorschlag(
        art='kaution', quelle=QUELLE_KAUTION, konfidenz=konfidenz,
        begruendung=(
            f'Der Verwendungszweck nennt „Kaution“ und führt auf {"einen Vertrag" if einzeln else "mehrere Verträge"}: {aufzaehlung}. '
            'Kein Mietvorschlag: bitte als Mietkaution buchen (Eingang bzw. Aufteilung Kaution + Miete) oder den Mieter manuell wählen. '
            'Nur Vorschlag - wird nie automatisch gebucht und nie gelernt.'
        ),
        personenkonto=geordnet[0].pk, alternativen=tuple(_alternative(k) for k in geordnet),
        signale=tuple(dict.fromkeys([SIGNAL_KAUTION_STICHWORT] + [s for k in geordnet for s in k.signale])),
    )


def _entscheide_kaution(vorschlag: Optional[MieterVorschlag], kandidaten: list) -> Optional[MieterVorschlag]:
    """Entscheidung bei Stichwort „Kaution“: OPOS-Referenz bleibt Miete (mit Warnhinweis); sonst fuehrt IBAN/Vertragsnummer zum
    Kautionsvorschlag; ohne Treffer bleibt ein vorhandener Mietvorschlag mit Warnhinweis bestehen."""
    from apps.buchhaltung.models import MietKaution

    mit_opos = any(SIGNAL_OPOS in k.ref_signale for k in kandidaten)
    mit_kaution = set(MietKaution.objects.filter(mietvertrag_id__in=[k.mv.pk for k in kandidaten]).values_list('mietvertrag_id', flat=True))
    k_treffer = [
        k for k in kandidaten if (k.hat_iban or SIGNAL_VERTRAGSNUMMER in k.ref_signale) and k.mv.pk in mit_kaution
    ]
    if not mit_opos and k_treffer:
        return _kaution_vorschlag(k_treffer)
    return _mit_warnung(vorschlag) if vorschlag is not None else None


# ---------------------------------------------------------------------------
# Riegel und Einstieg
# ---------------------------------------------------------------------------

def _hausgeld_opos_getroffen(objekt_id, opos_nrs: list) -> bool:
    from apps.buchhaltung.models import HausgeldSollstellung

    return bool(opos_nrs) and HausgeldSollstellung.objects.filter(
        opos_nr__in=opos_nrs, objekt_id=objekt_id, storniert_am__isnull=True,
    ).exists()


def _ls_einzel_vorschlag(ku, soll_hits: list) -> Optional[MieterVorschlag]:
    """Riegel miet_ls_einzel: Referenz ist die OPOS-Nr einer Sollstellung, die schon per Lastschrift-
    Lauf verbucht ist (Aktive Zuordnung einer aktiven Zahlung mit quelle 'lastschrift') -> Einzelgutschrift
    gehoert gegen 13650, nicht auf das Mieterkonto (sonst doppelte Tilgung)."""
    from apps.buchhaltung.models import MietZahlungZuordnung
    from apps.buchhaltung.services.ebanking_erkennungs_service import _ermittle_konto

    if not soll_hits:
        return None
    bereits = MietZahlungZuordnung.objects.filter(
        sollstellung_id__in=[ss.id for ss in soll_hits], storniert_am__isnull=True,
        zahlung__quelle='lastschrift', zahlung__status='aktiv',
    ).select_related('sollstellung').first()
    if bereits is None:
        return None
    konto_13650 = _ermittle_konto(ku.objekt, '13650', ku.buchungsdatum)
    return MieterVorschlag(
        art='ls_einzel', quelle=QUELLE_LS_EINZEL, konfidenz=KONFIDENZ_LS_EINZEL,
        begruendung=(
            f'Referenz {bereits.sollstellung.opos_nr} gehört zu einer Sollstellung, die bereits per '
            'Mieter-Lastschrift verbucht ist (Konto 13650): Einzelgutschrift der Lastschrift, nicht erneut '
            'auf das Mieterkonto buchen.'
            + ('' if konto_13650 else ' Konto 13650 fehlt im Wirtschaftsjahr - bitte manuell prüfen.')
        ),
        gegenkonto=konto_13650, signale=(SIGNAL_OPOS,),
    )


def finde_mieter_vorschlag(ku) -> Optional[MieterVorschlag]:
    """Sucht zu einem Eingang den passenden Mieter; ``None`` = kein Mieter-Treffer (Pipeline laeuft weiter).

    Nur lesend. Voraussetzungen: Eingang (betrag > 0), Objekt gesetzt und Mietobjekt (ZH/SEV).
    """
    if ku.betrag is None or ku.betrag <= 0 or not ku.objekt_id:
        return None
    if ku.objekt.objekt_typ not in _MIETOBJEKT_TYPEN:
        return None

    from apps.buchhaltung.models import MietSollstellung

    opos_nrs = extrahiere_opos_nummern(ku)
    if _hausgeld_opos_getroffen(ku.objekt_id, opos_nrs):
        return None     # Hausgeld-Referenz: kein Mieter-Treffer

    soll_hits = list(MietSollstellung.objects.filter(
        opos_nr__in=opos_nrs, objekt_id=ku.objekt_id, storniert_am__isnull=True,
    )) if opos_nrs else []
    ls = _ls_einzel_vorschlag(ku, soll_hits)
    if ls is not None:
        return ls

    konten = _mieterkonten(ku.objekt_id, nur_aktiv=True)
    if not konten:
        return None
    kandidaten = [_Kandidat(pk=pk, mv=pk.mietvertrag) for pk in konten]

    opos_je_pk: dict = {}
    for ss in soll_hits:
        opos_je_pk.setdefault(ss.personenkonto_id, []).append(ss.opos_nr)
    _setze_referenzen(kandidaten, opos_je_pk, extrahiere_vertragsnummern(ku))
    _setze_reste(kandidaten, ku.betrag, ku.buchungsdatum)
    _setze_iban(kandidaten, normalisiere_iban(ku.auftraggeber_iban))

    ref = [k for k in kandidaten if k.hat_ref]
    iban = [k for k in kandidaten if k.hat_iban]
    vorschlag = None
    if ref:
        vorschlag = _entscheide_referenz(ref, iban)
    elif iban:
        vorschlag = _aufteilung_hinweis(_entscheide_iban(iban), iban, ku.betrag)
    if nennt_kaution(ku):
        return _entscheide_kaution(vorschlag, kandidaten)
    return vorschlag
