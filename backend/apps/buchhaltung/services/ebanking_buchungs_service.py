"""
E-Banking Verbuchungsservice (Phase C).

verbuche() schreibt im Hauptbuch eine Buchung und setzt den Kontoumsatz auf 'verbucht'.

Vorzeichen-Logik:
  Betrag > 0 (Eingang):  Soll Bank   / Haben Gegenkonto
  Betrag < 0 (Ausgang):  Soll Gegen. / Haben Bank
"""
import logging
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

# Erloes-/USt-Konten der Mietbuchhaltung: Eingaenge duerfen dort nie direkt ueber den
# E-Banking-Sachkonto-Zweig landen (OP bliebe offen / doppelter Erloes), sondern nur ueber
# die Mietzahlung am Mieterkonto. Zusaetzlich gelten alle Konten, die in einer
# MietSollstellungPosition als erloeskonto/ust_konto vorkommen.
MIET_ERLOES_KONTONUMMERN = ('41500', '41600', '1776')
MSG_EINGANG_NUR_UEBER_MIETERKONTO = 'Mietzahlungen nur über das Mieterkonto buchen.'

# USt-Verrechnungskonten (Stufe 5a-2b, E7): in ZH/SEV-Objekten weder Eingang noch Ausgang ueber den generischen
# Sachkonto-Weg. 1776/1576 werden nur ueber die USt-Voranmeldung bebucht (Verrechnung), 1780 beidseitig nur ueber die
# Finanzamt-Zahlung — unabhaengig von ``direktes_buchen``. In WEG-Objekten sind es normale Sachkonten (F8).
KONTO_FINANZAMT_NR = '1780'
UST_STEUERKONTEN_NUMMERN = ('1776', '1576')
UST_VERRECHNUNGS_KONTONUMMERN = UST_STEUERKONTEN_NUMMERN + (KONTO_FINANZAMT_NR,)
MSG_UST_KONTO_NUR_UEBER_VORANMELDUNG = (
    'Die Konten Umsatzsteuer (1776) und Vorsteuer (1576) werden nicht über Bankumsätze gebucht — '
    'die Verrechnung erfolgt über die Umsatzsteuer-Voranmeldung.'
)
MSG_FINANZAMT_NUR_UEBER_FINANZAMT_ZAHLUNG = (
    'Das Verrechnungskonto Finanzamt (1780) wird nur über die Zahlung bzw. Erstattung zur '
    'Umsatzsteuer-Voranmeldung gebucht (Buchungstyp „USt-Zahlung ans Finanzamt“), nicht über das Sachkonto.'
)
MSG_MIETZAHLUNG_STORNO_AM_MIETERKONTO = 'Mietzahlungen werden am Mieterkonto storniert.'
MSG_GUTHABEN_AUSZAHLUNG_STORNO_AM_MIETERKONTO = 'Guthaben-Auszahlungen am Mieterkonto stornieren.'
MSG_RUECKLASTSCHRIFT_NICHT_STORNIERBAR = (
    'Rücklastschrift – nicht stornierbar. Die Rückbuchung einer Mieter-Lastschrift kann nicht storniert werden.'
)


def _objekt_typ_des_kontos(konto, objekt_id=None):
    """Objekttyp (ZH/SEV/WEG ...) des Objekts, zu dem das Konto gehoert; None wenn nicht ermittelbar."""
    from apps.objekte.models import Objekt

    if konto.wirtschaftsjahr_id is not None:
        objekt_id = konto.wirtschaftsjahr.objekt_id
    if objekt_id is None:
        return None
    return Objekt.objects.filter(pk=objekt_id).values_list('objekt_typ', flat=True).first()


