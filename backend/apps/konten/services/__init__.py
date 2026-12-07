import csv
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max

from ..models import Abrechnungsart, Konto, Personenkonto


# musterkontenrahmen_weg.csv liegt unter backend/fixtures/ — vier Ebenen über
# dieser Datei (services → konten → apps → backend).
FIXTURE_PATH = Path(__file__).resolve().parents[3] / 'fixtures' / 'musterkontenrahmen_weg.csv'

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


def kontenrahmen_anlegen(wirtschaftsjahr_id: str | None = None, objekt_id: str | None = None) -> dict:
    """Legt alle 70 Muster-Sachkonten für ein WEG-WJ an. Idempotent.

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

    if objekt.objekt_typ != 'WEG':
        raise ValueError('Musterkontenrahmen gilt nur für WEG-Objekte.')

    # Guard: Konten existieren bereits in einem anderen WJ dieses Objekts.
    # Verhindert, dass bei Folgejahr-Eröffnung versehentlich ein doppelter
    # Kontenrahmen für das neue WJ angelegt wird. Der Kontenrahmen ist
    # Objekt-weit eindeutig — Konten werden per _kopiere_konten() ins neue
    # WJ verschoben, nicht neu angelegt.
    if Konto.objects.filter(wirtschaftsjahr__objekt=objekt).exclude(wirtschaftsjahr=wj).exists():
        return {'angelegt': 0}

    angelegt = 0
    with open(FIXTURE_PATH, encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f, delimiter=';')
        for row in reader:
            _, created = Konto.objects.get_or_create(
                wirtschaftsjahr=wj,
                kontonummer=row['kontonummer'],
                defaults={
                    'kontoname':           row['kontoname'],
                    'abrechnungsart':      row['abrechnungsart'] or None,
                    'direktes_buchen':     row['direktes_buchen'] == 'ja',
                    'verteilerschluessel': row['verteilerschluessel'] or None,
                    'kontoart':            row['kontoart'],
                    'arge_konto':          row['arge_konto'] == 'ja',
                    'arge_kostenart':      row['arge_kostenart'] or None,
                    'aktiv':               True,
                },
            )
            if created:
                angelegt += 1
    return {'angelegt': angelegt}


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
