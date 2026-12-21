"""
Serializer für die EV-API (Spec v1.1 Kap. 10.1).

Reine Ein-/Ausgabe-Übersetzung — jede Mutation läuft über die Services in
``apps.versammlung.services``. Serializer enthalten bewusst KEINE
Business-Logik (Architekturprinzip des Projekts).
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import serializers

from apps.dokumente.models import Dokument
from apps.objekte.models import Objekt, Verteilerschluessel
from apps.personen.models import Person
from apps.versammlung.models import (
    Beschluss, EVEreignis, EVStimme, EVStimmgrundlage, EVTeilnehmer,
    EVTeilnehmerAnteil, EVVersandprotokoll, Eigentuemerversammlung,
    Tagesordnungspunkt, Versammlungsort,
)
from apps.versammlung.services import ev_service

User = get_user_model()


def _user_name(user) -> str | None:
    if user is None:
        return None
    return user.get_full_name() or user.get_username()


class EVEreignisSerializer(serializers.ModelSerializer):
    typ_display = serializers.CharField(source='get_typ_display', read_only=True)
    erstellt_von_name = serializers.SerializerMethodField()

    class Meta:
        model = EVEreignis
        fields = [
            'id', 'typ', 'typ_display', 'top', 'text', 'alter_wert',
            'neuer_wert', 'erstellt_am', 'erstellt_von', 'erstellt_von_name',
        ]
        read_only_fields = fields

    def get_erstellt_von_name(self, obj):
        return _user_name(obj.erstellt_von)


class TagesordnungspunktSerializer(serializers.ModelSerializer):
    abstimmungsmodus_display = serializers.CharField(
        source='get_abstimmungsmodus_display', read_only=True,
    )
    abstimmungsergebnis_display = serializers.CharField(
        source='get_abstimmungsergebnis_display', read_only=True,
    )
    # Nested-Objekt statt roher FK-ID (API-Vertrag v1.1 Abschnitt 3.1): das
    # externe Abstimmtool zeigt die Bezeichnung direkt am TOP an.
    stimmgrundlage = serializers.SerializerMethodField()
    stimmgrundlage_id = serializers.PrimaryKeyRelatedField(
        source='stimmgrundlage', queryset=EVStimmgrundlage.objects.all(),
        required=False, allow_null=True, write_only=True,
    )
    # Anzeige-Nummer ("3" bzw. "3.1") und Gliederungs-Kennzeichen (hat
    # Unterpunkte → wird nicht abgestimmt). eltern verweist auf den Haupt-TOP.
    nummer_anzeige = serializers.CharField(read_only=True)
    hat_unterpunkte = serializers.BooleanField(read_only=True)
    # API-Vertrag v1.5: bei doppelt qualifizierter Mehrheit die beiden Achsen
    # (Köpfe + MEA) mit ihren aufgelösten Stimmgrundlagen und Schwellen — das
    # Abstimmtool wertet damit zweiachsig aus.
    doppelt_achsen = serializers.SerializerMethodField()

    class Meta:
        model = Tagesordnungspunkt
        fields = [
            'id', 'ev', 'eltern', 'nummer', 'nummer_anzeige', 'hat_unterpunkte',
            'titel', 'erlaeuterung', 'beschlussvorlage',
            'abstimmungsmodus', 'abstimmungsmodus_display',
            'mehrheit_schwelle', 'mehrheit_schwelle_2', 'doppelt_achsen',
            'stimmgrundlage', 'stimmgrundlage_id',
            'abstimmung_ja', 'abstimmung_nein', 'abstimmung_enthaltung',
            'abstimmung_ja_2', 'abstimmung_nein_2',
            'abstimmungsergebnis', 'abstimmungsergebnis_display',
            'ergebnis_bemerkung', 'triggert_vorgang', 'triggert_wirtschaftsplan',
        ]
        # Ergebnis-Felder werden erst in Phase D über den
        # Durchführungs-Service gesetzt, nie direkt per API. eltern wird nur
        # beim Anlegen gesetzt (kein Umhängen bestehender TOPs über PATCH).
        read_only_fields = [
            'id', 'ev', 'eltern', 'abstimmung_ja', 'abstimmung_nein',
            'abstimmung_enthaltung', 'abstimmung_ja_2', 'abstimmung_nein_2',
            'abstimmungsergebnis',
        ]

    def get_stimmgrundlage(self, obj):
        if not obj.stimmgrundlage_id:
            return None
        return {
            'id': str(obj.stimmgrundlage_id),
            'bezeichnung': obj.stimmgrundlage.bezeichnung_anzeige,
        }

    def get_doppelt_achsen(self, obj):
        """Aufgelöste Achsen der doppelt qualifizierten Mehrheit (§ 21 Abs. 2
        Nr. 1 WEG) — sonst None.

        ``koepfe``: 1. Achse, Ja-Anteil der abgegebenen Stimmen MUSS die Schwelle
        ÜBERSCHREITEN (strikt >). ``mea``: 2. Achse, Ja-Anteil an ALLEN MEA der
        Gemeinschaft muss die Schwelle ERREICHEN (>=). Die ``stimmgrundlage_id``
        verweist auf die je Teilnehmer im Teilnehmer-Endpunkt gelieferte
        ``stimmkraft_je_grundlage`` — damit gewichtet das Tool dieselben Stimmen
        zweifach.
        """
        if obj.abstimmungsmodus != 'doppelt_qualifiziert':
            return None
        kopf = obj.ev.stimmgrundlagen.filter(ist_kopfprinzip=True).first()
        mea = obj.ev.stimmgrundlagen.filter(verteilerschluessel__vs_typ='mea').first()

        def _achse(grundlage, schwelle, vergleich):
            if grundlage is None:
                return None
            return {
                'stimmgrundlage_id': str(grundlage.id),
                'bezeichnung': grundlage.bezeichnung_anzeige,
                'schwelle': str(schwelle) if schwelle is not None else None,
                'vergleich': vergleich,
            }

        return {
            'koepfe': _achse(kopf, obj.mehrheit_schwelle, 'groesser'),
            'mea': _achse(mea, obj.mehrheit_schwelle_2, 'groesser_gleich'),
        }


class TagesordnungspunktCreateSerializer(serializers.Serializer):
    """Eingabe für ``POST /tagesordnungspunkte/`` — Anlage über den Service."""

    ev = serializers.PrimaryKeyRelatedField(
        queryset=Eigentuemerversammlung.objects.all(),
    )
    titel = serializers.CharField(max_length=255)
    nummer = serializers.IntegerField(required=False, allow_null=True)
    eltern = serializers.PrimaryKeyRelatedField(
        queryset=Tagesordnungspunkt.objects.all(), required=False, allow_null=True,
        help_text='Optional — gesetzt legt den Punkt als Unterpunkt dieses '
                  'Haupt-TOP an (z.B. TOP 3.1). Der übergeordnete TOP wird '
                  'dadurch zum Gliederungspunkt (über ihn wird nicht mehr '
                  'abgestimmt).',
    )
    erlaeuterung = serializers.CharField(required=False, allow_blank=True, default='')
    beschlussvorlage = serializers.CharField(required=False, allow_blank=True, default='')
    abstimmungsmodus = serializers.ChoiceField(
        choices=Tagesordnungspunkt.MODUS_CHOICES, default='einfache_mehrheit',
    )
    mehrheit_schwelle = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True,
    )
    mehrheit_schwelle_2 = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True,
        help_text='Nur bei abstimmungsmodus="doppelt_qualifiziert": Schwelle der '
                  '2. Achse (MEA), § 21 Abs. 2 Nr. 1 WEG.',
    )
    stimmgrundlage = serializers.PrimaryKeyRelatedField(
        queryset=EVStimmgrundlage.objects.all(), required=False, allow_null=True,
        help_text='Optional — unbelegt wird automatisch vorbelegt (Spec v1.1 '
                  'Kap. 3): erster TOP → Standard-Stimmgrundlage der EV, '
                  'weitere TOP → Stimmgrundlage des vorherigen TOP.',
    )
    triggert_vorgang = serializers.BooleanField(default=False)
    triggert_wirtschaftsplan = serializers.BooleanField(default=False)


class EVStimmgrundlageSerializer(serializers.ModelSerializer):
    verteilerschluessel_text = serializers.SerializerMethodField()

    class Meta:
        model = EVStimmgrundlage
        fields = [
            'id', 'ev', 'verteilerschluessel', 'verteilerschluessel_text',
            'ist_kopfprinzip', 'wirtschaftsjahr', 'ist_standard',
            'bezeichnung_anzeige',
        ]
        read_only_fields = fields

    def get_verteilerschluessel_text(self, obj):
        vs = obj.verteilerschluessel
        return f'{vs.schluessel} {vs.bezeichnung}' if vs else None


class EVTeilnehmerAnteilSerializer(serializers.ModelSerializer):
    class Meta:
        model = EVTeilnehmerAnteil
        fields = [
            'id', 'eigentumsverhaeltnis', 'einheit_nr_snapshot', 'mea_wert_snapshot',
        ]
        read_only_fields = fields


class EVTeilnehmerSerializer(serializers.ModelSerializer):
    person_name = serializers.CharField(source='person.name', read_only=True)
    vertreten_durch_name = serializers.SerializerMethodField()
    anteile = EVTeilnehmerAnteilSerializer(many=True, read_only=True)
    stimmkraft_je_grundlage = serializers.SerializerMethodField()

    class Meta:
        model = EVTeilnehmer
        fields = [
            'id', 'ev', 'person', 'person_name', 'stimmkraft',
            'stimmkraft_je_grundlage',
            'zusage_status', 'zusage_am', 'zusage_quelle',
            'ist_anwesend', 'anwesenheit_erfasst_am',
            'vertreten_durch', 'vertreten_durch_name', 'vertreter_name',
            'vollmacht_dokument', 'anteile',
        ]
        read_only_fields = [
            'id', 'ev', 'person', 'person_name', 'stimmkraft', 'anteile',
            'zusage_am', 'anwesenheit_erfasst_am',
        ]

    def get_vertreten_durch_name(self, obj):
        return obj.vertreten_durch.name if obj.vertreten_durch_id else None

    def get_stimmkraft_je_grundlage(self, obj):
        """Mehrdimensionaler Snapshot (API-Vertrag v1.1 Abschnitt 3.2)."""
        return [
            {
                'stimmgrundlage_id': str(snapshot.stimmgrundlage_id),
                'wert': str(snapshot.stimmkraft.quantize(Decimal('0.0001'))),
            }
            for snapshot in obj.stimmkraft_snapshots.all()
        ]


class EVVersandprotokollSerializer(serializers.ModelSerializer):
    person_name = serializers.CharField(source='person.name', read_only=True)
    kanal_display = serializers.CharField(source='get_kanal_display', read_only=True)
    versendet_von_name = serializers.SerializerMethodField()
    epostbox = serializers.SerializerMethodField()

    class Meta:
        model = EVVersandprotokoll
        fields = [
            'id', 'person', 'person_name', 'kanal', 'kanal_display', 'status',
            'empfaenger', 'epost_pfad', 'fehlertext',
            'versendet_am', 'versendet_von', 'versendet_von_name', 'epostbox',
        ]
        read_only_fields = fields

    def get_versendet_von_name(self, obj):
        return _user_name(obj.versendet_von)

    def get_epostbox(self, obj):
        """Stand der Übertragung an die epostbox (nur Kanal epost, sonst ``None``)."""
        from apps.epostbox.models import EpostboxUebertragung
        try:
            u = obj.epostbox_uebertragung
        except EpostboxUebertragung.DoesNotExist:
            return None
        return {
            'status': u.status, 'status_display': u.get_status_display(),
            'auftragsnummer': u.auftragsnummer, 'hochgeladen_am': u.hochgeladen_am,
            'hinweis': u.fehlertext,
        }


class EigentuemerversammlungListSerializer(serializers.ModelSerializer):
    objekt_bezeichnung = serializers.CharField(
        source='objekt.bezeichnung', read_only=True,
    )
    objektnummer = serializers.CharField(source='objekt.objektnummer', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    anzahl_tops = serializers.IntegerField(source='tagesordnung.count', read_only=True)
    anzahl_teilnehmer = serializers.IntegerField(source='teilnehmer.count', read_only=True)
    tasks_erledigt = serializers.SerializerMethodField()

    class Meta:
        model = Eigentuemerversammlung
        fields = [
            'id', 'objekt', 'objekt_bezeichnung', 'objektnummer', 'arbeitsname',
            'art', 'termin', 'ort', 'status', 'status_display', 'stimmprinzip',
            'anzahl_tops', 'anzahl_teilnehmer', 'tasks_erledigt',
            'einladung_versendet_am', 'durchgefuehrt_am', 'erstellt_am',
        ]
        read_only_fields = fields

    def get_tasks_erledigt(self, obj):
        return ev_service.task_status(obj)['anzahl_erledigt']


class EigentuemerversammlungDetailSerializer(serializers.ModelSerializer):
    objekt_bezeichnung = serializers.CharField(
        source='objekt.bezeichnung', read_only=True,
    )
    objektnummer = serializers.CharField(source='objekt.objektnummer', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    art_display = serializers.CharField(source='get_art_display', read_only=True)
    stimmprinzip_display = serializers.CharField(
        source='get_stimmprinzip_display', read_only=True,
    )
    stimm_verteilerschluessel_text = serializers.SerializerMethodField()
    tagesordnung = serializers.SerializerMethodField()
    stimmgrundlagen = EVStimmgrundlageSerializer(many=True, read_only=True)
    task_status = serializers.SerializerMethodField()
    ladungsfrist = serializers.SerializerMethodField()
    erstellt_von_name = serializers.SerializerMethodField()
    einladungs_pdf_dateiname = serializers.CharField(
        source='einladungs_pdf.dateiname', read_only=True, default=None,
    )

    class Meta:
        model = Eigentuemerversammlung
        fields = [
            'id', 'objekt', 'objekt_bezeichnung', 'objektnummer',
            'arbeitsname', 'art', 'art_display',
            'termin', 'ort', 'raum_buchung_notizen', 'terminvorschlaege',
            'stimmprinzip', 'stimmprinzip_display',
            'stimm_verteilerschluessel', 'stimm_verteilerschluessel_text',
            'stimm_wirtschaftsjahr',
            'status', 'status_display', 'task_status', 'ladungsfrist',
            'versammlungsort',
            'einladungstext', 'einladungs_pdf', 'einladungs_pdf_dateiname',
            'protokoll_pdf', 'tagesordnung', 'stimmgrundlagen',
            'versammlungsleiter', 'protokollfuehrer',
            'einladung_versendet_am', 'tagesordnung_nach_versand_geaendert',
            'durchgefuehrt_am',
            'erstellt_am', 'erstellt_von', 'erstellt_von_name',
        ]
        read_only_fields = fields

    def get_stimm_verteilerschluessel_text(self, obj):
        vs = obj.stimm_verteilerschluessel
        return f'{vs.schluessel} {vs.bezeichnung}' if vs else None

    def get_tagesordnung(self, obj):
        # Baum-Reihenfolge (Haupt-TOP gefolgt von seinen Unterpunkten) statt
        # der bloßen Nummern-Sortierung des Meta.ordering.
        from apps.versammlung.services import tagesordnung_service

        tops = tagesordnung_service.geordnete_tagesordnung(obj)
        return TagesordnungspunktSerializer(tops, many=True).data

    def get_task_status(self, obj):
        return ev_service.task_status(obj)

    def get_ladungsfrist(self, obj):
        # Lokaler Import: einladung_service zieht WeasyPrint nach, das soll
        # nicht bei jedem Serializer-Import geladen werden.
        from apps.versammlung.services import einladung_service

        return einladung_service.pruefe_ladungsfrist(obj)

    def get_erstellt_von_name(self, obj):
        return _user_name(obj.erstellt_von)


class EigentuemerversammlungCreateSerializer(serializers.Serializer):
    """Eingabe für ``POST /versammlungen/``."""

    objekt = serializers.PrimaryKeyRelatedField(queryset=Objekt.objects.all())
    arbeitsname = serializers.CharField(
        max_length=200, required=True, allow_blank=False,
    )
    ort = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')
    versammlungsort = serializers.PrimaryKeyRelatedField(
        queryset=Versammlungsort.objects.all(), required=False, allow_null=True,
        help_text='Katalogeintrag zur Vorbelegung — "ort" bleibt das '
                  'maßgebliche GoBD-Textfeld (Snapshot) und wird vom Frontend '
                  'aus dem gewählten Katalogeintrag befüllt.',
    )
    art = serializers.ChoiceField(
        choices=Eigentuemerversammlung.ART_CHOICES, default='ordentlich',
    )
    stimmprinzip = serializers.ChoiceField(
        choices=Eigentuemerversammlung.STIMMPRINZIP_CHOICES, default='kopf',
    )
    stimm_verteilerschluessel = serializers.PrimaryKeyRelatedField(
        queryset=Verteilerschluessel.objects.all(), required=False, allow_null=True,
    )
    stimm_wirtschaftsjahr = serializers.IntegerField(default=0)
    einladungstext = serializers.CharField(required=False, allow_blank=True)


class EigentuemerversammlungUpdateSerializer(serializers.Serializer):
    """Eingabe für ``PATCH /versammlungen/{id}/``.

    Terminfelder laufen über ``ev_service.aktualisiere_terminierung`` (Audit),
    die übrigen Felder werden direkt gesetzt. ``status`` und die Task-Flags
    sind hier bewusst NICHT enthalten — dafür gibt es eigene Aktionen.
    """

    termin = serializers.DateTimeField(required=False, allow_null=True)
    ort = serializers.CharField(max_length=255, required=False, allow_blank=True)
    versammlungsort = serializers.PrimaryKeyRelatedField(
        queryset=Versammlungsort.objects.all(), required=False, allow_null=True,
        help_text='Katalogeintrag zur Vorbelegung — "ort" bleibt das '
                  'maßgebliche Textfeld und wird dadurch NICHT automatisch '
                  'überschrieben.',
    )
    raum_buchung_notizen = serializers.CharField(required=False, allow_blank=True)
    terminvorschlaege = serializers.ListField(required=False)

    arbeitsname = serializers.CharField(
        max_length=200, required=False, allow_blank=False,
    )
    art = serializers.ChoiceField(
        choices=Eigentuemerversammlung.ART_CHOICES, required=False,
    )
    stimmprinzip = serializers.ChoiceField(
        choices=Eigentuemerversammlung.STIMMPRINZIP_CHOICES, required=False,
    )
    stimm_verteilerschluessel = serializers.PrimaryKeyRelatedField(
        queryset=Verteilerschluessel.objects.all(), required=False, allow_null=True,
    )
    stimm_wirtschaftsjahr = serializers.IntegerField(required=False)
    einladungstext = serializers.CharField(required=False, allow_blank=True)
    versammlungsleiter = serializers.CharField(
        max_length=200, required=False, allow_blank=True,
    )
    protokollfuehrer = serializers.CharField(
        max_length=200, required=False, allow_blank=True,
    )

    TERMIN_FELDER = (
        'termin', 'ort', 'versammlungsort', 'raum_buchung_notizen',
        'terminvorschlaege',
    )
    DIREKT_FELDER = (
        'arbeitsname', 'art', 'stimmprinzip', 'stimm_verteilerschluessel',
        'stimm_wirtschaftsjahr',
        'einladungstext', 'versammlungsleiter', 'protokollfuehrer',
    )


# ---------------------------------------------------------------------------
# Phase D: Durchführung und Beschlussfassung (Spec v1.1 Kap. 10.1)
# ---------------------------------------------------------------------------

class EVStimmeSerializer(serializers.ModelSerializer):
    person_name = serializers.CharField(source='teilnehmer.person.name', read_only=True)
    votum_display = serializers.CharField(source='get_votum_display', read_only=True)

    class Meta:
        model = EVStimme
        fields = [
            'id', 'top', 'teilnehmer', 'person_name', 'votum', 'votum_display',
            'stimmkraft', 'erfasst_am', 'erfasst_von',
        ]
        read_only_fields = fields


class AnwesenheitSerializer(serializers.Serializer):
    """Eingabe für ``PATCH /ev-teilnehmer/{id}/``.

    Alle Felder optional — es wird nur geändert, was übergeben wird.
    ``ist_anwesend=null`` setzt die Erfassung bewusst auf "offen" zurück.
    """

    ist_anwesend = serializers.BooleanField(required=False, allow_null=True)
    vertreten_durch = serializers.PrimaryKeyRelatedField(
        queryset=Person.objects.all(), required=False, allow_null=True,
    )
    vertreter_name = serializers.CharField(
        max_length=200, required=False, allow_blank=True,
    )
    vollmacht_dokument = serializers.PrimaryKeyRelatedField(
        queryset=Dokument.objects.all(), required=False, allow_null=True,
    )
    zusage_status = serializers.ChoiceField(
        choices=EVTeilnehmer.ZUSAGE_CHOICES, required=False,
    )


class AbstimmungSerializer(serializers.Serializer):
    """Eingabe für ``POST /tagesordnungspunkte/{id}/abstimmung/`` (Summenerfassung)."""

    ja = serializers.DecimalField(max_digits=12, decimal_places=4)
    nein = serializers.DecimalField(max_digits=12, decimal_places=4)
    enthaltung = serializers.DecimalField(
        max_digits=12, decimal_places=4, required=False, default=0,
    )
    bemerkung = serializers.CharField(required=False, allow_blank=True)


class EinzelstimmenErgebnisSerializer(serializers.Serializer):
    """Das vom Abstimmtool final bewertete Ergebnis eines TOP.

    Das Tool ist die Beschluss-Autorität (vor Ort verkündet) — immocore
    übernimmt diese Werte 1:1 und bewertet NICHT neu. ``ergebnis`` kennt nur
    ``angenommen``/``abgelehnt``: Stimmengleichheit ist kein Mehrheitsbeschluss
    und wird vom Tool bereits als ``abgelehnt`` geliefert.

    API-Vertrag v1.5: bei doppelt qualifizierter Mehrheit (§ 21 Abs. 2 Nr. 1 WEG)
    liefert das Tool zusätzlich die 2. Achse (MEA) in ``ja_2``/``nein_2``;
    ``ja``/``nein`` sind dann die 1. Achse (Köpfe). Beide werden zum Nachweis
    gespeichert; die Entscheidung in ``ergebnis`` bleibt maßgeblich.
    """

    ja = serializers.DecimalField(max_digits=12, decimal_places=4)
    nein = serializers.DecimalField(max_digits=12, decimal_places=4)
    enthaltung = serializers.DecimalField(
        max_digits=12, decimal_places=4, required=False, default=0,
    )
    ja_2 = serializers.DecimalField(
        max_digits=12, decimal_places=4, required=False, allow_null=True,
    )
    nein_2 = serializers.DecimalField(
        max_digits=12, decimal_places=4, required=False, allow_null=True,
    )
    ergebnis = serializers.ChoiceField(choices=['angenommen', 'abgelehnt'])
    bemerkung = serializers.CharField(required=False, allow_blank=True, default='')


class EinzelstimmenSerializer(serializers.Serializer):
    """Eingabe für ``POST /tagesordnungspunkte/{id}/einzelstimmen/``.

    ``ergebnis`` ist optional: liefert das Tool es mit (Regelfall ab
    Vertrag v1.3), speichert immocore es unverändert. Fehlt es (Altpfad /
    Robustheit), leitet immocore das Ergebnis weiterhin selbst aus den
    namentlichen Stimmen ab — dann gewichtet nach ``top.stimmgrundlage``.
    """

    voten = serializers.DictField(
        child=serializers.ChoiceField(choices=EVStimme.VOTUM_CHOICES),
    )
    ergebnis = EinzelstimmenErgebnisSerializer(required=False)
    # Optionaler, im Abstimmtool final formulierter Beschlusstext. Ist er
    # gesetzt, übernimmt immocore ihn ohne Nachfrage in top.beschlussvorlage
    # (das Tool ist die Autorität für den verkündeten Wortlaut).
    beschlusstext = serializers.CharField(required=False, allow_blank=True)


class ErgebnisStatusSerializer(serializers.Serializer):
    """Eingabe für ``POST /tagesordnungspunkte/{id}/ergebnis-status/``."""

    ergebnis = serializers.ChoiceField(choices=['vertagt', 'entfallen'])
    bemerkung = serializers.CharField(required=False, allow_blank=True, default='')


class BeschlussSerializer(serializers.ModelSerializer):
    objekt_bezeichnung = serializers.CharField(
        source='objekt.bezeichnung', read_only=True,
    )
    top_nummer = serializers.IntegerField(source='top.nummer', read_only=True, default=None)
    top_nummer_anzeige = serializers.CharField(
        source='top.nummer_anzeige', read_only=True, default=None,
    )
    top_titel = serializers.CharField(source='top.titel', read_only=True, default=None)
    anfechtung_status_display = serializers.CharField(
        source='get_anfechtung_status_display', read_only=True,
    )
    ergebnis_display = serializers.CharField(
        source='get_ergebnis_display', read_only=True,
    )
    dokument_dateiname = serializers.CharField(
        source='dokument.dateiname', read_only=True, default=None,
    )
    vorgang_nummer = serializers.CharField(
        source='vorgang.nummer', read_only=True, default=None,
    )
    erstellt_von_name = serializers.SerializerMethodField()

    class Meta:
        model = Beschluss
        fields = [
            'id', 'objekt', 'objekt_bezeichnung', 'nummer', 'ev',
            'top', 'top_nummer', 'top_nummer_anzeige', 'top_titel',
            'beschluss_datum', 'ort', 'ueberschrift', 'wortlaut', 'anmerkung',
            'ergebnis', 'ergebnis_display',
            'dokument', 'dokument_dateiname', 'vorgang', 'vorgang_nummer',
            'anfechtung_status', 'anfechtung_status_display', 'anfechtung_notiz',
            'aufgehoben_am', 'gerichtlicher_hinweis',
            'erstellt_am', 'erstellt_von', 'erstellt_von_name',
        ]
        # § 24 Abs. 7 WEG: Wortlaut und Ergebnis sind unveränderlich; Anfechtung
        # wird ausschließlich über die Aktion 'anfechtung' vermerkt.
        read_only_fields = fields

    def get_erstellt_von_name(self, obj):
        return _user_name(obj.erstellt_von)


class BeschlussManuellSerializer(serializers.Serializer):
    """Eingabe für ``POST /beschluesse/manuell/`` — Nachpflege Altbestand.

    Nur die Erfassungsfelder; die Anlage selbst erledigt
    ``beschluss_service.erfasse_manuell``. ``nummer`` ist optional: leer =
    nächste freie Nummer, gesetzt = historische Nummer des Vorverwalters
    (Zähler wird nachgezogen). ``datei`` ist das optionale eingescannte
    Original-Protokoll.
    """

    objekt = serializers.PrimaryKeyRelatedField(queryset=Objekt.objects.all())
    nummer = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    beschluss_datum = serializers.DateField()
    ort = serializers.CharField(required=False, allow_blank=True, default='')
    ueberschrift = serializers.CharField(required=False, allow_blank=True, default='')
    wortlaut = serializers.CharField()
    anmerkung = serializers.CharField(required=False, allow_blank=True, default='')
    ergebnis = serializers.ChoiceField(choices=Beschluss.ERGEBNIS_CHOICES)
    datei = serializers.FileField(required=False, allow_null=True)


class VersammlungsortSerializer(serializers.ModelSerializer):
    """CRUD-Serializer für den Katalog Versammlungsorte (Spec v1.1 Kap. 1)."""

    class Meta:
        model = Versammlungsort
        fields = [
            'id', 'bezeichnung', 'strasse', 'plz', 'ort_text', 'zusatz', 'aktiv',
        ]
        read_only_fields = ['id']


class StimmgrundlageHinzufuegenSerializer(serializers.Serializer):
    """Eingabe für ``POST /versammlungen/{id}/stimmgrundlage-hinzufuegen/``."""

    verteilerschluessel = serializers.PrimaryKeyRelatedField(
        queryset=Verteilerschluessel.objects.all(), required=False, allow_null=True,
    )
    ist_kopfprinzip = serializers.BooleanField(default=False)
    wirtschaftsjahr = serializers.IntegerField(default=0)
    ist_standard = serializers.BooleanField(default=False)


class CheckoutZuruecknehmenSerializer(serializers.Serializer):
    """Eingabe für ``POST /versammlungen/{id}/checkout-zuruecknehmen/``."""

    grund = serializers.CharField()


class AnfechtungSerializer(serializers.Serializer):
    """Eingabe für ``POST /beschluesse/{id}/anfechtung/``."""

    anfechtung_status = serializers.ChoiceField(choices=Beschluss.ANFECHTUNG_CHOICES)
    notiz = serializers.CharField(required=False, allow_blank=True, default='')
    aufgehoben_am = serializers.DateField(required=False, allow_null=True)
    gerichtlicher_hinweis = serializers.CharField(
        required=False, allow_blank=True, default='',
    )
