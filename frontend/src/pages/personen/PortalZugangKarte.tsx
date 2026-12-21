import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  einwilligungVerlaufLaden,
  einwilligungVerwaltungAktion,
  portalEinladen,
  portalZugaengeLaden,
  portalZugangEntsperren,
  portalZugangSperren,
  PortalZugangVerwaltung,
  RuhtGrund,
} from '../../api/portal'
import { Button } from '../../components/ui/Button'

/**
 * Aktion „Portal-Zugang einladen" im internen Bereich (Spec 1a, Kap. 3.1).
 *
 * Der Zugang entsteht ausschließlich hier — eine Selbstregistrierung durch
 * Eigentümer ist bewusst nicht vorgesehen.
 */
const STATUS_LABEL: Record<PortalZugangVerwaltung['status'], string> = {
  eingeladen: 'Eingeladen — noch nicht aktiviert',
  aktiv: 'Aktiv',
  gesperrt: 'Gesperrt',
  ruht: 'Ruht',
}

export const RUHT_TEXT: Record<RuhtGrund, string> = {
  bevollmaechtigter: 'Ruht – Zustellungsbevollmächtigter eingetragen',
  neu_einladen: 'Ruht – bitte neu einladen',
  keine_vertretenen: 'Ruht – vertritt keine Eigentümer',
}

const STATUS_STIL: Record<PortalZugangVerwaltung['status'], string> = {
  eingeladen: 'bg-yellow-100 text-yellow-800',
  aktiv: 'bg-green-100 text-green-800',
  gesperrt: 'bg-red-100 text-red-700',
  ruht: 'bg-gray-100 text-gray-700',
}

function datum(wert: string | null): string {
  return wert ? new Date(wert).toLocaleString('de-DE') : '–'
}

function fehlertext(fehler: unknown, ersatz: string): string {
  const data = (fehler as { response?: { data?: { detail?: string; error?: string; person_id?: string[] } } })
    ?.response?.data
  return data?.detail ?? data?.error ?? data?.person_id?.[0] ?? ersatz
}

function statusText(zugang: PortalZugangVerwaltung): string {
  if (zugang.status === 'ruht' && zugang.ruht_grund) return RUHT_TEXT[zugang.ruht_grund]
  return STATUS_LABEL[zugang.status]
}

const ART_LABEL: Record<string, string> = {
  portal_zustellung: 'Portal-Zustellung',
  zusatzkopie: 'Zusatzkopie',
  werbung_demme: 'Werbung Demme',
  werbung_maurer: 'Werbung Maurer',
}

const KOPIE_LABEL: Record<string, string> = {
  keine: 'Nur im Portal',
  email: 'Zusätzlich per E-Mail',
  post: 'Zusätzlich per Post',
}

/**
 * Einwilligungsstatus und -verlauf. Die Verwaltung kann nur widerrufen oder
 * die Zusatzkopie eintragen — eine Zustimmung gibt nur der Eigentümer selbst (E21).
 */
