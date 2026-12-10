import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mietMahnwesenApi, type MietMahnung } from '../../api/mietMahnwesen'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import type { Mahnsperre, PersonenkontoSaldo } from '../../types'

const EUR = (v: string | number | null | undefined) =>
  Number(v ?? 0).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })

/** ISO-Datum/Zeitstempel -> "TT.MM.JJJJ" (ohne Zeitzonen-Effekte). */
const DATUM = (s: string | null | undefined) => {
  if (!s) return '—'
  const [j, m, t] = s.slice(0, 10).split('-')
  return j && m && t ? `${t}.${m}.${j}` : s
}

function heuteIso(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const inputCls = 'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
const labelCls = 'block text-xs font-medium text-gray-600 mb-1'

export const MAHNUNG_STORNO_HINWEIS =
  'Mahngebühr und Verzugszinsen dieser Mahnung werden storniert (Gegenbuchung); es wird nichts gelöscht. ' +
  'Ein bereits versandtes Schreiben bleibt bestehen – dann ist ein Korrekturschreiben nötig.'

export function gesamtforderung(m: Pick<MietMahnung, 'offene_posten_summe' | 'gebuehr' | 'zinsen'>): number {
  return Number(m.offene_posten_summe) + Number(m.gebuehr) + Number(m.zinsen)
}

/** Aktive Sperre: nicht aufgehoben und `gesperrt_bis` nicht vor heute. */
export function istSperreAktiv(s: Mahnsperre, heute: string = heuteIso()): boolean {
  return !s.aufgehoben_am && s.gesperrt_bis >= heute
}

function MahnungStornoDialog({ mahnung, onClose }: { mahnung: MietMahnung; onClose: () => void }) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)

  const mut = useMutation({
    mutationFn: () => mietMahnwesenApi.mahnungStornieren(mahnung.id, grund.trim()),
    onSuccess: () => {
      for (const key of ['mahnungen', 'kontoauszug', 'personenkonten-saldo', 'miet-sollstellungen', 'miet-offene-posten']) {
        qc.invalidateQueries({ queryKey: [key] })
      }
      onClose()
    },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Mahnung konnte nicht storniert werden.')),
  })

  return (
    <DialogRahmen
      titel="Mahnung stornieren"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button
            variant="danger" disabled={grund.trim().length === 0 || mut.isPending}
            onClick={() => { setFehler(null); mut.mutate() }}
          >
            {mut.isPending ? 'Storniere…' : 'Mahnung stornieren'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-600">
        {mahnung.mahnstufe}. Mahnung vom {DATUM(mahnung.mahndatum)} – Gesamtforderung{' '}
        <span className="tabular-nums font-semibold">{EUR(gesamtforderung(mahnung))}</span>
      </p>
      <p className="text-xs text-gray-500">{MAHNUNG_STORNO_HINWEIS}</p>
      <div>
        <label htmlFor="mahn-storno-grund" className={labelCls}>Begründung (Pflichtfeld)</label>
        <textarea
          id="mahn-storno-grund" rows={3} className={inputCls}
          value={grund} onChange={e => setGrund(e.target.value)}
        />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

function MahnsperreDialog({ personenkontoId, onClose }: { personenkontoId: string; onClose: () => void }) {
  const qc = useQueryClient()
  const [bis, setBis] = useState('')
  const [grund, setGrund] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)

  const mut = useMutation({
    mutationFn: () => mietMahnwesenApi.mahnsperreSetzen({ personenkonto: personenkontoId, gesperrt_bis: bis, grund: grund.trim() }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['mahnsperren'] })
      onClose()
    },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Mahnsperre konnte nicht gesetzt werden.')),
  })

  return (
    <DialogRahmen
      titel="Mahnsperre setzen"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button disabled={!bis || grund.trim().length === 0 || mut.isPending} onClick={() => { setFehler(null); mut.mutate() }}>
            {mut.isPending ? 'Speichere…' : 'Mahnsperre setzen'}
          </Button>
        </>
      }
    >
      <p className="text-xs text-gray-500">Das Mieterkonto wird bis zum gewählten Datum (einschließlich) nicht gemahnt.</p>
      <div>
        <label htmlFor="sperre-bis" className={labelCls}>Gesperrt bis *</label>
        <input id="sperre-bis" type="date" className={inputCls} min={heuteIso()} value={bis} onChange={e => setBis(e.target.value)} />
      </div>
      <div>
        <label htmlFor="sperre-grund" className={labelCls}>Grund *</label>
        <input id="sperre-grund" type="text" className={inputCls} maxLength={255} value={grund} onChange={e => setGrund(e.target.value)} />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

