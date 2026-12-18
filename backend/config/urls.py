from django.contrib import admin
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def me_view(request):
    user = request.user
    gruppen = list(user.groups.values_list('name', flat=True))
    return Response({
        'id': user.id,
        'username': user.username,
        'email': user.email,
        'vorname': user.first_name,
        'nachname': user.last_name,
        'vollname': user.get_full_name(),
        'gruppen': gruppen,
        'is_superuser': user.is_superuser,
    })


_RESET_EMAIL = 'p.maurer@demme-immobilien.de'


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def reset_testdaten(request):
    if request.user.email != _RESET_EMAIL:
        from rest_framework import status as drf_status
        return Response({'detail': 'Nicht erlaubt.'}, status=drf_status.HTTP_403_FORBIDDEN)

    from django.db import transaction
    from django.db.models import Q
    from apps.buchhaltung.models import (
        Buchung, WiederkehrendeBuchungOP, WiederkehrendeBuchungVorlage,
        HausgeldSollstellung, HausgeldSollstellungslauf, LastschriftLauf,
        AutoLaufProtokoll, CamtImportLog, Kontoumsatz, BankImport,
        KreditorOP, SollstellungZahlung, OffenerPosten,
        MietZahlung, MietZahlungZuordnung, MietSollstellung, MietSollstellungPosition,
        MietSollstellungslauf, MietKaution, MietKautionBewegung, MietKautionRate,
        MietAutobuchungEntscheid, MietAutobuchungLauf,
    )
    from apps.abrechnung_wp.models import Wirtschaftsplan
    from apps.rechnungen.models import Rechnung

    counts = {}
    with transaction.atomic():
        # Reihenfolge streng nach PROTECT-Abhängigkeiten (Kind vor Eltern):
        #
        # AutoLaufProtokoll    → PROTECT → HausgeldSollstellungslauf
        # AutoLaufProtokoll    → PROTECT → LastschriftLauf
        # LastschriftLauf      → PROTECT → HausgeldSollstellungslauf
        # KreditorOP           → PROTECT → Rechnung   (war fehlend → blockierte Rechnung.delete)
        # KreditorOP           → PROTECT → Buchung    (war fehlend → blockierte Buchung.delete)
        # SollstellungZahlung  → PROTECT → HausgeldSollstellung (war fehlend → blockierte Sollstellung.delete)
        # SollstellungZahlung  → PROTECT → Buchung    (war fehlend → blockierte Buchung.delete)
        # OffenerPosten        → PROTECT → Buchung    (war fehlend → blockierte Buchung.delete)
        # Rechnung.op_buchung / aufwand_buchung → PROTECT → Buchung
        # Mietmodelle (Stufe 3/4): MietZahlungZuordnung → PROTECT → MietZahlung / MietSollstellung /
        #   MietSollstellungPosition / Buchung (buchung_netto, buchung_ust)
        # MietZahlung          → PROTECT → Buchung (Kopf, storno_buchung), LastschriftLauf, Kontoumsatz
        # Buchung.miet_zahlung / miet_sollstellung → PROTECT → MietZahlung / MietSollstellung
        #   (Zyklus MietZahlung <-> Buchung: Buchung-Referenzen zuerst lösen)
        # MietSollstellungPosition → PROTECT → MietSollstellung; MietSollstellung → PROTECT → MietSollstellungslauf,
        #   MietZahlung (bezug_zahlung), Kontoumsatz (gebuehr_kontoumsatz), Mahnung (mahnung)
        counts['auto_lauf_protokolle'],    _ = AutoLaufProtokoll.objects.all().delete()
        # Mietkaution (Stufe 4f-8a): Bewegung → PROTECT → Kontoumsatz / MietZahlung / Bewegung (storno_von); Buchung → PROTECT →
        # Bewegung. Verweise loesen, Storno-Bewegungen zuerst (storno_von), dann Bewegungen, Raten, Kautionen (Vertraege bleiben).
        Buchung.objects.filter(miet_kaution_bewegung__isnull=False).update(miet_kaution_bewegung=None)
        MietKautionBewegung.objects.filter(typ='storno').delete()
        counts['miet_kaution_bewegungen'], _ = MietKautionBewegung.objects.all().delete()
        counts['miet_kaution_raten'],      _ = MietKautionRate.objects.all().delete()
        counts['miet_kautionen'],          _ = MietKaution.objects.all().delete()
        # Auto-Buchung Mieter (Stufe 4f-9a): Entscheid → PROTECT → Kontoumsatz / MietZahlung; Lauf → PROTECT → Objekt. Zuerst loeschen.
        # (Das unveraenderliche Einstellungsprotokoll bleibt bewusst bestehen: Objekte werden nicht geloescht.)
        counts['miet_autobuchung_entscheide'], _ = MietAutobuchungEntscheid.objects.all().delete()
        counts['miet_autobuchung_laeufe'],     _ = MietAutobuchungLauf.objects.all().delete()
        # Mietmodelle vor Buchung / LastschriftLauf / Kontoumsatz (Mietvertraege, Personenkonten bleiben)
        counts['miet_zahlung_zuordnungen'], _ = MietZahlungZuordnung.objects.all().delete()
        Buchung.objects.filter(Q(miet_zahlung__isnull=False) | Q(miet_sollstellung__isnull=False)).update(
            miet_zahlung=None, miet_sollstellung=None,
        )
        # Sollstellungen VOR den Zahlungen: Nebenforderungen (Stufe 4d-2) halten MietSollstellung.bezug_zahlung
        # (PROTECT -> MietZahlung) und gebuehr_kontoumsatz (PROTECT -> Kontoumsatz).
        counts['miet_sollstellung_positionen'], _ = MietSollstellungPosition.objects.all().delete()
        counts['miet_sollstellungen'],     _ = MietSollstellung.objects.all().delete()
        counts['miet_zahlungen'],          _ = MietZahlung.objects.all().delete()
        counts['miet_sollstellungslaeufe'], _ = MietSollstellungslauf.objects.all().delete()
        # WiederkehrendeBuchungOP → PROTECT → KreditorOP + Buchung: muss vor KreditorOP kommen
        counts['wkz_ops'],                 _ = WiederkehrendeBuchungOP.objects.all().delete()
        # KreditorOP zuerst: schützt Rechnung UND Buchung vor Löschung
        counts['kreditor_ops'],            _ = KreditorOP.objects.all().delete()
        counts['wkz_vorlagen'],            _ = WiederkehrendeBuchungVorlage.objects.all().delete()
        # SollstellungZahlung: schützt HausgeldSollstellung UND Buchung vor Löschung
        counts['sollstellung_zahlungen'],  _ = SollstellungZahlung.objects.all().delete()
        # OffenerPosten: schützt Buchung vor Löschung
        counts['offene_posten'],           _ = OffenerPosten.objects.all().delete()
        counts['lastschrift_laeufe'],      _ = LastschriftLauf.objects.all().delete()
        counts['hausgeld_sollstellungen'], _ = HausgeldSollstellung.objects.all().delete()
        counts['hausgeld_laeufe'],         _ = HausgeldSollstellungslauf.objects.all().delete()
        counts['wirtschaftsplaene'],       _ = Wirtschaftsplan.objects.all().delete()
        # Buchung.eingangsrechnung (Stufe 5b, PROTECT -> Rechnung): Verweis loesen. Die Vorsteuer-Beine (steuer_kz
        # 'vorsteuer') brauchen den Verweis per CheckConstraint, sie werden hier geloescht; sonstige Beine behalten
        # ihre Buchung (geht unten mit Buchung.all().delete()).
        Buchung.objects.filter(eingangsrechnung__isnull=False, steuer_kz='vorsteuer').delete()
        Buchung.objects.filter(eingangsrechnung__isnull=False).update(eingangsrechnung=None)
        counts['rechnungen'],              _ = Rechnung.objects.all().delete()
        # E-Banking: CamtImportLog, Kontoumsatz (+ BankErkennungsLog via CASCADE), BankImport
        counts['camt_logs'],               _ = CamtImportLog.objects.all().delete()
        counts['kontoumsaetze'],           _ = Kontoumsatz.objects.all().delete()
        counts['bank_importe'],            _ = BankImport.objects.all().delete()
        counts['buchungen'],               _ = Buchung.objects.all().delete()

    return Response({'ok': True, 'geloescht': counts})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def iban_check(request):
    iban_raw = request.query_params.get('iban', '').replace(' ', '').upper()
    if not iban_raw:
        return Response({'valid': False, 'error': 'Keine IBAN angegeben'})
    try:
        from schwifty import IBAN
        iban = IBAN(iban_raw)
        bic = ''
        bank_name = ''
        try:
            bic_obj = iban.bic
            if bic_obj:
                bic = str(bic_obj)
                bank_name = getattr(bic_obj, 'bank_name', '') or ''
        except Exception:
            pass
        return Response({'valid': True, 'iban': str(iban), 'bic': bic, 'bank_name': bank_name})
    except Exception as e:
        return Response({'valid': False, 'error': str(e)})

