"""Mietvertrag Stufe 1: Bestands-Backfill (Spec §4.1).

(c)/(d) Vorpruefungen brechen mit Liste ab (keine stille Korrektur).
(a) vertragsnummer MV-<objektnummer>-<lfd4>, je Objekt nach (beginn, id).
(b) status: ende leer -> aktiv; ende < heute -> beendet; sonst aktiv
    (ein befristeter Vertrag ist NICHT gekuendigt).
Rueckweg: noop (die Felder werden vom Rueckweg von 0027 entfernt).
"""
from collections import defaultdict
from datetime import date

from django.db import migrations
from django.db.models import Count, F


def _beschreibe(mv):
    return f'{mv.id} (Einheit {mv.einheit_id}, {mv.beginn} - {mv.ende})'


def backfill(apps, schema_editor):
    Mietvertrag = apps.get_model('personen', 'Mietvertrag')
    db = schema_editor.connection.alias
    qs = Mietvertrag.objects.using(db)

    # (c) ende < beginn
    kaputt = list(qs.filter(ende__isnull=False, ende__lt=F('beginn')).order_by('beginn', 'id'))
    if kaputt:
        raise RuntimeError(
            'Migration personen 0028 abgebrochen: Mietvertraege mit Ende vor Beginn '
            f'({len(kaputt)}): ' + '; '.join(_beschreibe(m) for m in kaputt)
            + '. Bitte Daten fachlich korrigieren und erneut migrieren.'
        )

    # (d) mehrere Vertraege ohne Ende je Einheit
    doppelt = list(
        qs.filter(ende__isnull=True)
        .values('einheit_id').annotate(n=Count('id')).filter(n__gt=1)
        .order_by('einheit_id')
    )
    if doppelt:
        raise RuntimeError(
            'Migration personen 0028 abgebrochen: Einheiten mit mehr als einem '
            'Mietvertrag ohne Ende (uniq_aktiver_mietvertrag_je_einheit): '
            + '; '.join(f"Einheit {d['einheit_id']} ({d['n']} Vertraege)" for d in doppelt)
            + '. Bitte alle bis auf einen Vertrag beenden (Ende setzen) und erneut migrieren.'
        )

    heute = date.today()

    # (a) vertragsnummer je Objekt durchnummerieren
    zaehler = defaultdict(int)
    vergeben = set(
        qs.exclude(vertragsnummer__isnull=True).exclude(vertragsnummer='')
        .values_list('vertragsnummer', flat=True)
    )
    for mv in qs.select_related('einheit__objekt').order_by('beginn', 'id'):
        geaendert = []
        if not mv.vertragsnummer:
            objektnummer = mv.einheit.objekt.objektnummer
            while True:
                zaehler[objektnummer] += 1
                nummer = f'MV-{objektnummer}-{zaehler[objektnummer]:04d}'
                if nummer not in vergeben:
                    break
            vergeben.add(nummer)
            mv.vertragsnummer = nummer
            geaendert.append('vertragsnummer')
        # (b) status
        status = 'beendet' if (mv.ende is not None and mv.ende < heute) else 'aktiv'
        if mv.status != status:
            mv.status = status
            geaendert.append('status')
        if geaendert:
            mv.save(update_fields=geaendert)


class Migration(migrations.Migration):

    dependencies = [
        ('personen', '0027_mietvertrag_stufe1'),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
