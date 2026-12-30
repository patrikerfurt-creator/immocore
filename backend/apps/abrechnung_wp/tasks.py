import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name='abrechnung_wp.einzelwirtschaftsplaene_archivieren')
def einzelwirtschaftsplaene_archivieren(wp_id: str, user_id: int):
    """Rendert die Einzelwirtschaftsplaene eines beschlossenen WP und legt sie
    im DMS ab. Als Task, weil das Rendern je Einheit Sekunden kostet und den
    Beschluss sonst blockieren wuerde."""
    from django.contrib.auth import get_user_model
    from apps.abrechnung_wp.models import Wirtschaftsplan
    from apps.abrechnung_wp.services.wp_pdf_service import archiviere_einzelwirtschaftsplaene

    wp = Wirtschaftsplan.objects.select_related('wirtschaftsjahr__objekt').get(pk=wp_id)
    user = get_user_model().objects.get(pk=user_id)
    anzahl = archiviere_einzelwirtschaftsplaene(wp, user)
    logger.info('WP %s: %s Einzelwirtschaftsplaene im DMS abgelegt', wp_id, anzahl)
    return anzahl
