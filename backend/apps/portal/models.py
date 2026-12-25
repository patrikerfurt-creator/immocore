"""
Datenmodell des Eigentümer-Portals (Spec 1a, Kap. 4).

Abgrenzung zum internen IMMOCORE-Login: ein Eigentümer bekommt bewusst
KEINEN ``django.contrib.auth.User``. Die interne Userbasis ist die der
Mitarbeiter — ein Eigentümer-User dort würde über Gruppen-/Permission-
Defaults und das Django-Admin eine Angriffsfläche öffnen, die es für ein
reines Lese-/Selbstpflege-Portal nicht braucht. Stattdessen:

    PortalZugang  → wer darf grundsätzlich ins Portal (an Person gebunden)
    PortalToken   → Einmal-Links (Einladung, Magic Link, E-Mail-Bestätigung)
    PortalSession → ausgestelltes Sitzungs-Token nach erfolgreichem Login

Spec Kap. 7 spricht von ``request.user.person``; im realen Code existiert
kein User-Person-Bezug (Real-Code-vor-Spec-Prinzip). Die Autorisierung
läuft deshalb über ``request.portal_zugang.person`` — siehe
``apps.portal.auth``. Fachlich identisch: der Server leitet die Person
ausschließlich aus dem Sitzungs-Token ab, nie aus einem Client-Parameter.
"""
import secrets
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.personen.models import Person


# Gültigkeitsdauern (Spec Kap. 3.1, 3.2, 5.3) — an einer Stelle, damit
# Service, Mailtext und Tests nicht auseinanderlaufen können.
EINLADUNG_GUELTIG_STUNDEN = 72
MAGIC_LINK_GUELTIG_MINUTEN = 15
EMAIL_BESTAETIGUNG_GUELTIG_STUNDEN = 24
SEPA_MANDAT_BESTAETIGUNG_GUELTIG_STUNDEN = 24
SESSION_GUELTIG_STUNDEN = 12


