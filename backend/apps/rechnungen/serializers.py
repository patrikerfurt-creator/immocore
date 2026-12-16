from rest_framework import serializers
from .models import Kreditor, Rechnung, Freigabe, Verarbeitungslog, RechnungsMatchRegel, RechnungsErkennungsLog, RechnungSplitPosition


class RechnungSplitPositionSerializer(serializers.ModelSerializer):
    aufwandskonto_label = serializers.SerializerMethodField()

    class Meta:
        model  = RechnungSplitPosition
        fields = ['id', 'aufwandskonto', 'aufwandskonto_label', 'betrag', 'position', 'ust_satz', 'ust_betrag',
                  'vorsteuer_abziehbar']
        read_only_fields = ['vorsteuer_abziehbar']   # Snapshot der Freigabe, nie vom Client

    def get_aufwandskonto_label(self, obj):
        k = obj.aufwandskonto
        return f"{k.kontonummer} — {k.kontoname}" if k else None


class KreditorSerializer(serializers.ModelSerializer):
    rechnungen_anzahl = serializers.SerializerMethodField()
    gewerke_bezeichnungen = serializers.SerializerMethodField()
    standard_register_bezeichnung = serializers.SerializerMethodField()

    class Meta:
        model = Kreditor
        fields = '__all__'
        read_only_fields = ['id', 'erstellt_am']

    def get_rechnungen_anzahl(self, obj):
        return obj.rechnungen.count()

    def get_gewerke_bezeichnungen(self, obj):
        return [g.bezeichnung for g in obj.gewerke.all()]

    def get_standard_register_bezeichnung(self, obj):
        r = obj.standard_register
        return f'{r.code} {r.bezeichnung}' if r else None


class FreigabeSerializer(serializers.ModelSerializer):
    bearbeiter = serializers.HiddenField(default=serializers.CurrentUserDefault())
    bearbeiter_name = serializers.CharField(source='bearbeiter.get_full_name', read_only=True)

    class Meta:
        model = Freigabe
        fields = '__all__'
        read_only_fields = ['id', 'zeitstempel']


class VerarbeitungslogSerializer(serializers.ModelSerializer):
    class Meta:
        model = Verarbeitungslog
        fields = '__all__'
        read_only_fields = ['id', 'zeitpunkt']


class RechnungsMatchRegelSerializer(serializers.ModelSerializer):
    kreditor_name     = serializers.CharField(source='kreditor.name', read_only=True)
    objekt_bezeichnung = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    aufwandskonto_label = serializers.SerializerMethodField()
    erstellt_durch_name = serializers.CharField(source='erstellt_durch.get_full_name', read_only=True)

    class Meta:
        model = RechnungsMatchRegel
        fields = '__all__'
        read_only_fields = ['id', 'erstellt_am', 'aktualisiert_am']

    def get_aufwandskonto_label(self, obj):
        return f"{obj.aufwandskonto.kontonummer} — {obj.aufwandskonto.kontoname}"


class RechnungsErkennungsLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = RechnungsErkennungsLog
        fields = '__all__'
        read_only_fields = ['id', 'zeitpunkt']


