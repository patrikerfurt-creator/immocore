from decimal import Decimal
from uuid import uuid4
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from apps.objekte.models import Objekt, Einheit
from apps.personen.models import Person
from apps.konten.models import Konto
from apps.buchhaltung.models import Buchung


class Kreditor(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    kreditorennummer = models.CharField(
        max_length=10, blank=True, null=True, unique=True,
        help_text='Automatisch vergeben ab 70000',
    )
    name = models.CharField(max_length=255)
    name_normalisiert = models.CharField(max_length=255, blank=True)
    iban = models.CharField(max_length=34, blank=True, null=True, unique=True)
    bic  = models.CharField(max_length=11, blank=True)
    strasse = models.CharField(max_length=255, blank=True)
    plz = models.CharField(max_length=10, blank=True)
    ort = models.CharField(max_length=100, blank=True)
    telefon = models.CharField(max_length=50, blank=True)
    email = models.EmailField(blank=True)
    aktiv = models.BooleanField(default=True)
    erstellt_am = models.DateTimeField(auto_now_add=True)
    # --- Handwerker-Verwaltung (apps.handwerker) ---------------------------
    # String-Referenz statt Import, um einen zyklischen Import zwischen
    # apps.rechnungen und apps.handwerker zu vermeiden (Handwerkerauftrag
    # referenziert seinerseits Kreditor).
    # Ein Kreditor kann einem oder mehreren Gewerken zugeordnet sein
    # (Patrik-Vorgabe: Sanitär + Heizung in einer Firma ist der Normalfall).
    gewerke = models.ManyToManyField(
        'handwerker.Gewerk', related_name='kreditoren', blank=True,
    )
    ist_handwerker = models.BooleanField(default=False)
    kontakt_person = models.CharField(max_length=200, blank=True)
    # Standardregister für die automatische Belegablage (Stufe 0 des
    # Registervorschlags, siehe dokumente/services/register_vorschlag_service).
    # String-Referenz, um einen zyklischen Import rechnungen<->dokumente zu
    # vermeiden. SET_NULL: wird das Register entfernt, verliert der Kreditor
    # nur seine Vorbelegung, bleibt aber bestehen.
    standard_register = models.ForeignKey(
        'dokumente.Aktenregister', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='standard_fuer_kreditoren',
        help_text='Register, in das Belege dieses Kreditors automatisch '
                  'vorgeschlagen werden (Konfidenz 1.0, ohne KI). Sinnvoll '
                  'sind die gemeinsamen Hausakten-Register, z.B. '
                  '"04 Messdienst" für Techem oder "01 Versorger" für Süwag.',
    )

    class Meta:
        verbose_name = 'Kreditor'
        verbose_name_plural = 'Kreditoren'
        ordering = ['name']

    def save(self, *args, **kwargs):
        if not self.kreditorennummer:
            from django.db import transaction
            with transaction.atomic():
                existing = list(
                    Kreditor.objects
                    .filter(kreditorennummer__regex=r'^\d+$')
                    .select_for_update()
                    .values_list('kreditorennummer', flat=True)
                )
                numeric = [int(n) for n in existing if int(n) >= 70000] if existing else []
                self.kreditorennummer = str((max(numeric) + 1) if numeric else 70000)

        # 'name_normalisiert' wird IMMER aus 'name' abgeleitet, nie von
        # außen gesetzt. Vorher gab es zwei Normalisierungsvarianten
        # (Parser mit, manuelle Anlage ohne Rechtsform-Entfernung) — die
        # Dubletten-Erkennung fand deshalb je nach Herkunft nicht, was sie
        # hätte finden müssen.
        from .normalisierung import normalisiere_kreditorname
        self.name_normalisiert = normalisiere_kreditorname(self.name)

        felder = kwargs.get('update_fields')
        if felder is not None:
            felder = set(felder)
            if 'name' in felder:
                kwargs['update_fields'] = felder | {'name_normalisiert'}
        super().save(*args, **kwargs)

    def __str__(self):
        nr = f" [{self.kreditorennummer}]" if self.kreditorennummer else ""
        return f"{self.name}{nr}" + (f" ({self.iban})" if self.iban else "")


class KreditorBankverbindung(models.Model):
    """Weitere Bankverbindungen eines Kreditors.

    ``Kreditor.iban`` ist ein einzelnes Feld mit Unique-Constraint und
    bleibt die primäre Bankverbindung (alle bestehenden Auswertungen und
    die Zahlungserzeugung lesen sie dort). Eine Firma kann aber mehrere
    Konten haben — ohne diese Tabelle müsste man beim Zuordnen einer
    Rechnung mit abweichender IBAN entweder die bekannte überschreiben
    oder die neue verwerfen. Beides verliert Information.

    Hier landen die zusätzlichen Konten. Die Dubletten-Prüfung sucht in
    beiden Quellen, damit eine Rechnung von der Zweit-IBAN nicht als
    neuer Kreditor durchgeht.
    """

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    kreditor = models.ForeignKey(
        Kreditor, on_delete=models.CASCADE, related_name='bankverbindungen',
    )
    iban = models.CharField(max_length=34, unique=True)
    bic = models.CharField(max_length=11, blank=True)
    bemerkung = models.CharField(
        max_length=200, blank=True,
        help_text='z.B. woher die Bankverbindung stammt (Rechnung, Mitteilung)',
    )
    aktiv = models.BooleanField(default=True)
    erfasst_am = models.DateTimeField(auto_now_add=True)
    erfasst_durch = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='erfasste_bankverbindungen',
    )

    class Meta:
        verbose_name = 'Kreditor-Bankverbindung'
        verbose_name_plural = 'Kreditor-Bankverbindungen'
        ordering = ['kreditor', '-erfasst_am']

    def save(self, *args, **kwargs):
        from .normalisierung import normalisiere_iban
        self.iban = normalisiere_iban(self.iban)
        self.bic = (self.bic or '').replace(' ', '').upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.kreditor.name}: {self.iban}'


