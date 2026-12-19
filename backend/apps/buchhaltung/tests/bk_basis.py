"""Gemeinsame Testbasis der BK-Stammdaten (Phase 6a). Kein eigener Testlauf (Name ohne test_-Praefix)."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.buchhaltung.models import BKKostenart, BKKostenzuordnung
from apps.konten.services import kontenrahmen_anlegen
from apps.objekte.models import Einheit, Objekt, Verteilerschluessel, VerteilerschluesselWert, Wirtschaftsjahr
from apps.personen.models import Mietvertrag, Person

D = Decimal


def lege_objekt(nr, typ='ZH', **kw):
    return Objekt.objects.create(
        bezeichnung=f'Obj {nr}', objektnummer=nr, objekt_typ=typ, strasse='Teststr. 1', plz='60000', ort='Teststadt',
        verwaltung_seit=date(2020, 1, 1), **kw,
    )


def lege_wj_mit_kontenrahmen(objekt, jahr=2027):
    wj = Wirtschaftsjahr.objects.create(objekt=objekt, jahr=jahr, beginn_monat=1, status='offen')
    kontenrahmen_anlegen(wirtschaftsjahr_id=str(wj.pk))
    return wj


def lege_vs(objekt, schluessel, bezeichnung, vs_typ, **kw):
    return Verteilerschluessel.objects.create(objekt=objekt, schluessel=schluessel, bezeichnung=bezeichnung, vs_typ=vs_typ, **kw)


def lege_einheit(objekt, nr, typ='Wohnung'):
    return Einheit.objects.create(objekt=objekt, einheit_nr=nr, einheit_typ=typ, lage='EG')


def setze_wert(vs, einheit, wert, jahr=0, beteiligt=True):
    return VerteilerschluesselWert.objects.create(schluessel=vs, einheit=einheit, wirtschaftsjahr=jahr, wert=wert, beteiligt=beteiligt)


def lege_vertrag(einheit, beginn=date(2027, 1, 1), name='Muster', **kw):
    mieter = Person.objects.create(person_typ='200', nachname=name)
    return Mietvertrag.objects.create(einheit=einheit, mieter=mieter, beginn=beginn, kaltmiete=D('500.00'), **kw)


class BKBasis(TestCase):
    """ZH-Objekt mit Musterkontenrahmen Miete (WJ 2027), Schluessel Flaeche (001) und MEA (010), zwei Wohnungen mit Werten."""
    OBJEKTNUMMER = '990601'

    def setUp(self):
        self.user = get_user_model().objects.create_user('bk-test', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.objekt = lege_objekt(self.OBJEKTNUMMER)
        self.wj = lege_wj_mit_kontenrahmen(self.objekt)
        self.vs_flaeche = lege_vs(self.objekt, '001', 'Wohnfläche', 'flaeche')
        self.vs_mea = lege_vs(self.objekt, '010', 'MEA', 'mea')
        self.e1 = lege_einheit(self.objekt, '1')
        self.e2 = lege_einheit(self.objekt, '2')
        for vs, (w1, w2) in ((self.vs_flaeche, (D('60'), D('40'))), (self.vs_mea, (D('500'), D('500')))):
            setze_wert(vs, self.e1, w1)
            setze_wert(vs, self.e2, w2)

    @staticmethod
    def art(code):
        return BKKostenart.objects.get(code=code)

    def zuordnung(self, konto, code, objekt=None, schluessel_art='flaeche', vs='default', gueltig_ab=date(2027, 1, 1), **kw):
        vs = self.vs_flaeche if vs == 'default' else vs
        return BKKostenzuordnung.objects.create(
            objekt=objekt or self.objekt, kontonummer=konto, kostenart=self.art(code), verteilerschluessel=vs,
            schluessel_art=schluessel_art, gueltig_ab=gueltig_ab, **kw,
        )
