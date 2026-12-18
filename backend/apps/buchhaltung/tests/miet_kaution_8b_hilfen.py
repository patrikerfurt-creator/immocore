"""Gemeinsame Helfer der Mietkaution-Tests Stufe 4f-8b. Kein eigener Testlauf (Name ohne test_-Praefix).

``Kaution8bBasis``: Kaution mit Anlagekonto 18100, Abrechnungs-/Verrechnungs-Helfer. Die Matrix Versteuerungsmethode x Steuerpflicht hat nur
DREI erreichbare Zellen, weil ein nicht umsatzsteuerpflichtiges Objekt immer die Ist-Methode hat
(``buchungsmethode_des_objekts``): ``Kaution8bBasis`` (Soll, steuerpflichtig), ``Kaution8bIstPflichtig`` (Ist, steuerpflichtig) und
``Kaution8bSteuerfrei`` (Ist, steuerfrei, Vertrag ohne USt-Option).
"""
from datetime import date

from apps.buchhaltung.models import MietKaution, MietKautionBewegung
from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services import miet_kaution_split_service as split
from apps.buchhaltung.services import miet_kaution_verrechnung_service as vs
from apps.buchhaltung.services import miet_kaution_zins_service as zs
from apps.buchhaltung.tests.miet_basis import D
from apps.buchhaltung.tests.miet_kaution_hilfen import KautionBasis

APRIL, MAI, JUNI = date(2027, 4, 1), date(2027, 5, 1), date(2027, 6, 1)
SEPT = date(2027, 9, 1)


class Kaution8bBasis(KautionBasis):
    PFLICHTIG = True
    VERSTEUERUNG = 'soll'
    OPTION = True

    def setUp(self):
        super().setUp()
        self.objekt.umsatzsteuer_pflichtig = self.PFLICHTIG
        self.objekt.versteuerung = self.VERSTEUERUNG
        self.objekt.save(update_fields=['umsatzsteuer_pflichtig', 'versteuerung'])
        if not self.OPTION:
            self.mv = self.neuer_vertrag(option=False)
        self.bank18100 = self.konto('18100')

    # --- Kaution ------------------------------------------------------------------------------
    def kaution_mit_anlage(self, soll='3000.00', mv=None, raten=None, **kw):
        return self.neue_kaution(soll, mv=mv, raten=raten, anlage_bank_sachkonto=self.bank18100, **kw)

    def abrechnung(self, kaution):
        return ks.wechsle_phase(kaution, 'abrechnung', self.user)

    # --- Zins / Rueckzahlung --------------------------------------------------------------------
    def zins(self, kaution, betrag='12.34', datum=JUNI, **kw):
        kw.setdefault('bank_sachkonto', self.bank18100)
        kw.setdefault('ohne_kontoumsatz_grund', 'Zinsgutschrift laut Kontoauszug')
        return ks.erfasse_zins(kaution, D(betrag), datum, self.user, **kw)

    def rueckzahlung(self, kaution, betrag, datum=SEPT, **kw):
        kw.setdefault('bank_sachkonto', self.bank18100)
        kw.setdefault('ohne_kontoumsatz_grund', 'Ueberweisung quittiert')
        return ks.erfasse_rueckzahlung(kaution, D(betrag), datum, self.user, **kw)

    # --- Verrechnung ----------------------------------------------------------------------------
    def verrechne(self, kaution, betrag, datum=JUNI, sollstellungs_ids=None, **kw):
        vor = vs.vorschau_verrechnung(kaution, D(betrag), datum, sollstellungs_ids=sollstellungs_ids)
        kw.setdefault('bestaetigt', True)
        return vs.erfasse_verrechnung(
            kaution, D(betrag), datum, self.user, vorschau_hash=vor['vorschau_hash'], sollstellungs_ids=sollstellungs_ids, **kw,
        )

    # --- Zinsverteilung -------------------------------------------------------------------------
    def zins_verteilung(self, ku, von, bis, **kw):
        vor = zs.vorschau_zins_verteilung(ku, von, bis, **{k: v for k, v in kw.items() if k in ('kaution_ids', 'bank_sachkonto', 'kapest_info')})
        kw.setdefault('bestaetigt', True)
        kw.setdefault('vorschau_hash', vor['vorschau_hash'])
        return zs.erfasse_zins_verteilung(ku, von, bis, self.user, **kw)

    # --- Split ----------------------------------------------------------------------------------
    def teile(self, kaution, ku, kaution_betrag, **kw):
        vor = split.vorschau_split(kaution, ku, D(kaution_betrag), sollstellungs_ids=kw.get('sollstellungs_ids'))
        kw.setdefault('vorschau_hash', vor['vorschau_hash'])
        return split.erfasse_split(kaution, ku, D(kaution_betrag), self.user, **kw)

    def bewegungen(self, kaution, typ=None):
        qs = MietKautionBewegung.objects.filter(kaution=kaution)
        return qs.filter(typ=typ) if typ else qs

    def bestand_db(self, kaution):
        return ks.bestand_am(MietKaution.objects.get(pk=kaution.pk))


class Kaution8bSteuerfrei(Kaution8bBasis):
    PFLICHTIG = False
    OPTION = False


class Kaution8bIstPflichtig(Kaution8bBasis):
    VERSTEUERUNG = 'ist'
