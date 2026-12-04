"""Sonderumlage-Anschreiben (Phase 4, R5): Pro-EV-Betrag über die Kontextgruppe ``sonderumlage``."""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.abrechnung_wp.services import sonderumlage_service as su_svc
from apps.korrespondenz.services import kontext_service, serienlauf_service
from apps.objekte.models import Verteilerschluessel, VerteilerschluesselWert, Wirtschaftsjahr

from .basis_versand import VersandTestBasis, neue_einheit, neue_person, neues_ev

D = Decimal
RATEN = [
    {'nr': 1, 'faellig_am': date(2027, 3, 1), 'anteil_prozent': D('50.00')},
    {'nr': 2, 'faellig_am': date(2027, 6, 1), 'anteil_prozent': D('50.00')},
]
TEXT = [{'typ': 'text', 'inhalt': 'Ihr Anteil: {{ sonderumlage.betrag_anteil | euro }} '
                                  'von {{ sonderumlage.betrag_gesamt | euro }}.'}]


class SonderumlageKontextTest(VersandTestBasis):
    def setUp(self):
        objekt = self.s.objekt
        self.ev_a = self.s.ev                                   # Einheit 12
        self.ev_b = neues_ev(neue_einheit(objekt, '2'), neue_person('Beta'))
        self.wj = Wirtschaftsjahr.objects.create(objekt=objekt, jahr=2027, beginn_monat=1)
        self.vs = Verteilerschluessel.objects.create(
            objekt=objekt, schluessel='010', bezeichnung='MEA', vs_typ='mea')
        for ev, wert in ((self.ev_a, 300), (self.ev_b, 100)):
            VerteilerschluesselWert.objects.create(
                schluessel=self.vs, einheit=ev.einheit, wirtschaftsjahr=0, beteiligt=True, wert=D(wert))
        self.su = su_svc.erstelle_entwurf(
            objekt, 'Dach', D('1000.00'), self.vs, self.wj, RATEN, self.user)

    def kontext(self, ev, su=None):
        return kontext_service.baue_kontext(
            'sonderumlage', person=ev.person, objekt=self.s.objekt, einheit=ev.einheit,
            eigentumsverhaeltnis=ev, sonderumlage=su or self.su)

    def test_betrag_anteil_je_ev_unterschiedlich(self):
        a, b = self.kontext(self.ev_a)['sonderumlage'], self.kontext(self.ev_b)['sonderumlage']
        print('Pro-EV-Betrag:', a['betrag_anteil'], b['betrag_anteil'])
        self.assertEqual(a['betrag_anteil'], self.su.anteile.get(eigentumsverhaeltnis=self.ev_a).betrag_anteil)
        self.assertEqual(b['betrag_anteil'], self.su.anteile.get(eigentumsverhaeltnis=self.ev_b).betrag_anteil)
        self.assertEqual((a['betrag_anteil'], b['betrag_anteil']), (D('750.00'), D('250.00')))
        self.assertEqual(a['betrag_gesamt'], D('1000.00'))
        self.assertEqual(a['anzahl_raten'], 2)
        self.assertEqual([r['betrag'] for r in a['raten']], [D('375.00'), D('375.00')])
        self.assertEqual(a['raten'][0]['faellig_am'], date(2027, 3, 1))

    def test_ohne_sonderumlage_oder_anteil_keine_gruppe(self):
        k = kontext_service.baue_kontext(
            'sonderumlage', person=self.ev_a.person, objekt=self.s.objekt,
            einheit=self.ev_a.einheit, eigentumsverhaeltnis=self.ev_a)
        self.assertNotIn('sonderumlage', k)
        self.su.anteile.filter(eigentumsverhaeltnis=self.ev_b).delete()
        self.assertNotIn('sonderumlage', self.kontext(self.ev_b))

    def test_anschreiben_serienlauf_traegt_betrag_je_empfaenger(self):
        version = self.vorlage('su-anschreiben', 'sonderumlage', inhalt=TEXT, einzeln_bearbeitbar=True)
        lauf = su_svc.erzeuge_anschreiben(self.su, version, self.user)
        self.su.refresh_from_db()
        self.assertEqual(self.su.status, 'anschreiben')
        self.assertEqual(lauf.sonderumlage_id, self.su.pk)
        texte = {
            s.eigentumsverhaeltnis_id: s.html_gerendert
            for s in lauf.schreiben.filter(status='zur_pruefung')
        }
        self.assertIn('750,00', texte[self.ev_a.pk])
        self.assertIn('250,00', texte[self.ev_b.pk])
        # R5 end-to-end: erst nach Freigabe des Anschreibens ist die Erhebung erlaubt
        su_svc.binde_beschluss(self.su, beschluss_datum=date(2027, 1, 5), beschluss_top='TOP 1')
        with self.assertRaisesMessage(ValidationError, 'R5'):
            su_svc.erhebe(self.su, self.user)
        serienlauf_service.freigeben(lauf, self.user)
        self.assertTrue(self.su.serienlaeufe.filter(status__in=su_svc.ANSCHREIBEN_ERHEBBAR).exists())
