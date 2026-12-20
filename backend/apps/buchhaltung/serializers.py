from decimal import Decimal

from rest_framework import serializers
from apps.objekte.models import Wirtschaftsjahr, EinheitVerbrauch
from apps.konten.models import KontoVerteilerSchluessel
from .models import (
    Buchungsart, Buchung, Buchungsstapel, OffenerPosten, KreditorOP,
    CamtImportEinstellung, CamtImportLog, ImportOrdnerEinstellung, Kontoumsatz,
    BankMatchRegel, BankErkennungsLog,
    Mahnlauf, Mahnung, Mahnsperre, MahnEinstellung,
    Forderungsfall, Basiszinssatz,
    RAPPosition, RAPAufloesung,
    BankImport, Jahresabrechnung, EinzelAbrechnung,
    LastschriftLauf,
    HausgeldSollstellungslauf, HausgeldSollstellung, SollstellungSplit,
    MietSollstellungslauf, MietSollstellung, MietSollstellungPosition,
    MietZahlung, MietZahlungZuordnung, MietRuecklastschriftHinweis,
    AutoLaufProtokoll,
    SepaZahlungslauf,
    UStVoranmeldung, UStFinanzamtZahlung,
    VorsteuerSchluessel, VorsteuerAusgleich, VorsteuerAusgleichPosition,
)


class WirtschaftsjahrSerializer(serializers.ModelSerializer):
    beginn_datum   = serializers.DateField(read_only=True)
    ende_datum     = serializers.DateField(read_only=True)
    objekt_nr      = serializers.CharField(source='objekt.objektnummer', read_only=True)
    objekt_bezeichnung = serializers.CharField(source='objekt.bezeichnung', read_only=True)

    class Meta:
        model = Wirtschaftsjahr
        fields = [
            'id', 'objekt', 'objekt_nr', 'objekt_bezeichnung',
            'jahr', 'beginn_monat', 'status',
            'vorjahr', 'eroeffnet_am', 'eroeffnet_von',
            'abgeschlossen_am', 'beginn_datum', 'ende_datum',
        ]
        read_only_fields = ['id', 'eroeffnet_am', 'abgeschlossen_am']


class KontoVerteilerSchluesselSerializer(serializers.ModelSerializer):
    class Meta:
        model  = KontoVerteilerSchluessel
        fields = '__all__'
        read_only_fields = ['id']


class EinheitVerbrauchSerializer(serializers.ModelSerializer):
    class Meta:
        model  = EinheitVerbrauch
        fields = '__all__'
        read_only_fields = ['id']


class BuchungsartSerializer(serializers.ModelSerializer):
    class Meta:
        model = Buchungsart
        fields = '__all__'
        read_only_fields = ['id']


class BuchungSerializer(serializers.ModelSerializer):
    erstellt_von = serializers.HiddenField(default=serializers.CurrentUserDefault())
    soll_konto_nr = serializers.CharField(source='soll_konto.kontonummer', read_only=True)
    soll_konto_name = serializers.CharField(source='soll_konto.kontoname', read_only=True)
    haben_konto_nr = serializers.CharField(source='haben_konto.kontonummer', read_only=True)
    haben_konto_name = serializers.CharField(source='haben_konto.kontoname', read_only=True)
    buchungsart_kuerzel = serializers.CharField(
        source='buchungsart.kuerzel', read_only=True
    )

    class Meta:
        model = Buchung
        fields = '__all__'
        # miet_sollstellung / miet_zahlung werden nur von den Miet-Services gesetzt, ust_voranmeldung nur vom
        # Voranmeldungs-Service (sonst liesse sich die USt-Zeitraumsperre per FK umgehen).
        # eingangsrechnung (Stufe 5b) setzt nur der Rechnungs-Service (Vorsteuer-Beine einer Eingangsrechnung);
        # vorsteuer_ausgleich (Stufe 5c-4) nur der Jahresausgleich-Service (Berichtigungsbeine 1576 <-> Aufwand).
        # miet_kaution_bewegung (Stufe 4f-8a) nur der Kautionsservice (sonst liesse sich der Riegel auf 1650 per FK umgehen).
        read_only_fields = ['id', 'erstellt_am', 'miet_sollstellung', 'miet_zahlung', 'ust_voranmeldung',
                            'eingangsrechnung', 'vorsteuer_ausgleich', 'miet_kaution_bewegung']

    def validate(self, attrs):
        """
        Kreditorische Buchungen aus der Dialogbuchhaltung tragen die
        Kreditor-Seite nur als FK. Das fehlende Sachkonto 70xxx wird hier
        ergänzt, damit die Buchung im Hauptbuch vollständig ist.
        """
        from django.core.exceptions import ValidationError as DjangoValidationError
        from .services.kreditor_buchung_service import kreditorkonto_ergaenzen

        attrs = super().validate(attrs)

        # Stufe 5b: der Steuerschluessel 'vorsteuer' gehoert zum 1576-Bein einer Eingangsrechnung (DB-Constraint:
        # eingangsrechnung gesetzt) und kann nicht ueber die generische Buchungs-API vergeben werden.
        if attrs.get('steuer_kz') == 'vorsteuer' and (
            self.instance is None or self.instance.steuer_kz != 'vorsteuer'
        ):
            raise serializers.ValidationError(
                {'steuer_kz': 'Der Steuerschlüssel „vorsteuer“ wird nur von der Eingangsrechnung vergeben.'}
            )

        # Stufe 5b-2 (F9) + Sperre 1780: in ZH/SEV-Objekten bebucht die manuelle Journalbuchung 1576 und 1780
        # weder im Soll noch im Haben.
        # Geprueft wird nur, wenn Konten/Objekt gesetzt oder geaendert werden (Neuanlage, PUT, PATCH mit diesen Feldern);
        # die internen Services (Rechnung, Voranmeldung) gehen nicht ueber den Serializer.
        if self.instance is None or {'soll_konto', 'haben_konto', 'objekt'} & set(attrs):
            from apps.buchhaltung.services.ust_voranmeldung_sperre_service import (
                pruefe_manuelle_buchung_nicht_auf_ust_verrechnungskonten,
            )
            try:
                pruefe_manuelle_buchung_nicht_auf_ust_verrechnungskonten(
                    attrs['objekt'] if 'objekt' in attrs else getattr(self.instance, 'objekt', None),
                    attrs['soll_konto'] if 'soll_konto' in attrs else getattr(self.instance, 'soll_konto', None),
                    attrs['haben_konto'] if 'haben_konto' in attrs else getattr(self.instance, 'haben_konto', None),
                )
            except DjangoValidationError as exc:
                raise serializers.ValidationError(exc.messages)
            # Stufe 4f-8a: das Kautionskonto 1650 bebucht die manuelle Journal-/Dialogbuchung in ZH/SEV weder im Soll noch im Haben.
            from apps.buchhaltung.services.miet_kaution_sperre_service import (
                pruefe_manuelle_buchung_nicht_auf_kautionskonto,
            )
            try:
                pruefe_manuelle_buchung_nicht_auf_kautionskonto(
                    attrs['objekt'] if 'objekt' in attrs else getattr(self.instance, 'objekt', None),
                    attrs['soll_konto'] if 'soll_konto' in attrs else getattr(self.instance, 'soll_konto', None),
                    attrs['haben_konto'] if 'haben_konto' in attrs else getattr(self.instance, 'haben_konto', None),
                )
            except DjangoValidationError as exc:
                raise serializers.ValidationError(exc.messages)

        # Stufe 1: Mieterkonten sind reine Stammdaten — keine Buchung darauf.
        # Geprüft wird das (ggf. geänderte) Personenkonto der Buchung und das
        # Personenkonto eines gesetzten Unterkontos.
        def wert(feld):
            if feld in attrs:
                return attrs[feld]
            return getattr(self.instance, feld, None) if self.instance is not None else None

        kandidaten = [('personenkonto', wert('personenkonto'))]
        for feld in ('unterkonto', 'soll_unterkonto'):
            uk = wert(feld)
            kandidaten.append((feld, uk.personenkonto if uk is not None else None))
        for feld, pk_obj in kandidaten:
            if pk_obj is not None and pk_obj.vertrag_id is None:
                raise serializers.ValidationError({
                    feld: 'Mieterkonten: Diese Buchung ist nicht möglich. Zahlungseingänge werden über die Mietzahlung gebucht; Abgang und Saldovortrag sind für Mieterkonten gesperrt. Saldovortrag für Mieter unter Mieterkonto → Saldovortrag.',
                })

        try:
            return kreditorkonto_ergaenzen(attrs, instance=self.instance)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'kreditor': exc.messages})


