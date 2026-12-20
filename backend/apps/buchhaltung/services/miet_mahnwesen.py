"""Miet-Mahnlauf (ZH/SEV, Stufe 4d-4) — Design 4d, Abschnitte 1, 2, 5 und 8.

Eigener Service neben dem WEG-Mahnwesen (``mahnwesen.py`` bleibt unveraendert, F8). Dispatch erfolgt an den
Einstiegspunkten (Views); die WEG-Laeufe (``Mahnlauf.quelle == 'weg'``) laufen weiter ueber ``mahnwesen``.

Ablauf (eine Funktion = eine Aufgabe):

* ``kandidaten``            LESEND: Mahnkandidaten je Mietvertrag/Mieterkonto (Datenklassen ``MahnKandidat``/``MahnPosten``).
* ``plane_mahnlauf``        wie ``kandidaten``, zusaetzlich "kein Lauf"-Hinweise (MAX_STUFE) und Fehler je Vertrag.
* ``simuliere``             legt den ``Mahnlauf`` (quelle 'miete', Status 'simulation') mit eingefrorenem ``vorschlag`` an.
* ``gebe_frei``             Freigabe mit Abwahl einzelner Vertraege/Posten (protokolliert); Status 'freigegeben'.
* ``fuehre_aus``            nur aus 'freigegeben'; je Vertrag ein Savepoint; Neuberechnung unter Sperre,
                            Pruefsumme/Betraege != Freigabe -> Vertrag uebersprungen (kein stilles Anpassen).
* ``verwirf``               Simulation/Freigabe verwerfen (gibt die Mieterkonten fuer einen neuen Lauf frei).
* ``storniere_miet_mahnung`` Storno einer Mahnung samt Gebuehr/Zinsen (nur wenn unbezahlt); nichts wird geloescht.

Mahnstand: Quelle der Wahrheit ist ``MahnungMietPosten`` (Hauptforderung x Mahnung x Stufe); die Caches
``MietSollstellung.mahnstufe/letzte_mahnung_am`` werden ausschliesslich hier geschrieben bzw. neu berechnet.

Stufenlogik (Design M8), je Vertrag, auf Basis der Hauptforderungen (typ 'miete' und die BK-Nachzahlung typ 'bk_abrechnung',
Letztere nur unter den Bedingungen unten) mit Rest > 0 UND Verzug (``verzug_ab <= stichtag``, § 556b Abs. 1 BGB, Bundesland des Objekts):

* Stufe 1: es gibt eine Hauptforderung ohne Mahnung mit ``stichtag >= verzug_ab + 7 Tage``; Frist 14 Tage.
* Stufe 2: hoechste bisherige Stufe der offenen Hauptforderungen = 1 und ``stichtag > Fristende`` der letzten
  Mahnung (Mahndatum + 14 Tage, naechster Werktag); Frist 10 Tage.
* Hoechste Stufe = ``MahnEinstellung.anzahl_mahnstufen`` (1..2). Danach kein Automatismus, nur Hinweis MAX_STUFE;
  KEIN Statuswechsel auf Forderungsfall, KEINE Kuendigungsandrohung.
* Mindest-Rueckstand: offene Hauptforderungen im Verzug zusammen >= 5,00 EUR.
* Alle einbezogenen Posten erhalten die Stufe der Mahnung (ein neuer Monat kann in eine Stufe-2-Mahnung eingehen).

BK-Nachzahlung (Nutzerentscheidung, ersetzt N22): Hauptforderung wie die Miete (gleiche Stufen, Gebuehren, Karenz), ABER nur mahnbar, wenn die
zugehoerige Mieterabrechnung (``MietBKMieterabrechnung.sollstellung``, Abrechnung nicht storniert/ersetzt) als versendet vermerkt ist
(``versendet_am`` gesetzt, nicht nach dem Stichtag) UND ``faellig_am`` vor dem Stichtag liegt (die Faelligkeit D + Frist wird erst beim
Versand/Zugang nach hinten verschoben - vor dem Versand wird nie gemahnt). Storniert/ersetzt/bezahlt/verrechnet (Rest 0) ist nie ein Kandidat.
Die Kuendigungsschwelle (§ 543/569 BGB) rechnet NUR mit Mieten. Verzugszinsen: weiter nur auf typ 'miete' (``miet_verzugszins_service``).

Die Fristende-Berechnung nutzt ``werktage`` (Feiertage je Jahr, harter Fehler ohne Bundesland), NICHT
``fristen_service.berechne_frist`` (``sepa_fristen_service``: Feiertage nur um *heute*, Design D7).

Korrespondenz (Stufe 4d-5): ``fuehre_aus`` verlangt die Korrespondenz-Anbindung (``mahn_anbindung_service``,
Quelle 'miete'), unabhaengig von ``KORRESPONDENZ_MAHNWESEN_AKTIV``: vor jeder Buchung ``pruefe_vorlagen``,
je Mahnung ``_erzeuge_schreiben`` (in der Vertrags-Transaktion; ``MahnBlockade`` rollt den ganzen Lauf zurueck)
und Freigabe/Versandstoss erst on_commit (``plane_freigabe``). ``_storniere_schreiben`` regelt das Schreiben beim
Storno (nicht versendet -> verworfen; sonst bleibt es + FrontofficeAufgabe "Korrekturschreiben").

Keine Django-Signals; der Korrespondenz-Aufruf ist ein expliziter Service-Aufruf im Ausfuehrungspfad.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services import miet_verzugszins_service as vz_service
from apps.buchhaltung.services.mahnwesen import konfig_fuer
from apps.buchhaltung.services.miet_verzug_regeln import pruefe_schuldner_typ, verzugszins_aufschlag
from apps.buchhaltung.services.miet_verzugszins_service import VerzugszinsErgebnis, VerzugszinsZeile
from apps.buchhaltung.services.werktage import ist_werktag, pruefe_bundesland, verzug_ab

QUELLE_MIETE = 'miete'
TYP_HAUPTFORDERUNG = 'miete'
TYP_BK_NACHZAHLUNG = ss_service.TYP_BK_ABRECHNUNG   # 'bk_abrechnung': Hauptforderung NUR mit vermerktem Versand und ueberschrittener Faelligkeit
MIETOBJEKT_TYPEN = ss_service.MIETOBJEKT_TYPEN

# Staffel Miete (Design 5): Fristen identisch zu ``mahnwesen.MAHNSTUFEN`` (kontext_service._mahnfrist bleibt gueltig).
# 'karenz_tage': Stufe 1 fruehestens verzug_ab + 7 Kalendertage. Stufe 2: erst nach Fristende der Stufe 1.
MIET_MAHNSTUFEN = {
    1: {'stufe': 1, 'karenz_tage': 7, 'frist': 14, 'bezeichnung': '1. Mahnung'},
    2: {'stufe': 2, 'karenz_tage': None, 'frist': 10, 'bezeichnung': '2. Mahnung'},
}
MIN_RUECKSTAND = Decimal('5.00')              # Mindest-Rueckstand (Hauptforderung im Verzug gesamt)
MAHNGEBUEHR_EMPFEHLUNG = Decimal('2.50')      # Empfehlung fuer Mietobjekte (nur tatsaechlicher Aufwand, M4)
MAHNGEBUEHR_WARNSCHWELLE = Decimal('5.00')    # darueber: Hinweis MAHNGEBUEHR_HOCH [RA]

HINWEIS_KUENDIGUNGSSCHWELLE = 'KUENDIGUNGSSCHWELLE'
HINWEIS_MAX_STUFE = 'MAX_STUFE'
HINWEIS_ZINS_NEGATIV = vz_service.HINWEIS_ZINS_NEGATIV
HINWEIS_BAGATELLE = vz_service.HINWEIS_BAGATELLE
HINWEIS_MAHNGEBUEHR_HOCH = 'MAHNGEBUEHR_HOCH'
HINWEIS_TEXTE = {
    HINWEIS_KUENDIGUNGSSCHWELLE: 'Kündigungsvoraussetzungen möglicherweise erfüllt – anwaltliche Prüfung',
    HINWEIS_MAX_STUFE: 'Höchste Mahnstufe erreicht – kein weiterer automatischer Mahnlauf; Forderungsfall/Anwalt prüfen',
    HINWEIS_ZINS_NEGATIV: 'Zinsberechnung ergibt für mindestens eine Forderung einen negativen Betrag '
                          '(z. B. rückdatierte Zahlung) – 0 erhoben, alte Zinsforderung manuell prüfen',
    HINWEIS_BAGATELLE: 'Verzugszinsen unter 1,00 € – nicht erhoben, laufen beim nächsten Lauf kumulativ mit',
    HINWEIS_MAHNGEBUEHR_HOCH: 'Mahngebühr über 5,00 € – bei Mietobjekten nur tatsächlicher Aufwand ersatzfähig – '
                              'anwaltlich prüfen',
}

_CENT = Decimal('0.01')
_NULL = Decimal('0.00')
_NEBEN_ART = {'mahngebuehr': 'kosten', 'ruecklastschriftgebuehr': 'kosten', 'verzugszinsen': 'zinsen'}


# ---------------------------------------------------------------------------
# Datenklassen (Design 1) — rein, keine DB-Instanzen
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MahnPosten:
    """Eine offene Forderung."""
    quelle: str               # 'miete'
    ref_id: UUID              # MietSollstellung.id
    opos_nr: str
    art: str                  # 'hauptforderung' | 'kosten' | 'zinsen'
    bezeichnung: str
    faellig_am: date
    verzug_ab: date | None    # nur Hauptforderung
    betrag_ursprung: Decimal
    betrag_offen: Decimal
    mahnstufe: int            # bisher erreichte Stufe dieses Postens (0 = nie gemahnt)


@dataclass(frozen=True)
class MahnKandidat:
    """Ein Vertrag/Personenkonto, das gemahnt werden kann."""
    personenkonto_id: UUID
    mietvertrag_id: UUID
    empfaenger: str
    naechste_stufe: int
    posten: tuple
    hauptforderung_offen: Decimal
    nebenforderung_offen: Decimal
    gebuehr: Decimal
    zinsen: Decimal
    zins_detail: tuple
    aufschlag: Decimal
    hinweise: tuple
    pruefsumme: str           # sha256 ueber (ref_id, betrag_offen, mahnstufe) sortiert

    @property
    def op_summe(self) -> Decimal:
        """Summe aller einbezogenen offenen Posten (Haupt- und alte Nebenforderungen), ohne neue Gebuehr/Zinsen."""
        return self.hauptforderung_offen + self.nebenforderung_offen

    def als_dict(self) -> dict:
        """Format von ``mahnwesen.simuliere_mahnlauf`` (Frontend und ``mahn_anbindung_service`` ohne Bruch)."""
        return {
            'personenkonto_id': str(self.personenkonto_id),
            'eigentuemer': self.empfaenger,
            'mahnstufe': self.naechste_stufe,
            'op_summe': float(self.op_summe),
            'gebuehr': float(self.gebuehr),
            'zinsen': float(self.zinsen),
            'zahlungsfrist_tage': MIET_MAHNSTUFEN[self.naechste_stufe]['frist'],
            'eskaliert_zu_forderungsfall': False,
        }


class MahnQuelle(Protocol):
    def kandidaten(self, objekt, stichtag: date) -> list: ...


@dataclass
class MahnPlan:
    """Ergebnis der Planung: Kandidaten, Vertraege ohne Lauf (z. B. MAX_STUFE) und Fehler je Vertrag."""
    stichtag: date
    bewertungen: list = field(default_factory=list)
    ohne_lauf: list = field(default_factory=list)
    fehler: list = field(default_factory=list)

    @property
    def kandidaten(self) -> list:
        return [b.kandidat for b in self.bewertungen]


@dataclass(frozen=True)
class _Bewertung:
    """Kandidat plus das (um Abwahlen bereinigte) Zinsergebnis, das ``schreibe_verzugszinsen`` braucht."""
    kandidat: MahnKandidat
    zins_ergebnis: VerzugszinsErgebnis | None


# ---------------------------------------------------------------------------
# Gate, Pruefungen, kleine reine Hilfen
# ---------------------------------------------------------------------------

def ist_aktiv() -> bool:
    """Gate MIET_MAHNWESEN_AKTIV (Default False, nur per Umgebung; Design M13)."""
    return bool(getattr(settings, 'MIET_MAHNWESEN_AKTIV', False))


def pruefe_gate() -> None:
    if not ist_aktiv():
        raise ValidationError(
            'Das Mahnwesen für Mietobjekte ist noch nicht freigeschaltet (MIET_MAHNWESEN_AKTIV). '
            'Es wird erst nach Freigabe durch Steuerberater und Rechtsanwalt aktiviert.'
        )


def heute() -> date:
    """Heutiges Datum (ueber den Sollstellungs-Service, damit Tests das Datum kontrolliert setzen koennen)."""
    return ss_service._heute()


def pruefe_mietobjekt(objekt) -> None:
    if objekt.objekt_typ not in MIETOBJEKT_TYPEN:
        raise ValidationError('Der Miet-Mahnlauf ist nur für Zinshaus- und SEV-Objekte möglich.')


def _pruefe_stichtag(stichtag) -> date:
    if not isinstance(stichtag, date) or isinstance(stichtag, datetime):
        raise ValidationError('stichtag: ein Datum ist erforderlich.')
    return stichtag


def fristende(mahndatum: date, frist_tage: int, bundesland: str) -> date:
    """Mahndatum + Frist (Kalendertage), auf den naechsten Werktag verschoben (Feiertage je Jahr, strikt)."""
    tag = mahndatum + timedelta(days=int(frist_tage))
    for _ in range(30):
        if ist_werktag(tag, bundesland):
            return tag
        tag += timedelta(days=1)
    raise ValidationError(f'Fristende ab {mahndatum:%d.%m.%Y} nicht bestimmbar.')


def berechne_pruefsumme(posten) -> str:
    """sha256 ueber (ref_id, betrag_offen, mahnstufe), nach ref_id sortiert."""
    zeilen = sorted(f'{p.ref_id}|{p.betrag_offen.quantize(_CENT):f}|{p.mahnstufe}' for p in posten)
    return hashlib.sha256('\n'.join(zeilen).encode('utf-8')).hexdigest()


def _naechster_monat(periode: date) -> date:
    return date(periode.year + (periode.month == 12), periode.month % 12 + 1, 1)


def kuendigungsschwelle_erreicht(rueckstand: Decimal, monatsbrutto: Decimal, perioden) -> bool:
    """§ 543 Abs. 2 Nr. 3, § 569 Abs. 3 Nr. 1 BGB als HINWEIS: Rueckstand > 1 Monatsbrutto ueber zwei
    aufeinanderfolgende Termine, oder >= 2 Monatsbrutto. ``perioden`` = Monatserste der offenen Hauptforderungen."""
    if monatsbrutto <= 0:
        return False
    if rueckstand >= 2 * monatsbrutto:
        return True
    perioden = set(perioden)
    zwei_folgende = any(_naechster_monat(p) in perioden for p in perioden)
    return rueckstand > monatsbrutto and zwei_folgende


def _s(wert):
    """JSON-faehig: Decimal/UUID -> str, date -> ISO."""
    if isinstance(wert, (Decimal, UUID)):
        return str(wert)
    if isinstance(wert, date):
        return wert.isoformat()
    return wert


# ---------------------------------------------------------------------------
# Mahnstand (Quelle der Wahrheit: MahnungMietPosten) und Caches
# ---------------------------------------------------------------------------

def _lade_mahnstand(ss_ids) -> dict:
    """{ss_id: (hoechste aktive Stufe, Datum der letzten aktiven Mahnung)} fuer Hauptforderungen mit Mahnposten."""
    from apps.buchhaltung.models import MahnungMietPosten

    stand: dict = {}
    qs = (
        MahnungMietPosten.objects
        .filter(miet_sollstellung_id__in=list(ss_ids), storniert_am__isnull=True, mahnung__storniert_am__isnull=True)
        .select_related('mahnung')
    )
    for p in qs:
        stufe, datum = stand.get(p.miet_sollstellung_id, (0, None))
        mahndatum = p.mahnung.mahndatum
        stand[p.miet_sollstellung_id] = (
            max(stufe, p.mahnstufe), mahndatum if datum is None else max(datum, mahndatum),
        )
    return stand


def _aktualisiere_caches(ss_ids) -> None:
    """Schreibt ``mahnstufe``/``letzte_mahnung_am`` der Hauptforderungen aus ``MahnungMietPosten`` neu."""
    from apps.buchhaltung.models import MietSollstellung

    ss_ids = list(ss_ids)
    stand = _lade_mahnstand(ss_ids)
    for ss_id in ss_ids:
        stufe, datum = stand.get(ss_id, (0, None))
        MietSollstellung.objects.filter(pk=ss_id).update(mahnstufe=stufe, letzte_mahnung_am=datum)


# ---------------------------------------------------------------------------
# Bewertung eines Vertrags (lesend; unter Sperre, wenn ``fuer_update``)
# ---------------------------------------------------------------------------

def _lade_offene(mietvertrag, fuer_update: bool) -> list:
    from apps.buchhaltung.models import MietSollstellung

    qs = MietSollstellung.objects.filter(
        mietvertrag=mietvertrag, storniert_am__isnull=True, ist_betrag__lt=F('summe_brutto'),
    )
    if fuer_update:
        qs = qs.select_for_update(of=('self',))
    return list(qs.select_related('mahnung').order_by('faellig_am', 'periode', 'opos_nr', 'id'))


def _monatsbrutto(mietvertrag, rueckstaendige) -> Decimal:
    """Brutto der juengsten Vollmonats-Sollstellung; ohne eine solche die hoechste Brutto-Forderung im Rueckstand."""
    from apps.buchhaltung.models import MietSollstellung

    voll = (
        MietSollstellung.objects
        .filter(mietvertrag=mietvertrag, typ=TYP_HAUPTFORDERUNG, storniert_am__isnull=True,
                tage_anteil=F('tage_monat'))
        .order_by('-periode', '-faellig_am').first()
    )
    if voll is not None:
        return voll.summe_brutto
    return max((ss.summe_brutto for ss in rueckstaendige), default=_NULL)


def _bk_versendete_abrechnungen(sollstellungen) -> dict:
    """{ss_id: MietBKMieterabrechnung} der BK-Nachzahlungen (typ 'bk_abrechnung'), deren Mieterabrechnung als versendet vermerkt ist.

    Nur aktive Abrechnungsversionen (nicht 'storniert'/'ersetzt') mit gesetztem ``versendet_am``; ohne Versandvermerk fehlt die Nachzahlung im Ergebnis
    (= nicht mahnbar, die Faelligkeit D + Frist wird erst beim Versand/Zugang nach hinten verschoben). Rein lesend.
    """
    from apps.buchhaltung.models import MietBKAbrechnung, MietBKMieterabrechnung

    ids = [ss.id for ss in sollstellungen if ss.typ == TYP_BK_NACHZAHLUNG]
    if not ids:
        return {}
    qs = (
        MietBKMieterabrechnung.objects
        .filter(sollstellung_id__in=ids, versendet_am__isnull=False)
        .exclude(abrechnung__status__in=MietBKAbrechnung.STATUS_INAKTIV)
        .select_related('abrechnung').order_by('versendet_am', 'id')
    )
    return {ma.sollstellung_id: ma for ma in qs}


def _ist_mahnbare_hauptforderung(ss, bk_versendet: dict, stichtag: date) -> bool:
    """Miete: immer Hauptforderung. BK-Nachzahlung: nur mit vermerktem Versand (nicht nach dem Stichtag) und ``faellig_am < stichtag``."""
    if ss.typ == TYP_HAUPTFORDERUNG:
        return True
    if ss.typ != TYP_BK_NACHZAHLUNG:
        return False
    ma = bk_versendet.get(ss.id)
    return ma is not None and ss.faellig_am < stichtag and timezone.localdate(ma.versendet_am) <= stichtag


def _bk_nachzahlung_bezeichnung(ma) -> str:
    """'Nachzahlung Betriebskostenabrechnung 01.01.2027–31.12.2027' (Zeitraum der Abrechnung)."""
    return f'Nachzahlung Betriebskostenabrechnung {ma.abrechnung.zeitraum_von:%d.%m.%Y}–{ma.abrechnung.zeitraum_bis:%d.%m.%Y}'


def _bezeichnung(ss, bk_ma=None) -> str:
    """Posten-Text. ``bk_ma`` = die Mieterabrechnung einer BK-Nachzahlung mit vermerktem Versand (``_bk_versendete_abrechnungen``)."""
    if ss.typ == TYP_HAUPTFORDERUNG:
        return f'Miete {ss.periode:%m/%Y}'
    if ss.typ == 'mahngebuehr' and ss.mahnung is not None:
        return f'Mahngebühr {ss.mahnung.mahnstufe}. Mahnung {ss.faellig_am:%d.%m.%Y}'
    if ss_service.ist_saldovortrag(ss):
        return f'Saldovortrag (Altbestand) zum {ss.faellig_am:%d.%m.%Y} (nur zur Information)'
    if ss.typ == TYP_BK_NACHZAHLUNG:
        # BK-Nachzahlung: mit vermerktem Versand eine Forderung der Mahnung, davor nur Info-Zeile im Live-OP-Stand (kein KeyError ueber NEBENFORDERUNG_BA).
        if bk_ma is not None:
            return _bk_nachzahlung_bezeichnung(bk_ma)
        return f'{ss_service.bk_nachzahlung_text(ss.leistung_von)} (nur zur Information)'
    return ss_service.nebenforderung_text(ss.typ, ss.faellig_am)


def _zeile_aus(faellig_ab: date, bezeichnung: str, betrag_ursprung: Decimal, betrag_offen: Decimal) -> dict:
    """Zeilenform der Mahn-Korrespondenz (wie ``kontext_service._offene_posten_zeilen`` fuer WEG)."""
    return {
        'faellig_ab': faellig_ab, 'bezeichnung': bezeichnung,
        'betrag_ursprung': betrag_ursprung, 'betrag_offen': betrag_offen,
    }


def posten_zeilen(posten) -> list:
    """Zeilen (``faellig_ab``, ``bezeichnung``, ``betrag_ursprung``, ``betrag_offen``) der Mahnposten, nach Faelligkeit.

    Grundlage des eingefrorenen OP-Snapshots im Mahnschreiben: ihre Summe ist ``Mahnung.offene_posten_summe``.
    """
    return [
        _zeile_aus(p.faellig_am, p.bezeichnung, p.betrag_ursprung, p.betrag_offen)
        for p in sorted(posten, key=lambda p: (p.faellig_am, p.opos_nr))
    ]


def offene_posten_zeilen(personenkonto, stichtag: date) -> list:
    """LIVE-Stand: offene Sollstellungen (alle Typen) des Mieterkontos mit Faelligkeit bis ``stichtag``.

    Gleiche Zeilenform wie ``posten_zeilen``. Fuer den Mahnlauf selbst gilt nicht dieser Live-Stand, sondern
    ``posten_zeilen`` des Kandidaten (Verzug, Abwahl) - hier nur fuer die generische Korrespondenz-Anbindung.
    """
    from apps.buchhaltung.models import MietSollstellung

    qs = MietSollstellung.objects.filter(
        mietvertrag_id=personenkonto.mietvertrag_id, storniert_am__isnull=True, ist_betrag__lt=F('summe_brutto'),
        faellig_am__lte=stichtag,
    ).select_related('mahnung').order_by('faellig_am', 'periode', 'opos_nr', 'id')
    offene = list(qs)
    bk_versendet = _bk_versendete_abrechnungen(offene)
    return [
        _zeile_aus(ss.faellig_am, _bezeichnung(ss, bk_versendet.get(ss.id)), ss.summe_brutto, ss.summe_brutto - ss.ist_betrag)
        for ss in offene
    ]


def _ohne_ausgeschlossene(ergebnis: VerzugszinsErgebnis, ausgeschlossen) -> VerzugszinsErgebnis:
    """Zinsergebnis ohne die Zeilen abgewaehlter Hauptforderungen (Summe, Bagatelle, Hinweise neu)."""
    if not ausgeschlossen:
        return ergebnis
    zeilen = tuple(z for z in ergebnis.zeilen if z.haupt_sollstellung_id not in ausgeschlossen)
    gesamt = sum((z.betrag for z in zeilen), _NULL)
    hinweise = []
    if any(z.neu_rechnerisch < 0 for z in zeilen):
        hinweise.append(vz_service.HINWEIS_ZINS_NEGATIV)
    if 0 < gesamt < vz_service.BAGATELLE_GRENZE:
        hinweise.append(vz_service.HINWEIS_BAGATELLE)
    return replace(
        ergebnis, zeilen=zeilen, gesamt_neu=gesamt, erhebbar=gesamt >= vz_service.BAGATELLE_GRENZE,
        hinweise=tuple(hinweise),
    )


def _bewerte_vertrag(personenkonto, konfig, stichtag: date, ausgeschlossen=frozenset(), fuer_update=False):
    """Bewertet ein Mieterkonto zum Stichtag. Rueckgabe ``(_Bewertung | None, ohne_lauf | None)``.

    ``ausgeschlossen`` (Menge von MietSollstellung-IDs) behandelt abgewaehlte Hauptforderungen, als gaebe es sie
    nicht (weder Posten, Rueckstand, Stufe noch Zinsen). Harte Fehler (``ValidationError``): Bundesland,
    Schuldnertyp, Basiszins. ``fuer_update``: Sollstellungen werden gesperrt (Aufrufer sperrt zuerst das Konto).
    """
    mv = personenkonto.mietvertrag
    objekt = mv.einheit.objekt
    if personenkonto.mahnsperren.filter(gesperrt_bis__gte=stichtag, aufgehoben_am__isnull=True).exists():
        return None, None

    offene = _lade_offene(mv, fuer_update)
    bk_versendet = _bk_versendete_abrechnungen(offene)
    haupt = [ss for ss in offene if _ist_mahnbare_hauptforderung(ss, bk_versendet, stichtag) and ss.id not in ausgeschlossen]
    if not any(ss.faellig_am <= stichtag for ss in haupt):
        return None, None          # nichts faellig: weder Bundesland noch Schuldnertyp noetig

    bundesland = pruefe_bundesland(objekt.bundesland)
    schuldner_typ = pruefe_schuldner_typ(mv.schuldner_typ)
    aufschlag = verzugszins_aufschlag(schuldner_typ, objekt.vermieter_unternehmer)

    verzugs_ab = {ss.id: verzug_ab(ss.faellig_am, bundesland) for ss in haupt}
    imverzug = [ss for ss in haupt if verzugs_ab[ss.id] <= stichtag]
    rest = {ss.id: ss.summe_brutto - ss.ist_betrag for ss in offene}
    hauptforderung_offen = sum((rest[ss.id] for ss in imverzug), _NULL)
    if not imverzug or hauptforderung_offen < MIN_RUECKSTAND:
        return None, None

    stand = _lade_mahnstand(ss.id for ss in imverzug)
    stufe_von = {ss.id: stand.get(ss.id, (0, None))[0] for ss in imverzug}
    hoechste = max(stufe_von.values())
    max_stufe = konfig.anzahl_mahnstufen

    # Kuendigungsschwelle: nur Mieten (eine BK-Nachzahlung zaehlt nicht als Mietrueckstand, § 543 Abs. 2 Nr. 3 BGB).
    imverzug_miete = [ss for ss in imverzug if ss.typ == TYP_HAUPTFORDERUNG]
    rueckstand_miete = sum((rest[ss.id] for ss in imverzug_miete), _NULL)
    monat = _monatsbrutto(mv, imverzug_miete)
    kuendigung = kuendigungsschwelle_erreicht(rueckstand_miete, monat, [ss.periode for ss in imverzug_miete])

    if hoechste >= max_stufe:
        hinweise = [HINWEIS_MAX_STUFE] + ([HINWEIS_KUENDIGUNGSSCHWELLE] if kuendigung else [])
        return None, {
            'personenkonto_id': str(personenkonto.id), 'mietvertrag_id': str(mv.id), 'empfaenger': mv.mieter.name,
            'grund': HINWEIS_MAX_STUFE, 'hinweise': hinweise, 'hinweis_texte': [HINWEIS_TEXTE[h] for h in hinweise],
            'hauptforderung_offen': str(hauptforderung_offen),
        }
    if hoechste == 0:
        karenz = timedelta(days=MIET_MAHNSTUFEN[1]['karenz_tage'])
        if not any(stufe_von[ss.id] == 0 and stichtag >= verzugs_ab[ss.id] + karenz for ss in imverzug):
            return None, None
    else:
        letzte = max(stand[ss.id][1] for ss in imverzug if stufe_von[ss.id] == hoechste)
        if not stichtag > fristende(letzte, MIET_MAHNSTUFEN[hoechste]['frist'], bundesland):
            return None, None
    naechste = hoechste + 1

    posten = [
        MahnPosten(
            quelle=QUELLE_MIETE, ref_id=ss.id, opos_nr=ss.opos_nr, art='hauptforderung', bezeichnung=_bezeichnung(ss, bk_versendet.get(ss.id)),
            faellig_am=ss.faellig_am, verzug_ab=verzugs_ab[ss.id], betrag_ursprung=ss.summe_brutto,
            betrag_offen=rest[ss.id], mahnstufe=stufe_von[ss.id],
        ) for ss in imverzug
    ]
    # Nebenposten = Kosten/Zinsen; ein Saldovortrag (Altbestand, 4f-4a) ist weder Haupt- noch Nebenposten:
    # nicht mahnbar (D5), taucht nur als Info-Zeile in ``offene_posten_zeilen`` auf. Eine BK-Nachzahlung ohne Versandvermerk bzw. vor
    # Faelligkeit ist ebenfalls kein Posten (nur Info-Zeile).
    neben = [ss for ss in offene if ss.typ in _NEBEN_ART]
    posten += [
        MahnPosten(
            quelle=QUELLE_MIETE, ref_id=ss.id, opos_nr=ss.opos_nr, art=_NEBEN_ART[ss.typ], bezeichnung=_bezeichnung(ss),
            faellig_am=ss.faellig_am, verzug_ab=None, betrag_ursprung=ss.summe_brutto, betrag_offen=rest[ss.id],
            mahnstufe=0,
        ) for ss in neben
    ]
    nebenforderung_offen = sum((rest[ss.id] for ss in neben), _NULL)

    hinweise = []
    zins_ergebnis, zinsen, zins_detail = None, _NULL, ()
    if konfig.zinsen_erheben:
        zins_ergebnis = _ohne_ausgeschlossene(vz_service.berechne_verzugszinsen_vertrag(mv, stichtag), ausgeschlossen)
        zinsen, zins_detail = zins_ergebnis.zu_erheben, zins_ergebnis.zeilen
        hinweise += list(zins_ergebnis.hinweise)
    gebuehr = konfig.mahngebuehr
    if gebuehr > MAHNGEBUEHR_WARNSCHWELLE:
        hinweise.append(HINWEIS_MAHNGEBUEHR_HOCH)
    if kuendigung:
        hinweise.append(HINWEIS_KUENDIGUNGSSCHWELLE)

    kandidat = MahnKandidat(
        personenkonto_id=personenkonto.id, mietvertrag_id=mv.id, empfaenger=mv.mieter.name, naechste_stufe=naechste,
        posten=tuple(posten), hauptforderung_offen=hauptforderung_offen, nebenforderung_offen=nebenforderung_offen,
        gebuehr=gebuehr, zinsen=zinsen, zins_detail=tuple(zins_detail), aufschlag=aufschlag,
        hinweise=tuple(hinweise), pruefsumme=berechne_pruefsumme(posten),
    )
    return _Bewertung(kandidat, zins_ergebnis), None


def _mieterkonten(objekt) -> list:
    from apps.konten.models import Personenkonto

    return list(
        Personenkonto.objects.filter(
            objekt=objekt, debitor_typ=Personenkonto.DEBITOR_MIETER, status='aktiv', mietvertrag__isnull=False,
        ).select_related('mietvertrag__mieter', 'mietvertrag__einheit__objekt').order_by('kontonummer')
    )


def plane_mahnlauf(objekt, stichtag: date, konfig=None) -> MahnPlan:
    """Plant den Mahnlauf eines Mietobjekts (nur lesend). Ein Fehler eines Vertrags bricht den Rest nicht ab."""
    pruefe_mietobjekt(objekt)
    stichtag = _pruefe_stichtag(stichtag)
    konfig = konfig or konfig_fuer(objekt)
    plan = MahnPlan(stichtag=stichtag)
    for pk in _mieterkonten(objekt):
        try:
            bewertung, ohne = _bewerte_vertrag(pk, konfig, stichtag)
        except ValidationError as exc:
            plan.fehler.append({
                'personenkonto_id': str(pk.id), 'mietvertrag_id': str(pk.mietvertrag_id),
                'empfaenger': pk.mietvertrag.mieter.name, 'fehler': exc.messages[0],
            })
            continue
        if bewertung is not None:
            plan.bewertungen.append(bewertung)
        elif ohne is not None:
            plan.ohne_lauf.append(ohne)
    return plan


def kandidaten(objekt, stichtag: date) -> list:
    """``MahnQuelle.kandidaten``: lesende Liste der ``MahnKandidat`` (je Kandidat ``als_dict()`` = WEG-Format)."""
    return plane_mahnlauf(objekt, stichtag).kandidaten


class MietMahnQuelle:
    """Implementierung des Protokolls ``MahnQuelle`` fuer Mieter."""

    def kandidaten(self, objekt, stichtag: date) -> list:
        return kandidaten(objekt, stichtag)


# ---------------------------------------------------------------------------
# Serialisierung des Vorschlags (JSON, eingefroren am Mahnlauf)
# ---------------------------------------------------------------------------

def _zeile_json(z: VerzugszinsZeile) -> dict:
    return {
        'haupt_sollstellung_id': str(z.haupt_sollstellung_id), 'opos_nr': z.opos_nr, 'periode': _s(z.periode),
        'verzug_ab': _s(z.verzug_ab), 'zins_kumuliert': str(z.zins_kumuliert), 'bereits_erhoben': str(z.bereits_erhoben),
        'betrag': str(z.betrag), 'segmente': z.segmente_json(),
    }


def _posten_json(p: MahnPosten) -> dict:
    return {
        'ref_id': str(p.ref_id), 'opos_nr': p.opos_nr, 'art': p.art, 'bezeichnung': p.bezeichnung,
        'faellig_am': _s(p.faellig_am), 'verzug_ab': _s(p.verzug_ab), 'betrag_ursprung': str(p.betrag_ursprung),
        'betrag_offen': str(p.betrag_offen), 'mahnstufe': p.mahnstufe,
    }


def kandidat_als_json(k: MahnKandidat, ausgeschlossene_posten=()) -> dict:
    """Eintrag des Vorschlags (``Mahnlauf.vorschlag['vertraege']``)."""
    return {
        'personenkonto_id': str(k.personenkonto_id), 'mietvertrag_id': str(k.mietvertrag_id),
        'empfaenger': k.empfaenger, 'mahnstufe': k.naechste_stufe,
        'zahlungsfrist_tage': MIET_MAHNSTUFEN[k.naechste_stufe]['frist'],
        'hauptforderung_offen': str(k.hauptforderung_offen), 'nebenforderung_offen': str(k.nebenforderung_offen),
        'op_summe': str(k.op_summe), 'gebuehr': str(k.gebuehr), 'zinsen': str(k.zinsen),
        'gesamtforderung': str(k.op_summe + k.gebuehr + k.zinsen), 'aufschlag': str(k.aufschlag),
        'hinweise': list(k.hinweise), 'hinweis_texte': [HINWEIS_TEXTE[h] for h in k.hinweise],
        'pruefsumme': k.pruefsumme, 'posten': [_posten_json(p) for p in k.posten],
        'zins_detail': [_zeile_json(z) for z in k.zins_detail],
        'ausgeschlossene_posten': sorted(str(x) for x in ausgeschlossene_posten), 'abgewaehlt': False,
    }


def _mahnung_dict(eintrag: dict) -> dict:
    """WEG-kompatibles Format (``simuliere_mahnlauf``) aus einem Vorschlagseintrag."""
    return {
        'personenkonto_id': eintrag['personenkonto_id'], 'eigentuemer': eintrag['empfaenger'],
        'mahnstufe': eintrag['mahnstufe'], 'op_summe': float(Decimal(eintrag['op_summe'])),
        'gebuehr': float(Decimal(eintrag['gebuehr'])), 'zinsen': float(Decimal(eintrag['zinsen'])),
        'zahlungsfrist_tage': eintrag['zahlungsfrist_tage'], 'eskaliert_zu_forderungsfall': False,
    }


def simulationsergebnis(lauf) -> dict:
    """Antwort der Simulation/Freigabe: Kopf wie ``simuliere_mahnlauf`` plus Detail je Vertrag (aus dem Vorschlag)."""
    vorschlag = lauf.vorschlag or {}
    aktiv = [e for e in vorschlag.get('vertraege', []) if not e.get('abgewaehlt')]
    return {
        'lauf_id': str(lauf.id), 'quelle': lauf.quelle, 'status': lauf.status, 'stichtag': _s(lauf.stichtag),
        'anzahl': len(aktiv),
        'gesamt_gebuehren': float(sum((Decimal(e['gebuehr']) for e in aktiv), _NULL)),
        'gesamt_zinsen': float(sum((Decimal(e['zinsen']) for e in aktiv), _NULL)),
        'mahnungen': [_mahnung_dict(e) for e in aktiv],
        'vertraege': vorschlag.get('vertraege', []), 'ohne_lauf': vorschlag.get('ohne_lauf', []),
        'fehler': vorschlag.get('fehler', []), 'abwahl': vorschlag.get('abwahl'),
    }


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------

def _pruefe_kein_offener_lauf(objekt, kandidaten_liste) -> None:
    """Je Mieterkonto hoechstens ein Miet-Mahnlauf in 'simulation'/'freigegeben' (abgewaehlte Konten zaehlen nicht)."""
    from apps.buchhaltung.models import Mahnlauf

    belegt: dict = {}
    for lauf in Mahnlauf.objects.filter(objekt=objekt, quelle=QUELLE_MIETE, status__in=('simulation', 'freigegeben')):
        for e in (lauf.vorschlag or {}).get('vertraege', []):
            if not e.get('abgewaehlt'):
                belegt[e['personenkonto_id']] = lauf
    konflikte = [k for k in kandidaten_liste if str(k.personenkonto_id) in belegt]
    if konflikte:
        zeilen = ', '.join(f'{k.empfaenger} (Lauf vom {belegt[str(k.personenkonto_id)].erstellt_am:%d.%m.%Y}, '
                           f'Status {belegt[str(k.personenkonto_id)].status})' for k in konflikte)
        raise ValidationError(
            f'Für folgende Mieterkonten existiert bereits ein offener Mahnlauf: {zeilen}. '
            'Bitte zuerst ausführen oder verwerfen.'
        )


@transaction.atomic
def simuliere(objekt, stichtag: date, user):
    """Simuliert den Miet-Mahnlauf und legt den ``Mahnlauf`` (quelle 'miete', Status 'simulation') an.

    Gate, Mietobjekt, ``MahnEinstellung`` (Pflicht) und "hoechstens ein offener Lauf je Mieterkonto" werden
    geprueft (``ValidationError``/``MahnKonfigFehlt``). Der Stichtag darf nicht in der Zukunft liegen.
    Rueckgabe: der ``Mahnlauf``; ``vorschlag`` = {'stichtag', 'vertraege': [...], 'ohne_lauf': [...], 'fehler': [...]}.
    """
    from apps.buchhaltung.models import Mahnlauf
    from apps.objekte.models import Objekt

    pruefe_gate()
    pruefe_mietobjekt(objekt)
    stichtag = _pruefe_stichtag(stichtag)
    if stichtag > heute():
        raise ValidationError('Der Stichtag eines Mahnlaufs darf nicht in der Zukunft liegen.')
    konfig = konfig_fuer(objekt)
    Objekt.objects.select_for_update().get(pk=objekt.pk)      # serialisiert gleichzeitige Simulationen je Objekt
    plan = plane_mahnlauf(objekt, stichtag, konfig)
    _pruefe_kein_offener_lauf(objekt, plan.kandidaten)
    return Mahnlauf.objects.create(
        objekt=objekt, quelle=QUELLE_MIETE, stichtag=stichtag, status='simulation', ausgefuehrt_von=user,
        vorschlag={
            'stichtag': stichtag.isoformat(),
            'vertraege': [kandidat_als_json(k) for k in plan.kandidaten],
            'ohne_lauf': plan.ohne_lauf, 'fehler': plan.fehler,
        },
    )


# ---------------------------------------------------------------------------
# Freigabe / Verwerfen
# ---------------------------------------------------------------------------

def _sperre_lauf(lauf):
    from apps.buchhaltung.models import Mahnlauf

    gesperrt = Mahnlauf.objects.select_for_update().select_related('objekt').get(pk=lauf.pk)
    if gesperrt.quelle != QUELLE_MIETE:
        raise ValidationError('Das ist kein Miet-Mahnlauf.')
    return gesperrt


def _uuid_menge(werte, name: str) -> set:
    ergebnis = set()
    for w in (werte or []):
        try:
            ergebnis.add(str(UUID(str(w))))
        except ValueError:
            raise ValidationError(f'{name}: „{w}“ ist keine gültige ID.')
    return ergebnis


def _wende_posten_abwahl(lauf, eintrag: dict, ausgeschlossen: set, konfig) -> dict:
    """Bewertet einen Vertrag mit abgewaehlten Hauptforderungen neu (nur wenn der Stand der Simulation noch gilt)."""
    from apps.konten.models import Personenkonto

    pk = Personenkonto.objects.select_for_update(of=('self',)).select_related(
        'mietvertrag__mieter', 'mietvertrag__einheit__objekt',
    ).get(pk=eintrag['personenkonto_id'])
    voll, _ = _bewerte_vertrag(pk, konfig, lauf.stichtag, fuer_update=True)
    if voll is None or voll.kandidat.pruefsumme != eintrag['pruefsumme']:
        raise ValidationError(
            f'Der Stand von {eintrag["empfaenger"]} hat sich seit der Simulation geändert – bitte neu simulieren.'
        )
    ids = frozenset(UUID(x) for x in ausgeschlossen)
    teil, _ = _bewerte_vertrag(pk, konfig, lauf.stichtag, ausgeschlossen=ids, fuer_update=True)
    if teil is None:
        eintrag['abgewaehlt'] = True
        eintrag['abwahl_grund'] = 'Nach Abwahl der Posten kein Mahnanlass mehr.'
        eintrag['ausgeschlossene_posten'] = sorted(ausgeschlossen)
        return eintrag
    return kandidat_als_json(teil.kandidat, ids)


@transaction.atomic
def gebe_frei(lauf, user, abgewaehlte_personenkonto_ids=None, abgewaehlte_posten_ids=None):
    """Gibt einen simulierten Miet-Mahnlauf frei (Status 'freigegeben', ``freigabe_user/_am``).

    ``abgewaehlte_personenkonto_ids``: diese Mieterkonten werden nicht gemahnt. ``abgewaehlte_posten_ids``:
    MietSollstellung-IDs einzelner Hauptforderungen, die nicht in die Mahnung eingehen (auch nicht in die Zinsen);
    der Vertrag wird dafuer live neu bewertet, sofern sich sein Stand seit der Simulation nicht geaendert hat.
    Die Abwahl steht im ``vorschlag`` (protokolliert). Freigabe durch denselben Nutzer ist zulaessig (M14).
    """
    pruefe_gate()
    lauf = _sperre_lauf(lauf)
    if lauf.status != 'simulation':
        raise ValidationError(f'Nur Simulationen können freigegeben werden (Status: {lauf.get_status_display()}).')
    konfig = konfig_fuer(lauf.objekt)
    vorschlag = lauf.vorschlag
    eintraege = vorschlag.get('vertraege', [])
    abw_pk = _uuid_menge(abgewaehlte_personenkonto_ids, 'abgewaehlte_personenkonto_ids')
    abw_posten = _uuid_menge(abgewaehlte_posten_ids, 'abgewaehlte_posten_ids')

    unbekannt = abw_pk - {e['personenkonto_id'] for e in eintraege}
    if unbekannt:
        raise ValidationError('Abgewählte Mieterkonten gehören nicht zu diesem Mahnlauf: ' + ', '.join(sorted(unbekannt)))
    art_je_posten = {p['ref_id']: p['art'] for e in eintraege for p in e['posten']}
    if abw_posten - set(art_je_posten):
        raise ValidationError('Abgewählte Posten gehören nicht zu diesem Mahnlauf: '
                              + ', '.join(sorted(abw_posten - set(art_je_posten))))
    if any(art_je_posten[x] != 'hauptforderung' for x in abw_posten):
        raise ValidationError('Abgewählt werden können nur Hauptforderungen (Mieten, BK-Nachzahlungen), keine Gebühren oder Zinsen.')

    neu = []
    for e in eintraege:
        if e['personenkonto_id'] in abw_pk:
            e['abgewaehlt'] = True
            e['abwahl_grund'] = 'Mieterkonto bei der Freigabe abgewählt.'
        else:
            posten_hier = abw_posten & {p['ref_id'] for p in e['posten']}
            if posten_hier:
                e = _wende_posten_abwahl(lauf, e, posten_hier, konfig)
        neu.append(e)
    vorschlag['vertraege'] = neu
    vorschlag['abwahl'] = {
        'personenkonten': sorted(abw_pk), 'posten': sorted(abw_posten),
        'durch': getattr(user, 'username', str(user)), 'am': timezone.now().isoformat(),
    }
    lauf.vorschlag = vorschlag
    lauf.status = 'freigegeben'
    lauf.freigabe_user = user
    lauf.freigabe_am = timezone.now()
    lauf.save(update_fields=['vorschlag', 'status', 'freigabe_user', 'freigabe_am'])
    return lauf


@transaction.atomic
def verwirf(lauf, user, grund: str = ''):
    """Verwirft eine Simulation bzw. Freigabe (Status 'verworfen'); gibt die Mieterkonten fuer einen neuen Lauf frei."""
    lauf = _sperre_lauf(lauf)
    if lauf.status not in ('simulation', 'freigegeben'):
        raise ValidationError(f'Nur offene Mahnläufe können verworfen werden (Status: {lauf.get_status_display()}).')
    lauf.status = 'verworfen'
    lauf.protokoll = list(lauf.protokoll or []) + [{
        'status': 'verworfen', 'durch': getattr(user, 'username', str(user)),
        'am': timezone.now().isoformat(), 'grund': (grund or '').strip(),
    }]
    lauf.save(update_fields=['status', 'protokoll'])
    return lauf


# ---------------------------------------------------------------------------
# Ausfuehrung
# ---------------------------------------------------------------------------

def _pruefe_korrespondenz(lauf, konfig) -> None:
    """Vor jeder Buchung: gibt es fuer alle vorkommenden Stufen eine aktive Miet-Vorlage mit freigegebener Version?

    ``MahnBlockade`` (ein ``ValueError``) -> HTTP 400, nichts ist gebucht. Unabhaengig von
    ``KORRESPONDENZ_MAHNWESEN_AKTIV``: der Miet-Lauf verlangt die Korrespondenz-Anbindung immer.
    """
    from apps.korrespondenz.services import mahn_anbindung_service as anbindung

    stufen = {e['mahnstufe'] for e in lauf.vorschlag.get('vertraege', []) if not e.get('abgewaehlt')}
    if stufen:
        anbindung.pruefe_vorlagen(stufen, lauf.objekt, konfig.anzahl_mahnstufen, quelle=anbindung.QUELLE_MIETE)


def _erzeuge_schreiben(mahnung, user, posten) -> None:
    """Korrespondenz: Mahnschreiben zur Mahnung anlegen (``zur_pruefung``) und die Freigabe nach dem Commit planen.

    Steht INNERHALB der Vertrags-Transaktion: eine Blockade (``MahnBlockade``, ein ``ValueError``) rollt den ganzen
    Lauf zurueck (keine Mahnung, Sollstellung oder Buchung bleibt). ``posten`` = die ``MahnPosten`` des Kandidaten
    (Snapshot der offenen Posten im Brief). Es wird nichts versendet; PDF-Freigabe und Versandstoss laufen
    ``transaction.on_commit`` (wie im WEG-Pfad) und werden bei einem Rollback verworfen.
    """
    from apps.korrespondenz.services import mahn_anbindung_service as anbindung

    schreiben_id = anbindung.erstelle_miet_schreiben(mahnung, posten, user)
    anbindung.plane_freigabe([schreiben_id], user)


def _storniere_schreiben(mahnung, user) -> None:
    """Korrespondenz: Schreiben der stornierten Mahnung verwerfen bzw. Korrekturaufgabe anlegen.

    Nicht versendet (``entwurf``/``zur_pruefung``) -> verworfen. Freigegeben oder versendet -> bleibt (GoBD) und
    es entsteht eine ``FrontofficeAufgabe`` "Korrekturschreiben". Ohne Schreiben (Altbestand aus 4d-4): nichts.
    """
    from apps.korrespondenz.services import mahn_anbindung_service as anbindung

    anbindung.behandle_storno(mahnung, user)


def _protokoll(status: str, eintrag: dict, text: str, **extra) -> dict:
    return {
        'status': status, 'personenkonto_id': eintrag['personenkonto_id'], 'empfaenger': eintrag['empfaenger'],
        'text': text, **extra,
    }


def _fuehre_vertrag_aus(lauf, eintrag: dict, konfig, user) -> dict:
    """Mahnt ein Mieterkonto (im Savepoint des Aufrufers). Rueckgabe: Protokollzeile."""
    from apps.buchhaltung.models import Mahnung, MahnungMietPosten
    from apps.konten.models import Personenkonto

    # Sperrreihenfolge wie im Zahlungs-Service: Personenkonto -> Sollstellungen (geordnet).
    pk = Personenkonto.objects.select_for_update(of=('self',)).select_related(
        'mietvertrag__mieter', 'mietvertrag__einheit__objekt',
    ).get(pk=eintrag['personenkonto_id'])
    mv = pk.mietvertrag
    if Mahnung.objects.filter(lauf=lauf, personenkonto=pk).exists():
        raise ValidationError('Für dieses Mieterkonto wurde in diesem Lauf bereits eine Mahnung angelegt.')

    ausgeschlossen = frozenset(UUID(x) for x in eintrag.get('ausgeschlossene_posten', []))
    bewertung, _ohne = _bewerte_vertrag(pk, konfig, lauf.stichtag, ausgeschlossen, fuer_update=True)
    if bewertung is None:
        return _protokoll('uebersprungen', eintrag, 'Kein Mahnanlass mehr – geändert seit Freigabe, neu simulieren.')
    k = bewertung.kandidat
    if (k.pruefsumme, k.naechste_stufe, str(k.gebuehr), str(k.zinsen)) != (
            eintrag['pruefsumme'], eintrag['mahnstufe'], eintrag['gebuehr'], eintrag['zinsen']):
        return _protokoll('uebersprungen', eintrag, 'Geändert seit Freigabe, neu simulieren.')

    mahnung = Mahnung.objects.create(
        lauf=lauf, personenkonto=pk, mahnstufe=k.naechste_stufe, offene_posten_summe=k.op_summe,
        gebuehr=k.gebuehr, zinsen=k.zinsen, zins_aufschlag=k.aufschlag, mahndatum=lauf.stichtag,
    )
    haupt = [p for p in k.posten if p.art == 'hauptforderung']
    MahnungMietPosten.objects.bulk_create([
        MahnungMietPosten(
            mahnung=mahnung, miet_sollstellung_id=p.ref_id, mahnstufe=k.naechste_stufe,
            betrag_offen_snapshot=p.betrag_offen,
        ) for p in haupt
    ])
    if k.gebuehr > 0:
        ss_service.lege_nebenforderung_an(mv, 'mahngebuehr', k.gebuehr, lauf.stichtag, user, mahnung=mahnung)
    if k.zinsen > 0:
        vz_service.schreibe_verzugszinsen(mahnung, bewertung.zins_ergebnis, user)
    _aktualisiere_caches(p.ref_id for p in haupt)
    _erzeuge_schreiben(mahnung, user, k.posten)
    return _protokoll(
        'gemahnt', eintrag, f'{k.naechste_stufe}. Mahnung angelegt.', mahnung_id=str(mahnung.id),
        mahnstufe=k.naechste_stufe, gebuehr=str(k.gebuehr), zinsen=str(k.zinsen), op_summe=str(k.op_summe),
    )


@transaction.atomic
def fuehre_aus(lauf, user) -> dict:
    """Fuehrt einen FREIGEGEBENEN Miet-Mahnlauf aus (aus 'simulation' nicht moeglich, zweimal nicht moeglich).

    Je Vertrag ein Savepoint: ein ``ValidationError`` (fehlendes Bundesland/Basiszins/Schuldnertyp, Konto, WJ ...)
    macht diesen Vertrag zum Fehlerprotokoll ohne Teilzustand, der Rest laeuft weiter. Neuberechnung unter Sperre;
    weicht Pruefsumme, Stufe, Gebuehr oder Zins von der Freigabe ab, wird der Vertrag uebersprungen. Andere
    Ausnahmen (``MahnBlockade``: fehlende Miet-Vorlage bzw. nicht erzeugbares Schreiben, DB-Constraints) rollen den ganzen Lauf zurueck.
    Rueckgabe: {'ok', 'uebersprungen', 'fehler', 'abgewaehlt', 'protokoll'}.
    """
    pruefe_gate()
    lauf = _sperre_lauf(lauf)
    if lauf.status == 'ausgefuehrt':
        raise ValidationError('Der Mahnlauf wurde bereits ausgeführt.')
    if lauf.status != 'freigegeben':
        raise ValidationError(
            f'Der Mahnlauf hat den Status „{lauf.get_status_display()}“ – ausgeführt werden nur freigegebene Läufe.'
        )
    konfig = konfig_fuer(lauf.objekt)
    _pruefe_korrespondenz(lauf, konfig)

    protokoll, zaehler = [], {'gemahnt': 0, 'uebersprungen': 0, 'fehler': 0, 'abgewaehlt': 0}
    gebuehren, zinsen = _NULL, _NULL
    for eintrag in lauf.vorschlag.get('vertraege', []):
        if eintrag.get('abgewaehlt'):
            protokoll.append(_protokoll('abgewaehlt', eintrag, eintrag.get('abwahl_grund', 'Abgewählt.')))
            zaehler['abgewaehlt'] += 1
            continue
        try:
            with transaction.atomic():
                zeile = _fuehre_vertrag_aus(lauf, eintrag, konfig, user)
        except ValidationError as exc:
            zeile = _protokoll('fehler', eintrag, exc.messages[0])
        zaehler[zeile['status']] += 1
        if zeile['status'] == 'gemahnt':
            gebuehren += Decimal(zeile['gebuehr'])
            zinsen += Decimal(zeile['zinsen'])
        protokoll.append(zeile)

    lauf.status = 'ausgefuehrt'
    lauf.anzahl_mahnungen = zaehler['gemahnt']
    lauf.gesamt_gebuehren = gebuehren
    lauf.gesamt_zinsen = zinsen
    lauf.protokoll = protokoll
    lauf.save(update_fields=['status', 'anzahl_mahnungen', 'gesamt_gebuehren', 'gesamt_zinsen', 'protokoll'])
    return {
        'ok': zaehler['gemahnt'], 'uebersprungen': zaehler['uebersprungen'], 'fehler': zaehler['fehler'],
        'abgewaehlt': zaehler['abgewaehlt'], 'protokoll': protokoll,
    }


# ---------------------------------------------------------------------------
# Storno einer Mahnung
# ---------------------------------------------------------------------------

@transaction.atomic
def storniere_miet_mahnung(mahnung, grund: str, user):
    """Storniert eine Miet-Mahnung samt Mahngebuehr und Verzugszinsen. Nichts wird geloescht.

    Voraussetzungen: Grund; Miet-Mahnung, nicht storniert, die JUENGSTE aktive Mahnung des Mieterkontos (zuerst
    spaetere Mahnungen stornieren); Gebuehr- und Zins-Sollstellung ohne zugeordnete Zahlung (``ist_betrag == 0``,
    sonst "zuerst Zuordnung aufheben"). Wirkung: beide Sollstellungen storniert (Soll-Methode mit Gegenbuchungen),
    ``MietVerzugszins`` und ``MahnungMietPosten`` mit ``storniert_am``, Caches der Hauptforderungen neu berechnet,
    ``Mahnung.storniert_*`` gesetzt. Die stornierten Zinsen zaehlen nicht mehr als erhoben (naechster Lauf rechnet neu).
    """
    from apps.buchhaltung.models import Mahnung, MahnungMietPosten, MietSollstellung
    from apps.konten.models import Personenkonto

    grund = (grund or '').strip()
    if not grund:
        raise ValidationError('Ein Grund für das Storno ist erforderlich.')
    pk_id = Mahnung.objects.values_list('personenkonto_id', flat=True).get(pk=mahnung.pk)
    Personenkonto.objects.select_for_update(of=('self',)).get(pk=pk_id)          # Sperrreihenfolge: Konto zuerst
    m = Mahnung.objects.select_for_update().get(pk=mahnung.pk)
    if m.mahndatum is None:
        raise ValidationError('Das ist keine Miet-Mahnung.')
    if m.storniert_am is not None:
        raise ValidationError('Die Mahnung ist bereits storniert.')
    juenger = Mahnung.objects.filter(
        personenkonto_id=m.personenkonto_id, mahndatum__isnull=False, storniert_am__isnull=True,
    ).exclude(pk=m.pk).filter(Q(mahndatum__gt=m.mahndatum) | Q(mahndatum=m.mahndatum, mahnstufe__gt=m.mahnstufe))
    if juenger.exists():
        raise ValidationError('Zuerst die spätere Mahnung dieses Mieterkontos stornieren.')

    nebenforderungen = list(
        MietSollstellung.objects.select_for_update(of=('self',))
        .filter(mahnung=m, storniert_am__isnull=True).order_by('faellig_am', 'periode', 'opos_nr', 'id')
    )
    bezahlt = [ss for ss in nebenforderungen if ss.ist_betrag != 0]
    if bezahlt:
        raise ValidationError(
            'Die Mahnung kann nicht storniert werden – auf ' + ', '.join(
                f'{ss_service.ba_text(ss_service.NEBENFORDERUNG_BA[ss.typ])} {ss.opos_nr}' for ss in bezahlt
            ) + ' sind bereits Zahlungen zugeordnet. Zuerst die Zuordnung am Mieterkonto aufheben.'
        )
    for ss in nebenforderungen:
        if ss.typ == 'verzugszinsen':
            vz_service.storniere_verzugszinsen(ss, grund, user)
        else:
            ss_service.storniere_nebenforderung(ss, user, grund)

    posten = list(MahnungMietPosten.objects.filter(mahnung=m, storniert_am__isnull=True))
    MahnungMietPosten.objects.filter(pk__in=[p.pk for p in posten]).update(storniert_am=timezone.now())
    _aktualisiere_caches(p.miet_sollstellung_id for p in posten)
    m.storniert_am = timezone.now()
    m.storniert_von = user
    m.storniert_grund = grund
    m.save(update_fields=['storniert_am', 'storniert_von', 'storniert_grund'])
    _storniere_schreiben(m, user)
    for feld in ('storniert_am', 'storniert_von', 'storniert_grund'):
        setattr(mahnung, feld, getattr(m, feld))
    return m
