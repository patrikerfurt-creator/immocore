"""
Riegel rund um das Kautionskonto 1650 (Stufe 4f-8a) — gilt IMMER, auch bei ausgeschaltetem Schalter ``MIET_KAUTION_AKTIV``.

Bewusst ohne schwere Imports (``Buchung.save`` ruft diesen Service bei jeder Neuanlage). Aufgaben:

* ``pruefe_kautionskonto_neuanlage``         zentrales Netz in ``Buchung.save``/``bulk_create``: eine NEUE Buchung mit dem
                                             Sachkonto 1650 in einem ZH/SEV-Objekt braucht IMMER ``miet_kaution_bewegung`` (auch die
                                             Storno-Gegenbuchungen tragen den FK), sonst ``KautionskontoGesperrt`` (400). Mit FK:
                                             kein Steuerschluessel und kein Personenkonto (einzige enge Ausnahme: Kopfbuchung/Storno einer
                                             Verrechnung, Soll 1650 / Haben Mieterkonto). WEG-Objekte: nie gesperrt (Spec F8).
* ``pruefe_kautionskonto_aenderung``         Netz in ``Buchung.save`` fuer bestehende Buchungen: Konto-Bein NEU auf 1650 gesetzt.
* ``ist_kautionskonto_gesperrt``             Konto 1650 in ZH/SEV (fuer E-Banking-Sachkontoweg, Regel-Lernen, KI-Vorschlaege).
* ``pruefe_nicht_auf_kautionskonto``         lesbare 400 fuer die manuellen/freien Pfade (E-Banking, Journal, Kreditor-Ausbuchung,
                                             Bankabgang, Mietzahlung/Ruecklastschrift ohne quelle='kaution').
* ``pruefe_buchung_nicht_miet_kaution``      Guard gegen generischen Storno/neu_buchen/PUT/PATCH/DELETE auf Kautionsbuchungen.

Die Pruefung ist ein expliziter Aufruf (kein Django-Signal). 1650 wird in ZH/SEV ausschliesslich ueber
``miet_kaution_service`` bebucht (Eingang, Eroeffnung, Zins, Rueckzahlung, Verrechnung, Split, Storno).
"""
from __future__ import annotations

from django.core.exceptions import ValidationError

KONTO_KAUTION = '1650'
MIETOBJEKT_TYPEN = ('ZH', 'SEV')       # Gegenstueck zu miet_sollstellung_service.MIETOBJEKT_TYPEN (kein schwerer Import)

MSG_KAUTION_NUR_SERVICE = (
    'Das Konto 1650 (Erhaltene Mietkautionen) wird nur über die Mietkaution (Eingang, Eröffnungsbestand, Storno) '
    'bebucht — nicht über Bankumsätze, Journal- oder Dialogbuchungen, Kreditor-Ausbuchung oder Bankabgang.'
)
MSG_KAUTION_BUCHUNG_FORMAL = (
    'Eine Buchung der Mietkaution darf kein Personenkonto und keinen Steuerschlüssel tragen (die Kaution ist nicht steuerbar); '
    'einzige Ausnahme ist die Kopfbuchung einer Verrechnung gegen Mieten (Haben Mieterkonto).'
)
MSG_BUCHUNG_MIET_KAUTION = (
    'Buchung gehört zu einer Mietkaution; nur über die Mietkaution (Bewegung stornieren) bearbeiten oder stornieren.'
)


class KautionskontoGesperrt(ValidationError):
    """Das Kautionskonto 1650 darf so nicht bebucht werden; die REST-Schicht meldet es als 400 (siehe config.exception_handler)."""


def _ist_mietobjekt_typ(objekt_typ) -> bool:
    return objekt_typ in MIETOBJEKT_TYPEN


def _objekt_typ(objekt_id):
    from apps.objekte.models import Objekt

    if objekt_id is None:
        return None
    return Objekt.objects.filter(pk=objekt_id).values_list('objekt_typ', flat=True).first()


def _objekt_typ_des_kontos(konto, objekt_id=None):
    """Objekttyp des Objekts, zu dem das Konto gehoert (ueber das Wirtschaftsjahr); sonst ueber ``objekt_id``; None wenn unbekannt."""
    if konto.wirtschaftsjahr_id is not None:
        objekt_id = konto.wirtschaftsjahr.objekt_id
    return _objekt_typ(objekt_id)


