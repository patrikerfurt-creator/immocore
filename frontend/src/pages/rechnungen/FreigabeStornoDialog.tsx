import { useState } from 'react'
import { rechnungenApi } from '../../api/rechnungen'
import type { StornoAntwort } from '../../api/rechnungen'
import type { RechnungList } from '../../types'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { Button } from '../../components/ui/Button'
import { datumDe, formatEuro } from '../buchhaltung/ustVoranmeldungHilfen'
import { FREIGABE_STORNO_HINWEIS, FREIGABE_STORNO_HINWEIS_ANTEILIG, rechnungFehler, vorsteuerBadgeText } from './vorsteuerHilfen'

/**
 * Storno der Freigabe einer unbezahlten Rechnung mit Vorsteuerabzug ('voll' oder 'anteilig'; Stufe 5b-3/5c-5a).
 * Pflicht-Grund; zeigt nach Erfolg die Gegenbuchungen (`storno_buchungen`). Fehler 400/403/409 stehen lesbar im Dialog.
 */
export function FreigabeStornoDialog({
  rechnung, onClose, onStorniert,
}: {
  rechnung: Pick<RechnungList, 'id' | 'kreditor_name' | 'lieferant_name' | 'rechnungsnummer' | 'vorsteuer_kz' | 'vorsteuer_betrag' | 'ust_betrag'>
    & Partial<Pick<RechnungList, 'vorsteuer_quote'>>
  /** Dialog schließen ohne Storno. */
  onClose: () => void
  /** Nach erfolgreichem Storno und dem Schließen des Ergebnisfensters. */
  onStorniert: (antwort: StornoAntwort) => void
}) {
  const [grund, setGrund] = useState('')
  const [busy, setBusy] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)
  const [ergebnis, setErgebnis] = useState<StornoAntwort | null>(null)

  async function stornieren() {
    setFehler(null)
    setBusy(true)
    try {
      setErgebnis(await rechnungenApi.stornierenFreigabe(rechnung.id, grund.trim()))
    } catch (e) {
      setFehler(rechnungFehler(e, 'Die Freigabe konnte nicht storniert werden.'))
    } finally { setBusy(false) }
  }

  if (ergebnis) {
    const buchungen = ergebnis.storno_buchungen ?? []
    return (
      <DialogRahmen
        titel="Freigabe storniert"
        onClose={() => onStorniert(ergebnis)}
        footer={<Button onClick={() => onStorniert(ergebnis)}>Schließen</Button>}
      >
        <p className="text-sm text-green-800">Die Freigabe wurde storniert; die Rechnung hat den Status „storniert“.</p>
        <table className="w-full text-xs border rounded" aria-label="Gegenbuchungen">
          <thead className="bg-gray-50 text-gray-600">
            <tr>
              <th className="text-left px-2 py-1">Datum</th>
              <th className="text-left px-2 py-1">Soll</th>
              <th className="text-left px-2 py-1">Haben</th>
              <th className="text-right px-2 py-1">Betrag</th>
            </tr>
          </thead>
          <tbody>
            {buchungen.map(b => (
              <tr key={b.id} className="border-t" data-testid="storno-buchung">
                <td className="px-2 py-1 whitespace-nowrap">{datumDe(b.buchungsdatum)}</td>
                <td className="px-2 py-1">{b.soll_konto}</td>
                <td className="px-2 py-1">{b.haben_konto}</td>
                <td className="px-2 py-1 text-right tabular-nums">{formatEuro(b.betrag)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </DialogRahmen>
    )
  }

  const name = rechnung.kreditor_name || rechnung.lieferant_name || 'Rechnung'
  return (
    <DialogRahmen
      titel="Freigabe stornieren"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>Abbrechen</Button>
          <Button variant="danger" disabled={busy || grund.trim().length === 0} onClick={stornieren}>
            {busy ? 'Storniere…' : 'Freigabe stornieren'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700">
        {name}{rechnung.rechnungsnummer ? ` · ${rechnung.rechnungsnummer}` : ''}
        {vorsteuerBadgeText(rechnung) ? ` · ${vorsteuerBadgeText(rechnung)}` : ''}
      </p>
      <p className="text-xs text-gray-600" data-testid="storno-hinweis">{FREIGABE_STORNO_HINWEIS}</p>
      {rechnung.vorsteuer_kz === 'anteilig' && (
        <p className="text-xs text-gray-600" data-testid="storno-hinweis-anteilig">{FREIGABE_STORNO_HINWEIS_ANTEILIG}</p>
      )}
      <div>
        <label htmlFor="freigabe-storno-grund" className="block text-xs font-medium text-gray-600 mb-1">
          Begründung (Pflichtfeld)
        </label>
        <textarea
          id="freigabe-storno-grund" rows={3} className="w-full border rounded px-2 py-1.5 text-sm"
          value={grund} onChange={e => setGrund(e.target.value)}
        />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}
