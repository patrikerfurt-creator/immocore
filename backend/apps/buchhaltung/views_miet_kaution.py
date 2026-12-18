"""
Mietkaution ZH/SEV (Stufe 4f-8a) — REST, duenner Layer ueber ``services/miet_kaution_service``. KEINE eigene Fachlogik.

GET   /miet-kautionen/                       Liste (Query: objekt, mietvertrag, phase); Antwort {kaution_aktiv, kautionen[, abstimmung]}
GET   /miet-kautionen/<id>/                  Detail: Bestand, Zahlstatus, Raten, Bewegungen, Warnungen (§ 551), kaution_aktiv
GET   /miet-kautionen/vorbelegung/?mietvertrag=<id>   Wohnraum-Vorbelegung, Soll aus Mietvertrag.kaution, 3-Raten-Vorschlag, Warnungen
GET   /miet-kautionen/abstimmung/?objekt=<id>         K1 (Fehler) und K2 (Hinweis)
GET   /miet-kautionen/kautionsliste/?objekt=&stichtag=   Kautionsliste (JSON)
GET   /miet-kautionen/liste-export/?objekt=&stichtag=    Kautionsliste (CSV, UTF-8 mit BOM)
POST  /miet-kautionen/                       anlegen (201)
PATCH /miet-kautionen/<id>/                  Stammdaten aendern (Soll-Betrag nach der ersten Bewegung nur mit grund)
POST  /miet-kautionen/<id>/raten/            Raten ersetzen {raten: [{faellig_am, betrag}]}
POST  /miet-kautionen/<id>/eingang-vorschau/ und /eingang/             Eingang (Zahlung des Mieters)
POST  /miet-kautionen/<id>/eroeffnung-vorschau/ und /eroeffnung/       Eroeffnungsbestand (Pflicht: vorschau_hash + bestaetigt)
POST  /miet-kautionen/<id>/stornieren/       {bewegung, grund}: Eingang/Eroeffnung stornieren

Alle SCHREIBENDEN Endpunkte antworten 409, solange ``MIET_KAUTION_AKTIV`` ausgeschaltet ist; lesende (inkl. Vorschauen) bleiben offen.
Fehler: 400 {'error': Meldung} (Validierung/Voraussetzung), 409 (Schalter aus, veraltete Vorschau, bereits storniert/vorhanden), 404.
Berechtigung wie bei den Saldovortraegen: nur ``IsAuthenticated`` (kein Rollen-/Objekt-Scoping, bekannte Luecke).
"""
from django.core.exceptions import ValidationError as DjVE
from django.db.models import Sum
from django.http import HttpResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import MietKaution, MietKautionBewegung
from .serializers_miet_kaution import (
    MietKautionAendernSerializer, MietKautionAnlegenSerializer, MietKautionDetailSerializer, MietKautionEingangSerializer,
    MietKautionEroeffnungSerializer, MietKautionRatenSerializer, MietKautionSerializer, MietKautionStornoSerializer,
)
from .services import miet_kaution_service as service
from .views import _dezimal_als_text, _miet_datum, _miet_fehlertext, _miet_heute, _miet_objekt, _miet_uuid


def _fehlerantwort(exc):
    """409 bei Zustandskonflikt (Schalter aus, veraltete Vorschau, ...), sonst 400; Meldung als {'error': ...}."""
    code = status.HTTP_409_CONFLICT if isinstance(exc, service.MietKautionKonflikt) else status.HTTP_400_BAD_REQUEST
    return Response({'error': _miet_fehlertext(exc)}, status=code)


def _schalter_pruefen():
    """Schreibende Endpunkte: 409 vor jeder weiteren Verarbeitung, solange der Schalter aus ist; sonst None."""
    try:
        service.pruefe_schalter()
    except DjVE as exc:
        return _fehlerantwort(exc)
    return None


def _raten_liste(daten):
    return [{'faellig_am': r['faellig_am'], 'betrag': r['betrag']} for r in daten]


class MietKautionViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    # ------------------------------------------------------------------ Hilfen
    @staticmethod
    def _queryset():
        return MietKaution.objects.select_related(
            'mietvertrag__mieter', 'mietvertrag__einheit', 'objekt', 'anlage_bank_sachkonto',
        ).annotate(bestand_summe=Sum('bewegungen__betrag'))

    @staticmethod
    def _detail_queryset():
        return MietKaution.objects.select_related(
            'mietvertrag__mieter', 'mietvertrag__einheit', 'objekt', 'anlage_bank_sachkonto',
        ).prefetch_related('raten', 'bewegungen__buchungen', 'bewegungen__erstellt_von')

    def _hole(self, pk):
        """Kaution (Detail-Queryset) oder None."""
        return self._detail_queryset().filter(pk=_miet_uuid(pk, 'id')).first()

    @staticmethod
    def _nicht_gefunden():
        return Response({'error': 'Mietkaution nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)

    def _detail_antwort(self, pk, code=status.HTTP_200_OK):
        daten = MietKautionDetailSerializer(self._detail_queryset().get(pk=pk)).data
        return Response(_dezimal_als_text(daten), status=code)

    # ------------------------------------------------------------------ Lesen
    def list(self, request):
        qs = self._queryset()
        p = request.query_params
        if v := p.get('objekt'):
            qs = qs.filter(objekt_id=_miet_uuid(v, 'objekt'))
        if v := p.get('mietvertrag'):
            qs = qs.filter(mietvertrag_id=_miet_uuid(v, 'mietvertrag'))
        if v := p.get('phase'):
            qs = qs.filter(phase=v)
        antwort = {
            'kaution_aktiv': service.kaution_aktiv(),
            'kautionen': MietKautionSerializer(qs.order_by('mietvertrag__vertragsnummer'), many=True).data,
        }
        if v := p.get('objekt'):
            objekt = _miet_objekt({'objekt': v})
            antwort['abstimmung'] = service.abstimmung_miet_kautionen(objekt)
        return Response(_dezimal_als_text(antwort))

    def retrieve(self, request, pk=None):
        kaution = self._hole(pk)
        if kaution is None:
            return self._nicht_gefunden()
        return self._detail_antwort(kaution.pk)

    @action(detail=False, methods=['get'], url_path='vorbelegung')
    def vorbelegung(self, request):
        """Vorbelegung fuer die Anlage: ``?mietvertrag=<id>``."""
        from apps.personen.models import Mietvertrag
        mv = Mietvertrag.objects.select_related('einheit__objekt', 'mieter').filter(
            pk=_miet_uuid(request.query_params.get('mietvertrag'), 'mietvertrag'),
        ).first()
        if mv is None:
            raise DRFValidationError({'error': 'Mietvertrag nicht gefunden.'})
        wohnraum = service.wohnraum_vorbelegung(mv)
        soll = mv.kaution
        raten = service.vorschlag_raten(soll, mv.beginn) if soll and soll > 0 else []
        warnungen = service.warnungen_551(mv, soll, wohnraum, 'bar_treuhand_sammel', False, raten) if soll and soll > 0 else []
        return Response(_dezimal_als_text({
            'mietvertrag_id': mv.pk, 'vertragsnummer': mv.vertragsnummer, 'objekt_typ': mv.einheit.objekt.objekt_typ,
            'vorhanden': MietKaution.objects.filter(mietvertrag=mv).exists(), 'wohnraum': wohnraum, 'soll_betrag': soll,
            'raten_vorschlag': raten, 'warnungen': warnungen, 'kaution_aktiv': service.kaution_aktiv(),
        }))

    @action(detail=False, methods=['get'], url_path='abstimmung')
    def abstimmung(self, request):
        objekt = _miet_objekt({'objekt': request.query_params.get('objekt')})
        return Response(_dezimal_als_text(service.abstimmung_miet_kautionen(objekt)))

    def _liste(self, request):
        objekt = _miet_objekt({'objekt': request.query_params.get('objekt')})
        stichtag = _miet_datum(request.query_params.get('stichtag'), 'stichtag', default=_miet_heute())
        return service.kautionsliste(objekt, stichtag)

    @action(detail=False, methods=['get'], url_path='kautionsliste')
    def kautionsliste(self, request):
        return Response(_dezimal_als_text(self._liste(request)))

    @action(detail=False, methods=['get'], url_path='liste-export')
    def liste_export(self, request):
        liste = self._liste(request)
        antwort = HttpResponse(service.kautionsliste_csv(liste).encode('utf-8-sig'), content_type='text/csv; charset=utf-8-sig')
        antwort['Content-Disposition'] = f'attachment; filename="kautionsliste-{liste["stichtag"]:%Y-%m-%d}.csv"'
        return antwort

    # ------------------------------------------------------------------ Stammdaten (schreibend)
    def create(self, request):
        gesperrt = _schalter_pruefen()
        if gesperrt is not None:
            return gesperrt
        eingabe = MietKautionAnlegenSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        felder = {k: d[k] for k in (
            'soll_betrag', 'wohnraum', 'anlageart', 'anlage_bank_sachkonto', 'anlage_iban', 'anlage_institut',
            'anlage_kontonr_text',
        ) if k in d}
        if d.get('raten_vorschlag'):
            felder['raten'] = service.VORSCHLAG
        elif d.get('raten'):
            felder['raten'] = _raten_liste(d['raten'])
        try:
            kaution = service.lege_kaution_an(d['mietvertrag'], request.user, **felder)
        except DjVE as exc:
            return _fehlerantwort(exc)
        return self._detail_antwort(kaution.pk, status.HTTP_201_CREATED)

    def partial_update(self, request, pk=None):
        gesperrt = _schalter_pruefen()
        if gesperrt is not None:
            return gesperrt
        kaution = self._hole(pk)
        if kaution is None:
            return self._nicht_gefunden()
        eingabe = MietKautionAendernSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = dict(eingabe.validated_data)
        grund = d.pop('grund', '')
        raten = _raten_liste(d.pop('raten')) if 'raten' in d else None
        try:
            service.aendere_kaution(kaution, request.user, grund=grund, raten=raten, **d)
        except DjVE as exc:
            return _fehlerantwort(exc)
        return self._detail_antwort(kaution.pk)

    @action(detail=True, methods=['post'], url_path='raten')
    def raten(self, request, pk=None):
        gesperrt = _schalter_pruefen()
        if gesperrt is not None:
            return gesperrt
        kaution = self._hole(pk)
        if kaution is None:
            return self._nicht_gefunden()
        eingabe = MietKautionRatenSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        try:
            service.setze_raten(kaution, _raten_liste(eingabe.validated_data['raten']), request.user)
        except DjVE as exc:
            return _fehlerantwort(exc)
        return self._detail_antwort(kaution.pk)

    # ------------------------------------------------------------------ Eingang
    def _eingang_args(self, request):
        eingabe = MietKautionEingangSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        return eingabe.validated_data

    @action(detail=True, methods=['post'], url_path='eingang-vorschau')
    def eingang_vorschau(self, request, pk=None):
        kaution = self._hole(pk)
        if kaution is None:
            return self._nicht_gefunden()
        d = self._eingang_args(request)
        try:
            vorschau = service.vorschau_eingang(
                kaution, d['betrag'], d['datum'], kontoumsatz=d['kontoumsatz'], bank_sachkonto=d['bank_sachkonto'],
                ohne_kontoumsatz_grund=d['ohne_kontoumsatz_grund'],
            )
        except DjVE as exc:
            return _fehlerantwort(exc)
        return Response(_dezimal_als_text(vorschau))

    @action(detail=True, methods=['post'], url_path='eingang')
    def eingang(self, request, pk=None):
        gesperrt = _schalter_pruefen()
        if gesperrt is not None:
            return gesperrt
        kaution = self._hole(pk)
        if kaution is None:
            return self._nicht_gefunden()
        d = self._eingang_args(request)
        try:
            service.erfasse_eingang(
                kaution, d['betrag'], d['datum'], request.user, kontoumsatz=d['kontoumsatz'],
                bank_sachkonto=d['bank_sachkonto'], ohne_kontoumsatz_grund=d['ohne_kontoumsatz_grund'],
                vorschau_hash=d['vorschau_hash'] or None,
            )
        except DjVE as exc:
            return _fehlerantwort(exc)
        return self._detail_antwort(kaution.pk, status.HTTP_201_CREATED)

    # ------------------------------------------------------------------ Eroeffnungsbestand
    @action(detail=True, methods=['post'], url_path='eroeffnung-vorschau')
    def eroeffnung_vorschau(self, request, pk=None):
        kaution = self._hole(pk)
        if kaution is None:
            return self._nicht_gefunden()
        eingabe = MietKautionEroeffnungSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        try:
            vorschau = service.vorschau_eroeffnung(kaution, d['betrag'], d['stichtag'])
        except DjVE as exc:
            return _fehlerantwort(exc)
        return Response(_dezimal_als_text(vorschau))

    @action(detail=True, methods=['post'], url_path='eroeffnung')
    def eroeffnung(self, request, pk=None):
        gesperrt = _schalter_pruefen()
        if gesperrt is not None:
            return gesperrt
        kaution = self._hole(pk)
        if kaution is None:
            return self._nicht_gefunden()
        eingabe = MietKautionEroeffnungSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        try:
            service.lege_eroeffnung_an(
                kaution, d['betrag'], d['stichtag'], request.user,
                vorschau_hash=d['vorschau_hash'] or None, bestaetigt=d['bestaetigt'],
            )
        except DjVE as exc:
            return _fehlerantwort(exc)
        return self._detail_antwort(kaution.pk, status.HTTP_201_CREATED)

    # ------------------------------------------------------------------ Storno
    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        gesperrt = _schalter_pruefen()
        if gesperrt is not None:
            return gesperrt
        kaution = self._hole(pk)
        if kaution is None:
            return self._nicht_gefunden()
        eingabe = MietKautionStornoSerializer(data=request.data)
        eingabe.is_valid(raise_exception=True)
        d = eingabe.validated_data
        bewegung = MietKautionBewegung.objects.filter(pk=d['bewegung'], kaution=kaution).first()
        if bewegung is None:
            return Response({'error': 'Bewegung nicht gefunden (oder gehört nicht zu dieser Kaution).'},
                            status=status.HTTP_404_NOT_FOUND)
        try:
            service.storniere_bewegung(bewegung, request.user, d['grund'])
        except DjVE as exc:
            return _fehlerantwort(exc)
        return self._detail_antwort(kaution.pk)
