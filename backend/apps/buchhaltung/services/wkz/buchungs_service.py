"""
WKZ Buchungs-Service — Kassenprinzip-Aufwandsbuchung bei Bankabgang.

Buchungslogik gemäß §28 WEG: Aufwand entsteht erst beim Bankabgang,
niemals vorher.
"""
import logging
from decimal import Decimal
from datetime import date

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Ausnahmen
# ---------------------------------------------------------------------------

class KontoNichtImWJException(Exception):
    """
    Wird geworfen, wenn ein Split-Konto nicht im aktuellen WJ / Objekt
    gefunden werden kann. Buchung wird abgebrochen, OP bleibt offen.
    """
    pass


# ---------------------------------------------------------------------------
# Hilfsfunktionen
# ---------------------------------------------------------------------------

def bestimme_aktives_wj(objekt, datum: date) -> int:
    """
    Gibt das 'aktive' Wirtschaftsjahr als Integer zurück.
    Da wirtschaftsjahr ein IntegerField ist (Jahrezahl), ist das
    einfach das Jahr des Buchungsdatums.
    """
    return datum.year


def _hole_wirtschaftsjahr(objekt, jahr: int):
    """
    Löst das Wirtschaftsjahr-Objekt (FK-Ziel von Buchung.wirtschaftsjahr) zum
    gegebenen Objekt/Jahr auf. Raises KontoNichtImWJException wenn kein WJ
    für dieses Jahr existiert.
    """
    from apps.objekte.models import Wirtschaftsjahr
    wj = Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=jahr).first()
    if not wj:
        raise KontoNichtImWJException(
            f"Kein Wirtschaftsjahr {jahr} im Objekt '{objekt.bezeichnung}' gefunden."
        )
    return wj


def _finde_konto(objekt, kontonummer: str, jahr: int = None):
    """
    Sucht das Konto mit der gegebenen Kontonummer im Objekt.

    `jahr` ist das Jahr des Buchungsdatums. Konten sind jahresgebunden — ohne
    Jahr trifft die Suche ein beliebiges Wirtschaftsjahr, und die Buchung hängt
    am Kontoblatt des falschen Jahres. Fehlt das Konto im Buchungsjahr, ist das
    ein Fehler im Kontenplan und kein Grund, in ein anderes Jahr auszuweichen.

    Raises KontoNichtImWJException wenn nicht gefunden.
    """
    from apps.konten.models import Konto
    qs = Konto.objects.filter(
        wirtschaftsjahr__objekt=objekt,
        kontonummer=kontonummer,
        aktiv=True,
    )
    if jahr:
        qs = qs.filter(wirtschaftsjahr__jahr=jahr)
    konto = qs.first()
    if not konto:
        im_jahr = f' im Wirtschaftsjahr {jahr}' if jahr else ''
        raise KontoNichtImWJException(
            f"Konto {kontonummer} im Objekt '{objekt.bezeichnung}'{im_jahr} nicht "
            f"gefunden oder inaktiv. Bitte Kontenplan prüfen."
        )
    return konto


def _bestimme_bank_sachkonto(kontoumsatz, objekt):
    """
    Ermittelt das Buchungs-Sachkonto für das Bankkonto des Umsatzes.
    Bewirtschaftungskonto → 18000, Rücklagenkonto → 18911.
    Sucht zuerst nach dem Standard-Kontonummer, dann nach beliebigem
    Konto im 18xxx-Bereich das zum Bankkonto gehört.

    Immer im Wirtschaftsjahr des Umsatzdatums — Konten sind jahresgebunden,
    und beide Beine einer Buchung müssen im selben Kontenrahmen liegen.
    """
    from apps.konten.models import Konto

    jahr = kontoumsatz.buchungsdatum.year if kontoumsatz.buchungsdatum else None
    basis = Konto.objects.filter(wirtschaftsjahr__objekt=objekt, aktiv=True)
    if jahr:
        basis = basis.filter(wirtschaftsjahr__jahr=jahr)

    bankkonto = kontoumsatz.bankkonto
    if bankkonto:
        ziel_nr = '18000' if bankkonto.konto_typ == 'bewirtschaftung' else '18911'
        konto = basis.filter(kontonummer=ziel_nr).first()
        if konto:
            return konto

    # Fallback: erstes Bank-Konto im Objekt (18000–18999)
    konto = basis.filter(
        kontonummer__gte='18000',
        kontonummer__lte='18999',
    ).first()

    if not konto:
        im_jahr = f' im Wirtschaftsjahr {jahr}' if jahr else ''
        raise KontoNichtImWJException(
            f"Kein Bank-Sachkonto (18xxx) im Objekt '{objekt.bezeichnung}'{im_jahr} gefunden."
        )
    return konto


