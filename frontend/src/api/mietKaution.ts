import client from './client'

/**
 * Mietkaution ZH/SEV (Mietbuchhaltung Stufe 4f-8, § 551 BGB): Client für `/api/v1/miet-kautionen/`.
 *
 * Nebenbuch je Mietvertrag (Sammelkonto 1650 im Hauptbuch). Beträge liefert das Backend als String ("3000.00"),
 * Daten als ISO. Fehler: 400 {"error": Text} (Validierung/Voraussetzung), 409 (Schalter `MIET_KAUTION_AKTIV` aus,
 * veraltete Vorschau, bereits storniert/vorhanden), 404 — lesbar machen über `apiFehler` aus ./fehler.
 *
 * Schreibende Endpunkte antworten 409, solange der Schalter aus ist (`kaution_aktiv: false`); Lesen und Vorschauen
 * bleiben offen. Die Verrechnung bei steuerpflichtigem Vertrag antwortet (auch als Vorschau) 409, solange
 * `verrechnung_ust_aktiv` aus ist (Steuerberater-Abstimmung SB2).
 *
 * Pflicht-Vorschau mit Hash: Eröffnung, Verrechnung, Split und Zins-Verteilung verlangen `vorschau_hash` (und, außer
 * beim Split, `bestaetigt: true`); Eingang, Zins und Rückzahlung akzeptieren ihn optional (veraltet = 409).
 */

export type KautionAnlageart =
  | 'bar_treuhand_sammel' | 'bar_einzelkonto' | 'sparbuch_verpfaendet' | 'buergschaft' | 'kautionsversicherung' | 'sonstige'
export type KautionPhase = 'laufend' | 'abrechnung' | 'abgeschlossen'
export type KautionBewegungTyp = 'eingang' | 'eroeffnung' | 'zins' | 'verrechnung' | 'rueckzahlung' | 'storno'
export type KautionZahlstatus = 'keine' | 'teilweise' | 'vollstaendig' | 'ueberzahlt'

export interface KautionRate {
  id: string
  nr: number
  faellig_am: string
  betrag: string
}

export interface KautionBewegung {
  id: string
  typ: KautionBewegungTyp
  typ_text: string
  /** Mit Vorzeichen der Bestandswirkung (Rückzahlung/Verrechnung negativ). */
  betrag: string
  datum: string
  kontoumsatz_id: string | null
  ohne_kontoumsatz_grund: string
  miet_zahlung_id: string | null
  split_miet_zahlung_id: string | null
  storno_von_id: string | null
  /** Gesetzt am stornierten Original. */
  storniert_am: string | null
  grund: string
  kapest_info: string
  bestaetigt_am: string | null
  erstellt_am: string
  erstellt_von_name: string | null
  buchung_ids: string[]
}

export interface KautionWarnung {
  code: string
  text: string
}

/** Zeile der Kautionsliste (`GET /miet-kautionen/`) bzw. Kopf des Details. */
export interface MietKaution {
  id: string
  mietvertrag_id: string
  objekt_id: string
  vertragsnummer: string
  mieter_name: string
  einheit_nr: string
  soll_betrag: string
  wohnraum: boolean
  anlageart: KautionAnlageart
  anlage_bank_sachkonto_id: string | null
  anlage_bank_sachkonto_nr: string | null
  anlage_iban: string
  anlage_institut: string
  anlage_kontonr_text: string
  phase: KautionPhase
  soll_aenderung_grund: string
  bestand: string
  offen: string
  zahlstatus: KautionZahlstatus
  zinsen_kumuliert: string
  erstellt_am: string
}

export interface MietKautionDetail extends MietKaution {
  raten: KautionRate[]
  bewegungen: KautionBewegung[]
  /** § 551-Warnungen (nicht blockierend, nur Wohnraum). */
  warnungen: KautionWarnung[]
  phasen_hinweise: KautionWarnung[]
  /** Schalter `MIET_KAUTION_AKTIV`; aus = Buchen/Ändern gesperrt (409). */
  kaution_aktiv: boolean
  /** Schalter `MIET_KAUTION_VERRECHNUNG_UST_AKTIV` (SB2). */
  verrechnung_ust_aktiv: boolean
}

