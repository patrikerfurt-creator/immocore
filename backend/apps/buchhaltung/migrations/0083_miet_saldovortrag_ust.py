"""
Stufe 4f-5a: Saldovortrag Mieter fuer steuerpflichtige Vertraege (USt-Option) — nur lockernd/additiv.

* ``MietSollstellung.vortrag_ust_bestaetigt_am`` (Nachweis der Pflichtbestaetigung, nur steuerpflichtiger Vortrag).
* ``MietSollstellung.vortrag_ust_behandlung`` ('' | 'bei_zahlung' | 'bereits_versteuert'), Default '' (alle
  Bestandszeilen, auch die steuerfreien Vortraege aus 4f-4a, bleiben gueltig).
* ``ck_miet_ss_saldovortrag_steuerfrei`` entfaellt, ersetzt durch ``ck_miet_ss_saldovortrag_ust`` (steuerfrei ODER
  Option + Ist/bei_zahlung ODER Option + Soll/bereits_versteuert; andere Typen ohne Behandlung).
* ``ck_miet_ss_nebenford_ohne_ust_lauf`` wird gelockert: ein Saldovortrag darf (ohne Lauf) Umsatzsteuer tragen.

Keine Datenmigration, kein Loeschen von Feldern. Reverse: Constraints zurueck, Feld entfernt; nur moeglich, solange
kein steuerpflichtiger Saldovortrag existiert (sonst verletzt die alte Bedingung den Bestand).
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0082_seed_buchungsart_vorsteuerberichtigung'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='mietsollstellung',
            name='ck_miet_ss_saldovortrag_steuerfrei',
        ),
        migrations.RemoveConstraint(
            model_name='mietsollstellung',
            name='ck_miet_ss_nebenford_ohne_ust_lauf',
        ),
        migrations.AddField(
            model_name='mietsollstellung',
            name='vortrag_ust_behandlung',
            field=models.CharField(blank=True, choices=[('', 'Kein steuerpflichtiger Saldovortrag'), ('bei_zahlung', 'USt entsteht erst bei Zahlung (Ist-Objekt)'), ('bereits_versteuert', 'USt bereits im Altsystem angemeldet (Soll-Objekt)')], default='', help_text='Nur Saldovortrag mit USt-Option: bei_zahlung (Ist) bzw. bereits_versteuert (Soll).', max_length=20),
        ),
        migrations.AddField(
            model_name='mietsollstellung',
            name='vortrag_ust_bestaetigt_am',
            field=models.DateTimeField(blank=True, help_text='Nur steuerpflichtiger Saldovortrag: Zeitpunkt der Pflichtbestätigung (= Anlage).', null=True),
        ),
        migrations.AddConstraint(
            model_name='mietsollstellung',
            constraint=models.CheckConstraint(condition=models.Q(('typ', 'miete'), models.Q(('lauf__isnull', True), models.Q(('summe_ust', 0), ('typ', 'saldovortrag'), _connector='OR')), _connector='OR'), name='ck_miet_ss_nebenford_ohne_ust_lauf'),
        ),
        migrations.AddConstraint(
            model_name='mietsollstellung',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(models.Q(('typ', 'saldovortrag'), _negated=True), ('vortrag_ust_behandlung', '')), models.Q(('lauf__isnull', True), ('typ', 'saldovortrag'), models.Q(models.Q(('summe_ust', 0), ('umsatzsteuer_option', False), ('vortrag_ust_behandlung', '')), models.Q(('buchungsmethode', 'ist'), ('umsatzsteuer_option', True), ('vortrag_ust_behandlung', 'bei_zahlung')), models.Q(('buchungsmethode', 'soll'), ('umsatzsteuer_option', True), ('vortrag_ust_behandlung', 'bereits_versteuert')), _connector='OR')), _connector='OR'), name='ck_miet_ss_saldovortrag_ust'),
        ),
    ]
