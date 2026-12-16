"""
OP-Buchung Phase 2 & 3 – Zahlungslauf und Bankabgang/eingang (§28 WEG).

Normale Rechnung:
  Phase 2: Buchung 1: Soll Aufwandskonto (55xxx) / Haben 15900   → Aufwand realisieren
           Buchung 2: Soll Kreditorenkonto (70xxx) / Haben 13600  → Verbindlichkeit ausgleichen
  Phase 3: Buchung:   Soll 13600 / Haben Bank (18xxx)             → Bankabgang

Gutschrift (ist_gutschrift=True):
  Phase 2: Buchung 1: Soll 15900 / Haben Aufwandskonto (55xxx)   → Aufwand reduzieren
           Buchung 2: Soll 13600 / Haben Kreditorenkonto (70xxx)  → Forderung ausgleichen
  Phase 3: Buchung:   Soll Bank (18xxx) / Haben 13600             → Bankeingang

Vorsteuer ZH/SEV (Stufe 5b-1a), NUR bei ``vorsteuer_kz='voll'`` (Vorsteuer wurde schon bei der Freigabe auf 1576 gebucht,
15900 und 70xxx enthalten dort den Nettobetrag bzw. Brutto):
  Phase 2: Aufwand wird NETTO gebucht (Soll Aufwand / Haben 15900, je Split netto = split.betrag - split.ust_betrag),
           Kreditor Soll 70xxx / Haben 13600 über BRUTTO (abzüglich Skonto).
  Skonto:  geteilt (F5, §17 UStG): Soll 70xxx skonto_netto / Haben 15900 UND Soll 70xxx skonto_ust / Haben 1576
           (steuer_kz 'vorsteuer', ust_satz), Buchungsdatum = Zahlungsdatum; der Aufwand sinkt um den Netto-Skonto.
  Alle diese Buchungen tragen ``eingangsrechnung``. Phase 3 bleibt unverändert (brutto bzw. Zahlbetrag).
Für '' und 'nicht' (Altbestand, WEG, Objekte ohne Steuer) bleibt die Logik BYTE-GLEICH (Regel F8).

Vorsteuer anteilig (Stufe 5c-2), ``vorsteuer_kz='anteilig'``: derselbe Ablauf wie bei 'voll', nur rechnet die Aufwandsseite mit
BRUTTO minus ABZIEHBARER Vorsteuer (Snapshot je Position, ``Position.vst``) statt mit dem Nettobetrag; der nicht abziehbare
Anteil der USt bleibt im Aufwand. Skonto (§ 17 UStG): Brutto-Skonto und USt-Anteil je Position wie bei 'voll'
(``verteile_skonto``); korrigiert wird nur die abziehbare Vorsteuer ``ROUND_UP(skonto_ust x Quote)`` (höchstens der abgezogene
Betrag): Soll 70xxx / Haben 1576. Der Rest des Brutto-Skontos (Skonto minus Vorsteuerkorrektur) mindert den Aufwand
(Soll 70xxx / Haben 15900). Die Quote ist der Snapshot der Freigabe, keine Neuberechnung.
"""
from decimal import Decimal
from datetime import date
from django.core.exceptions import ValidationError
from django.db import transaction

from apps.buchhaltung.models import Buchung, KreditorOP
from apps.konten.models import Konto
from apps.rechnungen.konstanten import (
    KONTO_SCHWEBENDE_ER,
    KONTO_ZAHLUNGSAUSGANG,
)
from apps.rechnungen.services.vorsteuer_service import (
    KZ_ANTEILIG,
    STEUER_KZ_VORSTEUER,
    finde_konto_vorsteuer,
    hat_vorsteuerabzug,
    positionen_der_rechnung,
    skonto_vorsteuer_anteilig,
    ust_je_satz,
    verteile_skonto,
    vorsteuer_je_satz,
)


def _naechste_belegnr(buchungsdatum: date) -> str:
    prefix = f"KR-{buchungsdatum.year}-"
    last = (
        Buchung.objects.filter(belegnr__startswith=prefix)
        .order_by("-belegnr")
        .values_list("belegnr", flat=True)
        .first()
    )
    try:
        lfd = int(last.rsplit("-", 1)[-1]) + 1 if last else 1
    except (ValueError, AttributeError):
        lfd = 1
    return f"{prefix}{lfd:05d}"


