"""Gemeinsame Helfer der Vorsteuer-Schluessel-Tests (Stufe 5c-1). Kein eigener Testlauf (Name ohne test_-Praefix).

Basis: ZH-Objekt mit Steuer (``MietBasis``), 'heute' = 15.12.2027. Jahr 2026 = abgelaufen (365 Tage), 2024 = Schaltjahr.
"""
from datetime import date
from decimal import Decimal

from apps.buchhaltung.tests.miet_basis import D, MietBasis, lege_objekt
from apps.objekte.models import Einheit, Verteilerschluessel, VerteilerschluesselWert
from apps.personen.models import Mietvertrag, Person

ALT = date(2020, 1, 1)


class SchluesselBasis(MietBasis):
    """Helfer fuer Einheiten, Flaechenwerte und Vertraege (ohne Personenkonto)."""

    def setUp(self):
        super().setUp()
        self._nr = 0
        self.vs = self.flaechenschluessel()

    def flaechenschluessel(self, objekt=None, schluessel='001', bezeichnung='Wohnfläche', aktiv=True):
        return Verteilerschluessel.objects.create(
            objekt=objekt or self.objekt, schluessel=schluessel, bezeichnung=bezeichnung, vs_typ='flaeche', aktiv=aktiv,
        )

    def einheit(self, flaeche='100', objekt=None, vs=None, wirtschaftsjahr=0, beteiligt=True):
        """Neue Einheit; ``flaeche=None`` legt keinen Flaechenwert an."""
        objekt = objekt or self.objekt
        self._nr += 1
        e = Einheit.objects.create(
            objekt=objekt, einheit_nr=f'E{self._nr}', flaechennummer=f'{self._nr:03d}', einheit_typ='Gewerbe', lage='EG',
        )
        if flaeche is not None:
            self.flaeche_wert(e, flaeche, vs=vs, wirtschaftsjahr=wirtschaftsjahr, beteiligt=beteiligt)
        return e

    def flaeche_wert(self, einheit, flaeche, vs=None, wirtschaftsjahr=0, beteiligt=True):
        return VerteilerschluesselWert.objects.create(
            schluessel=vs or self.vs, einheit=einheit, wirtschaftsjahr=wirtschaftsjahr, beteiligt=beteiligt,
            wert=D(str(flaeche)),
        )

    def vertrag(self, einheit, option, beginn=ALT, ende=None):
        self._nr += 1
        mieter = Person.objects.create(person_typ='200', nachname=f'Schluessel-Mieter{self._nr}')
        return Mietvertrag.objects.create(
            einheit=einheit, mieter=mieter, beginn=beginn, ende=ende, kaltmiete=D('500.00'),
            umsatzsteuer_option=option,
        )

    def einheit_mit_vertrag(self, option, flaeche='100', beginn=ALT, ende=None, **kw):
        e = self.einheit(flaeche, **kw)
        self.vertrag(e, option, beginn, ende)
        return e

    @staticmethod
    def zeile(berechnung, einheit):
        return [z for z in berechnung.einheiten if z['einheit_id'] == str(einheit.pk)][0]
