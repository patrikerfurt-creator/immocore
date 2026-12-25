import axios from 'axios'
import client from './client'
import { csvHerunterladen } from './download'
import type { IbanCheckResult } from '../components/ui/IbanInput'

/**
 * API-Zugriff des Eigentümer-Portals (Spec 1a).
 *
 * Eigener axios-Client mit eigenem Token-Speicher: das Portal-Token darf
 * nicht in denselben localStorage-Schlüssel wie das Mitarbeiter-JWT
 * geschrieben werden, sonst würde ein Portal-Login den internen Login im
 * selben Browser überschreiben (und umgekehrt). Auch das Auth-Schema ist
 * ein anderes ("Portal" statt "Bearer") — so kann ein Token niemals in
 * der falschen Auth-Kette landen.
 */
const PORTAL_TOKEN_KEY = 'portal_token'

export function getPortalToken(): string | null {
  return localStorage.getItem(PORTAL_TOKEN_KEY)
}

export function setPortalToken(token: string) {
  localStorage.setItem(PORTAL_TOKEN_KEY, token)
}

export function clearPortalToken() {
  localStorage.removeItem(PORTAL_TOKEN_KEY)
}

const portalClient = axios.create({
  baseURL: '/api/v1/portal',
  headers: { 'Content-Type': 'application/json' },
})

portalClient.interceptors.request.use((config) => {
  const token = getPortalToken()
  if (token) {
    config.headers.Authorization = `Portal ${token}`
  }
  return config
})

// Kein stiller Token-Refresh wie im internen Client: eine abgelaufene
// Portal-Sitzung führt zurück zur Anmeldung, wo ein neuer Magic Link
// angefordert wird. Ein Refresh-Token wäre ein zweites dauerhaftes
// Geheimnis im Browser, ohne dass der Eigentümer davon profitiert.
portalClient.interceptors.response.use(
  (response) => response,
  (error) => {
    if (
      error.response?.status === 403
      && error.response?.data?.code === 'einwilligung_erforderlich'
      && !window.location.pathname.startsWith('/portal/willkommen')
    ) {
      window.location.href = '/portal/willkommen'
      return Promise.reject(error)
    }
    if (error.response?.status === 401 && !window.location.pathname.startsWith('/portal/anmelden')) {
      clearPortalToken()
      if (window.location.pathname.startsWith('/portal')) {
        window.location.href = '/portal/login'
      }
    }
    return Promise.reject(error)
  },
)

export type PortalRolle = 'eigentuemer' | 'bevollmaechtigter'

export interface PortalVertretener {
  id: string
  name: string
  personennummer: string
}

export interface PortalKontext {
  rolle: PortalRolle
  name: string
  vertretene: PortalVertretener[]
}

export async function portalKontext(): Promise<PortalKontext> {
  const { data } = await portalClient.get<PortalKontext>('/kontext/')
  return data
}

/** Eigentümer-Filter als Query-Parameter; leer = alle. */
function filterParams(eigentuemerId?: string | null) {
  return eigentuemerId ? { eigentuemer: eigentuemerId } : undefined
}

export interface PortalEinheit {
  eigentuemer?: { id: string; name: string }[]
  einheit_id: string
  einheit_nr: string
  lage: string
  nutzungsart: string
  miteigentumsanteil: string | null
  eigentum_seit: string
  eigentum_bis: string | null
}

export interface PortalWegKarte {
  objekt_id: string
  objektnummer: string
  bezeichnung: string
  strasse: string
  plz: string
  ort: string
  einheiten: PortalEinheit[]
}

export interface PortalMeineDaten {
  person_id: string
  personennummer: string
  name: string
  anrede: string
  strasse: string
  hausnummer: string
  plz: string
  ort: string
  telefon: string
  email: string
  email_pending: string
  iban: string
  bic: string
  hat_aktives_mandat: boolean
  mandatsreferenz: string | null
  rolle?: PortalRolle
  vertretene?: PortalVertretener[]
}

/** Daten eines vertretenen Eigentümers (Sicht des Bevollmächtigten, keine E-Mail). */
export interface PortalEigentuemerDaten {
  id: string
  personennummer: string
  name: string
  anrede: string
  strasse: string
  hausnummer: string
  plz: string
  ort: string
  telefon: string
  iban: string
  bic: string
  hat_aktives_mandat: boolean
  mandatsreferenz: string | null
}

