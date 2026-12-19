import type {
  AutobuchungEntscheid, AutobuchungLaufAntwort, AutobuchungModus, AutobuchungPlan, AutobuchungStatus, AutobuchungZaehler, EntscheidErgebnis,
  EntscheidFilter, GeprueftSammelAntwort, PlanSollstellung, ProbelaufQuote, ScharfVoraussetzung,
} from '../../api/mietAutobuchung'
import { fehlerStatus, kautionDatum, kautionEuro } from './mietKaution'

/**
 * Reine Darstellungs- und Eingabe-Helfer der Auto-Buchung Mieter (Stufe 4f-9c). KEINE Fachlogik: Kriterien, Grundcodes, Quote,
 * Voraussetzungen der Scharfschaltung und alle Buchungen rechnet ausschließlich das Backend. Hier stehen nur Texte, Formatierer,
 * die Verfügbarkeit der Bedienelemente (Spiegel der Backend-Regeln; das Backend lehnt Verstöße ohnehin ab) und der Aufbau der Eingaben.
 */

export { fehlerStatus }
export const autoEuro = kautionEuro
export const autoDatum = kautionDatum

export const AUTOBUCHUNG_PFAD = '/buchhaltung/auto-buchung-mieter'

// ---------------------------------------------------------------------------
// Texte
// ---------------------------------------------------------------------------

export const MODUS_LABEL: Record<AutobuchungModus, string> = {
  aus: 'Aus',
  probelauf: 'Probelauf',
  scharf: 'Scharf',
}

export const MODUS_BESCHREIBUNG: Record<AutobuchungModus, string> = {
  aus: 'Die Auto-Buchung ist für dieses Objekt ausgeschaltet; Zahlungen werden wie bisher von Hand gebucht.',
  probelauf: 'Es wird nichts gebucht. Die Automatik berechnet nur, was sie buchen würde, und vergleicht es mit Ihren manuellen Buchungen.',
  scharf: 'Eindeutige Mieterzahlungen werden automatisch gebucht. Bitte die Prüfliste regelmäßig durchsehen; jede Buchung lässt sich rückgängig machen.',
}

export const ERGEBNIS_LABEL: Record<EntscheidErgebnis, string> = {
  wuerde_buchen: 'Würde buchen (Probelauf)',
  gebucht: 'Automatisch gebucht',
  abgelehnt: 'Abgelehnt (bleibt Vorschlag)',
  fehler: 'Fehler (nichts gebucht)',
  rueckgaengig: 'Rückgängig gemacht',
}

export const ERGEBNIS_KLASSE: Record<EntscheidErgebnis, string> = {
  wuerde_buchen: 'bg-blue-100 text-blue-800',
  gebucht: 'bg-green-100 text-green-800',
  abgelehnt: 'bg-gray-100 text-gray-700',
  fehler: 'bg-red-100 text-red-800',
  rueckgaengig: 'bg-orange-100 text-orange-800',
}

export const ABGLEICH_LABEL: Record<string, string> = {
  gleich: 'Manuelle Buchung entspricht dem Plan',
  anderes_konto: 'Manuell auf ein anderes Konto gebucht',
  anderer_betrag: 'Manuelle Tilgung weicht vom Plan ab',
  nicht_gebucht: 'Noch nicht manuell gebucht',
}

export const ZAHLUNG_STATUS_LABEL: Record<string, string> = {
  aktiv: 'Zahlung aktiv',
  storniert: 'Zahlung storniert',
  zurueckgegeben: 'Zahlung zurückgegeben (Rücklastschrift)',
}

export const SIGNAL_LABEL: Record<string, string> = {
  iban: 'IBAN',
  iban_mandat: 'IBAN (SEPA-Mandat)',
  betrag_einzel: 'Betrag = eine Sollstellung',
  betrag_summe_faellig: 'Betrag = Summe der fälligen Sollstellungen',
  opos_nr: 'OPOS-Nummer im Verwendungszweck',
  vertragsnummer: 'Vertragsnummer im Verwendungszweck',
  kaution_stichwort: 'Kaution-Stichwort',
}

