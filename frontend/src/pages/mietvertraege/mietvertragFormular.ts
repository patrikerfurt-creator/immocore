/**
 * Reine Hilfsfunktionen der Mietvertrag-Maske (keine React-Abhängigkeit, keine Geschäftslogik
 * über Formatierung/Payload-Aufbau hinaus: Warnregeln liegen ausschließlich im Backend).
 */
import type {
  Mietvertrag, MietvertragFelderPayload, MietvertragWarnungenPayload,
} from '../../api/mietvertraege'

export interface StaffelZeile {
  /** Lokaler Schlüssel (nur UI, wird nicht gesendet). */
  key: string
  gueltig_ab: string
  kaltmiete: string
}

/** Formularzustand: alles als Eingabetext, Dezimalwerte mit Komma erlaubt. */
export interface MietvertragFelderWerte {
  beginn: string
  ende: string
  vertragsabschluss: string
  kaltmiete: string
  nebenkosten_vorauszahlung: string
  kaution: string
  staffeln: StaffelZeile[]
  kuendigungsverzicht_bis: string
  umsatzsteuer_option: boolean
  ust_satz: string
}

export const STANDARD_UST_SATZ = '19,00'
export const VERZICHT_MAX_JAHRE = 4

/** Feldschlüssel, die MietvertragFelder selbst darstellt (der Dialog zeigt den Rest). */
export const FELDER_FEHLERSCHLUESSEL = [
  'beginn', 'ende', 'vertragsabschluss', 'kaltmiete', 'nebenkosten_vorauszahlung',
  'kaution', 'staffeln', 'kuendigungsverzicht_bis', 'umsatzsteuer_option', 'ust_satz',
] as const

/** Feldschlüssel, die der Dialog zusätzlich selbst zeigt (Stufe 4d Schuldnertyp, Stufe 4f-9 Auto-Buchung-Ausschluss, Stufe 6e Betriebskosten). */
export const DIALOG_FEHLERSCHLUESSEL = [
  'schuldner_typ', 'autobuchung_ausgeschlossen', 'autobuchung_ausgeschlossen_grund',
  'mietverhaeltnis_art', 'bk_umlage_modell', 'bk_alle_betrkv', 'bk_kostenarten',
] as const

let zaehler = 0
export function neuerStaffelKey(): string {
  zaehler += 1
  return `staffel-${zaehler}`
}

export function leereStaffelzeile(): StaffelZeile {
  return { key: neuerStaffelKey(), gueltig_ab: '', kaltmiete: '' }
}

export function leereFelderWerte(): MietvertragFelderWerte {
  return {
    beginn: '', ende: '', vertragsabschluss: '',
    kaltmiete: '', nebenkosten_vorauszahlung: '', kaution: '',
    staffeln: [], kuendigungsverzicht_bis: '',
    umsatzsteuer_option: false, ust_satz: STANDARD_UST_SATZ,
  }
}

// ── Dezimalwerte ───────────────────────────────────────────────────────────

/** Backend-Dezimal ("1234.50") -> Eingabetext ("1234,50"). */
export function dezimalZuEingabe(wert: string | number | null | undefined): string {
  if (wert === null || wert === undefined) return ''
  return String(wert).replace('.', ',')
}

/**
 * Eingabetext -> Backend-Dezimal (Punkt, keine Tausendertrenner).
 * "1.234,50" -> "1234.50", "500,5" -> "500.5", "500.50" bleibt. Ungültiges wird
 * unverändert (getrimmt) durchgereicht, damit das Backend es feldgenau ablehnt.
 */
export function eingabeZuDezimal(text: string): string {
  const t = text.trim().replace(/\s/g, '')
  if (t === '') return ''
  if (t.includes(',')) return t.replace(/\./g, '').replace(',', '.')
  return t
}

function istDezimal(text: string): boolean {
  return /^\d+(\.\d{1,2})?$/.test(eingabeZuDezimal(text))
}

export function formatEuro(wert: string | number | null | undefined): string {
  const n = typeof wert === 'number' ? wert : parseFloat(String(wert ?? ''))
  if (Number.isNaN(n)) return '–'
  return `${n.toLocaleString('de-DE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`
}

// ── Datum (ISO-Strings, ohne Zeitzonen-Fallen) ────────────────────────────

