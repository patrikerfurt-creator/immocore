import type { BKAbrechnungDetail as BKAbrechnungDaten, BKStatus } from '../../../../api/mietBkAbrechnung'
import type { Schritt } from '../bkMieter'

/** Gemeinsame Props der Wizard-Schritte (Stufe 6e-2). */
export interface SchrittProps {
  abrechnung: BKAbrechnungDaten
  objektId: string
  /** Springt zu einem anderen Schritt (Weiter-Buttons, Sprung bei veralteten Zahlen). */
  onWaehle: (s: Schritt) => void
  /** Eine Änderung hat die berechneten Mieterabrechnungen verworfen, falls der Status vorher „berechnet“ war (N74). */
  onAenderung: (statusVorher: BKStatus) => void
  /** Öffnet den Mietvertragsdialog eines Vertrags. */
  onVertrag?: (mietvertragId: string) => void
}
