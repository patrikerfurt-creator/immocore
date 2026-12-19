"""Phase 6b-2: Vorschau-Hash, Pruefstatus (berechnet <-> geprueft), Statusmaschine und Unveraenderlichkeit ab 'verbucht' fuer die neuen Schreibwege."""
import json
from datetime import date

from django.core.serializers.json import DjangoJSONEncoder

from apps.buchhaltung.models import (
    MietBKAbrechnung, MietBKKostenposition, MietBKMieterabrechnung, MietBKMieterposition, MietBKNutzungsabschnitt, MietSollstellung,
)
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_vorauszahlung_service as vorauszahlung
from apps.buchhaltung.services.miet_sollstellung_service import storniere_miet_sollstellung
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_berechnung_basis import BerechnungsBasis
from apps.personen.models import MietvertragPersonen


class StatusBasis(BerechnungsBasis):

    def setUp(self):
        super().setUp()
        self.v1 = self.vertrag_abr(self.e1, nk='100.00')
        self.v2 = self.vertrag_abr(self.e2, art='gewerbe', option=True)
        self.abr = self.abrechnung()
        self.p = self.position(self.abr, '1000.00', '190.00', 'flaeche')

    def hash(self):
        self.abr.refresh_from_db()
        return self.rechne(self.abr).vorschau_hash


class HashTest(StatusBasis):

    def test_stabil_bei_unveraendertem_stand(self):
        h = self.hash()
        self.assertEqual((len(h), self.hash(), self.hash()), (64, h, h))

    def test_vorschau_und_berechnen_liefern_denselben_hash(self):
        vorschau = berechnung.vorschau(self.abr)
        self.berechne(self.abr)
        self.assertEqual((vorschau['vorschau_hash'], self.abr.vorschau_hash), (self.abr.vorschau_hash, self.hash()))

    def test_stabil_ueber_neues_berechnen(self):
        self.berechne(self.abr)
        h = self.abr.vorschau_hash
        self.berechne(self.abr)
        self.assertEqual((self.abr.vorschau_hash, self.hash()), (h, h))

    def test_aendert_sich_bei_jeder_zahl(self):
        basis = self.hash()
        gesehen = {basis}

        def neu(text):
            h = self.hash()
            self.assertNotIn(h, gesehen, text)
            gesehen.add(h)

        MietBKKostenposition.objects.filter(pk=self.p.pk).update(betrag_netto=D('1001.00'), betrag_brutto=D('1191.00'))
        neu('Positionsbetrag')
        self.position(self.abr, '10.00', '0.00', 'einheiten', bezeichnung='zweite Position')
        neu('neue Position')
        self.vorauszahlungen_stellen(self.v1, 1, 1)
        neu('gestellte Vorauszahlung')
        vorauszahlung.setze_altsystem_vorauszahlung(self.v2, D('5.00'), D('0.95'), 'Altsystem laut Mieterkonto', self.user, abrechnung=self.abr)
        neu('Altsystem-Vorauszahlung')
        MietvertragPersonen.objects.create(vertrag=self.v1, gueltig_ab=date(2027, 7, 1), anzahl=5)
        neu('Personenwechsel (Abschnitt)')
        from apps.personen.models import Mietvertrag
        Mietvertrag.objects.filter(pk=self.v1.pk).update(beginn=date(2027, 2, 1))
        neu('Vertragsbeginn (Abschnitte, Leerstand)')
        Mietvertrag.objects.filter(pk=self.v2.pk).update(ust_satz=D('7.00'))
        neu('Steuersatz')
        MietBKAbrechnung.objects.filter(pk=self.abr.pk).update(kostenbasis_hash='x' * 64)
        neu('Kostenbasis')

    def test_bezahlt_offen_aendern_den_hash_nicht(self):
        """Siehe auch ``test_vorauszahlung``: Zahlungen sind nur Information."""
        self.vorauszahlungen_stellen(self.v1, 1, 2)
        h = self.hash()
        self.assertEqual(self.hash(), h)

    def test_vorschau_ist_json_faehig_und_schreibt_nichts(self):
        vorher = (MietBKAbrechnung.objects.values_list('status', 'vorschau_hash').get(), MietBKMieterabrechnung.objects.count(),
                  MietBKMieterposition.objects.count(), MietBKNutzungsabschnitt.objects.count())
        daten = berechnung.vorschau(self.abr)
        json.dumps(daten, cls=DjangoJSONEncoder)
        nachher = (MietBKAbrechnung.objects.values_list('status', 'vorschau_hash').get(), MietBKMieterabrechnung.objects.count(),
                   MietBKMieterposition.objects.count(), MietBKNutzungsabschnitt.objects.count())
        self.assertEqual(vorher, nachher)
        self.assertEqual((daten['status'], len(daten['mieterabrechnungen']), daten['berechenbar']), ('entwurf', 2, True))
        self.assertEqual(D(daten['summen']['kosten']), D('1190.00'))
        self.assertEqual(D(daten['summen']['umgelegt']) + D(daten['summen']['vermieteranteil']), D(daten['summen']['kosten']))