export const GLOBAL_AUS_TITEL = 'Auf dieser Instanz deaktiviert'
export const RUECKGAENGIG_WARNUNG =
  'Der Umsatz wird danach nie wieder automatisch gebucht (dauerhafte Sperre). Die Mietzahlung wird storniert; der Umsatz steht '
  + 'wieder als Vorschlag im E-Banking und muss von Hand gebucht werden.'
export const UMBUCHEN_HINWEIS =
  'Die automatische Buchung wird storniert und der Betrag in einer Transaktion dem gewählten Mieterkonto nach dessen '
  + 'Tilgungsreihenfolge zugeordnet. Eine Vorschau der Tilgung gibt es hier nicht: das Ergebnis sehen Sie anschließend am Mieterkonto. '
  + 'Der Umsatz wird danach nie wieder automatisch gebucht.'
export const EINSCHALTEN_BESTAETIGUNG =
  'Ich bestätige: Der Probelauf schreibt nur Protokoll und Entscheide, er bucht nichts. Gezählt werden nur Umsätze, die ab jetzt importiert werden.'
export const SCHARF_BESTAETIGUNG =
  'Ich bestätige: Ab sofort bucht die Automatik eindeutige Mieterzahlungen dieses Objekts selbstständig. Jede Buchung ist ein '
  + 'echter Buchungssatz (wie die manuelle Buchung im E-Banking). Ich prüfe die Prüfliste regelmäßig; Fehlbuchungen mache ich über '
  + '„Rückgängig“ (Storno) rückgängig, der Umsatz wird danach nie wieder automatisch gebucht.'
export const SCHARF_NUR_SUPERUSER = 'Die Scharfschaltung ist nur Superusern vorbehalten.'
export const ERLEDIGT_HINWEIS =
  'Dieser Umsatz wurde bereits bearbeitet (rückgängig gemacht, umgebucht oder die Zahlung ist nicht mehr aktiv). Die Liste wurde neu geladen.'
export const AUSSCHLUSS_GRUND_PFLICHT = 'Bitte den Grund für den Ausschluss von der Auto-Buchung angeben.'
export const AUSSCHLUSS_HINWEIS =
  'Zahlungen dieses Vertrags werden nie automatisch gebucht, auch nicht im Probelauf als „würde buchen“. Sie bleiben ein Vorschlag im E-Banking.'

// ---------------------------------------------------------------------------
// Statusbanner und Steuer-Schalter
// ---------------------------------------------------------------------------

export type BannerZustand = 'global_aus' | 'kein_mietobjekt' | 'modus_aus' | 'probelauf' | 'scharf'
export type BannerTon = 'rot' | 'grau' | 'blau' | 'gruen'

export interface Banner {
  zustand: BannerZustand
  ton: BannerTon
  titel: string
  text: string
}

export const BANNER_KLASSE: Record<BannerTon, string> = {
  rot: 'bg-red-50 border-red-300 text-red-900',
  grau: 'bg-gray-100 border-gray-200 text-gray-700',
  blau: 'bg-blue-50 border-blue-200 text-blue-900',
  gruen: 'bg-green-50 border-green-300 text-green-900',
}

/**
 * Statusbanner der Karte. Der globale Schalter hat Vorrang: ist er aus, läuft nichts (auch nicht im Probelauf), egal welcher Modus
 * am Objekt steht.
 */
