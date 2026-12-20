"""
Serializer der BK-Abrechnung Mieter (Phase 6b-1/6b-2) - reine Ein-/Ausgabeform; die Fachregeln liegen in ``services/bk_abrechnung_service``.

Die Ausgabe-Serializer sind vollstaendig read-only (geschrieben wird nur ueber die Service-Endpunkte); ``aenderbar`` zeigt, ob die Abrechnung
noch geaendert werden darf (false ab Status 'verbucht'). Der Eingabe-Serializer der Kostenposition lehnt ab Status 'verbucht' ab.
"""
from rest_framework import serializers

from apps.objekte.models import Wirtschaftsjahr

from .models import (
    BKKostenart, BKKostenzuordnung, MietBKAbrechnung, MietBKKostenposition, MietBKMieterabrechnung, MietBKMieterposition, MietBKNutzungsabschnitt,
)
from .services import bk_abrechnung_service as service
from .services import bk_abstimmung_service as abstimmung
from .services import bk_ausgabe_service as ausgabe
from .services import bk_berechnung_service as berechnung
from .services import bk_versand_service as versand


class BKKostenpositionSerializer(serializers.ModelSerializer):
    kostenart_code = serializers.CharField(source='kostenart.code', read_only=True)
    kostenart_bezeichnung = serializers.CharField(source='kostenart.bezeichnung', read_only=True)

    class Meta:
        model = MietBKKostenposition
        fields = [
            'id', 'abrechnung', 'kostenart', 'kostenart_code', 'kostenart_bezeichnung', 'kontonummer', 'bezeichnung', 'quelle',
            'betrag_netto', 'ust_beleg', 'betrag_brutto', 'vorsteuer_kz_info', 'schluessel', 'umlegen', 'begruendung', 'herkunft',
            'erstellt_von', 'erstellt_am',
        ]
        read_only_fields = fields


class BKNutzungsabschnittSerializer(serializers.ModelSerializer):
    einheit_nr = serializers.CharField(source='einheit.einheit_nr', read_only=True)
    mieter_name = serializers.SerializerMethodField()
    vertragsnummer = serializers.CharField(source='mietvertrag.vertragsnummer', read_only=True, default=None)

    class Meta:
        model = MietBKNutzungsabschnitt
        fields = ['id', 'einheit', 'einheit_nr', 'mietvertrag', 'vertragsnummer', 'mieter_name', 'leerstand', 'von', 'bis', 'tage', 'personen']
        read_only_fields = fields

    def get_mieter_name(self, obj):
        return obj.mietvertrag.mieter.name if obj.mietvertrag_id else None


class BKAbrechnungListeSerializer(serializers.ModelSerializer):
    objekt_bezeichnung = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    aenderbar = serializers.SerializerMethodField()
    ersetzt_durch = serializers.SerializerMethodField()

    class Meta:
        model = MietBKAbrechnung
        fields = [
            'id', 'objekt', 'objekt_bezeichnung', 'wirtschaftsjahr', 'zeitraum_von', 'zeitraum_bis', 'version', 'ersetzt', 'ersetzt_durch', 'status',
            'abrechnungsdatum', 'frist_bis', 'frist_ausnahme_begruendung', 'frist_ausnahme_von', 'frist_ausnahme_am', 'kostenbasis_hash', 'vorschau_hash',
            'summe_kosten', 'summe_umgelegt', 'summe_vermieteranteil', 'summe_nicht_umlagefaehig', 'aenderbar', 'erstellt_von', 'erstellt_am',
            'berechnet_am', 'geprueft_am', 'verbucht_von', 'verbucht_am', 'versendet_am', 'storniert_von', 'storniert_am', 'storno_grund',
        ]
        read_only_fields = fields

    def get_aenderbar(self, obj):
        return obj.status not in service.STATUS_FEST

    def get_ersetzt_durch(self, obj):
        """ID der Folgeversion (hoechstens eine, ``uniq_miet_bk_abr_ersetzt``) oder None."""
        nachfolger = next(iter(obj.ersetzt_durch.all()), None)
        return nachfolger.pk if nachfolger is not None else None


class BKMieterpositionSerializer(serializers.ModelSerializer):
    bezeichnung = serializers.CharField(source='kostenposition.bezeichnung', read_only=True)
    kontonummer = serializers.CharField(source='kostenposition.kontonummer', read_only=True)

    class Meta:
        model = MietBKMieterposition
        fields = ['id', 'kostenposition', 'bezeichnung', 'kontonummer', 'wert_nutzer', 'wert_gesamt', 'tage', 'anteil', 'betrag_netto', 'betrag_brutto']
        read_only_fields = fields


