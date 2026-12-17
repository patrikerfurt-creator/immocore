import { apiFehler } from '../../api/fehler'
import type { RechnungList, VorsteuerKz } from '../../types'
import type { SchluesselVorschau } from '../../api/vorsteuerSchluessel'
import { formatEuro, istZhSev } from '../buchhaltung/ustVoranmeldungHilfen'

/**
 * Reine Hilfsfunktionen für die Vorsteuer auf Eingangsrechnungen (Stufe 5b-3, Frontend).
 *
 * KEINE Finanzlogik: Das Backend (`vorsteuer_service`) prüft und bucht verbindlich. Hier stehen
 *  - Textaufbereitung und reine Anzeige-Differenzen (brutto − netto),
 *  - Vorprüfungen der Eingaben (nur Bedienhilfe, spart einen Roundtrip),
 *  - die klar markierte Kleinbetrags-Vorschlagsfunktion `ustVorschlagKleinbetrag`,
 *  - die Anzeige des abziehbaren/nicht abziehbaren Betrags bei „anteilig“ (`berechneAnteiligeVorsteuer`, Stufe 5c-5a; nur Anzeige,
 *    das Backend rechnet verbindlich neu — gleiche Rundung: je Position ROUND_DOWN, auch bei Gutschrift — symmetrisch zur Rechnung),
 *  - die Anzeige der Buchungssätze aus den Formularwerten (`buchungsvorschau`).
 * Alles rechnet in ganzzahligen Cent (keine Gleitkommarechnung); Beträge werden als Dezimal-Text gesendet.
 */

// ---------------------------------------------------------------------------
// Feste Texte
// ---------------------------------------------------------------------------

export const KLEINBETRAG_GRENZE_CENT = 25000   // 250,00 € brutto (§ 33 UStDV)

export const GEMISCHT_HINWEIS =
  'Bei gemischt genutzten Objekten (auch Mietverträge ohne Umsatzsteueroption) ist „voll abziehbar“ nur für Einheiten mit '
  + 'steuerpflichtigem Mietvertrag zulässig (Kostenverursacher) und bei Gemeinkosten nur, wenn alle Einheiten des Objekts '
  + 'steuerpflichtig vermietet sind. Leerstand und steuerfrei vermietete Einheiten: „Kein Vorsteuerabzug“ oder — bei '
  + 'Gemeinkosten, nach Freischaltung — „anteilig“.'

/** Seite zur Feststellung des Vorsteuerschlüssels (entsteht in Stufe 5c-5b). */
export const VORSTEUER_AUFTEILUNG_PFAD = '/buchhaltung/vorsteuer-aufteilung'

export const ANTEILIG_NACHBUCHUNG_HINWEIS =
  'Die Vorsteuer wird vorläufig mit der Quote des Vorsteuerschlüssels abgezogen; die Berichtigung nach der endgültigen Quote '
  + 'erfolgt im Jahresausgleich.'

export const FREIGABE_STORNO_HINWEIS =
  'Das Storno bucht alle Beine der Freigabe zum Originaldatum gegen (nichts wird gelöscht). Nur unbezahlte Rechnungen mit '
  + 'Vorsteuerabzug können storniert werden; bezahlte Rechnungen werden per Gutschrift korrigiert. Liegt das Buchungsdatum in '
  + 'einem Zeitraum mit verbuchter USt-Voranmeldung, muss zuerst die Voranmeldung storniert oder berichtigt werden.'

export const FREIGABE_STORNO_HINWEIS_ANTEILIG =
  'Bei „Vorsteuer anteilig“ werden die Gegenbuchungen mit den Originalbeträgen der Freigabe gebucht (Quote und Beträge bleiben '
  + 'wie freigegeben). Ist für das Jahr der Freigabe bereits ein Vorsteuer-Jahresausgleich verbucht, ist das Storno gesperrt '
  + '(zuerst den Ausgleich stornieren).'

export const BUCHUNGSDATUM_HINWEIS =
  'Standard: Rechnungsdatum. Liegt für dessen Jahr bereits ein verbuchter Jahresausgleich vor (Vorsteuer-Aufteilung), '
  + 'ein Datum ab 1.1. des Folgejahres wählen.'

