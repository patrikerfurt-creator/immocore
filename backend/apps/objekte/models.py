from uuid import uuid4
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


class Objekt(models.Model):
    OBJEKT_TYP_CHOICES = [
        ('WEG', 'WEG'),
        ('ZH', 'ZH'),
        ('SEV', 'SEV'),
    ]
    STATUS_CHOICES = [
        ('aktiv', 'Aktiv'),
        ('archiviert', 'Archiviert'),
    ]
    VERSTEUERUNG_CHOICES = [
        ('ist', 'Ist-Versteuerung (§ 20 UStG)'),
        ('soll', 'Soll-Versteuerung'),
    ]

    id                       = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objektnummer             = models.CharField(max_length=20, unique=True, blank=True)
    objekt_typ               = models.CharField(max_length=10, choices=OBJEKT_TYP_CHOICES)
    bezeichnung              = models.CharField(max_length=255)
    kurzbezeichnung          = models.CharField(max_length=50, blank=True, default='',
                                                verbose_name='Kurzbezeichnung',
                                                help_text='Kurzkürzel für SEPA-Verwendungszweck, z. B. "WEG-RottPlatz14"')
    strasse                  = models.CharField(max_length=255)
    plz                      = models.CharField(max_length=10)
    ort                      = models.CharField(max_length=100)
    baujahr                  = models.IntegerField(null=True, blank=True)
    verwaltung_seit          = models.DateField()
    wirtschaftsjahr_start    = models.IntegerField(default=1)
    zahlungsfreigabe_grenzen = models.JSONField(default=dict)
    status                   = models.CharField(max_length=20, choices=STATUS_CHOICES, default='aktiv')
    umsatzsteuer_pflichtig   = models.BooleanField(default=False)
    versteuerung             = models.CharField(
        max_length=4, choices=VERSTEUERUNG_CHOICES, default='ist',
        help_text='Nur wirksam bei ZH/SEV mit umsatzsteuer_pflichtig=True.',
    )
    glaeubiger_id            = models.CharField(max_length=35, blank=True, verbose_name='Gläubiger-ID')
    betreuer                 = models.ForeignKey(
        'auth.User', on_delete=models.PROTECT,
        null=True, blank=True,
        related_name='betreute_objekte',
        verbose_name='Objektbetreuer',
    )
    betreuer_vertretung      = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='vertretene_objekte',
        verbose_name='Betreuer-Vertretung',
    )
    auto_pipeline_aktiv      = models.BooleanField(
        default=True,
        verbose_name='Auto-Pipeline aktiv',
        help_text='Deaktivieren um dieses Objekt aus der monatlichen Auto-Pipeline auszuschließen.',
    )
    auto_verbuchen_aktiv     = models.BooleanField(
        default=True,
        verbose_name='Auto-Verbuchen aktiv (E-Banking)',
        help_text='Eindeutig erkannte Bankbuchungen (Konfidenz 1.0) automatisch ins Hauptbuch übernehmen.',
    )
    mailversand_aktiv        = models.BooleanField(
        default=False,
        verbose_name='E-Mail-Versand aktiv',
        help_text='Erst aktivieren, wenn das Objekt live geht. Solange deaktiviert, '
                  'werden für dieses Objekt KEINE Handwerker-Auftragsmails und '
                  'EV-Einladungen versendet (schrittweiser Rollout).',
    )
    bundesland               = models.CharField(
        max_length=50, blank=True, default='',
        verbose_name='Bundesland',
        help_text='Bundesland für Feiertags-Berechnung (Auto-Pipeline)',
    )
    vermieter_unternehmer    = models.BooleanField(
        default=False,
        verbose_name='Vermieter handelt als Unternehmer',
        help_text='Nur ZH/SEV relevant: Aufschlag auf den Basiszins im Mahnwesen beträgt 9 statt 5 '
                  'Prozentpunkte nur, wenn Vermieter UND Mieter Unternehmer sind (§ 288 Abs. 2 BGB). '
                  'Private Vermögensverwaltung kann Verbraucherhandeln sein - im Zweifel anwaltlich klären.',
    )
    # Auto-Buchung Mieterzahlungen (Stufe 4f-9a): Opt-in je Objekt, NUR ueber den eigenen Endpunkt aenderbar (im ObjektSerializer
    # read-only). 'scharf' ist in 4f-9a nicht freigeschaltet (der Endpunkt lehnt den Wechsel ab). Logik: services/miet_autobuchung_service.
    MIET_AUTOBUCHUNG_MODUS_CHOICES = [
        ('aus',       'Aus'),
        ('probelauf', 'Probelauf (nichts wird gebucht)'),
        ('scharf',    'Scharf (bucht automatisch)'),
    ]
    miet_autobuchung_modus   = models.CharField(
        max_length=10, choices=MIET_AUTOBUCHUNG_MODUS_CHOICES, default='aus',
        verbose_name='Auto-Buchung Mieter: Modus',
        help_text='Nur ZH/SEV. Aenderung ausschliesslich ueber POST /objekte/<id>/miet-autobuchung/.',
    )
    miet_autobuchung_seit    = models.DateTimeField(
        null=True, blank=True, verbose_name='Auto-Buchung Mieter: aktiv seit',
        help_text='Nur Kontoumsaetze, die ab diesem Zeitpunkt importiert wurden, sind Kandidaten (kein Rueckstau).',
    )
    # Betriebskostenabrechnung Mieter (Phase 6a, Stammdaten): nur ZH/SEV sinnvoll; bei WEG gilt zwingend der Standardwert.
    BK_KOSTENQUELLE_CHOICES = [
        ('buchungen', 'Aus den Buchungen (Konten 50100-50800)'),
        ('manuell',   'Manuell erfasst (z. B. aus der WEG-Abrechnung)'),
    ]
    BK_STANDARD = {'bk_kostenquelle': 'buchungen', 'bk_faelligkeit_tage': 30, 'bk_leerstand_personen': 1}
    bk_kostenquelle          = models.CharField(
        max_length=10, choices=BK_KOSTENQUELLE_CHOICES, default='buchungen',
        verbose_name='BK-Abrechnung: Kostenquelle',
        help_text='Nur ZH/SEV. Bei Sondereigentumsverwaltung (SEV) empfohlen: manuell (Hinweis im API-Feld bk_kostenquelle_empfehlung).',
    )
    bk_faelligkeit_tage      = models.PositiveSmallIntegerField(
        default=30, validators=[MinValueValidator(1), MaxValueValidator(120)],
        verbose_name='BK-Abrechnung: Fälligkeit der Nachzahlung (Tage nach Versand)',
    )
    bk_leerstand_personen    = models.PositiveSmallIntegerField(
        default=1, verbose_name='BK-Abrechnung: Personen je leerstehender Einheit (Personenschlüssel)',
    )
    # Betriebskostenabrechnung Mieter (Phase 6d-1): Angaben des Vermieters fuer das Abrechnungsdokument (§ 14 Abs. 4 UStG bei steuerpflichtigen
    # Mieterabrechnungen). Nur ZH/SEV; bei WEG zwingend leer (``clean``). Leer = Eigentuemer/Objekt ohne eigene Angabe.
    VERMIETER_FELDER = ('vermieter_name', 'vermieter_anschrift', 'vermieter_steuernummer', 'vermieter_ust_idnr')
    vermieter_name           = models.CharField(
        max_length=200, blank=True, default='',
        verbose_name='Vermieter: Name (leistender Unternehmer)',
        help_text='Nur ZH/SEV. Erscheint im Dokument der Betriebskostenabrechnung.',
    )
    vermieter_anschrift      = models.TextField(
        blank=True, default='', verbose_name='Vermieter: Anschrift (mehrzeilig)',
        help_text='Nur ZH/SEV. Vollständige Anschrift des leistenden Unternehmers.',
    )
    vermieter_steuernummer   = models.CharField(
        max_length=30, blank=True, default='', verbose_name='Vermieter: Steuernummer',
        help_text='Nur ZH/SEV. Pflicht (oder USt-IdNr.) für steuerpflichtige Betriebskostenabrechnungen.',
    )
    vermieter_ust_idnr       = models.CharField(
        max_length=20, blank=True, default='', verbose_name='Vermieter: USt-IdNr.',
        help_text='Nur ZH/SEV. Alternativ zur Steuernummer.',
    )
    # String-Referenzen statt Import, um einen zyklischen Import zwischen
    # apps.objekte und apps.handwerker/apps.rechnungen zu vermeiden.
    handwerker = models.ManyToManyField(
        'rechnungen.Kreditor', through='handwerker.ObjektHandwerker',
        related_name='objekte', blank=True,
        verbose_name='Zugeordnete Handwerker',
    )

    class Meta:
        verbose_name        = 'Objekt'
        verbose_name_plural = 'Objekte'
        ordering            = ['bezeichnung']
        constraints = [
            models.CheckConstraint(
                condition=Q(versteuerung__in=['ist', 'soll']),
                name='ck_objekt_versteuerung_gueltig',
            ),
            models.CheckConstraint(
                condition=~Q(objekt_typ='WEG') | Q(umsatzsteuer_pflichtig=False),
                name='ck_objekt_weg_ohne_ust',
            ),
            models.CheckConstraint(
                condition=Q(miet_autobuchung_modus='aus') | Q(objekt_typ__in=['ZH', 'SEV']),
                name='ck_objekt_autobuchung_nur_miet',
            ),
            models.CheckConstraint(
                condition=Q(bk_faelligkeit_tage__gte=1) & Q(bk_faelligkeit_tage__lte=120),
                name='ck_objekt_bk_faelligkeit_bereich',
            ),
            models.CheckConstraint(
                condition=~Q(objekt_typ='WEG') | (
                    Q(bk_kostenquelle='buchungen') & Q(bk_faelligkeit_tage=30) & Q(bk_leerstand_personen=1)
                ),
                name='ck_objekt_bk_nur_miet',
            ),
        ]

    def __str__(self):
        return f"{self.bezeichnung} ({self.objekt_typ})"

    def clean(self):
        super().clean()
        fehler = {}
        gespeichert = None
        if not self._state.adding:
            gespeichert = (
                Objekt.objects.filter(pk=self.pk)
                .values('objekt_typ', 'umsatzsteuer_pflichtig', 'versteuerung').first()
            )

        if self.objekt_typ == 'WEG' and self.umsatzsteuer_pflichtig:
            fehler['umsatzsteuer_pflichtig'] = (
                'WEG-Objekte können nicht umsatzsteuerpflichtig sein '
                '(keine Mieter-USt im WEG-Modul).'
            )

        if self.objekt_typ == 'WEG':
            abweichend = [
                feld for feld, standard in self.BK_STANDARD.items() if getattr(self, feld) != standard
            ]
            for feld in abweichend:
                fehler[feld] = (
                    'Die Betriebskostenabrechnung für Mieter gilt nur für Zinshaus- und Sondereigentumsobjekte (ZH/SEV). '
                    'Bei einer WEG bleibt dieser Wert auf dem Standard.'
                )

        if self.objekt_typ == 'WEG':
            for feld in self.VERMIETER_FELDER:
                if (getattr(self, feld) or '').strip():
                    fehler[feld] = (
                        'Die Vermieterangaben für die Betriebskostenabrechnung gelten nur für Zinshaus- und Sondereigentumsobjekte (ZH/SEV). '
                        'Bei einer WEG bleibt dieses Feld leer.'
                    )

        if self.objekt_typ == 'WEG' and self.miet_autobuchung_modus != 'aus':
            fehler['objekt_typ'] = (
                'Die Auto-Buchung Mieter ist eingeschaltet: ein WEG-Objekt kann nicht in diesem Modus sein '
                '(zuerst die Auto-Buchung ausschalten).'
            )

        if gespeichert is not None:
            if (gespeichert['umsatzsteuer_pflichtig'] and not self.umsatzsteuer_pflichtig
                    and self._hat_steuerpflichtige_mietvertraege()):
                fehler['umsatzsteuer_pflichtig'] = (
                    'Die Umsatzsteuerpflicht kann nicht entfernt werden, solange '
                    'Mietverträge dieses Objekts mit Umsatzsteuer-Option existieren.'
                )
            if (gespeichert['objekt_typ'] in ('ZH', 'SEV') and self.objekt_typ == 'WEG'
                    and self._hat_mietvertraege_oder_mieterkonten()):
                fehler['objekt_typ'] = (
                    'Der Objekttyp kann nicht auf WEG gewechselt werden, solange '
                    'Mietverträge oder Mieterkonten dieses Objekts existieren.'
                )

            # Sperre nach der ersten Miet-Sollstellung (Stufe 3, Design F): Die Methode
            # (Soll/Ist) und das Steuer-Flag sind in den Sollstellungen eingefroren.
            geaendert = [
                feld for feld, neu in (
                    ('umsatzsteuer_pflichtig', self.umsatzsteuer_pflichtig),
                    ('versteuerung', self.versteuerung),
                ) if neu != gespeichert[feld]
            ]
            if geaendert and self._hat_miet_sollstellungen():
                meldung = (
                    'Steuerpflicht und Versteuerungsart können nicht mehr geändert werden, '
                    'weil in diesem Objekt bereits Miet-Sollstellungen existieren. Zum Ändern '
                    'müssen zuerst alle Miet-Sollstellungen des Objekts storniert werden.'
                )
                for feld in geaendert:
                    fehler.setdefault(feld, meldung)
            elif geaendert and self._hat_aktiven_miet_saldovortrag():
                # Saldovortrag Mieter (Stufe 4f-4a/4f-5a): Buchungsmethode und Steuerbehandlung des Vortrags sind eingefroren.
                meldung = (
                    'Steuerpflicht und Versteuerungsart können nicht mehr geändert werden, '
                    'weil in diesem Objekt ein Mieter-Saldovortrag existiert. Zum Ändern '
                    'müssen zuerst alle Saldovorträge des Objekts storniert werden.'
                )
                for feld in geaendert:
                    fehler.setdefault(feld, meldung)
            elif geaendert and self._hat_verbuchte_bk_abrechnung():
                # Verbuchte BK-Abrechnung Mieter (Stufe 6c-4): Methode (Soll/Ist) und Steuerstatus stecken in Nachzahlung/Gutschrift und im Differenzverfahren der Korrektur.
                meldung = (
                    'Steuerpflicht und Versteuerungsart können nicht mehr geändert werden, '
                    'weil in diesem Objekt eine verbuchte Betriebskostenabrechnung existiert. Zum Ändern '
                    'muss zuerst die Abrechnung storniert werden.'
                )
                for feld in geaendert:
                    fehler.setdefault(feld, meldung)

        if fehler:
            raise ValidationError(fehler)

    def _hat_verbuchte_bk_abrechnung(self) -> bool:
        """True, wenn im Objekt eine aktive feste (verbuchte/versendete) BK-Abrechnung Mieter existiert."""
        if self._state.adding:
            return False
        from apps.buchhaltung.models import MietBKAbrechnung
        return MietBKAbrechnung.objects.filter(objekt=self, status__in=('verbucht', 'versendet')).exists()

    def _hat_miet_sollstellungen(self) -> bool:
        """True, wenn im Objekt eine nicht stornierte Miet-Sollstellung existiert."""
        if self._state.adding:
            return False
        from apps.buchhaltung.models import MietSollstellung
        return MietSollstellung.objects.filter(
            objekt=self, storniert_am__isnull=True, typ='miete',
        ).exists()

    def _hat_aktiven_miet_saldovortrag(self) -> bool:
        """True, wenn im Objekt ein nicht stornierter Mieter-Saldovortrag (Stufe 4f-4a) existiert."""
        if self._state.adding:
            return False
        from apps.buchhaltung.models import MietSollstellung
        return MietSollstellung.objects.filter(
            objekt=self, storniert_am__isnull=True, typ='saldovortrag',
        ).exists()

    def _hat_steuerpflichtige_mietvertraege(self) -> bool:
        from apps.personen.models import Mietvertrag
        return Mietvertrag.objects.filter(
            einheit__objekt=self, umsatzsteuer_option=True,
        ).exists()

    def _hat_mietvertraege_oder_mieterkonten(self) -> bool:
        from apps.personen.models import Mietvertrag
        from apps.konten.models import Personenkonto
        return (
            Mietvertrag.objects.filter(einheit__objekt=self).exists()
            or Personenkonto.objects.filter(objekt=self, debitor_typ='mieter').exists()
        )


