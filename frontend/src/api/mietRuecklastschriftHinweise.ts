import client from './client'

/**
 * Hinweise auf Mieter-Rücklastschriften aus der camt.054 (Mietbuchhaltung Stufe 4f-1c).
 *
 * NUR Hinweise: es wird nichts gebucht. Das Bestätigen (Buchen) folgt in einer späteren Stufe.
 * Beträge liefert das Backend als String ("1428.00"), Daten als ISO. Fehler: HTTP 400/409 mit Body
 * {"error": "<Text>"} — lesbar machen über `apiFehler` aus ./fehler.
 * Die IBAN kommt maskiert (…1234); Rohdaten der Datei (Klarnamen) liefert das Backend nie.
 */

export type MietRlHinweisErgebnis =
  | 'eindeutig' | 'betrag_abweichend' | 'mehrdeutig' | 'bereits_zurueckgegeben'
  | 'storniert' | 'keine_lastschrift' | 'doppelt'

export type MietRlHinweisStatus = 'offen' | 'uebernommen' | 'verworfen'

export interface MietRlHinweisZahlung {
  id: string
  /** Belegnummer MZ-JJJJ-NNNNNN. */
  belegnr: string
  mieter_name: string
  vertragsnummer: string
  betrag: string
  status: string
}

export interface MietRlHinweisKandidat {
  zahlung_id: string
  belegnr: string | null
  vertragsnummer: string | null
  betrag: string
  status: string
  einzugsdatum: string
  in_frage: boolean
}

export interface MietRlHinweis {
  id: string
  import_log_id: string
  objekt: { id: string; bezeichnung: string } | null
  konto_iban_maskiert: string
  e2e: string
  r_code: string
  /** Nur Anzeige; leer bei unbekanntem Code. */
  r_code_text: string
  r_zusatzinfo: string
  betrag_original: string
  betrag_buchung: string
  gebuehr: string | null
  waehrung: string
  buchungsdatum: string | null
  valutadatum: string | null
  ergebnis: MietRlHinweisErgebnis
  ergebnis_anzeige: string
  begruendung: string
  status: MietRlHinweisStatus
  status_anzeige: string
  miet_zahlung: MietRlHinweisZahlung | null
  sollstellung: { id: string; opos_nr: string } | null
  kandidaten: MietRlHinweisKandidat[]
  verworfen_am: string | null
  verworfen_von_name: string | null
  verworfen_grund: string
  erstellt_am: string
}

export interface MietRlHinweisFilter {
  objekt?: string
  status?: MietRlHinweisStatus
  ergebnis?: MietRlHinweisErgebnis
  import_log?: string
}

export const mietRuecklastschriftHinweiseApi = {
  liste: (filter: MietRlHinweisFilter = {}) =>
    client.get<MietRlHinweis[]>('/miet-ruecklastschrift-hinweise/', { params: filter }).then(r => r.data),

  detail: (id: string) =>
    client.get<MietRlHinweis>(`/miet-ruecklastschrift-hinweise/${id}/`).then(r => r.data),

  /** Verwirft einen offenen Hinweis (Pflicht-Grund). Bucht nichts; 409, wenn nicht mehr „offen“. */
  verwerfen: (id: string, grund: string) =>
    client.post<MietRlHinweis>(`/miet-ruecklastschrift-hinweise/${id}/verwerfen/`, { grund }).then(r => r.data),
}
