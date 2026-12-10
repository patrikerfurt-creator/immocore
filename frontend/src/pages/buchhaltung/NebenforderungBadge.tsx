/**
 * Kennzeichnung von Nebenforderungen (Stufe 4d) im Mieter-Kontoauszug und in der Mieter-OP-Liste.
 * Normale Mieten ('miete') und unbekannte/fehlende Typen werden nicht gekennzeichnet.
 */
export const NEBENFORDERUNG_LABEL: Record<string, string> = {
  mahngebuehr: 'Mahngebühr',
  verzugszinsen: 'Verzugszinsen',
  ruecklastschriftgebuehr: 'Rücklastschriftgebühr',
}

export function istNebenforderungstyp(typ: string | null | undefined): boolean {
  return !!typ && typ in NEBENFORDERUNG_LABEL
}

export function NebenforderungBadge({ typ }: { typ: string | null | undefined }) {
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
