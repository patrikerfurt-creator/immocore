import type { SchluesselArt, SchluesselHerkunft, SchluesselMethode, SchluesselStatus } from '../../api/vorsteuerSchluessel'
import type { AusgleichBuchung, AusgleichBuendel, AusgleichRichtung, AusgleichStatus, AusgleichVorschau } from '../../api/vorsteuerAusgleich'
import { centZuText, zuCent } from '../rechnungen/vorsteuerHilfen'
import { formatEuro } from './ustVoranmeldungHilfen'

/**
 * Reine Hilfsfunktionen der Seite „Vorsteuer-Aufteilung“ (Stufe 5c-5b). KEINE Finanzlogik: Quoten, Beträge, Buchungsrichtungen und
 * Hindernisse liefert das Backend; hier wird nur beschriftet und formatiert. Die Feldwerte `art`, `methode` usw. entsprechen
 * exakt den Backend-Werten.
 */

/** Präfix aller Abfragen der Seite (Invalidierung nach Feststellen/Verbuchen/Storno). */
export const VST_QUERY = 'vorsteuer-aufteilung'

/** Mindestlänge der Begründung eines manuellen Schlüssels (Backend: MIN_BEGRUENDUNG). */
export const MIN_BEGRUENDUNG = 20
export const JAHR_MIN = 2000
export const JAHR_MAX = 2100

// ---------------------------------------------------------------------------
// Feste Texte
// ---------------------------------------------------------------------------

export const NICHT_MIETOBJEKT_TEXT =
  'Die Vorsteuer-Aufteilung gibt es nur für Zinshaus- (ZH) und SEV-Objekte mit Umsatzsteuer. Für WEG-Objekte ist sie nicht verfügbar.'
export const BANNER_FLAG_AUS =
  'Vorsteuer-Aufteilung nach § 15 Abs. 4 UStG ist noch nicht freigeschaltet — nur Quote 0 % möglich.'
export const ERSETZEN_HINWEIS =
  'Ersetzt den bisherigen Schlüssel; bereits freigegebene Rechnungen behalten ihre gespeicherte Quote.'
export const FLAG_AUS_FORMULAR_HINWEIS =
  'Solange die Aufteilung nicht freigeschaltet ist, kann nur eine Quote von 0,00 % festgestellt werden (automatisch nur, wenn die berechnete Quote 0 % ist; sonst manuell mit Begründung).'
export const ENDGUELTIG_NICHT_MOEGLICH_TEXT =
  'Ein endgültiger Schlüssel kann erst nach Ablauf des Jahres festgestellt werden (frühestens ab 01.01. des Folgejahres).'
export const SCHLUESSEL_STORNO_HINWEIS =
  'Der Schlüssel wird storniert (keine Buchungswirkung). Nicht möglich, wenn bereits freigegebene Rechnungen darauf verweisen — dann bitte einen neuen Schlüssel feststellen (ersetzen) — oder wenn auf einem endgültigen Schlüssel ein verbuchter Jahresausgleich beruht.'
export const AUSGLEICH_FORMEL =
  'Der Jahresausgleich berichtigt die Vorsteuer (Konto 1576 gegen das Aufwandskonto) zum 31.12.: Differenz = Vorsteuer nach der endgültigen Quote minus bisher gebuchte Vorsteuer, je Aufwandskonto und Steuersatz gebündelt.'
export const NULLAUSGLEICH_TEXT =
  'Keine Differenz — es werden keine Buchungen erzeugt; der Nachweis der Aufteilung wird gespeichert.'
export const VERBUCHEN_VORANMELDUNG_HINWEIS =
  'Die Berichtigung wirkt in der Voranmeldung des Dezembers bzw. des 4. Quartals (Kz 66). Ist diese Voranmeldung bereits verbucht, wird die Verbuchung durch die Zeitraumsperre abgelehnt — Weg: Voranmeldung stornieren → Ausgleich verbuchen → Voranmeldung als Berichtigung neu verbuchen.'
export const AUSGLEICH_VERALTET_TEXT =
  'Die Vorschau war veraltet (die Buchungslage hat sich geändert). Sie wurde neu geladen — bitte die neuen Werte prüfen und erneut bestätigen. Es wurde nichts verbucht.'
export const AUSGLEICH_STORNO_HINWEIS =
  'Der Ausgleich wird mit Gegenbuchungen zum 31.12. storniert (nichts wird gelöscht). Die Gegenbuchungen unterliegen den Zeitraumsperren: Ist die Voranmeldung Dezember/Q4 verbucht, muss sie zuerst storniert werden. Danach kann der Ausgleich neu verbucht werden; ein endgültiger Schlüssel des Jahres ist erst dann wieder änderbar.'

// ---------------------------------------------------------------------------
// Beschriftungen
// ---------------------------------------------------------------------------

