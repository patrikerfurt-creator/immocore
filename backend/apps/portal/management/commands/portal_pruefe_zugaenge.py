"""
Nur lesende Vorabprüfung vor dem Deploy des Bevollmächtigten-Zugangs
(Architektur 10.4): zeigt, welche Portal-Zugänge ruhen und welche Login-Adressen
mehrfach vorkommen. Ändert nichts.

    python manage.py portal_pruefe_zugaenge
"""
from collections import defaultdict

from django.core.management.base import BaseCommand

from apps.portal.models import PortalZugang
from apps.portal.services import zugang_service


class Command(BaseCommand):
    help = ('Listet ruhende Portal-Zugänge (mit Grund) und doppelte Login-Adressen '
            'unter aktiven Zugängen. Rein lesend.')

    def handle(self, *args, **options):
        zugaenge = list(PortalZugang.objects.select_related(
            'person', 'person__zustellungsbevollmaechtigter').order_by('person__nachname'))

        self.stdout.write(self.style.MIGRATE_HEADING('Ruhende Zugänge'))
        ruhend = [(z, zugang_service.ruht_grund(z)) for z in zugaenge if z.aktiv]
        ruhend = [(z, g) for z, g in ruhend if g]
        for zugang, grund in ruhend:
            extra = ''
            if grund == zugang_service.RUHT_BEVOLLMAECHTIGTER:
                extra = f' (Bevollmächtigter: {zugang.person.zustellungsbevollmaechtigter.name})'
            self.stdout.write(
                f'  {zugang.person.personennummer or "-"} {zugang.person.name}: {grund}{extra}')
        if not ruhend:
            self.stdout.write('  keine')

        self.stdout.write(self.style.MIGRATE_HEADING(
            'Doppelte Login-Adressen unter aktiven, nicht ruhenden Zugängen'))
        je_adresse = defaultdict(list)
        for zugang in zugaenge:
            if zugang.aktiv and zugang_service.ruht_grund(zugang) is None:
                adresse = zugang_service.person_email(zugang.person).lower()
                if adresse:
                    je_adresse[adresse].append(zugang)
        doppelt = {a: z for a, z in je_adresse.items() if len(z) > 1}
        for adresse, liste in sorted(doppelt.items()):
            namen = ', '.join(z.person.name for z in liste)
            self.stdout.write(f'  {adresse}: {namen}')
        if not doppelt:
            self.stdout.write('  keine')

        self.stdout.write(
            f'\n{len(ruhend)} ruhende Zugänge, {len(doppelt)} doppelte Adressen '
            f'({len(zugaenge)} Zugänge gesamt).')
