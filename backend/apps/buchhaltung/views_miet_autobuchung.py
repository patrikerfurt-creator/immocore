"""
Auto-Buchung Mieterzahlungen ZH/SEV (Stufe 4f-9a) - REST, duenner Layer ueber ``services/miet_autobuchung_service``. KEINE eigene Fachlogik.

GET  /objekte/<id>/miet-autobuchung/          Status: Modus, seit, globale Schalter, Limits, Probelauf-Quote, letzter Lauf, Protokoll
POST /objekte/<id>/miet-autobuchung/          Moduswechsel {modus, bestaetigung, begruendung}: aus <-> probelauf; 'scharf' kommt in 4f-9b (400)
POST /objekte/<id>/miet-autobuchung/lauf/     „Lauf jetzt“ (synchron, nur Probelauf: schreibt nur Entscheide/Lauf-Protokoll)
GET  /miet-autobuchung/entscheide/            Liste (Query: objekt, ergebnis, modus, abgleich, kontoumsatz) mit Gruenden, Plan, Signalen
GET  /miet-autobuchung/laeufe/                Liste (Query: objekt, ausloeser)

Fehler: 400 {'error': Meldung} (Validierung, ``scharf``), 409 (globaler Schalter aus), 404. Berechtigung wie bei den Mietkautionen: nur
``IsAuthenticated`` (kein Rollen-/Objekt-Scoping, bekannte Luecke); der Wechsel nach ``scharf`` (nur Superuser) kommt mit 4f-9b.
"""
from django.core.exceptions import ValidationError as DjVE
from rest_framework import status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.objekte.models import Objekt

from .models import MietAutobuchungEntscheid, MietAutobuchungLauf
from .serializers_miet_autobuchung import MietAutobuchungEntscheidSerializer, MietAutobuchungLaufSerializer
from .services import miet_autobuchung_service as service
from .views import _dezimal_als_text, _miet_fehlertext, _miet_uuid


def _fehlerantwort(exc):
    code = status.HTTP_409_CONFLICT if isinstance(exc, service.MietAutobuchungKonflikt) else status.HTTP_400_BAD_REQUEST
    return Response({'error': _miet_fehlertext(exc)}, status=code)


def _objekt_oder_none(pk):
    return Objekt.objects.filter(pk=_miet_uuid(pk, 'id')).first()


def _nicht_gefunden():
    return Response({'error': 'Objekt nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)


class ObjektMietAutobuchungView(APIView):
    """Status (GET) und Moduswechsel (POST) der Auto-Buchung eines Objekts."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        objekt = _objekt_oder_none(pk)
        if objekt is None:
            return _nicht_gefunden()
        return Response(_dezimal_als_text(service.status_des_objekts(objekt)))

    def post(self, request, pk):
        objekt = _objekt_oder_none(pk)
        if objekt is None:
            return _nicht_gefunden()
        daten = request.data
        modus = daten.get('modus')
        try:
            service.wechsle_modus(
                objekt, modus if isinstance(modus, str) else '', request.user,
                bestaetigung=daten.get('bestaetigung') is True, begruendung=daten.get('begruendung') or '',
            )
        except DjVE as exc:
            return _fehlerantwort(exc)
        return Response(_dezimal_als_text(service.status_des_objekts(objekt)))


class ObjektMietAutobuchungLaufView(APIView):
    """„Lauf jetzt“: fuehrt den Lauf fuer EIN Objekt sofort aus (Probelauf: bucht nichts)."""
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
    """Entscheide der Auto-Buchung (read-only)."""
    serializer_class = MietAutobuchungEntscheidSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = MietAutobuchungEntscheid.objects.select_related('kontoumsatz', 'personenkonto__mietvertrag')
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
        return qs.order_by('-zuletzt_geprueft_am', 'pk')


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
