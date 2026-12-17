import client from './client'
import type { Buchungsmethode, MietSollstellung } from './mietSollstellung'

/**
 * Saldovortrag Mieter (Mietbuchhaltung Stufe 4f-4a/4f-4b): Altbestand offener Mietforderungen je Vertrag.
 *
 * Stichtag = Monatserster, Beträge >= 0 (kein Guthaben-Vortrag, kein CSV-Import). Steuerfreie Verträge: wie 4f-4a,
 * KEINE USt-Felder senden (auch nicht leer/0; das Backend lehnt das mit 400 ab). Steuerpflichtige Verträge (4f-5):
 * `betrag_miete`/`betrag_nk` sind BRUTTO; nur bei eingeschaltetem Schalter (`ust_vortrag_aktiv` der Liste), mit
 * Pflichtbestätigung (`bestaetigung_ust` + `bestaetigung_behandlung`) bei der Anlage.
 * Beträge liefert das Backend als String ("1428.00"), Daten als ISO. Fehler: HTTP 400 mit Body
 * {"error": "<Text>"} (mehrzeilig möglich) bzw. Feld-Dict — lesbar machen über `apiFehler` aus ./fehler.
 *
 * Storno: vorhandener Endpunkt `mietSollstellungApi.sollstellungStornieren(id, grund)`
 * (nur solange keine Zahlung zugeordnet ist, d. h. ist_betrag = 0).
 */

/** Behandlung der USt eines Vortrags: '' = steuerfrei; Ist-Objekt 'bei_zahlung'; Soll-Objekt 'bereits_versteuert'. */
export type VortragUstBehandlung = '' | 'bei_zahlung' | 'bereits_versteuert'

/** Zeile „USt je Satz“ der Abstimmung (nur Vorträge mit Behandlung 'bei_zahlung'). */
export interface MietSaldovortragUstJeSatz {
  ust_satz: string
  netto: string
  ust: string
  brutto: string
}

/** Kontrollsummen der aktiven Saldovorträge; die 90080-Felder sind bei Ist-Objekten null. */
export interface MietSaldovortragAbstimmung {
  anzahl: number
  summe_miete: string
  summe_nk: string
  summe_gesamt: string
  summe_buchungen_90080: string | null
  abweichung: string | null
  /** Seit 4f-5a (optional für ältere Antworten/Mocks). */
  summe_netto?: string
  summe_ust?: string
  ust_je_satz?: MietSaldovortragUstJeSatz[]
  /** USt, die bei offenen 'bei_zahlung'-Vorträgen erst noch bei Zahlung entsteht. */
  ust_offen_ist?: string
  /** USt von Vorträgen, die im Altsystem schon angemeldet wurde (nicht gebucht). */
  summe_ust_bereits_versteuert?: string
}

export interface MietSaldovortragListe {
  abstimmung: MietSaldovortragAbstimmung
  /** Schalter „Saldovortrag für steuerpflichtige Verträge“ (Steuerberater-Freigabe); fehlt bei älteren Antworten = aus. */
  ust_vortrag_aktiv?: boolean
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
  /** Nur steuerpflichtiger Vertrag (sonst NIE senden): Steuersatz in % (Dezimal-String), Standard = Vertragssatz. */
  ust_satz?: string
  /** Nur steuerpflichtiger Vertrag: abweichende USt der Position Miete / Nebenkosten (Dezimal-String); sonst weglassen. */
  ust_miete?: string
  ust_nk?: string
  /** Nur bei der Anlage eines steuerpflichtigen Vertrags: Pflichtbestätigung (true). */
  bestaetigung_ust?: boolean
  /** Nur bei der Anlage eines steuerpflichtigen Vertrags: `bestaetigung_behandlung_erwartet` der Vorschau. */
  bestaetigung_behandlung?: Exclude<VortragUstBehandlung, ''>
}

export interface MietSaldovortragVorschauPosition {
  ba_nr: string
  bezeichnung: string
  betrag: string
  erloeskonto_nr: string
  /** Seit 4f-5a (optional): Brutto/Netto/USt der Position; `ust_rechnerisch` null bei steuerfreiem Vertrag. */
  brutto?: string
  netto?: string
  ust?: string
  ust_rechnerisch?: string | null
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
  /** Seit 4f-5a (alle optional; bei steuerfreiem Vertrag leer/null). */
  ust_satz?: string | null
  vortrag_ust_behandlung?: VortragUstBehandlung
  summe_netto?: string
  summe_ust?: string
  /** Nicht blockierende Hinweise des Backends (z. B. Satz weicht vom Vertragssatz ab). */
  warnungen?: string[]
  /** Text der Pflicht-Checkbox (nur steuerpflichtig). */
  bestaetigung_text?: string
  /** Wert für `bestaetigung_behandlung` bei der Anlage (nur steuerpflichtig). */
  bestaetigung_behandlung_erwartet?: VortragUstBehandlung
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
