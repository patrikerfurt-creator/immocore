"""
Stufe 6d-3 (Zugang und Fristueberwachung der BK-Abrechnung Mieter): Schema an ``MietBKMieterabrechnung``. Es wird NICHTS gebucht und KEIN Bestandsdatum veraendert.

* Neue Felder ``zugang_art`` (Choices; Art des Zugangs, ``*_vermutet`` nur per ausdruecklicher Uebernahme), ``zugang_nachweis`` (Text, nur anhaengen),
  ``zugang_erfasst_von`` (FK Benutzer, PROTECT) und ``zugang_erfasst_am``; Choices fuer ``versandweg`` (email, brief, persoenlich, bote, einschreiben, sonstig).
* Checks ``ck_miet_bk_mabr_zugang_art`` (Zugangsdatum und -art nur zusammen), ``ck_miet_bk_mabr_versand_vollst`` (Versandweg und -zeitpunkt nur zusammen) und
  ``ck_miet_bk_mabr_versandweg`` (Weg aus der festen Liste).
* Erste Operation: Bestands-Guard (nur lesend). Eine Zeile mit ``zugang_am`` (die Art liesse sich nicht ehrlich nachtragen), mit unbekanntem ``versandweg`` oder mit nur einem
  von ``versandweg``/``versendet_am`` wuerde die neuen Checks verletzen; die Migration bricht dann mit RuntimeError ab, bevor etwas geschrieben wird (manuelle Klaerung statt
  stillem Umschreiben GoBD-relevanter Angaben). In der Code-Linie 6d-2 entstehen solche Zeilen nicht (``zugang_am`` setzt bis 6d-3 niemand, ``versandweg``/``versendet_am`` nur zusammen).
* Letzte Operation: Rueckbau-Guard. Rueckwaerts (laeuft als ERSTES) bricht er mit RuntimeError ab, wenn eine Zugangsart, ein Nachweis oder ein Erfasser gespeichert ist
  (sie gingen mit den Spalten verloren).

Prod/Test nur mit separater Freigabe des Nutzers.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


VERSANDWEGE = ('', 'email', 'brief', 'persoenlich', 'bote', 'einschreiben', 'sonstig')


def noop(apps, schema_editor):
    pass


def pruefe_bestand_vor_checks(apps, schema_editor):
    """Vorwaerts: bricht ab, wenn Bestandszeilen die neuen Checks verletzen wuerden (nur lesend)."""
    MA = apps.get_model('buchhaltung', 'MietBKMieterabrechnung')
    mit_zugang = MA.objects.filter(zugang_am__isnull=False).count()
    unbekannter_weg = MA.objects.exclude(versandweg__in=VERSANDWEGE).count()
    unvollstaendig = (MA.objects.filter(versendet_am__isnull=True).exclude(versandweg='').count()
                      + MA.objects.filter(versendet_am__isnull=False, versandweg='').count())
    if mit_zugang or unbekannter_weg or unvollstaendig:
        raise RuntimeError(
            f'Migration 0094 kann nicht angewendet werden: {mit_zugang} Mieterabrechnung(en) mit Zugangsdatum ohne Zugangsart, {unbekannter_weg} mit unbekanntem Versandweg, '
            f'{unvollstaendig} mit Versandweg ohne Versandzeitpunkt (oder umgekehrt). Diese Angaben sind GoBD-relevant und werden nicht still umgeschrieben - bitte '
            'die Zeilen manuell klaeren (Zugangsart/Versandweg bzw. Versandzeitpunkt nachtragen) und die Migration danach erneut ausfuehren.'
        )


def pruefe_rueckbau_ohne_zugangsangaben(apps, schema_editor):
    """Rueckwaerts: nur, wenn keine Zugangsart, kein Nachweis und kein Erfasser gespeichert sind (sie gingen mit den Spalten verloren)."""
    MA = apps.get_model('buchhaltung', 'MietBKMieterabrechnung')
    if (MA.objects.exclude(zugang_art='').exists() or MA.objects.exclude(zugang_nachweis='').exists()
            or MA.objects.filter(zugang_erfasst_von__isnull=False).exists()):
        raise RuntimeError(
            'Migration 0094 kann nicht zurückgenommen werden: Es gibt Mieterabrechnungen mit erfasstem Zugang (Zugangsart, Nachweis, Erfasser). '
            'Rückbau nur ohne solche Angaben - sie sind der Nachweis für die Abrechnungsfrist (§ 556 Abs. 3 BGB) und dürfen nicht verloren gehen.'
        )


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0093_ba_guthaben_auszahlung'),
        ('dokumente', '0015_titel_fuer_bestandsmails'),
        ('konten', '0009_personenkonto_mieter'),
        ('personen', '0035_mietvertrag_bk_stammdaten'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(pruefe_bestand_vor_checks, noop),
        migrations.AddField(
            model_name='mietbkmieterabrechnung',
            name='zugang_art',
            field=models.CharField(blank=True, choices=[('email_vermutet', 'E-Mail (vermuteter Zugang)'), ('brief_vermutet', 'Brief (vermuteter Zugang)'), ('einschreiben', 'Einschreiben'), ('bote', 'Bote'), ('persoenlich', 'Persönlich übergeben'), ('sonstig', 'Sonstiger Nachweis')], max_length=20),
        ),
        migrations.AddField(
            model_name='mietbkmieterabrechnung',
            name='zugang_erfasst_am',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='mietbkmieterabrechnung',
            name='zugang_erfasst_von',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='mietbkmieterabrechnung',
            name='zugang_nachweis',
            field=models.TextField(blank=True, help_text='Nachweis des Zugangs bzw. Versands; Aenderungen werden angehaengt (nie ueberschrieben).'),
        ),
        migrations.AlterField(
            model_name='mietbkmieterabrechnung',
            name='versandweg',
            field=models.CharField(blank=True, choices=[('email', 'E-Mail'), ('brief', 'Brief'), ('persoenlich', 'Persönlich übergeben'), ('bote', 'Bote'), ('einschreiben', 'Einschreiben'), ('sonstig', 'Sonstiger Weg')], max_length=20),
        ),
        migrations.AddConstraint(
            model_name='mietbkmieterabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('zugang_am__isnull', True), ('zugang_art', '')), models.Q(('zugang_am__isnull', False), models.Q(('zugang_art', ''), _negated=True)), _connector='OR'), name='ck_miet_bk_mabr_zugang_art'),
        ),
        migrations.AddConstraint(
            model_name='mietbkmieterabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('versendet_am__isnull', True), ('versandweg', '')), models.Q(('versendet_am__isnull', False), models.Q(('versandweg', ''), _negated=True)), _connector='OR'), name='ck_miet_bk_mabr_versand_vollst'),
        ),
        migrations.AddConstraint(
            model_name='mietbkmieterabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(('versandweg__in', ['', 'email', 'brief', 'persoenlich', 'bote', 'einschreiben', 'sonstig'])), name='ck_miet_bk_mabr_versandweg'),
        ),
        migrations.RunPython(noop, pruefe_rueckbau_ohne_zugangsangaben),
    ]
