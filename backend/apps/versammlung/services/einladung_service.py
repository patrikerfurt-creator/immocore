"""
Einladungs-Service (Spec v1.1 Kap. 6–8) — Einladungs-PDF, Versandplan und
Multi-Kanal-Versand.

Drei Grundsätze aus der Spec, die hier durchgängig durchgehalten sind:

1. **Ein Dokument je EV, nicht je Person.** Die Owner-Regel B-Hybrid am
   ``Dokument`` erlaubt höchstens einen Kontext-FK — das Einladungs-PDF hängt
   deshalb am ``objekt``, der Personenbezug steht im ``EVVersandprotokoll``
   (Spec Kap. 8.2).
2. **Kein stiller Versand.** Ist nur ein Konsolen-/Dummy-Mailbackend
   konfiguriert, gilt der Versand als fehlgeschlagen statt als erledigt —
   sonst wäre eine EV "eingeladen", ohne dass eine Mail das Haus verlassen hat
   (dieselbe Falle wie bei den Handwerkeraufträgen, Commit 3fb630d).
3. **Keine stille Auslassung.** Nicht-PDF-Anlagen, fehlende Adressen und
   fehlende Termine führen zu klaren Meldungen, nicht zu einem stillschweigend
   unvollständigen Ergebnis.
"""
import csv
import io
import logging
from datetime import timedelta
from pathlib import Path

import weasyprint
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.text import slugify

from apps.dokumente.models import Dokument
from apps.dokumente.services import beleg_service
from apps.korrespondenz.services.anschrift_service import AnschriftZuLang
from apps.korrespondenz.services.render_service import RenderFehler
from apps.portal.models import PortalZustellung
from apps.portal.services import postfach_service, zugang_service, zustellweg_service
from apps.portal.services.postfach_service import PostfachFehler
from apps.versammlung.models import EVVersandprotokoll
from apps.versammlung.services import (
    einladung_anschreiben_service, ev_service, tagesordnung_service,
)

logger = logging.getLogger(__name__)

# Ladungsfrist § 24 Abs. 4 WEG — Unterschreitung macht Beschlüsse anfechtbar,
# nicht nichtig; deshalb Warnung statt Sperre.
LADUNGSFRIST_TAGE = 21

# Backends, die nie tatsächlich versenden. Zwilling zu
# ``apps.handwerker.tasks._NICHT_VERSANDFAEHIGE_BACKENDS`` — bewusst dupliziert
# statt eine private Funktion einer fremden App zu importieren. Sobald ein
# dritter Aufrufer dazukommt, gehört die Prüfung in einen gemeinsamen Helfer.
_NICHT_VERSANDFAEHIGE_BACKENDS = (
    'django.core.mail.backends.console.EmailBackend',
    'django.core.mail.backends.dummy.EmailBackend',
)

EPOST_UNTERORDNER = 'epost'


def versand_konfiguriert() -> bool:
    """Prüft, ob ``settings.EMAIL_BACKEND`` tatsächlich versendet.

    ``locmem`` (Django-Tests) gilt bewusst als versandfähig.
    """
    backend = settings.EMAIL_BACKEND
    if backend in _NICHT_VERSANDFAEHIGE_BACKENDS:
        return False
    if backend == 'django.core.mail.backends.smtp.EmailBackend' and not settings.EMAIL_HOST:
        return False
    if backend == 'config.email_backends.GraphEmailBackend' and not (
        settings.MS_GRAPH_TENANT_ID and settings.MS_GRAPH_CLIENT_ID
        and settings.MS_GRAPH_CLIENT_SECRET
    ):
        return False
    return True


def _erste_email(person) -> str:
    """Erste brauchbare E-Mail-Adresse einer Person.

    ``Person.emails`` (JSON-Liste) ist das neue Feld, ``Person.email`` das
    Legacy-Feld — beide sind im Bestand gefüllt, deshalb wird in dieser
    Reihenfolge gesucht. Einträge der JSON-Liste können Strings oder Dicts
    (``{"adresse": …}`` / ``{"email": …}``) sein.
    """
    for eintrag in (person.emails or []):
        if isinstance(eintrag, str) and eintrag.strip():
            return eintrag.strip()
        if isinstance(eintrag, dict):
            for schluessel in ('adresse', 'email', 'wert'):
                wert = (eintrag.get(schluessel) or '').strip()
                if wert:
                    return wert
    return (person.email or '').strip()


def _hat_portalzugang(person) -> bool:
    """Ob die Einladung an ``person`` (den Zusteller) ins Portal-Postfach gehen kann.

    Bei ausgeschaltetem Schalter ``PORTAL_ZUSTELLUNG_AKTIV`` immer ``False`` — der
    Kanal ``portal`` ist dann vorbereitet, aber nie das Ergebnis der
    Kanalermittlung. Eingeschaltet entscheidet ``zustellweg_service.portal_moeglich``
    (Zugang aktiv, nicht ruhend, gültige Zustimmung, Login-Adresse). Übergeben wird
    immer der Zusteller (``person.zustell_adressat()``), nie der Eigentümer.
    """
    if not settings.PORTAL_ZUSTELLUNG_AKTIV:
        return False
    return zustellweg_service.portal_moeglich(person)


