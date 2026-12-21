"""Übertragung der E-Post-Briefe an die epostbox (SFTP).

Je Versandprotokoll-Zeile mit Kanal ``epost`` entsteht genau eine
``EpostboxUebertragung``. Ausgangspunkt ist bewusst das Protokoll und nicht die
Datei im ``epost``-Ordner: das Protokoll wird erst nach erfolgreichem Ablegen
geschrieben (und rollt bei einem Fehler mit zurück), ein Wiederholversand
erzeugt eine neue Protokollzeile und damit eine neue Übertragung.

Ein Upload löst bei der epostbox sofort einen echten, kostenpflichtigen
Druckauftrag aus. Deshalb gilt: im Zweifel NICHT erneut hochladen, sondern
melden (Status ``fehler`` / ``keine_rueckmeldung`` + Frontoffice-Aufgabe).
"""
from uuid import uuid4

from django.db import models


class EpostboxUebertragung(models.Model):
    STATUS_CHOICES = [
        ('offen',              'Offen (wartet auf Upload)'),
        ('hochgeladen',        'Hochgeladen (wartet auf Rückmeldung)'),
        ('bestaetigt',         'Von epostbox bestätigt'),
        ('abgelehnt',          'Von epostbox abgelehnt'),
        ('keine_rueckmeldung', 'Keine Rückmeldung'),
        ('fehler',             'Upload-Fehler'),
        ('uebersprungen',      'Übersprungen'),
    ]
    #: Status, in denen der Abgleich die Zeile nicht mehr anfasst.
    ENDSTATUS = ('bestaetigt', 'abgelehnt', 'keine_rueckmeldung', 'fehler', 'uebersprungen')

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    ev_versandprotokoll = models.OneToOneField(
        'versammlung.EVVersandprotokoll', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='epostbox_uebertragung',
    )
    schreiben_versandprotokoll = models.OneToOneField(
        'korrespondenz.SchreibenVersandprotokoll', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='epostbox_uebertragung',
    )
    lokaler_pfad = models.CharField(
        max_length=500, help_text='Container-Pfad der PDF unter MEDIA_ROOT/epost/…',
    )
    remote_dateiname = models.CharField(
        max_length=255, unique=True,
        help_text='Eindeutiger Dateiname auf dem SFTP-Server (Zuordnung der Rückmeldung).',
    )
    sha256 = models.CharField(max_length=64, blank=True)
    groesse = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='offen')
    versuche = models.PositiveSmallIntegerField(default=0)
    auftragsnummer = models.CharField(max_length=30, blank=True)
    seiten = models.PositiveSmallIntegerField(null=True, blank=True)
    rueckmeldung = models.CharField(
        max_length=500, blank=True, help_text='Rohzeile aus import.csv bzw. Hinweis aus problems/.',
    )
    fehlertext = models.TextField(blank=True)
    aufgabe_gemeldet = models.BooleanField(default=False)
    erfasst_am = models.DateTimeField(auto_now_add=True)
    hochgeladen_am = models.DateTimeField(null=True, blank=True)
    rueckmeldung_am = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'epostbox-Übertragung'
        verbose_name_plural = 'epostbox-Übertragungen'
        ordering = ['-erfasst_am']
        indexes = [models.Index(fields=['status'])]
        constraints = [
            models.CheckConstraint(
                # Höchstens ein Protokoll; beide leer ist erlaubt (SET_NULL beim Löschen).
                name='epostbox_hoechstens_ein_protokoll',
                check=~models.Q(
                    ev_versandprotokoll__isnull=False, schreiben_versandprotokoll__isnull=False,
                ),
            ),
        ]

    def __str__(self):
        return f'{self.remote_dateiname} [{self.status}]'
