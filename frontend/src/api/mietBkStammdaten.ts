import client from './client'

/**
 * Stammdaten der Betriebskostenabrechnung Mieter ZH/SEV (Mietbuchhaltung Stufe 6a/6e): Kostenarten, Kostenzuordnungen je Objekt,
 * Vorbelegung, Hindernisse. Pfade relativ zum Client (`/api/v1` steckt im Client). Beträge/Dezimalwerte als String, Daten als ISO.
 * Fehler: 400 {"error": Text} bzw. DRF-Feld-Dict (lesbar über `apiFehler` aus ./fehler).
 */

export type BKSchluesselArt = 'flaeche' | 'einheiten' | 'personen' | 'mea' | 'direkt' | 'verbrauch' | 'extern'
export type BKSchwere = 'hindernis' | 'warnung' | 'info'

export interface BKHinweis {
  code: string
  schwere: BKSchwere
  art?: string
  konto: string | null
  meldung: string
  mietvertrag_id?: string
  [k: string]: unknown
}

export interface BKKostenart {
  id: string
  code: string
  bezeichnung: string
  betrkv_nr: number | null
  wohnraum_zulaessig: boolean
  gewerbe_zusatz: boolean
  heizkosten: boolean
  haushaltsnah_35a: boolean
  aktiv: boolean
  sortierung: number
  hinweis: string
}

export interface BKKostenzuordnung {
  id: string
  objekt: string
  kontonummer: string
  kostenart: string
  kostenart_code: string
  kostenart_bezeichnung: string
  verteilerschluessel: string | null
  verteilerschluessel_bezeichnung: string | null
  warnungen: string[]
  schluessel_art: BKSchluesselArt
  gueltig_ab: string
  umlegen: boolean
  bemerkung: string
  erstellt_von: number | null
  erstellt_am: string
}

export type BKKostenzuordnungEingabe = Pick<
  BKKostenzuordnung,
  'objekt' | 'kontonummer' | 'kostenart' | 'verteilerschluessel' | 'schluessel_art' | 'gueltig_ab' | 'umlegen' | 'bemerkung'
>

export interface BKVorbelegung {
  kontonummer: string
  kontoname: string
  kostenart_id: string
  kostenart_code: string
  kostenart_bezeichnung: string
  schluessel_art: BKSchluesselArt
  verteilerschluessel_id: string | null
  verteilerschluessel_bezeichnung: string | null
  umlegen: boolean
}

export interface BKObjektFelder {
  id: string
  objektnummer: string
  objekt_typ: string
  bk_kostenquelle: 'buchungen' | 'manuell'
  bk_kostenquelle_empfehlung: 'buchungen' | 'manuell'
  bk_faelligkeit_tage: number
  bk_leerstand_personen: number
}

export interface BKStammdaten {
  objekt: BKObjektFelder
  zuordnungen: BKKostenzuordnung[]
  vorbelegung: BKVorbelegung[]
  hindernisse: BKHinweis[]
}

export interface BKVorbelegungErgebnis {
  angelegt: number
  kontonummern: string[]
  uebersprungen: string[]
}

export const mietBkStammdatenApi = {
  kostenarten: (nurAktiv = true) =>
    client.get<BKKostenart[]>('/bk/kostenarten/', { params: nurAktiv ? { aktiv: '1' } : {} }).then(r => r.data),
  stammdaten: (objektId: string) => client.get<BKStammdaten>(`/objekte/${objektId}/bk-stammdaten/`).then(r => r.data),
  uebernehmeVorbelegung: (objektId: string, gueltig_ab?: string) =>
    client.post<BKVorbelegungErgebnis>(
      `/objekte/${objektId}/bk-stammdaten/uebernehme-vorbelegung/`, gueltig_ab ? { gueltig_ab } : {},
    ).then(r => r.data),
  zuordnungen: (objektId: string) =>
    client.get<BKKostenzuordnung[]>('/bk/kostenzuordnungen/', { params: { objekt: objektId } }).then(r => r.data),
  zuordnungAnlegen: (d: BKKostenzuordnungEingabe) => client.post<BKKostenzuordnung>('/bk/kostenzuordnungen/', d).then(r => r.data),
  zuordnungAendern: (id: string, d: Partial<BKKostenzuordnungEingabe>) =>
    client.patch<BKKostenzuordnung>(`/bk/kostenzuordnungen/${id}/`, d).then(r => r.data),
  zuordnungLoeschen: (id: string) => client.delete(`/bk/kostenzuordnungen/${id}/`),
  /** Objektfelder über die vorhandene Objekt-API (PATCH /objekte/<id>/; ObjektSerializer fields='__all__'). */
  objektFelder: (
    objektId: string,
    d: Partial<Pick<BKObjektFelder, 'bk_kostenquelle' | 'bk_faelligkeit_tage' | 'bk_leerstand_personen'>>,
  ) => client.patch(`/objekte/${objektId}/`, d).then(r => r.data),
}
