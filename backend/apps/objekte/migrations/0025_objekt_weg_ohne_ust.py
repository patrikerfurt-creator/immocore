"""CheckConstraint ck_objekt_weg_ohne_ust: WEG => umsatzsteuer_pflichtig=False.

Stufe 1 Mietbuchhaltung, Spec §4.0.

Die Vorpruefung liest nur und bricht ab, falls ein WEG-Objekt mit
umsatzsteuer_pflichtig=True existiert. Es wird bewusst NICHTS still
umgesetzt: solche Objekte muessen fachlich bereinigt werden.
"""
from django.db import migrations, models


def pruefe_weg_ohne_ust(apps, schema_editor):
    Objekt = apps.get_model('objekte', 'Objekt')
    db = schema_editor.connection.alias
    betroffen = list(
        Objekt.objects.using(db)
        .filter(objekt_typ='WEG', umsatzsteuer_pflichtig=True)
        .order_by('objektnummer')
        .values_list('objektnummer', 'id')
    )
    if betroffen:
        liste = ', '.join(f'{nr or "(ohne Nummer)"} [{pk}]' for nr, pk in betroffen)
        raise RuntimeError(
            'Migration objekte 0025 abgebrochen: WEG-Objekte duerfen nicht '
            'umsatzsteuerpflichtig sein (ck_objekt_weg_ohne_ust). Betroffene '
            f'Objekte ({len(betroffen)}): {liste}. Bitte umsatzsteuer_pflichtig '
            'fachlich bereinigen (auf False setzen) und die Migration erneut starten.'
        )


class Migration(migrations.Migration):

    dependencies = [
        ('objekte', '0024_objekt_versteuerung'),
    ]

    operations = [
        migrations.RunPython(pruefe_weg_ohne_ust, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='objekt',
            constraint=models.CheckConstraint(
                condition=models.Q(('objekt_typ', 'WEG'), _negated=True) | models.Q(('umsatzsteuer_pflichtig', False)),
                name='ck_objekt_weg_ohne_ust',
            ),
        ),
    ]