def pruefe_ladungsfrist(ev) -> dict:
    """Ladungsfrist-Prüfung (§ 24 Abs. 4 WEG) — informativ, nie blockierend."""
    if not ev.termin:
        return {
            'termin': None, 'tage_bis_termin': None, 'frist_tage': LADUNGSFRIST_TAGE,
            'eingehalten': False,
            'warnung': 'Kein Termin gesetzt — die Ladungsfrist ist nicht prüfbar.',
        }

    tage = (ev.termin - timezone.now()).days
    eingehalten = tage >= LADUNGSFRIST_TAGE
    warnung = ''
    if not eingehalten:
        warnung = (
            f'Die Ladungsfrist von {LADUNGSFRIST_TAGE} Tagen (§ 24 Abs. 4 WEG) '
            f'ist unterschritten — bis zum Termin sind es noch {tage} Tage. '
            'Beschlüsse dieser Versammlung sind dadurch anfechtbar.'
        )
    return {
        'termin': ev.termin, 'tage_bis_termin': tage,
        'frist_tage': LADUNGSFRIST_TAGE, 'eingehalten': eingehalten,
        'warnung': warnung,
    }


def _anlagen_pruefen(anlagen_ids) -> list:
    """Lädt die Anlagen-Dokumente und stellt sicher, dass alles PDF ist."""
    if not anlagen_ids:
        return []

    dokumente = list(Dokument.objects.filter(id__in=anlagen_ids))
    gefunden = {str(d.id) for d in dokumente}
    fehlend = [str(a) for a in anlagen_ids if str(a) not in gefunden]
    if fehlend:
        raise ValidationError(
            'Anlage nicht gefunden: ' + ', '.join(fehlend)
        )

    keine_pdf = [d.dateiname for d in dokumente
                 if not d.dateiname.lower().endswith('.pdf')]
    if keine_pdf:
        raise ValidationError(
            'Nur PDF-Anlagen können an die Einladung angehängt werden — '
            'nicht möglich: ' + ', '.join(keine_pdf)
        )
    # Reihenfolge der Übergabe beibehalten, nicht die DB-Reihenfolge.
    nach_id = {str(d.id): d for d in dokumente}
    return [nach_id[str(a)] for a in anlagen_ids]


def _pymupdf():
    """Lädt PyMuPDF — bevorzugt unter dem aktuellen Namen ``pymupdf``.

    Der alte Alias ``fitz`` ist seit PyMuPDF 1.24 deprecated und wird in einer
    künftigen Version entfernt; ``requirements.txt`` pinnt nur ``>=1.24``, ein
    Major-Update käme also unbemerkt. Ohne diese Reihenfolge würde der Wegfall
    des Alias als "PyMuPDF ist nicht installiert" gemeldet — eine irreführende
    Diagnose, obwohl das Paket vorhanden ist. Der ``fitz``-Zweig bleibt für
    Umgebungen mit älterem PyMuPDF.
    """
    try:
        import pymupdf

        return pymupdf
    except ImportError:
        pass
    try:
        import fitz

        return fitz
    except ImportError as fehler:
        raise ValidationError(
            'PDF-Anlagen können nicht angehängt werden: PyMuPDF ist in diesem '
            'Container nicht installiert. Entweder das Image mit PyMuPDF bauen '
            'oder die Einladung ohne Anlagen erzeugen und die Anlagen separat '
            'versenden.'
        ) from fehler


def _haenge_anlagen_an(pdf_bytes: bytes, anlagen: list) -> bytes:
    """Hängt PDF-Anlagen an das gerenderte PDF an (PyMuPDF).

    WeasyPrint kann bestehende PDFs nicht zusammenführen. Fehlt PyMuPDF im
    Image, bricht die Erzeugung mit Betriebshinweis ab — die Anlage wird NICHT
    stillschweigend weggelassen.
    """
    if not anlagen:
        return pdf_bytes

    pymupdf = _pymupdf()

    ziel = pymupdf.open(stream=pdf_bytes, filetype='pdf')
    try:
        for dokument in anlagen:
            pfad = beleg_service.dokument_pfad(dokument)
            if not Path(pfad).exists():
                raise ValidationError(
                    f'Datei der Anlage "{dokument.dateiname}" fehlt auf der '
                    f'Ablage ({pfad}).'
                )
            with pymupdf.open(str(pfad)) as anlage:
                ziel.insert_pdf(anlage)
        return ziel.tobytes()
    finally:
        ziel.close()


def _rendere_einladung_dokument(ev, empfaenger, anlagen) -> bytes:
    """Die Einladung selbst: ``einladung.html`` mit Termin, Ort und Tagesordnung.

    Das Template ist unverändert; das Anschreiben wird davorgesetzt, nicht eingebaut.
    """
    kontext = {
        'ev': ev,
        'objekt': ev.objekt,
        'tagesordnung': tagesordnung_service.geordnete_tagesordnung(ev),
        'ladungsfrist': pruefe_ladungsfrist(ev),
        'empfaenger': empfaenger,
        'person': empfaenger.person if empfaenger else None,
        'anlagen': anlagen or [],
        'erstellt_am': timezone.now(),
    }
    html = render_to_string('versammlung/einladung.html', kontext)
    return weasyprint.HTML(string=html).write_pdf()


