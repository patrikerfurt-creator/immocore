"""
Integrationstest (Phase 5): manuelle Sollstellung → Zahlungseingang.

Belegt, dass der manuelle offene Posten samt Splits von der Zahlungszuordnung
generisch aufgegriffen wird: je Split entsteht eine Erlösbuchung auf das
richtige Erlöskonto (41900/41911), der OP wird ausgeglichen.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.buchhaltung.models import Buchung
from apps.buchhaltung.services.sollstellung_service import lege_manuelle_sollstellung_an
from apps.buchhaltung.services.zahlungs_zuordnung_service import verrechne_eingang_manuell
from apps.konten.models import Konto, Personenkonto
from apps.objekte.models import Bankkonto, Einheit, Objekt, Wirtschaftsjahr
from apps.personen.models import EigentumsVerhaeltnis, Person

User = get_user_model()
D = Decimal


class ManuelleSollstellungIntegrationTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('manuell-int', password='x')
        self.objekt = Objekt.objects.create(
            objekt_typ='WEG', bezeichnung='Int-Objekt', kurzbezeichnung='INT',
            strasse='Teststr. 1', plz='60311', ort='Frankfurt',
            verwaltung_seit=date(2020, 1, 1), glaeubiger_id='DE98ZZZ09999999999',
        )
        Bankkonto.objects.create(
            objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Bewirtschaftung',
            reihenfolge=1, aktiv=True,
        )
        Bankkonto.objects.create(
            objekt=self.objekt, konto_typ='ruecklage', bezeichnung='Rücklage I',
            reihenfolge=1, aktiv=True,
        )
        self.wj = Wirtschaftsjahr.objects.create(objekt=self.objekt, jahr=2026, beginn_monat=1, status='offen')
        self.k41900 = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41900', kontoname='Erlöse HG')
        self.k41911 = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='41911', kontoname='Erlöse RL I')
        self.bank_sachkonto = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='18000', kontoname='Bank')

        from apps.buchhaltung.models import Buchungsart
        self.ba900 = Buchungsart.objects.update_or_create(
            nr='900', defaults=dict(kuerzel='HG', bezeichnung='Hausgeld',
                                    erloeskonto_default_nr='41900', bankkonto_typ='bewirtschaftung',
                                    system_buchungsart=False))[0]
        self.ba911 = Buchungsart.objects.update_or_create(
            nr='911', defaults=dict(kuerzel='RL1', bezeichnung='Rücklage I',
                                    erloeskonto_default_nr='41911', bankkonto_typ='ruecklage_nach_index',
                                    ruecklagen_relevant=True, system_buchungsart=False))[0]

        einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr='WE01', einheit_typ='Wohnung', lage='EG')
        person = Person.objects.create(person_typ='100', anrede='Herr', vorname='Max', nachname='Muster')
        self.ev = EigentumsVerhaeltnis.objects.create(person=person, einheit=einheit, beginn=date(2020, 1, 1))
        # Personenkonto wird per Signal automatisch zum EV angelegt.
        self.pk = Personenkonto.objects.get(vertrag=self.ev)

    def test_zahlung_bucht_erloes_je_split_und_gleicht_op_aus(self):
        # manuelle Forderung: 250 auf 900, 50 auf 911
        ss = lege_manuelle_sollstellung_an(
            self.ev, periode=date(2026, 3, 1), faellig_am=date(2026, 3, 15),
            betraege_je_ba={self.ba900: D('250.00'), self.ba911: D('50.00')},
            richtung='forderung', grund='Integrationstest', user=self.user,
        )
        self.assertEqual(ss.soll_betrag, D('300.00'))

        # voller Zahlungseingang 300 €
        parent = verrechne_eingang_manuell(
            personenkonto=self.pk,
            bank_sachkonto=self.bank_sachkonto,
            betrag=D('300.00'),
            buchungsdatum=date(2026, 3, 20),
            buchungstext='Zahlung Integrationstest',
            wirtschaftsjahr=self.wj,
            user=self.user,
            sollstellungs_ids=[str(ss.id)],
        )

        # OP ausgeglichen
        ss.refresh_from_db()
        self.assertEqual(ss.ist_betrag, D('300.00'))
        self.assertEqual(ss.status_cached, 'ausgeglichen')

        # Je Split eine Erlösbuchung auf das richtige Erlöskonto
        erloesbuchungen = {
            b.haben_konto.kontonummer: b
            for b in Buchung.objects.filter(parent_buchung=parent, haben_konto__isnull=False)
        }
        self.assertEqual(set(erloesbuchungen), {'41900', '41911'})
        self.assertEqual(erloesbuchungen['41900'].betrag, D('250.00'))
        self.assertEqual(erloesbuchungen['41900'].buchungsart, self.ba900)
        self.assertEqual(erloesbuchungen['41911'].betrag, D('50.00'))
        self.assertEqual(erloesbuchungen['41911'].buchungsart, self.ba911)

        # Parent-Buchung: Bank im Soll, Gesamtbetrag
        self.assertEqual(parent.soll_konto, self.bank_sachkonto)
        self.assertEqual(parent.betrag, D('300.00'))

    def test_teilzahlung_laesst_op_teilbezahlt(self):
        ss = lege_manuelle_sollstellung_an(
            self.ev, periode=date(2026, 3, 1), faellig_am=date(2026, 3, 15),
            betraege_je_ba={self.ba900: D('250.00'), self.ba911: D('50.00')},
            user=self.user,
        )
        verrechne_eingang_manuell(
            personenkonto=self.pk, bank_sachkonto=self.bank_sachkonto,
            betrag=D('100.00'), buchungsdatum=date(2026, 3, 20),
            buchungstext='Teilzahlung', wirtschaftsjahr=self.wj, user=self.user,
            sollstellungs_ids=[str(ss.id)],
        )
        ss.refresh_from_db()
        self.assertEqual(ss.ist_betrag, D('100.00'))
        self.assertEqual(ss.status_cached, 'teilbezahlt')
