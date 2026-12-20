from django.urls import path
from rest_framework.routers import DefaultRouter
from .views import (
    BuchungsartViewSet,
    BuchungViewSet,
    BuchungsstapelViewSet,
    OffenerPostenViewSet,
    CamtImportEinstellungViewSet, CamtImportLogViewSet,
    ImportOrdnerEinstellungViewSet, KontoumsatzViewSet,
    EBankingBuchungViewSet, BankMatchRegelViewSet, KreditorOPViewSet,
    MahnlaufViewSet, MietMahnlaufStatusView, MahnungViewSet, MahnsperreViewSet,
    ForderungsfallViewSet, BasiszinssatzViewSet,
    RAPPositionViewSet, RAPAufloesungViewSet,
    BankImportViewSet,
    JahresabrechnungViewSet, EinzelAbrechnungViewSet,
    LastschriftLaufViewSet,
    WirtschaftsjahrViewSet,
    HausgeldSollstellungslaufViewSet, HausgeldSollstellungViewSet,
    MietSaldovortragViewSet, MietSollstellungslaufViewSet, MietSollstellungViewSet, MietZahlungViewSet,
    MietLastschriftLaufViewSet,
    MietRuecklastschriftHinweisViewSet,
    AutoLaufProtokollViewSet,
    SepaZahlungslaufViewSet,
    UStVoranmeldungViewSet,
    UStFinanzamtZahlungViewSet,
)
from .views_miet_autobuchung import (
    MietAutobuchungEntscheidViewSet, MietAutobuchungLaufViewSet, ObjektMietAutobuchungLaufView, ObjektMietAutobuchungView,
)
from .views_bk_stammdaten import BKKostenartViewSet, BKKostenzuordnungViewSet, ObjektBKStammdatenView, ObjektBKVorbelegungView
from .views_bk_abrechnung import (
    BKAbrechnungViewSet, BKMieterabrechnungPdfView, BKMieterabrechnungVersandManuellView, BKMieterabrechnungZugangView, ObjektBKAbrechnungenView,
)
from .views_miet_kaution import MietKautionViewSet
from .views_miet_guthaben_auszahlung import MietGuthabenAuszahlungViewSet
from .views_vorsteuer_ausgleich import VorsteuerAusgleichViewSet
from .views_vorsteuer_schluessel import VorsteuerSchluesselViewSet
from .views_wkz import (
    WKZVorlageViewSet,
    WKZOPViewSet,
    WKZForecastViewSet,
    KreditorWKZVorlagenViewSet,
)

router = DefaultRouter()
router.register(r'buchungsarten', BuchungsartViewSet, basename='buchungsarten')
router.register(r'buchungen', BuchungViewSet, basename='buchungen')
router.register(r'buchungsstapel', BuchungsstapelViewSet, basename='buchungsstapel')
router.register(r'offene-posten', OffenerPostenViewSet, basename='offene-posten')
router.register(r'camt-einstellungen', CamtImportEinstellungViewSet, basename='camt-einstellungen')
router.register(r'camt-logs', CamtImportLogViewSet, basename='camt-logs')
router.register(r'import-ordner', ImportOrdnerEinstellungViewSet, basename='import-ordner')
router.register(r'kontoumsaetze', KontoumsatzViewSet, basename='kontoumsaetze')
router.register(r'e-banking/bank-buchungen', EBankingBuchungViewSet, basename='e-banking-buchungen')
router.register(r'e-banking/bank-match-regeln', BankMatchRegelViewSet, basename='e-banking-match-regeln')
router.register(r'e-banking/kreditor-ops', KreditorOPViewSet, basename='e-banking-kreditor-ops')
router.register(r'mahnlaeufe', MahnlaufViewSet, basename='mahnlaeufe')
router.register(r'mahnungen', MahnungViewSet, basename='mahnungen')
router.register(r'mahnsperren', MahnsperreViewSet, basename='mahnsperren')
router.register(r'forderungsfaelle', ForderungsfallViewSet, basename='forderungsfaelle')
router.register(r'basiszinssaetze', BasiszinssatzViewSet, basename='basiszinssaetze')
router.register(r'rap-positionen', RAPPositionViewSet, basename='rap-positionen')
router.register(r'rap-aufloesungen', RAPAufloesungViewSet, basename='rap-aufloesungen')
router.register(r'bank-importe', BankImportViewSet, basename='bank-importe')
router.register(r'jahresabrechnungen', JahresabrechnungViewSet, basename='jahresabrechnungen')
router.register(r'einzelabrechnungen', EinzelAbrechnungViewSet, basename='einzelabrechnungen')
router.register(r'lastschrift-laeufe', LastschriftLaufViewSet, basename='lastschrift-laeufe')
router.register(r'wirtschaftsjahre',        WirtschaftsjahrViewSet,            basename='wirtschaftsjahre')
router.register(r'hg-laeufe',               HausgeldSollstellungslaufViewSet,  basename='hg-laeufe')
router.register(r'hg-sollstellungen',       HausgeldSollstellungViewSet,       basename='hg-sollstellungen')
router.register(r'miet-laeufe',             MietSollstellungslaufViewSet,      basename='miet-laeufe')
router.register(r'miet-sollstellungen',     MietSollstellungViewSet,           basename='miet-sollstellungen')
router.register(r'miet-saldovortraege',     MietSaldovortragViewSet,           basename='miet-saldovortraege')
router.register(r'miet-zahlungen',          MietZahlungViewSet,                basename='miet-zahlungen')
router.register(r'miet-kautionen',          MietKautionViewSet,                basename='miet-kautionen')
router.register(r'miet-guthaben-auszahlungen', MietGuthabenAuszahlungViewSet,  basename='miet-guthaben-auszahlungen')
router.register(r'miet-autobuchung/entscheide', MietAutobuchungEntscheidViewSet, basename='miet-autobuchung-entscheide')
router.register(r'miet-autobuchung/laeufe',     MietAutobuchungLaufViewSet,      basename='miet-autobuchung-laeufe')
router.register(r'bk/kostenarten',          BKKostenartViewSet,                basename='bk-kostenarten')
router.register(r'bk/kostenzuordnungen',    BKKostenzuordnungViewSet,          basename='bk-kostenzuordnungen')
router.register(r'bk/abrechnungen',         BKAbrechnungViewSet,               basename='bk-abrechnungen')
router.register(r'ust-voranmeldungen',      UStVoranmeldungViewSet,            basename='ust-voranmeldungen')
router.register(r'ust-finanzamt-zahlungen', UStFinanzamtZahlungViewSet,        basename='ust-finanzamt-zahlungen')
router.register(r'vorsteuer-schluessel',    VorsteuerSchluesselViewSet,        basename='vorsteuer-schluessel')
router.register(r'vorsteuer-ausgleiche',    VorsteuerAusgleichViewSet,         basename='vorsteuer-ausgleiche')
router.register(r'miet-lastschriftlaeufe',  MietLastschriftLaufViewSet,        basename='miet-lastschriftlaeufe')
router.register(r'miet-ruecklastschrift-hinweise', MietRuecklastschriftHinweisViewSet, basename='miet-ruecklastschrift-hinweise')
router.register(r'auto-lauf-protokolle',    AutoLaufProtokollViewSet,           basename='auto-lauf-protokolle')
router.register(r'sepa-zahlungslaeufe',     SepaZahlungslaufViewSet,            basename='sepa-zahlungslaeufe')

