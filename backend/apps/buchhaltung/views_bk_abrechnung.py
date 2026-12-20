"""
BK-Abrechnung Mieter ZH/SEV (Phase 6b-1/6c-2) - REST, duenner Layer ueber ``services/bk_abrechnung_service``/``bk_verbuchung_service``. KEINE eigene Fachlogik.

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
GET    /bk/abrechnungen/<id>/verbuchungsvorschau/  Buchungszeilen je Mieter, Hindernisse, Warnungen, Schalterstand (?abrechnungsdatum=JJJJ-MM-TT; nur lesend, immer erlaubt)
POST   /bk/abrechnungen/<id>/verbuchen/            geprueft -> verbucht {vorschau_hash, abrechnungsdatum?, frist_ausnahme_begruendung?} (6c-2: Sollstellung/Gutschrift je Mieter;
                                                   400 Hindernisse, 403 Fristausnahme ohne Superuser, 409 schalter_aus|ust_schalter_aus|status|veraltet|kosten_veraltet|
                                                   kosten_nicht_ermittelt|vorversion_inaktiv; idempotent bei gleicher Pruefsumme)
POST   /bk/abrechnungen/<id>/korrektur/            verbucht|versendet -> neue Version als Entwurf (201, Detail der neuen Version; 409 sonst oder bei vorhandener Folgeversion; bucht nichts)
POST   /bk/abrechnungen/<id>/stornieren/           {grund >= 10 Zeichen} storniert die GANZE Kette der neuesten festen Version (409 schalter_aus|ust_schalter_aus|status|offener_nachfolger|
                                                   storno_blockiert + Liste hindernisse bei bezahlten/gemahnten Nachzahlungen bzw. verrechneten Gutschriften)
GET    /bk/mieterabrechnungen/<id>/pdf/            Abrechnungsdokument des Mieters als PDF (Header X-BK-PDF-Art: final = gespeichertes DMS-PDF, entwurf = Wasserzeichen; Entwurf immer, kein Schalter;
                                                   409 Status/dokument_pruefsumme, 400 Hindernisse summe_inkonsistent|ust_bei_steuerfrei)
GET    /bk/abrechnungen/<id>/pdf/                  Sammel-PDF aller Mieterabrechnungen der Version (nur intern, nie im DMS; Header X-BK-PDF-Art)
GET    /bk/abrechnungen/<id>/belegliste/           Belegliste (Herkunft der Kostenpositionen) als PDF-Download; in jedem Status
POST   /bk/abrechnungen/<id>/pdf-erzeugen/         {mieterabrechnung_ids?} finale PDFs revisionssicher im DMS ablegen (idempotent; nur verbucht|versendet; 409 schalter_aus|ust_schalter_aus|status;
                                                   400 Hindernisse vermieter_steuerangaben_fehlen|bankkonto_fehlt|summe_inkonsistent|ust_bei_steuerfrei); Antwort = Detail der Abrechnung
GET    /bk/abrechnungen/<id>/versandvorschau/      Versandvorschau (6d-2, nur lesend, immer erlaubt): je Mieter Kanal, Zustand bereit|vorbereitet|versendet|blockiert, Hindernisse (pdf_fehlt, vorlage_fehlt,
                                                   status_nicht_versandfaehig), Warnungen (anschrift_pruefen_ehemaliger_mieter, mailversand_inaktiv, zugang_vor_frist_unsicher), Schalterstand (?kanal=brief)
POST   /bk/abrechnungen/<id>/versand-vorbereiten/  {mieterabrechnung_ids?, kanal?='brief'} Anschreiben je Mieter anlegen und rendern (Status zur_pruefung); Antwort = Detail der Abrechnung
                                                   (400 Hindernisse pdf_fehlt|Vorlage fehlt|Schreiben nicht erzeugbar, 409 schalter_aus|status|schreiben_offen)
POST   /bk/abrechnungen/<id>/versenden/            {mieterabrechnung_ids?, kanal?='brief'} Anschreiben freigeben und Versand anstossen (202, Detail der Abrechnung; Mail per Celery, Brief ueber den Druckstapel;
                                                   409 schalter_aus|status|schreiben_fehlt); versandweg/versendet_am setzt erst das tatsaechlich versendete Schreiben
POST   /bk/abrechnungen/<id>/zugang-uebernehmen/    {mieterabrechnung_ids} (Pflicht) uebernimmt den Zugangsvorschlag (E-Mail: Versandtag, Brief: +4 Tage; zugang_art *_vermutet), alles oder nichts
                                                   (6d-3; 400 Hindernisse kein_zugang_vorschlag|zugang_vorschlag_in_zukunft, 409 schalter_aus|status); Antwort = Detail der Abrechnung
POST   /bk/mieterabrechnungen/<id>/versand-manuell/  {versandweg, versendet_am, nachweis} Versand ausserhalb des Systems vermerken (6d-3; nur solange versendet_am leer; 400 Datum/pdf_fehlt,
                                                   409 schalter_aus|status|versand_vorhanden|schreiben_offen); Antwort = Detail der Abrechnung
POST   /bk/mieterabrechnungen/<id>/zugang/         {zugang_am, zugang_art (einschreiben|bote|persoenlich|sonstig), nachweis} Zugang erfassen (6d-3; 400 Datum/Nachweis; Aendern eines gesetzten
                                                   Zugangs nur Superuser mit Nachweis >= 10 Zeichen, sonst 403; 409 schalter_aus|status); Antwort = Detail der Abrechnung

Fehler: 400 (Validierung; Hindernisse beim Berechnen mit ``hindernisse``-Liste), 404, 409 (aktive Abrechnung vorhanden, Abrechnung ab 'verbucht'
gesperrt, falscher Status, veraltete Zahlen beim Pruefen; bei veralteten/nie ermittelten Kosten zusaetzlich ``code`` = kosten_veraltet|kosten_nicht_ermittelt). Berechtigung wie bei
Mietkaution/BK-Stammdaten: nur ``IsAuthenticated``. Berechnen/Entwurf/Vorschau laufen immer (kein Schalter); NUR ``verbuchen`` und ``stornieren`` buchen (hinter den Schaltern MIET_BK_ABRECHNUNG_AKTIV/_UST_AKTIV).
"""
from datetime import date