class Eingang(models.Model):
    id          = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt      = models.ForeignKey(Objekt, on_delete=models.CASCADE, related_name='eingaenge')
    bezeichnung = models.CharField(max_length=255)
    strasse     = models.CharField(max_length=255)
    plz         = models.CharField(max_length=10)
    ort         = models.CharField(max_length=100)

    class Meta:
        verbose_name        = 'Eingang'
        verbose_name_plural = 'Eingänge'
        ordering            = ['bezeichnung']

    def __str__(self):
        return f"{self.bezeichnung} ({self.objekt.bezeichnung})"


class Bankkonto(models.Model):
    KONTO_TYP_CHOICES = [
        ('bewirtschaftung', 'Bewirtschaftung'),
        ('ruecklage', 'Rücklage'),
    ]

    id           = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt       = models.ForeignKey(Objekt, on_delete=models.CASCADE, related_name='bankkonten')
    konto_typ    = models.CharField(max_length=20, choices=KONTO_TYP_CHOICES)
    bezeichnung  = models.CharField(max_length=255)
    iban         = models.CharField(max_length=34, blank=True)
    bic          = models.CharField(max_length=11, blank=True)
    kontoinhaber = models.CharField(max_length=255, blank=True)
    reihenfolge      = models.PositiveIntegerField(default=1)
    aktiv            = models.BooleanField(default=True)
    zahlungsverkehr  = models.BooleanField(
        default=False,
        verbose_name='Zahlungsverkehrskonto',
        help_text='Standardkonto für ausgehende Zahlungen (SEPA pain.001)',
    )

    class Meta:
        verbose_name        = 'Bankkonto'
        verbose_name_plural = 'Bankkonten'
        ordering            = ['reihenfolge', 'bezeichnung']

    def save(self, *args, **kwargs):
        if self.zahlungsverkehr:
            Bankkonto.objects.filter(
                objekt=self.objekt, zahlungsverkehr=True
            ).exclude(pk=self.pk).update(zahlungsverkehr=False)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.bezeichnung} ({self.iban})"


