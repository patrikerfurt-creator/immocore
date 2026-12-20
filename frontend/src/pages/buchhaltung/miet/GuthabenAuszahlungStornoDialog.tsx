import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  mietGuthabenAuszahlungApi, type AuszahlungSchalter, type AuszahlungStornoAntwort, type MietGuthabenAuszahlung,
} from '../../../api/mietGuthabenAuszahlung'
import { Button } from '../../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../../components/DialogRahmen'
import { kautionDatum, kautionEuro } from '../mietKaution'
import {
  SchalterSperrBanner, WarnungsListe, gaInputCls as inputCls, gaLabelCls as labelCls, invalidiereGuthabenAuszahlung, useOffeneKontoumsaetze,
} from './GuthabenAuszahlungBausteine'
import {
  MIN_BEGRUENDUNG, STORNO_HINWEIS, auszahlungFehlertext, hinweisAnzeige, ruecklaufKandidaten, schalterFrei,
} from './guthabenAuszahlung'

/**
 * Storno einer Guthaben-Auszahlung: Pflichtgrund (mindestens 10 Zeichen), optional der Rücklauf-Eingang der Überweisung. Nicht freigegeben
 * (`schalter.frei` false): nur Sperrbanner, Stornieren deaktiviert. Warnungen der Antwort (z. B. abweichende Rücklauf-IBAN) bleiben nach dem
 * Storno sichtbar; ohne Warnung schließt der Dialog.
 */
export function GuthabenAuszahlungStornoDialog({
  auszahlung, schalter, objektId, onClose,
}: {
  auszahlung: MietGuthabenAuszahlung
  schalter: AuszahlungSchalter | null | undefined
  objektId: string
  onClose: () => void
}) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const [ruecklaufId, setRuecklaufId] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const [ergebnis, setErgebnis] = useState<AuszahlungStornoAntwort | null>(null)
  const eingaenge = useOffeneKontoumsaetze(objektId)
  const kandidaten = ruecklaufKandidaten(eingaenge.data ?? [], auszahlung)
  const grundOk = grund.trim().length >= MIN_BEGRUENDUNG

  const mut = useMutation({
    mutationFn: () => mietGuthabenAuszahlungApi.stornieren(auszahlung.id, {
      grund: grund.trim(), ...(ruecklaufId ? { ruecklauf_kontoumsatz: ruecklaufId } : {}),
    }),
    onSuccess: (antwort) => {
      invalidiereGuthabenAuszahlung(qc)
      if ((antwort.warnungen ?? []).length > 0) setErgebnis(antwort)
      else onClose()
    },
    onError: (e: unknown) => setFehler(auszahlungFehlertext(e, 'Die Guthaben-Auszahlung konnte nicht storniert werden.')),
  })

  if (ergebnis) {
    return (
      <DialogRahmen titel="Guthaben-Auszahlung storniert" onClose={onClose} footer={<Button onClick={onClose}>Schließen</Button>}>
        <p className="text-sm text-gray-800" data-testid="ga-storno-erfolg">
          Die Auszahlung {auszahlung.belegnr} über {kautionEuro(auszahlung.betrag)} wurde storniert. Das Guthaben steht wieder am Mieterkonto.
        </p>
        <WarnungsListe eintraege={ergebnis.warnungen.map(hinweisAnzeige)} />
      </DialogRahmen>
    )
  }

  return (
    <DialogRahmen
      titel="Guthaben-Auszahlung stornieren" onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button
            variant="danger" disabled={!grundOk || !schalterFrei(schalter) || mut.isPending}
            title={!schalterFrei(schalter) ? 'Noch nicht freigegeben' : !grundOk ? `Begründung mit mindestens ${MIN_BEGRUENDUNG} Zeichen eingeben` : undefined}
            onClick={() => { setFehler(null); mut.mutate() }}
          >
            {mut.isPending ? 'Storniere…' : 'Stornieren'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-800" data-testid="ga-storno-kopf">
        Auszahlung {auszahlung.belegnr} vom {kautionDatum(auszahlung.datum)} über{' '}
        <span className="font-semibold">{kautionEuro(auszahlung.betrag)}</span> an {auszahlung.empfaenger_name || auszahlung.mieter_name}
        {auszahlung.empfaenger_iban ? <span className="font-mono text-xs"> ({auszahlung.empfaenger_iban})</span> : null}
      </p>
      <SchalterSperrBanner schalter={schalter} />
      <p className="text-xs text-amber-900 bg-amber-50 border border-amber-300 rounded px-3 py-2" data-testid="ga-storno-hinweis">{STORNO_HINWEIS}</p>
      <div>
        <label htmlFor="gas-grund" className={labelCls}>Begründung (Pflichtfeld, mindestens {MIN_BEGRUENDUNG} Zeichen)</label>
        <textarea id="gas-grund" rows={3} className={inputCls} value={grund} onChange={e => setGrund(e.target.value)} />
      </div>
      <div>
        <label htmlFor="gas-ruecklauf" className={labelCls}>Rücklauf der Überweisung (optional)</label>
        <select id="gas-ruecklauf" className={inputCls} value={ruecklaufId} onChange={e => setRuecklaufId(e.target.value)}>
          <option value="">Kein Rücklauf — Fehlbuchung korrigieren (Kontoumsatz wird wieder offen)</option>
          {kandidaten.map(({ buchung: b, treffer }) => (
            <option key={b.id} value={b.id}>
              {kautionDatum(b.buchungsdatum)} · {kautionEuro(b.betrag)} · {b.auftraggeber_name || '—'}{treffer ? ' · IBAN passt' : ''}
            </option>
          ))}
        </select>
        <p className="text-xs text-gray-500 mt-0.5">
          Angeboten werden offene Eingänge über genau {kautionEuro(auszahlung.betrag)}. Der Rücklauf muss auf demselben Bankkonto liegen wie die Auszahlung.
        </p>
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}
