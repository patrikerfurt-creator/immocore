"""Serializer der Portal-Einwilligung (Eingabe-Validierung, Verwaltungssicht)."""
from rest_framework import serializers

from .models import PortalEinwilligung


class EinwilligungSpeichernSerializer(serializers.Serializer):
    zustellung = serializers.BooleanField(default=False)
    zusatzkopie = serializers.ChoiceField(choices=['keine', 'email', 'post'], default='keine')
    werbung_demme = serializers.BooleanField(default=False)
    werbung_maurer = serializers.BooleanField(default=False)


class ZustellungAendernSerializer(serializers.Serializer):
    zusatzkopie = serializers.ChoiceField(choices=['keine', 'email', 'post'], required=False)
    werbung_demme = serializers.BooleanField(required=False)
    werbung_maurer = serializers.BooleanField(required=False)


def zeile_dict(zeile) -> dict | None:
    if zeile is None:
        return None
    return {
        'wert': zeile.wert,
        'zeitpunkt': zeile.zeitpunkt,
        'text_version': zeile.text_version,
        'quelle': zeile.quelle,
        'text': zeile.text,
    }


def stand_dict(stand: dict) -> dict:
    return {art: zeile_dict(zeile) for art, zeile in stand.items()}


class EinwilligungVerlaufSerializer(serializers.ModelSerializer):
    erfasst_von_name = serializers.SerializerMethodField()

    class Meta:
        model = PortalEinwilligung
        fields = ['id', 'art', 'wert', 'text_version', 'text', 'text_sha256', 'quelle',
                  'zeitpunkt', 'ip', 'user_agent', 'portal_session_id',
                  'erfasst_von', 'erfasst_von_name']
        read_only_fields = fields

    def get_erfasst_von_name(self, zeile) -> str:
        user = zeile.erfasst_von
        return (user.get_full_name() or user.username) if user else ''


class VerwaltungEinwilligungAktionSerializer(serializers.Serializer):
    aktion = serializers.CharField()
    art = serializers.CharField(required=False, default='portal_zustellung')
    wert = serializers.CharField(required=False, allow_blank=True, default='')
