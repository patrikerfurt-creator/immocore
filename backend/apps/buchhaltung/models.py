from decimal import Decimal
from uuid import uuid4
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Length
from django.db.models.lookups import GreaterThanOrEqual, LessThan
from apps.objekte.models import Objekt, Einheit, Bankkonto
from apps.konten.models import Konto, Personenkonto, Unterkonto


# ---------------------------------------------------------------------------
# Betriebskostenabrechnung Mieter (Phase 6a): Stammdaten - keine Berechnung, keine Buchung
# ---------------------------------------------------------------------------

class BKKostenart(models.Model):
    """Globale Kostenart der Betriebskostenabrechnung (BetrKV § 2 Nr. 1-17 plus Gewerbe-Zusatzarten). Seed per Migration 0088.

    Kein Konto-Bezug: die Verbindung Konto -> Kostenart liegt je Objekt in ``BKKostenzuordnung`` (bewusst nicht am Konto).
    Logik: ``services/bk_stammdaten_service``.
    """
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    code = models.CharField(max_length=40, unique=True)
    bezeichnung = models.CharField(max_length=120)
    betrkv_nr = models.PositiveSmallIntegerField(null=True, blank=True, help_text='Nummer in § 2 BetrKV (1-17); leer bei Gewerbe-Zusatzarten.')
    wohnraum_zulaessig = models.BooleanField(default=True, help_text='False: nur bei Gewerbe umlegbar (Gewerbe-Zusatzart).')
    gewerbe_zusatz = models.BooleanField(default=False, help_text='Nicht in § 2 BetrKV; nur bei Gewerbe und nur, wenn im Vertrag vereinbart.')
    heizkosten = models.BooleanField(default=False, help_text='Heiz-/Warmwasserkosten (HeizkostenV; in Phase 6 nur als fertige Beträge vom Messdienst).')
    haushaltsnah_35a = models.BooleanField(default=False, help_text='Vorbelegung für den Ausweis haushaltsnaher Leistungen (§ 35a EStG); steuerlich nicht verbindlich.')
    aktiv = models.BooleanField(default=True)
    sortierung = models.PositiveSmallIntegerField(default=0)
    hinweis = models.TextField(blank=True, help_text='Fachlicher Hinweis zur Umlagefähigkeit (Anzeige).')

    class Meta:
        verbose_name        = 'BK-Kostenart'
        verbose_name_plural = 'BK-Kostenarten'
        ordering            = ['sortierung', 'code']
        constraints = [
            models.CheckConstraint(
                condition=Q(betrkv_nr__isnull=True) | (Q(betrkv_nr__gte=1) & Q(betrkv_nr__lte=17)),
                name='ck_bk_kostenart_betrkv_nr',
            ),
        ]

    def __str__(self):
        return f"{self.betrkv_nr or '-'} {self.bezeichnung}"


class BKKostenzuordnung(models.Model):
    """Zuordnung eines Kostenkontos (je Objekt) zu einer BK-Kostenart mit Verteilerschlüssel und Schlüsselart.

    Nur ZH/SEV. ``kontonummer`` ist (wie im Kontenrahmen üblich) die Kontonummer als Text, nicht der jahresgebundene
    ``Konto``-Datensatz: die Zuordnung gilt für alle Wirtschaftsjahre des Objekts ab ``gueltig_ab``. Der Verteilerschlüssel
    ist bewusst NICHT der Konto-Schlüssel (im Musterkontenrahmen Miete überall 010 = MEA). ``verteilerschluessel`` NULL =
    noch nicht gewählt (Hindernis, in 6b blockierend). Verteilerschlüssel gelöscht -> Verweis wird NULL (dann Hindernis).
    Validierung/Vorbelegung: ``services/bk_stammdaten_service``.
    """
    SCHLUESSEL_ART_CHOICES = [
        ('flaeche',   'Wohn-/Nutzfläche'),
        ('einheiten', 'Je Einheit (gleiche Anteile)'),
        ('personen',  'Personenzahl (Personentage)'),
        ('mea',       'Miteigentumsanteile'),
        ('direkt',    'Direkte Zuordnung'),
        ('verbrauch', 'Verbrauch'),
        ('extern',    'Extern (fertige Beträge vom Messdienst)'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='bk_kostenzuordnungen')
    kontonummer = models.CharField(max_length=6)
    kostenart = models.ForeignKey(BKKostenart, on_delete=models.PROTECT, related_name='zuordnungen')
    verteilerschluessel = models.ForeignKey(
        'objekte.Verteilerschluessel', on_delete=models.SET_NULL, null=True, blank=True, related_name='bk_kostenzuordnungen',
    )
    schluessel_art = models.CharField(max_length=10, choices=SCHLUESSEL_ART_CHOICES, default='flaeche')
    gueltig_ab = models.DateField()
    umlegen = models.BooleanField(default=True, help_text='False: Kosten dieses Kontos werden nicht auf Mieter umgelegt (Vermieteranteil).')
    bemerkung = models.TextField(blank=True)
    erstellt_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    erstellt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = 'BK-Kostenzuordnung'
        verbose_name_plural = 'BK-Kostenzuordnungen'
        ordering            = ['objekt_id', 'kontonummer', 'gueltig_ab']
        constraints = [
            models.UniqueConstraint(fields=['objekt', 'kontonummer', 'gueltig_ab'], name='uniq_bk_kostenzuordnung'),
            models.CheckConstraint(
                condition=Q(schluessel_art__in=['flaeche', 'einheiten', 'personen', 'mea', 'direkt', 'verbrauch', 'extern']),
                name='ck_bk_kostenzuordnung_schluessel_art',
            ),
        ]

    def clean(self):
        super().clean()
        if not (self.objekt_id and self.kostenart_id):
            return
        from apps.buchhaltung.services.bk_stammdaten_service import pruefe_zuordnung
        pruefe_zuordnung(self.objekt, self.kontonummer, self.kostenart, self.verteilerschluessel, self.schluessel_art)

    def __str__(self):
        return f"{self.objekt_id} {self.kontonummer} -> {self.kostenart_id} ({self.schluessel_art}) ab {self.gueltig_ab}"


# ---------------------------------------------------------------------------
# Buchungsart (BA) — zentrales Steuerungsattribut für alle Buchungen
# ---------------------------------------------------------------------------

class Buchungsart(models.Model):
    EINZELABRECHNUNG_CHOICES = [
        ('ja', 'Ja'),
        ('nein', 'Nein'),
        ('anteilig', 'Anteilig'),
    ]
    UMLAGE_CHOICES = [
        ('pflicht', 'Pflicht'),
        ('optional', 'Optional'),
        ('gesperrt', 'Gesperrt'),
    ]

    nr = models.CharField(max_length=3, unique=True)
    kuerzel = models.CharField(max_length=12)
    bezeichnung = models.CharField(max_length=120)
    einzelabrechnung = models.CharField(
        max_length=12, choices=EINZELABRECHNUNG_CHOICES, default='nein'
    )
    gesamtabrechnung = models.BooleanField(default=False)
    ruecklagen_relevant = models.BooleanField(default=False)
    umlage = models.CharField(
        max_length=12, choices=UMLAGE_CHOICES, default='gesperrt'
    )
    beleg_pflicht = models.BooleanField(default=True)
    beschluss_pflicht = models.BooleanField(default=False)
    vier_augen_schwelle = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    sperre_nach_jahresabschluss = models.BooleanField(default=True)
    system_buchungsart = models.BooleanField(
        default=False,
        help_text='Nur durch System-Prozesse erzeugbar, nicht manuell wählbar',
    )
    default_konto_soll_pattern = models.CharField(max_length=20, blank=True)
    default_konto_haben_pattern = models.CharField(max_length=20, blank=True)
    aktiv = models.BooleanField(default=True)
    # Hausgeld-Nebenbuch-Erweiterungen (Kap. 6.1)
    BANKKONTO_TYP_CHOICES = [
        ('bewirtschaftung',      'Bewirtschaftungskonto'),
        ('ruecklage_nach_index', 'Rücklage nach Konto-Index'),
        ('frei',                 'Frei konfigurierbar'),
    ]
    tilgungs_prioritaet     = models.IntegerField(null=True, blank=True,
        help_text='Kleinere Zahl = höhere Priorität. NULL = keine Tilgungs-Priorisierung.')
    erloeskonto_default_nr  = models.CharField(max_length=10, blank=True,
        verbose_name='Standard-Erlöskonto (Kontonummer)',
        help_text='Kontonummer des Erlöskontos (z.B. 41900). Wird beim Sollstellungslauf aufgelöst.')
    bankkonto_typ           = models.CharField(max_length=25, choices=BANKKONTO_TYP_CHOICES,
        null=True, blank=True,
        help_text='Routing-Hinweis für den Lastschriftlauf.')
    BUCHUNGSTYP_CHOICES = [
        ('sachkonto',    'Sachkontenbuchung'),
        ('personenkonto','Personenkontobuchung'),
        ('kreditor',     'Kreditorenbuchung'),
    ]
    buchungstyp = models.CharField(
        max_length=20, choices=BUCHUNGSTYP_CHOICES,
        null=True, blank=True,
        help_text='Buchungstyp für den Dialogbuchhaltung-Filter. Leer = nicht in der Dialogbuchhaltung wählbar.',
    )
    RICHTUNG_CHOICES = [
        ('eingang', 'Eingang (Bank → Gegenkonto)'),
        ('abgang',  'Abgang (Gegenkonto → Bank)'),
    ]
    richtung = models.CharField(
        max_length=10, choices=RICHTUNG_CHOICES,
        null=True, blank=True,
        help_text='Bestimmt die Buchungsrichtung in der Dialogbuchhaltung automatisch. '
                  'Gegenkonto ist je Buchungstyp das Personenkonto bzw. das '
                  'Kreditorkonto. "abgang" = Gegenkonto im Soll, Bank im Haben.',
    )

    class Meta:
        verbose_name = 'Buchungsart'
        verbose_name_plural = 'Buchungsarten'
        ordering = ['nr']

    def __str__(self):
        return f"{self.nr} {self.kuerzel} — {self.bezeichnung}"


# ---------------------------------------------------------------------------
# Buchung — doppelte Buchführung, erweitert um BA-Steuerung
# ---------------------------------------------------------------------------

class BuchungQuerySet(models.QuerySet):
    """``bulk_create`` umgeht ``Buchung.save`` — die USt-Zeitraumsperre (Stufe 5a-2) und das Netz des Vorsteuer-Jahresausgleichs
    (Stufe 5c-4b) gelten hier ebenfalls.

    (Im Code wird Buchung nirgends per bulk_create angelegt; die Pruefungen halten den Pfad trotzdem dicht.)
    """

    def bulk_create(self, objs, *args, **kwargs):
        from apps.buchhaltung.services.ust_voranmeldung_sperre_service import (
            pruefe_ust_zeitraum_offen, pruefe_vorsteuerbuchung_nicht_im_ausgleichsjahr,
        )
        from apps.buchhaltung.services.miet_kaution_sperre_service import pruefe_kautionskonto_neuanlage
        objs = list(objs)
        for buchung in objs:
            pruefe_ust_zeitraum_offen(buchung)
            pruefe_vorsteuerbuchung_nicht_im_ausgleichsjahr(buchung)      # frueher Return ohne steuer_kz 'vorsteuer' (keine Abfrage)
            pruefe_kautionskonto_neuanlage(buchung)                       # Netz Mietkaution (Stufe 4f-8a)
        return super().bulk_create(objs, *args, **kwargs)


class Buchung(models.Model):
    STATUS_CHOICES = [
        ('entwurf', 'Entwurf'),
        ('festgeschrieben', 'Festgeschrieben'),
        ('storniert', 'Storniert'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='buchungen')
    buchungsart = models.ForeignKey(
        Buchungsart, on_delete=models.PROTECT,
        null=True, blank=True, related_name='buchungen'
    )
    betrag = models.DecimalField(max_digits=12, decimal_places=2)
    # Hauptbuch-Sachkonten (nullable bei Sammelbuchungen/Unterkonten-Buchungen)
    soll_konto = models.ForeignKey(
        Konto, on_delete=models.PROTECT, null=True, blank=True,
        related_name='soll_buchungen'
    )
    haben_konto = models.ForeignKey(
        Konto, on_delete=models.PROTECT, null=True, blank=True,
        related_name='haben_buchungen'
    )
    # Nebenbuch: Unterkonto auf Soll-Seite (z.B. 0001.900 an 41900)
    soll_unterkonto = models.ForeignKey(
        Unterkonto, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='soll_buchungen'
    )
    # Nebenbuch: Unterkonto allgemein (rückwärtskompatibel)
    unterkonto = models.ForeignKey(
        Unterkonto, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='buchungen'
    )
    personenkonto = models.ForeignKey(
        Personenkonto, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='hauptbuchungen'
    )
    kreditor = models.ForeignKey(
        'rechnungen.Kreditor', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='buchungen'
    )
    # Sammelbuchung-Struktur: parent=None → Gesamtbuchung, parent gesetzt → Teilbuchung
    parent_buchung = models.ForeignKey(
        'self', on_delete=models.CASCADE, null=True, blank=True,
        related_name='teilbuchungen'
    )
    belegnr = models.CharField(max_length=50, blank=True)
    buchungsdatum = models.DateField()
    belegdatum = models.DateField(null=True, blank=True)
    wertstellungsdatum = models.DateField(null=True, blank=True)
    buchungstext = models.TextField(blank=True)
    verwendungszweck = models.TextField(blank=True)
    wirtschaftsjahr_nr = models.IntegerField(null=True, blank=True)
    wirtschaftsjahr = models.ForeignKey(
        'objekte.Wirtschaftsjahr', on_delete=models.PROTECT,
        null=True, blank=True, related_name='buchungen_wj',
    )
    kostenstelle = models.CharField(max_length=20, blank=True)
    beleg_referenz = models.CharField(max_length=255, blank=True)
    storno_von = models.ForeignKey(
        'self', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='stornobuchungen'
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='entwurf')
    stapel = models.ForeignKey(
        'Buchungsstapel', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='buchungen'
    )
    # Miet-Sollstellung (Stufe 3, ZH/SEV): additiv und nullable. Die WEG-Engine
    # schreibt diese Felder nie; sie bleiben dort None bzw. ''.
    miet_sollstellung = models.ForeignKey(
        'MietSollstellung', on_delete=models.PROTECT,
        null=True, blank=True, related_name='buchungen',
        help_text='Gesetzt bei Buchungen, die aus einer Miet-Sollstellung entstehen '
                  '(inkl. Storno-Gegenbuchung).',
    )
    # Miet-Zahlung (Stufe 4): Kopf-, Teil-, Verrechnungs- und Stornobuchungen einer
    # MietZahlung. Bleibt von miet_sollstellung getrennt, damit der Storno einer
    # Sollstellung nie Zahlungsbuchungen mitdreht.
    miet_zahlung = models.ForeignKey(
        'MietZahlung', on_delete=models.PROTECT,
        null=True, blank=True, related_name='buchungen',
        help_text='Gesetzt bei Buchungen, die aus einer Mietzahlung entstehen '
                  '(Kopf, Teilbuchungen, Verrechnung, Storno).',
    )
    ust_satz = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text='Umsatzsteuersatz der Buchung in Prozent; leer = keine USt-Relevanz erfasst.',
    )
    steuer_kz = models.CharField(
        max_length=20, blank=True, default='',
        help_text="Steuerschlüssel: '' (keiner), 'ust_pflichtig', 'ust_frei_4_12', "
                  "'nicht_steuerbar' (Nebenforderungen Mieter: Mahngebühr, Verzugszinsen, Rücklastschriftgebühr; "
                  "ust_satz leer), 'vorsteuer' (1576-Bein einer Eingangsrechnung, Stufe 5b; eingangsrechnung gesetzt).",
    )
    # USt-Voranmeldung (Stufe 5a-2): gesetzt nur bei den Verrechnungsbuchungen (und deren Storno-Gegenbuchungen)
    # einer verbuchten Voranmeldung. Solche Buchungen zaehlen nicht in die Auswertung des Zeitraums und sind
    # von der Zeitraumsperre ausgenommen; manuell aendern/stornieren kann man sie nicht.
    ust_voranmeldung = models.ForeignKey(
        'UStVoranmeldung', on_delete=models.PROTECT,
        null=True, blank=True, related_name='verrechnungsbuchungen',
        help_text='Gesetzt bei den Verrechnungsbuchungen einer USt-Voranmeldung (inkl. Storno-Gegenbuchung).',
    )
    # Vorsteuer ZH/SEV (Stufe 5b-1a): gesetzt auf allen Buchungen der Phasen 1 und 2 einer Eingangsrechnung mit
    # vorsteuer_kz='voll' (auch Skonto-Korrektur). Das 1576-Bein traegt zusaetzlich steuer_kz='vorsteuer' + ust_satz.
    # Altbestand, WEG und Rechnungen ohne Vorsteuer: immer leer.
    eingangsrechnung = models.ForeignKey(
        'rechnungen.Rechnung', on_delete=models.PROTECT,
        null=True, blank=True, related_name='buchungen_vorsteuer',
        help_text='Gesetzt bei den Buchungen einer Eingangsrechnung mit Vorsteuerabzug (Stufe 5b).',
    )
    # Jahresausgleich der Vorsteuer-Aufteilung (Stufe 5c-4): gesetzt NUR auf den Berichtigungsbeinen (1576 <-> Aufwandskonto)
    # eines verbuchten Jahresausgleichs und deren Storno-Gegenbuchungen. Dann ist eingangsrechnung immer leer (exklusiv).
    vorsteuer_ausgleich = models.ForeignKey(
        'VorsteuerAusgleich', on_delete=models.PROTECT,
        null=True, blank=True, related_name='buchungen',
        help_text='Gesetzt bei den Berichtigungsbuchungen eines Vorsteuer-Jahresausgleichs (Stufe 5c-4, inkl. Storno).',
    )
    # Mietkaution ZH/SEV (Stufe 4f-8a): gesetzt auf allen Buchungen, die das Treuhandkonto 1650 einer Mietkaution bebuchen
    # (Eingang, Eroeffnung, deren Storno-Gegenbuchungen). 1650-Buchungen tragen NIE ein Personenkonto-Bein.
    miet_kaution_bewegung = models.ForeignKey(
        'MietKautionBewegung', on_delete=models.PROTECT,
        null=True, blank=True, related_name='buchungen',
        help_text='Gesetzt bei den Buchungen einer Mietkaution-Bewegung (Konto 1650, inkl. Storno-Gegenbuchung).',
    )
    erstellt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='buchungen'
    )
    erstellt_am = models.DateTimeField(auto_now_add=True)

    objects = BuchungQuerySet.as_manager()

    class Meta:
        verbose_name = 'Buchung'
        verbose_name_plural = 'Buchungen'
        ordering = ['-buchungsdatum', '-erstellt_am']
        constraints = [
            # Der Steuerschluessel 'vorsteuer' gibt es nur an Buchungen einer Eingangsrechnung (Stufe 5b) ODER eines
            # Vorsteuer-Jahresausgleichs (Stufe 5c-4; loest ``ck_buchung_vorsteuer_mit_rechnung`` ab). NULL-Semantik:
            # ``steuer_kz`` ist NOT NULL (blank, default ''), die FK-Teile sind IS (NOT) NULL-Pruefungen — jeder Teilausdruck ist
            # zweiwertig, der Check kann also nie ueber ein NULL-Ergebnis „bestehen“.
            models.CheckConstraint(
                condition=(~models.Q(steuer_kz='vorsteuer') | models.Q(eingangsrechnung__isnull=False)
                           | models.Q(vorsteuer_ausgleich__isnull=False)),
                name='ck_buchung_vorsteuer_herkunft',
            ),
            # Rechnung und Ausgleich schliessen sich aus.
            models.CheckConstraint(
                condition=models.Q(eingangsrechnung__isnull=True) | models.Q(vorsteuer_ausgleich__isnull=True),
                name='ck_buchung_vorsteuer_herkunft_exklusiv',
            ),
            # Ein Ausgleichsbein ist immer ein Vorsteuerbein mit Steuersatz.
            models.CheckConstraint(
                condition=(models.Q(vorsteuer_ausgleich__isnull=True)
                           | (models.Q(steuer_kz='vorsteuer') & models.Q(ust_satz__isnull=False))),
                name='ck_buchung_ausgleich_ist_vorsteuer',
            ),
        ]

    def save(self, *args, **kwargs):
        felder = ('soll_konto', 'haben_konto')
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            felder = tuple(f for f in felder if f in update_fields)
        self._konten_ins_buchungsjahr(felder)
        # GoBD-/Steuer-Sperre (Stufe 5a-2, E5): expliziter Service-Aufruf (kein Signal) an der einzigen Stelle,
        # die jeder Erzeugungspfad (create/save) durchlaeuft; die Logik liegt im Service.
        if self._state.adding or self.status == 'entwurf':
            from apps.buchhaltung.services.ust_voranmeldung_sperre_service import pruefe_ust_zeitraum_offen
            pruefe_ust_zeitraum_offen(self)
        # Zweites Netz des Vorsteuer-Jahresausgleichs (Stufe 5c-4b): Neuanlage einer Vorsteuer-Buchung einer 'anteilig'-Rechnung
        # im Jahr eines verbuchten Ausgleichs (Service-Guards sind primaer; bei Quote 0 gibt es kein 1576-Bein -> Luecke).
        if self._state.adding:
            from apps.buchhaltung.services.ust_voranmeldung_sperre_service import pruefe_vorsteuerbuchung_nicht_im_ausgleichsjahr
            pruefe_vorsteuerbuchung_nicht_im_ausgleichsjahr(self)
            # Netz Mietkaution (Stufe 4f-8a): Konto 1650 in ZH/SEV nur mit Kaution-Bewegung (auch die Storno-Gegenbuchungen).
            from apps.buchhaltung.services.miet_kaution_sperre_service import pruefe_kautionskonto_neuanlage
            pruefe_kautionskonto_neuanlage(self)
        else:
            # Bestehende Buchung: ein Konto-Bein darf nicht NEU auf 1650 (ZH/SEV) umgehaengt werden (QuerySet.update bleibt Luecke).
            from apps.buchhaltung.services.miet_kaution_sperre_service import pruefe_kautionskonto_aenderung
            pruefe_kautionskonto_aenderung(self, update_fields)
        super().save(*args, **kwargs)

    def _konten_ins_buchungsjahr(self, felder=('soll_konto', 'haben_konto')):
        """
        Konto-FKs in das Jahr des Buchungsdatums auflösen.

        Konten sind jahresgebunden — dieselbe Kontonummer existiert je WJ als
        eigener Datensatz. Wer einen Konto-Verweis aus einem anderen Jahr
        durchreicht (Kontenplan-Auswahl im Frontend, gespeicherte Match-Regeln,
        Vorjahres-Vorlagen), hängt die Buchung an das Kontoblatt des falschen
        Jahres. Die Buchung ist dann im Journal unauffällig, fehlt aber in
        jahresbezogenen Auswertungen — z. B. ein Saldovortrag auf 09911, der
        im Rücklagen-Ausweis nicht ankommt.

        Maßgeblich ist das Buchungsdatum, nicht der wirtschaftsjahr-FK: so
        halten es konto_im_jahr() selbst und die Aufrufer in eBanking,
        SEPA-Lastschrift, Zahlungszuordnung und Kreditor-Vortrag. Damit
        landen beide Beine im selben Kontenrahmen, auch wenn der WJ-FK
        abweicht (siehe test_kreditorkonto_folgt_dem_jahr_der_gegenseite).

        Einzelne Services taten das schon punktuell; hier gilt es für jeden
        Schreibpfad. Existiert im Zieljahr kein gleichnamiges Konto, bleibt
        der bisherige Verweis stehen (besser als keiner).
        """
        if self.buchungsdatum is None:
            return
        from apps.konten.services import konto_im_jahr
        jahr = self.buchungsdatum.year
        for feld in felder:
            if getattr(self, f'{feld}_id') is None:
                continue
            konto = getattr(self, feld)
            if konto.wirtschaftsjahr_id is None or konto.wirtschaftsjahr.jahr == jahr:
                continue
            setattr(self, feld, konto_im_jahr(konto, jahr))

    def __str__(self):
        ba = f" [{self.buchungsart.kuerzel}]" if self.buchungsart else ''
        return f"{self.buchungsdatum} | {self.betrag} €{ba} | {self.status}"


# ---------------------------------------------------------------------------
# Buchungsstapel — sammelt Entwurfs-Buchungen vor dem Ausbuchen
# ---------------------------------------------------------------------------

class Buchungsstapel(models.Model):
    STATUS_CHOICES = [
        ('offen', 'Offen'),
        ('ausgebucht', 'Ausgebucht'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='buchungsstapel')
    bezeichnung = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='offen')
    erstellt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='buchungsstapel'
    )
    erstellt_am = models.DateTimeField(auto_now_add=True)
    ausgebucht_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='ausgebuchte_stapel'
    )
    ausgebucht_am = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Buchungsstapel'
        verbose_name_plural = 'Buchungsstapel'
        ordering = ['-erstellt_am']

    def __str__(self):
        return f"Stapel {self.erstellt_am.strftime('%d.%m.%Y %H:%M')} — {self.objekt.bezeichnung} [{self.status}]"


# ---------------------------------------------------------------------------
# Offener Posten — entsteht bei Sollstellung, reduziert bei Zahlung
# ---------------------------------------------------------------------------

