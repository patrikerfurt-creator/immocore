import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  mietvertraegeApi, type Mietvertrag, type MietvertragPayload, type MietvertragStatus, type SchuldnerTyp,
} from '../../api/mietvertraege'
import { mietBkStammdatenApi } from '../../api/mietBkStammdaten'
import { Button } from '../../components/ui/Button'
import { MietvertragFelder } from './MietvertragFelder'
import { MietKautionStammdaten, useHatMietKaution } from './MietKautionStammdaten'
import { MietvertragAutobuchung } from './MietvertragAutobuchung'
import { MietvertragBKFelder } from './MietvertragBKFelder'
import { MietvertragPersonenzahl } from './MietvertragPersonenzahl'
import { baueBkPayload, bkFelderAusVertrag, type MietvertragBKWerte } from './mietvertragBk'
import { PersonAuswahl } from './PersonAuswahl'
import { SchuldnerTypFeld, schuldnerTypVorschlag } from './SchuldnerTypFeld'
import { fehlerTexte } from './mietvertragFormular'
import { ausschlussAusVertrag, baueAusschlussPayload, pruefeAusschluss } from './mietAutobuchungFormular'
import {
  baueFelderPayload, leereFelderWerte, trenneFehler, werteAusMietvertrag,
  type MietvertragFelderWerte,
} from './mietvertragFormular'

interface Props {
  /** Einheit des Vertrags (beim Anlegen fest aus dem Aufrufkontext). */
  einheit: { id: string; einheit_nr: string }
  /** Objekt „mit Steuer"? Steuert das USt-Gate in den Feldern. */
  objektUmsatzsteuerPflichtig: boolean
  /** Einheitentyp (z. B. „Gewerbe“) für den Vorschlag des Schuldnertyps; ohne Angabe kein Vorschlag. */
  einheitTyp?: string | null
  /** Objekttyp (ZH/SEV/WEG): der Abschnitt „Betriebskosten“ erscheint bei ZH/SEV; ohne Angabe wird er (wie bisher bei unbekanntem Typ) gezeigt. */
  objektTyp?: string | null
  /** Gesetzt = Bearbeiten, sonst Anlegen. */
  vertrag?: Mietvertrag | null
  onClose: () => void
  onGespeichert?: (vertrag: Mietvertrag) => void
}

const STATUS_LABEL: Record<MietvertragStatus, string> = {
  aktiv: 'Aktiv', gekuendigt: 'Gekündigt', beendet: 'Beendet',
}

/** Antwortdaten eines axios-Fehlers (DRF-400). */
function antwortDaten(e: unknown): unknown {
  return (e as { response?: { data?: unknown } })?.response?.data
}

