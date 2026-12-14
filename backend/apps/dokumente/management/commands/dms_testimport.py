"""
Massentest der Ablage: schickt einen Ordner voller Dateien durch dieselbe
Analyse wie die Upload-Maske (Kontext + Register) und misst das Ergebnis.

    python manage.py dms_testimport --ordner /app/media/testimport
    python manage.py dms_testimport --ordner … --anzahl 100 --csv /tmp/ergebnis.csv
    python manage.py dms_testimport --ordner … --ohne-ki          # nur Regeln/Dateiname
    python manage.py dms_testimport --ordner … --ja               # wirklich anlegen
    python manage.py dms_testimport --entfernen --ja              # Testimport wieder weg

Ohne ``--ja`` wird NICHTS angelegt — der Lauf liefert nur die Vorschlaege
(Konsole + optional CSV mit leerer Spalte "bewertung" zum Ausfuellen, Muster
``mail_scan --auswertung``).

Mit ``--ja`` entsteht je Datei ein Dokument, sofern ein Owner erkannt wurde
(Dateien ohne Owner waeren nach der Owner-Regel gar nicht ablegbar und werden
nur gezaehlt). Alle angelegten Dokumente tragen die Kategorie
``DMS-Testimport`` — darueber entfernt ``--entfernen`` sie wieder, ohne echte
Ablage zu beruehren.

KOSTEN: Die KI-Stufen (Kontext und Register) rufen je Datei Claude auf, wenn
ein ANTHROPIC_API_KEY gesetzt ist. ``--anzahl`` begrenzen oder ``--ohne-ki``
nehmen.
"""
import csv
import pathlib
from collections import Counter

from django.contrib.auth import get_user_model
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.test.utils import override_settings

from apps.dokumente.models import Aktenregister, Dokument
from apps.dokumente.services import upload_analyse_service

KATEGORIE = 'DMS-Testimport'
_ENDUNGEN = {'.pdf', '.png', '.jpg', '.jpeg', '.tif', '.tiff', '.txt', '.csv',
             '.md', '.eml', '.docx', '.xlsx'}
# Woher der Registervorschlag kam -> register_quelle am angelegten Dokument
_QUELLE = {'kreditor': 'regel', 'ablageregel': 'regel', 'dokumenttyp': 'regel', 'ki': 'ki'}