def _naechste_belegnr_wkz(objekt, datum: date) -> str:
    """Erzeugt eine fortlaufende WKZ-Belegnummer im Schema WKZ-JJJJ-NNNNN."""
    from apps.buchhaltung.models import Buchung
    prefix = f"WKZ-{datum.year}-"
    last = (
        Buchung.objects
        .filter(belegnr__startswith=prefix, objekt=objekt)
        .order_by('-belegnr')
        .values_list('belegnr', flat=True)
        .first()
    )
    try:
        lfd = int(last.rsplit('-', 1)[-1]) + 1 if last else 1
    except (ValueError, AttributeError):
        lfd = 1
    return f"{prefix}{lfd:05d}"


def _buche_lieferant_ueber_kreditorkonto(
    *, objekt, wj, jahr, kreditor, split_konten, belegnr, datum,
    zahl_haben_konto, zahl_text, erstellt_von,
):
    """
    Bucht einen Lieferanten-Zahlvorgang als flache Doppik über das
    Kreditorkonto (70xxx) — ein Datensatz je Buchungssatz, ohne Parent/Teil-
    Struktur:

        je Split:  Soll <Aufwand 50xxx> / Haben 70xxx   (Verbindlichkeit)
        Zahlung:   Soll 70xxx           / Haben <zahl_haben_konto>  (Ausgleich)

    `zahl_haben_konto` ist bei Lastschrift/Bankabgang das Bank-Sachkonto
    (18xxx), beim Überweisungs-Pfad das Clearing 13600. So erscheint der
    Vorgang vollständig im Kreditor-Kontoblatt (Haben = Verbindlichkeit,
    Soll = Ausgleich) und saldiert dort auf 0, während Aufwands- und
    Bankkonto exakt wie zuvor bebucht werden.

    split_konten: Liste von (soll_konto, betrag, buchungstext).

    Returns (verbindlichkeit_erste, zahlung). Die Zahlung trägt die Gegenseite
    (Bank/Clearing) und ist die Ausgleichs-/Rückgabebuchung — Aufrufer hängen
    daran bank_match_buchung / KreditorOP.zahlung_buchung.
    """
    from apps.buchhaltung.models import Buchung
    from apps.rechnungen.services.rechnung_op_service import get_or_create_kreditor_konto

    k_kreditor = get_or_create_kreditor_konto(kreditor, objekt, jahr=jahr)
    gesamt = sum(betrag for _, betrag, _ in split_konten)

    def _b(soll, haben, betrag, text, verwendungszweck=''):
        return Buchung.objects.create(
            objekt=objekt, soll_konto=soll, haben_konto=haben, betrag=betrag,
            buchungsdatum=datum, belegdatum=datum, belegnr=belegnr,
            buchungstext=text, verwendungszweck=verwendungszweck,
            wirtschaftsjahr=wj, wirtschaftsjahr_nr=jahr,
            status='festgeschrieben', erstellt_von=erstellt_von,
        )

    # 1) Aufwand + Kreditor-Verbindlichkeit je Split: Soll Aufwand / Haben 70xxx
    verbindlichkeit_erste = None
    for soll_konto, betrag, text in split_konten:
        b = _b(soll_konto, k_kreditor, betrag, text)
        verbindlichkeit_erste = verbindlichkeit_erste or b

    # 2) Zahlung/Ausgleich: Soll 70xxx / Haben Bank (bzw. Clearing)
    zahlung = _b(k_kreditor, zahl_haben_konto, gesamt, zahl_text, verwendungszweck=zahl_text)
    return verbindlichkeit_erste, zahlung


