"""
Serializer des Eigentümer-Portals (Spec 1a).

Bewusst schlanke, explizite Serializer statt ``ModelSerializer`` auf
``Person``: ein ModelSerializer würde bei jedem künftigen Feld auf
``Person`` automatisch mehr Daten ins Portal durchreichen. Hier ist die
Feldliste die Sicherheitsgrenze, deshalb steht sie ausgeschrieben da.
"""
from rest_framework import serializers

from .services import iban_service


class MagicLinkAnfrageSerializer(serializers.Serializer):
    email = serializers.EmailField()


class TokenSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=200)


class VertreteneSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    personennummer = serializers.CharField(allow_blank=True)


class EigentuemerDatenSerializer(serializers.Serializer):
    """Sicht auf die Daten eines vertretenen Eigentümers (read-only)."""

    id = serializers.UUIDField(read_only=True)
    personennummer = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)
    anrede = serializers.CharField(read_only=True)
    strasse = serializers.CharField(read_only=True)
    hausnummer = serializers.CharField(read_only=True)
    plz = serializers.CharField(read_only=True)
    ort = serializers.CharField(read_only=True)
    telefon = serializers.CharField(read_only=True)
    iban = serializers.CharField(read_only=True)
    bic = serializers.CharField(read_only=True)
    hat_aktives_mandat = serializers.BooleanField(read_only=True)
    mandatsreferenz = serializers.CharField(read_only=True, allow_null=True)


class MeineDatenSerializer(serializers.Serializer):
    """Read-only-Sicht auf die eigenen Stammdaten (Spec Kap. 6.2)."""

    person_id = serializers.UUIDField(read_only=True)
    personennummer = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)
    anrede = serializers.CharField(read_only=True)
    strasse = serializers.CharField(read_only=True)
    hausnummer = serializers.CharField(read_only=True)
    plz = serializers.CharField(read_only=True)
    ort = serializers.CharField(read_only=True)
    telefon = serializers.CharField(read_only=True)
    email = serializers.CharField(read_only=True)
    email_pending = serializers.CharField(read_only=True)
    iban = serializers.CharField(read_only=True)
    bic = serializers.CharField(read_only=True)
    hat_aktives_mandat = serializers.BooleanField(read_only=True)
    mandatsreferenz = serializers.CharField(read_only=True, allow_null=True)
    rolle = serializers.CharField(read_only=True)
    vertretene = VertreteneSerializer(many=True, read_only=True)


class KontaktAenderungSerializer(serializers.Serializer):
    """PATCH auf Adresse/Telefon.

    ``required=False`` auf allen Feldern, damit eine Teiländerung möglich
    ist; ``validate`` stellt sicher, dass überhaupt etwas übergeben wurde.
    Name und Geburtsdatum sind bewusst nicht enthalten — identitäts-
    relevante Stammdaten bleiben Verwaltungssache (Spec Kap. 1.2).

    ``Person.adresse`` (der zusammengesetzte Textblock) ist bewusst NICHT
    beschreibbar — er entsteht in ``Person.save()`` aus den Einzelfeldern.
    """

    strasse = serializers.CharField(required=False, allow_blank=True, max_length=255)
    hausnummer = serializers.CharField(required=False, allow_blank=True, max_length=20)
    plz = serializers.CharField(required=False, allow_blank=True, max_length=10)
    ort = serializers.CharField(required=False, allow_blank=True, max_length=100)
    telefon = serializers.CharField(required=False, allow_blank=True, max_length=50)

    def validate_plz(self, wert):
        wert = (wert or '').strip()
        if wert and not (wert.isdigit() and 4 <= len(wert) <= 5):
            raise serializers.ValidationError('Bitte eine gültige Postleitzahl angeben.')
        return wert

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError('Keine Änderungen übergeben.')
        return attrs


class BankverbindungSerializer(serializers.Serializer):
    """PATCH auf IBAN/BIC.

    Kein ``kontoinhaber``: das Feld existiert im realen Datenmodell weder
    auf ``Person`` noch auf ``SEPAMandat`` (siehe stammdaten_service).
    """

    iban = serializers.CharField(required=False, allow_blank=False, max_length=34)
    bic = serializers.CharField(required=False, allow_blank=True, max_length=11)

    def validate_iban(self, wert):
        roh = iban_service.normalisiere_iban(wert)
        if not iban_service.pruefe_iban(roh)['valid']:
            raise serializers.ValidationError(iban_service.IBAN_UNGUELTIG)
        return roh

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError('Keine Änderungen übergeben.')
        return attrs


class EmailAenderungSerializer(serializers.Serializer):
    email = serializers.EmailField()