class BKMieterabrechnungSerializer(serializers.ModelSerializer):
    """Ergebnis je Mietvertrag: positiv = Nachzahlung, negativ = Erstattung (``richtung``). Steuerfrei: ``kosten_netto`` = Brutto-Anteile (Feldbedeutung im Modell)."""
    vertragsnummer = serializers.CharField(source='mietvertrag.vertragsnummer', read_only=True)
    mieter_name = serializers.CharField(source='mietvertrag.mieter.name', read_only=True)
    einheit_nr = serializers.CharField(source='mietvertrag.einheit.einheit_nr', read_only=True)
    richtung = serializers.CharField(read_only=True, allow_null=True)
    positionen = BKMieterpositionSerializer(many=True, read_only=True)
    sollstellung = serializers.SerializerMethodField()
    gutschrift = serializers.SerializerMethodField()
    buchungsstatus = serializers.CharField(read_only=True)
    dokument = serializers.SerializerMethodField()
    rechnungsnummer = serializers.SerializerMethodField()
    schreiben = serializers.SerializerMethodField()
    zugang_vorschlag = serializers.SerializerMethodField()
    fristampel = serializers.SerializerMethodField()

    class Meta:
        model = MietBKMieterabrechnung
        fields = [
            'id', 'mietvertrag', 'vertragsnummer', 'mieter_name', 'einheit_nr', 'personenkonto', 'von', 'bis', 'tage', 'umsatzsteuer_option',
            'ust_satz', 'buchungsmethode', 'mietverhaeltnis_art', 'kosten_netto', 'kosten_ust', 'kosten_brutto', 'vz_soll_netto', 'vz_soll_ust',
            'vz_bezahlt', 'vz_offen', 'vz_altsystem_netto', 'vz_altsystem_ust', 'vz_altsystem_begruendung', 'ergebnis_netto', 'ergebnis_ust',
            'ergebnis_brutto', 'vorher_verbucht_netto', 'vorher_verbucht_ust', 'vorher_verbucht_brutto', 'buchung_netto', 'buchung_ust', 'buchung_brutto',
            'richtung', 'sollstellung', 'gutschrift', 'buchungsstatus', 'positionen', 'dokument', 'rechnungsnummer',
            'versandweg', 'versendet_am', 'schreiben', 'zugang_am', 'zugang_art', 'zugang_nachweis', 'zugang_erfasst_am', 'zugang_vorschlag', 'fristampel',
        ]
        read_only_fields = fields

    def get_zugang_vorschlag(self, obj):
        """Vermuteter Zugang (6d-3, nur lesend; wird nie automatisch gesetzt): ``{zugang_am, zugang_art, versandtag, puffer_tage, uebernehmbar}`` oder None."""
        return versand.zugang_vorschlag(obj)

    def get_fristampel(self, obj):
        """Ampel der Abrechnungsfrist (6d-3, nur lesend): ``{zustand, code, text, frist_bis, tage_bis_frist, zugang_am}``."""
        return versand.fristampel(obj)

    def get_dokument(self, obj):
        """Das finale Abrechnungs-PDF im DMS (6d-1, nur lesend): ``{id, dateiname, sha256}`` oder None, solange es nicht erzeugt wurde."""
        d = obj.dokument if obj.dokument_id is not None else None
        return None if d is None else {'id': d.pk, 'dateiname': d.dateiname, 'sha256': d.sha256}

    def get_schreiben(self, obj):
        """Das juengste nicht verworfene Anschreiben (6d-2, nur lesend): ``{id, nummer, status, kanal}`` oder None."""
        liste = [s for s in obj.korrespondenz_schreiben.all() if s.status != 'verworfen']
        s = max(liste, key=lambda x: (x.erstellt_am, str(x.pk)), default=None)
        return None if s is None else {'id': s.pk, 'nummer': s.nummer, 'status': s.status, 'kanal': s.kanal}

    def get_rechnungsnummer(self, obj):
        """``BK<Jahr>-<Vertragsnummer>-V<Version>`` - nur bei steuerpflichtigen Mieterabrechnungen, sonst None."""
        return ausgabe.rechnungsnummer(obj)

    def get_sollstellung(self, obj):
        ss = obj.sollstellung if obj.sollstellung_id is not None else None
        return None if ss is None else {'id': ss.pk, 'opos_nr': ss.opos_nr, 'status': ss.status, 'faellig_am': ss.faellig_am, 'summe_brutto': ss.summe_brutto,
                                        'ist_betrag': ss.ist_betrag}

    def get_gutschrift(self, obj):
        z = obj.gutschrift if obj.gutschrift_id is not None else None
        return None if z is None else {'id': z.pk, 'betrag': z.betrag, 'guthaben': z.guthaben, 'status': z.status, 'zahlungsdatum': z.zahlungsdatum}


