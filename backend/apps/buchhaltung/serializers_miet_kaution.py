"""
Serializer der Mietkaution ZH/SEV (Stufe 4f-8a) — reine Ein-/Ausgabeform, KEINE Fachlogik (liegt in ``services/miet_kaution_service``).
"""
from decimal import Decimal

from rest_framework import serializers

from apps.konten.models import Konto
from apps.personen.models import Mietvertrag

from .models import Kontoumsatz, MietKaution, MietKautionBewegung, MietKautionRate


class MietKautionRateSerializer(serializers.ModelSerializer):
    class Meta:
        model = MietKautionRate
        fields = ['id', 'nr', 'faellig_am', 'betrag']
        read_only_fields = fields


class MietKautionBewegungSerializer(serializers.ModelSerializer):
    kontoumsatz_id = serializers.UUIDField(read_only=True)
    miet_zahlung_id = serializers.UUIDField(read_only=True)
    split_miet_zahlung_id = serializers.UUIDField(read_only=True)
    storno_von_id = serializers.UUIDField(read_only=True)
    typ_text = serializers.CharField(source='get_typ_display', read_only=True)
    erstellt_von_name = serializers.SerializerMethodField()
    buchung_ids = serializers.SerializerMethodField()

    class Meta:
        model = MietKautionBewegung
        fields = [
            'id', 'typ', 'typ_text', 'betrag', 'datum', 'kontoumsatz_id', 'ohne_kontoumsatz_grund', 'miet_zahlung_id',
            'split_miet_zahlung_id', 'storno_von_id', 'storniert_am', 'grund', 'kapest_info', 'bestaetigt_am', 'erstellt_am', 'erstellt_von_name',
            'buchung_ids',
        ]
        read_only_fields = fields

    def get_erstellt_von_name(self, obj):
        user = obj.erstellt_von
        return None if user is None else (user.get_full_name() or user.get_username())

    def get_buchung_ids(self, obj):
        return [str(b.pk) for b in obj.buchungen.all()]


class MietKautionSerializer(serializers.ModelSerializer):
    """Kaution mit Bestand, Zahlstatus und Offen-Betrag. Bestand: Annotation ``bestand_summe`` (Liste) oder Direktberechnung."""
    mietvertrag_id = serializers.UUIDField(read_only=True)
    objekt_id = serializers.UUIDField(read_only=True)
    vertragsnummer = serializers.CharField(source='mietvertrag.vertragsnummer', read_only=True)
    mieter_name = serializers.CharField(source='mietvertrag.mieter.name', read_only=True)
    einheit_nr = serializers.CharField(source='mietvertrag.einheit.einheit_nr', read_only=True)
    anlage_bank_sachkonto_id = serializers.UUIDField(read_only=True)
    anlage_bank_sachkonto_nr = serializers.SerializerMethodField()
    bestand = serializers.SerializerMethodField()
    offen = serializers.SerializerMethodField()
    zahlstatus = serializers.SerializerMethodField()
    zinsen_kumuliert = serializers.SerializerMethodField()

    class Meta:
        model = MietKaution
        fields = [
            'id', 'mietvertrag_id', 'objekt_id', 'vertragsnummer', 'mieter_name', 'einheit_nr', 'soll_betrag', 'wohnraum',
            'anlageart', 'anlage_bank_sachkonto_id', 'anlage_bank_sachkonto_nr', 'anlage_iban', 'anlage_institut',
            'anlage_kontonr_text', 'phase', 'soll_aenderung_grund', 'bestand', 'offen', 'zahlstatus', 'zinsen_kumuliert',
            'erstellt_am',
        ]
        read_only_fields = fields

    def _bestand(self, obj) -> Decimal:
        wert = getattr(obj, 'bestand_summe', None)
        if wert is None:
            from .services.miet_kaution_service import bestand_am
            return bestand_am(obj)
        return wert

    def get_anlage_bank_sachkonto_nr(self, obj):
        return obj.anlage_bank_sachkonto.kontonummer if obj.anlage_bank_sachkonto_id else None

    def get_bestand(self, obj):
        return self._bestand(obj)

    def get_offen(self, obj):
        return max(Decimal('0.00'), obj.soll_betrag - self._bestand(obj))

    def get_zahlstatus(self, obj):
        from .services.miet_kaution_service import zahlstatus
        return zahlstatus(obj.soll_betrag, self._bestand(obj))

    def get_zinsen_kumuliert(self, obj):
        """Kumulierte Zinsen (netto gutgeschrieben, nach Storno): Annotation ``zinsen_summe`` (Liste) oder Direktberechnung."""
        wert = getattr(obj, 'zinsen_summe', None)
        if wert is not None:
            return wert
        from .services.miet_kaution_service import zinsen_kumuliert
        return zinsen_kumuliert(obj)