export const AUSGLEICH_BUCHUNGSDATUM_HINWEIS =
  'Tipp: Im Feld „Buchungsdatum“ ein Datum ab 1.1. des Folgejahres wählen — oder den Jahresausgleich zuerst stornieren.'

export const ZEITRAUM_GESPERRT_HINWEIS =
  'Hinweis: Zuerst die USt-Voranmeldung dieses Zeitraums stornieren oder berichtigen (Buchhaltung → USt-Voranmeldung), '
  + 'danach den Vorgang wiederholen.'

export const VORSTEUER_KZ_LABEL: Record<'voll' | 'nicht' | 'anteilig', string> = {
  voll: 'Vorsteuer voll abziehbar',
  anteilig: 'Vorsteuer anteilig abziehbar (§ 15 Abs. 4 UStG)',
  nicht: 'Kein Vorsteuerabzug (nicht abziehbar)',
}

/** True bei Kennzeichen mit Vorsteuerabzug ('voll' oder 'anteilig'): die Vorsteuer liegt dann auf 1576 (Spiegel des Backends). */
export function hatVorsteuerabzug(kz: VorsteuerKz | null | undefined): boolean {
  return kz === 'voll' || kz === 'anteilig'
}

// ---------------------------------------------------------------------------
// Objekt
// ---------------------------------------------------------------------------

/** Vorsteuerlogik gibt es nur bei Zinshaus/SEV MIT Umsatzsteuerpflicht (WEG und ZH/SEV ohne Steuer: nie). */
export function istVorsteuerObjekt(
  objektTyp: string | null | undefined, umsatzsteuerPflichtig: boolean | null | undefined,
): boolean {
  return istZhSev(objektTyp) && umsatzsteuerPflichtig === true
}

// ---------------------------------------------------------------------------
// Dezimal-Text <-> Cent (ganzzahlig)
// ---------------------------------------------------------------------------

/**
 * Dezimal-Text -> ganze Hundertstel (Cent bzw. Hundertstel-Prozent). Akzeptiert „190.00“, „190,5“ und „1.190,00“
 * (enthält der Text ein Komma, sind Punkte Tausendertrenner). Leer, ungültig, mehrdeutig („1.190“ ohne Komma) oder mehr als
 * zwei echte Nachkommastellen -> null (es wird nie gerundet oder geraten).
 */
export function zuCent(text: string | null | undefined): number | null {
  let t = (text ?? '').replace(/[\s €%]/g, '')
  if (t === '') return null
  if (t.includes(',')) t = t.replace(/\./g, '').replace(',', '.')
  else if (/^[+-]?\d{1,3}(\.\d{3})+$/.test(t)) return null   // „1.190“: Tausenderpunkt oder Dezimalpunkt? nicht raten
  const m = /^([+-])?(\d+)(?:\.(\d*))?$/.exec(t)
  if (!m) return null
  const nach = (m[3] ?? '').replace(/0+$/, '')
  if (nach.length > 2) return null
  const betrag = Number(m[2]) * 100 + Number((nach + '00').slice(0, 2))
  if (!Number.isSafeInteger(betrag)) return null
  return m[1] === '-' ? -betrag : betrag
}

/** Cent -> Dezimal-Text mit Punkt und zwei Nachkommastellen (Format für die API), z. B. 19000 -> „190.00“. */
export function centZuText(cent: number): string {
  const neg = cent < 0
  const a = Math.abs(cent)
  return `${neg ? '-' : ''}${Math.floor(a / 100)}.${String(a % 100).padStart(2, '0')}`
}

/** Cent -> „190,00 €“. */
export function formatCent(cent: number | null): string {
  return cent == null ? '—' : formatEuro(centZuText(cent))
}

/** Eingabe (auch „190,00“) -> API-Text „190.00“; ungültig/leer -> null. */
export function normalisiereBetrag(text: string | null | undefined): string | null {
  const c = zuCent(text)
  return c == null ? null : centZuText(c)
}

