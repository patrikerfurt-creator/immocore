import client from './client'

/**
 * Auto-Buchung Mieterzahlungen ZH/SEV (Mietbuchhaltung Stufe 4f-9, Opt-in je Objekt).
 *
 * Clients für `/api/v1/objekte/<id>/miet-autobuchung/` (Status, Moduswechsel, „Lauf jetzt“) und
 * `/api/v1/miet-autobuchung/{entscheide,laeufe}/` (Prüfliste, Aktionen). Beträge liefert das Backend als String
 * ("1190.00"), Daten als ISO. Fehler: 400 {"error": Text} (Validierung, auch „bereits erledigt“), 403 (Scharfschaltung nur
 * Superuser), 409 (globaler Schalter `MIET_AUTOBUCHUNG_AKTIV` aus), 404 — lesbar machen über `apiFehler` aus ./fehler.
 *
 * Die Ausnahme `abweichungen_begruendung` gibt es nicht mehr (400): die Scharfschaltung verlangt eine Probelauf-Quote von 100 %.
 * Neu (4f-9d): `ausnahme_begruendung` (nur bei modus='scharf', nach strip mind. 10 Zeichen, sonst 400) erlaubt einem Superuser, die
 * Mindest-Lauf-/Mengenhürden (Dauer, Anzahl Vergleiche, Kalendermonate, Spanne) zu überspringen; die 100-%-Quote bleibt Pflicht.
 */

export type AutobuchungModus = 'aus' | 'probelauf' | 'scharf'
export type EntscheidErgebnis = 'wuerde_buchen' | 'gebucht' | 'abgelehnt' | 'fehler' | 'rueckgaengig'
export type EntscheidAbgleich = '' | 'gleich' | 'anderes_konto' | 'anderer_betrag' | 'nicht_gebucht'
export type LaufAusloeser = 'import' | 'manuell' | 'zeitplan'

/** Eine Voraussetzung der Scharfschaltung (`code`: global_aktiv, superuser, im_probelauf, probelauf_dauer, probelauf_vergleiche, probelauf_zyklus, probelauf_quote). */
export interface ScharfVoraussetzung {
  code: string
  ok: boolean
  text: string
  /** true nur für die vier übersteuerbaren Hürden (Dauer, Vergleiche, Kalendermonate, Spanne); fehlt bei älteren Backends = false. */
  ausnahme_moeglich?: boolean
}

export interface ProbelaufQuote {
  gesamt_wuerde_buchen: number
  gleich: number
  anderes_konto: number
  anderer_betrag: number
  nicht_gebucht: number
  nicht_gebucht_abweichend: number
  abweichungen: number
  abweichungen_text: string
  noch_nicht_verglichen: number
  /** Verglichene Umsätze = gleich + Abweichungen. */
  bewertet: number
  /** Prozent als String ("100.0"); null = noch nichts verglichen. */
  quote_prozent: string | null
  monate: number
  spanne_tage: number
  mindestens_vergleiche: number
  seit: string | null
  tage_im_probelauf: number | null
}

export interface AutobuchungLetzterLauf {
  id: string
  gestartet_am: string
  ausloeser: LaufAusloeser
  modus: AutobuchungModus
  anzahl_geprueft: number
  anzahl_wuerde_buchen: number
  anzahl_abgelehnt: number
  anzahl_fehler: number
  abgebrochen: boolean
}

export interface AutobuchungProtokollEintrag {
  modus_alt: AutobuchungModus
  modus_neu: AutobuchungModus
  geaendert_am: string
  geaendert_von: string
  begruendung: string
  /** true: Scharfschaltung per Ausnahme (Mindest-Lauf-/Mengenhürden übersprungen). */
  ausnahme?: boolean
}

