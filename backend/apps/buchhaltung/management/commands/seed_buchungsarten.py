"""
Seed-Command: Legt die Buchungsarten (BA-Katalog, aktuell 46 Einträge) gemäß MODUL_BUCHHALTUNG.md an.
Idempotent — vorhandene BAs werden übersprungen.
"""
from django.core.management.base import BaseCommand, CommandError
from apps.buchhaltung.models import Buchungsart


# Mietkaution (Stufe 4f-8a): diese Nummern werden nie ueberschrieben (Konflikt = Abbruch, gleiches Kuerzel = unveraendert)
KAUTION_BA = {'048': 'KAUT-EIN', '049': 'KAUT-ZINS', '057': 'KAUT-RZ', '058': 'KAUT-VERR', '059': 'KAUT-EB'}
# Betriebskostenabrechnung Mieter (Stufe 6c-1): ebenso geschuetzt (Konflikt = Abbruch, gleiches Kuerzel = unveraendert)
BK_BA = {'017': 'BK-NZ', '018': 'BK-GS'}
# Guthaben-Auszahlung an Mieter (Stufe GA-1): ebenso geschuetzt
GUTHABEN_BA = {'019': 'GH-AUS'}
GESCHUETZTE_BA = {**KAUTION_BA, **BK_BA, **GUTHABEN_BA}

