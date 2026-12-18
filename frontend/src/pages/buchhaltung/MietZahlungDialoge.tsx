import { useState } from 'react'
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { buchhaltungApi } from '../../api/buchhaltung'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import { mietSollstellungApi, type MietSollstellung } from '../../api/mietSollstellung'
import { mietZahlungApi } from '../../api/mietZahlung'
import { mietLastschriftApi } from '../../api/mietLastschrift'
import { mietMahnwesenApi, type RuecklastschriftGrundCode } from '../../api/mietMahnwesen'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { betragAlsString, neueUuid } from './mieterkonto'
import type { Konto, PersonenkontoSaldo, Wirtschaftsjahr } from '../../types'

export const ZAHLUNG_HINWEIS_KAUTION =
  'Kaution nicht als Miete erfassen: Kautionszahlungen buchen Sie über die Karte „Kaution“ am Mieterkonto bzw. im E-Banking mit der Art „Mietkaution“.'
export const ZAHLUNG_HINWEIS_UEBERZAHLUNG = 'Überzahlung wird als Guthaben geführt.'
export const ZAHLUNG_HINWEIS_UST =
  'Guthaben auf steuerpflichtigen Verträgen: USt entsteht ggf. bereits mit Vereinnahmung (Vorauszahlung) – bitte Folgeperiode direkt zuordnen / Steuerberater abstimmen.'

const EUR = (v: string | number | null | undefined) =>
  Number(v ?? 0).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })

const inputCls = 'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
const labelCls = 'block text-xs font-medium text-gray-600 mb-1'

function heute(): string {
  return new Date().toISOString().slice(0, 10)
}

/** "2026-12-01" -> "12/2026" (ohne Zeitzonen-Effekte). */
function periodeAnzeige(periode: string): string {
  const [jahr, monat] = periode.slice(0, 7).split('-')
  return jahr && monat ? `${monat}/${jahr}` : periode
}

/** Nach jeder Zahlungsaktion neu laden: Kontoauszug, Salden, Sollstellungen, Zahlungen, Läufe, Mieter-OP. */
export function invalidiereMietZahlung(qc: QueryClient) {
  for (const key of [
    'kontoauszug', 'personenkonten-saldo', 'miet-sollstellungen', 'miet-zahlungen', 'miet-laeufe',
    'miet-offene-posten', 'miet-guthaben', 'miet-lastschriftlaeufe', 'mahnungen',
  ]) {
    qc.invalidateQueries({ queryKey: [key] })
  }
}

/** Offene/teilbezahlte Sollstellungen eines Mieterkontos (für "Bestimmung des Mieters" bzw. Verrechnung). */
function useOffeneSollstellungen(personenkontoId: string) {
  return useQuery({
    queryKey: ['miet-sollstellungen', 'offen', personenkontoId],
    queryFn: () => mietSollstellungApi.sollstellungen({ personenkonto: personenkontoId }),
    select: (liste: MietSollstellung[]) =>
      liste.filter(s => (s.status === 'offen' || s.status === 'teilbezahlt') && !s.storniert_am),
  })
}

function SollstellungsAuswahl({
  liste, gewaehlt, onToggle,
}: { liste: MietSollstellung[]; gewaehlt: string[]; onToggle: (id: string) => void }) {
  if (liste.length === 0) {
    return <p className="text-xs text-gray-400">Keine offenen Sollstellungen.</p>
  }
  return (
    <div className="border rounded max-h-40 overflow-y-auto divide-y">
      {liste.map(s => {
        const rest = Number(s.summe_brutto) - Number(s.ist_betrag)
        return (
          <label key={s.id} className="flex items-center gap-2 px-2 py-1.5 text-sm cursor-pointer hover:bg-gray-50">
            <input type="checkbox" checked={gewaehlt.includes(s.id)} onChange={() => onToggle(s.id)} />
            <span className="font-mono text-xs text-blue-700">{s.opos_nr}</span>
            <span className="text-gray-600">{periodeAnzeige(s.periode)}</span>
            <span className="ml-auto tabular-nums text-gray-800">Rest {EUR(rest)}</span>
          </label>
        )
      })}
    </div>
  )
}

