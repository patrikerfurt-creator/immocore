import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { useObjektStore } from '../../../stores/objekt'
import { objekteApi } from '../../../api/objekte'
import { apiFehler, sonderumlageApi, type SonderumlagePayload, type SonderumlageSimulation } from '../../../api/sonderumlage'
import { fmtEuro } from './SonderumlageListe'

interface RateForm { nr: number; faellig_am: string; anteil_prozent: string }

export function SonderumlageWizard() {
  const navigate = useNavigate()
  const objektId = useObjektStore(s => s.selectedId)

  const [schritt, setSchritt] = useState<1 | 2>(1)
  const [bezeichnung, setBezeichnung] = useState('')
  const [betrag, setBetrag] = useState('')
  const [vsId, setVsId] = useState('')
  const [wjId, setWjId] = useState('')
  const [raten, setRaten] = useState<RateForm[]>([{ nr: 1, faellig_am: '', anteil_prozent: '100' }])
  const [sim, setSim] = useState<SonderumlageSimulation | null>(null)
  const [fehler, setFehler] = useState('')

  const { data: schluessel = [] } = useQuery({
    queryKey: ['vs', objektId],
    queryFn: () => objekteApi.verteilerschluessel({ objekt: objektId as string }),
    enabled: !!objektId,
  })
  const { data: jahre = [] } = useQuery({
    queryKey: ['wj', objektId],
    queryFn: () => objekteApi.wirtschaftsjahre(objektId as string),
    enabled: !!objektId,
  })

  const summeProzent = raten.reduce((s, r) => s + (Number(r.anteil_prozent.replace(',', '.')) || 0), 0)
  const prozentOk = Math.abs(summeProzent - 100) < 0.005
  const ratenOk = raten.length > 0 && raten.every(r => r.faellig_am && r.anteil_prozent)
  const schritt1Ok = !!objektId && bezeichnung.trim() !== '' && Number(betrag) > 0 && !!vsId && !!wjId && prozentOk && ratenOk

  const payload = (): SonderumlagePayload => ({
    objekt_id: objektId as string,
    bezeichnung: bezeichnung.trim(),
    betrag_gesamt: betrag.replace(',', '.'),
    verteilerschluessel_id: vsId,
    wirtschaftsjahr_id: wjId,
    raten: raten.map(r => ({ nr: r.nr, faellig_am: r.faellig_am, anteil_prozent: r.anteil_prozent.replace(',', '.') })),
  })

  const simMut = useMutation({
    mutationFn: () => sonderumlageApi.simulieren(payload()),
    onSuccess: d => { setSim(d); setFehler(''); setSchritt(2) },
    onError: e => setFehler(apiFehler(e)),
  })
  const createMut = useMutation({
    mutationFn: () => sonderumlageApi.create(payload()),
    onSuccess: d => navigate(`/abrechnung-wp/sonderumlage/${d.id}`),
    onError: e => setFehler(apiFehler(e)),
  })

  const setRate = (i: number, patch: Partial<RateForm>) =>
    setRaten(rs => rs.map((r, idx) => (idx === i ? { ...r, ...patch } : r)))
  const addRate = () => setRaten(rs => [...rs, { nr: rs.length + 1, faellig_am: '', anteil_prozent: '' }])
  const removeRate = (i: number) =>
    setRaten(rs => rs.filter((_, idx) => idx !== i).map((r, idx) => ({ ...r, nr: idx + 1 })))

  const inp = 'border border-gray-300 rounded px-2 py-1 text-sm w-full'

  if (!objektId) {
    return <p className="text-sm text-gray-500">Bitte oben ein Objekt auswählen.</p>
  }

  return (
    <div className="space-y-4 max-w-3xl">
      <h1 className="text-xl font-semibold text-gray-800">Neue Sonderumlage</h1>
      <p className="text-sm text-gray-500">Schritt {schritt} von 2: {schritt === 1 ? 'Eckdaten und Raten' : 'Vorschau je Eigentümer'}</p>

      {fehler && <div className="text-sm bg-red-50 text-red-700 border border-red-200 rounded p-2">{fehler}</div>}

      {schritt === 1 && (
        <div className="bg-white rounded-lg border border-gray-200 p-4 space-y-3">
          <label className="block text-sm">Bezeichnung *
            <input className={inp} value={bezeichnung} onChange={e => setBezeichnung(e.target.value)} />
          </label>
          <label className="block text-sm">Gesamtbetrag (€) *
            <input className={inp} inputMode="decimal" value={betrag} onChange={e => setBetrag(e.target.value)} />
          </label>
          <label className="block text-sm">Verteilerschlüssel *
            <select className={inp} value={vsId} onChange={e => setVsId(e.target.value)}>
              <option value="">– wählen –</option>
              {schluessel.filter(v => v.aktiv).map(v => (
                <option key={v.id} value={v.id}>{v.schluessel} – {v.bezeichnung}</option>
              ))}
            </select>
          </label>
          <label className="block text-sm">Wirtschaftsjahr *
            <select className={inp} value={wjId} onChange={e => setWjId(e.target.value)}>
              <option value="">– wählen –</option>
              {jahre.map(j => <option key={j.id} value={j.id}>{j.jahr}</option>)}
            </select>
          </label>

          <div>
            <div className="flex items-center justify-between mb-1">
              <span className="text-sm font-medium">Raten</span>
              <button type="button" onClick={addRate} className="text-sm text-primary-600 hover:underline">+ Rate</button>
            </div>
            <table className="w-full text-sm">
              <thead><tr className="text-left text-gray-500">
                <th className="w-12">Nr.</th><th>Fällig am</th><th>Anteil %</th><th className="w-10" />
              </tr></thead>
              <tbody>
                {raten.map((r, i) => (
                  <tr key={i}>
                    <td>{r.nr}</td>
                    <td className="pr-2"><input type="date" className={inp} value={r.faellig_am} onChange={e => setRate(i, { faellig_am: e.target.value })} /></td>
                    <td className="pr-2"><input className={inp} inputMode="decimal" value={r.anteil_prozent} onChange={e => setRate(i, { anteil_prozent: e.target.value })} /></td>
                    <td>{raten.length > 1 && <button type="button" onClick={() => removeRate(i)} className="text-red-600" aria-label="Rate entfernen">✕</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className={`text-sm mt-1 ${prozentOk ? 'text-green-700' : 'text-red-600'}`}>
              Summe: {summeProzent.toLocaleString('de-DE', { maximumFractionDigits: 2 })} % {prozentOk ? '' : '(muss 100 % ergeben)'}
            </p>
          </div>

          <div className="flex gap-2 pt-2">
            <button onClick={() => navigate('/abrechnung-wp/sonderumlage')} className="px-3 py-1.5 text-sm border border-gray-300 rounded">Abbrechen</button>
            <button disabled={!schritt1Ok || simMut.isPending} onClick={() => simMut.mutate()}
              className="px-3 py-1.5 bg-primary-600 text-white text-sm rounded disabled:opacity-50">
              {simMut.isPending ? 'Berechne...' : 'Weiter zur Vorschau'}
            </button>
          </div>
        </div>
      )}

      {schritt === 2 && sim && (
        <div className="bg-white rounded-lg border border-gray-200 p-4 space-y-3">
          {sim.ohne_ev.length > 0 && (
            <div className="text-sm bg-yellow-50 text-yellow-800 border border-yellow-200 rounded p-2">
              Für folgende Einheiten gibt es keinen Eigentümer (Anteil bleibt unverteilt):{' '}
              {sim.ohne_ev.map(o => `${o.einheit_nr} (${fmtEuro(o.betrag_anteil)} €)`).join(', ')}
            </div>
          )}
          <table className="min-w-full text-sm">
            <thead className="bg-gray-50 border-b"><tr>
              <th className="px-3 py-2 text-left">Einheit</th>
              <th className="px-3 py-2 text-left">Eigentümer</th>
              <th className="px-3 py-2 text-right">VS-Wert</th>
              <th className="px-3 py-2 text-right">Anteil</th>
            </tr></thead>
            <tbody className="divide-y divide-gray-100">
              {sim.anteile.map(a => (
                <tr key={a.ev_id}>
                  <td className="px-3 py-2">{a.einheit_nr}</td>
                  <td className="px-3 py-2">{a.person_name ?? a.ev_id.slice(0, 8)}</td>
                  <td className="px-3 py-2 text-right font-mono">{a.vs_wert}</td>
                  <td className="px-3 py-2 text-right font-mono">{fmtEuro(a.betrag_anteil)} €</td>
                </tr>
              ))}
            </tbody>
            <tfoot><tr className="font-medium border-t">
              <td className="px-3 py-2" colSpan={3}>Summe (Gesamt: {fmtEuro(sim.summe_gesamt)} €)</td>
              <td className="px-3 py-2 text-right font-mono">{fmtEuro(sim.summe)} €</td>
            </tr></tfoot>
          </table>
          <div className="flex gap-2 pt-2">
            <button onClick={() => setSchritt(1)} className="px-3 py-1.5 text-sm border border-gray-300 rounded">Zurück</button>
            <button disabled={createMut.isPending} onClick={() => createMut.mutate()}
              className="px-3 py-1.5 bg-primary-600 text-white text-sm rounded disabled:opacity-50">
              {createMut.isPending ? 'Lege an...' : 'Anlegen'}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
