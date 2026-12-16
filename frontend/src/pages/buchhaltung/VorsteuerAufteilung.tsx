import { useState } from 'react'
import { useObjektStore } from '../../stores/objekt'
import { istMietobjektOderUnbekannt } from './ustVoranmeldungHilfen'
import { BANNER_FLAG_AUS, NICHT_MIETOBJEKT_TEXT, jahrGueltig } from './vorsteuerAufteilungHilfen'
import { SchluesselBereich, useSchluesselVorschau } from './VorsteuerSchluesselBereich'
import { AusgleichBereich } from './VorsteuerAusgleichBereich'
import { inputCls, labelCls } from './VorsteuerAufteilungBausteine'

type Tab = 'schluessel' | 'ausgleich'

const TABS: [Tab, string][] = [['schluessel', 'Vorsteuerschlüssel'], ['ausgleich', 'Jahresausgleich']]

/** Hinweis-Banner, solange die Aufteilung (Flag VORSTEUER_ANTEILIG_AKTIV) nicht freigeschaltet ist. */
function FreischaltungsBanner({ objektId, jahr }: { objektId: string; jahr: number }) {
  const q = useSchluesselVorschau(objektId, jahr, 'vorlaeufig')
  if (!q.data || q.data.anteilig_freigeschaltet) return null
  return (
    <div className="rounded border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900" role="status" data-testid="vst-banner-flag-aus">
      {BANNER_FLAG_AUS}
    </div>
  )
}

/**
 * Verwaltungsseite „Vorsteuer-Aufteilung“ (Stufe 5c-5b): Vorsteuerschlüssel und Jahresausgleich je Objekt und Jahr.
 * Objektquelle wie die USt-Voranmeldung: das in der Seitenleiste gewählte Objekt (nur Zinshaus/SEV).
 * Keine Geschäftslogik: alle Berechnungen, Hindernisse und Buchungen liefert das Backend.
 */
export function VorsteuerAufteilung() {
  const objektId = useObjektStore(s => s.selectedId)
  const objektTyp = useObjektStore(s => s.selectedTyp)
  const [jahr, setJahr] = useState(() => new Date().getFullYear())
  const [tab, setTab] = useState<Tab>('schluessel')

  if (!objektId) {
    return <div className="p-6 text-gray-500">Bitte zuerst ein Objekt in der Seitenleiste auswählen.</div>
  }
  if (!istMietobjektOderUnbekannt(objektTyp)) {
    return <div className="p-6 text-gray-500">{NICHT_MIETOBJEKT_TEXT}</div>
  }
  const gueltig = jahrGueltig(jahr)

  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-bold text-gray-900">Vorsteuer-Aufteilung</h1>
      <p className="text-sm text-gray-600">
        Vorsteuerschlüssel und Jahresausgleich für gemischt genutzte Objekte (Zinshaus/SEV) nach § 15 Abs. 4 UStG.
      </p>

      <div className="bg-white border rounded-lg p-4 flex flex-wrap items-end gap-4">
        <div>
          <label htmlFor="vst-jahr" className={labelCls}>Jahr</label>
          <input
            id="vst-jahr" type="number" className={`${inputCls} w-24`} value={Number.isNaN(jahr) ? '' : jahr}
            onChange={e => setJahr(e.target.value === '' ? NaN : Number(e.target.value))}
          />
        </div>
        {!gueltig && <p className="text-xs text-red-600">Bitte ein Jahr zwischen 2000 und 2100 eingeben.</p>}
      </div>

      {gueltig && <FreischaltungsBanner key={`${objektId}|${jahr}`} objektId={objektId} jahr={jahr} />}

      <div role="tablist" aria-label="Bereich" className="flex gap-1 border-b">
        {TABS.map(([key, label]) => (
          <button
            key={key} type="button" role="tab" id={`vst-tab-${key}`} aria-selected={tab === key} aria-controls={`vst-panel-${key}`}
            onClick={() => setTab(key)}
            className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px ${tab === key ? 'border-primary-600 text-primary-700' : 'border-transparent text-gray-500 hover:text-gray-700'}`}
          >
            {label}
          </button>
        ))}
      </div>

      {gueltig && (
        <div role="tabpanel" id={`vst-panel-${tab}`} aria-labelledby={`vst-tab-${tab}`}>
          {tab === 'schluessel'
            ? <SchluesselBereich key={`${objektId}|${jahr}`} objektId={objektId} jahr={jahr} />
            : <AusgleichBereich key={`${objektId}|${jahr}`} objektId={objektId} jahr={jahr} />}
        </div>
      )}
    </div>
  )
}