export async function eigentuemerDaten(id: string): Promise<PortalEigentuemerDaten> {
  const { data } = await portalClient.get<PortalEigentuemerDaten>(`/eigentuemer/${id}/`)
  return data
}

export async function eigentuemerKontaktSpeichern(
  id: string, werte: KontaktWerte,
): Promise<PortalEigentuemerDaten> {
  const { data } = await portalClient.patch<PortalEigentuemerDaten>(`/eigentuemer/${id}/`, werte)
  return data
}

export interface PortalAnmeldeErgebnis {
  rolle?: PortalRolle
  token: string
  gueltig_bis: string
  gueltig_stunden: number
  erstanmeldung: boolean
  name: string
  einwilligung_erforderlich?: boolean
}

/** Anonym — die Antwort ist bewusst immer gleich (Enumeration-Schutz). */
export async function magicLinkAnfordern(email: string): Promise<{ detail: string }> {
  const { data } = await axios.post('/api/v1/portal/auth/magic-link/request/', { email })
  return data
}

export async function tokenEinloesen(token: string): Promise<PortalAnmeldeErgebnis> {
  const { data } = await axios.post<PortalAnmeldeErgebnis>(
    '/api/v1/portal/auth/magic-link/verify/', { token },
  )
  setPortalToken(data.token)
  return data
}

export async function abmelden(): Promise<void> {
  try {
    await portalClient.post('/auth/logout/')
  } finally {
    clearPortalToken()
  }
}

export async function meineEinheiten(eigentuemerId?: string | null): Promise<PortalWegKarte[]> {
  const { data } = await portalClient.get<PortalWegKarte[]>(
    '/meine-einheiten/', { params: filterParams(eigentuemerId) },
  )
  return data
}

export async function meineDaten(): Promise<PortalMeineDaten> {
  const { data } = await portalClient.get<PortalMeineDaten>('/meine-daten/')
  return data
}

export interface KontaktWerte {
  strasse?: string
  hausnummer?: string
  plz?: string
  ort?: string
  telefon?: string
}

export async function kontaktSpeichern(werte: KontaktWerte): Promise<PortalMeineDaten> {
  const { data } = await portalClient.patch<PortalMeineDaten>('/meine-daten/', werte)
  return data
}

/** IBAN-Prüfung während der Eingabe — eigener Endpunkt hinter der Portal-Sitzung. */
export async function ibanPruefen(iban: string): Promise<IbanCheckResult> {
  const { data } = await portalClient.get<IbanCheckResult>('/iban-check/', { params: { iban } })
  return data
}

export interface BankverbindungAntwort extends PortalMeineDaten {
  mandat_aktualisiert: boolean
  mandatsreferenz: string | null
  /** Seit K2 ändert die Bankverbindung das Mandat nicht mehr; der Server erklärt den Weg. */
  hinweis?: string
  eigentuemer_id?: string
  eigentuemer_iban?: string
}

export async function bankverbindungSpeichern(
  werte: { iban?: string; bic?: string; eigentuemer_id?: string },
): Promise<BankverbindungAntwort> {
  const { data } = await portalClient.patch<BankverbindungAntwort>(
    '/meine-daten/bankverbindung/', werte,
  )
  return data
}

export async function emailAendern(email: string): Promise<{ detail: string; email_pending: string }> {
  const { data } = await portalClient.post('/meine-daten/email/', { email })
  return data
}

/** Anonym — der Bestätigungslink wird oft im neuen Postfach geöffnet. */
export async function emailBestaetigen(token: string): Promise<{ detail: string; email: string }> {
  const { data } = await axios.post('/api/v1/portal/meine-daten/email/bestaetigen/', { token })
  return data
}

// ---------------------------------------------------------------------------
// SEPA-Lastschriftmandat (Portal-Flow mit Bestätigungslink)
// ---------------------------------------------------------------------------

export type SepaMandatAktion = 'erteilen' | 'aendern'

export interface SepaMandatInfo {
  mandatsreferenz: string
  iban_maskiert: string
  bic: string
  unterzeichnet_am: string
  quelle: 'verwaltung' | 'portal'
}

/** Sammelmandat über alle Einheiten. */
export interface SepaGeltungsbereichAlle {
  schluessel: 'alle'
  ev_id: null
  bezeichnung: string
  aktion: SepaMandatAktion
  mandat: SepaMandatInfo | null
}