export function MietvertragDialog({
  einheit, objektUmsatzsteuerPflichtig, einheitTyp = null, objektTyp = null, vertrag = null, onClose, onGespeichert,
}: Props) {
  const qc = useQueryClient()
  const bearbeiten = vertrag !== null
  // Backend erzwingt: mieter/einheit nicht mehr änderbar, sobald ein Personenkonto existiert.
  const gesperrt = !!vertrag?.personenkonto_id
  // Mietkaution angelegt (Stufe 4f-8): `kaution` ist dann ein Spiegel des Soll-Betrags und schreibgeschützt.
  const hatKaution = useHatMietKaution(vertrag?.id) === true

  const [werte, setWerte] = useState<MietvertragFelderWerte>(
    () => (vertrag ? werteAusMietvertrag(vertrag) : leereFelderWerte()),
  )
  const [mieterId, setMieterId] = useState(vertrag?.mieter ?? '')
  const [mieterName, setMieterName] = useState(vertrag?.mieter_name ?? '')
  const [status, setStatus] = useState<MietvertragStatus>(vertrag?.status ?? 'aktiv')
  // Anlegen: Vorschlag (Gewerbe -> Unternehmer, sonst Verbraucher) vorbelegt, aber änderbar. Bearbeiten: gespeicherter Wert,
  // ein leerer Bestand wird NICHT ungefragt vorbelegt (nur als Vorschlag angezeigt).
  const vorschlag = schuldnerTypVorschlag(einheitTyp)
  const [schuldnerTyp, setSchuldnerTyp] = useState<SchuldnerTyp | ''>(
    () => (vertrag ? (vertrag.schuldner_typ ?? '') : (vorschlag ?? '')),
  )
  // Stufe 4f-9: Opt-out von der Auto-Buchung (Grund ist im Formular Pflicht).
  const [ausschluss, setAusschluss] = useState(() => ausschlussAusVertrag(vertrag))
  // Betriebskosten (Phase 6a/6e): Art nur per Klick (artGeklickt), Umlagemodell, vereinbarte Kostenarten.
  const [bk, setBk] = useState<MietvertragBKWerte>(() => bkFelderAusVertrag(vertrag))
  const zeigeBk = !objektTyp || objektTyp === 'ZH' || objektTyp === 'SEV'
  const kostenartenQuery = useQuery({
    queryKey: ['miet-bk', 'kostenarten'],
    queryFn: () => mietBkStammdatenApi.kostenarten(true),
    staleTime: 10 * 60_000,
    enabled: zeigeBk,
  })
  const [feldFehler, setFeldFehler] = useState<Record<string, unknown>>({})
  const [kopfFehler, setKopfFehler] = useState<string[]>([])
  const [gespeichert, setGespeichert] = useState<Mietvertrag | null>(null)

  const mutation = useMutation({
    mutationFn: (payload: MietvertragPayload) =>
      vertrag ? mietvertraegeApi.update(vertrag.id, payload) : mietvertraegeApi.create(payload),
    onSuccess: (neu) => {
      qc.invalidateQueries({ queryKey: ['mietvertraege'] })
      qc.invalidateQueries({ queryKey: ['personenkonten-saldo'] })
      qc.invalidateQueries({ queryKey: ['miet-bk'] })
      onGespeichert?.(neu)
      if (neu.warnungen.length > 0) setGespeichert(neu)
      else onClose()
    },
    onError: (e: unknown) => {
      const { felder, uebrige } = trenneFehler(antwortDaten(e))
      setFeldFehler(felder)
      setKopfFehler(uebrige.length ? uebrige : ['Speichern fehlgeschlagen.'])
    },
  })

  function speichern() {
    const lokal: Record<string, unknown> = {}
    const kopf: string[] = []
    if (!mieterId) kopf.push('Bitte einen Mieter wählen.')
    if (!werte.beginn) lokal.beginn = 'Bitte den Vertragsbeginn angeben.'
    if (!werte.kaltmiete.trim()) lokal.kaltmiete = 'Bitte die Kaltmiete (Anfangsmiete) angeben.'
    const ausschlussFehler = pruefeAusschluss(ausschluss)
    if (ausschlussFehler) lokal.autobuchung_ausgeschlossen_grund = ausschlussFehler
    if (status !== 'aktiv' && !werte.ende) lokal.ende = 'Bei Status „gekündigt“ oder „beendet“ ist ein Vertragsende Pflicht.'
    setFeldFehler(lokal)
    setKopfFehler(kopf)
    if (kopf.length || Object.keys(lokal).length) return

    const payload: MietvertragPayload = { ...baueFelderPayload(werte), mieter: mieterId }
    // Mit Mietkaution lehnt das Backend jede Änderung von `kaution` ab: das Feld gar nicht erst senden.
    if (bearbeiten && hatKaution) delete (payload as Partial<MietvertragPayload>).kaution
    if (bearbeiten) payload.status = status
    else payload.einheit = einheit.id
    // Schuldnertyp nur senden, wenn gesetzt (Anlegen) bzw. geändert (Bearbeiten).
    if (bearbeiten ? schuldnerTyp !== (vertrag?.schuldner_typ ?? '') : schuldnerTyp !== '') {
      payload.schuldner_typ = schuldnerTyp || null
    }
    Object.assign(payload, baueAusschlussPayload(ausschluss, vertrag))
    // `mietverhaeltnis_art` nur nach ausdrücklichem Klick (siehe baueBkPayload); nie stillschweigend.
    if (zeigeBk) Object.assign(payload, baueBkPayload(bk, vertrag))
    mutation.mutate(payload)
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
      <div role="dialog" aria-label={bearbeiten ? 'Mietvertrag bearbeiten' : 'Mietvertrag anlegen'}
        className="bg-white rounded-lg shadow-xl w-full max-w-2xl max-h-[90vh] overflow-y-auto">
        <div className="flex items-center justify-between px-5 py-3 border-b">
          <h2 className="text-base font-semibold text-gray-800">
            {bearbeiten ? 'Mietvertrag bearbeiten' : 'Mietvertrag anlegen'} — Einheit {einheit.einheit_nr}
          </h2>
          <button onClick={onClose} aria-label="Dialog schließen"
            className="text-gray-400 hover:text-gray-600 text-xl leading-none">×</button>
        </div>

        {gespeichert ? (
          <>
            <div className="px-5 py-4 space-y-3">
              <p className="text-sm text-green-700">
                Mietvertrag {gespeichert.vertragsnummer} wurde gespeichert.
              </p>
              <div role="status" aria-label="Hinweise zum gespeicherten Mietvertrag"
                className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
                <p className="font-semibold mb-1">Hinweise (nicht blockierend)</p>
                <ul className="list-disc pl-5 space-y-1">
                  {gespeichert.warnungen.map((w, i) => <li key={i}>{w}</li>)}
                </ul>
              </div>
            </div>
            <div className="flex justify-end px-5 py-3 border-t">
              <Button onClick={onClose}>Schließen</Button>
            </div>
          </>
        ) : (
          <>
            <div className="px-5 py-4 space-y-5">
              {kopfFehler.length > 0 && (
                <ul role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700 space-y-0.5">
                  {kopfFehler.map((m, i) => <li key={i}>{m}</li>)}
                </ul>
              )}

              {bearbeiten && vertrag && (
                <dl className="grid grid-cols-2 gap-3 text-sm">
                  <div>
                    <dt className="text-xs font-medium text-gray-600">Vertragsnummer</dt>
                    <dd className="text-gray-800 font-mono">{vertrag.vertragsnummer || '–'}</dd>
                  </div>
                  <div>
                    <dt className="text-xs font-medium text-gray-600">Mieterkonto</dt>
                    <dd className="text-gray-800 font-mono">{vertrag.personenkonto_nr || '–'}</dd>
                  </div>
                </dl>
              )}

              <div>
                <span className="block text-xs font-medium text-gray-600 mb-1">Mieter *</span>
                <PersonAuswahl personId={mieterId} personName={mieterName} gesperrt={gesperrt}
                  ariaLabel="Mieter suchen"
                  onSelect={p => { setMieterId(p?.id ?? ''); setMieterName(p?.name ?? '') }} />
                {gesperrt && (
                  <p className="text-xs text-gray-500 mt-1">
                    Mieter und Einheit sind gesperrt, weil bereits ein Mieterkonto besteht. Ein
                    Mieterwechsel ist ein neuer Mietvertrag.
                  </p>
                )}
              </div>

              {bearbeiten && (
                <div className="max-w-xs">
                  <label htmlFor="mv-status" className="block text-xs font-medium text-gray-600 mb-1">Status</label>
                  <select id="mv-status" className="w-full border border-gray-300 rounded px-3 py-2 text-sm"
                    value={status} onChange={e => setStatus(e.target.value as MietvertragStatus)}>
                    {(Object.keys(STATUS_LABEL) as MietvertragStatus[]).map(s => (
                      <option key={s} value={s}>{STATUS_LABEL[s]}</option>
                    ))}
                  </select>
                </div>
              )}

              <MietvertragFelder value={werte} onChange={setWerte}
                objektUmsatzsteuerPflichtig={objektUmsatzsteuerPflichtig}
                fehler={feldFehler} endeErforderlich={status !== 'aktiv'} kautionGesperrt={hatKaution} />

              {bearbeiten && vertrag && <MietKautionStammdaten vertrag={vertrag} />}

              <SchuldnerTypFeld value={schuldnerTyp} onChange={setSchuldnerTyp} vorschlag={vorschlag}
                fehler={fehlerTexte(feldFehler.schuldner_typ)} />

              {zeigeBk && (
                <>
                  <MietvertragBKFelder value={bk} onChange={setBk} vertrag={vertrag} kostenarten={kostenartenQuery.data ?? []}
                    fehler={feldFehler} />
                  {bearbeiten && vertrag && <MietvertragPersonenzahl vertragId={vertrag.id} />}
                </>
              )}

              <MietvertragAutobuchung value={ausschluss} onChange={setAusschluss}
                fehler={[...fehlerTexte(feldFehler.autobuchung_ausgeschlossen), ...fehlerTexte(feldFehler.autobuchung_ausgeschlossen_grund)]} />
            </div>

            <div className="flex justify-end gap-2 px-5 py-3 border-t">
              <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
              <Button onClick={speichern} disabled={mutation.isPending}>
                {mutation.isPending ? 'Speichere…' : 'Speichern'}
              </Button>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

