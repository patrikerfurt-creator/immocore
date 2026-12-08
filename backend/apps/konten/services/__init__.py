import csv
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max

from ..models import Abrechnungsart, Konto, Personenkonto


# Die Musterkontenrahmen liegen unter backend/fixtures/ — vier Ebenen über
# dieser Datei (services → konten → apps → backend).
_FIXTURE_DIR = Path(__file__).resolve().parents[3] / 'fixtures'
FIXTURE_PATH_WEG = _FIXTURE_DIR / 'musterkontenrahmen_weg.csv'
FIXTURE_PATH_MIETE = _FIXTURE_DIR / 'musterkontenrahmen_miete.csv'
FIXTURE_PATH = FIXTURE_PATH_WEG  # Alias (Altbestand)

MIETOBJEKT_TYPEN = ('ZH', 'SEV')

MUSTER_ABRECHNUNGSARTEN = [
    ('900', 'Hausgeld'),
    ('911', 'Rücklage I'),
    ('930', 'Sonderumlage'),
    ('940', 'Mahngebühren'),
    ('941', 'Rücklastschriftgebühren'),
    ('950', 'Abrechnung Vorjahr'),
]

_ROMAN = [(1000,'M'),(900,'CM'),(500,'D'),(400,'CD'),(100,'C'),(90,'XC'),
          (50,'L'),(40,'XL'),(10,'X'),(9,'IX'),(5,'V'),(4,'IV'),(1,'I')]

def ordne_zahlungen_teilbuchungen_zu(teilbuchungen, zahlungen) -> dict:
    """
    Ordnet jeder Teilbuchung die `SollstellungZahlung` zu, die sie ausgelöst hat.

    Hintergrund: `SollstellungZahlung` verweist auf die Kopfbuchung, nicht auf
    die einzelnen Teilbuchungen. Für die Anzeige „welcher offene Posten wird
    hier getilgt" muss deshalb gepaart werden — über Abrechnungsart und Betrag.
    Der Fall, der das nötig macht: zwei Teilbuchungen auf dasselbe Erlöskonto,
    eine für den laufenden Monat, eine als Nachtilgung eines Vormonats. Ohne
    Zuordnung sind die beiden Zeilen in der Oberfläche nicht unterscheidbar.

    Jede Zahlung wird höchstens einmal vergeben. Zuerst wird auf
    Abrechnungsart + Betrag gepaart, danach ersatzweise nur auf den Betrag.

    Gibt `{teilbuchung.id: zahlung}` zurück; nicht zuordenbare Teilbuchungen
    fehlen im Ergebnis.
    """
    ergebnis = {}
    offen = list(zahlungen)

    def _nimm(pruefe):
        for z in offen:
            if pruefe(z):
                offen.remove(z)
                return z
        return None

    for stufe in ('ba_und_betrag', 'nur_betrag'):
        for teil in teilbuchungen:
            if teil.id in ergebnis:
                continue
            if stufe == 'ba_und_betrag':
                treffer = _nimm(lambda z: (
                    getattr(z, 'split_id', None)
                    and z.split.ba_id == teil.buchungsart_id
                    and z.betrag == teil.betrag
                ))
            else:
                treffer = _nimm(lambda z: z.betrag == teil.betrag)
            if treffer is not None:
                ergebnis[teil.id] = treffer
    return ergebnis


def konto_im_jahr(konto, jahr: int):
    """
    Löst ein jahresgebundenes Konto in das gleichnamige Konto eines anderen
    Wirtschaftsjahres desselben Objekts auf.

    Hintergrund: Mehrere Modelle speichern ein Konto als Fremdschlüssel und
    damit immer auf EIN Wirtschaftsjahr — z.B. `Rechnung.aufwandskonto`,
    `BankMatchRegel.gegenkonto`. Wird so ein Verweis später zum Buchen benutzt,
    muss er in das Jahr des Buchungsdatums aufgelöst werden. Sonst landen
    Buchungen in dem Jahr, in dem der Verweis angelegt wurde — die Kontoblätter
    des Buchungsjahres bleiben unvollständig, und die Jahresabrechnung ist
    entsprechend falsch.

    Gibt das Original zurück, wenn es bereits im Zieljahr liegt oder dort kein
    Konto gleicher Nummer existiert (dann ist ein Verweis besser als keiner).
    """
    if konto is None or not jahr or not konto.wirtschaftsjahr_id:
        return konto
    if konto.wirtschaftsjahr.jahr == jahr:
        return konto
    return Konto.objects.filter(
        kontonummer=konto.kontonummer,
        wirtschaftsjahr__jahr=jahr,
        wirtschaftsjahr__objekt_id=konto.wirtschaftsjahr.objekt_id,
    ).first() or konto


