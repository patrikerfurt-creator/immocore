"""
Storno der Freigabe einer Eingangsrechnung mit Vorsteuer (Stufe 5b-1b). FINANZWIRKSAM.

Nur fuer Rechnungen mit Vorsteuerabzug (``vorsteuer_kz`` 'voll' oder 'anteilig', ZH/SEV mit Umsatzsteuer), solange sie UNBEZAHLT
sind. Bei 'anteilig' (Stufe 5c-2) gilt dasselbe: die Gegenbuchungen spiegeln die BETRAEGE DER ORIGINALBUCHUNGEN (kein Neurechnen
mit der Quote). Fuer '' (Altbestand,
WEG, Objekte ohne Steuer) und 'nicht' gibt es bewusst KEINEN Storno-Service (Regel F8: unveraenderter Bestand); ihre
Korrektur laeuft wie bisher.

* ``storniere_rechnung_freigabe``  Gegenbuchungen ALLER Phase-1-Beine (Netto-Buchung + je Steuersatz ein 1576-Bein) zum
                                   ORIGINALDATUM (F7), Kreditor-OP 'storniert', Rechnung 'storniert' — atomar.

Regeln
------
* Grund ist Pflicht (Protokoll: ``Verarbeitungslog`` und Buchungstext der Gegenbuchungen).
* Gegenbuchungen: Beine vertauscht, gleiche Betraege, ``storno_von`` = Original, ``eingangsrechnung`` gesetzt, Steuerschluessel
  und Satz vom Original uebernommen (das 1576-Gegenbein saldiert Kz 66 der Voranmeldung), Buchungsart 098 (STO).
  Die Originale werden — wie beim generischen Storno — auf 'storniert' gesetzt (Journal, Kostenstellen, Kontoauszug blenden
  Storno-Paare beidseitig aus; die USt-Auswertung zaehlt beide und saldiert ueber die Gegenbuchung).
* Konten STRIKT im Wirtschaftsjahr des Originaldatums; das Wirtschaftsjahr muss offen sein, sonst harter Fehler (nichts
  angelegt). Fehlt ein Konto in diesem Wirtschaftsjahr, ebenso.
* Liegt das Originaldatum in einem per USt-Voranmeldung verbuchten Zeitraum, ist der Storno gesperrt (E5): erst die
  Voranmeldung stornieren/berichtigen. Die Zeitraumsperre in ``Buchung.save`` bleibt als zweite Sicherung bestehen.
* Bezahlte Rechnungen (auch Teilzahlung, Ausbuchung, Vortrag) werden NICHT storniert: Korrektur dann per Gutschrift.
* Bereits storniert -> ``RechnungStornoKonflikt`` (REST 409).

Fehlermeldungen sind einfache Strings (``ValidationError(str)``), damit die View ``exc.message`` ausgeben kann.
"""
from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.rechnungen.services.vorsteuer_service import hat_vorsteuerabzug

BA_STORNO = '098'   # STO

MSG_KEIN_SERVICE = (
    'Kein Storno-Service für diese Rechnung (nur Rechnungen mit Vorsteuerabzug werden hier storniert); '
    'WEG-/Altbestand bleibt unverändert.'
)
MSG_BEZAHLT = (
    'Die Rechnung ist bereits bezahlt (oder ausgeglichen) — ein Storno ist nicht mehr möglich. '
    'Die Korrektur erfolgt per Gutschrift.'
)


class RechnungStornoKonflikt(ValidationError):
    """Zustandskonflikt (Rechnung ist bereits storniert): REST 409."""


def _pruefe_grund(grund) -> str:
    grund = grund.strip() if isinstance(grund, str) else ''
    if not grund:
        raise ValidationError('Für das Storno ist eine Begründung erforderlich.')
    return grund