export function statusBanner(s: Pick<AutobuchungStatus, 'global_aktiv' | 'modus' | 'moeglich'>): Banner {
  if (!s.moeglich) {
    return {
      zustand: 'kein_mietobjekt', ton: 'grau', titel: 'Nicht verfügbar',
      text: 'Die Auto-Buchung Mieter gibt es nur für Zinshaus- und SEV-Objekte.',
    }
  }
  if (!s.global_aktiv) {
    const modusText = s.modus === 'aus' ? '' : ` Der eingestellte Modus „${MODUS_LABEL[s.modus]}“ hat deshalb keine Wirkung.`
    return {
      zustand: 'global_aus', ton: 'rot', titel: GLOBAL_AUS_TITEL,
      text: 'Der globale Schalter MIET_AUTOBUCHUNG_AKTIV ist ausgeschaltet: Es läuft keine Auto-Buchung, auch kein Probelauf, '
        + `und es wird nichts automatisch gebucht. Das schaltet der Betreiber der Instanz ein.${modusText}`,
    }
  }
  const ton: BannerTon = s.modus === 'scharf' ? 'gruen' : s.modus === 'probelauf' ? 'blau' : 'grau'
  const zustand: BannerZustand = s.modus === 'scharf' ? 'scharf' : s.modus === 'probelauf' ? 'probelauf' : 'modus_aus'
  return { zustand, ton, titel: `Modus: ${MODUS_LABEL[s.modus]}`, text: MODUS_BESCHREIBUNG[s.modus] }
}

/** Status des Steuer-Schalters `MIET_AUTOBUCHUNG_UST_AKTIV` (steuerpflichtige Verträge). */
export function steuerSchalterText(ustAktiv: boolean): string {
  return ustAktiv
    ? 'Steuerpflichtige Verträge (USt-Option) werden einbezogen (Steuer-Schalter MIET_AUTOBUCHUNG_UST_AKTIV ist an).'
    : 'Steuerpflichtige Verträge (USt-Option) bleiben immer ein Vorschlag und werden nie automatisch gebucht '
      + '(Steuer-Schalter MIET_AUTOBUCHUNG_UST_AKTIV ist aus).'
}

// ---------------------------------------------------------------------------
// Moduswechsel
// ---------------------------------------------------------------------------

/** direkt = ohne Bestätigung; einschalten = aus -> Probelauf (Bestätigung + Begründung); scharf = Dialog mit Checkliste. */
export type WechselArt = 'direkt' | 'einschalten' | 'scharf'

export interface Wechsel {
  ziel: AutobuchungModus
  art: WechselArt
  erlaubt: boolean
  /** Begründung, wenn nicht erlaubt. */
  grund?: string
  label: string
}

const DEAKTIVIERT_GRUND = 'Auf dieser Instanz deaktiviert (globaler Schalter MIET_AUTOBUCHUNG_AKTIV aus).'

/**
 * Regeln des Moduswechsels (Spiegel von `wechsle_modus`): Abschalten und Rückstufen jederzeit ohne Bestätigung; aus -> Probelauf
 * verlangt Bestätigung und Begründung; Scharfschaltung nur aus dem Probelauf und nur mit Dialog. Probelauf/Scharf brauchen den
 * globalen Schalter.
 */
export function moduswechsel(s: Pick<AutobuchungStatus, 'modus' | 'global_aktiv'>, ziel: AutobuchungModus): Wechsel {
  if (ziel === s.modus) return { ziel, art: 'direkt', erlaubt: false, grund: 'Dieser Modus ist bereits eingestellt.', label: MODUS_LABEL[ziel] }
  if (ziel === 'aus') return { ziel, art: 'direkt', erlaubt: true, label: 'Ausschalten' }
  if (ziel === 'probelauf') {
    const art: WechselArt = s.modus === 'aus' ? 'einschalten' : 'direkt'
    const label = s.modus === 'aus' ? 'Probelauf einschalten…' : 'Zurück in den Probelauf'
    if (!s.global_aktiv) return { ziel, art, erlaubt: false, grund: DEAKTIVIERT_GRUND, label }
    return { ziel, art, erlaubt: true, label }
  }
  const label = 'Scharf schalten…'
  if (s.modus !== 'probelauf') {
    return { ziel, art: 'scharf', erlaubt: false, label, grund: 'Die Scharfschaltung geht nur aus dem Probelauf: zuerst den Probelauf einschalten und auswerten.' }
  }
  if (!s.global_aktiv) return { ziel, art: 'scharf', erlaubt: false, grund: DEAKTIVIERT_GRUND, label }
  return { ziel, art: 'scharf', erlaubt: true, label }
}