# WKZ-Vorlagen (flache Endpunkte)
router.register(r'wkz-vorlagen', WKZVorlageViewSet, basename='wkz-vorlagen')
router.register(r'wkz-ops', WKZOPViewSet, basename='wkz-ops')

urlpatterns = router.urls + [
    path('miet-mahnlaeufe/status/', MietMahnlaufStatusView.as_view(), name='miet-mahnlauf-status'),
    # Auto-Buchung Mieterzahlungen (Stufe 4f-9a): Status/Moduswechsel und „Lauf jetzt“ je Objekt
    path('objekte/<str:pk>/miet-autobuchung/', ObjektMietAutobuchungView.as_view(), name='objekt-miet-autobuchung'),
    path('objekte/<str:pk>/miet-autobuchung/lauf/', ObjektMietAutobuchungLaufView.as_view(), name='objekt-miet-autobuchung-lauf'),
    # Betriebskostenabrechnung Mieter (Phase 6a): Stammdaten je Objekt
    path('objekte/<str:pk>/bk-stammdaten/', ObjektBKStammdatenView.as_view(), name='objekt-bk-stammdaten'),
    path('objekte/<str:pk>/bk-stammdaten/uebernehme-vorbelegung/', ObjektBKVorbelegungView.as_view(), name='objekt-bk-vorbelegung'),
    # Betriebskostenabrechnung Mieter (Phase 6b-1): Abrechnungen je Objekt anlegen/auflisten
    path('objekte/<str:pk>/bk-abrechnungen/', ObjektBKAbrechnungenView.as_view(), name='objekt-bk-abrechnungen'),
    # Betriebskostenabrechnung Mieter (Phase 6d-1): Abrechnungsdokument je Mieter als PDF (final aus dem DMS oder Entwurf)
    path('bk/mieterabrechnungen/<str:pk>/pdf/', BKMieterabrechnungPdfView.as_view(), name='bk-mieterabrechnung-pdf'),
    # Betriebskostenabrechnung Mieter (Phase 6d-3): Versand ausserhalb des Systems und Zugang erfassen
    path('bk/mieterabrechnungen/<str:pk>/versand-manuell/', BKMieterabrechnungVersandManuellView.as_view(), name='bk-mieterabrechnung-versand-manuell'),
    path('bk/mieterabrechnungen/<str:pk>/zugang/', BKMieterabrechnungZugangView.as_view(), name='bk-mieterabrechnung-zugang'),
    # Nested: /objekte/{objekt_pk}/wkz-vorlagen/ und /objekte/{objekt_pk}/wkz-forecast/
    path(
        'objekte/<str:objekt_pk>/wkz-vorlagen/',
        WKZVorlageViewSet.as_view({'get': 'list', 'post': 'create'}),
        name='objekt-wkz-vorlagen',
    ),
    path(
        'objekte/<str:objekt_pk>/wkz-forecast/',
        WKZForecastViewSet.as_view({'get': 'list'}),
        name='objekt-wkz-forecast',
    ),
    # /kreditoren/{kreditor_pk}/wkz-vorlagen/
    path(
        'kreditoren/<str:kreditor_pk>/wkz-vorlagen/',
        KreditorWKZVorlagenViewSet.as_view({'get': 'list'}),
        name='kreditor-wkz-vorlagen',
    ),
]