def _sperre_objekt(objekt_id) -> None:
    """Objektzeile sperren (FOR NO KEY UPDATE) — dieselbe Sperre in derselben Reihenfolge (Objekt, dann Rechnung) wie
    ``verbuche_ausgleich``, die Voranmeldung und die Schluessel. Damit sieht ``_pruefe_kein_jahresausgleich`` einen parallel
    verbuchten Ausgleich (Stufe 5c-4b); gilt fuer 'voll' und 'anteilig' gleichermassen, an den Buchungen aendert sich nichts."""
    from apps.objekte.models import Objekt

    Objekt.objects.select_for_update(no_key=True).get(pk=objekt_id)


def _frische_rechnung(rechnung):
    """Rechnung unter Zeilensperre neu lesen (nur die Rechnungszeile wird gesperrt; die Objektzeile sperrt der Aufrufer vorher)."""
    from apps.rechnungen.models import Rechnung

    return (
        Rechnung.objects.select_for_update(of=('self',))
        .select_related('objekt', 'kreditor', 'op_buchung')
        .get(pk=rechnung.pk)
    )


def _pruefe_stornierbar(rechnung) -> None:
    """Zustandspruefungen in fester Reihenfolge (Konflikt, Art der Rechnung, Zahlungsstand, Status)."""
    if rechnung.status == 'storniert':
        raise RechnungStornoKonflikt('Die Rechnung ist bereits storniert.')
    if not hat_vorsteuerabzug(rechnung.vorsteuer_kz):
        raise ValidationError(MSG_KEIN_SERVICE)
    if rechnung.status in ('bezahlt', 'teilbezahlt') or rechnung.aufwand_buchung_id:
        raise ValidationError(MSG_BEZAHLT)
    if rechnung.status != 'freigegeben' or not rechnung.op_buchung_id:
        raise ValidationError(
            f'Rechnung im Status „{rechnung.get_status_display()}“ kann nicht storniert werden '
            '(nur freigegebene, unbezahlte Rechnungen).'
        )


def _pruefe_kein_jahresausgleich(rechnung) -> None:
    """Jahresausgleich der Vorsteuer-Quote (Stufe 5c-4b): der Storno der Freigabe einer 'anteilig'-Rechnung ist gesperrt, wenn das
    Freigabejahr (Datum der OP-Buchung) einen VERBUCHTEN Jahresausgleich hat. Weg: Ausgleich stornieren, Rechnung stornieren, Ausgleich
    neu verbuchen. Fuer 'voll' und alle anderen Rechnungen aendert sich nichts."""
    if rechnung.vorsteuer_kz != 'anteilig' or rechnung.op_buchung_id is None:
        return
    from apps.buchhaltung.services.ust_voranmeldung_sperre_service import pruefe_kein_aktiver_ausgleich

    pruefe_kein_aktiver_ausgleich(
        rechnung.objekt_id, rechnung.op_buchung.buchungsdatum, 'Der Storno der Freigabe einer Rechnung mit „Vorsteuer anteilig“',
    )


def _pruefe_op(rechnung):
    """Der Kreditor-OP muss unberuehrt offen sein (nichts bezahlt, ausgebucht, vorgetragen); liefert ihn zurueck."""
    from apps.buchhaltung.models import KreditorOP

    op = KreditorOP.objects.select_for_update().filter(rechnung=rechnung).first()
    if op is None:
        raise ValidationError('Zur Rechnung gibt es keinen Kreditor-OP — Storno nicht möglich.')
    if op.status in ('bezahlt', 'teilbezahlt', 'ausgebucht') or op.zahlung_buchung_id:
        raise ValidationError(MSG_BEZAHLT)
    if op.status != 'offen' or op.betrag_offen != op.betrag_ursprung:
        raise ValidationError(
            f'OP-{op.op_nummer} ist nicht unberührt offen (Status „{op.get_status_display()}“) — Storno nicht möglich.'
        )
    if op.vortrag_wj_id:
        raise ValidationError(
            f'OP-{op.op_nummer} wurde ins Folgejahr vorgetragen — Storno nicht möglich '
            '(Vortragsbuchungen bestehen); Korrektur per Gutschrift.'
        )
    return op