/** Steuersatz in Hundertstel-Prozent (1900 = 19 %) -> „19“ bzw. „7,5“. */
export function satzLabel(hundertstel: number): string {
  const ganz = Math.floor(hundertstel / 100)
  const rest = hundertstel % 100
  if (rest === 0) return String(ganz)
  return `${ganz},${String(rest).padStart(2, '0').replace(/0$/, '')}`
}

/** Quote in % (Dezimal-Text, z. B. „40.00“) -> „40,00 %“; ungültig/leer -> „—“. */
export function formatQuote(quote: string | null | undefined): string {
  const h = zuCent(quote)
  if (h == null) return '—'
  return `${Math.floor(h / 100)},${String(h % 100).padStart(2, '0')} %`
}

// ---------------------------------------------------------------------------
// Vorsteuer anteilig (§ 15 Abs. 4 UStG): abziehbarer Anteil — reine ANZEIGE, das Backend rechnet verbindlich
// ---------------------------------------------------------------------------

/**
 * Abziehbare Vorsteuer EINER Position in Cent: `ust × quote / 100`, gerundet auf 0,01 wie das Backend
 * (`berechne_abziehbare_vorsteuer`): immer ROUND_DOWN (abrunden), für Rechnung UND Gutschrift gleich (symmetrisch: eine Rechnung
 * und eine gleich hohe Gutschrift ergeben denselben abziehbaren Betrag); nie mehr als die USt. Das Vorzeichen (Gutschrift) wirkt
 * nur auf die Buchungsrichtung, nicht auf die Rundung; eine Skonto-Korrektur gibt es im Frontend nicht.
 * `quoteHundertstel` = Quote in Hundertstel-Prozent (4000 = 40,00 %). Ganzzahlig: ust_cent × quoteH / 10000.
 */
export function abziehbareVorsteuerCent(ustCent: number, quoteHundertstel: number): number {
  const ust = Math.abs(ustCent)
  const produkt = ust * quoteHundertstel
  const unten = (produkt - (produkt % 10000)) / 10000
  return Math.min(unten, ust)
}

export interface AnteiligEingabe {
  /** USt der Rechnung (ohne Splits). */
  ust: string
  /** Quote in % (Dezimal-Text, aus dem aktiven Vorsteuerschlüssel). */
  quote: string
  /** Mit Splits wird je Split gerechnet (Satz und USt je Position), sonst gesamt. */
  splits?: { satz?: string; ust: string }[]
}

export interface AnteiligPosition {
  satz: number | null
  ust: number
  abziehbar: number
  nichtAbziehbar: number
}

export interface AnteiligErgebnis {
  quote: number
  positionen: AnteiligPosition[]
  /** Summe der abziehbaren Vorsteuer (Bein auf 1576), in Cent. */
  abziehbar: number
  /** Summe USt − abziehbar (bleibt im Aufwand), in Cent. */
  nichtAbziehbar: number
  ustGesamt: number
}

/**
 * Anzeige-Berechnung bei „anteilig“: je Position (Split, sonst die ganze Rechnung) `abziehbareVorsteuerCent`, danach Summen.
 * Quote 0 und 100 sind zulässig (0 -> nichts abziehbar, kein 1576-Bein). null bei ungültiger Quote (nicht 0–100 %) oder
 * unlesbarer USt. Nichts davon wird gesendet oder gebucht.
 */
export function berechneAnteiligeVorsteuer(e: AnteiligEingabe): AnteiligErgebnis | null {
  const quote = zuCent(e.quote)
  if (quote == null || quote < 0 || quote > 10000) return null
  const eingaben: { satz: number | null; ust: number | null }[] =
    e.splits && e.splits.length > 0
      ? e.splits.map(s => ({ satz: s.satz != null && s.satz !== '' ? zuCent(s.satz) : null, ust: zuCent(s.ust) }))
      : [{ satz: null, ust: zuCent(e.ust) }]
  const positionen: AnteiligPosition[] = []
  for (const p of eingaben) {
    if (p.ust == null || p.ust < 0) return null
    const abziehbar = abziehbareVorsteuerCent(p.ust, quote)
    positionen.push({ satz: p.satz, ust: p.ust, abziehbar, nichtAbziehbar: p.ust - abziehbar })
  }
  const ustGesamt = positionen.reduce((a, p) => a + p.ust, 0)
  const abziehbar = positionen.reduce((a, p) => a + p.abziehbar, 0)
  return { quote, positionen, abziehbar, nichtAbziehbar: ustGesamt - abziehbar, ustGesamt }
}