def ist_miet_erloes_konto(konto, objekt_id=None) -> bool:
    """True, wenn ``konto`` ein Mieterloes-/USt-Konto ist (Vergleich ueber Kontonummer im Objekt).

    Die FESTE Liste (41500/41600/1776) gilt nur in Mietobjekten (ZH/SEV); in WEG-Objekten sind
    diese Nummern ganz normale Sachkonten (F8). Ist der Objekttyp nicht ermittelbar, gilt die Liste
    vorsichtshalber. Die Positionsabfrage (Konten, die eine Sollstellungsposition als
    Erloes-/USt-Konto nutzt) bleibt unabhaengig davon bestehen.
    """
    if konto is None:
        return False
    if konto.kontonummer in MIET_ERLOES_KONTONUMMERN:
        from apps.buchhaltung.services.miet_sollstellung_service import MIETOBJEKT_TYPEN
        objekt_typ = _objekt_typ_des_kontos(konto, objekt_id)
        if objekt_typ is None or objekt_typ in MIETOBJEKT_TYPEN:
            return True
    if konto.wirtschaftsjahr_id is not None:
        objekt_id = konto.wirtschaftsjahr.objekt_id
    if objekt_id is None:
        return False
    from django.db.models import Q
    from apps.buchhaltung.models import MietSollstellungPosition
    return MietSollstellungPosition.objects.filter(
        sollstellung__objekt_id=objekt_id,
    ).filter(
        Q(erloeskonto__kontonummer=konto.kontonummer) | Q(ust_konto__kontonummer=konto.kontonummer)
    ).exists()


def ist_ust_verrechnungskonto_gesperrt(konto, objekt_id=None) -> bool:
    """True, wenn ``konto`` (1776/1576/1780) in einem Mietobjekt (ZH/SEV) fuer den Sachkonto-Weg gesperrt ist (E7).

    Wie bei ``ist_miet_erloes_konto``: gilt nur in ZH/SEV; ist der Objekttyp nicht ermittelbar, gilt die Sperre
    vorsichtshalber. WEG-Objekte bleiben unberuehrt (F8).
    """
    if konto is None or konto.kontonummer not in UST_VERRECHNUNGS_KONTONUMMERN:
        return False
    from apps.buchhaltung.services.miet_sollstellung_service import MIETOBJEKT_TYPEN
    objekt_typ = _objekt_typ_des_kontos(konto, objekt_id)
    return objekt_typ is None or objekt_typ in MIETOBJEKT_TYPEN


def pruefe_nicht_auf_ust_verrechnungskonto(gegenkonto, objekt_id=None) -> None:
    """Riegel fuer Bankbuchungen in BEIDE Richtungen: kein 1776/1576/1780 als Gegenkonto in ZH/SEV (E7)."""
    if ist_ust_verrechnungskonto_gesperrt(gegenkonto, objekt_id):
        raise ValidationError(
            MSG_FINANZAMT_NUR_UEBER_FINANZAMT_ZAHLUNG if gegenkonto.kontonummer == KONTO_FINANZAMT_NR
            else MSG_UST_KONTO_NUR_UEBER_VORANMELDUNG
        )


def pruefe_eingang_nicht_auf_miet_erloes(gegenkonto, objekt_id=None) -> None:
    """Riegel fuer Bankeingaenge: Gegenkonto darf kein Mieterloes-/USt-Konto sein."""
    if ist_miet_erloes_konto(gegenkonto, objekt_id):
        raise ValidationError(MSG_EINGANG_NUR_UEBER_MIETERKONTO)


def _buchungstext(ku, gk, ev, kr) -> str:
    parts = []
    if kr:
        name = kr.firmenname or f"{kr.vorname or ''} {kr.nachname or ''}".strip()
        if name:
            parts.append(name)
    if ev:
        einheit_nr = getattr(getattr(ev, 'einheit', None), 'einheit_nr', None)
        if einheit_nr:
            parts.append(f"WE{einheit_nr}")
    if ku.verwendungszweck:
        parts.append(ku.verwendungszweck[:60])
    return ' — '.join(p for p in parts if p) or 'Banktransaktion'


