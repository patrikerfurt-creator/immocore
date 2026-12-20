"""Anbindung der BK-Abrechnung Mieter (Stufe 6d-2) an das Modul Vorlagen & Korrespondenz.

Je Mieterabrechnung entsteht EIN Einzelschreiben (Anschreiben, Vorlage mit Anlass ``bk_abrechnung_mieter``) mit der finalen BK-Abrechnung als PDF-Anlage
(Muster Mahnung + Kontoauszug-Anlage). Kein Serienlauf. Das Anschreiben weist nie Steuer aus (die Gruppe ``bk`` kennt keine Umsatzsteuer-Platzhalter).

* ``erstelle_schreiben(ma, user, kanal=...)``  legt das gerenderte Schreiben an (``zur_pruefung``); nicht erzeugbar -> ``ValidationError``.
* ``anlagen_fuer(schreiben)``                  die BK-Abrechnung (gespeichertes PDF aus dem DMS, sha256-Abgleich) als Anlage; ohne Dokument ``RenderFehler``.
* ``pruefe_versand_erlaubt(schreiben)``        Hook in ``schreiben_service.versenden``/``_freigeben`` und im Druckstapel (explizit, kein Signal): Schalter, Kopfstatus verbucht/versendet,
                                               Dokument gesetzt; sperrt Objekt und Abrechnung (Race gegen Storno). ``ist_versandfaehig`` = dieselbe Pruefung als Ja/Nein.
* ``nach_versand(schreiben, user)``            Hook in ``schreiben_service._schliesse_ab_wenn_fertig``: vermerkt den Versand an der Mieterabrechnung (Savepoint, wirft nie; Fehler -> Aufgabe).
* ``behandle_storno(abrechnung_ids, user)``    nach dem Commit von Storno/Ersetzen: offene Schreiben verwerfen, versendete/freigegebene -> Frontoffice-Aufgabe.

Sperrreihenfolge: ``schreiben_service`` sperrt zuerst das Schreiben; die Folgebuchung (``bk_versand_service.vermerke_versand``) sperrt danach Objekt -> Abrechnung -> ...
Damit daraus kein Deadlock gegen Storno/Verbuchen (Objekt -> ...) entsteht, laeuft ``behandle_storno`` NICHT in deren Transaktion, sondern per ``transaction.on_commit``.
"""
import logging

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.korrespondenz.models import Schreiben

from . import pdf_service, schreiben_service, vorlage_service
from .render_service import RenderFehler
from .vorlage_service import VorlageNichtGefunden

logger = logging.getLogger(__name__)

VORLAGE_CODE = 'bk_abrechnung_mieter'
ANLASS = 'bk_abrechnung_mieter'
ANLAGE_BEZEICHNUNG = 'Betriebskostenabrechnung'
STATUS_OFFEN = ('entwurf', 'zur_pruefung', 'freigegeben', 'versand_fehlgeschlagen')      # = Bedingung des Teil-Unique-Index
STATUS_VERWERFBAR = ('entwurf', 'zur_pruefung')                                          # nichts ging raus, noch kein PDF
STATUS_KOPF_VERSENDBAR = ('verbucht', 'versendet')


def _lade(ma):
    from apps.buchhaltung.models import MietBKMieterabrechnung

    return MietBKMieterabrechnung.objects.select_related(
        'abrechnung__objekt__betreuer', 'mietvertrag__mieter__zustellungsbevollmaechtigter', 'mietvertrag__einheit', 'dokument',
    ).get(pk=getattr(ma, 'pk', ma))


def _kopfstatus(ma) -> str:
    """Kopfstatus aus der Datenbank (nie vom evtl. veralteten Objekt)."""
    from apps.buchhaltung.models import MietBKAbrechnung

    return MietBKAbrechnung.objects.filter(pk=ma.abrechnung_id).values_list('status', flat=True).first()


def _pruefe_ma_versandfaehig(ma, status=None) -> None:
    """Kopfstatus verbucht/versendet UND Dokument gesetzt - sonst ``ValidationError`` (kein Versand einer stornierten/ersetzten/noch nicht erzeugten Abrechnung).

    ``status``: der Kopfstatus, den der Aufrufer unter Sperre gelesen hat; ohne Angabe wird er ungesperrt aus der Datenbank gelesen."""
    status = status if status is not None else _kopfstatus(ma)
    if status not in STATUS_KOPF_VERSENDBAR:
        raise ValidationError(
            f'Die Betriebskostenabrechnung (Vertrag {ma.mietvertrag.vertragsnummer}) hat den Status „{status}“ und wird nicht versendet '
            '(versendet wird nur eine verbuchte Abrechnung).')
    if ma.dokument_id is None:
        raise ValidationError(
            f'Für die Betriebskostenabrechnung (Vertrag {ma.mietvertrag.vertragsnummer}) gibt es noch kein finales PDF; bitte zuerst die PDFs erzeugen.')


