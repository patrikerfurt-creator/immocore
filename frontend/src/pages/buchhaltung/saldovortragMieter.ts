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

/** Grauer Hinweis im Dialog, solange der Schalter für steuerpflichtige Verträge aus ist (Wortlaut wie das Backend). */
export const SALDOVORTRAG_UST_NICHT_FREIGEGEBEN =
  'Saldovortrag für steuerpflichtige Verträge ist noch nicht freigegeben (Steuerberater-Abstimmung).'
/** Kurzbezeichnung der USt-Behandlung eines Vortrags (Anzeige im aktiven Vortrag). */
export const UST_BEHANDLUNG_LABEL: Record<string, string> = {
  bei_zahlung: 'USt entsteht erst bei Zahlung (Ist-Versteuerung)',
  bereits_versteuert: 'USt bereits angemeldet, keine USt-Buchung (Soll-Versteuerung)',
}

/** Buchungsart-Nummern der Positionen (Miete / Nebenkostenvorauszahlung). */
export const BA_MIETE = '015'
export const BA_NKVZ = '016'

/** Mieterkonto eines Vertrags ohne Umsatzsteuer-Option (nur dafür gibt es den Saldovortrag; steuerpflichtig folgt später). */
export function istSteuerfreiesMieterkonto(konto: PersonenkontoSaldo | null | undefined): boolean {
  return istMieterkonto(konto) && !!konto?.mietvertrag_id && konto.umsatzsteuer_option !== true
}

/** Mieterkonto eines Vertrags MIT Umsatzsteuer-Option (Saldovortrag nur hinter dem Schalter, mit Pflichtbestätigung). */
export function istSteuerpflichtigesMieterkonto(konto: PersonenkontoSaldo | null | undefined): boolean {
  return istMieterkonto(konto) && !!konto?.mietvertrag_id && konto.umsatzsteuer_option === true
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

/**
 * Darf der Anlage-Dialog angeboten werden? Steuerfreie Verträge wie `saldovortragAnlegbar`; steuerpflichtige Verträge
 * immer (ohne aktiven Vortrag) — ob angelegt werden darf, zeigt der Dialog anhand des Schalters.
 */
export function saldovortragDialogMoeglich(
  konto: PersonenkontoSaldo | null | undefined, liste: MietSollstellung[] | undefined,
): boolean {
  return (istSteuerfreiesMieterkonto(konto) || istSteuerpflichtigesMieterkonto(konto))
    && liste !== undefined && aktiverSaldovortrag(liste) === null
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

/**
 * Optionaler Betrag (USt abweichend): leer -> '' (nicht senden); "1.428,50" / "76.5" -> "1428.50"; ungültig -> null.
 * Anders als `vortragBetrag` wird "leer" NICHT zu "0.00".
 */
export function optionalerBetrag(eingabe: string): string | null {
  return eingabe.trim() ? vortragBetrag(eingabe) : ''
}

/** Steuersatz in % aus Eingabe ("19", "7,5") -> "19.00"; leer -> ''; ungültig oder nicht in (0, 100] -> null. */
export function ustSatzEingabe(eingabe: string): string | null {
  if (!eingabe.trim()) return ''
  const satz = vortragBetrag(eingabe)
  if (satz === null || Number(satz) <= 0 || Number(satz) > 100) return null
  return satz
}

/** Satz für die Anzeige: "19.00" -> "19", "7.50" -> "7,5". */
export function ustSatzAnzeige(satz: string | number | null | undefined): string {
  return Number(satz ?? 0).toLocaleString('de-DE', { maximumFractionDigits: 2 })
}

/**
 * Anzeigename eines Saldovortrags: "Saldovortrag" bzw. bei steuerpflichtigem Vortrag "Saldovortrag (inkl. 19 % USt)".
 * Steuerpflichtig = `vortrag_ust_behandlung` gesetzt und Satz vorhanden (sonst unverändert).
 */
export function saldovortragLabel(
  vortrag: { ust_satz?: string | null; vortrag_ust_behandlung?: string | null } | null | undefined,
  basis = 'Saldovortrag',
): string {
  if (!vortrag?.vortrag_ust_behandlung || vortrag.ust_satz === null || vortrag.ust_satz === undefined) return basis
  return `${basis} (inkl. ${ustSatzAnzeige(vortrag.ust_satz)} % USt)`
}
