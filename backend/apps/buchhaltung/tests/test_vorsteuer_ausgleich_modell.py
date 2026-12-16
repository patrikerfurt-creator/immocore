"""
Stufe 5c-4a: Modelle des Vorsteuer-Jahresausgleichs — Datenbank-Constraints (direkt per ORM, ``IntegrityError``), Unveraenderlichkeit,
Migrationen 0081/0082, Buchungsart 047, Read-only-Feld im Buchungs-Serializer.
"""
import importlib
from datetime import date
from io import StringIO
from unittest import mock

from django.apps import apps as django_apps
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.buchhaltung.models import Buchung, Buchungsart, VorsteuerAusgleich, VorsteuerAusgleichPosition
from apps.buchhaltung.serializers import BuchungSerializer
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.vorsteuer_ausgleich_hilfen import AusgleichBasis

MIG_0082 = importlib.import_module('apps.buchhaltung.migrations.0082_seed_buchungsart_vorsteuerberichtigung')


class ModellBasis(AusgleichBasis):

    def setUp(self):
        super().setUp()
        self.r = self.anteilig()
        self.ausgleich = self.lege_ausgleich(2027, '45.00')

    def buchung(self, **kw):
        felder = dict(
            objekt=self.objekt, soll_konto=self.k1576, haben_konto=self.k50100, betrag=D('9.50'), buchungsdatum=date(2027, 12, 31),
            wirtschaftsjahr=self.wj, status='festgeschrieben', erstellt_von=self.user,
        )
        felder.update(kw)
        return Buchung.objects.create(**felder)

    def position(self, ausgleich=None, **kw):
        felder = dict(
            ausgleich=ausgleich or self.ausgleich, rechnung=self.r, position_index=0, bewegung='freigabe', quote_jahr=2027,
            aufwandskonto=self.k50100, ust_satz=D('19.00'), basis_ust=D('190.00'), quote_snapshot=D('40.00'),
            quote_endgueltig=D('45.00'), vst_gebucht=D('76.00'), vst_soll=D('85.50'), differenz=D('9.50'),
        )
        felder.update(kw)
        return VorsteuerAusgleichPosition.objects.create(**felder)

    def verletzt(self, name, funktion, *args, **kwargs):
        """``funktion`` muss in einer eigenen Savepoint-Transaktion an der benannten DB-Bedingung scheitern."""
        with self.assertRaisesMessage(IntegrityError, name), transaction.atomic():
            funktion(*args, **kwargs)