class KreditorDublettenPruefung(models.Model):
    """Angehaltene Kreditor-Neuanlage, die ein Mensch entscheiden muss.

    Entsteht beim Rechnungsimport, wenn der Abgleich
    (``services.kreditor_matching``) einen Verdacht meldet: ähnlicher
    Name, abweichende Bankverbindung bei bekanntem Namen, abweichender
    Name bei bekannter Bankverbindung, oder ein Treffer auf einem
    deaktivierten Kreditor.

    Eigenes Modell statt Flags an der Rechnung, weil die Entscheidung
    nachvollziehbar bleiben muss: bei Zahlungsdaten will man später
    beantworten können, wer wann bestätigt hat, dass ein Lieferant mit
    neuer Bankverbindung derselbe ist.

    Solange der Fall ``offen`` ist, hat die Rechnung KEINEN Kreditor und
    kann nicht gebucht werden — das ist die eigentliche Sperre.
    """

    STATUS_OFFEN = 'offen'
    STATUS_NEU_ANGELEGT = 'als_neu_angelegt'
    STATUS_ZUGEORDNET = 'zugeordnet'
    STATUS_ABGELEHNT = 'abgelehnt'
    STATUS_CHOICES = [
        (STATUS_OFFEN, 'Offen — Prüfung erforderlich'),
        (STATUS_NEU_ANGELEGT, 'Als neuer Kreditor angelegt'),
        (STATUS_ZUGEORDNET, 'Bestehendem Kreditor zugeordnet'),
        (STATUS_ABGELEHNT, 'Abgelehnt'),
    ]

    ANLASS_CHOICES = [
        ('fuzzy_name', 'Ähnlicher Name'),
        ('iban_abweichung', 'Bekannter Name, abweichende Bankverbindung'),
        ('name_abweichung', 'Bekannte Bankverbindung, abweichender Name'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    rechnung = models.OneToOneField(
        'Rechnung', on_delete=models.CASCADE, related_name='dubletten_pruefung',
    )
    erkannter_name = models.CharField(max_length=255)
    erkannte_iban = models.CharField(max_length=34, blank=True)
    anlass = models.CharField(max_length=25, choices=ANLASS_CHOICES)
    # Zum Prüfzeitpunkt eingefroren: die Kreditorenliste ändert sich, die
    # Entscheidungsgrundlage soll rekonstruierbar bleiben.
    kandidaten = models.JSONField(default=list)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OFFEN)
    ergebnis_kreditor = models.ForeignKey(
        Kreditor, on_delete=models.PROTECT, null=True, blank=True,
        related_name='dubletten_entscheidungen',
        help_text='Der Kreditor, auf den die Entscheidung hinauslief.',
    )
    entschieden_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='kreditor_dubletten_entscheidungen',
    )
    entschieden_am = models.DateTimeField(null=True, blank=True)
    notiz = models.TextField(blank=True)
    erstellt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Kreditor-Dublettenprüfung'
        verbose_name_plural = 'Kreditor-Dublettenprüfungen'
        ordering = ['-erstellt_am']
        indexes = [models.Index(fields=['status'])]

    def __str__(self):
        return f'Dublettenprüfung {self.erkannter_name} [{self.get_status_display()}]'