class PruefenTest(StatusBasis):

    def test_berechnet_zu_geprueft_mit_audit(self):
        self.berechne(self.abr)
        berechnung.pruefe_abrechnung(self.abr, self.user)
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.geprueft_von), ('geprueft', self.user))
        self.assertIsNotNone(self.abr.geprueft_am)

    def test_aus_dem_entwurf_nicht_pruefbar(self):
        with self.assertRaisesMessage(service.BKAbrechnungKonflikt, 'zuerst berechnen'):
            berechnung.pruefe_abrechnung(self.abr, self.user)

    def test_doppeltes_pruefen_ist_ein_konflikt(self):
        self.berechne(self.abr)
        berechnung.pruefe_abrechnung(self.abr, self.user)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            berechnung.pruefe_abrechnung(self.abr, self.user)

    def test_veraltet_nach_neuer_vorauszahlung(self):
        self.berechne(self.abr)
        self.vorauszahlungen_stellen(self.v1, 1, 1)
        with self.assertRaises(berechnung.BKAbrechnungVeraltet) as ctx:
            berechnung.pruefe_abrechnung(self.abr, self.user)
        self.assertIn('Kosten haben sich geändert, neu berechnen', ctx.exception.messages[0])
        self.assertIsInstance(ctx.exception, service.BKAbrechnungKonflikt)           # REST 409
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.status, 'berechnet')

    def test_veraltet_nach_storno_einer_sollstellung(self):
        ss = self.vorauszahlungen_stellen(self.v1, 1, 2)
        self.berechne(self.abr)
        storniere_miet_sollstellung(ss[0], self.user, 'Storno im Test')
        with self.assertRaises(berechnung.BKAbrechnungVeraltet):
            berechnung.pruefe_abrechnung(self.abr, self.user)

    def test_veraltet_nach_aenderung_des_vertragsendes(self):
        from apps.personen.models import Mietvertrag
        self.berechne(self.abr)
        Mietvertrag.objects.filter(pk=self.v1.pk).update(ende=date(2027, 10, 31))
        with self.assertRaises(berechnung.BKAbrechnungVeraltet):
            berechnung.pruefe_abrechnung(self.abr, self.user)

    def test_veraltet_nach_neuer_kostenbuchung(self):
        """Kostenquelle 'buchungen': eine neue Buchung im Zeitraum aendert den Kostenbasis-Hash, auch wenn die gespeicherten Positionen gleich sind."""
        self.buche('50100', '100.00', date(2027, 3, 1))
        service.ermittle_kosten(self.abr, self.user)
        self.berechne(self.abr)
        berechnung.pruefe_abrechnung(self.abr, self.user)
        berechnung.nehme_pruefung_zurueck(self.abr, self.user)
        self.buche('50100', '50.00', date(2027, 4, 1))
        with self.assertRaisesMessage(berechnung.BKAbrechnungKostenVeraltet, 'neu ermitteln'):          # eigener Code: Neuberechnen allein hilft nicht
            berechnung.pruefe_abrechnung(self.abr, self.user)
        service.ermittle_kosten(self.abr, self.user)
        self.berechne(self.abr)
        berechnung.pruefe_abrechnung(self.abr, self.user)

    def test_geaenderte_zahlen_haben_vorrang_vor_hindernissen_409(self):
        self.berechne(self.abr)
        MietBKKostenposition.objects.filter(pk=self.p.pk).update(schluessel='direkt')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            berechnung.pruefe_abrechnung(self.abr, self.user)

    def test_hindernis_bei_gleichen_zahlen_verhindert_das_pruefen_400(self):
        """Die Zahlen sind unveraendert (Hash gleich), aber die Kostenart des Kontos wurde inzwischen deaktiviert: Hindernis, kein Pruefen."""
        from apps.buchhaltung.models import BKKostenart
        self.berechne(self.abr)
        BKKostenart.objects.filter(code='hauswart').update(aktiv=False)
        with self.assertRaises(berechnung.BKAbrechnungHindernisse) as ctx:
            berechnung.pruefe_abrechnung(self.abr, self.user)
        self.assertIn('kostenart_inaktiv', [h['code'] for h in ctx.exception.hindernisse])
        self.abr.refresh_from_db()
        self.assertEqual(self.abr.status, 'berechnet')

    def test_zuruecknehmen(self):
        self.berechne(self.abr)
        berechnung.pruefe_abrechnung(self.abr, self.user)
        berechnung.nehme_pruefung_zurueck(self.abr, self.user)
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.geprueft_von, self.abr.geprueft_am), ('berechnet', None, None))
        self.assertEqual(self.abr.mieterabrechnungen.count(), 2)

    def test_zuruecknehmen_nur_bei_geprueft(self):
        with self.assertRaises(service.BKAbrechnungKonflikt):
            berechnung.nehme_pruefung_zurueck(self.abr, self.user)
        self.berechne(self.abr)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            berechnung.nehme_pruefung_zurueck(self.abr, self.user)


