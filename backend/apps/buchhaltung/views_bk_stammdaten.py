"""
BK-Stammdaten ZH/SEV (Phase 6a) - REST, dünner Layer über ``services/bk_stammdaten_service``. KEINE eigene Fachlogik.

GET    /bk/kostenarten/                         Kostenarten (BetrKV § 2 + Gewerbe-Zusatzarten), nur lesend (Query: aktiv=1)
GET    /bk/kostenzuordnungen/                   Liste (Query: objekt)
POST   /bk/kostenzuordnungen/                   anlegen; PATCH/PUT ändern; DELETE löschen (6a: keine Abrechnung vorhanden)
GET    /objekte/<id>/bk-stammdaten/             Objektfelder, Zuordnungen, offene Vorschläge (Vorbelegung), Hindernisse
POST   /objekte/<id>/bk-stammdaten/uebernehme-vorbelegung/   {gueltig_ab?}: legt Vorschläge an, überschreibt nie (201/200)

Fehler: 400 (Validierung, WEG-Objekt), 404 (Objekt). Berechtigung wie bei Mietkaution/Auto-Buchung: nur ``IsAuthenticated``.
Es wird nichts berechnet und nichts gebucht.
"""
from datetime import date

from django.core.exceptions import ValidationError as DjVE
from django.db import IntegrityError, transaction
from rest_framework import serializers, status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.objekte.models import Objekt

from .models import BKKostenart, BKKostenzuordnung
from .serializers_bk_stammdaten import BKKostenartSerializer, BKKostenzuordnungSerializer
from .services import bk_stammdaten_service as service
from .views import _miet_fehlertext, _miet_uuid


class BKKostenartViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = BKKostenartSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        qs = BKKostenart.objects.all()
        if self.request.query_params.get('aktiv') in ('1', 'true'):
            qs = qs.filter(aktiv=True)
        return qs


class BKKostenzuordnungViewSet(viewsets.ModelViewSet):
    serializer_class = BKKostenzuordnungSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        qs = BKKostenzuordnung.objects.select_related('kostenart', 'verteilerschluessel')
        objekt = self.request.query_params.get('objekt')
        if objekt:
            qs = qs.filter(objekt_id=_miet_uuid(objekt, 'objekt'))
        return qs

    def perform_create(self, serializer):
        self._speichern(serializer, erstellt_von=self.request.user)

    def perform_update(self, serializer):
        self._speichern(serializer)

    @staticmethod
    def _speichern(serializer, **extra):
        """Speichern; eine parallel angelegte gleiche Zuordnung (Unique-Verletzung) wird zu 400 statt 500."""
        try:
            with transaction.atomic():
                serializer.save(**extra)
        except IntegrityError:
            raise serializers.ValidationError({
                'kontonummer': ['Für dieses Konto gibt es ab diesem Datum bereits eine Zuordnung (eventuell gerade eben von jemand anderem '
                                'angelegt). Bitte die Seite neu laden.'],
            })


def _objekt_oder_none(pk):
    return Objekt.objects.filter(pk=_miet_uuid(pk, 'id')).first()


def _nicht_gefunden():
    return Response({'error': 'Objekt nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)


class ObjektBKStammdatenView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        objekt = _objekt_oder_none(pk)
        if objekt is None:
            return _nicht_gefunden()
        try:
            daten = service.bk_stammdaten(objekt)
        except DjVE as exc:
            return Response({'error': _miet_fehlertext(exc)}, status=status.HTTP_400_BAD_REQUEST)
        daten['zuordnungen'] = BKKostenzuordnungSerializer(daten['zuordnungen'], many=True).data
        return Response(daten)


class ObjektBKVorbelegungView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        objekt = _objekt_oder_none(pk)
        if objekt is None:
            return _nicht_gefunden()
        gueltig_ab = None
        roh = request.data.get('gueltig_ab')
        if roh:
            try:
                gueltig_ab = date.fromisoformat(str(roh))
            except ValueError:
                return Response({'error': 'gueltig_ab: ungültiges Datum (JJJJ-MM-TT).'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            ergebnis = service.uebernehme_vorbelegung(objekt, request.user, gueltig_ab)
        except DjVE as exc:
            return Response({'error': _miet_fehlertext(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ergebnis, status=status.HTTP_201_CREATED if ergebnis['angelegt'] else status.HTTP_200_OK)
