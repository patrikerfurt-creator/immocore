"""
OP-Buchung Phase 1 – Rechnungsfreigabe (§28 WEG).

Normale Rechnung:
  Phase 1 (Freigabe):  Soll 15900 (Schwebende ER) / Haben Kreditorenkonto (70xxx)
                       KreditorOP.betrag_ursprung = +Betrag (WEG schuldet Lieferant)

Gutschrift (ist_gutschrift=True):
  Phase 1 (Freigabe):  Soll Kreditorenkonto (70xxx) / Haben 15900 (Schwebende ER)
                       KreditorOP.betrag_ursprung = -Betrag (Lieferant schuldet WEG)

Phase 2 (Zahlung):   → rechnung_zahlung_service

Vorsteuer ZH/SEV (Stufe 5b-1a): Nur bei Rechnungen mit ``vorsteuer_kz='voll'`` (Objekt ZH/SEV mit Umsatzsteuer, bei der
Freigabe ausdrücklich gewählt) wird die Phase 1 in ZWEI Buchungen (je Steuersatz ein weiteres 1576-Bein) mit derselben
Belegnummer geteilt, Status 'festgeschrieben':

  Soll 15900 NETTO  / Haben Kreditor 70xxx NETTO
  Soll 1576  USt    / Haben Kreditor 70xxx USt     (steuer_kz='vorsteuer', ust_satz), eingangsrechnung gesetzt

Der KreditorOP bleibt über den BRUTTO-Betrag. Gutschrift: alle Beine vertauscht. Für '' (Altbestand, WEG, Objekte ohne
Steuer) und 'nicht' bleibt die Buchung BYTE-GLEICH wie bisher (Regel F8).

Vorsteuer anteilig (Stufe 5c-2, § 15 Abs. 4 UStG): bei ``vorsteuer_kz='anteilig'`` ist die Buchung dieselbe, nur mit dem
ABZIEHBAREN Anteil statt der vollen USt (Quote = Snapshot des aktiven vorläufigen Vorsteuerschlüssels, je Position abgerundet):

  Soll 15900 (BRUTTO - Σ abziehbar) / Haben Kreditor 70xxx
  Soll 1576  (je Satz Σ abziehbar)  / Haben Kreditor 70xxx   (steuer_kz='vorsteuer', ust_satz; entfällt bei Quote 0)

Quote, Schlüssel und der abziehbare Betrag je Split (``vorsteuer_abziehbar``) werden an der Rechnung festgehalten.
"""
from datetime import date
from django.core.exceptions import ValidationError
from django.db import transaction

from apps.buchhaltung.models import Buchung, KreditorOP
from apps.dokumente.services.beleg_service import sperre_beleg_revisionssicher
from apps.konten.models import Konto
from apps.rechnungen.konstanten import (
    KONTO_BEREICH_AUFWAND_VON,
    KONTO_BEREICH_AUFWAND_BIS,
    KONTO_SCHWEBENDE_ER,
)
from apps.rechnungen.services.rechnung_buchungstext_service import einzelkosten_suffix
from apps.rechnungen.services.vorsteuer_service import (
    STEUER_KZ_VORSTEUER,
    finde_konto_vorsteuer,
    plane_vorsteuer,
)


def _naechste_belegnr(buchungsdatum: date) -> str:
    prefix = f"ER-{buchungsdatum.year}-"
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


def _naechste_op_nummer() -> int:
    jahr_kurz = date.today().year % 100          # 26 für 2026
    basis     = jahr_kurz * 1_000_000            # 26_000_000
    last = (
        KreditorOP.objects
        .select_for_update()
        .filter(op_nummer__gte=basis, op_nummer__lt=basis + 1_000_000)
        .order_by("-op_nummer")
        .values_list("op_nummer", flat=True)
        .first()
    )
    return (last + 1) if last else (basis + 1)


