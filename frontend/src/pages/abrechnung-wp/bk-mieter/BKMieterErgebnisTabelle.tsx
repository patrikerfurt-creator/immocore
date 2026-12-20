import { Fragment, useState } from 'react'
import type { BKMieterabrechnung } from '../../../api/mietBkAbrechnung'
import { Button } from '../../../components/ui/Button'
import {
  ART_LABEL, bkEuro, ergebnisText, kostenAnzeige, ustSatzText, vzAnzeige, zeitraumText,
} from './bkMieter'
import { bkTh, bkThR } from './BKBausteine'

interface Props {
  zeilen: BKMieterabrechnung[]
  editierbar: boolean
  onAltsystem: (m: BKMieterabrechnung) => void
  /** Ab Version 2: „bisher verbucht“ und Differenz (zu buchender Betrag) zusätzlich anzeigen. */
  korrektur?: boolean
}

function Betraege({ a }: { a: ReturnType<typeof kostenAnzeige> }) {
  if (!a.steuerpflichtig) {
    return <div><span>{bkEuro(a.betrag)}</span> <span className="text-xs text-gray-500">steuerfrei</span></div>
  }
  return (
    <div className="text-xs leading-5">
      <div>netto {bkEuro(a.netto)}</div><div>USt {bkEuro(a.ust)}</div><div className="font-medium">brutto {bkEuro(a.brutto)}</div>
    </div>
  )
}

function altsystemBetrag(m: BKMieterabrechnung): { betrag: number; vorhanden: boolean } {
  const netto = Math.round(Number(m.vz_altsystem_netto) * 100)
  const ust = m.umsatzsteuer_option ? Math.round(Number(m.vz_altsystem_ust) * 100) : 0
  return { betrag: (netto + ust) / 100, vorhanden: netto !== 0 || ust !== 0 }
}

/**
 * Eine Zeile je Vertrag: Kosten, Vorauszahlungen, Altsystem-Vorauszahlung und Ergebnis. Steuerfreie Verträge zeigen nur einen Betrag und
 * nie eine USt-Zahl (N71). Aufklappbar: die Positionen mit Wert Nutzer/Gesamt, Tagen und Anteil.
 */
