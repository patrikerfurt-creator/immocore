"""
BK-Abrechnung Mieter ZH/SEV (Phase 6b-1) - REST, duenner Layer ueber ``services/bk_abrechnung_service``. KEINE eigene Fachlogik. Bucht nichts.

GET    /objekte/<id>/bk-abrechnungen/              Abrechnungen des Objekts
POST   /objekte/<id>/bk-abrechnungen/              anlegen {zeitraum_von?, zeitraum_bis?, wirtschaftsjahr?} (201; Monatserster bis Monatsletzter; 409 bei aktiver Abrechnung)
GET    /bk/abrechnungen/                           Liste (Query: objekt, status)
GET    /bk/abrechnungen/<id>/                      Kopf, Kostenpositionen, Nutzungsabschnitte, Hindernisse/Warnungen
DELETE /bk/abrechnungen/<id>/                      loeschen (nur Status entwurf)
POST   /bk/abrechnungen/<id>/ermittle-kosten/      Kostenpositionen aus den Buchungen neu ermitteln (entwurf|berechnet)
POST   /bk/abrechnungen/<id>/ermittle-abschnitte/  Nutzungsabschnitte neu ermitteln (entwurf|berechnet)
POST   /bk/abrechnungen/<id>/kostenpositionen/     manuelle/externe Position anlegen (Pflichtbegruendung)
DELETE /bk/abrechnungen/<id>/kostenpositionen/<position_id>/   Position loeschen (entwurf|berechnet)
GET    /bk/abrechnungen/<id>/vorschau/             Berechnung OHNE Speichern (Mieterabrechnungen, Vermieteranteil, Hindernisse, vorschau_hash)
POST   /bk/abrechnungen/<id>/berechne/             berechnen und speichern (entwurf|berechnet -> berechnet; 400 mit Liste bei Hindernissen)
POST   /bk/abrechnungen/<id>/pruefen/              berechnet -> geprueft (409, wenn die Zahlen veraltet sind: neu berechnen)
POST   /bk/abrechnungen/<id>/pruefung-zuruecknehmen/   geprueft -> berechnet
POST   /bk/abrechnungen/<id>/zuruecksetzen/        berechnet|geprueft -> entwurf (verwirft die Mieterabrechnungen; Weg aus der Vertragssperre; 409 sonst)
POST   /bk/abrechnungen/<id>/kostenpositionen/<position_id>/externe-verteilung/   Messdienst-Betraege je Vertrag {verteilung, begruendung}
POST   /bk/abrechnungen/<id>/altsystem-vorauszahlung/  {mietvertrag, netto, ust, begruendung}

Fehler: 400 (Validierung; Hindernisse beim Berechnen mit ``hindernisse``-Liste), 404, 409 (aktive Abrechnung vorhanden, Abrechnung ab 'verbucht'
gesperrt, falscher Status, veraltete Zahlen beim Pruefen; bei veralteten/nie ermittelten Kosten zusaetzlich ``code`` = kosten_veraltet|kosten_nicht_ermittelt). Berechtigung wie bei
Mietkaution/BK-Stammdaten: nur ``IsAuthenticated``. Berechnen/Entwurf laufen immer (kein Schalter); NICHTS hier bucht.
"""
from django.core.exceptions import ValidationError as DjVE
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.objekte.models import Objekt

from .models import MietBKAbrechnung
from .serializers_bk_abrechnung import (
    BKAbrechnungAnlegenSerializer, BKAbrechnungDetailSerializer, BKAbrechnungListeSerializer, BKAltsystemVorauszahlungSerializer,
    BKExterneVerteilungSerializer, BKKostenpositionEingabeSerializer, BKKostenpositionSerializer,
)
from .services import bk_abrechnung_service as service
from .services import bk_berechnung_service as berechnung
from .services import bk_vorauszahlung_service as vorauszahlung
from .views import _miet_fehlertext, _miet_uuid


def _fehler(exc):
    """409 bei Zustandskonflikt, sonst 400; Meldung als {'error': ...}; bei Hindernissen zusaetzlich die Liste ``hindernisse``."""
    code = status.HTTP_409_CONFLICT if isinstance(exc, service.BKAbrechnungKonflikt) else status.HTTP_400_BAD_REQUEST
    daten = {'error': _miet_fehlertext(exc)}
    if isinstance(exc, berechnung.BKAbrechnungHindernisse):
        daten['hindernisse'] = berechnung._json(exc.hindernisse)
    if getattr(exc, 'fehlercode', None):             # BKAbrechnungVeraltet/-KostenVeraltet, BKVerbuchungGesperrt
        daten['code'] = exc.fehlercode
    return Response(daten, status=code)


def _detail(abrechnung, http_status=status.HTTP_200_OK):
    frisch = _abrechnungen().get(pk=abrechnung.pk)
    return Response(BKAbrechnungDetailSerializer(frisch).data, status=http_status)


def _abrechnungen():
    return MietBKAbrechnung.objects.select_related('objekt', 'wirtschaftsjahr').prefetch_related(
        'kostenpositionen__kostenart', 'nutzungsabschnitte__einheit', 'nutzungsabschnitte__mietvertrag__mieter',
        'mieterabrechnungen__positionen__kostenposition', 'mieterabrechnungen__mietvertrag__mieter', 'mieterabrechnungen__mietvertrag__einheit',
    )


