import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mietMahnwesenApi } from '../../api/mietMahnwesen'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import type { Basiszinssatz } from '../../types'

/** Platzhalter für das Quellenfeld – kein Zinswert, nur der Wortlaut des Nachweises. */
export const BASISZINS_QUELLE_BEISPIEL = 'Deutsche Bundesbank, Bekanntmachung § 247 BGB vom …'
export const BASISZINS_HINWEIS =
  'Der Basiszinssatz wird von der Deutschen Bundesbank zum 01.01. und 01.07. bekannt gegeben (§ 247 BGB). ' +
  'Die Werte werden hier gepflegt und nicht vom System vorbelegt; Quelle ist Pflicht. ' +
  'Ohne Satz für ein Halbjahr meldet der Mahnlauf einen Fehler.'

const DATUM = (s: string) => {
  const [j, m, t] = s.slice(0, 10).split('-')
  return j && m && t ? `${t}.${m}.${j}` : s
}
const PROZENT = (v: string | number) =>
  `${Number(v).toLocaleString('de-DE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} %`

function heuteIso(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

/** 01.01. bzw. 01.07. des Halbjahres, in dem `iso` liegt. */
export function halbjahresbeginn(iso: string): string {
  const jahr = iso.slice(0, 4)
  const monat = Number(iso.slice(5, 7))
  return `${jahr}-${monat <= 6 ? '01' : '07'}-01`
}

function naechstesHalbjahr(beginn: string): string {
  const jahr = Number(beginn.slice(0, 4))
  return beginn.slice(5, 7) === '01' ? `${jahr}-07-01` : `${jahr + 1}-01-01`
}

/**
 * Halbjahresbeginne (01.01./01.07.) ohne gepflegten Satz: vom ältesten gepflegten Halbjahr bis einschließlich
 * des laufenden. Ohne jeden Eintrag ist nur das laufende Halbjahr „fehlend“.
 */
export function fehlendeHalbjahre(saetze: Array<Pick<Basiszinssatz, 'gueltig_ab'>>, heute: string = heuteIso()): string[] {
  const aktuell = halbjahresbeginn(heute)
  const vorhanden = new Set(saetze.map(s => s.gueltig_ab.slice(0, 10)))
  const aeltester = saetze.map(s => s.gueltig_ab.slice(0, 10)).sort()[0]
  let h = aeltester && aeltester <= aktuell ? halbjahresbeginn(aeltester) : aktuell
  const fehlend: string[] = []
  while (h <= aktuell) {
    if (!vorhanden.has(h)) fehlend.push(h)
    h = naechstesHalbjahr(h)
  }
  return fehlend
}

/** "-0,88" / "0.5" -> "-0.88" / "0.5"; null bei ungültiger Eingabe. */
export function satzAlsString(eingabe: string): string | null {
  const t = eingabe.trim().replace(/\s/g, '').replace(',', '.')
  return /^-?\d{1,3}(\.\d{1,2})?$/.test(t) ? t : null
}

const inputCls = 'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
const labelCls = 'block text-xs font-medium text-gray-600 mb-1'
const th = 'text-left px-3 py-2 text-gray-600 font-medium whitespace-nowrap'

function BasiszinsDialog({ satz, onClose }: { satz: Basiszinssatz | null; onClose: () => void }) {
  const qc = useQueryClient()
  const [gueltigAb, setGueltigAb] = useState(satz?.gueltig_ab ?? '')
  const [wert, setWert] = useState(satz ? String(satz.satz).replace('.', ',') : '')
  const [quelle, setQuelle] = useState(satz?.quelle ?? '')
  const [fehler, setFehler] = useState<string | null>(null)

  const satzString = satzAlsString(wert)
  const kannSpeichern = !!gueltigAb && satzString !== null && quelle.trim().length > 0

  const mut = useMutation({
    mutationFn: () => {
      const daten = { gueltig_ab: gueltigAb, satz: satzString!, quelle: quelle.trim() }
      return satz ? mietMahnwesenApi.basiszinssatzAendern(satz.id, daten) : mietMahnwesenApi.basiszinssatzAnlegen(daten)
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['basiszinssaetze'] })
      onClose()
    },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Basiszinssatz konnte nicht gespeichert werden.')),
  })

  function submit() {
    setFehler(null)
    if (!gueltigAb) { setFehler('Bitte das Datum „gültig ab“ angeben.'); return }
    if (satzString === null) { setFehler('Bitte einen gültigen Satz in Prozent eingeben (z. B. 2,27 oder -0,88).'); return }
    if (!quelle.trim()) { setFehler('Die Quelle ist Pflicht.'); return }
    mut.mutate()
  }

  return (
    <DialogRahmen
      titel={satz ? 'Basiszinssatz bearbeiten' : 'Basiszinssatz anlegen'}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button disabled={!kannSpeichern || mut.isPending} onClick={submit}>
            {mut.isPending ? 'Speichere…' : 'Speichern'}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label htmlFor="bz-ab" className={labelCls}>Gültig ab (01.01. / 01.07.) *</label>
          <input id="bz-ab" type="date" className={inputCls} value={gueltigAb} onChange={e => setGueltigAb(e.target.value)} />
        </div>
        <div>
          <label htmlFor="bz-satz" className={labelCls}>Satz (Prozent) *</label>
          <input
            id="bz-satz" type="text" inputMode="decimal" className={inputCls}
            value={wert} onChange={e => setWert(e.target.value)}
          />
        </div>
      </div>
      <div>
        <label htmlFor="bz-quelle" className={labelCls}>Quelle (Pflicht) *</label>
        <input
          id="bz-quelle" type="text" className={inputCls} maxLength={255}
          placeholder={BASISZINS_QUELLE_BEISPIEL} value={quelle} onChange={e => setQuelle(e.target.value)}
        />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

export function Basiszinssaetze() {
  const [dialog, setDialog] = useState<{ satz: Basiszinssatz | null } | null>(null)
  const query = useQuery({
    queryKey: ['basiszinssaetze'],
    queryFn: () => mietMahnwesenApi.basiszinssaetze(),
  })
  const saetze = [...(query.data ?? [])].sort((a, b) => b.gueltig_ab.localeCompare(a.gueltig_ab))
  const fehlend = query.data ? fehlendeHalbjahre(query.data) : []
  const aktuellesHalbjahr = halbjahresbeginn(heuteIso())

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-bold text-gray-900">Basiszinssätze</h1>
        <Button size="sm" onClick={() => setDialog({ satz: null })}>Basiszinssatz anlegen</Button>
      </div>

      <div className="bg-blue-50 border border-blue-200 rounded px-4 py-3 text-sm text-blue-900">{BASISZINS_HINWEIS}</div>

      {fehlend.length > 0 && (
        <div role="alert" className="bg-red-50 border border-red-300 rounded px-4 py-3 text-sm text-red-800">
          {fehlend.includes(aktuellesHalbjahr)
            ? `Für das laufende Halbjahr (ab ${DATUM(aktuellesHalbjahr)}) ist kein Basiszinssatz gepflegt. `
            : ''}
          Es fehlt der Satz für: {fehlend.map(DATUM).join(', ')}.
          {' '}Verzugszinsen können für diese Zeiträume nicht berechnet werden (der Mahnlauf meldet einen Fehler).
        </div>
      )}

      {query.isError && <FehlerText text={apiFehler(query.error, 'Basiszinssätze konnten nicht geladen werden.')} />}

      {query.isLoading ? (
        <div className="text-sm text-gray-500">Lade Basiszinssätze…</div>
      ) : (
        <div className="border rounded-lg bg-white overflow-x-auto">
          <table className="w-full text-sm" aria-label="Basiszinssätze">
            <thead className="bg-gray-50 border-b">
              <tr>
                <th className={th}>Gültig ab</th>
                <th className="text-right px-3 py-2 text-gray-600 font-medium">Satz</th>
                <th className={th}>Quelle</th>
                <th className={th}></th>
              </tr>
            </thead>
            <tbody>
              {saetze.length === 0 ? (
                <tr><td colSpan={4} className="text-center py-8 text-gray-400">Keine Basiszinssätze gepflegt</td></tr>
              ) : saetze.map(s => {
                const ungewoehnlich = !/-(01|07)-01$/.test(s.gueltig_ab.slice(0, 10))
                return (
                  <tr key={s.id} className="border-t">
                    <td className="px-3 py-2 whitespace-nowrap">
                      {DATUM(s.gueltig_ab)}
                      {ungewoehnlich && (
                        <span className="ml-2 text-[10px] px-1.5 py-0.5 rounded bg-amber-100 text-amber-800" title="Basiszinssätze gelten ab 01.01. bzw. 01.07.">
                          kein Halbjahresbeginn
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">{PROZENT(s.satz)}</td>
                    <td className="px-3 py-2">
                      {s.quelle ? s.quelle : <span className="text-red-600 text-xs">Quelle fehlt</span>}
                    </td>
                    <td className="px-3 py-2">
                      <button type="button" className="text-xs text-blue-600 hover:underline" onClick={() => setDialog({ satz: s })}>
                        Bearbeiten
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {dialog && <BasiszinsDialog satz={dialog.satz} onClose={() => setDialog(null)} />}
    </div>
  )
}