def skonto_anwendbar(rechnung, zahlungsdatum: date) -> bool:
    """Skonto greift nur, wenn ein Skontobetrag + Frist gesetzt sind und
    innerhalb der Frist gezahlt wird (Spec 7.2)."""
    return (
        rechnung.skonto_betrag is not None
        and rechnung.skonto_faellig_bis is not None
        and zahlungsdatum <= rechnung.skonto_faellig_bis
    )


def effektiver_zahlbetrag(rechnung) -> Decimal:
    """Tatsächlich abfließender Betrag: Brutto minus genutztes Skonto."""
    if rechnung.skonto_genutzt and rechnung.skonto_betrag:
        return rechnung.betrag_brutto - rechnung.skonto_betrag
    return rechnung.betrag_brutto


@transaction.atomic
@transaction.atomic
def buche_aufwand_aus_schwebe(rechnung, buchungsdatum: date, gebucht_von):
    """
    Bucht NUR die Aufwandsseite (Phase 2 / Buchung 1) aus dem Schwebekonto:

        normale Rechnung: Soll Aufwandskonto / Haben 15900
        Gutschrift:       Soll 15900         / Haben Aufwandskonto

    Für Rechnungen, deren Kreditorverbindlichkeit bereits auf anderem Weg
    ausgeglichen wurde — etwa wenn ein Bankumsatz im E-Banking direkt gegen das
    Kreditorkonto gebucht wird. `_versuche_op_ausgleich()` schließt dort den OP
    und setzt die Rechnung auf 'bezahlt', realisiert den Aufwand aber nicht;
    ohne diesen Nachtrag bliebe der Betrag dauerhaft auf 15900 stehen und das
    kontierte Aufwandskonto leer.

    Idempotent über `rechnung.aufwand_buchung`. Gibt die Buchung zurück (bei
    Splits die erste) oder None, wenn nichts zu tun war.

    Bei ``vorsteuer_kz='voll'`` (Stufe 5b-1a) wird der Aufwand NETTO gebucht (je Split split.betrag - split.ust_betrag),
    weil die Vorsteuer bei der Freigabe schon auf 1576 liegt; die Buchungen tragen ``eingangsrechnung``. Bei 'anteilig'
    (Stufe 5c-2) ist es brutto minus die bei der Freigabe festgehaltene abziehbare Vorsteuer (je Split bzw. gesamt).
    """
    from apps.konten.services import konto_im_jahr

    if not rechnung.aufwandskonto_id or rechnung.aufwand_buchung_id:
        return None

    konto_15900 = (
        Konto.objects.select_related('wirtschaftsjahr').filter(
            wirtschaftsjahr__objekt_id=rechnung.objekt_id,
            kontonummer=KONTO_SCHWEBENDE_ER,
            wirtschaftsjahr__jahr=buchungsdatum.year,
        ).first()
        or Konto.objects.select_related('wirtschaftsjahr').filter(
            wirtschaftsjahr__objekt_id=rechnung.objekt_id,
            kontonummer=KONTO_SCHWEBENDE_ER,
        ).order_by('-wirtschaftsjahr__jahr').first()
    )
    if not konto_15900:
        raise ValidationError(f"Konto {KONTO_SCHWEBENDE_ER} nicht im Objekt angelegt.")

    wj = konto_15900.wirtschaftsjahr
    jahr = buchungsdatum.year
    ist_gutschrift = getattr(rechnung, 'ist_gutschrift', False)
    belegnr = _naechste_belegnr(buchungsdatum)
    ref = rechnung.rechnungsnummer or str(rechnung.id)
    text = (
        f"{'Gutschrift' if ist_gutschrift else 'Aufwand'} "
        f"{rechnung.rechnungsnummer or rechnung.dateiname} / "
        f"{rechnung.kreditor.name if rechnung.kreditor else 'Lieferant'} "
        f"— Auflösung 15900"
    )

    mit_vorsteuer = hat_vorsteuerabzug(rechnung.vorsteuer_kz)

    def _buche(konto_aufwand, betrag, zusatz=''):
        return Buchung.objects.create(
            objekt=rechnung.objekt,
            soll_konto=konto_15900 if ist_gutschrift else konto_aufwand,
            haben_konto=konto_aufwand if ist_gutschrift else konto_15900,
            betrag=betrag,
            buchungsdatum=buchungsdatum,
            buchungstext=(text + zusatz)[:255],
            belegnr=belegnr,
            beleg_referenz=ref,
            wirtschaftsjahr=wj,
            wirtschaftsjahr_nr=wj.jahr if wj else jahr,
            status='festgeschrieben',
            erstellt_von=gebucht_von,
            eingangsrechnung=rechnung if mit_vorsteuer else None,
        )

    splits = list(rechnung.splits.select_related('aufwandskonto').all())
    erste = None
    if mit_vorsteuer:
        # Aufwandsseite = brutto - abziehbare Vorsteuer je Position (voll: USt, anteilig: Snapshot) -> bei 'voll' der Nettobetrag.
        positionen = positionen_der_rechnung(rechnung)
        if len(positionen) != max(len(splits), 1):
            raise ValidationError("Split-Positionen und Rechnungspositionen passen nicht zusammen.")
    if splits:
        for i, split in enumerate(splits):
            netto_oder_brutto = positionen[i].aufwand if mit_vorsteuer else split.betrag
            b = _buche(konto_im_jahr(split.aufwandskonto, jahr), netto_oder_brutto,
                       f" (Split {split.position + 1}/{len(splits)})")
            erste = erste or b
    else:
        betrag_aufwand = positionen[0].aufwand if mit_vorsteuer else abs(rechnung.betrag_brutto)
        erste = _buche(konto_im_jahr(rechnung.aufwandskonto, jahr), betrag_aufwand)

    rechnung.aufwand_buchung = erste
    if not rechnung.buchung_id:
        rechnung.buchung = erste
    rechnung.save(update_fields=['aufwand_buchung', 'buchung'])
    return erste


