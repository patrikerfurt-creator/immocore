import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { mietBkAbrechnungApi, type BKAbrechnung } from '../../../api/mietBkAbrechnung'
import { Button } from '../../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../../components/DialogRahmen'
import {
  bkDatum, bkFehler, bkFehlerText, heuteIso, standardWirtschaftsjahr, ueberlappendeAbrechnung, zeitraumAusMonaten, type BKFehler,
} from './bkMieter'
import { bkInputCls, bkLabelCls, invalidiereBK } from './BKBausteine'
import { useBKWirtschaftsjahre } from './bkQueries'

const DETAIL_PFAD = '/abrechnung-wp/bk-mieter'

interface Props {
  objektId: string
  /** Bereits vorhandene Abrechnungen des Objekts (für den Link bei 409). */
  vorhandene: BKAbrechnung[]
  onClose: () => void
  onAngelegt: (id: string) => void
}

/** Neue Abrechnung: Wirtschaftsjahr (Vorbelegung: neuestes abgelaufenes) oder abweichender Zeitraum in Monaten (höchstens 12). */
export function NeueBKAbrechnungDialog({ objektId, vorhandene, onClose, onAngelegt }: Props) {
  const qc = useQueryClient()
  const wjs = useBKWirtschaftsjahre(objektId)
  const [wjId, setWjId] = useState('')
  const [abweichend, setAbweichend] = useState(false)
  const [vonMonat, setVonMonat] = useState('')
  const [bisMonat, setBisMonat] = useState('')
  const [lokal, setLokal] = useState<string | null>(null)
  const [fehler, setFehler] = useState<BKFehler | null>(null)
  const [gesendet, setGesendet] = useState<{ von: string; bis: string } | null>(null)

  const liste = [...(wjs.data ?? [])].sort((a, b) => b.jahr - a.jahr)
  const standard = standardWirtschaftsjahr(liste, heuteIso())
  const gewaehlt = liste.find(w => w.id === (wjId || standard?.id)) ?? null

  const anlegen = useMutation({
    mutationFn: (d: { wirtschaftsjahr?: string; zeitraum_von?: string; zeitraum_bis?: string }) => mietBkAbrechnungApi.anlegen(objektId, d),
    onSuccess: neu => {
      qc.setQueryData(['miet-bk', 'detail', neu.id], neu)
      invalidiereBK(qc)
      onAngelegt(neu.id)
    },
    onError: e => setFehler(bkFehler(e)),
  })

  function senden() {
    setLokal(null)
    setFehler(null)
    if (abweichend) {
      const z = zeitraumAusMonaten(vonMonat, bisMonat)
      if (typeof z === 'string') { setLokal(z); return }
      setGesendet({ von: z.zeitraum_von, bis: z.zeitraum_bis })
      anlegen.mutate({ zeitraum_von: z.zeitraum_von, zeitraum_bis: z.zeitraum_bis })
      return
    }
    if (!gewaehlt) { setLokal('Bitte ein Wirtschaftsjahr wählen.'); return }
    setGesendet({ von: gewaehlt.beginn_datum, bis: gewaehlt.ende_datum })
    anlegen.mutate({ wirtschaftsjahr: gewaehlt.id })
  }

  const ziel = fehler?.status === 409 && gesendet ? ueberlappendeAbrechnung(vorhandene, gesendet.von, gesendet.bis) : null

  return (
    <DialogRahmen titel="Neue Abrechnung" onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose} disabled={anlegen.isPending}>Abbrechen</Button>
          <Button onClick={senden} disabled={anlegen.isPending || (!abweichend && !gewaehlt)} data-testid="bk-neu-anlegen">
            {anlegen.isPending ? 'Lege an…' : 'Abrechnung anlegen'}
          </Button>
        </>
      )}>
      {!abweichend && (
        <div>
          <label htmlFor="bk-neu-wj" className={bkLabelCls}>Wirtschaftsjahr</label>
          <select id="bk-neu-wj" className={bkInputCls} value={gewaehlt?.id ?? ''} onChange={e => setWjId(e.target.value)} disabled={wjs.isLoading}>
            {liste.length === 0 && <option value="">{wjs.isLoading ? 'Lade…' : 'Kein Wirtschaftsjahr vorhanden'}</option>}
            {liste.map(w => <option key={w.id} value={w.id}>Wirtschaftsjahr {w.jahr} ({bkDatum(w.beginn_datum)} – {bkDatum(w.ende_datum)})</option>)}
          </select>
        </div>
      )}
      <label className="flex items-center gap-2 text-sm text-gray-700">
        <input type="checkbox" checked={abweichend} onChange={e => setAbweichend(e.target.checked)} data-testid="bk-neu-abweichend" />
        abweichender Zeitraum
      </label>
      {abweichend && (
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label htmlFor="bk-neu-von" className={bkLabelCls}>Von (Monat)</label>
            <input id="bk-neu-von" type="month" className={bkInputCls} value={vonMonat} onChange={e => setVonMonat(e.target.value)} />
          </div>
          <div>
            <label htmlFor="bk-neu-bis" className={bkLabelCls}>Bis (Monat)</label>
            <input id="bk-neu-bis" type="month" className={bkInputCls} value={bisMonat} onChange={e => setBisMonat(e.target.value)} />
          </div>
          <p className="col-span-2 text-xs text-gray-500">Der Zeitraum läuft vom Ersten des Von-Monats bis zum Letzten des Bis-Monats, höchstens 12 Monate.</p>
        </div>
      )}
      {lokal && <FehlerText text={lokal} />}
      {fehler && <FehlerText text={bkFehlerText(fehler)} />}
      {ziel && (
        <Link className="text-sm text-primary-600 hover:underline" to={`${DETAIL_PFAD}/${ziel.id}`} onClick={onClose} data-testid="bk-neu-vorhandene">
          vorhandene Abrechnung öffnen
        </Link>
      )}
    </DialogRahmen>
  )
}