class BKAbrechnungDetailSerializer(BKAbrechnungListeSerializer):
    """Kopf, Kostenpositionen, Nutzungsabschnitte, Mieterabrechnungen (mit Positionen), Hindernisse/Warnungen.

    Hindernisse werden bei aenderbarer Abrechnung live berechnet (``bk_berechnung_service.alle_hinweise``: Stammdaten/Kosten plus Verteilung),
    sonst kommt der gespeicherte Snapshot (``hinweise``). ``hindernisse`` enthaelt wie in 6b-1 alle Eintraege (Schwere 'hindernis' blockiert),
    ``warnungen`` nur die Warnungen/Infos; ``berechenbar`` = kein Eintrag der Schwere 'hindernis'.
    """
    kostenpositionen = BKKostenpositionSerializer(many=True, read_only=True)
    nutzungsabschnitte = BKNutzungsabschnittSerializer(many=True, read_only=True)
    mieterabrechnungen = BKMieterabrechnungSerializer(many=True, read_only=True)
    hindernisse = serializers.SerializerMethodField()
    warnungen = serializers.SerializerMethodField()
    berechenbar = serializers.SerializerMethodField()
    abstimmung = serializers.SerializerMethodField()
    versandstand = serializers.SerializerMethodField()
    fristampel = serializers.SerializerMethodField()

    class Meta(BKAbrechnungListeSerializer.Meta):
        fields = BKAbrechnungListeSerializer.Meta.fields + [
            'kostenpositionen', 'nutzungsabschnitte', 'mieterabrechnungen', 'altsystem_vz', 'hindernisse', 'warnungen', 'berechenbar', 'hinweise', 'abstimmung', 'versandstand',
            'fristampel',
        ]
        read_only_fields = fields

    def get_versandstand(self, obj):
        """Zaehler ``{gesamt, mit_pdf, versendet, zugegangen}`` der Mieterabrechnungen dieser Version (6d-2/6d-3)."""
        return versand.versandstand(obj, list(obj.mieterabrechnungen.all()))

    def get_fristampel(self, obj):
        """Schlechtester Zustand der Fristampel ueber alle Mieterabrechnungen der Version (6d-3, nur lesend)."""
        return versand.fristampel_abrechnung(obj, list(obj.mieterabrechnungen.all()))

    def get_abstimmung(self, obj):
        """Abstimmung A-BK1/A-BK2 (nur Hinweise; leer, solange die Abrechnung nicht die aktive verbuchte Version ist)."""
        return abstimmung.bk_abstimmung(obj)

    def _eintraege(self, obj):
        if not hasattr(obj, '_bk_eintraege'):
            obj._bk_eintraege = obj.hinweise if obj.status in service.STATUS_FEST else berechnung.alle_hinweise(obj)
        return obj._bk_eintraege

    def get_hindernisse(self, obj):
        return self._eintraege(obj)

    def get_warnungen(self, obj):
        return [e for e in self._eintraege(obj) if e['schwere'] != 'hindernis']

    def get_berechenbar(self, obj):
        return not any(e['schwere'] == 'hindernis' for e in self._eintraege(obj))


class BKAbrechnungAnlegenSerializer(serializers.Serializer):
    """Zeitraum und/oder Wirtschaftsjahr; ohne Zeitraum gilt das ganze Wirtschaftsjahr."""
    zeitraum_von = serializers.DateField(required=False, allow_null=True)
    zeitraum_bis = serializers.DateField(required=False, allow_null=True)
    wirtschaftsjahr = serializers.PrimaryKeyRelatedField(queryset=Wirtschaftsjahr.objects.all(), required=False, allow_null=True)


