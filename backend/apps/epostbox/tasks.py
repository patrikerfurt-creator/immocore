"""Celery-Task für den epostbox-Abgleich (alle EPOSTBOX_INTERVALL_SEC Sekunden).

Ohne ``EPOSTBOX_AKTIV=True`` und vollständige Zugangsdaten ein No-op.
BETRIEBSHINWEIS: nach Deploy ``docker restart`` von Celery-Worker und -Beat.
"""
import logging

from celery import shared_task
from django.core.cache import cache

logger = logging.getLogger(__name__)

SPERRE = 'epostbox:abgleich:sperre'


@shared_task(name='epostbox.abgleich')
def abgleich():
    from apps.epostbox.services import uebertragung_service

    # Nie zwei Läufe gleichzeitig - sonst könnte eine Datei doppelt hochgehen.
    if not cache.add(SPERRE, 1, timeout=15 * 60):
        return {'ok': True, 'uebersprungen': 'Vorheriger Lauf läuft noch.'}
    try:
        ergebnis = uebertragung_service.abgleich()
    except Exception as exc:  # noqa: BLE001 - Tasks werfen nie durch
        logger.exception('epostbox.abgleich fehlgeschlagen.')
        ergebnis = {'ok': False, 'fehler': str(exc)}
    finally:
        cache.delete(SPERRE)
    if ergebnis.get('hochgeladen') or ergebnis.get('abgelehnt') or ergebnis.get('fehler'):
        logger.info('epostbox.abgleich: %s', ergebnis)
    return ergebnis
