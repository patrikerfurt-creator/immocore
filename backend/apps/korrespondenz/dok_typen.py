"""Katalog der Dok-Typen von Korrespondenz-Vorlagen (Quelle der Wahrheit).

Der Dok-Typ gehoert zur Vorlage, nicht zum einzelnen Schreiben: der fertige Brief
wird bei der Freigabe mit ``kategorie`` und ``dokument_typ`` dieses Eintrags als
``Dokument`` abgelegt; die Ablageregeln (``dokumente.Ablageregel``, Merkmal
``kategorie``) sortieren ihn daraufhin in die Akte ein.

``kategorie``: bei vorhandenen Modul-Konstanten dieselbe Zeichenkette wie dort
(EV-Einladung, Einzelwirtschaftsplan, Jahresabrechnung, BK-Abrechnung Mieter).
``dokument_typ``: grober ``Dokument.dokument_typ``. Reine Daten + Nachschlagen,
keine Geschaeftslogik.
"""
from dataclasses import dataclass

OBJEKTARTEN_ALLE = ('WEG', 'ZH', 'SEV')

DEFAULT = 'allg_schriftverkehr'


@dataclass(frozen=True)
class DokTyp:
    wert: str
    anzeige: str
    objektarten: tuple
    kategorie: str
    dokument_typ: str


KATALOG = (
    DokTyp('allg_schriftverkehr', 'Allg. Schriftverkehr', OBJEKTARTEN_ALLE,
           'Allg. Schriftverkehr', 'korrespondenz'),
    DokTyp('weg_abrechnung', 'WEG-Abrechnung', ('WEG',), 'Jahresabrechnung', 'abrechnung'),
    DokTyp('einzelwirtschaftsplan', 'Einzelwirtschaftsplan', ('WEG',),
           'Einzelwirtschaftsplan', 'abrechnung'),
    DokTyp('mahnung', 'Mahnung', OBJEKTARTEN_ALLE, 'Mahnung', 'korrespondenz'),
    # Anschreiben an den Mieter: dokument_typ bewusst 'korrespondenz' (nicht
    # 'abrechnung'), sonst griffe fuer Dokumente mit Person-Kontext die Regel
    # "abrechnung / Eigentuemerakte -> WE01" - falsch fuer einen Mieterbrief.
    DokTyp('bk_abrechnung', 'BK-Abrechnung', ('ZH', 'SEV'),
           'BK-Abrechnung Mieter', 'korrespondenz'),
    DokTyp('einladung_etv', 'Einladung ETV', OBJEKTARTEN_ALLE, 'EV-Einladung', 'korrespondenz'),
    DokTyp('sonderumlage', 'Sonderumlage', OBJEKTARTEN_ALLE, 'Sonderumlage', 'korrespondenz'),
)

CHOICES = [(d.wert, d.anzeige) for d in KATALOG]
_NACH_WERT = {d.wert: d for d in KATALOG}

ANLASS_ZU_DOK_TYP = {
    'mahnung_stufe_1': 'mahnung',
    'mahnung_stufe_2': 'mahnung',
    'mahnung_stufe_3': 'mahnung',
    'etv_einladung': 'einladung_etv',
    'sonderumlage': 'sonderumlage',
    'bk_abrechnung_mieter': 'bk_abrechnung',
}


def eintrag(wert: str) -> DokTyp:
    """Katalogeintrag; leer/unbekannt -> Allg. Schriftverkehr."""
    return _NACH_WERT.get(wert) or _NACH_WERT[DEFAULT]


def aus_anlass(anlass: str) -> str:
    """Standard-Dok-Typ zu einem Vorlagen-Anlass (alles Uebrige: Allg. Schriftverkehr)."""
    return ANLASS_ZU_DOK_TYP.get(anlass, DEFAULT)


def objektarten_text(wert: str) -> str:
    return ', '.join(eintrag(wert).objektarten)


def passt_zu_objektart(wert: str, objekt_typ: str) -> bool:
    return objekt_typ in eintrag(wert).objektarten
