"""
Mietkaution: Sammelverteilung eines Zins-Kontoumsatzes auf mehrere Kautionen (Stufe 4f-8b). FINANZWIRKSAM.

Eine Bank schreibt die Zinsen eines Sammel-Treuhandkontos in EINER Gutschrift (Kontoumsatz) gut; sie gehoeren den Mietern der darauf
liegenden Kautionen anteilig (RA4: pro rata nach Tagesbestand). Dieser Service verteilt den Umsatz auf die Kautionen des Objekts.

Aufbau (eine Funktion = eine Aufgabe):

* ``bestandstage``          Summe der Tagesbestaende (Euro-Tage) einer Kaution im Zinszeitraum ``von``..``bis`` (beide Tage inklusive).
* ``verteile_betrag``       reine Verteilung eines Betrags nach Gewichten: abgerundet auf den Cent, der Restcent geht nach dem groessten
                            Rest (Gleichstand: Reihenfolge der Eingabe) — die Summe stimmt immer exakt.
* ``vorschau_zins_verteilung`` / ``erfasse_zins_verteilung``   Vorschau (mit ``vorschau_hash``) und Buchung.

Buchung je beteiligter Kaution (netto): Soll Bank-Sachkonto / Haben 1650, BA 049, eine Zinsbewegung (typ 'zins') je Kaution — alle am
SELBEN Kontoumsatz. ``Kontoumsatz.buchung`` zeigt auf die Buchung der ERSTEN Kaution (nach Vertragsnummer); der Kontoumsatz ist damit
einmal 'verbucht'. Die zusammengehoerigen Zinsbewegungen werden ueber den gemeinsamen Kontoumsatz gefunden und nur GEMEINSAM storniert
(``miet_kaution_service.storniere_bewegung``, atomar; der Bestand keiner Kaution darf dabei negativ werden).

Beteiligt sind OHNE Auswahl alle Barkautionen des Objekts mit Anlagekonto in Phase 'laufend'/'abrechnung' und positivem Tagesbestand im
Zeitraum (bei expliziter Auswahl ``kaution_ids`` genau die gewaehlten); alle Beteiligten muessen dasselbe Bank-Sachkonto aufloesen. Hat OHNE
Auswahl eine vom Zinslauf AUSGESCHLOSSENE Kaution (abgeschlossen oder ohne Anlagekonto) im Zeitraum einen Bestand (Euro-Tage > 0), gibt es
einen harten Fehler (400) statt einer stillen Umverteilung auf die uebrigen Mieter; wer sie bewusst auslaesst, waehlt ``kaution_ids`` aus.
Zinsen einer abgeschlossenen Kaution sind nicht buchbar (offene Entscheidung). Pflichtbestaetigung und Hash.

Sperrreihenfolge: Objekt -> MietKaution(en, nach ID) -> Kontoumsatz; alles in ``transaction.atomic``. Schalter ``MIET_KAUTION_AKTIV``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.buchhaltung.services import miet_kaution_service as ks

D = Decimal
_CENT = D('0.01')
_NULL = D('0.00')
MAX_ZINSTAGE = 366
BESTAETIGUNG_ZINSVERTEILUNG = (
    'Ich bestätige: Die Zinsgutschrift der Bank wird nach dem Tagesbestand der Kautionen im angegebenen Zinszeitraum auf die Mieter '
    'verteilt (netto, wie von der Bank gutgeschrieben); die Summe der Anteile entspricht genau dem Kontoumsatz.'
)


# ---------------------------------------------------------------------------
# Rechnen (rein)
# ---------------------------------------------------------------------------

def bestandstage(ereignisse, von: date, bis: date) -> Decimal:
    """Summe der Tagesbestaende (Euro-Tage) im Zeitraum ``von``..``bis`` (beide inklusive).

    ``ereignisse``: Liste ``(datum, betrag)`` der Bewegungen einer Kaution (mit Vorzeichen, inkl. Storno-Bewegungen). Der Bestand eines Tages
    enthaelt alle Bewegungen bis einschliesslich dieses Tages; ein (rechnerisch unmoeglicher) negativer Tagesbestand zaehlt als 0.
    """
    if bis < von:
        raise ValidationError('Der Zinszeitraum ist ungültig (Ende vor Beginn).')
    summe = sum((b for d, b in ereignisse if d < von), _NULL)
    je_tag: dict = {}
    for d, b in ereignisse:
        if von <= d <= bis:
            je_tag[d] = je_tag.get(d, _NULL) + b
    gesamt, tag = _NULL, von
    while tag <= bis:
        summe += je_tag.get(tag, _NULL)
        gesamt += max(summe, _NULL)
        tag += timedelta(days=1)
    return gesamt


def verteile_betrag(betrag: Decimal, gewichte: list) -> list:
    """Verteilt ``betrag`` nach ``gewichte`` (Liste positiver Zahlen) auf Cent genau: jeder Anteil wird abgerundet, die fehlenden Cent gehen
    an die groessten Reste (Gleichstand: kleinerer Index). Die Summe ist immer exakt ``betrag``; Rueckgabe: Liste der Anteile (gleiche Laenge)."""
    gesamt = sum(gewichte, D('0'))
    if gesamt <= 0 or betrag <= 0:
        raise ValidationError('Es gibt nichts zu verteilen (Betrag oder Gewichte sind 0).')
    genau = [betrag * g / gesamt for g in gewichte]
    anteile = [x.quantize(_CENT, rounding=ROUND_DOWN) for x in genau]
    fehlend = int((betrag - sum(anteile, _NULL)) / _CENT)
    reihenfolge = sorted(range(len(gewichte)), key=lambda i: (-(genau[i] - anteile[i]), i))
    for i in reihenfolge[:fehlend]:
        anteile[i] += _CENT
    return anteile


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

@dataclass
class _Zeile:
    kaution: object
    bestand: Decimal
    euro_tage: Decimal
    betrag: Decimal = _NULL


@dataclass
class _VerteilPlan:
    kontoumsatz: object
    von: date
    bis: date
    wj: object
    bank: object
    kautionskonto: object
    ba: object
    kapest_info: str
    zeilen: list                                  # beteiligte Kautionen, nach Vertragsnummer
    ausgeschlossen: list = field(default_factory=list)
    hinweise: list = field(default_factory=list)

    @property
    def betrag(self) -> Decimal:
        return self.kontoumsatz.betrag

    def hash(self) -> str:
        return ks._hash({
            'art': 'zins_verteilung', 'ku': self.kontoumsatz.pk, 'ku_status': self.kontoumsatz.status, 'betrag': self.betrag,
            'von': self.von, 'bis': self.bis, 'bank': self.bank.pk, 'k1650': self.kautionskonto.pk, 'kapest': self.kapest_info,
            'zeilen': [[z.kaution.pk, z.kaution.phase, z.bestand, z.euro_tage, z.betrag] for z in self.zeilen],
        })

    def text(self, kaution) -> str:
        return f'Mietkaution Zinsen {ks._vertragstext(kaution)} {self.von:%d.%m.%Y}–{self.bis:%d.%m.%Y}'

    def als_dict(self) -> dict:
        ku = self.kontoumsatz
        return {
            'kontoumsatz_id': ku.pk, 'betrag': self.betrag, 'datum': ku.buchungsdatum, 'zinszeitraum_von': self.von,
            'zinszeitraum_bis': self.bis, 'tage': (self.bis - self.von).days + 1, 'wirtschaftsjahr': self.wj.jahr,
            'kapest_info': self.kapest_info,
            'anteile': [{
                'kaution_id': z.kaution.pk, 'mietvertrag_id': z.kaution.mietvertrag_id,
                'vertragsnummer': z.kaution.mietvertrag.vertragsnummer, 'mieter_name': z.kaution.mietvertrag.mieter.name,
                'phase': z.kaution.phase, 'bestand': z.bestand, 'euro_tage': z.euro_tage, 'betrag': z.betrag,
                'buchungszeile': ks._buchungszeile(self.bank, self.kautionskonto, z.betrag, self.ba.nr, ku.buchungsdatum, self.text(z.kaution)),
            } for z in self.zeilen],
            'summe_anteile': sum((z.betrag for z in self.zeilen), _NULL),
            'ausgeschlossen': self.ausgeschlossen,
            'hinweise': [
                'Je Kaution eine Zinsbewegung, alle am selben Kontoumsatz; Storno nur als Ganzes. Kein Personenkonto-Bein, kein Steuerschlüssel, '
                'keine Wirkung auf Mietsaldo oder Offene-Posten-Liste.'
            ] + self.hinweise,
            'bestaetigung_text': BESTAETIGUNG_ZINSVERTEILUNG, 'vorschau_hash': self.hash(),
        }


def _zinszeitraum(von, bis, ku) -> tuple:
    von, bis = ks._datum(von, 'zinszeitraum_von'), ks._datum(bis, 'zinszeitraum_bis')
    if bis < von:
        raise ValidationError('Der Zinszeitraum ist ungültig (Ende vor Beginn).')
    if (bis - von).days + 1 > MAX_ZINSTAGE:
        raise ValidationError(f'Der Zinszeitraum darf höchstens {MAX_ZINSTAGE} Tage umfassen.')
    if bis > ku.buchungsdatum:
        raise ValidationError('Der Zinszeitraum darf nicht nach dem Datum der Gutschrift enden.')
    return von, bis


def _kandidaten(objekt_id, kaution_ids) -> tuple:
    """(Kautionen, ausgeschlossen): Kautionen des Objekts in Vertragsnummer-Reihenfolge. Explizite Auswahl -> nur diese (jede muss zinsfaehig
    sein); sonst alle zinsfaehigen (Barkaution mit Anlagekonto, Phase laufend/abrechnung). Zinsunfaehige werden mit Grund gemeldet."""
    from apps.buchhaltung.models import MietKaution

    qs = MietKaution.objects.filter(objekt_id=objekt_id).select_related(
        'objekt', 'mietvertrag__einheit', 'mietvertrag__mieter', 'anlage_bank_sachkonto',
    ).order_by('mietvertrag__vertragsnummer', 'pk')
    if kaution_ids:
        ids = {str(i) for i in kaution_ids}
        qs = qs.filter(pk__in=ids)
        gefunden = list(qs)
        if {str(k.pk) for k in gefunden} != ids:
            raise ValidationError('Eine gewählte Kaution existiert nicht oder gehört nicht zum Objekt des Kontoumsatzes.')
        for k in gefunden:
            ks._pruefe_zins_voraussetzung(k)
        return gefunden, []
    kandidaten, ausgeschlossen = [], []
    for k in qs:
        try:
            ks._pruefe_zins_voraussetzung(k)
        except ValidationError as exc:
            ausgeschlossen.append({'kaution_id': k.pk, 'vertragsnummer': k.mietvertrag.vertragsnummer, 'grund': exc.messages[0]})
        else:
            kandidaten.append(k)
    return kandidaten, ausgeschlossen


def _pruefe_ausgeschlossene_ohne_bestand(ausgeschlossen: list, von: date, bis: date) -> None:
    """Keine stille Umverteilung: eine vom Zinslauf ausgeschlossene Kaution mit Euro-Tagen > 0 im Zinszeitraum ist ein harter Fehler."""
    from apps.buchhaltung.models import MietKautionBewegung

    for a in ausgeschlossen:
        ereignisse = list(MietKautionBewegung.objects.filter(kaution_id=a['kaution_id']).values_list('datum', 'betrag'))
        if bestandstage(ereignisse, von, bis) > 0:
            raise ValidationError(
                f'Die Kaution {a["vertragsnummer"]} hatte im Zinszeitraum einen Bestand, kann aber nicht am Zinslauf teilnehmen '
                f'({a["grund"]}). Es findet keine stille Umverteilung auf die übrigen Mieter statt: bitte die Voraussetzung klären '
                '(z. B. Anlagekonto ergänzen) oder die zu beteiligenden Kautionen ausdrücklich auswählen (kaution_ids).'
            )


def _bank_aller(kautionen, ku, bank_sachkonto, wj):
    """Gemeinsames Bank-Sachkonto aller Kautionen (je Kaution ``_loese_bank_auf`` mit IBAN-Hartfehler); verschiedene Konten -> Fehler."""
    banken = {}
    for k in kautionen:
        bank = ks._loese_bank_auf(k, ku, bank_sachkonto, wj)
        banken[bank.kontonummer] = bank
    if len(banken) != 1:
        raise ValidationError(
            'Die beteiligten Kautionen haben unterschiedliche Anlagekonten (' + ', '.join(sorted(banken)) + '): '
            'bitte die Kautionen des Kontoumsatz-Kontos explizit auswählen (kaution_ids).'
        )
    return next(iter(banken.values()))


def _plane(ku, von, bis, kaution_ids, bank_sachkonto, kapest_info) -> _VerteilPlan:
    """Alle Pruefungen und die Verteilung auf dem uebergebenen (ggf. gesperrten) Stand; schreibt nichts."""
    from apps.buchhaltung.models import MietKautionBewegung
    from apps.buchhaltung.services.miet_zahlung_service import _buchungsart, _konto_strikt, _offenes_wj

    if ku.objekt_id is None:
        raise ValidationError('Der Kontoumsatz ist keinem Objekt zugeordnet.')
    von, bis = _zinszeitraum(von, bis, ku)
    kautionen, ausgeschlossen = _kandidaten(ku.objekt_id, kaution_ids)
    if not kaution_ids:
        _pruefe_ausgeschlossene_ohne_bestand(ausgeschlossen, von, bis)
    if not kautionen:
        raise ValidationError('Es gibt keine Kaution (Barkaution mit Anlagekonto), auf die Zinsen verteilt werden könnten.')
    ks._pruefe_miet_objekt(kautionen[0].objekt)
    ks._pruefe_kontoumsatz(kautionen[0], ku, 'eingang')
    wj = _offenes_wj(kautionen[0].objekt, ku.buchungsdatum, 'die Zinsgutschrift vom')
    bank = _bank_aller(kautionen, ku, bank_sachkonto, wj)

    zeilen = []
    for k in kautionen:
        ereignisse = list(MietKautionBewegung.objects.filter(kaution=k).values_list('datum', 'betrag'))
        tage = bestandstage(ereignisse, von, bis)
        if tage <= 0:
            ausgeschlossen.append({'kaution_id': k.pk, 'vertragsnummer': k.mietvertrag.vertragsnummer, 'grund': 'Kein Bestand im Zinszeitraum.'})
            continue
        zeilen.append(_Zeile(kaution=k, bestand=ks.bestand_am(k), euro_tage=tage))
    if not zeilen:
        raise ValidationError('Keine Kaution hatte im Zinszeitraum einen Bestand: es gibt nichts zu verteilen.')
    for z, anteil in zip(zeilen, verteile_betrag(ku.betrag, [z.euro_tage for z in zeilen])):
        z.betrag = anteil
    ausgelassen = [z for z in zeilen if z.betrag <= 0]       # Anteil 0,00 (winziges Gewicht): keine Buchung
    zeilen = [z for z in zeilen if z.betrag > 0]
    plan = _VerteilPlan(
        kontoumsatz=ku, von=von, bis=bis, wj=wj, bank=bank, kautionskonto=_konto_strikt(wj, ks.KONTO_KAUTION, 'Erhaltene Mietkautionen (Treuhand)'),
        ba=_buchungsart(ks.BA_ZINS), kapest_info=ks._text(kapest_info)[:200], zeilen=zeilen, ausgeschlossen=ausgeschlossen,
    )
    for z in ausgelassen:
        plan.ausgeschlossen.append({'kaution_id': z.kaution.pk, 'vertragsnummer': z.kaution.mietvertrag.vertragsnummer,
                                    'grund': 'Anteil 0,00 € (zu geringer Bestand).'})
    for k in kautionen:
        plan.hinweise += ks._anlage_hinweis(k, bank, f'Die Zinsgutschrift ({k.mietvertrag.vertragsnummer})')
    return plan


def _ku_objekt_id(kontoumsatz):
    from apps.buchhaltung.models import Kontoumsatz

    return Kontoumsatz.objects.values_list('objekt_id', flat=True).get(pk=kontoumsatz.pk)


def vorschau_zins_verteilung(kontoumsatz, von, bis, *, kaution_ids=None, bank_sachkonto=None, kapest_info: str = '') -> dict:
    """Vorschau der Verteilung (Anteile je Kaution, Buchungszeilen, ``vorschau_hash``, Bestaetigungstext); schreibt nichts, keine Sperre,
    Schalter nicht geprueft."""
    ku = ks._lade_kontoumsatz_lesend(kontoumsatz)
    return _plane(ku, von, bis, kaution_ids, bank_sachkonto, kapest_info).als_dict()


@transaction.atomic
def erfasse_zins_verteilung(kontoumsatz, von, bis, user, *, vorschau_hash: Optional[str], bestaetigt: bool = False,
                            kaution_ids=None, bank_sachkonto=None, kapest_info: str = ''):
    """Verteilt einen Zins-Kontoumsatz nach Tagesbestand auf die Kautionen des Objekts und bucht je Kaution Soll Bank-Sachkonto / Haben 1650
    (BA 049, netto). ``vorschau_hash`` und ``bestaetigt=True`` sind PFLICHT (veraltet = ``MietKautionKonflikt``). Alle Bewegungen und der
    Kontoumsatz-Vermerk entstehen atomar; die Summe der Anteile ist exakt der Umsatz (Restcent nach groesstem Rest).

    Rueckgabe: Liste der ``MietKautionBewegung`` (nach Vertragsnummer; die erste traegt ``Kontoumsatz.buchung``).
    """
    from apps.buchhaltung.models import MietKautionBewegung

    ks.pruefe_schalter()
    if user is None:
        raise ValidationError('Für die Zinsverteilung ist ein Benutzer erforderlich.')
    ks._sperre_objekt(_ku_objekt_id(kontoumsatz))
    # Die Kautionen des Objekts sind unter der Objektsperre stabil (Anlage, Phasenwechsel und Buchungen sperren das Objekt zuerst).
    vorab, _ausg = _kandidaten(_ku_objekt_id(kontoumsatz), kaution_ids)
    for kid in sorted((k.pk for k in vorab), key=str):
        ks._sperre_kaution(kid)
    ku = ks._sperre_kontoumsatz(kontoumsatz.pk)
    plan = _plane(ku, von, bis, kaution_ids, bank_sachkonto, kapest_info)
    ks._pruefe_hash(vorschau_hash, plan.hash(), pflicht=True)
    if bestaetigt is not True:
        raise ValidationError(f'Die Bestätigung ist erforderlich. {BESTAETIGUNG_ZINSVERTEILUNG}')
    bewegungen = []
    for z in plan.zeilen:
        ks._pruefe_verlauf_nie_negativ(z.kaution, [(ku.buchungsdatum, z.betrag)], 'Die Zinsgutschrift')
        bewegung = MietKautionBewegung.objects.create(
            kaution=z.kaution, typ='zins', betrag=z.betrag, datum=ku.buchungsdatum, kontoumsatz=ku, kapest_info=plan.kapest_info,
            erstellt_von=user,
        )
        buchung = ks._legt_buchung_an(
            z.kaution, bewegung, plan.wj, user, z.betrag, plan.bank, plan.kautionskonto, plan.ba, plan.text(z.kaution),
            ks._belegnr('KZ', ku.buchungsdatum, bewegung), ku.buchungsdatum, verwendungszweck=ku.verwendungszweck,
        )
        if not bewegungen:
            ks._setze_kontoumsatz_verbucht(ku, buchung, user)       # Kontoumsatz.buchung = Buchung der ersten Kaution
        bewegungen.append(bewegung)
    return bewegungen
