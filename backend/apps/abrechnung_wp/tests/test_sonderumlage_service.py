"""Tests: sonderumlage_service (Phase 3) — Verteilung, Raten, Beschluss-Gate, Erhebung, Storno."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.abrechnung_wp.models import Sonderumlage
from apps.abrechnung_wp.services import sonderumlage_service as svc
from apps.buchhaltung.models import Buchungsart, HausgeldSollstellung, HausgeldSollstellungslauf
from apps.buchhaltung.services.sollstellung_service import lege_sonderumlage_sollstellung_an
from apps.korrespondenz.models import Serienlauf, Vorlage, VorlagenVersion
from apps.objekte.models import (
    Einheit, Objekt, Verteilerschluessel, VerteilerschluesselWert, Wirtschaftsjahr,
)
from apps.personen.models import EigentumsVerhaeltnis, Person
from apps.versammlung.models import Beschluss

D = Decimal
RATEN_50_50 = [
    {'nr': 1, 'faellig_am': date(2026, 3, 15), 'anteil_prozent': D('50.00')},
    {'nr': 2, 'faellig_am': date(2026, 6, 15), 'anteil_prozent': D('50.00')},
]
RATE_100 = [{'nr': 1, 'faellig_am': date(2026, 3, 15), 'anteil_prozent': D('100.00')}]


class SonderumlageServiceTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('su-test', password='x')
        self.objekt = Objekt.objects.create(
            objekt_typ='WEG', bezeichnung='SU-Objekt', kurzbezeichnung='SU1',
            strasse='Teststr. 1', plz='60311', ort='Frankfurt',
            verwaltung_seit=date(2020, 1, 1), glaeubiger_id='DE98ZZZ09999999999',
        )
        self.wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2026, beginn_monat=1)
        self.vs = Verteilerschluessel.objects.create(
            objekt=self.objekt, schluessel='010', bezeichnung='MEA', vs_typ='mea',
        )
        self.ba, _ = Buchungsart.objects.get_or_create(
            nr='930', defaults=dict(
                kuerzel='SU', bezeichnung='Sonderumlage',
                buchungstyp='einnahme', bankkonto_typ='bewirtschaftung',
            ),
        )
        self.evs = [self._ev(nr, 100) for nr in ('0001', '0002', '0003')]

    def _ev(self, nr, wert):
        einheit = Einheit.objects.create(
            objekt=self.objekt, einheit_nr=nr, einheit_typ='Wohnung', lage=f'Lage {nr}',
        )
        VerteilerschluesselWert.objects.create(
            schluessel=self.vs, einheit=einheit, wirtschaftsjahr=0, beteiligt=True, wert=D(wert),
        )
        person = Person.objects.create(
            person_typ='100', anrede='Herr', vorname='Max', nachname=f'Test{nr}',
        )
        return EigentumsVerhaeltnis.objects.create(
            person=person, einheit=einheit, beginn=date(2020, 1, 1),
        )

    def _entwurf(self, betrag='100.00', raten=None, bez='Dach'):
        return svc.erstelle_entwurf(
            self.objekt, bez, D(betrag), self.vs, self.wj, raten or RATEN_50_50, self.user,
        )

    def _beschlossen(self, **kw):
        su = self._entwurf(**kw)
        return svc.binde_beschluss(su, beschluss_datum=date(2026, 2, 1), beschluss_top='TOP 3')

    def _anschreiben(self, su, status='freigegeben'):
        """Freigegebener Serienlauf (R5-Gate); der echte Lauf wird im Kontext-Test geprüft."""
        vorlage = Vorlage.objects.create(
            code=f'su-{Vorlage.objects.count()}', bezeichnung='SU', anlass='sonderumlage',
            einzeln_bearbeitbar=True,
        )
        version = VorlagenVersion.objects.create(
            vorlage=vorlage, version=1, betreff='Sonderumlage', inhalt=[], status='freigegeben',
        )
        return Serienlauf.objects.create(
            vorlage_version=version, objekt=su.objekt, status=status, sonderumlage=su,
        )

    def _erhebe(self, su):
        self._anschreiben(su)
        return svc.erhebe(su, self.user)

    # --- Verteilung -------------------------------------------------------
    def test_restcent_auf_groessten_anteil_summe_exakt(self):
        sim = svc.simuliere(self.objekt, D('100.00'), self.vs, self.wj, RATE_100)
        betraege = sorted(a['betrag_anteil'] for a in sim['anteile'])
        self.assertEqual(betraege, [D('33.33'), D('33.33'), D('33.34')])
        self.assertEqual(sim['summe'], D('100.00'))
        self.assertEqual(sim['ohne_ev'], [])

    def test_summe_ungleiche_werte(self):
        self._ev('0004', 37)
        sim = svc.simuliere(self.objekt, D('12345.67'), self.vs, self.wj, RATE_100)
        self.assertEqual(sim['summe'], D('12345.67'))

    def test_einheit_ohne_ev_wird_ausgewiesen(self):
        self.evs[2].ende = date(2025, 12, 31)
        self.evs[2].save()
        sim = svc.simuliere(self.objekt, D('100.00'), self.vs, self.wj, RATE_100)
        self.assertEqual(len(sim['anteile']), 2)
        self.assertEqual([o['einheit_nr'] for o in sim['ohne_ev']], ['0003'])

    def test_raten_summe_muss_100_sein(self):
        raten = [{'nr': 1, 'faellig_am': date(2026, 3, 15), 'anteil_prozent': D('60.00')}]
        with self.assertRaises(ValidationError):
            svc.simuliere(self.objekt, D('100.00'), self.vs, self.wj, raten)

    def test_bezeichnung_pflicht(self):
        with self.assertRaises(ValidationError):
            self._entwurf(bez='  ')

    def test_entwurf_persistiert_anteile_und_raten(self):
        su = self._entwurf()
        self.assertEqual(su.status, 'entwurf')
        self.assertEqual(su.raten.count(), 2)
        self.assertEqual(su.anteile.count(), 3)
        self.assertEqual(sum(a.betrag_anteil for a in su.anteile.all()), D('100.00'))

    # --- Beschluss-Gate ---------------------------------------------------
    def test_erhebe_ohne_beschluss_wirft(self):
        su = self._entwurf()
        with self.assertRaises(ValidationError):
            svc.erhebe(su, self.user)
        self.assertEqual(HausgeldSollstellung.objects.count(), 0)

    def test_erhebe_ohne_anschreiben_wirft_r5(self):
        su = self._beschlossen()
        with self.assertRaisesMessage(ValidationError, 'R5'):
            svc.erhebe(su, self.user)
        self._anschreiben(su, status='zur_pruefung')   # nicht freigegeben reicht nicht
        with self.assertRaisesMessage(ValidationError, 'R5'):
            svc.erhebe(su, self.user)
        self.assertEqual(HausgeldSollstellung.objects.count(), 0)

    def test_erhebe_mit_freigegebenem_anschreiben_laeuft(self):
        su = self._beschlossen()
        self._anschreiben(su)
        svc.erhebe(su, self.user)
        self.assertEqual(su.status, 'erhoben')

    def test_erhebe_nach_binde_beschluss_ok(self):
        su = self._beschlossen()
        self._anschreiben(su)
        svc.erhebe(su, self.user)
        su.refresh_from_db()
        self.assertEqual(su.status, 'erhoben')

    def test_abgelehnter_beschluss_wird_abgewiesen(self):
        su = self._entwurf()
        with self.assertRaises(ValidationError):
            svc.binde_beschluss(su, beschluss=Beschluss(ergebnis='abgelehnt'))

    def test_binde_beschluss_ohne_angabe_wirft(self):
        with self.assertRaises(ValidationError):
            svc.binde_beschluss(self._entwurf())

    # --- Erhebung ---------------------------------------------------------
    def test_erhebung_sollstellungen_typ_und_ba(self):
        su = self._erhebe(self._beschlossen())
        sss = HausgeldSollstellung.objects.filter(sollstellungslauf=su.sollstellungslauf)
        self.assertEqual(sss.count(), 6)
        for ss in sss:
            self.assertEqual(ss.sollstellungs_typ, 'sonderumlage')
            self.assertEqual(ss.ba.nr, '930')
        lauf = su.sollstellungslauf
        self.assertEqual(lauf.typ, 'sonderumlage')
        self.assertEqual(lauf.status, 'commited')
        self.assertEqual(lauf.periode, date(2026, 3, 1))
        self.assertEqual(lauf.anzahl_sollstellungen, 6)
        self.assertEqual(lauf.summe, D('100.00'))

    def test_raten_summe_je_ev_gleich_anteil_und_eigene_faelligkeit(self):
        su = self._erhebe(self._beschlossen(betrag='100.01'))
        for anteil in su.anteile.all():
            sss = HausgeldSollstellung.objects.filter(
                sollstellungslauf=su.sollstellungslauf,
                eigentumsverhaeltnis=anteil.eigentumsverhaeltnis,
            ).order_by('faellig_am')
            self.assertEqual(sum(s.soll_betrag for s in sss), anteil.betrag_anteil)
            self.assertEqual([s.faellig_am for s in sss], [date(2026, 3, 15), date(2026, 6, 15)])
            self.assertEqual([s.periode for s in sss], [date(2026, 3, 1), date(2026, 6, 1)])

    # --- Constraint (§4.3) ------------------------------------------------
    def test_zwei_sonderumlagen_gleicher_ev_gleicher_monat_kollidieren_nicht(self):
        su1 = self._erhebe(self._beschlossen(raten=RATE_100, bez='A'))
        su2 = self._erhebe(self._beschlossen(raten=RATE_100, bez='B'))
        self.assertNotEqual(su1.sollstellungslauf_id, su2.sollstellungslauf_id)
        ev = self.evs[0]
        self.assertEqual(
            HausgeldSollstellung.objects.filter(
                eigentumsverhaeltnis=ev, sollstellungs_typ='sonderumlage',
                periode=date(2026, 3, 1),
            ).count(), 2,
        )

    def test_doppel_innerhalb_derselben_sonderumlage_wird_verhindert(self):
        su = self._erhebe(self._beschlossen(raten=RATE_100))
        with self.assertRaises(IntegrityError), transaction.atomic():
            lege_sonderumlage_sollstellung_an(
                ev=self.evs[0], ba=self.ba, betrag=D('1.00'),
                periode=date(2026, 3, 1), faellig_am=date(2026, 3, 15),
                lauf=su.sollstellungslauf, user=self.user,
            )

    # --- Storno -----------------------------------------------------------
    def test_storno_vor_tilgung(self):
        su = self._erhebe(self._beschlossen())
        svc.storniere(su, 'Irrtum', self.user)
        su.refresh_from_db()
        self.assertEqual(su.status, 'storniert')
        self.assertEqual(su.sollstellungslauf.status, 'storniert')
        self.assertFalse(
            HausgeldSollstellung.objects.filter(
                sollstellungslauf=su.sollstellungslauf, storniert_am__isnull=True,
            ).exists()
        )

    def test_storno_nach_tilgung_bricht_ab(self):
        su = self._erhebe(self._beschlossen())
        ss = HausgeldSollstellung.objects.filter(sollstellungslauf=su.sollstellungslauf).first()
        ss.ist_betrag = D('1.00')
        ss.save(update_fields=['ist_betrag'])
        with self.assertRaises(ValidationError):
            svc.storniere(su, 'zu spät', self.user)
        su.refresh_from_db()
        self.assertEqual(su.status, 'erhoben')
