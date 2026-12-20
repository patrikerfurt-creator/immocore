import { mietBkAbrechnungApi, type BKNutzungsabschnitt } from '../../../../api/mietBkAbrechnung'
import { bkAktionen, bkDatum, gruppiereHinweise } from '../bkMieter'
import { BKAktionsButton, BKFehlerAnzeige, BKWeiter, bkTh, bkThR } from '../BKBausteine'
import { BKHinweisListe } from '../BKHinweisListe'
import { useBKAktion } from '../useBKAktion'
import type { SchrittProps } from './BKSchrittTypen'

/** Schritt 4: Nutzungsabschnitte je Einheit (Vertrag oder Leerstand) und die Vertrags-Hinweise mit den Aktionen. */
export function BKSchrittNutzer({ abrechnung: a, objektId, onWaehle, onAenderung, onVertrag }: SchrittProps) {
  const frei = bkAktionen(a).kostenBearbeiten
  const vorher = a.status
  const ermitteln = useBKAktion(a.id, () => mietBkAbrechnungApi.ermittleAbschnitte(a.id), { onErfolg: () => onAenderung(vorher) })
  const vertragsHinweise = gruppiereHinweise(a.hindernisse).vertraege
  const nachEinheit = new Map<string, BKNutzungsabschnitt[]>()
  for (const n of a.nutzungsabschnitte) nachEinheit.set(n.einheit_nr, [...(nachEinheit.get(n.einheit_nr) ?? []), n])
  const einheiten = [...nachEinheit.keys()].sort((x, y) => x.localeCompare(y, 'de', { numeric: true }))

  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="bk-schritt-nutzer">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-gray-800">Nutzer und Leerstand</h2>
        <BKAktionsButton freigabe={frei} laeuft={ermitteln.laeuft} testid="bk-abschnitte-ermitteln" onClick={() => ermitteln.ausfuehren()}>
          {ermitteln.laeuft ? 'Ermittle…' : 'Nutzungsabschnitte neu ermitteln'}
        </BKAktionsButton>
      </div>
      <BKFehlerAnzeige fehler={ermitteln.fehler} />
      {a.nutzungsabschnitte.length === 0 ? (
        <p className="text-sm text-gray-500" data-testid="bk-abschnitte-leer">Noch keine Nutzungsabschnitte ermittelt.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-gray-50"><tr>
              <th className={bkTh}>Einheit</th><th className={bkTh}>Vertrag/Mieter</th><th className={bkTh}>Von</th><th className={bkTh}>Bis</th>
              <th className={bkThR}>Tage</th><th className={bkThR}>Personen</th>
            </tr></thead>
            <tbody className="divide-y">
              {einheiten.flatMap(nr => (nachEinheit.get(nr) ?? []).map((n, i) => (
                <tr key={n.id} data-testid="bk-abschnitt-zeile" className={n.leerstand ? 'bg-gray-50 text-gray-600' : ''}>
                  <td className="px-3 py-2">{i === 0 ? nr : ''}</td>
                  <td className="px-3 py-2">
                    {n.leerstand ? 'Leerstand (Vermieter)' : <>{n.mieter_name} <span className="text-xs text-gray-500">{n.vertragsnummer}</span></>}
                  </td>
                  <td className="px-3 py-2">{bkDatum(n.von)}</td><td className="px-3 py-2">{bkDatum(n.bis)}</td>
                  <td className="px-3 py-2 text-right">{n.tage}</td><td className="px-3 py-2 text-right">{Number(n.personen)}</td>
                </tr>
              )))}
            </tbody>
          </table>
        </div>
      )}
      {vertragsHinweise.length > 0 && (
        <BKHinweisListe hinweise={vertragsHinweise} objektId={objektId}
          onAktion={e => { if (e.aktion === 'vertrag' && e.hinweis.mietvertrag_id) onVertrag?.(e.hinweis.mietvertrag_id) }} />
      )}
      <BKWeiter von="nutzer" onWaehle={onWaehle} />
    </section>
  )
}