API_PREFIX = 'api/v1/'

urlpatterns = [
    path('admin/', admin.site.urls),

    # Auth
    path(API_PREFIX + 'auth/token/', TokenObtainPairView.as_view(), name='token_obtain_pair'),
    path(API_PREFIX + 'auth/token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),

    # Import-Seiten
    path('import/einheiten/', login_required(lambda req: render(req, 'einheiten_import.html')), name='einheiten-import'),
    path('import/konten/', login_required(lambda req: render(req, 'konten_import.html')), name='konten-import'),

    # Browsable API Login (nur im DEBUG-Modus genutzt)
    path('api-auth/', include('rest_framework.urls')),

    # Apps
    path(API_PREFIX, include('apps.objekte.urls')),
    path(API_PREFIX, include('apps.personen.urls')),
    path(API_PREFIX, include('apps.konten.urls')),
    path(API_PREFIX, include('apps.buchhaltung.urls')),
    path(API_PREFIX, include('apps.rechnungen.urls')),
    path(API_PREFIX, include('apps.prozesse.urls')),
    path(API_PREFIX, include('apps.dokumente.urls')),
    path(API_PREFIX, include('apps.vorgaenge.urls')),
    path(API_PREFIX, include('apps.handwerker.urls')),
    path(API_PREFIX, include('apps.massenimport.urls')),
    path(API_PREFIX, include('apps.mitarbeiter.urls')),
    path(API_PREFIX, include('apps.abrechnung_wp.urls')),
    path(API_PREFIX, include('apps.versammlung.urls')),
    path(API_PREFIX, include('apps.korrespondenz.urls')),
    path(API_PREFIX, include('apps.portal.urls')),
    path(API_PREFIX + 'iban-check/', iban_check, name='iban-check'),
    path(API_PREFIX + 'me/', me_view, name='me'),
    path(API_PREFIX + 'reset-testdaten/', reset_testdaten, name='reset-testdaten'),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