class OffenerPosten(models.Model):
    STATUS_CHOICES = [
        ('offen', 'Offen'),
        ('teilverrechnet', 'Teilverrechnet'),
        ('verrechnet', 'Verrechnet'),
        ('storniert', 'Storniert'),
        ('forderungsfall', 'Forderungsfall'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    buchung = models.OneToOneField(
        Buchung, on_delete=models.PROTECT, related_name='offener_posten'
    )
    personenkonto = models.ForeignKey(
        Personenkonto, on_delete=models.PROTECT, related_name='offene_posten'
    )
    betrag_ursprung = models.DecimalField(max_digits=12, decimal_places=2)
    betrag_offen = models.DecimalField(max_digits=12, decimal_places=2)
    faellig_ab = models.DateField()
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default='offen'
    )
    mahnstufe = models.IntegerField(default=0)
    mahnsperre_bis = models.DateField(null=True, blank=True)

    class Meta:
        verbose_name = 'Offener Posten'
        verbose_name_plural = 'Offene Posten'
        ordering = ['faellig_ab']

    def __str__(self):
        return (
            f"OP {self.personenkonto} | "
            f"{self.betrag_offen} € offen | {self.status}"
        )


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# E-Banking — CAMT-Import-Einstellungen + Kontoumsätze
# ---------------------------------------------------------------------------

class CamtImportEinstellung(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(
        'objekte.Objekt', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='camt_einstellungen',
        help_text='Fallback-Objekt wenn die Empfänger-IBAN keinem Bankkonto zugeordnet werden kann.',
    )
    import_ordner = models.CharField(max_length=500, blank=True)
    archiv_ordner = models.CharField(max_length=500, blank=True)
    fehler_ordner = models.CharField(max_length=500, blank=True)
    poll_intervall_sek = models.IntegerField(default=30)
    datei_muster = models.CharField(
        max_length=200, default='*.xml,*.camt'
    )
    aktiv = models.BooleanField(default=True)
    zuletzt_geprueft_am = models.DateTimeField(null=True, blank=True)
    letzter_import_am = models.DateTimeField(null=True, blank=True)
    letzter_import_datei = models.CharField(max_length=500, blank=True)

    class Meta:
        verbose_name = 'CAMT-Import-Einstellung'
        verbose_name_plural = 'CAMT-Import-Einstellungen'

    def __str__(self):
        return 'CAMT-Import-Einstellung (global)'


class CamtImportLog(models.Model):
    TYP_CHOICES = [
        ('camt053', 'camt.053 (Kontoauszug)'),
        ('camt054', 'camt.054 (R-Transactions / Rücklastschriften)'),
    ]
    STATUS_CHOICES = [
        ('ok',                      'OK'),
        ('pending_mahnwesen_spec',  'Ausstehend (Mahnwesen-Spec)'),
        ('miet_hinweise',           'Mieter-Rücklastschrift-Hinweise angelegt'),
        ('fehler',                  'Fehler'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    einstellung = models.ForeignKey(
        'CamtImportEinstellung', on_delete=models.CASCADE,
        related_name='logs', null=True, blank=True
    )
    zeitpunkt = models.DateTimeField(auto_now_add=True)
    import_ordner = models.CharField(max_length=500, blank=True)
    anzahl_dateien = models.IntegerField(default=0)
    anzahl_importiert = models.IntegerField(default=0)
    anzahl_duplikate = models.IntegerField(default=0)
    anzahl_erkannt = models.IntegerField(default=0)
    anzahl_fehler = models.IntegerField(default=0)
    fehler_details = models.JSONField(default=list, blank=True)
    typ = models.CharField(max_length=8, choices=TYP_CHOICES, default='camt053')
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='ok')
    notiz = models.TextField(blank=True)

    class Meta:
        verbose_name = 'CAMT-Import-Log'
        verbose_name_plural = 'CAMT-Import-Logs'
        ordering = ['-zeitpunkt']

    def __str__(self):
        return f"CAMT-Import {self.zeitpunkt:%d.%m.%Y %H:%M} — {self.anzahl_importiert} importiert, {self.anzahl_fehler} Fehler"


class ImportOrdnerEinstellung(models.Model):
    BEREICH_CHOICES = [
        ('rechnungen', 'Rechnungen'),
        ('dokumente', 'Dokumente'),
        ('mails', 'Mails (Posteingang)'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    bereich = models.CharField(max_length=50, choices=BEREICH_CHOICES, unique=True)
    import_ordner = models.CharField(max_length=500, blank=True)
    archiv_ordner = models.CharField(max_length=500, blank=True)
    fehler_ordner = models.CharField(max_length=500, blank=True)
    aktiv = models.BooleanField(default=True)

    class Meta:
        verbose_name = 'Import-Ordner-Einstellung'
        verbose_name_plural = 'Import-Ordner-Einstellungen'

    def __str__(self):
        return f"{self.get_bereich_display()}-Import (global)"


class BankMatchRegel(models.Model):
    """Lernlogik-Tabelle: (bankkonto, kontrahent_iban, verwendungszweck_hash) → gegenkonto."""
    STATUS_CHOICES = [
        ('aktiv',    'Aktiv'),
        ('veraltet', 'Veraltet'),
    ]
    ERSTELLT_AUS_CHOICES = [
        ('bestaetigung', 'Bestätigung'),
        ('korrektur',    'Korrektur'),
        ('manuell',      'Manuell'),
    ]

    id                    = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    bankkonto             = models.ForeignKey(
        Bankkonto, on_delete=models.CASCADE, related_name='match_regeln'
    )
    kontrahent_iban       = models.CharField(max_length=34)
    verwendungszweck_hash = models.CharField(max_length=64)
    gegenkonto            = models.ForeignKey(
        Konto, on_delete=models.PROTECT, related_name='bank_match_regeln'
    )
    kreditor              = models.ForeignKey(
        'personen.Person', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='bank_match_regeln'
    )
    eigentumsverhaeltnis  = models.ForeignKey(
        'personen.EigentumsVerhaeltnis', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='bank_match_regeln'
    )
    status                = models.CharField(max_length=10, choices=STATUS_CHOICES, default='aktiv')
    erstellt_aus          = models.CharField(max_length=15, choices=ERSTELLT_AUS_CHOICES)
    trefferzahl           = models.IntegerField(default=0)
    letzte_anwendung      = models.DateTimeField(null=True, blank=True)
    erstellt_am           = models.DateTimeField(auto_now_add=True)
    erstellt_von          = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='erstellte_bank_match_regeln'
    )

    class Meta:
        verbose_name        = 'Bank-Match-Regel'
        verbose_name_plural = 'Bank-Match-Regeln'
        ordering            = ['-trefferzahl', '-letzte_anwendung']
        constraints = [
            models.UniqueConstraint(
                fields=['bankkonto', 'kontrahent_iban', 'verwendungszweck_hash'],
                condition=Q(status='aktiv'),
                name='unique_aktive_bankregel',
            ),
        ]

    def __str__(self):
        return (
            f"Regel [{self.status}] {self.bankkonto} "
            f"IBAN={self.kontrahent_iban} → {self.gegenkonto} "
            f"(Treffer: {self.trefferzahl})"
        )


class Kontoumsatz(models.Model):
    STATUS_CHOICES = [
        ('importiert',  'Importiert'),
        ('erkannt',     'Erkannt (eindeutig, Konfidenz 1.0)'),
        ('vorschlag',   'Vorschlag (Konfidenz 0.5–<1.0)'),
        ('unklar',      'Unklar (keine Erkennung)'),
        ('verbucht',    'Verbucht (Hauptbuch)'),
        ('storniert',   'Storniert (GoBD)'),
        # Legacy-Werte — bleiben für Rückwärtskompatibilität
        ('manuell',     'Manuell zugeordnet (Legacy)'),
        ('gebucht',     'Gebucht (Legacy)'),
        ('ignoriert',   'Ignoriert'),
        ('unbekannt',   'Unbekannt (kein Objekt)'),
    ]
    ERKENNUNGS_QUELLE_CHOICES = [
        ('e2e_id',           'EndToEndId-Match (Nebenbuch)'),
        ('iban_ev',          'IBAN-Match auf EigentumsVerhältnis'),
        ('bank_match_regel', 'BankMatchRegel'),
        ('iban_kreditor',    'IBAN-Match auf Kreditor'),
        ('ki',               'KI-Vorschlag'),
        ('keine',            'Keine Erkennung'),
        # Altlücke (Stufe 4b E2): von der Pipeline längst gesetzt, bisher ohne Choice
        ('iban_ev_abweichend', 'IBAN-Match auf Eigentümer, Betrag weicht ab'),
        ('sammellastschrift',  'Sammellastschrift (Betrag = Lauf-Summe)'),
        ('sammelueberweisung', 'Sammelüberweisung (Ausgang)'),
        ('wkz_bankabgang',     'WKZ-Lastschrift-Bankabgang'),
        ('kreditor_op_nr',     'Kreditor-OP-/Rechnungsnummer'),
        ('zahllauf_clearing',  'Zahllauf-Clearing 13600'),
        # Mieter-Erkennung (Stufe 4b): immer nur Vorschlag, nie automatische Buchung
        ('miet_referenz',      'Mieter: Referenz (OPOS-/Vertragsnummer)'),
        ('miet_iban',          'Mieter: IBAN/Betrag'),
        ('miet_mehrdeutig',    'Mieter: mehrdeutig'),
        ('miet_ls_einzel',     'Mieter: Einzelgutschrift einer Lastschrift (13650)'),
        # Mietkaution (Stufe 4f-8b): Stichwort "Kaution" + Mieter-IBAN/Vertragsnr. - NUR Vorschlag, nie vorausgewaehlt, nie gelernt
        ('miet_kaution',       'Mieter: Kaution (Stichwort + IBAN/Vertragsnummer)'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(
        Objekt, on_delete=models.CASCADE, related_name='kontoumsaetze',
        null=True, blank=True
    )
    bankkonto = models.ForeignKey(
        Bankkonto, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='kontoumsaetze'
    )
    sha256_hash = models.CharField(max_length=64, unique=True)
    betrag = models.DecimalField(max_digits=12, decimal_places=2)
    buchungsdatum = models.DateField()
    wertstellungsdatum = models.DateField(null=True, blank=True)
    auftraggeber_name = models.CharField(max_length=255, blank=True)
    auftraggeber_iban = models.CharField(max_length=34, blank=True)
    empfaenger_iban = models.CharField(max_length=34, blank=True)
    verwendungszweck = models.TextField(blank=True)
    end_to_end_id = models.CharField(max_length=35, blank=True)
    status = models.CharField(
        max_length=12, choices=STATUS_CHOICES, default='importiert'
    )
    buchung = models.ForeignKey(
        Buchung, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='kontoumsaetze'
    )
    # E-Banking Erkennungs-Felder (Phase A)
    erkannt_gegenkonto = models.ForeignKey(
        Konto, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='kontoumsatz_gegenkonto'
    )
    erkannt_eigentumsverhaeltnis = models.ForeignKey(
        'personen.EigentumsVerhaeltnis', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='kontoumsaetze_erkannt'
    )
    erkannt_kreditor = models.ForeignKey(
        'personen.Person', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='kontoumsaetze_erkannt'
    )
    # Stufe 4b: vorgeschlagenes Mieterkonto (nur Vorschlag; gebucht wird erst per Bestätigen)
    erkannt_personenkonto = models.ForeignKey(
        'konten.Personenkonto', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='kontoumsaetze_erkannt'
    )
    erkennungs_quelle = models.CharField(
        max_length=20, choices=ERKENNUNGS_QUELLE_CHOICES, blank=True
    )
    erkennungs_konfidenz = models.DecimalField(
        max_digits=3, decimal_places=2, null=True, blank=True
    )
    erkennungs_begruendung = models.TextField(blank=True)
    match_regel = models.ForeignKey(
        BankMatchRegel, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='angewendete_umsaetze'
    )
    verbucht_am = models.DateTimeField(null=True, blank=True)
    verbucht_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='verbuchte_umsaetze'
    )
    notiz = models.TextField(blank=True)
    ki_vorschlag = models.JSONField(null=True, blank=True)
    import_datei = models.CharField(max_length=500, blank=True)
    importiert_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Kontoumsatz'
        verbose_name_plural = 'Kontoumsätze'
        ordering = ['-buchungsdatum', '-importiert_am']
        indexes = [
            models.Index(fields=['bankkonto', 'status'],       name='idx_ku_bankkonto_status'),
            models.Index(fields=['status', 'buchungsdatum'],   name='idx_ku_status_datum'),
        ]

    def __str__(self):
        return (
            f"{self.buchungsdatum} | {self.betrag} € | "
            f"{self.auftraggeber_name} [{self.status}]"
        )


class BankErkennungsLog(models.Model):
    """Audit-Trail: jeder Erkennungsdurchlauf für einen Kontoumsatz."""
    ERKENNUNGS_QUELLE_CHOICES = Kontoumsatz.ERKENNUNGS_QUELLE_CHOICES

    id                   = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    kontoumsatz          = models.ForeignKey(
        Kontoumsatz, on_delete=models.CASCADE, related_name='erkennungs_logs'
    )
    stufe_erreicht       = models.CharField(max_length=3)
    quelle               = models.CharField(max_length=20, choices=ERKENNUNGS_QUELLE_CHOICES, blank=True)
    konfidenz            = models.DecimalField(max_digits=3, decimal_places=2, null=True, blank=True)
    gegenkonto_vorschlag = models.ForeignKey(
        Konto, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='bank_erkennungs_logs'
    )
    regel_treffer        = models.ForeignKey(
        BankMatchRegel, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='erkennungs_logs'
    )
    auto_verbucht        = models.BooleanField(default=False)
    details_json         = models.JSONField(null=True, blank=True)
    erstellt_am          = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = 'Bank-Erkennungs-Log'
        verbose_name_plural = 'Bank-Erkennungs-Logs'
        ordering            = ['-erstellt_am']

    def __str__(self):
        return (
            f"ErkLog {self.kontoumsatz_id} Stufe={self.stufe_erreicht} "
            f"Konf={self.konfidenz}"
        )


# ---------------------------------------------------------------------------
# Mahnwesen
# ---------------------------------------------------------------------------

class Mahnlauf(models.Model):
    TRIGGER_CHOICES = [
        ('automatisch', 'Automatisch'),
        ('manuell', 'Manuell'),
    ]
    STATUS_CHOICES = [
        ('simulation', 'Simulation'),
        ('ausstehend', 'Ausstehend'),
        ('freigegeben', 'Freigegeben'),
        ('ausgefuehrt', 'Ausgeführt'),
        ('fehler', 'Fehler'),
        ('verworfen', 'Verworfen'),
    ]
    QUELLE_WEG = 'weg'
    QUELLE_MIETE = 'miete'
    QUELLE_CHOICES = [
        (QUELLE_WEG, 'WEG (Eigentümer, Offene Posten)'),
        (QUELLE_MIETE, 'Miete (Mieter, Miet-Sollstellungen)'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(
        Objekt, on_delete=models.PROTECT, related_name='mahnlaeufe'
    )
    # Stufe 4d-4: Quelle des Laufs. Bestand = 'weg' (unveraendertes Verhalten). Der Miet-Lauf rechnet mit
    # ``stichtag`` (Pflicht) und friert den freigegebenen Vorschlag samt Pruefsumme je Vertrag in
    # ``vorschlag`` ein (``miet_mahnwesen``); die WEG-Laeufe nutzen beide Felder nicht.
    quelle = models.CharField(max_length=10, choices=QUELLE_CHOICES, default=QUELLE_WEG)
    stichtag = models.DateField(null=True, blank=True)
    vorschlag = models.JSONField(default=dict, blank=True)
    trigger = models.CharField(
        max_length=12, choices=TRIGGER_CHOICES, default='manuell'
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default='simulation'
    )
    ausgefuehrt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='mahnlaeufe'
    )
    erstellt_am = models.DateTimeField(auto_now_add=True)
    freigabe_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='freigegebene_mahnlaeufe'
    )
    freigabe_am = models.DateTimeField(null=True, blank=True)
    anzahl_mahnungen = models.IntegerField(default=0)
    gesamt_gebuehren = models.DecimalField(
        max_digits=12, decimal_places=2, default=0
    )
    gesamt_zinsen = models.DecimalField(
        max_digits=12, decimal_places=2, default=0
    )
    protokoll = models.JSONField(default=list, blank=True)

    class Meta:
        verbose_name = 'Mahnlauf'
        verbose_name_plural = 'Mahnläufe'
        ordering = ['-erstellt_am']
        constraints = [
            models.CheckConstraint(
                condition=Q(quelle='weg') | Q(stichtag__isnull=False),
                name='ck_mahnlauf_miete_stichtag',
            ),
            models.CheckConstraint(
                condition=Q(quelle__in=['weg', 'miete']),
                name='ck_mahnlauf_quelle',
            ),
        ]

    def __str__(self):
        return f"Mahnlauf {self.erstellt_am.date()} | {self.objekt.bezeichnung} [{self.status}]"


class Mahnung(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    lauf = models.ForeignKey(
        Mahnlauf, on_delete=models.CASCADE, related_name='mahnungen'
    )
    personenkonto = models.ForeignKey(
        Personenkonto, on_delete=models.PROTECT, related_name='mahnungen'
    )
    mahnstufe = models.IntegerField()
    offene_posten_summe = models.DecimalField(max_digits=12, decimal_places=2)
    gebuehr = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    zinsen = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    buchung_gebuehr = models.ForeignKey(
        Buchung, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='mahnung_gebuehr'
    )
    buchung_zinsen = models.ForeignKey(
        Buchung, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='mahnung_zinsen'
    )
    pdf_pfad = models.CharField(max_length=500, blank=True)
    versandt_am = models.DateTimeField(null=True, blank=True)
    # Stufe 4d-4 (Miet-Mahnwesen), additiv: fuer WEG-Mahnungen immer leer.
    mahndatum = models.DateField(null=True, blank=True, help_text='Nur Miete: Mahndatum (= Stichtag des Laufs).')
    zins_aufschlag = models.DecimalField(
        max_digits=4, decimal_places=2, null=True, blank=True,
        help_text='Nur Miete: eingefrorene Prozentpunkte ueber dem Basiszins (§ 288 BGB).',
    )
    storniert_am = models.DateTimeField(null=True, blank=True)
    storniert_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    storniert_grund = models.TextField(blank=True)

    class Meta:
        verbose_name = 'Mahnung'
        verbose_name_plural = 'Mahnungen'
        ordering = ['-lauf__erstellt_am']
        constraints = [
            # Nur Miet-Mahnungen (mahndatum gesetzt): hoechstens eine Mahnung je Lauf und Mieterkonto.
            # Bewusst partiell: WEG-Bestandsdaten bleiben unberuehrt (kein Migrationsrisiko).
            models.UniqueConstraint(
                fields=['lauf', 'personenkonto'], condition=Q(mahndatum__isnull=False),
                name='uniq_mahnung_miete_lauf_personenkonto',
            ),
        ]

    def __str__(self):
        return (
            f"Mahnung Stufe {self.mahnstufe} | "
            f"{self.personenkonto} | {self.offene_posten_summe} €"
        )


class Mahnsperre(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    personenkonto = models.ForeignKey(
        Personenkonto, on_delete=models.PROTECT, related_name='mahnsperren'
    )
    gesperrt_bis = models.DateField()
    grund = models.CharField(max_length=255)
    gesetzt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='gesetzte_mahnsperren'
    )
    gesetzt_am = models.DateTimeField(auto_now_add=True)
    aufgehoben_am = models.DateTimeField(null=True, blank=True)
    aufgehoben_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='aufgehobene_mahnsperren'
    )

    class Meta:
        verbose_name = 'Mahnsperre'
        verbose_name_plural = 'Mahnsperren'
        ordering = ['-gesetzt_am']

    def __str__(self):
        return f"Mahnsperre {self.personenkonto} bis {self.gesperrt_bis}"


class MahnEinstellung(models.Model):
    """Objektspezifische Mahn-Konfiguration (Pflicht je Objekt).

    Die Existenz des Datensatzes ist das Pflicht-Signal: ohne ihn wird für das Objekt
    nicht gemahnt (``mahnwesen.konfig_fuer``). Verzugstage und Zahlungsfristen je Stufe
    sind global (``mahnwesen.MAHNSTUFEN``); die Gebühr ist je Objekt fest und gilt bei
    jeder Stufe gleich.
    """
    objekt = models.OneToOneField(
        Objekt, on_delete=models.CASCADE, related_name='mahn_einstellung'
    )
    mahngebuehr = models.DecimalField(max_digits=8, decimal_places=2)
    anzahl_mahnstufen = models.PositiveSmallIntegerField(default=2)
    zinsen_erheben = models.BooleanField(default=False)

    class Meta:
        verbose_name = 'Mahn-Einstellung'
        verbose_name_plural = 'Mahn-Einstellungen'
        constraints = [
            models.CheckConstraint(
                check=models.Q(anzahl_mahnstufen__gte=1, anzahl_mahnstufen__lte=2),
                name='mahneinstellung_anzahl_stufen_1_bis_2',
            ),
        ]

    def __str__(self):
        return (
            f"Mahn-Einstellung {self.objekt} | {self.mahngebuehr} € | "
            f"{self.anzahl_mahnstufen} Stufen"
        )


# ---------------------------------------------------------------------------
# Forderungsfälle
# ---------------------------------------------------------------------------

class Forderungsfall(models.Model):
    STATUS_CHOICES = [
        ('offen', 'Offen'),
        ('aussergerichtlich', 'Außergerichtlich'),
        ('gerichtlich', 'Gerichtlich'),
        ('titulierung', 'Titulierung'),
        ('vollstreckung', 'Vollstreckung'),
        ('erfolgreich', 'Erfolgreich'),
        ('uneinbringlich', 'Uneinbringlich'),
        ('abschreibung', 'Abschreibung'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    personenkonto = models.ForeignKey(
        Personenkonto, on_delete=models.PROTECT, related_name='forderungsfaelle'
    )
    objekt = models.ForeignKey(
        Objekt, on_delete=models.PROTECT, related_name='forderungsfaelle'
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default='offen'
    )
    eroeffnet_am = models.DateField(auto_now_add=True)
    eroeffnet_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='eroeffnete_forderungsfaelle'
    )
    hauptforderung = models.DecimalField(max_digits=12, decimal_places=2)
    mahngebuehren = models.DecimalField(
        max_digits=12, decimal_places=2, default=0
    )
    verzugszinsen = models.DecimalField(
        max_digits=12, decimal_places=2, default=0
    )
    anwaltskosten = models.DecimalField(
        max_digits=12, decimal_places=2, default=0
    )
    gerichtskosten = models.DecimalField(
        max_digits=12, decimal_places=2, default=0
    )
    gv_kosten = models.DecimalField(
        max_digits=12, decimal_places=2, default=0
    )
    beschluss_referenz = models.CharField(max_length=255, blank=True)
    notizen = models.TextField(blank=True)
    abgeschlossen_am = models.DateField(null=True, blank=True)

    class Meta:
        verbose_name = 'Forderungsfall'
        verbose_name_plural = 'Forderungsfälle'
        ordering = ['-eroeffnet_am']

    @property
    def gesamtforderung(self):
        return (
            self.hauptforderung
            + self.mahngebuehren
            + self.verzugszinsen
            + self.anwaltskosten
            + self.gerichtskosten
            + self.gv_kosten
        )

    def __str__(self):
        return (
            f"Forderungsfall {self.personenkonto} | "
            f"{self.gesamtforderung} € [{self.status}]"
        )


# ---------------------------------------------------------------------------
# § 288 BGB Basiszinssatz-Historie
# ---------------------------------------------------------------------------

class Basiszinssatz(models.Model):
    gueltig_ab = models.DateField(unique=True)
    satz = models.DecimalField(max_digits=5, decimal_places=2)
    quelle = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = 'Basiszinssatz'
        verbose_name_plural = 'Basiszinssätze'
        ordering = ['-gueltig_ab']

    def __str__(self):
        return f"Basiszinssatz ab {self.gueltig_ab}: {self.satz} %"


# ---------------------------------------------------------------------------
# ARAP / PRAP — Rechnungsabgrenzung
# ---------------------------------------------------------------------------

class RAPPosition(models.Model):
    TYP_CHOICES = [
        ('ARAP', 'Aktive Rechnungsabgrenzung (Aufwand voraus bezahlt)'),
        ('PRAP', 'Passive Rechnungsabgrenzung (Ertrag voraus vereinnahmt)'),
    ]
    STATUS_CHOICES = [
        ('aktiv', 'Aktiv'),
        ('aufgeloest', 'Aufgelöst'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(
        Objekt, on_delete=models.PROTECT, related_name='rap_positionen'
    )
    bezeichnung = models.CharField(max_length=255)
    rap_typ = models.CharField(max_length=4, choices=TYP_CHOICES)
    gesamtbetrag = models.DecimalField(max_digits=12, decimal_places=2)
    zeitraum_von = models.DateField()
    zeitraum_bis = models.DateField()
    soll_konto = models.ForeignKey(
        Konto, on_delete=models.PROTECT, related_name='rap_positionen_soll'
    )
    haben_konto = models.ForeignKey(
        Konto, on_delete=models.PROTECT, related_name='rap_positionen_haben'
    )
    ursprungsbuchung = models.ForeignKey(
        Buchung, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='rap_positionen'
    )
    status = models.CharField(
        max_length=12, choices=STATUS_CHOICES, default='aktiv'
    )
    erstellt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='rap_positionen'
    )
    erstellt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'RAP-Position'
        verbose_name_plural = 'RAP-Positionen'
        ordering = ['-erstellt_am']

    def __str__(self):
        return (
            f"{self.rap_typ} {self.bezeichnung} "
            f"{self.zeitraum_von}–{self.zeitraum_bis} | {self.gesamtbetrag} €"
        )


class RAPAufloesung(models.Model):
    STATUS_CHOICES = [
        ('geplant', 'Geplant'),
        ('gebucht', 'Gebucht'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    position = models.ForeignKey(
        RAPPosition, on_delete=models.CASCADE, related_name='aufloesungen'
    )
    buchungsdatum = models.DateField()
    betrag = models.DecimalField(max_digits=12, decimal_places=2)
    buchung = models.ForeignKey(
        Buchung, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='rap_aufloesungen'
    )
    status = models.CharField(
        max_length=10, choices=STATUS_CHOICES, default='geplant'
    )

    class Meta:
        verbose_name = 'RAP-Auflösung'
        verbose_name_plural = 'RAP-Auflösungen'
        ordering = ['buchungsdatum']

    def __str__(self):
        return (
            f"RAP-Auflösung {self.buchungsdatum} | "
            f"{self.betrag} € [{self.status}]"
        )


# ---------------------------------------------------------------------------
# Legacy: BankImport bleibt für Rückwärtskompatibilität
# ---------------------------------------------------------------------------

class BankImport(models.Model):
    STATUS_CHOICES = [
        ('neu', 'Neu'),
        ('erkannt', 'Erkannt'),
        ('manuell', 'Manuell'),
        ('ignoriert', 'Ignoriert'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(Objekt, on_delete=models.CASCADE, related_name='bank_importe')
    sha256_hash = models.CharField(max_length=64, unique=True)
    auftraggeber_name = models.CharField(max_length=255, blank=True)
    auftraggeber_iban = models.CharField(max_length=34, blank=True)
    betrag = models.DecimalField(max_digits=12, decimal_places=2)
    buchungsdatum = models.DateField()
    wertstellungsdatum = models.DateField(null=True, blank=True)
    verwendungszweck = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='neu')
    buchung = models.ForeignKey(
        Buchung, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='bank_importe'
    )
    ki_vorschlag = models.JSONField(null=True, blank=True)
    importiert_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Bank-Import (Legacy)'
        verbose_name_plural = 'Bank-Importe (Legacy)'
        ordering = ['-buchungsdatum', '-importiert_am']

    def __str__(self):
        return f"{self.buchungsdatum} | {self.betrag} € | {self.auftraggeber_name} [{self.status}]"


class Jahresabrechnung(models.Model):
    """Container je Objekt und Wirtschaftsjahr (HGA-Spec v1.0 Kap. 3.1).

    Schritt 8 erzeugt KEINE Sachkontenbuchung mehr, sondern eine
    HausgeldSollstellung(sollstellungs_typ='abrechnungsergebnis') je Einheit
    über sollstellungslauf_service.run_abrechnungsergebnis().
    """
    STATUS_CHOICES = [
        ('entwurf', 'Entwurf'),
        ('freigegeben', 'Freigegeben'),
        ('gesperrt', 'Gesperrt'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='jahresabrechnungen')
    wirtschaftsjahr = models.ForeignKey(
        'objekte.Wirtschaftsjahr', on_delete=models.PROTECT,
        related_name='jahresabrechnungen',
        help_text='Muss status=\'offen\' haben bei Anlage (Service-Validierung).',
    )
    erstellungsdatum = models.DateField(
        auto_now_add=True,
        help_text='Bestimmt den „aktuellen Eigentümer" je Einheit (Kap. 6.1).',
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='entwurf')
    prozess = models.ForeignKey(
        'prozesse.Prozess', on_delete=models.PROTECT,
        related_name='jahresabrechnungen',
        help_text='Wizard-Zwischenstand (Prozess-Engine).',
    )
    freigegeben_am = models.DateTimeField(null=True, blank=True)
    freigegeben_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='freigegebene_jahresabrechnungen',
    )
    sollstellungslauf = models.ForeignKey(
        'HausgeldSollstellungslauf', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='jahresabrechnungen',
        help_text='Gesetzt nach erfolgreichem run_abrechnungsergebnis (Schritt 8).',
    )
    erstellt_am = models.DateTimeField(auto_now_add=True)
    erstellt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='jahresabrechnungen'
    )

    class Meta:
        verbose_name = 'Jahresabrechnung'
        verbose_name_plural = 'Jahresabrechnungen'
        ordering = ['-wirtschaftsjahr']
        constraints = [
            models.UniqueConstraint(
                fields=['objekt', 'wirtschaftsjahr'],
                condition=~Q(status='storniert'),
                name='jahresabrechnung_unique_je_wj',
            ),
        ]

    def __str__(self):
        return f"Jahresabrechnung {self.wirtschaftsjahr.jahr} — {self.objekt.bezeichnung} [{self.status}]"


class EinzelAbrechnung(models.Model):
    """Genau eine je Einheit unter einer Jahresabrechnung (HGA-Spec v1.0 Kap. 3.2).

    Invariante (Service-Ebene):
        abrechnungssumme    = kostenanteil_gesamt + ruecklagen_zufuehrung_gesamt
        abrechnungsergebnis = abrechnungssumme - hausgeld_soll_gesamt
    (kostenanteil_gesamt = Bewirtschaftung umlagefähig + nicht umlagefähig;
     ruecklagen_zufuehrung_gesamt = Σ der Rücklagen-Sollstellungssplits, BA 91x.)
    """
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    jahresabrechnung = models.ForeignKey(
        Jahresabrechnung, on_delete=models.CASCADE, related_name='einzelabrechnungen'
    )
    einheit = models.ForeignKey(
        Einheit, on_delete=models.PROTECT, related_name='einzelabrechnungen'
    )
    eigentuemer = models.ForeignKey(
        'personen.Person', on_delete=models.PROTECT, related_name='einzelabrechnungen',
        help_text='Snapshot zum erstellungsdatum — bleibt korrekt nach späterem Wechsel.',
    )
    eigentumsverhaeltnis = models.ForeignKey(
        'personen.EigentumsVerhaeltnis', on_delete=models.PROTECT,
        related_name='einzelabrechnungen',
        help_text='Snapshot-Referenz für Nebenbuch-Verknüpfung.',
    )
    hausgeld_soll_gesamt = models.DecimalField(max_digits=14, decimal_places=2)
    kostenanteil_gesamt = models.DecimalField(
        max_digits=14, decimal_places=2,
        help_text='Bewirtschaftungskosten (umlagefähig + nicht umlagefähig).',
    )
    ruecklagen_zufuehrung_gesamt = models.DecimalField(
        max_digits=14, decimal_places=2, default=0,
        help_text='Σ der Rücklagen-Zuführung (Sollstellungssplits BA 91x) im WJ.',
    )
    abrechnungsergebnis = models.DecimalField(
        max_digits=14, decimal_places=2,
        help_text='(kostenanteil_gesamt + ruecklagen_zufuehrung_gesamt) - hausgeld_soll_gesamt; '
                  '>0 Nachzahlung, <0 Guthaben.',
    )
    positionen = models.JSONField(default=list)
    ruecklagen = models.JSONField(default=list)
    sollstellung = models.ForeignKey(
        'HausgeldSollstellung', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='einzelabrechnungen',
        help_text='Gesetzt nach Schritt 8 — Verknüpfung zur Nebenbuch-Sollstellung.',
    )
    dokument = models.ForeignKey(
        'dokumente.Dokument', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='einzelabrechnungen',
        help_text='Gesetzt nach PDF-Erzeugung in Schritt 7/8.',
    )
    hinweis_eigentuemerwechsel = models.BooleanField(
        default=False, help_text='Steuert Fußnote im PDF (Kap. 6.3).',
    )

    class Meta:
        verbose_name = 'Einzelabrechnung'
        verbose_name_plural = 'Einzelabrechnungen'
        ordering = ['jahresabrechnung', 'einheit__einheit_nr']
        constraints = [
            models.UniqueConstraint(
                fields=['jahresabrechnung', 'einheit'],
                name='einzelabrechnung_unique_je_einheit',
            ),
        ]

    def positionen_hat_fehler(self) -> bool:
        """True, wenn Schritt 6 Verteilerschlüssel-Fehler geloggt hat (Spec Kap. 7)."""
        return any(p.get('fehler') for p in (self.positionen or []))

    def __str__(self):
        return (
            f"Einzelabrechnung {self.jahresabrechnung.wirtschaftsjahr.jahr} — "
            f"{self.einheit.einheit_nr}"
        )


# ---------------------------------------------------------------------------
# Zahlungsverkehr — Lastschrift-Läufe (SEPA pain.008)
# ---------------------------------------------------------------------------

class LastschriftLauf(models.Model):
    STATUS_CHOICES = [
        ('erstellt', 'Erstellt'),
        ('exportiert', 'Exportiert (XML heruntergeladen)'),
        ('eingereicht', 'Eingereicht'),
    ]
    LAUF_QUELLE_CHOICES = [
        ('manuell',   'Manuell'),
        ('autopilot', 'Autopilot'),
    ]
    QUELLE_CHOICES = [
        ('hausgeld', 'Hausgeld (WEG)'),
        ('miete',    'Miete (ZH/SEV)'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(
        Objekt, on_delete=models.PROTECT, related_name='lastschrift_laeufe'
    )
    quelle = models.CharField(
        max_length=10, choices=QUELLE_CHOICES, default='hausgeld',
        verbose_name='Quelle',
        help_text="'hausgeld' = WEG-Einzug (Bestand), 'miete' = Mieter-Lastschrift (ZH/SEV, Stufe 4c).",
    )
    hausgeld_sollstellungslauf = models.ForeignKey(
        'HausgeldSollstellungslauf', on_delete=models.PROTECT,
        null=True, blank=True, related_name='lastschrift_laeufe'
    )
    bezeichnung = models.CharField(max_length=255, blank=True)
    faelligkeitsdatum = models.DateField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='erstellt')
    erstellt_am = models.DateTimeField(auto_now_add=True)
    erstellt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='lastschrift_laeufe'
    )
    anzahl_positionen = models.IntegerField(default=0)
    gesamt_summe = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    positionen = models.JSONField(default=list, blank=True)
    ohne_mandat = models.JSONField(default=list, blank=True)
    ausgeschlossen = models.JSONField(
        default=list, blank=True,
        help_text='Nur quelle=miete: aus dem Lauf ausgeschlossene Mietverträge mit Grund '
                  '(Mandatsgeber, IBAN, FRST, Buchungsfehler).',
    )
    buchungen_erstellt = models.BooleanField(default=False)
    buchungen_datum = models.DateField(null=True, blank=True)
    lauf_quelle = models.CharField(
        max_length=10, choices=LAUF_QUELLE_CHOICES, default='manuell',
        verbose_name='Lauf-Quelle',
    )
    datei_pfad = models.CharField(
        max_length=500, null=True, blank=True,
        verbose_name='pain.008-Dateipfad',
    )

    class Meta:
        verbose_name = 'Lastschrift-Lauf'
        verbose_name_plural = 'Lastschrift-Läufe'
        ordering = ['-erstellt_am']
        constraints = [
            # Mieter-Läufe haben keinen Hausgeld-Sollstellungslauf. Die Gegenrichtung
            # (hausgeld => NOT NULL) gilt bewusst NICHT: der FK ist im Bestand nullable
            # und commite_lastschriftlauf legt bei leerer Kandidatenliste einen Lauf ohne Bezug an.
            models.CheckConstraint(
                condition=Q(quelle='hausgeld') | Q(hausgeld_sollstellungslauf__isnull=True),
                name='ck_lastschriftlauf_miete_ohne_hausgeldlauf',
            ),
        ]

    def __str__(self):
        return (
            f"Lastschrift {self.bezeichnung or self.faelligkeitsdatum} "
            f"| {self.objekt.bezeichnung} [{self.status}]"
        )


# ---------------------------------------------------------------------------
# KreditorOP — Offener Posten für Eingangsrechnungen (Kreditoren-Subledger)
# ---------------------------------------------------------------------------

class KreditorOP(models.Model):
    HERKUNFT_CHOICES = [
        ('eingangsrechnung', 'Eingangsrechnung'),
        ('wkz_vorlage',      'Wiederkehrende Buchung'),
        ('manuell',          'Manuell'),
    ]
    STATUS_CHOICES = [
        ('offen',       'Offen'),
        ('bezahlt',     'Bezahlt'),
        ('teilbezahlt', 'Teilbezahlt'),
        ('storniert',   'Storniert'),
        ('ausgebucht',  'Ausgebucht'),
    ]

    op_nummer        = models.IntegerField(unique=True, db_index=True)
    rechnung         = models.OneToOneField(
        'rechnungen.Rechnung', on_delete=models.PROTECT,
        related_name='kreditor_op', null=True, blank=True,
    )
    kreditor         = models.ForeignKey(
        'rechnungen.Kreditor', on_delete=models.PROTECT,
        related_name='offene_posten',
    )
    objekt           = models.ForeignKey(
        Objekt, on_delete=models.PROTECT,
        related_name='kreditor_ops',
    )
    buchung          = models.ForeignKey(
        Buchung, on_delete=models.PROTECT,
        related_name='kreditor_op_erstellung',
        null=True, blank=True,  # nullable für WKZ (Buchung entsteht erst bei Bankabgang)
    )
    zahlung_buchung  = models.ForeignKey(
        Buchung, on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='kreditor_op_zahlung',
    )
    betrag_ursprung  = models.DecimalField(max_digits=12, decimal_places=2)
    betrag_offen     = models.DecimalField(max_digits=12, decimal_places=2)
    faellig_ab       = models.DateField()
    verwendungszweck = models.TextField(blank=True)
    herkunft         = models.CharField(
        max_length=20, choices=HERKUNFT_CHOICES, default='eingangsrechnung',
    )
    status           = models.CharField(max_length=20, choices=STATUS_CHOICES, default='offen')
    erstellt_am      = models.DateTimeField(auto_now_add=True)
    # Saldovortrag ins Folgejahr (Jahresabrechnung Schritt 2): der OP bleibt
    # offen und zahlbar, verlässt aber das abgerechnete Wirtschaftsjahr und
    # blockiert es damit nicht mehr. Abflussprinzip — die Kosten gehören in
    # das Jahr der Zahlung.
    vortrag_wj       = models.ForeignKey(
        'objekte.Wirtschaftsjahr', on_delete=models.PROTECT,
        null=True, blank=True, related_name='vorgetragene_kreditor_ops',
        verbose_name='Vorgetragen nach Wirtschaftsjahr',
    )
    vortrag_am       = models.DateTimeField(null=True, blank=True)
    vortrag_von      = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='kreditor_op_vortraege',
    )
    # Ausbuchung zum Jahresende (Status 'ausgebucht'): der Posten wird nicht
    # mehr ausgeglichen und gegen ein Ertrags- bzw. Aufwandskonto aufgelöst.
    ausgebucht_am    = models.DateTimeField(null=True, blank=True)
    ausgebucht_von   = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='kreditor_op_ausbuchungen',
    )

    @property
    def ist_forderung(self) -> bool:
        """
        Forderung an den Kreditor (z.B. Gutschrift) statt Verbindlichkeit.
        `betrag_offen` wird immer als Betrag ohne Vorzeichen geführt — die
        Richtung steckt im Vorzeichen von `betrag_ursprung` und deckt sich mit
        den Seiten der Ursprungsbuchung.
        """
        return self.betrag_ursprung < 0

    class Meta:
        verbose_name        = 'Kreditor-OP'
        verbose_name_plural = 'Kreditor-OPs'
        ordering            = ['-op_nummer']

    def __str__(self):
        return f"OP-{self.op_nummer} | {self.kreditor} | {self.betrag_offen} € | {self.status}"


# ---------------------------------------------------------------------------
# WKZ — Wiederkehrende Buchungen (Vorlagen + OPs)
# ---------------------------------------------------------------------------

class WiederkehrendeBuchungVorlage(models.Model):
    RHYTHMUS_CHOICES = [
        ('monatlich',     'Monatlich'),
        ('zweimonatlich', 'Zweimonatlich'),
        ('quartalsweise', 'Quartalsweise'),
        ('halbjaehrlich', 'Halbjährlich'),
        ('jaehrlich',     'Jährlich'),
        ('frei',          'Frei (manuell)'),
    ]
    BEI_WOCHENENDE_CHOICES = [
        ('vor',          'Vorverschieben (Freitag)'),
        ('zurueck',      'Zurückverschieben (Montag)'),
        ('unveraendert', 'Unverändert'),
    ]
    TYP_CHOICES = [
        ('bescheid', 'Bescheid'),
        ('vertrag',  'Vertrag'),
    ]
    STATUS_CHOICES = [
        ('entwurf',      'Entwurf'),
        ('eingereicht',  'Eingereicht (wartet auf Freigabe)'),
        ('aktiv',        'Aktiv'),
        ('pausiert',     'Pausiert'),
        ('beendet',      'Beendet'),
    ]
    ZAHLWEG_CHOICES = [
        ('lastschrift',  'Lastschrift (Kreditor zieht ein)'),
        ('ueberweisung', 'Überweisung (manuell zahlen)'),
    ]

    id                   = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt               = models.ForeignKey(
        Objekt, on_delete=models.PROTECT, related_name='wkz_vorlagen',
    )
    kreditor             = models.ForeignKey(
        'rechnungen.Kreditor', on_delete=models.PROTECT, related_name='wkz_vorlagen',
    )
    bezeichnung          = models.CharField(max_length=200)
    typ                  = models.CharField(max_length=10, choices=TYP_CHOICES)
    betrag_gesamt        = models.DecimalField(max_digits=14, decimal_places=2)
    rhythmus             = models.CharField(max_length=15, choices=RHYTHMUS_CHOICES)
    erste_faelligkeit    = models.DateField()
    bei_wochenende       = models.CharField(
        max_length=12, choices=BEI_WOCHENENDE_CHOICES, default='zurueck',
    )
    vorlauf_tage         = models.IntegerField(default=7)
    toleranz_betrag      = models.DecimalField(max_digits=14, decimal_places=2, default='5.00')
    toleranz_tage        = models.IntegerField(default=14)
    zahlweg              = models.CharField(
        max_length=12, choices=ZAHLWEG_CHOICES, default='lastschrift',
        help_text='lastschrift: Kreditor zieht ein (Match über camt). '
                  'ueberweisung: Zahlung wird manuell über den Zahlungsverkehr veranlasst.',
    )
    sepa_mandat_id       = models.CharField(max_length=35, blank=True)
    bescheid_pflicht     = models.BooleanField(default=True)
    gueltig_ab           = models.DateField()
    gueltig_bis          = models.DateField(null=True, blank=True)
    status               = models.CharField(max_length=12, choices=STATUS_CHOICES, default='entwurf')
    freigegeben_am       = models.DateTimeField(null=True, blank=True)
    freigegeben_von      = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='freigegebene_wkz_vorlagen',
    )
    freigabe_jahresbetrag = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True,
    )
    ersetzt_vorlage      = models.ForeignKey(
        'self', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='nachfolger_vorlagen',
    )
    rechnung             = models.ForeignKey(
        'rechnungen.Rechnung', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='wkz_vorlagen',
        help_text='Rechnung, aus der diese WKZ-Vorlage abgeleitet wurde (optional, für DMS-Bezug).',
    )
    erstellt_am          = models.DateTimeField(auto_now_add=True)
    erstellt_von         = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='erstellte_wkz_vorlagen',
    )
    geaendert_am         = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = 'Wiederkehrende Buchung (Vorlage)'
        verbose_name_plural = 'Wiederkehrende Buchungen (Vorlagen)'
        ordering            = ['objekt', 'bezeichnung']
        constraints = [
            models.CheckConstraint(
                check=models.Q(betrag_gesamt__gt=0),
                name='wkz_vorlage_betrag_positiv',
            ),
            models.CheckConstraint(
                check=models.Q(gueltig_bis__isnull=True) | models.Q(gueltig_bis__gte=models.F('gueltig_ab')),
                name='wkz_vorlage_gueltig_bis_nach_ab',
            ),
        ]

    def __str__(self):
        return f"{self.bezeichnung} | {self.objekt} [{self.status}]"

    @property
    def perioden_pro_jahr(self):
        mapping = {
            'monatlich': 12, 'zweimonatlich': 6, 'quartalsweise': 4,
            'halbjaehrlich': 2, 'jaehrlich': 1,
        }
        return mapping.get(self.rhythmus)  # None bei 'frei'

    @property
    def jahresbetrag(self):
        ppj = self.perioden_pro_jahr
        if ppj is None:
            return None
        return self.betrag_gesamt * ppj

    @property
    def naechste_faelligkeit(self):
        """Erster Fälligkeitstermin ohne bestehenden WKZ-OP."""
        from dateutil.relativedelta import relativedelta
        from datetime import timedelta
        schritt_map = {
            'monatlich': 1, 'zweimonatlich': 2, 'quartalsweise': 3,
            'halbjaehrlich': 6, 'jaehrlich': 12,
        }
        if self.rhythmus == 'frei':
            return None
        schritt = schritt_map.get(self.rhythmus, 1)
        anker = self.erste_faelligkeit
        i = 0
        while True:
            faellig = anker + relativedelta(months=schritt * i)
            if self.gueltig_bis and faellig > self.gueltig_bis:
                return None
            exists = self.ops.filter(faellig_am=faellig).exists()
            if not exists:
                return faellig
            i += 1
            if i > 500:
                return None


class WiederkehrendeBuchungSplit(models.Model):
    id          = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    vorlage     = models.ForeignKey(
        WiederkehrendeBuchungVorlage, on_delete=models.CASCADE, related_name='splits',
    )
    kontonummer = models.CharField(max_length=8)
    bezeichnung = models.CharField(max_length=200)
    betrag      = models.DecimalField(max_digits=14, decimal_places=2)
    reihenfolge = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name        = 'WKZ-Split'
        verbose_name_plural = 'WKZ-Splits'
        ordering            = ['reihenfolge', 'kontonummer']
        constraints = [
            models.CheckConstraint(
                check=models.Q(betrag__gt=0),
                name='wkz_split_betrag_positiv',
            ),
        ]

    def __str__(self):
        return f"{self.kontonummer} {self.bezeichnung} — {self.betrag} €"


class WiederkehrendeBuchungOP(models.Model):
    STATUS_CHOICES = [
        ('erzeugt',                 'Erzeugt'),
        ('bescheid_fehlt',          'Bescheid fehlt'),
        ('ueberweisung_veranlasst', 'Überweisung veranlasst'),
        ('bankabgang_erfolgt',      'Bankabgang erfolgt'),
        ('abweichend_geklaert',     'Abweichend (geklärt)'),
        ('verworfen',               'Verworfen'),
    ]

    id                         = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    vorlage                    = models.ForeignKey(
        WiederkehrendeBuchungVorlage, on_delete=models.PROTECT, related_name='ops',
    )
    kreditor_op                = models.ForeignKey(
        KreditorOP, on_delete=models.PROTECT, related_name='wkz_op',
    )
    periode_von                = models.DateField()
    periode_bis                = models.DateField()
    faellig_am                 = models.DateField()
    erzeugt_am                 = models.DateTimeField(auto_now_add=True)
    bescheid_hochgeladen_am    = models.DateTimeField(null=True, blank=True)
    bescheid_hochgeladen_von   = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='wkz_bescheid_uploads',
    )
    status                     = models.CharField(
        max_length=25, choices=STATUS_CHOICES, default='erzeugt',
    )
    bank_match_buchung         = models.ForeignKey(
        Buchung, on_delete=models.PROTECT,
        null=True, blank=True, related_name='wkz_ops',
    )
    abweichung_betrag          = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True,
    )
    klaerungs_grund            = models.TextField(blank=True)

    class Meta:
        verbose_name        = 'WKZ-OP'
        verbose_name_plural = 'WKZ-OPs'
        ordering            = ['-faellig_am']
        constraints = [
            models.UniqueConstraint(
                fields=['vorlage', 'periode_von', 'periode_bis'],
                name='wkz_op_unique_periode_je_vorlage',
            ),
        ]

    def __str__(self):
        return (
            f"WKZ-OP {self.vorlage.bezeichnung} "
            f"{self.periode_von}–{self.periode_bis} [{self.status}]"
        )


# ---------------------------------------------------------------------------
# Hausgeld-Nebenbuch — OP-Verwaltung für Eigentümerforderungen (v1.1)
# ---------------------------------------------------------------------------

class HausgeldSollstellungslauf(models.Model):
    """Header eines Massen-Sollstellungslaufs (Hausgeld, Sonderumlage, Abrechnung)."""
    TYP_CHOICES = [
        ('hausgeld_monat',           'Hausgeld monatlich'),
        ('sonderumlage',             'Sonderumlage'),
        ('abrechnungsergebnis_jahr', 'Abrechnungsergebnis Wirtschaftsjahr'),
    ]
    STATUS_CHOICES = [
        ('vorschau',    'Vorschau'),
        ('freigegeben', 'Freigegeben (Vier-Augen)'),
        ('commited',    'Commited / Ausgeführt'),
        ('storniert',   'Storniert'),
    ]
    LAUF_QUELLE_CHOICES = [
        ('manuell',   'Manuell'),
        ('autopilot', 'Autopilot'),
    ]

    id                    = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt                = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='hausgeld_laeufe')
    wirtschaftsjahr       = models.ForeignKey(
        'objekte.Wirtschaftsjahr', on_delete=models.PROTECT,
        null=True, blank=True, related_name='hausgeld_laeufe',
    )
    typ                   = models.CharField(max_length=30, choices=TYP_CHOICES)
    periode               = models.DateField()
    status                = models.CharField(max_length=20, choices=STATUS_CHOICES, default='vorschau')
    anzahl_sollstellungen = models.IntegerField(default=0)
    summe                 = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    fehler_details        = models.JSONField(default=list, blank=True)
    erstellt_am           = models.DateTimeField(auto_now_add=True)
    erstellt_von          = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    freigabe_user         = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='freigegebene_hausgeld_laeufe')
    freigegeben_am        = models.DateTimeField(null=True, blank=True)
    commited_am           = models.DateTimeField(null=True, blank=True)
    commited_von          = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    storniert_am          = models.DateTimeField(null=True, blank=True)
    storniert_von         = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    storniert_grund       = models.TextField(blank=True)
    lauf_quelle           = models.CharField(
        max_length=10, choices=LAUF_QUELLE_CHOICES, default='manuell',
        verbose_name='Lauf-Quelle',
    )

    class Meta:
        verbose_name        = 'Hausgeld-Sollstellungslauf'
        verbose_name_plural = 'Hausgeld-Sollstellungsläufe'
        ordering            = ['-periode', 'objekt']
        constraints = [
            # Ein committeter Lauf pro Objekt+Periode — unabhängig von lauf_quelle.
            # Verhindert Doppelläufe auch wenn erst manuell, dann per Autopilot gestartet.
            models.UniqueConstraint(
                fields=['objekt', 'periode'],
                condition=models.Q(status='commited', typ__in=['hausgeld_monat', 'abrechnungsergebnis_jahr']),
                name='unique_commited_lauf_pro_objekt_periode',
            ),
        ]

    def __str__(self):
        return f"{self.objekt.bezeichnung} — {self.get_typ_display()} — {self.periode} [{self.status}]"