def _rendere_anschreiben(ev, empfaenger, anlagen):
    """Anschreiben (mit Vollmacht-Seite) auf dem Briefbogen; ``None`` ohne Standard-Briefbogen.

    Ohne aktiven Standard-Briefbogen (der Seed folgt mit Phase 7 der Korrespondenz)
    geht nur die Einladung raus - mit Warnung im Log. Fehlt dem Briefbogen dagegen
    eine Pflichtangabe (Anschrift des Empfängers, Bankkonto der WEG), wird NICHT
    stillschweigend ohne Anschreiben versendet, sondern mit ``ValidationError``
    abgebrochen - kein Brief mit Lücke.
    """
    briefbogen = einladung_anschreiben_service.standard_briefbogen()
    if briefbogen is None:
        logger.warning(
            'EV-Einladung: kein aktiver Standard-Briefbogen - Versand ohne Anschreiben.'
        )
        return None
    try:
        return einladung_anschreiben_service.rendere_anschreiben_pdf(
            ev, briefbogen, teilnehmer=empfaenger, anlagen=anlagen,
        )
    except (RenderFehler, AnschriftZuLang) as fehler:
        raise ValidationError(f'Anschreiben nicht erzeugbar: {fehler}') from fehler


def _fuege_pdfs_zusammen(*pdfs) -> bytes:
    """Fügt PDFs in der übergebenen Reihenfolge zusammen (PyMuPDF); ``None`` wird übersprungen."""
    teile = [pdf for pdf in pdfs if pdf]
    if len(teile) == 1:
        return teile[0]
    pymupdf = _pymupdf()
    ziel = pymupdf.open()
    try:
        for pdf in teile:
            with pymupdf.open(stream=pdf, filetype='pdf') as quelle:
                ziel.insert_pdf(quelle)
        return ziel.tobytes(deflate=True)
    finally:
        ziel.close()


def rendere_einladung(ev, *, empfaenger=None, anlagen=None) -> bytes:
    """Rendert den Einladungs-Stapel (ohne Persistierung): Anschreiben, dann Einladung.

    Reihenfolge: Anschreiben mit Vollmacht-Seite (Demme-Briefbogen) -> Einladung mit
    Tagesordnung (``einladung.html``). Die frei angehängten Anlagen folgen danach
    (``erzeuge_einladungs_pdf``); ``anlagen`` erscheint hier nur in den Verzeichnissen.

    ``empfaenger`` (``EVTeilnehmer``) erzeugt die personalisierte Fassung für den
    Postversand - mit Anschrift und Briefanrede. Ohne Empfänger entsteht die
    neutrale Fassung, die im DMS liegt und per Portal/Mail geht.
    """
    anschreiben = _rendere_anschreiben(ev, empfaenger, anlagen)
    einladung = _rendere_einladung_dokument(ev, empfaenger, anlagen)
    return _fuege_pdfs_zusammen(anschreiben, einladung)


@transaction.atomic
def erzeuge_einladungs_pdf(ev, erstellt_von, anlagen_ids=None) -> Dokument:
    """Erzeugt das Einladungs-PDF und legt es als DMS-Dokument am Objekt ab.

    Ein bereits vorhandenes Einladungs-PDF wird NICHT gelöscht (GoBD) —
    ``ev.einladungs_pdf`` zeigt danach auf die neue Fassung, die alte bleibt
    als Dokument am Objekt bestehen.
    """
    if not ev.termin or not ev.ort.strip():
        raise ValidationError(
            'Für die Einladung müssen Termin und Ort feststehen (Task 1).'
        )
    if not ev.tagesordnung.exists():
        raise ValidationError(
            'Für die Einladung muss die Tagesordnung mindestens einen Punkt '
            'enthalten (Task 2).'
        )

    anlagen = _anlagen_pruefen(anlagen_ids)
    pdf_bytes = _haenge_anlagen_an(rendere_einladung(ev, anlagen=anlagen), anlagen)

    dateiname = f'Einladung_EV_{ev.termin:%Y-%m-%d}.pdf'
    dokument = Dokument.objects.create(
        datei=ContentFile(pdf_bytes, name=dateiname),
        dateiname=dateiname,
        kategorie='EV-Einladung',
        dokument_typ='korrespondenz',
        beschreibung=(
            f'Einladung zur Eigentümerversammlung am '
            f'{ev.termin:%d.%m.%Y} — {ev.objekt.bezeichnung}'
        ),
        # Owner-Regel B-Hybrid: ausschließlich objekt, nie zusätzlich person.
        objekt=ev.objekt,
        hochgeladen_von=erstellt_von,
    )

    ev.einladungs_pdf = dokument
    ev.save(update_fields=['einladungs_pdf'])
    ev_service.vermerke_ereignis(
        ev, 'einladung_erzeugt', erstellt_von,
        text=(
            f'Einladungs-PDF erzeugt ({len(anlagen)} Anlage(n), '
            f'{ev.tagesordnung.count()} TOP).'
        ),
        neuer_wert=dateiname,
    )
    # Ist Task 3 bereits erledigt (und das Register aus Task 1 vorhanden),
    # wandert auch eine neu erzeugte Fassung sofort in die Hausakte.
    ev_service.lege_einladung_in_hausakte_ab(ev, erstellt_von)
    return dokument


PORTAL_HINWEIS_AUS = (
    'Der Kanal "Portal" ist erst nutzbar, wenn das Modul '
    'Eigentümer-Portal umgesetzt ist (Spec Kap. 11). Bis dahin werden '
    'alle Eigentümer per E-Mail oder EPost geladen.'
)
PORTAL_HINWEIS_AN = (
    'Eigentümer mit Portal-Zugang und Zustimmung zur Portal-Zustellung erhalten die '
    'Einladung im Portal-Postfach und werden per E-Mail benachrichtigt. Die '
    'Einladung gilt erst mit dem Abruf im Portal als zur Kenntnis genommen — eine '
    'Zugangsfiktion gibt es nicht. Wer eine Postkopie gewählt hat, bekommt '
    'zusätzlich einen Brief. Alle anderen werden per E-Mail oder EPost geladen.'
)


