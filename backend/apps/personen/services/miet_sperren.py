"""Sperren fuer Mietvertrag, Staffeln und Objekt-Steuerfelder nach der ersten Miet-Sollstellung.

Design Stufe 3 (F): Sobald fuer einen Vertrag eine nicht stornierte Miet-Sollstellung
existiert, sind Beginn, USt-Option, USt-Satz und Anfangsmiete gesperrt; das Vertragsende
darf nicht vor die letzte gestellte Leistungsperiode rutschen; Staffeln, die bereits
gestellte Zeitraeume betreffen, duerfen weder angelegt, geaendert noch geloescht werden.
Die Nebenkostenvorauszahlung bleibt frei (wirkt ab der naechsten ungestellten Periode).

Die Funktionen liefern nur Fehlertexte; ausloesen tun ``Mietvertrag.clean()``,
``Mietstaffel.clean()/delete()``, ``MietvertragSerializer.validate()`` und der Admin.
Eine Quelle der Regeln, damit Modell, API und Admin nicht auseinanderlaufen.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Iterable, Optional

HINWEIS_STORNO = ' Zum Ändern müssen zuerst alle Miet-Sollstellungen des Vertrags storniert werden.'


def _dec(wert) -> Decimal:
    return Decimal(str(wert))


def _datum_de(tag: date) -> str:
    return tag.strftime('%d.%m.%Y')


def letzte_gestellte_leistung_bis(mietvertrag) -> Optional[date]:
    """``leistung_bis`` der juengsten nicht stornierten Miet-Sollstellung (typ 'miete'); None, wenn keine existiert.

    Nebenforderungen (Mahngebuehr, Verzugszinsen, ...) tragen eine spaetere Periode, sperren aber weder
    Staffeln noch Vertragsende.
    """
    if mietvertrag._state.adding or mietvertrag.pk is None:
        return None
    from django.db.models import Max

    from apps.buchhaltung.models import MietSollstellung
    return MietSollstellung.objects.filter(
        mietvertrag_id=mietvertrag.pk, storniert_am__isnull=True, typ='miete',
    ).aggregate(m=Max('leistung_bis'))['m']


def _saldovortrag_sperrfehler(mietvertrag) -> dict[str, str]:
    """Sperre bei aktivem Saldovortrag (Stufe 4f-4a/4f-5a): die Umsatzsteuer-Option darf nicht geaendert werden.

    Seit 4f-5a kann der Vortrag auch steuerpflichtig sein (USt-Option, ``vortrag_ust_behandlung``); die Option bleibt
    deshalb gesperrt (Steuerbehandlung des Altbestands ist im Vortrag festgeschrieben). ``Objekt.versteuerung`` und
    ``umsatzsteuer_pflichtig`` bleiben ueber ``Objekt.clean`` gesperrt. ``Mietvertrag.ust_satz`` wird bewusst NICHT
    zusaetzlich gesperrt: der Vortrag traegt seinen eigenen Satz-Snapshot.
    """
    from apps.personen.models import Mietvertrag
    gespeichert = Mietvertrag.objects.filter(pk=mietvertrag.pk).values('umsatzsteuer_option').first()
    if gespeichert is None or bool(mietvertrag.umsatzsteuer_option) == bool(gespeichert['umsatzsteuer_option']):
        return {}
    return {
        'umsatzsteuer_option': (
            'Die Umsatzsteuer-Option kann nicht mehr geändert werden, weil für den Vertrag ein '
            'Saldovortrag existiert. Zum Ändern muss zuerst der Saldovortrag storniert werden.'
        ),
    }


def vertrag_sperrfehler(mietvertrag) -> dict[str, str]:
    """Fehler je Feld, wenn der (geaenderte) Vertrag gegen die Sperren verstoesst.

    Vergleicht ``mietvertrag`` mit dem gespeicherten Stand; bei neuen Instanzen oder
    Vertraegen ohne nicht stornierte Sollstellung ist nichts gesperrt.
    """
    if mietvertrag._state.adding:
        return {}
    if not mietvertrag.hat_miet_sollstellungen():
        # Aktiver Saldovortrag (4f-4a/4f-5a): nur die USt-Option ist eingefroren (Vortrag steuerfrei oder mit Behandlung).
        if mietvertrag.hat_aktiven_saldovortrag():
            return _saldovortrag_sperrfehler(mietvertrag)
        return {}
    from apps.personen.models import Mietvertrag
    gespeichert = (
        Mietvertrag.objects.filter(pk=mietvertrag.pk)
        .values('beginn', 'umsatzsteuer_option', 'ust_satz', 'kaltmiete').first()
    )
    if gespeichert is None:
        return {}

    fehler: dict[str, str] = {}
    if mietvertrag.beginn != gespeichert['beginn']:
        fehler['beginn'] = (
            'Der Vertragsbeginn kann nicht mehr geändert werden, weil bereits '
            'Miet-Sollstellungen existieren.' + HINWEIS_STORNO
        )
    if bool(mietvertrag.umsatzsteuer_option) != bool(gespeichert['umsatzsteuer_option']):
        fehler['umsatzsteuer_option'] = (
            'Die Umsatzsteuer-Option kann nicht mehr geändert werden, weil bereits '
            'Miet-Sollstellungen existieren.' + HINWEIS_STORNO
        )
    if _dec(mietvertrag.ust_satz) != _dec(gespeichert['ust_satz']):
        fehler['ust_satz'] = (
            'Der Umsatzsteuersatz kann nicht mehr geändert werden, weil bereits '
            'Miet-Sollstellungen existieren.' + HINWEIS_STORNO
        )
    if _dec(mietvertrag.kaltmiete) != _dec(gespeichert['kaltmiete']):
        fehler['kaltmiete'] = (
            'Die Anfangsmiete (Kaltmiete) kann nicht mehr geändert werden, weil bereits '
            'Miet-Sollstellungen existieren. Mieterhöhungen werden als Staffel erfasst.'
            + HINWEIS_STORNO
        )
    letzte = letzte_gestellte_leistung_bis(mietvertrag)
    if mietvertrag.ende is not None and letzte is not None and mietvertrag.ende < letzte:
        fehler['ende'] = (
            f'Das Vertragsende darf nicht vor der zuletzt gestellten Periode '
            f'(bis {_datum_de(letzte)}) liegen.' + HINWEIS_STORNO
        )
    return fehler


def staffel_aenderung_sperrfehler(
    mietvertrag, bisherige: Iterable[tuple], neue: Iterable[tuple],
) -> list[str]:
    """Fehlertexte, wenn die Staffelliste gestellte Zeitraeume veraendern wuerde.

    ``bisherige`` und ``neue`` sind Listen von ``(gueltig_ab, kaltmiete)``. Gesperrt sind alle
    Stufen mit ``gueltig_ab <= letzte gestellte leistung_bis``; ihre Menge muss unveraendert
    bleiben (kein Anlegen, Aendern, Loeschen). Kuenftige Stufen sind frei.
    """
    letzte = letzte_gestellte_leistung_bis(mietvertrag)
    if letzte is None:
        return []
    alt = {(ab, _dec(miete)) for ab, miete in bisherige if ab <= letzte}
    neu = {(ab, _dec(miete)) for ab, miete in neue if ab <= letzte}
    if alt == neu:
        return []
    meldungen = []
    for ab, _miete in sorted(alt - neu):
        meldungen.append(
            f'Staffel ab {_datum_de(ab)}: bereits gestellte Zeiträume dürfen nicht mehr '
            'geändert oder gelöscht werden.'
        )
    alt_tage = {ab for ab, _miete in alt}
    for ab, _miete in sorted(neu - alt):
        if ab in alt_tage:
            continue  # geaenderte Stufe: oben bereits gemeldet
        meldungen.append(
            f'Staffel ab {_datum_de(ab)}: liegt in einem bereits gestellten Zeitraum '
            f'(bis {_datum_de(letzte)}) und kann nicht mehr angelegt werden.'
        )
    return meldungen


def staffel_sperrfehler(staffel) -> str:
    """Fehlertext fuer ``Mietstaffel.clean()``: neue/geaenderte Stufe in gestelltem Zeitraum."""
    if staffel.mietvertrag_id is None or staffel.gueltig_ab is None:
        return ''
    from apps.personen.models import Mietstaffel, Mietvertrag
    vertrag = Mietvertrag.objects.filter(pk=staffel.mietvertrag_id).first()
    if vertrag is None:
        return ''
    letzte = letzte_gestellte_leistung_bis(vertrag)
    if letzte is None:
        return ''
    alt = None
    if not staffel._state.adding:
        alt = Mietstaffel.objects.filter(pk=staffel.pk).values('gueltig_ab', 'kaltmiete').first()
    if alt is not None and alt['gueltig_ab'] == staffel.gueltig_ab \
            and _dec(alt['kaltmiete']) == _dec(staffel.kaltmiete):
        return ''  # unveraendert
    betroffen = staffel.gueltig_ab <= letzte or (alt is not None and alt['gueltig_ab'] <= letzte)
    if betroffen:
        return (
            f'Die Staffel betrifft einen bereits gestellten Zeitraum (bis {_datum_de(letzte)}) '
            'und kann nicht mehr angelegt, geändert oder gelöscht werden.'
        )
    return ''


def staffel_loeschsperre(staffel) -> str:
    """Fehlertext fuer ``Mietstaffel.delete()``: gestellte Stufe darf nicht geloescht werden."""
    from apps.personen.models import Mietvertrag
    vertrag = Mietvertrag.objects.filter(pk=staffel.mietvertrag_id).first()
    if vertrag is None:
        return ''
    letzte = letzte_gestellte_leistung_bis(vertrag)
    if letzte is not None and staffel.gueltig_ab <= letzte:
        return (
            f'Die Staffel ab {_datum_de(staffel.gueltig_ab)} betrifft einen bereits gestellten '
            f'Zeitraum (bis {_datum_de(letzte)}) und kann nicht gelöscht werden.'
        )
    return ''
