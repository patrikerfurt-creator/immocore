# Stufe 5c-4a: Jahresausgleich der Vorsteuer-Aufteilung (§ 15 Abs. 4 UStG) — Modelle VorsteuerAusgleich/VorsteuerAusgleichPosition,
# Buchung.vorsteuer_ausgleich (FK, PROTECT, null) und die Herkunfts-Constraints der Buchung.
#
# Reihenfolge: CreateModel x2 -> AddField (FKs, Buchung.vorsteuer_ausgleich) -> RemoveConstraint ck_buchung_vorsteuer_mit_rechnung ->
# AddConstraint x3 (ck_buchung_vorsteuer_herkunft / _herkunft_exklusiv / ck_buchung_ausgleich_ist_vorsteuer) -> Constraints der neuen Modelle.
# Der alte Check wird ERST nach dem Anlegen des FK entfernt und die neuen Checks erst danach gesetzt; Altzeilen
# (eingangsrechnung gesetzt oder steuer_kz != 'vorsteuer', vorsteuer_ausgleich NULL) erfuellen alle neuen Bedingungen —
# keine Datenmigration. NULL-Semantik: Buchung.steuer_kz ist NOT NULL (default ''), alle Teilausdruecke sind zweiwertig.
#
# ACHTUNG Rueckwaerts-Migration: Sie stellt ``ck_buchung_vorsteuer_mit_rechnung`` wieder her und scheitert, sobald Ausgleichsbuchungen
# (steuer_kz='vorsteuer' ohne eingangsrechnung, vorsteuer_ausgleich gesetzt) existieren; ebenso kann dann die Tabelle nicht mehr
# entfernt werden (PROTECT). Nach der ersten Verbuchung eines Jahresausgleichs ist der Rueckweg verbaut. Auf leerer Datenbank ist er
# unkritisch. Abhaengigkeiten: rechnungen 0031 (bereits angewandt) -> buchhaltung 0080 -> 0081, kein Zyklus (rechnungen 0031 haengt
# nur von buchhaltung 0080 ab).

