import type { PortalDokument } from '../../api/portal'

/**
 * Gliederung des Portal-Postfachs nach Dokumenttyp.
 *
 * `kategorie` stammt aus den Fachmodulen (Dok-Typ der Vorlage, Versammlung …) und trägt
 * interne Bezeichnungen. Hier steht, unter welcher Überschrift der Eigentümer sie sieht;
 * die Reihenfolge der Liste ist die Reihenfolge im Portal. Unbekannte Kategorien
 * bekommen eine eigene Gruppe unter ihrem Namen, damit nie etwas verschwindet.
 */
const GRUPPEN: { titel: string; kategorien: string[] }[] = [
  { titel: 'Abrechnungen', kategorien: ['Jahresabrechnung', 'WEG-Abrechnung', 'Abrechnung'] },
  { titel: 'Wirtschaftspläne', kategorien: ['Einzelwirtschaftsplan', 'Wirtschaftsplan'] },
  { titel: 'Sonderumlagen', kategorien: ['Sonderumlage'] },
  { titel: 'Eigentümerversammlungen', kategorien: ['EV-Einladung', 'Versammlung'] },
  { titel: 'Betriebskostenabrechnungen', kategorien: ['BK-Abrechnung Mieter', 'BK-Abrechnung'] },
  { titel: 'Mahnungen', kategorien: ['Mahnung'] },
  { titel: 'Allgemeiner Schriftverkehr', kategorien: ['Allg. Schriftverkehr', 'Korrespondenz'] },
]
const OHNE_KATEGORIE = 'Sonstiges'

export interface DokumentGruppe {
  titel: string
  dokumente: PortalDokument[]
  anzahlNeu: number
}

export function gruppiere(dokumente: PortalDokument[]): DokumentGruppe[] {
  const nachTitel = new Map<string, PortalDokument[]>()
  for (const dok of dokumente) {
    const kategorie = (dok.kategorie ?? '').trim()
    const titel = GRUPPEN.find(
      g => g.kategorien.some(k => k.toLowerCase() === kategorie.toLowerCase()))?.titel || kategorie || OHNE_KATEGORIE
    nachTitel.set(titel, [...(nachTitel.get(titel) ?? []), dok])
  }
  const rang = (titel: string) => {
    if (titel === OHNE_KATEGORIE) return GRUPPEN.length + 1
    const index = GRUPPEN.findIndex(g => g.titel === titel)
    return index === -1 ? GRUPPEN.length : index
  }
  return [...nachTitel.entries()]
    .sort(([a], [b]) => rang(a) - rang(b) || a.localeCompare(b, 'de'))
    .map(([titel, liste]) => ({
      titel, dokumente: liste, anzahlNeu: liste.filter(d => d.neu).length,
    }))
}
