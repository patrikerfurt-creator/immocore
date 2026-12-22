"""Filter ``?person=<uuid>`` der Dokumenten-API (aus P3b)."""
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import override_settings
from rest_framework.test import APITestCase

from apps.dokumente.models import Dokument
from apps.personen.models import Person

User = get_user_model()
_MEDIA = tempfile.mkdtemp(prefix='immocore_test_media_personfilter_')


def tearDownModule():
    shutil.rmtree(_MEDIA, ignore_errors=True)


@override_settings(MEDIA_ROOT=_MEDIA)
class DokumentPersonFilterTest(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user('personfilter', password='x')
        self.client.force_authenticate(self.user)
        self.p1 = Person.objects.create(personennummer='PF-1', person_typ='100', nachname='Eins')
        self.p2 = Person.objects.create(personennummer='PF-2', person_typ='100', nachname='Zwei')
        self.d1 = self.dok('eins.pdf', self.p1)
        self.dok('zwei.pdf', self.p2)
        self.dok('ohne.pdf', None)

    def dok(self, name, person):
        return Dokument.objects.create(
            datei=ContentFile(b'%PDF-1.4', name=name), dateiname=name, titel=name,
            person=person, hochgeladen_von=self.user)

    def ids(self, **params):
        antwort = self.client.get('/api/v1/dokumente/', params)
        self.assertEqual(antwort.status_code, 200)
        daten = antwort.data['results'] if isinstance(antwort.data, dict) else antwort.data
        return [d['id'] for d in daten]

    def test_filter_person(self):
        self.assertEqual(self.ids(person=str(self.p1.pk)), [str(self.d1.pk)])

    def test_ohne_filter_alle(self):
        self.assertEqual(len(self.ids()), 3)

    def test_ungueltige_uuid_leer_statt_fehler(self):
        self.assertEqual(self.ids(person='kaputt'), [])
