from django.contrib import admin
from .models import (
    Buchung, BankImport, Jahresabrechnung, EinzelAbrechnung,
    MietSollstellung, MietSollstellungPosition, MietSollstellungslauf,
    MietZahlung, MietZahlungZuordnung,
)


@admin.register(Buchung)
class BuchungAdmin(admin.ModelAdmin):
    list_display = ['buchungsdatum', 'betrag', 'status', 'objekt', 'belegnr', 'erstellt_von']
    list_filter = ['status', 'objekt', 'buchungsdatum']
    search_fields = ['belegnr', 'verwendungszweck']
    ordering = ['-buchungsdatum', '-erstellt_am']
    date_hierarchy = 'buchungsdatum'


@admin.register(BankImport)
class BankImportAdmin(admin.ModelAdmin):
    list_display = [
        'buchungsdatum', 'betrag', 'auftraggeber_name', 'auftraggeber_iban',
        'status', 'objekt'
    ]
    list_filter = ['status', 'objekt', 'buchungsdatum']
    search_fields = ['auftraggeber_name', 'auftraggeber_iban', 'verwendungszweck']
    ordering = ['-buchungsdatum', '-importiert_am']
    readonly_fields = ['sha256_hash', 'importiert_am']


@admin.register(Jahresabrechnung)
class JahresabrechnungAdmin(admin.ModelAdmin):
    list_display = ['wirtschaftsjahr', 'objekt', 'status', 'erstellungsdatum', 'erstellt_von']
    list_filter = ['status', 'objekt', 'wirtschaftsjahr']
    ordering = ['-wirtschaftsjahr', 'objekt__bezeichnung']


@admin.register(EinzelAbrechnung)
class EinzelAbrechnungAdmin(admin.ModelAdmin):
    list_display = [
        'jahresabrechnung', 'einheit', 'hausgeld_soll_gesamt',
        'kostenanteil_gesamt', 'abrechnungsergebnis', 'sollstellung'
    ]
    list_filter = ['jahresabrechnung__objekt', 'jahresabrechnung__wirtschaftsjahr']
    search_fields = ['einheit__einheit_nr']
    ordering = ['jahresabrechnung__wirtschaftsjahr', 'einheit__einheit_nr']


class _NurLesenAdmin(admin.ModelAdmin):
    """Read-only-Admin: Miet-Sollstellungen entstehen und ändern sich ausschließlich über den Service."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class MietSollstellungPositionInline(admin.TabularInline):
    model = MietSollstellungPosition
    extra = 0
    can_delete = False
    readonly_fields = [
        'ba', 'erloeskonto', 'ust_konto', 'netto', 'ust_satz', 'ust_betrag', 'brutto', 'ist_betrag_split',
    ]

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(MietSollstellungslauf)
class MietSollstellungslaufAdmin(_NurLesenAdmin):
    list_display = ['objekt', 'periode', 'status', 'anzahl', 'summe_brutto', 'erstellt_am', 'erstellt_von']
    list_filter = ['status', 'objekt']
    ordering = ['-periode']


@admin.register(MietSollstellung)
class MietSollstellungAdmin(_NurLesenAdmin):
    list_display = [
        'opos_nr', 'objekt', 'mietvertrag', 'periode', 'summe_netto', 'summe_ust',
        'summe_brutto', 'ist_betrag', 'status_cached', 'storniert_am',
    ]
    list_filter = ['objekt', 'buchungsmethode', 'status_cached']
    search_fields = ['opos_nr', 'mietvertrag__vertragsnummer']
    ordering = ['-periode']
    inlines = [MietSollstellungPositionInline]


class MietZahlungZuordnungInline(admin.TabularInline):
    model = MietZahlungZuordnung
    extra = 0
    can_delete = False
    readonly_fields = [
        'sollstellung', 'position', 'betrag', 'netto_teil', 'ust_teil', 'tilgungsstufe',
        'verrechnet_am', 'buchung_netto', 'buchung_ust', 'storniert_am', 'storniert_von', 'storno_grund',
    ]

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(MietZahlung)
class MietZahlungAdmin(_NurLesenAdmin):
    list_display = [
        'zahlungsdatum', 'objekt', 'mietvertrag', 'betrag', 'betrag_zugeordnet', 'betrag_ausgezahlt',
        'quelle', 'status', 'erstellt_am',
    ]
    list_filter = ['status', 'quelle', 'objekt']
    ordering = ['-zahlungsdatum']
    inlines = [MietZahlungZuordnungInline]


@admin.register(MietZahlungZuordnung)
class MietZahlungZuordnungAdmin(_NurLesenAdmin):
    list_display = ['zahlung', 'sollstellung', 'position', 'betrag', 'netto_teil', 'ust_teil', 'tilgungsstufe', 'storniert_am']
    list_filter = ['tilgungsstufe']
