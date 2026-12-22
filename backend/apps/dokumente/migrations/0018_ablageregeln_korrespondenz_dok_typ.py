"""
Ablageregeln fuer die Dok-Typen der Korrespondenz-Vorlagen.

Der fertige Brief wird mit ``kategorie`` aus dem Dok-Typ der Vorlage abgelegt
(``korrespondenz/dok_typen.py``). Diese Regeln sortieren ihn in die Akte ein:

* Allg. Schriftverkehr        -> 21 Schriftwechsel allgemein (Eigentuemerakte)
* Mahnung                     -> E03 Hausgeld / Mahnwesen
* Sonderumlage                -> WE02 Sonderumlagen (neues Register,
                                 Eigentuemer- und Wohnungsakte)
* WEG-Abrechnung (Kategorie "Jahresabrechnung") und Einzelwirtschaftsplan
                              -> WE01, hier die Eigentuemerakte-Variante
                                 (Wohnungsvariante besteht seit 0017)
* BK-Abrechnung Mieter        -> 19 Abrechnung / Wirtschaftsplan (Hausakte)
* Einladung ETV               -> E04: besteht seit 0017 ("EV-Einladung")

"Allg. Schriftverkehr" bewusst nur fuer die Eigentuemerakte: eine Regel ueber
"jede Akte" wuerde (Kategorie schlaegt Vorgangstyp) Briefe in Vorgaengen der
Haus-/Wohnungsakte aus ihrem Vorgangsregister (z. B. 18 Schaeden) holen.

Idempotent (nur fehlende Regeln); fehlt ein Register, wird die Regel
uebersprungen und geloggt, die Migration bricht nicht ab. Rueckwaerts: loescht
nur Regeln dieser Liste, die noch auf das hier genannte Register zeigen.
"""
import logging
import uuid

from django.db import migrations

logger = logging.getLogger(__name__)

# Eigenes Register fuer Sonderumlagen (Nutzerwunsch): wie WE01 an Einheit und
# Eigentuemer, direkt danach einsortiert.
# (code, bezeichnung, sortierung, aktenart, hinweis)
REGISTER = [
    ('WE02', 'Sonderumlagen', 75, 'wohnung_eigentuemer',
     'Anforderungen und Schreiben zu Sonderumlagen. Erscheint in der '
     'Wohnungsakte und in der Eigentuemerakte.'),
]

# (merkmal, wert, aktenart, registercode, hinweis)
REGELN = [
    ('kategorie', 'Allg. Schriftverkehr', 'eigentuemer', '21', 'Korrespondenz-Dok-Typ'),
    ('kategorie', 'Mahnung', 'eigentuemer', 'E03', 'Korrespondenz-Dok-Typ'),
    ('kategorie', 'Sonderumlage', 'eigentuemer', 'WE02', 'Korrespondenz-Dok-Typ'),
    ('kategorie', 'Sonderumlage', 'wohnung', 'WE02', 'Korrespondenz-Dok-Typ'),
    ('kategorie', 'Jahresabrechnung', 'eigentuemer', 'WE01', 'Korrespondenz-Dok-Typ WEG-Abrechnung'),
    ('kategorie', 'Einzelwirtschaftsplan', 'eigentuemer', 'WE01', 'Korrespondenz-Dok-Typ'),
    ('kategorie', 'BK-Abrechnung Mieter', 'haus', '19', 'Anschreiben/Abrechnung an Mieter'),
]


def seed(apps, schema_editor):
    Aktenregister = apps.get_model('dokumente', 'Aktenregister')
    Ablageregel = apps.get_model('dokumente', 'Ablageregel')
    for code, bezeichnung, sortierung, aktenart, hinweis in REGISTER:
        Aktenregister.objects.get_or_create(
            code=code, objekt=None,
            defaults={'id': uuid.uuid4(), 'bezeichnung': bezeichnung,
                      'sortierung': sortierung, 'aktenart': aktenart,
                      'hinweis': hinweis, 'aktiv': True})
    for merkmal, wert, aktenart, code, hinweis in REGELN:
        register = Aktenregister.objects.filter(code=code, objekt=None).first()
        if register is None:
            logger.warning(
                'Ablageregel %s=%r (%s) uebersprungen: Register %s fehlt.',
                merkmal, wert, aktenart, code)
            continue
        Ablageregel.objects.get_or_create(
            merkmal=merkmal, wert=wert, aktenart=aktenart,
            defaults={'id': uuid.uuid4(), 'register': register,
                      'hinweis': hinweis, 'aktiv': True})


def unseed(apps, schema_editor):
    Ablageregel = apps.get_model('dokumente', 'Ablageregel')
    for merkmal, wert, aktenart, code, _hinweis in REGELN:
        Ablageregel.objects.filter(
            merkmal=merkmal, wert=wert, aktenart=aktenart,
            register__code=code, register__objekt__isnull=True).delete()
    Aktenregister = apps.get_model('dokumente', 'Aktenregister')
    for code, *_ in REGISTER:
        register = Aktenregister.objects.filter(code=code, objekt__isnull=True).first()
        if (register and not register.dokumente.exists()
                and not register.unterregister.exists()
                and not register.ablageregeln.exists()):
            register.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('dokumente', '0017_seed_register_wohnung_eigentuemer_ablageregeln'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
