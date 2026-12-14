# Stufe 5b-1a: Vorsteuer auf Kreditorrechnungen ZH/SEV (Felder + Check-Constraints, additiv).
# Keine Datenmigration: Altzeilen erhalten vorsteuer_kz='' / vorsteuer_betrag=0 / ust_betrag=NULL und verletzen keinen
# Constraint. Bewusst KEINE Abhaengigkeit zu buchhaltung (buchhaltung 0079 haengt von dieser Migration ab).

import django.db.models.expressions
from decimal import Decimal
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('rechnungen', '0029_kreditor_standard_register'),
    ]

    operations = [
        migrations.AddField(
            model_name='rechnung',
            name='ust_betrag',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Auf der Rechnung ausgewiesene Umsatzsteuer (§ 14 Abs. 4 Nr. 8 UStG); brutto = netto + USt.', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='rechnung',
            name='vorsteuer_betrag',
            field=models.DecimalField(decimal_places=2, default=Decimal('0'), help_text="Abziehbarer Vorsteuerbetrag (Snapshot): 0 bei ''/'nicht', = ust_betrag bei 'voll'.", max_digits=12),
        ),
        migrations.AddField(
            model_name='rechnung',
            name='vorsteuer_kz',
            field=models.CharField(blank=True, choices=[('', 'Nicht festgelegt (Altbestand / Objekt ohne Umsatzsteuer)'), ('voll', 'Vorsteuer voll abziehbar'), ('nicht', 'Kein Vorsteuerabzug')], default='', help_text="'' = Altbestand/ohne Vorsteuerlogik, 'voll' = Vorsteuer wird bei der Freigabe gebucht, 'nicht' = kein Abzug. Nach der Freigabe unveraenderlich (Snapshot).", max_length=10),
        ),
        migrations.AddField(
            model_name='rechnungsplitposition',
            name='ust_betrag',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='In der Position (betrag, brutto) enthaltene Umsatzsteuer; 0 <= ust_betrag <= betrag.', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='rechnungsplitposition',
            name='ust_satz',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Umsatzsteuersatz der Position in Prozent.', max_digits=5, null=True),
        ),
        migrations.AlterField(
            model_name='rechnungsplitposition',
            name='betrag',
            field=models.DecimalField(decimal_places=2, help_text='Bruttobetrag der Position (inkl. Umsatzsteuer); die Summe aller Positionen = betrag_brutto.', max_digits=12),
        ),
        migrations.AddConstraint(
            model_name='rechnung',
            constraint=models.CheckConstraint(condition=models.Q(('vorsteuer_kz__in', ['', 'voll', 'nicht'])), name='ck_rg_vorsteuer_kz_gueltig'),
        ),
        migrations.AddConstraint(
            model_name='rechnung',
            constraint=models.CheckConstraint(condition=models.Q(('ust_betrag__isnull', True), ('ust_betrag__gte', 0), _connector='OR'), name='ck_rg_ust_nicht_negativ'),
        ),
        migrations.AddConstraint(
            model_name='rechnung',
            constraint=models.CheckConstraint(condition=models.Q(('ust_betrag__isnull', True), ('betrag_brutto', django.db.models.expressions.CombinedExpression(models.F('betrag_netto'), '+', models.F('ust_betrag'))), _connector='OR'), name='ck_rg_brutto_gleich_netto_plus_ust'),
        ),
        migrations.AddConstraint(
            model_name='rechnung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('vorsteuer_kz__in', ['', 'nicht']), ('vorsteuer_betrag', 0)), models.Q(('vorsteuer_kz', 'voll'), ('ust_betrag__isnull', False), ('vorsteuer_betrag', models.F('ust_betrag'))), _connector='OR'), name='ck_rg_vorsteuer_betrag'),
        ),
        migrations.AddConstraint(
            model_name='rechnungsplitposition',
            constraint=models.CheckConstraint(condition=models.Q(('ust_betrag__isnull', True), models.Q(('ust_betrag__gte', 0), ('ust_betrag__lte', models.F('betrag'))), _connector='OR'), name='ck_rgsplit_ust_bereich'),
        ),
    ]
