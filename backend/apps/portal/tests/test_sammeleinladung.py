"""Tests: Sammeleinladung zum Portal je Liegenschaft."""
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.mitarbeiter.models import Mitarbeiter
from apps.personen.models import EigentumsVerhaeltnis, Person
from apps.portal.models import PortalSammeleinladung, PortalZugang
from apps.portal.services import mail_service, sammeleinladung_service as svc
from apps.portal.tasks import sammeleinladung_versenden
from .basis import erstelle_eigentuemer, erstelle_einheit, erstelle_objekt

User = get_user_model()
BASIS = '/api/v1/portal-verwaltung/sammeleinladung/'


def _bev(nr='P-BEV', email='bev@example.org'):
    return Person.objects.create(
        personennummer=nr, person_typ='500', nachname='Vollmacht',
        email=email, emails=[email])


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class SammeleinladungTest(APITestCase):
    def setUp(self):
        cache.clear()
        mail.outbox.clear()
        self.user = User.objects.create_user(username='sb', first_name='Sabine', last_name='Sb')
        self.mitarbeiter = Mitarbeiter.objects.create(user=self.user, abteilungen=['objektmanagement'])
        self.client.force_authenticate(user=self.user)
        self.objekt = erstelle_objekt()
        self.e1 = erstelle_einheit(self.objekt, '0001')
        self.e2 = erstelle_einheit(self.objekt, '0002')

    @staticmethod
    def _ev(person, einheit, beginn=date(2021, 1, 1), ende=None):
        # Je Einheit darf nur ein EV ohne Ende offen sein (uniq_aktiver_vertrag_je_einheit);
        # parallele Eigentuemer einer Einheit gibt es nur mit gesetztem (spaeteren) Ende.
        if ende is None:
            ende = date(2099, 1, 1)
        EigentumsVerhaeltnis.objects.create(
            person=person, einheit=einheit, beginn=beginn, ende=ende)

    def _eig(self, nr, einheit=None, email=None, **kw):
        p = erstelle_eigentuemer(
            nachname=f'Eig{nr}', email=email if email is not None else f'e{nr}@example.org',
            personennummer=f'P-S-{nr}')
        if email == '':
            p.email = ''
            p.emails = []
            p.save()
        self._ev(p, einheit or self.e1, **kw)
        return p

    def _kat(self):
        return {z['personennummer']: z for z in svc.vorschau(self.objekt)['kandidaten']}

    # --- Kandidaten ---
    def test_miteigentuemer_einzeln_und_person_nur_einmal(self):
        a = self._eig(1)
        self._ev(a, self.e2)
        self._eig(2)  # Miteigentuemer an e1
        kand = svc.vorschau(self.objekt)['kandidaten']
        self.assertEqual(len(kand), 2)
        zeile = next(z for z in kand if z['personennummer'] == 'P-S-1')
        self.assertEqual(len(zeile['einheiten']), 2)

    def test_ehemaliger_eigentuemer_nicht(self):
        self._eig(1, ende=date.today() - timedelta(days=5))
        self._eig(2, beginn=date.today() + timedelta(days=5))
        self.assertEqual(svc.vorschau(self.objekt)['kandidaten'], [])

    def test_andere_liegenschaft_nicht(self):
        anderes = erstelle_objekt('PORTAL002', 'Anderes')
        p = erstelle_eigentuemer(personennummer='P-X', email='x@example.org')
        self._ev(p, erstelle_einheit(anderes))
        self.assertEqual(svc.vorschau(self.objekt)['kandidaten'], [])

    def test_bevollmaechtigter_statt_eigentuemer_einmal(self):
        bev = _bev()
        a = self._eig(1)
        b = self._eig(2, self.e2)
        Person.objects.filter(pk__in=[a.pk, b.pk]).update(zustellungsbevollmaechtigter=bev)
        kand = svc.vorschau(self.objekt)['kandidaten']
        self.assertEqual(len(kand), 1)
        self.assertEqual(kand[0]['person_typ'], '500')
        self.assertEqual(len(kand[0]['fuer']), 2)
        self.assertEqual(kand[0]['kategorie'], 'einladen')

    # --- Kategorien ---
    def test_kategorien(self):
        self._eig(1)                       # einladen
        self._eig(2, email='')             # keine_email
        p3 = self._eig(3)                  # aktiv
        PortalZugang.objects.create(person=p3, erstaktivierung_am=timezone.now())
        p4 = self._eig(4)                  # erneut
        PortalZugang.objects.create(person=p4)
        p5 = self._eig(5)                  # gesperrt
        PortalZugang.objects.create(person=p5, aktiv=False)
        p6 = self._eig(6)                  # ruhte nach Bevollmaechtigtem -> erneut
        PortalZugang.objects.create(
            person=p6, ruht_seit=timezone.now(), erstaktivierung_am=timezone.now())
        self._eig(7, email='dup@example.org')  # doppelte Adresse
        PortalZugang.objects.create(person=self._eig(8, email='dup@example.org'),
                                    erstaktivierung_am=timezone.now())
        bev = _bev()
        Person.objects.filter(pk=self._eig(9).pk).update(zustellungsbevollmaechtigter=bev)
        k = self._kat()
        self.assertEqual(k['P-S-1']['kategorie'], 'einladen')
        self.assertEqual(k['P-S-2']['grund'], svc.GRUND_KEINE_EMAIL)
        self.assertEqual(k['P-S-3']['grund'], svc.GRUND_AKTIV)
        self.assertEqual(k['P-S-4']['kategorie'], 'erneut')
        self.assertEqual(k['P-S-5']['grund'], svc.GRUND_GESPERRT)
        self.assertEqual(k['P-S-7']['grund'], svc.GRUND_DOPPELT)
        self.assertEqual(k['P-S-6']['kategorie'], 'erneut')
        self.assertNotIn('P-S-9', k)
        self.assertEqual(k['P-BEV']['fuer'], ['Erika Eig9'])
        self.assertEqual(k['P-BEV']['kategorie'], 'einladen')
        z = svc.vorschau(self.objekt)['zaehler']
        self.assertEqual(z['erneut'], 2)

    # --- Ausführen ---
    def test_ausfuehren_nur_gueltige_und_manipulierte_ids_ignoriert(self):
        ok = self._eig(1)
        self._eig(2, email='')
        fremd = erstelle_eigentuemer(personennummer='P-F', email='f@example.org')
        self._ev(fremd, erstelle_einheit(erstelle_objekt('PORTAL009', 'F')))
        p = svc.ausfuehren(self.objekt, self.mitarbeiter,
                           [str(ok.pk), str(fremd.pk), 'kaputt', str(Person.objects.get(personennummer='P-S-2').pk)])
        self.assertEqual(p.anzahl_geplant, 1)
        svc.versende(p.pk, pause=0)
        p.refresh_from_db()
        self.assertEqual((p.status, p.anzahl_versendet, p.anzahl_fehler), ('fertig', 1, 0))
        self.assertEqual([m.to for m in mail.outbox], [['e1@example.org']])
        self.assertFalse(PortalZugang.objects.filter(person=fremd).exists())

    def test_erneut_schalter(self):
        p4 = self._eig(4)
        PortalZugang.objects.create(person=p4)
        p = svc.ausfuehren(self.objekt, self.mitarbeiter, [str(p4.pk)], erneut=False)
        self.assertEqual(p.anzahl_geplant, 0)
        self.assertEqual(p.status, 'fertig')
        p = svc.ausfuehren(self.objekt, self.mitarbeiter, [str(p4.pk)], erneut=True)
        self.assertEqual(p.anzahl_geplant, 1)

    def test_task_fehler_je_person(self):
        a, b = self._eig(1), self._eig(2)
        p = svc.ausfuehren(self.objekt, self.mitarbeiter, [str(a.pk), str(b.pk)])
        echte = mail_service.versende_einladung
        def versand(token, empfaenger):
            if empfaenger == 'e1@example.org':
                raise mail_service.VersandNichtKonfiguriert('SMTP fehlt')
            echte(token, empfaenger)
        with mock.patch.object(mail_service, 'versende_einladung', versand), \
                mock.patch.object(svc.time, 'sleep') as schlaf:
            sammeleinladung_versenden(str(p.pk))
        p.refresh_from_db()
        self.assertEqual((p.anzahl_versendet, p.anzahl_fehler, p.status), (1, 1, 'fertig'))
        self.assertEqual(p.fehler[0]['person'], a.name)
        self.assertIn('SMTP fehlt', p.fehler[0]['text'])
        self.assertTrue(PortalZugang.objects.filter(person=a).exists())  # Zugang bleibt
        schlaf.assert_called_once()

    def test_task_unerwarteter_fehler_stoppt_lauf_nicht(self):
        a, b = self._eig(1), self._eig(2)
        p = svc.ausfuehren(self.objekt, self.mitarbeiter, [str(a.pk), str(b.pk)])
        aufrufe = []
        def versand(token, empfaenger):
            aufrufe.append(empfaenger)
            if len(aufrufe) == 1:
                raise RuntimeError('boom')
        with mock.patch.object(mail_service, 'versende_einladung', versand):
            svc.versende(p.pk, pause=0)
        p.refresh_from_db()
        self.assertEqual((p.anzahl_versendet, p.anzahl_fehler), (1, 1))

    # --- API ---
    def test_api_ablauf(self):
        a = self._eig(1)
        r = self.client.get(BASIS + 'vorschau/', {'objekt': str(self.objekt.pk)})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['zaehler']['einladen'], 1)
        with mock.patch.object(svc.time, 'sleep'), \
                mock.patch.object(sammeleinladung_versenden, 'delay',
                                  side_effect=sammeleinladung_versenden), \
                self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(BASIS, {'objekt': str(self.objekt.pk),
                                         'person_ids': [str(a.pk)], 'erneut': False}, format='json')
        self.assertEqual(r.status_code, 202)
        self.assertEqual(r.data['anzahl_geplant'], 1)
        pid = r.data['id']
        r = self.client.get(f"{BASIS}{pid}/")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(r.data['status'], 'fertig')
        self.assertEqual(r.data['anzahl_versendet'], 1)
        r = self.client.get(BASIS, {'objekt': str(self.objekt.pk)})
        self.assertEqual(len(r.data), 1)
        self.assertEqual(r.data[0]['erstellt_von'], 'Sabine Sb')

    def test_api_objekt_ungueltig_404_und_person_ids_pflicht(self):
        self.assertEqual(self.client.get(BASIS + 'vorschau/', {'objekt': 'x'}).status_code, 404)
        r = self.client.post(BASIS, {'objekt': str(self.objekt.pk)}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_api_nur_mitarbeiter(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(BASIS + 'vorschau/', {'objekt': str(self.objekt.pk)}).status_code, 401)
        self.assertEqual(self.client.post(BASIS, {}, format='json').status_code, 401)
        self.assertEqual(PortalSammeleinladung.objects.count(), 0)