class ObjektBKAbrechnungenView(APIView):
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _objekt(pk):
        return Objekt.objects.filter(pk=_miet_uuid(pk, 'id')).first()

    def get(self, request, pk):
        objekt = self._objekt(pk)
        if objekt is None:
            return Response({'error': 'Objekt nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        qs = _abrechnungen().filter(objekt=objekt)
        return Response(BKAbrechnungListeSerializer(qs, many=True).data)

    def post(self, request, pk):
        objekt = self._objekt(pk)
        if objekt is None:
            return Response({'error': 'Objekt nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        eingabe = BKAbrechnungAnlegenSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        daten = eingabe.validated_data
        try:
            abrechnung = service.lege_abrechnung_an(
                objekt, daten.get('zeitraum_von'), daten.get('zeitraum_bis'), request.user, wirtschaftsjahr=daten.get('wirtschaftsjahr'),
            )
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung, status.HTTP_201_CREATED)


class BKAbrechnungViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        qs = _abrechnungen()
        objekt = self.request.query_params.get('objekt')
        if objekt:
            qs = qs.filter(objekt_id=_miet_uuid(objekt, 'objekt'))
        status_wert = self.request.query_params.get('status')
        if status_wert:
            qs = qs.filter(status=status_wert)
        return qs

    def get_serializer_class(self):
        return BKAbrechnungListeSerializer if self.action == 'list' else BKAbrechnungDetailSerializer

    def destroy(self, request, *args, **kwargs):
        abrechnung = self.get_object()
        try:
            service.loesche_abrechnung(abrechnung)
        except DjVE as exc:
            return _fehler(exc)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'], url_path='ermittle-kosten')
    def ermittle_kosten(self, request, pk=None):
        abrechnung = self.get_object()
        try:
            service.ermittle_kosten(abrechnung, request.user)
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung)

    @action(detail=True, methods=['post'], url_path='ermittle-abschnitte')
    def ermittle_abschnitte(self, request, pk=None):
        abrechnung = self.get_object()
        try:
            service.speichere_nutzungsabschnitte(abrechnung)
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung)

    @action(detail=True, methods=['post', 'delete'], url_path='kostenpositionen')
    def kostenpositionen(self, request, pk=None):
        """POST: manuelle/externe Position anlegen. DELETE (Position per ``?id=`` oder Body ``id``): siehe auch ``kostenposition_loeschen``."""
        abrechnung = self.get_object()
        if request.method == 'DELETE':
            return self._loesche(abrechnung, request.query_params.get('id') or request.data.get('id'))
        try:
            service.pruefe_bk_aenderbar(abrechnung)
        except DjVE as exc:
            return _fehler(exc)
        eingabe = BKKostenpositionEingabeSerializer(data=request.data, context={'abrechnung': abrechnung})
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        try:
            position = service.lege_kostenposition_manuell_an(
                abrechnung, d['kostenart'], d['kontonummer'], d['bezeichnung'], d['betrag_netto'], d['ust_beleg'], d['schluessel'],
                d['begruendung'], d['quelle'], request.user,
            )
        except DjVE as exc:
            return _fehler(exc)
        return Response(BKKostenpositionSerializer(position).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['delete'], url_path=r'kostenpositionen/(?P<position_id>[^/.]+)')
    def kostenposition_loeschen(self, request, pk=None, position_id=None):
        return self._loesche(self.get_object(), position_id)

    @staticmethod
    def _loesche(abrechnung, position_id):
        if not position_id:
            return Response({'error': 'id der Kostenposition erforderlich.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            service.loesche_kostenposition(abrechnung, _miet_uuid(position_id, 'id'))
        except DjVE as exc:
            return _fehler(exc)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['get'], url_path='vorschau')
    def vorschau(self, request, pk=None):
        """Berechnung ohne Speichern; liefert auch bei Hindernissen das Erreichbare (``berechenbar`` zeigt, ob Berechnen moeglich waere)."""
        return Response(berechnung.vorschau(self.get_object()))

    @action(detail=True, methods=['post'], url_path='berechne')
    def berechne(self, request, pk=None):
        abrechnung = self.get_object()
        try:
            berechnung.berechne(abrechnung, request.user)
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung)

    @action(detail=True, methods=['post'], url_path='pruefen')
    def pruefen(self, request, pk=None):
        abrechnung = self.get_object()
        try:
            berechnung.pruefe_abrechnung(abrechnung, request.user)
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung)

    @action(detail=True, methods=['post'], url_path='zuruecksetzen')
    def zuruecksetzen(self, request, pk=None):
        abrechnung = self.get_object()
        try:
            berechnung.setze_zurueck(abrechnung, request.user)
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung)

    @action(detail=True, methods=['post'], url_path='pruefung-zuruecknehmen')
    def pruefung_zuruecknehmen(self, request, pk=None):
        abrechnung = self.get_object()
        try:
            berechnung.nehme_pruefung_zurueck(abrechnung, request.user)
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung)

    @action(detail=True, methods=['post'], url_path=r'kostenpositionen/(?P<position_id>[^/.]+)/externe-verteilung')
    def externe_verteilung(self, request, pk=None, position_id=None):
        abrechnung = self.get_object()
        position = abrechnung.kostenpositionen.filter(pk=_miet_uuid(position_id, 'id')).first()
        if position is None:
            return Response({'error': 'Kostenposition nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        eingabe = BKExterneVerteilungSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        try:
            berechnung.setze_externe_verteilung(position, eingabe.validated_data['verteilung'], request.user, eingabe.validated_data['begruendung'])
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung)

    @action(detail=True, methods=['post'], url_path='altsystem-vorauszahlung')
    def altsystem_vorauszahlung(self, request, pk=None):
        abrechnung = self.get_object()
        eingabe = BKAltsystemVorauszahlungSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        try:
            vorauszahlung.setze_altsystem_vorauszahlung(d['mietvertrag'], d['netto'], d['ust'], d['begruendung'], request.user, abrechnung=abrechnung)
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung)