/** Mandat für eine einzelne Einheit (Schlüssel `ev:<uuid>`). */
export interface SepaGeltungsbereichEinheit {
  schluessel: string
  ev_id: string
  bezeichnung: string
  objekt_bezeichnung: string
  einheit_nr: string
  lage: string
  aktion: SepaMandatAktion
  mandat: SepaMandatInfo | null
  wirksam_ueber: 'einheit' | 'alle' | 'keins'
}

export type SepaGeltungsbereich = SepaGeltungsbereichAlle | SepaGeltungsbereichEinheit

export function istSammelbereich(b: SepaGeltungsbereich): b is SepaGeltungsbereichAlle {
  return b.schluessel === 'alle'
}

export interface SepaMandatStatus {
  kann_erteilen: boolean
  hinderungsgrund: string | null
  empfaenger_email_maskiert: string | null
  kopfzeile_aktion: SepaMandatAktion
  auswahl_noetig: boolean
  geltungsbereiche: SepaGeltungsbereich[]
  offene_anfrage: {
    schluessel: string
    aktion: SepaMandatAktion
    erstellt_am: string
    gueltig_bis: string | null
    eigentuemer_id?: string
    eigentuemer_name?: string
  } | null
  eigentuemer_id?: string
  eigentuemer_name?: string
  durch_bevollmaechtigten?: boolean
}

export interface SepaMandatAnfordernAntwort {
  detail: string
  empfaenger_email_maskiert: string
  gueltig_bis: string
}

export interface SepaMandatVorschau {
  mandatstext: string
  mandatsreferenz: string
  iban_maskiert: string
  bic: string
  geltungsbereich: 'alle' | 'einheit'
  geltungsbereich_text: string
  aktion: SepaMandatAktion
  kontoinhaber_name: string
  gueltig_bis: string
  durch_bevollmaechtigten?: boolean
  bevollmaechtigter_name?: string
}

export interface SepaMandatBestaetigenAntwort {
  detail: string
  mandatsreferenz: string
  geltungsbereich_text: string
  aktion: SepaMandatAktion
}

export async function sepaMandatStatus(eigentuemerId?: string | null): Promise<SepaMandatStatus> {
  const { data } = await portalClient.get<SepaMandatStatus>(
    '/sepa-mandat/', { params: filterParams(eigentuemerId) },
  )
  return data
}

export async function sepaMandatAnfordern(
  werte: { schluessel: string; iban: string; bic?: string; eigentuemer_id?: string },
): Promise<SepaMandatAnfordernAntwort> {
  const { data } = await portalClient.post<SepaMandatAnfordernAntwort>('/sepa-mandat/anfordern/', werte)
  return data
}

/** Anonym und nicht verbrauchend — der Link wird oft in einem Browser ohne Portal-Sitzung geöffnet. */
export async function sepaMandatVorschau(token: string): Promise<SepaMandatVorschau> {
  const { data } = await axios.get<SepaMandatVorschau>(
    `/api/v1/portal/sepa-mandat/bestaetigen/${encodeURIComponent(token)}/`,
  )
  return data
}

/** Anonym. Dieser POST ist der Zustimmungszeitpunkt (Entscheid b: kein Auto-Bestätigen). */
export async function sepaMandatBestaetigen(
  token: string,
  kontoinhaberErklaerung: boolean,
): Promise<SepaMandatBestaetigenAntwort> {
  const { data } = await axios.post<SepaMandatBestaetigenAntwort>(
    '/api/v1/portal/sepa-mandat/bestaetigen/',
    { token, kontoinhaber_erklaerung: kontoinhaberErklaerung },
  )
  return data
}

// ---------------------------------------------------------------------------
// Personenkonto und Fälligkeiten (Spec 1, Kap. 8.1)
// ---------------------------------------------------------------------------

export interface PortalSaldoAufschluesselung {
  bezeichnung: string
  betrag: string
}

export interface PortalSaldo {
  eigentuemer_id?: string
  eigentuemer_name?: string
  objekt_id: string
  objekt_bezeichnung: string
  einheit_id: string | null
  einheit_nr: string
  kontonummer: string
  gesamtsaldo: string
  stand_am: string
  aufschluesselung: PortalSaldoAufschluesselung[]
}

export async function meinSaldo(eigentuemerId?: string | null): Promise<PortalSaldo[]> {
  const { data } = await portalClient.get<PortalSaldo[]>(
    '/personenkonto/saldo/', { params: filterParams(eigentuemerId) },
  )
  return data
}