class OposSequenz(models.Model):
    """Zähler für OPOS-Nummern je Objekt (race-safe via SELECT FOR UPDATE)."""
    objekt          = models.OneToOneField(Objekt, on_delete=models.PROTECT, primary_key=True, related_name='opos_sequenz')
    naechste_lfd_nr = models.BigIntegerField(default=1)

    class Meta:
        verbose_name        = 'OPOS-Sequenz'
        verbose_name_plural = 'OPOS-Sequenzen'

    def __str__(self):
        return f"OposSequenz {self.objekt.bezeichnung} (nächste: {self.naechste_lfd_nr})"


class HausgeldSollstellung(models.Model):
    """Offener Posten im Eigentümer-Nebenbuch. Erzeugt KEINE Sachkontenbuchung."""
    TYP_CHOICES = [
        ('hausgeld',            'Hausgeld'),
        ('sonderumlage',        'Sonderumlage'),
        ('abrechnungsergebnis', 'Abrechnungsergebnis'),
        ('korrektur',           'Korrektur'),
        ('saldovortrag',        'Saldovortrag'),
        ('manuell',             'Manuelle Sollstellung'),
    ]
    KORREKTUR_GRUND_CHOICES = [
        ('eigentuemerwechsel',        'Eigentümerwechsel'),
        ('wirtschaftsplan_aenderung', 'Wirtschaftsplan-Änderung'),
    ]

    id                   = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt               = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='hausgeld_sollstellungen')
    eigentumsverhaeltnis = models.ForeignKey('personen.EigentumsVerhaeltnis', on_delete=models.PROTECT, related_name='sollstellungen')
    sollstellungs_typ    = models.CharField(max_length=20, choices=TYP_CHOICES)
    ba                   = models.ForeignKey(Buchungsart, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                              help_text='NULL bei hausgeld; gesetzt bei sonderumlage/abrechnungsergebnis')
    periode              = models.DateField()
    faellig_am           = models.DateField()
    opos_nr              = models.CharField(max_length=15, unique=True, db_index=True)
    soll_betrag          = models.DecimalField(max_digits=12, decimal_places=2)
    ist_betrag           = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status_cached        = models.CharField(max_length=20, default='offen', db_index=True)
    sollstellungslauf    = models.ForeignKey(HausgeldSollstellungslauf, on_delete=models.PROTECT, null=True, blank=True, related_name='sollstellungen')
    storniert_am         = models.DateTimeField(null=True, blank=True)
    storniert_von        = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    storniert_grund      = models.TextField(blank=True)
    erstellt_am          = models.DateTimeField(auto_now_add=True)
    erstellt_von         = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    # Korrektur-Felder (Patch v1.1)
    korrektur_grund      = models.CharField(max_length=40, choices=KORREKTUR_GRUND_CHOICES, null=True, blank=True)
    korrektur_vorgang_id = models.UUIDField(null=True, blank=True)
    neutralisiert_durch_opos = models.ForeignKey(
        'self', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    neutralisiert_opos_nr = models.ForeignKey(
        'self', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    # WP-Felder (Phase A)
    mahnkarenz_bis   = models.DateField(null=True, blank=True)
    nachhol_aus_wp_id = models.UUIDField(null=True, blank=True, db_index=True)
    # Manuelle Sollstellung (sollstellungs_typ='manuell')
    manuell_grund    = models.CharField(
        max_length=255, blank=True,
        help_text='Freitext-Begründung bei manueller Sollstellung (Audit-Trail).',
    )

    @property
    def status(self) -> str:
        if self.storniert_am is not None:
            return 'storniert'
        soll = self.soll_betrag
        ist  = self.ist_betrag
        if ist == 0:
            return 'offen'
        if ist == soll:
            return 'ausgeglichen'
        if abs(ist) < abs(soll) and (ist > 0) == (soll > 0):
            return 'teilbezahlt'
        return 'ueberzahlt'

    class Meta:
        verbose_name        = 'Hausgeld-Sollstellung'
        verbose_name_plural = 'Hausgeld-Sollstellungen'
        ordering            = ['-periode', 'eigentumsverhaeltnis']
        constraints = [
            models.UniqueConstraint(
                fields=['eigentumsverhaeltnis', 'periode', 'sollstellungs_typ', 'ba'],
                condition=~Q(sollstellungs_typ='sonderumlage'),
                name='uniq_sollstellung_ev_periode_typ_ba',
            ),
            models.UniqueConstraint(
                fields=['eigentumsverhaeltnis', 'sollstellungslauf', 'faellig_am'],
                condition=Q(sollstellungs_typ='sonderumlage'),
                name='uniq_sonderumlage_ev_lauf_faellig',
            ),
            models.CheckConstraint(
                name='negative_betrag_nur_korrektur',
                check=(
                    # Negativ erlaubt bei Korrektur, Abrechnungsergebnis
                    # (Guthaben aus Jahresabrechnung, HGA-Spec Kap. 6.2),
                    # Saldovortrag (Guthaben-Anfangssaldo) und manueller
                    # Sollstellung mit Richtung 'guthaben' (−Soll).
                    Q(soll_betrag__gte=0)
                    | Q(sollstellungs_typ__in=['korrektur', 'abrechnungsergebnis', 'saldovortrag', 'manuell'])
                ),
            ),
            models.CheckConstraint(
                name='korrektur_grund_consistency',
                check=(
                    Q(sollstellungs_typ='korrektur', korrektur_grund__isnull=False, korrektur_vorgang_id__isnull=False)
                    | ~Q(sollstellungs_typ='korrektur')
                ),
            ),
        ]
        indexes = [
            models.Index(fields=['objekt', 'status_cached'],      name='idx_hg_ss_objekt_status'),
            models.Index(fields=['opos_nr'],                      name='idx_hg_ss_opos_nr'),
            models.Index(fields=['neutralisiert_durch_opos'],     name='idx_hg_ss_neutralisiert'),
            models.Index(fields=['sollstellungs_typ'],            name='idx_hg_ss_typ'),
            models.Index(fields=['korrektur_vorgang_id'],         name='idx_hg_ss_korrektur_vorgang'),
        ]

    def __str__(self):
        return f"SS-{self.opos_nr} | {self.eigentumsverhaeltnis} | {self.soll_betrag} € [{self.status_cached}]"


class SollstellungSplit(models.Model):
    """Aufteilung einer Sollstellung auf BA-Ebene.

    Genutzt bei sollstellungs_typ='hausgeld' (automatischer Lauf) und
    sollstellungs_typ='manuell' (manuelle Sollstellung). Bei Richtung
    'guthaben' sind die betrag-Werte negativ (−Soll).
    """
    id               = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    sollstellung     = models.ForeignKey(HausgeldSollstellung, on_delete=models.CASCADE, related_name='splits')
    ba               = models.ForeignKey(Buchungsart, on_delete=models.PROTECT, related_name='+')
    betrag           = models.DecimalField(max_digits=12, decimal_places=2)
    bankkonto_ziel   = models.ForeignKey(Bankkonto, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    erloeskonto      = models.ForeignKey(Konto, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    ist_betrag_split = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    class Meta:
        verbose_name        = 'Sollstellungs-Split'
        verbose_name_plural = 'Sollstellungs-Splits'
        constraints = [
            models.UniqueConstraint(fields=['sollstellung', 'ba'], name='uniq_split_sollstellung_ba'),
        ]

    def __str__(self):
        return f"Split {self.ba} — {self.betrag} €"


class SollstellungZahlung(models.Model):
    """Verknüpfung zwischen einer Sollstellung und der tilgenden Buchung."""
    TILGUNGSSTUFE_CHOICES = [
        ('hauptforderung', 'Hauptforderung'),
        ('zinsen',         'Zinsen'),
        ('kosten',         'Kosten'),
    ]

    id            = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    sollstellung  = models.ForeignKey(HausgeldSollstellung, on_delete=models.PROTECT, related_name='zahlungen')
    split         = models.ForeignKey(SollstellungSplit, on_delete=models.PROTECT, null=True, blank=True, related_name='zahlungen')
    buchung       = models.ForeignKey(Buchung, on_delete=models.PROTECT, related_name='sollstellung_zahlungen')
    betrag        = models.DecimalField(max_digits=12, decimal_places=2)
    tilgungsstufe = models.CharField(max_length=20, choices=TILGUNGSSTUFE_CHOICES, default='hauptforderung')
    erstellt_am   = models.DateTimeField(auto_now_add=True)
    erstellt_von  = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')

    class Meta:
        verbose_name        = 'Sollstellungs-Zahlung'
        verbose_name_plural = 'Sollstellungs-Zahlungen'
        ordering            = ['erstellt_am']

    def __str__(self):
        return f"Zahlung {self.betrag} € für {self.sollstellung.opos_nr}"


# ---------------------------------------------------------------------------
# Miet-Sollstellung (ZH/SEV, Stufe 3) — eigene Modelle, HausgeldSollstellung
# bleibt unberührt. Die Buchungslogik liegt im Service, nicht hier.
# ---------------------------------------------------------------------------

class MietSollstellungslauf(models.Model):
    """Header eines Miet-Sollstellungslaufs (ein Objekt, ein Monat)."""
    STATUS_CHOICES = [
        ('commited',  'Ausgeführt'),
        ('storniert', 'Storniert'),
    ]

    id             = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt         = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='miet_sollstellungslaeufe')
    periode        = models.DateField(help_text='Monatserster der abgerechneten Periode.')
    status         = models.CharField(max_length=20, choices=STATUS_CHOICES, default='commited')
    anzahl         = models.IntegerField(default=0)
    summe_brutto   = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    fehler_details = models.JSONField(default=list, blank=True)
    erstellt_am    = models.DateTimeField(auto_now_add=True)
    erstellt_von   = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    storniert_am   = models.DateTimeField(null=True, blank=True)
    storniert_von  = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    storniert_grund = models.TextField(blank=True)

    class Meta:
        verbose_name        = 'Miet-Sollstellungslauf'
        verbose_name_plural = 'Miet-Sollstellungsläufe'
        ordering            = ['-periode', 'objekt']
        constraints = [
            models.UniqueConstraint(
                fields=['objekt', 'periode'],
                condition=Q(status='commited'),
                name='uniq_miet_lauf_commited_objekt_periode',
            ),
        ]

    def __str__(self):
        return f"{self.objekt.bezeichnung} — Mietlauf {self.periode} [{self.status}]"


class MietSollstellung(models.Model):
    """Kopf einer Miet-Sollstellung: ein Mietvertrag, ein Monat (Brutto-OP gegen den Mieter).

    Die Snapshot-Felder (USt-Option/-Satz, Versteuerungsmethode, Monatsbeträge)
    werden bei der Anlage eingefroren und danach nicht mehr verändert.
    """
    TYP_CHOICES = [
        ('miete',                   'Miete'),
        ('mahngebuehr',             'Mahngebühr'),
        ('verzugszinsen',           'Verzugszinsen'),
        ('ruecklastschriftgebuehr', 'Rücklastschriftgebühr (Weiterbelastung)'),
        ('saldovortrag',            'Saldovortrag (Altbestand)'),
        ('bk_abrechnung',           'Betriebskostenabrechnung (Nachzahlung)'),
    ]
    BUCHUNGSMETHODE_CHOICES = [
        ('soll', 'Soll-Versteuerung (Sachbuchung bei Sollstellung)'),
        ('ist',  'Ist-Versteuerung bzw. ohne Sachbuchung (nur Nebenbuch)'),
    ]
    VORTRAG_UST_BEHANDLUNG_CHOICES = [
        ('',                   'Kein steuerpflichtiger Saldovortrag'),
        ('bei_zahlung',        'USt entsteht erst bei Zahlung (Ist-Objekt)'),
        ('bereits_versteuert', 'USt bereits im Altsystem angemeldet (Soll-Objekt)'),
    ]

    id            = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt        = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='miet_sollstellungen')
    mietvertrag   = models.ForeignKey('personen.Mietvertrag', on_delete=models.PROTECT, related_name='miet_sollstellungen')
    personenkonto = models.ForeignKey(Personenkonto, on_delete=models.PROTECT, related_name='miet_sollstellungen')
    lauf          = models.ForeignKey(
        MietSollstellungslauf, on_delete=models.PROTECT, null=True, blank=True, related_name='sollstellungen',
    )
    typ           = models.CharField(max_length=30, choices=TYP_CHOICES, default='miete')
    # Nebenforderungen (Stufe 4d-2): Bezug je Typ. Mahngebuehr/Verzugszinsen -> mahnung,
    # Ruecklastschriftgebuehr -> bezug_zahlung (Check-Constraints unten). Angelegt wird nur ueber
    # ``miet_sollstellung_service.lege_nebenforderung_an``.
    mahnung       = models.ForeignKey(
        'Mahnung', on_delete=models.PROTECT, null=True, blank=True, related_name='miet_sollstellungen',
        help_text='Nur Mahngebühr/Verzugszinsen: die auslösende Mahnung.',
    )
    bezug_zahlung = models.ForeignKey(
        'MietZahlung', on_delete=models.PROTECT, null=True, blank=True, related_name='nebenforderungen',
        help_text='Nur Rücklastschriftgebühr: die zurückgegebene Lastschrift-Zahlung.',
    )
    gebuehr_kontoumsatz = models.ForeignKey(
        'Kontoumsatz', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
        help_text='Nur Rücklastschriftgebühr: Bankumsatz, der die belastete Gebühr nachweist (Beleg).',
    )
    grund_code    = models.CharField(
        max_length=40, blank=True,
        help_text='Nur Rücklastschriftgebühr: Grund, den der Mieter zu vertreten hat (Nachweis, § 280 BGB).',
    )
    beleg_hinweis = models.TextField(
        blank=True, help_text='Nur Rücklastschriftgebühr ohne Bankumsatz: Beleg-Hinweis zur tatsächlich belasteten Bankgebühr.',
    )
    # Saldovortrag (Stufe 4f-4a): Referenz auf den Altsystem-Beleg/-Stand (frei, optional).
    vortrag_referenz = models.CharField(
        max_length=60, blank=True, help_text='Nur Saldovortrag: Referenz auf Altsystem-Beleg bzw. -Stand.',
    )
    # Saldovortrag steuerpflichtiger Vertraege (Stufe 4f-5a): wann/ob die USt des Altbestands entsteht.
    # '' = steuerfreier Vortrag bzw. keine Saldovortrag-Zeile; 'bei_zahlung' (Ist-Objekt), 'bereits_versteuert' (Soll-Objekt).
    vortrag_ust_behandlung = models.CharField(
        max_length=20, blank=True, default='', choices=VORTRAG_UST_BEHANDLUNG_CHOICES,
        help_text='Nur Saldovortrag mit USt-Option: bei_zahlung (Ist) bzw. bereits_versteuert (Soll).',
    )
    vortrag_ust_bestaetigt_am = models.DateTimeField(
        null=True, blank=True,
        help_text='Nur steuerpflichtiger Saldovortrag: Zeitpunkt der Pflichtbestätigung (= Anlage).',
    )
    periode       = models.DateField(help_text='Monatserster.')
    leistung_von  = models.DateField()
    leistung_bis  = models.DateField()
    tage_anteil   = models.PositiveSmallIntegerField(help_text='Anspruchstage im Monat (kalendertaggenau).')
    tage_monat    = models.PositiveSmallIntegerField(help_text='Kalendertage des Monats.')
    faellig_am    = models.DateField()
    opos_nr       = models.CharField(max_length=15, unique=True, db_index=True)

    # Snapshots (unveränderlich)
    umsatzsteuer_option  = models.BooleanField()
    ust_satz             = models.DecimalField(max_digits=5, decimal_places=2)
    objekt_ust_pflichtig = models.BooleanField()
    versteuerung_objekt  = models.CharField(max_length=10, blank=True, help_text='Rohwert Objekt.versteuerung zum Zeitpunkt der Anlage.')
    buchungsmethode      = models.CharField(max_length=10, choices=BUCHUNGSMETHODE_CHOICES)
    kaltmiete_monat      = models.DecimalField(max_digits=12, decimal_places=2, help_text='Voller Monatswert (vor Teilmonatskürzung).')
    nk_monat             = models.DecimalField(max_digits=12, decimal_places=2, help_text='Voller Monatswert (vor Teilmonatskürzung).')

    # Summen
    summe_netto   = models.DecimalField(max_digits=12, decimal_places=2)
    summe_ust     = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    summe_brutto  = models.DecimalField(max_digits=12, decimal_places=2, help_text='= Soll des Offenen Postens.')
    ist_betrag    = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status_cached = models.CharField(max_length=20, default='offen', db_index=True)

    # Zwischenspeicher des Mieter-Mahnwesens (Stufe 4d): Quelle der Wahrheit sind die Mahnungen;
    # diese Felder werden ausschliesslich ueber den Mahn-Service geschrieben bzw. neu berechnet.
    mahnstufe         = models.PositiveSmallIntegerField(default=0, help_text='Zwischenspeicher: erreichte Mahnstufe (0 = nicht gemahnt).')
    letzte_mahnung_am = models.DateField(null=True, blank=True, help_text='Zwischenspeicher: Datum der letzten aktiven Mahnung.')

    storniert_am    = models.DateTimeField(null=True, blank=True)
    storniert_von   = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    storniert_grund = models.TextField(blank=True)
    erstellt_am     = models.DateTimeField(auto_now_add=True)
    erstellt_von    = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')

    @property
    def status(self) -> str:
        if self.storniert_am is not None:
            return 'storniert'
        if self.ist_betrag == 0:
            return 'offen'
        if self.ist_betrag == self.summe_brutto:
            return 'ausgeglichen'
        if self.ist_betrag < self.summe_brutto:
            return 'teilbezahlt'
        return 'ueberzahlt'

    class Meta:
        verbose_name        = 'Miet-Sollstellung'
        verbose_name_plural = 'Miet-Sollstellungen'
        ordering            = ['-periode', 'mietvertrag']
        constraints = [
            models.UniqueConstraint(
                fields=['mietvertrag', 'periode'],
                condition=Q(storniert_am__isnull=True, typ='miete'),
                name='uniq_miet_ss_vertrag_periode_aktiv',
            ),
            # Nebenforderungen (4d-2): Bezug je Typ, ohne USt, nie aus einem Mietlauf.
            models.CheckConstraint(
                condition=(
                    Q(typ__in=['mahngebuehr', 'verzugszinsen'], mahnung__isnull=False)
                    | (~Q(typ__in=['mahngebuehr', 'verzugszinsen']) & Q(mahnung__isnull=True))
                ),
                name='ck_miet_ss_typ_mahnung',
            ),
            models.CheckConstraint(
                condition=(
                    Q(typ='ruecklastschriftgebuehr', bezug_zahlung__isnull=False)
                    | (~Q(typ='ruecklastschriftgebuehr') & Q(bezug_zahlung__isnull=True))
                ),
                name='ck_miet_ss_typ_bezug_zahlung',
            ),
            # Nebenforderungen ohne USt und ohne Lauf; seit 4f-5a darf der Saldovortrag (steuerpflichtiger Vertrag) USt tragen,
            # seit 6c-1 auch die Nachzahlung aus der BK-Abrechnung (typ 'bk_abrechnung').
            models.CheckConstraint(
                condition=Q(typ='miete') | (Q(lauf__isnull=True) & (Q(summe_ust=0) | Q(typ__in=['saldovortrag', 'bk_abrechnung']))),
                name='ck_miet_ss_nebenford_ohne_ust_lauf',
            ),
            # BK-Nachzahlung (6c-1): nie aus einem Lauf, keine Monatswerte, kein Mahn-/Zahlungsbezug, keine Saldovortrag-Behandlung.
            models.CheckConstraint(
                condition=(
                    ~Q(typ='bk_abrechnung')
                    | (
                        Q(lauf__isnull=True) & Q(kaltmiete_monat=0) & Q(nk_monat=0) & Q(mahnung__isnull=True)
                        & Q(bezug_zahlung__isnull=True) & Q(vortrag_ust_behandlung='')
                    )
                ),
                name='ck_miet_ss_bk_form',
            ),
            # Saldovortrag (4f-4a/4f-5a): hoechstens ein aktiver je Vertrag, nie aus einem Lauf.
            models.UniqueConstraint(
                fields=['mietvertrag'],
                condition=Q(typ='saldovortrag', storniert_am__isnull=True),
                name='uniq_miet_ss_saldovortrag_aktiv',
            ),
            # Steuerfrei ('' ), Ist-Objekt (bei_zahlung) oder Soll-Objekt (bereits_versteuert); andere Typen ohne Behandlung.
            models.CheckConstraint(
                condition=(
                    (~Q(typ='saldovortrag') & Q(vortrag_ust_behandlung=''))
                    | (
                        Q(typ='saldovortrag', lauf__isnull=True)
                        & (
                            Q(umsatzsteuer_option=False, summe_ust=0, vortrag_ust_behandlung='')
                            | Q(umsatzsteuer_option=True, buchungsmethode='ist', vortrag_ust_behandlung='bei_zahlung')
                            | Q(umsatzsteuer_option=True, buchungsmethode='soll', vortrag_ust_behandlung='bereits_versteuert')
                        )
                    )
                ),
                name='ck_miet_ss_saldovortrag_ust',
            ),
            models.UniqueConstraint(
                fields=['mahnung', 'typ'],
                condition=Q(storniert_am__isnull=True, mahnung__isnull=False),
                name='uniq_miet_ss_mahnung_typ_aktiv',
            ),
            models.UniqueConstraint(
                fields=['bezug_zahlung'],
                condition=Q(storniert_am__isnull=True, typ='ruecklastschriftgebuehr'),
                name='uniq_miet_ss_rlg_zahlung_aktiv',
            ),
            models.UniqueConstraint(
                fields=['gebuehr_kontoumsatz'],
                condition=Q(storniert_am__isnull=True, gebuehr_kontoumsatz__isnull=False),
                name='uniq_miet_ss_rlg_kontoumsatz_aktiv',
            ),
            models.CheckConstraint(
                condition=Q(summe_brutto=models.F('summe_netto') + models.F('summe_ust')),
                name='ck_miet_ss_brutto_netto_ust',
            ),
            models.CheckConstraint(
                condition=Q(summe_brutto__gt=0),
                name='ck_miet_ss_brutto_positiv',
            ),
            models.CheckConstraint(
                condition=Q(umsatzsteuer_option=True) | Q(summe_ust=0),
                name='ck_miet_ss_ohne_option_keine_ust',
            ),
            models.CheckConstraint(
                condition=Q(buchungsmethode__in=['soll', 'ist']),
                name='ck_miet_ss_buchungsmethode',
            ),
            models.CheckConstraint(
                condition=Q(ist_betrag__gte=0) & Q(ist_betrag__lte=models.F('summe_brutto')),
                name='ck_miet_ss_ist_betrag_grenzen',
            ),
        ]
        indexes = [
            models.Index(fields=['objekt', 'periode'], name='idx_miet_ss_objekt_periode'),
            models.Index(fields=['personenkonto'],     name='idx_miet_ss_personenkonto'),
        ]

    def __str__(self):
        return f"MSS-{self.opos_nr} | {self.mietvertrag_id} | {self.periode} | {self.summe_brutto} €"


class MietSollstellungPosition(models.Model):
    """Position einer Miet-Sollstellung (Miete 015 bzw. Nebenkostenvorauszahlung 016)."""
    id               = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    sollstellung     = models.ForeignKey(MietSollstellung, on_delete=models.PROTECT, related_name='positionen')
    ba               = models.ForeignKey(Buchungsart, on_delete=models.PROTECT, related_name='+')
    erloeskonto      = models.ForeignKey(Konto, on_delete=models.PROTECT, related_name='+',
                                         help_text='Erlöskonto im Wirtschaftsjahr der Periode (Pflicht).')
    ust_konto        = models.ForeignKey(Konto, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                         help_text='USt-Konto (1776); leer bei steuerfreier Position.')
    netto            = models.DecimalField(max_digits=12, decimal_places=2)
    ust_satz         = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True,
                                           help_text='Leer bei steuerfreier Position.')
    ust_betrag       = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    brutto           = models.DecimalField(max_digits=12, decimal_places=2)
    ist_betrag_split = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    class Meta:
        verbose_name        = 'Miet-Sollstellungsposition'
        verbose_name_plural = 'Miet-Sollstellungspositionen'
        constraints = [
            models.UniqueConstraint(fields=['sollstellung', 'ba'], name='uniq_miet_pos_sollstellung_ba'),
            models.CheckConstraint(
                condition=Q(brutto=models.F('netto') + models.F('ust_betrag')),
                name='ck_miet_pos_brutto_netto_ust',
            ),
            models.CheckConstraint(
                condition=Q(netto__gte=0),
                name='ck_miet_pos_netto_nicht_negativ',
            ),
            models.CheckConstraint(
                condition=Q(ist_betrag_split__gte=0) & Q(ist_betrag_split__lte=models.F('brutto')),
                name='ck_miet_pos_ist_split_grenzen',
            ),
        ]

    def __str__(self):
        return f"Position {self.ba} — {self.brutto} €"


# ---------------------------------------------------------------------------
# Miet-Zahlung (ZH/SEV, Stufe 4) — Kopf je Geldeingang + Zuordnungszeilen.
# SollstellungZahlung (WEG) wird bewusst NICHT verallgemeinert. Die Buchungs-
# und Tilgungslogik liegt im Service, nicht hier.
# ---------------------------------------------------------------------------

class MietZahlung(models.Model):
    """Ein Geldeingang eines Mieters (Kopf). Nicht Zugeordnetes ist Guthaben."""
    QUELLE_CHOICES = [
        ('manuell',     'Manuell erfasst'),
        ('ebanking',    'E-Banking (Kontoumsatz)'),
        ('lastschrift', 'Lastschrift'),
        ('kaution',     'Kaution (Verrechnung/Einbehalt, Konto 1650)'),
        ('bk_erstattung', 'Gutschrift aus BK-Abrechnung'),
    ]
    STATUS_CHOICES = [
        ('aktiv',          'Aktiv'),
        ('storniert',      'Storniert'),
        ('zurueckgegeben', 'Zurückgegeben (Rücklastschrift)'),
    ]

    id            = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt        = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='miet_zahlungen')
    personenkonto = models.ForeignKey(Personenkonto, on_delete=models.PROTECT, related_name='miet_zahlungen')
    mietvertrag   = models.ForeignKey('personen.Mietvertrag', on_delete=models.PROTECT, related_name='miet_zahlungen')
    buchung       = models.OneToOneField(
        Buchung, on_delete=models.PROTECT, related_name='miet_zahlung_kopf',
        help_text='Kopfbuchung (Bank an Mieterkonto) über den gesamten Eingang.',
    )
    betrag        = models.DecimalField(max_digits=12, decimal_places=2)
    zahlungsdatum = models.DateField()
    quelle        = models.CharField(max_length=20, choices=QUELLE_CHOICES, default='manuell')
    kontoumsatz   = models.OneToOneField(
        Kontoumsatz, on_delete=models.PROTECT, null=True, blank=True, related_name='miet_zahlung',
    )
    lastschrift_lauf = models.ForeignKey(
        LastschriftLauf, on_delete=models.PROTECT, null=True, blank=True, related_name='miet_zahlungen',
    )
    sepa_mandat = models.ForeignKey(
        'personen.SEPAMandat', on_delete=models.PROTECT, null=True, blank=True, related_name='miet_zahlungen',
        help_text='Mandat, unter dem die Lastschrift eingezogen wurde (Ableitung FRST/RCUR, 36-Monats-Verfall).',
    )
    idempotenz_schluessel = models.UUIDField(null=True, blank=True, unique=True)
    betrag_zugeordnet = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text='Cache: Summe der aktiven Zuordnungen. Rest = Guthaben.',
    )
    betrag_ausgezahlt = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text='Cache: Summe der Teile aktiver Guthaben-Auszahlungen an den Mieter (Stufe GA). Guthaben = betrag - zugeordnet - ausgezahlt.',
    )
    status        = models.CharField(max_length=15, choices=STATUS_CHOICES, default='aktiv')
    storniert_am  = models.DateTimeField(null=True, blank=True)
    storniert_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    storniert_grund = models.TextField(blank=True)
    storno_buchung  = models.ForeignKey(
        Buchung, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
        help_text='Gegenbuchung der Kopfbuchung beim Storno.',
    )
    erstellt_am   = models.DateTimeField(auto_now_add=True)
    erstellt_von  = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')

    @property
    def guthaben(self):
        """Nicht zugeordneter und nicht ausgezahlter Rest; nur bei aktiver Zahlung, sonst 0."""
        if self.status != 'aktiv':
            return Decimal('0.00')
        return self.betrag - self.betrag_zugeordnet - self.betrag_ausgezahlt

    class Meta:
        verbose_name        = 'Mietzahlung'
        verbose_name_plural = 'Mietzahlungen'
        ordering            = ['-zahlungsdatum', '-erstellt_am']
        constraints = [
            models.CheckConstraint(
                condition=Q(betrag__gt=0),
                name='ck_miet_zahlung_betrag_positiv',
            ),
            # GA-1 (Migration 0092): loest ``ck_miet_zahlung_zugeordnet_grenzen`` ab; zugeordnet + ausgezahlt darf den Betrag nie uebersteigen
            # (DB-Netz gegen Doppelverwendung des Guthabens durch Verrechnung und Auszahlung).
            models.CheckConstraint(
                condition=(
                    Q(betrag_zugeordnet__gte=0) & Q(betrag_ausgezahlt__gte=0)
                    & Q(betrag_zugeordnet__lte=models.F('betrag') - models.F('betrag_ausgezahlt'))
                ),
                name='ck_miet_zahlung_zuo_ausz_grenzen',
            ),
            # Kautions-Verrechnungen sind nie auszahlbar (das Geld liegt auf 1650, nicht auf dem Mieterkonto).
            models.CheckConstraint(
                condition=~Q(quelle='kaution') | Q(betrag_ausgezahlt=0),
                name='ck_miet_zahlung_kaution_nie_ausgezahlt',
            ),
            models.UniqueConstraint(
                fields=['lastschrift_lauf', 'mietvertrag'],
                condition=Q(lastschrift_lauf__isnull=False),
                name='uniq_miet_zahlung_lauf_vertrag',
            ),
            # Gutschrift aus der BK-Abrechnung (6c-1): reine Buchung, nie mit Bankbezug (kein Kontoumsatz, keine Lastschrift, kein Mandat).
            models.CheckConstraint(
                condition=(
                    ~Q(quelle='bk_erstattung')
                    | (
                        Q(kontoumsatz__isnull=True) & Q(lastschrift_lauf__isnull=True) & Q(sepa_mandat__isnull=True)
                        & Q(idempotenz_schluessel__isnull=True)
                    )
                ),
                name='ck_miet_zahlung_bk_ohne_bank',
            ),
        ]
        indexes = [
            models.Index(fields=['personenkonto', 'zahlungsdatum'], name='idx_miet_zahlung_pk_datum'),
            models.Index(fields=['mietvertrag', 'status'],          name='idx_miet_zahlung_mv_status'),
        ]

    def __str__(self):
        return f"MietZahlung {self.zahlungsdatum} | {self.betrag} € [{self.status}]"