/** Alle anderen Modi als Wechselziele (Reihenfolge: aus, probelauf, scharf). */
export function moeglicheWechsel(s: Pick<AutobuchungStatus, 'modus' | 'global_aktiv'>): Wechsel[] {
  return (['aus', 'probelauf', 'scharf'] as AutobuchungModus[]).filter(m => m !== s.modus).map(m => moduswechsel(s, m))
}

/** Nutzer ist Superuser? Das Backend liefert die Voraussetzung `superuser` nur für den angemeldeten Nutzer. */
export function istSuperuser(s: Pick<AutobuchungStatus, 'scharf_voraussetzungen'>): boolean {
  return s.scharf_voraussetzungen.find(v => v.code === 'superuser')?.ok === true
}

/** Eingabe des Ausnahme-Bereichs im Scharf-Dialog (Checkbox + Begründung der Ausnahme). */
export interface AusnahmeEingabe {
  gewaehlt: boolean
  begruendung: string
}

export interface ScharfFreigabe {
  offen: ScharfVoraussetzung[]
  /** Offene Voraussetzungen, die nicht per Ausnahme übersteuerbar sind (Quote, Superuser, Schalter, Modus). */
  blocker: ScharfVoraussetzung[]
  nichtSuperuser: boolean
  /** Scharfschaltung ist nur per Ausnahme möglich (Backend: `scharf_mit_ausnahme_moeglich`, nicht `scharf_verfuegbar`). */
  ausnahmeNoetig: boolean
  /** Ausnahme gewählt, nötig und mit gültiger Begründung (mind. 10 Zeichen nach strip). */
  ausnahmeGueltig: boolean
  /** Der Request enthält `ausnahme_begruendung` nur, wenn die Ausnahme gewählt UND tatsächlich nötig ist. */
  sendeAusnahme: boolean
  kannSchalten: boolean
  /** Warum der Bestätigen-Knopf gesperrt ist (null = frei). */
  sperrgrund: string | null
}

/** Mindestlänge der Begründung der Ausnahme (nach strip), wie im Backend. */
export const AUSNAHME_MIN_ZEICHEN = 10
export const AUSNAHME_CHECKBOX_TEXT = 'Ich überspringe die Mindest-Lauf-/Mengenhürden'
export const AUSNAHME_WARNUNG =
  'Die Scharfschaltung wirkt sofort: Ab jetzt laufen die Buchungen automatisch, obwohl der Probelauf die Mindest-Lauf-/Mengenhürden '
  + '(Dauer, Anzahl Vergleiche, Kalendermonate, Spanne) noch nicht erreicht hat. Der Vorgang wird im Einstellungsprotokoll als '
  + 'Ausnahme festgehalten. Die Quote muss trotzdem 100 % betragen; sie lässt sich nicht übersteuern.'
export const AUSNAHME_UEBERSPRINGBAR = 'per Ausnahme überspringbar'
export const AUSNAHME_BLOCKER = 'Blocker – nicht übersteuerbar'
export const AUSNAHME_NUR_SUPERUSER_HINWEIS = 'Eine Ausnahme steht nur Superusern offen.'

/** Länge der Begründung der Ausnahme nach strip (Zähler im Dialog). */
export function ausnahmeLaenge(begruendung: string): number {
  return begruendung.trim().length
}

export function ausnahmeBegruendungGueltig(begruendung: string): boolean {
  return ausnahmeLaenge(begruendung) >= AUSNAHME_MIN_ZEICHEN
}