class Rechnung(models.Model):
    STATUS_CHOICES = [
        ('importiert',    'Importiert'),
        ('duplikat',      'Duplikat'),
        ('prueffall',     'Prüffall (alt)'),
        ('erfasst',       'Erfasst'),
        # --- Erkennungs-Pipeline (neu) ---
        ('erkannt',       'Erkannt (Stufe 1)'),
        ('pruefung_match','Prüffall (Stufe 2)'),
        ('nicht_erkannt', 'Nicht erkannt (Stufe 3)'),
        # ---------------------------------
        ('in_pruefung',   'In Prüfung'),
        # --- Lifecycle Umbau v1.1 (zweistufig): in_buchhaltung (Stufe 1)
        # → zur_freigabe (Stufe 2) → freigegeben (OP gebucht) →
        # teilbezahlt/bezahlt; quer: abgelehnt, storniert.
        # erkannt/pruefung_match/nicht_erkannt bleiben als Erkennungs-Kontext
        # (Feld erkennungs_stufe). 'gebucht' wurde in Phase D nach
        # 'freigegeben' migriert (Migration 0020), 'auto_freigabe' existierte nie.
        ('in_buchhaltung', 'In Buchhaltung (Stufe 1)'),
        ('zur_freigabe',  'Zur Freigabe (Stufe 2)'),
        ('freigegeben',   'Freigegeben (OP gebucht)'),
        ('teilbezahlt',   'Teilbezahlt'),
        ('bezahlt',       'Bezahlt'),
        ('wkz_beleg',     'WKZ-Beleg (über WKZ abgewickelt)'),
        ('abgelehnt',     'Abgelehnt'),
        ('storniert',     'Storniert'),
        ('fehler',        'Fehler'),
    ]
    # Status, ab denen die Stufe-1-Prüfung bestanden ist — der zugehörige Beleg
    # (Dokument) darf ab hier nicht mehr gelöscht werden (Löschsperre, s. API-Vertrag
    # Nachtrag v1.1). Bewusst statusbasiert und nicht an `revisionssicher` (GoBD)
    # gekoppelt: die GoBD-Sperre ist unumkehrbar, eine später abgelehnte/stornierte
    # Rechnung soll ihren Beleg dagegen wieder freigeben können.
    STATUS_GEPRUEFT = frozenset({
        'zur_freigabe', 'freigegeben', 'teilbezahlt', 'bezahlt', 'wkz_beleg',
    })
    ERKENNUNGS_STUFE_CHOICES = [
        ('1', 'Stufe 1 — Erkannt'),
        ('2', 'Stufe 2 — Prüffall (Objektbetreuer)'),
        ('3', 'Stufe 3 — Nicht erkannt (Frontoffice)'),
    ]
    ROUTING_ZIEL_CHOICES = [
        ('limit_workflow',  'Limit-Workflow'),
        ('objektbetreuer',  'Objektbetreuer'),
        ('frontoffice',     'Frontoffice-Inbox'),
    ]
    DUPLIKAT_TYP_CHOICES = [
        ('hash', 'Exaktes Duplikat (Hash)'),
        ('rechnungsnummer', 'Gleiche Rechnungsnummer'),
        ('iban_betrag_datum', 'IBAN + Betrag + Datum'),
        ('unscharf', 'Unscharfe Übereinstimmung'),
        ('ocr_unvollstaendig', 'OCR unvollständig'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(
        Objekt, on_delete=models.PROTECT, related_name='rechnungen',
        null=True, blank=True,
    )
    # Kreditor (automatisch erkannt)
    kreditor = models.ForeignKey(
        Kreditor, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='rechnungen',
    )
    # Person-Lieferant (manuell zugeordnet, optional)
    lieferant = models.ForeignKey(
        Person, on_delete=models.PROTECT, null=True, blank=True,
        related_name='rechnungen_als_lieferant',
    )
    # Aus OCR extrahierte Felder
    dateiname = models.CharField(max_length=500, blank=True)
    pfad = models.CharField(max_length=1000, blank=True)
    sha256_hash = models.CharField(max_length=64, blank=True, db_index=True)
    lieferant_name = models.CharField(max_length=255, blank=True)
    lieferant_normalisiert = models.CharField(max_length=255, blank=True)
    lieferant_iban = models.CharField(max_length=34, blank=True)
    rechnungsnummer = models.CharField(max_length=100, blank=True)
    rechnungsnummer_normalisiert = models.CharField(max_length=100, blank=True)
    rechnungsdatum = models.DateField(null=True, blank=True)
    faelligkeitsdatum = models.DateField(null=True, blank=True)
    betrag_netto = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    betrag_brutto = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    mwst_satz = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    waehrung = models.CharField(max_length=3, default='EUR')
    leistungsbeschreibung = models.TextField(blank=True)
    textauszug = models.TextField(blank=True)
    # Status & Duplikat
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='importiert')
    duplikat_typ = models.CharField(max_length=30, choices=DUPLIKAT_TYP_CHOICES, blank=True)
    duplikat_von = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='duplikate',
    )
    verarbeitungsnotiz = models.TextField(blank=True)
    # Buchhaltung
    kostenstelle = models.ForeignKey(
        Konto, on_delete=models.PROTECT, null=True, blank=True,
        related_name='rechnungen',
    )
    ki_extraktion = models.JSONField(null=True, blank=True)
    buchung = models.ForeignKey(
        Buchung, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='rechnung',
    )
    beleg_dokument = models.OneToOneField(
        'dokumente.Dokument', on_delete=models.PROTECT, null=True, blank=True,
        related_name='rechnung',
        help_text='Physischer Beleg (PDF) im DMS — einzige Dateiablage (GoBD)',
    )
    handwerkerauftrag = models.ForeignKey(
        'handwerker.Handwerkerauftrag', on_delete=models.PROTECT, null=True, blank=True,
        related_name='rechnungen',
        help_text='n:1 — ein Auftrag kann mehrere Rechnungen haben '
                  '(Abschlag/Schluss/Gutschrift), eine Rechnung höchstens einen Auftrag.',
    )
    kundennummer = models.CharField(max_length=50, blank=True)
    vorgeschlagenes_konto = models.ForeignKey(
        Konto, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='vorschlaege',
    )
    erfasst_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True,
        related_name='erfasste_rechnungen',
    )
    erstellt_am = models.DateTimeField(auto_now_add=True)

    # --- Erkennungs-Pipeline (Phase 3-Erweiterung) ---
    leistungstext = models.TextField(blank=True, help_text='Normierter Leistungstext aus OCR/XRechnung')
    leistungstext_hash = models.CharField(max_length=64, blank=True, db_index=True)
    erkennungs_stufe = models.CharField(
        max_length=3, null=True, blank=True, choices=ERKENNUNGS_STUFE_CHOICES,
    )
    routing_ziel = models.CharField(
        max_length=20, blank=True, choices=ROUTING_ZIEL_CHOICES,
        help_text='Ergebnis Phase B: limit_workflow | objektbetreuer | frontoffice',
    )
    erkennungs_konfidenz = models.JSONField(
        null=True, blank=True,
        help_text='{"kreditor": 0.95, "objekt": 0.80, "konto": 0.0}',
    )
    zugewiesen_an = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='zugewiesene_rechnungen',
    )
    match_regel = models.ForeignKey(
        'RechnungsMatchRegel', on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='angewendet_auf',
    )
    # --- OP-Buchung (Kassenprinzip §28 WEG) ---
    aufwandskonto = models.ForeignKey(
        Konto, on_delete=models.PROTECT,
        null=True, blank=True,
        related_name='rechnungen_als_aufwand',
        help_text='Aufwandskonto (50000–55999), wird bei Zahlung gebucht',
    )
    op_buchung = models.OneToOneField(
        Buchung, on_delete=models.PROTECT,
        null=True, blank=True,
        related_name='rechnung_op',
        help_text='Phase-1-Buchung bei Freigabe (reserviert für Kreditor-Subledger)',
    )
    aufwand_buchung = models.OneToOneField(
        Buchung, on_delete=models.PROTECT,
        null=True, blank=True,
        related_name='rechnung_aufwand',
        help_text='Phase-2-Buchung: Aufwand / Bank bei Zahlung',
    )
    sepa_lastschrift = models.BooleanField(
        default=False,
        help_text='Zahlung erfolgt per SEPA-Lastschrift (Abbuchung durch Kreditor)',
    )
    ist_gutschrift = models.BooleanField(
        default=False,
        help_text=(
            'Gutschrift / Guthaben: Lieferant schuldet der WEG Geld. '
            'betrag_brutto bleibt positiv — Buchungslogik wird invertiert: '
            'Phase 1 Soll 70xxx / Haben 15900, Phase 2 Soll 15900 / Haben 55xxx + Soll 13600 / Haben 70xxx.'
        ),
    )

    # --- Umbau Rechnungseingang v1.0 (Spec Kap. 3.1) ---------------------
    AMPEL_CHOICES = [
        ('gruen', 'Grün'),
        ('gelb',  'Gelb'),
        ('rot',   'Rot'),
    ]
    kostenverursacher = models.ForeignKey(
        Einheit, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='verursachte_rechnungen',
        help_text='Genau eine Einheit der Liegenschaft der Rechnung (optional). '
                  'Debitornummer des Eigentümers fließt in den Buchungstext.',
    )
    betrag_haushaltsnah = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal('0'),
        help_text='§35a EStG Lohn-/Arbeitskostenanteil. Muss <= betrag_brutto sein.',
    )
    ist_schlussrechnung = models.BooleanField(
        default=False, help_text='Kennzeichen Schlussrechnung (informativ, Spec B4).',
    )
    skonto_prozent = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text='z.B. 2.00 — aus Rechnung.',
    )
    skonto_betrag = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Absoluter Skontobetrag; falls nur Prozent genannt aus brutto berechnet.',
    )
    skonto_faellig_bis = models.DateField(
        null=True, blank=True, help_text='Letzter Tag der Skontofrist.',
    )
    skonto_genutzt = models.BooleanField(
        default=False, help_text='Wird beim Zahlungslauf gesetzt, wenn Skonto gezogen wurde.',
    )
    erkennung_gesamt_konfidenz = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text='0–100. Gesamtwert der Verifikations-Ampel (Spec Kap. 5.2).',
    )
    erkennung_ampel = models.CharField(
        max_length=5, choices=AMPEL_CHOICES, null=True, blank=True,
        help_text='Gecachtes Ampel-Ergebnis (gruen/gelb/rot) für Liste/Inbox.',
    )
    erkennung_details = models.JSONField(
        default=dict, blank=True,
        help_text='Anzeige-Snapshot je Feld: {feld: {wert, llm_konfidenz, '
                  'validierung, hinweis, ampel}}. Reine Darstellungsdaten.',
    )

    # --- Vorsteuer ZH/SEV (Stufe 5b-1a) -------------------------------------
    # '' = Altbestand / Objekt ohne Vorsteuer (Buchung wie bisher), 'nicht' = Objekt mit USt, aber kein
    # Vorsteuerabzug (Buchung wie bisher, brutto), 'voll' = Vorsteuer wird bei Freigabe auf 1576 gebucht.
    # 'anteilig' (Stufe 5c-2, § 15 Abs. 4 UStG): nur der Anteil ``vorsteuer_quote`` % der USt wird abgezogen; die Quote und der
    # Vorsteuer-Schluessel, aus dem sie stammt, werden bei der Freigabe als Snapshot festgehalten (nie vom Client geliefert).
    # Bei Freigabe wird das Kennzeichen als Snapshot festgehalten.
    VORSTEUER_KZ_KEINE = ''
    VORSTEUER_KZ_VOLL = 'voll'
    VORSTEUER_KZ_NICHT = 'nicht'
    VORSTEUER_KZ_ANTEILIG = 'anteilig'
    VORSTEUER_KZ_CHOICES = [
        ('', 'Nicht festgelegt (Altbestand / Objekt ohne Umsatzsteuer)'),
        ('voll', 'Vorsteuer voll abziehbar'),
        ('nicht', 'Kein Vorsteuerabzug'),
        ('anteilig', 'Vorsteuer anteilig abziehbar'),
    ]
    ust_betrag = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Auf der Rechnung ausgewiesene Umsatzsteuer (§ 14 Abs. 4 Nr. 8 UStG); brutto = netto + USt.',
    )
    vorsteuer_kz = models.CharField(
        max_length=10, blank=True, default='', choices=VORSTEUER_KZ_CHOICES,
        help_text="'' = Altbestand/ohne Vorsteuerlogik, 'voll' = Vorsteuer wird bei der Freigabe gebucht, "
                  "'nicht' = kein Abzug. Nach der Freigabe unveraenderlich (Snapshot).",
    )
    vorsteuer_betrag = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal('0'),
        help_text="Abziehbarer Vorsteuerbetrag (Snapshot): 0 bei ''/'nicht', = ust_betrag bei 'voll', "
                  "Summe der je Position abgerundeten Anteile bei 'anteilig'.",
    )
    vorsteuer_quote = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text="Nur bei 'anteilig': abziehbarer Anteil in Prozent (Snapshot der Quote des Vorsteuer-Schluessels bei der "
                  "Freigabe; wird nie vom Client geliefert).",
    )
    vorsteuer_schluessel = models.ForeignKey(
        'buchhaltung.VorsteuerSchluessel', on_delete=models.PROTECT, null=True, blank=True, related_name='rechnungen',
        help_text="Nur bei 'anteilig': der vorlaeufige Vorsteuer-Schluessel, dessen Quote bei der Freigabe festgehalten wurde.",
    )

    class Meta:
        verbose_name = 'Rechnung'
        verbose_name_plural = 'Rechnungen'
        ordering = ['-erstellt_am']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(vorsteuer_kz__in=['', 'voll', 'nicht', 'anteilig']),
                name='ck_rg_vorsteuer_kz_gueltig',
            ),
            models.CheckConstraint(
                condition=models.Q(ust_betrag__isnull=True) | models.Q(ust_betrag__gte=0),
                name='ck_rg_ust_nicht_negativ',
            ),
            # Altzeilen haben ust_betrag NULL; ist netto oder brutto NULL, ist der Vergleich NULL (= erfuellt).
            # Die Pflicht zu beiden Betraegen bei 'voll' prueft der Service (vorsteuer_service).
            models.CheckConstraint(
                condition=models.Q(ust_betrag__isnull=True)
                | models.Q(betrag_brutto=models.F('betrag_netto') + models.F('ust_betrag')),
                name='ck_rg_brutto_gleich_netto_plus_ust',
            ),
            models.CheckConstraint(
                condition=(
                    (models.Q(vorsteuer_kz__in=['', 'nicht']) & models.Q(vorsteuer_betrag=0))
                    | (models.Q(vorsteuer_kz='voll') & models.Q(ust_betrag__isnull=False)
                       & models.Q(vorsteuer_betrag=models.F('ust_betrag')))
                    | (models.Q(vorsteuer_kz='anteilig') & models.Q(ust_betrag__isnull=False)
                       & models.Q(vorsteuer_quote__isnull=False) & models.Q(vorsteuer_schluessel__isnull=False)
                       & models.Q(vorsteuer_quote__gte=0) & models.Q(vorsteuer_quote__lte=100)
                       & models.Q(vorsteuer_betrag__gte=0) & models.Q(vorsteuer_betrag__lte=models.F('ust_betrag')))
                ),
                name='ck_rg_vorsteuer_betrag',
            ),
            # Quote und Schluessel gibt es nur beim Kennzeichen 'anteilig'.
            models.CheckConstraint(
                condition=models.Q(vorsteuer_kz='anteilig')
                | (models.Q(vorsteuer_quote__isnull=True) & models.Q(vorsteuer_schluessel__isnull=True)),
                name='ck_rg_quote_nur_anteilig',
            ),
        ]

    @property
    def ist_geprueft(self):
        """True, wenn die Stufe-1-Prüfung bestanden ist (Löschsperre für den Beleg)."""
        return self.status in self.STATUS_GEPRUEFT

    def delete(self, *args, **kwargs):
        """Löschsperre auf Model-Ebene (Nachtrag v1.1).

        Der RechnungViewSet prüft dasselbe und antwortet mit HTTP 400; dieser Guard
        deckt die Pfade ab, die am ViewSet vorbeigehen — allen voran der Django-Admin
        unter /admin/. Analog zu Dokument.delete() (GoBD-Sperre).
        """
        if self.ist_geprueft:
            raise ValidationError(
                f'Rechnung ist geprüft (Status: {self.get_status_display()}) — '
                'Löschen nicht zulässig.'
            )
        return super().delete(*args, **kwargs)

    def clean(self):
        """Fachliche Validierungen (Spec Kap. 3.1). betrag_brutto kann NULL sein
        (OCR-Vorbefüllung noch unvollständig) → betragsbezogene Prüfungen dann
        überspringen; sie greifen spätestens bei gesetztem Bruttobetrag."""
        super().clean()
        brutto = self.betrag_brutto

        # §35a: 0 <= betrag_haushaltsnah <= betrag_brutto
        if self.betrag_haushaltsnah is not None:
            if self.betrag_haushaltsnah < 0:
                raise ValidationError({'betrag_haushaltsnah': 'Darf nicht negativ sein.'})
            if brutto is not None and self.betrag_haushaltsnah > brutto:
                raise ValidationError({
                    'betrag_haushaltsnah':
                    'Haushaltsnaher Betrag darf den Bruttobetrag nicht übersteigen.',
                })

        # Skonto: Prozent gesetzt, Betrag leer → berechnen
        if self.skonto_prozent is not None and self.skonto_betrag is None and brutto is not None:
            self.skonto_betrag = (brutto * self.skonto_prozent / Decimal('100')).quantize(Decimal('0.01'))

        # Skonto-Betrag muss echt zwischen 0 und Brutto liegen
        if self.skonto_betrag is not None:
            if self.skonto_betrag <= 0:
                raise ValidationError({'skonto_betrag': 'Skontobetrag muss größer 0 sein.'})
            if brutto is not None and self.skonto_betrag >= brutto:
                raise ValidationError({'skonto_betrag': 'Skontobetrag muss kleiner als der Bruttobetrag sein.'})

        # Ist irgendein Skonto-Feld gesetzt, ist die Frist Pflicht
        if (self.skonto_prozent is not None or self.skonto_betrag is not None) \
                and self.skonto_faellig_bis is None:
            raise ValidationError({
                'skonto_faellig_bis':
                'Bei gesetztem Skonto muss das Fälligkeitsdatum (skonto_faellig_bis) angegeben sein.',
            })

        # Kostenverursacher-Einheit muss zum Objekt der Rechnung gehören
        if self.kostenverursacher_id and self.objekt_id \
                and self.kostenverursacher.objekt_id != self.objekt_id:
            raise ValidationError({
                'kostenverursacher':
                'Die gewählte Einheit gehört nicht zum Objekt der Rechnung.',
            })

    def __str__(self):
        name = (
            self.kreditor.name if self.kreditor
            else self.lieferant.name if self.lieferant
            else self.lieferant_name or '?'
        )
        return f"Rechnung {self.rechnungsnummer or self.id} — {name} | {self.betrag_brutto} € [{self.status}]"


