import client from './client'
import type { BKHinweis, BKSchluesselArt } from './mietBkStammdaten'

/**
 * Betriebskostenabrechnung Mieter ZH/SEV (Mietbuchhaltung Stufe 6b-6c, UI 6e). Pfade relativ zum Client (`/api/v1` steckt im Client).
 * Beträge als String ("1190.00"), Daten als ISO. Fehler: 400 {"error", "hindernisse"?}, 409 {"error", "code"} (veraltet,
 * kosten_veraltet, status, schalter_aus, ust_schalter_aus, offener_nachfolger, storno_blockiert), 403 (Fristausnahme nur Superuser).
 * Bei steuerfreien Verträgen steht in `*_netto` der Brutto-Betrag (Semantik 6b): das UI zeigt dort nur Brutto-Beträge.
 */

export type BKStatus = 'entwurf'|'berechnet'|'geprueft'|'verbucht'|'versendet'|'storniert'|'ersetzt'
export type BKQuelle = 'buchungen'|'manuell'|'extern_heizkosten'|'weg_abrechnung'
export type BKBuchungsstatus = 'keine'|'offen'|'nachzahlung'|'erstattung'|'storniert'
export interface BKKostenposition { id: string; abrechnung: string; kostenart: string; kostenart_code: string; kostenart_bezeichnung: string; kontonummer: string; bezeichnung: string; quelle: BKQuelle; betrag_netto: string; ust_beleg: string; betrag_brutto: string; vorsteuer_kz_info: string; schluessel: BKSchluesselArt; umlegen: boolean; begruendung: string; herkunft: Record<string, unknown>|null; erstellt_von: number|null; erstellt_am: string }
export interface BKNutzungsabschnitt { id: string; einheit: string; einheit_nr: string; mietvertrag: string|null; vertragsnummer: string|null; mieter_name: string|null; leerstand: boolean; von: string; bis: string; tage: number; personen: number|string }
export interface BKMieterposition { id?: string; kostenposition: string; bezeichnung: string; kontonummer: string; wert_nutzer: string; wert_gesamt: string; tage: number; anteil: string; betrag_netto: string; betrag_brutto: string }
export interface BKMieterabrechnung { id?: string; mietvertrag: string; vertragsnummer: string; mieter_name: string; einheit_nr: string; personenkonto: string|null; von: string; bis: string; tage: number; umsatzsteuer_option: boolean; ust_satz: string; buchungsmethode: string; mietverhaeltnis_art: string; kosten_netto: string; kosten_ust: string; kosten_brutto: string; vz_soll_netto: string; vz_soll_ust: string; vz_bezahlt: string; vz_offen: string; vz_altsystem_netto: string; vz_altsystem_ust: string; vz_altsystem_begruendung: string; ergebnis_netto: string; ergebnis_ust: string; ergebnis_brutto: string; vorher_verbucht_netto: string; vorher_verbucht_ust: string; vorher_verbucht_brutto: string; buchung_netto: string; buchung_ust: string; buchung_brutto: string; richtung: 'nachzahlung'|'erstattung'|null; sollstellung?: { id: string; opos_nr: string; status: string; faellig_am: string; summe_brutto: string; ist_betrag: string }|null; gutschrift?: { id: string; betrag: string; guthaben: string; status: string; zahlungsdatum: string }|null; buchungsstatus?: BKBuchungsstatus; positionen: BKMieterposition[] }
export interface BKAbstimmungEintrag { kennung: 'A-BK1'|'A-BK2'; titel: string; status: 'ok'|'hinweis'; text: string; betrag: string|null }
export interface BKAbrechnung { id: string; objekt: string; objekt_bezeichnung: string; wirtschaftsjahr: string|null; zeitraum_von: string; zeitraum_bis: string; version: number; ersetzt: string|null; ersetzt_durch: string|null; status: BKStatus; abrechnungsdatum: string|null; frist_bis: string; frist_ausnahme_begruendung: string; frist_ausnahme_von: number|null; frist_ausnahme_am: string|null; kostenbasis_hash: string; vorschau_hash: string; summe_kosten: string; summe_umgelegt: string; summe_vermieteranteil: string; summe_nicht_umlagefaehig: string; aenderbar: boolean; erstellt_von: number|null; erstellt_am: string; berechnet_am: string|null; geprueft_am: string|null; verbucht_von: number|null; verbucht_am: string|null; versendet_am: string|null; storniert_von: number|null; storniert_am: string|null; storno_grund: string }
export interface BKAbrechnungDetail extends BKAbrechnung { kostenpositionen: BKKostenposition[]; nutzungsabschnitte: BKNutzungsabschnitt[]; mieterabrechnungen: BKMieterabrechnung[]; altsystem_vz: Record<string,{netto:string;ust:string;begruendung:string}>; hindernisse: BKHinweis[]; warnungen: BKHinweis[]; berechenbar: boolean; hinweise: BKHinweis[]; abstimmung: BKAbstimmungEintrag[] }
export interface BKVorschau { abrechnung: string; status: BKStatus; vorschau_hash: string; kostenbasis_hash: string; vollstaendig: boolean; berechenbar: boolean; summen: { kosten: string; umgelegt: string; vermieteranteil: string; vermieteranteil_netto: string; nicht_umlagefaehig: string }; kostenpositionen: Array<{ id: string; bezeichnung: string; kontonummer: string; quelle: BKQuelle; schluessel: BKSchluesselArt; vorsteuer_kz_info: string; betrag_netto: string; ust_beleg: string; betrag_brutto: string; summe_gebucht: string|null; abweichung: string|null }>; mieterabrechnungen: BKMieterabrechnung[]; vermieteranteil: Array<{ kostenposition: string; bezeichnung: string; kontonummer: string; netto: string; brutto: string; gruende: unknown }>; hinweise: BKHinweis[]; hindernisse: BKHinweis[]; warnungen: BKHinweis[] }
export interface BKBuchungszeile { art: 'erloes'|'ust'|'nebenbuch'; betrag: string; soll: string; haben: string; steuer_kz: string; ust_satz: string|null; ba: string; buchungsdatum: string; methode: string; buchung: boolean; faellig_am: string|null; hinweis: string }
export interface BKVerbuchungMieter { mieterabrechnung: string; mietvertrag: string; vertragsnummer: string; mieter_name: string; personenkonto: string|null; personenkonto_nummer: string|null; art: 'nachzahlung'|'erstattung'|'keine'; netto: string; ust: string; brutto: string; umsatzsteuer_option: boolean; ust_satz: string; ergebnis_netto: string; ergebnis_ust: string; ergebnis_brutto: string; vorher_verbucht_netto: string; vorher_verbucht_ust: string; vorher_verbucht_brutto: string; methode: string; faellig_am: string|null; zeilen: BKBuchungszeile[] }
export interface BKSchalter { aktiv: boolean; ust_aktiv: boolean; folgestellen_fertig: boolean; ust_noetig: boolean; frei: boolean; grund: string|null }
export interface BKVerbuchungsvorschau { abrechnung: string; status: BKStatus; abrechnungsdatum: string; frist_bis: string; vorschau_hash: string; veraltet: boolean; schalter: BKSchalter; mieter: BKVerbuchungMieter[]; summen: { nachzahlung: string; erstattung: string }; hindernisse: BKHinweis[]; warnungen: BKHinweis[]; verbuchbar: boolean }
export interface BKKostenpositionEingabe { kostenart: string; kontonummer?: string; bezeichnung: string; betrag_netto: string; ust_beleg?: string; schluessel: BKSchluesselArt; begruendung: string; quelle: Exclude<BKQuelle,'buchungen'> }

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
}