/** `GET /objekte/<id>/miet-autobuchung/` (und Antwort des Moduswechsels). */
export interface AutobuchungStatus {
  objekt_id: string
  objekt_typ: string
  modus: AutobuchungModus
  seit: string | null
  /** Globaler Schalter `MIET_AUTOBUCHUNG_AKTIV` dieser Instanz. */
  global_aktiv: boolean
  /** Schalter `MIET_AUTOBUCHUNG_UST_AKTIV`: aus = steuerpflichtige Verträge bleiben Vorschlag. */
  ust_aktiv: boolean
  scharf_voraussetzungen: ScharfVoraussetzung[]
  scharf_verfuegbar: boolean
  /** Alle nicht erfüllten Voraussetzungen sind übersteuerbar, ≥ 1 Vergleich, Quote ohne Abweichung, Superuser, Schalter an. */
  scharf_mit_ausnahme_moeglich?: boolean
  /** Automatisch gebuchte Zahlungen dieses Objekts ohne Prüfvermerk. */
  ungeprueft: number
  /** false: kein Miet-Objekt (WEG). */
  moeglich: boolean
  regel_version: string | number
  limits: Record<string, string>
  probelauf_quote: ProbelaufQuote
  letzter_lauf: AutobuchungLetzterLauf | null
  protokoll: AutobuchungProtokollEintrag[]
}

export interface AutobuchungModusEingabe {
  modus: AutobuchungModus
  /** Pflicht bei aus -> probelauf und bei scharf. */
  bestaetigung?: boolean
  begruendung?: string
  /** Nur bei modus='scharf' und nur wenn die Ausnahme tatsächlich nötig ist; nach strip mind. 10 Zeichen. */
  ausnahme_begruendung?: string
}

export interface AutobuchungLaufObjektErgebnis {
  objekt_id: string
  status: string
  kandidaten: number
  geprueft: number
  wuerde_buchen: number
  gebucht: number
  abgelehnt: number
  fehler: number
  lauf_id: string | null
}

export interface AutobuchungLaufAntwort {
  aktiv: boolean
  objekte: AutobuchungLaufObjektErgebnis[]
}

export interface PlanPosition {
  ba: string
  betrag: string
  netto: string
  ust: string
  erloeskonto: string
  ust_konto: string
}

export interface PlanSollstellung {
  sollstellung_id: string
  opos_nr: string
  typ: string
  periode: string
  faellig_am: string
  rest: string
  vorgesehen: string
  vollstaendig: boolean
  buchungsmethode: string
  umsatzsteuer_option: boolean
  positionen: PlanPosition[]
}

/** Tilgungsplan (JSON am Entscheid); `umbuchung` nur nach „Umbuchen“. */
export interface AutobuchungPlan {
  betrag: string
  zahlungsdatum: string
  wirtschaftsjahr: number
  vorlauf_bis: string
  guthaben: string
  netto_summe: string
  ust_summe: string
  steuerpflichtig?: boolean
  sollstellungen: PlanSollstellung[]
  umbuchung?: { neue_zahlung_id: string; personenkonto_id: string; kontonummer: string; am: string; von: string; grund: string }
}

export interface AutobuchungEntscheid {
  id: string
  kontoumsatz_id: string
  objekt_id: string
  personenkonto_id: string | null
  kontonummer: string | null
  vertragsnummer: string | null
  lauf_id: string | null
  betrag: string
  buchungsdatum: string
  auftraggeber_name: string
  verwendungszweck: string
  modus: AutobuchungModus
  modus_text: string
  ergebnis: EntscheidErgebnis
  ergebnis_text: string
  /** Grundcodes (ggf. „code:Detail“). */
  gruende: string[]
  /** Lesbare Texte zu `gruende` (vom Backend). */
  gruende_texte: string[]
  signale: string[]
  plan: AutobuchungPlan | null
  regel_version: string | number
  miet_zahlung_id: string | null
  zuletzt_geprueft_am: string | null
  anzahl_pruefungen: number
  geprueft_am: string | null
  rueckgaengig_am: string | null
  gesperrt: boolean
  abgleich: EntscheidAbgleich
  abgleich_text: string
  abgleich_am: string | null
  erstellt_am: string
  geprueft_von_name: string | null
  rueckgaengig_von_name: string | null
  /** true: automatisch gebucht und noch ohne Prüfvermerk. */
  ungeprueft: boolean
  /** Status der Mietzahlung (aktiv/storniert/zurueckgegeben); null ohne Zahlung. */
  zahlung_status: string | null
}

export interface EntscheidFilter {
  objekt?: string
  ergebnis?: EntscheidErgebnis
  modus?: AutobuchungModus
  abgleich?: Exclude<EntscheidAbgleich, ''>
  kontoumsatz?: string
  /** Nur automatisch gebuchte ohne Prüfvermerk. */
  ungeprueft?: boolean
}

