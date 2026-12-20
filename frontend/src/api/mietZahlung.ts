import client from './client'
import type { Buchungsmethode } from './mietSollstellung'

/**
 * Miet-Zahlung (Mietbuchhaltung Stufe 4a, nur ZH/SEV-Objekte).
 *
 * Beträge liefert das Backend als String ("1428.00"), Daten als ISO; Beträge gehen als String hin.
 * Fehler: HTTP 400 mit Body {"error": "<Text>"} (Text kann mehrzeilig sein) —
 * lesbar machen über `apiFehler` aus ./fehler.
 */

/** 'bk_erstattung' = Gutschrift aus der Betriebskostenabrechnung (nicht manuell stornierbar, nur über das Storno der Abrechnung). */
export type MietZahlungQuelle = 'manuell' | 'ebanking' | 'lastschrift' | 'bk_erstattung'
export type MietZahlungStatus = 'aktiv' | 'storniert' | 'zurueckgegeben'

export interface MietZahlungZuordnung {
  id: string
  sollstellung_id: string
  opos_nr: string
  periode: string
  ba_nr: string
  ba_kuerzel: string
  betrag: string
  netto_teil: string
  ust_teil: string
  tilgungsstufe: number
  verrechnet_am: string | null
  storniert_am: string | null
}

export interface MietZahlung {
  id: string
  objekt_id: string
  personenkonto_id: string
  mietvertrag_id: string
  vertragsnummer: string
  mieter_name: string
  belegnr: string
  zahlungsdatum: string
  betrag: string
  betrag_zugeordnet: string
  /** An den Mieter ausgezahlter Teil (Guthaben-Auszahlung); `guthaben` = Betrag − zugeordnet − ausgezahlt. Optional für ältere Antworten/Mocks. */
  betrag_ausgezahlt?: string
  guthaben: string
  quelle: MietZahlungQuelle
  status: MietZahlungStatus
  kontoumsatz_id: string | null
  /** Nur bei quelle='lastschrift' gesetzt. */
  lastschrift_lauf_id?: string | null
  idempotenz_schluessel: string | null
  storniert_am: string | null
  storniert_grund: string | null
  storniert_von_name: string | null
  erstellt_am: string
  zuordnungen: MietZahlungZuordnung[]
}

export interface MietZahlungFilter {
  objekt?: string
  personenkonto?: string
  mietvertrag?: string
  status?: MietZahlungStatus
  von?: string
  bis?: string
}

export interface ZahlungseingangInput {
  bank_sachkonto_id: string
  /** Betrag als String ("1428.00", Punkt als Dezimaltrenner). */
  betrag: string
  /** ISO-Datum YYYY-MM-DD. */
  buchungsdatum: string
  buchungstext?: string
  /** Bestimmung des Mieters: gezielt zu tilgende Sollstellungen. */
  sollstellungs_ids?: string[]
  /** UUID je Dialogöffnung — verhindert Doppelbuchung bei Doppelklick/Wiederholung. */
  idempotenz_schluessel?: string
}

export interface MietVerrechnenInput {
  verrechnungsdatum?: string
  sollstellungs_ids?: string[]
}

export interface MietGuthabenZeile {
  zahlung_id: string
  personenkonto_id: string
  kontonummer: string
  mietvertrag_id: string
  vertragsnummer: string
  mieter_name: string
  zahlungsdatum: string
  betrag: string
  guthaben: string
  ust_satz: string | null
  buchungsmethode: Buchungsmethode
}

export interface MietGuthabenUebersicht {
  objekt_id: string
  stichtag: string
  guthaben: MietGuthabenZeile[]
  summe_guthaben: string
}

export interface MietOffenerPostenParams {
  objekt: string
  /** ISO-Datum; leer = heute (Backend-Default). */
  stichtag?: string
  nur_ueberfaellig?: boolean
}