class SepaMandatAnfordernSerializer(serializers.Serializer):
    """``schluessel`` ist ``alle`` oder ``ev:<uuid>`` und wird serverseitig nur
    gegen die eigene Liste aufgelöst (R8). Die IBAN-Prüfung macht der Service."""

    schluessel = serializers.CharField(max_length=60)
    iban = serializers.CharField(max_length=60)
    bic = serializers.CharField(required=False, allow_blank=True, default='', max_length=20)
    # Pflicht nur für Bevollmächtigte mit mehreren Vertretenen; wird serverseitig
    # gegen die Liste der Vertretenen aufgelöst (fremde ID → 404).
    eigentuemer_id = serializers.UUIDField(required=False, allow_null=True)


class SepaMandatBestaetigenSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=200)
    kontoinhaber_erklaerung = serializers.BooleanField(required=False, default=False)


class EigentuemerKurzSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class EinheitSerializer(serializers.Serializer):
    einheit_id = serializers.UUIDField()
    einheit_nr = serializers.CharField()
    lage = serializers.CharField()
    nutzungsart = serializers.CharField()
    miteigentumsanteil = serializers.DecimalField(
        max_digits=12, decimal_places=4, allow_null=True,
    )
    eigentum_seit = serializers.DateField()
    eigentum_bis = serializers.DateField(allow_null=True)
    eigentuemer = EigentuemerKurzSerializer(many=True)


class WegKarteSerializer(serializers.Serializer):
    objekt_id = serializers.UUIDField()
    objektnummer = serializers.CharField()
    bezeichnung = serializers.CharField()
    strasse = serializers.CharField()
    plz = serializers.CharField()
    ort = serializers.CharField()
    einheiten = EinheitSerializer(many=True)


class PortalZugangVerwaltungSerializer(serializers.Serializer):
    """Sicht der Verwaltung auf den Zugang einer Person (interner Bereich)."""

    id = serializers.UUIDField(read_only=True)
    person_id = serializers.UUIDField(source='person.id', read_only=True)
    person_name = serializers.CharField(source='person.name', read_only=True)
    email = serializers.SerializerMethodField()
    status = serializers.CharField(read_only=True)
    aktiv = serializers.BooleanField(read_only=True)
    eingeladen_am = serializers.DateTimeField(read_only=True)
    eingeladen_von = serializers.SerializerMethodField()
    erstaktivierung_am = serializers.DateTimeField(read_only=True, allow_null=True)
    letzter_login = serializers.DateTimeField(read_only=True, allow_null=True)
    email_pending = serializers.CharField(read_only=True)
    einwilligung_status = serializers.SerializerMethodField()
    rolle = serializers.SerializerMethodField()
    ruht_grund = serializers.SerializerMethodField()
    ruht_seit = serializers.DateTimeField(read_only=True, allow_null=True)
    bevollmaechtigter = serializers.SerializerMethodField()
    vertretene = serializers.SerializerMethodField()

    def get_rolle(self, zugang) -> str:
        from .services import zugang_service
        return zugang_service.rolle_von(zugang)

    def get_ruht_grund(self, zugang):
        """``bevollmaechtigter`` / ``neu_einladen`` / ``keine_vertretenen`` oder ``None``;
        ``status`` ist dann ``ruht``."""
        from .services import zugang_service
        return zugang_service.ruht_grund(zugang)

    def get_bevollmaechtigter(self, zugang):
        """Bei Typ 100: der eingetragene Zustellungsbevollmächtigte, sonst ``None``."""
        bevollmaechtigter = zugang.person.zustellungsbevollmaechtigter
        if bevollmaechtigter is None:
            return None
        return {'id': bevollmaechtigter.id, 'name': bevollmaechtigter.name}

    def get_vertretene(self, zugang) -> list:
        """Bei Typ 500: die vertretenen Eigentümer (``[{id, name, personennummer}]``)."""
        from .services import zugang_service
        if not zugang_service.ist_bevollmaechtigter(zugang):
            return []
        return zugang_service.vertretene_kurz(zugang)

    def get_email(self, zugang) -> str:
        from .services import zugang_service
        return zugang_service.person_email(zugang.person)

    def get_einwilligung_status(self, zugang) -> dict:
        """``fehlt`` / ``erteilt`` / ``widerrufen`` mit Zeitpunkt (Zeile 'Zustimmung fehlt')."""
        from .services import einwilligung_service
        zeile = einwilligung_service.aktueller_stand(zugang)['portal_zustellung']
        if zeile is None:
            return {'status': 'fehlt', 'am': None, 'text_version': '', 'aktuell': False}
        return {
            'status': zeile.wert,
            'am': zeile.zeitpunkt,
            'text_version': zeile.text_version,
            'aktuell': not einwilligung_service.einwilligung_erforderlich(zugang),
        }

    def get_eingeladen_von(self, zugang) -> str:
        if zugang.eingeladen_von is None:
            return ''
        return zugang.eingeladen_von.user.get_full_name() or zugang.eingeladen_von.user.username
