import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { mietZahlungApi } from '../../api/mietZahlung'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { useObjektStore } from '../../stores/objekt'
import { NebenforderungBadge } from './NebenforderungBadge'
import { SaldovortragAbstimmungBox, useSaldovortraegeObjekt } from './MietSaldovortrag'

export const MIETER_OP_MAHNHINWEIS =
  'Das Mahnwesen für Mieter gibt es unter „Mahnwesen Mieter“, es ist aber noch hinter einem Freigabe-Schalter (Steuerberater/Anwalt); bis zur Freigabe bitte manuell mahnen.'
export const MIETER_OP_MAHNLINK_TEXT = 'Zum Mahnwesen Mieter'
export const MIETER_GUTHABEN_WARNUNG =
  'Die umsatzsteuerliche Behandlung von Guthaben auf steuerpflichtigen Verträgen (Vorauszahlung, Entstehung der USt mit Vereinnahmung) ist noch mit dem Steuerberater abzustimmen.'

const EUR = (v: string | number | null | undefined) =>
  Number(v ?? 0).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })
const DATUM = (s: string) => {
  const [j, m, t] = s.slice(0, 10).split('-')
  return j && m && t ? `${t}.${m}.${j}` : s
}
const PERIODE = (s: string) => {
  const [j, m] = s.slice(0, 7).split('-')
  return j && m ? `${m}/${j}` : s
}

