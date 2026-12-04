import client from './client'

export type SonderumlageStatus = string

export interface SonderumlageRate {
  nr: number
  faellig_am: string
  anteil_prozent: string | number
}

export interface SonderumlageListItem {
  id: string
  objekt: { id: string; nummer: string | null }
  bezeichnung: string
  betrag_gesamt: string
  status: SonderumlageStatus
  status_display: string
  verteilerschluessel: { id: string; schluessel: string; bezeichnung: string }
  anzahl_raten: number
  anzahl_anteile: number
  erstellt_am: string
  erhoben_am: string | null
}

export interface SonderumlageAnteil {
  id: string
  einheit_nr_snapshot: string
  vs_wert_snapshot: string
  betrag_anteil: string
  eigentumsverhaeltnis_id: string | null
  person_name: string | null
}

export interface SonderumlageDetail extends SonderumlageListItem {
  raten: SonderumlageRate[]
  anteile: SonderumlageAnteil[]
  beschluss: string | null
  beschluss_datum: string | null
  beschluss_top: string | null
  sollstellungslauf_id: string | null
  serienlaeufe: Array<{ id: string; status: string }>
  kann_erheben: boolean
}

export interface SonderumlagePayload {
  objekt_id: string
  bezeichnung: string
  betrag_gesamt: string
  verteilerschluessel_id: string
  wirtschaftsjahr_id: string
  raten: Array<{ nr: number; faellig_am: string; anteil_prozent: string }>
}

export interface SonderumlageSimulation {
  anteile: Array<{ ev_id: string; einheit_nr: string; vs_wert: string; betrag_anteil: string; person_name?: string }>
  summe: string
  summe_gesamt: string
  ohne_ev: Array<{ einheit_nr: string; betrag_anteil: string }>
  raten: unknown
}

export interface SonderumlageBankdatei {
  lauf_id: string
  dateiname: string
  xml: string
  ohne_mandat: Array<{ ev_id: string; name: string }>
  anzahl_positionen: number
}

const BASIS = '/sonderumlagen'

export const sonderumlageApi = {
  list: (objektId: string) =>
    client.get<SonderumlageListItem[]>(`${BASIS}/`, { params: { objekt: objektId } }).then(r => r.data),
  get: (id: string) => client.get<SonderumlageDetail>(`${BASIS}/${id}/`).then(r => r.data),
  create: (payload: SonderumlagePayload) =>
    client.post<SonderumlageDetail>(`${BASIS}/`, payload).then(r => r.data),
  simulieren: (payload: Omit<SonderumlagePayload, 'bezeichnung'> & { bezeichnung?: string }) =>
    client.post<SonderumlageSimulation>(`${BASIS}/simulieren/`, payload).then(r => r.data),
  anschreiben: (id: string, version_id: string, empfaenger_filter?: Record<string, unknown>) =>
    client.post<{ serienlauf_id: string; status: string }>(
      `${BASIS}/${id}/anschreiben/`, { version_id, ...(empfaenger_filter ? { empfaenger_filter } : {}) },
    ).then(r => r.data),
  beschluss: (id: string, body: { beschluss_id: string } | { beschluss_datum: string; beschluss_top?: string }) =>
    client.post<SonderumlageDetail>(`${BASIS}/${id}/beschluss/`, body).then(r => r.data),
  erheben: (id: string) => client.post<SonderumlageDetail>(`${BASIS}/${id}/erheben/`).then(r => r.data),
  faelligkeiten: (id: string) =>
    client.get<Array<{ faellig_am: string; bankdatei_erzeugt: boolean }>>(`${BASIS}/${id}/faelligkeiten/`).then(r => r.data),
  bankdatei: (id: string, faellig_am: string) =>
    client.post<SonderumlageBankdatei>(`${BASIS}/${id}/bankdatei/`, { faellig_am }).then(r => r.data),
  stornieren: (id: string, grund: string) =>
    client.post<SonderumlageDetail>(`${BASIS}/${id}/stornieren/`, { grund }).then(r => r.data),
}

/** Liest die `detail`-Meldung einer 400-Antwort. */
export function apiFehler(e: unknown): string {
  const d = (e as { response?: { data?: { detail?: string } } })?.response?.data
  return d?.detail ?? (e instanceof Error ? e.message : 'Unbekannter Fehler')
}
