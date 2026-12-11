# Stufe 4f-3a: MietZahlung.sepa_mandat (FK, null) + konservative Rueckbefuellung aus lauf.positionen.

import django.db.models.deletion
from django.db import migrations, models


def _referenz_der_zahlung(zahlung):
    """Eindeutige Mandatsreferenz der Position dieser Zahlung im Lauf-JSON oder ``None`` (fehlend/mehrdeutig)."""
    positionen = zahlung.lastschrift_lauf.positionen
    if not isinstance(positionen, list):
        return None
    zid, mvid = str(zahlung.pk), str(zahlung.mietvertrag_id)
    treffer = [p for p in positionen if isinstance(p, dict) and p.get('zahlung_id') == zid]
    if not treffer:
        treffer = [p for p in positionen if isinstance(p, dict) and p.get('mietvertrag_id') == mvid]
    referenzen = {(p.get('mandatsreferenz') or '').strip() for p in treffer}
    referenzen.discard('')
    if len(referenzen) != 1:
        return None
    return referenzen.pop()


def befuelle_sepa_mandat(apps, schema_editor):
    """Setzt ``sepa_mandat`` fuer Lastschrift-Zahlungen, deren Mandat eindeutig auffindbar ist.

    Idempotent (fasst nur Zahlungen mit ``sepa_mandat IS NULL`` an), loescht nichts. Nicht auffindbare oder
    mehrdeutige Referenzen bleiben NULL (konservativ: Mandat gilt dann als ohne Vor-Einzug -> FRST).
    """
    MietZahlung = apps.get_model('buchhaltung', 'MietZahlung')
    SEPAMandat = apps.get_model('personen', 'SEPAMandat')
    offen = (
        MietZahlung.objects
        .filter(quelle='lastschrift', lastschrift_lauf__isnull=False, sepa_mandat__isnull=True)
        .select_related('lastschrift_lauf')
    )
    for zahlung in offen:
        referenz = _referenz_der_zahlung(zahlung)
        if referenz is None:
            continue
        mandate = list(SEPAMandat.objects.filter(mandatsreferenz=referenz, mietvertrag_id=zahlung.mietvertrag_id)[:2])
        if len(mandate) != 1:
            continue
        MietZahlung.objects.filter(pk=zahlung.pk, sepa_mandat__isnull=True).update(sepa_mandat=mandate[0])


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0074_miet_rl_hinweis_uebernommen_check'),
        ('personen', '0033_mietvertrag_schuldner_typ_backfill'),
    ]

    operations = [
        migrations.AddField(
            model_name='mietzahlung',
            name='sepa_mandat',
            field=models.ForeignKey(blank=True, help_text='Mandat, unter dem die Lastschrift eingezogen wurde (Ableitung FRST/RCUR, 36-Monats-Verfall).', null=True, on_delete=django.db.models.deletion.PROTECT, related_name='miet_zahlungen', to='personen.sepamandat'),
        ),
        migrations.RunPython(befuelle_sepa_mandat, migrations.RunPython.noop),
    ]