class BuchungConstraintTest(ModellBasis):

    def test_vorsteuer_ohne_rechnung_und_ohne_ausgleich_scheitert(self):
        self.verletzt('ck_buchung_vorsteuer_herkunft', self.buchung, steuer_kz='vorsteuer', ust_satz=D('19.00'))

    def test_vorsteuer_mit_rechnung_oder_mit_ausgleich_ist_zulaessig(self):
        # Geprueft wird nur der DB-Constraint; das Netz in Buchung.save (5c-4b: keine Rechnungs-Vorsteuer im Ausgleichsjahr) ist hier
        # abgeschaltet, weil setUp einen verbuchten Ausgleich 2027 anlegt (das Netz selbst: test_vorsteuer_ausgleich_sperren).
        with mock.patch('apps.buchhaltung.services.ust_voranmeldung_sperre_service.pruefe_vorsteuerbuchung_nicht_im_ausgleichsjahr'):
            self.buchung(steuer_kz='vorsteuer', ust_satz=D('19.00'), eingangsrechnung=self.r)
        b = self.buchung(steuer_kz='vorsteuer', ust_satz=D('19.00'), vorsteuer_ausgleich=self.ausgleich)
        self.assertEqual(list(self.ausgleich.buchungen.all()), [b])

    def test_beide_herkunftsfelder_scheitern(self):
        self.verletzt('ck_buchung_vorsteuer_herkunft_exklusiv', self.buchung,
                      steuer_kz='vorsteuer', ust_satz=D('19.00'), eingangsrechnung=self.r, vorsteuer_ausgleich=self.ausgleich)

    def test_ausgleichsbein_ohne_ust_satz_scheitert(self):
        self.verletzt('ck_buchung_ausgleich_ist_vorsteuer', self.buchung, steuer_kz='vorsteuer', vorsteuer_ausgleich=self.ausgleich)

    def test_ausgleichsbein_ohne_steuerschluessel_scheitert(self):
        self.verletzt('ck_buchung_ausgleich_ist_vorsteuer', self.buchung, ust_satz=D('19.00'), vorsteuer_ausgleich=self.ausgleich)
        self.verletzt('ck_buchung_ausgleich_ist_vorsteuer', self.buchung, steuer_kz='ust_pflichtig', ust_satz=D('19.00'),
                      vorsteuer_ausgleich=self.ausgleich)

    def test_buchungen_ohne_steuerschluessel_bleiben_unberuehrt(self):
        self.buchung()                                                      # normale Buchung
        self.buchung(eingangsrechnung=self.r)                               # Aufwand-/Kreditorbein einer Rechnung (steuer_kz '')
        self.buchung(steuer_kz='ust_pflichtig', ust_satz=D('19.00'))        # andere Schluessel brauchen keine Herkunft

    def test_alter_constraint_ist_ersetzt(self):
        with connection.cursor() as c:
            namen = set(connection.introspection.get_constraints(c, 'buchhaltung_buchung'))
        self.assertTrue({'ck_buchung_vorsteuer_herkunft', 'ck_buchung_vorsteuer_herkunft_exklusiv',
                         'ck_buchung_ausgleich_ist_vorsteuer'} <= namen)
        self.assertNotIn('ck_buchung_vorsteuer_mit_rechnung', namen)

    def test_fk_ist_protect(self):
        self.buchung(steuer_kz='vorsteuer', ust_satz=D('19.00'), vorsteuer_ausgleich=self.ausgleich)
        self.assertEqual(Buchung._meta.get_field('vorsteuer_ausgleich').remote_field.on_delete.__name__, 'PROTECT')
        self.assertEqual(Buchung._meta.get_field('vorsteuer_ausgleich').remote_field.related_name, 'buchungen')