// ---------------------------------------------------------------------------
// Verfügbarkeit der Option „anteilig“ (Freischaltung, Gemeinkosten, Schlüssel des Jahres)
// ---------------------------------------------------------------------------

export type AnteiligStatus =
  | { art: 'laedt'; jahr: number }
  | { art: 'verfuegbar'; jahr: number; quote: string }
  | { art: 'flag_aus'; jahr: number }
  | { art: 'kein_schluessel'; jahr: number }
  | { art: 'kostenverursacher'; jahr: number }
  | { art: 'fehler'; jahr: number; text: string }

/** Jahr des (voraussichtlichen) Buchungsdatums: Datum „YYYY-MM-DD“ (Buchungs- bzw. Rechnungsdatum), sonst das laufende Jahr — wie das Backend. */
export function jahrDesDatums(datum: string | null | undefined, heute: Date = new Date()): number {
  const m = /^(\d{4})-\d{2}-\d{2}/.exec(datum ?? '')
  return m ? Number(m[1]) : heute.getFullYear()
}

const ISO_DATUM = /^\d{4}-\d{2}-\d{2}$/

/** True bei einem vollständigen Datum „YYYY-MM-DD“ (Format des Backends für `buchungsdatum`). */
export function istIsoDatum(datum: string | null | undefined): boolean {
  return ISO_DATUM.test(datum ?? '')
}

/**
 * Datum, das über die Buchungsperiode der Freigabe entscheidet — wie das Backend: gewähltes Buchungsdatum, sonst Rechnungsdatum,
 * sonst `null` (dann gilt heute, siehe `jahrDesDatums`). Unvollständige oder unlesbare Eingaben zählen als nicht gesetzt.
 */
export function buchungsdatumFuerJahr(
  buchungsdatum: string | null | undefined, rechnungsdatum: string | null | undefined,
): string | null {
  if (istIsoDatum(buchungsdatum)) return buchungsdatum!
  if (/^\d{4}-\d{2}-\d{2}/.test(rechnungsdatum ?? '')) return rechnungsdatum!
  return null
}

/**
 * Bewertung der Option „anteilig“ (reine Funktion): Kostenverursacher -> nicht zulässig (nur Gemeinkosten); sonst nach der
 * Antwort der Schlüssel-Vorschau: Flag aus -> nicht freigeschaltet; kein aktiver vorläufiger Schlüssel des Jahres -> Hinweis;
 * sonst verfügbar mit der Quote des Schlüssels. Ob das Objekt „gemischt“ ist, weiß nur das Backend (es lehnt sonst ab).
 */
export function bewerteAnteiligOption(e: {
  jahr: number
  hatKostenverursacher: boolean
  vorschau: SchluesselVorschau | null
  fehler: string | null
  laedt: boolean
}): AnteiligStatus {
  if (e.hatKostenverursacher) return { art: 'kostenverursacher', jahr: e.jahr }
  if (e.fehler != null) return { art: 'fehler', jahr: e.jahr, text: e.fehler }
  if (e.laedt || e.vorschau == null) return { art: 'laedt', jahr: e.jahr }
  if (!e.vorschau.anteilig_freigeschaltet) return { art: 'flag_aus', jahr: e.jahr }
  const aktiv = e.vorschau.aktiver_schluessel
  if (aktiv == null) return { art: 'kein_schluessel', jahr: e.jahr }
  return { art: 'verfuegbar', jahr: e.jahr, quote: aktiv.quote }
}