function EinwilligungBlock({ zugang }: { zugang: PortalZugangVerwaltung }) {
  const queryClient = useQueryClient()
  const [fehler, setFehler] = useState('')
  const [bestaetige, setBestaetige] = useState(false)
  const [kopie, setKopie] = useState('keine')
  const status = zugang.einwilligung_status

  const verlauf = useQuery({
    queryKey: ['portal-einwilligungen', zugang.id],
    queryFn: () => einwilligungVerlaufLaden(zugang.id),
  })

  const aktion = useMutation({
    mutationFn: (werte: { aktion: 'widerrufen' | 'zusatzkopie'; wert?: string }) =>
      einwilligungVerwaltungAktion(zugang.id, werte),
    onSuccess: () => {
      setFehler('')
      setBestaetige(false)
      queryClient.invalidateQueries({ queryKey: ['portal-einwilligungen', zugang.id] })
      queryClient.invalidateQueries({ queryKey: ['portal-zugang', zugang.person_id] })
    },
    onError: (e) => setFehler(fehlertext(e, 'Die Aktion konnte nicht ausgeführt werden.')),
  })

  const zeilen = [...(verlauf.data ?? [])].sort((a, b) => b.zeitpunkt.localeCompare(a.zeitpunkt))
  const aktuelleKopie = zeilen.find(z => z.art === 'zusatzkopie')?.wert ?? 'keine'

  let statusText = 'Zustimmung fehlt'
  let statusStil = 'bg-yellow-100 text-yellow-800'
  if (status?.status === 'erteilt') {
    statusText = `Zustimmung erteilt am ${datum(status.am)}`
    statusStil = 'bg-green-100 text-green-800'
  } else if (status?.status === 'widerrufen') {
    statusText = `Zustimmung widerrufen am ${datum(status.am)}`
    statusStil = 'bg-red-100 text-red-700'
  }

  return (
    <div className="border-t border-gray-100 pt-3 space-y-2">
      <h3 className="text-xs font-semibold text-gray-600 uppercase tracking-wide">Einwilligung</h3>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className={`inline-flex px-2 py-0.5 rounded text-xs font-medium ${statusStil}`}>{statusText}</span>
        {status?.text_version && <span className="text-gray-500">Textfassung {status.text_version}</span>}
        <span className="text-gray-500">Zusatzkopie: {KOPIE_LABEL[aktuelleKopie] ?? aktuelleKopie}</span>
      </div>

      <div className="flex flex-wrap items-end gap-2">
        {status?.status === 'erteilt' && !bestaetige && (
          <Button variant="danger" size="sm" disabled={aktion.isPending} onClick={() => setBestaetige(true)}>
            Widerruf eintragen
          </Button>
        )}
        {bestaetige && (
          <>
            <span className="text-sm text-gray-700">Der Portal-Zugang endet damit. Wirklich widerrufen?</span>
            <Button variant="danger" size="sm" disabled={aktion.isPending}
              onClick={() => aktion.mutate({ aktion: 'widerrufen' })}>
              Ja, Widerruf eintragen
            </Button>
            <Button variant="secondary" size="sm" onClick={() => setBestaetige(false)}>Abbrechen</Button>
          </>
        )}
        <label className="text-sm text-gray-600 flex items-center gap-2">
          Zusatzkopie
          <select
            className="border border-gray-300 rounded px-2 py-1 text-sm"
            value={kopie} onChange={e => setKopie(e.target.value)}
          >
            {Object.entries(KOPIE_LABEL).map(([wert, label]) => (
              <option key={wert} value={wert}>{label}</option>
            ))}
          </select>
        </label>
        <Button variant="secondary" size="sm" disabled={aktion.isPending}
          onClick={() => aktion.mutate({ aktion: 'zusatzkopie', wert: kopie })}>
          Zusatzkopie ändern
        </Button>
      </div>

      <details>
        <summary className="text-sm text-gray-600 cursor-pointer">Verlauf ({zeilen.length})</summary>
        {zeilen.length === 0 ? (
          <p className="text-sm text-gray-400 mt-1">Noch keine Einträge.</p>
        ) : (
          <ul className="mt-1 space-y-1 text-sm text-gray-700">
            {zeilen.map(z => (
              <li key={z.id}>
                {datum(z.zeitpunkt)} — {ART_LABEL[z.art] ?? z.art}: {z.wert} ({z.quelle}
                {z.erfasst_von_name ? `, ${z.erfasst_von_name}` : ''}, Textfassung {z.text_version})
              </li>
            ))}
          </ul>
        )}
      </details>
      {fehler && <p className="text-sm text-red-600">{fehler}</p>}
    </div>
  )
}

interface KarteProps {
  personId: string
  /** Typ 100 oder 500 (Person.person_typ). */
  personTyp?: string
  /** Name des Zustellungsbevollmächtigten, wenn die Person einen hat (Typ 100). */
  bevollmaechtigterName?: string | null
}

