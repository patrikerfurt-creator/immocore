"""SEPA-Bankdatei (pain.008) je Faelligkeitstermin einer erhobenen Sonderumlage (R7/R8).

Button-Trigger, kein Autopilot. Keine Buchungen/Tilgung hier — die erfolgen im
bestehenden Buchungs-/Tilgungsschritt des Lastschriftlaufs.
"""
from django.core.exceptions import ValidationError

from apps.abrechnung_wp.models import Sonderumlage
from apps.buchhaltung.models import LastschriftLauf
from apps.buchhaltung.services.sepa_lastschrift import (
    commite_lastschriftlauf, generiere_pain008,
)
from apps.personen.services.sepa_mandat import mandate_fuer_evs


def _aktive_su_sollstellungen(su: Sonderumlage):
    return su.sollstellungslauf.sollstellungen.filter(
        sollstellungs_typ='sonderumlage', storniert_am__isnull=True,
    )


def _ist_erhoben(su: Sonderumlage) -> bool:
    return su.status == 'erhoben' and su.sollstellungslauf_id is not None


def offene_faelligkeiten(su: Sonderumlage) -> list:
    """Distinct Faelligkeitstermine mit Flag, ob bereits ein Lastschriftlauf existiert."""
    if not _ist_erhoben(su):
        return []
    termine = (
        _aktive_su_sollstellungen(su)
        .values_list('faellig_am', flat=True).distinct().order_by('faellig_am')
    )
    erzeugt = set(
        LastschriftLauf.objects.filter(quelle='hausgeld', hausgeld_sollstellungslauf=su.sollstellungslauf)
        .values_list('faelligkeitsdatum', flat=True)
    )
    return [{'faellig_am': t, 'bankdatei_erzeugt': t in erzeugt} for t in termine]


def _ermittle_ohne_mandat(kandidaten: list) -> list:
    mandate = mandate_fuer_evs([ss.eigentumsverhaeltnis for ss in kandidaten])
    gesehen, ergebnis = set(), []
    for ss in kandidaten:
        ev = ss.eigentumsverhaeltnis
        if mandate.get(ev.id) is None and ev.id not in gesehen:
            gesehen.add(ev.id)
            ergebnis.append({'ev_id': str(ev.id), 'name': ev.person.name})
    return ergebnis


def erzeuge_bankdatei(su: Sonderumlage, faellig_am, user) -> dict:
    """Erzeugt Lastschriftlauf + pain.008 fuer einen Faelligkeitstermin (finanzwirksam)."""
    if not _ist_erhoben(su):
        raise ValidationError("Sonderumlage ist nicht erhoben.")
    kandidaten = list(
        _aktive_su_sollstellungen(su)
        .filter(faellig_am=faellig_am)
        .select_related('eigentumsverhaeltnis__person', 'eigentumsverhaeltnis__einheit')
    )
    if not kandidaten:
        raise ValidationError(f"Keine offenen Sollstellungen zum {faellig_am}.")
    for ss in kandidaten:
        ss.bezeichnung = su.bezeichnung  # transient, fuer baue_verwendungszweck
    ohne_mandat = _ermittle_ohne_mandat(kandidaten)
    lauf = commite_lastschriftlauf(
        su.objekt, stichtag=faellig_am, kandidaten=kandidaten, user=user,
        lauf_quelle='manuell', zweck_prefix=f'Sonderumlage {su.bezeichnung}',
    )
    xml = generiere_pain008(lauf)
    return {
        'lauf': lauf, 'xml': xml, 'ohne_mandat': ohne_mandat,
        'anzahl_positionen': lauf.anzahl_positionen,
    }
