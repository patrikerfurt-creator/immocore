"""
Interner Bereich: Postkopien-Listen und Werbe-Export (Mitarbeiter-JWT).

Keine Geschäftslogik: ``postkopie_csv`` und ``werbe_export_service``.
"""
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import WerbeExport
from .services import postkopie_csv, werbe_export_service
from .services.postkopie_csv import ListenFehler
from .services.werbe_export_service import WerbeExportFehler


def _csv_antwort(daten: bytes, dateiname: str) -> HttpResponse:
    antwort = HttpResponse(daten, content_type='text/csv; charset=utf-8')
    antwort['Content-Disposition'] = f'attachment; filename="{dateiname}"'
    return antwort


def _fehler(exc) -> Response:
    return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)


def _auswahl(request) -> dict:
    return {schluessel: request.query_params.get(schluessel) or None
            for schluessel in ('serienlauf', 'ev', 'monat')}


class PostkopienListeView(APIView):
    """``GET /api/v1/portal-verwaltung/postkopien/?serienlauf=<uuid>|ev=<uuid>|monat=YYYY-MM``

    Antwort ``{'zeilen': [...], 'summe': {...}}``; genau ein Filter ist Pflicht.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            return Response(postkopie_csv.liste_fuer(**_auswahl(request)))
        except ListenFehler as exc:
            return _fehler(exc)


class PostkopienCsvView(APIView):
    """``GET /api/v1/portal-verwaltung/postkopien/csv/`` (gleiche Filter, CSV-Download)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        auswahl = _auswahl(request)
        try:
            daten = postkopie_csv.erzeuge_csv(**auswahl)
        except ListenFehler as exc:
            return _fehler(exc)
        return _csv_antwort(daten, postkopie_csv.dateiname(**auswahl))


def _export_json(export: WerbeExport) -> dict:
    return {
        'id': str(export.pk), 'zeitpunkt': export.zeitpunkt, 'firma': export.firma,
        'anzahl_neu': export.anzahl_neu, 'anzahl_widerrufen': export.anzahl_widerrufen,
        'erstellt_von': export.erstellt_von.get_username(),
        'csv_url': f'/api/v1/portal-verwaltung/werbe-export/{export.pk}/csv/',
    }


class WerbeExportListeView(APIView):
    """``GET`` Liste der Exporte (``?firma=``), ``POST`` neuer Export (Body ``firma``,
    Standard ``maurer``); Antwort 201 mit Metadaten und ``csv_url``."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        exporte = WerbeExport.objects.select_related('erstellt_von')
        firma = request.query_params.get('firma')
        if firma:
            exporte = exporte.filter(firma=firma)
        return Response([_export_json(e) for e in exporte])

    def post(self, request):
        try:
            export = werbe_export_service.erstelle_export(
                request.data.get('firma') or WerbeExport.FIRMA_MAURER, request.user)
        except WerbeExportFehler as exc:
            return _fehler(exc)
        return Response(_export_json(export), status=status.HTTP_201_CREATED)


class WerbeExportCsvView(APIView):
    """``GET .../werbe-export/<id>/csv/``: reproduzierbar aus den protokollierten Zeilen."""

    permission_classes = [IsAuthenticated]

    def get(self, request, export_id):
        export = get_object_or_404(WerbeExport, pk=export_id)
        return _csv_antwort(werbe_export_service.csv_fuer_export(export),
                            werbe_export_service.dateiname_export(export))


class WerbeGesamtlisteView(APIView):
    """``GET .../werbe-export/gesamtliste/?firma=maurer|demme`` (Standard maurer)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        firma = request.query_params.get('firma') or WerbeExport.FIRMA_MAURER
        try:
            daten = werbe_export_service.gesamtliste(firma)
        except WerbeExportFehler as exc:
            return _fehler(exc)
        return _csv_antwort(daten, werbe_export_service.dateiname_gesamtliste(firma))