class StatusmaschineTest(StatusBasis):

    def test_berechnen_nur_aus_entwurf_und_berechnet(self):
        self.berechne(self.abr)
        self.berechne(self.abr)                                        # berechnet -> berechnet
        berechnung.pruefe_abrechnung(self.abr, self.user)
        with self.assertRaisesMessage(service.BKAbrechnungKonflikt, 'Prüfung zurücknehmen'):
            berechnung.berechne(self.abr, self.user)

    def test_aenderung_an_kosten_setzt_berechnet_auf_entwurf_zurueck(self):
        self.berechne(self.abr)
        self.position(self.abr, '5.00', '0.00', 'einheiten', bezeichnung='nachtraeglich')
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.vorschau_hash, self.abr.mieterabrechnungen.count()), ('entwurf', '', 0))

    def test_aenderung_an_den_abschnitten_setzt_zurueck(self):
        self.berechne(self.abr)
        service.speichere_nutzungsabschnitte(self.abr)
        self.abr.refresh_from_db()
        self.assertEqual((self.abr.status, self.abr.mieterabrechnungen.count()), ('entwurf', 0))

    def test_geprueft_ist_gegen_kostenaenderungen_gesperrt(self):
        self.berechne(self.abr)
        berechnung.pruefe_abrechnung(self.abr, self.user)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.position(self.abr, '5.00', '0.00', 'einheiten', bezeichnung='nachtraeglich')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.loesche_kostenposition(self.abr, self.p.pk)
        with self.assertRaises(service.BKAbrechnungKonflikt):
            service.speichere_nutzungsabschnitte(self.abr)

    def test_vertrag_ist_nach_dem_berechnen_in_einer_abrechnung_und_wieder_frei_im_entwurf(self):
        from apps.personen.services import bk_vertrag
        self.assertFalse(bk_vertrag.ist_in_bk_abrechnung(self.v1))
        self.berechne(self.abr)
        self.assertTrue(bk_vertrag.ist_in_bk_abrechnung(self.v1))
        service.speichere_nutzungsabschnitte(self.abr)
        self.assertFalse(bk_vertrag.ist_in_bk_abrechnung(self.v1))