class RechnungSerializer(serializers.ModelSerializer):
    kreditor_name          = serializers.CharField(source='kreditor.name', read_only=True)
    lieferant_person_name  = serializers.CharField(source='lieferant.name', read_only=True)
    objekt_bezeichnung     = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    freigaben              = FreigabeSerializer(many=True, read_only=True)
    duplikat_von_dateiname = serializers.CharField(source='duplikat_von.dateiname', read_only=True)
    zugewiesen_an_name     = serializers.CharField(source='zugewiesen_an.get_full_name', read_only=True)
    # Klartext statt technischem duplikat_typ — siehe pruefgrund_text()
    pruefgrund             = serializers.SerializerMethodField()
    aufwandskonto_id       = serializers.UUIDField(source='aufwandskonto.id', read_only=True)
    aufwandskonto_label    = serializers.SerializerMethodField()
    darf_direkt_freigeben  = serializers.SerializerMethodField()
    darf_freigeben         = serializers.SerializerMethodField()
    kostenverursacher_label = serializers.SerializerMethodField()
    op_nummer              = serializers.SerializerMethodField()
    splits                 = RechnungSplitPositionSerializer(many=True, read_only=True)

    class Meta:
        model = Rechnung
        fields = '__all__'
        # vorsteuer_quote/-schluessel: Snapshot der Freigabe (bei 'anteilig'), nie vom Client
        read_only_fields = ['id', 'erstellt_am', 'sha256_hash', 'vorsteuer_betrag', 'vorsteuer_quote', 'vorsteuer_schluessel']

    def validate(self, attrs):
        """Vorsteuer ZH/SEV (Stufe 5b-1a): Kennzeichen/USt prüfen, ``vorsteuer_betrag`` mitführen (Snapshot-Schutz).

        Nur aktiv, wenn Vorsteuer-Felder im Request stehen bzw. die Rechnung schon mit Vorsteuerabzug freigegeben ist;
        alle anderen Schreibzugriffe laufen unverändert.
        """
        attrs = super().validate(attrs)
        from datetime import date
        from django.core.exceptions import ValidationError as DjangoValidationError
        from .services import vorsteuer_service as vs

        inst = self.instance
        # Ein gespeicherter (z.B. aus der E-Rechnung uebernommener) USt-Betrag, der nach geaenderten Betraegen nicht mehr
        # zu netto + ust = brutto passt, wird verworfen — sonst scheitert das Speichern an der Datenbank-Bedingung.
        if inst is not None and ('betrag_netto' in attrs or 'betrag_brutto' in attrs) and 'ust_betrag' not in attrs:
            from types import SimpleNamespace
            neu = SimpleNamespace(
                ust_betrag=inst.ust_betrag, op_buchung_id=inst.op_buchung_id, vorsteuer_kz=inst.vorsteuer_kz,
                betrag_netto=attrs.get('betrag_netto', inst.betrag_netto),
                betrag_brutto=attrs.get('betrag_brutto', inst.betrag_brutto),
            )
            if vs.verwerfe_veralteten_ust_betrag(neu):
                attrs['ust_betrag'] = None
        fest = {f: attrs[f] for f in vs.FELDER_NACH_FREIGABE_FEST if f in attrs}
        betrifft_vorsteuer = any(f in attrs for f in ('vorsteuer_kz', 'ust_betrag', 'objekt', 'rechnungsdatum', 'ist_gutschrift'))
        if not betrifft_vorsteuer and not (inst is not None and vs.hat_vorsteuerabzug(inst.vorsteuer_kz) and fest):
            return attrs

        def wert(feld):
            return attrs[feld] if feld in attrs else getattr(inst, feld, None)

        try:
            if inst is not None:
                vs.pruefe_vorsteuer_nach_freigabe_unveraendert(inst, fest)
            if inst is not None and inst.op_buchung_id and vs.hat_vorsteuerabzug(inst.vorsteuer_kz):
                return attrs     # mit Vorsteuerabzug freigegeben: Snapshot bleibt (Aenderungen oben abgewiesen)
            (attrs['vorsteuer_betrag'], attrs['vorsteuer_quote'],
             attrs['vorsteuer_schluessel']) = vs.vorsteuer_felder_fuer_entwurf(
                wert('objekt'), wert('vorsteuer_kz'), wert('ust_betrag'), wert('betrag_netto'), wert('betrag_brutto'),
                wert('rechnungsdatum') or date.today(), bool(wert('ist_gutschrift')),
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages)
        return attrs

    def get_darf_freigeben(self, obj):
        """Limit-basierte Freigabeberechtigung des aktuellen Users (Spec 4.2)."""
        request = self.context.get('request')
        if not request:
            return False
        from .services.rechnung_freigabe_service import darf_freigeben
        return darf_freigeben(obj, request.user)

    def get_kostenverursacher_label(self, obj):
        e = obj.kostenverursacher
        return f"{e.einheit_nr} — {e.lage}" if e else None

    def get_aufwandskonto_label(self, obj):
        if obj.aufwandskonto:
            return f"{obj.aufwandskonto.kontonummer} — {obj.aufwandskonto.kontoname}"
        return None

    def get_vorgeschlagenes_konto_label(self, obj):
        k = obj.vorgeschlagenes_konto
        return f"{k.kontonummer} — {k.kontoname}" if k else None

    def get_pruefgrund(self, obj):
        return pruefgrund_text(obj)

    def get_darf_direkt_freigeben(self, obj):
        request = self.context.get('request')
        if not request:
            return False
        from .recognition import darf_betreuer_direkt_freigeben
        return darf_betreuer_direkt_freigeben(obj, request.user)

    def get_op_nummer(self, obj):
        try:
            return obj.kreditor_op.op_nummer
        except Exception:
            return None


