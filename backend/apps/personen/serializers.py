import copy

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from .models import Person, SEPAMandat, EigentumsVerhaeltnis, HausgeldHistorie, Mietvertrag


class SEPAMandatSerializer(serializers.ModelSerializer):
    class Meta:
        model = SEPAMandat
        fields = '__all__'
        read_only_fields = ['id']


class PersonSerializer(serializers.ModelSerializer):
    name = serializers.CharField(read_only=True)
    zustellungsbevollmaechtigter_name = serializers.CharField(
        source='zustellungsbevollmaechtigter.name', read_only=True, default=None
    )

    class Meta:
        model = Person
        fields = '__all__'
        read_only_fields = ['id']

    def validate_zustellungsbevollmaechtigter(self, wert):
        if wert is None:
            return wert
        if self.instance is not None and wert.pk == self.instance.pk:
            raise serializers.ValidationError(
                'Eine Person kann nicht ihr eigener Zustellungsbevollmächtigter sein.'
            )
        if wert.person_typ != '500':
            raise serializers.ValidationError(
                'Der Zustellungsbevollmächtigte muss vom Typ '
                '"Zustellungsbevollmächtigter" (500) sein.'
            )
        return wert


class PersonListSerializer(serializers.ModelSerializer):
    name = serializers.CharField(read_only=True)
    hat_zustellbevollmaechtigten = serializers.SerializerMethodField()

    class Meta:
        model = Person
        fields = [
            'id', 'personennummer', 'name', 'person_typ', 'ist_firma',
            'email', 'telefon', 'hat_zustellbevollmaechtigten',
        ]

    def get_hat_zustellbevollmaechtigten(self, obj) -> bool:
        return obj.zustellungsbevollmaechtigter_id is not None


class HausgeldHistorieSerializer(serializers.ModelSerializer):
    erstellt_von = serializers.HiddenField(default=serializers.CurrentUserDefault())
    abrechnungsart_code = serializers.CharField(source='abrechnungsart.code', read_only=True)
    abrechnungsart_bezeichnung = serializers.CharField(
        source='abrechnungsart.bezeichnung', read_only=True
    )

    class Meta:
        model = HausgeldHistorie
        fields = [
            'id', 'eigentumsverhaeltnis', 'abrechnungsart', 'abrechnungsart_code',
            'abrechnungsart_bezeichnung', 'betrag', 'gueltig_ab', 'wirtschaftsplan_jahr',
            'quelle', 'bemerkung', 'erstellt_von', 'erstellt_am',
        ]
        read_only_fields = ['id', 'erstellt_am']


class EigentumsVerhaeltnisSerializer(serializers.ModelSerializer):
    hausgeld_soll = serializers.DecimalField(
        max_digits=10, decimal_places=2, read_only=True
    )
    ist_aktiv = serializers.BooleanField(read_only=True)
    hausgeld_eintraege = HausgeldHistorieSerializer(many=True, read_only=True)
    person_name = serializers.CharField(source='person.name', read_only=True)
    einheit_nr = serializers.CharField(source='einheit.einheit_nr', read_only=True)
    objekt_bezeichnung = serializers.CharField(source='einheit.objekt.bezeichnung', read_only=True)
    objekt_nummer = serializers.CharField(source='einheit.objekt.objektnummer', read_only=True)
    personenkonto_id = serializers.SerializerMethodField()
    personenkonto_nr = serializers.SerializerMethodField()

    def get_personenkonto_id(self, obj):
        pk = getattr(obj, 'personenkonto', None)
        return str(pk.id) if pk else None

    def get_personenkonto_nr(self, obj):
        pk = getattr(obj, 'personenkonto', None)
        return pk.kontonummer if pk else None

    class Meta:
        model = EigentumsVerhaeltnis
        fields = '__all__'
        read_only_fields = ['id']


class MietvertragSerializer(serializers.ModelSerializer):
    warnungen = serializers.SerializerMethodField()
    personenkonto_id = serializers.SerializerMethodField()
    personenkonto_nr = serializers.SerializerMethodField()

    class Meta:
        model = Mietvertrag
        fields = '__all__'
        read_only_fields = ['id', 'vertragsnummer']

    def get_warnungen(self, obj):
        return obj.konsistenz_warnungen()

    @staticmethod
    def _personenkonto(obj):
        # Reverse-OneToOne: RelatedObjectDoesNotExist ist zugleich AttributeError.
        return getattr(obj, 'personenkonto', None)

    def get_personenkonto_id(self, obj):
        pk = self._personenkonto(obj)
        return str(pk.id) if pk else None

    def get_personenkonto_nr(self, obj):
        pk = self._personenkonto(obj)
        return pk.kontonummer if pk else None

    def validate(self, attrs):
        """
        Prüft den zusammengeführten Vertragsstand (Modell-`clean()`, Gate F2) und
        fängt die DB-Constraints vorab ab, damit sie nicht als 500 durchschlagen.
        """
        attrs = super().validate(attrs)
        if self.instance is not None:
            merged = copy.copy(self.instance)
            for feld, wert in attrs.items():
                setattr(merged, feld, wert)
        else:
            merged = Mietvertrag(**attrs)

        fehler = {}
        try:
            merged.clean()
        except DjangoValidationError as exc:
            fehler.update(serializers.as_serializer_error(exc))

        if merged.status != 'aktiv' and merged.ende is None:
            fehler.setdefault('ende', ['Für einen gekündigten oder beendeten Vertrag ist ein Vertragsende erforderlich.'])
        if merged.ende and merged.beginn and merged.ende < merged.beginn:
            fehler.setdefault('ende', ['Das Vertragsende darf nicht vor dem Vertragsbeginn liegen.'])

        if merged.ende is None and merged.einheit_id:
            andere = Mietvertrag.objects.filter(einheit_id=merged.einheit_id, ende__isnull=True)
            if self.instance is not None:
                andere = andere.exclude(pk=self.instance.pk)
            if andere.exists():
                fehler.setdefault('einheit', ['Für diese Einheit existiert bereits ein aktiver Mietvertrag.'])

        if self.instance is not None and self._personenkonto(self.instance) is not None:
            if 'mieter' in attrs and attrs['mieter'].pk != self.instance.mieter_id:
                fehler.setdefault('mieter', ['Der Mieter kann nicht geändert werden, solange ein Personenkonto existiert.'])
            if 'einheit' in attrs and attrs['einheit'].pk != self.instance.einheit_id:
                fehler.setdefault('einheit', ['Die Einheit kann nicht geändert werden, solange ein Personenkonto existiert.'])

        if fehler:
            raise serializers.ValidationError(fehler)
        return attrs