const toggle = (liste: string[], id: string) =>
  liste.includes(id) ? liste.filter(x => x !== id) : [...liste, id]

/** Bank-Sachkonten (18xxx) des offenen Wirtschaftsjahres — auch Grundlage der Rücklastschrift (nie 13650). */
function useBankKonten(objektId: string) {
  const { data: wirtschaftsjahre } = useQuery({
    queryKey: ['wirtschaftsjahre', objektId],
    queryFn: () => wirtschaftsjahreApi.list({ objekt: objektId }),
    select: (wjs: Wirtschaftsjahr[]) => [...wjs].sort((a, b) => b.jahr - a.jahr),
  })
  const wj = wirtschaftsjahre?.find(w => w.status === 'offen') ?? wirtschaftsjahre?.[0]

  const { data: bankKonten = [] } = useQuery({
    queryKey: ['konten', objektId, wj?.id],
    queryFn: () => buchhaltungApi.konten(objektId, wj ? { wirtschaftsjahr: wj.id } : undefined),
    enabled: !!wirtschaftsjahre,
    select: (konten: Konto[]) =>
      konten.filter(k => k.aktiv && k.kontoart !== 'summierung' && k.kontonummer.startsWith('18')),
  })
  return { bankKonten }
}

// ---------------------------------------------------------------------------
// Zahlung erfassen (Mieterkonto)
// ---------------------------------------------------------------------------