/**
 * Darf die Scharfschaltung abgeschickt werden? Voraussetzungen (Backend), Superuser, Bestätigung und Begründung. Sind die
 * Mindest-Lauf-/Mengenhürden die einzigen offenen Punkte (Backend: `scharf_mit_ausnahme_moeglich`), genügt alternativ die Ausnahme
 * mit eigener Begründung. Die Quote von 100 % und Superuser/Schalter bleiben immer Pflicht.
 */
export function scharfFreigabe(
  s: Pick<AutobuchungStatus, 'scharf_voraussetzungen' | 'scharf_verfuegbar'> & Partial<Pick<AutobuchungStatus, 'scharf_mit_ausnahme_moeglich'>>,
  bestaetigt: boolean, begruendung: string, ausnahme: AusnahmeEingabe = { gewaehlt: false, begruendung: '' },
): ScharfFreigabe {
  const offen = s.scharf_voraussetzungen.filter(v => !v.ok)
  const blocker = offen.filter(v => v.ausnahme_moeglich !== true)
  const nichtSuperuser = s.scharf_voraussetzungen.some(v => v.code === 'superuser' && !v.ok)
  const ausnahmeNoetig = !nichtSuperuser && !s.scharf_verfuegbar && s.scharf_mit_ausnahme_moeglich === true
    && offen.length > 0 && blocker.length === 0
  const ausnahmeGueltig = ausnahmeNoetig && ausnahme.gewaehlt && ausnahmeBegruendungGueltig(ausnahme.begruendung)
  const sendeAusnahme = ausnahmeNoetig && ausnahme.gewaehlt
  let sperrgrund: string | null = null
  if (nichtSuperuser) sperrgrund = SCHARF_NUR_SUPERUSER
  else if (!ausnahmeNoetig && offen.length > 0) sperrgrund = `${offen.length === 1 ? 'Eine Voraussetzung ist' : `${offen.length} Voraussetzungen sind`} noch nicht erfüllt (siehe Checkliste).`
  else if (!ausnahmeNoetig && !s.scharf_verfuegbar) sperrgrund = 'Die Voraussetzungen der Scharfschaltung sind nicht erfüllt.'
  else if (!bestaetigt) sperrgrund = 'Bitte die Bestätigung ankreuzen.'
  else if (!begruendung.trim()) sperrgrund = 'Bitte eine Begründung eingeben.'
  else if (ausnahmeNoetig && !ausnahme.gewaehlt) {
    sperrgrund = `${offen.length === 1 ? 'Eine Voraussetzung ist' : `${offen.length} Voraussetzungen sind`} noch nicht erfüllt: abwarten oder die Ausnahme beantragen.`
  } else if (ausnahmeNoetig && !ausnahmeGueltig) sperrgrund = `Bitte die Ausnahme begründen (mind. ${AUSNAHME_MIN_ZEICHEN} Zeichen).`
  return { offen, blocker, nichtSuperuser, ausnahmeNoetig, ausnahmeGueltig, sendeAusnahme, kannSchalten: sperrgrund === null, sperrgrund }
}

/** Probelauf einschalten (aus -> probelauf): Bestätigung und Begründung sind Pflicht. */
export function einschaltFreigabe(bestaetigt: boolean, begruendung: string): { kannSchalten: boolean; sperrgrund: string | null } {
  if (!bestaetigt) return { kannSchalten: false, sperrgrund: 'Bitte die Bestätigung ankreuzen.' }
  if (!begruendung.trim()) return { kannSchalten: false, sperrgrund: 'Bitte eine Begründung eingeben.' }
  return { kannSchalten: true, sperrgrund: null }
}

// ---------------------------------------------------------------------------
// Probelauf-Quote
// ---------------------------------------------------------------------------

/** "100,0 %" bzw. "noch keine Vergleiche". */
export function quoteProzentText(q: Pick<ProbelaufQuote, 'quote_prozent'>): string {
  return q.quote_prozent === null || q.quote_prozent === undefined ? 'noch keine Vergleiche' : `${String(q.quote_prozent).replace('.', ',')} %`
}

