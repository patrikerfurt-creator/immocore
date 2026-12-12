import client from './client'
import type { Buchungsmethode, MietSollstellung } from './mietSollstellung'

/**
 * Saldovortrag Mieter (Mietbuchhaltung Stufe 4f-4a/4f-4b): Altbestand offener Mietforderungen je Vertrag.
 *
 * Nur steuerfreie Verträge, Stichtag = Monatserster, Beträge >= 0 (kein Guthaben-Vortrag, kein CSV-Import).
 * Beträge liefert das Backend als String ("1428.00"), Daten als ISO. Fehler: HTTP 400 mit Body
 * {"error": "<Text>"} (mehrzeilig möglich) bzw. Feld-Dict — lesbar machen über `apiFehler` aus ./fehler.
 *
 * Storno: vorhandener Endpunkt `mietSollstellungApi.sollstellungStornieren(id, grund)`
 * (nur solange keine Zahlung zugeordnet ist, d. h. ist_betrag = 0).
 */

/** Kontrollsummen der aktiven Saldovorträge; die 90080-Felder sind bei Ist-Objekten null. */
export interface MietSaldovortragAbstimmung {
  anzahl: number
  summe_miete: string
  summe_nk: string
  summe_gesamt: string
  summe_buchungen_90080: string | null
  abweichung: string | null
}

export interface MietSaldovortragListe {
  abstimmung: MietSaldovortragAbstimmung
  /** Aktive und stornierte Saldovorträge (Sollstellungen vom Typ 'saldovortrag'). */
  saldovortraege: MietSollstellung[]
}

export interface MietSaldovortragFilter {
  objekt?: string
  mietvertrag?: string
  status?: 'offen' | 'teilbezahlt' | 'ausgeglichen' | 'ueberzahlt' | 'storniert'
}

export interface MietSaldovortragEingabe {
  mietvertrag: string
  /** Monatserster (ISO). */
  stichtag: string
  /** Betrag Miete (BA 015), "0.00" wenn leer. */
  betrag_miete: string
  /** Betrag Nebenkosten-Vorauszahlung (BA 016), "0.00" wenn leer. */
  betrag_nk: string
  /** Altsystem-Beleg/-Stand, höchstens 60 Zeichen (nur bei der Anlage). */
  referenz?: string
  /** Optionaler Buchungstext (Soll-Methode), höchstens 200 Zeichen. */
  text?: string
}

export interface MietSaldovortragVorschauPosition {
  ba_nr: string
  bezeichnung: string
  betrag: string
  erloeskonto_nr: string
}

export interface MietSaldovortragBuchungszeile {
  soll: string
  haben: string
  betrag: string
  buchungsart: string
  steuer_kz: string
  buchungsdatum: string
  text: string
}

export interface MietSaldovortragVorschau {
  mietvertrag_id: string
  vertragsnummer: string
  objekt_id: string
  stichtag: string
  buchungsmethode: Buchungsmethode
  /** Wie `buchungsmethode`: 'soll' | 'ist'. */
  variante: Buchungsmethode
  betrag_miete: string
  betrag_nk: string
  summe: string
  positionen: MietSaldovortragVorschauPosition[]
  /** Nur Soll-Methode; bei Ist-Methode leer (keine Hauptbuchbuchung, Erlös erst bei Zahlung). */
  buchungszeilen: MietSaldovortragBuchungszeile[]
  /** Saldo des Mieterkontos nach dem Vortrag (negativ = offene Forderung). */
  saldo_nach_vortrag: string
  hinweise: string[]
}

export const mietSaldovortragApi = {
  liste: (params?: MietSaldovortragFilter) =>
    client.get<MietSaldovortragListe>('/miet-saldovortraege/', { params }).then(r => r.data),

  /** Schreibt nichts — Prüfung und Buchungsvorschau. */
  vorschau: (data: MietSaldovortragEingabe) =>
    client.post<MietSaldovortragVorschau>('/miet-saldovortraege/vorschau/', data).then(r => r.data),

  /** Antwort 201: die angelegte Sollstellung (typ 'saldovortrag'). */
  anlegen: (data: MietSaldovortragEingabe) =>
    client.post<MietSollstellung>('/miet-saldovortraege/', data).then(r => r.data),
}
