# Stufe 5b-1a: Buchung.eingangsrechnung (FK, PROTECT) + Check 'steuer_kz=vorsteuer => eingangsrechnung'.
# Keine Datenmigration: Altzeilen behalten eingangsrechnung=NULL. Rueckwaerts: FK und Constraint werden entfernt.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0078_seed_buchungsarten_ust_voranmeldung'),
        ('rechnungen', '0030_rechnung_vorsteuer'),
    ]

    operations = [
        migrations.AddField(
            model_name='buchung',
            name='eingangsrechnung',
            field=models.ForeignKey(blank=True, help_text='Gesetzt bei den Buchungen einer Eingangsrechnung mit Vorsteuerabzug (Stufe 5b).', null=True, on_delete=django.db.models.deletion.PROTECT, related_name='buchungen_vorsteuer', to='rechnungen.rechnung'),
        ),
        migrations.AlterField(
            model_name='buchung',
            name='steuer_kz',
            field=models.CharField(blank=True, default='', help_text="Steuerschlüssel: '' (keiner), 'ust_pflichtig', 'ust_frei_4_12', 'nicht_steuerbar' (Nebenforderungen Mieter: Mahngebühr, Verzugszinsen, Rücklastschriftgebühr; ust_satz leer), 'vorsteuer' (1576-Bein einer Eingangsrechnung, Stufe 5b; eingangsrechnung gesetzt).", max_length=20),
        ),
        migrations.AddConstraint(
            model_name='buchung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('steuer_kz', 'vorsteuer'), _negated=True), ('eingangsrechnung__isnull', False), _connector='OR'), name='ck_buchung_vorsteuer_mit_rechnung'),
        ),
    ]