class BuchungListSerializer(serializers.ModelSerializer):
    soll_konto_nr = serializers.CharField(source='soll_konto.kontonummer', read_only=True)
    haben_konto_nr = serializers.CharField(source='haben_konto.kontonummer', read_only=True)
    buchungsart_kuerzel = serializers.CharField(
        source='buchungsart.kuerzel', read_only=True
    )

    class Meta:
        model = Buchung
        fields = [
            'id', 'buchungsdatum', 'betrag', 'belegnr',
            'soll_konto_nr', 'haben_konto_nr',
            'buchungstext', 'verwendungszweck',
            'buchungsart_kuerzel', 'status',
        ]


class BuchungsstapelSerializer(serializers.ModelSerializer):
    erstellt_von = serializers.HiddenField(default=serializers.CurrentUserDefault())
    erstellt_von_name = serializers.CharField(source='erstellt_von.username', read_only=True)
    ausgebucht_von_name = serializers.CharField(source='ausgebucht_von.username', read_only=True)
    anzahl_buchungen = serializers.SerializerMethodField()
    gesamt_summe = serializers.SerializerMethodField()

    class Meta:
        model = Buchungsstapel
        fields = [
            'id', 'objekt', 'bezeichnung', 'status',
            'erstellt_von', 'erstellt_von_name', 'erstellt_am',
            'ausgebucht_von_name', 'ausgebucht_am',
            'anzahl_buchungen', 'gesamt_summe',
        ]
        read_only_fields = ['id', 'erstellt_am', 'ausgebucht_am']

    def get_anzahl_buchungen(self, obj):
        return obj.buchungen.count()

    def get_gesamt_summe(self, obj):
        from django.db.models import Sum
        result = obj.buchungen.aggregate(s=Sum('betrag'))['s']
        return float(result) if result else 0.0


class ImportOrdnerEinstellungSerializer(serializers.ModelSerializer):
    class Meta:
        model = ImportOrdnerEinstellung
        fields = ['id', 'bereich', 'import_ordner', 'archiv_ordner', 'fehler_ordner', 'aktiv']
        read_only_fields = ['id']


class OffenerPostenSerializer(serializers.ModelSerializer):
    eigentuemer_name = serializers.CharField(
        source='personenkonto.eigentuemer.name', read_only=True
    )
    einheit_nr = serializers.CharField(
        source='personenkonto.vertrag.einheit.einheit_nr', read_only=True
    )

    class Meta:
        model = OffenerPosten
        fields = '__all__'
        read_only_fields = ['id']



class CamtImportEinstellungSerializer(serializers.ModelSerializer):
    class Meta:
        model = CamtImportEinstellung
        fields = '__all__'
        read_only_fields = ['id', 'zuletzt_geprueft_am', 'letzter_import_am',
                            'letzter_import_datei']


class CamtImportLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = CamtImportLog
        fields = '__all__'
        read_only_fields = ['id', 'zeitpunkt']


class KontoumsatzSerializer(serializers.ModelSerializer):
    class Meta:
        model = Kontoumsatz
        fields = '__all__'
        read_only_fields = ['id', 'sha256_hash', 'importiert_am', 'ki_vorschlag']


class KreditorOPSerializer(serializers.ModelSerializer):
    kreditor_name = serializers.SerializerMethodField()
    rechnung_nr   = serializers.SerializerMethodField()
    betreff       = serializers.SerializerMethodField()
    art           = serializers.SerializerMethodField()

    def get_art(self, obj):
        """
        'forderung' | 'verbindlichkeit' — bestimmt beim Ausbuchen die
        Buchungsseite. Serverseitig ermittelt, damit Maske und Buchung nicht
        auseinanderlaufen.
        """
        return 'forderung' if obj.ist_forderung else 'verbindlichkeit'

    def get_kreditor_name(self, obj):
        k = obj.kreditor
        return k.name if k else ''

    def get_rechnung_nr(self, obj):
        return obj.rechnung.rechnungsnummer if obj.rechnung else ''

    def get_betreff(self, obj):
        if obj.rechnung:
            return getattr(obj.rechnung, 'betreff', '') or ''
        return ''

    class Meta:
        model  = KreditorOP
        fields = [
            'id', 'op_nummer',
            'betrag_ursprung', 'betrag_offen', 'faellig_ab', 'status',
            'kreditor_name', 'rechnung_nr', 'betreff', 'art',
        ]


# ---------------------------------------------------------------------------
# E-Banking Phase E — BankBuchung + BankMatchRegel
# ---------------------------------------------------------------------------

class _KontoInlineSerializer(serializers.Serializer):
    id             = serializers.UUIDField()
    kontonummer    = serializers.CharField()
    kontoname      = serializers.CharField()


class _PersonInlineSerializer(serializers.Serializer):
    id         = serializers.UUIDField()
    name       = serializers.SerializerMethodField()

    def get_name(self, obj):
        return obj.firmenname or f"{obj.vorname or ''} {obj.nachname or ''}".strip()


class _EVInlineSerializer(serializers.Serializer):
    id             = serializers.UUIDField()
    einheit_nr     = serializers.CharField(source='einheit.einheit_nr')
    eigentuemer    = serializers.SerializerMethodField()

    def get_eigentuemer(self, obj):
        p = getattr(obj, 'person', None)
        if not p:
            return ''
        return p.firmenname or f"{p.vorname or ''} {p.nachname or ''}".strip()


class BankErkennungsLogSerializer(serializers.ModelSerializer):
    class Meta:
        model  = BankErkennungsLog
        fields = [
            'id', 'stufe_erreicht', 'quelle', 'konfidenz',
            'auto_verbucht', 'details_json', 'erstellt_am',
        ]


class BankBuchungListSerializer(serializers.ListSerializer):
    """Berechnet die Mieter-Ansichten (Detail, Alternativen, Tilgungsvorschau) stapelweise fuer die ganze Liste."""

    def to_representation(self, data):
        from django.db.models import Manager
        objekte = list(data.all() if isinstance(data, Manager) else data)
        self.child.lade_mieter_ansichten(objekte)
        return [self.child.to_representation(obj) for obj in objekte]


