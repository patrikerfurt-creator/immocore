"""Mietvertrag Stufe 1 (Mietbuchhaltung, Spec §4.1): neue Felder.

vertragsnummer wird hier bewusst nullable und OHNE unique angelegt; Bestandsdaten
werden in 0028 befuellt, die Verschaerfung (unique, NOT NULL) und die Constraints
folgen in 0029 (Daten- und Schemaaenderung getrennt wegen PG "pending trigger events").
"""
from decimal import Decimal

import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('personen', '0026_sepamandat_constraints'),
    ]

    operations = [
        migrations.AddField(
            model_name='mietvertrag',
            name='umsatzsteuer_option',
            field=models.BooleanField(
                default=False,
                help_text='False = steuerfrei (§ 4 Nr. 12 UStG), True = steuerpflichtig (§ 9 UStG).',
            ),
        ),
        migrations.AddField(
            model_name='mietvertrag',
            name='ust_satz',
            field=models.DecimalField(
                decimal_places=2, default=Decimal('19.00'),
                help_text='Greift nur bei umsatzsteuer_option=True.',
                max_digits=5,
                validators=[
                    django.core.validators.MinValueValidator(0),
                    django.core.validators.MaxValueValidator(100),
                ],
            ),
        ),
        migrations.AddField(
            model_name='mietvertrag',
            name='kaution',
            field=models.DecimalField(decimal_places=2, default=Decimal('0'), max_digits=10),
        ),
        migrations.AddField(
            model_name='mietvertrag',
            name='status',
            field=models.CharField(
                choices=[('aktiv', 'Aktiv'), ('gekuendigt', 'Gekündigt'), ('beendet', 'Beendet')],
                db_index=True, default='aktiv', max_length=12,
            ),
        ),
        migrations.AddField(
            model_name='mietvertrag',
            name='vertragsnummer',
            field=models.CharField(
                blank=True, null=True, max_length=30,
                help_text='Wird automatisch vergeben: MV-<objektnummer>-<lfd4>.',
            ),
        ),
    ]
