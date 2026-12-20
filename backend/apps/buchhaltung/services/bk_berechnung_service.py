"""Betriebskostenabrechnung Mieter (Phase 6b-2): Verteilung, Vorauszahlungen, Ergebnis je Mieter und Pruefung - BUCHT NICHTS.

Keine Sollstellung, keine Gutschrift, kein PDF (Verbuchung/Versand: Stufe 6c/6d). Die Rechenfunktionen sind von der Persistenz getrennt:

* ``berechne_ergebnis(abrechnung)`` - reine Rechnung auf dem aktuellen Stand (Positionen, LIVE ermittelte Nutzungsabschnitte, gestellte
  Vorauszahlungen, Altsystem-Vorauszahlungen); schreibt nichts.
* ``vorschau(abrechnung)`` - dasselbe als JSON-faehige Struktur samt Hindernissen/Warnungen und ``vorschau_hash`` (ohne Persistenz).
* ``berechne(abrechnung, user)`` - persistiert (ersetzt Nutzungsabschnitte, Mieterabrechnungen und -positionen komplett), Status 'berechnet'.
* ``pruefe_abrechnung`` / ``nehme_pruefung_zurueck`` - berechnet <-> geprueft; Pruefen nur bei unveraendertem Hash (sonst 409).
* ``setze_zurueck`` - berechnet|geprueft -> entwurf (verwirft die Mieterabrechnungen; der Weg aus der Vertragssperre ``ist_in_bk_abrechnung``).
* ``setze_externe_verteilung`` - fertige Messdienst-Betraege je Vertrag fuer Positionen mit Schluessel 'extern' (``herkunft['externe_verteilung']``).

Regeln (Design Abschnitt 2/3)
-----------------------------
* Verteilung: ``bk_verteilung_service`` (zweistufig, tagegenau, cent-genau nach groesstem Rest je Position und Betragsart).
* Nur Vertraege mit Umlagemodell 'abrechnung' bekommen eine Mieterabrechnung; Pauschale/keine erscheinen als Info; ihr Anteil ist Vermieteranteil.
* K1 Mietergruppen: STEUERPFLICHTIG (``umsatzsteuer_option`` am Vertrag UND Objekt ``umsatzsteuer_pflichtig``, Satz > 0): ``kosten_netto`` = Summe der
  NETTO-Anteile, ``kosten_ust`` = round(kosten_netto x Satz, HALF_UP), ``kosten_brutto`` = netto + USt. STEUERFREI: ``kosten_netto`` ist die Summe der
  BRUTTO-Anteile laut Beleg (der Betrag, den der Mieter tatsaechlich traegt; das Feld heisst historisch ``netto``), ``kosten_ust`` = 0, ``kosten_brutto`` =
  ``kosten_netto``. Option am Vertrag, aber Objekt ohne Steuer oder Satz 0: wie steuerfrei gerechnet, mit Warnung.
* K2 Ergebnis: steuerpflichtig ``ergebnis_netto = kosten_netto - (vz_soll_netto + vz_altsystem_netto)``, ``ergebnis_ust`` = round(ergebnis_netto x Satz,
  HALF_UP) direkt auf die Differenz (vorzeichentreu, auch bei Erstattung). Steuerfrei behandelt (auch Option am Vertrag bei nicht steuerpflichtigem
  Objekt oder Satz 0): ``ergebnis_netto = kosten_brutto - (vz_soll_netto + vz_soll_ust + vz_altsystem_netto + vz_altsystem_ust)``, ``ergebnis_ust`` = 0;
  enthalten die Vorauszahlungen eines steuerfreien Vertrags USt, gibt es eine Warnung. Positiv = Nachzahlung, negativ = Erstattung.
  Version 1: ``vorher_verbucht_*`` = 0, ``buchung_*`` = ``ergebnis_*``. Korrekturversion (6c): ``vorher_verbucht_*`` = Ergebnis der Vorversion
  (``bk_verbuchung_service.vorher_je_vertrag``), ``buchung_netto``/``buchung_ust`` = Ergebnis minus vorher je Betragsart (kumulative USt bleibt exakt);
  der Hash bekommt dann zusaetzlich den Schluessel 'vorher'. Aendert sich der Steuerstatus gegenueber der Vorversion: Hindernis ``bk_korrektur_steuerstatus_geaendert``.
* Summen am Kopf (brutto, Belegbrutto): ``summe_umgelegt`` (Mieteranteile) + ``summe_vermieteranteil`` = ``summe_kosten``.
* Der Vorschau-Hash deckt alle Zahlen ab (Kostenbasis, Positionen samt externer Verteilung, Abschnitte, gestellte und Altsystem-Vorauszahlungen,
  alle Ergebnisse); ``vz_bezahlt``/``vz_offen`` (nur Info) gehoeren nicht dazu.

Kostenstand (Kostenquelle 'buchungen'): Wurden die Kosten nie ermittelt (leerer Kostenbasis-Hash), gilt das als veraltet (Hindernis ``kosten_nicht_ermittelt``);
haben sich Buchungen, Belegwerte oder Kontozuordnungen seit der Ermittlung geaendert, gilt das Hindernis ``kosten_veraltet`` (Berechnen und Vorschau). Beim
Pruefen bekommt das einen eigenen Fehler (``BKAbrechnungKostenVeraltet``, 409 mit Code), weil erneutes Berechnen dann nicht hilft - erst Kosten neu ermitteln.

Sperrreihenfolge: Objekt (no_key) -> Abrechnung (``select_for_update``) -> Kinder. Ab Status 'verbucht' ist alles fest (``pruefe_bk_aenderbar``).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from typing import Optional

from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.utils import timezone

from apps.buchhaltung.models import (
    MietBKAbrechnung, MietBKKostenposition, MietBKMieterabrechnung, MietBKMieterposition,
)
from apps.konten.models import Personenkonto
from apps.objekte.models import Einheit
from apps.personen.models import Mietvertrag

from . import bk_abrechnung_service as abr
from . import bk_stammdaten_service as stammdaten
from .bk_abrechnung_service import BKAbrechnungKonflikt
from .bk_kostenermittlung_service import ermittle_kostenpositionen
from .bk_nutzungsabschnitt_service import ermittle_nutzungsabschnitte
from .bk_stammdaten_service import _hindernis, _warnung, gueltige_zuordnungen
from .miet_sollstellung_service import buchungsmethode_des_objekts
from .bk_verbuchung_service import Verbucht, vorher_je_vertrag
from .bk_verteilung_service import (
    PositionsVerteilung, VertragsAnteil, einheiten_werte, gewichte_je_abschnitt, ist_kostenart_vereinbart, lade_schluesselwerte,
    schluessel_der_position, verteile_nach_gewichten,
)
from .bk_vorauszahlung_service import Vorauszahlung, altsystem_je_vertrag, vorauszahlungen_je_vertrag

D0 = Decimal('0.00')
_CENT = Decimal('0.01')
_HUNDERT = Decimal('100')
MIN_BEGRUENDUNG = 10
EXTERNE_SCHLUESSEL = ('extern', 'verbrauch')


class BKAbrechnungVeraltet(BKAbrechnungKonflikt):
    """Die Zahlen haben sich seit der Berechnung geaendert (REST 409, ``fehlercode`` 'veraltet')."""
    fehlercode = 'veraltet'


class BKAbrechnungKostenVeraltet(BKAbrechnungVeraltet):
    """Die Kosten sind nie ermittelt oder seit der Ermittlung veraltet: erst ``ermittle_kosten`` (nicht nur neu berechnen); ``code`` benennt den Fall."""

    def __init__(self, meldung: str, code: str = 'kosten_veraltet'):
        self.fehlercode = code
        super().__init__(meldung)


class BKAbrechnungHindernisse(ValidationError):
    """Berechnen/Pruefen nicht moeglich: Hindernisse der Schwere 'hindernis' (REST 400 mit Liste ``hindernisse``)."""

    def __init__(self, hindernisse: list, text: str = 'Die Abrechnung kann nicht berechnet werden'):
        self.hindernisse = hindernisse
        meldungen = '; '.join(h['meldung'] for h in hindernisse[:5])
        mehr = f' (und {len(hindernisse) - 5} weitere)' if len(hindernisse) > 5 else ''
        super().__init__(f'{text}: {len(hindernisse)} Hindernis(se). {meldungen}{mehr}')


def _runde(wert: Decimal) -> Decimal:
    return wert.quantize(_CENT, rounding=ROUND_HALF_UP)


def _euro(betrag) -> str:
    return f'{betrag:,.2f} €'.replace(',', 'X').replace('.', ',').replace('X', '.')


# ---------------------------------------------------------------------------
# Ergebnis-Strukturen
# ---------------------------------------------------------------------------

@dataclass
class MieterPosition:
    kostenposition_id: object
    bezeichnung: str
    kontonummer: str
    anteil: VertragsAnteil


@dataclass
class MieterErgebnis:
    """Ergebnis je Mietvertrag (-> ``MietBKMieterabrechnung``); Feldbedeutung siehe Moduldoku (steuerfrei: ``kosten_netto`` = Brutto-Anteile)."""
    mietvertrag: object
    personenkonto_id: Optional[object]
    von: date
    bis: date
    tage: int
    umsatzsteuer_option: bool
    ust_satz: Decimal
    buchungsmethode: str
    mietverhaeltnis_art: str
    positionen: list = field(default_factory=list)
    kosten_netto: Decimal = D0
    kosten_ust: Decimal = D0
    kosten_brutto: Decimal = D0
    vz_soll_netto: Decimal = D0
    vz_soll_ust: Decimal = D0
    vz_bezahlt: Decimal = D0
    vz_offen: Decimal = D0
    vz_altsystem_netto: Decimal = D0
    vz_altsystem_ust: Decimal = D0
    vz_altsystem_begruendung: str = ''
    ergebnis_netto: Decimal = D0
    ergebnis_ust: Decimal = D0
    ergebnis_brutto: Decimal = D0
    vorher_verbucht_netto: Decimal = D0
    vorher_verbucht_ust: Decimal = D0
    vorher_verbucht_brutto: Decimal = D0
    buchung_netto: Decimal = D0
    buchung_ust: Decimal = D0
    buchung_brutto: Decimal = D0
    vorher: Optional[Verbucht] = None                           # Snapshot der Vorversion (Korrektur), sonst None

    @property
    def richtung(self) -> Optional[str]:
        if self.ergebnis_brutto > 0:
            return 'nachzahlung'
        return 'erstattung' if self.ergebnis_brutto < 0 else None


@dataclass
class BerechnungsErgebnis:
    """Ergebnis von ``berechne_ergebnis`` (nichts gespeichert)."""
    mieter: list = field(default_factory=list)
    abschnitte: list = field(default_factory=list)              # live ermittelte ``Abschnitt``-Objekte
    verteilungen: list = field(default_factory=list)            # [(MietBKKostenposition, PositionsVerteilung)]
    hinweise: list = field(default_factory=list)                # Hindernisse/Warnungen/Infos der Berechnung (nicht die der Stammdaten)
    summe_kosten: Decimal = D0
    summe_umgelegt: Decimal = D0
    summe_vermieteranteil: Decimal = D0
    vermieter_netto: Decimal = D0
    vorher: dict = field(default_factory=dict)                  # {vertrag_id: Verbucht} der Vorversion (nur Korrekturversionen)
    vorschau_hash: str = ''

    @property
    def hindernisse(self) -> list:
        return [h for h in self.hinweise if h['schwere'] == 'hindernis']

    @property
    def vollstaendig(self) -> bool:
        return all(v.verteilt for _p, v in self.verteilungen)


# ---------------------------------------------------------------------------
# Kontext
# ---------------------------------------------------------------------------

class _Kontext:
    """Alles, was die Rechnung liest (ein Mal je Berechnung geladen)."""

    def __init__(self, abrechnung: MietBKAbrechnung):
        self.abrechnung = abrechnung
        self.objekt = abrechnung.objekt
        self.wj = abrechnung.wirtschaftsjahr
        self.von, self.bis = abrechnung.zeitraum_von, abrechnung.zeitraum_bis
        self.zeitraum_tage = (self.bis - self.von).days + 1
        self.einheiten = list(Einheit.objects.filter(objekt=self.objekt).order_by('einheit_nr', 'pk'))
        self.zuordnungen = gueltige_zuordnungen(self.objekt, self.von)
        self.positionen = sorted(
            MietBKKostenposition.objects.filter(abrechnung=abrechnung, umlegen=True).select_related('kostenart'),
            key=lambda p: (p.kontonummer, p.bezeichnung, str(p.pk)),
        )
        roh = ermittle_nutzungsabschnitte(self.objekt, self.von, self.bis).abschnitte
        ids = {a.mietvertrag.pk for a in roh if a.mietvertrag is not None}
        self.alle_vertraege = {
            v.pk: v for v in Mietvertrag.objects.filter(pk__in=ids).select_related('einheit', 'mieter').prefetch_related('bk_kostenarten')
        }
        self.abschnitte = [replace(a, mietvertrag=self.alle_vertraege[a.mietvertrag.pk]) if a.mietvertrag is not None else a for a in roh]
        self.vertraege = sorted(
            (v for v in self.alle_vertraege.values() if v.bk_umlage_modell == 'abrechnung'),
            key=lambda v: (v.einheit.einheit_nr, v.beginn, str(v.pk)),
        )
        self._werte: dict = {}

    def schluesselwerte(self, vs):
        if vs.pk not in self._werte:
            self._werte[vs.pk] = lade_schluesselwerte(self.objekt, self.wj, vs)
        return self._werte[vs.pk]

    def abschnitte_von(self, vertrag) -> list:
        return [a for a in self.abschnitte if a.mietvertrag is not None and a.mietvertrag.pk == vertrag.pk]


def abrechenbare_vertraege(abrechnung: MietBKAbrechnung) -> dict:
    """``{vertrag_id: Mietvertrag}`` der Vertraege, die in dieser Abrechnung abgerechnet werden (Umlagemodell 'abrechnung', Abschnitt im Zeitraum)."""
    roh = ermittle_nutzungsabschnitte(abrechnung.objekt, abrechnung.zeitraum_von, abrechnung.zeitraum_bis).abschnitte
    ids = {a.mietvertrag.pk for a in roh if a.mietvertrag is not None}
    return {v.pk: v for v in Mietvertrag.objects.filter(pk__in=ids, bk_umlage_modell='abrechnung').select_related('einheit', 'mieter')}


# ---------------------------------------------------------------------------
# Verteilung einer Position
# ---------------------------------------------------------------------------

def _verteile_position(position: MietBKKostenposition, ctx: _Kontext) -> PositionsVerteilung:
    """Verteilt eine Kostenposition je nach Schluessel (extern/verbrauch ohne Werte: fertige Messdienst-Betraege)."""
    art = position.schluessel
    if art == 'extern':
        return _verteile_extern(position, ctx)
    if art == 'personen':
        return _verteile_gewichtet(position, ctx, None)
    if art == 'einheiten':
        return _verteile_gewichtet(position, ctx, einheiten_werte(ctx.einheiten))
    vs = schluessel_der_position(ctx.objekt, position, ctx.zuordnungen)
    werte = ctx.schluesselwerte(vs) if vs is not None else None
    if art == 'verbrauch' and (werte is None or werte.fehler):
        return _verteile_extern(position, ctx)
    if vs is None:
        return _ohne_verteilung(position, _hindernis(
            'schluessel_fehlt', f'{_name(position)}: Es ist kein Verteilerschlüssel für die Schlüsselart „{position.get_schluessel_display()}“ '
            'eindeutig bestimmbar (bitte Kostenzuordnung am Konto anlegen oder genau einen passenden Schlüssel am Objekt führen).',
            position.kontonummer or None, kostenposition_id=position.pk,
        ))
    if werte.fehler:
        return _ohne_verteilung(position, _hindernis(
            'schluessel_werte', f'{_name(position)}: Verteilerschlüssel „{vs.bezeichnung}“: {werte.fehler}',
            position.kontonummer or None, verteilerschluessel_id=vs.pk, kostenposition_id=position.pk,
        ))
    ergebnis = _verteile_gewichtet(position, ctx, werte)
    if art == 'verbrauch':
        ergebnis.hinweise.extend(_hinweis_verbrauch_ohne_zwischenablesung(position, ctx))
    return ergebnis


def _hinweis_verbrauch_ohne_zwischenablesung(position, ctx: _Kontext) -> list:
    """N7: Der Schluessel 'verbrauch' verteilt den Jahresverbrauch einer Einheit nach Tagen (ohne Zwischenablesung). Bei Mieterwechsel oder Leerstand
    innerhalb einer Einheit stimmt das nur naeherungsweise: Warnung je Position mit den betroffenen Einheiten."""
    wechsel = {}
    for a in ctx.abschnitte:
        wechsel.setdefault(a.einheit.pk, (a.einheit.einheit_nr, set()))[1].add(a.mietvertrag.pk if a.mietvertrag is not None else None)
    einheiten = sorted(nr for nr, nutzer in wechsel.values() if len(nutzer) > 1)
    if not einheiten:
        return []
    return [_warnung(
        'verbrauch_ohne_zwischenablesung',
        f'{_name(position)}: In Einheit {", ".join(einheiten)} wechselt der Nutzer (Mieterwechsel/Leerstand) im Zeitraum. Der Verbrauch wird nach Tagen '
        'aufgeteilt; für eine genaue Verteilung bitte eine Zwischenablesung durchführen und die Beträge als externe Verteilung erfassen.',
        position.kontonummer or None, kostenposition_id=position.pk, einheiten=einheiten,
    )]


def _name(position) -> str:
    return f'Kostenposition {position.bezeichnung}'


def _ohne_verteilung(position, hindernis: dict) -> PositionsVerteilung:
    return PositionsVerteilung(position_id=position.pk, hinweise=[hindernis], verteilt=False)


def _verteile_gewichtet(position, ctx: _Kontext, werte) -> PositionsVerteilung:
    gewichte = gewichte_je_abschnitt(position.schluessel, ctx.abschnitte, werte, ctx.zeitraum_tage)
    gesamt = sum(gewichte, Fraction(0))              # Anzeige-Bezugsgroesse = Summe der Gewichte, damit wert_nutzer / wert_gesamt = anteil gilt
    if not gesamt:
        art = 'Personentage' if werte is None else 'Schlüsselwerte'
        return _ohne_verteilung(position, _hindernis(
            'schluessel_werte', f'{_name(position)}: Die Summe der {art} ist 0; die Kosten können nicht verteilt werden.',
            position.kontonummer or None, kostenposition_id=position.pk,
        ))
    return verteile_nach_gewichten(position, position.kostenart, ctx.abschnitte, gewichte, gesamt)


def externe_verteilung_lesen(position) -> Optional[dict]:
    """``{vertrag_id (Text): (netto, brutto)}`` der gespeicherten externen Verteilung; None, wenn keine hinterlegt ist."""
    ev = (position.herkunft or {}).get('externe_verteilung')
    if not ev:
        return None
    return {vid: (Decimal(w['betrag_netto']), Decimal(w['betrag_brutto'])) for vid, w in ev['je_vertrag'].items()}


def _verteile_extern(position, ctx: _Kontext) -> PositionsVerteilung:
    """Fertige Betraege je Vertrag; Rest = Vermieteranteil. Ohne Verteilung ein Hindernis; fehlende Vertraege bekommen 0 (Warnung)."""
    verteilung = externe_verteilung_lesen(position)
    if verteilung is None:
        return _ohne_verteilung(position, _hindernis(
            'extern_ohne_verteilung',
            f'{_name(position)}: Die Beträge je Mieter (Messdienst) fehlen. Bitte die externe Verteilung erfassen.',
            position.kontonummer or None, kostenposition_id=position.pk,
        ))
    fehler = _pruefe_summen(position, verteilung, set(str(v.pk) for v in ctx.vertraege))
    if fehler:
        return _ohne_verteilung(position, _hindernis(
            'extern_verteilung_ungueltig', f'{_name(position)}: Die gespeicherte externe Verteilung passt nicht mehr: {fehler}',
            position.kontonummer or None, kostenposition_id=position.pk,
        ))
    ergebnis = PositionsVerteilung(position_id=position.pk)
    summe_n = summe_b = D0
    ohne_anteil = []
    for vertrag in ctx.vertraege:
        if str(vertrag.pk) not in verteilung:
            ohne_anteil.append(vertrag.vertragsnummer)
        netto, brutto = verteilung.get(str(vertrag.pk), (D0, D0))
        summe_n, summe_b = summe_n + netto, summe_b + brutto
        if not ist_kostenart_vereinbart(vertrag, position.kostenart):
            eintrag = ergebnis.vermieter.setdefault('kostenart_nicht_vereinbart', {'netto': D0, 'brutto': D0})
            eintrag['netto'] += netto
            eintrag['brutto'] += brutto
            continue
        tage = sum(a.tage for a in ctx.abschnitte_von(vertrag))
        anteil = _runde_n(brutto / position.betrag_brutto, 10) if position.betrag_brutto else Decimal('0')
        ergebnis.je_vertrag[vertrag.pk] = VertragsAnteil(
            wert_nutzer=brutto, wert_gesamt=position.betrag_brutto, tage=tage, anteil=anteil, betrag_netto=netto, betrag_brutto=brutto,
        )
    rest = {'netto': position.betrag_netto - summe_n, 'brutto': position.betrag_brutto - summe_b}
    if rest['netto'] or rest['brutto']:
        ergebnis.vermieter['extern_rest'] = rest
    if ohne_anteil:
        ergebnis.hinweise.append(_warnung(
            'extern_vertrag_ohne_anteil',
            f'{_name(position)}: Für {", ".join(ohne_anteil)} ist kein Betrag erfasst (Anteil 0,00). Mieterwechsel ohne Zwischenablesung: '
            'Verteilung für alle beteiligten Verträge prüfen.', position.kontonummer or None, kostenposition_id=position.pk,
        ))
    return ergebnis


def _runde_n(wert: Decimal, stellen: int) -> Decimal:
    return wert.quantize(Decimal(1).scaleb(-stellen), rounding=ROUND_HALF_UP)


def _pruefe_summen(position, verteilung: dict, erlaubte_ids: set) -> str:
    """Fehlertext (leer = ok): nur bekannte Vertraege, Vorzeichen wie die Position, Summe hoechstens so gross wie der Positionsbetrag."""
    unbekannt = sorted(set(verteilung) - erlaubte_ids)
    if unbekannt:
        return 'Vertrag(e) werden in dieser Abrechnung nicht (mehr) abgerechnet: ' + ', '.join(unbekannt)
    for name, pos_betrag, index in (('netto', position.betrag_netto, 0), ('brutto', position.betrag_brutto, 1)):
        werte = [w[index] for w in verteilung.values()]
        if any(w * pos_betrag < 0 for w in werte):
            return f'Die Beträge ({name}) müssen dasselbe Vorzeichen wie die Kostenposition haben.'
        if abs(sum(werte, D0)) > abs(pos_betrag):
            return (f'Die Summe der Beträge ({name}: {_euro(abs(sum(werte, D0)))}) übersteigt die Kostenposition ({_euro(abs(pos_betrag))}).')
    return ''


# ---------------------------------------------------------------------------
# Mieterabrechnung
# ---------------------------------------------------------------------------

def _steuerpflichtig(vertrag, objekt) -> bool:
    """K1: Vertrag UND Objekt steuerpflichtig und Satz > 0 (sonst wird brutto abgerechnet)."""
    return bool(vertrag.umsatzsteuer_option and objekt.umsatzsteuer_pflichtig and vertrag.ust_satz > 0)


def _mieter_ergebnis(vertrag, ctx: _Kontext, verteilungen: list, vz: Vorauszahlung, altsystem: Optional[dict], konten: dict,
                     vorher: Optional[Verbucht] = None) -> MieterErgebnis:
    abschnitte = ctx.abschnitte_von(vertrag)
    steuerpflichtig = _steuerpflichtig(vertrag, ctx.objekt)
    satz = vertrag.ust_satz if steuerpflichtig else Decimal('0.00')
    m = MieterErgebnis(
        mietvertrag=vertrag, personenkonto_id=konten.get(vertrag.pk), von=min(a.von for a in abschnitte), bis=max(a.bis for a in abschnitte),
        tage=sum(a.tage for a in abschnitte), umsatzsteuer_option=steuerpflichtig, ust_satz=satz,
        buchungsmethode=buchungsmethode_des_objekts(ctx.objekt),
        mietverhaeltnis_art=vertrag.mietverhaeltnis_art,
    )
    for position, verteilung in verteilungen:
        anteil = verteilung.je_vertrag.get(vertrag.pk)
        if anteil is not None:
            m.positionen.append(MieterPosition(position.pk, position.bezeichnung, position.kontonummer, anteil))
    if steuerpflichtig:
        m.kosten_netto = sum((p.anteil.betrag_netto for p in m.positionen), D0)
        m.kosten_ust = _runde(m.kosten_netto * satz / _HUNDERT)
    else:
        m.kosten_netto = sum((p.anteil.betrag_brutto for p in m.positionen), D0)
        m.kosten_ust = D0
    m.kosten_brutto = m.kosten_netto + m.kosten_ust
    m.vz_soll_netto, m.vz_soll_ust, m.vz_bezahlt, m.vz_offen = vz.soll_netto, vz.soll_ust, vz.bezahlt, vz.offen
    if altsystem:
        m.vz_altsystem_netto, m.vz_altsystem_ust, m.vz_altsystem_begruendung = altsystem['netto'], altsystem['ust'], altsystem['begruendung']
    if steuerpflichtig:
        m.ergebnis_netto = m.kosten_netto - (m.vz_soll_netto + m.vz_altsystem_netto)
        m.ergebnis_ust = _runde(m.ergebnis_netto * satz / _HUNDERT)
    else:
        # steuerfrei behandelt: die Kosten sind Brutto, also mindert auch jede Vorauszahlung brutto (netto + eventuelle USt-Anteile), ohne weitere Steuer
        m.ergebnis_netto = m.kosten_brutto - (m.vz_soll_netto + m.vz_soll_ust + m.vz_altsystem_netto + m.vz_altsystem_ust)
        m.ergebnis_ust = D0
    m.ergebnis_brutto = m.ergebnis_netto + m.ergebnis_ust
    # Differenzverfahren (6c): zu buchen ist je Betragsart Ergebnis minus bisher Verbuchtes (Version 1: vorher 0, also das ganze Ergebnis)
    if vorher is not None:
        m.vorher = vorher
        m.vorher_verbucht_netto, m.vorher_verbucht_ust = vorher.netto, vorher.ust
        m.vorher_verbucht_brutto = vorher.netto + vorher.ust
    m.buchung_netto = m.ergebnis_netto - m.vorher_verbucht_netto
    m.buchung_ust = m.ergebnis_ust - m.vorher_verbucht_ust
    m.buchung_brutto = m.buchung_netto + m.buchung_ust
    return m


def _kosten_hindernis(abrechnung: MietBKAbrechnung) -> Optional[dict]:
    """Hindernis, wenn die Kosten bei Kostenquelle 'buchungen' nie ermittelt wurden (B1) oder sich die Buchungen seitdem geaendert haben (B2)."""
    if abrechnung.objekt.bk_kostenquelle != 'buchungen':
        return None
    if not abrechnung.kostenbasis_hash:
        return _hindernis('kosten_nicht_ermittelt', 'Die Kosten wurden noch nicht aus den Buchungen ermittelt. Bitte zuerst die Kosten ermitteln.')
    if _kosten_veraltet(abrechnung):
        return _hindernis('kosten_veraltet', 'Die Buchungen haben sich seit der Kostenermittlung geändert. Bitte die Kosten neu ermitteln.')
    return None


def _hinweise_zur_berechnung(ctx: _Kontext, verteilungen: list, mieter: list) -> list:
    hinweise = [h for _p, v in verteilungen for h in v.hinweise]
    kosten = _kosten_hindernis(ctx.abrechnung)
    if kosten is not None:
        hinweise.append(kosten)
    if not ctx.positionen:
        hinweise.append(_hindernis(
            'keine_kostenpositionen', 'Es gibt keine umzulegenden Kostenpositionen. Bitte zuerst die Kosten ermitteln bzw. manuell erfassen.',
        ))
    if not ctx.vertraege:
        hinweise.append(_warnung('keine_vertraege_zur_abrechnung', 'Im Zeitraum gibt es keinen Mietvertrag mit Umlagemodell „Vorauszahlung mit Abrechnung“; '
                                 'alle Kosten bleiben beim Vermieter.'))
    ohne_abrechnung = [v for v in ctx.alle_vertraege.values() if v.bk_umlage_modell != 'abrechnung']
    if ohne_abrechnung:
        nummern = ', '.join(sorted(v.vertragsnummer for v in ohne_abrechnung))
        hinweise.append(_hindernis(
            'vertrag_ohne_abrechnung', f'Nicht abgerechnet (Pauschale bzw. keine Umlage vereinbart): {nummern}. Ihr Kostenanteil bleibt beim Vermieter.',
            art='info', mietvertrag_ids=[str(v.pk) for v in ohne_abrechnung],
        ))
    for v in ctx.vertraege:
        if v.umsatzsteuer_option and not _steuerpflichtig(v, ctx.objekt):
            grund = 'das Objekt ist nicht umsatzsteuerpflichtig' if not ctx.objekt.umsatzsteuer_pflichtig else 'der Umsatzsteuersatz ist 0 %'
            hinweise.append(_warnung(
                'ust_vertrag_ohne_satz',
                f'Vertrag {v.vertragsnummer} hat eine Umsatzsteuer-Option, aber {grund}. Er wird als steuerfrei (brutto) abgerechnet; bitte klären.',
                mietvertrag_id=v.pk,
            ))
    for m in mieter:
        # Nur wenn die Vorversion fuer diesen Vertrag tatsaechlich etwas verbucht hat (Netto oder USt <> 0): ohne Buchung gibt es nichts zu korrigieren.
        if (m.vorher is not None and (m.vorher.netto or m.vorher.ust)
                and (m.vorher.umsatzsteuer_option, m.vorher.ust_satz, m.vorher.buchungsmethode) != (m.umsatzsteuer_option, m.ust_satz, m.buchungsmethode)):
            hinweise.append(_hindernis(
                'bk_korrektur_steuerstatus_geaendert',
                f'Vertrag {m.mietvertrag.vertragsnummer}: Der Steuerstatus (Umsatzsteuer-Option, Satz oder Buchungsmethode) hat sich seit der verbuchten '
                'Vorversion geändert; eine Korrektur als Differenz ist so nicht möglich. Bitte den Steuerstatus klären (Storno der Abrechnung).',
                mietvertrag_id=m.mietvertrag.pk,
            ))
    for m in mieter:
        if not m.umsatzsteuer_option and (m.vz_soll_ust or m.vz_altsystem_ust):
            hinweise.append(_warnung(
                'vz_ust_bei_steuerfreiem_vertrag',
                f'Vertrag {m.mietvertrag.vertragsnummer} wird steuerfrei abgerechnet, die Vorauszahlungen enthalten aber Umsatzsteuer '
                f'(gestellt {_euro(m.vz_soll_ust)}, Altsystem {_euro(m.vz_altsystem_ust)}). Sie werden brutto angerechnet; '
                'bitte klären, ob der Vertrag steuerpflichtig ist (§ 14c UStG).', mietvertrag_id=m.mietvertrag.pk,
            ))
    freie = {m.mietvertrag.pk: m for m in mieter if not m.umsatzsteuer_option}
    for position, verteilung in verteilungen:
        if position.vorsteuer_kz_info != 'voll':
            continue
        betroffen = sorted(freie[vid].mietvertrag.vertragsnummer for vid, a in verteilung.je_vertrag.items()
                           if vid in freie and (a.betrag_brutto or a.betrag_netto))
        if betroffen:
            hinweise.append(_warnung(
                'vorsteuer_voll_steuerfreier_mieter',
                f'{_name(position)}: Der Vermieter hat die Vorsteuer voll abgezogen, die Kosten werden aber auch steuerfreien Mietern '
                f'(brutto) berechnet: {", ".join(betroffen)}. Bitte steuerlich prüfen (W2).', position.kontonummer or None,
                kostenposition_id=position.pk, mietvertraege=betroffen,
            ))
    return hinweise


def berechne_ergebnis(abrechnung: MietBKAbrechnung) -> BerechnungsErgebnis:
    """Rechnet die Abrechnung auf dem aktuellen Stand durch, ohne etwas zu speichern (Details: Moduldoku). Auch bei Hindernissen liefert sie
    das Erreichbare; ``ergebnis.hindernisse`` listet, was ein Berechnen blockiert."""
    ctx = _Kontext(abrechnung)
    verteilungen = [(p, _verteile_position(p, ctx)) for p in ctx.positionen]
    vz = vorauszahlungen_je_vertrag([v.pk for v in ctx.vertraege], ctx.von, ctx.bis)
    altsystem = altsystem_je_vertrag(abrechnung)
    konten = dict(Personenkonto.objects.filter(mietvertrag_id__in=[v.pk for v in ctx.vertraege]).values_list('mietvertrag_id', 'pk'))
    vorher = vorher_je_vertrag(abrechnung)
    mieter = [
        _mieter_ergebnis(v, ctx, verteilungen, vz[v.pk], altsystem.get(str(v.pk)), konten, vorher.get(v.pk))
        for v in ctx.vertraege if ctx.abschnitte_von(v)
    ]
    ergebnis = BerechnungsErgebnis(mieter=mieter, abschnitte=ctx.abschnitte, verteilungen=verteilungen, vorher=vorher)
    ergebnis.hinweise = _hinweise_zur_berechnung(ctx, verteilungen, mieter)
    ergebnis.summe_kosten = sum((p.betrag_brutto for p in ctx.positionen), D0)
    ergebnis.summe_umgelegt = sum((p.anteil.betrag_brutto for m in mieter for p in m.positionen), D0)
    ergebnis.summe_vermieteranteil = sum((v.vermieter_brutto for _p, v in verteilungen), D0)
    ergebnis.vermieter_netto = sum((v.vermieter_netto for _p, v in verteilungen), D0)
    ergebnis.vorschau_hash = vorschau_hash(abrechnung, ctx.positionen, ergebnis)
    return ergebnis


# ---------------------------------------------------------------------------
# Hash
# ---------------------------------------------------------------------------

def _f(betrag) -> str:
    return format(betrag, 'f')


def vorschau_hash(abrechnung: MietBKAbrechnung, positionen: list, ergebnis: BerechnungsErgebnis) -> str:
    """Stabiler SHA-256 ueber Kostenbasis, Positionen (inkl. externer Verteilung), Abschnitte und alle Zahlen je Mieter/Vermieter.

    ``vz_bezahlt``/``vz_offen`` sind nur Information und zaehlen nicht mit (jede Zahlung wuerde sonst eine geprueft-Abrechnung entwerten).
    """
    daten = {
        'kostenbasis': abrechnung.kostenbasis_hash,
        'zeitraum': [abrechnung.zeitraum_von.isoformat(), abrechnung.zeitraum_bis.isoformat()],
        'positionen': sorted(
            [str(p.pk), p.kontonummer, p.quelle, p.schluessel, _f(p.betrag_netto), _f(p.betrag_brutto), (p.herkunft or {}).get('externe_verteilung')]
            for p in positionen
        ),
        'abschnitte': sorted(
            [str(a.einheit.pk), str(a.mietvertrag.pk) if a.mietvertrag else '', a.von.isoformat(), a.bis.isoformat(), a.tage, a.personen]
            for a in ergebnis.abschnitte
        ),
        'mieter': sorted(
            [str(m.mietvertrag.pk), str(m.personenkonto_id or ''), m.umsatzsteuer_option, _f(m.ust_satz), m.buchungsmethode, m.mietverhaeltnis_art, m.von.isoformat(), m.bis.isoformat(),
             m.tage, _f(m.kosten_netto), _f(m.kosten_ust), _f(m.kosten_brutto), _f(m.vz_soll_netto), _f(m.vz_soll_ust),
             _f(m.vz_altsystem_netto), _f(m.vz_altsystem_ust), m.vz_altsystem_begruendung, _f(m.ergebnis_netto), _f(m.ergebnis_ust),
             _f(m.ergebnis_brutto),
             sorted([str(p.kostenposition_id), _f(p.anteil.wert_nutzer), _f(p.anteil.wert_gesamt), p.anteil.tage, _f(p.anteil.anteil),
                     _f(p.anteil.betrag_netto), _f(p.anteil.betrag_brutto)] for p in m.positionen)]
            for m in ergebnis.mieter
        ),
        'summen': [_f(ergebnis.summe_kosten), _f(ergebnis.summe_umgelegt), _f(ergebnis.summe_vermieteranteil), _f(ergebnis.vermieter_netto)],
    }
    if abrechnung.ersetzt_id is not None:
        # Korrekturversion (6c): das bisher Verbuchte je Vertrag steckt im Hash (aendert sich die Vorversion, ist die Vorschau veraltet).
        # Version 1 bekommt den Schluessel NICHT, damit ihre Hashes unveraendert (byte-gleich zu 6b) bleiben.
        daten['vorher'] = sorted([str(vid), _f(v.netto), _f(v.ust), _f(v.netto + v.ust)] for vid, v in ergebnis.vorher.items())
    text = json.dumps(daten, sort_keys=True, separators=(',', ':'), ensure_ascii=True, cls=DjangoJSONEncoder)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


# ---------------------------------------------------------------------------
# Hinweise und Vorschau
# ---------------------------------------------------------------------------

def _json(eintraege) -> list:
    return json.loads(json.dumps(eintraege, cls=DjangoJSONEncoder))


def alle_hinweise(abrechnung: MietBKAbrechnung, ergebnis: Optional[BerechnungsErgebnis] = None) -> list:
    """Stammdaten-/Kosten-Hindernisse und Warnungen (``bk_hindernisse``) plus die der Berechnung; JSON-faehig, ohne Doppelte."""
    ergebnis = ergebnis or berechne_ergebnis(abrechnung)
    basis = stammdaten.bk_hindernisse(abrechnung.objekt, abrechnung.zeitraum_von, abrechnung.zeitraum_bis, abrechnung)
    gesehen = {(h['code'], str(h.get('verteilerschluessel_id', '')), h.get('konto')) for h in basis if h['code'] == 'schluessel_werte'}
    zusatz = [h for h in ergebnis.hinweise
              if not (h['code'] == 'schluessel_werte' and (h['code'], str(h.get('verteilerschluessel_id', '')), h.get('konto')) in gesehen)]
    return _json(basis + zusatz)


def hindernisse_von(hinweise: list) -> list:
    return [h for h in hinweise if h['schwere'] == 'hindernis']


def vorschau(abrechnung: MietBKAbrechnung) -> dict:
    """Berechnung OHNE Persistenz: Mieterabrechnungen, Vermieteranteil, Summen, Hindernisse/Warnungen und ``vorschau_hash`` (JSON-faehig)."""
    ergebnis = berechne_ergebnis(abrechnung)
    hinweise = alle_hinweise(abrechnung, ergebnis)
    return _json(ergebnis_als_dict(abrechnung, ergebnis, hinweise))


def ergebnis_als_dict(abrechnung, ergebnis: BerechnungsErgebnis, hinweise: list) -> dict:
    return {
        'abrechnung': abrechnung.pk,
        'status': abrechnung.status,
        'vorschau_hash': ergebnis.vorschau_hash,
        'kostenbasis_hash': abrechnung.kostenbasis_hash,
        'vollstaendig': ergebnis.vollstaendig,
        'berechenbar': not hindernisse_von(hinweise),
        'summen': {
            'kosten': ergebnis.summe_kosten, 'umgelegt': ergebnis.summe_umgelegt, 'vermieteranteil': ergebnis.summe_vermieteranteil,
            'vermieteranteil_netto': ergebnis.vermieter_netto, 'nicht_umlagefaehig': abrechnung.summe_nicht_umlagefaehig,
        },
        'kostenpositionen': [_position_dict(p) for p, _v in ergebnis.verteilungen],
        'mieterabrechnungen': [_mieter_dict(m) for m in ergebnis.mieter],
        'vermieteranteil': [
            {'kostenposition': p.pk, 'bezeichnung': p.bezeichnung, 'kontonummer': p.kontonummer, 'netto': v.vermieter_netto,
             'brutto': v.vermieter_brutto, 'gruende': v.vermieter}
            for p, v in ergebnis.verteilungen if v.vermieter
        ],
        'hinweise': hinweise,
        'hindernisse': hindernisse_von(hinweise),
        'warnungen': [h for h in hinweise if h['schwere'] == 'warnung'],
    }


def _position_dict(p: MietBKKostenposition) -> dict:
    """Kostenposition der Vorschau: Belegwerte plus (bei Kostenquelle 'buchungen') der Aufwand laut Buchungen und die erklaerte Abweichung."""
    herkunft = p.herkunft or {}
    return {
        'id': p.pk, 'bezeichnung': p.bezeichnung, 'kontonummer': p.kontonummer, 'quelle': p.quelle, 'schluessel': p.schluessel,
        'vorsteuer_kz_info': p.vorsteuer_kz_info, 'betrag_netto': p.betrag_netto, 'ust_beleg': p.ust_beleg, 'betrag_brutto': p.betrag_brutto,
        'summe_gebucht': herkunft.get('summe_gebucht'), 'abweichung': herkunft.get('abweichung'),
    }


def _mieter_dict(m: MieterErgebnis) -> dict:
    v = m.mietvertrag
    felder = ('von', 'bis', 'tage', 'umsatzsteuer_option', 'ust_satz', 'buchungsmethode', 'mietverhaeltnis_art', 'kosten_netto', 'kosten_ust',
              'kosten_brutto', 'vz_soll_netto', 'vz_soll_ust', 'vz_bezahlt', 'vz_offen', 'vz_altsystem_netto', 'vz_altsystem_ust',
              'vz_altsystem_begruendung', 'ergebnis_netto', 'ergebnis_ust', 'ergebnis_brutto', 'vorher_verbucht_netto', 'vorher_verbucht_ust',
              'vorher_verbucht_brutto', 'buchung_netto', 'buchung_ust', 'buchung_brutto')
    daten = {f: getattr(m, f) for f in felder}
    daten.update({
        'mietvertrag': v.pk, 'vertragsnummer': v.vertragsnummer, 'mieter_name': v.mieter.name, 'einheit_nr': v.einheit.einheit_nr,
        'personenkonto': m.personenkonto_id, 'richtung': m.richtung,
        'positionen': [
            {'kostenposition': p.kostenposition_id, 'bezeichnung': p.bezeichnung, 'kontonummer': p.kontonummer, 'wert_nutzer': p.anteil.wert_nutzer,
             'wert_gesamt': p.anteil.wert_gesamt, 'tage': p.anteil.tage, 'anteil': p.anteil.anteil, 'betrag_netto': p.anteil.betrag_netto,
             'betrag_brutto': p.anteil.betrag_brutto}
            for p in m.positionen
        ],
    })
    return daten


# ---------------------------------------------------------------------------
# Berechnen (Persistenz)
# ---------------------------------------------------------------------------

def _pruefe_status_fuer(abrechnung: MietBKAbrechnung, erlaubt: tuple, tun: str) -> None:
    abr.pruefe_bk_aenderbar(abrechnung)
    status = abr._aktueller_status(abrechnung)
    if status in erlaubt:
        return
    anzeige = dict(MietBKAbrechnung.STATUS_CHOICES).get(status, status)
    zusatz = ' Bitte zuerst die Prüfung zurücknehmen.' if status == 'geprueft' and tun == 'berechnen' else ''
    if status == 'entwurf' and tun == 'prüfen':
        zusatz = ' Bitte zuerst berechnen.'
    raise BKAbrechnungKonflikt(f'Die Abrechnung hat den Status „{anzeige}“ und kann so nicht {tun} werden.{zusatz}')


@transaction.atomic
def berechne(abrechnung: MietBKAbrechnung, user) -> MietBKAbrechnung:
    """Berechnet die Abrechnung und speichert das Ergebnis (Status entwurf|berechnet -> berechnet); bucht nichts.

    Objektsperre (no_key) und Abrechnungssperre serialisieren parallele Aufrufe. Bei Hindernissen (Schwere 'hindernis') wird nichts veraendert
    und ``BKAbrechnungHindernisse`` (mit Liste) geworfen. Sonst werden Nutzungsabschnitte, Mieterabrechnungen und Mieterpositionen KOMPLETT
    ersetzt; Altsystem-Vorauszahlungen bleiben (Abrechnungskopf), Warnungen kommen in ``hinweise``.
    """
    abrechnung = abr._sperre_abrechnung(abrechnung)
    _pruefe_status_fuer(abrechnung, abr.STATUS_BEARBEITBAR, 'berechnen')
    ergebnis = berechne_ergebnis(abrechnung)
    hinweise = alle_hinweise(abrechnung, ergebnis)
    hindernisse = hindernisse_von(hinweise)
    if hindernisse:
        raise BKAbrechnungHindernisse(hindernisse)
    abr.uebernehme_nutzungsabschnitte(abrechnung, ergebnis.abschnitte)      # genau die Abschnitte der Rechnung; verwirft die alte Ableitung
    abrechnung.refresh_from_db()
    _speichere_ergebnis(abrechnung, ergebnis, hinweise, user)
    return abrechnung


def _speichere_ergebnis(abrechnung: MietBKAbrechnung, ergebnis: BerechnungsErgebnis, hinweise: list, user) -> None:
    positionen = {p.pk: p for p, _v in ergebnis.verteilungen}
    for m in ergebnis.mieter:
        mieter = MietBKMieterabrechnung.objects.create(
            abrechnung=abrechnung, mietvertrag=m.mietvertrag, personenkonto_id=m.personenkonto_id, von=m.von, bis=m.bis, tage=m.tage,
            umsatzsteuer_option=m.umsatzsteuer_option, ust_satz=m.ust_satz, buchungsmethode=m.buchungsmethode,
            mietverhaeltnis_art=m.mietverhaeltnis_art, kosten_netto=m.kosten_netto, kosten_ust=m.kosten_ust, kosten_brutto=m.kosten_brutto,
            vz_soll_netto=m.vz_soll_netto, vz_soll_ust=m.vz_soll_ust, vz_bezahlt=m.vz_bezahlt, vz_offen=m.vz_offen,
            vz_altsystem_netto=m.vz_altsystem_netto, vz_altsystem_ust=m.vz_altsystem_ust, vz_altsystem_begruendung=m.vz_altsystem_begruendung,
            ergebnis_netto=m.ergebnis_netto, ergebnis_ust=m.ergebnis_ust, ergebnis_brutto=m.ergebnis_brutto,
            vorher_verbucht_netto=m.vorher_verbucht_netto, vorher_verbucht_ust=m.vorher_verbucht_ust, vorher_verbucht_brutto=m.vorher_verbucht_brutto,
            buchung_netto=m.buchung_netto, buchung_ust=m.buchung_ust, buchung_brutto=m.buchung_brutto,
        )
        MietBKMieterposition.objects.bulk_create([
            MietBKMieterposition(
                mieterabrechnung=mieter, kostenposition=positionen[p.kostenposition_id], wert_nutzer=p.anteil.wert_nutzer,
                wert_gesamt=p.anteil.wert_gesamt, tage=p.anteil.tage, anteil=p.anteil.anteil, betrag_netto=p.anteil.betrag_netto,
                betrag_brutto=p.anteil.betrag_brutto,
            ) for p in m.positionen
        ])
    abrechnung.summe_kosten = ergebnis.summe_kosten
    abrechnung.summe_umgelegt = ergebnis.summe_umgelegt
    abrechnung.summe_vermieteranteil = ergebnis.summe_vermieteranteil
    abrechnung.vorschau_hash = ergebnis.vorschau_hash
    abrechnung.hinweise = hinweise
    abrechnung.status = 'berechnet'
    abrechnung.berechnet_von, abrechnung.berechnet_am = user, timezone.now()
    abrechnung.geprueft_von = abrechnung.geprueft_am = None
    abrechnung.save(update_fields=[
        'summe_kosten', 'summe_umgelegt', 'summe_vermieteranteil', 'vorschau_hash', 'hinweise', 'status', 'berechnet_von', 'berechnet_am',
        'geprueft_von', 'geprueft_am',
    ])


# ---------------------------------------------------------------------------
# Pruefung
# ---------------------------------------------------------------------------

def _kosten_veraltet(abrechnung: MietBKAbrechnung) -> bool:
    """True, wenn bei Kostenquelle 'buchungen' die Kosten nie ermittelt wurden (leerer Kostenbasis-Hash) oder sich die Buchungen seit der
    Kostenermittlung geaendert haben (anderer Hash)."""
    if abrechnung.objekt.bk_kostenquelle != 'buchungen':
        return False
    if not abrechnung.kostenbasis_hash:
        return True
    aktuell = ermittle_kostenpositionen(abrechnung.objekt, abrechnung.zeitraum_von, abrechnung.zeitraum_bis)
    return aktuell.kostenbasis_hash != abrechnung.kostenbasis_hash


@transaction.atomic
def pruefe_abrechnung(abrechnung: MietBKAbrechnung, user) -> MietBKAbrechnung:
    """berechnet -> geprueft. Nur, wenn die Kosten aktuell sind (sonst ``BKAbrechnungKostenVeraltet``, 409, Code ``kosten_veraltet``/``kosten_nicht_ermittelt``:
    erst Kosten neu ermitteln - ein blosses Neuberechnen hilft dann nicht), eine frische Berechnung denselben ``vorschau_hash`` liefert (sonst
    ``BKAbrechnungVeraltet``, 409: neu berechnen) und keine Hindernisse bestehen. Kein Verbuchen (6c)."""
    abrechnung = abr._sperre_abrechnung(abrechnung)
    _pruefe_status_fuer(abrechnung, ('berechnet',), 'prüfen')
    kosten = _kosten_hindernis(abrechnung)
    if kosten is not None:
        raise BKAbrechnungKostenVeraltet(kosten['meldung'], kosten['code'])
    ergebnis = berechne_ergebnis(abrechnung)
    if ergebnis.vorschau_hash != abrechnung.vorschau_hash:
        raise BKAbrechnungVeraltet('Kosten haben sich geändert, neu berechnen: Die Zahlen der Abrechnung stimmen nicht mehr mit dem aktuellen Stand überein.')
    hindernisse = hindernisse_von(alle_hinweise(abrechnung, ergebnis))
    if hindernisse:
        raise BKAbrechnungHindernisse(hindernisse, 'Die Abrechnung kann nicht geprüft werden')
    abrechnung.status = 'geprueft'
    abrechnung.geprueft_von, abrechnung.geprueft_am = user, timezone.now()
    abrechnung.save(update_fields=['status', 'geprueft_von', 'geprueft_am'])
    return abrechnung


@transaction.atomic
def setze_zurueck(abrechnung: MietBKAbrechnung, user) -> MietBKAbrechnung:
    """berechnet|geprueft -> entwurf: verwirft die abgeleiteten Mieterabrechnungen (Positionen, Kosten und Altsystem-Vorauszahlungen bleiben).

    Der Weg aus der Sperre der Vertraege (``ist_in_bk_abrechnung``: gesperrt ab 'berechnet'), ohne Kosten oder Abschnitte zu aendern. Laeuft unter der
    Objekt-/Abrechnungssperre (Reihenfolge Objekt -> Abrechnung); jeder andere Status ist ein 409. Das Zuruecksetzen steht als Info-Hinweis
    (``zurueckgesetzt``: wer, wann, aus welchem Status) in ``hinweise`` bis zur naechsten Berechnung."""
    abrechnung = abr._sperre_abrechnung(abrechnung)
    _pruefe_status_fuer(abrechnung, ('berechnet', 'geprueft'), 'zurückgesetzt')
    vorher = abrechnung.status
    abr._verwerfe_ableitung(abrechnung)
    eintrag = _hindernis(
        'zurueckgesetzt',
        f'Die Abrechnung wurde aus dem Status „{dict(MietBKAbrechnung.STATUS_CHOICES)[vorher]}“ auf „Entwurf“ zurückgesetzt '
        f'({getattr(user, "get_username", lambda: "unbekannt")()}, {timezone.localtime().strftime("%d.%m.%Y %H:%M")}); die Mieterabrechnungen wurden verworfen.',
        art='info', von_status=vorher, user_id=getattr(user, 'pk', None), am=timezone.now().isoformat(),
    )
    abrechnung.hinweise = [h for h in (abrechnung.hinweise or []) if h.get('code') != 'zurueckgesetzt'] + _json([eintrag])
    abrechnung.save(update_fields=['hinweise'])
    return abrechnung


@transaction.atomic
def nehme_pruefung_zurueck(abrechnung: MietBKAbrechnung, user) -> MietBKAbrechnung:
    """geprueft -> berechnet (die Mieterabrechnungen bleiben)."""
    abrechnung = abr._sperre_abrechnung(abrechnung)
    _pruefe_status_fuer(abrechnung, ('geprueft',), 'zurückgenommen')
    abrechnung.status = 'berechnet'
    abrechnung.geprueft_von = abrechnung.geprueft_am = None
    abrechnung.save(update_fields=['status', 'geprueft_von', 'geprueft_am'])
    return abrechnung


# ---------------------------------------------------------------------------
# Externe Verteilung (Messdienst-Betraege)
# ---------------------------------------------------------------------------

_betrag = abr._betrag


@transaction.atomic
def setze_externe_verteilung(position: MietBKKostenposition, verteilung: dict, user, begruendung: str) -> MietBKKostenposition:
    """Speichert die fertigen Messdienst-Betraege je Vertrag fuer eine Position mit Schluessel 'extern' (oder 'verbrauch' ohne Schluesselwerte).

    ``verteilung``: ``{mietvertrag_id: {'betrag_netto': ..., 'betrag_brutto': ...}}``. Pflichtbegruendung (mindestens 10 Zeichen); die Summe darf den
    Positionsbetrag (netto und brutto, vorzeichengleich) nicht uebersteigen, der Rest ist Vermieteranteil; nur Vertraege, die in dieser Abrechnung
    abgerechnet werden; nur Status entwurf/berechnet. Gespeichert in ``herkunft['externe_verteilung']``; die abgeleiteten Mieterabrechnungen werden
    verworfen (Status 'entwurf'). Eine leere Verteilung entfernt die gespeicherte. Vertraege ohne Eintrag bekommen 0 (Warnung, RA19).
    """
    abrechnung = abr._sperre_abrechnung(position.abrechnung)
    abr._pruefe_bearbeitbar(abrechnung)
    position = MietBKKostenposition.objects.select_for_update().filter(pk=position.pk, abrechnung=abrechnung).select_related('kostenart').first()
    if position is None:
        raise ValidationError('Die Kostenposition gehört nicht zu dieser Abrechnung.')
    if position.schluessel not in EXTERNE_SCHLUESSEL:
        raise ValidationError('Eine externe Verteilung gibt es nur bei Positionen mit der Schlüsselart „Extern“ oder „Verbrauch“.')
    herkunft = dict(position.herkunft or {})
    if not verteilung:
        herkunft.pop('externe_verteilung', None)
    else:
        begruendung = (begruendung or '').strip()
        if len(begruendung) < MIN_BEGRUENDUNG:
            raise ValidationError(f'Bitte eine Begründung mit mindestens {MIN_BEGRUENDUNG} Zeichen angeben.')
        je_vertrag = _pruefe_verteilung(position, verteilung, {str(v) for v in abrechenbare_vertraege(abrechnung)})
        herkunft['externe_verteilung'] = {
            'je_vertrag': {vid: {'betrag_netto': format(n, 'f'), 'betrag_brutto': format(b, 'f')} for vid, (n, b) in sorted(je_vertrag.items())},
            'begruendung': begruendung, 'erfasst_von': user.pk if user is not None else None, 'erfasst_am': timezone.now().isoformat(),
        }
    abr._verwerfe_ableitung(abrechnung)
    position.herkunft = herkunft
    position.save(update_fields=['herkunft'])
    return position


def _pruefe_verteilung(position, verteilung: dict, erlaubt: set) -> dict:
    """Normalisiert die Eingabe zu ``{vertrag_id_text: (netto, brutto)}`` und prueft Vertraege, Vorzeichen und Summen."""
    je_vertrag = {}
    for vid, werte in verteilung.items():
        if not isinstance(werte, dict) or 'betrag_netto' not in werte or 'betrag_brutto' not in werte:
            raise ValidationError('Je Vertrag werden „betrag_netto“ und „betrag_brutto“ erwartet.')
        netto, brutto = _betrag(werte['betrag_netto'], 'Nettobetrag'), _betrag(werte['betrag_brutto'], 'Bruttobetrag')
        if netto * brutto < 0 or abs(brutto) < abs(netto):
            raise ValidationError('Netto und Brutto müssen dasselbe Vorzeichen haben, der Bruttobetrag darf nicht kleiner als der Nettobetrag sein.')
        je_vertrag[str(vid)] = (netto, brutto)
    fehler = _pruefe_summen(position, je_vertrag, erlaubt)
    if fehler:
        raise ValidationError(fehler)
    return je_vertrag
