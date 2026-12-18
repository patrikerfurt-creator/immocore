import type {
  KautionAnlageart, KautionBewegung, KautionBewegungTyp, KautionPhase, KautionRateEingabe, KautionZahlstatus, MietKaution,
  MietKautionDetail,
} from '../../api/mietKaution'

/**
 * Reine Darstellungs- und Eingabe-Helfer der Mietkaution (Stufe 4f-8c). Keine Buchungslogik: Prüfungen, Buchungssätze,
 * Bestände und § 551-Warnungen rechnet ausschließlich das Backend. Hier stehen nur Texte, Formatierer, die
 * Verfügbarkeit der Aktionen nach Phase/Bestand (Spiegel der Backend-Regeln, das Backend lehnt Verstöße ohnehin ab)
 * und der Aufbau der Eingaben.
 */

// ---------------------------------------------------------------------------
// Texte
// ---------------------------------------------------------------------------

export const ANLAGEART_LABEL: Record<KautionAnlageart, string> = {
  bar_treuhand_sammel: 'Barkaution, Sammel-Treuhandkonto',
  bar_einzelkonto: 'Barkaution, Einzelkonto',
  sparbuch_verpfaendet: 'Verpfändetes Sparbuch',
  buergschaft: 'Bürgschaft',
  kautionsversicherung: 'Kautionsversicherung',
  sonstige: 'Sonstige',
}
export const ANLAGEARTEN = Object.keys(ANLAGEART_LABEL) as KautionAnlageart[]
/** Nur Barkautionen sind buchungsrelevant (Konto 1650); die übrigen Formen sind reine Stammdaten mit Status. */
export const BAR_ANLAGEARTEN: readonly KautionAnlageart[] = ['bar_treuhand_sammel', 'bar_einzelkonto']

export const PHASE_LABEL: Record<KautionPhase, string> = {
  laufend: 'Laufendes Mietverhältnis',
  abrechnung: 'Abrechnungsphase',
  abgeschlossen: 'Abgeschlossen',
}

export const ZAHLSTATUS_LABEL: Record<KautionZahlstatus, string> = {
  keine: 'noch nichts gezahlt',
  teilweise: 'teilweise gezahlt',
  vollstaendig: 'vollständig gezahlt',
  ueberzahlt: 'überzahlt',
}

export const BEWEGUNG_TYP_LABEL: Record<KautionBewegungTyp, string> = {
  eingang: 'Eingang',
  eroeffnung: 'Eröffnungsbestand',
  zins: 'Zinsgutschrift',
  verrechnung: 'Verrechnung/Einbehalt',
  rueckzahlung: 'Rückzahlung',
  storno: 'Storno',
}

/** Grauer Hinweis, solange der Schalter `MIET_KAUTION_AKTIV` aus ist (Lesen und Vorschau gehen, Buchen/Ändern nicht). */
export const SCHALTER_AUS_HINWEIS =
  'Die Mietkaution ist noch nicht freigegeben (Klärung mit Rechtsanwalt/Steuerberater ausstehend). Ansehen und Vorschau sind '
  + 'möglich, Buchen und Ändern nicht.'
/** Verrechnung bei steuerpflichtigem Vertrag, solange `MIET_KAUTION_VERRECHNUNG_UST_AKTIV` aus ist. */
export const UST_VERRECHNUNG_HINWEIS =
  'Verrechnung bei steuerpflichtigem Vertrag: Steuerberater-Abstimmung (SB2) ausstehend — noch nicht freigegeben.'
export const RATEN_HINWEIS =
  'Raten sind nicht mahnbar und werden nicht per SEPA eingezogen; die Rückstandsanzeige dient nur der Übersicht.'
export const STORNO_HINWEIS =
  'Das Storno einer Eingangsbewegung korrigiert eine Fehlbuchung oder Fehlzuordnung. Eine echte Rücküberweisung an den Mieter '
  + 'ist keine Stornierung, sondern eine Rückzahlung. Gebucht wird die Gegenbuchung zum Datum des Originals, frühestens heute; '
  + 'der Bestand darf dadurch zu keinem Datum negativ werden.'
export const VERRECHNUNG_HINWEIS =
  'Verrechnung nur in der Abrechnungsphase und nur gegen fällige offene Miet-Posten des Vertrags (Miete, Nebenkosten, Mahngebühren u. a.). '
  + 'Sie schließt die Kaution bei Bestand 0 nicht automatisch: danach die Phase bzw. eine Rückzahlung manuell veranlassen.'
