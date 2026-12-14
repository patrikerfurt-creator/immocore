import client from './client'

/**
 * USt-Voranmeldung ZH/SEV (Mietbuchhaltung Stufe 5a): Auswertung, Vorschau, Verbuchen, Storno, Berichtigung
 * und Zahlungen ans/vom Finanzamt.
 *
 * Beträge liefert das Backend als Dezimal-Text ("1190.00"), Daten als ISO ("2027-01-31"). Das Frontend rechnet
 * nicht: Beträge werden nur angezeigt. Fehler: HTTP 400 (Voraussetzung/Validierung) bzw. 409 (Zustandskonflikt,
 * z. B. veralteter `vorschau_hash`, bereits verbucht, schon storniert) mit Body {"error": "<Text>"} —
 * lesbar machen über `apiFehler` aus ./fehler.
 *
 * Eine Finanzamt-Zahlung wird NICHT hier angelegt, sondern im E-Banking (`buchungs_typ: 'ust_finanzamt'`).
 */

export type UStAbstimmungStatus = 'ok' | 'warnung' | 'fehler'
export type UStZeilenArt = 'kennzahl' | 'davon' | 'beitrag' | 'info'
export type UStZeitraumArt = 'monat' | 'quartal'
export type UStVoranmeldungStatus = 'verbucht' | 'storniert'
export type UStFinanzamtZahlungStatus = 'aktiv' | 'storniert'

export interface UStZeile {
  kz: string
  bezeichnung: string
  art: UStZeilenArt
  /** Bei Kennzahlen auf volle Euro abgerundet (wie im Formular). */
  bemessungsgrundlage: string | null
  bemessungsgrundlage_exakt: string | null
  /** Gebuchte Umsatzsteuer (Cent). */
  steuer: string | null
  steuer_elster: string | null
  ust_satz: string | null
  quelle: string
}

export interface UStAbstimmung {
  /** 1-5 (6 = Nachmeldungen, nur bei verbuchter Voranmeldung). */
  nummer: number
  kennung: string
  titel: string
  status: UStAbstimmungStatus
  text: string
  betrag: string | null
}

export interface UStJ2Zeile {
  objekt_id: string
  objekt: string
  mietvertrag_id: string
  vertragsnummer: string
  mieter: string
  /** 'guthaben' | 'vorauszahlung_kuenftige_sollstellung' */
  art: string
  ust_satz: string
  brutto: string
  rechnerische_ust: string
}

/** J2-Hinweisblock: NICHT in den Kennzahlen enthalten (rechtlich ungeklärt, Steuerberater). */
export interface UStJ2Block {
  stichtag: string
  hinweis: string
  ist: UStJ2Zeile[]
  soll: UStJ2Zeile[]
  summe_ust_ist: string
  summe_ust_soll: string
}

export interface UStNachmeldung {
  va_id: string
  zeitraum_von: string
  zeitraum_bis: string
  art: 'buchung' | 'abweichung'
  text: string
  betrag: string | null
  buchung_id: string | null
}

export interface UStObjektInfo {
  id: string
  bezeichnung: string
  objektnummer: string
  objekt_typ: string
  umsatzsteuer_pflichtig: boolean
  versteuerung: string
}

export interface UStAuswertung {
  objekte: UStObjektInfo[]
  von: string
  bis: string
  zeitraum_art: UStZeitraumArt
  zeilen: UStZeile[]
  abstimmungen: UStAbstimmung[]
  nachmeldungen: UStNachmeldung[]
  j2: UStJ2Block
  hinweise: string[]
  warnungen: string[]
  /** Offene Fragen an den Steuerberater (S1-S6, J2). */
  offene_fragen: string[]
  /** Abgabefrist (10. Folgemonat), nur Anzeige. */
  frist: string
  frist_dauerfristverlaengerung: string
}

export interface UStAuswertungParams {
  objekt: string
  von: string
  bis: string
}

export interface UStVorschau {
  auswertung: UStAuswertung
  vorschau_hash: string
  ust_betrag: string
  vorsteuer_betrag: string
  /** USt minus Vorsteuer; negativ = Erstattung. */
  zahllast: string
  verbuchbar: boolean
  hindernisse: string[]
  hinweise: string[]
}

