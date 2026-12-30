"""
Ablageregeln: deterministische Register-Zuordnung.

Ergaenzt den Registervorschlag (``register_vorschlag_service``) um die
Faelle, in denen es nichts vorzuschlagen gibt, weil die Antwort feststeht:
ein EV-Protokoll gehoert nach 14, eine Einzelabrechnung in "Wirtschaftsplan /
Abrechnung (Einzel)", jedes Mal. Solche Dokumente setzt die Regel direkt
(``register_quelle='regel'``). Alles Uneindeutige bleibt beim Vorschlag.

Die Regeln sind Stammdaten (``Ablageregel``, im Admin pflegbar), keine
Code-Konstante — welche Unterlage in welches Register gehoert, ist die
Ordnung der Hausverwaltung.
"""
import logging

from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction

from apps.dokumente.models import Ablageregel, Aktenregister, Dokument

logger = logging.getLogger(__name__)


def aktenart_des_dokuments(dokument) -> str | None:
    """In welcher Akte das Dokument "zu Hause" ist — bestimmt ueber den Owner.

    Ein Vorgangsdokument erbt die Akte seines Vorgangs: Vorgang an einer
    Einheit -> Wohnungsakte, am Objekt -> Hausakte, nur an einer Person ->
    Eigentuemerakte. Ein Rechnungsbeleg (kein Owner) hat keine eigene
    Register-Akte; sein Platz ist die Kreditorenakte.
    """
    if dokument.einheit_id:
        return Aktenregister.AKTENART_WOHNUNG
    if dokument.objekt_id:
        return Aktenregister.AKTENART_HAUS
    if dokument.person_id:
        return Aktenregister.AKTENART_EIGENTUEMER
    if dokument.vorgang_id:
        vorgang = dokument.vorgang
        if vorgang.einheit_id:
            return Aktenregister.AKTENART_WOHNUNG
        if vorgang.objekt_id:
            return Aktenregister.AKTENART_HAUS
        if vorgang.person_id:
            return Aktenregister.AKTENART_EIGENTUEMER
    return None


def _merkmalswerte(dokument) -> dict:
    werte = {
        Ablageregel.MERKMAL_KATEGORIE: dokument.kategorie or '',
        Ablageregel.MERKMAL_DOKUMENT_TYP: dokument.dokument_typ or '',
        Ablageregel.MERKMAL_VORGANGSTYP: '',
    }
    if dokument.vorgang_id:
        try:
            typ = dokument.vorgang.typ
        except ObjectDoesNotExist:
            typ = None
        werte[Ablageregel.MERKMAL_VORGANGSTYP] = typ.code if typ else ''
    return werte


def regel_fuer(dokument) -> Ablageregel | None:
    """Die Regel, die fuer dieses Dokument greift — oder None.

    Ohne Owner und ohne Rechnung (unbearbeitete Mail im Posteingang) greift
    nichts: wohin eine Mail gehoert, entscheidet erst die Zuordnung.
    """
    aktenart = aktenart_des_dokuments(dokument)
    if aktenart is None:
        return None
    werte = _merkmalswerte(dokument)
    kandidaten = list(
        Ablageregel.objects
        .filter(aktiv=True, register__aktiv=True,
                aktenart__in=[aktenart, ''])
        .filter(merkmal__in=[m for m, w in werte.items() if w])
        .select_related('register'))
    if not kandidaten:
        return None
    for merkmal in Ablageregel.RANGFOLGE:
        treffer = [r for r in kandidaten
                   if r.merkmal == merkmal and r.wert == werte[merkmal]]
        # Spezifische Aktenart vor "jede Akte"
        treffer.sort(key=lambda r: r.aktenart == '')
        for regel in treffer:
            # Eine Regel ohne Aktenart darf nur einsortieren, wenn das Register
            # in der Akte des Dokuments auch erscheint — sonst verschwaende es
            # dort unter "In anderer Akte einsortiert".
            if regel.register.gilt_in(aktenart):
                return regel
    return None


def wende_regel_an(dokument) -> bool:
    """Setzt Register + Quelle am (ungespeicherten) Dokument, wenn eine Regel
    greift. Speichert NICHT — Aufrufer ist ``Dokument.save``."""
    regel = regel_fuer(dokument)
    if regel is None:
        return False
    dokument.register = regel.register
    dokument.register_quelle = 'regel'
    return True


@transaction.atomic
def einsortieren(dokument, register, *, quelle: str = 'hand') -> None:
    """Setzt das Register von Hand (oder aus einem Lauf mit ``quelle``).

    ``register=None`` mit ``quelle='hand'`` heisst: bewusst unsortiert — dann
    sortiert auch keine Regel das Dokument wieder ein.
    """
    dokument.register = register
    dokument.register_quelle = quelle
    dokument.save(update_fields=['register', 'register_quelle'])


def regeln_anwenden(dokumente, *, speichern: bool) -> list[tuple]:
    """Massenlauf ueber Bestandsdokumente ohne Register.

    Liefert ``[(dokument, regel), ...]`` fuer jeden Treffer. Mit
    ``speichern=False`` aendert sich nichts. Dokumente mit Register oder mit
    ``register_quelle='hand'`` werden nie angefasst.
    """
    treffer = []
    qs = (dokumente.filter(register__isnull=True)
          .exclude(register_quelle='hand')
          .select_related('vorgang', 'vorgang__typ'))
    for dokument in qs.iterator(chunk_size=500):
        regel = regel_fuer(dokument)
        if regel is None:
            continue
        treffer.append((dokument, regel))
        if speichern:
            # update() statt save(): kein erneuter Regelabgleich, keine
            # GoBD-Pruefung der Datei noetig (es aendert sich nur das Register),
            # und revisionssichere Dokumente bleiben unberuehrt im Inhalt.
            Dokument.objects.filter(pk=dokument.pk, register__isnull=True).update(
                register=regel.register, register_quelle='regel')
    return treffer


def regeln_zuruecksetzen(dokumente, *, quelle: str = 'regel', speichern: bool) -> int:
    """Nimmt die Register zurueck, die ein Lauf mit ``quelle`` gesetzt hat."""
    qs = dokumente.filter(register_quelle=quelle)
    anzahl = qs.count()
    if speichern:
        qs.update(register=None, register_quelle='')
    return anzahl
