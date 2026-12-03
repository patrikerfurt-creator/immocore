import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { useObjektStore } from '../../../stores/objekt'
import { sonderumlageApi } from '../../../api/sonderumlage'

export const SU_STATUS_COLOR: Record<string, string> = {
  entwurf: 'bg-yellow-100 text-yellow-800',
  erhoben: 'bg-green-100 text-green-800',
  storniert: 'bg-gray-100 text-gray-500',
}

export function fmtEuro(betrag: string | number) {
  return Number(betrag).toLocaleString('de-DE', { minimumFractionDigits: 2 })
}

export function SonderumlageListe() {
  const navigate = useNavigate()
  const objektId = useObjektStore(s => s.selectedId)

  const { data: liste = [], isLoading } = useQuery({
    queryKey: ['sonderumlagen', objektId],
    queryFn: () => sonderumlageApi.list(objektId as string),
    enabled: !!objektId,
  })

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold text-gray-800">Sonderumlagen</h1>
        {objektId && (
          <button
            onClick={() => navigate('/abrechnung-wp/sonderumlage/wizard')}
            className="px-3 py-1.5 bg-primary-600 text-white text-sm rounded hover:bg-primary-700"
          >
            + Neue Sonderumlage
          </button>
        )}
      </div>

      {!objektId && <p className="text-sm text-gray-500">Bitte oben ein Objekt auswählen.</p>}

      {objektId && (isLoading ? (
        <p className="text-sm text-gray-400">Lade...</p>
      ) : liste.length === 0 ? (
        <p className="text-sm text-gray-400">Noch keine Sonderumlagen vorhanden.</p>
      ) : (
        <div className="bg-white rounded-lg border border-gray-200 overflow-hidden">
          <table className="min-w-full text-sm">
            <thead className="bg-gray-50 border-b border-gray-200">
              <tr>
                <th className="px-4 py-3 text-left font-medium text-gray-600">Bezeichnung</th>
                <th className="px-4 py-3 text-left font-medium text-gray-600">Status</th>
                <th className="px-4 py-3 text-right font-medium text-gray-600">Gesamtbetrag</th>
                <th className="px-4 py-3 text-right font-medium text-gray-600">Raten</th>
                <th className="px-4 py-3 text-left font-medium text-gray-600">Erhoben am</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {liste.map(s => (
                <tr
                  key={s.id}
                  className="hover:bg-gray-50 cursor-pointer"
                  onClick={() => navigate(`/abrechnung-wp/sonderumlage/${s.id}`)}
                >
                  <td className="px-4 py-3 font-medium">{s.bezeichnung}</td>
                  <td className="px-4 py-3">
                    <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${SU_STATUS_COLOR[s.status] ?? 'bg-gray-100 text-gray-600'}`}>
                      {s.status_display}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-right font-mono">{fmtEuro(s.betrag_gesamt)} €</td>
                  <td className="px-4 py-3 text-right">{s.anzahl_raten}</td>
                  <td className="px-4 py-3 text-gray-500">{s.erhoben_am ? new Date(s.erhoben_am).toLocaleDateString('de-DE') : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  )
}