export interface PortalFaelligkeit {
  eigentuemer_id?: string
  eigentuemer_name?: string
  objekt_id: string
  objekt_bezeichnung: string
  einheit_id: string | null
  einheit_nr: string
  periode: string
  bezeichnung: string
  faellig_am: string
  soll_betrag: string
  offener_betrag: string
  ueberfaellig: boolean
}

interface PortalFaelligkeitenSeite {
  count: number
  next: string | null
  previous: string | null
  results: PortalFaelligkeit[]
}

/** Notbremse: 50 Seiten à 50 Posten reichen für jeden realistischen Fall
 *  und verhindern eine Endlosschleife, falls der Server dauerhaft ein
 *  `next` liefert. */
const MAX_FAELLIGKEITEN_SEITEN = 50

/**
 * Der Endpunkt ist paginiert; das Portal zeigt aber immer die komplette,
 * überschaubare Liste der Fälligkeiten einer Person — deshalb werden hier
 * alle Seiten eingesammelt statt Pagination bis in die Komponente
 * durchzureichen.
 */
export async function meineFaelligkeiten(eigentuemerId?: string | null): Promise<PortalFaelligkeit[]> {
  const alle: PortalFaelligkeit[] = []
  // Seiten selbst durchzählen statt `next` zu folgen: DRF baut dort eine
  // ABSOLUTE URL aus dem Request (auf Live z.B. http://192.168.161.50/…).
  // Der Browser läuft auf einer anderen Origin — der Folgeaufruf scheitert
  // und riss vorher die ganze Abfrage mit, sodass gar keine Fälligkeit
  // erschien. Mit einer relativen URL greift wieder der Portal-Client
  // samt Auth-Interceptor.
  for (let seite = 1; seite <= MAX_FAELLIGKEITEN_SEITEN; seite++) {
    const { data } = await portalClient.get<PortalFaelligkeitenSeite>(
      '/faelligkeiten/', { params: { page: seite, ...filterParams(eigentuemerId) } },
    )
    alle.push(...data.results)
    if (!data.next) break
  }
  return alle
}

// ---------------------------------------------------------------------------
// Vorgänge (Spec 1, Kap. 8.2)
// ---------------------------------------------------------------------------

export interface PortalVorgangTyp {
  id: string
  bezeichnung: string
}

export async function vorgangTypen(): Promise<PortalVorgangTyp[]> {
  const { data } = await portalClient.get<PortalVorgangTyp[]>('/vorgang-typen/')
  return data
}

export interface PortalVorgang {
  id: string
  nummer: string
  typ: string
  betreff: string
  status: string
  erstellt_am: string
  faellig_am: string | null
  objekt_id: string | null
  objekt_bezeichnung: string | null
  einheit_id: string | null
  einheit_nr: string | null
  eigentuemer_id?: string | null
  eigentuemer_name?: string | null
}

export interface PortalVorgangEreignis {
  typ: string
  typ_anzeige: string
  text: string | null
  erstellt_am: string
}

export interface PortalVorgangDetail extends PortalVorgang {
  beschreibung: string | null
  ereignisse: PortalVorgangEreignis[]
}

export async function meineVorgaenge(eigentuemerId?: string | null): Promise<PortalVorgang[]> {
  const { data } = await portalClient.get<PortalVorgang[]>(
    '/vorgaenge/', { params: filterParams(eigentuemerId) },
  )
  return data
}

export async function vorgangDetail(id: string): Promise<PortalVorgangDetail> {
  const { data } = await portalClient.get<PortalVorgangDetail>(`/vorgaenge/${id}/`)
  return data
}

export interface NeuerVorgang {
  typ_id: string
  betreff: string
  beschreibung?: string
  einheit_id: string
  /** Pflicht, wenn der Bevollmächtigte mehrere Eigentümer an der Einheit vertritt. */
  eigentuemer_id?: string
}

export async function vorgangAnlegen(werte: NeuerVorgang): Promise<PortalVorgangDetail> {
  const { data } = await portalClient.post<PortalVorgangDetail>('/vorgaenge/', werte)
  return data
}

// Rückantwort des Eigentümers auf einen bestehenden Vorgang.
export async function vorgangAntworten(id: string, text: string): Promise<PortalVorgangDetail> {
  const { data } = await portalClient.post<PortalVorgangDetail>(`/vorgaenge/${id}/antwort/`, { text })
  return data
}