/** Erklärender Text zur (nicht) verfügbaren Option; `null`, wenn sie verfügbar ist. Der Link zur Feststellung hängt die Anzeige an. */
export function anteiligHinweisText(status: AnteiligStatus): string | null {
  switch (status.art) {
    case 'verfuegbar': return null
    case 'laedt': return 'Prüfe Freischaltung und Vorsteuerschlüssel …'
    case 'flag_aus': return 'Vorsteuer-Aufteilung noch nicht freigeschaltet.'
    case 'kostenverursacher':
      return '„Vorsteuer anteilig“ ist nur für Gemeinkosten möglich (Rechnung ohne Kostenverursacher).'
    case 'kein_schluessel':
      return `Für ${status.jahr} ist noch kein vorläufiger Vorsteuerschlüssel festgestellt — bitte unter Buchhaltung → Vorsteuer-Aufteilung feststellen`
    case 'fehler': return `Der Vorsteuerschlüssel konnte nicht geprüft werden: ${status.text}`
  }
}

// ---------------------------------------------------------------------------
// Kleinbetragsrechnung: USt aus dem Satz herausrechnen (VORSCHLAG, keine Buchungsgrundlage)
// ---------------------------------------------------------------------------

/** Ist der Bruttobetrag ein Kleinbetrag (0 < brutto ≤ 250,00 €)? */
export function istKleinbetrag(bruttoText: string | null | undefined): boolean {
  const b = zuCent(bruttoText)
  return b != null && b > 0 && b <= KLEINBETRAG_GRENZE_CENT
}

/**
 * VORSCHLAG für die Umsatzsteuer einer Kleinbetragsrechnung (≤ 250 € brutto, nur Steuersatz auf dem Beleg):
 * ust = brutto − brutto / (1 + Satz), einmal kaufmännisch gerundet (HALF_UP) auf Cent; netto = brutto − ust.
 * Ganzzahlig gerechnet: ust = HALF_UP(brutto_cent × S / (10000 + S)) mit S = Satz in Hundertstel-Prozent.
 * Liefert null, wenn kein Kleinbetrag, Brutto oder Satz ungültig bzw. Satz ≤ 0 ist. Der Nutzer bestätigt;
 * das Backend prüft verbindlich (brutto = netto + USt, Abweichung von netto × Satz nur als Warnung).
 */
export function ustVorschlagKleinbetrag(
  bruttoText: string | null | undefined, satzText: string | null | undefined,
): { ust: string; netto: string } | null {
  const b = zuCent(bruttoText)
  const s = zuCent(satzText)
  if (b == null || s == null || b <= 0 || b > KLEINBETRAG_GRENZE_CENT || s <= 0) return null
  const nenner = 10000 + s
  const ust = Math.floor((2 * b * s + nenner) / (2 * nenner))
  return { ust: centZuText(ust), netto: centZuText(b - ust) }
}

// ---------------------------------------------------------------------------
// Anzeige: Netto / USt / Brutto
// ---------------------------------------------------------------------------

export interface NettoUstBrutto {
  netto: number | null
  ust: number | null
  brutto: number | null
  /** brutto − netto (nur Anzeige), null wenn Netto oder Brutto fehlt. */
  differenz: number | null
  /** true: brutto − netto = USt; false: Abweichung; null: nicht beurteilbar (Wert fehlt). */
  konsistent: boolean | null
}

/** Reine Anzeige-Differenz „brutto − netto = USt“ (keine Finanzlogik; verbindlich prüft das Backend). */
export function nettoUstBrutto(
  nettoText: string | null | undefined, ustText: string | null | undefined, bruttoText: string | null | undefined,
): NettoUstBrutto {
  const netto = zuCent(nettoText)
  const ust = zuCent(ustText)
  const brutto = zuCent(bruttoText)
  const differenz = netto != null && brutto != null ? brutto - netto : null
  const konsistent = differenz != null && ust != null ? differenz === ust : null
  return { netto, ust, brutto, differenz, konsistent }
}

// ---------------------------------------------------------------------------
// Buchungsvorschau (reine Anzeige)
// ---------------------------------------------------------------------------

export interface VorschauSplit { satz: string; ust: string; betrag?: string }

export interface BuchungsZeile {
  soll: string
  haben: string
  /** „190,00 €“ */
  betrag: string
  text: string
}

export interface BuchungsvorschauEingabe {
  kz: VorsteuerKz
  brutto: string
  /** USt der Rechnung (bei Splits: wird aus den Split-Positionen je Satz gebildet). */
  ust: string
  splits?: VorschauSplit[]
  istGutschrift?: boolean
  /** Quote in % bei 'anteilig' (aus dem aktiven Vorsteuerschlüssel); ohne Quote keine Vorschau. */
  quote?: string
}

