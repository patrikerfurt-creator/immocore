"""
Miet-Sollstellungslauf (ZH/SEV, Stufe 3c) — Vorschau, Ausfuehrung und Storno je Objekt und Monat.

Eigener Service; der generische Hausgeld-Lauf (``sollstellungslauf_service``) wird fuer Mieter
bewusst nicht wiederverwendet. Die Einzelanlage steckt in ``miet_sollstellung_service``.

Oeffentliche Funktionen
-----------------------
``simuliere(objekt, periode)``
    Zustandslose Vorschau, schreibt nichts. Fuer jeden Vertrag, der die Periode abdeckt:
    Positionen/Summen oder Fehler/Hinweis.

``fuehre_aus(objekt, periode, user)``
    Legt je Vertrag die Sollstellung an (je Vertrag ein Savepoint: ein fehlerhafter Vertrag
    rollt nur sich selbst zurueck, nie halb). Fehler und Hinweise je Vertrag landen in
    ``fehler_details`` des Laufs und im Rueckgabewert.

``storniere_lauf(lauf, user, grund)``
    Storniert alle nicht stornierten Sollstellungen des Laufs (nur wenn keine eine Zahlung hat).

Regel fuer Lauf-Datensaetze (``fuehre_aus``)
--------------------------------------------
* Pro (Objekt, Periode) gibt es hoechstens einen Lauf mit Status 'commited' (DB-Constraint).
  Existiert er, wird er wiederverwendet — ein zweiter Aufruf legt keine Dubletten an, sondern
  meldet die vorhandenen Sollstellungen als Hinweis. Wurde einzelnen Vertraegen nachtraeglich
  storniert, legt ein erneuter Lauf sie wieder an und haengt sie an denselben Lauf.
* Wurde mindestens eine Sollstellung neu angelegt: Lauf = 'commited'; ``anzahl`` und
  ``summe_brutto`` werden aus den nicht stornierten Sollstellungen des Laufs neu berechnet,
  ``fehler_details`` = Fehler + Hinweise dieses Aufrufs.
* Wurde NICHTS angelegt, aber es gab Fehler: der Lauf wird trotzdem protokolliert, jedoch als
  'storniert' (mit Begruendung) — so blockiert er keinen Wiederholungslauf. Gab es nur Hinweise
  (alles schon vorhanden, nichts abzurechnen), entsteht kein neuer Lauf-Datensatz; ein vorhandener
  commited Lauf bleibt unveraendert.
* Objektweite Fehler (WEG, Periode kein Monatserster/zu weit in der Zukunft, Wirtschaftsjahr
  fehlt/abgeschlossen, nicht numerische Objektnummer) werfen ``ValidationError`` — ohne Lauf.

Eintraege in ``fehler`` / ``hinweise`` / ``fehler_details`` sind JSON-tauglich::

    {'art': 'fehler' | 'hinweis', 'mietvertrag_id': str, 'vertragsnummer': str,
     'mieter': str, 'einheit': str, 'meldung': str}
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.buchhaltung.services.miet_sollstellung_service import (
    SollstellungUebersprungen,
    legt_miet_sollstellung_an,
    monatsende,
    plane_miet_sollstellung,
    pruefe_periode_fuer_objekt,
    storniere_miet_sollstellung,
)


def _vertraege_der_periode(objekt, periode: date):
    """Vertraege des Objekts, die die Periode abdecken (Beginn <= Monatsende, Ende leer oder >= Monatserster)."""
    from apps.personen.models import Mietvertrag
    return (
        Mietvertrag.objects
        .filter(einheit__objekt=objekt, beginn__lte=monatsende(periode))
        .filter(Q(ende__isnull=True) | Q(ende__gte=periode))
        .select_related('einheit__objekt', 'mieter')
        .prefetch_related('staffeln')
        .order_by('vertragsnummer')
    )


def _meldung(exc: ValidationError) -> str:
    return ' '.join(exc.messages)


def _eintrag(art: str, mietvertrag, meldung: str) -> dict:
    return {
        'art': art,
        'mietvertrag_id': str(mietvertrag.pk),
        'vertragsnummer': mietvertrag.vertragsnummer,
        'mieter': mietvertrag.mieter.name,
        'einheit': mietvertrag.einheit.einheit_nr,
        'meldung': meldung,
    }


# ---------------------------------------------------------------------------
# Vorschau
# ---------------------------------------------------------------------------

def simuliere(objekt, periode: date) -> dict:
    """Zustandslose Vorschau eines Miet-Sollstellungslaufs; schreibt nichts.

    Rueckgabe::

        {'objekt_id', 'periode', 'anzahl', 'summe_netto', 'summe_ust', 'summe_brutto',
         'vertraege': [{'mietvertrag_id', 'vertragsnummer', 'mieter', 'einheit',
                        'status': 'ok' | 'hinweis' | 'fehler', 'meldung',
                        'buchungsmethode', 'berechnung': dict | None}],
         'fehler': [...], 'hinweise': [...]}

    ``anzahl`` und die Summen zaehlen nur Vertraege mit Status 'ok'. Objektweite Fehler
    (siehe Modul-Docstring) werden als ``ValidationError`` geworfen.
    """
    pruefe_periode_fuer_objekt(objekt, periode)

    zeilen, fehler, hinweise = [], [], []
    summe_netto = summe_ust = summe_brutto = Decimal('0.00')
    anzahl = 0
    for mv in _vertraege_der_periode(objekt, periode):
        zeile = {
            'mietvertrag_id': str(mv.pk), 'vertragsnummer': mv.vertragsnummer,
            'mieter': mv.mieter.name, 'einheit': mv.einheit.einheit_nr,
            'status': 'ok', 'meldung': '', 'buchungsmethode': None, 'berechnung': None,
        }
        try:
            plan = plane_miet_sollstellung(mv, periode)
        except SollstellungUebersprungen as exc:
            zeile.update(status='hinweis', meldung=_meldung(exc))
            hinweise.append(_eintrag('hinweis', mv, zeile['meldung']))
        except ValidationError as exc:
            zeile.update(status='fehler', meldung=_meldung(exc))
            fehler.append(_eintrag('fehler', mv, zeile['meldung']))
        else:
            zeile.update(buchungsmethode=plan.buchungsmethode, berechnung=plan.berechnung.als_dict())
            anzahl += 1
            summe_netto += plan.berechnung.summe_netto
            summe_ust += plan.berechnung.summe_ust
            summe_brutto += plan.berechnung.summe_brutto
        zeilen.append(zeile)

    return {
        'objekt_id': str(objekt.pk), 'periode': periode, 'anzahl': anzahl,
        'summe_netto': summe_netto, 'summe_ust': summe_ust, 'summe_brutto': summe_brutto,
        'vertraege': zeilen, 'fehler': fehler, 'hinweise': hinweise,
    }


# ---------------------------------------------------------------------------
# Ausfuehrung
# ---------------------------------------------------------------------------

def _commited_lauf(objekt, periode: date):
    from apps.buchhaltung.models import MietSollstellungslauf
    return (
        MietSollstellungslauf.objects.select_for_update()
        .filter(objekt=objekt, periode=periode, status='commited').first()
    )


def _lauf_anlegen(objekt, periode: date, user):
    """Legt den commited Lauf an; bei parallelem Anlegen (Unique-Constraint) wird der vorhandene geliefert."""
    from apps.buchhaltung.models import MietSollstellungslauf
    try:
        with transaction.atomic():
            return MietSollstellungslauf.objects.create(
                objekt=objekt, periode=periode, status='commited', erstellt_von=user,
            ), True
    except IntegrityError:
        return _commited_lauf(objekt, periode), False


def _lauf_summen_neu_berechnen(lauf) -> None:
    aktive = lauf.sollstellungen.filter(storniert_am__isnull=True)
    lauf.anzahl = aktive.count()
    lauf.summe_brutto = aktive.aggregate(s=Sum('summe_brutto'))['s'] or Decimal('0.00')


def _protokoll_ohne_erfolg(objekt, periode: date, user, lauf, fehler: list, hinweise: list):
    """Lauf-Datensatz fuer einen Aufruf, bei dem keine Sollstellung entstanden ist (nur bei Fehlern)."""
    from apps.buchhaltung.models import MietSollstellungslauf
    jetzt = timezone.now()
    grund = (
        f'Automatisch verworfen: keine Sollstellung angelegt ({len(fehler)} Fehler, '
        f'{len(hinweise)} Hinweise).'
    )
    if lauf is None:
        lauf = MietSollstellungslauf(objekt=objekt, periode=periode, erstellt_von=user)
    lauf.status = 'storniert'
    lauf.anzahl = 0
    lauf.summe_brutto = Decimal('0.00')
    lauf.fehler_details = fehler + hinweise
    lauf.storniert_am = jetzt
    lauf.storniert_von = user
    lauf.storniert_grund = grund
    lauf.save()
    return lauf


@transaction.atomic
def fuehre_aus(objekt, periode: date, user) -> dict:
    """Fuehrt den Miet-Sollstellungslauf fuer (Objekt, Periode) aus. Regeln: siehe Modul-Docstring.

    Rueckgabe::

        {'lauf': MietSollstellungslauf | None,     # None: nichts angelegt, keine Fehler, kein Lauf vorhanden
         'erzeugt': [MietSollstellung, ...],
         'fehler': [...], 'hinweise': [...]}       # Eintragsformat siehe Modul-Docstring
    """
    pruefe_periode_fuer_objekt(objekt, periode)

    lauf = _commited_lauf(objekt, periode)
    lauf_war_vorhanden = lauf is not None
    erzeugt, fehler, hinweise = [], [], []

    for mv in _vertraege_der_periode(objekt, periode):
        # Vorab-Pruefung ohne Schreiben: der Lauf-Datensatz wird erst angelegt, wenn mindestens
        # ein Vertrag tatsaechlich abgerechnet werden kann.
        try:
            plane_miet_sollstellung(mv, periode)
        except SollstellungUebersprungen as exc:
            hinweise.append(_eintrag('hinweis', mv, _meldung(exc)))
            continue
        except ValidationError as exc:
            fehler.append(_eintrag('fehler', mv, _meldung(exc)))
            continue

        if lauf is None:
            lauf, _neu = _lauf_anlegen(objekt, periode, user)
        try:
            with transaction.atomic():   # Savepoint je Vertrag
                erzeugt.append(legt_miet_sollstellung_an(mv, periode, user=user, lauf=lauf))
        except SollstellungUebersprungen as exc:
            hinweise.append(_eintrag('hinweis', mv, _meldung(exc)))
        except ValidationError as exc:
            fehler.append(_eintrag('fehler', mv, _meldung(exc)))
        except IntegrityError as exc:
            fehler.append(_eintrag('fehler', mv, f'Datenbankfehler beim Anlegen: {exc}'))

    if erzeugt:
        _lauf_summen_neu_berechnen(lauf)
        lauf.status = 'commited'
        lauf.fehler_details = fehler + hinweise
        lauf.save(update_fields=['anzahl', 'summe_brutto', 'status', 'fehler_details'])
    elif not lauf_war_vorhanden and (fehler or lauf is not None):
        # Nichts angelegt: mit Fehlern protokollieren (als 'storniert'); ein in diesem Aufruf
        # angelegter, aber leer gebliebener Lauf darf nie als 'commited' stehen bleiben.
        lauf = _protokoll_ohne_erfolg(objekt, periode, user, lauf, fehler, hinweise)

    return {'lauf': lauf, 'erzeugt': erzeugt, 'fehler': fehler, 'hinweise': hinweise}


# ---------------------------------------------------------------------------
# Storno
# ---------------------------------------------------------------------------

@transaction.atomic
def storniere_lauf(lauf, user, grund: str = ''):
    """Storniert einen Miet-Sollstellungslauf samt aller nicht stornierten Sollstellungen.

    Nur moeglich, wenn keine dieser Sollstellungen eine Zahlung hat (``ist_betrag != 0``) — dann
    ``ValidationError`` mit Auflistung und es aendert sich nichts (alles oder nichts). Jede
    Sollstellung wird ueber ``storniere_miet_sollstellung`` storniert (inkl. Gegenbuchungen bei
    Methode 'soll'); der Lauf erhaelt Status 'storniert'. Rueckgabe: der Lauf.
    """
    from apps.buchhaltung.models import MietSollstellungslauf

    lauf_db = MietSollstellungslauf.objects.select_for_update().get(pk=lauf.pk)
    if lauf_db.status == 'storniert':
        raise ValidationError('Der Lauf ist bereits storniert.')

    aktive = list(lauf_db.sollstellungen.filter(storniert_am__isnull=True).order_by('opos_nr'))
    mit_zahlung = [
        f'OPOS-Nr. {ss.opos_nr}: bereits {ss.ist_betrag} € zugeordnet'
        for ss in aktive if ss.ist_betrag != 0
    ]
    if mit_zahlung:
        raise ValidationError(
            'Der Lauf kann nicht storniert werden — folgende Sollstellungen haben bereits '
            'Zahlungen:\n' + '\n'.join(mit_zahlung)
        )
    for ss in aktive:
        storniere_miet_sollstellung(ss, user, grund)

    lauf_db.status = 'storniert'
    lauf_db.storniert_am = timezone.now()
    lauf_db.storniert_von = user
    lauf_db.storniert_grund = grund or ''
    lauf_db.save(update_fields=['status', 'storniert_am', 'storniert_von', 'storniert_grund'])
    for feld in ('status', 'storniert_am', 'storniert_von', 'storniert_grund'):
        setattr(lauf, feld, getattr(lauf_db, feld))
    return lauf_db
