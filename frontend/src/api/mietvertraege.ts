import client from './client'

/**
 * Mietvertrag-API (Mietbuchhaltung Stufe 1, Spec §4.1/§4.1a).
 *
 * Dezimalwerte liefert das Backend als String ("500.00") und akzeptiert String
 * oder Zahl mit Punkt als Dezimaltrenner (kein Komma, kein Tausenderpunkt).
 * Datumswerte sind ISO-Strings (YYYY-MM-DD).
 */

export type MietvertragStatus = 'aktiv' | 'gekuendigt' | 'beendet'

export interface Mietstaffel {
  id?: string
  gueltig_ab: string
  kaltmiete: string
}

export type SchuldnerTyp = 'verbraucher' | 'unternehmer'

/** Betriebskosten Phase 6a: Wohnraum oder Gewerbe ('' = noch nicht bestätigt). */
export type MietverhaeltnisArt = '' | 'wohnraum' | 'gewerbe'
export type BKUmlageModell = 'abrechnung' | 'pauschale' | 'keine'

export interface Mietvertrag {
  id: string
  einheit: string
  mieter: string
  beginn: string
  ende: string | null
  kaltmiete: string
  nebenkosten_vorauszahlung: string
  umsatzsteuer_option: boolean
  ust_satz: string
  kaution: string
  status: MietvertragStatus
  /** Read-only, vom Backend vergeben (MV-<objektnummer>-<lfd4>). */
  vertragsnummer: string
  vertragsabschluss: string | null
  kuendigungsverzicht_bis: string | null
  /** Stufe 4d: Verbraucher/Unternehmer (Mahnwesen); null = noch nicht gepflegt. Optional für ältere Antworten/Mocks. */
  schuldner_typ?: SchuldnerTyp | null
  /** Stufe 4f-9: Opt-out von der Auto-Buchung Mieterzahlungen (Grund nur bei Ausschluss). Optional für ältere Antworten/Mocks. */
  autobuchung_ausgeschlossen?: boolean
  autobuchung_ausgeschlossen_grund?: string
  /** Betriebskosten (Phase 6a): Art wird nur per ausdrücklicher Bestätigung gesetzt; Vorschlag kommt aus dem Einheitentyp. Optional für ältere Antworten/Mocks. */
  mietverhaeltnis_art?: MietverhaeltnisArt
  mietverhaeltnis_art_bestaetigt_am?: string | null
  mietverhaeltnis_art_bestaetigt_von?: number | null
  mietverhaeltnis_art_vorschlag?: MietverhaeltnisArt
  bk_umlage_modell?: BKUmlageModell
  bk_alle_betrkv?: boolean
  /** IDs der vereinbarten BK-Kostenarten (Zusatzarten zu „alle nach BetrKV“ bzw. Einzelauswahl). */
  bk_kostenarten?: string[]
  staffeln: Mietstaffel[]
  /** Read-only, nicht blockierend. */
  warnungen: string[]
  /** Read-only; gesetzt, sobald ein Mieterkonto existiert (dann sind mieter/einheit gesperrt). */
  personenkonto_id: string | null
  personenkonto_nr: string | null
  /** Read-only Anzeigefelder. */
  mieter_name: string
  einheit_nr: string
  objekt_id: string
  objekt_bezeichnung: string
  objekt_nummer: string
  /** Read-only (Stufe 4c): aktives SEPA-Mandat dieses Vertrags vorhanden? Optional für ältere Antworten/Mocks. */
  sepa_mandat_aktiv?: boolean
  sepa_mandat?: MietvertragSepaMandat | null
}

/** Kurzinfo zum aktiven Mieter-Mandat (IBAN maskiert). */
export interface MietvertragSepaMandat {
  id: string
  mandatsreferenz: string
  iban_maskiert: string
  unterzeichnet_am: string
  sequence_type: 'RCUR' | 'FRST'
}

