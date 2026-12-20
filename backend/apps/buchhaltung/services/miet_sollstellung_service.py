"""
Miet-Sollstellung (ZH/SEV, Stufe 3c) — Berechnung, Anlage und Storno je Mietvertrag und Monat.

Aufbau (eine Funktion = eine Aufgabe):

* ``berechne_miet_sollstellung``  reine Berechnung (Decimal, kein DB-Zugriff).
* ``plane_miet_sollstellung``     alle Pruefungen + Berechnung + Aufloesung der Konten,
                                  nur lesend. Basis fuer Anlage und Vorschau (Lauf-Service).
* ``legt_miet_sollstellung_an``   schreibt Kopf, Positionen und (Methode 'soll') die Buchungen.
* ``storniere_miet_sollstellung`` Kopf-Storno, bei Methode 'soll' mit Gegenbuchungen.
* ``lege_nebenforderung_an``      intern (Stufe 4d-2): Mahngebuehr, Verzugszinsen, Weiterbelastung
                                  der Ruecklastschriftgebuehr als MietSollstellung eigenen Typs.
* ``storniere_nebenforderung``    Storno einer Nebenforderung (einziger Weg ausser dem Mahnungs-Storno).

Buchungslogik (Design Stufe 3, B)
---------------------------------
Methode 'soll' (Objekt umsatzsteuerpflichtig UND versteuerung='soll'): je Position eine
Sachbuchung "Personenkonto an Erloeskonto" (soll_konto=None + personenkonto, Vorbild
``saldovortrag_service``), bei USt-Option zusaetzlich je Position eine Buchung "Personenkonto
an 1776". Steuerfreie Vertraege: nur Erloes, ``steuer_kz='ust_frei_4_12'``, ``ust_satz`` leer.
Methode 'ist': keine Sachbuchung, nur Nebenbuch (Kopf + Positionen). Die Erloesbuchung bei
Zahlung gehoert zu Stufe 4.

Nebenforderungen (Stufe 4d-2, Design 4): typ 'mahngebuehr' (BA 023, Konto 41940), 'verzugszinsen'
(BA 024, Konto 49800), 'ruecklastschriftgebuehr' (BA 941, Konto 41941). Immer ohne USt, Steuerschluessel
``nicht_steuerbar`` (Schadensersatz bzw. Gebuehr, ``ust_satz`` leer). Soll-Methode: Buchung bei Entstehung
"Personenkonto an Ertragskonto"; Ist-Methode: erst bei Zahlung (Teilbuchung im Zahlungs-Service). Die
Konten werden ueber die Konstanten unten strikt im Wirtschaftsjahr aufgeloest, NICHT ueber
``Buchungsart.erloeskonto_default_nr`` (023/024 benutzt der WEG-Mahnlauf, Bestands-BAs bleiben unveraendert).
Stufe 5 (USt-Voranmeldung) ignoriert ``nicht_steuerbar``.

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

# Nebenforderungen des Mieters (Stufe 4d-2)
TYP_MIETE = 'miete'
TYP_SALDOVORTRAG = 'saldovortrag'    # Altbestand-Vortrag (Stufe 4f-4a); KEINE Nebenforderung
TYP_BK_ABRECHNUNG = 'bk_abrechnung'  # Nachzahlung aus der BK-Abrechnung Mieter (Stufe 6c); KEINE Nebenforderung, nur ueber den Storno der Abrechnung stornierbar
NEBENFORDERUNG_TYPEN = ('mahngebuehr', 'verzugszinsen', 'ruecklastschriftgebuehr')
NEBENFORDERUNG_BA = {'mahngebuehr': '023', 'verzugszinsen': '024', 'ruecklastschriftgebuehr': '941'}
NEBENFORDERUNG_KONTO = {'mahngebuehr': '41940', 'verzugszinsen': '49800', 'ruecklastschriftgebuehr': '41941'}
STEUER_KZ_NICHT_STEUERBAR = 'nicht_steuerbar'

_BA_TEXT = {
    BA_MIETE: 'Miete', BA_NKVZ: 'Nebenkostenvorauszahlung',
    # Nebenforderungen (Stufe 4d-2).
    '023': 'Mahngebühr', '024': 'Verzugszinsen', '941': 'Rücklastschriftgebühr',
    # Betriebskostenabrechnung Mieter (Stufe 6c-1).
    '017': 'BK-Nachzahlung', '018': 'BK-Erstattung',
    # Guthaben-Auszahlung an Mieter (Stufe GA-1).
    '019': 'Guthaben-Auszahlung',
}


def ist_nebenforderung(ss) -> bool:
    """True bei Mahngebuehr, Verzugszinsen und Ruecklastschriftgebuehr.

    Der Saldovortrag (typ 'saldovortrag', Stufe 4f-4a) ist weder Miete noch Nebenforderung: er ist
    ueber den normalen Storno (REST) stornierbar, wird aber nicht gemahnt/verzinst.
    """
    return ss.typ in NEBENFORDERUNG_TYPEN


def ist_saldovortrag(ss) -> bool:
    return ss.typ == TYP_SALDOVORTRAG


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


def buchungsmethode_des_objekts(objekt) -> str:
    """'soll' (Objekt umsatzsteuerpflichtig UND Sollversteuerung), sonst 'ist' (Objektregel, § 7.6)."""
    return 'soll' if (objekt.umsatzsteuer_pflichtig and objekt.versteuerung == 'soll') else 'ist'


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

    vortrag = MietSollstellung.objects.filter(
        mietvertrag=mietvertrag, typ=TYP_SALDOVORTRAG, storniert_am__isnull=True, periode__gt=periode,
    ).first()
    if vortrag is not None:
        raise ValidationError(
            f'Für diesen Vertrag besteht ein Saldovortrag zum {vortrag.periode:%d.%m.%Y} (OPOS {vortrag.opos_nr}) '
            f'— Perioden vor diesem Stichtag ({periode:%m/%Y}) werden nicht mehr gestellt. '
            'Zum Ändern zuerst den Saldovortrag stornieren.'
        )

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

    if any(pos.ba_nr == BA_NKVZ for pos in berechnung.positionen):
        # Guard (6c-2): fuer einen Monat im Zeitraum einer verbuchten BK-Abrechnung wird keine Vorauszahlung mehr gestellt (sie steckt im Ergebnis).
        from apps.buchhaltung.services.bk_verbuchung_service import pruefe_vz_anlage_erlaubt
        pruefe_vz_anlage_erlaubt(mietvertrag.pk, periode)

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

    methode = buchungsmethode_des_objekts(objekt)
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


def _sperre_objekt_des_vertrags(mietvertrag_id) -> None:
    """Sperrt die Objektzeile des Vertrags (FOR NO KEY UPDATE; kollidiert nicht mit den Fremdschluessel-Pruefungen paralleler Buchungen)."""
    from apps.objekte.models import Objekt
    from apps.personen.models import Mietvertrag

    objekt_id = Mietvertrag.objects.values_list('einheit__objekt_id', flat=True).get(pk=mietvertrag_id)
    Objekt.objects.select_for_update(no_key=True).get(pk=objekt_id)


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

    # Objektzeile (FOR NO KEY UPDATE) ZUERST (6c-2): gleiche Sperrrichtung wie die Zahlung und das Verbuchen der BK-Abrechnung (Objekt -> Personenkonto ->
    # Sollstellungen); so prueft der Vorauszahlungs-Guard (``pruefe_vz_anlage_erlaubt``) nie gegen ein gleichzeitig laufendes Verbuchen. Der Mietlauf
    # haelt vorher nur die Lauf-Zeile; das Verbuchen sperrt den Lauf nie (keine Gegenrichtung).
    _sperre_objekt_des_vertrags(mietvertrag.pk)
    # Zeilensperre auf dem Vertrag: serialisiert parallele Anlagen und liefert den frischen Stand. FOR NO KEY UPDATE (Stufe 4f-8b):
    # ein volles FOR UPDATE blockiert die Fremdschluessel-Zugriffe (FOR KEY SHARE) einer parallelen Zahlung auf den Vertrag, waehrend
    # diese Anlage ihrerseits auf das von der Zahlung gesperrte Personenkonto wartet -> Deadlock (im Mehr-Thread-Test nachgewiesen).
    mietvertrag = (
        Mietvertrag.objects.select_for_update(of=('self',), no_key=True)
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
# Nebenforderungen (Stufe 4d-2) — intern, kein oeffentlicher Endpunkt
# ---------------------------------------------------------------------------

def _nebenforderung_betrag(betrag) -> Decimal:
    """Decimal > 0 mit hoechstens zwei Nachkommastellen; float ist verboten."""
    try:
        betrag = _dezimal(betrag, 'betrag')
        if not betrag.is_finite() or betrag != _auf_cent(betrag):
            raise ValidationError('betrag: Beträge dürfen höchstens zwei Nachkommastellen haben.')
    except ArithmeticError:     # z.B. 'abc', '1e400'
        raise ValidationError('betrag: kein gültiger Betrag.')
    if betrag <= 0:
        raise ValidationError('Der Betrag einer Nebenforderung muss größer als 0 sein.')
    return betrag


def _pruefe_nebenforderung_bezug(typ: str, personenkonto, mietvertrag, mahnung, bezug_zahlung) -> None:
    """Bezug je Typ (wie die Check-Constraints, aber mit lesbarer Meldung) und Zugehoerigkeit zum Mieter."""
    if typ == 'ruecklastschriftgebuehr':
        if bezug_zahlung is None or mahnung is not None:
            raise ValidationError('Eine Rücklastschriftgebühr braucht die zurückgegebene Zahlung (und keine Mahnung).')
        if bezug_zahlung.mietvertrag_id != mietvertrag.pk:
            raise ValidationError('Die Zahlung gehört nicht zu diesem Mietvertrag.')
        return
    if mahnung is None or bezug_zahlung is not None:
        raise ValidationError('Mahngebühr und Verzugszinsen brauchen die auslösende Mahnung (und keine Zahlung).')
    if mahnung.personenkonto_id != personenkonto.pk:
        raise ValidationError('Die Mahnung gehört nicht zum Mieterkonto dieses Mietvertrags.')


def _buche_nebenforderung_soll(ss, ba, konto, wj, mietvertrag, personenkonto, objekt, user):
    """Soll-Methode: bei Entstehung "Personenkonto an Ertragskonto" (steuer_kz nicht_steuerbar, ust_satz leer)."""
    from apps.buchhaltung.models import Buchung

    return Buchung.objects.create(
        objekt=objekt, buchungsart=ba, betrag=ss.summe_brutto,
        soll_konto=None, haben_konto=konto, personenkonto=personenkonto,
        belegnr=ss.opos_nr, buchungsdatum=ss.faellig_am, belegdatum=ss.faellig_am,
        buchungstext=nebenforderung_text(ss.typ, ss.faellig_am, mietvertrag.vertragsnummer),
        wirtschaftsjahr=wj, status='festgeschrieben', erstellt_von=user,
        miet_sollstellung=ss, steuer_kz=STEUER_KZ_NICHT_STEUERBAR, ust_satz=None,
    )


def saldovortrag_text(datum: date, vertragsnr: str = '') -> str:
    """Text eines Saldovortrags, z. B. 'Saldovortrag zum 01.01.2027 V-1'."""
    return f'Saldovortrag zum {datum:%d.%m.%Y} {vertragsnr}'.strip()


def bk_nachzahlung_text(datum: date, vertragsnr: str = '') -> str:
    """Kurztext einer BK-Nachzahlung mit Abrechnungsdatum, z. B. 'BK-Nachzahlung 15.01.2028 V-1' (Kontoauszug, Mahn-Info, OP-Liste)."""
    return f'{ba_text(BA_BK_NACHZAHLUNG)} {datum:%d.%m.%Y} {vertragsnr}'.strip()


def nebenforderung_text(typ: str, datum: date, vertragsnr: str = '') -> str:
    """Text einer Nebenforderung mit Entstehungsdatum (statt Periode), z. B. 'Mahngebühr 14.06.2027 V-1'.

    Fuer typ 'saldovortrag' (4f-4a, kein KeyError) der Text des Saldovortrags, fuer typ 'bk_abrechnung' (6c-4, kein KeyError) der Text der BK-Nachzahlung.
    """
    if typ == TYP_SALDOVORTRAG:
        return saldovortrag_text(datum, vertragsnr)
    if typ == TYP_BK_ABRECHNUNG:
        return bk_nachzahlung_text(datum, vertragsnr)
    return f'{ba_text(NEBENFORDERUNG_BA[typ])} {datum:%d.%m.%Y} {vertragsnr}'.strip()


@transaction.atomic
def lege_nebenforderung_an(mietvertrag, typ: str, betrag, datum: date, user, *, mahnung=None,
                           bezug_zahlung=None, grund_code: str = '', beleg_hinweis: str = '',
                           gebuehr_kontoumsatz=None):
    """Legt eine Nebenforderung (Mahngebuehr / Verzugszinsen / Ruecklastschriftgebuehr) als MietSollstellung an.

    INTERN: kein REST-Endpunkt; aufgerufen vom Mahn- bzw. Weiterbelastungs-Service. ``datum`` =
    Entstehungsdatum (Mahn- bzw. Weiterbelastungsdatum): ``periode`` ist dessen Monatserster,
    ``leistung_von = leistung_bis = faellig_am = datum``. Keine Miete (``kaltmiete_monat = nk_monat = 0``),
    keine USt (Option False, Satz 0, ``summe_ust`` 0), kein Lauf. Buchungsmethode nach der Objektregel.
    Genau eine Position (BA 023/024/941, Ertragskonto 41940/49800/41941 strikt im Wirtschaftsjahr des
    Datums, ``ust_konto`` leer, netto = brutto = ``betrag``). Soll-Methode: eine Buchung "Personenkonto
    an Ertragskonto", ``steuer_kz = nicht_steuerbar``; Ist-Methode: keine Hauptbuchung (sie entsteht
    bei der Zahlung im Zahlungs-Service).

    Bezug: Mahngebuehr/Verzugszinsen ``mahnung`` (je Mahnung/Typ hoechstens eine aktive), Ruecklast-
    schriftgebuehr ``bezug_zahlung`` (hoechstens eine aktive je Zahlung; Constraints). Jede Verletzung
    ist ein ``ValidationError`` und hinterlaesst nichts. Rueckgabe: die ``MietSollstellung``.
    """
    from apps.buchhaltung.models import Buchungsart, MietSollstellung, MietSollstellungPosition
    from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr
    from apps.konten.models import Personenkonto
    from apps.personen.models import Mietvertrag

    if user is None:
        raise ValidationError('Für die Nebenforderung ist ein Benutzer (Ersteller) erforderlich.')
    if typ not in NEBENFORDERUNG_TYPEN:
        raise ValidationError(
            f'Unbekannter Nebenforderungstyp „{typ}“ (erlaubt: {", ".join(NEBENFORDERUNG_TYPEN)}).'
        )
    betrag = _nebenforderung_betrag(betrag)
    if not isinstance(datum, date):
        raise ValidationError('datum: ein Datum ist erforderlich.')

    mietvertrag = Mietvertrag.objects.select_related('einheit__objekt').get(pk=mietvertrag.pk)
    objekt = mietvertrag.einheit.objekt
    # Sperrreihenfolge wie im Zahlungs-Service: Personenkonto zuerst.
    personenkonto = (
        Personenkonto.objects.select_for_update(of=('self',)).filter(mietvertrag=mietvertrag).first()
    )
    if personenkonto is None:
        raise ValidationError(
            f'Für den Vertrag {mietvertrag.vertragsnummer} existiert kein Mieterkonto '
            '(Management-Command mieterkonten_nachziehen).'
        )
    _pruefe_nebenforderung_bezug(typ, personenkonto, mietvertrag, mahnung, bezug_zahlung)

    periode = datum.replace(day=1)
    wj = pruefe_periode_fuer_objekt(objekt, periode)
    ba_nr = NEBENFORDERUNG_BA[typ]
    ba = Buchungsart.objects.filter(nr=ba_nr).first()
    if ba is None:
        raise ValidationError(f'Buchungsart {ba_nr} fehlt (Datenmigration nicht gelaufen?).')
    konto = _konto_im_wj(wj, NEBENFORDERUNG_KONTO[typ], f'Erträge {ba_text(ba_nr)}')

    ss = MietSollstellung.objects.create(
        objekt=objekt, mietvertrag=mietvertrag, personenkonto=personenkonto, lauf=None,
        typ=typ, periode=periode, leistung_von=datum, leistung_bis=datum,
        tage_anteil=0, tage_monat=monatsende(periode).day,
        faellig_am=datum, opos_nr=naechste_opos_nr(objekt),
        umsatzsteuer_option=False, ust_satz=Decimal('0.00'),
        objekt_ust_pflichtig=objekt.umsatzsteuer_pflichtig, versteuerung_objekt=objekt.versteuerung,
        buchungsmethode=buchungsmethode_des_objekts(objekt),
        kaltmiete_monat=Decimal('0.00'), nk_monat=Decimal('0.00'),
        summe_netto=betrag, summe_ust=Decimal('0.00'), summe_brutto=betrag,
        ist_betrag=Decimal('0.00'), status_cached='offen', erstellt_von=user,
        mahnung=mahnung, bezug_zahlung=bezug_zahlung,
        grund_code=grund_code or '', beleg_hinweis=beleg_hinweis or '', gebuehr_kontoumsatz=gebuehr_kontoumsatz,
    )
    MietSollstellungPosition.objects.create(
        sollstellung=ss, ba=ba, erloeskonto=konto, ust_konto=None,
        netto=betrag, ust_satz=None, ust_betrag=Decimal('0.00'), brutto=betrag,
    )
    if ss.buchungsmethode == 'soll':
        _buche_nebenforderung_soll(ss, ba, konto, wj, mietvertrag, personenkonto, objekt, user)
    return ss


# ---------------------------------------------------------------------------
# Nachzahlung aus der BK-Abrechnung (Stufe 6c-2) - nur ueber ``bk_verbuchung_service.verbuche_abrechnung``
# ---------------------------------------------------------------------------

BA_BK_NACHZAHLUNG = '017'
BA_BK_ERSTATTUNG = '018'


def bk_buchungstext(art: str, abrechnung, vertragsnr: str = '') -> str:
    """Text von Nachzahlung ('Nachzahlung') bzw. Erstattung ('Erstattung') einer BK-Abrechnung: ``<art> BK-Abrechnung TT.MM.JJJJ–TT.MM.JJJJ <Vertragsnr>``;
    eine Korrekturversion (ab Version 2) bekommt den Vorsatz ``Korrektur v<n>: ``."""
    vorsatz = f'Korrektur v{abrechnung.version}: ' if abrechnung.ersetzt_id is not None else ''
    return f'{vorsatz}{art} BK-Abrechnung {abrechnung.zeitraum_von:%d.%m.%Y}–{abrechnung.zeitraum_bis:%d.%m.%Y} {vertragsnr}'.strip()


def _buchungen_zur_bk_nachzahlung(ss, ba, erloeskonto, ust_konto, wj, personenkonto, abrechnung, mieterabrechnung, datum: date, user) -> list:
    """Soll-Methode: Erloes (netto) und, bei USt-Option, eine eigene USt-Buchung - beide "Personenkonto an Konto", Buchungs- und Belegdatum = ``datum``."""
    from apps.buchhaltung.models import Buchung

    text = bk_buchungstext('Nachzahlung', abrechnung, mieterabrechnung.mietvertrag.vertragsnummer)
    if ss.umsatzsteuer_option:
        kz, satz = 'ust_pflichtig', ss.ust_satz
    else:
        kz, satz = 'ust_frei_4_12', None

    def buche(betrag, haben_konto, buchungstext):
        return Buchung.objects.create(
            objekt=ss.objekt, buchungsart=ba, betrag=betrag, soll_konto=None, haben_konto=haben_konto, personenkonto=personenkonto,
            belegnr=ss.opos_nr, buchungsdatum=datum, belegdatum=datum, buchungstext=buchungstext, wirtschaftsjahr=wj,
            status='festgeschrieben', erstellt_von=user, miet_sollstellung=ss, steuer_kz=kz, ust_satz=satz,
        )

    buchungen = []
    if ss.summe_netto > 0:                                            # Betrag 0,00 wird nie gebucht
        buchungen.append(buche(ss.summe_netto, erloeskonto, text))
    if ss.umsatzsteuer_option and ss.summe_ust > 0:
        buchungen.append(buche(ss.summe_ust, ust_konto, f'{text} — USt {_satz_text(ss.ust_satz)} %'))
    return buchungen


@transaction.atomic
def lege_bk_nachzahlung_an(mieterabrechnung, abrechnung, datum: date, faellig_am: date, personenkonto, wj, user, *, erloeskonto, ust_konto=None):
    """Legt die Nachzahlung einer BK-Abrechnung als ``MietSollstellung(typ='bk_abrechnung')`` an (INTERN, kein REST; Aufrufer: ``verbuche_abrechnung``).

    Betraege sind ``mieterabrechnung.buchung_*`` (Nachzahlung: Brutto > 0; Netto/USt der Differenz, bei steuerfreiem Vertrag USt 0). ``datum`` (Abrechnungsdatum)
    ist Perioden-Monatserster, ``leistung_von = leistung_bis`` und Buchungsdatum; ``faellig_am`` = Abrechnungsdatum + ``bk_faelligkeit_tage``. Keine Monatswerte,
    kein Lauf. Genau eine Position (BA 017, ``erloeskonto`` 41610, ``ust_konto`` 1776 nur bei USt-Option). Snapshots (Option, Satz, Methode) stammen aus der
    Mieterabrechnung. Soll-Methode: Buchungen "Personenkonto an 41610" (netto) und "Personenkonto an 1776" (USt, nur wenn > 0) zu ``datum`` mit Beleg = OPOS-Nr.;
    Ist-Methode: keine Hauptbuchung (Erloes/USt bei der Zahlung, ``_buche_ist_zuordnung``). ``personenkonto`` und ``wj`` (Wirtschaftsjahr von ``datum``) liefert
    der Aufrufer (Personenkonto bereits gesperrt). Schutz vor Aufrufen an ``verbuche_abrechnung`` vorbei: ``pruefe_schreibaufruf`` (Schalter, Zugehoerigkeit,
    Status 'geprueft'). Rueckgabe: die ``MietSollstellung``.
    """
    from apps.buchhaltung.models import Buchungsart, MietSollstellung, MietSollstellungPosition
    from apps.buchhaltung.services.opos_nr_service import naechste_opos_nr

    from apps.buchhaltung.services.bk_verbuchung_service import pruefe_schreibaufruf

    m = mieterabrechnung
    pruefe_schreibaufruf(m, abrechnung)
    netto, ust, brutto = m.buchung_netto, m.buchung_ust, m.buchung_brutto
    if brutto <= 0:
        raise ValidationError('Eine BK-Nachzahlung braucht einen positiven Betrag.')
    if personenkonto is None or personenkonto.mietvertrag_id != m.mietvertrag_id:
        raise ValidationError('Das Mieterkonto gehört nicht zum Mietvertrag der Abrechnung.')
    if erloeskonto is None or (m.umsatzsteuer_option and ust_konto is None):
        raise ValidationError('Erlös- bzw. Umsatzsteuerkonto fehlen für die BK-Nachzahlung.')
    if not m.umsatzsteuer_option and ust != 0:
        raise ValidationError('Ein steuerfreier Vertrag hat keine Umsatzsteuer (§ 14c UStG).')
    ba = Buchungsart.objects.filter(nr=BA_BK_NACHZAHLUNG).first()
    if ba is None:
        raise ValidationError(f'Buchungsart {BA_BK_NACHZAHLUNG} fehlt (Migration 0091 nicht gelaufen?).')
    objekt = abrechnung.objekt
    periode = datum.replace(day=1)
    ss = MietSollstellung.objects.create(
        objekt=objekt, mietvertrag=m.mietvertrag, personenkonto=personenkonto, lauf=None, typ=TYP_BK_ABRECHNUNG, periode=periode,
        leistung_von=datum, leistung_bis=datum, tage_anteil=0, tage_monat=monatsende(periode).day,
        faellig_am=faellig_am, opos_nr=naechste_opos_nr(objekt),
        umsatzsteuer_option=m.umsatzsteuer_option, ust_satz=m.ust_satz if m.umsatzsteuer_option else Decimal('0.00'),
        objekt_ust_pflichtig=objekt.umsatzsteuer_pflichtig, versteuerung_objekt=objekt.versteuerung, buchungsmethode=m.buchungsmethode,
        kaltmiete_monat=Decimal('0.00'), nk_monat=Decimal('0.00'),
        summe_netto=netto, summe_ust=ust, summe_brutto=brutto, ist_betrag=Decimal('0.00'), status_cached='offen', erstellt_von=user,
    )
    MietSollstellungPosition.objects.create(
        sollstellung=ss, ba=ba, erloeskonto=erloeskonto, ust_konto=ust_konto if m.umsatzsteuer_option else None,
        netto=netto, ust_satz=m.ust_satz if m.umsatzsteuer_option else None, ust_betrag=ust, brutto=brutto,
    )
    if ss.buchungsmethode == 'soll':
        _buchungen_zur_bk_nachzahlung(ss, ba, erloeskonto, ust_konto, wj, personenkonto, abrechnung, m, datum, user)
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


def _pruefe_keine_aktive_mahnung(ss) -> None:
    """Guard (Stufe 4d-4): eine gemahnte bzw. verzinste Miet-Sollstellung nur nach dem Storno der Mahnung."""
    from apps.buchhaltung.models import MahnungMietPosten, MietVerzugszins

    if (
        MahnungMietPosten.objects.filter(miet_sollstellung=ss, storniert_am__isnull=True).exists()
        or MietVerzugszins.objects.filter(haupt_sollstellung=ss, storniert_am__isnull=True).exists()
    ):
        raise ValidationError(
            'Die Sollstellung ist gemahnt bzw. mit Verzugszinsen belegt — zuerst die Mahnung stornieren.'
        )


@transaction.atomic
def storniere_miet_sollstellung(sollstellung, user, grund: str = '', *, nebenforderung_erlaubt: bool = False, bk_erlaubt: bool = False):
    """Storniert eine Miet-Sollstellung (nur wenn ``ist_betrag == 0`` und noch nicht storniert).

    Guard (Stufe 4d-2): Nebenforderungen (typ <> 'miete') sind hier nur mit dem internen Schalter
    ``nebenforderung_erlaubt`` stornierbar, den ausschliesslich ``storniere_nebenforderung`` (und der
    Mahnungs-Storno, 4d-4) setzt — sonst Fehler; REST und Mietlauf-Storno kommen so nie an sie heran.

    Guard (Stufe 6c-1): Eine BK-Nachzahlung (typ 'bk_abrechnung') ist hier nur mit dem internen Schalter ``bk_erlaubt`` stornierbar, den ausschliesslich der
    Storno der BK-Abrechnung (``bk_verbuchung_service``, 6c-3) setzt; REST und Mietlauf-Storno kommen so nie an sie heran. Die Pruefung auf aktive
    Mahnungen gilt auch fuer sie.

    Setzt ``storniert_am/_von/_grund`` und ``status_cached='storniert'``. Bei Methode 'soll'
    entsteht je Originalbuchung eine Gegenbuchung (Beine vertauscht, BA 098 STO, ``storno_von``
    = Original, gleiche ``miet_sollstellung``, Steuerschluessel uebernommen, Datum =
    max(Originaldatum, heute), festgeschrieben). Originalbuchungen bleiben unveraendert, nichts
    wird geloescht. Nach dem Storno ist fuer (Vertrag, Periode) eine Neuanlage moeglich.

    Die Gegenbuchungen tragen ``miet_sollstellung`` und zaehlen deshalb in der Debitorensicht
    nicht als Zahlung (siehe ``personenkonto_service``). Rueckgabe: die stornierte Sollstellung.
    """
    from apps.buchhaltung.models import MietSollstellung
    from apps.konten.models import Personenkonto

    # Sperrreihenfolge (Stufe 4f-8b, per Mehr-Thread-Test belegt): Personenkonto VOR der Sollstellung wie in ``erfasse_miet_zahlung``.
    # Sonst haelt der Storno die Sollstellung und wartet beim Schreiben der Gegenbuchungen (Fremdschluessel) auf das Personenkonto,
    # das eine parallele Zahlung haelt, waehrend diese auf die Sollstellung wartet -> Deadlock.
    pk_id, typ = MietSollstellung.objects.values_list('personenkonto_id', 'typ').get(pk=sollstellung.pk)
    if typ in (TYP_MIETE, TYP_SALDOVORTRAG):
        # Objekt (no_key) VOR dem Personenkonto (6c-2): der Vorauszahlungs-Guard unten prueft nie gegen ein gleichzeitig laufendes Verbuchen der BK-Abrechnung
        # (Objekt -> Abrechnung -> Personenkonten). Nebenforderungen und BK-Nachzahlungen haben keine 016-Position und sind oft von Aufrufern gerufen, die
        # schon das Personenkonto halten (Mahnung/Verzugszins/Rücklastschriftgebühr): fuer sie KEINE Objektsperre (waere die falsche Richtung -> Deadlock).
        from apps.buchhaltung.services.miet_zahlung_service import _sperre_objekt_vor_personenkonto
        _sperre_objekt_vor_personenkonto(pk_id)
    Personenkonto.objects.select_for_update(of=('self',)).get(pk=pk_id)
    ss = MietSollstellung.objects.select_for_update().get(pk=sollstellung.pk)
    if ss.storniert_am is not None:
        raise ValidationError('Die Sollstellung ist bereits storniert.')
    if ist_nebenforderung(ss) and not nebenforderung_erlaubt:
        raise ValidationError(
            'Mahngebühren, Verzugszinsen und Rücklastschriftgebühren können nicht einzeln storniert werden — '
            'nur über den Storno der Mahnung bzw. der Gebührenweiterbelastung.'
        )
    if ss.typ == TYP_BK_ABRECHNUNG and not bk_erlaubt:
        raise ValidationError(
            'Die BK-Nachzahlung kann nicht einzeln storniert werden — nur über den Storno der Betriebskostenabrechnung.'
        )
    if ss.typ in (TYP_MIETE, TYP_BK_ABRECHNUNG):
        _pruefe_keine_aktive_mahnung(ss)
    if not bk_erlaubt:
        from apps.buchhaltung.services.bk_verbuchung_service import pruefe_vz_storno_erlaubt
        pruefe_vz_storno_erlaubt(ss)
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


def storniere_nebenforderung(sollstellung, user, grund: str = ''):
    """Storniert eine Nebenforderung (Service-Pfad hinter Mahnungs- bzw. Weiterbelastungs-Storno).

    Wie ``storniere_miet_sollstellung`` (nur bei ``ist_betrag == 0``; Soll-Methode mit Gegenbuchungen,
    Steuerschluessel ``nicht_steuerbar`` uebernommen), aber nur fuer typ <> 'miete'.
    """
    if not ist_nebenforderung(sollstellung):
        raise ValidationError('Das ist keine Nebenforderung — Mietforderungen werden über ihren eigenen Storno storniert.')
    return storniere_miet_sollstellung(sollstellung, user, grund, nebenforderung_erlaubt=True)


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
MSG_BUCHUNG_GUTHABEN_AUSZAHLUNG_GESPERRT = (
    'Buchungen einer Guthaben-Auszahlung können nur über das Storno der Guthaben-Auszahlung am Mieterkonto geändert werden '
    '(Guthaben-Auszahlungen am Mieterkonto stornieren).'
)


def pruefe_buchung_nicht_miet_zahlung(buchung) -> None:
    """Lehnt Buchungen mit ``miet_zahlung`` ab (generischer Storno, neu_buchen, PUT/PATCH/DELETE) und - GA-3 - die Buchung und die
    Storno-Gegenbuchung einer Guthaben-Auszahlung (diese tragen ``personenkonto`` und kein ``miet_zahlung``; ohne Personenkonto keine Abfrage)."""
    if getattr(buchung, 'miet_zahlung_id', None):
        raise ValidationError(MSG_BUCHUNG_MIET_ZAHLUNG_GESPERRT)
    if getattr(buchung, 'personenkonto_id', None) and buchung.pk is not None:
        from apps.buchhaltung.services.miet_guthaben_auszahlung_service import buchung_gehoert_zu_auszahlung

        if buchung_gehoert_zu_auszahlung(buchung.pk):
            raise ValidationError(MSG_BUCHUNG_GUTHABEN_AUSZAHLUNG_GESPERRT)
