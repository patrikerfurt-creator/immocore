from decimal import Decimal
from uuid import uuid4
from datetime import date
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import Q
from apps.objekte.models import Einheit, Objekt
from .services.mietvertrag_warnungen import mietvertrag_vertragswarnungen
from .services.bk_vertrag import bk_sperrfehler, bk_verbucht_sperrfehler
from .services.miet_sperren import (
    staffel_loeschsperre, staffel_sperrfehler, vertrag_sperrfehler,
)


class SEPAMandat(models.Model):
    SEQUENCE_TYPE_CHOICES = [
        ('RCUR', 'Wiederkehrend (RCUR)'),
        ('FRST', 'Erstlastschrift (FRST)'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    mandatsreferenz = models.CharField(max_length=35, unique=True)
    iban = models.CharField(max_length=34)
    bic = models.CharField(max_length=11, blank=True)
    unterzeichnet_am = models.DateField()
    aktiv = models.BooleanField(default=True)
    sequence_type = models.CharField(
        max_length=4,
        choices=SEQUENCE_TYPE_CHOICES,
        default='RCUR',
        blank=True,
        verbose_name='Sequenz-Typ',
        help_text='FRST = Erstlastschrift, RCUR = Folgelastschrift',
    )

    QUELLE_VERWALTUNG = 'verwaltung'
    QUELLE_PORTAL = 'portal'
    QUELLE_CHOICES = [
        (QUELLE_VERWALTUNG, 'Verwaltung'),
        (QUELLE_PORTAL, 'Portal (Magic Link)'),
    ]

    person = models.ForeignKey(
        'Person', on_delete=models.PROTECT, null=True, blank=True,
        related_name='sepa_mandate', verbose_name='Mandatsgeber',
    )
    eigentumsverhaeltnis = models.ForeignKey(
        'EigentumsVerhaeltnis', on_delete=models.PROTECT, null=True, blank=True,
        related_name='sepa_mandate',
        help_text='Leer (und ohne Mietvertrag) = Sammelmandat für alle Einheiten '
                  'des Mandatsgebers; gesetzt = nur diese Einheit.',
    )
    mietvertrag = models.ForeignKey(
        'Mietvertrag', on_delete=models.PROTECT, null=True, blank=True,
        related_name='sepa_mandate', verbose_name='Mietvertrag',
        help_text='Mieter-Mandat (Lastschrift der Miete) für genau diesen Mietvertrag. '
                  'Nie zugleich mit Eigentumsverhältnis; wird vom WEG-Hausgeld-Resolver '
                  'niemals berücksichtigt.',
    )
    quelle = models.CharField(
        max_length=20, choices=QUELLE_CHOICES, default=QUELLE_VERWALTUNG,
    )

    class Meta:
        verbose_name = 'SEPA-Mandat'
        verbose_name_plural = 'SEPA-Mandate'
        ordering = ['-unterzeichnet_am']
        constraints = [
            models.CheckConstraint(
                name='ck_mandat_ev_braucht_person',
                check=Q(eigentumsverhaeltnis__isnull=True) | Q(person__isnull=False),
            ),
            models.UniqueConstraint(
                fields=['eigentumsverhaeltnis'],
                condition=Q(aktiv=True, eigentumsverhaeltnis__isnull=False),
                name='uniq_aktives_mandat_je_ev',
            ),
            models.UniqueConstraint(
                fields=['person'],
                condition=Q(
                    aktiv=True, eigentumsverhaeltnis__isnull=True, mietvertrag__isnull=True,
                ),
                name='uniq_aktives_sammelmandat_je_person',
            ),
            models.CheckConstraint(
                condition=Q(eigentumsverhaeltnis__isnull=True) | Q(mietvertrag__isnull=True),
                name='ck_mandat_nicht_ev_und_mietvertrag',
            ),
            models.CheckConstraint(
                condition=Q(mietvertrag__isnull=True) | Q(person__isnull=False),
                name='ck_mandat_mietvertrag_braucht_person',
            ),
            models.UniqueConstraint(
                fields=['mietvertrag'],
                condition=Q(aktiv=True, mietvertrag__isnull=False),
                name='uniq_aktives_mandat_je_mietvertrag',
            ),
        ]

    def __str__(self):
        return f"{self.mandatsreferenz} ({self.iban})"

    @property
    def ist_sammelmandat(self) -> bool:
        # Ein Mieter-Mandat (Mietvertrag gesetzt) ist nie ein Sammelmandat (N3).
        return self.eigentumsverhaeltnis_id is None and self.mietvertrag_id is None

    @property
    def ist_mietermandat(self) -> bool:
        return self.mietvertrag_id is not None

    def clean(self):
        super().clean()
        if self.mietvertrag_id is None:
            return
        if self.eigentumsverhaeltnis_id is not None:
            raise ValidationError(
                'Ein Mandat gilt entweder für ein Eigentumsverhältnis oder für einen '
                'Mietvertrag, nicht für beides.'
            )
        if self.person_id is None:
            raise ValidationError({'person': 'Ein Mieter-Mandat braucht einen Mandatsgeber.'})
        if self.mietvertrag.mieter_id != self.person_id:
            raise ValidationError({
                'person': 'Der Mandatsgeber muss der Mieter des Mietvertrags sein.',
            })


def erster_listenwert(liste, schluessel: tuple[str, ...]) -> str:
    """Erster brauchbarer Wert einer Kontakt-JSON-Liste.

    Eintraege koennen Strings oder Dicts sein (historisch gewachsen).
    Gleiche Lesereihenfolge wie ``portal.services.zugang_service.person_email``
    und ``versammlung.services.einladung_service._erste_email`` — die drei
    muessen dieselbe Adresse liefern, sonst geht der Portal-Login gegen eine
    andere Adresse als die Einladungsmail.
    """
    for eintrag in (liste or []):
        if isinstance(eintrag, str) and eintrag.strip():
            return eintrag.strip()
        if isinstance(eintrag, dict):
            for s in schluessel:
                wert = (eintrag.get(s) or '').strip()
                if wert:
                    return wert
    return ''


class Person(models.Model):
    PERSON_TYP_CHOICES = [
        ('100', 'Eigentümer'),
        ('200', 'Mieter'),
        ('300', 'Kreditor'),
        ('400', 'Sonstiges'),
        ('500', 'Zustellungsbevollmächtigter'),
    ]

    ANREDE_CHOICES = [
        ('Herr', 'Herr'),
        ('Frau', 'Frau'),
        ('Eheleute', 'Eheleute'),
        ('Herren', 'Herren'),
        ('Damen', 'Damen'),
        ('Herr und Frau', 'Herr und Frau'),
        ('Firma', 'Firma'),
        ('', '–'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    personennummer = models.CharField(max_length=20, unique=True, blank=True)
    person_typ = models.CharField(max_length=100, choices=PERSON_TYP_CHOICES)
    anrede = models.CharField(max_length=20, blank=True, default='', choices=ANREDE_CHOICES)
    titel  = models.CharField(max_length=50, blank=True, default='', verbose_name='Titel',
                              help_text='Akademischer Titel, z.B. Dr., Prof. Dr.')
    titel2 = models.CharField(max_length=50, blank=True, default='', verbose_name='Titel 2. Person',
                              help_text='Akademischer Titel der zweiten Person (bei Eheleuten)')
    ist_firma = models.BooleanField(default=False)
    vorname = models.CharField(max_length=100, blank=True)
    nachname = models.CharField(max_length=100, blank=True)
    vorname2 = models.CharField(max_length=100, blank=True)
    nachname2 = models.CharField(max_length=100, blank=True)
    briefanrede = models.CharField(
        max_length=255, blank=True, default='',
        verbose_name='Briefanrede',
        help_text='z.B. "Sehr geehrte Frau Müller"',
    )
    briefanrede2 = models.CharField(
        max_length=255, blank=True, default='',
        verbose_name='Briefanrede 2. Person',
        help_text='Briefanrede der zweiten Person (bei Eheleuten)',
    )
    firmenname = models.CharField(max_length=255, blank=True)
    email = models.EmailField(blank=True)       # Legacy — bleibt für Kompatibilität
    telefon = models.CharField(max_length=50, blank=True)  # Legacy
    emails        = models.JSONField(default=list, verbose_name='E-Mail-Adressen')
    telefonnummern = models.JSONField(default=list, verbose_name='Telefonnummern')
    # Einzelfelder sind führend; ``adresse`` bleibt als zusammengesetzter
    # Textblock erhalten, weil ihn mehrere Stellen direkt als Anschrift
    # verwenden (Anschreiben-PDF Jahresabrechnung, EV-Postversand).
    # ``save()`` hält beides synchron — siehe ``_synchronisiere_adresse``.
    strasse = models.CharField(max_length=255, blank=True, default='', verbose_name='Straße')
    hausnummer = models.CharField(max_length=20, blank=True, default='', verbose_name='Hausnummer')
    plz = models.CharField(max_length=10, blank=True, default='', verbose_name='PLZ')
    ort = models.CharField(max_length=100, blank=True, default='', verbose_name='Ort')
    adresse = models.TextField(
        blank=True,
        help_text='Automatisch aus Straße/Hausnummer/PLZ/Ort zusammengesetzt. '
                  'Nicht direkt pflegen — die Einzelfelder sind führend.',
    )
    ibans = models.JSONField(default=list)
    briefanrede  = models.CharField(max_length=200, blank=True, default='')
    briefanrede2 = models.CharField(max_length=200, blank=True, default='')
    sepa_mandat = models.ForeignKey(
        SEPAMandat, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='personen'
    )
    ZUSTELLWEG_CHOICES = [
        ('post',  'Post'),
        ('email', 'E-Mail'),
    ]
    zustellweg = models.CharField(
        max_length=10, choices=ZUSTELLWEG_CHOICES, default='post',
        verbose_name='Zustellweg',
        help_text='Bevorzugter Zustellweg für Schreiben; E-Mail nur mit Zustimmung.',
    )
    zustellweg_zustimmung_am = models.DateTimeField(
        null=True, blank=True, verbose_name='Zustimmung E-Mail-Zustellung am',
    )
    zustellungsbevollmaechtigter = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='vertretene_personen',
        limit_choices_to={'person_typ': '500'},
        verbose_name='Zustellungsbevollmächtigter',
        help_text='Wenn gesetzt, gehen alle Schreiben, Mails und PDFs nur noch '
                  'an diese Person (Typ Zustellungsbevollmächtigter).',
    )

    _PAAR = {
        'Eheleute':      ('Frau',  'Herr'),
        'Herren':        ('Herr',  'Herr'),
        'Damen':         ('Frau',  'Frau'),
        'Herr und Frau': ('Frau',  'Herr'),
    }

    @staticmethod
    def _zeile(einzel_anrede: str, titel: str, name: str, gross: bool) -> str:
        prefix = 'Sehr' if gross else 'sehr'
        endung = 'er' if einzel_anrede == 'Herr' else 'e'
        titel_part = f'{titel} ' if titel else ''
        return f'{prefix} geehrt{endung} {einzel_anrede} {titel_part}{name},'

    @classmethod
    def auto_briefanreden(
        cls,
        anrede: str,
        nachname: str = '',
        nachname2: str = '',
        firmenname: str = '',
        ist_firma: bool = False,
        titel: str = '',
        titel2: str = '',
    ) -> tuple[str, str]:
        if ist_firma or anrede == 'Firma':
            return 'Sehr geehrte Damen und Herren,', ''

        paar = cls._PAAR.get(anrede)
        if paar:
            a1, a2 = paar
            n1 = nachname.strip()
            n2 = (nachname2.strip() or nachname.strip())
            return cls._zeile(a1, titel, n1, gross=True), cls._zeile(a2, titel2, n2, gross=False)

        if anrede == 'Herr':
            return cls._zeile('Herr', titel, nachname.strip(), gross=True), ''
        if anrede == 'Frau':
            return cls._zeile('Frau', titel, nachname.strip(), gross=True), ''

        return '', ''

    def _synchronisiere_adresse(self) -> None:
        """Hält ``adresse`` und die Einzelfelder konsistent.

        Zwei Richtungen, damit der Umstieg niemanden aussperrt:

        * Einzelfelder gefüllt → ``adresse`` wird daraus neu gebaut. Sie
          sind die führende Quelle.
        * Nur ``adresse`` gefüllt (Altcode, Fixtures, Skripte, die weiter
          den Textblock setzen) → die Einzelfelder werden daraus zerlegt,
          statt leer zu bleiben.
        """
        from .adresse import baue_adresse, zerlege_adresse

        if any([self.strasse, self.hausnummer, self.plz, self.ort]):
            self.adresse = baue_adresse(self.strasse, self.hausnummer, self.plz, self.ort)
        elif (self.adresse or '').strip():
            teile = zerlege_adresse(self.adresse)
            self.strasse = teile['strasse']
            self.hausnummer = teile['hausnummer']
            self.plz = teile['plz']
            self.ort = teile['ort']

    def _synchronisiere_legacyfelder(self):
        """Haelt ``email``/``telefon`` am ersten Eintrag der JSON-Listen.

        Gelesen wird im Projekt zuerst aus ``emails``/``telefonnummern``,
        geschrieben hat das Bearbeitungsformular aber nur diese Listen — das
        Legacy-Feld behielt dadurch dauerhaft den Import-Wert, und Personen-
        liste, Objekt- und Prozessansicht zeigten eine veraltete Adresse.

        Nur uebernehmen, wenn die Liste einen Wert hergibt: bei den vielen
        Bestandspersonen mit leerer Liste ist das Legacy-Feld die einzige
        Quelle und darf nicht geleert werden.
        """
        mail = erster_listenwert(self.emails, ('adresse', 'email', 'wert'))
        if mail:
            self.email = mail
        telefon = erster_listenwert(self.telefonnummern, ('nummer', 'telefon', 'wert'))
        if telefon:
            self.telefon = telefon

    def save(self, *args, **kwargs):
        if not self.briefanrede:
            self.briefanrede, self.briefanrede2 = self.auto_briefanreden(
                self.anrede, self.nachname, self.nachname2, self.firmenname, self.ist_firma,
                titel=self.titel, titel2=self.titel2,
            )
        self._synchronisiere_adresse()
        self._synchronisiere_legacyfelder()

        # Ein Teil-Save darf die mitgepflegten Adressfelder nicht verlieren:
        # wer 'strasse' speichert, meint auch das daraus gebaute 'adresse'.
        felder = kwargs.get('update_fields')
        if felder is not None:
            felder = set(felder)
            if felder & {'strasse', 'hausnummer', 'plz', 'ort', 'adresse'}:
                felder = felder | {
                    'strasse', 'hausnummer', 'plz', 'ort', 'adresse',
                }
            # Analog fuer die Kontaktdaten: wer 'emails' speichert, meint
            # auch das daraus gespiegelte 'email'.
            if 'emails' in felder:
                felder = felder | {'email'}
            if 'telefonnummern' in felder:
                felder = felder | {'telefon'}
            kwargs['update_fields'] = felder
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = 'Person'
        verbose_name_plural = 'Personen'
        ordering = ['nachname', 'vorname', 'firmenname']

    @property
    def name(self):
        if self.ist_firma:
            return self.firmenname
        name1 = f"{self.vorname} {self.nachname}".strip()
        name2 = f"{self.vorname2} {self.nachname2}".strip()
        if name2:
            return f"{name1} und {name2}"
        return name1

    def __str__(self):
        return self.name or f"Person {self.id}"

    def zustell_adressat(self) -> 'Person':
        """Die Person, an die tatsächlich zugestellt wird.

        Ist ein Zustellungsbevollmächtigter hinterlegt, übernimmt dieser
        komplett (Anschrift, Name, Briefanrede, Mail, Zustellweg). Sonst die
        Person selbst. Bewusst nur **ein** Hop: ein Bevollmächtigter hat selbst
        keinen Bevollmächtigten (siehe ``clean``), damit es keine Ketten gibt.
        """
        return self.zustellungsbevollmaechtigter or self

    def clean(self):
        super().clean()
        zb = self.zustellungsbevollmaechtigter
        if zb is not None:
            if zb.pk == self.pk:
                raise ValidationError({
                    'zustellungsbevollmaechtigter':
                        'Eine Person kann nicht ihr eigener Zustellungsbevollmächtigter sein.',
                })
            if zb.person_typ != '500':
                raise ValidationError({
                    'zustellungsbevollmaechtigter':
                        'Der Zustellungsbevollmächtigte muss vom Typ '
                        '"Zustellungsbevollmächtigter" (500) sein.',
                })
            if self.person_typ == '500':
                raise ValidationError({
                    'zustellungsbevollmaechtigter':
                        'Ein Zustellungsbevollmächtigter kann selbst keinen '
                        'Zustellungsbevollmächtigten haben.',
                })


class EigentumsVerhaeltnis(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    einheit = models.ForeignKey(
        Einheit, on_delete=models.CASCADE, related_name='eigentumsverhaeltnisse'
    )
    person = models.ForeignKey(
        Person, on_delete=models.PROTECT, related_name='eigentumsverhaeltnisse'
    )
    beginn = models.DateField()
    ende = models.DateField(null=True, blank=True, help_text='Null = aktuell aktiv')

    class Meta:
        verbose_name = 'Eigentumsverhältnis'
        verbose_name_plural = 'Eigentumsverhältnisse'
        ordering = ['-beginn']
        constraints = [
            models.UniqueConstraint(
                fields=['einheit'],
                condition=Q(ende__isnull=True),
                name='uniq_aktiver_vertrag_je_einheit',
            ),
        ]

    def hausgeld_aktuell(self, abrechnungsart_code: str, stichtag: date | None = None):
        """Letzter Betrag mit gueltig_ab <= stichtag für die Abrechnungsart."""
        stichtag = stichtag or date.today()
        return (
            HausgeldHistorie.objects
            .filter(
                eigentumsverhaeltnis=self,
                abrechnungsart__code=abrechnungsart_code,
                gueltig_ab__lte=stichtag,
            )
            .order_by('-gueltig_ab', '-erstellt_am')
            .values_list('betrag', flat=True)
            .first()
        )

    def hausgeld_alle_aktuell(self, stichtag: date | None = None) -> dict:
        """Dict {abr_code: betrag} mit je letztem gültigem Wert je Abrechnungsart."""
        stichtag = stichtag or date.today()
        rows = (
            HausgeldHistorie.objects
            .filter(eigentumsverhaeltnis=self, gueltig_ab__lte=stichtag)
            .order_by('abrechnungsart__code', '-gueltig_ab', '-erstellt_am')
            .distinct('abrechnungsart__code')
            .values_list('abrechnungsart__code', 'betrag')
        )
        return dict(rows)

    @property
    def hausgeld_soll(self):
        """Summe der aktuell gültigen Beträge über alle Abrechnungsarten."""
        betraege = self.hausgeld_alle_aktuell()
        if not betraege:
            return None
        return sum(betraege.values(), Decimal('0'))

    @property
    def ist_aktiv(self):
        return self.ende is None

    def __str__(self):
        return f"{self.person.name} — {self.einheit} (ab {self.beginn})"


class HausgeldHistorie(models.Model):
    QUELLE_CHOICES = [
        ('beschluss', 'Beschluss'),
        ('import',    'Import (Massenimport / Erstanlage)'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    eigentumsverhaeltnis = models.ForeignKey(
        EigentumsVerhaeltnis, on_delete=models.CASCADE, related_name='hausgeld_eintraege'
    )
    abrechnungsart = models.ForeignKey(
        'konten.Abrechnungsart',
        on_delete=models.PROTECT,
        null=True, blank=True,
        related_name='hausgeld_eintraege',
        help_text='z.B. 900 (Hausgeld), 911 (Rücklage I)',
    )
    ba = models.ForeignKey(
        'buchhaltung.Buchungsart',
        on_delete=models.PROTECT,
        null=True, blank=True,
        related_name='hausgeld_historien',
        help_text='Buchungsart aus dem Hausgeld-Nebenbuch (z.B. 900, 911)',
    )
    betrag = models.DecimalField(
        max_digits=10, decimal_places=2,
        help_text='Monatliches Soll in EUR. 0,00 ist erlaubt.',
    )
    gueltig_ab = models.DateField(
        help_text='Datum, ab dem dieser Betrag gilt. Typisch der 1. eines Monats.',
    )
    gueltig_bis = models.DateField(
        null=True, blank=True,
        help_text='Letzter Gültigkeitstag. NULL = aktuell gültig.',
    )
    wirtschaftsplan_jahr = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Wirtschaftsplan-Jahr, das diese Änderung ausgelöst hat.',
    )
    quelle = models.CharField(max_length=20, choices=QUELLE_CHOICES)
    beschluss = models.ForeignKey(
        'buchhaltung.WirtschaftsplanBeschluss',
        on_delete=models.PROTECT,
        null=True, blank=True,
        related_name='hausgeld_historien',
    )
    quelle_wp = models.ForeignKey(
        'abrechnung_wp.Wirtschaftsplan',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='hausgeld_historien',
    )
    import_referenz = models.CharField(
        max_length=100, null=True, blank=True,
        help_text='Pflicht wenn quelle=import. Identifiziert den Import-Lauf.',
    )
    bemerkung = models.CharField(max_length=200, blank=True)
    erstellt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='hausgeld_historien'
    )
    erstellt_am = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        verbose_name = 'Hausgeld-Historie'
        verbose_name_plural = 'Hausgeld-Historien'
        ordering = ['eigentumsverhaeltnis', 'abrechnungsart', '-gueltig_ab']
        constraints = [
            models.UniqueConstraint(
                fields=['eigentumsverhaeltnis', 'abrechnungsart', 'gueltig_ab'],
                name='uniq_historie_je_vertrag_abrart_datum',
            ),
            models.CheckConstraint(
                name='hausgeld_historie_quelle_consistency',
                check=(
                    (
                        Q(quelle='beschluss')
                        & (Q(beschluss__isnull=False) | Q(quelle_wp__isnull=False))
                        & Q(import_referenz__isnull=True)
                    )
                    | (Q(quelle='import') & Q(beschluss__isnull=True) & Q(quelle_wp__isnull=True) & Q(import_referenz__isnull=False))
                ),
            ),
        ]
        indexes = [
            models.Index(
                fields=['eigentumsverhaeltnis', 'abrechnungsart', '-gueltig_ab'],
                name='idx_hausgeld_ev_abr_datum',
            ),
        ]

    def __str__(self):
        abr = self.abrechnungsart.code if self.abrechnungsart else '—'
        return f"{self.eigentumsverhaeltnis} — {abr} — {self.betrag} € ab {self.gueltig_ab}"


class Mietvertrag(models.Model):
    STATUS_CHOICES = [
        ('aktiv', 'Aktiv'),
        ('gekuendigt', 'Gekündigt'),
        ('beendet', 'Beendet'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    einheit = models.ForeignKey(
        Einheit, on_delete=models.CASCADE, related_name='mietvertraege'
    )
    mieter = models.ForeignKey(
        Person, on_delete=models.PROTECT, related_name='mietvertraege'
    )
    beginn = models.DateField()
    ende = models.DateField(null=True, blank=True)
    kaltmiete = models.DecimalField(max_digits=10, decimal_places=2)
    nebenkosten_vorauszahlung = models.DecimalField(
        max_digits=10, decimal_places=2, default=0
    )
    umsatzsteuer_option = models.BooleanField(
        default=False,
        help_text='False = steuerfrei (§ 4 Nr. 12 UStG), True = steuerpflichtig (§ 9 UStG).',
    )
    ust_satz = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('19.00'),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text='Greift nur bei umsatzsteuer_option=True.',
    )
    kaution = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))
    status = models.CharField(
        max_length=12, choices=STATUS_CHOICES, default='aktiv', db_index=True,
    )
    vertragsnummer = models.CharField(
        max_length=30, unique=True, blank=True,
        help_text='Wird automatisch vergeben: MV-<objektnummer>-<lfd4>.',
    )
    vertragsabschluss = models.DateField(
        null=True, blank=True,
        help_text='Datum des Vertragsabschlusses; Fristbeginn für den Kündigungsverzicht '
                  '(Fallback: Vertragsbeginn).',
    )
    kuendigungsverzicht_bis = models.DateField(
        null=True, blank=True,
        help_text='Ende des beiderseitigen Kündigungsverzichts; leer = kein Verzicht.',
    )
    SCHULDNER_TYP_CHOICES = [
        ('verbraucher', 'Verbraucher'),
        ('unternehmer', 'Unternehmer'),
    ]
    schuldner_typ = models.CharField(
        max_length=12, choices=SCHULDNER_TYP_CHOICES, null=True, blank=True,
        verbose_name='Schuldnertyp',
        help_text='Verbraucher oder Unternehmer (§ 13/§ 14 BGB) - bestimmt Verzugszins (§ 288 BGB) und '
                  'Zahlungswirksamkeit im Mahnwesen. Leer = Mahnwesen lehnt den Vertrag ab. '
                  'Bestand wurde aus dem Einheitentyp vorbelegt (Gewerbe = Unternehmer) und ist zu bestätigen.',
    )

    # Auto-Buchung Mieterzahlungen (Stufe 4f-9a): Opt-OUT je Vertrag (Entscheidung N3).
    autobuchung_ausgeschlossen = models.BooleanField(
        default=False, verbose_name='Von der Auto-Buchung ausgeschlossen',
        help_text='True: Zahlungen dieses Vertrags werden nie automatisch (auch nicht im Probelauf als „würde buchen“) gebucht.',
    )
    autobuchung_ausgeschlossen_grund = models.TextField(
        blank=True, verbose_name='Grund des Ausschlusses von der Auto-Buchung',
    )

    # Betriebskostenabrechnung Mieter (Phase 6a, Stammdaten; die Abrechnung selbst folgt in 6b ff.).
    MIETVERHAELTNIS_ART_CHOICES = [
        ('wohnraum', 'Wohnraum'),
        ('gewerbe', 'Gewerbe'),
    ]
    BK_UMLAGE_MODELL_CHOICES = [
        ('abrechnung', 'Vorauszahlung mit Abrechnung'),
        ('pauschale', 'Pauschale (keine Abrechnung)'),
        ('keine', 'Keine Umlage vereinbart'),
    ]
    mietverhaeltnis_art = models.CharField(
        max_length=8, choices=MIETVERHAELTNIS_ART_CHOICES, blank=True, default='',
        verbose_name='Mietverhältnis: Wohnraum oder Gewerbe',
        help_text='Leer = noch nicht bestätigt. Der Vorschlag kommt aus dem Einheitentyp und ist zu bestätigen.',
    )
    mietverhaeltnis_art_bestaetigt_am = models.DateTimeField(null=True, blank=True, editable=False)
    mietverhaeltnis_art_bestaetigt_von = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, editable=False, related_name='+',
    )
    bk_umlage_modell = models.CharField(
        max_length=10, choices=BK_UMLAGE_MODELL_CHOICES, default='keine',
        verbose_name='Betriebskosten: Umlagemodell',
        help_text='Konservativer Standard: keine Umlage. Nur „Vorauszahlung mit Abrechnung“ wird abgerechnet.',
    )
    bk_alle_betrkv = models.BooleanField(
        default=False, verbose_name='Alle Betriebskosten nach BetrKV § 2 vereinbart',
        help_text='Verweis auf die Betriebskostenverordnung; die Auswahl einzelner Kostenarten ist dann nicht nötig.',
    )
    bk_kostenarten = models.ManyToManyField(
        'buchhaltung.BKKostenart', blank=True, related_name='mietvertraege',
        verbose_name='Vereinbarte Kostenarten',
    )

    class Meta:
        verbose_name = 'Mietvertrag'
        verbose_name_plural = 'Mietverträge'
        ordering = ['-beginn']
        constraints = [
            models.CheckConstraint(
                condition=Q(ust_satz__gte=0) & Q(ust_satz__lte=100),
                name='ck_mietvertrag_ust_satz_bereich',
            ),
            models.CheckConstraint(
                condition=Q(ende__isnull=True) | Q(ende__gte=models.F('beginn')),
                name='ck_mietvertrag_ende_nach_beginn',
            ),
            models.CheckConstraint(
                condition=Q(status='aktiv') | Q(ende__isnull=False),
                name='ck_mietvertrag_status_ende',
            ),
            models.UniqueConstraint(
                fields=['einheit'],
                condition=Q(ende__isnull=True),
                name='uniq_aktiver_mietvertrag_je_einheit',
            ),
            models.CheckConstraint(
                condition=Q(kuendigungsverzicht_bis__isnull=True)
                | Q(kuendigungsverzicht_bis__gte=models.F('beginn')),
                name='ck_mietvertrag_verzicht_nach_beginn',
            ),
        ]

    def __str__(self):
        return f"{self.mieter.name} — {self.einheit} (ab {self.beginn})"

    def save(self, *args, **kwargs):
        if not self.vertragsnummer:
            with transaction.atomic():
                self.vertragsnummer = self._naechste_vertragsnummer()
                super().save(*args, **kwargs)
            return
        super().save(*args, **kwargs)

    def _naechste_vertragsnummer(self) -> str:
        """Vergibt die nächste laufende Nummer je Objekt (Zeilensperre auf dem Objekt).

        Muss innerhalb einer Transaktion laufen. Die Nummer ist die höchste
        vorhandene laufende Nummer des Objekts + 1. Die Nummer eines gelöschten
        höchsten Vertrags kann dadurch wiederverwendet werden — das ist
        akzeptiert, weil Verträge mit Personenkonto per PROTECT nicht löschbar
        sind.
        """
        objekt = Objekt.objects.select_for_update().get(pk=self.einheit.objekt_id)
        praefix = f'MV-{objekt.objektnummer}-'
        hoechste = 0
        for nr in (
            Mietvertrag.objects.filter(vertragsnummer__startswith=praefix)
            .values_list('vertragsnummer', flat=True)
        ):
            rest = nr[len(praefix):]
            if rest.isdigit():
                hoechste = max(hoechste, int(rest))
        return f'{praefix}{hoechste + 1:04d}'

    def clean(self):
        super().clean()
        fehler = {}
        if (
            self.umsatzsteuer_option
            and self.einheit_id
            and not self.einheit.objekt.umsatzsteuer_pflichtig
        ):
            fehler['umsatzsteuer_option'] = (
                'Umsatzsteuer-Option nur in einem umsatzsteuerpflichtigen Objekt '
                'zulässig (Objekt „ohne Steuer“).'
            )
        if self.ende and self.beginn and self.ende < self.beginn:
            fehler['ende'] = 'Das Vertragsende darf nicht vor dem Vertragsbeginn liegen.'
        if (
            self.kuendigungsverzicht_bis and self.beginn
            and self.kuendigungsverzicht_bis < self.beginn
        ):
            fehler['kuendigungsverzicht_bis'] = (
                'Das Ende des Kündigungsverzichts darf nicht vor dem Vertragsbeginn liegen.'
            )
        # Sperren nach der ersten nicht stornierten Miet-Sollstellung (Stufe 3, Design F).
        for feld, meldung in vertrag_sperrfehler(self).items():
            fehler.setdefault(feld, meldung)
        # Sperre nach Aufnahme in eine BK-Abrechnung (Phase 6a: Hook, ab 6b mit Tabelle).
        for feld, meldung in bk_sperrfehler(self).items():
            fehler.setdefault(feld, meldung)
        # Sperre nach VERBUCHTER BK-Abrechnung (Stufe 6c-4): Einheit, Beginn, USt-Option/-Satz, Vertragsende (Serializer und Admin laufen ueber clean()).
        for feld, meldung in bk_verbucht_sperrfehler(self).items():
            fehler.setdefault(feld, meldung)
        if fehler:
            raise ValidationError(fehler)

    def hat_miet_sollstellungen(self) -> bool:
        """True, wenn für diesen Vertrag eine nicht stornierte Miet-Sollstellung (typ 'miete') existiert.

        Nebenforderungen (Mahngebühr, Verzugszinsen, ...) zählen nicht und sperren nichts.

        Reine Abfrage ohne Sperrlogik; die Sperren der Vertragsfelder setzen
        Aufrufer (clean/Serializer/Admin) auf diese Methode auf.
        """
        if self._state.adding:
            return False
        from apps.buchhaltung.models import MietSollstellung
        return MietSollstellung.objects.filter(
            mietvertrag=self, storniert_am__isnull=True, typ='miete',
        ).exists()

    def hat_aktiven_saldovortrag(self) -> bool:
        """True, wenn für diesen Vertrag ein nicht stornierter Saldovortrag (Altbestand, Stufe 4f-4a) existiert."""
        if self._state.adding:
            return False
        from apps.buchhaltung.models import MietSollstellung
        return MietSollstellung.objects.filter(
            mietvertrag=self, storniert_am__isnull=True, typ='saldovortrag',
        ).exists()

    def kaltmiete_am(self, stichtag: date) -> Decimal:
        """Gültige Kaltmiete zum Stichtag.

        ``kaltmiete`` ist die Anfangsmiete (gilt ab ``beginn`` bis zur ersten Stufe,
        ebenso für Stichtage vor ``beginn``); danach gilt die letzte Stufe mit
        ``gueltig_ab <= stichtag``.
        """
        gueltig = self.kaltmiete
        for stufe in sorted(self.staffeln.all(), key=lambda s: s.gueltig_ab):
            if stufe.gueltig_ab <= stichtag:
                gueltig = stufe.kaltmiete
            else:
                break
        return gueltig

    def vertragswarnungen(self) -> list[str]:
        """Nicht blockierende Warnungen zu Kündigungsverzicht und Staffelmiete."""
        staffeln = []
        if not self._state.adding:
            staffeln = [(s.gueltig_ab, s.kaltmiete) for s in self.staffeln.all()]
        return mietvertrag_vertragswarnungen(
            self.beginn, self.ende, self.vertragsabschluss,
            self.kuendigungsverzicht_bis, self.kaltmiete, staffeln,
        )

    def konsistenz_warnungen(self) -> list[str]:
        """Nicht blockierende Hinweise zur Konsistenz von Vertrag und Einheit sowie Vertragsklauseln."""
        warnungen = self._einheit_warnungen()
        warnungen.extend(self.vertragswarnungen())
        return warnungen

    def _einheit_warnungen(self) -> list[str]:
        """Konsistenz zwischen Umsatzsteuer-Option des Vertrags und der Einheit."""
        warnungen = []
        if not (self.umsatzsteuer_option and self.einheit_id):
            return warnungen
        einheit = self.einheit
        if einheit.umsatzsteuer_abrechnungsart == 'brutto':
            warnungen.append(
                'Die Einheit ist als „brutto“ geführt, der Vertrag hat aber eine '
                'Umsatzsteuer-Option. Bitte die Abrechnungsart der Einheit prüfen.'
            )
        if einheit.einheit_typ == 'Wohnung':
            warnungen.append(
                'Die Einheit ist eine Wohnung; eine Umsatzsteuer-Option bei '
                'Wohnraumvermietung ist in der Regel nicht zulässig (§ 9 Abs. 2 UStG).'
            )
        return warnungen


def staffel_monatserster_fehler(gueltig_ab) -> str:
    """Fehlermeldung, wenn ein Staffelbeginn kein Monatserster ist; sonst leerer String.

    Staffelwechsel mitten im Monat werden von der Miet-Sollstellung nicht
    abgebildet (kein tagesgenaues Splitten einer Periode).
    """
    if gueltig_ab is not None and gueltig_ab.day != 1:
        return (
            f'Staffel ab {gueltig_ab.isoformat()}: Der Stufenbeginn muss ein '
            'Monatserster sein (Staffelwechsel mitten im Monat werden nicht unterstützt).'
        )
    return ''


class MietvertragPersonen(models.Model):
    """Personenzahl im Mietverhältnis ab einem Stichtag (Historie für den Personenschlüssel der BK-Abrechnung).

    Gültig ab ``gueltig_ab`` bis zum nächsten Eintrag; vor dem ersten Eintrag ist die Personenzahl unbekannt (0 = Hindernis).
    Logik: ``services/mietvertrag_personen`` (tagegenau).
    """

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    vertrag = models.ForeignKey(Mietvertrag, on_delete=models.CASCADE, related_name='personenzahlen')
    gueltig_ab = models.DateField()
    anzahl = models.PositiveSmallIntegerField(help_text='Anzahl der Personen im Haushalt bzw. Nutzer (0 = unbewohnt).')

    class Meta:
        verbose_name = 'Personenzahl im Mietverhältnis'
        verbose_name_plural = 'Personenzahlen im Mietverhältnis'
        ordering = ['vertrag_id', 'gueltig_ab']
        constraints = [
            models.UniqueConstraint(fields=['vertrag', 'gueltig_ab'], name='uniq_mietvertrag_personen_datum'),
            models.CheckConstraint(condition=Q(anzahl__gte=0), name='ck_mietvertrag_personen_anzahl'),
        ]

    def __str__(self):
        return f"{self.vertrag_id}: {self.anzahl} Person(en) ab {self.gueltig_ab}"


class Mietstaffel(models.Model):
    """Erhöhungsstufe einer Staffelmiete (§ 557a BGB); `Mietvertrag.kaltmiete` bleibt die Anfangsmiete."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    mietvertrag = models.ForeignKey(
        Mietvertrag, on_delete=models.CASCADE, related_name='staffeln'
    )
    gueltig_ab = models.DateField(help_text='Stufenbeginn; muss nach dem Vertragsbeginn liegen.')
    kaltmiete = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0'))],
        help_text='Neue absolute Kaltmiete (Betrag in Euro, kein Prozentwert).',
    )

    class Meta:
        verbose_name = 'Mietstaffel'
        verbose_name_plural = 'Mietstaffeln'
        ordering = ['gueltig_ab']
        constraints = [
            models.CheckConstraint(
                condition=Q(kaltmiete__gte=0),
                name='ck_mietstaffel_kaltmiete_nicht_negativ',
            ),
            models.UniqueConstraint(
                fields=['mietvertrag', 'gueltig_ab'],
                name='uniq_mietstaffel_je_vertrag_datum',
            ),
        ]

    def clean(self):
        super().clean()
        meldung = staffel_monatserster_fehler(self.gueltig_ab)
        if meldung:
            raise ValidationError({'gueltig_ab': meldung})
        # Sperre nach der ersten Miet-Sollstellung (Stufe 3, Design F).
        meldung = staffel_sperrfehler(self)
        if meldung:
            raise ValidationError({'gueltig_ab': meldung})

    def delete(self, *args, **kwargs):
        """Eine bereits gestellte Stufe (``gueltig_ab <= letzte gestellte Leistung``) ist nicht loeschbar."""
        meldung = staffel_loeschsperre(self)
        if meldung:
            raise ValidationError(meldung)
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.mietvertrag_id} — {self.kaltmiete} € ab {self.gueltig_ab}"
