import { useSearchParams } from 'react-router-dom'
import { useObjektStore } from '../../../stores/objekt'
import { istMietobjektOderUnbekannt } from '../../buchhaltung/ustVoranmeldungHilfen'
import { BKAbrechnungsListe } from './BKAbrechnungsListe'
import { BKStammdaten } from './BKStammdaten'

export const BK_MIETER_PFAD = '/abrechnung-wp/bk-mieter'
type Tab = 'abrechnungen' | 'stammdaten'

const TABS: Array<{ id: Tab; label: string }> = [
  { id: 'abrechnungen', label: 'Abrechnungen' },
  { id: 'stammdaten', label: 'Stammdaten' },
]

/** Betriebskostenabrechnung Mieter (ZH/SEV): Tabs „Abrechnungen“ und „Stammdaten“ (`?tab=`). */
export function BKMieterSeite() {
  const objektId = useObjektStore(s => s.selectedId)
  const objektTyp = useObjektStore(s => s.selectedTyp)
  const [params, setParams] = useSearchParams()
  const tab: Tab = params.get('tab') === 'stammdaten' ? 'stammdaten' : 'abrechnungen'

  const waehle = (t: Tab) => {
    const neu = new URLSearchParams(params)
    neu.set('tab', t)
    setParams(neu, { replace: true })
  }

  return (
    <div className="space-y-4" data-testid="bk-mieter-seite">
      <h1 className="text-xl font-semibold text-gray-800">Betriebskostenabrechnung Mieter</h1>
      {!objektId ? (
        <p className="text-sm text-gray-600" data-testid="bk-kein-objekt">Bitte zuerst ein Objekt auswählen.</p>
      ) : !istMietobjektOderUnbekannt(objektTyp) ? (
        <p className="text-sm text-gray-600 bg-gray-100 border border-gray-200 rounded px-3 py-2" data-testid="bk-nur-mietobjekt">
          Die Betriebskostenabrechnung für Mieter gibt es nur für Zinshaus- und SEV-Objekte, nicht für WEG.
        </p>
      ) : (
        <>
          <div role="tablist" className="flex gap-1 border-b">
            {TABS.map(t => (
              <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} onClick={() => waehle(t.id)}
                data-testid={`bk-tab-${t.id}`}
                className={`px-4 py-2 text-sm -mb-px border-b-2 ${tab === t.id ? 'border-primary-600 text-primary-700 font-medium' : 'border-transparent text-gray-600 hover:text-gray-800'}`}>
                {t.label}
              </button>
            ))}
          </div>
          {tab === 'stammdaten' ? <BKStammdaten objektId={objektId} /> : <BKAbrechnungsListe objektId={objektId} />}
        </>
      )}
    </div>
  )
}