class MietKautionDetailSerializer(MietKautionSerializer):
    raten = MietKautionRateSerializer(many=True, read_only=True)
    bewegungen = MietKautionBewegungSerializer(many=True, read_only=True)
    warnungen = serializers.SerializerMethodField()
    phasen_hinweise = serializers.SerializerMethodField()
    kaution_aktiv = serializers.SerializerMethodField()
    verrechnung_ust_aktiv = serializers.SerializerMethodField()

    class Meta(MietKautionSerializer.Meta):
        fields = MietKautionSerializer.Meta.fields + [
            'raten', 'bewegungen', 'warnungen', 'phasen_hinweise', 'kaution_aktiv', 'verrechnung_ust_aktiv',
        ]
        read_only_fields = fields

    def get_phasen_hinweise(self, obj):
        from .services.miet_kaution_service import phasen_hinweise
        return phasen_hinweise(obj)

    def get_verrechnung_ust_aktiv(self, obj):
        from .services.miet_kaution_verrechnung_service import verrechnung_ust_aktiv
        return verrechnung_ust_aktiv()

    def get_warnungen(self, obj):
        from .services.miet_kaution_service import warnungen_der_kaution
        return warnungen_der_kaution(obj)

    def get_kaution_aktiv(self, obj):
        from .services.miet_kaution_service import kaution_aktiv
        return kaution_aktiv()


# ---------------------------------------------------------------------------
# Eingaben
# ---------------------------------------------------------------------------

class RateEingabeSerializer(serializers.Serializer):
    faellig_am = serializers.DateField()
    betrag = serializers.DecimalField(max_digits=12, decimal_places=2)


class _AnlageEingabe(serializers.Serializer):
    anlageart = serializers.ChoiceField(choices=MietKaution.ANLAGEART_CHOICES, required=False)
    anlage_bank_sachkonto = serializers.PrimaryKeyRelatedField(
        queryset=Konto.objects.all(), required=False, allow_null=True,
    )
    anlage_iban = serializers.CharField(max_length=40, required=False, allow_blank=True)
    anlage_institut = serializers.CharField(max_length=120, required=False, allow_blank=True)
    anlage_kontonr_text = serializers.CharField(max_length=60, required=False, allow_blank=True)


class MietKautionAnlegenSerializer(_AnlageEingabe):
    """Anlage: ``raten`` (Liste) oder ``raten_vorschlag=true`` (3 gleiche Raten); ohne beides keine Raten."""
    mietvertrag = serializers.PrimaryKeyRelatedField(queryset=Mietvertrag.objects.select_related('einheit__objekt', 'mieter'))
    soll_betrag = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    wohnraum = serializers.BooleanField(required=False)
    raten = RateEingabeSerializer(many=True, required=False)
    raten_vorschlag = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if attrs.get('raten') and attrs.get('raten_vorschlag'):
            raise serializers.ValidationError({'error': 'Entweder raten oder raten_vorschlag angeben, nicht beides.'})
        return attrs


