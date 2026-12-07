"""Personenkonto fuer Mieter oeffnen (Mietbuchhaltung Stufe 1, Spec §4.2).

Reihenfolge: vertrag nullable -> mietvertrag -> debitor_typ -> Constraint ->
(zuletzt) Rueckweg-Guard. Der Rueckweg laeuft in umgekehrter Reihenfolge, der
Guard greift also VOR dem Entfernen von Constraint/Feldern bzw. vor SET NOT NULL
auf vertrag und bricht ab, solange Mieterkonten existieren.
"""
import django.db.models.deletion
from django.db import migrations, models


def noop_forward(apps, schema_editor):
    pass


def rueckweg_guard(apps, schema_editor):
    Personenkonto = apps.get_model('konten', 'Personenkonto')
    n = Personenkonto.objects.using(schema_editor.connection.alias).filter(debitor_typ='mieter').count()
    if n:
        raise RuntimeError(
            f'Rueckweg konten 0009 abgebrochen: {n} Personenkonto/Personenkonten mit '
            "debitor_typ='mieter' vorhanden. Der Rueckweg wuerde Mieterkonten "
            '(ohne Eigentumsverhaeltnis) verwaisen lassen. Bitte die Mieterkonten '
            'zuvor fachlich bereinigen.'
        )


class Migration(migrations.Migration):

    dependencies = [
        ('konten', '0008_konto_umlagefaehig'),
        ('personen', '0029_mietvertrag_constraints'),
    ]

    operations = [
        migrations.AlterField(
            model_name='personenkonto',
            name='vertrag',
            field=models.OneToOneField(
                blank=True, null=True, on_delete=django.db.models.deletion.CASCADE,
                related_name='personenkonto', to='personen.eigentumsverhaeltnis',
            ),
        ),
        migrations.AddField(
            model_name='personenkonto',
            name='mietvertrag',
            field=models.OneToOneField(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name='personenkonto', to='personen.mietvertrag',
            ),
        ),
        migrations.AddField(
            model_name='personenkonto',
            name='debitor_typ',
            field=models.CharField(
                choices=[('eigentuemer', 'Eigentümer'), ('mieter', 'Mieter')],
                db_index=True, default='eigentuemer', max_length=12,
            ),
        ),
        migrations.AddConstraint(
            model_name='personenkonto',
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(('debitor_typ', 'eigentuemer'), ('mietvertrag__isnull', True), ('vertrag__isnull', False)),
                    models.Q(('debitor_typ', 'mieter'), ('mietvertrag__isnull', False), ('vertrag__isnull', True)),
                    _connector='OR',
                ),
                name='ck_personenkonto_debitor_anker',
            ),
        ),
        migrations.RunPython(noop_forward, rueckweg_guard),
    ]
