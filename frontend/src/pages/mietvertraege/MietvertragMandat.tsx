import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { mietMandatApi, type SepaSequenzTyp } from '../../api/mietMandat'
import { apiFehler } from '../../api/fehler'
import type { Mietvertrag } from '../../api/mietvertraege'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { Button } from '../../components/ui/Button'
import { IbanInput, validateIbanChecksum } from '../../components/ui/IbanInput'

/**
 * SEPA-Mandat am Mietvertrag (Stufe 4c): Anzeige "aktiv (Referenz, IBAN maskiert) / kein Mandat" mit den
 * Aktionen "Mandat erfassen" und "Mandat deaktivieren". Geschäftslogik liegt im Backend; die Maske prüft nur.
 */

export const MANDAT_FRST_HINWEIS =
  'Erstlastschrift-Mandate (FRST) werden im Lastschriftlauf nicht unterstützt (manuelle Lastschrift nötig). Für den Einzug im Lauf RCUR wählen.'

const inputCls = 'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
const labelCls = 'block text-xs font-medium text-gray-600 mb-1'

function heuteLokal(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function datumAnzeige(s: string): string {
  const [j, m, t] = s.slice(0, 10).split('-')
  return j && m && t ? `${t}.${m}.${j}` : s
}

function useInvalidiereMandat() {
  const qc = useQueryClient()
  return () => {
    for (const key of ['mietvertraege', 'miet-lastschriftlaeufe']) {
      qc.invalidateQueries({ queryKey: [key] })
    }
  }
}

export function MandatErfassenDialog({
  vertrag, onClose, onSuccess,
}: { vertrag: Mietvertrag; onClose: () => void; onSuccess?: () => void }) {
  const invalidiere = useInvalidiereMandat()
  const [iban, setIban] = useState('')
  const [bic, setBic] = useState('')
  const [referenz, setReferenz] = useState('')
  const [datum, setDatum] = useState(heuteLokal())
  const [seqTyp, setSeqTyp] = useState<SepaSequenzTyp>('RCUR')
  const [fehler, setFehler] = useState<string | null>(null)

  const mut = useMutation({
    mutationFn: () =>
      mietMandatApi.create({
        mietvertrag: vertrag.id,
        person: vertrag.mieter,
        iban: iban.replace(/\s/g, '').toUpperCase(),
        ...(bic.trim() ? { bic: bic.trim().toUpperCase() } : {}),
        mandatsreferenz: referenz.trim(),
        unterzeichnet_am: datum,
        sequence_type: seqTyp,
        aktiv: true,
      }),
    onSuccess: () => {
      invalidiere()
      onSuccess?.()
      onClose()
    },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Mandat konnte nicht gespeichert werden.')),
  })

  function submit() {
    setFehler(null)
    const sauber = iban.replace(/\s/g, '').toUpperCase()
    if (!sauber) { setFehler('Bitte die IBAN angeben.'); return }
    if (!validateIbanChecksum(sauber)) { setFehler('Die IBAN ist ungültig (Prüfsumme).'); return }
    if (!referenz.trim()) { setFehler('Bitte die Mandatsreferenz angeben.'); return }
    if (referenz.trim().length > 35) { setFehler('Die Mandatsreferenz darf höchstens 35 Zeichen lang sein.'); return }
    if (!datum) { setFehler('Bitte das Unterschriftsdatum angeben.'); return }
    mut.mutate()
  }

  return (
    <DialogRahmen
      titel="SEPA-Mandat erfassen"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button onClick={submit} disabled={mut.isPending}>
            {mut.isPending ? 'Speichere…' : 'Mandat speichern'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-600">
        Mietvertrag <span className="font-mono">{vertrag.vertragsnummer}</span> — Mandatsgeber: {vertrag.mieter_name}
      </p>
      <div>
        <span className={labelCls}>IBAN *</span>
        <IbanInput value={iban} onChange={setIban} onBicFound={b => setBic(b)} />
      </div>
      <div>
        <label htmlFor="mandat-ref" className={labelCls}>Mandatsreferenz *</label>
        <input id="mandat-ref" type="text" maxLength={35} className={inputCls}
          value={referenz} onChange={e => setReferenz(e.target.value)} />
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label htmlFor="mandat-datum" className={labelCls}>Unterschriftsdatum *</label>
          <input id="mandat-datum" type="date" className={inputCls} value={datum} onChange={e => setDatum(e.target.value)} />
        </div>
        <div>
          <label htmlFor="mandat-seq" className={labelCls}>Sequenztyp</label>
          <select id="mandat-seq" className={inputCls} value={seqTyp} onChange={e => setSeqTyp(e.target.value as SepaSequenzTyp)}>
            <option value="RCUR">Wiederkehrend (RCUR)</option>
            <option value="FRST">Erstlastschrift (FRST)</option>
          </select>
        </div>
      </div>
      {seqTyp === 'FRST' && (
        <div role="status" className="bg-amber-50 border border-amber-300 rounded px-3 py-2 text-xs text-amber-900">
          {MANDAT_FRST_HINWEIS}
        </div>
      )}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

export function MandatDeaktivierenDialog({
  vertrag, mandatId, onClose, onSuccess,
}: { vertrag: Mietvertrag; mandatId: string; onClose: () => void; onSuccess?: () => void }) {
  const invalidiere = useInvalidiereMandat()
  const [fehler, setFehler] = useState<string | null>(null)
  const mut = useMutation({
    mutationFn: () => mietMandatApi.deaktivieren(mandatId),
    onSuccess: () => {
      invalidiere()
      onSuccess?.()
      onClose()
    },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Mandat konnte nicht deaktiviert werden.')),
  })
  return (
    <DialogRahmen
      titel="SEPA-Mandat deaktivieren"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button variant="danger" disabled={mut.isPending} onClick={() => { setFehler(null); mut.mutate() }}>
            {mut.isPending ? 'Deaktiviere…' : 'Mandat deaktivieren'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700">
        Das SEPA-Mandat von Mietvertrag <span className="font-mono">{vertrag.vertragsnummer}</span> wirklich deaktivieren?
        Der Vertrag wird danach nicht mehr im Lastschriftlauf eingezogen.
      </p>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

/** Anzeige + Aktionen für einen Mietvertrag. */
export function MietvertragMandat({ vertrag }: { vertrag: Mietvertrag }) {
  const [dialog, setDialog] = useState<'erfassen' | 'deaktivieren' | null>(null)
  const mandat = vertrag.sepa_mandat ?? null
  const aktiv = !!vertrag.sepa_mandat_aktiv && mandat !== null

  return (
    <div className="flex items-center gap-3 flex-wrap text-xs" aria-label={`SEPA-Mandat ${vertrag.vertragsnummer}`}>
      {aktiv && mandat ? (
        <>
          <span className="text-gray-600">
            SEPA-Mandat: <span className="text-green-700 font-medium">aktiv</span>
            <span className="text-gray-400">
              {' '}({mandat.mandatsreferenz}, {mandat.iban_maskiert}, {datumAnzeige(mandat.unterzeichnet_am)}
              {mandat.sequence_type === 'FRST' ? ', FRST' : ''})
            </span>
          </span>
          {mandat.sequence_type === 'FRST' && (
            <span className="text-amber-700" title={MANDAT_FRST_HINWEIS}>FRST wird im Lauf nicht eingezogen</span>
          )}
          <button type="button" className="text-red-600 hover:underline" onClick={() => setDialog('deaktivieren')}>
            Mandat deaktivieren
          </button>
        </>
      ) : (
        <>
          <span className="text-gray-500">SEPA-Mandat: kein Mandat</span>
          <button type="button" className="text-primary-600 hover:underline" onClick={() => setDialog('erfassen')}>
            Mandat erfassen
          </button>
        </>
      )}
      {dialog === 'erfassen' && <MandatErfassenDialog vertrag={vertrag} onClose={() => setDialog(null)} />}
      {dialog === 'deaktivieren' && mandat && (
        <MandatDeaktivierenDialog vertrag={vertrag} mandatId={mandat.id} onClose={() => setDialog(null)} />
      )}
    </div>
  )
}
