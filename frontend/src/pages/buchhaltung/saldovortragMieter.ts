import type { MietSollstellung } from '../../api/mietSollstellung'
import type { PersonenkontoSaldo } from '../../types'
import { istMieterkonto } from './mieterkonto'

/** Feste Hinweise im Saldovortrag-Dialog (Stufe 4f-4). */
export const SALDOVORTRAG_FESTHINWEIS =
  'Der Saldovortrag ist nicht mahnbar, wird nicht verzinst (keine Verzugszinsen) und nicht per Lastschrift eingezogen. Eine Korrektur ist nur per Storno und Neuanlage möglich.'
export const SALDOVORTRAG_VORAUSSETZUNG =
  'Voraussetzung: Das Altsystem hat die offenen Mieten nicht schon als Erlös gebucht.'
export const SALDOVORTRAG_OHNE_BUCHUNG_HINWEIS =
  'Keine Buchung, Erlös erst bei Zahlung.'
export const SALDOVORTRAG_STORNO_ZUORDNUNG_HINWEIS =
  'Dem Saldovortrag ist bereits eine Zahlung zugeordnet. Zum Stornieren zuerst die Zuordnung der Zahlung aufheben (Kontoauszug, Zahlung, „Zuordnung aufheben“).'
export const SALDOVORTRAG_STORNO_HINWEIS =
  'Der Saldovortrag wird storniert (Gegenbuchung); es wird nichts gelöscht. Danach kann er neu angelegt werden.'

/** Buchungsart-Nummern der Positionen (Miete / Nebenkostenvorauszahlung). */
export const BA_MIETE = '015'
export const BA_NKVZ = '016'

/** Mieterkonto eines Vertrags ohne Umsatzsteuer-Option (nur dafür gibt es den Saldovortrag; steuerpflichtig folgt später). */
export function istSteuerfreiesMieterkonto(konto: PersonenkontoSaldo | null | undefined): boolean {
  return istMieterkonto(konto) && !!konto?.mietvertrag_id && konto.umsatzsteuer_option !== true
}

/** Storniert? (`storniert_am` bzw. abgeleiteter Status.) */
export function istStorniert(s: Pick<MietSollstellung, 'storniert_am' | 'status'>): boolean {
  return !!s.storniert_am || s.status === 'storniert'
}

/** Der (höchstens eine) aktive Saldovortrag aus einer Liste, sonst null. */
export function aktiverSaldovortrag(liste: MietSollstellung[] | null | undefined): MietSollstellung | null {
  return (liste ?? []).find(s => s.typ === 'saldovortrag' && !istStorniert(s)) ?? null
}

/**
 * Darf am Konto ein Saldovortrag angelegt werden? Nur Mieterkonto, steuerfreier Vertrag und kein aktiver Vortrag.
 * `liste` ist die Antwort der Saldovorträge des Vertrags; undefined = noch nicht geladen -> nein.
 */
export function saldovortragAnlegbar(
  konto: PersonenkontoSaldo | null | undefined, liste: MietSollstellung[] | undefined,
): boolean {
  return istSteuerfreiesMieterkonto(konto) && liste !== undefined && aktiverSaldovortrag(liste) === null
}

/** ISO-Datum "JJJJ-MM-TT" ist ein Monatserster. */
export function istMonatserster(iso: string): boolean {
  return /^\d{4}-\d{2}-01$/.test(iso)
}

/**
 * Betrag aus Eingabe ("1.428,50" / "1428.5") -> "1428.50"; leer -> "0.00" (Betrag ist optional);
 * null bei ungültig. Anders als `betragAlsString` ist 0 erlaubt (die Summe wird getrennt geprüft).
 */
export function vortragBetrag(eingabe: string): string | null {
  const t = eingabe.trim().replace(/\s/g, '')
  if (!t) return '0.00'
  const norm = t.includes(',') ? t.replace(/\./g, '').replace(',', '.') : t
  if (!/^\d+(\.\d{1,2})?$/.test(norm)) return null
  return Number(norm).toFixed(2)
}

/** Betrag der Position einer Buchungsart (brutto = netto, steuerfrei) oder "0.00". */
export function positionsBetrag(s: MietSollstellung, baNr: string): string {
  return s.positionen.find(p => p.ba_nr === baNr)?.brutto ?? '0.00'
}
