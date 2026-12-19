import copy
from decimal import Decimal

from django.db import transaction

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from django.utils import timezone
from .models import (
    Person, SEPAMandat, EigentumsVerhaeltnis, HausgeldHistorie, Mietvertrag, MietvertragPersonen, Mietstaffel,
    staffel_monatserster_fehler,
)
from .services.bk_vertrag import (
    bestaetigungsfelder, bk_kostenarten_sperrfehler, kostenarten_fehler, mietverhaeltnis_art_vorschlag,
)
from .services.mietvertrag_warnungen import mietvertrag_vertragswarnungen
from .services.miet_sperren import staffel_aenderung_sperrfehler


class SEPAMandatSerializer(serializers.ModelSerializer):
    """
    SEPA-Mandat. ``mietvertrag`` macht es zum Mieter-Mandat (4c): nur bei Anlage
    setzbar, nie zugleich mit ``eigentumsverhaeltnis``, ``person`` muss der Mieter
    des Vertrags sein, je Vertrag höchstens ein aktives Mandat. Deaktiviert wird
    per ``PATCH {aktiv: false}``. Ein neues Mieter-Mandat ohne angegebenen ``sequence_type``
    startet als ``FRST``; die IBAN eines Mieter-Mandats bleibt änderbar (keine Sperre).
    """

    class Meta:
        model = SEPAMandat
        fields = '__all__'
        read_only_fields = ['id']

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if self.instance is not None:
            if 'mietvertrag' in attrs and attrs['mietvertrag'] != self.instance.mietvertrag:
                raise serializers.ValidationError(
                    {'mietvertrag': 'Der Mietvertrag eines Mandats ist nur bei der Anlage setzbar.'}
                )
            merged = copy.copy(self.instance)
            for feld, wert in attrs.items():
                setattr(merged, feld, wert)
        else:
            if attrs.get('mietvertrag') is not None and 'sequence_type' not in attrs:
                # Neues Mieter-Mandat startet als Erstlastschrift (4f-3a); EV-/Sammelmandate behalten RCUR.
                attrs['sequence_type'] = 'FRST'
            merged = SEPAMandat(**attrs)

        if merged.mietvertrag_id is None:
            return attrs

        try:
            merged.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(serializers.as_serializer_error(exc))

        if merged.aktiv:
            andere = SEPAMandat.objects.filter(mietvertrag_id=merged.mietvertrag_id, aktiv=True)
            if self.instance is not None:
                andere = andere.exclude(pk=self.instance.pk)
            if andere.exists():
                raise serializers.ValidationError(
                    {'mietvertrag': 'Für diesen Mietvertrag existiert bereits ein aktives SEPA-Mandat.'}
                )
        return attrs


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


class MietstaffelSerializer(serializers.ModelSerializer):
    class Meta:
        model = Mietstaffel
        fields = ['id', 'gueltig_ab', 'kaltmiete']
        read_only_fields = ['id']


