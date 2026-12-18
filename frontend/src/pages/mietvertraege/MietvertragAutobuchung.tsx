import { AUSSCHLUSS_HINWEIS } from '../buchhaltung/mietAutobuchung'
import type { AutobuchungAusschlussWerte } from './mietAutobuchungFormular'

interface Props {
  value: AutobuchungAusschlussWerte
  onChange: (w: AutobuchungAusschlussWerte) => void
  /** Fehlertexte (lokal: Pflicht-Grund; Backend: Feldfehler). */
  fehler?: string[]
}

/** Vertragsschalter „Von Auto-Buchung ausschließen“ (Opt-out) mit Pflicht-Grund in der Mietvertrag-Maske. */
export function MietvertragAutobuchung({ value, onChange, fehler = [] }: Props) {
  return (
    <div className="space-y-2" data-testid="mv-autobuchung">
      <label className="flex items-center gap-2 text-sm font-medium text-gray-800">
        <input
          type="checkbox" checked={value.ausgeschlossen} data-testid="mv-autobuchung-ausgeschlossen"
          onChange={e => onChange({ ...value, ausgeschlossen: e.target.checked })}
        />
        Von Auto-Buchung ausschließen
      </label>
      <p className="text-xs text-gray-500">{AUSSCHLUSS_HINWEIS}</p>
      {value.ausgeschlossen && (
        <div>
          <label htmlFor="mv-autobuchung-grund" className="block text-xs font-medium text-gray-600 mb-1">Grund des Ausschlusses *</label>
          <textarea
            id="mv-autobuchung-grund" rows={2} className="w-full border border-gray-300 rounded px-3 py-2 text-sm"
            value={value.grund} onChange={e => onChange({ ...value, grund: e.target.value })}
          />
        </div>
      )}
      {fehler.length > 0 && (
        <ul role="alert" className="text-xs text-red-600 space-y-0.5">
          {fehler.map((t, i) => <li key={i}>{t}</li>)}
        </ul>
      )}
    </div>
  )
}
