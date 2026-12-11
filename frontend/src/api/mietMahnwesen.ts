import client from './client'
import type { Basiszinssatz, Mahnlauf, Mahnsperre, Mahnung } from '../types'
import type { MietSollstellung } from './mietSollstellung'

/**
 * Mahnwesen Mieter (Mietbuchhaltung Stufe 4d, nur ZH/SEV-Objekte).
 *
 * Beträge liefert das Backend als String ("1428.00"), Daten als ISO. Fehler: HTTP 400 mit Body
 * {"error": "<Text>"} (Text kann mehrzeilig sein) — lesbar machen über `apiFehler` aus ./fehler.
 * Solange das Gate MIET_MAHNWESEN_AKTIV aus ist, antworten simulieren/freigeben/ausfuehren mit 400
 * und einem Text, der „MIET_MAHNWESEN_AKTIV“ nennt (siehe `istGateFehler`).
 */

export type MietMahnPostenArt = 'hauptforderung' | 'kosten' | 'zinsen'

export interface MietMahnPosten {
  /** MietSollstellung-ID. */
  ref_id: string
  opos_nr: string
  art: MietMahnPostenArt
  bezeichnung: string
  faellig_am: string
  verzug_ab: string | null
  betrag_ursprung: string
  betrag_offen: string
  /** Bisher erreichte Stufe dieses Postens (0 = nie gemahnt). */
  mahnstufe: number
}

export interface MietMahnZinsSegment {
  von: string
  /** Exklusiv. */
  bis: string
  rest: string
  basiszins: string
  /** Basiszins + Aufschlag in Prozent. */
  satz: string
  tage: number
  zins_exakt: string
}

export interface MietMahnZinsZeile {
  haupt_sollstellung_id: string
  opos_nr: string
  periode: string | null
  verzug_ab: string | null
  zins_kumuliert: string
  bereits_erhoben: string
  betrag: string
  segmente: MietMahnZinsSegment[]
}

export type MietMahnHinweisCode =
  'KUENDIGUNGSSCHWELLE' | 'MAX_STUFE' | 'ZINS_NEGATIV' | 'BAGATELLE' | 'MAHNGEBUEHR_HOCH' | string

export interface MietMahnVertrag {
  personenkonto_id: string
  mietvertrag_id: string
  empfaenger: string
  mahnstufe: number
  zahlungsfrist_tage: number
  hauptforderung_offen: string
  nebenforderung_offen: string
  op_summe: string
  gebuehr: string
  zinsen: string
  gesamtforderung: string
  /** Zinsaufschlag in Prozentpunkten (5 oder 9). */
  aufschlag: string
  hinweise: MietMahnHinweisCode[]
  /** Klartext je Hinweis, gleiche Reihenfolge wie `hinweise`. */
  hinweis_texte: string[]
  pruefsumme: string
  posten: MietMahnPosten[]
  zins_detail: MietMahnZinsZeile[]
  /** IDs abgewählter Hauptforderungen (nach der Freigabe). */
  ausgeschlossene_posten: string[]
  abgewaehlt: boolean
  abwahl_grund?: string
}

/** Vertrag ohne Mahnlauf (z. B. höchste Mahnstufe erreicht). */
export interface MietMahnOhneLauf {
  personenkonto_id: string
  mietvertrag_id: string
  empfaenger: string
  grund: string
  hinweise: MietMahnHinweisCode[]
  hinweis_texte: string[]
  hauptforderung_offen: string
}

/** Vertrag, der nicht bewertet werden konnte (fehlendes Bundesland, Schuldnertyp, Basiszins ...). */
export interface MietMahnFehler {
  personenkonto_id: string
  mietvertrag_id: string
  empfaenger: string
  fehler: string
}

export type MietMahnlaufStatus =
  'simulation' | 'ausstehend' | 'freigegeben' | 'ausgefuehrt' | 'fehler' | 'verworfen'

/** Antwort von simulieren (und, zusammen mit den Lauf-Feldern, von freigeben). */
export interface MietMahnSimulation {
  lauf_id: string
  quelle: string
  status: MietMahnlaufStatus
  stichtag: string
  /** Anzahl nicht abgewählter Verträge. */
  anzahl: number
  gesamt_gebuehren: number
  gesamt_zinsen: number
  vertraege: MietMahnVertrag[]
  ohne_lauf: MietMahnOhneLauf[]
  fehler: MietMahnFehler[]
  abwahl?: {
    personenkonten: string[]
    posten: string[]
    durch: string
    am: string
  } | null
}

