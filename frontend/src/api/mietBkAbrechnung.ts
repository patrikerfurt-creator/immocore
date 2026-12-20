import client from './client'
import type { BKHinweis, BKSchluesselArt } from './mietBkStammdaten'

/**
 * Betriebskostenabrechnung Mieter ZH/SEV (Mietbuchhaltung Stufe 6b-6c, UI 6e). Pfade relativ zum Client (`/api/v1` steckt im Client).
 * Beträge als String ("1190.00"), Daten als ISO. Fehler: 400 {"error", "hindernisse"?}, 409 {"error", "code"} (veraltet,
 * kosten_veraltet, status, schalter_aus, ust_schalter_aus, offener_nachfolger, storno_blockiert, schreiben_offen, schreiben_fehlt, versand_vorhanden), 403 (Fristausnahme nur Superuser).
 * Bei steuerfreien Verträgen steht in `*_netto` der Brutto-Betrag (Semantik 6b): das UI zeigt dort nur Brutto-Beträge.
 */

export type BKStatus = 'entwurf'|'berechnet'|'geprueft'|'verbucht'|'versendet'|'storniert'|'ersetzt'
export type BKQuelle = 'buchungen'|'manuell'|'extern_heizkosten'|'weg_abrechnung'
export type BKBuchungsstatus = 'keine'|'offen'|'nachzahlung'|'erstattung'|'storniert'
export interface BKKostenposition { id: string; abrechnung: string; kostenart: string; kostenart_code: string; kostenart_bezeichnung: string; kontonummer: string; bezeichnung: string; quelle: BKQuelle; betrag_netto: string; ust_beleg: string; betrag_brutto: string; vorsteuer_kz_info: string; schluessel: BKSchluesselArt; umlegen: boolean; begruendung: string; herkunft: Record<string, unknown>|null; erstellt_von: number|null; erstellt_am: string }
export interface BKNutzungsabschnitt { id: string; einheit: string; einheit_nr: string; mietvertrag: string|null; vertragsnummer: string|null; mieter_name: string|null; leerstand: boolean; von: string; bis: string; tage: number; personen: number|string }
export interface BKMieterposition { id?: string; kostenposition: string; bezeichnung: string; kontonummer: string; wert_nutzer: string; wert_gesamt: string; tage: number; anteil: string; betrag_netto: string; betrag_brutto: string }
/** 6d: Fristampel des Backends (§ 556 Abs. 3 BGB). `code`: nicht_aktiv, keine_nachzahlung, keine_ausschlussfrist, zugang_fristgerecht, zugang_nach_frist, frist_abgelaufen, frist_knapp, frist_naht, frist_offen, keine_mieterabrechnung. */
export type BKFristZustand = 'keine'|'info'|'gruen'|'gelb'|'rot'
export interface BKFristAmpelDaten { zustand: BKFristZustand; code: string; text: string; frist_bis: string; tage_bis_frist: number; zugang_am: string|null }
export interface BKDokumentRef { id: string; dateiname: string; sha256: string }
export interface BKSchreibenRef { id: string; nummer: string; status: string; kanal: string }
export type BKVersandweg = 'email'|'brief'|'persoenlich'|'bote'|'einschreiben'|'sonstig'
export type BKZugangArt = 'email_vermutet'|'brief_vermutet'|'einschreiben'|'bote'|'persoenlich'|'sonstig'
/** Manuell erfassbare Zugangsarten (`*_vermutet` setzt nur die Übernahme des Vorschlags). */
export type BKZugangArtManuell = 'einschreiben'|'bote'|'persoenlich'|'sonstig'
export interface BKZugangVorschlag { zugang_am: string; zugang_art: 'email_vermutet'|'brief_vermutet'; versandtag: string; puffer_tage: number; uebernehmbar: boolean }
export interface BKVersandstand { gesamt: number; mit_pdf: number; versendet: number; zugegangen: number }
export interface BKMieterabrechnung { id?: string; mietvertrag: string; vertragsnummer: string; mieter_name: string; einheit_nr: string; personenkonto: string|null; von: string; bis: string; tage: number; umsatzsteuer_option: boolean; ust_satz: string; buchungsmethode: string; mietverhaeltnis_art: string; kosten_netto: string; kosten_ust: string; kosten_brutto: string; vz_soll_netto: string; vz_soll_ust: string; vz_bezahlt: string; vz_offen: string; vz_altsystem_netto: string; vz_altsystem_ust: string; vz_altsystem_begruendung: string; ergebnis_netto: string; ergebnis_ust: string; ergebnis_brutto: string; vorher_verbucht_netto: string; vorher_verbucht_ust: string; vorher_verbucht_brutto: string; buchung_netto: string; buchung_ust: string; buchung_brutto: string; richtung: 'nachzahlung'|'erstattung'|null; sollstellung?: { id: string; opos_nr: string; status: string; faellig_am: string; summe_brutto: string; ist_betrag: string }|null; gutschrift?: { id: string; betrag: string; guthaben: string; status: string; zahlungsdatum: string }|null; buchungsstatus?: BKBuchungsstatus; positionen: BKMieterposition[]
  /** 6d: Ausgabe, Versand, Zugang, Frist (nur im Detail der Abrechnung; die Vorschau liefert sie nicht). */
  dokument?: BKDokumentRef|null; rechnungsnummer?: string|null; schreiben?: BKSchreibenRef|null; versandweg?: BKVersandweg|''; versendet_am?: string|null
  zugang_am?: string|null; zugang_art?: BKZugangArt|''; zugang_nachweis?: string; zugang_erfasst_am?: string|null; zugang_vorschlag?: BKZugangVorschlag|null; fristampel?: BKFristAmpelDaten }
