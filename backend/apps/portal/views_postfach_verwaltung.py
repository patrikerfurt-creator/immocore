"""
Interner Bereich: Portal-Zustellungen und Porto-Staffel (Mitarbeiter-JWT).

Liegt wie ``views_verwaltung`` unter ``/portal-verwaltung/``; ein Portal-Token
erreicht diese Endpunkte nicht. Keine Geschäftslogik: ``postfach_service``.
"""
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.dokumente.models import Dokument
from apps.personen.models import Person
from .models import PortalZustellung, PortoStaffel
from .serializers_postfach import (
    BereitstellenSerializer,
    PortoStaffelKopierenSerializer,
    PortoStaffelSerializer,
    ZurueckziehenSerializer,
    ZustellungVerwaltungSerializer,
)
from .services import postfach_service
from .services.postfach_service import PostfachFehler


def _wahr(wert) -> bool:
    return str(wert or '').strip().lower() in ('1', 'true', 'ja', 'yes')


def _fehler(exc) -> Response:
    return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class PortalZustellungViewSet(viewsets.ReadOnlyModelViewSet):
    """``/api/v1/portal-verwaltung/zustellungen/``

    Filter: ``person``, ``schreiben``, ``serienlauf``, ``ev``, ``nicht_abgerufen=true``,
    ``benachrichtigung_fehlgeschlagen=true``. Reine Liste ohne Pagination.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = ZustellungVerwaltungSerializer
    pagination_class = None

    def get_queryset(self):
        qs = (
            PortalZustellung.objects
            .select_related('person', 'zugang__person', 'objekt', 'einheit', 'einheit__objekt',
                            'porto_stufe', 'zurueckgezogen_von')
            .prefetch_related('abrufe')
        )
        params = self.request.query_params
        for feld in ('person', 'schreiben', 'serienlauf', 'ev'):
            if params.get(feld):
                qs = qs.filter(**{f'{feld}_id': params[feld]})
        if _wahr(params.get('nicht_abgerufen')):
            qs = qs.filter(zuerst_abgerufen_am__isnull=True, zurueckgezogen_am__isnull=True,
                           nachgetragen_am__isnull=True)
        if _wahr(params.get('benachrichtigung_fehlgeschlagen')):
            qs = qs.filter(benachrichtigt_am__isnull=True).exclude(benachrichtigung_fehler='')
        return qs

    def _antwort(self, zustellung, code=status.HTTP_200_OK):
        zustellung = self.get_queryset().get(pk=zustellung.pk)
        return Response(ZustellungVerwaltungSerializer(zustellung).data, status=code)

    @action(detail=True, methods=['post'], url_path='zurueckziehen')
    def zurueckziehen(self, request, pk=None):
        """Zieht das Dokument zurück (Pflichtgrund); es bleibt in der Verwaltung sichtbar."""
        eingabe = ZurueckziehenSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        zustellung = self.get_object()
        try:
            postfach_service.zurueckziehen(zustellung, eingabe.validated_data['grund'], request.user)
        except PostfachFehler as exc:
            return _fehler(exc)
        return self._antwort(zustellung)

    @action(detail=True, methods=['post'], url_path='benachrichtigung-wiederholen')
    def benachrichtigung_wiederholen(self, request, pk=None):
        zustellung = self.get_object()
        try:
            postfach_service.wiederhole_benachrichtigung(zustellung)
        except PostfachFehler as exc:
            return _fehler(exc)
        return self._antwort(zustellung)

    @action(detail=False, methods=['post'], url_path='bereitstellen')
    def bereitstellen(self, request):
        """Stellt ein vorhandenes Dokument von Hand bereit (``quelle='manuell'``)."""
        eingabe = BereitstellenSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        person = get_object_or_404(Person, pk=eingabe.validated_data['person_id'])
        dokument = get_object_or_404(Dokument, pk=eingabe.validated_data['dokument_id'])
        try:
            zustellung = postfach_service.bereitstellen_manuell(person, dokument, request.user)
        except PostfachFehler as exc:
            return _fehler(exc)
        return self._antwort(zustellung, status.HTTP_201_CREATED)


class PortoStaffelViewSet(mixins.ListModelMixin, mixins.CreateModelMixin,
                          mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """``/api/v1/portal-verwaltung/porto-staffel/`` (Liste, Anlegen, Löschen nur unbenutzt)."""

    permission_classes = [IsAuthenticated]
    serializer_class = PortoStaffelSerializer
    pagination_class = None
    queryset = PortoStaffel.objects.all()

    def perform_create(self, serializer):
        serializer.save(erstellt_von=self.request.user)

    def destroy(self, request, *args, **kwargs):
        stufe = self.get_object()
        if stufe.zustellungen.exists():
            return Response(
                {'detail': 'Diese Stufe wurde schon für eine Postkopie verwendet und kann '
                           'nicht gelöscht werden.'},
                status=status.HTTP_400_BAD_REQUEST)
        stufe.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=['post'], url_path='kopieren')
    def kopieren(self, request):
        """Kopiert eine Preisliste (alle Stufen mit gleichem ``gueltig_ab``) auf ein neues
        Datum; Standard ist die jüngste Liste. Die Preise werden danach angepasst, indem
        die Liste neu angelegt wird; bestehende Zeilen werden nie geändert."""
        eingabe = PortoStaffelKopierenSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        neu = eingabe.validated_data['gueltig_ab']
        quelle = eingabe.validated_data.get('von_gueltig_ab')
        if quelle is None:
            quelle = (PortoStaffel.objects.order_by('-gueltig_ab')
                      .values_list('gueltig_ab', flat=True).first())
        stufen = list(PortoStaffel.objects.filter(gueltig_ab=quelle).order_by('bis_blatt'))
        if quelle is None or not stufen:
            return Response({'detail': 'Es gibt keine Preisliste zum Kopieren.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if PortoStaffel.objects.filter(gueltig_ab=neu).exists():
            return Response({'detail': 'Für dieses Datum gibt es schon eine Preisliste.'},
                            status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            neue = [
                PortoStaffel.objects.create(
                    bezeichnung=s.bezeichnung, bis_blatt=s.bis_blatt, preis_cent=s.preis_cent,
                    gueltig_ab=neu, erstellt_von=request.user)
                for s in stufen
            ]
        return Response(PortoStaffelSerializer(neue, many=True).data,
                        status=status.HTTP_201_CREATED)
