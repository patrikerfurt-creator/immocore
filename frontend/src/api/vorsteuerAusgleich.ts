import client from './client'

/**
 * API-Client Vorsteuer-Jahresausgleich ZH/SEV (Stufe 5c-4c/5c-5b, § 15 Abs. 4 UStG). FINANZWIRKSAM (Berichtigung der
 * Vorsteuer 1576 <-> Aufwandskonto zum 31.12.), aber ohne Logik im Client: das Frontend rechnet nicht, es zeigt Beträge an.
 *
 * Beträge und Quoten sind Dezimal-Texte (Punkt), Daten ISO. Fehler: 400 {error} (Parameter, Voraussetzung, Hindernis,
 * E5-/Wirtschaftsjahr-/Folgejahr-Sperre), 409 {error} (aktiver Ausgleich vorhanden, Vorschau veraltet, bereits storniert),
 * 404 — lesbar machen über `apiFehler` aus ./fehler.
 */

export type AusgleichStatus = 'verbucht' | 'storniert'
/** 'soll_1576' = Soll 1576 / Haben Aufwandskonto, 'haben_1576' = Soll Aufwandskonto / Haben 1576, null = keine Buchung. */
export type AusgleichRichtung = 'soll_1576' | 'haben_1576' | null

/** Eine Bewegung (Freigabe/Skonto) einer Rechnungsposition; alle Beträge mit Vorzeichen der Bewegung (Gutschrift/Skonto negativ). */
export interface AusgleichPosition {
  rechnung_id: string
  rechnungsnummer: string
  split_id: number | null
  position_index: number
  /** Backend: 'freigabe' | 'skonto'. */
  bewegung: string
  quote_jahr: number
  kontonummer: string
  ust_satz: string
  basis_ust: string
  quote_snapshot: string
  quote_endgueltig: string
  vst_gebucht: string
  vst_soll: string
  differenz: string
}

/** Nebenbuch-Zeile eines verbuchten Ausgleichs (Detail): zusätzlich `id` und `kontoname`. */
export interface AusgleichPositionGespeichert extends AusgleichPosition {
  id: string
  kontoname: string
}

/** Summe der Differenzen je (Aufwandskonto × Steuersatz) — eine Buchung 1576 <-> Aufwandskonto, wenn `differenz` ≠ 0. */
export interface AusgleichBuendel {
  kontonummer: string
  ust_satz: string
  differenz: string
  richtung: AusgleichRichtung
  betrag: string
  anzahl_positionen: number
}

export interface AusgleichVorjahr {
  jahr: number
  ausgleich_id: string
  quote_endgueltig: string
}

/** Antwort von GET vorsteuer-ausgleiche/vorschau/ — auch der Snapshot `ergebnis` eines verbuchten Ausgleichs (schreibt nichts). */
export interface AusgleichVorschau {
  objekt_id: string
  jahr: number
  /** Endquote des Jahres (aktiver endgültiger Schlüssel); null = keiner vorhanden. */
  endquote: string | null
  endquote_simuliert: boolean
  schluessel_id: string | null
  schluessel_quote: string | null
  summe_vst_gebucht: string
  summe_vst_soll: string
  summe_differenz: string
  anzahl_rechnungen: number
  positionen: AusgleichPosition[]
  buendel: AusgleichBuendel[]
  vorjahr_ausgleiche: AusgleichVorjahr[]
  algo_version: string
  vorschau_hash: string
  verbuchbar: boolean
  hindernisse: string[]
  hinweise: string[]
}

/** Kompakte Listenzeile (inkl. stornierter; `ersetzt_id` verweist bei Neuverbuchung auf den stornierten Vorgänger). */
export interface VorsteuerAusgleichListe {
  id: string
  objekt_id: string
  objekt_bezeichnung: string
  jahr: number
  status: AusgleichStatus
  schluessel_id: string
  quote_endgueltig: string
  summe_vst_gebucht: string
  summe_vst_soll: string
  summe_differenz: string
  anzahl_rechnungen: number
  anzahl_positionen: number
  belegnr: string
  ersetzt_id: string | null
  erstellt_von_name: string | null
  erstellt_am: string
  storniert_von_name: string | null
  storniert_am: string | null
  storno_grund: string
}

/** Buchung (Berichtigungsbein bzw. Gegenbuchung) eines Ausgleichs. */
export interface AusgleichBuchung {
  id: string
  belegnr: string
  buchungsdatum: string
  betrag: string
  /** Kontonummern (Text), Namen separat. */
  soll_konto: string
  soll_konto_name: string
  haben_konto: string
  haben_konto_name: string
  buchungstext: string
  status: string
  steuer_kz: string
  ust_satz: string | null
  storno_von_id: string | null
  ist_storno: boolean
}

export interface VorsteuerAusgleich extends VorsteuerAusgleichListe {
  vorschau_hash: string
  /** Snapshot der Vorschau zum Verbuchen (`AusgleichVorschau`); bei Altdaten ggf. unvollständig. */
  ergebnis: Partial<AusgleichVorschau>
  positionen: AusgleichPositionGespeichert[]
  buchungen: AusgleichBuchung[]
}

export interface AusgleichFilter {
  objekt?: string
  jahr?: number
  status?: AusgleichStatus
}

export interface AusgleichVorschauParams {
  /** Objekt-ID (UUID). */
  objekt: string
  jahr: number
}

export interface AusgleichVerbuchenEingabe {
  objekt: string
  jahr: number
  vorschau_hash: string
}

export const vorsteuerAusgleichApi = {
  /** Liste inkl. stornierter, absteigend nach Jahr und Erstellung. */
  liste: (params?: AusgleichFilter) =>
    client.get<VorsteuerAusgleichListe[]>('/vorsteuer-ausgleiche/', { params }).then(r => r.data),

  /** Detail mit Positionen (Nebenbuch), Buchungen und Ergebnis-Snapshot. */
  detail: (id: string) =>
    client.get<VorsteuerAusgleich>(`/vorsteuer-ausgleiche/${id}/`).then(r => r.data),

  /** Schreibt nichts. Hindernisse stehen als Liste in der 200-Antwort (`verbuchbar`); 400 nur bei ungültigen Parametern/Objekt. */
  vorschau: (params: AusgleichVorschauParams) =>
    client.get<AusgleichVorschau>('/vorsteuer-ausgleiche/vorschau/', { params }).then(r => r.data),

  /** Verbuchen mit dem Hash der Vorschau. 201: Detail. 409 bei veralteter Vorschau/bereits verbucht; 400 bei Hindernis/Sperre. */
  verbuchen: (data: AusgleichVerbuchenEingabe) =>
    client.post<VorsteuerAusgleich>('/vorsteuer-ausgleiche/verbuchen/', data).then(r => r.data),

  /** Storno mit Pflicht-Grund (Gegenbuchungen zum 31.12.). 200: Detail. */
  stornieren: (id: string, grund: string) =>
    client.post<VorsteuerAusgleich>(`/vorsteuer-ausgleiche/${id}/stornieren/`, { grund }).then(r => r.data),
}