def _roman(n: int) -> str:
    result = ''
    for v, s in _ROMAN:
        while n >= v:
            result += s
            n -= v
    return result


def personenkonto_anlegen(ev, objekt) -> tuple:
    """Legt Personenkonto für ein EigentumsVerhaeltnis an. Gibt (pk, created) zurück."""
    try:
        return ev.personenkonto, False
    except Personenkonto.DoesNotExist:
        pass

    # Nur Eigentümer-Nummernbereich (< 5000); Mieterkonten liegen ab 5000.
    eigentuemer_konten = Personenkonto.objects.filter(
        objekt=objekt, kontonummer__lt=str(Personenkonto.MIETER_NR_START),
    )
    max_nr = eigentuemer_konten.aggregate(m=Max('kontonummer'))['m']
    if max_nr is None:
        naechste = '1000'
    else:
        try:
            naechste = str(int(max_nr) + 1).zfill(4)
        except ValueError:
            used = set(eigentuemer_konten.values_list('kontonummer', flat=True))
            n = 1000
            while str(n) in used:
                n += 1
            naechste = str(n)

    pk = Personenkonto.objects.create(
        objekt=objekt,
        eigentuemer=ev.person,
        vertrag=ev,
        kontonummer=naechste,
        status='aktiv',
    )
    return pk, True


def personenkonto_fuer_mietvertrag_anlegen(mv) -> tuple:
    """Legt das Mieter-Personenkonto für einen Mietvertrag an. Gibt (pk, created) zurück.

    Idempotent. Nur in ZH/SEV-Objekten. Nummernbereich Mieterkonten: 5000-9999,
    Vergabe unter Zeilensperre auf dem Objekt. Keine Unterkonten (Stufe 1).
    """
    from apps.objekte.models import Objekt

    try:
        return mv.personenkonto, False
    except Personenkonto.DoesNotExist:
        pass

    objekt_id = mv.einheit.objekt_id
    with transaction.atomic():
        objekt = Objekt.objects.select_for_update().get(pk=objekt_id)
        if objekt.objekt_typ not in ('ZH', 'SEV'):
            raise ValidationError('Mieterkonten sind nur in ZH- und SEV-Objekten zulässig.')

        # Erneut prüfen, nachdem die Sperre gehalten wird (Parallelaufruf).
        vorhanden = Personenkonto.objects.filter(mietvertrag=mv).first()
        if vorhanden is not None:
            return vorhanden, False

        start = Personenkonto.MIETER_NR_START
        max_nr = (
            Personenkonto.objects
            .filter(objekt=objekt, kontonummer__gte=str(start))
            .aggregate(m=Max('kontonummer'))['m']
        )
        naechste = start if max_nr is None else int(max_nr) + 1
        if naechste > 9999:
            raise ValidationError('Nummernbereich für Mieterkonten (5000-9999) erschöpft.')

        pk = Personenkonto.objects.create(
            objekt=objekt,
            eigentuemer=mv.mieter,
            vertrag=None,
            mietvertrag=mv,
            debitor_typ=Personenkonto.DEBITOR_MIETER,
            kontonummer=str(naechste).zfill(4),
            status='aktiv',
        )
    return pk, True


def fixture_pfad_fuer_objekttyp(objekt_typ: str) -> Path:
    """Liefert die Musterkontenrahmen-CSV zum Objekttyp (WEG | ZH | SEV)."""
    if objekt_typ == 'WEG':
        return FIXTURE_PATH_WEG
    if objekt_typ in MIETOBJEKT_TYPEN:
        return FIXTURE_PATH_MIETE
    raise ValueError(f'Kein Musterkontenrahmen für Objekttyp {objekt_typ!r} (erlaubt: WEG, ZH, SEV).')


def musterkontenrahmen_lesen(objekt_typ: str) -> list[dict]:
    """Liest den Musterkontenrahmen des Objekttyps als Liste von Zeilen-Dicts (CSV-Rohwerte)."""
    with open(fixture_pfad_fuer_objekttyp(objekt_typ), encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f, delimiter=';'))


def _konto_defaults_aus_csv_zeile(row: dict) -> dict:
    return {
        'kontoname':           row['kontoname'],
        'abrechnungsart':      row['abrechnungsart'] or None,
        'direktes_buchen':     row['direktes_buchen'] == 'ja',
        'verteilerschluessel': row['verteilerschluessel'] or None,
        'kontoart':            row['kontoart'],
        'arge_konto':          row['arge_konto'] == 'ja',
        'arge_kostenart':      row['arge_kostenart'] or None,
        'aktiv':               True,
    }