export interface MietMahnFreigabeInput {
  abgewaehlte_personenkonto_ids?: string[]
  abgewaehlte_posten_ids?: string[]
}

export type MietMahnProtokollStatus = 'gemahnt' | 'uebersprungen' | 'fehler' | 'abgewaehlt'

export interface MietMahnProtokollZeile {
  status: MietMahnProtokollStatus
  personenkonto_id: string
  empfaenger: string
  text: string
  mahnung_id?: string
  mahnstufe?: number
  gebuehr?: string
  zinsen?: string
  op_summe?: string
}

/** Antwort von ausfuehren. */
export interface MietMahnAusfuehrung {
  ok: number
  uebersprungen: number
  fehler: number
  abgewaehlt: number
  protokoll: MietMahnProtokollZeile[]
}

/** Mahnlauf aus der Liste (zusätzlich zum WEG-Format: quelle, stichtag, vorschlag, protokoll). */
export type MietMahnlauf = Mahnlauf & {
  quelle?: string
  stichtag?: string | null
  freigabe_am?: string | null
  vorschlag?: {
    stichtag?: string
    vertraege?: MietMahnVertrag[]
    ohne_lauf?: MietMahnOhneLauf[]
    fehler?: MietMahnFehler[]
    abwahl?: MietMahnSimulation['abwahl']
  }
  protokoll?: unknown[]
}

export type MietMahnung = Mahnung & {
  /** Nur Miete: Mahndatum (= Stichtag des Laufs). */
  mahndatum?: string | null
  zins_aufschlag?: string | null
  storniert_am?: string | null
  storniert_grund?: string
}

export type RuecklastschriftGrundCode =
  'keine_deckung' | 'widerspruch_unberechtigt' | 'konto_erloschen' | 'sonstiges_vom_mieter_zu_vertreten'

export interface RuecklastschriftGebuehrInput {
  /** Betrag als String ("6.50"). */
  betrag: string
  grund_code: RuecklastschriftGrundCode
  /** ISO-Datum; leer = heute (Backend-Default). */
  datum?: string
  kontoumsatz_id?: string
  /** Pflicht, wenn kein Kontoumsatz angegeben ist. */
  beleg_hinweis?: string
}

export interface MahnsperreInput {
  personenkonto: string
  /** ISO-Datum, letzter Tag der Sperre. */
  gesperrt_bis: string
  grund: string
}

export interface BasiszinssatzInput {
  /** ISO-Datum (01.01. oder 01.07.). */
  gueltig_ab: string
  /** Prozent als String ("-0.88", Punkt als Dezimaltrenner). */
  satz: string
  quelle: string
}

/** Objekt-Verweis im Bereitschaftsstatus. */
export interface MietMahnStatusObjekt {
  id: string
  bezeichnung: string
}

/**
 * Bereitschaftsstatus des Miet-Mahnwesens (GET /miet-mahnlaeufe/status/, rein lesend).
 * `null` = der jeweilige Teilcheck konnte serverseitig nicht ermittelt werden (kein Hinweis anzeigen).
 */
export interface MietMahnStatus {
  gate_aktiv: boolean | null
  basiszins: {
    /** Halbjahre als 'JJJJ-MM' (Halbjahresbeginn, z. B. '2026-07'). */
    halbjahre_fehlend: string[] | null
    letzte_quelle: string | null
  } | null
  objekte_ohne_bundesland: MietMahnStatusObjekt[] | null
  mahn_einstellung_vorhanden: boolean | null
  objekte_ohne_mahn_einstellung?: MietMahnStatusObjekt[] | null
  vorlagen: { mahnung_1_freigegeben: boolean; mahnung_2_freigegeben: boolean } | null
}

/** Antwort des Backends zum Gate MIET_MAHNWESEN_AKTIV (Text nennt die Einstellung). */
export function istGateFehler(text: string | null | undefined): boolean {
  return !!text && text.includes('MIET_MAHNWESEN')
}

