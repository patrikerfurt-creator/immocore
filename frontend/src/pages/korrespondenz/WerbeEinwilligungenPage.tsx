import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  WerbeExport, werbeExportCsvHerunterladen, werbeExportErstellen, werbeExporteLaden,
  werbeGesamtlisteHerunterladen, WerbeFirma,
} from '../../api/portal'
import { Button } from '../../components/ui/Button'

const FIRMA_LABEL: Record<WerbeFirma, string> = { maurer: 'Maurer Immobilien Service', demme: 'Demme' }

function ExportDialog({ onAbbrechen, onBestaetigen, laeuft }: {
  onAbbrechen: () => void; onBestaetigen: () => void; laeuft: boolean
}) {
  return (
    <div role="dialog" aria-label="Neuen Werbe-Export erstellen"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div className="bg-white rounded-lg shadow-lg p-5 w-full max-w-md space-y-3">
        <h3 className="font-semibold text-gray-800">Neuer Export Maurer Immobilien Service</h3>
        <p className="text-sm text-gray-600">
          Der Export wird protokolliert (Zeitpunkt, Anzahl, erstellt von) und kann nicht rückgängig
          gemacht werden. Die Daten werden anschließend manuell an Maurer Immobilien Service
          (Patrik Maurer) übergeben.
        </p>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" size="sm" onClick={onAbbrechen}>Abbrechen</Button>
          <Button size="sm" disabled={laeuft} onClick={onBestaetigen}>Export erstellen</Button>
        </div>
      </div>
    </div>
  )
}

/** Werbe-Einwilligungen: protokollierte Exporte (append-only) und Gesamtlisten (Spec §6, E13/E15). */
export function WerbeEinwilligungenPage() {
  const qc = useQueryClient()
  const [dialog, setDialog] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)
  const exporte = useQuery({ queryKey: ['portal-werbe-exporte'], queryFn: () => werbeExporteLaden() })

  async function download(aktion: () => Promise<void>) {
    setFehler(null)
    try { await aktion() } catch { setFehler('Der Download ist fehlgeschlagen.') }
  }

  const neu = useMutation({
    mutationFn: () => werbeExportErstellen('maurer'),
    onSuccess: async (export_) => {
      setDialog(false)
      qc.invalidateQueries({ queryKey: ['portal-werbe-exporte'] })
      await download(() => werbeExportCsvHerunterladen(export_))
    },
    onError: () => { setDialog(false); setFehler('Der Export konnte nicht erstellt werden.') },
  })

  const liste = exporte.data ?? []
  return (
    <div className="p-6 space-y-4 max-w-5xl">
      <h1 className="text-xl font-semibold">Werbe-Einwilligungen</h1>
      <p className="text-sm text-gray-600">
        Exporte der Werbe-Einwilligungen (neu erteilt und widerrufen). Jeder Export wird protokolliert.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => setDialog(true)}>Neuer Export Maurer Immobilien Service</Button>
        <Button variant="secondary" onClick={() => download(() => werbeGesamtlisteHerunterladen('maurer'))}>
          Gesamtliste Maurer
        </Button>
        <Button variant="secondary" onClick={() => download(() => werbeGesamtlisteHerunterladen('demme'))}>
          Gesamtliste Demme
        </Button>
      </div>
      {fehler && <p role="alert" className="text-sm text-red-600">{fehler}</p>}
      {exporte.isLoading && <p className="text-sm text-gray-400">Wird geladen…</p>}
      {exporte.isError && <p className="text-sm text-red-600">Die Exporte konnten nicht geladen werden.</p>}
      {exporte.data && liste.length === 0 && <p className="text-sm text-gray-500">Noch keine Exporte.</p>}
      {liste.length > 0 && (
        <div className="overflow-x-auto rounded border border-gray-200">
          <table className="min-w-full divide-y divide-gray-200 text-sm">
            <thead className="bg-gray-50 text-left text-xs uppercase text-gray-500">
              <tr>
                <th className="px-3 py-2">Zeitpunkt</th>
                <th className="px-3 py-2">Firma</th>
                <th className="px-3 py-2 text-right">Neu</th>
                <th className="px-3 py-2 text-right">Widerrufen</th>
                <th className="px-3 py-2">Erstellt von</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {liste.map((x: WerbeExport) => (
                <tr key={x.id}>
                  <td className="px-3 py-2 whitespace-nowrap">{new Date(x.zeitpunkt).toLocaleString('de-DE')}</td>
                  <td className="px-3 py-2">{FIRMA_LABEL[x.firma] ?? x.firma}</td>
                  <td className="px-3 py-2 text-right">{x.anzahl_neu}</td>
                  <td className="px-3 py-2 text-right">{x.anzahl_widerrufen}</td>
                  <td className="px-3 py-2">{x.erstellt_von}</td>
                  <td className="px-3 py-2 text-right">
                    <Button variant="secondary" size="sm" onClick={() => download(() => werbeExportCsvHerunterladen(x))}>
                      Download
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {dialog && (
        <ExportDialog laeuft={neu.isPending} onAbbrechen={() => setDialog(false)}
          onBestaetigen={() => neu.mutate()} />
      )}
    </div>
  )
}