/**
 * Die Buchungssätze der Freigabe als reine Anzeige (aus den Formularwerten; gebucht wird im Backend):
 * 'voll': Soll 15900 netto / Haben Kreditor und je Steuersatz Soll 1576 USt / Haben Kreditor (festgeschrieben);
 * 'anteilig': Soll 15900 (brutto − abziehbare Vorsteuer) / Haben Kreditor und je Steuersatz Soll 1576 (abziehbarer Anteil) /
 * Haben Kreditor — der nicht abziehbare Anteil bleibt im Aufwand; Quote 0 -> kein 1576-Bein;
 * sonst eine Buchung über den Bruttobetrag. Bei Gutschrift sind alle Beine vertauscht. null bei unvollständigen Werten.
 */
export function buchungsvorschau(e: BuchungsvorschauEingabe): BuchungsZeile[] | null {
  const brutto = zuCent(e.brutto)
  if (brutto == null || brutto <= 0) return null
  const dreh = !!e.istGutschrift
  const zeile = (sollNormal: string, habenNormal: string, cent: number, text: string): BuchungsZeile => ({
    soll: dreh ? habenNormal : sollNormal, haben: dreh ? sollNormal : habenNormal, betrag: formatCent(cent), text,
  })
  if (e.kz === 'anteilig') return buchungsvorschauAnteilig(e, brutto, zeile)
  if (e.kz !== 'voll') {
    return [zeile('15900 Schwebende Eingangsrechnungen', 'Kreditor (70xxx)', brutto, 'Brutto (kein Vorsteuerabzug)')]
  }
  const beine: { satz: number | null; ust: number }[] = []
  if (e.splits && e.splits.length > 0) {
    for (const s of e.splits) {
      const ust = zuCent(s.ust)
      const satz = zuCent(s.satz)
      if (ust == null || satz == null || ust < 0) return null
      const vorhanden = beine.find(b => b.satz === satz)
      if (vorhanden) vorhanden.ust += ust
      else beine.push({ satz, ust })
    }
  } else {
    const ust = zuCent(e.ust)
    if (ust == null || ust < 0) return null
    beine.push({ satz: null, ust })
  }
  const ustGesamt = beine.reduce((a, b) => a + b.ust, 0)
  if (ustGesamt > brutto) return null
  const zeilen = [zeile('15900 Schwebende Eingangsrechnungen', 'Kreditor (70xxx)', brutto - ustGesamt, 'Netto')]
  for (const b of beine) {
    if (b.ust <= 0) continue
    zeilen.push(zeile(
      '1576 Vorsteuer', 'Kreditor (70xxx)', b.ust,
      b.satz == null ? 'Umsatzsteuer (Vorsteuer)' : `Umsatzsteuer ${satzLabel(b.satz)} % (Vorsteuer)`,
    ))
  }
  return zeilen
}

/** Buchungssätze bei 'anteilig' (Anzeige): Aufwand = brutto − abziehbar, je Steuersatz ein 1576-Bein mit dem abziehbaren Anteil. */
function buchungsvorschauAnteilig(
  e: BuchungsvorschauEingabe, brutto: number,
  zeile: (soll: string, haben: string, cent: number, text: string) => BuchungsZeile,
): BuchungsZeile[] | null {
  const r = berechneAnteiligeVorsteuer({
    ust: e.ust, quote: e.quote ?? '',
    splits: e.splits && e.splits.length > 0 ? e.splits.map(s => ({ satz: s.satz, ust: s.ust })) : undefined,
  })
  if (r == null || r.ustGesamt > brutto) return null
  const beine: { satz: number | null; vst: number }[] = []
  for (const p of r.positionen) {
    const vorhanden = beine.find(b => b.satz === p.satz)
    if (vorhanden) vorhanden.vst += p.abziehbar
    else beine.push({ satz: p.satz, vst: p.abziehbar })
  }
  const zeilen = [zeile(
    '15900 Schwebende Eingangsrechnungen', 'Kreditor (70xxx)', brutto - r.abziehbar,
    'Aufwand (brutto − abziehbare Vorsteuer; nicht abziehbarer Anteil bleibt enthalten)',
  )]
  for (const b of beine) {
    if (b.vst <= 0) continue
    zeilen.push(zeile(
      '1576 Vorsteuer', 'Kreditor (70xxx)', b.vst,
      b.satz == null ? 'Abziehbare Vorsteuer (anteilig)' : `Abziehbare Vorsteuer ${satzLabel(b.satz)} % (anteilig)`,
    ))
  }
  return zeilen
}

