"""
Serializer der Guthaben-Auszahlung an Mieter ZH/SEV (Stufe GA-2) — reine Ein-/Ausgabeform, KEINE Fachlogik (liegt in ``services/miet_guthaben_auszahlung_service``).
"""
from rest_framework import serializers

from apps.konten.models import Konto, Personenkonto

from .models import Kontoumsatz, MietGuthabenAuszahlung, MietGuthabenAuszahlungTeil


class MietGuthabenAuszahlungEingabeSerializer(serializers.Serializer):
    """Vorschau-Eingabe. Mit ``kontoumsatz`` (Ausgang) gelten Betrag und Datum des Umsatzes; sonst ``bank_sachkonto`` und ``ohne_kontoumsatz_grund`` (>= 10 Zeichen)."""
    personenkonto = serializers.PrimaryKeyRelatedField(queryset=Personenkonto.objects.all())
    betrag = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True, default=None)
    datum = serializers.DateField(required=False, allow_null=True, default=None)
    kontoumsatz = serializers.PrimaryKeyRelatedField(queryset=Kontoumsatz.objects.all(), required=False, allow_null=True, default=None)
    bank_sachkonto = serializers.PrimaryKeyRelatedField(queryset=Konto.objects.all(), required=False, allow_null=True, default=None)
    ohne_kontoumsatz_grund = serializers.CharField(required=False, allow_blank=True, default='')
    zahlung_ids = serializers.ListField(child=serializers.UUIDField(), required=False, allow_null=True, default=None)
    abweichender_empfaenger_begruendung = serializers.CharField(required=False, allow_blank=True, default='')
    trotz_offener_posten = serializers.BooleanField(required=False, default=False)


class MietGuthabenAuszahlungAnlegenSerializer(MietGuthabenAuszahlungEingabeSerializer):
    """Buchung: wie die Vorschau, zusaetzlich ``vorschau_hash`` (Pflicht, im Service geprueft) und optional ``idempotenz_schluessel``."""
    vorschau_hash = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')
    idempotenz_schluessel = serializers.UUIDField(required=False, allow_null=True, default=None)


class MietGuthabenAuszahlungStornoSerializer(serializers.Serializer):
    grund = serializers.CharField(required=False, allow_blank=True, default='')
    ruecklauf_kontoumsatz = serializers.PrimaryKeyRelatedField(queryset=Kontoumsatz.objects.all(), required=False, allow_null=True, default=None)


class MietGuthabenAuszahlungTeilSerializer(serializers.ModelSerializer):
    zahlung_id = serializers.UUIDField(read_only=True)
    zahlungsdatum = serializers.DateField(source='zahlung.zahlungsdatum', read_only=True)
    quelle = serializers.CharField(source='zahlung.quelle', read_only=True)
    belegnr = serializers.CharField(source='zahlung.buchung.belegnr', read_only=True)

    class Meta:
        model = MietGuthabenAuszahlungTeil
        fields = ['id', 'zahlung_id', 'zahlungsdatum', 'quelle', 'belegnr', 'betrag']
        read_only_fields = fields


class MietGuthabenAuszahlungSerializer(serializers.ModelSerializer):
    objekt_id = serializers.UUIDField(read_only=True)
    personenkonto_id = serializers.UUIDField(read_only=True)
    kontonummer = serializers.CharField(source='personenkonto.kontonummer', read_only=True)
    mietvertrag_id = serializers.UUIDField(read_only=True)
    vertragsnummer = serializers.CharField(source='mietvertrag.vertragsnummer', read_only=True)
    mieter_name = serializers.CharField(source='mietvertrag.mieter.name', read_only=True)
    kontoumsatz_id = serializers.UUIDField(read_only=True)
    ruecklauf_kontoumsatz_id = serializers.UUIDField(read_only=True)
    buchung_id = serializers.UUIDField(read_only=True)
    belegnr = serializers.CharField(source='buchung.belegnr', read_only=True)
    storno_buchung_id = serializers.UUIDField(read_only=True)
    erstellt_von_name = serializers.SerializerMethodField()
    storniert_von_name = serializers.SerializerMethodField()
    teile = MietGuthabenAuszahlungTeilSerializer(many=True, read_only=True)

    class Meta:
        model = MietGuthabenAuszahlung
        fields = [
            'id', 'objekt_id', 'personenkonto_id', 'kontonummer', 'mietvertrag_id', 'vertragsnummer', 'mieter_name', 'betrag', 'datum',
            'kontoumsatz_id', 'ohne_kontoumsatz_grund', 'empfaenger_iban', 'empfaenger_name', 'verwendungszweck',
            'abweichender_empfaenger_begruendung', 'trotz_offener_posten', 'buchung_id', 'belegnr', 'status', 'storniert_am', 'storno_grund',
            'storno_buchung_id', 'ruecklauf_kontoumsatz_id', 'idempotenz_schluessel', 'erstellt_am', 'erstellt_von_name', 'storniert_von_name', 'teile',
        ]
        read_only_fields = fields

    @staticmethod
    def _name(user):
        return None if user is None else (user.get_full_name() or user.get_username())

    def get_erstellt_von_name(self, obj):
        return self._name(obj.erstellt_von)

    def get_storniert_von_name(self, obj):
        return self._name(obj.storniert_von)