export interface KautionAbstimmung {
  anzahl_kautionen: number
  /** K1 (Fehler): Hauptbuch 1650 über alle Wirtschaftsjahre = Summe der Nebenbuch-Bestände. */
  k1: { hauptbuch_1650: string; nebenbuch_summe: string; abweichung: string; status: 'ok' | 'fehler'; text: string }
  /** K3 (Fehler): jede aktive Verrechnung hat eine Mietzahlung. */
  k3: { anzahl: number; status: 'ok' | 'fehler'; text: string }
  /** K2 (Hinweis): Barkaution-Bestand gegen Saldo des Kautionsbank-Sachkontos. */
  k2: {
    bar_bestand: string; kautionsbank_konten: string[]; kautionsbank_saldo: string | null; abweichung: string | null
    status: 'ok' | 'hinweis' | 'nicht_pruefbar'; text: string
  }
}

export interface KautionListeAntwort {
  kaution_aktiv: boolean
  kautionen: MietKaution[]
  /** Nur mit Filter `objekt`. */
  abstimmung?: KautionAbstimmung
}

export interface KautionListeFilter {
  objekt?: string
  mietvertrag?: string
  phase?: KautionPhase
}

export interface KautionVorbelegung {
  mietvertrag_id: string
  vertragsnummer: string
  objekt_typ: string
  /** Schon eine Mietkaution angelegt? */
  vorhanden: boolean
  wohnraum: boolean
  soll_betrag: string | null
  raten_vorschlag: Array<{ nr: number; faellig_am: string; betrag: string }>
  warnungen: KautionWarnung[]
  kaution_aktiv: boolean
}

export interface KautionRateEingabe {
  faellig_am: string
  betrag: string
}

export interface KautionAnlageFelder {
  anlageart?: KautionAnlageart
  anlage_bank_sachkonto?: string | null
  anlage_iban?: string
  anlage_institut?: string
  anlage_kontonr_text?: string
}

export interface KautionAnlegenEingabe extends KautionAnlageFelder {
  mietvertrag: string
  soll_betrag?: string
  wohnraum?: boolean
  raten?: KautionRateEingabe[]
  /** 3 gleiche Raten (nicht zusammen mit `raten`). */
  raten_vorschlag?: boolean
}

export interface KautionAendernEingabe extends KautionAnlageFelder {
  soll_betrag?: string
  wohnraum?: boolean
  /** Pflicht, wenn der Soll-Betrag nach der ersten Bewegung geändert wird. */
  grund?: string
  raten?: KautionRateEingabe[]
}

/** Gemeinsame Eingabe von Eingang, Zins und Rückzahlung. Mit `kontoumsatz` gelten Betrag und Datum des Umsatzes. */
export interface KautionBankEingabe {
  betrag?: string | null
  datum?: string | null
  kontoumsatz?: string | null
  /** Pflicht ohne Kontoumsatz: Bank-Sachkonto (18xxx/16000). */
  bank_sachkonto?: string | null
  /** Pflicht ohne Kontoumsatz. */
  ohne_kontoumsatz_grund?: string
  vorschau_hash?: string
  /** Nur Zins. */
  kapest_info?: string
}

export interface KautionBuchungszeile {
  soll: string
  haben: string
  betrag: string
  buchungsart: string
  steuer_kz: string
  buchungsdatum: string
  text: string
}

export interface KautionTilgungszeile {
  sollstellung_id: string
  opos_nr: string
  typ: string
  periode: string
  faellig_am: string
  rest: string
  vorgesehen: string
  buchungsmethode?: string
}

/** Vorschau von Eingang, Eröffnung, Zins, Rückzahlung, Verrechnung und Split (nicht jedes Feld je Art). */
export interface KautionVorschau {
  kaution_id: string
  mietvertrag_id: string
  vertragsnummer: string
  mieter_name: string
  buchungszeilen: KautionBuchungszeile[]
  hinweise: string[]
  warnungen: KautionWarnung[]
  vorschau_hash: string
  /** Text der Pflicht-Checkbox (Eröffnung, Verrechnung, Zins-Verteilung). */
  bestaetigung_text?: string
  betrag?: string
  datum?: string
  stichtag?: string
  wirtschaftsjahr?: number
  soll_betrag?: string
  bestand_vorher?: string
  bestand_nachher?: string
  offen_nachher?: string
  art?: string
  phase?: KautionPhase
  /** Verrechnung. */
  offene_summe?: string
  steuerpflichtig?: boolean
  /** Verrechnung und Split (Mietanteil). */
  tilgung?: KautionTilgungszeile[]
  /** Split. */
  kontoumsatz_id?: string
  kontoumsatz_betrag?: string
  kaution_betrag?: string
  miet_betrag?: string
  summe?: string
  guthaben?: string
}