// ---------------------------------------------------------------------------
// Vorprüfung der Freigabe-Eingaben (nur UX)
// ---------------------------------------------------------------------------

export interface FreigabePruefEingabe {
  kz: VorsteuerKz
  netto: string
  brutto: string
  ust: string
  /** Steuersatz der Rechnung (ohne Splits). */
  satz: string
  splits: { betrag: string; satz: string; ust: string }[]
}

/**
 * Vorprüfung vor dem Senden — spiegelt die Pflichtangaben des Backends als Bedienhilfe. Ergebnis: Liste lesbarer
 * Fehlertexte (leer = kein Einwand). Das Backend prüft immer verbindlich (inkl. gemischtes Objekt).
 */
export function pruefeFreigabeEingaben(e: FreigabePruefEingabe): string[] {
  if (e.kz !== 'voll' && e.kz !== 'nicht' && e.kz !== 'anteilig') {
    return ['Bitte festlegen, ob die Vorsteuer abgezogen wird: „voll abziehbar“, „anteilig abziehbar“ oder „nicht abziehbar“.']
  }
  if (e.kz === 'nicht') return []
  const fehler: string[] = []
  const brutto = zuCent(e.brutto)
  const netto = zuCent(e.netto)
  const ust = zuCent(e.ust)
  if (netto == null) fehler.push('Der Nettobetrag der Rechnung fehlt — für den Vorsteuerabzug erforderlich.')
  if (ust == null) fehler.push('Bitte den USt-Betrag laut Rechnung angeben.')
  else if (ust <= 0) fehler.push('Der USt-Betrag muss größer 0 sein, sonst „nicht abziehbar“ wählen.')
  if (brutto != null && netto != null && ust != null && brutto !== netto + ust) {
    fehler.push(
      `Brutto (${formatCent(brutto)}) muss Netto (${formatCent(netto)}) + USt (${formatCent(ust)}) entsprechen.`,
    )
  }
  if (e.splits.length === 0) {
    if (zuCent(e.satz) == null) fehler.push('Der Steuersatz der Rechnung fehlt — für den Vorsteuerabzug erforderlich.')
  } else {
    let summe = 0
    let vollstaendig = true
    e.splits.forEach((s, i) => {
      const su = zuCent(s.ust)
      const sb = zuCent(s.betrag)
      if (zuCent(s.satz) == null || su == null) {
        fehler.push(`Split-Position ${i + 1}: Steuersatz und USt-Betrag sind Pflicht.`)
        vollstaendig = false
      } else if (su < 0 || (sb != null && su > sb)) {
        fehler.push(`Split-Position ${i + 1}: Die USt muss zwischen 0 und dem Positionsbetrag liegen.`)
        vollstaendig = false
      } else {
        summe += su
      }
    })
    if (vollstaendig && ust != null && summe !== ust) {
      fehler.push(
        `Die Summe der Split-USt (${formatCent(summe)}) entspricht nicht dem USt-Betrag der Rechnung (${formatCent(ust)}).`,
      )
    }
  }
  return fehler
}

/**
 * Erfassung: Sind die eingetragenen USt-/Satz-Werte lesbar? Das Backend ignoriert unlesbare Beträge stillschweigend
 * (Wert wird geleert) — deshalb vor dem Speichern blockieren. Leer ist erlaubt (wird in der Freigabe verlangt).
 * Rückgabe: Fehlertext oder null.
 */
