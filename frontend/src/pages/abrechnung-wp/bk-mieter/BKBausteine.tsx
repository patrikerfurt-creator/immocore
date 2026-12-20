import type { ReactNode } from 'react'
import type { QueryClient } from '@tanstack/react-query'
import type { BKAbrechnung, BKFristAmpelDaten, BKSchalter, BKStatus } from '../../../api/mietBkAbrechnung'
import { Button } from '../../../components/ui/Button'
import { FehlerText } from '../../../components/DialogRahmen'
import {
  FRIST_KLASSE, FRIST_ZUSTAND_KLASSE, SCHRITTE, HINWEIS_FRIST, HINWEIS_GESPERRT_TITEL, STATUS_KLASSE, STATUS_LABEL, backendAmpelGilt, bkFehlerText, fristAmpel,
  fristAmpelAnzeige, heuteIso, type AktionsFreigabe, type BKFehler, type Schritt,
} from './bkMieter'

export const bkInputCls =
  'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
export const bkLabelCls = 'block text-xs font-medium text-gray-600 mb-1'
export const bkTh = 'text-left px-3 py-2 text-gray-600 font-medium whitespace-nowrap'
export const bkThR = 'text-right px-3 py-2 text-gray-600 font-medium whitespace-nowrap'

/** Nach jeder BK-Aktion neu laden (Liste, Detail, Vorschauen, Stammdaten, Zuordnungen, Kostenarten). */
export function invalidiereBK(qc: QueryClient) {
  qc.invalidateQueries({ queryKey: ['miet-bk'] })
}

export function BKStatusBadge({ status, testid = 'bk-status' }: { status: BKStatus; testid?: string }) {
  return (
    <span className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${STATUS_KLASSE[status]}`} data-testid={testid}>
      {STATUS_LABEL[status]}
    </span>
  )
}

/**
 * Fristampel am Kopf und in der Liste. Ab verbucht/versendet zeigt sie den schlechtesten Zustand, den das Backend über alle Mieterabrechnungen
 * meldet (`fristampel`: keine/info/gruen/gelb/rot); davor, und in der Liste (dort liefert das Backend keine Ampel), die Restlaufzeit-Ampel nach
 * Fristende (N62). Tooltip: Text des Backends bzw. die gesetzliche Frist; bei storniert/ersetzt keine Ampel.
 */
export function BKFristAmpel({ abrechnung, heute }: {
  abrechnung: Pick<BKAbrechnung, 'status' | 'frist_bis' | 'versendet_am'> & { fristampel?: BKFristAmpelDaten }; heute?: string
}) {
  if (backendAmpelGilt(abrechnung)) return <BKFristAmpelBackend ampel={abrechnung.fristampel!} testid="bk-frist" />
  const a = fristAmpel(abrechnung, heute ?? heuteIso())
  if (a.stufe === 'keine') return <span className="text-xs text-gray-400" data-testid="bk-frist" data-stufe="keine">—</span>
  return (
    <span className={`inline-block rounded px-2 py-0.5 text-xs ${FRIST_KLASSE[a.stufe]}`} title={HINWEIS_FRIST} data-testid="bk-frist" data-stufe={a.stufe}>
      {a.text}
    </span>
  )
}

/** Ampel nach dem Zustand des Backends (`keine/info/gruen/gelb/rot`) mit Kurztext je Code; der ausführliche Text steht im Tooltip. */
export function BKFristAmpelBackend({ ampel, testid = 'bk-frist', mitText = false }: { ampel: BKFristAmpelDaten; testid?: string; mitText?: boolean }) {
  const a = fristAmpelAnzeige(ampel)
  return (
    <span className="inline-flex flex-col gap-0.5">
      <span className={`inline-block rounded px-2 py-0.5 text-xs ${FRIST_ZUSTAND_KLASSE[a.zustand]}`} title={`${a.text}\n${HINWEIS_FRIST}`}
        data-testid={testid} data-zustand={a.zustand} data-code={a.code}>
        {a.kurz}
      </span>
      {mitText && a.text && <span className="text-xs text-gray-500" data-testid={`${testid}-text`}>{a.text}</span>}
    </span>
  )
}

/** Fehler einer Aktion: Text (mit Zusatz je Code) und, falls vorhanden, die Hindernisliste des Backends. */
export function BKFehlerAnzeige({ fehler, kontext }: { fehler: BKFehler | null | undefined; kontext?: 'zugang' }) {
  if (!fehler) return null
  return (
    <div className="space-y-1" data-testid="bk-fehler">
      <FehlerText text={bkFehlerText(fehler, kontext)} />
      {fehler.hindernisse.length > 0 && (
        <ul className="list-disc pl-5 text-sm text-red-700" data-testid="bk-fehler-hindernisse">
          {fehler.hindernisse.map((h, i) => <li key={`${h.code}-${i}`}>{h.meldung}</li>)}
        </ul>
      )}
    </div>
  )
}

/** Grauer Kasten, solange das System das Verbuchen sperrt (`schalter.frei === false`). Entscheidend ist allein der Schalterstand des Backends. */
export function BKSchalterBanner({ schalter }: { schalter: BKSchalter }) {
  if (schalter.frei) return null
  return (
    <div className="rounded border border-gray-300 bg-gray-100 px-3 py-2 text-sm text-gray-700 space-y-0.5" data-testid="bk-verbuchen-gesperrt">
      <p className="font-medium">{HINWEIS_GESPERRT_TITEL}</p>
      {schalter.grund && <p>{schalter.grund}</p>}
      {!schalter.folgestellen_fertig && (
        <p className="text-xs">Technische Sperre bis zur ausdrücklichen Freigabe (Steuerberater/Anwalt, Test vor Prod).</p>
      )}
      {schalter.ust_noetig && !schalter.ust_aktiv && (
        <p className="text-xs">Steuerpflichtige Mieterabrechnungen: zusätzlich Freigabe MIET_BK_ABRECHNUNG_UST_AKTIV nötig.</p>
      )}
    </div>
  )
}

/** Button einer Aktion mit Freigabe: gesperrt trägt der Grund als Tooltip und daneben als Kleintext. */
export function BKAktionsButton({ freigabe, onClick, children, variant = 'secondary', laeuft = false, testid, zusatzGrund }: {
  freigabe: AktionsFreigabe; onClick: () => void; children: ReactNode; variant?: 'primary' | 'secondary' | 'danger'; laeuft?: boolean
  testid?: string; zusatzGrund?: string | null
}) {
  const grund = !freigabe.erlaubt ? freigabe.grund : (zusatzGrund ?? undefined)
  const gesperrt = !freigabe.erlaubt || !!zusatzGrund || laeuft
  return (
    <span className="inline-flex items-center gap-2">
      <Button type="button" size="sm" variant={variant} onClick={onClick} disabled={gesperrt} title={grund} data-testid={testid}>{children}</Button>
      {grund && !laeuft && <span className="text-xs text-gray-500" data-testid={testid ? `${testid}-grund` : undefined}>{grund}</span>}
    </span>
  )
}

/** „Weiter“ zum nächsten Schritt des Wizards. */
export function BKWeiter({ von, onWaehle }: { von: Schritt; onWaehle: (s: Schritt) => void }) {
  const i = SCHRITTE.findIndex(s => s.id === von)
  const naechster = SCHRITTE[i + 1]
  if (!naechster) return null
  return (
    <div className="flex justify-end">
      <Button type="button" variant="secondary" onClick={() => onWaehle(naechster.id)} data-testid="bk-weiter">Weiter: {naechster.label}</Button>
    </div>
  )
}