def _ermittle_wirtschaftsjahr_fuer_datum(objekt, datum, strikt=False):
    """
    Gibt das Wirtschaftsjahr zurück das zum angegebenen Datum passt (nach Jahr).

    strikt=True (camt-Verbuchung): NUR das WJ des Datums — Bankumsätze werden
    immer am Datum aus der Datei gebucht und dürfen nie in einem anderen
    Wirtschaftsjahr landen. Fehlt das WJ → ValidationError.
    strikt=False (z.B. Storno zum Tagesdatum): Fallback auf offenes/neuestes WJ.
    """
    from apps.objekte.models import Wirtschaftsjahr
    if not objekt or not datum:
        return None
    wj = Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=datum.year).first()
    if wj or strikt is False:
        return wj or (
            Wirtschaftsjahr.objects.filter(objekt=objekt, status='offen').order_by('-jahr').first()
            or Wirtschaftsjahr.objects.filter(objekt=objekt).order_by('-jahr').first()
        )
    raise ValidationError(
        f"Kein Wirtschaftsjahr {datum.year} für Objekt {objekt} vorhanden — "
        f"Bankumsatz vom {datum} kann nicht in ein anderes WJ gebucht werden."
    )


def _ermittle_wirtschaftsjahr(ku):
    """WJ strikt zum Umsatzdatum (camt) — nie ein anderes Wirtschaftsjahr."""
    return _ermittle_wirtschaftsjahr_fuer_datum(ku.objekt, ku.buchungsdatum, strikt=True) if ku.objekt else None


def _ermittle_bank_sachkonto(ku):
    """
    Findet das Sachkonto 18xxx des Bankkontos, zu dem der Umsatz gehört
    (ku.bankkonto wird beim camt-Import per IBAN gesetzt):
      bewirtschaftung → 18000, ruecklage → 18911.
    Strikt im Wirtschaftsjahr des Umsatzdatums — Bankumsätze werden immer
    am Datum aus der Datei gegen das Konto dieses WJ gebucht.
    """
    from apps.konten.models import Konto

    if ku.objekt is None:
        return None

    if ku.bankkonto and ku.bankkonto.konto_typ == 'ruecklage':
        kontonummern = ['18911', '18000']
    else:
        kontonummern = ['18000', '18911']

    buchungs_jahr = ku.buchungsdatum.year if ku.buchungsdatum else None

    for knr in kontonummern:
        qs = Konto.objects.filter(
            wirtschaftsjahr__objekt=ku.objekt,
            kontonummer=knr,
            aktiv=True,
        )
        if buchungs_jahr:
            # NUR das WJ des Umsatzdatums — kein Fallback in ein anderes Jahr
            konto = qs.filter(wirtschaftsjahr__jahr=buchungs_jahr).first()
            if konto:
                return konto
        else:
            konto = qs.order_by('-wirtschaftsjahr__jahr').first()
            if konto:
                return konto
    return None


