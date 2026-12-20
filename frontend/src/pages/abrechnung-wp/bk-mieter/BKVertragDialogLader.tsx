import { useQuery } from '@tanstack/react-query'
import { mietvertraegeApi } from '../../../api/mietvertraege'
import { objekteApi } from '../../../api/objekte'
import { apiFehler } from '../../../api/fehler'
import { Button } from '../../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../../components/DialogRahmen'
import { MietvertragDialog } from '../../mietvertraege/MietvertragDialog'

/** Lädt Mietvertrag und Objekt und öffnet den Mietvertragsdialog (z. B. aus einem Hinweis „Personenzahl fehlt“). */
export function BKVertragDialogLader({ mietvertragId, objektId, objektTyp, onClose }: {
  mietvertragId: string; objektId: string; objektTyp?: string | null; onClose: () => void
}) {
  const vertrag = useQuery({ queryKey: ['mietvertraege', 'bk-dialog', mietvertragId], queryFn: () => mietvertraegeApi.get(mietvertragId) })
  const objekt = useQuery({ queryKey: ['objekte', objektId], queryFn: () => objekteApi.get(objektId) })
  if (vertrag.isError) {
    return (
      <DialogRahmen titel="Mietvertrag" onClose={onClose} footer={<Button variant="secondary" onClick={onClose}>Schließen</Button>}>
        <FehlerText text={apiFehler(vertrag.error, 'Der Mietvertrag konnte nicht geladen werden.')} />
      </DialogRahmen>
    )
  }
  if (!vertrag.data || objekt.isLoading) return null
  const v = vertrag.data
  return (
    <MietvertragDialog
      einheit={{ id: v.einheit, einheit_nr: v.einheit_nr }}
      vertrag={v}
      objektUmsatzsteuerPflichtig={objekt.data?.umsatzsteuer_pflichtig ?? false}
      einheitTyp={objekt.data?.einheiten?.find(e => e.id === v.einheit)?.einheit_typ ?? null}
      objektTyp={objektTyp ?? objekt.data?.objekt_typ ?? null}
      onClose={onClose}
    />
  )
}