# ---------------------------------------------------------------------------
# Hauptfunktionen
# ---------------------------------------------------------------------------

@transaction.atomic
def verbuche_ueberweisung_veranlasst(wkz_op, faelligkeitsdatum, user=None) -> 'Buchung':
    """
    Überweisungs-WKZ: bei Zahlungsveranlassung (Zahlungslauf) wird der Aufwand
    erfasst und der Ausgang aufs Zahlungsausgang-Clearing 13600 gelegt:

        Soll <Aufwand je Split> / Haben 13600

    Der spätere Bankabgang der Sammelüberweisung stellt 13600 glatt
    (Soll 13600 / Haben Bank). Strikt im WJ des Fälligkeitsdatums.
    Idempotent: tut nichts, wenn der KreditorOP bereits ausgeglichen ist.

    Returns: die erzeugte Parent-Buchung (oder die bestehende bei Idempotenz).
    """
    from apps.buchhaltung.models import Buchung
    from apps.konten.models import Konto
    from apps.objekte.models import Wirtschaftsjahr

    vorlage = wkz_op.vorlage
    objekt = vorlage.objekt
    kop = wkz_op.kreditor_op
    if kop and kop.status == 'bezahlt':
        return kop.zahlung_buchung  # bereits veranlasst/gebucht

    jahr = faelligkeitsdatum.year
    wj = Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=jahr).first()
    if not wj:
        raise ValueError(f'Kein Wirtschaftsjahr {jahr} am Objekt {objekt} — Überweisung nicht buchbar.')

    def _konto(nr):
        k = Konto.objects.filter(wirtschaftsjahr=wj, kontonummer=nr, aktiv=True).first()
        if not k:
            raise KontoNichtImWJException(f'Konto {nr} nicht im WJ {jahr} des Objekts.')
        return k

    k13600 = _konto('13600')
    # Kreditorkonto (70xxx) — wie bei Rechnungen bei Bedarf im WJ anlegen
    from apps.rechnungen.services.rechnung_op_service import get_or_create_kreditor_konto
    k_kreditor = get_or_create_kreditor_konto(vorlage.kreditor, objekt, jahr=jahr)

    splits = list(vorlage.splits.all().order_by('reihenfolge'))
    if not splits:
        raise ValueError(f'Vorlage {vorlage.id} hat keine Splits — Verbuchung nicht möglich.')
    split_konten = [(s, _konto(s.kontonummer)) for s in splits]

    belegnr = _naechste_belegnr_wkz(objekt, faelligkeitsdatum)
    erstellt_von = user or _system_user()
    gesamt = sum(s.betrag for s in splits)
    periode = wkz_op.periode_von.strftime('%m/%Y')

    def _buchung(soll, haben, betrag, text):
        return Buchung.objects.create(
            objekt=objekt, soll_konto=soll, haben_konto=haben, betrag=betrag,
            buchungsdatum=faelligkeitsdatum, belegdatum=faelligkeitsdatum, belegnr=belegnr,
            buchungstext=text, wirtschaftsjahr=wj, wirtschaftsjahr_nr=jahr,
            status='festgeschrieben', erstellt_von=erstellt_von,
        )

    # 1) Aufwand + Kreditor-Verbindlichkeit je Split: Soll Aufwand / Haben 70xxx
    verbindlichkeit = None
    for split, soll_konto in split_konten:
        b = _buchung(soll_konto, k_kreditor, split.betrag,
                     f"{vorlage.bezeichnung} {periode} — {split.bezeichnung or soll_konto.kontoname}")
        verbindlichkeit = verbindlichkeit or b
    # 2) Zahlung: Soll 70xxx / Haben 13600 — gleicht den Kreditor-OP aus
    zahlung = _buchung(k_kreditor, k13600, gesamt,
                       f"{vorlage.bezeichnung} {periode} — Überweisung veranlasst (Ausgleich {k_kreditor.kontonummer})")

    if kop:
        kop.betrag_offen = Decimal('0')
        kop.status = 'bezahlt'
        kop.buchung = kop.buchung or verbindlichkeit
        kop.zahlung_buchung = zahlung
        kop.save(update_fields=['betrag_offen', 'status', 'buchung', 'zahlung_buchung'])

    # Überweisungs-WKZ gilt mit gebuchtem Aufwand + Zahlung (→13600) als erledigt.
    # Der aggregierte Bankabgang (Sammelüberweisung) ist reine Treasury-Sache und
    # klärt 13600, nicht die einzelne WKZ-OP. Terminal setzen, damit sie nicht als
    # offen erscheint und nicht erneut per Bank-Match gezogen wird.
    wkz_op.status = 'bankabgang_erfolgt'
    wkz_op.bank_match_buchung = zahlung
    wkz_op.save(update_fields=['status', 'bank_match_buchung'])

    logger.info('WKZ-Überweisung veranlasst: WKZ-OP %s, %s €, WJ %s — Soll Aufwand/Haben %s, Soll %s/Haben 13600',
                wkz_op.id, gesamt, jahr, k_kreditor.kontonummer, k_kreditor.kontonummer)
    return zahlung