def get_or_create_kreditor_konto(kreditor, objekt, jahr=None) -> Konto:
    """Liefert das Sachkonto (70xxx) für diesen Kreditor im Objekt, legt es bei Bedarf an.
    jahr (optional): Wirtschaftsjahr, in dem das Kreditorkonto liegen soll (Option 2:
    Buchungsjahr statt 'neuestes offenes WJ')."""
    if not kreditor.kreditorennummer:
        raise ValidationError(f"Kreditor '{kreditor.name}' hat noch keine Kreditorennummer.")
    from apps.objekte.models import Wirtschaftsjahr
    wj = None
    if jahr:
        wj = Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=jahr).first()
    if wj is None:
        wj = (
            Wirtschaftsjahr.objects.filter(objekt=objekt, status='offen').order_by('-jahr').first()
            or Wirtschaftsjahr.objects.filter(objekt=objekt).order_by('-jahr').first()
        )
    if wj is None:
        raise ValidationError(f"Kein Wirtschaftsjahr für Objekt '{objekt}' vorhanden.")
    konto, _ = Konto.objects.get_or_create(
        wirtschaftsjahr=wj,
        kontonummer=kreditor.kreditorennummer,
        defaults={
            "kontoname": f"Kreditor {kreditor.name}",
            "kontoart": "standard",
            "direktes_buchen": False,
            "aktiv": True,
        },
    )
    return konto


def _validiere_aufwandskonto(konto: Konto, objekt_id) -> None:
    nr = konto.kontonummer
    # Erlaubt: direktes_buchen=True (für alle Wege freigegeben)
    #       ODER Aufwandsbereich 50000–55999 (nur System, aber gültiges Aufwandskonto)
    in_aufwandsbereich = KONTO_BEREICH_AUFWAND_VON <= nr <= KONTO_BEREICH_AUFWAND_BIS
    if not (konto.direktes_buchen or in_aufwandsbereich):
        raise ValidationError(
            f"Aufwandskonto {nr} ist weder im Aufwandsbereich "
            f"{KONTO_BEREICH_AUFWAND_VON}–{KONTO_BEREICH_AUFWAND_BIS} "
            f"noch als 'Direktes Buchen' freigegeben."
        )
    if konto.kontoart == "summierung":
        raise ValidationError(
            f"Aufwandskonto {nr} ist ein Summierungskonto und darf nicht direkt bebucht werden."
        )
    konto_objekt_id = konto.wirtschaftsjahr.objekt_id if konto.wirtschaftsjahr_id else None
    if str(konto_objekt_id) != str(objekt_id):
        raise ValidationError("Aufwandskonto gehört nicht zum Objekt der Rechnung.")