@transaction.atomic
def rechnung_bezahlen(rechnung, buchungsdatum: date, gebucht_von):
    """
    Phase 2 – Zahlungslauf.

    Buchung 1: Soll Aufwandskonto (50xxx) / Haben 15900
    Buchung 2: Soll Kreditorenkonto (70xxx) / Haben 13600
    Schließt KreditorOP (status='bezahlt', betrag_offen=0).

    Atomar (Stufe 5b-1a): scheitert eine Buchung — z.B. das Skonto-1576-Bein in einem per USt-Voranmeldung verbuchten
    Zeitraum (``UStZeitraumGesperrt``) —, wird der gesamte Vorgang zurückgerollt (kein Teilzustand).
    Bei ``vorsteuer_kz='voll'`` siehe ``_bezahle_mit_vorsteuer``.
    """
    if rechnung.status == "bezahlt":
        raise ValidationError("Rechnung ist bereits bezahlt.")
    if rechnung.status != "freigegeben":
        raise ValidationError(
            f"Rechnung im Status '{rechnung.status}' kann nicht bezahlt werden – "
            "bitte zuerst freigeben (Status 'freigegeben' erforderlich)."
        )
    if not rechnung.op_buchung_id:
        raise ValidationError("Keine OP-Buchung vorhanden – bitte zuerst freigeben.")
    if not rechnung.aufwandskonto_id:
        raise ValidationError("Kein Aufwandskonto gesetzt – bitte zuerst freigeben.")

    konto_15900 = (
        Konto.objects.select_related('wirtschaftsjahr').filter(
            wirtschaftsjahr__objekt_id=rechnung.objekt_id,
            kontonummer=KONTO_SCHWEBENDE_ER,
            wirtschaftsjahr__jahr=buchungsdatum.year,
        ).first()
        or Konto.objects.select_related('wirtschaftsjahr').filter(
            wirtschaftsjahr__objekt_id=rechnung.objekt_id,
            kontonummer=KONTO_SCHWEBENDE_ER,
        ).order_by('-wirtschaftsjahr__jahr').first()
    )
    if not konto_15900:
        raise ValidationError(f"Konto {KONTO_SCHWEBENDE_ER} nicht im Objekt angelegt.")

    konto_13600 = (
        Konto.objects.select_related('wirtschaftsjahr').filter(
            wirtschaftsjahr__objekt_id=rechnung.objekt_id,
            kontonummer=KONTO_ZAHLUNGSAUSGANG,
            wirtschaftsjahr__jahr=buchungsdatum.year,
        ).first()
        or Konto.objects.filter(
            wirtschaftsjahr__objekt_id=rechnung.objekt_id,
            kontonummer=KONTO_ZAHLUNGSAUSGANG,
        ).order_by('-wirtschaftsjahr__jahr').first()
    )
    if not konto_13600:
        raise ValidationError(f"Konto {KONTO_ZAHLUNGSAUSGANG} (Zahlungsausgang) nicht im Objekt angelegt.")

    wj = konto_15900.wirtschaftsjahr
    ist_gutschrift = getattr(rechnung, 'ist_gutschrift', False)

    # Phase 1 Buchung: normal → haben_konto = Kreditor; Gutschrift → soll_konto = Kreditor
    if ist_gutschrift:
        kreditor_konto = rechnung.op_buchung.soll_konto
    else:
        kreditor_konto = rechnung.op_buchung.haben_konto
    if not kreditor_konto:
        raise ValidationError("Kreditorenkonto aus OP-Buchung nicht lesbar.")

    betrag = rechnung.betrag_brutto
    belegnr = _naechste_belegnr(buchungsdatum)
    ist_gutschrift = getattr(rechnung, 'ist_gutschrift', False)
    text = (
        f"{'Gutschrift' if ist_gutschrift else 'Zahlung'} "
        f"{rechnung.rechnungsnummer or rechnung.dateiname} / "
        f"{rechnung.kreditor.name if rechnung.kreditor else 'Lieferant'}"
    )
    ref = rechnung.rechnungsnummer or str(rechnung.id)

    if hat_vorsteuerabzug(rechnung.vorsteuer_kz):
        return _bezahle_mit_vorsteuer(
            rechnung, buchungsdatum, gebucht_von, konto_15900, konto_13600, kreditor_konto, wj,
            belegnr, text, ref,
        )

    # ── Split-Buchungen ──────────────────────────────────────────────────────
    # Aufwandskonten ins Jahr des Buchungsdatums auflösen — die FKs zeigen auf
    # das Wirtschaftsjahr, in dem die Rechnung erfasst/freigegeben wurde.
    from apps.konten.services import konto_im_jahr
    _jahr = buchungsdatum.year
    rechnung_aufwandskonto = konto_im_jahr(rechnung.aufwandskonto, _jahr)

    splits = list(rechnung.splits.select_related('aufwandskonto').all())
    if splits:
        summe = sum(s.betrag for s in splits)
        if abs(summe - betrag) > Decimal('0.005'):
            raise ValidationError(
                f"Split-Summe {summe} ≠ Rechnungsbetrag {betrag} — bitte Splits korrigieren."
            )
        buchung_aufwand = None
        for split in splits:
            split_text = f"{text} (Split {split.position + 1}/{len(splits)})"
            if ist_gutschrift:
                soll_k  = konto_15900
                haben_k = konto_im_jahr(split.aufwandskonto, _jahr)
            else:
                soll_k  = konto_im_jahr(split.aufwandskonto, _jahr)
                haben_k = konto_15900
            b = Buchung.objects.create(
                objekt=rechnung.objekt,
                soll_konto=soll_k,
                haben_konto=haben_k,
                betrag=split.betrag,
                buchungsdatum=buchungsdatum,
                buchungstext=split_text,
                belegnr=belegnr,
                beleg_referenz=ref,
                wirtschaftsjahr=wj,
                wirtschaftsjahr_nr=wj.jahr if wj else buchungsdatum.year,
                status='festgeschrieben',
                erstellt_von=gebucht_von,
            )
            if buchung_aufwand is None:
                buchung_aufwand = b

        buchung_kreditor = Buchung.objects.create(
            objekt=rechnung.objekt,
            soll_konto=konto_13600 if ist_gutschrift else kreditor_konto,
            haben_konto=kreditor_konto if ist_gutschrift else konto_13600,
            betrag=betrag,
            buchungsdatum=buchungsdatum,
            buchungstext=text,
            belegnr=belegnr,
            beleg_referenz=ref,
            wirtschaftsjahr=wj,
            wirtschaftsjahr_nr=wj.jahr if wj else buchungsdatum.year,
            status='festgeschrieben',
            erstellt_von=gebucht_von,
        )

        try:
            op = rechnung.kreditor_op
            op.zahlung_buchung = buchung_kreditor
            op.betrag_offen    = Decimal('0.00')
            op.status          = 'bezahlt'
            op.save(update_fields=['zahlung_buchung', 'betrag_offen', 'status'])
        except Exception:
            pass

        rechnung.aufwand_buchung = buchung_aufwand
        rechnung.buchung         = buchung_aufwand
        rechnung.status          = 'bezahlt'
        rechnung.save(update_fields=['aufwand_buchung', 'buchung', 'status'])
        return buchung_aufwand, buchung_kreditor

    # ── Keine Splits → bestehende Logik ─────────────────────────────────────
    if ist_gutschrift:
        # Gutschrift Phase 2:
        # Buchung 1: Soll 15900 / Haben Aufwandskonto  → Aufwand reduzieren
        # Buchung 2: Soll 13600 / Haben Kreditorenkonto → Forderung ausgleichen
        buchung_aufwand = Buchung.objects.create(
            objekt=rechnung.objekt,
            soll_konto=konto_15900,
            haben_konto=rechnung_aufwandskonto,
            betrag=betrag,
            buchungsdatum=buchungsdatum,
            buchungstext=text,
            belegnr=belegnr,
            beleg_referenz=ref,
            wirtschaftsjahr=wj,
            wirtschaftsjahr_nr=wj.jahr if wj else buchungsdatum.year,
            status="festgeschrieben",
            erstellt_von=gebucht_von,
        )
        buchung_kreditor = Buchung.objects.create(
            objekt=rechnung.objekt,
            soll_konto=konto_13600,
            haben_konto=kreditor_konto,
            betrag=betrag,
            buchungsdatum=buchungsdatum,
            buchungstext=text,
            belegnr=belegnr,
            beleg_referenz=ref,
            wirtschaftsjahr=wj,
            wirtschaftsjahr_nr=wj.jahr if wj else buchungsdatum.year,
            status="festgeschrieben",
            erstellt_von=gebucht_von,
        )
    else:
        # Normale Rechnung Phase 2 — mit optionalem Skonto (Spec 7.3).
        # Skonto mindert Aufwand + Schwebekonto, ist KEINE Einnahme.
        skonto_aktiv = skonto_anwendbar(rechnung, buchungsdatum)
        skonto = rechnung.skonto_betrag if skonto_aktiv else Decimal("0.00")
        zahlbetrag = betrag - skonto

        # Buchung 1 (Aufwand): Soll Aufwandskonto / Haben 15900  (nur Zahlbetrag)
        buchung_aufwand = Buchung.objects.create(
            objekt=rechnung.objekt,
            soll_konto=rechnung_aufwandskonto,
            haben_konto=konto_15900,
            betrag=zahlbetrag,
            buchungsdatum=buchungsdatum,
            buchungstext=text,
            belegnr=belegnr,
            beleg_referenz=ref,
            wirtschaftsjahr=wj,
            wirtschaftsjahr_nr=wj.jahr if wj else buchungsdatum.year,
            status="festgeschrieben",
            erstellt_von=gebucht_von,
        )
        # Buchung 2 (Kreditor-Ausgleich, Zahlungsteil): Soll 70xxx / Haben 13600
        buchung_kreditor = Buchung.objects.create(
            objekt=rechnung.objekt,
            soll_konto=kreditor_konto,
            haben_konto=konto_13600,
            betrag=zahlbetrag,
            buchungsdatum=buchungsdatum,
            buchungstext=text,
            belegnr=belegnr,
            beleg_referenz=ref,
            wirtschaftsjahr=wj,
            wirtschaftsjahr_nr=wj.jahr if wj else buchungsdatum.year,
            status="festgeschrieben",
            erstellt_von=gebucht_von,
        )
        # Buchung 2b (Skonto): Soll 70xxx / Haben 15900 — gleicht 70xxx voll aus,
        # mindert das Schwebekonto. Kein Ertragskonto berührt.
        if skonto_aktiv and skonto > 0:
            Buchung.objects.create(
                objekt=rechnung.objekt,
                soll_konto=kreditor_konto,
                haben_konto=konto_15900,
                betrag=skonto,
                buchungsdatum=buchungsdatum,
                buchungstext=f"{text} (Skonto {skonto})",
                belegnr=belegnr,
                beleg_referenz=ref,
                wirtschaftsjahr=wj,
                wirtschaftsjahr_nr=wj.jahr if wj else buchungsdatum.year,
                status="festgeschrieben",
                erstellt_von=gebucht_von,
            )
            rechnung.skonto_genutzt = True

    # KreditorOP schließen
    try:
        op = rechnung.kreditor_op
        op.zahlung_buchung = buchung_kreditor
        op.betrag_offen = Decimal("0.00")
        op.status = "bezahlt"
        op.save(update_fields=["zahlung_buchung", "betrag_offen", "status"])
    except KreditorOP.DoesNotExist:
        pass

    rechnung.aufwand_buchung = buchung_aufwand
    rechnung.buchung = buchung_aufwand
    rechnung.status = "bezahlt"
    rechnung.save(update_fields=["aufwand_buchung", "buchung", "status", "skonto_genutzt"])

    return buchung_aufwand, buchung_kreditor


