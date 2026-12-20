import { useQuery } from '@tanstack/react-query'
import { mietGuthabenAuszahlungApi } from '../../../api/mietGuthabenAuszahlung'
import { GA_QUERY } from './GuthabenAuszahlungBausteine'
import { abstimmungTitel } from './guthabenAuszahlung'

/** Auszahlungen eines Mieterkontos samt Schalterstand (für Storno-Aktion und Sperrbanner am Mieterkonto). */
export function useGuthabenAuszahlungen(personenkontoId: string, enabled = true) {
  return useQuery({
    queryKey: [GA_QUERY, 'liste', personenkontoId],
    queryFn: () => mietGuthabenAuszahlungApi.liste({ personenkonto: personenkontoId }),
    enabled: enabled && !!personenkontoId,
  })
}

/**
 * Abstimmung A-GA1 (nur Hinweise, sie sperrt nichts): ausgezahlt je Zahlung gegen Auszahlungsteile; Hauptbuch BA 019 gegen aktive Auszahlungen.
 * OK grün, Hinweis amber. Ohne Daten oder bei Fehler bleibt die Box unsichtbar.
 */
export function GuthabenAuszahlungAbstimmung({ objektId }: { objektId: string }) {
  const q = useQuery({
    queryKey: [GA_QUERY, 'abstimmung', objektId],
    queryFn: () => mietGuthabenAuszahlungApi.abstimmung(objektId),
    enabled: !!objektId,
  })
  const eintraege = q.data?.abstimmung ?? []
  if (eintraege.length === 0) return null
  return (
    <section className="bg-white border rounded-lg px-4 py-3 mb-4 space-y-2" data-testid="ga-abstimmung">
      <h3 className="text-xs font-semibold text-gray-600 uppercase tracking-wide">Abstimmung Guthaben-Auszahlungen (nur Hinweise)</h3>
      <ul className="space-y-1.5">
        {eintraege.map(e => (
          <li
            key={e.kennung} data-testid="ga-abstimmung-eintrag" data-kennung={e.kennung} data-status={e.status}
            className={`rounded border px-3 py-1.5 text-xs ${e.status === 'ok' ? 'border-green-300 bg-green-50 text-green-900' : 'border-amber-300 bg-amber-50 text-amber-900'}`}
          >
            <p className="font-medium">{abstimmungTitel(e)}</p>
            <p>{e.text}</p>
          </li>
        ))}
      </ul>
    </section>
  )
}
