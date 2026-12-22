"""
Sonderregeln für Zustellungsbevollmächtigte im Portal (Architektur 10.7, 10.11).

Ein Bevollmächtigter darf Bankverbindung und SEPA-Mandat der vertretenen
Eigentümer ändern (Entscheidung E18). Eine Zustellungsvollmacht ist keine
Kontovollmacht: eine Lastschrift ohne Zustimmung des Kontoinhabers kann bis zu
13 Monate zurückgebucht werden. Deshalb legt jede solche Änderung eine
Frontoffice-Aufgabe an. Der Eigentümer bekommt bewusst KEINE Info-Mail (F6 = Nein).
"""
import logging

from . import einheiten_service

logger = logging.getLogger(__name__)

# Bestehender Aufgabentyp ``portal_zustellung`` statt eines neuen Typs: er gehört
# bereits zum Portal-Bereich der Frontoffice-Liste, ein neuer Typ bräuchte eine
# weitere Migration in ``buchhaltung``. Der konkrete Anlass steht in der Beschreibung.
AUFGABE_TYP = 'portal_zustellung'


def melde_bankaenderung(zugang, eigentuemer, was: str) -> int:
    """Je Objekt der aktiven Eigentumsverhältnisse des Eigentümers eine Aufgabe
    „Bankdaten durch Bevollmächtigten geändert“. Rückgabe: Zahl der Aufgaben."""
    from apps.buchhaltung.models import FrontofficeAufgabe

    # Lokaler Import: einwilligung_service importiert diesen Service ebenfalls.
    from .einwilligung_service import _system_user

    benutzer = _system_user()
    objekte = {}
    for ev in einheiten_service.aktive_evs(eigentuemer):
        objekte[ev.einheit.objekt_id] = ev.einheit.objekt
    if benutzer is None or not objekte:
        logger.warning(
            'Bankdaten-Änderung durch Bevollmächtigten ohne Objekt/Benutzer, keine Aufgabe (%s).',
            eigentuemer,
        )
        return 0
    for objekt in objekte.values():
        FrontofficeAufgabe.objects.create(
            objekt=objekt, aufgabe_typ=AUFGABE_TYP,
            beschreibung=(
                f'Bankdaten durch Bevollmächtigten geändert: {zugang.person.name} hat im Portal '
                f'für {eigentuemer.name} die {was} geändert. Eine Zustellungsvollmacht '
                'deckt keine Kontoänderung ab; bitte mit dem Eigentümer abstimmen '
                '(Lastschriften ohne Zustimmung des Kontoinhabers können bis zu 13 Monate '
                'zurückgebucht werden).'
            ),
            erstellt_von=benutzer,
        )
    return len(objekte)