export const mietMahnwesenApi = {
  /** Proaktiver Bereitschaftsstatus (Gate, Basiszins, Bundesland, Einstellungen, Vorlagen); keine Schreibzugriffe. */
  status: () =>
    client.get<MietMahnStatus>('/miet-mahnlaeufe/status/').then(r => r.data),

  /** Legt einen Miet-Mahnlauf im Status „simulation“ an (schreibt keine Buchungen). Stichtag leer = heute. */
  simuliere: (objektId: string, stichtag?: string) =>
    client.post<MietMahnSimulation>('/mahnlaeufe/simulieren/', {
      objekt: objektId, ...(stichtag ? { stichtag } : {}),
    }).then(r => r.data),

  /** Gibt die Simulation frei (mit Abwahl einzelner Mieterkonten/Hauptforderungen). */
  freigeben: (laufId: string, data: MietMahnFreigabeInput = {}) =>
    client.post<MietMahnSimulation>(`/mahnlaeufe/${laufId}/freigeben/`, {
      abgewaehlte_personenkonto_ids: data.abgewaehlte_personenkonto_ids ?? [],
      abgewaehlte_posten_ids: data.abgewaehlte_posten_ids ?? [],
    }).then(r => r.data),

  /** BUCHT Mahngebühr und Verzugszinsen und legt Mahnschreiben als Entwurf an (nur freigegebene Läufe). */
  ausfuehren: (laufId: string) =>
    client.post<MietMahnAusfuehrung>(`/mahnlaeufe/${laufId}/ausfuehren/`).then(r => r.data),

  verwerfen: (laufId: string, grund?: string) =>
    client.post<Mahnlauf>(`/mahnlaeufe/${laufId}/verwerfen/`, grund ? { grund } : {}).then(r => r.data),

  /** Bisherige Miet-Mahnläufe eines Objekts. */
  laeufe: (objektId: string) =>
    client.get<MietMahnlauf[]>('/mahnlaeufe/', { params: { quelle: 'miete', objekt: objektId } }).then(r => r.data),

  /** Mahnhistorie eines Mieterkontos. */
  mahnungen: (personenkontoId: string) =>
    client.get<MietMahnung[]>('/mahnungen/', { params: { personenkonto: personenkontoId } }).then(r => r.data),

  /** Storniert die Mahnung samt Gebühr und Zinsen (Grund Pflicht; Backend-Fehler z. B. „Zuordnung aufheben“). */
  mahnungStornieren: (id: string, grund: string) =>
    client.post<MietMahnung>(`/mahnungen/${id}/stornieren/`, { grund }).then(r => r.data),

  /** Bankgebühr einer Rücklastschrift weiterbelasten; Antwort 201: neue Sollstellung (typ 'ruecklastschriftgebuehr'). */
  ruecklastschriftGebuehr: (zahlungId: string, data: RuecklastschriftGebuehrInput) =>
    client.post<MietSollstellung>(`/miet-zahlungen/${zahlungId}/ruecklastschrift-gebuehr/`, data).then(r => r.data),

  // Mahnsperre am Mieterkonto
  mahnsperren: (personenkontoId: string) =>
    client.get<Mahnsperre[]>('/mahnsperren/', { params: { personenkonto: personenkontoId } }).then(r => r.data),
  mahnsperreSetzen: (data: MahnsperreInput) =>
    client.post<Mahnsperre>('/mahnsperren/', data).then(r => r.data),
  mahnsperreAufheben: (id: string) =>
    client.post<Mahnsperre>(`/mahnsperren/${id}/aufheben/`).then(r => r.data),

  // Basiszinssätze (Pflege; keine Werte im Code vorbelegt)
  basiszinssaetze: () =>
    client.get<Basiszinssatz[]>('/basiszinssaetze/').then(r => r.data),
  basiszinssatzAnlegen: (data: BasiszinssatzInput) =>
    client.post<Basiszinssatz>('/basiszinssaetze/', data).then(r => r.data),
  basiszinssatzAendern: (id: string, data: Partial<BasiszinssatzInput>) =>
    client.patch<Basiszinssatz>(`/basiszinssaetze/${id}/`, data).then(r => r.data),
}
