import type { BankBuchung } from '../../types'

/**
 * Reine Darstellungs-Helfer fuer den Mieter-Vorschlag im E-Banking (Stufe 4b-3).
 * Keine Buchungslogik: Erkennung und Tilgung rechnet das Backend, hier wird nur entschieden, was vorgewaehlt/gezeigt wird.
 */

/** Quellen, bei denen genau EIN Mieterkonto vorgeschlagen wird und vorgewaehlt werden darf. */
const EINDEUTIGE_QUELLEN = ['miet_referenz', 'miet_iban']

/** Erkennungsquelle Kaution (Stufe 4f-8b): Stichwort „Kaution“ + IBAN/Vertragsnummer. Nur Vorschlag, nie vorgewählt, nie gebucht. */
export const QUELLE_KAUTION = 'miet_kaution'

export const KAUTION_VERWENDUNGSZWECK_HINWEIS = 'Verwendungszweck nennt Kaution'
export const KAUTION_VORSCHLAG_TEXT =
  'Kein Mietvorschlag: Der Verwendungszweck nennt „Kaution“. Bitte die Buchungsart „Mietkaution“ wählen (Eingang oder Aufteilung '
  + 'Kaution + Miete) und den Vertrag ausdrücklich auswählen. Es wird nichts vorausgewählt und nichts automatisch gebucht.'

export type Ampel = 'gruen' | 'gelb' | 'rot'

export const AMPEL_LABELS: Record<Ampel, string> = {
  gruen: 'eindeutig',
  gelb:  'bitte prüfen',
  rot:   'mehrdeutig',
}

export function istMieterQuelle(quelle: string): boolean {
  return quelle === 'miet_mehrdeutig' || quelle === 'miet_ls_einzel' || quelle === QUELLE_KAUTION || EINDEUTIGE_QUELLEN.includes(quelle)
}

/** Kautionsvorschlag der Erkennung (Quelle `miet_kaution`)? Dann gibt es keine Mieterkonto-Vorauswahl und keine Tilgung. */
export function istKautionVorschlag(b: Pick<BankBuchung, 'erkennungs_quelle'>): boolean {
  return b.erkennungs_quelle === QUELLE_KAUTION
}

/**
 * Warnhinweis „Verwendungszweck nennt Kaution“: bei Quelle `miet_kaution` und bei einem normalen Mietvorschlag, dessen Verwendungszweck
 * das Stichwort enthält (das Backend stellt dort ebenfalls einen Warnhinweis voran). Nur Anzeige, ohne Wirkung auf die Auswahl.
 */
export function nenntKaution(b: Pick<BankBuchung, 'erkennungs_quelle' | 'verwendungszweck'>): boolean {
  return istKautionVorschlag(b) || (istMieterQuelle(b.erkennungs_quelle) && /kaution/i.test(b.verwendungszweck ?? ''))
}

/** Konfidenz >= 0.90 gruen, >= 0.75 gelb, sonst rot. Mehrdeutig ist immer rot, egal welche Zahl geliefert wird. */
export function ampelFuer(konfidenz: string | null | undefined, quelle?: string): Ampel {
  if (quelle === 'miet_mehrdeutig') return 'rot'
  const k = Number(konfidenz)
  if (konfidenz == null || konfidenz === '' || Number.isNaN(k)) return 'rot'
  if (k >= 0.9) return 'gruen'
  if (k >= 0.75) return 'gelb'
  return 'rot'
}

/** Gibt es etwas fuer die Mieter-Box? (Eigentuemer-/Kreditor-Umsaetze: nein.) */
export function hatMieterVorschlag(b: BankBuchung): boolean {
  if (!istMieterQuelle(b.erkennungs_quelle)) return false
  return !!b.erkannt_personenkonto_detail || (b.mieter_alternativen ?? []).length > 0
}

/**
 * Vorzuwaehlendes Mieterkonto: NUR bei eindeutiger Quelle (Referenz/IBAN), nur fuer Eingaenge und nur, wenn das Konto
 * in der geladenen Mieterkonten-Liste vorkommt. Bei 'miet_mehrdeutig' zeigt erkannt_personenkonto nur die erste
 * Alternative und darf nie vorgewaehlt werden.
 */
export function vorgewaehltesMieterkonto(b: BankBuchung, mieterKontoIds: string[]): string {
  if (Number(b.betrag) <= 0) return ''
  if (!EINDEUTIGE_QUELLEN.includes(b.erkennungs_quelle)) return ''
  if (!b.erkannt_personenkonto) return ''
  return mieterKontoIds.includes(b.erkannt_personenkonto) ? b.erkannt_personenkonto : ''
}
