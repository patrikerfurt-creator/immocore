import client from './client'

/**
 * Guthaben-Auszahlung an Mieter ZH/SEV (Mietbuchhaltung, Stufe GA): Client für `/api/v1/miet-guthaben-auszahlungen/`.
 *
 * Die Auszahlung DOKUMENTIERT eine bereits ausgeführte Überweisung (kein pain.001): Soll Personenkonto / Haben Bank, Beleg ist ein
 * ausgehender Kontoumsatz oder (ohne Kontoumsatz) eine Pflichtbegründung. Beträge liefert das Backend als String ("50.00"),
 * Daten als ISO.
 *
 * Fehler: 400 `{error, fehlercode[, hindernisse]}` (Validierung/Hindernisse), 409 (Zustandskonflikt: Schalter aus
 * `schalter_aus`, `ust_schalter_aus`, veraltete Vorschau `veraltet`, `ku_verbucht`, `bereits_storniert`, `quelle_nicht_aktiv`),
 * 404 — lesbar machen über `auszahlungFehlertext` (pages/buchhaltung/miet/guthabenAuszahlung).
 *
 * Vorschau, Liste, Kandidaten und Abstimmung sind immer offen und liefern den Schalterstand; Buchen und Stornieren antworten 409, solange
 * `schalter.frei` false ist (Umgebungsschalter ODER harte Code-Sperre) — es gibt keine Umgehung.
 */

export type AuszahlungStatus = 'aktiv' | 'storniert'

/** Schalterstand: `frei` = Buchen/Stornieren möglich; `grund` = Text, warum nicht (null, wenn frei). */
export interface AuszahlungSchalter {
  /** Umgebungsschalter `MIET_GUTHABEN_AUSZAHLUNG_AKTIV`. */
  aktiv: boolean
  /** Schalter `MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV` (Überzahlungen steuerpflichtiger Verträge). */
  ust_aktiv: boolean
  /** Harte Code-Freigabe. */
  freigegeben: boolean
  frei: boolean
  grund: string | null
}

/** Hindernis oder Warnung der Vorschau (`schwere` = `art` = 'hindernis' | 'warnung'). */
export interface AuszahlungHinweis {
  code: string
  schwere?: 'hindernis' | 'warnung'
  art?: 'hindernis' | 'warnung'
  konto?: string | null
  meldung: string
  zahlung_id?: string
}

export interface AuszahlungTeilVorschau {
  zahlung_id: string
  zahlungsdatum: string
  quelle: string
  belegnr: string
  guthaben_vorher: string
  betrag: string
  guthaben_nachher: string
}

export interface AuszahlungBuchungszeile {
  soll: string
  haben: string
  betrag: string
  buchungsart: string
  steuer_kz: string
  buchungsdatum: string
  text: string
}

export interface AuszahlungEmpfaenger {
  iban: string
  name: string
  verwendungszweck_vorschlag: string
  /** Fremde IBAN, mit Begründung zugelassen. */
  abweichend: boolean
}

export interface AuszahlungVorschau {
  personenkonto_id: string
  kontonummer: string
  objekt_id: string
  mietvertrag_id: string | null
  vertragsnummer: string
  mieter_name: string
  betrag: string | null
  datum: string | null
  wirtschaftsjahr: number | null
  kontoumsatz_id: string | null
  ohne_kontoumsatz_grund: string
  bank_konto: string | null
  teile: AuszahlungTeilVorschau[]
  auszahlbar_gesamt: string
  offene_posten_faellig: string
  buchungszeilen: AuszahlungBuchungszeile[]
  empfaenger: AuszahlungEmpfaenger
  /** Guthaben stammt (auch) aus Zahlungen auf einem Vertrag mit USt-Option (außer BK-Gutschrift): braucht den USt-Schalter. */
  ust_noetig: boolean
  trotz_offener_posten: boolean
  hindernisse: AuszahlungHinweis[]
  warnungen: AuszahlungHinweis[]
  ausfuehrbar: boolean
  schalter: AuszahlungSchalter
  vorschau_hash: string
}

/** Eingabe von Vorschau und Buchen. Mit `kontoumsatz` (Ausgang) gelten Betrag und Datum des Umsatzes. */
export interface AuszahlungEingabe {
  personenkonto: string
  betrag?: string | null
  datum?: string | null
  kontoumsatz?: string | null
  /** Pflicht ohne Kontoumsatz: Bank-Sachkonto (18xxx/Kasse, nie das Kautionskonto). */
  bank_sachkonto?: string | null
  /** Pflicht ohne Kontoumsatz, mindestens 10 Zeichen. */
  ohne_kontoumsatz_grund?: string
  /** Nur diese Quellzahlungen (FIFO, letzter Teil anteilig). */
  zahlung_ids?: string[] | null
  /** Pflicht bei Hindernis `empfaenger_fremd`, mindestens 10 Zeichen. */
  abweichender_empfaenger_begruendung?: string
  /** Bestätigung bei Hindernis `offene_posten`. */
  trotz_offener_posten?: boolean
}

