import client from './client'

/**
 * API-Client Vorsteuer-Schlüssel ZH/SEV (Stufe 5c, § 15 Abs. 4 UStG).
 *
 * Stufe 5c-5a: LESEN der Vorschau (aktiver Schlüssel/Quote und Freischaltungs-Flag zu Objekt + Jahr) für die Rechnungserfassung
 * und die Freigabe. Stufe 5c-5b: Verwaltungsseite „Vorsteuer-Aufteilung“ (Liste inkl. Versionshistorie, Detail, Feststellen,
 * Stornieren). Der Schlüssel hat KEINE Buchungswirkung.
 * Es gibt hier keine Finanzlogik: Quoten und Beträge sind Dezimal-Texte (Punkt). Die Quote einer automatischen Feststellung
 * berechnet immer der Server (es wird dann keine Quote gesendet). Fehler: 400 {error} (Voraussetzung/Validierung), 409 {error}
 * (Zustandskonflikt: Schlüssel nicht mehr aktiv, endgültiger Schlüssel bei verbuchtem Jahresausgleich, Rechnungen verweisen
 * darauf), 404 — lesbar machen über `apiFehler` aus ./fehler.
 */

export type SchluesselArt = 'vorlaeufig' | 'endgueltig'
export type SchluesselHerkunft = 'auto' | 'manuell'
export type SchluesselMethode = 'flaeche' | 'flaeche_manuell' | 'umsatz' | 'sonstig'
export type SchluesselStatus = 'aktiv' | 'ersetzt' | 'storniert'

/** Berechnungs-Snapshot eines automatisch festgestellten Schlüssels (Backend `QuoteBerechnung.grundlage`); bei manuellen leer (`{}`). */
export interface SchluesselGrundlage {
  jahr?: number
  /** 'prognose' | 'ist'. */
  berechnungsmodus?: string
  stichtag?: string | null
  flaechenschluessel?: SchluesselFlaechenschluessel | null
  einheiten?: SchluesselEinheit[]
  hinweise?: string[]
}

/** Ein festgestellter Vorsteuer-Schlüssel (Quote in %, Dezimal-Text, z. B. „40.00“). */
export interface VorsteuerSchluessel {
  id: string
  objekt_id: string
  objekt_bezeichnung: string
  jahr: number
  art: SchluesselArt
  herkunft: SchluesselHerkunft
  methode: SchluesselMethode
  quote: string
  flaeche_steuerpflichtig_tage: string | null
  flaeche_gesamt_tage: string | null
  /** Berechnungs-Snapshot (je Einheit Fläche, steuerpflichtige Tage, Verträge; Modus, Stichtag, Hinweise). */
  grundlage: SchluesselGrundlage
  begruendung: string
  status: SchluesselStatus
  ersetzt_id: string | null
  storno_grund: string
  festgestellt_am: string
  erstellt_von_name: string | null
  erstellt_am: string
  storniert_von_name: string | null
  storniert_am: string | null
}

/** Eine Einheit der Flächenquote (Backend `_einheit_zeile`); Fläche als Dezimal-Text, `tage` = Tage des Jahres. */
export interface SchluesselEinheit {
  einheit_id: string
  einheit_nr: string
  flaechennummer: string
  flaeche: string | null
  /** 'jahr' (Wert des Wirtschaftsjahres) | 'zeitlos' (zeitloser Wert). */
  flaeche_quelle: string
  steuerpflichtige_tage: number
  tage: number
  vertrag_ids: string[]
}

/** Der verwendete Flächen-Verteilerschlüssel des Objekts. */
export interface SchluesselFlaechenschluessel {
  id: string
  schluessel: string
  bezeichnung: string
}

/** Ergebnis der Flächenquote (nur lesend). `quote === null`: keine automatische Quote (siehe `hindernisse`). */
export interface SchluesselBerechnung {
  jahr: number
  modus: string
  stichtag: string | null
  quote: string | null
  flaeche_steuerpflichtig_tage: string | null
  flaeche_gesamt_tage: string | null
  berechenbar: boolean
  flaechenschluessel: SchluesselFlaechenschluessel | null
  einheiten: SchluesselEinheit[]
  hindernisse: string[]
  hinweise: string[]
}

