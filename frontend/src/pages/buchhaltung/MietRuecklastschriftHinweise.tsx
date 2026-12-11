import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mietRuecklastschriftHinweiseApi } from '../../api/mietRuecklastschriftHinweise'
import type { MietRlHinweis, MietRlHinweisErgebnis, MietRlHinweisStatus } from '../../api/mietRuecklastschriftHinweise'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { MietRuecklastschriftBestaetigenDialog } from './MietRuecklastschriftBestaetigenDialog'

/** Fester Hinweistext: dieser Bereich bucht nichts. */
export const MIET_RL_HINWEIS_TEXT =
  'Hinweis – es wurde nichts gebucht. Eine Rücklastschrift wird erst gebucht, wenn Sie sie über „Bestätigen“ ausdrücklich bestätigen.'

export type Ampel = 'gruen' | 'gelb' | 'grau' | 'rot'

/** Ampel je Zuordnungsergebnis: eindeutig grün; Betrag/Mehrdeutigkeit gelb; keine Lastschrift rot; sonst grau. */
export function ampelFuer(ergebnis: MietRlHinweisErgebnis): Ampel {
  switch (ergebnis) {
    case 'eindeutig': return 'gruen'
    case 'betrag_abweichend':
    case 'mehrdeutig': return 'gelb'
    case 'keine_lastschrift': return 'rot'
    default: return 'grau'   // bereits_zurueckgegeben, storniert, doppelt
  }
}

const AMPEL_KLASSE: Record<Ampel, string> = {
  gruen: 'bg-green-500', gelb: 'bg-yellow-400', grau: 'bg-gray-400', rot: 'bg-red-500',
}
const AMPEL_TEXT: Record<Ampel, string> = {
  gruen: 'Eindeutig', gelb: 'Prüfen', grau: 'Nicht zuordenbar', rot: 'Keine Lastschrift',
}

const EUR = (v: string | number) => Number(v).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })
const DATUM = (s: string | null) => (s ? new Date(`${s}T00:00:00`).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric' }) : '—')

/** Beschriftung des Bestätigen-Buttons je Zuordnungsergebnis; null = nur Verwerfen möglich. */
export function bestaetigenText(h: MietRlHinweis): 'Bestätigen' | 'Verknüpfen' | null {
  if (h.status !== 'offen') return null
  if (h.ergebnis === 'eindeutig' || h.ergebnis === 'mehrdeutig') return 'Bestätigen'
  if (h.ergebnis === 'bereits_zurueckgegeben') return 'Verknüpfen'
  return null
}

function Zuordnung({ h }: { h: MietRlHinweis }) {
  const z = h.miet_zahlung
  if (z) {
    return (
      <span>
        {z.mieter_name} · Vertrag {z.vertragsnummer} · {z.belegnr}
      </span>
    )
  }
  const kand = h.kandidaten.filter(k => k.in_frage)
  if (kand.length > 0) {
    return (
      <span>
        {kand.length} Kandidaten: {kand.map(k => `${k.belegnr ?? '—'} (Vertrag ${k.vertragsnummer ?? '—'}, ${EUR(k.betrag)})`).join('; ')}
      </span>
    )
  }
  return <span className="text-gray-400">—</span>
}

function VerwerfenDialog({ hinweis, onClose }: { hinweis: MietRlHinweis; onClose: () => void }) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const verwerfen = useMutation({
    mutationFn: () => mietRuecklastschriftHinweiseApi.verwerfen(hinweis.id, grund.trim()),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['miet-ruecklastschrift-hinweise'] })
      onClose()
    },
  })
  const leer = grund.trim() === ''
  return (
    <DialogRahmen
      titel="Hinweis verwerfen"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button disabled={leer || verwerfen.isPending} onClick={() => verwerfen.mutate()}>
            {verwerfen.isPending ? 'Verwerfe…' : 'Verwerfen'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700">
        Der Hinweis zu E2E {hinweis.e2e} ({EUR(hinweis.betrag_original)}) wird verworfen. Dabei wird nichts gebucht.
      </p>
      <label className="block text-sm text-gray-700">
        Grund (Pflicht)
        <textarea
          className="mt-1 w-full rounded border border-gray-300 px-2 py-1 text-sm"
          rows={3}
          value={grund}
          onChange={e => setGrund(e.target.value)}
        />
      </label>
      {leer && <p className="text-xs text-gray-500">Bitte einen Grund angeben.</p>}
      {verwerfen.isError && <FehlerText text={apiFehler(verwerfen.error, 'Verwerfen fehlgeschlagen.')} />}
    </DialogRahmen>
  )
}

