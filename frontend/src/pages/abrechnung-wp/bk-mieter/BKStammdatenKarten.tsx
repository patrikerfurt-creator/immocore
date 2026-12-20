import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  mietBkStammdatenApi, type BKObjektFelder, type BKVorbelegung, type BKVorbelegungErgebnis,
} from '../../../api/mietBkStammdaten'
import { apiFehler } from '../../../api/fehler'
import { Button } from '../../../components/ui/Button'
import { FehlerText } from '../../../components/DialogRahmen'
import { SCHLUESSEL_LABEL } from './bkMieter'
import { bkInputCls, bkLabelCls, bkTh, invalidiereBK } from './BKBausteine'

const KOSTENQUELLE_LABEL = {
  buchungen: 'aus Buchungen',
  manuell: 'manuell (z. B. SEV aus WEG-Hausgeldabrechnung)',
} as const

/** Objektfelder der BK-Abrechnung: Kostenquelle, Fälligkeit der Nachzahlung, Personen bei Leerstand (Lesemodus mit „Bearbeiten“). */
export function BKObjektFelderKarte({ objektId, felder }: { objektId: string; felder: BKObjektFelder }) {
  const qc = useQueryClient()
  const [bearbeiten, setBearbeiten] = useState(false)
  const [quelle, setQuelle] = useState(felder.bk_kostenquelle)
  const [tage, setTage] = useState(String(felder.bk_faelligkeit_tage))
  const [personen, setPersonen] = useState(String(felder.bk_leerstand_personen))

  const tageZahl = Number(tage)
  const personenZahl = Number(personen)
  // Das Backend erlaubt 1 bis 120 Tage (CheckConstraint ck_objekt_bk_faelligkeit_bereich).
  const tageOk = tage.trim() !== '' && Number.isInteger(tageZahl) && tageZahl >= 1 && tageZahl <= 120
  const personenOk = personen.trim() !== '' && Number.isInteger(personenZahl) && personenZahl >= 0

  const speichern = useMutation({
    mutationFn: () => mietBkStammdatenApi.objektFelder(objektId, {
      bk_kostenquelle: quelle, bk_faelligkeit_tage: tageZahl, bk_leerstand_personen: personenZahl,
    }),
    onSuccess: () => {
      invalidiereBK(qc)
      qc.invalidateQueries({ queryKey: ['objekte'] })
      setBearbeiten(false)
    },
  })

  const abweichung = quelle !== felder.bk_kostenquelle_empfehlung
  const empfehlung = (
    <p className="text-xs text-gray-500 mt-0.5" data-testid="bk-quelle-empfehlung">
      Empfehlung für diesen Objekttyp: {KOSTENQUELLE_LABEL[felder.bk_kostenquelle_empfehlung]}
      {abweichung && ' (weicht von der Empfehlung ab)'}
    </p>
  )

  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="bk-objektfelder">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-gray-800">Objekteinstellungen Betriebskosten</h2>
        {!bearbeiten && (
          <Button size="sm" variant="secondary" onClick={() => {
            setQuelle(felder.bk_kostenquelle); setTage(String(felder.bk_faelligkeit_tage)); setPersonen(String(felder.bk_leerstand_personen))
            speichern.reset(); setBearbeiten(true)
          }}>Bearbeiten</Button>
        )}
      </div>
      {!bearbeiten ? (
        <dl className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-sm">
          <div>
            <dt className="text-xs font-medium text-gray-600">Kostenquelle</dt>
            <dd className="text-gray-800" data-testid="bk-quelle-wert">{KOSTENQUELLE_LABEL[felder.bk_kostenquelle]}</dd>
            {empfehlung}
          </div>
          <div>
            <dt className="text-xs font-medium text-gray-600">Fälligkeit der Nachzahlung</dt>
            <dd className="text-gray-800">{felder.bk_faelligkeit_tage} Tage nach Versand</dd>
          </div>
          <div>
            <dt className="text-xs font-medium text-gray-600">Personen je leerstehender Einheit</dt>
            <dd className="text-gray-800">{felder.bk_leerstand_personen}</dd>
          </div>
        </dl>
      ) : (
        <div className="space-y-3">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label htmlFor="bk-quelle" className={bkLabelCls}>Kostenquelle</label>
              <select id="bk-quelle" className={bkInputCls} value={quelle} onChange={e => setQuelle(e.target.value as typeof quelle)}>
                <option value="buchungen">{KOSTENQUELLE_LABEL.buchungen}</option>
                <option value="manuell">{KOSTENQUELLE_LABEL.manuell}</option>
              </select>
              {empfehlung}
            </div>
            <div>
              <label htmlFor="bk-tage" className={bkLabelCls}>Fälligkeit der Nachzahlung (Tage, 1 bis 120)</label>
              <input id="bk-tage" type="number" min={1} max={120} step={1} className={bkInputCls} value={tage} onChange={e => setTage(e.target.value)} />
            </div>
            <div>
              <label htmlFor="bk-personen" className={bkLabelCls}>Personen bei Leerstand</label>
              <input id="bk-personen" type="number" min={0} step={1} className={bkInputCls} value={personen} onChange={e => setPersonen(e.target.value)} />
            </div>
          </div>
          <div className="flex gap-2">
            <Button size="sm" onClick={() => speichern.mutate()} disabled={!tageOk || !personenOk || speichern.isPending} data-testid="bk-objektfelder-speichern">
              {speichern.isPending ? 'Speichere…' : 'Speichern'}
            </Button>
            <Button size="sm" variant="secondary" onClick={() => setBearbeiten(false)}>Abbrechen</Button>
          </div>
          {speichern.isError && <FehlerText text={apiFehler(speichern.error, 'Die Einstellungen konnten nicht gespeichert werden.')} />}
        </div>
      )}
    </section>
  )
}

