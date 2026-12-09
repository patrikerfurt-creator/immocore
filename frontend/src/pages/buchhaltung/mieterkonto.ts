import type { PersonenkontoSaldo } from '../../types'

/** Tooltip/Text für alle buchenden Aktionen, die bei Mieterkonten gesperrt sind. */
export const MIETERKONTO_HINWEIS = 'Mieterkonten: Zahlungsverkehr ist erst ab Stufe 4 verfügbar.'

export type DebitorenartFilter = 'alle' | 'eigentuemer' | 'mieter'
export type MieterUstFilter = 'alle' | 'steuerfrei' | 'steuerpflichtig'

/**
 * Mieterkonto? Tolerant gegenüber Antworten ohne `debitor_typ` (alte Clients/Mocks):
 * dann gilt das Konto als Eigentümerkonto.
 */
export function istMieterkonto(zeile: { debitor_typ?: string | null } | null | undefined): boolean {
  return zeile?.debitor_typ === 'mieter'
}

/**
 * Debitoren-Sicht (Spec §4.3): clientseitiger Filter über die bereits geladene Liste.
 * Der USt-Filter wirkt nur bei Debitorenart "mieter"; bei "alle" bleibt die Liste unverändert.
 */
export function filtereDebitoren(
  zeilen: PersonenkontoSaldo[],
  art: DebitorenartFilter,
  ust: MieterUstFilter = 'alle',
): PersonenkontoSaldo[] {
  if (art === 'alle') return zeilen
  if (art === 'eigentuemer') return zeilen.filter(z => !istMieterkonto(z))
  const mieter = zeilen.filter(istMieterkonto)
  if (ust === 'steuerpflichtig') return mieter.filter(z => z.umsatzsteuer_option === true)
  if (ust === 'steuerfrei') return mieter.filter(z => z.umsatzsteuer_option !== true)
  return mieter
}
