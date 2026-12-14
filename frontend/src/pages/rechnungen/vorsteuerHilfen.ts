import { apiFehler } from '../../api/fehler'
import type { RechnungList, VorsteuerKz } from '../../types'
import { formatEuro, istZhSev } from '../buchhaltung/ustVoranmeldungHilfen'

/**
 * Reine Hilfsfunktionen für die Vorsteuer auf Eingangsrechnungen (Stufe 5b-3, Frontend).
 *
 * KEINE Finanzlogik: Das Backend (`vorsteuer_service`) prüft und bucht verbindlich. Hier stehen
 *  - Textaufbereitung und reine Anzeige-Differenzen (brutto − netto),
 *  - Vorprüfungen der Eingaben (nur Bedienhilfe, spart einen Roundtrip),
 *  - die klar markierte Kleinbetrags-Vorschlagsfunktion `ustVorschlagKleinbetrag`,
 *  - die Anzeige der Buchungssätze aus den Formularwerten (`buchungsvorschau`).
 * Alles rechnet in ganzzahligen Cent (keine Gleitkommarechnung); Beträge werden als Dezimal-Text gesendet.
 */

// ---------------------------------------------------------------------------
// Feste Texte
// ---------------------------------------------------------------------------

export const KLEINBETRAG_GRENZE_CENT = 25000   // 250,00 € brutto (§ 33 UStDV)

export const GEMISCHT_HINWEIS =
  'Bei gemischt genutzten Objekten (auch Mietverträge ohne Umsatzsteueroption) ist „voll abziehbar“ nur zulässig, wenn der '
  + 'Kostenverursacher eine Einheit mit umsatzsteuerpflichtigem Mietvertrag ist. Aufteilung erst mit Stufe 5c; '
  + 'Gemeinkosten = nicht abziehbar.'

export const FREIGABE_STORNO_HINWEIS =
  'Das Storno bucht alle Beine der Freigabe zum Originaldatum gegen (nichts wird gelöscht). Nur unbezahlte Rechnungen mit '
  + 'Vorsteuerabzug können storniert werden; bezahlte Rechnungen werden per Gutschrift korrigiert. Liegt das Buchungsdatum in '
  + 'einem Zeitraum mit verbuchter USt-Voranmeldung, muss zuerst die Voranmeldung storniert oder berichtigt werden.'

export const ZEITRAUM_GESPERRT_HINWEIS =
  'Hinweis: Zuerst die USt-Voranmeldung dieses Zeitraums stornieren oder berichtigen (Buchhaltung → USt-Voranmeldung), '
  + 'danach den Vorgang wiederholen.'

export const VORSTEUER_KZ_LABEL: Record<'voll' | 'nicht', string> = {
  voll: 'Vorsteuer voll abziehbar',
  nicht: 'Kein Vorsteuerabzug (nicht abziehbar)',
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
}

/**
 * Die Buchungssätze der Freigabe als reine Anzeige (aus den Formularwerten; gebucht wird im Backend):
 * 'voll': Soll 15900 netto / Haben Kreditor und je Steuersatz Soll 1576 USt / Haben Kreditor (festgeschrieben);
 * sonst eine Buchung über den Bruttobetrag. Bei Gutschrift sind alle Beine vertauscht. null bei unvollständigen Werten.
 */
export function buchungsvorschau(e: BuchungsvorschauEingabe): BuchungsZeile[] | null {
  const brutto = zuCent(e.brutto)
  if (brutto == null || brutto <= 0) return null
  const dreh = !!e.istGutschrift
  const zeile = (sollNormal: string, habenNormal: string, cent: number, text: string): BuchungsZeile => ({
    soll: dreh ? habenNormal : sollNormal, haben: dreh ? sollNormal : habenNormal, betrag: formatCent(cent), text,
  })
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
  if (e.kz !== 'voll' && e.kz !== 'nicht') {
    return ['Bitte festlegen, ob die Vorsteuer abgezogen wird: „voll abziehbar“ oder „nicht abziehbar“.']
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

/** „Vorsteuer: voll (190,00 €)“ / „Vorsteuer: nicht abziehbar“; ohne Entscheidung (''): null. */
export function vorsteuerBadgeText(
  r: Pick<RechnungList, 'vorsteuer_kz' | 'vorsteuer_betrag' | 'ust_betrag'>,
): string | null {
  if (r.vorsteuer_kz === 'voll') {
    const betrag = r.vorsteuer_betrag ?? r.ust_betrag
    return betrag != null ? `Vorsteuer: voll (${formatEuro(betrag)})` : 'Vorsteuer: voll'
  }
  if (r.vorsteuer_kz === 'nicht') return 'Vorsteuer: nicht abziehbar'
  return null
}

/** Storno der Freigabe: nur freigegebene (unbezahlte) Rechnungen mit Vorsteuerabzug 'voll'. */
export function kannFreigabeStornieren(r: Pick<RechnungList, 'status' | 'vorsteuer_kz'>): boolean {
  return r.status === 'freigegeben' && r.vorsteuer_kz === 'voll'
}

// ---------------------------------------------------------------------------
// Fehlertexte
// ---------------------------------------------------------------------------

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