export interface BKAbstimmungEintrag { kennung: 'A-BK1'|'A-BK2'; titel: string; status: 'ok'|'hinweis'; text: string; betrag: string|null }
export interface BKAbrechnung { id: string; objekt: string; objekt_bezeichnung: string; wirtschaftsjahr: string|null; zeitraum_von: string; zeitraum_bis: string; version: number; ersetzt: string|null; ersetzt_durch: string|null; status: BKStatus; abrechnungsdatum: string|null; frist_bis: string; frist_ausnahme_begruendung: string; frist_ausnahme_von: number|null; frist_ausnahme_am: string|null; kostenbasis_hash: string; vorschau_hash: string; summe_kosten: string; summe_umgelegt: string; summe_vermieteranteil: string; summe_nicht_umlagefaehig: string; aenderbar: boolean; erstellt_von: number|null; erstellt_am: string; berechnet_am: string|null; geprueft_am: string|null; verbucht_von: number|null; verbucht_am: string|null; versendet_am: string|null; storniert_von: number|null; storniert_am: string|null; storno_grund: string }
export interface BKAbrechnungDetail extends BKAbrechnung { kostenpositionen: BKKostenposition[]; nutzungsabschnitte: BKNutzungsabschnitt[]; mieterabrechnungen: BKMieterabrechnung[]; altsystem_vz: Record<string,{netto:string;ust:string;begruendung:string}>; hindernisse: BKHinweis[]; warnungen: BKHinweis[]; berechenbar: boolean; hinweise: BKHinweis[]; abstimmung: BKAbstimmungEintrag[]; versandstand?: BKVersandstand; fristampel?: BKFristAmpelDaten }
export interface BKVorschau { abrechnung: string; status: BKStatus; vorschau_hash: string; kostenbasis_hash: string; vollstaendig: boolean; berechenbar: boolean; summen: { kosten: string; umgelegt: string; vermieteranteil: string; vermieteranteil_netto: string; nicht_umlagefaehig: string }; kostenpositionen: Array<{ id: string; bezeichnung: string; kontonummer: string; quelle: BKQuelle; schluessel: BKSchluesselArt; vorsteuer_kz_info: string; betrag_netto: string; ust_beleg: string; betrag_brutto: string; summe_gebucht: string|null; abweichung: string|null }>; mieterabrechnungen: BKMieterabrechnung[]; vermieteranteil: Array<{ kostenposition: string; bezeichnung: string; kontonummer: string; netto: string; brutto: string; gruende: unknown }>; hinweise: BKHinweis[]; hindernisse: BKHinweis[]; warnungen: BKHinweis[] }
export interface BKBuchungszeile { art: 'erloes'|'ust'|'nebenbuch'; betrag: string; soll: string; haben: string; steuer_kz: string; ust_satz: string|null; ba: string; buchungsdatum: string; methode: string; buchung: boolean; faellig_am: string|null; hinweis: string }
export interface BKVerbuchungMieter { mieterabrechnung: string; mietvertrag: string; vertragsnummer: string; mieter_name: string; personenkonto: string|null; personenkonto_nummer: string|null; art: 'nachzahlung'|'erstattung'|'keine'; netto: string; ust: string; brutto: string; umsatzsteuer_option: boolean; ust_satz: string; ergebnis_netto: string; ergebnis_ust: string; ergebnis_brutto: string; vorher_verbucht_netto: string; vorher_verbucht_ust: string; vorher_verbucht_brutto: string; methode: string; faellig_am: string|null; zeilen: BKBuchungszeile[] }
export interface BKSchalter { aktiv: boolean; ust_aktiv: boolean; folgestellen_fertig: boolean; ust_noetig: boolean; frei: boolean; grund: string|null }
export interface BKVerbuchungsvorschau { abrechnung: string; status: BKStatus; abrechnungsdatum: string; frist_bis: string; vorschau_hash: string; veraltet: boolean; schalter: BKSchalter; mieter: BKVerbuchungMieter[]; summen: { nachzahlung: string; erstattung: string }; hindernisse: BKHinweis[]; warnungen: BKHinweis[]; verbuchbar: boolean }
export interface BKKostenpositionEingabe { kostenart: string; kontonummer?: string; bezeichnung: string; betrag_netto: string; ust_beleg?: string; schluessel: BKSchluesselArt; begruendung: string; quelle: Exclude<BKQuelle,'buchungen'> }