class MietZahlungZuordnung(models.Model):
    """Zuordnung (Teil einer) Mietzahlung zu einer Sollstellungsposition. Zeilen werden nie gelöscht."""
    TILGUNGSSTUFE_CHOICES = [
        ('kosten',         'Kosten'),
        ('zinsen',         'Zinsen'),
        ('hauptforderung', 'Hauptforderung'),
    ]

    id           = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    zahlung      = models.ForeignKey(MietZahlung, on_delete=models.PROTECT, related_name='zuordnungen')
    sollstellung = models.ForeignKey(MietSollstellung, on_delete=models.PROTECT, related_name='zuordnungen')
    position     = models.ForeignKey(MietSollstellungPosition, on_delete=models.PROTECT, related_name='zuordnungen')
    betrag       = models.DecimalField(max_digits=12, decimal_places=2, help_text='Brutto = netto_teil + ust_teil.')
    netto_teil   = models.DecimalField(max_digits=12, decimal_places=2)
    ust_teil     = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tilgungsstufe = models.CharField(max_length=20, choices=TILGUNGSSTUFE_CHOICES, default='hauptforderung')
    verrechnet_am = models.DateField(
        null=True, blank=True,
        help_text='Gesetzt, wenn Guthaben nachträglich verrechnet wurde (Verrechnungsdatum).',
    )
    buchung_netto = models.ForeignKey(
        Buchung, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
        help_text='Erlösbuchung (nur Ist-Versteuerung).',
    )
    buchung_ust = models.ForeignKey(
        Buchung, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
        help_text='USt-Buchung (nur Ist-Versteuerung).',
    )
    storniert_am  = models.DateTimeField(null=True, blank=True)
    storniert_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    storno_grund  = models.TextField(blank=True)
    erstellt_am   = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = 'Mietzahlungs-Zuordnung'
        verbose_name_plural = 'Mietzahlungs-Zuordnungen'
        ordering            = ['erstellt_am']
        constraints = [
            models.CheckConstraint(
                condition=Q(betrag__gt=0),
                name='ck_miet_zuordnung_betrag_positiv',
            ),
            models.CheckConstraint(
                condition=Q(netto_teil__gte=0) & Q(ust_teil__gte=0),
                name='ck_miet_zuordnung_teile_nicht_negativ',
            ),
            models.CheckConstraint(
                condition=Q(betrag=models.F('netto_teil') + models.F('ust_teil')),
                name='ck_miet_zuordnung_betrag_netto_ust',
            ),
        ]
        indexes = [
            models.Index(fields=['sollstellung'], name='idx_miet_zuord_sollstellung'),
        ]

    def __str__(self):
        return f"Zuordnung {self.betrag} € → {self.sollstellung_id}"


