"""Mieter-Rücklastschrift-Hinweis verwerfen (Stufe 4f-1c).

Verwerfen setzt NUR die Bearbeitungsfelder des Hinweises (Status, Zeitpunkt, Benutzer, Grund).
Es wird nichts gebucht: kein Aufruf von ``ruecklastschrift_miet_zahlung`` / ``belaste_ruecklastschriftgebuehr``,
keine Änderung an Mietzahlung, Sollstellung, Buchung oder Kontoumsatz. Das Bestätigen (Buchen) ist Stufe 4f-2.
"""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.buchhaltung.models import MietRuecklastschriftHinweis


class HinweisNichtOffenFehler(ValidationError):
    """Der Hinweis ist nicht mehr 'offen' (bereits verworfen oder übernommen)."""


def verwerfe_hinweis(hinweis: MietRuecklastschriftHinweis, user, grund) -> MietRuecklastschriftHinweis:
    """Verwirft einen offenen Hinweis mit Pflicht-Begründung.

    ``ValidationError``: Grund leer. ``HinweisNichtOffenFehler``: Status ist nicht 'offen'.
    Die Statusprüfung läuft unter Zeilensperre, damit zwei gleichzeitige Aufrufe nicht beide durchgehen.
    """
    grund = grund.strip() if isinstance(grund, str) else ''
    if not grund:
        raise ValidationError('Für das Verwerfen ist eine Begründung (grund) erforderlich.')
    with transaction.atomic():
        aktuell = MietRuecklastschriftHinweis.objects.select_for_update().get(pk=hinweis.pk)
        if aktuell.status != 'offen':
            raise HinweisNichtOffenFehler(
                f"Der Hinweis hat den Status '{aktuell.get_status_display()}' und kann nur im Status 'Offen' verworfen werden."
            )
        aktuell.status = 'verworfen'
        aktuell.verworfen_am = timezone.now()
        aktuell.verworfen_von = user
        aktuell.verworfen_grund = grund
        aktuell.save(update_fields=['status', 'verworfen_am', 'verworfen_von', 'verworfen_grund'])
    return aktuell
