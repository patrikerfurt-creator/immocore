"""
Sperren rund um die verbuchte USt-Voranmeldung (Stufe 5a-2, Entscheidung E5: HARTE Sperre).

Zwei Aufgaben, bewusst ohne schwere Imports (``Buchung.save`` ruft diesen Service bei jeder Neuanlage):

* ``pruefe_ust_zeitraum_offen``           Neuanlage einer steuerrelevanten Buchung in einen per Voranmeldung
                                          abgeschlossenen Zeitraum desselben Objekts -> ``UStZeitraumGesperrt``.
* ``pruefe_buchung_nicht_ust_voranmeldung``  Verrechnungsbuchungen einer Voranmeldung sind gegen generischen Storno,
                                          neu_buchen, PUT/PATCH/DELETE geschuetzt (nur ueber die Voranmeldung stornieren).
* ``pruefe_buchung_nicht_ust_finanzamt_zahlung``  dasselbe fuer Buchungen einer Finanzamt-Zahlung (Stufe 5a-2b).
* ``pruefe_buchung_nicht_eingangsrechnung``  dasselbe fuer Buchungen einer Eingangsrechnung mit Vorsteuer (Stufe 5b-1b):
                                          nur ueber die Rechnung bearbeiten/stornieren.
* ``pruefe_manuelle_buchung_nicht_auf_vorsteuerkonto``  F9 (Stufe 5b-2): die manuelle Journalbuchung bebucht 1576 in
                                          ZH/SEV weder im Soll noch im Haben (nur Eingangsrechnungen mit Vorsteuer).
                                          ``pruefe_buchung_nicht_ust_verrechnung`` ruft alle drei Guards (die vier Aufrufstellen
                                          in ``BuchungViewSet`` bleiben damit unveraendert).

Steuerrelevant ist eine Buchung, wenn ihr ``steuer_kz`` ``ust_pflichtig`` oder ``ust_frei_4_12`` ist ODER eines ihrer
Sachkonto-Beine das Konto 1776 (Umsatzsteuer) bzw. 1576 (Vorsteuer) ist. ``nicht_steuerbar`` (Nebenforderungen ohne
1776-Bein) und Buchungen ohne Steuerbezug sind NICHT Teil der Sperre. Ausgenommen sind die Verrechnungsbuchungen der
Voranmeldung selbst (``ust_voranmeldung`` gesetzt). WEG-Objekte haben nie eine Voranmeldung und werden daher nie
gesperrt (Spec F8).

Die Sperre ist ein expliziter Aufruf aus ``Buchung.save`` (kein Django-Signal) und aus ``BuchungQuerySet.bulk_create``.
"""
from __future__ import annotations

from django.core.exceptions import ValidationError

KONTO_UST = '1776'
KONTO_VORSTEUER = '1576'
SPERR_KONTEN = (KONTO_UST, KONTO_VORSTEUER)
SPERR_STEUER_KZ = ('ust_pflichtig', 'ust_frei_4_12')

MSG_BUCHUNG_UST_VORANMELDUNG = (
    'Verrechnungsbuchung einer Umsatzsteuer-Voranmeldung; nur über die Voranmeldung stornieren.'
)
MSG_BUCHUNG_UST_FINANZAMT_ZAHLUNG = (
    'Buchung einer Zahlung/Erstattung zur Umsatzsteuer-Voranmeldung; nur über den Finanzamt-Zahlungsweg stornieren '
    '(E-Banking-Storno bzw. Finanzamt-Zahlung stornieren).'
)
MSG_BUCHUNG_EINGANGSRECHNUNG = (
    'Buchung gehört zu einer Eingangsrechnung mit Vorsteuer; nur über die Rechnung bearbeiten/stornieren.'
)
MSG_MANUELL_1576_GESPERRT = (
    '1576 wird nur über Eingangsrechnungen mit Vorsteuer bebucht — in Zinshaus-/SEV-Objekten nicht über die '
    'manuelle Journalbuchung.'
)


class UStZeitraumGesperrt(ValidationError):
    """Der Zeitraum ist per Umsatzsteuer-Voranmeldung abgeschlossen; die REST-Schicht meldet sie als 400."""


def meldung_zeitraum_gesperrt(va) -> str:
    return (
        f'Der Zeitraum {va.zeitraum_von:%d.%m.%Y}–{va.zeitraum_bis:%d.%m.%Y} ist per Umsatzsteuer-Voranmeldung '
        'abgeschlossen: Es darf nichts Steuerrelevantes (Steuerschlüssel „umsatzsteuerpflichtig“/„steuerfrei § 4 Nr. 12“ '
        f'oder Konto {KONTO_UST}/{KONTO_VORSTEUER}) in diesen Zeitraum gebucht werden. '
        'Zuerst die Voranmeldung stornieren, dann buchen, dann berichtigt neu verbuchen.'
    )


def aktive_voranmeldung(objekt_id, datum):
    """Die verbuchte (nicht stornierte) Voranmeldung des Objekts, deren Zeitraum ``datum`` enthaelt, sonst None."""
    from apps.buchhaltung.models import UStVoranmeldung

    return (
        UStVoranmeldung.objects
        .filter(objekt_id=objekt_id, status='verbucht', zeitraum_von__lte=datum, zeitraum_bis__gte=datum)
        .first()
    )