export interface QuoteZeile {
  label: string
  wert: string
  testid: string
  /** Abweichung hervorheben. */
  schlecht?: boolean
}

export function quoteZeilen(q: ProbelaufQuote): QuoteZeile[] {
  return [
    { label: 'Quote', wert: quoteProzentText(q), testid: 'autobuchung-quote-prozent', schlecht: q.abweichungen > 0 },
    { label: 'Verglichen', wert: `${q.bewertet} (gleich: ${q.gleich}, Abweichungen: ${q.abweichungen})`, testid: 'autobuchung-quote-verglichen' },
    { label: 'Mindestens erforderlich', wert: `${q.mindestens_vergleiche} Vergleiche`, testid: 'autobuchung-quote-mindest' },
    { label: 'Zeitraum der Vergleiche', wert: `${q.monate} Kalendermonat(e), Spanne ${q.spanne_tage} Tage`, testid: 'autobuchung-quote-zeitraum' },
    { label: 'Noch nicht verglichen', wert: String(q.noch_nicht_verglichen), testid: 'autobuchung-quote-offen' },
  ]
}

// ---------------------------------------------------------------------------
// Entscheide: Anzeige und Aktionen
// ---------------------------------------------------------------------------

/** Lesbare Gründe: Texte vom Backend, sonst die Grundcodes. */
export function grundTexte(e: Pick<AutobuchungEntscheid, 'gruende' | 'gruende_texte'>): string[] {
  const texte = e.gruende_texte?.length ? e.gruende_texte : e.gruende
  return texte ?? []
}

export function signalTexte(signale: string[] | null | undefined): string[] {
  return (signale ?? []).map(s => SIGNAL_LABEL[s] ?? s)
}

export interface EntscheidAktionen {
  pruefen: boolean
  rueckgaengig: boolean
  umbuchen: boolean
  /** Warum Rückgängig/Umbuchen nicht möglich sind (nur bei automatisch gebuchten Zeilen). */
  sperrgrund?: string
}

/** Aktionen je Zeile: Prüfvermerk nur bei „gebucht“ ohne Vermerk; Rückgängig/Umbuchen nur bei „gebucht“ mit aktiver Zahlung. */
export function entscheidAktionen(e: Pick<AutobuchungEntscheid, 'ergebnis' | 'geprueft_am' | 'zahlung_status' | 'ungeprueft'>): EntscheidAktionen {
  if (e.ergebnis !== 'gebucht') return { pruefen: false, rueckgaengig: false, umbuchen: false }
  const aktiv = e.zahlung_status === 'aktiv'
  return {
    pruefen: !e.geprueft_am,
    rueckgaengig: aktiv,
    umbuchen: aktiv,
    sperrgrund: aktiv ? undefined : 'Die automatisch erzeugte Mietzahlung ist nicht mehr aktiv.',
  }
}

/** Zeilen, die in der Sammelaktion „Geprüft“ auswählbar sind. */
export function sammelPruefbar(e: Pick<AutobuchungEntscheid, 'ergebnis' | 'geprueft_am'>): boolean {
  return e.ergebnis === 'gebucht' && !e.geprueft_am
}

export const MAX_SAMMEL = 500

export function sammelMeldung(a: GeprueftSammelAntwort): string {
  const teile = [`${a.geprueft} als geprüft markiert`]
  if (a.bereits_geprueft > 0) teile.push(`${a.bereits_geprueft} waren bereits geprüft`)
  if (a.uebersprungen.length > 0) teile.push(`${a.uebersprungen.length} übersprungen (${a.uebersprungen.map(u => u.grund).join('; ')})`)
  return `${teile.join(', ')}.`
}

export type ListenReiter = 'pruefen' | 'wuerde' | 'abgelehnt' | 'alle'

