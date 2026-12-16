"""Gemeinsame Helfer der Tests zum Vorsteuer-Jahresausgleich (Stufe 5c-4a). Kein eigener Testlauf (Name ohne test_-Praefix).

Basis: ``AnteiligBasis`` (gemischtes ZH-Objekt, Flag an, vorlaeufiger Schluessel 2027 mit 40 %) mit ``heute`` = 15.01.2028, damit das
Jahr 2027 abgelaufen ist. Ausgleichsjahr ist 2027; ein zweites Wirtschaftsjahr 2028 wird auf Wunsch angelegt (Nachlaeufer-Skonti).

Rechenbeispiele (Quote vorlaeufig 40 %, endgueltig 45 %): 1000 netto + 190 USt -> Vorsteuer gebucht 76,00, Soll 85,50, Differenz +9,50.
"""
from datetime import date
from unittest import mock

from apps.buchhaltung.models import VorsteuerAusgleich
from apps.buchhaltung.services import vorsteuer_ausgleich_service as svc
from apps.buchhaltung.services.vorsteuer_schluessel_service import aktiver_schluessel
from apps.buchhaltung.tests.miet_basis import D, SERVICE, lege_wj
from apps.konten.models import Konto
from apps.rechnungen.tests.test_vorsteuer_anteilig_buchung import AnteiligBasis

HEUTE_2028 = date(2028, 1, 15)
HEUTE_2029 = date(2029, 1, 15)
Z_2028 = date(2028, 1, 10)          # Zahlung im Folgejahr
FRIST_2028 = date(2028, 1, 31)
SKONTO_2PCT = ('2.00', '23.80')     # 2 % von 1190,00; USt-Anteil 3,80

KONTEN_2028 = (
    ('15900', 'Schwebende ER'), ('13600', 'Zahlungsausgang'), ('70001', 'Kreditor Test GmbH'), ('1576', 'Vorsteuer'),
    ('50100', 'Hauswart'), ('50200', 'Reinigung'),
)


def splits_19_7(b):
    """Spec S: 1190 brutto (19 %, USt 190) auf 50100 und 321 brutto (7 %, USt 21) auf 50200."""
    return [(b.k50100, '1190.00', '19.00', '190.00'), (b.k50200, '321.00', '7.00', '21.00')]


class AusgleichBasis(AnteiligBasis):
    """``heute`` = 15.01.2028; Helfer fuer endgueltigen Schluessel, Vorschau und direkt angelegte Ausgleiche."""

    def setUp(self):
        super().setUp()
        self.heute(HEUTE_2028)

    def heute(self, tag):
        patcher = mock.patch(f'{SERVICE}._heute', return_value=tag)
        patcher.start()
        self.addCleanup(patcher.stop)

    # --- Schluessel / Wirtschaftsjahre ------------------------------------------------------------------------
    def endgueltig(self, quote, jahr=2027):
        return self.schluessel_feststellen(quote, jahr=jahr, art='endgueltig')

    def wj2028(self, mit_aufwand=True, mit_1576=True):
        """Wirtschaftsjahr 2028 mit den Konten der Kreditorbuchung (fuer Skonto-Zahlungen im Folgejahr)."""
        wj = lege_wj(self.objekt, 2028, mit_konten=False)
        for nr, name in KONTEN_2028:
            if (nr in ('50100', '50200') and not mit_aufwand) or (nr == '1576' and not mit_1576):
                continue
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=name, kontoart='standard')
        return wj

    # --- Vorschau / Positionen --------------------------------------------------------------------------------
    def ausgleich_vorschau(self, jahr=2027, objekt=None):
        return svc.vorschau(objekt or self.objekt, jahr)

    def berechne(self, jahr=2027, endquote=None, objekt=None):
        return svc.berechne_ausgleich(objekt or self.objekt, jahr, endquote)

    @staticmethod
    def pos(berechnung, bewegung=None, rechnung=None):
        return [
            p for p in berechnung.positionen
            if (bewegung is None or p.bewegung == bewegung) and (rechnung is None or p.rechnung_id == rechnung.pk)
        ]

    @staticmethod
    def buendel(berechnung):
        return {(b.kontonummer, b.ust_satz): b.differenz for b in berechnung.buendel}

    def hauptbuch_1576(self):
        """Soll minus Haben aller 1576-Beine (= Kz-66-Bestand des Nebenbuchs)."""
        return -self.saldo('1576')

    def lege_ausgleich(self, jahr=2027, quote='45.00', status='verbucht', objekt=None, **kw):
        """Ausgleich direkt per ORM (die Verbuchung selbst kommt erst mit 5c-4b); braucht einen endgueltigen Schluessel des Jahres."""
        objekt = objekt or self.objekt
        schluessel = kw.pop('schluessel_endgueltig', None) or aktiver_schluessel(objekt, jahr, 'endgueltig') \
            or self.endgueltig(quote, jahr)
        felder = dict(
            objekt=objekt, jahr=jahr, schluessel_endgueltig=schluessel, quote_endgueltig=D(quote), status=status,
            vorschau_hash='0' * 64, summe_vst_gebucht=D('0.00'), summe_vst_soll=D('0.00'), summe_differenz=D('0.00'),
            erstellt_von=self.user,
        )
        if status == 'storniert':
            from django.utils import timezone
            felder.update(storniert_am=timezone.now(), storno_grund='Test')
        felder.update(kw)
        return VorsteuerAusgleich.objects.create(**felder)
