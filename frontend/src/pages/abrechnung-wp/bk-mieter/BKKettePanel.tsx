import { Link } from 'react-router-dom'
import type { BKAbrechnung } from '../../../api/mietBkAbrechnung'
import { bkDatum } from './bkMieter'
import { BKStatusBadge } from './BKBausteine'

/** Versionskette V1…Vn des Zeitraums (Basis: Objektliste, N67) mit Status und Links; die gerade geöffnete Version ist markiert. */
export function BKKettePanel({ kette, aktuelleId }: { kette: BKAbrechnung[]; aktuelleId: string }) {
  if (kette.length === 0) return null
  return (
    <section className="bg-white border rounded-lg p-4 space-y-2" data-testid="bk-kette">
      <h2 className="text-sm font-semibold text-gray-800">Versionen dieses Zeitraums</h2>
      <ul className="space-y-1 text-sm">
        {kette.map(v => (
          <li key={v.id} className="flex flex-wrap items-center gap-3" data-testid="bk-kette-eintrag" data-aktuell={v.id === aktuelleId ? 'ja' : 'nein'}>
            <span className="font-medium w-8">V{v.version}</span>
            <BKStatusBadge status={v.status} testid="bk-kette-status" />
            {v.abrechnungsdatum && <span className="text-xs text-gray-600">Abrechnungsdatum {bkDatum(v.abrechnungsdatum)}</span>}
            {v.id === aktuelleId
              ? <span className="text-xs text-gray-500">(geöffnet)</span>
              : <Link className="text-xs text-primary-600 hover:underline" to={`/abrechnung-wp/bk-mieter/${v.id}`}>Öffnen</Link>}
          </li>
        ))}
      </ul>
    </section>
  )
}
