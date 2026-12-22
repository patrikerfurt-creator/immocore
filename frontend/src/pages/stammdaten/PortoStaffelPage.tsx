import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  portoStaffelKopieren, portoStaffelLaden, portoStufeAnlegen, portoStufeLoeschen, PortoStufe, PortoStufeNeu,
} from '../../api/portal'
import { Button } from '../../components/ui/Button'

/** Euro-Eingabe („1,85“ oder „1.85“) in Cent; null bei ungültiger Eingabe. */
export function euroZuCent(eingabe: string): number | null {
  const t = eingabe.trim().replace(/\s/g, '').replace(',', '.')
  if (!/^\d+(\.\d{1,2})?$/.test(t)) return null
  return Math.round(parseFloat(t) * 100)
}

function euro(cent: number): string {
  return (cent / 100).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })
}

function fehlertext(fehler: unknown, ersatz: string): string {
  const data = (fehler as { response?: { data?: Record<string, unknown> } })?.response?.data
  if (!data) return ersatz
  if (typeof data.detail === 'string') return data.detail
  const erstes = Object.values(data)[0]
  if (Array.isArray(erstes) && typeof erstes[0] === 'string') return erstes[0]
  if (typeof erstes === 'string') return erstes
  return ersatz
}

function datum(iso: string): string {
  const [j, m, t] = iso.split('-')
  return `${t}.${m}.${j}`
}