class BKKostenpositionEingabeSerializer(serializers.Serializer):
    """Manuelle/externe Kostenposition; die Pflichtbegruendung und alle Fachregeln prueft der Service, hier nur Form und Sperre."""
    kostenart = serializers.PrimaryKeyRelatedField(queryset=BKKostenart.objects.all())
    kontonummer = serializers.CharField(required=False, allow_blank=True, default='', max_length=6)
    bezeichnung = serializers.CharField(max_length=200)
    betrag_netto = serializers.DecimalField(max_digits=14, decimal_places=2)
    ust_beleg = serializers.DecimalField(max_digits=14, decimal_places=2, required=False, default=0)
    schluessel = serializers.ChoiceField(choices=BKKostenzuordnung.SCHLUESSEL_ART_CHOICES, default='flaeche')
    begruendung = serializers.CharField(allow_blank=True, required=False, default='')
    quelle = serializers.ChoiceField(choices=[(q, q) for q in service.MANUELLE_QUELLEN], default='manuell')

    def validate(self, attrs):
        abrechnung = self.context['abrechnung']
        if abrechnung.status in service.STATUS_FEST:
            raise serializers.ValidationError('Die Abrechnung ist verbucht und kann nicht mehr geändert werden.')
        return attrs


class BKExterneVerteilungSerializer(serializers.Serializer):
    """``verteilung``: {mietvertrag_id: {betrag_netto, betrag_brutto}}; Summen, Vertraege und Pflichtbegruendung prueft der Service."""
    verteilung = serializers.DictField(child=serializers.DictField(), allow_empty=True)
    begruendung = serializers.CharField(allow_blank=True, required=False, default='')


class BKAltsystemVorauszahlungSerializer(serializers.Serializer):
    mietvertrag = serializers.UUIDField()
    netto = serializers.DecimalField(max_digits=14, decimal_places=2)
    ust = serializers.DecimalField(max_digits=14, decimal_places=2, required=False, default=0)
    begruendung = serializers.CharField(allow_blank=True, required=False, default='')


class BKVerbuchenSerializer(serializers.Serializer):
    """Verbuchen: ``vorschau_hash`` (Pflicht, die Pruefsumme der geprueften Abrechnung), optional Abrechnungsdatum (Default heute) und - nur fuer einen
    Superuser, mindestens 10 Zeichen - die Begruendung einer Ausnahme von der Abrechnungsfrist. Alle Fachregeln prueft der Service."""
    vorschau_hash = serializers.CharField(min_length=64, max_length=64)
    abrechnungsdatum = serializers.DateField(required=False, allow_null=True, default=None)
    frist_ausnahme_begruendung = serializers.CharField(required=False, allow_blank=True, default='', max_length=2000)


class BKStornoSerializer(serializers.Serializer):
    """Storno der Abrechnung (ganze Versionskette): Pflichtgrund mit mindestens 10 Zeichen (nach dem Trimmen). Alle Fachregeln prueft der Service."""
    grund = serializers.CharField(min_length=10, max_length=2000)


class BKPdfErzeugenSerializer(serializers.Serializer):
    """Finale PDFs erzeugen: optional nur fuer die genannten Mieterabrechnungen (Default: alle der Abrechnung). Alle Fachregeln prueft der Service."""
    mieterabrechnung_ids = serializers.ListField(child=serializers.UUIDField(), required=False, allow_empty=False)


class BKVersandSerializer(serializers.Serializer):
    """Versand vorbereiten/versenden: optional nur fuer die genannten Mieterabrechnungen (Default: alle passenden) und optional ``kanal='brief'`` (E-Mail -> Brief erzwingen).
    Alle Fachregeln prueft der Service."""
    mieterabrechnung_ids = serializers.ListField(child=serializers.UUIDField(), required=False, allow_empty=False)
    kanal = serializers.ChoiceField(choices=['brief'], required=False, allow_null=True)


class BKVersandManuellSerializer(serializers.Serializer):
    """Versand ausserhalb des Systems vermerken: Versandweg, Versanddatum (Tag) und Pflicht-Nachweis. Alle Fachregeln (Datum, Set-once, PDF) prueft der Service."""
    versandweg = serializers.ChoiceField(choices=MietBKMieterabrechnung.VERSANDWEG_CHOICES)
    versendet_am = serializers.DateField()
    nachweis = serializers.CharField(max_length=2000)


class BKZugangSerializer(serializers.Serializer):
    """Zugang erfassen: Datum, manuelle Art (nie ``*_vermutet``) und Nachweis; die Aenderung eines gesetzten Zugangs (nur Superuser, Nachweis >= 10 Zeichen) prueft der Service."""
    zugang_am = serializers.DateField()
    zugang_art = serializers.ChoiceField(choices=[(a, a) for a in versand.ZUGANG_ARTEN_MANUELL])
    nachweis = serializers.CharField(max_length=2000, required=False, allow_blank=True, default='')


class BKIdsSerializer(serializers.Serializer):
    """Ausdrueckliche Auswahl von Mieterabrechnungen (Pflicht, nie leer) - z. B. Zugangsvorschlag uebernehmen."""
    mieterabrechnung_ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False)