export const VORBELEGUNG_HINWEIS =
  'Es wird nie überschrieben. Der Verteilerschlüssel ist der Flächenschlüssel des Objekts, nicht der Konto-Schlüssel 010 (MEA) des Kontenrahmens.'

export function vorbelegungErgebnisText(e: BKVorbelegungErgebnis): string {
  const rest = e.uebersprungen.length > 0 ? `; übersprungen (bereits zugeordnet): ${e.uebersprungen.join(', ')}` : ''
  return `${e.angelegt} Zuordnung(en) angelegt${rest}`
}

/** Vorschläge für noch nicht zugeordnete Konten; „Vorschläge übernehmen“ legt Zuordnungen an (überschreibt nie). */
export function BKVorbelegungKarte({ objektId, vorbelegung }: { objektId: string; vorbelegung: BKVorbelegung[] }) {
  const qc = useQueryClient()
  const [gueltigAb, setGueltigAb] = useState('')
  const [ergebnis, setErgebnis] = useState<BKVorbelegungErgebnis | null>(null)
  const uebernehmen = useMutation({
    mutationFn: () => mietBkStammdatenApi.uebernehmeVorbelegung(objektId, gueltigAb || undefined),
    onSuccess: e => { setErgebnis(e); invalidiereBK(qc) },
  })

  if (vorbelegung.length === 0 && !ergebnis) return null
  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="bk-vorbelegung">
      <h2 className="text-sm font-semibold text-gray-800">Vorschläge für noch nicht zugeordnete Konten</h2>
      {vorbelegung.length > 0 && (
        <>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-gray-50"><tr>
                <th className={bkTh}>Konto</th><th className={bkTh}>Kontoname</th><th className={bkTh}>Kostenart</th>
                <th className={bkTh}>Schlüsselart</th><th className={bkTh}>Verteilerschlüssel</th>
              </tr></thead>
              <tbody className="divide-y">
                {vorbelegung.map(v => (
                  <tr key={v.kontonummer} data-testid="bk-vorbelegung-zeile">
                    <td className="px-3 py-2 font-mono">{v.kontonummer}</td>
                    <td className="px-3 py-2">{v.kontoname}</td>
                    <td className="px-3 py-2">{v.kostenart_bezeichnung}</td>
                    <td className="px-3 py-2">{SCHLUESSEL_LABEL[v.schluessel_art]}</td>
                    <td className="px-3 py-2">
                      {v.verteilerschluessel_bezeichnung
                        ?? (v.schluessel_art === 'flaeche'
                          ? <span className="text-amber-700" data-testid="bk-vorbelegung-ohne-schluessel">kein eindeutiger Flächenschlüssel, wird Hindernis</span>
                          : '—')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label htmlFor="bk-vb-ab" className={bkLabelCls}>Gültig ab (leer = Beginn des ältesten Wirtschaftsjahres)</label>
              <input id="bk-vb-ab" type="date" className="border border-gray-300 rounded px-2.5 py-1.5 text-sm" value={gueltigAb}
                onChange={e => setGueltigAb(e.target.value)} />
            </div>
            <Button onClick={() => uebernehmen.mutate()} disabled={uebernehmen.isPending} data-testid="bk-vorbelegung-uebernehmen">
              {uebernehmen.isPending ? 'Übernehme…' : 'Vorschläge übernehmen'}
            </Button>
          </div>
        </>
      )}
      {ergebnis && <p className="text-sm text-green-700" role="status" data-testid="bk-vorbelegung-ergebnis">{vorbelegungErgebnisText(ergebnis)}</p>}
      {uebernehmen.isError && <FehlerText text={apiFehler(uebernehmen.error, 'Die Vorschläge konnten nicht übernommen werden.')} />}
      <p className="text-xs text-gray-500">{VORBELEGUNG_HINWEIS}</p>
    </section>
  )
}
