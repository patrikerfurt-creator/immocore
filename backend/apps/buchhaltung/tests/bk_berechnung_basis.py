"""Gemeinsame Testbasis der BK-Berechnung Mieter (Phase 6b-2). Kein eigener Testlauf (Name ohne test_-Praefix)."""
from datetime import date
from unittest import mock

from django.utils import timezone

from apps.buchhaltung.models import MietBKAbrechnung, MietSollstellung
from apps.buchhaltung.services import bk_berechnung_service as berechnung
from apps.buchhaltung.services import bk_stammdaten_service as stammdaten
from apps.buchhaltung.services.bk_kostenermittlung_service import ermittle_kostenpositionen
from apps.buchhaltung.services.miet_sollstellung_service import legt_miet_sollstellung_an
from apps.buchhaltung.tests.bk_abrechnung_basis import AbrBasis, BIS, D, VON
from apps.buchhaltung.tests.bk_basis import lege_einheit, setze_wert
from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
from apps.objekte.models import Objekt
from apps.personen.models import MietvertragPersonen

SERVICE = 'apps.buchhaltung.services.miet_sollstellung_service'
HEUTE = date(2027, 12, 15)


class BerechnungsBasis(AbrBasis):
    """ZH-Objekt (umsatzsteuerpflichtig, Soll) mit Kontenrahmen WJ 2027, Schluessel Flaeche (001) und MEA (010), vollstaendiger Vorbelegung."""
    STEUERPFLICHTIG = True

    def setUp(self):
        super().setUp()
        patcher = mock.patch(f'{SERVICE}._heute', return_value=HEUTE)
        patcher.start()
        self.addCleanup(patcher.stop)
        Objekt.objects.filter(pk=self.objekt.pk).update(umsatzsteuer_pflichtig=self.STEUERPFLICHTIG, versteuerung='soll')
        self.objekt.refresh_from_db()
        stammdaten.uebernehme_vorbelegung(self.objekt, self.user)

    # --- Aufbau -----------------------------------------------------------------------------------------------------------------------

    def abrechnung(self, von=VON, bis=BIS, objekt=None, kosten_ermittelt=True):
        """Neue Abrechnung. Bei Kostenquelle 'buchungen' verlangt das Berechnen eine Kostenermittlung (Hindernis ``kosten_nicht_ermittelt``): die Fixtures
        setzen daher den Kostenbasis-Hash auf den aktuellen Stand, als waere ``ermittle_kosten`` gelaufen (manuelle Positionen bleiben unberuehrt);
        ``kosten_ermittelt=False`` laesst ihn leer."""
        abr = super().abrechnung(von, bis, objekt)
        if kosten_ermittelt:
            self.markiere_kosten_ermittelt(abr)
        return abr

    @staticmethod
    def markiere_kosten_ermittelt(abr):
        stand = ermittle_kostenpositionen(abr.objekt, abr.zeitraum_von, abr.zeitraum_bis).kostenbasis_hash
        MietBKAbrechnung.objects.filter(pk=abr.pk).update(kostenbasis_hash=stand)
        abr.refresh_from_db()

    def vertrag_abr(self, einheit, beginn=VON, ende=None, personen=1, art='wohnraum', option=False, satz='19.00', alle=True, arten=(),
                    modell='abrechnung', nk='0.00', konto=True, **kw):
        """Abrechnungsfaehiger Vertrag: Umlagemodell, bestaetigte Art, Personenzahl ab Beginn, Mieterkonto."""
        vertrag = self.vertrag(
            einheit, beginn=beginn, ende=ende, bk_umlage_modell=modell, bk_alle_betrkv=alle, mietverhaeltnis_art=art,
            mietverhaeltnis_art_bestaetigt_am=timezone.now(), umsatzsteuer_option=option, ust_satz=D(satz),
            nebenkosten_vorauszahlung=D(nk), **kw,
        )
        if arten:
            vertrag.bk_kostenarten.set([self.art(c) for c in arten])
        if personen is not None:
            MietvertragPersonen.objects.create(vertrag=vertrag, gueltig_ab=beginn, anzahl=personen)
        if konto:
            personenkonto_fuer_mietvertrag_anlegen(vertrag)
        return vertrag

    def position(self, abr, netto, ust='0.00', schluessel='flaeche', code='hauswart', bezeichnung=None, konto='', quelle='manuell'):
        """Manuelle Kostenposition (Belegwerte netto + USt)."""
        from apps.buchhaltung.services import bk_abrechnung_service as service
        return service.lege_kostenposition_manuell_an(
            abr, self.art(code), konto, bezeichnung or f'{code} {schluessel}', netto, ust, schluessel, 'Test-Position aus der Fixture', quelle, self.user,
        )

    def einheit_mit_werten(self, nr, flaeche, mea, typ='Wohnung'):
        e = lege_einheit(self.objekt, nr, typ)
        setze_wert(self.vs_flaeche, e, D(flaeche))
        setze_wert(self.vs_mea, e, D(mea))
        return e

    def vorauszahlungen_stellen(self, vertrag, von_monat, bis_monat, jahr=2027):
        """Echte Sollstellungen (BA 016 aus ``nebenkosten_vorauszahlung``) fuer die Monate von..bis."""
        return [legt_miet_sollstellung_an(vertrag, date(jahr, m, 1), self.user) for m in range(von_monat, bis_monat + 1)]

    # --- Auswertung -------------------------------------------------------------------------------------------------------------------

    def rechne(self, abr):
        return berechnung.berechne_ergebnis(abr)

    @staticmethod
    def mieter_von(ergebnis, vertrag):
        return next(m for m in ergebnis.mieter if m.mietvertrag.pk == vertrag.pk)

    def berechne(self, abr):
        berechnung.berechne(abr, self.user)
        abr.refresh_from_db()
        return abr

    def gespeichert(self, abr, vertrag):
        return abr.mieterabrechnungen.get(mietvertrag=vertrag)

    @staticmethod
    def setze_sollstellung_storniert(sollstellung):
        MietSollstellung.objects.filter(pk=sollstellung.pk).update(storniert_am=timezone.now())

    @staticmethod
    def hindernis_codes(eintraege):
        return [e['code'] for e in eintraege if e['schwere'] == 'hindernis']