class MietKautionAendernSerializer(_AnlageEingabe):
    soll_betrag = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    wohnraum = serializers.BooleanField(required=False)
    grund = serializers.CharField(required=False, allow_blank=True, default='')
    raten = RateEingabeSerializer(many=True, required=False)


class MietKautionRatenSerializer(serializers.Serializer):
    raten = RateEingabeSerializer(many=True, allow_empty=True)


class MietKautionEingangSerializer(serializers.Serializer):
    """Vorschau und Buchung eines Eingangs. Mit ``kontoumsatz`` gelten Betrag und Datum des Umsatzes."""
    betrag = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True, default=None)
    datum = serializers.DateField(required=False, allow_null=True, default=None)
    kontoumsatz = serializers.PrimaryKeyRelatedField(queryset=Kontoumsatz.objects.all(), required=False, allow_null=True, default=None)
    bank_sachkonto = serializers.PrimaryKeyRelatedField(queryset=Konto.objects.all(), required=False, allow_null=True, default=None)
    ohne_kontoumsatz_grund = serializers.CharField(required=False, allow_blank=True, default='')
    vorschau_hash = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')


class MietKautionEroeffnungSerializer(serializers.Serializer):
    betrag = serializers.DecimalField(max_digits=12, decimal_places=2)
    stichtag = serializers.DateField()
    vorschau_hash = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')
    bestaetigt = serializers.BooleanField(required=False, default=False)


class MietKautionStornoSerializer(serializers.Serializer):
    bewegung = serializers.UUIDField()
    grund = serializers.CharField(required=False, allow_blank=True, default='')


class MietKautionZinsSerializer(MietKautionEingangSerializer):
    """Vorschau und Buchung einer Einzel-Zinsgutschrift: wie der Eingang, zusaetzlich ``kapest_info`` (Freitext)."""
    kapest_info = serializers.CharField(max_length=200, required=False, allow_blank=True, default='')


class MietKautionZinsVerteilungSerializer(serializers.Serializer):
    """Sammelverteilung eines Zins-Kontoumsatzes auf mehrere Kautionen (``kaution_ids`` leer = alle zinsfaehigen des Objekts)."""
    kontoumsatz = serializers.PrimaryKeyRelatedField(queryset=Kontoumsatz.objects.all())
    zinszeitraum_von = serializers.DateField()
    zinszeitraum_bis = serializers.DateField()
    kaution_ids = serializers.ListField(child=serializers.UUIDField(), required=False, allow_empty=True, default=list)
    bank_sachkonto = serializers.PrimaryKeyRelatedField(queryset=Konto.objects.all(), required=False, allow_null=True, default=None)
    kapest_info = serializers.CharField(max_length=200, required=False, allow_blank=True, default='')
    vorschau_hash = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')
    bestaetigt = serializers.BooleanField(required=False, default=False)


class MietKautionPhaseSerializer(serializers.Serializer):
    phase = serializers.ChoiceField(choices=MietKaution.PHASE_CHOICES)


class MietKautionVerrechnungSerializer(serializers.Serializer):
    betrag = serializers.DecimalField(max_digits=12, decimal_places=2)
    datum = serializers.DateField()
    sollstellungs_ids = serializers.ListField(child=serializers.UUIDField(), required=False, allow_empty=True, default=list)
    vorschau_hash = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')
    bestaetigt = serializers.BooleanField(required=False, default=False)


class MietKautionSplitSerializer(serializers.Serializer):
    """Aufteilung eines Eingangs-Kontoumsatzes: ``kaution_betrag`` = Kautionsanteil, der Rest ist der Mietanteil."""
    kontoumsatz = serializers.PrimaryKeyRelatedField(queryset=Kontoumsatz.objects.all())
    kaution_betrag = serializers.DecimalField(max_digits=12, decimal_places=2)
    sollstellungs_ids = serializers.ListField(child=serializers.UUIDField(), required=False, allow_empty=True, default=list)
    vorschau_hash = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')