class PortalZugang(models.Model):
    """Portal-Berechtigung einer Person (Spec Kap. 4.1)."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    person = models.OneToOneField(
        Person, on_delete=models.CASCADE, related_name='portal_zugang',
        verbose_name='Person',
    )
    aktiv = models.BooleanField(
        default=True,
        help_text='Die Verwaltung kann den Zugang jederzeit sperren, ohne ihn zu löschen.',
    )
    eingeladen_von = models.ForeignKey(
        'mitarbeiter.Mitarbeiter', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='portal_einladungen',
        verbose_name='Eingeladen von',
    )
    eingeladen_am = models.DateTimeField(default=timezone.now)
    erstaktivierung_am = models.DateTimeField(
        null=True, blank=True,
        help_text='Null, solange die Einladung nicht angenommen wurde.',
    )
    letzter_login = models.DateTimeField(null=True, blank=True)
    ruht_seit = models.DateTimeField(
        null=True, blank=True,
        help_text='Gesetzt, sobald für die Person ein Zustellungsbevollmächtigter eingetragen '
                  'wurde. Auch nach dem Austragen wacht der Zugang nicht von selbst auf: '
                  'erst eine neue Einladung setzt das Feld zurück (Architektur 10.11).',
    )
    email_pending = models.EmailField(
        blank=True, default='',
        verbose_name='Ausstehende E-Mail-Änderung',
        help_text='Neue Adresse, solange sie noch nicht bestätigt ist (Spec Kap. 5.3). '
                  'Bis zur Bestätigung bleibt die alte Adresse für den Login gültig.',
    )
    erstellt_am = models.DateTimeField(auto_now_add=True)
    geaendert_am = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Portal-Zugang'
        verbose_name_plural = 'Portal-Zugänge'
        ordering = ['-eingeladen_am']

    def __str__(self):
        return f'Portal-Zugang {self.person}'

    @property
    def status(self) -> str:
        if not self.aktiv:
            return 'gesperrt'
        # Lokaler Import: zugang_service importiert dieses Modul.
        from .services import zugang_service
        if zugang_service.ruht_grund(self):
            return 'ruht'
        if self.erstaktivierung_am is None:
            return 'eingeladen'
        return 'aktiv'


class PortalToken(models.Model):
    """Einmal-Link für Einladung, Magic-Link-Login und E-Mail-Bestätigung.

    Alle drei Flows brauchen dasselbe: ein zufälliges Geheimnis, eine
    Ablaufzeit und Einmalverwendung. Ein gemeinsames Modell mit ``typ``
    statt dreier fast identischer Tabellen — die Einlöse-Logik existiert
    damit genau einmal (``apps.portal.services.zugang_service``).

    Bewusst ein Zufallstoken (wie ``AuftragsbestaetigungsToken``) statt
    eines signierten ``TimestampSigner``-Tokens: Einmalverwendung ist ohne
    Datenbank-Zustand nicht abbildbar, und eine Signatur, die man trotzdem
    in der DB nachschlagen muss, bringt keinen zusätzlichen Schutz.
    """

    TYP_EINLADUNG = 'einladung'
    TYP_MAGIC = 'magic'
    TYP_EMAIL_BESTAETIGUNG = 'email_bestaetigung'
    TYP_SEPA_MANDAT = 'sepa_mandat'
    TYP_CHOICES = [
        (TYP_EINLADUNG, 'Einladung'),
        (TYP_MAGIC, 'Magic Link'),
        (TYP_EMAIL_BESTAETIGUNG, 'E-Mail-Bestätigung'),
        (TYP_SEPA_MANDAT, 'SEPA-Mandat-Bestätigung'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    zugang = models.ForeignKey(
        PortalZugang, on_delete=models.CASCADE, related_name='tokens',
    )
    typ = models.CharField(max_length=30, choices=TYP_CHOICES)
    token = models.CharField(max_length=100, unique=True, db_index=True, blank=True)
    ziel_email = models.EmailField(
        blank=True, default='',
        help_text='Nur bei typ=email_bestaetigung: die zu bestätigende neue Adresse. '
                  'Wird hier festgehalten, damit ein später geändertes '
                  'email_pending einen bereits versendeten Link nicht umlenken kann.',
    )
    gueltig_bis = models.DateTimeField()
    verbraucht_am = models.DateTimeField(
        null=True, blank=True,
        help_text='Einmalverwendung — gesetzt beim Einlösen.',
    )
    erstellt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Portal-Token'
        verbose_name_plural = 'Portal-Token'
        ordering = ['-erstellt_am']
        indexes = [models.Index(fields=['zugang', 'typ'])]

    def save(self, *args, **kwargs):
        if not self.token:
            self.token = secrets.token_urlsafe(48)
        super().save(*args, **kwargs)

    def ist_gueltig(self) -> bool:
        return self.verbraucht_am is None and timezone.now() < self.gueltig_bis

    def __str__(self):
        return f'{self.get_typ_display()} für {self.zugang.person}'


class PortalSession(models.Model):
    """Sitzung nach erfolgreichem Login (Spec Kap. 7: Session/JWT ausstellen).

    Opakes Zufallstoken statt JWT: SimpleJWT-Token setzen einen
    ``django.contrib.auth``-User voraus, den es hier bewusst nicht gibt
    (siehe Modul-Docstring). Ein Datenbank-Token hat für ein Portal
    zusätzlich den Vorteil, dass die Verwaltung eine Sitzung sofort beenden
    kann — beim Sperren des Zugangs greift das ohne Wartezeit bis zum
    Ablauf eines signierten Tokens.
    """

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    zugang = models.ForeignKey(
        PortalZugang, on_delete=models.CASCADE, related_name='sessions',
    )
    token = models.CharField(max_length=100, unique=True, db_index=True, blank=True)
    gueltig_bis = models.DateTimeField()
    letzter_zugriff = models.DateTimeField(default=timezone.now)
    erstellt_am = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Portal-Sitzung'
        verbose_name_plural = 'Portal-Sitzungen'
        ordering = ['-erstellt_am']

    def save(self, *args, **kwargs):
        if not self.token:
            self.token = secrets.token_urlsafe(48)
        super().save(*args, **kwargs)

    def ist_gueltig(self) -> bool:
        return timezone.now() < self.gueltig_bis

    def __str__(self):
        return f'Sitzung {self.zugang.person} (bis {self.gueltig_bis:%d.%m.%Y %H:%M})'


class PersonStammdatenAenderung(models.Model):
    """Audit-Log jeder Stammdatenänderung (Spec Kap. 4.2, GoBD).

    Ein Eintrag JE GEÄNDERTEM FELD — keine Sammelbuchung, damit die
    Historie eines einzelnen Feldes ohne Aufdröseln lesbar bleibt.

    ``on_delete=PROTECT`` auf ``person``: ein Audit-Eintrag darf nicht
    stillschweigend mit dem Objekt verschwinden, das er dokumentiert.
    """

    QUELLE_PORTAL = 'Portal-Selbständerung'
    QUELLE_PORTAL_MAGIC_LINK = 'Portal-Magic-Link'
    QUELLE_PORTAL_BEVOLLMAECHTIGTER = 'Portal-Bevollmächtigter'

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    person = models.ForeignKey(
        Person, on_delete=models.PROTECT, related_name='stammdaten_aenderungen',
    )
    feld = models.CharField(
        max_length=50,
        help_text="Feldname, z.B. adresse, telefon, email, iban, bic",
    )
    alter_wert = models.TextField(blank=True, default='')
    neuer_wert = models.TextField(blank=True, default='')
    quelle = models.CharField(max_length=50, default=QUELLE_PORTAL)
    zugang = models.ForeignKey(
        PortalZugang, on_delete=models.PROTECT, null=True, blank=True,
        related_name='stammdaten_aenderungen',
        help_text='Der Portal-Zugang, der die Änderung vorgenommen hat '
                  '(bei Bevollmächtigten ungleich dem Zugang der Person).',
    )
    zeitstempel = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Stammdaten-Änderung'
        verbose_name_plural = 'Stammdaten-Änderungen'
        ordering = ['-zeitstempel']
        indexes = [models.Index(fields=['person', 'feld'])]

    def __str__(self):
        return f'{self.person}: {self.feld} -> {self.neuer_wert}'


class PortalSepaMandatAenderung(models.Model):
    """Antrag UND unveränderlicher Nachweis einer per Magic Link erteilten
    oder geänderten SEPA-Mandatsänderung.

    Nach Status ``bestaetigt`` wird nichts mehr geändert (GoBD). Alle FKs
    sind PROTECT, damit der Nachweis nicht mit den Objekten verschwindet,
    die er dokumentiert. Im Admin nur lesbar.
    """

    GELTUNG_ALLE = 'alle'
    GELTUNG_EINHEIT = 'einheit'
    GELTUNG_CHOICES = [
        (GELTUNG_ALLE, 'Alle Einheiten (Sammelmandat)'),
        (GELTUNG_EINHEIT, 'Einzelne Einheit'),
    ]

    AKTION_ANLAGE = 'anlage'
    AKTION_AENDERUNG = 'aenderung'
    AKTION_CHOICES = [
        (AKTION_ANLAGE, 'Neues Mandat'),
        (AKTION_AENDERUNG, 'Änderung eines Mandats'),
    ]

    STATUS_OFFEN = 'offen'
    STATUS_BESTAETIGT = 'bestaetigt'
    STATUS_VERFALLEN = 'verfallen'
    STATUS_VERWORFEN = 'verworfen'
    STATUS_CHOICES = [
        (STATUS_OFFEN, 'Offen'),
        (STATUS_BESTAETIGT, 'Bestätigt'),
        (STATUS_VERFALLEN, 'Verfallen'),
        (STATUS_VERWORFEN, 'Verworfen'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    zugang = models.ForeignKey(
        PortalZugang, on_delete=models.PROTECT,
        related_name='sepa_mandat_aenderungen',
    )
    person = models.ForeignKey(
        'personen.Person', on_delete=models.PROTECT,
        related_name='sepa_mandat_antraege',
    )
    geltungsbereich = models.CharField(max_length=10, choices=GELTUNG_CHOICES)
    eigentumsverhaeltnis = models.ForeignKey(
        'personen.EigentumsVerhaeltnis', on_delete=models.PROTECT,
        null=True, blank=True, related_name='sepa_mandat_antraege',
    )
    aktion = models.CharField(max_length=10, choices=AKTION_CHOICES)
    ziel_mandat = models.ForeignKey(
        'personen.SEPAMandat', on_delete=models.PROTECT,
        null=True, blank=True, related_name='+',
        help_text='Bei aktion=aenderung: das zu ändernde Mandat',
    )
    mandat = models.ForeignKey(
        'personen.SEPAMandat', on_delete=models.PROTECT,
        null=True, blank=True, related_name='portal_nachweise',
        help_text='Nach Bestätigung: das angelegte/geänderte Mandat',
    )
    token = models.OneToOneField(
        PortalToken, on_delete=models.PROTECT,
        null=True, blank=True, related_name='sepa_mandat_aenderung',
    )
    status = models.CharField(
        max_length=10, choices=STATUS_CHOICES, default=STATUS_OFFEN,
    )
    mandatsreferenz = models.CharField(max_length=35)
    iban = models.CharField(max_length=34)
    bic = models.CharField(max_length=11, blank=True, default='')
    kontoinhaber_name = models.CharField(max_length=140, blank=True, default='')
    mandatstext = models.TextField(blank=True, default='')
    mandatstext_version = models.CharField(max_length=30, blank=True, default='')
    mandatstext_sha256 = models.CharField(max_length=64, blank=True, default='')
    abgedeckte_glaeubiger = models.JSONField(default=list, blank=True)
    empfaenger_email = models.EmailField(blank=True, default='')
    erstellt_am = models.DateTimeField(auto_now_add=True)
    mail_versendet_am = models.DateTimeField(null=True, blank=True)
    anforderung_ip = models.GenericIPAddressField(null=True, blank=True)
    anforderung_user_agent = models.TextField(blank=True, default='')
    portal_session_id = models.UUIDField(null=True, blank=True)
    bestaetigt_am = models.DateTimeField(null=True, blank=True)
    bestaetigung_ip = models.GenericIPAddressField(null=True, blank=True)
    bestaetigung_user_agent = models.TextField(blank=True, default='')
    forwarded_for_roh = models.CharField(max_length=255, blank=True, default='')
    kontoinhaber_erklaerung = models.BooleanField(default=False)
    verworfen_grund = models.CharField(max_length=200, blank=True, default='')

    class Meta:
        verbose_name = 'Portal-SEPA-Mandatsantrag'
        verbose_name_plural = 'Portal-SEPA-Mandatsanträge'
        ordering = ['-erstellt_am']
        indexes = [models.Index(fields=['zugang', 'status'])]
        constraints = [
            models.UniqueConstraint(
                fields=['zugang'],
                condition=models.Q(status='offen'),
                name='uniq_offene_sepa_anfrage_je_zugang',
            ),
        ]

    def __str__(self):
        return f"{self.mandatsreferenz} ({self.get_status_display()})"


class EinwilligungUnveraenderlich(Exception):
    """Eine Einwilligungszeile darf nie geändert oder gelöscht werden."""


class AnhaengenNurQuerySet(models.QuerySet):
    """Zweite Schutzschicht: Massen-Update/-Delete sind gesperrt."""

    def update(self, **kwargs):
        raise EinwilligungUnveraenderlich('Nachweiszeilen sind unveränderlich.')

    def delete(self):
        raise EinwilligungUnveraenderlich('Nachweiszeilen sind unveränderlich.')


class PortalEinwilligung(models.Model):
    """Eine Einwilligung bzw. ein Widerruf (nur anhängen, Architektur 1.1).

    Der aktuelle Stand je Art ist die jüngste Zeile. Schutz in drei Schichten:
    ``save``/``delete`` am Objekt, ``update``/``delete`` am QuerySet, Admin nur
    lesbar.
    """

    ART_PORTAL_ZUSTELLUNG = 'portal_zustellung'
    ART_ZUSATZKOPIE = 'zusatzkopie'
    ART_WERBUNG_DEMME = 'werbung_demme'
    ART_WERBUNG_MAURER = 'werbung_maurer'
    ART_CHOICES = [
        (ART_PORTAL_ZUSTELLUNG, 'Zustellung über das Portal'),
        (ART_ZUSATZKOPIE, 'Zusätzliche Kopie'),
        (ART_WERBUNG_DEMME, 'Informationen Demme Immobilien Verwaltung'),
        (ART_WERBUNG_MAURER, 'Verkaufsangebote Maurer Immobilien Service'),
    ]
    WERT_ERTEILT = 'erteilt'
    WERT_WIDERRUFEN = 'widerrufen'
    WERT_KEINE = 'keine'
    WERT_EMAIL = 'email'
    WERT_POST = 'post'
    WERT_CHOICES = [
        (WERT_ERTEILT, 'Erteilt'), (WERT_WIDERRUFEN, 'Widerrufen'),
        (WERT_KEINE, 'Keine Kopie'), (WERT_EMAIL, 'Per E-Mail'), (WERT_POST, 'Per Post'),
    ]
    QUELLE_ERSTANMELDUNG = 'erstanmeldung'
    QUELLE_MEINE_DATEN = 'meine_daten'
    QUELLE_VERWALTUNG = 'verwaltung'
    QUELLE_CHOICES = [
        (QUELLE_ERSTANMELDUNG, 'Erstanmeldung'),
        (QUELLE_MEINE_DATEN, 'Meine Daten'),
        (QUELLE_VERWALTUNG, 'Verwaltung'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    zugang = models.ForeignKey(
        PortalZugang, on_delete=models.PROTECT, related_name='einwilligungen',
    )
    person = models.ForeignKey(
        Person, on_delete=models.PROTECT, related_name='portal_einwilligungen',
    )
    art = models.CharField(max_length=30, choices=ART_CHOICES)
    wert = models.CharField(max_length=15, choices=WERT_CHOICES)
    text_version = models.CharField(max_length=30)
    text = models.TextField()
    text_sha256 = models.CharField(max_length=64)
    quelle = models.CharField(max_length=20, choices=QUELLE_CHOICES)
    zeitpunkt = models.DateTimeField(default=timezone.now, db_index=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, default='')
    forwarded_for_roh = models.CharField(max_length=255, blank=True, default='')
    portal_session_id = models.UUIDField(null=True, blank=True)
    erfasst_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='+',
    )

    objects = AnhaengenNurQuerySet.as_manager()

    class Meta:
        verbose_name = 'Portal-Einwilligung'
        verbose_name_plural = 'Portal-Einwilligungen'
        ordering = ['-zeitpunkt']
        indexes = [models.Index(fields=['zugang', 'art', '-zeitpunkt'])]
        constraints = [
            models.CheckConstraint(
                name='pe_wert_passt_zur_art',
                check=(
                    models.Q(art='zusatzkopie', wert__in=['keine', 'email', 'post'])
                    | (~models.Q(art='zusatzkopie')
                       & models.Q(wert__in=['erteilt', 'widerrufen']))
                ),
            ),
            models.CheckConstraint(
                name='pe_session_bei_portalquelle',
                check=(models.Q(quelle='verwaltung')
                       | models.Q(portal_session_id__isnull=False)),
            ),
            models.CheckConstraint(
                name='pe_mitarbeiter_bei_verwaltung',
                check=(~models.Q(quelle='verwaltung')
                       | models.Q(erfasst_von__isnull=False)),
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise EinwilligungUnveraenderlich(
                'Eine gespeicherte Einwilligung darf nicht geändert werden.'
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise EinwilligungUnveraenderlich('Eine Einwilligung darf nicht gelöscht werden.')

    def __str__(self):
        return f'{self.person}: {self.art}={self.wert} ({self.zeitpunkt:%d.%m.%Y %H:%M})'


class PortoStaffel(models.Model):
    """Eine Portostufe einer Preisliste (Architektur 1.2).

    Eine Preisliste sind alle Zeilen mit gleichem ``gueltig_ab``. Am Stichtag
    gilt die Liste mit dem größten ``gueltig_ab`` <= Stichtag, darin die Zeile
    mit der kleinsten ``bis_blatt`` >= Blattzahl. Preisänderungen sind neue
    Zeilen (Liste kopieren ab Datum), bestehende Zeilen werden nie geändert.
    """

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    bezeichnung = models.CharField(max_length=60)
    bis_blatt = models.PositiveSmallIntegerField(
        help_text='Höchste Blattzahl dieser Stufe (inkl. Umschlag-Annahme).',
    )
    preis_cent = models.PositiveIntegerField()
    gueltig_ab = models.DateField()
    erstellt_am = models.DateTimeField(auto_now_add=True)
    erstellt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+',
    )

    class Meta:
        verbose_name = 'Porto-Stufe'
        verbose_name_plural = 'Porto-Staffel'
        ordering = ['-gueltig_ab', 'bis_blatt']
        constraints = [
            models.UniqueConstraint(
                fields=['gueltig_ab', 'bis_blatt'], name='uniq_porto_staffel_liste_stufe',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise EinwilligungUnveraenderlich(
                'Eine Porto-Stufe wird nicht geändert; Preisänderungen sind neue Zeilen.'
            )
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.bezeichnung} bis {self.bis_blatt} Blatt, {self.preis_cent} ct (ab {self.gueltig_ab})'


class PortalZustellung(models.Model):
    """Ein Dokument im Portal-Postfach eines Zustellers (Architektur 1.3, 10.5).

    ``person`` ist der Empfänger (Eigentümer), ``zugang`` der Zugang des
    Zustellers: der Eigentümer selbst oder sein Zustellungsbevollmächtigter.
    Bereitgestellt, benachrichtigt, abgerufen kommt allein aus diesem Modell.
    Ein bereitgestelltes Dokument wird nie gelöscht, nur zurückgezogen (R7).
    """

    QUELLE_SERIENLAUF = 'serienlauf'
    QUELLE_EINZELSCHREIBEN = 'einzelschreiben'
    QUELLE_VERSAMMLUNG = 'versammlung'
    QUELLE_MANUELL = 'manuell'
    QUELLE_CHOICES = [
        (QUELLE_SERIENLAUF, 'Serienlauf'),
        (QUELLE_EINZELSCHREIBEN, 'Einzelschreiben'),
        (QUELLE_VERSAMMLUNG, 'Versammlung'),
        (QUELLE_MANUELL, 'Manuell'),
    ]
    KOPIE_KEINE = 'keine'
    KOPIE_EMAIL = 'email'
    KOPIE_POST = 'post'
    KOPIE_KANAL_CHOICES = [
        (KOPIE_KEINE, 'Keine'), (KOPIE_EMAIL, 'Per E-Mail'), (KOPIE_POST, 'Per Post'),
    ]
    KOPIE_NICHT_NOETIG = 'nicht_noetig'
    KOPIE_OFFEN = 'offen'
    KOPIE_ERLEDIGT = 'erledigt'
    KOPIE_FEHLGESCHLAGEN = 'fehlgeschlagen'
    KOPIE_STATUS_CHOICES = [
        (KOPIE_NICHT_NOETIG, 'Nicht nötig'), (KOPIE_OFFEN, 'Offen'),
        (KOPIE_ERLEDIGT, 'Erledigt'), (KOPIE_FEHLGESCHLAGEN, 'Fehlgeschlagen'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    zugang = models.ForeignKey(
        PortalZugang, on_delete=models.PROTECT, related_name='zustellungen',
    )
    person = models.ForeignKey(
        Person, on_delete=models.PROTECT, related_name='portal_zustellungen',
    )
    quelle = models.CharField(max_length=20, choices=QUELLE_CHOICES)
    objekt = models.ForeignKey(
        'objekte.Objekt', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    einheit = models.ForeignKey(
        'objekte.Einheit', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    dokument = models.ForeignKey(
        'dokumente.Dokument', on_delete=models.PROTECT, related_name='portal_zustellungen',
    )
    titel = models.CharField(max_length=255)
    kategorie = models.CharField(max_length=100, blank=True, default='')
    schreiben = models.ForeignKey(
        'korrespondenz.Schreiben', on_delete=models.PROTECT, null=True, blank=True,
        related_name='portal_zustellungen',
    )
    serienlauf = models.ForeignKey(
        'korrespondenz.Serienlauf', on_delete=models.PROTECT, null=True, blank=True,
        related_name='portal_zustellungen',
    )
    ev = models.ForeignKey(
        'versammlung.Eigentuemerversammlung', on_delete=models.PROTECT, null=True, blank=True,
        related_name='portal_zustellungen',
    )
    versandprotokoll = models.OneToOneField(
        'korrespondenz.SchreibenVersandprotokoll', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='portal_zustellung',
    )
    ev_versandprotokoll = models.OneToOneField(
        'versammlung.EVVersandprotokoll', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='portal_zustellung',
    )
    kopie_versandprotokoll = models.OneToOneField(
        'korrespondenz.SchreibenVersandprotokoll', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='portal_postkopie',
    )
    kopie_ev_versandprotokoll = models.OneToOneField(
        'versammlung.EVVersandprotokoll', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='portal_postkopie',
    )
    einwilligung = models.ForeignKey(
        PortalEinwilligung, on_delete=models.PROTECT, related_name='zustellungen',
    )

    bereitgestellt_am = models.DateTimeField(default=timezone.now, db_index=True)
    benachrichtigt_am = models.DateTimeField(null=True, blank=True)
    benachrichtigung_fehler = models.TextField(blank=True, default='')
    erinnert_am = models.DateTimeField(null=True, blank=True)
    erinnerung_fehler = models.TextField(blank=True, default='')
    zuerst_abgerufen_am = models.DateTimeField(null=True, blank=True)
    zuletzt_abgerufen_am = models.DateTimeField(null=True, blank=True)
    abruf_anzahl = models.PositiveIntegerField(default=0)

    kopie_kanal = models.CharField(
        max_length=10, choices=KOPIE_KANAL_CHOICES, default=KOPIE_KEINE,
        help_text='Snapshot der Einstellung des Zustellers beim Bereitstellen.',
    )
    kopie_status = models.CharField(
        max_length=15, choices=KOPIE_STATUS_CHOICES, default=KOPIE_NICHT_NOETIG,
    )
    kopie_fehler = models.TextField(blank=True, default='')
    post_kostenfrei = models.BooleanField(default=False)

    seiten = models.PositiveSmallIntegerField(null=True, blank=True)
    blatt = models.PositiveSmallIntegerField(null=True, blank=True)
    doppelseitig = models.BooleanField(default=False)
    porto_stufe = models.ForeignKey(
        PortoStaffel, on_delete=models.PROTECT, null=True, blank=True, related_name='zustellungen',
    )
    porto_cent = models.PositiveIntegerField(null=True, blank=True)
    seitenpreis_cent = models.PositiveIntegerField(null=True, blank=True)
    kosten_cent = models.PositiveIntegerField(null=True, blank=True)

    zurueckgezogen_am = models.DateTimeField(null=True, blank=True)
    zurueckgezogen_grund = models.TextField(blank=True, default='')
    zurueckgezogen_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name='+',
    )
    aufgabe_gemeldet = models.BooleanField(default=False)
    nachgetragen_am = models.DateTimeField(
        null=True, blank=True,
        help_text='Gesetzt = früheres Dokument, das bereits auf anderem Weg versendet und erst '
                  'nach der Portal-Zustimmung ins Postfach übernommen wurde. Keine Zustellung '
                  'im Sinne des Nachweises: nie „neu“, keine Benachrichtigung, keine Kopie. '
                  'bereitgestellt_am trägt dann das Datum des ursprünglichen Versands.',
    )

    class Meta:
        verbose_name = 'Portal-Zustellung'
        verbose_name_plural = 'Portal-Zustellungen'
        ordering = ['-bereitgestellt_am']
        indexes = [
            models.Index(fields=['zugang', '-bereitgestellt_am']),
            models.Index(fields=['serienlauf']),
            models.Index(fields=['ev']),
            models.Index(fields=['benachrichtigt_am', 'zuerst_abgerufen_am', 'erinnert_am']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['zugang', 'person', 'dokument'],
                condition=models.Q(zurueckgezogen_am__isnull=True),
                name='uniq_portal_zustellung_dokument_aktiv',
            ),
            models.CheckConstraint(
                name='pz_hoechstens_eine_quelle',
                condition=models.Q(schreiben__isnull=True) | models.Q(ev__isnull=True),
            ),
        ]

    def __str__(self):
        return f'{self.titel} -> {self.person}'


class PortalDokumentAbruf(models.Model):
    """Eine Zeile je Öffnen eines Dokuments im Portal (nur anhängen, Architektur 1.4)."""

    ART_ANSICHT = 'ansicht'
    ART_DOWNLOAD = 'download'
    ART_CHOICES = [(ART_ANSICHT, 'Ansicht'), (ART_DOWNLOAD, 'Download')]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    zustellung = models.ForeignKey(
        PortalZustellung, on_delete=models.PROTECT, related_name='abrufe',
    )
    zugang = models.ForeignKey(PortalZugang, on_delete=models.PROTECT, related_name='+')
    portal_session_id = models.UUIDField(null=True, blank=True)
    zeitpunkt = models.DateTimeField(default=timezone.now)
    art = models.CharField(max_length=10, choices=ART_CHOICES)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, default='')

    objects = AnhaengenNurQuerySet.as_manager()

    class Meta:
        verbose_name = 'Portal-Dokumentabruf'
        verbose_name_plural = 'Portal-Dokumentabrufe'
        ordering = ['-zeitpunkt']
        indexes = [models.Index(fields=['zustellung', '-zeitpunkt'])]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise EinwilligungUnveraenderlich('Ein Abruf darf nicht geändert werden.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise EinwilligungUnveraenderlich('Ein Abruf darf nicht gelöscht werden.')

    def __str__(self):
        return f'{self.zustellung_id}: {self.art} {self.zeitpunkt:%d.%m.%Y %H:%M}'


class WerbeExport(models.Model):
    """Protokoll eines Werbe-Exports (nur anhängen, Architektur 1.5).

    ``einwilligungen`` hält genau die Zeilen, die in diesem Export standen
    (Erteilungen = neu, Widerrufe). Sie werden einmalig in
    ``werbe_export_service.erstelle_export`` gesetzt; daraus lässt sich die CSV
    jederzeit unverändert neu erzeugen.
    """

    FIRMA_MAURER = 'maurer'
    FIRMA_DEMME = 'demme'
    FIRMA_CHOICES = [(FIRMA_MAURER, 'Maurer Immobilien Service'),
                     (FIRMA_DEMME, 'Demme Immobilien Verwaltung')]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    zeitpunkt = models.DateTimeField(default=timezone.now, db_index=True)
    erstellt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+',
    )
    firma = models.CharField(max_length=10, choices=FIRMA_CHOICES)
    anzahl_neu = models.PositiveIntegerField(default=0)
    anzahl_widerrufen = models.PositiveIntegerField(default=0)
    einwilligungen = models.ManyToManyField(
        PortalEinwilligung, related_name='werbe_exporte', blank=True,
    )

    class Meta:
        verbose_name = 'Werbe-Export'
        verbose_name_plural = 'Werbe-Exporte'
        ordering = ['-zeitpunkt']
        indexes = [models.Index(fields=['firma', '-zeitpunkt'])]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise EinwilligungUnveraenderlich('Ein Werbe-Export darf nicht geändert werden.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise EinwilligungUnveraenderlich('Ein Werbe-Export darf nicht gelöscht werden.')

    def __str__(self):
        return f'Werbe-Export {self.firma} {self.zeitpunkt:%d.%m.%Y %H:%M}'


class PortalSammeleinladung(models.Model):
    """Protokoll eines Sammel-Einladungslaufs für alle Eigentümer einer Liegenschaft."""

    STATUS_LAUFEND = 'laufend'
    STATUS_FERTIG = 'fertig'
    STATUS_CHOICES = [(STATUS_LAUFEND, 'Läuft'), (STATUS_FERTIG, 'Fertig')]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    objekt = models.ForeignKey(
        'objekte.Objekt', on_delete=models.CASCADE, related_name='portal_sammeleinladungen',
    )
    erstellt_von = models.ForeignKey(
        'mitarbeiter.Mitarbeiter', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    erstellt_am = models.DateTimeField(default=timezone.now)
    anzahl_geplant = models.PositiveIntegerField(default=0)
    anzahl_versendet = models.PositiveIntegerField(default=0)
    anzahl_fehler = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_LAUFEND)
    # Auswahl, die der Server geprüft hat (Personen-IDs als Text) — der Task arbeitet nur sie ab.
    person_ids = models.JSONField(default=list, blank=True)
    fehler = models.JSONField(default=list, blank=True)  # [{person, text}]

    class Meta:
        verbose_name = 'Portal-Sammeleinladung'
        verbose_name_plural = 'Portal-Sammeleinladungen'
        ordering = ['-erstellt_am']

    def __str__(self):
        return f'Sammeleinladung {self.objekt_id} {self.erstellt_am:%d.%m.%Y %H:%M}'
