"""
Mieter-Offene-Posten-Liste (Stufe 4a-3) — nur lesend.

Ersatz fuer das Mahnwesen bis Stufe 4d: zeigt alle nicht stornierten Miet-Sollstellungen (auch
Nebenforderungen, Feld ``typ``) eines Objekts mit Rest > 0 (``summe_brutto - ist_betrag``). Keine Karenz, keine Mahnstufen.

* ``offene_posten_miete``      Liste + Summen je Mieter und gesamt (Decimal).
* ``offene_posten_csv``        CSV (Semikolon, Komma als Dezimaltrenner) als Text.
"""
from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

from django.db.models import F

_NULL = Decimal('0.00')

CSV_KOPF = [
    'OPOS-Nr', 'Vertragsnummer', 'Mieter', 'Einheit', 'Periode', 'Fällig am',
    'Brutto', 'Bezahlt', 'Rest', 'Tage überfällig', 'Buchungsmethode', 'Typ',
]


def _tage_ueberfaellig(faellig_am: date, stichtag: date) -> int:
    return max(0, (stichtag - faellig_am).days)


def offene_posten_miete(objekt, stichtag: date, nur_ueberfaellig: bool = False) -> dict:
    """Offene Mieter-Posten des Objekts zum Stichtag.

    ``nur_ueberfaellig``: nur Posten mit ``faellig_am < stichtag``. Sortiert nach Vertragsnummer,
    Faelligkeit, OPOS-Nr. Rueckgabe: ``{'posten': [...], 'summen_je_mieter': [...], 'summe_gesamt': {...}}``
    mit Decimal-Betraegen.
    """
    from apps.buchhaltung.models import MietSollstellung

    qs = (
        MietSollstellung.objects.filter(
            objekt=objekt, storniert_am__isnull=True, ist_betrag__lt=F('summe_brutto'),
            typ__in=[kuerzel for kuerzel, _text in MietSollstellung.TYP_CHOICES],    # nur bekannte Typen (Stufe 4f-8a)
        )
        .select_related('mietvertrag__mieter', 'mietvertrag__einheit')
        .order_by('mietvertrag__vertragsnummer', 'faellig_am', 'periode', 'opos_nr')
    )
    if nur_ueberfaellig:
        qs = qs.filter(faellig_am__lt=stichtag)

    posten = []
    je_mieter: dict = {}
    gesamt = {'anzahl': 0, 'summe_brutto': _NULL, 'ist_betrag': _NULL, 'rest': _NULL, 'rest_ueberfaellig': _NULL}
    for ss in qs:
        mv = ss.mietvertrag
        rest = ss.summe_brutto - ss.ist_betrag
        tage = _tage_ueberfaellig(ss.faellig_am, stichtag)
        posten.append({
            'opos_nr': ss.opos_nr,
            'sollstellung_id': ss.id,
            'typ': ss.typ,
            'mietvertrag_id': mv.id,
            'vertragsnummer': mv.vertragsnummer,
            'mieter_name': mv.mieter.name,
            'einheit_nr': mv.einheit.einheit_nr,
            'personenkonto_id': ss.personenkonto_id,
            'periode': ss.periode,
            'faellig_am': ss.faellig_am,
            'summe_brutto': ss.summe_brutto,
            'ist_betrag': ss.ist_betrag,
            'rest': rest,
            'tage_ueberfaellig': tage,
            'buchungsmethode': ss.buchungsmethode,
        })
        zeile = je_mieter.setdefault(mv.id, {
            'mietvertrag_id': mv.id, 'vertragsnummer': mv.vertragsnummer, 'mieter_name': mv.mieter.name,
            'einheit_nr': mv.einheit.einheit_nr, 'personenkonto_id': ss.personenkonto_id,
            'anzahl': 0, 'summe_brutto': _NULL, 'ist_betrag': _NULL, 'rest': _NULL, 'rest_ueberfaellig': _NULL,
        })
        for ziel in (zeile, gesamt):
            ziel['anzahl'] += 1
            ziel['summe_brutto'] += ss.summe_brutto
            ziel['ist_betrag'] += ss.ist_betrag
            ziel['rest'] += rest
            if tage > 0:
                ziel['rest_ueberfaellig'] += rest
    return {'posten': posten, 'summen_je_mieter': list(je_mieter.values()), 'summe_gesamt': gesamt}


def _komma(betrag: Decimal) -> str:
    return str(betrag).replace('.', ',')


def offene_posten_csv(ergebnis: dict) -> str:
    """CSV-Text (Semikolon, Betraege mit Komma) einer ``offene_posten_miete``-Ausgabe; ohne BOM."""
    ausgabe = io.StringIO()
    schreiber = csv.writer(ausgabe, delimiter=';')
    schreiber.writerow(CSV_KOPF)
    for p in ergebnis['posten']:
        schreiber.writerow([
            p['opos_nr'], p['vertragsnummer'], p['mieter_name'], p['einheit_nr'],
            p['periode'].strftime('%m/%Y'), p['faellig_am'].strftime('%d.%m.%Y'),
            _komma(p['summe_brutto']), _komma(p['ist_betrag']), _komma(p['rest']),
            p['tage_ueberfaellig'], p['buchungsmethode'], p['typ'],
        ])
    g = ergebnis['summe_gesamt']
    schreiber.writerow([
        'Summe', '', '', '', '', '', _komma(g['summe_brutto']), _komma(g['ist_betrag']), _komma(g['rest']), '', '', '',
    ])
    return ausgabe.getvalue()
