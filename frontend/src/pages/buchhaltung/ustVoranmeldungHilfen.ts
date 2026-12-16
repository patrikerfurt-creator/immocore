import type {
  UStAbstimmungStatus, UStFinanzamtZahlung, UStVoranmeldung, UStZeitraumArt,
} from '../../api/ustVoranmeldung'

/**
 * Reine Hilfsfunktionen der Seite „USt-Voranmeldung“ (Stufe 5a-4). Keine Finanzlogik: Beträge kommen als
 * Dezimal-Text vom Backend und werden hier nur formatiert bzw. nach Vorzeichen beschriftet.
 */

// ---------------------------------------------------------------------------
// Feste Texte
// ---------------------------------------------------------------------------

export const SPERR_HINWEIS = 'Zeitraum abgeschlossen – Nachbuchungen erst nach Storno der Voranmeldung.'
export const VERBUCHEN_BUCHUNGSSATZ =
  'Gebucht wird: Soll 1776 (Umsatzsteuer) / Haben 1780 (Verrechnungskonto Finanzamt). Die Umsatzsteuer des Zeitraums wird damit gegen das Finanzamt verrechnet.'
export const VERBUCHEN_SPERR_TEXT =
  'Danach ist der Zeitraum für steuerrelevante Buchungen gesperrt (Mietlauf, Zahlungen, Stornos, manuelle Buchungen auf Umsatzsteuer). Nachbuchungen sind erst nach Storno der Voranmeldung möglich.'
export const BERICHTIGEN_ALTERNATIVE =
  'Alternativweg: Voranmeldung stornieren, fehlende Buchungen nachbuchen und die Voranmeldung danach neu verbuchen. Die Berichtigung erledigt Storno und Neuverbuchung in einem Schritt (Kennzeichen „Berichtigte Anmeldung“, Kz 10).'
export const VORSCHAU_VERALTET_TEXT =
  'Die Vorschau war veraltet (die Buchungslage hat sich geändert). Sie wurde neu geladen – bitte die neuen Beträge prüfen und erneut bestätigen. Es wurde nichts verbucht.'
export const ZAHLLAST_FORMEL =
  'Zahllast = Umsatzsteuer (1776) − Vorsteuer (1576); ein negatives Ergebnis ist eine Erstattung.'
export const J2_BLOCK_TITEL = 'Hinweis J2 – nicht in den Kennzahlen enthalten'
export const NICHT_WEG_TEXT =
  'Die USt-Voranmeldung gibt es nur für Zinshaus- (ZH) und SEV-Objekte. Für WEG-Objekte ist sie nicht verfügbar.'
export const FINANZAMT_SAEUMNIS_HINWEIS =
  'Säumnis- und Verspätungszuschläge werden hier nicht gebucht (separat buchen).'

// ---------------------------------------------------------------------------
// Objekttyp
// ---------------------------------------------------------------------------

/** ZH/SEV — strikt (für E-Banking: unbekannter Typ = nicht anbieten). */
export function istZhSev(typ: string | null | undefined): boolean {
  return typ === 'ZH' || typ === 'SEV'
}

/** Seite „USt-Voranmeldung“: ZH/SEV oder (noch) unbekannter Typ — das Backend lehnt WEG mit 400 ab. */
export function istMietobjektOderUnbekannt(typ: string | null | undefined): boolean {
  return !typ || istZhSev(typ)
}

// ---------------------------------------------------------------------------
// Zeitraum
// ---------------------------------------------------------------------------

export const MONATSNAMEN = [
  'Januar', 'Februar', 'März', 'April', 'Mai', 'Juni',
  'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember',
]

const zweistellig = (n: number) => String(n).padStart(2, '0')

function letzterTag(jahr: number, monat: number): number {
  return new Date(Date.UTC(jahr, monat, 0)).getUTCDate()
}

/**
 * Monat (`nr` 1-12) bzw. Quartal (`nr` 1-4) eines Jahres -> von = Monatserster, bis = Monats-/Quartalsletzter (ISO).
 * Wirft bei ungültiger Nummer.
 */
