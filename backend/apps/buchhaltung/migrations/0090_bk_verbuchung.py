"""
Phase 6c-1 (Betriebskostenabrechnung Mieter, Grundlagen der Verbuchung): Schema fuer BK-Nachzahlung (MietSollstellung typ 'bk_abrechnung'), BK-Gutschrift
(MietZahlung quelle 'bk_erstattung'), Fristausnahme und Differenzverfahren der Mieterabrechnung. Es wird NICHTS gebucht.

Operationen (Reihenfolge wichtig)
* MietSollstellung: Choice ``bk_abrechnung``; ``ck_miet_ss_nebenford_ohne_ust_lauf`` erlaubt USt auch bei ``bk_abrechnung``; neu ``ck_miet_ss_bk_form``
  (BK-Nachzahlung nie aus einem Lauf, ohne Monatswerte, Mahn-/Zahlungsbezug und Saldovortrag-Behandlung).
* MietZahlung: ``quelle`` auf 20 Zeichen ('bk_erstattung' hat 13), Choice ``bk_erstattung``, ``ck_miet_zahlung_bk_ohne_bank`` (Gutschrift ohne Bankbezug).
* MietBKAbrechnung: ``frist_ausnahme_von``/``frist_ausnahme_am`` mit Check (alles leer ODER Begruendung >= 10 Zeichen + Person + Zeitpunkt), Checks
  ``abrechnungsdatum`` (verbucht/versendet) und ``storniert_am`` (storniert).
* MietBKMieterabrechnung: ``vorher_verbucht_netto/_ust``, ``buchung_netto/_ust`` (Default 0). DATENSCHRITT (idempotent): bestehende berechnete Zeilen mit
  ``vorher_verbucht_brutto = 0`` (alle, 6b kennt keine Korrekturversion) bekommen ``buchung_netto = ergebnis_netto`` und ``buchung_ust = ergebnis_ust``;
  erst danach greifen die Checks (Brutto = netto + USt, Differenzverfahren, steuerfrei ohne USt, Sollstellung/Gutschrift nie beides, Richtung passt zum
  Betrag) und die Unique-Constraints auf Sollstellung/Gutschrift. FK-related_names ``bk_mieterabrechnungen`` bzw. ``bk_mieterabrechnungen_gs``.
* Letzte Operation: Rueckbau-Guard. Rueckwaerts (laeuft als ERSTES) bricht er mit RuntimeError ab, wenn BK-Buchungen existieren (MietSollstellung
  typ 'bk_abrechnung' oder MietZahlung quelle 'bk_erstattung'): sonst wuerde der Rueckbau Daten verletzen/abschneiden.

Prod nur mit separater Freigabe.
"""
import django.db.models.deletion
import django.db.models.expressions
import django.db.models.functions.text
import django.db.models.lookups
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models
from django.db.models import F


def befuelle_buchung_netto_ust(apps, schema_editor):
    """Datenschritt: Version 1 (vorher 0) bucht das ganze Ergebnis. Idempotent (setzt immer aus ``ergebnis_*``)."""
    Mieterabrechnung = apps.get_model('buchhaltung', 'MietBKMieterabrechnung')
    Mieterabrechnung.objects.filter(vorher_verbucht_brutto=0).update(buchung_netto=F('ergebnis_netto'), buchung_ust=F('ergebnis_ust'))


def noop(apps, schema_editor):
    pass