function heuteLokal(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const METHODE_LABEL: Record<string, string> = { soll: 'Soll', ist: 'Ist' }
const METHODE_TITEL: Record<string, string> = {
  soll: 'Soll-Versteuerung: wird sofort gebucht',
  ist: 'Ist-Versteuerung: nur Nebenbuch',
}

const th = 'text-left px-3 py-2 text-gray-600 font-medium whitespace-nowrap'
const thR = 'text-right px-3 py-2 text-gray-600 font-medium whitespace-nowrap'

export function MieterOffenePosten() {
  const objektId = useObjektStore(s => s.selectedId)
  const objektTyp = useObjektStore(s => s.selectedTyp)
  const [stichtag, setStichtag] = useState(heuteLokal())
  const [nurUeberfaellig, setNurUeberfaellig] = useState(false)
  const [exportFehler, setExportFehler] = useState<string | null>(null)
  const [exportiert, setExportiert] = useState(false)

  const istMietobjekt = !objektTyp || objektTyp === 'ZH' || objektTyp === 'SEV'
  const aktiv = !!objektId && istMietobjekt && !!stichtag

  const opQuery = useQuery({
    queryKey: ['miet-offene-posten', objektId, stichtag, nurUeberfaellig],
    queryFn: () => mietZahlungApi.offenePosten({ objekt: objektId!, stichtag, nur_ueberfaellig: nurUeberfaellig }),
    enabled: aktiv,
  })

  const guthabenQuery = useQuery({
    queryKey: ['miet-guthaben', objektId, stichtag],
    queryFn: () => mietZahlungApi.guthabenUebersicht({ objekt: objektId!, stichtag }),
    enabled: aktiv,
  })

  // USt-Angaben steuerpflichtiger Saldovorträge (Label „Saldovortrag (inkl. x % USt)“); gleiche Abfrage wie die Abstimmungsbox.
  const saldovortraege = useSaldovortraegeObjekt(objektId, !!objektId && istMietobjekt).data

  if (!objektId) {
    return <div className="p-6 text-gray-500">Bitte zuerst ein Objekt in der Seitenleiste auswählen.</div>
  }

  if (!istMietobjekt) {
    return (
      <div className="p-6 text-gray-500">
        Die Mieter-Offene-Posten-Liste ist nur für Zinshaus- (ZH) und SEV-Objekte verfügbar. Für WEG-Objekte siehe Debitoren.
      </div>
    )
  }

  async function exportieren() {
    setExportFehler(null)
    setExportiert(false)
    try {
      const blob = await mietZahlungApi.offenePostenExport({
        objekt: objektId!, stichtag, nur_ueberfaellig: nurUeberfaellig,
      })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `mieter-offene-posten-${stichtag}.csv`
      a.click()
      URL.revokeObjectURL(url)
      setExportiert(true)
    } catch (e) {
      setExportFehler(apiFehler(e, 'CSV-Export fehlgeschlagen.'))
    }
  }

  const op = opQuery.data
  const guthaben = guthabenQuery.data

  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-bold text-gray-900">Mieter-Offene-Posten</h1>

      <div className="bg-amber-50 border border-amber-300 rounded px-4 py-3 text-sm text-amber-900">
        {MIETER_OP_MAHNHINWEIS}{' '}
        <Link to="/buchhaltung/mahnwesen-mieter" className="underline font-medium">{MIETER_OP_MAHNLINK_TEXT}</Link>
      </div>

      <div className="bg-white border rounded-lg p-4 flex flex-wrap items-end gap-4">
        <div>
          <label htmlFor="mop-stichtag" className="block text-sm text-gray-600 mb-1">Stichtag</label>
          <input
            id="mop-stichtag"
            type="date"
            value={stichtag}
            onChange={e => setStichtag(e.target.value)}
            className="rounded border border-gray-300 px-2.5 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-primary-400"
          />
        </div>
        <label className="flex items-center gap-2 text-sm text-gray-700 pb-1.5">
          <input
            type="checkbox"
            checked={nurUeberfaellig}
            onChange={e => setNurUeberfaellig(e.target.checked)}
          />
          nur überfällig
        </label>
        <div className="ml-auto">
          <Button variant="secondary" size="sm" onClick={exportieren} disabled={!stichtag}>
            CSV exportieren
          </Button>
        </div>
      </div>

      {exportFehler && (
        <div role="alert" className="bg-red-50 border border-red-200 rounded p-3 text-sm text-red-700 whitespace-pre-line">
          {exportFehler}
        </div>
      )}
      {exportiert && <div className="text-xs text-green-700">CSV wurde erzeugt.</div>}

      <SaldovortragAbstimmungBox objektId={objektId} />

      {opQuery.isError && (
        <div role="alert" className="bg-red-50 border border-red-200 rounded p-3 text-sm text-red-700 whitespace-pre-line">
          {apiFehler(opQuery.error, 'Offene Posten konnten nicht geladen werden.')}
        </div>
      )}

      {opQuery.isLoading ? (
        <div className="text-sm text-gray-500">Lade offene Posten…</div>
      ) : op && (
        <>
          <div className="border rounded-lg bg-white overflow-x-auto">
            <table className="w-full text-sm" aria-label="Offene Posten">
              <thead className="bg-gray-50 border-b">
                <tr>
                  <th className={th}>OPOS-Nr.</th>
                  <th className={th}>Mieter</th>
                  <th className={th}>Einheit</th>
                  <th className={th}>Periode</th>
                  <th className={th}>Fällig</th>
                  <th className={thR}>Brutto</th>
                  <th className={thR}>Bezahlt</th>
                  <th className={thR}>Rest</th>
                  <th className={thR}>Tage überfällig</th>
                  <th className={th}>Methode</th>
                </tr>
              </thead>
              <tbody>
                {op.posten.length === 0 ? (
                  <tr>
                    <td colSpan={10} className="text-center py-8 text-gray-400">Keine offenen Posten</td>
                  </tr>
                ) : op.posten.map(p => (
                  <tr key={p.sollstellung_id} className="border-t">
                    <td className="px-3 py-2 font-mono text-xs text-blue-700">
                      {p.opos_nr}
                      <NebenforderungBadge typ={p.typ} saldovortrag={saldovortraege?.find(v => v.id === p.sollstellung_id)} />
                    </td>
                    <td className="px-3 py-2">
                      {p.mieter_name}
                      <span className="ml-1 text-xs text-gray-400">{p.vertragsnummer}</span>
                    </td>
                    <td className="px-3 py-2">{p.einheit_nr}</td>
                    <td className="px-3 py-2 whitespace-nowrap">{PERIODE(p.periode)}</td>
                    <td className="px-3 py-2 whitespace-nowrap">{DATUM(p.faellig_am)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{EUR(p.summe_brutto)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{EUR(p.ist_betrag)}</td>
                    <td className="px-3 py-2 text-right tabular-nums font-semibold">{EUR(p.rest)}</td>
                    <td className={`px-3 py-2 text-right tabular-nums ${p.tage_ueberfaellig > 0 ? 'text-red-600 font-medium' : 'text-gray-400'}`}>
                      {p.tage_ueberfaellig}
                    </td>
                    <td className="px-3 py-2" title={METHODE_TITEL[p.buchungsmethode]}>
                      {METHODE_LABEL[p.buchungsmethode] ?? p.buchungsmethode}
                    </td>
                  </tr>
                ))}
              </tbody>
              <tfoot className="bg-gray-50 border-t-2 border-gray-300">
                <tr>
                  <td colSpan={5} className="px-3 py-2 text-right font-semibold text-gray-700">
                    Gesamt ({op.summe_gesamt.anzahl} Posten)
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums font-semibold">{EUR(op.summe_gesamt.summe_brutto)}</td>
                  <td className="px-3 py-2 text-right tabular-nums font-semibold">{EUR(op.summe_gesamt.ist_betrag)}</td>
                  <td className="px-3 py-2 text-right tabular-nums font-bold">{EUR(op.summe_gesamt.rest)}</td>
                  <td colSpan={2} className="px-3 py-2 text-xs text-gray-500">
                    davon überfällig: {EUR(op.summe_gesamt.rest_ueberfaellig)}
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>

          {op.summen_je_mieter.length > 0 && (
            <section>
              <h2 className="font-semibold text-gray-800 mb-2">Summen je Mieter</h2>
              <div className="border rounded-lg bg-white overflow-x-auto">
                <table className="w-full text-sm" aria-label="Summen je Mieter">
                  <thead className="bg-gray-50 border-b">
                    <tr>
                      <th className={th}>Mieter</th>
                      <th className={th}>Einheit</th>
                      <th className={thR}>Posten</th>
                      <th className={thR}>Brutto</th>
                      <th className={thR}>Bezahlt</th>
                      <th className={thR}>Rest</th>
                      <th className={thR}>davon überfällig</th>
                    </tr>
                  </thead>
                  <tbody>
                    {op.summen_je_mieter.map(m => (
                      <tr key={m.mietvertrag_id} className="border-t">
                        <td className="px-3 py-2">
                          {m.mieter_name}
                          <span className="ml-1 text-xs text-gray-400">{m.vertragsnummer}</span>
                        </td>
                        <td className="px-3 py-2">{m.einheit_nr}</td>
                        <td className="px-3 py-2 text-right tabular-nums">{m.anzahl}</td>
                        <td className="px-3 py-2 text-right tabular-nums">{EUR(m.summe_brutto)}</td>
                        <td className="px-3 py-2 text-right tabular-nums">{EUR(m.ist_betrag)}</td>
                        <td className="px-3 py-2 text-right tabular-nums font-semibold">{EUR(m.rest)}</td>
                        <td className="px-3 py-2 text-right tabular-nums text-red-600">{EUR(m.rest_ueberfaellig)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </>
      )}

      <section>
        <h2 className="font-semibold text-gray-800 mb-2">Guthaben auf steuerpflichtigen Verträgen</h2>
        <div className="bg-amber-50 border border-amber-300 rounded px-4 py-3 text-sm text-amber-900 mb-3">
          {MIETER_GUTHABEN_WARNUNG}
        </div>
        {guthabenQuery.isError && (
          <div role="alert" className="bg-red-50 border border-red-200 rounded p-3 text-sm text-red-700 whitespace-pre-line mb-3">
            {apiFehler(guthabenQuery.error, 'Guthaben-Übersicht konnte nicht geladen werden.')}
          </div>
        )}
        {guthabenQuery.isLoading ? (
          <div className="text-sm text-gray-500">Lade Guthaben…</div>
        ) : guthaben && (
          <div className="border rounded-lg bg-white overflow-x-auto">
            <table className="w-full text-sm" aria-label="Guthaben">
              <thead className="bg-gray-50 border-b">
                <tr>
                  <th className={th}>Konto</th>
                  <th className={th}>Mieter</th>
                  <th className={th}>Zahlung vom</th>
                  <th className={thR}>Zahlung</th>
                  <th className={thR}>Guthaben</th>
                  <th className={thR}>USt-Satz</th>
                  <th className={th}>Methode</th>
                </tr>
              </thead>
              <tbody>
                {guthaben.guthaben.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="text-center py-6 text-gray-400">Kein Guthaben auf steuerpflichtigen Verträgen</td>
                  </tr>
                ) : guthaben.guthaben.map(g => (
                  <tr key={g.zahlung_id} className="border-t">
                    <td className="px-3 py-2 font-mono text-xs text-blue-700">{g.kontonummer}</td>
                    <td className="px-3 py-2">
                      {g.mieter_name}
                      <span className="ml-1 text-xs text-gray-400">{g.vertragsnummer}</span>
                    </td>
                    <td className="px-3 py-2 whitespace-nowrap">{DATUM(g.zahlungsdatum)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{EUR(g.betrag)}</td>
                    <td className="px-3 py-2 text-right tabular-nums font-semibold">{EUR(g.guthaben)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{g.ust_satz != null ? `${g.ust_satz} %` : '—'}</td>
                    <td className="px-3 py-2" title={METHODE_TITEL[g.buchungsmethode]}>
                      {METHODE_LABEL[g.buchungsmethode] ?? g.buchungsmethode}
                    </td>
                  </tr>
                ))}
              </tbody>
              {guthaben.guthaben.length > 0 && (
                <tfoot className="bg-gray-50 border-t-2 border-gray-300">
                  <tr>
                    <td colSpan={4} className="px-3 py-2 text-right font-semibold text-gray-700">Summe Guthaben</td>
                    <td className="px-3 py-2 text-right tabular-nums font-bold">{EUR(guthaben.summe_guthaben)}</td>
                    <td colSpan={2} />
                  </tr>
                </tfoot>
              )}
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
