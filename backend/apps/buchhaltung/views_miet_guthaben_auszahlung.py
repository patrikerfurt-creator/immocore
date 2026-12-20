"""
Guthaben-Auszahlung an Mieter ZH/SEV (Stufe GA-2) — REST, duenner Layer ueber ``services/miet_guthaben_auszahlung_service``. KEINE eigene Fachlogik.

POST  /miet-guthaben-auszahlungen/vorschau/        Vorschau (schreibt nichts, prueft keinen Schalter): Teile je Quellzahlung, Buchungszeile, Hindernisse, Warnungen,
                                                   Empfaenger, Schalterstand, vorschau_hash. Body: personenkonto (Pflicht), betrag, datum, kontoumsatz ODER
                                                   (bank_sachkonto + ohne_kontoumsatz_grund), zahlung_ids, abweichender_empfaenger_begruendung, trotz_offener_posten
POST  /miet-guthaben-auszahlungen/                 Auszahlung buchen (wie Vorschau + vorschau_hash Pflicht, optional idempotenz_schluessel): 201, bei Wiederholung
                                                   desselben Schluessels 200 mit derselben Auszahlung
GET   /miet-guthaben-auszahlungen/                 Liste (Query: personenkonto, objekt); Antwort {schalter, auszahlungen}
GET   /miet-guthaben-auszahlungen/<id>/            Detail
POST  /miet-guthaben-auszahlungen/<id>/stornieren/ {grund >= 10 Zeichen, ruecklauf_kontoumsatz?}; Antwort enthaelt 'warnungen' (z. B. Ruecklauf-IBAN passt nicht zum Empfaenger)
GET   /miet-guthaben-auszahlungen/abstimmung/?objekt=<id>   Abstimmung A-GA1 (nur Hinweise; die Liste mit ?objekt= enthaelt sie ebenfalls)
GET   /miet-guthaben-auszahlungen/kandidaten/?kontoumsatz=<id>   Mieterkonten des Objekts mit IBAN-Treffer und Guthaben >= |Betrag|

Erfassen und Stornieren antworten 409 (Code 'schalter_aus'), solange ``MIET_GUTHABEN_AUSZAHLUNG_AKTIV`` aus ist ODER die harte Code-Konstante
``_GUTHABEN_AUSZAHLUNG_FREIGEGEBEN`` nicht freigegeben ist; Vorschau, Liste und Kandidaten bleiben offen.
Fehler: 400 {'error': Meldung, 'fehlercode': Code[, 'hindernisse': [...]]} (Validierung/Hindernisse), 409 (Zustandskonflikt: Schalter aus, Kontoumsatz
verbucht, veraltete Vorschau, bereits storniert, Quelle nicht mehr aktiv, USt-Schalter aus), 404.
Berechtigung wie bei Kaution/Saldovortraegen: nur ``IsAuthenticated`` (kein Rollen-/Objekt-Scoping, bekannte Luecke; Nutzerentscheidung P7).
"""
from django.core.exceptions import ValidationError as DjVE
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import Kontoumsatz, MietGuthabenAuszahlung
from .serializers_miet_guthaben_auszahlung import (
    MietGuthabenAuszahlungAnlegenSerializer, MietGuthabenAuszahlungEingabeSerializer, MietGuthabenAuszahlungSerializer,
    MietGuthabenAuszahlungStornoSerializer,
)
from .services import miet_guthaben_auszahlung_service as service
from .views import _dezimal_als_text, _miet_fehlertext, _miet_objekt, _miet_uuid


def _fehlerantwort(exc):
    """409 bei Zustandskonflikt, sonst 400; Meldung als {'error': ..., 'fehlercode': ...} (+ 'hindernisse')."""
    konflikt = isinstance(exc, service.GuthabenAuszahlungKonflikt)
    daten = {'error': _miet_fehlertext(exc), 'fehlercode': getattr(exc, 'fehlercode', '')}
    if getattr(exc, 'hindernisse', None):
        daten['hindernisse'] = exc.hindernisse
    return Response(_dezimal_als_text(daten), status=status.HTTP_409_CONFLICT if konflikt else status.HTTP_400_BAD_REQUEST)


class MietGuthabenAuszahlungViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _queryset():
        return service.auszahlungen()

    @staticmethod
    def _antwort(auszahlung, code=status.HTTP_200_OK):
        daten = MietGuthabenAuszahlungSerializer(service.auszahlungen().get(pk=auszahlung.pk)).data
        return Response(_dezimal_als_text(daten), status=code)

    @staticmethod
    def _argumente(d):
        return dict(
            kontoumsatz=d['kontoumsatz'], bank_sachkonto=d['bank_sachkonto'], ohne_kontoumsatz_grund=d['ohne_kontoumsatz_grund'], zahlung_ids=d['zahlung_ids'],
            abweichender_empfaenger_begruendung=d['abweichender_empfaenger_begruendung'], trotz_offener_posten=d['trotz_offener_posten'],
        )

    # ------------------------------------------------------------------ Lesen
    def list(self, request):
        qs = self._queryset()
        p = request.query_params
        if v := p.get('personenkonto'):
            qs = qs.filter(personenkonto_id=_miet_uuid(v, 'personenkonto'))
        if v := p.get('objekt'):
            qs = qs.filter(objekt_id=_miet_objekt({'objekt': v}).pk)
        daten = {'schalter': service.schalterstand(), 'auszahlungen': MietGuthabenAuszahlungSerializer(qs, many=True).data}
        if v := p.get('objekt'):
            daten['abstimmung'] = service.abstimmung_guthaben_auszahlungen(_miet_objekt({'objekt': v}))
        return Response(_dezimal_als_text(daten))

    def retrieve(self, request, pk=None):
        auszahlung = self._queryset().filter(pk=_miet_uuid(pk, 'id')).first()
        if auszahlung is None:
            return Response({'error': 'Guthaben-Auszahlung nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        return self._antwort(auszahlung)

    @action(detail=False, methods=['get'], url_path='abstimmung')
    def abstimmung(self, request):
        """``?objekt=<id>``: Abstimmung A-GA1 (nur Hinweise): Cache ``betrag_ausgezahlt`` = Teile aktiver Auszahlungen; Hauptbuch BA 019 = aktive Auszahlungen."""
        objekt = _miet_objekt({'objekt': request.query_params.get('objekt')})
        return Response(_dezimal_als_text({'objekt_id': objekt.pk, 'abstimmung': service.abstimmung_guthaben_auszahlungen(objekt)}))

    @action(detail=False, methods=['get'], url_path='kandidaten')
    def kandidaten(self, request):
        """``?kontoumsatz=<id>``: Mieterkonten mit IBAN-Treffer und Guthaben >= |Betrag| des ausgehenden Kontoumsatzes."""
        ku = Kontoumsatz.objects.filter(pk=_miet_uuid(request.query_params.get('kontoumsatz'), 'kontoumsatz')).first()
        if ku is None:
            raise DRFValidationError({'error': 'Kontoumsatz nicht gefunden.'})
        return Response(_dezimal_als_text({'schalter': service.schalterstand(), 'kandidaten': service.kandidaten_zum_kontoumsatz(ku)}))

    # ------------------------------------------------------------------ Vorschau / Buchen
    @action(detail=False, methods=['post'], url_path='vorschau')
    def vorschau(self, request):
        eingabe = MietGuthabenAuszahlungEingabeSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        try:
            vorschau = service.vorschau_auszahlung(d['personenkonto'], d['betrag'], d['datum'], **self._argumente(d))
        except DjVE as exc:
            return _fehlerantwort(exc)
        return Response(_dezimal_als_text(vorschau))

    def create(self, request):
        eingabe = MietGuthabenAuszahlungAnlegenSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        try:
            auszahlung = service.erfasse_auszahlung(
                d['personenkonto'], d['betrag'], d['datum'], request.user, vorschau_hash=d['vorschau_hash'] or None,
                idempotenz_schluessel=d['idempotenz_schluessel'], **self._argumente(d),
            )
        except DjVE as exc:
            return _fehlerantwort(exc)
        wiederholt = getattr(auszahlung, 'idempotent_wiederholt', False)
        return self._antwort(auszahlung, status.HTTP_200_OK if wiederholt else status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        auszahlung = self._queryset().filter(pk=_miet_uuid(pk, 'id')).first()
        if auszahlung is None:
            return Response({'error': 'Guthaben-Auszahlung nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        eingabe = MietGuthabenAuszahlungStornoSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        try:
            storniert = service.storniere_auszahlung(auszahlung, request.user, d['grund'], ruecklauf_kontoumsatz=d['ruecklauf_kontoumsatz'])
        except DjVE as exc:
            return _fehlerantwort(exc)
        antwort = self._antwort(auszahlung)
        antwort.data['warnungen'] = _dezimal_als_text(getattr(storniert, 'storno_warnungen', []))
        return antwort