class BankBuchungSerializer(serializers.ModelSerializer):
    erkannt_gegenkonto_detail    = _KontoInlineSerializer(source='erkannt_gegenkonto', read_only=True)
    erkannt_kreditor_detail      = _PersonInlineSerializer(source='erkannt_kreditor', read_only=True)
    erkannt_eigentumsverh_detail = _EVInlineSerializer(source='erkannt_eigentumsverhaeltnis', read_only=True)
    verbucht_von_username        = serializers.CharField(source='verbucht_von.username', read_only=True)
    erkennungs_log               = BankErkennungsLogSerializer(
        source='erkennungs_logs', many=True, read_only=True,
    )
    verbucht_personenkonto_detail = serializers.SerializerMethodField()
    # Stufe 4b-2: Mieter-Vorschlag (nur Lesen; Logik in services/miet_erkennung_ansicht.py)
    erkannt_personenkonto_detail  = serializers.SerializerMethodField()
    mieter_alternativen           = serializers.SerializerMethodField()
    mieter_tilgungsvorschau       = serializers.SerializerMethodField()

    def lade_mieter_ansichten(self, kontoumsaetze):
        from .services.miet_erkennung_ansicht import baue_mieter_ansichten
        if not hasattr(self, '_mieter_ansichten'):
            self._mieter_ansichten = {}
        self._mieter_ansichten.update(baue_mieter_ansichten(kontoumsaetze))

    def _mieter_ansicht(self, obj) -> dict:
        if not hasattr(self, '_mieter_ansichten') or obj.pk not in self._mieter_ansichten:
            self.lade_mieter_ansichten([obj])
        return self._mieter_ansichten[obj.pk]

    def get_erkannt_personenkonto_detail(self, obj):
        return self._mieter_ansicht(obj)['detail']

    def get_mieter_alternativen(self, obj):
        return self._mieter_ansicht(obj)['alternativen']

    def get_mieter_tilgungsvorschau(self, obj):
        return self._mieter_ansicht(obj)['tilgungsvorschau']

    def get_verbucht_personenkonto_detail(self, obj):
        """Gibt Personenkonto-Info aus der erzeugten Buchung zurück (nach Debitor-Verbuchen)."""
        try:
            if not obj.buchung_id:
                return None
            pko = obj.buchung.personenkonto
            if not pko:
                return None
            person = pko.eigentuemer
            name = person.firmenname or f"{person.vorname or ''} {person.nachname or ''}".strip()
            ev = pko.vertragsanker   # EV bzw. Mietvertrag (beide haben eine Einheit)
            return {
                'id': str(pko.pk),
                'nummer': pko.kontonummer,
                'name': name,
                'einheit_nr': ev.einheit.einheit_nr if ev and ev.einheit_id else '',
            }
        except Exception:
            return None

    class Meta:
        model  = Kontoumsatz
        list_serializer_class = BankBuchungListSerializer
        fields = [
            'id', 'objekt', 'bankkonto', 'sha256_hash',
            'betrag', 'buchungsdatum', 'wertstellungsdatum',
            'auftraggeber_name', 'auftraggeber_iban', 'empfaenger_iban',
            'verwendungszweck', 'end_to_end_id',
            'status',
            'erkannt_gegenkonto', 'erkannt_gegenkonto_detail',
            'erkannt_eigentumsverhaeltnis', 'erkannt_eigentumsverh_detail',
            'erkannt_kreditor', 'erkannt_kreditor_detail',
            'erkannt_personenkonto', 'erkannt_personenkonto_detail',
            'mieter_alternativen', 'mieter_tilgungsvorschau',
            'erkennungs_quelle', 'erkennungs_konfidenz', 'erkennungs_begruendung',
            'match_regel',
            'buchung', 'verbucht_am', 'verbucht_von', 'verbucht_von_username',
            'verbucht_personenkonto_detail',
            'notiz', 'importiert_am', 'import_datei',
            'erkennungs_log',
        ]
        read_only_fields = [
            'id', 'sha256_hash', 'importiert_am',
            'buchung', 'verbucht_am', 'verbucht_von',
            'erkennungs_quelle', 'erkennungs_konfidenz', 'erkennungs_begruendung',
            'erkannt_gegenkonto_detail', 'erkannt_kreditor_detail',
            'erkannt_eigentumsverh_detail', 'verbucht_von_username',
            'verbucht_personenkonto_detail',
            'erkannt_personenkonto', 'erkannt_personenkonto_detail',
            'mieter_alternativen', 'mieter_tilgungsvorschau',
            'erkennungs_log',
        ]


class BankMatchRegelSerializer(serializers.ModelSerializer):
    gegenkonto_detail    = _KontoInlineSerializer(source='gegenkonto', read_only=True)
    bankkonto_iban       = serializers.CharField(source='bankkonto.iban', read_only=True)
    erstellt_von_username = serializers.CharField(source='erstellt_von.username', read_only=True)

    class Meta:
        model  = BankMatchRegel
        fields = [
            'id', 'bankkonto', 'bankkonto_iban',
            'kontrahent_iban', 'verwendungszweck_hash',
            'gegenkonto', 'gegenkonto_detail',
            'kreditor', 'eigentumsverhaeltnis',
            'status', 'erstellt_aus', 'trefferzahl',
            'letzte_anwendung', 'erstellt_am',
            'erstellt_von', 'erstellt_von_username',
        ]
        read_only_fields = [
            'id', 'bankkonto', 'kontrahent_iban', 'verwendungszweck_hash',
            'gegenkonto', 'kreditor', 'eigentumsverhaeltnis',
            'erstellt_aus', 'trefferzahl', 'letzte_anwendung',
            'erstellt_am', 'erstellt_von',
            'bankkonto_iban', 'gegenkonto_detail', 'erstellt_von_username',
        ]


class MahnlaufSerializer(serializers.ModelSerializer):
    ausgefuehrt_von = serializers.HiddenField(default=serializers.CurrentUserDefault())

    class Meta:
        model = Mahnlauf
        fields = '__all__'
        read_only_fields = [
            'id', 'erstellt_am', 'anzahl_mahnungen',
            'gesamt_gebuehren', 'gesamt_zinsen', 'protokoll',
            'quelle', 'stichtag', 'vorschlag',
        ]


class MahnungSerializer(serializers.ModelSerializer):
    eigentuemer_name = serializers.CharField(
        source='personenkonto.eigentuemer.name', read_only=True
    )

    class Meta:
        model = Mahnung
        fields = '__all__'
        read_only_fields = [
            'id', 'mahndatum', 'zins_aufschlag', 'storniert_am', 'storniert_von', 'storniert_grund',
        ]


class MahnsperreSerializer(serializers.ModelSerializer):
    gesetzt_von = serializers.HiddenField(default=serializers.CurrentUserDefault())

    class Meta:
        model = Mahnsperre
        fields = '__all__'
        read_only_fields = ['id', 'gesetzt_am']


class ForderungsfallSerializer(serializers.ModelSerializer):
    eroeffnet_von = serializers.HiddenField(default=serializers.CurrentUserDefault())
    gesamtforderung = serializers.DecimalField(
        max_digits=12, decimal_places=2, read_only=True
    )
    eigentuemer_name = serializers.CharField(
        source='personenkonto.eigentuemer.name', read_only=True
    )

    class Meta:
        model = Forderungsfall
        fields = '__all__'
        read_only_fields = ['id', 'eroeffnet_am']