@transaction.atomic
def verbuche_wkz_lastschrift_bankabgang(wkz_op, kontoumsatz, user=None) -> 'Buchung':
    """
    Lastschrift-WKZ: Der Bankabgang aus dem camt bucht Aufwand und Zahlung
    über das Kreditorkonto (70xxx) und schließt die OP:

        je Split:  Soll <Aufwand> / Haben 70xxx
        Zahlung:   Soll 70xxx     / Haben Bank (18xxx)

    Bei Lastschrift ist das Geld bereits abgeflossen — die Zahlung geht direkt
    gegen die Bank (kein Clearing 13600). Strikt im WJ des Umsatzdatums;
    schließt WKZ-OP + KreditorOP.

    Returns: die Zahlungs-/Ausgleichsbuchung (trägt die Bank-Seite).
    """
    from apps.konten.models import Konto
    from apps.objekte.models import Wirtschaftsjahr

    vorlage = wkz_op.vorlage
    objekt = vorlage.objekt
    datum = kontoumsatz.buchungsdatum
    jahr = datum.year
    wj = Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=jahr).first()
    if not wj:
        raise ValueError(f'Kein Wirtschaftsjahr {jahr} am Objekt {objekt}.')

    def _k(nr):
        k = Konto.objects.filter(wirtschaftsjahr=wj, kontonummer=nr, aktiv=True).first()
        if not k:
            raise KontoNichtImWJException(f'Konto {nr} nicht im WJ {jahr} des Objekts.')
        return k

    bk = kontoumsatz.bankkonto
    bank_nr = '18911' if (bk and bk.konto_typ == 'ruecklage') else '18000'
    bank = _k(bank_nr)

    splits = list(vorlage.splits.all().order_by('reihenfolge'))
    if not splits:
        raise ValueError(f'Vorlage {vorlage.id} hat keine Splits — Verbuchung nicht möglich.')
    belegnr = _naechste_belegnr_wkz(objekt, datum)
    erstellt_von = user or _system_user()
    periode = wkz_op.periode_von.strftime('%m/%Y')
    split_konten = [
        (_k(s.kontonummer), s.betrag,
         f"{vorlage.bezeichnung} {periode} — {s.bezeichnung or s.kontonummer}")
        for s in splits
    ]
    zahl_text = f"{vorlage.bezeichnung} {periode} — Lastschrift (Ausgleich Kreditor)"

    verbindlichkeit, zahlung = _buche_lieferant_ueber_kreditorkonto(
        objekt=objekt, wj=wj, jahr=jahr, kreditor=vorlage.kreditor,
        split_konten=split_konten, belegnr=belegnr, datum=datum,
        zahl_haben_konto=bank, zahl_text=zahl_text, erstellt_von=erstellt_von,
    )

    wkz_op.status = 'bankabgang_erfolgt'
    wkz_op.bank_match_buchung = zahlung
    wkz_op.save(update_fields=['status', 'bank_match_buchung'])
    kop = wkz_op.kreditor_op
    if kop:
        kop.betrag_offen = Decimal('0')
        kop.status = 'bezahlt'
        kop.buchung = kop.buchung or verbindlichkeit
        kop.zahlung_buchung = zahlung
        kop.save(update_fields=['betrag_offen', 'status', 'buchung', 'zahlung_buchung'])

    logger.info('WKZ-Lastschrift-Bankabgang: WKZ-OP %s, %s €, WJ %s über Kreditorkonto (Haben %s)',
                wkz_op.id, zahlung.betrag, jahr, bank.kontonummer)
    return zahlung