def pruefgrund_text(rechnung) -> str:
    """
    Erklärt in einem Satz, warum eine Rechnung als Prüffall oder Duplikat
    zurückgehalten wurde.

    Der technische Code in `duplikat_typ` (z.B. 'ocr_unvollstaendig') sagt einem
    Bearbeiter nichts, und die erklärende `verarbeitungsnotiz` war bisher nur in
    der Listenansicht sichtbar — beim Bearbeiten fehlte sie. Gibt '' zurück,
    wenn die Rechnung unauffällig ist.
    """
    if rechnung.status not in ('prueffall', 'duplikat') and not rechnung.duplikat_typ:
        return ''

    referenz = rechnung.duplikat_von.dateiname if rechnung.duplikat_von_id else ''
    quelle = f' Bereits erfasst als „{referenz}".' if referenz else ''
    notiz = (rechnung.verarbeitungsnotiz or '').strip()

    if rechnung.duplikat_typ == 'ocr_unvollstaendig':
        # Die Notiz nennt die konkreten Felder ("OCR unvollständig: A, B")
        felder = notiz.split(':', 1)[1].strip() if ':' in notiz else ''
        if felder:
            return (f'Die automatische Texterkennung konnte diese Pflichtfelder nicht '
                    f'lesen: {felder}. Bitte am Beleg prüfen und ergänzen.')
        return ('Die automatische Texterkennung konnte nicht alle Pflichtfelder lesen. '
                'Bitte die fehlenden Angaben am Beleg prüfen und ergänzen.')

    texte = {
        'unscharf': ('Möglicherweise eine Doppelerfassung: Betrag, Lieferant und Datum '
                     'stimmen mit einer bereits erfassten Rechnung überein. '
                     'Bitte vergleichen und entscheiden.'),
        'hash': 'Exaktes Duplikat — dieselbe Datei wurde bereits erfasst.',
        'rechnungsnummer': 'Diese Rechnungsnummer ist für den Kreditor bereits erfasst.',
        'iban_betrag_datum': ('IBAN, Betrag und Datum stimmen mit einer bereits '
                              'erfassten Rechnung überein.'),
    }
    text = texte.get(rechnung.duplikat_typ)
    if text:
        return text + quelle

    # Unbekannter oder fehlender Typ: auf die Notiz zurückfallen
    basis = ('Diese Rechnung wurde zur Prüfung zurückgehalten.'
             if rechnung.status == 'prueffall' else
             'Diese Rechnung wurde als Duplikat eingestuft.')
    return f'{basis} {notiz}'.strip() + quelle


