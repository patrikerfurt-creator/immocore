"""Stufe 4f-8a: echte Parallelitaet — zwei Eingaenge gleichzeitig ueber das Soll hinaus (TransactionTestCase, zwei Threads)."""
import threading
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TransactionTestCase, override_settings

from apps.buchhaltung.models import Buchung, Buchungsart, MietKaution, MietKautionBewegung
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.tests.miet_basis import D, HEUTE, SERVICE, lege_objekt, lege_wj
from apps.buchhaltung.tests.miet_kaution_hilfen import lege_kautionskonten
from apps.konten.models import Konto
from apps.objekte.models import Einheit
from apps.personen.models import Mietvertrag, Person


@override_settings(MIET_KAUTION_AKTIV=True)
class ParalleleEingaengeTest(TransactionTestCase):
    # Kein serialized_rollback: nach dem Flush eines frueheren TransactionTestCase kollidiert die Wiederherstellung mit den neu
    # angelegten Content-Types. Die benoetigten Buchungsarten werden deshalb in setUp selbst angelegt.

    def setUp(self):
        p = mock.patch(f'{SERVICE}._heute', return_value=HEUTE)
        p.start()
        self.addCleanup(p.stop)
        for nr, kz in (('048', 'KAUT-EIN'), ('098', 'STO')):
            Buchungsart.objects.update_or_create(nr=nr, defaults=dict(
                kuerzel=kz, bezeichnung=kz, einzelabrechnung='nein', gesamtabrechnung=False, ruecklagen_relevant=False,
                umlage='gesperrt', beleg_pflicht=False, beschluss_pflicht=False, system_buchungsart=True, aktiv=True,
            ))
        self.user = get_user_model().objects.create_user('race', password='x')
        self.objekt = lege_objekt('990499')
        self.wj = lege_wj(self.objekt)
        self.bank = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='18000', kontoname='Bank', kontoart='standard')
        lege_kautionskonten(self.wj)
        einheit = Einheit.objects.create(objekt=self.objekt, einheit_nr='1', einheit_typ='Gewerbe', lage='EG')
        mieter = Person.objects.create(person_typ='200', nachname='Race')
        mv = Mietvertrag.objects.create(
            einheit=einheit, mieter=mieter, beginn=date(2027, 1, 1), kaltmiete=D('1000.00'),
            nebenkosten_vorauszahlung=D('0.00'), umsatzsteuer_option=False,
        )
        self.kaution = ks.lege_kaution_an(mv, self.user, soll_betrag=D('2000.00'))

    def test_zwei_parallele_eingaenge_ueber_soll_genau_einer_gewinnt(self):
        ergebnisse, barriere = [], threading.Barrier(2)

        def lauf():
            try:
                barriere.wait(timeout=10)
                ks.erfasse_eingang(
                    self.kaution, D('1500.00'), date(2027, 2, 1), self.user, bank_sachkonto=self.bank,
                    ohne_kontoumsatz_grund='bar',
                )
                ergebnisse.append('ok')
            except ValidationError as exc:
                ergebnisse.append(f'fehler: {exc.messages[0]}')
            except Exception as exc:                                   # pragma: no cover - Diagnose
                ergebnisse.append(f'unerwartet: {exc!r}')
            finally:
                connection.close()

        threads = [threading.Thread(target=lauf) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(sorted(e[:2] for e in ergebnisse), ['fe', 'ok'], ergebnisse)
        self.assertTrue(any('übersteigt die offene Kaution' in e for e in ergebnisse), ergebnisse)
        self.assertEqual(ks.bestand_am(self.kaution), D('1500.00'))
        self.assertEqual(MietKautionBewegung.objects.filter(typ='eingang').count(), 1)
        self.assertEqual(Buchung.objects.filter(miet_kaution_bewegung__isnull=False).count(), 1)

    def test_nacheinander_zweiter_eingang_sieht_bestand_unter_sperre(self):
        """Deterministische Variante: der Konkurrent committet, nachdem der Aufrufer seine Kaution gelesen hat — der Bestand wird erst
        NACH der Sperre gelesen (alter Objekt-Stand im Argument spielt keine Rolle)."""
        veraltet = MietKaution.objects.get(pk=self.kaution.pk)
        ks.erfasse_eingang(self.kaution, D('1500.00'), date(2027, 2, 1), self.user, bank_sachkonto=self.bank,
                           ohne_kontoumsatz_grund='bar')
        with self.assertRaisesMessage(ValidationError, 'übersteigt die offene Kaution'):
            ks.erfasse_eingang(veraltet, D('1500.00'), date(2027, 3, 1), self.user, bank_sachkonto=self.bank,
                               ohne_kontoumsatz_grund='bar')
        self.assertEqual(ks.bestand_am(self.kaution), D('1500.00'))


    def test_kautionseingang_und_sachkonto_buchung_desselben_umsatzes_genau_einer_gewinnt(self):
        """W5: zwei Pfade verbuchen denselben Kontoumsatz gleichzeitig (Barriere): genau einer gewinnt, genau eine Buchung."""
        from apps.buchhaltung.models import Kontoumsatz
        from apps.buchhaltung.services.ebanking_buchungs_service import verbuche
        from apps.objekte.models import Bankkonto

        aufwand = Konto.objects.create(wirtschaftsjahr=self.wj, kontonummer='55400', kontoname='Aufwand', kontoart='standard')
        bank = Bankkonto.objects.create(objekt=self.objekt, konto_typ='bewirtschaftung', bezeichnung='Giro', iban='DE07501900000300275532')
        ku = Kontoumsatz.objects.create(
            objekt=self.objekt, bankkonto=bank, sha256_hash='race-ku-1', betrag=D('1000.00'), buchungsdatum=date(2027, 2, 1),
            auftraggeber_name='Mieter', auftraggeber_iban='DE12345678901234567890', verwendungszweck='Kaution',
        )
        ergebnisse, barriere = [], threading.Barrier(2)

        def kaution():
            try:
                frisch = Kontoumsatz.objects.get(pk=ku.pk)
                barriere.wait(timeout=10)
                ks.erfasse_eingang(self.kaution, None, None, self.user, kontoumsatz=frisch)
                ergebnisse.append('ok:kaution')
            except ValidationError as exc:
                ergebnisse.append('fehler:kaution')
            except Exception as exc:                                   # pragma: no cover - Diagnose
                ergebnisse.append(f'unerwartet:{exc!r}')
            finally:
                connection.close()

        def sachkonto():
            try:
                frisch = Kontoumsatz.objects.get(pk=ku.pk)
                barriere.wait(timeout=10)
                verbuche(frisch, self.user, gegenkonto=aufwand)
                ergebnisse.append('ok:sachkonto')
            except ValidationError as exc:
                ergebnisse.append('fehler:sachkonto')
            except Exception as exc:                                   # pragma: no cover - Diagnose
                ergebnisse.append(f'unerwartet:{exc!r}')
            finally:
                connection.close()

        threads = [threading.Thread(target=kaution), threading.Thread(target=sachkonto)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(sorted(e.split(':')[0] for e in ergebnisse), ['fehler', 'ok'], ergebnisse)
        self.assertEqual(Buchung.objects.count(), 1, ergebnisse)
        ku.refresh_from_db()
        self.assertEqual(ku.status, 'verbucht')
        self.assertEqual(MietKautionBewegung.objects.filter(kontoumsatz=ku).count(), 1 if 'ok:kaution' in ergebnisse else 0)
