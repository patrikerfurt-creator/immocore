import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mietvertraegeApi } from '../../../api/mietvertraege'
import { apiFehler } from '../../../api/fehler'
import { Button } from '../../../components/ui/Button'
import { FehlerText } from '../../../components/DialogRahmen'
import { artStatus, type BKArtWahl } from '../../mietvertraege/mietvertragBk'
import { ART_LABEL, bkDatum } from './bkMieter'
import { invalidiereBK } from './BKBausteine'

/**
 * Inline-Bestätigung „Wohnraum oder Gewerbe?“ eines Mietvertrags. Bewusst ohne Vorauswahl und ohne automatisches Senden (Review 6a):
 * erst der Klick auf „Wohnraum bestätigen“ bzw. „Gewerbe bestätigen“ sendet `{ mietverhaeltnis_art }` – das Backend setzt dabei
 * Bestätigungszeitpunkt und -benutzer. Der Vorschlag aus dem Einheitentyp ist nur Anzeige.
 */
export function BKArtBestaetigen({ mietvertragId }: { mietvertragId: string }) {
  const qc = useQueryClient()
  const vertrag = useQuery({
    queryKey: ['mietvertraege', 'bk-art', mietvertragId],
    queryFn: () => mietvertraegeApi.get(mietvertragId),
  })
  const speichern = useMutation({
    mutationFn: (art: BKArtWahl) => mietvertraegeApi.update(mietvertragId, { mietverhaeltnis_art: art }),
    onSuccess: () => {
      invalidiereBK(qc)
      qc.invalidateQueries({ queryKey: ['mietvertraege'] })
    },
  })

  if (vertrag.isLoading) return <p className="text-xs text-gray-500">Lade…</p>
  if (vertrag.isError || !vertrag.data) return <FehlerText text={apiFehler(vertrag.error, 'Der Mietvertrag konnte nicht geladen werden.')} />
  const v = vertrag.data
  if (artStatus(v) === 'bestaetigt') {
    return (
      <p className="text-xs text-green-700" data-testid="bk-art-bestaetigt-text">
        {ART_LABEL[v.mietverhaeltnis_art as BKArtWahl]} – bestätigt am {bkDatum(v.mietverhaeltnis_art_bestaetigt_am)}
      </p>
    )
  }
  const vorschlag = v.mietverhaeltnis_art_vorschlag
  return (
    <div className="space-y-1.5" data-testid="bk-art-bestaetigen">
      <p className="text-xs text-gray-600">
        {vorschlag ? `Vorschlag aus dem Einheitentyp: ${ART_LABEL[vorschlag]}` : 'Kein Vorschlag aus dem Einheitentyp'}
      </p>
      <div className="flex gap-2">
        <Button type="button" size="sm" variant="secondary" aria-pressed={false} disabled={speichern.isPending}
          data-testid="bk-art-bestaetigen-wohnraum" onClick={() => speichern.mutate('wohnraum')}>
          Wohnraum bestätigen
        </Button>
        <Button type="button" size="sm" variant="secondary" aria-pressed={false} disabled={speichern.isPending}
          data-testid="bk-art-bestaetigen-gewerbe" onClick={() => speichern.mutate('gewerbe')}>
          Gewerbe bestätigen
        </Button>
      </div>
      {speichern.isError && <FehlerText text={apiFehler(speichern.error, 'Die Bestätigung konnte nicht gespeichert werden.')} />}
    </div>
  )
}