class Einheit(models.Model):
    EINHEIT_TYP_CHOICES = [
        ('Wohnung', 'Wohnung'),
        ('Gewerbe', 'Gewerbe'),
        ('Stellplatz', 'Stellplatz'),
        ('Sonstiges', 'Sonstiges'),
    ]
    UMSATZSTEUER_CHOICES = [
        ('brutto', 'Brutto'),
        ('netto', 'Netto'),
    ]

    id             = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt         = models.ForeignKey(Objekt, on_delete=models.CASCADE, related_name='einheiten')
    eingang        = models.ForeignKey(Eingang, on_delete=models.SET_NULL, null=True, blank=True, related_name='einheiten')
    flaechennummer = models.CharField(max_length=20, blank=True)
    einheit_nr     = models.CharField(max_length=20)
    einheit_typ    = models.CharField(max_length=20, choices=EINHEIT_TYP_CHOICES)
    lage           = models.CharField(max_length=255)
    umsatzsteuer_abrechnungsart = models.CharField(max_length=10, choices=UMSATZSTEUER_CHOICES, null=True, blank=True)

    class Meta:
        verbose_name        = 'Einheit'
        verbose_name_plural = 'Einheiten'
        ordering            = ['flaechennummer']

    def __str__(self):
        return f"{self.einheit_nr} — {self.lage} ({self.objekt.bezeichnung})"