@transaction.atomic
def verbuche(ku, verbucht_von,
             gegenkonto=None,
             eigentumsverhaeltnis=None,
             kreditor=None,
             notiz: str = "",
             kreditor_op_id=None):
    """
    Verbucht einen Kontoumsatz im Hauptbuch.

    Optionale Parameter überschreiben erkannte Werte (manueller Eingriff).
    Gibt die erzeugte Buchung zurück.
    """
    from apps.buchhaltung.models import Buchung, Kontoumsatz

    # Stufe 4f-8a (W5): Kontoumsatz unter Sperre laden und den Status UNTER der Sperre pruefen — sonst koennen zwei Pfade (z. B.
    # Kautionseingang und Sachkonto-Buchung) denselben Umsatz parallel verbuchen. Sonst verhaltensneutral: nur der Status wird vom
    # gesperrten Stand uebernommen (uebrige Felder des uebergebenen Objekts bleiben unveraendert).
    gesperrt_status = (
        Kontoumsatz.objects.select_for_update(of=('self',)).values_list('status', flat=True).get(pk=ku.pk)
    )
    ku.status = gesperrt_status

    if ku.status == 'verbucht':
        raise ValidationError("Kontoumsatz ist bereits verbucht.")
    if ku.status == 'storniert':
        raise ValidationError("Kontoumsatz ist storniert.")

    gk = gegenkonto or ku.erkannt_gegenkonto
    ev = eigentumsverhaeltnis or ku.erkannt_eigentumsverhaeltnis
    kr = kreditor or ku.erkannt_kreditor

    if not gk:
        raise ValidationError(
            "Gegenkonto fehlt — bitte erst wählen oder bestätigen."
        )

    # Validierungen
    if gk.kontoart == 'summierung':
        raise ValidationError(
            f"Konto {gk.kontonummer} ist ein Summierungskonto — nicht direkt buchbar."
        )
    # Riegel (unabhängig von direktes_buchen, gilt für alle Aufrufer inkl. Auto-Booking):
    # Eingänge auf Mieterlös-/USt-Konten nur über die Mietzahlung am Mieterkonto.
    # Ausgänge (Korrekturen) auf Erlöskonten bleiben unberührt; 1776/1576/1780 sind unten in beide Richtungen gesperrt.
    if ku.betrag > 0:
        pruefe_eingang_nicht_auf_miet_erloes(gk, ku.objekt_id)
    # Stufe 5a-2b (E7): 1776/1576/1780 in ZH/SEV in beide Richtungen nur ueber Voranmeldung bzw. Finanzamt-Zahlung.
    pruefe_nicht_auf_ust_verrechnungskonto(gk, ku.objekt_id)
    # Stufe 4f-8a: Kautionskonto 1650 in ZH/SEV in beide Richtungen nur ueber die Mietkaution (Eingang/Eroeffnung/Storno).
    from apps.buchhaltung.services.miet_kaution_sperre_service import pruefe_nicht_auf_kautionskonto
    pruefe_nicht_auf_kautionskonto(gk, ku.objekt_id)

    # Kreditorkonten (70xxx) sind über den OP-Ausgleich buchbar (siehe unten,
    # _versuche_op_ausgleich) — auch wenn direktes_buchen=False. Daher zulassen.
    # Ebenso buchbar: Aufwandskonten 50000–55999 (gleiche Konvention wie im
    # Rechnungs-Modul, siehe rechnungen/views.py) sowie die Bank-Verrechnungs-
    # konten 13600 (Zahlungsausgang) und 13650 (Zahlungseingang): sie werden
    # gerade über die Bankseite gebucht (Sammelüberweisung → 13600, Sammel-
    # lastschrift → 13650).
    _gk_nr = int(gk.kontonummer) if gk.kontonummer.isdigit() else None
    CLEARING_KONTEN = {'13600', '13650'}
    # Rücklagen-Bestandskonten 09911–09931 (eines je Rücklage, Suffix
    # .911–.931): Jede Bewegung auf einem Rücklagen-Bankkonto — Habenzinsen,
    # Kapitalertragsteuer, Solidaritätszuschlag, Bankgebühren — gehört gegen
    # das Bestandskonto der Rücklage, damit Bankkonto und Bestandskonto
    # deckungsgleich bleiben und der Rücklagen-Ausweis aufgeht. Das ist wie
    # bei 13600/13650 eine Buchung über die Bankseite, nicht das direkte
    # Bebuchen eines Sachkontos — deshalb hier statt über direktes_buchen:
    # das Flag würde die Konten auch in die Rechnungs-Freigabe spülen.
    ist_ruecklagen_bestandskonto = (
        gk.kontonummer.startswith('099')
        and _gk_nr is not None
        and 9911 <= _gk_nr <= 9931
    )
    if not (gk.direktes_buchen
            or gk.kontonummer.startswith('70')
            or (_gk_nr is not None and 50000 <= _gk_nr <= 55999)
            or gk.kontonummer in CLEARING_KONTEN
            or ist_ruecklagen_bestandskonto):
        raise ValidationError(
            f"Konto {gk.kontonummer} ist nicht direkt buchbar "
            f"(direktes_buchen=False, kein Kreditorkonto 70xxx, außerhalb 50000–55999, "
            f"kein Verrechnungskonto 13600/13650, kein Rücklagen-Bestandskonto 099xx)."
        )
    if ku.objekt:
        from apps.konten.models import Konto
        gleich_objekt = Konto.objects.filter(
            pk=gk.pk,
            wirtschaftsjahr__objekt=ku.objekt,
        ).exists()
        if not gleich_objekt:
            raise ValidationError(
                f"Konto {gk.kontonummer} gehört nicht zu Objekt {ku.objekt}."
            )

    bank_konto = _ermittle_bank_sachkonto(ku)
    if not bank_konto:
        raise ValidationError(
            "Kein Bank-Sachkonto (18xxx) für dieses Objekt gefunden."
        )

    betrag_abs = abs(ku.betrag)

    if ku.betrag > 0:
        # Eingang: Soll Bank / Haben Gegenkonto
        soll_konto, haben_konto = bank_konto, gk
    else:
        # Ausgang: Soll Gegenkonto / Haben Bank
        soll_konto, haben_konto = gk, bank_konto

    buchungstext = _buchungstext(ku, gk, ev, kr)
    if notiz:
        buchungstext = f"{buchungstext} — {notiz[:60]}"

    wj = _ermittle_wirtschaftsjahr(ku)
    b = Buchung.objects.create(
        objekt=ku.objekt,
        betrag=betrag_abs,
        soll_konto=soll_konto,
        haben_konto=haben_konto,
        buchungsdatum=ku.buchungsdatum,
        belegdatum=ku.buchungsdatum,
        wirtschaftsjahr=wj,
        wirtschaftsjahr_nr=wj.jahr if wj else (ku.buchungsdatum.year if ku.buchungsdatum else None),
        buchungstext=buchungstext,
        verwendungszweck=ku.verwendungszweck,
        belegnr=f'EB-{ku.buchungsdatum.strftime("%Y%m%d")}-{str(ku.id)[:8].upper()}',
        status='festgeschrieben',
        erstellt_von=verbucht_von,
    )

    ku.status          = 'verbucht'
    ku.buchung         = b
    ku.verbucht_am     = timezone.now()
    ku.verbucht_von    = verbucht_von
    ku.erkannt_gegenkonto = gk
    if ev:
        ku.erkannt_eigentumsverhaeltnis = ev
    if kr:
        ku.erkannt_kreditor = kr
    if notiz:
        ku.notiz = notiz
    ku.save()

    # OP-Ausgleich wenn Kreditorkonto (70xxx)
    if gk.kontonummer.startswith('70'):
        _versuche_op_ausgleich(ku, b, gk, explizit_op_id=kreditor_op_id)

    return b


