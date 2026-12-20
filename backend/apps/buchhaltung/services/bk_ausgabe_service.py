"""Betriebskostenabrechnung Mieter (Phase 6d-1): Ausgabe als PDF - Daten, Darstellung, revisionssichere Ablage, Sammel-PDF, Belegliste.

Zwei getrennte Schritte (Muster ``korrespondenz/services/kontoauszug_anlage_service``): ``baue_daten`` liest NUR gespeicherte Zeilen und die Snapshots der
Mieterabrechnung (nie Live-Werte des Vertrags wie Steuerstatus, Satz, Mietverhaeltnisart) und liefert ein JSON-sicheres Dict; ``rendere_pdf`` ist reine
Darstellung (Django-Template -> WeasyPrint). Die Darstellung kennt zwei Zweige: steuerpflichtig (netto / USt / brutto, Pflichtangaben § 14 Abs. 4 UStG)
und steuerfrei (EINE Betragsspalte, NIE Steuerbegriffe oder Prozentsaetze - § 14c UStG, Regex-Test auf den extrahierten PDF-Text).

* ``ausgabe_hindernisse(ma, final=...)`` - Hindernisse VOR dem Rendern: ``summe_inkonsistent``, ``ust_bei_steuerfrei`` (immer); nur final:
  ``vermieter_steuerangaben_fehlen`` (steuerpflichtig), ``bankkonto_fehlt`` (Nachzahlung). ``BKAusgabeHindernisse`` (REST 400).
* ``entwurf_pdf(ma)`` - PDF mit Wasserzeichen "ENTWURF" (Kopfstatus berechnet/geprueft, oder verbucht ohne Dokument); schreibt NIE etwas, nie ins DMS, immer erlaubt.
* ``pdf_bytes(ma)`` - ``(bytes, 'final'|'entwurf')``: das gespeicherte PDF (sha256-Abgleich) oder der Entwurf.
* ``erzeuge_final_pdf(ma, user)`` / ``erzeuge_final_pdfs`` - finales PDF als revisionssicheres ``Dokument`` (sha256, Kontext nur ``person`` = Mieter), idempotent (je Zeile atomar, ``erzeuge_final_pdfs`` nicht atomar ueber alle),
  nur ab Kopfstatus 'verbucht'/'versendet' UND nur wenn ``pruefe_bk_aktiv()`` (Schalter UND harte Code-Sperre ``_FOLGESTELLEN_6C4_FERTIG``).
  Sperrreihenfolge: Objekt (no_key) -> MietBKAbrechnung -> MietBKMieterabrechnung (wie das Verbuchen).
* ``sammel_pdf(abrechnung)`` - alle Mieterabrechnungen einer Version in einem PDF (nur intern, nie im DMS). ``belegliste_pdf(abrechnung)`` - Herkunft der Kostenpositionen.

Keine Django-Signals: Schalter und Sperren stehen als expliziter Aufruf im Pfad.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from apps.buchhaltung.models import MietBKAbrechnung, MietBKKostenposition, MietBKMieterabrechnung

from . import bk_verbuchung_service as verbuchung
from .bk_abrechnung_service import BKAbrechnungKonflikt
from .bk_berechnung_service import BKAbrechnungHindernisse
from .bk_stammdaten_service import _hindernis, vermieter_steuerangaben_luecken

D0 = Decimal('0.00')
_CENT = Decimal('0.01')
STATUS_FINAL = ('verbucht', 'versendet')
STATUS_ENTWURF = ('berechnet', 'geprueft')
DOKUMENT_KATEGORIE = 'BK-Abrechnung Mieter'
TEMPLATE = 'buchhaltung/bk_mieterabrechnung.html'
TEMPLATE_BELEGLISTE = 'buchhaltung/bk_belegliste.html'
ENTWURF_KOPF = 'ENTWURF – nicht versenden'

SCHLUESSEL_TEXT = {
    'flaeche': 'Wohn-/Nutzfläche',
    'personen': 'Personenzahl (Personentage)',
    'einheiten': 'Je Einheit (gleiche Anteile)',
    'mea': 'Miteigentumsanteile',
    'direkt': 'Direkte Zuordnung',
    'verbrauch': 'Verbrauch',
    'extern': 'Verbrauch laut Messdienst',
}
SCHLUESSEL_ERLAEUTERUNG = {
    'flaeche': 'Wohn-/Nutzfläche: Ihre Fläche im Verhältnis zur Gesamtfläche aller Einheiten.',
    'personen': 'Personenzahl: Personentage (Personen mal Tage) im Verhältnis zu den Personentagen aller Einheiten; leerstehende Einheiten zählen mit der festgelegten Personenzahl.',
    'einheiten': 'Je Einheit: Jede Einheit des Objekts trägt den gleichen Anteil.',
    'mea': 'Miteigentumsanteile: Ihr Anteil im Verhältnis zur Summe aller Miteigentumsanteile.',
    'direkt': 'Direkte Zuordnung: Die Kosten werden der Einheit unmittelbar zugeordnet.',
    'verbrauch': 'Verbrauch: Ihr erfasster Verbrauch im Verhältnis zum Gesamtverbrauch.',
    'extern': 'Verbrauch laut Messdienst: Der Anteil wurde vom Messdienst je Nutzer ermittelt und ist hier mit dem fertigen Betrag übernommen.',
}
EINHEIT_TEXT = {'flaeche': 'm²', 'personen': 'Personentage'}


class BKAusgabeHindernisse(BKAbrechnungHindernisse):
    """Das Abrechnungsdokument ist nicht erzeugbar (REST 400 mit Liste ``hindernisse``)."""

    def __init__(self, hindernisse: list, text: str = 'Das Abrechnungsdokument kann nicht erzeugt werden'):
        super().__init__(hindernisse, text)


class BKAusgabeKonflikt(BKAbrechnungKonflikt):
    """Zustandskonflikt der Ausgabe (REST 409): ``fehlercode`` 'status' (Kopfstatus passt nicht) oder 'dokument_pruefsumme' (gespeichertes PDF veraendert/fehlt)."""

    def __init__(self, meldung: str, fehlercode: str = 'status'):
        self.fehlercode = fehlercode
        super().__init__(meldung)


# ---------------------------------------------------------------------------
# Laden und kleine Helfer
# ---------------------------------------------------------------------------

def _lade(ma) -> MietBKMieterabrechnung:
    """Die Mieterabrechnung frisch aus der Datenbank (nie ein veraltetes Objekt) samt dem, was die Ausgabe braucht."""
    pk = getattr(ma, 'pk', ma)
    return (MietBKMieterabrechnung.objects
            .select_related('abrechnung__objekt', 'abrechnung__ersetzt', 'mietvertrag__mieter__zustellungsbevollmaechtigter', 'mietvertrag__einheit', 'dokument')
            .prefetch_related('positionen__kostenposition__kostenart').get(pk=pk))


def _d(wert) -> str:
    """Decimal -> Text mit zwei Nachkommastellen (JSON-sicher)."""
    return format(Decimal(wert).quantize(_CENT, rounding=ROUND_HALF_UP), 'f')


def _zahl(wert) -> str:
    """Menge/Wert fuer die Kostentabelle: deutsches Format, mindestens zwei, hoechstens vier Nachkommastellen."""
    text = format(Decimal(str(wert)).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP), 'f')
    ganz, _, rest = text.partition('.')
    rest = rest.rstrip('0').ljust(2, '0')
    vorzeichen = '-' if ganz.startswith('-') else ''
    ganz = f'{int(ganz.lstrip("-")):,}'.replace(',', '.')
    return f'{vorzeichen}{ganz},{rest}'


def _satz_text(satz) -> str:
    """19.00 -> '19', 7.50 -> '7,5'."""
    text = format(Decimal(satz).normalize(), 'f')
    return text.replace('.', ',')


def _laufende_nummer_kette(ma) -> int:
    """Laufende Nummer (ab 1) der Abrechnungskette (V1 samt Korrekturen) dieses Mietvertrags: Rang der Ketten-Wurzeln nach ``verbucht_am`` (dann pk).

    Stabil: eine Kette bekommt ihren Rang mit dem Verbuchen der V1; spaeter verbuchte Ketten (auch ein Storno mit neuer V1 desselben Zeitraums, ein Rumpfjahr im selben
    Jahr) haengen sich hinten an, stornierte/ersetzte Ketten zaehlen weiter mit. Eine noch nicht verbuchte Kette (Entwurf) bekommt vorlaeufig die naechste freie Nummer."""
    eigene = _erste_version(ma.abrechnung)
    wurzeln = {eigene.pk: eigene}
    for abr in MietBKAbrechnung.objects.filter(mieterabrechnungen__mietvertrag_id=ma.mietvertrag_id).distinct():
        wurzel = _erste_version(abr)
        wurzeln[wurzel.pk] = wurzel
    eigener_schluessel = (eigene.verbucht_am, str(eigene.pk)) if eigene.verbucht_am is not None else None
    davor = [w for w in wurzeln.values() if w.pk != eigene.pk and w.verbucht_am is not None
             and (eigener_schluessel is None or (w.verbucht_am, str(w.pk)) < eigener_schluessel)]
    return len(davor) + 1


def rechnungsnummer(ma) -> Optional[str]:
    """``BK{Jahr des Zeitraumendes}-{Vertragsnummer}-{lfd. Kette}-V{Version}`` (N58) - nur bei steuerpflichtigen Mieterabrechnungen (Pflichtangabe § 14 Abs. 4 UStG), sonst None.

    Eindeutig auch bei Storno + neuer V1 desselben Zeitraums und bei Rumpfjahren im selben Jahr (``_laufende_nummer_kette``). Nichts wird gespeichert: die Nummer steht beim Erzeugen
    im revisionssicheren PDF (wird nie neu gerendert) und ergibt sich aus unveraenderlichen Daten (``verbucht_am`` der Ketten-Wurzeln) immer gleich."""
    if not ma.umsatzsteuer_option:
        return None
    return f'BK{ma.abrechnung.zeitraum_bis:%Y}-{ma.mietvertrag.vertragsnummer}-{_laufende_nummer_kette(ma)}-V{ma.abrechnung.version}'


def verwendungszweck(vertragsnummer: str) -> str:
    """Verwendungszweck der Nachzahlung - derselbe Text im Anschreiben (Seed-Vorlage) und im PDF."""
    return f'Betriebskostenabrechnung Vertrag {vertragsnummer}'


def _dokument_dateiname(ma) -> str:
    objektnr = re.sub(r'[^\w.-]', '-', ma.abrechnung.objekt.objektnummer or 'objekt')
    vertragsnr = re.sub(r'[^\w.-]', '-', ma.mietvertrag.vertragsnummer or 'vertrag')
    return f'BK_{objektnr}_{ma.abrechnung.zeitraum_bis:%Y}_{vertragsnr}_V{ma.abrechnung.version}.pdf'


def _richtungsbetrag(ma) -> Decimal:
    """Der Betrag, der im Dokument als Nachzahlung/Guthaben steht: Version 1 das Ergebnis, Korrektur die Differenz zum bisher Abgerechneten."""
    return ma.ergebnis_brutto if ma.abrechnung.version == 1 else ma.buchung_brutto


def _art(betrag: Decimal) -> str:
    if betrag > 0:
        return 'nachzahlung'
    return 'guthaben' if betrag < 0 else 'ausgeglichen'


def _erste_version(abrechnung: MietBKAbrechnung) -> MietBKAbrechnung:
    """Wurzel der Versionskette (V1) ueber ``ersetzt``; Schutz gegen Zyklen."""
    aktuell, gesehen = abrechnung, {abrechnung.pk}
    while aktuell.ersetzt_id is not None and aktuell.ersetzt_id not in gesehen:
        aktuell = MietBKAbrechnung.objects.get(pk=aktuell.ersetzt_id)
        gesehen.add(aktuell.pk)
    return aktuell


def _sortierschluessel(mp):
    art = mp.kostenposition.kostenart
    return (art.betrkv_nr if art.betrkv_nr is not None else 99, art.sortierung, art.bezeichnung, mp.kostenposition.kontonummer, mp.kostenposition.bezeichnung)


def _bankdaten(objekt) -> Optional[dict]:
    from apps.korrespondenz.services.kontext_service import bankkonto_fuer_miete

    konto = bankkonto_fuer_miete(objekt)
    if konto is None or not (konto.iban or '').strip():
        return None
    return {'kontoinhaber': konto.kontoinhaber or objekt.bezeichnung, 'iban': konto.iban, 'bic': konto.bic or ''}


def _anschrift_zeilen_von(person) -> list:
    from apps.korrespondenz.services import anschrift_service

    try:
        return anschrift_service.anschrift_zeilen(person)
    except anschrift_service.AnschriftZuLang:
        return [z for z in (person.name or '').splitlines() if z.strip()] or [str(person)]


def _anschrift(person) -> list:
    """Anschriftenblock des Dokuments: IMMER der Mieter selbst (Name und Anschrift - Leistungsempfaenger, bei Eheleuten beide Namen). Hat der Mieter einen
    Zustellungsbevollmaechtigten, steht dieser nur zusaetzlich als Zeile "zu Haenden von ..." darunter (die Zustellung selbst traegt das Anschreiben)."""
    zeilen = _anschrift_zeilen_von(person)
    adressat = person.zustell_adressat()
    if adressat.pk != person.pk:
        zeilen.append(f'zu Händen von {(adressat.name or str(adressat)).strip()}')
    return zeilen


# ---------------------------------------------------------------------------
# Hindernisse
# ---------------------------------------------------------------------------

def ausgabe_hindernisse(ma, *, final: bool) -> list:
    """Alles, was das Abrechnungsdokument verhindert (Schwere 'hindernis'); leere Liste = erzeugbar. Nur lesend.

    Immer: ``summe_inkonsistent`` (Summe der Mieteranteile weicht von den Kosten der Mieterabrechnung ab: steuerpflichtig netto, steuerfrei brutto) und
    ``ust_bei_steuerfrei`` (steuerfreier Vertrag mit Umsatzsteuer in Kosten/Ergebnis - § 14c UStG). Nur final: ``vermieter_steuerangaben_fehlen``
    (steuerpflichtig) und ``bankkonto_fehlt`` (Nachzahlung)."""
    ma = _lade(ma)
    fehler = []
    nr = ma.mietvertrag.vertragsnummer
    positionen = list(ma.positionen.all())
    if ma.umsatzsteuer_option:
        summe, soll, einheit = sum((p.betrag_netto for p in positionen), D0), ma.kosten_netto, 'netto'
    else:
        summe, soll, einheit = sum((p.betrag_brutto for p in positionen), D0), ma.kosten_brutto, 'brutto'
    if summe != soll:
        fehler.append(_hindernis(
            'summe_inkonsistent',
            f'Vertrag {nr}: Die Summe der Kostenanteile ({summe} €, {einheit}) weicht von den Kosten der Mieterabrechnung ({soll} €) ab; bitte die Abrechnung neu berechnen.',
            mietvertrag_id=ma.mietvertrag_id))
    if not ma.umsatzsteuer_option and (ma.ergebnis_ust != 0 or ma.kosten_ust != 0):
        fehler.append(_hindernis(
            'ust_bei_steuerfrei',
            f'Vertrag {nr}: Ein steuerfreier Vertrag hat keine Umsatzsteuer (§ 14c UStG), die Mieterabrechnung weist aber welche aus; bitte die Abrechnung neu berechnen.',
            mietvertrag_id=ma.mietvertrag_id))
    if final:
        fehler += _hindernisse_final(ma, nr)
    return fehler


def _hindernisse_final(ma, nr: str) -> list:
    fehler = []
    objekt = ma.abrechnung.objekt
    if ma.umsatzsteuer_option and vermieter_steuerangaben_luecken(objekt):
        fehler.append(_hindernis(
            'vermieter_steuerangaben_fehlen',
            f'Vertrag {nr}: Am Objekt fehlen Vermieterangaben für das steuerpflichtige Abrechnungsdokument (Name, Anschrift, Steuernummer oder USt-IdNr.). '
            'Bitte am Objekt pflegen.', mietvertrag_id=ma.mietvertrag_id, fehlend=vermieter_steuerangaben_luecken(objekt)))
    if _art(_richtungsbetrag(ma)) == 'nachzahlung' and _bankdaten(objekt) is None:
        fehler.append(_hindernis(
            'bankkonto_fehlt',
            f'Vertrag {nr}: Für das Objekt ist kein eindeutiges Zahlungsverkehrskonto mit IBAN hinterlegt; die Nachzahlung kann so nicht ausgewiesen werden.',
            mietvertrag_id=ma.mietvertrag_id))
    return fehler


def _pruefe_hindernisse(ma, final: bool) -> None:
    fehler = ausgabe_hindernisse(ma, final=final)
    if fehler:
        raise BKAusgabeHindernisse(fehler)


# ---------------------------------------------------------------------------
# Daten (JSON-sicher)
# ---------------------------------------------------------------------------

def _vermieter(objekt, steuerpflichtig: bool) -> dict:
    name = (objekt.vermieter_name or '').strip()
    anschrift = [z.strip() for z in (objekt.vermieter_anschrift or '').splitlines() if z.strip()]
    fallback = not name
    if fallback:
        name = f'Eigentümer des Objekts {objekt.objektnummer} {objekt.bezeichnung}'.replace('  ', ' ').strip()
    if not anschrift:
        anschrift = [z for z in (objekt.strasse, f'{objekt.plz} {objekt.ort}'.strip()) if z]
    return {
        'name': name, 'anschrift': anschrift, 'fallback': fallback,
        'steuernummer': (objekt.vermieter_steuernummer or '').strip() if steuerpflichtig else '',
        'ust_idnr': (objekt.vermieter_ust_idnr or '').strip() if steuerpflichtig else '',
        'luecken': vermieter_steuerangaben_luecken(objekt) if steuerpflichtig else [],
    }


def _positionszeilen(ma, steuerpflichtig: bool) -> list:
    positionen = sorted(ma.positionen.all(), key=_sortierschluessel)
    anzahl_je_art: dict = {}
    for mp in positionen:
        anzahl_je_art[mp.kostenposition.kostenart_id] = anzahl_je_art.get(mp.kostenposition.kostenart_id, 0) + 1
    zeilen = []
    for mp in positionen:
        kp = mp.kostenposition
        extern = kp.schluessel == 'extern' or (kp.schluessel == 'verbrauch' and bool((kp.herkunft or {}).get('externe_verteilung')))
        bezeichnung = kp.kostenart.bezeichnung
        if anzahl_je_art[kp.kostenart_id] > 1 and kp.bezeichnung:
            bezeichnung = f'{bezeichnung} ({kp.bezeichnung})'
        zeilen.append({
            'kostenart': bezeichnung,
            'schluessel': 'extern' if extern else kp.schluessel,
            'gesamtkosten': _d(kp.betrag_netto if steuerpflichtig else kp.betrag_brutto),
            'wert_gesamt': None if extern else _d_wert(mp.wert_gesamt),
            'wert_nutzer': None if extern else _d_wert(mp.wert_nutzer),
            'tage': mp.tage,
            'anteil': _d(mp.betrag_netto if steuerpflichtig else mp.betrag_brutto),
            'heizkosten': bool(kp.kostenart.heizkosten),
        })
    return zeilen


def _d_wert(wert) -> str:
    return format(Decimal(wert).quantize(Decimal('0.000001')), 'f')


def _summenzeilen(ma, steuerpflichtig: bool) -> list:
    """Die Rechnungszeilen der Ergebnistabelle (vorzeichenbehaftet, Spaltensummen gehen auf): Kostenanteil, Vorauszahlungen, ggf. Rundungsausgleich, Ergebnis."""
    if not steuerpflichtig:
        vz = ma.vz_soll_netto + ma.vz_soll_ust + ma.vz_altsystem_netto + ma.vz_altsystem_ust
        return [
            {'art': 'kosten', 'betrag': _d(ma.kosten_brutto)},
            {'art': 'vorauszahlung', 'betrag': _d(-vz)},
            {'art': 'ergebnis', 'betrag': _d(ma.ergebnis_brutto)},
        ]
    vz_netto, vz_ust = ma.vz_soll_netto + ma.vz_altsystem_netto, ma.vz_soll_ust + ma.vz_altsystem_ust
    zeilen = [
        {'art': 'kosten', 'netto': _d(ma.kosten_netto), 'ust': _d(ma.kosten_ust), 'brutto': _d(ma.kosten_brutto)},
        {'art': 'vorauszahlung', 'netto': _d(-vz_netto), 'ust': _d(-vz_ust), 'brutto': _d(-(vz_netto + vz_ust))},
    ]
    rundung = ma.ergebnis_ust - (ma.kosten_ust - vz_ust)
    if rundung != 0:
        zeilen.append({'art': 'ausgleich', 'netto': _d(D0), 'ust': _d(rundung), 'brutto': _d(rundung)})
    zeilen.append({'art': 'ergebnis', 'netto': _d(ma.ergebnis_netto), 'ust': _d(ma.ergebnis_ust), 'brutto': _d(ma.ergebnis_brutto)})
    return zeilen


def baue_daten(ma, *, entwurf: bool) -> dict:
    """Alle Inhalte des Dokuments als JSON-sicheres Dict - nur gespeicherte Zeilen und Snapshots der Mieterabrechnung (nie Live-Werte des Vertrags).

    ``entwurf``: Abrechnungsdatum ist heute (noch nicht verbucht), fehlende Pflichtangaben stehen als rote Platzhalter statt als Hindernis."""
    ma = _lade(ma)
    abr, objekt, vertrag = ma.abrechnung, ma.abrechnung.objekt, ma.mietvertrag
    steuerpflichtig = bool(ma.umsatzsteuer_option)
    datum = abr.abrechnungsdatum or timezone.localdate()
    zeilen = _positionszeilen(ma, steuerpflichtig)
    betrag = _richtungsbetrag(ma)
    erste = _erste_version(abr)
    korrektur = None
    if abr.version > 1:
        korrektur = {
            'erste_version_datum': erste.abrechnungsdatum.isoformat() if erste.abrechnungsdatum else None,
            'bisher': {'netto': _d(ma.vorher_verbucht_netto), 'ust': _d(ma.vorher_verbucht_ust), 'brutto': _d(ma.vorher_verbucht_brutto)},
            'neu': {'netto': _d(ma.ergebnis_netto), 'ust': _d(ma.ergebnis_ust), 'brutto': _d(ma.ergebnis_brutto)},
            'differenz': {'netto': _d(ma.buchung_netto), 'ust': _d(ma.buchung_ust), 'brutto': _d(ma.buchung_brutto)},
        }
    vz_alt = ma.vz_altsystem_netto + ma.vz_altsystem_ust
    return {
        'entwurf': bool(entwurf),
        'steuerpflichtig': steuerpflichtig,
        'ust_satz': _satz_text(ma.ust_satz) if steuerpflichtig else '',
        'mietverhaeltnis_art': ma.mietverhaeltnis_art,
        'version': abr.version,
        'rechnungsnummer': rechnungsnummer(ma) or '',
        'abrechnungsdatum': datum.isoformat(),
        'zeitraum_von': abr.zeitraum_von.isoformat(), 'zeitraum_bis': abr.zeitraum_bis.isoformat(),
        'nutzung_von': ma.von.isoformat(), 'nutzung_bis': ma.bis.isoformat(), 'nutzung_tage': ma.tage,
        'vertragsnummer': vertrag.vertragsnummer,
        'objekt': {'nummer': objekt.objektnummer, 'bezeichnung': objekt.bezeichnung, 'einheit': vertrag.einheit.einheit_nr},
        'vermieter': _vermieter(objekt, steuerpflichtig),
        'mieter': _anschrift(vertrag.mieter),
        'positionen': zeilen,
        'summenzeilen': _summenzeilen(ma, steuerpflichtig),
        'richtung': _art(betrag),
        'betrag': _d(abs(betrag)),
        'korrektur': korrektur,
        'vz_altsystem': _d(vz_alt) if vz_alt > 0 else '',
        'vz_altsystem_netto': _d(ma.vz_altsystem_netto) if vz_alt > 0 else '',
        'vz_offen': _d(ma.vz_offen) if ma.vz_offen > 0 else '',
        'leerstand': abr.nutzungsabschnitte.filter(leerstand=True).exists(),
        'heizkosten': any(z['heizkosten'] for z in zeilen),
        'faelligkeit_tage': objekt.bk_faelligkeit_tage,
        'bank': _bankdaten(objekt) if _art(betrag) == 'nachzahlung' else None,
    }


# ---------------------------------------------------------------------------
# Darstellung
# ---------------------------------------------------------------------------

def _filters():
    from apps.korrespondenz.services import filters
    return filters


def _ergebnis_text(f, brutto: Decimal) -> str:
    """'Nachzahlung 238,00 €' / 'Guthaben 70,00 €' / 'ausgeglichen (0,00 €)' - ohne Steuerbegriffe."""
    if brutto > 0:
        return f'Nachzahlung {f.euro(brutto)}'
    if brutto < 0:
        return f'Guthaben {f.euro(-brutto)}'
    return f'ausgeglichen ({f.euro(brutto)})'


_ZEILEN_LABEL = {
    'kosten': 'Ihr Kostenanteil',
    'vorauszahlung': 'abzüglich Ihrer Vorauszahlungen',
    'ausgleich': 'Rundungsausgleich Umsatzsteuer',
}


def _summen_fuer_template(f, daten: dict) -> list:
    steuerpflichtig = daten['steuerpflichtig']
    zeilen = []
    for z in daten['summenzeilen']:
        if z['art'] == 'ergebnis':
            brutto = Decimal(z['brutto'] if steuerpflichtig else z['betrag'])
            art = {'nachzahlung': 'Nachzahlung', 'guthaben': 'Guthaben'}.get(_art(brutto), 'ausgeglichen')
            label = ('Ergebnis (Gesamt nach Korrektur): ' if daten['version'] > 1 else 'Ergebnis: ') + art
        else:
            label = _ZEILEN_LABEL[z['art']]
        eintrag = {'label': label, 'ergebnis': z['art'] == 'ergebnis'}
        if steuerpflichtig:
            eintrag.update(netto=f.euro(Decimal(z['netto'])), ust=f.euro(Decimal(z['ust'])), brutto=f.euro(Decimal(z['brutto'])))
        else:
            eintrag['betrag'] = f.euro(Decimal(z['betrag']))
        zeilen.append(eintrag)
    return zeilen


def _korrektur_fuer_template(f, daten: dict) -> Optional[dict]:
    k = daten['korrektur']
    if k is None:
        return None
    steuerpflichtig = daten['steuerpflichtig']
    ausgabe = {'kopf': 'Korrektur: Vergleich mit der bisherigen Abrechnung'}
    zeilen = []
    for schluessel, label in (('bisher', 'Bisher abgerechnet'), ('neu', 'Neues Ergebnis'), ('differenz', 'Differenz')):
        werte = {n: Decimal(v) for n, v in k[schluessel].items()}
        eintrag = {'label': label, 'text': _ergebnis_text(f, werte['brutto'])}
        if steuerpflichtig:
            eintrag.update(netto=f.euro(werte['netto']), ust=f.euro(werte['ust']), brutto=f.euro(werte['brutto']))
        zeilen.append(eintrag)
    ausgabe['zeilen'] = zeilen
    return ausgabe


def _hinweise_fuer_template(f, daten: dict) -> list:
    """Die festen Textbloecke (Freigabe Anwalt P9 offen); steuerfrei ohne jeden Steuerbegriff."""
    steuerpflichtig = daten['steuerpflichtig']
    bloecke = []
    if daten['leerstand']:
        bloecke.append('Für Zeiten, in denen Einheiten im Abrechnungszeitraum leer standen, wurden keine Kosten auf Sie umgelegt; diese trägt der Vermieter.')
    if daten['heizkosten']:
        bloecke.append('Die Heiz- und Warmwasserkosten sind mit dem vom Messdienst für Sie ermittelten Betrag aufgeführt. Die ausführliche Abrechnung des Messdienstes '
                       'ist diesem Schreiben nicht automatisch beigefügt; wir stellen sie Ihnen auf Anfrage gern zur Verfügung.')
    vz = 'Ihre Vorauszahlungen wurden von den umgelegten Kosten abgezogen.'
    if daten['vz_altsystem']:
        betrag = daten['vz_altsystem_netto'] if steuerpflichtig else daten['vz_altsystem']
        vz += f' Darin enthalten sind Vorauszahlungen aus dem früheren Abrechnungssystem in Höhe von {f.euro(Decimal(betrag))}' + (' (netto).' if steuerpflichtig else '.')
    if daten['vz_offen']:
        vz += (f' Von den abgezogenen Vorauszahlungen sind bisher {f.euro(Decimal(daten["vz_offen"]))} nicht bei uns eingegangen. '
               'Dieser Betrag bleibt als offene Forderung bestehen und ist nicht Teil des Ergebnisses dieser Abrechnung.')
    bloecke.append(vz)
    bloecke.append('Die der Abrechnung zugrunde liegenden Belege können Sie nach Terminabsprache bei uns einsehen (§ 259 BGB).')
    if daten['mietverhaeltnis_art'] == 'wohnraum':
        bloecke.append('Einwendungen gegen diese Abrechnung müssen Sie uns spätestens bis zum Ablauf des zwölften Monats nach Zugang der Abrechnung mitteilen '
                       '(§ 556 Abs. 3 Satz 5 BGB).')
    else:
        bloecke.append('Etwaige Einwendungen gegen diese Abrechnung bitten wir Sie, uns innerhalb von zwölf Monaten nach Zugang schriftlich mitzuteilen.')
    return bloecke


def _ergebnis_absatz(f, daten: dict) -> dict:
    """Nachzahlung (mit Zahlungsangaben), Guthaben oder ausgeglichen - mit relativer Faelligkeit (N53, kein festes Datum)."""
    art, betrag = daten['richtung'], Decimal(daten['betrag'])
    korrektur = daten['version'] > 1
    if art == 'nachzahlung':
        text = (f'Es ergibt sich {"aus der Korrektur " if korrektur else ""}eine Nachzahlung von {f.euro(betrag)}. Bitte überweisen Sie den Betrag innerhalb von '
                f'{daten["faelligkeit_tage"]} Tagen nach Zugang dieser Abrechnung auf das folgende Konto.')
        zweck = verwendungszweck(daten['vertragsnummer'])
        bank = daten['bank']
        zahlung = {'kontoinhaber': bank['kontoinhaber'], 'iban': f.iban(bank['iban']), 'bic': bank['bic'], 'zweck': zweck} if bank else {'fehlt': True, 'zweck': zweck}
        return {'art': art, 'text': text, 'zahlung': zahlung}
    if art == 'guthaben':
        text = (f'Das Guthaben von {f.euro(betrag)} haben wir Ihrem Mieterkonto gutgeschrieben. Über Auszahlung oder Verrechnung informieren wir Sie gesondert.')
        return {'art': art, 'text': text, 'zahlung': None}
    if korrektur:               # Differenz 0: "ausgeglichen" waere irrefuehrend (die Version davor hat ja ein Ergebnis); steuerfrei wie steuerpflichtig ohne Steuerbegriff
        return {'art': art, 'zahlung': None, 'text': 'Gegenüber der bisherigen Abrechnung ergibt sich keine Änderung; die bisherige Forderung bzw. das bisherige Guthaben bleibt bestehen.'}
    return {'art': art, 'text': 'Die Abrechnung ist ausgeglichen: Es ergibt sich weder eine Nachzahlung noch ein Guthaben.', 'zahlung': None}


def baue_template_kontext(daten: dict) -> dict:
    from apps.korrespondenz.services import brief_layout_service

    f = _filters()
    steuerpflichtig = daten['steuerpflichtig']
    von, bis = date.fromisoformat(daten['zeitraum_von']), date.fromisoformat(daten['zeitraum_bis'])
    nutzung_von, nutzung_bis = date.fromisoformat(daten['nutzung_von']), date.fromisoformat(daten['nutzung_bis'])
    korrektur = daten['korrektur']
    if korrektur is not None:
        erste = korrektur['erste_version_datum']
        titel = f'Korrektur (Version {daten["version"]}) der Abrechnung' + (f' vom {f.datum(erste)}' if erste else '')
    else:
        titel = None
    schluessel = []
    for z in daten['positionen']:
        if z['schluessel'] not in schluessel:
            schluessel.append(z['schluessel'])
    zeilen = []
    for z in daten['positionen']:
        einheit = EINHEIT_TEXT.get(z['schluessel'], '')
        zeilen.append({
            'kostenart': z['kostenart'], 'gesamtkosten': f.euro(Decimal(z['gesamtkosten'])), 'schluessel': SCHLUESSEL_TEXT[z['schluessel']],
            'wert_gesamt': f'{_zahl(z["wert_gesamt"])} {einheit}'.strip() if z['wert_gesamt'] is not None else '–',
            'wert_nutzer': f'{_zahl(z["wert_nutzer"])} {einheit}'.strip() if z['wert_nutzer'] is not None else '–',
            'tage': z['tage'], 'anteil': f.euro(Decimal(z['anteil'])),
        })
    vermieter = daten['vermieter']
    entwurf = daten['entwurf']
    return {
        'schrift_regular': brief_layout_service.font_url('LiberationSans-Regular.ttf'),
        'schrift_bold': brief_layout_service.font_url('LiberationSans-Bold.ttf'),
        'entwurf': entwurf, 'entwurf_kopf': ENTWURF_KOPF,
        'steuerpflichtig': steuerpflichtig,
        'ust_satz': daten['ust_satz'],
        'titel': f'Betriebskostenabrechnung {f.datum(von)} – {f.datum(bis)}',
        'korrektur_titel': titel,
        'abrechnungsdatum': f.datum(daten['abrechnungsdatum']),
        'rechnungsnummer': daten['rechnungsnummer'],
        'vertragsnummer': daten['vertragsnummer'],
        'objekt': daten['objekt'],
        'vermieter': vermieter,
        'mieter': daten['mieter'],
        'zeitraum': f'{f.datum(von)} – {f.datum(bis)}',
        'nutzung_abweichend': (nutzung_von, nutzung_bis) != (von, bis),
        'nutzung': f'{f.datum(nutzung_von)} – {f.datum(nutzung_bis)} ({daten["nutzung_tage"]} Tage)',
        'positionen': zeilen,
        'erlaeuterungen': [SCHLUESSEL_ERLAEUTERUNG[s] for s in schluessel],
        'zeitanteilig_hinweis': any(z['wert_gesamt'] is not None for z in daten['positionen']),
        'summen': _summen_fuer_template(f, daten),
        'korrektur': _korrektur_fuer_template(f, daten),
        'ergebnis': _ergebnis_absatz(f, daten),
        'hinweise': _hinweise_fuer_template(f, daten),
        'fusszeile': (f'Betriebskostenabrechnung {f.datum(von)} – {f.datum(bis)} · Vertrag {daten["vertragsnummer"]}'
                      + (f' · {daten["rechnungsnummer"]}' if daten['rechnungsnummer'] else '')),
    }


def rendere_pdf(daten: dict) -> bytes:
    """Rendert die Daten zu einem (ggf. mehrseitigen) PDF."""
    from apps.korrespondenz.services import pdf_service

    return pdf_service.html_zu_pdf(render_to_string(TEMPLATE, baue_template_kontext(daten)))


# ---------------------------------------------------------------------------
# Entwurf und gespeichertes PDF
# ---------------------------------------------------------------------------

def entwurf_pdf(ma) -> bytes:
    """Entwurfs-PDF (Wasserzeichen, Kopfzeile "ENTWURF"): Kopfstatus berechnet/geprueft - oder verbucht ohne Dokument; sonst ``BKAusgabeKonflikt`` (409).
    Schreibt nichts, haengt an keinem Schalter."""
    ma = _lade(ma)
    status = ma.abrechnung.status
    if not (status in STATUS_ENTWURF or (status == 'verbucht' and ma.dokument_id is None)):
        anzeige = dict(MietBKAbrechnung.STATUS_CHOICES)[status]
        raise BKAusgabeKonflikt(f'Für eine Abrechnung im Status „{anzeige}“ gibt es keinen Entwurf des Abrechnungsdokuments.')
    _pruefe_hindernisse(ma, final=False)
    return rendere_pdf(baue_daten(ma, entwurf=True))


def _lese_dokument(dokument) -> bytes:
    """Das gespeicherte PDF; Abweichung von der gespeicherten Pruefsumme oder fehlende Datei -> ``BKAusgabeKonflikt('dokument_pruefsumme')``."""
    try:
        with dokument.datei.open('rb') as datei:
            inhalt = datei.read()
    except (OSError, ValueError) as exc:
        raise BKAusgabeKonflikt(f'Das gespeicherte Abrechnungsdokument ist nicht lesbar: {exc}', 'dokument_pruefsumme') from exc
    if dokument.sha256 and hashlib.sha256(inhalt).hexdigest() != dokument.sha256:
        raise BKAusgabeKonflikt('Das gespeicherte Abrechnungsdokument stimmt nicht mehr mit seiner Prüfsumme überein.', 'dokument_pruefsumme')
    return inhalt


def pdf_bytes(ma) -> tuple:
    """``(bytes, 'final')`` aus dem DMS (sha256-Abgleich), wenn die Mieterabrechnung ein Dokument hat, sonst ``(bytes, 'entwurf')``."""
    ma = _lade(ma)
    if ma.dokument_id is not None:
        return _lese_dokument(ma.dokument), 'final'
    return entwurf_pdf(ma), 'entwurf'


# ---------------------------------------------------------------------------
# Finales PDF (revisionssichere Ablage)
# ---------------------------------------------------------------------------

def _pruefe_final_erlaubt(ma) -> None:
    verbuchung.pruefe_bk_aktiv()
    if ma.umsatzsteuer_option:
        verbuchung.pruefe_bk_ust_aktiv()


def _lege_dokument_ab(ma, pdf: bytes, user):
    from apps.dokumente.models import Dokument

    abr = ma.abrechnung
    dateiname = _dokument_dateiname(ma)
    titel = f'Betriebskostenabrechnung {abr.zeitraum_von:%d.%m.%Y} – {abr.zeitraum_bis:%d.%m.%Y}, Vertrag {ma.mietvertrag.vertragsnummer}'
    if abr.version > 1:
        titel += f', Version {abr.version}'
    return Dokument.objects.create(
        datei=ContentFile(pdf, name=dateiname), dateiname=dateiname, titel=titel[:200], kategorie=DOKUMENT_KATEGORIE, dokument_typ='abrechnung',
        beschreibung=f'Abrechnung {abr.zeitraum_von:%d.%m.%Y} – {abr.zeitraum_bis:%d.%m.%Y} (Version {abr.version})',
        dokument_datum=abr.abrechnungsdatum, person_id=ma.mietvertrag.mieter_id, hochgeladen_von=user,
        sha256=hashlib.sha256(pdf).hexdigest(), revisionssicher=True, revisionssicher_seit=timezone.now(),
    )


def _sperre_fuer_ausgabe(ma) -> MietBKMieterabrechnung:
    """Objekt (no_key) -> MietBKAbrechnung -> MietBKMieterabrechnung (frisch gelesen und gesperrt); NIE der Mietvertrag."""
    abrechnung_id = MietBKMieterabrechnung.objects.filter(pk=ma.pk).values_list('abrechnung_id', flat=True).first()
    if abrechnung_id is None:
        raise ValidationError('Die Mieterabrechnung wurde nicht gefunden.')
    verbuchung._sperre_objekt_und_abrechnung(abrechnung_id)
    return MietBKMieterabrechnung.objects.select_for_update(of=('self',)).get(pk=ma.pk)


@transaction.atomic
def erzeuge_final_pdf(ma, user):
    """Erzeugt das finale PDF der Mieterabrechnung als revisionssicheres ``Dokument`` und verknuepft es (``ma.dokument``) - genau einmal.

    Reihenfolge: (1) ``pruefe_bk_aktiv()`` (Schalter UND harte Code-Sperre; steuerpflichtig zusaetzlich ``pruefe_bk_ust_aktiv()``), (2) Sperren Objekt ->
    Abrechnung -> Mieterabrechnung, (3) Kopfstatus 'verbucht'/'versendet' sonst ``BKAusgabeKonflikt`` (409), (4) idempotent: ist schon ein Dokument gesetzt,
    wird es zurueckgegeben, (5) Hindernisse (``BKAusgabeHindernisse``, 400), Daten, Rendern, (6) Dokument mit sha256, Kontext nur ``person`` = Mieter,
    (7) ``ma.dokument`` setzen (die Whitelist der Mieterabrechnung erlaubt das)."""
    if user is None:
        raise ValidationError('Zum Erzeugen des Dokuments ist ein Benutzer erforderlich.')
    ma = _lade(ma)
    _pruefe_final_erlaubt(ma)
    gesperrt = _sperre_fuer_ausgabe(ma)
    ma = _lade(gesperrt)
    status = ma.abrechnung.status
    if status not in STATUS_FINAL:
        anzeige = dict(MietBKAbrechnung.STATUS_CHOICES)[status]
        raise BKAusgabeKonflikt(f'Das finale Abrechnungsdokument gibt es erst für eine verbuchte Abrechnung (Status „{anzeige}“).')
    if ma.dokument_id is not None:
        return ma.dokument
    _pruefe_hindernisse(ma, final=True)
    pdf = rendere_pdf(baue_daten(ma, entwurf=False))
    dokument = _lege_dokument_ab(ma, pdf, user)
    ma.dokument = dokument
    ma.save(update_fields=['dokument'])
    return dokument


def erzeuge_final_pdfs(abrechnung, user, mieterabrechnung_ids=None) -> list:
    """Finale PDFs fuer alle (oder die genannten) Mieterabrechnungen der Abrechnung. Alle Pruefungen laufen VOR dem ersten Schreiben: Schalter, Status und die
    Hindernisse ALLER Mieter (eine Liste; bei einem Hindernis wird nichts erzeugt). Danach je Mieterabrechnung ``erzeuge_final_pdf``: je Zeile atomar und idempotent,
    NICHT atomar ueber alle. Bricht der Lauf mittendrin ab (z. B. paralleler Storno), bleiben die schon erzeugten Dokumente bestehen (revisionssicher, keine verwaisten
    Dateien) und ein erneuter Aufruf ergaenzt nur den Rest."""
    abrechnung = MietBKAbrechnung.objects.get(pk=getattr(abrechnung, 'pk', abrechnung))
    zeilen = list(MietBKMieterabrechnung.objects.filter(abrechnung=abrechnung).select_related('mietvertrag').order_by('von', 'mietvertrag__vertragsnummer', 'pk'))
    if mieterabrechnung_ids is not None:
        gewaehlt = {str(i) for i in mieterabrechnung_ids}
        fremde = gewaehlt - {str(z.pk) for z in zeilen}
        if fremde:
            raise ValidationError('Mindestens eine Mieterabrechnung gehört nicht zu dieser Abrechnung.')
        zeilen = [z for z in zeilen if str(z.pk) in gewaehlt]
    if not zeilen:
        raise ValidationError('Es gibt keine Mieterabrechnung, für die ein Dokument erzeugt werden kann.')
    verbuchung.pruefe_bk_aktiv()
    if any(z.umsatzsteuer_option for z in zeilen):
        verbuchung.pruefe_bk_ust_aktiv()
    if abrechnung.status not in STATUS_FINAL:
        anzeige = dict(MietBKAbrechnung.STATUS_CHOICES)[abrechnung.status]
        raise BKAusgabeKonflikt(f'Das finale Abrechnungsdokument gibt es erst für eine verbuchte Abrechnung (Status „{anzeige}“).')
    fehler = []
    for z in zeilen:
        if z.dokument_id is None:
            fehler += ausgabe_hindernisse(z, final=True)
    if fehler:
        raise BKAusgabeHindernisse(fehler)
    return [erzeuge_final_pdf(z, user) for z in zeilen]


# ---------------------------------------------------------------------------
# Sammel-PDF und Belegliste
# ---------------------------------------------------------------------------

def sammel_pdf(abrechnung) -> tuple:
    """Alle Mieterabrechnungen einer Version in EINEM PDF (``(bytes, 'final'|'entwurf')``; 'final' nur, wenn alle schon ein gespeichertes Dokument haben).
    Nur zum Ansehen/Drucken, nie im DMS. Ohne Entwurfsfaehigkeit (z. B. Status entwurf) ``BKAusgabeKonflikt`` (409)."""
    import pymupdf

    abrechnung = MietBKAbrechnung.objects.get(pk=getattr(abrechnung, 'pk', abrechnung))
    zeilen = list(MietBKMieterabrechnung.objects.filter(abrechnung=abrechnung).select_related('mietvertrag').order_by('von', 'mietvertrag__vertragsnummer', 'pk'))
    if not zeilen:
        raise BKAusgabeKonflikt('Die Abrechnung hat noch keine Mieterabrechnungen (bitte zuerst berechnen).', 'status')
    teile = [pdf_bytes(z) for z in zeilen]
    with pymupdf.open() as ziel:
        for inhalt, _art_pdf in teile:
            with pymupdf.open(stream=inhalt, filetype='pdf') as quelle:
                ziel.insert_pdf(quelle)
        ergebnis = ziel.tobytes(deflate=True)
    return ergebnis, ('final' if all(art == 'final' for _b, art in teile) else 'entwurf')


def _herkunft_zeilen(positionen: list) -> dict:
    """Je Kostenposition die Belege (Datum, Belegnummer, Kreditor, Rechnungsnummer, Betrag) aus ``herkunft['buchungen']`` - Buchungen/Rechnungen in zwei Abfragen."""
    from apps.buchhaltung.models import Buchung
    from apps.rechnungen.models import Rechnung

    buchung_ids, rechnung_ids = set(), set()
    for p in positionen:
        for b in (p.herkunft or {}).get('buchungen', []):
            buchung_ids.add(b['buchung_id'])
            if b.get('rechnung_id'):
                rechnung_ids.add(b['rechnung_id'])
    buchungen = {str(b.pk): b for b in Buchung.objects.filter(pk__in=buchung_ids)}
    rechnungen = {str(r.pk): r for r in Rechnung.objects.filter(pk__in=rechnung_ids).select_related('kreditor')}
    f = _filters()
    ergebnis = {}
    for p in positionen:
        zeilen = []
        for b in (p.herkunft or {}).get('buchungen', []):
            buchung, rechnung = buchungen.get(b['buchung_id']), rechnungen.get(b.get('rechnung_id') or '')
            beleg_datum = (rechnung.rechnungsdatum if rechnung is not None and rechnung.rechnungsdatum else (buchung.buchungsdatum if buchung is not None else None))
            kreditor = ''
            if rechnung is not None:
                kreditor = rechnung.kreditor.name if rechnung.kreditor_id else rechnung.lieferant_name
            zeilen.append({
                'datum': f.datum(beleg_datum) if beleg_datum else '', 'belegnr': buchung.belegnr if buchung is not None else '', 'kreditor': kreditor or '',
                'rechnungsnr': (rechnung.rechnungsnummer if rechnung is not None else '') or '', 'betrag': f.euro(Decimal(b['brutto'])),
            })
        zeilen.sort(key=lambda z: (z['datum'][6:] + z['datum'][3:5] + z['datum'][:2], z['belegnr']))
        ergebnis[p.pk] = zeilen
    return ergebnis


_QUELLE_TEXT = {
    'buchungen': 'Aus den Buchungen', 'manuell': 'Manuell erfasst', 'extern_heizkosten': 'Heizkosten laut Messdienst', 'weg_abrechnung': 'Aus der WEG-Abrechnung',
}


def belegliste_pdf(abrechnung) -> bytes:
    """Belegliste einer Abrechnung als PDF: je Kostenposition die Herkunft (Belegdatum, Belegnummer, Kreditor, Rechnungsnummer, Betrag); manuelle und externe Positionen
    mit Begruendung. Keine Personendaten (auch keine anderer Mieter), kein freier Buchungstext. Nur lesend, in jedem Status; nur zum Herunterladen (N61)."""
    from apps.korrespondenz.services import brief_layout_service, pdf_service

    f = _filters()
    abrechnung = MietBKAbrechnung.objects.select_related('objekt').get(pk=getattr(abrechnung, 'pk', abrechnung))
    positionen = list(MietBKKostenposition.objects.filter(abrechnung=abrechnung).select_related('kostenart').order_by('kostenart__betrkv_nr', 'kontonummer', 'bezeichnung'))
    herkunft = _herkunft_zeilen(positionen)
    objekt = abrechnung.objekt
    gruppen = []
    for p in positionen:
        gruppen.append({
            'bezeichnung': p.bezeichnung, 'kostenart': p.kostenart.bezeichnung, 'quelle': _QUELLE_TEXT.get(p.quelle, p.quelle), 'betrag': f.euro(p.betrag_brutto),
            'begruendung': p.begruendung if p.quelle != 'buchungen' else '', 'belege': herkunft[p.pk],
        })
    kontext = {
        'schrift_regular': brief_layout_service.font_url('LiberationSans-Regular.ttf'),
        'schrift_bold': brief_layout_service.font_url('LiberationSans-Bold.ttf'),
        'titel': f'Belegliste zur Betriebskostenabrechnung {f.datum(abrechnung.zeitraum_von)} – {f.datum(abrechnung.zeitraum_bis)}',
        'objekt': f'{objekt.objektnummer} {objekt.bezeichnung}'.strip(), 'version': abrechnung.version,
        'status': abrechnung.get_status_display(), 'gruppen': gruppen,
    }
    return pdf_service.html_zu_pdf(render_to_string(TEMPLATE_BELEGLISTE, kontext))