export const ART_LABEL: Record<SchluesselArt, string> = { vorlaeufig: 'Vorläufig', endgueltig: 'Endgültig' }
export const HERKUNFT_LABEL: Record<SchluesselHerkunft, string> = { auto: 'automatisch', manuell: 'manuell' }
export const SCHLUESSEL_STATUS_LABEL: Record<SchluesselStatus, string> = { aktiv: 'Aktiv', ersetzt: 'Ersetzt', storniert: 'Storniert' }
export const METHODE_LABEL: Record<SchluesselMethode, string> = {
  flaeche: 'Flächenquote (automatisch)',
  flaeche_manuell: 'Fläche (manuell angepasst)',
  umsatz: 'Umsatzschlüssel',
  sonstig: 'Sonstiger Schlüssel',
}
/** Manuelle Methoden (Backend: METHODEN_MANUELL), in der Reihenfolge der Auswahl. */
export const METHODEN_MANUELL: SchluesselMethode[] = ['flaeche_manuell', 'umsatz', 'sonstig']
export const AUSGLEICH_STATUS_LABEL: Record<AusgleichStatus, string> = { verbucht: 'Verbucht', storniert: 'Storniert' }
export const BEWEGUNG_LABEL: Record<string, string> = {
  freigabe: 'Freigabe', skonto: 'Skonto', zahlung: 'Zahlung', gutschrift: 'Gutschrift', storno: 'Storno',
}
export const MODUS_LABEL: Record<string, string> = { prognose: 'Prognose (laufendes Jahr)', ist: 'Ist (abgelaufenes Jahr)' }

export function bewegungLabel(bewegung: string): string {
  return BEWEGUNG_LABEL[bewegung] ?? bewegung
}

export function methodeLabel(methode: string): string {
  return METHODE_LABEL[methode as SchluesselMethode] ?? methode
}

// ---------------------------------------------------------------------------
// Jahr und Eingaben
// ---------------------------------------------------------------------------

export function jahrGueltig(jahr: number): boolean {
  return Number.isInteger(jahr) && jahr >= JAHR_MIN && jahr <= JAHR_MAX
}

/** „Jahr abgelaufen“ wie im Backend: `jahr < heute.year` — nur eine Bedienhilfe, das Backend entscheidet verbindlich. */
export function jahrAbgelaufen(jahr: number, heute: Date = new Date()): boolean {
  return jahr < heute.getFullYear()
}

/**
 * Eingabe der manuellen Quote („40“, „40,5“, „40.50“) -> API-Text mit zwei Nachkommastellen („40.50“).
 * Ungültig (leer, > 2 Nachkommastellen, < 0, > 100) -> null; es wird nie gerundet.
 */
export function normalisiereQuote(eingabe: string): string | null {
  const h = zuCent(eingabe)
  if (h == null || h < 0 || h > 10000) return null
  return centZuText(h)
}

/** Länge der Begründung wie im Backend gezählt (nach `strip`). */
export function begruendungLaenge(text: string): number {
  return text.trim().length
}

export function begruendungAusreichend(text: string): boolean {
  return begruendungLaenge(text) >= MIN_BEGRUENDUNG
}

// ---------------------------------------------------------------------------
// Anzeigeformate
// ---------------------------------------------------------------------------

/**
 * Dezimal-Text -> deutsche Zahl mit Tausenderpunkt (z. B. „1000.5000“ -> „1.000,50“): mindestens zwei, höchstens `max`
 * Nachkommastellen (überzählige Nullen entfallen; nichts wird gerundet). Rein textbasiert; null/ungültig -> „—“.
 */
export function formatZahl(wert: string | number | null | undefined, max = 4): string {
  const t = String(wert ?? '').trim()
  if (!/^[+-]?\d+(\.\d+)?$/.test(t)) return '—'
  const negativ = t.startsWith('-')
  const [ganz, nach = ''] = t.replace(/^[+-]/, '').split('.')
  const gruppiert = ganz.replace(/^0+(?=\d)/, '').replace(/\B(?=(\d{3})+(?!\d))/g, '.')
  let rest = nach.slice(0, max).replace(/0+$/, '')
  rest = rest.padEnd(2, '0')
  const nurNull = /^0+$/.test(ganz) && /^0*$/.test(nach)
  return `${negativ && !nurNull ? '-' : ''}${gruppiert},${rest}`
}

/** Betrag mit Vorzeichen für Differenzen („+20,00 €“, „-5,00 €“, „0,00 €“). */
export function formatDifferenz(betrag: string | null | undefined): string {
  const text = formatEuro(betrag)
  if (text === '—') return text
  const t = (betrag ?? '').trim()
  const positiv = !t.startsWith('-') && /[1-9]/.test(t.replace(/^\+/, ''))
  return positiv ? `+${text}` : text
}

/** Gebuchter Buchungssatz eines Bündels in Klartext (Soll/Haben), z. B. „Soll 1576 / Haben 50100“. */
export function richtungText(richtung: AusgleichRichtung, kontonummer: string): string {
  if (richtung === 'soll_1576') return `Soll 1576 / Haben ${kontonummer}`
  if (richtung === 'haben_1576') return `Soll ${kontonummer} / Haben 1576`
  return 'keine Buchung'
}

export function buendelText(b: AusgleichBuendel): string {
  return `${richtungText(b.richtung, b.kontonummer)} · ${formatEuro(b.betrag)}`
}

export function buchungKontenText(b: AusgleichBuchung): string {
  return `Soll ${b.soll_konto} / Haben ${b.haben_konto}`
}

/** Nullausgleich: verbuchbar, aber kein Bündel mit Differenz — es entsteht keine Buchung, nur der Nachweis. */
export function istNullausgleich(v: Pick<AusgleichVorschau, 'verbuchbar' | 'buendel'>): boolean {
  return v.verbuchbar && v.buendel.every(b => b.richtung === null)
}

/** Bündel, aus denen beim Verbuchen eine Buchung entsteht. */
export function buchungsBuendel(v: Pick<AusgleichVorschau, 'buendel'>): AusgleichBuendel[] {
  return v.buendel.filter(b => b.richtung !== null)
}
