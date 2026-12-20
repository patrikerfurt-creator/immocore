import { Link } from 'react-router-dom'
import type { Mietvertrag } from '../../../api/mietvertraege'
import type { Objekt } from '../../../types'
import { HINWEIS_VERMIETER_STEUERANGABEN, VERMIETER_LUECKE_LABEL, vermieterLuecken } from './bkMieter'

/** Steuerpflichtige, nicht beendete Mietverträge: nur für sie braucht das Abrechnungsdokument die Vermieterangaben (§ 14 Abs. 4 UStG). */
export const hatSteuerpflichtigeVertraege = (vertraege: Array<Pick<Mietvertrag, 'umsatzsteuer_option' | 'status'>> | undefined): boolean =>
  (vertraege ?? []).some(v => v.umsatzsteuer_option && v.status !== 'beendet')

/**
 * Warnung auf der Stammdatenseite: Es gibt steuerpflichtige Verträge, am Objekt fehlen aber Vermieterangaben. Die Verbuchung bleibt möglich;
 * das finale PDF lässt sich erst nach Pflege erzeugen. Sichtbar nur bei Lücken (sonst nichts).
 */
export function BKVermieterWarnung({ objekt, vertraege }: { objekt: Partial<Objekt> | undefined; vertraege: Array<Pick<Mietvertrag, 'umsatzsteuer_option' | 'status'>> | undefined }) {
  if (!objekt || !hatSteuerpflichtigeVertraege(vertraege)) return null
  const luecken = vermieterLuecken(objekt)
  if (luecken.length === 0) return null
  return (
    <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 space-y-1" data-testid="bk-vermieter-warnung">
      <p className="font-medium">Vermieterangaben am Objekt unvollständig</p>
      <p>
        Für steuerpflichtige Verträge fehlen am Objekt: <span data-testid="bk-vermieter-luecken">{luecken.map(l => VERMIETER_LUECKE_LABEL[l]).join(', ')}</span>.
        Bitte pflegen – {HINWEIS_VERMIETER_STEUERANGABEN}; ohne sie lässt sich das finale PDF nicht erzeugen.
      </p>
      {objekt.id && <Link className="text-xs text-primary-600 hover:underline" to={`/objekte/${objekt.id}`} data-testid="bk-vermieter-link">Objekt bearbeiten</Link>}
    </div>
  )
}
