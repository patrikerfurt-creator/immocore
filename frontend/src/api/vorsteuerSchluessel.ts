import client from './client'

/**
 * API-Client Vorsteuer-Schlüssel ZH/SEV (Stufe 5c, § 15 Abs. 4 UStG).
 *
 * Stufe 5c-5a braucht nur das LESEN der Vorschau (aktiver Schlüssel/Quote und Freischaltungs-Flag zu Objekt + Jahr) für die
 * Rechnungserfassung und die Freigabe. Die Verwaltungsseite (Liste, Feststellen, Stornieren) kommt in 5c-5b und erweitert
 * `vorsteuerSchluesselApi` um weitere Funktionen; die Typen unten sind dafür bereits vollständig (Antwortform des Backends).
 * Es gibt hier keine Finanzlogik: Quoten und Beträge sind Dezimal-Texte (Punkt) und werden nie vom Client gesetzt.
 */

export type SchluesselArt = 'vorlaeufig' | 'endgueltig'
export type SchluesselHerkunft = 'auto' | 'manuell'
export type SchluesselMethode = 'flaeche' | 'flaeche_manuell' | 'umsatz' | 'sonstig'
export type SchluesselStatus = 'aktiv' | 'ersetzt' | 'storniert'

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
  grundlage: Record<string, unknown>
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

/** Ergebnis der Flächenquote (nur lesend). `quote === null`: keine automatische Quote (siehe `hindernisse`). */
export interface SchluesselBerechnung {
  jahr: number
  modus: string
  stichtag: string | null
  quote: string | null
  flaeche_steuerpflichtig_tage: string | null
  flaeche_gesamt_tage: string | null
  berechenbar: boolean
  flaechenschluessel: Record<string, unknown> | null
  einheiten: Record<string, unknown>[]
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

export const vorsteuerSchluesselApi = {
  /**
   * Vorschau zu Objekt/Jahr/Art. Fehler: 400 {error} (z. B. ungültiges Jahr oder Objekt).
   * Für die Rechnungsmasken: `art: 'vorlaeufig'`, Jahr = Jahr des Buchungsdatums (Freigabe) bzw. Rechnungsdatums (Entwurf).
   */
  vorschau: (params: SchluesselVorschauParams) =>
    client.get<SchluesselVorschau>('/vorsteuer-schluessel/vorschau/', { params }).then(r => r.data),
}
