"""Serializer für Portal-Postfach, Verwaltung der Zustellungen und Porto-Staffel."""
from rest_framework import serializers

from .models import PortalZustellung, PortoStaffel
from .services import postfach_service


def _einheit_bezeichnung(einheit) -> str:
    if einheit is None:
        return ''
    return f'{einheit.einheit_nr} - {einheit.lage}'.strip(' -')


class PortalDokumentSerializer(serializers.ModelSerializer):
    """Eine Zeile der Dokumente-Liste im Portal (Sicht des Eigentümers/Bevollmächtigten)."""

    eigentuemer_id = serializers.UUIDField(source='person_id', read_only=True)
    eigentuemer_name = serializers.CharField(source='person.name', read_only=True)
    objekt_bezeichnung = serializers.SerializerMethodField()
    einheit_bezeichnung = serializers.SerializerMethodField()
    neu = serializers.SerializerMethodField()

    class Meta:
        model = PortalZustellung
        fields = [
            'id', 'titel', 'kategorie', 'bereitgestellt_am',
            'eigentuemer_id', 'eigentuemer_name', 'objekt_bezeichnung', 'einheit_id',
            'einheit_bezeichnung', 'zuerst_abgerufen_am', 'neu',
        ]

    def get_objekt_bezeichnung(self, obj) -> str:
        objekt = obj.objekt or (obj.einheit.objekt if obj.einheit_id else None)
        return objekt.bezeichnung if objekt else ''

    def get_einheit_bezeichnung(self, obj) -> str:
        return _einheit_bezeichnung(obj.einheit)

    def get_neu(self, obj) -> bool:
        return obj.zuerst_abgerufen_am is None and obj.nachgetragen_am is None


class ZustellungVerwaltungSerializer(serializers.ModelSerializer):
    person_name = serializers.CharField(source='person.name', read_only=True)
    zusteller_id = serializers.UUIDField(source='zugang.person_id', read_only=True)
    zusteller_name = serializers.CharField(source='zugang.person.name', read_only=True)
    zu_haenden = serializers.SerializerMethodField()
    objekt_bezeichnung = serializers.SerializerMethodField()
    einheit_bezeichnung = serializers.SerializerMethodField()
    porto_stufe_bezeichnung = serializers.CharField(
        source='porto_stufe.bezeichnung', read_only=True, default='')
    porto_fehlt = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    abrufe = serializers.SerializerMethodField()
    zurueckgezogen_von_name = serializers.SerializerMethodField()

    class Meta:
        model = PortalZustellung
        fields = [
            'id', 'person', 'person_name', 'zusteller_id', 'zusteller_name', 'zu_haenden',
            'quelle', 'objekt', 'objekt_bezeichnung', 'einheit', 'einheit_bezeichnung',
            'dokument', 'titel', 'kategorie', 'schreiben', 'serienlauf', 'ev',
            'status', 'bereitgestellt_am', 'benachrichtigt_am', 'benachrichtigung_fehler',
            'nachgetragen_am',
            'erinnert_am', 'erinnerung_fehler', 'zuerst_abgerufen_am', 'zuletzt_abgerufen_am',
            'abruf_anzahl', 'abrufe',
            'kopie_kanal', 'kopie_status', 'kopie_fehler', 'post_kostenfrei',
            'seiten', 'blatt', 'doppelseitig', 'porto_stufe_bezeichnung',
            'porto_cent', 'seitenpreis_cent', 'kosten_cent', 'porto_fehlt',
            'zurueckgezogen_am', 'zurueckgezogen_grund', 'zurueckgezogen_von_name',
        ]
        read_only_fields = fields

    def get_zu_haenden(self, obj) -> bool:
        return obj.zugang.person_id != obj.person_id

    def get_objekt_bezeichnung(self, obj) -> str:
        objekt = obj.objekt or (obj.einheit.objekt if obj.einheit_id else None)
        return objekt.bezeichnung if objekt else ''

    def get_einheit_bezeichnung(self, obj) -> str:
        return _einheit_bezeichnung(obj.einheit)

    def get_porto_fehlt(self, obj) -> bool:
        return postfach_service.porto_fehlt(obj)

    def get_status(self, obj) -> str:
        if obj.zurueckgezogen_am:
            return 'zurueckgezogen'
        if obj.zuerst_abgerufen_am:
            return 'abgerufen'
        if obj.nachgetragen_am:
            return 'nachgetragen'
        if obj.benachrichtigt_am:
            return 'benachrichtigt'
        if obj.benachrichtigung_fehler:
            return 'benachrichtigung_fehlgeschlagen'
        return 'bereitgestellt'

    def get_abrufe(self, obj) -> list:
        return [
            {'zeitpunkt': a.zeitpunkt, 'art': a.art, 'ip': a.ip}
            for a in list(obj.abrufe.all())[:20]
        ]

    def get_zurueckgezogen_von_name(self, obj) -> str:
        user = obj.zurueckgezogen_von
        if user is None:
            return ''
        return user.get_full_name() or user.get_username()


class ZurueckziehenSerializer(serializers.Serializer):
    grund = serializers.CharField(allow_blank=False, trim_whitespace=True)


class BereitstellenSerializer(serializers.Serializer):
    person_id = serializers.UUIDField()
    dokument_id = serializers.UUIDField()


class PortoStaffelSerializer(serializers.ModelSerializer):
    benutzt = serializers.SerializerMethodField()

    class Meta:
        model = PortoStaffel
        fields = ['id', 'bezeichnung', 'bis_blatt', 'preis_cent', 'gueltig_ab',
                  'erstellt_am', 'benutzt']
        read_only_fields = ['id', 'erstellt_am', 'benutzt']

    def get_benutzt(self, obj) -> bool:
        return obj.zustellungen.exists()

    def validate_bis_blatt(self, wert):
        if wert < 1:
            raise serializers.ValidationError('Mindestens 1 Blatt.')
        return wert


class PortoStaffelKopierenSerializer(serializers.Serializer):
    gueltig_ab = serializers.DateField()
    von_gueltig_ab = serializers.DateField(required=False)