class Command(BaseCommand):
    help = 'Massentest der DMS-Ablage ueber einen Ordner (Trockenlauf ohne --ja).'

    def add_arguments(self, parser):
        parser.add_argument('--ordner', help='Ordner mit Testdateien (rekursiv).')
        parser.add_argument('--anzahl', type=int, default=0,
                            help='Hoechstens so viele Dateien (0 = alle).')
        parser.add_argument('--typ', default='sonstiges',
                            help='Dokumenttyp fuer alle Dateien (Standard: sonstiges).')
        parser.add_argument('--ohne-ki', action='store_true',
                            help='KI-Stufen abschalten (kein API-Aufruf, keine Kosten).')
        parser.add_argument('--csv', help='Ergebnis je Datei als CSV schreiben.')
        parser.add_argument('--benutzer', help='Benutzername fuer hochgeladen_von '
                                               '(Standard: erster Superuser).')
        parser.add_argument('--ja', action='store_true', help='Dokumente wirklich anlegen.')
        parser.add_argument('--entfernen', action='store_true',
                            help=f'Alle Dokumente der Kategorie "{KATEGORIE}" loeschen.')

    def handle(self, *args, **opts):
        if opts['entfernen']:
            return self._entfernen(opts['ja'])
        if not opts['ordner']:
            raise CommandError('--ordner fehlt.')
        ordner = pathlib.Path(opts['ordner'])
        if not ordner.is_dir():
            raise CommandError(f'Ordner nicht gefunden: {ordner}')

        dateien = sorted(p for p in ordner.rglob('*')
                         if p.is_file() and p.suffix.lower() in _ENDUNGEN)
        if opts['anzahl']:
            dateien = dateien[:opts['anzahl']]
        benutzer = self._benutzer(opts['benutzer']) if opts['ja'] else None

        modus = 'ANLEGEN' if opts['ja'] else 'TROCKENLAUF — nichts angelegt'
        self.stdout.write(f'{len(dateien)} Datei(en) aus {ordner}  [{modus}]'
                          f'{"  [ohne KI]" if opts["ohne_ki"] else ""}')

        zeilen, zaehler = [], Counter()
        ki_aus = override_settings(ANTHROPIC_API_KEY='') if opts['ohne_ki'] else None
        if ki_aus:
            ki_aus.enable()
        try:
            for pfad in dateien:
                zeile = self._analysiere(pfad, opts['typ'])
                zeilen.append(zeile)
                zaehler['owner:' + (zeile['owner'] or 'keiner')] += 1
                zaehler['register:' + (zeile['register_quelle'] if zeile['register'] else 'keins')] += 1
                if opts['ja']:
                    zeile['angelegt'] = self._anlegen(pfad, zeile, opts['typ'], benutzer)
                    zaehler['angelegt' if zeile['angelegt'] else 'nicht_ablegbar'] += 1
        finally:
            if ki_aus:
                ki_aus.disable()

        self._bericht(len(dateien), zaehler)
        if opts['csv']:
            self._csv(opts['csv'], zeilen)

    # ------------------------------------------------------------------

    def _analysiere(self, pfad, typ) -> dict:
        try:
            with open(pfad, 'rb') as fh:
                e = upload_analyse_service.analysiere(File(fh, name=pfad.name), pfad.name, '', typ)
        except Exception as exc:  # eine kaputte Datei darf den Lauf nicht stoppen
            return {'datei': str(pfad), 'owner': '', 'owner_label': '', 'owner_id': '',
                    'kontext_quelle': 'fehler', 'kontext_konfidenz': '',
                    'register': '', 'register_id': '', 'register_quelle': 'fehler',
                    'register_konfidenz': '', 'begruendung': str(exc)[:200], 'angelegt': ''}
        k, r = e['kontext'], e['register']
        ref = k.get(k['owner']) if k['owner'] else None
        return {
            'datei': str(pfad),
            'owner': k['owner'] or '',
            'owner_label': ref['label'] if ref else '',
            'owner_id': ref['id'] if ref else '',
            'kontext_quelle': k['quelle'],
            'kontext_konfidenz': k['konfidenz'] if k['konfidenz'] is not None else '',
            'register': f"{r['code']} {r['bezeichnung']}".strip(),
            'register_id': r['register_id'] or '',
            'register_quelle': r['quelle'],
            'register_konfidenz': r['konfidenz'] if r['konfidenz'] is not None else '',
            'begruendung': (r['begruendung'] or k['begruendung'] or r['fehler'] or k['fehler'] or '')[:200],
            'angelegt': '',
        }

    @transaction.atomic
    def _anlegen(self, pfad, zeile, typ, benutzer) -> bool:
        if not zeile['owner'] or not zeile['owner_id']:
            return False
        register = (Aktenregister.objects.filter(pk=zeile['register_id']).first()
                    if zeile['register_id'] else None)
        with open(pfad, 'rb') as fh:
            dokument = Dokument(
                datei=File(fh, name=pfad.name), dateiname=pfad.name,
                kategorie=KATEGORIE, dokument_typ=typ,
                beschreibung=f'Testimport aus {pfad.parent}',
                register=register,
                register_quelle=_QUELLE.get(zeile['register_quelle'], '') if register else '',
                hochgeladen_von=benutzer,
                **{f"{zeile['owner']}_id": zeile['owner_id']},
            )
            dokument.full_clean()
            dokument.save()
        return True

    def _benutzer(self, name):
        User = get_user_model()
        if name:
            return User.objects.get(username=name)
        benutzer = User.objects.filter(is_superuser=True).order_by('date_joined').first()
        if benutzer is None:
            raise CommandError('Kein Superuser vorhanden — --benutzer angeben.')
        return benutzer

    def _bericht(self, gesamt, z):
        def anteil(n):
            return f'{n:5d}  ({100 * n / gesamt:4.0f} %)' if gesamt else f'{n:5d}'
        self.stdout.write('\nOwner erkannt:')
        for k in ('einheit', 'objekt', 'person', 'keiner'):
            self.stdout.write(f'  {k:<10} {anteil(z["owner:" + k])}')
        self.stdout.write('Register:')
        for k in ('kreditor', 'ablageregel', 'dokumenttyp', 'ki', 'keins', 'fehler'):
            if z['register:' + k]:
                self.stdout.write(f'  {k:<12} {anteil(z["register:" + k])}')
        if z['angelegt'] or z['nicht_ablegbar']:
            self.stdout.write(f'Angelegt: {z["angelegt"]}, ohne Owner nicht ablegbar: '
                              f'{z["nicht_ablegbar"]}')

    def _csv(self, ziel, zeilen):
        felder = ['datei', 'owner', 'owner_label', 'kontext_quelle', 'kontext_konfidenz',
                  'register', 'register_quelle', 'register_konfidenz', 'begruendung',
                  'angelegt', 'bewertung']
        with open(ziel, 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=felder, delimiter=';', extrasaction='ignore')
            w.writeheader()
            for z in zeilen:
                w.writerow({**z, 'bewertung': ''})
        self.stdout.write(f'CSV: {ziel}')

    def _entfernen(self, ja):
        qs = Dokument.objects.filter(kategorie=KATEGORIE)
        anzahl = qs.count()
        if ja:
            for dokument in qs.iterator():
                dokument.datei.delete(save=False)
                dokument.delete()
        self.stdout.write(f'{anzahl} Testimport-Dokument(e) '
                          f'{"geloescht" if ja else "wuerden geloescht (Trockenlauf)"}.')