const ISO = /^(\d{4})-(\d{2})-(\d{2})$/

function istSchaltjahr(j: number): boolean {
  return (j % 4 === 0 && j % 100 !== 0) || j % 400 === 0
}

/** Addiert Kalenderjahre; 29.02. wird in Nicht-Schaltjahren zum 28.02. (wie im Backend). */
export function datumPlusJahre(iso: string, jahre: number): string | null {
  const m = ISO.exec(iso)
  if (!m) return null
  const jahr = Number(m[1]) + jahre
  const monat = Number(m[2])
  let tag = Number(m[3])
  if (monat === 2 && tag === 29 && !istSchaltjahr(jahr)) tag = 28
  return `${String(jahr).padStart(4, '0')}-${m[2]}-${String(tag).padStart(2, '0')}`
}

/** Fristbeginn des Kündigungsverzichts: Vertragsabschluss, sonst Beginn. */
export function fristbeginn(vertragsabschluss: string, beginn: string): string {
  return vertragsabschluss || beginn
}

/** Ergebnis des Buttons „Auf 4 Jahre setzen"; null, wenn kein Fristbeginn bekannt ist. */
export function verzichtAufMaximum(vertragsabschluss: string, beginn: string): string | null {
  const start = fristbeginn(vertragsabschluss, beginn)
  return start ? datumPlusJahre(start, VERZICHT_MAX_JAHRE) : null
}

// ── Staffeln ───────────────────────────────────────────────────────────────

/** Sortiert nach Datum; Zeilen ohne Datum stehen am Ende (stabil). */
export function sortiereStaffeln<T extends { gueltig_ab: string }>(zeilen: T[]): T[] {
  return zeilen
    .map((z, i) => ({ z, i }))
    .sort((a, b) => {
      if (!a.z.gueltig_ab && !b.z.gueltig_ab) return a.i - b.i
      if (!a.z.gueltig_ab) return 1
      if (!b.z.gueltig_ab) return -1
      return a.z.gueltig_ab < b.z.gueltig_ab ? -1 : a.z.gueltig_ab > b.z.gueltig_ab ? 1 : a.i - b.i
    })
    .map(x => x.z)
}

function staffelLeer(z: StaffelZeile): boolean {
  return !z.gueltig_ab && !z.kaltmiete.trim()
}

// ── Payload ────────────────────────────────────────────────────────────────

/**
 * Baut die Vertragsfelder für POST/PATCH. Staffeln sortiert, komplett leere Zeilen
 * entfallen (halb ausgefüllte gehen mit, das Backend meldet sie feldgenau).
 * `ust_satz` nur bei gesetzter USt-Option; leere Beträge (NK, Kaution) -> "0".
 */
export function baueFelderPayload(w: MietvertragFelderWerte): MietvertragFelderPayload {
  const payload: MietvertragFelderPayload = {
    beginn: w.beginn,
    ende: w.ende || null,
    vertragsabschluss: w.vertragsabschluss || null,
    kuendigungsverzicht_bis: w.kuendigungsverzicht_bis || null,
    kaltmiete: eingabeZuDezimal(w.kaltmiete),
    nebenkosten_vorauszahlung: eingabeZuDezimal(w.nebenkosten_vorauszahlung) || '0',
    kaution: eingabeZuDezimal(w.kaution) || '0',
    umsatzsteuer_option: w.umsatzsteuer_option,
    staffeln: sortiereStaffeln(w.staffeln.filter(z => !staffelLeer(z)))
      .map(z => ({ gueltig_ab: z.gueltig_ab, kaltmiete: eingabeZuDezimal(z.kaltmiete) })),
  }
  if (w.umsatzsteuer_option) {
    payload.ust_satz = eingabeZuDezimal(w.ust_satz) || '19.00'
  }
  return payload
}

/**
 * Payload für den Live-Warnungen-Endpunkt oder null, wenn nichts zu prüfen ist
 * (Beginn fehlt, oder weder Verzicht noch vollständige Staffelzeile vorhanden).
 * Unvollständige Zeilen werden ausgelassen, damit die Eingabe nicht mit 400 quittiert wird.
 */