@transaction.atomic
def verbuche_bankabgang(wkz_op, kontoumsatz, user=None) -> 'Buchung':
    """
    Erzeugt die Kassenprinzip-Aufwandsbuchung beim Bankabgang.
    Splits werden gegen das aktive WJ (= buchungsjahr) über kontonummer aufgelöst.

    Buchungsbeispiel (Stadtwerke Q2 2026, 850 €):
        Soll  50100  Wasser               450,00   / Haben 70xxx Kreditor
        Soll  50200  Müllabfuhr           280,00   / Haben 70xxx Kreditor
        Soll  70xxx  Kreditor             850,00   / Haben 18000 Bank

    Returns: die Zahlungs-/Ausgleichsbuchung (trägt die Bank-Seite).
    """
    vorlage = wkz_op.vorlage
    objekt = vorlage.objekt
    bank_datum = kontoumsatz.buchungsdatum

    wj_jahr = bestimme_aktives_wj(objekt, bank_datum)
    wj = _hole_wirtschaftsjahr(objekt, wj_jahr)
    bank_konto = _bestimme_bank_sachkonto(kontoumsatz, objekt)

    # Splits auflösen
    splits = list(vorlage.splits.all().order_by('reihenfolge'))
    if not splits:
        raise ValueError(f"Vorlage {vorlage.id} hat keine Splits — Verbuchung nicht möglich.")

    periode = f"{wkz_op.periode_von.strftime('%m/%Y')}–{wkz_op.periode_bis.strftime('%m/%Y')}"
    split_konten = [
        (_finde_konto(objekt, split.kontonummer, jahr=bank_datum.year), split.betrag,
         f"{vorlage.bezeichnung} {periode} — {split.bezeichnung or split.kontonummer}")
        for split in splits
    ]
    belegnr = _naechste_belegnr_wkz(objekt, bank_datum)
    erstellt_von = user or _system_user()
    zahl_text = f"{vorlage.bezeichnung} {periode} — Bankabgang (Ausgleich Kreditor)"

    verbindlichkeit, zahlung = _buche_lieferant_ueber_kreditorkonto(
        objekt=objekt, wj=wj, jahr=wj_jahr, kreditor=vorlage.kreditor,
        split_konten=split_konten, belegnr=belegnr, datum=bank_datum,
        zahl_haben_konto=bank_konto, zahl_text=zahl_text, erstellt_von=erstellt_von,
    )

    # WKZ-OP abschließen
    wkz_op.status = 'bankabgang_erfolgt'
    wkz_op.bank_match_buchung = zahlung
    wkz_op.save(update_fields=['status', 'bank_match_buchung'])

    # KreditorOP ausgleichen
    op = wkz_op.kreditor_op
    op.betrag_offen = Decimal('0')
    op.status = 'bezahlt'
    op.buchung = op.buchung or verbindlichkeit
    op.zahlung_buchung = zahlung
    op.save(update_fields=['betrag_offen', 'status', 'buchung', 'zahlung_buchung'])

    logger.info(
        "WKZ Bankabgang verbucht: WKZ-OP %s, Zahlung %s, Betrag %s, WJ %s über Kreditorkonto",
        wkz_op.id, zahlung.id, zahlung.betrag, wj_jahr
    )
    return zahlung


