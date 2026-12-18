"""
Lesesicht auf Mieter-Vorschlaege fuer die E-Banking-Liste (Stufe 4b-2) - reine Lesepfade, kein Schreiben.

Aufbau (eine Funktion = eine Aufgabe):

* ``baue_mieter_ansichten``  Einstieg: je Kontoumsatz ``{'detail', 'alternativen', 'tilgungsvorschau'}``.
  Arbeitet stapelweise (konstante Zahl Abfragen, unabhaengig von der Zeilenzahl): ein Lauf fuer alle
  Alternativ-Konten, ein Saldo-Lauf, eine Sollstellungs-Abfrage fuer alle Vorschauen.

Es wird nichts neu erkannt und nichts berechnet, was ein Service schon liefert: Salden kommen aus
``saldi_je_personenkonto``, die Verteilung aus ``tilgungsvorschau``, die Alternativen aus dem neuesten
Erkennungs-Log der Stufe '1m'.
"""
from __future__ import annotations

from decimal import Decimal
from uuid import UUID

MIETER_QUELLEN = ('miet_referenz', 'miet_iban', 'miet_mehrdeutig', 'miet_ls_einzel', 'miet_kaution')
VORSCHAU_QUELLEN = ('miet_referenz', 'miet_iban', 'miet_mehrdeutig')      # 'miet_kaution': bewusst ohne Tilgungsvorschau (keine Miete)
OFFENE_STATUS = ('importiert', 'erkannt', 'vorschlag', 'unklar', 'unbekannt')


def _leer() -> dict:
    return {'detail': None, 'alternativen': [], 'tilgungsvorschau': None}


def _neuestes_mieter_log(kontoumsatz):
    """Neuestes Erkennungs-Log der Stufe '1m' (nutzt einen vorhandenen Prefetch, sonst eine Abfrage)."""
    logs = [log for log in kontoumsatz.erkennungs_logs.all() if log.stufe_erreicht == '1m']
    if not logs:
        return None
    return max(logs, key=lambda log: log.erstellt_am)


def _roh_alternativen(log) -> list:
    """Alternativen aus ``details_json`` - defensiv: Fremdformate ergeben eine leere Liste."""
    details = log.details_json if log is not None else None
    roh = details.get('alternativen') if isinstance(details, dict) else None
    if not isinstance(roh, list):
        return []
    return [a for a in roh if isinstance(a, dict) and _als_uuid(a.get('personenkonto_id')) is not None]


def _als_uuid(wert):
    try:
        return UUID(str(wert))
    except (ValueError, TypeError, AttributeError):
        return None


def _lade_konten(ids: set, schon_geladen: dict) -> dict:
    """Mieterkonten zu ``ids``: bereits geladene wiederverwenden, den Rest in EINER Abfrage holen."""
    from apps.konten.models import Personenkonto

    konten = dict(schon_geladen)
    fehlend = [i for i in ids if i not in konten]
    if fehlend:
        for pk in (
            Personenkonto.objects.filter(pk__in=fehlend, mietvertrag__isnull=False)
            .select_related('eigentuemer', 'mietvertrag__einheit', 'mietvertrag__mieter')
        ):
            konten[pk.pk] = pk
    return konten


def _konto_daten(pk) -> dict:
    mv = pk.mietvertrag
    return {
        'personenkonto_id': str(pk.pk),
        'kontonummer': pk.kontonummer,
        'mietvertrag_id': str(mv.pk),
        'mieter': mv.mieter.name,
        'vertragsnummer': mv.vertragsnummer,
        'einheit_nr': mv.einheit.einheit_nr if mv.einheit_id else '',
        'vertragsstatus': mv.status,
        'vertragsstatus_anzeige': mv.get_status_display(),
    }


def _alternativen_json(kontoumsatz, roh: list, konten: dict) -> list:
    """Alternativen des gleichen Objekts mit aufgeloesten Namen (unbekannte/fremde Konten entfallen)."""
    ergebnis = []
    for a in roh:
        pk = konten.get(_als_uuid(a.get('personenkonto_id')))
        if pk is None or pk.objekt_id != kontoumsatz.objekt_id:
            continue
        zeile = _konto_daten(pk)
        zeile['konfidenz'] = str(a.get('konfidenz', ''))
        zeile['signale'] = [str(s) for s in (a.get('signale') or [])]
        ergebnis.append(zeile)
    return ergebnis


def _vorschau_json(pk, vorschau) -> dict:
    return {
        'personenkonto_id': str(pk.pk),
        'mietvertrag_id': str(pk.mietvertrag_id),
        'betrag': str(vorschau.betrag),
        'zeilen': [
            {
                'sollstellung_id': str(z.sollstellung_id),
                'opos_nr': z.opos_nr,
                'typ': z.typ,
                'periode': z.periode.isoformat(),
                'faellig_am': z.faellig_am.isoformat(),
                'rest': str(z.rest),
                'vorgesehen': str(z.vorgesehen),
                'im_verwendungszweck_genannt': z.im_verwendungszweck_genannt,
            }
            for z in vorschau.zeilen
        ],
        'guthaben': str(vorschau.guthaben),
        'hinweise': list(vorschau.hinweise),
    }