def kontenrahmen_anlegen(wirtschaftsjahr_id: str | None = None, objekt_id: str | None = None) -> dict:
    """Legt den Musterkontenrahmen des Objekttyps für ein WJ an. Idempotent.

    WEG nutzt musterkontenrahmen_weg.csv, ZH/SEV nutzen musterkontenrahmen_miete.csv.
    Entweder wirtschaftsjahr_id oder objekt_id angeben. Bei objekt_id wird das
    neueste offene WJ des Objekts verwendet.
    """
    from apps.objekte.models import Objekt, Wirtschaftsjahr

    if wirtschaftsjahr_id:
        wj = Wirtschaftsjahr.objects.select_related('objekt').get(pk=wirtschaftsjahr_id)
        objekt = wj.objekt
    elif objekt_id:
        objekt = Objekt.objects.get(pk=objekt_id)
        wj = (
            Wirtschaftsjahr.objects
            .filter(objekt=objekt, status='offen')
            .order_by('-jahr')
            .first()
        )
        if wj is None:
            wj = Wirtschaftsjahr.objects.filter(objekt=objekt).order_by('-jahr').first()
        if wj is None:
            raise ValueError('Kein Wirtschaftsjahr für dieses Objekt vorhanden.')
    else:
        raise ValueError('wirtschaftsjahr_id oder objekt_id erforderlich.')

    zeilen = musterkontenrahmen_lesen(objekt.objekt_typ)

    # Guard: Konten existieren bereits in einem anderen WJ dieses Objekts.
    # Verhindert, dass bei Folgejahr-Eröffnung versehentlich ein doppelter
    # Kontenrahmen für das neue WJ angelegt wird. Der Kontenrahmen ist
    # Objekt-weit eindeutig — Konten werden per _kopiere_konten() ins neue
    # WJ verschoben, nicht neu angelegt.
    if Konto.objects.filter(wirtschaftsjahr__objekt=objekt).exclude(wirtschaftsjahr=wj).exists():
        return {'angelegt': 0}

    angelegt = 0
    for row in zeilen:
        _, created = Konto.objects.get_or_create(
            wirtschaftsjahr=wj,
            kontonummer=row['kontonummer'],
            defaults=_konto_defaults_aus_csv_zeile(row),
        )
        if created:
            angelegt += 1
    return {'angelegt': angelegt}


def kontenrahmen_miete_nachziehen(objekt, dry_run: bool = False) -> dict:
    """Zieht für ein Bestandsobjekt ZH/SEV die fehlenden Konten des Miete-Rahmens nach.

    Ziel ist das neueste OFFENE Wirtschaftsjahr (ohne offenes WJ wird das Objekt
    übersprungen). Es werden ausschließlich fehlende Konten angelegt — vorhandene
    Konten (auch WEG-Konten aus dem alten Wizard) werden weder geändert noch
    gelöscht. Der 'Konten in anderem WJ'-Guard von kontenrahmen_anlegen gilt hier
    bewusst nicht. Mit dry_run wird nichts geschrieben.

    Rückgabe: {objekt: Objektnummer, wirtschaftsjahr: Jahr|None,
               fehlend: [Kontonummern], angelegt: int, uebersprungen: Grund|None}
    """
    from apps.objekte.models import Wirtschaftsjahr

    if objekt.objekt_typ not in MIETOBJEKT_TYPEN:
        raise ValueError('Nachziehen des Miete-Kontenrahmens gilt nur für ZH/SEV-Objekte.')

    ergebnis = {
        'objekt': objekt.objektnummer,
        'wirtschaftsjahr': None,
        'fehlend': [],
        'angelegt': 0,
        'uebersprungen': None,
    }

    with transaction.atomic():
        wj = (
            Wirtschaftsjahr.objects
            .filter(objekt=objekt, status='offen')
            .order_by('-jahr')
            .first()
        )
        if wj is None:
            ergebnis['uebersprungen'] = 'Kein offenes Wirtschaftsjahr'
            return ergebnis
        ergebnis['wirtschaftsjahr'] = wj.jahr

        vorhanden = set(Konto.objects.filter(wirtschaftsjahr=wj).values_list('kontonummer', flat=True))
        fehlende_zeilen = [
            row for row in musterkontenrahmen_lesen(objekt.objekt_typ)
            if row['kontonummer'] not in vorhanden
        ]
        ergebnis['fehlend'] = [row['kontonummer'] for row in fehlende_zeilen]
        if dry_run:
            return ergebnis

        for row in fehlende_zeilen:
            _, created = Konto.objects.get_or_create(
                wirtschaftsjahr=wj,
                kontonummer=row['kontonummer'],
                defaults=_konto_defaults_aus_csv_zeile(row),
            )
            if created:
                ergebnis['angelegt'] += 1
    return ergebnis


