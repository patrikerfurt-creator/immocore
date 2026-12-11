import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  mietMahnwesenApi, istGateFehler,
  type MietMahnAusfuehrung, type MietMahnlauf, type MietMahnlaufStatus, type MietMahnProtokollStatus,
  type MietMahnSimulation, type MietMahnStatus, type MietMahnVertrag, type MietMahnZinsZeile,
} from '../../api/mietMahnwesen'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { DialogRahmen, FehlerText } from '../../components/DialogRahmen'
import { useObjektStore } from '../../stores/objekt'

export const MIET_MAHN_RECHTSHINWEIS =
  'Rechtliche Prüfung (Tilgungsreihenfolge, Mahngebühr, Verzugszinsen, Schuldnertyp) steht aus; keine Kündigungsandrohung durch das System.'
export const MIET_MAHN_GATE_TITEL = 'Mahnwesen Mieter ist noch nicht freigeschaltet'
export const MIET_MAHN_GATE_HINWEIS =
  'Mahnwesen Mieter ist hinter einem Schalter und noch nicht freigegeben (Steuerberater/Anwalt).'
export const MIET_MAHN_AUSFUEHREN_TEXT =
  'Es werden Mahngebühr und Verzugszinsen als Forderung auf dem Mieterkonto gebucht und Mahnschreiben als Entwurf angelegt; Versand erst nach Freigabe des Schreibens.'

export const MIET_MAHN_STATUS_TITEL = 'Mahnwesen Mieter: noch nicht einsatzbereit'

/** 'JJJJ-MM' (Halbjahresbeginn) -> 'ab 01.07.2026'. */
function halbjahrText(s: string): string {
  const [j, m] = s.split('-')
  return j && m ? `ab 01.${m}.${j}` : s
}

const namen = (liste: { bezeichnung: string }[]) => liste.map(o => o.bezeichnung).join(', ')

/**
 * Hinweise aus dem Bereitschaftsstatus. `null`-Felder (Teilcheck nicht ermittelbar) und Abweichungen,
 * die nicht eindeutig sind, erzeugen keinen Hinweis; leere Liste = kein Banner.
 */
export function statusHinweise(status: MietMahnStatus | null | undefined): { key: string; text: string; link?: string }[] {
  if (!status) return []
  const hinweise: { key: string; text: string; link?: string }[] = []
  if (status.gate_aktiv === false) {
    hinweise.push({
      key: 'gate',
      text: 'Das Mahnwesen Mieter ist noch nicht freigeschaltet (Schalter MIET_MAHNWESEN_AKTIV aus): Simulation, Freigabe und Ausführung werden abgelehnt.',
    })
  }
  const fehlend = status.basiszins?.halbjahre_fehlend
  if (fehlend && fehlend.length > 0) {
    hinweise.push({
      key: 'basiszins',
      text: `Basiszinssatz fehlt für das Halbjahr ${fehlend.map(halbjahrText).join(', ')}. Ohne ihn lassen sich keine Verzugszinsen berechnen.`,
      link: '/buchhaltung/basiszinssaetze',
    })
  }
  const ohneBl = status.objekte_ohne_bundesland
  if (ohneBl && ohneBl.length > 0) {
    hinweise.push({
      key: 'bundesland',
      text: `Bundesland fehlt oder ist ungültig bei: ${namen(ohneBl)}. Ohne Bundesland lassen sich Werktage und Verzug nicht bestimmen.`,
    })
  }
  if (status.mahn_einstellung_vorhanden === false) {
    const ohne = status.objekte_ohne_mahn_einstellung
    hinweise.push({
      key: 'einstellung',
      text: `Mahn-Einstellung (Mahngebühr, Stufenzahl) fehlt${ohne && ohne.length > 0 ? ` bei: ${namen(ohne)}` : ''}.`,
    })
  }
  const v = status.vorlagen
  if (v) {
    const fehlende = [
      ...(v.mahnung_1_freigegeben ? [] : ['1. Mahnung']),
      ...(v.mahnung_2_freigegeben ? [] : ['2. Mahnung']),
    ]
    if (fehlende.length > 0) {
      hinweise.push({
        key: 'vorlagen',
        text: `Mahnvorlage nicht freigegeben: ${fehlende.join(', ')}. Ohne freigegebene Vorlage blockiert die Ausführung.`,
        link: '/korrespondenz/vorlagen',
      })
    }
  }
  return hinweise
}

