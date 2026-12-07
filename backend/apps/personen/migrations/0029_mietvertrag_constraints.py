"""Mietvertrag Stufe 1: vertragsnummer unique/NOT NULL + Constraints (Spec §4.1).

Bewusst getrennt vom Backfill (0028), damit Datenaenderung und ALTER TABLE nicht
in derselben Transaktion stehen (PG "pending trigger events").
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('personen', '0028_mietvertrag_backfill'),
    ]

    operations = [
        migrations.AlterField(
            model_name='mietvertrag',
            name='vertragsnummer',
            field=models.CharField(
                blank=True, max_length=30, unique=True,
                help_text='Wird automatisch vergeben: MV-<objektnummer>-<lfd4>.',
            ),
        ),
        migrations.AddConstraint(
            model_name='mietvertrag',
            constraint=models.CheckConstraint(
                condition=models.Q(('ust_satz__gte', 0), ('ust_satz__lte', 100)),
                name='ck_mietvertrag_ust_satz_bereich',
            ),
        ),
        migrations.AddConstraint(
            model_name='mietvertrag',
            constraint=models.CheckConstraint(
                condition=models.Q(('ende__isnull', True), ('ende__gte', models.F('beginn')), _connector='OR'),
                name='ck_mietvertrag_ende_nach_beginn',
            ),
        ),
        migrations.AddConstraint(
            model_name='mietvertrag',
            constraint=models.CheckConstraint(
                condition=models.Q(('status', 'aktiv'), ('ende__isnull', False), _connector='OR'),
                name='ck_mietvertrag_status_ende',
            ),
        ),
        migrations.AddConstraint(
            model_name='mietvertrag',
            constraint=models.UniqueConstraint(
                condition=models.Q(('ende__isnull', True)),
                fields=('einheit',),
                name='uniq_aktiver_mietvertrag_je_einheit',
            ),
        ),
    ]
