"""Betriebskostenabrechnung Mieter (Phase 6c-4): Abstimmung A-BK - NUR HINWEISE, rein lesend (schreibt nichts, sperrt nichts).

``bk_abstimmung(abrechnung)`` liefert eine Liste von Eintraegen ``{'kennung', 'titel', 'status', 'text', 'betrag'}`` (``status`` 'ok' | 'hinweis'); sie gehoert
nur zur AKTIVEN festen Version der Kette (verbucht/versendet), fuer alle anderen Staende ist die Liste leer.

* **A-BK1** Erloese im Hauptbuch gegen die umgelegten Mieteranteile (netto): Erloese 41600 (Vorauszahlungen, nur Sollstellungen mit Periode im Zeitraum und nur
  Vertraege der Abrechnung) + Saldo 41610 aller BK-Buchungen der Versionskette (Nachzahlungen, Gutschriften, Korrekturen, Stornos) + Altsystem-Vorauszahlungen
  (netto; bei steuerfreien Vertraegen netto + USt, denn dort sind die Kosten Brutto-Anteile) sollen die Summe der umgelegten Mieteranteile (``kosten_netto``) ergeben.
  Abweichungen sind erwartbar (Ist-Versteuerung: noch nicht bezahlte Forderungen sind noch nicht als Erloes gebucht; Saldovortraege mit Nebenkosten-Anteil;
  Korrekturen anderer Stellen) - deshalb nur ein Hinweis.
* **A-BK2** Kostenbasis: ändern sich die Buchungen der Kostenkonten nach der Verbuchung (``kostenbasis_hash`` gegen den aktuellen Stand), steht dort
  „Korrekturabrechnung prüfen“.
"""
from __future__ import annotations

from decimal import Decimal

from django.db.models import Q

from apps.buchhaltung.models import Buchung, MietBKMieterabrechnung, MietZahlungZuordnung

from .bk_stammdaten_service import _euro

D0 = Decimal('0.00')
STATUS_OK, STATUS_HINWEIS = 'ok', 'hinweis'
KONTO_VORAUSZAHLUNG = '41600'
KONTO_BK = '41610'
BA_NKVZ = '016'
STATUS_AKTIV = ('verbucht', 'versendet')


def _eintrag(kennung: str, titel: str, status: str, text: str, betrag=None) -> dict:
    return {'kennung': kennung, 'titel': titel, 'status': status, 'text': text, 'betrag': betrag}


def _saldo_auf_konto(buchungen_qs, kontonummer: str) -> Decimal:
    """Haben minus Soll der Beine auf ``kontonummer`` (Haben +, Soll -); jede Buchung hoechstens einmal (Entwuerfe zaehlen nicht)."""
    saldo = D0
    qs = buchungen_qs.exclude(status='entwurf').filter(Q(haben_konto__kontonummer=kontonummer) | Q(soll_konto__kontonummer=kontonummer)).distinct()
    for b in qs.select_related('haben_konto', 'soll_konto'):
        if b.haben_konto_id is not None and b.haben_konto.kontonummer == kontonummer:
            saldo += b.betrag
        if b.soll_konto_id is not None and b.soll_konto.kontonummer == kontonummer:
            saldo -= b.betrag
    return saldo


def _erloese_41600(abrechnung, vertrag_ids: list) -> Decimal:
    """Erloese auf 41600 aus den Vorauszahlungen (BA 016) mit Periode im Zeitraum: Soll-Methode ueber ``miet_sollstellung``, Ist-Methode ueber die Zuordnung
    (``buchung_netto``); jeweils samt Storno-Gegenbuchungen."""
    ersten = abrechnung.zeitraum_von.replace(day=1)
    soll = Q(miet_sollstellung__mietvertrag_id__in=vertrag_ids, miet_sollstellung__periode__gte=ersten, miet_sollstellung__periode__lte=abrechnung.zeitraum_bis)
    ist_ids = list(MietZahlungZuordnung.objects.filter(
        sollstellung__mietvertrag_id__in=vertrag_ids, sollstellung__periode__gte=ersten, sollstellung__periode__lte=abrechnung.zeitraum_bis,
        position__ba__nr=BA_NKVZ, buchung_netto__isnull=False,
    ).values_list('buchung_netto_id', flat=True))
    ist = Q(pk__in=ist_ids) | Q(storno_von_id__in=ist_ids)
    return _saldo_auf_konto(Buchung.objects.filter(objekt=abrechnung.objekt).filter(soll | ist), KONTO_VORAUSZAHLUNG)