class RechnungSplitPosition(models.Model):
    """Split-Positionen einer Rechnung auf mehrere Aufwandskonten."""
    rechnung       = models.ForeignKey(Rechnung, on_delete=models.CASCADE, related_name='splits')
    aufwandskonto  = models.ForeignKey(
        Konto, on_delete=models.PROTECT, related_name='+',
        help_text='Aufwandskonto dieser Split-Position',
    )
    betrag         = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text='Bruttobetrag der Position (inkl. Umsatzsteuer); die Summe aller Positionen = betrag_brutto.',
    )
    position       = models.PositiveIntegerField(default=0, help_text='Reihenfolge (0-basiert)')
    # Vorsteuer ZH/SEV (Stufe 5b-1a): nur bei Rechnungen mit Vorsteuerabzug ('voll'/'anteilig') Pflicht.
    ust_satz       = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text='Umsatzsteuersatz der Position in Prozent.',
    )
    ust_betrag     = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='In der Position (betrag, brutto) enthaltene Umsatzsteuer; 0 <= ust_betrag <= betrag.',
    )
    vorsteuer_abziehbar = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text="Abziehbare Vorsteuer der Position (Snapshot bei der Freigabe): bei 'voll' = ust_betrag, bei 'anteilig' "
                  "der abgerundete Anteil, sonst leer; 0 <= vorsteuer_abziehbar <= ust_betrag.",
    )

    class Meta:
        app_label = 'rechnungen'
        ordering  = ['position', 'id']
        verbose_name        = 'Rechnung-Split-Position'
        verbose_name_plural = 'Rechnung-Split-Positionen'
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ust_betrag__isnull=True)
                | (models.Q(ust_betrag__gte=0) & models.Q(ust_betrag__lte=models.F('betrag'))),
                name='ck_rgsplit_ust_bereich',
            ),
            models.CheckConstraint(
                condition=models.Q(vorsteuer_abziehbar__isnull=True)
                | (models.Q(ust_betrag__isnull=False) & models.Q(vorsteuer_abziehbar__gte=0)
                   & models.Q(vorsteuer_abziehbar__lte=models.F('ust_betrag'))),
                name='ck_rgsplit_vorsteuer_abziehbar',
            ),
        ]

    def __str__(self):
        return f"Split {self.position}: {self.aufwandskonto} | {self.betrag} €"