class Verteilerschluessel(models.Model):
    """Verteilerschlüssel-Konfiguration je Objekt (entspricht VerteilerschluesselConfig in Spec)."""

    VS_TYP_CHOICES = [
        ('flaeche',   'Fläche'),
        ('mea',       'MEA'),
        ('kopf',      'Kopf'),
        ('direkt',    'Direkt'),
        ('verbrauch', 'Verbrauch'),
    ]

    id          = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt      = models.ForeignKey(Objekt, on_delete=models.CASCADE, related_name='verteilerschluessel')
    schluessel  = models.CharField(max_length=3, blank=True)   # '001', '010', '030', …
    bezeichnung = models.CharField(max_length=80)
    vs_typ      = models.CharField(max_length=20, choices=VS_TYP_CHOICES, null=True, blank=True)
    aktiv       = models.BooleanField(default=True)

    # Legacy-Felder – bleiben für Abwärtskompatibilität bis vollständige Migration
    schluessel_typ = models.CharField(max_length=20, blank=True, default='')
    einheit        = models.CharField(max_length=20, default='')
    reihenfolge    = models.PositiveIntegerField(default=1)

    class Meta:
        verbose_name        = 'Verteilerschlüssel'
        verbose_name_plural = 'Verteilerschlüssel'
        ordering            = ['objekt', 'schluessel', 'bezeichnung']
        unique_together     = [['objekt', 'bezeichnung']]

    def __str__(self):
        return f"{self.schluessel} {self.bezeichnung} ({self.objekt.bezeichnung})"


