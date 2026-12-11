import client from './client'

/**
 * Hinweise auf Mieter-Rücklastschriften aus der camt.054 (Mietbuchhaltung Stufe 4f-1c).
 *
 * Liste/Detail/Verwerfen/Vorschau buchen nichts. Gebucht wird NUR durch `bestaetigen` (expliziter Klick im Dialog,
 * Stufe 4f-2). Es gibt kein Undo.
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

export type MietRlModus = 'buchen' | 'nur_verknuepfen'

export interface MietRlBestaetigenVorschauParams {
  zahlung_id?: string
  kontoumsatz_id?: string
}

export interface MietRlKontoRef {
  /** null bei Personenkonten (dann steht die Nummer in der Bezeichnung). */
  kontonummer: string | null
  bezeichnung: string
  personenkonto?: boolean
}

export interface MietRlBuchungszeile {
  art: 'kopf' | 'teilbuchung'
  belegnr: string
  buchungsdatum: string
  wirtschaftsjahr: number
  soll: MietRlKontoRef
  haben: MietRlKontoRef
  betrag: string
  steuer_kz: string
  ust_satz: string | null
  buchungstext: string
}

export interface MietRlWiederOffen {
  sollstellung_id: string
  opos_nr: string
  typ: string
  periode: string
  betrag: string
}

export interface MietRlKontoumsatzKandidat {
  id: string
  buchungsdatum: string
  betrag: string
  status: string
  verwendungszweck: string
  bankkonto: string
  /** false: das Backend lehnt den Umsatz ab (Buchungsdatum != Rücklastschriftdatum). */
  datum_passt: boolean
}

export interface MietRlGebuehrVorschau {
  erlaubt: boolean
  sperrgrund: string
  /** Bankgebühr laut camt.054 = Obergrenze; null = unbekannt (Eingabe, Beleg-Hinweis Pflicht). */
  obergrenze: string | null
  grund_code_vorbelegt: string | null
  grund_codes: string[]
  beleg_hinweis_vorschlag: string
  beleg_hinweis_pflicht: boolean
  default_aktiv: boolean
}

export interface MietRlBestaetigenVorschau {
  hinweis_id: string
  ergebnis: MietRlHinweisErgebnis
  status: MietRlHinweisStatus
  r_code: string
  zahlung: {
    id: string
    belegnr: string
    betrag: string
    zahlungsdatum: string
    status: string
    vertragsnummer: string
    mieter_name: string
  } | null
  zahlung_auswahl_erforderlich: boolean
  zahlung_kandidaten: MietRlHinweisKandidat[]
  modus_moeglich: MietRlModus[]
  kontoumsatz_pflicht: boolean
  grund_vorschlag: string
  ruecklastschrift_datum: string | null
  /** 'eingabe_noetig': der Hinweis hat kein Datum, der Benutzer muss eines angeben. */
  datum_quelle: 'buchungsdatum' | 'valutadatum' | 'eingabe_noetig'
  bank_sachkonto: { kontonummer: string; bezeichnung: string } | null
  buchungszeilen: MietRlBuchungszeile[]
  sollstellungen_wieder_offen: MietRlWiederOffen[]
  kontoumsatz_kandidaten: MietRlKontoumsatzKandidat[]
  kontoumsatz_vorgewaehlt: string | null
  mandat: { wird_gesperrt: boolean; referenz: string | null }
  gebuehr: MietRlGebuehrVorschau
  sperrgruende: string[]
  kann_bestaetigen: boolean
}

export interface MietRlBestaetigenGebuehr {
  /** Betrag als String ("4.50"). */
  betrag: string
  grund_code: string
  beleg_hinweis?: string
}

export interface MietRlBestaetigenBody {
  modus: MietRlModus
  zahlung_id?: string
  kontoumsatz_id?: string
  ohne_kontoumsatz_grund?: string
  grund?: string
  /** ISO-Datum, nur wenn der Hinweis kein Datum hat (datum_quelle 'eingabe_noetig'). */
  datum?: string
  gebuehr?: MietRlBestaetigenGebuehr
}

/** 200: der Hinweis plus Ergebnis der Bestätigung. */
export interface MietRlBestaetigenAntwort extends MietRlHinweis {
  modus: MietRlModus
  mandat_gesperrt: boolean
  mandat_referenz: string | null
}

export const mietRuecklastschriftHinweiseApi = {
  liste: (filter: MietRlHinweisFilter = {}) =>
    client.get<MietRlHinweis[]>('/miet-ruecklastschrift-hinweise/', { params: filter }).then(r => r.data),

  detail: (id: string) =>
    client.get<MietRlHinweis>(`/miet-ruecklastschrift-hinweise/${id}/`).then(r => r.data),

  /** Verwirft einen offenen Hinweis (Pflicht-Grund). Bucht nichts; 409, wenn nicht mehr „offen“. */
  verwerfen: (id: string, grund: string) =>
    client.post<MietRlHinweis>(`/miet-ruecklastschrift-hinweise/${id}/verwerfen/`, { grund }).then(r => r.data),

  /** Rein lesende Vorschau zum Bestätigen. `zahlung_id` bei mehrdeutigem Hinweis, `kontoumsatz_id` optional (Bank-Gegenkonto). */
  bestaetigenVorschau: (id: string, params: MietRlBestaetigenVorschauParams = {}) =>
    client
      .get<MietRlBestaetigenVorschau>(`/miet-ruecklastschrift-hinweise/${id}/bestaetigen-vorschau/`, { params })
      .then(r => r.data),

  /** FINANZWIRKSAM (modus 'buchen'): bucht die Rücklastschrift. 409 = Hinweis nicht mehr offen u. ä., 400 = fachlicher Fehler. */
  bestaetigen: (id: string, body: MietRlBestaetigenBody) =>
    client.post<MietRlBestaetigenAntwort>(`/miet-ruecklastschrift-hinweise/${id}/bestaetigen/`, body).then(r => r.data),
}