def _versuche_op_ausgleich(ku, buchung, kreditorkonto, explizit_op_id=None):
    """
    Wenn ein Kreditorkonto (70xxx) als Gegenkonto gebucht wird,
    versuchen wir den offenen OP auszugleichen (AUSGANG: Bezahlung einer Rechnung).
    Analog zu Phase 3 im OP_BUCHUNG-Workflow.

    Auto-Matching-Strategie (ohne explizite OP-Auswahl):
      1. Filter: objekt + betrag_offen + status offen/teilbezahlt + passender Kreditor
      2. Priorität: OP mit faellig_ab am nächsten zum Buchungsdatum (Datum-Match)
      3. Fallback: ältester OP zuerst (FIFO)
    """
    from apps.buchhaltung.models import KreditorOP
    from apps.rechnungen.models import Kreditor as KreditorModel

    if explizit_op_id:
        op = KreditorOP.objects.filter(
            pk=explizit_op_id,
            objekt=ku.objekt,
            status__in=('offen', 'teilbezahlt'),
        ).first()
    else:
        # Kreditor über Kontonummer ermitteln (70004 → kreditorennummer='70004')
        kreditor_obj = None
        if kreditorkonto:
            kreditor_obj = KreditorModel.objects.filter(
                kreditorennummer=kreditorkonto.kontonummer,
                aktiv=True,
            ).first()

        basis_qs = KreditorOP.objects.filter(
            objekt=ku.objekt,
            betrag_offen=abs(ku.betrag),
            status__in=('offen', 'teilbezahlt'),
        )
        if kreditor_obj:
            basis_qs = basis_qs.filter(kreditor=kreditor_obj)

        # Bevorzuge OP dessen faellig_ab dem Buchungsdatum am nächsten liegt
        if ku.buchungsdatum and basis_qs.exists():
            from django.db.models.functions import Abs
            from django.db.models import F, ExpressionWrapper, DurationField
            # Holen und Python-seitig sortieren (einfacher als DB-Funktion für DateField-Diff)
            kandidaten = list(basis_qs.order_by('faellig_ab'))
            buchdat = ku.buchungsdatum
            kandidaten.sort(key=lambda o: abs((o.faellig_ab - buchdat).days))
            op = kandidaten[0] if kandidaten else None
        else:
            op = basis_qs.order_by('faellig_ab').first()

    if not op:
        return

    op.zahlung_buchung = buchung
    op.betrag_offen = Decimal('0.00')
    op.status = 'bezahlt'
    op.save(update_fields=['zahlung_buchung', 'betrag_offen', 'status'])

    if op.rechnung:
        op.rechnung.status = 'bezahlt'
        op.rechnung.save(update_fields=['status'])

        # Aufwand aus dem Schwebekonto 15900 realisieren. Der Ausgleich über die
        # Bankseite ersetzt nur Phase 2 / Buchung 2 (Verbindlichkeit); ohne den
        # Nachtrag bliebe der Betrag auf 15900 stehen und das kontierte
        # Aufwandskonto leer — die Rechnung gälte als bezahlt, ohne je im
        # Aufwand aufzutauchen. Idempotent über rechnung.aufwand_buchung.
        try:
            from apps.rechnungen.services.rechnung_zahlung_service import (
                buche_aufwand_aus_schwebe,
            )
            buche_aufwand_aus_schwebe(
                op.rechnung, buchung.buchungsdatum, buchung.erstellt_von,
            )
        except Exception as exc:
            logger.warning(
                "Aufwandsnachtrag aus 15900 für Rechnung %s fehlgeschlagen: %s",
                op.rechnung_id, exc,
            )