export const REITER: Array<{ key: ListenReiter; label: string }> = [
  { key: 'pruefen', label: 'Automatisch gebucht – bitte prüfen' },
  { key: 'wuerde', label: 'Würde buchen (Probelauf)' },
  { key: 'abgelehnt', label: 'Abgelehnt' },
  { key: 'alle', label: 'Alle' },
]

export const REITER_LEER: Record<ListenReiter, string> = {
  pruefen: 'Keine automatisch gebuchten Zahlungen warten auf Prüfung.',
  wuerde: 'Der Probelauf hat noch keine Zahlung gefunden, die er buchen würde.',
  abgelehnt: 'Keine abgelehnten Umsätze.',
  alle: 'Noch keine Entscheide vorhanden.',
}

/** Backend-Filter je Reiter (Objekt optional). */
export function reiterFilter(reiter: ListenReiter, objekt?: string): EntscheidFilter {
  const basis: EntscheidFilter = objekt ? { objekt } : {}
  switch (reiter) {
    case 'pruefen': return { ...basis, ungeprueft: true }
    case 'wuerde': return { ...basis, ergebnis: 'wuerde_buchen' }
    case 'abgelehnt': return { ...basis, ergebnis: 'abgelehnt' }
    default: return basis
  }
}

/** Badge-Text der Sidebar: nichts bei 0, "99+" ab 100. */
export function badgeText(n: number | null | undefined): string | null {
  if (!n || n < 1) return null
  return n > 99 ? '99+' : String(n)
}

/** Anzahl für ein Objekt (oder gesamt) aus der Zählerantwort; unbrauchbare Antworten zählen als 0. */
export function zaehlerWert(z: Partial<AutobuchungZaehler> | null | undefined, objektId?: string | null): number {
  if (!z) return 0
  if (objektId && z.je_objekt && typeof z.je_objekt === 'object') return Number(z.je_objekt[objektId] ?? 0) || 0
  return typeof z.gesamt === 'number' ? z.gesamt : 0
}

export function bannerZaehlerText(n: number): string {
  return n === 1
    ? '1 automatisch gebuchte Zahlung wartet auf Prüfung'
    : `${n} automatisch gebuchte Zahlungen warten auf Prüfung`
}

/** Hinweis am einzelnen Umsatz im E-Banking (null = kein Entscheid oder nichts zu zeigen). */
export function umsatzHinweis(e: Pick<AutobuchungEntscheid, 'ergebnis' | 'geprueft_am' | 'gruende_texte' | 'gruende'> | null | undefined): { text: string; ton: 'gruen' | 'blau' | 'grau' | 'orange' } | null {
  if (!e) return null
  switch (e.ergebnis) {
    case 'gebucht': return { text: e.geprueft_am ? 'Auto-gebucht (geprüft)' : 'Auto-gebucht – bitte prüfen', ton: 'gruen' }
    case 'wuerde_buchen': return { text: 'Würde automatisch buchen (Probelauf)', ton: 'blau' }
    case 'rueckgaengig': return { text: 'Auto-Buchung rückgängig gemacht – nur noch manuell', ton: 'orange' }
    case 'abgelehnt': return { text: 'Auto-Buchung abgelehnt', ton: 'grau' }
    default: return null
  }
}

// ---------------------------------------------------------------------------
// Tilgungsplan
// ---------------------------------------------------------------------------

export interface PlanZeile {
  key: string
  opos: string
  typ: string
  periode: string
  faelligAm: string
  rest: string
  vorgesehen: string
  vollstaendig: boolean
  positionen: string[]
}

