from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    AbmeldenView,
    BankverbindungView,
    EmailAendernView,
    EmailBestaetigenView,
    IbanPruefenView,
    MagicLinkAnfordernView,
    MagicLinkEinloesenView,
    MeineDatenView,
    MeineEinheitenView,
    SepaMandatAnfordernView,
    SepaMandatBestaetigenView,
    SepaMandatStatusView,
    SepaMandatVorschauView,
)
from .views_eigentuemer import EigentuemerView, KontextView
from .views_einwilligung import (
    EinwilligungView,
    ZustellungAendernView,
    ZustellungWiderrufenView,
)
from .views_postfach import PortalDokumentDateiView, PortalDokumenteView
from .views_listen_verwaltung import (
    PostkopienCsvView,
    PostkopienListeView,
    WerbeExportCsvView,
    WerbeExportListeView,
    WerbeGesamtlisteView,
)
from .views_postfach_verwaltung import PortalZustellungViewSet, PortoStaffelViewSet
from .views_konto import PortalFaelligkeitenView, PortalSaldoView
from .views_sammeleinladung import (
    SammeleinladungDetailView,
    SammeleinladungListeView,
    SammeleinladungVorschauView,
)
from .views_verwaltung import PortalZugangViewSet
from .views_vorgaenge import (
    PortalVorgangAntwortView,
    PortalVorgaengeView,
    PortalVorgangDetailView,
    PortalVorgangTypenView,
)

router = DefaultRouter()
# Interner Bereich — klar getrennt von den Portal-Routen unterhalb von
# 'portal/', damit an der URL ablesbar ist, welche Authentifizierung gilt.
router.register(
    r'portal-verwaltung/zugaenge', PortalZugangViewSet, basename='portal-zugaenge',
)
router.register(
    r'portal-verwaltung/zustellungen', PortalZustellungViewSet, basename='portal-zustellungen',
)
router.register(
    r'portal-verwaltung/porto-staffel', PortoStaffelViewSet, basename='portal-porto-staffel',
)

urlpatterns = router.urls + [
    path('portal-verwaltung/sammeleinladung/vorschau/', SammeleinladungVorschauView.as_view(),
         name='portal-sammeleinladung-vorschau'),
    path('portal-verwaltung/sammeleinladung/', SammeleinladungListeView.as_view(),
         name='portal-sammeleinladung'),
    path('portal-verwaltung/sammeleinladung/<uuid:protokoll_id>/',
         SammeleinladungDetailView.as_view(), name='portal-sammeleinladung-detail'),
    path('portal-verwaltung/postkopien/', PostkopienListeView.as_view(),
         name='portal-postkopien'),
    path('portal-verwaltung/postkopien/csv/', PostkopienCsvView.as_view(),
         name='portal-postkopien-csv'),
    path('portal-verwaltung/werbe-export/', WerbeExportListeView.as_view(),
         name='portal-werbe-export'),
    path('portal-verwaltung/werbe-export/gesamtliste/', WerbeGesamtlisteView.as_view(),
         name='portal-werbe-gesamtliste'),
    path('portal-verwaltung/werbe-export/<uuid:export_id>/csv/', WerbeExportCsvView.as_view(),
         name='portal-werbe-export-csv'),
    path('portal/auth/magic-link/request/', MagicLinkAnfordernView.as_view(),
         name='portal-magic-link-request'),
    path('portal/auth/magic-link/verify/', MagicLinkEinloesenView.as_view(),
         name='portal-magic-link-verify'),
    path('portal/auth/logout/', AbmeldenView.as_view(), name='portal-logout'),

    path('portal/kontext/', KontextView.as_view(), name='portal-kontext'),
    path('portal/eigentuemer/<uuid:eigentuemer_id>/', EigentuemerView.as_view(),
         name='portal-eigentuemer'),
    path('portal/meine-einheiten/', MeineEinheitenView.as_view(),
         name='portal-meine-einheiten'),
    path('portal/meine-daten/', MeineDatenView.as_view(), name='portal-meine-daten'),
    # Reihenfolge unkritisch (keine überlappenden Präfixe), aber die
    # spezielleren Routen stehen bewusst nach der Basisroute.
    path('portal/meine-daten/email/', EmailAendernView.as_view(),
         name='portal-email-aendern'),
    path('portal/meine-daten/email/bestaetigen/', EmailBestaetigenView.as_view(),
         name='portal-email-bestaetigen'),
    path('portal/meine-daten/bankverbindung/', BankverbindungView.as_view(),
         name='portal-bankverbindung'),
    path('portal/einwilligung/', EinwilligungView.as_view(), name='portal-einwilligung'),
    path('portal/meine-daten/zustellung/', ZustellungAendernView.as_view(),
         name='portal-zustellung-aendern'),
    path('portal/meine-daten/zustellung/widerrufen/', ZustellungWiderrufenView.as_view(),
         name='portal-zustellung-widerrufen'),
    path('portal/dokumente/', PortalDokumenteView.as_view(), name='portal-dokumente'),
    path('portal/dokumente/<uuid:zustellung_id>/datei/', PortalDokumentDateiView.as_view(),
         name='portal-dokument-datei'),
    path('portal/iban-check/', IbanPruefenView.as_view(), name='portal-iban-check'),

    # SEPA-Lastschriftmandat (Architektur-Entscheid Portal-SEPA-Mandat). Die
    # Bestätigung wirkt erst auf den POST, die Vorschau (GET) verbraucht den
    # Token nicht.
    path('portal/sepa-mandat/', SepaMandatStatusView.as_view(),
         name='portal-sepa-mandat-status'),
    path('portal/sepa-mandat/anfordern/', SepaMandatAnfordernView.as_view(),
         name='portal-sepa-mandat-anfordern'),
    path('portal/sepa-mandat/bestaetigen/<str:token>/', SepaMandatVorschauView.as_view(),
         name='portal-sepa-mandat-vorschau'),
    path('portal/sepa-mandat/bestaetigen/', SepaMandatBestaetigenView.as_view(),
         name='portal-sepa-mandat-bestaetigen'),

    # Vorgänge (Spec Portal-Erweiterung v1.1, Kap. 4/5). 'vorgang-typen'
    # steht vor der Detailroute — keine überlappenden Präfixe, aber die
    # Lesbarkeit folgt der Reihenfolge im Formular.
    path('portal/vorgang-typen/', PortalVorgangTypenView.as_view(),
         name='portal-vorgang-typen'),
    path('portal/vorgaenge/', PortalVorgaengeView.as_view(), name='portal-vorgaenge'),
    path('portal/vorgaenge/<uuid:vorgang_id>/', PortalVorgangDetailView.as_view(),
         name='portal-vorgang-detail'),
    path('portal/vorgaenge/<uuid:vorgang_id>/antwort/', PortalVorgangAntwortView.as_view(),
         name='portal-vorgang-antwort'),

    # Konto-Reiter (Spec Portal-Erweiterung v1.1, Kap. 6/7). Bewusst ohne
    # ID im Pfad: die Zuordnung kommt ausschließlich aus der Sitzung, damit
    # eine geratene fremde ID nichts erreichen kann.
    path('portal/personenkonto/saldo/', PortalSaldoView.as_view(), name='portal-saldo'),
    path('portal/faelligkeiten/', PortalFaelligkeitenView.as_view(),
         name='portal-faelligkeiten'),
]
