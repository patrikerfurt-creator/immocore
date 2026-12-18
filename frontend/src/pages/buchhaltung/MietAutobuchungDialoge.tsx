import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mietAutobuchungApi, type AutobuchungEntscheid } from '../../api/mietAutobuchung'
import { buchhaltungApi } from '../../api/buchhaltung'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { istMieterkonto } from './mieterkonto'
import { autoInputCls, autoLabelCls, fehlerAus, invalidiereAutobuchung } from './MietAutobuchungBausteine'
import { RUECKGAENGIG_WARNUNG, UMBUCHEN_HINWEIS, autoDatum, autoEuro } from './mietAutobuchung'
import type { PersonenkontoSaldo } from '../../types'

function Kopf({ e }: { e: AutobuchungEntscheid }) {
  return (
    <p className="text-sm text-gray-700" data-testid="autobuchung-dialog-kopf">
      {autoDatum(e.buchungsdatum)} · <span className="font-semibold">{autoEuro(e.betrag)}</span> · {e.auftraggeber_name || 'Unbekannt'}
      {e.kontonummer ? ` · Mieterkonto ${e.kontonummer}` : ''}{e.vertragsnummer ? ` (Vertrag ${e.vertragsnummer})` : ''}
    </p>
  )
}

interface DialogProps {
  entscheid: AutobuchungEntscheid
  onClose: () => void
  /** Erfolgreich ausgeführt. */
  onErfolg: (meldung: string) => void
  /** Backend meldet „bereits erledigt“ (400): Dialog schließen, Liste neu laden. */
  onErledigt: () => void
}

/** „Rückgängig“: Storno der Auto-Zahlung + dauerhafte Sperre; Grund ist Pflicht. */
export function RueckgaengigDialog({ entscheid, onClose, onErfolg, onErledigt }: DialogProps) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)

  const mut = useMutation({
    mutationFn: () => mietAutobuchungApi.rueckgaengig(entscheid.id, grund.trim()),
    onSuccess: () => {
      invalidiereAutobuchung(qc, true)
      onErfolg('Die automatische Buchung wurde rückgängig gemacht. Der Umsatz ist wieder ein Vorschlag im E-Banking und wird nie wieder automatisch gebucht.')
    },
    onError: (e: unknown) => {
      const f = fehlerAus(e, 'Das Rückgängigmachen ist fehlgeschlagen.', true)
      if (f.erledigt) { invalidiereAutobuchung(qc, true); onErledigt(); return }
      setFehler(f.text)
    },
  })

  return (
    <DialogRahmen
      titel="Automatische Buchung rückgängig machen" onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button
            variant="danger" disabled={!grund.trim() || mut.isPending} onClick={() => { setFehler(null); mut.mutate() }}
            data-testid="autobuchung-rueckgaengig-ok"
          >
            {mut.isPending ? 'Mache rückgängig…' : 'Rückgängig machen'}
          </Button>
        </>
      )}
    >
      <Kopf e={entscheid} />
      <p role="note" className="text-sm text-amber-900 bg-amber-50 border border-amber-300 rounded px-3 py-2" data-testid="autobuchung-rueckgaengig-warnung">
        {RUECKGAENGIG_WARNUNG}
      </p>
      <div>
        <label htmlFor="ab-rg-grund" className={autoLabelCls}>Grund (Pflicht)</label>
        <textarea
          id="ab-rg-grund" rows={3} className={autoInputCls} value={grund} onChange={ev => setGrund(ev.target.value)}
          placeholder="z. B. falscher Mieter, Zahlung gehört zu einem anderen Vertrag"
        />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

const kontoText = (k: PersonenkontoSaldo) => `${k.kontonummer} · ${k.eigentuemer_name}${k.einheit_nr ? ` (Einheit ${k.einheit_nr})` : ''}`

