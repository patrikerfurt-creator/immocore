"""Objektanlage-Wizard fuer ZH/SEV: Schritt 8 legt Mietvertraege an (Spec 9a).

Wird von ``ProzessViewSet.abschliessen`` innerhalb der Aktivierungs-Transaktion
aufgerufen (expliziter Service-Aufruf, keine Signals). Die Eingaben sind zuvor
von ``validators.pruefe_schritt8_mietvertraege`` geprueft; ``Mietvertrag.clean()``
(Gate F2) laeuft hier zusaetzlich als zweite Absicherung.
"""
from datetime import date
from decimal import Decimal

from django.utils import timezone

from apps.konten.services import personenkonto_fuer_mietvertrag_anlegen
from apps.personen.models import Mietstaffel, Mietvertrag

from ..validators import lese_datum, lese_dezimal

_STANDARD_UST_SATZ = Decimal('19.00')


def _betrag(wert, standard=Decimal('0')) -> Decimal:
    zahl = lese_dezimal(wert)
    return standard if zahl is None else zahl


def _status_fuer_ende(ende: date | None) -> str:
    """'beendet', wenn das Vertragsende vor dem heutigen (lokalen) Datum liegt, sonst 'aktiv'."""
    if ende is not None and ende < timezone.localdate():
        return 'beendet'
    return 'aktiv'


def _mietvertrag_anlegen(einheit, vdata: dict) -> Mietvertrag:
    """Legt einen Mietvertrag an (Nummernvergabe in ``save()``, Gate F2 ueber ``clean()``).

    Liegt ``ende`` in der Vergangenheit, wird der Vertrag direkt als 'beendet' angelegt.
    """
    option = vdata.get('umsatzsteuer_option', False) is True
    ende = lese_datum(vdata.get('ende'))
    vertrag = Mietvertrag(
        einheit=einheit,
        mieter_id=vdata['person_id'],
        beginn=lese_datum(vdata.get('beginn')),
        ende=ende,
        status=_status_fuer_ende(ende),
        kaltmiete=_betrag(vdata.get('kaltmiete')),
        nebenkosten_vorauszahlung=_betrag(vdata.get('nebenkosten_vorauszahlung')),
        kaution=_betrag(vdata.get('kaution')),
        umsatzsteuer_option=option,
        ust_satz=_betrag(vdata.get('ust_satz'), _STANDARD_UST_SATZ) if option else _STANDARD_UST_SATZ,
        vertragsabschluss=lese_datum(vdata.get('vertragsabschluss')),
        kuendigungsverzicht_bis=lese_datum(vdata.get('kuendigungsverzicht_bis')),
    )
    vertrag.clean()
    vertrag.save()
    return vertrag


def _staffeln_anlegen(vertrag: Mietvertrag, staffeln) -> None:
    Mietstaffel.objects.bulk_create([
        Mietstaffel(
            mietvertrag=vertrag,
            gueltig_ab=lese_datum(stufe.get('gueltig_ab')),
            kaltmiete=_betrag(stufe.get('kaltmiete')),
        )
        for stufe in (staffeln or [])
    ])


def mietvertraege_aus_wizard_anlegen(einheit_by_nr: dict, vertraege: list) -> list:
    """Legt je Schritt-8-Eintrag Mietvertrag, Staffeln und Mieterkonto an.

    ``einheit_by_nr`` bildet ``Einheit.einheit_nr`` auf die frisch angelegte Einheit
    ab. Muss in der Aktivierungs-Transaktion laufen; jeder Fehler (auch eine
    ``ValidationError`` aus ``clean()``) bricht sie ab. Liefert die Vertraege.
    """
    angelegt = []
    for vdata in vertraege:
        einheit = einheit_by_nr[vdata['einheit_nr']]
        vertrag = _mietvertrag_anlegen(einheit, vdata)
        _staffeln_anlegen(vertrag, vdata.get('staffeln'))
        personenkonto_fuer_mietvertrag_anlegen(vertrag)
        angelegt.append(vertrag)
    return angelegt