from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjVE
from django.db.models import Prefetch
from django.http import HttpResponse
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.objekte.models import Objekt

from .models import MietBKAbrechnung, MietBKMieterabrechnung
from .serializers_bk_abrechnung import (
    BKAbrechnungAnlegenSerializer, BKAbrechnungDetailSerializer, BKAbrechnungListeSerializer, BKAltsystemVorauszahlungSerializer,
    BKExterneVerteilungSerializer, BKIdsSerializer, BKKostenpositionEingabeSerializer, BKKostenpositionSerializer, BKPdfErzeugenSerializer, BKStornoSerializer,
    BKVerbuchenSerializer, BKVersandManuellSerializer, BKVersandSerializer, BKZugangSerializer,
)
from .services import bk_abrechnung_service as service
from .services import bk_ausgabe_service as ausgabe
from .services import bk_berechnung_service as berechnung
from .services import bk_verbuchung_service as verbuchung
from .services import bk_versand_service as versand
from .services import bk_vorauszahlung_service as vorauszahlung
from .views import _miet_fehlertext, _miet_uuid


def _fehler(exc):
    """409 bei Zustandskonflikt, sonst 400; Meldung als {'error': ...}; bei Hindernissen zusaetzlich die Liste ``hindernisse``."""
    code = status.HTTP_409_CONFLICT if isinstance(exc, service.BKAbrechnungKonflikt) else status.HTTP_400_BAD_REQUEST
    daten = {'error': _miet_fehlertext(exc)}
    if isinstance(exc, berechnung.BKAbrechnungHindernisse) or hasattr(exc, 'hindernisse'):      # auch BKStornoBlockiert (Belege, die den Storno verhindern)
        daten['hindernisse'] = berechnung._json(exc.hindernisse)
    if getattr(exc, 'fehlercode', None):             # BKAbrechnungVeraltet/-KostenVeraltet, BKVerbuchungGesperrt, BKStatusKonflikt, BKOffenerNachfolger, BKStornoBlockiert
        daten['code'] = exc.fehlercode
    return Response(daten, status=code)


