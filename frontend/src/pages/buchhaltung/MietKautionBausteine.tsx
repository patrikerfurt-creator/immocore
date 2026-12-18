import { useState } from 'react'
import { useMutation, useQuery, type QueryClient } from '@tanstack/react-query'
import type { KautionBuchungszeile, KautionVorschau, KautionZinsVerteilungVorschau } from '../../api/mietKaution'
import { apiFehler } from '../../api/fehler'
import { buchhaltungApi } from '../../api/buchhaltung'
import { wirtschaftsjahreApi } from '../../api/wirtschaftsjahre'
import { SOLLSTELLUNG_TYP_LABEL } from './NebenforderungBadge'
import { invalidiereMietZahlung } from './MietZahlungDialoge'
import {
  SCHALTER_AUS_HINWEIS, fehlerStatus, istKautionsGeldkonto, istUstSperreFehler, istVeralteteVorschau, kautionDatum, kautionEuro,
  kautionFehlertext,
} from './mietKaution'
import type { Konto, Wirtschaftsjahr } from '../../types'

export const kautionInputCls =
  'w-full text-sm border border-gray-300 rounded px-2.5 py-1.5 focus:outline-none focus:ring-1 focus:ring-primary-400'
export const kautionLabelCls = 'block text-xs font-medium text-gray-600 mb-1'

/** Nach jeder Kautionsaktion neu laden: Kautionen (Liste, Detail, Abstimmung, Kautionsliste) und — wegen der Verrechnung — die Mietkonten. */
export function invalidiereKaution(qc: QueryClient) {
  qc.invalidateQueries({ queryKey: ['miet-kaution'] })
  invalidiereMietZahlung(qc)
}

/** Grauer Hinweis „noch nicht freigegeben“ (Schalter `MIET_KAUTION_AKTIV` aus). */
export function SchalterAusHinweis({ text = SCHALTER_AUS_HINWEIS }: { text?: string }) {
  return (
    <p
      className="text-sm text-gray-600 bg-gray-100 border border-gray-200 rounded px-3 py-2"
      data-testid="kaution-nicht-freigegeben"
    >
      {text}
    </p>
  )
}

/** Geldkonten (18xxx und Kasse 16000) des offenen Wirtschaftsjahres für Kautionsbuchungen ohne Kontoumsatz. */
export function useKautionsGeldkonten(objektId: string) {
  const { data: wirtschaftsjahre } = useQuery({
    queryKey: ['wirtschaftsjahre', objektId],
    queryFn: () => wirtschaftsjahreApi.list({ objekt: objektId }),
    select: (wjs: Wirtschaftsjahr[]) => [...wjs].sort((a, b) => b.jahr - a.jahr),
  })
  const wj = wirtschaftsjahre?.find(w => w.status === 'offen') ?? wirtschaftsjahre?.[0]
  const { data: konten = [] } = useQuery({
    queryKey: ['konten', objektId, wj?.id, 'kaution-geld'],
    queryFn: () => buchhaltungApi.konten(objektId, wj ? { wirtschaftsjahr: wj.id } : undefined),
    enabled: !!wirtschaftsjahre,
    select: (liste: Konto[]) => liste.filter(k => k.aktiv && k.kontoart !== 'summierung' && istKautionsGeldkonto(k.kontonummer)),
  })
  return konten
}

// ---------------------------------------------------------------------------
// Pflicht-Vorschau → Bestätigung → Buchen
// ---------------------------------------------------------------------------

/**
 * Vorschau-Zustand: Eine Vorschau gilt nur für genau die Eingabe, mit der sie erstellt wurde (`schluessel`); jede Änderung nimmt sie
 * und die Bestätigung zurück. Verlangt das Backend eine Pflichtbestätigung (`bestaetigung_text` in der Vorschau), muss die Checkbox
 * gesetzt sein. Fehler bleiben mit dem Backend-Text lesbar.
 */