def portal_aktiv() -> bool:
    """Schalter ``PORTAL_ZUSTELLUNG_AKTIV`` (Portal-Postfach als Zustellweg)."""
    return bool(settings.PORTAL_ZUSTELLUNG_AKTIV)


def portal_hinweis() -> str:
    return PORTAL_HINWEIS_AN if portal_aktiv() else PORTAL_HINWEIS_AUS


def versandplan(ev) -> dict:
    """Ermittelt je Teilnehmer den vorgeschlagenen Versandkanal (Spec Kap. 8.1).

    Der Plan ist ein Vorschlag — die Verwaltung darf jeden Kanal überschreiben.
    Teilnehmer ohne Stimmkraft (Eigentümerwechsel nach Ladung) werden
    mitgeliefert, aber als ``nicht_stimmberechtigt`` markiert.
    """
    eintraege = []
    for teilnehmer in ev.teilnehmer.select_related(
        'person', 'person__zustellungsbevollmaechtigter'
    ).all():
        person = teilnehmer.person
        # Zustellung geht an den Bevollmächtigten, falls einer hinterlegt ist.
        zusteller = person.zustell_adressat()
        email = _erste_email(zusteller)
        portal = _hat_portalzugang(zusteller)

        zb_hinweis = (
            f'Zustellung an Bevollmächtigten: {zusteller.name}. '
            if zusteller.pk != person.pk else ''
        )

        if portal and email:
            kanal, hinweis = 'portal', zb_hinweis
        elif email:
            kanal, hinweis = 'email', zb_hinweis
        else:
            kanal = 'epost'
            hinweis = zb_hinweis + 'Keine E-Mail-Adresse hinterlegt — Postversand.'
            if not (zusteller.adresse or '').strip():
                hinweis = zb_hinweis + (
                    'Weder E-Mail-Adresse noch Anschrift hinterlegt — die '
                    'Einladung kann nicht zugestellt werden.'
                )

        eintraege.append({
            'teilnehmer_id': str(teilnehmer.id),
            'person_id': str(person.id),
            'name': person.name,
            'kanal': kanal,
            'empfaenger': email or (zusteller.adresse or '').replace('\n', ', '),
            'hat_email': bool(email),
            'hat_portalzugang': portal,
            'stimmkraft': teilnehmer.stimmkraft,
            'nicht_stimmberechtigt': teilnehmer.stimmkraft == 0,
            'hinweis': hinweis,
        })

    eintraege.sort(key=lambda e: e['name'])
    zusammenfassung = {kanal: 0 for kanal in ('portal', 'email', 'epost')}
    for eintrag in eintraege:
        zusammenfassung[eintrag['kanal']] += 1

    return {
        'ev_id': str(ev.id),
        'eintraege': eintraege,
        'zusammenfassung': zusammenfassung,
        'anzahl': len(eintraege),
        'ladungsfrist': pruefe_ladungsfrist(ev),
        'portal_verfuegbar': portal_aktiv(),
        'portal_hinweis': portal_hinweis(),
    }


def epost_verzeichnis(ev) -> Path:
    """Zielordner für den Postversand — immer unterhalb von ``MEDIA_ROOT``.

    Pfade sind damit Container-Pfade (``/app/media/epost/…``) und nie
    Host-/Windows-Pfade.
    """
    datum = ev.termin.strftime('%Y-%m-%d') if ev.termin else 'ohne-termin'
    return Path(settings.MEDIA_ROOT) / EPOST_UNTERORDNER / f'EV_{ev.id}_{datum}'


def _schreibe_epost(teilnehmer, ordner: Path, pdf_bytes: bytes) -> Path:
    """Schreibt die (bereits gerenderte) personalisierte PDF für einen Postempfänger.

    Die lose Datei im ``epost``-Ordner bleibt der Weg fürs manuelle Druck-/
    Kuvertier-Handling; die revisionssichere Ablage in der Eigentümerakte
    besorgt ``_lege_persoenliche_einladung_ab`` aus denselben Bytes.
    """
    person = teilnehmer.person.zustell_adressat()
    name = slugify(f'{person.nachname}-{person.vorname}') or slugify(person.name) or 'empfaenger'
    pfad = ordner / f'{name}_Einladung.pdf'
    pfad.write_bytes(pdf_bytes)
    return pfad


def _hat_anschrift(person) -> bool:
    """Postanschrift in den Einzelfeldern vorhanden (wie vom Anschreiben verlangt)."""
    return any((getattr(person, feld) or '').strip() for feld in ('strasse', 'plz', 'ort'))


def _email_pdf(ev, teilnehmer, zusteller) -> bytes:
    """PDF für den E-Mail-Versand: personalisiert, wenn eine Anschrift vorliegt.

    Das Anschreiben trägt ein Anschriftfeld (Straße/PLZ/Ort). E-Mail-Empfänger
    ohne Postanschrift können es nicht erhalten — für sie geht (und in die Akte
    kommt) die neutrale Fassung ("An die Wohnungseigentümer"), statt den Versand
    scheitern zu lassen. EPost braucht ohnehin eine Anschrift und bleibt immer
    personalisiert.
    """
    if _hat_anschrift(zusteller):
        return rendere_einladung(ev, empfaenger=teilnehmer)
    return rendere_einladung(ev)


