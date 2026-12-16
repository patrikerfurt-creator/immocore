"""
Vorsteuer-Jahresausgleich ZH/SEV (Stufe 5c-4c) — REST, duenner Layer ueber ``vorsteuer_ausgleich_service``. KEINE eigene Fachlogik.

GET  /vorsteuer-ausgleiche/                       Liste inkl. stornierter; Query: objekt, jahr, status; absteigend nach Jahr/erstellt
GET  /vorsteuer-ausgleiche/<id>/                  Detail: Positionen (Nebenbuch), Buchungen (Berichtigungsbeine/Gegenbuchungen), ergebnis
GET  /vorsteuer-ausgleiche/vorschau/?objekt=&jahr=
                                                  200 mit Berechnung, vorschau_hash, Buendel, Hindernisse/Hinweise, verbuchbar (schreibt nichts)
POST /vorsteuer-ausgleiche/verbuchen/             {objekt, jahr, vorschau_hash} -> 201 (Detail)
POST /vorsteuer-ausgleiche/<id>/stornieren/       {grund} (Pflicht) -> 200 (Detail)
Fehler: 400 {'error': Meldung} (Parameter, Voraussetzung, Hindernis, E5/Wirtschaftsjahr/Folgejahr-Sperre), 409 (aktiver Ausgleich
vorhanden, Vorschau veraltet, bereits storniert), 404. Nicht an ``VORSTEUER_ANTEILIG_AKTIV`` gebunden (der Ausgleich muss nach dem
Abschalten des Flags moeglich bleiben). Berechtigung wie die UStVA-Endpunkte: nur ``IsAuthenticated``, kein Objekt-Scoping (bekannte Luecke).
"""
from django.core.exceptions import ValidationError as DjVE
from django.db.models import Count
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .serializers import VorsteuerAusgleichDetailSerializer, VorsteuerAusgleichListSerializer
from .services import vorsteuer_ausgleich_service as service
from .views import _dezimal_als_text, _miet_fehlertext, _miet_grund, _miet_objekt, _miet_uuid
from .views_vorsteuer_schluessel import _jahr


class VorsteuerAusgleichViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _queryset():
        from .models import VorsteuerAusgleich
        return VorsteuerAusgleich.objects.select_related('objekt', 'erstellt_von', 'storniert_von').annotate(
            anzahl_positionen=Count('positionen'),
        )

    @staticmethod
    def _fehlerantwort(exc):
        """409 bei Zustandskonflikt, sonst 400; Meldung als {'error': ...}."""
        code = (
            status.HTTP_409_CONFLICT if isinstance(exc, service.VorsteuerAusgleichKonflikt)
            else status.HTTP_400_BAD_REQUEST
        )
        return Response({'error': _miet_fehlertext(exc)}, status=code)

    def _detail(self, pk):
        return _dezimal_als_text(VorsteuerAusgleichDetailSerializer(self._queryset().get(pk=pk)).data)

    def list(self, request):
        qs = self._queryset()
        params = request.query_params
        if v := params.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(v, 'objekt'))
        if v := params.get('jahr'):
            qs = qs.filter(jahr=_jahr(v))
        if v := params.get('status'):
            if v not in ('verbucht', 'storniert'):
                raise DRFValidationError({'error': 'status muss verbucht oder storniert sein.'})
            qs = qs.filter(status=v)
        daten = VorsteuerAusgleichListSerializer(qs.order_by('-jahr', '-erstellt_am'), many=True).data
        return Response(_dezimal_als_text(daten))

    def retrieve(self, request, pk=None):
        ausgleich = self._queryset().filter(pk=_miet_uuid(pk, 'id')).first()
        if ausgleich is None:
            return Response({'error': 'Vorsteuer-Jahresausgleich nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(_dezimal_als_text(VorsteuerAusgleichDetailSerializer(ausgleich).data))

    @action(detail=False, methods=['get'], url_path='vorschau')
    def vorschau(self, request):
        """Vorschau fuer Objekt/Jahr (schreibt nichts). Hindernisse stehen als Liste in der 200-Antwort."""
        params = request.query_params
        objekt = _miet_objekt({'objekt': params.get('objekt') or params.get('objekt_id')})
        jahr = _jahr(params.get('jahr'))
        try:
            ergebnis = service.vorschau(objekt, jahr)
        except DjVE as e:
            return self._fehlerantwort(e)
        return Response(_dezimal_als_text(ergebnis.als_dict()))

    @action(detail=False, methods=['post'], url_path='verbuchen')
    def verbuchen(self, request):
        """Jahresausgleich verbuchen (201). Body: {objekt, jahr, vorschau_hash}."""
        data = request.data
        objekt = _miet_objekt(data)
        jahr = _jahr(data.get('jahr'))
        vorschau_hash = data.get('vorschau_hash')
        if not isinstance(vorschau_hash, str) or not vorschau_hash.strip():
            raise DRFValidationError({'error': 'vorschau_hash erforderlich (zuerst die Vorschau abrufen).'})
        try:
            ausgleich = service.verbuche_ausgleich(objekt, jahr, vorschau_hash.strip(), request.user)
        except DjVE as e:                                 # auch UStZeitraumGesperrt (E5) -> 400
            return self._fehlerantwort(e)
        return Response(self._detail(ausgleich.pk), status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        """Verbuchten Ausgleich stornieren. Body: {grund} (Pflicht)."""
        ausgleich = self._queryset().filter(pk=_miet_uuid(pk, 'id')).first()
        if ausgleich is None:
            return Response({'error': 'Vorsteuer-Jahresausgleich nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        grund = _miet_grund(request.data)
        try:
            service.storniere_ausgleich(ausgleich, grund, request.user)
        except DjVE as e:
            return self._fehlerantwort(e)
        return Response(self._detail(ausgleich.pk))