def pruefe_rueckbau_ohne_bk_buchungen(apps, schema_editor):
    """Rueckwaerts: nur ohne BK-Buchungen (laeuft VOR dem Zuruecksetzen von ``quelle`` (max_length) und den Checks)."""
    MietSollstellung = apps.get_model('buchhaltung', 'MietSollstellung')
    MietZahlung = apps.get_model('buchhaltung', 'MietZahlung')
    if MietSollstellung.objects.filter(typ='bk_abrechnung').exists() or MietZahlung.objects.filter(quelle='bk_erstattung').exists():
        raise RuntimeError(
            'Migration 0090 kann nicht zurückgenommen werden: Es gibt Buchungen aus einer Betriebskostenabrechnung '
            "(MietSollstellung typ 'bk_abrechnung' bzw. MietZahlung quelle 'bk_erstattung'). Rückbau nur ohne BK-Buchungen - "
            'bitte die BK-Abrechnungen stornieren und die Buchungen bereinigen.'
        )


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0089_bk_abrechnung'),
        ('dokumente', '0015_titel_fuer_bestandsmails'),
        ('konten', '0009_personenkonto_mieter'),
        ('objekte', '0028_objekt_bk_stammdaten'),
        ('personen', '0035_mietvertrag_bk_stammdaten'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # (1)-(4) MietSollstellung
        migrations.AlterField(
            model_name='mietsollstellung',
            name='typ',
            field=models.CharField(choices=[('miete', 'Miete'), ('mahngebuehr', 'Mahngebühr'), ('verzugszinsen', 'Verzugszinsen'), ('ruecklastschriftgebuehr', 'Rücklastschriftgebühr (Weiterbelastung)'), ('saldovortrag', 'Saldovortrag (Altbestand)'), ('bk_abrechnung', 'Betriebskostenabrechnung (Nachzahlung)')], default='miete', max_length=30),
        ),
        migrations.RemoveConstraint(
            model_name='mietsollstellung',
            name='ck_miet_ss_nebenford_ohne_ust_lauf',
        ),
        migrations.AddConstraint(
            model_name='mietsollstellung',
            constraint=models.CheckConstraint(condition=models.Q(('typ', 'miete'), models.Q(('lauf__isnull', True), models.Q(('summe_ust', 0), ('typ__in', ['saldovortrag', 'bk_abrechnung']), _connector='OR')), _connector='OR'), name='ck_miet_ss_nebenford_ohne_ust_lauf'),
        ),
        migrations.AddConstraint(
            model_name='mietsollstellung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('typ', 'bk_abrechnung'), _negated=True), models.Q(('lauf__isnull', True), ('kaltmiete_monat', 0), ('nk_monat', 0), ('mahnung__isnull', True), ('bezug_zahlung__isnull', True), ('vortrag_ust_behandlung', '')), _connector='OR'), name='ck_miet_ss_bk_form'),
        ),
        # (5)-(6) MietZahlung
        migrations.AlterField(
            model_name='mietzahlung',
            name='quelle',
            field=models.CharField(choices=[('manuell', 'Manuell erfasst'), ('ebanking', 'E-Banking (Kontoumsatz)'), ('lastschrift', 'Lastschrift'), ('kaution', 'Kaution (Verrechnung/Einbehalt, Konto 1650)'), ('bk_erstattung', 'Gutschrift aus BK-Abrechnung')], default='manuell', max_length=20),
        ),
        migrations.AddConstraint(
            model_name='mietzahlung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('quelle', 'bk_erstattung'), _negated=True), models.Q(('kontoumsatz__isnull', True), ('lastschrift_lauf__isnull', True), ('sepa_mandat__isnull', True), ('idempotenz_schluessel__isnull', True)), _connector='OR'), name='ck_miet_zahlung_bk_ohne_bank'),
        ),
        # (7) MietBKAbrechnung
        migrations.AddField(
            model_name='mietbkabrechnung',
            name='frist_ausnahme_am',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='mietbkabrechnung',
            name='frist_ausnahme_von',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddConstraint(
            model_name='mietbkabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('frist_ausnahme_begruendung', ''), ('frist_ausnahme_von__isnull', True), ('frist_ausnahme_am__isnull', True)), models.Q(django.db.models.lookups.GreaterThanOrEqual(django.db.models.functions.text.Length('frist_ausnahme_begruendung'), 10), ('frist_ausnahme_von__isnull', False), ('frist_ausnahme_am__isnull', False)), _connector='OR'), name='ck_miet_bk_abr_frist_ausnahme'),
        ),
        migrations.AddConstraint(
            model_name='mietbkabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status__in', ['verbucht', 'versendet']), _negated=True), ('abrechnungsdatum__isnull', False), _connector='OR'), name='ck_miet_bk_abr_abrechnungsdatum'),
        ),
        migrations.AddConstraint(
            model_name='mietbkabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status', 'storniert'), _negated=True), ('storniert_am__isnull', False), _connector='OR'), name='ck_miet_bk_abr_storniert_am'),
        ),
        # (8) MietBKMieterabrechnung: Felder, Datenschritt, danach Checks/Unique/related_names
        migrations.AddField(
            model_name='mietbkmieterabrechnung',
            name='vorher_verbucht_netto',
            field=models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=14),
        ),
        migrations.AddField(
            model_name='mietbkmieterabrechnung',
            name='vorher_verbucht_ust',
            field=models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=14),
        ),
        migrations.AddField(
            model_name='mietbkmieterabrechnung',
            name='buchung_netto',
            field=models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=14),
        ),
        migrations.AddField(
            model_name='mietbkmieterabrechnung',
            name='buchung_ust',
            field=models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=14),
        ),
        migrations.RunPython(befuelle_buchung_netto_ust, noop),
        migrations.AddConstraint(
            model_name='mietbkmieterabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(('vorher_verbucht_brutto', django.db.models.expressions.CombinedExpression(models.F('vorher_verbucht_netto'), '+', models.F('vorher_verbucht_ust')))), name='ck_miet_bk_mabr_vorher_brutto'),
        ),
        migrations.AddConstraint(
            model_name='mietbkmieterabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(('buchung_brutto', django.db.models.expressions.CombinedExpression(models.F('buchung_netto'), '+', models.F('buchung_ust')))), name='ck_miet_bk_mabr_buchung_brutto'),
        ),
        migrations.AddConstraint(
            model_name='mietbkmieterabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(('buchung_netto', django.db.models.expressions.CombinedExpression(models.F('ergebnis_netto'), '-', models.F('vorher_verbucht_netto'))), ('buchung_ust', django.db.models.expressions.CombinedExpression(models.F('ergebnis_ust'), '-', models.F('vorher_verbucht_ust')))), name='ck_miet_bk_mabr_buchung_differenz'),
        ),
        migrations.AddConstraint(
            model_name='mietbkmieterabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(('umsatzsteuer_option', True), models.Q(('vorher_verbucht_ust', 0), ('buchung_ust', 0)), _connector='OR'), name='ck_miet_bk_mabr_steuerfrei_vorher_ohne_ust'),
        ),
        migrations.AddConstraint(
            model_name='mietbkmieterabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(('sollstellung__isnull', True), ('gutschrift__isnull', True), _connector='OR'), name='ck_miet_bk_mabr_nicht_beides'),
        ),
        migrations.AddConstraint(
            model_name='mietbkmieterabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(('sollstellung__isnull', True), ('buchung_brutto__gt', 0), _connector='OR'), name='ck_miet_bk_mabr_ss_positiv'),
        ),
        migrations.AddConstraint(
            model_name='mietbkmieterabrechnung',
            constraint=models.CheckConstraint(condition=models.Q(('gutschrift__isnull', True), ('buchung_brutto__lt', 0), _connector='OR'), name='ck_miet_bk_mabr_gs_negativ'),
        ),
        migrations.AddConstraint(
            model_name='mietbkmieterabrechnung',
            constraint=models.UniqueConstraint(condition=models.Q(('sollstellung__isnull', False)), fields=('sollstellung',), name='uniq_miet_bk_mabr_sollstellung'),
        ),
        migrations.AddConstraint(
            model_name='mietbkmieterabrechnung',
            constraint=models.UniqueConstraint(condition=models.Q(('gutschrift__isnull', False)), fields=('gutschrift',), name='uniq_miet_bk_mabr_gutschrift'),
        ),
        migrations.AlterField(
            model_name='mietbkmieterabrechnung',
            name='sollstellung',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='bk_mieterabrechnungen', to='buchhaltung.mietsollstellung'),
        ),
        migrations.AlterField(
            model_name='mietbkmieterabrechnung',
            name='gutschrift',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='bk_mieterabrechnungen_gs', to='buchhaltung.mietzahlung'),
        ),
        # (9) Rueckbau-Guard (rueckwaerts als erstes)
        migrations.RunPython(noop, pruefe_rueckbau_ohne_bk_buchungen),
    ]