def _persoenlicher_dateiname(ev, person) -> str:
    """Dateiname der personenbezogenen Ablage — nach dem Eigentümer, nicht dem Zusteller."""
    name = slugify(f'{person.nachname}-{person.vorname}') or slugify(person.name) or 'eigentuemer'
    return f'Einladung_EV_{ev.termin:%Y-%m-%d}_{name}.pdf'


def _lege_persoenliche_einladung_ab(ev, person, pdf_bytes: bytes, versendet_von) -> Dokument:
    """Legt das tatsächlich versendete persönliche Schreiben als Dokument der Person ab.

    Personenbezug (``person=…``, sonst KEIN Kontext-FK) ist der Grund, dass es in
    der Eigentümerakte erscheint (Regel 1: personenbezogen, zeitunabhängig) — anders
    als die neutrale Fassung, die als ein Dokument je EV am Objekt in der Hausakte
    liegt. ``dokument_datum`` = Versanddatum für die zeitliche Abgrenzung der Akte.

    Owner-Regel B-Hybrid: ausschließlich ``person``, nie zusätzlich objekt/einheit.
    """
    dateiname = _persoenlicher_dateiname(ev, person)
    return Dokument.objects.create(
        datei=ContentFile(pdf_bytes, name=dateiname),
        dateiname=dateiname,
        kategorie='EV-Einladung',
        dokument_typ='korrespondenz',
        beschreibung=(
            f'Persönliche Einladung zur Eigentümerversammlung am '
            f'{ev.termin:%d.%m.%Y} — {person.name}'
        ),
        dokument_datum=timezone.localdate(),
        person=person,
        hochgeladen_von=versendet_von,
    )


def _schreibe_epost_csv(ordner: Path, zeilen: list) -> Path:
    """Begleitliste für den Postversand.

    Semikolon-getrennt und UTF-8 **mit BOM** — so öffnet Excel die Datei ohne
    Import-Dialog und mit korrekten Umlauten.
    """
    puffer = io.StringIO()
    writer = csv.writer(puffer, delimiter=';', lineterminator='\r\n')
    writer.writerow(['Name', 'Anschrift', 'Einheiten', 'PDF-Datei'])
    for zeile in zeilen:
        writer.writerow(zeile)

    pfad = ordner / 'versand.csv'
    pfad.write_text(puffer.getvalue(), encoding='utf-8-sig')
    return pfad


def _versende_mail(ev, teilnehmer, adresse: str, pdf_bytes: bytes, dateiname: str) -> None:
    kontext = {
        'ev': ev, 'objekt': ev.objekt,
        'person': teilnehmer.person.zustell_adressat(),
        'tagesordnung': tagesordnung_service.geordnete_tagesordnung(ev),
        'ladungsfrist': pruefe_ladungsfrist(ev),
    }
    text_body = render_to_string('email/ev_einladung.txt', kontext)
    html_body = render_to_string('email/ev_einladung.html', kontext)

    mail = EmailMultiAlternatives(
        subject=(
            f'Einladung zur Eigentümerversammlung '
            f'{ev.objekt.bezeichnung} am {ev.termin:%d.%m.%Y}'
        ),
        body=text_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[adresse],
    )
    mail.attach_alternative(html_body, 'text/html')
    mail.attach(dateiname, pdf_bytes, 'application/pdf')
    mail.send()


KEINE_ANSCHRIFT_POSTKOPIE = 'Keine Anschrift hinterlegt - Postkopie nicht zustellbar.'


def _portal_titel(ev) -> str:
    return (
        f'Einladung zur Eigentümerversammlung {ev.objekt.bezeichnung} '
        f'am {ev.termin:%d.%m.%Y}'
    )


def _bereits_bereitgestellt(ev, person, zusteller):
    """Aktive Postfach-Zustellung dieser Einladung (EV + Eigentümer), sonst ``None``.

    Eine Zustellung gilt nur, solange sie nicht älter ist als die aktuelle Fassung des
    Einladungs-PDFs: wurde die Einladung neu erzeugt (Nachtrag), wird neu zugestellt.
    """
    zugang = zustellweg_service.zugang_fuer_empfaenger(person)
    if zugang is None:
        return None
    zustellung = PortalZustellung.objects.filter(
        zugang=zugang, person=person, ev=ev, quelle=PortalZustellung.QUELLE_VERSAMMLUNG,
        zurueckgezogen_am__isnull=True, nachgetragen_am__isnull=True,
    ).order_by('-bereitgestellt_am').first()
    if zustellung is None:
        return None
    if zustellung.bereitgestellt_am < ev.einladungs_pdf.hochgeladen_am:
        return None
    return zustellung


