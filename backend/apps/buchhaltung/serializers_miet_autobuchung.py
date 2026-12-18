"""
Serializer der Auto-Buchung Mieterzahlungen (Stufe 4f-9a/9b) - reine Ausgabeform (read-only), KEINE Fachlogik
(liegt in ``services/miet_autobuchung_service``).
"""
from rest_framework import serializers

from .models import MietAutobuchungEntscheid, MietAutobuchungLauf
from .services.miet_autobuchung_service import GRUND_TEXTE


class MietAutobuchungEntscheidSerializer(serializers.ModelSerializer):
    kontoumsatz_id = serializers.UUIDField(read_only=True)
    objekt_id = serializers.UUIDField(read_only=True)
    personenkonto_id = serializers.UUIDField(read_only=True)
    lauf_id = serializers.UUIDField(read_only=True)
    miet_zahlung_id = serializers.UUIDField(read_only=True)
    kontonummer = serializers.SerializerMethodField()
    vertragsnummer = serializers.SerializerMethodField()
    betrag = serializers.DecimalField(source='kontoumsatz.betrag', max_digits=12, decimal_places=2, read_only=True)
    buchungsdatum = serializers.DateField(source='kontoumsatz.buchungsdatum', read_only=True)
    auftraggeber_name = serializers.CharField(source='kontoumsatz.auftraggeber_name', read_only=True)
    verwendungszweck = serializers.CharField(source='kontoumsatz.verwendungszweck', read_only=True)
    gruende_texte = serializers.SerializerMethodField()
    modus_text = serializers.CharField(source='get_modus_display', read_only=True)
    ergebnis_text = serializers.CharField(source='get_ergebnis_display', read_only=True)
    abgleich_text = serializers.CharField(source='get_abgleich_display', read_only=True)
    geprueft_von_name = serializers.SerializerMethodField()
    rueckgaengig_von_name = serializers.SerializerMethodField()
    ungeprueft = serializers.SerializerMethodField()
    zahlung_status = serializers.SerializerMethodField()

    class Meta:
        model = MietAutobuchungEntscheid
        fields = [
            'id', 'kontoumsatz_id', 'objekt_id', 'personenkonto_id', 'kontonummer', 'vertragsnummer', 'lauf_id',
            'betrag', 'buchungsdatum', 'auftraggeber_name', 'verwendungszweck',
            'modus', 'modus_text', 'ergebnis', 'ergebnis_text', 'gruende', 'gruende_texte', 'signale', 'plan', 'regel_version',
            'miet_zahlung_id', 'zuletzt_geprueft_am', 'anzahl_pruefungen', 'geprueft_am', 'rueckgaengig_am', 'gesperrt',
            'abgleich', 'abgleich_text', 'abgleich_am', 'erstellt_am',
            'geprueft_von_name', 'rueckgaengig_von_name', 'ungeprueft', 'zahlung_status',
        ]
        read_only_fields = fields

    def get_kontonummer(self, obj):
        return obj.personenkonto.kontonummer if obj.personenkonto_id else None

    def get_vertragsnummer(self, obj):
        pk = obj.personenkonto
        return pk.mietvertrag.vertragsnummer if pk is not None and pk.mietvertrag_id else None

    def get_gruende_texte(self, obj):
        """Grundcode -> Text; ein Code mit Detail („code:Detail“) liefert „Text: Detail“."""
        texte = []
        for code in obj.gruende or []:
            basis, _, detail = code.partition(':')
            text = GRUND_TEXTE.get(basis, basis)
            texte.append(f'{text}: {detail}' if detail else text)
        return texte

    def get_geprueft_von_name(self, obj):
        return obj.geprueft_von.get_username() if obj.geprueft_von_id else None

    def get_rueckgaengig_von_name(self, obj):
        return obj.rueckgaengig_von.get_username() if obj.rueckgaengig_von_id else None

    def get_ungeprueft(self, obj):
        """True: automatisch gebucht und noch ohne Pruefvermerk (Prueflisten-Badge)."""
        return obj.ergebnis == 'gebucht' and obj.geprueft_am is None

    def get_zahlung_status(self, obj):
        return obj.miet_zahlung.status if obj.miet_zahlung_id else None


class MietAutobuchungLaufSerializer(serializers.ModelSerializer):
    objekt_id = serializers.UUIDField(read_only=True)
    ausloeser_text = serializers.CharField(source='get_ausloeser_display', read_only=True)

    class Meta:
        model = MietAutobuchungLauf
        fields = [
            'id', 'objekt_id', 'ausloeser', 'ausloeser_text', 'modus', 'regel_version', 'gestartet_am', 'beendet_am',
            'anzahl_geprueft', 'anzahl_wuerde_buchen', 'anzahl_gebucht', 'anzahl_abgelehnt', 'anzahl_fehler',
            'abgebrochen', 'abbruch_grund',
        ]
        read_only_fields = fields
