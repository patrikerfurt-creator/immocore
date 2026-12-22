from django.contrib import admin

from .models import (
    PersonStammdatenAenderung,
    PortalEinwilligung,
    PortalSepaMandatAenderung,
    PortalSession,
    PortalDokumentAbruf,
    PortalToken,
    PortalZugang,
    PortalZustellung,
    WerbeExport,
    PortoStaffel,
)


@admin.register(PortalZugang)
class PortalZugangAdmin(admin.ModelAdmin):
    list_display = ('person', 'status', 'aktiv', 'eingeladen_am',
                    'erstaktivierung_am', 'letzter_login')
    list_filter = ('aktiv',)
    search_fields = ('person__nachname', 'person__firmenname', 'person__personennummer')
    readonly_fields = ('erstellt_am', 'geaendert_am', 'ruht_seit')
    raw_id_fields = ('person',)


@admin.register(PortalToken)
class PortalTokenAdmin(admin.ModelAdmin):
    list_display = ('zugang', 'typ', 'gueltig_bis', 'verbraucht_am', 'erstellt_am')
    list_filter = ('typ',)
    # Das Token selbst ist das Geheimnis — es gehört nicht in eine
    # Übersichtsliste, die beiläufig auf einem Bildschirm offen liegt.
    exclude = ('token',)
    readonly_fields = ('erstellt_am',)
    raw_id_fields = ('zugang',)


@admin.register(PortalSession)
class PortalSessionAdmin(admin.ModelAdmin):
    list_display = ('zugang', 'gueltig_bis', 'letzter_zugriff', 'erstellt_am')
    exclude = ('token',)
    readonly_fields = ('erstellt_am',)
    raw_id_fields = ('zugang',)


@admin.register(PersonStammdatenAenderung)
class PersonStammdatenAenderungAdmin(admin.ModelAdmin):
    """Audit-Log — im Admin bewusst nur lesbar (GoBD-Nachvollziehbarkeit)."""

    list_display = ('zeitstempel', 'person', 'feld', 'alter_wert', 'neuer_wert', 'quelle')
    list_filter = ('feld', 'quelle')
    search_fields = ('person__nachname', 'person__firmenname')
    readonly_fields = ('person', 'feld', 'alter_wert', 'neuer_wert', 'quelle', 'zugang',
                       'zeitstempel')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PortalSepaMandatAenderung)
class PortalSepaMandatAenderungAdmin(admin.ModelAdmin):
    """Antrag und Nachweis einer Magic-Link-Mandatserteilung — nur lesbar."""

    list_display = ('mandatsreferenz', 'person', 'geltungsbereich', 'aktion',
                    'status', 'erstellt_am', 'bestaetigt_am')
    list_filter = ('status', 'aktion', 'geltungsbereich')
    search_fields = ('mandatsreferenz', 'iban')

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PortalEinwilligung)
class PortalEinwilligungAdmin(admin.ModelAdmin):
    """Einwilligungs-Nachweis — im Admin nur lesbar (append-only)."""

    list_display = ('zeitpunkt', 'person', 'art', 'wert', 'quelle', 'text_version')
    list_filter = ('art', 'wert', 'quelle')
    search_fields = ('person__nachname', 'person__firmenname')

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class NurLesenAdmin(admin.ModelAdmin):
    """Nachweis-Modelle: im Admin nur lesbar."""

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PortalZustellung)
class PortalZustellungAdmin(NurLesenAdmin):
    list_display = ('titel', 'person', 'zugang', 'quelle', 'bereitgestellt_am',
                    'benachrichtigt_am', 'zuerst_abgerufen_am', 'zurueckgezogen_am')
    list_filter = ('quelle', 'kopie_kanal', 'kopie_status')
    search_fields = ('titel', 'person__nachname', 'person__firmenname')


@admin.register(PortalDokumentAbruf)
class PortalDokumentAbrufAdmin(NurLesenAdmin):
    list_display = ('zeitpunkt', 'zustellung', 'zugang', 'art', 'ip')
    list_filter = ('art',)


@admin.register(PortoStaffel)
class PortoStaffelAdmin(NurLesenAdmin):
    list_display = ('gueltig_ab', 'bis_blatt', 'bezeichnung', 'preis_cent')
    list_filter = ('gueltig_ab',)


@admin.register(WerbeExport)
class WerbeExportAdmin(NurLesenAdmin):
    list_display = ('zeitpunkt', 'firma', 'anzahl_neu', 'anzahl_widerrufen', 'erstellt_von')
    list_filter = ('firma',)
