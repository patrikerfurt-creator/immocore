from django.contrib import admin
from .models import Ablageregel, Aktenregister, Dokument


@admin.register(Aktenregister)
class AktenregisterAdmin(admin.ModelAdmin):
    """Pflege der Aktengliederung.

    Bewusst im Admin und nicht als Code-Konstante: welche Register eine
    Verwaltung fuehrt, ist ihre eigene Ordnung. Die Reihenfolge steuert
    ``sortierung`` — sie bestimmt, wie die Akte aufgeblaettert wird.
    """
    list_display = ['code', 'bezeichnung', 'aktenart', 'eltern',
                    'sortierung', 'aktiv', 'anzahl_dokumente']
    list_filter = ['aktenart', 'aktiv']
    search_fields = ['code', 'bezeichnung', 'hinweis']
    list_editable = ['sortierung', 'aktiv']
    ordering = ['sortierung', 'code']

    @admin.display(description='Dokumente')
    def anzahl_dokumente(self, obj):
        return obj.dokumente.count()


@admin.register(Dokument)
class DokumentAdmin(admin.ModelAdmin):
    list_display = [
        'dateiname', 'register', 'dokument_datum', 'objekt',
        'einheit', 'hochgeladen_von', 'hochgeladen_am'
    ]
    list_filter = ['register_quelle', 'register', 'kategorie', 'objekt']
    search_fields = ['dateiname', 'kategorie', 'beschreibung']
    ordering = ['-hochgeladen_am']
    readonly_fields = ['hochgeladen_am']


@admin.register(Ablageregel)
class AblageregelAdmin(admin.ModelAdmin):
    """Welche Unterlage automatisch in welches Register kommt.

    Nur fuer eindeutige Faelle — eine falsch einsortierte Unterlage findet
    niemand wieder. Wirkt auf neu entstehende Dokumente; fuer den Bestand
    ``manage.py ablageregeln_anwenden`` laufen lassen.
    """
    list_display = ['merkmal', 'wert', 'aktenart', 'register', 'aktiv', 'hinweis']
    list_filter = ['merkmal', 'aktenart', 'aktiv']
    search_fields = ['wert', 'hinweis', 'register__code', 'register__bezeichnung']
    list_editable = ['aktiv']
    autocomplete_fields = ['register']
