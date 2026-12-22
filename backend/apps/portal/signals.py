"""Signal-Handler des Portals (nur ``ruht_seit``, Architektur 10.11)."""
from django.utils import timezone

from .models import PortalZugang


def person_gespeichert(sender, instance, **kwargs):
    """Setzt ``PortalZugang.ruht_seit`` (nur wenn leer), sobald die Person einen
    Zustellungsbevollmächtigten hat. Eine Abfrage, und nur in diesem Fall."""
    if not instance.zustellungsbevollmaechtigter_id:
        return
    PortalZugang.objects.filter(
        person_id=instance.pk, ruht_seit__isnull=True,
    ).update(ruht_seit=timezone.now())
