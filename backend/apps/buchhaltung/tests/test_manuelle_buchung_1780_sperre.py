"""Sperre: manuelle Journalbuchung bebucht in ZH/SEV-Objekten das USt-Verrechnungskonto 1780 weder im Soll noch im Haben.

Schwester der F9-Sperre fuer 1576 (``F9ManuellVorsteuerkontoTest``). 1780 wird nur ueber die USt-Voranmeldung und die
Finanzamt-Zahlung bebucht (interne Services, ``Buchung.objects.create``); WEG-Objekte bleiben unberuehrt (Spec F8).
Wie bei 1576 gilt die Sperre fuer alle Mietobjekt-Typen, unabhaengig von ``umsatzsteuer_pflichtig``.
"""
from datetime import date

from rest_framework.test import APIClient, APIRequestFactory

from apps.buchhaltung.models import Buchung
from apps.buchhaltung.serializers import BuchungSerializer
from apps.buchhaltung.services import ust_voranmeldung_sperre_service as sperre
from apps.buchhaltung.services import ust_voranmeldung_verbuchen_service as va_service
from apps.buchhaltung.services.ust_voranmeldung_sperre_service import (
    MSG_MANUELL_1576_GESPERRT, MSG_MANUELL_1780_GESPERRT,
)
from apps.buchhaltung.tests.miet_basis import D, lege_objekt, lege_wj
from apps.buchhaltung.tests.ust_fa_hilfen import FaBasis, FaErstattungsBasis
from apps.konten.models import Konto

URL = '/api/v1/buchungen/'


