import { SCHRITTE, type Schritt, type SchrittZustand } from './bkMieter'

const ZUSTAND_KLASSE: Record<SchrittZustand, string> = {
  ok: 'border-green-400 bg-green-50 text-green-800',
  offen: 'border-gray-300 bg-white text-gray-700',
  hindernis: 'border-red-400 bg-red-50 text-red-800',
  gesperrt: 'border-gray-200 bg-gray-100 text-gray-500',
}
const ZUSTAND_TEXT: Record<SchrittZustand, string> = { ok: 'erledigt', offen: 'offen', hindernis: 'Hindernis', gesperrt: 'nur lesen' }
const ZUSTAND_MARKE: Record<SchrittZustand, string> = { ok: '✓', offen: '', hindernis: '!', gesperrt: '(nur lesen)' }

interface Props { aktiv: Schritt; onWaehle: (s: Schritt) => void; status: Record<Schritt, SchrittZustand> }

/** Schrittleiste des Wizards: freie Navigation; der Zustand je Schritt kommt aus `schrittStatus`. */
export function BKSchrittleiste({ aktiv, onWaehle, status }: Props) {
  return (
    <nav aria-label="Schritte der Abrechnung" className="flex flex-wrap gap-2" data-testid="bk-schrittleiste">
      {SCHRITTE.map((s, i) => (
        <button key={s.id} type="button" onClick={() => onWaehle(s.id)} aria-current={aktiv === s.id ? 'step' : undefined}
          data-testid={`bk-leiste-${s.id}`} data-zustand={status[s.id]} title={ZUSTAND_TEXT[status[s.id]]}
          className={`rounded border px-3 py-1.5 text-sm ${ZUSTAND_KLASSE[status[s.id]]} ${aktiv === s.id ? 'ring-2 ring-primary-500 font-medium' : ''}`}>
          {i + 1} {s.label} {ZUSTAND_MARKE[status[s.id]]}
        </button>
      ))}
    </nav>
  )
}
