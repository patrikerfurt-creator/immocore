import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { postkopienCsvHerunterladen, postkopienLaden } from '../../api/portal'
import { Button } from '../../components/ui/Button'

function aktuellerMonat(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
}

function euro(cent: number): string {
  return (cent / 100).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })
}

/** Postkopien von Einzelschreiben je Monat (Spec §6): Kosten-/Portoübersicht mit CSV. */
export function PostkopienEinzelschreibenPage() {
  const [monat, setMonat] = useState(aktuellerMonat())
  const [fehler, setFehler] = useState<string | null>(null)
  const { data, isLoading, isError } = useQuery({
    queryKey: ['portal-postkopien', { monat }],
    queryFn: () => postkopienLaden({ monat }),
    enabled: /^\d{4}-\d{2}$/.test(monat),
  })

  async function csv() {
    setFehler(null)
    try { await postkopienCsvHerunterladen({ monat }) }
    catch { setFehler('Die CSV konnte nicht geladen werden.') }
  }

  const summe = data?.summe
  return (
    <div className="p-6 space-y-4 max-w-7xl">
      <h1 className="text-xl font-semibold">Postkopien Einzelschreiben</h1>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm text-gray-700">
          Monat
          <input type="month" aria-label="Monat" value={monat} onChange={e => setMonat(e.target.value)}
            className="mt-1 block rounded border border-gray-300 px-2 py-1.5 text-sm" />
        </label>
        <Button variant="secondary" onClick={csv} disabled={!data}>CSV Postkopien</Button>
      </div>
      {fehler && <p role="alert" className="text-sm text-red-600">{fehler}</p>}
      {summe && summe.anzahl_porto_fehlt > 0 && (
        <div role="alert" className="rounded border border-orange-200 bg-orange-50 p-3 text-sm text-orange-800">
          Porto fehlt bei {summe.anzahl_porto_fehlt} Postkopie(n): Für diese Blattzahl ist keine
          Porto-Staffel hinterlegt, die Kosten sind unvollständig.
        </div>
      )}
      {isLoading && <p className="text-sm text-gray-400">Wird geladen…</p>}
      {isError && <p className="text-sm text-red-600">Die Postkopien konnten nicht geladen werden.</p>}
      {data && data.zeilen.length === 0 && (
        <p className="text-sm text-gray-500">In diesem Monat gibt es keine Postkopien.</p>
      )}
      {data && data.zeilen.length > 0 && (
        <div className="overflow-x-auto rounded border border-gray-200">
          <table className="min-w-full divide-y divide-gray-200 text-sm">
            <thead className="bg-gray-50 text-left text-xs uppercase text-gray-500">
              <tr>
                <th className="px-3 py-2">Datum</th>
                <th className="px-3 py-2">Eigentümer</th>
                <th className="px-3 py-2">Objekt / Einheit</th>
                <th className="px-3 py-2">Dokument</th>
                <th className="px-3 py-2 text-right">Seiten</th>
                <th className="px-3 py-2 text-right">Blatt</th>
                <th className="px-3 py-2">Porto-Stufe</th>
                <th className="px-3 py-2 text-right">Porto</th>
                <th className="px-3 py-2 text-right">Seitenkosten</th>
                <th className="px-3 py-2 text-right">Summe</th>
                <th className="px-3 py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {data.zeilen.map(z => (
                <tr key={z.id} className={z.porto_fehlt ? 'bg-orange-50' : undefined}>
                  <td className="px-3 py-2 whitespace-nowrap">{z.datum}</td>
                  <td className="px-3 py-2">
                    {z.eigentuemer_nr} {z.eigentuemer_name}
                    {z.zu_haenden && <span className="block text-xs text-gray-500">zu Händen {z.zu_haenden}</span>}
                  </td>
                  <td className="px-3 py-2">{z.objekt} {z.einheit}</td>
                  <td className="px-3 py-2">{z.dokument}</td>
                  <td className="px-3 py-2 text-right">{z.seiten}</td>
                  <td className="px-3 py-2 text-right">{z.blatt}</td>
                  <td className="px-3 py-2">{z.porto_stufe}</td>
                  <td className="px-3 py-2 text-right">
                    {z.porto_fehlt
                      ? <span className="px-2 py-0.5 rounded text-xs font-medium bg-orange-100 text-orange-800">Porto fehlt</span>
                      : z.kostenfrei === 'ja' ? 'kostenfrei' : z.porto_eur}
                  </td>
                  <td className="px-3 py-2 text-right">{z.seiten_eur}</td>
                  <td className="px-3 py-2 text-right">{z.summe_eur}</td>
                  <td className="px-3 py-2">{z.kopie_status}{z.hinweis && <span className="block text-xs text-gray-500">{z.hinweis}</span>}</td>
                </tr>
              ))}
            </tbody>
            {summe && (
              <tfoot className="bg-gray-50 font-medium" data-testid="summenzeile">
                <tr>
                  <td className="px-3 py-2" colSpan={4}>Summe ({summe.anzahl} Postkopien)</td>
                  <td className="px-3 py-2 text-right">{summe.seiten}</td>
                  <td className="px-3 py-2 text-right">{summe.blatt}</td>
                  <td className="px-3 py-2" />
                  <td className="px-3 py-2 text-right">{euro(summe.porto_cent)}</td>
                  <td className="px-3 py-2 text-right">{euro(summe.seiten_cent)}</td>
                  <td className="px-3 py-2 text-right">{euro(summe.summe_cent)}</td>
                  <td className="px-3 py-2" />
                </tr>
              </tfoot>
            )}
          </table>
        </div>
      )}
    </div>
  )
}
