import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  PostkopienFilter, postkopienCsvHerunterladen, postkopienLaden, zustellungenLaden,
  PortalZustellung, ZustellungStatus,
} from '../api/portal'
import { Button } from './ui/Button'

const STATUS_LABEL: Record<ZustellungStatus, string> = {
  bereitgestellt: 'Bereitgestellt',
  benachrichtigt: 'Benachrichtigt',
  benachrichtigung_fehlgeschlagen: 'Benachrichtigung fehlgeschlagen',
  abgerufen: 'Abgerufen',
  zurueckgezogen: 'Zurückgezogen',
  nachgetragen: 'Früheres Dokument',
}
const KOPIE_KANAL: Record<PortalZustellung['kopie_kanal'], string> = {
  keine: '–', email: 'E-Mail', post: 'Post',
}
const KOPIE_STATUS: Record<PortalZustellung['kopie_status'], string> = {
  nicht_noetig: '', offen: 'offen', erledigt: 'erledigt', fehlgeschlagen: 'fehlgeschlagen',
}

function zeit(wert: string | null): string {
  return wert ? new Date(wert).toLocaleString('de-DE') : '–'
}

export type ZustellungenQuelle =
  | { serienlauf: string } | { ev: string } | { schreiben: string }

/**
 * Abrufstatus der Portal-Zustellungen eines Serienlaufs, einer Versammlung oder eines
 * Einzelschreibens. Bei Serienlauf/Versammlung zusätzlich „CSV Postkopien“ und Summen.
 * Ohne Zustellungen wird nichts gerendert.
 */
export function ZustellungenUebersicht({ quelle }: { quelle: ZustellungenQuelle }) {
  const mitKopien = !('schreiben' in quelle)
  const zustellungen = useQuery({
    queryKey: ['portal-zustellungen', quelle],
    queryFn: () => zustellungenLaden(quelle),
  })
  const kopienFilter: PostkopienFilter | null = 'serienlauf' in quelle
    ? { serienlauf: quelle.serienlauf } : 'ev' in quelle ? { ev: quelle.ev } : null
  const kopien = useQuery({
    queryKey: ['portal-postkopien', kopienFilter],
    queryFn: () => postkopienLaden(kopienFilter!),
    enabled: mitKopien && !!zustellungen.data && zustellungen.data.length > 0,
  })
  const [fehler, setFehler] = useState<string | null>(null)

  async function csv() {
    if (!kopienFilter) return
    setFehler(null)
    try { await postkopienCsvHerunterladen(kopienFilter) }
    catch { setFehler('Die CSV konnte nicht geladen werden.') }
  }

  const daten = zustellungen.data ?? []
  if (zustellungen.isError) {
    return <p className="text-sm text-red-600">Die Portal-Zustellungen konnten nicht geladen werden.</p>
  }
  if (daten.length === 0) return null
  const summe = kopien.data?.summe

  return (
    <section className="space-y-2" aria-label="Portal-Zustellungen">
      <div className="flex flex-wrap items-center gap-3">
        <h3 className="text-sm font-medium text-gray-700">Portal-Zustellungen ({daten.length})</h3>
        {kopienFilter && (
          <Button variant="secondary" size="sm" onClick={csv}>CSV Postkopien</Button>
        )}
      </div>
      {fehler && <p role="alert" className="text-sm text-red-600">{fehler}</p>}
      {summe && summe.anzahl > 0 && (
        <p className="text-xs text-gray-600" data-testid="kopien-summe">
          Postkopien: {summe.anzahl} · {summe.seiten} Seiten · Porto {(summe.porto_cent / 100).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })}
          {' · '}Kosten {(summe.summe_cent / 100).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })}
          {summe.anzahl_porto_fehlt > 0 && (
            <span className="ml-2 px-2 py-0.5 rounded bg-orange-100 text-orange-800 font-medium">
              Porto fehlt ({summe.anzahl_porto_fehlt})
            </span>
          )}
        </p>
      )}
      <div className="overflow-x-auto rounded border border-gray-200">
        <table className="min-w-full divide-y divide-gray-200 text-sm">
          <thead className="bg-gray-50 text-left text-xs uppercase text-gray-500">
            <tr>
              <th className="px-3 py-2">Empfänger</th>
              <th className="px-3 py-2">Status</th>
              <th className="px-3 py-2">Bereitgestellt</th>
              <th className="px-3 py-2">Benachrichtigt</th>
              <th className="px-3 py-2">Erinnert</th>
              <th className="px-3 py-2">Abgerufen</th>
              <th className="px-3 py-2">Postkopie</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100">
            {daten.map(z => (
              <tr key={z.id}>
                <td className="px-3 py-2">
                  {z.person_name}
                  {z.zu_haenden && <span className="block text-xs text-gray-500">zu Händen {z.zusteller_name}</span>}
                </td>
                <td className="px-3 py-2">{STATUS_LABEL[z.status]}</td>
                <td className="px-3 py-2 text-xs text-gray-600">{zeit(z.bereitgestellt_am)}</td>
                <td className="px-3 py-2 text-xs text-gray-600">{zeit(z.benachrichtigt_am)}</td>
                <td className="px-3 py-2 text-xs text-gray-600">{zeit(z.erinnert_am)}</td>
                <td className="px-3 py-2 text-xs text-gray-600">{zeit(z.zuerst_abgerufen_am)}</td>
                <td className="px-3 py-2 text-xs text-gray-600">
                  {KOPIE_KANAL[z.kopie_kanal]}
                  {KOPIE_STATUS[z.kopie_status] && ` (${KOPIE_STATUS[z.kopie_status]})`}
                  {z.porto_fehlt && <span className="ml-1 text-orange-700">Porto fehlt</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