def _pruefe_skonto_ausserhalb_ausgleichsjahr(rechnung, buchungsdatum) -> None:
    """Jahresausgleich (Stufe 5c-4b): eine Zahlung MIT Skonto korrigiert die Vorsteuer ('anteilig') und ist im Jahr eines verbuchten
    Jahresausgleichs gesperrt; die Zahlung ohne Skonto bleibt erlaubt (kein 1576-Bein).

    Die Objektzeile wird (wie beim Verbuchen des Ausgleichs, FOR NO KEY UPDATE) vorab gesperrt: eine parallele Verbuchung des Ausgleichs
    und diese Zahlung laufen so nacheinander — die spaetere sieht die Buchungen der frueheren.

    Die Sperre wird bis zum Ende der ÄUSSEREN Transaktion gehalten. ``rechnung_bezahlen`` und ``buche_camt_dbit_kreditor`` sind je
    Rechnung/Umsatz ``@transaction.atomic`` (Sperre also bis zum Commit der jeweiligen Zahlung); ein aufrufender Stapel, der mehrere
    Zahlungen in EINE aeussere Transaktion legt, haelt die Objektsperre bis zu deren Ende (Verbuchen/Voranmeldung/Schluessel desselben
    Objekts warten dann). Im Produktivcode ruft heute kein Stapel mehrere Zahlungen in einer gemeinsamen Transaktion auf."""
    from apps.buchhaltung.services.ust_voranmeldung_sperre_service import pruefe_kein_aktiver_ausgleich
    from apps.objekte.models import Objekt

    Objekt.objects.select_for_update(no_key=True).get(pk=rechnung.objekt_id)
    pruefe_kein_aktiver_ausgleich(rechnung.objekt_id, buchungsdatum, 'Die Zahlung mit Skonto einer Rechnung mit „Vorsteuer anteilig“')


