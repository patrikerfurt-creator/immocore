/**
 * Reine Hilfsfunktionen des Vertragsschalters „Von Auto-Buchung ausschließen“ (Stufe 4f-9c). Keine React-Abhängigkeit, keine Fachregeln:
 * was ausgeschlossen heißt, entscheidet das Backend; hier nur Eingabe -> Payload und die Grund-Pflicht im Formular (auch wenn das
 * Backend den Grund nicht erzwingt).
 */
import type { Mietvertrag, MietvertragPayload } from '../../api/mietvertraege'
import { AUSSCHLUSS_GRUND_PFLICHT } from '../buchhaltung/mietAutobuchung'

export interface AutobuchungAusschlussWerte {
  ausgeschlossen: boolean
  grund: string
}

export function leererAusschluss(): AutobuchungAusschlussWerte {
  return { ausgeschlossen: false, grund: '' }
}

export function ausschlussAusVertrag(v: Pick<Mietvertrag, 'autobuchung_ausgeschlossen' | 'autobuchung_ausgeschlossen_grund'> | null | undefined): AutobuchungAusschlussWerte {
  return { ausgeschlossen: v?.autobuchung_ausgeschlossen === true, grund: v?.autobuchung_ausgeschlossen_grund ?? '' }
}

/** Fehlertext (Pflicht-Grund bei Ausschluss) oder null. */
export function pruefeAusschluss(w: AutobuchungAusschlussWerte): string | null {
  return w.ausgeschlossen && !w.grund.trim() ? AUSSCHLUSS_GRUND_PFLICHT : null
}

/**
 * Payload-Anteil: nur senden, wenn sich etwas ändert (Bearbeiten) bzw. beim Anlegen nur bei Ausschluss. Beim Aufheben des Ausschlusses
 * wird der Grund geleert.
 */
export function baueAusschlussPayload(
  w: AutobuchungAusschlussWerte, vertrag: Pick<Mietvertrag, 'autobuchung_ausgeschlossen' | 'autobuchung_ausgeschlossen_grund'> | null,
): Pick<MietvertragPayload, 'autobuchung_ausgeschlossen' | 'autobuchung_ausgeschlossen_grund'> {
  const alt = ausschlussAusVertrag(vertrag)
  const grund = w.ausgeschlossen ? w.grund.trim() : ''
  if (!vertrag) return w.ausgeschlossen ? { autobuchung_ausgeschlossen: true, autobuchung_ausgeschlossen_grund: grund } : {}
  if (w.ausgeschlossen === alt.ausgeschlossen && grund === alt.grund.trim()) return {}
  return { autobuchung_ausgeschlossen: w.ausgeschlossen, autobuchung_ausgeschlossen_grund: grund }
}
