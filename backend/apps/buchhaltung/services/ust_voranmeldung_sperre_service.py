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
* ``pruefe_buchung_nicht_vorsteuer_ausgleich``  dasselbe fuer die Berichtigungsbuchungen eines Vorsteuer-Jahresausgleichs
                                          (Stufe 5c-4b): nur ueber den Jahresausgleich stornieren.
* ``pruefe_kein_aktiver_ausgleich``       Guard der Buchungspfade einer 'anteilig'-Rechnung (Freigabe, Skonto-Zahlung, Freigabe-Storno):
                                          im Jahr eines verbuchten Jahresausgleichs (Objekt, Jahr) gesperrt (Stufe 5c-4b).
* ``pruefe_vorsteuerbuchung_nicht_im_ausgleichsjahr``  zweites Netz in ``Buchung.save`` (Neuanlage) fuer denselben Fall.
* ``pruefe_manuelle_buchung_nicht_auf_vorsteuerkonto``  F9 (Stufe 5b-2): die manuelle Journalbuchung bebucht 1576 in
                                          ZH/SEV weder im Soll noch im Haben (nur Eingangsrechnungen mit Vorsteuer).
                                          ``pruefe_buchung_nicht_ust_verrechnung`` ruft die vier Guards (die vier Aufrufstellen
                                          in ``BuchungViewSet`` bleiben damit unveraendert).
