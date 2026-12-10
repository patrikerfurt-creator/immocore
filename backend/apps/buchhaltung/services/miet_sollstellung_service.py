"""
Miet-Sollstellung (ZH/SEV, Stufe 3c) — Berechnung, Anlage und Storno je Mietvertrag und Monat.

Aufbau (eine Funktion = eine Aufgabe):

* ``berechne_miet_sollstellung``  reine Berechnung (Decimal, kein DB-Zugriff).
* ``plane_miet_sollstellung``     alle Pruefungen + Berechnung + Aufloesung der Konten,
                                  nur lesend. Basis fuer Anlage und Vorschau (Lauf-Service).
* ``legt_miet_sollstellung_an``   schreibt Kopf, Positionen und (Methode 'soll') die Buchungen.
* ``storniere_miet_sollstellung`` Kopf-Storno, bei Methode 'soll' mit Gegenbuchungen.

Buchungslogik (Design Stufe 3, B)
---------------------------------
Methode 'soll' (Objekt umsatzsteuerpflichtig UND versteuerung='soll'): je Position eine
Sachbuchung "Personenkonto an Erloeskonto" (soll_konto=None + personenkonto, Vorbild
``saldovortrag_service``), bei USt-Option zusaetzlich je Position eine Buchung "Personenkonto
an 1776". Steuerfreie Vertraege: nur Erloes, ``steuer_kz='ust_frei_4_12'``, ``ust_satz`` leer.
Methode 'ist': keine Sachbuchung, nur Nebenbuch (Kopf + Positionen). Die Erloesbuchung bei
Zahlung gehoert zu Stufe 4.

Die Sollstellung ist eine Momentaufnahme: Option, Satz, Methode und Monatsbetraege werden
als Snapshot gespeichert und nie nachgezogen.

Zeitfenster: Perioden bis einschliesslich Folgemonat. Fehler und Hinweise werden als
``ValidationError`` gemeldet; ``SollstellungUebersprungen`` (Unterklassen) kennzeichnet
Faelle, die der Lauf als Hinweis und nicht als Fehler fuehrt.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

BA_MIETE = '015'
BA_NKVZ = '016'
BA_STORNO = '098'
KONTO_UST = '1776'
MIETOBJEKT_TYPEN = ('ZH', 'SEV')

_BA_TEXT = {
    BA_MIETE: 'Miete', BA_NKVZ: 'Nebenkostenvorauszahlung',
    # Nebenforderungen (Stufe 4d): heute nur Textschutz, Buchungen entstehen erst in 4d-2.
    '023': 'Mahngebühr', '024': 'Verzugszinsen', '941': 'Rücklastschriftgebühr',
}


def ba_text(ba_nr: str) -> str:
    """Klartext zur Buchungsart-Nr. fuer Buchungstexte; unbekannte Nr. liefert ``BA <nr>`` statt KeyError."""
    return _BA_TEXT.get(ba_nr, f'BA {ba_nr}')
_CENT = Decimal('0.01')
_HUNDERT = Decimal('100')


class SollstellungUebersprungen(ValidationError):
    """Kein Fehler, sondern ein Hinweis: fuer diesen Vertrag und diese Periode wird nichts angelegt."""


class SollstellungBereitsVorhanden(SollstellungUebersprungen):
    """Es existiert bereits eine nicht stornierte Sollstellung fuer (Mietvertrag, Periode)."""

    def __init__(self, sollstellung):
        self.sollstellung = sollstellung
        super().__init__(
            f'Für diesen Vertrag und die Periode {sollstellung.periode:%m/%Y} existiert bereits '
            f'eine Sollstellung (OPOS-Nr. {sollstellung.opos_nr}). Zum Neuanlegen zuerst stornieren.'
        )


class SollstellungNullbetrag(SollstellungUebersprungen):
    """Die Berechnung ergibt 0,00 EUR (keine Miete/NK) — es wird nichts angelegt."""


# ---------------------------------------------------------------------------
# Reine Berechnung
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BerechnetePosition:
    ba_nr: str                      # '015' Miete | '016' Nebenkostenvorauszahlung
    netto: Decimal
    ust_satz: Optional[Decimal]     # None bei steuerfreiem Vertrag
    ust_betrag: Decimal
    brutto: Decimal


@dataclass(frozen=True)
class MietSollstellungBerechnung:
    periode: date
    leistung_von: date
    leistung_bis: date
    tage_anteil: int
    tage_monat: int
    positionen: tuple[BerechnetePosition, ...]
    summe_netto: Decimal
    summe_ust: Decimal
    summe_brutto: Decimal

    @property
    def teilmonat(self) -> bool:
        return self.tage_anteil != self.tage_monat

    def als_dict(self) -> dict:
        """Dict mit Decimal-/date-Werten (die REST-Schicht serialisiert)."""
        return {
            'periode': self.periode,
            'leistung_von': self.leistung_von,
            'leistung_bis': self.leistung_bis,
            'tage_anteil': self.tage_anteil,
            'tage_monat': self.tage_monat,
            'teilmonat': self.teilmonat,
            'positionen': [
                {'ba_nr': p.ba_nr, 'netto': p.netto, 'ust_satz': p.ust_satz,
                 'ust_betrag': p.ust_betrag, 'brutto': p.brutto}
                for p in self.positionen
            ],
            'summe_netto': self.summe_netto,
            'summe_ust': self.summe_ust,
            'summe_brutto': self.summe_brutto,
        }


def _dezimal(wert, name: str) -> Decimal:
    if isinstance(wert, float):
        raise TypeError(f'{name}: float ist nicht erlaubt (Decimal verwenden).')
    return wert if isinstance(wert, Decimal) else Decimal(str(wert))


def _auf_cent(betrag: Decimal) -> Decimal:
    return betrag.quantize(_CENT, rounding=ROUND_HALF_UP)


def monatsende(periode: date) -> date:
    return date(periode.year, periode.month, calendar.monthrange(periode.year, periode.month)[1])


def _position(ba_nr: str, monatsbetrag: Decimal, tage_anteil: int, tage_monat: int,
              option: bool, ust_satz: Decimal) -> Optional[BerechnetePosition]:
    """Eine Position: Netto (ggf. Teilmonat) -> USt je Position gerundet -> Brutto. None bei Netto 0."""
    if tage_anteil == tage_monat:
        netto = _auf_cent(monatsbetrag)
    else:
        netto = _auf_cent(monatsbetrag * Decimal(tage_anteil) / Decimal(tage_monat))
    if netto == 0:
        return None
    if option:
        ust = _auf_cent(netto * ust_satz / _HUNDERT)
        return BerechnetePosition(ba_nr, netto, ust_satz, ust, netto + ust)
    return BerechnetePosition(ba_nr, netto, None, Decimal('0.00'), netto)


def berechne_miet_sollstellung(
    kaltmiete_monat, nk_monat, ust_satz, umsatzsteuer_option: bool,
    periode: date, beginn: date, ende: Optional[date],
) -> MietSollstellungBerechnung:
    """Reine Berechnung einer Miet-Sollstellung (kein DB-Zugriff, Decimal, kein float).

    Regeln (Design D/E):

    * Netto fuehrend: Bei ``umsatzsteuer_option=True`` gelten die Vertragsbetraege als NETTO,
      die USt kommt obendrauf. Steuerfrei (Option False): netto = brutto, USt 0.
    * Teilmonat kalendertaggenau (Beginn nach dem Monatsersten oder Ende vor dem Monatsletzten):
      ``netto = monatsbetrag * tage_anteil / tage_monat``, Cent-Rundung ROUND_HALF_UP.
    * USt je Position = ``netto * ust_satz / 100`` (ROUND_HALF_UP), brutto = netto + USt;
      die Kopfsummen sind die Summen der Positionen (keine Rundung auf Summenebene).
    * Position 015 (Miete) und 016 (NK); eine Position mit Netto 0 entfaellt.
    * Betraege nur >= 0. Option=True mit ust_satz=0 ist fachlich zu klaeren -> ValidationError.

    ``periode`` muss ein Monatserster sein. Ergibt die Rechnung 0,00 EUR, wird ein Ergebnis mit
    leerer Positionsliste geliefert (die Anlage meldet das als ``SollstellungNullbetrag``).
    """
    kaltmiete_monat = _dezimal(kaltmiete_monat, 'kaltmiete_monat')
    nk_monat = _dezimal(nk_monat, 'nk_monat')
    ust_satz = _dezimal(ust_satz, 'ust_satz')
    if periode.day != 1:
        raise ValidationError('Die Periode muss ein Monatserster sein.')
    if kaltmiete_monat < 0 or nk_monat < 0:
        raise ValidationError('Kaltmiete und Nebenkostenvorauszahlung dürfen nicht negativ sein.')
    if umsatzsteuer_option and ust_satz == 0:
        raise ValidationError(
            'Der Vertrag hat eine Umsatzsteuer-Option, aber einen Umsatzsteuersatz von 0 %. '
            'Bitte fachlich klären (steuerfrei ohne Option oder Satz > 0), bevor eine '
            'Sollstellung erzeugt wird.'
        )
    if not (0 <= ust_satz <= 100):
        raise ValidationError('Der Umsatzsteuersatz muss zwischen 0 und 100 liegen.')

    ultimo = monatsende(periode)
    von = max(beginn, periode)
    bis = ultimo if ende is None else min(ende, ultimo)
    if von > bis:
        raise ValidationError(
            f'Der Vertrag (Beginn {beginn:%d.%m.%Y}'
            + (f', Ende {ende:%d.%m.%Y}' if ende else '')
            + f') deckt die Periode {periode:%m/%Y} nicht ab.'
        )
    tage_monat = ultimo.day
    tage_anteil = (bis - von).days + 1

    positionen = tuple(
        p for p in (
            _position(BA_MIETE, kaltmiete_monat, tage_anteil, tage_monat, umsatzsteuer_option, ust_satz),
            _position(BA_NKVZ, nk_monat, tage_anteil, tage_monat, umsatzsteuer_option, ust_satz),
        ) if p is not None
    )
    return MietSollstellungBerechnung(
        periode=periode, leistung_von=von, leistung_bis=bis,
        tage_anteil=tage_anteil, tage_monat=tage_monat,
        positionen=positionen,
        summe_netto=sum((p.netto for p in positionen), Decimal('0.00')),
        summe_ust=sum((p.ust_betrag for p in positionen), Decimal('0.00')),
        summe_brutto=sum((p.brutto for p in positionen), Decimal('0.00')),
    )


# ---------------------------------------------------------------------------
# Planung (nur lesend): Pruefungen + Berechnung + Kontenaufloesung
# ---------------------------------------------------------------------------

@dataclass
class MietSollstellungPlan:
    """Ergebnis von ``plane_miet_sollstellung`` — alles, was die Anlage zum Schreiben braucht."""
    mietvertrag: object
    objekt: object
    personenkonto: object
    wirtschaftsjahr: object
    periode: date
    berechnung: MietSollstellungBerechnung
    buchungsmethode: str                       # 'soll' | 'ist'
    kaltmiete_monat: Decimal
    nk_monat: Decimal
    ust_konto: Optional[object]                # Konto 1776 (nur bei Option)
    positionen: list = field(default_factory=list)   # [(BerechnetePosition, Buchungsart, Erloeskonto)]

    @property
    def faellig_am(self) -> date:
        """Monatserster; bei Teilbeginn der Vertragsbeginn."""
        return self.berechnung.leistung_von if self.mietvertrag.beginn > self.periode else self.periode


def _heute() -> date:
    """Heutiges Datum (eigene Funktion, damit Tests das Zeitfenster kontrolliert verschieben koennen)."""
    return timezone.localdate()


def _naechster_monatserster(tag: date) -> date:
    return date(tag.year + (tag.month == 12), tag.month % 12 + 1, 1)


def pruefe_objektnummer_fuer_opos(objekt) -> None:
    """Vorabvalidierung: OPOS-Nummern bestehen aus 6 Ziffern Objektnummer + 8 Ziffern Laufnummer + Pruefziffer."""
    nr = str(objekt.objektnummer or '')
    if not (nr.isascii() and nr.isdigit() and len(nr) <= 6):
        raise ValidationError(
            f'Objektnummer muss numerisch sein (höchstens 6 Ziffern), um OPOS-Nummern zu vergeben '
            f'— aktuell „{nr}“. Bitte die Objektnummer korrigieren.'
        )


def pruefe_periode_fuer_objekt(objekt, periode: date):
    """Objektweite Pruefungen einer Periode; liefert das (offene) Wirtschaftsjahr der Periode.

    Monatserster, ZH/SEV, Zeitfenster (hoechstens Folgemonat), Objektnummer numerisch,
    Wirtschaftsjahr der Periode vorhanden und nicht abgeschlossen.
    """
    from apps.objekte.models import Wirtschaftsjahr

    if periode.day != 1:
        raise ValidationError('Die Periode muss ein Monatserster sein.')
    if objekt.objekt_typ not in MIETOBJEKT_TYPEN:
        raise ValidationError('Miet-Sollstellungen gibt es nur für ZH- und SEV-Objekte (nicht für WEG).')
    if periode > _naechster_monatserster(_heute()):
        raise ValidationError(
            f'Die Periode {periode:%m/%Y} liegt zu weit in der Zukunft '
            '(erlaubt bis einschließlich Folgemonat).'
        )
    pruefe_objektnummer_fuer_opos(objekt)
    wj = Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=periode.year).first()
    if wj is None:
        raise ValidationError(f'Für das Objekt existiert kein Wirtschaftsjahr {periode.year}.')
    if wj.status != 'offen':
        raise ValidationError(
            f'Das Wirtschaftsjahr {periode.year} ist abgeschlossen — es kann keine Sollstellung '
            'in dieses Jahr gestellt werden.'
        )
    return wj


def _konto_im_wj(wj, kontonummer: str, bezeichnung: str):
    """Strikte Aufloesung im Kontensatz genau dieses Wirtschaftsjahres; fehlt es, harter Fehler."""
    from apps.konten.models import Konto
    konto = Konto.objects.filter(wirtschaftsjahr=wj, kontonummer=kontonummer).first()
    if konto is None:
        raise ValidationError(
            f'Konto {kontonummer} ({bezeichnung}) fehlt im Wirtschaftsjahr {wj.jahr}. '
            'Bitte den Kontenrahmen Miete nachziehen (Management-Command kontenrahmen_miete_nachziehen).'
        )
    return konto


def _pruefe_staffeln_monatserster(mietvertrag, periode: date) -> None:
    """Staffelwechsel mitten in der Periode werden nicht abgebildet — keine stille Rechnung."""
    ultimo = monatsende(periode)
    for stufe in mietvertrag.staffeln.all():
        if periode <= stufe.gueltig_ab <= ultimo and stufe.gueltig_ab.day != 1:
            raise ValidationError(
                f'Staffel ab {stufe.gueltig_ab:%d.%m.%Y}: Der Stufenbeginn ist kein Monatserster '
                '(Bestandsdaten). Staffelwechsel mitten im Monat werden nicht unterstützt — '
                'bitte die Staffel korrigieren.'
            )


def plane_miet_sollstellung(mietvertrag, periode: date) -> MietSollstellungPlan:
    """Prueft und berechnet eine Miet-Sollstellung, ohne etwas zu schreiben.

    Wirft ``ValidationError`` (Fehler) bzw. ``SollstellungUebersprungen`` (Hinweis, z. B. bereits
    vorhanden / 0,00 EUR). Geprueft werden u. a.: Monatserster, ZH/SEV, Vertrag deckt die Periode ab,
    keine bestehende nicht stornierte Sollstellung, Zeitfenster, numerische Objektnummer,
    Mieterkonto vorhanden, USt-Gate, Wirtschaftsjahr vorhanden und offen, Staffeln auf Monatsersten,
    Erloeskonten (41500/41600, bei Option 1776) im Kontensatz des Wirtschaftsjahres der Periode.
    """
    from apps.buchhaltung.models import Buchungsart, MietSollstellung
    from apps.konten.models import Personenkonto

    if periode.day != 1:
        raise ValidationError('Die Periode muss ein Monatserster sein.')
    objekt = mietvertrag.einheit.objekt
    ultimo = monatsende(periode)
    if mietvertrag.beginn > ultimo or (mietvertrag.ende is not None and mietvertrag.ende < periode):
        raise ValidationError(
            f'Der Vertrag {mietvertrag.vertragsnummer} deckt die Periode {periode:%m/%Y} nicht ab.'
        )
    vorhanden = MietSollstellung.objects.filter(
        mietvertrag=mietvertrag, periode=periode, storniert_am__isnull=True, typ='miete',
    ).first()
    if vorhanden is not None:
        raise SollstellungBereitsVorhanden(vorhanden)

    wj = pruefe_periode_fuer_objekt(objekt, periode)

    if mietvertrag.umsatzsteuer_option and not objekt.umsatzsteuer_pflichtig:
        raise ValidationError(
            'Der Vertrag hat eine Umsatzsteuer-Option, das Objekt ist aber „ohne Steuer“ — '
            'bitte fachlich klären.'
        )
    personenkonto = Personenkonto.objects.filter(mietvertrag=mietvertrag).first()
    if personenkonto is None:
        raise ValidationError(
            f'Für den Vertrag {mietvertrag.vertragsnummer} existiert kein Mieterkonto '
            '(Management-Command mieterkonten_nachziehen).'
        )
    _pruefe_staffeln_monatserster(mietvertrag, periode)

    kaltmiete_monat = mietvertrag.kaltmiete_am(periode)
    nk_monat = mietvertrag.nebenkosten_vorauszahlung
    berechnung = berechne_miet_sollstellung(
        kaltmiete_monat, nk_monat, mietvertrag.ust_satz, mietvertrag.umsatzsteuer_option,
        periode, mietvertrag.beginn, mietvertrag.ende,
    )
    if berechnung.summe_brutto <= 0:
        raise SollstellungNullbetrag(
            f'Die Sollstellung für {periode:%m/%Y} ergibt 0,00 € (keine Miete/Nebenkosten) '
            '— es wird nichts angelegt.'
        )

    aufgeloest = []
    for pos in berechnung.positionen:
        ba = Buchungsart.objects.filter(nr=pos.ba_nr).first()
        if ba is None:
            raise ValidationError(f'Buchungsart {pos.ba_nr} fehlt (Datenmigration Stufe 3a nicht gelaufen?).')
        if not ba.erloeskonto_default_nr:
            raise ValidationError(f'Für Buchungsart {pos.ba_nr} ist kein Standard-Erlöskonto hinterlegt.')
        erloeskonto = _konto_im_wj(
            wj, ba.erloeskonto_default_nr, f'Erlöse {ba_text(pos.ba_nr)}',
        )
        aufgeloest.append((pos, ba, erloeskonto))
    ust_konto = (
        _konto_im_wj(wj, KONTO_UST, 'Umsatzsteuer (Verbindlichkeit)')
        if mietvertrag.umsatzsteuer_option else None
    )

    methode = 'soll' if (objekt.umsatzsteuer_pflichtig and objekt.versteuerung == 'soll') else 'ist'
    return MietSollstellungPlan(
        mietvertrag=mietvertrag, objekt=objekt, personenkonto=personenkonto, wirtschaftsjahr=wj,
        periode=periode, berechnung=berechnung, buchungsmethode=methode,
        kaltmiete_monat=kaltmiete_monat, nk_monat=nk_monat, ust_konto=ust_konto,
        positionen=aufgeloest,
    )


# ---------------------------------------------------------------------------
# Anlage
# ---------------------------------------------------------------------------

def _satz_text(satz: Decimal) -> str:
    return f'{satz.normalize():f}'


def _buchungen_zur_sollstellung(ss, plan: MietSollstellungPlan, user) -> list:
    """Sachbuchungen der Soll-Methode: je Position Erloes (netto) und ggf. eigene USt-Buchung."""
    from apps.buchhaltung.models import Buchung

    buchungen = []
    monat = f'{plan.periode:%m/%Y}'
    vertragsnr = plan.mietvertrag.vertragsnummer
    von = plan.berechnung.leistung_von

    def buche(betrag, ba, haben_konto, text, steuer_kz, ust_satz):
        return Buchung.objects.create(
            objekt=plan.objekt, buchungsart=ba, betrag=betrag,
            soll_konto=None, haben_konto=haben_konto, personenkonto=plan.personenkonto,
            belegnr=ss.opos_nr, buchungsdatum=von, belegdatum=von,
            buchungstext=text, wirtschaftsjahr=plan.wirtschaftsjahr,
            status='festgeschrieben', erstellt_von=user,
            miet_sollstellung=ss, steuer_kz=steuer_kz, ust_satz=ust_satz,
        )

    for pos, ba, erloeskonto in plan.positionen:
        text = f'{ba_text(pos.ba_nr)} {monat} {vertragsnr}'
        if plan.mietvertrag.umsatzsteuer_option:
            kz, satz = 'ust_pflichtig', pos.ust_satz
        else:
            kz, satz = 'ust_frei_4_12', None
        buchungen.append(buche(pos.netto, ba, erloeskonto, text, kz, satz))
        if plan.mietvertrag.umsatzsteuer_option and pos.ust_betrag > 0:
            buchungen.append(buche(
                pos.ust_betrag, ba, plan.ust_konto,
                f'{text} — USt {_satz_text(pos.ust_satz)} %', kz, satz,
            ))
    return buchungen


@transaction.atomic
def legt_miet_sollstellung_an(mietvertrag, periode: date, user=None, lauf=None):
    """Legt die Miet-Sollstellung (Kopf + Positionen [+ Buchungen]) fuer einen Vertrag und Monat an.

    ``periode``: Monatserster. ``user``: Ersteller (Pflicht; fehlt er, wird ``lauf.erstellt_von``
    genommen). ``lauf``: optionaler ``MietSollstellungslauf``.

    Idempotent: existiert fuer (Vertrag, Periode) schon eine nicht stornierte Sollstellung, wird
    ``SollstellungBereitsVorhanden`` (Unterklasse von ``ValidationError``) geworfen — mit der
    vorhandenen Sollstellung in ``.sollstellung``. Nach einem Storno ist eine Neuanlage moeglich.
    Alle anderen Pruefungen siehe ``plane_miet_sollstellung``; jede Verletzung ist ein
    ``ValidationError`` und hinterlaesst nichts (atomar, kein Teilzustand).

    Rueckgabe: die angelegte ``MietSollstellung``.
    """
    from apps.buchhaltung.models import MietSollstellung, MietSollstellungPosition
    from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr
    from apps.personen.models import Mietvertrag

    if user is None and lauf is not None:
        user = lauf.erstellt_von
    if user is None:
        raise ValidationError('Für die Sollstellung ist ein Benutzer (Ersteller) erforderlich.')

    # Zeilensperre auf dem Vertrag: serialisiert parallele Anlagen und liefert den frischen Stand.
    mietvertrag = (
        Mietvertrag.objects.select_for_update(of=('self',))
        .select_related('einheit__objekt').get(pk=mietvertrag.pk)
    )
    plan = plane_miet_sollstellung(mietvertrag, periode)
    b = plan.berechnung

    ss = MietSollstellung.objects.create(
        objekt=plan.objekt, mietvertrag=mietvertrag, personenkonto=plan.personenkonto, lauf=lauf,
        typ='miete', periode=periode,
        leistung_von=b.leistung_von, leistung_bis=b.leistung_bis,
        tage_anteil=b.tage_anteil, tage_monat=b.tage_monat,
        faellig_am=plan.faellig_am, opos_nr=naechste_opos_nr(plan.objekt),
        umsatzsteuer_option=mietvertrag.umsatzsteuer_option, ust_satz=mietvertrag.ust_satz,
        objekt_ust_pflichtig=plan.objekt.umsatzsteuer_pflichtig,
        versteuerung_objekt=plan.objekt.versteuerung, buchungsmethode=plan.buchungsmethode,
        kaltmiete_monat=plan.kaltmiete_monat, nk_monat=plan.nk_monat,
        summe_netto=b.summe_netto, summe_ust=b.summe_ust, summe_brutto=b.summe_brutto,
        ist_betrag=Decimal('0.00'), status_cached='offen', erstellt_von=user,
    )
    for pos, ba, erloeskonto in plan.positionen:
        MietSollstellungPosition.objects.create(
            sollstellung=ss, ba=ba, erloeskonto=erloeskonto,
            ust_konto=plan.ust_konto if mietvertrag.umsatzsteuer_option else None,
            netto=pos.netto, ust_satz=pos.ust_satz, ust_betrag=pos.ust_betrag, brutto=pos.brutto,
        )
    if plan.buchungsmethode == 'soll':
        _buchungen_zur_sollstellung(ss, plan, user)
    return ss


# ---------------------------------------------------------------------------
# Storno
# ---------------------------------------------------------------------------

def _wirtschaftsjahr_fuer_storno(objekt, datum: date):
    from apps.objekte.models import Wirtschaftsjahr
    wj = Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=datum.year).first()
    if wj is None:
        raise ValidationError(f'Für das Objekt existiert kein Wirtschaftsjahr {datum.year} (Stornodatum {datum:%d.%m.%Y}).')
    if wj.status != 'offen':
        raise ValidationError(f'Das Wirtschaftsjahr {datum.year} ist abgeschlossen — das Storno kann nicht gebucht werden.')
    return wj


def _gegenbuchungen(ss, user, storno_datum_heute: date) -> list:
    """Je Originalbuchung der Sollstellung eine Gegenbuchung mit vertauschten Beinen.

    Datum = max(Original-Buchungsdatum, heute); Konten werden strikt im Kontensatz des
    Wirtschaftsjahres des Stornodatums aufgeloest (fehlt eines: harter Fehler).
    """
    from apps.buchhaltung.models import Buchung, Buchungsart

    originale = list(
        Buchung.objects.filter(miet_sollstellung=ss, storno_von__isnull=True)
        .select_related('soll_konto', 'haben_konto', 'buchungsart')
        .order_by('erstellt_am', 'id')
    )
    if not originale:
        return []
    # Guard (N2): Zahlungsbuchungen duerfen nie an einer Sollstellung haengen. Traegt eine
    # Buchung beide FKs, ist der Bestand inkonsistent -> hart abbrechen statt mitdrehen.
    if any(orig.miet_zahlung_id for orig in originale):
        raise ValidationError(
            'Inkonsistente Buchung: eine Buchung trägt Miet-Sollstellung und Mietzahlung zugleich — '
            'das Storno der Sollstellung wird abgebrochen.'
        )
    ba_sto = Buchungsart.objects.filter(nr=BA_STORNO).first()
    if ba_sto is None:
        raise ValidationError(f'Buchungsart {BA_STORNO} (Storno) fehlt (Datenmigration Stufe 3a nicht gelaufen?).')

    gegen = []
    for orig in originale:
        datum = max(orig.buchungsdatum, storno_datum_heute)
        wj = _wirtschaftsjahr_fuer_storno(orig.objekt, datum)

        def spiegel(konto):
            if konto is None:
                return None
            return _konto_im_wj(wj, konto.kontonummer, konto.kontoname)

        gegen.append(Buchung.objects.create(
            objekt=orig.objekt, buchungsart=ba_sto, betrag=orig.betrag,
            soll_konto=spiegel(orig.haben_konto), haben_konto=spiegel(orig.soll_konto),
            personenkonto=orig.personenkonto,
            belegnr=orig.belegnr, buchungsdatum=datum, belegdatum=datum,
            buchungstext=f'Storno: {orig.buchungstext}',
            wirtschaftsjahr=wj, status='festgeschrieben', erstellt_von=user,
            storno_von=orig, miet_sollstellung=ss,
            steuer_kz=orig.steuer_kz, ust_satz=orig.ust_satz,
        ))
    return gegen


@transaction.atomic
def storniere_miet_sollstellung(sollstellung, user, grund: str = ''):
    """Storniert eine Miet-Sollstellung (nur wenn ``ist_betrag == 0`` und noch nicht storniert).

    Setzt ``storniert_am/_von/_grund`` und ``status_cached='storniert'``. Bei Methode 'soll'
    entsteht je Originalbuchung eine Gegenbuchung (Beine vertauscht, BA 098 STO, ``storno_von``
    = Original, gleiche ``miet_sollstellung``, Steuerschluessel uebernommen, Datum =
    max(Originaldatum, heute), festgeschrieben). Originalbuchungen bleiben unveraendert, nichts
    wird geloescht. Nach dem Storno ist fuer (Vertrag, Periode) eine Neuanlage moeglich.

    Die Gegenbuchungen tragen ``miet_sollstellung`` und zaehlen deshalb in der Debitorensicht
    nicht als Zahlung (siehe ``personenkonto_service``). Rueckgabe: die stornierte Sollstellung.
    """
    from apps.buchhaltung.models import MietSollstellung

    ss = MietSollstellung.objects.select_for_update().get(pk=sollstellung.pk)
    if ss.storniert_am is not None:
        raise ValidationError('Die Sollstellung ist bereits storniert.')
    if ss.ist_betrag != 0:
        raise ValidationError(
            f'Die Sollstellung kann nicht storniert werden — es sind bereits {ss.ist_betrag} € '
            'Zahlungen zugeordnet. Zuerst am Mieterkonto die Zuordnung aufheben oder die Zahlung stornieren.'
        )
    if ss.buchungsmethode == 'soll':
        _gegenbuchungen(ss, user, _heute())
    ss.storniert_am = timezone.now()
    ss.storniert_von = user
    ss.storniert_grund = grund or ''
    ss.status_cached = 'storniert'
    ss.save(update_fields=['storniert_am', 'storniert_von', 'storniert_grund', 'status_cached'])
    # Die vom Aufrufer uebergebene Instanz auf den neuen Stand bringen.
    for feld in ('storniert_am', 'storniert_von', 'storniert_grund', 'status_cached'):
        setattr(sollstellung, feld, getattr(ss, feld))
    return ss


def pruefe_buchung_manuell_aenderbar(buchung) -> None:
    """Buchungen einer Miet-Sollstellung bzw. Mietzahlung duerfen nicht manuell geaendert/geloescht werden.

    Sollstellungsbuchungen entstehen und verschwinden nur mit der Sollstellung (Storno erzeugt
    Gegenbuchungen), Zahlungsbuchungen nur ueber das Storno der Zahlung am Mieterkonto.
    Wirft ``ValidationError``; alle anderen Buchungen (WEG) bleiben unberuehrt.
    """
    if getattr(buchung, 'miet_sollstellung_id', None):
        raise ValidationError(
            'Buchungen einer Miet-Sollstellung können nicht geändert oder gelöscht werden — '
            'nur über das Storno der Sollstellung.'
        )
    pruefe_buchung_nicht_miet_zahlung(buchung)


MSG_BUCHUNG_MIET_ZAHLUNG_GESPERRT = (
    'Buchungen einer Mietzahlung können nur über das Storno der Zahlung am Mieterkonto geändert werden.'
)


def pruefe_buchung_nicht_miet_zahlung(buchung) -> None:
    """Lehnt Buchungen mit ``miet_zahlung`` ab (generischer Storno, neu_buchen, PUT/PATCH/DELETE)."""
    if getattr(buchung, 'miet_zahlung_id', None):
        raise ValidationError(MSG_BUCHUNG_MIET_ZAHLUNG_GESPERRT)