export function PortalZugangKarte({ personId, personTyp = '100', bevollmaechtigterName }: KarteProps) {
  const queryClient = useQueryClient()
  const [meldung, setMeldung] = useState('')
  const [fehler, setFehler] = useState('')

  const { data, isLoading } = useQuery({
    queryKey: ['portal-zugang', personId],
    queryFn: () => portalZugaengeLaden(personId),
  })
  const zugang = data?.[0]
  const istBevollmaechtigter = personTyp === '500'
  const bevollmaechtigt = !istBevollmaechtigter
    && Boolean(bevollmaechtigterName || zugang?.bevollmaechtigter || zugang?.ruht_grund === 'bevollmaechtigter')
  const vertreterName = bevollmaechtigterName || zugang?.bevollmaechtigter?.name || 'dem Bevollmächtigten'

  function nachAktion(text: string) {
    setMeldung(text)
    setFehler('')
    queryClient.invalidateQueries({ queryKey: ['portal-zugang', personId] })
  }

  const einladen = useMutation({
    mutationFn: () => portalEinladen(personId),
    onSuccess: (neu) => nachAktion(`Einladung an ${neu.email} versendet.`),
    onError: (e) => {
      setFehler(fehlertext(e, 'Die Einladung konnte nicht versendet werden.'))
      setMeldung('')
    },
  })

  const sperren = useMutation({
    mutationFn: () => portalZugangSperren(zugang!.id),
    onSuccess: () => nachAktion('Zugang gesperrt. Laufende Sitzungen wurden beendet.'),
    onError: (e) => setFehler(fehlertext(e, 'Der Zugang konnte nicht gesperrt werden.')),
  })

  const entsperren = useMutation({
    mutationFn: () => portalZugangEntsperren(zugang!.id),
    onSuccess: () => nachAktion('Zugang wieder freigegeben.'),
    onError: (e) => setFehler(fehlertext(e, 'Der Zugang konnte nicht freigegeben werden.')),
  })

  const laeuft = einladen.isPending || sperren.isPending || entsperren.isPending

  return (
    <div className="md:col-span-2 rounded-lg border border-gray-200 p-5 space-y-3">
      <h2 className="text-sm font-semibold text-gray-700 uppercase tracking-wide">
        {istBevollmaechtigter ? 'Portal-Zugang als Zustellungsbevollmächtigter' : 'Eigentümer-Portal'}
      </h2>

      {bevollmaechtigt && (
        <p className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded p-2">
          Portal läuft über {vertreterName}. Ein eigener Portal-Zugang dieser Person ist nicht möglich,
          solange ein Zustellungsbevollmächtigter eingetragen ist.
        </p>
      )}

      {isLoading ? (
        <p className="text-sm text-gray-400">Laden…</p>
      ) : zugang ? (
        <>
          <div className="flex items-center gap-2">
            <span className={`inline-flex px-2 py-0.5 rounded text-xs font-medium ${STATUS_STIL[zugang.status]}`}>
              {statusText(zugang)}
            </span>
            <span className="text-sm text-gray-600">{zugang.email}</span>
          </div>

          <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1 text-sm">
            <div className="flex justify-between">
              <dt className="text-gray-500">Eingeladen am</dt>
              <dd className="text-gray-800">{datum(zugang.eingeladen_am)}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-gray-500">Eingeladen von</dt>
              <dd className="text-gray-800">{zugang.eingeladen_von || '–'}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-gray-500">Erstaktivierung</dt>
              <dd className="text-gray-800">{datum(zugang.erstaktivierung_am)}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-gray-500">Letzter Login</dt>
              <dd className="text-gray-800">{datum(zugang.letzter_login)}</dd>
            </div>
          </dl>

          {zugang.email_pending && (
            <p className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded p-2">
              E-Mail-Änderung auf <strong>{zugang.email_pending}</strong> ist noch nicht bestätigt.
            </p>
          )}

          {istBevollmaechtigter && (
            <div className="text-sm" data-testid="vertretene-liste">
              <h3 className="text-xs font-semibold text-gray-600 uppercase tracking-wide mb-1">Vertretene Eigentümer</h3>
              {zugang.vertretene?.length ? (
                <ul className="list-disc pl-5 text-gray-800">
                  {zugang.vertretene.map(v => (
                    <li key={v.id}>{v.name}{v.personennummer ? ` (${v.personennummer})` : ''}</li>
                  ))}
                </ul>
              ) : (
                <p className="text-gray-400">Keine Eigentümer vertreten.</p>
              )}
            </div>
          )}

          <EinwilligungBlock zugang={zugang} />

          <div className="flex flex-wrap gap-2 pt-1">
            {!bevollmaechtigt && (
              <Button
                variant="secondary" size="sm" disabled={laeuft}
                onClick={() => einladen.mutate()}
              >
                Einladung erneut senden
              </Button>
            )}
            {zugang.aktiv ? (
              <Button
                variant="danger" size="sm" disabled={laeuft}
                onClick={() => sperren.mutate()}
              >
                Zugang sperren
              </Button>
            ) : (
              <Button
                variant="secondary" size="sm" disabled={laeuft}
                onClick={() => entsperren.mutate()}
              >
                Zugang freigeben
              </Button>
            )}
          </div>
        </>
      ) : bevollmaechtigt ? (
        <p className="text-sm text-gray-500">Es besteht kein eigener Portal-Zugang.</p>
      ) : (
        <>
          <p className="text-sm text-gray-500">
            Für diese Person besteht noch kein Portal-Zugang. Mit der Einladung erhält
            sie einen Aktivierungslink per E-Mail (72 Stunden gültig, einmal verwendbar).
          </p>
          <Button size="sm" disabled={laeuft} onClick={() => einladen.mutate()}>
            {einladen.isPending ? 'Wird versendet…' : 'Portal-Zugang einladen'}
          </Button>
        </>
      )}

      {meldung && <p className="text-sm text-green-700">{meldung}</p>}
      {fehler && <p className="text-sm text-red-600">{fehler}</p>}
    </div>
  )
}