# --------------------------------------------------------------------------
# Schreiben anlegen
# --------------------------------------------------------------------------

def erstelle_schreiben(ma, user, *, kanal=None) -> Schreiben:
    """Legt das Anschreiben zur Mieterabrechnung ``ma`` an (``zur_pruefung``, gerendert).

    Empfaenger ist immer der Mieter des Vertrags (``zustell_adressat`` kommt erst im Kontext/Kanal zum Tragen). ``kanal`` nur ``None`` oder ``'brief'``
    (Standard: ``Vorlage.kanal_standard`` x Zustimmung des Mieters, siehe ``kanal_service``). Muss in einer Transaktion laufen, wenn mehrere Schreiben
    zusammen entstehen sollen. Fehler: keine freigegebene Vorlage, nicht erzeugbar (Render-/Layoutfehler), schon ein offenes Schreiben -> ``ValidationError``.
    """
    ma = _lade(ma)
    _pruefe_ma_versandfaehig(ma)
    objekt = ma.abrechnung.objekt
    try:
        version = vorlage_service.aktive_version(vorlage_service.aufloesen(VORLAGE_CODE, objekt))
    except VorlageNichtGefunden as exc:
        raise ValidationError(f'Vorlage fehlt: {exc} Bitte die Vorlage "{VORLAGE_CODE}" anlegen und freigeben.') from exc
    try:
        schreiben = schreiben_service.erstelle_aus_version(
            version, ma.mietvertrag.mieter, objekt=objekt, einheit=ma.mietvertrag.einheit, bk_mieterabrechnung=ma,
            kanal=kanal, unterzeichner=objekt.betreuer, user=user,
        )
    except IntegrityError as exc:
        from apps.buchhaltung.services.bk_versand_service import BKVersandKonflikt

        raise BKVersandKonflikt(
            f'Für die Mieterabrechnung (Vertrag {ma.mietvertrag.vertragsnummer}) gibt es bereits ein offenes Anschreiben.', 'schreiben_offen') from exc
    if schreiben.status != 'zur_pruefung':
        raise ValidationError(
            f'Das Anschreiben zu Vertrag {ma.mietvertrag.vertragsnummer} ist nicht erzeugbar: {schreiben.fehler or "unbekannter Fehler"}')
    return schreiben


# --------------------------------------------------------------------------
# Hooks im Schreiben-Pfad
# --------------------------------------------------------------------------

def anlagen_fuer(schreiben):
    """Die BK-Abrechnung als Anlage-PDF (gespeichertes, revisionssicheres Dokument); ``RenderFehler``, wenn es fehlt oder nicht mehr zur Pruefsumme passt."""
    from apps.buchhaltung.services import bk_ausgabe_service
    from apps.buchhaltung.services.bk_abrechnung_service import BKAbrechnungKonflikt

    ma = _lade(schreiben.bk_mieterabrechnung_id)
    if ma.dokument_id is None:
        raise RenderFehler('Die BK-Abrechnung hat noch kein finales PDF; es kann nicht als Anlage angehängt werden.')
    try:
        inhalt = bk_ausgabe_service._lese_dokument(ma.dokument)
    except BKAbrechnungKonflikt as exc:
        raise RenderFehler(str(exc.messages[0])) from exc
    return [pdf_service.AnlagePdf(ANLAGE_BEZEICHNUNG, inhalt)]


def pruefe_versand_erlaubt(schreiben) -> None:
    """Hook im Schreiben-Pfad (``schreiben_service.versenden``, ``_freigeben``, Druckstapel): ``pruefe_bk_aktiv()`` (Schalter UND harte Code-Sperre), Kopfstatus
    verbucht/versendet, Dokument gesetzt. Sonst ``ValidationError`` - gesendet/gedruckt wird nichts.

    Muss in einer Transaktion laufen: Objekt und Abrechnung werden gesperrt (Reihenfolge Schreiben -> Objekt -> Abrechnung wie ``vermerke_versand``, das Schreiben haelt der
    Aufrufer schon) und die Sperre haelt bis zum Ende der Transaktion. Ein paralleler Storno/Ersetzen wartet damit, bis Mail und Statusuebergang committet sind, und sieht dann
    ein versendetes Schreiben (-> Frontoffice-Aufgabe); umgekehrt sieht der Versand einen schon committeten Storno."""
    from apps.buchhaltung.services import bk_verbuchung_service as verbuchung

    verbuchung.pruefe_bk_aktiv()
    ma = _lade(schreiben.bk_mieterabrechnung_id)
    abrechnung = verbuchung._sperre_objekt_und_abrechnung(ma.abrechnung_id)
    _pruefe_ma_versandfaehig(ma, abrechnung.status)