/** Vertragsfelder ohne Einheit/Mieter — gemeinsame Basis für Maske und Wizard (Schritt 8). */
export interface MietvertragFelderPayload {
  beginn: string
  ende?: string | null
  vertragsabschluss?: string | null
  kuendigungsverzicht_bis?: string | null
  kaltmiete: string
  nebenkosten_vorauszahlung: string
  kaution: string
  umsatzsteuer_option: boolean
  /** Nur bei umsatzsteuer_option=true gesendet. */
  ust_satz?: string
  staffeln: Array<{ gueltig_ab: string; kaltmiete: string }>
}

export interface MietvertragPayload extends MietvertragFelderPayload {
  einheit?: string
  mieter?: string
  status?: MietvertragStatus
  /** Stufe 4d: nur senden, wenn gewählt/geändert (null = Angabe zurücknehmen). */
  schuldner_typ?: SchuldnerTyp | null
  /** Stufe 4f-9: nur senden, wenn geändert (Anlegen: nur bei Ausschluss). Bei Ausschluss ist der Grund Pflicht (Formular). */
  autobuchung_ausgeschlossen?: boolean
  autobuchung_ausgeschlossen_grund?: string
  /**
   * Betriebskosten: `mietverhaeltnis_art` NUR senden, wenn der Nutzer ausdrücklich „Wohnraum bestätigen“ bzw. „Gewerbe bestätigen“
   * geklickt hat (das Backend setzt die Bestätigung serverseitig, sobald das Feld im Payload steht).
   */
  mietverhaeltnis_art?: Exclude<MietverhaeltnisArt, ''>
  bk_umlage_modell?: BKUmlageModell
  bk_alle_betrkv?: boolean
  bk_kostenarten?: string[]
}

export interface MietvertragWarnungenPayload {
  beginn: string
  ende?: string | null
  vertragsabschluss?: string | null
  kuendigungsverzicht_bis?: string | null
  kaltmiete?: string | null
  staffeln: Array<{ gueltig_ab: string; kaltmiete: string }>
}

export const mietvertraegeApi = {
  /** Filter: einheit, objekt, mieter (jeweils UUID). */
  list: (params?: Record<string, string>) =>
    client.get<Mietvertrag[]>('/mietvertraege/', { params }).then(r => r.data),
  get: (id: string) => client.get<Mietvertrag>(`/mietvertraege/${id}/`).then(r => r.data),
  create: (data: MietvertragPayload) =>
    client.post<Mietvertrag>('/mietvertraege/', data).then(r => r.data),
  update: (id: string, data: Partial<MietvertragPayload>) =>
    client.patch<Mietvertrag>(`/mietvertraege/${id}/`, data).then(r => r.data),
  delete: (id: string) => client.delete(`/mietvertraege/${id}/`),
  /** Zustandslose Live-Warnungen (schreibt nichts). */
  warnungen: (data: MietvertragWarnungenPayload) =>
    client.post<{ warnungen: string[] }>('/mietvertraege/warnungen/', data).then(r => r.data),
}

/** Eintrag der Personenzahl-Historie eines Mietvertrags (Personenschlüssel der BK-Abrechnung). */
export interface MietvertragPersonenEintrag {
  id: string
  vertrag: string
  gueltig_ab: string
  anzahl: number
}

/** Das ViewSet kennt nur Liste (`?mietvertrag=`), Anlegen und Löschen (400 bei Sperre durch eine BK-Abrechnung oder doppeltes Datum). */
export const mietvertragPersonenApi = {
  liste: (vertragId: string) =>
    client.get<MietvertragPersonenEintrag[]>('/mietvertrag-personen/', { params: { mietvertrag: vertragId } }).then(r => r.data),
  anlegen: (d: { vertrag: string; gueltig_ab: string; anzahl: number }) =>
    client.post<MietvertragPersonenEintrag>('/mietvertrag-personen/', d).then(r => r.data),
  loeschen: (id: string) => client.delete(`/mietvertrag-personen/${id}/`),
}