export interface KautionZinsAnteil {
  kaution_id: string
  mietvertrag_id: string
  vertragsnummer: string
  mieter_name: string
  phase: KautionPhase
  bestand: string
  euro_tage: string
  betrag: string
  buchungszeile: KautionBuchungszeile
}

export interface KautionZinsVerteilungVorschau {
  kontoumsatz_id: string
  betrag: string
  datum: string
  zinszeitraum_von: string
  zinszeitraum_bis: string
  tage: number
  wirtschaftsjahr: number
  kapest_info: string
  anteile: KautionZinsAnteil[]
  summe_anteile: string
  /** Vom Zinslauf ausgeschlossene Kautionen (Struktur vom Backend vorgegeben, nur Anzeige). */
  ausgeschlossen: unknown[]
  hinweise: string[]
  bestaetigung_text: string
  vorschau_hash: string
}

export interface KautionZinsVerteilungEingabe {
  kontoumsatz: string
  zinszeitraum_von: string
  zinszeitraum_bis: string
  /** Leer = alle zinsfähigen Kautionen des Objekts. */
  kaution_ids?: string[]
  bank_sachkonto?: string | null
  kapest_info?: string
  vorschau_hash?: string
  bestaetigt?: boolean
}

export interface KautionEroeffnungEingabe {
  betrag: string
  stichtag: string
  vorschau_hash?: string
  bestaetigt?: boolean
}

export interface KautionVerrechnungEingabe {
  betrag: string
  datum: string
  /** Leer = alle fälligen offenen Posten (älteste zuerst). */
  sollstellungs_ids?: string[]
  vorschau_hash?: string
  bestaetigt?: boolean
}

export interface KautionSplitEingabe {
  kontoumsatz: string
  kaution_betrag: string
  sollstellungs_ids?: string[]
  vorschau_hash?: string
}

export interface KautionListenZeile {
  kaution_id: string
  mietvertrag_id: string
  vertragsnummer: string
  mieter_name: string
  einheit_nr: string
  mietbeginn: string
  mietende: string | null
  wohnraum: boolean
  anlageart: KautionAnlageart
  anlage_iban: string
  anlage_institut: string
  phase: KautionPhase
  soll_betrag: string
  bestand: string
  offen: string
  zahlstatus: KautionZahlstatus
  /** Nur Anzeige: Raten sind nicht mahnbar und nicht per SEPA einziehbar. */
  ratenrueckstand: string
  zinsen_kumuliert: string
}

export interface KautionsListe {
  objekt_id: string
  stichtag: string
  kautionen: KautionListenZeile[]
  summen: { soll: string; bestand: string; offen: string; rueckstand: string; zinsen: string }
}

const BASIS = '/miet-kautionen'