export const ZINS_ABGESCHLOSSEN_HINWEIS = 'Zinsen für eine abgeschlossene Kaution sind nicht buchbar.'
export const LISTE_STICHTAG_HINWEIS =
  'Die Kautionsliste zu einem vergangenen Stichtag zeigt eine Stornierung erst ab dem Stornodatum (Gegenbuchung zum Datum des Originals, '
  + 'frühestens am Tag des Stornos); der Bestand früherer Stichtage kann daher vom heutigen Stand abweichen.'
export const PHASE_HINWEIS_VERRECHNUNG =
  'Verrechnung, Rückzahlung und Abschluss laufen über die Abrechnungsphase; der Abschluss ist endgültig (nur bei Bestand 0).'

// ---------------------------------------------------------------------------
// Fehlertexte
// ---------------------------------------------------------------------------

/** Backend meldet den ausgeschalteten Schalter `MIET_KAUTION_AKTIV` (409). */
export function istSchalterAusFehler(text: string | null | undefined): boolean {
  return !!text && /MIET_KAUTION_AKTIV|noch nicht freigegeben/i.test(text) && !istUstSperreFehler(text)
}

/** Backend meldet die ausstehende Steuerberater-Abstimmung der Verrechnung (409, SB2). */
export function istUstSperreFehler(text: string | null | undefined): boolean {
  return !!text && /SB2|MIET_KAUTION_VERRECHNUNG_UST_AKTIV/.test(text)
}

/** Backend meldet eine veraltete Vorschau (409): neu erstellen. */
export function istVeralteteVorschau(text: string | null | undefined): boolean {
  return !!text && /veraltet/i.test(text)
}

/** Antwortstatus eines axios-Fehlers. */
export function fehlerStatus(e: unknown): number | undefined {
  return (e as { response?: { status?: number } })?.response?.status
}

/**
 * Lesbarer Text zu einem Fehler der Kaution-API: der Backend-Text (400/409) bleibt erhalten; zusätzlich ein Hinweis für die
 * drei bekannten 409-Fälle (Schalter aus, Steuerberater-Abstimmung, veraltete Vorschau).
 */
export function kautionFehlertext(text: string, status?: number): string {
  if (status === 409 && istSchalterAusFehler(text)) return `Noch nicht freigegeben: ${text}`
  if (status === 409 && istUstSperreFehler(text)) return `Noch nicht freigegeben (Steuerberater-Abstimmung SB2 ausstehend): ${text}`
  if (status === 409 && istVeralteteVorschau(text)) return `${text}\nBitte die Vorschau erneut erstellen.`
  return text
}

// ---------------------------------------------------------------------------
// Formatierer
// ---------------------------------------------------------------------------

export const kautionEuro = (v: string | number | null | undefined) =>
  Number(v ?? 0).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })

/** ISO-Datum/Zeitstempel -> "TT.MM.JJJJ" (ohne Zeitzonen-Effekte); leer -> "—". */
export function kautionDatum(s: string | null | undefined): string {
  if (!s) return '—'
  const [j, m, t] = s.slice(0, 10).split('-')
  return j && m && t ? `${t}.${m}.${j}` : s
}

