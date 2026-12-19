"""
Auto-Buchung Mieterzahlungen ZH/SEV (Stufe 4f-9a/9b) - REST, duenner Layer ueber ``services/miet_autobuchung_service``. KEINE eigene Fachlogik.

GET  /objekte/<id>/miet-autobuchung/          Status: Modus, seit, globale Schalter, Limits, Probelauf-Quote, Voraussetzungen der Scharfschaltung,
                                              ungeprueft-Zaehler, letzter Lauf, Protokoll
POST /objekte/<id>/miet-autobuchung/          Moduswechsel {modus: aus|probelauf|scharf, bestaetigung, begruendung, ausnahme_begruendung?};
                                              'scharf' nur Superuser (403) und nur bei erfuellten Voraussetzungen (400 mit allen Gruenden);
                                              ``ausnahme_begruendung`` (mind. 10 Zeichen, nur 'scharf') ueberspringt NUR die Mindest-Lauf-/Mengen-Huerden
POST /objekte/<id>/miet-autobuchung/lauf/     „Lauf jetzt“ (synchron; Probelauf schreibt nur Entscheide, scharf bucht)
GET  /miet-autobuchung/entscheide/            Liste (Query: objekt, ergebnis, modus, abgleich, kontoumsatz, ungeprueft=1) mit Gruenden, Plan, Signalen
GET  /miet-autobuchung/entscheide/zaehler/    Badge: {gesamt, je_objekt} der automatisch gebuchten, noch nicht geprueften Entscheide (Query: objekt)
POST /miet-autobuchung/entscheide/<id>/geprueft/       Pruefvermerk
POST /miet-autobuchung/entscheide/geprueft-sammel/     Sammel-Pruefvermerk {ids: [...]}, nur Ergebnis 'gebucht'
POST /miet-autobuchung/entscheide/<id>/rueckgaengig/   {grund} Storno der Auto-Zahlung + Sperre (atomar)
POST /miet-autobuchung/entscheide/<id>/umbuchen/       {grund, personenkonto_id} Storno + Buchung auf anderes Mieterkonto (atomar)
GET  /miet-autobuchung/laeufe/                Liste (Query: objekt, ausloeser)

Fehler: 400 {'error': Meldung} (Validierung), 403 (Scharfschaltung nur Superuser), 409 (globaler Schalter aus), 404. Berechtigung wie bei
den Mietkautionen: nur ``IsAuthenticated`` (kein Rollen-/Objekt-Scoping, bekannte Luecke); die Scharfschaltung prueft ``is_superuser`` im Service.
"""
from django.core.exceptions import ValidationError as DjVE
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.objekte.models import Objekt

from .models import MietAutobuchungEntscheid, MietAutobuchungLauf
from .serializers_miet_autobuchung import MietAutobuchungEntscheidSerializer, MietAutobuchungLaufSerializer
from .services import miet_autobuchung_service as service
from .views import _dezimal_als_text, _miet_fehlertext, _miet_uuid


def _fehlerantwort(exc):
    if isinstance(exc, service.MietAutobuchungVerboten):
        code = status.HTTP_403_FORBIDDEN
    elif isinstance(exc, service.MietAutobuchungKonflikt):
        code = status.HTTP_409_CONFLICT
    else:
        code = status.HTTP_400_BAD_REQUEST
    return Response({'error': _miet_fehlertext(exc)}, status=code)


def _objekt_oder_none(pk):
    return Objekt.objects.filter(pk=_miet_uuid(pk, 'id')).first()


def _text(wert) -> str:
    """Freitextfeld des Requests: nur Strings (alles andere zaehlt als leer)."""
    return wert if isinstance(wert, str) else ''