export function ZahlungErfassenDialog({
  konto, objektId, onClose, onSuccess,
}: {
  konto: PersonenkontoSaldo
  objektId: string
  onClose: () => void
  onSuccess?: () => void
}) {
  const qc = useQueryClient()
  // Ein Schlüssel je Dialogöffnung: erneutes Absenden (Doppelklick/Wiederholung nach Fehler) bucht nicht doppelt.
  const [idempotenz] = useState(() => neueUuid())
  const [bankId, setBankId] = useState('')
  const [betrag, setBetrag] = useState('')
  const [datum, setDatum] = useState(heute())
  const [text, setText] = useState('')
  const [gewaehlt, setGewaehlt] = useState<string[]>([])
  const [fehler, setFehler] = useState<string | null>(null)

  const { bankKonten } = useBankKonten(objektId)
  // Genau ein Bankkonto -> vorbelegt
  const bankEffektiv = bankId || (bankKonten.length === 1 ? bankKonten[0].id : '')

  const { data: offene = [] } = useOffeneSollstellungen(konto.id)

  const betragString = betragAlsString(betrag)
  const kannBuchen = !!bankEffektiv && !!betragString && !!datum

  const mut = useMutation({
    mutationFn: () =>
      mietZahlungApi.zahlungseingang(konto.id, {
        bank_sachkonto_id: bankEffektiv,
        betrag: betragString!,
        buchungsdatum: datum,
        buchungstext: text.trim() || undefined,
        sollstellungs_ids: gewaehlt.length > 0 ? gewaehlt : undefined,
        idempotenz_schluessel: idempotenz,
      }),
    onSuccess: () => {
      invalidiereMietZahlung(qc)
      onSuccess?.()
      onClose()
    },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Zahlung konnte nicht erfasst werden.')),
  })

  function submit() {
    setFehler(null)
    if (!bankEffektiv) { setFehler('Bitte ein Bankkonto wählen.'); return }
    if (!betragString) { setFehler('Bitte einen gültigen Betrag größer 0 eingeben.'); return }
    if (!datum) { setFehler('Bitte ein Zahlungsdatum angeben.'); return }
    mut.mutate()
  }

  return (
    <DialogRahmen
      titel="Zahlung erfassen"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button onClick={submit} disabled={!kannBuchen || mut.isPending}>
            {mut.isPending ? 'Buche…' : 'Zahlung buchen'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-600">
        <span className="font-mono text-blue-700 mr-2">{konto.kontonummer}</span>{konto.eigentuemer_name}
        {konto.einheit_nr ? ` (Einheit ${konto.einheit_nr})` : ''}
      </p>

      <div className="bg-blue-50 border border-blue-200 rounded px-3 py-2 text-xs text-blue-800 space-y-1">
        <div>{ZAHLUNG_HINWEIS_KAUTION}</div>
        <div>{ZAHLUNG_HINWEIS_UEBERZAHLUNG}</div>
      </div>
      {konto.umsatzsteuer_option === true && (
        <div className="bg-amber-50 border border-amber-300 rounded px-3 py-2 text-xs text-amber-900">
          {ZAHLUNG_HINWEIS_UST}
        </div>
      )}

      <div>
        <label htmlFor="zahlung-bank" className={labelCls}>Bankkonto (18xxx) *</label>
        <select id="zahlung-bank" className={inputCls} value={bankEffektiv} onChange={e => setBankId(e.target.value)}>
          <option value="">— Bankkonto wählen —</option>
          {bankKonten.map(k => (
            <option key={k.id} value={k.id}>{k.kontonummer} — {k.kontoname}</option>
          ))}
        </select>
      </div>

      <div className="grid grid-cols-2 gap-3">
        <div>
          <label htmlFor="zahlung-betrag" className={labelCls}>Betrag (EUR) *</label>
          <input
            id="zahlung-betrag" type="text" inputMode="decimal" className={inputCls} placeholder="0,00"
            value={betrag} onChange={e => setBetrag(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="zahlung-datum" className={labelCls}>Zahlungsdatum *</label>
          <input id="zahlung-datum" type="date" className={inputCls} value={datum} onChange={e => setDatum(e.target.value)} />
        </div>
      </div>

      <div>
        <label htmlFor="zahlung-text" className={labelCls}>Buchungstext</label>
        <input id="zahlung-text" type="text" className={inputCls} value={text} onChange={e => setText(e.target.value)} />
      </div>

      <div>
        <div className={labelCls}>
          Bestimmung des Mieters (optional) — gezielt zu tilgende Sollstellungen
        </div>
        <SollstellungsAuswahl liste={offene} gewaehlt={gewaehlt} onToggle={id => setGewaehlt(g => toggle(g, id))} />
        <p className="text-xs text-gray-400 mt-1">
          Ohne Auswahl wird in der gesetzlichen Tilgungsreihenfolge verrechnet (fällige Posten zuerst, älteste zuerst).
        </p>
      </div>

      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Stornieren / Zuordnung aufheben (Begründung Pflicht)
// ---------------------------------------------------------------------------

export type ZahlungAktion = 'stornieren' | 'zuordnung-aufheben'

const AKTION_TEXT: Record<ZahlungAktion, { titel: string; button: string; laeuft: string; hinweis: string }> = {
  stornieren: {
    titel: 'Zahlung stornieren',
    button: 'Zahlung stornieren',
    laeuft: 'Storniere…',
    hinweis: 'Die gesamte Zahlung wird storniert; die getilgten Posten werden wieder offen.',
  },
  'zuordnung-aufheben': {
    titel: 'Zuordnung aufheben',
    button: 'Zuordnung aufheben',
    laeuft: 'Hebe auf…',
    hinweis: 'Die Tilgungen dieser Zahlung werden aufgehoben; der Betrag steht danach als Guthaben bereit.',
  },
}

export function ZahlungBegruendungDialog({
  aktion, zahlungId, belegnr, onClose, onSuccess,
}: {
  aktion: ZahlungAktion
  zahlungId: string
  belegnr: string
  onClose: () => void
  onSuccess?: () => void
}) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const t = AKTION_TEXT[aktion]
  const grundOk = grund.trim().length > 0

  const mut = useMutation({
    mutationFn: () =>
      aktion === 'stornieren'
        ? mietZahlungApi.stornieren(zahlungId, grund.trim())
        : mietZahlungApi.zuordnungAufheben(zahlungId, grund.trim()),
    onSuccess: () => {
      invalidiereMietZahlung(qc)
      onSuccess?.()
      onClose()
    },
    onError: (e: unknown) => setFehler(apiFehler(e, `${t.titel} fehlgeschlagen.`)),
  })

  return (
    <DialogRahmen
      titel={t.titel}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button variant="danger" disabled={!grundOk || mut.isPending} onClick={() => { setFehler(null); mut.mutate() }}>
            {mut.isPending ? t.laeuft : t.button}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-600">Zahlung <span className="font-mono">{belegnr}</span></p>
      <p className="text-xs text-gray-500">{t.hinweis}</p>
      <div>
        <label htmlFor="zahlung-grund" className={labelCls}>Begründung (Pflichtfeld)</label>
        <textarea
          id="zahlung-grund" rows={3} className={inputCls}
          value={grund} onChange={e => setGrund(e.target.value)}
        />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Guthaben verrechnen
// ---------------------------------------------------------------------------

export function GuthabenVerrechnenDialog({
  zahlungId, belegnr, guthaben, personenkontoId, ustOption, onClose, onSuccess,
}: {
  zahlungId: string
  belegnr: string
  guthaben: number
  personenkontoId: string
  ustOption?: boolean | null
  onClose: () => void
  onSuccess?: () => void
}) {
  const qc = useQueryClient()
  const [datum, setDatum] = useState(heute())
  const [gewaehlt, setGewaehlt] = useState<string[]>([])
  const [fehler, setFehler] = useState<string | null>(null)
  const { data: offene = [] } = useOffeneSollstellungen(personenkontoId)

  const mut = useMutation({
    mutationFn: () =>
      mietZahlungApi.verrechnen(zahlungId, {
        verrechnungsdatum: datum || undefined,
        sollstellungs_ids: gewaehlt.length > 0 ? gewaehlt : undefined,
      }),
    onSuccess: () => {
      invalidiereMietZahlung(qc)
      onSuccess?.()
      onClose()
    },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Verrechnung fehlgeschlagen.')),
  })

  return (
    <DialogRahmen
      titel="Guthaben verrechnen"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button disabled={mut.isPending} onClick={() => { setFehler(null); mut.mutate() }}>
            {mut.isPending ? 'Verrechne…' : 'Verrechnen'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-600">
        Zahlung <span className="font-mono">{belegnr}</span> — Guthaben{' '}
        <span className="font-semibold tabular-nums">{EUR(guthaben)}</span>
      </p>
      {ustOption === true && (
        <div className="bg-amber-50 border border-amber-300 rounded px-3 py-2 text-xs text-amber-900">
          {ZAHLUNG_HINWEIS_UST}
        </div>
      )}
      <div>
        <label htmlFor="verrechnung-datum" className={labelCls}>Verrechnungsdatum</label>
        <input id="verrechnung-datum" type="date" className={inputCls} value={datum} onChange={e => setDatum(e.target.value)} />
      </div>
      <div>
        <div className={labelCls}>Sollstellungen (optional)</div>
        <SollstellungsAuswahl liste={offene} gewaehlt={gewaehlt} onToggle={id => setGewaehlt(g => toggle(g, id))} />
        <p className="text-xs text-gray-400 mt-1">Ohne Auswahl wird in der gesetzlichen Tilgungsreihenfolge verrechnet (fällige Posten zuerst, älteste zuerst).</p>
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Rücklastschrift erfassen (nur Zahlungen mit quelle='lastschrift', status 'aktiv')
// ---------------------------------------------------------------------------

export const RUECKLASTSCHRIFT_HINWEIS =
  'Bankgebühr separat buchen; die Weiterbelastung an den Mieter erfolgt danach über „Rücklastschriftgebühr weiterbelasten“ an der zurückgegebenen Zahlung. Die Forderungen werden wieder offen.'

export function RuecklastschriftDialog({
  zahlungId, belegnr, objektId, onClose, onSuccess,
}: {
  zahlungId: string
  belegnr: string
  objektId: string
  onClose: () => void
  onSuccess?: () => void
}) {
  const qc = useQueryClient()
  const [datum, setDatum] = useState(heute())
  const [bankId, setBankId] = useState('')
  const [grund, setGrund] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const { bankKonten } = useBankKonten(objektId)
  const bankEffektiv = bankId || (bankKonten.length === 1 ? bankKonten[0].id : '')
  const kannBuchen = !!bankEffektiv && grund.trim().length > 0 && !!datum

  const mut = useMutation({
    mutationFn: () =>
      mietLastschriftApi.ruecklastschrift(zahlungId, {
        grund: grund.trim(), bank_sachkonto_id: bankEffektiv, datum,
      }),
    onSuccess: () => {
      invalidiereMietZahlung(qc)
      onSuccess?.()
      onClose()
    },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Rücklastschrift konnte nicht erfasst werden.')),
  })

  function submit() {
    setFehler(null)
    if (!datum) { setFehler('Bitte ein Datum angeben.'); return }
    if (!bankEffektiv) { setFehler('Bitte ein Bankkonto wählen.'); return }
    if (!grund.trim()) { setFehler('Bitte eine Begründung angeben.'); return }
    mut.mutate()
  }

  return (
    <DialogRahmen
      titel="Rücklastschrift erfassen"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button variant="danger" disabled={!kannBuchen || mut.isPending} onClick={submit}>
            {mut.isPending ? 'Buche…' : 'Rücklastschrift buchen'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-600">Lastschrift-Zahlung <span className="font-mono">{belegnr}</span></p>
      <div className="bg-amber-50 border border-amber-300 rounded px-3 py-2 text-xs text-amber-900">
        {RUECKLASTSCHRIFT_HINWEIS}
      </div>
      <div>
        <label htmlFor="rls-datum" className={labelCls}>Datum *</label>
        <input id="rls-datum" type="date" className={inputCls} value={datum} onChange={e => setDatum(e.target.value)} />
      </div>
      <div>
        <label htmlFor="rls-bank" className={labelCls}>Bankkonto (18xxx) *</label>
        <select id="rls-bank" className={inputCls} value={bankEffektiv} onChange={e => setBankId(e.target.value)}>
          <option value="">— Bankkonto wählen —</option>
          {bankKonten.map(k => (
            <option key={k.id} value={k.id}>{k.kontonummer} — {k.kontoname}</option>
          ))}
        </select>
      </div>
      <div>
        <label htmlFor="rls-grund" className={labelCls}>Begründung (Pflichtfeld)</label>
        <textarea id="rls-grund" rows={3} className={inputCls} value={grund} onChange={e => setGrund(e.target.value)} />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Rücklastschriftgebühr weiterbelasten (nur zurückgegebene Lastschrift-Zahlungen)
// ---------------------------------------------------------------------------

export const RLG_VERTRETEN_HINWEIS =
  'Nur wenn der Mieter die Rückgabe zu vertreten hat – nicht bei Fehler des Vermieters, z. B. falscher Betrag, kein gültiges Mandat, Einzug vor Fälligkeit.'

export const RLG_GRUENDE: Array<{ code: RuecklastschriftGrundCode; label: string }> = [
  { code: 'keine_deckung', label: 'Keine Deckung auf dem Konto' },
  { code: 'widerspruch_unberechtigt', label: 'Unberechtigter Widerspruch des Mieters' },
  { code: 'konto_erloschen', label: 'Konto erloschen / aufgelöst' },
  { code: 'sonstiges_vom_mieter_zu_vertreten', label: 'Sonstiger, vom Mieter zu vertretender Grund' },
]

export function RuecklastschriftGebuehrDialog({
  zahlungId, belegnr, onClose, onSuccess,
}: {
  zahlungId: string
  belegnr: string
  onClose: () => void
  onSuccess?: () => void
}) {
  const qc = useQueryClient()
  const [betrag, setBetrag] = useState('')
  const [datum, setDatum] = useState(heute())
  const [grund, setGrund] = useState<RuecklastschriftGrundCode | ''>('')
  const [beleg, setBeleg] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)

  const betragString = betragAlsString(betrag)
  const kannBuchen = !!betragString && !!datum && !!grund && beleg.trim().length > 0

  const mut = useMutation({
    mutationFn: () =>
      mietMahnwesenApi.ruecklastschriftGebuehr(zahlungId, {
        betrag: betragString!,
        grund_code: grund as RuecklastschriftGrundCode,
        datum,
        beleg_hinweis: beleg.trim(),
      }),
    onSuccess: () => {
      invalidiereMietZahlung(qc)
      onSuccess?.()
      onClose()
    },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Gebühr konnte nicht weiterbelastet werden.')),
  })

  function submit() {
    setFehler(null)
    if (!betragString) { setFehler('Bitte einen gültigen Betrag größer 0 eingeben.'); return }
    if (!datum) { setFehler('Bitte ein Datum angeben.'); return }
    if (!grund) { setFehler('Bitte einen Grund wählen.'); return }
    if (!beleg.trim()) { setFehler('Bitte einen Beleg-Hinweis zur Bankgebühr angeben.'); return }
    mut.mutate()
  }

  return (
    <DialogRahmen
      titel="Rücklastschriftgebühr weiterbelasten"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button disabled={!kannBuchen || mut.isPending} onClick={submit}>
            {mut.isPending ? 'Buche…' : 'Gebühr weiterbelasten'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-600">Zurückgegebene Lastschrift <span className="font-mono">{belegnr}</span></p>
      <div className="bg-amber-50 border border-amber-300 rounded px-3 py-2 text-xs text-amber-900">
        {RLG_VERTRETEN_HINWEIS}
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label htmlFor="rlg-betrag" className={labelCls}>Betrag (EUR) *</label>
          <input
            id="rlg-betrag" type="text" inputMode="decimal" className={inputCls} placeholder="0,00"
            value={betrag} onChange={e => setBetrag(e.target.value)}
          />
          <p className="text-xs text-gray-400 mt-1">Höchstens die tatsächlich von der Bank belastete Gebühr, ohne Aufschlag.</p>
        </div>
        <div>
          <label htmlFor="rlg-datum" className={labelCls}>Datum *</label>
          <input id="rlg-datum" type="date" className={inputCls} value={datum} onChange={e => setDatum(e.target.value)} />
        </div>
      </div>
      <div>
        <label htmlFor="rlg-grund" className={labelCls}>Grund *</label>
        <select
          id="rlg-grund" className={inputCls} value={grund}
          onChange={e => setGrund(e.target.value as RuecklastschriftGrundCode | '')}
        >
          <option value="">— Grund wählen —</option>
          {RLG_GRUENDE.map(g => <option key={g.code} value={g.code}>{g.label}</option>)}
        </select>
      </div>
      <div>
        <label htmlFor="rlg-beleg" className={labelCls}>Beleg-Hinweis zur Bankgebühr *</label>
        <textarea
          id="rlg-beleg" rows={2} className={inputCls}
          placeholder="z. B. Kontoauszug 12/2026, Position „Rücklastschriftentgelt“"
          value={beleg} onChange={e => setBeleg(e.target.value)}
        />
        <p className="text-xs text-gray-400 mt-1">Nachweis der von der Bank belasteten Gebühr (Pflicht).</p>
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}
