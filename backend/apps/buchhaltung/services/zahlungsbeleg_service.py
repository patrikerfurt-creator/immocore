"""Belegnummernkreis der Mietzahlungen: ``MZ-JJJJ-NNNNNN`` (je Objekt und Jahr fortlaufend)."""
from django.db import transaction

BELEGNR_PRAEFIX = 'MZ'
_LFD_STELLEN = 6


def zahlungsbeleg_praefix(jahr: int) -> str:
    return f'{BELEGNR_PRAEFIX}-{int(jahr)}-'


@transaction.atomic
def naechste_zahlungsbelegnr(objekt, jahr: int) -> str:
    """Vergibt die naechste freie Belegnummer ``MZ-JJJJ-NNNNNN`` fuer (Objekt, Jahr).

    Unique-sicher ohne Zaehlermodell: die Objektzeile wird per ``select_for_update(no_key=True)`` (FOR NO KEY UPDATE: serialisiert die Nummernvergabe, blockiert aber keine FK-Inserts) gesperrt;
    die Sperre haelt bis zum Ende der umgebenden Transaktion. Der Aufrufer muss die Kopfbuchung
    mit dieser Nummer deshalb in DERSELBEN Transaktion anlegen (der Zahlungs-Service laeuft
    komplett in ``transaction.atomic``). Basis ist die hoechste bereits vergebene Nummer an
    Buchungen des Objekts (Storno-Gegenbuchungen uebernehmen die Nummer des Originals).
    """
    from django.db.models import Max
    from apps.buchhaltung.models import Buchung
    from apps.objekte.models import Objekt

    Objekt.objects.select_for_update(no_key=True).get(pk=objekt.pk)
    praefix = zahlungsbeleg_praefix(jahr)
    hoechste = Buchung.objects.filter(
        objekt_id=objekt.pk, belegnr__startswith=praefix,
    ).aggregate(m=Max('belegnr'))['m']
    lfd = 1
    if hoechste:
        try:
            lfd = int(hoechste[len(praefix):]) + 1
        except ValueError:
            lfd = Buchung.objects.filter(objekt_id=objekt.pk, belegnr__startswith=praefix).count() + 1
    return f'{praefix}{lfd:0{_LFD_STELLEN}d}'
