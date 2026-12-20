"""Phase 6c-4: Kautionsverrechnung gegen die BK-Nachzahlung (Tilgungsstufe ``bk_abrechnung``): steuerfrei erlaubt, steuerpflichtig nur mit
``MIET_KAUTION_VERRECHNUNG_UST_AKTIV`` (sonst 409, auch in der Vorschau), WARNUNG (kein Blocker), wenn derselbe Vertrag eine unverrechnete aktive BK-Gutschrift hat."""
from datetime import date

from django.test import override_settings

from apps.buchhaltung.models import MietKaution, MietKautionBewegung
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services import miet_kaution_verrechnung_service as vs
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_korrektur_basis import D2, KorrekturBasis
from apps.buchhaltung.tests.miet_kaution_hilfen import lege_kautionskonten
from apps.konten.models import Konto

EINGANG = date(2028, 1, 10)
DV = date(2028, 2, 20)            # Verrechnungsdatum: nach der Faelligkeit der BK-Nachzahlung (15.01. + 30 Tage = 14.02.)


@override_settings(MIET_KAUTION_AKTIV=True)
class KautionBkBasis(KorrekturBasis):

    def setUp(self):
        super().setUp()
        lege_kautionskonten(self.wj28)
        self.konto18100 = Konto.objects.get(wirtschaftsjahr=self.wj28, kontonummer='18100')

    def kaution(self, vertrag, soll='1000.00'):
        k = ks.lege_kaution_an(vertrag, self.user, soll_betrag=D(soll), raten=ks.VORSCHLAG, anlage_bank_sachkonto=self.konto18100)
        ks.erfasse_eingang(k, D(soll), EINGANG, self.user, bank_sachkonto=self.bank(), ohne_kontoumsatz_grund='Barzahlung quittiert')
        ks.wechsle_phase(k, 'abrechnung', self.user)
        return MietKaution.objects.get(pk=k.pk)

    def verrechne_kaution(self, kaution, betrag, datum=DV, **kw):
        vor = vs.vorschau_verrechnung(kaution, D(betrag), datum, **{k: v for k, v in kw.items() if k == 'sollstellungs_ids'})
        return vs.erfasse_verrechnung(kaution, D(betrag), datum, self.user, vorschau_hash=vor['vorschau_hash'], bestaetigt=True, **kw)


class KautionGegenBkNachzahlungTest(KautionBkBasis):

    def setUp(self):
        super().setUp()
        self.verbuchte_v1()
        self.heute.return_value = DV

    def test_steuerfreie_bk_nachzahlung_wird_verrechnet(self):
        k = self.kaution(self.v2)
        nz = self.sollstellungen(self.v2)[0]                              # 180, steuerfrei
        v = self.verrechne_kaution(k, '180.00')
        nz.refresh_from_db()
        self.assertEqual((nz.ist_betrag, nz.status), (D('180.00'), 'ausgeglichen'))
        self.assertEqual((v.typ, v.betrag), ('verrechnung', D('-180.00')))
        self.assertEqual(ks.bestand_am(MietKaution.objects.get(pk=k.pk)), D('820.00'))

    def test_teilverrechnung_bk_nachzahlung(self):
        k = self.kaution(self.v2)
        self.verrechne_kaution(k, '100.00')
        nz = self.sollstellungen(self.v2)[0]
        nz.refresh_from_db()
        self.assertEqual(nz.ist_betrag, D('100.00'))

    def test_steuerpflichtige_bk_nachzahlung_ohne_schalter_409(self):
        k = self.kaution(self.v1)
        nz = self.sollstellungen(self.v1)[0]
        with self.assertRaises(ks.MietKautionKonflikt):
            vs.vorschau_verrechnung(k, D('238.00'), DV)
        with self.assertRaises(ks.MietKautionKonflikt):
            vs.erfasse_verrechnung(k, D('238.00'), DV, self.user, vorschau_hash='x', bestaetigt=True)
        nz.refresh_from_db()
        self.assertEqual(nz.ist_betrag, D('0.00'))
        self.assertFalse(MietKautionBewegung.objects.filter(kaution=k, typ='verrechnung').exists())

    def test_steuerpflichtige_bk_nachzahlung_mit_schalter_vorschau_ok(self):
        k = self.kaution(self.v1)
        with override_settings(MIET_KAUTION_VERRECHNUNG_UST_AKTIV=True):
            vor = vs.vorschau_verrechnung(k, D('238.00'), DV)
        self.assertIn('vorschau_hash', vor)
        self.assertTrue(any('Steuerpflichtiger Vertrag' in h for h in vor['hinweise']), vor['hinweise'])


