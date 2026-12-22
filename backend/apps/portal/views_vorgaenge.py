"""
Vorgänge im Eigentümer-Portal (Spec Portal-Erweiterung v1.1, Kap. 4 und 5).

``apps.portal`` ist hier ausschließlich Auth- und Scoping-Gatekeeper: die
Fachlogik (Anlage, Sichtbarkeitsregel, Prüfung der aktiven Einheit) bleibt in
``apps.vorgaenge.services.vorgang_service`` — sonst gäbe es zwei Wahrheiten
darüber, was ein Eigentümer sehen und auslösen darf.

Ein 404 statt 403 bei fehlendem Zugriff auf ein fremdes/nicht freigegebenes
``Vorgang`` (statt eines expliziten Berechtigungsfehlers): ein 403 würde die
Existenz des Datensatzes bestätigen — genau das soll ein Eigentümer über
einen fremden Vorgang nicht erfahren können.
"""
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.vorgaenge.models import VorgangTyp
from apps.vorgaenge.services import antwort_service, vorgang_service

from .auth import IstPortalNutzer, PortalSessionAuthentication
from .services import einheiten_service, zugang_service
from .serializers_vorgaenge import (
    PortalVorgangAntwortSerializer,
    PortalVorgangCreateSerializer,
    PortalVorgangDetailSerializer,
    PortalVorgangListSerializer,
    PortalVorgangTypSerializer,
)


def _kontext(request) -> dict:
    """Serializer-Kontext: die vertretenen Eigentümer als ``{id: Name}``."""
    return {'vertretene': {str(p.pk): p.name for p in request.portal_vertretene}}


def _vorspann(zugang) -> str:
    """Bei einem Bevollmächtigten steht dessen Name im Text (keine Modelländerung)."""
    if zugang_service.ist_bevollmaechtigter(zugang):
        return (f'Eingereicht über das Portal von {zugang.person.name} '
                '(Zustellungsbevollmächtigter)\n\n')
    return ''


class PortalVorgangTypenView(APIView):
    """``GET /api/v1/portal/vorgang-typen/`` — im Portal auslösbare Typen."""

    authentication_classes = [PortalSessionAuthentication]
    permission_classes = [IstPortalNutzer]

    def get(self, request):
        typen = (
            VorgangTyp.objects
            .filter(portal_erstellbar=True, aktiv=True)
            .order_by('sortierung', 'bezeichnung')
        )
        return Response(PortalVorgangTypSerializer(typen, many=True).data)