class Manuell1780SperreTest(FaBasis):
    """FaBasis: Soll-Objekt (ZH, pflichtig) mit verbuchter Februar-Voranmeldung (Zahllast 228,00), Konten 1780/1576/18000."""

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def payload(self, soll='18000', haben='41500', objekt=None, wj=None, **extra):
        objekt, wj = objekt or self.objekt, wj or self.wj
        konto = lambda nr: str(Konto.objects.get(wirtschaftsjahr=wj, kontonummer=nr).pk)
        body = {
            'objekt': str(objekt.id), 'betrag': '19.00', 'soll_konto': konto(soll), 'haben_konto': konto(haben),
            'buchungsdatum': '2027-04-12', 'status': 'entwurf', 'buchungstext': 'Test', 'wirtschaftsjahr': str(wj.id),
        }
        body.update(extra)
        return body

    def altbuchung(self, soll, haben, status='entwurf', objekt=None, wj=None):
        """Direkt angelegt (Altbestand vor der Sperre bzw. interner Pfad)."""
        objekt, wj = objekt or self.objekt, wj or self.wj
        return Buchung.objects.create(
            objekt=objekt, betrag=D('5.00'), soll_konto=Konto.objects.get(wirtschaftsjahr=wj, kontonummer=soll),
            haben_konto=Konto.objects.get(wirtschaftsjahr=wj, kontonummer=haben), buchungsdatum=date(2027, 4, 1),
            wirtschaftsjahr=wj, status=status, erstellt_von=self.user,
        )

    # --- API / Serializer ------------------------------------------------------------------------------
    def test_konstante_gleich_verbuchen_service(self):
        self.assertEqual(sperre.KONTO_FINANZAMT, va_service.KONTO_FINANZAMT)

    def test_post_1780_im_soll_und_im_haben_400_zh(self):
        n = Buchung.objects.count()
        for soll, haben in (('1780', '18000'), ('18000', '1780')):
            resp = self.client.post(URL, self.payload(soll, haben), format='json')
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn(MSG_MANUELL_1780_GESPERRT, str(resp.json()))
            self.assertNotIn(MSG_MANUELL_1576_GESPERRT, str(resp.json()))
        self.assertEqual(Buchung.objects.count(), n)

    def test_text_nennt_ursache_und_weg(self):
        for baustein in ('1780', 'USt-Voranmeldung', 'Finanzamt', 'manuelle Buchungen sind hier nicht möglich'):
            self.assertIn(baustein, MSG_MANUELL_1780_GESPERRT)

    def test_post_festgeschrieben_ebenfalls_400(self):
        resp = self.client.post(URL, self.payload('1780', '18000', status='festgeschrieben'), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(MSG_MANUELL_1780_GESPERRT, str(resp.json()))

    def test_sev_gesperrt_soll_und_haben(self):
        sev = lege_objekt('990429', typ='SEV')
        wj = lege_wj(sev)
        for nr in ('1780', '18000'):
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=nr)
        for soll, haben in (('1780', '18000'), ('18000', '1780')):
            resp = self.client.post(URL, self.payload(soll, haben, objekt=sev, wj=wj), format='json')
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn(MSG_MANUELL_1780_GESPERRT, str(resp.json()))

    def test_zh_ohne_steuer_ebenfalls_gesperrt(self):
        """Wie 1576: die Sperre haengt am Objekttyp (ZH/SEV), nicht an ``umsatzsteuer_pflichtig``."""
        zh = lege_objekt('990430', typ='ZH', pflichtig=False)
        wj = lege_wj(zh)
        for nr in ('1780', '18000'):
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=nr)
        resp = self.client.post(URL, self.payload('1780', '18000', objekt=zh, wj=wj), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(MSG_MANUELL_1780_GESPERRT, str(resp.json()))

    def test_serializer_direkt(self):
        request = APIRequestFactory().post(URL)
        request.user = self.user
        for soll, haben in (('1780', '18000'), ('18000', '1780')):
            ser = BuchungSerializer(data=self.payload(soll, haben), context={'request': request})
            self.assertFalse(ser.is_valid())
            self.assertIn(MSG_MANUELL_1780_GESPERRT, str(ser.errors))
        ser = BuchungSerializer(data=self.payload('18000', '41500'), context={'request': request})
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_patch_put_auf_1780_gesperrt_aber_text_aenderung_an_altbestand_nicht(self):
        normal = self.client.post(URL, self.payload(), format='json').json()
        resp = self.client.patch(f"{URL}{normal['id']}/", {'haben_konto': str(self.konto('1780').pk)}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(MSG_MANUELL_1780_GESPERRT, str(resp.json()))
        resp = self.client.put(f"{URL}{normal['id']}/", self.payload('1780', '18000'), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        # Altbestand (vor der Sperre manuell auf 1780 gebucht, hier direkt angelegt): Textaenderung bebucht 1780 nicht neu
        alt = self.altbuchung('1780', '18000')
        resp = self.client.patch(f'{URL}{alt.id}/', {'buchungstext': 'neu'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_neu_buchen_kopie_auf_1780_gesperrt(self):
        alt = self.altbuchung('1780', '18000', status='storniert')
        n = Buchung.objects.count()
        resp = self.client.post(f'{URL}{alt.id}/neu-buchen/', {}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(MSG_MANUELL_1780_GESPERRT, resp.json()['error'])
        self.assertEqual(Buchung.objects.count(), n)

    def test_neu_buchen_normale_buchung_weiter_moeglich(self):
        alt = self.altbuchung('18000', '41500', status='storniert')
        resp = self.client.post(f'{URL}{alt.id}/neu-buchen/', {}, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_generisches_storno_einer_alten_manuellen_1780_buchung_bleibt_moeglich(self):
        """Befund (a): ``stornieren`` ruft die Konten-Sperre nicht auf; Altbestand laesst sich also stornieren."""
        alt = self.altbuchung('1780', '18000', status='festgeschrieben')
        resp = self.client.post(f'{URL}{alt.id}/stornieren/', {}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        storno = Buchung.objects.get(storno_von=alt)
        self.assertEqual((storno.soll_konto.kontonummer, storno.haben_konto.kontonummer), ('18000', '1780'))

    def test_beide_konten_in_einer_buchung_beide_meldungen(self):
        resp = self.client.post(URL, self.payload('1576', '1780'), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        text = str(resp.json())
        self.assertIn(MSG_MANUELL_1576_GESPERRT, text)
        self.assertIn(MSG_MANUELL_1780_GESPERRT, text)

    def test_1576_sperre_unveraendert_text(self):
        for soll, haben in (('1576', '18000'), ('18000', '1576')):
            resp = self.client.post(URL, self.payload(soll, haben), format='json')
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn(MSG_MANUELL_1576_GESPERRT, str(resp.json()))
            self.assertNotIn(MSG_MANUELL_1780_GESPERRT, str(resp.json()))

    def test_andere_konten_und_1776_unberuehrt(self):
        resp = self.client.post(URL, self.payload('18000', '41500'), format='json')
        self.assertEqual(resp.status_code, 201, resp.content)

    # --- WEG --------------------------------------------------------------------------------------------
    def test_weg_objekt_buchung_auf_1780_weiter_moeglich(self):
        weg = lege_objekt('990431', typ='WEG', pflichtig=False)
        wj = lege_wj(weg, mit_konten=False)
        for nr in ('1780', '18000'):
            Konto.objects.create(wirtschaftsjahr=wj, kontonummer=nr, kontoname=nr, direktes_buchen=True)
        for soll, haben in (('1780', '18000'), ('18000', '1780')):
            resp = self.client.post(URL, self.payload(soll, haben, objekt=weg, wj=wj), format='json')
            self.assertEqual(resp.status_code, 201, resp.content)
        alt = self.altbuchung('1780', '18000', status='storniert', objekt=weg, wj=wj)
        resp = self.client.post(f'{URL}{alt.id}/neu-buchen/', {}, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)

    # --- interne Pfade ----------------------------------------------------------------------------------
    def test_interne_pfade_buchen_weiter_auf_1780(self):
        """Voranmeldung verbuchen/Storno und Finanzamt-Zahlung/Storno laufen ueber ``Buchung.objects.create``."""
        # setUp hat die Voranmeldung verbucht: Soll 1776 / Haben 1780
        va_buchungen = self.verrechnungsbuchungen(self.va)
        self.assertEqual([(b.soll_konto.kontonummer, b.haben_konto.kontonummer) for b in va_buchungen],
                         [('1776', '1780')])
        self.assertEqual(self.konto_saldo('1780'), D('228.00'))
        z = self.zahle(self.ku('-228.00'))
        self.assertEqual((z.buchung.soll_konto.kontonummer, z.buchung.haben_konto.kontonummer), ('1780', '18000'))
        self.assertEqual(self.konto_saldo('1780'), D('0.00'))
        self.assertEqual(self.offen(), D('0.00'))
        self.storniere_fa(z)
        z.refresh_from_db()
        self.assertEqual((z.storno_buchung.soll_konto.kontonummer, z.storno_buchung.haben_konto.kontonummer),
                         ('18000', '1780'))
        self.assertEqual(self.konto_saldo('1780'), D('228.00'))
        self.assertEqual(self.offen(), D('228.00'))
        self.storniere(self.va)
        self.assertEqual(self.konto_saldo('1780'), D('0.00'))
        # und der manuelle Pfad bleibt trotzdem zu
        resp = self.client.post(URL, self.payload('1780', '18000'), format='json')
        self.assertEqual(resp.status_code, 400, resp.content)


class Manuell1780SperreErstattungTest(FaErstattungsBasis):
    """Voranmeldung mit negativer Zahllast: Erstattung bucht Soll Bank / Haben 1780 weiter (interner Pfad)."""

    def test_erstattung_und_storno_buchen_weiter_auf_1780(self):
        z = self.zahle(self.ku('228.00'))
        self.assertEqual((z.buchung.soll_konto.kontonummer, z.buchung.haben_konto.kontonummer), ('18000', '1780'))
        self.storniere_fa(z)
        z.refresh_from_db()
        self.assertEqual((z.storno_buchung.soll_konto.kontonummer, z.storno_buchung.haben_konto.kontonummer),
                         ('1780', '18000'))
        client = APIClient()
        client.force_authenticate(self.user)
        konto = lambda nr: str(self.konto(nr).pk)
        resp = client.post(URL, {
            'objekt': str(self.objekt.id), 'betrag': '19.00', 'soll_konto': konto('18000'), 'haben_konto': konto('1780'),
            'buchungsdatum': '2027-04-12', 'status': 'entwurf', 'buchungstext': 'Test', 'wirtschaftsjahr': str(self.wj.id),
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
