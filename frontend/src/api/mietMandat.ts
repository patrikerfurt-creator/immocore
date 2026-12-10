import client from './client'
import type { SEPAMandat } from '../types'

/**
 * SEPA-Mandat je Mietvertrag (Mietbuchhaltung Stufe 4c). Nutzt den Endpunkt /sepa-mandate/ mit dem Feld
 * `mietvertrag`; je Vertrag höchstens ein aktives Mandat. Fehler: HTTP 400, lesbar über `apiFehler`.
 */

export type SepaSequenzTyp = 'RCUR' | 'FRST'

export interface MietMandatInput {
  mietvertrag: string
  /** Mandatsgeber = Mieter des Vertrags. */
  person: string
  iban: string
  bic?: string
  mandatsreferenz: string
  /** ISO-Datum YYYY-MM-DD. */
  unterzeichnet_am: string
  sequence_type: SepaSequenzTyp
  aktiv: true
}

export const mietMandatApi = {
  list: (mietvertragId: string) =>
    client.get<SEPAMandat[]>('/sepa-mandate/', { params: { mietvertrag: mietvertragId } }).then(r => r.data),

  create: (data: MietMandatInput) =>
    client.post<SEPAMandat>('/sepa-mandate/', data).then(r => r.data),

  /** Deaktivieren (der Mietvertrag eines Mandats ist nicht nachträglich änderbar). */
  deaktivieren: (id: string) =>
    client.patch<SEPAMandat>(`/sepa-mandate/${id}/`, { aktiv: false }).then(r => r.data),
}