class VerteilerschluesselWert(models.Model):
    """Beteiligung einer Einheit an einem Verteilerschlüssel (entspricht VSBeteiligung in Spec)."""

    QUELLE_CHOICES = [
        ('stammdaten', 'Stammdaten'),
        ('manuell',    'Manuell'),
    ]

    id                 = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    schluessel         = models.ForeignKey(Verteilerschluessel, on_delete=models.CASCADE, related_name='werte')
    einheit            = models.ForeignKey(Einheit, on_delete=models.CASCADE, related_name='verteilerschluessel_werte')
    wirtschaftsjahr    = models.IntegerField(default=0)          # 0 = zeitlos (flaeche/mea/kopf)
    beteiligt          = models.BooleanField(default=True)
    wert               = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    einzelwert_einheit = models.CharField(max_length=20, blank=True, default='')
    quelle             = models.CharField(max_length=20, choices=QUELLE_CHOICES, default='stammdaten')

    class Meta:
        verbose_name        = 'Verteilerschlüssel-Wert'
        verbose_name_plural = 'Verteilerschlüssel-Werte'
        ordering            = ['schluessel', 'einheit__einheit_nr']
        unique_together     = [['schluessel', 'einheit', 'wirtschaftsjahr']]

    def __str__(self):
        return f"{self.schluessel.bezeichnung}: {self.einheit.einheit_nr} = {self.wert}"


