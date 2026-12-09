import { useMemo, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { buchhaltungApi } from '../../api/buchhaltung'
import { Button } from '../../components/ui/Button'
import { istMieterkonto } from './mieterkonto'
import type { SollstellungRichtung } from '../../types'

interface Props {
  objektId: string
  /** Gesetzt = Personenkonto fix vorgegeben (Einstieg aus Debitoren-Detail). */
  evId?: string
  /** Anzeige-Label des fixen Personenkontos. */
  personenkontoLabel?: string
  onClose: () => void
  onSuccess?: () => void
}

function heute(): string {
  return new Date().toISOString().slice(0, 10)
}

function parseBetrag(v: string | undefined): number {
  return parseFloat((v ?? '').replace(',', '.')) || 0
}

export function ManuelleSollstellungDialog({
  objektId, evId, personenkontoLabel, onClose, onSuccess,
}: Props) {
  const qc = useQueryClient()
  const [selectedEv, setSelectedEv] = useState(evId ?? '')
  const [periode, setPeriode] = useState(heute())
  const [faelligAm, setFaelligAm] = useState(heute())
  const [richtung, setRichtung] = useState<SollstellungRichtung>('forderung')
  const [grund, setGrund] = useState('')
  const [betraege, setBetraege] = useState<Record<string, string>>({})
  const [error, setError] = useState<string | null>(null)

  const { data: forderungsarten = [], isLoading: ladeBA } = useQuery({
    queryKey: ['verfuegbare-forderungsarten', objektId, periode],
    queryFn: () => buchhaltungApi.verfuegbareForderungsarten(objektId, periode),
    enabled: !!objektId,
  })

  const { data: personenkonten = [] } = useQuery({
    queryKey: ['personenkonten-saldo', objektId],
    queryFn: () => buchhaltungApi.personenkontenMitSaldo(objektId),
    enabled: !!objektId && !evId,
  })

  const summeRoh = useMemo(
    () => forderungsarten.reduce((acc, f) => acc + parseBetrag(betraege[f.ba_nr]), 0),
    [forderungsarten, betraege],
  )
  const summe = richtung === 'guthaben' ? -summeRoh : summeRoh
  const splitsVorhanden = summeRoh > 0

  const mutation = useMutation({
    mutationFn: () => {
      const splits = forderungsarten
        .filter(f => parseBetrag(betraege[f.ba_nr]) > 0)
        .map(f => ({ ba_nr: f.ba_nr, betrag: (betraege[f.ba_nr] ?? '').replace(',', '.') }))
      return buchhaltungApi.manuelleSollstellungAnlegen({
        ev_id: selectedEv, periode, faellig_am: faelligAm, richtung, grund, splits,
      })
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['hg-sollstellungen'] })
      qc.invalidateQueries({ queryKey: ['personenkonten-saldo'] })
      onSuccess?.()
      onClose()
    },
    onError: (e: unknown) => {
      const resp = (e as { response?: { data?: { error?: string } } })?.response
      setError(resp?.data?.error ?? 'Anlegen fehlgeschlagen.')
    },
  })

  function submit() {
    setError(null)
    if (!selectedEv) { setError('Bitte ein Personenkonto wählen.'); return }
    if (!splitsVorhanden) { setError('Bitte mindestens einen Betrag erfassen.'); return }
    mutation.mutate()
  }

  const istGuthaben = richtung === 'guthaben'

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
      <div className="bg-white rounded-lg shadow-xl w-full max-w-lg max-h-[90vh] overflow-y-auto">
        <div className="flex items-center justify-between px-5 py-3 border-b">
          <h2 className="text-base font-semibold text-gray-800">Manuelle Sollstellung</h2>
          <button onClick={onClose} className="text-gray-400 hover:text-gray-600 text-xl leading-none">×</button>
        </div>

        <div className="px-5 py-4 space-y-4">
          {/* Personenkonto */}
          {evId ? (
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Personenkonto</label>
              <div className="text-sm text-gray-800 bg-gray-50 border rounded px-3 py-2">
                {personenkontoLabel ?? '—'}
              </div>
            </div>
          ) : (
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Personenkonto</label>
              <select
                className="w-full border rounded px-3 py-2 text-sm"
                value={selectedEv}
                onChange={e => setSelectedEv(e.target.value)}
              >
                <option value="">— wählen —</option>
                {/* Mieterkonten: Zahlungsverkehr ist erst ab Stufe 4 verfügbar -> nicht wählbar. */}
                {personenkonten.filter(pk => !istMieterkonto(pk) && pk.vertrag_id).map(pk => (
                  <option key={pk.id} value={pk.vertrag_id as string}>
                    {pk.einheit_nr} — {pk.eigentuemer_name} ({pk.kontonummer})
                  </option>
                ))}
              </select>
            </div>
          )}

          {/* Periode / Fälligkeit */}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Periode</label>
              <input type="date" className="w-full border rounded px-3 py-2 text-sm"
                value={periode} onChange={e => setPeriode(e.target.value)} />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Fällig am</label>
              <input type="date" className="w-full border rounded px-3 py-2 text-sm"
                value={faelligAm} onChange={e => setFaelligAm(e.target.value)} />
            </div>
          </div>

          {/* Richtung */}
          <div>
            <label className="block text-xs font-medium text-gray-600 mb-1">Richtung</label>
            <div className="inline-flex rounded border overflow-hidden text-sm">
              <button
                type="button"
                className={`px-4 py-1.5 ${!istGuthaben ? 'bg-primary-600 text-white' : 'bg-white text-gray-700'}`}
                onClick={() => setRichtung('forderung')}
              >Forderung</button>
              <button
                type="button"
                className={`px-4 py-1.5 ${istGuthaben ? 'bg-primary-600 text-white' : 'bg-white text-gray-700'}`}
                onClick={() => setRichtung('guthaben')}
              >Guthaben</button>
            </div>
          </div>

          {/* Split-Editor */}
          <div>
            <label className="block text-xs font-medium text-gray-600 mb-1">Forderungsarten</label>
            {ladeBA ? (
              <p className="text-xs text-gray-400 py-2">Lade Buchungsarten…</p>
            ) : forderungsarten.length === 0 ? (
              <p className="text-xs text-gray-400 py-2">Keine auflösbaren Forderungsarten im Objekt.</p>
            ) : (
              <div className="border rounded divide-y">
                {forderungsarten.map(f => (
                  <div key={f.ba_nr} className="flex items-center gap-3 px-3 py-2">
                    <div className="flex-1 min-w-0">
                      <span className="text-sm text-gray-800">{f.ba_nr} — {f.bezeichnung}</span>
                      {f.ruecklagen_relevant && (
                        <span className="ml-2 text-[10px] uppercase tracking-wide text-amber-600">Rücklage</span>
                      )}
                    </div>
                    <div className="flex items-center gap-1">
                      <input
                        type="text" inputMode="decimal" placeholder="0,00"
                        className="w-24 border rounded px-2 py-1 text-sm text-right"
                        value={betraege[f.ba_nr] ?? ''}
                        onChange={e => setBetraege(b => ({ ...b, [f.ba_nr]: e.target.value }))}
                      />
                      <span className="text-xs text-gray-500">€</span>
                    </div>
                  </div>
                ))}
                <div className="flex items-center justify-between px-3 py-2 bg-gray-50">
                  <span className="text-xs font-medium text-gray-600">
                    Summe ({istGuthaben ? 'Guthaben −Soll' : 'Forderung +Soll'})
                  </span>
                  <span className={`text-sm font-mono font-semibold ${istGuthaben ? 'text-emerald-700' : 'text-gray-800'}`}>
                    {summe.toLocaleString('de-DE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €
                  </span>
                </div>
              </div>
            )}
          </div>

          {/* Grund */}
          <div>
            <label className="block text-xs font-medium text-gray-600 mb-1">Grund (optional)</label>
            <input type="text" maxLength={255} className="w-full border rounded px-3 py-2 text-sm"
              placeholder="z. B. Nachforderung lt. Beschluss TOP 4"
              value={grund} onChange={e => setGrund(e.target.value)} />
          </div>

          {error && <p className="text-sm text-red-600">{error}</p>}
        </div>

        <div className="flex justify-end gap-2 px-5 py-3 border-t">
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button variant="primary" onClick={submit} disabled={!splitsVorhanden || !selectedEv || mutation.isPending}>
            {mutation.isPending ? 'Lege an…' : 'Sollstellung anlegen'}
          </Button>
        </div>
      </div>
    </div>
  )
}
