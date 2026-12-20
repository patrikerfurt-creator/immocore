import { Button } from '../../../../components/ui/Button'
import { BUCHUNGSSTATUS_LABEL, HINWEIS_VERSAND_6D, bkDatum, bkEuro } from '../bkMieter'
import { bkTh } from '../BKBausteine'
import type { SchrittProps } from './BKSchrittTypen'

const KOMMT_6D = 'Kommt mit Stufe 6d'

/** Schritt 8: Versand (Stub, N68). PDF-Erzeugung und Versand folgen in Stufe 6d; hier steht nur der Buchungsstand je Mieter. */
export function BKSchrittVersand({ abrechnung: a }: SchrittProps) {
  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="bk-schritt-versand">
      <h2 className="text-sm font-semibold text-gray-800">Versand</h2>
      <p className="text-sm text-amber-900 bg-amber-50 border border-amber-300 rounded px-3 py-2" data-testid="bk-versand-hinweis">{HINWEIS_VERSAND_6D}</p>
      {a.mieterabrechnungen.length === 0 ? (
        <p className="text-sm text-gray-500">Noch keine Mieterabrechnungen.</p>
      ) : (
        <table className="w-full text-sm" data-testid="bk-versand-tabelle">
          <thead className="bg-gray-50"><tr>
            <th className={bkTh}>Einheit</th><th className={bkTh}>Mieter</th><th className={bkTh}>Buchungsstand</th>
            <th className={bkTh}>Nachzahlung (OPOS) / Gutschrift</th><th className={bkTh}>Fällig</th>
          </tr></thead>
          <tbody className="divide-y">
            {a.mieterabrechnungen.map(m => (
              <tr key={m.mietvertrag} data-testid="bk-versand-zeile">
                <td className="px-3 py-2">{m.einheit_nr}</td>
                <td className="px-3 py-2">{m.mieter_name} <span className="text-xs text-gray-500">{m.vertragsnummer}</span></td>
                <td className="px-3 py-2" data-testid="bk-versand-status">{m.buchungsstatus ? BUCHUNGSSTATUS_LABEL[m.buchungsstatus] : '—'}</td>
                <td className="px-3 py-2">
                  {m.sollstellung
                    ? <span data-testid="bk-versand-opos">{m.sollstellung.opos_nr} ({bkEuro(m.sollstellung.summe_brutto)})</span>
                    : m.gutschrift
                      ? <span data-testid="bk-versand-gutschrift">Gutschrift {bkEuro(m.gutschrift.betrag)}</span>
                      : '—'}
                </td>
                <td className="px-3 py-2 whitespace-nowrap">{m.sollstellung ? bkDatum(m.sollstellung.faellig_am) : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" size="sm" variant="secondary" disabled title={KOMMT_6D} data-testid="bk-pdf-erzeugen">PDF erzeugen</Button>
        <Button type="button" size="sm" variant="secondary" disabled title={KOMMT_6D} data-testid="bk-versenden">Versenden</Button>
        <span className="text-xs text-gray-500">{KOMMT_6D}</span>
      </div>
    </section>
  )
}