class MietvertragSerializer(serializers.ModelSerializer):
    staffeln = MietstaffelSerializer(many=True, required=False)
    # Reine Anzeigefelder (read-only), analog EigentumsVerhaeltnisSerializer.
    mieter_name = serializers.CharField(source='mieter.name', read_only=True)
    einheit_nr = serializers.CharField(source='einheit.einheit_nr', read_only=True)
    objekt_id = serializers.UUIDField(source='einheit.objekt_id', read_only=True)
    objekt_bezeichnung = serializers.CharField(source='einheit.objekt.bezeichnung', read_only=True)
    objekt_nummer = serializers.CharField(source='einheit.objekt.objektnummer', read_only=True)
    warnungen = serializers.SerializerMethodField()
    personenkonto_id = serializers.SerializerMethodField()
    personenkonto_nr = serializers.SerializerMethodField()
    sepa_mandat_aktiv = serializers.SerializerMethodField()
    sepa_mandat = serializers.SerializerMethodField()
    # Betriebskosten Phase 6a: Vorschlag aus dem Einheitentyp (nur lesend); der Bestätigungsnachweis wird serverseitig gesetzt.
    mietverhaeltnis_art_vorschlag = serializers.SerializerMethodField()

    class Meta:
        model = Mietvertrag
        fields = '__all__'
        read_only_fields = [
            'id', 'vertragsnummer', 'mietverhaeltnis_art_bestaetigt_am', 'mietverhaeltnis_art_bestaetigt_von',
        ]

    def get_mietverhaeltnis_art_vorschlag(self, obj):
        return mietverhaeltnis_art_vorschlag(obj)

    @staticmethod
    def _aktives_mietermandat(obj):
        """Aktives Mieter-Mandat; nutzt die Prefetch-Liste des ViewSets (kein N+1)."""
        vorab = getattr(obj, 'aktive_sepa_mandate', None)
        if vorab is None:
            vorab = list(obj.sepa_mandate.filter(aktiv=True))
        return vorab[0] if vorab else None

    def get_sepa_mandat_aktiv(self, obj):
        return self._aktives_mietermandat(obj) is not None

    def get_sepa_mandat(self, obj):
        """Kurzinfo zum aktiven Mieter-Mandat (IBAN maskiert) oder None."""
        # Lazy: reine Textfunktion, kein Modulzyklus personen <-> portal.
        from apps.portal.services.sepa_mandat_text import maskiere_iban
        mandat = self._aktives_mietermandat(obj)
        if mandat is None:
            return None
        return {
            'id': str(mandat.id),
            'mandatsreferenz': mandat.mandatsreferenz,
            'iban_maskiert': maskiere_iban(mandat.iban),
            'unterzeichnet_am': mandat.unterzeichnet_am,
            'sequence_type': mandat.sequence_type,
        }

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
        # `staffeln` (Reverse-Relation) und `bk_kostenarten` (M2M) sind nicht Teil des Vertragsstands.
        vertrag_attrs = {k: v for k, v in attrs.items() if k not in ('staffeln', 'bk_kostenarten')}
        if self.instance is not None:
            merged = copy.copy(self.instance)
            for feld, wert in vertrag_attrs.items():
                setattr(merged, feld, wert)
        else:
            merged = Mietvertrag(**vertrag_attrs)

        fehler = {}
        try:
            merged.clean()
        except DjangoValidationError as exc:
            fehler.update(serializers.as_serializer_error(exc))

        if merged.status != 'aktiv' and merged.ende is None:
            fehler.setdefault('ende', ['Für einen gekündigten oder beendeten Vertrag ist ein Vertragsende erforderlich.'])
        if merged.ende and merged.beginn and merged.ende < merged.beginn:
            fehler.setdefault('ende', ['Das Vertragsende darf nicht vor dem Vertragsbeginn liegen.'])

        self._pruefe_staffeln(attrs, merged, fehler)
        self._pruefe_staffel_sperre(attrs, fehler)
        self._pruefe_kaution_sperre(attrs, fehler)
        self._pruefe_bk_kostenarten(attrs, merged, fehler)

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

    def _pruefe_bk_kostenarten(self, attrs, merged, fehler):
        """Vereinbarte Kostenarten: Sperre nach BK-Abrechnung; bei Wohnraum keine Gewerbe-Zusatzarten; neu gewählte müssen aktiv sein."""
        if self.instance is not None:
            sperre = bk_kostenarten_sperrfehler(self.instance, attrs.get('bk_kostenarten'))
            if sperre:
                fehler.setdefault('bk_kostenarten', [sperre])
                return
        if 'bk_kostenarten' in attrs:
            kostenarten = attrs['bk_kostenarten']
        elif self.instance is not None and 'mietverhaeltnis_art' in attrs:
            kostenarten = list(self.instance.bk_kostenarten.all())
        else:
            return
        bisherige = self.instance.bk_kostenarten.values_list('pk', flat=True) if self.instance is not None else ()
        meldung = kostenarten_fehler(merged.mietverhaeltnis_art, kostenarten, bisherige)
        if meldung:
            fehler.setdefault('bk_kostenarten', [meldung])

    def _bestaetigung(self, validated_data, art_alt='', am_alt=None):
        """Setzt Zeitstempel und Benutzer der Bestätigung serverseitig, sobald ``mietverhaeltnis_art`` geschrieben wird."""
        if 'mietverhaeltnis_art' not in validated_data:
            return
        request = self.context.get('request')
        user = request.user if request is not None and getattr(request.user, 'is_authenticated', False) else None
        validated_data.update(bestaetigungsfelder(art_alt, am_alt, validated_data['mietverhaeltnis_art'], user, timezone.now()))

    def _pruefe_kaution_sperre(self, attrs, fehler):
        """Stufe 4f-8a: ``kaution`` ist ein Spiegel von ``MietKaution.soll_betrag``; mit vorhandener Mietkaution nicht mehr aenderbar."""
        if self.instance is None or 'kaution' not in attrs or attrs['kaution'] == self.instance.kaution:
            return
        from apps.buchhaltung.models import MietKaution

        if MietKaution.objects.filter(mietvertrag_id=self.instance.pk).exists():
            fehler.setdefault('kaution', [
                'Die Kaution wird über die Mietkaution geführt (Soll-Betrag) und kann hier nicht mehr geändert werden.'
            ])

    def _pruefe_staffeln(self, attrs, merged, fehler):
        """Blockierende Staffelprüfung: Stufe nach Beginn, keine doppelten Stichtage.

        Ohne `staffeln` im Payload werden bei einer Änderung die bestehenden Stufen
        gegen den neuen Beginn geprüft.
        """
        if 'staffeln' in attrs:
            stufen = [(s['gueltig_ab'], s['kaltmiete']) for s in attrs['staffeln']]
        elif self.instance is not None:
            stufen = [(s.gueltig_ab, s.kaltmiete) for s in self.instance.staffeln.all()]
        else:
            stufen = []

        meldungen = []
        gesehen = set()
        for gueltig_ab, kaltmiete in stufen:
            if merged.beginn and gueltig_ab <= merged.beginn:
                meldungen.append(
                    f'Staffel ab {gueltig_ab.isoformat()}: Die Stufe muss nach dem '
                    'Vertragsbeginn liegen.'
                )
            monatserster_fehler = staffel_monatserster_fehler(gueltig_ab)
            if monatserster_fehler:
                meldungen.append(monatserster_fehler)
            if gueltig_ab in gesehen:
                meldungen.append(
                    f'Staffel ab {gueltig_ab.isoformat()}: Das Datum ist mehrfach vergeben.'
                )
            gesehen.add(gueltig_ab)
            if kaltmiete < 0:
                meldungen.append(
                    f'Staffel ab {gueltig_ab.isoformat()}: Die Kaltmiete darf nicht negativ sein.'
                )
        if meldungen:
            fehler['staffeln'] = meldungen

    def _pruefe_staffel_sperre(self, attrs, fehler):
        """Nach der ersten Miet-Sollstellung: gestellte Staffelstufen sind unveraenderlich.

        Das Nested-Update ersetzt die komplette Staffelliste (loeschen + neu anlegen) —
        deshalb wird hier die Menge der gesperrten Stufen vor/nach dem Update verglichen.
        Kuenftige Stufen bleiben frei.
        """
        if self.instance is None or 'staffeln' not in attrs:
            return
        meldungen = staffel_aenderung_sperrfehler(
            self.instance,
            [(s.gueltig_ab, s.kaltmiete) for s in self.instance.staffeln.all()],
            [(s['gueltig_ab'], s['kaltmiete']) for s in attrs['staffeln']],
        )
        if meldungen:
            fehler['staffeln'] = list(fehler.get('staffeln', [])) + meldungen

    @staticmethod
    def _staffeln_ersetzen(vertrag, staffeln):
        vertrag.staffeln.all().delete()
        Mietstaffel.objects.bulk_create(
            [Mietstaffel(mietvertrag=vertrag, **stufe) for stufe in staffeln]
        )
        # Prefetch-Cache verwerfen, damit Antwort und Warnungen den neuen Stand zeigen.
        getattr(vertrag, '_prefetched_objects_cache', {}).pop('staffeln', None)

    @transaction.atomic
    def create(self, validated_data):
        staffeln = validated_data.pop('staffeln', [])
        self._bestaetigung(validated_data)
        vertrag = super().create(validated_data)
        self._staffeln_ersetzen(vertrag, staffeln)
        return vertrag

    @transaction.atomic
    def update(self, instance, validated_data):
        staffeln = validated_data.pop('staffeln', None)
        self._bestaetigung(validated_data, instance.mietverhaeltnis_art, instance.mietverhaeltnis_art_bestaetigt_am)
        vertrag = super().update(instance, validated_data)
        if staffeln is not None:
            self._staffeln_ersetzen(vertrag, staffeln)
        return vertrag