class BasiszinssatzSerializer(serializers.ModelSerializer):
    class Meta:
        model = Basiszinssatz
        fields = '__all__'
        read_only_fields = ['id']


class RAPPositionSerializer(serializers.ModelSerializer):
    erstellt_von = serializers.HiddenField(default=serializers.CurrentUserDefault())

    class Meta:
        model = RAPPosition
        fields = '__all__'
        read_only_fields = ['id', 'erstellt_am']


class RAPAufloesungSerializer(serializers.ModelSerializer):
    class Meta:
        model = RAPAufloesung
        fields = '__all__'
        read_only_fields = ['id']


class BankImportSerializer(serializers.ModelSerializer):
    class Meta:
        model = BankImport
        fields = '__all__'
        read_only_fields = ['id', 'sha256_hash', 'importiert_am', 'ki_vorschlag']


class JahresabrechnungSerializer(serializers.ModelSerializer):
    erstellt_von = serializers.HiddenField(default=serializers.CurrentUserDefault())
    objekt_bezeichnung = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    wirtschaftsjahr_jahr = serializers.IntegerField(source='wirtschaftsjahr.jahr', read_only=True)
    current_step = serializers.IntegerField(source='prozess.current_step', read_only=True)
    freigegeben_von_name = serializers.CharField(
        source='freigegeben_von.username', read_only=True, default=None)

    class Meta:
        model = Jahresabrechnung
        fields = '__all__'
        read_only_fields = [
            'id', 'erstellungsdatum', 'status', 'prozess',
            'freigegeben_am', 'freigegeben_von', 'sollstellungslauf',
        ]


class EinzelAbrechnungSerializer(serializers.ModelSerializer):
    einheit_nr = serializers.CharField(source='einheit.einheit_nr', read_only=True)
    eigentuemer_name = serializers.SerializerMethodField()

    class Meta:
        model = EinzelAbrechnung
        fields = '__all__'
        read_only_fields = ['id']

    def get_eigentuemer_name(self, obj):
        return str(obj.eigentuemer)


class LastschriftLaufSerializer(serializers.ModelSerializer):
    objekt_bezeichnung  = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    hausgeld_lauf_info  = serializers.SerializerMethodField()
    erstellt_von_name   = serializers.SerializerMethodField()

    class Meta:
        model = LastschriftLauf
        fields = '__all__'
        read_only_fields = ['id', 'erstellt_am', 'anzahl_positionen', 'gesamt_summe',
                             'positionen', 'ohne_mandat', 'ausgeschlossen', 'quelle',
                             'buchungen_erstellt', 'buchungen_datum']

    def get_hausgeld_lauf_info(self, obj):
        lauf = obj.hausgeld_sollstellungslauf
        if not lauf:
            return None
        return {
            'id': str(lauf.id),
            'periode': str(lauf.periode),
            'status': lauf.status,
            'anzahl_sollstellungen': lauf.anzahl_sollstellungen,
        }

    def get_erstellt_von_name(self, obj):
        u = obj.erstellt_von
        return u.get_full_name() or u.username


# ---------------------------------------------------------------------------
# Hausgeld-Nebenbuch Serializers
# ---------------------------------------------------------------------------

class SollstellungSplitSerializer(serializers.ModelSerializer):
    ba_nr          = serializers.CharField(source='ba.nr', read_only=True)
    ba_bezeichnung = serializers.CharField(source='ba.bezeichnung', read_only=True)

    class Meta:
        model  = SollstellungSplit
        fields = ['id', 'ba', 'ba_nr', 'ba_bezeichnung', 'betrag', 'ist_betrag_split', 'bankkonto_ziel', 'erloeskonto']


class HausgeldSollstellungListSerializer(serializers.ModelSerializer):
    status              = serializers.CharField(read_only=True)
    ev_person_name      = serializers.SerializerMethodField()
    ev_einheit_nr       = serializers.SerializerMethodField()
    objekt_bezeichnung  = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    ba_nr               = serializers.CharField(source='ba.nr', read_only=True)
    personenkonto_id    = serializers.SerializerMethodField()
    personenkonto_nr    = serializers.SerializerMethodField()

    class Meta:
        model  = HausgeldSollstellung
        fields = [
            'id', 'objekt', 'objekt_bezeichnung',
            'eigentumsverhaeltnis', 'ev_person_name', 'ev_einheit_nr',
            'personenkonto_id', 'personenkonto_nr',
            'sollstellungs_typ', 'ba', 'ba_nr',
            'periode', 'faellig_am', 'opos_nr',
            'soll_betrag', 'ist_betrag', 'status', 'status_cached',
            'storniert_am', 'erstellt_am',
        ]

    def get_ev_person_name(self, obj):
        try:
            return obj.eigentumsverhaeltnis.person.name
        except Exception:
            return None

    def get_ev_einheit_nr(self, obj):
        try:
            return obj.eigentumsverhaeltnis.einheit.einheit_nr
        except Exception:
            return None

    def get_personenkonto_id(self, obj):
        try:
            return str(obj.eigentumsverhaeltnis.personenkonto.id)
        except Exception:
            return None

    def get_personenkonto_nr(self, obj):
        try:
            return obj.eigentumsverhaeltnis.personenkonto.kontonummer
        except Exception:
            return None


class HausgeldSollstellungSerializer(HausgeldSollstellungListSerializer):
    splits         = SollstellungSplitSerializer(many=True, read_only=True)
    erstellt_von_name = serializers.SerializerMethodField()

    class Meta(HausgeldSollstellungListSerializer.Meta):
        fields = HausgeldSollstellungListSerializer.Meta.fields + [
            'splits', 'sollstellungslauf', 'storniert_grund', 'manuell_grund',
            'erstellt_von', 'erstellt_von_name',
        ]

    def get_erstellt_von_name(self, obj):
        try:
            u = obj.erstellt_von
            return u.get_full_name() or u.username
        except Exception:
            return None


class _ManuelleSollstellungSplitInSerializer(serializers.Serializer):
    """Eine Eingabe-Position der manuellen Sollstellung."""
    ba_nr  = serializers.CharField(max_length=3)
    betrag = serializers.DecimalField(max_digits=12, decimal_places=2)


class ManuelleSollstellungCreateSerializer(serializers.Serializer):
    """Eingabe-Validierung für POST .../hg-sollstellungen/manuell-anlegen/.

    Beträge immer positiv angeben; das Vorzeichen setzt `richtung`
    ('forderung' = +Soll, 'guthaben' = −Soll).
    """
    ev_id      = serializers.UUIDField()
    periode    = serializers.DateField()
    faellig_am = serializers.DateField()
    richtung   = serializers.ChoiceField(choices=['forderung', 'guthaben'], default='forderung')
    grund      = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')
    splits     = _ManuelleSollstellungSplitInSerializer(many=True)

    def validate_splits(self, value):
        if not value:
            raise serializers.ValidationError("Mindestens eine Position ist erforderlich.")
        nrs = [s['ba_nr'] for s in value]
        if len(nrs) != len(set(nrs)):
            raise serializers.ValidationError("Jede Buchungsart darf nur einmal vorkommen.")
        return value


