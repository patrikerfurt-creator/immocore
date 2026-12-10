"""Mietvertrag.schuldner_typ: Bestands-Vorbelegung (Design Stufe 4d, M6).

Vorbelegung nur fuer Vertraege OHNE Wert (idempotent, nie ueberschreibend):
Einheitentyp 'Gewerbe' -> 'unternehmer', jeder andere Einheitentyp -> 'verbraucher'.
Das ist ausdruecklich eine VORBELEGUNG, keine fachliche Feststellung (ein Gewerbemieter kann
Verbraucher sein, ein Wohnungsmieter Unternehmer): die Vertraege stehen in der Log-Liste
"bitte bestaetigen" und sind im Mietvertrag zu pruefen; das Mahnwesen verlangt den Wert.
Rueckweg: noop (das Feld wird vom Rueckweg von 0032 entfernt).
"""
import logging

from django.db import migrations

logger = logging.getLogger(__name__)


def vorbelegen(apps, schema_editor):
    Mietvertrag = apps.get_model('personen', 'Mietvertrag')
    db = schema_editor.connection.alias
    offen = Mietvertrag.objects.using(db).filter(schuldner_typ__isnull=True)
    zeilen = []
    for mv in offen.select_related('einheit').order_by('vertragsnummer', 'id'):
        typ = 'unternehmer' if mv.einheit.einheit_typ == 'Gewerbe' else 'verbraucher'
        Mietvertrag.objects.using(db).filter(pk=mv.pk, schuldner_typ__isnull=True).update(schuldner_typ=typ)
        zeilen.append(f'{mv.vertragsnummer or mv.id}: {typ} (Einheitentyp {mv.einheit.einheit_typ})')
    if zeilen:
        logger.warning(
            'Mietvertrag.schuldner_typ vorbelegt - bitte bestaetigen (%d Vertraege): %s',
            len(zeilen), '; '.join(zeilen),
        )


class Migration(migrations.Migration):

    dependencies = [
        ('personen', '0032_mietvertrag_schuldner_typ'),
        ('objekte', '0026_objekt_vermieter_unternehmer'),
    ]

    operations = [
        migrations.RunPython(vorbelegen, migrations.RunPython.noop),
    ]