BA_KATALOG = [
    # nr, kuerzel, bezeichnung, einzelabr, gesamt, ruecklage, umlage, beleg, beschluss, system, soll_pat, haben_pat, buchungstyp
    ('001', 'SAVO-S', 'Saldenvortrag Sachkonten',                   'nein', False, False, 'gesperrt', False, False, False, '', '',      None),
    ('002', 'SAVO-P', 'Saldenvortrag Personenkonten',               'nein', False, False, 'gesperrt', False, False, False, '', '',      None),
    ('003', 'SAVO-K', 'Saldenvortrag Kreditoren',                   'nein', False, False, 'gesperrt', False, False, False, '', '',      None),
    ('004', 'SAVO-B', 'Saldenvortrag Bankkonten',                   'nein', False, False, 'gesperrt', False, False, False, '', '',      None),
    ('010', 'HGV',    'Sollstellung Hausgeldvorauszahlung',          'ja',   True,  False, 'gesperrt', False, False, True,  '', '',      None),
    ('011', 'RLZ',    'Sollstellung Rücklagenzuführung',             'nein', False, True,  'gesperrt', False, False, True,  '.911', '', None),
    ('012', 'SU',     'Sonderumlage',                                'ja',   True,  False, 'pflicht',  True,  True,  True,  '', '',      None),
    ('013', 'NZJA',   'Nachzahlung aus Jahresabrechnung',            'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('014', 'GJA',    'Guthaben aus Jahresabrechnung',               'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('015', 'MIETE',  'Miete (ZH/SEV)',                              'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('016', 'NKVZ',   'Nebenkostenvorauszahlung (ZH/SEV)',           'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    # Betriebskostenabrechnung Mieter (Stufe 6c-1): Systembuchungsarten, nur durch den Service erzeugbar
    ('017', 'BK-NZ',  'Nachzahlung BK-Abrechnung Mieter (ZH/SEV)',   'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('018', 'BK-GS',  'Erstattung BK-Abrechnung Mieter (ZH/SEV)',    'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    # Guthaben-Auszahlung an Mieter (Stufe GA-1): Systembuchungsart, nur durch den Service erzeugbar (Soll Personenkonto / Haben Bank)
    ('019', 'GH-AUS', 'Auszahlung Mieterguthaben (ZH/SEV)',          'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('020', 'EING-P', 'Eingang Personenkonto (Zahlung)',             'nein', False, False, 'gesperrt', False, False, False, '', '',      'personenkonto'),
    ('021', 'AUSG-P', 'Ausgang Personenkonto (Erstattung)',          'nein', False, False, 'gesperrt', False, False, False, '', '',      'personenkonto'),
    ('022', 'UMB-P',  'Umbuchung Personenkonto',                     'nein', False, False, 'gesperrt', False, False, False, '', '',      'personenkonto'),
    ('023', 'MAHNG',  'Mahngebühr',                                  'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('024', 'VERZZ',  'Verzugszinsen (§ 288 BGB)',                   'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('040', 'SACH-A', 'Sachkontenbuchung Aufwand (Bewirtschaftung)', 'ja',   True,  False, 'pflicht',  True,  False, False, '', '',      'sachkonto'),
    ('041', 'SACH-AR','Sachkontenbuchung Aufwand (Rücklage)',        'nein', False, True,  'gesperrt', True,  True,  False, '', '.911',  'sachkonto'),
    ('042', 'SACH-E', 'Sachkontenbuchung Ertrag (Bewirtschaftung)', 'ja',   True,  False, 'optional', True,  False, False, '', '',      'sachkonto'),
    ('043', 'SACH-ER','Sachkontenbuchung Ertrag (Rücklage, Zinsen)','nein', False, True,  'gesperrt', True,  False, False, '', '.911',  'sachkonto'),
    ('044', 'SACH-U', 'Sachkonten-Umbuchung (nicht abr.-relevant)', 'nein', False, False, 'gesperrt', False, False, False, '', '',      'sachkonto'),
    # USt-Voranmeldung ZH/SEV (Stufe 5a-2): Systembuchungsarten, nur durch den Service erzeugbar
    ('045', 'UST-VA','USt-Verrechnung Voranmeldung',                'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('046', 'UST-FA','Zahlung/Erstattung Finanzamt (USt)',          'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    # Jahresausgleich Vorsteuer-Aufteilung (Stufe 5c-4): Systembuchungsart, nur durch den Service erzeugbar
    ('047', 'VST-BER','Vorsteuerberichtigung § 15 Abs. 4 UStG',     'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    # Mietkaution ZH/SEV (Stufe 4f-8a): Systembuchungsarten, nur durch den Service erzeugbar
    ('048', 'KAUT-EIN','Mietkaution Eingang',                       'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('049', 'KAUT-ZINS','Mietkaution Zinsen',                       'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('050', 'EING-K', 'Eingang Kreditor (Rechnungseingang)',         'ja',   True,  False, 'optional', True,  False, False, '', '',      'kreditor'),
    ('051', 'AUSG-K', 'Ausgang Kreditor (Zahlung)',                  'nein', False, False, 'gesperrt', False, False, False, '', '',      'kreditor'),
    ('052', 'GS-K',   'Kreditoren-Gutschrift',                       'nein', False, False, 'gesperrt', True,  False, False, '', '',      'kreditor'),
    ('053', 'SKT-K',  'Skonto / Rabatt Kreditor',                    'nein', False, False, 'gesperrt', False, False, False, '', '',      'kreditor'),
    # Kreditorische Zahlung in der Dialogbuchhaltung — beide Richtungen
    ('054', 'ZE-K',   'Zahlungseingang',                             'nein', False, False, 'gesperrt', False, False, False, '', '',      'kreditor'),
    ('055', 'ZA-K',   'Zahlungsausgang',                             'nein', False, False, 'gesperrt', False, False, False, '', '',      'kreditor'),
    ('056', 'AUSB-K', 'Ausbuchung offener Posten',                    'nein', False, False, 'gesperrt', False, False, False, '', '',      'kreditor'),
    ('057', 'KAUT-RZ','Mietkaution Rückzahlung',                    'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('058', 'KAUT-VERR','Mietkaution Verrechnung/Einbehalt',        'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('059', 'KAUT-EB','Mietkaution Eröffnungsbestand',              'nein', False, False, 'gesperrt', False, False, True,  '', '',      None),
    ('080', 'ARAP-B', 'ARAP-Bildung',                                'nein', False, False, 'gesperrt', True,  False, False, '', '',      'sachkonto'),
    ('081', 'ARAP-A', 'ARAP-Auflösung',                              'ja',   True,  False, 'optional', False, False, False, '', '',      'sachkonto'),
    ('082', 'PRAP-B', 'PRAP-Bildung',                                'nein', False, False, 'gesperrt', True,  False, False, '', '',      'sachkonto'),
    ('083', 'PRAP-A', 'PRAP-Auflösung',                              'ja',   True,  False, 'optional', False, False, False, '', '',      'sachkonto'),
    ('090', 'JA-ABS', 'Jahresabschluss-Buchung',                     'nein', False, False, 'gesperrt', True,  False, True,  '', '',      None),
    ('091', 'RL-ENT', 'Rücklagenentwicklung (Jahresbuchung)',        'nein', False, True,  'gesperrt', True,  False, True,  '', '.911',  None),
    ('098', 'STO',    'Storno (spiegelt Original-BA)',                'nein', False, False, 'gesperrt', True,  False, False, '', '',      None),
    ('099', 'KOR',    'Korrekturbuchung (spiegelt Original-BA)',      'nein', False, False, 'gesperrt', True,  False, False, '', '',      None),
]

# Standard-Erlöskonto je BA (Miet-Sollstellung ZH/SEV). Wird nur gesetzt, wenn
# das Feld an der BA noch leer ist — ein bereits konfigurierter Wert bleibt.
ERLOESKONTO_DEFAULTS = {
    '015': '41500',   # MIETE
    '016': '41600',   # NKVZ
    '017': '41610',   # BK-NZ (Erloese aus Betriebskostenabrechnung; die Verbuchung loest streng ueber ERLOESKONTO_BK auf, der Default ist nur Anzeige)
    '018': '41610',   # BK-GS
}

VIER_AUGEN_SCHWELLEN = {
    '012': 5000,
    '040': 10000,
    '041': 5000,
}

# Buchungsrichtung — steuert in der Dialogbuchhaltung, auf welcher Seite das
# Gegenkonto (Personen- bzw. Kreditorkonto) steht.
#   'abgang'  = Gegenkonto im Soll,  Bank im Haben
#   'eingang' = Bank im Soll,        Gegenkonto im Haben
RICHTUNGEN = {
    '020': 'eingang',   # Eingang Personenkonto (Zahlung)
    '021': 'abgang',    # Ausgang Personenkonto (Erstattung)
    '054': 'eingang',   # Zahlungseingang Kreditor (Rückzahlung/Erstattung)
    '055': 'abgang',    # Zahlungsausgang Kreditor (Zahlung an den Kreditor)
}


class Command(BaseCommand):
    help = 'Legt die Standard-Buchungsarten (BA-Katalog) an (idempotent)'

    def handle(self, *args, **options):
        created = 0
        skipped = 0

        # Mietkaution (4f-8a), BK-Abrechnung (6c-1), Guthaben-Auszahlung (GA-1): nichts Fremdes ueberschreiben — vorab pruefen, bei Konflikt Abbruch ohne Schreiben
        for nr, kuerzel in GESCHUETZTE_BA.items():
            vorhanden = Buchungsart.objects.filter(nr=nr).first()
            if vorhanden is not None and vorhanden.kuerzel != kuerzel:
                raise CommandError(
                    f'Buchungsart-Nummer {nr} ist bereits mit dem Kürzel „{vorhanden.kuerzel}“ belegt (erwartet „{kuerzel}“ oder frei) '
                    '— Abbruch, es wurde nichts geschrieben.'
                )

        for row in BA_KATALOG:
            (nr, kuerzel, bezeichnung, einzelabr, gesamt, ruecklage,
             umlage, beleg, beschluss, system, soll_pat, haben_pat, buchungstyp) = row

            # Kautions-/BK-/Guthaben-BA mit exakt unserem Kuerzel bleiben unveraendert (idempotent, kein Ueberschreiben)
            if nr in GESCHUETZTE_BA and Buchungsart.objects.filter(nr=nr, kuerzel=kuerzel).exists():
                skipped += 1
                continue

            obj, was_created = Buchungsart.objects.update_or_create(
                nr=nr,
                defaults=dict(
                    kuerzel=kuerzel,
                    bezeichnung=bezeichnung,
                    einzelabrechnung=einzelabr,
                    gesamtabrechnung=gesamt,
                    ruecklagen_relevant=ruecklage,
                    umlage=umlage,
                    beleg_pflicht=beleg,
                    beschluss_pflicht=beschluss,
                    system_buchungsart=system,
                    default_konto_soll_pattern=soll_pat,
                    default_konto_haben_pattern=haben_pat,
                    buchungstyp=buchungstyp,
                    richtung=RICHTUNGEN.get(nr),
                    vier_augen_schwelle=VIER_AUGEN_SCHWELLEN.get(nr),
                    aktiv=True,
                ),
            )

            default_nr = ERLOESKONTO_DEFAULTS.get(nr)
            if default_nr and not obj.erloeskonto_default_nr:
                obj.erloeskonto_default_nr = default_nr
                obj.save(update_fields=['erloeskonto_default_nr'])

            if was_created:
                created += 1
                self.stdout.write(f'  + {nr} {kuerzel}')
            else:
                skipped += 1

        self.stdout.write(
            self.style.SUCCESS(
                f'\nFertig: {created} angelegt, {skipped} bereits vorhanden.'
            )
        )