class HausgeldSollstellungslaufSerializer(serializers.ModelSerializer):
    objekt_bezeichnung      = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    erstellt_von_name       = serializers.SerializerMethodField()
    freigabe_user_name      = serializers.SerializerMethodField()
    wirtschaftsjahr_jahr    = serializers.SerializerMethodField()

    class Meta:
        model  = HausgeldSollstellungslauf
        fields = [
            'id', 'objekt', 'objekt_bezeichnung', 'typ', 'periode', 'status',
            'wirtschaftsjahr', 'wirtschaftsjahr_jahr',
            'anzahl_sollstellungen', 'summe', 'fehler_details',
            'erstellt_am', 'erstellt_von', 'erstellt_von_name',
            'freigabe_user', 'freigabe_user_name', 'freigegeben_am',
            'commited_am', 'storniert_am', 'storniert_grund',
        ]
        read_only_fields = ['id', 'erstellt_am', 'commited_am', 'freigegeben_am']

    def get_wirtschaftsjahr_jahr(self, obj):
        if obj.wirtschaftsjahr_id:
            return obj.wirtschaftsjahr.jahr
        return None

    def get_erstellt_von_name(self, obj):
        try:
            u = obj.erstellt_von
            return u.get_full_name() or u.username
        except Exception:
            return None

    def get_freigabe_user_name(self, obj):
        try:
            u = obj.freigabe_user
            return u.get_full_name() or u.username if u else None
        except Exception:
            return None


class AutoLaufProtokollSerializer(serializers.ModelSerializer):
    objekt_bezeichnung = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    objekt_nummer      = serializers.CharField(source='objekt.objektnummer', read_only=True)

    class Meta:
        model  = AutoLaufProtokoll
        fields = [
            'id', 'objekt', 'objekt_bezeichnung', 'objekt_nummer',
            'ausgefuehrt_am', 'periode', 'status',
            'sollstellungslauf', 'lastschriftlauf',
            'anzahl_evs_geplant', 'anzahl_evs_erfolgreich', 'anzahl_evs_uebersprungen',
            'summe_sollstellungen', 'summe_lastschrift',
            'datei_pfad', 'warnungen', 'fehler',
        ]
        read_only_fields = [
            'id', 'ausgefuehrt_am', 'periode', 'status',
            'sollstellungslauf', 'lastschriftlauf',
            'anzahl_evs_geplant', 'anzahl_evs_erfolgreich', 'anzahl_evs_uebersprungen',
            'summe_sollstellungen', 'summe_lastschrift',
            'datei_pfad', 'warnungen', 'fehler',
        ]


class SepaZahlungslaufSerializer(serializers.ModelSerializer):
    erstellt_von_name = serializers.SerializerMethodField()

    def get_erstellt_von_name(self, obj):
        if obj.erstellt_von:
            return obj.erstellt_von.get_full_name() or obj.erstellt_von.username
        return ''

    class Meta:
        model = SepaZahlungslauf
        fields = [
            'id', 'faelligkeitsdatum', 'anzahl_rechnungen', 'summe',
            'dateiname', 'positionen', 'buchungs_fehler', 'uebersprungen',
            'erstellt_am', 'erstellt_von', 'erstellt_von_name',
        ]
        read_only_fields = [
            'id', 'faelligkeitsdatum', 'anzahl_rechnungen', 'summe',
            'dateiname', 'positionen', 'buchungs_fehler', 'uebersprungen',
            'erstellt_am', 'erstellt_von', 'erstellt_von_name',
        ]


class MahnEinstellungSerializer(serializers.ModelSerializer):
    """Objektspezifische Mahn-Konfiguration (Objekt kommt aus der URL, nicht aus dem Body)."""
    mahngebuehr = serializers.DecimalField(max_digits=8, decimal_places=2, min_value=Decimal('0'))
    anzahl_mahnstufen = serializers.IntegerField(min_value=1, max_value=2, default=2)
    zinsen_erheben = serializers.BooleanField(default=False)

    class Meta:
        model = MahnEinstellung
        fields = ['mahngebuehr', 'anzahl_mahnstufen', 'zinsen_erheben']


# ---------------------------------------------------------------------------
# Miet-Sollstellung (ZH/SEV, Stufe 3d) — read-only
# ---------------------------------------------------------------------------

def _benutzer_name(user):
    if user is None:
        return None
    return user.get_full_name() or user.get_username()


class MietSollstellungPositionSerializer(serializers.ModelSerializer):
    ba_nr = serializers.CharField(source='ba.nr', read_only=True)
    ba_kuerzel = serializers.CharField(source='ba.kuerzel', read_only=True)
    erloeskonto_nr = serializers.CharField(source='erloeskonto.kontonummer', read_only=True)

    class Meta:
        model = MietSollstellungPosition
        fields = [
            'id', 'ba_nr', 'ba_kuerzel', 'erloeskonto_nr',
            'netto', 'ust_satz', 'ust_betrag', 'brutto', 'ist_betrag_split',
        ]
        read_only_fields = fields


class MietSollstellungSerializer(serializers.ModelSerializer):
    objekt_id = serializers.UUIDField(read_only=True)
    mietvertrag_id = serializers.UUIDField(read_only=True)
    personenkonto_id = serializers.UUIDField(read_only=True)
    lauf_id = serializers.UUIDField(read_only=True)
    mahnung_id = serializers.UUIDField(read_only=True)
    bezug_zahlung_id = serializers.UUIDField(read_only=True)
    gebuehr_kontoumsatz_id = serializers.UUIDField(read_only=True)
    vertragsnummer = serializers.CharField(source='mietvertrag.vertragsnummer', read_only=True)
    mieter_name = serializers.CharField(source='mietvertrag.mieter.name', read_only=True)
    einheit_nr = serializers.CharField(source='mietvertrag.einheit.einheit_nr', read_only=True)
    einheit_bezeichnung = serializers.CharField(source='mietvertrag.einheit.lage', read_only=True)
    status = serializers.CharField(read_only=True)
    storniert_von_name = serializers.SerializerMethodField()
    positionen = MietSollstellungPositionSerializer(many=True, read_only=True)

    class Meta:
        model = MietSollstellung
        fields = [
            'id', 'opos_nr', 'objekt_id', 'mietvertrag_id', 'vertragsnummer', 'mieter_name',
            'einheit_nr', 'einheit_bezeichnung', 'personenkonto_id',
            'typ', 'periode', 'leistung_von', 'leistung_bis', 'tage_anteil', 'tage_monat', 'faellig_am',
            'umsatzsteuer_option', 'ust_satz', 'objekt_ust_pflichtig', 'versteuerung_objekt',
            'buchungsmethode', 'kaltmiete_monat', 'nk_monat',
            'summe_netto', 'summe_ust', 'summe_brutto', 'ist_betrag',
            'status', 'storniert_am', 'storniert_von_name', 'storniert_grund',
            'lauf_id', 'erstellt_am', 'positionen',
            'mahnung_id', 'bezug_zahlung_id', 'gebuehr_kontoumsatz_id', 'grund_code', 'beleg_hinweis',
            'vortrag_referenz', 'vortrag_ust_behandlung', 'vortrag_ust_bestaetigt_am',
        ]
        read_only_fields = fields

    def get_storniert_von_name(self, obj):
        return _benutzer_name(obj.storniert_von)


