import { useCallback, useEffect, useState } from 'react'
import {
  sammeleinladungLaeufe, sammeleinladungStarten, sammeleinladungStatus, sammeleinladungVorschau,
} from '../../api/portal'
import type { SammeleinladungProtokoll, SammeleinladungVorschau } from '../../api/portal'

const POLL_MS = 2000

function fmt(iso: string) {
  return new Date(iso).toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'short' })
}

function fehlerText(e: unknown): string {
  const r = (e as { response?: { data?: { detail?: string } } })?.response
  return r?.data?.detail ?? 'Die Aktion ist fehlgeschlagen.'
}

export function SammeleinladungSection({ objektId }: { objektId: string }) {
  const [offen, setOffen] = useState(false)
  const [letzter, setLetzter] = useState<SammeleinladungProtokoll | null>(null)
  const [vorschau, setVorschau] = useState<SammeleinladungVorschau | null>(null)
  const [auswahl, setAuswahl] = useState<Set<string>>(new Set())
  const [erneut, setErneut] = useState(false)
  const [uebersprungenOffen, setUebersprungenOffen] = useState(false)
  const [protokoll, setProtokoll] = useState<SammeleinladungProtokoll | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)
  const [bestaetigung, setBestaetigung] = useState(false)
  const [laedt, setLaedt] = useState(false)

  const ladeLetzten = useCallback(() => {
    sammeleinladungLaeufe(objektId).then(l => setLetzter(l[0] ?? null)).catch(() => undefined)
  }, [objektId])

  useEffect(() => { ladeLetzten() }, [ladeLetzten])

  // Polling, solange der Lauf nicht fertig ist.
  useEffect(() => {
    if (!protokoll || protokoll.status === 'fertig') return
    const t = setTimeout(() => {
      sammeleinladungStatus(protokoll.id).then(setProtokoll).catch(e => setFehler(fehlerText(e)))
    }, POLL_MS)
    return () => clearTimeout(t)
  }, [protokoll])

  useEffect(() => {
    if (protokoll?.status === 'fertig') ladeLetzten()
  }, [protokoll?.status, ladeLetzten])

  const oeffnen = async () => {
    setOffen(true); setProtokoll(null); setFehler(null); setBestaetigung(false)
    setErneut(false); setUebersprungenOffen(false); setVorschau(null); setLaedt(true)
    try {
      const v = await sammeleinladungVorschau(objektId)
      setVorschau(v)
      setAuswahl(new Set(v.kandidaten.filter(k => k.kategorie === 'einladen').map(k => k.person_id)))
    } catch (e) {
      setFehler(fehlerText(e))
    } finally {
      setLaedt(false)
    }
  }

  const einladen = vorschau?.kandidaten.filter(k => k.kategorie === 'einladen') ?? []
  const erneutListe = vorschau?.kandidaten.filter(k => k.kategorie === 'erneut') ?? []
  const uebersprungen = vorschau?.kandidaten.filter(k => k.kategorie === 'uebersprungen') ?? []

  const ids = [
    ...einladen.filter(k => auswahl.has(k.person_id)).map(k => k.person_id),
    ...(erneut ? erneutListe.map(k => k.person_id) : []),
  ]

  const umschalten = (id: string) =>
    setAuswahl(prev => {
      const n = new Set(prev)
      if (n.has(id)) n.delete(id); else n.add(id)
      return n
    })

  const versenden = async () => {
    setFehler(null)
    try {
      setProtokoll(await sammeleinladungStarten(objektId, ids, erneut))
      setBestaetigung(false)
    } catch (e) {
      setFehler(fehlerText(e))
    }
  }

  const zeile = (k: SammeleinladungVorschau['kandidaten'][number], extra?: React.ReactNode) => (
    <div className="flex-1 text-sm">
      <span className="font-medium">{k.name}</span>
      {k.fuer.length > 0 && <span className="text-gray-500"> (für {k.fuer.join(', ')})</span>}
      <span className="text-gray-500"> · {k.einheiten.join(', ')} · {k.email || 'keine E-Mail'}</span>
      {extra}
    </div>
  )

  return (
    <div className="mt-6 bg-white border border-gray-200 rounded-lg p-4">
      <h2 className="text-sm font-semibold text-gray-700 mb-2">Eigentümer-Portal</h2>
      <button
        onClick={oeffnen}
        className="px-3 py-1.5 text-sm bg-blue-600 text-white rounded hover:bg-blue-700"
      >
        Eigentümer zum Portal einladen
      </button>
      {letzter && (
        <p className="text-xs text-gray-500 mt-2">
          Zuletzt am {fmt(letzter.erstellt_am)}{letzter.erstellt_von ? ` von ${letzter.erstellt_von}` : ''}:{' '}
          {letzter.anzahl_versendet} versendet
          {letzter.anzahl_fehler > 0 ? `, ${letzter.anzahl_fehler} Fehler` : ''}
        </p>
      )}

      {offen && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50" role="dialog"
          aria-label="Eigentümer zum Portal einladen">
          <div className="bg-white rounded-lg shadow-xl w-full max-w-3xl max-h-[85vh] overflow-y-auto p-5">
            <h3 className="text-base font-semibold mb-3">Eigentümer zum Portal einladen</h3>

            {laedt && <p className="text-sm text-gray-500">Vorschau wird geladen …</p>}
            {fehler && <p className="text-sm text-red-600 mb-2">{fehler}</p>}

            {vorschau && !protokoll && (
              <>
                <p className="text-sm text-gray-600 mb-3">
                  Die Eigentümer erhalten eine E-Mail mit persönlichem Anmeldelink. Beim ersten
                  Anmelden müssen sie der Portal-Zustellung zustimmen.
                </p>

                <h4 className="text-sm font-semibold mb-1">Werden eingeladen ({einladen.length})</h4>
                {einladen.length === 0 && <p className="text-sm text-gray-500 mb-2">Niemand.</p>}
                <ul className="mb-3 space-y-1">
                  {einladen.map(k => (
                    <li key={k.person_id} className="flex items-start gap-2">
                      <input
                        type="checkbox" id={`si-${k.person_id}`}
                        checked={auswahl.has(k.person_id)}
                        onChange={() => umschalten(k.person_id)}
                      />
                      <label htmlFor={`si-${k.person_id}`} className="flex-1 cursor-pointer">{zeile(k)}</label>
                    </li>
                  ))}
                </ul>

                {erneutListe.length > 0 && (
                  <div className="mb-3">
                    <label className="flex items-center gap-2 text-sm">
                      <input type="checkbox" checked={erneut} onChange={e => setErneut(e.target.checked)} />
                      Bereits Eingeladene ohne Anmeldung erneut einladen ({erneutListe.length})
                    </label>
                    {erneut && (
                      <ul className="ml-6 mt-1 text-sm text-gray-600">
                        {erneutListe.map(k => <li key={k.person_id}>{zeile(k)}</li>)}
                      </ul>
                    )}
                  </div>
                )}

                <button
                  type="button" className="text-sm text-blue-700 mb-1"
                  onClick={() => setUebersprungenOffen(o => !o)}
                >
                  {uebersprungenOffen ? '▾' : '▸'} Übersprungen ({uebersprungen.length})
                </button>
                {uebersprungenOffen && (
                  <ul className="mb-3 ml-4 space-y-1">
                    {uebersprungen.map(k => (
                      <li key={k.person_id}>
                        {zeile(k, <span className="text-amber-700"> — {k.grund}</span>)}
                      </li>
                    ))}
                  </ul>
                )}

                <div className="flex justify-end gap-2 mt-4">
                  <button onClick={() => setOffen(false)} className="px-3 py-1.5 text-sm border rounded">
                    Abbrechen
                  </button>
                  {!bestaetigung ? (
                    <button
                      disabled={ids.length === 0}
                      onClick={() => setBestaetigung(true)}
                      className="px-3 py-1.5 text-sm bg-blue-600 text-white rounded disabled:opacity-50"
                    >
                      {ids.length} Einladungen versenden
                    </button>
                  ) : (
                    <button onClick={versenden} className="px-3 py-1.5 text-sm bg-green-600 text-white rounded">
                      Ja, {ids.length} Einladungen jetzt versenden
                    </button>
                  )}
                </div>
              </>
            )}

            {protokoll && (
              <div className="text-sm">
                {protokoll.status === 'laufend' ? (
                  <p>Versand läuft … {protokoll.anzahl_versendet + protokoll.anzahl_fehler} von {protokoll.anzahl_geplant}</p>
                ) : (
                  <>
                    <p className="font-medium">
                      Fertig: {protokoll.anzahl_versendet} von {protokoll.anzahl_geplant} versendet
                      {protokoll.anzahl_fehler > 0 ? `, ${protokoll.anzahl_fehler} Fehler` : ''}.
                    </p>
                    {protokoll.fehler.length > 0 && (
                      <ul className="mt-2 text-red-700 list-disc ml-5">
                        {protokoll.fehler.map((f, i) => <li key={i}>{f.person}: {f.text}</li>)}
                      </ul>
                    )}
                  </>
                )}
                <div className="flex justify-end mt-4">
                  <button onClick={() => setOffen(false)} className="px-3 py-1.5 text-sm border rounded">
                    Schließen
                  </button>
                </div>
              </div>
            )}

            {!vorschau && !protokoll && !laedt && (
              <div className="flex justify-end mt-4">
                <button onClick={() => setOffen(false)} className="px-3 py-1.5 text-sm border rounded">Schließen</button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
