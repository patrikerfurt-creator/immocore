import { useQuery } from '@tanstack/react-query'
import client from './client'

/**
 * Angemeldeter Benutzer (`GET /api/v1/me/`). Das Superuser-Flag dient nur der Anzeige (z. B. Feld für die Fristausnahme der
 * BK-Abrechnung); verbindlich prüft das Backend (403). Der Auth-Store bleibt unverändert.
 */
export interface MeAntwort {
  is_superuser: boolean
  username: string
  gruppen: string[]
}

export const meApi = {
  me: () => client.get<MeAntwort>('/me/').then(r => r.data),
}

/** true nur, wenn `/me/` den Wert `is_superuser: true` liefert (lädt/Fehler: false). */
export function useIstSuperuser(): boolean {
  const q = useQuery({ queryKey: ['me'], queryFn: meApi.me, staleTime: 5 * 60_000, retry: false })
  return q.data?.is_superuser === true
}