class MietSaldovortragEingabeSerializer(serializers.Serializer):
    """Eingabe von Vorschau und Anlage eines Mieter-Saldovortrags (Stufe 4f-4a). Beträge nie negativ."""
    mietvertrag = serializers.UUIDField()
    stichtag = serializers.DateField()
    betrag_miete = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal('0'), required=False, default=Decimal('0'))
    betrag_nk = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal('0'), required=False, default=Decimal('0'))
    referenz = serializers.CharField(max_length=60, required=False, allow_blank=True, default='')
    text = serializers.CharField(max_length=200, required=False, allow_blank=True, default='')
    # Steuerpflichtige Vertraege (Stufe 4f-5a): betrag_miete/betrag_nk sind dann BRUTTO. Alles optional; ob die Angaben
    # zulaessig bzw. Pflicht sind, entscheidet der Service.
    # Hinweise fuer die UI: Bei einem STEUERFREIEN Vertrag fuehrt jede USt-Angabe (auch ust_satz=0) zu 400; ein leerer
    # String in einem Decimal-Feld ist ein DRF-Feldfehler (nicht "nicht angegeben" - dann das Feld weglassen oder null
    # senden). Bei steuerpflichtigem Vertrag ist die Bestaetigung Pflicht: bestaetigung_ust=true UND
    # bestaetigung_behandlung = die in der Vorschau gelieferte bestaetigung_behandlung_erwartet.
    ust_satz = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True, default=None)
    ust_miete = serializers.DecimalField(
        max_digits=12, decimal_places=2, required=False, allow_null=True, default=None)
    ust_nk = serializers.DecimalField(
        max_digits=12, decimal_places=2, required=False, allow_null=True, default=None)
    bestaetigung_ust = serializers.BooleanField(required=False, default=False)
    bestaetigung_behandlung = serializers.ChoiceField(
        choices=['bei_zahlung', 'bereits_versteuert'], required=False, allow_null=True, default=None)


class MietSollstellungslaufSerializer(serializers.ModelSerializer):
    objekt_id = serializers.UUIDField(read_only=True)
    objekt_bezeichnung = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    erstellt_von_name = serializers.SerializerMethodField()
    storniert_von_name = serializers.SerializerMethodField()

    class Meta:
        model = MietSollstellungslauf
        fields = [
            'id', 'objekt_id', 'objekt_bezeichnung', 'periode', 'status',
            'anzahl', 'summe_brutto', 'fehler_details',
            'erstellt_am', 'erstellt_von_name',
            'storniert_am', 'storniert_von_name', 'storniert_grund',
        ]
        read_only_fields = fields

    def get_erstellt_von_name(self, obj):
        return _benutzer_name(obj.erstellt_von)

    def get_storniert_von_name(self, obj):
        return _benutzer_name(obj.storniert_von)


# ---------------------------------------------------------------------------
# Miet-Zahlung (ZH/SEV, Stufe 4a-3) — read-only
# ---------------------------------------------------------------------------

class MietZahlungZuordnungSerializer(serializers.ModelSerializer):
    sollstellung_id = serializers.UUIDField(read_only=True)
    opos_nr = serializers.CharField(source='sollstellung.opos_nr', read_only=True)
    periode = serializers.DateField(source='sollstellung.periode', read_only=True)
    ba_nr = serializers.CharField(source='position.ba.nr', read_only=True)
    ba_kuerzel = serializers.CharField(source='position.ba.kuerzel', read_only=True)

    class Meta:
        model = MietZahlungZuordnung
        fields = [
            'id', 'sollstellung_id', 'opos_nr', 'periode', 'ba_nr', 'ba_kuerzel',
            'betrag', 'netto_teil', 'ust_teil', 'tilgungsstufe', 'verrechnet_am', 'storniert_am',
        ]
        read_only_fields = fields


class MietLastschriftLaufSerializer(serializers.ModelSerializer):
    """Mieter-Lastschriftlauf (quelle='miete'); ``faelligkeitsdatum`` = Einzugsdatum, Positionen = nur verbuchte."""
    objekt_id = serializers.UUIDField(read_only=True)
    objekt_bezeichnung = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    erstellt_von_name = serializers.SerializerMethodField()

    class Meta:
        model = LastschriftLauf
        fields = [
            'id', 'objekt_id', 'objekt_bezeichnung', 'quelle', 'bezeichnung', 'faelligkeitsdatum', 'status',
            'anzahl_positionen', 'gesamt_summe', 'positionen', 'ohne_mandat', 'ausgeschlossen',
            'buchungen_erstellt', 'buchungen_datum', 'erstellt_am', 'erstellt_von_name',
        ]
        read_only_fields = fields

    def get_erstellt_von_name(self, obj):
        return _benutzer_name(obj.erstellt_von)


class MietZahlungSerializer(serializers.ModelSerializer):
    objekt_id = serializers.UUIDField(read_only=True)
    personenkonto_id = serializers.UUIDField(read_only=True)
    mietvertrag_id = serializers.UUIDField(read_only=True)
    vertragsnummer = serializers.CharField(source='mietvertrag.vertragsnummer', read_only=True)
    mieter_name = serializers.CharField(source='mietvertrag.mieter.name', read_only=True)
    belegnr = serializers.CharField(source='buchung.belegnr', read_only=True)
    guthaben = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    kontoumsatz_id = serializers.UUIDField(read_only=True)
    lastschrift_lauf_id = serializers.UUIDField(read_only=True)
    storniert_grund = serializers.CharField(read_only=True)
    storniert_von_name = serializers.SerializerMethodField()
    zuordnungen = MietZahlungZuordnungSerializer(many=True, read_only=True)

    class Meta:
        model = MietZahlung
        fields = [
            'id', 'objekt_id', 'personenkonto_id', 'mietvertrag_id', 'vertragsnummer', 'mieter_name',
            'belegnr', 'zahlungsdatum', 'betrag', 'betrag_zugeordnet', 'betrag_ausgezahlt', 'guthaben', 'quelle', 'status',
            'kontoumsatz_id', 'idempotenz_schluessel', 'lastschrift_lauf_id',
            'storniert_am', 'storniert_grund', 'storniert_von_name', 'erstellt_am', 'zuordnungen',
        ]
        read_only_fields = fields

    def get_storniert_von_name(self, obj):
        return _benutzer_name(obj.storniert_von)

    @staticmethod
    def mit_relationen(qs):
        """Queryset mit allen fuer die Ausgabe noetigen Relationen (vermeidet N+1)."""
        from django.db.models import Prefetch
        return qs.select_related(
            'buchung', 'mietvertrag__mieter', 'storniert_von',
        ).prefetch_related(Prefetch(
            'zuordnungen',
            queryset=MietZahlungZuordnung.objects.select_related(
                'sollstellung', 'position__ba',
            ).order_by('erstellt_am', 'id'),
        ))


class _HinweisListSerializer(serializers.ListSerializer):
    """Lädt die Kandidaten-Zahlungen aller Hinweise der Liste mit EINER Abfrage (kein N+1)."""

    def to_representation(self, data):
        iterable = list(data.all() if hasattr(data, 'all') else data)
        self.child.lade_kandidaten(iterable)
        return [self.child.to_representation(h) for h in iterable]


