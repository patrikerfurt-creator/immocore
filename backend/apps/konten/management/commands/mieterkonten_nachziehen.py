"""
Management-Command: mieterkonten_nachziehen

Legt für bestehende Mietverträge in ZH/SEV-Objekten, die noch kein
Personenkonto haben, per Service ein Mieterkonto an. Bestands-Mietverträge
werden NICHT per Migration mit Konten versehen, sondern gezielt mit diesem Befehl.

Aufruf:
  python manage.py mieterkonten_nachziehen --dry-run
  python manage.py mieterkonten_nachziehen
"""

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand

from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
from apps.personen.models import Mietvertrag


class Command(BaseCommand):
    help = 'Legt fehlende Mieterkonten für bestehende Mietverträge (ZH/SEV) an.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run', action='store_true',
            help='Nur auflisten, was angelegt würde; nichts schreiben.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        kandidaten = (
            Mietvertrag.objects
            .filter(personenkonto__isnull=True, einheit__objekt__objekt_typ__in=('ZH', 'SEV'))
            .select_related('einheit__objekt', 'mieter')
            .order_by('einheit__objekt__objektnummer', 'vertragsnummer')
        )
        kandidaten = list(kandidaten)

        angelegt = 0
        fehler = 0
        for mv in kandidaten:
            bezeichnung = f'{mv.vertragsnummer} (Objekt {mv.einheit.objekt.objektnummer}, {mv.mieter.name})'
            if dry_run:
                self.stdout.write(f'[dry-run] würde Mieterkonto anlegen: {bezeichnung}')
                angelegt += 1
                continue
            try:
                pk, created = personenkonto_fuer_mietvertrag_anlegen(mv)
            except ValidationError as exc:
                fehler += 1
                self.stderr.write(f'FEHLER {bezeichnung}: {"; ".join(exc.messages)}')
                continue
            if created:
                angelegt += 1
                self.stdout.write(f'angelegt: Konto {pk.kontonummer} für {bezeichnung}')

        verb = 'würden angelegt' if dry_run else 'angelegt'
        self.stdout.write(self.style.SUCCESS(
            f'Zusammenfassung: {angelegt} Mieterkonto/-konten {verb}, {fehler} Fehler, '
            f'{len(kandidaten)} Kandidaten.'
        ))
