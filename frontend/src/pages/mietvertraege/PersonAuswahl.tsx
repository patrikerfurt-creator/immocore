import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { personenApi } from '../../api/personen'
import type { PersonList } from '../../types'

interface Props {
  personId: string
  personName: string
  onSelect: (person: PersonList | null) => void
  /** Gesperrt: nur Anzeige, kein Entfernen (z. B. Mieter eines Vertrags mit Personenkonto). */
  gesperrt?: boolean
  ariaLabel?: string
}

/**
 * Auswahl einer bestehenden Person per Server-Suche (ab 2 Zeichen) — gleiches Muster wie
 * die Eigentümer-Auswahl in Step08_Vertraege, aber ohne Portal: die Trefferliste steht
 * inline und passt damit in scrollende Dialoge.
 */
export function PersonAuswahl({ personId, personName, onSelect, gesperrt = false, ariaLabel = 'Person suchen' }: Props) {
  const [query, setQuery] = useState('')

  const { data: treffer, isFetching } = useQuery({
    queryKey: ['personen-search', query],
    queryFn: () => personenApi.list({ search: query }),
    enabled: !gesperrt && !personId && query.length >= 2,
    staleTime: 10_000,
  })

  if (personId) {
    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-primary-50 text-primary-700 text-sm font-medium max-w-full">
        <span className="truncate">{personName || 'Person gewählt'}</span>
        {!gesperrt && (
          <button type="button" onClick={() => onSelect(null)}
            className="text-primary-400 hover:text-primary-700 leading-none" aria-label="Person entfernen">
            ×
          </button>
        )}
      </span>
    )
  }

  return (
    <div>
      <input type="text" value={query} onChange={e => setQuery(e.target.value)}
        aria-label={ariaLabel} placeholder="Name oder E-Mail suchen…"
        className="w-full rounded border border-gray-300 px-3 py-2 text-sm outline-none focus:border-primary-500 focus:ring-1 focus:ring-primary-500" />
      {query.length >= 2 && (
        <div className="mt-1 border border-gray-200 rounded-lg max-h-48 overflow-y-auto bg-white">
          {isFetching ? (
            <div className="px-3 py-3 text-sm text-gray-400 text-center">Suche…</div>
          ) : treffer && treffer.length > 0 ? (
            treffer.map(p => (
              <button key={p.id} type="button"
                onClick={() => { onSelect(p); setQuery('') }}
                className="w-full text-left px-3 py-2 hover:bg-gray-50 border-b border-gray-100 last:border-0">
                <div className="text-sm font-medium text-gray-800">{p.name}</div>
                <div className="text-xs text-gray-400">{p.email || '–'}</div>
              </button>
            ))
          ) : (
            <div className="px-3 py-3 text-sm text-gray-400 text-center">Keine Person gefunden.</div>
          )}
        </div>
      )}
    </div>
  )
}
