import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { vorsteuerAusgleichApi } from '../../api/vorsteuerAusgleich'
import type {
  AusgleichBuchung, AusgleichPosition, AusgleichVorschau, VorsteuerAusgleich, VorsteuerAusgleichListe,
} from '../../api/vorsteuerAusgleich'
import { apiFehler } from '../../api/fehler'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { formatQuote } from '../rechnungen/vorsteuerHilfen'
import { datumDe, formatEuro } from './ustVoranmeldungHilfen'
import {
  AUSGLEICH_FORMEL, AUSGLEICH_STATUS_LABEL, AUSGLEICH_STORNO_HINWEIS, AUSGLEICH_VERALTET_TEXT, NULLAUSGLEICH_TEXT,
  VERBUCHEN_VORANMELDUNG_HINWEIS, VST_QUERY, bewegungLabel, buchungKontenText, buchungsBuendel, buendelText, formatDifferenz,
  istNullausgleich,
} from './vorsteuerAufteilungHilfen'
import { Erfolg, HindernisBox, HinweisBox, Info, inputCls, labelCls, statusVon, th, thR, vonAm } from './VorsteuerAufteilungBausteine'

// ---------------------------------------------------------------------------
// Abfragen
// ---------------------------------------------------------------------------

function useAusgleichVorschau(objektId: string, jahr: number, enabled: boolean, immerNeu = false) {
  return useQuery({
    queryKey: [VST_QUERY, 'ausgleich-vorschau', objektId, jahr],
    queryFn: () => vorsteuerAusgleichApi.vorschau({ objekt: objektId, jahr }),
    enabled,
    retry: false,
    staleTime: 0,
    ...(immerNeu ? { refetchOnMount: 'always' as const } : {}),
  })
}

// ---------------------------------------------------------------------------
// Positionen (Nebenbuch) — sortier- und scrollbar
// ---------------------------------------------------------------------------

type SortSchluessel = 'rechnung' | 'bewegung' | 'konto' | 'differenz'
type PositionAnzeige = AusgleichPosition & { id?: string; kontoname?: string }

function sortiere(positionen: PositionAnzeige[], schluessel: SortSchluessel, aufsteigend: boolean): PositionAnzeige[] {
  const wert = (p: PositionAnzeige): string | number => {
    if (schluessel === 'rechnung') return p.rechnungsnummer
    if (schluessel === 'bewegung') return p.bewegung
    if (schluessel === 'konto') return p.kontonummer
    return Number(p.differenz)
  }
  const richtung = aufsteigend ? 1 : -1
  return [...positionen].sort((a, b) => {
    const x = wert(a)
    const y = wert(b)
    if (typeof x === 'number' && typeof y === 'number') return (x - y) * richtung
    return String(x).localeCompare(String(y), 'de', { numeric: true }) * richtung
  })
}

interface Summen { gebucht: string; soll: string; differenz: string }

