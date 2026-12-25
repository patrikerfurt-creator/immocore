import logging
import mimetypes
from uuid import UUID

from django.db.models import Q, ProtectedError
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.http import FileResponse, HttpResponse
from .models import Dokument
from .serializers import DokumentSerializer
from .services import upload_analyse_service
from .services.beleg_service import dokument_pfad, loeschsperre_grund

logger = logging.getLogger(__name__)


class DokumentViewSet(viewsets.ModelViewSet):
    serializer_class = DokumentSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['titel', 'dateiname', 'beschreibung', 'kategorie']
    ordering_fields = [
        'hochgeladen_am', 'dateiname', 'kategorie',
        'rechnung__rechnungsdatum', 'rechnung__betrag_brutto',
    ]
    ordering = ['-hochgeladen_am']

    def get_queryset(self):
        # select_related('rechnung', 'rechnung__kreditor') vermeidet N+1-Queries für die
        # Rechnungsanreicherung im DokumentSerializer (Belegübersicht-Anreicherung v1.0).
        qs = Dokument.objects.select_related(
            'objekt', 'einheit', 'hochgeladen_von', 'rechnung', 'rechnung__kreditor',
        )
        objekt_id = self.request.query_params.get('objekt')
        einheit_id = self.request.query_params.get('einheit')
        kategorie = self.request.query_params.get('kategorie')
        person_id = self.request.query_params.get('person')
        if person_id:
            try:
                qs = qs.fuer_person(UUID(person_id))
            except ValueError:
                qs = qs.none()
        if objekt_id:
            # fuer_objekt() akzeptiert auch eine reine PK (Django löst FK-Vergleiche
            # gegen einen Roh-Wert genauso auf wie gegen eine Modell-Instanz).
            qs = qs.fuer_objekt(objekt_id)
        if einheit_id:
            qs = qs.fuer_einheit(einheit_id)
        if kategorie:
            qs = qs.filter(kategorie=kategorie)
        p = self.request.query_params
        if p.get('register'):
            if p['register'] == 'ohne':
                qs = qs.filter(register__isnull=True)
            else:
                # Mit Unterregistern: "16" findet auch "16/A".
                qs = qs.filter(Q(register=p['register'])
                               | Q(register__eltern=p['register']))
        if p.get('dokument_typ'):
            qs = qs.filter(dokument_typ=p['dokument_typ'])
        if p.get('jahr', '').isdigit():
            jahr = int(p['jahr'])
            qs = qs.filter(Q(dokument_datum__year=jahr)
                           | Q(dokument_datum__isnull=True, hochgeladen_am__year=jahr))
        if p.get('person'):
            qs = qs.fuer_person(p['person'])
        if p.get('vorgang'):
            qs = qs.filter(vorgang=p['vorgang'])
        return qs

    def create(self, request, *args, **kwargs):
        # ``dateiname`` ist ein eigenes Pflichtfeld (die Bruecke zur Datei im
        # Archivordner). Die Upload-Maske schickt nur die Datei — fehlt der
        # Name, aus der hochgeladenen Datei ableiten, statt mit 400 abzuweisen.
        if not request.data.get('dateiname') and request.FILES.get('datei') is not None:
            data = request.data.copy()
            data['dateiname'] = request.FILES['datei'].name
            serializer = self.get_serializer(data=data)
            serializer.is_valid(raise_exception=True)
            self.perform_create(serializer)
            headers = self.get_success_headers(serializer.data)
            return Response(serializer.data, status=status.HTTP_201_CREATED,
                            headers=headers)
        return super().create(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if instance.revisionssicher:
            return Response(
                {'error': 'Revisionssicheres Dokument darf nicht gelöscht werden (GoBD).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # loeschsperre_grund() bewertet ab hier nur noch die Rechnungs-Verknüpfung
        # (revisionssicher wurde oben bereits ausgeschlossen) — einzige Entscheidungs-
        # quelle, dieselbe wie im DokumentSerializer (Nachtrag v1.1).
        grund = loeschsperre_grund(instance)
        if grund is not None:
            return Response({'error': grund}, status=status.HTTP_400_BAD_REQUEST)
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            # Sicherheitsnetz für Referenzen, die oben nicht explizit geprüft werden.
            return Response(
                {'error': 'Dokument kann nicht gelöscht werden: es wird an anderer Stelle referenziert.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

    @action(detail=False, methods=['post'], url_path='upload-vorschlag')
    def upload_vorschlag(self, request):
        """``POST /api/v1/dokumente/upload-vorschlag/`` (multipart)

        Analysiert eine hochgeladene Datei VOR dem Anlegen und schlaegt Kontext
        (Objekt/Einheit/Person) und Aktenregister vor — ohne etwas zu
        speichern. Die Oberflaeche belegt damit die Auswahlfelder vor; gesetzt
        wird erst beim bestaetigten Upload ueber ``POST /dokumente/``.

        Die KI-Stufen kosten pro Aufruf; deshalb bewusst ein eigener Endpunkt,
        den die Maske genau einmal pro Datei aufruft, statt sie in jede
        Dokumentliste einzurechnen.
        """
        datei = request.FILES.get('datei')
        if datei is None:
            return Response({'error': 'Keine Datei übergeben (Feld "datei").'},
                            status=status.HTTP_400_BAD_REQUEST)
        beschreibung = request.data.get('beschreibung', '') or ''
        dokument_typ = request.data.get('dokument_typ', 'sonstiges') or 'sonstiges'
        try:
            ergebnis = upload_analyse_service.analysiere(
                datei, datei.name, beschreibung, dokument_typ)
        except Exception:
            logger.exception('Upload-Analyse für %s fehlgeschlagen.', datei.name)
            return Response(
                {'error': 'Die Datei konnte nicht analysiert werden. Du kannst '
                          'Objekt und Register manuell wählen und normal hochladen.'},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        return Response(ergebnis)

    @action(detail=True, methods=['get'], url_path='datei')
    def datei(self, request, pk=None):
        """Liefert die Dokumentdatei über die zentrale Pfadauflösung (beleg_service.dokument_pfad)."""
        dokument = self.get_object()
        pfad = dokument_pfad(dokument)
        if not pfad.exists():
            return Response({'error': 'Datei nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)
        content_type, _ = mimetypes.guess_type(str(pfad))
        return FileResponse(open(pfad, 'rb'), content_type=content_type or 'application/octet-stream')

    @action(detail=True, methods=['get'], url_path='mail-vorschau')
    def mail_vorschau(self, request, pk=None):
        """Lesbare Textvorschau einer abgelegten Mail (.eml/.msg).

        Browser stellen das Outlook-Format nicht dar, sondern laden es nur
        herunter. Hier wird die Mail stattdessen aus der Originaldatei
        gerendert — ohne eine zweite Datei anzulegen.

        Der Inhalt stammt von aussen und wird deshalb ausschliesslich
        HTML-escaped ausgegeben (siehe ``mail_vorschau_service``); die
        CSP-Header sind die zweite Verteidigungslinie gegen XSS.
        """
        from apps.vorgaenge.services import mail_vorschau_service

        dokument = self.get_object()
        if not mail_vorschau_service.ist_mail_dokument(dokument):
            return Response(
                {'error': 'Dieses Dokument ist keine E-Mail — die Vorschau '
                          'gibt es nur für .eml- und .msg-Dateien.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        pfad = dokument_pfad(dokument)
        if not pfad.exists():
            return Response({'error': 'Datei nicht gefunden'}, status=status.HTTP_404_NOT_FOUND)

        try:
            inhalt = mail_vorschau_service.baue_vorschau(
                pfad, dokument.dateiname,
                kompakt=request.query_params.get('kompakt') in ('1', 'true'),
            )
        except Exception:
            logger.exception('Mail-Vorschau fuer Dokument %s fehlgeschlagen.', dokument.pk)
            return Response(
                {'error': 'Die Mail konnte nicht gelesen werden. Die '
                          'Originaldatei steht weiterhin zum Download bereit.'},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        antwort = HttpResponse(inhalt, content_type='text/html; charset=utf-8')
        antwort['Content-Security-Policy'] = mail_vorschau_service.CSP
        antwort['X-Content-Type-Options'] = 'nosniff'
        # Kein Caching: der Inhalt ist personenbezogen.
        antwort['Cache-Control'] = 'no-store'
        return antwort
