from django.contrib import admin

from .models import EpostboxUebertragung


@admin.register(EpostboxUebertragung)
class EpostboxUebertragungAdmin(admin.ModelAdmin):
    list_display = (
        'remote_dateiname', 'status', 'auftragsnummer', 'seiten',
        'hochgeladen_am', 'rueckmeldung_am', 'aufgabe_gemeldet',
    )
    list_filter = ('status', 'aufgabe_gemeldet')
    search_fields = ('remote_dateiname', 'auftragsnummer', 'lokaler_pfad')
    readonly_fields = [f.name for f in EpostboxUebertragung._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