export interface AuszahlungAnlegenEingabe extends AuszahlungEingabe {
  /** Pflicht (aus der Vorschau): veraltet = 409 `veraltet`. */
  vorschau_hash: string
  /** UUID je Dialogöffnung: Wiederholung bucht nicht doppelt (200 mit derselben Auszahlung). */
  idempotenz_schluessel?: string | null
}

export interface AuszahlungTeil {
  id: string
  zahlung_id: string
  zahlungsdatum: string
  quelle: string
  belegnr: string
  betrag: string
}

export interface MietGuthabenAuszahlung {
  id: string
  objekt_id: string
  personenkonto_id: string
  kontonummer: string
  mietvertrag_id: string
  vertragsnummer: string
  mieter_name: string
  betrag: string
  datum: string
  kontoumsatz_id: string | null
  ohne_kontoumsatz_grund: string
  empfaenger_iban: string
  empfaenger_name: string
  verwendungszweck: string
  abweichender_empfaenger_begruendung: string
  trotz_offener_posten: boolean
  buchung_id: string
  belegnr: string
  status: AuszahlungStatus
  storniert_am: string | null
  storno_grund: string
  storno_buchung_id: string | null
  ruecklauf_kontoumsatz_id: string | null
  idempotenz_schluessel: string | null
  erstellt_am: string
  erstellt_von_name: string | null
  storniert_von_name: string | null
  teile: AuszahlungTeil[]
}

export interface AuszahlungStornoEingabe {
  /** Mindestens 10 Zeichen. */
  grund: string
  /** Optional: Rücklauf-Eingang (offen, genau der Auszahlungsbetrag, gleiches Bankkonto). */
  ruecklauf_kontoumsatz?: string | null
}

export interface AuszahlungStornoAntwort extends MietGuthabenAuszahlung {
  /** z. B. `ruecklauf_iban_abweichend`. */
  warnungen: AuszahlungHinweis[]
}

/** Abstimmung A-GA1 (nur Hinweise): Eintrag wie `bk_abstimmung`. */
export interface AuszahlungAbstimmungEintrag {
  kennung: string
  titel: string
  status: 'ok' | 'hinweis'
  text: string
  /** Abweichung. */
  betrag: string | null
}

export interface AuszahlungListe {
  schalter: AuszahlungSchalter
  auszahlungen: MietGuthabenAuszahlung[]
  /** Nur mit Filter `objekt`. */
  abstimmung?: AuszahlungAbstimmungEintrag[]
}

export interface AuszahlungListeFilter {
  personenkonto?: string
  objekt?: string
}

export interface AuszahlungKandidat {
  personenkonto_id: string
  kontonummer: string
  mietvertrag_id: string
  vertragsnummer: string
  mieter_name: string
  /** Auszahlbares Guthaben zum Umsatzdatum (>= |Betrag| des Umsatzes). */
  guthaben: string
}

export interface AuszahlungKandidatenAntwort {
  schalter: AuszahlungSchalter
  kandidaten: AuszahlungKandidat[]
}

export interface AuszahlungAbstimmungAntwort {
  objekt_id: string
  abstimmung: AuszahlungAbstimmungEintrag[]
}

const BASIS = '/miet-guthaben-auszahlungen'

export const mietGuthabenAuszahlungApi = {
  /** Vorschau: schreibt nichts, prüft keinen Schalter (zeigt ihn nur), meldet Hindernisse statt sie zu werfen. */
  vorschau: (data: AuszahlungEingabe) =>
    client.post<AuszahlungVorschau>(`${BASIS}/vorschau/`, data).then(r => r.data),

  /** Bucht die Auszahlung (`vorschau_hash` Pflicht). 201; bei Wiederholung desselben Idempotenzschlüssels 200 mit derselben Auszahlung. */
  anlegen: (data: AuszahlungAnlegenEingabe) =>
    client.post<MietGuthabenAuszahlung>(`${BASIS}/`, data).then(r => r.data),

  /** Liste (neueste zuerst) mit Schalterstand; mit `objekt` zusätzlich die Abstimmung A-GA1. */
  liste: (params?: AuszahlungListeFilter) =>
    client.get<AuszahlungListe>(`${BASIS}/`, { params }).then(r => r.data),

  detail: (id: string) =>
    client.get<MietGuthabenAuszahlung>(`${BASIS}/${id}/`).then(r => r.data),

  /** Storno (Grund Pflicht, mindestens 10 Zeichen); optional Rücklauf-Kontoumsatz. Antwort enthält `warnungen`. */
  stornieren: (id: string, data: AuszahlungStornoEingabe) =>
    client.post<AuszahlungStornoAntwort>(`${BASIS}/${id}/stornieren/`, data).then(r => r.data),

  /** Mieterkonten des Objekts mit IBAN-Treffer und ausreichendem Guthaben zu einem ausgehenden Kontoumsatz. */
  kandidaten: (kontoumsatz: string) =>
    client.get<AuszahlungKandidatenAntwort>(`${BASIS}/kandidaten/`, { params: { kontoumsatz } }).then(r => r.data),

  /** Abstimmung A-GA1 (nur Hinweise). */
  abstimmung: (objekt: string) =>
    client.get<AuszahlungAbstimmungAntwort>(`${BASIS}/abstimmung/`, { params: { objekt } }).then(r => r.data),
}
