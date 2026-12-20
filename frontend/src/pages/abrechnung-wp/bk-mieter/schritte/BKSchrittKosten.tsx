import { useState } from 'react'
import { mietBkAbrechnungApi, type BKKostenposition } from '../../../../api/mietBkAbrechnung'
import {
  ABWEICHUNG_HINWEIS, QUELLE_LABEL, SCHLUESSEL_LABEL, bkAktionen, bkEuro, hatAbweichung, positionAbweichung,
} from '../bkMieter'
import { BKAktionsButton, BKFehlerAnzeige, BKWeiter, bkTh, bkThR } from '../BKBausteine'
import { BKBestaetigenDialog, BKKostenpositionDialog } from '../BKDialoge'
import { useBKKostenarten, useBKStammdaten } from '../bkQueries'
import { useBKAktion } from '../useBKAktion'
import type { SchrittProps } from './BKSchrittTypen'

/** Schritt 2: Kostenpositionen ermitteln (aus Buchungen), manuell erfassen und löschen. Jede Änderung verwirft die berechneten Mieterabrechnungen. */
export function BKSchrittKosten({ abrechnung: a, objektId, onWaehle, onAenderung }: SchrittProps) {
  const stammdaten = useBKStammdaten(objektId)
  const kostenarten = useBKKostenarten()
  const [neu, setNeu] = useState(false)
  const [loeschen, setLoeschen] = useState<BKKostenposition | null>(null)
  const frei = bkAktionen(a).kostenBearbeiten
  const manuell = stammdaten.data?.objekt.bk_kostenquelle === 'manuell'
  const vorher = a.status
  const ermitteln = useBKAktion(a.id, () => mietBkAbrechnungApi.ermittleKosten(a.id), { onErfolg: () => onAenderung(vorher) })
  const loeschenAktion = useBKAktion(a.id, (positionId: string) => mietBkAbrechnungApi.positionLoeschen(a.id, positionId), {
    onErfolg: () => onAenderung(vorher),
  })
  const sumNetto = a.kostenpositionen.reduce((s, p) => s + Math.round(Number(p.betrag_netto) * 100), 0) / 100
  const sumUst = a.kostenpositionen.reduce((s, p) => s + Math.round(Number(p.ust_beleg) * 100), 0) / 100
  const sumBrutto = a.kostenpositionen.reduce((s, p) => s + Math.round(Number(p.betrag_brutto) * 100), 0) / 100

  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="bk-schritt-kosten">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-gray-800">Kosten</h2>
        <div className="flex flex-wrap items-center gap-3">
          {manuell ? (
            <p className="text-xs text-gray-600" data-testid="bk-kosten-manuell">Kostenquelle manuell: Positionen bitte manuell erfassen.</p>
          ) : (
            <BKAktionsButton freigabe={frei} laeuft={ermitteln.laeuft} testid="bk-kosten-ermitteln" onClick={() => ermitteln.ausfuehren()}>
              {ermitteln.laeuft ? 'Ermittle…' : 'Kosten aus Buchungen ermitteln'}
            </BKAktionsButton>
          )}
          <BKAktionsButton freigabe={frei} testid="bk-position-neu" onClick={() => setNeu(true)}>Manuelle Position</BKAktionsButton>
        </div>
      </div>
      <BKFehlerAnzeige fehler={ermitteln.fehler} />
      {a.kostenpositionen.length === 0 ? (
        <p className="text-sm text-gray-500" data-testid="bk-kosten-leer">Noch keine Kostenpositionen.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-gray-50"><tr>
              <th className={bkTh}>Konto</th><th className={bkTh}>Kostenart</th><th className={bkTh}>Bezeichnung</th><th className={bkTh}>Quelle</th>
              <th className={bkTh}>Schlüssel</th><th className={bkThR}>Netto</th><th className={bkThR}>USt laut Beleg</th><th className={bkThR}>Brutto</th>
              <th className={bkThR}>Gebucht</th><th className={bkThR}>Abweichung</th><th className={bkTh}>Umlegen</th><th className={bkTh}>Begründung</th><th />
            </tr></thead>
            <tbody className="divide-y">
              {a.kostenpositionen.map(p => {
                const { gebucht, abweichung } = positionAbweichung(p)
                const abw = hatAbweichung(abweichung)
                return (
                  <tr key={p.id} data-testid="bk-position-zeile">
                    <td className="px-3 py-2 font-mono">{p.kontonummer || '—'}</td>
                    <td className="px-3 py-2">{p.kostenart_bezeichnung}</td>
                    <td className="px-3 py-2">{p.bezeichnung}</td>
                    <td className="px-3 py-2">{QUELLE_LABEL[p.quelle]}</td>
                    <td className="px-3 py-2">{SCHLUESSEL_LABEL[p.schluessel]}</td>
                    <td className="px-3 py-2 text-right">{bkEuro(p.betrag_netto)}</td>
                    <td className="px-3 py-2 text-right">{bkEuro(p.ust_beleg)}</td>
                    <td className="px-3 py-2 text-right">{bkEuro(p.betrag_brutto)}</td>
                    <td className="px-3 py-2 text-right">{gebucht !== null ? bkEuro(gebucht) : '—'}</td>
                    <td className={`px-3 py-2 text-right ${abw ? 'text-amber-800 bg-amber-50' : ''}`} title={abw ? ABWEICHUNG_HINWEIS : undefined}
                      data-testid={abw ? 'bk-position-abweichung' : undefined}>
                      {abweichung !== null ? bkEuro(abweichung) : '—'}
                    </td>
                    <td className="px-3 py-2">{p.umlegen ? 'ja' : 'nein'}</td>
                    <td className="px-3 py-2 text-gray-600 max-w-[16rem] truncate" title={p.begruendung}>{p.begruendung || '—'}</td>
                    <td className="px-3 py-2 text-right whitespace-nowrap">
                      <button type="button" className="text-xs text-red-600 hover:underline disabled:text-gray-400 disabled:no-underline"
                        disabled={!frei.erlaubt} title={frei.grund} onClick={() => setLoeschen(p)} data-testid="bk-position-loeschen">Löschen</button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
            <tfoot className="bg-gray-50 font-medium">
              <tr data-testid="bk-kosten-summe">
                <td className="px-3 py-2" colSpan={5}>Summe</td>
                <td className="px-3 py-2 text-right">{bkEuro(sumNetto)}</td><td className="px-3 py-2 text-right">{bkEuro(sumUst)}</td>
                <td className="px-3 py-2 text-right">{bkEuro(sumBrutto)}</td><td colSpan={5} />
              </tr>
            </tfoot>
          </table>
        </div>
      )}
      <p className="text-xs text-gray-500">
        Positionen aus Buchungen ersetzt die nächste Ermittlung ohnehin; manuelle Positionen bleiben bis zum Löschen erhalten.
      </p>
      <BKWeiter von="kosten" onWaehle={onWaehle} />
      {neu && (
        <BKKostenpositionDialog abrechnungId={a.id} kostenarten={kostenarten.data ?? []} onClose={() => setNeu(false)}
          onGespeichert={() => onAenderung(vorher)} />
      )}
      {loeschen && (
        <BKBestaetigenDialog
          titel="Kostenposition löschen"
          text={`Die Position „${loeschen.bezeichnung}“ (${bkEuro(loeschen.betrag_brutto)} brutto) wird gelöscht. Berechnete Mieterabrechnungen werden verworfen.`}
          aktion="Löschen"
          onBestaetigen={() => loeschenAktion.ausfuehrenAsync(loeschen.id)}
          onClose={() => setLoeschen(null)}
        />
      )}
    </section>
  )
}
