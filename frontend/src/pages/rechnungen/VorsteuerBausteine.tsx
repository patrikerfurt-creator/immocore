import { useState } from 'react'
import type { VorsteuerKz } from '../../types'
import {
  GEMISCHT_HINWEIS, VORSTEUER_KZ_LABEL, buchungsvorschau, formatCent, istKleinbetrag, nettoUstBrutto,
  normalisiereBetrag, ustVorschlagKleinbetrag,
} from './vorsteuerHilfen'
import type { BuchungsvorschauEingabe } from './vorsteuerHilfen'
import { formatEuro } from '../buchhaltung/ustVoranmeldungHilfen'

/** Kleine Anzeige-Bausteine der Vorsteuer-Masken (Erfassung und Freigabe). Reine Darstellung, keine Finanzlogik. */

/** Zeile „Netto + USt = Brutto“ mit Konsistenzanzeige (brutto − netto = USt; nur Anzeige). */
export function NettoUstBruttoAnzeige({ netto, ust, brutto }: { netto: string; ust: string; brutto: string }) {
  const n = nettoUstBrutto(netto, ust, brutto)
  return (
    <div className="text-xs" data-testid="vorsteuer-nub">
      <div className="text-gray-700">
        Netto {formatCent(n.netto)} + USt {formatCent(n.ust)} = Brutto {formatCent(n.brutto)}
      </div>
      {n.konsistent === true && <div className="text-green-700" data-testid="vorsteuer-nub-ok">✓ Brutto − Netto = USt</div>}
      {n.konsistent === false && (
        <div className="text-orange-700" data-testid="vorsteuer-nub-abweichung">
          ⚠ Brutto − Netto = {formatCent(n.differenz)}, ausgewiesene USt {formatCent(n.ust)} — Beträge prüfen
          (Brutto muss Netto + USt entsprechen).
        </div>
      )}
      {n.konsistent === null && (
        <div className="text-gray-400">Netto-, USt- und Bruttobetrag eintragen, um die Summe zu prüfen.</div>
      )}
    </div>
  )
}

/** Radio „Vorsteuerabzug: voll / nicht abziehbar“ — ohne Vorbelegung (`wert === ''`). */
export function VorsteuerRadio({
  name, wert, onChange, disabled = false,
}: { name: string; wert: VorsteuerKz; onChange: (kz: 'voll' | 'nicht') => void; disabled?: boolean }) {
  return (
    <fieldset className="space-y-1" disabled={disabled}>
      <legend className="text-xs text-gray-500 mb-1">Vorsteuerabzug *</legend>
      {(['voll', 'nicht'] as const).map(kz => (
        <label key={kz} className="flex items-center gap-2 text-sm text-gray-700">
          <input
            type="radio" name={name} value={kz} checked={wert === kz} onChange={() => onChange(kz)}
          />
          {VORSTEUER_KZ_LABEL[kz]}
        </label>
      ))}
      <p className="text-xs text-gray-500" data-testid="vorsteuer-gemischt-hinweis">{GEMISCHT_HINWEIS}</p>
    </fieldset>
  )
}

/**
 * Kleinbetragsrechnung (≤ 250 € brutto, nur Steuersatz): „USt aus Satz herausrechnen“ als VORSCHLAG. Erst „Übernehmen“
 * trägt die Werte ein; das Backend prüft verbindlich.
 */
export function KleinbetragVorschlag({
  brutto, satz, nettoLeer, onUebernehmen, disabled = false,
}: {
  brutto: string; satz: string; nettoLeer: boolean; disabled?: boolean
  onUebernehmen: (ust: string, netto: string | null) => void
}) {
  const [vorschlag, setVorschlag] = useState<{ ust: string; netto: string } | null>(null)
  if (!istKleinbetrag(brutto)) return null
  const hatSatz = ustVorschlagKleinbetrag(brutto, satz) !== null
  return (
    <div className="space-y-1" data-testid="vorsteuer-kleinbetrag">
      <button
        type="button" disabled={disabled || !hatSatz}
        title={hatSatz ? 'Kleinbetragsrechnung (bis 250 € brutto): USt aus dem Steuersatz herausrechnen' : 'Bitte zuerst den Steuersatz eintragen'}
        className="px-2 py-1 text-xs rounded border border-gray-300 bg-white hover:bg-gray-50 disabled:opacity-50"
        onClick={() => setVorschlag(ustVorschlagKleinbetrag(brutto, satz))}
      >
        USt aus Satz herausrechnen
      </button>
      {vorschlag && (
        <div className="text-xs rounded border border-amber-300 bg-amber-50 text-amber-900 px-2 py-1.5" data-testid="vorsteuer-kleinbetrag-vorschlag">
          Vorschlag (Kleinbetragsrechnung): USt {formatEuro(vorschlag.ust)}
          {nettoLeer ? <>, Netto {formatEuro(vorschlag.netto)}</> : null} bei {satz.trim()} % aus {formatEuro(normalisiereBetrag(brutto))} brutto,
          kaufmännisch auf Cent gerundet. Bitte mit dem Beleg abgleichen.
          <span className="ml-2">
            <button
              type="button" className="underline text-blue-700 mr-2"
              onClick={() => { onUebernehmen(vorschlag.ust, nettoLeer ? vorschlag.netto : null); setVorschlag(null) }}
            >
              Übernehmen
            </button>
            <button type="button" className="underline text-gray-600" onClick={() => setVorschlag(null)}>Verwerfen</button>
          </span>
        </div>
      )}
    </div>
  )
}

/** Buchungssätze der Freigabe als reine Anzeige (aus den Formularwerten; gebucht wird im Backend). */
export function BuchungsvorschauBox({ eingabe }: { eingabe: BuchungsvorschauEingabe }) {
  const zeilen = buchungsvorschau(eingabe)
  if (!zeilen) return null
  const voll = eingabe.kz === 'voll'
  return (
    <div className="rounded border border-gray-200 bg-gray-50 px-3 py-2" data-testid="vorsteuer-buchungsvorschau">
      <div className="text-xs font-semibold text-gray-600 mb-1">Buchungsvorschau (nur Anzeige)</div>
      <table className="w-full text-xs">
        <tbody>
          {zeilen.map((z, i) => (
            <tr key={i} data-testid="vorsteuer-buchungszeile">
              <td className="pr-2 py-0.5 text-gray-500">{z.text}</td>
              <td className="pr-2 py-0.5">Soll {z.soll}</td>
              <td className="pr-2 py-0.5">/ Haben {z.haben}</td>
              <td className="py-0.5 text-right tabular-nums whitespace-nowrap">{z.betrag}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {voll && (
        <div className="text-xs text-amber-800 mt-1">
          Die Buchungen werden festgeschrieben; Vorsteuerkennzeichen, Beträge und Splits sind danach fest.
          Korrektur nur über „Freigabe stornieren“ (unbezahlt) bzw. Gutschrift.
        </div>
      )}
    </div>
  )
}
