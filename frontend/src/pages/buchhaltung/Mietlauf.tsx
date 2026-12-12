import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  mietSollstellungApi,
  type MietLauf,
  type MietLaufErgebnis,
  type MietLaufMeldung,
  type MietSimulation,
  type MietSimulationVertrag,
} from '../../api/mietSollstellung'
import { apiFehler } from '../../api/fehler'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { useObjektStore } from '../../stores/objekt'

export const MIETLAUF_ZAHLUNG_HINWEIS =
  'Zahlungseingänge auf Mieterkonten sind möglich (Debitoren, E-Banking). Abgang und manuelle Buchungen sind für Mieterkonten nicht möglich; den Saldovortrag (Altbestand, steuerfreie Verträge) übernehmen Sie am Mieterkonto (Debitoren, „Saldovortrag“). SEPA-Lastschrift ist unter „Mieter-Lastschrift“, das Mahnwesen unter „Mahnwesen Mieter“ möglich.'
export const MIETLAUF_SOLL_HINWEIS = 'Soll-Versteuerung: wird sofort gebucht'
export const MIETLAUF_IST_HINWEIS = 'Ist-Versteuerung: nur Nebenbuch'

const EUR = (v: string | number | null | undefined) =>
  Number(v ?? 0).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })

/** "2026-12" oder "2026-12-01" -> "12/2026" (ohne Zeitzonen-Effekte). */
export function periodeAnzeige(periode: string): string {
  const [jahr, monat] = periode.slice(0, 7).split('-')
  return jahr && monat ? `${monat}/${jahr}` : periode
}

function aktuellerMonat(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
}

const STATUS_LABEL: Record<string, string> = {
  commited: 'Ausgeführt',
  storniert: 'Storniert',
  offen: 'Offen',
  teilbezahlt: 'Teilbezahlt',
  ausgeglichen: 'Ausgeglichen',
  ueberzahlt: 'Überzahlt',
}