// ---------------------------------------------------------------------------
// Einwilligung, Zustellung und Benachrichtigungen (Spec Portal-Einwilligung)
// ---------------------------------------------------------------------------

export type ZusatzkopieWert = 'keine' | 'email' | 'post'
export type WerbeArt = 'werbung_demme' | 'werbung_maurer'

export interface ZusatzkopieOption {
  wert: ZusatzkopieWert
  bezeichnung: string
  preis: string
  beschreibung: string
  text_sha256: string
}

export interface WerbeOption {
  art: WerbeArt
  firma: string
  text: string
  text_sha256: string
}

export interface EinwilligungTexte {
  version: string
  zustellung: {
    art: string
    ueberschrift: string
    pflicht: boolean
    haken: string
    erlaeuterung: string
    hinweis_ohne_zustimmung: string
    text_sha256: string
  }
  zusatzkopie: {
    art: string
    ueberschrift: string
    hinweis: string
    vorgabe: ZusatzkopieWert
    optionen: ZusatzkopieOption[]
  }
  werbung: {
    ueberschrift: string
    hinweis: string
    optionen: WerbeOption[]
  }
}

export interface EinwilligungZeile {
  wert: string
  zeitpunkt: string
  text_version: string
  quelle: string
  text: string
}

export interface EinwilligungStand {
  portal_zustellung: EinwilligungZeile | null
  zusatzkopie: EinwilligungZeile | null
  werbung_demme: EinwilligungZeile | null
  werbung_maurer: EinwilligungZeile | null
}

export interface EinwilligungAntwort {
  text_version: string
  stand: EinwilligungStand
  erforderlich: boolean
}

export interface EinwilligungDaten extends EinwilligungAntwort {
  texte: EinwilligungTexte
  name: string
  anrede: string
  rolle?: PortalRolle
  vertretene?: PortalVertretener[]
}

export interface EinwilligungSpeichern {
  zustellung: boolean
  zusatzkopie: ZusatzkopieWert
  werbung_demme: boolean
  werbung_maurer: boolean
}

export async function einwilligungLaden(): Promise<EinwilligungDaten> {
  const { data } = await portalClient.get<EinwilligungDaten>('/einwilligung/')
  return data
}

export async function einwilligungSpeichern(werte: EinwilligungSpeichern): Promise<EinwilligungAntwort> {
  const { data } = await portalClient.post<EinwilligungAntwort>('/einwilligung/', werte)
  return data
}

export async function zustellungAendern(
  werte: Partial<{ zusatzkopie: ZusatzkopieWert; werbung_demme: boolean; werbung_maurer: boolean }>,
): Promise<EinwilligungAntwort> {
  const { data } = await portalClient.patch<EinwilligungAntwort>('/meine-daten/zustellung/', werte)
  return data
}

export async function zustellungWiderrufen(): Promise<{ detail: string }> {
  const { data } = await portalClient.post<{ detail: string }>('/meine-daten/zustellung/widerrufen/')
  return data
}

// ---------------------------------------------------------------------------
// Interner Bereich (Mitarbeiter-JWT) — Portal-Zugänge verwalten
// ---------------------------------------------------------------------------

export type RuhtGrund = 'bevollmaechtigter' | 'neu_einladen' | 'keine_vertretenen'

export interface PortalZugangVerwaltung {
  id: string
  person_id: string
  person_name: string
  email: string
  status: 'eingeladen' | 'aktiv' | 'gesperrt' | 'ruht'
  aktiv: boolean
  eingeladen_am: string
  eingeladen_von: string
  erstaktivierung_am: string | null
  letzter_login: string | null
  email_pending: string
  rolle?: PortalRolle
  ruht_grund?: RuhtGrund | null
  ruht_seit?: string | null
  bevollmaechtigter?: { id: string; name: string } | null
  vertretene?: PortalVertretener[]
  einwilligung_status?: {
    status: 'fehlt' | 'erteilt' | 'widerrufen'
    am: string | null
    text_version: string
    aktuell: boolean
  }
}

export interface EinwilligungVerlaufZeile {
  id: string
  art: string
  wert: string
  text_version: string
  text: string
  quelle: string
  zeitpunkt: string
  erfasst_von_name: string
}

export async function einwilligungVerlaufLaden(zugangId: string): Promise<EinwilligungVerlaufZeile[]> {
  const { data } = await client.get<EinwilligungVerlaufZeile[]>(
    `/portal-verwaltung/zugaenge/${zugangId}/einwilligungen/`,
  )
  return data
}

