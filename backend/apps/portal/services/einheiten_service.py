"""
Einheiten-Ansicht des Portals (Spec 1a, Kap. 6.1).

Liefert die WEGs und Einheiten des eingeloggten Eigentümers — bewusst NUR
Stammdaten je Einheit. Kein Saldo, keine Buchungen: das ist ausdrücklich
Spec 1 (vollständig) vorbehalten.
"""
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from apps.objekte.models import Verteilerschluessel, VerteilerschluesselWert
from apps.personen.models import EigentumsVerhaeltnis, Person


def _mea_werte(objekt_ids: list) -> dict:
    """MEA je Einheit über alle beteiligten Objekte.

    Der Miteigentumsanteil ist im realen Datenmodell kein Feld auf
    ``Einheit``, sondern der Wert im Verteilerschlüssel mit
    ``vs_typ='mea'`` (gleiche Ermittlung wie im Stimmkraft-Service der
    Eigentümerversammlung).

    ``wirtschaftsjahr=0`` bedeutet "zeitlos" und ist der Regelfall für MEA.
    Existiert kein zeitloser Wert, wird der jüngste jahresbezogene Wert
    genommen, damit die Einheit nicht ohne MEA dasteht.
    """
    schluessel_ids = list(
        Verteilerschluessel.objects
        .filter(objekt_id__in=objekt_ids, vs_typ='mea', aktiv=True)
        .order_by('objekt_id', 'schluessel')
        .values_list('id', flat=True)
    )
    if not schluessel_ids:
        return {}

    ergebnis: dict = {}
    beste_jahre: dict = {}
    for einheit_id, jahr, wert in (
        VerteilerschluesselWert.objects
        .filter(schluessel_id__in=schluessel_ids, beteiligt=True, wert__isnull=False)
        .values_list('einheit_id', 'wirtschaftsjahr', 'wert')
    ):
        # Zeitloser Wert (Jahr 0) schlägt jeden jahresbezogenen Wert.
        vorrang = 10**9 if jahr == 0 else jahr
        if einheit_id not in beste_jahre or vorrang > beste_jahre[einheit_id]:
            beste_jahre[einheit_id] = vorrang
            ergebnis[einheit_id] = Decimal(wert)
    return ergebnis


def aktive_evs(person: Person):
    """Aktuelle Eigentumsverhältnisse einer Person (Portal-Definition).

    ``beginn <= heute`` und (``ende`` leer oder ``ende >= heute``): ein
    Voreigentümer sieht nach dem Verkauf nichts mehr, ein EV mit künftigem
    Ende zählt noch. Abweichend von ``EigentumsVerhaeltnis.ist_aktiv``
    (``ende is None``) — diese eine Definition gilt für Einheitenansicht,
    SEPA-Mandat-Auswahl und die erneute Prüfung beim Bestätigen.
    """
    heute = timezone.localdate()
    return (
        EigentumsVerhaeltnis.objects
        .filter(person=person, beginn__lte=heute)
        .filter(Q(ende__isnull=True) | Q(ende__gte=heute))
        .select_related('einheit', 'einheit__objekt', 'person')
        .order_by('einheit__objekt__bezeichnung', 'einheit__einheit_nr')
    )


def vertretene_mit_aktivem_ev(personen: list[Person], einheit_id) -> list[Person]:
    """Die Personen aus ``personen``, die aktuell Eigentümer der Einheit sind."""
    return [p for p in personen if aktive_evs(p).filter(einheit_id=einheit_id).exists()]


def meine_einheiten(personen: list[Person]) -> list[dict]:
    """WEG-Karten mit ihren Einheiten (Mockup-Struktur, Spec Kap. 6.1).

    ``personen``: die Eigentümer, für die der Zugang handelt (bei Typ 100 die
    Person selbst, bei einem Bevollmächtigten die gewählten Vertretenen).
    Nur AKTUELLE Eigentumsverhältnisse (``aktive_evs`` je Person): ein
    Voreigentümer soll nach dem Verkauf keine Einheitsdaten mehr sehen.

    Jede Einheit trägt ``eigentuemer`` = ``[{id, name}]`` der betroffenen
    Personen. Sind Miteigentümer beide vertreten, steht die Einheit nur einmal
    in der Liste.
    """
    verhaeltnisse = []
    for person in personen:
        verhaeltnisse.extend(aktive_evs(person))
    verhaeltnisse.sort(key=lambda ev: (
        ev.einheit.objekt.bezeichnung, ev.einheit.einheit_nr, ev.person.name,
    ))

    objekt_ids = {ev.einheit.objekt_id for ev in verhaeltnisse}
    mea = _mea_werte(list(objekt_ids))

    karten: dict = {}
    einheiten_je_id: dict = {}
    for ev in verhaeltnisse:
        einheit = ev.einheit
        objekt = einheit.objekt
        karte = karten.setdefault(objekt.id, {
            'objekt_id': str(objekt.id),
            'objektnummer': objekt.objektnummer,
            'bezeichnung': objekt.bezeichnung,
            'strasse': objekt.strasse,
            'plz': objekt.plz,
            'ort': objekt.ort,
            'einheiten': [],
        })
        eigentuemer = {'id': str(ev.person_id), 'name': ev.person.name}
        vorhanden = einheiten_je_id.get(einheit.id)
        if vorhanden is not None:
            if eigentuemer not in vorhanden['eigentuemer']:
                vorhanden['eigentuemer'].append(eigentuemer)
            continue
        eintrag = {
            'einheit_id': str(einheit.id),
            'einheit_nr': einheit.einheit_nr,
            'lage': einheit.lage,
            'nutzungsart': einheit.einheit_typ,
            'miteigentumsanteil': mea.get(einheit.id),
            'eigentum_seit': ev.beginn,
            'eigentum_bis': ev.ende,
            'eigentuemer': [eigentuemer],
        }
        einheiten_je_id[einheit.id] = eintrag
        karte['einheiten'].append(eintrag)

    return list(karten.values())
