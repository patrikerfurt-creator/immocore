import { useEffect, useId, useState, type ReactNode } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { mietvertraegeApi } from '../../api/mietvertraege'
import { Button } from '../../components/ui/Button'
import { KAUTION_GESPERRT_HINWEIS, KAUTION_WIZARD_HINWEIS } from './mietKautionFormular'
import {
  baueWarnungenPayload, fehlerTexte, leereStaffelzeile, sortiereStaffeln, verzichtAufMaximum,
  type MietvertragFelderWerte,
} from './mietvertragFormular'

const WARN_DEBOUNCE_MS = 400

const inputCls =
  'w-full rounded border border-gray-300 px-3 py-2 text-sm outline-none transition focus:border-primary-500 focus:ring-1 focus:ring-primary-500'
const inputFehlerCls = 'border-red-400'

interface Props {
  value: MietvertragFelderWerte
  onChange: (value: MietvertragFelderWerte) => void
  /** Objekt „mit Steuer"? Nur dann ist die USt-Option wählbar (Gate F2). */
  objektUmsatzsteuerPflichtig: boolean
  /** Fehlerobjekt einer 400-Antwort (Feld -> Text/Liste); nur die Schlüssel der Maske werden gezeigt. */
  fehler?: Record<string, unknown>
  /** Zusätzliche, bereits bekannte Warnungen (z. B. `warnungen` nach dem Speichern). */
  zusatzWarnungen?: string[]
  /** Vertragsende ist Pflicht (z. B. Status gekündigt/beendet). */
  endeErforderlich?: boolean
  /** Mietkaution angelegt: das Feld „Kaution“ ist ein Spiegel des Soll-Betrags und schreibgeschützt (Backend lehnt die Änderung ab). */
  kautionGesperrt?: boolean
}

function useVerzoegert<T>(wert: T, ms: number): T {
  const [verzoegert, setVerzoegert] = useState(wert)
  useEffect(() => {
    const t = setTimeout(() => setVerzoegert(wert), ms)
    return () => clearTimeout(t)
  }, [wert, ms])
  return verzoegert
}

function Abschnitt({ titel, children }: { titel: string; children: ReactNode }) {
  return (
    <fieldset className="space-y-3">
      <legend className="text-xs font-semibold text-gray-600 uppercase tracking-wide mb-1">{titel}</legend>
      {children}
    </fieldset>
  )
}

function FeldFehler({ wert }: { wert: unknown }) {
  const texte = fehlerTexte(wert)
  if (texte.length === 0) return null
  return (
    <ul role="alert" className="text-xs text-red-600 space-y-0.5">
      {texte.map((t, i) => <li key={i}>{t}</li>)}
    </ul>
  )
}

/**
 * Wiederverwendbare Vertragsfelder (Maske + Objektanlage-Wizard Schritt 8).
 * Rein gesteuert (value/onChange), speichert nichts. Warnungen kommen ausschließlich
 * vom Backend (POST /mietvertraege/warnungen/) und sind nie blockierend.
 */
