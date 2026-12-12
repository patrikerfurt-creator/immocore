import { useState } from 'react'
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { mietSaldovortragApi } from '../../api/mietSaldovortrag'
import type {
  MietSaldovortragAbstimmung, MietSaldovortragEingabe, MietSaldovortragVorschau,
} from '../../api/mietSaldovortrag'
import { mietSollstellungApi, type MietSollstellung } from '../../api/mietSollstellung'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { invalidiereMietZahlung } from './MietZahlungDialoge'
import { istMieterkonto } from './mieterkonto'
import {
  BA_MIETE, BA_NKVZ, SALDOVORTRAG_FESTHINWEIS, SALDOVORTRAG_OHNE_BUCHUNG_HINWEIS, SALDOVORTRAG_STORNO_HINWEIS,
  SALDOVORTRAG_STORNO_ZUORDNUNG_HINWEIS, SALDOVORTRAG_VORAUSSETZUNG,
  aktiverSaldovortrag, istMonatserster, positionsBetrag, saldovortragAnlegbar, vortragBetrag,
} from './saldovortragMieter'
import type { PersonenkontoSaldo } from '../../types'

const EUR = (v: string | number | null | undefined) =>
  Number(v ?? 0).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })

/** ISO-Datum/Zeitstempel -> "TT.MM.JJJJ" (ohne Zeitzonen-Effekte). */
const DATUM = (s: string | null | undefined) => {
  if (!s) return '—'
  const [j, m, t] = s.slice(0, 10).split('-')
  return j && m && t ? `${t}.${m}.${j}` : s
}

const inputCls = 'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
const labelCls = 'block text-xs font-medium text-gray-600 mb-1'

/** Nach Anlage/Storno neu laden: Saldovorträge samt Abstimmung, Kontoauszug, Salden, Sollstellungen, Mieter-OP. */
export function invalidiereSaldovortrag(qc: QueryClient) {
  invalidiereMietZahlung(qc)
  qc.invalidateQueries({ queryKey: ['miet-saldovortraege'] })
}

/** Saldovorträge (aktiv und storniert) des Vertrags eines Mieterkontos. */
export function useSaldovortraegeVertrag(konto: PersonenkontoSaldo) {
  const mietvertragId = konto.mietvertrag_id
  return useQuery({
    queryKey: ['miet-saldovortraege', 'vertrag', mietvertragId],
    queryFn: () => mietSaldovortragApi.liste({ mietvertrag: mietvertragId! }),
    select: antwort => antwort.saldovortraege,
    enabled: istMieterkonto(konto) && !!mietvertragId,
  })
}

// ---------------------------------------------------------------------------
// Anlage-Dialog
// ---------------------------------------------------------------------------

/** Schlüssel der Eingaben, für die eine Vorschau gilt (die Referenz beeinflusst die Vorschau nicht). */
function vorschauSchluessel(e: MietSaldovortragEingabe): string {
  return [e.mietvertrag, e.stichtag, e.betrag_miete, e.betrag_nk, e.text ?? ''].join('|')
}