def _braucht_vorschau(kontoumsatz) -> bool:
    return (
        kontoumsatz.erkennungs_quelle in VORSCHAU_QUELLEN
        and kontoumsatz.erkannt_personenkonto_id is not None
        and kontoumsatz.status in OFFENE_STATUS
        and (kontoumsatz.betrag or Decimal('0')) > 0
    )


def _sollstellungen_je_vertrag(mietvertrag_ids: set) -> dict:
    """Nicht stornierte Sollstellungen je Vertrag in EINER Abfrage (Eingabe fuer ``tilgungsvorschau``)."""
    from apps.buchhaltung.models import MietSollstellung

    je_vertrag: dict = {mv: [] for mv in mietvertrag_ids}
    if mietvertrag_ids:
        for ss in MietSollstellung.objects.filter(mietvertrag_id__in=mietvertrag_ids, storniert_am__isnull=True):
            je_vertrag[ss.mietvertrag_id].append(ss)
    return je_vertrag


def _berechne_vorschau(kontoumsatz, pk, sollstellungen) -> dict | None:
    """Tilgungsvorschau fuer einen Umsatz; jeder Fehler ergibt ``None`` (darf die Liste nie sprengen)."""
    from apps.buchhaltung.services.miet_erkennungs_service import extrahiere_opos_nummern
    from apps.buchhaltung.services.miet_zahlung_service import tilgungsvorschau

    try:
        vorschau = tilgungsvorschau(
            pk.mietvertrag_id, kontoumsatz.betrag, kontoumsatz.buchungsdatum,
            extrahiere_opos_nummern(kontoumsatz),
            sollstellungen=list(sollstellungen),
            umsatzsteuer_option=bool(pk.mietvertrag.umsatzsteuer_option),
        )
        return _vorschau_json(pk, vorschau)
    except Exception:
        return None


def baue_mieter_ansichten(kontoumsaetze) -> dict:
    """``{kontoumsatz.pk: {'detail', 'alternativen', 'tilgungsvorschau'}}`` fuer alle Umsaetze mit Mieter-Vorschlag.

    Umsaetze ohne Mieter-Quelle (Eigentuemer, Kreditoren, Ausgaenge ...) werden ohne jede Abfrage mit leeren
    Werten gefuehrt. ``detail`` und ``tilgungsvorschau`` beziehen sich auf ``erkannt_personenkonto`` (bei
    'miet_mehrdeutig' die erste Alternative - der Aufrufer darf sie nicht vorauswaehlen).
    """
    from apps.konten.services.personenkonto_service import saldi_je_personenkonto

    kontoumsaetze = list(kontoumsaetze)
    ansichten = {ku.pk: _leer() for ku in kontoumsaetze}
    relevant = [ku for ku in kontoumsaetze if ku.erkennungs_quelle in MIETER_QUELLEN]
    if not relevant:
        return ansichten

    roh_je_ku = {ku.pk: _roh_alternativen(_neuestes_mieter_log(ku)) for ku in relevant}
    bekannt = {
        ku.erkannt_personenkonto_id: ku.erkannt_personenkonto
        for ku in relevant if ku.erkannt_personenkonto_id and ku.erkannt_personenkonto.mietvertrag_id
    }
    ids = set(bekannt)
    for roh in roh_je_ku.values():
        ids.update(_als_uuid(a['personenkonto_id']) for a in roh)
    konten = _lade_konten(ids, bekannt)

    primaer = {pk_id: konten[pk_id] for pk_id in bekannt if pk_id in konten}
    salden = saldi_je_personenkonto(list(primaer.values())) if primaer else {}

    vorschau_ku = [ku for ku in relevant if _braucht_vorschau(ku) and ku.erkannt_personenkonto_id in primaer]
    sollstellungen = _sollstellungen_je_vertrag({primaer[ku.erkannt_personenkonto_id].mietvertrag_id
                                                 for ku in vorschau_ku})

    for ku in relevant:
        ansicht = ansichten[ku.pk]
        ansicht['alternativen'] = _alternativen_json(ku, roh_je_ku[ku.pk], konten)
        pk = primaer.get(ku.erkannt_personenkonto_id)
        if pk is not None:
            detail = _konto_daten(pk)
            detail['saldo'] = str(salden[pk.pk]['saldo'])
            ansicht['detail'] = detail
    for ku in vorschau_ku:
        pk = primaer[ku.erkannt_personenkonto_id]
        ansichten[ku.pk]['tilgungsvorschau'] = _berechne_vorschau(ku, pk, sollstellungen[pk.mietvertrag_id])
    return ansichten
