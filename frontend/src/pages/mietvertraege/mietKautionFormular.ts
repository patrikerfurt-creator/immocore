/**
 * Reine Hilfsfunktionen der Kautionsstammdaten in der Mietvertrag-Maske (Stufe 4f-8c). Keine React-Abhängigkeit, keine Fachregeln:
 * § 551-Warnungen, Summenprüfung der Raten und alle Voraussetzungen prüft das Backend; hier nur Eingabe -> Payload.
 */
import type {
  KautionAendernEingabe, KautionAnlageart, KautionAnlegenEingabe, MietKautionDetail,
} from '../../api/mietKaution'
import {
  betragZuEingabe, kautionBetragEingabe, neueRateZeile, ratenPayload, type RateZeile,
} from '../buchhaltung/mietKaution'

export type RatenModus = 'keine' | 'vorschlag' | 'eigene'

export interface KautionFormWerte {
  soll: string
  wohnraum: boolean
  anlageart: KautionAnlageart
  /** Konto-ID des Bank-Sachkontos der Anlage ('' = keines). */
  bankKontoId: string
  iban: string
  institut: string
  kontonrText: string
  ratenModus: RatenModus
  raten: RateZeile[]
  /** Pflicht, wenn der Soll-Betrag nach der ersten Bewegung geändert wird. */
  grund: string
}

export const KAUTION_STAMMDATEN_HINWEIS =
  'Die § 551-Hinweise (Obergrenze, Raten, Zeitpunkt, Anlagekonto) sind nicht blockierend und werden nach dem Speichern anhand der '
  + 'gespeicherten Werte neu berechnet.'
export const KAUTION_GESPERRT_HINWEIS =
  'Die Kaution wird über die Mietkaution geführt (Soll-Betrag); das Feld „Kaution“ oben ist ein Spiegel davon und hier nicht mehr änderbar. '
  + 'Soll, Raten und Anlage ändern Sie im Abschnitt „Mietkaution“.'
export const KAUTION_WIZARD_HINWEIS =
  'Nur der Betrag wird hier erfasst. Raten, Anlageart/Anlagekonto und Wohnraum-Angaben pflegen Sie nach der Anlage am Mietvertrag '
  + '(Mietvertrag bearbeiten, Abschnitt „Mietkaution“).'

export function leereKautionWerte(): KautionFormWerte {
  return {
    soll: '', wohnraum: false, anlageart: 'bar_treuhand_sammel', bankKontoId: '', iban: '', institut: '', kontonrText: '',
    ratenModus: 'keine', raten: [], grund: '',
  }
}

/** Formular aus einer vorhandenen Kaution (Raten als eigene Zeilen); `bankKontoId` löst die Kontonummer in der Kontoliste auf. */
export function werteAusKaution(
  k: MietKautionDetail, konten: Array<{ id: string; kontonummer: string }>,
): KautionFormWerte {
  return {
    soll: betragZuEingabe(k.soll_betrag),
    wohnraum: k.wohnraum,
    anlageart: k.anlageart,
    bankKontoId: konten.find(c => c.kontonummer === k.anlage_bank_sachkonto_nr)?.id ?? '',
    iban: k.anlage_iban,
    institut: k.anlage_institut,
    kontonrText: k.anlage_kontonr_text,
    ratenModus: k.raten.length > 0 ? 'eigene' : 'keine',
    raten: k.raten.map(r => neueRateZeile(r.faellig_am, betragZuEingabe(r.betrag))),
    grund: '',
  }
}

function anlageFelder(w: KautionFormWerte) {
  return {
    anlageart: w.anlageart,
    anlage_bank_sachkonto: w.bankKontoId || null,
    anlage_iban: w.iban.replace(/\s/g, '').toUpperCase(),
    anlage_institut: w.institut.trim(),
    anlage_kontonr_text: w.kontonrText.trim(),
  }
}

/** Payload für die Anlage; `fehler` nicht leer = nicht senden. */
export function baueAnlegenPayload(
  mietvertragId: string, w: KautionFormWerte,
): { payload: KautionAnlegenEingabe | null; fehler: string[] } {
  const fehler: string[] = []
  const soll = kautionBetragEingabe(w.soll)
  if (soll === null) fehler.push('Bitte einen Soll-Betrag größer 0 angeben.')
  const payload: KautionAnlegenEingabe = { mietvertrag: mietvertragId, wohnraum: w.wohnraum, ...anlageFelder(w) }
  if (soll !== null) payload.soll_betrag = soll
  if (w.ratenModus === 'vorschlag') payload.raten_vorschlag = true
  if (w.ratenModus === 'eigene') {
    const r = ratenPayload(w.raten)
    fehler.push(...r.fehler)
    if (r.raten.length > 0) payload.raten = r.raten
  }
  return { payload: fehler.length === 0 ? payload : null, fehler }
}

/** Payload für die Änderung einer vorhandenen Kaution (Raten immer vollständig, `grund` nur wenn angegeben). */
export function baueAendernPayload(w: KautionFormWerte): { payload: KautionAendernEingabe | null; fehler: string[] } {
  const fehler: string[] = []
  const soll = kautionBetragEingabe(w.soll)
  if (soll === null) fehler.push('Bitte einen Soll-Betrag größer 0 angeben.')
  const payload: KautionAendernEingabe = { wohnraum: w.wohnraum, ...anlageFelder(w) }
  if (soll !== null) payload.soll_betrag = soll
  const r = ratenPayload(w.raten)
  fehler.push(...r.fehler)
  payload.raten = w.ratenModus === 'keine' ? [] : r.raten
  if (w.grund.trim()) payload.grund = w.grund.trim()
  return { payload: fehler.length === 0 ? payload : null, fehler }
}

/** Ändert sich der Soll-Betrag gegenüber der gespeicherten Kaution? (Dann Pflichtgrund nach der ersten Bewegung, Raten neu angeben.) */
export function sollGeaendert(w: KautionFormWerte, k: Pick<MietKautionDetail, 'soll_betrag'>): boolean {
  const neu = kautionBetragEingabe(w.soll)
  return neu !== null && Number(neu) !== Number(k.soll_betrag)
}
