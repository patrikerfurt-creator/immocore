"""Interner Bereich: Sammeleinladung zum Portal je Liegenschaft (Mitarbeiter-Auth)."""
from uuid import UUID

from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.objekte.models import Objekt
from .models import PortalSammeleinladung
from .services import sammeleinladung_service


def _protokoll_dict(p: PortalSammeleinladung) -> dict:
    von = ''
    if p.erstellt_von_id:
        von = p.erstellt_von.user.get_full_name() or p.erstellt_von.user.get_username()
    return {
        'id': str(p.pk), 'objekt': str(p.objekt_id),
        'erstellt_am': p.erstellt_am, 'erstellt_von': von,
        'anzahl_geplant': p.anzahl_geplant, 'anzahl_versendet': p.anzahl_versendet,
        'anzahl_fehler': p.anzahl_fehler, 'status': p.status, 'fehler': p.fehler,
    }


def _objekt_aus_param(wert) -> Objekt:
    try:
        UUID(str(wert))
    except ValueError:
        raise Http404('Objekt nicht gefunden.')
    return get_object_or_404(Objekt, pk=wert)


class SammeleinladungVorschauView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        objekt = _objekt_aus_param(request.query_params.get('objekt'))
        return Response(sammeleinladung_service.vorschau(objekt))


class SammeleinladungListeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        objekt = _objekt_aus_param(request.query_params.get('objekt'))
        qs = (PortalSammeleinladung.objects.filter(objekt=objekt)
              .select_related('erstellt_von__user')[:10])
        return Response([_protokoll_dict(p) for p in qs])

    def post(self, request):
        objekt = _objekt_aus_param(request.data.get('objekt'))
        ids = request.data.get('person_ids')
        if not isinstance(ids, list):
            return Response({'detail': 'person_ids fehlt.'}, status=status.HTTP_400_BAD_REQUEST)
        mitarbeiter = getattr(request.user, 'mitarbeiter_profil', None)
        protokoll = sammeleinladung_service.ausfuehren(
            objekt, mitarbeiter, ids, erneut=bool(request.data.get('erneut')))
        return Response(_protokoll_dict(protokoll), status=status.HTTP_202_ACCEPTED)


class SammeleinladungDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, protokoll_id):
        protokoll = get_object_or_404(
            PortalSammeleinladung.objects.select_related('erstellt_von__user'), pk=protokoll_id)
        return Response(_protokoll_dict(protokoll))
