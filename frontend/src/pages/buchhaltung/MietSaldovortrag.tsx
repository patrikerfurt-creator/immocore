import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { mietSaldovortragApi } from '../../api/mietSaldovortrag'
import type {
  MietSaldovortragAbstimmung, MietSaldovortragEingabe, MietSaldovortragVorschau,
} from '../../api/mietSaldovortrag'
import { mietSollstellungApi, type MietSollstellung } from '../../api/mietSollstellung'
import { mietvertraegeApi } from '../../api/mietvertraege'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { invalidiereMietZahlung } from './MietZahlungDialoge'
import { istMieterkonto } from './mieterkonto'
import {
  BA_MIETE, BA_NKVZ, SALDOVORTRAG_FESTHINWEIS, SALDOVORTRAG_OHNE_BUCHUNG_HINWEIS, SALDOVORTRAG_STORNO_HINWEIS,
  SALDOVORTRAG_STORNO_ZUORDNUNG_HINWEIS, SALDOVORTRAG_UST_NICHT_FREIGEGEBEN, SALDOVORTRAG_VORAUSSETZUNG,
  UST_BEHANDLUNG_LABEL, aktiverSaldovortrag, istMonatserster, istSteuerpflichtigesMieterkonto, optionalerBetrag,
  positionsBetrag, saldovortragDialogMoeglich, saldovortragLabel, ustSatzAnzeige, ustSatzEingabe, vortragBetrag,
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

/** Antwort der Saldovortrag-Liste des Vertrags eines Mieterkontos (Vorträge, Abstimmung, Schalter `ust_vortrag_aktiv`). */
export function useSaldovortragAntwortVertrag(konto: PersonenkontoSaldo) {
  const mietvertragId = konto.mietvertrag_id
  return useQuery({
    queryKey: ['miet-saldovortraege', 'vertrag', mietvertragId],
    queryFn: () => mietSaldovortragApi.liste({ mietvertrag: mietvertragId! }),
    enabled: istMieterkonto(konto) && !!mietvertragId,
  })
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

/** Saldovorträge (aktiv und storniert) aller Verträge eines Objekts (z. B. für Labels in der OP-Liste). */
export function useSaldovortraegeObjekt(objektId: string | null, enabled = true) {
  return useQuery({
    queryKey: ['miet-saldovortraege', 'abstimmung', objektId],
    queryFn: () => mietSaldovortragApi.liste({ objekt: objektId! }),
    select: antwort => antwort.saldovortraege,
    enabled: enabled && !!objektId,
  })
}

// ---------------------------------------------------------------------------
// Anlage-Dialog
// ---------------------------------------------------------------------------

/**
 * Schlüssel der Eingaben, für die eine Vorschau gilt (die Referenz beeinflusst die Vorschau nicht).
 * Die USt-Angaben (nur steuerpflichtiger Vertrag) gehören dazu; bei steuerfreiem Vertrag sind sie leer.
 */
function vorschauSchluessel(e: MietSaldovortragEingabe): string {
  return [
    e.mietvertrag, e.stichtag, e.betrag_miete, e.betrag_nk, e.text ?? '', e.ust_satz ?? '', e.ust_miete ?? '', e.ust_nk ?? '',
  ].join('|')
}

export function SaldovortragDialog({ konto, onClose, ustVortragAktiv = false }: {
  konto: PersonenkontoSaldo
  onClose: () => void
  /** Schalter „Saldovortrag für steuerpflichtige Verträge“ (`ust_vortrag_aktiv` der Liste); nur für steuerpflichtige Verträge relevant. */
  ustVortragAktiv?: boolean
}) {
  const qc = useQueryClient()
  const steuerpflichtig = istSteuerpflichtigesMieterkonto(konto)
  const gesperrt = steuerpflichtig && !ustVortragAktiv
  const [stichtag, setStichtag] = useState('')
  const [miete, setMiete] = useState('')
  const [nk, setNk] = useState('')
  const [referenz, setReferenz] = useState('')
  const [text, setText] = useState('')
  const [satzEingabe, setSatzEingabe] = useState<string | null>(null)   // null = nicht angefasst -> Vertragssatz
  const [ustMiete, setUstMiete] = useState('')
  const [ustNk, setUstNk] = useState('')
  const [bestaetigt, setBestaetigt] = useState(false)
  const [vorschau, setVorschau] = useState<{ schluessel: string; daten: MietSaldovortragVorschau } | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)

  // Vertragssatz zum Vorbelegen des Satzfeldes (nur steuerpflichtig und freigegeben).
  const vertragssatz = useQuery({
    queryKey: ['mietvertraege', 'detail', konto.mietvertrag_id],
    queryFn: () => mietvertraegeApi.get(konto.mietvertrag_id!),
    select: mv => mv.ust_satz,
    enabled: steuerpflichtig && !gesperrt && !!konto.mietvertrag_id,
  }).data
  const satzFeld = satzEingabe ?? (vertragssatz ? ustSatzAnzeige(vertragssatz) : '')

  const betragMiete = vortragBetrag(miete)
  const betragNk = vortragBetrag(nk)
  const satzNorm = steuerpflichtig ? ustSatzEingabe(satzFeld) : ''
  const ustMieteNorm = steuerpflichtig ? optionalerBetrag(ustMiete) : ''
  const ustNkNorm = steuerpflichtig ? optionalerBetrag(ustNk) : ''

  function pruefeEingabe(): string[] {
    const f: string[] = []
    if (!stichtag) f.push('Bitte den Stichtag (Monatserster) angeben.')
    else if (!istMonatserster(stichtag)) f.push('Der Stichtag muss ein Monatserster sein.')
    if (betragMiete === null) f.push('Miete: kein gültiger Betrag.')
    if (betragNk === null) f.push('Nebenkosten-Vorauszahlung: kein gültiger Betrag.')
    if (betragMiete !== null && betragNk !== null && Number(betragMiete) + Number(betragNk) <= 0) {
      f.push('Mindestens ein Betrag (Miete oder Nebenkosten-Vorauszahlung) muss größer 0 sein.')
    }
    if (satzNorm === null) f.push('USt-Satz: kein gültiger Satz (größer 0 und höchstens 100 %).')
    if (ustMieteNorm === null) f.push('USt Miete: kein gültiger Betrag.')
    if (ustNkNorm === null) f.push('USt Nebenkosten-Vorauszahlung: kein gültiger Betrag.')
    return f
  }
  const eingabeFehler = pruefeEingabe()

  // Steuerfreier Vertrag: genau die Eingabe von Stufe 4f-4 (keine USt-Felder, auch nicht leer).
  const eingabe: MietSaldovortragEingabe | null =
    !gesperrt && eingabeFehler.length === 0 && konto.mietvertrag_id
      ? {
          mietvertrag: konto.mietvertrag_id, stichtag, betrag_miete: betragMiete!, betrag_nk: betragNk!,
          text: text.trim(),
          ...(steuerpflichtig && satzNorm ? { ust_satz: satzNorm } : {}),
          ...(steuerpflichtig && ustMieteNorm ? { ust_miete: ustMieteNorm } : {}),
          ...(steuerpflichtig && ustNkNorm ? { ust_nk: ustNkNorm } : {}),
        }
      : null

  const vorschauMut = useMutation({
    mutationFn: (body: MietSaldovortragEingabe) => mietSaldovortragApi.vorschau(body),
    onSuccess: (daten, body) => {
      setVorschau({ schluessel: vorschauSchluessel(body), daten }); setBestaetigt(false); setFehler(null)
    },
    onError: (e: unknown) => { setVorschau(null); setBestaetigt(false); setFehler(apiFehler(e, 'Die Vorschau ist fehlgeschlagen.')) },
  })

  const anlegenMut = useMutation({
    mutationFn: (body: MietSaldovortragEingabe) => mietSaldovortragApi.anlegen(body),
    onSuccess: () => { invalidiereSaldovortrag(qc); onClose() },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Der Saldovortrag konnte nicht angelegt werden.')),
  })

  // Eine Vorschau gilt nur für genau die Eingaben, mit denen sie erstellt wurde.
  const aktuellerSchluessel = eingabe ? vorschauSchluessel(eingabe) : null
  const vorschauAktuell = vorschau && aktuellerSchluessel !== null && vorschau.schluessel === aktuellerSchluessel ? vorschau.daten : null

  // Jede Änderung eines vorschaurelevanten Feldes nimmt auch die Pflichtbestätigung zurück.
  useEffect(() => { setBestaetigt(false) }, [aktuellerSchluessel])

  const behandlung = vorschauAktuell
    ? (vorschauAktuell.bestaetigung_behandlung_erwartet || vorschauAktuell.vortrag_ust_behandlung || '')
    : ''
  const ustVorschau = !!vorschauAktuell?.vortrag_ust_behandlung
  const anlegenErlaubt = !!vorschauAktuell && (!steuerpflichtig || (bestaetigt && !!behandlung))

  function zeigeVorschau() {
    if (!eingabe || vorschauMut.isPending) return
    setFehler(null)
    vorschauMut.mutate(eingabe)
  }

  function legeAn() {
    if (!eingabe || !vorschauAktuell || !anlegenErlaubt || anlegenMut.isPending) return
    setFehler(null)
    const body: MietSaldovortragEingabe = { ...eingabe, referenz: referenz.trim() }
    if (steuerpflichtig) {
      body.bestaetigung_ust = true
      body.bestaetigung_behandlung = behandlung as 'bei_zahlung' | 'bereits_versteuert'
    }
    anlegenMut.mutate(body)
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
            disabled={!anlegenErlaubt || anlegenMut.isPending}
            title={
              !vorschauAktuell ? 'Zuerst eine aktuelle Vorschau erstellen'
                : !anlegenErlaubt ? 'Zuerst die Bestätigung zur Umsatzsteuer setzen' : undefined
            }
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

      {gesperrt ? (
        <p
          className="text-sm text-gray-600 bg-gray-100 border border-gray-200 rounded px-3 py-2"
          data-testid="sv-ust-gesperrt"
        >
          {SALDOVORTRAG_UST_NICHT_FREIGEGEBEN}
        </p>
      ) : (
        <>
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
              <label htmlFor="sv-miete" className={labelCls}>
                {steuerpflichtig ? 'Miete (BA 015) — Betrag brutto (inkl. USt), EUR' : 'Miete (BA 015, EUR)'}
              </label>
              <input
                id="sv-miete" type="text" inputMode="decimal" className={inputCls} placeholder="0,00"
                value={miete} onChange={e => setMiete(e.target.value)}
              />
            </div>
            <div>
              <label htmlFor="sv-nk" className={labelCls}>
                {steuerpflichtig
                  ? 'Nebenkosten-Vorauszahlung (BA 016) — Betrag brutto (inkl. USt), EUR, optional'
                  : 'Nebenkosten-Vorauszahlung (BA 016, EUR, optional)'}
              </label>
              <input
                id="sv-nk" type="text" inputMode="decimal" className={inputCls} placeholder="0,00"
                value={nk} onChange={e => setNk(e.target.value)}
              />
            </div>
            {steuerpflichtig && (
              <div>
                <label htmlFor="sv-ust-satz" className={labelCls}>USt-Satz (%) — Vorbelegung: Satz des Vertrags</label>
                <input
                  id="sv-ust-satz" type="text" inputMode="decimal" className={inputCls} placeholder="19"
                  value={satzFeld} onChange={e => setSatzEingabe(e.target.value)}
                />
              </div>
            )}
          </div>
          {steuerpflichtig && (
            <details className="text-sm" data-testid="sv-ust-abweichend">
              <summary className="cursor-pointer text-gray-700">USt abweichend angeben</summary>
              <div className="grid grid-cols-2 gap-3 mt-2">
                <div>
                  <label htmlFor="sv-ust-miete" className={labelCls}>USt Miete (EUR, leer = rechnerisch)</label>
                  <input
                    id="sv-ust-miete" type="text" inputMode="decimal" className={inputCls}
                    value={ustMiete} onChange={e => setUstMiete(e.target.value)}
                  />
                </div>
                <div>
                  <label htmlFor="sv-ust-nk" className={labelCls}>USt Nebenkosten-Vorauszahlung (EUR, leer = rechnerisch)</label>
                  <input
                    id="sv-ust-nk" type="text" inputMode="decimal" className={inputCls}
                    value={ustNk} onChange={e => setUstNk(e.target.value)}
                  />
                </div>
              </div>
            </details>
          )}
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
        </>
      )}

      {vorschauAktuell && <SaldovortragVorschauAnzeige v={vorschauAktuell} />}
      {vorschauAktuell && steuerpflichtig && ustVorschau && (
        <label
          className="flex items-start gap-2 text-sm text-gray-800 border border-amber-300 bg-amber-50 rounded px-3 py-2"
          data-testid="sv-bestaetigung"
        >
          <input
            type="checkbox" className="mt-0.5" checked={bestaetigt} onChange={e => setBestaetigt(e.target.checked)}
          />
          <span>{vorschauAktuell.bestaetigung_text}</span>
        </label>
      )}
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
  const steuer = !!v.vortrag_ust_behandlung
  return (
    <section className="space-y-2 border rounded px-3 py-2" data-testid="sv-vorschau">
      <h3 className="text-sm font-semibold text-gray-800">
        Vorschau — {soll ? 'Soll-Versteuerung' : 'Ist-Versteuerung'}
      </h3>
      <p className="text-xs text-gray-600">
        Vertrag {v.vertragsnummer} · Stichtag {DATUM(v.stichtag)} · Miete {EUR(v.betrag_miete)} · Nebenkosten-Vorauszahlung{' '}
        {EUR(v.betrag_nk)} · Summe <span className="font-semibold">{EUR(v.summe)}</span>
        {steuer && ' (brutto)'}
      </p>

      {steuer && (
        <div className="space-y-1" data-testid="sv-ust-vorschau">
          <p className="text-xs text-gray-600" data-testid="sv-ust-satz">USt-Satz: {ustSatzAnzeige(v.ust_satz)} %</p>
          <div className="overflow-x-auto border rounded">
            <table className="w-full text-xs" aria-label="USt-Aufteilung">
              <thead className="bg-gray-50 border-b">
                <tr>
                  <th className="text-left px-2 py-1">Position</th>
                  <th className="text-right px-2 py-1">Brutto</th>
                  <th className="text-right px-2 py-1">Netto</th>
                  <th className="text-right px-2 py-1">USt</th>
                </tr>
              </thead>
              <tbody>
                {v.positionen.map(p => (
                  <tr key={p.ba_nr} className="border-t" data-testid="sv-ust-zeile">
                    <td className="px-2 py-1">BA {p.ba_nr} {p.bezeichnung}</td>
                    <td className="px-2 py-1 text-right tabular-nums">{EUR(p.brutto ?? p.betrag)}</td>
                    <td className="px-2 py-1 text-right tabular-nums">{EUR(p.netto)}</td>
                    <td className="px-2 py-1 text-right tabular-nums">
                      {EUR(p.ust)}
                      {p.ust_rechnerisch != null && p.ust != null && Number(p.ust_rechnerisch) !== Number(p.ust) && (
                        <span className="text-gray-500"> (rechnerisch {EUR(p.ust_rechnerisch)})</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr className="border-t font-semibold bg-gray-50" data-testid="sv-ust-summe">
                  <td className="px-2 py-1">Summe</td>
                  <td className="px-2 py-1 text-right tabular-nums">{EUR(v.summe)}</td>
                  <td className="px-2 py-1 text-right tabular-nums">{EUR(v.summe_netto)}</td>
                  <td className="px-2 py-1 text-right tabular-nums">{EUR(v.summe_ust)}</td>
                </tr>
              </tfoot>
            </table>
          </div>
        </div>
      )}

      {(v.warnungen ?? []).length > 0 && (
        <ul
          className="text-xs text-amber-900 bg-amber-50 border border-amber-300 rounded px-3 py-2 list-disc pl-6"
          data-testid="sv-warnungen"
        >
          {(v.warnungen ?? []).map(w => <li key={w}>{w}</li>)}
        </ul>
      )}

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

      {!steuer && v.positionen.length > 0 && (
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
        <ul className="text-xs text-gray-500 list-disc ml-5" data-testid="sv-hinweise">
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

/**
 * Schaltfläche „Saldovortrag“ (nur Mieterkonto ohne aktiven Vortrag) samt Anlage-Dialog. Steuerpflichtige Verträge:
 * der Dialog ist nur bei eingeschaltetem Schalter (`ust_vortrag_aktiv`) bedienbar, sonst zeigt er den grauen Hinweis.
 */
export function SaldovortragAktion({ konto }: { konto: PersonenkontoSaldo }) {
  const [offen, setOffen] = useState(false)
  const q = useSaldovortragAntwortVertrag(konto)
  if (!saldovortragDialogMoeglich(konto, q.data?.saldovortraege)) return null
  return (
    <>
      <Button variant="secondary" size="sm" onClick={() => setOffen(true)}>Saldovortrag</Button>
      {offen && (
        <SaldovortragDialog
          konto={konto} onClose={() => setOffen(false)} ustVortragAktiv={q.data?.ust_vortrag_aktiv === true}
        />
      )}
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
  const steuerpflichtig = !!vortrag.vortrag_ust_behandlung && vortrag.ust_satz != null

  return (
    <div className="bg-white rounded-lg border p-4 mb-4 space-y-2" data-testid="sv-aktiv">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h3 className="text-sm font-semibold text-gray-800">
            {steuerpflichtig ? `${saldovortragLabel(vortrag)} — Altbestand` : 'Saldovortrag (Altbestand)'}
          </h3>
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
          {steuerpflichtig && (
            <p className="text-xs text-gray-600" data-testid="sv-box-ust">
              Netto {EUR(vortrag.summe_netto)} · USt {EUR(vortrag.summe_ust)} ({ustSatzAnzeige(vortrag.ust_satz)} %)
              {' '}· {UST_BEHANDLUNG_LABEL[vortrag.vortrag_ust_behandlung as string] ?? vortrag.vortrag_ust_behandlung}
              {vortrag.vortrag_ust_bestaetigt_am ? ` · USt-Bestätigung am ${DATUM(vortrag.vortrag_ust_bestaetigt_am)}` : ''}
            </p>
          )}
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
  const ustJeSatz = a.ust_je_satz ?? []
  const ustOffen = Number(a.ust_offen_ist ?? 0)
  const ustVersteuert = Number(a.summe_ust_bereits_versteuert ?? 0)
  return (
    <div className="bg-white border rounded-lg p-4 space-y-2" data-testid="sv-abstimmung">
      <h2 className="text-sm font-semibold text-gray-800">Saldovorträge (Altbestand) — Abstimmung</h2>
      <table className="text-sm">
        <tbody>
          <tr><td className="pr-6 text-gray-600">Anzahl aktiver Saldovorträge</td><td className="text-right tabular-nums" data-testid="sv-abst-anzahl">{a.anzahl}</td></tr>
          <tr><td className="pr-6 text-gray-600">Summe Miete</td><td className="text-right tabular-nums" data-testid="sv-abst-miete">{EUR(a.summe_miete)}</td></tr>
          <tr><td className="pr-6 text-gray-600">Summe Nebenkosten-Vorauszahlung</td><td className="text-right tabular-nums" data-testid="sv-abst-nk">{EUR(a.summe_nk)}</td></tr>
          <tr className="font-semibold"><td className="pr-6 text-gray-800">Summe gesamt</td><td className="text-right tabular-nums" data-testid="sv-abst-gesamt">{EUR(a.summe_gesamt)}</td></tr>
          {ustJeSatz.map(z => (
            <tr key={z.ust_satz} data-testid="sv-abst-ust-satz">
              <td className="pr-6 text-gray-600">USt je Satz: {ustSatzAnzeige(z.ust_satz)} %</td>
              <td className="text-right tabular-nums">
                USt {EUR(z.ust)} <span className="text-xs text-gray-500">(netto {EUR(z.netto)}, brutto {EUR(z.brutto)})</span>
              </td>
            </tr>
          ))}
          {ustOffen !== 0 && (
            <tr>
              <td className="pr-6 text-gray-600">USt entsteht noch bei Zahlung</td>
              <td className="text-right tabular-nums" data-testid="sv-abst-ust-offen">{EUR(a.ust_offen_ist)}</td>
            </tr>
          )}
          {ustVersteuert !== 0 && (
            <tr>
              <td className="pr-6 text-gray-600">USt bereits versteuert</td>
              <td className="text-right tabular-nums" data-testid="sv-abst-ust-versteuert">{EUR(a.summe_ust_bereits_versteuert)}</td>
            </tr>
          )}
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
