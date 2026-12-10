"""Verzugszinsen des Mieters (Stufe 4d-3, Design 4d Abschnitt 3 und 8) — Berechnung und Nachweis.

* ``berechne_verzugszinsen_vertrag``  REINE Berechnung (nur Lesezugriffe): je Hauptforderung (MietSollstellung
                                      typ 'miete', nicht storniert) Zeitachse, Segmente, kumulierter Zins und der
                                      neu zu erhebende Teil.
* ``schreibe_verzugszinsen``          Persistenz fuer den Miet-Mahnlauf (4d-4): Zins-Nebenforderung + je
                                      Hauptforderung eine ``MietVerzugszins``-Zeile.
* ``storniere_verzugszinsen``         Nachweiszeilen stornieren, die Sollstellung ueber ``storniere_nebenforderung``.

Formel (act/365 wie ``zinsen.py``, aber strikt):

    Segment s = [von_s, bis_s), bis exklusiv, t_s = (bis_s - von_s).days, B_s = Brutto-Rest der Hauptforderung
    in s, b_s = Basiszins des Halbjahres (``basiszins_fuer_halbjahr``, fehlt er -> ``BasiszinsFehlt``),
    a = ``verzugszins_aufschlag``.
    Z_exakt = Σ B_s · (b_s + a) / 100 · t_s / 365      (Decimal, keine Zwischenrundung)
    Z_kum   = Z_exakt auf Cent, ROUND_HALF_UP
    neu     = Z_kum − Σ aktive MietVerzugszins.betrag der Hauptforderung   (< 0 -> 0 erheben, Hinweis ZINS_NEGATIV)

Segmentgrenzen: ``verzug_ab`` (Tag nach dem 3. Werktag ab Faelligkeit, Bundesland des Objekts), das
Wirksamkeitsdatum jeder aktiven Tilgung, jeder 01.01./01.07., der Stichtag. Der Stichtag ist exklusiv (Zins
bis Vortag), eine Zahlung mit Wirksamkeitsdatum D tilgt ab D (der Tag D ist zinsfrei). Keine Zinsen auf
Nebenforderungen (§ 289 BGB): nur typ 'miete' ist Hauptforderung. Bemessung auf den BRUTTO-Rest.

Wirksamkeitsdatum je Zuordnung:
* Zuordnung aus einer Zahlung (``verrechnet_am`` leer): ``wirksamkeitsdatum_tilgung(schuldner_typ,
  zahlung.zahlungsdatum, bundesland)`` (Unternehmer = Zahlungsdatum, Verbraucher = ein Bankarbeitstag davor).
* Zuordnung aus Guthaben-Verrechnung (``verrechnet_am`` gesetzt): ``verrechnet_am`` selbst, OHNE
  Bankarbeitstag-Vorverlegung (das Geld lag schon beim Vermieter; die Leistungshandlung des Mieters ist
  nicht die Verrechnung, die Tilgung kann aber nicht vor der Verrechnung wirken).
* Stornierte Zuordnungen und Zuordnungen zurueckgegebener/stornierter Zahlungen (Ruecklastschrift = nie
  gezahlt) zaehlen nicht. Mehrere Zahlungen am selben Tag erzeugen eine gemeinsame Segmentgrenze.

Keine Finanzbuchung ausser ueber ``lege_nebenforderung_an`` (Zins-Sollstellung); keine Signals.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services.basiszins_service import basiszins_fuer_halbjahr, halbjahresbeginn
from apps.buchhaltung.services.miet_verzug_regeln import (
    pruefe_schuldner_typ, verzugszins_aufschlag, wirksamkeitsdatum_tilgung,
)
from apps.buchhaltung.services.werktage import pruefe_bundesland, verzug_ab

TYP_HAUPTFORDERUNG = 'miete'
TYP_ZINSEN = 'verzugszinsen'
BAGATELLE_GRENZE = Decimal('1.00')       # Gesamtbetrag darunter wird nicht erhoben, laeuft kumulativ weiter
HINWEIS_ZINS_NEGATIV = 'ZINS_NEGATIV'
HINWEIS_BAGATELLE = 'BAGATELLE'

_CENT = Decimal('0.01')
_NULL = Decimal('0.00')
_HUNDERT_365 = Decimal('36500')          # 100 (Prozent) * 365 (Tage), eine einzige Division je Segment
_JSON_STELLEN = Decimal('0.000001')


# ---------------------------------------------------------------------------
# Ergebnis-DTOs (frozen, Decimal-Betraege)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class VerzugszinsSegment:
    """Ein Zinssegment [von, bis) einer Hauptforderung."""
    von: date
    bis: date                # exklusiv
    rest: Decimal            # B_s: Brutto-Rest im Segment
    basiszins: Decimal       # b_s in Prozent
    satz: Decimal            # b_s + a in Prozent
    tage: int                # t_s = (bis - von).days
    zins_exakt: Decimal      # B_s * satz / 100 * t_s / 365 ohne Rundung

    def als_dict(self) -> dict:
        """JSON-faehig (Strings); ``zins_exakt`` auf 6 Nachkommastellen (Anzeige/Nachweis, Rechnung ungerundet)."""
        return {
            'von': self.von.isoformat(), 'bis': self.bis.isoformat(), 'rest': str(self.rest),
            'basiszins': str(self.basiszins), 'satz': str(self.satz), 'tage': self.tage,
            'zins_exakt': str(self.zins_exakt.quantize(_JSON_STELLEN, rounding=ROUND_HALF_UP)),
        }


@dataclass(frozen=True)
class VerzugszinsZeile:
    """Ergebnis je Hauptforderung."""
    haupt_sollstellung_id: UUID
    opos_nr: str
    periode: date
    faellig_am: date
    verzug_ab: date
    segmente: tuple
    zins_exakt: Decimal
    zins_kumuliert: Decimal          # Z_kum (auf Cent)
    bereits_erhoben: Decimal         # Σ aktive MietVerzugszins.betrag
    neu_rechnerisch: Decimal         # Z_kum - bereits (kann negativ sein)
    betrag: Decimal                  # neu zu erheben = max(0, neu_rechnerisch)

    def segmente_json(self) -> list:
        return [s.als_dict() for s in self.segmente]


@dataclass(frozen=True)
class VerzugszinsErgebnis:
    """Ergebnis je Mietvertrag. ``gesamt_neu`` = Σ betrag der Zeilen; ``erhebbar`` False bei 0 oder Bagatelle."""
    mietvertrag_id: UUID
    stichtag: date
    schuldner_typ: str
    aufschlag: Decimal
    zeilen: tuple
    gesamt_neu: Decimal
    erhebbar: bool
    hinweise: tuple = field(default_factory=tuple)

    @property
    def zu_erheben(self) -> Decimal:
        """Betrag der Zins-Nebenforderung: ``gesamt_neu`` wenn erhebbar, sonst 0."""
        return self.gesamt_neu if self.erhebbar else _NULL


# ---------------------------------------------------------------------------
# Reine Hilfen
# ---------------------------------------------------------------------------

def _auf_cent(betrag: Decimal) -> Decimal:
    return betrag.quantize(_CENT, rounding=ROUND_HALF_UP)


def _halbjahresgrenzen_zwischen(start: date, ende: date) -> list:
    """Alle 01.01./01.07. mit start < Datum < ende."""
    grenzen = []
    for jahr in range(start.year, ende.year + 1):
        for monat in (1, 7):
            tag = date(jahr, monat, 1)
            if start < tag < ende:
                grenzen.append(tag)
    return grenzen


def _zeitachse(verzug_beginn: date, stichtag: date, wirksamkeiten) -> list:
    """Sortierte, eindeutige Segmentgrenzen: verzug_ab, Wirksamkeiten und 01.01./01.07. dazwischen, Stichtag."""
    grenzen = {verzug_beginn, stichtag}
    grenzen.update(d for d in wirksamkeiten if verzug_beginn < d < stichtag)
    grenzen.update(_halbjahresgrenzen_zwischen(verzug_beginn, stichtag))
    return sorted(grenzen)


def _rest_am(brutto: Decimal, tilgungen: list, tag: date) -> Decimal:
    """Brutto-Rest, nachdem alle Tilgungen mit Wirksamkeit <= ``tag`` abgezogen sind."""
    return brutto - sum((betrag for wirksam, betrag in tilgungen if wirksam <= tag), _NULL)


def _berechne_segmente(brutto: Decimal, verzug_beginn: date, stichtag: date, tilgungen: list,
                       aufschlag: Decimal, basiszins_cache: dict) -> list:
    """Segmente mit Rest > 0 (Segmente ohne Rest zinsen nicht und brauchen keinen Basiszins)."""
    grenzen = _zeitachse(verzug_beginn, stichtag, [wirksam for wirksam, _b in tilgungen])
    segmente = []
    for von, bis in zip(grenzen, grenzen[1:]):
        rest = _rest_am(brutto, tilgungen, von)
        if rest <= 0:
            continue
        halbjahr = halbjahresbeginn(von)
        if halbjahr not in basiszins_cache:
            basiszins_cache[halbjahr] = basiszins_fuer_halbjahr(von)
        basis = basiszins_cache[halbjahr]
        satz = basis + aufschlag
        tage = (bis - von).days
        segmente.append(VerzugszinsSegment(
            von=von, bis=bis, rest=rest, basiszins=basis, satz=satz, tage=tage,
            zins_exakt=rest * satz * tage / _HUNDERT_365,
        ))
    return segmente


# ---------------------------------------------------------------------------
# Lesezugriffe
# ---------------------------------------------------------------------------

def _lade_hauptforderungen(mietvertrag) -> list:
    from apps.buchhaltung.models import MietSollstellung

    return list(
        MietSollstellung.objects.filter(mietvertrag=mietvertrag, typ=TYP_HAUPTFORDERUNG, storniert_am__isnull=True)
        .order_by('faellig_am', 'periode', 'opos_nr', 'id')
    )


def _lade_tilgungen(sollstellungen, schuldner_typ: str, bundesland: str) -> dict:
    """{sollstellung_id: [(wirksamkeitsdatum, brutto_betrag), ...]} nur aktive Zuordnungen aktiver Zahlungen."""
    from apps.buchhaltung.models import MietZahlungZuordnung

    tilgungen = {ss.id: [] for ss in sollstellungen}
    zuordnungen = (
        MietZahlungZuordnung.objects
        .filter(sollstellung__in=sollstellungen, storniert_am__isnull=True, zahlung__status='aktiv')
        .select_related('zahlung')
    )
    for z in zuordnungen:
        if z.verrechnet_am is not None:
            wirksam = z.verrechnet_am
        else:
            wirksam = wirksamkeitsdatum_tilgung(schuldner_typ, z.zahlung.zahlungsdatum, bundesland)
        tilgungen[z.sollstellung_id].append((wirksam, z.betrag))
    return tilgungen


def _bereits_erhoben(sollstellungen) -> dict:
    """{haupt_sollstellung_id: Σ aktive MietVerzugszins.betrag}"""
    from apps.buchhaltung.models import MietVerzugszins

    zeilen = (
        MietVerzugszins.objects.filter(haupt_sollstellung__in=sollstellungen, storniert_am__isnull=True)
        .values('haupt_sollstellung_id').annotate(summe=Sum('betrag'))
    )
    return {z['haupt_sollstellung_id']: z['summe'] for z in zeilen}


# ---------------------------------------------------------------------------
# Berechnung
# ---------------------------------------------------------------------------

def _zeile_fuer_hauptforderung(ss, verzug_beginn: date, stichtag: date, tilgungen: list, bereits: Decimal,
                               aufschlag: Decimal, basiszins_cache: dict):
    """Zeile einer Hauptforderung oder None, wenn weder Zins entsteht noch bereits Zins erhoben wurde."""
    segmente = []
    if verzug_beginn < stichtag:
        segmente = _berechne_segmente(ss.summe_brutto, verzug_beginn, stichtag, tilgungen, aufschlag, basiszins_cache)
    z_exakt = sum((s.zins_exakt for s in segmente), Decimal('0'))
    z_kum = _auf_cent(z_exakt)
    if z_kum == 0 and bereits == 0:
        return None
    neu = z_kum - bereits
    return VerzugszinsZeile(
        haupt_sollstellung_id=ss.id, opos_nr=ss.opos_nr, periode=ss.periode, faellig_am=ss.faellig_am,
        verzug_ab=verzug_beginn, segmente=tuple(segmente), zins_exakt=z_exakt, zins_kumuliert=z_kum,
        bereits_erhoben=bereits, neu_rechnerisch=neu, betrag=max(neu, _NULL),
    )


def berechne_verzugszinsen_vertrag(mietvertrag, stichtag: date) -> VerzugszinsErgebnis:
    """Berechnet die Verzugszinsen eines Mietvertrags bis ``stichtag`` (exklusiv). Nur Lesezugriffe.

    Harte Fehler (``ValidationError``): ``schuldner_typ`` am Vertrag fehlt, Bundesland am Objekt fehlt/unbekannt
    (``BundeslandFehlt``), Basiszins eines benoetigten Halbjahres fehlt (``BasiszinsFehlt``).
    Rueckgabe siehe ``VerzugszinsErgebnis``; ``erhebbar`` ist False, wenn nichts neu zu erheben ist oder der
    Gesamtbetrag unter der Bagatellgrenze (1,00 EUR) liegt - dann entsteht keine Forderung, und die Zinsen
    laufen im naechsten Lauf kumulativ mit.
    """
    if not isinstance(stichtag, date) or isinstance(stichtag, datetime):
        raise ValidationError('stichtag: ein Datum ist erforderlich.')
    objekt = mietvertrag.einheit.objekt
    schuldner_typ = pruefe_schuldner_typ(mietvertrag.schuldner_typ)
    bundesland = pruefe_bundesland(objekt.bundesland)
    aufschlag = verzugszins_aufschlag(schuldner_typ, objekt.vermieter_unternehmer)

    hauptforderungen = _lade_hauptforderungen(mietvertrag)
    tilgungen = _lade_tilgungen(hauptforderungen, schuldner_typ, bundesland)
    bereits = _bereits_erhoben(hauptforderungen)

    basiszins_cache: dict = {}
    zeilen = []
    for ss in hauptforderungen:
        zeile = _zeile_fuer_hauptforderung(
            ss, verzug_ab(ss.faellig_am, bundesland), stichtag, tilgungen[ss.id],
            bereits.get(ss.id, _NULL), aufschlag, basiszins_cache,
        )
        if zeile is not None:
            zeilen.append(zeile)

    gesamt = sum((z.betrag for z in zeilen), _NULL)
    hinweise = []
    if any(z.neu_rechnerisch < 0 for z in zeilen):
        hinweise.append(HINWEIS_ZINS_NEGATIV)
    erhebbar = gesamt >= BAGATELLE_GRENZE
    if 0 < gesamt < BAGATELLE_GRENZE:
        hinweise.append(HINWEIS_BAGATELLE)
    return VerzugszinsErgebnis(
        mietvertrag_id=mietvertrag.pk, stichtag=stichtag, schuldner_typ=schuldner_typ, aufschlag=aufschlag,
        zeilen=tuple(zeilen), gesamt_neu=gesamt, erhebbar=erhebbar, hinweise=tuple(hinweise),
    )


# ---------------------------------------------------------------------------
# Persistenz (vom Miet-Mahnlauf, 4d-4)
# ---------------------------------------------------------------------------

def _pruefe_ergebnis_aktuell(ergebnis: VerzugszinsErgebnis) -> None:
    """Die beim Berechnen gesehenen Bereits-erhoben-Betraege muessen noch stimmen (kein stilles Doppelt-Erheben)."""
    from apps.buchhaltung.models import MietSollstellung

    ids = [z.haupt_sollstellung_id for z in ergebnis.zeilen]
    aktuell = _bereits_erhoben(MietSollstellung.objects.filter(pk__in=ids))
    for zeile in ergebnis.zeilen:
        if aktuell.get(zeile.haupt_sollstellung_id, _NULL) != zeile.bereits_erhoben:
            raise ValidationError(
                f'Die Verzugszinsen der Forderung {zeile.opos_nr} haben sich seit der Berechnung geändert — '
                'bitte neu berechnen.'
            )


@transaction.atomic
def schreibe_verzugszinsen(mahnung, ergebnis: VerzugszinsErgebnis, user):
    """Legt die Zins-Nebenforderung und je Hauptforderung eine ``MietVerzugszins``-Zeile an.

    INTERN (Aufruf durch den Miet-Mahnlauf, eine Transaktion/ein Savepoint je Vertrag): Betrag der
    Zins-Sollstellung = ``ergebnis.gesamt_neu``, Datum = ``ergebnis.stichtag``. Ist nichts zu erheben
    (``erhebbar`` False: kein Zins oder Bagatelle), passiert nichts und es wird ``None`` zurueckgegeben.
    Sonst Rueckgabe: die Zins-``MietSollstellung``. Keine eigene Transaktionsgrenze noetig (atomic =
    Savepoint im Aufrufer).
    """
    from apps.buchhaltung.models import MietVerzugszins, MietSollstellung
    from apps.personen.models import Mietvertrag

    if not ergebnis.erhebbar or ergebnis.gesamt_neu <= 0:
        return None
    mietvertrag = Mietvertrag.objects.select_related('einheit__objekt').get(pk=ergebnis.mietvertrag_id)
    zins_ss = ss_service.lege_nebenforderung_an(
        mietvertrag, TYP_ZINSEN, ergebnis.gesamt_neu, ergebnis.stichtag, user, mahnung=mahnung,
    )
    # Erst nach lege_nebenforderung_an (sperrt das Personenkonto) auf Aktualitaet pruefen.
    _pruefe_ergebnis_aktuell(ergebnis)
    haupt_ids = {z.haupt_sollstellung_id for z in ergebnis.zeilen if z.betrag > 0}
    gefunden = set(MietSollstellung.objects.filter(
        pk__in=haupt_ids, mietvertrag=mietvertrag, typ=TYP_HAUPTFORDERUNG, storniert_am__isnull=True,
    ).values_list('pk', flat=True))
    if gefunden != haupt_ids:
        raise ValidationError('Eine Hauptforderung des Zinsergebnisses gehört nicht (mehr) zu diesem Mietvertrag.')
    for zeile in ergebnis.zeilen:
        if zeile.betrag <= 0:
            continue
        MietVerzugszins.objects.create(
            zins_sollstellung=zins_ss, haupt_sollstellung_id=zeile.haupt_sollstellung_id,
            berechnet_bis=ergebnis.stichtag, aufschlag=ergebnis.aufschlag,
            zins_kumuliert=zeile.zins_kumuliert, betrag=zeile.betrag, segmente=zeile.segmente_json(),
        )
    return zins_ss


@transaction.atomic
def storniere_verzugszinsen(zins_sollstellung, grund: str, user):
    """Storniert eine Zins-Nebenforderung samt Nachweiszeilen (``MietVerzugszins.storniert_am``).

    Die Sollstellungs-Gegenbuchung (Soll-Methode) laeuft ueber ``storniere_nebenforderung``; dort gilt auch
    die Regel, dass nur bei ``ist_betrag == 0`` storniert wird (sonst zuerst Zuordnung aufheben).
    Danach zaehlen die stornierten Betraege nicht mehr als "bereits erhoben": die Zinsen werden beim
    naechsten Lauf neu berechnet. Rueckgabe: die stornierte Sollstellung.
    """
    from apps.buchhaltung.models import MietVerzugszins
    from apps.konten.models import Personenkonto

    grund = (grund or '').strip()
    if not grund:
        raise ValidationError('Ein Grund ist erforderlich.')
    if zins_sollstellung.typ != TYP_ZINSEN:
        raise ValidationError('Das ist keine Verzugszins-Forderung.')
    # Sperrreihenfolge wie im Zahlungs-Service: Personenkonto zuerst.
    Personenkonto.objects.select_for_update(of=('self',)).filter(pk=zins_sollstellung.personenkonto_id).first()
    ss = ss_service.storniere_nebenforderung(zins_sollstellung, user, grund)
    MietVerzugszins.objects.filter(zins_sollstellung=ss, storniert_am__isnull=True).update(
        storniert_am=timezone.now(),
    )
    return ss