def _storniere_miet_zahlung_hook(ku, begruendung: str, storniert_von):
    """E-Banking-Storno einer Mietzahlung: Umleitung auf ``storniere_miet_zahlung`` (Stufe 4a-3).

    Der generische Buchungs-Storno bleibt gesperrt (Riegel); hier wird die ganze Mietzahlung
    (Kopf, Teilbuchungen, Zuordnungen, Kontoumsatz-Verknuepfung) ueber den Mietzahlungs-Service
    gedreht. Der Kontoumsatz faellt danach auf offen/erkannt zurueck (nicht 'storniert').
    Rueckgabe: die Storno-Gegenbuchung der Kopfbuchung.
    """
    from apps.buchhaltung.models import MietZahlung
    from apps.buchhaltung.services.miet_zahlung_service import storniere_miet_zahlung

    zahlung = getattr(ku, 'miet_zahlung', None)
    if zahlung is None and ku.buchung_id:
        zahlung = MietZahlung.objects.filter(buchung_id=ku.buchung_id).first()
    if zahlung is None:
        if ku.buchung_id and MietZahlung.objects.filter(storno_buchung_id=ku.buchung_id, status='zurueckgegeben').exists():
            raise ValidationError(MSG_RUECKLASTSCHRIFT_NICHT_STORNIERBAR)
        raise ValidationError(MSG_MIETZAHLUNG_STORNO_AM_MIETERKONTO)
    zahlung = storniere_miet_zahlung(zahlung, (begruendung or '').strip() or 'E-Banking-Storno', storniert_von)
    return zahlung.storno_buchung


def _finanzamt_zahlung_zu_buchung(ku, original):
    """Die aktive Finanzamt-Zahlung (Stufe 5a-2b), deren Buchung der verbuchte Kontoumsatz ist; sonst None."""
    from apps.buchhaltung.models import UStFinanzamtZahlung

    return UStFinanzamtZahlung.objects.filter(buchung_id=original.pk, status='aktiv').first()


def _storniere_finanzamt_zahlung_hook(zahlung, begruendung: str, storniert_von):
    """E-Banking-Storno einer Finanzamt-Zahlung: Umleitung auf ``storniere_finanzamt_zahlung`` (Stufe 5a-2b).

    Der Kontoumsatz faellt danach auf offen/erkannt zurueck (nicht 'storniert'). Rueckgabe: die Gegenbuchung.
    """
    from apps.buchhaltung.services.ust_finanzamt_zahlung_service import storniere_finanzamt_zahlung

    zahlung = storniere_finanzamt_zahlung(zahlung, storniert_von, (begruendung or '').strip() or 'E-Banking-Storno')
    return zahlung.storno_buchung