def ist_kautionskonto_gesperrt(konto, objekt_id=None) -> bool:
    """True, wenn ``konto`` das Konto 1650 in einem Mietobjekt (ZH/SEV) ist; ist der Objekttyp nicht ermittelbar, gilt die Sperre
    vorsichtshalber (wie bei den USt-Verrechnungskonten). WEG-Objekte bleiben unberuehrt (Spec F8)."""
    if konto is None or konto.kontonummer != KONTO_KAUTION:
        return False
    objekt_typ = _objekt_typ_des_kontos(konto, objekt_id)
    return objekt_typ is None or _ist_mietobjekt_typ(objekt_typ)


def pruefe_nicht_auf_kautionskonto(gegenkonto, objekt_id=None) -> None:
    """``ValidationError`` (REST 400) mit lesbarem Text, wenn ``gegenkonto`` das Kautionskonto 1650 in ZH/SEV ist."""
    if ist_kautionskonto_gesperrt(gegenkonto, objekt_id):
        raise ValidationError(MSG_KAUTION_NUR_SERVICE)


def pruefe_manuelle_buchung_nicht_auf_kautionskonto(objekt, soll_konto, haben_konto) -> None:
    """Manuelle Journal-/Dialogbuchung (und jeder Pfad mit frei waehlbarem Konto): 1650 in ZH/SEV weder im Soll noch im Haben.

    Spiegel von ``pruefe_manuelle_buchung_nicht_auf_ust_verrechnungskonten``; ``objekt`` None -> keine Pruefung moeglich.
    """
    if objekt is None:
        return
    if not any(k is not None and k.kontonummer == KONTO_KAUTION for k in (soll_konto, haben_konto)):
        return
    if _ist_mietobjekt_typ(objekt.objekt_typ):
        raise ValidationError(MSG_KAUTION_NUR_SERVICE)


def _hat_kautionskonto(buchung) -> bool:
    """True, wenn eines der Sachkonto-Beine das Konto 1650 ist (zuerst der Relations-Cache, sonst eine Abfrage)."""
    from apps.konten.models import Konto

    for feld in ('soll_konto', 'haben_konto'):
        konto_id = getattr(buchung, f'{feld}_id')
        if konto_id is None:
            continue
        konto = buchung._state.fields_cache.get(feld)
        if konto is not None:
            if konto.kontonummer == KONTO_KAUTION:
                return True
        elif Konto.objects.filter(pk=konto_id, kontonummer=KONTO_KAUTION).exists():
            return True
    return False


def _ist_mietobjekt_buchung(buchung) -> bool:
    objekt = buchung._state.fields_cache.get('objekt')
    objekt_typ = objekt.objekt_typ if objekt is not None else _objekt_typ(buchung.objekt_id)
    return _ist_mietobjekt_typ(objekt_typ)


def _ist_verrechnungs_kopf(buchung) -> bool:
    """ENGE Ausnahme (Stufe 4f-8b): nur die Kopfbuchung einer Kautions-Verrechnung (und deren Storno-Gegenbuchung) darf an 1650 ein
    Personenkonto tragen (Soll 1650 / Haben Mieterkonto, wie jede Zahlungs-Kopfbuchung mit Bank -> 1650).

    Bedingungen (alle): 1650 ist das EINZIGE Sachkonto-Bein (das andere Bein ist das Personenkonto, ``konto`` None); Bewegung vom Typ
    'verrechnung' (Kopf: Soll 1650, die Bewegung hat noch keine ``miet_zahlung`` — die Zahlung entsteht erst nach der Kopfbuchung) bzw.
    Typ 'storno' einer Verrechnung (Gegenbuchung: Haben 1650, ``miet_zahlung`` gesetzt); jede gesetzte Zahlung hat ``quelle='kaution'``.
    """
    from apps.buchhaltung.models import MietKautionBewegung, MietZahlung

    b = MietKautionBewegung.objects.filter(pk=buchung.miet_kaution_bewegung_id).values('typ', 'miet_zahlung_id', 'storno_von__typ').first()
    if b is None or not _hat_kautionskonto(buchung):
        return False
    soll_1650 = buchung.soll_konto_id is not None and buchung.haben_konto_id is None
    haben_1650 = buchung.haben_konto_id is not None and buchung.soll_konto_id is None
    if b['typ'] == 'verrechnung':
        return soll_1650 and buchung.miet_zahlung_id is None and b['miet_zahlung_id'] is None
    if b['typ'] == 'storno' and b['storno_von__typ'] == 'verrechnung':
        return haben_1650 and buchung.miet_zahlung_id is not None and MietZahlung.objects.filter(
            pk=buchung.miet_zahlung_id, quelle='kaution',
        ).exists()
    return False