class KreditorRegel(models.Model):
    """Gelernte Zuordnung: Kreditor (+ optionale Kundennummer) → Objekt + Konto."""
    kreditor = models.ForeignKey(Kreditor, on_delete=models.CASCADE, related_name='regeln')
    kundennummer = models.CharField(max_length=50, blank=True)
    objekt = models.ForeignKey(
        Objekt, on_delete=models.SET_NULL, null=True, blank=True,
    )
    konto = models.ForeignKey(
        Konto, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='kreditor_regeln',
    )
    treffer = models.IntegerField(default=1)
    zuletzt_angewendet = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('kreditor', 'kundennummer')]
        verbose_name = 'Kreditor-Regel'
        verbose_name_plural = 'Kreditor-Regeln'

    def __str__(self):
        return f"{self.kreditor.name} | '{self.kundennummer}' → {self.objekt} / {self.konto}"


class Freigabe(models.Model):
    ENTSCHEIDUNG_CHOICES = [
        ('freigegeben', 'Freigegeben'),
        ('abgelehnt', 'Abgelehnt'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    rechnung = models.ForeignKey(Rechnung, on_delete=models.CASCADE, related_name='freigaben')
    bearbeiter = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='freigaben',
    )
    rolle = models.CharField(max_length=50)
    entscheidung = models.CharField(max_length=20, choices=ENTSCHEIDUNG_CHOICES)
    begruendung = models.TextField(blank=True)
    zeitstempel = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Freigabe'
        verbose_name_plural = 'Freigaben'
        ordering = ['-zeitstempel']

    def __str__(self):
        return f"Freigabe {self.rechnung_id} [{self.entscheidung}] von {self.bearbeiter}"


class RechnungsMatchRegel(models.Model):
    """Lernende Zuordnungsregel: (Kreditor, Objekt, Leistungstext-Hash) → Aufwandskonto."""

    STATUS_CHOICES = [
        ('aktiv',   'Aktiv'),
        ('veraltet','Veraltet'),
    ]
    ERSTELLT_AUS_CHOICES = [
        ('pruefung',            'Prüffall-Identifikation'),
        ('freigabe_korrektur',  'Freigabe-Korrektur'),
        ('manuell',             'Manuelle Erfassung'),
    ]

    id                  = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    kreditor            = models.ForeignKey(
        Kreditor, on_delete=models.CASCADE, related_name='match_regeln',
    )
    objekt              = models.ForeignKey(
        Objekt, on_delete=models.CASCADE, related_name='match_regeln',
    )
    leistungstext_hash  = models.CharField(max_length=64)
    leistungstext_sample= models.TextField(blank=True, help_text='Original-Leistungstext der ersten Bestätigung')
    aufwandskonto       = models.ForeignKey(
        Konto, on_delete=models.PROTECT, related_name='match_regeln',
    )
    status              = models.CharField(max_length=10, choices=STATUS_CHOICES, default='aktiv')
    trefferzahl         = models.PositiveIntegerField(default=1)
    erstellt_durch      = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='erstellte_match_regeln',
    )
    erstellt_aus        = models.CharField(max_length=25, choices=ERSTELLT_AUS_CHOICES)
    erstellt_am         = models.DateTimeField(auto_now_add=True)
    aktualisiert_am     = models.DateTimeField(auto_now=True)
    letzte_anwendung    = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name        = 'Rechnungs-Match-Regel'
        verbose_name_plural = 'Rechnungs-Match-Regeln'
        ordering            = ['-trefferzahl', '-letzte_anwendung']
        # Nur 1 aktive Regel pro (Kreditor, Objekt, Leistungstext-Hash)
        constraints = [
            models.UniqueConstraint(
                fields=['kreditor', 'objekt', 'leistungstext_hash'],
                condition=models.Q(status='aktiv'),
                name='unique_aktive_matchregel',
            )
        ]

    def __str__(self):
        return f"{self.kreditor.name} / {self.objekt} → {self.aufwandskonto} [{self.status}]"


