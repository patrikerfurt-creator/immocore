import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import { vorlagenApi } from '../../../api/korrespondenz'
import { apiFehler, sonderumlageApi } from '../../../api/sonderumlage'
import { fmtEuro, SU_STATUS_COLOR } from './SonderumlageListe'

function downloadXml(xml: string, dateiname: string) {
  const url = URL.createObjectURL(new Blob([xml], { type: 'application/xml' }))
  const a = document.createElement('a')
  a.href = url
  a.download = dateiname
  a.click()
  URL.revokeObjectURL(url)
}

export function SonderumlageDetail() {
  const { id = '' } = useParams()
  const qc = useQueryClient()
  const [fehler, setFehler] = useState('')
  const [hinweis, setHinweis] = useState('')
  const [versionId, setVersionId] = useState('')
  const [bDatum, setBDatum] = useState('')
  const [bTop, setBTop] = useState('')
  const [bId, setBId] = useState('')
  const [grund, setGrund] = useState('')

  const { data: su, isLoading } = useQuery({ queryKey: ['sonderumlage', id], queryFn: () => sonderumlageApi.get(id) })
  const { data: faelligkeiten = [] } = useQuery({
    queryKey: ['sonderumlage-faelligkeiten', id],
    queryFn: () => sonderumlageApi.faelligkeiten(id),
    enabled: su?.status === 'erhoben',
  })

  // VorlagenVersionen mit Anlass 'sonderumlage': Vorlagen filtern, dann Versionen je Vorlage laden.
  const { data: versionen = [] } = useQuery({
    queryKey: ['sonderumlage-vorlagenversionen'],
    queryFn: async () => {
      const vorlagen = await vorlagenApi.list({ anlass: 'sonderumlage' })
      const je = await Promise.all(vorlagen.map(async v => {
        const vs = await vorlagenApi.versionen(v.id)
        return vs.map(x => ({ id: x.id, label: `${v.bezeichnung} – Version ${x.version} (${x.status_anzeige ?? x.status})` }))
      }))
      return je.flat()
    },
  })

  const reload = () => {
    qc.invalidateQueries({ queryKey: ['sonderumlage', id] })
    qc.invalidateQueries({ queryKey: ['sonderumlage-faelligkeiten', id] })
    qc.invalidateQueries({ queryKey: ['sonderumlagen'] })
  }
  const onErr = (e: unknown) => { setHinweis(''); setFehler(apiFehler(e)) }
  const onOk = (msg = '') => () => { setFehler(''); setHinweis(msg); reload() }

  const anschreibenMut = useMutation({
    mutationFn: () => sonderumlageApi.anschreiben(id, versionId),
    onSuccess: onOk('Serienlauf angelegt. Bitte im Korrespondenz-Bereich prüfen und freigeben.'), onError: onErr,
  })
  const beschlussMut = useMutation({
    mutationFn: () => sonderumlageApi.beschluss(id, bId.trim()
      ? { beschluss_id: bId.trim() }
      : { beschluss_datum: bDatum, ...(bTop.trim() ? { beschluss_top: bTop.trim() } : {}) }),
    onSuccess: onOk('Beschluss gebunden.'), onError: onErr,
  })
  const erhebenMut = useMutation({
    mutationFn: () => sonderumlageApi.erheben(id), onSuccess: onOk('Sonderumlage erhoben.'), onError: onErr,
  })
  const bankMut = useMutation({
    mutationFn: (faellig: string) => sonderumlageApi.bankdatei(id, faellig),
    onSuccess: d => {
      downloadXml(d.xml, d.dateiname)
      setFehler('')
      setHinweis(d.ohne_mandat.length
        ? `Bankdatei erzeugt (${d.anzahl_positionen} Positionen). Ohne SEPA-Mandat: ${d.ohne_mandat.map(o => o.name).join(', ')}`
        : `Bankdatei erzeugt (${d.anzahl_positionen} Positionen).`)
      reload()
    },
    onError: onErr,
  })
  const storno = useMutation({
    mutationFn: () => sonderumlageApi.stornieren(id, grund.trim()),
    onSuccess: () => { setGrund(''); onOk('Sonderumlage storniert.')() }, onError: onErr,
  })

  if (isLoading || !su) return <p className="text-sm text-gray-400">Lade...</p>

  const card = 'bg-white rounded-lg border border-gray-200 p-4 space-y-2'
  const inp = 'border border-gray-300 rounded px-2 py-1 text-sm'
  const btn = 'px-3 py-1.5 bg-primary-600 text-white text-sm rounded disabled:opacity-50'
  // Vor der Erhebung (entwurf -> anschreiben -> beschlossen) bleiben Beschluss-
  // und Erheben-Karte sichtbar; Erheben bleibt bis kann_erheben disabled.
  const offen = ['entwurf', 'anschreiben', 'beschlossen'].includes(su.status)

  return (
    <div className="space-y-4">
      <Link to="/abrechnung-wp/sonderumlage" className="text-sm text-primary-600 hover:underline">← Sonderumlagen</Link>

      <div className={card}>
        <div className="flex items-center gap-3">
          <h1 className="text-xl font-semibold text-gray-800">{su.bezeichnung}</h1>
          <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${SU_STATUS_COLOR[su.status] ?? 'bg-gray-100 text-gray-600'}`}>{su.status_display}</span>
        </div>
        <p className="text-sm text-gray-600">
          Gesamtbetrag <span className="font-mono">{fmtEuro(su.betrag_gesamt)} €</span> · Verteilerschlüssel {su.verteilerschluessel.schluessel} ({su.verteilerschluessel.bezeichnung})
        </p>
        <p className="text-sm text-gray-500">
          Beschluss: {su.beschluss_datum ?? (su.beschluss ? 'verknüpft' : '—')}{su.beschluss_top ? ` (TOP ${su.beschluss_top})` : ''}
        </p>
      </div>

      {fehler && <div className="text-sm bg-red-50 text-red-700 border border-red-200 rounded p-2">{fehler}</div>}
      {hinweis && <div className="text-sm bg-blue-50 text-blue-800 border border-blue-200 rounded p-2">{hinweis}</div>}

      <div className="grid md:grid-cols-2 gap-4">
        <div className={card}>
          <h2 className="font-medium text-sm">Raten</h2>
          <table className="w-full text-sm">
            <thead><tr className="text-left text-gray-500"><th>Nr.</th><th>Fällig am</th><th className="text-right">Anteil %</th></tr></thead>
            <tbody>{su.raten.map(r => (
              <tr key={r.nr}><td>{r.nr}</td><td>{r.faellig_am}</td><td className="text-right font-mono">{r.anteil_prozent}</td></tr>
            ))}</tbody>
          </table>
        </div>
        <div className={card}>
          <h2 className="font-medium text-sm">Anteile</h2>
          <table className="w-full text-sm">
            <thead><tr className="text-left text-gray-500"><th>Einheit</th><th>Eigentümer</th><th className="text-right">VS-Wert</th><th className="text-right">Betrag</th></tr></thead>
            <tbody>{su.anteile.map(a => (
              <tr key={a.id}>
                <td>{a.einheit_nr_snapshot}</td><td>{a.person_name ?? '—'}</td>
                <td className="text-right font-mono">{a.vs_wert_snapshot}</td>
                <td className="text-right font-mono">{fmtEuro(a.betrag_anteil)} €</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      </div>

      <div className={card}>
        <h2 className="font-medium text-sm">Anschreiben</h2>
        {versionen.length === 0 ? (
          <p className="text-sm text-gray-500">
            Keine Vorlage mit Anlass „Sonderumlage“ gefunden. Bitte zuerst in der{' '}
            <Link to="/korrespondenz/vorlagen" className="text-primary-600 hover:underline">Korrespondenz</Link> anlegen (Anlass Sonderumlage).
          </p>
        ) : (
          <div className="flex gap-2 items-center">
            <select className={inp} value={versionId} onChange={e => setVersionId(e.target.value)}>
              <option value="">– Vorlagenversion wählen –</option>
              {versionen.map(v => <option key={v.id} value={v.id}>{v.label}</option>)}
            </select>
            <button className={btn} disabled={!versionId || anschreibenMut.isPending} onClick={() => anschreibenMut.mutate()}>Anschreiben erzeugen</button>
          </div>
        )}
        {su.serienlaeufe.length > 0 && (
          <ul className="text-sm space-y-1">
            {su.serienlaeufe.map(s => (
              <li key={s.id}>
                <Link
                  to={`/korrespondenz/postausgang?serienlauf=${s.id}`}
                  className="text-primary-600 hover:underline"
                >
                  Serienlauf {s.id.slice(0, 8)} – Status: {s.status}
                </Link>
                <span className="text-gray-500"> (im Postausgang bearbeiten/freigeben)</span>
              </li>
            ))}
            <li>
              <Link to="/korrespondenz/serienbrief" className="text-primary-600 hover:underline">Zum Serienbrief-Assistenten</Link>
            </li>
          </ul>
        )}
      </div>

      {offen && (
        <div className={card}>
          <h2 className="font-medium text-sm">Beschluss binden</h2>
          <div className="flex flex-wrap gap-2 items-end">
            <label className="text-sm">Beschlussdatum<br /><input type="date" className={inp} value={bDatum} onChange={e => setBDatum(e.target.value)} /></label>
            <label className="text-sm">TOP (optional)<br /><input className={inp} value={bTop} onChange={e => setBTop(e.target.value)} /></label>
            <span className="text-sm text-gray-400">oder</span>
            <label className="text-sm">Beschluss-ID<br /><input className={inp} value={bId} onChange={e => setBId(e.target.value)} /></label>
            <button className={btn} disabled={(!bDatum && !bId.trim()) || beschlussMut.isPending} onClick={() => beschlussMut.mutate()}>Beschluss binden</button>
          </div>
        </div>
      )}

      {offen && (
        <div className={card}>
          <h2 className="font-medium text-sm">Erheben</h2>
          <button className={btn} disabled={!su.kann_erheben || erhebenMut.isPending}
            title={su.kann_erheben ? '' : 'Beschluss und freigegebenes Anschreiben erforderlich'}
            onClick={() => erhebenMut.mutate()}>Sonderumlage erheben</button>
          {!su.kann_erheben && <p className="text-xs text-gray-500">Voraussetzung: Beschluss gebunden und Anschreiben freigegeben.</p>}
        </div>
      )}

      {su.status === 'erhoben' && (
        <div className={card}>
          <h2 className="font-medium text-sm">Bankdatei (SEPA-Lastschrift)</h2>
          {faelligkeiten.length === 0 ? <p className="text-sm text-gray-400">Keine Fälligkeiten.</p> : (
            <ul className="text-sm space-y-1">
              {faelligkeiten.map(f => (
                <li key={f.faellig_am} className="flex items-center gap-3">
                  <span>{f.faellig_am}</span>
                  {f.bankdatei_erzeugt && <span className="text-xs text-green-700">bereits erzeugt</span>}
                  <button className={btn} disabled={bankMut.isPending} onClick={() => bankMut.mutate(f.faellig_am)}>Bankdatei erzeugen</button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {su.status !== 'storniert' && (
        <div className={card}>
          <h2 className="font-medium text-sm">Stornieren</h2>
          <div className="flex gap-2">
            <input className={`${inp} flex-1`} placeholder="Grund (Pflicht)" value={grund} onChange={e => setGrund(e.target.value)} />
            <button className="px-3 py-1.5 bg-red-600 text-white text-sm rounded disabled:opacity-50"
              disabled={!grund.trim() || storno.isPending}
              onClick={() => { if (window.confirm('Sonderumlage wirklich stornieren?')) storno.mutate() }}>Stornieren</button>
          </div>
        </div>
      )}
    </div>
  )
}
