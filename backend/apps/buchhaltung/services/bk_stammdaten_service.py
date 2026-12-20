"""Betriebskostenabrechnung Mieter (Phase 6a/6b-1): Stammdaten - Kostenzuordnung, Vorbelegung, Hindernisse.

NUR Stammdaten und Pruefungen: keine Berechnung, keine Buchung. Ab 6b-1 liest die Abrechnung ``bk_hindernisse(objekt, von, bis)``
(zeitraumbezogen, blockierend); ``bk_zuordnung_hindernisse(objekt)`` bleibt fuer die Stammdatenseite der 6a (nur die Stammdaten-Pruefungen).

* ``vorbelegung(objekt)`` - Vorschläge für noch nicht zugeordnete Kostenkonten 50100-50800 (Tabelle ``KONTO_ZU_KOSTENART``).
  Der Verteilerschlüssel ist der Objekt-Schlüssel mit ``vs_typ='flaeche'`` (nur wenn genau ein aktiver existiert), NIE der
  Konto-Schlüssel des Musterkontenrahmens (dort überall 010 = MEA).
* ``uebernehme_vorbelegung(objekt, user)`` - legt Vorschläge an, überschreibt nie.
* ``pruefe_zuordnung(...)`` - Validierung für Modell, Serializer und Admin (deutsche, laienverständliche Meldungen).
* ``bk_hindernisse(objekt, von, bis)`` / ``bk_zuordnung_hindernisse(objekt)`` - nur lesend.

Es wird KEIN Konto für die Grundsteuer angelegt (Freigabe N16 steht aus): die Kostenart ``grundsteuer`` existiert im Seed und
wird nur zugeordnet, wenn der Nutzer ein vorhandenes Konto wählt.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q

from apps.buchhaltung.models import BKKostenart, BKKostenzuordnung
from apps.konten.models import Konto
from apps.objekte.models import Einheit, Objekt, Verteilerschluessel, VerteilerschluesselWert, Wirtschaftsjahr

from .jahresabrechnung.verteilerschluessel_service import VerteilerschluesselFehler, alle_werte_und_gesamt

MIETOBJEKT_TYPEN = ('ZH', 'SEV')

# Konto (Musterkontenrahmen Miete) -> Kostenart-Code. Summierungskonto 50299 fehlt bewusst (nicht bebuchbar).
# Heizkosten-/Warmwasser-Konten ordnen sich 'heizung' zu (HeizkostenV, Beträge kommen in Phase 6 vom Messdienst).
KONTO_ZU_KOSTENART = {
    '50100': 'hauswart',
    '50110': 'gebaeudereinigung_ungeziefer',
    '50120': 'strassenreinigung_muell',      # Winterdienst
    '50130': 'gartenpflege',
    '50200': 'strassenreinigung_muell',
    '50210': 'entwaesserung',                # Niederschlagwasser
    '50230': 'strassenreinigung_muell',
    '50240': 'beleuchtung',                  # Allgemeinstrom
    '50300': 'wasserversorgung',
    '50310': 'entwaesserung',
    '50320': 'heizung',
    '50330': 'heizung',                      # Messdienst/Gerätemiete
    '50340': 'heizung',
    '50350': 'schornsteinreinigung',
    '50360': 'heizung',
    '50390': 'schornsteinreinigung',         # Feuerstättenbescheid
    '50400': 'aufzug',
    '50500': 'sonstige_betriebskosten',
    '50510': 'sonstige_betriebskosten',
    '50520': 'sonstige_betriebskosten',
    '50530': 'sonstige_betriebskosten',
    '50540': 'sonstige_betriebskosten',
    '50550': 'sonstige_betriebskosten',
    '50560': 'sonstige_betriebskosten',
    '50590': 'gebaeudereinigung_ungeziefer', # Schädlingsbekämpfung
    '50600': 'kabel',
    '50700': 'versicherung',
    '50800': 'sonstige_betriebskosten',      # Legionellenprüfung
}

# Schlüsselarten, die einen Verteilerschlüssel des Objekts brauchen (CRUD-Validierung; in der Vorbelegung darf er fehlen = Hindernis).
SCHLUESSELARTEN_MIT_VS = ('flaeche', 'mea', 'direkt')
# Schlüsselart -> erforderlicher vs_typ des gewählten Verteilerschlüssels (wenn einer gewählt ist).
ART_ZU_VS_TYP = {'flaeche': 'flaeche', 'mea': 'mea', 'direkt': 'direkt', 'verbrauch': 'verbrauch'}
VS_ARTEN_FUER_WERTEPRUEFUNG = ('flaeche', 'mea', 'direkt', 'verbrauch')

BK_KONTO_VON, BK_KONTO_BIS = 50000, 50999     # Hindernis: Betriebskostenkonten ohne Zuordnung
ZUORDNUNG_KONTO_VON, ZUORDNUNG_KONTO_BIS = 50000, 55999   # zuordenbar: Betriebskosten + Verwaltung/Instandhaltung (Gewerbe-Zusatz)
VERWALTUNG_KONTO_VON = 55000                                # ab hier Verwaltung/Instandhaltung: nur Kostenarten mit gewerbe_zusatz
ERLOESKONTO_BK = '41610'                                    # Erlöse BK-Abrechnung (6a)
D0 = Decimal('0.00')


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------

def bk_kostenquelle_empfehlung(objekt_typ: str) -> str:
    """Empfehlung (nicht erzwungen): SEV 'manuell' (Kosten aus der WEG-Hausgeldabrechnung), sonst 'buchungen'."""
    return 'manuell' if objekt_typ == 'SEV' else 'buchungen'


def bezugs_wirtschaftsjahr(objekt: Objekt) -> Optional[Wirtschaftsjahr]:
    """Neuestes offenes Wirtschaftsjahr des Objekts, sonst das neueste; None, wenn keines existiert."""
    qs = Wirtschaftsjahr.objects.filter(objekt=objekt)
    return qs.filter(status='offen').order_by('-jahr').first() or qs.order_by('-jahr').first()


def wirtschaftsjahr_fuer_zeitraum(objekt: Objekt, von: date, bis: date) -> Optional[Wirtschaftsjahr]:
    """Das Wirtschaftsjahr des Objekts, das den ganzen Zeitraum ``von``..``bis`` enthaelt; sonst None."""
    for wj in Wirtschaftsjahr.objects.filter(objekt=objekt).order_by('jahr'):
        if wj.beginn_datum <= von and bis <= wj.ende_datum:
            return wj
    return None


def gueltige_zuordnungen(objekt: Objekt, stichtag: date) -> dict[str, BKKostenzuordnung]:
    """Je Kontonummer die am Stichtag gueltige Zuordnung: die juengste mit ``gueltig_ab <= stichtag`` (nur lesend).

    Spaetere Zuordnungen (``gueltig_ab > stichtag``) zaehlen nicht; ``umlegen=False`` ist eine gueltige Zuordnung (Konto bewusst nicht umgelegt).
    """
    je_konto: dict[str, BKKostenzuordnung] = {}
    qs = (BKKostenzuordnung.objects.filter(objekt=objekt, gueltig_ab__lte=stichtag)
          .select_related('kostenart', 'verteilerschluessel').order_by('kontonummer', 'gueltig_ab'))
    for z in qs:
        je_konto[z.kontonummer] = z       # aufsteigend nach gueltig_ab: die juengste ueberschreibt
    return je_konto


def _kostenkonten(objekt: Objekt, von: int, bis: int, wj: Optional[Wirtschaftsjahr] = None) -> list[Konto]:
    """Bebuchbare, aktive Konten im Nummernbereich im Wirtschaftsjahr ``wj`` (Standard: Bezugs-Wirtschaftsjahr; ohne Summierungskonten)."""
    wj = wj or bezugs_wirtschaftsjahr(objekt)
    if wj is None:
        return []
    konten = Konto.objects.filter(wirtschaftsjahr=wj, aktiv=True).exclude(kontoart=Konto.Kontoart.SUMMIERUNG)
    return sorted(
        (k for k in konten if k.kontonummer.isdigit() and von <= int(k.kontonummer) <= bis),
        key=lambda k: k.kontonummer,
    )


def _standard_gueltig_ab(objekt: Objekt) -> date:
    """Gültig-ab der Vorbelegung: Beginn des ältesten Wirtschaftsjahres (deckt die Historie), sonst Verwaltungsbeginn."""
    erstes = Wirtschaftsjahr.objects.filter(objekt=objekt).order_by('jahr').first()
    return erstes.beginn_datum if erstes else objekt.verwaltung_seit


def _flaechen_schluessel(objekt: Objekt) -> Optional[Verteilerschluessel]:
    """Der Objekt-Schlüssel mit vs_typ 'flaeche', falls genau ein aktiver existiert; sonst None (nie raten)."""
    treffer = list(Verteilerschluessel.objects.filter(objekt=objekt, vs_typ='flaeche', aktiv=True)[:2])
    return treffer[0] if len(treffer) == 1 else None


# ---------------------------------------------------------------------------
# Validierung
# ---------------------------------------------------------------------------

def pruefe_zuordnung(objekt, kontonummer, kostenart, verteilerschluessel, schluessel_art) -> None:
    """Prüft eine Kostenzuordnung; ValidationError({feld: meldung}). Bricht nichts ab, schreibt nichts."""
    fehler: dict[str, str] = {}
    if objekt.objekt_typ not in MIETOBJEKT_TYPEN:
        fehler['objekt'] = 'Betriebskosten für Mieter gibt es nur bei Zinshaus- und Sondereigentumsobjekten (ZH/SEV), nicht bei einer WEG.'
    fehler.update(_konto_fehler(objekt, kontonummer))
    if not kostenart.aktiv:
        fehler['kostenart'] = f'Die Kostenart „{kostenart.bezeichnung}“ ist nicht mehr aktiv und kann nicht neu zugeordnet werden.'
    elif _ist_verwaltungskonto(kontonummer) and not kostenart.gewerbe_zusatz:
        fehler['kostenart'] = (
            f'Das Konto {kontonummer} (Verwaltung/Instandhaltung) kann nur einer Gewerbe-Zusatzkostenart zugeordnet werden '
            f'(Verwaltungskosten oder Instandhaltung Gemeinschaftsflächen), nicht „{kostenart.bezeichnung}“.'
        )
    fehler.update(_schluessel_fehler(objekt, verteilerschluessel, schluessel_art))
    if fehler:
        raise ValidationError(fehler)


def _ist_verwaltungskonto(kontonummer) -> bool:
    nummer = (kontonummer or '').strip()
    return nummer.isdigit() and int(nummer) >= VERWALTUNG_KONTO_VON


def zuordnung_warnungen(objekt, kontonummer, kostenart, schluessel_art) -> list[str]:
    """Nur die Hinweistexte (siehe ``_zuordnung_warnungen_mit_code``)."""
    return [text for _code, text in _zuordnung_warnungen_mit_code(objekt, kontonummer, kostenart, schluessel_art)]


def _zuordnung_warnungen_mit_code(objekt, kontonummer, kostenart, schluessel_art) -> list[tuple[str, str]]:
    """Hinweise zu einer Zuordnung (nicht blockierend; ``pruefe_zuordnung`` bleibt für harte Fehler zuständig).

    * Konto der Messdienst-Abrechnung (``arge_konto``, Heiz-/Wasserkosten) mit anderer Schlüsselart als 'extern': Gefahr der Doppelumlage.
    * Gewerbe-Zusatzart auf einem Betriebskostenkonto (50xxx).
    """
    nummer = (kontonummer or '').strip()
    warnungen = []
    if schluessel_art != 'extern' and Konto.objects.filter(wirtschaftsjahr__objekt=objekt, kontonummer=nummer, arge_konto=True).exists():
        warnungen.append(('arge_konto_ohne_extern',
            f'Das Konto {nummer} gehört zur Heiz-/Wasserkostenabrechnung des Messdienstes. Die Kosten werden dort schon je Nutzer verteilt; '
            'mit einer anderen Schlüsselart als „Extern“ würden sie doppelt umgelegt.'
        ))
    if kostenart.gewerbe_zusatz and nummer.isdigit() and int(nummer) < VERWALTUNG_KONTO_VON:
        warnungen.append(('gewerbe_art_auf_betriebskostenkonto',
            f'Die Kostenart „{kostenart.bezeichnung}“ gilt nur bei Gewerbe, das Konto {nummer} ist ein Betriebskostenkonto. Bitte prüfen.'
        ))
    return warnungen


def _konto_fehler(objekt, kontonummer) -> dict[str, str]:
    nummer = (kontonummer or '').strip()
    if not nummer.isdigit() or not (ZUORDNUNG_KONTO_VON <= int(nummer) <= ZUORDNUNG_KONTO_BIS):
        return {'kontonummer': 'Bitte ein Kostenkonto aus dem Bereich 50000 bis 55999 wählen.'}
    konten = Konto.objects.filter(wirtschaftsjahr__objekt=objekt, kontonummer=nummer)
    if not konten.exists():
        return {'kontonummer': f'Das Konto {nummer} gehört nicht zum Kontenrahmen dieses Objekts.'}
    if not konten.exclude(kontoart=Konto.Kontoart.SUMMIERUNG).exists():
        return {'kontonummer': f'Das Konto {nummer} ist ein Summenkonto; bitte die Einzelkonten zuordnen.'}
    return {}


def _schluessel_fehler(objekt, verteilerschluessel, schluessel_art) -> dict[str, str]:
    if verteilerschluessel is None:
        if schluessel_art in SCHLUESSELARTEN_MIT_VS:
            return {'verteilerschluessel': 'Für diese Schlüsselart muss ein Verteilerschlüssel des Objekts gewählt werden.'}
        return {}
    if verteilerschluessel.objekt_id != objekt.pk:
        return {'verteilerschluessel': 'Der Verteilerschlüssel gehört nicht zu diesem Objekt.'}
    erforderlich = ART_ZU_VS_TYP.get(schluessel_art)
    if erforderlich and verteilerschluessel.vs_typ != erforderlich:
        return {'verteilerschluessel': (
            f'Der Verteilerschlüssel „{verteilerschluessel.bezeichnung}“ passt nicht zur gewählten Schlüsselart: '
            f'dafür wird ein Schlüssel vom Typ „{erforderlich}“ gebraucht (bitte den Typ des Schlüssels prüfen).'
        )}
    return {}


# ---------------------------------------------------------------------------
# Vorbelegung
# ---------------------------------------------------------------------------

def vorbelegung(objekt: Objekt) -> list[dict]:
    """Vorschläge für noch nicht zugeordnete Konten 50100-50800 (nur lesend). Leer bei WEG."""
    if objekt.objekt_typ not in MIETOBJEKT_TYPEN:
        return []
    kostenarten = {k.code: k for k in BKKostenart.objects.filter(aktiv=True)}
    zugeordnet = set(BKKostenzuordnung.objects.filter(objekt=objekt).values_list('kontonummer', flat=True))
    flaeche = _flaechen_schluessel(objekt)
    vorschlaege = []
    for konto in _kostenkonten(objekt, 50100, 50800):
        code = KONTO_ZU_KOSTENART.get(konto.kontonummer)
        art = kostenarten.get(code) if code else None
        if art is None or konto.kontonummer in zugeordnet:
            continue
        # Heizkosten/Warmwasser und alle Konten der Messdienst-Abrechnung (arge_konto: 50300-50360) kommen als fertige Beträge je
        # Nutzer vom Messdienst (N18) und werden nicht noch einmal umgelegt (Doppelumlage); alles andere startet mit der Fläche.
        schluessel_art = 'extern' if (art.heizkosten or konto.arge_konto) else 'flaeche'
        vs = flaeche if schluessel_art == 'flaeche' else None
        vorschlaege.append({
            'kontonummer': konto.kontonummer,
            'kontoname': konto.kontoname,
            'kostenart_id': art.pk,
            'kostenart_code': art.code,
            'kostenart_bezeichnung': art.bezeichnung,
            'schluessel_art': schluessel_art,
            'verteilerschluessel_id': vs.pk if vs else None,
            'verteilerschluessel_bezeichnung': vs.bezeichnung if vs else None,
            'umlegen': True,
        })
    return vorschlaege


@transaction.atomic
def uebernehme_vorbelegung(objekt: Objekt, user, gueltig_ab: Optional[date] = None) -> dict:
    """Legt die Vorschläge als Zuordnungen an. Überschreibt NIE: Konten mit vorhandener Zuordnung bleiben unberührt.

    Rückgabe: {'angelegt': n, 'kontonummern': [...], 'uebersprungen': [Konten mit vorhandener Zuordnung]}.
    """
    if objekt.objekt_typ not in MIETOBJEKT_TYPEN:
        raise ValidationError('Betriebskosten für Mieter gibt es nur bei Zinshaus- und Sondereigentumsobjekten (ZH/SEV), nicht bei einer WEG.')
    # Parallele Übernahmen serialisieren (Sperrreihenfolge: Objekt zuerst); danach sehen wir den Stand der anderen Transaktion.
    Objekt.objects.select_for_update(no_key=True).get(pk=objekt.pk)
    gueltig_ab = gueltig_ab or _standard_gueltig_ab(objekt)
    vorhanden = set(BKKostenzuordnung.objects.filter(objekt=objekt).values_list('kontonummer', flat=True))
    angelegt, uebersprungen = [], []
    for v in vorbelegung(objekt):
        if v['kontonummer'] in vorhanden:
            uebersprungen.append(v['kontonummer'])
            continue
        try:
            with transaction.atomic():      # Savepoint: eine parallel (ohne Objektsperre) angelegte Zuordnung stoppt nicht den ganzen Lauf
                BKKostenzuordnung.objects.create(
                    objekt=objekt, kontonummer=v['kontonummer'], kostenart_id=v['kostenart_id'],
                    verteilerschluessel_id=v['verteilerschluessel_id'], schluessel_art=v['schluessel_art'],
                    gueltig_ab=gueltig_ab, umlegen=v['umlegen'], bemerkung='Vorbelegung', erstellt_von=user,
                )
        except IntegrityError:
            uebersprungen.append(v['kontonummer'])
            continue
        angelegt.append(v['kontonummer'])
    return {'angelegt': len(angelegt), 'kontonummern': angelegt, 'uebersprungen': uebersprungen}


# ---------------------------------------------------------------------------
# Hindernisse (nur lesend; in 6b blockierend)
# ---------------------------------------------------------------------------

def _hindernis(code: str, meldung: str, konto: Optional[str] = None, art: str = 'hindernis', **extra) -> dict:
    """``schwere`` (= ``art``, Altname der 6a): 'hindernis' (blockiert die Abrechnung) oder 'warnung' (nur Hinweis)."""
    return {'code': code, 'schwere': art, 'art': art, 'konto': konto, 'meldung': meldung, **extra}


def _warnung(code: str, meldung: str, konto: Optional[str] = None, **extra) -> dict:
    return _hindernis(code, meldung, konto, art='warnung', **extra)


def vermieter_steuerangaben_luecken(objekt: Objekt) -> list[str]:
    """Fehlende Vermieterangaben fuer steuerpflichtige BK-Abrechnungen (§ 14 Abs. 4 UStG): Name, Anschrift und Steuernummer ODER USt-IdNr. am Objekt.

    Leere Liste = vollstaendig. Namen der Luecken: 'name', 'anschrift', 'steuernummer'. Nur lesend; Verbuchungs-Warnung und Ausgabe-Hindernis (6d) nutzen sie gemeinsam.
    """
    luecken = []
    if not (objekt.vermieter_name or '').strip():
        luecken.append('name')
    if not (objekt.vermieter_anschrift or '').strip():
        luecken.append('anschrift')
    if not ((objekt.vermieter_steuernummer or '').strip() or (objekt.vermieter_ust_idnr or '').strip()):
        luecken.append('steuernummer')
    return luecken


STAMMDATEN_CODES = (
    'kein_wirtschaftsjahr', 'konto_ohne_zuordnung', 'kostenart_inaktiv', 'schluessel_fehlt', 'schluessel_typ_passt_nicht',
    'schluessel_werte', 'personenzahl_fehlt', 'arge_konto_ohne_extern', 'gewerbe_art_auf_betriebskostenkonto',
)


def bk_zuordnung_hindernisse(objekt: Objekt) -> list[dict]:
    """Stammdaten-Sicht der 6a (Stammdatenseite): ``bk_hindernisse`` fuer das neueste offene Wirtschaftsjahr, nur die Stammdaten-Pruefungen.

    Duenner Aufruf auf ``bk_hindernisse`` (``nur_stammdaten=True``): Zuordnung/Schluessel/Personenzahlen wie in 6a, ohne die Vertrags-, Kosten-
    und Nutzungsabschnitts-Pruefungen (die haengen an einer konkreten Abrechnung mit Zeitraum). Nur lesend.
    """
    wj = bezugs_wirtschaftsjahr(objekt)
    if wj is None:
        return [_hindernis('kein_wirtschaftsjahr', 'Für das Objekt ist noch kein Wirtschaftsjahr angelegt (kein Kontenrahmen).')]
    return bk_hindernisse(objekt, wj.beginn_datum, wj.ende_datum, nur_stammdaten=True)


def bk_hindernisse(objekt: Objekt, zeitraum_von: date, zeitraum_bis: date, abrechnung=None, nur_stammdaten: bool = False) -> list[dict]:
    """Alles, was die BK-Abrechnung des Objekts fuer den Zeitraum blockieren wuerde oder beachtet werden sollte. Nur lesend.

    Jedes Element ``{code, schwere, art, konto, meldung, ...Details}``; ``schwere`` (= ``art``) ist 'hindernis' (blockiert) oder 'warnung'.
    Massgeblich sind die am Stichtag ``zeitraum_von`` gueltigen Zuordnungen (je Konto die juengste mit ``gueltig_ab <= zeitraum_von``) und
    die Konten des Wirtschaftsjahres, das den Zeitraum enthaelt. ``abrechnung`` (optional) liefert die Positionen (manuelle Schluessel,
    vorhandene externe Heizkosten) und das Abrechnungsdatum.

    Hindernisse: kein_wirtschaftsjahr, konto_ohne_zuordnung, kostenart_inaktiv, schluessel_fehlt, schluessel_typ_passt_nicht,
    schluessel_werte, personenzahl_fehlt (alle Vertraege im Zeitraum, auch beendete), mietverhaeltnis_art_fehlt (nicht gesetzt oder nicht
    bestaetigt), vertrag_ohne_kostenarten, gewerbe_art_bei_wohnraum, vertrag_ueberlappung, keine_einheiten, heizkosten_doppelt_umgelegt.
    Warnungen: arge_konto_ohne_extern, gewerbe_art_auf_betriebskostenkonto, kostenpositionen_manuell (Kostenquelle manuell, Hinweis),
    heizkosten_extern_ohne_daten, buchung_ohne_beleg_ust (W1), kosten_nicht_umgelegt (W3), entwurf_buchungen_ignoriert,
    beleg_ohne_ust_angabe, vorsteuer_ausgleich_ausgeschlossen, erloeskonto_41610_fehlt (Hindernis erst beim Verbuchen, 6c).
    Bei Kostenquelle 'manuell' (SEV) entfallen die Konto-/Zuordnungs-Hindernisse: die Kosten kommen manuell. ``nur_stammdaten`` liefert nur
    die Pruefungen der 6a (Zuordnung, Schluessel, Personenzahl der nicht beendeten Vertraege mit Umlagemodell 'abrechnung').
    """
    wj = wirtschaftsjahr_fuer_zeitraum(objekt, zeitraum_von, zeitraum_bis)
    if wj is None:
        return [_hindernis('kein_wirtschaftsjahr', 'Für den Zeitraum gibt es kein passendes Wirtschaftsjahr (kein Kontenrahmen).')]
    manuell = objekt.bk_kostenquelle == 'manuell' and not nur_stammdaten
    zuordnungen = list(gueltige_zuordnungen(objekt, zeitraum_von).values())
    aktive = [z for z in zuordnungen if z.umlegen]
    positionen = list(abrechnung.kostenpositionen.all()) if abrechnung is not None and abrechnung.pk else []
    hindernisse: list[dict] = []
    if not manuell:
        hindernisse += _hindernisse_konten(objekt, zuordnungen, wj)
        hindernisse += _hindernisse_zuordnungen(aktive)
        hindernisse += _hindernisse_schluesselwerte(objekt, wj, aktive)
    arten = {p.schluessel for p in positionen if p.umlegen}
    if not manuell:
        arten |= {z.schluessel_art for z in aktive}
    personen_konto = next((z.kontonummer for z in sorted(aktive, key=lambda x: x.kontonummer) if z.schluessel_art == 'personen'), None)
    if 'personen' in arten:
        hindernisse += _hindernisse_personen(objekt, zeitraum_von, zeitraum_bis, personen_konto if not manuell else None, nur_stammdaten)
    if nur_stammdaten:
        return hindernisse + _warnungen_zuordnungen(objekt, aktive)
    hindernisse += _hindernisse_vertraege(objekt, zeitraum_von, zeitraum_bis)
    hindernisse += _hindernisse_nutzungsabschnitte(objekt, zeitraum_von, zeitraum_bis)
    hindernisse += _hindernis_keine_einheiten(objekt, arten)
    hindernisse += _hindernisse_doppelte_umlage(positionen)
    if manuell:
        hindernisse.append(_warnung('kostenpositionen_manuell', 'Die Kosten dieses Objekts werden nicht aus den Buchungen gelesen: '
                                    'Bitte die Kostenpositionen manuell erfassen.'))
    else:
        hindernisse += _warnungen_zuordnungen(objekt, aktive)
        hindernisse += _hinweis_heizkosten_extern(aktive, positionen)
        hindernisse += _warnungen_kosten(objekt, zeitraum_von, zeitraum_bis)
    hindernisse += _warnung_erloeskonto(objekt, abrechnung)
    return hindernisse


def _warnungen_zuordnungen(objekt, zuordnungen) -> list[dict]:
    warnungen = []
    for z in zuordnungen:
        for code, meldung in _zuordnung_warnungen_mit_code(objekt, z.kontonummer, z.kostenart, z.schluessel_art):
            warnungen.append(_warnung(code, f'Konto {z.kontonummer}: {meldung}', z.kontonummer))
    return warnungen


def _hindernisse_konten(objekt, zuordnungen, wj=None) -> list[dict]:
    zugeordnet = {z.kontonummer for z in zuordnungen}
    return [
        _hindernis('konto_ohne_zuordnung', f'Das Konto {k.kontonummer} {k.kontoname} ist noch keiner Kostenart zugeordnet.', k.kontonummer)
        for k in _kostenkonten(objekt, BK_KONTO_VON, BK_KONTO_BIS, wj) if k.kontonummer not in zugeordnet
    ]


def _hindernisse_zuordnungen(zuordnungen) -> list[dict]:
    hindernisse = []
    for z in zuordnungen:
        nr = z.kontonummer
        if not z.kostenart.aktiv:
            hindernisse.append(_hindernis('kostenart_inaktiv', f'Konto {nr}: Die Kostenart „{z.kostenart.bezeichnung}“ ist nicht mehr aktiv.', nr))
        if z.verteilerschluessel_id is None:
            if z.schluessel_art in SCHLUESSELARTEN_MIT_VS:
                hindernisse.append(_hindernis('schluessel_fehlt', f'Konto {nr}: Es ist noch kein Verteilerschlüssel gewählt.', nr))
            continue
        erforderlich = ART_ZU_VS_TYP.get(z.schluessel_art)
        if erforderlich and z.verteilerschluessel.vs_typ != erforderlich:
            hindernisse.append(_hindernis(
                'schluessel_typ_passt_nicht',
                f'Konto {nr}: Der Verteilerschlüssel „{z.verteilerschluessel.bezeichnung}“ passt nicht zur Schlüsselart „{z.get_schluessel_art_display()}“.', nr,
            ))
    return hindernisse


def _hindernisse_schluesselwerte(objekt, wj, zuordnungen) -> list[dict]:
    """Flächen-/MEA-/Direkt-/Verbrauchswerte je benutztem Schlüssel: Lücken laut ``verteilerschluessel_service``."""
    benutzt: dict = {}
    for z in zuordnungen:
        if z.verteilerschluessel_id and z.schluessel_art in VS_ARTEN_FUER_WERTEPRUEFUNG:
            benutzt.setdefault(z.verteilerschluessel_id, (z.verteilerschluessel, []))[1].append(z.kontonummer)
    hindernisse = []
    for vs, konten in benutzt.values():
        meldung = _werte_fehler(objekt, wj, vs)
        if meldung:
            hindernisse.append(_hindernis(
                'schluessel_werte', f'Verteilerschlüssel „{vs.bezeichnung}“ (Konto {", ".join(sorted(konten))}): {meldung}',
                sorted(konten)[0], verteilerschluessel_id=vs.pk,
            ))
    return hindernisse


def _werte_fehler(objekt, wj, vs) -> Optional[str]:
    if not vs.schluessel:
        return 'Der Schlüssel hat keine Schlüsselnummer; die Werte können nicht gelesen werden.'
    try:
        alle_werte_und_gesamt(vs.schluessel, objekt, wj)
    except VerteilerschluesselFehler as exc:
        return exc.messages[0]
    if vs.vs_typ == 'verbrauch':
        return None   # Einheiten ohne Zähler sind bei Verbrauch normal; Vollständigkeit prüft der Messdienst-Import
    mit_wert = set(VerteilerschluesselWert.objects.filter(
        schluessel=vs, wirtschaftsjahr__in=(0, wj.jahr),
    ).values_list('einheit_id', flat=True))
    ohne = [e.einheit_nr for e in Einheit.objects.filter(objekt=objekt).order_by('einheit_nr') if e.pk not in mit_wert]
    if ohne:
        return f'Für {len(ohne)} Einheit(en) ist kein Wert hinterlegt ({", ".join(ohne)}).'
    return None


def _vertraege_im_zeitraum(objekt, von: date, bis: date):
    """Alle Mietvertraege des Objekts, die den Zeitraum ueberschneiden (jeder Status, auch beendet), mit Personenzahl-Historie."""
    from apps.personen.models import Mietvertrag

    return (
        Mietvertrag.objects.filter(einheit__objekt=objekt, beginn__lte=bis)
        .filter(Q(ende__isnull=True) | Q(ende__gte=von))
        .select_related('einheit', 'mieter').prefetch_related('personenzahlen', 'bk_kostenarten')
        .order_by('einheit__einheit_nr', 'beginn', 'pk')
    )


def _hindernisse_personen(objekt, von: date, bis: date, konto: Optional[str], nur_stammdaten: bool = False) -> list[dict]:
    """Personenschluessel: jeder Vertrag im Zeitraum braucht Personenzahlen fuer ALLE seine Tage im Zeitraum.

    Geprueft wird je Vertrag der Teil des Zeitraums, den er abdeckt (``max(beginn, von)`` bis ``min(ende, bis)``) mit
    ``personen_tage_ohne_angabe``: ein Bestandsvertrag mit spaeterem Personeneintrag ist nur dann ein Hindernis, wenn der Zeitraum nicht
    abgedeckt ist. Alle Vertraege zaehlen (auch beendete und solche ohne Umlagemodell 'abrechnung': ihre Personentage stehen im Nenner).
    ``nur_stammdaten`` (6a-Sicht): nur nicht beendete Vertraege mit Umlagemodell 'abrechnung'.
    """
    from apps.personen.services.mietvertrag_personen import personen_tage_ohne_angabe

    vertraege = _vertraege_im_zeitraum(objekt, von, bis)
    if nur_stammdaten:
        vertraege = vertraege.filter(bk_umlage_modell='abrechnung').exclude(status='beendet')
    hindernisse = []
    for v in vertraege:
        start, ende = max(v.beginn, von), min(v.ende or bis, bis)
        if ende < start:
            continue
        fehlende_tage = personen_tage_ohne_angabe(v, start, ende)
        if not fehlende_tage:
            continue
        eintraege = sorted(e.gueltig_ab for e in v.personenzahlen.all())
        if not eintraege:
            grund = 'Es ist keine Personenzahl hinterlegt.'
        else:
            grund = (f'Die Personenzahl ist erst ab {eintraege[0].strftime("%d.%m.%Y")} hinterlegt, '
                     f'gebraucht wird sie ab {start.strftime("%d.%m.%Y")} ({fehlende_tage} Tage fehlen).')
        hindernisse.append(_hindernis(
            'personenzahl_fehlt', f'Einheit {v.einheit.einheit_nr} ({v.mieter.name}), Vertrag {v.vertragsnummer}: {grund}',
            konto, mietvertrag_id=v.pk, fehlende_tage=fehlende_tage,
        ))
    return hindernisse


def _vertrags_name(v) -> str:
    return f'Einheit {v.einheit.einheit_nr} ({v.mieter.name}), Vertrag {v.vertragsnummer}'


def _hindernisse_vertraege(objekt, von: date, bis: date) -> list[dict]:
    """Vertraege mit Umlagemodell 'abrechnung' im Zeitraum: Art bestaetigt, Kostenarten vereinbart, keine Gewerbe-Zusatzart bei Wohnraum."""
    hindernisse = []
    for v in _vertraege_im_zeitraum(objekt, von, bis).filter(bk_umlage_modell='abrechnung'):
        if not v.mietverhaeltnis_art or v.mietverhaeltnis_art_bestaetigt_am is None:
            hindernisse.append(_hindernis(
                'mietverhaeltnis_art_fehlt',
                f'{_vertrags_name(v)}: Bitte bestätigen, ob es sich um Wohnraum oder Gewerbe handelt.', mietvertrag_id=v.pk,
            ))
        kostenarten = list(v.bk_kostenarten.all())
        if not v.bk_alle_betrkv and not kostenarten:
            hindernisse.append(_hindernis(
                'vertrag_ohne_kostenarten',
                f'{_vertrags_name(v)}: Es sind keine umlagefähigen Kostenarten vereinbart '
                '(weder „Alle Betriebskosten nach BetrKV“ noch einzelne Kostenarten).', mietvertrag_id=v.pk,
            ))
        zusatz = [k.bezeichnung for k in kostenarten if not k.wohnraum_zulaessig]
        if v.mietverhaeltnis_art == 'wohnraum' and zusatz:
            hindernisse.append(_hindernis(
                'gewerbe_art_bei_wohnraum',
                f'{_vertrags_name(v)}: Bei Wohnraum können diese Kostenarten nicht umgelegt werden: {", ".join(zusatz)}.', mietvertrag_id=v.pk,
            ))
    return hindernisse


def _hindernisse_nutzungsabschnitte(objekt, von: date, bis: date) -> list[dict]:
    """Ueberlappende Vertraege derselben Einheit (siehe ``bk_nutzungsabschnitt_service``)."""
    from .bk_nutzungsabschnitt_service import ermittle_nutzungsabschnitte
    return ermittle_nutzungsabschnitte(objekt, von, bis).hindernisse


def _hindernis_keine_einheiten(objekt, arten) -> list[dict]:
    if not ({'einheiten', 'personen'} & set(arten)) or Einheit.objects.filter(objekt=objekt).exists():
        return []
    return [_hindernis('keine_einheiten', 'Das Objekt hat keine Einheiten; die Schlüsselarten „Je Einheit“ und „Personenzahl“ können nicht verteilt werden.')]


def _hinweis_heizkosten_extern(zuordnungen, positionen) -> list[dict]:
    """Heizkosten mit Schluesselart 'extern': die Betraege je Nutzer kommen vom Messdienst und werden an der Kostenposition des Kontos als externe
    Verteilung erfasst. Der Hinweis entfaellt, sobald es Positionen mit Schluessel 'extern' gibt und ALLE schon eine Verteilung haben."""
    konten = sorted(z.kontonummer for z in zuordnungen if z.schluessel_art == 'extern')
    if not konten:
        return []
    extern = [p for p in positionen if p.umlegen and p.schluessel == 'extern']
    offene = [p for p in extern if not (p.herkunft or {}).get('externe_verteilung')]
    if extern and not offene:
        return []
    ziel = (f'Konto {offene[0].kontonummer}' if offene[0].kontonummer else offene[0].bezeichnung) if offene else f'Konto {konten[0]}'
    return [_warnung(
        'heizkosten_extern_ohne_daten',
        f'Heiz-/Warmwasserkosten (Konto {", ".join(konten)}) kommen als fertige Beträge je Nutzer vom Messdienst. '
        f'Bitte die Messdienst-Beträge an der Position {ziel} als externe Verteilung erfassen.', offene[0].kontonummer or konten[0] if offene else konten[0],
    )]


def _hindernisse_doppelte_umlage(positionen) -> list[dict]:
    """Dasselbe Konto als Position aus den Buchungen UND als Heizkosten vom Messdienst umgelegt = die Kosten wuerden doppelt berechnet."""
    je_konto: dict = {}
    for p in positionen:
        if p.umlegen and p.kontonummer and p.quelle in ('buchungen', 'extern_heizkosten'):
            je_konto.setdefault(p.kontonummer, set()).add(p.quelle)
    return [
        _hindernis(
            'heizkosten_doppelt_umgelegt',
            f'Konto {nr}: Die Kosten werden doppelt umgelegt - einmal aus den Buchungen und einmal als Heizkosten vom Messdienst. '
            'Bitte eine der beiden Positionen löschen oder die Umlage ausschalten.', nr,
        )
        for nr, quellen in sorted(je_konto.items()) if len(quellen) == 2
    ]


def _warnungen_kosten(objekt, von: date, bis: date) -> list[dict]:
    """Warnungen aus der Kostenermittlung (nur Kostenquelle 'buchungen'): W1 Buchung ohne Beleg-USt, W3 nicht umgelegte Kosten, Entwuerfe."""
    from .bk_kostenermittlung_service import ermittle_kostenpositionen

    ergebnis = ermittle_kostenpositionen(objekt, von, bis)
    warnungen = []
    if ergebnis.ohne_beleg_ust:
        steuerpflichtig = _vertraege_im_zeitraum(objekt, von, bis).filter(umsatzsteuer_option=True).exists()
        if steuerpflichtig:
            summe = sum((t['betrag'] for t in ergebnis.ohne_beleg_ust), D0)
            warnungen.append(_warnung(
                'buchung_ohne_beleg_ust',
                f'{len(ergebnis.ohne_beleg_ust)} Kostenbuchung(en) (zusammen {_euro(summe)}) haben keinen Beleg mit Umsatzsteuer-Angabe. '
                'Sie werden ohne USt als Nettokosten behandelt; bei steuerpflichtigen Mietern kann die USt-Berechnung dadurch abweichen. '
                'Bitte die Belege prüfen.', buchungen=[t['buchung_id'] for t in ergebnis.ohne_beleg_ust][:50], summe=summe,
            ))
    if ergebnis.nicht_umgelegt:
        summe = ergebnis.summe_nicht_umgelegt_brutto
        konten = ', '.join(k['kontonummer'] for k in ergebnis.nicht_umgelegt)
        warnungen.append(_warnung(
            'kosten_nicht_umgelegt',
            f'Auf den Konten {konten} liegen Kosten von {_euro(summe)} (brutto), die nicht umgelegt werden '
            '(keine Kostenzuordnung oder „Umlegen“ ausgeschaltet). Sie bleiben beim Vermieter.', ergebnis.nicht_umgelegt[0]['kontonummer'],
            konten=ergebnis.nicht_umgelegt, summe=summe,
        ))
    return warnungen + list(ergebnis.hinweise)


def _warnung_erloeskonto(objekt, abrechnung) -> list[dict]:
    """Konto 41610 muss im Wirtschaftsjahr des (spaeteren) Abrechnungsdatums existieren; in 6b-1 nur Warnung (Hindernis erst beim Verbuchen)."""
    datum = (abrechnung.abrechnungsdatum if abrechnung is not None else None) or _heute()
    wj = next((w for w in Wirtschaftsjahr.objects.filter(objekt=objekt) if w.beginn_datum <= datum <= w.ende_datum), None)
    if wj is None:
        return [_warnung('erloeskonto_41610_fehlt',
                         f'Für das Abrechnungsdatum {datum.strftime("%d.%m.%Y")} gibt es noch kein Wirtschaftsjahr; '
                         'ohne Wirtschaftsjahr mit Konto 41610 (Erlöse BK-Abrechnung) kann nicht verbucht werden.', '41610')]
    if not Konto.objects.filter(wirtschaftsjahr=wj, kontonummer=ERLOESKONTO_BK, aktiv=True).exists():
        return [_warnung('erloeskonto_41610_fehlt',
                         f'Im Wirtschaftsjahr {wj.jahr} fehlt das Konto {ERLOESKONTO_BK} (Erlöse BK-Abrechnung); '
                         'ohne dieses Konto kann nicht verbucht werden.', ERLOESKONTO_BK)]
    return []


def _heute() -> date:
    return date.today()


def _euro(betrag) -> str:
    return f'{betrag:,.2f} €'.replace(',', 'X').replace('.', ',').replace('X', '.')


# ---------------------------------------------------------------------------
# Übersicht für die Stammdatenseite
# ---------------------------------------------------------------------------

def objekt_bk_felder(objekt: Objekt) -> dict:
    """Die BK-Felder des Objekts plus Empfehlung für die Kostenquelle (Hinweis, nicht erzwungen)."""
    return {
        'id': objekt.pk,
        'objektnummer': objekt.objektnummer,
        'objekt_typ': objekt.objekt_typ,
        'bk_kostenquelle': objekt.bk_kostenquelle,
        'bk_kostenquelle_empfehlung': bk_kostenquelle_empfehlung(objekt.objekt_typ),
        'bk_faelligkeit_tage': objekt.bk_faelligkeit_tage,
        'bk_leerstand_personen': objekt.bk_leerstand_personen,
    }


def bk_stammdaten(objekt: Objekt) -> dict:
    """Alles für die Stammdatenseite: Objektfelder, Zuordnungen (Queryset), offene Vorschläge, Hindernisse (nur lesend)."""
    if objekt.objekt_typ not in MIETOBJEKT_TYPEN:
        raise ValidationError('Betriebskosten für Mieter gibt es nur bei Zinshaus- und Sondereigentumsobjekten (ZH/SEV), nicht bei einer WEG.')
    return {
        'objekt': objekt_bk_felder(objekt),
        'zuordnungen': BKKostenzuordnung.objects.filter(objekt=objekt).select_related('kostenart', 'verteilerschluessel'),
        'vorbelegung': vorbelegung(objekt),
        'hindernisse': bk_zuordnung_hindernisse(objekt),
    }
