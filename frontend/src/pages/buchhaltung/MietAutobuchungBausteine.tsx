import type { QueryClient } from '@tanstack/react-query'
import type { AutobuchungEntscheid, AutobuchungPlan, EntscheidErgebnis } from '../../api/mietAutobuchung'
import { apiFehler } from '../../api/fehler'
import { invalidiereMietZahlung } from './MietZahlungDialoge'
import {
  ABGLEICH_LABEL, ERGEBNIS_KLASSE, ERGEBNIS_LABEL, autoDatum, autoEuro, autobuchungFehlertext, fehlerStatus, grundTexte, planZeilen,
  signalTexte, type AktionFehler,
} from './mietAutobuchung'

export const autoInputCls =
  'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
export const autoLabelCls = 'block text-xs font-medium text-gray-600 mb-1'

/** Nach jeder Aktion neu laden: Auto-Buchung (Status, Zähler, Entscheide, Läufe), E-Banking und — wegen Storno/Umbuchung — die Mietkonten. */
export function invalidiereAutobuchung(qc: QueryClient, auchBuchungen = false) {
  qc.invalidateQueries({ queryKey: ['miet-autobuchung'] })
  if (auchBuchungen) {
    qc.invalidateQueries({ queryKey: ['e-banking-buchungen'] })
    invalidiereMietZahlung(qc)
  }
}

/** Fehler eines Aufrufs als lesbarer Text; `aktion`: Rückgängig/Umbuchen (400 „schon bearbeitet“ wird freundlich gemeldet). */
export function fehlerAus(e: unknown, fallback: string, aktion = false): AktionFehler {
  return autobuchungFehlertext(apiFehler(e, fallback), fehlerStatus(e), aktion)
}

export function ErgebnisBadge({ ergebnis, text }: { ergebnis: EntscheidErgebnis; text?: string }) {
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${ERGEBNIS_KLASSE[ergebnis] ?? 'bg-gray-100 text-gray-700'}`}>
      {text ?? ERGEBNIS_LABEL[ergebnis] ?? ergebnis}
    </span>
  )
}

/** Gründe des Entscheids als lesbare Liste (Backend-Texte). */
export function GruendeListe({ e }: { e: AutobuchungEntscheid }) {
  const texte = grundTexte(e)
  if (texte.length === 0) return <span className="text-xs text-gray-400">—</span>
  return (
    <ul className="list-disc pl-4 space-y-0.5 text-xs text-gray-700" data-testid="autobuchung-gruende">
      {texte.map((t, i) => <li key={i}>{t}</li>)}
    </ul>
  )
}

/** Aufklappbarer Bereich der Zeile: Tilgungsplan, Signale, Abgleich, Prüf-/Rückgängig-Vermerk. */
export function EntscheidDetails({ e }: { e: AutobuchungEntscheid }) {
  const zeilen = planZeilen(e.plan)
  const signale = signalTexte(e.signale)
  const plan: AutobuchungPlan | null = e.plan
  return (
    <div className="space-y-3 text-xs text-gray-700" data-testid="autobuchung-details">
      {e.verwendungszweck && (
        <p><span className="font-medium text-gray-600">Verwendungszweck:</span> {e.verwendungszweck}</p>
      )}
      {signale.length > 0 && (
        <p data-testid="autobuchung-signale"><span className="font-medium text-gray-600">Erkennungssignale:</span> {signale.join(', ')}</p>
      )}
      {plan && zeilen.length > 0 ? (
        <div data-testid="autobuchung-plan">
          <p className="font-medium text-gray-600 mb-1">
            Tilgungsplan: {autoEuro(plan.betrag)} am {autoDatum(plan.zahlungsdatum)}
            {Number(plan.guthaben) > 0 ? `, Guthaben ${autoEuro(plan.guthaben)}` : ''}
            {plan.steuerpflichtig ? ' (steuerpflichtig)' : ''}
          </p>
          <table className="w-full max-w-3xl" aria-label="Tilgungsplan">
            <thead className="text-gray-500">
              <tr>
                <th className="text-left font-medium pr-3">OPOS</th>
                <th className="text-left font-medium pr-3">Art</th>
                <th className="text-left font-medium pr-3">Periode</th>
                <th className="text-left font-medium pr-3">Fällig</th>
                <th className="text-right font-medium pr-3">Offen</th>
                <th className="text-right font-medium pr-3">Vorgesehen</th>
                <th className="text-left font-medium">Positionen</th>
              </tr>
            </thead>
            <tbody>
              {zeilen.map(z => (
                <tr key={z.key} data-testid="autobuchung-plan-zeile" className="align-top border-t">
                  <td className="pr-3 font-mono">{z.opos}</td>
                  <td className="pr-3">{z.typ}</td>
                  <td className="pr-3">{z.periode}</td>
                  <td className="pr-3">{z.faelligAm}</td>
                  <td className="pr-3 text-right tabular-nums">{z.rest}</td>
                  <td className="pr-3 text-right tabular-nums">
                    {z.vorgesehen}{z.vollstaendig ? '' : ' (Teil)'}
                  </td>
                  <td>{z.positionen.map((p, i) => <div key={i}>{p}</div>)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="text-gray-400" data-testid="autobuchung-kein-plan">Kein Tilgungsplan berechnet.</p>
      )}
      {e.abgleich && (
        <p data-testid="autobuchung-abgleich">
          <span className="font-medium text-gray-600">Abgleich mit manueller Buchung:</span> {e.abgleich_text || ABGLEICH_LABEL[e.abgleich] || e.abgleich}
        </p>
      )}
      {e.geprueft_am && (
        <p><span className="font-medium text-gray-600">Geprüft:</span> {autoDatum(e.geprueft_am)}{e.geprueft_von_name ? ` von ${e.geprueft_von_name}` : ''}</p>
      )}
      {e.rueckgaengig_am && (
        <p><span className="font-medium text-gray-600">Rückgängig gemacht:</span> {autoDatum(e.rueckgaengig_am)}{e.rueckgaengig_von_name ? ` von ${e.rueckgaengig_von_name}` : ''}</p>
      )}
      {plan?.umbuchung && (
        <p data-testid="autobuchung-umbuchung">
          <span className="font-medium text-gray-600">Umgebucht auf Konto {plan.umbuchung.kontonummer}</span> von {plan.umbuchung.von}: {plan.umbuchung.grund}
        </p>
      )}
      <p className="text-gray-400">Regel v{e.regel_version} · {e.anzahl_pruefungen}× geprüft</p>
    </div>
  )
}
