"""
Stufe GA-1 (Guthaben-Auszahlung an Mieter ZH/SEV): Schema. Es wird NICHTS gebucht.

* Modelle ``MietGuthabenAuszahlung`` (Kopf, Beleg = Kontoumsatz ODER Begruendung) und ``MietGuthabenAuszahlungTeil`` (Anteil je Quellzahlung).
* ``MietZahlung.betrag_ausgezahlt`` (Cache, Default 0; Bestandsdaten bleiben unveraendert 0).
* ``ck_miet_zahlung_zugeordnet_grenzen`` wird durch ``ck_miet_zahlung_zuo_ausz_grenzen`` ersetzt (zugeordnet + ausgezahlt <= betrag) und
  ``ck_miet_zahlung_kaution_nie_ausgezahlt`` ergaenzt. Bestandsdaten erfuellen beide (ausgezahlt = 0).
* Letzte Operation: Rueckbau-Guard. Rueckwaerts (laeuft als ERSTES) bricht er mit RuntimeError ab, wenn eine Auszahlung existiert
  (die Tabellen wuerden sonst samt Buchungsbezug verloren gehen).

Prod/Test nur mit separater Freigabe des Nutzers.
"""

import django.db.models.deletion
import django.db.models.expressions
import django.db.models.functions.text
import django.db.models.lookups
import uuid
from django.conf import settings
from django.db import migrations, models


def noop(apps, schema_editor):
    pass