def kontenanpassungen_miete_anwenden(wirtschaftsjahr, konten: list[dict]) -> int:
    """Wendet Wizard-Schritt-7-Anpassungen auf einen ZH/SEV-Kontenrahmen an.

    Es werden nur bereits vorhandene Konten des Miete-Rahmens aktualisiert
    (aktiv, direktes_buchen, verteilerschluessel, abrechnungsart, kontoname) und
    nur die Felder, die im Eintrag tatsächlich gesetzt sind. Einträge zu
    Kontonummern außerhalb des Miete-Rahmens (z. B. WEG-Konten aus alten
    Entwürfen) werden ignoriert, es wird nie ein Konto angelegt.
    Rückgabe: Anzahl der aktualisierten Konten.
    """
    rahmen_nummern = {row['kontonummer'] for row in musterkontenrahmen_lesen('ZH')}
    aktualisiert = 0
    for k in konten:
        nummer = k.get('kontonummer', '')
        if nummer not in rahmen_nummern:
            continue
        felder = {}
        if 'aktiv' in k:
            felder['aktiv'] = bool(k['aktiv'])
        if 'direktes_buchen' in k:
            felder['direktes_buchen'] = bool(k['direktes_buchen'])
        if 'verteilerschluessel' in k:
            felder['verteilerschluessel'] = k['verteilerschluessel'] or None
        if 'abrechnungsart' in k:
            felder['abrechnungsart'] = k['abrechnungsart'] or None
        name = k.get('kontoname') or k.get('bezeichnung')
        if name:
            felder['kontoname'] = name
        if not felder:
            continue
        # save() statt update(): Konto.save() erzwingt die Invarianten der Kontoart
        # (Summierung -> kein direktes Buchen, Unterkonto -> ARGE).
        konto = Konto.objects.filter(wirtschaftsjahr=wirtschaftsjahr, kontonummer=nummer).first()
        if konto is None:
            continue
        for feld, wert in felder.items():
            setattr(konto, feld, wert)
        konto.save()
        aktualisiert += 1
    return aktualisiert


def abrechnungsarten_anlegen(objekt_id: str, ruecklagen: list | None = None) -> int:
    """Legt die 6 Standard-Abrechnungsarten + ggf. Rücklage II+ an. Idempotent."""
    from apps.objekte.models import Objekt
    objekt = Objekt.objects.get(pk=objekt_id)
    angelegt = 0

    for code, bezeichnung in MUSTER_ABRECHNUNGSARTEN:
        _, created = Abrechnungsart.objects.get_or_create(
            objekt=objekt, code=code,
            defaults={'bezeichnung': bezeichnung, 'aktiv': True},
        )
        if created:
            angelegt += 1

    for r in (ruecklagen or []):
        reihenfolge = int(r.get('reihenfolge', 0))
        if reihenfolge <= 1:
            continue
        code = str(910 + reihenfolge)
        _, created = Abrechnungsart.objects.get_or_create(
            objekt=objekt, code=code,
            defaults={'bezeichnung': f'Rücklage {_roman(reihenfolge)}', 'aktiv': True},
        )
        if created:
            angelegt += 1

    return angelegt


MUSTER_VS = [
    # (schluessel, vs_typ, bezeichnung, einheit_einheit, reihenfolge)
    ('001', 'flaeche',   'Wohnfläche',               'qm',  1),
    ('010', 'mea',       'MEA Gesamt',               'TEL', 10),
    ('030', 'kopf',      'Anzahl Einheiten Gesamt',  '',    30),
    ('031', 'kopf',      'Anzahl Wohnungen',         '',    31),
    ('032', 'kopf',      'Anzahl Stellplätze',       '',    32),
    ('100', 'direkt',    'Direktkosten Eigentümer',  '',   100),
    ('140', 'verbrauch', 'Heizkosten nach Verbrauch','kWh',140),
]

_ZEITLOS_TYPEN = {'flaeche', 'mea', 'kopf', 'direkt'}