def ist_versandfaehig(schreiben) -> bool:
    """Wie ``pruefe_versand_erlaubt`` (gleiche Sperren), aber als Ja/Nein: ``False`` statt ``ValidationError``. Fuer den Druckstapel, der nicht versendbare Briefe auslaesst."""
    try:
        pruefe_versand_erlaubt(schreiben)
    except ValidationError:
        return False
    return True


def melde_versandvermerk_fehlt(schreiben, user) -> None:
    """Frontoffice-Aufgabe: das Anschreiben ist versendet, der Versand konnte aber nicht an der Mieterabrechnung vermerkt werden (Nachtrag per ``erfasse_versand_manuell``)."""
    from apps.buchhaltung.models import FrontofficeAufgabe

    ma = schreiben.bk_mieterabrechnung
    if FrontofficeAufgabe.objects.filter(objekt=schreiben.objekt, aufgabe_typ='schreiben_zur_pruefung',
                                         beschreibung__contains=f'Das Schreiben {schreiben.nummer} wurde versendet').exists():
        return
    FrontofficeAufgabe.objects.create(
        objekt=schreiben.objekt, aufgabe_typ='schreiben_zur_pruefung',
        beschreibung=(
            f'Versandvermerk nachtragen: Das Schreiben {schreiben.nummer} wurde versendet (Betriebskostenabrechnung Vertrag {ma.mietvertrag.vertragsnummer} '
            f'an {schreiben.empfaenger.name}), der Versand konnte aber nicht an der Mieterabrechnung vermerkt werden. Bitte den Versand '
            'ueber "Versand ausserhalb des Systems erfassen" (Versandweg, Datum, Nachweis) nachtragen; das Schreiben nicht erneut versenden.'
        ),
        einheit_nr=schreiben.einheit.einheit_nr if schreiben.einheit_id else '',
        erstellt_von=user,
    )


def nach_versand(schreiben, user) -> None:
    """Hook in ``schreiben_service._schliesse_ab_wenn_fertig``: das Schreiben ist ``versendet`` -> Versand an der Mieterabrechnung vermerken.

    Laeuft in einem Savepoint und wirft nie: die Mail ist zu diesem Zeitpunkt schon raus, ein Fehler hier darf den Statusuebergang ``versendet`` nicht zurueckrollen (sonst
    koennte ``versenden`` ein zweites Mal senden). Im Fehlerfall: Log + ``FrontofficeAufgabe`` (Nachtrag ueber ``erfasse_versand_manuell``; ein ``versendet``es Schreiben zaehlt dort
    nicht als offen)."""
    from apps.buchhaltung.services import bk_versand_service

    try:
        with transaction.atomic():
            bk_versand_service.vermerke_versand(schreiben, user)
    except Exception:  # noqa: BLE001 - die Mail ist schon raus; Fehler melden statt den Versandstatus zurueckzurollen
        logger.exception('Versand des BK-Anschreibens %s konnte nicht an der Mieterabrechnung vermerkt werden.', schreiben.nummer)
        try:
            with transaction.atomic():
                melde_versandvermerk_fehlt(schreiben, user)
        except Exception:  # noqa: BLE001
            logger.exception('Frontoffice-Aufgabe zum fehlenden Versandvermerk (Schreiben %s) konnte nicht angelegt werden.', schreiben.nummer)


# --------------------------------------------------------------------------
# Storno / Ersetzen
# --------------------------------------------------------------------------

def _grund_text(abrechnung) -> str:
    if abrechnung.status == 'storniert':
        return f'storniert (Grund: {abrechnung.storno_grund})'
    if abrechnung.status == 'ersetzt':
        return 'durch eine Korrekturversion ersetzt'
    return f'im Status „{abrechnung.get_status_display()}“'


