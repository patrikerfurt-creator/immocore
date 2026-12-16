# Stufe 5c-2: Vorsteuer anteilig (§ 15 Abs. 4 UStG): vorsteuer_kz 'anteilig', Quote-Snapshot + Schluessel-FK an der Rechnung,
# abziehbarer Betrag je Split, erweiterte Check-Constraints. Rein additiv (Felder null/leer); keine Datenmigration — Altzeilen
# ('', 'voll', 'nicht') haben Quote/Schluessel NULL und erfuellen alle Bedingungen. Abhaengigkeit auf buchhaltung 0080
# (VorsteuerSchluessel); zyklenfrei, da buchhaltung 0079/0080 nur von rechnungen 0030 abhaengen.
#
# ACHTUNG Rueckwaerts-Migration: Sie scheitert, sobald Zeilen mit vorsteuer_kz='anteilig' existieren (die alten, wieder
# eingesetzten Constraints ck_rg_vorsteuer_kz_gueltig/ck_rg_vorsteuer_betrag kennen 'anteilig' nicht) bzw. verwirft Quote/
# Schluessel-Verweis und Split-Snapshots. Nach dem produktiven Einsatz von 'anteilig' ist sie daher nicht mehr ausfuehrbar.

import django.db.models.deletion
from decimal import Decimal
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0080_vorsteuer_schluessel'),
        ('rechnungen', '0030_rechnung_vorsteuer'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='rechnung',
            name='ck_rg_vorsteuer_kz_gueltig',
        ),
        migrations.RemoveConstraint(
            model_name='rechnung',
            name='ck_rg_vorsteuer_betrag',
        ),
        migrations.AddField(
            model_name='rechnung',
            name='vorsteuer_quote',
            field=models.DecimalField(blank=True, decimal_places=2, help_text="Nur bei 'anteilig': abziehbarer Anteil in Prozent (Snapshot der Quote des Vorsteuer-Schluessels bei der Freigabe; wird nie vom Client geliefert).", max_digits=5, null=True),
        ),
        migrations.AddField(
            model_name='rechnung',
            name='vorsteuer_schluessel',
            field=models.ForeignKey(blank=True, help_text="Nur bei 'anteilig': der vorlaeufige Vorsteuer-Schluessel, dessen Quote bei der Freigabe festgehalten wurde.", null=True, on_delete=django.db.models.deletion.PROTECT, related_name='rechnungen', to='buchhaltung.vorsteuerschluessel'),
        ),
        migrations.AddField(
            model_name='rechnungsplitposition',
            name='vorsteuer_abziehbar',
            field=models.DecimalField(blank=True, decimal_places=2, help_text="Abziehbare Vorsteuer der Position (Snapshot bei der Freigabe): bei 'voll' = ust_betrag, bei 'anteilig' der abgerundete Anteil, sonst leer; 0 <= vorsteuer_abziehbar <= ust_betrag.", max_digits=12, null=True),
        ),
        migrations.AlterField(
            model_name='rechnung',
            name='vorsteuer_betrag',
            field=models.DecimalField(decimal_places=2, default=Decimal('0'), help_text="Abziehbarer Vorsteuerbetrag (Snapshot): 0 bei ''/'nicht', = ust_betrag bei 'voll', Summe der je Position abgerundeten Anteile bei 'anteilig'.", max_digits=12),
        ),
        migrations.AlterField(
            model_name='rechnung',
            name='vorsteuer_kz',
            field=models.CharField(blank=True, choices=[('', 'Nicht festgelegt (Altbestand / Objekt ohne Umsatzsteuer)'), ('voll', 'Vorsteuer voll abziehbar'), ('nicht', 'Kein Vorsteuerabzug'), ('anteilig', 'Vorsteuer anteilig abziehbar')], default='', help_text="'' = Altbestand/ohne Vorsteuerlogik, 'voll' = Vorsteuer wird bei der Freigabe gebucht, 'nicht' = kein Abzug. Nach der Freigabe unveraenderlich (Snapshot).", max_length=10),
        ),
        migrations.AddConstraint(
            model_name='rechnung',
            constraint=models.CheckConstraint(condition=models.Q(('vorsteuer_kz__in', ['', 'voll', 'nicht', 'anteilig'])), name='ck_rg_vorsteuer_kz_gueltig'),
        ),
        migrations.AddConstraint(
            model_name='rechnung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('vorsteuer_kz__in', ['', 'nicht']), ('vorsteuer_betrag', 0)), models.Q(('vorsteuer_kz', 'voll'), ('ust_betrag__isnull', False), ('vorsteuer_betrag', models.F('ust_betrag'))), models.Q(('vorsteuer_kz', 'anteilig'), ('ust_betrag__isnull', False), ('vorsteuer_quote__isnull', False), ('vorsteuer_schluessel__isnull', False), ('vorsteuer_quote__gte', 0), ('vorsteuer_quote__lte', 100), ('vorsteuer_betrag__gte', 0), ('vorsteuer_betrag__lte', models.F('ust_betrag'))), _connector='OR'), name='ck_rg_vorsteuer_betrag'),
        ),
        migrations.AddConstraint(
            model_name='rechnung',
            constraint=models.CheckConstraint(condition=models.Q(('vorsteuer_kz', 'anteilig'), models.Q(('vorsteuer_quote__isnull', True), ('vorsteuer_schluessel__isnull', True)), _connector='OR'), name='ck_rg_quote_nur_anteilig'),
        ),
        migrations.AddConstraint(
            model_name='rechnungsplitposition',
            constraint=models.CheckConstraint(condition=models.Q(('vorsteuer_abziehbar__isnull', True), models.Q(('ust_betrag__isnull', False), ('vorsteuer_abziehbar__gte', 0), ('vorsteuer_abziehbar__lte', models.F('ust_betrag'))), _connector='OR'), name='ck_rgsplit_vorsteuer_abziehbar'),
        ),
    ]