class WarnungUnverrechneteGutschriftTest(KautionBkBasis):
    """(d) Warnung, wenn eine unverrechnete aktive BK-Gutschrift desselben Vertrags besteht, waehrend eine BK-Nachzahlung (auch aus der Vorversion) getilgt wird."""

    def setUp(self):
        super().setUp()
        # V2 (steuerfrei): V1 der Abrechnung Nachzahlung 180; Korrektur auf Erstattung = Gutschrift fuer V2 bei noch offener NZ der Vorversion
        self.v1abr = self.verbuchte_v1()
        self.heute.return_value = DV

    def _gutschrift_fuer_v2(self):
        v2 = self.geprueft_v2(self.v1abr, '1350.00', '256.50')           # V2: 180 -> 120,50: Differenz-Gutschrift 59,50 (NZ der Vorversion bleibt offen)
        self.verbuche(v2, D2)
        (gs,) = self.gutschriften(self.v2)
        self.assertEqual(gs.betrag, D('59.50'))
        return gs

    def test_warnung_in_vorschau_und_antwort(self):
        self._gutschrift_fuer_v2()
        k = self.kaution(self.v2)
        vor = vs.vorschau_verrechnung(k, D('100.00'), DV)
        self.assertEqual([w for w in vor['warnungen'] if w == vs.MSG_BK_GUTSCHRIFT_UNVERRECHNET.format(betrag='59,50 €')],
                         [vs.MSG_BK_GUTSCHRIFT_UNVERRECHNET.format(betrag='59,50 €')])
        self.assertIn('(59,50 €)', ' '.join(vor['warnungen']))
        self.assertNotIn('59.50', ' '.join(vor['warnungen']))

    def test_warnung_ist_kein_blocker(self):
        self._gutschrift_fuer_v2()
        k = self.kaution(self.v2)
        v = self.verrechne_kaution(k, '100.00')
        self.assertEqual(v.typ, 'verrechnung')
        self.assertIn('59,50 €', ' '.join(vs.vorschau_verrechnung(MietKaution.objects.get(pk=k.pk), D('10.00'), DV)['warnungen']))

    def test_keine_warnung_ohne_gutschrift(self):
        k = self.kaution(self.v2)
        vor = vs.vorschau_verrechnung(k, D('100.00'), DV)
        self.assertEqual([w for w in vor['warnungen'] if 'Gutschrift' in w], [])

    def test_keine_warnung_wenn_gutschrift_verrechnet(self):
        gs = self._gutschrift_fuer_v2()
        from apps.buchhaltung.models import MietZahlung
        from django.db.models import QuerySet
        QuerySet(MietZahlung).filter(pk=gs.pk).update(betrag_zugeordnet=gs.betrag)        # als vollstaendig verrechnet markiert
        k = self.kaution(self.v2)
        vor = vs.vorschau_verrechnung(k, D('100.00'), DV)
        self.assertEqual([w for w in vor['warnungen'] if 'Gutschrift' in w], [])

    def test_keine_warnung_wenn_ziel_keine_bk_nachzahlung_ist(self):
        """Die Warnung betrifft nur BK-Nachzahlungen als Ziel der Verrechnung."""
        self._gutschrift_fuer_v2()
        k = self.kaution(self.v2)
        offene = self.sollstellungen(self.v2)

        class _Miete:
            typ = 'miete'

        self.assertNotEqual(vs._bk_gutschrift_warnung(k, [(offene[0], D('1.00'))]), [])
        self.assertEqual(vs._bk_gutschrift_warnung(k, [(_Miete(), D('1.00'))]), [])

    def test_warnung_aus_vorversion_nachzahlung(self):
        """Die Nachzahlung stammt aus Version 1 (Vorversion ersetzt), die Gutschrift aus Version 2 - die Warnung greift trotzdem."""
        self._gutschrift_fuer_v2()
        k = self.kaution(self.v2)
        ersetzt = self.sollstellungen(self.v2)
        self.assertEqual(len(ersetzt), 1)
        vor = vs.vorschau_verrechnung(k, D('50.00'), DV, sollstellungs_ids=[ersetzt[0].pk])
        self.assertIn('(59,50 €)', ' '.join(vor['warnungen']))
        self.assertNotIn('59.50', ' '.join(vor['warnungen']))
