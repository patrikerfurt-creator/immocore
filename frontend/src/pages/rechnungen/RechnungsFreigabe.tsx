/**
 * Rechnungsfreigabe — Stufe 2 (Umbau v1.1, Spec Kap. 5.2 / 9).
 *
 * Liste aller Rechnungen `zur_freigabe`, für die der eingeloggte User laut
 * objektbasierten zahlungsfreigabe_grenzen zuständig ist. Der Freigeber darf
 * das Sachkonto korrigieren; der Button „Freigabe" (ehem. „Sachkonto
 * speichern") speichert die Korrektur UND schließt die Freigabe ab.
 * Bei geändertem Konto: Match-Regel-Dialog (Ja/Nein) — nur „Ja" lernt.
 *
 * Zweiter Block: eingereichte WKZ-Vorlagen (wiederkehrende Zahlungen). Eine aus
 * einem Beleg angelegte WKZ nimmt die Rechnung aus dem normalen Zahlweg —
 * freigegeben wird deshalb hier die Vorlage (Bewertung über den Jahresbetrag).
 */
import { useCallback, useEffect, useState } from 'react'
import { rechnungenApi } from '../../api/rechnungen'
import { buchhaltungApi } from '../../api/buchhaltung'
import { objekteApi } from '../../api/objekte'
import { wkzApi, type WKZVorlageFreigabe } from '../../api/wkz'
import type { Konto, RechnungList } from '../../types'
import { Ampelpunkt } from './Ampel'
import { VorsteuerFreigabeDialog } from './VorsteuerFreigabeDialog'
import { istVorsteuerObjekt, vorsteuerBadgeText } from './vorsteuerHilfen'
import { istZhSev } from '../buchhaltung/ustVoranmeldungHilfen'

const RHYTHMUS_LABEL: Record<string, string> = {
  monatlich: 'monatlich',
  zweimonatlich: 'zweimonatlich',
  quartalsweise: 'quartalsweise',
  halbjaehrlich: 'halbjährlich',
  jaehrlich: 'jährlich',
  frei: 'frei (manuell)',
}

function eur(wert: string | null): string {
  if (wert == null) return '—'
  return `${Number(wert).toLocaleString('de-DE', { minimumFractionDigits: 2 })} €`
}

// Konten werden je Objekt UND Wirtschaftsjahr vorgehalten — dieselbe Kontonummer
// existiert pro Jahr einmal, und ein Beleg braucht das Konto seines Jahres.
function schluessel(objektId: string, jahr: string): string {
  return `${objektId}|${jahr}`
}

function istAufwandskonto(k: Konto): boolean {
  const nr = Number(k.kontonummer)
  return k.aktiv && k.kontoart !== 'summierung' && (k.direktes_buchen || (nr >= 50000 && nr <= 55999))
}