def verteilerschluessel_anlegen(objekt_id: str) -> int:
    """Legt 7 Muster-Verteilerschlüssel + VSBeteiligung für vorhandene Einheiten an.
    Idempotent. Gibt Anzahl neu angelegter VS zurück.
    """
    import datetime as dt
    from decimal import Decimal
    from apps.objekte.models import Objekt, Verteilerschluessel, VerteilerschluesselWert

    objekt    = Objekt.objects.prefetch_related('einheiten').get(pk=objekt_id)
    einheiten = list(objekt.einheiten.all())
    aktuelles_jahr = dt.date.today().year
    angelegt  = 0

    for schluessel, vs_typ, bezeichnung, einheit_einheit, reihenfolge in MUSTER_VS:
        vs, created = Verteilerschluessel.objects.get_or_create(
            objekt=objekt,
            schluessel=schluessel,
            defaults={
                'bezeichnung':   bezeichnung,
                'vs_typ':        vs_typ,
                'aktiv':         True,
                'schluessel_typ': vs_typ,
                'einheit':       einheit_einheit,
                'reihenfolge':   reihenfolge,
            },
        )
        if created:
            angelegt += 1

        if vs_typ == 'direkt' or not einheiten:
            continue

        wj = 0 if vs_typ in _ZEITLOS_TYPEN else aktuelles_jahr

        for einheit in einheiten:
            beteiligt = True
            if vs_typ == 'kopf' and schluessel == '031':
                beteiligt = einheit.einheit_typ == 'Wohnung'
            elif vs_typ == 'kopf' and schluessel == '032':
                beteiligt = einheit.einheit_typ == 'Stellplatz'

            wert   = None
            quelle = 'stammdaten'
            if vs_typ == 'kopf':
                wert = Decimal('1.0000')
            elif vs_typ == 'verbrauch':
                quelle = 'manuell'

            VerteilerschluesselWert.objects.get_or_create(
                schluessel=vs,
                einheit=einheit,
                wirtschaftsjahr=wj,
                defaults={
                    'beteiligt':          beteiligt,
                    'wert':               wert,
                    'einzelwert_einheit': einheit_einheit,
                    'quelle':             quelle,
                },
            )

    return angelegt


def ruecklagen_konten_anlegen(
    ruecklagen: list,
    wirtschaftsjahr_id: str | None = None,
    objekt_id: str | None = None,
) -> int:
    """Legt Sachkonten für Rücklage II+ an (3 Konten je Rücklage).
    ruecklagen: list of dicts mit 'reihenfolge'.
    Rücklage I (reihenfolge=1) ist bereits im Musterkontenrahmen.
    """
    from apps.objekte.models import Wirtschaftsjahr

    if wirtschaftsjahr_id:
        wj = Wirtschaftsjahr.objects.get(pk=wirtschaftsjahr_id)
    elif objekt_id:
        wj = (
            Wirtschaftsjahr.objects
            .filter(objekt_id=objekt_id, status='offen')
            .order_by('-jahr')
            .first()
        )
        if wj is None:
            wj = Wirtschaftsjahr.objects.filter(objekt_id=objekt_id).order_by('-jahr').first()
        if wj is None:
            raise ValueError('Kein Wirtschaftsjahr für dieses Objekt vorhanden.')
    else:
        raise ValueError('wirtschaftsjahr_id oder objekt_id erforderlich.')

    angelegt = 0
    for r in ruecklagen:
        reihenfolge = int(r['reihenfolge'])
        if reihenfolge <= 1:
            continue
        n = 910 + reihenfolge
        assert n != 910, 'Suffix .910 darf niemals vergeben werden'
        abr = str(n)
        konten_defs = [
            {'kontonummer': f'0991{reihenfolge}', 'kontoname': f'Bank {n} Rücklage {reihenfolge}',
             'abrechnungsart': abr, 'direktes_buchen': False, 'verteilerschluessel': None,
             'kontoart': 'standard', 'arge_konto': False},
            {'kontonummer': f'5791{reihenfolge}', 'kontoname': f'Rücklage {reihenfolge}',
             'abrechnungsart': abr, 'direktes_buchen': False, 'verteilerschluessel': '010',
             'kontoart': 'standard', 'arge_konto': False},
            {'kontonummer': f'4191{reihenfolge}', 'kontoname': f'Erlöse Rücklage {reihenfolge}',
             'abrechnungsart': abr, 'direktes_buchen': False, 'verteilerschluessel': None,
             'kontoart': 'standard', 'arge_konto': False},
        ]
        for kd in konten_defs:
            _, created = Konto.objects.get_or_create(
                wirtschaftsjahr=wj, kontonummer=kd['kontonummer'],
                defaults={**kd, 'arge_kostenart': None, 'aktiv': True},
            )
            if created:
                angelegt += 1
    return angelegt