class RechnungListSerializer(serializers.ModelSerializer):
    kreditor_name = serializers.SerializerMethodField()
    duplikat_von_dateiname = serializers.CharField(source='duplikat_von.dateiname', read_only=True)
    objekt_id = serializers.UUIDField(source='objekt.id', read_only=True)
    objekt_bezeichnung = serializers.CharField(source='objekt.bezeichnung', read_only=True)
    vorgeschlagenes_konto_id = serializers.UUIDField(source='vorgeschlagenes_konto.id', read_only=True)
    vorgeschlagenes_konto_label = serializers.SerializerMethodField()
    kostenstelle_id = serializers.UUIDField(source='kostenstelle.id', read_only=True)
    kostenstelle_label = serializers.SerializerMethodField()
    aufwandskonto_id = serializers.UUIDField(source='aufwandskonto.id', read_only=True)
    aufwandskonto_label = serializers.SerializerMethodField()
    zugewiesen_an_id = serializers.UUIDField(source='zugewiesen_an.id', read_only=True)
    zugewiesen_an_name = serializers.CharField(source='zugewiesen_an.get_full_name', read_only=True)
    lock_user = serializers.SerializerMethodField()
    op_nummer = serializers.SerializerMethodField()
    erfasst_von_name = serializers.CharField(source='erfasst_von.get_full_name', read_only=True)
    kostenverursacher_id = serializers.UUIDField(source='kostenverursacher.id', read_only=True)
    pruefgrund = serializers.SerializerMethodField()
    # Split-Positionen: bei gesplitteten Rechnungen gibt es kein einzelnes
    # Aufwandskonto — die Kontierung steht hier (Freigabe-Liste zeigt sie read-only).
    splits = RechnungSplitPositionSerializer(many=True, read_only=True)

    def get_pruefgrund(self, obj):
        return pruefgrund_text(obj)

    class Meta:
        model = Rechnung
        fields = [
            'pruefgrund',
            'id', 'dateiname', 'rechnungsnummer', 'kreditor_name',
            'lieferant_name', 'betrag_brutto', 'waehrung',
            'rechnungsdatum', 'faelligkeitsdatum', 'status',
            'duplikat_typ', 'duplikat_von_dateiname', 'erstellt_am',
            'objekt_id', 'objekt_bezeichnung',
            'kundennummer', 'vorgeschlagenes_konto_id', 'vorgeschlagenes_konto_label',
            'kostenstelle_id', 'kostenstelle_label',
            'erkennungs_stufe', 'erkennungs_konfidenz',
            'aufwandskonto_id', 'aufwandskonto_label',
            'zugewiesen_an_id', 'zugewiesen_an_name',
            'routing_ziel', 'leistungstext',
            'lock_user', 'op_nummer',
            'sepa_lastschrift', 'ist_gutschrift',
            # --- Umbau v1.0 (Inbox-Badges) ---
            'erkennung_ampel', 'erkennung_gesamt_konfidenz',
            'betrag_haushaltsnah', 'ist_schlussrechnung',
            'skonto_faellig_bis', 'skonto_genutzt',
            'kostenverursacher_id', 'erfasst_von_name',
            'splits',
            # --- Vorsteuer ZH/SEV (Stufe 5b-1a) ---
            'ust_betrag', 'vorsteuer_kz', 'vorsteuer_betrag', 'vorsteuer_quote', 'vorsteuer_schluessel',
        ]

    def get_kreditor_name(self, obj):
        if obj.kreditor:
            return obj.kreditor.name
        if obj.lieferant:
            return obj.lieferant.name
        return obj.lieferant_name or ''

    def get_vorgeschlagenes_konto_label(self, obj):
        k = obj.vorgeschlagenes_konto
        if not k:
            return None
        return f"{k.kontonummer} — {k.kontoname}"

    def get_kostenstelle_label(self, obj):
        k = obj.kostenstelle
        if not k:
            return None
        return f"{k.kontonummer} — {k.kontoname}"

    def get_aufwandskonto_label(self, obj):
        k = obj.aufwandskonto
        if not k:
            return None
        return f"{k.kontonummer} — {k.kontoname}"

    def get_lock_user(self, obj):
        try:
            lock = obj.bearbeitungslock
            if lock.ist_aktiv:
                return lock.user.get_full_name() or lock.user.username
        except Exception:
            pass
        return None

    def get_op_nummer(self, obj):
        try:
            return obj.kreditor_op.op_nummer
        except Exception:
            return None