def _detail(abrechnung, http_status=status.HTTP_200_OK):
    frisch = _abrechnungen().get(pk=abrechnung.pk)
    return Response(BKAbrechnungDetailSerializer(frisch).data, status=http_status)


def _abrechnungen():
    return MietBKAbrechnung.objects.select_related('objekt', 'wirtschaftsjahr').prefetch_related(
        'kostenpositionen__kostenart', 'nutzungsabschnitte__einheit', 'nutzungsabschnitte__mietvertrag__mieter', 'ersetzt_durch',
        Prefetch('mieterabrechnungen', queryset=MietBKMieterabrechnung.objects.select_related(
            'abrechnung', 'sollstellung', 'gutschrift', 'dokument', 'mietvertrag__mieter', 'mietvertrag__einheit',
        ).prefetch_related('positionen__kostenposition', 'korrespondenz_schreiben')),
    )


def _pdf_antwort(inhalt: bytes, art: str, dateiname: str) -> HttpResponse:
    antwort = HttpResponse(inhalt, content_type='application/pdf')
    antwort['X-BK-PDF-Art'] = art
    antwort['Access-Control-Expose-Headers'] = 'X-BK-PDF-Art, Content-Disposition'
    antwort['Content-Disposition'] = f'inline; filename="{dateiname}"'
    return antwort