/** Heute als ISO-Datum (lokale Zeit, nicht UTC). */
export function heuteIso(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

/** Betrag aus Eingabe ("1.428,50" / "1428.5") -> "1428.50"; null bei ungültig oder <= 0. */
export function kautionBetragEingabe(eingabe: string): string | null {
  const t = eingabe.trim().replace(/\s/g, '')
  if (!t) return null
  const norm = t.includes(',') ? t.replace(/\./g, '').replace(',', '.') : t
  if (!/^\d+(\.\d{1,2})?$/.test(norm)) return null
  const n = Number(norm)
  return n > 0 ? n.toFixed(2) : null
}

/** Backend-Dezimal ("1234.50") -> Eingabetext ("1234,50"). */
export function betragZuEingabe(wert: string | number | null | undefined): string {
  return wert === null || wert === undefined ? '' : String(wert).replace('.', ',')
}

/** Vorzeichenbehafteter Betrag einer Bewegung: "+500,00 €" / "−800,00 €". */
export function bewegungsBetragText(betrag: string): string {
  const n = Number(betrag)
  const text = kautionEuro(Math.abs(n))
  return n < 0 ? `−${text}` : `+${text}`
}

// ---------------------------------------------------------------------------
// Konten
// ---------------------------------------------------------------------------

/** Geldkonten für Kautionsbuchungen (Positivliste wie im Backend): Bank-Sachkonten 18xxx und Kasse 16000. */
export function istKautionsGeldkonto(kontonummer: string): boolean {
  return kontonummer === '16000' || /^18\d{3}$/.test(kontonummer)
}

/** Vorbelegung des Bank-Sachkontos: das Anlagekonto der Kaution, sonst das einzige Geldkonto, sonst leer. */
export function vorbelegtesGeldkonto<T extends { id: string; kontonummer: string }>(
  konten: T[], anlageKontonummer: string | null | undefined,
): string {
  const anlage = anlageKontonummer ? konten.find(k => k.kontonummer === anlageKontonummer) : undefined
  if (anlage) return anlage.id
  return konten.length === 1 ? konten[0].id : ''
}

// ---------------------------------------------------------------------------
// Bewegungen, Raten
// ---------------------------------------------------------------------------

/** Aktive Bewegung: kein Storno-Eintrag und nicht storniert. */
export function bewegungAktiv(b: Pick<KautionBewegung, 'typ' | 'storniert_am'>): boolean {
  return b.typ !== 'storno' && !b.storniert_am
}

export function hatAktiveBewegung(k: Pick<MietKautionDetail, 'bewegungen'>, typen: KautionBewegungTyp[]): boolean {
  return k.bewegungen.some(b => bewegungAktiv(b) && typen.includes(b.typ))
}

export type RateStatus = 'bezahlt' | 'teilweise' | 'offen'

export interface RateAnzeige {
  id: string
  nr: number
  faellig_am: string
  betrag: string
  status: RateStatus
  /** Fällig (Fälligkeit <= heute) und nicht vollständig gedeckt. */
  rueckstaendig: boolean
}

/**
 * Raten mit Deckung durch den Bestand (älteste zuerst) und Rückstandsmarke. Nur Anzeige: die Rate ist nicht mahnbar.
 * Gleiche Formel wie die Kautionsliste des Backends: Rückstand = max(0, Summe der fälligen Raten − Bestand).
 */
export function rateAnzeigen(
  raten: Array<{ id: string; nr: number; faellig_am: string; betrag: string }>, bestand: string | number, heute: string,
): { zeilen: RateAnzeige[]; rueckstand: number } {
  let rest = Number(bestand)
  let faellig = 0
  const zeilen = [...raten].sort((a, b) => a.nr - b.nr).map(r => {
    const betrag = Number(r.betrag)
    const gedeckt = Math.min(Math.max(rest, 0), betrag)
    rest -= gedeckt
    const status: RateStatus = gedeckt >= betrag - 0.005 ? 'bezahlt' : gedeckt > 0.005 ? 'teilweise' : 'offen'
    const istFaellig = r.faellig_am <= heute
    if (istFaellig) faellig += betrag
    return { ...r, status, rueckstaendig: istFaellig && status !== 'bezahlt' }
  })
  const rueckstand = Math.max(0, Math.round((faellig - Number(bestand)) * 100) / 100)
  return { zeilen, rueckstand }
}

export interface RateZeile {
  key: string
  faellig_am: string
  betrag: string
}

let rateZaehler = 0
export function neueRateZeile(faellig_am = '', betrag = ''): RateZeile {
  rateZaehler += 1
  return { key: `rate-${rateZaehler}`, faellig_am, betrag }
}

/**
 * Raten-Eingabe -> Payload. Komplett leere Zeilen entfallen; halb ausgefüllte oder ungültige Zeilen ergeben einen Fehlertext
 * (das Backend prüft zusätzlich die Summe gegen den Soll-Betrag).
 */
export function ratenPayload(zeilen: RateZeile[]): { raten: KautionRateEingabe[]; fehler: string[] } {
  const raten: KautionRateEingabe[] = []
  const fehler: string[] = []
  zeilen.forEach((z, i) => {
    if (!z.faellig_am && !z.betrag.trim()) return
    const betrag = kautionBetragEingabe(z.betrag)
    if (!z.faellig_am) fehler.push(`Rate ${i + 1}: Fälligkeitsdatum fehlt.`)
    else if (betrag === null) fehler.push(`Rate ${i + 1}: kein gültiger Betrag.`)
    else raten.push({ faellig_am: z.faellig_am, betrag })
  })
  return { raten, fehler }
}

export function ratenSumme(zeilen: RateZeile[]): number {
  return zeilen.reduce((s, z) => s + Number(kautionBetragEingabe(z.betrag) ?? 0), 0)
}

// ---------------------------------------------------------------------------
// Aktionen nach Phase/Bestand
// ---------------------------------------------------------------------------

export interface Aktionsstatus {
  erlaubt: boolean
  /** Warum nicht (Tooltip/Hinweis). */
  grund?: string
}

export interface KautionAktionen {
  eingang: Aktionsstatus
  eroeffnung: Aktionsstatus
  zins: Aktionsstatus
  rueckzahlung: Aktionsstatus
  verrechnung: Aktionsstatus
  zurAbrechnung: Aktionsstatus
  zurueckLaufend: Aktionsstatus
  abschliessen: Aktionsstatus
}

const ja: Aktionsstatus = { erlaubt: true }
const nein = (grund: string): Aktionsstatus => ({ erlaubt: false, grund })

/** Hat die Kaution ein Anlagekonto (Bank-Sachkonto oder IBAN)? Voraussetzung für Zinsen. */
export function hatAnlagekonto(k: Pick<MietKaution, 'anlage_bank_sachkonto_id' | 'anlage_iban'>): boolean {
  return !!k.anlage_bank_sachkonto_id || !!k.anlage_iban.trim()
}

/**
 * Welche Aktionen sind je Phase und Bestand sinnvoll? Spiegel der Backend-Regeln (das Backend entscheidet verbindlich);
 * der Schalter `MIET_KAUTION_AKTIV` ist hier NICHT enthalten (siehe `kaution_aktiv` des Details: Vorschau geht, Buchen nicht).
 * `steuerpflichtigerVertrag`: Mieterkonto mit USt-Option (Verrechnung gesperrt, solange SB2 aussteht).
 */
export function kautionAktionen(k: MietKautionDetail, steuerpflichtigerVertrag = false): KautionAktionen {
  const bestand = Number(k.bestand)
  const offen = Number(k.offen)
  const bar = BAR_ANLAGEARTEN.includes(k.anlageart)
  const laufend = k.phase === 'laufend'
  const abgeschlossen = k.phase === 'abgeschlossen'
  const nurLaufend = (text: string) => (laufend ? null : nein(`${text} nur im laufenden Mietverhältnis.`))

  const eingang = nurLaufend('Ein Kautionseingang ist') ?? (offen > 0 ? ja : nein('Die Kaution ist bereits vollständig gezahlt.'))
  const eroeffnung = nurLaufend('Der Eröffnungsbestand ist')
    ?? (hatAktiveBewegung(k, ['eroeffnung']) ? nein('Es existiert bereits ein Eröffnungsbestand (zum Ändern zuerst stornieren).') : null)
    ?? (offen > 0 ? ja : nein('Die Kaution ist bereits vollständig gezahlt.'))
  const zins = (abgeschlossen ? nein(ZINS_ABGESCHLOSSEN_HINWEIS) : null)
    ?? (bar && hatAnlagekonto(k) ? ja : nein('Zinsen gibt es nur bei einer Barkaution mit Anlagekonto (Bank-Sachkonto oder IBAN).'))
  const rueckzahlung = (abgeschlossen ? nein('Die Kaution ist abgeschlossen.') : null)
    ?? (bestand > 0 ? ja : nein('Kein Bestand zur Rückzahlung.'))
  const verrechnung = (k.phase !== 'abrechnung' ? nein('Verrechnung nur in der Abrechnungsphase (zuerst die Phase wechseln).') : null)
    ?? (bestand > 0 ? null : nein('Kein Bestand zur Verrechnung.'))
    ?? (steuerpflichtigerVertrag && !k.verrechnung_ust_aktiv ? nein(UST_VERRECHNUNG_HINWEIS) : ja)

  return {
    eingang, eroeffnung, zins, rueckzahlung, verrechnung,
    zurAbrechnung: laufend ? ja : nein('Nur aus dem laufenden Mietverhältnis.'),
    zurueckLaufend: k.phase !== 'abrechnung' ? nein('Nur aus der Abrechnungsphase.')
      : hatAktiveBewegung(k, ['verrechnung', 'rueckzahlung'])
        ? nein('Es gibt eine aktive Verrechnung oder Rückzahlung (zuerst stornieren).') : ja,
    abschliessen: k.phase !== 'abrechnung' ? nein('Nur aus der Abrechnungsphase.')
      : bestand !== 0 ? nein(`Abschluss erst bei Bestand 0 (aktuell ${kautionEuro(bestand)}): Rückzahlung bzw. Verrechnung zuerst.`) : ja,
  }
}

/** Stornierbar? Nicht der Storno-Eintrag selbst und nicht, wenn schon storniert. */
export function bewegungStornierbar(b: Pick<KautionBewegung, 'typ' | 'storniert_am'>): boolean {
  return bewegungAktiv(b)
}

// ---------------------------------------------------------------------------
// E-Banking (Buchungsart „Mietkaution“)
// ---------------------------------------------------------------------------

export type KautionEBankingArt = 'eingang' | 'split' | 'zins' | 'zins_verteilung' | 'rueckzahlung'

export const EBANKING_ART_LABEL: Record<KautionEBankingArt, string> = {
  eingang: 'Kautionseingang',
  split: 'Aufteilung Kaution + Miete',
  zins: 'Zinsgutschrift (ein Vertrag)',
  zins_verteilung: 'Sammelzins verteilen (mehrere Verträge)',
  rueckzahlung: 'Rückzahlung an den Mieter',
}

/** Arten je Richtung des Kontoumsatzes: Eingang (Betrag > 0) bzw. Ausgang (Betrag < 0). */
export function ebankingArten(betrag: string | number): KautionEBankingArt[] {
  return Number(betrag) < 0 ? ['rueckzahlung'] : ['eingang', 'split', 'zins', 'zins_verteilung']
}

/** Arten, die genau einen Vertrag brauchen (Pflichtauswahl); die Sammelverteilung wählt optional mehrere. */
export function artBrauchtVertrag(art: KautionEBankingArt): boolean {
  return art !== 'zins_verteilung'
}

/** Aufbau des Verbuchen-Bodys (`buchungs_typ: 'mietkaution'`); Vorschau-Hash und Bestätigung werden mitgegeben. */
export interface EBankingKautionBody {
  buchungs_typ: 'mietkaution'
  art: KautionEBankingArt
  mietvertrag_id?: string
  kaution_betrag?: string
  kapest_info?: string
  zinszeitraum_von?: string
  zinszeitraum_bis?: string
  kaution_ids?: string[]
  vorschau_hash?: string
  bestaetigt?: boolean
  notiz?: string
}

/** Gültiger Kautionszustand für die Anzeige der Vorschau: Alle Pflichtangaben vorhanden? Liefert fehlende Angaben als Text. */
export function ebankingFehlend(e: {
  art: KautionEBankingArt; mietvertragId: string; kautionBetrag: string; zinsVon: string; zinsBis: string
}): string[] {
  const f: string[] = []
  if (artBrauchtVertrag(e.art) && !e.mietvertragId) f.push('Bitte den Mietvertrag wählen (Pflichtauswahl).')
  if (e.art === 'split' && kautionBetragEingabe(e.kautionBetrag) === null) f.push('Bitte den Kautionsanteil angeben (Betrag größer 0).')
  if (e.art === 'zins_verteilung') {
    if (!e.zinsVon || !e.zinsBis) f.push('Bitte den Zinszeitraum (von/bis) angeben.')
    else if (e.zinsBis < e.zinsVon) f.push('Der Zinszeitraum ist ungültig (Ende vor Beginn).')
  }
  return f
}

/**
 * Body für `POST /e-banking/bank-buchungen/<id>/verbuchen/` mit `buchungs_typ: 'mietkaution'`. Es gehen nur die Felder der jeweiligen
 * Art mit; der Hash der aktuellen Vorschau ist immer dabei, `bestaetigt` nur bei Pflichtbestätigung (Sammelzins-Verteilung).
 */
export function baueEBankingKautionBody(e: {
  art: KautionEBankingArt
  mietvertragId: string
  kautionBetrag: string
  kapestInfo: string
  zinsVon: string
  zinsBis: string
  kautionIds: string[]
  vorschauHash: string
  bestaetigt: boolean
}): EBankingKautionBody {
  const body: EBankingKautionBody = { buchungs_typ: 'mietkaution', art: e.art, vorschau_hash: e.vorschauHash }
  if (artBrauchtVertrag(e.art)) body.mietvertrag_id = e.mietvertragId
  if (e.art === 'split') body.kaution_betrag = kautionBetragEingabe(e.kautionBetrag) ?? undefined
  if (e.art === 'zins' || e.art === 'zins_verteilung') body.kapest_info = e.kapestInfo.trim()
  if (e.art === 'zins_verteilung') {
    body.zinszeitraum_von = e.zinsVon
    body.zinszeitraum_bis = e.zinsBis
    if (e.kautionIds.length > 0) body.kaution_ids = [...e.kautionIds].sort()
    body.bestaetigt = e.bestaetigt
  }
  return body
}
