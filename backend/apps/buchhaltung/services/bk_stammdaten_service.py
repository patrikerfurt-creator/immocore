"""Betriebskostenabrechnung Mieter (Phase 6a): Stammdaten - Kostenzuordnung, Vorbelegung, Hindernisse.

NUR Stammdaten: keine Berechnung, keine Buchung. In 6b liest der Rechenkern ``bk_zuordnung_hindernisse`` (blockierend).

* ``vorbelegung(objekt)`` - Vorschläge für noch nicht zugeordnete Kostenkonten 50100-50800 (Tabelle ``KONTO_ZU_KOSTENART``).
  Der Verteilerschlüssel ist der Objekt-Schlüssel mit ``vs_typ='flaeche'`` (nur wenn genau ein aktiver existiert), NIE der
  Konto-Schlüssel des Musterkontenrahmens (dort überall 010 = MEA).
* ``uebernehme_vorbelegung(objekt, user)`` - legt Vorschläge an, überschreibt nie.
* ``pruefe_zuordnung(...)`` - Validierung für Modell, Serializer und Admin (deutsche, laienverständliche Meldungen).
* ``bk_zuordnung_hindernisse(objekt)`` - nur lesend.

Es wird KEIN Konto für die Grundsteuer angelegt (Freigabe N16 steht aus): die Kostenart ``grundsteuer`` existiert im Seed und
wird nur zugeordnet, wenn der Nutzer ein vorhandenes Konto wählt.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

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


def _kostenkonten(objekt: Objekt, von: int, bis: int) -> list[Konto]:
    """Bebuchbare, aktive Konten im Nummernbereich im Bezugs-Wirtschaftsjahr (ohne Summierungskonten)."""
    wj = bezugs_wirtschaftsjahr(objekt)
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
    """``art``: 'hindernis' (blockiert die Abrechnung in 6b) oder 'warnung' (nur Hinweis)."""
    return {'code': code, 'art': art, 'konto': konto, 'meldung': meldung, **extra}


def _warnung(code: str, meldung: str, konto: Optional[str] = None, **extra) -> dict:
    return _hindernis(code, meldung, konto, art='warnung', **extra)


def bk_zuordnung_hindernisse(objekt: Objekt) -> list[dict]:
    """Alles, was eine BK-Abrechnung des Objekts blockieren würde. Nur lesend; jedes Element {code, konto, meldung, ...}.

    Jedes Element hat ``art``: 'hindernis' (blockierend) oder 'warnung' (nur Hinweis, 6b darf nicht blockieren).
    Hindernis-Codes: kein_wirtschaftsjahr, konto_ohne_zuordnung, kostenart_inaktiv, schluessel_fehlt, schluessel_typ_passt_nicht,
    schluessel_werte, personenzahl_fehlt. Warnungs-Codes: arge_konto_ohne_extern, gewerbe_art_auf_betriebskostenkonto.
    """
    wj = bezugs_wirtschaftsjahr(objekt)
    if wj is None:
        return [_hindernis('kein_wirtschaftsjahr', 'Für das Objekt ist noch kein Wirtschaftsjahr angelegt (kein Kontenrahmen).')]
    zuordnungen = list(BKKostenzuordnung.objects.filter(objekt=objekt).select_related('kostenart', 'verteilerschluessel'))
    hindernisse = _hindernisse_konten(objekt, zuordnungen)
    aktive = [z for z in zuordnungen if z.umlegen]
    hindernisse += _hindernisse_zuordnungen(aktive)
    hindernisse += _hindernisse_schluesselwerte(objekt, wj, aktive)
    hindernisse += _hindernisse_personen(objekt, aktive)
    hindernisse += _warnungen_zuordnungen(objekt, aktive)
    return hindernisse


def _warnungen_zuordnungen(objekt, zuordnungen) -> list[dict]:
    warnungen = []
    for z in zuordnungen:
        for code, meldung in _zuordnung_warnungen_mit_code(objekt, z.kontonummer, z.kostenart, z.schluessel_art):
            warnungen.append(_warnung(code, f'Konto {z.kontonummer}: {meldung}', z.kontonummer))
    return warnungen


def _hindernisse_konten(objekt, zuordnungen) -> list[dict]:
    zugeordnet = {z.kontonummer for z in zuordnungen}
    return [
        _hindernis('konto_ohne_zuordnung', f'Das Konto {k.kontonummer} {k.kontoname} ist noch keiner Kostenart zugeordnet.', k.kontonummer)
        for k in _kostenkonten(objekt, BK_KONTO_VON, BK_KONTO_BIS) if k.kontonummer not in zugeordnet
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


def _hindernisse_personen(objekt, zuordnungen) -> list[dict]:
    """Personenschlüssel: jeder abgerechnete, nicht beendete Vertrag braucht Personenzahlen ab Vertragsbeginn."""
    personen_konten = sorted(z.kontonummer for z in zuordnungen if z.schluessel_art == 'personen')
    if not personen_konten:
        return []
    from apps.personen.models import Mietvertrag

    vertraege = (
        Mietvertrag.objects.filter(einheit__objekt=objekt, bk_umlage_modell='abrechnung')
        .exclude(status='beendet').select_related('einheit', 'mieter').prefetch_related('personenzahlen')
        .order_by('einheit__einheit_nr')
    )
    hindernisse = []
    for v in vertraege:
        eintraege = sorted(e.gueltig_ab for e in v.personenzahlen.all())
        if not eintraege:
            grund = 'Es ist keine Personenzahl hinterlegt.'
        elif eintraege[0] > v.beginn:
            grund = f'Die Personenzahl ist erst ab {eintraege[0].strftime("%d.%m.%Y")} hinterlegt, der Vertrag beginnt am {v.beginn.strftime("%d.%m.%Y")}.'
        else:
            continue
        hindernisse.append(_hindernis(
            'personenzahl_fehlt', f'Einheit {v.einheit.einheit_nr} ({v.mieter.name}), Vertrag {v.vertragsnummer}: {grund}',
            personen_konten[0], mietvertrag_id=v.pk,
        ))
    return hindernisse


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
