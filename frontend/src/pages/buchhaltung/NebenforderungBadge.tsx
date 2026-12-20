import { zahlungQuelleLabel } from './mieterkonto'
import { saldovortragLabel } from './saldovortragMieter'

/**
 * Kennzeichnung von Nebenforderungen (Stufe 4d) und Saldovorträgen (Stufe 4f-4) im Mieter-Kontoauszug und in der
 * Mieter-OP-Liste. Normale Mieten ('miete') und unbekannte/fehlende Typen werden nicht gekennzeichnet.
 */
export const NEBENFORDERUNG_LABEL: Record<string, string> = {
  mahngebuehr: 'Mahngebühr',
  verzugszinsen: 'Verzugszinsen',
  ruecklastschriftgebuehr: 'Rücklastschriftgebühr',
}

/** Der Saldovortrag (Altbestand) ist keine Nebenforderung; er hat einen eigenen Typ und ein eigenes Label. */
export const SALDOVORTRAG_LABEL = 'Saldovortrag'

/** Nachzahlung aus der Betriebskostenabrechnung (Stufe 6c): keine Nebenforderung, nur über das Storno der Abrechnung stornierbar. */
export const BK_NACHZAHLUNG_LABEL = 'BK-Nachzahlung'

/** Klartext aller Sollstellungstypen eines Mieterkontos. */
export const SOLLSTELLUNG_TYP_LABEL: Record<string, string> = {
  miete: 'Miete',
  saldovortrag: SALDOVORTRAG_LABEL,
  bk_abrechnung: BK_NACHZAHLUNG_LABEL,
  ...NEBENFORDERUNG_LABEL,
}

export function istNebenforderungstyp(typ: string | null | undefined): boolean {
  return !!typ && typ in NEBENFORDERUNG_LABEL
}

/** USt-Angaben eines Saldovortrags (Stufe 4f-5); fehlen sie, bleibt das Label „Saldovortrag“. */
export interface SaldovortragUstAngabe {
  ust_satz?: string | null
  vortrag_ust_behandlung?: string | null
}

export function NebenforderungBadge({ typ, saldovortrag }: { typ: string | null | undefined; saldovortrag?: SaldovortragUstAngabe | null }) {
  if (typ === 'saldovortrag') {
    return (
      <span
        data-testid="saldovortrag-badge"
        className="ml-2 inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-slate-200 text-slate-700 no-underline"
        title="Saldovortrag (Altbestand aus dem Altsystem): nicht mahnbar, nicht verzinst, kein Lastschrifteinzug"
      >
        {saldovortragLabel(saldovortrag, SALDOVORTRAG_LABEL)}
      </span>
    )
  }
  if (typ === 'bk_abrechnung') {
    return (
      <span
        data-testid="bk-badge"
        className="ml-2 inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-teal-100 text-teal-800 no-underline"
        title="Nachzahlung aus der Betriebskostenabrechnung: nicht im Mahnlauf, nicht verzinst, kein Lastschrifteinzug; Storno nur über die BK-Abrechnung"
      >
        {BK_NACHZAHLUNG_LABEL}
      </span>
    )
  }
  if (!typ || !(typ in NEBENFORDERUNG_LABEL)) return null
  return (
    <span
      data-testid="nebenforderung-badge"
      className="ml-2 inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-rose-100 text-rose-700 no-underline"
      title="Nebenforderung (Mahnwesen)"
    >
      {NEBENFORDERUNG_LABEL[typ]}
    </span>
  )
}

/** Gutschrift aus der BK-Abrechnung (Zahlungszeile mit `quelle === 'bk_erstattung'`); andere Quellen bekommen kein Badge. */
export function BKErstattungBadge({ quelle }: { quelle: string | null | undefined }) {
  if (quelle !== 'bk_erstattung') return null
  return (
    <span
      data-testid="bk-erstattung-badge"
      className="ml-2 inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-teal-100 text-teal-800 no-underline"
      title="Gutschrift aus der Betriebskostenabrechnung: verrechnen oder auszahlen ist möglich; Storno nur über die BK-Abrechnung"
    >
      {zahlungQuelleLabel(quelle)}
    </span>
  )
}
