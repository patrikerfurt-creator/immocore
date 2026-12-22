import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { korrespondenzFehlerText, serienlaeufeApi, druckstapelApi, vorlagenApi } from '../../../api/korrespondenz'
import { mitarbeiterApi } from '../../../api/mitarbeiter'
import { objekteApi } from '../../../api/objekte'
import { Button } from '../../../components/ui/Button'
import { Stepper, type StepperStep } from '../../../components/ui/Stepper'
import { useObjektStore } from '../../../stores/objekt'
import { ZustellungenUebersicht } from '../../../components/ZustellungenUebersicht'
import type { Eingabefeld, Serienlauf, Vorlage, ZustellKanal } from '../../../types'
import { eingabewerteAufbereiten } from '../editor/PdfVorschauPanel'
import {
  ANLASS_LABEL, DOK_TYP_LABEL, KANAL_LABEL, ZUSTELL_KANAL_LABEL, dokTypObjektHinweis, dokTypPasstZuObjektart,
} from '../konstanten'
import { EingabefelderFormular } from '../schreiben/EingabefelderFormular'
import { PdfAnzeige } from '../schreiben/PdfAnzeige'
import { fehlendePflichtfelder, istMahnAnlass, type EingabeWerte } from '../schreiben/schreibenKonstanten'
import { EmpfaengerkreisSchritt } from './EmpfaengerkreisSchritt'
import { LEERE_AUSWAHL, filterAufbauen, filterBeschreibung, type EmpfaengerAuswahl } from './empfaengerFilter'
import { SerienbriefVorschau } from './SerienbriefVorschau'

const SCHRITTE = ['Vorlage', 'Empfänger', 'Angaben', 'Vorschau', 'Freigabe']
const POLL_MS = 3000

/**
 * Vorlagen, die als generischer Serienbrief taugen: aktiv, freigegebene Version, kein Mahn-/Vorgangs-
 * bezug und kein Sonderumlage-Anschreiben. Sonderumlage braucht den konkreten Sonderumlage-Bezug
 * (Pro-Eigentümer-Betrag, Raten) und wird ausschließlich über die Sonderumlage-Detailseite erzeugt.
 */
export function serienbriefVorlagen(vorlagen: Vorlage[]): Vorlage[] {
  return vorlagen.filter(v =>
    v.aktiv && !!v.aktive_version && !istMahnAnlass(v.anlass)
    && v.anlass !== 'vorgang_antwort' && v.anlass !== 'sonderumlage')
}

