import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  mietLastschriftApi,
  type MietLastschriftAusschluss,
  type MietLastschriftErstellenAntwort,
  type MietLastschriftLauf,
  type MietLastschriftPosition,
} from '../../api/mietLastschrift'
import { apiFehler } from '../../api/fehler'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { sequenzLabel } from '../../components/sepaSequenz'
import { useObjektStore } from '../../stores/objekt'

export const MIETER_LASTSCHRIFT_HINWEIS =
  'Rückbuchungen (R-Transaktionen) werden manuell am Mieterkonto erfasst; automatische Verarbeitung (camt.054) folgt.'
export const MIETER_LASTSCHRIFT_BESTAETIGUNG =
  'Die Forderungen werden sofort auf Konto 13650 gebucht und bei Ist-Versteuerung Erlös und USt zum Fälligkeitsdatum erfasst. XML anschließend herunterladen.'

const EUR = (v: string | number | null | undefined) =>
  Number(v ?? 0).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })
const DATUM = (s: string | null | undefined) => {
  if (!s) return '—'
  const [j, m, t] = s.slice(0, 10).split('-')
  return j && m && t ? `${t}.${m}.${j}` : s
}

function heuteLokal(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const th = 'text-left px-3 py-2 text-gray-600 font-medium whitespace-nowrap'
const thR = 'text-right px-3 py-2 text-gray-600 font-medium whitespace-nowrap'

/** Ausschluss-/Ohne-Mandat-Listen, die das Backend bei "Keine einziehbaren Positionen" zusätzlich zum Fehlertext liefert. */
function listenAusFehler(err: unknown): { ohne_mandat: MietLastschriftAusschluss[]; ausgeschlossen: MietLastschriftAusschluss[] } {
  const d = (err as { response?: { data?: { ohne_mandat?: unknown; ausgeschlossen?: unknown } } })?.response?.data
  return {
    ohne_mandat: Array.isArray(d?.ohne_mandat) ? d!.ohne_mandat as MietLastschriftAusschluss[] : [],
    ausgeschlossen: Array.isArray(d?.ausgeschlossen) ? d!.ausgeschlossen as MietLastschriftAusschluss[] : [],
  }
}

/** Fehler eines Blob-Downloads: der Body ist dann ein Blob mit JSON {"error": …}. */
async function downloadFehler(err: unknown): Promise<string> {
  const data = (err as { response?: { data?: unknown } })?.response?.data
  if (data && typeof (data as Blob).text === 'function') {
    try {
      const json = JSON.parse(await (data as Blob).text())
      if (typeof json?.error === 'string') return json.error
    } catch { /* kein JSON: Fallback unten */ }
    return 'XML-Download fehlgeschlagen.'
  }
  return apiFehler(err, 'XML-Download fehlgeschlagen.')
}

// ---------------------------------------------------------------------------
// Tabellen
// ---------------------------------------------------------------------------

function PositionenTabelle({ positionen, label, mitBeleg }: {
  positionen: MietLastschriftPosition[]; label: string; mitBeleg?: boolean
}) {
  const summe = positionen.reduce((s, p) => s + Number(p.betrag), 0)
  return (
    <div className="border rounded-lg bg-white overflow-x-auto">
      <table className="w-full text-sm" aria-label={label}>
        <thead className="bg-gray-50 border-b">
          <tr>
            <th className={th}>Mieter</th>
            <th className={th}>Vertragsnr.</th>
            <th className={thR}>Betrag (offener Rest)</th>
            <th className={th}>Verwendungszweck</th>
            <th className={th}>E2E-ID</th>
            <th className={th}>Mandatsreferenz</th>
            <th className={th}>Sequenz</th>
            {mitBeleg && <th className={th}>Belegnr.</th>}
          </tr>
        </thead>
        <tbody>
          {positionen.length === 0 ? (
            <tr><td colSpan={mitBeleg ? 8 : 7} className="text-center py-6 text-gray-400">Keine einziehbaren Positionen</td></tr>
          ) : positionen.map(p => (
            <tr key={p.mietvertrag_id} className="border-t">
              <td className="px-3 py-2">{p.schuldner_name}</td>
              <td className="px-3 py-2 font-mono text-xs text-gray-600">{p.vertragsnummer}</td>
              <td className="px-3 py-2 text-right tabular-nums font-semibold">{EUR(p.betrag)}</td>
              <td className="px-3 py-2 text-gray-700">{p.verwendungszweck}</td>
              <td className="px-3 py-2 font-mono text-xs text-blue-700">{p.end_to_end_id}</td>
              <td className="px-3 py-2 text-gray-600">{p.mandatsreferenz}</td>
              <td className="px-3 py-2 whitespace-nowrap">
                <span className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${p.seq_typ === 'FRST' ? 'bg-blue-100 text-blue-800' : 'bg-gray-100 text-gray-700'}`}>
                  {sequenzLabel(p.seq_typ)}
                </span>
              </td>
              {mitBeleg && <td className="px-3 py-2 font-mono text-xs text-blue-700">{p.belegnr || '—'}</td>}
            </tr>
          ))}
        </tbody>
        <tfoot className="bg-gray-50 border-t-2 border-gray-300">
          <tr>
            <td colSpan={2} className="px-3 py-2 text-right font-semibold text-gray-700">Summe ({positionen.length})</td>
            <td className="px-3 py-2 text-right tabular-nums font-bold">{EUR(summe)}</td>
            <td colSpan={mitBeleg ? 5 : 4} />
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

function AusschlussTabelle({ titel, eintraege, farbe }: {
  titel: string; eintraege: MietLastschriftAusschluss[]; farbe: 'amber' | 'red'
}) {
  if (eintraege.length === 0) return null
  return (
    <section>
      <h3 className={`text-sm font-semibold mb-2 ${farbe === 'amber' ? 'text-amber-700' : 'text-red-700'}`}>
        {titel} ({eintraege.length})
      </h3>
      <div className="border rounded-lg bg-white overflow-x-auto">
        <table className="w-full text-sm" aria-label={titel}>
          <thead className="bg-gray-50 border-b">
            <tr>
              <th className={th}>Mieter</th>
              <th className={th}>Vertragsnr.</th>
              <th className={thR}>Betrag</th>
              <th className={th}>Grund</th>
            </tr>
          </thead>
          <tbody>
            {eintraege.map(a => (
              <tr key={`${a.mietvertrag_id}-${a.grund_typ}`} className="border-t">
                <td className="px-3 py-2">{a.mieter}</td>
                <td className="px-3 py-2 font-mono text-xs text-gray-600">{a.vertragsnummer}</td>
                <td className="px-3 py-2 text-right tabular-nums">{EUR(a.betrag)}</td>
                <td className={`px-3 py-2 ${farbe === 'amber' ? 'text-amber-700' : 'text-red-700'}`}>{a.grund}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

// ---------------------------------------------------------------------------
// Seite
// ---------------------------------------------------------------------------

export function MieterLastschrift() {
  const objektId = useObjektStore(s => s.selectedId)
  const objektTyp = useObjektStore(s => s.selectedTyp)
  const objektNummer = useObjektStore(s => s.selectedNummer)
  const qc = useQueryClient()

  const [einzugsdatum, setEinzugsdatum] = useState(heuteLokal())
  const [bestaetigen, setBestaetigen] = useState(false)
  const [erstellFehler, setErstellFehler] = useState<string | null>(null)
  const [fehlerListen, setFehlerListen] = useState<ReturnType<typeof listenAusFehler> | null>(null)
  const [ergebnis, setErgebnis] = useState<MietLastschriftErstellenAntwort | null>(null)
  const [downloadFehlerText, setDownloadFehlerText] = useState<string | null>(null)

  const istMietobjekt = !objektTyp || objektTyp === 'ZH' || objektTyp === 'SEV'
  const aktiv = !!objektId && istMietobjekt

  const kandidatenMut = useMutation({
    mutationFn: () => mietLastschriftApi.kandidaten({ objekt: objektId!, einzugsdatum }),
  })

  const laeufeQuery = useQuery({
    queryKey: ['miet-lastschriftlaeufe', 'liste', objektId],
    queryFn: () => mietLastschriftApi.laeufe({ objekt: objektId! }),
    enabled: aktiv,
  })

  const { reset: resetKandidaten } = kandidatenMut
  // Objektwechsel: alles Objektbezogene verwerfen.
  useEffect(() => {
    resetKandidaten()
    setErgebnis(null)
    setErstellFehler(null)
    setFehlerListen(null)
    setDownloadFehlerText(null)
  }, [objektId, resetKandidaten])

  const erstellenMut = useMutation({
    mutationFn: () => mietLastschriftApi.erstellen({ objekt: objektId!, einzugsdatum }),
    onSuccess: antwort => {
      setErgebnis(antwort)
      setErstellFehler(null)
      setFehlerListen(null)
      resetKandidaten()
      for (const key of [
        'miet-lastschriftlaeufe', 'kontoauszug', 'personenkonten-saldo', 'miet-sollstellungen',
        'miet-zahlungen', 'miet-offene-posten',
      ]) {
        qc.invalidateQueries({ queryKey: [key] })
      }
    },
    onError: (e: unknown) => {
      setErstellFehler(apiFehler(e, 'Lastschriftlauf konnte nicht erstellt werden.'))
      setFehlerListen(listenAusFehler(e))
    },
  })

  async function xmlHerunterladen(lauf: Pick<MietLastschriftLauf, 'id' | 'faelligkeitsdatum'>) {
    setDownloadFehlerText(null)
    try {
      const blob = await mietLastschriftApi.xmlDownload(lauf.id)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `lastschrift_${lauf.faelligkeitsdatum.replace(/-/g, '')}${objektNummer ? `_${objektNummer}` : ''}.xml`
      a.click()
      URL.revokeObjectURL(url)
      // Der Download setzt den Lauf serverseitig auf "exportiert".
      qc.invalidateQueries({ queryKey: ['miet-lastschriftlaeufe'] })
    } catch (e) {
      setDownloadFehlerText(await downloadFehler(e))
    }
  }

  function kandidatenLaden() {
    setErgebnis(null)
    setErstellFehler(null)
    setFehlerListen(null)
    kandidatenMut.mutate()
  }

  if (!objektId) {
    return <div className="p-6 text-gray-500">Bitte zuerst ein Objekt in der Seitenleiste auswählen.</div>
  }
  if (!istMietobjekt) {
    return (
      <div className="p-6 text-gray-500">
        Die Mieter-Lastschrift ist nur für Zinshaus- (ZH) und SEV-Objekte verfügbar. Für WEG-Objekte siehe Lastschrift.
      </div>
    )
  }

  const kand = kandidatenMut.data
  const laeufe = laeufeQuery.data ?? []

  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-bold text-gray-900">Mieter-Lastschrift</h1>

      <div className="bg-amber-50 border border-amber-300 rounded px-4 py-3 text-sm text-amber-900">
        {MIETER_LASTSCHRIFT_HINWEIS}
      </div>

      <div className="bg-white border rounded-lg p-4 flex flex-wrap items-end gap-4">
        <div>
          <label htmlFor="ml-einzug" className="block text-sm text-gray-600 mb-1">Einzugsdatum</label>
          <input
            id="ml-einzug" type="date" value={einzugsdatum}
            onChange={e => { setEinzugsdatum(e.target.value); kandidatenMut.reset() }}
            className="rounded border border-gray-300 px-2.5 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-primary-400"
          />
        </div>
        <Button variant="secondary" onClick={kandidatenLaden} disabled={!einzugsdatum || kandidatenMut.isPending}>
          {kandidatenMut.isPending ? 'Lade…' : 'Kandidaten laden'}
        </Button>
      </div>

      {kandidatenMut.isError && <FehlerText text={apiFehler(kandidatenMut.error, 'Kandidaten konnten nicht geladen werden.')} />}

      {kand && (
        <div className="space-y-4">
          {kand.hinweise.length > 0 && (
            <div role="status" aria-label="Hinweise" className="bg-amber-50 border border-amber-300 rounded px-4 py-3 text-sm text-amber-900 space-y-1">
              {kand.hinweise.map((h, i) => <p key={i} className="whitespace-pre-line">{h}</p>)}
            </div>
          )}

          <section>
            <h2 className="font-semibold text-gray-800 mb-2">
              Einziehbare Positionen zum {DATUM(kand.einzugsdatum)} ({kand.anzahl_positionen}, Summe {EUR(kand.summe)})
            </h2>
            <PositionenTabelle positionen={kand.positionen} label="Einziehbare Positionen" />
          </section>

          <AusschlussTabelle titel="Ohne Mandat" eintraege={kand.ohne_mandat} farbe="amber" />
          <AusschlussTabelle titel="Ausgeschlossen" eintraege={kand.ausgeschlossen} farbe="red" />

          <div>
            <Button onClick={() => { setErstellFehler(null); setBestaetigen(true) }} disabled={kand.positionen.length === 0}>
              Lastschriftlauf erstellen und verbuchen
            </Button>
          </div>
        </div>
      )}

      {bestaetigen && (
        <DialogRahmen
          titel="Lastschriftlauf erstellen und verbuchen?"
          onClose={() => setBestaetigen(false)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setBestaetigen(false)}>Abbrechen</Button>
              <Button
                disabled={erstellenMut.isPending}
                onClick={() => { setErstellFehler(null); setBestaetigen(false); erstellenMut.mutate() }}
              >
                {erstellenMut.isPending ? 'Erstelle…' : 'Jetzt erstellen und verbuchen'}
              </Button>
            </>
          }
        >
          <p className="text-sm text-gray-700">
            Einzugsdatum {DATUM(einzugsdatum)}
            {kand ? <> — {kand.anzahl_positionen} Position(en), Summe {EUR(kand.summe)}</> : null}
          </p>
          <p className="text-sm text-gray-700">{MIETER_LASTSCHRIFT_BESTAETIGUNG}</p>
        </DialogRahmen>
      )}

      {erstellenMut.isPending && <div className="text-sm text-gray-500">Lastschriftlauf wird erstellt und verbucht…</div>}

      {erstellFehler && (
        <div className="space-y-3">
          <FehlerText text={erstellFehler} />
          {fehlerListen && (
            <>
              <AusschlussTabelle titel="Ohne Mandat" eintraege={fehlerListen.ohne_mandat} farbe="amber" />
              <AusschlussTabelle titel="Ausgeschlossen" eintraege={fehlerListen.ausgeschlossen} farbe="red" />
            </>
          )}
        </div>
      )}

      {ergebnis && (
        <section aria-label="Ergebnis" className="bg-green-50 border border-green-300 rounded-lg p-4 space-y-3">
          <p className="text-sm text-green-900 font-medium">
            Lastschriftlauf erstellt und verbucht: {ergebnis.ergebnis.anzahl_positionen} Position(en), Summe {EUR(ergebnis.ergebnis.summe)}.
          </p>
          {ergebnis.ergebnis.ohne_mandat.length > 0 && (
            <p className="text-sm text-amber-800">Ohne Mandat: {ergebnis.ergebnis.ohne_mandat.length}</p>
          )}
          {ergebnis.ergebnis.ausgeschlossen.length > 0 && (
            <p className="text-sm text-red-800">Ausgeschlossen: {ergebnis.ergebnis.ausgeschlossen.length}</p>
          )}
          <Button onClick={() => xmlHerunterladen(ergebnis.lauf)}>XML herunterladen</Button>
        </section>
      )}

      {downloadFehlerText && <FehlerText text={downloadFehlerText} />}

      <section>
        <h2 className="font-semibold text-gray-800 mb-2">Bisherige Mieter-Lastschriftläufe</h2>
        {laeufeQuery.isError && <FehlerText text={apiFehler(laeufeQuery.error, 'Läufe konnten nicht geladen werden.')} />}
        {laeufeQuery.isLoading ? (
          <div className="text-sm text-gray-500">Lade Läufe…</div>
        ) : (
          <div className="border rounded-lg bg-white overflow-x-auto">
            <table className="w-full text-sm" aria-label="Lastschriftläufe">
              <thead className="bg-gray-50 border-b">
                <tr>
                  <th className={th}>Einzugsdatum</th>
                  <th className={th}>Bezeichnung</th>
                  <th className={th}>Status</th>
                  <th className={thR}>Positionen</th>
                  <th className={thR}>Summe</th>
                  <th className={th}>Erstellt</th>
                  <th className={thR}>Aktionen</th>
                </tr>
              </thead>
              <tbody>
                {laeufe.length === 0 ? (
                  <tr><td colSpan={7} className="text-center py-6 text-gray-400">Noch keine Mieter-Lastschriftläufe</td></tr>
                ) : laeufe.map(l => (
                  <LaufZeile key={l.id} lauf={l} onXml={() => xmlHerunterladen(l)} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}

function LaufZeile({ lauf, onXml }: { lauf: MietLastschriftLauf; onXml: () => void }) {
  const [offen, setOffen] = useState(false)
  return (
    <>
      <tr className="border-t">
        <td className="px-3 py-2 whitespace-nowrap">{DATUM(lauf.faelligkeitsdatum)}</td>
        <td className="px-3 py-2">{lauf.bezeichnung || '—'}</td>
        <td className="px-3 py-2"><Badge value={lauf.status} /></td>
        <td className="px-3 py-2 text-right tabular-nums">{lauf.anzahl_positionen}</td>
        <td className="px-3 py-2 text-right tabular-nums font-semibold">{EUR(lauf.gesamt_summe)}</td>
        <td className="px-3 py-2 text-gray-500 whitespace-nowrap">
          {DATUM(lauf.erstellt_am)}{lauf.erstellt_von_name ? ` · ${lauf.erstellt_von_name}` : ''}
        </td>
        <td className="px-3 py-2 text-right whitespace-nowrap space-x-2">
          <Button variant="secondary" size="sm" aria-expanded={offen} onClick={() => setOffen(v => !v)}>
            {offen ? 'Details ausblenden' : 'Details'}
          </Button>
          <Button variant="secondary" size="sm" onClick={onXml}>XML herunterladen</Button>
        </td>
      </tr>
      {offen && (
        <tr>
          <td colSpan={7} className="px-4 py-4 bg-gray-50 space-y-4">
            <PositionenTabelle positionen={lauf.positionen} label={`Positionen ${DATUM(lauf.faelligkeitsdatum)}`} mitBeleg />
            <AusschlussTabelle titel="Ohne Mandat" eintraege={lauf.ohne_mandat} farbe="amber" />
            <AusschlussTabelle titel="Ausgeschlossen" eintraege={lauf.ausgeschlossen} farbe="red" />
          </td>
        </tr>
      )}
    </>
  )
}