class AusgleichConstraintTest(ModellBasis):

    def neu(self, **kw):
        schluessel = self.ausgleich.schluessel_endgueltig
        felder = dict(
            objekt=self.objekt, jahr=2026, schluessel_endgueltig=schluessel, quote_endgueltig=D('45.00'), status='verbucht',
            vorschau_hash='0' * 64, summe_vst_gebucht=D('0.00'), summe_vst_soll=D('0.00'), summe_differenz=D('0.00'),
            erstellt_von=self.user,
        )
        felder.update(kw)
        return VorsteuerAusgleich.objects.create(**felder)

    def test_je_objekt_und_jahr_hoechstens_ein_aktiver_ausgleich(self):
        self.verletzt('uq_vst_ausgleich_aktiv', self.neu, jahr=2027)
        self.neu(jahr=2026)                                                  # anderes Jahr ist frei
        self.neu(jahr=2027, status='storniert', storniert_am=timezone.now(), storno_grund='Test')   # storniert zaehlt nicht
        self.neu(jahr=2027, status='storniert', storniert_am=timezone.now(), storno_grund='Test 2')

    def test_summenconstraint(self):
        self.verletzt('ck_vst_ausgleich_summe_differenz', self.neu, summe_vst_gebucht=D('76.00'), summe_vst_soll=D('85.50'),
                      summe_differenz=D('9.00'))
        self.neu(summe_vst_gebucht=D('76.00'), summe_vst_soll=D('85.50'), summe_differenz=D('9.50'))
        self.neu(jahr=2025, summe_vst_gebucht=D('85.50'), summe_vst_soll=D('76.00'), summe_differenz=D('-9.50'))

    def test_jahr_und_quote_bereiche(self):
        for jahr in (1999, 2101):
            with self.subTest(jahr=jahr):
                self.verletzt('ck_vst_ausgleich_jahr', self.neu, jahr=jahr)
        for quote in (D('-0.01'), D('100.01')):
            with self.subTest(quote=quote):
                self.verletzt('ck_vst_ausgleich_quote', self.neu, quote_endgueltig=quote)
        self.neu(jahr=2000, quote_endgueltig=D('0.00'))
        self.neu(jahr=2100, quote_endgueltig=D('100.00'))

    def test_storno_konsistenz(self):
        jetzt = timezone.now()
        self.verletzt('ck_vst_ausgleich_storno', self.neu, status='verbucht', storniert_am=jetzt)           # verbucht + storniert_am
        self.verletzt('ck_vst_ausgleich_storno', self.neu, status='storniert')                              # storniert ohne alles
        self.verletzt('ck_vst_ausgleich_storno', self.neu, status='storniert', storniert_am=jetzt)          # ohne Grund
        self.verletzt('ck_vst_ausgleich_storno', self.neu, status='storniert', storno_grund='Grund')        # ohne Zeitpunkt
        self.verletzt('ck_vst_ausgleich_storno', self.neu, status='unbekannt')
        self.neu(status='storniert', storniert_am=jetzt, storno_grund='Grund')

    def test_buchungen_blockieren_das_loeschen_per_db(self):
        """Buchungen verweisen per PROTECT auf den Ausgleich (der Ausgleich selbst ist ausserdem nicht loeschbar)."""
        self.buchung(steuer_kz='vorsteuer', ust_satz=D('19.00'), vorsteuer_ausgleich=self.ausgleich)
        from django.db.models import ProtectedError
        with self.assertRaises(ProtectedError):
            super(VorsteuerAusgleich, self.ausgleich).delete()