def _pruefe_kautionsbuchung_formal(buchung) -> None:
    """Eine Buchung mit ``miet_kaution_bewegung`` hat nie einen Steuerschluessel (Kaution ist nicht steuerbar) und kein Personenkonto-Bein
    — AUSSER der Kopfbuchung/Storno-Gegenbuchung einer Verrechnung (``_ist_verrechnungs_kopf``)."""
    if buchung.steuer_kz or '':
        raise KautionskontoGesperrt(MSG_KAUTION_BUCHUNG_FORMAL)
    if buchung.personenkonto_id is not None and not _ist_verrechnungs_kopf(buchung):
        raise KautionskontoGesperrt(MSG_KAUTION_BUCHUNG_FORMAL)


def pruefe_kautionskonto_neuanlage(buchung) -> None:
    """Netz in ``Buchung.save`` (Neuanlage) und ``BuchungQuerySet.bulk_create``.

    Eine Buchung mit Sachkonto 1650 in einem ZH/SEV-Objekt ist nur zulaessig mit gesetztem ``miet_kaution_bewegung`` — auch die
    BA-098-Gegenbuchungen tragen den FK (der Service setzt ihn auf die Storno-Bewegung); es gibt keine Ausnahme ueber ``storno_von``.
    Eine Buchung MIT ``miet_kaution_bewegung`` darf keinen Steuerschluessel und (ausser Verrechnungs-Kopf) kein Personenkonto tragen.
    Ohne 1650-Bein (Normalfall) keine zusaetzliche Abfrage; WEG-Objekte: nie gesperrt.
    """
    if buchung.miet_kaution_bewegung_id is not None:
        _pruefe_kautionsbuchung_formal(buchung)
        return
    if not _hat_kautionskonto(buchung):
        return
    if _ist_mietobjekt_buchung(buchung):
        raise KautionskontoGesperrt(MSG_KAUTION_NUR_SERVICE)


def pruefe_kautionskonto_aenderung(buchung, update_fields=None) -> None:
    """Netz in ``Buchung.save`` fuer BESTEHENDE Buchungen: ein Speichern, das ein Sachkonto-Bein NEU auf 1650 setzt (Konto gegenueber dem
    gespeicherten Stand geaendert), ist in ZH/SEV ohne ``miet_kaution_bewegung`` gesperrt. Unveraenderte Konten (auch Altbestand auf
    1650) und Speichern ohne Kontoaenderung bleiben unberuehrt; ``save(update_fields=...)`` ohne Konto-Felder macht keine Abfrage.
    Bekannte Luecke: ``QuerySet.update``/``bulk_update`` umgehen ``save`` (nicht abgefangen, im Test festgehalten).
    """
    from apps.buchhaltung.models import Buchung
    from apps.konten.models import Konto

    if buchung.miet_kaution_bewegung_id is not None:
        return
    felder = [
        f for f in ('soll_konto', 'haben_konto')
        if update_fields is None or f in update_fields or f'{f}_id' in update_fields
    ]
    if not felder:
        return
    alt = Buchung.objects.filter(pk=buchung.pk).values('soll_konto_id', 'haben_konto_id').first()
    if alt is None:
        return
    for feld in felder:
        konto_id = getattr(buchung, f'{feld}_id')
        if konto_id is None or konto_id == alt[f'{feld}_id']:
            continue
        konto = buchung._state.fields_cache.get(feld)
        if konto is None or konto.pk != konto_id:
            konto = Konto.objects.filter(pk=konto_id).first()
        if konto is not None and konto.kontonummer == KONTO_KAUTION and _ist_mietobjekt_buchung(buchung):
            raise KautionskontoGesperrt(MSG_KAUTION_NUR_SERVICE)


def pruefe_buchung_nicht_miet_kaution(buchung) -> None:
    """Lehnt Buchungen einer Mietkaution und deren Storno-Gegenbuchungen ab (generischer Storno, neu_buchen, PUT/PATCH/DELETE).

    Auch die Gegenbuchungen tragen ``miet_kaution_bewegung`` (die Storno-Bewegung); die Storno-Services buchen ueber
    ``Buchung.objects.create`` und rufen diesen Guard nicht auf.
    """
    if getattr(buchung, 'miet_kaution_bewegung_id', None):
        raise ValidationError(MSG_BUCHUNG_MIET_KAUTION)
