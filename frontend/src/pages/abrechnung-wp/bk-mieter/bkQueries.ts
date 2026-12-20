import { useQuery } from '@tanstack/react-query'
import { mietBkAbrechnungApi } from '../../../api/mietBkAbrechnung'
import { mietBkStammdatenApi } from '../../../api/mietBkStammdaten'
import { wirtschaftsjahreApi } from '../../../api/wirtschaftsjahre'

/** Gemeinsame Abfragen der BK-Abrechnung (Query-Keys nach Design Abschnitt 4). */
export const useBKStammdaten = (objektId: string) =>
  useQuery({ queryKey: ['miet-bk', 'stammdaten', objektId], queryFn: () => mietBkStammdatenApi.stammdaten(objektId) })

export const useBKKostenarten = () =>
  useQuery({ queryKey: ['miet-bk', 'kostenarten'], queryFn: () => mietBkStammdatenApi.kostenarten(true), staleTime: 10 * 60_000 })

export const useBKListe = (objektId: string) =>
  useQuery({ queryKey: ['miet-bk', 'liste', objektId], queryFn: () => mietBkAbrechnungApi.liste(objektId) })

/** Vorschau nur, solange `aktiv` (Schritt offen); immer frisch laden. */
export const useBKVorschau = (id: string, aktiv: boolean) =>
  useQuery({ queryKey: ['miet-bk', 'vorschau', id], queryFn: () => mietBkAbrechnungApi.vorschau(id), enabled: aktiv, staleTime: 0 })

export const useBKWirtschaftsjahre = (objektId: string) =>
  useQuery({ queryKey: ['wirtschaftsjahre', objektId], queryFn: () => wirtschaftsjahreApi.list({ objekt: objektId }) })

/** Verbuchungsvorschau (Buchungszeilen, Hindernisse, Schalterstand); immer frisch laden. Das Datum gehört zum Schlüssel (N66). */
export const useBKVerbuchungsvorschau = (id: string, datum: string | undefined, aktiv: boolean) =>
  useQuery({
    queryKey: ['miet-bk', 'verbuchungsvorschau', id, datum ?? ''],
    queryFn: () => mietBkAbrechnungApi.verbuchungsvorschau(id, datum),
    enabled: aktiv,
    staleTime: 0,
  })

/** Versandvorschau (Kanal, Zustand, Hinweise, Schalterstand je Mieter); nur lesend, immer frisch. `kanal='brief'` zeigt die Vorschau mit erzwungenem Brief. */
export const useBKVersandvorschau = (id: string, kanal: 'brief' | undefined, aktiv: boolean) =>
  useQuery({
    queryKey: ['miet-bk', 'versandvorschau', id, kanal ?? ''],
    queryFn: () => mietBkAbrechnungApi.versandvorschau(id, kanal),
    enabled: aktiv,
    staleTime: 0,
  })