/** Tabelle der Mieter-Rücklastschrift-Hinweise (camt.054). Gebucht wird nur auf Klick im Bestätigen-Dialog; Verwerfen setzt nur den Hinweis-Status. */
export function MietRuecklastschriftHinweise({ objektId }: { objektId?: string | null }) {
  const [status, setStatus] = useState<Extract<MietRlHinweisStatus, 'offen' | 'verworfen'>>('offen')
  const [verwerfenFuer, setVerwerfenFuer] = useState<MietRlHinweis | null>(null)
  const [bestaetigenFuer, setBestaetigenFuer] = useState<MietRlHinweis | null>(null)

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['miet-ruecklastschrift-hinweise', objektId ?? null, status],
    queryFn: () => mietRuecklastschriftHinweiseApi.liste({ status, ...(objektId ? { objekt: objektId } : {}) }),
  })
  const zeilen = data ?? []

  return (
    <section className="mb-6 space-y-3" data-testid="miet-rl-hinweise">
      <div className="flex items-center justify-between">
        <h2 className="text-base font-semibold text-gray-800">Mieter-Rücklastschrift-Hinweise</h2>
        <label className="text-sm text-gray-600">
          Status{' '}
          <select
            aria-label="Status"
            className="rounded border border-gray-300 px-2 py-1 text-sm"
            value={status}
            onChange={e => setStatus(e.target.value as 'offen' | 'verworfen')}
          >
            <option value="offen">Offen</option>
            <option value="verworfen">Verworfen</option>
          </select>
        </label>
      </div>
      <p className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded px-3 py-2" data-testid="miet-rl-festtext">
        {MIET_RL_HINWEIS_TEXT}
      </p>
      {isError && <FehlerText text={apiFehler(error, 'Hinweise konnten nicht geladen werden.')} />}
      <div className="bg-white rounded-lg border overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-gray-50 border-b">
            <tr>
              <th className="text-left px-3 py-2 text-gray-600">Ampel</th>
              <th className="text-left px-3 py-2 text-gray-600">Datum</th>
              <th className="text-left px-3 py-2 text-gray-600">E2E</th>
              <th className="text-left px-3 py-2 text-gray-600">Rückgabegrund</th>
              <th className="text-right px-3 py-2 text-gray-600">Betrag</th>
              <th className="text-right px-3 py-2 text-gray-600">Gebühr</th>
              <th className="text-left px-3 py-2 text-gray-600">Zuordnung</th>
              <th className="text-left px-3 py-2 text-gray-600">Begründung</th>
              <th className="px-3 py-2" />
            </tr>
          </thead>
          <tbody>
            {isLoading ? (
              <tr><td colSpan={9} className="text-center py-6 text-gray-400">Lade…</td></tr>
            ) : zeilen.length === 0 ? (
              <tr>
                <td colSpan={9} className="text-center py-6 text-gray-400">
                  Keine {status === 'offen' ? 'offenen' : 'verworfenen'} Hinweise vorhanden
                </td>
              </tr>
            ) : zeilen.map(h => {
              const ampel = ampelFuer(h.ergebnis)
              return (
                <tr key={h.id} className="border-t align-top" data-testid={`miet-rl-zeile-${h.id}`}>
                  <td className="px-3 py-2 whitespace-nowrap">
                    <span
                      data-testid="ampel"
                      data-ampel={ampel}
                      role="img"
                      aria-label={`${AMPEL_TEXT[ampel]}: ${h.ergebnis_anzeige}`}
                      title={h.ergebnis_anzeige}
                      className={`inline-block h-3 w-3 rounded-full ${AMPEL_KLASSE[ampel]}`}
                    />
                    <span className="ml-2 text-xs text-gray-600">{h.ergebnis_anzeige}</span>
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap">{DATUM(h.buchungsdatum)}</td>
                  <td className="px-3 py-2 font-mono text-xs">{h.e2e || '—'}</td>
                  <td className="px-3 py-2">
                    <span className="font-mono">{h.r_code || '—'}</span>
                    {h.r_code_text && <span className="ml-1 text-gray-600">{h.r_code_text}</span>}
                    {h.r_zusatzinfo && <div className="text-xs text-gray-500">{h.r_zusatzinfo}</div>}
                  </td>
                  <td className="px-3 py-2 text-right whitespace-nowrap">{EUR(h.betrag_original)}</td>
                  <td className="px-3 py-2 text-right whitespace-nowrap">{h.gebuehr != null ? EUR(h.gebuehr) : '—'}</td>
                  <td className="px-3 py-2 text-xs"><Zuordnung h={h} /></td>
                  <td className="px-3 py-2 text-xs text-gray-600">
                    {h.begruendung}
                    {h.status === 'verworfen' && h.verworfen_grund && (
                      <div className="mt-1 text-gray-500">Verworfen: {h.verworfen_grund}</div>
                    )}
                  </td>
                  <td className="px-3 py-2 text-right">
                    {h.status === 'offen' && (
                      <div className="flex justify-end gap-2">
                        {bestaetigenText(h) && (
                          <Button size="sm" onClick={() => setBestaetigenFuer(h)}>{bestaetigenText(h)}</Button>
                        )}
                        <Button size="sm" variant="secondary" onClick={() => setVerwerfenFuer(h)}>Verwerfen</Button>
                      </div>
                    )}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {bestaetigenFuer && (
        <MietRuecklastschriftBestaetigenDialog hinweis={bestaetigenFuer} onClose={() => setBestaetigenFuer(null)} />
      )}
      {verwerfenFuer && <VerwerfenDialog hinweis={verwerfenFuer} onClose={() => setVerwerfenFuer(null)} />}
    </section>
  )
}