# ---------------------------------------------------------------------------
# Wirtschaftsjahr — eigenständige Entität je Objekt (Spec v1.0 Kap. 3.1)
# ---------------------------------------------------------------------------

class Wirtschaftsjahr(models.Model):
    STATUS_CHOICES = [
        ('offen',         'Offen'),
        ('abgeschlossen', 'Abgeschlossen'),
    ]

    id            = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt        = models.ForeignKey(Objekt, on_delete=models.CASCADE, related_name='wirtschaftsjahre')
    jahr          = models.IntegerField()
    beginn_monat  = models.IntegerField()
    status        = models.CharField(max_length=20, choices=STATUS_CHOICES, default='offen')
    vorjahr       = models.ForeignKey(
        'self', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='folgejahre',
    )
    eroeffnet_am  = models.DateTimeField(auto_now_add=True)
    eroeffnet_von = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='eroeffnete_wirtschaftsjahre',
    )
    abgeschlossen_am = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name        = 'Wirtschaftsjahr'
        verbose_name_plural = 'Wirtschaftsjahre'
        ordering            = ['objekt', 'jahr']
        constraints = [
            models.UniqueConstraint(fields=['objekt', 'jahr'], name='unique_objekt_wirtschaftsjahr'),
            models.CheckConstraint(check=models.Q(jahr__gte=2000), name='wirtschaftsjahr_min_2000'),
        ]

    @property
    def beginn_datum(self):
        from datetime import date
        return date(self.jahr, self.beginn_monat, 1)

    @property
    def ende_datum(self):
        from datetime import date, timedelta
        return date(self.jahr + 1, self.beginn_monat, 1) - timedelta(days=1)

    def __str__(self):
        return f"WJ {self.jahr} ({self.objekt.bezeichnung}) [{self.status}]"


# ---------------------------------------------------------------------------
# EinheitVerbrauch — Verbrauchswerte je Einheit, WJ und VS-Code (Spec v1.0 Kap. 3.4)
# ---------------------------------------------------------------------------

class EinheitVerbrauch(models.Model):
    QUELLE_CHOICES = [
        ('manuell',        'Manuell'),
        ('heiwako_import', 'HEIWAKO-Import'),
    ]
    VS_CODE_CHOICES = [
        ('140', '140'), ('141', '141'), ('142', '142'),
        ('143', '143'), ('144', '144'), ('145', '145'),
    ]

    id              = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    wirtschaftsjahr = models.ForeignKey(
        Wirtschaftsjahr, on_delete=models.CASCADE, related_name='einheit_verbraeuche',
    )
    einheit         = models.ForeignKey(Einheit, on_delete=models.CASCADE, related_name='verbraeuche')
    vs_code         = models.CharField(max_length=3, choices=VS_CODE_CHOICES)
    wert            = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    einheit_text    = models.CharField(max_length=20, blank=True)
    quelle          = models.CharField(max_length=20, choices=QUELLE_CHOICES, null=True, blank=True)

    class Meta:
        verbose_name        = 'Einheit-Verbrauch'
        verbose_name_plural = 'Einheit-Verbräuche'
        constraints = [
            models.UniqueConstraint(
                fields=['wirtschaftsjahr', 'einheit', 'vs_code'],
                name='unique_einheit_verbrauch',
            ),
            models.CheckConstraint(
                check=models.Q(vs_code__in=['140', '141', '142', '143', '144', '145']),
                name='einheit_verbrauch_valid_vs_code',
            ),
        ]

    def __str__(self):
        return f"VS {self.vs_code}: {self.einheit} WJ {self.wirtschaftsjahr.jahr}"
