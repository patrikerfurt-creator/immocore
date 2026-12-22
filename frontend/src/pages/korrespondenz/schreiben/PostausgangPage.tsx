import { useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { korrespondenzFehlerText, schreibenApi, serienlaeufeApi } from '../../../api/korrespondenz'
import { mitarbeiterApi } from '../../../api/mitarbeiter'
import { objekteApi } from '../../../api/objekte'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { ZustellKanalBadge } from '../../../components/ZustellKanalBadge'
import type { Schreiben, SchreibenListeParams, ZustellKanal } from '../../../types'
import { ANLASS_LABEL, ANLASS_OPTIONEN, SCHREIBEN_KANAL_LABEL, ZUSTELL_KANAL_LABEL } from '../konstanten'
import {
  ANZEIGE_STATUS_BADGE, ANZEIGE_STATUS_LABEL, POSTAUSGANG_ANSICHTEN, anzeigeStatus, datumZeit,
} from './schreibenKonstanten'

const feld = 'border border-gray-300 rounded px-2 py-1.5 text-sm'
const POLL_MS = 3000
const KANAL_REIHENFOLGE: ZustellKanal[] = ['portal', 'email', 'epost']

/** Postausgang (Spec 7.2): Schreiben zur Prüfung, nicht erzeugbare und fehlgeschlagene Sendungen. */
export function PostausgangPage() {
  const [params] = useSearchParams()
  const serienlauf = params.get('serienlauf') ?? ''
  const [ansicht, setAnsicht] = useState(params.get('status') ?? '')
  const [objekt, setObjekt] = useState('')
  const [anlass, setAnlass] = useState('')
  const [betreuer, setBetreuer] = useState('')

  const { data: objekte } = useQuery({ queryKey: ['objekte-sidebar'], queryFn: objekteApi.list })
  const { data: mitarbeiter } = useQuery({ queryKey: ['mitarbeiter-liste'], queryFn: () => mitarbeiterApi.list() })

  const filter = useMemo<SchreibenListeParams>(() => ({
    ...(ansicht ? { status: ansicht } : {}),
    ...(objekt ? { objekt } : {}),
    ...(anlass ? { anlass } : {}),
    ...(betreuer ? { betreuer } : {}),
    ...(serienlauf ? { serienlauf } : {}),
  }), [ansicht, objekt, anlass, betreuer, serienlauf])

  const { data: schreiben, isLoading, error } = useQuery({
    queryKey: ['korrespondenz-schreiben', 'postausgang', filter],
    queryFn: () => schreibenApi.list(filter),
  })

  const zaehler = useMemo(() => {
    const z: Record<string, number> = {}
    for (const s of schreiben ?? []) z[anzeigeStatus(s)] = (z[anzeigeStatus(s)] ?? 0) + 1
    return z
  }, [schreiben])

  return (
    <div className="p-6 space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-semibold">Postausgang</h1>
        <div className="ml-auto flex gap-2">
          <Link to="/korrespondenz/druckstapel" className="text-sm text-primary-600 hover:underline">Zum Druckstapel</Link>
          <Link to="/korrespondenz/serienbrief" className="text-sm text-primary-600 hover:underline">Serienbrief</Link>
        </div>
      </div>

      <div className="flex flex-wrap items-end gap-3 bg-white border border-gray-200 rounded-lg p-3">
        <label className="text-sm">
          <span className="block text-gray-600 mb-1">Ansicht</span>
          <select className={feld} value={ansicht} onChange={e => setAnsicht(e.target.value)}>
            {POSTAUSGANG_ANSICHTEN.map(a => <option key={a.value} value={a.value}>{a.label}</option>)}
          </select>
        </label>
        <label className="text-sm">
          <span className="block text-gray-600 mb-1">Objekt</span>
          <select className={feld} value={objekt} onChange={e => setObjekt(e.target.value)}>
            <option value="">Alle</option>
            {(objekte ?? []).map(o => <option key={o.id} value={o.id}>{o.objektnummer} {o.bezeichnung}</option>)}
          </select>
        </label>
        <label className="text-sm">
          <span className="block text-gray-600 mb-1">Anlass</span>
          <select className={feld} value={anlass} onChange={e => setAnlass(e.target.value)}>
            <option value="">Alle</option>
            {ANLASS_OPTIONEN.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </label>
        <label className="text-sm">
          <span className="block text-gray-600 mb-1">Betreuer</span>
          <select className={feld} value={betreuer} onChange={e => setBetreuer(e.target.value)}>
            <option value="">Alle</option>
            {(mitarbeiter ?? []).filter(m => m.aktiv).map(m => (
              <option key={m.id} value={String(m.user_id)}>{m.vollname}</option>
            ))}
          </select>
        </label>
      </div>

      {serienlauf && <SerienlaufFreigabe serienlaufId={serienlauf} schreiben={schreiben ?? []} />}

      {isLoading && <p className="text-gray-400">Lade Postausgang…</p>}
      {error && <p role="alert" className="text-red-600">Postausgang konnte nicht geladen werden.</p>}

      {schreiben && (
        <>
          <p className="text-sm text-gray-600" aria-live="polite">
            {schreiben.length} Schreiben
            {Object.entries(zaehler).map(([status, n]) => (
              <span key={status}> · {n} {ANZEIGE_STATUS_LABEL[status as keyof typeof ANZEIGE_STATUS_LABEL] ?? status}</span>
            ))}
          </p>
          <div className="bg-white border border-gray-200 rounded-lg overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead className="bg-gray-50 text-left text-gray-600">
                <tr>
                  <th className="px-3 py-2">Nummer</th>
                  <th className="px-3 py-2">Empfänger</th>
                  <th className="px-3 py-2">Objekt / Einheit</th>
                  <th className="px-3 py-2">Anlass</th>
                  <th className="px-3 py-2">Betreff</th>
                  <th className="px-3 py-2">Zustellweg</th>
                  <th className="px-3 py-2">Status</th>
                  <th className="px-3 py-2">Erstellt</th>
                </tr>
              </thead>
              <tbody>
                {schreiben.length === 0 && (
                  <tr><td colSpan={8} className="px-3 py-6 text-center text-gray-400">Keine Schreiben im Postausgang.</td></tr>
                )}
                {schreiben.map(s => <PostausgangZeile key={s.id} s={s} />)}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  )
}

/**
 * Serienlauf-Sammelfreigabe im Postausgang (einziger Weg für Sonderumlage-Läufe):
 * Zustellweg-Übersicht, Freigabe aller Schreiben des Laufs und – danach – das E-Post-Paket.
 */
function SerienlaufFreigabe({ serienlaufId, schreiben }: { serienlaufId: string; schreiben: Schreiben[] }) {
  const qc = useQueryClient()
  const [fehler, setFehler] = useState<string | null>(null)
  const [epostFehler, setEpostFehler] = useState<string | null>(null)

  const { data: lauf } = useQuery({
    queryKey: ['korrespondenz-serienlauf', serienlaufId],
    queryFn: () => serienlaeufeApi.get(serienlaufId),
    refetchInterval: q => (q.state.data?.status === 'freigegeben' ? POLL_MS : false),
  })

  const freigeben = useMutation({
    mutationFn: () => serienlaeufeApi.freigeben(serienlaufId),
    onMutate: () => setFehler(null),
    onSuccess: neu => {
      qc.setQueryData(['korrespondenz-serienlauf', serienlaufId], neu)
      qc.invalidateQueries({ queryKey: ['korrespondenz-schreiben'] })
    },
    onError: async e => setFehler(await korrespondenzFehlerText(e, 'Freigabe nicht möglich.')),
  })

  async function epostHerunterladen() {
    setEpostFehler(null)
    try {
      const blob = await serienlaeufeApi.epostPaket(serienlaufId)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `epost-${serienlaufId.slice(0, 8)}.zip`
      a.click()
      URL.revokeObjectURL(url)
    } catch (e) {
      setEpostFehler(await korrespondenzFehlerText(e, 'E-Post-Paket konnte nicht geladen werden.'))
    }
  }

  // Aufteilung der Zustellwege aus den (bereits kapazitätsbasiert gesetzten) Schreiben des Laufs.
  const zusammenfassung = useMemo(() => {
    const z: Record<ZustellKanal, number> = { portal: 0, email: 0, epost: 0 }
    for (const s of schreiben) {
      if (s.kanal === 'portal' || s.kanal === 'email' || s.kanal === 'epost') z[s.kanal] += 1
    }
    return z
  }, [schreiben])

  if (!lauf) return null

  const offen = lauf.status === 'zur_pruefung'
  const inArbeit = lauf.status === 'freigegeben'
  const fertig = lauf.status === 'versendet' || lauf.status === 'teilweise_fehler'
  const freigebbar = schreiben.filter(s => anzeigeStatus(s) !== 'nicht_erzeugbar').length

  return (
    <section aria-label="Serienlauf-Freigabe" className="rounded-lg border border-primary-200 bg-primary-50/40 p-4 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="font-medium text-gray-800">Serienlauf {serienlaufId.slice(0, 8)}</h2>
        <Badge value={lauf.status} label={lauf.status_anzeige} />
        <div className="ml-auto flex flex-wrap gap-2 text-xs">
          {KANAL_REIHENFOLGE.map(k => (
            <span key={k} className="rounded-full bg-white px-3 py-1 font-medium text-gray-700 border border-gray-200">
              {zusammenfassung[k]} × {ZUSTELL_KANAL_LABEL[k]}
            </span>
          ))}
        </div>
      </div>

      {offen && (
        <div className="space-y-2">
          <p className="text-sm text-gray-700">
            Alle Schreiben dieses Laufs zusammen freigeben – jedes geht über seinen Zustellweg raus
            (Portal/E-Mail/E-Post), wie in der Spalte „Zustellweg“ angezeigt.
          </p>
          <Button type="button" disabled={!lauf.freigebbar || freigeben.isPending || freigebbar === 0}
            onClick={() => {
              if (window.confirm(`${freigebbar} Schreiben jetzt freigeben und versenden?`)) freigeben.mutate()
            }}>
            {freigeben.isPending ? 'Gebe frei…' : `Serienlauf freigeben (${freigebbar})`}
          </Button>
          {lauf.blocker.length > 0 && (
            <div role="alert" className="rounded border border-red-200 bg-red-50 p-2 text-sm text-red-700">
              <ul className="list-disc pl-5">{lauf.blocker.map(b => <li key={b}>{b}</li>)}</ul>
            </div>
          )}
        </div>
      )}

      {inArbeit && (
        <p role="status" className="rounded border border-blue-200 bg-blue-50 p-2 text-sm text-blue-800">
          Freigegeben – die Schreiben werden im Hintergrund versendet. Aktualisiert sich automatisch.
        </p>
      )}

      {fertig && (
        <div className="space-y-2">
          <p className={`text-sm ${lauf.status === 'versendet' ? 'text-green-700' : 'text-amber-700'}`}>
            {lauf.status === 'versendet'
              ? 'Verarbeitet – alle Schreiben sind zugestellt bzw. abgelegt.'
              : 'Verarbeitet – teilweise mit Fehlern. Offene Fälle stehen oben in der Liste.'}
          </p>
          {zusammenfassung.epost > 0 && (
            <div>
              <Button type="button" variant="secondary" onClick={epostHerunterladen}>
                E-Post-Paket herunterladen (ZIP)
              </Button>
              <p className="text-xs text-gray-500">PDFs der E-Post-Empfänger plus <code>versand.csv</code>.</p>
              {epostFehler && <p role="alert" className="text-sm text-red-600">{epostFehler}</p>}
            </div>
          )}
        </div>
      )}

      {fehler && <p role="alert" className="text-sm text-red-600">{fehler}</p>}
    </section>
  )
}

function PostausgangZeile({ s }: { s: Schreiben }) {
  const status = anzeigeStatus(s)
  return (
    <tr className={`border-t border-gray-100 align-top ${status === 'nicht_erzeugbar' ? 'bg-red-50' : 'hover:bg-gray-50'}`}>
      <td className="px-3 py-2 font-mono text-xs whitespace-nowrap">
        <Link to={`/korrespondenz/postausgang/${s.id}`} className="text-primary-600 hover:underline">{s.nummer}</Link>
      </td>
      <td className="px-3 py-2">{s.empfaenger?.name ?? '–'}</td>
      <td className="px-3 py-2">
        {s.objekt?.bezeichnung ?? '–'}{s.einheit ? ` · Einheit ${s.einheit.einheit_nr}` : ''}
      </td>
      <td className="px-3 py-2">{ANLASS_LABEL[s.vorlage.anlass] ?? s.vorlage.anlass}</td>
      <td className="px-3 py-2">
        {s.betreff || <span className="text-gray-400">–</span>}
        {(status === 'nicht_erzeugbar' || status === 'versand_fehlgeschlagen') && s.fehler && (
          <p className="mt-1 text-xs text-red-700" data-testid="ursache">Ursache: {s.fehler}</p>
        )}
      </td>
      <td className="px-3 py-2 whitespace-nowrap">
        {s.kanal === 'portal' ? <ZustellKanalBadge kanal={s.kanal} /> : (SCHREIBEN_KANAL_LABEL[s.kanal] ?? s.kanal)}{s.auch_brief && s.kanal !== 'brief' ? ' + Brief' : ''}
      </td>
      <td className="px-3 py-2 whitespace-nowrap">
        <Badge value={ANZEIGE_STATUS_BADGE[status]} label={ANZEIGE_STATUS_LABEL[status]} />
      </td>
      <td className="px-3 py-2 whitespace-nowrap text-gray-600">{datumZeit(s.erstellt_am)}</td>
    </tr>
  )
}
