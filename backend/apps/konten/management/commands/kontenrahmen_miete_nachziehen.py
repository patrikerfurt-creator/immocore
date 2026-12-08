"""
Management-Command: kontenrahmen_miete_nachziehen

Zieht für bestehende ZH/SEV-Objekte die fehlenden Konten des Musterkontenrahmens
Miete (backend/fixtures/musterkontenrahmen_miete.csv) in das neueste offene
Wirtschaftsjahr nach. Rein additiv: vorhandene Konten werden weder geändert noch
gelöscht. Bestandsobjekte werden NICHT per Migration angefasst, sondern gezielt
mit diesem Befehl. Idempotent.

Aufruf:
  python manage.py kontenrahmen_miete_nachziehen --dry-run
  python manage.py kontenrahmen_miete_nachziehen
  python manage.py kontenrahmen_miete_nachziehen --objektnummer 12345 --dry-run
"""

from django.core.management.base import BaseCommand, CommandError

from apps.konten.services import MIETOBJEKT_TYPEN, kontenrahmen_miete_nachziehen
from apps.objekte.models import Objekt


class Command(BaseCommand):
    help = 'Zieht fehlende Konten des Miete-Kontenrahmens für bestehende ZH/SEV-Objekte nach.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run', action='store_true',
            help='Nur auflisten, was angelegt würde; nichts schreiben.',
        )
        parser.add_argument(
            '--objektnummer',
            help='Nur dieses Objekt (Objektnummer) bearbeiten.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        objekte = Objekt.objects.filter(objekt_typ__in=MIETOBJEKT_TYPEN).order_by('objektnummer')
        if options['objektnummer']:
            objekte = objekte.filter(objektnummer=options['objektnummer'])
            if not objekte.exists():
                raise CommandError(
                    f"Kein ZH/SEV-Objekt mit Objektnummer {options['objektnummer']!r} gefunden."
                )

        objekte = list(objekte)
        anzahl_konten = 0
        uebersprungen = 0
        for objekt in objekte:
            ergebnis = kontenrahmen_miete_nachziehen(objekt, dry_run=dry_run)
            bezeichnung = f'Objekt {objekt.objektnummer} ({objekt.objekt_typ})'
            if ergebnis['uebersprungen']:
                uebersprungen += 1
                self.stdout.write(f'übersprungen: {bezeichnung}: {ergebnis["uebersprungen"]}')
                continue
            fehlend = ergebnis['fehlend']
            anzahl_konten += len(fehlend)
            nummern = ', '.join(fehlend) if fehlend else '-'
            if dry_run:
                self.stdout.write(
                    f'[dry-run] {bezeichnung}, WJ {ergebnis["wirtschaftsjahr"]}: '
                    f'würde {len(fehlend)} Konto/Konten anlegen ({nummern})'
                )
            else:
                self.stdout.write(
                    f'{bezeichnung}, WJ {ergebnis["wirtschaftsjahr"]}: '
                    f'{ergebnis["angelegt"]} Konto/Konten angelegt ({nummern})'
                )

        verb = 'würden angelegt' if dry_run else 'angelegt'
        self.stdout.write(self.style.SUCCESS(
            f'Zusammenfassung: {anzahl_konten} Konto/Konten {verb}, '
            f'{uebersprungen} Objekt(e) übersprungen, {len(objekte)} Objekt(e) geprüft.'
        ))
