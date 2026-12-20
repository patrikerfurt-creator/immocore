"""Betriebskostenabrechnung Mieter (Phase 6d-2): Versand ueber die Korrespondenz (Anschreiben + BK-Abrechnung als Anlage), Vermerk, Faelligkeit.

Je Mieterabrechnung ein Einzelschreiben (``korrespondenz.bk_anbindung_service``). Ablauf: ``versandvorschau`` (nur lesend) -> ``bereite_versand_vor`` (Anschreiben anlegen und rendern,
Status ``zur_pruefung``, zur Sichtkontrolle) -> ``versende`` (freigeben, Versand ueber die bestehende Pipeline: E-Mail per Celery-Task, Brief ueber den Druckstapel) ->
``vermerke_versand`` (Hook aus dem Schreiben-Pfad, sobald das Schreiben ``versendet`` ist: ``versandweg``/``versendet_am`` an der Mieterabrechnung, Faelligkeit, Kopfstatus).

Harte Regeln:

* Alles Schreibende (``bereite_versand_vor``, ``versende``) nur hinter ``pruefe_bk_aktiv()`` (Schalter UND harte Code-Sperre ``_FOLGESTELLEN_6C4_FERTIG``); ``versandvorschau`` immer.
* Versendet wird nur bei Kopfstatus ``verbucht``/``versendet`` und gesetztem ``dokument``; storniert/ersetzt -> kein Versand (``bk_anbindung_service.pruefe_versand_erlaubt``).
* Kein Serienlauf. Mails nur ueber ``schreiben_service.versenden`` (``mail_versand_service``).
* Sperrreihenfolge von ``vermerke_versand`` (laeuft in der Transaktion von ``schreiben_service.versenden``/``bestaetige_druckstapel``, das Schreiben ist dann schon gesperrt):
  Objekt (no_key) -> MietBKAbrechnung -> MietBKMieterabrechnung -> Personenkonto -> Sollstellung. ``bereite_versand_vor``: Objekt -> Abrechnung -> Mieterabrechnungen (Zeilen nach id).
  ``versende`` haelt KEINE Objektsperre (Freigeben sperrt nur das Schreiben): das Schreiben wird nie NACH dem Objekt gesperrt; Storno/Ersetzen verwerfen Schreiben erst nach ihrem Commit.
* Faelligkeit (``_verschiebe_faelligkeit``): relativ zum Zugang (N53) - die Nachzahlung wird beim Verbuchen mit Abrechnungsdatum + ``bk_faelligkeit_tage`` angelegt und bei Versand
  nur nach HINTEN verschoben (nie vor), nur fuer eine offene, nicht stornierte Sollstellung ohne Mahnung/Verzinsung; E-Mail: Versandtag, Brief: Versandtag + ``ZUGANG_BRIEF_PUFFER_TAGE``.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.buchhaltung.models import MietBKAbrechnung, MietBKMieterabrechnung, MietSollstellung

from . import bk_verbuchung_service as verbuchung
from .bk_abrechnung_service import BKAbrechnungKonflikt
from .bk_berechnung_service import BKAbrechnungHindernisse, _json
from .bk_stammdaten_service import _hindernis, _warnung

logger = logging.getLogger(__name__)

ZUGANG_BRIEF_PUFFER_TAGE = 4                    # Brief: vermuteter Zugang = Versandtag + 4 Tage (RA20, Anwaltsfrage offen)
STATUS_KOPF_VERSENDBAR = ('verbucht', 'versendet')
STATUS_SCHREIBEN_OFFEN = ('entwurf', 'zur_pruefung', 'freigegeben', 'versand_fehlgeschlagen')
STATUS_SCHREIBEN_ZU_VERSENDEN = ('zur_pruefung', 'freigegeben', 'versand_fehlgeschlagen')   # freigegeben/fehlgeschlagen: erneut anstossen (idempotent)
KANAELE_ERLAUBT = (None, 'brief')
_VERSANDWEG = {'email': 'email', 'brief': 'brief'}


class BKVersandKonflikt(BKAbrechnungKonflikt):
    """Zustandskonflikt des Versands (REST 409): ``fehlercode`` 'status' (Kopfstatus passt nicht), 'schreiben_offen' (es gibt schon ein offenes Anschreiben),
    'schreiben_fehlt' (noch nicht vorbereitet)."""

    def __init__(self, meldung: str, fehlercode: str = 'status'):
        self.fehlercode = fehlercode
        super().__init__(meldung)


class BKVersandHindernisse(BKAbrechnungHindernisse):
    """Der Versand ist nicht moeglich (REST 400 mit Liste ``hindernisse``), z. B. ``pdf_fehlt``."""

    def __init__(self, hindernisse: list, text: str = 'Der Versand der Abrechnung ist nicht möglich'):
        super().__init__(hindernisse, text)


# ---------------------------------------------------------------------------
# Laden und Hilfen
# ---------------------------------------------------------------------------

def _abrechnung(abrechnung) -> MietBKAbrechnung:
    return MietBKAbrechnung.objects.select_related('objekt').get(pk=getattr(abrechnung, 'pk', abrechnung))


def _zeilen(abrechnung, *, sperren: bool = False) -> list:
    qs = MietBKMieterabrechnung.objects.filter(abrechnung=abrechnung)
    if sperren:
        qs = qs.select_for_update(of=('self',))
    return list(qs.select_related('mietvertrag__mieter__zustellungsbevollmaechtigter', 'mietvertrag__einheit', 'dokument', 'abrechnung')
                .order_by('von', 'mietvertrag__vertragsnummer', 'pk'))


def _waehle(zeilen: list, ids) -> list:
    """Die genannten Mieterabrechnungen (alle muessen zur Abrechnung gehoeren); ``None`` = alle."""
    if ids is None:
        return list(zeilen)
    gewaehlt = {str(i) for i in ids}
    fremde = gewaehlt - {str(z.pk) for z in zeilen}
    if fremde:
        raise ValidationError('Mindestens eine Mieterabrechnung gehört nicht zu dieser Abrechnung.')
    return [z for z in zeilen if str(z.pk) in gewaehlt]


def _pruefe_kanal(kanal) -> None:
    if kanal not in KANAELE_ERLAUBT:
        raise ValidationError('Ein Kanalwechsel ist nur auf "brief" möglich.')


def _pruefe_kopfstatus(abrechnung) -> None:
    if abrechnung.status not in STATUS_KOPF_VERSENDBAR:
        anzeige = dict(MietBKAbrechnung.STATUS_CHOICES)[abrechnung.status]
        raise BKVersandKonflikt(f'Die Abrechnung hat den Status „{anzeige}“; versendet wird nur eine verbuchte Abrechnung.', 'status')


def _offene_schreiben(ma_ids) -> dict:
    """``{mieterabrechnung_id: Schreiben}``: das offene (nicht verworfene/versendete) Anschreiben je Mieterabrechnung (hoechstens eines, Teil-Unique-Index)."""
    from apps.korrespondenz.models import Schreiben

    return {s.bk_mieterabrechnung_id: s for s in Schreiben.objects.filter(bk_mieterabrechnung_id__in=list(ma_ids), status__in=STATUS_SCHREIBEN_OFFEN)}


def _letztes_schreiben(ma_ids) -> dict:
    """``{mieterabrechnung_id: Schreiben}``: das juengste nicht verworfene Anschreiben (offen oder versendet) - fuer die Anzeige."""
    from apps.korrespondenz.models import Schreiben

    ergebnis = {}
    for s in Schreiben.objects.filter(bk_mieterabrechnung_id__in=list(ma_ids)).exclude(status='verworfen').order_by('erstellt_am', 'pk'):
        ergebnis[s.bk_mieterabrechnung_id] = s
    return ergebnis


def _ist_nachzahlung(ma) -> bool:
    """Fordert diese Version vom Mieter etwas? Version 1: Ergebnis > 0, Korrektur: zu buchende Differenz > 0."""
    betrag = ma.buchung_brutto if ma.abrechnung.version > 1 else ma.ergebnis_brutto
    return betrag > 0


def _heute() -> date:
    return verbuchung._heute()


# ---------------------------------------------------------------------------
# Versandvorschau (nur lesend)
# ---------------------------------------------------------------------------

def _vorlage_oder_meldung(objekt) -> tuple:
    """``(Vorlage-Version oder None, Meldung)``: ist eine freigegebene Vorlage fuer das Anschreiben vorhanden?"""
    from apps.korrespondenz.services import bk_anbindung_service, vorlage_service
    from apps.korrespondenz.services.vorlage_service import VorlageNichtGefunden

    try:
        version = vorlage_service.aktive_version(vorlage_service.aufloesen(bk_anbindung_service.VORLAGE_CODE, objekt))
    except VorlageNichtGefunden as exc:
        return None, str(exc)
    return version, ''


def _kanal_entscheidung(version, ma, kanal):
    from apps.korrespondenz.services import kanal_service

    if version is None:
        return None
    return kanal_service.kanal_aufloesen(version.vorlage, ma.mietvertrag.mieter.zustell_adressat(), kanal=kanal)


def _warnungen_mieter(ma, objekt, entscheidung, heute: date) -> list:
    """Warnungen je Mieterabrechnung: ehemaliger Mieter (N62), Mailversand am Objekt aus, Brief + knappe Frist (``zugang_vor_frist_unsicher``, 4.6)."""
    warnungen = []
    vertrag = ma.mietvertrag
    nr = vertrag.vertragsnummer
    if vertrag.ende is not None and vertrag.ende < heute:
        warnungen.append(_warnung(
            'anschrift_pruefen_ehemaliger_mieter',
            f'Vertrag {nr}: Das Mietverhältnis ist am {vertrag.ende:%d.%m.%Y} beendet; bitte prüfen, ob die hinterlegte Anschrift des Mieters noch gilt (Nachsendeadresse).',
            mietvertrag_id=ma.mietvertrag_id))
    if entscheidung is not None and entscheidung.kanal == 'email' and not objekt.mailversand_aktiv:
        warnungen.append(_warnung(
            'mailversand_inaktiv',
            f'Vertrag {nr}: Der E-Mail-Versand ist für das Objekt nicht freigeschaltet; das Schreiben wird als „Versand fehlgeschlagen“ markiert und kann als Brief versendet werden.',
            mietvertrag_id=ma.mietvertrag_id))
    kanal = entscheidung.kanal if entscheidung is not None else 'brief'
    if (kanal == 'brief' and ma.mietverhaeltnis_art == 'wohnraum' and _ist_nachzahlung(ma) and ma.versendet_am is None
            and heute + timedelta(days=ZUGANG_BRIEF_PUFFER_TAGE) > ma.abrechnung.frist_bis):
        warnungen.append(_warnung(
            'zugang_vor_frist_unsicher',
            f'Vertrag {nr}: Bei Versand als Brief ist der Zugang bis zum Ende der Abrechnungsfrist ({ma.abrechnung.frist_bis:%d.%m.%Y}) nicht sicher '
            f'(Versandtag + {ZUGANG_BRIEF_PUFFER_TAGE} Tage liegt danach); die Nachzahlung kann sonst verfristet sein (§ 556 Abs. 3 BGB).',
            mietvertrag_id=ma.mietvertrag_id))
    return warnungen


def _zeile_vorschau(ma, objekt, version, schreiben, letztes, kanal, heute: date, kopf_ok: bool) -> dict:
    entscheidung = _kanal_entscheidung(version, ma, kanal)
    nr = ma.mietvertrag.vertragsnummer
    hindernisse = []
    if kopf_ok and ma.dokument_id is None and ma.versendet_am is None:
        hindernisse.append(_hindernis('pdf_fehlt', f'Vertrag {nr}: Das finale PDF der Abrechnung ist noch nicht erzeugt; bitte zuerst die PDFs erzeugen.',
                                      mietvertrag_id=ma.mietvertrag_id))
    if ma.versendet_am is not None:
        zustand = 'versendet'
    elif schreiben is not None:
        zustand = 'vorbereitet'
    elif hindernisse or not kopf_ok:
        zustand = 'blockiert'
    else:
        zustand = 'bereit'
    anzeige = schreiben or letztes
    return {
        'mieterabrechnung': ma.pk, 'mietvertrag': ma.mietvertrag_id, 'vertragsnummer': nr, 'mieter_name': ma.mietvertrag.mieter.name,
        'empfaenger_name': ma.mietvertrag.mieter.zustell_adressat().name, 'ergebnis_brutto': ma.ergebnis_brutto, 'buchung_brutto': ma.buchung_brutto,
        'dokument': ma.dokument_id is not None, 'kanal': entscheidung.kanal if entscheidung is not None else None,
        'kanal_hinweis': entscheidung.hinweis if entscheidung is not None else '',
        'schreiben': None if anzeige is None else {'id': anzeige.pk, 'nummer': anzeige.nummer, 'status': anzeige.status, 'kanal': anzeige.kanal},
        'versandweg': ma.versandweg, 'versendet_am': ma.versendet_am, 'zustand': zustand,
        'hindernisse': hindernisse, 'warnungen': _warnungen_mieter(ma, objekt, entscheidung, heute),
    }


def versandvorschau(abrechnung, kanal=None) -> dict:
    """Vorschau des Versands (nur lesend, JSON-faehig, in jedem Status und unabhaengig von den Schaltern): je Mieter Kanal, Zustand (bereit/vorbereitet/versendet/blockiert),
    Hindernisse (``pdf_fehlt``) und Warnungen (``anschrift_pruefen_ehemaliger_mieter``, ``mailversand_inaktiv``, ``zugang_vor_frist_unsicher``); ``versandbereit`` nur, wenn Schalter
    frei, Vorlage freigegeben, Kopfstatus verbucht/versendet und kein Hindernis. ``kanal`` nur ``None``/'brief'."""
    _pruefe_kanal(kanal)
    abr = _abrechnung(abrechnung)
    objekt, heute = abr.objekt, _heute()
    zeilen = _zeilen(abr)
    kopf_ok = abr.status in STATUS_KOPF_VERSENDBAR
    version, vorlage_meldung = _vorlage_oder_meldung(objekt)
    offene, letzte = _offene_schreiben(z.pk for z in zeilen), _letztes_schreiben(z.pk for z in zeilen)
    mieter = [_zeile_vorschau(z, objekt, version, offene.get(z.pk), letzte.get(z.pk), kanal, heute, kopf_ok) for z in zeilen]
    hindernisse = []
    if not kopf_ok:
        anzeige = dict(MietBKAbrechnung.STATUS_CHOICES)[abr.status]
        hindernisse.append(_hindernis('status_nicht_versandfaehig', f'Die Abrechnung hat den Status „{anzeige}“; versendet wird nur eine verbuchte Abrechnung.'))
    if version is None:
        hindernisse.append(_hindernis('vorlage_fehlt', f'Vorlage fehlt: {vorlage_meldung} Bitte die Vorlage "bk_abrechnung_mieter" anlegen und freigeben.'))
    for m in mieter:
        hindernisse += m['hindernisse']
    grund = verbuchung.freigabegrund(ust_noetig=False)
    schalter = {**verbuchung.schalterstand(), 'folgestellen_fertig': verbuchung._FOLGESTELLEN_6C4_FERTIG, 'frei': grund is None, 'grund': grund}
    offen_zu_tun = any(m['zustand'] == 'bereit' for m in mieter)
    daten = {
        'abrechnung': abr.pk, 'status': abr.status, 'frist_bis': abr.frist_bis, 'heute': heute, 'schalter': schalter, 'mieter': mieter,
        'versandstand': versandstand(abr, zeilen),
        'hindernisse': hindernisse,
        'warnungen': [w for m in mieter for w in m['warnungen']],
        'versandbereit': kopf_ok and version is not None and not hindernisse and grund is None and offen_zu_tun,
    }
    return _json(daten)


def versandstand(abrechnung, zeilen=None) -> dict:
    """Zaehler fuer die Anzeige: ``{gesamt, mit_pdf, versendet}`` der Mieterabrechnungen dieser Version."""
    zeilen = zeilen if zeilen is not None else _zeilen(abrechnung)
    return {'gesamt': len(zeilen), 'mit_pdf': sum(1 for z in zeilen if z.dokument_id is not None), 'versendet': sum(1 for z in zeilen if z.versendet_am is not None)}


# ---------------------------------------------------------------------------
# Versand vorbereiten (Anschreiben anlegen)
# ---------------------------------------------------------------------------

def _auswahl_vorbereiten(zeilen: list, ids, offene: dict) -> list:
    """Welche Mieterabrechnungen vorbereitet werden: ausdrueckliche Ids (auch Zweitversand), sonst alle, die weder versendet sind noch ein offenes Anschreiben haben."""
    if ids is not None:
        return _waehle(zeilen, ids)
    return [z for z in zeilen if z.versendet_am is None and z.pk not in offene]


@transaction.atomic
def bereite_versand_vor(abrechnung, user, *, ids=None, kanal=None) -> list:
    """Legt je gewaehlter Mieterabrechnung das Anschreiben an (``zur_pruefung``, gerendert, BK-Abrechnung als Anlage beim Freigeben). Rueckgabe: die Schreiben.

    Reihenfolge: (1) ``pruefe_bk_aktiv()`` (Schalter UND harte Code-Sperre), (2) Sperren Objekt -> Abrechnung -> Mieterabrechnungen, (3) Kopfstatus verbucht/versendet
    (``BKVersandKonflikt`` 'status'), (4) Hindernisse ALLER gewaehlten Mieter VOR dem ersten Schreiben (``pdf_fehlt``; ``BKVersandHindernisse``), (5) kein offenes
    Anschreiben (``BKVersandKonflikt`` 'schreiben_offen', 409), (6) je Mieter ``bk_anbindung_service.erstelle_schreiben`` - nicht erzeugbar/keine Vorlage -> ``ValidationError``
    und ALLES wird zurueckgerollt. Ohne ``ids``: alle noch nicht versendeten ohne offenes Anschreiben; ein Zweitversand braucht ausdrueckliche ``ids`` (erlaubt, sobald das
    alte Schreiben versendet oder verworfen ist; ``versendet_am`` bleibt der Erstversand)."""
    from apps.korrespondenz.services import bk_anbindung_service

    if user is None:
        raise ValidationError('Zum Vorbereiten des Versands ist ein Benutzer erforderlich.')
    _pruefe_kanal(kanal)
    verbuchung.pruefe_bk_aktiv()
    abr_id = getattr(abrechnung, 'pk', abrechnung)
    abr = verbuchung._sperre_objekt_und_abrechnung(abr_id)
    zeilen = _zeilen(abr, sperren=True)
    _pruefe_kopfstatus(abr)
    offene = _offene_schreiben(z.pk for z in zeilen)
    auswahl = _auswahl_vorbereiten(zeilen, ids, offene)
    if not auswahl:
        raise ValidationError('Es gibt keine Mieterabrechnung, für die ein Anschreiben vorzubereiten ist (alle sind versendet oder haben schon ein offenes Anschreiben).')
    fehler = []
    for z in auswahl:
        if z.dokument_id is None:
            fehler.append(_hindernis('pdf_fehlt', f'Vertrag {z.mietvertrag.vertragsnummer}: Das finale PDF der Abrechnung ist noch nicht erzeugt; bitte zuerst die PDFs erzeugen.',
                                     mietvertrag_id=z.mietvertrag_id))
    if fehler:
        raise BKVersandHindernisse(fehler)
    bereits = [z for z in auswahl if z.pk in offene]
    if bereits:
        nummern = ', '.join(sorted(z.mietvertrag.vertragsnummer for z in bereits))
        raise BKVersandKonflikt(f'Für die Mieterabrechnung (Vertrag {nummern}) gibt es bereits ein offenes Anschreiben; es muss erst versendet oder verworfen werden.',
                                'schreiben_offen')
    schreiben = []
    for z in auswahl:
        schreiben.append(bk_anbindung_service.erstelle_schreiben(z, user, kanal=kanal))
    return schreiben


# ---------------------------------------------------------------------------
# Versenden (freigeben, Versand anstossen)
# ---------------------------------------------------------------------------

def _stosse_versand_an(schreiben_id, user_id, kanal) -> None:
    """Nach dem Commit: E-Mail-/Brief-Versand ueber die bestehende Pipeline. ``kanal='brief'`` laeuft direkt (kein Mailversand, nur Druckstapel), sonst per Celery-Task.
    Wirft nie: ein Fehler (Broker weg, Versand abgelehnt) laesst das Schreiben ``freigegeben`` und ist beim naechsten ``versende`` erneut anstossbar."""
    from apps.korrespondenz.models import Schreiben
    from apps.korrespondenz.services import schreiben_service
    from apps.korrespondenz.tasks import versende_schreiben
    from django.contrib.auth import get_user_model

    try:
        if kanal == 'brief':
            schreiben = Schreiben.objects.get(pk=schreiben_id)
            user = get_user_model().objects.filter(pk=user_id).first() if user_id is not None else None
            schreiben_service.versenden(schreiben, user, kanal='brief')
        else:
            versende_schreiben.delay(str(schreiben_id), user_id, kanal)
    except Exception:  # noqa: BLE001 - nach dem Commit gibt es kein Zurueck
        logger.exception('Versand des BK-Anschreibens %s konnte nicht angestossen werden.', schreiben_id)


@transaction.atomic
def versende(abrechnung, user, *, ids=None, kanal=None) -> list:
    """Gibt die vorbereiteten Anschreiben frei (PDF samt BK-Abrechnung als Anlage -> DMS) und stoesst den Versand nach dem Commit an. Rueckgabe: die Schreiben.

    Reihenfolge: (1) ``pruefe_bk_aktiv()``, (2) Kopfstatus verbucht/versendet (``BKVersandKonflikt`` 'status'; die endgueltige Pruefung macht ``pruefe_versand_erlaubt`` vor dem
    Mailversand, auch fuer storniert/ersetzt in der Zwischenzeit), (3) je gewaehlter Mieterabrechnung muss ein Anschreiben in ``zur_pruefung``/``freigegeben``/
    ``versand_fehlgeschlagen`` stehen (sonst ``BKVersandKonflikt`` 'schreiben_fehlt'), (4) ``zur_pruefung`` -> ``freigegeben`` (``schreiben_service.freigeben``; ein Fehler rollt alles
    zurueck), (5) ``transaction.on_commit``: Versand anstossen. Ohne ``ids``: alle Mieterabrechnungen mit einem solchen Anschreiben. Der Kanal kann nur auf 'brief' gewechselt werden."""
    from apps.korrespondenz.services import schreiben_service

    if user is None:
        raise ValidationError('Zum Versenden ist ein Benutzer erforderlich.')
    _pruefe_kanal(kanal)
    verbuchung.pruefe_bk_aktiv()
    abr = _abrechnung(abrechnung)
    _pruefe_kopfstatus(abr)
    zeilen = _zeilen(abr)
    offene = _offene_schreiben(z.pk for z in zeilen)
    auswahl = _waehle(zeilen, ids) if ids is not None else [z for z in zeilen if z.pk in offene]
    fehlt = [z for z in auswahl if z.pk not in offene or offene[z.pk].status not in STATUS_SCHREIBEN_ZU_VERSENDEN]
    if fehlt or not auswahl:
        nummern = ', '.join(sorted(z.mietvertrag.vertragsnummer for z in fehlt)) or '-'
        raise BKVersandKonflikt(f'Es gibt kein vorbereitetes Anschreiben zum Versenden (Vertrag {nummern}); bitte zuerst den Versand vorbereiten.', 'schreiben_fehlt')
    schreiben = sorted((offene[z.pk] for z in auswahl), key=lambda s: str(s.pk))
    for s in schreiben:
        if s.status == 'zur_pruefung':
            schreiben_service.freigeben(s, user)
    user_id = user.pk
    for s in schreiben:
        transaction.on_commit(lambda sid=s.pk: _stosse_versand_an(sid, user_id, kanal))
    return schreiben


# ---------------------------------------------------------------------------
# Versand vermerken (Hook aus dem Schreiben-Pfad)
# ---------------------------------------------------------------------------

def _versandweg_von(schreiben) -> str:
    return _VERSANDWEG.get(schreiben.kanal, 'sonstig')


def _verschiebe_faelligkeit(ma, bezug: date) -> bool:
    """Verschiebt die Faelligkeit der Nachzahlung auf ``bezug`` + ``bk_faelligkeit_tage`` - NUR nach hinten und nur, wenn die Sollstellung noch etwas offen hat.

    Voraussetzungen: die Mieterabrechnung hat eine Sollstellung (Nachzahlung dieser Version; eine Vorversion bleibt unberuehrt), sie ist nicht storniert, ``ist_betrag`` < ``summe_brutto``
    (nicht voll bezahlt) und ohne aktive Mahnung/Verzinsung (deren Verzug beruht auf der bisherigen Faelligkeit); das neue Datum liegt NACH dem bisherigen. Keine Mahnwirkung (N22):
    es entstehen weder Mahnung noch Verzugszinsen. Der Aufrufer haelt die Sperre auf der Sollstellung. Rueckgabe: ob verschoben wurde."""
    if ma.sollstellung_id is None:
        return False
    ss = MietSollstellung.objects.get(pk=ma.sollstellung_id)
    if ss.storniert_am is not None or ss.ist_betrag >= ss.summe_brutto:
        return False
    neu = bezug + timedelta(days=ma.abrechnung.objekt.bk_faelligkeit_tage)
    if neu <= ss.faellig_am or verbuchung._hat_aktive_mahnung(ss):
        return False
    MietSollstellung.objects.filter(pk=ss.pk).update(faellig_am=neu)
    return True


def _schliesse_kopf_ab_wenn_fertig(abrechnung, user) -> bool:
    """Kopfstatus ``verbucht`` -> ``versendet``, sobald ALLE Mieterabrechnungen der Version ``versendet_am`` haben (auch Ergebnis 0). Kein Rueckweg. Der Aufrufer haelt die Abrechnungssperre."""
    if abrechnung.status != 'verbucht':
        return False
    if MietBKMieterabrechnung.objects.filter(abrechnung=abrechnung, versendet_am__isnull=True).exists():
        return False
    abrechnung.status = 'versendet'
    abrechnung.versendet_von, abrechnung.versendet_am = user, timezone.now()
    abrechnung.save(update_fields=['status', 'versendet_von', 'versendet_am'])
    return True


def _sperre_konto_und_sollstellung(ma) -> None:
    from apps.konten.models import Personenkonto

    if ma.sollstellung_id is None:
        return
    pk_id = MietSollstellung.objects.filter(pk=ma.sollstellung_id).values_list('personenkonto_id', flat=True).first()
    if pk_id is not None:
        Personenkonto.objects.select_for_update(of=('self',)).get(pk=pk_id)
    MietSollstellung.objects.select_for_update(of=('self',)).get(pk=ma.sollstellung_id)


def vermerke_versand(schreiben, user=None) -> str:
    """Hook: das BK-Anschreiben ist ``versendet`` -> Versand an der Mieterabrechnung vermerken. Rueckgabe: 'vermerkt' | 'schon_versendet' | 'abrechnung_inaktiv'.

    Sperren: Objekt (no_key) -> Abrechnung -> Mieterabrechnung -> Personenkonto -> Sollstellung (das Schreiben ist schon gesperrt). Ist der Kopf inzwischen storniert/ersetzt, wird
    NICHTS an der Abrechnung geaendert, nur eine Frontoffice-Aufgabe "Korrekturschreiben" angelegt. Ist ``versendet_am`` schon gesetzt (Zweitversand), passiert nichts (``versendet_am``
    bleibt der Erstversand, Set-once). Sonst: ``versandweg``/``versendet_am`` setzen, Faelligkeit nach hinten verschieben (E-Mail: Versandtag, Brief: Versandtag + ``ZUGANG_BRIEF_PUFFER_TAGE``),
    Kopf auf ``versendet``, wenn alle Mieterabrechnungen versendet sind."""
    from apps.korrespondenz.services import bk_anbindung_service

    ma_id = schreiben.bk_mieterabrechnung_id
    abrechnung_id = MietBKMieterabrechnung.objects.filter(pk=ma_id).values_list('abrechnung_id', flat=True).first()
    abrechnung = verbuchung._sperre_objekt_und_abrechnung(abrechnung_id)
    ma = MietBKMieterabrechnung.objects.select_for_update(of=('self',)).select_related('abrechnung__objekt', 'mietvertrag').get(pk=ma_id)
    if abrechnung.status not in STATUS_KOPF_VERSENDBAR:
        bk_anbindung_service.melde_korrekturschreiben(schreiben, user, abrechnung)
        return 'abrechnung_inaktiv'
    if ma.versendet_am is not None:
        return 'schon_versendet'
    _sperre_konto_und_sollstellung(ma)
    jetzt = timezone.now()
    ma.versandweg, ma.versendet_am = _versandweg_von(schreiben), jetzt
    ma.save(update_fields=['versandweg', 'versendet_am'])
    tag = _heute()
    _verschiebe_faelligkeit(ma, tag + timedelta(days=ZUGANG_BRIEF_PUFFER_TAGE) if ma.versandweg == 'brief' else tag)
    _schliesse_kopf_ab_wenn_fertig(abrechnung, user)
    return 'vermerkt'