export interface MietOffenerPosten {
  opos_nr: string
  sollstellung_id: string
  mietvertrag_id: string
  vertragsnummer: string
  mieter_name: string
  einheit_nr: string
  personenkonto_id: string
  periode: string
  faellig_am: string
  summe_brutto: string
  ist_betrag: string
  rest: string
  tage_ueberfaellig: number
  buchungsmethode: Buchungsmethode
  /** 'miete' | 'saldovortrag' (Stufe 4f-4) | 'mahngebuehr' | 'verzugszinsen' | 'ruecklastschriftgebuehr' (Stufe 4d); optional für ältere Antworten/Mocks. */
  typ?: string
}

export interface MietOpSummenZeile {
  anzahl: number
  summe_brutto: string
  ist_betrag: string
  rest: string
  rest_ueberfaellig: string
}

export interface MietOpMieterSumme extends MietOpSummenZeile {
  mietvertrag_id: string
  vertragsnummer: string
  mieter_name: string
  einheit_nr: string
  personenkonto_id: string
}

export interface MietOffenePostenAntwort {
  objekt_id: string
  stichtag: string
  nur_ueberfaellig: boolean
  posten: MietOffenerPosten[]
  summen_je_mieter: MietOpMieterSumme[]
  summe_gesamt: MietOpSummenZeile
}

/** Query-Parameter: nur gesetzte Werte, `nur_ueberfaellig` als "true"/"false". */
function opParams(p: MietOffenerPostenParams): Record<string, string> {
  const out: Record<string, string> = { objekt: p.objekt }
  if (p.stichtag) out.stichtag = p.stichtag
  if (p.nur_ueberfaellig) out.nur_ueberfaellig = 'true'
  return out
}

export const mietZahlungApi = {
  /** Zahlungseingang auf einem Mieterkonto (Tilgung nach Bestimmung des Mieters bzw. Tilgungsreihenfolge). */
  zahlungseingang: (personenkontoId: string, data: ZahlungseingangInput) =>
    client.post<MietZahlung>(`/personenkonten/${personenkontoId}/zahlungseingang/`, data).then(r => r.data),

  zahlungen: (params?: MietZahlungFilter) =>
    client.get<MietZahlung[]>('/miet-zahlungen/', { params }).then(r => r.data),

  zahlung: (id: string) =>
    client.get<MietZahlung>(`/miet-zahlungen/${id}/`).then(r => r.data),

  /** Ganze Zahlung stornieren (Begründung Pflicht). */
  stornieren: (id: string, grund: string) =>
    client.post<MietZahlung>(`/miet-zahlungen/${id}/stornieren/`, { grund }).then(r => r.data),

  /** Zuordnung aufheben: Betrag wird wieder Guthaben (Begründung Pflicht). */
  zuordnungAufheben: (id: string, grund: string) =>
    client.post<MietZahlung>(`/miet-zahlungen/${id}/zuordnung-aufheben/`, { grund }).then(r => r.data),

  /** Guthaben auf offene Posten verrechnen. */
  verrechnen: (id: string, data: MietVerrechnenInput = {}) =>
    client.post<MietZahlung>(`/miet-zahlungen/${id}/verrechnen/`, data).then(r => r.data),

  /** Guthaben auf Verträgen mit USt-Option (J2: USt-Behandlung mit Steuerberater abstimmen). */
  guthabenUebersicht: (params: { objekt: string; stichtag?: string }) =>
    client.get<MietGuthabenUebersicht>('/miet-zahlungen/guthaben-uebersicht/', {
      params: params.stichtag ? params : { objekt: params.objekt },
    }).then(r => r.data),

  offenePosten: (params: MietOffenerPostenParams) =>
    client.get<MietOffenePostenAntwort>('/miet-sollstellungen/offene-posten/', { params: opParams(params) })
      .then(r => r.data),

  /** CSV-Download (Semikolon, BOM) — Blob wie beim Buchungsjournal-Export. */
  offenePostenExport: (params: MietOffenerPostenParams) =>
    client.get<Blob>('/miet-sollstellungen/offene-posten-export/', {
      params: opParams(params),
      responseType: 'blob',
    }).then(r => r.data),
}
