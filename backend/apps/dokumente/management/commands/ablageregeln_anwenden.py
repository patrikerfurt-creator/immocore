"""
Sortiert Bestandsdokumente nach den Ablageregeln ein.

    python manage.py ablageregeln_anwenden                 # Trockenlauf: zeigt nur
    python manage.py ablageregeln_anwenden --ja            # setzt die Register
    python manage.py ablageregeln_anwenden --objekt <id>   # nur Hausakte eines Objekts
    python manage.py ablageregeln_anwenden --csv /tmp/x.csv  # Stichprobe zum Bewerten
    python manage.py ablageregeln_anwenden --zuruecksetzen --ja   # nimmt Regel-Register zurueck

Angefasst werden nur Dokumente OHNE Register, und nie solche, die jemand
von Hand auf "ohne Register" gesetzt hat. ``--zuruecksetzen`` nimmt nur
Register mit ``register_quelle='regel'`` zurueck — Handarbeit bleibt.
Mehrfaches Ausfuehren ist unschaedlich.
"""
import csv
from collections import Counter

from django.core.management.base import BaseCommand
from django.db.models import Count

from apps.dokumente.models import Dokument
from apps.dokumente.services import ablage_service


class Command(BaseCommand):
    help = 'Sortiert Dokumente ohne Register nach den Ablageregeln ein.'

    def add_arguments(self, parser):
        parser.add_argument('--ja', action='store_true',
                            help='Wirklich speichern (sonst nur Trockenlauf).')
        parser.add_argument('--objekt', help='Nur Dokumente der Hausakte dieses Objekts.')
        parser.add_argument('--csv', help='Treffer als CSV schreiben (Spalte "bewertung" leer).')
        parser.add_argument('--zuruecksetzen', action='store_true',
                            help='Von Regeln gesetzte Register zuruecknehmen.')

    def handle(self, *args, **opts):
        qs = Dokument.objects.all()
        if opts['objekt']:
            qs = Dokument.objects.fuer_objekt(opts['objekt'])
        modus = 'GESPEICHERT' if opts['ja'] else 'TROCKENLAUF — nichts geaendert'

        if opts['zuruecksetzen']:
            n = ablage_service.regeln_zuruecksetzen(qs, speichern=opts['ja'])
            self.stdout.write(f'{n} Dokument(e) mit Regel-Register  [{modus}]')
            return

        self._bestand('Vorher', qs)
        treffer = ablage_service.regeln_anwenden(qs, speichern=opts['ja'])
        je_register = Counter(str(regel.register) for _, regel in treffer)
        self.stdout.write(f'\n{len(treffer)} Dokument(e) wuerden/werden einsortiert  [{modus}]')
        for register, n in sorted(je_register.items()):
            self.stdout.write(f'  {n:6d}  {register}')

        if opts['csv']:
            with open(opts['csv'], 'w', newline='', encoding='utf-8') as f:
                w = csv.writer(f, delimiter=';')
                w.writerow(['dokument_id', 'anzeigename', 'kategorie', 'dokument_typ',
                            'akte', 'regel', 'register', 'bewertung'])
                for dokument, regel in treffer:
                    w.writerow([dokument.pk, dokument.anzeigename, dokument.kategorie,
                                dokument.dokument_typ,
                                ablage_service.aktenart_des_dokuments(dokument) or '',
                                f'{regel.merkmal}={regel.wert}', str(regel.register), ''])
            self.stdout.write(f'CSV: {opts["csv"]}')

        if opts['ja']:
            self._bestand('Nachher', qs)

    def _bestand(self, titel, qs):
        gesamt = qs.count()
        ohne = qs.filter(register__isnull=True)
        quellen = dict(qs.values_list('register_quelle').annotate(n=Count('id')))
        self.stdout.write(
            f'{titel}: {gesamt} Dokumente, davon ohne Register {ohne.count()} '
            f'(ohne Owner/Posteingang: '
            f'{ohne.filter(objekt__isnull=True, einheit__isnull=True, vorgang__isnull=True, person__isnull=True).count()}); '
            f'Quellen: {quellen}')