def ist_steuerrelevant(buchung) -> bool:
    """Steuerschluessel ust_pflichtig/ust_frei_4_12 oder ein Sachkonto-Bein 1776/1576."""
    if (buchung.steuer_kz or '') in SPERR_STEUER_KZ:
        return True
    konto_ids = [k for k in (buchung.soll_konto_id, buchung.haben_konto_id) if k is not None]
    if not konto_ids:
        return False
    from apps.konten.models import Konto

    return Konto.objects.filter(pk__in=konto_ids, kontonummer__in=SPERR_KONTEN).exists()


def pruefe_ust_zeitraum_offen(buchung) -> None:
    """Wirft ``UStZeitraumGesperrt``, wenn ``buchung`` (neu) in einen abgeschlossenen Voranmeldungszeitraum fiele.

    Eine Abfrage je Aufruf (Voranmeldung zum Objekt/Datum); nur wenn es eine gibt, wird die Buchung inhaltlich
    geprueft. Verrechnungsbuchungen der Voranmeldung (``ust_voranmeldung`` gesetzt) sind ausgenommen.
    """
    if buchung.ust_voranmeldung_id is not None:
        return
    if buchung.objekt_id is None or buchung.buchungsdatum is None:
        return
    va = aktive_voranmeldung(buchung.objekt_id, buchung.buchungsdatum)
    if va is None:
        return
    if ist_steuerrelevant(buchung):
        raise UStZeitraumGesperrt(meldung_zeitraum_gesperrt(va))


def pruefe_buchung_nicht_ust_voranmeldung(buchung) -> None:
    """Lehnt Verrechnungsbuchungen einer Voranmeldung ab (generischer Storno, neu_buchen, PUT/PATCH/DELETE)."""
    if getattr(buchung, 'ust_voranmeldung_id', None):
        raise ValidationError(MSG_BUCHUNG_UST_VORANMELDUNG)


def pruefe_buchung_nicht_ust_finanzamt_zahlung(buchung) -> None:
    """Lehnt Buchungen einer Finanzamt-Zahlung (Stufe 5a-2b) und deren Storno-Gegenbuchungen ab.

    Gilt fuer generischen Storno, neu_buchen, PUT/PATCH/DELETE; stornieren geht nur ueber den Finanzamt-Zahlungsweg.
    """
    from apps.buchhaltung.models import UStFinanzamtZahlung
    from django.db.models import Q

    if buchung.pk is None:
        return
    if UStFinanzamtZahlung.objects.filter(Q(buchung_id=buchung.pk) | Q(storno_buchung_id=buchung.pk)).exists():
        raise ValidationError(MSG_BUCHUNG_UST_FINANZAMT_ZAHLUNG)


def pruefe_buchung_nicht_eingangsrechnung(buchung) -> None:
    """Lehnt Buchungen einer Eingangsrechnung mit Vorsteuer ab (Stufe 5b-1b): Phase 1, Aufwand, Skonto, Storno-Gegenbuchungen.

    Gilt fuer generischen Storno, neu_buchen, PUT/PATCH/DELETE. Korrektur nur ueber die Rechnung (Freigabe-Storno bzw.
    Gutschrift). Die Bank-Buchungen (Phase 3, E-Banking) tragen ``eingangsrechnung`` nicht und bleiben unberuehrt.
    """
    if getattr(buchung, 'eingangsrechnung_id', None):
        raise ValidationError(MSG_BUCHUNG_EINGANGSRECHNUNG)


def pruefe_buchung_nicht_ust_verrechnung(buchung) -> None:
    """Alle Guards: Verrechnungsbuchung einer Voranmeldung, Buchung einer Finanzamt-Zahlung, Buchung einer Eingangsrechnung."""
    pruefe_buchung_nicht_ust_voranmeldung(buchung)
    pruefe_buchung_nicht_ust_finanzamt_zahlung(buchung)
    pruefe_buchung_nicht_eingangsrechnung(buchung)


def pruefe_manuelle_buchung_nicht_auf_vorsteuerkonto(objekt, soll_konto, haben_konto) -> None:
    """F9 (Stufe 5b-2): manuelle Journalbuchung darf in ZH/SEV-Objekten 1576 weder im Soll noch im Haben bebuchen.

    Aufgerufen NUR aus dem manuellen Pfad (``BuchungSerializer``/``BuchungViewSet.neu_buchen``); die internen Services
    (Rechnung freigeben/bezahlen/Storno, Voranmeldung) buchen ueber ``Buchung.objects.create`` und sind nicht betroffen.
    WEG-Objekte bleiben unberuehrt (1576 ist dort ein normales Sachkonto, Spec F8). ``objekt`` None -> keine Pruefung
    moeglich (das Modell verlangt ein Objekt).
    """
    if objekt is None:
        return
    konten = [k for k in (soll_konto, haben_konto) if k is not None and k.kontonummer == KONTO_VORSTEUER]
    if not konten:
        return
    from apps.buchhaltung.services.miet_sollstellung_service import MIETOBJEKT_TYPEN

    if objekt.objekt_typ in MIETOBJEKT_TYPEN:
        raise ValidationError(MSG_MANUELL_1576_GESPERRT)