class RechnungsErkennungsLog(models.Model):
    """Audit-Tabelle: jeder Erkennungslauf je Rechnung."""

    id              = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    rechnung        = models.ForeignKey(
        Rechnung, on_delete=models.CASCADE, related_name='erkennungs_logs',
    )
    zeitpunkt       = models.DateTimeField(auto_now_add=True)
    stufe           = models.CharField(max_length=3, null=True, blank=True, choices=Rechnung.ERKENNUNGS_STUFE_CHOICES)
    routing_ziel    = models.CharField(max_length=20, blank=True)
    auto_gebucht    = models.BooleanField(default=False)
    dimensionen     = models.JSONField(
        default=dict,
        help_text='{"kreditor": {match_typ, kandidat_id, konfidenz}, "objekt": {...}, "konto": {...}}',
    )
    regel_treffer   = models.ForeignKey(
        RechnungsMatchRegel, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='log_eintraege',
    )
    ki_aufruf       = models.BooleanField(default=False)
    ki_kosten_token = models.PositiveIntegerField(default=0)
    ergebnis_status = models.CharField(max_length=20, blank=True)

    class Meta:
        verbose_name        = 'Erkennungs-Log'
        verbose_name_plural = 'Erkennungs-Logs'
        ordering            = ['-zeitpunkt']

    def __str__(self):
        return f"Erkennung {self.rechnung_id} | Stufe {self.stufe} @ {self.zeitpunkt:%Y-%m-%d %H:%M}"


