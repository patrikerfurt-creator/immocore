"""
Portal-Endpunkte des Postfachs (Architektur 7 P3a, 10.5).

Beide Views liegen unter der Einwilligungs-Sperre (keine ``einwilligung_frei``).
Keine Geschäftslogik hier: Auswahl, Abruf und Zähler macht ``postfach_service``.
"""
from pathlib import Path
from uuid import UUID

from django.http import FileResponse, Http404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.dokumente.services.beleg_service import dokument_pfad

from .auth import IstPortalNutzer, PortalSessionAuthentication
from .models import PortalDokumentAbruf
from .serializers_postfach import PortalDokumentSerializer
from .services import postfach_service


def _wahr(wert) -> bool:
    return str(wert or '').strip().lower() in ('1', 'true', 'ja', 'yes')


class PortalDokumenteView(APIView):
    """``GET /api/v1/portal/dokumente/?eigentuemer=<uuid>&einheit=<uuid>&ungelesen=true``

    Reine Liste (keine Pagination), neueste zuerst. Nur Zustellungen des eigenen
    Zugangs, deren Empfänger aktuell vertreten wird. Fremder ``eigentuemer`` → 404.
    """

    authentication_classes = [PortalSessionAuthentication]
    permission_classes = [IstPortalNutzer]

    def get(self, request):
        einheit = request.query_params.get('einheit') or None
        if einheit:
            try:
                einheit = UUID(einheit)
            except ValueError:
                return Response({'detail': 'Ungültige Einheit.'},
                                status=status.HTTP_400_BAD_REQUEST)
        zustellungen = postfach_service.zustellungen_fuer_portal(
            request.portal_zugang,
            eigentuemer=request.query_params.get('eigentuemer'),
            einheit_id=einheit,
            ungelesen=_wahr(request.query_params.get('ungelesen')),
        )
        return Response(PortalDokumentSerializer(zustellungen, many=True).data)


class PortalDokumentDateiView(APIView):
    """``GET /api/v1/portal/dokumente/<uuid>/datei/?art=ansicht|download``

    Liefert das PDF (``inline`` bei Ansicht, ``attachment`` bei Download) und
    schreibt die Abruf-Zeile samt Zähler. Fremd oder zurückgezogen → 404.
    """

    authentication_classes = [PortalSessionAuthentication]
    permission_classes = [IstPortalNutzer]

    def get(self, request, zustellung_id):
        art = request.query_params.get('art') or PortalDokumentAbruf.ART_ANSICHT
        if art not in (PortalDokumentAbruf.ART_ANSICHT, PortalDokumentAbruf.ART_DOWNLOAD):
            return Response({'detail': 'art muss ansicht oder download sein.'},
                            status=status.HTTP_400_BAD_REQUEST)
        zugang = request.portal_zugang
        zustellung = postfach_service.finde_fuer_portal(zugang, zustellung_id)
        if zustellung is None:
            raise Http404('Dokument nicht gefunden.')
        pfad = Path(dokument_pfad(zustellung.dokument))
        try:
            datei = open(pfad, 'rb')
        except OSError:
            raise Http404('Dokument nicht gefunden.')
        postfach_service.registriere_abruf(zustellung, zugang, art, request)
        name = zustellung.dokument.dateiname or f'{zustellung.titel}.pdf'
        return FileResponse(
            datei, content_type='application/pdf',
            as_attachment=(art == PortalDokumentAbruf.ART_DOWNLOAD), filename=name,
        )
