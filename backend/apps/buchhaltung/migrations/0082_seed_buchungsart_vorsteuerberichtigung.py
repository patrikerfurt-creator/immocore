"""
Datenmigration (Stufe 5c-4a): Buchungsart 047 VST-BER fuer den Jahresausgleich der Vorsteuer-Aufteilung.

* 047 'Vorsteuerberichtigung § 15 Abs. 4 UStG' (VST-BER): Berichtigung 1576 <-> Aufwandskonto zum 31.12. (Stufe 5c-4b).

Systembuchungsart (nur durch den Service erzeugbar, nicht manuell waehlbar), ``beleg_pflicht`` False,
``sperre_nach_jahresabschluss`` True, ``buchungstyp`` None; uebrige Felder wie 045/046 in 0078. Idempotent:
``update_or_create`` je Nummer (Format wie seed_buchungsarten.BA_KATALOG; der Command traegt denselben Eintrag).
Reverse: loescht die BA nur, wenn keine Buchung sie benutzt (PROTECT); sonst bleibt sie stehen.
"""
from django.db import migrations

NR = '047'
KUERZEL = 'VST-BER'
BEZEICHNUNG = 'Vorsteuerberichtigung § 15 Abs. 4 UStG'


def seed_buchungsart_vorsteuerberichtigung(apps, schema_editor):
    Buchungsart = apps.get_model('buchhaltung', 'Buchungsart')
    Buchungsart.objects.update_or_create(
        nr=NR,
        defaults=dict(
            kuerzel=KUERZEL, bezeichnung=BEZEICHNUNG,
            einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
            umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, sperre_nach_jahresabschluss=True,
            system_buchungsart=True, default_konto_soll_pattern='', default_konto_haben_pattern='',
            buchungstyp=None, richtung=None, vier_augen_schwelle=None, aktiv=True,
        ),
    )


def entferne_buchungsart_vorsteuerberichtigung(apps, schema_editor):
    Buchungsart = apps.get_model('buchhaltung', 'Buchungsart')
    Buchung = apps.get_model('buchhaltung', 'Buchung')
    ba = Buchungsart.objects.filter(nr=NR).first()
    if ba is not None and not Buchung.objects.filter(buchungsart=ba).exists():
        ba.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0081_vorsteuer_ausgleich'),
    ]

    operations = [
        migrations.RunPython(seed_buchungsart_vorsteuerberichtigung, entferne_buchungsart_vorsteuerberichtigung),
    ]