/** Verwaltung darf nur widerrufen oder die Zusatzkopie eintragen (E21), nie zustimmen. */
export async function einwilligungVerwaltungAktion(
  zugangId: string,
  werte: { aktion: 'widerrufen' | 'zusatzkopie'; art?: string; wert?: string },
): Promise<EinwilligungVerlaufZeile[]> {
  const { data } = await client.post<EinwilligungVerlaufZeile[]>(
    `/portal-verwaltung/zugaenge/${zugangId}/einwilligungen/`, werte,
  )
  return data
}

// Diese Aufrufe laufen über den internen Client (Mitarbeiter-JWT), nicht
// über portalClient — es sind Verwaltungsfunktionen, keine Portalfunktionen.
export async function portalZugaengeLaden(personId: string): Promise<PortalZugangVerwaltung[]> {
  const { data } = await client.get<PortalZugangVerwaltung[]>(
    '/portal-verwaltung/zugaenge/', { params: { person: personId } },
  )
  return data
}

export async function portalEinladen(personId: string): Promise<PortalZugangVerwaltung> {
  const { data } = await client.post<PortalZugangVerwaltung>(
    '/portal-verwaltung/zugaenge/einladen/', { person_id: personId },
  )
  return data
}

export async function portalZugangSperren(zugangId: string): Promise<PortalZugangVerwaltung> {
  const { data } = await client.post(`/portal-verwaltung/zugaenge/${zugangId}/sperren/`)
  return data
}

export async function portalZugangEntsperren(zugangId: string): Promise<PortalZugangVerwaltung> {
  const { data } = await client.post(`/portal-verwaltung/zugaenge/${zugangId}/entsperren/`)
  return data
}

// ---------------------------------------------------------------------------
// Portal-Postfach (P3b): Dokumente im Portal, Verwaltung der Zustellungen, Porto-Staffel
// ---------------------------------------------------------------------------

export interface PortalDokument {
  id: string
  titel: string
  kategorie: string
  bereitgestellt_am: string
  eigentuemer_id: string
  eigentuemer_name: string
  objekt_bezeichnung: string
  einheit_id: string | null
  einheit_bezeichnung: string
  zuerst_abgerufen_am: string | null
  neu: boolean
}

export interface DokumenteFilter {
  eigentuemerId?: string | null
  einheitId?: string | null
  ungelesen?: boolean
}

export async function meineDokumente(filter: DokumenteFilter = {}): Promise<PortalDokument[]> {
  const params: Record<string, string> = {}
  if (filter.eigentuemerId) params.eigentuemer = filter.eigentuemerId
  if (filter.einheitId) params.einheit = filter.einheitId
  if (filter.ungelesen) params.ungelesen = 'true'
  const { data } = await portalClient.get<PortalDokument[]>('/dokumente/', { params })
  return data
}

/** Datei als Blob; läuft über den Portal-Client, damit der Authorization-Header mitgeht. */
export async function dokumentLaden(id: string, art: 'ansicht' | 'download'): Promise<Blob> {
  const { data } = await portalClient.get<Blob>(`/dokumente/${id}/datei/`, {
    params: { art }, responseType: 'blob',
  })
  return data
}

export type ZustellungStatus =
  'bereitgestellt' | 'benachrichtigt' | 'benachrichtigung_fehlgeschlagen' | 'abgerufen' | 'zurueckgezogen'
  | 'nachgetragen'

export interface ZustellungAbruf {
  zeitpunkt: string
  art: string
  ip: string
}

export interface PortalZustellung {
  id: string
  person: string
  person_name: string
  zusteller_id: string | null
  zusteller_name: string
  zu_haenden: boolean
  quelle: 'serienlauf' | 'einzelschreiben' | 'versammlung' | 'manuell'
  objekt_bezeichnung: string
  einheit_bezeichnung: string
  dokument: string
  titel: string
  kategorie: string
  schreiben: string | null
  serienlauf: string | null
  ev: string | null
  status: ZustellungStatus
  bereitgestellt_am: string
  benachrichtigt_am: string | null
  benachrichtigung_fehler: string
  erinnert_am: string | null
  erinnerung_fehler: string
  zuerst_abgerufen_am: string | null
  zuletzt_abgerufen_am: string | null
  abruf_anzahl: number
  abrufe: ZustellungAbruf[]
  kopie_kanal: 'keine' | 'email' | 'post'
  kopie_status: 'nicht_noetig' | 'offen' | 'erledigt' | 'fehlgeschlagen'
  kopie_fehler: string
  post_kostenfrei: boolean
  seiten: number | null
  blatt: number | null
  doppelseitig: boolean
  porto_stufe_bezeichnung: string
  porto_cent: number | null
  seitenpreis_cent: number | null
  kosten_cent: number | null
  porto_fehlt: boolean
  zurueckgezogen_am: string | null
  zurueckgezogen_grund: string
  zurueckgezogen_von_name: string
}