def _bezahle_mit_vorsteuer(rechnung, buchungsdatum, gebucht_von, konto_15900, konto_13600, kreditor_konto, wj,
                           belegnr, text, ref):
    """Phase 2 bei vorsteuer_kz='voll' (Stufe 5b-1a) und 'anteilig' (5c-2); läuft innerhalb der Transaktion von ``rechnung_bezahlen``.

    Normale Rechnung 'voll' (je Position = Split bzw. die ganze Rechnung):
      Soll Aufwand / Haben 15900          netto_i - skonto_netto_i
      Soll 70xxx   / Haben 13600          brutto - skonto
      mit Skonto:  Soll 70xxx / Haben 15900   skonto_netto (gesamt)
                   Soll 70xxx / Haben 1576    skonto_ust je Steuersatz (steuer_kz 'vorsteuer', ust_satz)
    'anteilig' (vst_i = bei der Freigabe festgehaltene abziehbare Vorsteuer der Position, vstk_i = Skonto-Korrektur):
      Soll Aufwand / Haben 15900          brutto_i - vst_i - (skonto_i - vstk_i)
      Soll 70xxx   / Haben 13600          brutto - skonto
      mit Skonto:  Soll 70xxx / Haben 15900   Σ (skonto_i - vstk_i)            (Aufwandsminderung)
                   Soll 70xxx / Haben 1576    Σ vstk_i je Steuersatz (steuer_kz 'vorsteuer', ust_satz)
      (Quote 0 oder Korrektur 0: kein 1576-Bein.) Probe: Σ Aufwand + Σ 1576-Saldo = gezahlter Betrag; 15900/70xxx = 0.
    Gutschrift: Soll 15900 / Haben Aufwand (netto_i) und Soll 13600 / Haben 70xxx (brutto); Skonto wird — wie bisher —
    bei Gutschriften nicht angewendet. 15900 und 70xxx sind nach der Zahlung exakt 0. Das Skonto-Bein auf 1576 liegt am
    Zahlungsdatum; in einem per USt-Voranmeldung verbuchten Zeitraum wirft ``Buchung.save`` ``UStZeitraumGesperrt`` und
    ``rechnung_bezahlen`` rollt alles zurück.
    """
    from apps.konten.services import konto_im_jahr

    ist_gutschrift = getattr(rechnung, 'ist_gutschrift', False)
    brutto = rechnung.betrag_brutto
    positionen = positionen_der_rechnung(rechnung)
    summe = sum((p.brutto for p in positionen), Decimal('0'))
    if abs(summe - brutto) > Decimal('0.005'):
        raise ValidationError(f"Split-Summe {summe} ≠ Rechnungsbetrag {brutto} — bitte Splits korrigieren.")

    anteilig = rechnung.vorsteuer_kz == KZ_ANTEILIG
    skonto = Decimal('0.00')
    if not ist_gutschrift and skonto_anwendbar(rechnung, buchungsdatum):
        skonto = rechnung.skonto_betrag
    anteile = verteile_skonto(positionen, skonto) if skonto > 0 else []
    if anteilig and skonto > 0:
        _pruefe_skonto_ausserhalb_ausgleichsjahr(rechnung, buchungsdatum)
    if anteilig:
        if rechnung.vorsteuer_quote is None:
            raise ValidationError('Die Quote der Vorsteuer ist an der Rechnung nicht festgehalten — Zahlung nicht möglich.')
        # Je Position: Brutto-Skonto und korrigierte Vorsteuer; die Aufwandsminderung ist der Rest (brutto - Korrektur).
        anteile = skonto_vorsteuer_anteilig(positionen, anteile, rechnung.vorsteuer_quote) if anteile else []
        skonto_minderung_je_pos = {a.index: a.aufwand for a in anteile}
    else:
        skonto_minderung_je_pos = {a.index: a.netto for a in anteile}

    def _buche(soll, haben, betrag, buchungstext, **extra):
        return Buchung.objects.create(
            objekt=rechnung.objekt,
            soll_konto=soll,
            haben_konto=haben,
            betrag=betrag,
            buchungsdatum=buchungsdatum,
            buchungstext=buchungstext,
            belegnr=belegnr,
            beleg_referenz=ref,
            wirtschaftsjahr=wj,
            wirtschaftsjahr_nr=wj.jahr if wj else buchungsdatum.year,
            status='festgeschrieben',
            erstellt_von=gebucht_von,
            eingangsrechnung=rechnung,
            **extra,
        )

    # Aufwand je Position: voll = netto abzüglich Netto-Skonto; anteilig = brutto - abziehbare Vorsteuer abzüglich Aufwandsminderung
    jahr = buchungsdatum.year
    buchung_aufwand = None
    for p in positionen:
        aufwand = (p.netto if not anteilig else p.aufwand) - skonto_minderung_je_pos.get(p.index, Decimal('0.00'))
        if aufwand == 0:
            continue
        konto_aufwand = konto_im_jahr(p.aufwandskonto, jahr)
        pos_text = f"{text} (Split {p.index + 1}/{len(positionen)})" if p.ist_split else text
        if ist_gutschrift:
            b = _buche(konto_15900, konto_aufwand, aufwand, pos_text)
        else:
            b = _buche(konto_aufwand, konto_15900, aufwand, pos_text)
        buchung_aufwand = buchung_aufwand or b

    # Kreditor-Ausgleich (Zahlungsteil)
    if ist_gutschrift:
        buchung_kreditor = _buche(konto_13600, kreditor_konto, brutto, text)
    else:
        buchung_kreditor = _buche(kreditor_konto, konto_13600, brutto - skonto, text)

    # Skonto: Netto-Teil gegen 15900, USt-Teil je Steuersatz gegen 1576 (Vorsteuerkorrektur zum Zahlungsdatum).
    # 'anteilig': Aufwandsminderung (Skonto minus Korrektur) gegen 15900, nur die korrigierte abziehbare Vorsteuer gegen 1576.
    if skonto > 0:
        skonto_netto = sum((skonto_minderung_je_pos[a.index] for a in anteile), Decimal('0.00'))
        if skonto_netto > 0:
            _buche(kreditor_konto, konto_15900, skonto_netto,
                   f"{text} (Skonto {'Aufwand' if anteilig else 'netto'} {skonto_netto})")
        ust_summen = vorsteuer_je_satz(anteile) if anteilig else ust_je_satz(anteile)
        if ust_summen:
            konto_1576 = finde_konto_vorsteuer(rechnung.objekt_id, buchungsdatum)
            for satz, ust in ust_summen:
                _buche(kreditor_konto, konto_1576, ust, f"{text} (Skonto Vorsteuer {ust})",
                       steuer_kz=STEUER_KZ_VORSTEUER, ust_satz=satz)
        rechnung.skonto_genutzt = True

    try:
        op = rechnung.kreditor_op
        op.zahlung_buchung = buchung_kreditor
        op.betrag_offen = Decimal('0.00')
        op.status = 'bezahlt'
        op.save(update_fields=['zahlung_buchung', 'betrag_offen', 'status'])
    except KreditorOP.DoesNotExist:
        pass

    rechnung.aufwand_buchung = buchung_aufwand
    rechnung.buchung = buchung_aufwand
    rechnung.status = 'bezahlt'
    rechnung.save(update_fields=['aufwand_buchung', 'buchung', 'status', 'skonto_genutzt'])
    return buchung_aufwand, buchung_kreditor


