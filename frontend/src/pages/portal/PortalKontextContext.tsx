import { createContext, useContext } from 'react'
import type { PortalKontext, PortalVertretener } from '../../api/portal'

/**
 * Kontext der Portal-Sitzung (Rolle, Vertretene) und die Eigentümer-Auswahl
 * des Bevollmächtigten. `eigentuemerId` ist der Filter, der an Einheiten,
 * Konto und Vorgänge weitergegeben wird (`null` = alle).
 *
 * Außerhalb des Layouts (z. B. in Einzeltests) gilt der Standardwert:
 * Eigentümer-Rolle, kein Filter — das Verhalten bleibt unverändert.
 */
export interface PortalKontextWert {
  kontext: PortalKontext | undefined
  istBevollmaechtigter: boolean
  vertretene: PortalVertretener[]
  /** Gewählter Eigentümer (`null` = „Alle"). */
  auswahl: string | null
  setAuswahl: (id: string | null) => void
  /** Filter für die API: gewählter Eigentümer, sonst `null`. */
  eigentuemerId: string | null
  /** Eigentümer, für den Bank/SEPA gelten, wenn eindeutig (Auswahl oder genau ein Vertretener). */
  wirksamerEigentuemerId: string | null
}

export const STANDARD_KONTEXT: PortalKontextWert = {
  kontext: undefined,
  istBevollmaechtigter: false,
  vertretene: [],
  auswahl: null,
  setAuswahl: () => {},
  eigentuemerId: null,
  wirksamerEigentuemerId: null,
}

export const PortalKontextContext = createContext<PortalKontextWert>(STANDARD_KONTEXT)

export function usePortalKontext(): PortalKontextWert {
  return useContext(PortalKontextContext)
}

export function baueKontextWert(
  kontext: PortalKontext | undefined,
  auswahl: string | null,
  setAuswahl: (id: string | null) => void,
): PortalKontextWert {
  const istBevollmaechtigter = kontext?.rolle === 'bevollmaechtigter'
  const vertretene = istBevollmaechtigter ? kontext?.vertretene ?? [] : []
  // Eine veraltete Auswahl (nicht mehr vertreten) wird ignoriert.
  const gueltig = auswahl && vertretene.some(v => v.id === auswahl) ? auswahl : null
  const einziger = vertretene.length === 1 ? vertretene[0].id : null
  return {
    kontext,
    istBevollmaechtigter,
    vertretene,
    auswahl: gueltig,
    setAuswahl,
    eigentuemerId: gueltig,
    wirksamerEigentuemerId: gueltig ?? einziger,
  }
}