/** Abschnitt „Mahnungen“ und „Mahnsperre“ im Kontoauszug eines Mieterkontos. */
export function MieterMahnhistorie({ konto }: { konto: PersonenkontoSaldo }) {
  const qc = useQueryClient()
  const [stornoZiel, setStornoZiel] = useState<MietMahnung | null>(null)
  const [sperreDialog, setSperreDialog] = useState(false)
  const [sperreFehler, setSperreFehler] = useState<string | null>(null)

  const mahnungenQuery = useQuery({
    queryKey: ['mahnungen', konto.id],
    queryFn: () => mietMahnwesenApi.mahnungen(konto.id),
    select: (liste: MietMahnung[]) =>
      [...liste].sort((a, b) => (b.mahndatum ?? '').localeCompare(a.mahndatum ?? '') || b.mahnstufe - a.mahnstufe),
  })
  const sperrenQuery = useQuery({
    queryKey: ['mahnsperren', konto.id],
    queryFn: () => mietMahnwesenApi.mahnsperren(konto.id),
  })

  const aufheben = useMutation({
    mutationFn: (id: string) => mietMahnwesenApi.mahnsperreAufheben(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['mahnsperren'] }),
    onError: (e: unknown) => setSperreFehler(apiFehler(e, 'Mahnsperre konnte nicht aufgehoben werden.')),
  })

  const mahnungen = mahnungenQuery.data ?? []
  const aktiveSperren = (sperrenQuery.data ?? []).filter(s => istSperreAktiv(s))

  return (
    <div className="bg-white rounded-lg border p-5 mb-4 space-y-4" aria-label="Mahnwesen am Mieterkonto">
      <section>
        <div className="flex items-center justify-between mb-2">
          <h3 className="font-semibold text-gray-800">Mahnungen</h3>
        </div>
        {mahnungenQuery.isError && (
          <FehlerText text={apiFehler(mahnungenQuery.error, 'Mahnungen konnten nicht geladen werden.')} />
        )}
        {mahnungenQuery.isLoading ? (
          <div className="text-sm text-gray-500">Lade Mahnungen…</div>
        ) : mahnungen.length === 0 ? (
          <div className="text-sm text-gray-400">Noch keine Mahnungen.</div>
        ) : (
          <div className="border rounded overflow-x-auto">
            <table className="w-full text-sm" aria-label="Mahnungen">
              <thead className="bg-gray-50 border-b">
                <tr>
                  <th className="text-left px-3 py-2 text-gray-600 font-medium">Datum</th>
                  <th className="text-left px-3 py-2 text-gray-600 font-medium">Stufe</th>
                  <th className="text-right px-3 py-2 text-gray-600 font-medium">Gesamtforderung</th>
                  <th className="text-right px-3 py-2 text-gray-600 font-medium">Gebühr</th>
                  <th className="text-right px-3 py-2 text-gray-600 font-medium">Zinsen</th>
                  <th className="text-left px-3 py-2 text-gray-600 font-medium">Status</th>
                  <th className="text-left px-3 py-2 text-gray-600 font-medium">Aktion</th>
                </tr>
              </thead>
              <tbody>
                {mahnungen.map(m => {
                  const storniert = !!m.storniert_am
                  return (
                    <tr key={m.id} className={`border-t ${storniert ? 'text-gray-400 bg-gray-50/60' : ''}`}>
                      <td className="px-3 py-2 whitespace-nowrap">{DATUM(m.mahndatum)}</td>
                      <td className="px-3 py-2">{m.mahnstufe}. Mahnung</td>
                      <td className="px-3 py-2 text-right tabular-nums">{EUR(gesamtforderung(m))}</td>
                      <td className="px-3 py-2 text-right tabular-nums">{EUR(m.gebuehr)}</td>
                      <td className="px-3 py-2 text-right tabular-nums">{EUR(m.zinsen)}</td>
                      <td className="px-3 py-2">
                        {storniert ? (
                          <span
                            className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-amber-100 text-amber-700"
                            title={m.storniert_grund || 'Storniert'}
                          >
                            storniert {DATUM(m.storniert_am)}
                          </span>
                        ) : m.versandt_am ? (
                          <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-green-100 text-green-700">
                            versandt {DATUM(m.versandt_am)}
                          </span>
                        ) : (
                          <span className="text-xs text-gray-500">aktiv</span>
                        )}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">
                        {!storniert && (
                          <button
                            type="button" className="text-xs text-red-600 hover:underline"
                            onClick={() => setStornoZiel(m)}
                          >
                            Mahnung stornieren
                          </button>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section>
        <h3 className="font-semibold text-gray-800 mb-2">Mahnsperre</h3>
        {aktiveSperren.length === 0 ? (
          <div className="flex items-center gap-3 text-sm text-gray-500">
            <span>Keine aktive Mahnsperre.</span>
            <Button variant="secondary" size="sm" onClick={() => { setSperreFehler(null); setSperreDialog(true) }}>
              Mahnsperre setzen
            </Button>
          </div>
        ) : (
          <ul className="space-y-1">
            {aktiveSperren.map(s => (
              <li key={s.id} className="flex items-center gap-3 text-sm">
                <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-amber-100 text-amber-800">
                  Mahnsperre bis {DATUM(s.gesperrt_bis)}
                </span>
                <span className="text-gray-600">{s.grund}</span>
                <button
                  type="button" className="text-xs text-blue-600 hover:underline disabled:opacity-50"
                  disabled={aufheben.isPending}
                  onClick={() => { setSperreFehler(null); aufheben.mutate(s.id) }}
                >
                  Mahnsperre aufheben
                </button>
              </li>
            ))}
          </ul>
        )}
        {sperreFehler && <FehlerText text={sperreFehler} />}
      </section>

      {stornoZiel && <MahnungStornoDialog mahnung={stornoZiel} onClose={() => setStornoZiel(null)} />}
      {sperreDialog && <MahnsperreDialog personenkontoId={konto.id} onClose={() => setSperreDialog(false)} />}
    </div>
  )
}
