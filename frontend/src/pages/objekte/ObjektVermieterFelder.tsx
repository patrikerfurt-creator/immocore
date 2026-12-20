import { VERMIETER_FELDER, VERMIETER_FELD_LABEL, VERMIETER_HINWEIS_LANG, zeigeVermieterFelder, type VermieterFeld, type VermieterWerte } from './objektVermieter'

const inputCls = 'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:border-primary-500'
const labelCls = 'text-xs text-gray-400 mb-1'

interface Props {
  objektTyp: string | null | undefined
  werte: Partial<VermieterWerte>
  onChange: (feld: VermieterFeld, wert: string) => void
}

/**
 * Vermieter-Steuerangaben im Objekt-Bearbeiten-Formular (Name, Anschrift, Steuernummer, USt-IdNr.). Nur für ZH/SEV; bei WEG gibt es die Felder nicht
 * (das Backend lehnt sie dort ab). Reine Eingabe ohne Geschäftslogik.
 */
export function ObjektVermieterFelder({ objektTyp, werte, onChange }: Props) {
  if (!zeigeVermieterFelder(objektTyp)) return null
  return (
    <fieldset className="col-span-2 md:col-span-4 border border-gray-200 rounded-lg p-3 space-y-3" data-testid="objekt-vermieter-felder">
      <legend className="text-xs font-semibold text-gray-600 px-1">Vermieter (Betriebskostenabrechnung)</legend>
      <p className="text-xs text-gray-500" data-testid="objekt-vermieter-hinweis">{VERMIETER_HINWEIS_LANG}</p>
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {VERMIETER_FELDER.map(f => (
          <div key={f} className={`flex flex-col ${f === 'vermieter_anschrift' ? 'md:row-span-2' : ''}`}>
            <label htmlFor={`objekt-${f}`} className={labelCls}>{VERMIETER_FELD_LABEL[f]}</label>
            {f === 'vermieter_anschrift' ? (
              <textarea id={`objekt-${f}`} className={inputCls} rows={4} value={werte[f] ?? ''} onChange={e => onChange(f, e.target.value)} />
            ) : (
              <input id={`objekt-${f}`} className={inputCls} value={werte[f] ?? ''} maxLength={f === 'vermieter_name' ? 200 : f === 'vermieter_steuernummer' ? 30 : 20}
                onChange={e => onChange(f, e.target.value)} />
            )}
          </div>
        ))}
      </div>
    </fieldset>
  )
}