def _nicht_gefunden():
    return Response({'error': 'Objekt nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)


class ObjektMietAutobuchungView(APIView):
    """Status (GET) und Moduswechsel (POST) der Auto-Buchung eines Objekts."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        objekt = _objekt_oder_none(pk)
        if objekt is None:
            return _nicht_gefunden()
        return Response(_dezimal_als_text(service.status_des_objekts(objekt, request.user)))

    def post(self, request, pk):
        objekt = _objekt_oder_none(pk)
        if objekt is None:
            return _nicht_gefunden()
        daten = request.data
        if 'abweichungen_begruendung' in daten:
            return Response(
                {'error': 'Eine Ausnahme von der Probelauf-Quote gibt es nicht mehr: die Scharfschaltung verlangt 100 % (abweichungen_begruendung entfällt).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        modus = daten.get('modus')
        try:
            service.wechsle_modus(
                objekt, modus if isinstance(modus, str) else '', request.user,
                bestaetigung=daten.get('bestaetigung') is True, begruendung=_text(daten.get('begruendung')),
                ausnahme_begruendung=daten.get('ausnahme_begruendung'),      # Pruefung (Typ, Laenge, Modus) im Service
            )
        except DjVE as exc:
            return _fehlerantwort(exc)
        return Response(_dezimal_als_text(service.status_des_objekts(objekt, request.user)))


class ObjektMietAutobuchungLaufView(APIView):
    """„Lauf jetzt“: fuehrt den Lauf fuer EIN Objekt sofort aus (Probelauf: bucht nichts, scharf: bucht)."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        objekt = _objekt_oder_none(pk)
        if objekt is None:
            return _nicht_gefunden()
        if not service.autobuchung_aktiv():
            return Response({'error': service.MSG_SCHALTER_AUS}, status=status.HTTP_409_CONFLICT)
        if objekt.miet_autobuchung_modus not in service.AKTIVE_MODI:
            return Response(
                {'error': 'Die Auto-Buchung ist für dieses Objekt ausgeschaltet (Modus „aus“).'}, status=status.HTTP_409_CONFLICT,
            )
        ergebnis = service.fuehre_lauf_aus([objekt.pk], 'manuell', request.user)
        return Response(_dezimal_als_text(ergebnis))


class MietAutobuchungEntscheidViewSet(viewsets.ReadOnlyModelViewSet):
    """Entscheide der Auto-Buchung: Liste/Detail (read-only) und die Aktionen der Pruefliste (geprueft, rueckgaengig, umbuchen)."""
    serializer_class = MietAutobuchungEntscheidSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = MietAutobuchungEntscheid.objects.select_related(
            'kontoumsatz', 'personenkonto__mietvertrag', 'miet_zahlung', 'geprueft_von', 'rueckgaengig_von',
        )
        p = self.request.query_params
        if v := p.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(v, 'objekt'))
        if v := p.get('ergebnis'):
            qs = qs.filter(ergebnis=v)
        if v := p.get('modus'):
            qs = qs.filter(modus=v)
        if v := p.get('abgleich'):
            qs = qs.filter(abgleich=v)
        if v := p.get('kontoumsatz'):
            qs = qs.filter(kontoumsatz_id=_miet_uuid(v, 'kontoumsatz'))
        if p.get('ungeprueft') in ('1', 'true', 'True'):
            qs = qs.filter(ergebnis='gebucht', geprueft_am__isnull=True)
        return qs.order_by('-zuletzt_geprueft_am', 'pk')

    def _antwort(self, entscheid):
        return Response(self.get_serializer(MietAutobuchungEntscheid.objects.select_related(
            'kontoumsatz', 'personenkonto__mietvertrag', 'miet_zahlung', 'geprueft_von', 'rueckgaengig_von',
        ).get(pk=entscheid.pk)).data)

    @action(detail=False, methods=['get'], url_path='zaehler')
    def zaehler(self, request):
        """Badge „Automatisch gebucht - bitte pruefen“: Zahl der ungepruefen Auto-Buchungen (gesamt und je Objekt; Query ``objekt``)."""
        objekt = None
        if v := request.query_params.get('objekt'):
            objekt = _objekt_oder_none(v)
            if objekt is None:
                return _nicht_gefunden()
        return Response(service.ungeprueft_zaehler(objekt))

    @action(detail=False, methods=['post'], url_path='geprueft-sammel')
    def geprueft_sammel(self, request):
        """Sammel-Pruefvermerk. Body: {ids: [Entscheid-ID, ...]}; nur Ergebnis 'gebucht' wird markiert, der Rest steht in ``uebersprungen``."""
        try:
            return Response(service.markiere_geprueft_sammel(request.data.get('ids'), request.user))
        except DjVE as exc:
            return _fehlerantwort(exc)

    @action(detail=True, methods=['post'], url_path='geprueft')
    def geprueft(self, request, pk=None):
        """Pruefvermerk (idempotent) fuer einen automatisch gebuchten Entscheid."""
        entscheid = self.get_object()
        try:
            service.markiere_geprueft(entscheid, request.user)
        except DjVE as exc:
            return _fehlerantwort(exc)
        return self._antwort(entscheid)

    @action(detail=True, methods=['post'], url_path='rueckgaengig')
    def rueckgaengig(self, request, pk=None):
        """Auto-Buchung rueckgaengig machen. Body: {grund} (Pflicht). Storno + Sperre atomar; Fehler => nichts geaendert."""
        entscheid = self.get_object()
        try:
            service.mache_rueckgaengig(entscheid, _text(request.data.get('grund')), request.user)
        except DjVE as exc:
            return _fehlerantwort(exc)
        return self._antwort(entscheid)

    @action(detail=True, methods=['post'], url_path='umbuchen')
    def umbuchen(self, request, pk=None):
        """Rueckgaengig und einem anderen Mieter zuordnen. Body: {grund (Pflicht), personenkonto_id (Pflicht)}. Eine Transaktion."""
        from apps.konten.models import Personenkonto

        entscheid = self.get_object()
        ziel_id = request.data.get('personenkonto_id')
        ziel = Personenkonto.objects.filter(pk=_miet_uuid(ziel_id, 'personenkonto_id')).first() if ziel_id else None
        if ziel is None:
            return Response({'error': 'Das Zielkonto (personenkonto_id) fehlt oder wurde nicht gefunden.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            service.buche_um(entscheid, ziel, _text(request.data.get('grund')), request.user)
        except DjVE as exc:
            return _fehlerantwort(exc)
        return self._antwort(entscheid)


class MietAutobuchungLaufViewSet(viewsets.ReadOnlyModelViewSet):
    """Laeufe der Auto-Buchung (read-only)."""
    serializer_class = MietAutobuchungLaufSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = MietAutobuchungLauf.objects.all()
        p = self.request.query_params
        if v := p.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(v, 'objekt'))
        if v := p.get('ausloeser'):
            qs = qs.filter(ausloeser=v)
        return qs.order_by('-gestartet_am', 'pk')