DEFAULT_FREIGABE_GRENZEN = [
    {'bis': 500,   'rolle': 'auto',             'frist_tage': 0, 'beschreibung': 'Automatische Freigabe'},
    {'bis': 5000,  'rolle': 'objektmanager',    'frist_tage': 3, 'beschreibung': 'Objektmanager-Freigabe'},
    {'bis': None,  'rolle': 'geschaeftsfuehrer', 'frist_tage': 5, 'beschreibung': 'Geschäftsführer-Freigabe'},
]


class FreigabelimitDefault(models.Model):
    grenzen = models.JSONField(default=list)

    class Meta:
        verbose_name = 'Freigabelimit-Standard'

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def lade(cls):
        obj, _ = cls.objects.get_or_create(pk=1, defaults={'grenzen': DEFAULT_FREIGABE_GRENZEN})
        return obj


class Verarbeitungslog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    rechnung = models.ForeignKey(
        Rechnung, on_delete=models.CASCADE, null=True, blank=True,
        related_name='logs',
    )
    aktion = models.CharField(max_length=100)
    status = models.CharField(max_length=20, blank=True)
    details = models.TextField(blank=True)
    zeitpunkt = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Verarbeitungslog'
        verbose_name_plural = 'Verarbeitungslogs'
        ordering = ['-zeitpunkt']

    def __str__(self):
        return f"{self.zeitpunkt:%Y-%m-%d %H:%M} | {self.aktion}"


class RechnungsBearbeitungsLock(models.Model):
    """Soft-Lock für Frontoffice-Inbox: verhindert Doppelbearbeitung."""
    rechnung   = models.OneToOneField(
        Rechnung, on_delete=models.CASCADE, primary_key=True,
        related_name='bearbeitungslock',
    )
    user       = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='rechnungs_locks',
    )
    gueltig_bis = models.DateTimeField()
    erstellt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Bearbeitungs-Lock'

    @property
    def ist_aktiv(self):
        from django.utils import timezone
        return self.gueltig_bis > timezone.now()

    def __str__(self):
        return f"Lock {self.rechnung_id} → {self.user} bis {self.gueltig_bis:%H:%M}"
