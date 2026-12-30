"""
Gliederung der Wohnungs- und Eigentuemerakte plus die ersten Ablageregeln.

Bis hierher hatten nur die Hausakte (01-20) und "21 Schriftwechsel" Register;
Wohnungs- und Eigentuemerakte bestanden ausschliesslich aus "Ohne Register".

CODES mit Buchstaben-Praefix (W.., E.., WE..), damit sie nicht mit der
Hausakte 01-21 kollidieren — die Codes der gemeinsamen Gliederung sind
global eindeutig.

WE01 (Entscheidung Patrik): Einzelwirtschaftsplan und Einzelabrechnung
gehoeren in die Wohnungs- UND die Eigentuemerakte. Das Dokument liegt einmal
an der Einheit; die Eigentuemerakte holt es ueber die Besitzzeit dazu. Der
Gesamtwirtschaftsplan und die Gesamtabrechnung bleiben in der Hausakte 19.

BESTAND: Dokumente, die schon ein Register haben, bekommen
``register_quelle='hand'`` — so ueberschreibt sie kein spaeterer Regellauf.
Das Einsortieren des uebrigen Bestands nach den Regeln ist bewusst NICHT
Teil dieser Migration, sondern laeuft ueber ``manage.py
ablageregeln_anwenden`` (erst Trockenlauf, dann ``--ja``).
"""
import uuid

from django.db import migrations

W, E, WE = 'wohnung', 'eigentuemer', 'wohnung_eigentuemer'

# (code, bezeichnung, sortierung, aktenart, hinweis)
REGISTER = [
    ('W01', 'Kaufvertrag / Grundbuch', 10, W,
     'Kaufvertrag, Grundbuchauszug, Auflassung.'),
    ('W02', 'Aufteilungsplan / Grundrisse / Sondernutzungsrechte', 20, W, ''),
    ('W03', 'Zähler / Messdienst Wohnung', 30, W,
     'Zählerwechsel, Ablesungen und Geräte in dieser Einheit. Der '
     'Messdienstvertrag des Hauses gehört in die Hausakte 04.'),
    ('W04', 'Schäden / Instandsetzung Sondereigentum', 40, W,
     'Schäden am Gemeinschaftseigentum gehören in die Hausakte 18.'),
    ('W05', 'Bauliche Veränderungen / Genehmigungen', 50, W, ''),
    ('W06', 'Nutzung / Vermietungsmeldung', 60, W,
     'Selbstnutzung, Vermietungsmeldung, Nutzungsänderung.'),
    ('E01', 'Stammdaten / Vollmachten / Erbnachweis', 10, E, ''),
    ('E02', 'SEPA-Mandat / Zahlungsweg', 20, E, ''),
    ('E03', 'Hausgeld / Mahnwesen', 30, E,
     'Mahnungen, Ratenvereinbarungen. Ein Klageverfahren wird als Vorgang '
     '"Hausgeldklage" geführt.'),
    ('E04', 'EV-Einladungen / Stimmrechtsvollmachten', 40, E,
     'Die persönlich versandte Einladung. Die neutrale Fassung liegt in '
     'der Hausakte 16.'),
    ('E05', 'Eigentümerwechsel / Verwalterzustimmung', 50, E, ''),
    ('WE01', 'Wirtschaftsplan / Abrechnung (Einzel)', 70, WE,
     'Einzelwirtschaftsplan und Einzelabrechnung. Liegt an der Einheit und '
     'erscheint in der Wohnungsakte und in der Eigentümerakte des '
     'jeweiligen Eigentümers (nach Besitzzeit). Gesamtwirtschaftsplan und '
     'Gesamtabrechnung gehören in die Hausakte 19.'),
]

# (merkmal, wert, aktenart, registercode, hinweis)
REGELN = [
    ('kategorie', 'EV-Protokoll', '', '14', ''),
    ('kategorie', 'EV-Beschluss', '', '15', ''),
    ('dokument_typ', 'beschluss', '', '15', ''),
    # KEINE Regel fuer die neutrale EV-Einladung am Objekt: die legt das
    # EV-Modul selbst in die Untergliederung "16/x" dieser Versammlung ab,
    # sobald Task 3 erledigt ist (ev_service.lege_einladung_in_hausakte_ab).
    ('kategorie', 'EV-Einladung', 'eigentuemer', 'E04', 'Persönlich versandte Fassung'),
    ('kategorie', 'Hausordnung', 'haus', '09', ''),
    ('kategorie', 'Jahresabrechnung', 'wohnung', 'WE01', 'Einzelabrechnung'),
    ('kategorie', 'Einzelwirtschaftsplan', 'wohnung', 'WE01', ''),
    ('dokument_typ', 'abrechnung', 'haus', '19', 'Gesamtabrechnung / Gesamt-WP'),
    ('dokument_typ', 'abrechnung', 'wohnung', 'WE01', ''),
    ('dokument_typ', 'abrechnung', 'eigentuemer', 'WE01', ''),
    ('vorgangstyp', 'versicherungsschaden', 'haus', '06', ''),
    ('vorgangstyp', 'sanierung', 'haus', '18', ''),
    ('vorgangstyp', 'maengelmeldung', 'haus', '18', ''),
    ('vorgangstyp', 'maengelmeldung', 'wohnung', 'W04', ''),
    ('vorgangstyp', 'anfechtung', 'haus', '17', ''),
    ('vorgangstyp', 'hausgeldklage', 'haus', '17', ''),
    ('vorgangstyp', 'hausgeldklage', 'eigentuemer', 'E03', ''),
]


def seed(apps, schema_editor):
    Aktenregister = apps.get_model('dokumente', 'Aktenregister')
    Ablageregel = apps.get_model('dokumente', 'Ablageregel')
    Dokument = apps.get_model('dokumente', 'Dokument')

    for code, bezeichnung, sortierung, aktenart, hinweis in REGISTER:
        Aktenregister.objects.get_or_create(
            code=code, objekt=None,
            defaults={'id': uuid.uuid4(), 'bezeichnung': bezeichnung,
                      'sortierung': sortierung, 'aktenart': aktenart,
                      'hinweis': hinweis, 'aktiv': True})

    for merkmal, wert, aktenart, code, hinweis in REGELN:
        register = Aktenregister.objects.filter(code=code, objekt=None).first()
        if register is None:
            # Ein Hausakten-Register wurde im Admin geloescht/umbenannt —
            # dann diese Regel auslassen statt die Migration abzubrechen.
            continue
        Ablageregel.objects.get_or_create(
            merkmal=merkmal, wert=wert, aktenart=aktenart,
            defaults={'id': uuid.uuid4(), 'register': register,
                      'hinweis': hinweis, 'aktiv': True})

    Dokument.objects.filter(register__isnull=False, register_quelle='').update(
        register_quelle='hand')


def unseed(apps, schema_editor):
    Aktenregister = apps.get_model('dokumente', 'Aktenregister')
    Ablageregel = apps.get_model('dokumente', 'Ablageregel')
    for merkmal, wert, aktenart, *_ in REGELN:
        Ablageregel.objects.filter(merkmal=merkmal, wert=wert, aktenart=aktenart).delete()
    for code, *_ in REGISTER:
        register = Aktenregister.objects.filter(code=code, objekt__isnull=True).first()
        if (register and not register.dokumente.exists()
                and not register.unterregister.exists()
                and not register.ablageregeln.exists()):
            register.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('dokumente', '0016_ablageregel_register_quelle'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