export function ungueltigeVorsteuerEingabe(
  ust: string, splits: { ust_satz: string; ust_betrag: string }[] | null,
): string | null {
  const unlesbar = (t: string) => t.trim() !== '' && zuCent(t) == null
  if (unlesbar(ust)) return 'Der USt-Betrag ist keine gültige Zahl (Beispiel: 190,00).'
  for (const [i, s] of (splits ?? []).entries()) {
    if (unlesbar(s.ust_satz)) return `Split-Position ${i + 1}: Der Steuersatz ist keine gültige Zahl (Beispiel: 19).`
    if (unlesbar(s.ust_betrag)) return `Split-Position ${i + 1}: Der USt-Betrag ist keine gültige Zahl (Beispiel: 95,00).`
  }
  return null
}

// ---------------------------------------------------------------------------
// Anzeige in der Rechnungsansicht, Storno
// ---------------------------------------------------------------------------

/**
 * „Vorsteuer: voll (190,00 €)“ / „Vorsteuer: anteilig 40,00 % (76,00 €)“ / „Vorsteuer: nicht abziehbar“; ohne Entscheidung (''): null.
 * Quote und Betrag bei 'anteilig' stammen aus den read-only Feldern der Rechnung (Entwurf: Vorschau, nach Freigabe: Snapshot).
 */
export function vorsteuerBadgeText(
  r: Pick<RechnungList, 'vorsteuer_kz' | 'vorsteuer_betrag' | 'ust_betrag'> & Partial<Pick<RechnungList, 'vorsteuer_quote'>>,
): string | null {
  if (r.vorsteuer_kz === 'anteilig') {
    const quote = r.vorsteuer_quote != null && r.vorsteuer_quote !== '' ? ` ${formatQuote(r.vorsteuer_quote)}` : ''
    return r.vorsteuer_betrag != null
      ? `Vorsteuer: anteilig${quote} (${formatEuro(r.vorsteuer_betrag)})`
      : `Vorsteuer: anteilig${quote}`
  }
  if (r.vorsteuer_kz === 'voll') {
    const betrag = r.vorsteuer_betrag ?? r.ust_betrag
    return betrag != null ? `Vorsteuer: voll (${formatEuro(betrag)})` : 'Vorsteuer: voll'
  }
  if (r.vorsteuer_kz === 'nicht') return 'Vorsteuer: nicht abziehbar'
  return null
}

/** Storno der Freigabe: nur freigegebene (unbezahlte) Rechnungen mit Vorsteuerabzug ('voll' oder 'anteilig'). */
export function kannFreigabeStornieren(r: Pick<RechnungList, 'status' | 'vorsteuer_kz'>): boolean {
  return r.status === 'freigegeben' && hatVorsteuerabzug(r.vorsteuer_kz)
}

// ---------------------------------------------------------------------------
// Fehlertexte
// ---------------------------------------------------------------------------

/** True, wenn der Backend-Fehlertext die Sperre durch einen verbuchten Vorsteuer-Jahresausgleich meldet. */
export function istAusgleichSperre(text: string | null | undefined): boolean {
  return /Jahresausgleich\s+verbucht/i.test(text ?? '')
}

/**
 * Lesbarer Fehlertext einer Rechnungs-API-Antwort. Das Backend liefert `{error: "<Text>"}`; `erfassen` kann `error` auch als
 * Feld-Dict liefern (Modellvalidierung). Bei der Zeitraumsperre der USt-Voranmeldung folgt ein Hinweis zum Vorgehen.
 */
export function rechnungFehler(err: unknown, fallback: string): string {
  const data = (err as { response?: { data?: unknown } })?.response?.data
  let text: string
  const fehler = data && typeof data === 'object' ? (data as Record<string, unknown>).error : undefined
  if (fehler && typeof fehler === 'object') {
    text = Object.values(fehler as Record<string, unknown>)
      .map(w => (Array.isArray(w) ? w.map(String).join(' ') : String(w)))
      .filter(Boolean).join(' ')
  } else {
    text = apiFehler(err, fallback)
  }
  if (!text) text = fallback
  if (/per Umsatzsteuer-Voranmeldung abgeschlossen/i.test(text)) text = `${text}\n${ZEITRAUM_GESPERRT_HINWEIS}`
  return text
}
