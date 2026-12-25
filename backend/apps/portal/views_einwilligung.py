"""
Portal-Endpunkte der Einwilligung (Spec Portal-Einwilligung, Kap. 5.1).

Die Views enthalten keine Geschäftslogik; sie validieren und rufen
``einwilligung_service``. ``EinwilligungView`` ist von der Einwilligungs-Sperre
ausgenommen (sonst käme der Nutzer nie zur Zustimmung).
"""
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import IstPortalNutzer, PortalSessionAuthentication
from .serializers_einwilligung import (
    EinwilligungSpeichernSerializer,
    ZustellungAendernSerializer,
    stand_dict,
)
from .services import bestand_service, einwilligung_service, einwilligung_text, zugang_service
from .services.einwilligung_service import EinwilligungFehler


def _fehler(exc: EinwilligungFehler) -> Response:
    return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)


def _antwort(zugang) -> dict:
    return {
        'text_version': einwilligung_text.text_version_fuer(
            einwilligung_service.vertretene_namen(zugang)),
        'stand': stand_dict(einwilligung_service.aktueller_stand(zugang)),
        'erforderlich': einwilligung_service.sperre_aktiv(zugang),
    }


class EinwilligungView(APIView):
    """``GET`` / ``POST /api/v1/portal/einwilligung/``"""

    einwilligung_frei = True
    authentication_classes = [PortalSessionAuthentication]
    permission_classes = [IstPortalNutzer]

    def get(self, request):
        zugang = request.portal_zugang
        person = zugang.person
        return Response({
            'texte': einwilligung_text.hole_texte(
                einwilligung_service.vertretene_namen(zugang)),
            'name': person.name,
            'anrede': person.anrede,
            'rolle': zugang_service.rolle_von(zugang),
            'vertretene': zugang_service.vertretene_kurz(zugang),
            **_antwort(zugang),
        })

    def post(self, request):
        serializer = EinwilligungSpeichernSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            einwilligung_service.speichere_erstanmeldung(
                request.portal_zugang, request, serializer.validated_data,
            )
        except EinwilligungFehler as exc:
            return _fehler(exc)
        bestand_service.trage_nach_ohne_fehler(request.portal_zugang)
        return Response(_antwort(request.portal_zugang), status=status.HTTP_201_CREATED)


class ZustellungAendernView(APIView):
    """``PATCH /api/v1/portal/meine-daten/zustellung/``"""

    authentication_classes = [PortalSessionAuthentication]
    permission_classes = [IstPortalNutzer]

    def patch(self, request):
        serializer = ZustellungAendernSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        daten = serializer.validated_data
        zugang = request.portal_zugang
        try:
            if 'zusatzkopie' in daten:
                einwilligung_service.aendere_zusatzkopie(
                    zugang, daten['zusatzkopie'], request=request)
            for art in einwilligung_service.WERBE_ARTEN:
                if art not in daten:
                    continue
                if daten[art]:
                    einwilligung_service.werbung_erteilen(zugang, art, request)
                else:
                    einwilligung_service.werbung_widerrufen(zugang, art, request=request)
        except EinwilligungFehler as exc:
            return _fehler(exc)
        return Response(_antwort(zugang))


class ZustellungWiderrufenView(APIView):
    """``POST /api/v1/portal/meine-daten/zustellung/widerrufen/``"""

    authentication_classes = [PortalSessionAuthentication]
    permission_classes = [IstPortalNutzer]

    def post(self, request):
        try:
            einwilligung_service.zustellung_widerrufen(request.portal_zugang, request=request)
        except EinwilligungFehler as exc:
            return _fehler(exc)
        return Response({'detail': 'Die Zustellung über das Portal wurde widerrufen. '
                                   'Ihr Zugang zum Portal ist beendet.'})
