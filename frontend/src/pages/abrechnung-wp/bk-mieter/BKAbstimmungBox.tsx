import type { BKAbstimmungEintrag } from '../../../api/mietBkAbrechnung'
import { bkEuro } from './bkMieter'

/** Abstimmung A-BK1/A-BK2 der aktiven Version: nur Hinweise, sie sperrt nichts. OK grün, Hinweis amber. */
export function BKAbstimmungBox({ eintraege }: { eintraege: BKAbstimmungEintrag[] }) {
  if (!eintraege || eintraege.length === 0) return null
  return (
    <section className="bg-white border rounded-lg p-4 space-y-2" data-testid="bk-abstimmung">
      <h2 className="text-sm font-semibold text-gray-800">Abstimmung (nur Hinweise)</h2>
      <ul className="space-y-2">
        {eintraege.map(e => (
          <li key={e.kennung} data-testid="bk-abstimmung-eintrag" data-kennung={e.kennung} data-status={e.status}
            className={`rounded border px-3 py-2 text-sm ${e.status === 'ok' ? 'border-green-300 bg-green-50 text-green-900' : 'border-amber-300 bg-amber-50 text-amber-900'}`}>
            <p className="font-medium">{e.kennung} {e.titel}{e.betrag !== null && e.betrag !== undefined ? `: Differenz ${bkEuro(e.betrag)}` : ''}</p>
            <p>{e.text}</p>
          </li>
        ))}
      </ul>
    </section>
  )
}