export function useVorschauZustand<V extends { vorschau_hash: string; bestaetigung_text?: string }>({
  schluessel, holeVorschau, vorschauFehler = 'Die Vorschau ist fehlgeschlagen.',
}: {
  /** Schlüssel der aktuellen (gültigen) Eingabe; null = Eingabe unvollständig. */
  schluessel: string | null
  holeVorschau: () => Promise<V>
  vorschauFehler?: string
}) {
  const [vorschau, setVorschau] = useState<{ schluessel: string; daten: V } | null>(null)
  const [bestaetigtFuer, setBestaetigtFuer] = useState<string | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)

  // Der Schlüssel wird beim Auslösen festgehalten: kommt die Antwort nach einer Änderung der Eingabe, gilt sie nicht mehr.
  const vorschauMut = useMutation({
    mutationFn: (_schluessel: string) => holeVorschau(),
    onSuccess: (daten, key) => { setVorschau({ schluessel: key, daten }); setBestaetigtFuer(null); setFehler(null) },
    onError: (e: unknown) => {
      setVorschau(null); setBestaetigtFuer(null)
      setFehler(kautionFehlertext(apiFehler(e, vorschauFehler), fehlerStatus(e)))
    },
  })

  const aktuell = vorschau && schluessel !== null && vorschau.schluessel === schluessel ? vorschau.daten : null
  const verlangtBestaetigung = !!aktuell?.bestaetigung_text
  // Die Bestätigung gilt nur für die Vorschau, zu der sie gesetzt wurde.
  const bestaetigt = bestaetigtFuer !== null && bestaetigtFuer === schluessel

  return {
    vorschau: aktuell,
    veraltet: !!vorschau && !aktuell,
    fehler,
    setFehler,
    verwerfe: () => setVorschau(null),
    verlangtBestaetigung,
    bestaetigt,
    setBestaetigt: (b: boolean) => setBestaetigtFuer(b ? schluessel : null),
    vorschauLaeuft: vorschauMut.isPending,
    /** Buchen ist erlaubt: aktuelle Vorschau und (falls verlangt) Bestätigung. */
    buchenErlaubt: !!aktuell && (!verlangtBestaetigung || bestaetigt),
    zeigeVorschau: () => {
      if (schluessel === null || vorschauMut.isPending) return
      setFehler(null); vorschauMut.mutate(schluessel)
    },
  }
}

/**
 * Ablauf aller schreibenden Dialoge mit Pflicht-Vorschau: `useVorschauZustand` plus Buchen mit dem `vorschau_hash` der Vorschau.
 * Veraltete Vorschau bzw. Steuerberater-Sperre (409) verwirft die Vorschau.
 */
export function useVorschauFluss<V extends { vorschau_hash: string; bestaetigung_text?: string }>({
  schluessel, holeVorschau, buche, onErfolg, buchenFehler, vorschauFehler,
}: {
  schluessel: string | null
  holeVorschau: () => Promise<V>
  buche: (v: V, bestaetigt: boolean) => Promise<unknown>
  onErfolg: () => void
  buchenFehler: string
  vorschauFehler?: string
}) {
  const z = useVorschauZustand({ schluessel, holeVorschau, vorschauFehler })
  const { vorschau, verlangtBestaetigung, bestaetigt, setFehler, verwerfe } = z

  const buchenMut = useMutation({
    mutationFn: (v: V) => buche(v, verlangtBestaetigung),
    onSuccess: () => onErfolg(),
    onError: (e: unknown) => {
      const text = apiFehler(e, buchenFehler)
      if (fehlerStatus(e) === 409 && (istVeralteteVorschau(text) || istUstSperreFehler(text))) verwerfe()
      setFehler(kautionFehlertext(text, fehlerStatus(e)))
    },
  })

  return {
    ...z,
    bucht: buchenMut.isPending,
    bucheJetzt: () => {
      if (!vorschau || buchenMut.isPending || (verlangtBestaetigung && !bestaetigt)) return
      setFehler(null); buchenMut.mutate(vorschau)
    },
  }
}

// ---------------------------------------------------------------------------
// Anzeige der Vorschau
// ---------------------------------------------------------------------------