export function berechneZeitraum(art: UStZeitraumArt, jahr: number, nr: number): { von: string; bis: string } {
  if (!Number.isInteger(jahr) || !Number.isInteger(nr)) throw new Error('Jahr und Zeitraum müssen ganze Zahlen sein.')
  if (art === 'monat') {
    if (nr < 1 || nr > 12) throw new Error('Monat muss zwischen 1 und 12 liegen.')
    return {
      von: `${jahr}-${zweistellig(nr)}-01`,
      bis: `${jahr}-${zweistellig(nr)}-${zweistellig(letzterTag(jahr, nr))}`,
    }
  }
  if (nr < 1 || nr > 4) throw new Error('Quartal muss zwischen 1 und 4 liegen.')
  const ersterMonat = (nr - 1) * 3 + 1
  const letzterMonat = ersterMonat + 2
  return {
    von: `${jahr}-${zweistellig(ersterMonat)}-01`,
    bis: `${jahr}-${zweistellig(letzterMonat)}-${zweistellig(letzterTag(jahr, letzterMonat))}`,
  }
}

/** Voreinstellung der Auswahl: der Vormonat von `heute`. */
export function vorigerMonat(heute: Date): { jahr: number; nr: number } {
  const m = heute.getMonth() + 1
  return m === 1 ? { jahr: heute.getFullYear() - 1, nr: 12 } : { jahr: heute.getFullYear(), nr: m - 1 }
}

/** „TT.MM.JJJJ“ aus ISO-Datum/Zeitstempel (ohne Zeitzonen-Effekte); leer -> „—“. */
export function datumDe(s: string | null | undefined): string {
  if (!s) return '—'
  const [j, m, t] = s.slice(0, 10).split('-')
  return j && m && t ? `${t}.${m}.${j}` : s
}

/** Lesbarer Zeitraum: „Januar 2027“, „1. Quartal 2027“ oder „von – bis“. */
export function zeitraumLabel(von: string, bis: string): string {
  const [vj, vm, vt] = von.split('-').map(Number)
  const [bj, bm, bt] = bis.split('-').map(Number)
  if (vj && vm && vt === 1 && bj === vj) {
    if (bm === vm && bt === letzterTag(bj, bm)) return `${MONATSNAMEN[vm - 1]} ${vj}`
    if (bm === vm + 2 && (vm - 1) % 3 === 0 && bt === letzterTag(bj, bm)) return `${(vm - 1) / 3 + 1}. Quartal ${vj}`
  }
  return `${datumDe(von)} – ${datumDe(bis)}`
}

// ---------------------------------------------------------------------------
// Beträge (Dezimal-Text)
// ---------------------------------------------------------------------------

/** Vorzeichen eines Dezimal-Textes: -1, 0 oder 1 (ungültig/leer: 0). */
export function vorzeichen(betrag: string | null | undefined): -1 | 0 | 1 {
  const t = (betrag ?? '').trim()
  if (!/^[+-]?\d+(\.\d+)?$/.test(t)) return 0
  if (/^[+-]?0+(\.0+)?$/.test(t)) return 0
  return t.startsWith('-') ? -1 : 1
}

/** Dezimal-Text ohne Vorzeichen („-190.00“ -> „190.00“). */
export function ohneVorzeichen(betrag: string): string {
  return betrag.trim().replace(/^[+-]/, '')
}

/**
 * Dezimal-Text -> „1.190,00 €“ (Tausenderpunkt, Komma, immer zwei Nachkommastellen, geschütztes Leerzeichen).
 * Rein textbasiert (keine Gleitkomma-Rechnung); null/leer/ungültig -> „—“.
 */
