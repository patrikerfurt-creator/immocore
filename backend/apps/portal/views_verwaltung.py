"""
Interner Bereich: Portal-Zugänge verwalten (Spec 1a, Kap. 3.1).

Diese Endpunkte liegen bewusst NICHT unter ``/portal/`` — sie gehören zum
internen IMMOCORE-Backend und werden mit dem normalen Mitarbeiter-JWT
aufgerufen. Ein Portal-Token darf hier nichts erreichen: die Views nutzen
die DRF-Standard-Authentifizierung aus den Settings, in der
``PortalSessionAuthentication`` nicht enthalten ist.

Self-Service-Registrierung ist ausdrücklich nicht vorgesehen — ein
Portal-Zugang entsteht ausschließlich hier, durch die Verwaltung.
"""
import logging

from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.personen.models import Person
from .models import PortalSession, PortalZugang
from .serializers import PortalZugangVerwaltungSerializer
from .serializers_einwilligung import (
    EinwilligungVerlaufSerializer,
    VerwaltungEinwilligungAktionSerializer,
)
from .services import einwilligung_service, mail_service, zugang_service
from .services.einwilligung_service import EinwilligungFehler

logger = logging.getLogger(__name__)

# Portal-Zugang haben Eigentümer (Typ 100, solange sie keinen Zustellungs-
# bevollmächtigten haben) und Zustellungsbevollmächtigte (Typ 500, Architektur
# 10.3). Mieter und Kreditoren sind kein Portal-Publikum.
PORTAL_PERSON_TYPEN = zugang_service.PORTAL_PERSON_TYPEN


class PortalZugangViewSet(viewsets.ReadOnlyModelViewSet):
    """``/api/v1/portal-verwaltung/zugaenge/``"""

    permission_classes = [IsAuthenticated]
    serializer_class = PortalZugangVerwaltungSerializer

    def get_queryset(self):
        qs = (
            PortalZugang.objects
            .select_related(
                'person', 'person__zustellungsbevollmaechtigter',
                'eingeladen_von', 'eingeladen_von__user',
            )
            .all()
        )
        person_id = self.request.query_params.get('person')
        if person_id:
            qs = qs.filter(person_id=person_id)
        return qs

    def _mitarbeiter(self):
        return getattr(self.request.user, 'mitarbeiter_profil', None)

    @action(detail=False, methods=['post'], url_path='einladen')
    def einladen(self, request):
        """Legt bei Bedarf den Zugang an und versendet die Einladung.

        Erneutes Aufrufen ist zulässig und der normale Weg, wenn eine
        Einladung abgelaufen oder in einem Postfach verschwunden ist —
        es entsteht ein frischer Link, kein zweiter Zugang.
        """
        person_id = request.data.get('person_id') or request.data.get('person')
        if not person_id:
            return Response(
                {'detail': 'person_id fehlt.'}, status=status.HTTP_400_BAD_REQUEST
            )

        person = get_object_or_404(Person, pk=person_id)
        try:
            # Eigentümer mit Bevollmächtigtem werden nicht eingeladen (E19); die Einladung
            # geht immer an die Login-Adresse der Person selbst (nie an einen Dritten).
            empfaenger = zugang_service.pruefe_einladbar(person)
            zugang, token = zugang_service.lade_ein(person, self._mitarbeiter())
        except zugang_service.EinladungNichtMoeglich as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            mail_service.versende_einladung(token, empfaenger)
        except mail_service.VersandNichtKonfiguriert as exc:
            # Der Zugang bleibt bestehen (die Einladung kann nach dem
            # Einrichten von SMTP erneut versendet werden), aber die
            # Verwaltung erfährt, dass nichts rausgegangen ist.
            return Response(
                {'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        zugang.refresh_from_db()
        daten = PortalZugangVerwaltungSerializer(zugang).data
        daten['detail'] = f'Einladung an {empfaenger} versendet.'
        return Response(daten, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='sperren')
    def sperren(self, request, pk=None):
        """Sperrt den Zugang und beendet laufende Sitzungen sofort."""
        zugang = self.get_object()
        zugang.aktiv = False
        zugang.save(update_fields=['aktiv', 'geaendert_am'])
        PortalSession.objects.filter(zugang=zugang).delete()
        return Response(PortalZugangVerwaltungSerializer(zugang).data)

    @action(detail=True, methods=['post'], url_path='entsperren')
    def entsperren(self, request, pk=None):
        zugang = self.get_object()
        zugang.aktiv = True
        zugang.save(update_fields=['aktiv', 'geaendert_am'])
        return Response(PortalZugangVerwaltungSerializer(zugang).data)

    @action(detail=True, methods=['get', 'post'], url_path='einwilligungen')
    def einwilligungen(self, request, pk=None):
        """GET: Verlauf. POST: nur Widerruf oder Art der Zusatzkopie (E21).

        Eine Zustimmung kann die Verwaltung nie eintragen — sie gilt nur, wenn
        der Eigentümer sie selbst im Portal gibt.
        """
        zugang = self.get_object()
        if request.method == 'GET':
            return Response(EinwilligungVerlaufSerializer(
                einwilligung_service.verlauf(zugang), many=True).data)

        serializer = VerwaltungEinwilligungAktionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        aktion = serializer.validated_data['aktion']
        art = serializer.validated_data['art']
        mitarbeiter = request.user
        try:
            if aktion == 'widerrufen' and art == 'portal_zustellung':
                einwilligung_service.zustellung_widerrufen(zugang, mitarbeiter=mitarbeiter)
            elif aktion == 'widerrufen':
                einwilligung_service.werbung_widerrufen(zugang, art, mitarbeiter=mitarbeiter)
            elif aktion == 'zusatzkopie':
                einwilligung_service.aendere_zusatzkopie(
                    zugang, serializer.validated_data['wert'], mitarbeiter=mitarbeiter)
            else:
                raise EinwilligungFehler(
                    'Die Verwaltung darf nur widerrufen oder die zusätzliche Kopie '
                    'eintragen, keine Zustimmung erteilen.')
        except EinwilligungFehler as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(EinwilligungVerlaufSerializer(
            einwilligung_service.verlauf(zugang), many=True).data)
