"""
Datenmigration (Stufe 4a-2, Mietzahlung): Tilgungs-Prioritaet der Buchungsarten 015/016.

Konvention wie im WEG-Pfad (``zahlungs_zuordnung_service._split_sort_key``): kleinere Zahl =
wird zuerst getilgt. Default fuer die Mietbuchhaltung: 016 Nebenkostenvorauszahlung (10) vor
015 Miete (20) — Entscheidung J5 des Designs Stufe 4; per Wert aenderbar.

Additiv und idempotent: gesetzt wird nur, wenn ``tilgungs_prioritaet`` leer ist; vorhandene
Werte (auch bewusst geaenderte) bleiben unberuehrt, fehlende Buchungsarten werden nicht
angelegt (das macht 0064). Reverse = noop.
"""
from django.db import migrations

PRIORITAETEN = {
    '016': 10,   # Nebenkostenvorauszahlung zuerst
    '015': 20,   # dann Miete
}


def seed_tilgungs_prioritaet(apps, schema_editor):
    Buchungsart = apps.get_model('buchhaltung', 'Buchungsart')
    for nr, prio in PRIORITAETEN.items():
        Buchungsart.objects.filter(nr=nr, tilgungs_prioritaet__isnull=True).update(tilgungs_prioritaet=prio)


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0065_miet_zahlung'),
    ]

    operations = [
        migrations.RunPython(seed_tilgungs_prioritaet, migrations.RunPython.noop),
    ]
