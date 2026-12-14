"""
Datenmigration (Stufe 5a-2): Buchungsarten 045 UST-VA und 046 UST-FA fuer die USt-Voranmeldung ZH/SEV.

* 045 'USt-Verrechnung Voranmeldung' (UST-VA): Verrechnung 1776 an 1780 (bzw. 1780 an 1576) beim Verbuchen.
* 046 'Zahlung/Erstattung Finanzamt (USt)' (UST-FA): Zahlung ans bzw. Erstattung vom Finanzamt (Stufe 5a-2b).

Beide sind Systembuchungsarten (nur durch den Service erzeugbar, nicht manuell waehlbar), ``buchungstyp`` None.
Idempotent: ``update_or_create`` je Nummer (Format wie seed_buchungsarten.BA_KATALOG; der Command traegt dieselben
Eintraege). Reverse: loescht die beiden BAs nur, wenn keine Buchung sie benutzt (PROTECT); sonst bleiben sie stehen.
"""
from django.db import migrations

# nr, kuerzel, bezeichnung
BA_UST = [
    ('045', 'UST-VA', 'USt-Verrechnung Voranmeldung'),
    ('046', 'UST-FA', 'Zahlung/Erstattung Finanzamt (USt)'),
]


def seed_buchungsarten_ust(apps, schema_editor):
    Buchungsart = apps.get_model('buchhaltung', 'Buchungsart')
    for nr, kuerzel, bezeichnung in BA_UST:
        Buchungsart.objects.update_or_create(
            nr=nr,
            defaults=dict(
                kuerzel=kuerzel, bezeichnung=bezeichnung,
                einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
                umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False,
                system_buchungsart=True, default_konto_soll_pattern='', default_konto_haben_pattern='',
                buchungstyp=None, richtung=None, vier_augen_schwelle=None, aktiv=True,
            ),
        )


def entferne_buchungsarten_ust(apps, schema_editor):
    Buchungsart = apps.get_model('buchhaltung', 'Buchungsart')
    Buchung = apps.get_model('buchhaltung', 'Buchung')
    for nr, _kuerzel, _bezeichnung in BA_UST:
        ba = Buchungsart.objects.filter(nr=nr).first()
        if ba is not None and not Buchung.objects.filter(buchungsart=ba).exists():
            ba.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0077_ust_voranmeldung'),
    ]

    operations = [
        migrations.RunPython(seed_buchungsarten_ust, entferne_buchungsarten_ust),
    ]
