import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mietvertragPersonenApi } from '../../api/mietvertraege'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { FehlerText } from '../../components/DialogRahmen'
import { bkDatum } from '../abrechnung-wp/bk-mieter/bkMieter'

export const PERSONENZAHL_HINWEIS = 'Vor dem ersten Eintrag ist die Personenzahl unbekannt (Hindernis bei Personenschlüssel).'

const inputCls = 'border border-gray-300 rounded px-3 py-1.5 text-sm'

/**
 * Personenzahl-Historie eines Mietvertrags (Personenschlüssel der BK-Abrechnung). Speichert sofort, unabhängig vom Speichern des
 * Dialogs. Anlegen und Löschen sind gesperrt, sobald der Vertrag in einer Betriebskostenabrechnung steht (Backend-400, wird angezeigt).
 */
export function MietvertragPersonenzahl({ vertragId }: { vertragId: string }) {
  const qc = useQueryClient()
  const [datum, setDatum] = useState('')
  const [anzahl, setAnzahl] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)

  const liste = useQuery({
    queryKey: ['mietvertrag-personen', vertragId],
    queryFn: () => mietvertragPersonenApi.liste(vertragId),
  })
  const neu = () => {
    qc.invalidateQueries({ queryKey: ['mietvertrag-personen', vertragId] })
    qc.invalidateQueries({ queryKey: ['miet-bk'] })
  }
  const anlegen = useMutation({
    mutationFn: () => mietvertragPersonenApi.anlegen({ vertrag: vertragId, gueltig_ab: datum, anzahl: Number(anzahl) }),
    onSuccess: () => { setFehler(null); setDatum(''); setAnzahl(''); neu() },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Der Eintrag konnte nicht gespeichert werden.')),
  })
  const loeschen = useMutation({
    mutationFn: (id: string) => mietvertragPersonenApi.loeschen(id),
    onSuccess: () => { setFehler(null); neu() },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Der Eintrag konnte nicht gelöscht werden.')),
  })

  const anzahlZahl = Number(anzahl)
  const eingabeOk = !!datum && anzahl.trim() !== '' && Number.isInteger(anzahlZahl) && anzahlZahl >= 0
  const eintraege = liste.data ?? []

  return (
    <div className="space-y-2" data-testid="personenzahl">
      <span className="block text-xs font-medium text-gray-600">Personenzahl (für den Personenschlüssel der Betriebskosten)</span>
      {liste.isLoading && <p className="text-sm text-gray-500">Lade…</p>}
      {liste.isError && <FehlerText text={apiFehler(liste.error, 'Die Personenzahl konnte nicht geladen werden.')} />}
      {liste.data && eintraege.length === 0 && <p className="text-sm text-gray-500" data-testid="personenzahl-leer">Noch kein Eintrag.</p>}
      {eintraege.length > 0 && (
        <ul className="text-sm text-gray-800 space-y-1">
          {eintraege.map(e => (
            <li key={e.id} className="flex items-center gap-3" data-testid="personenzahl-eintrag">
              <span>ab {bkDatum(e.gueltig_ab)}: {e.anzahl} {e.anzahl === 1 ? 'Person' : 'Personen'}</span>
              <button type="button" className="text-xs text-red-600 hover:underline disabled:opacity-50" disabled={loeschen.isPending}
                aria-label={`Eintrag ab ${bkDatum(e.gueltig_ab)} löschen`} onClick={() => loeschen.mutate(e.id)}>
                Löschen
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-end gap-2">
        <div>
          <label htmlFor="pz-datum" className="block text-xs text-gray-600 mb-0.5">Neu: ab</label>
          <input id="pz-datum" type="date" className={inputCls} value={datum} onChange={e => setDatum(e.target.value)} />
        </div>
        <div>
          <label htmlFor="pz-anzahl" className="block text-xs text-gray-600 mb-0.5">Anzahl</label>
          <input id="pz-anzahl" type="number" min={0} step={1} className={`${inputCls} w-24`} value={anzahl}
            onChange={e => setAnzahl(e.target.value)} />
        </div>
        <Button type="button" size="sm" variant="secondary" disabled={!eingabeOk || anlegen.isPending} onClick={() => anlegen.mutate()}>
          Hinzufügen
        </Button>
      </div>
      {fehler && <FehlerText text={fehler} />}
      <p className="text-xs text-gray-500">{PERSONENZAHL_HINWEIS}</p>
    </div>
  )
}