export function MietvertragFelder({
  value, onChange, objektUmsatzsteuerPflichtig, fehler = {}, zusatzWarnungen = [], endeErforderlich = false, kautionGesperrt = false,
}: Props) {
  const basisId = useId()
  const id = (name: string) => `${basisId}-${name}`
  const set = (patch: Partial<MietvertragFelderWerte>) => onChange({ ...value, ...patch })

  // ── Live-Warnungen (debounced, Backend ist die einzige Quelle der Regeln) ──
  const warnPayload = useVerzoegert(baueWarnungenPayload(value), WARN_DEBOUNCE_MS)
  const warnKey = JSON.stringify(warnPayload)
  const { data: warnData } = useQuery({
    queryKey: ['mietvertrag-warnungen', warnKey],
    queryFn: () => mietvertraegeApi.warnungen(warnPayload!),
    enabled: warnPayload !== null,
    retry: false,
    staleTime: 30_000,
    placeholderData: keepPreviousData,
  })
  const live = warnPayload ? (warnData?.warnungen ?? []) : []
  const warnungen = [...zusatzWarnungen, ...live.filter(w => !zusatzWarnungen.includes(w))]

  // ── Staffeln ──
  const setStaffel = (key: string, patch: { gueltig_ab?: string; kaltmiete?: string }) =>
    set({ staffeln: value.staffeln.map(z => (z.key === key ? { ...z, ...patch } : z)) })
  const sortiereStaffelnJetzt = () => {
    const sortiert = sortiereStaffeln(value.staffeln)
    if (sortiert.some((z, i) => z !== value.staffeln[i])) set({ staffeln: sortiert })
  }

  const verzichtZiel = verzichtAufMaximum(value.vertragsabschluss, value.beginn)

  const cls = (feld: string) => `${inputCls} ${fehlerTexte(fehler[feld]).length ? inputFehlerCls : ''}`
  const Label = ({ name, children }: { name: string; children: ReactNode }) => (
    <label htmlFor={id(name)} className="block text-xs font-medium text-gray-600 mb-1">{children}</label>
  )

  return (
    <div className="space-y-5">
      {warnungen.length > 0 && (
        <div
          role="status"
          aria-label="Hinweise zum Mietvertrag"
          className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900"
        >
          <p className="font-semibold mb-1">Hinweise (nicht blockierend)</p>
          <ul className="list-disc pl-5 space-y-1">
            {warnungen.map((w, i) => <li key={i}>{w}</li>)}
          </ul>
        </div>
      )}

      <Abschnitt titel="Mietzeit">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div>
            <Label name="beginn">Beginn *</Label>
            <input id={id('beginn')} type="date" className={cls('beginn')} value={value.beginn}
              onChange={e => set({ beginn: e.target.value })} />
            <FeldFehler wert={fehler.beginn} />
          </div>
          <div>
            <Label name="ende">Ende{endeErforderlich ? ' *' : ''}</Label>
            <input id={id('ende')} type="date" className={cls('ende')} value={value.ende}
              onChange={e => set({ ende: e.target.value })} />
            <FeldFehler wert={fehler.ende} />
          </div>
          <div>
            <Label name="vertragsabschluss">Vertragsabschluss</Label>
            <input id={id('vertragsabschluss')} type="date" className={cls('vertragsabschluss')}
              value={value.vertragsabschluss}
              onChange={e => set({ vertragsabschluss: e.target.value })} />
            <FeldFehler wert={fehler.vertragsabschluss} />
          </div>
        </div>
      </Abschnitt>

      <Abschnitt titel="Miete">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div>
            <Label name="kaltmiete">Kaltmiete (Anfangsmiete) *</Label>
            <input id={id('kaltmiete')} type="text" inputMode="decimal" placeholder="0,00"
              className={`${cls('kaltmiete')} text-right`} value={value.kaltmiete}
              onChange={e => set({ kaltmiete: e.target.value })} />
            <FeldFehler wert={fehler.kaltmiete} />
          </div>
          <div>
            <Label name="nk">Nebenkosten-Vorauszahlung</Label>
            <input id={id('nk')} type="text" inputMode="decimal" placeholder="0,00"
              className={`${cls('nebenkosten_vorauszahlung')} text-right`}
              value={value.nebenkosten_vorauszahlung}
              onChange={e => set({ nebenkosten_vorauszahlung: e.target.value })} />
            <FeldFehler wert={fehler.nebenkosten_vorauszahlung} />
          </div>
          <div>
            <Label name="kaution">Kaution</Label>
            <input id={id('kaution')} type="text" inputMode="decimal" placeholder="0,00"
              className={`${cls('kaution')} text-right ${kautionGesperrt ? 'bg-gray-100 text-gray-500' : ''}`} value={value.kaution}
              readOnly={kautionGesperrt}
              onChange={e => set({ kaution: e.target.value })} />
            <FeldFehler wert={fehler.kaution} />
            <p className="text-xs text-gray-500 mt-1" data-testid="kaution-feld-hinweis">
              {kautionGesperrt ? KAUTION_GESPERRT_HINWEIS : KAUTION_WIZARD_HINWEIS}
            </p>
          </div>
        </div>
      </Abschnitt>

      <Abschnitt titel="Staffelmiete">
        <p className="text-xs text-gray-500">
          Die Kaltmiete oben ist die Anfangsmiete und gilt ab Beginn. Jede Zeile hier nennt die neue
          Kaltmiete (Betrag in Euro, kein Prozentwert) ab dem Stufendatum; das Datum muss nach dem
          Beginn liegen.
        </p>
        {value.staffeln.length > 0 && (
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-gray-500">
                <th className="font-medium pb-1 pr-2">Gültig ab</th>
                <th className="font-medium pb-1 pr-2">Neue Kaltmiete (€)</th>
                <th className="pb-1"><span className="sr-only">Aktion</span></th>
              </tr>
            </thead>
            <tbody>
              {value.staffeln.map((z, i) => (
                <tr key={z.key}>
                  <td className="pr-2 pb-2">
                    <input type="date" className={inputCls} aria-label={`Staffel ${i + 1} gültig ab`}
                      value={z.gueltig_ab}
                      onChange={e => setStaffel(z.key, { gueltig_ab: e.target.value })}
                      onBlur={sortiereStaffelnJetzt} />
                  </td>
                  <td className="pr-2 pb-2">
                    <input type="text" inputMode="decimal" placeholder="0,00"
                      className={`${inputCls} text-right`} aria-label={`Staffel ${i + 1} Kaltmiete`}
                      value={z.kaltmiete}
                      onChange={e => setStaffel(z.key, { kaltmiete: e.target.value })} />
                  </td>
                  <td className="pb-2 text-right">
                    <Button type="button" variant="ghost" size="sm"
                      aria-label={`Staffel ${i + 1} entfernen`}
                      onClick={() => set({ staffeln: value.staffeln.filter(s => s.key !== z.key) })}>
                      Entfernen
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <FeldFehler wert={fehler.staffeln} />
        <Button type="button" variant="secondary" size="sm"
          onClick={() => set({ staffeln: [...value.staffeln, leereStaffelzeile()] })}>
          Staffelstufe hinzufügen
        </Button>
      </Abschnitt>

      <Abschnitt titel="Kündigungsverzicht">
        <div className="flex flex-wrap items-end gap-3">
          <div>
            <Label name="verzicht">Kündigungsverzicht bis</Label>
            <input id={id('verzicht')} type="date" className={cls('kuendigungsverzicht_bis')}
              value={value.kuendigungsverzicht_bis}
              onChange={e => set({ kuendigungsverzicht_bis: e.target.value })} />
          </div>
          <Button type="button" variant="secondary" size="sm" disabled={!verzichtZiel}
            onClick={() => verzichtZiel && set({ kuendigungsverzicht_bis: verzichtZiel })}>
            Auf 4 Jahre setzen
          </Button>
        </div>
        <p className="text-xs text-gray-500">
          Höchstens 4 Jahre ab Vertragsabschluss bzw. Beginn. Bei Überschreitung erscheint eine
          Warnung; gespeichert werden kann trotzdem. Leer = kein Kündigungsverzicht.
        </p>
        <FeldFehler wert={fehler.kuendigungsverzicht_bis} />
      </Abschnitt>

      <Abschnitt titel="Umsatzsteuer">
        <label className="flex items-center gap-2 text-sm text-gray-800">
          <input type="checkbox" checked={value.umsatzsteuer_option}
            disabled={!objektUmsatzsteuerPflichtig}
            onChange={e => set({ umsatzsteuer_option: e.target.checked })} />
          Umsatzsteuer-Option (steuerpflichtig, § 9 UStG)
        </label>
        {!objektUmsatzsteuerPflichtig && (
          <p className="text-xs text-gray-500">
            Das Objekt ist „ohne Steuer“ geführt; die Option ist hier nicht wählbar.
          </p>
        )}
        <FeldFehler wert={fehler.umsatzsteuer_option} />
        {value.umsatzsteuer_option && (
          <div className="max-w-[10rem]">
            <Label name="ust">USt-Satz (%)</Label>
            <input id={id('ust')} type="text" inputMode="decimal"
              className={`${cls('ust_satz')} text-right`} value={value.ust_satz}
              onChange={e => set({ ust_satz: e.target.value })} />
            <FeldFehler wert={fehler.ust_satz} />
          </div>
        )}
      </Abschnitt>
    </div>
  )
}