export function MietMahnStatusBanner({ status }: { status: MietMahnStatus | null | undefined }) {
  const hinweise = statusHinweise(status)
  if (hinweise.length === 0) return null
  return (
    <div role="status" aria-label="Bereitschaft Mahnwesen Mieter" className="bg-amber-50 border border-amber-300 rounded px-4 py-3 text-sm text-amber-900 space-y-1">
      <div className="font-semibold">{MIET_MAHN_STATUS_TITEL}</div>
      <ul className="list-disc pl-5 space-y-0.5">
        {hinweise.map(h => (
          <li key={h.key}>
            {h.text}
            {h.link && <>{' '}<Link to={h.link} className="underline">Öffnen</Link></>}
          </li>
        ))}
      </ul>
    </div>
  )
}

const EUR = (v: string | number | null | undefined) =>
  Number(v ?? 0).toLocaleString('de-DE', { style: 'currency', currency: 'EUR' })
const DATUM = (s: string | null | undefined) => {
  if (!s) return '—'
  const [j, m, t] = s.slice(0, 10).split('-')
  return j && m && t ? `${t}.${m}.${j}` : s
}
const PERIODE = (s: string | null | undefined) => {
  if (!s) return '—'
  const [j, m] = s.slice(0, 7).split('-')
  return j && m ? `${m}/${j}` : s
}
const PROZENT = (v: string | number) =>
  `${Number(v).toLocaleString('de-DE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} %`

