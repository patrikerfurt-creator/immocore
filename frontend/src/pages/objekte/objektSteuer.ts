/**
 * Umsatzsteuer-Logik für Objekte (Mietbuchhaltung Stufe 1) — reine Funktionen,
 * gemeinsam genutzt vom Objektanlage-Wizard und der Objekt-Detailseite.
 *
 * Fachregel: WEG-Objekte sind nie umsatzsteuerpflichtig; nur ZH/SEV können
 * "mit Steuer" geführt werden. Die Versteuerungsart (Ist/Soll) ist nur bei
 * umsatzsteuerpflichtigen Objekten relevant.
 */
export type Versteuerung = 'ist' | 'soll'

export const VERSTEUERUNG_HINWEIS =
  'Die Ist-Versteuerung (§ 20 UStG) setzt einen Antrag beim Finanzamt voraus und gilt je Unternehmer. ' +
  'Die Vorbelegung ersetzt die Prüfung je Vermieter nicht.'

export const STEUER_AUSWAHL_FEHLT = 'Bitte wählen: Objekt mit Steuer oder ohne Steuer.'

export function istSteuerfaehigerTyp(objektTyp: string | null | undefined): boolean {
  return objektTyp === 'ZH' || objektTyp === 'SEV'
}

export function istVersteuerung(wert: unknown): wert is Versteuerung {
  return wert === 'ist' || wert === 'soll'
}

/** Fehlt bei ZH/SEV die (aktive) Steuerauswahl? `steuer`: true = mit, false = ohne, null = nicht gewählt. */
export function steuerAuswahlFehlt(objektTyp: string, steuer: boolean | null): boolean {
  return istSteuerfaehigerTyp(objektTyp) && steuer === null
}

/** Wizard-Schritt 1: Payload je Objekttyp. WEG sendet nichts Steuerliches (Werte zurückgesetzt). */
export function baueObjekttypPayload(
  objektTyp: string,
  steuer: boolean | null,
  versteuerung: Versteuerung,
): Record<string, unknown> {
  if (!istSteuerfaehigerTyp(objektTyp)) return { objekt_typ: objektTyp }
  if (steuer === null) return { objekt_typ: objektTyp }
  return steuer
    ? { objekt_typ: objektTyp, umsatzsteuer_pflichtig: true, versteuerung }
    : { objekt_typ: objektTyp, umsatzsteuer_pflichtig: false }
}

/** Vorbelegung aus gespeicherten Wizard-Daten; fehlende/ungültige Angabe bleibt `null` (keine Vorbelegung). */
export function leseSteuerAuswahl(daten: Record<string, unknown>): { steuer: boolean | null; versteuerung: Versteuerung } {
  const steuer = typeof daten.umsatzsteuer_pflichtig === 'boolean' ? daten.umsatzsteuer_pflichtig : null
  return { steuer, versteuerung: istVersteuerung(daten.versteuerung) ? daten.versteuerung : 'ist' }
}

/**
 * Objekt-Detailseite: bereinigt die zu sendenden Steuerfelder.
 * WEG -> nie pflichtig; ohne Pflicht -> Versteuerungsart 'ist'.
 */
export function bereinigeObjektSteuerfelder<T extends { objekt_typ?: string; umsatzsteuer_pflichtig?: boolean; versteuerung?: Versteuerung }>(
  formData: T,
): T {
  const pflichtig = istSteuerfaehigerTyp(formData.objekt_typ) && formData.umsatzsteuer_pflichtig === true
  return {
    ...formData,
    umsatzsteuer_pflichtig: pflichtig,
    versteuerung: pflichtig && istVersteuerung(formData.versteuerung) ? formData.versteuerung : 'ist',
  }
}

/** Anzeige der Versteuerungsart. */
export function versteuerungLabel(v: Versteuerung | undefined): string {
  return v === 'soll' ? 'Soll-Versteuerung' : 'Ist-Versteuerung'
}