/** Serienbrief-Assistent (Spec 7.4): Vorlage → Empfängerkreis → Angaben → Vorschau → Freigabe. */
export function SerienbriefAssistentPage() {
  const qc = useQueryClient()
  const { selectedId } = useObjektStore()
  const [schritt, setSchritt] = useState(1)
  const [vorlageId, setVorlageId] = useState('')
  const [objektId, setObjektId] = useState(selectedId ?? '')
  const [auswahl, setAuswahl] = useState<EmpfaengerAuswahl>(LEERE_AUSWAHL)
  const [werte, setWerte] = useState<EingabeWerte>({})
  const [unterzeichner, setUnterzeichner] = useState('')
  const [laufId, setLaufId] = useState<string | null>(null)
  const [fehler, setFehler] = useState<string | null>(null)

  const { data: vorlagen, isLoading: vorlagenLaden, error: vorlagenFehler } = useQuery({
    queryKey: ['korrespondenz-vorlagen-aktiv'],
    queryFn: () => vorlagenApi.list({ aktiv: 'true' }),
  })
  const { data: objekte } = useQuery({ queryKey: ['objekte-sidebar'], queryFn: objekteApi.list })
  const { data: mitarbeiter } = useQuery({ queryKey: ['mitarbeiter-liste'], queryFn: () => mitarbeiterApi.list() })

  const moegliche = useMemo(() => serienbriefVorlagen(vorlagen ?? []), [vorlagen])
  const vorlage = moegliche.find(v => v.id === vorlageId) ?? null
  const objektFest = !!vorlage?.objekt
  // Objekte, zu deren Objektart der Dok-Typ der Vorlage passt (WEG-Abrechnung nur WEG, BK-Abrechnung nur ZH/SEV).
  const passendeObjekte = useMemo(
    () => (objekte ?? []).filter(o => !vorlage || dokTypPasstZuObjektart(vorlage.dok_typ, o.objekt_typ)),
    [objekte, vorlage],
  )
  const gewaehltesObjekt = (objekte ?? []).find(o => o.id === objektId)
  const dokTypHinweis = vorlage && gewaehltesObjekt ? dokTypObjektHinweis(vorlage.dok_typ, gewaehltesObjekt.objekt_typ) : null

  const { data: versionen } = useQuery({
    queryKey: ['korrespondenz-vorlage-versionen', vorlage?.id],
    queryFn: () => vorlagenApi.versionen(vorlage!.id),
    enabled: !!vorlage,
  })
  const version = versionen?.find(v => v.id === vorlage?.aktive_version) ?? null
  const felder: Eingabefeld[] = version?.eingabefelder ?? []
  const fehlend = fehlendePflichtfelder(felder, werte)

  const { data: lauf } = useQuery({
    queryKey: ['korrespondenz-serienlauf', laufId],
    queryFn: () => serienlaeufeApi.get(laufId!),
    enabled: !!laufId,
    // Nach der Freigabe verarbeitet ein Hintergrund-Task (Mails, Druckstapel).
    refetchInterval: q => (q.state.data?.status === 'freigegeben' ? POLL_MS : false),
  })

  const erzeugen = useMutation({
    mutationFn: () => serienlaeufeApi.erzeugen({
      vorlage_version: vorlage!.aktive_version!,
      objekt: objektId,
      empfaenger_filter: filterAufbauen(auswahl),
      eingabewerte: eingabewerteAufbereiten(felder, werte),
      ...(unterzeichner ? { unterzeichner: Number(unterzeichner) } : {}),
    }),
    onMutate: () => setFehler(null),
    onSuccess: neu => {
      qc.setQueryData(['korrespondenz-serienlauf', neu.id], neu)
      setLaufId(neu.id)
      setSchritt(4)
    },
    onError: async e => setFehler(await korrespondenzFehlerText(e, 'Serienlauf konnte nicht erstellt werden.')),
  })

  const freigeben = useMutation({
    mutationFn: (overrides?: Record<string, string>) => serienlaeufeApi.freigeben(laufId!, overrides),
    onMutate: () => setFehler(null),
    onSuccess: neu => {
      qc.setQueryData(['korrespondenz-serienlauf', neu.id], neu)
      qc.invalidateQueries({ queryKey: ['korrespondenz-schreiben'] })
    },
    onError: async e => setFehler(await korrespondenzFehlerText(e, 'Freigabe nicht möglich.')),
  })

  function neuBeginnen() {
    setLaufId(null)
    setSchritt(1)
    setFehler(null)
  }

  const gesperrt = !!laufId // Schreiben sind schon erzeugt: Schritte 1–3 lassen sich nicht mehr ändern
  const weiterOk: Record<number, boolean> = {
    1: !!vorlage,
    2: !!objektId && !dokTypHinweis,
    3: fehlend.length === 0,
  }

  const stepper: StepperStep[] = SCHRITTE.map((bezeichnung, i) => ({
    nr: i + 1,
    bezeichnung,
    status: i + 1 < schritt ? 'abgeschlossen' : i + 1 === schritt ? 'aktiv' : 'ausstehend',
  }))

  return (
    <div className="p-6 space-y-5 max-w-5xl">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-semibold">Serienbrief</h1>
        <Link to="/korrespondenz/postausgang" className="ml-auto text-sm text-primary-600 hover:underline">Zum Postausgang</Link>
      </div>

      <Stepper schritte={stepper} />

      <div className="bg-white border border-gray-200 rounded-lg p-5 space-y-4">
        {schritt === 1 && (
          <section aria-label="Vorlage wählen" className="space-y-3">
            <h2 className="font-medium text-gray-800">1. Vorlage wählen</h2>
            {vorlagenLaden && <p className="text-gray-400">Lade Vorlagen…</p>}
            {vorlagenFehler && <p role="alert" className="text-red-600">Vorlagen konnten nicht geladen werden.</p>}
            {vorlagen && moegliche.length === 0 && (
              <p className="text-sm text-amber-700">Keine aktive Vorlage mit freigegebener Version vorhanden.</p>
            )}
            <ul className="space-y-2">
              {moegliche.map(v => (
                <li key={v.id}>
                  <label className={`flex items-start gap-3 border rounded-lg p-3 cursor-pointer ${vorlageId === v.id ? 'border-primary-500 bg-primary-50' : 'border-gray-200 hover:bg-gray-50'}`}>
                    <input type="radio" name="vorlage" className="mt-1" checked={vorlageId === v.id}
                      disabled={gesperrt}
                      onChange={() => { setVorlageId(v.id); setWerte({}); if (v.objekt) setObjektId(v.objekt) }} />
                    <span className="text-sm">
                      <span className="font-medium">{v.bezeichnung}</span>
                      <span className="block text-gray-500">
                        {ANLASS_LABEL[v.anlass] ?? v.anlass} · {KANAL_LABEL[v.kanal_standard] ?? v.kanal_standard}
                        {' · '}{v.objekt ? (v.objekt_bezeichnung ?? 'Objekt') : 'Global'}
                        {v.dok_typ && ` · Dok-Typ: ${DOK_TYP_LABEL[v.dok_typ] ?? v.dok_typ}`}
                      </span>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          </section>
        )}

        {schritt === 2 && (
          <section aria-label="Empfängerkreis" className="space-y-3">
            <h2 className="font-medium text-gray-800">2. Empfängerkreis</h2>
            <EmpfaengerkreisSchritt objekte={passendeObjekte} objektId={objektId} objektFest={objektFest}
              onObjekt={id => { setObjektId(id); setAuswahl(a => ({ ...a, ausnahmen: {} })) }}
              auswahl={auswahl} onChange={setAuswahl} />
            {dokTypHinweis && <p role="alert" className="text-sm text-red-600">{dokTypHinweis}</p>}
          </section>
        )}

        {schritt === 3 && (
          <section aria-label="Angaben" className="space-y-3">
            <h2 className="font-medium text-gray-800">3. Angaben und Unterzeichner</h2>
            {felder.filter(f => f.name).length === 0 && (
              <p className="text-sm text-gray-500">Diese Vorlage hat keine Eingabefelder.</p>
            )}
            <EingabefelderFormular felder={felder} werte={werte} onChange={setWerte}
              legende="Angaben für alle Schreiben (einmal ausfüllen)" />
            <label className="block text-sm max-w-md">
              <span className="text-gray-700">Unterzeichner</span>
              <select value={unterzeichner} onChange={e => setUnterzeichner(e.target.value)}
                className="mt-1 w-full border border-gray-300 rounded px-2 py-1.5">
                <option value="">Ich (angemeldeter Benutzer)</option>
                {(mitarbeiter ?? []).filter(m => m.aktiv).map(m => (
                  <option key={m.id} value={String(m.user_id)}>{m.vollname}</option>
                ))}
              </select>
            </label>
            {fehlend.length > 0 && <p className="text-xs text-gray-500">Pflichtangaben fehlen: {fehlend.join(', ')}</p>}
            <p className="text-xs text-gray-500">
              „Vorschau erzeugen“ legt die Schreiben für den ganzen Empfängerkreis an (noch ohne sie freizugeben oder zu versenden).
            </p>
          </section>
        )}

        {schritt === 4 && lauf && (
          <section aria-label="Vorschau" className="space-y-3">
            <h2 className="font-medium text-gray-800">4. Vorschau</h2>
            <p className="text-sm text-gray-600">{lauf.vorlage.bezeichnung} · {lauf.objekt?.bezeichnung} · {filterBeschreibung(auswahl)}</p>
            <SerienbriefVorschau lauf={lauf} />
          </section>
        )}

        {schritt === 5 && lauf && (
          <FreigabeSchritt lauf={lauf} laeuft={freigeben.isPending} onFreigeben={ov => freigeben.mutate(ov)} />
        )}

        {fehler && <p role="alert" className="text-sm text-red-600">{fehler}</p>}

        {/* Navigation */}
        <div className="flex flex-wrap gap-2 pt-2 border-t border-gray-100">
          {/* Nach dem Erzeugen sind Schritt 1–3 gesperrt; nur 5 → 4 (solange noch nicht freigegeben). */}
          {(gesperrt ? schritt === 5 && lauf?.status === 'zur_pruefung' : schritt > 1) && (
            <Button type="button" variant="secondary"
              onClick={() => setSchritt(s => s - 1)}>
              Zurück
            </Button>
          )}
          {schritt < 3 && (
            <Button type="button" disabled={!weiterOk[schritt]} onClick={() => setSchritt(s => s + 1)}>Weiter</Button>
          )}
          {schritt === 3 && (
            <Button type="button" disabled={!weiterOk[3] || !objektId || !vorlage || erzeugen.isPending || gesperrt}
              onClick={() => erzeugen.mutate()}>
              {erzeugen.isPending ? 'Erzeuge Schreiben…' : 'Vorschau erzeugen'}
            </Button>
          )}
          {schritt === 4 && (
            <Button type="button" disabled={!lauf} onClick={() => setSchritt(5)}>Weiter zur Freigabe</Button>
          )}
          {gesperrt && (
            <Button type="button" variant="ghost" className="ml-auto" onClick={neuBeginnen}>Neu beginnen</Button>
          )}
        </div>
        {gesperrt && lauf?.status === 'zur_pruefung' && (
          <p className="text-xs text-gray-500">
            „Neu beginnen“ verwirft die Auswahl. Die bereits angelegten Schreiben dieses Laufs bleiben ungenutzt in der Prüfung und werden nicht versendet.
          </p>
        )}
      </div>
    </div>
  )
}

const KANAL_REIHENFOLGE: ZustellKanal[] = ['portal', 'email', 'epost']

/** Schritt 5: Versand-Übersicht (Portal/E-Mail/E-Post), Freigabe und Ergebnis. */
function FreigabeSchritt({ lauf, laeuft, onFreigeben }: {
  lauf: Serienlauf; laeuft: boolean; onFreigeben: (overrides?: Record<string, string>) => void
}) {
  const inArbeit = lauf.status === 'freigegeben'
  const fertig = lauf.status === 'versendet' || lauf.status === 'teilweise_fehler'
  const je = lauf.zaehler.je_status
  const [overrides, setOverrides] = useState<Record<string, string>>({})
  const [epostFehler, setEpostFehler] = useState<string | null>(null)

  const { data: plan } = useQuery({
    queryKey: ['korrespondenz-versandplan', lauf.id],
    queryFn: () => serienlaeufeApi.versandplan(lauf.id),
    enabled: lauf.status === 'zur_pruefung',
  })

  // Effektiver Kanal je Schreiben = Override, sonst automatischer Vorschlag.
  const zusammenfassung = useMemo(() => {
    const zaehler: Record<ZustellKanal, number> = { portal: 0, email: 0, epost: 0 }
    for (const e of plan?.eintraege ?? []) {
      const kanal = (overrides[e.schreiben_id] as ZustellKanal) ?? e.kanal
      zaehler[kanal] += 1
    }
    return zaehler
  }, [plan, overrides])

  const epostImPlan = (plan?.eintraege ?? []).some(
    e => ((overrides[e.schreiben_id] as ZustellKanal) ?? e.kanal) === 'epost')

  async function epostHerunterladen() {
    setEpostFehler(null)
    try {
      const blob = await serienlaeufeApi.epostPaket(lauf.id)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `epost-${lauf.id.slice(0, 8)}.zip`
      a.click()
      URL.revokeObjectURL(url)
    } catch (e) {
      setEpostFehler(await korrespondenzFehlerText(e, 'E-Post-Paket konnte nicht geladen werden.'))
    }
  }

  return (
    <section aria-label="Freigabe" className="space-y-3">
      <h2 className="font-medium text-gray-800">5. Freigabe</h2>
      <p className="text-sm text-gray-700">
        {lauf.vorschau.erzeugbar_anzahl} von {lauf.zaehler.gesamt} Schreiben sind erzeugbar
        {lauf.zaehler.nicht_erzeugbar > 0 ? `, ${lauf.zaehler.nicht_erzeugbar} werden übersprungen` : ''}.
        Jeder Empfänger erhält sein Schreiben über den passenden Weg: Portal-Nutzer in der Akte,
        wer eine E-Mail-Adresse hinterlegt hat per E-Mail, alle anderen als Brief per E-Post.
      </p>

      {/* Versand-Übersicht vor der Freigabe */}
      {lauf.status === 'zur_pruefung' && plan && (
        <div className="space-y-2">
          <div className="flex flex-wrap gap-2 text-xs">
            {KANAL_REIHENFOLGE.map(k => (
              <span key={k} className="rounded-full bg-gray-100 px-3 py-1 font-medium text-gray-700">
                {zusammenfassung[k]} × {ZUSTELL_KANAL_LABEL[k]}
              </span>
            ))}
          </div>
          <div className="max-h-64 overflow-auto rounded border border-gray-200">
            <table className="w-full text-left text-sm">
              <thead className="sticky top-0 bg-gray-50 text-xs uppercase text-gray-500">
                <tr>
                  <th className="px-3 py-2">Empfänger</th>
                  <th className="px-3 py-2">Nachweis</th>
                  <th className="px-3 py-2">Zustellweg</th>
                </tr>
              </thead>
              <tbody>
                {plan.eintraege.map(e => {
                  const kanal = (overrides[e.schreiben_id] as ZustellKanal) ?? e.kanal
                  return (
                    <tr key={e.schreiben_id} className="border-t border-gray-100">
                      <td className="px-3 py-2">{e.name}</td>
                      <td className="px-3 py-2 text-gray-500">
                        {e.empfaenger || '—'}
                        {e.hinweis && <span className="block text-xs text-amber-600">{e.hinweis}</span>}
                      </td>
                      <td className="px-3 py-2">
                        <select
                          className="rounded border border-gray-300 px-2 py-1 text-sm"
                          value={kanal}
                          aria-label={`Zustellweg für ${e.name}`}
                          onChange={ev => setOverrides(o => ({ ...o, [e.schreiben_id]: ev.target.value }))}
                        >
                          {KANAL_REIHENFOLGE.map(k => (
                            <option key={k} value={k}>{ZUSTELL_KANAL_LABEL[k]}</option>
                          ))}
                        </select>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {lauf.status === 'zur_pruefung' && lauf.blocker.length > 0 && (
        <div role="alert" className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          <p className="font-medium">Freigabe noch nicht möglich:</p>
          <ul className="list-disc pl-5">{lauf.blocker.map(b => <li key={b}>{b}</li>)}</ul>
        </div>
      )}

      {lauf.status === 'zur_pruefung' && (
        <Button type="button" disabled={!lauf.freigebbar || laeuft} onClick={() => onFreigeben(overrides)}>
          {laeuft ? 'Gebe frei…' : `Serienbrief freigeben (${lauf.vorschau.erzeugbar_anzahl})`}
        </Button>
      )}

      {inArbeit && (
        <p role="status" className="rounded border border-blue-200 bg-blue-50 p-3 text-sm text-blue-800">
          Freigegeben — die Schreiben werden im Hintergrund versendet. Diese Anzeige aktualisiert sich automatisch.
        </p>
      )}

      {fertig && (
        <div role="status" className={`rounded border p-3 text-sm space-y-1 ${lauf.status === 'versendet' ? 'border-green-200 bg-green-50 text-green-800' : 'border-amber-200 bg-amber-50 text-amber-800'}`}>
          <p className="font-medium">
            {lauf.status === 'versendet' ? 'Serienbrief verarbeitet.' : 'Serienbrief verarbeitet — teilweise mit Fehlern.'}
          </p>
          <p>
            {Object.entries(je).map(([status, n]) => `${n} × ${status.replace(/_/g, ' ')}`).join(' · ')}
          </p>
          {lauf.status === 'teilweise_fehler' && (
            <p>
              Offene Fälle stehen im{' '}
              <Link className="underline" to={`/korrespondenz/postausgang?serienlauf=${lauf.id}`}>Postausgang</Link>.
            </p>
          )}
        </div>
      )}

      {fertig && <ZustellungenUebersicht quelle={{ serienlauf: lauf.id }} />}

      {/* E-Post-Paket zum Download (ersetzt den Druckstapel für Serienbriefe) */}
      {fertig && (epostImPlan || !plan) && (
        <div className="space-y-1">
          <Button type="button" variant="secondary" onClick={epostHerunterladen}>
            E-Post-Paket herunterladen (ZIP)
          </Button>
          <p className="text-xs text-gray-500">
            PDFs der E-Post-Empfänger plus <code>versand.csv</code> zur Übergabe an den E-Post-Dienstleister.
          </p>
          {epostFehler && <p role="alert" className="text-sm text-red-600">{epostFehler}</p>}
        </div>
      )}

      {fertig && lauf.druck_dokument && (
        <PdfAnzeige titel="Sammel-PDF" dateiname={`Serienbrief-${lauf.id.slice(0, 8)}.pdf`}
          laden={() => druckstapelApi.pdf(lauf.druck_dokument!)} hoehe="h-[60vh]" />
      )}
    </section>
  )
}
