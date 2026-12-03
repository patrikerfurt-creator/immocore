"""
Sonderumlage erheben — Verteil- und Erhebungs-Service (Phase 3).

Geschäftslogik ausschließlich hier. Keine Signals: die Erhebung ist ein
expliziter Service-Aufruf (`erhebe`).
"""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.abrechnung_wp.models import Sonderumlage, SonderumlageAnteil, SonderumlageRate
from apps.buchhaltung.models import Buchungsart, HausgeldSollstellungslauf
from apps.buchhaltung.services.jahresabrechnung.verteilerschluessel_service import (
    alle_werte_und_gesamt,
)
from apps.buchhaltung.services.sollstellung_service import lege_sonderumlage_sollstellung_an
from apps.buchhaltung.services.sollstellungslauf_service import storniere_lauf
from apps.objekte.models import Einheit
from apps.personen.models import EigentumsVerhaeltnis

CENT = Decimal('0.01')
HUNDERT = Decimal('100.00')


def _cent(wert: Decimal) -> Decimal:
    return Decimal(wert).quantize(CENT, rounding=ROUND_HALF_UP)


def _pruefe_raten(raten: list) -> list:
    if not raten:
        raise ValidationError("Mindestens eine Rate ist erforderlich.")
    summe = sum((Decimal(str(r['anteil_prozent'])) for r in raten), Decimal('0'))
    if summe != HUNDERT:
        raise ValidationError(f"Die Raten müssen zusammen 100,00 % ergeben (aktuell {summe} %).")
    return [
        {
            'nr': r['nr'],
            'faellig_am': r['faellig_am'],
            'anteil_prozent': Decimal(str(r['anteil_prozent'])).quantize(CENT),
        }
        for r in raten
    ]


def _verteile_je_einheit(betrag_gesamt: Decimal, werte: dict, gesamt: Decimal) -> dict:
    """{einheit_id: betrag} — gerundet, Restcent auf den größten Anteil."""
    betraege = {eid: _cent(betrag_gesamt * w / gesamt) for eid, w in werte.items()}
    rest = betrag_gesamt - sum(betraege.values(), Decimal('0'))
    if rest != 0:
        groesster = max(betraege, key=lambda eid: (betraege[eid], werte[eid]))
        betraege[groesster] += rest
    return betraege


def _aktive_ev_je_einheit(einheit_ids) -> dict:
    evs = EigentumsVerhaeltnis.objects.filter(einheit_id__in=einheit_ids, ende__isnull=True)
    return {ev.einheit_id: ev for ev in evs}


def simuliere(objekt, betrag_gesamt: Decimal, verteilerschluessel, wj, raten: list) -> dict:
    betrag_gesamt = _cent(betrag_gesamt)
    if betrag_gesamt <= 0:
        raise ValidationError("Der Gesamtbetrag muss größer als 0 sein.")
    raten_norm = _pruefe_raten(raten)

    werte, gesamt = alle_werte_und_gesamt(verteilerschluessel.schluessel, objekt, wj)
    betraege = _verteile_je_einheit(betrag_gesamt, werte, gesamt)

    einheiten = {e.id: e for e in Einheit.objects.filter(id__in=werte.keys())}
    ev_map = _aktive_ev_je_einheit(werte.keys())

    # Einheiten ohne aktives EV bleiben im Verteilungsnenner (Summe bleibt exakt),
    # werden aber als Warnung ausgewiesen und erzeugen keinen SonderumlageAnteil.
    anteile, ohne_ev = [], []
    for eid in sorted(werte, key=lambda i: einheiten[i].einheit_nr):
        ev = ev_map.get(eid)
        if ev is None:
            ohne_ev.append({
                'einheit_id': eid, 'einheit_nr': einheiten[eid].einheit_nr,
                'betrag_anteil': betraege[eid],
            })
            continue
        anteile.append({
            'ev_id': ev.id,
            'einheit_nr': einheiten[eid].einheit_nr,
            'vs_wert': werte[eid],
            'betrag_anteil': betraege[eid],
        })
    summe = sum((a['betrag_anteil'] for a in anteile), Decimal('0'))
    return {
        'anteile': anteile,
        'summe': summe,
        'summe_gesamt': betrag_gesamt,
        'raten': raten_norm,
        'ohne_ev': ohne_ev,
    }


@transaction.atomic
def erstelle_entwurf(objekt, bezeichnung: str, betrag_gesamt, verteilerschluessel, wj, raten, user) -> Sonderumlage:
    if not (bezeichnung or '').strip():
        raise ValidationError("Bezeichnung ist Pflicht.")
    sim = simuliere(objekt, betrag_gesamt, verteilerschluessel, wj, raten)
    su = Sonderumlage.objects.create(
        objekt=objekt, wirtschaftsjahr=wj, bezeichnung=bezeichnung.strip(),
        betrag_gesamt=_cent(betrag_gesamt), verteilerschluessel=verteilerschluessel,
        status='entwurf', erstellt_von=user,
    )
    for r in sim['raten']:
        SonderumlageRate.objects.create(
            sonderumlage=su, nr=r['nr'], faellig_am=r['faellig_am'],
            anteil_prozent=r['anteil_prozent'],
        )
    evs = EigentumsVerhaeltnis.objects.select_related('einheit').in_bulk([a['ev_id'] for a in sim['anteile']])
    for a in sim['anteile']:
        SonderumlageAnteil.objects.create(
            sonderumlage=su, eigentumsverhaeltnis=evs[a['ev_id']],
            einheit_nr_snapshot=a['einheit_nr'], vs_wert_snapshot=a['vs_wert'],
            betrag_anteil=a['betrag_anteil'],
        )
    return su