def _stelle_einladung_bereit(ev, teilnehmer, zusteller, persoenlich: bytes, versendet_von):
    """Legt die persönliche Einladung ab und stellt sie im Portal-Postfach bereit.

    Rückgabe ``(zustellung, dokument, neu)``. Der Eigentümer (nicht der Zusteller) ist
    die ``person`` der Zustellung. Wirft ``PostfachFehler``; Dokument und Zustellung
    entstehen dann gemeinsam oder gar nicht (Savepoint).
    """
    person = teilnehmer.person
    if not zustellweg_service.portal_moeglich(zusteller):
        raise PostfachFehler(
            zustellweg_service.ablehnungsgrund(zusteller) or 'Portal-Zustellung nicht möglich.'
        )
    vorhanden = _bereits_bereitgestellt(ev, person, zusteller)
    if vorhanden is not None:
        return vorhanden, vorhanden.dokument, False
    with transaction.atomic():
        dokument = _lege_persoenliche_einladung_ab(ev, person, persoenlich, versendet_von)
        zustellung = postfach_service.stelle_bereit(
            person, dokument, quelle=PortalZustellung.QUELLE_VERSAMMLUNG,
            titel=_portal_titel(ev), kategorie='Versammlung', objekt=ev.objekt, ev=ev,
        )
    return zustellung, dokument, True


def _rueckfall_kanal(eintrag) -> str:
    """Bisheriger Weg, wenn die Portal-Zustellung scheitert: E-Mail, sonst E-Post."""
    return 'email' if eintrag['hat_email'] else 'epost'


def _verknuepfe_portal_protokoll(zustellung, protokoll) -> None:
    """Hängt die Portal-Protokollzeile an die Zustellung (einmalig, One-to-One)."""
    if zustellung.ev_versandprotokoll_id is None:
        zustellung.ev_versandprotokoll = protokoll
        zustellung.save(update_fields=['ev_versandprotokoll'])


def _lege_postkopie_ab(ev, teilnehmer, zusteller, zustellung, dokument, persoenlich,
                       epost_ordner, epost_zeilen, versendet_von):
    """Postkopie der Portal-Einladung über den E-Post-Weg (Ordner, PDF, ``versand.csv``-Zeile).

    Geht an die Anschrift des Zustellers; schreibt eine zweite Protokollzeile
    ``kanal='epost'``. Ergebnis (erledigt/fehlgeschlagen) landet an der Zustellung.
    Rückgabe: ``True`` bei geschriebener Kopie.
    """
    if not (zusteller.adresse or '').strip():
        postfach_service.vermerke_postkopie(zustellung, fehler=KEINE_ANSCHRIFT_POSTKOPIE)
        return False
    try:
        pdf = persoenlich if _hat_anschrift(zusteller) else rendere_einladung(
            ev, empfaenger=teilnehmer)
        pfad = _schreibe_epost(teilnehmer, epost_ordner, pdf)
    except (ValidationError, OSError) as fehler:
        logger.warning('Postkopie der EV-Einladung an %s nicht erzeugt: %s', zusteller.name, fehler)
        text = ' '.join(fehler.messages) if isinstance(fehler, ValidationError) else str(fehler)
        postfach_service.vermerke_postkopie(zustellung, fehler=f'Postkopie nicht erzeugt: {text}')
        return False
    anschrift = (zusteller.adresse or '').replace('\n', ', ')
    epost_zeilen.append([
        zusteller.name, anschrift,
        ', '.join(teilnehmer.anteile.values_list('einheit_nr_snapshot', flat=True)),
        pfad.name,
    ])
    kopie_protokoll = EVVersandprotokoll.objects.create(
        ev=ev, person=teilnehmer.person, kanal='epost', status='erfolgreich',
        empfaenger=anschrift[:255], epost_pfad=str(pfad)[:500], fehlertext='',
        versendet_von=versendet_von, dokument=dokument,
    )
    postfach_service.vermerke_postkopie(zustellung, ev_protokoll=kopie_protokoll)
    return True


def _schliesse_portal_zustellung_ab(ev, teilnehmer, zusteller, zustellung, protokoll,
                                    persoenlich, epost_ordner, epost_zeilen, ergebnis,
                                    versendet_von):
    """Nach der Portal-Protokollzeile: Zustellung verknüpfen, offene Postkopie ablegen.

    Rückgabe: der (ggf. neu angelegte) E-Post-Ordner. Ein nicht anlegbarer Ordner
    macht die Postkopie zur fehlgeschlagenen Kopie (Aufgabe), nicht den Versand.
    """
    _verknuepfe_portal_protokoll(zustellung, protokoll)
    if zustellung.kopie_status not in (
        PortalZustellung.KOPIE_OFFEN, PortalZustellung.KOPIE_FEHLGESCHLAGEN,
    ):
        return epost_ordner
    try:
        if epost_ordner is None:
            epost_ordner = epost_verzeichnis(ev)
            epost_ordner.mkdir(parents=True, exist_ok=True)
    except OSError as fehler:
        epost_ordner = None
        postfach_service.vermerke_postkopie(
            zustellung, fehler=f'E-Post-Ablage fehlgeschlagen: {fehler}')
        ergebnis['postkopien_fehlgeschlagen'] += 1
        return epost_ordner
    geschrieben = _lege_postkopie_ab(
        ev, teilnehmer, zusteller, zustellung, protokoll.dokument, persoenlich,
        epost_ordner, epost_zeilen, versendet_von,
    )
    ergebnis['postkopien' if geschrieben else 'postkopien_fehlgeschlagen'] += 1
    return epost_ordner