export function PortoStaffelPage() {
  const qc = useQueryClient()
  const { data = [], isLoading, isError } = useQuery({ queryKey: ['porto-staffel'], queryFn: portoStaffelLaden })
  const [fehler, setFehler] = useState<string | null>(null)
  const [neu, setNeu] = useState({ bezeichnung: '', bis_blatt: '', preis: '', gueltig_ab: '' })
  const [kopieAb, setKopieAb] = useState('')
  const [kopieVon, setKopieVon] = useState('')

  const aktualisieren = () => qc.invalidateQueries({ queryKey: ['porto-staffel'] })

  const anlegen = useMutation({
    mutationFn: (w: PortoStufeNeu) => portoStufeAnlegen(w),
    onSuccess: () => { setFehler(null); setNeu({ ...neu, bezeichnung: '', bis_blatt: '', preis: '' }); aktualisieren() },
    onError: e => setFehler(fehlertext(e, 'Stufe konnte nicht angelegt werden.')),
  })
  const loeschen = useMutation({
    mutationFn: (id: string) => portoStufeLoeschen(id),
    onSuccess: () => { setFehler(null); aktualisieren() },
    onError: e => setFehler(fehlertext(e, 'Stufe konnte nicht gelöscht werden.')),
  })
  const kopieren = useMutation({
    mutationFn: () => portoStaffelKopieren(kopieAb, kopieVon || undefined),
    onSuccess: () => { setFehler(null); setKopieAb(''); aktualisieren() },
    onError: e => setFehler(fehlertext(e, 'Liste konnte nicht kopiert werden.')),
  })

  function stufeAnlegen() {
    const cent = euroZuCent(neu.preis)
    const blatt = parseInt(neu.bis_blatt, 10)
    if (!neu.bezeichnung.trim() || !neu.gueltig_ab || !(blatt >= 1) || cent === null) {
      setFehler('Bitte Bezeichnung, Gültig ab, „bis Blatt“ (mindestens 1) und einen gültigen Preis in Euro angeben.')
      return
    }
    anlegen.mutate({ bezeichnung: neu.bezeichnung.trim(), bis_blatt: blatt, preis_cent: cent, gueltig_ab: neu.gueltig_ab })
  }

  // Gruppierung je Gültig-ab, neueste Liste zuerst; innerhalb nach Blattzahl.
  const gruppen = new Map<string, PortoStufe[]>()
  for (const s of data) gruppen.set(s.gueltig_ab, [...(gruppen.get(s.gueltig_ab) ?? []), s])
  const daten = [...gruppen.keys()].sort().reverse()

  const feld = 'rounded border border-gray-300 px-2 py-1.5 text-sm'
  return (
    <div className="max-w-3xl space-y-5">
      <h1 className="text-xl font-semibold text-gray-800">Porto-Staffel</h1>
      <p className="text-sm text-gray-600">
        Preise für die Postkopie über E-Post, gestaffelt nach Blattzahl. Eine Preisänderung wird als neue
        Liste mit eigenem Datum „gültig ab“ angelegt und gilt nur für neue Postkopien; bereits berechnete
        Zustellungen bleiben unverändert.
      </p>

      {isLoading && <p className="text-sm text-gray-400">Wird geladen…</p>}
      {isError && <p className="text-sm text-red-600">Die Porto-Staffel konnte nicht geladen werden.</p>}
      {fehler && <p role="alert" className="text-sm text-red-600">{fehler}</p>}

      {daten.map(d => (
        <section key={d} className="rounded-lg border border-gray-200 p-4">
          <h2 className="text-sm font-semibold text-gray-700 mb-2">Gültig ab {datum(d)}</h2>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-gray-500">
                <th className="py-1">Bezeichnung</th><th>Bis Blatt</th><th>Preis</th><th />
              </tr>
            </thead>
            <tbody>
              {(gruppen.get(d) ?? []).sort((a, b) => a.bis_blatt - b.bis_blatt).map(s => (
                <tr key={s.id} className="border-t border-gray-100">
                  <td className="py-1.5">{s.bezeichnung}</td>
                  <td>{s.bis_blatt}</td>
                  <td>{euro(s.preis_cent)}</td>
                  <td className="text-right">
                    {s.benutzt ? (
                      <span className="text-xs text-gray-400">in Verwendung</span>
                    ) : (
                      <Button
                        variant="ghost" size="sm" aria-label={`${s.bezeichnung} löschen`}
                        disabled={loeschen.isPending} onClick={() => loeschen.mutate(s.id)}
                      >
                        Löschen
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ))}
      {!isLoading && data.length === 0 && <p className="text-sm text-gray-500">Noch keine Porto-Staffel hinterlegt.</p>}

      <section className="rounded-lg border border-gray-200 p-4 space-y-2">
        <h2 className="text-sm font-semibold text-gray-700">Stufe anlegen</h2>
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-xs text-gray-600">Bezeichnung
            <input className={`${feld} block`} value={neu.bezeichnung}
              onChange={e => setNeu({ ...neu, bezeichnung: e.target.value })} />
          </label>
          <label className="text-xs text-gray-600">Bis Blatt
            <input className={`${feld} block w-24`} inputMode="numeric" value={neu.bis_blatt}
              onChange={e => setNeu({ ...neu, bis_blatt: e.target.value })} />
          </label>
          <label className="text-xs text-gray-600">Preis (€)
            <input className={`${feld} block w-24`} inputMode="decimal" value={neu.preis}
              onChange={e => setNeu({ ...neu, preis: e.target.value })} />
          </label>
          <label className="text-xs text-gray-600">Gültig ab
            <input type="date" className={`${feld} block`} value={neu.gueltig_ab}
              onChange={e => setNeu({ ...neu, gueltig_ab: e.target.value })} />
          </label>
          <Button size="sm" disabled={anlegen.isPending} onClick={stufeAnlegen}>Stufe anlegen</Button>
        </div>
      </section>

      <section className="rounded-lg border border-gray-200 p-4 space-y-2">
        <h2 className="text-sm font-semibold text-gray-700">Liste kopieren ab Datum</h2>
        <p className="text-xs text-gray-500">
          Übernimmt die Stufen einer bestehenden Liste (ohne Angabe: die jüngste) mit neuem Datum, um
          anschließend einzelne Preise anzupassen.
        </p>
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-xs text-gray-600">Von Liste
            <select className={`${feld} block`} value={kopieVon} onChange={e => setKopieVon(e.target.value)}>
              <option value="">Jüngste Liste</option>
              {daten.map(d => <option key={d} value={d}>{datum(d)}</option>)}
            </select>
          </label>
          <label className="text-xs text-gray-600">Neu gültig ab
            <input type="date" aria-label="Neu gültig ab" className={`${feld} block`} value={kopieAb}
              onChange={e => setKopieAb(e.target.value)} />
          </label>
          <Button size="sm" variant="secondary" disabled={!kopieAb || kopieren.isPending}
            onClick={() => kopieren.mutate()}>
            Liste kopieren
          </Button>
        </div>
      </section>
    </div>
  )
}