export function BuchungszeilenTabelle({ zeilen, testid = 'kaution-buchungszeile' }: { zeilen: KautionBuchungszeile[]; testid?: string }) {
  return (
    <div className="overflow-x-auto border rounded">
      <table className="w-full text-xs" aria-label="Buchungssätze">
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
          {zeilen.map((z, i) => (
            <tr key={i} className="border-t align-top" data-testid={testid}>
              <td className="px-2 py-1 whitespace-nowrap">{kautionDatum(z.buchungsdatum)}</td>
              <td className="px-2 py-1">{z.soll}</td>
              <td className="px-2 py-1">{z.haben}</td>
              <td className="px-2 py-1">{z.buchungsart}</td>
              <td className="px-2 py-1">{z.text}</td>
              <td className="px-2 py-1 text-right whitespace-nowrap tabular-nums">{kautionEuro(z.betrag)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function HinweisListen({ hinweise, warnungen }: { hinweise: string[]; warnungen: Array<{ code: string; text: string }> }) {
  return (
    <>
      {warnungen.length > 0 && (
        <ul
          className="text-xs text-amber-900 bg-amber-50 border border-amber-300 rounded px-3 py-2 list-disc pl-6"
          data-testid="kaution-warnungen"
        >
          {warnungen.map(w => <li key={w.code + w.text}>{w.text}</li>)}
        </ul>
      )}
      {hinweise.length > 0 && (
        <ul className="text-xs text-gray-500 list-disc ml-5" data-testid="kaution-hinweise">
          {hinweise.map(h => <li key={h}>{h}</li>)}
        </ul>
      )}
    </>
  )
}

function periodeText(iso: string): string {
  const m = /^(\d{4})-(\d{2})/.exec(iso)
  return m ? `${m[2]}.${m[1]}` : iso
}

/** Vorschau eines Kautionsvorgangs: Bestand vorher/nachher, Buchungssätze, ggf. Tilgung (Verrechnung/Split), Warnungen, Hinweise. */
export function KautionVorschauAnzeige({ v }: { v: KautionVorschau }) {
  const tilgung = v.tilgung ?? []
  return (
    <section className="space-y-2 border rounded px-3 py-2" data-testid="kaution-vorschau">
      <h3 className="text-sm font-semibold text-gray-800">Vorschau</h3>
      <p className="text-xs text-gray-600">
        Vertrag {v.vertragsnummer} · {v.mieter_name}
        {v.datum || v.stichtag ? ` · ${kautionDatum(v.datum ?? v.stichtag)}` : ''}
        {v.betrag !== undefined ? <> · Betrag <span className="font-semibold">{kautionEuro(v.betrag)}</span></> : null}
      </p>
      {v.bestand_vorher !== undefined && v.bestand_nachher !== undefined && (
        <p className="text-xs text-gray-700" data-testid="kaution-bestand-vorschau">
          Bestand {kautionEuro(v.bestand_vorher)} → <span className="font-semibold">{kautionEuro(v.bestand_nachher)}</span>
          {v.soll_betrag !== undefined && <> (Soll {kautionEuro(v.soll_betrag)})</>}
        </p>
      )}
      <HinweisListen hinweise={[]} warnungen={v.warnungen ?? []} />
      <BuchungszeilenTabelle zeilen={v.buchungszeilen} />
      {v.miet_betrag !== undefined && v.kaution_betrag !== undefined && (
        <p className="text-xs text-gray-700" data-testid="kaution-split-summe">
          Umsatz {kautionEuro(v.kontoumsatz_betrag)} = Kautionsanteil {kautionEuro(v.kaution_betrag)} + Mietanteil {kautionEuro(v.miet_betrag)}
        </p>
      )}
      {tilgung.length > 0 && (
        <div className="overflow-x-auto border rounded">
          <table className="w-full text-xs" aria-label="Tilgung der Miet-Posten">
            <thead className="bg-gray-50 border-b">
              <tr>
                <th className="text-left px-2 py-1">OPOS</th>
                <th className="text-left px-2 py-1">Typ</th>
                <th className="text-left px-2 py-1">Periode</th>
                <th className="text-left px-2 py-1">Fällig</th>
                <th className="text-right px-2 py-1">Rest</th>
                <th className="text-right px-2 py-1">Vorgesehen</th>
              </tr>
            </thead>
            <tbody>
              {tilgung.map(z => (
                <tr key={z.sollstellung_id} className="border-t" data-testid="kaution-tilgungszeile">
                  <td className="px-2 py-1 font-mono">{z.opos_nr}</td>
                  <td className="px-2 py-1">{SOLLSTELLUNG_TYP_LABEL[z.typ] ?? z.typ}</td>
                  <td className="px-2 py-1">{periodeText(z.periode)}</td>
                  <td className="px-2 py-1">{kautionDatum(z.faellig_am)}</td>
                  <td className="px-2 py-1 text-right tabular-nums">{kautionEuro(z.rest)}</td>
                  <td className="px-2 py-1 text-right tabular-nums">
                    {Number(z.vorgesehen) > 0 ? kautionEuro(z.vorgesehen) : <span className="text-gray-300">—</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {v.guthaben !== undefined && Number(v.guthaben) > 0 && (
        <p className="text-xs text-gray-700">Guthaben aus dem Mietanteil: {kautionEuro(v.guthaben)}</p>
      )}
      <HinweisListen hinweise={v.hinweise ?? []} warnungen={[]} />
    </section>
  )
}

/** Vorschau der Sammelverteilung eines Zins-Kontoumsatzes (Anteile je Kaution nach Tagesbestand). */
export function ZinsVerteilungVorschauAnzeige({ v }: { v: KautionZinsVerteilungVorschau }) {
  return (
    <section className="space-y-2 border rounded px-3 py-2" data-testid="kaution-zinsverteilung-vorschau">
      <h3 className="text-sm font-semibold text-gray-800">Vorschau Zinsverteilung</h3>
      <p className="text-xs text-gray-600">
        Zinsgutschrift {kautionEuro(v.betrag)} vom {kautionDatum(v.datum)} · Zeitraum {kautionDatum(v.zinszeitraum_von)}–
        {kautionDatum(v.zinszeitraum_bis)} ({v.tage} Tage) · Wirtschaftsjahr {v.wirtschaftsjahr}
      </p>
      <div className="overflow-x-auto border rounded">
        <table className="w-full text-xs" aria-label="Zinsanteile">
          <thead className="bg-gray-50 border-b">
            <tr>
              <th className="text-left px-2 py-1">Vertrag</th>
              <th className="text-left px-2 py-1">Mieter</th>
              <th className="text-right px-2 py-1">Bestand</th>
              <th className="text-right px-2 py-1">Euro-Tage</th>
              <th className="text-right px-2 py-1">Anteil</th>
            </tr>
          </thead>
          <tbody>
            {v.anteile.map(a => (
              <tr key={a.kaution_id} className="border-t" data-testid="kaution-zinsanteil">
                <td className="px-2 py-1">{a.vertragsnummer}</td>
                <td className="px-2 py-1">{a.mieter_name}</td>
                <td className="px-2 py-1 text-right tabular-nums">{kautionEuro(a.bestand)}</td>
                <td className="px-2 py-1 text-right tabular-nums">{Number(a.euro_tage).toLocaleString('de-DE')}</td>
                <td className="px-2 py-1 text-right tabular-nums">{kautionEuro(a.betrag)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="border-t font-semibold bg-gray-50">
              <td className="px-2 py-1" colSpan={4}>Summe der Anteile</td>
              <td className="px-2 py-1 text-right tabular-nums" data-testid="kaution-zins-summe">{kautionEuro(v.summe_anteile)}</td>
            </tr>
          </tfoot>
        </table>
      </div>
      <BuchungszeilenTabelle zeilen={v.anteile.map(a => a.buchungszeile)} testid="kaution-zins-buchungszeile" />
      <HinweisListen hinweise={v.hinweise} warnungen={[]} />
    </section>
  )
}

/** Pflicht-Checkbox mit dem Bestätigungstext des Backends. */
export function BestaetigungsBox({
  text, checked, onChange,
}: { text: string; checked: boolean; onChange: (b: boolean) => void }) {
  return (
    <label
      className="flex items-start gap-2 text-sm text-gray-800 border border-amber-300 bg-amber-50 rounded px-3 py-2"
      data-testid="kaution-bestaetigung"
    >
      <input type="checkbox" className="mt-0.5" checked={checked} onChange={e => onChange(e.target.checked)} />
      <span>{text}</span>
    </label>
  )
}
