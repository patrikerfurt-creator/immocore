"""
USt-Voranmeldung ZH/SEV (Stufe 5a-2a) — VERBUCHEN, Storno und Berichtigung. FINANZWIRKSAM.

Die Auswertung (``ust_voranmeldung_service.werte_aus``) bleibt rein lesend; dieses Modul buchen die Verrechnung der
Umsatzsteuer eines Objekts fuer einen Monat oder ein Quartal. Es laeuft NUR auf ausdrueckliche Nutzeraktion (kein
Celery, kein Task) und nur fuer ZH/SEV-Objekte mit ``umsatzsteuer_pflichtig`` (WEG wird nie beruehrt, Spec F8).

Aufbau (eine Funktion = eine Aufgabe):

* ``vorschau``                      Auswertung + Verrechnungsbetraege + ``vorschau_hash`` + Hindernisse (schreibt nichts).
* ``verbuche_voranmeldung``         bucht die Verrechnung (atomar) und legt die ``UStVoranmeldung`` an.
* ``storniere_voranmeldung``        Gegenbuchungen zum ORIGINAL-Datum, Zeitraum wieder offen.
* ``berichtige_voranmeldung``       Storno + Neuverbuchung in EINER Transaktion (``berichtigung=True``).
* ``offener_betrag``                Zahllast minus aktive Finanzamt-Zahlungen (Zahlungslogik: Stufe 5a-2b).

Buchungssaetze (Buchungsdatum = ``zeitraum_bis``, festgeschrieben, ``steuer_kz=''``, ``ust_voranmeldung`` gesetzt,
Buchungsart 045 UST-VA):

1. Soll 1776 / Haben 1780 in Hoehe U_P = gesamte Bewegung auf 1776 im Zeitraum (ohne Verrechnungsbuchungen). Ist sie
   negativ (Erstattung), tauschen die Beine; 0 -> keine Buchung (die Voranmeldung wird trotzdem angelegt: Nullmeldung,
   sie schliesst den Zeitraum).
2. Soll 1780 / Haben 1576 in Hoehe VSt_P (Kz 66, Vorsteuer aus Eingangsrechnungen, Stufe 5b). Ist sie negativ (Gutschriften
   ueberwiegen), tauschen die Beine; 0 -> keine Buchung. Die Verrechnungsbuchungen tragen steuer_kz='' und ``ust_voranmeldung``
   und zaehlen daher nie in die Auswertung. Zahllast = U_P - VSt_P (negativ = Erstattung).

Keine Auto-Rundungsbuchung (E6): verrechnet wird nach den GEBUCHTEN Werten (Cent), nicht nach dem Formular (volle Euro).

Voraussetzungen (jede Verletzung: ``ValidationError`` -> 400; ``UStVoranmeldungKonflikt`` -> 409):
ZH/SEV-Objekt mit umsatzsteuer_pflichtig; Monat/Quartal; ``bis`` < heute; keine Abstimmungsfehler 2 (1776 ohne
Schluessel), 5 (Entwurf auf 1776/1576) und 7a (1576-Buchung ohne Schluessel) — andere Abstimmungen/Warnungen sperren NICHT; keine ueberschneidende aktive
Voranmeldung (Sperre der Objektzeile); ``vorschau_hash`` passt zur frischen Neuberechnung; Wirtschaftsjahr des
Buchungsdatums offen und die Konten strikt in diesem Wirtschaftsjahr vorhanden (1776 und 1780; 1576 nur, wenn
Vorsteuer verrechnet wird).

Sperre des Zeitraums (E5): siehe ``ust_voranmeldung_sperre_service`` (Aufruf aus ``Buchung.save``). Der Ablauf einer
Berichtigung ist deshalb: Voranmeldung stornieren -> nachbuchen -> neu verbuchen (``berichtigung=True``) — oder, wenn
nichts nachzubuchen ist, ``berichtige_voranmeldung`` (Storno + Neuverbuchung atomar).

Bekannte Grenze: die Sperre der Objektzeile (FOR NO KEY UPDATE) serialisiert Verbuchen/Storno untereinander, nicht
gegen gleichzeitige Buchungen anderer Nutzer; eine im selben Augenblick committete steuerrelevante Buchung faellt
ueber die Nachmeldungs-Abstimmung (6) auf.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.buchhaltung.services import miet_sollstellung_service as ss_service
from apps.buchhaltung.services import ust_voranmeldung_service as auswertung_service

D = Decimal
_NULL = D('0.00')

BA_VERRECHNUNG = '045'          # UST-VA
BA_STORNO = '098'               # STO
KONTO_UST = auswertung_service.KONTO_UST            # 1776
KONTO_VORSTEUER = auswertung_service.KONTO_VORSTEUER  # 1576
KONTO_FINANZAMT = '1780'
SPERRENDE_ABSTIMMUNGEN = (2, 5, 7)     # 7 = Vorsteuer: nur 7a kann FEHLER sein (7b/7c/7e/7g Warnung, 7d/7f Hinweis)


class UStVoranmeldungKonflikt(ValidationError):
    """Zustandskonflikt (bereits verbucht/ueberschneidend, veralteter Hash, schon storniert): REST 409."""


# ---------------------------------------------------------------------------
# Ergebnis der Vorschau
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class UStVorschau:
    """Vorschau einer Verbuchung: Auswertung, Verrechnungsbetraege, Hash, Hindernisse (schreibt nichts)."""
    auswertung: auswertung_service.UStAuswertung
    vorschau_hash: str
    ust_betrag: Decimal
    vorsteuer_betrag: Decimal
    zahllast: Decimal
    hindernisse: tuple          # Texte; leer = verbuchbar
    hinweise: tuple

    @property
    def verbuchbar(self) -> bool:
        return not self.hindernisse

    def als_dict(self) -> dict:
        return {
            'auswertung': self.auswertung.als_dict(), 'vorschau_hash': self.vorschau_hash,
            'ust_betrag': self.ust_betrag, 'vorsteuer_betrag': self.vorsteuer_betrag, 'zahllast': self.zahllast,
            'verbuchbar': self.verbuchbar, 'hindernisse': list(self.hindernisse), 'hinweise': list(self.hinweise),
        }


@dataclass(frozen=True)
class _Rechnung:
    """Frische Berechnung eines Zeitraums (intern)."""
    auswertung: auswertung_service.UStAuswertung
    ust_betrag: Decimal
    vorsteuer_betrag: Decimal
    vorschau_hash: str

    @property
    def zahllast(self) -> Decimal:
        return self.ust_betrag - self.vorsteuer_betrag


# ---------------------------------------------------------------------------
# Berechnung und Hash
# ---------------------------------------------------------------------------

def _vorsteuer_betrag(auswertung) -> Decimal:
    """Verrechenbare Vorsteuer = Kz 66 der Auswertung (Stufe 5b-2: Vorsteuer aus Eingangsrechnungen)."""
    zeilen = [z for z in auswertung.zeilen if z.kz == auswertung_service.KZ_VORSTEUER and z.art == 'kennzahl']
    return sum((z.steuer or _NULL for z in zeilen), _NULL)


def _berechne_hash(objekt, von: date, bis: date, auswertung, ust_betrag: Decimal, vorsteuer_betrag: Decimal) -> str:
    """Stabiler Hash ueber alle Buchungen des Zeitraums (ohne Verrechnungsbuchungen), die Verrechnungsbetraege,
    die Kennzahlzeilen und die Abstimmungen 1-5. Jede Aenderung einer relevanten Buchung aendert den Hash."""
    from apps.buchhaltung.models import Buchung

    buchungen = list(
        Buchung.objects.filter(
            objekt=objekt, buchungsdatum__gte=von, buchungsdatum__lte=bis, ust_voranmeldung__isnull=True,
        ).order_by('id').values_list(
            'id', 'status', 'betrag', 'soll_konto_id', 'haben_konto_id', 'steuer_kz', 'ust_satz',
            'buchungsdatum', 'storno_von_id', 'personenkonto_id',
        )
    )
    payload = {
        'objekt': objekt.pk, 'von': von, 'bis': bis, 'ust': ust_betrag, 'vst': vorsteuer_betrag,
        'buchungen': buchungen,
        'zeilen': [
            (z.kz, z.art, z.ust_satz, z.bemessungsgrundlage_exakt, z.steuer)
            for z in auswertung.zeilen if z.art in ('kennzahl', 'beitrag', 'davon')
        ],
        'abstimmungen': [(a.nummer, a.kennung, a.status, a.betrag) for a in auswertung.abstimmungen if a.nummer <= 5],
    }
    text = json.dumps(payload, cls=DjangoJSONEncoder, sort_keys=True)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _rechne(objekt, von: date, bis: date) -> _Rechnung:
    """Auswertung des Zeitraums (WEG/ungueltiger Zeitraum: ``ValidationError``) plus Verrechnungsbetraege und Hash."""
    auswertung, summen = auswertung_service.werte_aus_mit_summen([objekt], von, bis)
    ust = summen.ust_gesamt                       # gesamte Bewegung auf 1776 (Haben +), ohne Verrechnungsbuchungen
    vst = _vorsteuer_betrag(auswertung)
    return _Rechnung(auswertung, ust, vst, _berechne_hash(objekt, von, bis, auswertung, ust, vst))


# ---------------------------------------------------------------------------
# Pruefungen (liefern Fehlerobjekte, werfen nicht: die Vorschau sammelt sie, das Verbuchen wirft das erste)
# ---------------------------------------------------------------------------

def _heute() -> date:
    return ss_service._heute()


def _ueberschneidende_voranmeldung(objekt, von: date, bis: date):
    from apps.buchhaltung.models import UStVoranmeldung

    return (
        UStVoranmeldung.objects.filter(objekt=objekt, status='verbucht', zeitraum_von__lte=bis, zeitraum_bis__gte=von)
        .order_by('zeitraum_von').first()
    )


def _fehler_objekt(objekt) -> Optional[ValidationError]:
    if not objekt.umsatzsteuer_pflichtig:
        return ValidationError(
            f'„{objekt.bezeichnung}“ ist nicht umsatzsteuerpflichtig ("ohne Steuer") — es wird keine Voranmeldung verbucht.'
        )
    return None


def _fehler_zeitraum_abgelaufen(bis: date) -> Optional[ValidationError]:
    if bis >= _heute():
        return ValidationError(
            f'Der Zeitraum endet am {bis:%d.%m.%Y} und ist noch nicht abgelaufen — verbuchen erst nach Zeitraumende.'
        )
    return None


def _fehler_ueberschneidung(objekt, von: date, bis: date) -> Optional[ValidationError]:
    va = _ueberschneidende_voranmeldung(objekt, von, bis)
    if va is None:
        return None
    gleich = (va.zeitraum_von, va.zeitraum_bis) == (von, bis)
    return UStVoranmeldungKonflikt(
        ('Für diesen Zeitraum ist bereits eine Voranmeldung verbucht' if gleich
         else f'Der Zeitraum überschneidet die verbuchte Voranmeldung {va.zeitraum_von:%d.%m.%Y}–{va.zeitraum_bis:%d.%m.%Y}')
        + ' — zuerst diese Voranmeldung stornieren.'
    )


def _fehler_abstimmungen(auswertung) -> list:
    """Nur die Abstimmungen 2 (1776 ohne Schluessel), 5 (Entwurf auf 1776/1576) und 7a (1576 ohne Schluessel) sperren; 4a/4b u. a. nicht."""
    return [
        ValidationError(f'Abstimmung {a.kennung} fehlerhaft ({a.titel}): {a.text}')
        for a in auswertung.abstimmungen if a.status == auswertung_service.STATUS_FEHLER and a.nummer in SPERRENDE_ABSTIMMUNGEN
    ]


def _offenes_wirtschaftsjahr(objekt, datum: date):
    from apps.objekte.models import Wirtschaftsjahr

    wj = Wirtschaftsjahr.objects.filter(objekt=objekt, jahr=datum.year).first()
    if wj is None:
        raise ValidationError(f'Für das Objekt existiert kein Wirtschaftsjahr {datum.year} (Buchungsdatum {datum:%d.%m.%Y}).')
    if wj.status != 'offen':
        raise ValidationError(
            f'Das Wirtschaftsjahr {datum.year} ist abgeschlossen — in dieses Jahr kann nicht gebucht werden '
            f'(Buchungsdatum {datum:%d.%m.%Y}).'
        )
    return wj


def _konto(wj, kontonummer: str, bezeichnung: str):
    return ss_service._konto_im_wj(wj, kontonummer, bezeichnung)


def _verrechnungskonten(wj, vorsteuer: Decimal) -> dict:
    """1776 und 1780 strikt im Wirtschaftsjahr; 1576 nur, wenn Vorsteuer verrechnet wird."""
    konten = {
        KONTO_UST: _konto(wj, KONTO_UST, 'Umsatzsteuer (Verbindlichkeit)'),
        KONTO_FINANZAMT: _konto(wj, KONTO_FINANZAMT, 'Verrechnungskonto Finanzamt (USt)'),
    }
    if vorsteuer != 0:
        konten[KONTO_VORSTEUER] = _konto(wj, KONTO_VORSTEUER, 'Vorsteuer')
    return konten


def _fehler_wj_konten(objekt, bis: date, vorsteuer: Decimal) -> Optional[ValidationError]:
    try:
        _verrechnungskonten(_offenes_wirtschaftsjahr(objekt, bis), vorsteuer)
    except ValidationError as e:
        return e
    return None


def _buchungsart(nr: str):
    from apps.buchhaltung.models import Buchungsart

    ba = Buchungsart.objects.filter(nr=nr).first()
    if ba is None:
        raise ValidationError(f'Buchungsart {nr} fehlt (Datenmigration Stufe 5a-2 nicht gelaufen?).')
    return ba


def _hindernisse(objekt, von: date, bis: date, rechnung: _Rechnung) -> list:
    """Alle Gruende, die das Verbuchen verhindern (in Pruefreihenfolge), als ValidationError-Objekte."""
    fehler = [_fehler_objekt(objekt), _fehler_zeitraum_abgelaufen(bis), _fehler_ueberschneidung(objekt, von, bis)]
    fehler += _fehler_abstimmungen(rechnung.auswertung)
    fehler.append(_fehler_wj_konten(objekt, bis, rechnung.vorsteuer_betrag))
    return [f for f in fehler if f is not None]


def _text(fehler: ValidationError) -> str:
    return ' '.join(fehler.messages)


# ---------------------------------------------------------------------------
# Vorschau
# ---------------------------------------------------------------------------

def _hinweise_vorschau(objekt, von: date, bis: date) -> list:
    from apps.buchhaltung.models import UStVoranmeldung

    hinweise = []
    if UStVoranmeldung.objects.filter(objekt=objekt, zeitraum_von=von, zeitraum_bis=bis, status='storniert').exists():
        hinweise.append(
            'Zu diesem Zeitraum gibt es eine stornierte Voranmeldung. Wurde sie bereits abgegeben, ist die neue '
            'Verbuchung als Berichtigung (Kz 10) zu kennzeichnen.'
        )
    return hinweise


def vorschau(objekt, von: date, bis: date) -> UStVorschau:
    """Vorschau der Verbuchung (schreibt nichts): Auswertung, Betraege, ``vorschau_hash`` und Hindernisse.

    WEG-Objekte und ungueltige Zeitraeume: ``ValidationError``. Alle fachlichen Hindernisse (nicht steuerpflichtig,
    Zeitraum nicht abgelaufen, schon verbucht/ueberschneidend, Abstimmungsfehler 2/5, Wirtschaftsjahr/Konten) stehen
    in ``hindernisse``.
    """
    rechnung = _rechne(objekt, von, bis)
    return UStVorschau(
        auswertung=rechnung.auswertung, vorschau_hash=rechnung.vorschau_hash, ust_betrag=rechnung.ust_betrag,
        vorsteuer_betrag=rechnung.vorsteuer_betrag, zahllast=rechnung.zahllast,
        hindernisse=tuple(_text(f) for f in _hindernisse(objekt, von, bis, rechnung)),
        hinweise=tuple(_hinweise_vorschau(objekt, von, bis)),
    )


# ---------------------------------------------------------------------------
# Buchen
# ---------------------------------------------------------------------------

def _sperre_objekt(objekt_id):
    """Sperrt die Objektzeile (FOR NO KEY UPDATE: kollidiert nicht mit den FK-Pruefungen paralleler Buchungen)."""
    from apps.objekte.models import Objekt

    return Objekt.objects.select_for_update(no_key=True).get(pk=objekt_id)


def _zeitraum_text(va) -> str:
    if va.zeitraum_art == 'quartal':
        return f'Q{(va.zeitraum_von.month - 1) // 3 + 1}/{va.zeitraum_von.year}'
    return f'{va.zeitraum_von:%m/%Y}'


def _legt_buchung_an(va, wj, user, betrag: Decimal, soll_konto, haben_konto, text: str, ba, storno_von=None):
    from apps.buchhaltung.models import Buchung

    datum = va.zeitraum_bis if storno_von is None else storno_von.buchungsdatum
    return Buchung.objects.create(
        objekt=va.objekt, buchungsart=ba, betrag=betrag, soll_konto=soll_konto, haben_konto=haben_konto,
        belegnr=f'UVA-{va.zeitraum_bis:%Y%m}-{va.objekt.objektnummer}'[:50],
        buchungsdatum=datum, belegdatum=datum, buchungstext=text, wirtschaftsjahr=wj,
        status='festgeschrieben', erstellt_von=user, storno_von=storno_von,
        ust_voranmeldung=va, steuer_kz='', ust_satz=None,
    )


def _bein_paar(betrag: Decimal, konto_soll, konto_haben):
    """Betrag mit Vorzeichen -> (Betrag > 0, Sollkonto, Habenkonto); negativ tauscht die Beine."""
    if betrag > 0:
        return betrag, konto_soll, konto_haben
    return -betrag, konto_haben, konto_soll


def _buche_verrechnung(va, wj, user) -> list:
    """Die Verrechnungsbuchungen: 1776/1780 in Hoehe U_P und 1780/1576 in Hoehe VSt_P (je nur wenn <> 0)."""
    konten = _verrechnungskonten(wj, va.vorsteuer_betrag)
    ba = _buchungsart(BA_VERRECHNUNG)
    zeitraum = _zeitraum_text(va)
    buchungen = []
    if va.ust_betrag != 0:
        betrag, soll, haben = _bein_paar(va.ust_betrag, konten[KONTO_UST], konten[KONTO_FINANZAMT])
        buchungen.append(_legt_buchung_an(
            va, wj, user, betrag, soll, haben,
            f'USt-Voranmeldung {zeitraum}: Verrechnung Umsatzsteuer {"an" if va.ust_betrag > 0 else "von"} Finanzamt', ba,
        ))
    if va.vorsteuer_betrag != 0:
        betrag, soll, haben = _bein_paar(va.vorsteuer_betrag, konten[KONTO_FINANZAMT], konten[KONTO_VORSTEUER])
        buchungen.append(_legt_buchung_an(
            va, wj, user, betrag, soll, haben, f'USt-Voranmeldung {zeitraum}: Verrechnung Vorsteuer', ba,
        ))
    return buchungen


def _json_sicher(wert):
    """Auswertung als JSON-faehiges Dict (Decimal/date/UUID als Text), so wie es die Datenbank haelt."""
    return json.loads(json.dumps(wert, cls=DjangoJSONEncoder))


def _ersetzte_voranmeldung(objekt, von: date, bis: date, berichtigung: bool, ersetzt):
    """Die durch eine Berichtigung ersetzte (stornierte) Voranmeldung; ohne Berichtigung None."""
    from apps.buchhaltung.models import UStVoranmeldung

    if not berichtigung:
        if ersetzt is not None:
            raise ValidationError('Eine ersetzte Voranmeldung ist nur bei einer Berichtigung (berichtigung=True) zulässig.')
        return None
    kandidaten = UStVoranmeldung.objects.filter(
        objekt=objekt, zeitraum_von=von, zeitraum_bis=bis, status='storniert', berichtigt_durch__isnull=True,
    )
    if ersetzt is None:
        ersetzt = kandidaten.order_by('-storniert_am', '-erstellt_am').first()
        if ersetzt is None:
            raise ValidationError(
                'Berichtigung nicht möglich: zu diesem Zeitraum gibt es keine stornierte Voranmeldung, die ersetzt werden könnte.'
            )
        return ersetzt
    if not kandidaten.filter(pk=ersetzt.pk).exists():
        raise ValidationError(
            'Die zu ersetzende Voranmeldung muss storniert sein, denselben Objekt-Zeitraum haben und noch nicht ersetzt sein.'
        )
    return UStVoranmeldung.objects.get(pk=ersetzt.pk)


def _verbuche_gesperrt(objekt, von: date, bis: date, vorschau_hash: str, user, berichtigung: bool, ersetzt):
    """Verbuchen bei bereits gesperrter Objektzeile (innerhalb einer Transaktion)."""
    from apps.buchhaltung.models import UStVoranmeldung

    rechnung = _rechne(objekt, von, bis)         # prueft WEG und Zeitraum (ValidationError)
    for fehler in (
        _fehler_objekt(objekt), _fehler_zeitraum_abgelaufen(bis), _fehler_ueberschneidung(objekt, von, bis),
    ):
        if fehler is not None:
            raise fehler
    abstimmungsfehler = _fehler_abstimmungen(rechnung.auswertung)
    if abstimmungsfehler:
        raise ValidationError([m for f in abstimmungsfehler for m in f.messages])
    if not vorschau_hash or vorschau_hash != rechnung.vorschau_hash:
        raise UStVoranmeldungKonflikt(
            'Die Vorschau ist veraltet: die Buchungen des Zeitraums haben sich geändert. Bitte die Vorschau neu laden '
            'und prüfen.'
        )
    ersetzte = _ersetzte_voranmeldung(objekt, von, bis, berichtigung, ersetzt)
    wj = _offenes_wirtschaftsjahr(objekt, bis)
    _verrechnungskonten(wj, rechnung.vorsteuer_betrag)          # fehlendes Konto: harter Fehler VOR jeder Anlage

    va = UStVoranmeldung.objects.create(
        objekt=objekt, zeitraum_von=von, zeitraum_bis=bis, zeitraum_art=rechnung.auswertung.zeitraum_art,
        versteuerung=objekt.versteuerung, status='verbucht', berichtigung=berichtigung, ersetzt=ersetzte,
        kennzahlen=_json_sicher(rechnung.auswertung.als_dict()),
        ust_betrag=rechnung.ust_betrag, vorsteuer_betrag=rechnung.vorsteuer_betrag, zahllast=rechnung.zahllast,
        vorschau_hash=rechnung.vorschau_hash, erstellt_von=user,
    )
    _buche_verrechnung(va, wj, user)
    return va


@transaction.atomic
def verbuche_voranmeldung(objekt, von: date, bis: date, vorschau_hash: str, user, berichtigung: bool = False,
                          ersetzt=None):
    """Verbucht die Umsatzsteuer-Voranmeldung von ``objekt`` fuer ``von``..``bis`` (atomar, nur auf Nutzeraktion).

    ``vorschau_hash`` stammt aus ``vorschau``; weicht er von der frischen Neuberechnung ab, ``UStVoranmeldungKonflikt``
    (409). ``berichtigung=True`` ist nur zulaessig, wenn zu genau diesem Zeitraum eine stornierte, noch nicht ersetzte
    Voranmeldung existiert (``ersetzt`` = diese; ohne Angabe die zuletzt stornierte) — Weg: stornieren, nachbuchen,
    neu verbuchen. Alle Voraussetzungen siehe Modul-Docstring; jede Verletzung hinterlaesst nichts (kein Teilzustand).
    Rueckgabe: die ``UStVoranmeldung``.
    """
    objekt = _sperre_objekt(objekt.pk)
    return _verbuche_gesperrt(objekt, von, bis, vorschau_hash, user, berichtigung, ersetzt)


# ---------------------------------------------------------------------------
# Storno und Berichtigung
# ---------------------------------------------------------------------------

def _storniere_gesperrt(va, user, grund: str):
    """Storno bei gesperrter Objektzeile und gesperrter (frisch gelesener) Voranmeldung."""
    from apps.buchhaltung.models import Buchung

    if va.status != 'verbucht':
        raise UStVoranmeldungKonflikt('Die Voranmeldung ist bereits storniert.')
    originale = list(
        Buchung.objects.filter(ust_voranmeldung=va, storno_von__isnull=True)
        .select_related('soll_konto', 'haben_konto').order_by('erstellt_am', 'id')
    )
    ba_sto = _buchungsart(BA_STORNO)
    for orig in originale:
        wj = _offenes_wirtschaftsjahr(va.objekt, orig.buchungsdatum)

        def spiegel(konto, wj=wj):
            return None if konto is None else _konto(wj, konto.kontonummer, konto.kontoname)

        _legt_buchung_an(
            va, wj, user, orig.betrag, spiegel(orig.haben_konto), spiegel(orig.soll_konto),
            f'Storno: {orig.buchungstext}', ba_sto, storno_von=orig,
        )
    va.status = 'storniert'
    va.storniert_von = user
    va.storniert_am = timezone.now()
    va.storno_grund = grund
    va.save(update_fields=['status', 'storniert_von', 'storniert_am', 'storno_grund'])
    return va


def _pruefe_grund(grund) -> str:
    grund = grund.strip() if isinstance(grund, str) else ''
    if not grund:
        raise ValidationError('Für das Storno ist eine Begründung erforderlich.')
    return grund


def _frische_voranmeldung(va):
    """Sperrt die Objektzeile und liest die Voranmeldung unter Zeilensperre neu (Reihenfolge: Objekt, dann VA)."""
    from apps.buchhaltung.models import UStVoranmeldung

    _sperre_objekt(va.objekt_id)
    return UStVoranmeldung.objects.select_for_update(of=('self',)).select_related('objekt').get(pk=va.pk)


@transaction.atomic
def storniere_voranmeldung(va, user, grund: str):
    """Storniert eine verbuchte Voranmeldung: Gegenbuchungen zum ORIGINAL-Datum, Status 'storniert', Zeitraum wieder offen.

    ``grund`` ist Pflicht. Reine Umbuchung: das Wirtschaftsjahr des Originaldatums muss offen sein (sonst Fehler),
    die Konten werden strikt in diesem Wirtschaftsjahr aufgeloest. Bereits storniert: ``UStVoranmeldungKonflikt``.
    Zahlungen ans Finanzamt (5a-2b) haengen am Zeitraum und bleiben unberuehrt. Rueckgabe: die Voranmeldung.
    """
    grund = _pruefe_grund(grund)
    return _storniere_gesperrt(_frische_voranmeldung(va), user, grund)


@transaction.atomic
def berichtige_voranmeldung(va, user, grund: str, vorschau_hash: str):
    """Berichtigung = Storno + Neuverbuchung in EINER Transaktion (``berichtigung=True``, ``ersetzt`` = ``va``).

    Fuer den Fall, dass nichts nachzubuchen ist. ``vorschau_hash``: Vorschau des Zeitraums (sie bleibt vom Storno
    unberuehrt, da Verrechnungsbuchungen nie in die Auswertung zaehlen). Schlaegt die Neuverbuchung fehl, wird auch das
    Storno zurueckgerollt. Rueckgabe: die NEUE Voranmeldung.
    """
    grund = _pruefe_grund(grund)
    alt = _frische_voranmeldung(va)
    objekt = alt.objekt
    alt = _storniere_gesperrt(alt, user, grund)
    return _verbuche_gesperrt(
        objekt, alt.zeitraum_von, alt.zeitraum_bis, vorschau_hash, user, berichtigung=True, ersetzt=alt,
    )


# ---------------------------------------------------------------------------
# Offener Betrag
# ---------------------------------------------------------------------------

def offener_betrag(va) -> Decimal:
    """Offener Betrag der Voranmeldung = Zahllast minus Summe der aktiven Finanzamt-Zahlungen zum selben Zeitraum.

    Positiv: noch zu zahlen; negativ: Erstattung offen; storniert: 0,00. Die Zahlungen buchen
    ``ust_finanzamt_zahlung_service`` (Stufe 5a-2b).
    """
    from apps.buchhaltung.models import UStFinanzamtZahlung

    if va.status != 'verbucht':
        return _NULL
    gezahlt = UStFinanzamtZahlung.objects.filter(
        objekt_id=va.objekt_id, zeitraum_von=va.zeitraum_von, zeitraum_bis=va.zeitraum_bis, status='aktiv',
    ).aggregate(s=Sum('betrag'))['s'] or _NULL
    return va.zahllast - gezahlt
