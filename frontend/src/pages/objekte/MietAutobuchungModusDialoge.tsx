import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { mietAutobuchungApi, type AutobuchungStatus } from '../../api/mietAutobuchung'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { autoInputCls, autoLabelCls, fehlerAus, invalidiereAutobuchung } from '../buchhaltung/MietAutobuchungBausteine'
import {
  EINSCHALTEN_BESTAETIGUNG, SCHARF_BESTAETIGUNG, autoDatum, einschaltFreigabe, quoteZeilen, scharfFreigabe,
} from '../buchhaltung/mietAutobuchung'

interface DialogProps {
  objektId: string
  onClose: () => void
  onErfolg: (meldung: string) => void
}

/** aus -> Probelauf: Bestätigung und Begründung sind Pflicht (das Backend verlangt beides). Der Probelauf bucht nichts. */
export function ProbelaufEinschaltenDialog({ objektId, onClose, onErfolg }: DialogProps) {
  const qc = useQueryClient()
  const [bestaetigt, setBestaetigt] = useState(false)
  const [begruendung, setBegruendung] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const freigabe = einschaltFreigabe(bestaetigt, begruendung)

  const mut = useMutation({
    mutationFn: () => mietAutobuchungApi.setzeModus(objektId, { modus: 'probelauf', bestaetigung: true, begruendung: begruendung.trim() }),
    onSuccess: () => { invalidiereAutobuchung(qc); onErfolg('Der Probelauf ist eingeschaltet. Es wird nichts gebucht.') },
    onError: (e: unknown) => { invalidiereAutobuchung(qc); setFehler(fehlerAus(e, 'Der Probelauf konnte nicht eingeschaltet werden.').text) },
  })

  return (
    <DialogRahmen
      titel="Probelauf einschalten" onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button disabled={!freigabe.kannSchalten || mut.isPending} onClick={() => { setFehler(null); mut.mutate() }} data-testid="autobuchung-einschalten-ok">
            {mut.isPending ? 'Schalte ein…' : 'Probelauf einschalten'}
          </Button>
        </>
      )}
    >
      <label className="flex items-start gap-2 text-sm text-gray-800">
        <input type="checkbox" className="mt-1" checked={bestaetigt} onChange={ev => setBestaetigt(ev.target.checked)} />
        <span>{EINSCHALTEN_BESTAETIGUNG}</span>
      </label>
      <div>
        <label htmlFor="ab-ein-grund" className={autoLabelCls}>Begründung (Pflicht)</label>
        <textarea id="ab-ein-grund" rows={3} className={autoInputCls} value={begruendung} onChange={ev => setBegruendung(ev.target.value)} />
      </div>
      {!freigabe.kannSchalten && <p className="text-xs text-gray-500" data-testid="autobuchung-einschalten-sperrgrund">{freigabe.sperrgrund}</p>}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

/**
 * Scharfschaltung: Checkliste aller Voraussetzungen (vom Backend, ok/nicht ok), Probelauf-Quote, Bestätigung mit klarem Text zu
 * Wirkung und Rückgängig, Begründung. Der Knopf bleibt gesperrt, solange eine Voraussetzung fehlt oder der Nutzer kein Superuser ist.
 */
export function ScharfDialog({ objektId, status, onClose, onErfolg }: DialogProps & { status: AutobuchungStatus }) {
  const qc = useQueryClient()
  const [bestaetigt, setBestaetigt] = useState(false)
  const [begruendung, setBegruendung] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const freigabe = scharfFreigabe(status, bestaetigt, begruendung)
  const q = status.probelauf_quote

  const mut = useMutation({
    mutationFn: () => mietAutobuchungApi.setzeModus(objektId, { modus: 'scharf', bestaetigung: true, begruendung: begruendung.trim() }),
    onSuccess: () => { invalidiereAutobuchung(qc); onErfolg('Die Auto-Buchung ist scharf geschaltet: eindeutige Zahlungen werden ab jetzt automatisch gebucht.') },
    onError: (e: unknown) => { invalidiereAutobuchung(qc); setFehler(fehlerAus(e, 'Die Scharfschaltung ist fehlgeschlagen.').text) },
  })

  return (
    <DialogRahmen
      titel="Auto-Buchung scharf schalten" onClose={onClose} breit
      footer={(
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button
            variant="danger" disabled={!freigabe.kannSchalten || mut.isPending} title={freigabe.sperrgrund ?? undefined}
            onClick={() => { setFehler(null); mut.mutate() }} data-testid="autobuchung-scharf-ok"
          >
            {mut.isPending ? 'Schalte scharf…' : 'Scharf schalten'}
          </Button>
        </>
      )}
    >
      <section aria-label="Voraussetzungen" data-testid="autobuchung-checkliste">
        <h3 className="text-sm font-semibold text-gray-800 mb-1">Voraussetzungen</h3>
        <ul className="space-y-1 text-sm">
          {status.scharf_voraussetzungen.map(v => (
            <li key={v.code} className={`flex gap-2 ${v.ok ? 'text-green-800' : 'text-red-700'}`} data-testid={`autobuchung-voraussetzung-${v.code}`} data-ok={v.ok ? 'ja' : 'nein'}>
              <span aria-hidden="true" className="font-bold w-4">{v.ok ? '✓' : '✗'}</span>
              <span><span className="sr-only">{v.ok ? 'Erfüllt: ' : 'Nicht erfüllt: '}</span>{v.text}</span>
            </li>
          ))}
        </ul>
      </section>

      <section aria-label="Probelauf-Quote" data-testid="autobuchung-scharf-quote">
        <h3 className="text-sm font-semibold text-gray-800 mb-1">Probelauf-Quote</h3>
        <table className="text-sm">
          <tbody>
            {quoteZeilen(q).map(z => (
              <tr key={z.testid}>
                <td className="pr-6 text-gray-600">{z.label}</td>
                <td className={`font-semibold tabular-nums ${z.schlecht ? 'text-red-700' : 'text-gray-900'}`} data-testid={z.testid}>{z.wert}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {q.abweichungen > 0 && q.abweichungen_text && (
          <p className="text-xs text-red-700 mt-1" data-testid="autobuchung-quote-abweichungen">Abweichungen: {q.abweichungen_text}</p>
        )}
        <p className="text-xs text-gray-500 mt-1">
          Probelauf seit {autoDatum(q.seit)}{q.tage_im_probelauf !== null ? ` (${q.tage_im_probelauf} Tage)` : ''}. Jede Abweichung blockiert die Scharfschaltung; eine Ausnahme gibt es nicht.
        </p>
      </section>

      <label className="flex items-start gap-2 text-sm text-gray-800 bg-amber-50 border border-amber-300 rounded px-3 py-2">
        <input type="checkbox" className="mt-1" checked={bestaetigt} onChange={ev => setBestaetigt(ev.target.checked)} data-testid="autobuchung-scharf-bestaetigung" />
        <span>{SCHARF_BESTAETIGUNG}</span>
      </label>
      <div>
        <label htmlFor="ab-sc-grund" className={autoLabelCls}>Begründung (Pflicht)</label>
        <textarea id="ab-sc-grund" rows={3} className={autoInputCls} value={begruendung} onChange={ev => setBegruendung(ev.target.value)} />
      </div>
      {freigabe.sperrgrund && <p className="text-xs text-gray-600" data-testid="autobuchung-scharf-sperrgrund">{freigabe.sperrgrund}</p>}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}