export const mietKautionApi = {
  liste: (params?: KautionListeFilter) =>
    client.get<KautionListeAntwort>(`${BASIS}/`, { params }).then(r => r.data),
  detail: (id: string) => client.get<MietKautionDetail>(`${BASIS}/${id}/`).then(r => r.data),
  /** Vorbelegung für die Anlage (Wohnraum, Soll aus `Mietvertrag.kaution`, 3-Raten-Vorschlag, § 551-Warnungen). */
  vorbelegung: (mietvertrag: string) =>
    client.get<KautionVorbelegung>(`${BASIS}/vorbelegung/`, { params: { mietvertrag } }).then(r => r.data),
  abstimmung: (objekt: string) =>
    client.get<KautionAbstimmung>(`${BASIS}/abstimmung/`, { params: { objekt } }).then(r => r.data),
  kautionsliste: (objekt: string, stichtag?: string) =>
    client.get<KautionsListe>(`${BASIS}/kautionsliste/`, { params: { objekt, ...(stichtag ? { stichtag } : {}) } }).then(r => r.data),
  /** CSV (UTF-8 mit BOM) der Kautionsliste. */
  listeExport: (objekt: string, stichtag?: string) =>
    client.get<Blob>(`${BASIS}/liste-export/`, {
      params: { objekt, ...(stichtag ? { stichtag } : {}) }, responseType: 'blob',
    }).then(r => r.data),

  anlegen: (data: KautionAnlegenEingabe) =>
    client.post<MietKautionDetail>(`${BASIS}/`, data).then(r => r.data),
  aendern: (id: string, data: KautionAendernEingabe) =>
    client.patch<MietKautionDetail>(`${BASIS}/${id}/`, data).then(r => r.data),
  /** Ersetzt die Raten. */
  ratenSetzen: (id: string, raten: KautionRateEingabe[]) =>
    client.post<MietKautionDetail>(`${BASIS}/${id}/raten/`, { raten }).then(r => r.data),

  eingangVorschau: (id: string, data: KautionBankEingabe) =>
    client.post<KautionVorschau>(`${BASIS}/${id}/eingang-vorschau/`, data).then(r => r.data),
  eingang: (id: string, data: KautionBankEingabe) =>
    client.post<MietKautionDetail>(`${BASIS}/${id}/eingang/`, data).then(r => r.data),

  eroeffnungVorschau: (id: string, data: KautionEroeffnungEingabe) =>
    client.post<KautionVorschau>(`${BASIS}/${id}/eroeffnung-vorschau/`, data).then(r => r.data),
  eroeffnung: (id: string, data: KautionEroeffnungEingabe) =>
    client.post<MietKautionDetail>(`${BASIS}/${id}/eroeffnung/`, data).then(r => r.data),

  zinsVorschau: (id: string, data: KautionBankEingabe) =>
    client.post<KautionVorschau>(`${BASIS}/${id}/zins-vorschau/`, data).then(r => r.data),
  zins: (id: string, data: KautionBankEingabe) =>
    client.post<MietKautionDetail>(`${BASIS}/${id}/zins/`, data).then(r => r.data),

  zinsVerteilungVorschau: (data: KautionZinsVerteilungEingabe) =>
    client.post<KautionZinsVerteilungVorschau>(`${BASIS}/zins-verteilung-vorschau/`, data).then(r => r.data),
  zinsVerteilung: (data: KautionZinsVerteilungEingabe) =>
    client.post<{ kontoumsatz_id: string; bewegungen: string[]; kautionen: MietKaution[] }>(`${BASIS}/zins-verteilung/`, data)
      .then(r => r.data),

  rueckzahlungVorschau: (id: string, data: KautionBankEingabe) =>
    client.post<KautionVorschau>(`${BASIS}/${id}/rueckzahlung-vorschau/`, data).then(r => r.data),
  rueckzahlung: (id: string, data: KautionBankEingabe) =>
    client.post<MietKautionDetail>(`${BASIS}/${id}/rueckzahlung/`, data).then(r => r.data),

  /** laufend -> abrechnung -> abgeschlossen (keine Vorschau, keine Buchung). */
  phase: (id: string, phase: KautionPhase) =>
    client.post<MietKautionDetail>(`${BASIS}/${id}/phase/`, { phase }).then(r => r.data),

  verrechnungVorschau: (id: string, data: KautionVerrechnungEingabe) =>
    client.post<KautionVorschau>(`${BASIS}/${id}/verrechnung-vorschau/`, data).then(r => r.data),
  verrechnung: (id: string, data: KautionVerrechnungEingabe) =>
    client.post<MietKautionDetail>(`${BASIS}/${id}/verrechnung/`, data).then(r => r.data),

  splitVorschau: (id: string, data: KautionSplitEingabe) =>
    client.post<KautionVorschau>(`${BASIS}/${id}/split-vorschau/`, data).then(r => r.data),
  split: (id: string, data: KautionSplitEingabe) =>
    client.post<MietKautionDetail>(`${BASIS}/${id}/split/`, data).then(r => r.data),

  /** Jede Bewegung (außer Storno) stornieren; `grund` ist Pflicht. */
  stornieren: (id: string, bewegung: string, grund: string) =>
    client.post<MietKautionDetail>(`${BASIS}/${id}/stornieren/`, { bewegung, grund }).then(r => r.data),
}
