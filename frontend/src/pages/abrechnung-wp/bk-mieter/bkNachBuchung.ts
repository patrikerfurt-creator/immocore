import type { QueryClient } from '@tanstack/react-query'
import { invalidiereMietZahlung } from '../../buchhaltung/MietZahlungDialoge'
import { invalidiereBK } from './BKBausteine'

/** Nach Verbuchen und Stornieren: BK-Abfragen, Mieterkonto/Offene Posten/Zahlungen und die Vertragsliste neu laden (Design 4, Invalidierung). */
export function invalidiereNachBuchung(qc: QueryClient) {
  invalidiereBK(qc)
  invalidiereMietZahlung(qc)
  qc.invalidateQueries({ queryKey: ['mietvertraege'] })
}
