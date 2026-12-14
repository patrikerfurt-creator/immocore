import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { ustFinanzamtZahlungApi, ustVoranmeldungApi } from '../../api/ustVoranmeldung'
import type {
  UStAuswertung, UStFinanzamtZahlung, UStJ2Zeile, UStVorschau, UStVoranmeldung, UStZeile, UStZeitraumArt,
} from '../../api/ustVoranmeldung'
import { apiFehler } from '../../api/fehler'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { useObjektStore } from '../../stores/objekt'
import {
  BERICHTIGEN_ALTERNATIVE, J2_BLOCK_TITEL, MONATSNAMEN, NICHT_WEG_TEXT, SPERR_HINWEIS,
  VA_STATUS_LABEL, VERBUCHEN_BUCHUNGSSATZ, VERBUCHEN_SPERR_TEXT,
  VORSCHAU_VERALTET_TEXT, ZAHLLAST_FORMEL, ZAHLUNG_ART_LABEL,
  ZAHLUNG_STATUS_LABEL, abstimmungKlassen, abstimmungStatusLabel, berechneZeitraum, datumDe, ersetzbareVoranmeldung, formatEuro,
  istHinweisAbstimmung, istMietobjektOderUnbekannt, offenerBetragText, ohneVorzeichen, vorigerMonat, zahllastArt, zahlungenZumZeitraum,
  vorsteuerBuchungssatz, zeitraumLabel,
} from './ustVoranmeldungHilfen'

/** Präfix aller Abfragen der Seite (Invalidierung nach Verbuchen/Storno/Berichtigung). */
export const UST_QUERY = 'ust-voranmeldung'

const inputCls = 'text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
const labelCls = 'block text-xs font-medium text-gray-600 mb-1'
const th = 'text-left px-3 py-2 text-gray-600 font-medium whitespace-nowrap'
const thR = 'text-right px-3 py-2 text-gray-600 font-medium whitespace-nowrap'

const PRINT_CSS = `@media print {
  aside, .ust-no-print { display: none !important; }
  .h-screen { height: auto !important; }
  .overflow-hidden, .overflow-auto { overflow: visible !important; }
}`

function statusVon(e: unknown): number | undefined {
  return (e as AxiosError | undefined)?.response?.status
}

// ---------------------------------------------------------------------------
// Auswertung (Anzeige; auch für den Snapshot einer verbuchten Voranmeldung)
// ---------------------------------------------------------------------------

function ZeileTr({ z }: { z: UStZeile }) {
  const davon = z.art === 'davon'
  const info = z.art === 'info'
  const beitrag = z.art === 'beitrag'
  // Hinweiszeilen tragen den Betrag nur als exakte Summe; Kennzahlen: volle Euro, exakter Wert als Tooltip.
  const bmg = z.bemessungsgrundlage ?? (info ? z.bemessungsgrundlage_exakt : null)
  return (
    <tr
      className={`border-t align-top ${beitrag ? 'font-semibold bg-gray-50' : ''} ${info ? 'text-gray-500 italic' : ''}`}
      data-testid={`ust-zeile-${z.art}`}
      data-kz={z.kz || undefined}
    >
      <td className="px-3 py-2 font-mono text-xs whitespace-nowrap">{davon ? '' : z.kz || '—'}</td>
      <td className={`px-3 py-2 ${davon ? 'pl-8 text-gray-600' : ''}`}>{z.bezeichnung}</td>
      <td
        className="px-3 py-2 text-right tabular-nums whitespace-nowrap"
        title={z.bemessungsgrundlage_exakt ? `exakt: ${formatEuro(z.bemessungsgrundlage_exakt)}` : undefined}
      >
        {formatEuro(bmg)}
      </td>
      <td className="px-3 py-2 text-right tabular-nums whitespace-nowrap">{formatEuro(z.steuer)}</td>
      <td className="px-3 py-2 text-xs text-gray-500">{z.quelle}</td>
    </tr>
  )
}

