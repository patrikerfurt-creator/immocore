/**
 * Reine Hilfsfunktionen für Objektanlage-Wizard Schritt 8 bei ZH/SEV (Mietverträge,
 * Spec MODUL_MIETBUCHHALTUNG.md 9a). Keine React-Abhängigkeit; Fachregeln und
 * Warnungen liegen im Backend, hier nur Formatwandlung und Anzeige.
 *
 * steps_data["8"] = { vertraege: WizardMietvertrag[] }, je Einheit höchstens ein Eintrag.
 */
import type { MietvertragFelderPayload } from '../../../api/mietvertraege'
import {
  baueFelderPayload, dezimalZuEingabe, leereFelderWerte, neuerStaffelKey, sortiereStaffeln,
  STANDARD_UST_SATZ, type MietvertragFelderWerte,
} from '../../mietvertraege/mietvertragFormular'

export interface WizardMietvertrag extends MietvertragFelderPayload {
  einheit_nr: string
  person_id: string
  /** Nur Anzeige (Review, Wiederöffnen); das Backend liest nur person_id. */
  person_name: string
}

export interface WizardEinheit {
  einheit_nr: string
  einheit_typ: string
  lage: string
}

export function ladeObjektTyp(stepsData: Record<string, unknown>): string {
  const s1 = (stepsData['1'] ?? stepsData['step_1'] ?? {}) as Record<string, unknown>
  return typeof s1.objekt_typ === 'string' ? s1.objekt_typ : ''
}

/** Mietobjekt (ZH/SEV)? Dann erfasst Schritt 8 Mietverträge, bei WEG Eigentumsverhältnisse. */
export function istMietobjekt(stepsData: Record<string, unknown>): boolean {
  const typ = ladeObjektTyp(stepsData)
  return typ === 'ZH' || typ === 'SEV'
}

/** Objekt „mit Steuer“ (Schritt 1)? Steuert das USt-Gate in den Vertragsfeldern. */
export function istObjektMitSteuer(stepsData: Record<string, unknown>): boolean {
  const s1 = (stepsData['1'] ?? stepsData['step_1'] ?? {}) as Record<string, unknown>
  return s1.umsatzsteuer_pflichtig === true
}

/** Einheiten aus Schritt 5 (Schlüssel wie das Backend: wohnungsbezeichnung). */
export function leseEinheiten(stepsData: Record<string, unknown>): WizardEinheit[] {
  const s5 = (stepsData['5'] ?? stepsData['step_5'] ?? {}) as Record<string, unknown>
  if (!Array.isArray(s5.einheiten)) return []
  return (s5.einheiten as Record<string, string>[]).map(e => ({
    einheit_nr: e.wohnungsbezeichnung ?? e.einheit_nr ?? '',
    einheit_typ: e.einheit_typ ?? '',
    lage: e.lage ?? '',
  }))
}

/** Eintrag im alten Eigentümer-/Hausgeld-Format (wird vom Backend für ZH/SEV abgewiesen). */
export function istAltesFormat(eintrag: unknown): boolean {
  return !!eintrag && typeof eintrag === 'object' && 'hausgeld_eintraege' in (eintrag as object)
}

/** Trennt gespeicherte Einträge in Mietverträge und die Anzahl verworfener Alt-Einträge. */
export function ladeVertraege(daten: Record<string, unknown>): { vertraege: WizardMietvertrag[]; verworfen: number } {
  const roh = Array.isArray(daten.vertraege) ? (daten.vertraege as Record<string, unknown>[]) : []
  const vertraege: WizardMietvertrag[] = []
  let verworfen = 0
  for (const v of roh) {
    if (istAltesFormat(v)) { verworfen += 1; continue }
    vertraege.push(v as unknown as WizardMietvertrag)
  }
  return { vertraege, verworfen }
}

/** Formularwerte aus einem gespeicherten Eintrag; ohne Steuer-Objekt wird die USt-Option zurückgesetzt. */
export function werteAusEintrag(v: WizardMietvertrag, objektMitSteuer: boolean): MietvertragFelderWerte {
  return {
    ...leereFelderWerte(),
    beginn: v.beginn ?? '',
    ende: v.ende ?? '',
    vertragsabschluss: v.vertragsabschluss ?? '',
    kaltmiete: dezimalZuEingabe(v.kaltmiete),
    nebenkosten_vorauszahlung: dezimalZuEingabe(v.nebenkosten_vorauszahlung),
    kaution: dezimalZuEingabe(v.kaution),
    staffeln: sortiereStaffeln(v.staffeln ?? []).map(s => ({
      key: neuerStaffelKey(), gueltig_ab: s.gueltig_ab, kaltmiete: dezimalZuEingabe(s.kaltmiete),
    })),
    kuendigungsverzicht_bis: v.kuendigungsverzicht_bis ?? '',
    umsatzsteuer_option: objektMitSteuer && v.umsatzsteuer_option === true,
    ust_satz: dezimalZuEingabe(v.ust_satz) || STANDARD_UST_SATZ,
  }
}

export function baueEintrag(
  einheitNr: string, person: { id: string; name: string }, werte: MietvertragFelderWerte,
): WizardMietvertrag {
  return {
    einheit_nr: einheitNr,
    person_id: person.id,
    person_name: person.name,
    ...baueFelderPayload(werte),
  }
}

/** Lokale Pflichtprüfung vor „Übernehmen“ (Fachprüfung bleibt im Backend). */
export function pruefeEintrag(
  mieterId: string, werte: MietvertragFelderWerte,
): { kopf: string[]; felder: Record<string, unknown> } {
  const kopf: string[] = []
  const felder: Record<string, unknown> = {}
  if (!mieterId) kopf.push('Bitte einen Mieter wählen.')
  if (!werte.beginn) felder.beginn = 'Bitte den Vertragsbeginn angeben.'
  if (!werte.kaltmiete.trim()) felder.kaltmiete = 'Bitte die Kaltmiete (Anfangsmiete) angeben.'
  return { kopf, felder }
}

export interface MietvertragZusammenfassung {
  einheit_nr: string
  mieter: string
  beginn: string
  kaltmiete: string
  ustOption: string
  verzicht: string
  staffelnAnzahl: number
}

export function fasseZusammen(v: WizardMietvertrag): MietvertragZusammenfassung {
  return {
    einheit_nr: v.einheit_nr,
    mieter: v.person_name || 'Person gewählt',
    beginn: v.beginn,
    kaltmiete: v.kaltmiete,
    ustOption: v.umsatzsteuer_option ? `Ja (${dezimalZuEingabe(v.ust_satz ?? '19.00')} %)` : 'Nein',
    verzicht: v.kuendigungsverzicht_bis ?? '',
    staffelnAnzahl: (v.staffeln ?? []).length,
  }
}
