"""
Vorsteuer-Schluessel ZH/SEV (Stufe 5c-1) — REST. KEINE Buchungswirkung.

GET  /vorsteuer-schluessel/                       Liste inkl. ersetzter/stornierter (Versionshistorie); Query: objekt, jahr, art, status
GET  /vorsteuer-schluessel/<id>/                  ein Schluessel
GET  /vorsteuer-schluessel/vorschau/?objekt=&jahr=&art=[&stichtag=]
                                                  Berechnung + Vorschlag-Bestandteile + Grundlage je Einheit + Hindernisse
                                                  + Flag-Status (schreibt nichts). Prognose-Stichtag ohne Angabe: heute, auf das
                                                  Jahr begrenzt (max(1.1.J, min(heute, 31.12.J)))
POST /vorsteuer-schluessel/feststellen/           {objekt, jahr, art, methode, quote?, begruendung?, stichtag?} -> 201
POST /vorsteuer-schluessel/<id>/stornieren/       {grund} (Pflicht)
Fehler: 400 {'error': Meldung}, 409 (Schluessel nicht mehr aktiv), 404. Schreibende Aktionen wie bei den
Voranmeldungen nur fuer angemeldete Nutzer (IsAuthenticated; es gibt keine feinere Rollenpruefung im Projekt).
"""
from django.core.exceptions import ValidationError as DjVE
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .serializers import VorsteuerSchluesselSerializer
from .services import vorsteuer_schluessel_service as service
from .views import _dezimal_als_text, _miet_datum, _miet_fehlertext, _miet_grund, _miet_objekt, _miet_uuid


def _jahr(wert, name='jahr') -> int:
    """Jahr aus Query/Body: ganze Zahl (Text erlaubt); sonst DRF-400."""
    if isinstance(wert, bool) or wert is None or (isinstance(wert, str) and not wert.strip()):
        raise DRFValidationError({'error': f'{name} erforderlich.'})
    try:
        return int(str(wert).strip())
    except ValueError:
        raise DRFValidationError({'error': f'{name}: ungültiges Jahr „{wert}“.'})


def _art(wert) -> str:
    if wert not in service.ARTEN:
        raise DRFValidationError({'error': 'art muss „vorlaeufig“ oder „endgueltig“ sein.'})
    return wert


def _optionaler_stichtag(wert):
    if wert is None or (isinstance(wert, str) and not wert.strip()):
        return None
    return _miet_datum(wert, 'stichtag')


class VorsteuerSchluesselViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _queryset():
        from .models import VorsteuerSchluessel
        return VorsteuerSchluessel.objects.select_related('objekt', 'erstellt_von', 'storniert_von')

    @staticmethod
    def _fehlerantwort(exc):
        """409 bei Zustandskonflikt, sonst 400; Meldung als {'error': ...}."""
        code = (
            status.HTTP_409_CONFLICT if isinstance(exc, service.VorsteuerSchluesselKonflikt)
            else status.HTTP_400_BAD_REQUEST
        )
        return Response({'error': _miet_fehlertext(exc)}, status=code)

    def list(self, request):
        qs = self._queryset()
        params = request.query_params
        if v := params.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(v, 'objekt'))
        if v := params.get('jahr'):
            qs = qs.filter(jahr=_jahr(v))
        if v := params.get('art'):
            qs = qs.filter(art=_art(v))
        if v := params.get('status'):
            if v not in (service.STATUS_AKTIV, service.STATUS_ERSETZT, service.STATUS_STORNIERT):
                raise DRFValidationError({'error': 'status muss aktiv, ersetzt oder storniert sein.'})
            qs = qs.filter(status=v)
        daten = VorsteuerSchluesselSerializer(qs.order_by('-jahr', 'art', '-erstellt_am'), many=True).data
        return Response(_dezimal_als_text(daten))

    def retrieve(self, request, pk=None):
        schluessel = self._queryset().filter(pk=_miet_uuid(pk, 'id')).first()
        if schluessel is None:
            return Response({'error': 'Vorsteuer-Schlüssel nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(VorsteuerSchluesselSerializer(schluessel).data)

    @action(detail=False, methods=['get'], url_path='vorschau')
    def vorschau(self, request):
        """Berechnung und Vorschlag fuer ein Objekt/Jahr/Art (schreibt nichts; erlaubt auch bei ausgeschaltetem Flag)."""
        params = request.query_params
        objekt = _miet_objekt({'objekt': params.get('objekt') or params.get('objekt_id')})
        art = _art(params.get('art'))
        stichtag = _optionaler_stichtag(params.get('stichtag'))
        try:
            jahr = service.pruefe_jahr(_jahr(params.get('jahr')))
            modus = service.MODUS_PROGNOSE if art == 'vorlaeufig' else service.MODUS_IST
            berechnung = service.berechne_flaechenquote(objekt, jahr, modus, stichtag)
            vorschlag = service.vorschlag_vorlaeufige_quote(objekt, jahr, stichtag)
        except DjVE as e:
            return self._fehlerantwort(e)
        hindernisse = service.feststellung_hindernisse(objekt, jahr, art)
        aktiv = service.aktiver_schluessel(objekt, jahr, art)
        return Response(_dezimal_als_text({
            'objekt_id': str(objekt.pk), 'jahr': jahr, 'art': art,
            'berechnung': berechnung.als_dict(),
            'vorschlag': vorschlag.als_dict(),
            'aktiver_schluessel': None if aktiv is None else VorsteuerSchluesselSerializer(aktiv).data,
            'feststellbar': not hindernisse,
            'feststellung_hindernisse': hindernisse,
            'anteilig_freigeschaltet': service.anteilig_freigeschaltet(),
        }))

    @action(detail=False, methods=['post'], url_path='feststellen')
    def feststellen(self, request):
        """Schluessel feststellen (201). Auto-Quote wird serverseitig berechnet; manuell: quote + begruendung Pflicht."""
        data = request.data
        objekt = _miet_objekt(data)
        jahr = _jahr(data.get('jahr'))
        art = _art(data.get('art'))
        methode = data.get('methode')
        if not isinstance(methode, str) or not methode:
            raise DRFValidationError({'error': 'methode erforderlich.'})
        begruendung = data.get('begruendung')
        if begruendung is not None and not isinstance(begruendung, str):
            raise DRFValidationError({'error': 'begruendung muss ein Text sein.'})
        stichtag = _optionaler_stichtag(data.get('stichtag'))
        try:
            schluessel = service.stelle_schluessel_fest(
                objekt, jahr, art, methode, request.user, quote=data.get('quote'),
                begruendung=begruendung or '', stichtag=stichtag,
            )
        except DjVE as e:
            return self._fehlerantwort(e)
        daten = VorsteuerSchluesselSerializer(self._queryset().get(pk=schluessel.pk)).data
        return Response(_dezimal_als_text(daten), status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        """Aktiven Schluessel stornieren. Body: {grund} (Pflicht)."""
        schluessel = self._queryset().filter(pk=_miet_uuid(pk, 'id')).first()
        if schluessel is None:
            return Response({'error': 'Vorsteuer-Schlüssel nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        grund = _miet_grund(request.data)
        try:
            service.storniere_schluessel(schluessel, grund, request.user)
        except DjVE as e:
            return self._fehlerantwort(e)
        daten = VorsteuerSchluesselSerializer(self._queryset().get(pk=schluessel.pk)).data
        return Response(_dezimal_als_text(daten))
