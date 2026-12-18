import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { mietKautionApi, type KautionAbstimmung } from '../../api/mietKaution'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { FehlerText } from '../../components/DialogRahmen'
import { useObjektStore } from '../../stores/objekt'
import { SchalterAusHinweis } from './MietKautionBausteine'
import {
  ANLAGEART_LABEL, LISTE_STICHTAG_HINWEIS, PHASE_LABEL, RATEN_HINWEIS, ZAHLSTATUS_LABEL, heuteIso, kautionDatum, kautionEuro,
} from './mietKaution'
import { istMietobjektOderUnbekannt } from './ustVoranmeldungHilfen'

export const MIETKAUTION_PFAD = '/buchhaltung/mietkautionen'

const th = 'text-left px-3 py-2 text-gray-600 font-medium whitespace-nowrap'
const thR = 'text-right px-3 py-2 text-gray-600 font-medium whitespace-nowrap'

function Zeile({
  label, wert, status, testid,
}: { label: string; wert: string; status: 'ok' | 'fehler' | 'hinweis' | 'neutral'; testid: string }) {
  const farbe = status === 'ok' ? 'text-green-700' : status === 'fehler' ? 'text-red-700' : status === 'hinweis' ? 'text-amber-700' : 'text-gray-600'
  return (
    <tr>
      <td className="pr-6 text-gray-600">{label}</td>
      <td className={`text-right tabular-nums font-semibold ${farbe}`} data-testid={testid}>{wert}</td>
    </tr>
  )
}

/**
 * Abstimmung der Kautionen eines Objekts: K1 (Fehler) Hauptbuch 1650 über alle Wirtschaftsjahre = Nebenbuch, K3 (Fehler) jede aktive
 * Verrechnung hat eine Mietzahlung, K2 (nur Hinweis) Barkaution-Bestand gegen den Saldo des Kautionsbank-Sachkontos.
 */
export function KautionAbstimmungBox({ a }: { a: KautionAbstimmung }) {
  const k1fehler = a.k1.status === 'fehler'
  const k3fehler = a.k3.status === 'fehler'
  const k2 = a.k2
  return (
    <div className="bg-white border rounded-lg p-4 space-y-2" data-testid="kaution-abstimmung">
      <h2 className="text-sm font-semibold text-gray-800">Abstimmung Mietkautionen</h2>
      <table className="text-sm">
        <tbody>
          <Zeile label="Anzahl Kautionen" wert={String(a.anzahl_kautionen)} status="neutral" testid="kaution-abst-anzahl" />
          <Zeile label="K1 Hauptbuch 1650 (alle Wirtschaftsjahre)" wert={kautionEuro(a.k1.hauptbuch_1650)} status="neutral" testid="kaution-abst-k1-haupt" />
          <Zeile label="K1 Summe der Kautionsbestände (Nebenbuch)" wert={kautionEuro(a.k1.nebenbuch_summe)} status="neutral" testid="kaution-abst-k1-neben" />
          <Zeile label="K1 Abweichung" wert={kautionEuro(a.k1.abweichung)} status={k1fehler ? 'fehler' : 'ok'} testid="kaution-abst-k1" />
          <Zeile
            label="K3 Verrechnungen ohne Mietzahlung" wert={String(a.k3.anzahl)} status={k3fehler ? 'fehler' : 'ok'}
            testid="kaution-abst-k3"
          />
          <Zeile
            label="K2 Barkautionen laut Nebenbuch" wert={kautionEuro(k2.bar_bestand)} status="neutral" testid="kaution-abst-k2-bestand"
          />
          {k2.status !== 'nicht_pruefbar' && (
            <>
              <Zeile
                label={`K2 Saldo Kautionsbank ${k2.kautionsbank_konten.join(', ')}`} wert={kautionEuro(k2.kautionsbank_saldo)}
                status="neutral" testid="kaution-abst-k2-saldo"
              />
              <Zeile label="K2 Abweichung (Hinweis)" wert={kautionEuro(k2.abweichung)} status={k2.status === 'hinweis' ? 'hinweis' : 'ok'} testid="kaution-abst-k2" />
            </>
          )}
        </tbody>
      </table>
      {k1fehler && (
        <p role="alert" className="text-xs text-red-700" data-testid="kaution-abst-k1-fehler">
          Fehler K1: {a.k1.text} Das Hauptbuch 1650 stimmt nicht mit den Kautionsbeständen überein — bitte prüfen.
        </p>
      )}
      {k3fehler && (
        <p role="alert" className="text-xs text-red-700" data-testid="kaution-abst-k3-fehler">
          Fehler K3: {a.k3.anzahl} aktive Verrechnung(en) ohne Mietzahlung — inkonsistenter Datenstand, bitte prüfen. {a.k3.text}
        </p>
      )}
      {k2.status === 'hinweis' && (
        <p className="text-xs text-amber-800" data-testid="kaution-abst-k2-hinweis">Hinweis K2: {k2.text}</p>
      )}
      {k2.status === 'nicht_pruefbar' && (
        <p className="text-xs text-gray-500" data-testid="kaution-abst-k2-nicht-pruefbar">
          K2 nicht prüfbar: keine Barkaution mit hinterlegtem Anlage-Sachkonto. {k2.text}
        </p>
      )}
      {k2.status === 'ok' && <p className="text-xs text-gray-500">K2: Bestand der Barkautionen und Saldo des Kautionsbank-Kontos stimmen überein.</p>}
    </div>
  )
}