export interface UStVoranmeldung {
  id: string
  objekt_id: string
  objekt_bezeichnung: string
  zeitraum_von: string
  zeitraum_bis: string
  zeitraum_art: UStZeitraumArt
  versteuerung: string
  status: UStVoranmeldungStatus
  berichtigung: boolean
  ersetzt_id: string | null
  /** Unveränderlicher Snapshot der Auswertung zum Verbuchen. */
  kennzahlen: UStAuswertung
  ust_betrag: string
  vorsteuer_betrag: string
  zahllast: string
  /** Zahllast minus aktive Finanzamt-Zahlungen; positiv = noch zu zahlen, negativ = Erstattung offen, storniert = 0. */
  offener_betrag: string
  vorschau_hash: string
  erstellt_von_name: string | null
  erstellt_am: string
  storniert_von_name: string | null
  storniert_am: string | null
  storno_grund: string
}

/** Antwort des Stornos: die Voranmeldung, ggf. mit Warnung zu bestehenden aktiven Finanzamt-Zahlungen. */
export interface UStVoranmeldungStornoAntwort extends UStVoranmeldung {
  hinweise?: string[]
}

export interface UStVoranmeldungFilter {
  objekt?: string
  status?: UStVoranmeldungStatus
}

export interface UStVoranmeldungVerbuchenEingabe {
  objekt: string
  von: string
  bis: string
  vorschau_hash: string
  berichtigung?: boolean
}

export interface UStFinanzamtZahlung {
  id: string
  objekt_id: string
  zeitraum_von: string
  zeitraum_bis: string
  kontoumsatz_id: string | null
  buchung_id: string | null
  /** Positiv = Zahlung ans Finanzamt, negativ = Erstattung. */
  betrag: string
  art: 'zahlung' | 'erstattung'
  datum: string
  status: UStFinanzamtZahlungStatus
  storno_buchung_id: string | null
  storniert_von_name: string | null
  storniert_am: string | null
  storno_grund: string
  erstellt_von_name: string | null
  erstellt_am: string
}

export interface UStFinanzamtZahlungFilter {
  objekt?: string
  zeitraum_von?: string
  status?: UStFinanzamtZahlungStatus
}

export const ustVoranmeldungApi = {
  /** Auswertung (lesend) für ein Objekt und einen Zeitraum. */
  auswertung: (params: UStAuswertungParams) =>
    client.get<UStAuswertung>('/ust-voranmeldungen/auswertung/', { params }).then(r => r.data),

  /** CSV-Download der Auswertung (Semikolon, BOM) — Blob wie bei den anderen Exporten. */
  auswertungExport: (params: UStAuswertungParams) =>
    client.get<Blob>('/ust-voranmeldungen/auswertung-export/', { params, responseType: 'blob' }).then(r => r.data),

  /** Schreibt nichts: Auswertung, Verrechnungsbeträge, `vorschau_hash` und Hindernisse (genau ein Objekt). */
  vorschau: (params: UStAuswertungParams) =>
    client.get<UStVorschau>('/ust-voranmeldungen/vorschau/', { params }).then(r => r.data),

  liste: (params?: UStVoranmeldungFilter) =>
    client.get<UStVoranmeldung[]>('/ust-voranmeldungen/', { params }).then(r => r.data),

  detail: (id: string) =>
    client.get<UStVoranmeldung>(`/ust-voranmeldungen/${id}/`).then(r => r.data),

  /** Verbuchen (Soll 1776 / Haben 1780). 201; 409 bei veraltetem Hash. */
  verbuchen: (data: UStVoranmeldungVerbuchenEingabe) =>
    client.post<UStVoranmeldung>('/ust-voranmeldungen/', data).then(r => r.data),

  /** Storno mit Pflicht-Grund; die Antwort kann `hinweise` zu aktiven Finanzamt-Zahlungen enthalten. */
  stornieren: (id: string, grund: string) =>
    client.post<UStVoranmeldungStornoAntwort>(`/ust-voranmeldungen/${id}/stornieren/`, { grund }).then(r => r.data),

  /** Berichtigung = Storno + Neuverbuchung atomar. 201: die neue Voranmeldung. */
  berichtigen: (id: string, grund: string, vorschau_hash: string) =>
    client.post<UStVoranmeldung>(`/ust-voranmeldungen/${id}/berichtigen/`, { grund, vorschau_hash }).then(r => r.data),
}

export const ustFinanzamtZahlungApi = {
  liste: (params?: UStFinanzamtZahlungFilter) =>
    client.get<UStFinanzamtZahlung[]>('/ust-finanzamt-zahlungen/', { params }).then(r => r.data),

  /** Storno mit Pflicht-Grund (Gegenbuchung zum Originaldatum, Kontoumsatz wieder buchbar). */
  stornieren: (id: string, grund: string) =>
    client.post<UStFinanzamtZahlung>(`/ust-finanzamt-zahlungen/${id}/stornieren/`, { grund }).then(r => r.data),
}
