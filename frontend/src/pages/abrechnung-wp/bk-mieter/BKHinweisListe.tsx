import { useState } from 'react'
import { Link } from 'react-router-dom'
import type { BKHinweis } from '../../../api/mietBkStammdaten'
import { Button } from '../../../components/ui/Button'
import {
  HINWEIS_AKTION, HINWEIS_GRUPPE_LABEL, HINWEIS_ZUSATZ, STAMMDATEN_PFAD, gruppiereHinweise, nurHindernisse, nurInfos, nurWarnungen,
  type HinweisAktion, type HinweisGruppe,
} from './bkMieter'
import { BKArtBestaetigen } from './BKArtBestaetigen'

const GRUPPEN: HinweisGruppe[] = ['stammdaten', 'vertraege', 'kosten', 'verteilung', 'verbuchung', 'sonstige']

export interface HinweisAktionEreignis { aktion: HinweisAktion; hinweis: BKHinweis }

interface Props {
  /** Alle Hinweise (Hindernisse, Warnungen, Infos gemischt: die Liste trennt selbst nach `schwere`). */
  hinweise: BKHinweis[]
  objektId: string
  abrechnungId?: string
  /** Aktionen, die die Seite selbst ausführt (Vertrag öffnen, Kosten ermitteln, zum Schritt „extern“ springen, neu berechnen). */
  onAktion?: (e: HinweisAktionEreignis) => void
  /** Steht die Liste schon auf der Stammdatenseite, entfällt der Link dorthin. */
  aufStammdatenSeite?: boolean
  eingeklapptStart?: boolean
}

const AKTION_LABEL: Partial<Record<HinweisAktion, string>> = {
  vertrag: 'Vertrag öffnen', kosten_ermitteln: 'Kosten neu ermitteln', extern: 'Zum Schritt „Heizkosten/extern“', neu_berechnen: 'Neu berechnen',
}

function Aktion({ h, objektId, onAktion, aufStammdatenSeite }: { h: BKHinweis } & Pick<Props, 'objektId' | 'onAktion' | 'aufStammdatenSeite'>) {
  const [offen, setOffen] = useState(false)
  const aktion = HINWEIS_AKTION[h.code]
  if (!aktion) return null
  if (aktion === 'stammdaten') {
    return aufStammdatenSeite ? null : (
      <Link className="text-xs text-primary-600 hover:underline" to={`${STAMMDATEN_PFAD}&objekt=${objektId}`}>Zu den Stammdaten</Link>
    )
  }
  if (aktion === 'verteilerschluessel') {
    return <Link className="text-xs text-primary-600 hover:underline" to="/stammdaten/verteilerschluessel">Zu den Verteilerschlüsseln</Link>
  }
  if (aktion === 'objekt') {
    return <Link className="text-xs text-primary-600 hover:underline" to={`/objekte/${objektId}`} data-testid="bk-hinweis-objekt">Objekt bearbeiten</Link>
  }
  if (aktion === 'art_bestaetigen') {
    if (!h.mietvertrag_id) return null
    return offen ? (
      <div className="mt-1"><BKArtBestaetigen mietvertragId={h.mietvertrag_id} /></div>
    ) : (
      <Button type="button" size="sm" variant="secondary" onClick={() => setOffen(true)} data-testid="bk-hinweis-art">Art bestätigen</Button>
    )
  }
  const label = AKTION_LABEL[aktion]
  if (!label || !onAktion) return null
  return <Button type="button" size="sm" variant="secondary" onClick={() => onAktion({ aktion, hinweis: h })}>{label}</Button>
}

function Gruppe({ titel, liste, klasse, props, testid }: {
  titel: string; liste: BKHinweis[]; klasse: string; props: Pick<Props, 'objektId' | 'onAktion' | 'aufStammdatenSeite'>; testid: string
}) {
  if (liste.length === 0) return null
  const gruppen = gruppiereHinweise(liste)
  return (
    <div className={`rounded border px-3 py-2 space-y-1.5 ${klasse}`} data-testid={testid}>
      <p className="text-xs font-semibold">{titel} ({liste.length})</p>
      {GRUPPEN.filter(g => gruppen[g].length > 0).map(g => (
        <div key={g}>
          <p className="text-xs uppercase tracking-wide opacity-70">{HINWEIS_GRUPPE_LABEL[g]}</p>
          <ul className="space-y-1.5">
            {gruppen[g].map((h, i) => (
              <li key={`${h.code}-${h.konto ?? ''}-${h.mietvertrag_id ?? ''}-${i}`} className="text-sm" data-testid="bk-hinweis">
                <span>{h.meldung}</span>
                {h.konto && <span className="ml-1 text-xs opacity-70">(Konto {h.konto})</span>}
                {HINWEIS_ZUSATZ[h.code] && <p className="text-xs opacity-80" data-testid="bk-hinweis-zusatz">{HINWEIS_ZUSATZ[h.code]}</p>}
                <div><Aktion h={h} {...props} /></div>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  )
}

/**
 * Hinweisbox der BK-Abrechnung. `hinweise` enthält alle Schweren; blockierend ist nur `schwere === 'hindernis'` (E4). Hindernisse stehen
 * oben in Rot, darunter Warnungen (gelb) und Infos (grau), jeweils nach Themenbereich gruppiert und mit der passenden Aktion.
 */
export function BKHinweisListe({ hinweise, objektId, onAktion, aufStammdatenSeite, eingeklapptStart = false }: Props) {
  const [offen, setOffen] = useState(!eingeklapptStart)
  const h = nurHindernisse(hinweise)
  const w = nurWarnungen(hinweise)
  const i = nurInfos(hinweise)
  if (h.length + w.length + i.length === 0) return null
  const props = { objektId, onAktion, aufStammdatenSeite }
  return (
    <div className="space-y-2" data-testid="bk-hinweise">
      <button type="button" className="text-sm font-medium text-gray-700 hover:underline" aria-expanded={offen} onClick={() => setOffen(o => !o)}
        data-testid="bk-hinweise-kopf">
        {h.length} {h.length === 1 ? 'Hindernis' : 'Hindernisse'}, {w.length} {w.length === 1 ? 'Warnung' : 'Warnungen'}
        {i.length > 0 && `, ${i.length} ${i.length === 1 ? 'Info' : 'Infos'}`} {offen ? '▲' : '▼'}
      </button>
      {offen && (
        <>
          <Gruppe titel="Hindernisse" liste={h} klasse="border-red-300 bg-red-50 text-red-800" props={props} testid="bk-hindernisse" />
          <Gruppe titel="Warnungen" liste={w} klasse="border-amber-300 bg-amber-50 text-amber-900" props={props} testid="bk-warnungen" />
          <Gruppe titel="Hinweise" liste={i} klasse="border-gray-200 bg-gray-50 text-gray-700" props={props} testid="bk-infos" />
        </>
      )}
    </div>
  )
}