@transaction.atomic
def rechnung_freigeben(rechnung, aufwandskonto: Konto, freigegeben_von=None, buchungsdatum: date = None,
                       vorsteuer_kz=None, ust_betrag=None):
    """
    Phase 1: OP-Buchung anlegen und KreditorOP erstellen.

    Buchungssatz: Soll 15900 (Schwebende ER) / Haben Kreditorenkonto (70xxx)
    KreditorOP:   fortlaufende Nummer JJNNNNNN (z.B. 26000001)

    freigegeben_von darf None sein (System-Auto-Buchung via Erkennungs-Pipeline).
    buchungsdatum: Nachbuchung in vergangenes WJ — defaults to today.
    vorsteuer_kz / ust_betrag (optional, Stufe 5b-1a): überschreiben die Werte am Rechnungsdatensatz (Freigabe-Dialog);
    sonst gelten die dort erfassten Werte. In Objekten mit Umsatzsteuer (ZH/SEV) ist die ausdrückliche Wahl 'voll',
    'anteilig' oder 'nicht' Pflicht, sonst ValidationError. Das Kennzeichen wird bei der Freigabe als Snapshot festgehalten
    (bei 'anteilig' zusätzlich Quote, Vorsteuerschlüssel und der abziehbare Betrag je Split).
    Warnungen (z.B. USt weicht von Netto x Satz ab) stehen danach in ``rechnung.vorsteuer_warnungen``.
    """
    if rechnung.op_buchung_id:
        raise ValidationError("OP-Buchung existiert bereits.")
    if rechnung.status not in (
        "importiert", "erfasst", "erkannt",
        "pruefung_match", "nicht_erkannt", "in_pruefung",
        # v1.1 zweistufig: Stufe-2-Freigabe bucht aus 'zur_freigabe';
        # 'in_buchhaltung' bleibt für Übergangsfälle zulässig.
        "zur_freigabe", "in_buchhaltung",
    ):
        raise ValidationError(
            f"Rechnung im Status '{rechnung.status}' kann nicht freigegeben werden."
        )
    if not rechnung.objekt_id:
        raise ValidationError("Rechnung hat kein Objekt – Freigabe nicht möglich.")
    if not rechnung.betrag_brutto:
        raise ValidationError("Kein Betrag vorhanden – Freigabe nicht möglich.")
    if not rechnung.kreditor_id:
        raise ValidationError("Kein Kreditor zugeordnet – Freigabe nicht möglich.")

    if vorsteuer_kz is not None:
        rechnung.vorsteuer_kz = vorsteuer_kz
    if ust_betrag is not None:
        rechnung.ust_betrag = ust_betrag

    hat_splits = rechnung.splits.exists()
    if aufwandskonto is not None:
        _validiere_aufwandskonto(aufwandskonto, rechnung.objekt_id)
    elif not hat_splits:
        raise ValidationError("Kein Aufwandskonto gesetzt und keine Split-Positionen vorhanden – Freigabe nicht möglich.")

    # Option 2 (Sandbox): Freigabe/OP-Buchung trägt das Belegdatum der Rechnung
    # (Rechnungsdatum) statt "heute" — damit die Verbindlichkeit im richtigen
    # Wirtschaftsjahr landet (Jahresdurchlauf mit 2026er-Systemuhr).
    heute = buchungsdatum or rechnung.rechnungsdatum or date.today()

    konto_15900 = (
        Konto.objects.select_related('wirtschaftsjahr').filter(
            wirtschaftsjahr__objekt_id=rechnung.objekt_id,
            kontonummer=KONTO_SCHWEBENDE_ER,
            wirtschaftsjahr__jahr=heute.year,
        ).first()
        or Konto.objects.select_related('wirtschaftsjahr').filter(
            wirtschaftsjahr__objekt_id=rechnung.objekt_id,
            kontonummer=KONTO_SCHWEBENDE_ER,
        ).order_by('-wirtschaftsjahr__jahr').first()
    )
    if not konto_15900:
        raise ValidationError(
            f"Konto {KONTO_SCHWEBENDE_ER} (Schwebende ER) ist im Objekt nicht angelegt."
        )

    kreditor_konto = get_or_create_kreditor_konto(rechnung.kreditor, rechnung.objekt, jahr=heute.year)

    kreditor_str = rechnung.kreditor.name
    wj = konto_15900.wirtschaftsjahr
    ist_gutschrift = getattr(rechnung, 'ist_gutschrift', False)

    # Vorsteuer (Stufe 5b-1a): Pflichtangaben prüfen, BEVOR irgendetwas gebucht wird.
    plan = plane_vorsteuer(rechnung, heute, schluessel_sperren=True)      # Schluessel gesperrt lesen (H2)
    if plan.kz == 'anteilig':
        # Jahresausgleich (Stufe 5c-4b): im Jahr eines verbuchten Ausgleichs keine Freigabe 'anteilig' (auch bei Quote 0, wo es kein
        # 1576-Bein gibt). NACH dem Sperren des vorlaeufigen Schluessels: ein paralleles Verbuchen des Ausgleichs sperrt ihn ebenfalls.
        from apps.buchhaltung.services.ust_voranmeldung_sperre_service import pruefe_kein_aktiver_ausgleich
        pruefe_kein_aktiver_ausgleich(rechnung.objekt_id, heute, 'Die Freigabe einer Rechnung mit „Vorsteuer anteilig“')
    # 1576 wird nur gebraucht, wenn es ein Bein gibt ('voll' immer; 'anteilig' nur bei abziehbarer Vorsteuer > 0, Quote 0 -> keins)
    konto_1576 = finde_konto_vorsteuer(rechnung.objekt_id, heute) if (plan.voll or (plan.anteilig and plan.ust_je_satz)) else None

    # Buchungsrichtung: bei Gutschrift Soll/Haben invertiert
    if ist_gutschrift:
        # Gutschrift: Lieferant schuldet WEG → Forderung
        # Soll 70xxx (Kreditor) / Haben 15900 (Schwebende ER)
        soll_konto  = kreditor_konto
        haben_konto = konto_15900
        buchungstext_prefix = "GS"   # Gutschrift
    else:
        # Normal: WEG schuldet Lieferant → Verbindlichkeit
        # Soll 15900 (Schwebende ER) / Haben 70xxx (Kreditor)
        soll_konto  = konto_15900
        haben_konto = kreditor_konto
        buchungstext_prefix = "ER"   # Eingangsrechnung

    buchungstext = (
        f"{buchungstext_prefix} {rechnung.rechnungsnummer or rechnung.dateiname or str(rechnung.id)[:8]}"
        f" / {kreditor_str}"
        f"{einzelkosten_suffix(rechnung)}"
    )
    belegnr = _naechste_belegnr(heute)

    if plan.abzug:
        buchung = _buche_freigabe_mit_vorsteuer(
            rechnung, plan, konto_15900, kreditor_konto, konto_1576, ist_gutschrift,
            heute, buchungstext, belegnr, wj, freigegeben_von,
        )
    else:
        buchung = Buchung.objects.create(
            objekt=rechnung.objekt,
            soll_konto=soll_konto,
            haben_konto=haben_konto,
            betrag=rechnung.betrag_brutto,
            buchungsdatum=heute,
            buchungstext=buchungstext,
            belegnr=belegnr,
            beleg_referenz=rechnung.rechnungsnummer or str(rechnung.id),
            wirtschaftsjahr=wj,
            wirtschaftsjahr_nr=wj.jahr if wj else heute.year,
            status="entwurf",
            erstellt_von=freigegeben_von,
        )

    # KreditorOP: bei Gutschrift negativer Betrag (Forderung gegen Lieferant)
    op_betrag = -rechnung.betrag_brutto if ist_gutschrift else rechnung.betrag_brutto
    op_nummer = _naechste_op_nummer()
    KreditorOP.objects.create(
        op_nummer=op_nummer,
        rechnung=rechnung,
        kreditor=rechnung.kreditor,
        objekt=rechnung.objekt,
        buchung=buchung,
        betrag_ursprung=op_betrag,
        betrag_offen=op_betrag,
        faellig_ab=rechnung.faelligkeitsdatum or heute,
    )

    if aufwandskonto is not None:
        rechnung.aufwandskonto = aufwandskonto
    elif hat_splits:
        # Bei Splits das erste Split-Konto als Hauptaufwandskonto setzen (für Anzeige)
        erster_split = rechnung.splits.order_by('position').first()
        if erster_split:
            rechnung.aufwandskonto = erster_split.aufwandskonto
    rechnung.op_buchung = buchung
    rechnung.status = "freigegeben"   # v1.1: Freigabe erteilt, OP gebucht
    # Snapshot der Vorsteuer-Entscheidung (danach unveränderlich, siehe vorsteuer_service)
    rechnung.vorsteuer_kz = plan.kz
    rechnung.vorsteuer_betrag = plan.vorsteuer_betrag
    rechnung.vorsteuer_quote = plan.quote
    rechnung.vorsteuer_schluessel = plan.schluessel
    rechnung.vorsteuer_warnungen = plan.warnungen

    # GoBD: Beleg wird mit der OP-Buchung unveränderlich
    if rechnung.beleg_dokument_id:
        sperre_beleg_revisionssicher(rechnung.beleg_dokument)

    rechnung.save(update_fields=[
        "aufwandskonto", "op_buchung", "status", "vorsteuer_kz", "vorsteuer_betrag", "ust_betrag",
        "vorsteuer_quote", "vorsteuer_schluessel",
    ])
    _halte_split_vorsteuer_fest(rechnung, plan)

    return rechnung