class PositionConstraintTest(ModellBasis):

    def test_eindeutig_je_ausgleich_rechnung_position_bewegung(self):
        self.position()
        self.verletzt('uq_vst_ausgl_pos_bewegung', self.position)
        self.position(position_index=1)
        self.position(bewegung='skonto', vst_gebucht=D('-1.52'), vst_soll=D('-1.71'), differenz=D('-0.19'), basis_ust=D('3.80'))
        self.assertEqual(self.ausgleich.positionen.count(), 3)

    def test_differenz_ist_soll_minus_gebucht(self):
        self.verletzt('ck_vst_ausgl_pos_differenz', self.position, differenz=D('9.00'))
        self.position(vst_gebucht=D('0.00'), vst_soll=D('0.00'), differenz=D('0.00'))      # Differenz 0 wird gespeichert

    def test_bewegung_quoten_und_basis(self):
        self.verletzt('ck_vst_ausgl_pos_bewegung', self.position, bewegung='zahlung')
        self.verletzt('ck_vst_ausgl_pos_quote', self.position, quote_snapshot=D('100.01'))
        self.verletzt('ck_vst_ausgl_pos_quote', self.position, quote_endgueltig=D('-1.00'))
        self.verletzt('ck_vst_ausgl_pos_basis', self.position, basis_ust=D('-0.01'))

    def test_ust_satz_ist_pflicht(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.position(ust_satz=None)


class UnveraenderlichkeitTest(ModellBasis):

    def test_ausgleich_inhalt_nicht_aenderbar(self):
        a = VorsteuerAusgleich.objects.get(pk=self.ausgleich.pk)
        for feld, wert in (('quote_endgueltig', D('50.00')), ('jahr', 2026), ('summe_differenz', D('1.00')),
                           ('vorschau_hash', 'x' * 64), ('ergebnis', {'a': 1}), ('anzahl_rechnungen', 5), ('belegnr', 'X')):
            with self.subTest(feld=feld):
                a = VorsteuerAusgleich.objects.get(pk=self.ausgleich.pk)
                setattr(a, feld, wert)
                with self.assertRaises(ValidationError):
                    a.save()
        a = VorsteuerAusgleich.objects.get(pk=self.ausgleich.pk)
        a.objekt = self.objekt.__class__.objects.exclude(pk=self.objekt.pk).first() or a.objekt
        a.ersetzt = self.ausgleich
        with self.assertRaises(ValidationError):
            a.save()

    def test_ausgleich_darf_nur_storniert_werden(self):
        a = VorsteuerAusgleich.objects.get(pk=self.ausgleich.pk)
        a.status, a.storniert_am, a.storno_grund, a.storniert_von = 'storniert', timezone.now(), 'Quote falsch', self.user
        a.save()
        a = VorsteuerAusgleich.objects.get(pk=self.ausgleich.pk)
        self.assertEqual((a.status, a.storno_grund, a.storniert_von_id), ('storniert', 'Quote falsch', self.user.pk))
        # danach aendert sich nichts mehr (auch der Status nicht zurueck)
        a.status = 'verbucht'
        a.storniert_am, a.storno_grund = None, ''
        with self.assertRaises(ValidationError):
            a.save()
        a = VorsteuerAusgleich.objects.get(pk=self.ausgleich.pk)
        a.storno_grund = 'anderer Grund'
        with self.assertRaises(ValidationError):
            a.save()

    def test_unveraenderter_save_ist_erlaubt(self):
        a = VorsteuerAusgleich.objects.get(pk=self.ausgleich.pk)
        a.save()

    def test_queryset_update_und_bulk_update(self):
        qs = VorsteuerAusgleich.objects.filter(pk=self.ausgleich.pk)
        for feld, wert in (('quote_endgueltig', D('50.00')), ('summe_differenz', D('1.00')), ('jahr', 2026), ('objekt_id', None),
                           ('schluessel_endgueltig_id', None), ('belegnr', 'X'), ('status', 'verbucht')):
            with self.subTest(feld=feld), self.assertRaises(ValidationError):
                qs.update(**{feld: wert})
        a = qs.get()
        a.quote_endgueltig = D('50.00')
        with self.assertRaises(ValidationError):
            VorsteuerAusgleich.objects.bulk_update([a], ['quote_endgueltig'])
        self.assertEqual(qs.get().quote_endgueltig, D('45.00'))

    def test_queryset_update_storno_felder_erlaubt(self):
        VorsteuerAusgleich.objects.filter(pk=self.ausgleich.pk).update(
            status='storniert', storniert_am=timezone.now(), storno_grund='Grund', storniert_von=self.user)
        self.assertEqual(VorsteuerAusgleich.objects.get(pk=self.ausgleich.pk).status, 'storniert')

    def test_ausgleich_nicht_loeschbar(self):
        with self.assertRaises(ValidationError):
            self.ausgleich.delete()
        with self.assertRaises(ValidationError):
            VorsteuerAusgleich.objects.filter(pk=self.ausgleich.pk).delete()
        self.assertTrue(VorsteuerAusgleich.objects.filter(pk=self.ausgleich.pk).exists())

    def test_position_vollstaendig_unveraenderlich(self):
        p = self.position()
        p = VorsteuerAusgleichPosition.objects.get(pk=p.pk)
        p.differenz = D('0.00')
        with self.assertRaises(ValidationError):
            p.save()
        p = VorsteuerAusgleichPosition.objects.get(pk=p.pk)
        with self.assertRaises(ValidationError):
            p.save()                                                         # auch ohne Aenderung
        with self.assertRaises(ValidationError):
            VorsteuerAusgleichPosition.objects.filter(pk=p.pk).update(differenz=D('0.00'))
        with self.assertRaises(ValidationError):
            VorsteuerAusgleichPosition.objects.bulk_update([p], ['differenz'])
        with self.assertRaises(ValidationError):
            p.delete()
        with self.assertRaises(ValidationError):
            VorsteuerAusgleichPosition.objects.filter(pk=p.pk).delete()
        self.assertEqual(VorsteuerAusgleichPosition.objects.get(pk=p.pk).differenz, D('9.50'))

    def test_position_anlegen_und_bulk_create_bleiben_moeglich(self):
        VorsteuerAusgleichPosition.objects.bulk_create([
            VorsteuerAusgleichPosition(
                ausgleich=self.ausgleich, rechnung=self.r, position_index=i, bewegung='freigabe', quote_jahr=2027,
                aufwandskonto=self.k50100, ust_satz=D('19.00'), basis_ust=D('190.00'), quote_snapshot=D('40.00'),
                quote_endgueltig=D('45.00'), vst_gebucht=D('76.00'), vst_soll=D('85.50'), differenz=D('9.50'),
            ) for i in range(2)
        ])
        self.assertEqual(self.ausgleich.positionen.count(), 2)

    def test_alle_fremdschluessel_sind_protect(self):
        """Nebenbuch und Ausgleich verschwinden nicht per Kaskade (Rechnung, Split, Konto, Objekt, Schluessel)."""
        from django.db.models import PROTECT
        for modell, felder in ((VorsteuerAusgleichPosition, ('ausgleich', 'rechnung', 'split', 'aufwandskonto')),
                               (VorsteuerAusgleich, ('objekt', 'schluessel_endgueltig', 'ersetzt', 'erstellt_von'))):
            for name in felder:
                with self.subTest(modell=modell.__name__, feld=name):
                    self.assertIs(modell._meta.get_field(name).remote_field.on_delete, PROTECT)


class MigrationTest(ModellBasis):

    def test_buchungsart_047_existiert(self):
        ba = Buchungsart.objects.get(nr='047')
        self.assertEqual(
            (ba.kuerzel, ba.bezeichnung, ba.system_buchungsart, ba.beleg_pflicht, ba.sperre_nach_jahresabschluss, ba.aktiv,
             ba.buchungstyp, ba.einzelabrechnung, ba.umlage, ba.beschluss_pflicht, ba.gesamtabrechnung, ba.ruecklagen_relevant),
            ('VST-BER', 'Vorsteuerberichtigung § 15 Abs. 4 UStG', True, False, True, True, None, 'nein', 'gesperrt', False, False, False),
        )

    def test_047_hat_dieselben_felder_wie_045_046(self):
        felder = ('einzelabrechnung', 'gesamtabrechnung', 'ruecklagen_relevant', 'umlage', 'beleg_pflicht', 'beschluss_pflicht',
                  'system_buchungsart', 'default_konto_soll_pattern', 'default_konto_haben_pattern', 'buchungstyp', 'richtung',
                  'vier_augen_schwelle', 'aktiv', 'sperre_nach_jahresabschluss')
        referenz = {nr: tuple(getattr(Buchungsart.objects.get(nr=nr), f) for f in felder) for nr in ('045', '046', '047')}
        self.assertEqual(referenz['045'], referenz['047'])
        self.assertEqual(referenz['046'], referenz['047'])

    def test_seed_0082_ist_idempotent(self):
        anzahl = Buchungsart.objects.count()
        MIG_0082.seed_buchungsart_vorsteuerberichtigung(django_apps, None)
        MIG_0082.seed_buchungsart_vorsteuerberichtigung(django_apps, None)
        self.assertEqual(Buchungsart.objects.count(), anzahl)
        Buchungsart.objects.filter(nr='047').update(bezeichnung='x', aktiv=False)
        MIG_0082.seed_buchungsart_vorsteuerberichtigung(django_apps, None)           # stellt den Sollzustand wieder her
        ba = Buchungsart.objects.get(nr='047')
        self.assertEqual((ba.bezeichnung, ba.aktiv), ('Vorsteuerberichtigung § 15 Abs. 4 UStG', True))

    def test_rueckwaerts_0082_loescht_nur_unbenutzte_buchungsart(self):
        ba = Buchungsart.objects.get(nr='047')
        self.buchung(buchungsart=ba)
        MIG_0082.entferne_buchungsart_vorsteuerberichtigung(django_apps, None)
        self.assertTrue(Buchungsart.objects.filter(nr='047').exists())               # benutzt (PROTECT): bleibt stehen
        Buchung.objects.filter(buchungsart=ba).delete()
        MIG_0082.entferne_buchungsart_vorsteuerberichtigung(django_apps, None)
        self.assertFalse(Buchungsart.objects.filter(nr='047').exists())

    def test_seed_command_traegt_047(self):
        Buchungsart.objects.filter(nr='047').delete()
        call_command('seed_buchungsarten', stdout=StringIO())
        self.assertEqual(Buchungsart.objects.get(nr='047').kuerzel, 'VST-BER')

    def test_migration_0081_tabellen_und_constraints_vorhanden(self):
        with connection.cursor() as c:
            ausgleich = set(connection.introspection.get_constraints(c, 'buchhaltung_vorsteuerausgleich'))
            position = set(connection.introspection.get_constraints(c, 'buchhaltung_vorsteuerausgleichposition'))
        self.assertTrue({'uq_vst_ausgleich_aktiv', 'ck_vst_ausgleich_jahr', 'ck_vst_ausgleich_quote',
                         'ck_vst_ausgleich_summe_differenz', 'ck_vst_ausgleich_storno'} <= ausgleich)
        self.assertTrue({'uq_vst_ausgl_pos_bewegung', 'ck_vst_ausgl_pos_differenz', 'ck_vst_ausgl_pos_bewegung',
                         'ck_vst_ausgl_pos_quote', 'ck_vst_ausgl_pos_basis'} <= position)

    def test_migrationen_in_der_richtigen_reihenfolge(self):
        from django.db.migrations.loader import MigrationLoader
        graph = MigrationLoader(connection).graph
        self.assertIn(('buchhaltung', '0080_vorsteuer_schluessel'), graph.forwards_plan(('buchhaltung', '0081_vorsteuer_ausgleich')))
        self.assertIn(('rechnungen', '0031_rechnung_vorsteuer_anteilig'), graph.forwards_plan(('buchhaltung', '0081_vorsteuer_ausgleich')))
        self.assertIn(('buchhaltung', '0081_vorsteuer_ausgleich'),
                      graph.forwards_plan(('buchhaltung', '0082_seed_buchungsart_vorsteuerberichtigung')))


class SerializerTest(ModellBasis):

    def test_vorsteuer_ausgleich_ist_im_buchungsserializer_read_only(self):
        felder = BuchungSerializer().fields
        self.assertTrue(felder['vorsteuer_ausgleich'].read_only)
        self.assertTrue(felder['eingangsrechnung'].read_only)

    def test_client_kann_den_ausgleich_nicht_setzen(self):
        """Ein POST mit ``vorsteuer_ausgleich`` legt die Buchung an, ignoriert das Feld aber (read-only)."""
        payload = {
            'objekt': str(self.objekt.id), 'betrag': '5.00', 'soll_konto': str(self.bank_konto.id),
            'haben_konto': str(self.konto('41500').id), 'buchungsdatum': '2027-05-05', 'status': 'entwurf',
            'wirtschaftsjahr': str(self.wj.id), 'vorsteuer_ausgleich': str(self.ausgleich.pk),
        }
        resp = self.api.post('/api/v1/buchungen/', payload, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(Buchung.objects.get(pk=resp.json()['id']).vorsteuer_ausgleich_id)
        self.assertEqual(self.ausgleich.buchungen.count(), 0)
