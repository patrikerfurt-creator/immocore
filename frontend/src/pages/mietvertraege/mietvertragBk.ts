import type { BKKostenart } from '../../api/mietBkStammdaten'
import type { BKUmlageModell, Mietvertrag, MietvertragPayload, MietverhaeltnisArt } from '../../api/mietvertraege'

/**
 * Betriebskosten-Felder des Mietvertrags (Stufe 6e): Wohnraum/Gewerbe, Umlagemodell, vereinbarte Kostenarten. Reine Form-/Payload-Helfer,
 * keine Fachlogik. Wichtigste Regel (Review 6a): `mietverhaeltnis_art` geht NUR in den Payload, wenn der Nutzer ausdrücklich auf
 * „Wohnraum bestätigen“ bzw. „Gewerbe bestätigen“ geklickt hat. Das Backend setzt die Bestätigung serverseitig, sobald das Feld im
 * Payload steht (auch bei unverändertem, aber unbestätigtem Wert) – ein stilles Mitsenden wäre eine stillschweigende Bestätigung.
 */

export type BKArtWahl = Exclude<MietverhaeltnisArt, ''>

export interface MietvertragBKWerte {
  /** Nur gesetzt nach ausdrücklichem Klick; null = nichts senden. */
  artGeklickt: BKArtWahl | null
  umlageModell: BKUmlageModell
  alleBetrkv: boolean
  kostenarten: string[]
}

export type ArtStatus = 'bestaetigt' | 'unbestaetigt' | 'leer'

/** Backend-Defaults (konservativ: keine Umlage), falls der Vertrag die Felder nicht liefert oder es noch keinen gibt. */
export const BK_STANDARD: Omit<MietvertragBKWerte, 'artGeklickt'> = { umlageModell: 'keine', alleBetrkv: false, kostenarten: [] }

export function bkFelderAusVertrag(v: Mietvertrag | null | undefined): MietvertragBKWerte {
  return {
    artGeklickt: null,
    umlageModell: v?.bk_umlage_modell ?? BK_STANDARD.umlageModell,
    alleBetrkv: v?.bk_alle_betrkv ?? BK_STANDARD.alleBetrkv,
    kostenarten: [...(v?.bk_kostenarten ?? [])],
  }
}

/** Gespeicherte Art: bestätigt (Art und Bestätigungszeitpunkt), unbestätigt (Art ohne Zeitpunkt) oder leer. */
export function artStatus(v: Pick<Mietvertrag, 'mietverhaeltnis_art' | 'mietverhaeltnis_art_bestaetigt_am'> | null | undefined): ArtStatus {
  if (!v?.mietverhaeltnis_art) return 'leer'
  return v.mietverhaeltnis_art_bestaetigt_am ? 'bestaetigt' : 'unbestaetigt'
}

const alsMenge = (l: string[]) => [...new Set(l)].sort()
function gleicheMenge(a: string[], b: string[]): boolean {
  const x = alsMenge(a)
  const y = alsMenge(b)
  return x.length === y.length && x.every((e, i) => e === y[i])
}

/** Nur Geändertes senden; Kostenarten werden als Menge verglichen (Reihenfolge egal). `mietverhaeltnis_art` nur nach Klick. */
export function baueBkPayload(
  werte: MietvertragBKWerte, vertrag: Mietvertrag | null | undefined,
): Pick<MietvertragPayload, 'mietverhaeltnis_art' | 'bk_umlage_modell' | 'bk_alle_betrkv' | 'bk_kostenarten'> {
  const alt = bkFelderAusVertrag(vertrag)
  const payload: Pick<MietvertragPayload, 'mietverhaeltnis_art' | 'bk_umlage_modell' | 'bk_alle_betrkv' | 'bk_kostenarten'> = {}
  if (werte.artGeklickt !== null) payload.mietverhaeltnis_art = werte.artGeklickt
  if (werte.umlageModell !== alt.umlageModell) payload.bk_umlage_modell = werte.umlageModell
  if (werte.alleBetrkv !== alt.alleBetrkv) payload.bk_alle_betrkv = werte.alleBetrkv
  if (!gleicheMenge(werte.kostenarten, alt.kostenarten)) payload.bk_kostenarten = [...werte.kostenarten]
  return payload
}

export interface KostenartAuswahl { kostenart: BKKostenart; ungueltig: boolean }

/**
 * Kostenarten für die Auswahl: Gewerbe alle; Wohnraum (und noch ungeklärt) ohne Arten, die bei Wohnraum nicht zulässig sind. Bereits
 * gewählte, aber unzulässige Arten bleiben mit `ungueltig` sichtbar, damit der Nutzer sie bewusst abwählen kann.
 */
export function kostenartenFuerArt(
  liste: BKKostenart[], art: MietverhaeltnisArt | null | undefined, gewaehlt: string[] = [],
): KostenartAuswahl[] {
  if (art === 'gewerbe') return liste.map(kostenart => ({ kostenart, ungueltig: false }))
  return liste
    .filter(k => k.wohnraum_zulaessig || gewaehlt.includes(k.id))
    .map(kostenart => ({ kostenart, ungueltig: !kostenart.wohnraum_zulaessig }))
}