def _phase1_beine(rechnung) -> list:
    """Alle Buchungen der Rechnung — sie muessen genau die Phase-1-Beine sein (gleiche Belegnummer wie die OP-Buchung).

    Gibt es weitere (Aufwand, Zahlung, Skonto, Storno), liegt schon ein Folgevorgang vor: Fehler.
    """
    from apps.buchhaltung.models import Buchung

    alle = list(
        Buchung.objects.filter(eingangsrechnung=rechnung)
        .select_related('soll_konto', 'haben_konto').order_by('erstellt_am', 'id')
    )
    beleg = rechnung.op_buchung.belegnr
    beine = [b for b in alle if b.storno_von_id is None and b.status == 'festgeschrieben' and b.belegnr == beleg]
    if not beine or len(beine) != len(alle) or rechnung.op_buchung_id not in {b.id for b in beine}:
        raise ValidationError(
            'Zur Rechnung existieren bereits weitere Buchungen (Zahlung, Skonto oder Storno) — Storno nicht möglich.'
        )
    return beine


def _offenes_wirtschaftsjahr(objekt, datum):
    from apps.objekte.models import Wirtschaftsjahr

    wj = Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=datum.year).first()
    if wj is None:
        raise ValidationError(f'Für das Objekt existiert kein Wirtschaftsjahr {datum.year} (Buchungsdatum {datum:%d.%m.%Y}).')
    if wj.status != 'offen':
        raise ValidationError(
            f'Das Wirtschaftsjahr {datum.year} ist abgeschlossen — in dieses Jahr kann nicht gebucht werden '
            f'(Buchungsdatum {datum:%d.%m.%Y}). Der Storno wird zum Originaldatum gebucht.'
        )
    return wj


def _konto_im_wj(wj, konto):
    """Das gleichnamige Konto STRIKT im Wirtschaftsjahr ``wj``; fehlt es, harter Fehler (nichts wird angelegt)."""
    from apps.konten.models import Konto

    gefunden = Konto.objects.filter(wirtschaftsjahr=wj, kontonummer=konto.kontonummer).first()
    if gefunden is None:
        raise ValidationError(
            f'Konto {konto.kontonummer} ist im Wirtschaftsjahr {wj.jahr} nicht angelegt — Storno nicht möglich. '
            'Bitte den Kontenrahmen ergänzen.'
        )
    return gefunden


def _pruefe_ust_zeitraum(rechnung, beine) -> None:
    """Steuerrelevante Beine (1576) in einem per Voranmeldung verbuchten Zeitraum: Storno gesperrt (E5), lesbare Meldung."""
    from apps.buchhaltung.services.ust_voranmeldung_sperre_service import (
        UStZeitraumGesperrt, aktive_voranmeldung, ist_steuerrelevant,
    )

    for bein in beine:
        va = aktive_voranmeldung(rechnung.objekt_id, bein.buchungsdatum)
        if va is not None and ist_steuerrelevant(bein):
            raise UStZeitraumGesperrt(
                f'Die Rechnung kann nicht storniert werden: Ihre Vorsteuer wurde am {bein.buchungsdatum:%d.%m.%Y} gebucht, '
                f'der Zeitraum {va.zeitraum_von:%d.%m.%Y}–{va.zeitraum_bis:%d.%m.%Y} ist per Umsatzsteuer-Voranmeldung '
                'abgeschlossen. Zuerst die Voranmeldung stornieren (bzw. berichtigen), dann die Rechnung stornieren.'
            )


def _buchungsart_storno():
    from apps.buchhaltung.models import Buchungsart

    ba = Buchungsart.objects.filter(nr=BA_STORNO).first()
    if ba is None:
        raise ValidationError(f'Buchungsart {BA_STORNO} fehlt (Datenmigration nicht gelaufen?).')
    return ba