export default function RechnungsFreigabe() {
  const [rows, setRows] = useState<RechnungList[]>([])
  const [kontenByObjekt, setKontenByObjekt] = useState<Record<string, Konto[]>>({})
  const [auswahl, setAuswahl] = useState<Record<string, string>>({})   // rechnungId → kontoId
  const [loading, setLoading] = useState(true)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)
  const [kontenFehler, setKontenFehler] = useState<string | null>(null)
  const [wkzRows, setWkzRows] = useState<WKZVorlageFreigabe[]>([])
  const [wkzFehler, setWkzFehler] = useState<string | null>(null)
  // Vorsteuer (Stufe 5b-3): Objekte ZH/SEV mit Umsatzsteuer -> Freigabe läuft über den Vorsteuer-Dialog.
  const [vorsteuerObjekte, setVorsteuerObjekte] = useState<Record<string, boolean>>({})
  const [vorsteuerDialog, setVorsteuerDialog] = useState<
    { rechnung: RechnungList; basis: { aufwandskonto_id?: string; lernen?: boolean } } | null
  >(null)

  // Welche der Objekte sind ZH/SEV MIT Umsatzsteuer? Objekt-Liste liefert den Typ, nur dort wird das Detail
  // (umsatzsteuer_pflichtig) geladen. Schlägt das fehl, bleibt der bisherige Freigabeweg (das Backend meldet dann
  // die fehlende Vorsteuer-Entscheidung als Fehlertext).
  const ladeVorsteuerObjekte = useCallback((rechnungen: RechnungList[]) => {
    const ids = Array.from(new Set(rechnungen.map(r => r.objekt_id).filter((x): x is string => !!x)))
    if (ids.length === 0) return
    objekteApi.list()
      .then(liste => {
        ids.filter(id => istZhSev(liste.find(o => o.id === id)?.objekt_typ)).forEach(id => {
          objekteApi.get(id)
            .then(o => setVorsteuerObjekte(prev => ({ ...prev, [id]: istVorsteuerObjekt(o.objekt_typ, o.umsatzsteuer_pflichtig) })))
            .catch(() => {})
        })
      })
      .catch(() => {})
  }, [])

  const laden = useCallback(() => {
    setLoading(true)
    setKontenFehler(null)
    rechnungenApi.freigabeListe()
      .then(data => {
        setRows(data)
        ladeVorsteuerObjekte(data)
        setAuswahl(Object.fromEntries(data.map(r => [r.id, r.aufwandskonto_id ?? ''])))
        // Aufwandskonten je Objekt UND Rechnungsjahr laden.
        // Konten sind jahresgebunden: ohne Jahr liefert die API die Konten des
        // laufenden Wirtschaftsjahres, waehrend die Vorkontierung auf das Konto
        // des Belegjahres zeigt. Das <select> faende seinen Wert dann nicht.
        const kombis = new Map<string, { oid: string; jahr: string }>()
        data.forEach(r => {
          if (!r.objekt_id) return
          const jahr = /^\d{4}-/.test(r.rechnungsdatum ?? '') ? r.rechnungsdatum!.slice(0, 4) : ''
          kombis.set(schluessel(r.objekt_id, jahr), { oid: r.objekt_id, jahr })
        })
        kombis.forEach(({ oid, jahr }, key) => {
          buchhaltungApi.konten(oid, jahr ? { jahr } : undefined)
            .then(ks => setKontenByObjekt(prev => ({ ...prev, [key]: ks.filter(istAufwandskonto) })))
            // Fehler nicht verschlucken: ohne Hinweis sieht ein fehlgeschlagener
            // Request genauso aus wie eine leere Kontenliste.
            .catch(() => setKontenFehler(
              `Aufwandskonten konnten nicht geladen werden${jahr ? ` (Wirtschaftsjahr ${jahr})` : ''}. `
              + 'Die Kontoauswahl bleibt leer — bitte die Seite neu laden.'))
        })
      })
      .catch(() => setFehler('Freigabe-Liste konnte nicht geladen werden.'))
      .finally(() => setLoading(false))
  }, [ladeVorsteuerObjekte])

  const wkzLaden = useCallback(() => {
    wkzApi.freigabeListe()
      .then(setWkzRows)
      .catch(() => setWkzFehler('WKZ-Freigabeliste konnte nicht geladen werden.'))
  }, [])

  useEffect(() => { laden(); wkzLaden() }, [laden, wkzLaden])

  const wkzFreigeben = async (v: WKZVorlageFreigabe) => {
    setBusyId(v.id); setWkzFehler(null)
    try {
      await wkzApi.vorlageFreigeben(v.id)
      wkzLaden()
    } catch (e) {
      const msg = (e as { response?: { data?: { detail?: string } } }).response?.data?.detail
      setWkzFehler(msg ?? 'Freigabe der WKZ-Vorlage fehlgeschlagen.')
    } finally { setBusyId(null) }
  }

  const wkzAblehnen = async (v: WKZVorlageFreigabe) => {
    const grund = window.prompt('Begründung der Ablehnung (Vorlage geht zurück in den Entwurf):')
    if (grund == null) return
    setBusyId(v.id); setWkzFehler(null)
    try {
      await wkzApi.vorlageAblehnen(v.id, grund)
      wkzLaden()
    } catch (e) {
      const msg = (e as { response?: { data?: { detail?: string } } }).response?.data?.detail
      setWkzFehler(msg ?? 'Ablehnen fehlgeschlagen.')
    } finally { setBusyId(null) }
  }

  const freigeben = async (r: RechnungList) => {
    const istSplit = (r.splits?.length ?? 0) > 0
    const kontoId = auswahl[r.id]
    // Gesplittete Rechnung: die Kontierung steht in den Split-Positionen, ein
    // einzelnes Aufwandskonto ist weder nötig noch wählbar.
    // Sonst: ohne Aufwandskonto (weder gewählt noch gespeichert) keine Freigabe.
    if (!istSplit && !kontoId && !r.aufwandskonto_id) {
      setFehler('Bitte zuerst ein Aufwandskonto wählen.')
      return
    }
    const geaendert = !istSplit && !!kontoId && kontoId !== (r.aufwandskonto_id ?? '')
    let lernen = false
    if (geaendert) {
      // Match-Regel-Rückfrage (Spec 5.3) — nur „Ja" aktualisiert die Regel
      lernen = window.confirm(
        'Zuordnung geändert — Match-Regel für künftige Rechnungen dieses '
        + 'Kreditors aktualisieren?\n\nOK = Ja, Regel aktualisieren · Abbrechen = Nein, nur diese Rechnung',
      )
    }
    const basis = geaendert ? { aufwandskonto_id: kontoId, lernen } : {}
    if (r.objekt_id && vorsteuerObjekte[r.objekt_id]) {
      // ZH/SEV mit Umsatzsteuer: Vorsteuer-Entscheidung im Dialog, dort wird auch freigegeben.
      setFehler(null)
      setVorsteuerDialog({ rechnung: r, basis })
      return
    }
    setBusyId(r.id); setFehler(null)
    try {
      await rechnungenApi.freigeben(r.id, { ...basis })
      laden()
    } catch (e) {
      const msg = (e as { response?: { data?: { error?: string } } }).response?.data?.error
      setFehler(msg ?? 'Freigabe fehlgeschlagen.')
    } finally { setBusyId(null) }
  }

  const ablehnen = async (r: RechnungList) => {
    const grund = window.prompt('Begründung der Ablehnung:')
    if (grund == null) return
    await rechnungenApi.ablehnen(r.id, grund)
    laden()
  }

  return (
    <div className="p-6">
      <h1 className="text-xl font-semibold text-gray-800 mb-4">Rechnungsfreigabe — Stufe 2</h1>
      <h2 className="text-sm font-semibold text-gray-500 uppercase tracking-wide mb-2">Rechnungen</h2>
      {fehler && <div className="mb-3 text-sm text-red-600">{fehler}</div>}
      {kontenFehler && (
        <div className="mb-3 p-2.5 rounded bg-red-50 border border-red-200 text-sm text-red-700">
          ⚠ {kontenFehler}
        </div>
      )}
      {loading ? (
        <div className="text-gray-500 text-sm">Lädt…</div>
      ) : rows.length === 0 ? (
        <div className="text-gray-500 text-sm">Keine Rechnungen zur Freigabe.</div>
      ) : (
        <div className="overflow-x-auto border rounded">
          <table className="min-w-full text-sm">
            <thead className="bg-gray-50 text-gray-600">
              <tr>
                <th className="px-3 py-2 text-left">Ampel</th>
                <th className="px-3 py-2 text-left">Kreditor</th>
                <th className="px-3 py-2 text-left">Rechnungs-Nr.</th>
                <th className="px-3 py-2 text-left">Objekt</th>
                <th className="px-3 py-2 text-right">Betrag</th>
                <th className="px-3 py-2 text-left">Sachkonto (korrigierbar)</th>
                <th className="px-3 py-2 text-right">Aktionen</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(r => {
                const rJahr = /^\d{4}-/.test(r.rechnungsdatum ?? '') ? r.rechnungsdatum!.slice(0, 4) : ''
                const konten = r.objekt_id ? (kontenByObjekt[schluessel(r.objekt_id, rJahr)] ?? []) : []
                const istSplit = (r.splits?.length ?? 0) > 0
                const geaendert = !istSplit && !!auswahl[r.id] && auswahl[r.id] !== (r.aufwandskonto_id ?? '')
                const splitSumme = istSplit
                  ? r.splits.reduce((s, sp) => s + Number(sp.betrag), 0)
                  : 0
                return (
                  <tr key={r.id} className="border-t hover:bg-gray-50">
                    <td className="px-3 py-2"><Ampelpunkt ampel={r.erkennung_ampel} /></td>
                    <td className="px-3 py-2">{r.kreditor_name || r.lieferant_name || '—'}</td>
                    <td className="px-3 py-2 font-mono text-gray-600">{r.rechnungsnummer || '—'}</td>
                    <td className="px-3 py-2 text-gray-600">{r.objekt_bezeichnung ?? '—'}</td>
                    <td className="px-3 py-2 text-right font-mono">
                      {r.betrag_brutto ? `${Number(r.betrag_brutto).toLocaleString('de-DE', { minimumFractionDigits: 2 })} €` : '—'}
                      {r.objekt_id && vorsteuerObjekte[r.objekt_id] && (
                        <span className="block text-xs font-sans text-gray-500" data-testid="freigabe-ust-objekt">
                          {vorsteuerBadgeText(r) ?? 'USt-Objekt: Vorsteuer wählen'}
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2">
                      {istSplit ? (
                        <div className="text-xs">
                          <span className="inline-block mb-1 px-1.5 py-0.5 rounded bg-indigo-100 text-indigo-700 font-medium">
                            gesplittet ({r.splits.length} Positionen)
                          </span>
                          {r.splits.map(sp => (
                            <span key={sp.id} className="flex justify-between gap-3 font-mono text-gray-700">
                              <span>{sp.aufwandskonto_label}</span>
                              <span className="whitespace-nowrap">{eur(sp.betrag)}</span>
                            </span>
                          ))}
                          <span className="flex justify-between gap-3 font-mono text-gray-500 border-t mt-0.5 pt-0.5">
                            <span>Summe</span>
                            <span className="whitespace-nowrap">{eur(String(splitSumme))}</span>
                          </span>
                        </div>
                      ) : (
                        <>
                          <select
                            className={`border rounded px-2 py-1 text-sm w-64 ${geaendert ? 'border-amber-400 bg-amber-50' : ''}`}
                            value={auswahl[r.id] ?? ''}
                            onChange={e => setAuswahl(prev => ({ ...prev, [r.id]: e.target.value }))}
                          >
                            <option value="">— Konto wählen —</option>
                            {konten.map(k => (
                              <option key={k.id} value={k.id}>{k.kontonummer} — {k.kontoname}</option>
                            ))}
                          </select>
                          {geaendert && (
                            <span className="block text-xs text-amber-700 mt-0.5">Konto geändert — beim Freigeben folgt die Match-Regel-Rückfrage</span>
                          )}
                        </>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right whitespace-nowrap">
                      <button onClick={() => rechnungenApi.openPdf(r.id).catch(() => {})}
                              className="text-blue-600 hover:underline mr-3">PDF</button>
                      <button onClick={() => freigeben(r)} disabled={busyId === r.id}
                              className="px-3 py-1 rounded bg-green-600 text-white hover:bg-green-700 disabled:opacity-50 mr-2">
                        Freigabe
                      </button>
                      <button onClick={() => ablehnen(r)} className="text-red-600 hover:underline">Ablehnen</button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {vorsteuerDialog && (
        <VorsteuerFreigabeDialog
          rechnung={vorsteuerDialog.rechnung}
          basis={vorsteuerDialog.basis}
          onClose={() => setVorsteuerDialog(null)}
          onFreigegeben={() => { setVorsteuerDialog(null); laden() }}
        />
      )}

      {/* ------------------------------------------------------------------ */}
      {/* WKZ — wiederkehrende Zahlungen (aus Belegen angelegt)              */}
      {/* ------------------------------------------------------------------ */}
      <h2 className="text-sm font-semibold text-gray-500 uppercase tracking-wide mt-8 mb-2">
        Wiederkehrende Zahlungen (WKZ)
      </h2>
      <p className="text-xs text-gray-500 mb-2">
        Vorlagen aus einer Eingangsrechnung: die Zahlung läuft über die wiederkehrende Zahlung
        statt über die einzelne Rechnung — freigegeben wird deshalb hier die Vorlage
        (Bewertung über den Jahresbetrag).
      </p>
      {wkzFehler && <div className="mb-3 text-sm text-red-600">{wkzFehler}</div>}
      {wkzRows.length === 0 ? (
        <div className="text-gray-500 text-sm">Keine wiederkehrenden Zahlungen zur Freigabe.</div>
      ) : (
        <div className="overflow-x-auto border rounded">
          <table className="min-w-full text-sm">
            <thead className="bg-gray-50 text-gray-600">
              <tr>
                <th className="px-3 py-2 text-left">Kreditor</th>
                <th className="px-3 py-2 text-left">Bezeichnung</th>
                <th className="px-3 py-2 text-left">Objekt</th>
                <th className="px-3 py-2 text-left">Rhythmus / Zahlweg</th>
                <th className="px-3 py-2 text-right">Betrag je Periode</th>
                <th className="px-3 py-2 text-right">Jahresbetrag</th>
                <th className="px-3 py-2 text-left">Sachkonten</th>
                <th className="px-3 py-2 text-left">Beleg</th>
                <th className="px-3 py-2 text-right">Aktionen</th>
              </tr>
            </thead>
            <tbody>
              {wkzRows.map(v => (
                <tr key={v.id} className="border-t hover:bg-gray-50">
                  <td className="px-3 py-2">{v.kreditor_name}</td>
                  <td className="px-3 py-2">
                    {v.bezeichnung}
                    <span className="block text-xs text-gray-500">
                      {v.typ === 'bescheid' ? 'Bescheid' : 'Vertrag'} · ab {new Date(v.gueltig_ab).toLocaleDateString('de-DE')}
                      {v.erstellt_von_name ? ` · erfasst von ${v.erstellt_von_name}` : ''}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-gray-600">{v.objekt_bezeichnung}</td>
                  <td className="px-3 py-2 text-gray-600">
                    {RHYTHMUS_LABEL[v.rhythmus] ?? v.rhythmus}
                    <span className="block text-xs text-gray-500">
                      {v.zahlweg === 'lastschrift' ? 'Lastschrift' : 'Überweisung'}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-right font-mono">{eur(v.betrag_gesamt)}</td>
                  <td className="px-3 py-2 text-right font-mono font-medium">{eur(v.jahresbetrag)}</td>
                  <td className="px-3 py-2 text-xs text-gray-600">
                    {v.splits.map(sp => (
                      <span key={sp.id} className="block font-mono">
                        {sp.kontonummer} · {eur(sp.betrag)}
                      </span>
                    ))}
                  </td>
                  <td className="px-3 py-2">
                    {v.rechnung_id ? (
                      <button onClick={() => rechnungenApi.openPdf(v.rechnung_id!).catch(() => {})}
                              className="text-blue-600 hover:underline">
                        {v.rechnung_nummer || 'PDF'}
                      </button>
                    ) : (
                      <span className="text-gray-400">—</span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-right whitespace-nowrap">
                    <button onClick={() => wkzFreigeben(v)} disabled={busyId === v.id}
                            className="px-3 py-1 rounded bg-green-600 text-white hover:bg-green-700 disabled:opacity-50 mr-2">
                      Freigabe
                    </button>
                    <button onClick={() => wkzAblehnen(v)} disabled={busyId === v.id}
                            className="text-red-600 hover:underline">Ablehnen</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