def pruefe_rueckbau_ohne_auszahlungen(apps, schema_editor):
    """Rueckwaerts: nur ohne Guthaben-Auszahlungen (auch stornierte) und ohne ausgezahlte Beitraege an Zahlungen."""
    Auszahlung = apps.get_model('buchhaltung', 'MietGuthabenAuszahlung')
    MietZahlung = apps.get_model('buchhaltung', 'MietZahlung')
    if Auszahlung.objects.exists() or MietZahlung.objects.filter(betrag_ausgezahlt__gt=0).exists():
        raise RuntimeError(
            'Migration 0092 kann nicht zurückgenommen werden: Es gibt Guthaben-Auszahlungen an Mieter. '
            'Rückbau nur ohne Auszahlungen - sie sind GoBD-relevante Belege (Buchung, Teile, Storno) und dürfen nicht verloren gehen.'
        )


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0091_bk_buchungsarten'),
        ('konten', '0009_personenkonto_mieter'),
        ('objekte', '0028_objekt_bk_stammdaten'),
        ('personen', '0035_mietvertrag_bk_stammdaten'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='MietGuthabenAuszahlung',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('betrag', models.DecimalField(decimal_places=2, max_digits=12)),
                ('datum', models.DateField()),
                ('ohne_kontoumsatz_grund', models.TextField(blank=True, help_text='Pflicht (>= 10 Zeichen) ohne Kontoumsatz.')),
                ('empfaenger_iban', models.CharField(blank=True, max_length=34)),
                ('empfaenger_name', models.CharField(blank=True, max_length=140)),
                ('verwendungszweck', models.CharField(blank=True, max_length=140)),
                ('abweichender_empfaenger_begruendung', models.TextField(blank=True, help_text='Pflicht (>= 10 Zeichen), wenn die IBAN des Kontoumsatzes nicht zum Mieter gehoert.')),
                ('trotz_offener_posten', models.BooleanField(default=False, help_text='Bestaetigung: ausgezahlt trotz faelliger offener Posten.')),
                ('status', models.CharField(choices=[('aktiv', 'Aktiv'), ('storniert', 'Storniert')], default='aktiv', max_length=10)),
                ('storniert_am', models.DateTimeField(blank=True, null=True)),
                ('storno_grund', models.TextField(blank=True)),
                ('idempotenz_schluessel', models.UUIDField(blank=True, null=True, unique=True)),
                ('erstellt_am', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'verbose_name': 'Guthaben-Auszahlung (Mieter)',
                'verbose_name_plural': 'Guthaben-Auszahlungen (Mieter)',
                'ordering': ['-datum', '-erstellt_am'],
            },
        ),
        migrations.CreateModel(
            name='MietGuthabenAuszahlungTeil',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('betrag', models.DecimalField(decimal_places=2, max_digits=12)),
            ],
            options={
                'verbose_name': 'Guthaben-Auszahlung Teil',
                'verbose_name_plural': 'Guthaben-Auszahlung Teile',
                'ordering': ['auszahlung_id', 'id'],
            },
        ),
        migrations.RemoveConstraint(
            model_name='mietzahlung',
            name='ck_miet_zahlung_zugeordnet_grenzen',
        ),
        migrations.AddField(
            model_name='mietzahlung',
            name='betrag_ausgezahlt',
            field=models.DecimalField(decimal_places=2, default=0, help_text='Cache: Summe der Teile aktiver Guthaben-Auszahlungen an den Mieter (Stufe GA). Guthaben = betrag - zugeordnet - ausgezahlt.', max_digits=12),
        ),
        migrations.AddConstraint(
            model_name='mietzahlung',
            constraint=models.CheckConstraint(condition=models.Q(('betrag_zugeordnet__gte', 0), ('betrag_ausgezahlt__gte', 0), ('betrag_zugeordnet__lte', django.db.models.expressions.CombinedExpression(models.F('betrag'), '-', models.F('betrag_ausgezahlt')))), name='ck_miet_zahlung_zuo_ausz_grenzen'),
        ),
        migrations.AddConstraint(
            model_name='mietzahlung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('quelle', 'kaution'), _negated=True), ('betrag_ausgezahlt', 0), _connector='OR'), name='ck_miet_zahlung_kaution_nie_ausgezahlt'),
        ),
        migrations.AddField(
            model_name='mietguthabenauszahlung',
            name='buchung',
            field=models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='buchhaltung.buchung'),
        ),
        migrations.AddField(
            model_name='mietguthabenauszahlung',
            name='erstellt_von',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='mietguthabenauszahlung',
            name='kontoumsatz',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='miet_guthaben_auszahlungen', to='buchhaltung.kontoumsatz'),
        ),
        migrations.AddField(
            model_name='mietguthabenauszahlung',
            name='mietvertrag',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='miet_guthaben_auszahlungen', to='personen.mietvertrag'),
        ),
        migrations.AddField(
            model_name='mietguthabenauszahlung',
            name='objekt',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='miet_guthaben_auszahlungen', to='objekte.objekt'),
        ),
        migrations.AddField(
            model_name='mietguthabenauszahlung',
            name='personenkonto',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='miet_guthaben_auszahlungen', to='konten.personenkonto'),
        ),
        migrations.AddField(
            model_name='mietguthabenauszahlung',
            name='ruecklauf_kontoumsatz',
            field=models.OneToOneField(blank=True, help_text='Eingang, mit dem eine zurueckgelaufene Ueberweisung beim Storno gegengebucht wurde.', null=True, on_delete=django.db.models.deletion.PROTECT, related_name='miet_guthaben_ruecklauf', to='buchhaltung.kontoumsatz'),
        ),
        migrations.AddField(
            model_name='mietguthabenauszahlung',
            name='storniert_von',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='mietguthabenauszahlung',
            name='storno_buchung',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='buchhaltung.buchung'),
        ),
        migrations.AddField(
            model_name='mietguthabenauszahlungteil',
            name='auszahlung',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='teile', to='buchhaltung.mietguthabenauszahlung'),
        ),
        migrations.AddField(
            model_name='mietguthabenauszahlungteil',
            name='zahlung',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='auszahlungsteile', to='buchhaltung.mietzahlung'),
        ),
        migrations.AddIndex(
            model_name='mietguthabenauszahlung',
            index=models.Index(fields=['personenkonto', 'datum'], name='idx_miet_gh_ausz_pk_datum'),
        ),
        migrations.AddConstraint(
            model_name='mietguthabenauszahlung',
            constraint=models.CheckConstraint(condition=models.Q(('betrag__gt', 0)), name='ck_miet_gh_ausz_betrag_positiv'),
        ),
        migrations.AddConstraint(
            model_name='mietguthabenauszahlung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('kontoumsatz__isnull', False), django.db.models.lookups.LessThan(django.db.models.functions.text.Length('ohne_kontoumsatz_grund'), 10)), models.Q(('kontoumsatz__isnull', True), django.db.models.lookups.GreaterThanOrEqual(django.db.models.functions.text.Length('ohne_kontoumsatz_grund'), 10)), _connector='OR'), name='ck_miet_gh_ausz_beleg'),
        ),
        migrations.AddConstraint(
            model_name='mietguthabenauszahlung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status', 'aktiv'), ('storniert_am__isnull', True), ('storno_buchung__isnull', True)), models.Q(('status', 'storniert'), ('storniert_am__isnull', False), ('storno_buchung__isnull', False)), _connector='OR'), name='ck_miet_gh_ausz_storno_status'),
        ),
        migrations.AddConstraint(
            model_name='mietguthabenauszahlung',
            constraint=models.CheckConstraint(condition=models.Q(('ruecklauf_kontoumsatz__isnull', True), ('status', 'storniert'), _connector='OR'), name='ck_miet_gh_ausz_ruecklauf_storno'),
        ),
        migrations.AddConstraint(
            model_name='mietguthabenauszahlung',
            constraint=models.UniqueConstraint(condition=models.Q(('kontoumsatz__isnull', False), ('status', 'aktiv')), fields=('kontoumsatz',), name='uniq_miet_gh_ausz_ku_aktiv'),
        ),
        migrations.AddConstraint(
            model_name='mietguthabenauszahlungteil',
            constraint=models.CheckConstraint(condition=models.Q(('betrag__gt', 0)), name='ck_miet_gh_ausz_teil_positiv'),
        ),
        migrations.AddConstraint(
            model_name='mietguthabenauszahlungteil',
            constraint=models.UniqueConstraint(fields=('auszahlung', 'zahlung'), name='uniq_miet_gh_ausz_teil'),
        ),
        # Rueckbau-Guard (rueckwaerts als erstes)
        migrations.RunPython(noop, pruefe_rueckbau_ohne_auszahlungen),
    ]