def _saldo_41610(abrechnung_ids: list) -> Decimal:
    """Saldo 41610 aller BK-Buchungen der Kette: Sollstellungen und Gutschriften der Mieterabrechnungen, bei Ist-Methode die Erloesbeine ihrer Zahlungen
    (Zuordnung ``buchung_netto``) - jeweils samt Storno-Gegenbuchungen."""
    zeilen = list(MietBKMieterabrechnung.objects.filter(abrechnung_id__in=abrechnung_ids).values_list('sollstellung_id', 'gutschrift_id'))
    ss_ids = [ss for ss, _gs in zeilen if ss is not None]
    gs_ids = [gs for _ss, gs in zeilen if gs is not None]
    zu_ids = list(MietZahlungZuordnung.objects.filter(sollstellung_id__in=ss_ids, buchung_netto__isnull=False).values_list('buchung_netto_id', flat=True))
    qs = Buchung.objects.filter(
        Q(miet_sollstellung_id__in=ss_ids) | Q(miet_zahlung_id__in=gs_ids) | Q(pk__in=zu_ids) | Q(storno_von_id__in=zu_ids)
    )
    return _saldo_auf_konto(qs, KONTO_BK)


def _a_bk1(aktiv, kette: tuple) -> dict:
    titel = 'Erlöse im Hauptbuch gegen umgelegte Mieteranteile (netto)'
    zeilen = list(aktiv.mieterabrechnungen.all())
    vertrag_ids = [m.mietvertrag_id for m in zeilen]
    umgelegt = sum((m.kosten_netto for m in zeilen), D0)
    altsystem = sum((m.vz_altsystem_netto + (D0 if m.umsatzsteuer_option else m.vz_altsystem_ust) for m in zeilen), D0)
    vorauszahlung = _erloese_41600(aktiv, vertrag_ids)
    bk_saldo = _saldo_41610([a.pk for a in kette])
    summe = vorauszahlung + bk_saldo + altsystem
    diff = summe - umgelegt
    text = (f'Erlöse {KONTO_VORAUSZAHLUNG} (Vorauszahlungen im Zeitraum) {_euro(vorauszahlung)} + Saldo {KONTO_BK} (BK-Buchungen der Versionskette) {_euro(bk_saldo)} '
            f'+ Altsystem-Vorauszahlungen {_euro(altsystem)} = {_euro(summe)}; umgelegte Mieteranteile (netto) {_euro(umgelegt)}; Differenz {_euro(diff)}.')
    if diff == 0:
        return _eintrag('A-BK1', titel, STATUS_OK, text, diff)
    return _eintrag('A-BK1', titel, STATUS_HINWEIS, 'Hinweis: ' + text + ' Erwartbar u. a. bei Ist-Versteuerung (nicht bezahlte Forderungen sind noch kein Erlös), '
                    'Saldovorträgen mit Nebenkostenanteil und offenen Korrekturen; bitte prüfen.', diff)


def _a_bk2(aktiv) -> dict:
    from . import bk_berechnung_service as berechnung

    titel = 'Kostenbasis nach der Verbuchung'
    if aktiv.objekt.bk_kostenquelle != 'buchungen':
        return _eintrag('A-BK2', titel, STATUS_OK, 'Die Kosten dieses Objekts werden nicht aus den Buchungen gelesen (Kostenquelle „manuell“): kein Abgleich.')
    if berechnung._kosten_veraltet(aktiv):
        return _eintrag('A-BK2', titel, STATUS_HINWEIS,
                        'Hinweis: Die Buchungen der Kostenkonten haben sich seit der Kostenermittlung dieser Abrechnung geändert. Korrekturabrechnung prüfen '
                        '(neue Version anlegen, Kosten neu ermitteln und Differenz ansehen).')
    return _eintrag('A-BK2', titel, STATUS_OK, 'Die Buchungen der Kostenkonten stimmen mit der Kostenbasis der Abrechnung überein.')


def bk_abstimmung(abrechnung) -> list:
    """A-BK1/A-BK2 (nur Hinweise) fuer die aktive feste Version der Kette; fuer jede andere Abrechnung eine leere Liste. Rein lesend."""
    from .bk_verbuchung_service import STATUS_FEST_AKTIV, aktueller_stand

    if abrechnung.status not in STATUS_FEST_AKTIV:
        return []
    stand = aktueller_stand(abrechnung)
    if stand.aktiv is None or stand.aktiv.pk != abrechnung.pk:
        return []
    return [_a_bk1(stand.aktiv, stand.kette), _a_bk2(stand.aktiv)]
