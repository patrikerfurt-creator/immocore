import type { ReactNode } from 'react'
import type { AxiosError } from 'axios'
import { datumDe } from './ustVoranmeldungHilfen'

/** Gemeinsame Darstellungsbausteine der Seite „Vorsteuer-Aufteilung“ (Stufe 5c-5b). */

export const inputCls = 'text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
export const labelCls = 'block text-xs font-medium text-gray-600 mb-1'
export const th = 'text-left px-2 py-1.5 text-gray-600 font-medium whitespace-nowrap'
export const thR = 'text-right px-2 py-1.5 text-gray-600 font-medium whitespace-nowrap'

export function statusVon(e: unknown): number | undefined {
  return (e as AxiosError | undefined)?.response?.status
}

/** Blockierende Hindernisse (rot, Klartext des Backends unverändert). */
export function HindernisBox({ titel, hindernisse, testid }: { titel: string; hindernisse: string[]; testid: string }) {
  if (hindernisse.length === 0) return null
  return (
    <div className="bg-red-50 border border-red-200 rounded px-3 py-2 text-sm text-red-800" data-testid={testid}>
      <p className="font-semibold">{titel}</p>
      <ul className="list-disc ml-5 text-xs space-y-0.5">
        {hindernisse.map(h => <li key={h}>{h}</li>)}
      </ul>
    </div>
  )
}

/** Nicht blockierende Hinweise (gelb). */
export function HinweisBox({ titel, hinweise, testid }: { titel: string; hinweise: string[]; testid: string }) {
  if (hinweise.length === 0) return null
  return (
    <div className="bg-amber-50 border border-amber-300 rounded px-3 py-2 text-sm text-amber-900" data-testid={testid}>
      <p className="font-semibold">{titel}</p>
      <ul className="list-disc ml-5 text-xs space-y-0.5">
        {hinweise.map(h => <li key={h}>{h}</li>)}
      </ul>
    </div>
  )
}

export function Erfolg({ children, testid }: { children: ReactNode; testid?: string }) {
  return (
    <div role="status" data-testid={testid} className="text-sm text-green-800 bg-green-50 border border-green-200 rounded px-3 py-2">
      {children}
    </div>
  )
}

export function Info({ children, testid }: { children: ReactNode; testid?: string }) {
  return (
    <p role="status" data-testid={testid} className="text-sm text-amber-800 bg-amber-50 border border-amber-300 rounded px-3 py-2 whitespace-pre-line">
      {children}
    </p>
  )
}

/** „von Name am TT.MM.JJJJ“ (Name optional). */
export function vonAm(name: string | null | undefined, zeit: string | null | undefined): string {
  return `${name ? `von ${name} ` : ''}am ${datumDe(zeit)}`
}