function heuteLokal(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const th = 'text-left px-3 py-2 text-gray-600 font-medium whitespace-nowrap'
const thR = 'text-right px-3 py-2 text-gray-600 font-medium whitespace-nowrap'

const LAUF_STATUS_LABEL: Record<MietMahnlaufStatus, string> = {
  simulation: 'Simulation',
  ausstehend: 'Ausstehend',
  freigegeben: 'Freigegeben',
  ausgefuehrt: 'Ausgeführt',
  fehler: 'Fehler',
  verworfen: 'Verworfen',
}
const LAUF_STATUS_FARBE: Record<MietMahnlaufStatus, string> = {
  simulation: 'bg-yellow-100 text-yellow-800',
  ausstehend: 'bg-gray-100 text-gray-700',
  freigegeben: 'bg-blue-100 text-blue-800',
  ausgefuehrt: 'bg-green-100 text-green-800',
  fehler: 'bg-red-100 text-red-700',
  verworfen: 'bg-gray-100 text-gray-500',
}

const PROTOKOLL_LABEL: Record<MietMahnProtokollStatus, string> = {
  gemahnt: 'Gemahnt',
  uebersprungen: 'Übersprungen',
  fehler: 'Fehler',
  abgewaehlt: 'Abgewählt',
}
const PROTOKOLL_FARBE: Record<MietMahnProtokollStatus, string> = {
  gemahnt: 'bg-green-100 text-green-800',
  uebersprungen: 'bg-amber-100 text-amber-800',
  fehler: 'bg-red-100 text-red-700',
  abgewaehlt: 'bg-gray-100 text-gray-600',
}

const HINWEIS_FARBE: Record<string, string> = {
  KUENDIGUNGSSCHWELLE: 'bg-red-50 text-red-800 border-red-200',
  MAX_STUFE: 'bg-amber-50 text-amber-900 border-amber-200',
  ZINS_NEGATIV: 'bg-amber-50 text-amber-900 border-amber-200',
  BAGATELLE: 'bg-gray-50 text-gray-700 border-gray-200',
  MAHNGEBUEHR_HOCH: 'bg-amber-50 text-amber-900 border-amber-200',
}

/** Klartext je Hinweis: Backend-Text, sonst der Code. */
function hinweisZeilen(codes: string[], texte: string[]): Array<{ code: string; text: string }> {
  return codes.map((code, i) => ({ code, text: texte[i] || code }))
}

/** Offener Lauf aus der Lauf-Liste in die Anzeigeform der Simulation überführen (Fortsetzen nach Neuladen). */
export function simulationAusLauf(lauf: MietMahnlauf): MietMahnSimulation {
  const v = lauf.vorschlag ?? {}
  const vertraege = v.vertraege ?? []
  const aktiv = vertraege.filter(e => !e.abgewaehlt)
  return {
    lauf_id: lauf.id,
    quelle: lauf.quelle ?? 'miete',
    status: lauf.status,
    stichtag: lauf.stichtag ?? v.stichtag ?? '',
    anzahl: aktiv.length,
    gesamt_gebuehren: aktiv.reduce((s, e) => s + Number(e.gebuehr), 0),
    gesamt_zinsen: aktiv.reduce((s, e) => s + Number(e.zinsen), 0),
    vertraege,
    ohne_lauf: v.ohne_lauf ?? [],
    fehler: v.fehler ?? [],
    abwahl: v.abwahl ?? null,
  }
}

/** Zuordnung eines Fehlertexts zu einer Handlungsempfehlung (Link). */
function fehlerAktion(text: string, objektId: string): { to: string; label: string } | null {
  if (/Bundesland/i.test(text)) return { to: `/objekte/${objektId}`, label: 'Bundesland in der Objektpflege eintragen' }
  if (/Basiszins/i.test(text)) return { to: '/buchhaltung/basiszinssaetze', label: 'Basiszinssätze pflegen' }
  if (/Schuldner/i.test(text)) return { to: `/objekte/${objektId}`, label: 'Schuldnertyp am Mietvertrag in der Objektpflege eintragen' }
  return null
}

// ---------------------------------------------------------------------------
// Anzeige-Bausteine
// ---------------------------------------------------------------------------

function ZinsDetail({ zeilen }: { zeilen: MietMahnZinsZeile[] }) {
  if (zeilen.length === 0) return <div className="text-xs text-gray-400">Kein Zinsdetail vorhanden.</div>
  return (
    <div className="space-y-3">
      {zeilen.map(z => (
        <div key={z.haupt_sollstellung_id} className="text-xs">
          <div className="font-medium text-gray-700">
            {z.opos_nr} · Periode {PERIODE(z.periode)} · Verzug ab {DATUM(z.verzug_ab)} · Zins kumuliert {EUR(z.zins_kumuliert)}
            {' '}· bereits erhoben {EUR(z.bereits_erhoben)} · neu <span className="font-semibold">{EUR(z.betrag)}</span>
          </div>
          <table className="mt-1 w-full" aria-label={`Zinssegmente ${z.opos_nr}`}>
            <thead>
              <tr className="text-gray-500">
                <th className="text-left font-medium pr-3">von</th>
                <th className="text-left font-medium pr-3">bis</th>
                <th className="text-right font-medium pr-3">Rest</th>
                <th className="text-right font-medium pr-3">Satz</th>
                <th className="text-right font-medium">Tage</th>
              </tr>
            </thead>
            <tbody>
              {z.segmente.map((s, i) => (
                <tr key={i} className="border-t border-gray-100">
                  <td className="pr-3 py-0.5 whitespace-nowrap">{DATUM(s.von)}</td>
                  <td className="pr-3 whitespace-nowrap" title="Ende exklusiv">{DATUM(s.bis)}</td>
                  <td className="pr-3 text-right tabular-nums">{EUR(s.rest)}</td>
                  <td className="pr-3 text-right tabular-nums" title={`Basiszins ${PROZENT(s.basiszins)}`}>{PROZENT(s.satz)}</td>
                  <td className="text-right tabular-nums">{s.tage}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  )
}

function PostenListe({
  vertrag, editierbar, abgewaehltePosten, onTogglePosten,
}: {
  vertrag: MietMahnVertrag
  editierbar: boolean
  abgewaehltePosten: Set<string>
  onTogglePosten: (id: string) => void
}) {
  return (
    <table className="w-full text-xs" aria-label={`Posten ${vertrag.empfaenger}`}>
      <thead>
        <tr className="text-gray-500">
          {editierbar && <th className="text-left font-medium pr-3 w-16">mahnen</th>}
          <th className="text-left font-medium pr-3">OPOS-Nr.</th>
          <th className="text-left font-medium pr-3">Bezeichnung</th>
          <th className="text-left font-medium pr-3">Fällig</th>
          <th className="text-left font-medium pr-3">Verzug ab</th>
          <th className="text-right font-medium pr-3">Ursprung</th>
          <th className="text-right font-medium pr-3">Offen</th>
          <th className="text-right font-medium">bisherige Stufe</th>
        </tr>
      </thead>
      <tbody>
        {vertrag.posten.map(p => {
          const haupt = p.art === 'hauptforderung'
          const ausgeschlossen = abgewaehltePosten.has(p.ref_id) || vertrag.ausgeschlossene_posten.includes(p.ref_id)
          return (
            <tr key={p.ref_id} className={`border-t border-gray-100 ${ausgeschlossen ? 'text-gray-400 line-through' : ''}`}>
              {editierbar && (
                <td className="pr-3 py-0.5">
                  {haupt ? (
                    <input
                      type="checkbox" aria-label={`Posten ${p.opos_nr} mahnen`}
                      checked={!abgewaehltePosten.has(p.ref_id)} onChange={() => onTogglePosten(p.ref_id)}
                    />
                  ) : (
                    <span className="text-gray-300" title="Nebenforderungen können nicht abgewählt werden">–</span>
                  )}
                </td>
              )}
              <td className="pr-3 font-mono text-blue-700">{p.opos_nr}</td>
              <td className="pr-3">
                {p.bezeichnung}
                {!haupt && (
                  <span className="ml-1 text-[10px] text-rose-700">({p.art === 'zinsen' ? 'Verzugszinsen' : 'Gebühr'})</span>
                )}
                {!editierbar && vertrag.ausgeschlossene_posten.includes(p.ref_id) && (
                  <span className="ml-1 text-[10px] no-underline text-gray-500">abgewählt</span>
                )}
              </td>
              <td className="pr-3 whitespace-nowrap">{DATUM(p.faellig_am)}</td>
              <td className="pr-3 whitespace-nowrap">{DATUM(p.verzug_ab)}</td>
              <td className="pr-3 text-right tabular-nums">{EUR(p.betrag_ursprung)}</td>
              <td className="pr-3 text-right tabular-nums">{EUR(p.betrag_offen)}</td>
              <td className="text-right tabular-nums">{p.mahnstufe}</td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}

function VertragZeilen({
  vertrag, editierbar, kontoAbgewaehlt, onToggleKonto, abgewaehltePosten, onTogglePosten,
}: {
  vertrag: MietMahnVertrag
  editierbar: boolean
  kontoAbgewaehlt: boolean
  onToggleKonto: () => void
  abgewaehltePosten: Set<string>
  onTogglePosten: (id: string) => void
}) {
  const [postenOffen, setPostenOffen] = useState(false)
  const [zinsOffen, setZinsOffen] = useState(false)
  const abgewaehlt = vertrag.abgewaehlt || kontoAbgewaehlt
  const hinweise = hinweisZeilen(vertrag.hinweise, vertrag.hinweis_texte)

  return (
    <>
      <tr className={`border-t align-top ${abgewaehlt ? 'text-gray-400 bg-gray-50' : ''}`} data-testid={`vertrag-${vertrag.personenkonto_id}`}>
        {editierbar && (
          <td className="px-3 py-2">
            <input
              type="checkbox" aria-label={`${vertrag.empfaenger} mahnen`}
              checked={!kontoAbgewaehlt} onChange={onToggleKonto}
            />
          </td>
        )}
        <td className="px-3 py-2">
          <div className={abgewaehlt ? 'line-through' : 'font-medium text-gray-900'}>{vertrag.empfaenger}</div>
          {vertrag.abgewaehlt && (
            <div className="text-xs text-gray-500">abgewählt{vertrag.abwahl_grund ? `: ${vertrag.abwahl_grund}` : ''}</div>
          )}
        </td>
        <td className="px-3 py-2 whitespace-nowrap">{vertrag.mahnstufe}. Mahnung</td>
        <td className="px-3 py-2 whitespace-nowrap">
          <button
            type="button" aria-expanded={postenOffen} className="text-blue-600 hover:underline text-xs"
            onClick={() => setPostenOffen(o => !o)}
          >
            {vertrag.posten.length} Posten {postenOffen ? '▾' : '▸'}
          </button>
        </td>
        <td className="px-3 py-2 text-right tabular-nums">
          {EUR(vertrag.hauptforderung_offen)}
          {Number(vertrag.nebenforderung_offen) > 0 && (
            <div className="text-[10px] text-gray-500">+ alte Nebenforderungen {EUR(vertrag.nebenforderung_offen)}</div>
          )}
        </td>
        <td className="px-3 py-2 text-right tabular-nums">{EUR(vertrag.gebuehr)}</td>
        <td className="px-3 py-2 text-right tabular-nums">
          {EUR(vertrag.zinsen)}
          <div>
            <button
              type="button" aria-expanded={zinsOffen} className="text-blue-600 hover:underline text-[11px]"
              onClick={() => setZinsOffen(o => !o)}
            >
              Zinsdetail {zinsOffen ? '▾' : '▸'}
            </button>
          </div>
        </td>
        <td className="px-3 py-2 text-right tabular-nums font-semibold">{EUR(vertrag.gesamtforderung)}</td>
        <td className="px-3 py-2">
          {hinweise.length === 0 ? <span className="text-gray-300">–</span> : (
            <ul className="space-y-1">
              {hinweise.map(h => (
                <li
                  key={h.code}
                  className={`border rounded px-1.5 py-0.5 text-[11px] ${HINWEIS_FARBE[h.code] ?? 'bg-gray-50 text-gray-700 border-gray-200'}`}
                  title={h.code}
                >
                  {h.text}
                </li>
              ))}
            </ul>
          )}
        </td>
      </tr>
      {postenOffen && (
        <tr className="bg-gray-50/60">
          <td colSpan={editierbar ? 9 : 8} className="px-6 py-2">
            <PostenListe
              vertrag={vertrag} editierbar={editierbar && !kontoAbgewaehlt}
              abgewaehltePosten={abgewaehltePosten} onTogglePosten={onTogglePosten}
            />
          </td>
        </tr>
      )}
      {zinsOffen && (
        <tr className="bg-gray-50/60">
          <td colSpan={editierbar ? 9 : 8} className="px-6 py-2">
            <ZinsDetail zeilen={vertrag.zins_detail} />
          </td>
        </tr>
      )}
    </>
  )
}

function ProtokollAnzeige({ ergebnis }: { ergebnis: MietMahnAusfuehrung }) {
  return (
    <section aria-label="Ergebnis der Ausführung" className="space-y-3">
      <h2 className="font-semibold text-gray-800">Ergebnis der Ausführung</h2>
      <div className="flex flex-wrap gap-2 text-sm">
        <span className="px-2 py-1 rounded bg-green-100 text-green-800">gemahnt: {ergebnis.ok}</span>
        <span className="px-2 py-1 rounded bg-amber-100 text-amber-800">übersprungen: {ergebnis.uebersprungen}</span>
        <span className="px-2 py-1 rounded bg-red-100 text-red-700">Fehler: {ergebnis.fehler}</span>
        <span className="px-2 py-1 rounded bg-gray-100 text-gray-600">abgewählt: {ergebnis.abgewaehlt}</span>
      </div>
      <div className="bg-blue-50 border border-blue-200 rounded px-4 py-3 text-sm text-blue-900">
        Die Mahnschreiben liegen als Entwurf vor; der Versand erfolgt erst nach Freigabe des Schreibens im{' '}
        <Link to="/korrespondenz/postausgang" className="underline">Postausgang</Link>.
      </div>
      <div className="border rounded-lg bg-white overflow-x-auto">
        <table className="w-full text-sm" aria-label="Protokoll">
          <thead className="bg-gray-50 border-b">
            <tr>
              <th className={th}>Mieter</th>
              <th className={th}>Status</th>
              <th className={th}>Text</th>
            </tr>
          </thead>
          <tbody>
            {ergebnis.protokoll.map((z, i) => {
              const geaendert = z.status === 'uebersprungen' && /geändert seit Freigabe/i.test(z.text)
              return (
                <tr key={`${z.personenkonto_id}-${i}`} className={`border-t ${geaendert ? 'bg-amber-50' : ''}`}>
                  <td className="px-3 py-2">{z.empfaenger}</td>
                  <td className="px-3 py-2">
                    <span className={`inline-flex px-1.5 py-0.5 rounded text-xs font-medium ${PROTOKOLL_FARBE[z.status] ?? 'bg-gray-100'}`}>
                      {PROTOKOLL_LABEL[z.status] ?? z.status}
                    </span>
                  </td>
                  <td className={`px-3 py-2 whitespace-pre-line ${geaendert ? 'font-semibold text-amber-900' : ''}`}>
                    {z.text}
                    {z.status === 'gemahnt' && z.gebuehr != null && (
                      <span className="ml-2 text-xs text-gray-500">
                        Gebühr {EUR(z.gebuehr)}, Zinsen {EUR(z.zinsen)}
                      </span>
                    )}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

// ---------------------------------------------------------------------------
// Seite
// ---------------------------------------------------------------------------

export function MietMahnwesen() {
  const qc = useQueryClient()
  const objektId = useObjektStore(s => s.selectedId)
  const objektTyp = useObjektStore(s => s.selectedTyp)
  const [stichtag, setStichtag] = useState(heuteLokal())
  const [ergebnis, setErgebnis] = useState<MietMahnSimulation | null>(null)
  const [protokoll, setProtokoll] = useState<MietMahnAusfuehrung | null>(null)
  const [abwahlKonten, setAbwahlKonten] = useState<Set<string>>(new Set())
  const [abwahlPosten, setAbwahlPosten] = useState<Set<string>>(new Set())
  const [bestaetigen, setBestaetigen] = useState(false)
  const [fehler, setFehler] = useState<string | null>(null)

  const istMietobjekt = !objektTyp || objektTyp === 'ZH' || objektTyp === 'SEV'
  const aktiv = !!objektId && istMietobjekt

  const laeufeQuery = useQuery({
    queryKey: ['miet-mahnlaeufe', objektId],
    queryFn: () => mietMahnwesenApi.laeufe(objektId!),
    enabled: aktiv,
  })

  // Proaktiver Bereitschaftscheck (rein lesend); ein Ladefehler zeigt einfach kein Banner.
  const statusQuery = useQuery({
    queryKey: ['miet-mahnlauf-status'],
    queryFn: () => mietMahnwesenApi.status(),
    enabled: aktiv,
    retry: false,
  })

  function nachAenderung() {
    qc.invalidateQueries({ queryKey: ['miet-mahnlaeufe'] })
  }
  function bei<T>(fn: (daten: T) => void) {
    return {
      onSuccess: (daten: T) => { setFehler(null); fn(daten); nachAenderung() },
      onError: (e: unknown) => setFehler(apiFehler(e, 'Aktion fehlgeschlagen.')),
    }
  }

  const simulieren = useMutation({
    mutationFn: () => mietMahnwesenApi.simuliere(objektId!, stichtag || undefined),
    ...bei<MietMahnSimulation>(daten => {
      setErgebnis(daten)
      setProtokoll(null)
      setAbwahlKonten(new Set())
      setAbwahlPosten(new Set())
    }),
  })
  const freigeben = useMutation({
    mutationFn: () => {
      const konten = [...abwahlKonten]
      // Posten abgewählter Mieterkonten sind ohnehin nicht Teil des Laufs.
      const posten = [...abwahlPosten].filter(id => {
        const v = ergebnis?.vertraege.find(x => x.posten.some(p => p.ref_id === id))
        return !!v && !abwahlKonten.has(v.personenkonto_id)
      })
      return mietMahnwesenApi.freigeben(ergebnis!.lauf_id, {
        abgewaehlte_personenkonto_ids: konten, abgewaehlte_posten_ids: posten,
      })
    },
    ...bei<MietMahnSimulation>(daten => {
      setErgebnis(daten)
      setAbwahlKonten(new Set())
      setAbwahlPosten(new Set())
    }),
  })
  const ausfuehren = useMutation({
    mutationFn: () => mietMahnwesenApi.ausfuehren(ergebnis!.lauf_id),
    onSuccess: (daten: MietMahnAusfuehrung) => {
      setFehler(null)
      setBestaetigen(false)
      setProtokoll(daten)
      setErgebnis(null)
      nachAenderung()
      // Buchungen/Schreiben sind entstanden: abhängige Ansichten neu laden.
      for (const key of ['mahnungen', 'kontoauszug', 'personenkonten-saldo', 'miet-sollstellungen', 'miet-offene-posten']) {
        qc.invalidateQueries({ queryKey: [key] })
      }
    },
    onError: (e: unknown) => {
      setBestaetigen(false)
      setFehler(apiFehler(e, 'Ausführung fehlgeschlagen.'))
    },
  })
  const verwerfen = useMutation({
    mutationFn: () => mietMahnwesenApi.verwerfen(ergebnis!.lauf_id),
    ...bei<unknown>(() => {
      setErgebnis(null)
      setAbwahlKonten(new Set())
      setAbwahlPosten(new Set())
    }),
  })

  if (!objektId) {
    return <div className="p-6 text-gray-500">Bitte zuerst ein Objekt in der Seitenleiste auswählen.</div>
  }
  if (!istMietobjekt) {
    return (
      <div className="p-6 text-gray-500">
        Das Mahnwesen Mieter ist nur für Zinshaus- (ZH) und SEV-Objekte verfügbar. Für WEG-Objekte gilt das Mahnwesen der Eigentümer.
      </div>
    )
  }

  const toggle = (menge: Set<string>, setze: (s: Set<string>) => void, id: string) => {
    const neu = new Set(menge)
    if (neu.has(id)) neu.delete(id)
    else neu.add(id)
    setze(neu)
  }

  const laeuft = simulieren.isPending || freigeben.isPending || ausfuehren.isPending || verwerfen.isPending
  const editierbar = ergebnis?.status === 'simulation'
  const kannAusfuehren = ergebnis?.status === 'freigegeben'
  const gateFehler = istGateFehler(fehler)
  const laeufe = laeufeQuery.data ?? []

  const tabellenSpalten = editierbar ? 9 : 8

  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-bold text-gray-900">Mahnwesen Mieter</h1>

      <div className="bg-amber-50 border border-amber-300 rounded px-4 py-3 text-sm text-amber-900">
        {MIET_MAHN_RECHTSHINWEIS}
      </div>

      <MietMahnStatusBanner status={statusQuery.data} />

      <div className="bg-white border rounded-lg p-4 flex flex-wrap items-end gap-4">
        <div>
          <label htmlFor="mm-stichtag" className="block text-sm text-gray-600 mb-1">Stichtag</label>
          <input
            id="mm-stichtag" type="date" value={stichtag} max={heuteLokal()}
            onChange={e => setStichtag(e.target.value)}
            className="rounded border border-gray-300 px-2.5 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-primary-400"
          />
        </div>
        <Button onClick={() => { setFehler(null); simulieren.mutate() }} disabled={!stichtag || laeuft}>
          {simulieren.isPending ? 'Berechne…' : 'Mahnvorschlag erstellen'}
        </Button>
        <p className="text-xs text-gray-500 pb-2">
          Der Vorschlag bucht nichts; erst „Ausführen“ nach der Freigabe erzeugt Forderungen und Schreiben.
        </p>
      </div>

      {fehler && (
        <div role="alert" className="bg-red-50 border border-red-200 rounded p-3 text-sm text-red-700 space-y-1">
          {gateFehler && <div className="font-semibold">{MIET_MAHN_GATE_TITEL}</div>}
          <div className="whitespace-pre-line">{fehler}</div>
          {gateFehler && <div className="text-red-800">{MIET_MAHN_GATE_HINWEIS}</div>}
        </div>
      )}

      {ergebnis && (
        <section className="space-y-3" aria-label="Mahnvorschlag">
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="font-semibold text-gray-800">Mahnvorschlag zum {DATUM(ergebnis.stichtag)}</h2>
            <span className={`inline-flex px-2 py-0.5 rounded text-xs font-medium ${LAUF_STATUS_FARBE[ergebnis.status] ?? 'bg-gray-100'}`}>
              {LAUF_STATUS_LABEL[ergebnis.status] ?? ergebnis.status}
            </span>
            <span className="text-sm text-gray-600">
              {ergebnis.anzahl} Mahnung(en) · Gebühren {EUR(ergebnis.gesamt_gebuehren)} · Zinsen {EUR(ergebnis.gesamt_zinsen)}
            </span>
          </div>

          <div className="border rounded-lg bg-white overflow-x-auto">
            <table className="w-full text-sm" aria-label="Mahnvorschlag je Vertrag">
              <thead className="bg-gray-50 border-b">
                <tr>
                  {editierbar && <th className={th}>Mahnen</th>}
                  <th className={th}>Mieter</th>
                  <th className={th}>Stufe</th>
                  <th className={th}>Posten</th>
                  <th className={thR}>Hauptforderung</th>
                  <th className={thR}>Gebühr</th>
                  <th className={thR}>Zinsen</th>
                  <th className={thR}>Gesamtforderung</th>
                  <th className={th}>Hinweise</th>
                </tr>
              </thead>
              <tbody>
                {ergebnis.vertraege.length === 0 ? (
                  <tr>
                    <td colSpan={tabellenSpalten} className="text-center py-8 text-gray-400">Kein Mieter mahnbar.</td>
                  </tr>
                ) : ergebnis.vertraege.map(v => (
                  <VertragZeilen
                    key={v.personenkonto_id} vertrag={v} editierbar={editierbar}
                    kontoAbgewaehlt={abwahlKonten.has(v.personenkonto_id)}
                    onToggleKonto={() => toggle(abwahlKonten, setAbwahlKonten, v.personenkonto_id)}
                    abgewaehltePosten={abwahlPosten}
                    onTogglePosten={id => toggle(abwahlPosten, setAbwahlPosten, id)}
                  />
                ))}
              </tbody>
            </table>
          </div>

          <div className="flex flex-wrap gap-2">
            {editierbar && (
              <Button onClick={() => { setFehler(null); freigeben.mutate() }} disabled={laeuft || ergebnis.vertraege.length === 0}>
                {freigeben.isPending ? 'Gebe frei…' : 'Freigeben'}
              </Button>
            )}
            {kannAusfuehren && (
              <Button onClick={() => { setFehler(null); setBestaetigen(true) }} disabled={laeuft}>
                Ausführen
              </Button>
            )}
            <Button variant="secondary" onClick={() => { setFehler(null); verwerfen.mutate() }} disabled={laeuft}>
              {verwerfen.isPending ? 'Verwerfe…' : 'Verwerfen'}
            </Button>
          </div>

          {ergebnis.ohne_lauf.length > 0 && (
            <section aria-label="Ohne Mahnlauf">
              <h3 className="font-semibold text-gray-800 mb-2">Ohne Mahnlauf</h3>
              <div className="border rounded-lg bg-white overflow-x-auto">
                <table className="w-full text-sm" aria-label="Ohne Mahnlauf">
                  <thead className="bg-gray-50 border-b">
                    <tr>
                      <th className={th}>Mieter</th>
                      <th className={thR}>Hauptforderung</th>
                      <th className={th}>Hinweise</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ergebnis.ohne_lauf.map(o => (
                      <tr key={o.personenkonto_id} className="border-t align-top">
                        <td className="px-3 py-2">{o.empfaenger}</td>
                        <td className="px-3 py-2 text-right tabular-nums">{EUR(o.hauptforderung_offen)}</td>
                        <td className="px-3 py-2">
                          <ul className="space-y-1">
                            {hinweisZeilen(o.hinweise, o.hinweis_texte).map(h => (
                              <li
                                key={h.code}
                                className={`border rounded px-1.5 py-0.5 text-[11px] ${HINWEIS_FARBE[h.code] ?? 'bg-gray-50 text-gray-700 border-gray-200'}`}
                                title={h.code}
                              >
                                {h.text}
                              </li>
                            ))}
                          </ul>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {ergebnis.fehler.length > 0 && (
            <section aria-label="Fehler">
              <h3 className="font-semibold text-red-700 mb-2">Fehler</h3>
              <ul className="space-y-2">
                {ergebnis.fehler.map(f => {
                  const aktion = fehlerAktion(f.fehler, objektId)
                  return (
                    <li key={f.personenkonto_id} className="bg-red-50 border border-red-200 rounded px-3 py-2 text-sm text-red-800">
                      <span className="font-medium">{f.empfaenger}:</span>{' '}
                      <span className="whitespace-pre-line">{f.fehler}</span>
                      {aktion && (
                        <div className="mt-1">
                          <Link to={aktion.to} className="underline text-red-900">{aktion.label}</Link>
                        </div>
                      )}
                    </li>
                  )
                })}
              </ul>
            </section>
          )}
        </section>
      )}

      {protokoll && <ProtokollAnzeige ergebnis={protokoll} />}

      <section aria-label="Bisherige Mahnläufe">
        <h2 className="font-semibold text-gray-800 mb-2">Bisherige Mahnläufe</h2>
        {laeufeQuery.isError && (
          <FehlerText text={apiFehler(laeufeQuery.error, 'Mahnläufe konnten nicht geladen werden.')} />
        )}
        {laeufeQuery.isLoading ? (
          <div className="text-sm text-gray-500">Lade Mahnläufe…</div>
        ) : (
          <div className="border rounded-lg bg-white overflow-x-auto">
            <table className="w-full text-sm" aria-label="Mahnläufe">
              <thead className="bg-gray-50 border-b">
                <tr>
                  <th className={th}>Erstellt</th>
                  <th className={th}>Stichtag</th>
                  <th className={th}>Status</th>
                  <th className={thR}>Mahnungen</th>
                  <th className={thR}>Gebühren</th>
                  <th className={thR}>Zinsen</th>
                  <th className={th}></th>
                </tr>
              </thead>
              <tbody>
                {laeufe.length === 0 ? (
                  <tr><td colSpan={7} className="text-center py-6 text-gray-400">Noch keine Mahnläufe</td></tr>
                ) : laeufe.map(l => (
                  <tr key={l.id} className="border-t">
                    <td className="px-3 py-2 whitespace-nowrap">{DATUM(l.erstellt_am)}</td>
                    <td className="px-3 py-2 whitespace-nowrap">{DATUM(l.stichtag)}</td>
                    <td className="px-3 py-2">
                      <span className={`inline-flex px-1.5 py-0.5 rounded text-xs font-medium ${LAUF_STATUS_FARBE[l.status] ?? 'bg-gray-100'}`}>
                        {LAUF_STATUS_LABEL[l.status] ?? l.status}
                      </span>
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">{l.anzahl_mahnungen}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{EUR(l.gesamt_gebuehren)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{EUR(l.gesamt_zinsen)}</td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      {(l.status === 'simulation' || l.status === 'freigegeben') && (
                        <button
                          type="button" className="text-xs text-blue-600 hover:underline"
                          onClick={() => { setFehler(null); setProtokoll(null); setAbwahlKonten(new Set()); setAbwahlPosten(new Set()); setErgebnis(simulationAusLauf(l)) }}
                        >
                          Fortsetzen
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {bestaetigen && (
        <DialogRahmen
          titel="Mahnlauf ausführen"
          onClose={() => setBestaetigen(false)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setBestaetigen(false)}>Abbrechen</Button>
              <Button disabled={ausfuehren.isPending} onClick={() => ausfuehren.mutate()}>
                {ausfuehren.isPending ? 'Führe aus…' : 'Jetzt ausführen'}
              </Button>
            </>
          }
        >
          <p className="text-sm text-gray-700">{MIET_MAHN_AUSFUEHREN_TEXT}</p>
          {ergebnis && (
            <p className="text-sm text-gray-600">
              {ergebnis.anzahl} Mahnung(en) · Gebühren {EUR(ergebnis.gesamt_gebuehren)} · Zinsen {EUR(ergebnis.gesamt_zinsen)}
            </p>
          )}
        </DialogRahmen>
      )}
    </div>
  )
}
