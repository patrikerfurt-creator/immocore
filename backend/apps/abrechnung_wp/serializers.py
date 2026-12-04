from rest_framework import serializers
from .models import (
    Sonderumlage, SonderumlageAnteil, SonderumlageRate,
    Wirtschaftsplan, WirtschaftsplanPosition, WirtschaftsplanAnteil,
)


class WirtschaftsplanAnteilSerializer(serializers.ModelSerializer):
    einheit_nr = serializers.CharField(source='einheit.einheit_nr', read_only=True)
    einheit_lage = serializers.CharField(source='einheit.lage', read_only=True)

    class Meta:
        model = WirtschaftsplanAnteil
        fields = [
            'id', 'einheit', 'einheit_nr', 'einheit_lage',
            'vs_anteil_einheit', 'vs_anteil_gesamt',
            'betrag_anteil', 'monatsbetrag_anteil',
        ]


class WirtschaftsplanPositionSerializer(serializers.ModelSerializer):
    konto_nr = serializers.CharField(source='konto.kontonummer', read_only=True)
    konto_name = serializers.CharField(source='konto.kontoname', read_only=True)
    konto_kontoart = serializers.CharField(source='konto.kontoart', read_only=True)
    anteile = WirtschaftsplanAnteilSerializer(many=True, read_only=True)
    summe_anteile = serializers.SerializerMethodField()
    differenz = serializers.SerializerMethodField()

    class Meta:
        model = WirtschaftsplanPosition
        fields = [
            'id', 'konto', 'konto_nr', 'konto_name', 'konto_kontoart',
            'vs_code', 'betrag', 'verteilung_validiert',
            'verteilung_freigegeben_trotz_diff', 'bemerkung',
            'anteile', 'summe_anteile', 'differenz',
        ]

    def get_summe_anteile(self, obj):
        return sum(a.betrag_anteil for a in obj.anteile.all())

    def get_differenz(self, obj):
        s = self.get_summe_anteile(obj)
        return float(obj.betrag) - float(s)


class WirtschaftsplanListSerializer(serializers.ModelSerializer):
    wirtschaftsjahr_jahr = serializers.IntegerField(source='wirtschaftsjahr.jahr', read_only=True)
    objekt_id = serializers.UUIDField(source='wirtschaftsjahr.objekt_id', read_only=True)
    objekt_bezeichnung = serializers.CharField(source='wirtschaftsjahr.objekt.bezeichnung', read_only=True)
    erstellt_von_name = serializers.CharField(source='erstellt_von.get_full_name', read_only=True)

    class Meta:
        model = Wirtschaftsplan
        fields = [
            'id', 'wirtschaftsjahr', 'wirtschaftsjahr_jahr',
            'objekt_id', 'objekt_bezeichnung',
            'status', 'gesamtsumme', 'gesamtsumme_hausgeld', 'gesamtsumme_ruecklage',
            'beschluss_datum', 'beschluss_tagesordnungspunkt', 'wirkung_ab',
            'bemerkung', 'aufhebt_wp',
            'erstellt_am', 'erstellt_von', 'erstellt_von_name',
            'beschlossen_am',
        ]


class WirtschaftsplanDetailSerializer(WirtschaftsplanListSerializer):
    positionen = WirtschaftsplanPositionSerializer(many=True, read_only=True)

    class Meta(WirtschaftsplanListSerializer.Meta):
        fields = WirtschaftsplanListSerializer.Meta.fields + ['positionen']


class SonderumlageRateSerializer(serializers.ModelSerializer):
    class Meta:
        model = SonderumlageRate
        fields = ['nr', 'faellig_am', 'anteil_prozent']


class SonderumlageAnteilSerializer(serializers.ModelSerializer):
    eigentumsverhaeltnis_id = serializers.UUIDField(read_only=True)
    person_name = serializers.CharField(source='eigentumsverhaeltnis.person.name', read_only=True)

    class Meta:
        model = SonderumlageAnteil
        fields = [
            'id', 'einheit_nr_snapshot', 'vs_wert_snapshot', 'betrag_anteil',
            'eigentumsverhaeltnis_id', 'person_name',
        ]


class SonderumlageListSerializer(serializers.ModelSerializer):
    objekt = serializers.SerializerMethodField()
    verteilerschluessel = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    anzahl_raten = serializers.SerializerMethodField()
    anzahl_anteile = serializers.SerializerMethodField()

    class Meta:
        model = Sonderumlage
        fields = [
            'id', 'objekt', 'bezeichnung', 'betrag_gesamt', 'status', 'status_display',
            'verteilerschluessel', 'anzahl_raten', 'anzahl_anteile',
            'erstellt_am', 'erhoben_am',
        ]

    def get_objekt(self, obj):
        return {'id': str(obj.objekt_id), 'nummer': getattr(obj.objekt, 'objektnummer', None)}

    def get_verteilerschluessel(self, obj):
        vs = obj.verteilerschluessel
        return {'id': str(vs.id), 'schluessel': vs.schluessel, 'bezeichnung': vs.bezeichnung}

    def get_anzahl_raten(self, obj):
        return len(obj.raten.all())

    def get_anzahl_anteile(self, obj):
        return len(obj.anteile.all())


class SonderumlageDetailSerializer(SonderumlageListSerializer):
    raten = SonderumlageRateSerializer(many=True, read_only=True)
    anteile = SonderumlageAnteilSerializer(many=True, read_only=True)
    beschluss = serializers.SerializerMethodField()
    sollstellungslauf_id = serializers.UUIDField(read_only=True)
    serienlaeufe = serializers.SerializerMethodField()
    kann_erheben = serializers.SerializerMethodField()

    class Meta(SonderumlageListSerializer.Meta):
        fields = SonderumlageListSerializer.Meta.fields + [
            'raten', 'anteile', 'beschluss', 'beschluss_datum', 'beschluss_top',
            'sollstellungslauf_id', 'serienlaeufe', 'kann_erheben',
        ]

    def get_beschluss(self, obj):
        return str(obj.beschluss_id) if obj.beschluss_id else None

    def get_serienlaeufe(self, obj):
        return [{'id': str(l.id), 'status': l.status} for l in obj.serienlaeufe.all()]

    def get_kann_erheben(self, obj):
        from .services.sonderumlage_service import ANSCHREIBEN_ERHEBBAR, _ist_beschlossen
        return bool(
            _ist_beschlossen(obj)
            and any(l.status in ANSCHREIBEN_ERHEBBAR for l in obj.serienlaeufe.all())
        )
