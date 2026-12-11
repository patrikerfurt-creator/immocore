/** Anzeigetexte der SEPA-Sequenztypen (Mieter-Mandate und Lastschriftpositionen). */
export const SEQUENZ_LABEL: Record<'FRST' | 'RCUR', string> = {
  FRST: 'Erstlastschrift (FRST)',
  RCUR: 'Folgelastschrift (RCUR)',
}

/** Unbekannte/fehlende Werte werden roh bzw. als Strich angezeigt. */
export function sequenzLabel(typ: string | null | undefined): string {
  if (!typ) return '—'
  return (SEQUENZ_LABEL as Record<string, string>)[typ] ?? typ
}