class MietVerzugszins(models.Model):
    """Nachweis der Verzugszinsrechnung je Hauptforderung und Zins-Sollstellung (Stufe 4d-3, GoBD).

    Eine Zeile je (Zins-Sollstellung, Hauptforderung): ``zins_kumuliert`` = Z_kum der Hauptforderung bis
    ``berechnet_bis`` (Stichtag, exklusiv), ``betrag`` = der mit dieser Zins-Sollstellung neu erhobene Teil
    (Z_kum minus die bis dahin aktiv erhobenen Betraege). ``segmente`` haelt die Zeitachse
    [{von, bis, rest, basiszins, satz, tage, zins_exakt}] als Strings. Aktiv = ``storniert_am IS NULL``.
    Zeilen werden nie geloescht; geschrieben nur ueber ``miet_verzugszins_service``.
    """
    id                = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    zins_sollstellung = models.ForeignKey(MietSollstellung, on_delete=models.PROTECT, related_name='verzugszins_zeilen')
    haupt_sollstellung = models.ForeignKey(MietSollstellung, on_delete=models.PROTECT, related_name='verzugszinsen')
    berechnet_bis     = models.DateField(help_text='Stichtag der Berechnung (exklusiv: Zins bis zum Vortag).')
    aufschlag         = models.DecimalField(max_digits=4, decimal_places=2, help_text='Prozentpunkte ueber dem Basiszins (§ 288 BGB).')
    zins_kumuliert    = models.DecimalField(max_digits=12, decimal_places=2, help_text='Z_kum der Hauptforderung bis zum Stichtag.')
    betrag            = models.DecimalField(max_digits=12, decimal_places=2, help_text='Neu erhobener Teil (Z_kum minus bereits aktiv erhoben), > 0.')
    segmente          = models.JSONField(default=list)
    storniert_am      = models.DateTimeField(null=True, blank=True)
    erstellt_am       = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = 'Miet-Verzugszins (Nachweis)'
        verbose_name_plural = 'Miet-Verzugszinsen (Nachweis)'
        ordering            = ['berechnet_bis', 'erstellt_am']
        constraints = [
            models.CheckConstraint(condition=Q(betrag__gt=0), name='ck_miet_verzugszins_betrag_positiv'),
            models.CheckConstraint(
                condition=Q(zins_kumuliert__gte=models.F('betrag')), name='ck_miet_verzugszins_kum_ge_betrag',
            ),
            models.CheckConstraint(condition=Q(aufschlag__gt=0), name='ck_miet_verzugszins_aufschlag_positiv'),
            models.UniqueConstraint(
                fields=['zins_sollstellung', 'haupt_sollstellung'], name='uniq_miet_verzugszins_zins_haupt',
            ),
        ]
        indexes = [
            models.Index(
                fields=['haupt_sollstellung'], condition=Q(storniert_am__isnull=True),
                name='idx_miet_vz_haupt_aktiv',
            ),
        ]

    def __str__(self):
        return f"Verzugszins {self.betrag} € auf {self.haupt_sollstellung_id} bis {self.berechnet_bis}"


class MahnungMietPosten(models.Model):
    """Mahnstand einer Hauptforderung (Stufe 4d-4): welche Miet-Sollstellung wurde mit welcher Mahnung gemahnt.

    Quelle der Wahrheit fuer ``MietSollstellung.mahnstufe/letzte_mahnung_am`` (Caches). Je Hauptforderung und
    Mahnstufe hoechstens ein aktiver Satz (Dublettenschutz). Aktiv = ``storniert_am IS NULL``; wird nur beim
    Storno der Mahnung gesetzt, nie geloescht. Geschrieben ausschliesslich ueber ``miet_mahnwesen``.
    """
    id                      = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    mahnung                 = models.ForeignKey(Mahnung, on_delete=models.PROTECT, related_name='miet_posten')
    miet_sollstellung       = models.ForeignKey(MietSollstellung, on_delete=models.PROTECT, related_name='mahnposten')
    mahnstufe               = models.PositiveSmallIntegerField()
    betrag_offen_snapshot   = models.DecimalField(max_digits=12, decimal_places=2, help_text='Offener Rest zum Mahndatum.')
    storniert_am            = models.DateTimeField(null=True, blank=True)
    erstellt_am             = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = 'Mahnung Miet-Posten'
        verbose_name_plural = 'Mahnungen Miet-Posten'
        ordering            = ['mahnung', 'miet_sollstellung__faellig_am']
        constraints = [
            models.UniqueConstraint(
                fields=['miet_sollstellung', 'mahnstufe'], condition=Q(storniert_am__isnull=True),
                name='uniq_mahnung_miet_posten_ss_stufe_aktiv',
            ),
            models.UniqueConstraint(
                fields=['mahnung', 'miet_sollstellung'], name='uniq_mahnung_miet_posten_mahnung_ss',
            ),
            models.CheckConstraint(condition=Q(mahnstufe__gte=1), name='ck_mahnung_miet_posten_stufe'),
            models.CheckConstraint(condition=Q(betrag_offen_snapshot__gt=0), name='ck_mahnung_miet_posten_betrag'),
        ]

    def __str__(self):
        return f"Mahnposten Stufe {self.mahnstufe} | {self.miet_sollstellung_id} | {self.betrag_offen_snapshot} €"


class WirtschaftsplanRuecklage(models.Model):
    """Geplante Rücklagen-Zuführung (lt. Wirtschaftsplan) je Wirtschaftsjahr und
    Rücklagen-Buchungsart (911, 912, …).

    In der Jahresabrechnung ist dieser Objekt-Gesamtbetrag die fixe Größe: die
    Summe der monatlichen Sollstellungen kann davon minimal abweichen — maßgeblich
    ist der hier hinterlegte Planwert. Manuell pflegbar (auch ohne Wirtschaftsplan,
    z. B. bei Objektübernahme).
    """
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    wirtschaftsjahr = models.ForeignKey(
        'objekte.Wirtschaftsjahr', on_delete=models.CASCADE,
        related_name='ruecklagen_planwerte',
    )
    ba_nr = models.CharField(max_length=3, help_text='Rücklagen-Buchungsart, z. B. 911.')
    betrag = models.DecimalField(max_digits=12, decimal_places=2)
    erfasst_am = models.DateTimeField(auto_now=True)
    erfasst_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )

    class Meta:
        verbose_name = 'Wirtschaftsplan-Rücklagenzuführung'
        verbose_name_plural = 'Wirtschaftsplan-Rücklagenzuführungen'
        constraints = [
            models.UniqueConstraint(
                fields=['wirtschaftsjahr', 'ba_nr'], name='uniq_wp_ruecklage_je_wj_ba',
            ),
        ]

    def __str__(self):
        return f"WP-Rücklage {self.ba_nr} / {self.wirtschaftsjahr}: {self.betrag} €"


# ---------------------------------------------------------------------------
# Auto-Pipeline — Protokoll (GoBD-Audit-Tabelle, A3)
# ---------------------------------------------------------------------------

class AutoLaufProtokoll(models.Model):
    """
    GoBD-Audit-Tabelle. Ein Eintrag pro Auto-Pipeline-Aufruf je Objekt.
    Read-only nach Erstellung — niemals löschen.
    """
    STATUS_CHOICES = [
        ('erfolg',           'Erfolg'),
        ('teilweise_erfolg', 'Teilweise Erfolg'),
        ('fehler',           'Fehler'),
        ('uebersprungen',    'Übersprungen'),
    ]

    id                      = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt                  = models.ForeignKey(
        Objekt, on_delete=models.PROTECT, related_name='auto_lauf_protokolle',
    )
    ausgefuehrt_am          = models.DateTimeField()
    periode                 = models.DateField()
    status                  = models.CharField(max_length=20, choices=STATUS_CHOICES)
    sollstellungslauf       = models.ForeignKey(
        HausgeldSollstellungslauf, on_delete=models.PROTECT,
        null=True, blank=True, related_name='auto_lauf_protokolle',
    )
    lastschriftlauf         = models.ForeignKey(
        LastschriftLauf, on_delete=models.PROTECT,
        null=True, blank=True, related_name='auto_lauf_protokolle',
    )
    anzahl_evs_geplant      = models.IntegerField(default=0)
    anzahl_evs_erfolgreich  = models.IntegerField(default=0)
    anzahl_evs_uebersprungen = models.IntegerField(default=0)
    summe_sollstellungen    = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    summe_lastschrift       = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    datei_pfad              = models.CharField(max_length=500, null=True, blank=True)
    warnungen               = models.JSONField(default=list, blank=True)
    fehler                  = models.TextField(null=True, blank=True)

    class Meta:
        verbose_name        = 'Auto-Lauf-Protokoll'
        verbose_name_plural = 'Auto-Lauf-Protokolle'
        ordering            = ['-ausgefuehrt_am']

    def __str__(self):
        return (
            f"AutoLauf {self.objekt.bezeichnung} "
            f"{self.periode} [{self.status}]"
        )


# ---------------------------------------------------------------------------
# Frontoffice-Aufgabe (B1 — Auto-Pipeline-Warnungen als actionable Tasks)
# ---------------------------------------------------------------------------

class FrontofficeAufgabe(models.Model):
    """
    Actionable Task für Frontoffice-Bearbeiter.
    Wird u.a. von der Auto-Pipeline für Warnungen (kein SEPA-Mandat etc.)
    erzeugt. Soft-Lock via lock_user + lock_expires_at (5 Min, Phase C UI).
    """
    AUFGABE_TYP_CHOICES = [
        ('kein_sepa_mandat',                   'SEPA-Mandat fehlt'),
        ('keine_iban',                         'Keine IBAN hinterlegt'),
        ('keine_hausgeldhistorie',             'Kein Hausgeldsatz'),
        ('mandat_typ_frst',                    'Erst-Mandat (FRST)'),
        ('sepa_frist_unterschritten',          'SEPA-Frist unterschritten'),
        ('dateischreibfehler',                 'Dateischreibfehler'),
        ('eigentuemerwechsel_forderung',       'Eigentümerwechsel: Forderung Neueigentümer'),
        ('saldenmitteilung_wirtschaftsplan',   'Wirtschaftsplan: Saldenmitteilung versenden'),
        ('stundung_laeuft_ab',                 'Umlaufbeschluss-Stundung läuft ab'),
        ('schreiben_zur_pruefung',             'Schreiben zur Prüfung'),
        ('schreiben_nicht_erzeugbar',          'Schreiben nicht erzeugbar'),
        ('epostbox_problem',                   'epostbox-Postversand: Problem'),
        ('portal_zustellung',                  'Portal-Zustellung: Problem'),
    ]
    STATUS_CHOICES = [
        ('offen',          'Offen'),
        ('in_bearbeitung', 'In Bearbeitung'),
        ('erledigt',       'Erledigt'),
    ]

    id              = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt          = models.ForeignKey(
        Objekt, on_delete=models.CASCADE, related_name='frontoffice_aufgaben',
    )
    aufgabe_typ     = models.CharField(max_length=40, choices=AUFGABE_TYP_CHOICES)
    beschreibung    = models.TextField()
    ev_id           = models.UUIDField(null=True, blank=True)
    einheit_nr      = models.CharField(max_length=20, blank=True)
    status          = models.CharField(max_length=20, choices=STATUS_CHOICES, default='offen')
    erstellt_von    = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='erstellte_frontoffice_aufgaben',
    )
    erstellt_am     = models.DateTimeField(auto_now_add=True)
    erledigt_von    = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='erledigte_frontoffice_aufgaben',
    )
    erledigt_am     = models.DateTimeField(null=True, blank=True)
    lock_user       = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='frontoffice_locks',
    )
    lock_expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name        = 'Frontoffice-Aufgabe'
        verbose_name_plural = 'Frontoffice-Aufgaben'
        ordering            = ['-erstellt_am']

    def __str__(self):
        return f"[{self.get_aufgabe_typ_display()}] {self.objekt.bezeichnung} ({self.status})"


# ---------------------------------------------------------------------------
# Eigentümerwechsel — Vorgangs-Modell (Wechsel-Spec v1.1)
# ---------------------------------------------------------------------------

class EigentuemerwechselVorgang(models.Model):
    STATUS_CHOICES = [
        ('vorschau',    'Vorschau'),
        ('freigegeben', 'Freigegeben'),
    ]

    id                   = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt               = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='eigentuemerwechsel_vorgaenge')
    einheit              = models.ForeignKey(Einheit, on_delete=models.PROTECT, related_name='eigentuemerwechsel_vorgaenge')
    voreigentuemer_ev    = models.ForeignKey(
        'personen.EigentumsVerhaeltnis', on_delete=models.PROTECT,
        related_name='eigentuemerwechsel_als_voreigentuemer',
    )
    neueigentuemer_ev    = models.ForeignKey(
        'personen.EigentumsVerhaeltnis', on_delete=models.PROTECT,
        related_name='eigentuemerwechsel_als_neueigentuemer',
    )
    wechsel_datum        = models.DateField()
    meldedatum           = models.DateField()
    status               = models.CharField(max_length=20, choices=STATUS_CHOICES, default='vorschau')
    erstellt_von         = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='erstellte_eigentuemerwechsel',
    )
    freigegeben_von      = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='freigegebene_eigentuemerwechsel',
    )
    erstellt_am          = models.DateTimeField(auto_now_add=True)
    freigegeben_am       = models.DateTimeField(null=True, blank=True)
    auszahlungsbetrag    = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    auszahlungs_iban     = models.CharField(max_length=34, blank=True)
    notiz                = models.TextField(null=True, blank=True)
    auszahlung_unterdruecken = models.BooleanField(default=False)

    class Meta:
        verbose_name        = 'Eigentümerwechsel-Vorgang'
        verbose_name_plural = 'Eigentümerwechsel-Vorgänge'
        ordering            = ['-erstellt_am']
        constraints = [
            models.CheckConstraint(
                name='ev_vorgang_vier_augen',
                check=(
                    Q(freigegeben_von_id__isnull=True)
                    | ~Q(freigegeben_von_id=models.F('erstellt_von_id'))
                ),
            ),
        ]

    def __str__(self):
        return f"Wechsel {self.einheit} — {self.wechsel_datum} [{self.status}]"


class WechselKorrekturPaar(models.Model):
    """Read-only nach Erstellung. Verknüpft Original, Korrektur und Neuanlage je Periode."""
    id                              = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    wechsel_vorgang                 = models.ForeignKey(EigentuemerwechselVorgang, on_delete=models.PROTECT, related_name='korrektur_paare')
    periode                         = models.DateField()
    original_sollstellung           = models.ForeignKey(HausgeldSollstellung, on_delete=models.PROTECT, related_name='wechsel_als_original')
    korrektur_sollstellung          = models.ForeignKey(HausgeldSollstellung, on_delete=models.PROTECT, null=True, blank=True, related_name='wechsel_als_korrektur')
    neuanlage_sollstellung          = models.ForeignKey(HausgeldSollstellung, on_delete=models.PROTECT, null=True, blank=True, related_name='wechsel_als_neuanlage')
    original_ist_betrag_vor_korrektur = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        verbose_name        = 'Wechsel-Korrektur-Paar'
        verbose_name_plural = 'Wechsel-Korrektur-Paare'
        ordering            = ['periode']

    def __str__(self):
        return f"Paar {self.periode} — {self.wechsel_vorgang}"


# ---------------------------------------------------------------------------
# Wirtschaftsplan-Beschluss (Wirtschaftsplan-Spec v1.2)
# ---------------------------------------------------------------------------

class WirtschaftsplanBeschluss(models.Model):
    BESCHLUSS_TYP_CHOICES = [
        ('wirtschaftsplan',          'wirtschaftsplan'),
        ('umlaufbeschluss_stundung', 'umlaufbeschluss_stundung'),
        ('umlaufbeschluss_sonstig',  'umlaufbeschluss_sonstig'),
    ]
    STATUS_CHOICES = [
        ('erfasst',   'erfasst'),
        ('gebucht',   'gebucht'),
        ('storniert', 'storniert'),
    ]

    id                    = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt                = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='wirtschaftsplan_beschluesse')
    beschluss_typ         = models.CharField(max_length=30, choices=BESCHLUSS_TYP_CHOICES)
    beschluss_datum       = models.DateField()
    protokoll_position    = models.CharField(max_length=50, null=True, blank=True)
    wirtschaftsplan_beginn = models.DateField()
    wirtschaftsplan_ende  = models.DateField(null=True, blank=True)
    gesamt_volumen        = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    protokoll_dokument    = models.ForeignKey(
        'dokumente.Dokument', on_delete=models.PROTECT, null=True, blank=True,
        related_name='wirtschaftsplan_beschluesse',
    )
    notiz                 = models.TextField(null=True, blank=True)
    status                = models.CharField(max_length=12, choices=STATUS_CHOICES, default='erfasst')
    erstellt_von          = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='erstellte_wirtschaftsplan_beschluesse',
    )
    erstellt_am           = models.DateTimeField(auto_now_add=True)
    gebucht_am            = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name        = 'Wirtschaftsplan-Beschluss'
        verbose_name_plural = 'Wirtschaftsplan-Beschlüsse'
        ordering            = ['-beschluss_datum']

    def __str__(self):
        return f"{self.get_beschluss_typ_display()} {self.objekt.bezeichnung} ab {self.wirtschaftsplan_beginn} [{self.status}]"


class WirtschaftsplanPosition(models.Model):
    id                    = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    beschluss             = models.ForeignKey(WirtschaftsplanBeschluss, on_delete=models.PROTECT, related_name='positionen')
    eigentumsverhaeltnis  = models.ForeignKey('personen.EigentumsVerhaeltnis', on_delete=models.PROTECT, related_name='wirtschaftsplan_positionen')
    buchungsart           = models.ForeignKey(Buchungsart, on_delete=models.PROTECT, related_name='wirtschaftsplan_positionen')
    betrag                = models.DecimalField(max_digits=8, decimal_places=2)

    class Meta:
        verbose_name        = 'Wirtschaftsplan-Position'
        verbose_name_plural = 'Wirtschaftsplan-Positionen'
        ordering            = ['beschluss', 'eigentumsverhaeltnis', 'buchungsart']
        constraints = [
            models.UniqueConstraint(
                fields=['beschluss', 'eigentumsverhaeltnis', 'buchungsart'],
                name='uniq_wp_position_beschluss_ev_ba',
            ),
        ]

    def __str__(self):
        return f"{self.beschluss} — {self.eigentumsverhaeltnis} — {self.buchungsart} — {self.betrag} €"


class WirtschaftsplanKorrekturPaar(models.Model):
    """Read-only nach Erstellung. Verknüpft Original, Korrektur und Neuanlage je Periode."""
    id                     = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    beschluss              = models.ForeignKey(WirtschaftsplanBeschluss, on_delete=models.PROTECT, related_name='korrektur_paare')
    eigentumsverhaeltnis   = models.ForeignKey('personen.EigentumsVerhaeltnis', on_delete=models.PROTECT, related_name='wp_korrektur_paare')
    periode                = models.DateField()
    original_sollstellung  = models.ForeignKey(HausgeldSollstellung, on_delete=models.PROTECT, related_name='wp_als_original')
    korrektur_sollstellung = models.ForeignKey(HausgeldSollstellung, on_delete=models.PROTECT, related_name='wp_als_korrektur')
    neuanlage_sollstellung = models.ForeignKey(HausgeldSollstellung, on_delete=models.PROTECT, related_name='wp_als_neuanlage')
    differenz_betrag       = models.DecimalField(max_digits=8, decimal_places=2)

    class Meta:
        verbose_name        = 'Wirtschaftsplan-Korrektur-Paar'
        verbose_name_plural = 'Wirtschaftsplan-Korrektur-Paare'
        ordering            = ['beschluss', 'eigentumsverhaeltnis', 'periode']

    def __str__(self):
        return f"WP-Paar {self.periode} — {self.beschluss}"


# ---------------------------------------------------------------------------
# SEPA-Zahlungslauf-Protokoll (Ausgangsüberweisungen pain.001)
# ---------------------------------------------------------------------------

class SepaZahlungslauf(models.Model):
    """
    Protokolleintrag für jeden generierten SEPA-Überweisungslauf (pain.001).
    Wird automatisch beim Export in rechnungen/views.py erstellt.
    """
    id                  = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    faelligkeitsdatum   = models.DateField()
    anzahl_rechnungen   = models.IntegerField(default=0)
    summe               = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    dateiname           = models.CharField(max_length=255, blank=True, default='')
    # Snapshot: Liste der enthaltenen Rechnungen [{id, nr, kreditor, betrag, objekt}]
    positionen          = models.JSONField(default=list, blank=True)
    buchungs_fehler     = models.JSONField(default=list, blank=True)
    uebersprungen       = models.JSONField(default=list, blank=True)
    erstellt_am         = models.DateTimeField(auto_now_add=True)
    erstellt_von        = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='sepa_zahlungslaeufe',
    )

    class Meta:
        verbose_name        = 'SEPA-Zahlungslauf'
        verbose_name_plural = 'SEPA-Zahlungsläufe'
        ordering            = ['-erstellt_am']

    def __str__(self):
        return f"SEPA-ZL {self.faelligkeitsdatum} — {self.anzahl_rechnungen} Rechnungen — {self.summe} €"


# ---------------------------------------------------------------------------
# Hinweis auf eine Mieter-Rücklastschrift aus einer camt.054 (Stufe 4f-1b)
# ---------------------------------------------------------------------------

class MietRuecklastschriftHinweis(models.Model):
    """Hinweis auf eine zurückgegebene Mieter-Lastschrift (R-Transaktion einer camt.054).

    NUR Vorschlag: der Hinweis bucht nichts, erzeugt keinen Kontoumsatz und ändert weder Mietzahlung
    noch Sollstellung. Die Rücklastschrift wird erst in Stufe 4f-2 per Bestätigung gebucht; die dafür
    vorgesehenen Felder (``uebernommen_*``, ``ruecklastschrift_buchung``, ``gebuehr_sollstellung``)
    werden in 4f-1 nie gesetzt, sondern nur von ``miet_ruecklastschrift_hinweis_bestaetigen_service``
    (4f-2a, auf Klick). Angelegt wird der Hinweis nur über ``miet_ruecklastschrift_hinweis_service``.
    """
    ERGEBNIS_CHOICES = [
        ('eindeutig',               'Eindeutig zugeordnet'),
        ('betrag_abweichend',       'Betrag weicht ab'),
        ('mehrdeutig',              'Mehrdeutig (mehrere Lastschrift-Zahlungen)'),
        ('bereits_zurueckgegeben',  'Lastschrift bereits zurückgegeben'),
        ('storniert',               'Lastschrift-Zahlung storniert'),
        ('keine_lastschrift',       'Keine passende Lastschrift gefunden'),
        ('doppelt',                 'Doppelt (Zahlung hat bereits einen Hinweis)'),
    ]
    STATUS_CHOICES = [
        ('offen',       'Offen'),
        ('uebernommen', 'Übernommen'),
        ('verworfen',   'Verworfen'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    import_log = models.ForeignKey(CamtImportLog, on_delete=models.PROTECT, related_name='miet_hinweise')
    schluessel = models.CharField(
        max_length=64, unique=True,
        help_text='sha256 über IBAN, Eintrags-/Transaktionsreferenzen, E2E, Originalbetrag, Buchungsdatum, R-Code (Idempotenz).',
    )
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, null=True, blank=True, related_name='miet_ruecklastschrift_hinweise')

    # --- Inhalt der camt.054 ------------------------------------------------------------------
    konto_iban = models.CharField(max_length=34, blank=True)
    e2e = models.CharField(max_length=64, blank=True, verbose_name='EndToEndId')
    mandatsreferenz = models.CharField(max_length=64, blank=True)
    r_code = models.CharField(max_length=35, blank=True, help_text='Rückgabegrund (ISO-Code oder proprietär), nur Anzeige.')
    r_zusatzinfo = models.TextField(blank=True)
    betrag_original = models.DecimalField(max_digits=12, decimal_places=2)
    betrag_buchung = models.DecimalField(max_digits=12, decimal_places=2)
    gebuehr = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, help_text='Nur Anzeige (Bankgebühr laut Datei).')
    waehrung = models.CharField(max_length=3, blank=True)
    buchungsdatum = models.DateField(null=True, blank=True)
    valutadatum = models.DateField(null=True, blank=True)
    bktxcd = models.CharField(max_length=80, blank=True)
    rohdaten = models.TextField(blank=True, help_text='TxDtls-XML, auf 8 KB gekürzt (enthält Klarnamen: nicht ausgeben/loggen).')

    # --- Zuordnung (nur Vorschlag) --------------------------------------------------------------
    ergebnis = models.CharField(max_length=30, choices=ERGEBNIS_CHOICES)
    begruendung = models.TextField(blank=True)
    sollstellung = models.ForeignKey(
        'MietSollstellung', on_delete=models.PROTECT, null=True, blank=True, related_name='ruecklastschrift_hinweise',
    )
    miet_zahlung = models.ForeignKey(
        'MietZahlung', on_delete=models.PROTECT, null=True, blank=True, related_name='ruecklastschrift_hinweise',
        help_text='Nur Vorschlag: gesetzt, wenn genau eine Lastschrift-Zahlung in Frage kommt.',
    )
    kandidaten = models.JSONField(default=list, blank=True, help_text='Alle in Frage kommenden Zahlungen (id, betrag, status, Einzugsdatum).')

    # --- Bearbeitung ------------------------------------------------------------------------------
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='offen')
    verworfen_am = models.DateTimeField(null=True, blank=True)
    verworfen_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    verworfen_grund = models.TextField(blank=True)

    # --- für 4f-2 angelegt, in 4f-1 NIE gesetzt ---------------------------------------------------
    uebernommen_am = models.DateTimeField(null=True, blank=True)
    uebernommen_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    ruecklastschrift_buchung = models.ForeignKey('Buchung', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    gebuehr_sollstellung = models.ForeignKey('MietSollstellung', on_delete=models.PROTECT, null=True, blank=True, related_name='+')

    erstellt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = 'Mieter-Rücklastschrift-Hinweis'
        verbose_name_plural = 'Mieter-Rücklastschrift-Hinweise'
        ordering            = ['-erstellt_am']
        constraints = [
            models.UniqueConstraint(
                fields=['miet_zahlung'],
                condition=Q(miet_zahlung__isnull=False) & ~Q(status='verworfen'),
                name='uniq_miet_rl_hinweis_zahlung_aktiv',
            ),
            models.CheckConstraint(
                condition=~Q(status='verworfen') | ~Q(verworfen_grund=''),
                name='ck_miet_rl_hinweis_verworfen_grund',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(status='uebernommen')
                    | (Q(uebernommen_am__isnull=False) & Q(ruecklastschrift_buchung__isnull=False))
                ),
                name='ck_miet_rl_hinweis_uebernommen_vollst',
            ),
        ]
        indexes = [
            models.Index(fields=['objekt', 'status'], name='idx_miet_rl_hinweis_obj_status'),
            models.Index(fields=['e2e'],               name='idx_miet_rl_hinweis_e2e'),
        ]

    def __str__(self):
        return f"Rücklastschrift-Hinweis {self.buchungsdatum} | {self.betrag_original} € [{self.ergebnis}/{self.status}]"


