"""
Kontext und Eigentümerdaten im Portal (Architektur 10.1/10.2).

Beide Endpunkte gelten für beide Rollen: beim Eigentümer (Typ 100) ist die
Liste der Vertretenen die Person selbst, beim Zustellungsbevollmächtigten
(Typ 500) sind es die von ihm vertretenen Eigentümer. Die ID in der URL wird
nur gegen diese Liste aufgelöst, eine fremde ID ergibt 404.
"""
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth import IstPortalNutzer, PortalSessionAuthentication
from .serializers import EigentuemerDatenSerializer, KontaktAenderungSerializer
from .services import stammdaten_service, zugang_service


class KontextView(APIView):
    """``GET /api/v1/portal/kontext/`` → ``{rolle, name, vertretene: [{id, name, personennummer}]}``.

    Von der Einwilligungs-Sperre ausgenommen: die Willkommen-Seite braucht
    Rolle und Namen der Vertretenen für den Text des Bevollmächtigten.
    """

    einwilligung_frei = True
    authentication_classes = [PortalSessionAuthentication]
    permission_classes = [IstPortalNutzer]

    def get(self, request):
        zugang = request.portal_zugang
        return Response({
            'rolle': zugang_service.rolle_von(zugang),
            'name': zugang.person.name,
            'vertretene': zugang_service.vertretene_kurz(zugang),
        })


class EigentuemerView(APIView):
    """``GET`` / ``PATCH /api/v1/portal/eigentuemer/<uuid>/``

    PATCH ändert Anschrift und Telefon des Eigentümers (Body wie
    ``meine-daten``); jede Änderung wird mit dem handelnden Zugang protokolliert.
    """

    authentication_classes = [PortalSessionAuthentication]
    permission_classes = [IstPortalNutzer]

    def get(self, request, eigentuemer_id):
        person = zugang_service.eigentuemer_einzeln(request.portal_zugang, eigentuemer_id)
        return Response(EigentuemerDatenSerializer(
            stammdaten_service.eigentuemer_daten_dict(person)).data)

    def patch(self, request, eigentuemer_id):
        person = zugang_service.eigentuemer_einzeln(request.portal_zugang, eigentuemer_id)
        serializer = KontaktAenderungSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        stammdaten_service.aktualisiere_kontakt(
            request.portal_zugang, serializer.validated_data, person=person)
        person.refresh_from_db()
        return Response(EigentuemerDatenSerializer(
            stammdaten_service.eigentuemer_daten_dict(person)).data)