def _storniere_miet_kaution_hook(ku, original, begruendung: str, storniert_von):
    """E-Banking-Storno einer Kautions-Buchung: Umleitung auf ``storniere_bewegung`` (Stufe 4f-8a/8b).

    Stornierbar sind Eingang, Zins (bei einer Sammelverteilung alle Zinsbewegungen des Kontoumsatzes gemeinsam), Rueckzahlung und die
    Aufteilung Kaution + Miete (beide Teile gemeinsam); der Kontoumsatz faellt danach auf offen/erkannt zurueck (nicht 'storniert').
    Rueckgabe: die erste Gegenbuchung.
    """
    from apps.buchhaltung.services.miet_kaution_service import storniere_bewegung

    bewegung = original.miet_kaution_bewegung
    storno = storniere_bewegung(bewegung, storniert_von, (begruendung or '').strip() or 'E-Banking-Storno')
    return storno.buchungen.order_by('erstellt_am').first()


@transaction.atomic
def storniere(ku, begruendung: str, storniert_von):
    """
    GoBD-konformes Storno einer verbuchten Bankbuchung.
    Erzeugt eine Storno-Buchung und setzt Status auf 'storniert'.
    """
    from apps.buchhaltung.models import Buchung

    if ku.status != 'verbucht':
        raise ValidationError("Nur verbuchte Kontoumsätze können storniert werden.")

    original = ku.buchung
    if not original:
        raise ValidationError("Keine Buchung zum Stornieren gefunden.")

    # Mietzahlungen: Umleitung auf den Mietzahlungs-Storno (der generische Storno bleibt gesperrt).
    if original.miet_zahlung_id or hasattr(ku, 'miet_zahlung'):
        return _storniere_miet_zahlung_hook(ku, begruendung, storniert_von)

    # Finanzamt-Zahlungen (Stufe 5a-2b): eigener Storno (Gegenbuchung zum Originaldatum, Zahlung 'storniert').
    finanzamt_zahlung = _finanzamt_zahlung_zu_buchung(ku, original)
    if finanzamt_zahlung is not None:
        return _storniere_finanzamt_zahlung_hook(finanzamt_zahlung, begruendung, storniert_von)

    # Mietkaution (Stufe 4f-8a/8b): Storno der Kautionsbewegung (Eingang, Zins, Rueckzahlung, Aufteilung) ueber den Kautionsservice.
    if original.miet_kaution_bewegung_id:
        return _storniere_miet_kaution_hook(ku, original, begruendung, storniert_von)

    # Guthaben-Auszahlung an den Mieter (GA-3): Buchung (und Storno-Gegenbuchung, auch beim Ruecklauf-Eingang) nur am Mieterkonto stornieren.
    from apps.buchhaltung.services.miet_guthaben_auszahlung_service import buchung_gehoert_zu_auszahlung
    if buchung_gehoert_zu_auszahlung(original.pk):
        raise ValidationError(MSG_GUTHABEN_AUSZAHLUNG_STORNO_AM_MIETERKONTO)

    storno_datum = timezone.now().date()
    storno_wj = _ermittle_wirtschaftsjahr_fuer_datum(ku.objekt, storno_datum)
    storno = Buchung.objects.create(
        objekt=ku.objekt,
        betrag=original.betrag,
        soll_konto=original.haben_konto,
        haben_konto=original.soll_konto,
        buchungsdatum=storno_datum,
        belegdatum=storno_datum,
        wirtschaftsjahr=storno_wj,
        wirtschaftsjahr_nr=storno_wj.jahr if storno_wj else storno_datum.year,
        buchungstext=f"Storno: {original.buchungstext[:80]} — {begruendung[:60]}",
        status='festgeschrieben',
        storno_von=original,
        erstellt_von=storniert_von,
    )

    original.status = 'storniert'
    original.save(update_fields=['status'])

    ku.status = 'storniert'
    ku.save(update_fields=['status'])

    return storno