export async function zustellungenLaden(
  filter: {
    person?: string; serienlauf?: string; schreiben?: string; ev?: string
    nichtAbgerufen?: boolean; benachrichtigungFehlgeschlagen?: boolean
  } = {},
): Promise<PortalZustellung[]> {
  const params: Record<string, string> = {}
  if (filter.person) params.person = filter.person
  if (filter.serienlauf) params.serienlauf = filter.serienlauf
  if (filter.schreiben) params.schreiben = filter.schreiben
  if (filter.ev) params.ev = filter.ev
  if (filter.nichtAbgerufen) params.nicht_abgerufen = 'true'
  if (filter.benachrichtigungFehlgeschlagen) params.benachrichtigung_fehlgeschlagen = 'true'
  const { data } = await client.get<PortalZustellung[]>('/portal-verwaltung/zustellungen/', { params })
  return data
}

export async function zustellungDetail(id: string): Promise<PortalZustellung> {
  const { data } = await client.get<PortalZustellung>(`/portal-verwaltung/zustellungen/${id}/`)
  return data
}

export async function zustellungZurueckziehen(id: string, grund: string): Promise<PortalZustellung> {
  const { data } = await client.post<PortalZustellung>(
    `/portal-verwaltung/zustellungen/${id}/zurueckziehen/`, { grund },
  )
  return data
}

export async function zustellungBenachrichtigungWiederholen(id: string): Promise<PortalZustellung> {
  const { data } = await client.post<PortalZustellung>(
    `/portal-verwaltung/zustellungen/${id}/benachrichtigung-wiederholen/`,
  )
  return data
}

export async function zustellungBereitstellen(personId: string, dokumentId: string): Promise<PortalZustellung> {
  const { data } = await client.post<PortalZustellung>(
    '/portal-verwaltung/zustellungen/bereitstellen/', { person_id: personId, dokument_id: dokumentId },
  )
  return data
}

export interface PortoStufe {
  id: string
  bezeichnung: string
  bis_blatt: number
  preis_cent: number
  gueltig_ab: string
  erstellt_am: string
  benutzt: boolean
}

export interface PortoStufeNeu {
  bezeichnung: string
  bis_blatt: number
  preis_cent: number
  gueltig_ab: string
}

export async function portoStaffelLaden(): Promise<PortoStufe[]> {
  const { data } = await client.get<PortoStufe[]>('/portal-verwaltung/porto-staffel/')
  return data
}

export async function portoStufeAnlegen(werte: PortoStufeNeu): Promise<PortoStufe> {
  const { data } = await client.post<PortoStufe>('/portal-verwaltung/porto-staffel/', werte)
  return data
}

export async function portoStufeLoeschen(id: string): Promise<void> {
  await client.delete(`/portal-verwaltung/porto-staffel/${id}/`)
}

export async function portoStaffelKopieren(gueltigAb: string, vonGueltigAb?: string): Promise<PortoStufe[]> {
  const { data } = await client.post<PortoStufe[]>('/portal-verwaltung/porto-staffel/kopieren/', {
    gueltig_ab: gueltigAb, ...(vonGueltigAb ? { von_gueltig_ab: vonGueltigAb } : {}),
  })
  return data
}

// ── Postkopien-Listen und Werbe-Export (P4c) ────────────────────────────────

/** Genau einer der Filter ist zu setzen (sonst 400 vom Backend). */
export type PostkopienFilter = { serienlauf: string } | { ev: string } | { monat: string }

export interface PostkopieZeile {
  id: string
  eigentuemer_nr: string
  eigentuemer_name: string
  zu_haenden: string
  anschrift: string
  objekt: string
  einheit: string
  dokument: string
  datum: string
  seiten: number
  blatt: number
  porto_stufe: string
  porto_eur: string
  seitenpreis_eur: string
  seiten_eur: string
  summe_eur: string
  kostenfrei: 'ja' | 'nein'
  kopie_status: string
  hinweis: string
  porto_cent: number | null
  seiten_cent: number | null
  summe_cent: number | null
  porto_fehlt: boolean
}

