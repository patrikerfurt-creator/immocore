import { istSteuerfaehigerTyp } from './objektSteuer'

/**
 * Vermieterangaben am Objekt für das Abrechnungsdokument der Betriebskostenabrechnung (Mietbuchhaltung Stufe 6d-1/6e-4): nur ZH/SEV.
 * Bei WEG lehnt das Backend nicht-leere Werte ab; die Felder erscheinen dort nicht und werden beim Speichern geleert.
 */
export const VERMIETER_FELDER = ['vermieter_name', 'vermieter_anschrift', 'vermieter_steuernummer', 'vermieter_ust_idnr'] as const
export type VermieterFeld = typeof VERMIETER_FELDER[number]
export type VermieterWerte = Record<VermieterFeld, string>

export const VERMIETER_FELD_LABEL: Record<VermieterFeld, string> = {
  vermieter_name: 'Vermieter: Name (leistender Unternehmer)',
  vermieter_anschrift: 'Vermieter: Anschrift (mehrzeilig)',
  vermieter_steuernummer: 'Vermieter: Steuernummer',
  vermieter_ust_idnr: 'Vermieter: USt-IdNr.',
}
export const VERMIETER_HINWEIS = 'wird für steuerpflichtige BK-Abrechnungen benötigt'
export const VERMIETER_HINWEIS_LANG =
  `Name, Anschrift und Steuernummer oder USt-IdNr. des leistenden Unternehmers (§ 14 Abs. 4 UStG) – ${VERMIETER_HINWEIS}.`

/** Startwerte für das Bearbeiten-Formular (fehlende Angaben sind leer). */
export function vermieterWerteAus(o: Partial<Record<VermieterFeld, string | null>> | null | undefined): VermieterWerte {
  return {
    vermieter_name: o?.vermieter_name ?? '', vermieter_anschrift: o?.vermieter_anschrift ?? '',
    vermieter_steuernummer: o?.vermieter_steuernummer ?? '', vermieter_ust_idnr: o?.vermieter_ust_idnr ?? '',
  }
}

/** Die Vermieterfelder gibt es nur bei Miet-Objekttypen (ZH/SEV). */
export const zeigeVermieterFelder = (objektTyp: string | null | undefined): boolean => istSteuerfaehigerTyp(objektTyp)

/**
 * Objekt-Detailseite: bereinigt die zu sendenden Vermieterfelder. ZH/SEV: gekürzte Werte. WEG: vorhandene Felder werden geleert, damit ein
 * Typwechsel nicht an der Backend-Regel „bei WEG leer“ scheitert; ohne Felder im Formular bleibt alles unverändert.
 */
export function bereinigeVermieterFelder<T extends { objekt_typ?: string } & Partial<Record<VermieterFeld, string>>>(formData: T): T {
  const ergebnis = { ...formData }
  const mietTyp = zeigeVermieterFelder(formData.objekt_typ)
  for (const f of VERMIETER_FELDER) {
    if (ergebnis[f] === undefined) continue
    ;(ergebnis as Record<string, unknown>)[f] = mietTyp ? (ergebnis[f] ?? '').trim() : ''
  }
  return ergebnis
}