@transaction.atomic
def bank_abgang_buchen(rechnung, bankkonto: Konto, buchungsdatum: date, gebucht_von) -> Buchung:
    """
    Phase 3 – Bankabgang.

    Buchung: Soll 13600 (Schwebender Zahlungsausgang) / Haben Bankkonto (18xxx)
    """
    if rechnung.status != "bezahlt":
        raise ValidationError(
            f"Bank-Abgang nur für bezahlte Rechnungen möglich (Status: '{rechnung.status}')."
        )

    konto_13600 = (
        Konto.objects.select_related('wirtschaftsjahr').filter(
            wirtschaftsjahr__objekt_id=rechnung.objekt_id,
            kontonummer=KONTO_ZAHLUNGSAUSGANG,
            wirtschaftsjahr__jahr=buchungsdatum.year,
        ).first()
        or Konto.objects.select_related('wirtschaftsjahr').filter(
            wirtschaftsjahr__objekt_id=rechnung.objekt_id,
            kontonummer=KONTO_ZAHLUNGSAUSGANG,
        ).order_by('-wirtschaftsjahr__jahr').first()
    )
    if not konto_13600:
        raise ValidationError(f"Konto {KONTO_ZAHLUNGSAUSGANG} nicht im Objekt angelegt.")

    wj = konto_13600.wirtschaftsjahr
    ist_gutschrift = getattr(rechnung, 'ist_gutschrift', False)

    if ist_gutschrift:
        # Gutschrift Phase 3: Bankeingang
        # Soll Bank (18xxx) / Haben 13600
        text = (
            f"Bankeingang Gutschrift {rechnung.rechnungsnummer or rechnung.dateiname} / "
            f"{rechnung.kreditor.name if rechnung.kreditor else 'Lieferant'}"
        )
        buchung = Buchung.objects.create(
            objekt=rechnung.objekt,
            soll_konto=bankkonto,
            haben_konto=konto_13600,
            betrag=rechnung.betrag_brutto,
            buchungsdatum=buchungsdatum,
            buchungstext=text,
            belegnr=_naechste_belegnr(buchungsdatum),
            beleg_referenz=rechnung.rechnungsnummer or str(rechnung.id),
            wirtschaftsjahr=wj,
            wirtschaftsjahr_nr=wj.jahr if wj else buchungsdatum.year,
            status="festgeschrieben",
            erstellt_von=gebucht_von,
        )
    else:
        # Normale Rechnung Phase 3: Bankabgang
        # Soll 13600 / Haben Bank (18xxx) — bei Skonto nur der Zahlbetrag
        text = (
            f"Bankabgang {rechnung.rechnungsnummer or rechnung.dateiname} / "
            f"{rechnung.kreditor.name if rechnung.kreditor else 'Lieferant'}"
        )
        buchung = Buchung.objects.create(
            objekt=rechnung.objekt,
            soll_konto=konto_13600,
            haben_konto=bankkonto,
            betrag=effektiver_zahlbetrag(rechnung),
            buchungsdatum=buchungsdatum,
            buchungstext=text,
            belegnr=_naechste_belegnr(buchungsdatum),
            beleg_referenz=rechnung.rechnungsnummer or str(rechnung.id),
            wirtschaftsjahr=wj,
            wirtschaftsjahr_nr=wj.jahr if wj else buchungsdatum.year,
            status="festgeschrieben",
            erstellt_von=gebucht_von,
        )
    return buchung