@transaction.atomic
def binde_beschluss(su: Sonderumlage, beschluss=None, beschluss_datum=None, beschluss_top=None) -> Sonderumlage:
    if su.status in ('erhoben', 'storniert'):
        raise ValidationError(f"Sonderumlage mit Status '{su.status}' kann nicht mehr beschlossen werden.")
    if beschluss is None and beschluss_datum is None:
        raise ValidationError("Beschluss oder Beschlussdatum ist erforderlich.")
    if beschluss is not None:
        if beschluss.ergebnis != 'angenommen':
            raise ValidationError("Der Beschluss ist nicht angenommen.")
        su.beschluss = beschluss
    su.beschluss_datum = beschluss_datum
    su.beschluss_top = beschluss_top
    su.status = 'beschlossen'
    su.save(update_fields=['beschluss', 'beschluss_datum', 'beschluss_top', 'status'])
    return su


def _ist_beschlossen(su: Sonderumlage) -> bool:
    if su.status != 'beschlossen':
        return False
    if su.beschluss_id is not None:
        return su.beschluss.ergebnis == 'angenommen'
    return su.beschluss_datum is not None


def _rate_betraege(betrag_anteil: Decimal, raten: list) -> list:
    """Beträge je Rate; Restcent in die letzte Rate (Summe == betrag_anteil)."""
    betraege = [_cent(betrag_anteil * r.anteil_prozent / 100) for r in raten]
    betraege[-1] += betrag_anteil - sum(betraege, Decimal('0'))
    return betraege


ANSCHREIBEN_ERHEBBAR = ('freigegeben', 'versendet', 'teilweise_fehler')


@transaction.atomic
def erzeuge_anschreiben(su: Sonderumlage, version, user, empfaenger_filter=None):
    """Erzeugt den Serienlauf (Anschreiben) mit Pro-EV-Betrag; Entwurf -> Anschreiben."""
    if su.status not in ('entwurf', 'anschreiben', 'beschlossen'):
        raise ValidationError(f"Für eine Sonderumlage mit Status '{su.status}' ist kein Anschreiben möglich.")
    from apps.korrespondenz.services import serienlauf_service
    lauf = serienlauf_service.starte(
        version, su.objekt, empfaenger_filter=empfaenger_filter, eingabewerte={},
        unterzeichner=user, user=user, sonderumlage=su,
    )
    if su.status == 'entwurf':
        su.status = 'anschreiben'
        su.save(update_fields=['status'])
    return lauf


@transaction.atomic
def erhebe(su: Sonderumlage, user) -> Sonderumlage:
    if not _ist_beschlossen(su):
        raise ValidationError("Sonderumlage ist nicht beschlossen")
    if not su.serienlaeufe.filter(status__in=ANSCHREIBEN_ERHEBBAR).exists():
        raise ValidationError("Vor der Erhebung muss ein Anschreiben erstellt und freigegeben sein (R5).")

    raten = list(su.raten.order_by('nr'))
    if not raten:
        raise ValidationError("Sonderumlage hat keine Raten.")
    anteile = list(su.anteile.select_related('eigentumsverhaeltnis__einheit__objekt'))
    if not anteile:
        raise ValidationError("Sonderumlage hat keine Anteile.")
    ba = Buchungsart.objects.get(nr='930')

    erste = min(r.faellig_am for r in raten)
    jetzt = timezone.now()
    # Vier-Augen: der Beschluss IST das Kontroll-Gate. erhebe läuft bewusst
    # einstufig vorschau -> commited (kein freigeben_lauf).
    lauf = HausgeldSollstellungslauf.objects.create(
        objekt=su.objekt, wirtschaftsjahr=su.wirtschaftsjahr, typ='sonderumlage',
        periode=date(erste.year, erste.month, 1), status='vorschau', erstellt_von=user,
    )
    anzahl, summe = 0, Decimal('0')
    for anteil in anteile:
        for rate, betrag in zip(raten, _rate_betraege(anteil.betrag_anteil, raten)):
            lege_sonderumlage_sollstellung_an(
                ev=anteil.eigentumsverhaeltnis, ba=ba, betrag=betrag,
                periode=date(rate.faellig_am.year, rate.faellig_am.month, 1),
                faellig_am=rate.faellig_am, lauf=lauf, user=user,
            )
            anzahl += 1
            summe += betrag
    lauf.status = 'commited'
    lauf.commited_am = jetzt
    lauf.commited_von = user
    lauf.anzahl_sollstellungen = anzahl
    lauf.summe = summe
    lauf.save(update_fields=['status', 'commited_am', 'commited_von', 'anzahl_sollstellungen', 'summe'])

    su.sollstellungslauf = lauf
    su.status = 'erhoben'
    su.erhoben_am = jetzt
    su.erhoben_von = user
    su.save(update_fields=['sollstellungslauf', 'status', 'erhoben_am', 'erhoben_von'])
    return su


@transaction.atomic
def storniere(su: Sonderumlage, grund: str, user) -> Sonderumlage:
    if su.status == 'storniert':
        raise ValidationError("Sonderumlage ist bereits storniert.")
    if not (grund or '').strip():
        raise ValidationError("Storno-Grund ist Pflicht.")
    if su.sollstellungslauf_id is not None:
        storniere_lauf(su.sollstellungslauf, grund, user)
    su.status = 'storniert'
    su.storniert_am = timezone.now()
    su.storniert_von = user
    su.storniert_grund = grund
    su.save(update_fields=['status', 'storniert_am', 'storniert_von', 'storniert_grund'])
    return su