class UnveraenderlichTest(StatusBasis):
    """Ab 'verbucht' (und versendet/storniert/ersetzt) ist alles fest - auch die Schreibwege der 6b-2."""

    def setUp(self):
        super().setUp()
        self.berechne(self.abr)
        self.mieterabrechnung = self.gespeichert(self.abr, self.v1)
        self.mieterposition = self.mieterabrechnung.positionen.get()

    def test_alle_neuen_schreibwege_sind_gesperrt(self):
        for status in ('verbucht', 'versendet', 'storniert', 'ersetzt'):
            self.setze_status(self.abr, status)
            with self.subTest(status=status):
                for aufruf in (
                    lambda: berechnung.berechne(self.abr, self.user),
                    lambda: berechnung.pruefe_abrechnung(self.abr, self.user),
                    lambda: berechnung.nehme_pruefung_zurueck(self.abr, self.user),
                    lambda: berechnung.setze_externe_verteilung(self.p, {}, self.user, ''),
                    lambda: vorauszahlung.setze_altsystem_vorauszahlung(self.v1, D('1.00'), D('0.00'), 'Altsystem laut Mieterkonto', self.user,
                                                                        abrechnung=self.abr),
                ):
                    with self.assertRaises(service.BKAbrechnungKonflikt):
                        aufruf()
                self.abr.refresh_from_db()
                self.assertEqual(self.abr.altsystem_vz, {})

    def test_modell_save_delete_und_querysets_der_neuen_tabellen(self):
        self.setze_status(self.abr, 'verbucht')
        m, p = self.mieterabrechnung, self.mieterposition
        m.kosten_netto = D('1.00')
        for aufruf in (
            m.save, m.delete, p.save, p.delete,
            lambda: MietBKMieterabrechnung.objects.filter(pk=m.pk).update(kosten_netto=D('2.00')),
            lambda: MietBKMieterabrechnung.objects.filter(pk=m.pk).delete(),
            lambda: MietBKMieterposition.objects.filter(pk=p.pk).update(betrag_netto=D('2.00')),
            lambda: MietBKMieterposition.objects.filter(pk=p.pk).delete(),
            lambda: MietBKMieterabrechnung.objects.bulk_create([MietBKMieterabrechnung(
                abrechnung=self.abr, mietvertrag=self.v2, von=date(2027, 1, 1), bis=date(2027, 12, 31), tage=365)]),
            lambda: MietBKMieterposition.objects.bulk_create([MietBKMieterposition(mieterabrechnung=m, kostenposition=self.p)]),
        ):
            with self.assertRaises(service.BKAbrechnungKonflikt):
                aufruf()
        m.refresh_from_db()
        self.assertEqual(m.kosten_netto, self.gespeichert(self.abr, self.v1).kosten_netto)

    def test_kopfsummen_und_hash_sind_fest(self):
        self.setze_status(self.abr, 'verbucht')
        self.abr.summe_umgelegt = D('1.00')
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.abr.save()
        self.abr.refresh_from_db()
        self.abr.vorschau_hash = 'x'
        with self.assertRaises(service.BKAbrechnungKonflikt):
            self.abr.save(update_fields=['vorschau_hash'])

    def test_nichts_hat_gebucht(self):
        """6b-2 bucht nichts: keine neue Sollstellung, keine Buchung durch Berechnen/Pruefen."""
        from apps.buchhaltung.models import Buchung, MietZahlung
        vorher = (MietSollstellung.objects.count(), Buchung.objects.count(), MietZahlung.objects.count())
        self.berechne(self.abr)
        berechnung.pruefe_abrechnung(self.abr, self.user)
        berechnung.nehme_pruefung_zurueck(self.abr, self.user)
        berechnung.vorschau(self.abr)
        self.assertEqual((MietSollstellung.objects.count(), Buchung.objects.count(), MietZahlung.objects.count()), vorher)
