"""Gemeinsame Testbasis von Korrektur-Version, Differenzverbuchung und Storno der BK-Abrechnung (Phase 6c-3). Kein eigener Testlauf (Name ohne test_-Praefix).

Aufbau wie ``VerbuchenBasis`` (V1-Vertrag steuerpflichtig 19 %, V2-Vertrag steuerfrei; Zeitraum 2027, 'heute' = 15.01.2028, beide Schalter EIN). Die Zahlen (Design G6):

* Version 1 (``szenario()``): Kosten 1400 netto / 266 USt, Altsystem-VZ 1200 + 228 -> Vertrag 1: 200 / 38 / 238; Vertrag 2 (steuerfrei, Kosten brutto 1666, Altsystem 1486): 180.
* Korrektur ``kosten_netto='1500.00', kosten_ust='285.00'``: Vertrag 1 300 / 57 / 357 (Differenz 100 / 19 / 119), Vertrag 2 299 (Differenz 119).
* Korrektur ``'1350.00', '256.50'``: Vertrag 1 150 / 28,50 / 178,50 (Differenz -50 / -9,50 / -59,50), Vertrag 2 (1606,50 - 1486 =) 120,50.
"""
from datetime import date

from apps.buchhaltung.models import Buchung, MietBKAbrechnung, MietSollstellung, MietZahlung
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.tests.bk_abrechnung_basis import D
from apps.buchhaltung.tests.bk_verbuchen_basis import VerbuchenBasis

D1 = date(2028, 1, 15)             # Abrechnungsdatum (und 'heute' der Basis)
D2 = date(2028, 2, 1)             # spaeteres 'heute' fuer Korrektur/Storno


class KorrekturBasis(VerbuchenBasis):

    def verbuchte_v1(self, kosten_netto='1400.00', kosten_ust='266.00', datum=D1, **kw):
        """Version 1 berechnet, geprueft und verbucht (zum ``datum``); gibt die frisch gelesene Abrechnung zurueck."""
        abr = self.szenario(kosten_netto, kosten_ust, **kw)
        self.verbuche(abr, datum)
        abr.refresh_from_db()
        return abr

    def korrekturentwurf(self, v1, kosten_netto, kosten_ust):
        """Neue Version zu ``v1`` mit ausgetauschten Kosten (die kopierten Positionen werden durch eine neue ersetzt); Status danach 'entwurf'."""
        v2 = service.neue_version(v1, self.user)
        for p in list(v2.kostenpositionen.all()):
            service.loesche_kostenposition(v2, p.pk)
        self.halb(v2, kosten_netto, kosten_ust)
        v2.refresh_from_db()
        return v2

    def geprueft_v2(self, v1, kosten_netto, kosten_ust):
        """Korrekturversion berechnet und geprueft (bereit zum Verbuchen)."""
        v2 = self.korrekturentwurf(v1, kosten_netto, kosten_ust)
        self.berechne(v2)
        return self.pruefe(v2)

    def verbuchte_v2(self, v1, kosten_netto='1500.00', kosten_ust='285.00', datum=D1):
        v2 = self.geprueft_v2(v1, kosten_netto, kosten_ust)
        self.verbuche(v2, datum)
        v2.refresh_from_db()
        return v2

    # --- Auswertung -------------------------------------------------------------------------------------------------------------------

    def alle_zeilen(self, vertrag):
        """Alle Hauptbuch-Zeilen des Personenkontos in Buchungsreihenfolge (Sollstellungs- und Zahlungsbuchungen)."""
        return [self.zeile(b) for b in Buchung.objects.filter(personenkonto=vertrag.personenkonto).select_related('soll_konto', 'haben_konto', 'buchungsart')
                .order_by('erstellt_am', 'id')]

    def konten_summen(self, vertrag):
        """``{Konto: Haben minus Soll}`` ueber alle Buchungen des Personenkontos ('PK' = Personenkonto-Bein); nach Storno muss alles 0 sein."""
        summen = {}
        for b in Buchung.objects.filter(personenkonto=vertrag.personenkonto).select_related('soll_konto', 'haben_konto'):
            summen[self.seite(b.haben_konto)] = summen.get(self.seite(b.haben_konto), D('0')) + b.betrag
            summen[self.seite(b.soll_konto)] = summen.get(self.seite(b.soll_konto), D('0')) - b.betrag
        return summen

    def sollstellungen(self, vertrag, aktiv=True):
        qs = MietSollstellung.objects.filter(mietvertrag=vertrag, typ='bk_abrechnung').order_by('erstellt_am', 'id')
        return list(qs.filter(storniert_am__isnull=True) if aktiv else qs)

    def gutschriften(self, vertrag, aktiv=True):
        qs = MietZahlung.objects.filter(mietvertrag=vertrag, quelle='bk_erstattung').order_by('erstellt_am', 'id')
        return list(qs.filter(status='aktiv') if aktiv else qs)

    @staticmethod
    def status(abr):
        return MietBKAbrechnung.objects.get(pk=abr.pk).status

    def zahl_ss(self, ss, datum=D2):
        """Zahlung auf die BK-Sollstellung ``ss`` (Bank an Personenkonto) ueber den Standardweg."""
        from apps.buchhaltung.services.miet_zahlung_service import erfasse_miet_zahlung
        return erfasse_miet_zahlung(ss.personenkonto, self.bank(), ss.summe_brutto, datum, self.user, sollstellungs_ids=[ss.pk])