/** 6d-2: Zeile der Versandvorschau je Mieterabrechnung. `zustand`: bereit, vorbereitet, versendet, blockiert. */
export type BKVersandZustand = 'bereit'|'vorbereitet'|'versendet'|'blockiert'
export interface BKVersandMieter { mieterabrechnung: string; mietvertrag: string; vertragsnummer: string; mieter_name: string; empfaenger_name: string; ergebnis_brutto: string; buchung_brutto: string; dokument: boolean; kanal: string|null; kanal_hinweis: string; schreiben: BKSchreibenRef|null; versandweg: BKVersandweg|''; versendet_am: string|null; zugang_am: string|null; zugang_art: BKZugangArt|''; fristampel: BKFristAmpelDaten; zustand: BKVersandZustand; hindernisse: BKHinweis[]; warnungen: BKHinweis[] }
/** Der Schalterstand der Versandvorschau kennt kein `ust_noetig` (der Versand selbst braucht nur den Hauptschalter). */
export interface BKVersandSchalter { aktiv: boolean; ust_aktiv: boolean; folgestellen_fertig: boolean; frei: boolean; grund: string|null }
export interface BKVersandvorschau { abrechnung: string; status: BKStatus; frist_bis: string; heute: string; schalter: BKVersandSchalter; mieter: BKVersandMieter[]; versandstand: BKVersandstand; hindernisse: BKHinweis[]; warnungen: BKHinweis[]; versandbereit: boolean }
export interface BKVersandEingabe { mieterabrechnung_ids?: string[]; kanal?: 'brief' }
export interface BKVersandManuellEingabe { versandweg: BKVersandweg; versendet_am: string; nachweis: string }
export interface BKZugangEingabe { zugang_am: string; zugang_art: BKZugangArtManuell; nachweis: string }
/** 6d-1: PDF-Download. `art`: final (gespeichertes DMS-PDF), entwurf (Wasserzeichen), belegliste (Header `X-BK-PDF-Art`). */
export type BKPdfArt = 'final'|'entwurf'|'belegliste'
export interface BKPdfDownload { blob: Blob; art: BKPdfArt|null; dateiname: string|null }

