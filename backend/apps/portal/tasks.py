"""
Celery-Tasks des Portal-Postfachs. Die Logik liegt in ``services/postfach_service``;
die Tasks rufen nur auf (Architektur 6).
"""
import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name='portal.benachrichtige_zustellung')
def benachrichtige_zustellung(zustellung_id: str) -> None:
    """Benachrichtigungsmail zu einer bereitgestellten Zustellung (idempotent)."""
    from .services import postfach_service

    postfach_service.benachrichtige(zustellung_id)


@shared_task(name='portal.erinnere_ungeoeffnete')
def erinnere_ungeoeffnete() -> dict:
    """Täglich: genau eine Erinnerung je ungeöffneter Zustellung (E11)."""
    from .services import postfach_service

    ergebnis = postfach_service.erinnere_ungeoeffnete()
    logger.info('Portal-Erinnerungen: %s', ergebnis)
    return ergebnis


@shared_task(name='portal.sammeleinladung_versenden')
def sammeleinladung_versenden(protokoll_id: str) -> None:
    """Versendet eine geprüfte Sammeleinladung (je Person eigene Fehlerbehandlung)."""
    from .services import sammeleinladung_service

    sammeleinladung_service.versende(protokoll_id)