def _halte_split_vorsteuer_fest(rechnung, plan) -> None:
    """Snapshot des abziehbaren Betrags je Split bei der Freigabe ('voll' = USt der Position, 'anteilig' = Anteil).

    Bei '' und 'nicht' bleibt ``vorsteuer_abziehbar`` leer (kein Abzug). Reihenfolge wie in ``plane_vorsteuer``/
    ``positionen_der_rechnung`` (position, id); je Split ein Update (die Splits sind nach der Freigabe fest)."""
    if not plan.abzug:
        return
    splits = list(rechnung.splits.order_by('position', 'id'))
    if not splits:
        return
    if len(splits) != len(plan.vst_je_position):
        raise ValidationError('Die Split-Positionen passen nicht zur Vorsteuerberechnung — Freigabe nicht möglich.')
    for split, vst in zip(splits, plan.vst_je_position):
        type(split).objects.filter(pk=split.pk).update(vorsteuer_abziehbar=vst)


def _buche_freigabe_mit_vorsteuer(rechnung, plan, konto_15900, kreditor_konto, konto_1576, ist_gutschrift,
                                  datum, buchungstext, belegnr, wj, erstellt_von) -> Buchung:
    """Phase 1 bei vorsteuer_kz='voll'/'anteilig': Netto-Buchung + je Steuersatz ein 1576-Bein, gleiche Belegnummer, festgeschrieben.

    Normal:     Soll 15900 / Haben 70xxx (brutto minus abziehbare Vorsteuer; bei 'voll' = netto)  und
                Soll 1576 / Haben 70xxx (abziehbare Vorsteuer je Satz, steuer_kz 'vorsteuer', ust_satz; bei 'voll' = USt).
    Gutschrift: alle Beine vertauscht (Haben 1576). Liegt ``datum`` in einem per USt-Voranmeldung verbuchten Zeitraum,
    wirft ``Buchung.save`` ``UStZeitraumGesperrt`` — die umschliessende Transaktion rollt dann alles zurück.
    Gibt die Netto-Buchung zurück (sie wird ``Rechnung.op_buchung`` und ``KreditorOP.buchung``).
    """
    def _anlegen(soll_normal, haben_normal, betrag, text, **extra):
        soll, haben = (haben_normal, soll_normal) if ist_gutschrift else (soll_normal, haben_normal)
        return Buchung.objects.create(
            objekt=rechnung.objekt,
            soll_konto=soll,
            haben_konto=haben,
            betrag=betrag,
            buchungsdatum=datum,
            buchungstext=text,
            belegnr=belegnr,
            beleg_referenz=rechnung.rechnungsnummer or str(rechnung.id),
            wirtschaftsjahr=wj,
            wirtschaftsjahr_nr=wj.jahr if wj else datum.year,
            status="festgeschrieben",
            erstellt_von=erstellt_von,
            eingangsrechnung=rechnung,
            **extra,
        )

    netto = rechnung.betrag_brutto - plan.vorsteuer_betrag
    netto_buchung = _anlegen(konto_15900, kreditor_konto, netto, buchungstext)
    for satz, ust in plan.ust_je_satz:
        _anlegen(
            konto_1576, kreditor_konto, ust, f"{buchungstext} (Vorsteuer {satz.normalize():f} %)",
            steuer_kz=STEUER_KZ_VORSTEUER, ust_satz=satz,
        )
    return netto_buchung