const dateinameAus = (disposition: unknown): string | null => {
  const m = typeof disposition === 'string' ? /filename="?([^";]+)"?/i.exec(disposition) : null
  return m ? m[1] : null
}

/**
 * Bei einem Fehler liefert axios mit `responseType: 'blob'` den Body als Blob. Damit `apiFehler`/`bkFehler` den Backend-Text (JSON) lesen,
 * wird der Blob hier wieder in das JSON-Objekt zurückverwandelt.
 */
const leseBlobText = (blob: Blob): Promise<string> =>
  typeof blob.text === 'function'
    ? blob.text()
    : new Promise((ok, fehler) => {
      const leser = new FileReader()
      leser.onload = () => ok(String(leser.result ?? ''))
      leser.onerror = () => fehler(leser.error)
      leser.readAsText(blob)
    })

async function entpackeBlobFehler(e: unknown): Promise<never> {
  const antwort = (e as { response?: { data?: unknown } })?.response
  if (antwort && typeof Blob !== 'undefined' && antwort.data instanceof Blob) {
    try { antwort.data = JSON.parse(await leseBlobText(antwort.data)) } catch { antwort.data = undefined }
  }
  throw e
}

async function ladePdf(pfad: string): Promise<BKPdfDownload> {
  try {
    const r = await client.get<Blob>(pfad, { responseType: 'blob' })
    const art = r.headers?.['x-bk-pdf-art']
    return { blob: r.data, art: typeof art === 'string' ? art as BKPdfArt : null, dateiname: dateinameAus(r.headers?.['content-disposition']) }
  } catch (e) {
    return entpackeBlobFehler(e)
  }
}