/** „Umbuchen“: Rückgängig und einem anderen Mieter zuordnen (eine Transaktion). Pflicht: Zielkonto, Grund, Bestätigung der Zuordnung. */
export function UmbuchenDialog({ entscheid, onClose, onErfolg, onErledigt }: DialogProps) {
  const qc = useQueryClient()
  const [zielId, setZielId] = useState('')
  const [grund, setGrund] = useState('')
  const [geprueft, setGeprueft] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)

  const konten = useQuery({
    queryKey: ['personenkonten-saldo', entscheid.objekt_id, 'autobuchung-umbuchen'],
    queryFn: () => buchhaltungApi.personenkontenMitSaldo(entscheid.objekt_id, { debitor_typ: 'mieter' }),
    select: (liste: PersonenkontoSaldo[]) =>
      liste.filter(k => k.status === 'aktiv' && istMieterkonto(k) && k.id !== entscheid.personenkonto_id),
  })
  const ziel = konten.data?.find(k => k.id === zielId)

  const mut = useMutation({
    mutationFn: () => mietAutobuchungApi.umbuchen(entscheid.id, { grund: grund.trim(), personenkonto_id: zielId }),
    onSuccess: () => {
      invalidiereAutobuchung(qc, true)
      onErfolg(`Die Zahlung wurde auf Mieterkonto ${ziel?.kontonummer ?? ''} umgebucht. Der Umsatz wird nie wieder automatisch gebucht.`)
    },
    onError: (e: unknown) => {
      const f = fehlerAus(e, 'Das Umbuchen ist fehlgeschlagen.', true)
      if (f.erledigt) { invalidiereAutobuchung(qc, true); onErledigt(); return }
      setFehler(f.text)
    },
  })
  const bereit = !!zielId && !!grund.trim() && geprueft

  return (
    <DialogRahmen
      titel="Rückgängig und anderem Mieter zuordnen" onClose={onClose}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button
            variant="danger" disabled={!bereit || mut.isPending} onClick={() => { setFehler(null); mut.mutate() }}
            data-testid="autobuchung-umbuchen-ok"
          >
            {mut.isPending ? 'Buche um…' : 'Umbuchen'}
          </Button>
        </>
      )}
    >
      <Kopf e={entscheid} />
      <div>
        <label htmlFor="ab-ub-ziel" className={autoLabelCls}>Zielkonto (Mieter)</label>
        <select id="ab-ub-ziel" className={autoInputCls} value={zielId} onChange={ev => { setZielId(ev.target.value); setGeprueft(false) }}>
          <option value="">— Mieterkonto wählen —</option>
          {(konten.data ?? []).map(k => <option key={k.id} value={k.id}>{kontoText(k)}</option>)}
        </select>
        {konten.isLoading && <p className="text-xs text-gray-500 mt-1">Lade Mieterkonten…</p>}
        {konten.isError && <FehlerText text="Die Mieterkonten konnten nicht geladen werden." />}
        {konten.isSuccess && konten.data.length === 0 && (
          <p className="text-xs text-gray-500 mt-1" data-testid="autobuchung-umbuchen-keine-konten">Keine anderen aktiven Mieterkonten im Objekt.</p>
        )}
      </div>
      <div>
        <label htmlFor="ab-ub-grund" className={autoLabelCls}>Grund (Pflicht)</label>
        <textarea id="ab-ub-grund" rows={3} className={autoInputCls} value={grund} onChange={ev => setGrund(ev.target.value)} />
      </div>
      {ziel && (
        <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 space-y-2" data-testid="autobuchung-umbuchen-vorschau">
          <p className="font-semibold">Vorschau der Umbuchung</p>
          <p>
            {autoEuro(entscheid.betrag)} vom {autoDatum(entscheid.buchungsdatum)}: von Mieterkonto {entscheid.kontonummer ?? '—'} auf{' '}
            <span className="font-semibold">{kontoText(ziel)}</span>.
          </p>
          <p className="text-xs">{UMBUCHEN_HINWEIS}</p>
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" checked={geprueft} onChange={ev => setGeprueft(ev.target.checked)} className="mt-1" />
            <span>Ich habe das Zielkonto geprüft und möchte umbuchen.</span>
          </label>
        </div>
      )}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}