function ladeCsv(blob: Blob, dateiname: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = dateiname
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

export function MietKautionen() {
  const objektId = useObjektStore(s => s.selectedId)
  const objektTyp = useObjektStore(s => s.selectedTyp)
  const [stichtag, setStichtag] = useState(heuteIso())
  const [exportFehler, setExportFehler] = useState<string | null>(null)
  const [exportiert, setExportiert] = useState(false)

  const mietobjekt = istMietobjektOderUnbekannt(objektTyp)
  const aktiv = !!objektId && mietobjekt
  const uebersicht = useQuery({
    queryKey: ['miet-kaution', 'liste', 'objekt', objektId],
    queryFn: () => mietKautionApi.liste({ objekt: objektId! }),
    enabled: aktiv,
  })
  const liste = useQuery({
    queryKey: ['miet-kaution', 'kautionsliste', objektId, stichtag],
    queryFn: () => mietKautionApi.kautionsliste(objektId!, stichtag || undefined),
    enabled: aktiv,
  })

  async function exportiere() {
    if (!objektId || exportiert) return
    setExportFehler(null); setExportiert(true)
    try {
      ladeCsv(await mietKautionApi.listeExport(objektId, stichtag || undefined), `kautionsliste-${stichtag || heuteIso()}.csv`)
    } catch (e) {
      setExportFehler(apiFehler(e, 'Der CSV-Export ist fehlgeschlagen.'))
    } finally {
      setExportiert(false)
    }
  }

  if (!objektId) return <div className="p-6 text-gray-500">Bitte zuerst ein Objekt auswählen.</div>
  if (!mietobjekt) {
    return (
      <div className="p-6 text-gray-600" data-testid="kaution-nur-mietobjekt">
        Mietkautionen gibt es nur für Zinshaus- und SEV-Objekte, nicht für WEG.
      </div>
    )
  }

  const z = liste.data
  return (
    <div className="p-6 space-y-4 max-w-7xl">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-xl font-bold text-gray-900">Mietkautionen</h1>
          <p className="text-sm text-gray-500">
            Kautionsliste je Objekt (Nebenbuch je Vertrag, Sammelkonto 1650). Buchungen erfolgen am Mieterkonto
            (<Link to="/buchhaltung/debitoren" className="text-blue-600 hover:underline">Debitoren</Link>) und im E-Banking.
          </p>
        </div>
        <div className="flex items-end gap-2">
          <div>
            <label htmlFor="kl-stichtag" className="block text-xs font-medium text-gray-600 mb-1">Stichtag</label>
            <input
              id="kl-stichtag" type="date" value={stichtag} onChange={e => setStichtag(e.target.value)}
              className="text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400"
            />
          </div>
          <Button variant="secondary" onClick={exportiere} disabled={exportiert || !z}>
            {exportiert ? 'Exportiere…' : 'CSV-Export'}
          </Button>
        </div>
      </div>

      {uebersicht.data && !uebersicht.data.kaution_aktiv && <SchalterAusHinweis />}
      {exportFehler && <FehlerText text={exportFehler} />}
      {uebersicht.isError && <FehlerText text={apiFehler(uebersicht.error, 'Die Mietkautionen konnten nicht geladen werden.')} />}
      {uebersicht.data?.abstimmung && <KautionAbstimmungBox a={uebersicht.data.abstimmung} />}

      {stichtag && stichtag < heuteIso() && (
        <p className="text-xs text-amber-800 bg-amber-50 border border-amber-300 rounded px-3 py-2" data-testid="kaution-liste-stichtag-hinweis">
          {LISTE_STICHTAG_HINWEIS}
        </p>
      )}
      {liste.isError && <FehlerText text={apiFehler(liste.error, 'Die Kautionsliste konnte nicht geladen werden.')} />}
      {liste.isLoading && <div className="text-sm text-gray-500">Lade Kautionsliste…</div>}

      {z && (
        <div className="bg-white rounded-lg border overflow-x-auto">
          <table className="w-full text-sm" aria-label="Kautionsliste">
            <thead className="bg-gray-50 border-b">
              <tr>
                <th className={th}>Vertrag</th>
                <th className={th}>Mieter</th>
                <th className={th}>Einheit</th>
                <th className={th}>Phase</th>
                <th className={th}>Anlage</th>
                <th className={thR}>Soll</th>
                <th className={thR}>Bestand</th>
                <th className={thR}>Offen</th>
                <th className={thR} title={RATEN_HINWEIS}>Ratenrückstand</th>
                <th className={thR}>Zinsen</th>
              </tr>
            </thead>
            <tbody>
              {z.kautionen.length === 0 ? (
                <tr><td colSpan={10} className="px-3 py-8 text-center text-gray-400" data-testid="kaution-liste-leer">Keine Mietkautionen im Objekt.</td></tr>
              ) : z.kautionen.map(k => (
                <tr key={k.kaution_id} className="border-t" data-testid="kaution-liste-zeile">
                  <td className="px-3 py-2 font-mono text-xs">{k.vertragsnummer}</td>
                  <td className="px-3 py-2">{k.mieter_name}</td>
                  <td className="px-3 py-2 text-gray-500">{k.einheit_nr}</td>
                  <td className="px-3 py-2">{PHASE_LABEL[k.phase]}</td>
                  <td className="px-3 py-2 text-xs text-gray-600">
                    {ANLAGEART_LABEL[k.anlageart]}
                    {k.anlage_institut ? ` · ${k.anlage_institut}` : ''}
                    {k.anlage_iban ? ` · ${k.anlage_iban}` : ''}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums">{kautionEuro(k.soll_betrag)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {kautionEuro(k.bestand)}
                    <div className="text-[10px] text-gray-400">{ZAHLSTATUS_LABEL[k.zahlstatus]}</div>
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums">{kautionEuro(k.offen)}</td>
                  <td className={`px-3 py-2 text-right tabular-nums ${Number(k.ratenrueckstand) > 0 ? 'text-red-700' : ''}`}>{kautionEuro(k.ratenrueckstand)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{kautionEuro(k.zinsen_kumuliert)}</td>
                </tr>
              ))}
            </tbody>
            {z.kautionen.length > 0 && (
              <tfoot>
                <tr className="border-t font-semibold bg-gray-50" data-testid="kaution-liste-summe">
                  <td className="px-3 py-2" colSpan={5}>Summe zum {kautionDatum(z.stichtag)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{kautionEuro(z.summen.soll)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{kautionEuro(z.summen.bestand)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{kautionEuro(z.summen.offen)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{kautionEuro(z.summen.rueckstand)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{kautionEuro(z.summen.zinsen)}</td>
                </tr>
              </tfoot>
            )}
          </table>
        </div>
      )}
      <p className="text-xs text-gray-500">{RATEN_HINWEIS}</p>
    </div>
  )
}
