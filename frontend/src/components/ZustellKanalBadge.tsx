import type { ZustellKanal } from '../types'

const STIL: Record<ZustellKanal, string> = {
  portal: 'bg-indigo-100 text-indigo-800',
  email: 'bg-blue-100 text-blue-700',
  epost: 'bg-amber-100 text-amber-800',
}
const LABEL: Record<ZustellKanal, string> = { portal: 'Portal', email: 'E-Mail', epost: 'E-Post' }

/** Badge für den tatsächlichen Zustellweg; unbekannte Kanäle (brief, beides) als Text. */
export function ZustellKanalBadge({ kanal }: { kanal: string }) {
  if (!(kanal in STIL)) return <span>{kanal}</span>
  const k = kanal as ZustellKanal
  return (
    <span data-testid={`kanal-badge-${k}`} className={`px-2 py-0.5 rounded text-xs font-medium ${STIL[k]}`}>
      {LABEL[k]}
    </span>
  )
}