* ``pruefe_manuelle_buchung_nicht_auf_ust_verrechnungskonten``  F9 + Sperre 1780: wie oben, zusaetzlich das
                                          Finanzamt-Verrechnungskonto 1780 (nur ueber Voranmeldung und Finanzamt-Zahlung).
                                          Das ist die Pruefung, die der manuelle Pfad (Serializer, neu_buchen) aufruft.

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
# Finanzamt-Verrechnungskonto; Gegenstueck zu ust_voranmeldung_verbuchen_service.KONTO_FINANZAMT (hier bewusst ohne
# schweren Import dupliziert, ein Test haelt beide gleich).
KONTO_FINANZAMT = '1780'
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
MSG_BUCHUNG_VORSTEUER_AUSGLEICH = (
    'Berichtigungsbuchung eines Vorsteuer-Jahresausgleichs (§ 15 Abs. 4 UStG); nur über den Jahresausgleich stornieren '
    '(Ausgleich stornieren, danach neu verbuchen).'
)
MSG_MANUELL_1576_GESPERRT = (
    '1576 wird nur über Eingangsrechnungen mit Vorsteuer bebucht — in Zinshaus-/SEV-Objekten nicht über die '
    'manuelle Journalbuchung.'
)
MSG_MANUELL_1780_GESPERRT = (
    'Das USt-Verrechnungskonto 1780 wird nur über die USt-Voranmeldung und die Zahlung/Erstattung ans Finanzamt '
    '(E-Banking: „USt-Zahlung/Erstattung Finanzamt“) bebucht; manuelle Buchungen sind hier nicht möglich.'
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


def pruefe_buchung_nicht_vorsteuer_ausgleich(buchung) -> None:
    """Lehnt die Berichtigungsbuchungen eines Vorsteuer-Jahresausgleichs ab (Stufe 5c-4b): beide Beine des Ausgleichs und deren
    Storno-Gegenbuchungen tragen ``vorsteuer_ausgleich`` (und nie ``eingangsrechnung``).

    Gilt fuer generischen Storno, neu_buchen, PUT/PATCH/DELETE; stornieren geht nur ueber ``storniere_ausgleich``. Die Storno-Services
    selbst buchen ueber ``Buchung.objects.create`` und rufen diesen Guard nicht auf."""
    if getattr(buchung, 'vorsteuer_ausgleich_id', None):
        raise ValidationError(MSG_BUCHUNG_VORSTEUER_AUSGLEICH)


def pruefe_buchung_nicht_ust_verrechnung(buchung) -> None:
    """Alle Guards: Verrechnungsbuchung einer Voranmeldung, Buchung einer Finanzamt-Zahlung, Buchung einer Eingangsrechnung,
    Berichtigungsbuchung eines Vorsteuer-Jahresausgleichs, Buchung einer Mietkaution (Stufe 4f-8a)."""
    pruefe_buchung_nicht_ust_voranmeldung(buchung)
    pruefe_buchung_nicht_ust_finanzamt_zahlung(buchung)
    pruefe_buchung_nicht_eingangsrechnung(buchung)
    pruefe_buchung_nicht_vorsteuer_ausgleich(buchung)
    # Stufe 4f-8a: Buchungen einer Mietkaution (Konto 1650) nur ueber die Mietkaution bearbeiten/stornieren.
    from apps.buchhaltung.services.miet_kaution_sperre_service import pruefe_buchung_nicht_miet_kaution
    pruefe_buchung_nicht_miet_kaution(buchung)


def pruefe_kein_aktiver_ausgleich(objekt_id, datum, was: str) -> None:
    """Wirft ``ValidationError`` (REST 400), wenn fuer (Objekt, Jahr von ``datum``) ein VERBUCHTER Vorsteuer-Jahresausgleich existiert.

    Gemeinsamer Guard der Buchungspfade einer Rechnung mit ``vorsteuer_kz='anteilig'`` (Stufe 5c-4b): Freigabe, Zahlung mit Skonto und
    Storno der Freigabe wuerden sonst Vorsteuer in ein bereits ausgeglichenes Jahr buchen. ``was`` benennt den Vorgang fuer die
    Meldung. Der Aufrufer ruft ihn NUR fuer 'anteilig' auf; ohne verbuchten Ausgleich (Normalfall) aendert sich nichts."""
    from apps.buchhaltung.models import VorsteuerAusgleich

    if objekt_id is None or datum is None:
        return
    ausgleich = VorsteuerAusgleich.objects.filter(objekt_id=objekt_id, jahr=datum.year, status='verbucht').first()
    if ausgleich is None:
        return
    raise ValidationError(
        f'{was} ist nicht möglich: Für {ausgleich.jahr} ist ein Vorsteuer-Jahresausgleich verbucht und das Buchungsdatum '
        f'{datum:%d.%m.%Y} liegt in diesem Jahr. Weg: Ausgleich {ausgleich.jahr} stornieren → Vorgang durchführen → '
        f'Ausgleich {ausgleich.jahr} neu verbuchen.'
    )


def pruefe_vorsteuerbuchung_nicht_im_ausgleichsjahr(buchung) -> None:
    """Zweites Netz (Stufe 5c-4b), aufgerufen aus ``Buchung.save`` bei NEUANLAGE und aus ``BuchungQuerySet.bulk_create``: eine Vorsteuer-Buchung einer 'anteilig'-Rechnung
    (``steuer_kz='vorsteuer'``, ``eingangsrechnung`` gesetzt, kein ``vorsteuer_ausgleich``) im Jahr eines verbuchten Jahresausgleichs
    wird abgelehnt.

    Der Service-Guard (``pruefe_kein_aktiver_ausgleich`` in Freigabe/Zahlung/Storno) ist der primaere Schutz. BEKANNTE LUECKE: bei
    Quote 0 gibt es kein 1576-Bein, also keine Buchung, die dieses Netz fassen koennte — dort schuetzt nur der Service-Guard der
    Freigabe. Ohne Steuerschluessel 'vorsteuer' oder ohne Rechnung kehrt die Funktion sofort zurueck (keine Abfrage); fuer Vorsteuer-Buchungen
    einer Rechnung wird deren Kennzeichen gelesen (``buchung.eingangsrechnung``: bei den Services bereits geladen, sonst EINE Abfrage) und
    nur bei 'anteilig' der Ausgleich abgefragt — 'voll'/WEG verursachen also keine Ausgleichs-Abfrage."""
    if (buchung.steuer_kz or '') != 'vorsteuer' or buchung.eingangsrechnung_id is None:
        return
    if buchung.vorsteuer_ausgleich_id is not None or buchung.objekt_id is None or buchung.buchungsdatum is None:
        return
    # Das Kennzeichen kommt von der Rechnung, auf die die Buchung zeigt (bei der Freigabe ist es nur am uebergebenen Objekt gesetzt,
    # in der Datenbank steht bis zum Speichern am Ende der Freigabe noch der Entwurfswert).
    if buchung.eingangsrechnung.vorsteuer_kz != 'anteilig':
        return
    pruefe_kein_aktiver_ausgleich(buchung.objekt_id, buchung.buchungsdatum, 'Die Buchung der anteiligen Vorsteuer')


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


def pruefe_manuelle_buchung_nicht_auf_ust_verrechnungskonten(objekt, soll_konto, haben_konto) -> None:
    """Manuelle Journalbuchung in ZH/SEV-Objekten: weder 1576 (F9) noch 1780 im Soll oder Haben.

    1780 wird nur ueber die USt-Voranmeldung (Verbuchen/Storno) und die Finanzamt-Zahlung (inkl. E-Banking) bebucht;
    eine manuelle Buchung flosse weder in die Voranmeldungs-Auswertung noch in ``offener_betrag`` ein und verschoebe den
    1780-Saldo gegenueber Voranmeldungen/Zahlungen. Wie bei 1576 gilt die Sperre fuer alle Mietobjekt-Typen (ZH/SEV),
    unabhaengig von ``umsatzsteuer_pflichtig``; WEG-Objekte bleiben unberuehrt (Spec F8). Betrifft die Buchung beide
    Konten, enthaelt der ``ValidationError`` beide Meldungen (1576 zuerst).

    Die internen Services (Voranmeldung, Finanzamt-Zahlung, E-Banking, Rechnung) buchen ueber ``Buchung.objects.create``
    und rufen diese Pruefung nicht auf.
    """
    if objekt is None:
        return
    nummern = {k.kontonummer for k in (soll_konto, haben_konto) if k is not None}
    if not nummern & {KONTO_VORSTEUER, KONTO_FINANZAMT}:
        return
    from apps.buchhaltung.services.miet_sollstellung_service import MIETOBJEKT_TYPEN

    if objekt.objekt_typ not in MIETOBJEKT_TYPEN:
        return
    meldungen = []
    if KONTO_VORSTEUER in nummern:
        meldungen.append(MSG_MANUELL_1576_GESPERRT)
    if KONTO_FINANZAMT in nummern:
        meldungen.append(MSG_MANUELL_1780_GESPERRT)
    raise ValidationError(meldungen)