export function formatEuro(betrag: string | null | undefined): string {
  const t = (betrag ?? '').trim()
  if (!/^[+-]?\d+(\.\d+)?$/.test(t)) return '—'
  const negativ = t.startsWith('-')
  const [ganz, nach = ''] = t.replace(/^[+-]/, '').split('.')
  const gruppiert = ganz.replace(/^0+(?=\d)/, '').replace(/\B(?=(\d{3})+(?!\d))/g, '.')
  const cent = (nach + '00').slice(0, 2)
  const nurNull = /^0+$/.test(ganz) && /^0*$/.test(nach)
  return `${negativ && !nurNull ? '-' : ''}${gruppiert},${cent}\u00a0€`
}

/**
 * Zusatz zum Buchungssatz beim Verbuchen: Verrechnung der Vorsteuer (nur wenn `vorsteuer_betrag` ≠ 0, sonst null).
 * Positiv: Soll 1780 / Haben 1576; negativ (Gutschriften/Stornos überwiegen): Beine getauscht.
 */
export function vorsteuerBuchungssatz(vorsteuerBetrag: string | null | undefined): string | null {
  const v = vorzeichen(vorsteuerBetrag)
  if (v === 0) return null
  const betrag = formatEuro(ohneVorzeichen(vorsteuerBetrag as string))
  return v > 0
    ? `Zusätzlich: Soll 1780 (Verrechnungskonto Finanzamt) / Haben 1576 (Vorsteuer) = Vorsteuer ${betrag}.`
    : `Zusätzlich: Soll 1576 (Vorsteuer) / Haben 1780 (Verrechnungskonto Finanzamt) = Vorsteuer ${betrag} (Gutschriften/Stornos überwiegen, Beine getauscht).`
}

/** „Zahllast“ / „Erstattung" / „ausgeglichen“ nach Vorzeichen der Zahllast. */
export function zahllastArt(zahllast: string): 'Zahllast' | 'Erstattung' | 'ausgeglichen' {
  const v = vorzeichen(zahllast)
  return v > 0 ? 'Zahllast' : v < 0 ? 'Erstattung' : 'ausgeglichen'
}

/** Beschriftung des offenen Betrags: noch zu zahlen / Erstattung offen / nichts offen. */
export function offenerBetragText(offen: string): string {
  const v = vorzeichen(offen)
  if (v > 0) return `${formatEuro(offen)} noch zu zahlen`
  if (v < 0) return `${formatEuro(ohneVorzeichen(offen))} Erstattung offen`
  return 'ausgeglichen'
}

// ---------------------------------------------------------------------------
// Abstimmung (Status -> Farbe)
// ---------------------------------------------------------------------------

export const ABSTIMMUNG_STATUS_LABEL: Record<UStAbstimmungStatus, string> = {
  ok: 'In Ordnung',
  warnung: 'Warnung',
  fehler: 'Fehler',
}

/**
 * Reiner Hinweis statt „In Ordnung“: die Abstimmungen 7d und 7f haben Status 'ok', ihr Text beginnt aber mit „Hinweis:“
 * (7d: Vorsteuer evtl. nicht erfasst; 7f: Jahresausgleich der anteiligen Vorsteuer offen). Erkennung am Text-Präfix; andere Abstimmungen bleiben unberührt.
 */
export function istHinweisAbstimmung(ab: { status: string; text: string }): boolean {
  return ab.status === 'ok' && ab.text.trimStart().startsWith('Hinweis:')
}

/** Beschriftung des Status einer Abstimmung („Hinweis“ für reine Hinweise, sonst nach Status). */
export function abstimmungStatusLabel(ab: { status: string; text: string }): string {
  if (istHinweisAbstimmung(ab)) return 'Hinweis'
  return ABSTIMMUNG_STATUS_LABEL[ab.status as UStAbstimmungStatus] ?? ab.status
}

/** Tailwind-Klassen je Status (grün / gelb / rot); mit `text` wird ein reiner Hinweis (7d/7f) neutral-gelb gestrichelt dargestellt. */
export function abstimmungKlassen(status: UStAbstimmungStatus | string, text?: string): string {
  if (text !== undefined && istHinweisAbstimmung({ status, text })) {
    return 'border-dashed border-yellow-400 bg-yellow-50 text-yellow-900'
  }
  if (status === 'ok') return 'border-green-300 bg-green-50 text-green-900'
  if (status === 'warnung') return 'border-amber-300 bg-amber-50 text-amber-900'
  return 'border-red-300 bg-red-50 text-red-800'
}