class MietRuecklastschriftHinweisSerializer(serializers.ModelSerializer):
    """Hinweis auf eine Mieter-Rücklastschrift (nur lesen).

    Datenschutz: ``rohdaten`` (Klarnamen/IBAN der Datei) wird nie ausgegeben, die Konto-IBAN nur maskiert.
    Kandidaten enthalten nur Belegnummer, Vertragsnummer, Betrag, Status und Einzugsdatum.
    """
    import_log_id = serializers.UUIDField(read_only=True)
    objekt = serializers.SerializerMethodField()
    konto_iban_maskiert = serializers.SerializerMethodField()
    r_code_text = serializers.SerializerMethodField()
    ergebnis_anzeige = serializers.CharField(source='get_ergebnis_display', read_only=True)
    status_anzeige = serializers.CharField(source='get_status_display', read_only=True)
    miet_zahlung = serializers.SerializerMethodField()
    sollstellung = serializers.SerializerMethodField()
    kandidaten = serializers.SerializerMethodField()
    verworfen_von_name = serializers.SerializerMethodField()
    uebernommen_von_name = serializers.SerializerMethodField()
    ruecklastschrift_buchung = serializers.SerializerMethodField()
    gebuehr_sollstellung = serializers.SerializerMethodField()

    class Meta:
        model = MietRuecklastschriftHinweis
        list_serializer_class = _HinweisListSerializer
        fields = [
            'id', 'import_log_id', 'objekt', 'konto_iban_maskiert', 'e2e',
            'r_code', 'r_code_text', 'r_zusatzinfo',
            'betrag_original', 'betrag_buchung', 'gebuehr', 'waehrung', 'buchungsdatum', 'valutadatum',
            'ergebnis', 'ergebnis_anzeige', 'begruendung', 'status', 'status_anzeige',
            'miet_zahlung', 'sollstellung', 'kandidaten',
            'verworfen_am', 'verworfen_von_name', 'verworfen_grund',
            'uebernommen_am', 'uebernommen_von_name', 'ruecklastschrift_buchung', 'gebuehr_sollstellung',
            'erstellt_am',
        ]
        read_only_fields = fields

    @staticmethod
    def mit_relationen(qs):
        """Queryset mit allen für die Ausgabe nötigen Relationen (vermeidet N+1)."""
        return qs.select_related(
            'objekt', 'sollstellung', 'verworfen_von', 'miet_zahlung__buchung', 'miet_zahlung__mietvertrag__mieter',
            'uebernommen_von', 'ruecklastschrift_buchung', 'gebuehr_sollstellung',
        )

    # -- Kandidaten -------------------------------------------------------------------------------
    def lade_kandidaten(self, hinweise):
        """Merkt sich die Zahlungen aller Kandidaten der übergebenen Hinweise (eine Abfrage)."""
        import uuid
        ids = set()
        for h in hinweise:
            for k in h.kandidaten or []:
                try:
                    ids.add(uuid.UUID(str(k.get('zahlung_id'))))
                except (ValueError, AttributeError, TypeError):
                    continue
        zahlungen = MietZahlung.objects.filter(pk__in=ids).select_related('buchung', 'mietvertrag') if ids else []
        self._kandidaten_zahlungen = {str(z.pk): z for z in zahlungen}

    def get_kandidaten(self, obj):
        if not hasattr(self, '_kandidaten_zahlungen'):     # Einzelobjekt (Detail)
            self.lade_kandidaten([obj])
        ergebnis = []
        for k in obj.kandidaten or []:
            z = self._kandidaten_zahlungen.get(str(k.get('zahlung_id')))
            ergebnis.append({
                'zahlung_id': k.get('zahlung_id'),
                'belegnr': z.buchung.belegnr if z else None,
                'vertragsnummer': z.mietvertrag.vertragsnummer if z else None,
                'betrag': k.get('betrag'),
                'status': k.get('status'),
                'einzugsdatum': k.get('einzugsdatum'),
                'in_frage': bool(k.get('in_frage')),
            })
        return ergebnis

    # -- Felder -------------------------------------------------------------------------------------
    def get_objekt(self, obj):
        return {'id': str(obj.objekt_id), 'bezeichnung': obj.objekt.bezeichnung} if obj.objekt_id else None

    def get_konto_iban_maskiert(self, obj):
        from .services.miet_erkennungs_service import maskiere_iban
        return maskiere_iban(obj.konto_iban)

    def get_r_code_text(self, obj):
        from .services.camt054_r_code_text import r_code_text
        return r_code_text(obj.r_code)

    def get_miet_zahlung(self, obj):
        z = obj.miet_zahlung
        if z is None:
            return None
        return {
            'id': str(z.pk), 'belegnr': z.buchung.belegnr, 'mieter_name': z.mietvertrag.mieter.name,
            'vertragsnummer': z.mietvertrag.vertragsnummer, 'betrag': str(z.betrag), 'status': z.status,
        }

    def get_sollstellung(self, obj):
        s = obj.sollstellung
        return {'id': str(s.pk), 'opos_nr': s.opos_nr} if s is not None else None

    def get_verworfen_von_name(self, obj):
        return _benutzer_name(obj.verworfen_von)

    def get_uebernommen_von_name(self, obj):
        return _benutzer_name(obj.uebernommen_von)

    def get_ruecklastschrift_buchung(self, obj):
        b = obj.ruecklastschrift_buchung
        if b is None:
            return None
        return {'id': str(b.pk), 'belegnr': b.belegnr, 'buchungsdatum': b.buchungsdatum.isoformat(), 'betrag': str(b.betrag)}

    def get_gebuehr_sollstellung(self, obj):
        s = obj.gebuehr_sollstellung
        if s is None:
            return None
        return {'id': str(s.pk), 'opos_nr': s.opos_nr, 'betrag': str(s.summe_brutto)}


# ---------------------------------------------------------------------------
# USt-Voranmeldung ZH/SEV (Stufe 5a-2) — verbuchte Voranmeldungen, read-only
# ---------------------------------------------------------------------------

class UStVoranmeldungSerializer(serializers.ModelSerializer):
    objekt_id = serializers.UUIDField(read_only=True)
    objekt_bezeichnung = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    ersetzt_id = serializers.UUIDField(read_only=True)
    erstellt_von_name = serializers.SerializerMethodField()
    storniert_von_name = serializers.SerializerMethodField()
    offener_betrag = serializers.SerializerMethodField()

    class Meta:
        model = UStVoranmeldung
        fields = [
            'id', 'objekt_id', 'objekt_bezeichnung', 'zeitraum_von', 'zeitraum_bis', 'zeitraum_art', 'versteuerung',
            'status', 'berichtigung', 'ersetzt_id', 'kennzahlen', 'ust_betrag', 'vorsteuer_betrag', 'zahllast',
            'offener_betrag', 'vorschau_hash', 'erstellt_von_name', 'erstellt_am',
            'storniert_von_name', 'storniert_am', 'storno_grund',
        ]
        read_only_fields = fields

    def get_erstellt_von_name(self, obj):
        return _benutzer_name(obj.erstellt_von)

    def get_storniert_von_name(self, obj):
        return _benutzer_name(obj.storniert_von)

    def get_offener_betrag(self, obj):
        from .services.ust_voranmeldung_verbuchen_service import offener_betrag
        return str(offener_betrag(obj))