def _lege_gegenbuchung_an(rechnung, original, wj, konto_soll, konto_haben, ba, grund: str, user):
    from apps.buchhaltung.models import Buchung

    return Buchung.objects.create(
        objekt=rechnung.objekt,
        buchungsart=ba,
        betrag=original.betrag,
        soll_konto=konto_soll,
        haben_konto=konto_haben,
        buchungsdatum=original.buchungsdatum,
        belegdatum=original.belegdatum,
        belegnr=original.belegnr,
        beleg_referenz=original.beleg_referenz,
        buchungstext=f'Storno: {original.buchungstext} — {grund[:120]}',
        wirtschaftsjahr=wj,
        wirtschaftsjahr_nr=wj.jahr,
        status='festgeschrieben',
        erstellt_von=user,
        storno_von=original,
        eingangsrechnung=rechnung,
        steuer_kz=original.steuer_kz,
        ust_satz=original.ust_satz,
    )


@transaction.atomic
def storniere_rechnung_freigabe(rechnung, grund, user):
    """Storniert die Freigabe einer unbezahlten Rechnung mit Vorsteuerabzug ('voll' oder 'anteilig').

    Ablauf (alles in EINER Transaktion; jeder Fehler hinterlaesst nichts):
      1. Grund Pflicht; Objektzeile sperren, dann Rechnung unter Zeilensperre frisch lesen.
      2. Zustandspruefungen (bereits storniert -> ``RechnungStornoKonflikt``; ohne Vorsteuerabzug / bezahlt / falscher Status ->
         ``ValidationError``), Kreditor-OP unberuehrt offen, nur Phase-1-Beine vorhanden.
      3. Je Bein: Wirtschaftsjahr des ORIGINALDATUMS offen, Konten strikt in diesem Wirtschaftsjahr, Zeitraum nicht per
         Voranmeldung verbucht (sonst ``UStZeitraumGesperrt``).
      4. Gegenbuchungen anlegen, Originale 'storniert', OP 'storniert' (betrag_offen 0), Rechnung 'storniert', Protokoll.

    Rueckgabe: die Liste der Gegenbuchungen (Netto-Gegenbuchung zuerst). ``rechnung`` wird aktualisiert.
    """
    from apps.rechnungen.models import Verarbeitungslog

    grund = _pruefe_grund(grund)
    _sperre_objekt(rechnung.objekt_id)                    # VOR der Rechnungszeile: Reihenfolge Objekt -> Rechnung (Jahresausgleich-Race)
    frisch = _frische_rechnung(rechnung)
    _pruefe_stornierbar(frisch)
    _pruefe_kein_jahresausgleich(frisch)
    op = _pruefe_op(frisch)
    beine = _phase1_beine(frisch)
    _pruefe_ust_zeitraum(frisch, beine)
    ba = _buchungsart_storno()

    # Alles pruefen, BEVOR irgendetwas angelegt wird (Wirtschaftsjahr offen, Konten vorhanden).
    plan = []
    for bein in beine:
        wj = _offenes_wirtschaftsjahr(frisch.objekt, bein.buchungsdatum)
        plan.append((bein, wj, _konto_im_wj(wj, bein.haben_konto), _konto_im_wj(wj, bein.soll_konto)))

    gegenbuchungen = [
        _lege_gegenbuchung_an(frisch, bein, wj, konto_soll, konto_haben, ba, grund, user)
        for bein, wj, konto_soll, konto_haben in plan
    ]
    for bein in beine:
        bein.status = 'storniert'
        bein.save(update_fields=['status'])

    op.status = 'storniert'
    op.betrag_offen = Decimal('0.00')
    op.save(update_fields=['status', 'betrag_offen'])

    frisch.status = 'storniert'
    frisch.save(update_fields=['status'])
    Verarbeitungslog.objects.create(
        rechnung=frisch, aktion='Freigabe storniert', status='storniert',
        details=f'Storno durch {getattr(user, "get_full_name", lambda: "")() or user}: {grund}',
    )
    rechnung.refresh_from_db()
    return gegenbuchungen
