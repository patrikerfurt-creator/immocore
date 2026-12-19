"""
Datenmigration (Stufe 6c-1): Buchungsarten der Betriebskostenabrechnung Mieter ZH/SEV.

* 017 'BK-NZ' Nachzahlung BK-Abrechnung Mieter (ZH/SEV): Sollstellung ``typ='bk_abrechnung'`` (Soll Personenkonto / Haben Erloes 41610, ggf. 1776).
* 018 'BK-GS' Erstattung BK-Abrechnung Mieter (ZH/SEV): Gutschrift ``MietZahlung quelle='bk_erstattung'`` (Soll Erloes 41610, ggf. 1776 / Haben Personenkonto).

Systembuchungsarten (nur durch den Service erzeugbar), ``buchungstyp`` None, ``beleg_pflicht`` False, ``umlage`` 'gesperrt', Standard-Erloeskonto 41610
(nur Anzeige; die Verbuchung loest das Erloeskonto streng ueber ``ERLOESKONTO_BK`` im Wirtschaftsjahr auf). Es wird NICHTS Fremdes ueberschrieben
(Muster 0085/0088; erst pruefen, dann schreiben):

* Nummer frei -> anlegen.
* Nummer belegt mit exakt unserem Kuerzel -> unveraendert lassen (idempotent).
* Nummer belegt mit anderem Kuerzel -> harter Abbruch (RuntimeError), die Migration schreibt dann nichts.

Reverse: loescht nur BAs mit exakt unserem Kuerzel und nur, wenn keine Buchung und keine Sollstellungsposition sie benutzt, sonst RuntimeError.
"""
from django.db import migrations

# nr, kuerzel, bezeichnung
BA_BK = [
    ('017', 'BK-NZ', 'Nachzahlung BK-Abrechnung Mieter (ZH/SEV)'),
    ('018', 'BK-GS', 'Erstattung BK-Abrechnung Mieter (ZH/SEV)'),
]
ERLOESKONTO_BK = '41610'


def seed_buchungsarten_bk(apps, schema_editor):
    Buchungsart = apps.get_model('buchhaltung', 'Buchungsart')
    fehlend = []
    for nr, kuerzel, bezeichnung in BA_BK:
        vorhanden = Buchungsart.objects.filter(nr=nr).first()
        if vorhanden is None:
            fehlend.append((nr, kuerzel, bezeichnung))
        elif vorhanden.kuerzel != kuerzel:
            raise RuntimeError(
                f'Migration 0091: Buchungsart-Nummer {nr} ist bereits mit dem Kürzel „{vorhanden.kuerzel}“ belegt '
                f'(erwartet „{kuerzel}“ oder frei). Abbruch, damit nichts Fremdes überschrieben wird — '
                'bitte die Belegung klären und die BK-Buchungsarten manuell umnummerieren.'
            )
    for nr, kuerzel, bezeichnung in fehlend:
        Buchungsart.objects.create(
            nr=nr, kuerzel=kuerzel, bezeichnung=bezeichnung,
            einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
            umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, sperre_nach_jahresabschluss=True,
            system_buchungsart=True, default_konto_soll_pattern='', default_konto_haben_pattern='',
            buchungstyp=None, richtung=None, vier_augen_schwelle=None, erloeskonto_default_nr=ERLOESKONTO_BK, aktiv=True,
        )


def entferne_buchungsarten_bk(apps, schema_editor):
    Buchungsart = apps.get_model('buchhaltung', 'Buchungsart')
    Buchung = apps.get_model('buchhaltung', 'Buchung')
    Position = apps.get_model('buchhaltung', 'MietSollstellungPosition')
    for nr, kuerzel, _bezeichnung in BA_BK:
        ba = Buchungsart.objects.filter(nr=nr, kuerzel=kuerzel).first()      # nur exakt unser Kuerzel
        if ba is None:
            continue
        if Buchung.objects.filter(buchungsart=ba).exists() or Position.objects.filter(ba=ba).exists():
            raise RuntimeError(
                f'Migration 0091 kann nicht zurückgenommen werden: Die Buchungsart {nr} „{kuerzel}“ wird bereits von Buchungen bzw. '
                'Sollstellungspositionen benutzt. Rückbau nur ohne BK-Buchungen.'
            )
        ba.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0090_bk_verbuchung'),
    ]

    operations = [
        migrations.RunPython(seed_buchungsarten_bk, entferne_buchungsarten_bk),
    ]
