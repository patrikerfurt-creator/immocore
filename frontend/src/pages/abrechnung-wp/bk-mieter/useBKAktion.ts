import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { BKAbrechnungDetail as BKAbrechnungDaten } from '../../../api/mietBkAbrechnung'
import { bkFehler, type BKFehler } from './bkMieter'
import { invalidiereBK } from './BKBausteine'

const istDetail = (r: unknown, id: string): r is BKAbrechnungDaten =>
  !!r && typeof r === 'object' && (r as { id?: unknown }).id === id && Array.isArray((r as { kostenpositionen?: unknown }).kostenpositionen)

/**
 * Schreibende Aktion auf eine BK-Abrechnung. Liefert die Aktion ein Detail zurück, ersetzt es den Cache (`['miet-bk','detail',id]`);
 * danach wird `['miet-bk']` neu geladen. Bei einem Konflikt (409) lädt die Seite ebenfalls neu, damit der Stand stimmt.
 */
export function useBKAktion<V = void>(
  abrechnungId: string, aktion: (v: V) => Promise<unknown>, opt: { onErfolg?: (ergebnis: unknown, v: V) => void; onFehler?: (f: BKFehler) => void } = {},
) {
  const qc = useQueryClient()
  const m = useMutation({
    mutationFn: aktion,
    onSuccess: (r, v) => {
      if (istDetail(r, abrechnungId)) qc.setQueryData(['miet-bk', 'detail', abrechnungId], r)
      invalidiereBK(qc)
      opt.onErfolg?.(r, v)
    },
    onError: e => {
      const f = bkFehler(e)
      if (f.status === 409) invalidiereBK(qc)
      opt.onFehler?.(f)
    },
  })
  const fehler: BKFehler | null = m.isError ? bkFehler(m.error) : null
  return { ausfuehren: m.mutate, ausfuehrenAsync: m.mutateAsync, laeuft: m.isPending, fehler, reset: m.reset }
}
