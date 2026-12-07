"""Objekt.versteuerung (Soll-/Ist-Versteuerung) + Wertebereich-Constraint.

Stufe 1 Mietbuchhaltung, Spec §4.0.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('objekte', '0023_objekt_mailversand_aktiv'),
    ]

    operations = [
        migrations.AddField(
            model_name='objekt',
            name='versteuerung',
            field=models.CharField(
                choices=[('ist', 'Ist-Versteuerung (§ 20 UStG)'), ('soll', 'Soll-Versteuerung')],
                default='ist',
                help_text='Nur wirksam bei ZH/SEV mit umsatzsteuer_pflichtig=True.',
                max_length=4,
            ),
        ),
        migrations.AddConstraint(
            model_name='objekt',
            constraint=models.CheckConstraint(
                condition=models.Q(('versteuerung__in', ['ist', 'soll'])),
                name='ck_objekt_versteuerung_gueltig',
            ),
        ),
    ]