export function baueWarnungenPayload(w: MietvertragFelderWerte): MietvertragWarnungenPayload | null {
  if (!w.beginn) return null
  const staffeln = sortiereStaffeln(
    w.staffeln.filter(z => z.gueltig_ab && istDezimal(z.kaltmiete)),
  ).map(z => ({ gueltig_ab: z.gueltig_ab, kaltmiete: eingabeZuDezimal(z.kaltmiete) }))
  if (!w.kuendigungsverzicht_bis && staffeln.length === 0) return null
  const payload: MietvertragWarnungenPayload = {
    beginn: w.beginn,
    ende: w.ende || null,
    vertragsabschluss: w.vertragsabschluss || null,
    kuendigungsverzicht_bis: w.kuendigungsverzicht_bis || null,
    staffeln,
  }
  if (istDezimal(w.kaltmiete)) payload.kaltmiete = eingabeZuDezimal(w.kaltmiete)
  return payload
}

/** Vorbelegung der Maske aus einem gespeicherten Vertrag. */
export function werteAusMietvertrag(v: Mietvertrag): MietvertragFelderWerte {
  return {
    beginn: v.beginn,
    ende: v.ende ?? '',
    vertragsabschluss: v.vertragsabschluss ?? '',
    kaltmiete: dezimalZuEingabe(v.kaltmiete),
    nebenkosten_vorauszahlung: dezimalZuEingabe(v.nebenkosten_vorauszahlung),
    kaution: dezimalZuEingabe(v.kaution),
    staffeln: sortiereStaffeln(v.staffeln ?? []).map(s => ({
      key: neuerStaffelKey(), gueltig_ab: s.gueltig_ab, kaltmiete: dezimalZuEingabe(s.kaltmiete),
    })),
    kuendigungsverzicht_bis: v.kuendigungsverzicht_bis ?? '',
    umsatzsteuer_option: v.umsatzsteuer_option,
    ust_satz: dezimalZuEingabe(v.ust_satz) || STANDARD_UST_SATZ,
  }
}

// ── Fehler ─────────────────────────────────────────────────────────────────

/** Flacht DRF-Fehlerstrukturen (String, Liste, verschachtelt) zu einer Textliste ab. */
export function fehlerTexte(wert: unknown): string[] {
  if (wert === null || wert === undefined) return []
  if (typeof wert === 'string') return wert ? [wert] : []
  if (Array.isArray(wert)) return wert.flatMap(fehlerTexte)
  if (typeof wert === 'object') return Object.values(wert as Record<string, unknown>).flatMap(fehlerTexte)
  return [String(wert)]
}

/** Trennt eine 400-Antwort in Feldfehler der Maske und übrige Meldungen (Dialog-Kopf). */
export function trenneFehler(daten: unknown): { felder: Record<string, unknown>; uebrige: string[] } {
  const felder: Record<string, unknown> = {}
  const uebrige: string[] = []
  if (typeof daten === 'string') return { felder, uebrige: fehlerTexte(daten) }
  if (!daten || typeof daten !== 'object') return { felder, uebrige }
  for (const [schluessel, wert] of Object.entries(daten as Record<string, unknown>)) {
    if (([...FELDER_FEHLERSCHLUESSEL, ...DIALOG_FEHLERSCHLUESSEL] as readonly string[]).includes(schluessel)) {
      felder[schluessel] = wert
    } else {
      const texte = fehlerTexte(wert)
      const praefix = ['non_field_errors', 'detail', 'error'].includes(schluessel) ? '' : `${schluessel}: `
      uebrige.push(...texte.map(t => `${praefix}${t}`))
    }
  }
  return { felder, uebrige }
}

// ── Auswahl des aktuellen Vertrags einer Einheit ──────────────────────────

/** Aktueller Vertrag: Status „aktiv", unbefristete vor befristeten, sonst jüngster Beginn. */
export function waehleAktivenVertrag(vertraege: Mietvertrag[]): Mietvertrag | null {
  const aktive = vertraege.filter(v => v.status === 'aktiv')
  if (aktive.length === 0) return null
  return [...aktive].sort((a, b) => {
    if ((a.ende === null) !== (b.ende === null)) return a.ende === null ? -1 : 1
    return a.beginn < b.beginn ? 1 : a.beginn > b.beginn ? -1 : 0
  })[0]
}
