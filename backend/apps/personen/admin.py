from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.forms.models import BaseInlineFormSet
from .models import SEPAMandat, Person, EigentumsVerhaeltnis, HausgeldHistorie, Mietvertrag, Mietstaffel
from .services import bk_vertrag
from .services.miet_sperren import staffel_loeschsperre


class PersonAdminForm(forms.ModelForm):
    class Meta:
        model = Person
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['ibans'].required = False
        self.fields['ibans'].initial = []


@admin.register(SEPAMandat)
class SEPAMandatAdmin(admin.ModelAdmin):
    list_display = ['mandatsreferenz', 'iban', 'person', 'eigentumsverhaeltnis',
                    'mietvertrag', 'quelle', 'unterzeichnet_am', 'aktiv']
    list_filter = ['aktiv', 'quelle']
    search_fields = ['mandatsreferenz', 'iban', 'person__nachname', 'person__vorname',
                     'person__firmenname']
    raw_id_fields = ['person', 'eigentumsverhaeltnis', 'mietvertrag']
    ordering = ['-unterzeichnet_am']


@admin.register(Person)
class PersonAdmin(admin.ModelAdmin):
    form = PersonAdminForm
    list_display = ['name', 'person_typ', 'email', 'telefon', 'ist_firma',
                    'zustellungsbevollmaechtigter']
    list_filter = ['person_typ', 'ist_firma']
    search_fields = ['vorname', 'nachname', 'firmenname', 'email']
    ordering = ['nachname', 'vorname', 'firmenname']
    autocomplete_fields = ['zustellungsbevollmaechtigter']


@admin.register(EigentumsVerhaeltnis)
class EigentumsVerhaeltnisAdmin(admin.ModelAdmin):
    list_display = ['person', 'einheit', 'beginn', 'ende', 'ist_aktiv']
    list_filter = ['einheit__objekt']
    search_fields = ['person__nachname', 'person__vorname', 'person__firmenname']
    ordering = ['-beginn']

    @admin.display(boolean=True, description='Aktiv')
    def ist_aktiv(self, obj):
        return obj.ist_aktiv


@admin.register(HausgeldHistorie)
class HausgeldHistorieAdmin(admin.ModelAdmin):
    list_display = ['eigentumsverhaeltnis', 'betrag', 'gueltig_ab', 'erstellt_von']
    list_filter = ['gueltig_ab']
    search_fields = ['eigentumsverhaeltnis__person__nachname']
    ordering = ['-gueltig_ab']


class MietstaffelInlineFormSet(BaseInlineFormSet):
    """Verhindert das Loeschen bereits gestellter Staffelstufen (Stufe 3, Design F).

    Anlegen/Aendern faengt ``Mietstaffel.clean()`` ab; geloeschte Formulare werden von
    ``clean()`` nicht validiert, deshalb die explizite Pruefung hier.
    """

    def clean(self):
        super().clean()
        for form in self.forms:
            cleaned = getattr(form, 'cleaned_data', None)
            if cleaned and cleaned.get('DELETE') and form.instance.pk and not form.instance._state.adding:
                meldung = staffel_loeschsperre(form.instance)
                if meldung:
                    raise ValidationError(meldung)


class MietstaffelInline(admin.TabularInline):
    model = Mietstaffel
    formset = MietstaffelInlineFormSet
    extra = 0
    ordering = ['gueltig_ab']


@admin.register(Mietvertrag)
class MietvertragAdmin(admin.ModelAdmin):
    inlines = [MietstaffelInline]
    list_display = [
        'vertragsnummer', 'mieter', 'einheit', 'beginn', 'ende', 'kaltmiete',
        'status', 'umsatzsteuer_option', 'schuldner_typ',
    ]
    list_filter = ['einheit__objekt', 'schuldner_typ']
    search_fields = ['mieter__nachname', 'mieter__vorname', 'mieter__firmenname']
    readonly_fields = ['vertragsnummer']
    ordering = ['-beginn']

    def get_readonly_fields(self, request, obj=None):
        """Nach Aufnahme in eine BK-Abrechnung sind Umlagemodell, Art und Kostenarten schreibgeschützt (die M2M kann clean() nicht prüfen)."""
        felder = list(super().get_readonly_fields(request, obj))
        if obj is not None and obj.pk is not None and bk_vertrag.ist_in_bk_abrechnung(obj):
            felder += list(bk_vertrag.GESPERRTE_FELDER_IN_ABRECHNUNG) + ['bk_kostenarten']
        if obj is not None and bk_vertrag.hat_verbuchte_bk_abrechnung(obj):
            felder += list(bk_vertrag.GESPERRTE_FELDER_NACH_VERBUCHUNG)      # Stufe 6c-4; das Vertragsende bleibt aenderbar (clean() prueft die Sonderregel)
        return felder

    def save_model(self, request, obj, form, change):
        """Speichert den Vertrag; bei Neuanlage in ZH/SEV-Objekten zusätzlich das Mieterkonto."""
        from django.utils import timezone

        from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen

        # Nachweis der Bestätigung von Wohnraum/Gewerbe (Phase 6a) wie im Serializer, auch im Admin.
        if form is not None and 'mietverhaeltnis_art' in form.changed_data:
            for feld, wert in bk_vertrag.bestaetigungsfelder(
                form.initial.get('mietverhaeltnis_art') or '', obj.mietverhaeltnis_art_bestaetigt_am,
                obj.mietverhaeltnis_art, request.user, timezone.now(),
            ).items():
                setattr(obj, feld, wert)
        super().save_model(request, obj, form, change)
        if not change and obj.einheit.objekt.objekt_typ in ('ZH', 'SEV'):
            try:
                personenkonto_fuer_mietvertrag_anlegen(obj)
            except ValidationError as exc:
                self.message_user(
                    request,
                    'Mieterkonto konnte nicht angelegt werden: ' + '; '.join(exc.messages),
                    level=messages.ERROR,
                )
        self._warne(request, obj.konsistenz_warnungen())

    def save_related(self, request, form, formsets, change):
        """Speichert die Staffel-Inlines und warnt danach erneut mit dem neuen Staffelstand."""
        super().save_related(request, form, formsets, change)
        self._warne(request, form.instance.konsistenz_warnungen())

    def _warne(self, request, warnungen):
        """Gibt Warnungen aus; je Request wird jeder Text nur einmal gemeldet."""
        schon = request.__dict__.setdefault('_mietvertrag_warnungen_gemeldet', set())
        for warnung in warnungen:
            if warnung not in schon:
                schon.add(warnung)
                self.message_user(request, warnung, level=messages.WARNING)
