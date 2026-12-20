import type { BKVerbuchungMieter } from '../../../api/mietBkAbrechnung'
import {
  AUSNAHME_MIN_ZEICHEN, BUCHUNGSART_LABEL, METHODE_LABEL, ZEILE_ART_LABEL, bkDatum, bkEuro, buchungBetraege, steuerText,
} from './bkMieter'
import { bkInputCls, bkLabelCls, bkTh, bkThR } from './BKBausteine'

const betrag = (v: string | number) => bkEuro(Math.abs(Number(v)))

function MieterBetrag({ m }: { m: BKVerbuchungMieter }) {
  const b = buchungBetraege(m)
  if (m.art === 'keine') return <span className="text-gray-500">—</span>
  if (!b.steuerpflichtig) return <span data-testid="bk-buchung-betrag">{betrag(b.betrag)} <span className="text-xs text-gray-500">steuerfrei</span></span>
  return (
    <span className="text-xs leading-5" data-testid="bk-buchung-betrag">
      netto {betrag(b.netto)}, USt {betrag(b.ust)}, <span className="font-medium">brutto {betrag(b.brutto)}</span>
    </span>
  )
}

/**
 * Buchungszeilen je Mieter (Vorschau der Verbuchung). Zeilen mit `buchung === false` stehen kursiv als „nur Nebenbuch“. Steuerfreie Verträge
 * zeigen nur Beträge und „steuerfrei“, nie eine USt-Zahl (N71); eine USt-Zeile zu einem steuerfreien Vertrag wird nicht dargestellt (das Backend meldet sie als Hindernis).
 */
export function BKBuchungszeilenTabelle({ mieter }: { mieter: BKVerbuchungMieter[] }) {
  if (mieter.length === 0) return <p className="text-sm text-gray-500" data-testid="bk-buchung-leer">Keine Mieterabrechnungen zu verbuchen.</p>
  return (
    <div className="space-y-3" data-testid="bk-buchungszeilen">
      {mieter.map(m => {
        const zeilen = m.umsatzsteuer_option ? m.zeilen : m.zeilen.filter(z => z.art !== 'ust')
        return (
          <div key={m.mieterabrechnung} className="border rounded" data-testid="bk-buchung-mieter" data-art={m.art}>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 bg-gray-50 px-3 py-2 text-sm">
              <span className="font-medium">{m.mieter_name}</span>
              <span className="text-xs text-gray-500">{m.vertragsnummer}</span>
              <span className="text-xs text-gray-600">{m.personenkonto_nummer ? `Personenkonto ${m.personenkonto_nummer}` : 'Personenkonto fehlt'}</span>
              <span className="text-xs font-medium" data-testid="bk-buchung-art">{BUCHUNGSART_LABEL[m.art]}</span>
              <MieterBetrag m={m} />
              <span className="text-xs text-gray-600">{METHODE_LABEL[m.methode] ?? m.methode}</span>
              {m.faellig_am && m.art === 'nachzahlung' && <span className="text-xs text-gray-600">fällig {bkDatum(m.faellig_am)}</span>}
              {Number(m.vorher_verbucht_brutto) !== 0 && (
                <span className="text-xs text-gray-600" data-testid="bk-buchung-vorher">bisher verbucht {bkEuro(m.vorher_verbucht_brutto)} (gebucht wird die Differenz)</span>
              )}
            </div>
            {zeilen.length > 0 && (
              <table className="w-full text-sm">
                <thead><tr>
                  <th className={bkTh}>Datum</th><th className={bkTh}>Art</th><th className={bkTh}>Soll</th><th className={bkTh}>Haben</th>
                  <th className={bkTh}>BA</th><th className={bkThR}>Betrag</th><th className={bkTh}>Steuer</th><th className={bkTh}>Hinweis</th>
                </tr></thead>
                <tbody className="divide-y">
                  {zeilen.map((z, i) => (
                    <tr key={i} className={z.buchung ? '' : 'italic text-gray-600'} data-testid="bk-buchungszeile" data-nebenbuch={z.buchung ? 'nein' : 'ja'}>
                      <td className="px-3 py-1.5 whitespace-nowrap">{bkDatum(z.buchungsdatum)}</td>
                      <td className="px-3 py-1.5">{ZEILE_ART_LABEL[z.art]}</td>
                      <td className="px-3 py-1.5">{z.soll || '—'}</td>
                      <td className="px-3 py-1.5">{z.haben || '—'}</td>
                      <td className="px-3 py-1.5">{z.ba}</td>
                      <td className="px-3 py-1.5 text-right tabular-nums">{betrag(z.betrag)}</td>
                      <td className="px-3 py-1.5">{steuerText(m.umsatzsteuer_option, z.ust_satz, z.buchung)}</td>
                      <td className="px-3 py-1.5 text-xs">{z.hinweis}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )
      })}
    </div>
  )
}

/** Fristausnahme (nur Superuser, nur wenn ausschließlich `frist_abgelaufen` blockiert). Verbindlich prüft das Backend (403). */
export function BKFristAusnahmeFeld({ value, onChange }: { value: string; onChange: (t: string) => void }) {
  const n = value.trim().length
  return (
    <div className="space-y-1" data-testid="bk-frist-ausnahme">
      <label htmlFor="bk-frist-ausnahme-text" className={bkLabelCls}>Ausnahme von der Abrechnungsfrist begründen (nur Administrator)</label>
      <textarea id="bk-frist-ausnahme-text" className={bkInputCls} rows={2} value={value} onChange={e => onChange(e.target.value)} />
      <p className={`text-xs ${n >= AUSNAHME_MIN_ZEICHEN ? 'text-gray-500' : 'text-amber-700'}`} data-testid="bk-frist-ausnahme-zaehler">
        {n} Zeichen (mind. {AUSNAHME_MIN_ZEICHEN})
      </p>
    </div>
  )
}