/** Mehrzeilige Backend-Fehlertexte: Zeilenumbrüche erhalten. */
function FehlerBox({ text, onClose }: { text: string; onClose?: () => void }) {
  return (
    <div role="alert" className="mb-4 bg-red-50 border border-red-200 rounded p-3 text-sm text-red-700 whitespace-pre-line">
      {text}
      {onClose && (
        <button className="ml-3 text-red-500 underline text-xs" onClick={onClose}>Schließen</button>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Storno-Dialog (Begründung ist Pflicht)
// ---------------------------------------------------------------------------

function StornoDialog({
  titel,
  pending,
  fehler,
  onBestaetigen,
  onClose,
}: {
  titel: string
  pending: boolean
  fehler: string | null
  onBestaetigen: (grund: string) => void
  onClose: () => void
}) {
  const [grund, setGrund] = useState('')
  const grundOk = grund.trim().length > 0

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-label={titel}>
      <div className="bg-white rounded-lg shadow-xl w-full max-w-md">
        <div className="flex items-center justify-between px-5 py-3 border-b">
          <h2 className="text-base font-semibold text-gray-800">{titel}</h2>
          <button onClick={onClose} aria-label="Schließen" className="text-gray-400 hover:text-gray-600 text-xl leading-none">×</button>
        </div>
        <div className="px-5 py-4 space-y-3">
          <label className="block text-xs font-medium text-gray-600" htmlFor="storno-grund">
            Begründung (Pflichtfeld)
          </label>
          <textarea
            id="storno-grund"
            className="w-full border rounded px-3 py-2 text-sm"
            rows={3}
            value={grund}
            onChange={e => setGrund(e.target.value)}
          />
          {fehler && <p className="text-sm text-red-600 whitespace-pre-line">{fehler}</p>}
        </div>
        <div className="flex justify-end gap-2 px-5 py-3 border-t">
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button variant="danger" disabled={!grundOk || pending} onClick={() => onBestaetigen(grund.trim())}>
            {pending ? 'Storniere…' : 'Stornieren'}
          </Button>
        </div>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Vorschau (Simulation)
// ---------------------------------------------------------------------------

const VERTRAG_STATUS: Record<MietSimulationVertrag['status'], { label: string; cls: string }> = {
  ok:      { label: 'OK',      cls: 'bg-green-100 text-green-800' },
  hinweis: { label: 'Hinweis', cls: 'bg-yellow-100 text-yellow-800' },
  fehler:  { label: 'Fehler',  cls: 'bg-red-100 text-red-700' },
}

function Vorschau({ sim }: { sim: MietSimulation }) {
  const methoden = new Set(
    sim.vertraege.filter(v => v.status !== 'fehler' && v.buchungsmethode).map(v => v.buchungsmethode),
  )

  return (
    <div className="space-y-3">
      <h2 className="font-semibold text-gray-800">Vorschau — {periodeAnzeige(sim.periode)}</h2>

      {(methoden.has('soll') || methoden.has('ist')) && (
        <div className="bg-blue-50 border border-blue-200 rounded px-3 py-2 text-xs text-blue-800 space-y-0.5">
          {methoden.has('soll') && <div>{MIETLAUF_SOLL_HINWEIS}</div>}
          {methoden.has('ist') && <div>{MIETLAUF_IST_HINWEIS}</div>}
        </div>
      )}

      <div className="border rounded overflow-x-auto bg-white">
        <table className="w-full text-sm">
          <thead className="bg-gray-50 border-b">
            <tr>
              <th className="text-left px-3 py-2 text-gray-600">Mieter</th>
              <th className="text-left px-3 py-2 text-gray-600">Einheit</th>
              <th className="text-left px-3 py-2 text-gray-600">Status</th>
              <th className="text-left px-3 py-2 text-gray-600">Meldung</th>
              <th className="text-right px-3 py-2 text-gray-600">Netto</th>
              <th className="text-right px-3 py-2 text-gray-600">USt</th>
              <th className="text-right px-3 py-2 text-gray-600">Brutto</th>
            </tr>
          </thead>
          <tbody>
            {sim.vertraege.length === 0 ? (
              <tr><td colSpan={7} className="text-center py-6 text-gray-400">Keine Mietverträge für diese Periode</td></tr>
            ) : sim.vertraege.map(v => {
              const st = VERTRAG_STATUS[v.status]
              const b = v.berechnung
              return (
                <tr key={v.mietvertrag_id} className="border-t">
                  <td className="px-3 py-1.5">
                    <div className="font-medium">{v.mieter}</div>
                    <div className="text-xs text-gray-400 font-mono">{v.vertragsnummer}</div>
                  </td>
                  <td className="px-3 py-1.5 text-gray-600">{v.einheit}</td>
                  <td className="px-3 py-1.5">
                    <span className={`inline-flex px-2 py-0.5 rounded text-xs font-medium ${st.cls}`}>{st.label}</span>
                  </td>
                  <td className="px-3 py-1.5 text-xs text-gray-600 whitespace-pre-line">
                    {v.meldung}
                    {b?.teilmonat && (
                      <div className="mt-0.5">
                        <span className="inline-flex px-1.5 py-0.5 rounded bg-amber-100 text-amber-700 font-medium">
                          Teilmonat: {b.tage_anteil}/{b.tage_monat} Tage
                        </span>
                      </div>
                    )}
                  </td>
                  <td className="px-3 py-1.5 text-right tabular-nums">{b ? EUR(b.summe_netto) : '—'}</td>
                  <td className="px-3 py-1.5 text-right tabular-nums">{b ? EUR(b.summe_ust) : '—'}</td>
                  <td className="px-3 py-1.5 text-right tabular-nums font-medium">{b ? EUR(b.summe_brutto) : '—'}</td>
                </tr>
              )
            })}
          </tbody>
          <tfoot className="bg-gray-50 border-t-2 border-gray-300">
            <tr>
              <td colSpan={4} className="px-3 py-2 font-semibold text-gray-700">
                Summe ({sim.anzahl} Sollstellung{sim.anzahl === 1 ? '' : 'en'})
              </td>
              <td className="px-3 py-2 text-right tabular-nums font-semibold">{EUR(sim.summe_netto)}</td>
              <td className="px-3 py-2 text-right tabular-nums font-semibold">{EUR(sim.summe_ust)}</td>
              <td className="px-3 py-2 text-right tabular-nums font-bold">{EUR(sim.summe_brutto)}</td>
            </tr>
          </tfoot>
        </table>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Ergebnis nach Ausführung
// ---------------------------------------------------------------------------

function MeldungsListe({ titel, liste, cls }: { titel: string; liste: MietLaufMeldung[]; cls: string }) {
  if (!liste.length) return null
  return (
    <div className={`rounded border p-3 text-sm space-y-1 ${cls}`}>
      <div className="font-semibold">{titel} ({liste.length})</div>
      <ul className="list-disc pl-5 space-y-0.5">
        {liste.map((m, i) => (
          <li key={`${m.mietvertrag_id}-${i}`} className="whitespace-pre-line">
            {[m.vertragsnummer, m.mieter, m.einheit && `Einheit ${m.einheit}`].filter(Boolean).join(' · ')}: {m.meldung}
          </li>
        ))}
      </ul>
    </div>
  )
}

function Ergebnis({ ergebnis }: { ergebnis: MietLaufErgebnis }) {
  return (
    <div className="space-y-3 border rounded-lg bg-white p-4" data-testid="mietlauf-ergebnis">
      <div className="text-sm font-semibold text-gray-800">
        {ergebnis.erzeugt} Sollstellung{ergebnis.erzeugt === 1 ? '' : 'en'} erzeugt
        {ergebnis.lauf && (
          <span className="font-normal text-gray-500">
            {' '}— Lauf {periodeAnzeige(ergebnis.lauf.periode)}, Summe {EUR(ergebnis.lauf.summe_brutto)}
          </span>
        )}
      </div>
      <MeldungsListe titel="Fehler" liste={ergebnis.fehler} cls="bg-red-50 border-red-200 text-red-800" />
      <MeldungsListe titel="Hinweise" liste={ergebnis.hinweise} cls="bg-amber-50 border-amber-200 text-amber-800" />
    </div>
  )
}

// ---------------------------------------------------------------------------
// Läufe und deren Sollstellungen
// ---------------------------------------------------------------------------

type StornoZiel = { art: 'lauf'; lauf: MietLauf } | { art: 'sollstellung'; id: string; opos: string }

function LaufSollstellungen({ laufId, onStorno }: { laufId: string; onStorno: (id: string, opos: string) => void }) {
  const { data, isLoading } = useQuery({
    queryKey: ['miet-sollstellungen', 'lauf', laufId],
    queryFn: () => mietSollstellungApi.sollstellungen({ lauf: laufId }),
  })

  if (isLoading) return <p className="text-xs text-gray-400 py-2">Lade Sollstellungen…</p>
  if (!data?.length) return <p className="text-xs text-gray-400 py-2">Keine Sollstellungen gefunden.</p>

  return (
    <table className="w-full text-xs border rounded overflow-hidden mt-2">
      <thead className="bg-gray-100">
        <tr>
          <th className="px-3 py-1.5 text-left text-gray-600">OPOS-Nr.</th>
          <th className="px-3 py-1.5 text-left text-gray-600">Mieter</th>
          <th className="px-3 py-1.5 text-left text-gray-600">Einheit</th>
          <th className="px-3 py-1.5 text-right text-gray-600">Netto</th>
          <th className="px-3 py-1.5 text-right text-gray-600">USt</th>
          <th className="px-3 py-1.5 text-right text-gray-600">Brutto</th>
          <th className="px-3 py-1.5 text-left text-gray-600">Status</th>
          <th className="px-3 py-1.5" />
        </tr>
      </thead>
      <tbody className="divide-y divide-gray-100 bg-white">
        {data.map(s => (
          <tr key={s.id}>
            <td className="px-3 py-1.5 font-mono text-gray-500">{s.opos_nr}</td>
            <td className="px-3 py-1.5 font-medium">{s.mieter_name}</td>
            <td className="px-3 py-1.5 text-gray-600">{s.einheit_nr}</td>
            <td className="px-3 py-1.5 text-right tabular-nums">{EUR(s.summe_netto)}</td>
            <td className="px-3 py-1.5 text-right tabular-nums">{EUR(s.summe_ust)}</td>
            <td className="px-3 py-1.5 text-right tabular-nums font-medium">{EUR(s.summe_brutto)}</td>
            <td className="px-3 py-1.5">
              <Badge value={s.status} label={STATUS_LABEL[s.status] ?? s.status} />
              {s.storniert_grund && <div className="text-gray-400 mt-0.5">{s.storniert_grund}</div>}
            </td>
            <td className="px-3 py-1.5 text-right">
              {s.status !== 'storniert' && (
                <Button size="sm" variant="secondary" onClick={() => onStorno(s.id, s.opos_nr)}>
                  Sollstellung stornieren
                </Button>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function LaeufeListe({ objektId }: { objektId: string }) {
  const qc = useQueryClient()
  const [offen, setOffen] = useState<string | null>(null)
  const [ziel, setZiel] = useState<StornoZiel | null>(null)
  const [stornoFehler, setStornoFehler] = useState<string | null>(null)

  const { data: laeufe, isLoading } = useQuery({
    queryKey: ['miet-laeufe', objektId],
    queryFn: () => mietSollstellungApi.laeufe({ objekt: objektId }),
  })

  const stornoMut = useMutation({
    mutationFn: async ({ z, grund }: { z: StornoZiel; grund: string }): Promise<void> => {
      if (z.art === 'lauf') await mietSollstellungApi.laufStornieren(z.lauf.id, grund)
      else await mietSollstellungApi.sollstellungStornieren(z.id, grund)
    },
    onSuccess: () => {
      setZiel(null)
      setStornoFehler(null)
      qc.invalidateQueries({ queryKey: ['miet-laeufe'] })
      qc.invalidateQueries({ queryKey: ['miet-sollstellungen'] })
      qc.invalidateQueries({ queryKey: ['kontoauszug'] })
      qc.invalidateQueries({ queryKey: ['personenkonten-saldo'] })
    },
    onError: (e: unknown) => setStornoFehler(apiFehler(e, 'Stornierung fehlgeschlagen.')),
  })

  function stornoOeffnen(z: StornoZiel) {
    setStornoFehler(null)
    setZiel(z)
  }

  return (
    <div className="space-y-2">
      <h2 className="font-semibold text-gray-800">Bisherige Läufe</h2>
      {isLoading ? (
        <div className="text-gray-500 text-sm">Lade Läufe…</div>
      ) : (
        <div className="bg-white rounded-lg border overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 border-b">
              <tr>
                <th className="text-left px-4 py-3 text-gray-600">Periode</th>
                <th className="text-left px-4 py-3 text-gray-600">Status</th>
                <th className="text-right px-4 py-3 text-gray-600">Anzahl</th>
                <th className="text-right px-4 py-3 text-gray-600">Summe brutto</th>
                <th className="text-right px-4 py-3 text-gray-600">Fehler</th>
                <th className="text-left px-4 py-3 text-gray-600">Aktionen</th>
              </tr>
            </thead>
            <tbody>
              {(laeufe ?? []).length === 0 ? (
                <tr><td colSpan={6} className="text-center py-8 text-gray-400">Keine Läufe vorhanden</td></tr>
              ) : (laeufe ?? []).map(l => {
                const fehlerAnzahl = l.fehler_details.filter(m => m.art === 'fehler').length
                return (
                  <LaufZeile
                    key={l.id}
                    lauf={l}
                    fehlerAnzahl={fehlerAnzahl}
                    aufgeklappt={offen === l.id}
                    onToggle={() => setOffen(offen === l.id ? null : l.id)}
                    onStorno={() => stornoOeffnen({ art: 'lauf', lauf: l })}
                    onSollstellungStorno={(id, opos) => stornoOeffnen({ art: 'sollstellung', id, opos })}
                  />
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {ziel && (
        <StornoDialog
          titel={ziel.art === 'lauf'
            ? `Lauf ${periodeAnzeige(ziel.lauf.periode)} stornieren`
            : `Sollstellung ${ziel.opos} stornieren`}
          pending={stornoMut.isPending}
          fehler={stornoFehler}
          onBestaetigen={grund => stornoMut.mutate({ z: ziel, grund })}
          onClose={() => setZiel(null)}
        />
      )}
    </div>
  )
}

function LaufZeile({
  lauf, fehlerAnzahl, aufgeklappt, onToggle, onStorno, onSollstellungStorno,
}: {
  lauf: MietLauf
  fehlerAnzahl: number
  aufgeklappt: boolean
  onToggle: () => void
  onStorno: () => void
  onSollstellungStorno: (id: string, opos: string) => void
}) {
  const hinweise = lauf.fehler_details.filter(m => m.art === 'hinweis')
  const fehler = lauf.fehler_details.filter(m => m.art === 'fehler')
  return (
    <>
      <tr className="border-t hover:bg-gray-50 cursor-pointer" onClick={onToggle}>
        <td className="px-4 py-3 font-mono">{periodeAnzeige(lauf.periode)}</td>
        <td className="px-4 py-3"><Badge value={lauf.status} label={STATUS_LABEL[lauf.status] ?? lauf.status} /></td>
        <td className="px-4 py-3 text-right">{lauf.anzahl}</td>
        <td className="px-4 py-3 text-right tabular-nums">{EUR(lauf.summe_brutto)}</td>
        <td className={`px-4 py-3 text-right ${fehlerAnzahl > 0 ? 'text-red-600 font-medium' : 'text-gray-400'}`}>
          {fehlerAnzahl}
        </td>
        <td className="px-4 py-3" onClick={e => e.stopPropagation()}>
          <div className="flex gap-2">
            <Button size="sm" variant="ghost" onClick={onToggle}>
              {aufgeklappt ? 'Zuklappen' : 'Sollstellungen'}
            </Button>
            {lauf.status === 'commited' && (
              <Button size="sm" variant="secondary" onClick={onStorno}>Lauf stornieren</Button>
            )}
          </div>
        </td>
      </tr>
      {aufgeklappt && (
        <tr className="bg-blue-50">
          <td colSpan={6} className="px-6 py-3 text-xs text-gray-700 space-y-2">
            <div>
              Erstellt am {new Date(lauf.erstellt_am).toLocaleString('de-DE')}
              {lauf.erstellt_von_name && ` von ${lauf.erstellt_von_name}`}
            </div>
            {lauf.storniert_am && (
              <div>
                Storniert am {new Date(lauf.storniert_am).toLocaleString('de-DE')}
                {lauf.storniert_von_name && ` von ${lauf.storniert_von_name}`}
                {lauf.storniert_grund && ` — ${lauf.storniert_grund}`}
              </div>
            )}
            <MeldungsListe titel="Fehler" liste={fehler} cls="bg-red-50 border-red-200 text-red-800" />
            <MeldungsListe titel="Hinweise" liste={hinweise} cls="bg-amber-50 border-amber-200 text-amber-800" />
            <LaufSollstellungen laufId={lauf.id} onStorno={onSollstellungStorno} />
          </td>
        </tr>
      )}
    </>
  )
}

// ---------------------------------------------------------------------------
// Seite
// ---------------------------------------------------------------------------

export function Mietlauf() {
  const objektId = useObjektStore(s => s.selectedId)
  const objektTyp = useObjektStore(s => s.selectedTyp)
  const qc = useQueryClient()

  const [periode, setPeriode] = useState(aktuellerMonat())
  const [vorschau, setVorschau] = useState<MietSimulation | null>(null)
  const [ergebnis, setErgebnis] = useState<MietLaufErgebnis | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)
  const [bestaetigen, setBestaetigen] = useState(false)

  const simMut = useMutation({
    mutationFn: (d: { objekt: string; periode: string }) => mietSollstellungApi.simulieren(d),
    onSuccess: sim => { setVorschau(sim); setErgebnis(null); setFehler(null) },
    onError: (e: unknown) => { setVorschau(null); setFehler(apiFehler(e, 'Vorschau fehlgeschlagen.')) },
  })

  const ausfuehrenMut = useMutation({
    mutationFn: (d: { objekt: string; periode: string }) => mietSollstellungApi.ausfuehren(d),
    onSuccess: erg => {
      setBestaetigen(false)
      setErgebnis(erg)
      setVorschau(null)
      setFehler(null)
      qc.invalidateQueries({ queryKey: ['miet-laeufe'] })
      qc.invalidateQueries({ queryKey: ['miet-sollstellungen'] })
      qc.invalidateQueries({ queryKey: ['kontoauszug'] })
      qc.invalidateQueries({ queryKey: ['personenkonten-saldo'] })
    },
    onError: (e: unknown) => {
      setBestaetigen(false)
      setFehler(apiFehler(e, 'Ausführen fehlgeschlagen.'))
    },
  })

  if (!objektId) {
    return <div className="p-6 text-gray-500">Bitte zuerst ein Objekt in der Seitenleiste auswählen.</div>
  }

  if (objektTyp && objektTyp !== 'ZH' && objektTyp !== 'SEV') {
    return (
      <div className="p-6 text-gray-500">
        Der Mietlauf ist nur für Zinshaus- (ZH) und SEV-Objekte verfügbar. Für WEG-Objekte siehe Sollstellung (Hausgeld).
      </div>
    )
  }

  // Vorschau gilt nur für die Periode, für die sie erstellt wurde (Monatserster-Vergleich).
  const vorschauAktuell =
    vorschau && vorschau.periode.slice(0, 7) === periode && vorschau.objekt_id === objektId ? vorschau : null
  const ausfuehrbar =
    !!vorschauAktuell && vorschauAktuell.vertraege.some(v => v.status !== 'fehler' && v.berechnung)

  function aenderePeriode(p: string) {
    setPeriode(p)
    setVorschau(null)
    setErgebnis(null)
  }

  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-bold text-gray-900">Mietlauf (Miet-Sollstellung)</h1>

      <div className="bg-amber-50 border border-amber-300 rounded px-4 py-3 text-sm text-amber-900 font-medium">
        {MIETLAUF_ZAHLUNG_HINWEIS}
      </div>

      {fehler && <FehlerBox text={fehler} onClose={() => setFehler(null)} />}

      <div className="bg-white border rounded-lg p-4 flex items-end gap-4">
        <div>
          <label htmlFor="mietlauf-periode" className="block text-sm text-gray-600 mb-1">Periode (Monat/Jahr)</label>
          <input
            id="mietlauf-periode"
            type="month"
            value={periode}
            onChange={e => aenderePeriode(e.target.value)}
            className="border rounded px-3 py-2 text-sm"
          />
        </div>
        <Button
          onClick={() => simMut.mutate({ objekt: objektId, periode })}
          disabled={!periode || simMut.isPending}
        >
          {simMut.isPending ? 'Berechne…' : 'Vorschau'}
        </Button>
        <Button
          variant="primary"
          onClick={() => setBestaetigen(true)}
          disabled={!ausfuehrbar || ausfuehrenMut.isPending}
          title={ausfuehrbar ? undefined : 'Zuerst eine Vorschau ohne reine Fehler erstellen'}
        >
          Sollstellung ausführen
        </Button>
      </div>

      {vorschauAktuell && <Vorschau sim={vorschauAktuell} />}
      {ergebnis && <Ergebnis ergebnis={ergebnis} />}

      {bestaetigen && vorschauAktuell && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-label="Sollstellung ausführen">
          <div className="bg-white rounded-lg shadow-xl w-full max-w-md">
            <div className="px-5 py-3 border-b">
              <h2 className="text-base font-semibold text-gray-800">Sollstellung ausführen?</h2>
            </div>
            <div className="px-5 py-4 text-sm text-gray-700 space-y-2">
              <p>
                Für {periodeAnzeige(periode)} werden {vorschauAktuell.anzahl} Sollstellung
                {vorschauAktuell.anzahl === 1 ? '' : 'en'} über {EUR(vorschauAktuell.summe_brutto)} (brutto) erzeugt.
              </p>
              <p className="text-xs text-gray-500">
                Verträge mit Fehlern werden übersprungen. Ein Lauf kann anschließend mit Begründung storniert werden.
              </p>
            </div>
            <div className="flex justify-end gap-2 px-5 py-3 border-t">
              <Button variant="secondary" onClick={() => setBestaetigen(false)}>Abbrechen</Button>
              <Button
                onClick={() => ausfuehrenMut.mutate({ objekt: objektId, periode })}
                disabled={ausfuehrenMut.isPending}
              >
                {ausfuehrenMut.isPending ? 'Führe aus…' : 'Jetzt ausführen'}
              </Button>
            </div>
          </div>
        </div>
      )}

      <LaeufeListe objektId={objektId} />
    </div>
  )
}
