"""
Datenmigration (Stufe 4f-8a): Buchungsarten der Mietkaution ZH/SEV.

* 048 'KAUT-EIN'  Kautionseingang (Soll Bank / Haben 1650).
* 049 'KAUT-ZINS' Kautionszinsen (Soll Kautionsbank / Haben 1650; Service ab Stufe 4f-8b).
* 057 'KAUT-RZ'   Kautionsrueckzahlung (Soll 1650 / Haben Kautionsbank; Service ab 4f-8b).
* 058 'KAUT-VERR' Kautionsverrechnung/-einbehalt (Soll 1650 / Haben Personenkonto; Service ab 4f-8b).
* 059 'KAUT-EB'   Kautions-Eroeffnungsbestand (Soll 90000 / Haben 1650).

Systembuchungsarten (nur durch den Service erzeugbar, nicht manuell waehlbar), ``buchungstyp`` None (wie 045/046), ``beleg_pflicht``
False. Es wird NICHTS Fremdes ueberschrieben:

* Nummer frei -> anlegen.
* Nummer belegt mit exakt unserem Kuerzel -> unveraendert lassen (idempotent).
* Nummer belegt mit anderem Kuerzel -> harter Abbruch (RuntimeError), die Migration schreibt dann nichts.

Reverse: loescht nur BAs mit exakt unserem Kuerzel und nur, wenn keine Buchung sie benutzt (PROTECT).
"""
from django.db import migrations

# nr, kuerzel, bezeichnung
BA_KAUTION = [
    ('048', 'KAUT-EIN', 'Mietkaution Eingang'),
    ('049', 'KAUT-ZINS', 'Mietkaution Zinsen'),
    ('057', 'KAUT-RZ', 'Mietkaution Rückzahlung'),
    ('058', 'KAUT-VERR', 'Mietkaution Verrechnung/Einbehalt'),
    ('059', 'KAUT-EB', 'Mietkaution Eröffnungsbestand'),
]


def seed_buchungsarten_kaution(apps, schema_editor):
    Buchungsart = apps.get_model('buchhaltung', 'Buchungsart')
    # zuerst alles pruefen, dann schreiben: bei einem Konflikt wird nichts angelegt
    fehlend = []
    for nr, kuerzel, bezeichnung in BA_KAUTION:
        vorhanden = Buchungsart.objects.filter(nr=nr).first()
        if vorhanden is None:
            fehlend.append((nr, kuerzel, bezeichnung))
        elif vorhanden.kuerzel != kuerzel:
            raise RuntimeError(
                f'Migration 0085: Buchungsart-Nummer {nr} ist bereits mit dem Kürzel „{vorhanden.kuerzel}“ belegt '
                f'(erwartet „{kuerzel}“ oder frei). Abbruch, damit nichts Fremdes überschrieben wird — '
                'bitte die Belegung klären und die Kautions-Buchungsarten manuell umnummerieren.'
            )
    for nr, kuerzel, bezeichnung in fehlend:
        Buchungsart.objects.create(
            nr=nr, kuerzel=kuerzel, bezeichnung=bezeichnung,
            einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
            umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False,
            system_buchungsart=True, default_konto_soll_pattern='', default_konto_haben_pattern='',
            buchungstyp=None, richtung=None, vier_augen_schwelle=None, aktiv=True,
        )


def entferne_buchungsarten_kaution(apps, schema_editor):
    Buchungsart = apps.get_model('buchhaltung', 'Buchungsart')
    Buchung = apps.get_model('buchhaltung', 'Buchung')
    for nr, kuerzel, _bezeichnung in BA_KAUTION:
        ba = Buchungsart.objects.filter(nr=nr, kuerzel=kuerzel).first()      # nur exakt unser Kuerzel
        if ba is not None and not Buchung.objects.filter(buchungsart=ba).exists():
            ba.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0084_miet_kaution'),
    ]

    operations = [
        migrations.RunPython(seed_buchungsarten_kaution, entferne_buchungsarten_kaution),
    ]
