import type { SchuldnerTyp } from '../../api/mietvertraege'

export const SCHULDNER_TYP_LABEL: Record<SchuldnerTyp, string> = {
  verbraucher: 'Verbraucher',
  unternehmer: 'Unternehmer',
}

export const SCHULDNER_TYP_HINWEIS =
  '§ 288 BGB: 9 Prozentpunkte über dem Basiszins nur, wenn der Mieter Unternehmer UND der Vermieter Unternehmer ist; sonst 5 Prozentpunkte. ' +
  'Ohne Angabe lehnt das Mahnwesen den Vertrag ab.'

/** Vorschlag aus dem Einheitentyp: Gewerbe -> Unternehmer, sonst Verbraucher; ohne bekannten Typ kein Vorschlag. */
export function schuldnerTypVorschlag(einheitTyp: string | null | undefined): SchuldnerTyp | null {
  if (!einheitTyp) return null
  return einheitTyp === 'Gewerbe' ? 'unternehmer' : 'verbraucher'
}

interface Props {
  value: SchuldnerTyp | ''
  onChange: (wert: SchuldnerTyp | '') => void
  /** Vorschlag laut Einheitentyp (nur Anzeige; wird nie ungefragt gespeichert). */
  vorschlag?: SchuldnerTyp | null
  /** Fehlertext des Backends. */
  fehler?: string[]
}

/** Auswahl „Schuldnertyp“ (Verbraucher/Unternehmer) in der Mietvertrag-Maske. */
export function SchuldnerTypFeld({ value, onChange, vorschlag = null, fehler = [] }: Props) {
  return (
    <div className="max-w-md">
      <label htmlFor="mv-schuldner-typ" className="block text-xs font-medium text-gray-600 mb-1">Schuldnertyp (Mahnwesen)</label>
      <select
        id="mv-schuldner-typ" className="w-full border border-gray-300 rounded px-3 py-2 text-sm"
        value={value} onChange={e => onChange(e.target.value as SchuldnerTyp | '')}
      >
        <option value="">— nicht gesetzt —</option>
        <option value="verbraucher">{SCHULDNER_TYP_LABEL.verbraucher}</option>
        <option value="unternehmer">{SCHULDNER_TYP_LABEL.unternehmer}</option>
      </select>
      <p className="text-xs text-gray-500 mt-1">{SCHULDNER_TYP_HINWEIS}</p>
      {vorschlag && value !== vorschlag && (
        <p className="text-xs text-gray-600 mt-1">
          Vorschlag laut Einheitentyp: {SCHULDNER_TYP_LABEL[vorschlag]}{' '}
          <button type="button" className="text-primary-600 hover:underline" onClick={() => onChange(vorschlag)}>
            übernehmen
          </button>
        </p>
      )}
      {fehler.length > 0 && (
        <ul role="alert" className="text-xs text-red-600 space-y-0.5 mt-1">
          {fehler.map((t, i) => <li key={i}>{t}</li>)}
        </ul>
      )}
    </div>
  )
}