# ---------------------------------------------------------------------------
# USt-Voranmeldung ZH/SEV (Stufe 5a-2): Verbuchung der Umsatzsteuer-Verrechnung je Objekt und Zeitraum
# ---------------------------------------------------------------------------

class UStVoranmeldung(models.Model):
    """Verbuchte Umsatzsteuer-Voranmeldung eines ZH/SEV-Objekts fuer einen Monat oder ein Quartal.

    Eine Voranmeldung ist ein BEITRAG des Objekts (kein ELSTER, kein Steuerpflichtigen-Modell). Beim Verbuchen
    wird die Umsatzsteuer (1776) gegen das Finanzamt-Verrechnungskonto (1780) verrechnet; ``kennzahlen`` ist der
    unveraenderliche Snapshot der Auswertung. Storno: Gegenbuchungen zum Originaldatum, ``status='storniert'``,
    der Zeitraum ist wieder offen. Die Logik liegt in ``ust_voranmeldung_verbuchen_service``.
    """
    ZEITRAUM_ART_CHOICES = [
        ('monat',   'Monat'),
        ('quartal', 'Quartal'),
    ]
    STATUS_CHOICES = [
        ('verbucht',  'Verbucht'),
        ('storniert', 'Storniert'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='ust_voranmeldungen')
    zeitraum_von = models.DateField()
    zeitraum_bis = models.DateField()
    zeitraum_art = models.CharField(max_length=10, choices=ZEITRAUM_ART_CHOICES)
    versteuerung = models.CharField(max_length=10, blank=True, help_text='Snapshot Objekt.versteuerung (soll|ist).')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='verbucht')
    berichtigung = models.BooleanField(default=False, help_text='Berichtigte Anmeldung (Kz 10).')
    ersetzt = models.ForeignKey(
        'self', on_delete=models.PROTECT, null=True, blank=True, related_name='berichtigt_durch',
        help_text='Bei Berichtigung: die stornierte Voranmeldung, die diese ersetzt.',
    )
    kennzahlen = models.JSONField(
        default=dict, blank=True,
        help_text='Snapshot der Auswertung (UStAuswertung.als_dict()) inkl. Abstimmungen zum Zeitpunkt der Verbuchung.',
    )
    ust_betrag = models.DecimalField(max_digits=12, decimal_places=2, help_text='Verrechnete Umsatzsteuer (1776).')
    vorsteuer_betrag = models.DecimalField(max_digits=12, decimal_places=2, default=0, help_text='Verrechnete Vorsteuer (1576).')
    zahllast = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text='Umsatzsteuer minus Vorsteuer, mit Vorzeichen: positiv = Zahllast, negativ = Erstattung.',
    )
    vorschau_hash = models.CharField(max_length=64, help_text='Hash der Vorschau, auf deren Grundlage verbucht wurde.')
    erstellt_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    erstellt_am = models.DateTimeField(auto_now_add=True)
    storniert_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    storniert_am = models.DateTimeField(null=True, blank=True)
    storno_grund = models.TextField(blank=True)

    class Meta:
        verbose_name        = 'USt-Voranmeldung'
        verbose_name_plural = 'USt-Voranmeldungen'
        ordering            = ['-zeitraum_von', '-erstellt_am']
        constraints = [
            models.UniqueConstraint(
                fields=['objekt', 'zeitraum_von'], condition=Q(status='verbucht'),
                name='uniq_ust_va_objekt_von_verbucht',
            ),
            models.UniqueConstraint(
                fields=['ersetzt'], condition=Q(ersetzt__isnull=False),
                name='uniq_ust_va_ersetzt',
            ),
            # Monat: bis liegt nach von (von = Monatserster, bis = Monatsletzter); Quartal erst recht.
            models.CheckConstraint(
                condition=Q(zeitraum_bis__gt=models.F('zeitraum_von')),
                name='ck_ust_va_zeitraum',
            ),
            models.CheckConstraint(
                condition=Q(zahllast=models.F('ust_betrag') - models.F('vorsteuer_betrag')),
                name='ck_ust_va_zahllast',
            ),
            models.CheckConstraint(
                condition=Q(status='verbucht') | (Q(storniert_am__isnull=False) & ~Q(storno_grund='')),
                name='ck_ust_va_storno_grund',
            ),
            models.CheckConstraint(
                condition=Q(berichtigung=False) | Q(ersetzt__isnull=False),
                name='ck_ust_va_berichtigung_ersetzt',
            ),
        ]
        indexes = [
            models.Index(fields=['objekt', 'status', 'zeitraum_von'], name='idx_ust_va_obj_status_von'),
        ]

    def __str__(self):
        return f"USt-VA {self.zeitraum_von:%m/%Y}–{self.zeitraum_bis:%m/%Y} | {self.zahllast} € [{self.status}]"


class UStFinanzamtZahlung(models.Model):
    """Zahlung ans bzw. Erstattung vom Finanzamt zu einem Voranmeldungszeitraum (Stufe 5a-2b).

    Anlage und Storno: ``services/ust_finanzamt_zahlung_service`` (Stufe 5a-2b, E-Banking-Zweig ``ust_finanzamt``). Der offene Posten
    haengt am ZEITRAUM (nicht an der Voranmeldung): eine Berichtigung muss nichts umhaengen.
    Vorzeichen von ``betrag``: positiv = Zahlung an das Finanzamt (Bankausgang), negativ = Erstattung (Bankeingang);
    ``offener Betrag = zahllast - Summe(betrag)`` der aktiven Zahlungen.
    """
    STATUS_CHOICES = [
        ('aktiv',     'Aktiv'),
        ('storniert', 'Storniert'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='ust_finanzamt_zahlungen')
    zeitraum_von = models.DateField()
    zeitraum_bis = models.DateField()
    kontoumsatz = models.ForeignKey(
        Kontoumsatz, on_delete=models.PROTECT, related_name='ust_finanzamt_zahlungen',
        help_text='Bankbewegung; je Kontoumsatz hoechstens eine aktive Zahlung (nach einem Storno ist er wieder buchbar).',
    )
    buchung = models.OneToOneField(Buchung, on_delete=models.PROTECT, related_name='ust_finanzamt_zahlung')
    betrag = models.DecimalField(max_digits=12, decimal_places=2, help_text='Mit Vorzeichen: positiv = Zahlung, negativ = Erstattung.')
    datum = models.DateField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='aktiv')
    storno_buchung = models.ForeignKey(Buchung, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    storniert_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    storniert_am = models.DateTimeField(null=True, blank=True)
    storno_grund = models.TextField(blank=True)
    erstellt_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    erstellt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = 'USt-Finanzamt-Zahlung'
        verbose_name_plural = 'USt-Finanzamt-Zahlungen'
        ordering            = ['-datum', '-erstellt_am']
        constraints = [
            models.UniqueConstraint(
                fields=['kontoumsatz'], condition=Q(status='aktiv'),
                name='uniq_ust_fa_zahlung_ku_aktiv',
            ),
            models.CheckConstraint(condition=~Q(betrag=0), name='ck_ust_fa_zahlung_betrag_nicht_null'),
            models.CheckConstraint(condition=Q(zeitraum_bis__gt=models.F('zeitraum_von')), name='ck_ust_fa_zahlung_zeitraum'),
            models.CheckConstraint(
                condition=Q(status='aktiv') | (Q(storniert_am__isnull=False) & ~Q(storno_grund='')),
                name='ck_ust_fa_zahlung_storno_grund',
            ),
        ]
        indexes = [
            models.Index(fields=['objekt', 'zeitraum_von', 'status'], name='idx_ust_fa_obj_von_status'),
        ]

    def __str__(self):
        return f"USt-Finanzamt-Zahlung {self.datum} | {self.betrag} € [{self.status}]"


# ---------------------------------------------------------------------------
# Vorsteuer-Schluessel ZH/SEV (Stufe 5c-1, § 15 Abs. 4 UStG) — OHNE Buchungswirkung
# ---------------------------------------------------------------------------

class VorsteuerSchluesselQuerySet(models.QuerySet):
    """``update``/``bulk_update`` duerfen die festgestellten Inhalte nicht aendern (nur Statuswechsel).

    Die Pruefung liegt im Service (``vorsteuer_schluessel_service``); ``save`` ruft ihn ebenfalls auf.
    """

    def update(self, **kwargs):
        from apps.buchhaltung.services.vorsteuer_schluessel_service import pruefe_update_felder
        pruefe_update_felder(kwargs)
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, *args, **kwargs):
        from apps.buchhaltung.services.vorsteuer_schluessel_service import pruefe_update_felder
        pruefe_update_felder({feld: None for feld in fields})
        return super().bulk_update(objs, fields, *args, **kwargs)


class VorsteuerSchluessel(models.Model):
    """Festgestellte Vorsteuer-Quote eines ZH/SEV-Objekts fuer ein Kalenderjahr (§ 15 Abs. 4 UStG).

    Je (Objekt, Jahr, Art) hoechstens EIN aktiver Schluessel; eine neue Feststellung setzt den bisherigen auf
    ``ersetzt`` (Versionshistorie), ein Storno auf ``storniert`` (der Vorgaenger wird nicht reaktiviert). Inhalte
    (Quote, Methode, Herkunft, Grundlage, Art, Jahr, Objekt) werden nach der Anlage nie geaendert — nur der Status.
    ``grundlage`` ist der Berechnungs-Snapshot (je Einheit Flaeche, steuerpflichtige Tage, Vertraege). Stufe 5c-1:
    der Schluessel hat noch KEINE Buchungswirkung (kommt mit 5c-2). Logik: ``services/vorsteuer_schluessel_service``.
    """
    ART_CHOICES = [
        ('vorlaeufig', 'Vorläufig (Jahresbeginn/Freigabe)'),
        ('endgueltig', 'Endgültig (nach Jahresende)'),
    ]
    HERKUNFT_CHOICES = [
        ('auto',    'Automatisch berechnet'),
        ('manuell', 'Manuell festgelegt'),
    ]
    METHODE_CHOICES = [
        ('flaeche',          'Flächenschlüssel (automatisch, zeitanteilig)'),
        ('flaeche_manuell',  'Flächenschlüssel (manuell)'),
        ('umsatz',           'Umsatzschlüssel (manuell)'),
        ('sonstig',          'Sonstiger Schlüssel (manuell)'),
    ]
    STATUS_CHOICES = [
        ('aktiv',     'Aktiv'),
        ('ersetzt',   'Ersetzt'),
        ('storniert', 'Storniert'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='vorsteuer_schluessel')
    jahr = models.IntegerField(help_text='Kalenderjahr (= Wirtschaftsjahr).')
    art = models.CharField(max_length=12, choices=ART_CHOICES)
    herkunft = models.CharField(max_length=8, choices=HERKUNFT_CHOICES)
    methode = models.CharField(max_length=16, choices=METHODE_CHOICES)
    quote = models.DecimalField(max_digits=5, decimal_places=2, help_text='Abziehbarer Anteil in Prozent (0,00-100,00).')
    flaeche_steuerpflichtig_tage = models.DecimalField(
        max_digits=16, decimal_places=4, null=True, blank=True,
        help_text='Summe Flaeche x steuerpflichtige Tage (nur Methode flaeche).',
    )
    flaeche_gesamt_tage = models.DecimalField(
        max_digits=16, decimal_places=4, null=True, blank=True,
        help_text='Summe Flaeche x Tage des Jahres (nur Methode flaeche).',
    )
    grundlage = models.JSONField(
        default=dict, blank=True,
        help_text='Snapshot der Berechnung: je Einheit einheit_id, flaechennummer, flaeche, flaeche_quelle, '
                  'steuerpflichtige_tage, tage, vertrag_ids; dazu Modus, Stichtag, Hinweise.',
    )
    begruendung = models.TextField(blank=True, help_text='Pflicht bei manueller Herkunft (mindestens 20 Zeichen).')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='aktiv')
    ersetzt = models.ForeignKey(
        'self', on_delete=models.PROTECT, null=True, blank=True, related_name='ersetzt_durch',
        help_text='Der Schluessel, den diese Feststellung abgeloest hat (Vorgaenger).',
    )
    storno_grund = models.TextField(blank=True)
    storniert_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    storniert_am = models.DateTimeField(null=True, blank=True)
    festgestellt_am = models.DateField(help_text='Datum der Feststellung.')
    erstellt_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    erstellt_am = models.DateTimeField(auto_now_add=True)

    objects = VorsteuerSchluesselQuerySet.as_manager()

    class Meta:
        verbose_name        = 'Vorsteuer-Schlüssel'
        verbose_name_plural = 'Vorsteuer-Schlüssel'
        ordering            = ['-jahr', 'art', '-erstellt_am']
        constraints = [
            models.UniqueConstraint(
                fields=['objekt', 'jahr', 'art'], condition=Q(status='aktiv'),
                name='uq_vstschl_aktiv',
            ),
            models.CheckConstraint(
                condition=Q(quote__gte=0) & Q(quote__lte=100), name='ck_vstschl_quote_bereich',
            ),
            models.CheckConstraint(
                condition=Q(art__in=['vorlaeufig', 'endgueltig']), name='ck_vstschl_art_gueltig',
            ),
            models.CheckConstraint(
                condition=Q(herkunft__in=['auto', 'manuell']), name='ck_vstschl_herkunft_gueltig',
            ),
            models.CheckConstraint(
                condition=Q(methode__in=['flaeche', 'flaeche_manuell', 'umsatz', 'sonstig']),
                name='ck_vstschl_methode_gueltig',
            ),
            models.CheckConstraint(
                condition=Q(status__in=['aktiv', 'ersetzt', 'storniert']), name='ck_vstschl_status_gueltig',
            ),
            models.CheckConstraint(
                condition=Q(herkunft='auto') | ~Q(begruendung=''),
                name='ck_vstschl_begruendung_bei_manuell',
            ),
            models.CheckConstraint(
                condition=~Q(herkunft='auto') | Q(methode='flaeche'), name='ck_vstschl_auto_methode',
            ),
        ]
        indexes = [
            models.Index(fields=['objekt', 'jahr', 'art', 'status'], name='idx_vstschl_obj_jahr_art_st'),
        ]

    def save(self, *args, **kwargs):
        # Unveraenderlichkeit (nur Statuswechsel aktiv -> ersetzt/storniert): expliziter Service-Aufruf, kein Signal.
        from apps.buchhaltung.services.vorsteuer_schluessel_service import pruefe_schluessel_unveraenderlich
        pruefe_schluessel_unveraenderlich(self)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Vorsteuer-Schlüssel {self.jahr} {self.art} | {self.quote} % [{self.status}]"


# ---------------------------------------------------------------------------
# Jahresausgleich der Vorsteuer-Aufteilung ZH/SEV (Stufe 5c-4, § 15 Abs. 4 UStG)
# ---------------------------------------------------------------------------

class VorsteuerAusgleichQuerySet(models.QuerySet):
    """Ein verbuchter Ausgleich aendert nur Status/Storno-Felder; ``update``/``bulk_update`` pruefen das, ``delete`` ist gesperrt.

    Die Pruefungen liegen im Service (``vorsteuer_ausgleich_service``); ``save`` ruft ihn ebenfalls auf.
    """

    def update(self, **kwargs):
        from apps.buchhaltung.services.vorsteuer_ausgleich_service import pruefe_ausgleich_update_felder
        pruefe_ausgleich_update_felder(kwargs)
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, *args, **kwargs):
        from apps.buchhaltung.services.vorsteuer_ausgleich_service import pruefe_ausgleich_update_felder
        pruefe_ausgleich_update_felder({feld: None for feld in fields})
        return super().bulk_update(objs, fields, *args, **kwargs)

    def delete(self):
        from apps.buchhaltung.services.vorsteuer_ausgleich_service import pruefe_nicht_loeschbar
        pruefe_nicht_loeschbar()
        return super().delete()


class VorsteuerAusgleich(models.Model):
    """Verbuchter Jahresausgleich der anteiligen Vorsteuer eines ZH/SEV-Objekts fuer ein Kalenderjahr (§ 15 Abs. 4 UStG).

    Je (Objekt, Jahr) hoechstens EIN aktiver (``verbucht``) Ausgleich. Er gleicht die mit der vorlaeufigen Quote abgezogene Vorsteuer
    auf die endgueltige Quote aus: je Bruendel (Aufwandskonto x Steuersatz) EINE Buchung 1576 <-> Aufwandskonto zum 31.12. des Jahres
    (``Buchung.vorsteuer_ausgleich``). Nach der Anlage aendern sich nur Status und Storno-Felder; Storno = Gegenbuchungen, der
    Ausgleich bleibt als ``storniert`` stehen (``ersetzt`` verweist bei einer Neuverbuchung auf den Vorgaenger). ``ergebnis`` ist der
    Snapshot der Vorschau (Buendel, Hinweise). Stufe 5c-4a: Modell und reine Berechnung; 5c-4b: Verbuchen/Storno (Service).
    Logik: ``services/vorsteuer_ausgleich_service``.
    """
    STATUS_CHOICES = [
        ('verbucht',  'Verbucht'),
        ('storniert', 'Storniert'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='vorsteuer_ausgleiche')
    jahr = models.SmallIntegerField(help_text='Ausgleichsjahr (Kalenderjahr = Wirtschaftsjahr); Buchungsdatum der Beine ist der 31.12.')
    schluessel_endgueltig = models.ForeignKey(
        'VorsteuerSchluessel', on_delete=models.PROTECT, related_name='ausgleiche',
        help_text='Der aktive endgueltige Vorsteuer-Schluessel des Jahres, dessen Quote ausgeglichen wurde.',
    )
    quote_endgueltig = models.DecimalField(
        max_digits=5, decimal_places=2, help_text='Snapshot der endgueltigen Quote (Prozent, 0,00-100,00).',
    )
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='verbucht')
    vorschau_hash = models.CharField(max_length=64, help_text='Hash der Vorschau, auf deren Grundlage verbucht wurde.')
    summe_vst_gebucht = models.DecimalField(max_digits=12, decimal_places=2, help_text='Σ gebuchte Vorsteuer der Bewegungen (mit Vorzeichen).')
    summe_vst_soll = models.DecimalField(max_digits=12, decimal_places=2, help_text='Σ Vorsteuer nach der endgueltigen Quote (mit Vorzeichen).')
    summe_differenz = models.DecimalField(max_digits=12, decimal_places=2, help_text='Soll minus gebucht = Σ der Berichtigung auf 1576.')
    anzahl_rechnungen = models.PositiveIntegerField(default=0)
    ergebnis = models.JSONField(default=dict, blank=True, help_text='Snapshot der Vorschau (``AusgleichVorschau.als_dict()``).')
    belegnr = models.CharField(
        max_length=50, blank=True,
        help_text='Belegnummern-Praefix VSTA-{Jahr}-{Objektnummer}; die Buchungen tragen zusaetzlich -{lfd:02d} (Stufe 5c-4b).',
    )
    ersetzt = models.ForeignKey(
        'self', on_delete=models.PROTECT, null=True, blank=True, related_name='ersetzt_durch',
        help_text='Bei Neuverbuchung nach einem Storno: der stornierte Ausgleich, den dieser ersetzt.',
    )
    erstellt_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    erstellt_am = models.DateTimeField(auto_now_add=True)
    storniert_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    storniert_am = models.DateTimeField(null=True, blank=True)
    storno_grund = models.TextField(blank=True)

    objects = VorsteuerAusgleichQuerySet.as_manager()

    class Meta:
        verbose_name        = 'Vorsteuer-Jahresausgleich'
        verbose_name_plural = 'Vorsteuer-Jahresausgleiche'
        ordering            = ['-jahr', '-erstellt_am']
        constraints = [
            models.UniqueConstraint(
                fields=['objekt', 'jahr'], condition=Q(status='verbucht'), name='uq_vst_ausgleich_aktiv',
            ),
            models.CheckConstraint(condition=Q(jahr__gte=2000) & Q(jahr__lte=2100), name='ck_vst_ausgleich_jahr'),
            models.CheckConstraint(
                condition=Q(quote_endgueltig__gte=0) & Q(quote_endgueltig__lte=100), name='ck_vst_ausgleich_quote',
            ),
            models.CheckConstraint(
                condition=Q(summe_differenz=models.F('summe_vst_soll') - models.F('summe_vst_gebucht')),
                name='ck_vst_ausgleich_summe_differenz',
            ),
            # verbucht <=> nicht storniert; storniert verlangt Zeitpunkt und Grund (schliesst zugleich ungueltige Status aus).
            models.CheckConstraint(
                condition=(
                    (Q(status='verbucht') & Q(storniert_am__isnull=True))
                    | (Q(status='storniert') & Q(storniert_am__isnull=False) & ~Q(storno_grund=''))
                ),
                name='ck_vst_ausgleich_storno',
            ),
        ]
        indexes = [
            models.Index(fields=['objekt', 'jahr', 'status'], name='idx_vst_ausgleich_obj_jahr_st'),
        ]

    def save(self, *args, **kwargs):
        # Unveraenderlichkeit (nur Status/Storno-Felder): expliziter Service-Aufruf, kein Signal.
        from apps.buchhaltung.services.vorsteuer_ausgleich_service import pruefe_ausgleich_unveraenderlich
        pruefe_ausgleich_unveraenderlich(self)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from apps.buchhaltung.services.vorsteuer_ausgleich_service import pruefe_nicht_loeschbar
        pruefe_nicht_loeschbar()
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"Vorsteuer-Ausgleich {self.jahr} | {self.quote_endgueltig} % | Δ {self.summe_differenz} € [{self.status}]"


class VorsteuerAusgleichPositionQuerySet(models.QuerySet):
    """Positionen sind nach der Anlage vollstaendig unveraenderlich: ``update``/``bulk_update``/``delete`` sind gesperrt."""

    def update(self, **kwargs):
        from apps.buchhaltung.services.vorsteuer_ausgleich_service import pruefe_position_update
        pruefe_position_update()
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, *args, **kwargs):
        from apps.buchhaltung.services.vorsteuer_ausgleich_service import pruefe_position_update
        pruefe_position_update()
        return super().bulk_update(objs, fields, *args, **kwargs)

    def delete(self):
        from apps.buchhaltung.services.vorsteuer_ausgleich_service import pruefe_nicht_loeschbar
        pruefe_nicht_loeschbar()
        return super().delete()