const A = (id: string) => `/bk/abrechnungen/${id}/`
export const mietBkAbrechnungApi = {
  liste: (objektId: string) => client.get<BKAbrechnung[]>(`/objekte/${objektId}/bk-abrechnungen/`).then(r => r.data),
  anlegen: (objektId: string, d: { wirtschaftsjahr?: string; zeitraum_von?: string; zeitraum_bis?: string }) =>
    client.post<BKAbrechnungDetail>(`/objekte/${objektId}/bk-abrechnungen/`, d).then(r => r.data),
  detail: (id: string) => client.get<BKAbrechnungDetail>(A(id)).then(r => r.data),
  loeschen: (id: string) => client.delete(A(id)),
  ermittleKosten: (id: string) => client.post<BKAbrechnungDetail>(`${A(id)}ermittle-kosten/`, {}).then(r => r.data),
  ermittleAbschnitte: (id: string) => client.post<BKAbrechnungDetail>(`${A(id)}ermittle-abschnitte/`, {}).then(r => r.data),
  positionAnlegen: (id: string, d: BKKostenpositionEingabe) => client.post<BKKostenposition>(`${A(id)}kostenpositionen/`, d).then(r => r.data),
  positionLoeschen: (id: string, positionId: string) => client.delete(`${A(id)}kostenpositionen/${positionId}/`),
  externeVerteilung: (id: string, positionId: string, d: { verteilung: Record<string,{ betrag_netto: string; betrag_brutto: string }>; begruendung: string }) =>
    client.post<BKAbrechnungDetail>(`${A(id)}kostenpositionen/${positionId}/externe-verteilung/`, d).then(r => r.data),
  altsystemVorauszahlung: (id: string, d: { mietvertrag: string; netto: string; ust: string; begruendung: string }) =>
    client.post<BKAbrechnungDetail>(`${A(id)}altsystem-vorauszahlung/`, d).then(r => r.data),
  vorschau: (id: string) => client.get<BKVorschau>(`${A(id)}vorschau/`).then(r => r.data),
  berechne: (id: string) => client.post<BKAbrechnungDetail>(`${A(id)}berechne/`, {}).then(r => r.data),
  pruefen: (id: string) => client.post<BKAbrechnungDetail>(`${A(id)}pruefen/`, {}).then(r => r.data),
  pruefungZuruecknehmen: (id: string) => client.post<BKAbrechnungDetail>(`${A(id)}pruefung-zuruecknehmen/`, {}).then(r => r.data),
  zuruecksetzen: (id: string) => client.post<BKAbrechnungDetail>(`${A(id)}zuruecksetzen/`, {}).then(r => r.data),
  verbuchungsvorschau: (id: string, abrechnungsdatum?: string) =>
    client.get<BKVerbuchungsvorschau>(`${A(id)}verbuchungsvorschau/`, { params: abrechnungsdatum ? { abrechnungsdatum } : {} }).then(r => r.data),
  verbuchen: (id: string, d: { vorschau_hash: string; abrechnungsdatum?: string; frist_ausnahme_begruendung?: string }) =>
    client.post<BKAbrechnungDetail>(`${A(id)}verbuchen/`, d).then(r => r.data),
  korrektur: (id: string) => client.post<BKAbrechnungDetail>(`${A(id)}korrektur/`, {}).then(r => r.data),
  stornieren: (id: string, grund: string) => client.post<BKAbrechnungDetail>(`${A(id)}stornieren/`, { grund }).then(r => r.data),

  // 6d-1: Ausgabe (PDF als Blob; Header X-BK-PDF-Art sagt, ob final oder Entwurf)
  mieterabrechnungPdf: (maId: string) => ladePdf(`/bk/mieterabrechnungen/${maId}/pdf/`),
  sammelPdf: (id: string) => ladePdf(`${A(id)}pdf/`),
  belegliste: (id: string) => ladePdf(`${A(id)}belegliste/`),
  pdfErzeugen: (id: string, d: { mieterabrechnung_ids?: string[] } = {}) =>
    client.post<BKAbrechnungDetail>(`${A(id)}pdf-erzeugen/`, d).then(r => r.data),

  // 6d-2: Versand über die Korrespondenz (kanal nur 'brief')
  versandvorschau: (id: string, kanal?: 'brief') =>
    client.get<BKVersandvorschau>(`${A(id)}versandvorschau/`, { params: kanal ? { kanal } : {} }).then(r => r.data),
  versandVorbereiten: (id: string, d: BKVersandEingabe = {}) => client.post<BKAbrechnungDetail>(`${A(id)}versand-vorbereiten/`, d).then(r => r.data),
  versenden: (id: string, d: BKVersandEingabe = {}) => client.post<BKAbrechnungDetail>(`${A(id)}versenden/`, d).then(r => r.data),

  // 6d-3: Versand außerhalb des Systems, Zugang
  versandManuell: (maId: string, d: BKVersandManuellEingabe) =>
    client.post<BKAbrechnungDetail>(`/bk/mieterabrechnungen/${maId}/versand-manuell/`, d).then(r => r.data),
  zugangErfassen: (maId: string, d: BKZugangEingabe) =>
    client.post<BKAbrechnungDetail>(`/bk/mieterabrechnungen/${maId}/zugang/`, d).then(r => r.data),
  zugangUebernehmen: (id: string, mieterabrechnungIds: string[]) =>
    client.post<BKAbrechnungDetail>(`${A(id)}zugang-uebernehmen/`, { mieterabrechnung_ids: mieterabrechnungIds }).then(r => r.data),
}
