"""
Datenmigration (Stufe GA-1): Buchungsart 019 'GH-AUS' - Auszahlung von Mieterguthaben an den Mieter (ZH/SEV).

Buchung der Auszahlung: Soll Personenkonto / Haben Bank-Sachkonto, kein Steuerschluessel, ohne Erloeskonto (Systembuchungsart, nur durch den Service
erzeugbar), ``buchungstyp`` None, ``beleg_pflicht`` False, ``umlage`` 'gesperrt'. Vorab-Pruefung (Auftrag GA-1): die Nummer 019 war im Code, in den
Fixtures und in allen RunPython-Seeds unbenutzt (einziger Treffer: ein Test, der '019' als Beispiel einer UNBEKANNTEN Nummer fuer ``ba_text`` nimmt).
Es wird NICHTS Fremdes ueberschrieben (Muster 0085/0088/0091; erst pruefen, dann schreiben):

* Nummer frei -> anlegen.
* Nummer belegt mit exakt unserem Kuerzel -> unveraendert lassen (idempotent).
* Nummer belegt mit anderem Kuerzel -> harter Abbruch (RuntimeError), die Migration schreibt dann nichts.

Reverse: loescht nur die BA mit exakt unserem Kuerzel und nur, wenn keine Buchung sie benutzt, sonst RuntimeError (rohes DELETE, siehe Kommentar).
Prod/Test nur mit separater Freigabe des Nutzers.
"""
from django.db import migrations

NR = '019'
KUERZEL = 'GH-AUS'
BEZEICHNUNG = 'Auszahlung Mieterguthaben (ZH/SEV)'


def seed_buchungsart_guthaben_auszahlung(apps, schema_editor):
    Buchungsart = apps.get_model('buchhaltung', 'Buchungsart')
    vorhanden = Buchungsart.objects.filter(nr=NR).first()
    if vorhanden is not None:
        if vorhanden.kuerzel != KUERZEL:
            raise RuntimeError(
                f'Migration 0093: Buchungsart-Nummer {NR} ist bereits mit dem Kürzel „{vorhanden.kuerzel}“ belegt '
                f'(erwartet „{KUERZEL}“ oder frei). Abbruch, damit nichts Fremdes überschrieben wird — '
                'bitte die Belegung klären und die Buchungsart der Guthaben-Auszahlung manuell umnummerieren.'
            )
        return
    Buchungsart.objects.create(
        nr=NR, kuerzel=KUERZEL, bezeichnung=BEZEICHNUNG,
        einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
        umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, sperre_nach_jahresabschluss=True,
        system_buchungsart=True, default_konto_soll_pattern='', default_konto_haben_pattern='',
        buchungstyp=None, richtung=None, vier_augen_schwelle=None, erloeskonto_default_nr='', aktiv=True,
    )


def entferne_buchungsart_guthaben_auszahlung(apps, schema_editor):
    Buchungsart = apps.get_model('buchhaltung', 'Buchungsart')
    Buchung = apps.get_model('buchhaltung', 'Buchung')
    ba = Buchungsart.objects.filter(nr=NR, kuerzel=KUERZEL).first()      # nur exakt unser Kuerzel
    if ba is None:
        return
    if Buchung.objects.filter(buchungsart=ba).exists():
        raise RuntimeError(
            f'Migration 0093 kann nicht zurückgenommen werden: Die Buchungsart {NR} „{KUERZEL}“ wird bereits von Buchungen benutzt. '
            'Rückbau nur ohne Guthaben-Auszahlungen.'
        )
    # Rohes DELETE: der Django-Collector wuerde ueber die Rueckwaerts-Beziehungen des historischen Modells gehen (dort kann ein veraltetes Buchungsart-Modell stehen:
    # 'Cannot query ... Must be Buchungsart instance'). Referenzen sind oben geprueft; jede uebrige DB-Referenz bricht die (atomare) Migration per FK ab.
    Buchungsart.objects.filter(pk=ba.pk)._raw_delete(using=schema_editor.connection.alias)


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0092_miet_guthaben_auszahlung'),
    ]

    operations = [
        migrations.RunPython(seed_buchungsart_guthaben_auszahlung, entferne_buchungsart_guthaben_auszahlung),
    ]
