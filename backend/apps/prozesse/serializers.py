from rest_framework import serializers
from .models import Prozess


class ProzessSerializer(serializers.ModelSerializer):
    gestartet_von = serializers.HiddenField(default=serializers.CurrentUserDefault())
    prozess_typ_display = serializers.CharField(
        source='get_prozess_typ_display', read_only=True
    )
    jahresabrechnung_id = serializers.SerializerMethodField()

    class Meta:
        model = Prozess
        fields = '__all__'
        read_only_fields = ['id', 'gestartet_am', 'abgeschlossen_am']

    def get_jahresabrechnung_id(self, obj):
        """ID der zugehörigen Jahresabrechnung (nur bei Typ 'jahresabrechnung').

        Erlaubt dem Frontend, einen Jahresabrechnungs-Prozess direkt im
        Jahresabrechnungs-Wizard fortzusetzen statt im generischen
        Prozess-Wizard (der nur Objektanlage/Eigentümerwechsel darstellt).
        """
        if obj.prozess_typ != 'jahresabrechnung':
            return None
        ja = obj.jahresabrechnungen.order_by('-erstellungsdatum').first()
        return str(ja.id) if ja else None
