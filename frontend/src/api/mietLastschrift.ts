import client from './client'
import type { MietZahlung } from './mietZahlung'

/**
 * Mieter-Lastschrift (Mietbuchhaltung Stufe 4c, nur ZH/SEV-Objekte).
 *
 * Beträge liefert das Backend als String ("1428.00"), Daten als ISO; Fehler: HTTP 400 mit Body
 * {"error": "<Text>"} (Text kann mehrzeilig sein) — lesbar machen über `apiFehler` aus ./fehler.
 *
 * WICHTIG: `erstellen` VERBUCHT sofort (Kopf Soll 13650 / Personenkonto, Ist-Teilbuchungen).
 */

export type MietLastschriftStatus = 'erstellt' | 'exportiert' | 'eingereicht' | string

/** Einziehbare Position (je Mietvertrag); nach dem Erstellen zusätzlich mit Zahlung/Buchung. */
export interface MietLastschriftPosition {
  mietvertrag_id: string
  vertragsnummer: string
  einheit_nr: string
  personenkonto_id: string
  sollstellung_ids: string[]
  opos_nrn: string[]
  /** Summe der offenen Restbeträge. */
  betrag: string
  end_to_end_id: string
  schuldner_name: string
  schuldner_iban: string
  schuldner_bic: string
  mandatsreferenz: string
  mandat_datum: string
  verwendungszweck: string
  faelligkeitsdatum: string
  /** FRST = Erstlastschrift, RCUR = Folgelastschrift. */
  seq_typ: 'FRST' | 'RCUR'
  kreditorkonto_iban?: string
  kreditorkonto_bic?: string
  /** Nur im gespeicherten Lauf (verbucht). */
  zahlung_id?: string
  buchung_id?: string
  belegnr?: string
}

/** Ohne Mandat / ausgeschlossen: je Mietvertrag mit Grund. */
export interface MietLastschriftAusschluss {
  mietvertrag_id: string
  vertragsnummer: string
  mieter: string
  einheit: string
  sollstellung_ids: string[]
  betrag: string
  grund_typ: string
  grund: string
}

export interface MietLastschriftKandidaten {
  objekt_id: string
  einzugsdatum: string
  positionen: MietLastschriftPosition[]
  ohne_mandat: MietLastschriftAusschluss[]
  ausgeschlossen: MietLastschriftAusschluss[]
  hinweise: string[]
  anzahl_positionen: number
  summe: string
  summe_ohne_mandat: string
  summe_ausgeschlossen: string
}

export interface MietLastschriftLauf {
  id: string
  objekt_id: string
  objekt_bezeichnung: string
  quelle: 'miete'
  bezeichnung: string
  /** = Einzugsdatum. */
  faelligkeitsdatum: string
  status: MietLastschriftStatus
  anzahl_positionen: number
  gesamt_summe: string
  positionen: MietLastschriftPosition[]
  ohne_mandat: MietLastschriftAusschluss[]
  ausgeschlossen: MietLastschriftAusschluss[]
  buchungen_erstellt: boolean
  buchungen_datum: string | null
  erstellt_am: string
  erstellt_von_name: string | null
}

export interface MietLastschriftErgebnis {
  anzahl_positionen: number
  summe: string
  ohne_mandat: MietLastschriftAusschluss[]
  ausgeschlossen: MietLastschriftAusschluss[]
}

export interface MietLastschriftErstellenAntwort {
  lauf: MietLastschriftLauf
  ergebnis: MietLastschriftErgebnis
}

export interface MietLastschriftKandidatenParams {
  objekt: string
  /** ISO-Datum YYYY-MM-DD. */
  einzugsdatum: string
  mietvertrag_ids?: string[]
}

export interface MietLastschriftErstellenInput {
  objekt: string
  einzugsdatum: string
  mietvertrag_ids?: string[]
}

export interface MietLastschriftLaeufeFilter {
  objekt?: string
  von?: string
  bis?: string
}

export interface MietRuecklastschriftInput {
  /** Begründung (Pflicht). */
  grund: string
  /** Bank-Sachkonto (Pflicht, nicht 13650). */
  bank_sachkonto_id: string
  /** ISO-Datum; leer = heute (Backend-Default). */
  datum?: string
  kontoumsatz_id?: string
}

export const mietLastschriftApi = {
  /** Vorschau (nur lesend): einziehbare Positionen, ohne Mandat, ausgeschlossen, Hinweise. */
  kandidaten: (p: MietLastschriftKandidatenParams) => {
    const params: Record<string, string> = { objekt: p.objekt, einzugsdatum: p.einzugsdatum }
    if (p.mietvertrag_ids && p.mietvertrag_ids.length > 0) params.mietvertrag_ids = p.mietvertrag_ids.join(',')
    return client.get<MietLastschriftKandidaten>('/miet-lastschriftlaeufe/kandidaten/', { params }).then(r => r.data)
  },

  laeufe: (params?: MietLastschriftLaeufeFilter) =>
    client.get<MietLastschriftLauf[]>('/miet-lastschriftlaeufe/', { params }).then(r => r.data),

  lauf: (id: string) =>
    client.get<MietLastschriftLauf>(`/miet-lastschriftlaeufe/${id}/`).then(r => r.data),

  /** Lauf bilden UND sofort verbuchen (201). */
  erstellen: (data: MietLastschriftErstellenInput) =>
    client.post<MietLastschriftErstellenAntwort>('/miet-lastschriftlaeufe/erstellen/', data).then(r => r.data),

  /** pain.008 als Blob; setzt den Lauf serverseitig auf "exportiert". */
  xmlDownload: (id: string) =>
    client.get<Blob>(`/miet-lastschriftlaeufe/${id}/xml/`, { responseType: 'blob' }).then(r => r.data),

  /** Rücklastschrift einer Lastschrift-Zahlung (quelle='lastschrift', status 'aktiv'). */
  ruecklastschrift: (zahlungId: string, data: MietRuecklastschriftInput) =>
    client.post<MietZahlung>(`/miet-zahlungen/${zahlungId}/ruecklastschrift/`, data).then(r => r.data),
}
