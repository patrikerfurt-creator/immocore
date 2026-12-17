import client from './client'

/**
 * Miet-Sollstellung (Mietbuchhaltung Stufe 3, nur ZH/SEV-Objekte).
 *
 * Beträge liefert das Backend als String ("1428.00"), Daten als ISO.
 * Fehler: HTTP 400 mit Body {"error": "<Text>"} (Text kann mehrzeilig sein) —
 * lesbar machen über `apiFehler` aus ./fehler.
 */

export type MietLaufStatus = 'commited' | 'storniert'
export type MietSollstellungStatus = 'offen' | 'teilbezahlt' | 'ausgeglichen' | 'ueberzahlt' | 'storniert'
export type Buchungsmethode = 'soll' | 'ist'

export interface MietLaufMeldung {
  art: 'fehler' | 'hinweis'
  mietvertrag_id: string
  vertragsnummer: string
  mieter: string
  einheit: string
  meldung: string
}

export interface MietLauf {
  id: string
  objekt_id: string
  objekt_bezeichnung: string
  periode: string
  status: MietLaufStatus
  anzahl: number
  summe_brutto: string
  fehler_details: MietLaufMeldung[]
  erstellt_am: string
  erstellt_von_name: string | null
  storniert_am: string | null
  storniert_von_name: string | null
  storniert_grund: string | null
}

export interface MietBerechnungPosition {
  ba_nr: string
  netto: string
  ust_satz: string | null
  ust_betrag: string
  brutto: string
}

export interface MietBerechnung {
  periode: string
  leistung_von: string
  leistung_bis: string
  tage_anteil: number
  tage_monat: number
  teilmonat: boolean
  positionen: MietBerechnungPosition[]
  summe_netto: string
  summe_ust: string
  summe_brutto: string
}

export interface MietSimulationVertrag {
  mietvertrag_id: string
  vertragsnummer: string
  mieter: string
  einheit: string
  status: 'ok' | 'hinweis' | 'fehler'
  meldung: string
  buchungsmethode: Buchungsmethode | null
  berechnung: MietBerechnung | null
}

export interface MietSimulation {
  objekt_id: string
  periode: string
  anzahl: number
  summe_netto: string
  summe_ust: string
  summe_brutto: string
  vertraege: MietSimulationVertrag[]
  fehler: MietLaufMeldung[]
  hinweise: MietLaufMeldung[]
}

export interface MietLaufErgebnis {
  lauf: MietLauf | null
  erzeugt: number
  fehler: MietLaufMeldung[]
  hinweise: MietLaufMeldung[]
}

export interface MietSollstellungPosition {
  id: string
  ba_nr: string
  ba_kuerzel: string
  erloeskonto_nr: string
  netto: string
  ust_satz: string | null
  ust_betrag: string
  brutto: string
  ist_betrag_split: string
}

export interface MietSollstellung {
  id: string
  opos_nr: string
  objekt_id: string
  mietvertrag_id: string
  vertragsnummer: string
  mieter_name: string
  einheit_nr: string
  einheit_bezeichnung: string
  personenkonto_id: string
  /** 'miete' | 'saldovortrag' | 'mahngebuehr' | 'verzugszinsen' | 'ruecklastschriftgebuehr' */
  typ: string
  periode: string
  leistung_von: string
  leistung_bis: string
  tage_anteil: number
  tage_monat: number
  faellig_am: string
  umsatzsteuer_option: boolean
  ust_satz: string | null
  objekt_ust_pflichtig: boolean
  versteuerung_objekt: string | null
  buchungsmethode: Buchungsmethode
  kaltmiete_monat: string
  nk_monat: string
  summe_netto: string
  summe_ust: string
  summe_brutto: string
  ist_betrag: string
  status: MietSollstellungStatus
  storniert_am: string | null
  storniert_von_name: string | null
  storniert_grund: string | null
  lauf_id: string | null
  erstellt_am: string
  positionen: MietSollstellungPosition[]
  /** Stufe 4d (Nebenforderungen); optional für ältere Antworten/Mocks. */
  mahnung_id?: string | null
  /** Rücklastschriftgebühr: Zahlung, deren Bankgebühr weiterbelastet wurde. */
  bezug_zahlung_id?: string | null
  gebuehr_kontoumsatz_id?: string | null
  grund_code?: string | null
  beleg_hinweis?: string | null
  /** Stufe 4f-4: Altsystem-Beleg/-Stand eines Saldovortrags (typ 'saldovortrag'). */
  vortrag_referenz?: string | null
  /** Stufe 4f-5: USt-Behandlung eines Saldovortrags ('' = steuerfrei, 'bei_zahlung', 'bereits_versteuert'). */
  vortrag_ust_behandlung?: '' | 'bei_zahlung' | 'bereits_versteuert' | null
  /** Zeitpunkt der Pflichtbestätigung (ISO) bei steuerpflichtigem Saldovortrag. */
  vortrag_ust_bestaetigt_am?: string | null
}

export interface MietLaufFilter {
  objekt?: string
  periode?: string
  status?: MietLaufStatus
}

export interface MietSollstellungFilter {
  objekt?: string
  mietvertrag?: string
  personenkonto?: string
  lauf?: string
  periode?: string
  status?: MietSollstellungStatus
}

export const mietSollstellungApi = {
  laeufe: (params?: MietLaufFilter) =>
    client.get<MietLauf[]>('/miet-laeufe/', { params }).then(r => r.data),

  /** Schreibt nichts — reine Vorschau je Mietvertrag. */
  simulieren: (data: { objekt: string; periode: string }) =>
    client.post<MietSimulation>('/miet-laeufe/simulieren/', data).then(r => r.data),

  /** Antwortet mit 200 auch bei Einzelfehlern (siehe `fehler`); objektweite Fehler = 400. */
  ausfuehren: (data: { objekt: string; periode: string }) =>
    client.post<MietLaufErgebnis>('/miet-laeufe/ausfuehren/', data).then(r => r.data),

  laufStornieren: (id: string, grund: string) =>
    client.post<MietLauf>(`/miet-laeufe/${id}/stornieren/`, { grund }).then(r => r.data),

  sollstellungen: (params?: MietSollstellungFilter) =>
    client.get<MietSollstellung[]>('/miet-sollstellungen/', { params }).then(r => r.data),

  sollstellungStornieren: (id: string, grund: string) =>
    client.post<MietSollstellung>(`/miet-sollstellungen/${id}/stornieren/`, { grund }).then(r => r.data),
}
