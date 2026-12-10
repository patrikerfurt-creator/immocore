/**
 * Stammdatenfelder des Objekts für das Mahnwesen Mieter (Stufe 4d): Bundesland und „Vermieter handelt als
 * Unternehmer“. Reine Anzeige-/Eingabekomponenten ohne Geschäftslogik (Regeln liegen im Backend).
 */
export const BUNDESLAND_OPTIONEN = [
  { code: 'BB', name: 'Brandenburg' },
  { code: 'BE', name: 'Berlin' },
  { code: 'BW', name: 'Baden-Württemberg' },
  { code: 'BY', name: 'Bayern' },
  { code: 'HB', name: 'Bremen' },
  { code: 'HE', name: 'Hessen' },
  { code: 'HH', name: 'Hamburg' },
  { code: 'MV', name: 'Mecklenburg-Vorpommern' },
  { code: 'NI', name: 'Niedersachsen' },
  { code: 'NW', name: 'Nordrhein-Westfalen' },
  { code: 'RP', name: 'Rheinland-Pfalz' },
  { code: 'SH', name: 'Schleswig-Holstein' },
  { code: 'SL', name: 'Saarland' },
  { code: 'SN', name: 'Sachsen' },
  { code: 'ST', name: 'Sachsen-Anhalt' },
  { code: 'TH', name: 'Thüringen' },
]

export const BUNDESLAND_NICHT_GESETZT = 'nicht gesetzt'
export const BUNDESLAND_MAHNWESEN_HINWEIS =
  'Ohne Bundesland können Werktage und Feiertage nicht bestimmt werden; das Mahnwesen Mieter meldet dann einen Fehler.'

export const VERMIETER_UNTERNEHMER_HINWEIS =
  '§ 288 BGB: 9 Prozentpunkte über dem Basiszins gelten nur, wenn Mieter UND Vermieter Unternehmer sind; sonst 5 Prozentpunkte. ' +
  'Private Vermögensverwaltung kann Verbraucherhandeln sein – im Zweifel anwaltlich klären.'

/** Klartext zum Bundesland-Kürzel; leerer Wert = „nicht gesetzt“ (es wird kein Land unterstellt). */
export function bundeslandAnzeige(code: string | null | undefined): string {
  const c = (code ?? '').trim()
  if (!c) return BUNDESLAND_NICHT_GESETZT
  return BUNDESLAND_OPTIONEN.find(b => b.code === c)?.name ?? c
}

export function BundeslandSelect({
  value, onChange, className, id,
}: { value: string | null | undefined; onChange: (code: string) => void; className?: string; id?: string }) {
  return (
    <select id={id} className={className} value={value ?? ''} onChange={e => onChange(e.target.value)}>
      <option value="">— nicht gesetzt —</option>
      {BUNDESLAND_OPTIONEN.map(bl => (
        <option key={bl.code} value={bl.code}>{bl.code} — {bl.name}</option>
      ))}
    </select>
  )
}

export function VermieterUnternehmerEingabe({
  checked, onChange,
}: { checked: boolean; onChange: (wert: boolean) => void }) {
  return (
    <div>
      <label className="flex items-center gap-2 text-sm text-gray-700">
        <input type="checkbox" checked={checked} onChange={e => onChange(e.target.checked)} />
        Vermieter handelt als Unternehmer
      </label>
      <p className="mt-1 text-xs text-gray-500">{VERMIETER_UNTERNEHMER_HINWEIS}</p>
    </div>
  )
}