class PortalVorgaengeView(APIView):
    """``GET|POST /api/v1/portal/vorgaenge/``

    GET liefert eine reine Liste (keine Pagination, wie alle anderen
    Portal-Listen) der für die anfragende Person sichtbaren Vorgänge. POST
    legt einen neuen Vorgang mit ``quelle='portal'`` an.

    Throttle nur für POST (Missbrauch beim Anlegen begrenzen) — GET auf
    derselben View bliebe sonst ebenfalls gedrosselt, obwohl reines Lesen
    kein Missbrauchspotenzial hat.
    """

    authentication_classes = [PortalSessionAuthentication]
    permission_classes = [IstPortalNutzer]

    def get_throttles(self):
        if self.request.method == 'POST':
            self.throttle_scope = 'portal_vorgang_erstellen'
            return [ScopedRateThrottle()]
        return []

    def get(self, request):
        auswahl = zugang_service.eigentuemer_auswahl(
            request.portal_zugang, request.query_params.get('eigentuemer'))
        vorgaenge = vorgang_service.portal_sichtbare_vorgaenge(auswahl)
        return Response(PortalVorgangListSerializer(
            vorgaenge, many=True, context=_kontext(request)).data)

    def post(self, request):
        zugang = request.portal_zugang

        eingabe = PortalVorgangCreateSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        daten = eingabe.validated_data

        typ = (
            VorgangTyp.objects
            .filter(id=daten['typ_id'], aktiv=True, portal_erstellbar=True)
            .first()
        )
        if typ is None:
            return Response(
                {'detail': 'Dieser Vorgangs-Typ steht im Portal nicht zur Verfügung.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Eigentümer des Vorgangs: ausdrücklich gewählt (nur aus der eigenen
        # Liste, sonst 404) oder der eine vertretene Eigentümer mit aktivem
        # Eigentumsverhältnis an der Einheit.
        if daten.get('eigentuemer_id'):
            kandidaten = [zugang_service.eigentuemer_einzeln(zugang, daten['eigentuemer_id'])]
        else:
            kandidaten = einheiten_service.vertretene_mit_aktivem_ev(
                request.portal_vertretene, daten['einheit_id'])
        if len(kandidaten) > 1:
            return Response(
                {'detail': zugang_service.HINWEIS_EIGENTUEMER_WAEHLEN},
                status=status.HTTP_400_BAD_REQUEST,
            )
        person = kandidaten[0] if kandidaten else None
        einheit = (
            vorgang_service.portal_aktive_einheit(person, daten['einheit_id'])
            if person is not None else None
        )
        if einheit is None:
            return Response(
                {'detail': 'Diese Einheit gehört nicht zu einem aktuellen Eigentumsverhältnis dieser Person.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        vorgang = vorgang_service.erstelle_vorgang(
            typ=typ,
            betreff=daten['betreff'],
            beschreibung=(_vorspann(zugang) + (daten.get('beschreibung') or '')).strip() or None,
            erstellt_von=vorgang_service.portal_system_user(),
            quelle='portal',
            objekt=einheit.objekt,
            einheit=einheit,
            person=person,
            portal_sichtbar=True,
        )
        return Response(
            PortalVorgangDetailSerializer(vorgang, context=_kontext(request)).data,
            status=status.HTTP_201_CREATED,
        )


class PortalVorgangDetailView(APIView):
    """``GET /api/v1/portal/vorgaenge/<id>/``"""

    authentication_classes = [PortalSessionAuthentication]
    permission_classes = [IstPortalNutzer]

    def get(self, request, vorgang_id):
        vorgaenge = vorgang_service.portal_sichtbare_vorgaenge(request.portal_vertretene)
        vorgang = get_object_or_404(vorgaenge, pk=vorgang_id)
        return Response(PortalVorgangDetailSerializer(vorgang, context=_kontext(request)).data)


class PortalVorgangAntwortView(APIView):
    """``POST /api/v1/portal/vorgaenge/<id>/antwort/`` — Rückantwort des
    Eigentümers auf einen bestehenden, für ihn sichtbaren Vorgang.

    Scoping wie bei der Detailansicht: nur über ``portal_sichtbare_vorgaenge``
    erreichbare Vorgänge; ein fremder/nicht freigegebener Vorgang liefert 404
    (nie 403 — die Existenz soll nicht bestätigt werden). Gedrosselt gegen
    Missbrauch, analog zum Anlegen."""

    authentication_classes = [PortalSessionAuthentication]
    permission_classes = [IstPortalNutzer]
    throttle_scope = 'portal_vorgang_erstellen'
    throttle_classes = [ScopedRateThrottle]

    def post(self, request, vorgang_id):
        vorgaenge = vorgang_service.portal_sichtbare_vorgaenge(request.portal_vertretene)
        vorgang = get_object_or_404(vorgaenge, pk=vorgang_id)

        eingabe = PortalVorgangAntwortSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)

        antwort_service.portal_antwort(
            vorgang, _vorspann(request.portal_zugang) + eingabe.validated_data['text'],
            erstellt_von=vorgang_service.portal_system_user(),
        )
        return Response(
            PortalVorgangDetailSerializer(vorgang, context=_kontext(request)).data,
            status=status.HTTP_201_CREATED,
        )