def versende_einladungen(ev, versendet_von, plan: dict = None) -> dict:
    """Versendet die Einladungen über die gewählten Kanäle (Spec Kap. 8).

    ``plan``: ``{teilnehmer_id: kanal}`` — überschreibt den Vorschlag aus
    ``versandplan()``. Nicht genannte Teilnehmer bekommen den Vorschlagskanal.

    Bewusst NICHT in einer Transaktion um den ganzen Lauf: ein Mailfehler beim
    zwanzigsten Empfänger darf die neunzehn erfolgreichen Protokollzeilen nicht
    zurückrollen — sonst wäre nach einem Teilfehler nicht mehr feststellbar,
    wer die Einladung schon hat. Jede Protokollzeile wird einzeln geschrieben.

    Rückgabe: ``{'gesamt', 'erfolgreich', 'fehlgeschlagen', 'uebersprungen',
    'kanaele', 'epost_ordner', 'fehler'}``.

    Bei eingeschaltetem ``PORTAL_ZUSTELLUNG_AKTIV`` kommen hinzu: ``postkopien``
    (geschriebene Postkopien zu Portal-Zustellungen, NICHT in ``gesamt``),
    ``postkopien_fehlgeschlagen`` und ``rueckfaelle`` (Portal-Zustellung gescheitert,
    stattdessen E-Mail/E-Post: ``[{'name', 'kanal', 'text'}]``). Der Kanal
    ``portal`` stellt das persönliche PDF im Portal-Postfach bereit (Benachrichtigung
    macht das Portal; das Mail-Gate ``mailversand_aktiv`` gilt dafür nicht) und
    fällt bei ``PostfachFehler`` auf den bisherigen Weg zurück.
    """
    if ev.einladungs_pdf_id is None:
        raise ValidationError(
            'Es gibt noch kein Einladungs-PDF — bitte zuerst erzeugen.'
        )

    vorschlag = versandplan(ev)
    gewuenscht = {str(k): v for k, v in (plan or {}).items()}
    erlaubte_kanaele = {'portal', 'email', 'epost'}
    unbekannt = set(gewuenscht.values()) - erlaubte_kanaele
    if unbekannt:
        raise ValidationError('Unbekannter Versandkanal: ' + ', '.join(sorted(unbekannt)))

    mail_moeglich = versand_konfiguriert()
    # Objektbezogenes Versand-Gate (schrittweiser Rollout): E-Mail-Einladungen
    # gehen nur raus, wenn das Objekt freigeschaltet ist (Objekt.mailversand_aktiv).
    # EPost/Portal bleiben unberührt — ein noch nicht "live" geschaltetes Objekt
    # kann weiterhin per Brief geladen werden.
    objekt_freigeschaltet = bool(ev.objekt_id and ev.objekt.mailversand_aktiv)
    # Versendet und abgelegt wird je Empfänger die PERSONALISIERTE Fassung
    # (gleiche Bytes für Mailanhang/EPost-Datei und die Eigentümerakte-Ablage) —
    # die neutrale Objekt-Fassung bleibt als ein Dokument je EV in der Hausakte.

    teilnehmer_nach_id = {
        str(t.id): t for t in ev.teilnehmer.select_related(
            'person', 'person__zustellungsbevollmaechtigter'
        ).all()
    }
    epost_ordner = None
    epost_zeilen = []
    ergebnis = {
        'gesamt': 0, 'erfolgreich': 0, 'fehlgeschlagen': 0, 'uebersprungen': 0,
        'kanaele': {'portal': 0, 'email': 0, 'epost': 0},
        'epost_ordner': '', 'fehler': [],
    }
    mit_portal = portal_aktiv()
    if mit_portal:
        ergebnis.update(postkopien=0, postkopien_fehlgeschlagen=0, rueckfaelle=[])

    for eintrag in vorschlag['eintraege']:
        teilnehmer = teilnehmer_nach_id[eintrag['teilnehmer_id']]
        person = teilnehmer.person
        # Postadresse/Name beim Postversand richten sich nach dem Zusteller.
        zusteller = person.zustell_adressat()
        kanal = gewuenscht.get(eintrag['teilnehmer_id'], eintrag['kanal'])
        ergebnis['gesamt'] += 1

        status = 'erfolgreich'
        fehlertext = ''
        empfaenger = eintrag['empfaenger']
        epost_pfad = ''
        dokument = None
        zustellung = None
        persoenlich = None

        try:
            if kanal == 'portal' and mit_portal:
                persoenlich = _email_pdf(ev, teilnehmer, zusteller)
                try:
                    zustellung, dokument, _ = _stelle_einladung_bereit(
                        ev, teilnehmer, zusteller, persoenlich, versendet_von,
                    )
                except PostfachFehler as grund:
                    kanal = _rueckfall_kanal(eintrag)
                    rueckfall_text = (
                        f'Portal-Zustellung nicht möglich ({grund}) — '
                        f'stattdessen Versand per {"E-Mail" if kanal == "email" else "EPost"}.'
                    )
                    ergebnis['rueckfaelle'].append(
                        {'name': person.name, 'kanal': kanal, 'text': rueckfall_text})
                    fehlertext = rueckfall_text
            if zustellung is not None:
                empfaenger = zugang_service.person_email(zusteller)
            elif kanal == 'portal':
                # Ohne Portalmodul gibt es keinen Zustellweg — nicht als
                # Erfolg verbuchen, sonst gilt der Eigentümer als geladen.
                status = 'uebersprungen'
                fehlertext = (
                    'Kanal "Portal" ist noch nicht verfügbar (Modul '
                    'Eigentümer-Portal, Spec Kap. 11).'
                )
            elif kanal == 'email':
                if not eintrag['hat_email']:
                    status = 'uebersprungen'
                    fehlertext = 'Keine E-Mail-Adresse hinterlegt.'
                elif not objekt_freigeschaltet:
                    status = 'uebersprungen'
                    fehlertext = (
                        'Objekt ist noch nicht für den E-Mail-Versand '
                        'freigeschaltet (mailversand_aktiv=False) — Einladung '
                        'ggf. per Post/EPost versenden.'
                    )
                elif not mail_moeglich:
                    status = 'fehlgeschlagen'
                    fehlertext = (
                        'E-Mail-Versand ist auf diesem Server nicht '
                        f'konfiguriert (EMAIL_BACKEND={settings.EMAIL_BACKEND!r}) '
                        '— es wurde nichts versendet.'
                    )
                else:
                    persoenlich = _email_pdf(ev, teilnehmer, zusteller)
                    _versende_mail(
                        ev, teilnehmer, empfaenger, persoenlich,
                        _persoenlicher_dateiname(ev, person),
                    )
                    dokument = _lege_persoenliche_einladung_ab(
                        ev, person, persoenlich, versendet_von,
                    )
            elif kanal == 'epost':
                if not (zusteller.adresse or '').strip():
                    status = 'uebersprungen'
                    fehlertext = 'Keine Anschrift hinterlegt — Postversand nicht möglich.'
                else:
                    if epost_ordner is None:
                        epost_ordner = epost_verzeichnis(ev)
                        epost_ordner.mkdir(parents=True, exist_ok=True)
                    persoenlich = rendere_einladung(ev, empfaenger=teilnehmer)
                    pfad = _schreibe_epost(teilnehmer, epost_ordner, persoenlich)
                    epost_pfad = str(pfad)
                    dokument = _lege_persoenliche_einladung_ab(
                        ev, person, persoenlich, versendet_von,
                    )
                    empfaenger = (zusteller.adresse or '').replace('\n', ', ')
                    epost_zeilen.append([
                        zusteller.name, empfaenger,
                        ', '.join(teilnehmer.anteile.values_list(
                            'einheit_nr_snapshot', flat=True)),
                        pfad.name,
                    ])
        except Exception as fehler:            # noqa: BLE001 — s. Docstring
            logger.exception(
                'EV-Versand an %s (%s) fehlgeschlagen.', person.name, kanal,
            )
            status = 'fehlgeschlagen'
            fehlertext = str(fehler)

        protokoll = EVVersandprotokoll.objects.create(
            ev=ev, person=person, kanal=kanal, status=status,
            empfaenger=empfaenger[:255], epost_pfad=epost_pfad[:500],
            fehlertext=fehlertext, versendet_von=versendet_von,
            dokument=dokument,
        )

        if zustellung is not None and status == 'erfolgreich':
            epost_ordner = _schliesse_portal_zustellung_ab(
                ev, teilnehmer, zusteller, zustellung, protokoll, persoenlich,
                epost_ordner, epost_zeilen, ergebnis, versendet_von,
            )

        if status == 'erfolgreich':
            ergebnis['erfolgreich'] += 1
            ergebnis['kanaele'][kanal] += 1
        else:
            ergebnis[status] += 1
            ergebnis['fehler'].append({
                'name': person.name, 'kanal': kanal,
                'status': status, 'text': fehlertext,
            })

    if epost_ordner is not None:
        _schreibe_epost_csv(epost_ordner, epost_zeilen)
        ergebnis['epost_ordner'] = str(epost_ordner)

    kanaltext = f'E-Mail {ergebnis["kanaele"]["email"]}, EPost {ergebnis["kanaele"]["epost"]}'
    if mit_portal:
        kanaltext = (
            f'Portal {ergebnis["kanaele"]["portal"]}, {kanaltext}, '
            f'Postkopien {ergebnis["postkopien"]}'
        )
    ev_service.vermerke_ereignis(
        ev, 'einladung_versendet', versendet_von,
        text=(
            f'Versand abgeschlossen: {ergebnis["erfolgreich"]} von '
            f'{ergebnis["gesamt"]} erfolgreich '
            f'({kanaltext}), '
            f'{ergebnis["fehlgeschlagen"]} fehlgeschlagen, '
            f'{ergebnis["uebersprungen"]} übersprungen.'
        ),
    )
    if ergebnis['fehlgeschlagen'] or ergebnis['uebersprungen']:
        ev_service.vermerke_ereignis(
            ev, 'versand_fehler', versendet_von,
            text='; '.join(
                f'{f["name"]} ({f["kanal"]}): {f["text"]}'
                for f in ergebnis['fehler']
            )[:4000],
        )

    # Status nur weiterschalten, wenn wenigstens eine Einladung heraus ist.
    if ergebnis['erfolgreich'] and ev.status in ('entwurf', 'in_bearbeitung'):
        if ev.status == 'entwurf':
            ev_service.wechsle_status(ev, 'in_bearbeitung', versendet_von)
        ev_service.wechsle_status(
            ev, 'einladungen_versendet', versendet_von,
            text='Einladungen versendet.',
        )

    # Ging mindestens eine (Nachtrags-)Einladung heraus, ist eine zuvor per
    # Override nach Versand geänderte Tagesordnung wieder "gedeckt" — der
    # Nachtrags-Hinweis im Frontend verschwindet.
    if ergebnis['erfolgreich'] and ev.tagesordnung_nach_versand_geaendert:
        ev.tagesordnung_nach_versand_geaendert = False
        ev.save(update_fields=['tagesordnung_nach_versand_geaendert'])

    return ergebnis
