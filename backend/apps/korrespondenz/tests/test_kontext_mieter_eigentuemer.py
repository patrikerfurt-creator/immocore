"""Stufe 1 Mietbuchhaltung (B2): Personenkonto-Ableitung im Kontext bei Eigentümer UND Mieter."""
from datetime import date

from django.test import TestCase

from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
from apps.korrespondenz.services.kontext_service import _Refs, _ermittle_personenkonto
from apps.objekte.models import Einheit, Objekt
from apps.personen.models import EigentumsVerhaeltnis, Mietvertrag, Person


class PersonenkontoEigentuemerUndMieterTest(TestCase):

    def setUp(self):
        self.objekt = Objekt.objects.create(
            bezeichnung='SEV Kontext', objektnummer='KX001', objekt_typ='SEV',
            strasse='Teststr. 1', plz='60000', ort='Teststadt',
            verwaltung_seit=date(2020, 1, 1),
        )
        self.person = Person.objects.create(person_typ='200', nachname='Doppelrolle')
        self.e_eigen = Einheit.objects.create(
            objekt=self.objekt, einheit_nr='1', einheit_typ='Gewerbe', lage='EG')
        self.e_miete = Einheit.objects.create(
            objekt=self.objekt, einheit_nr='2', einheit_typ='Gewerbe', lage='1. OG')
        self.ev = EigentumsVerhaeltnis.objects.create(
            einheit=self.e_eigen, person=self.person, beginn=date(2024, 1, 1))
        mv = Mietvertrag.objects.create(
            einheit=self.e_miete, mieter=self.person, beginn=date(2024, 1, 1), kaltmiete=400)
        self.mieterkonto, _ = personenkonto_fuer_mietvertrag_anlegen(mv)

    def test_ohne_einheit_eindeutig_das_ev_konto(self):
        pk = _ermittle_personenkonto(_Refs(anlass='x', person=self.person, objekt=self.objekt))
        self.assertEqual(pk, self.ev.personenkonto)
        self.assertFalse(pk.ist_mieterkonto)

    def test_mit_einheit_des_eigentums_das_ev_konto(self):
        pk = _ermittle_personenkonto(_Refs(
            anlass='x', person=self.person, objekt=self.objekt, einheit=self.e_eigen))
        self.assertEqual(pk, self.ev.personenkonto)

    def test_mit_einheit_der_miete_kein_konto(self):
        pk = _ermittle_personenkonto(_Refs(
            anlass='x', person=self.person, objekt=self.objekt, einheit=self.e_miete))
        self.assertIsNone(pk)