export function PositionenTabelle({ positionen, summen }: { positionen: PositionAnzeige[]; summen: Summen }) {
  const [sort, setSort] = useState<{ schluessel: SortSchluessel; aufsteigend: boolean }>({ schluessel: 'rechnung', aufsteigend: true })
  const zeilen = sortiere(positionen, sort.schluessel, sort.aufsteigend)

  function kopf(schluessel: SortSchluessel, text: string, rechts = false) {
    const aktiv = sort.schluessel === schluessel
    return (
      <th
        className={rechts ? thR : th} aria-sort={aktiv ? (sort.aufsteigend ? 'ascending' : 'descending') : 'none'}
      >
        <button
          type="button" className="font-medium hover:underline"
          onClick={() => setSort(s => ({ schluessel, aufsteigend: s.schluessel === schluessel ? !s.aufsteigend : true }))}
        >
          {text}{aktiv ? (sort.aufsteigend ? ' ▲' : ' ▼') : ''}
        </button>
      </th>
    )
  }

  if (positionen.length === 0) return <p className="text-xs text-gray-500">Keine Positionen.</p>
  return (
    <div className="border rounded overflow-auto max-h-96" data-testid="vst-positionen">
      <table className="w-full text-xs" aria-label="Positionen des Jahresausgleichs">
        <thead className="bg-gray-50 sticky top-0">
          <tr>
            {kopf('rechnung', 'Rechnung')}
            {kopf('bewegung', 'Bewegung')}
            {kopf('konto', 'Aufwandskonto')}
            <th className={thR}>Satz</th>
            <th className={thR}>Quote Ursprung</th>
            <th className={thR}>Endquote</th>
            <th className={thR}>USt-Basis</th>
            <th className={thR}>Vorsteuer gebucht (Ist)</th>
            <th className={thR}>Vorsteuer Soll</th>
            {kopf('differenz', 'Differenz', true)}
          </tr>
        </thead>
        <tbody>
          {zeilen.map(p => (
            <tr key={p.id ?? `${p.rechnung_id}-${p.position_index}-${p.bewegung}`} className="border-t" data-testid="vst-position">
              <td className="px-2 py-1 whitespace-nowrap">{p.rechnungsnummer}<span className="text-gray-400"> · Pos. {p.position_index + 1}</span></td>
              <td className="px-2 py-1">{bewegungLabel(p.bewegung)}</td>
              <td className="px-2 py-1 whitespace-nowrap" title={p.kontoname || undefined}>{p.kontonummer}</td>
              <td className="px-2 py-1 text-right tabular-nums">{formatQuote(p.ust_satz)}</td>
              <td className="px-2 py-1 text-right tabular-nums">{formatQuote(p.quote_snapshot)}</td>
              <td className="px-2 py-1 text-right tabular-nums">{formatQuote(p.quote_endgueltig)}</td>
              <td className="px-2 py-1 text-right tabular-nums">{formatEuro(p.basis_ust)}</td>
              <td className="px-2 py-1 text-right tabular-nums">{formatEuro(p.vst_gebucht)}</td>
              <td className="px-2 py-1 text-right tabular-nums">{formatEuro(p.vst_soll)}</td>
              <td className="px-2 py-1 text-right tabular-nums font-medium">{formatDifferenz(p.differenz)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot className="bg-gray-50 sticky bottom-0 font-semibold">
          <tr className="border-t" data-testid="vst-positionen-summe">
            <td className="px-2 py-1" colSpan={7}>Summe</td>
            <td className="px-2 py-1 text-right tabular-nums">{formatEuro(summen.gebucht)}</td>
            <td className="px-2 py-1 text-right tabular-nums">{formatEuro(summen.soll)}</td>
            <td className="px-2 py-1 text-right tabular-nums">{formatDifferenz(summen.differenz)}</td>
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

function BuendelTabelle({ buendel }: { buendel: AusgleichVorschau['buendel'] }) {
  if (buendel.length === 0) return <p className="text-xs text-gray-500">Keine Bündel.</p>
  return (
    <div className="border rounded overflow-x-auto">
      <table className="w-full text-xs" aria-label="Bündel nach Aufwandskonto und Steuersatz">
        <thead className="bg-gray-50">
          <tr>
            <th className={th}>Aufwandskonto</th>
            <th className={thR}>Steuersatz</th>
            <th className={thR}>Positionen</th>
            <th className={thR}>Differenz</th>
            <th className={th}>Buchung</th>
          </tr>
        </thead>
        <tbody>
          {buendel.map(b => (
            <tr key={`${b.kontonummer}-${b.ust_satz}`} className="border-t" data-testid="vst-buendel" data-richtung={b.richtung ?? 'keine'}>
              <td className="px-2 py-1">{b.kontonummer}</td>
              <td className="px-2 py-1 text-right tabular-nums">{formatQuote(b.ust_satz)}</td>
              <td className="px-2 py-1 text-right tabular-nums">{b.anzahl_positionen}</td>
              <td className="px-2 py-1 text-right tabular-nums font-medium">{formatDifferenz(b.differenz)}</td>
              <td className="px-2 py-1" data-testid="vst-buendel-buchung">{buendelText(b)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Kennzahlen({ v }: { v: Pick<AusgleichVorschau, 'endquote' | 'endquote_simuliert' | 'schluessel_quote' | 'anzahl_rechnungen' | 'positionen' | 'summe_vst_gebucht' | 'summe_vst_soll' | 'summe_differenz'> }) {
  return (
    <dl className="grid grid-cols-2 md:grid-cols-5 gap-x-6 gap-y-2 text-sm">
      <div>
        <dt className="text-xs text-gray-500">Endquote (endgültiger Schlüssel)</dt>
        <dd className="font-semibold tabular-nums" data-testid="vst-ausgleich-endquote">
          {v.endquote == null ? 'kein endgültiger Schlüssel' : formatQuote(v.endquote)}
          {v.endquote_simuliert && <span className="ml-1 text-xs font-normal text-amber-700">(simuliert)</span>}
        </dd>
      </div>
      <div>
        <dt className="text-xs text-gray-500">Rechnungen / Positionen</dt>
        <dd className="tabular-nums">{v.anzahl_rechnungen} / {v.positionen.length}</dd>
      </div>
      <div>
        <dt className="text-xs text-gray-500">Vorsteuer gebucht (Ist)</dt>
        <dd className="tabular-nums" data-testid="vst-summe-gebucht">{formatEuro(v.summe_vst_gebucht)}</dd>
      </div>
      <div>
        <dt className="text-xs text-gray-500">Vorsteuer nach Endquote (Soll)</dt>
        <dd className="tabular-nums" data-testid="vst-summe-soll">{formatEuro(v.summe_vst_soll)}</dd>
      </div>
      <div>
        <dt className="text-xs text-gray-500">Differenz (Berichtigung 1576)</dt>
        <dd className="font-semibold tabular-nums" data-testid="vst-summe-differenz">{formatDifferenz(v.summe_differenz)}</dd>
      </div>
    </dl>
  )
}

// ---------------------------------------------------------------------------
// Vorschau
// ---------------------------------------------------------------------------

function VorschauAnzeige({ v }: { v: AusgleichVorschau }) {
  return (
    <div className="space-y-3" data-testid="vst-ausgleich-vorschau">
      <Kennzahlen v={v} />
      <p className="text-xs text-gray-500">{AUSGLEICH_FORMEL}</p>
      <HindernisBox titel="Verbuchen nicht möglich" hindernisse={v.hindernisse} testid="vst-ausgleich-hindernisse" />
      {istNullausgleich(v) && (
        <p className="text-sm text-blue-900 bg-blue-50 border border-blue-200 rounded px-3 py-2" data-testid="vst-nullausgleich">{NULLAUSGLEICH_TEXT}</p>
      )}
      <HinweisBox titel="Hinweise" hinweise={v.hinweise} testid="vst-ausgleich-hinweise" />
      {v.vorjahr_ausgleiche.length > 0 && (
        <p className="text-xs text-gray-600" data-testid="vst-vorjahr-ausgleiche">
          Nachläufer aus Vorjahren (Skonto) werden mit der Endquote des jeweiligen Vorjahres-Ausgleichs gerechnet:{' '}
          {v.vorjahr_ausgleiche.map(a => `${a.jahr}: ${formatQuote(a.quote_endgueltig)}`).join('; ')}.
        </p>
      )}
      <section className="space-y-1">
        <h4 className="text-xs font-semibold text-gray-700">Bündel (Aufwandskonto × Steuersatz)</h4>
        <BuendelTabelle buendel={v.buendel} />
      </section>
      <section className="space-y-1">
        <h4 className="text-xs font-semibold text-gray-700">Positionen je Rechnung und Bewegung</h4>
        <PositionenTabelle
          positionen={v.positionen}
          summen={{ gebucht: v.summe_vst_gebucht, soll: v.summe_vst_soll, differenz: v.summe_differenz }}
        />
      </section>
      <p className="text-xs text-gray-400 break-all" data-testid="vst-ausgleich-hash">Vorschau-Hash: <span className="font-mono">{v.vorschau_hash}</span></p>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Verbuchen
// ---------------------------------------------------------------------------

function VerbuchenDialog({
  objektId, jahr, onClose, onVerbucht, onKonflikt,
}: {
  objektId: string; jahr: number; onClose: () => void
  onVerbucht: (a: VorsteuerAusgleich) => void; onKonflikt: (text: string) => void
}) {
  const qc = useQueryClient()
  const q = useAusgleichVorschau(objektId, jahr, true, true)
  const [geprueft, setGeprueft] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)

  const mut = useMutation({
    mutationFn: (hash: string) => vorsteuerAusgleichApi.verbuchen({ objekt: objektId, jahr, vorschau_hash: hash }),
    onSuccess: a => { qc.invalidateQueries({ queryKey: [VST_QUERY] }); onVerbucht(a) },
    onError: (e: unknown) => {
      setGeprueft(false)
      const text = apiFehler(e, 'Der Jahresausgleich konnte nicht verbucht werden.')
      if (statusVon(e) === 409) {
        // Zustandskonflikt (veraltete Vorschau, bereits verbucht): nie blind erneut senden — alles neu laden.
        qc.invalidateQueries({ queryKey: [VST_QUERY] })
        onKonflikt(/veraltet/i.test(text) ? AUSGLEICH_VERALTET_TEXT : `${text}\nDie Daten wurden neu geladen.`)
      } else {
        // 400 (Hindernis, E5-/Zeitraumsperre): Klartext des Backends unverändert (enthält den Weg über die Voranmeldung).
        setFehler(text)
      }
    },
  })

  const v = q.data
  const kannSenden = !!v && v.verbuchbar && geprueft && !q.isFetching && !mut.isPending
  const buchungen = v ? buchungsBuendel(v) : []

  return (
    <DialogRahmen
      titel="Jahresausgleich verbuchen"
      onClose={onClose}
      breit
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button disabled={!kannSenden} onClick={() => { setFehler(null); mut.mutate(v!.vorschau_hash) }}>
            {mut.isPending ? 'Verbuche…' : 'Verbindlich verbuchen'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700">Vorsteuer-Jahresausgleich <span className="font-semibold">{jahr}</span></p>
      {q.isLoading && <p className="text-sm text-gray-500">Lade Vorschau…</p>}
      {q.isError && <FehlerText text={apiFehler(q.error, 'Die Vorschau konnte nicht geladen werden.')} />}
      {v && (
        <>
          {q.isFetching && <p className="text-xs text-gray-500">Aktualisiere Vorschau…</p>}
          <section className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 space-y-1" data-testid="vst-verbuchen-zusammenfassung">
            <p className="font-medium">
              Endquote {formatQuote(v.endquote)} · {v.anzahl_rechnungen} Rechnung(en) · Differenz {formatDifferenz(v.summe_differenz)}
            </p>
            {istNullausgleich(v) ? (
              <p data-testid="vst-verbuchen-null">{NULLAUSGLEICH_TEXT}</p>
            ) : (
              <>
                <p>Gebucht wird zum 31.12.{jahr} (je Bündel eine Buchung, Berichtigung der Vorsteuer):</p>
                <ul className="list-disc ml-5 text-xs space-y-0.5" data-testid="vst-verbuchen-buchungen">
                  {buchungen.map(b => <li key={`${b.kontonummer}-${b.ust_satz}`}>{buendelText(b)} (Steuersatz {formatQuote(b.ust_satz)})</li>)}
                </ul>
              </>
            )}
            <p data-testid="vst-verbuchen-voranmeldung-hinweis">{VERBUCHEN_VORANMELDUNG_HINWEIS}</p>
          </section>
          <HindernisBox titel="Verbuchen nicht möglich" hindernisse={v.hindernisse} testid="vst-verbuchen-hindernisse" />
          <HinweisBox titel="Hinweise" hinweise={v.hinweise} testid="vst-verbuchen-hinweise" />
          <label className="flex items-center gap-2 text-sm font-medium text-gray-800">
            <input type="checkbox" checked={geprueft} disabled={!v.verbuchbar} onChange={e => setGeprueft(e.target.checked)} />
            Ich habe die Vorschau geprüft
          </label>
        </>
      )}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Storno
// ---------------------------------------------------------------------------

function AusgleichStornoDialog({ ausgleich, onClose, onErfolg }: {
  ausgleich: VorsteuerAusgleichListe; onClose: () => void; onErfolg: (a: VorsteuerAusgleich) => void
}) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const mut = useMutation({
    mutationFn: () => vorsteuerAusgleichApi.stornieren(ausgleich.id, grund.trim()),
    onSuccess: a => { qc.invalidateQueries({ queryKey: [VST_QUERY] }); onErfolg(a) },
    onError: (e: unknown) => {
      setFehler(apiFehler(e, 'Der Jahresausgleich konnte nicht storniert werden.'))
      if (statusVon(e) === 409) qc.invalidateQueries({ queryKey: [VST_QUERY] })
    },
  })
  return (
    <DialogRahmen
      titel="Ausgleich stornieren"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button variant="danger" disabled={grund.trim().length === 0 || mut.isPending} onClick={() => { setFehler(null); mut.mutate() }}>
            {mut.isPending ? 'Storniere…' : 'Ausgleich stornieren'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700">
        Jahresausgleich <span className="font-semibold">{ausgleich.jahr}</span>, Beleg {ausgleich.belegnr || '—'}, Differenz {formatDifferenz(ausgleich.summe_differenz)}
      </p>
      <p className="text-xs text-gray-500" data-testid="vst-ausgleich-storno-hinweis">{AUSGLEICH_STORNO_HINWEIS}</p>
      <div>
        <label htmlFor="vst-ausgleich-storno-grund" className={labelCls}>Begründung (Pflichtfeld)</label>
        <textarea id="vst-ausgleich-storno-grund" rows={3} className={`${inputCls} w-full`} value={grund} onChange={e => setGrund(e.target.value)} />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Verbuchter Ausgleich (Detail)
// ---------------------------------------------------------------------------

function BuchungenTabelle({ buchungen }: { buchungen: AusgleichBuchung[] }) {
  return (
    <div className="border rounded overflow-x-auto">
      <table className="w-full text-xs" aria-label="Buchungen des Jahresausgleichs">
        <thead className="bg-gray-50">
          <tr>
            <th className={th}>Belegnr.</th>
            <th className={th}>Datum</th>
            <th className={th}>Konten</th>
            <th className={thR}>Betrag</th>
            <th className={th}>Buchungstext</th>
          </tr>
        </thead>
        <tbody>
          {buchungen.map(b => (
            <tr key={b.id} className="border-t" data-testid="vst-buchung" data-storno={b.ist_storno ? 'ja' : undefined}>
              <td className="px-2 py-1 whitespace-nowrap">{b.belegnr}</td>
              <td className="px-2 py-1 whitespace-nowrap">{datumDe(b.buchungsdatum)}</td>
              <td className="px-2 py-1" title={`${b.soll_konto_name} / ${b.haben_konto_name}`}>
                {buchungKontenText(b)}
                {b.ist_storno && <span className="ml-1 text-red-700">(Gegenbuchung)</span>}
              </td>
              <td className="px-2 py-1 text-right tabular-nums">{formatEuro(b.betrag)}</td>
              <td className="px-2 py-1">{b.buchungstext}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function AusgleichDetail({ a }: { a: VorsteuerAusgleich }) {
  const keineBuchung = a.buchungen.length === 0
  return (
    <div className="space-y-3" data-testid="vst-ausgleich-detail">
      <Kennzahlen
        v={{
          endquote: a.quote_endgueltig, endquote_simuliert: false, schluessel_quote: a.quote_endgueltig,
          anzahl_rechnungen: a.anzahl_rechnungen, positionen: a.positionen,
          summe_vst_gebucht: a.summe_vst_gebucht, summe_vst_soll: a.summe_vst_soll, summe_differenz: a.summe_differenz,
        }}
      />
      {keineBuchung && a.status === 'verbucht' && (
        <p className="text-sm text-blue-900 bg-blue-50 border border-blue-200 rounded px-3 py-2" data-testid="vst-nullausgleich">{NULLAUSGLEICH_TEXT}</p>
      )}
      {a.ergebnis.buendel && a.ergebnis.buendel.length > 0 && (
        <section className="space-y-1">
          <h4 className="text-xs font-semibold text-gray-700">Bündel (Stand beim Verbuchen)</h4>
          <BuendelTabelle buendel={a.ergebnis.buendel} />
        </section>
      )}
      {!keineBuchung && (
        <section className="space-y-1">
          <h4 className="text-xs font-semibold text-gray-700">Buchungen</h4>
          <BuchungenTabelle buchungen={a.buchungen} />
        </section>
      )}
      <HinweisBox titel="Hinweise beim Verbuchen" hinweise={a.ergebnis.hinweise ?? []} testid="vst-detail-hinweise" />
      <section className="space-y-1">
        <h4 className="text-xs font-semibold text-gray-700">Positionen (Nebenbuch)</h4>
        <PositionenTabelle
          positionen={a.positionen}
          summen={{ gebucht: a.summe_vst_gebucht, soll: a.summe_vst_soll, differenz: a.summe_differenz }}
        />
      </section>
    </div>
  )
}

function AktiverAusgleich({ eintrag, onStorno }: { eintrag: VorsteuerAusgleichListe; onStorno: () => void }) {
  const detailQ = useQuery({
    queryKey: [VST_QUERY, 'ausgleich-detail', eintrag.id],
    queryFn: () => vorsteuerAusgleichApi.detail(eintrag.id),
    retry: false,
  })
  return (
    <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="vst-ausgleich-aktiv">
      <div className="flex flex-wrap items-start gap-x-6 gap-y-1">
        <div>
          <div className="font-semibold text-gray-900">Jahresausgleich {eintrag.jahr} verbucht</div>
          <div className="text-xs text-gray-500">
            Beleg {eintrag.belegnr || '—'} · verbucht {vonAm(eintrag.erstellt_von_name, eintrag.erstellt_am)}
          </div>
        </div>
        <Badge value="verbucht" label={AUSGLEICH_STATUS_LABEL.verbucht} />
        <Button className="ml-auto" size="sm" variant="danger" onClick={onStorno}>Ausgleich stornieren</Button>
      </div>
      {detailQ.isLoading && <p className="text-sm text-gray-500">Lade Details…</p>}
      {detailQ.isError && <FehlerText text={apiFehler(detailQ.error, 'Der Jahresausgleich konnte nicht geladen werden.')} />}
      {detailQ.data && <AusgleichDetail a={detailQ.data} />}
    </section>
  )
}

// ---------------------------------------------------------------------------
// Historie
// ---------------------------------------------------------------------------

function Historie({ liste }: { liste: VorsteuerAusgleichListe[] }) {
  const [offen, setOffen] = useState(false)
  const nach = (id: string) => liste.find(a => a.id === id)
  return (
    <section data-testid="vst-ausgleich-historie">
      <button
        type="button" className="text-sm font-semibold text-gray-800 flex items-center gap-1" aria-expanded={offen}
        onClick={() => setOffen(o => !o)}
      >
        <span aria-hidden>{offen ? '▾' : '▸'}</span> Historie ({liste.length})
      </button>
      {offen && (liste.length === 0 ? (
        <p className="text-xs text-gray-500 mt-1">Noch kein Ausgleich verbucht.</p>
      ) : (
        <div className="border rounded overflow-x-auto mt-2 bg-white">
          <table className="w-full text-xs" aria-label="Historie der Jahresausgleiche">
            <thead className="bg-gray-50">
              <tr>
                <th className={th}>Beleg</th>
                <th className={th}>Status</th>
                <th className={thR}>Endquote</th>
                <th className={thR}>Differenz</th>
                <th className={th}>Verbucht</th>
                <th className={th}>Storno / Beziehung</th>
              </tr>
            </thead>
            <tbody>
              {liste.map(a => {
                const vorgaenger = a.ersetzt_id ? nach(a.ersetzt_id) : undefined
                const nachfolger = liste.find(x => x.ersetzt_id === a.id)
                return (
                  <tr key={a.id} className="border-t align-top" data-testid="vst-ausgleich-historie-zeile" data-status={a.status}>
                    <td className="px-2 py-1 whitespace-nowrap">{a.belegnr || '—'}</td>
                    <td className="px-2 py-1"><Badge value={a.status} label={AUSGLEICH_STATUS_LABEL[a.status]} /></td>
                    <td className="px-2 py-1 text-right tabular-nums">{formatQuote(a.quote_endgueltig)}</td>
                    <td className="px-2 py-1 text-right tabular-nums">{formatDifferenz(a.summe_differenz)}</td>
                    <td className="px-2 py-1">{vonAm(a.erstellt_von_name, a.erstellt_am)}</td>
                    <td className="px-2 py-1">
                      {a.status === 'storniert' && (
                        <span className="block text-red-700" data-testid="vst-ausgleich-historie-storno">
                          Storniert {vonAm(a.storniert_von_name, a.storniert_am)}: {a.storno_grund}
                        </span>
                      )}
                      {a.ersetzt_id && (
                        <span className="block text-gray-600" data-testid="vst-ausgleich-ersetzt">
                          ersetzt den stornierten Ausgleich {vorgaenger ? vorgaenger.belegnr || datumDe(vorgaenger.erstellt_am) : ''}
                        </span>
                      )}
                      {nachfolger && (
                        <span className="block text-gray-600">ersetzt durch Ausgleich {nachfolger.belegnr || datumDe(nachfolger.erstellt_am)}</span>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ))}
    </section>
  )
}

// ---------------------------------------------------------------------------
// Abschnitt
// ---------------------------------------------------------------------------

export function AusgleichBereich({ objektId, jahr }: { objektId: string; jahr: number }) {
  const listeQ = useQuery({
    queryKey: [VST_QUERY, 'ausgleich-liste', objektId, jahr],
    queryFn: () => vorsteuerAusgleichApi.liste({ objekt: objektId, jahr }),
    retry: false,
  })
  const liste = listeQ.data ?? []
  const aktiv = liste.find(a => a.status === 'verbucht')
  // Ohne verbuchten Ausgleich: Vorschau (mit verbuchtem Ausgleich wäre „bereits verbucht“ nur ein Hindernis).
  const vorschauQ = useAusgleichVorschau(objektId, jahr, !!listeQ.data && !aktiv)
  const [verbuchenOffen, setVerbuchenOffen] = useState(false)
  const [storno, setStorno] = useState<VorsteuerAusgleichListe | null>(null)
  const [ergebnis, setErgebnis] = useState<VorsteuerAusgleich | null>(null)
  const [meldung, setMeldung] = useState<string | null>(null)
  const [info, setInfo] = useState<string | null>(null)
  const v = vorschauQ.data

  return (
    <div className="space-y-4" data-testid="vst-ausgleich-bereich">
      <p className="text-sm text-gray-600">
        Der Jahresausgleich gleicht die mit der vorläufigen Quote abgezogene Vorsteuer auf die endgültige Quote aus (Berichtigung
        1576 ↔ Aufwandskonto zum 31.12.). Voraussetzung: Das Jahr ist abgelaufen und ein endgültiger Schlüssel ist festgestellt.
      </p>

      {info && <Info testid="vst-ausgleich-info">{info}</Info>}
      {meldung && <Erfolg testid="vst-ausgleich-meldung">{meldung}</Erfolg>}
      {ergebnis && (
        <section className="border border-green-200 bg-green-50 rounded px-3 py-2 text-sm text-green-900 space-y-1" data-testid="vst-ausgleich-ergebnis">
          <p className="font-semibold">
            Jahresausgleich {ergebnis.jahr} verbucht (Beleg {ergebnis.belegnr || '—'}), Differenz {formatDifferenz(ergebnis.summe_differenz)}.
          </p>
          {ergebnis.buchungen.length === 0 ? (
            <p>{NULLAUSGLEICH_TEXT}</p>
          ) : (
            <ul className="list-disc ml-5 text-xs space-y-0.5">
              {ergebnis.buchungen.map(b => (
                <li key={b.id}>{b.belegnr}: {buchungKontenText(b)} · {formatEuro(b.betrag)} · {datumDe(b.buchungsdatum)}</li>
              ))}
            </ul>
          )}
        </section>
      )}

      {listeQ.isLoading && <p className="text-sm text-gray-500">Lade Jahresausgleiche…</p>}
      {listeQ.isError && <FehlerText text={apiFehler(listeQ.error, 'Die Jahresausgleiche konnten nicht geladen werden.')} />}

      {aktiv && <AktiverAusgleich eintrag={aktiv} onStorno={() => { setMeldung(null); setStorno(aktiv) }} />}

      {listeQ.data && !aktiv && (
        <section className="bg-white border rounded-lg p-4 space-y-3" data-testid="vst-ausgleich-vorschau-bereich">
          <div className="flex items-center gap-2">
            <h3 className="text-sm font-semibold text-gray-800">Vorschau Jahresausgleich {jahr}</h3>
            <Button className="ml-auto" size="sm" variant="secondary" onClick={() => void vorschauQ.refetch()} disabled={vorschauQ.isFetching}>
              Vorschau aktualisieren
            </Button>
            <Button size="sm" disabled={!v?.verbuchbar} onClick={() => { setMeldung(null); setErgebnis(null); setInfo(null); setVerbuchenOffen(true) }}>
              Jahresausgleich verbuchen
            </Button>
          </div>
          {vorschauQ.isLoading && <p className="text-sm text-gray-500">Lade Vorschau…</p>}
          {vorschauQ.isError && <FehlerText text={apiFehler(vorschauQ.error, 'Die Vorschau konnte nicht geladen werden.')} />}
          {v && <VorschauAnzeige v={v} />}
        </section>
      )}

      {listeQ.data && <Historie liste={liste} />}

      {verbuchenOffen && (
        <VerbuchenDialog
          objektId={objektId} jahr={jahr}
          onClose={() => setVerbuchenOffen(false)}
          onVerbucht={a => { setVerbuchenOffen(false); setInfo(null); setErgebnis(a) }}
          onKonflikt={text => { setVerbuchenOffen(false); setErgebnis(null); setInfo(text) }}
        />
      )}
      {storno && (
        <AusgleichStornoDialog
          ausgleich={storno} onClose={() => setStorno(null)}
          onErfolg={() => { setStorno(null); setErgebnis(null); setMeldung(`Jahresausgleich ${storno.jahr} storniert. Die Gegenbuchungen wurden zum 31.12.${storno.jahr} gebucht.`) }}
        />
      )}
    </div>
  )
}
