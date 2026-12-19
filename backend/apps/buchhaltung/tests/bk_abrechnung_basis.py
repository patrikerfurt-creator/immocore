"""Gemeinsame Testbasis der BK-Abrechnung Mieter (Phase 6b-1). Kein eigener Testlauf (Name ohne test_-Praefix)."""
from datetime import date

from apps.buchhaltung.models import Buchung, MietBKAbrechnung
from apps.buchhaltung.services import bk_abrechnung_service as service
from apps.buchhaltung.tests.bk_basis import BKBasis, D, lege_vertrag
from apps.konten.models import Konto

VON, BIS = date(2027, 1, 1), date(2027, 12, 31)


def fest_felder(status):
    """Pflichtfelder fuer Status am Guard vorbei (Checks 6b/6c-1): verbucht/versendet/storniert/ersetzt brauchen ``verbucht_am``, verbucht/versendet das
    ``abrechnungsdatum``, storniert ``storniert_am``. Leeres Dict fuer entwurf/berechnet/geprueft."""
    from django.utils import timezone
    extra = {}
    if status in ('verbucht', 'versendet', 'storniert', 'ersetzt'):
        extra['verbucht_am'] = timezone.now()
    if status in ('verbucht', 'versendet'):
        extra['abrechnungsdatum'] = date(2028, 1, 15)
    if status == 'storniert':
        extra['storniert_am'] = timezone.now()
    return extra


def roh_abrechnungen():
    """Plain-QuerySet der Abrechnungsköpfe: ``update``/``delete`` ohne den GoBD-Guard des Managers (nur fuer Testaufbau, z. B. Status setzen)."""
    from django.db.models import QuerySet
    return QuerySet(MietBKAbrechnung)


class AbrBasis(BKBasis):
    """ZH-Objekt (Basis 6a: Kontenrahmen WJ 2027, zwei Wohnungen) plus Helfer fuer Abrechnungen und Kostenbuchungen."""

    def abrechnung(self, von=VON, bis=BIS, objekt=None):
        return service.lege_abrechnung_an(objekt or self.objekt, von, bis, self.user)

    def konto(self, nr, wj=None):
        return Konto.objects.get(wirtschaftsjahr=wj or self.wj, kontonummer=nr)

    def buche(self, konto_nr, betrag, datum, gutschrift=False, status='festgeschrieben', gegenkonto='15900', **kw):
        """Kostenbuchung: Soll Kostenkonto / Haben ``gegenkonto`` (``gutschrift``: Seiten vertauscht)."""
        kosten, gegen = self.konto(konto_nr), self.konto(gegenkonto)
        soll, haben = (gegen, kosten) if gutschrift else (kosten, gegen)
        return Buchung.objects.create(
            objekt=self.objekt, soll_konto=soll, haben_konto=haben, betrag=D(betrag), buchungsdatum=datum, status=status,
            wirtschaftsjahr=self.wj, wirtschaftsjahr_nr=self.wj.jahr, **kw,
        )

    def vertrag(self, einheit, beginn=date(2027, 1, 1), ende=None, **kw):
        if ende is not None:
            kw.setdefault('status', 'beendet')
        return lege_vertrag(einheit, beginn=beginn, ende=ende, name=kw.pop('name', f'Mieter {einheit.einheit_nr}'), **kw)

    @staticmethod
    def setze_status(abr, status):
        """Status direkt in der DB setzen (am Guard vorbei, auch am QuerySet-Guard des Kopfs); verbucht/versendet brauchen laut Constraint ``verbucht_am``."""
        from django.db.models import QuerySet
        from django.utils import timezone
        extra = {'verbucht_am': timezone.now(), 'abrechnungsdatum': date(2028, 1, 15)} if status in ('verbucht', 'versendet', 'storniert', 'ersetzt') else {}
        if status == 'storniert':
            extra['storniert_am'] = timezone.now()                    # 6c-1: ck_miet_bk_abr_storniert_am; verbucht/versendet brauchen das Abrechnungsdatum
        QuerySet(MietBKAbrechnung).filter(pk=abr.pk).update(status=status, **extra)
        abr.refresh_from_db()

    @staticmethod
    def codes(eintraege):
        return [e['code'] for e in eintraege]
