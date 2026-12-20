import { useState } from 'react'
import type { BKKostenposition } from '../../../../api/mietBkAbrechnung'
import { Button } from '../../../../components/ui/Button'
import { FehlerText } from '../../../../components/DialogRahmen'
import { apiFehler } from '../../../../api/fehler'
import { SCHLUESSEL_LABEL, bkAktionen, bkEuro, gespeicherteExterneVerteilung, istExternePosition } from '../bkMieter'
import { BKWeiter, bkTh, bkThR } from '../BKBausteine'
import { BKExterneVerteilungDialog } from '../BKDialoge'
import { useBKVorschau } from '../bkQueries'
import type { SchrittProps } from './BKSchrittTypen'

/** Schritt 3: Messdienst-Beträge (Heizkosten/Verbrauch) je Vertrag. Die Verträge kommen aus der Vorschau (abrechenbare Verträge, N73). */
export function BKSchrittExtern({ abrechnung: a, onWaehle, onAenderung }: SchrittProps) {
  const [position, setPosition] = useState<BKKostenposition | null>(null)
  const vorschau = useBKVorschau(a.id, true)
  const frei = bkAktionen(a).kostenBearbeiten
  const positionen = a.kostenpositionen.filter(istExternePosition)
  const vertraege = (vorschau.data?.mieterabrechnungen ?? []).map(m => ({
    mietvertrag: m.mietvertrag, vertragsnummer: m.vertragsnummer, mieter_name: m.mieter_name, einheit_nr: m.einheit_nr,
  }))
  const vorher = a.status
  const bereit = vorschau.isSuccess
  const grund = !frei.erlaubt ? frei.grund : vorschau.isLoading ? 'Die Verträge werden geladen…' : !bereit ? 'Die Verträge konnten nicht geladen werden.' : undefined

  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="bk-schritt-extern">
      <h2 className="text-sm font-semibold text-gray-800">Heizkosten/extern</h2>
      {vorschau.isError && <FehlerText text={apiFehler(vorschau.error, 'Die Vorschau konnte nicht geladen werden.')} />}
      {positionen.length === 0 ? (
        <p className="text-sm text-gray-500" data-testid="bk-extern-leer">Keine Kostenpositionen mit Messdienst-Verteilung.</p>
      ) : (
        <table className="w-full text-sm">
          <thead className="bg-gray-50"><tr>
            <th className={bkTh}>Position</th><th className={bkTh}>Schlüssel</th><th className={bkThR}>Brutto</th><th className={bkTh}>Messdienst-Verteilung</th><th />
          </tr></thead>
          <tbody className="divide-y">
            {positionen.map(p => {
              const erfasst = gespeicherteExterneVerteilung(p) !== null
              return (
                <tr key={p.id} data-testid="bk-extern-zeile">
                  <td className="px-3 py-2">{p.bezeichnung}</td>
                  <td className="px-3 py-2">{SCHLUESSEL_LABEL[p.schluessel]}</td>
                  <td className="px-3 py-2 text-right">{bkEuro(p.betrag_brutto)}</td>
                  <td className="px-3 py-2">
                    <span className={`inline-block rounded px-2 py-0.5 text-xs ${erfasst ? 'bg-green-100 text-green-800' : 'bg-amber-100 text-amber-900'}`}>
                      {erfasst ? 'Verteilung erfasst' : 'Verteilung fehlt'}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-right">
                    <Button size="sm" variant="secondary" disabled={!!grund} title={grund} onClick={() => setPosition(p)} data-testid="bk-extern-erfassen">
                      Messdienst-Beträge erfassen
                    </Button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
      {!frei.erlaubt && <p className="text-xs text-gray-500">{frei.grund}</p>}
      <BKWeiter von="extern" onWaehle={onWaehle} />
      {position && (
        <BKExterneVerteilungDialog abrechnungId={a.id} position={position} vertraege={vertraege} onClose={() => setPosition(null)}
          onGespeichert={() => onAenderung(vorher)} />
      )}
    </section>
  )
}
