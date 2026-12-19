"""
Serializer der BK-Stammdaten (Phase 6a) - reine Ein-/Ausgabeform; die Fachregeln liegen in ``services/bk_stammdaten_service``.
"""
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import BKKostenart, BKKostenzuordnung
from .services.bk_stammdaten_service import pruefe_zuordnung, zuordnung_warnungen


class BKKostenartSerializer(serializers.ModelSerializer):
    class Meta:
        model = BKKostenart
        fields = [
            'id', 'code', 'bezeichnung', 'betrkv_nr', 'wohnraum_zulaessig', 'gewerbe_zusatz', 'heizkosten',
            'haushaltsnah_35a', 'aktiv', 'sortierung', 'hinweis',
        ]
        read_only_fields = fields


class BKKostenzuordnungSerializer(serializers.ModelSerializer):
    kostenart_code = serializers.CharField(source='kostenart.code', read_only=True)
    kostenart_bezeichnung = serializers.CharField(source='kostenart.bezeichnung', read_only=True)
    verteilerschluessel_bezeichnung = serializers.CharField(source='verteilerschluessel.bezeichnung', read_only=True, default=None)
    # Nicht blockierende Hinweise (Doppelumlage Messdienst-Konto, Gewerbe-Art auf Betriebskostenkonto)
    warnungen = serializers.SerializerMethodField()

    class Meta:
        model = BKKostenzuordnung
        fields = [
            'id', 'objekt', 'kontonummer', 'kostenart', 'kostenart_code', 'kostenart_bezeichnung', 'verteilerschluessel',
            'verteilerschluessel_bezeichnung', 'warnungen', 'schluessel_art', 'gueltig_ab', 'umlegen', 'bemerkung', 'erstellt_von', 'erstellt_am',
        ]
        read_only_fields = ['id', 'erstellt_von', 'erstellt_am']
        # Eindeutigkeit (Objekt, Konto, gueltig_ab) prüft validate() mit deutscher Meldung.
        validators = []

    def get_warnungen(self, obj):
        return zuordnung_warnungen(obj.objekt, obj.kontonummer, obj.kostenart, obj.schluessel_art)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        alt = self.instance
        wert = lambda feld: attrs[feld] if feld in attrs else getattr(alt, feld, None)   # noqa: E731
        if alt is not None and 'objekt' in attrs and attrs['objekt'].pk != alt.objekt_id:
            raise serializers.ValidationError({'objekt': 'Das Objekt einer Zuordnung kann nicht geändert werden.'})
        schluessel_art = wert('schluessel_art') or 'flaeche'
        try:
            pruefe_zuordnung(wert('objekt'), wert('kontonummer'), wert('kostenart'), wert('verteilerschluessel'), schluessel_art)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(serializers.as_serializer_error(exc))
        doppelt = BKKostenzuordnung.objects.filter(
            objekt=wert('objekt'), kontonummer=(wert('kontonummer') or '').strip(), gueltig_ab=wert('gueltig_ab'),
        )
        if alt is not None:
            doppelt = doppelt.exclude(pk=alt.pk)
        if doppelt.exists():
            raise serializers.ValidationError({
                'kontonummer': 'Für dieses Konto gibt es ab diesem Datum bereits eine Zuordnung. Bitte diese ändern oder ein anderes Datum wählen.',
            })
        if 'kontonummer' in attrs:
            attrs['kontonummer'] = attrs['kontonummer'].strip()
        return attrs