export function BKMieterErgebnisTabelle({ zeilen, editierbar, onAltsystem, korrektur = false }: Props) {
  const [offen, setOffen] = useState<Record<string, boolean>>({})
  if (zeilen.length === 0) return <p className="text-sm text-gray-500" data-testid="bk-mieter-leer">Keine Mieterabrechnungen.</p>
  const spalten = 8 + (korrektur ? 2 : 0)
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm" data-testid="bk-mieter-tabelle">
        <thead className="bg-gray-50"><tr>
          <th className={bkTh}>Einheit</th><th className={bkTh}>Mieter</th><th className={bkTh}>Zeitraum</th><th className={bkTh}>Art</th>
          <th className={bkThR}>Kosten</th><th className={bkThR}>Vorauszahlungen</th><th className={bkThR}>Altsystem</th>
          {korrektur && <><th className={bkThR}>Bisher verbucht</th><th className={bkThR}>Differenz</th></>}
          <th className={bkThR}>Ergebnis</th>
        </tr></thead>
        <tbody className="divide-y">
          {zeilen.map(m => {
            const alt = altsystemBetrag(m)
            const aufgeklappt = !!offen[m.mietvertrag]
            return (
              <Fragment key={m.mietvertrag}>
                <tr className="align-top" data-testid="bk-mieter-zeile" data-steuerfrei={!m.umsatzsteuer_option ? 'ja' : 'nein'}>
                  <td className="px-3 py-2">{m.einheit_nr}</td>
                  <td className="px-3 py-2">{m.mieter_name}<div className="text-xs text-gray-500">{m.vertragsnummer}</div></td>
                  <td className="px-3 py-2 whitespace-nowrap">{zeitraumText(m.von, m.bis)}<div className="text-xs text-gray-500">{m.tage} Tage</div></td>
                  <td className="px-3 py-2">
                    {ART_LABEL[m.mietverhaeltnis_art as keyof typeof ART_LABEL] ?? '—'}
                    {m.umsatzsteuer_option && <div className="text-xs text-gray-500">USt {ustSatzText(m.ust_satz)}</div>}
                  </td>
                  <td className="px-3 py-2 text-right" data-testid="bk-mieter-kosten"><Betraege a={kostenAnzeige(m)} /></td>
                  <td className="px-3 py-2 text-right" data-testid="bk-mieter-vz">
                    <Betraege a={vzAnzeige(m)} />
                    <div className="text-xs text-gray-500">bezahlt {bkEuro(m.vz_bezahlt)} / offen {bkEuro(m.vz_offen)} (nur Info)</div>
                  </td>
                  <td className="px-3 py-2 text-right whitespace-nowrap" data-testid="bk-mieter-altsystem">
                    {alt.vorhanden ? bkEuro(alt.betrag) : '—'}
                    {editierbar && (
                      <div>
                        <button type="button" className="text-xs text-primary-600 hover:underline" onClick={() => onAltsystem(m)} data-testid="bk-altsystem-oeffnen">
                          {alt.vorhanden ? 'ändern' : 'erfassen'}
                        </button>
                      </div>
                    )}
                  </td>
                  {korrektur && (
                    <>
                      <td className="px-3 py-2 text-right">{bkEuro(m.vorher_verbucht_brutto)}</td>
                      <td className="px-3 py-2 text-right" data-testid="bk-mieter-differenz">{bkEuro(m.buchung_brutto)}</td>
                    </>
                  )}
                  <td className="px-3 py-2 text-right font-medium whitespace-nowrap" data-testid="bk-mieter-ergebnis">
                    {ergebnisText(m)}
                    <div>
                      <Button size="sm" variant="ghost" aria-expanded={aufgeklappt} onClick={() => setOffen(o => ({ ...o, [m.mietvertrag]: !aufgeklappt }))}
                        data-testid="bk-mieter-details">{aufgeklappt ? 'Positionen ausblenden' : 'Positionen'}</Button>
                    </div>
                  </td>
                </tr>
                {aufgeklappt && (
                  <tr className="bg-gray-50" data-testid="bk-mieter-positionen">
                    <td colSpan={spalten} className="px-3 py-2">
                      <table className="w-full text-xs">
                        <thead><tr>
                          <th className={bkTh}>Position</th><th className={bkThR}>Wert Nutzer</th><th className={bkThR}>Wert gesamt</th>
                          <th className={bkThR}>Tage</th><th className={bkThR}>Anteil</th>
                          <th className={bkThR}>{m.umsatzsteuer_option ? 'Netto' : 'Betrag'}</th>{m.umsatzsteuer_option && <th className={bkThR}>Brutto</th>}
                        </tr></thead>
                        <tbody>
                          {m.positionen.map((p, i) => (
                            <tr key={p.id ?? `${p.kostenposition}-${i}`}>
                              <td className="px-3 py-1">{p.bezeichnung}</td>
                              <td className="px-3 py-1 text-right">{Number(p.wert_nutzer).toLocaleString('de-DE')}</td>
                              <td className="px-3 py-1 text-right">{Number(p.wert_gesamt).toLocaleString('de-DE')}</td>
                              <td className="px-3 py-1 text-right">{p.tage}</td>
                              <td className="px-3 py-1 text-right">{(Number(p.anteil) * 100).toLocaleString('de-DE', { maximumFractionDigits: 4 })} %</td>
                              <td className="px-3 py-1 text-right">{bkEuro(m.umsatzsteuer_option ? p.betrag_netto : p.betrag_brutto)}</td>
                              {m.umsatzsteuer_option && <td className="px-3 py-1 text-right">{bkEuro(p.betrag_brutto)}</td>}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </td>
                  </tr>
                )}
              </Fragment>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