@transaction.atomic
def verbuche_mit_anpassung(
    wkz_op, kontoumsatz, splits_override: dict, user
) -> 'Buchung':
    """
    Verbuchung mit abweichendem Bankbetrag — Buchhalter gibt angepasste
    Splitbeträge vor.

    splits_override: {kontonummer: Decimal-Betrag, ...}
    SUM(splits_override) muss == abs(kontoumsatz.betrag) sein.

    Bucht wie verbuche_bankabgang über das Kreditorkonto (70xxx).
    Returns: die Zahlungs-/Ausgleichsbuchung (trägt die Bank-Seite).
    """
    bank_betrag = abs(kontoumsatz.betrag)
    summe = sum(Decimal(str(v)) for v in splits_override.values())
    if abs(summe - bank_betrag) > Decimal('0.01'):
        raise ValueError(
            f"Splits-Summe {summe} stimmt nicht mit Bankabgang {bank_betrag} überein."
        )

    vorlage = wkz_op.vorlage
    objekt = vorlage.objekt
    bank_datum = kontoumsatz.buchungsdatum

    wj_jahr = bestimme_aktives_wj(objekt, bank_datum)
    wj = _hole_wirtschaftsjahr(objekt, wj_jahr)
    bank_konto = _bestimme_bank_sachkonto(kontoumsatz, objekt)

    periode = f"{wkz_op.periode_von.strftime('%m/%Y')}–{wkz_op.periode_bis.strftime('%m/%Y')}"
    # Split-Konten auflösen
    split_konten = []
    for kontonummer, betrag in splits_override.items():
        konto = _finde_konto(objekt, str(kontonummer), jahr=bank_datum.year)
        split_konten.append(
            (konto, Decimal(str(betrag)),
             f"{vorlage.bezeichnung} {periode} — {konto.kontoname}")
        )
    belegnr = _naechste_belegnr_wkz(objekt, bank_datum)
    zahl_text = f"{vorlage.bezeichnung} {periode} — Bankabgang/Anpassung (Ausgleich Kreditor)"

    verbindlichkeit, zahlung = _buche_lieferant_ueber_kreditorkonto(
        objekt=objekt, wj=wj, jahr=wj_jahr, kreditor=vorlage.kreditor,
        split_konten=split_konten, belegnr=belegnr, datum=bank_datum,
        zahl_haben_konto=bank_konto, zahl_text=zahl_text, erstellt_von=user,
    )

    abweichung = bank_betrag - vorlage.betrag_gesamt
    wkz_op.status = 'abweichend_geklaert'
    wkz_op.bank_match_buchung = zahlung
    wkz_op.abweichung_betrag = abweichung
    wkz_op.klaerungs_grund = f"Anpassung beim Bank-Match durch {user}"
    wkz_op.save(update_fields=[
        'status', 'bank_match_buchung', 'abweichung_betrag', 'klaerungs_grund'
    ])

    op = wkz_op.kreditor_op
    op.betrag_offen = Decimal('0')
    op.status = 'bezahlt'
    op.buchung = op.buchung or verbindlichkeit
    op.zahlung_buchung = zahlung
    op.save(update_fields=['betrag_offen', 'status', 'buchung', 'zahlung_buchung'])

    logger.info(
        "WKZ Bankabgang mit Anpassung verbucht: WKZ-OP %s, Abweichung %s, durch %s über Kreditorkonto",
        wkz_op.id, abweichung, user
    )
    return zahlung


def _system_user():
    """Gibt den ersten Superuser zurück (für automatische System-Buchungen)."""
    from django.contrib.auth import get_user_model
    User = get_user_model()
    return User.objects.filter(is_superuser=True).first()