class UStFinanzamtZahlungSerializer(serializers.ModelSerializer):
    """Finanzamt-Zahlung (Stufe 5a-2b), nur lesend. ``betrag``: positiv = Zahlung, negativ = Erstattung."""
    objekt_id = serializers.UUIDField(read_only=True)
    kontoumsatz_id = serializers.UUIDField(read_only=True)
    buchung_id = serializers.UUIDField(read_only=True)
    storno_buchung_id = serializers.UUIDField(read_only=True)
    art = serializers.SerializerMethodField()
    erstellt_von_name = serializers.SerializerMethodField()
    storniert_von_name = serializers.SerializerMethodField()

    class Meta:
        model = UStFinanzamtZahlung
        fields = [
            'id', 'objekt_id', 'zeitraum_von', 'zeitraum_bis', 'kontoumsatz_id', 'buchung_id', 'betrag', 'art',
            'datum', 'status', 'storno_buchung_id', 'storniert_von_name', 'storniert_am', 'storno_grund',
            'erstellt_von_name', 'erstellt_am',
        ]
        read_only_fields = fields

    def get_art(self, obj):
        return 'zahlung' if obj.betrag > 0 else 'erstattung'

    def get_erstellt_von_name(self, obj):
        return _benutzer_name(obj.erstellt_von)

    def get_storniert_von_name(self, obj):
        return _benutzer_name(obj.storniert_von)


class VorsteuerSchluesselSerializer(serializers.ModelSerializer):
    """Vorsteuer-Schluessel (Stufe 5c-1), nur lesend: Anlage/Storno laufen ausschliesslich ueber den Service."""
    objekt_id = serializers.UUIDField(read_only=True)
    objekt_bezeichnung = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    ersetzt_id = serializers.UUIDField(read_only=True)
    erstellt_von_name = serializers.SerializerMethodField()
    storniert_von_name = serializers.SerializerMethodField()

    class Meta:
        model = VorsteuerSchluessel
        fields = [
            'id', 'objekt_id', 'objekt_bezeichnung', 'jahr', 'art', 'herkunft', 'methode', 'quote',
            'flaeche_steuerpflichtig_tage', 'flaeche_gesamt_tage', 'grundlage', 'begruendung', 'status',
            'ersetzt_id', 'storno_grund', 'festgestellt_am', 'erstellt_von_name', 'erstellt_am',
            'storniert_von_name', 'storniert_am',
        ]
        read_only_fields = fields

    def get_erstellt_von_name(self, obj):
        return _benutzer_name(obj.erstellt_von)

    def get_storniert_von_name(self, obj):
        return _benutzer_name(obj.storniert_von)


class VorsteuerAusgleichListSerializer(serializers.ModelSerializer):
    """Vorsteuer-Jahresausgleich (Stufe 5c-4c), kompakt fuer die Liste, nur lesend: Verbuchen/Storno laufen ausschliesslich ueber den Service.

    ``anzahl_positionen`` kommt aus der Annotation des ViewSets.
    """
    objekt_id = serializers.UUIDField(read_only=True)
    objekt_bezeichnung = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    schluessel_id = serializers.UUIDField(source='schluessel_endgueltig_id', read_only=True)
    ersetzt_id = serializers.UUIDField(read_only=True)
    anzahl_positionen = serializers.IntegerField(read_only=True)
    erstellt_von_name = serializers.SerializerMethodField()
    storniert_von_name = serializers.SerializerMethodField()

    class Meta:
        model = VorsteuerAusgleich
        fields = [
            'id', 'objekt_id', 'objekt_bezeichnung', 'jahr', 'status', 'schluessel_id', 'quote_endgueltig',
            'summe_vst_gebucht', 'summe_vst_soll', 'summe_differenz', 'anzahl_rechnungen', 'anzahl_positionen',
            'belegnr', 'ersetzt_id', 'erstellt_von_name', 'erstellt_am', 'storniert_von_name', 'storniert_am', 'storno_grund',
        ]
        read_only_fields = fields

    def get_erstellt_von_name(self, obj):
        return _benutzer_name(obj.erstellt_von)

    def get_storniert_von_name(self, obj):
        return _benutzer_name(obj.storniert_von)


class VorsteuerAusgleichPositionSerializer(serializers.ModelSerializer):
    """Nebenbuch-Zeile eines Jahresausgleichs, nur lesend (alle Betraege mit Vorzeichen der Bewegung)."""
    rechnung_id = serializers.UUIDField(read_only=True)
    rechnungsnummer = serializers.CharField(source='rechnung.rechnungsnummer', read_only=True)
    split_id = serializers.IntegerField(read_only=True)
    kontonummer = serializers.CharField(source='aufwandskonto.kontonummer', read_only=True)
    kontoname = serializers.CharField(source='aufwandskonto.kontoname', read_only=True)

    class Meta:
        model = VorsteuerAusgleichPosition
        fields = [
            'id', 'rechnung_id', 'rechnungsnummer', 'split_id', 'position_index', 'bewegung', 'quote_jahr',
            'kontonummer', 'kontoname', 'ust_satz', 'basis_ust', 'quote_snapshot', 'quote_endgueltig',
            'vst_gebucht', 'vst_soll', 'differenz',
        ]
        read_only_fields = fields


class VorsteuerAusgleichBuchungSerializer(serializers.ModelSerializer):
    """Buchung (Berichtigungsbein bzw. Gegenbuchung) eines Jahresausgleichs, nur lesend und kompakt."""
    soll_konto = serializers.CharField(source='soll_konto.kontonummer', read_only=True)
    soll_konto_name = serializers.CharField(source='soll_konto.kontoname', read_only=True)
    haben_konto = serializers.CharField(source='haben_konto.kontonummer', read_only=True)
    haben_konto_name = serializers.CharField(source='haben_konto.kontoname', read_only=True)
    storno_von_id = serializers.UUIDField(read_only=True)
    ist_storno = serializers.SerializerMethodField()

    class Meta:
        model = Buchung
        fields = [
            'id', 'belegnr', 'buchungsdatum', 'betrag', 'soll_konto', 'soll_konto_name', 'haben_konto', 'haben_konto_name',
            'buchungstext', 'status', 'steuer_kz', 'ust_satz', 'storno_von_id', 'ist_storno',
        ]
        read_only_fields = fields

    def get_ist_storno(self, obj):
        return obj.storno_von_id is not None


class VorsteuerAusgleichDetailSerializer(VorsteuerAusgleichListSerializer):
    """Detail eines Jahresausgleichs: Liste + Nebenbuch (``positionen``), Berichtigungsbuchungen (``buchungen``) und Vorschau-Snapshot (``ergebnis``)."""
    positionen = serializers.SerializerMethodField()
    buchungen = serializers.SerializerMethodField()

    class Meta(VorsteuerAusgleichListSerializer.Meta):
        fields = VorsteuerAusgleichListSerializer.Meta.fields + ['vorschau_hash', 'ergebnis', 'positionen', 'buchungen']
        read_only_fields = fields

    def get_positionen(self, obj):
        qs = obj.positionen.select_related('rechnung', 'aufwandskonto').order_by('rechnung__rechnungsnummer', 'rechnung_id', 'position_index', 'bewegung')
        return VorsteuerAusgleichPositionSerializer(qs, many=True).data

    def get_buchungen(self, obj):
        qs = Buchung.objects.filter(vorsteuer_ausgleich=obj).select_related('soll_konto', 'haben_konto').order_by('erstellt_am', 'id')
        return VorsteuerAusgleichBuchungSerializer(qs, many=True).data