export interface PostkopienSumme {
  anzahl: number
  seiten: number
  blatt: number
  porto_cent: number
  seiten_cent: number
  summe_cent: number
  anzahl_porto_fehlt: number
}

export interface PostkopienListe {
  zeilen: PostkopieZeile[]
  summe: PostkopienSumme
}

export async function postkopienLaden(filter: PostkopienFilter): Promise<PostkopienListe> {
  const { data } = await client.get<PostkopienListe>('/portal-verwaltung/postkopien/', { params: filter })
  return data
}

export type WerbeFirma = 'maurer' | 'demme'

export interface WerbeExport {
  id: string
  zeitpunkt: string
  firma: WerbeFirma
  anzahl_neu: number
  anzahl_widerrufen: number
  erstellt_von: string
  csv_url: string
}

export async function werbeExporteLaden(firma?: WerbeFirma): Promise<WerbeExport[]> {
  const { data } = await client.get<WerbeExport[]>('/portal-verwaltung/werbe-export/', {
    params: firma ? { firma } : undefined,
  })
  return data
}

export async function werbeExportErstellen(firma: WerbeFirma): Promise<WerbeExport> {
  const { data } = await client.post<WerbeExport>('/portal-verwaltung/werbe-export/', { firma })
  return data
}

/** CSV-Downloads (Blob über den Mitarbeiter-Client, damit der Auth-Header mitgeht). */
export function postkopienCsvHerunterladen(filter: PostkopienFilter): Promise<void> {
  return csvHerunterladen('/portal-verwaltung/postkopien/csv/', filter, 'postkopien.csv')
}

export function werbeExportCsvHerunterladen(export_: WerbeExport): Promise<void> {
  // csv_url ist ein absoluter Pfad inkl. /api/v1; der Client hat denselben baseURL-Präfix.
  const pfad = export_.csv_url.replace(/^\/api\/v1/, '')
  return csvHerunterladen(pfad, undefined, `werbe_export_${export_.firma}_${export_.id}.csv`)
}

export function werbeGesamtlisteHerunterladen(firma: WerbeFirma): Promise<void> {
  return csvHerunterladen(
    '/portal-verwaltung/werbe-export/gesamtliste/', { firma }, `werbe_gesamtliste_${firma}.csv`,
  )
}

// --- Sammeleinladung je Liegenschaft ---

export interface SammeleinladungKandidat {
  person_id: string
  name: string
  personennummer: string
  person_typ: string
  fuer: string[]
  einheiten: string[]
  email: string
  kategorie: 'einladen' | 'erneut' | 'uebersprungen'
  grund: string
}

export interface SammeleinladungVorschau {
  kandidaten: SammeleinladungKandidat[]
  zaehler: { einladen: number; erneut: number; uebersprungen: number }
}

export interface SammeleinladungProtokoll {
  id: string
  objekt: string
  erstellt_am: string
  erstellt_von: string
  anzahl_geplant: number
  anzahl_versendet: number
  anzahl_fehler: number
  status: 'laufend' | 'fertig'
  fehler: { person: string; text: string }[]
}

export async function sammeleinladungVorschau(objekt: string): Promise<SammeleinladungVorschau> {
  const { data } = await client.get<SammeleinladungVorschau>(
    '/portal-verwaltung/sammeleinladung/vorschau/', { params: { objekt } })
  return data
}

export async function sammeleinladungStarten(
  objekt: string, personIds: string[], erneut: boolean,
): Promise<SammeleinladungProtokoll> {
  const { data } = await client.post<SammeleinladungProtokoll>(
    '/portal-verwaltung/sammeleinladung/', { objekt, person_ids: personIds, erneut })
  return data
}

export async function sammeleinladungStatus(id: string): Promise<SammeleinladungProtokoll> {
  const { data } = await client.get<SammeleinladungProtokoll>(
    `/portal-verwaltung/sammeleinladung/${id}/`)
  return data
}

export async function sammeleinladungLaeufe(objekt: string): Promise<SammeleinladungProtokoll[]> {
  const { data } = await client.get<SammeleinladungProtokoll[]>(
    '/portal-verwaltung/sammeleinladung/', { params: { objekt } })
  return data
}
