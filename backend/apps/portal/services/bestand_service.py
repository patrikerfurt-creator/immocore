"""
Frühere Dokumente im Portal-Postfach nachtragen.

Wer (noch) keinen Portal-Zugang oder keine Zustimmung hat, bekommt seine Briefe per
E-Mail oder Post. Damit sie nach der Registrierung trotzdem im Postfach stehen, werden
sie bei der Zustimmung und bei jeder Anmeldung übernommen - mit dem Datum des
ursprünglichen Versands, nie als „neu“, ohne Benachrichtigung und ohne Kopie.

Die Übernahme ist idempotent. Bei jeder Anmeldung läuft sie, damit auch Zugänge
nachziehen, die zugestimmt haben, bevor die Portal-Zustellung eingeschaltet wurde, und
neu hinzugekommene Vertretene eines Bevollmächtigten.
"""
import logging

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ..models import PortalZustellung as PZ
from . import einwilligung_service, zugang_service

logger = logging.getLogger(__name__)

# ``freigegeben`` fehlt bewusst: dort läuft der Versand noch, das Portal kann selbst
# der Zustellweg werden und soll das Schreiben dann als neu zeigen.
SCHREIBEN_STATUS = ('versendet', 'versand_fehlgeschlagen')


def _schreiben_zeilen(person):
    from apps.korrespondenz.models import Schreiben
    from apps.korrespondenz.services.portal_anbindung_service import _titel

    schreiben = (
        Schreiben.objects
        .filter(empfaenger=person, dokument__isnull=False, status__in=SCHREIBEN_STATUS)
        .select_related('dokument', 'vorlage_version')
    )
    for s in schreiben:
        yield {
            'dokument_id': s.dokument_id, 'titel': _titel(s)[:255],
            'kategorie': (s.dokument.kategorie or '')[:100],
            'quelle': PZ.QUELLE_SERIENLAUF if s.serienlauf_id else PZ.QUELLE_EINZELSCHREIBEN,
            'objekt_id': s.objekt_id, 'einheit_id': s.einheit_id,
            'schreiben_id': s.pk, 'serienlauf_id': s.serienlauf_id,
            'bereitgestellt_am': s.versendet_am or s.freigegeben_am or s.erstellt_am,
        }


def _einladungs_zeilen(person):
    from apps.versammlung.models import EVVersandprotokoll
    from apps.versammlung.services.einladung_service import _portal_titel

    protokolle = (
        EVVersandprotokoll.objects
        .filter(person=person, status='erfolgreich', dokument__isnull=False)
        .select_related('ev').order_by('versendet_am')
    )
    for p in protokolle:
        yield {
            'dokument_id': p.dokument_id, 'titel': _portal_titel(p.ev)[:255],
            'kategorie': 'Versammlung', 'quelle': PZ.QUELLE_VERSAMMLUNG,
            'objekt_id': p.ev.objekt_id, 'ev_id': p.ev_id, 'bereitgestellt_am': p.versendet_am,
        }


def trage_nach(zugang) -> int:
    """Übernimmt fehlende frühere Dokumente aller Vertretenen; liefert ihre Anzahl."""
    if not settings.PORTAL_ZUSTELLUNG_AKTIV:
        return 0
    zustimmung = einwilligung_service.aktueller_stand(zugang)['portal_zustellung']
    if zustimmung is None or zustimmung.wert != 'erteilt':
        return 0
    jetzt = timezone.now()
    neu = []
    for person in zugang_service.vertretene_eigentuemer(zugang, frisch=True):
        # Zurückgezogenes kommt nie wieder, auch nicht über einen anderen Zugang.
        bekannt = set(
            PZ.objects.filter(person=person)
            .filter(Q(zugang=zugang)
                    | Q(zurueckgezogen_am__isnull=False, nachgetragen_am__isnull=True))
            .values_list('dokument_id', flat=True)
        )
        for zeile in (*_schreiben_zeilen(person), *_einladungs_zeilen(person)):
            if zeile['dokument_id'] in bekannt:
                continue
            bekannt.add(zeile['dokument_id'])
            neu.append(PZ(zugang=zugang, person=person, einwilligung=zustimmung,
                          nachgetragen_am=jetzt, **zeile))
    # ignore_conflicts: zwei gleichzeitige Anmeldungen tragen dasselbe nach.
    PZ.objects.bulk_create(neu, ignore_conflicts=True)
    return len(neu)


def trage_nach_ohne_fehler(zugang) -> None:
    """Für Anmeldung und Zustimmung: ein Fehler hier darf beides nie verhindern."""
    try:
        with transaction.atomic():
            trage_nach(zugang)
    except Exception:  # noqa: BLE001
        logger.exception('Frühere Dokumente für Portal-Zugang %s nicht nachgetragen.', zugang.pk)
