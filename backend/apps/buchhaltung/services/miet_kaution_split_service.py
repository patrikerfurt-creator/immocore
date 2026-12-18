"""
Mietkaution: Aufteilung (Split) einer Ueberweisung in Kautionsanteil und Mietanteil (Stufe 4f-8b). FINANZWIRKSAM.

Ein EINGANGS-Kontoumsatz eines Mieters, der mehr enthaelt als die offene Kaution (Soll - Bestand) oder bewusst Kaution + Miete mischt,
wird in zwei Teile zerlegt; die Summe beider Teile ist exakt der Umsatz:

* Kautionsanteil: Bewegung 'eingang' (Soll Bank-Sachkonto / Haben 1650, BA 048) — ``kontoumsatz`` und ``split_miet_zahlung`` gesetzt.
* Mietanteil: eine normale ``MietZahlung`` (``quelle='ebanking'``) ueber ``erfasse_miet_zahlung``: Kopfbuchung Soll Bank-Sachkonto, Tilgung
  der offenen Sollstellungen (oder Auswahl), Ist-Erloes-/USt-Teilbuchungen, Guthaben wie bei jeder Zahlung.

Der Kontoumsatz wird NUR EINMAL verbucht: Status 'verbucht', ``Kontoumsatz.buchung`` = Buchung des Kautionsanteils; die MietZahlung des
Mietanteils hat bewusst KEINEN ``kontoumsatz`` (sie ist ueber ``MietKautionBewegung.split_miet_zahlung`` mit dem Umsatz verbunden). Beide Teile
entstehen atomar; ein gemeinsamer ``vorschau_hash`` deckt Umsatz, Kautionsstand, Aufteilung und die Tilgung des Mietanteils ab.

Storno: nur GEMEINSAM (``miet_kaution_service.storniere_bewegung`` am Kautions-Eingang, auch ueber den E-Banking-Storno des Umsatzes):
beide Teile werden gegengebucht, der Umsatz faellt auf offen/erkannt zurueck. Die MietZahlung des Mietanteils laesst sich einzeln nicht
stornieren (``storniere_miet_zahlung`` lehnt das ab). Die Umbuchung der TILGUNG innerhalb des Mieterkontos (``hebe_zuordnung_auf`` /
``verrechne_guthaben``) bleibt moeglich: sie beruehrt weder Kaution noch Kontoumsatz.

Sperrreihenfolge: Objekt -> MietKaution -> Personenkonto -> Kontoumsatz -> Sollstellungen. Schalter ``MIET_KAUTION_AKTIV``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.buchhaltung.services import miet_kaution_service as ks
from apps.buchhaltung.services.miet_kaution_service import _NULL


@dataclass
class _SplitPlan:
    kaution: object
    kontoumsatz: object
    kaution_betrag: Decimal
    miet_betrag: Decimal
    wj: object
    bank: object
    kautionskonto: object
    ba: object
    bestand: Decimal
    personenkonto: object
    sollstellungen: list
    tilgung: object                             # TilgungsVorschau des Mietanteils
    ids: Optional[list] = None
    hinweise: list = field(default_factory=list)

    @property
    def datum(self):
        return self.kontoumsatz.buchungsdatum

    @property
    def text(self) -> str:
        return f'Mietkaution Eingang {ks._vertragstext(self.kaution)}'

    def hash(self) -> str:
        t = self.tilgung
        return ks._hash({
            'art': 'split', 'kaution': self.kaution.pk, 'soll': self.kaution.soll_betrag, 'bestand': self.bestand,
            'phase': self.kaution.phase, 'ku': self.kontoumsatz.pk, 'ku_status': self.kontoumsatz.status, 'ku_betrag': self.kontoumsatz.betrag,
            'kaution_betrag': self.kaution_betrag, 'miet_betrag': self.miet_betrag, 'bank': self.bank.pk, 'k1650': self.kautionskonto.pk,
            'zeilen': [[str(z.sollstellung_id), z.rest, z.vorgesehen] for z in t.zeilen], 'guthaben': t.guthaben,
        })

    def als_dict(self) -> dict:
        k, t = self.kaution, self.tilgung
        return {
            'kaution_id': k.pk, 'mietvertrag_id': k.mietvertrag_id, 'vertragsnummer': k.mietvertrag.vertragsnummer,
            'mieter_name': k.mietvertrag.mieter.name, 'kontoumsatz_id': self.kontoumsatz.pk, 'kontoumsatz_betrag': self.kontoumsatz.betrag,
            'datum': self.datum, 'wirtschaftsjahr': self.wj.jahr, 'kaution_betrag': self.kaution_betrag, 'miet_betrag': self.miet_betrag,
            'summe': self.kaution_betrag + self.miet_betrag, 'soll_betrag': k.soll_betrag, 'bestand_vorher': self.bestand,
            'bestand_nachher': self.bestand + self.kaution_betrag, 'offen_nachher': max(_NULL, k.soll_betrag - self.bestand - self.kaution_betrag),
            'buchungszeilen': [
                ks._buchungszeile(self.bank, self.kautionskonto, self.kaution_betrag, ks.BA_EINGANG, self.datum, self.text),
                {'soll': f'{self.bank.kontonummer} {self.bank.kontoname}', 'haben': 'Mieterkonto (Mietzahlung)', 'betrag': self.miet_betrag,
                 'buchungsart': '020', 'steuer_kz': '', 'buchungsdatum': self.datum, 'text': 'Mietzahlung (Aufteilung Kaution/Miete)'},
            ],
            'tilgung': [{
                'sollstellung_id': z.sollstellung_id, 'opos_nr': z.opos_nr, 'typ': z.typ, 'periode': z.periode,
                'faellig_am': z.faellig_am, 'rest': z.rest, 'vorgesehen': z.vorgesehen,
            } for z in t.zeilen],
            'guthaben': t.guthaben,
            'hinweise': [
                'Die Überweisung wird in Kautionsanteil und Mietanteil geteilt; der Kontoumsatz wird einmal verbucht. Storno nur gemeinsam.'
            ] + list(t.hinweise) + self.hinweise,
            'warnungen': ks.warnungen_der_kaution(k), 'vorschau_hash': self.hash(),
        }


def _plane(kaution, ku, kaution_betrag, sollstellungs_ids, sollstellungen, personenkonto) -> _SplitPlan:
    """Pruefungen und Plan der Aufteilung auf dem uebergebenen (ggf. gesperrten) Stand; schreibt nichts."""
    from apps.buchhaltung.services.miet_zahlung_service import _buchungsart, _konto_strikt, _offenes_wj, tilgungsvorschau

    ks._pruefe_miet_objekt(kaution.objekt)
    if kaution.phase != 'laufend':
        raise ValidationError('Ein Kautionseingang ist nur im laufenden Mietverhältnis möglich.')
    ks._pruefe_kontoumsatz(kaution, ku, 'eingang')
    kaution_betrag = ks._betrag(kaution_betrag, 'kaution_betrag')
    miet_betrag = ku.betrag - kaution_betrag
    if miet_betrag <= 0:
        raise ValidationError(
            f'Der Kautionsanteil ({kaution_betrag} €) muss kleiner sein als der Umsatz ({ku.betrag} €); sonst gibt es nichts aufzuteilen — '
            'dann den Umsatz als Kautionseingang buchen.'
        )
    bestand = ks.bestand_am(kaution)
    offen = kaution.soll_betrag - bestand
    if kaution_betrag > offen:
        raise ValidationError(
            f'Der Kautionsanteil ({kaution_betrag} €) übersteigt die offene Kaution ({max(offen, _NULL)} € = Soll {kaution.soll_betrag} € − '
            f'Bestand {bestand} €).'
        )
    wj = _offenes_wj(kaution.objekt, ku.buchungsdatum, 'der Kautionseingang vom')
    bank = ks._loese_bank_auf(kaution, ku, None, wj)
    tilgung = tilgungsvorschau(kaution.mietvertrag_id, miet_betrag, ku.buchungsdatum, sollstellungen=list(sollstellungen))
    plan = _SplitPlan(
        kaution=kaution, kontoumsatz=ku, kaution_betrag=kaution_betrag, miet_betrag=miet_betrag, wj=wj, bank=bank,
        kautionskonto=_konto_strikt(wj, ks.KONTO_KAUTION, 'Erhaltene Mietkautionen (Treuhand)'), ba=_buchungsart(ks.BA_EINGANG),
        bestand=bestand, personenkonto=personenkonto, sollstellungen=sollstellungen, tilgung=tilgung,
        ids=[str(i) for i in sollstellungs_ids] if sollstellungs_ids else None,
    )
    plan.hinweise += ks._anlage_hinweis(kaution, bank, 'Der Kautionsanteil')
    return plan


def _personenkonto_id(kaution):
    from apps.konten.models import Personenkonto

    pk_id = Personenkonto.objects.filter(mietvertrag_id=kaution.mietvertrag_id).values_list('pk', flat=True).first()
    if pk_id is None:
        raise ValidationError('Der Mietvertrag hat kein Mieterkonto: eine Aufteilung ist nicht möglich.')
    return pk_id


def vorschau_split(kaution, kontoumsatz, kaution_betrag, *, sollstellungs_ids=None) -> dict:
    """Vorschau der Aufteilung (beide Buchungssaetze, Tilgung des Mietanteils, gemeinsamer ``vorschau_hash``); schreibt nichts, keine Sperre,
    Schalter nicht geprueft. ``kaution_betrag`` = Kautionsanteil; der Mietanteil ist der Rest des Umsatzes."""
    from apps.buchhaltung.services.miet_zahlung_service import lese_zielmenge
    from apps.konten.models import Personenkonto

    k = ks._lade_kaution_lesend(kaution)
    ku = ks._lade_kontoumsatz_lesend(kontoumsatz)
    pk = Personenkonto.objects.get(pk=_personenkonto_id(k))
    sollstellungen = lese_zielmenge(k.mietvertrag_id, sollstellungs_ids, ku.buchungsdatum)
    return _plane(k, ku, kaution_betrag, sollstellungs_ids, sollstellungen, pk).als_dict()


@transaction.atomic
def erfasse_split(kaution, kontoumsatz, kaution_betrag, user, *, vorschau_hash: Optional[str], sollstellungs_ids=None):
    """Teilt einen Eingangs-Kontoumsatz in Kautionsanteil (Eingang, BA 048) und Mietanteil (``erfasse_miet_zahlung``) und verbucht den Umsatz
    einmal. ``vorschau_hash`` ist PFLICHT (veraltet = ``MietKautionKonflikt``); Kautionsanteil <= Soll - Bestand, Mietanteil > 0, die Summe
    ist exakt der Umsatz. Alles atomar. Schalter ``MIET_KAUTION_AKTIV``. Rueckgabe: die Eingangsbewegung (``split_miet_zahlung`` = Mietanteil).
    """
    from apps.buchhaltung.models import MietKautionBewegung
    from apps.buchhaltung.services.miet_zahlung_service import _lade_zielmenge, _sperre_personenkonto, erfasse_miet_zahlung

    ks.pruefe_schalter()
    if user is None:
        raise ValidationError('Für die Aufteilung ist ein Benutzer erforderlich.')
    ks._sperre_objekt(ks._objekt_id_der_kaution(kaution.pk))
    k = ks._sperre_kaution(kaution.pk)
    pk = _sperre_personenkonto(_personenkonto_id(k))
    ku = ks._sperre_kontoumsatz(kontoumsatz.pk)
    sollstellungen = [ss for ss, _pos in _lade_zielmenge(k.mietvertrag_id, sollstellungs_ids, ku.buchungsdatum)]
    plan = _plane(k, ku, kaution_betrag, sollstellungs_ids, sollstellungen, pk)
    ks._pruefe_hash(vorschau_hash, plan.hash(), pflicht=True)
    ks._pruefe_verlauf_nie_negativ(k, [(plan.datum, plan.kaution_betrag)], 'Der Kautionsanteil')

    zahlung = erfasse_miet_zahlung(
        pk, plan.bank, plan.miet_betrag, plan.datum, user,
        buchungstext=f'Mietzahlung (Aufteilung Kaution/Miete) {ku.verwendungszweck}'.strip()[:240],
        sollstellungs_ids=sollstellungs_ids, quelle='ebanking',
    )
    bewegung = MietKautionBewegung.objects.create(
        kaution=k, typ='eingang', betrag=plan.kaution_betrag, datum=plan.datum, kontoumsatz=ku, split_miet_zahlung=zahlung,
        erstellt_von=user,
    )
    buchung = ks._legt_buchung_an(
        k, bewegung, plan.wj, user, plan.kaution_betrag, plan.bank, plan.kautionskonto, plan.ba, plan.text,
        ks._belegnr('KT', plan.datum, bewegung), plan.datum, verwendungszweck=ku.verwendungszweck,
    )
    ks._setze_kontoumsatz_verbucht(ku, buchung, user)
    return bewegung
