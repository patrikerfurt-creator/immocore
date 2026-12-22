"""Hilfen für Versammlungs-Tests mit Portal-Zugang und Portal-Zustimmung (P4b)."""
from django.test import RequestFactory

from apps.portal.services import einwilligung_service, zugang_service


def portal_zugang_mit_zustimmung(person, kopie='keine'):
    """Lädt die Person ins Portal ein, meldet sie an und erteilt die Portal-Zustellung.

    Rückgabe: der ``PortalZugang``.
    """
    zugang, token = zugang_service.lade_ein(person)
    session, _, _ = zugang_service.melde_an(token.token)
    request = RequestFactory().post('/api/v1/portal/einwilligung/', HTTP_USER_AGENT='Test/1.0')
    request.portal_session = session
    einwilligung_service.speichere_erstanmeldung(
        zugang, request, {'zustellung': True, 'zusatzkopie': kopie},
    )
    return zugang


def portal_zugang_ohne_zustimmung(person):
    """Angemeldeter Zugang ohne Zustimmung zur Portal-Zustellung."""
    zugang, token = zugang_service.lade_ein(person)
    zugang_service.melde_an(token.token)
    return zugang
