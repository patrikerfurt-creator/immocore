"""
Datenmigration (Stufe 3a, Miet-Sollstellung): Buchungsarten 010-024 und 098.

Legt die fuer die Miet-Sollstellung (ZH/SEV) benoetigten Buchungsarten an,
falls sie fehlen (Prod/Test/Dev sind teils ueber den Command seed_buchungsarten
gefuellt, frische Datenbanken haben sie bisher nicht). Fuer 015 MIETE und
016 NKVZ wird das Standard-Erloeskonto gesetzt (41500 bzw. 41600) - nur wenn
das Feld leer ist. Bereits vorhandene Buchungsarten werden nie ueberschrieben;
ausschliesslich leere Felder werden gefuellt.

Der Katalog ist hier bewusst als eingefrorene Konstante kopiert (Stand
seed_buchungsarten.BA_KATALOG), damit die Migration nicht von spaeteren
Command-Aenderungen abhaengt. Idempotent ueber get_or_create; Reverse = noop
(Buchungsarten werden nie entfernt: Buchungen halten sie per PROTECT).
"""
from django.db import migrations

# nr, kuerzel, bezeichnung, einzelabr, gesamt, ruecklage, umlage, beleg,
# beschluss, system, soll_pat, haben_pat, buchungstyp, richtung, vier_augen
BA_KATALOG = [
    ('010', 'HGV',    'Sollstellung Hausgeldvorauszahlung',   'ja',   True,  False, 'gesperrt', False, False, True,  '',     '', None,            None,      None),
    ('011', 'RLZ',    'Sollstellung Rücklagenzuführung',      'nein', False, True,  'gesperrt', False, False, True,  '.911', '', None,            None,      None),
    ('012', 'SU',     'Sonderumlage',                         'ja',   True,  False, 'pflicht',  True,  True,  True,  '',     '', None,            None,      5000),
    ('013', 'NZJA',   'Nachzahlung aus Jahresabrechnung',     'nein', False, False, 'gesperrt', False, False, True,  '',     '', None,            None,      None),
    ('014', 'GJA',    'Guthaben aus Jahresabrechnung',        'nein', False, False, 'gesperrt', False, False, True,  '',     '', None,            None,      None),
    ('015', 'MIETE',  'Miete (ZH/SEV)',                       'nein', False, False, 'gesperrt', False, False, True,  '',     '', None,            None,      None),
    ('016', 'NKVZ',   'Nebenkostenvorauszahlung (ZH/SEV)',    'nein', False, False, 'gesperrt', False, False, True,  '',     '', None,            None,      None),
    ('020', 'EING-P', 'Eingang Personenkonto (Zahlung)',      'nein', False, False, 'gesperrt', False, False, False, '',     '', 'personenkonto', 'eingang', None),
    ('021', 'AUSG-P', 'Ausgang Personenkonto (Erstattung)',   'nein', False, False, 'gesperrt', False, False, False, '',     '', 'personenkonto', 'abgang',  None),
    ('022', 'UMB-P',  'Umbuchung Personenkonto',              'nein', False, False, 'gesperrt', False, False, False, '',     '', 'personenkonto', None,      None),
    ('023', 'MAHNG',  'Mahngebühr',                           'nein', False, False, 'gesperrt', False, False, True,  '',     '', None,            None,      None),
    ('024', 'VERZZ',  'Verzugszinsen (§ 288 BGB)',            'nein', False, False, 'gesperrt', False, False, True,  '',     '', None,            None,      None),
    ('098', 'STO',    'Storno (spiegelt Original-BA)',        'nein', False, False, 'gesperrt', True,  False, False, '',     '', None,            None,      None),
]

# Standard-Erloeskonten, die nur bei leerem Feld gesetzt werden.
ERLOESKONTO_DEFAULTS = {
    '015': '41500',
    '016': '41600',
}


def seed_buchungsarten_miete(apps, schema_editor):
    Buchungsart = apps.get_model('buchhaltung', 'Buchungsart')

    for (nr, kuerzel, bezeichnung, einzelabr, gesamt, ruecklage, umlage, beleg,
         beschluss, system, soll_pat, haben_pat, buchungstyp, richtung,
         vier_augen) in BA_KATALOG:
        ba, _ = Buchungsart.objects.get_or_create(
            nr=nr,
            defaults=dict(
                kuerzel=kuerzel,
                bezeichnung=bezeichnung,
                einzelabrechnung=einzelabr,
                gesamtabrechnung=gesamt,
                ruecklagen_relevant=ruecklage,
                umlage=umlage,
                beleg_pflicht=beleg,
                beschluss_pflicht=beschluss,
                system_buchungsart=system,
                default_konto_soll_pattern=soll_pat,
                default_konto_haben_pattern=haben_pat,
                buchungstyp=buchungstyp,
                richtung=richtung,
                vier_augen_schwelle=vier_augen,
                aktiv=True,
            ),
        )
        default_nr = ERLOESKONTO_DEFAULTS.get(nr)
        if default_nr and not ba.erloeskonto_default_nr:
            ba.erloeskonto_default_nr = default_nr
            ba.save(update_fields=['erloeskonto_default_nr'])


class Migration(migrations.Migration):

    dependencies = [
        ('buchhaltung', '0063_miet_sollstellung'),
    ]

    operations = [
        migrations.RunPython(seed_buchungsarten_miete, migrations.RunPython.noop),
    ]
