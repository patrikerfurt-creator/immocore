"""
USt-Voranmeldung ZH/SEV (Stufe 5a-2b) — ZAHLUNGSWEG ANS FINANZAMT. FINANZWIRKSAM.

Eine Bankbewegung (``Kontoumsatz``) wird als Zahlung ans bzw. Erstattung vom Finanzamt zu einem
Voranmeldungszeitraum gebucht. Der offene Posten haengt am ZEITRAUM (``offener_betrag`` in
``ust_voranmeldung_verbuchen_service``): Zahllast minus Summe der aktiven Finanzamt-Zahlungen.

* ``verbuche_finanzamt_zahlung``    Bankbewegung -> Buchung (BA 046) + ``UStFinanzamtZahlung``; Kontoumsatz 'verbucht'.
* ``storniere_finanzamt_zahlung``   Gegenbuchung (BA 098) zum ORIGINAL-Datum, Zahlung 'storniert', Kontoumsatz wieder frei.
* ``aktive_zahlungen``              aktive Zahlungen eines Zeitraums (Hinweis beim Storno der Voranmeldung).

Vorzeichen (Projektkonvention der Kontoumsaetze, siehe ``ebanking_buchungs_service``): Eingang = ``betrag > 0``
(Soll Bank / Haben Gegenkonto), Ausgang = ``betrag < 0`` (Soll Gegenkonto / Haben Bank).
``UStFinanzamtZahlung.betrag``: positiv = Zahlung ans Finanzamt (Bankausgang), negativ = Erstattung (Bankeingang).

Buchungssaetze (Buchungsdatum = Datum des Kontoumsatzes, festgeschrieben, ``steuer_kz=''``, BA 046 UST-FA):

* Zahlung (offen > 0, Bankausgang):   Soll 1780 / Haben Bank (18xxx).
* Erstattung (offen < 0, Bankeingang): Soll Bank (18xxx) / Haben 1780.

Die Buchung traegt bewusst KEIN ``ust_voranmeldung``: sie beruehrt weder 1776 noch 1576, ist also keine Verrechnungs-
buchung der Voranmeldung und von der Zeitraumsperre (E5) nicht betroffen. Gegen generischen Storno/PUT/DELETE ist sie
ueber ``pruefe_buchung_nicht_ust_finanzamt_zahlung`` geschuetzt (nur ueber diesen Weg stornieren).

Voraussetzungen (jede Verletzung: ``ValidationError`` -> 400; ``UStVoranmeldungKonflikt`` -> 409, kein Teilzustand):
ZH/SEV-Objekt; zum Zeitraum existiert eine AKTIVE (verbuchte) Voranmeldung; der Kontoumsatz gehoert zum Objekt, ist
noch offen (unter Zeilensperre geprueft) und kein Nullbetrag; die Richtung passt zum Vorzeichen des offenen Betrags;
``|Betrag| <= |offener Betrag|`` (Teilzahlung erlaubt). Saeumnis-/Verspaetungszuschlaege werden NICHT auf 1780 gebucht
(separat buchen). Wirtschaftsjahr des Kontoumsatz-Datums offen; Bank-Sachkonto und 1780 strikt in diesem
Wirtschaftsjahr (fehlt eines: harter Fehler, nichts wird angelegt).

Jahreswechsel (E10): Zahlt man eine Q4-Voranmeldung im Januar, liegt die Buchung im neuen Wirtschaftsjahr, waehrend
die Verrechnung (1776/1780) im alten steht. Es gibt keinen Sachkonten-Saldovortrag, 1780 ist je Wirtschaftsjahr daher
nicht ausgeglichen; massgeblich ist der offene Posten je Zeitraum.

Sperrreihenfolge: Objektzeile (wie bei der Voranmeldung) -> Kontoumsatz -> Finanzamt-Zahlung. Die Objektzeile
serialisiert insbesondere parallele Zahlungen zum selben Zeitraum (Obergrenze des offenen Betrags).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services import ust_voranmeldung_verbuchen_service as va_service
from apps.buchhaltung.services.ust_voranmeldung_verbuchen_service import UStVoranmeldungKonflikt

D = Decimal
_NULL = D('0.00')

BA_FINANZAMT = '046'            # UST-FA
BA_STORNO = '098'               # STO
KONTO_FINANZAMT = va_service.KONTO_FINANZAMT        # 1780

# Kontoumsatz-Status, in denen ein Umsatz noch gebucht werden darf (wie bei der Mietzahlung).
KONTOUMSATZ_OFFEN = ('importiert', 'erkannt', 'vorschlag', 'unklar')

MSG_ZUSCHLAEGE = (
    'Säumnis- und Verspätungszuschläge werden nicht auf das Verrechnungskonto Finanzamt (1780) gebucht — '
    'diese bitte separat buchen (z. B. als Aufwand auf einem Sachkonto).'
)


# ---------------------------------------------------------------------------
# Hilfen (eine Aufgabe je Funktion)
# ---------------------------------------------------------------------------

def _zeitraum_text(von: date, bis: date) -> str:
    return f'{von:%d.%m.%Y}–{bis:%d.%m.%Y}'


def aktive_zahlungen(objekt_id, zeitraum_von: date, zeitraum_bis: date) -> list:
    """Aktive Finanzamt-Zahlungen des Objekts zum Zeitraum (neueste zuerst)."""
    from apps.buchhaltung.models import UStFinanzamtZahlung

    return list(
        UStFinanzamtZahlung.objects.filter(
            objekt_id=objekt_id, zeitraum_von=zeitraum_von, zeitraum_bis=zeitraum_bis, status='aktiv',
        ).order_by('-datum', '-erstellt_am')
    )


def _pruefe_objekt_typ(objekt) -> None:
    if objekt.objekt_typ not in ss_service.MIETOBJEKT_TYPEN:
        raise ValidationError(
            f'„{objekt.bezeichnung}“ ist kein Miet-Objekt (ZH/SEV) — eine Zahlung ans Finanzamt wird dort nicht gebucht.'
        )


def _aktive_voranmeldung(objekt, zeitraum_von: date):
    """Die verbuchte Voranmeldung des Objekts mit diesem Zeitraumbeginn; sonst ``ValidationError``."""
    from apps.buchhaltung.models import UStVoranmeldung

    va = (
        UStVoranmeldung.objects.filter(objekt=objekt, zeitraum_von=zeitraum_von, status='verbucht')
        .order_by('-erstellt_am').first()
    )
    if va is not None:
        return va
    if UStVoranmeldung.objects.filter(objekt=objekt, zeitraum_von=zeitraum_von, status='storniert').exists():
        raise ValidationError(
            f'Die Voranmeldung zum Zeitraum ab {zeitraum_von:%d.%m.%Y} ist storniert — '
            'zuerst neu verbuchen (Berichtigung), dann die Zahlung buchen.'
        )
    raise ValidationError(
        f'Zum Zeitraum ab {zeitraum_von:%d.%m.%Y} gibt es keine verbuchte Voranmeldung des Objekts.'
    )


def _sperre_kontoumsatz(kontoumsatz_id):
    from apps.buchhaltung.models import Kontoumsatz

    return Kontoumsatz.objects.select_for_update().get(pk=kontoumsatz_id)


def _pruefe_kontoumsatz(ku, objekt) -> None:
    """Kontoumsatz unter Sperre: zum Objekt gehoerig, offen, ohne aktive Finanzamt-Zahlung, kein Nullbetrag."""
    from apps.buchhaltung.models import UStFinanzamtZahlung

    if ku.status == 'verbucht' or UStFinanzamtZahlung.objects.filter(kontoumsatz=ku, status='aktiv').exists():
        raise UStVoranmeldungKonflikt('Dieser Kontoumsatz ist bereits verbucht.')
    if ku.status not in KONTOUMSATZ_OFFEN:
        raise ValidationError(
            f'Der Kontoumsatz hat den Status „{ku.get_status_display()}“ und kann nicht als '
            'Zahlung ans Finanzamt gebucht werden.'
        )
    if ku.objekt_id is None or ku.objekt_id != objekt.pk:
        raise ValidationError('Der Kontoumsatz gehört nicht zum Objekt der Voranmeldung.')
    if ku.betrag == 0:
        raise ValidationError('Der Kontoumsatz hat den Betrag 0 — es gibt nichts zu buchen.')


def _zahlungsbetrag(ku, offen: Decimal) -> Decimal:
    """Betrag mit Vorzeichen der Finanzamt-Zahlung (positiv = Zahlung) nach Richtungs- und Obergrenzenpruefung."""
    if offen == 0:
        raise ValidationError('Zu dieser Voranmeldung ist nichts mehr offen.')
    signiert = -ku.betrag          # Bankausgang (betrag < 0) = Zahlung ans Finanzamt = positiv
    if offen > 0 and signiert < 0:
        raise ValidationError(
            f'Falsche Richtung: die Voranmeldung hat eine offene Zahllast von {offen} € — '
            'sie wird mit einem Bankausgang beglichen, nicht mit einem Eingang.'
        )
    if offen < 0 and signiert > 0:
        raise ValidationError(
            f'Falsche Richtung: die Voranmeldung hat eine offene Erstattung von {-offen} € — '
            'sie wird mit einem Bankeingang gebucht, nicht mit einem Ausgang.'
        )
    if abs(signiert) > abs(offen):
        raise ValidationError(
            f'Der Betrag ({abs(signiert)} €) übersteigt den offenen Betrag ({abs(offen)} €). ' + MSG_ZUSCHLAEGE
        )
    return signiert


def _konten(objekt, ku):
    """(Wirtschaftsjahr, Bank-Sachkonto, Konto 1780) — WJ offen, Konten strikt in diesem WJ, sonst harter Fehler."""
    from apps.buchhaltung.services.ebanking_buchungs_service import _ermittle_bank_sachkonto

    wj = va_service._offenes_wirtschaftsjahr(objekt, ku.buchungsdatum)
    bank = _ermittle_bank_sachkonto(ku)
    if bank is None or bank.wirtschaftsjahr_id != wj.pk:
        raise ValidationError(
            f'Kein Bank-Sachkonto (18xxx) im Wirtschaftsjahr {wj.jahr} des Umsatzdatums gefunden.'
        )
    finanzamt = va_service._konto(wj, KONTO_FINANZAMT, 'Verrechnungskonto Finanzamt (USt)')
    return wj, bank, finanzamt


def _legt_buchung_an(objekt, ku, wj, user, betrag: Decimal, soll, haben, text: str, ba):
    from apps.buchhaltung.models import Buchung

    return Buchung.objects.create(
        objekt=objekt, buchungsart=ba, betrag=betrag, soll_konto=soll, haben_konto=haben,
        belegnr=f'UFA-{ku.buchungsdatum:%Y%m%d}-{str(ku.pk)[:8].upper()}'[:50],
        buchungsdatum=ku.buchungsdatum, belegdatum=ku.buchungsdatum, buchungstext=text,
        verwendungszweck=ku.verwendungszweck, wirtschaftsjahr=wj, wirtschaftsjahr_nr=wj.jahr,
        status='festgeschrieben', erstellt_von=user, steuer_kz='', ust_satz=None,
    )


def _setze_kontoumsatz_verbucht(ku, buchung, user) -> None:
    ku.status = 'verbucht'
    ku.buchung = buchung
    ku.verbucht_am = timezone.now()
    ku.verbucht_von = user
    ku.save(update_fields=['status', 'buchung', 'verbucht_am', 'verbucht_von'])


# ---------------------------------------------------------------------------
# Verbuchen
# ---------------------------------------------------------------------------

@transaction.atomic
def verbuche_finanzamt_zahlung(kontoumsatz, objekt, zeitraum_von: date, user):
    """Bucht ``kontoumsatz`` als Zahlung ans (Bankausgang) bzw. Erstattung vom (Bankeingang) Finanzamt zum Zeitraum.

    ``zeitraum_von`` = Beginn des Voranmeldungszeitraums (eindeutig, da sich aktive Voranmeldungen nicht ueberschneiden).
    Voraussetzungen und Buchungssaetze siehe Modul-Docstring. Rueckgabe: die angelegte ``UStFinanzamtZahlung``.
    Jede Verletzung hinterlaesst nichts; ein bereits verbuchter Kontoumsatz: ``UStVoranmeldungKonflikt`` (409).
    """
    from apps.buchhaltung.models import UStFinanzamtZahlung

    _pruefe_objekt_typ(objekt)
    objekt = va_service._sperre_objekt(objekt.pk)
    ku = _sperre_kontoumsatz(kontoumsatz.pk)
    _pruefe_kontoumsatz(ku, objekt)
    va = _aktive_voranmeldung(objekt, zeitraum_von)
    betrag = _zahlungsbetrag(ku, va_service.offener_betrag(va))
    wj, bank, finanzamt = _konten(objekt, ku)
    ba = va_service._buchungsart(BA_FINANZAMT)

    zeitraum = _zeitraum_text(va.zeitraum_von, va.zeitraum_bis)
    if betrag > 0:
        soll, haben, text = finanzamt, bank, f'USt-Zahlung ans Finanzamt (Voranmeldung {zeitraum})'
    else:
        soll, haben, text = bank, finanzamt, f'USt-Erstattung vom Finanzamt (Voranmeldung {zeitraum})'
    buchung = _legt_buchung_an(objekt, ku, wj, user, abs(betrag), soll, haben, text, ba)
    zahlung = UStFinanzamtZahlung.objects.create(
        objekt=objekt, zeitraum_von=va.zeitraum_von, zeitraum_bis=va.zeitraum_bis, kontoumsatz=ku, buchung=buchung,
        betrag=betrag, datum=ku.buchungsdatum, status='aktiv', erstellt_von=user,
    )
    _setze_kontoumsatz_verbucht(ku, buchung, user)
    return zahlung


# ---------------------------------------------------------------------------
# Storno
# ---------------------------------------------------------------------------

def _pruefe_grund(grund) -> str:
    grund = grund.strip() if isinstance(grund, str) else ''
    if not grund:
        raise ValidationError('Für das Storno ist eine Begründung erforderlich.')
    return grund


def _frische_zahlung(zahlung):
    """Sperrt Objektzeile, Kontoumsatz und Zahlung (in dieser Reihenfolge) und liest die Zahlung neu."""
    from apps.buchhaltung.models import UStFinanzamtZahlung

    va_service._sperre_objekt(zahlung.objekt_id)
    ku = _sperre_kontoumsatz(zahlung.kontoumsatz_id)
    frisch = (
        UStFinanzamtZahlung.objects.select_for_update(of=('self',))
        .select_related('objekt', 'buchung__soll_konto', 'buchung__haben_konto').get(pk=zahlung.pk)
    )
    return frisch, ku


def _legt_gegenbuchung_an(zahlung, user):
    """Gegenbuchung (BA 098) zum ORIGINAL-Datum: WJ muss offen sein, Konten strikt in diesem WJ."""
    from apps.buchhaltung.models import Buchung

    orig = zahlung.buchung
    wj = va_service._offenes_wirtschaftsjahr(zahlung.objekt, orig.buchungsdatum)

    def spiegel(konto):
        return va_service._konto(wj, konto.kontonummer, konto.kontoname)

    return Buchung.objects.create(
        objekt=zahlung.objekt, buchungsart=va_service._buchungsart(BA_STORNO), betrag=orig.betrag,
        soll_konto=spiegel(orig.haben_konto), haben_konto=spiegel(orig.soll_konto),
        belegnr=orig.belegnr, buchungsdatum=orig.buchungsdatum, belegdatum=orig.buchungsdatum,
        buchungstext=f'Storno: {orig.buchungstext}', wirtschaftsjahr=wj, wirtschaftsjahr_nr=wj.jahr,
        status='festgeschrieben', erstellt_von=user, storno_von=orig, steuer_kz='', ust_satz=None,
    )


def _gib_kontoumsatz_frei(ku, buchung_id) -> None:
    """Kontoumsatz faellt auf offen/erkannt zurueck (nicht 'storniert'), damit er neu zugeordnet werden kann."""
    from apps.buchhaltung.services.miet_zahlung_service import _offener_status

    if ku.status == 'verbucht' and ku.buchung_id == buchung_id:
        ku.status = _offener_status(ku)
        ku.buchung = None
        ku.verbucht_am = None
        ku.verbucht_von = None
        ku.save(update_fields=['status', 'buchung', 'verbucht_am', 'verbucht_von'])


@transaction.atomic
def storniere_finanzamt_zahlung(zahlung, user, grund: str):
    """Storniert eine aktive Finanzamt-Zahlung: Gegenbuchung (BA 098) zum Originaldatum, Kontoumsatz wieder buchbar.

    ``grund`` ist Pflicht. Das Wirtschaftsjahr des Originaldatums muss offen sein, die Konten werden strikt in diesem
    Wirtschaftsjahr aufgeloest (sonst Fehler, nichts wird geschrieben). Bereits storniert: ``UStVoranmeldungKonflikt``
    (409). Der offene Betrag der Voranmeldung steigt um den Betrag der Zahlung. Rueckgabe: die stornierte Zahlung.
    """
    grund = _pruefe_grund(grund)
    z, ku = _frische_zahlung(zahlung)
    if z.status != 'aktiv':
        raise UStVoranmeldungKonflikt('Die Zahlung ist bereits storniert.')
    gegen = _legt_gegenbuchung_an(z, user)
    z.status = 'storniert'
    z.storno_buchung = gegen
    z.storniert_von = user
    z.storniert_am = timezone.now()
    z.storno_grund = grund
    z.save(update_fields=['status', 'storno_buchung', 'storniert_von', 'storniert_am', 'storno_grund'])
    _gib_kontoumsatz_frei(ku, z.buchung_id)
    return z