/** Gibt es eine Abstimmung mit Status „fehler“? */
export function hatAbstimmungsfehler(abstimmungen: { status: string }[]): boolean {
  return abstimmungen.some(a => a.status === 'fehler')
}

// ---------------------------------------------------------------------------
// Voranmeldungen und Finanzamt-Zahlungen
// ---------------------------------------------------------------------------

export const VA_STATUS_LABEL: Record<string, string> = { verbucht: 'Verbucht', storniert: 'Storniert' }

export const ZAHLUNG_ART_LABEL: Record<string, string> = {
  zahlung: 'Zahlung ans Finanzamt',
  erstattung: 'Erstattung vom Finanzamt',
}

export const ZAHLUNG_STATUS_LABEL: Record<string, string> = { aktiv: 'Aktiv', storniert: 'Storniert' }

/** Verbuchte Voranmeldung mit offenem Betrag ≠ 0 (Auswahl im E-Banking). */
export function istOffeneVoranmeldung(va: Pick<UStVoranmeldung, 'status' | 'offener_betrag'>): boolean {
  return va.status === 'verbucht' && vorzeichen(va.offener_betrag) !== 0
}

/** Aktive Finanzamt-Zahlungen zu einem Voranmeldungszeitraum. */
export function zahlungenZumZeitraum(
  zahlungen: UStFinanzamtZahlung[], va: Pick<UStVoranmeldung, 'zeitraum_von' | 'zeitraum_bis'>,
): UStFinanzamtZahlung[] {
  return zahlungen.filter(z => z.zeitraum_von === va.zeitraum_von && z.zeitraum_bis === va.zeitraum_bis)
}

/**
 * Passt die Richtung eines Kontoumsatzes zum offenen Betrag? Bankausgang (Umsatz < 0) <-> Zahllast (offen > 0),
 * Bankeingang (Umsatz > 0) <-> Erstattung (offen < 0). Nur Bedienhilfe; das Backend prüft verbindlich
 * (inklusive Betrag <= offener Betrag).
 */
export function richtungPasst(umsatzBetrag: string, offenerBetrag: string): boolean {
  const u = vorzeichen(umsatzBetrag)
  const o = vorzeichen(offenerBetrag)
  return (u < 0 && o > 0) || (u > 0 && o < 0)
}

/** Richtungshinweis für die Finanzamt-Auswahl im E-Banking. */
export function richtungsHinweis(umsatzBetrag: string): string {
  const u = vorzeichen(umsatzBetrag)
  const basis = 'Bankausgang ↔ Zahllast, Bankeingang ↔ Erstattung; der Betrag darf den offenen Betrag nicht übersteigen.'
  if (u < 0) return `Dieser Umsatz ist ein Bankausgang: er passt zu einer Zahllast. ${basis}`
  if (u > 0) return `Dieser Umsatz ist ein Bankeingang: er passt zu einer Erstattung. ${basis}`
  return basis
}

/**
 * Die stornierte Voranmeldung desselben Zeitraums, die eine neue Verbuchung als Berichtigung (Kz 10) ersetzen
 * könnte: storniert, gleicher Zeitraum und noch von keiner anderen Voranmeldung ersetzt (`ersetzt_id`).
 */
export function ersetzbareVoranmeldung(
  liste: Pick<UStVoranmeldung, 'id' | 'status' | 'zeitraum_von' | 'zeitraum_bis' | 'ersetzt_id'>[],
  von: string, bis: string,
): string | null {
  const ersetzt = new Set(liste.map(v => v.ersetzt_id).filter((i): i is string => !!i))
  const treffer = liste.find(v =>
    v.status === 'storniert' && v.zeitraum_von === von && v.zeitraum_bis === bis && !ersetzt.has(v.id))
  return treffer?.id ?? null
}