export function planZeilen(plan: AutobuchungPlan | null | undefined): PlanZeile[] {
  return (plan?.sollstellungen ?? []).map((s: PlanSollstellung) => ({
    key: s.sollstellung_id,
    opos: s.opos_nr,
    typ: s.typ,
    periode: autoDatum(s.periode),
    faelligAm: autoDatum(s.faellig_am),
    rest: autoEuro(s.rest),
    vorgesehen: autoEuro(s.vorgesehen),
    vollstaendig: s.vollstaendig,
    positionen: (s.positionen ?? []).map(p => `BA ${p.ba}: ${autoEuro(p.betrag)} (netto ${autoEuro(p.netto)}, USt ${autoEuro(p.ust)})`),
  }))
}

// ---------------------------------------------------------------------------
// Fehlertexte
// ---------------------------------------------------------------------------

export interface AktionFehler {
  text: string
  /** „Bereits erledigt“: Liste neu laden, kein harter Fehler. */
  erledigt: boolean
}

const ERLEDIGT_MUSTER = /nur automatisch gebuchte|nicht mehr aktiv|bereits (erledigt|bearbeitet|storniert|rückgängig|umgebucht)/i

/**
 * Lesbarer Text zu einem Fehler der Auto-Buchungs-API: 403 (nur Superuser) und 409 (Schalter aus) werden erklärt; ein 400 bei
 * Rückgängig/Umbuchen wegen „schon bearbeitet“ wird freundlich als „bereits erledigt“ gemeldet.
 */
export function autobuchungFehlertext(text: string, status?: number, aktion = false): AktionFehler {
  if (status === 403) return { text: `Keine Berechtigung: ${text}`, erledigt: false }
  if (status === 409) return { text: `Nicht möglich: ${text}`, erledigt: false }
  if (status === 400 && aktion && ERLEDIGT_MUSTER.test(text)) return { text: ERLEDIGT_HINWEIS, erledigt: true }
  return { text, erledigt: false }
}

/** Ergebnis von „Lauf jetzt“ als Satz; `fehler` = der Lauf selbst ist fehlgeschlagen. */
export function laufMeldung(a: AutobuchungLaufAntwort, objektId: string): { text: string; fehler: boolean } {
  if (!a.aktiv) return { text: `${GLOBAL_AUS_TITEL}: es wurde nichts geprüft.`, fehler: true }
  const o = a.objekte.find(x => x.objekt_id === objektId) ?? a.objekte[0]
  if (!o) return { text: 'Das Objekt wurde nicht verarbeitet (Modus „aus“ oder kein Miet-Objekt).', fehler: true }
  if (o.status === 'fehler') return { text: 'Der Lauf ist fehlgeschlagen; es wurde nichts gebucht. Bitte das Protokoll des Servers prüfen.', fehler: true }
  if (o.status === 'objekt_gesperrt') return { text: 'Das Objekt wird gerade von einem anderen Lauf bearbeitet. Bitte später erneut versuchen.', fehler: true }
  const zusatz = o.status === 'abgebrochen'
    ? ' Der Lauf wurde wegen zu vieler Fehler abgebrochen (Schutzschalter); der Modus bleibt unverändert.'
    : o.status === 'modus_geaendert' ? ' Der Modus wurde während des Laufs geändert; der Lauf wurde beendet.' : ''
  const fehler = o.status === 'abgebrochen'
  if (o.kandidaten === 0) return { text: 'Keine neuen Umsätze zu prüfen.', fehler: false }
  return {
    text: `Lauf beendet: ${o.geprueft} von ${o.kandidaten} Umsätzen geprüft – ${o.wuerde_buchen} würden gebucht, ${o.gebucht} gebucht, `
      + `${o.abgelehnt} abgelehnt, ${o.fehler} Fehler.${zusatz}`,
    fehler,
  }
}

// ---------------------------------------------------------------------------
// Formatierer
// ---------------------------------------------------------------------------

/** ISO-Zeitstempel -> "TT.MM.JJJJ HH:MM" (lokale Zeit); leer -> "—". */
export function autoZeitpunkt(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return autoDatum(iso)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getDate())}.${p(d.getMonth() + 1)}.${d.getFullYear()} ${p(d.getHours())}:${p(d.getMinutes())}`
}