export interface AutobuchungZaehler {
  gesamt: number
  /** Objekt-ID -> Anzahl. */
  je_objekt: Record<string, number>
}

export interface GeprueftSammelAntwort {
  geprueft: number
  bereits_geprueft: number
  uebersprungen: Array<{ id: string; grund: string }>
  geprueft_ids: string[]
}

export interface AutobuchungLauf {
  id: string
  objekt_id: string
  ausloeser: LaufAusloeser
  ausloeser_text: string
  modus: AutobuchungModus
  regel_version: string | number
  gestartet_am: string
  beendet_am: string | null
  anzahl_geprueft: number
  anzahl_wuerde_buchen: number
  anzahl_gebucht: number
  anzahl_abgelehnt: number
  anzahl_fehler: number
  abgebrochen: boolean
  abbruch_grund: string
}

const OBJEKT = (objektId: string) => `/objekte/${objektId}/miet-autobuchung/`
const BASIS = '/miet-autobuchung'

/** Query-Parameter der Entscheide-Liste (`ungeprueft` als "1"). */
export function entscheidParams(f: EntscheidFilter = {}): Record<string, string> {
  const p: Record<string, string> = {}
  if (f.objekt) p.objekt = f.objekt
  if (f.ergebnis) p.ergebnis = f.ergebnis
  if (f.modus) p.modus = f.modus
  if (f.abgleich) p.abgleich = f.abgleich
  if (f.kontoumsatz) p.kontoumsatz = f.kontoumsatz
  if (f.ungeprueft) p.ungeprueft = '1'
  return p
}

export const mietAutobuchungApi = {
  status: (objektId: string) => client.get<AutobuchungStatus>(OBJEKT(objektId)).then(r => r.data),
  /** Moduswechsel; scharf nur Superuser (403) und nur bei erfüllten Voraussetzungen (400 mit allen Gründen). */
  setzeModus: (objektId: string, data: AutobuchungModusEingabe) =>
    client.post<AutobuchungStatus>(OBJEKT(objektId), data).then(r => r.data),
  /** „Lauf jetzt“ (synchron): Probelauf schreibt nur Entscheide, scharf bucht. 409 bei Schalter aus oder Modus „aus“. */
  lauf: (objektId: string) =>
    client.post<AutobuchungLaufAntwort>(`${OBJEKT(objektId)}lauf/`, {}).then(r => r.data),

  entscheide: (filter?: EntscheidFilter) =>
    client.get<AutobuchungEntscheid[]>(`${BASIS}/entscheide/`, { params: entscheidParams(filter) }).then(r => r.data),
  zaehler: (objekt?: string) =>
    client.get<AutobuchungZaehler>(`${BASIS}/entscheide/zaehler/`, { params: objekt ? { objekt } : {} }).then(r => r.data),
  geprueft: (id: string) =>
    client.post<AutobuchungEntscheid>(`${BASIS}/entscheide/${id}/geprueft/`, {}).then(r => r.data),
  /** Höchstens 500 IDs je Aufruf; nur Ergebnis „gebucht“ wird markiert. */
  geprueftSammel: (ids: string[]) =>
    client.post<GeprueftSammelAntwort>(`${BASIS}/entscheide/geprueft-sammel/`, { ids }).then(r => r.data),
  /** Storno der Auto-Zahlung + dauerhafte Sperre des Umsatzes (atomar); `grund` ist Pflicht. */
  rueckgaengig: (id: string, grund: string) =>
    client.post<AutobuchungEntscheid>(`${BASIS}/entscheide/${id}/rueckgaengig/`, { grund }).then(r => r.data),
  /** Storno + Buchung auf ein anderes Mieterkonto (eine Transaktion); `grund` und `personenkonto_id` sind Pflicht. */
  umbuchen: (id: string, data: { grund: string; personenkonto_id: string }) =>
    client.post<AutobuchungEntscheid>(`${BASIS}/entscheide/${id}/umbuchen/`, data).then(r => r.data),

  laeufe: (params?: { objekt?: string; ausloeser?: LaufAusloeser }) =>
    client.get<AutobuchungLauf[]>(`${BASIS}/laeufe/`, { params }).then(r => r.data),
}