import django.db.models.deletion
import django.db.models.expressions
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0080_vorsteuer_schluessel'),
        ('konten', '0009_personenkonto_mieter'),
        ('objekte', '0026_objekt_vermieter_unternehmer'),
        ('rechnungen', '0031_rechnung_vorsteuer_anteilig'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='VorsteuerAusgleich',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('jahr', models.SmallIntegerField(help_text='Ausgleichsjahr (Kalenderjahr = Wirtschaftsjahr); Buchungsdatum der Beine ist der 31.12.')),
                ('quote_endgueltig', models.DecimalField(decimal_places=2, help_text='Snapshot der endgueltigen Quote (Prozent, 0,00-100,00).', max_digits=5)),
                ('status', models.CharField(choices=[('verbucht', 'Verbucht'), ('storniert', 'Storniert')], default='verbucht', max_length=10)),
                ('vorschau_hash', models.CharField(help_text='Hash der Vorschau, auf deren Grundlage verbucht wurde.', max_length=64)),
                ('summe_vst_gebucht', models.DecimalField(decimal_places=2, help_text='Σ gebuchte Vorsteuer der Bewegungen (mit Vorzeichen).', max_digits=12)),
                ('summe_vst_soll', models.DecimalField(decimal_places=2, help_text='Σ Vorsteuer nach der endgueltigen Quote (mit Vorzeichen).', max_digits=12)),
                ('summe_differenz', models.DecimalField(decimal_places=2, help_text='Soll minus gebucht = Σ der Berichtigung auf 1576.', max_digits=12)),
                ('anzahl_rechnungen', models.PositiveIntegerField(default=0)),
                ('ergebnis', models.JSONField(blank=True, default=dict, help_text='Snapshot der Vorschau (``AusgleichVorschau.als_dict()``).')),
                ('belegnr', models.CharField(blank=True, help_text='Belegnummern-Praefix VSTA-{Jahr}-{Objektnummer}; die Buchungen tragen zusaetzlich -{lfd:02d} (Stufe 5c-4b).', max_length=50)),
                ('erstellt_am', models.DateTimeField(auto_now_add=True)),
                ('storniert_am', models.DateTimeField(blank=True, null=True)),
                ('storno_grund', models.TextField(blank=True)),
            ],
            options={
                'verbose_name': 'Vorsteuer-Jahresausgleich',
                'verbose_name_plural': 'Vorsteuer-Jahresausgleiche',
                'ordering': ['-jahr', '-erstellt_am'],
            },
        ),
        migrations.CreateModel(
            name='VorsteuerAusgleichPosition',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('position_index', models.PositiveSmallIntegerField(help_text='Index der Position in ``positionen_der_rechnung`` (0-basiert).')),
                ('bewegung', models.CharField(choices=[('freigabe', 'Freigabe (Phase 1)'), ('skonto', 'Skonto (Phase 2)')], max_length=10)),
                ('quote_jahr', models.SmallIntegerField(help_text='Jahr des Quote-Snapshots der Rechnung (Jahr der Freigabe).')),
                ('ust_satz', models.DecimalField(decimal_places=2, max_digits=5)),
                ('basis_ust', models.DecimalField(decimal_places=2, max_digits=12)),
                ('quote_snapshot', models.DecimalField(decimal_places=2, max_digits=5)),
                ('quote_endgueltig', models.DecimalField(decimal_places=2, max_digits=5)),
                ('vst_gebucht', models.DecimalField(decimal_places=2, max_digits=12)),
                ('vst_soll', models.DecimalField(decimal_places=2, max_digits=12)),
                ('differenz', models.DecimalField(decimal_places=2, max_digits=12)),
            ],
            options={
                'verbose_name': 'Vorsteuer-Ausgleich-Position',
                'verbose_name_plural': 'Vorsteuer-Ausgleich-Positionen',
                'ordering': ['ausgleich_id', 'rechnung_id', 'position_index', 'bewegung'],
            },
        ),
        migrations.AddField(
            model_name='vorsteuerausgleich',
            name='ersetzt',
            field=models.ForeignKey(blank=True, help_text='Bei Neuverbuchung nach einem Storno: der stornierte Ausgleich, den dieser ersetzt.', null=True, on_delete=django.db.models.deletion.PROTECT, related_name='ersetzt_durch', to='buchhaltung.vorsteuerausgleich'),
        ),
        migrations.AddField(
            model_name='vorsteuerausgleich',
            name='erstellt_von',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='vorsteuerausgleich',
            name='objekt',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='vorsteuer_ausgleiche', to='objekte.objekt'),
        ),
        migrations.AddField(
            model_name='vorsteuerausgleich',
            name='schluessel_endgueltig',
            field=models.ForeignKey(help_text='Der aktive endgueltige Vorsteuer-Schluessel des Jahres, dessen Quote ausgeglichen wurde.', on_delete=django.db.models.deletion.PROTECT, related_name='ausgleiche', to='buchhaltung.vorsteuerschluessel'),
        ),
        migrations.AddField(
            model_name='vorsteuerausgleich',
            name='storniert_von',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='buchung',
            name='vorsteuer_ausgleich',
            field=models.ForeignKey(blank=True, help_text='Gesetzt bei den Berichtigungsbuchungen eines Vorsteuer-Jahresausgleichs (Stufe 5c-4, inkl. Storno).', null=True, on_delete=django.db.models.deletion.PROTECT, related_name='buchungen', to='buchhaltung.vorsteuerausgleich'),
        ),
        migrations.RemoveConstraint(
            model_name='buchung',
            name='ck_buchung_vorsteuer_mit_rechnung',
        ),
        migrations.AddConstraint(
            model_name='buchung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('steuer_kz', 'vorsteuer'), _negated=True), ('eingangsrechnung__isnull', False), ('vorsteuer_ausgleich__isnull', False), _connector='OR'), name='ck_buchung_vorsteuer_herkunft'),
        ),
        migrations.AddConstraint(
            model_name='buchung',
            constraint=models.CheckConstraint(condition=models.Q(('eingangsrechnung__isnull', True), ('vorsteuer_ausgleich__isnull', True), _connector='OR'), name='ck_buchung_vorsteuer_herkunft_exklusiv'),
        ),
        migrations.AddConstraint(
            model_name='buchung',
            constraint=models.CheckConstraint(condition=models.Q(('vorsteuer_ausgleich__isnull', True), models.Q(('steuer_kz', 'vorsteuer'), ('ust_satz__isnull', False)), _connector='OR'), name='ck_buchung_ausgleich_ist_vorsteuer'),
        ),
        migrations.AddField(
            model_name='vorsteuerausgleichposition',
            name='aufwandskonto',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='konten.konto'),
        ),
        migrations.AddField(
            model_name='vorsteuerausgleichposition',
            name='ausgleich',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='positionen', to='buchhaltung.vorsteuerausgleich'),
        ),
        migrations.AddField(
            model_name='vorsteuerausgleichposition',
            name='rechnung',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='vorsteuer_ausgleich_positionen', to='rechnungen.rechnung'),
        ),
        migrations.AddField(
            model_name='vorsteuerausgleichposition',
            name='split',
            field=models.ForeignKey(blank=True, help_text='Die Split-Position; leer bei einer Rechnung ohne Splits.', null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='rechnungen.rechnungsplitposition'),
        ),
        migrations.AddIndex(
            model_name='vorsteuerausgleich',
            index=models.Index(fields=['objekt', 'jahr', 'status'], name='idx_vst_ausgleich_obj_jahr_st'),
        ),
        migrations.AddConstraint(
            model_name='vorsteuerausgleich',
            constraint=models.UniqueConstraint(condition=models.Q(('status', 'verbucht')), fields=('objekt', 'jahr'), name='uq_vst_ausgleich_aktiv'),
        ),
        migrations.AddConstraint(
            model_name='vorsteuerausgleich',
            constraint=models.CheckConstraint(condition=models.Q(('jahr__gte', 2000), ('jahr__lte', 2100)), name='ck_vst_ausgleich_jahr'),
        ),
        migrations.AddConstraint(
            model_name='vorsteuerausgleich',
            constraint=models.CheckConstraint(condition=models.Q(('quote_endgueltig__gte', 0), ('quote_endgueltig__lte', 100)), name='ck_vst_ausgleich_quote'),
        ),
        migrations.AddConstraint(
            model_name='vorsteuerausgleich',
            constraint=models.CheckConstraint(condition=models.Q(('summe_differenz', django.db.models.expressions.CombinedExpression(models.F('summe_vst_soll'), '-', models.F('summe_vst_gebucht')))), name='ck_vst_ausgleich_summe_differenz'),
        ),
        migrations.AddConstraint(
            model_name='vorsteuerausgleich',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status', 'verbucht'), ('storniert_am__isnull', True)), models.Q(('status', 'storniert'), ('storniert_am__isnull', False), models.Q(('storno_grund', ''), _negated=True)), _connector='OR'), name='ck_vst_ausgleich_storno'),
        ),
        migrations.AddConstraint(
            model_name='vorsteuerausgleichposition',
            constraint=models.UniqueConstraint(fields=('ausgleich', 'rechnung', 'position_index', 'bewegung'), name='uq_vst_ausgl_pos_bewegung'),
        ),
        migrations.AddConstraint(
            model_name='vorsteuerausgleichposition',
            constraint=models.CheckConstraint(condition=models.Q(('differenz', django.db.models.expressions.CombinedExpression(models.F('vst_soll'), '-', models.F('vst_gebucht')))), name='ck_vst_ausgl_pos_differenz'),
        ),
        migrations.AddConstraint(
            model_name='vorsteuerausgleichposition',
            constraint=models.CheckConstraint(condition=models.Q(('bewegung__in', ['freigabe', 'skonto'])), name='ck_vst_ausgl_pos_bewegung'),
        ),
        migrations.AddConstraint(
            model_name='vorsteuerausgleichposition',
            constraint=models.CheckConstraint(condition=models.Q(('quote_snapshot__gte', 0), ('quote_snapshot__lte', 100), ('quote_endgueltig__gte', 0), ('quote_endgueltig__lte', 100)), name='ck_vst_ausgl_pos_quote'),
        ),
        migrations.AddConstraint(
            model_name='vorsteuerausgleichposition',
            constraint=models.CheckConstraint(condition=models.Q(('basis_ust__gte', 0)), name='ck_vst_ausgl_pos_basis'),
        ),
    ]