function J2Tabelle({ titel, zeilen, summe }: { titel: string; zeilen: UStJ2Zeile[]; summe: string }) {
  return (
    <div>
      <h4 className="text-xs font-semibold text-gray-700 mb-1">{titel}</h4>
      {zeilen.length === 0 ? (
        <p className="text-xs text-gray-500">Keine Einträge.</p>
      ) : (
        <table className="w-full text-xs">
          <thead className="bg-white/60">
            <tr>
              <th className="text-left px-2 py-1">Vertrag</th>
              <th className="text-left px-2 py-1">Mieter</th>
              <th className="text-left px-2 py-1">Art</th>
              <th className="text-right px-2 py-1">Satz</th>
              <th className="text-right px-2 py-1">Brutto</th>
              <th className="text-right px-2 py-1">rechnerische USt</th>
            </tr>
          </thead>
          <tbody>
            {zeilen.map((z, i) => (
              <tr key={`${z.mietvertrag_id}-${i}`} className="border-t border-purple-100">
                <td className="px-2 py-1">{z.vertragsnummer}</td>
                <td className="px-2 py-1">{z.mieter}</td>
                <td className="px-2 py-1">{z.art === 'guthaben' ? 'Guthaben' : 'Vorauszahlung künftige Sollstellung'}</td>
                <td className="px-2 py-1 text-right tabular-nums">{z.ust_satz} %</td>
                <td className="px-2 py-1 text-right tabular-nums">{formatEuro(z.brutto)}</td>
                <td className="px-2 py-1 text-right tabular-nums">{formatEuro(z.rechnerische_ust)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="border-t border-purple-200 font-semibold">
              <td colSpan={5} className="px-2 py-1 text-right">Summe</td>
              <td className="px-2 py-1 text-right tabular-nums">{formatEuro(summe)}</td>
            </tr>
          </tfoot>
        </table>
      )}
    </div>
  )
}

export function AuswertungAnzeige({ a }: { a: UStAuswertung }) {
  const [fragenOffen, setFragenOffen] = useState(false)
  return (
    <div className="space-y-4" data-testid="ust-auswertung">
      <p className="text-sm text-gray-700">
        Zeitraum <span className="font-semibold">{zeitraumLabel(a.von, a.bis)}</span> ({datumDe(a.von)} – {datumDe(a.bis)})
        {a.objekte.length > 0 && <> · {a.objekte.map(o => `${o.objektnummer} ${o.bezeichnung}`).join(', ')}</>}
      </p>

      {a.warnungen.length > 0 && (
        <div className="bg-amber-50 border border-amber-300 rounded px-4 py-3 text-sm text-amber-900" data-testid="ust-warnungen">
          <h3 className="font-semibold mb-1">Warnungen</h3>
          <ul className="list-disc ml-5 space-y-0.5">
            {a.warnungen.map(w => <li key={w}>{w}</li>)}
          </ul>
        </div>
      )}

      <div className="border rounded-lg bg-white overflow-x-auto">
        <table className="w-full text-sm" aria-label="Kennzahlen">
          <thead className="bg-gray-50 border-b">
            <tr>
              <th className={th}>Kz</th>
              <th className={th}>Bezeichnung</th>
              <th className={thR}>Bemessungsgrundlage</th>
              <th className={thR}>Steuer</th>
              <th className={th}>Quelle</th>
            </tr>
          </thead>
          <tbody>
            {a.zeilen.map((z, i) => <ZeileTr key={`${z.kz}-${z.art}-${i}`} z={z} />)}
          </tbody>
        </table>
      </div>

      <section data-testid="ust-abstimmungen" className="space-y-2">
        <h3 className="text-sm font-semibold text-gray-800">Abstimmungen</h3>
        {a.abstimmungen.map(ab => (
          <div
            key={`${ab.nummer}-${ab.kennung}`}
            className={`border rounded px-3 py-2 text-sm ${abstimmungKlassen(ab.status, ab.text)}`}
            data-testid={`ust-abstimmung-${ab.nummer}`}
            data-kennung={ab.kennung}
            data-status={ab.status}
            data-hinweis={istHinweisAbstimmung(ab) ? 'ja' : undefined}
          >
            <div className="flex items-baseline gap-2">
              <span className="font-semibold">{ab.kennung} {ab.titel}</span>
              <span className="text-xs uppercase tracking-wide">{abstimmungStatusLabel(ab)}</span>
              {ab.betrag != null && <span className="ml-auto tabular-nums text-xs">{formatEuro(ab.betrag)}</span>}
            </div>
            <p className="text-xs mt-0.5">{ab.text}</p>
          </div>
        ))}
      </section>

      {a.nachmeldungen.length > 0 && (
        <section className="border border-amber-300 bg-amber-50 rounded px-3 py-2 text-sm text-amber-900" data-testid="ust-nachmeldungen">
          <h3 className="font-semibold mb-1">Nachmeldungen zu verbuchten Voranmeldungen</h3>
          <ul className="list-disc ml-5 text-xs space-y-0.5">
            {a.nachmeldungen.map((n, i) => (
              <li key={i}>{n.text}{n.betrag != null ? ` (${formatEuro(n.betrag)})` : ''}</li>
            ))}
          </ul>
        </section>
      )}

      {a.hinweise.length > 0 && (
        <section data-testid="ust-hinweise">
          <h3 className="text-sm font-semibold text-gray-800 mb-1">Hinweise</h3>
          <ul className="list-disc ml-5 text-xs text-gray-600 space-y-0.5">
            {a.hinweise.map(h => (
              <li key={h} className={h.startsWith('Abgabefrist') ? 'font-semibold text-gray-900' : ''}>{h}</li>
            ))}
          </ul>
        </section>
      )}

      <section className="border-2 border-dashed border-purple-300 bg-purple-50 rounded px-4 py-3 space-y-3" data-testid="ust-j2">
        <h3 className="text-sm font-semibold text-purple-900">{J2_BLOCK_TITEL}</h3>
        <p className="text-xs text-purple-900">
          Stichtag {datumDe(a.j2.stichtag)}. {a.j2.hinweis}
        </p>
        <J2Tabelle titel="Ist-Versteuerung" zeilen={a.j2.ist} summe={a.j2.summe_ust_ist} />
        <J2Tabelle titel="Soll-Versteuerung" zeilen={a.j2.soll} summe={a.j2.summe_ust_soll} />
      </section>

      <section data-testid="ust-offene-fragen">
        <button
          type="button"
          className="ust-no-print text-sm font-semibold text-gray-800 flex items-center gap-1 print:hidden"
          aria-expanded={fragenOffen}
          onClick={() => setFragenOffen(o => !o)}
        >
          <span aria-hidden>{fragenOffen ? '▾' : '▸'}</span> Offene Fragen an den Steuerberater ({a.offene_fragen.length})
        </button>
        {fragenOffen && (
          <ul className="list-disc ml-5 mt-2 text-xs text-gray-700 space-y-0.5">
            {a.offene_fragen.map(f => <li key={f}>{f}</li>)}
          </ul>
        )}
      </section>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Vorschau
// ---------------------------------------------------------------------------

export function VorschauAnzeige({ v, hindernisTitel = 'Verbuchen nicht möglich' }: { v: UStVorschau; hindernisTitel?: string }) {
  const art = zahllastArt(v.zahllast)
  return (
    <section className="space-y-2 border rounded px-3 py-2" data-testid="ust-vorschau">
      <h3 className="text-sm font-semibold text-gray-800">
        Vorschau {zeitraumLabel(v.auswertung.von, v.auswertung.bis)}
      </h3>
      <table className="text-sm">
        <tbody>
          <tr><td className="pr-6 text-gray-600">Umsatzsteuer (1776)</td><td className="text-right tabular-nums" data-testid="ust-vorschau-ust">{formatEuro(v.ust_betrag)}</td></tr>
          <tr><td className="pr-6 text-gray-600">Vorsteuer (1576)</td><td className="text-right tabular-nums" data-testid="ust-vorschau-vorsteuer">{formatEuro(v.vorsteuer_betrag)}</td></tr>
          <tr className="font-semibold">
            <td className="pr-6 text-gray-800">{art === 'Erstattung' ? 'Erstattung' : 'Zahllast'}</td>
            <td className="text-right tabular-nums" data-testid="ust-vorschau-zahllast">
              {formatEuro(art === 'Erstattung' ? ohneVorzeichen(v.zahllast) : v.zahllast)}
            </td>
          </tr>
        </tbody>
      </table>
      <p className="text-xs text-gray-500" data-testid="ust-vorschau-formel">{ZAHLLAST_FORMEL}</p>
      {v.hindernisse.length > 0 && (
        <div className="bg-red-50 border border-red-200 rounded px-3 py-2 text-sm text-red-800" data-testid="ust-hindernisse">
          <p className="font-semibold">{hindernisTitel}</p>
          <ul className="list-disc ml-5 text-xs space-y-0.5">
            {v.hindernisse.map(h => <li key={h}>{h}</li>)}
          </ul>
        </div>
      )}
      {v.hinweise.length > 0 && (
        <ul className="list-disc ml-5 text-xs text-gray-600 space-y-0.5" data-testid="ust-vorschau-hinweise">
          {v.hinweise.map(h => <li key={h}>{h}</li>)}
        </ul>
      )}
    </section>
  )
}

function vorschauKey(objektId: string, von: string, bis: string) {
  return [UST_QUERY, 'vorschau', objektId, von, bis] as const
}

function useVorschau(objektId: string, von: string, bis: string, immerNeu = false) {
  return useQuery({
    queryKey: vorschauKey(objektId, von, bis),
    queryFn: () => ustVoranmeldungApi.vorschau({ objekt: objektId, von, bis }),
    staleTime: 0,
    retry: false,
    ...(immerNeu ? { refetchOnMount: 'always' as const } : {}),
  })
}

// ---------------------------------------------------------------------------
// Verbuchen
// ---------------------------------------------------------------------------

export function VerbuchenDialog({
  objektId, von, bis, ersetzbarId, onClose, onVerbucht,
}: {
  objektId: string; von: string; bis: string; ersetzbarId: string | null
  onClose: () => void; onVerbucht: (va: UStVoranmeldung) => void
}) {
  const qc = useQueryClient()
  const q = useVorschau(objektId, von, bis, true)
  const [geprueft, setGeprueft] = useState(false)
  const [berichtigung, setBerichtigung] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)
  const [info, setInfo] = useState<string | null>(null)

  const mut = useMutation({
    mutationFn: (hash: string) => ustVoranmeldungApi.verbuchen({
      objekt: objektId, von, bis, vorschau_hash: hash, ...(berichtigung ? { berichtigung: true } : {}),
    }),
    onSuccess: va => { qc.invalidateQueries({ queryKey: [UST_QUERY] }); onVerbucht(va) },
    onError: (e: unknown) => {
      setGeprueft(false)
      if (statusVon(e) === 409) {
        // Zustandskonflikt (typisch: veralteter Hash): nie blind erneut senden, sondern Vorschau neu laden.
        const text = apiFehler(e, 'Die Voranmeldung konnte nicht verbucht werden.')
        setFehler(null)
        setInfo(/veraltet/i.test(text) ? VORSCHAU_VERALTET_TEXT : `${text}\nDie Vorschau wurde neu geladen.`)
        void q.refetch()
      } else {
        setInfo(null)
        setFehler(apiFehler(e, 'Die Voranmeldung konnte nicht verbucht werden.'))
      }
    },
  })

  const v = q.data
  const vsSatz = v ? vorsteuerBuchungssatz(v.vorsteuer_betrag) : null
  const kannSenden = !!v && v.verbuchbar && geprueft && !q.isFetching && !mut.isPending

  return (
    <DialogRahmen
      titel="Voranmeldung verbuchen"
      onClose={onClose}
      breit
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button disabled={!kannSenden} onClick={() => { setFehler(null); setInfo(null); mut.mutate(v!.vorschau_hash) }}>
            {mut.isPending ? 'Verbuche…' : 'Verbindlich verbuchen'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700">
        Zeitraum <span className="font-semibold">{zeitraumLabel(von, bis)}</span>
      </p>
      <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 space-y-1" data-testid="ust-verbuchen-hinweis">
        <p className="font-medium">{VERBUCHEN_BUCHUNGSSATZ}</p>
        {vsSatz && <p className="font-medium" data-testid="ust-verbuchen-vorsteuer-buchungssatz">{vsSatz}</p>}
        <p>{VERBUCHEN_SPERR_TEXT}</p>
      </div>

      {q.isLoading && <p className="text-sm text-gray-500">Lade Vorschau…</p>}
      {q.isError && <FehlerText text={apiFehler(q.error, 'Die Vorschau konnte nicht geladen werden.')} />}
      {v && (
        <>
          {q.isFetching && <p className="text-xs text-gray-500">Aktualisiere Vorschau…</p>}
          <VorschauAnzeige v={v} />
          {ersetzbarId && (
            <label className="flex items-center gap-2 text-sm text-gray-700">
              <input type="checkbox" checked={berichtigung} onChange={e => setBerichtigung(e.target.checked)} />
              Als berichtigte Anmeldung (Kz 10) kennzeichnen — ersetzt die stornierte Voranmeldung dieses Zeitraums
            </label>
          )}
          <label className="flex items-center gap-2 text-sm font-medium text-gray-800">
            <input
              type="checkbox" checked={geprueft} disabled={!v.verbuchbar}
              onChange={e => setGeprueft(e.target.checked)}
            />
            Ich habe die Vorschau geprüft
          </label>
        </>
      )}
      {info && (
        <p role="status" className="text-sm text-amber-800 bg-amber-50 border border-amber-300 rounded px-3 py-2 whitespace-pre-line" data-testid="ust-verbuchen-info">
          {info}
        </p>
      )}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Storno und Berichtigung einer Voranmeldung
// ---------------------------------------------------------------------------

export function VoranmeldungStornoDialog({ va, onClose }: { va: UStVoranmeldung; onClose: () => void }) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)
  const [hinweise, setHinweise] = useState<string[] | null>(null)

  const mut = useMutation({
    mutationFn: () => ustVoranmeldungApi.stornieren(va.id, grund.trim()),
    onSuccess: antwort => {
      qc.invalidateQueries({ queryKey: [UST_QUERY] })
      if (antwort.hinweise && antwort.hinweise.length > 0) setHinweise(antwort.hinweise)
      else onClose()
    },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Die Voranmeldung konnte nicht storniert werden.')),
  })

  if (hinweise) {
    return (
      <DialogRahmen titel="Voranmeldung storniert" onClose={onClose} footer={<Button onClick={onClose}>Schließen</Button>}>
        <p className="text-sm text-gray-700">Die Voranmeldung {zeitraumLabel(va.zeitraum_von, va.zeitraum_bis)} wurde storniert.</p>
        <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 space-y-1" data-testid="ust-storno-hinweise">
          {hinweise.map(h => <p key={h}>{h}</p>)}
        </div>
      </DialogRahmen>
    )
  }

  return (
    <DialogRahmen
      titel="Voranmeldung stornieren"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button variant="danger" disabled={grund.trim().length === 0 || mut.isPending} onClick={() => { setFehler(null); mut.mutate() }}>
            {mut.isPending ? 'Storniere…' : 'Voranmeldung stornieren'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700">
        Voranmeldung <span className="font-semibold">{zeitraumLabel(va.zeitraum_von, va.zeitraum_bis)}</span>, {zahllastArt(va.zahllast)}{' '}
        {formatEuro(ohneVorzeichen(va.zahllast))}
      </p>
      <p className="text-xs text-gray-500">
        Die Verrechnungsbuchungen werden gegengebucht (nichts wird gelöscht); der Zeitraum ist danach wieder offen.
      </p>
      <div>
        <label htmlFor="ust-storno-grund" className={labelCls}>Begründung (Pflichtfeld)</label>
        <textarea id="ust-storno-grund" rows={3} className={`${inputCls} w-full`} value={grund} onChange={e => setGrund(e.target.value)} />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

export function BerichtigenDialog({ va, onClose }: { va: UStVoranmeldung; onClose: () => void }) {
  const qc = useQueryClient()
  const q = useVorschau(va.objekt_id, va.zeitraum_von, va.zeitraum_bis, true)
  const [grund, setGrund] = useState('')
  const [geprueft, setGeprueft] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)
  const [info, setInfo] = useState<string | null>(null)

  const mut = useMutation({
    mutationFn: (hash: string) => ustVoranmeldungApi.berichtigen(va.id, grund.trim(), hash),
    onSuccess: () => { qc.invalidateQueries({ queryKey: [UST_QUERY] }); onClose() },
    onError: (e: unknown) => {
      setGeprueft(false)
      if (statusVon(e) === 409) {
        const text = apiFehler(e, 'Die Berichtigung ist fehlgeschlagen.')
        setFehler(null)
        setInfo(/veraltet/i.test(text) ? VORSCHAU_VERALTET_TEXT : `${text}\nDie Vorschau wurde neu geladen.`)
        void q.refetch()
      } else {
        setInfo(null)
        setFehler(apiFehler(e, 'Die Berichtigung ist fehlgeschlagen.'))
      }
    },
  })

  const v = q.data
  // Die Vorschau eines Zeitraums mit verbuchter Voranmeldung meldet immer „bereits verbucht“ als Hindernis;
  // dieses entfällt durch die Berichtigung (Storno + Neuverbuchung). Das Backend prüft verbindlich und rollt alles zurück.
  const kannSenden = !!v && geprueft && grund.trim().length > 0 && !q.isFetching && !mut.isPending
  const vsSatz = v ? vorsteuerBuchungssatz(v.vorsteuer_betrag) : null

  return (
    <DialogRahmen
      titel="Voranmeldung berichtigen"
      onClose={onClose}
      breit
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button disabled={!kannSenden} onClick={() => { setFehler(null); setInfo(null); mut.mutate(v!.vorschau_hash) }}>
            {mut.isPending ? 'Berichtige…' : 'Berichtigen'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700">
        Voranmeldung <span className="font-semibold">{zeitraumLabel(va.zeitraum_von, va.zeitraum_bis)}</span>, bisher {zahllastArt(va.zahllast)}{' '}
        {formatEuro(ohneVorzeichen(va.zahllast))}
      </p>
      <p className="text-xs text-gray-600" data-testid="ust-berichtigen-alternative">{BERICHTIGEN_ALTERNATIVE}</p>
      <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 space-y-1">
        <p>{VERBUCHEN_BUCHUNGSSATZ}</p>
        {vsSatz && <p data-testid="ust-berichtigen-vorsteuer-buchungssatz">{vsSatz}</p>}
      </div>

      {q.isLoading && <p className="text-sm text-gray-500">Lade aktuelle Vorschau…</p>}
      {q.isError && <FehlerText text={apiFehler(q.error, 'Die Vorschau konnte nicht geladen werden.')} />}
      {v && (
        <>
          {q.isFetching && <p className="text-xs text-gray-500">Aktualisiere Vorschau…</p>}
          <VorschauAnzeige v={v} hindernisTitel="Hinweise der Prüfung (die Meldung „bereits verbucht“ entfällt durch die Berichtigung; alle anderen Punkte würden die Neuverbuchung verhindern)" />
        </>
      )}
      <div>
        <label htmlFor="ust-berichtigen-grund" className={labelCls}>Begründung (Pflichtfeld)</label>
        <textarea id="ust-berichtigen-grund" rows={3} className={`${inputCls} w-full`} value={grund} onChange={e => setGrund(e.target.value)} />
      </div>
      {v && (
        <label className="flex items-center gap-2 text-sm font-medium text-gray-800">
          <input type="checkbox" checked={geprueft} onChange={e => setGeprueft(e.target.checked)} />
          Ich habe die Vorschau geprüft
        </label>
      )}
      {info && (
        <p role="status" className="text-sm text-amber-800 bg-amber-50 border border-amber-300 rounded px-3 py-2 whitespace-pre-line" data-testid="ust-berichtigen-info">
          {info}
        </p>
      )}
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

export function ZahlungStornoDialog({ zahlung, onClose }: { zahlung: UStFinanzamtZahlung; onClose: () => void }) {
  const qc = useQueryClient()
  const [grund, setGrund] = useState('')
  const [fehler, setFehler] = useState<string | null>(null)

  const mut = useMutation({
    mutationFn: () => ustFinanzamtZahlungApi.stornieren(zahlung.id, grund.trim()),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: [UST_QUERY] })
      // Der Kontoumsatz ist danach wieder buchbar.
      qc.invalidateQueries({ queryKey: ['e-banking-buchungen'] })
      onClose()
    },
    onError: (e: unknown) => setFehler(apiFehler(e, 'Die Zahlung konnte nicht storniert werden.')),
  })

  return (
    <DialogRahmen
      titel="Finanzamt-Zahlung stornieren"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
          <Button variant="danger" disabled={grund.trim().length === 0 || mut.isPending} onClick={() => { setFehler(null); mut.mutate() }}>
            {mut.isPending ? 'Storniere…' : 'Zahlung stornieren'}
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700">
        {ZAHLUNG_ART_LABEL[zahlung.art] ?? zahlung.art} vom {datumDe(zahlung.datum)} über {formatEuro(ohneVorzeichen(zahlung.betrag))}
      </p>
      <p className="text-xs text-gray-500">Gegenbuchung zum Originaldatum; der Kontoumsatz ist danach im E-Banking wieder buchbar.</p>
      <div>
        <label htmlFor="ust-zahlung-storno-grund" className={labelCls}>Begründung (Pflichtfeld)</label>
        <textarea id="ust-zahlung-storno-grund" rows={3} className={`${inputCls} w-full`} value={grund} onChange={e => setGrund(e.target.value)} />
      </div>
      {fehler && <FehlerText text={fehler} />}
    </DialogRahmen>
  )
}

// ---------------------------------------------------------------------------
// Liste verbuchter Voranmeldungen
// ---------------------------------------------------------------------------

function ZahlungenTabelle({ zahlungen, onStorno }: { zahlungen: UStFinanzamtZahlung[]; onStorno: (z: UStFinanzamtZahlung) => void }) {
  return (
    <table className="w-full text-xs" aria-label="Finanzamt-Zahlungen">
      <thead className="bg-gray-50">
        <tr>
          <th className="text-left px-2 py-1">Datum</th>
          <th className="text-left px-2 py-1">Art</th>
          <th className="text-right px-2 py-1">Betrag</th>
          <th className="text-left px-2 py-1">Status</th>
          <th className="px-2 py-1" />
        </tr>
      </thead>
      <tbody>
        {zahlungen.map(z => (
          <tr key={z.id} className="border-t" data-testid="ust-zahlung">
            <td className="px-2 py-1 whitespace-nowrap">{datumDe(z.datum)}</td>
            <td className="px-2 py-1">{ZAHLUNG_ART_LABEL[z.art] ?? z.art}</td>
            <td className="px-2 py-1 text-right tabular-nums">{formatEuro(ohneVorzeichen(z.betrag))}</td>
            <td className="px-2 py-1">
              <Badge value={z.status === 'aktiv' ? 'aktiv' : 'storniert'} label={ZAHLUNG_STATUS_LABEL[z.status] ?? z.status} />
              {z.status === 'storniert' && z.storno_grund && <span className="ml-1 text-gray-500">({z.storno_grund})</span>}
            </td>
            <td className="px-2 py-1 text-right">
              {z.status === 'aktiv' && (
                <Button variant="danger" size="sm" onClick={() => onStorno(z)}>Zahlung stornieren</Button>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function VoranmeldungKarte({
  va, zahlungen, onStorno, onBerichtigen, onZahlungStorno,
}: {
  va: UStVoranmeldung; zahlungen: UStFinanzamtZahlung[]
  onStorno: () => void; onBerichtigen: () => void; onZahlungStorno: (z: UStFinanzamtZahlung) => void
}) {
  const [details, setDetails] = useState(false)
  const verbucht = va.status === 'verbucht'
  return (
    <div className="bg-white border rounded-lg p-4 space-y-2" data-testid="ust-va">
      <div className="flex flex-wrap items-start gap-x-6 gap-y-1">
        <div>
          <div className="font-semibold text-gray-900">{zeitraumLabel(va.zeitraum_von, va.zeitraum_bis)}</div>
          <div className="text-xs text-gray-500">verbucht am {datumDe(va.erstellt_am)}{va.erstellt_von_name ? ` von ${va.erstellt_von_name}` : ''}</div>
        </div>
        <div className="flex items-center gap-2">
          <Badge value={va.status} label={VA_STATUS_LABEL[va.status] ?? va.status} />
          {va.berichtigung && (
            <span className="px-2 py-0.5 rounded text-xs font-medium bg-purple-100 text-purple-800" data-testid="ust-berichtigung-badge">
              Berichtigung (Kz 10)
            </span>
          )}
        </div>
        <div className="text-sm">
          <span className="text-gray-600">{zahllastArt(va.zahllast)}: </span>
          <span className="font-semibold tabular-nums" data-testid="ust-va-zahllast">{formatEuro(ohneVorzeichen(va.zahllast))}</span>
        </div>
        {verbucht && (
          <div className="text-sm">
            <span className="text-gray-600">offen: </span>
            <span className="font-semibold" data-testid="ust-va-offen">{offenerBetragText(va.offener_betrag)}</span>
          </div>
        )}
        <div className="ml-auto flex gap-2 print:hidden ust-no-print">
          <Button variant="secondary" size="sm" onClick={() => setDetails(d => !d)} aria-expanded={details}>
            {details ? 'Details ausblenden' : 'Details'}
          </Button>
          {verbucht && <Button variant="secondary" size="sm" onClick={onBerichtigen}>Berichtigen</Button>}
          {verbucht && <Button variant="danger" size="sm" onClick={onStorno}>Stornieren</Button>}
        </div>
      </div>

      {verbucht && <p className="text-xs text-amber-800" data-testid="ust-sperr-hinweis">{SPERR_HINWEIS}</p>}
      {!verbucht && va.storno_grund && (
        <p className="text-xs text-red-700" data-testid="ust-storno-grund">
          Storniert{va.storniert_am ? ` am ${datumDe(va.storniert_am)}` : ''}{va.storniert_von_name ? ` von ${va.storniert_von_name}` : ''}: {va.storno_grund}
        </p>
      )}

      {zahlungen.length > 0 && (
        <div className="border rounded overflow-x-auto">
          <ZahlungenTabelle zahlungen={zahlungen} onStorno={onZahlungStorno} />
        </div>
      )}

      {details && (
        <div className="border-t pt-3 space-y-2" data-testid="ust-va-details">
          <h3 className="text-sm font-semibold text-gray-800">Kennzahlen zum Zeitpunkt des Verbuchens (Snapshot)</h3>
          <p className="text-xs text-gray-600">
            Umsatzsteuer {formatEuro(va.ust_betrag)} · Vorsteuer {formatEuro(va.vorsteuer_betrag)} · {zahllastArt(va.zahllast)}{' '}
            {formatEuro(ohneVorzeichen(va.zahllast))} · Versteuerung {va.versteuerung || '—'}
          </p>
          <AuswertungAnzeige a={va.kennzahlen} />
        </div>
      )}
    </div>
  )
}

export function VoranmeldungenListe({ objektId }: { objektId: string }) {
  const [storno, setStorno] = useState<UStVoranmeldung | null>(null)
  const [berichtigen, setBerichtigen] = useState<UStVoranmeldung | null>(null)
  const [zahlungStorno, setZahlungStorno] = useState<UStFinanzamtZahlung | null>(null)

  const vaQ = useQuery({
    queryKey: [UST_QUERY, 'liste', objektId],
    queryFn: () => ustVoranmeldungApi.liste({ objekt: objektId }),
  })
  const zahlQ = useQuery({
    queryKey: [UST_QUERY, 'zahlungen', objektId],
    queryFn: () => ustFinanzamtZahlungApi.liste({ objekt: objektId }),
  })

  const liste = vaQ.data ?? []
  const zahlungen = zahlQ.data ?? []
  // Zahlungen hängen am Zeitraum: unter der verbuchten Voranmeldung zeigen; ohne verbuchte Voranmeldung separat
  // (z. B. nach Storno der Voranmeldung), damit sie weiter storniert werden können.
  const verbuchte = liste.filter(v => v.status === 'verbucht')
  const verwaiste = zahlungen.filter(z => !verbuchte.some(v => v.zeitraum_von === z.zeitraum_von && v.zeitraum_bis === z.zeitraum_bis))

  return (
    <section className="space-y-3" data-testid="ust-liste">
      <h2 className="font-semibold text-gray-800">Verbuchte Voranmeldungen</h2>
      {vaQ.isError && <FehlerText text={apiFehler(vaQ.error, 'Die Voranmeldungen konnten nicht geladen werden.')} />}
      {vaQ.isLoading && <div className="text-sm text-gray-500">Lade Voranmeldungen…</div>}
      {vaQ.data && liste.length === 0 && <div className="text-sm text-gray-400">Noch keine Voranmeldung verbucht.</div>}
      {liste.map(va => (
        <VoranmeldungKarte
          key={va.id}
          va={va}
          zahlungen={va.status === 'verbucht' ? zahlungenZumZeitraum(zahlungen, va) : []}
          onStorno={() => setStorno(va)}
          onBerichtigen={() => setBerichtigen(va)}
          onZahlungStorno={setZahlungStorno}
        />
      ))}

      {zahlQ.isError && <FehlerText text={apiFehler(zahlQ.error, 'Die Finanzamt-Zahlungen konnten nicht geladen werden.')} />}
      {verwaiste.length > 0 && (
        <div className="bg-white border border-amber-300 rounded-lg p-4 space-y-2" data-testid="ust-zahlungen-ohne-va">
          <h3 className="text-sm font-semibold text-gray-800">Finanzamt-Zahlungen ohne verbuchte Voranmeldung</h3>
          <p className="text-xs text-amber-800">Diese Zahlungen gehören zu Zeiträumen, deren Voranmeldung storniert wurde. Sie bleiben bestehen und können hier storniert werden.</p>
          <div className="border rounded overflow-x-auto">
            <ZahlungenTabelle zahlungen={verwaiste} onStorno={setZahlungStorno} />
          </div>
        </div>
      )}

      {storno && <VoranmeldungStornoDialog va={storno} onClose={() => setStorno(null)} />}
      {berichtigen && <BerichtigenDialog va={berichtigen} onClose={() => setBerichtigen(null)} />}
      {zahlungStorno && <ZahlungStornoDialog zahlung={zahlungStorno} onClose={() => setZahlungStorno(null)} />}
    </section>
  )
}

// ---------------------------------------------------------------------------
// Seite
// ---------------------------------------------------------------------------

function AuswertungBereich({ objektId, von, bis }: { objektId: string; von: string; bis: string }) {
  const [verbuchenOffen, setVerbuchenOffen] = useState(false)
  const [meldung, setMeldung] = useState<string | null>(null)
  const [exportFehler, setExportFehler] = useState<string | null>(null)

  const auswertungQ = useQuery({
    queryKey: [UST_QUERY, 'auswertung', objektId, von, bis],
    queryFn: () => ustVoranmeldungApi.auswertung({ objekt: objektId, von, bis }),
    retry: false,
  })
  const vorschauQ = useVorschau(objektId, von, bis)
  const listeQ = useQuery({
    queryKey: [UST_QUERY, 'liste', objektId],
    queryFn: () => ustVoranmeldungApi.liste({ objekt: objektId }),
  })

  async function exportieren() {
    setExportFehler(null)
    try {
      const blob = await ustVoranmeldungApi.auswertungExport({ objekt: objektId, von, bis })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `ust-voranmeldung-${von}-${bis}.csv`
      a.click()
      URL.revokeObjectURL(url)
    } catch (e) {
      setExportFehler(apiFehler(e, 'CSV-Export fehlgeschlagen.'))
    }
  }

  const v = vorschauQ.data
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 print:hidden ust-no-print">
        <Button variant="secondary" size="sm" onClick={exportieren} disabled={!auswertungQ.data}>CSV exportieren</Button>
        <Button variant="secondary" size="sm" onClick={() => window.print()} disabled={!auswertungQ.data}>Drucken</Button>
        {v?.verbuchbar && (
          <Button size="sm" className="ml-auto" onClick={() => { setMeldung(null); setVerbuchenOffen(true) }}>
            Voranmeldung verbuchen
          </Button>
        )}
      </div>
      {exportFehler && <FehlerText text={exportFehler} />}
      {meldung && <div role="status" className="text-sm text-green-800 bg-green-50 border border-green-200 rounded px-3 py-2">{meldung}</div>}

      {v && !v.verbuchbar && (
        <div className="print:hidden ust-no-print">
          <VorschauHindernisse v={v} />
        </div>
      )}
      {vorschauQ.isError && (
        <p className="text-xs text-gray-500 print:hidden ust-no-print" data-testid="ust-vorschau-fehler">
          Verbuchen derzeit nicht möglich: {apiFehler(vorschauQ.error, 'Die Vorschau konnte nicht geladen werden.')}
        </p>
      )}

      {auswertungQ.isLoading && <div className="text-sm text-gray-500">Werte aus…</div>}
      {auswertungQ.isError && <FehlerText text={apiFehler(auswertungQ.error, 'Die Auswertung konnte nicht geladen werden.')} />}
      {auswertungQ.data && <AuswertungAnzeige a={auswertungQ.data} />}

      {verbuchenOffen && (
        <VerbuchenDialog
          objektId={objektId} von={von} bis={bis}
          ersetzbarId={ersetzbareVoranmeldung(listeQ.data ?? [], von, bis)}
          onClose={() => setVerbuchenOffen(false)}
          onVerbucht={va => {
            setVerbuchenOffen(false)
            setMeldung(`Voranmeldung ${zeitraumLabel(va.zeitraum_von, va.zeitraum_bis)} verbucht. ${SPERR_HINWEIS}`)
          }}
        />
      )}
    </div>
  )
}

function VorschauHindernisse({ v }: { v: UStVorschau }) {
  return (
    <div className="bg-red-50 border border-red-200 rounded px-3 py-2 text-sm text-red-800" data-testid="ust-nicht-verbuchbar">
      <p className="font-semibold">Verbuchen derzeit nicht möglich</p>
      <ul className="list-disc ml-5 text-xs space-y-0.5">
        {v.hindernisse.map(h => <li key={h}>{h}</li>)}
      </ul>
    </div>
  )
}

export function UStVoranmeldung() {
  const objektId = useObjektStore(s => s.selectedId)
  const objektTyp = useObjektStore(s => s.selectedTyp)
  const [art, setArt] = useState<UStZeitraumArt>('monat')
  const [jahr, setJahr] = useState(() => vorigerMonat(new Date()).jahr)
  const [nr, setNr] = useState(() => vorigerMonat(new Date()).nr)
  const [gewaehlt, setGewaehlt] = useState<{ von: string; bis: string } | null>(null)

  useEffect(() => { setGewaehlt(null) }, [objektId])

  if (!objektId) {
    return <div className="p-6 text-gray-500">Bitte zuerst ein Objekt in der Seitenleiste auswählen.</div>
  }
  if (!istMietobjektOderUnbekannt(objektTyp)) {
    return <div className="p-6 text-gray-500">{NICHT_WEG_TEXT}</div>
  }

  const nrGueltig = art === 'monat' ? nr >= 1 && nr <= 12 : nr >= 1 && nr <= 4
  const jahrGueltig = Number.isInteger(jahr) && jahr >= 2000 && jahr <= 2100

  function wechsleArt(neu: UStZeitraumArt) {
    setArt(neu)
    setNr(neu === 'monat' ? vorigerMonat(new Date()).nr : 1)
  }

  return (
    <div className="space-y-5">
      <style>{PRINT_CSS}</style>
      <h1 className="text-2xl font-bold text-gray-900">USt-Voranmeldung</h1>
      <p className="text-sm text-gray-600 print:hidden ust-no-print">
        Auswertung und Verbuchung der Umsatzsteuer des gewählten Objekts (Zinshaus/SEV) je Monat oder Quartal. Es wird nichts an das
        Finanzamt übermittelt (kein ELSTER).
      </p>

      <div className="bg-white border rounded-lg p-4 flex flex-wrap items-end gap-4 print:hidden ust-no-print">
        <div>
          <label htmlFor="ust-art" className={labelCls}>Zeitraumart</label>
          <select id="ust-art" className={inputCls} value={art} onChange={e => wechsleArt(e.target.value as UStZeitraumArt)}>
            <option value="monat">Monat</option>
            <option value="quartal">Quartal</option>
          </select>
        </div>
        <div>
          <label htmlFor="ust-nr" className={labelCls}>{art === 'monat' ? 'Monat' : 'Quartal'}</label>
          <select id="ust-nr" className={inputCls} value={nr} onChange={e => setNr(Number(e.target.value))}>
            {art === 'monat'
              ? MONATSNAMEN.map((m, i) => <option key={m} value={i + 1}>{m}</option>)
              : [1, 2, 3, 4].map(q => <option key={q} value={q}>{q}. Quartal</option>)}
          </select>
        </div>
        <div>
          <label htmlFor="ust-jahr" className={labelCls}>Jahr</label>
          <input
            id="ust-jahr" type="number" className={`${inputCls} w-24`} value={Number.isNaN(jahr) ? '' : jahr}
            onChange={e => setJahr(e.target.value === '' ? NaN : Number(e.target.value))}
          />
        </div>
        <Button disabled={!nrGueltig || !jahrGueltig} onClick={() => setGewaehlt(berechneZeitraum(art, jahr, nr))}>
          Auswerten
        </Button>
      </div>

      {gewaehlt && <AuswertungBereich key={`${objektId}|${gewaehlt.von}|${gewaehlt.bis}`} objektId={objektId} von={gewaehlt.von} bis={gewaehlt.bis} />}

      <VoranmeldungenListe objektId={objektId} />
    </div>
  )
}
