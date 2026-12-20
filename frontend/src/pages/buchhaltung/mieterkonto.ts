import type { PersonenkontoSaldo } from '../../types'

/** Tooltip/Text für alle buchenden Aktionen, die bei Mieterkonten weiterhin gesperrt sind (Zahlungseingang und Saldovortrag sind möglich). */
export const MIETERKONTO_HINWEIS =
  'Abgang und manuelle Buchungen sind für Mieterkonten nicht möglich. Den Saldovortrag (Altbestand) übernehmen Sie bei steuerfreien Verträgen am Mieterkonto über „Saldovortrag“. SEPA-Lastschrift ist unter „Mieter-Lastschrift“, das Mahnwesen unter „Mahnwesen Mieter“ möglich.'

/** Hinweis im WEG-Saldovortrag-Dialog (Dialogbuchhaltung): Mieterkonten sind dort nicht wählbar. */
export const SAVO_MIETER_HINWEIS =
  'Dieser Saldovortrag gilt für Eigentümerkonten. Den Saldovortrag für Mieter (Altbestand offener Mieten, steuerfreie Verträge) übernehmen Sie am Mieterkonto: Debitoren, Mieterkonto öffnen, „Saldovortrag“.'

/** Klartext der Herkunft (`quelle`) einer Mietzahlung im Mieterkonto; unbekannte Quellen bleiben unverändert. */
export const ZAHLUNG_QUELLE_LABEL: Record<string, string> = {
  manuell: 'Manuell',
  ebanking: 'E-Banking',
  lastschrift: 'Lastschrift',
  bk_erstattung: 'BK-Erstattung (Gutschrift)',
}
export const zahlungQuelleLabel = (quelle: string | null | undefined): string => (quelle ? (ZAHLUNG_QUELLE_LABEL[quelle] ?? quelle) : '')

/** Storno-Sperre im Mieterkonto (N70): BK-Nachzahlung und BK-Gutschrift storniert nur die ganze BK-Abrechnung (das Backend lehnt sonst mit 400 ab). */
export const BK_STORNO_NUR_UEBER_ABRECHNUNG = 'Storno nur über die Betriebskostenabrechnung (ganze Abrechnung stornieren)'

/** Grund, warum die Zahlungszeile nicht einzeln storniert werden kann; sonst null. Verrechnen und „Zuordnung aufheben“ bleiben erlaubt. */
export const zahlungStornoSperre = (quelle: string | null | undefined): string | null =>
  quelle === 'bk_erstattung' ? BK_STORNO_NUR_UEBER_ABRECHNUNG : null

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

/** UUID v4 für Idempotenzschlüssel (Fallback ohne `crypto.randomUUID`, z. B. unsichere Kontexte). */
export function neueUuid(): string {
  const c = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto
  if (c?.randomUUID) return c.randomUUID()
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, ch => {
    const r = (Math.random() * 16) | 0
    return (ch === 'x' ? r : (r & 0x3) | 0x8).toString(16)
  })
}

/** Betrag aus Eingabe ("1.428,50" / "1428.5") -> "1428.50"; null bei ungültig oder <= 0. */
export function betragAlsString(eingabe: string): string | null {
  const t = eingabe.trim().replace(/\s/g, '')
  if (!t) return null
  // deutsches Format: Punkt = Tausender, Komma = Dezimal
  const norm = t.includes(',') ? t.replace(/\./g, '').replace(',', '.') : t
  if (!/^\d+(\.\d{1,2})?$/.test(norm)) return null
  const n = Number(norm)
  return n > 0 ? n.toFixed(2) : null
}
