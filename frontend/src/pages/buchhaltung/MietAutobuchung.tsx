import { Fragment, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { mietAutobuchungApi, type AutobuchungEntscheid } from '../../api/mietAutobuchung'
import { objekteApi } from '../../api/objekte'
import { apiFehler } from '../../api/fehler'
import { Button } from '../../components/ui/Button'
import { FehlerText } from '../../components/DialogRahmen'
import { useObjektStore } from '../../stores/objekt'
import { istMietobjektOderUnbekannt } from './ustVoranmeldungHilfen'
import { EntscheidDetails, ErgebnisBadge, GruendeListe, autoInputCls, fehlerAus, invalidiereAutobuchung } from './MietAutobuchungBausteine'
import { RueckgaengigDialog, UmbuchenDialog } from './MietAutobuchungDialoge'
import {
  BANNER_KLASSE, ERLEDIGT_HINWEIS, MAX_SAMMEL, REITER, REITER_LEER, ZAHLUNG_STATUS_LABEL, autoDatum, autoEuro, autoZeitpunkt, entscheidAktionen,
  reiterFilter, sammelMeldung, sammelPruefbar, statusBanner, zaehlerWert, type ListenReiter,
} from './mietAutobuchung'
import type { ObjektList } from '../../types'

const th = 'text-left px-3 py-2 text-gray-600 font-medium whitespace-nowrap'
const SICHTBAR_SCHRITT = 100

type DialogZustand = { art: 'rueckgaengig' | 'umbuchen'; entscheid: AutobuchungEntscheid } | null

function ZeilenStatus({ e }: { e: AutobuchungEntscheid }) {
  return (
    <div className="space-y-0.5 text-xs">
      {e.zahlung_status && (
        <div className={e.zahlung_status === 'aktiv' ? 'text-gray-700' : 'text-red-700'} data-testid="autobuchung-zahlung-status">
          {ZAHLUNG_STATUS_LABEL[e.zahlung_status] ?? e.zahlung_status}
        </div>
      )}
      {e.ergebnis === 'gebucht' && (
        <div className={e.geprueft_am ? 'text-green-700' : 'text-amber-700'} data-testid="autobuchung-pruefstatus">
          {e.geprueft_am ? `Geprüft${e.geprueft_von_name ? ` von ${e.geprueft_von_name}` : ''}` : 'Noch nicht geprüft'}
        </div>
      )}
      {e.modus === 'probelauf' && e.abgleich_text && e.ergebnis === 'wuerde_buchen' && (
        <div className="text-gray-600" data-testid="autobuchung-zeile-abgleich">{e.abgleich_text}</div>
      )}
      <div className="text-gray-400">{autoZeitpunkt(e.zuletzt_geprueft_am)}</div>
    </div>
  )
}

/**
 * Seite „Auto-Buchung Mieter“ (Stufe 4f-9c): Prüfliste der automatischen Buchungen und des Probelaufs je Objekt mit Gründen,
 * Tilgungsplan und den Aktionen Geprüft (einzeln/Sammel), Rückgängig und Umbuchen. Die Fachlogik liegt vollständig im Backend.
 */
export function MietAutobuchung() {
  const qc = useQueryClient()
  const [params] = useSearchParams()
  const storeId = useObjektStore(s => s.selectedId)
  const storeTyp = useObjektStore(s => s.selectedTyp)
  const [objektFilter, setObjektFilter] = useState<string>(params.get('objekt') ?? (storeId && istMietobjektOderUnbekannt(storeTyp) ? storeId : ''))
  const [reiter, setReiter] = useState<ListenReiter>('pruefen')
  const [auswahl, setAuswahl] = useState<Set<string>>(new Set())
  const [offen, setOffen] = useState<Set<string>>(new Set())
  const [sichtbar, setSichtbar] = useState(SICHTBAR_SCHRITT)
  const [dialog, setDialog] = useState<DialogZustand>(null)
  const [meldung, setMeldung] = useState<string | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)
  const [hinweis, setHinweis] = useState<string | null>(null)

  const objekte = useQuery({ queryKey: ['objekte-sidebar'], queryFn: objekteApi.list })
  const mietobjekte = ((objekte.data ?? []) as ObjektList[]).filter(o => o.objekt_typ === 'ZH' || o.objekt_typ === 'SEV')
  const objektName = (id: string) => {
    const o = mietobjekte.find(x => x.id === id)
    return o ? `${o.objektnummer} ${o.bezeichnung}` : ''
  }
  const objektId = objektFilter || undefined

  const liste = useQuery({
    queryKey: ['miet-autobuchung', 'entscheide', reiter, objektFilter],
    queryFn: () => mietAutobuchungApi.entscheide(reiterFilter(reiter, objektId)),
  })
  const zaehler = useQuery({
    queryKey: ['miet-autobuchung', 'zaehler', objektFilter || 'alle'],
    queryFn: () => mietAutobuchungApi.zaehler(objektId),
  })
  const laeufe = useQuery({
    queryKey: ['miet-autobuchung', 'laeufe', objektFilter || 'alle'],
    queryFn: () => mietAutobuchungApi.laeufe(objektId ? { objekt: objektId } : undefined),
  })
  const status = useQuery({
    queryKey: ['miet-autobuchung', 'status', objektFilter],
    queryFn: () => mietAutobuchungApi.status(objektFilter),
    enabled: !!objektFilter,
  })

  const zeilen = liste.data ?? []
  const pruefbar = zeilen.filter(sammelPruefbar)
  // Auswahl nur, solange die Zeile noch prüfbar in der aktuellen Liste steht (nach dem Neuladen fallen erledigte heraus).
  const gueltigeAuswahl = pruefbar.filter(e => auswahl.has(e.id)).map(e => e.id)
  const anzahlUngeprueft = zaehlerWert(zaehler.data)

  const geprueftMut = useMutation({
    mutationFn: (id: string) => mietAutobuchungApi.geprueft(id),
    onSuccess: () => { invalidiereAutobuchung(qc); setFehler(null); setMeldung('Als geprüft markiert.') },
    onError: (e: unknown) => {
      const f = fehlerAus(e, 'Der Prüfvermerk konnte nicht gesetzt werden.', true)
      if (f.erledigt) invalidiereAutobuchung(qc)
      setMeldung(null)
      if (f.erledigt) { setFehler(null); setHinweis(f.text) } else setFehler(f.text)
    },
  })
  const sammelMut = useMutation({
    mutationFn: (ids: string[]) => mietAutobuchungApi.geprueftSammel(ids),
    onSuccess: (antwort) => {
      invalidiereAutobuchung(qc); setAuswahl(new Set()); setFehler(null); setMeldung(sammelMeldung(antwort))
    },
    onError: (e: unknown) => { setMeldung(null); setFehler(fehlerAus(e, 'Der Sammel-Prüfvermerk ist fehlgeschlagen.').text) },
  })

  function wechsleReiter(r: ListenReiter) {
    setReiter(r); setAuswahl(new Set()); setOffen(new Set()); setSichtbar(SICHTBAR_SCHRITT); setMeldung(null); setFehler(null); setHinweis(null)
  }
  function wechsleObjekt(id: string) {
    setObjektFilter(id); setAuswahl(new Set()); setOffen(new Set()); setSichtbar(SICHTBAR_SCHRITT)
  }
  function schalte(menge: Set<string>, setze: (s: Set<string>) => void, id: string) {
    const neu = new Set(menge)
    if (neu.has(id)) neu.delete(id); else neu.add(id)
    setze(neu)
  }
  function alleAuswaehlen(an: boolean) {
    setAuswahl(an ? new Set(pruefbar.slice(0, MAX_SAMMEL).map(e => e.id)) : new Set())
  }

  const banner = status.data ? statusBanner(status.data) : null
  const sichtbareZeilen = zeilen.slice(0, sichtbar)
  const spalten = 8

  return (
    <div className="p-6 space-y-4 max-w-7xl">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-xl font-bold text-gray-900">Auto-Buchung Mieter</h1>
          <p className="text-sm text-gray-500">
            Prüfliste der automatisch gebuchten Mieterzahlungen und des Probelaufs. Einstellung (Modus, Scharfschaltung) in den
            Objekt-Einstellungen; Zahlungen ohne Entscheid buchen Sie wie bisher im{' '}
            <Link to="/buchhaltung/ebanking" className="text-blue-600 hover:underline">E-Banking</Link>.
          </p>
        </div>
        <div>
          <label htmlFor="ab-objekt" className="block text-xs font-medium text-gray-600 mb-1">Objekt</label>
          <select id="ab-objekt" className={`${autoInputCls} min-w-[16rem]`} value={objektFilter} onChange={ev => wechsleObjekt(ev.target.value)}>
            <option value="">Alle Miet-Objekte</option>
            {mietobjekte.map(o => <option key={o.id} value={o.id}>{o.objektnummer} {o.bezeichnung}</option>)}
          </select>
        </div>
      </div>

      {banner && (
        <div className={`rounded border px-3 py-2 text-sm ${BANNER_KLASSE[banner.ton]}`} data-testid="autobuchung-liste-banner" data-zustand={banner.zustand}>
          <span className="font-semibold">{banner.titel}.</span> {banner.text}
        </div>
      )}

      <div className="flex gap-1 border-b flex-wrap" role="tablist">
        {REITER.map(r => (
          <button
            key={r.key} role="tab" aria-selected={reiter === r.key} onClick={() => wechsleReiter(r.key)} data-testid={`autobuchung-reiter-${r.key}`}
            className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors ${
              reiter === r.key ? 'border-blue-600 text-blue-700' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
            }`}
          >
            {r.label}
            {r.key === 'pruefen' && anzahlUngeprueft > 0 && (
              <span className="ml-2 inline-flex items-center justify-center min-w-[1.25rem] px-1.5 rounded-full bg-amber-500 text-white text-xs" data-testid="autobuchung-reiter-zaehler">
                {anzahlUngeprueft}
              </span>
            )}
          </button>
        ))}
      </div>

      {meldung && <p role="status" className="text-sm text-green-800 bg-green-50 border border-green-200 rounded px-3 py-2" data-testid="autobuchung-meldung">{meldung}</p>}
      {hinweis && (
        <p role="status" className="text-sm text-amber-900 bg-amber-50 border border-amber-300 rounded px-3 py-2" data-testid="autobuchung-erledigt-hinweis">{hinweis}</p>
      )}
      {fehler && <FehlerText text={fehler} />}
      {liste.isError && <FehlerText text={apiFehler(liste.error, 'Die Entscheide konnten nicht geladen werden.')} />}

      {reiter === 'pruefen' && pruefbar.length > 0 && (
        <div className="flex items-center gap-3 flex-wrap" data-testid="autobuchung-sammelleiste">
          <label className="flex items-center gap-2 text-sm text-gray-700">
            <input
              type="checkbox" aria-label="Alle prüfbaren Zeilen auswählen" checked={gueltigeAuswahl.length > 0 && gueltigeAuswahl.length === Math.min(pruefbar.length, MAX_SAMMEL)}
              onChange={ev => alleAuswaehlen(ev.target.checked)}
            />
            Alle auswählen
          </label>
          <Button
            size="sm" disabled={gueltigeAuswahl.length === 0 || sammelMut.isPending} data-testid="autobuchung-sammel-geprueft"
            onClick={() => { setMeldung(null); setFehler(null); setHinweis(null); sammelMut.mutate(gueltigeAuswahl) }}
          >
            {sammelMut.isPending ? 'Markiere…' : `Ausgewählte als geprüft markieren (${gueltigeAuswahl.length})`}
          </Button>
          <span className="text-xs text-gray-500">Höchstens {MAX_SAMMEL} je Aufruf.</span>
        </div>
      )}

      {liste.isLoading && <div className="text-sm text-gray-500">Lade Entscheide…</div>}
      {liste.data && (
        <div className="bg-white rounded-lg border overflow-x-auto">
          <table className="w-full text-sm" aria-label="Entscheide der Auto-Buchung">
            <thead className="bg-gray-50 border-b">
              <tr>
                <th className={`${th} w-8`}><span className="sr-only">Auswahl</span></th>
                <th className={th}>Datum</th>
                <th className={`${th} text-right`}>Betrag</th>
                <th className={th}>Mieter / Konto</th>
                <th className={th}>Ergebnis</th>
                <th className={th}>Gründe</th>
                <th className={th}>Status</th>
                <th className={th}>Aktionen</th>
              </tr>
            </thead>
            <tbody>
              {zeilen.length === 0 ? (
                <tr><td colSpan={spalten} className="px-3 py-8 text-center text-gray-400" data-testid="autobuchung-leer">{REITER_LEER[reiter]}</td></tr>
              ) : sichtbareZeilen.map(e => {
                const a = entscheidAktionen(e)
                const aufgeklappt = offen.has(e.id)
                return (
                  <Fragment key={e.id}>
                    <tr className="border-t align-top" data-testid="autobuchung-zeile">
                      <td className="px-3 py-2">
                        {sammelPruefbar(e) && (
                          <input
                            type="checkbox" aria-label={`Zeile vom ${autoDatum(e.buchungsdatum)} auswählen`} checked={auswahl.has(e.id)}
                            onChange={() => schalte(auswahl, setAuswahl, e.id)}
                          />
                        )}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">{autoDatum(e.buchungsdatum)}</td>
                      <td className="px-3 py-2 text-right tabular-nums whitespace-nowrap">{autoEuro(e.betrag)}</td>
                      <td className="px-3 py-2">
                        <div>{e.auftraggeber_name || '—'}</div>
                        <div className="text-xs text-gray-500">
                          {e.kontonummer ? `Konto ${e.kontonummer}` : 'kein Konto'}{e.vertragsnummer ? ` · ${e.vertragsnummer}` : ''}
                        </div>
                        {!objektFilter && objektName(e.objekt_id) && <div className="text-xs text-gray-400">{objektName(e.objekt_id)}</div>}
                      </td>
                      <td className="px-3 py-2">
                        <ErgebnisBadge ergebnis={e.ergebnis} text={e.ergebnis_text || undefined} />
                        <div className="text-xs text-gray-400 mt-0.5">{e.modus_text}</div>
                      </td>
                      <td className="px-3 py-2 max-w-sm"><GruendeListe e={e} /></td>
                      <td className="px-3 py-2"><ZeilenStatus e={e} /></td>
                      <td className="px-3 py-2">
                        <div className="flex gap-1.5 flex-wrap">
                          <Button
                            size="sm" variant="secondary" data-testid="autobuchung-aktion-details" aria-expanded={aufgeklappt}
                            onClick={() => schalte(offen, setOffen, e.id)}
                          >
                            {aufgeklappt ? 'Plan ausblenden' : 'Tilgungsplan'}
                          </Button>
                          {a.pruefen && (
                            <Button
                              size="sm" data-testid="autobuchung-aktion-geprueft" disabled={geprueftMut.isPending}
                              onClick={() => { setMeldung(null); setFehler(null); setHinweis(null); geprueftMut.mutate(e.id) }}
                            >
                              Geprüft
                            </Button>
                          )}
                          {e.ergebnis === 'gebucht' && (
                            <>
                              <Button
                                size="sm" variant="secondary" data-testid="autobuchung-aktion-rueckgaengig" disabled={!a.rueckgaengig} title={a.sperrgrund}
                                onClick={() => { setMeldung(null); setFehler(null); setDialog({ art: 'rueckgaengig', entscheid: e }) }}
                              >
                                Rückgängig
                              </Button>
                              <Button
                                size="sm" variant="secondary" data-testid="autobuchung-aktion-umbuchen" disabled={!a.umbuchen} title={a.sperrgrund}
                                onClick={() => { setMeldung(null); setFehler(null); setDialog({ art: 'umbuchen', entscheid: e }) }}
                              >
                                Umbuchen
                              </Button>
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                    {aufgeklappt && (
                      <tr className="bg-gray-50"><td colSpan={spalten} className="px-6 py-3"><EntscheidDetails e={e} /></td></tr>
                    )}
                  </Fragment>
                )
              })}
            </tbody>
          </table>
          {zeilen.length > sichtbar && (
            <div className="px-3 py-2 border-t text-center">
              <Button size="sm" variant="secondary" data-testid="autobuchung-mehr" onClick={() => setSichtbar(s => s + SICHTBAR_SCHRITT)}>
                Weitere anzeigen ({zeilen.length - sichtbar} übrig)
              </Button>
            </div>
          )}
        </div>
      )}

      <section className="bg-white rounded-lg border p-4 space-y-2" data-testid="autobuchung-laeufe">
        <h2 className="text-sm font-semibold text-gray-800">Letzte Läufe</h2>
        {laeufe.isLoading && <p className="text-xs text-gray-500">Lade Läufe…</p>}
        {laeufe.isError && <FehlerText text={apiFehler(laeufe.error, 'Die Läufe konnten nicht geladen werden.')} />}
        {laeufe.data && laeufe.data.length === 0 && <p className="text-xs text-gray-400" data-testid="autobuchung-laeufe-leer">Noch kein Lauf.</p>}
        {laeufe.data && laeufe.data.length > 0 && (
          <table className="w-full text-xs" aria-label="Läufe der Auto-Buchung">
            <thead className="text-gray-500">
              <tr>
                <th className="text-left font-medium pr-3">Start</th>
                <th className="text-left font-medium pr-3">Auslöser</th>
                <th className="text-left font-medium pr-3">Modus</th>
                <th className="text-right font-medium pr-3">Geprüft</th>
                <th className="text-right font-medium pr-3">Würde buchen</th>
                <th className="text-right font-medium pr-3">Gebucht</th>
                <th className="text-right font-medium pr-3">Abgelehnt</th>
                <th className="text-right font-medium pr-3">Fehler</th>
                <th className="text-left font-medium">Hinweis</th>
              </tr>
            </thead>
            <tbody>
              {laeufe.data.slice(0, 10).map(l => (
                <tr key={l.id} className="border-t" data-testid="autobuchung-lauf">
                  <td className="pr-3 whitespace-nowrap">{autoZeitpunkt(l.gestartet_am)}</td>
                  <td className="pr-3">{l.ausloeser_text}</td>
                  <td className="pr-3">{l.modus}</td>
                  <td className="pr-3 text-right tabular-nums">{l.anzahl_geprueft}</td>
                  <td className="pr-3 text-right tabular-nums">{l.anzahl_wuerde_buchen}</td>
                  <td className="pr-3 text-right tabular-nums">{l.anzahl_gebucht}</td>
                  <td className="pr-3 text-right tabular-nums">{l.anzahl_abgelehnt}</td>
                  <td className={`pr-3 text-right tabular-nums ${l.anzahl_fehler > 0 ? 'text-red-700 font-medium' : ''}`}>{l.anzahl_fehler}</td>
                  <td className="text-red-700">{l.abgebrochen ? `Abgebrochen${l.abbruch_grund ? ` (${l.abbruch_grund})` : ''}` : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {dialog?.art === 'rueckgaengig' && (
        <RueckgaengigDialog
          entscheid={dialog.entscheid} onClose={() => setDialog(null)}
          onErfolg={m => { setDialog(null); setMeldung(m) }}
          onErledigt={() => { setDialog(null); setMeldung(null); setFehler(null); setHinweis(ERLEDIGT_HINWEIS) }}
        />
      )}
      {dialog?.art === 'umbuchen' && (
        <UmbuchenDialog
          entscheid={dialog.entscheid} onClose={() => setDialog(null)}
          onErfolg={m => { setDialog(null); setMeldung(m) }}
          onErledigt={() => { setDialog(null); setMeldung(null); setFehler(null); setHinweis(ERLEDIGT_HINWEIS) }}
        />
      )}
    </div>
  )
}
