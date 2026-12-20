"""
Mietkaution: Verrechnung/Einbehalt gegen offene Mieten (Stufe 4f-8b). FINANZWIRKSAM.

Die Kaution wird ausschliesslich gegen VORHANDENE offene Miet-Sollstellungen des Vertrags verrechnet (Miete, Nebenkosten-Vorauszahlung,
Saldovortrag, Mahngebuehr, Verzugszinsen, Ruecklastschriftgebuehr — alles, was die Tilgungs-Engine kennt) und nur in der Phase
'abrechnung'. Die Nachzahlung aus der BK-Abrechnung (typ 'bk_abrechnung', Stufe 6c) ist dabei ein normaler Zielposten der Tilgungs-Engine
(``TILGUNGSSTUFE_JE_TYP``); steuerpflichtige Nachzahlungen nur mit ``MIET_KAUTION_VERRECHNUNG_UST_AKTIV`` (409 sonst). Kein Einbehalt fuer Schaeden
(braucht eine manuelle Einzel-Sollstellung, noch nicht vorhanden).

Technik: die bestehende Zahlungs-/Tilgungs-Engine (``erfasse_miet_zahlung``) mit ``quelle='kaution'``:

* Kopfbuchung: Soll 1650 / Haben Mieterkonto (``personenkonto``, ``haben_konto`` None — Engine-Konvention wie bei Bank -> Mieterkonto), BA 058,
  ``miet_kaution_bewegung`` gesetzt, KEIN Steuerschluessel. Das Netz in ``Buchung.save`` laesst das Personenkonto an 1650 nur fuer genau
  diese Kopfbuchung und ihre Storno-Gegenbuchung zu. Je Beleg gilt Soll = Haben; der Saldo des Mieterkontos entwickelt sich wie bei einer
  Bankzahlung (Soll-Methode: Forderung sinkt um den Betrag; Ist-Methode: Kopf Haben PK, Teilbuchungen Soll PK / Haben Erloes, netto 0).
* Tilgung der Sollstellungen wie bei einer Zahlung (§ 367 BGB, aelteste zuerst, oder ausdrueckliche Auswahl). Ist-Methode: Teilbuchungen
  Erloes (netto) und USt; steuerfreie Vertraege tragen den Schluessel ``ust_frei_4_12``. Soll-Methode: nur Tilgung, keine weitere Hauptbuchung.
  Die Zeitraumsperre der USt-Voranmeldung (E5) greift ueber die Engine.
* Bewegung typ 'verrechnung' (negativ) mit ``miet_zahlung``. Weil die Kopfbuchung die Bewegung braucht (FK) und die Bewegung die Zahlung,
  wird die Bewegung zuerst ohne MietZahlung angelegt und im selben Vorgang nachgetragen (Constraint ``ck_kautbew_verrechnung_mz``).

Steuerpflichtige Vertraege (USt-Option am Vertrag oder an einer Zielposten): nur mit ``settings.MIET_KAUTION_VERRECHNUNG_UST_AKTIV``
(Standard AUS, wartet auf die Steuerberater-Antwort SB2), sonst ``MietKautionKonflikt`` (409) — auch in der Vorschau.

Nur gegen FAELLIGE Posten (``faellig_am <= Verrechnungsdatum``, konservativ; offene Entscheidung RA2/RA3): nicht faellige Posten werden bei
der Standardauswahl uebergangen, eine ausdrueckliche Auswahl mit nicht faelligem Posten wird abgelehnt.
Betrag <= Bestand und <= offene Summe der gewaehlten Posten; Hash und Pflichtbestaetigung. Storno: ``miet_kaution_service.storniere_bewegung``
(atomar ueber ``storniere_miet_zahlung``). Sperrreihenfolge: Objekt -> MietKaution -> Personenkonto -> Sollstellungen.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction

from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services.miet_zahlung_service import BA_KAUTION_VERRECHNUNG as BA_VERRECHNUNG   # 058 KAUT-VERR (Kopfbuchung)

D = Decimal
_NULL = D('0.00')
MSG_VERRECHNUNG_UST = (
    'Die Verrechnung der Kaution gegen Mieten eines umsatzsteuerpflichtigen Vertrags (Umsatzsteuer-Option) ist noch nicht freigegeben: '
    'Steuerberater-Abstimmung (SB2) ausstehend (Schalter MIET_KAUTION_VERRECHNUNG_UST_AKTIV ist ausgeschaltet).'
)
BESTAETIGUNG_VERRECHNUNG = (
    'Ich bestätige: Die Kaution wird mit den angezeigten offenen Forderungen des Mieters verrechnet (Aufrechnung im Rahmen der '
    'Abrechnung nach Vertragsende); der Betrag mindert den Kautionsbestand und tilgt die Forderungen.'
)


def verrechnung_ust_aktiv() -> bool:
    """True, wenn die Verrechnung gegen steuerpflichtige Vertraege erlaubt ist (``settings.MIET_KAUTION_VERRECHNUNG_UST_AKTIV``, Standard False)."""
    return bool(getattr(settings, 'MIET_KAUTION_VERRECHNUNG_UST_AKTIV', False))


def _ist_steuerpflichtig(vertrag, sollstellungen) -> bool:
    """Steuerpflichtig: USt-Option am Vertrag oder an einer der Zielposten bzw. ein USt-Anteil in einer Zielposten."""
    return bool(vertrag.umsatzsteuer_option) or any(ss.umsatzsteuer_option or ss.summe_ust > 0 for ss in sollstellungen)


@dataclass
class _VerrechnungPlan:
    kaution: object
    betrag: Decimal
    datum: date
    wj: object
    kautionskonto: object
    ba: object
    bestand: Decimal
    sollstellungen: list                       # Ziele in Tilgungsreihenfolge
    zuordnung: list                            # [(Sollstellung, vorgesehener Betrag)]
    offen_summe: Decimal
    steuerpflichtig: bool
    ids: Optional[list] = None
    hinweise: list = field(default_factory=list)
    warnungen_extra: list = field(default_factory=list)        # zusaetzlich zu den Kautions-Warnungen (z. B. unverrechnete BK-Gutschrift, 6c-4)

    @property
    def text(self) -> str:
        return f'Verrechnung Mietkaution {ks._vertragstext(self.kaution)}'

    def hash(self) -> str:
        return ks._hash({
            'art': 'verrechnung', 'kaution': self.kaution.pk, 'bestand': self.bestand, 'phase': self.kaution.phase,
            'betrag': self.betrag, 'datum': self.datum, 'k1650': self.kautionskonto.pk,
            'ziele': [[ss.pk, ss.summe_brutto, ss.ist_betrag, v] for ss, v in self.zuordnung], 'ust_flag': verrechnung_ust_aktiv(),
        })

    def _mieterkonto_text(self) -> str:
        pk = getattr(self.kaution.mietvertrag, 'personenkonto', None)
        return f'Mieterkonto {pk.kontonummer}' if pk is not None else 'Mieterkonto'

    def als_dict(self) -> dict:
        k = self.kaution
        return {
            'kaution_id': k.pk, 'mietvertrag_id': k.mietvertrag_id, 'vertragsnummer': k.mietvertrag.vertragsnummer,
            'mieter_name': k.mietvertrag.mieter.name, 'phase': k.phase, 'bestand_vorher': self.bestand, 'betrag': self.betrag,
            'bestand_nachher': self.bestand - self.betrag, 'datum': self.datum, 'wirtschaftsjahr': self.wj.jahr,
            'offene_summe': self.offen_summe, 'steuerpflichtig': self.steuerpflichtig,
            'buchungszeilen': [{
                'soll': f'{self.kautionskonto.kontonummer} {self.kautionskonto.kontoname}', 'haben': self._mieterkonto_text(),
                'betrag': self.betrag, 'buchungsart': BA_VERRECHNUNG, 'steuer_kz': '', 'buchungsdatum': self.datum, 'text': self.text,
            }],
            'tilgung': [{
                'sollstellung_id': ss.pk, 'opos_nr': ss.opos_nr, 'typ': ss.typ, 'periode': ss.periode, 'faellig_am': ss.faellig_am,
                'rest': ss.summe_brutto - ss.ist_betrag, 'vorgesehen': v, 'buchungsmethode': ss.buchungsmethode,
            } for ss, v in self.zuordnung],
            'hinweise': [
                'Die Verrechnung tilgt die gewählten offenen Posten (Mietsaldo und Offene-Posten-Liste ändern sich); Methode „Ist“: zusätzlich '
                'Erlös-/USt-Teilbuchungen, steuerfreie Verträge mit Schlüssel „steuerfrei § 4 Nr. 12“; Methode „Soll“: nur Tilgung.'
            ] + self.hinweise,
            'warnungen': ks.warnungen_der_kaution(k) + self.warnungen_extra, 'bestaetigung_text': BESTAETIGUNG_VERRECHNUNG, 'vorschau_hash': self.hash(),
        }


def _verteile_vorgesehen(sollstellungen, betrag: Decimal) -> list:
    """[(Sollstellung, Betrag)] nach Tilgungsreihenfolge (Posten mit vorgesehenem Betrag 0 entfallen)."""
    verfuegbar, zeilen = betrag, []
    for ss in sollstellungen:
        teil = min(verfuegbar, ss.summe_brutto - ss.ist_betrag)
        if teil > 0:
            zeilen.append((ss, teil))
            verfuegbar -= teil
    return zeilen


def _faellige(sollstellungen, datum: date, sollstellungs_ids) -> list:
    """Nur Posten mit ``faellig_am <= datum``. Ausdrueckliche Auswahl mit nicht faelligem Posten: Fehler; Standardauswahl: nicht faellige
    Posten entfallen (gibt es keinen faelligen: Fehler)."""
    nicht_faellig = [ss for ss in sollstellungen if ss.faellig_am > datum]
    if nicht_faellig and sollstellungs_ids:
        ss = nicht_faellig[0]
        raise ValidationError(
            f'Der gewählte Posten {ss.opos_nr} ist zum Verrechnungsdatum noch nicht fällig (fällig am {ss.faellig_am:%d.%m.%Y}): '
            'die Kaution wird nur gegen fällige Forderungen verrechnet.'
        )
    faellig = [ss for ss in sollstellungen if ss.faellig_am <= datum]
    if not faellig:
        raise ValidationError('Es gibt keine zum Verrechnungsdatum fällige offene Miet-Sollstellung, gegen die verrechnet werden könnte.')
    return faellig


MSG_BK_GUTSCHRIFT_UNVERRECHNET = (
    'Der Mieter hat ein unverrechnetes Guthaben aus einer Betriebskostenabrechnung ({betrag}), während die Kaution gegen eine BK-Nachzahlung verrechnet würde. '
    'Bitte zuerst prüfen, ob das Guthaben mit der Nachzahlung verrechnet werden soll (Mieterkonto, Guthaben verrechnen).'
)


def _bk_gutschrift_warnung(kaution, zuordnung) -> list:
    """WARNUNG (kein Blocker, 6c-4): Die Verrechnung tilgt eine BK-Nachzahlung (auch aus einer Vorversion), obwohl fuer denselben Vertrag eine aktive, nicht
    vollstaendig verrechnete BK-Gutschrift (quelle 'bk_erstattung') besteht - der Mieter koennte sein Guthaben stattdessen verrechnen lassen."""
    from django.db.models import F, Sum

    from apps.buchhaltung.models import MietZahlung
    from apps.buchhaltung.services.bk_stammdaten_service import _euro

    if not any(ss.typ == 'bk_abrechnung' for ss, _v in zuordnung):
        return []
    offen = MietZahlung.objects.filter(
        mietvertrag_id=kaution.mietvertrag_id, quelle='bk_erstattung', status='aktiv', betrag__gt=F('betrag_zugeordnet') + F('betrag_ausgezahlt'),
    ).aggregate(s=Sum(F('betrag') - F('betrag_zugeordnet') - F('betrag_ausgezahlt')))['s']      # GA-1: Guthaben = betrag - zugeordnet - ausgezahlt
    return [MSG_BK_GUTSCHRIFT_UNVERRECHNET.format(betrag=_euro(offen))] if offen else []


def _plane(kaution, betrag, datum, sollstellungs_ids, sollstellungen) -> _VerrechnungPlan:
    """Pruefungen und Plan einer Verrechnung auf dem uebergebenen Stand; ``sollstellungen`` = Zielmenge in Tilgungsreihenfolge."""
    from apps.buchhaltung.services.miet_zahlung_service import _buchungsart, _konto_strikt, _offenes_wj

    ks._pruefe_miet_objekt(kaution.objekt)
    if kaution.phase != 'abrechnung':
        raise ValidationError('Eine Verrechnung ist nur in der Abrechnungsphase möglich (zuerst die Phase „Abrechnung“ setzen).')
    betrag = ks._betrag(betrag, 'betrag')
    datum = ks._datum(datum, 'datum')
    if datum > ks._heute():
        raise ValidationError('Das Verrechnungsdatum darf nicht in der Zukunft liegen.')
    bestand = ks.bestand_am(kaution)
    if betrag > bestand:
        raise ValidationError(f'Die Verrechnung ({betrag} €) übersteigt den Kautionsbestand ({bestand} €).')
    if not sollstellungen:
        raise ValidationError('Es gibt keine offene Miet-Sollstellung, gegen die verrechnet werden könnte.')
    sollstellungen = _faellige(sollstellungen, datum, sollstellungs_ids)
    offen = sum((ss.summe_brutto - ss.ist_betrag for ss in sollstellungen), _NULL)
    if betrag > offen:
        raise ValidationError(f'Die Verrechnung ({betrag} €) übersteigt die offenen Posten ({offen} €): es wird nur gegen vorhandene Forderungen verrechnet.')
    steuerpflichtig = _ist_steuerpflichtig(kaution.mietvertrag, sollstellungen)
    if steuerpflichtig and not verrechnung_ust_aktiv():
        raise ks.MietKautionKonflikt(MSG_VERRECHNUNG_UST)
    wj = _offenes_wj(kaution.objekt, datum, 'die Verrechnung vom')
    plan = _VerrechnungPlan(
        kaution=kaution, betrag=betrag, datum=datum, wj=wj, kautionskonto=_konto_strikt(wj, ks.KONTO_KAUTION, 'Erhaltene Mietkautionen (Treuhand)'),
        ba=_buchungsart(BA_VERRECHNUNG), bestand=bestand, sollstellungen=sollstellungen,
        zuordnung=_verteile_vorgesehen(sollstellungen, betrag), offen_summe=offen, steuerpflichtig=steuerpflichtig,
        ids=[str(i) for i in sollstellungs_ids] if sollstellungs_ids else None,
    )
    if steuerpflichtig:
        plan.hinweise.append('Steuerpflichtiger Vertrag: Verrechnung nach der freigeschalteten Steuerberater-Regelung (SB2).')
    plan.warnungen_extra += _bk_gutschrift_warnung(kaution, plan.zuordnung)
    return plan


def vorschau_verrechnung(kaution, betrag, datum, *, sollstellungs_ids=None) -> dict:
    """Vorschau einer Verrechnung (Kopfbuchung, vorgesehene Tilgung je Sollstellung, Bestaetigungstext, ``vorschau_hash``); schreibt nichts,
    keine Sperre, Schalter ``MIET_KAUTION_AKTIV`` nicht geprueft. Bei steuerpflichtigem Vertrag und ausgeschaltetem Flag
    ``MIET_KAUTION_VERRECHNUNG_UST_AKTIV``: ``MietKautionKonflikt`` (409) wie bei der Buchung."""
    from apps.buchhaltung.services.miet_zahlung_service import lese_zielmenge

    k = ks._lade_kaution_lesend(kaution)
    datum_n = ks._datum(datum, 'datum')
    sollstellungen = lese_zielmenge(k.mietvertrag_id, sollstellungs_ids, datum_n)
    return _plane(k, betrag, datum_n, sollstellungs_ids, sollstellungen).als_dict()


@transaction.atomic
def erfasse_verrechnung(kaution, betrag, datum, user, *, vorschau_hash: Optional[str], bestaetigt: bool = False, sollstellungs_ids=None):
    """Verrechnet Kautionsbestand gegen offene Miet-Sollstellungen (BA 058, Kopfbuchung Soll 1650; Tilgung/Ist-Teilbuchungen ueber die
    Zahlungs-Engine mit ``quelle='kaution'``) und legt die Verrechnungsbewegung (negativ) an.

    Nur Phase 'abrechnung'; Betrag <= Bestand und <= offene Summe der Zielposten (alle offenen Posten oder die ausdrueckliche Auswahl
    ``sollstellungs_ids``); der verrechnete Betrag wird vollstaendig getilgt (sonst Abbruch, nichts bleibt zurueck). ``vorschau_hash`` und
    ``bestaetigt=True`` sind PFLICHT. Steuerpflichtiger Vertrag nur mit ``MIET_KAUTION_VERRECHNUNG_UST_AKTIV``. Wirtschaftsjahr des Datums
    offen, Konten strikt; Zeitraumsperre E5 ueber die Engine. Schalter ``MIET_KAUTION_AKTIV``. Rueckgabe: die ``MietKautionBewegung``.
    """
    from apps.buchhaltung.models import MietKautionBewegung
    from apps.konten.models import Personenkonto
    from apps.buchhaltung.services.miet_zahlung_service import _lade_zielmenge, _sperre_personenkonto, erfasse_miet_zahlung

    ks.pruefe_schalter()
    if user is None:
        raise ValidationError('Für die Verrechnung ist ein Benutzer erforderlich.')
    datum = ks._datum(datum, 'datum')
    ks._sperre_objekt(ks._objekt_id_der_kaution(kaution.pk))
    k = ks._sperre_kaution(kaution.pk)
    pk_id = Personenkonto.objects.filter(mietvertrag_id=k.mietvertrag_id).values_list('pk', flat=True).first()
    if pk_id is None:
        raise ValidationError('Der Mietvertrag hat kein Mieterkonto: eine Verrechnung ist nicht möglich.')
    pk = _sperre_personenkonto(pk_id)
    sollstellungen = [ss for ss, _pos in _lade_zielmenge(k.mietvertrag_id, sollstellungs_ids, datum)]
    plan = _plane(k, betrag, datum, sollstellungs_ids, sollstellungen)
    ks._pruefe_hash(vorschau_hash, plan.hash(), pflicht=True)
    if bestaetigt is not True:
        raise ValidationError(f'Die Bestätigung ist erforderlich. {BESTAETIGUNG_VERRECHNUNG}')
    ks._pruefe_verlauf_nie_negativ(k, [(plan.datum, -plan.betrag)], 'Die Verrechnung')
    bewegung = MietKautionBewegung.objects.create(
        kaution=k, typ='verrechnung', betrag=-plan.betrag, datum=plan.datum, erstellt_von=user,
    )
    zahlung = erfasse_miet_zahlung(
        pk, plan.kautionskonto, plan.betrag, plan.datum, user, buchungstext=plan.text,
        sollstellungs_ids=[ss.pk for ss in plan.sollstellungen],       # nur die faelligen Posten des Plans
        quelle='kaution', kaution_bewegung=bewegung,
    )
    if zahlung.betrag_zugeordnet != plan.betrag:
        raise ValidationError('Die Verrechnung konnte nicht vollständig den offenen Posten zugeordnet werden; es wurde nichts gebucht.')
    bewegung.miet_zahlung = zahlung
    bewegung.save(update_fields=['miet_zahlung'])
    return bewegung