/** Vorschlag der vorläufigen Quote (konservatives Minimum aus Prognose und Endquote des Vorjahres). */
export interface SchluesselVorschlag {
  prognose_quote: string | null
  vorjahr_endquote: string | null
  vorschlag: string | null
}

/** Antwort von GET vorsteuer-schluessel/vorschau/ (schreibt nichts; auch bei ausgeschaltetem Flag lesbar). */
export interface SchluesselVorschau {
  objekt_id: string
  jahr: number
  art: SchluesselArt
  berechnung: SchluesselBerechnung
  vorschlag: SchluesselVorschlag
  /** Aktiver Schlüssel zu (Objekt, Jahr, Art) oder null. */
  aktiver_schluessel: VorsteuerSchluessel | null
  feststellbar: boolean
  feststellung_hindernisse: string[]
  /** Feature-Flag VORSTEUER_ANTEILIG_AKTIV: erst dann dürfen Quoten > 0 festgestellt und „anteilig“ freigegeben werden. */
  anteilig_freigeschaltet: boolean
}

export interface SchluesselVorschauParams {
  /** Objekt-ID (UUID). */
  objekt: string
  jahr: number
  art: SchluesselArt
  /** Prognose-Stichtag (YYYY-MM-DD); ohne Angabe rechnet das Backend mit heute, auf das Jahr begrenzt. */
  stichtag?: string
}

export interface SchluesselFilter {
  objekt?: string
  jahr?: number
  art?: SchluesselArt
  status?: SchluesselStatus
}

/**
 * Eingabe von POST vorsteuer-schluessel/feststellen/. `methode: 'flaeche'` = automatisch (KEINE `quote` senden, der Server
 * berechnet neu); `flaeche_manuell | umsatz | sonstig` = manuell (`quote` und `begruendung` mit mindestens 20 Zeichen Pflicht).
 */
export interface SchluesselFeststellenEingabe {
  objekt: string
  jahr: number
  art: SchluesselArt
  methode: SchluesselMethode
  quote?: string
  begruendung?: string
  stichtag?: string
}

export const vorsteuerSchluesselApi = {
  /**
   * Vorschau zu Objekt/Jahr/Art. Fehler: 400 {error} (z. B. ungültiges Jahr oder Objekt).
   * Für die Rechnungsmasken: `art: 'vorlaeufig'`, Jahr = Jahr des Buchungsdatums (Freigabe) bzw. Rechnungsdatums (Entwurf).
   */
  vorschau: (params: SchluesselVorschauParams) =>
    client.get<SchluesselVorschau>('/vorsteuer-schluessel/vorschau/', { params }).then(r => r.data),

  /** Liste inkl. ersetzter/stornierter Schlüssel (Versionshistorie), absteigend nach Jahr, Art, Erstellung. */
  liste: (params?: SchluesselFilter) =>
    client.get<VorsteuerSchluessel[]>('/vorsteuer-schluessel/', { params }).then(r => r.data),

  detail: (id: string) =>
    client.get<VorsteuerSchluessel>(`/vorsteuer-schluessel/${id}/`).then(r => r.data),

  /** Feststellen (ersetzt den bisher aktiven Schlüssel gleicher Art). 201: der neue Schlüssel. */
  feststellen: (data: SchluesselFeststellenEingabe) =>
    client.post<VorsteuerSchluessel>('/vorsteuer-schluessel/feststellen/', data).then(r => r.data),

  /** Storno eines aktiven Schlüssels mit Pflicht-Grund. 409 u. a. bei verbuchtem Jahresausgleich oder verweisenden Rechnungen. */
  stornieren: (id: string, grund: string) =>
    client.post<VorsteuerSchluessel>(`/vorsteuer-schluessel/${id}/stornieren/`, { grund }).then(r => r.data),
}
