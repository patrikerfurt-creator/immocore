"""Titel des abgelegten Briefs nennt die Einheit (ein Eigentümer, mehrere Einheiten)."""
from types import SimpleNamespace

from django.test import SimpleTestCase

from apps.dokumente.models import Dokument
from apps.dokumente.services import akten_service
from apps.korrespondenz.services import pdf_service, schreiben_service

from apps.objekte.models import Einheit

from .basis_versand import VersandTestBasis


def _schreiben(nr=None, lage=''):
    einheit = SimpleNamespace(einheit_nr=nr, lage=lage) if nr is not None else None
    return SimpleNamespace(nummer='KS-2026-000335', einheit=einheit, einheit_id=1 if einheit else None)


class DokumentTitelTest(SimpleTestCase):

    def titel(self, betreff='Sonderumlage Batterien', **kw):
        return pdf_service.dokument_titel(_schreiben(**kw), betreff)

    def test_nummer_betreff_einheit_lage(self):
        self.assertEqual(self.titel(nr='Wohnung Nr. 416', lage='3. OG'),
                         'KS-2026-000335 Sonderumlage Batterien – Wohnung Nr. 416, 3. OG')

    def test_reine_nummer_bekommt_vorsatz(self):
        self.assertEqual(self.titel(nr='0001'), 'KS-2026-000335 Sonderumlage Batterien – Einheit 0001')

    def test_ohne_einheit_unveraendert(self):
        self.assertEqual(self.titel(), 'KS-2026-000335 Sonderumlage Batterien')

    def test_ueberlaenge_kuerzt_betreff_nicht_einheit(self):
        titel = self.titel(betreff='x' * 300, nr='Wohnung Nr. 416', lage='L' * 255)
        self.assertLessEqual(len(titel), pdf_service.TITEL_MAX)
        self.assertIn(' – Wohnung Nr. 416, L', titel)


class AblageTitelTest(VersandTestBasis):

    def test_freigegebener_brief_nennt_einheit(self):
        self.vorlage('t_su', 'eigentuemer_allgemein', dok_typ='sonderumlage')
        s = schreiben_service.erstellen(
            't_su', self.s.person, objekt=self.s.objekt, einheit=self.s.einheit, user=self.user)
        dokument = Dokument.objects.get(pk=schreiben_service.freigeben(s, self.user).dokument_id)
        self.assertTrue(dokument.titel.startswith(s.nummer))
        self.assertIn(self.s.einheit.einheit_nr, dokument.titel.split(' – ')[-1])


class WohnungsakteTest(VersandTestBasis):
    """Ein Brief liegt einmal an der Person und erscheint je nach Register auch in der Wohnungsakte."""

    def brief(self, dok_typ):
        self.vorlage(f'w_{dok_typ}', 'eigentuemer_allgemein', dok_typ=dok_typ)
        s = schreiben_service.erstellen(
            f'w_{dok_typ}', self.s.person, objekt=self.s.objekt, einheit=self.s.einheit, user=self.user)
        return Dokument.objects.get(pk=schreiben_service.freigeben(s, self.user).dokument_id)

    def test_sonderumlage_in_beiden_akten_im_selben_register(self):
        dokument = self.brief('sonderumlage')
        for akte, art in ((akten_service.wohnungsakte(self.s.einheit), 'wohnung'),
                          (akten_service.eigentuemerakte(self.s.person), 'eigentuemer')):
            gruppen = {g['code']: g['dokumente'] for g in akten_service.nach_registern(akte, art)}
            self.assertEqual(gruppen['WE02'], [dokument], art)

    def test_andere_einheit_sieht_den_brief_nicht(self):
        self.brief('sonderumlage')
        andere = Einheit.objects.create(
            objekt=self.s.objekt, einheit_nr='X99', einheit_typ=self.s.einheit.einheit_typ, lage='UG')
        self.assertFalse(akten_service.wohnungsakte(andere).exists())

    def test_mahnung_und_schriftverkehr_nur_beim_eigentuemer(self):
        for dok_typ in ('mahnung', 'allg_schriftverkehr'):
            dokument = self.brief(dok_typ)
            self.assertNotIn(dokument, akten_service.wohnungsakte(self.s.einheit))
            self.assertIn(dokument, akten_service.eigentuemerakte(self.s.person))
