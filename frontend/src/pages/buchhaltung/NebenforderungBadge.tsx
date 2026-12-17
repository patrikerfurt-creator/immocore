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

/** Klartext aller Sollstellungstypen eines Mieterkontos. */
export const SOLLSTELLUNG_TYP_LABEL: Record<string, string> = {
  miete: 'Miete',
  saldovortrag: SALDOVORTRAG_LABEL,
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