export function SaldovortragDialog({ konto, onClose }: { konto: PersonenkontoSaldo; onClose: () => void }) {
  const qc = useQueryClient()
  const [stichtag, setStichtag] = useState('')
  const [miete, setMiete] = useState('')
  const [nk, setNk] = useState('')
  const [referenz, setReferenz] = useState('')
  const [text, setText] = useState('')
  const [vorschau, setVorschau] = useState<{ schluessel: string; daten: MietSaldovortragVorschau } | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)

  const betragMiete = vortragBetrag(miete)
  const betragNk = vortragBetrag(nk)

  function pruefeEingabe(): string[] {
    const f: string[] = []
    if (!stichtag) f.push('Bitte den Stichtag (Monatserster) angeben.')
    else if (!istMonatserster(stichtag)) f.push('Der Stichtag muss ein Monatserster sein.')
    if (betragMiete === null) f.push('Miete: kein gültiger Betrag.')
    if (betragNk === null) f.push('Nebenkosten-Vorauszahlung: kein gültiger Betrag.')
    if (betragMiete !== null && betragNk !== null && Number(betragMiete) + Number(betragNk) <= 0) {
      f.push('Mindestens ein Betrag (Miete oder Nebenkosten-Vorauszahlung) muss größer 0 sein.')
    }
    return f
  }
  const eingabeFehler = pruefeEingabe()

  const eingabe: MietSaldovortragEingabe | null =
    eingabeFehler.length === 0 && konto.mietvertrag_id
      ? {
          mietvertrag: konto.mietvertrag_id, stichtag, betrag_miete: betragMiete!, betrag_nk: betragNk!,
          text: text.trim(),
        }
      : null

  const vorschauMut = useMutation({
    mutationFn: (body: MietSaldovortragEingabe) => mietSaldovortragApi.vorschau(body),
    onSuccess: (daten, body) => { setVorschau({ schluessel: vorschauSchluessel(body), daten }); setFehler(null) },
    onError: (e: unknown) => { setVorschau(null); setFehler(apiFehler(e, 'Die Vorschau ist fehlgeschlagen.')) },
  })

  const anlegenMut = useMutation({
    mutationFn: (body: MietSaldovortragEingabe) => mietSaldovortragApi.anlegen(body),
    onSuccess: () => { invalidiereSaldovortrag(qc); onClose() },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Der Saldovortrag konnte nicht angelegt werden.')),
  })

  // Eine Vorschau gilt nur für genau die Eingaben, mit denen sie erstellt wurde.
  const vorschauAktuell = vorschau && eingabe && vorschau.schluessel === vorschauSchluessel(eingabe) ? vorschau.daten : null

  function zeigeVorschau() {
    if (!eingabe || vorschauMut.isPending) return
    setFehler(null)
    vorschauMut.mutate(eingabe)
  }

  function legeAn() {
    if (!eingabe || !vorschauAktuell || anlegenMut.isPending) return
    setFehler(null)
    anlegenMut.mutate({ ...eingabe, referenz: referenz.trim() })
  }

  return (
    <DialogRahmen
      titel="Saldovortrag (Altbestand) übernehmen"
      onClose={onClose}
      breit
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button variant="secondary" disabled={!eingabe || vorschauMut.isPending} onClick={zeigeVorschau}>
            {vorschauMut.isPending ? 'Prüfe…' : 'Vorschau'}
          </Button>
          <Button
            disabled={!vorschauAktuell || anlegenMut.isPending}
            title={vorschauAktuell ? undefined : 'Zuerst eine aktuelle Vorschau erstellen'}
            onClick={legeAn}
          >
            {anlegenMut.isPending ? 'Lege an…' : 'Saldovortrag anlegen'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700">
        Mieterkonto <span className="font-mono">{konto.kontonummer}</span> — {konto.eigentuemer_name}
        {konto.einheit_nr ? ` (Einheit ${konto.einheit_nr})` : ''}
      </p>

      <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 space-y-1" data-testid="sv-festhinweise">
        <p>{SALDOVORTRAG_FESTHINWEIS}</p>
        <p className="font-medium">{SALDOVORTRAG_VORAUSSETZUNG}</p>
      </div>

      <div className="grid grid-cols-2 gap-3">
        <div>
          <label htmlFor="sv-stichtag" className={labelCls}>Stichtag (Monatserster) *</label>
          <input id="sv-stichtag" type="date" className={inputCls} value={stichtag} onChange={e => setStichtag(e.target.value)} />
        </div>
        <div>
          <label htmlFor="sv-referenz" className={labelCls}>Referenz (Altsystem-Beleg)</label>
          <input
            id="sv-referenz" type="text" maxLength={60} className={inputCls}
            value={referenz} onChange={e => setReferenz(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="sv-miete" className={labelCls}>Miete (BA 015, EUR)</label>
          <input
            id="sv-miete" type="text" inputMode="decimal" className={inputCls} placeholder="0,00"
            value={miete} onChange={e => setMiete(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="sv-nk" className={labelCls}>Nebenkosten-Vorauszahlung (BA 016, EUR, optional)</label>
          <input
            id="sv-nk" type="text" inputMode="decimal" className={inputCls} placeholder="0,00"
            value={nk} onChange={e => setNk(e.target.value)}
          />
        </div>
      </div>
      <div>
        <label htmlFor="sv-text" className={labelCls}>Text (optional, Buchungstext)</label>
        <input
          id="sv-text" type="text" maxLength={200} className={inputCls}
          value={text} onChange={e => setText(e.target.value)}
        />
      </div>

      {eingabeFehler.length > 0 && (stichtag || miete || nk) && (
        <ul className="text-xs text-gray-500 list-disc ml-5" data-testid="sv-eingabefehler">
          {eingabeFehler.map(f => <li key={f}>{f}</li>)}
        </ul>
      )}

      {vorschauAktuell && <SaldovortragVorschauAnzeige v={vorschauAktuell} />}
      {vorschau && !vorschauAktuell && (
        <p className="text-xs text-amber-700" data-testid="sv-vorschau-veraltet">
          Die Eingaben wurden geändert – bitte die Vorschau erneut erstellen.
        </p>
      )}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

function SaldovortragVorschauAnzeige({ v }: { v: MietSaldovortragVorschau }) {
  const soll = v.variante === 'soll'
  return (
    <section className="space-y-2 border rounded px-3 py-2" data-testid="sv-vorschau">
      <h3 className="text-sm font-semibold text-gray-800">
        Vorschau — {soll ? 'Soll-Versteuerung' : 'Ist-Versteuerung'}
      </h3>
      <p className="text-xs text-gray-600">
        Vertrag {v.vertragsnummer} · Stichtag {DATUM(v.stichtag)} · Miete {EUR(v.betrag_miete)} · Nebenkosten-Vorauszahlung{' '}
        {EUR(v.betrag_nk)} · Summe <span className="font-semibold">{EUR(v.summe)}</span>
      </p>

      {v.buchungszeilen.length > 0 ? (
        <div className="overflow-x-auto border rounded">
          <table className="w-full text-xs">
            <thead className="bg-gray-50 border-b">
              <tr>
                <th className="text-left px-2 py-1">Datum</th>
                <th className="text-left px-2 py-1">Soll</th>
                <th className="text-left px-2 py-1">Haben</th>
                <th className="text-left px-2 py-1">BA</th>
                <th className="text-left px-2 py-1">Text</th>
                <th className="text-right px-2 py-1">Betrag</th>
              </tr>
            </thead>
            <tbody>
              {v.buchungszeilen.map((z, i) => (
                <tr key={i} className="border-t align-top" data-testid="sv-buchungszeile">
                  <td className="px-2 py-1 whitespace-nowrap">{DATUM(z.buchungsdatum)}</td>
                  <td className="px-2 py-1">{z.soll}</td>
                  <td className="px-2 py-1 font-mono">{z.haben}</td>
                  <td className="px-2 py-1">{z.buchungsart}</td>
                  <td className="px-2 py-1">{z.text}</td>
                  <td className="px-2 py-1 text-right whitespace-nowrap">{EUR(z.betrag)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="text-sm text-gray-700 bg-gray-50 border border-gray-200 rounded px-3 py-2" data-testid="sv-ohne-buchung">
          {SALDOVORTRAG_OHNE_BUCHUNG_HINWEIS}
        </p>
      )}

      {v.positionen.length > 0 && (
        <ul className="text-xs text-gray-600 list-disc ml-5" data-testid="sv-positionen">
          {v.positionen.map(p => (
            <li key={p.ba_nr}>BA {p.ba_nr} {p.bezeichnung}: {EUR(p.betrag)} (Erlöskonto {p.erloeskonto_nr})</li>
          ))}
        </ul>
      )}

      <p className="text-sm text-gray-800" data-testid="sv-saldo-danach">
        Saldo des Mieterkontos nach dem Vortrag:{' '}
        <span className={`font-semibold tabular-nums ${Number(v.saldo_nach_vortrag) < 0 ? 'text-red-600' : 'text-green-600'}`}>
          {EUR(v.saldo_nach_vortrag)}
        </span>
      </p>
      {v.hinweise.length > 0 && (
        <ul className="text-xs text-gray-500 list-disc ml-5">
          {v.hinweise.map(h => <li key={h}>{h}</li>)}
        </ul>
      )}
    </section>
  )
}

// ---------------------------------------------------------------------------
// Storno-Dialog
// ---------------------------------------------------------------------------

export function SaldovortragStornoDialog({ vortrag, onClose }: { vortrag: MietSollstellung; onClose: () => void }) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const zugeordnet = Number(vortrag.ist_betrag) > 0

  const mut = useMutation({
    mutationFn: () => mietSollstellungApi.sollstellungStornieren(vortrag.id, grund.trim()),
    onSuccess: () => { invalidiereSaldovortrag(qc); onClose() },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Der Saldovortrag konnte nicht storniert werden.')),
  })

  return (
    <DialogRahmen
      titel="Saldovortrag stornieren"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button
            variant="danger" disabled={grund.trim().length === 0 || zugeordnet || mut.isPending}
            onClick={() => { setFehler(null); mut.mutate() }}
          >
            {mut.isPending ? 'Storniere…' : 'Saldovortrag stornieren'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-600">
        Saldovortrag <span className="font-mono">{vortrag.opos_nr}</span> zum {DATUM(vortrag.periode)} über {EUR(vortrag.summe_brutto)}
      </p>
      {zugeordnet
        ? <p className="text-sm text-red-700" data-testid="sv-storno-zuordnung">{SALDOVORTRAG_STORNO_ZUORDNUNG_HINWEIS}</p>
        : <p className="text-xs text-gray-500">{SALDOVORTRAG_STORNO_HINWEIS}</p>}
      <div>
        <label htmlFor="sv-storno-grund" className={labelCls}>Begründung (Pflichtfeld)</label>
        <textarea
          id="sv-storno-grund" rows={3} className={inputCls}
          value={grund} onChange={e => setGrund(e.target.value)}
        />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Einbindung im Mieterkonto
// ---------------------------------------------------------------------------

/** Schaltfläche „Saldovortrag“ (nur Mieterkonto, steuerfreier Vertrag, ohne aktiven Vortrag) samt Anlage-Dialog. */
export function SaldovortragAktion({ konto }: { konto: PersonenkontoSaldo }) {
  const [offen, setOffen] = useState(false)
  const q = useSaldovortraegeVertrag(konto)
  if (!saldovortragAnlegbar(konto, q.data)) return null
  return (
    <>
      <Button variant="secondary" size="sm" onClick={() => setOffen(true)}>Saldovortrag</Button>
      {offen && <SaldovortragDialog konto={konto} onClose={() => setOffen(false)} />}
    </>
  )
}

/** Anzeige des aktiven Saldovortrags eines Mieterkontos mit Storno. */
export function SaldovortragBox({ konto }: { konto: PersonenkontoSaldo }) {
  const [storno, setStorno] = useState(false)
  const q = useSaldovortraegeVertrag(konto)
  const vortrag = aktiverSaldovortrag(q.data)
  if (!vortrag) return null
  const zugeordnet = Number(vortrag.ist_betrag) > 0

  return (
    <div className="bg-white rounded-lg border p-4 mb-4 space-y-2" data-testid="sv-aktiv">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h3 className="text-sm font-semibold text-gray-800">Saldovortrag (Altbestand)</h3>
          <p className="text-xs text-gray-600 mt-1">
            OPOS-Nr. <span className="font-mono">{vortrag.opos_nr}</span> · Stichtag {DATUM(vortrag.periode)}
            {' '}· Miete {EUR(positionsBetrag(vortrag, BA_MIETE))}
            {' '}· Nebenkosten-Vorauszahlung {EUR(positionsBetrag(vortrag, BA_NKVZ))}
            {' '}· Summe <span className="font-semibold">{EUR(vortrag.summe_brutto)}</span>
            {' '}· bezahlt {EUR(vortrag.ist_betrag)}
          </p>
          <p className="text-xs text-gray-600">
            Referenz: {vortrag.vortrag_referenz ? vortrag.vortrag_referenz : '—'}
          </p>
        </div>
        <Button
          variant="danger" size="sm" onClick={() => setStorno(true)} disabled={zugeordnet}
          title={zugeordnet ? SALDOVORTRAG_STORNO_ZUORDNUNG_HINWEIS : undefined}
        >
          Stornieren
        </Button>
      </div>
      {zugeordnet && (
        <p className="text-xs text-amber-800" data-testid="sv-box-zuordnung">{SALDOVORTRAG_STORNO_ZUORDNUNG_HINWEIS}</p>
      )}
      <p className="text-xs text-gray-500">{SALDOVORTRAG_FESTHINWEIS}</p>
      {storno && <SaldovortragStornoDialog vortrag={vortrag} onClose={() => setStorno(false)} />}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Abstimmung je Objekt
// ---------------------------------------------------------------------------

export function SaldovortragAbstimmungTabelle({ a }: { a: MietSaldovortragAbstimmung }) {
  const sollMethode = a.summe_buchungen_90080 !== null && a.abweichung !== null
  const abweichend = sollMethode && Number(a.abweichung) !== 0
  return (
    <div className="bg-white border rounded-lg p-4 space-y-2" data-testid="sv-abstimmung">
      <h2 className="text-sm font-semibold text-gray-800">Saldovorträge (Altbestand) — Abstimmung</h2>
      <table className="text-sm">
        <tbody>
          <tr><td className="pr-6 text-gray-600">Anzahl aktiver Saldovorträge</td><td className="text-right tabular-nums" data-testid="sv-abst-anzahl">{a.anzahl}</td></tr>
          <tr><td className="pr-6 text-gray-600">Summe Miete</td><td className="text-right tabular-nums" data-testid="sv-abst-miete">{EUR(a.summe_miete)}</td></tr>
          <tr><td className="pr-6 text-gray-600">Summe Nebenkosten-Vorauszahlung</td><td className="text-right tabular-nums" data-testid="sv-abst-nk">{EUR(a.summe_nk)}</td></tr>
          <tr className="font-semibold"><td className="pr-6 text-gray-800">Summe gesamt</td><td className="text-right tabular-nums" data-testid="sv-abst-gesamt">{EUR(a.summe_gesamt)}</td></tr>
          {sollMethode && (
            <>
              <tr><td className="pr-6 text-gray-600">Summe Buchungen auf 90080</td><td className="text-right tabular-nums" data-testid="sv-abst-90080">{EUR(a.summe_buchungen_90080)}</td></tr>
              <tr>
                <td className="pr-6 text-gray-600">Abweichung</td>
                <td
                  className={`text-right tabular-nums font-semibold ${abweichend ? 'text-red-600' : 'text-green-600'}`}
                  data-testid="sv-abst-abweichung"
                >
                  {EUR(a.abweichung)}
                </td>
              </tr>
            </>
          )}
        </tbody>
      </table>
      {abweichend && (
        <p role="alert" className="text-xs text-red-700" data-testid="sv-abst-warnung">
          Die Buchungen auf 90080 stimmen nicht mit der Summe der Saldovorträge überein — bitte prüfen.
        </p>
      )}
      {!sollMethode && (
        <p className="text-xs text-gray-500" data-testid="sv-abst-ist">
          Ist-Versteuerung: keine Hauptbuchbuchung, daher kein Abgleich mit 90080.
        </p>
      )}
    </div>
  )
}

/** Abstimmungsbox je Objekt; erscheint nur, wenn es aktive Saldovorträge gibt. */
export function SaldovortragAbstimmungBox({ objektId }: { objektId: string }) {
  const q = useQuery({
    queryKey: ['miet-saldovortraege', 'abstimmung', objektId],
    queryFn: () => mietSaldovortragApi.liste({ objekt: objektId }),
    select: antwort => antwort.abstimmung,
  })
  if (q.isError) return <FehlerText text={apiFehler(q.error, 'Die Abstimmung der Saldovorträge konnte nicht geladen werden.')} />
  if (!q.data || q.data.anzahl === 0) return null
  return <SaldovortragAbstimmungTabelle a={q.data} />
}