class BKMieterabrechnungPdfView(APIView):
    """GET /bk/mieterabrechnungen/<id>/pdf/ - das gespeicherte PDF (final) oder der Entwurf mit Wasserzeichen; nur lesend, ohne Schalter."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        ma = MietBKMieterabrechnung.objects.select_related('abrechnung', 'dokument').filter(pk=_miet_uuid(pk, 'id')).first()
        if ma is None:
            return Response({'error': 'Mieterabrechnung nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        try:
            inhalt, art = ausgabe.pdf_bytes(ma)
        except DjVE as exc:
            return _fehler(exc)
        name = ma.dokument.dateiname if art == 'final' else f'ENTWURF_{ausgabe._dokument_dateiname(ma)}'
        return _pdf_antwort(inhalt, art, name)


class _BKMieterabrechnungSchreibView(APIView):
    """Basis der schreibenden Endpunkte je Mieterabrechnung (6d-3): duenner Layer, die Fachregeln und die Sperre (``pruefe_bk_aktiv``) liegen im Service."""
    permission_classes = [IsAuthenticated]
    eingabe_serializer = None

    def aktion(self, ma, user, daten):
        raise NotImplementedError

    def post(self, request, pk):
        ma = MietBKMieterabrechnung.objects.select_related('abrechnung').filter(pk=_miet_uuid(pk, 'id')).first()
        if ma is None:
            return Response({'error': 'Mieterabrechnung nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        eingabe = self.eingabe_serializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        try:
            self.aktion(ma, request.user, eingabe.validated_data)
        except PermissionDenied as exc:
            return Response({'error': str(exc) or 'Keine Berechtigung.'}, status=status.HTTP_403_FORBIDDEN)
        except DjVE as exc:
            return _fehler(exc)
        return _detail(ma.abrechnung)


class BKMieterabrechnungVersandManuellView(_BKMieterabrechnungSchreibView):
    """POST /bk/mieterabrechnungen/<id>/versand-manuell/ - Versand ausserhalb des Systems vermerken."""
    eingabe_serializer = BKVersandManuellSerializer

    def aktion(self, ma, user, d):
        versand.erfasse_versand_manuell(ma.pk, user, versandweg=d['versandweg'], versendet_am=d['versendet_am'], nachweis=d['nachweis'])


class BKMieterabrechnungZugangView(_BKMieterabrechnungSchreibView):
    """POST /bk/mieterabrechnungen/<id>/zugang/ - Zugang erfassen (403: Aendern eines gesetzten Zugangs ohne Superuser)."""
    eingabe_serializer = BKZugangSerializer

    def aktion(self, ma, user, d):
        versand.erfasse_zugang(ma.pk, user, zugang_am=d['zugang_am'], zugang_art=d['zugang_art'], nachweis=d['nachweis'])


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

    @action(detail=True, methods=['get'], url_path='verbuchungsvorschau')
    def verbuchungsvorschau(self, request, pk=None):
        """Buchungszeilen je Mieter, Hindernisse, Warnungen und Schalterstand (nur lesend, in jedem Status und unabhaengig von den Schaltern).
        Query ``abrechnungsdatum`` (JJJJ-MM-TT, Default heute)."""
        abrechnung = self.get_object()
        datum = None
        roh = request.query_params.get('abrechnungsdatum')
        if roh:
            try:
                datum = date.fromisoformat(roh)
            except ValueError:
                return Response({'error': 'abrechnungsdatum: bitte als JJJJ-MM-TT angeben.'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(verbuchung.verbuchungsvorschau(abrechnung, datum))

    @action(detail=True, methods=['post'], url_path='verbuchen')
    def verbuchen(self, request, pk=None):
        """geprueft -> verbucht: Sollstellung je Nachzahlung, Gutschrift je Erstattung. 400 Hindernisse (``hindernisse``-Liste), 403 Fristausnahme ohne
        Superuser, 409 mit ``code`` (schalter_aus, ust_schalter_aus, status, veraltet, kosten_veraltet, kosten_nicht_ermittelt, vorversion_inaktiv).
        Idempotent: ein zweiter Aufruf mit derselben Pruefsumme liefert die verbuchte Abrechnung."""
        abrechnung = self.get_object()
        eingabe = BKVerbuchenSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        try:
            verbuchung.verbuche_abrechnung(abrechnung.pk, request.user, d['vorschau_hash'], d['abrechnungsdatum'], d['frist_ausnahme_begruendung'])
        except PermissionDenied as exc:
            return Response({'error': str(exc) or 'Keine Berechtigung.'}, status=status.HTTP_403_FORBIDDEN)
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung)

    @action(detail=True, methods=['get'], url_path='pdf')
    def pdf(self, request, pk=None):
        """Sammel-PDF aller Mieterabrechnungen der Version (nur intern, nie im DMS). Header ``X-BK-PDF-Art``: final nur, wenn alle ein gespeichertes Dokument haben."""
        abrechnung = self.get_object()
        try:
            inhalt, art = ausgabe.sammel_pdf(abrechnung)
        except DjVE as exc:
            return _fehler(exc)
        return _pdf_antwort(inhalt, art, f'BK_{abrechnung.objekt.objektnummer}_{abrechnung.zeitraum_bis:%Y}_V{abrechnung.version}_{"Sammel" if art == "final" else "ENTWURF_Sammel"}.pdf')

    @action(detail=True, methods=['get'], url_path='belegliste')
    def belegliste(self, request, pk=None):
        """Belegliste (Herkunft der Kostenpositionen) als PDF; in jedem Status, ohne Schalter, nur zum Herunterladen."""
        abrechnung = self.get_object()
        inhalt = ausgabe.belegliste_pdf(abrechnung)
        return _pdf_antwort(inhalt, 'belegliste', f'BK_{abrechnung.objekt.objektnummer}_{abrechnung.zeitraum_bis:%Y}_V{abrechnung.version}_Belegliste.pdf')

    @action(detail=True, methods=['post'], url_path='pdf-erzeugen')
    def pdf_erzeugen(self, request, pk=None):
        """Finale PDFs revisionssicher im DMS ablegen (alle Mieterabrechnungen oder ``mieterabrechnung_ids``); idempotent. 409 mit ``code`` (schalter_aus, ust_schalter_aus, status),
        400 mit Liste ``hindernisse``. Antwort: Detail der Abrechnung (``mieterabrechnungen[].dokument``)."""
        abrechnung = self.get_object()
        eingabe = BKPdfErzeugenSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        try:
            ausgabe.erzeuge_final_pdfs(abrechnung, request.user, eingabe.validated_data.get('mieterabrechnung_ids'))
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung)

    @action(detail=True, methods=['get'], url_path='versandvorschau')
    def versandvorschau(self, request, pk=None):
        """Versandvorschau (nur lesend, in jedem Status und unabhaengig von den Schaltern). Query ``kanal`` (nur 'brief')."""
        abrechnung = self.get_object()
        try:
            return Response(versand.versandvorschau(abrechnung, request.query_params.get('kanal') or None))
        except DjVE as exc:
            return _fehler(exc)

    @action(detail=True, methods=['post'], url_path='versand-vorbereiten')
    def versand_vorbereiten(self, request, pk=None):
        """Legt je Mieterabrechnung das Anschreiben an (zur_pruefung). 400 mit Liste ``hindernisse``/Meldung, 409 mit ``code`` (schalter_aus, status, schreiben_offen)."""
        abrechnung = self.get_object()
        eingabe = BKVersandSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        try:
            versand.bereite_versand_vor(abrechnung.pk, request.user, ids=d.get('mieterabrechnung_ids'), kanal=d.get('kanal'))
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung)

    @action(detail=True, methods=['post'], url_path='versenden')
    def versenden(self, request, pk=None):
        """Gibt die vorbereiteten Anschreiben frei und stoesst den Versand an (202). 409 mit ``code`` (schalter_aus, status, schreiben_fehlt)."""
        abrechnung = self.get_object()
        eingabe = BKVersandSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        try:
            versand.versende(abrechnung.pk, request.user, ids=d.get('mieterabrechnung_ids'), kanal=d.get('kanal'))
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung, status.HTTP_202_ACCEPTED)

    @action(detail=True, methods=['post'], url_path='zugang-uebernehmen')
    def zugang_uebernehmen(self, request, pk=None):
        """Uebernimmt den Zugangsvorschlag fuer die genannten Mieterabrechnungen (alles oder nichts; nie automatisch). 400 mit Liste ``hindernisse``, 409 mit ``code`` (schalter_aus, status)."""
        abrechnung = self.get_object()
        eingabe = BKIdsSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        try:
            versand.uebernimm_zugang_vorschlag(abrechnung.pk, request.user, eingabe.validated_data['mieterabrechnung_ids'])
        except DjVE as exc:
            return _fehler(exc)
        return _detail(abrechnung)

    @action(detail=True, methods=['post'], url_path='korrektur')
    def korrektur(self, request, pk=None):
        """verbucht|versendet -> neue Version (Korrekturentwurf, 201 mit dem Detail der NEUEN Version). Bucht nichts, braucht keinen Schalter. 409, wenn die Abrechnung nicht
        verbucht/versendet ist oder schon eine Folgeversion hat."""
        abrechnung = self.get_object()
        try:
            neu = service.neue_version(abrechnung, request.user)
        except DjVE as exc:
            return _fehler(exc)
        return _detail(neu, status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        """Storniert die ganze Versionskette (nur die neueste feste Version) {grund}. 400 Grund < 10 Zeichen; 409 mit ``code`` (schalter_aus, ust_schalter_aus, status,
        offener_nachfolger, storno_blockiert mit Liste ``hindernisse`` bei bezahlten/gemahnten Nachzahlungen bzw. verrechneten Gutschriften)."""
        abrechnung = self.get_object()
        eingabe = BKStornoSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        try:
            verbuchung.storniere_abrechnung(abrechnung.pk, request.user, eingabe.validated_data['grund'])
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