class MietvertragPersonenSerializer(serializers.ModelSerializer):
    """Personenzahl-Historie (Phase 6a). Anlegen/Löschen laufen über den Service (Sperre bei BK-Abrechnung), nicht über das Modell."""

    class Meta:
        model = MietvertragPersonen
        fields = ['id', 'vertrag', 'gueltig_ab', 'anzahl']
        read_only_fields = ['id']
        # Eindeutigkeit (Vertrag, Datum) prüft der Service mit deutscher Meldung.
        validators = []


class MietvertragWarnungenEingabeSerializer(serializers.Serializer):
    """Eingabe des zustandslosen Warnungen-Endpunkts (keine Persistenz)."""

    class StufeSerializer(serializers.Serializer):
        gueltig_ab = serializers.DateField()
        kaltmiete = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0'))

    beginn = serializers.DateField()
    ende = serializers.DateField(required=False, allow_null=True)
    vertragsabschluss = serializers.DateField(required=False, allow_null=True)
    kuendigungsverzicht_bis = serializers.DateField(required=False, allow_null=True)
    kaltmiete = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal('0'), required=False, allow_null=True,
    )
    staffeln = StufeSerializer(many=True, required=False)

    def warnungen(self):
        daten = self.validated_data
        return mietvertrag_vertragswarnungen(
            daten['beginn'], daten.get('ende'), daten.get('vertragsabschluss'),
            daten.get('kuendigungsverzicht_bis'), daten.get('kaltmiete'),
            [(s['gueltig_ab'], s['kaltmiete']) for s in daten.get('staffeln', [])],
        )
