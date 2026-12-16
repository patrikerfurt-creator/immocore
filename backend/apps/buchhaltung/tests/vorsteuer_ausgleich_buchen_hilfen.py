"""Gemeinsame Helfer der Tests zum Verbuchen/Storno des Vorsteuer-Jahresausgleichs (Stufe 5c-4b). Kein eigener Testlauf (Name ohne test_-Praefix).

Basis: ``AusgleichBasis`` (``heute`` = 15.01.2028, Jahr 2027, vorlaeufig 40 %). Ausgleich wird ueber den SERVICE verbucht (``verbuche_ausgleich``).

Invariante je Rechnung (Spec § 0): Σ Aufwand + Σ 1576 + Saldo 15900 (jeweils Soll minus Haben) = Brutto − genutztes Skonto. Der Ausgleich bucht nur
Paare 1576 <-> Aufwandskonto, aendert diese Summe also nie; die Helfer pruefen sie auf Objektebene (ein Szenario = eine oder wenige Rechnungen).
"""
from apps.buchhaltung.models import Buchung, VorsteuerAusgleich, VorsteuerAusgleichPosition
from apps.buchhaltung.services import vorsteuer_ausgleich_service as svc
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.vorsteuer_ausgleich_hilfen import AusgleichBasis

AUFWAND = ('50100', '50200')


class BuchenBasis(AusgleichBasis):

    # --- Aufrufe des Services -------------------------------------------------------------------------------
    def ausgleich_verbuchen(self, jahr=2027, objekt=None, hash_=None):
        objekt = objekt or self.objekt
        if hash_ is None:
            hash_ = svc.vorschau(objekt, jahr).vorschau_hash
        return svc.verbuche_ausgleich(objekt, jahr, hash_, self.user)

    def ausgleich_stornieren(self, ausgleich, grund='Endquote korrigiert'):
        return svc.storniere_ausgleich(ausgleich, grund, self.user)

    # --- Abfragen -------------------------------------------------------------------------------------------
    @staticmethod
    def beine(ausgleich):
        return list(Buchung.objects.filter(vorsteuer_ausgleich=ausgleich).select_related('soll_konto', 'haben_konto')
                    .order_by('erstellt_am', 'id'))

    @staticmethod
    def bild(buchungen):
        """[(Soll, Haben, Betrag)] der Buchungen — Kontonummern, Betrag als Decimal."""
        return [(b.soll_konto.kontonummer, b.haben_konto.kontonummer, b.betrag) for b in buchungen]

    def soll_saldo(self, nr):
        """Soll minus Haben auf Konto ``nr`` (alle Wirtschaftsjahre des Objekts)."""
        return -self.saldo(nr)

    def aufwand_soll(self):
        return sum((self.soll_saldo(nr) for nr in AUFWAND), D('0'))

    def zaehler(self):
        return (VorsteuerAusgleich.objects.count(), VorsteuerAusgleichPosition.objects.count(), Buchung.objects.count())

    def pruefe_invariante(self, erwartet, text=''):
        """Aufwand + 1576 + 15900 (Soll minus Haben) = Brutto minus genutztes Skonto (bei Gutschrift negativ)."""
        summe = self.aufwand_soll() + self.soll_saldo('1576') + self.soll_saldo('15900')
        self.assertEqual(summe, D(erwartet), f'Invariante verletzt {text}: Aufwand {self.aufwand_soll()} + 1576 '
                                             f'{self.soll_saldo("1576")} + 15900 {self.soll_saldo("15900")} != {erwartet}')

    def pruefe_konten_null_nach_zahlung(self):
        self.assertEqual((self.saldo('15900'), self.saldo('70001')), (D('0'), D('0')))