def melde_korrekturschreiben(schreiben, user, abrechnung=None) -> None:
    """Frontoffice-Aufgabe "Korrekturschreiben erforderlich" zu einem Schreiben, dessen BK-Abrechnung storniert/ersetzt ist (``abrechnung`` = frisch gelesener Kopf)."""
    from apps.buchhaltung.models import FrontofficeAufgabe

    ma = schreiben.bk_mieterabrechnung
    abrechnung = abrechnung or ma.abrechnung
    if FrontofficeAufgabe.objects.filter(objekt=schreiben.objekt, aufgabe_typ='schreiben_zur_pruefung',
                                         beschreibung__contains=f'Das Schreiben {schreiben.nummer} ist ').exists():
        return                                                  # je Schreiben nur eine Aufgabe (z. B. Ersetzen, spaeter Storno der Kette)
    stand = {
        'versendet': 'bereits versendet',
    }.get(schreiben.status, 'bereits freigegeben (PDF vorhanden) und kann nicht mehr verworfen werden; es wird weder per E-Mail versendet noch in einen Druckstapel '
                            'aufgenommen (ein schon gedruckter Brief muss zurueckgehalten werden)')
    FrontofficeAufgabe.objects.create(
        objekt=schreiben.objekt, aufgabe_typ='schreiben_zur_pruefung',
        beschreibung=(
            f'Korrekturschreiben erforderlich: Die Betriebskostenabrechnung {abrechnung.zeitraum_von:%d.%m.%Y} – {abrechnung.zeitraum_bis:%d.%m.%Y} '
            f'(Version {abrechnung.version}, Vertrag {ma.mietvertrag.vertragsnummer}) an {schreiben.empfaenger.name} wurde {_grund_text(abrechnung)}. '
            f'Das Schreiben {schreiben.nummer} ist {stand}. Bitte dem Mieter ein Korrekturschreiben senden.'
        ),
        einheit_nr=schreiben.einheit.einheit_nr if schreiben.einheit_id else '',
        erstellt_von=user,
    )


def melde_wenn_abrechnung_inaktiv(schreiben, user) -> None:
    """Ist die Abrechnung des Schreibens storniert/ersetzt: Frontoffice-Aufgabe "Korrekturschreiben" sicherstellen (je Schreiben nur eine); sonst nichts."""
    abrechnung = Schreiben.objects.select_related('bk_mieterabrechnung__abrechnung').get(pk=schreiben.pk).bk_mieterabrechnung.abrechnung
    if abrechnung.status in ('storniert', 'ersetzt'):
        melde_korrekturschreiben(schreiben, user, abrechnung)


def _behandle(schreiben, user) -> str:
    if schreiben.status == 'verworfen':
        return 'verworfen'
    if schreiben.status in STATUS_VERWERFBAR:
        schreiben_service.verwerfen(schreiben, user)
        return 'verworfen'
    melde_korrekturschreiben(schreiben, user)
    return 'korrektur'


def behandle_storno(abrechnung_ids, user) -> dict:
    """Schreiben der stornierten bzw. ersetzten BK-Abrechnung(en) ``abrechnung_ids`` (ganze Kette): ``{'verworfen': n, 'korrektur': n, 'fehler': n}``.

    * ``entwurf``/``zur_pruefung`` (nichts ging raus, kein PDF): verworfen (damit wird auch der Teil-Unique-Index frei).
    * ``freigegeben``/``versand_fehlgeschlagen``/``versendet``: das Schreiben bleibt (revisionssicheres PDF, GoBD) und es entsteht eine ``FrontofficeAufgabe``
      (Typ ``schreiben_zur_pruefung``, "Korrekturschreiben ..."). Ein noch nicht versendetes Schreiben wird von ``pruefe_versand_erlaubt`` nicht mehr versendet/freigegeben und vom Druckstapel ausgelassen.

    Aufruf NACH dem Commit (``transaction.on_commit``), nie in der Transaktion des Stornos. Wirft nie: ein Fehler je Schreiben wird protokolliert und gezaehlt.
    """
    ergebnis = {'verworfen': 0, 'korrektur': 0, 'fehler': 0}
    ids = [getattr(i, 'pk', i) for i in abrechnung_ids]
    liste = (Schreiben.objects.filter(bk_mieterabrechnung__abrechnung_id__in=ids)
             .select_related('empfaenger', 'objekt', 'einheit', 'bk_mieterabrechnung__abrechnung', 'bk_mieterabrechnung__mietvertrag')
             .order_by('objekt_id', 'pk'))
    for schreiben in liste:
        try:
            ergebnis[_behandle(schreiben, user)] += 1
        except Exception:  # noqa: BLE001 - nach dem Commit gibt es kein Zurueck; Fehler je Schreiben melden, nicht abbrechen
            logger.exception('BK-Schreiben %s konnte nach Storno/Ersetzen nicht behandelt werden.', schreiben.nummer)
            ergebnis['fehler'] += 1
    return ergebnis
