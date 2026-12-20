import type { QueryClient } from '@tanstack/react-query'
import type { BKStatus } from '../../../api/mietBkAbrechnung'
import { STATUS_KLASSE, STATUS_LABEL } from './bkMieter'

export const bkInputCls =
  'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
export const bkLabelCls = 'block text-xs font-medium text-gray-600 mb-1'
export const bkTh = 'text-left px-3 py-2 text-gray-600 font-medium whitespace-nowrap'
export const bkThR = 'text-right px-3 py-2 text-gray-600 font-medium whitespace-nowrap'

/** Nach jeder BK-Aktion neu laden (Liste, Detail, Vorschauen, Stammdaten, Zuordnungen, Kostenarten). */
export function invalidiereBK(qc: QueryClient) {
  qc.invalidateQueries({ queryKey: ['miet-bk'] })
}

export function BKStatusBadge({ status }: { status: BKStatus }) {
  return (
    <span className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${STATUS_KLASSE[status]}`} data-testid="bk-status">
      {STATUS_LABEL[status]}
    </span>
  )
}