class VorsteuerAusgleichPosition(models.Model):
    """Nebenbuch-Zeile eines Jahresausgleichs: eine Bewegung (Freigabe oder Skonto) einer Rechnungsposition.

    Auch Differenz 0 wird gespeichert (lueckenloser Nachweis). Alle Betraege MIT Vorzeichen der Bewegung (Gutschrift und Skonto
    negativ): ``differenz = vst_soll - vst_gebucht``; ``basis_ust`` ist die USt, auf die die Quote angewendet wird (USt der Position bzw.
    USt-Anteil des Skontos, ohne Vorzeichen). ``aufwandskonto`` ist das Konto im Wirtschaftsjahr des Ausgleichs; fehlt es dort und
    ist die Differenz des Buendels 0 (keine Buchung noetig), steht ersatzweise das Konto der Rechnungsposition (anderes
    Wirtschaftsjahr). Unveraenderlich nach der Anlage.
    """
    BEWEGUNG_CHOICES = [
        ('freigabe', 'Freigabe (Phase 1)'),
        ('skonto',   'Skonto (Phase 2)'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    ausgleich = models.ForeignKey(VorsteuerAusgleich, on_delete=models.PROTECT, related_name='positionen')
    rechnung = models.ForeignKey('rechnungen.Rechnung', on_delete=models.PROTECT, related_name='vorsteuer_ausgleich_positionen')
    split = models.ForeignKey(
        'rechnungen.RechnungSplitPosition', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
        help_text='Die Split-Position; leer bei einer Rechnung ohne Splits.',
    )
    position_index = models.PositiveSmallIntegerField(help_text='Index der Position in ``positionen_der_rechnung`` (0-basiert).')
    bewegung = models.CharField(max_length=10, choices=BEWEGUNG_CHOICES)
    quote_jahr = models.SmallIntegerField(help_text='Jahr des Quote-Snapshots der Rechnung (Jahr der Freigabe).')
    aufwandskonto = models.ForeignKey(Konto, on_delete=models.PROTECT, related_name='+')
    ust_satz = models.DecimalField(max_digits=5, decimal_places=2)
    basis_ust = models.DecimalField(max_digits=12, decimal_places=2)
    quote_snapshot = models.DecimalField(max_digits=5, decimal_places=2)
    quote_endgueltig = models.DecimalField(max_digits=5, decimal_places=2)
    vst_gebucht = models.DecimalField(max_digits=12, decimal_places=2)
    vst_soll = models.DecimalField(max_digits=12, decimal_places=2)
    differenz = models.DecimalField(max_digits=12, decimal_places=2)

    objects = VorsteuerAusgleichPositionQuerySet.as_manager()

    class Meta:
        verbose_name        = 'Vorsteuer-Ausgleich-Position'
        verbose_name_plural = 'Vorsteuer-Ausgleich-Positionen'
        ordering            = ['ausgleich_id', 'rechnung_id', 'position_index', 'bewegung']
        constraints = [
            models.UniqueConstraint(
                fields=['ausgleich', 'rechnung', 'position_index', 'bewegung'], name='uq_vst_ausgl_pos_bewegung',
            ),
            models.CheckConstraint(
                condition=Q(differenz=models.F('vst_soll') - models.F('vst_gebucht')), name='ck_vst_ausgl_pos_differenz',
            ),
            models.CheckConstraint(condition=Q(bewegung__in=['freigabe', 'skonto']), name='ck_vst_ausgl_pos_bewegung'),
            models.CheckConstraint(
                condition=(Q(quote_snapshot__gte=0) & Q(quote_snapshot__lte=100)
                           & Q(quote_endgueltig__gte=0) & Q(quote_endgueltig__lte=100)),
                name='ck_vst_ausgl_pos_quote',
            ),
            models.CheckConstraint(condition=Q(basis_ust__gte=0), name='ck_vst_ausgl_pos_basis'),
        ]

    def save(self, *args, **kwargs):
        from apps.buchhaltung.services.vorsteuer_ausgleich_service import pruefe_position_unveraenderlich
        pruefe_position_unveraenderlich(self)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from apps.buchhaltung.services.vorsteuer_ausgleich_service import pruefe_nicht_loeschbar
        pruefe_nicht_loeschbar()
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.bewegung} {self.ust_satz} % | Δ {self.differenz} €"


# ---------------------------------------------------------------------------
# Mietkaution ZH/SEV (Stufe 4f-8a, § 551 BGB): eigenes Nebenbuch je Mietvertrag, Sammelkonto 1650 im Hauptbuch
# ---------------------------------------------------------------------------

class MietKaution(models.Model):
    """Kaution eines Mietvertrags (Stammdaten, Soll-Betrag, Anlageform, Phase). Buchungen liegen in ``MietKautionBewegung``.

    Kein Sollstellungstyp: die Kaution wird nie mit der Miete getilgt und taucht in keiner OP-/Mahnliste auf. Das Hauptbuch
    fuehrt ein Sammelkonto 1650 je Objekt; massgeblich ist das Nebenbuch je Vertrag (Bestand = Summe der Bewegungen).
    ``Mietvertrag.kaution`` ist ein Spiegel von ``soll_betrag`` (nach der Anlage per Serializer gesperrt).
    Logik: ``services/miet_kaution_service``.
    """
    ANLAGEART_CHOICES = [
        ('bar_treuhand_sammel', 'Barkaution, Sammel-Treuhandkonto'),
        ('bar_einzelkonto',     'Barkaution, Einzelkonto'),
        ('sparbuch_verpfaendet', 'Verpfändetes Sparbuch'),
        ('buergschaft',         'Bürgschaft'),
        ('kautionsversicherung', 'Kautionsversicherung'),
        ('sonstige',            'Sonstige'),
    ]
    BAR_ANLAGEARTEN = ('bar_treuhand_sammel', 'bar_einzelkonto')       # nur diese sind buchungsrelevant (Konto 1650)
    PHASE_CHOICES = [
        ('laufend',      'Laufendes Mietverhältnis'),
        ('abrechnung',   'Abrechnungsphase'),
        ('abgeschlossen', 'Abgeschlossen'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    mietvertrag = models.OneToOneField('personen.Mietvertrag', on_delete=models.PROTECT, related_name='mietkaution')
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='miet_kautionen',
                               help_text='Denormalisiert (Objekt des Vertrags) fuer Sperre und Abstimmung.')
    soll_betrag = models.DecimalField(max_digits=12, decimal_places=2, help_text='Vereinbarte Kaution (fuehrend; Spiegel in Mietvertrag.kaution).')
    wohnraum = models.BooleanField(default=False, help_text='Wohnraummiete: § 551 BGB (Obergrenze, drei Raten, Anlagegebot).')
    anlageart = models.CharField(max_length=25, choices=ANLAGEART_CHOICES, default='bar_treuhand_sammel')
    anlage_bank_sachkonto = models.ForeignKey(
        Konto, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
        help_text='Bank-Sachkonto der Anlage (z. B. 18100); wird ueber die Kontonummer in das Wirtschaftsjahr aufgeloest.',
    )
    anlage_iban = models.CharField(max_length=34, blank=True)
    anlage_institut = models.CharField(max_length=120, blank=True)
    anlage_kontonr_text = models.CharField(max_length=60, blank=True)
    phase = models.CharField(max_length=15, choices=PHASE_CHOICES, default='laufend')
    soll_aenderung_grund = models.TextField(
        blank=True, help_text='Begruendung der letzten Aenderung des Soll-Betrags nach der ersten Bewegung (Pflicht).',
    )
    erstellt_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    erstellt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = 'Mietkaution'
        verbose_name_plural = 'Mietkautionen'
        ordering            = ['objekt_id', 'erstellt_am']
        constraints = [
            models.CheckConstraint(condition=Q(soll_betrag__gte=0), name='ck_miet_kaution_soll_nicht_negativ'),
        ]
        indexes = [
            models.Index(fields=['objekt', 'phase'], name='idx_miet_kaution_obj_phase'),
        ]

    def __str__(self):
        return f"Mietkaution {self.mietvertrag_id} | Soll {self.soll_betrag} € [{self.phase}]"


class MietKautionRate(models.Model):
    """Vereinbarte Rate der Kaution (Faelligkeit nur zur Rueckstandsanzeige: nicht mahnbar, nicht per SEPA einziehbar)."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    kaution = models.ForeignKey(MietKaution, on_delete=models.PROTECT, related_name='raten')
    nr = models.PositiveSmallIntegerField()
    faellig_am = models.DateField()
    betrag = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        verbose_name        = 'Mietkaution-Rate'
        verbose_name_plural = 'Mietkaution-Raten'
        ordering            = ['kaution_id', 'nr']
        constraints = [
            models.UniqueConstraint(fields=['kaution', 'nr'], name='uniq_kautrate_kaution_nr'),
            models.CheckConstraint(condition=Q(betrag__gt=0), name='ck_kautrate_betrag_positiv'),
        ]

    def __str__(self):
        return f"Rate {self.nr} {self.faellig_am} | {self.betrag} €"


class MietKautionBewegung(models.Model):
    """Bewegung im Kautions-Nebenbuch (Bestand = Summe ``betrag`` ueber alle Bewegungen, nie negativ).

    ``betrag`` traegt das Vorzeichen der Bestandswirkung: eingang/eroeffnung/zins positiv, verrechnung/rueckzahlung negativ,
    storno das Gegenteil des stornierten Originals. Service-Pfade: eingang/eroeffnung/storno (4f-8a), zins/rueckzahlung/verrechnung (4f-8b).
    Mehrere Zinsbewegungen koennen am selben Kontoumsatz haengen (Sammelverteilung eines Zins-Kontoumsatzes auf mehrere Kautionen).
    """
    TYP_CHOICES = [
        ('eingang',      'Eingang (Zahlung des Mieters)'),
        ('eroeffnung',   'Eröffnungsbestand (Altübernahme)'),
        ('zins',         'Zinsgutschrift'),
        ('verrechnung',  'Verrechnung/Einbehalt'),
        ('rueckzahlung', 'Rückzahlung an den Mieter'),
        ('storno',       'Storno'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    kaution = models.ForeignKey(MietKaution, on_delete=models.PROTECT, related_name='bewegungen')
    typ = models.CharField(max_length=15, choices=TYP_CHOICES)
    betrag = models.DecimalField(max_digits=12, decimal_places=2, help_text='Mit Vorzeichen der Bestandswirkung.')
    datum = models.DateField()
    kontoumsatz = models.ForeignKey(
        Kontoumsatz, on_delete=models.PROTECT, null=True, blank=True, related_name='miet_kaution_bewegungen',
    )
    ohne_kontoumsatz_grund = models.TextField(blank=True, help_text='Pflicht bei einem Eingang ohne Kontoumsatz.')
    miet_zahlung = models.ForeignKey(
        MietZahlung, on_delete=models.PROTECT, null=True, blank=True, related_name='kaution_bewegungen',
        help_text='Nur Verrechnung/Einbehalt (Stufe 4f-8b): die MietZahlung (quelle=kaution), ueber die die Miet-Sollstellungen getilgt werden. '
                  'Wird im selben Vorgang unmittelbar nach der Anlage der Bewegung gesetzt (Kopfbuchung und Bewegung verweisen aufeinander).',
    )
    split_miet_zahlung = models.ForeignKey(
        MietZahlung, on_delete=models.PROTECT, null=True, blank=True, related_name='kaution_split_bewegungen',
        help_text='Nur Eingang aus einer aufgeteilten Ueberweisung (Stufe 4f-8b, Split Kaution + Miete): der Mietanteil derselben '
                  'Ueberweisung. Beide Teile werden nur gemeinsam storniert.',
    )
    storno_von = models.ForeignKey(
        'self', on_delete=models.PROTECT, null=True, blank=True, related_name='stornos',
        help_text='Nur typ=storno: die stornierte Bewegung.',
    )
    storniert_am = models.DateTimeField(
        null=True, blank=True, help_text='Marke am stornierten Original (der Betrag selbst bleibt unveraendert).',
    )
    grund = models.TextField(blank=True, help_text='Begruendung (Pflicht beim Storno).')
    kapest_info = models.CharField(max_length=200, blank=True, help_text='Nur Zinsen (Stufe 4f-8b): Freitext-Hinweis zur Kapitalertragsteuer (z. B. KapESt einbehalten).')
    bestaetigt_am = models.DateTimeField(null=True, blank=True, help_text='Nur Eroeffnung: Zeitpunkt der Pflichtbestaetigung.')
    erstellt_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    erstellt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = 'Mietkaution-Bewegung'
        verbose_name_plural = 'Mietkaution-Bewegungen'
        ordering            = ['kaution_id', 'datum', 'erstellt_am']
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(typ__in=['eingang', 'eroeffnung', 'zins'], betrag__gt=0)
                    | Q(typ__in=['verrechnung', 'rueckzahlung'], betrag__lt=0)
                    | (Q(typ='storno') & ~Q(betrag=0))
                ),
                name='ck_kautbew_vorzeichen',
            ),
            # 4f-8b (Migration 0086): nur eine Verrechnung darf eine miet_zahlung tragen. Bei der Anlage der Verrechnung existiert die
            # MietZahlung noch nicht (ihre Kopfbuchung braucht die Bewegung, siehe miet_zahlung_service); der Service setzt sie im selben
            # Vorgang nach und prueft das Ergebnis.
            models.CheckConstraint(
                condition=Q(typ='verrechnung') | Q(miet_zahlung__isnull=True),
                name='ck_kautbew_verrechnung_mz',
            ),
            models.CheckConstraint(
                condition=Q(typ='eingang') | Q(split_miet_zahlung__isnull=True),
                name='ck_kautbew_split_nur_eingang',
            ),
            # Beleg-Pflicht (4f-8b erweitert um Zins und Rueckzahlung): Kontoumsatz ODER Begruendung.
            models.CheckConstraint(
                condition=~Q(typ__in=['eingang', 'zins', 'rueckzahlung']) | Q(kontoumsatz__isnull=False) | ~Q(ohne_kontoumsatz_grund=''),
                name='ck_kautbew_eingang_beleg',
            ),
            models.CheckConstraint(
                condition=(
                    (Q(typ='storno') & Q(storno_von__isnull=False))
                    | (~Q(typ='storno') & Q(storno_von__isnull=True))
                ),
                name='ck_kautbew_storno_von',
            ),
            models.UniqueConstraint(
                fields=['kaution'], condition=Q(typ='eroeffnung', storniert_am__isnull=True),
                name='uniq_kautbew_eroeffnung_aktiv',
            ),
            models.UniqueConstraint(
                fields=['storno_von'], condition=Q(storno_von__isnull=False),
                name='uniq_kautbew_storno',
            ),
            # Ein Kontoumsatz gehoert hoechstens einer AKTIVEN (nicht stornierten) Kautionsbewegung; eine Storno-Bewegung traegt selbst
            # nie einen Kontoumsatz (der Umsatz bleibt beim stornierten Original, das ``storniert_am`` gesetzt hat).
            # 4f-8b: Zinsbewegungen sind ausgenommen (Sammelverteilung: mehrere Zinsbewegungen am selben Kontoumsatz, je Kaution aber nur eine).
            models.UniqueConstraint(
                fields=['kontoumsatz'], condition=Q(kontoumsatz__isnull=False, storniert_am__isnull=True) & ~Q(typ='zins'),
                name='uniq_kautbew_kontoumsatz_aktiv',
            ),
            models.UniqueConstraint(
                fields=['kontoumsatz', 'kaution'], condition=Q(typ='zins', kontoumsatz__isnull=False, storniert_am__isnull=True),
                name='uniq_kautbew_zins_ku_kaution_aktiv',
            ),
            models.CheckConstraint(
                condition=~Q(typ='storno') | Q(kontoumsatz__isnull=True),
                name='ck_kautbew_storno_ohne_kontoumsatz',
            ),
        ]
        indexes = [
            models.Index(fields=['kaution', 'datum'], name='idx_kautbew_kaution_datum'),
        ]

    def __str__(self):
        return f"Kaution {self.typ} {self.datum} | {self.betrag} €"


# ---------------------------------------------------------------------------
# Guthaben-Auszahlung an Mieter ZH/SEV (Stufe GA): dokumentiert eine bereits ausgefuehrte Ueberweisung (kein pain.001).
# Buchung: Soll Personenkonto / Haben Bank (BA 019 'GH-AUS'); die Fachlogik liegt in ``services/miet_guthaben_auszahlung_service``.
# ---------------------------------------------------------------------------

class MietGuthabenAuszahlung(models.Model):
    """Auszahlung von Mieterguthaben (nicht zugeordneter Rest aktiver Mietzahlungen) an den Mieter. Aktiv = ``status='aktiv'``.

    Beleg: ausgehender Kontoumsatz ODER (ohne Kontoumsatz) eine Pflichtbegruendung. Die Quellzahlungen stehen in ``teile``;
    ``MietZahlung.betrag_ausgezahlt`` ist der Cache der Teile aktiver Auszahlungen. Storno: Gegenbuchung (BA 098) + Teile zurueck.
    """
    STATUS_CHOICES = [
        ('aktiv',     'Aktiv'),
        ('storniert', 'Storniert'),
    ]

    id            = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt        = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='miet_guthaben_auszahlungen')
    personenkonto = models.ForeignKey(Personenkonto, on_delete=models.PROTECT, related_name='miet_guthaben_auszahlungen')
    mietvertrag   = models.ForeignKey('personen.Mietvertrag', on_delete=models.PROTECT, related_name='miet_guthaben_auszahlungen')
    betrag        = models.DecimalField(max_digits=12, decimal_places=2)
    datum         = models.DateField()
    # FK statt OneToOne: nach dem Storno (ohne Ruecklauf) faellt der Umsatz auf offen zurueck und darf erneut gebucht werden, die Verknuepfung
    # bleibt als Nachweis stehen; Eindeutigkeit nur unter AKTIVEN Auszahlungen (``uniq_miet_gh_ausz_ku_aktiv``).
    kontoumsatz   = models.ForeignKey(
        Kontoumsatz, on_delete=models.PROTECT, null=True, blank=True, related_name='miet_guthaben_auszahlungen',
    )
    ohne_kontoumsatz_grund = models.TextField(blank=True, help_text='Pflicht (>= 10 Zeichen) ohne Kontoumsatz.')
    empfaenger_iban = models.CharField(max_length=34, blank=True)
    empfaenger_name = models.CharField(max_length=140, blank=True)
    verwendungszweck = models.CharField(max_length=140, blank=True)
    abweichender_empfaenger_begruendung = models.TextField(
        blank=True, help_text='Pflicht (>= 10 Zeichen), wenn die IBAN des Kontoumsatzes nicht zum Mieter gehoert.',
    )
    trotz_offener_posten = models.BooleanField(default=False, help_text='Bestaetigung: ausgezahlt trotz faelliger offener Posten.')
    buchung       = models.OneToOneField(Buchung, on_delete=models.PROTECT, related_name='+')
    status        = models.CharField(max_length=10, choices=STATUS_CHOICES, default='aktiv')
    storniert_am  = models.DateTimeField(null=True, blank=True)
    storniert_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    storno_grund  = models.TextField(blank=True)
    storno_buchung = models.ForeignKey(Buchung, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    ruecklauf_kontoumsatz = models.OneToOneField(
        Kontoumsatz, on_delete=models.PROTECT, null=True, blank=True, related_name='miet_guthaben_ruecklauf',
        help_text='Eingang, mit dem eine zurueckgelaufene Ueberweisung beim Storno gegengebucht wurde.',
    )
    idempotenz_schluessel = models.UUIDField(null=True, blank=True, unique=True)
    erstellt_am   = models.DateTimeField(auto_now_add=True)
    erstellt_von  = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')

    class Meta:
        verbose_name        = 'Guthaben-Auszahlung (Mieter)'
        verbose_name_plural = 'Guthaben-Auszahlungen (Mieter)'
        ordering            = ['-datum', '-erstellt_am']
        constraints = [
            models.CheckConstraint(condition=Q(betrag__gt=0), name='ck_miet_gh_ausz_betrag_positiv'),
            # Beleg: genau einer von beiden (Kontoumsatz ODER Begruendung >= 10 Zeichen).
            models.CheckConstraint(
                condition=(
                    (Q(kontoumsatz__isnull=False) & Q(LessThan(Length('ohne_kontoumsatz_grund'), 10)))
                    | (Q(kontoumsatz__isnull=True) & Q(GreaterThanOrEqual(Length('ohne_kontoumsatz_grund'), 10)))
                ),
                name='ck_miet_gh_ausz_beleg',
            ),
            models.CheckConstraint(
                condition=(
                    (Q(status='aktiv') & Q(storniert_am__isnull=True) & Q(storno_buchung__isnull=True))
                    | (Q(status='storniert') & Q(storniert_am__isnull=False) & Q(storno_buchung__isnull=False))
                ),
                name='ck_miet_gh_ausz_storno_status',
            ),
            models.CheckConstraint(
                condition=Q(ruecklauf_kontoumsatz__isnull=True) | Q(status='storniert'),
                name='ck_miet_gh_ausz_ruecklauf_storno',
            ),
            models.UniqueConstraint(
                fields=['kontoumsatz'], condition=Q(kontoumsatz__isnull=False, status='aktiv'),
                name='uniq_miet_gh_ausz_ku_aktiv',
            ),
        ]
        indexes = [
            models.Index(fields=['personenkonto', 'datum'], name='idx_miet_gh_ausz_pk_datum'),
        ]

    def __str__(self):
        return f"Guthaben-Auszahlung {self.datum} | {self.betrag} € [{self.status}]"


class MietGuthabenAuszahlungTeil(models.Model):
    """Anteil einer Guthaben-Auszahlung je Quellzahlung (FIFO). Die Teile aktiver Auszahlungen speisen ``MietZahlung.betrag_ausgezahlt``."""
    id         = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    auszahlung = models.ForeignKey(MietGuthabenAuszahlung, on_delete=models.PROTECT, related_name='teile')
    zahlung    = models.ForeignKey(MietZahlung, on_delete=models.PROTECT, related_name='auszahlungsteile')
    betrag     = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        verbose_name        = 'Guthaben-Auszahlung Teil'
        verbose_name_plural = 'Guthaben-Auszahlung Teile'
        ordering            = ['auszahlung_id', 'id']
        constraints = [
            models.CheckConstraint(condition=Q(betrag__gt=0), name='ck_miet_gh_ausz_teil_positiv'),
            models.UniqueConstraint(fields=['auszahlung', 'zahlung'], name='uniq_miet_gh_ausz_teil'),
        ]

    def __str__(self):
        return f"Auszahlungsteil {self.betrag} € → {self.zahlung_id}"


# ---------------------------------------------------------------------------
# Auto-Buchung Mieterzahlungen ZH/SEV (Stufe 4f-9a): Protokoll von Laeufen, Entscheidungen je Kontoumsatz und Moduswechseln.
# In 4f-9a wird NICHTS gebucht (nur Probelauf); die Fachlogik liegt in ``services/miet_autobuchung_service``.
# ---------------------------------------------------------------------------

class MietAutobuchungLauf(models.Model):
    """Protokoll eines Auto-Buchungs-Laufs je Objekt. Wird nur angelegt, wenn mindestens ein Umsatz geprueft wurde."""
    AUSLOESER_CHOICES = [
        ('import',   'Nach Kontoauszug-Import'),
        ('manuell',  'Manuell (Lauf jetzt)'),
        ('zeitplan', 'Zeitplan (Nachzuegler)'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='miet_autobuchung_laeufe')
    ausloeser = models.CharField(max_length=10, choices=AUSLOESER_CHOICES)
    modus = models.CharField(max_length=10, help_text='Modus des Objekts zu Beginn des Laufs (probelauf|scharf).')
    regel_version = models.CharField(max_length=20, blank=True)
    gestartet_am = models.DateTimeField()
    beendet_am = models.DateTimeField(null=True, blank=True)
    ausgeloest_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text='Nur bei manuellem Lauf.',
    )
    anzahl_geprueft = models.PositiveIntegerField(default=0)
    anzahl_wuerde_buchen = models.PositiveIntegerField(default=0)
    anzahl_gebucht = models.PositiveIntegerField(default=0)
    anzahl_abgelehnt = models.PositiveIntegerField(default=0)
    anzahl_fehler = models.PositiveIntegerField(default=0)
    abgebrochen = models.BooleanField(default=False, help_text='Schutzschalter: zu viele Fehler, der Lauf fuer das Objekt wurde abgebrochen.')
    abbruch_grund = models.CharField(max_length=60, blank=True)

    class Meta:
        verbose_name        = 'Auto-Buchung Lauf (Miete)'
        verbose_name_plural = 'Auto-Buchung Laeufe (Miete)'
        ordering            = ['-gestartet_am']
        indexes = [
            models.Index(fields=['objekt', 'gestartet_am'], name='idx_autobuchung_lauf_obj_start'),
        ]

    def __str__(self):
        return f"Auto-Buchung-Lauf {self.gestartet_am:%Y-%m-%d %H:%M} [{self.ausloeser}] geprueft {self.anzahl_geprueft}"


class MietAutobuchungEntscheid(models.Model):
    """Entscheidung der Auto-Buchung zu EINEM Kontoumsatz (OneToOne; eine Neupruefung aktualisiert die Zeile, es entsteht keine neue).

    ``ergebnis``: ``wuerde_buchen`` (Probelauf), ``gebucht`` (ab 4f-9b), ``abgelehnt`` (``gruende`` nennt die maschinenlesbaren Grundcodes),
    ``fehler``, ``rueckgaengig`` (ab 4f-9b). ``gesperrt``: dieser Umsatz wird nie wieder automatisch gebucht.
    """
    MODUS_CHOICES = [('probelauf', 'Probelauf'), ('scharf', 'Scharf')]
    ERGEBNIS_CHOICES = [
        ('wuerde_buchen', 'Würde buchen (Probelauf)'),
        ('gebucht',       'Automatisch gebucht'),
        ('abgelehnt',     'Abgelehnt (bleibt Vorschlag)'),
        ('fehler',        'Fehler'),
        ('rueckgaengig',  'Rückgängig gemacht'),
    ]
    ABGLEICH_CHOICES = [
        ('',               'Noch nicht verglichen'),
        ('gleich',         'Manuelle Buchung entspricht dem Plan'),
        ('anderes_konto',  'Manuell auf ein anderes Konto gebucht'),
        ('anderer_betrag', 'Manuelle Tilgung weicht vom Plan ab'),
        ('nicht_gebucht',  'Noch nicht manuell gebucht'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    kontoumsatz = models.OneToOneField(Kontoumsatz, on_delete=models.PROTECT, related_name='autobuchung_entscheid')
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='miet_autobuchung_entscheide')
    personenkonto = models.ForeignKey(
        Personenkonto, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
        help_text='Vorgeschlagenes Mieterkonto zum Zeitpunkt der letzten Pruefung.',
    )
    lauf = models.ForeignKey(MietAutobuchungLauf, on_delete=models.SET_NULL, null=True, blank=True, related_name='entscheide')
    modus = models.CharField(max_length=10, choices=MODUS_CHOICES)
    ergebnis = models.CharField(max_length=15, choices=ERGEBNIS_CHOICES)
    gruende = models.JSONField(default=list, blank=True, help_text='Liste maschinenlesbarer Grundcodes (leer bei wuerde_buchen/gebucht).')
    signale = models.JSONField(default=list, blank=True)
    plan = models.JSONField(null=True, blank=True, help_text='Tilgungsplan: Sollstellungen, Netto/USt je Position, Datum, Wirtschaftsjahr.')
    regel_version = models.CharField(max_length=20, blank=True)
    miet_zahlung = models.OneToOneField(
        MietZahlung, on_delete=models.PROTECT, null=True, blank=True, related_name='autobuchung_entscheid',
        help_text='Die automatisch erzeugte Zahlung (ab 4f-9b).',
    )
    zuletzt_geprueft_am = models.DateTimeField()
    anzahl_pruefungen = models.PositiveIntegerField(default=1)
    geprueft_am = models.DateTimeField(null=True, blank=True, help_text='Menschlicher Pruefvermerk (ab 4f-9b).')
    geprueft_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    rueckgaengig_am = models.DateTimeField(null=True, blank=True)
    rueckgaengig_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    gesperrt = models.BooleanField(default=False, help_text='True: dieser Umsatz wird nie wieder automatisch gebucht.')
    abgleich = models.CharField(max_length=15, choices=ABGLEICH_CHOICES, blank=True, default='')
    abgleich_am = models.DateTimeField(null=True, blank=True)
    erstellt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = 'Auto-Buchung Entscheid (Miete)'
        verbose_name_plural = 'Auto-Buchung Entscheide (Miete)'
        ordering            = ['-zuletzt_geprueft_am']
        constraints = [
            models.CheckConstraint(
                condition=~Q(ergebnis='gebucht') | Q(miet_zahlung__isnull=False), name='ck_autobuchung_gebucht_zahlung',
            ),
            models.CheckConstraint(
                condition=~Q(ergebnis='rueckgaengig') | Q(rueckgaengig_am__isnull=False), name='ck_autobuchung_rueckgaengig_am',
            ),
        ]
        indexes = [
            models.Index(fields=['objekt', 'ergebnis'], name='idx_autobuchung_ent_obj_erg'),
            models.Index(fields=['objekt', 'zuletzt_geprueft_am'], name='idx_autobuchung_ent_obj_zeit'),
        ]

    def __str__(self):
        return f"Auto-Buchung {self.kontoumsatz_id} [{self.modus}/{self.ergebnis}]"


class MietAutobuchungEinstellungsprotokoll(models.Model):
    """Unveraenderliches Protokoll jeder Aenderung des Auto-Buchungs-Modus eines Objekts (wer, wann, von/nach, warum)."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='miet_autobuchung_einstellungen')
    modus_alt = models.CharField(max_length=10)
    modus_neu = models.CharField(max_length=10)
    geaendert_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    geaendert_am = models.DateTimeField(auto_now_add=True)
    begruendung = models.TextField(blank=True)

    class Meta:
        verbose_name        = 'Auto-Buchung Einstellungsprotokoll (Miete)'
        verbose_name_plural = 'Auto-Buchung Einstellungsprotokolle (Miete)'
        ordering            = ['-geaendert_am']

    def save(self, *args, **kwargs):
        from apps.buchhaltung.services.miet_autobuchung_service import pruefe_protokoll_unveraenderlich
        pruefe_protokoll_unveraenderlich(self)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from apps.buchhaltung.services.miet_autobuchung_service import pruefe_protokoll_nicht_loeschbar
        pruefe_protokoll_nicht_loeschbar()
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"Auto-Buchung {self.modus_alt} -> {self.modus_neu} ({self.geaendert_am:%Y-%m-%d %H:%M})"


# ---------------------------------------------------------------------------
# Betriebskostenabrechnung Mieter (Phase 6b): Lauf und Ergebnis. 6b-1: Abrechnung, Kostenposition, Nutzungsabschnitt; 6b-2: Mieterabrechnung und
# Mieterposition (Verteilung auf Mieter, Vorauszahlungen, Ergebnis). NICHTS davon bucht. Fachlogik: ``services/bk_abrechnung_service`` (Guards),
# ``bk_kostenermittlung_service``, ``bk_nutzungsabschnitt_service``, ``bk_verteilung_service``, ``bk_vorauszahlung_service``, ``bk_berechnung_service``.
# ---------------------------------------------------------------------------

class BKAbrechnungKindQuerySet(models.QuerySet):
    """Massen-Schreibpfade der Kindtabellen einer BK-Abrechnung (``bulk_create``/``update``/``delete``) umgehen ``Model.save``/``delete``;
    die Unveraenderlichkeit ab Status 'verbucht' gilt hier ebenfalls (explizit, kein Signal). Das Loeschen einer ganzen Abrechnung
    (Cascade) laeuft nicht ueber diese Methoden; ``MietBKAbrechnung.delete`` ist selbst geschuetzt."""
    ABRECHNUNG_ID_PFAD = 'abrechnung_id'

    def _pruefe(self):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_aenderbar
        for abrechnung_id in set(self.values_list(self.ABRECHNUNG_ID_PFAD, flat=True)):
            pruefe_bk_aenderbar(abrechnung_id)

    def bulk_create(self, objs, *args, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_aenderbar
        objs = list(objs)
        for abrechnung_id in {o.abrechnung_id_fuer_guard() for o in objs}:
            pruefe_bk_aenderbar(abrechnung_id)
        return super().bulk_create(objs, *args, **kwargs)

    def update(self, **kwargs):
        self._pruefe()
        return super().update(**kwargs)

    def delete(self):
        self._pruefe()
        return super().delete()


class BKMieterpositionQuerySet(BKAbrechnungKindQuerySet):
    ABRECHNUNG_ID_PFAD = 'mieterabrechnung__abrechnung_id'


class BKMieterabrechnungQuerySet(BKAbrechnungKindQuerySet):
    """Mieterabrechnung (6c-1): ``update`` folgt der Whitelist ab Kopfstatus verbucht/versendet (``pruefe_bk_mieterabrechnung_update``);
    ``bulk_create``/``delete`` bleiben ab 'verbucht' ganz gesperrt (geerbt)."""

    def update(self, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_mieterabrechnung_update
        pruefe_bk_mieterabrechnung_update(self, kwargs)
        return models.QuerySet.update(self, **kwargs)


class MietBKAbrechnungQuerySet(models.QuerySet):
    """Massen-Schreibpfade am Abrechnungskopf: ``update()`` (auch ``bulk_update``) und ``delete()`` umgehen ``Model.save``/``delete`` und werden deshalb
    hier ueber dieselben Service-Regeln gesperrt (explizit, kein Signal): ``update`` an festen Zeilen nur mit den erlaubten Feldern/Uebergaengen,
    ``delete`` nur, wenn alle betroffenen Zeilen im Entwurf sind."""

    def update(self, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_kopf_update
        pruefe_bk_kopf_update(self, kwargs)
        return super().update(**kwargs)

    def delete(self):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_kopf_loeschbar
        pruefe_bk_kopf_loeschbar(self)
        return super().delete()


class MietBKAbrechnung(models.Model):
    """Kopf einer Betriebskostenabrechnung Mieter: ein Objekt (ZH/SEV), ein Zeitraum (hoechstens 12 Monate im Wirtschaftsjahr), eine Version.

    Status: entwurf -> berechnet -> geprueft -> verbucht -> versendet; storniert/ersetzt sind Endzustaende. 6b-2: 'berechnet'/'geprueft'
    (``bk_berechnung_service``); verbucht/versendet kommen in 6c. Ab 'verbucht' sind Kopf (bis auf die Statusuebergaenge), Positionen, Abschnitte und Mieterabrechnungen unveraenderlich
    (``pruefe_bk_aenderbar``; Korrektur = neue Version, die die alte als 'ersetzt' ablöst).
    Summen sind Brutto-Betraege (Belegbrutto): ``summe_kosten`` = umzulegende Kostenpositionen, ``summe_nicht_umlagefaehig`` = Kosten auf
    nicht zugeordneten/nicht umgelegten Konten; ``summe_umgelegt`` (Mieteranteile) + ``summe_vermieteranteil`` = ``summe_kosten`` (6b-2).
    ``altsystem_vz``: Altsystem-Vorauszahlungen je Mietvertrag (JSON), unabhaengig von den ableitbaren Mieterabrechnungen.
    """
    STATUS_CHOICES = [
        ('entwurf',    'Entwurf'),
        ('berechnet',  'Berechnet'),
        ('geprueft',   'Geprüft'),
        ('verbucht',   'Verbucht'),
        ('versendet',  'Versendet'),
        ('storniert',  'Storniert'),
        ('ersetzt',    'Ersetzt (durch neuere Version)'),
    ]
    STATUS_INAKTIV = ('storniert', 'ersetzt')

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(Objekt, on_delete=models.PROTECT, related_name='miet_bk_abrechnungen')
    wirtschaftsjahr = models.ForeignKey('objekte.Wirtschaftsjahr', on_delete=models.PROTECT, related_name='miet_bk_abrechnungen')
    zeitraum_von = models.DateField()
    zeitraum_bis = models.DateField()
    version = models.PositiveSmallIntegerField(default=1)
    ersetzt = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='ersetzt_durch',
                                help_text='Die Vorgaengerversion, die diese Version ablöst.')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='entwurf')
    abrechnungsdatum = models.DateField(null=True, blank=True)
    frist_bis = models.DateField(help_text='Ende des Abrechnungszeitraums + 12 Monate (§ 556 Abs. 3 BGB).')
    frist_ausnahme_begruendung = models.TextField(blank=True)
    frist_ausnahme_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    frist_ausnahme_am = models.DateTimeField(null=True, blank=True)
    kostenbasis_hash = models.CharField(max_length=64, blank=True)
    vorschau_hash = models.CharField(max_length=64, blank=True)
    summe_kosten = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    summe_umgelegt = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    summe_vermieteranteil = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    summe_nicht_umlagefaehig = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    hinweise = models.JSONField(default=list, blank=True, help_text='Snapshot der Hinweise/Warnungen der letzten Kostenermittlung.')
    altsystem_vz = models.JSONField(default=dict, blank=True, help_text='Altsystem-Vorauszahlungen je Mietvertrag (netto/USt/Begründung); bleiben bei Neuberechnung erhalten.')
    erstellt_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    erstellt_am = models.DateTimeField(auto_now_add=True)
    berechnet_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    berechnet_am = models.DateTimeField(null=True, blank=True)
    geprueft_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    geprueft_am = models.DateTimeField(null=True, blank=True)
    verbucht_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    verbucht_am = models.DateTimeField(null=True, blank=True)
    versendet_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    versendet_am = models.DateTimeField(null=True, blank=True)
    storniert_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    storniert_am = models.DateTimeField(null=True, blank=True)
    storno_grund = models.TextField(blank=True)

    objects = MietBKAbrechnungQuerySet.as_manager()

    class Meta:
        verbose_name        = 'BK-Abrechnung (Mieter)'
        verbose_name_plural = 'BK-Abrechnungen (Mieter)'
        ordering            = ['objekt_id', '-zeitraum_von', '-version']
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=['entwurf', 'berechnet', 'geprueft', 'verbucht', 'versendet', 'storniert', 'ersetzt']),
                name='ck_miet_bk_abr_status',
            ),
            models.CheckConstraint(condition=Q(zeitraum_bis__gte=models.F('zeitraum_von')), name='ck_miet_bk_abr_zeitraum'),
            models.CheckConstraint(condition=Q(version__gte=1), name='ck_miet_bk_abr_version'),
            # Je Objekt und Zeitraumbeginn hoechstens EINE offene (entwurf/berechnet/geprueft) und hoechstens EINE feste (verbucht/versendet)
            # Abrechnung: so kann eine neue Version (6c) als Entwurf neben der verbuchten Vorversion entstehen, bis sie diese ersetzt.
            models.UniqueConstraint(
                fields=['objekt', 'zeitraum_von'], condition=Q(status__in=['entwurf', 'berechnet', 'geprueft']),
                name='uniq_miet_bk_abr_offen',
            ),
            models.UniqueConstraint(
                fields=['objekt', 'zeitraum_von'], condition=Q(status__in=['verbucht', 'versendet']),
                name='uniq_miet_bk_abr_fest',
            ),
            # Eine Version wird hoechstens einmal ersetzt (wie bei der USt-Voranmeldung).
            models.UniqueConstraint(
                fields=['ersetzt'], condition=Q(ersetzt__isnull=False), name='uniq_miet_bk_abr_ersetzt',
            ),
            # Verbucht/versendet gibt es nur mit Zeitstempel der Verbuchung (storniert/ersetzt behalten ihn).
            models.CheckConstraint(
                condition=~Q(status__in=['verbucht', 'versendet']) | Q(verbucht_am__isnull=False),
                name='ck_miet_bk_abr_verbucht_am',
            ),
            # Fristausnahme (§ 556 Abs. 3 BGB, 6c): entweder gar nichts oder Begruendung (mindestens 10 Zeichen) mit Person und Zeitpunkt.
            models.CheckConstraint(
                condition=(
                    (Q(frist_ausnahme_begruendung='') & Q(frist_ausnahme_von__isnull=True) & Q(frist_ausnahme_am__isnull=True))
                    | (Q(GreaterThanOrEqual(Length('frist_ausnahme_begruendung'), 10)) & Q(frist_ausnahme_von__isnull=False)
                       & Q(frist_ausnahme_am__isnull=False))
                ),
                name='ck_miet_bk_abr_frist_ausnahme',
            ),
            # Verbucht/versendet gibt es nur mit Abrechnungsdatum (= Buchungsdatum der Sollstellung/Gutschrift).
            models.CheckConstraint(
                condition=~Q(status__in=['verbucht', 'versendet']) | Q(abrechnungsdatum__isnull=False),
                name='ck_miet_bk_abr_abrechnungsdatum',
            ),
            models.CheckConstraint(
                condition=~Q(status='storniert') | Q(storniert_am__isnull=False),
                name='ck_miet_bk_abr_storniert_am',
            ),
        ]

    def save(self, *args, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_kopf_aenderung
        pruefe_bk_kopf_aenderung(self, kwargs.get('update_fields'))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_loeschbar
        pruefe_bk_loeschbar(self)
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"BK-Abrechnung {self.objekt_id} {self.zeitraum_von}..{self.zeitraum_bis} v{self.version} [{self.status}]"


class MietBKKostenposition(models.Model):
    """Eine umzulegende Kostenposition einer BK-Abrechnung (je Konto aus den Buchungen, oder manuell/extern erfasst).

    ``betrag_netto``/``ust_beleg``/``betrag_brutto`` sind BELEGWERTE (nicht der gebuchte Aufwand): brutto = netto + USt des Belegs. Welche
    Mieter netto bzw. brutto tragen, entscheidet 6b-2 (steuerpflichtige Vertraege netto + USt, steuerfreie brutto). ``vorsteuer_kz_info``
    zeigt nur, wie der Vermieter die Vorsteuer behandelt hat (Information, keine Rechengroesse).
    """
    QUELLE_CHOICES = [
        ('buchungen',        'Aus den Buchungen'),
        ('manuell',          'Manuell erfasst'),
        ('extern_heizkosten', 'Heizkosten (Messdienst, extern)'),
        ('weg_abrechnung',   'Aus der WEG-Hausgeldabrechnung'),
    ]
    QUELLEN_MIT_BEGRUENDUNG = ('manuell', 'extern_heizkosten', 'weg_abrechnung')

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    abrechnung = models.ForeignKey(MietBKAbrechnung, on_delete=models.CASCADE, related_name='kostenpositionen')
    kostenart = models.ForeignKey(BKKostenart, on_delete=models.PROTECT, related_name='+')
    kontonummer = models.CharField(max_length=6, blank=True)
    bezeichnung = models.CharField(max_length=200)
    quelle = models.CharField(max_length=20, choices=QUELLE_CHOICES)
    betrag_netto = models.DecimalField(max_digits=14, decimal_places=2)
    ust_beleg = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    betrag_brutto = models.DecimalField(max_digits=14, decimal_places=2)
    vorsteuer_kz_info = models.CharField(max_length=20, blank=True)
    schluessel = models.CharField(max_length=10, choices=BKKostenzuordnung.SCHLUESSEL_ART_CHOICES, default='flaeche')
    umlegen = models.BooleanField(default=True)
    begruendung = models.TextField(blank=True)
    herkunft = models.JSONField(default=dict, blank=True, help_text='Buchungs-/Rechnungs-IDs der Quelle.')
    erstellt_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    erstellt_am = models.DateTimeField(auto_now_add=True)

    objects = BKAbrechnungKindQuerySet.as_manager()

    class Meta:
        verbose_name        = 'BK-Kostenposition'
        verbose_name_plural = 'BK-Kostenpositionen'
        ordering            = ['abrechnung_id', 'kontonummer', 'bezeichnung']
        constraints = [
            models.CheckConstraint(condition=Q(quelle__in=['buchungen', 'manuell', 'extern_heizkosten', 'weg_abrechnung']),
                                   name='ck_miet_bk_kpos_quelle'),
            models.CheckConstraint(condition=Q(betrag_brutto=models.F('betrag_netto') + models.F('ust_beleg')),
                                   name='ck_miet_bk_kpos_brutto'),
            models.CheckConstraint(condition=Q(quelle='buchungen') | Q(GreaterThanOrEqual(Length('begruendung'), 10)), name='ck_miet_bk_kpos_begruendung'),
            models.CheckConstraint(
                condition=Q(schluessel__in=['flaeche', 'einheiten', 'personen', 'mea', 'direkt', 'verbrauch', 'extern']),
                name='ck_miet_bk_kpos_schluessel',
            ),
        ]

    def abrechnung_id_fuer_guard(self):
        return self.abrechnung_id

    def save(self, *args, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_aenderbar
        pruefe_bk_aenderbar(self.abrechnung_id)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_aenderbar
        pruefe_bk_aenderbar(self.abrechnung_id)
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.kontonummer or '-'} {self.bezeichnung} | netto {self.betrag_netto} + USt {self.ust_beleg} = {self.betrag_brutto}"


class MietBKNutzungsabschnitt(models.Model):
    """Ein Nutzungsabschnitt einer Einheit im Abrechnungszeitraum: Mietvertrag oder Leerstand (``mietvertrag`` leer, ``leerstand`` True).

    Je Einheit lueckenlos von ``zeitraum_von`` bis ``zeitraum_bis``, tagegenau (Anfangs- und Endtag zaehlen); ``personen`` ist je Abschnitt konstant
    (Wechsel der Personenzahl teilt den Abschnitt; Leerstand = ``Objekt.bk_leerstand_personen``).
    """
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    abrechnung = models.ForeignKey(MietBKAbrechnung, on_delete=models.CASCADE, related_name='nutzungsabschnitte')
    einheit = models.ForeignKey(Einheit, on_delete=models.PROTECT, related_name='+')
    mietvertrag = models.ForeignKey('personen.Mietvertrag', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    leerstand = models.BooleanField(default=False)
    von = models.DateField()
    bis = models.DateField()
    tage = models.PositiveIntegerField()
    personen = models.PositiveIntegerField(default=0)

    objects = BKAbrechnungKindQuerySet.as_manager()

    class Meta:
        verbose_name        = 'BK-Nutzungsabschnitt'
        verbose_name_plural = 'BK-Nutzungsabschnitte'
        ordering            = ['abrechnung_id', 'einheit_id', 'von']
        constraints = [
            models.CheckConstraint(condition=Q(bis__gte=models.F('von')), name='ck_miet_bk_nabs_zeitraum'),
            models.CheckConstraint(condition=Q(tage__gte=1), name='ck_miet_bk_nabs_tage'),
            # Leerstand <=> kein Mietvertrag.
            models.CheckConstraint(
                condition=(Q(leerstand=True, mietvertrag__isnull=True) | Q(leerstand=False, mietvertrag__isnull=False)),
                name='ck_miet_bk_nabs_leerstand',
            ),
        ]
        indexes = [models.Index(fields=['abrechnung', 'einheit'], name='idx_miet_bk_nabs_abr_einh')]

    def abrechnung_id_fuer_guard(self):
        return self.abrechnung_id

    def save(self, *args, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_aenderbar
        pruefe_bk_aenderbar(self.abrechnung_id)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_aenderbar
        pruefe_bk_aenderbar(self.abrechnung_id)
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.einheit_id} {self.von}..{self.bis} ({self.tage} T, {self.personen} P){' Leerstand' if self.leerstand else ''}"


class MietBKMieterabrechnung(models.Model):
    """Ergebnis je Mietvertrag (6b-2): Anteil an den Kosten, Vorauszahlungen, Ergebnis (Nachzahlung/Guthaben) mit Snapshots.

    Befuellt von ``bk_berechnung_service.berechne`` (6b-2). Kein Guthaben/keine Nachzahlung wird hier gebucht.

    Feldbedeutung je Mietergruppe (K1): steuerpflichtig (``umsatzsteuer_option``) -> ``kosten_netto`` = Summe der NETTO-Anteile, ``kosten_ust`` =
    round(kosten_netto x Satz), ``kosten_brutto`` = netto + USt. Steuerfrei -> ``kosten_netto`` traegt die Summe der BRUTTO-Anteile laut Beleg
    (also den vollen Betrag, den der Mieter zahlt; Name historisch), ``kosten_ust`` = 0, ``kosten_brutto`` = ``kosten_netto``.
    Ergebnis: positiv = Nachzahlung, negativ = Erstattung (``richtung``).
    """
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    abrechnung = models.ForeignKey(MietBKAbrechnung, on_delete=models.CASCADE, related_name='mieterabrechnungen')
    mietvertrag = models.ForeignKey('personen.Mietvertrag', on_delete=models.PROTECT, related_name='bk_mieterabrechnungen')
    personenkonto = models.ForeignKey(Personenkonto, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    von = models.DateField()
    bis = models.DateField()
    tage = models.PositiveIntegerField()
    # Snapshots des Vertrags zum Zeitpunkt der Berechnung
    umsatzsteuer_option = models.BooleanField(default=False)
    ust_satz = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'))
    buchungsmethode = models.CharField(max_length=4, blank=True)
    mietverhaeltnis_art = models.CharField(max_length=8, blank=True)
    kosten_netto = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    kosten_ust = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    kosten_brutto = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    vz_soll_netto = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    vz_soll_ust = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    vz_bezahlt = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    vz_offen = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    vz_altsystem_netto = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    vz_altsystem_ust = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    vz_altsystem_begruendung = models.TextField(blank=True)
    ergebnis_netto = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    ergebnis_ust = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    ergebnis_brutto = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    # Differenzverfahren (6c): bisher verbucht (kumuliert aus den Vorversionen, Version 1: 0) und zu buchende Differenz je Betragsart.
    vorher_verbucht_netto = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    vorher_verbucht_ust = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    vorher_verbucht_brutto = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    buchung_netto = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    buchung_ust = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    buchung_brutto = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    sollstellung = models.ForeignKey(MietSollstellung, on_delete=models.PROTECT, null=True, blank=True, related_name='bk_mieterabrechnungen')
    gutschrift = models.ForeignKey('MietZahlung', on_delete=models.PROTECT, null=True, blank=True, related_name='bk_mieterabrechnungen_gs')
    dokument = models.ForeignKey('dokumente.Dokument', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    # Versand und Zugang (6d-2/6d-3). Versandweg/Versanddatum: set-once (Guard) und nur zusammen (``ck_miet_bk_mabr_versand_vollst``). Zugang: nie automatisch,
    # nur per Benutzeraktion bzw. ausdruecklicher Uebernahme des Vorschlags (``*_vermutet``); Art und Datum gehoeren zusammen (``ck_miet_bk_mabr_zugang_art``).
    VERSANDWEG_CHOICES = [
        ('email', 'E-Mail'), ('brief', 'Brief'), ('persoenlich', 'Persönlich übergeben'), ('bote', 'Bote'), ('einschreiben', 'Einschreiben'), ('sonstig', 'Sonstiger Weg'),
    ]
    ZUGANG_ART_CHOICES = [
        ('email_vermutet', 'E-Mail (vermuteter Zugang)'), ('brief_vermutet', 'Brief (vermuteter Zugang)'), ('einschreiben', 'Einschreiben'),
        ('bote', 'Bote'), ('persoenlich', 'Persönlich übergeben'), ('sonstig', 'Sonstiger Nachweis'),
    ]
    versandweg = models.CharField(max_length=20, blank=True, choices=VERSANDWEG_CHOICES)
    versendet_am = models.DateTimeField(null=True, blank=True)
    zugang_am = models.DateField(null=True, blank=True)
    zugang_art = models.CharField(max_length=20, blank=True, choices=ZUGANG_ART_CHOICES)
    zugang_nachweis = models.TextField(blank=True, help_text='Nachweis des Zugangs bzw. Versands; Aenderungen werden angehaengt (nie ueberschrieben).')
    zugang_erfasst_von = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    zugang_erfasst_am = models.DateTimeField(null=True, blank=True)

    objects = BKMieterabrechnungQuerySet.as_manager()

    class Meta:
        verbose_name        = 'BK-Mieterabrechnung'
        verbose_name_plural = 'BK-Mieterabrechnungen'
        ordering            = ['abrechnung_id', 'von']
        constraints = [
            models.UniqueConstraint(fields=['abrechnung', 'mietvertrag'], name='uniq_miet_bk_mabr_vertrag'),
            models.CheckConstraint(condition=Q(bis__gte=models.F('von')), name='ck_miet_bk_mabr_zeitraum'),
            models.CheckConstraint(condition=Q(kosten_brutto=models.F('kosten_netto') + models.F('kosten_ust')),
                                   name='ck_miet_bk_mabr_kosten_brutto'),
            models.CheckConstraint(condition=Q(ergebnis_brutto=models.F('ergebnis_netto') + models.F('ergebnis_ust')),
                                   name='ck_miet_bk_mabr_ergebnis_brutto'),
            # Steuerfreier Vertrag (keine USt-Option): nie USt in Kosten oder Ergebnis (§ 14c UStG).
            models.CheckConstraint(
                condition=Q(umsatzsteuer_option=True) | (Q(kosten_ust=0) & Q(ergebnis_ust=0)),
                name='ck_miet_bk_mabr_steuerfrei_ohne_ust',
            ),
            # Steuerfreier Vertrag: Kosten sind Brutto, alle Vorauszahlungen (auch deren USt-Teil) mindern sie ohne weitere Steuer.
            models.CheckConstraint(
                condition=Q(umsatzsteuer_option=True) | Q(ergebnis_netto=(
                    models.F('kosten_brutto') - models.F('vz_soll_netto') - models.F('vz_soll_ust')
                    - models.F('vz_altsystem_netto') - models.F('vz_altsystem_ust'))),
                name='ck_miet_bk_mabr_steuerfrei_ergebnis',
            ),
            # Altsystem-Vorauszahlungen nur mit Begruendung.
            models.CheckConstraint(
                condition=(Q(vz_altsystem_netto=0) & Q(vz_altsystem_ust=0)) | Q(GreaterThanOrEqual(Length('vz_altsystem_begruendung'), 10)),
                name='ck_miet_bk_mabr_altsystem_begruendung',
            ),
            # Differenzverfahren (6c): Brutto = netto + USt; zu buchen ist je Betragsart Ergebnis minus bisher Verbuchtes.
            models.CheckConstraint(
                condition=Q(vorher_verbucht_brutto=models.F('vorher_verbucht_netto') + models.F('vorher_verbucht_ust')),
                name='ck_miet_bk_mabr_vorher_brutto',
            ),
            models.CheckConstraint(
                condition=Q(buchung_brutto=models.F('buchung_netto') + models.F('buchung_ust')),
                name='ck_miet_bk_mabr_buchung_brutto',
            ),
            models.CheckConstraint(
                condition=(
                    Q(buchung_netto=models.F('ergebnis_netto') - models.F('vorher_verbucht_netto'))
                    & Q(buchung_ust=models.F('ergebnis_ust') - models.F('vorher_verbucht_ust'))
                ),
                name='ck_miet_bk_mabr_buchung_differenz',
            ),
            # Steuerfreier Vertrag: auch bisher Verbuchtes und zu Buchendes ohne USt.
            models.CheckConstraint(
                condition=Q(umsatzsteuer_option=True) | (Q(vorher_verbucht_ust=0) & Q(buchung_ust=0)),
                name='ck_miet_bk_mabr_steuerfrei_vorher_ohne_ust',
            ),
            # Je Mieterabrechnung entweder eine Sollstellung (Nachzahlung) oder eine Gutschrift (Erstattung), nie beides; Richtung passt zum Betrag.
            models.CheckConstraint(
                condition=Q(sollstellung__isnull=True) | Q(gutschrift__isnull=True),
                name='ck_miet_bk_mabr_nicht_beides',
            ),
            models.CheckConstraint(
                condition=Q(sollstellung__isnull=True) | Q(buchung_brutto__gt=0),
                name='ck_miet_bk_mabr_ss_positiv',
            ),
            models.CheckConstraint(
                condition=Q(gutschrift__isnull=True) | Q(buchung_brutto__lt=0),
                name='ck_miet_bk_mabr_gs_negativ',
            ),
            models.UniqueConstraint(fields=['sollstellung'], condition=Q(sollstellung__isnull=False), name='uniq_miet_bk_mabr_sollstellung'),
            models.UniqueConstraint(fields=['gutschrift'], condition=Q(gutschrift__isnull=False), name='uniq_miet_bk_mabr_gutschrift'),
            # Zugang (6d-3): Datum und Art nur zusammen; Versand (6d-3): Weg und Zeitpunkt nur zusammen, Weg aus der festen Liste.
            models.CheckConstraint(
                condition=(Q(zugang_am__isnull=True) & Q(zugang_art='')) | (Q(zugang_am__isnull=False) & ~Q(zugang_art='')),
                name='ck_miet_bk_mabr_zugang_art',
            ),
            models.CheckConstraint(
                condition=(Q(versendet_am__isnull=True) & Q(versandweg='')) | (Q(versendet_am__isnull=False) & ~Q(versandweg='')),
                name='ck_miet_bk_mabr_versand_vollst',
            ),
            models.CheckConstraint(
                condition=Q(versandweg__in=['', 'email', 'brief', 'persoenlich', 'bote', 'einschreiben', 'sonstig']),
                name='ck_miet_bk_mabr_versandweg',
            ),
        ]

    @property
    def richtung(self):
        """'nachzahlung' (Ergebnis brutto > 0), 'erstattung' (< 0) oder None (0)."""
        if self.ergebnis_brutto > 0:
            return 'nachzahlung'
        if self.ergebnis_brutto < 0:
            return 'erstattung'
        return None

    def abrechnung_id_fuer_guard(self):
        return self.abrechnung_id

    @property
    def buchungsstatus(self) -> str:
        """Stand der Verbuchung dieser Mieterabrechnung: 'storniert' (Kopf oder gebuchter Beleg storniert), 'nachzahlung'/'erstattung' (Sollstellung bzw.
        Gutschrift angelegt), 'keine' (nichts zu buchen: Differenz 0, oder verbucht ohne Beleg) und 'offen' (noch nicht verbucht, Buchung faellig)."""
        if self.abrechnung.status == 'storniert':
            return 'storniert'
        if self.sollstellung_id is not None:
            return 'storniert' if self.sollstellung.storniert_am is not None else 'nachzahlung'
        if self.gutschrift_id is not None:
            return 'storniert' if self.gutschrift.status == 'storniert' else 'erstattung'
        if self.buchung_brutto == 0 or self.abrechnung.status in ('verbucht', 'versendet', 'ersetzt'):
            return 'keine'
        return 'offen'

    def save(self, *args, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_mieterabrechnung_aenderung
        pruefe_bk_mieterabrechnung_aenderung(self, kwargs.get('update_fields'))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_aenderbar
        pruefe_bk_aenderbar(self.abrechnung_id)
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"BK {self.mietvertrag_id} {self.von}..{self.bis} | Ergebnis {self.ergebnis_brutto} €"


class MietBKMieterposition(models.Model):
    """Anteil eines Mietvertrags an einer Kostenposition (6b-2): Nutzerwert/Gesamtwert, Tage, Anteil (18,10), Betrag netto/brutto."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    mieterabrechnung = models.ForeignKey(MietBKMieterabrechnung, on_delete=models.CASCADE, related_name='positionen')
    kostenposition = models.ForeignKey(MietBKKostenposition, on_delete=models.PROTECT, related_name='mieterpositionen')
    wert_nutzer = models.DecimalField(max_digits=18, decimal_places=6, default=Decimal('0'))
    wert_gesamt = models.DecimalField(max_digits=18, decimal_places=6, default=Decimal('0'))
    tage = models.PositiveIntegerField(default=0)
    anteil = models.DecimalField(max_digits=18, decimal_places=10, default=Decimal('0'))
    betrag_netto = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    betrag_brutto = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))

    objects = BKMieterpositionQuerySet.as_manager()

    class Meta:
        verbose_name        = 'BK-Mieterposition'
        verbose_name_plural = 'BK-Mieterpositionen'
        ordering            = ['mieterabrechnung_id', 'kostenposition_id']
        constraints = [
            models.UniqueConstraint(fields=['mieterabrechnung', 'kostenposition'], name='uniq_miet_bk_mpos_je_kostenposition'),
        ]

    def abrechnung_id_fuer_guard(self):
        return self.mieterabrechnung.abrechnung_id

    def save(self, *args, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_aenderbar
        pruefe_bk_aenderbar(self.abrechnung_id_fuer_guard())
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from apps.buchhaltung.services.bk_abrechnung_service import pruefe_bk_aenderbar
        pruefe_bk_aenderbar(self.abrechnung_id_fuer_guard())
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.mieterabrechnung_id} / {self.kostenposition_id} | {self.betrag_brutto} €"
